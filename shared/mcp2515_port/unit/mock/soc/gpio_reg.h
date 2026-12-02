/* Host stand-in for soc/gpio_reg.h: the GPIO output, enable and input
 * registers the restart stop uses, as tokens the stub tells apart. */
#ifndef MOCK_SOC_GPIO_REG_H
#define MOCK_SOC_GPIO_REG_H
#define GPIO_OUT_W1TS_REG       0x100u
#define GPIO_OUT_W1TC_REG       0x101u
#define GPIO_OUT1_W1TS_REG      0x102u
#define GPIO_OUT1_W1TC_REG      0x103u
#define GPIO_ENABLE_W1TS_REG    0x104u
#define GPIO_ENABLE1_W1TS_REG   0x105u
#define GPIO_IN_REG             0x106u
#define GPIO_IN1_REG            0x107u
#endif
