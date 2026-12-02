/* Host stand-in for esp_rom_sys.h: the delay, which advances the stub's
 * clock, and the CPU's ticks per microsecond for the restart stop's time. */
#ifndef MOCK_ESP_ROM_SYS_H
#define MOCK_ESP_ROM_SYS_H
#include <stdint.h>
void esp_rom_delay_us(uint32_t us);
uint32_t esp_rom_get_cpu_ticks_per_us(void);
#endif
