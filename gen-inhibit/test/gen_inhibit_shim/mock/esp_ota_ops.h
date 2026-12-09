/*
 * Mock esp_ota_ops.h. gen_inhibit.c reads the running image's state for spec 7
 * condition 10 ("the boot's flash writes are done": the image is not pending
 * verify, 9.1; user 2026-12-08, Q43). Only what it calls is mocked, with the
 * real names and values (ESP-IDF v5.4.2 esp_ota_ops.h, esp_partition.h).
 * shim_harness.c answers both calls; ft_set_image_state() sets the state.
 */
#ifndef MOCK_ESP_OTA_OPS_H
#define MOCK_ESP_OTA_OPS_H

#include "esp_err.h"

typedef struct {
    int label_unused;
} esp_partition_t;

typedef enum {
    ESP_OTA_IMG_NEW            = 0x0U,
    ESP_OTA_IMG_PENDING_VERIFY = 0x1U,
    ESP_OTA_IMG_VALID          = 0x2U,
    ESP_OTA_IMG_INVALID        = 0x3U,
    ESP_OTA_IMG_ABORTED        = 0x4U,
    ESP_OTA_IMG_UNDEFINED      = 0xFFFFFFFFU,
} esp_ota_img_states_t;

const esp_partition_t *esp_ota_get_running_partition(void);
esp_err_t esp_ota_get_state_partition(const esp_partition_t *partition,
                                      esp_ota_img_states_t *ota_state);

#endif
