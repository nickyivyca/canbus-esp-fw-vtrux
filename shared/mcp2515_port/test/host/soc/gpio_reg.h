/* soc/gpio_reg.h for host builds on the MCP2515 fake: the ESP32-S3's GPIO
 * output, output-enable and input registers, ESP-IDF v5.4.2's addresses
 * (components/soc/esp32s3/register/soc/gpio_reg.h). Bit n of the first set
 * is GPIO n; of the *1* set, GPIO 32 + n. */
#ifndef MCP_FAKE_SOC_GPIO_REG_H
#define MCP_FAKE_SOC_GPIO_REG_H

#include "soc/soc.h"

#define GPIO_OUT_REG (DR_REG_GPIO_BASE + 0x4)
#define GPIO_OUT_W1TS_REG (DR_REG_GPIO_BASE + 0x8)
#define GPIO_OUT_W1TC_REG (DR_REG_GPIO_BASE + 0xC)
#define GPIO_OUT1_REG (DR_REG_GPIO_BASE + 0x10)
#define GPIO_OUT1_W1TS_REG (DR_REG_GPIO_BASE + 0x14)
#define GPIO_OUT1_W1TC_REG (DR_REG_GPIO_BASE + 0x18)
#define GPIO_ENABLE_REG (DR_REG_GPIO_BASE + 0x20)
#define GPIO_ENABLE_W1TS_REG (DR_REG_GPIO_BASE + 0x24)
#define GPIO_ENABLE_W1TC_REG (DR_REG_GPIO_BASE + 0x28)
#define GPIO_ENABLE1_REG (DR_REG_GPIO_BASE + 0x2C)
#define GPIO_ENABLE1_W1TS_REG (DR_REG_GPIO_BASE + 0x30)
#define GPIO_ENABLE1_W1TC_REG (DR_REG_GPIO_BASE + 0x34)
#define GPIO_IN_REG (DR_REG_GPIO_BASE + 0x3C)
#define GPIO_IN1_REG (DR_REG_GPIO_BASE + 0x40)

#endif
