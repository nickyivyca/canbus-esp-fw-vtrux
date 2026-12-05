/* Host stand-in for ESP-IDF's esp_mac.h: MACSTR, as the event handler logs. */
#ifndef MOCK_ESP_MAC_H
#define MOCK_ESP_MAC_H
#define MACSTR "%02x:%02x:%02x:%02x:%02x:%02x"
#define MAC2STR(a) (a)[0], (a)[1], (a)[2], (a)[3], (a)[4], (a)[5]
#endif
