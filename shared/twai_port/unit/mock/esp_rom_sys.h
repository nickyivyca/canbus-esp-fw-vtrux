/* Host stand-in for esp_rom_sys.h: the restart stop's 2 us wait (T12),
 * recorded by the stub, which may change the scripted status at a given
 * wait (stub.h); and the ROM's reset of a core, which the S3 restart stop
 * must not call (T12, the user, 2026-12-01): the stub records any call. */
#ifndef MOCK_ESP_ROM_SYS_H
#define MOCK_ESP_ROM_SYS_H
#include <stdint.h>
void esp_rom_delay_us(uint32_t us);
void esp_rom_software_reset_cpu(int cpu_no);
#endif
