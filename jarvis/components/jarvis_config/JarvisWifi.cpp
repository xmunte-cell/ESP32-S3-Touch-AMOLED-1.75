/*
 * SPDX-License-Identifier: Apache-2.0
 */
#include "JarvisWifi.hpp"

#include <string.h>

#include <algorithm>
#include <atomic>
#include <map>
#include <mutex>
#include <string>

#include "JarvisConfig.hpp"
#include "esp_eap_client.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs.h"

namespace jarvis::wifi {

namespace {

constexpr char TAG[] = "JarvisWifi";
constexpr char NVS_NS[] = "jarvis";
constexpr char NVS_KEY[] = "wifis";
constexpr char SEP = '\x1f';  // field separator (never in SSIDs typed by people)
// Connection tries per network before a new scan looks for another one.
constexpr int TRIES_PER_NETWORK = 2;
// Pauses when no saved network answers: they grow up to the maximum so a
// board that is far from every saved Wi-Fi does not keep the radio busy.
constexpr int64_t FIRST_PAUSE_MS = 3000;
constexpr int64_t MAX_PAUSE_MS = 30000;
constexpr uint16_t MAX_SCAN_RECORDS = 32;

std::mutex g_mutex;
bool g_enterprise_on = false;

// The fields below are used only from prepareConnect(), which runs in the
// system_status task, except g_manual_ssid (g_mutex) and the atomics.
std::string g_last_ssid;
std::map<std::string, int> g_tries;  // tries per SSID since the last good connection
bool g_first_call = true;
bool g_need_scan = false;
int64_t g_pause_ms = 0;
int64_t g_next_try_us = 0;
std::string g_manual_ssid;  // just chosen on the WLAN page (g_mutex)
std::atomic<int64_t> g_hold_until_us{0};
std::atomic<bool> g_wlan_page_open{false};
std::atomic<bool> g_got_ip{false};
std::atomic<int> g_last_reason{0};
bool g_events_registered = false;

std::vector<Network> loadLocked()
{
    std::vector<Network> out;
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) {
        return out;
    }
    size_t len = 0;
    if (nvs_get_blob(h, NVS_KEY, nullptr, &len) == ESP_OK && len > 0) {
        std::string data(len, '\0');
        if (nvs_get_blob(h, NVS_KEY, data.data(), &len) == ESP_OK) {
            size_t pos = 0;
            while (pos < data.size() && out.size() < MAX_NETWORKS) {
                size_t nl = data.find('\n', pos);
                if (nl == std::string::npos) {
                    nl = data.size();
                }
                std::string line = data.substr(pos, nl - pos);
                pos = nl + 1;
                size_t a = line.find(SEP);
                size_t b = a == std::string::npos ? a : line.find(SEP, a + 1);
                if (b == std::string::npos) {
                    continue;
                }
                Network n;
                n.ssid = line.substr(0, a);
                n.user = line.substr(a + 1, b - a - 1);
                n.password = line.substr(b + 1);
                if (!n.ssid.empty()) {
                    out.push_back(std::move(n));
                }
            }
        }
    }
    nvs_close(h);
    return out;
}

bool saveLocked(const std::vector<Network> &list)
{
    std::string data;
    for (const Network &n : list) {
        data += n.ssid;
        data += SEP;
        data += n.user;
        data += SEP;
        data += n.password;
        data += '\n';
    }
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK) {
        return false;
    }
    esp_err_t err = data.empty() ? nvs_erase_key(h, NVS_KEY)
                                 : nvs_set_blob(h, NVS_KEY, data.data(), data.size());
    if (err == ESP_ERR_NVS_NOT_FOUND) {
        err = ESP_OK;
    }
    bool ok = err == ESP_OK && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

std::string clean(const std::string &s, size_t max)
{
    std::string out;
    for (char c : s) {
        if (c != SEP && c != '\n' && c != '\r') {
            out += c;
        }
    }
    if (out.size() > max) {
        out.resize(max);
    }
    return out;
}

std::string ssidOf(const wifi_config_t &cfg)
{
    const char *s = reinterpret_cast<const char *>(cfg.sta.ssid);
    return std::string(s, strnlen(s, sizeof(cfg.sta.ssid)));
}

void enterpriseOff()
{
    if (g_enterprise_on) {
        esp_wifi_sta_enterprise_disable();
        esp_eap_client_clear_identity();
        esp_eap_client_clear_username();
        esp_eap_client_clear_password();
        g_enterprise_on = false;
        ESP_LOGI(TAG, "Enterprise Wi-Fi login off");
    }
}

void enterpriseOn(const std::string &user, const std::string &password)
{
    esp_eap_client_set_identity(reinterpret_cast<const unsigned char *>(user.data()), user.size());
    esp_eap_client_set_username(reinterpret_cast<const unsigned char *>(user.data()), user.size());
    esp_eap_client_set_password(reinterpret_cast<const unsigned char *>(password.data()), password.size());
    if (esp_wifi_sta_enterprise_enable() == ESP_OK) {
        g_enterprise_on = true;
        ESP_LOGI(TAG, "Enterprise Wi-Fi login on");
    }
}

void onWifiEvent(void *, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED && data != nullptr) {
        g_last_reason.store(static_cast<wifi_event_sta_disconnected_t *>(data)->reason);
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        g_got_ip.store(true);
    }
}

