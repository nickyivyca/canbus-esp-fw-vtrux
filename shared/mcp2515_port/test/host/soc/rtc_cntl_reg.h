/* soc/rtc_cntl_reg.h for host builds on the MCP2515 fake: the ESP32-S3's
 * two registers that hold a core's stall code, and their field shifts,
 * ESP-IDF v5.4.2's (components/soc/esp32s3/register/soc/rtc_cntl_reg.h), as
 * shared/twai_port/test has them. esp_cpu_stall() writes 2 into field C0
 * and 0x21 into field C1 (hal/esp32s3 cpu_utility_ll.h); REG_READ() of
 * either register gives those fields from the fake's model of the cores. */
#ifndef MCP_FAKE_SOC_RTC_CNTL_REG_H
#define MCP_FAKE_SOC_RTC_CNTL_REG_H

#include "soc/soc.h"

#define RTC_CNTL_OPTIONS0_REG (DR_REG_RTCCNTL_BASE + 0x0)
#define RTC_CNTL_SW_CPU_STALL_REG (DR_REG_RTCCNTL_BASE + 0xBC)
#define RTC_CNTL_SW_STALL_PROCPU_C0_S 2
#define RTC_CNTL_SW_STALL_APPCPU_C0_S 0
#define RTC_CNTL_SW_STALL_PROCPU_C1_S 26
#define RTC_CNTL_SW_STALL_APPCPU_C1_S 20

#endif
