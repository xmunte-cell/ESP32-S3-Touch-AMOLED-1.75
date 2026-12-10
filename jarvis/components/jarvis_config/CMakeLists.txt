idf_component_register(
    SRCS "JarvisConfig.cpp" "JarvisAgenda.cpp" "JarvisIcs.cpp" "JarvisWifi.cpp" "JarvisNet.cpp"
    INCLUDE_DIRS "include"
    REQUIRES nvs_flash esp_http_client
    PRIV_REQUIRES freertos esp_event esp_wifi esp_timer wpa_supplicant esp_http_server esp_netif mbedtls esp-tls
)