void registerEvents()
{
    if (g_events_registered) {
        return;
    }
    esp_err_t a = esp_event_handler_instance_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED,
                                                      onWifiEvent, nullptr, nullptr);
    esp_err_t b = esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP,
                                                      onWifiEvent, nullptr, nullptr);
    g_events_registered = a == ESP_OK && b == ESP_OK;
}

bool apNotFound(int reason)
{
    switch (reason) {
    case WIFI_REASON_NO_AP_FOUND:
    case WIFI_REASON_NO_AP_FOUND_W_COMPATIBLE_SECURITY:
    case WIFI_REASON_NO_AP_FOUND_IN_AUTHMODE_THRESHOLD:
    case WIFI_REASON_NO_AP_FOUND_IN_RSSI_THRESHOLD:
        return true;
    default:
        return false;
    }
}

int triesOf(const std::string &ssid)
{
    auto it = g_tries.find(ssid);
    return it == g_tries.end() ? 0 : it->second;
}

// Wait before the next try; each pause is twice the last one, up to the maximum.
void pauseTries(int64_t now)
{
    g_pause_ms = g_pause_ms <= 0 ? FIRST_PAUSE_MS : std::min(g_pause_ms * 2, MAX_PAUSE_MS);
    g_next_try_us = now + g_pause_ms * 1000;
}

enum : int { SCAN_FAILED = -2, NONE_IN_RANGE = -1 };

