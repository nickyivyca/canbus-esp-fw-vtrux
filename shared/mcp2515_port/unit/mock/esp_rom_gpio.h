/* Host stand-in for esp_rom_gpio.h: the GPIO matrix and pad calls the
 * restart stop takes its pins with (M12), recorded by the stub, which then
 * drives its chip from the pins. */
#ifndef MOCK_ESP_ROM_GPIO_H
#define MOCK_ESP_ROM_GPIO_H
#include <stdbool.h>
#include <stdint.h>
void esp_rom_gpio_pad_select_gpio(uint32_t iopad_num);
void esp_rom_gpio_connect_out_signal(uint32_t gpio_num, uint32_t signal_idx, bool out_inv, bool oen_inv);
#endif
