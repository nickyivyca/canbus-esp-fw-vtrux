/*
 * fake_c3.h -- what the wican_v3 board layer calls beyond the X2 jammer's
 * fakes (../../../../x2_test_images/jammer/test/fake/fake_idf.h, used by
 * path, unchanged). TEST EQUIPMENT, NOT FOR VEHICLE.
 *
 *  - gpio_reset_pin(): logged "gpio_reset_pin <pin>"; the pin's output is
 *    off and its level unknown (-1) afterwards, as after a real reset;
 *  - gpio_get_level(): logged "gpio_get_level <pin>"; 1 (the jammer reads
 *    no input; the board's Bluetooth-enable input needs it to link);
 *  - REG_WRITE() on the ESP32-C3's GPIO_OUT_W1TS_REG and GPIO_OUT_W1TC_REG
 *    (the addresses are the C3's, ESP-IDF v5.4.2 soc/esp32c3 gpio_reg.h):
 *    logged "reg w1ts <mask hex>" or "reg w1tc <mask hex>", and each pin in
 *    the mask takes level 1 or 0 in fake_gpio_level. Any other register is
 *    logged "reg other ..." and counted in fake_c3_reg_other.
 *
 * Every entry goes into the X2 fakes' call log, fake_log, in call order.
 * fake_reset() clears that log; fake_c3_reset() clears the rest here.
 */
#ifndef FAKE_C3_H
#define FAKE_C3_H

#include <stdint.h>

#include "fake_idf.h"

esp_err_t gpio_reset_pin(gpio_num_t gpio);
int gpio_get_level(gpio_num_t gpio);

#define DR_REG_GPIO_BASE        0x60004000u
#define GPIO_OUT_W1TS_REG       (DR_REG_GPIO_BASE + 0x8u)
#define GPIO_OUT_W1TC_REG       (DR_REG_GPIO_BASE + 0xcu)

void fake_c3_reg_write(uint32_t addr, uint32_t val);
#define REG_WRITE(addr, val)    fake_c3_reg_write((uint32_t)(addr), (uint32_t)(val))

extern int fake_c3_reg_other;

void fake_c3_reset(void);

#endif
