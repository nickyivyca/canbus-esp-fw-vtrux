/* Host stand-in for esp_err.h: the codes state_copy uses, ESP-IDF v5.4.2's
 * values. */
#ifndef MOCK_ESP_ERR_H
#define MOCK_ESP_ERR_H
typedef int esp_err_t;
#define ESP_OK                  0
#define ESP_ERR_NO_MEM          0x101
#define ESP_ERR_INVALID_ARG     0x102
#endif
