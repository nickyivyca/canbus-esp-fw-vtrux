/* soc/io_mux_reg.h for host builds on the MCP2515 fake: the ESP32-S3's IO
 * MUX pad registers and their fields, ESP-IDF v5.4.2's
 * (components/soc/esp32s3/register/soc/io_mux_reg.h). Pad n's register is
 * IO_MUX_GPIO0_REG + 4 * n. */
#ifndef MCP_FAKE_SOC_IO_MUX_REG_H
#define MCP_FAKE_SOC_IO_MUX_REG_H

#include "soc/soc.h"

#define FUN_PD (BIT(7))
#define FUN_PU (BIT(8))
#define FUN_IE (BIT(9))
#define FUN_IE_S 9
#define MCU_SEL 0x7
#define MCU_SEL_S 12
#define PIN_FUNC_GPIO 1
#define PERIPHS_IO_MUX_GPIO0_U (REG_IO_MUX_BASE + 0x04)
#define IO_MUX_GPIO0_REG PERIPHS_IO_MUX_GPIO0_U

#endif
