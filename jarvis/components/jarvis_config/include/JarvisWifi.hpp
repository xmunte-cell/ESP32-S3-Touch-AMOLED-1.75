/*
 * SPDX-License-Identifier: Apache-2.0
 *
 * Wi-Fi helpers for the factory Wi-Fi code:
 *  - WPA2/WPA3-Enterprise (user + password, PEAP/TTLS with MSCHAPv2);
 *  - a list of saved networks (up to 5, normal or company); when the current
 *    one does not answer the board scans and joins the saved one in range.
 * Everything is stored in NVS (namespace "jarvis").
 */
#pragma once

#include <stddef.h>

#include <string>
#include <vector>

namespace jarvis::wifi {

struct Network {
    std::string ssid;
    std::string user;      // empty = normal network (password only)
    std::string password;  // empty = open network
};

constexpr size_t MAX_NETWORKS = 5;

// true for the enterprise (802.1X) wifi_auth_mode_t values.
bool isEnterprise(int authmode);

// Call right before esp_wifi_connect(). At start-up, and when the current
// network is out of range or failed twice, it scans and picks the saved
// network in range with the best signal (then the next one, and so on), and
// turns the enterprise login on or off for it. Returns false when the board
// should not connect yet (nothing saved in range: it waits 3, 6, 12... up to
// 30 s before looking again); the caller then simply asks again later. It
// never blocks for long, so the rest of the app keeps working.
bool prepareConnect();

// The WLAN page calls this when it opens and closes: while it is open the
// page does the scanning, so prepareConnect() does not scan itself.
void setWlanPageOpen(bool open);

// The WLAN page calls this before scanning: reconnect attempts wait up to
// `ms` milliseconds (0 = stop waiting) so the scan can run.
void holdReconnects(int ms);

std::vector<Network> savedNetworks();
// Adds or updates (same SSID) a network; the newest goes first.
bool rememberNetwork(const Network &network);
bool forgetNetwork(size_t index);

} // namespace jarvis::wifi
