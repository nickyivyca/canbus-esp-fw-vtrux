/* Host stand-in for soc/io_mux_reg.h: each pin's IO MUX register, a token
 * IO_MUX_GPIO0_REG + 4 * pin the stub tells apart, and its input enable. */
#ifndef MOCK_SOC_IO_MUX_REG_H
#define MOCK_SOC_IO_MUX_REG_H
#define IO_MUX_GPIO0_REG    0x1000u
#define FUN_IE              (1u << 9)
#endif
