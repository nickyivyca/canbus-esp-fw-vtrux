// The virtual clock of the host_bridge tests: the MCP2515 fake's
// (shared/mcp2515_port/test, M14), since the charger port's adoption
// (tester, 2026-12-02). Until then it was this folder's own chip model's.
//
// ONE clock serves micros() and millis() (and board_io.h's now_us() and
// now_ms()), the MCP2515 fake's chip and
// ESP-IDF side, and, through joinTwai(), the TWAI fake, so no two parts of
// a test can disagree about when something happened -- which matters here
// because the abort bound is 366 us and the age-out is 100 ms, and a test
// has to reason about both in the same run.
//
// Nothing advances time by itself. The test grants it (advance()), and
// board_io.h's delay_ms() / delay_us() (board_io_host.cpp; Arduino's
// delay() / delayMicroseconds() until the Arduino removal), vTaskDelay(),
// esp_rom_delay_us() through
// the TWAI fake's wait hook, and each SPI byte (8 bits at the SPI clock)
// spend it. A polling loop that never gets a grant spins forever rather
// than quietly passing, which is the behaviour we want: it is a real hang,
// and it should look like one.

#pragma once

#include <stdint.h>

namespace hostclock {

uint64_t micros();
uint32_t millis();

// Advance, driving the MCP2515 fake as time passes
// (mcp_fake_idf_advance_us()), so a frame finishing mid-advance is seen at
// the right moment. The TWAI fake catches up at its next call.
void advance(uint64_t us);

// A fresh MCP2515 fake: its ESP-IDF side at its defaults
// (mcp_fake_idf_reset(): the x2's port 1 on SPI2, no bus, the code on core
// 0 of two) and the chip at power-on with the clock at 0
// (mcp_fake_power_on()), on a segment of `bitrate`, its SPI bytes timed at
// `spi_hz`. Once per test process, before anything else touches either
// fake.
void powerOn(uint32_t bitrate = 500000, uint32_t spi_hz = 10000000);

// The TWAI fake on this clock: twai_fake_set_clock() to the MCP2515 fake's
// microseconds, and a wait hook that advances this clock to each busy
// wait's deadline, so esp_rom_delay_us() (the TWAI fake's, idf_join.cpp)
// moves time for both fakes. Again after each TWAI fake reset that clears
// them; a test may then set its own hook.
void joinTwai();

// The wait hook joinTwai() sets: advance() to the deadline, then true.
bool waitMoves(int64_t deadline_us, void* ctx);

}  // namespace hostclock
