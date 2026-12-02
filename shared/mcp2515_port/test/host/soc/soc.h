/* soc/soc.h for host builds on the MCP2515 fake: BIT(), REG_READ() and
 * REG_WRITE(). ESP-IDF's dereference the address; here they are calls into
 * the fake, which answers for the GPIO, IO MUX and RTC_CNTL registers it
 * models (soc/gpio_reg.h, soc/io_mux_reg.h, soc/rtc_cntl_reg.h) and counts
 * every other address (mcp_fake_idf_reg_unknown()). */
#ifndef MCP_FAKE_SOC_SOC_H
#define MCP_FAKE_SOC_SOC_H

#include <stdint.h>

#include "soc/reg_base.h"

#ifdef __cplusplus
extern "C" {
#endif

#ifndef BIT
#define BIT(nr) (1UL << (nr))
#endif

uint32_t mcp_fake_idf_reg_read(uint32_t addr);
void mcp_fake_idf_reg_write(uint32_t addr, uint32_t val);
#define REG_READ(_r) mcp_fake_idf_reg_read((uint32_t)(_r))
#define REG_WRITE(_r, _v) mcp_fake_idf_reg_write((uint32_t)(_r), (uint32_t)(_v))

#ifdef __cplusplus
}
#endif

#endif
