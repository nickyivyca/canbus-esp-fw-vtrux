/* esp_attr.h for host builds on the MCP2515 fake: the placement
 * attributes, empty on the host. */
#ifndef MCP_FAKE_ESP_ATTR_H
#define MCP_FAKE_ESP_ATTR_H

#define IRAM_ATTR
#define DRAM_ATTR
#define RTC_NOINIT_ATTR
#define NOINLINE_ATTR __attribute__((noinline))
#define FORCE_INLINE_ATTR static inline __attribute__((always_inline))

#endif
