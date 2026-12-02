/* soc/reg_base.h for host builds on the MCP2515 fake: the ESP32-S3's base
 * addresses the port's restart stop reaches, ESP-IDF v5.4.2's
 * (components/soc/esp32s3/register/soc/reg_base.h). */
#ifndef MCP_FAKE_SOC_REG_BASE_H
#define MCP_FAKE_SOC_REG_BASE_H

#define DR_REG_GPIO_BASE 0x60004000
#define DR_REG_RTCCNTL_BASE 0x60008000
#define DR_REG_IO_MUX_BASE 0x60009000
#define REG_IO_MUX_BASE DR_REG_IO_MUX_BASE

#endif
