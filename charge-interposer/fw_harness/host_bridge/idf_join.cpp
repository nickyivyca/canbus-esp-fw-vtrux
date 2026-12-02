// The ESP-IDF calls both host fakes define, defined once (tester,
// 2026-12-02, for the charger port's adoption; the clash scoped that day).
//
// shared/twai_port/test's twai_fake.c and shared/mcp2515_port/test's
// mcp_fake_idf.c each define esp_rom_delay_us(), esp_cpu_stall(),
// esp_cpu_unstall(), esp_cpu_get_core_id() and a weak
// esp_timer_get_time(). l2_build.sh compiles each fake with those five
// renamed, hb_twai_* and hb_mcp_*, and this file gives the real names:
//
//   - esp_rom_delay_us() and esp_timer_get_time() are the TWAI fake's. Its
//     clock is the MCP2515 fake's (hostclock::joinTwai(), host_clock.cpp),
//     so a busy wait is timed on the one clock, and it moves that clock
//     through the TWAI fake's wait hook, which joinTwai() sets and a test
//     may replace (test_l2_bridge's switch-fallback-can-fail replaces it
//     with one that leaves the clock standing). The MCP2515 fake's own
//     busy-wait count is then not kept: no host_bridge test reads it.
//   - esp_cpu_stall() and esp_cpu_unstall() reach both fakes, each of which
//     models the other core for its own port.
//   - esp_cpu_get_core_id() is the TWAI fake's; both fakes start with the
//     code on core 0, and no host_bridge test moves it.
//
// vTaskDelay(), the heap calls and the SPI and GPIO calls are the MCP2515
// fake's alone; the TWAI fake defines none of them.

#include <stdint.h>

extern "C" {

void hb_twai_rom_delay_us(uint32_t us);
int64_t hb_twai_timer_get_time(void);
void hb_twai_cpu_stall(int core);
void hb_twai_cpu_unstall(int core);
int hb_twai_cpu_get_core_id(void);
void hb_mcp_cpu_stall(int core);
void hb_mcp_cpu_unstall(int core);

void esp_rom_delay_us(uint32_t us) { hb_twai_rom_delay_us(us); }

int64_t esp_timer_get_time(void) { return hb_twai_timer_get_time(); }

void esp_cpu_stall(int core) {
  hb_twai_cpu_stall(core);
  hb_mcp_cpu_stall(core);
}

void esp_cpu_unstall(int core) {
  hb_twai_cpu_unstall(core);
  hb_mcp_cpu_unstall(core);
}

int esp_cpu_get_core_id(void) { return hb_twai_cpu_get_core_id(); }

}  // extern "C"
