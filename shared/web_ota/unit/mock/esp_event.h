/* Host stand-in for ESP-IDF's esp_event.h, with the Wi-Fi and IP event names
 * wifi_network uses. stub.c keeps the registered handler, so a case can send
 * it an event. */
#ifndef MOCK_ESP_EVENT_H
#define MOCK_ESP_EVENT_H
#include <stdint.h>
#include "esp_err.h"

typedef const char *esp_event_base_t;
typedef void *esp_event_handler_instance_t;
typedef void (*esp_event_handler_t)(void *arg, esp_event_base_t base, int32_t id, void *data);

extern esp_event_base_t const WIFI_EVENT;
extern esp_event_base_t const IP_EVENT;
#define ESP_EVENT_ANY_ID -1

enum
{
    WIFI_EVENT_STA_START = 2,
    WIFI_EVENT_STA_DISCONNECTED = 5,
    WIFI_EVENT_AP_START = 12,
    WIFI_EVENT_AP_STACONNECTED = 14,
    WIFI_EVENT_AP_STADISCONNECTED = 15,
};
enum { IP_EVENT_STA_GOT_IP = 0 };

esp_err_t esp_event_handler_instance_register(esp_event_base_t base, int32_t id,
                                              esp_event_handler_t h, void *arg,
                                              esp_event_handler_instance_t *inst);
esp_err_t esp_event_handler_unregister(esp_event_base_t base, int32_t id, esp_event_handler_t h);
#endif
