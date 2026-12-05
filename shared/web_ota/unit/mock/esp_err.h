/* Host stand-in for ESP-IDF's esp_err.h (web_ota unit tests). */
#ifndef MOCK_ESP_ERR_H
#define MOCK_ESP_ERR_H
#include <stdio.h>
#include <stdlib.h>

typedef int esp_err_t;
#define ESP_OK                      0
#define ESP_FAIL                    -1
#define ESP_ERR_NO_MEM              0x101
#define ESP_ERR_INVALID_ARG         0x102
#define ESP_ERR_INVALID_STATE       0x103
#define ESP_ERR_NOT_FOUND           0x105
#define ESP_ERR_WIFI_NOT_INIT       0x3001
#define ESP_ERR_OTA_VALIDATE_FAILED 0x1503
#define ESP_ERR_HTTPD_HANDLERS_FULL 0xb001

const char *esp_err_to_name(esp_err_t e);

#define ESP_ERROR_CHECK(x) do { esp_err_t e_ = (x); if (e_ != ESP_OK) { \
    fprintf(stderr, "ESP_ERROR_CHECK failed: %s = %d at %s:%d\n", #x, e_, __FILE__, __LINE__); \
    abort(); } } while (0)

#endif
