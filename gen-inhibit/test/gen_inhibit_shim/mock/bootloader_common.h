/*
 * Mock bootloader_common.h. gen_inhibit.c hashes the bootloader at 0x0 for the
 * page's boot_sha256 (spec 11, "The page names the bootloader"): it takes the
 * image's length from esp_image_get_metadata() and hashes that many bytes with
 * bootloader_common_get_sha256_of_partition(). Only what it uses is mocked,
 * with the real names, types and values (ESP-IDF v5.4.2 bootloader_common.h,
 * esp_image_format.h, esp_flash_partitions.h; CONFIG_BOOTLOADER_OFFSET_IN_FLASH
 * 0x0 and CONFIG_PARTITION_TABLE_OFFSET 0x8000, as the project's sdkconfig).
 * shim_harness.c answers both calls; ft_set_boot_image() stages what they
 * answer, and ft_boot_calls() counts them.
 */
#ifndef MOCK_BOOTLOADER_COMMON_H
#define MOCK_BOOTLOADER_COMMON_H

#include <stdint.h>
#include "esp_err.h"

#define PART_TYPE_APP  0x00
#define PART_TYPE_DATA 0x01

#define ESP_BOOTLOADER_OFFSET      0x0
#define ESP_PARTITION_TABLE_OFFSET 0x8000
#define ESP_BOOTLOADER_SIZE (ESP_PARTITION_TABLE_OFFSET - ESP_BOOTLOADER_OFFSET)

typedef struct {
    uint32_t offset;
    uint32_t size;
} esp_partition_pos_t;

/* The real struct has more fields; image_len is the one read. */
typedef struct {
    uint32_t start_addr;
    uint32_t image_len;
} esp_image_metadata_t;

esp_err_t esp_image_get_metadata(const esp_partition_pos_t *part,
                                 esp_image_metadata_t *metadata);
esp_err_t bootloader_common_get_sha256_of_partition(uint32_t address,
                                                    uint32_t size, int type,
                                                    uint8_t *out_sha_256);

#endif
