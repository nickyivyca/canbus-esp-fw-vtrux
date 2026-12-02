/* esp_rom_sys.h for host builds on the MCP2515 fake: esp_rom_delay_us() and
 * esp_rom_get_cpu_ticks_per_us(), ESP-IDF v5.4.2's signatures
 * (components/esp_rom/include/esp_rom_sys.h). */
#ifndef MCP_FAKE_ESP_ROM_SYS_H
#define MCP_FAKE_ESP_ROM_SYS_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
void esp_rom_delay_us(uint32_t us);
uint32_t esp_rom_get_cpu_ticks_per_us(void);
#ifdef __cplusplus
}
#endif

#endif
