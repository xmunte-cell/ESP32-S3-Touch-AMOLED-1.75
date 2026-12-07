#pragma once

#include <string>

#include "esp_err.h"
#include "esp_http_client.h"

namespace jarvis {

// Short Catalan reason for an HTTP request that got no answer (DNS, TLS,
// timeout, no Wi-Fi...). Call it before esp_http_client_cleanup(), with the
// error from esp_http_client_open() (ESP_OK if the request was sent but no
// answer came back). Also logs the details and the free internal RAM.
std::string httpFailReason(esp_http_client_handle_t client, esp_err_t open_err, const char *url);

} // namespace jarvis
