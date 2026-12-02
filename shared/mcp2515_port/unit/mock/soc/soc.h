/* Host stand-in for soc/soc.h: register reads and writes go to the stub,
 * which tells the registers apart by the tokens the other soc/ stand-ins
 * give as addresses (stub.h). */
#ifndef MOCK_SOC_SOC_H
#define MOCK_SOC_SOC_H
#include <stdint.h>
uint32_t stub_reg_read(uint32_t reg);
void stub_reg_write(uint32_t reg, uint32_t value);
#define REG_READ(reg) stub_reg_read((uint32_t)(reg))
#define REG_WRITE(reg, v) stub_reg_write((uint32_t)(reg), (uint32_t)(v))
#define BIT(n) (1u << (n))
#endif
