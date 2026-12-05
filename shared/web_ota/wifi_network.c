/*
 * This file is part of the WiCAN project.
 *
 * Copyright (C) 2022  Meatpi Electronics.
 * Written by Ali Slim <ali@meatpi.com>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

 #include "freertos/FreeRTOS.h"
 #include "freertos/task.h"
 #include  "freertos/queue.h"
 #include "freertos/event_groups.h"
 #include "esp_wifi.h"
 #include "esp_system.h"
 #include "esp_event.h"
 #include "esp_mac.h"
 #include "esp_log.h"
 #include <string.h>
 #include "lwip/sockets.h"
 #include "wifi_network.h"
 #include "web_ota.h"
 #include "ota_health.h"

 #define WIFI_CONNECTED_BIT 			BIT0
 #define WIFI_FAIL_BIT     			BIT1
 #define WIFI_DISCONNECTED_BIT      	BIT2
 #define WIFI_INIT_BIT     		 	BIT3
 #define WIFI_CONNECT_IDLE_BIT     	BIT4
 #define EXAMPLE_ESP_MAXIMUM_RETRY 	10
 
 static const char *WIFI_TAG = "wifi_network";
 static esp_netif_t* ap_netif;
 static esp_netif_t* sta_netif;
 static TaskHandle_t xwifi_handle = NULL;
 static int s_retry_num = 0;
 static EventGroupHandle_t s_wifi_event_group = NULL;
 static const TickType_t connect_delay[] = {1000, 1000, 1000, 1000, 1000,1000};
 static int8_t ap_auto_disable = 0;
 /* The project's callbacks and host name (wifi_network_settings_t, SPEC N4). */
 static void (*s_sta_got_ip)(const char *ip);
 static void (*s_wait_awake)(void);
 static char s_hostname[64];

 static void wifi_network_event_handler(void* arg, esp_event_base_t event_base,
                                 int32_t event_id, void* event_data)
 {
     static bool sta_successfuly_connected = false;
     bool wifi_init = false;

     if(s_wifi_event_group != NULL)
     {
        wifi_init = xEventGroupGetBits(s_wifi_event_group) & WIFI_INIT_BIT;
     }

     if (wifi_init && event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_START)
     {
         ESP_LOGI(WIFI_TAG, "WIFI_EVENT_STA_START");
         esp_wifi_connect();
     }
     else if (event_base == WIFI_EVENT && event_id == WIFI_EVENT_STA_DISCONNECTED)
     {
         ESP_LOGI(WIFI_TAG, "WIFI_EVENT_STA_DISCONNECTED");
 
         xEventGroupSetBits(s_wifi_event_group, WIFI_DISCONNECTED_BIT);
         xEventGroupSetBits(s_wifi_event_group, WIFI_CONNECT_IDLE_BIT);
         xEventGroupClearBits(s_wifi_event_group, WIFI_CONNECTED_BIT);
 
         wifi_mode_t current_mode;
         esp_err_t err = esp_wifi_get_mode(&current_mode);
 
        if (err == ESP_OK && current_mode == WIFI_MODE_STA && !sta_successfuly_connected 
                    && ap_auto_disable && wifi_init)
        {
             ESP_LOGI(WIFI_TAG, "Switching to APSTA mode");
             esp_wifi_stop();
             esp_wifi_set_mode(WIFI_MODE_APSTA);
             esp_wifi_start();
             esp_wifi_connect();
         }
 
         sta_successfuly_connected = false;
     }
     else if (event_base == IP_EVENT && event_id == IP_EVENT_STA_GOT_IP)
     {
         wifi_mode_t current_mode;
         esp_err_t err = esp_wifi_get_mode(&current_mode);
 
         if (err == ESP_OK && current_mode == WIFI_MODE_APSTA && ap_auto_disable && wifi_init)
         {
             ip_event_got_ip_t *event = (ip_event_got_ip_t *)event_data;
             ESP_LOGI(WIFI_TAG, "Got IP: " IPSTR, IP2STR(&event->ip_info.ip));
             
             // Disable AP mode
             ESP_LOGI(WIFI_TAG, "Disabling AP mode...");
             esp_wifi_stop();
             esp_wifi_set_mode(WIFI_MODE_STA);
             sta_successfuly_connected = true;
             esp_wifi_start();
             esp_wifi_connect();
         }
         else
         {
             ip_event_got_ip_t *event = (ip_event_got_ip_t *)event_data;
             static char sta_ip[20] = {0};
             sprintf(sta_ip, "%d.%d.%d.%d", IP2STR(&event->ip_info.ip));
 
             if (s_sta_got_ip != NULL)
             {
                 s_sta_got_ip(sta_ip);
             }
             s_retry_num = 0;
 
             ESP_LOGI(WIFI_TAG, "Got IP: " IPSTR, IP2STR(&event->ip_info.ip));
             if(ap_auto_disable)
             {
                 ESP_LOGI(WIFI_TAG, "Already in station-only mode");
             }
         }
  
         xEventGroupSetBits(s_wifi_event_group, WIFI_CONNECTED_BIT);
         xEventGroupClearBits(s_wifi_event_group, WIFI_DISCONNECTED_BIT);
         xEventGroupSetBits(s_wifi_event_group, WIFI_CONNECT_IDLE_BIT);
     }
 
     if (event_id == WIFI_EVENT_AP_STACONNECTED)
     {
         ESP_LOGI(WIFI_TAG, "WIFI_EVENT_AP_STACONNECTED");
         wifi_event_ap_staconnected_t* event = (wifi_event_ap_staconnected_t*) event_data;
         ESP_LOGI(WIFI_TAG, "station "MACSTR" join, AID=%d",
                  MAC2STR(event->mac), event->aid);
     }
     else if (event_id == WIFI_EVENT_AP_STADISCONNECTED)
     {
         ESP_LOGI(WIFI_TAG, "WIFI_EVENT_AP_STADISCONNECTED");
         wifi_event_ap_stadisconnected_t* event = (wifi_event_ap_stadisconnected_t*) event_data;
         ESP_LOGI(WIFI_TAG, "station "MACSTR" leave, AID=%d",
                  MAC2STR(event->mac), event->aid);
     }
     else if(event_id == WIFI_EVENT_AP_START)
     {
         ESP_LOGI(WIFI_TAG, "WIFI_EVENT_AP_START");
         ota_health_report(OTA_HEALTH_WIFI_AP);
     }
 }
 
 void wifi_network_deinit(void)
 {
     xEventGroupWaitBits(s_wifi_event_group,
                         WIFI_CONNECT_IDLE_BIT,
                         pdFALSE,
                         pdFALSE,
                         portMAX_DELAY);
 
     xEventGroupClearBits(s_wifi_event_group, WIFI_INIT_BIT);
 
     ESP_LOGW(WIFI_TAG, "wifi deinit");
 
     esp_wifi_disconnect();
     esp_err_t err = esp_wifi_stop();
 
     esp_event_handler_unregister(IP_EVENT,
                                     IP_EVENT_STA_GOT_IP,
                                     &wifi_network_event_handler);
     esp_event_handler_unregister(WIFI_EVENT,
                                     ESP_EVENT_ANY_ID,
                                     &wifi_network_event_handler);
     if (err == ESP_ERR_WIFI_NOT_INIT)
     {
         return;
     }
 }
 void wifi_network_restart(void)
 {
     xEventGroupSetBits(s_wifi_event_group, WIFI_INIT_BIT);
     esp_err_t err = esp_wifi_start();
     esp_wifi_disconnect();
     if (err == ESP_ERR_WIFI_NOT_INIT)
     {
         return;
     }
 }
 
 void wifi_network_stop(void)
 {
     xEventGroupClearBits(s_wifi_event_group, WIFI_INIT_BIT);
     esp_wifi_stop();
 }
 
 void wifi_network_start(void)
 {
     xEventGroupSetBits(s_wifi_event_group, WIFI_INIT_BIT);
     esp_err_t err = esp_wifi_start();
     if (err == ESP_ERR_WIFI_NOT_INIT)
     {
         ESP_LOGE(WIFI_TAG, "wifi failed to start");
         return;
     }
 }
 
 bool wifi_network_is_connected(void)
 {
     EventBits_t ux_bits;
     if(s_wifi_event_group != NULL)
     {
         ux_bits = xEventGroupGetBits(s_wifi_event_group);
 
         return (ux_bits & WIFI_CONNECTED_BIT);
     }
     else return 0;
 }
 
 static void wifi_conn_task(void *pvParameters)
 {
     while(1)
     {
         xEventGroupWaitBits(s_wifi_event_group,
                     WIFI_INIT_BIT | WIFI_DISCONNECTED_BIT,
                     pdFALSE,
                     pdTRUE,
                     portMAX_DELAY);

         if (s_wait_awake != NULL)
         {
             s_wait_awake();
         }
         ESP_LOGI(WIFI_TAG, "Trying to connect...");
         xEventGroupClearBits(s_wifi_event_group, WIFI_CONNECT_IDLE_BIT);
         esp_wifi_connect();
         xEventGroupWaitBits(s_wifi_event_group,
                     WIFI_CONNECT_IDLE_BIT,
                     pdFALSE,
                     pdTRUE,
                     portMAX_DELAY);
         vTaskDelay(pdTICKS_TO_MS(connect_delay[s_retry_num++]));
         s_retry_num %= (sizeof(connect_delay)/sizeof(TickType_t));
     }
 }
 
 /* A string into a wifi_config_t field of cap bytes: as strcpy() for any
  * string shorter than the field, and never past its end. */
 static void copy_field(uint8_t *dst, size_t cap, const char *src)
 {
     const size_t n = (src != NULL) ? strnlen(src, cap) : 0;
     if (n > 0)
     {
         memcpy(dst, src, n);
     }
     if (n < cap)
     {
         dst[n] = 0;
     }
 }

 void wifi_network_init(const wifi_network_settings_t *settings)
 {
     if(s_wifi_event_group == NULL)
     {
         s_wifi_event_group = xEventGroupCreate();
         ap_netif = esp_netif_create_default_wifi_ap();

         sta_netif = esp_netif_create_default_wifi_sta();
     }

     if(xEventGroupGetBits(s_wifi_event_group) & WIFI_INIT_BIT)
     {
         return;
     }

     s_sta_got_ip = settings->sta_got_ip;
     s_wait_awake = settings->wait_awake;
     ap_auto_disable = settings->ap_auto_disable;

     const int8_t channel = settings->ap_channel;
     ESP_LOGE(WIFI_TAG, "AP Channel:%d", channel);

     wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
     ESP_ERROR_CHECK(esp_wifi_init(&cfg));

     if(settings->power_save)
     {
         ESP_ERROR_CHECK( esp_wifi_set_ps(WIFI_PS_MIN_MODEM) );
     }
     else
     {
         ESP_ERROR_CHECK( esp_wifi_set_ps(WIFI_PS_NONE) );
     }
 
     esp_event_handler_instance_t instance_any_id;
     esp_event_handler_instance_t instance_got_ip;
     ESP_ERROR_CHECK(esp_event_handler_instance_register(WIFI_EVENT,
                                                         ESP_EVENT_ANY_ID,
                                                         &wifi_network_event_handler,
                                                         NULL,
                                                         &instance_any_id));
     ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT,
                                                         IP_EVENT_STA_GOT_IP,
                                                         &wifi_network_event_handler,
                                                         NULL,
                                                         &instance_got_ip));
     ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
     static wifi_config_t wifi_config_sta = {
         .sta = {
             .ssid = "",
             .password = "",
             /* Setting a password implies station will connect to all security modes including WEP/WPA.
              * However these modes are deprecated and not advisable to be used. Incase your Access point
              * doesn't support WPA2, these mode can be enabled by commenting below line */
             .threshold.authmode = WIFI_AUTH_WPA3_PSK,
             .rm_enabled = 1,
             .btm_enabled = 1,
             .scan_method = WIFI_ALL_CHANNEL_SCAN,
             .sort_method = WIFI_CONNECT_AP_BY_SIGNAL,
             .bssid_set = false,
 
             .pmf_cfg = {
                 .capable = true,
                 .required = false
             },
         },
     };
 
     wifi_config_sta.sta.threshold.authmode = settings->sta_auth_threshold;

     static wifi_config_t wifi_config_ap =
     {
         .ap = {
             .max_connection = 4,
             .authmode = WIFI_AUTH_WPA2_WPA3_PSK
         },
     };
     wifi_config_ap.ap.channel = channel;
 
     if(settings->sta_enabled)
     {
         copy_field(wifi_config_sta.sta.ssid, sizeof(wifi_config_sta.sta.ssid), settings->sta_ssid);
         copy_field(wifi_config_sta.sta.password, sizeof(wifi_config_sta.sta.password),
                    settings->sta_password);
         ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_APSTA));
         ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wifi_config_sta) );
         if(xwifi_handle == NULL)
         {
             /* The core is the project's (SPEC N9); no affinity by default. */
             xTaskCreatePinnedToCore(wifi_conn_task, "wifi_conn_task", 4096, (void*)AF_INET, 5,
                                     &xwifi_handle, web_ota_core());
         }
     }
     else
     {
         ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_AP));
     }



     copy_field(wifi_config_ap.ap.ssid, sizeof(wifi_config_ap.ap.ssid), settings->ap_ssid);
     copy_field(wifi_config_ap.ap.password, sizeof(wifi_config_ap.ap.password),
                settings->ap_password);

     /* Kept here: the netif may keep the pointer it is given. */
     snprintf(s_hostname, sizeof(s_hostname), "%s",
              (settings->hostname != NULL) ? settings->hostname : "");
     esp_err_t hostname_err = esp_netif_set_hostname(sta_netif, s_hostname);
     if (hostname_err == ESP_OK)
     {
         ESP_LOGI(WIFI_TAG, "Hostname set to: %s", s_hostname);
     }
     else
     {
         ESP_LOGE(WIFI_TAG, "Failed to set hostname: %s", esp_err_to_name(hostname_err));
     }

     /* The hotspot's address, which is also its gateway, and netmask are the
      * project's (SPEC N4); vtrux/wican hands it its board's. */
     esp_netif_ip_info_t ipInfo;
     ESP_ERROR_CHECK(esp_netif_str_to_ip4(settings->ap_ip, &ipInfo.ip));
     ESP_ERROR_CHECK(esp_netif_str_to_ip4(settings->ap_ip, &ipInfo.gw));
     ESP_ERROR_CHECK(esp_netif_str_to_ip4(settings->ap_netmask, &ipInfo.netmask));
     esp_netif_dhcps_stop(ap_netif);
     esp_netif_set_ip_info(ap_netif, &ipInfo);
     esp_netif_dhcps_start(ap_netif);
 
     ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &wifi_config_ap));
     ESP_ERROR_CHECK(esp_wifi_set_bandwidth(WIFI_IF_AP, WIFI_BW_HT20));
     ESP_ERROR_CHECK(esp_wifi_start());
     xEventGroupSetBits(s_wifi_event_group, WIFI_INIT_BIT);
     xEventGroupSetBits(s_wifi_event_group, WIFI_DISCONNECTED_BIT);
     xEventGroupSetBits(s_wifi_event_group, WIFI_CONNECT_IDLE_BIT);
 
     ESP_LOGI(WIFI_TAG, "wifi_init finished.");
 
 }
 