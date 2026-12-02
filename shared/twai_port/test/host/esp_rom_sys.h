/* Minimal host esp_rom_sys.h for builds on the twai_port fake with no stand-in
 * of their own (test/README.md, "Headers"): esp_rom_delay_us(), as ESP-IDF
 * v5.4.1 declares it (components/esp_rom/include/esp_rom_sys.h). twai_fake.c
 * implements it on the fake's clock, so a busy wait in the code under test
 * moves time as it does on the chip (twai_fake.h, "Busy waits"). And
 * esp_rom_software_reset_cpu(), as ESP-IDF v5.4.2 declares it (same file):
 * the S3's restart stop must not call it (twai_port T12, user 2026-12-01,
 * replacing the reset of 2026-11-28); twai_fake.c counts each call, so a
 * stop that still calls it builds and fails a case (twai_fake.h, "Two
 * cores"). */
#ifndef TWAI_FAKE_HOST_ESP_ROM_SYS_H
#define TWAI_FAKE_HOST_ESP_ROM_SYS_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
void esp_rom_delay_us(uint32_t us);
void esp_rom_software_reset_cpu(int cpu_no);
#ifdef __cplusplus
}
#endif

#endif
