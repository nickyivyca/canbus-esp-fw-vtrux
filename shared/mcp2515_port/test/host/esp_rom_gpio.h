/* esp_rom_gpio.h for host builds on the MCP2515 fake: the two ROM calls
 * the port's restart stop makes, ESP-IDF v5.4.2's signatures
 * (components/esp_rom/include/esp_rom_gpio.h). */
#ifndef MCP_FAKE_ESP_ROM_GPIO_H
#define MCP_FAKE_ESP_ROM_GPIO_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
void esp_rom_gpio_pad_select_gpio(uint32_t iopad_num);
void esp_rom_gpio_connect_out_signal(uint32_t gpio_num, uint32_t signal_idx, bool out_inv, bool oen_inv);
#ifdef __cplusplus
}
#endif

#endif