// Scans once and returns the index of the saved network to try: the one with
// the fewest failed tries, and among those the strongest signal. The scan
// only runs while the board is not connected and the WLAN page is closed, so
// it never takes the radio from a connection or the page's own list.
int scanForSaved(const std::vector<Network> &list, int8_t &rssi_out)
{
    wifi_scan_config_t scan = {};
    scan.show_hidden = true;  // hidden networks report an empty SSID; harmless
    esp_err_t err = esp_wifi_scan_start(&scan, true);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "Scan failed: %s", esp_err_to_name(err));
        esp_wifi_clear_ap_list();
        return SCAN_FAILED;
    }
    uint16_t count = 0;
    esp_wifi_scan_get_ap_num(&count);
    count = std::min(count, MAX_SCAN_RECORDS);
    if (count == 0) {
        esp_wifi_clear_ap_list();
        ESP_LOGI(TAG, "Scan: no Wi-Fi in range");
        return NONE_IN_RANGE;
    }
    auto *records = static_cast<wifi_ap_record_t *>(
        heap_caps_calloc(count, sizeof(wifi_ap_record_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (records == nullptr) {
        records = static_cast<wifi_ap_record_t *>(calloc(count, sizeof(wifi_ap_record_t)));
    }
    if (records == nullptr) {
        esp_wifi_clear_ap_list();
        return SCAN_FAILED;
    }
    if (esp_wifi_scan_get_ap_records(&count, records) != ESP_OK) {
        count = 0;
    }
    int best = NONE_IN_RANGE;
    int best_tries = 0;
    int8_t best_rssi = -128;
    for (size_t i = 0; i < list.size(); i++) {
        int8_t rssi = -128;
        bool seen = false;
        for (uint16_t r = 0; r < count; r++) {
            const char *s = reinterpret_cast<const char *>(records[r].ssid);
            if (list[i].ssid == std::string(s, strnlen(s, sizeof(records[r].ssid)))) {
                seen = true;
                rssi = std::max(rssi, records[r].rssi);
            }
        }
        if (!seen) {
            continue;
        }
        const int tries = triesOf(list[i].ssid);
        if (best < 0 || tries < best_tries || (tries == best_tries && rssi > best_rssi)) {
            best = static_cast<int>(i);
            best_tries = tries;
            best_rssi = rssi;
        }
    }
    free(records);
    ESP_LOGI(TAG, "Scan: %u Wi-Fi in range, %s", static_cast<unsigned>(count),
             best < 0 ? "none of the saved ones" : "found a saved one");
    rssi_out = best_rssi;
    return best;
}

// Sets the STA configuration for a saved network. Connects to the strongest
// access point of that name (all channels), which matters in buildings with
// many access points such as the school.
void applyNetwork(const Network &n)
{
    wifi_config_t cfg = {};
    memcpy(cfg.sta.ssid, n.ssid.data(), std::min(n.ssid.size(), sizeof(cfg.sta.ssid)));
    strlcpy(reinterpret_cast<char *>(cfg.sta.password), n.password.c_str(), sizeof(cfg.sta.password));
    if (!n.user.empty()) {
        cfg.sta.threshold.authmode = WIFI_AUTH_ENTERPRISE;
    } else if (n.password.empty()) {
        cfg.sta.threshold.authmode = WIFI_AUTH_OPEN;
    } else {
        // WPA2 or better; WPA3 routers work too (SAE with both methods).
        cfg.sta.threshold.authmode = n.password.size() >= 8 ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_WEP;
    }
    cfg.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    cfg.sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
    cfg.sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    wifi_config_t old = {};
    if (esp_wifi_get_config(WIFI_IF_STA, &old) == ESP_OK &&
            memcmp(old.sta.ssid, cfg.sta.ssid, sizeof(cfg.sta.ssid)) == 0 &&
            memcmp(old.sta.password, cfg.sta.password, sizeof(cfg.sta.password)) == 0 &&
            old.sta.threshold.authmode == cfg.sta.threshold.authmode &&
            old.sta.scan_method == cfg.sta.scan_method &&
            old.sta.sort_method == cfg.sta.sort_method &&
            old.sta.sae_pwe_h2e == cfg.sta.sae_pwe_h2e &&
            !old.sta.bssid_set && old.sta.channel == 0) {
        return;  // already set (spares a flash write per try)
    }
    esp_err_t err = esp_wifi_set_config(WIFI_IF_STA, &cfg);
    if (err != ESP_OK) {
        ESP_LOGW(TAG, "Wi-Fi config failed: %s", esp_err_to_name(err));
    }
}

} // namespace

bool isEnterprise(int authmode)
{
    switch (authmode) {
    case WIFI_AUTH_ENTERPRISE:  // == WIFI_AUTH_WPA2_ENTERPRISE
    case WIFI_AUTH_WPA3_ENTERPRISE:
    case WIFI_AUTH_WPA2_WPA3_ENTERPRISE:
    case WIFI_AUTH_WPA3_ENT_192:
        return true;
    default:
        return false;
    }
}

void holdReconnects(int ms)
{
    g_hold_until_us.store(ms > 0 ? esp_timer_get_time() + static_cast<int64_t>(ms) * 1000 : 0);
}

void setWlanPageOpen(bool open)
{
    g_wlan_page_open.store(open);
}

bool prepareConnect()
{
    registerEvents();
    // The WLAN page is scanning: try again a bit later (no waiting here, the
    // status task keeps running and asks again in a second).
    if (esp_timer_get_time() < g_hold_until_us.load()) {
        return false;
    }
    int64_t now = esp_timer_get_time();
    if (now < g_next_try_us) {
        return false;
    }

    wifi_config_t cfg = {};
    if (esp_wifi_get_config(WIFI_IF_STA, &cfg) != ESP_OK) {
        return true;
    }
    const std::string current = ssidOf(cfg);
    std::vector<Network> list;
    bool manual = false;
    {
        std::lock_guard<std::mutex> lock(g_mutex);
        list = loadLocked();
        // First run after the update: keep the network that was already saved.
        if (list.empty() && !current.empty()) {
            Network n;
            n.ssid = current;
            const char *pw = reinterpret_cast<const char *>(cfg.sta.password);
            n.password = std::string(pw, strnlen(pw, sizeof(cfg.sta.password)));
            if (isEnterprise(cfg.sta.threshold.authmode)) {
                n.user = jarvis::load().eap_user;
            }
            list.push_back(n);
            saveLocked(list);
            ESP_LOGI(TAG, "Saved the current Wi-Fi in the list");
        }
        if (!g_manual_ssid.empty() && g_manual_ssid == current) {
            manual = true;  // the person just picked this network on the WLAN page
            g_manual_ssid.clear();
        }
    }

    if (g_got_ip.exchange(false)) {
        // The last connection worked: every network gets its tries back.
        g_tries.clear();
        g_pause_ms = 0;
        g_need_scan = false;
    }
    const int reason = g_last_reason.exchange(0);

    size_t index = list.size();
    for (size_t i = 0; i < list.size(); i++) {
        if (list[i].ssid == current) {
            index = i;
            break;
        }
    }

    if (g_first_call) {
        // Start-up: the board may be somewhere else now, look around first.
        g_first_call = false;
        g_need_scan = list.size() > 1;
    } else if (manual || (!current.empty() && current != g_last_ssid)) {
        // A network set on the WLAN page: give it its own tries.
        g_tries.erase(current);
        g_need_scan = false;
        g_pause_ms = 0;
        g_next_try_us = 0;
    } else if (index >= list.size() || apNotFound(reason) ||
               triesOf(current) >= TRIES_PER_NETWORK) {
        g_need_scan = !list.empty();
    }

    const Network *chosen = index < list.size() ? &list[index] : nullptr;
    if (g_need_scan) {
        if (g_wlan_page_open.load()) {
            // The page owns the scans: just take the next saved network.
            if (list.size() > 1 && (index >= list.size() || triesOf(current) >= TRIES_PER_NETWORK)) {
                chosen = &list[index >= list.size() ? 0 : (index + 1) % list.size()];
                g_tries.erase(chosen->ssid);
            }
        } else {
            int8_t rssi = -128;
            const int found = scanForSaved(list, rssi);
            now = esp_timer_get_time();
            if (found == SCAN_FAILED) {
                g_next_try_us = now + 1000 * 1000;
                return false;
            }
            if (found == NONE_IN_RANGE || triesOf(list[found].ssid) >= TRIES_PER_NETWORK) {
                // Nothing saved in range, or every saved network in range has
                // failed: rest, then scan again (the tries start again too).
                g_tries.clear();
                pauseTries(now);
                ESP_LOGI(TAG, "No saved Wi-Fi answers; next look in %d s",
                         static_cast<int>(g_pause_ms / 1000));
                return false;
            }
            chosen = &list[found];
            g_need_scan = false;
            ESP_LOGI(TAG, "Saved Wi-Fi in range (%d dBm), connecting (%s network)", rssi,
                     chosen->user.empty() ? "normal" : "company");
        }
    }

    if (chosen != nullptr) {
        if (!manual) {
            applyNetwork(*chosen);  // the WLAN page sets its own choice
        }
        g_tries[chosen->ssid]++;
        g_last_ssid = chosen->ssid;
        if (!chosen->user.empty()) {
            enterpriseOn(chosen->user, chosen->password);
            return true;
        }
        enterpriseOff();
        return true;
    }

    g_last_ssid = current;
    g_tries[current]++;
    if (isEnterprise(cfg.sta.threshold.authmode)) {
        // Older single-network path: user from settings, password from the config.
        std::string user = jarvis::load().eap_user;
        if (!user.empty()) {
            const char *pw = reinterpret_cast<const char *>(cfg.sta.password);
            enterpriseOn(user, std::string(pw, strnlen(pw, sizeof(cfg.sta.password))));
            return true;
        }
        ESP_LOGW(TAG, "Company network but no Wi-Fi user (Settings > Jarvis)");
    }
    enterpriseOff();
    return true;
}

std::vector<Network> savedNetworks()
{
    std::lock_guard<std::mutex> lock(g_mutex);
    return loadLocked();
}

bool rememberNetwork(const Network &network)
{
    Network n;
    n.ssid = clean(network.ssid, 32);
    n.user = clean(network.user, 64);
    n.password = clean(network.password, 63);
    if (n.ssid.empty()) {
        return false;
    }
    std::lock_guard<std::mutex> lock(g_mutex);
    std::vector<Network> list = loadLocked();
    for (size_t i = 0; i < list.size(); i++) {
        if (list[i].ssid == n.ssid) {
            list.erase(list.begin() + static_cast<long>(i));
            break;
        }
    }
    list.insert(list.begin(), n);
    g_manual_ssid = n.ssid;
    if (list.size() > MAX_NETWORKS) {
        list.resize(MAX_NETWORKS);
    }
    ESP_LOGI(TAG, "Wi-Fi saved (%u in the list)", static_cast<unsigned>(list.size()));
    return saveLocked(list);
}

bool forgetNetwork(size_t index)
{
    std::lock_guard<std::mutex> lock(g_mutex);
    std::vector<Network> list = loadLocked();
    if (index >= list.size()) {
        return false;
    }
    list.erase(list.begin() + static_cast<long>(index));
    return saveLocked(list);
}

} // namespace jarvis::wifi
