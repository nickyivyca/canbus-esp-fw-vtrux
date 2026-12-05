/* Host stand-in for ESP-IDF's esp_netif.h: the names wifi_network uses,
 * with stub.c's recorded calls. */
#ifndef MOCK_ESP_NETIF_H
#define MOCK_ESP_NETIF_H
#include <stdint.h>
#include "esp_err.h"

typedef struct esp_netif_obj esp_netif_t;
typedef struct { uint32_t addr; } esp_ip4_addr_t;
typedef struct { esp_ip4_addr_t ip; esp_ip4_addr_t netmask; esp_ip4_addr_t gw; } esp_netif_ip_info_t;
typedef struct { esp_netif_ip_info_t ip_info; } ip_event_got_ip_t;

#define IPSTR "%d.%d.%d.%d"
#define IP2STR(a) (int)((a)->addr & 0xff), (int)(((a)->addr >> 8) & 0xff), \
                  (int)(((a)->addr >> 16) & 0xff), (int)(((a)->addr >> 24) & 0xff)

esp_netif_t *esp_netif_create_default_wifi_ap(void);
esp_netif_t *esp_netif_create_default_wifi_sta(void);
esp_err_t esp_netif_set_hostname(esp_netif_t *n, const char *name);
esp_err_t esp_netif_str_to_ip4(const char *s, esp_ip4_addr_t *out);
esp_err_t esp_netif_dhcps_stop(esp_netif_t *n);
esp_err_t esp_netif_dhcps_start(esp_netif_t *n);
esp_err_t esp_netif_set_ip_info(esp_netif_t *n, const esp_netif_ip_info_t *info);
#endif
