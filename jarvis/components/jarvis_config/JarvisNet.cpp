#include "JarvisNet.hpp"

#include <stdio.h>

#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_tls_errors.h"

namespace jarvis {

static const char *TAG = "JarvisNet";

static bool haveIp()
{
    esp_netif_t *sta = esp_netif_get_handle_from_ifkey("WIFI_STA_DEF");
    esp_netif_ip_info_t ip = {};
    return sta && esp_netif_get_ip_info(sta, &ip) == ESP_OK && ip.ip.addr != 0;
}

std::string httpFailReason(esp_http_client_handle_t client, esp_err_t open_err, const char *url)
{
    int tls_code = 0;
    int tls_flags = 0;
    esp_err_t tls_err = client ? esp_http_client_get_and_clear_last_tls_error(client, &tls_code, &tls_flags)
                               : ESP_FAIL;
    int sock_errno = client ? esp_http_client_get_errno(client) : 0;
    size_t free_int = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    size_t big_int = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    ESP_LOGW(TAG, "%s failed: open=%s tls=0x%x mbedtls=-0x%x flags=0x%x errno=%d; internal RAM free %u (largest %u)",
             url ? url : "?", esp_err_to_name(open_err), (unsigned)tls_err, (unsigned)(-tls_code),
             (unsigned)tls_flags, sock_errno, (unsigned)free_int, (unsigned)big_int);

    char code[24];
    if (!haveIp()) {
        return "sense xarxa (Wi-Fi)";
    }
    switch (tls_err) {
    case ESP_ERR_ESP_TLS_CANNOT_RESOLVE_HOSTNAME:
        return "no trobo el nom (DNS)";
    case ESP_ERR_ESP_TLS_CANNOT_CREATE_SOCKET:
    case ESP_ERR_ESP_TLS_FAILED_CONNECT_TO_HOST:
        return "connexió refusada";
    case ESP_ERR_ESP_TLS_CONNECTION_TIMEOUT:
    case ESP_ERR_ESP_TLS_SERVER_HANDSHAKE_TIMEOUT:
        return "el servidor no contesta";
    case ESP_ERR_MBEDTLS_SSL_HANDSHAKE_FAILED:
        if (tls_flags != 0) {
            snprintf(code, sizeof(code), "%x", (unsigned)tls_flags);
            return std::string("certificat no vàlid (") + code + ")";
        }
        snprintf(code, sizeof(code), "-%x", (unsigned)(-tls_code));
        return std::string("error TLS ") + code;
    case ESP_ERR_MBEDTLS_SSL_WRITE_FAILED:
    case ESP_ERR_MBEDTLS_SSL_READ_FAILED:
        snprintf(code, sizeof(code), "-%x", (unsigned)(-tls_code));
        return std::string("connexió tallada enviant/rebent (") + code + ")";
    case ESP_ERR_MBEDTLS_SSL_SETUP_FAILED:
    case ESP_ERR_MBEDTLS_CTR_DRBG_SEED_FAILED:
    case ESP_ERR_MBEDTLS_SSL_CONFIG_DEFAULTS_FAILED:
        return "sense memòria per a HTTPS";
    default:
        break;
    }
    if (tls_err != ESP_OK && tls_err != ESP_FAIL) {
        snprintf(code, sizeof(code), "%x", (unsigned)tls_err);
        return std::string("error de xarxa ") + code;
    }
    if (open_err == ESP_ERR_HTTP_EAGAIN || open_err == ESP_OK) {
        return "el servidor no contesta (temps esgotat)";
    }
    snprintf(code, sizeof(code), "%x", (unsigned)open_err);
    return std::string("no arribo al servidor (") + code + ")";
}

} // namespace jarvis
