/* Host stand-in for ESP-IDF's esp_wifi.h, with stub.c's recorded calls. It
 * brings esp_event.h and esp_netif.h, as the real header's includes do. */
#ifndef MOCK_ESP_WIFI_H
#define MOCK_ESP_WIFI_H
#include "esp_err.h"
#include "esp_wifi_types.h"
#include "esp_event.h"
#include "esp_netif.h"

esp_err_t esp_wifi_init(const wifi_init_config_t *c);
esp_err_t esp_wifi_set_ps(wifi_ps_type_t t);
esp_err_t esp_wifi_set_storage(wifi_storage_t s);
esp_err_t esp_wifi_set_mode(wifi_mode_t m);
esp_err_t esp_wifi_get_mode(wifi_mode_t *m);
esp_err_t esp_wifi_set_config(wifi_interface_t i, wifi_config_t *c);
esp_err_t esp_wifi_set_bandwidth(wifi_interface_t i, wifi_bandwidth_t b);
esp_err_t esp_wifi_start(void);
esp_err_t esp_wifi_stop(void);
esp_err_t esp_wifi_connect(void);
esp_err_t esp_wifi_disconnect(void);
#endif
