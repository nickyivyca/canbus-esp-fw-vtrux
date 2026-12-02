#include "host_clock.h"

#include "twai_fake.h"   // the TWAI fake's C++ interface, which includes its C model
#include "test/mcp2515_fake.h"
#include "test/mcp_fake_idf.h"

namespace {
uint8_t g_pins[64];
bool g_pins_set = false;

int64_t mcpNowUs(void* ctx) {
  (void)ctx;
  return (int64_t)mcp_fake_now_us();
}
}  // namespace

namespace hostclock {

uint64_t micros() { return mcp_fake_now_us(); }
uint32_t millis() { return (uint32_t)(mcp_fake_now_us() / 1000u); }

void advance(uint64_t us) { mcp_fake_idf_advance_us(us); }

void powerOn(uint32_t bitrate, uint32_t spi_hz) {
  mcp_fake_idf_reset();
  mcp_fake_power_on(bitrate, spi_hz);
}

bool waitMoves(int64_t deadline_us, void* ctx) {
  (void)ctx;
  const int64_t now = (int64_t)mcp_fake_now_us();
  if (deadline_us > now) advance((uint64_t)(deadline_us - now));
  return true;
}

void joinTwai() {
  twai_fake_set_clock(mcpNowUs, nullptr);
  twai_fake_set_wait_hook(waitMoves, nullptr);
}

}  // namespace hostclock

// Arduino's pin calls (Arduino.h): a plain level per pin, high until
// written. Since the charger port's adoption no chip is behind any pin:
// the port reaches the MCP2515 fake through the ESP-IDF SPI and GPIO calls
// the fake answers.
namespace hostpins {

void mode(uint8_t pin, uint8_t m) {
  (void)pin;
  (void)m;
}

uint8_t get(uint8_t pin) {
  if (!g_pins_set) return 1;
  return pin < sizeof(g_pins) ? g_pins[pin] : 1;
}

void set(uint8_t pin, uint8_t level) {
  if (!g_pins_set) {
    for (unsigned i = 0; i < sizeof(g_pins); i++) g_pins[i] = 1;
    g_pins_set = true;
  }
  if (pin < sizeof(g_pins)) g_pins[pin] = level;
}

}  // namespace hostpins
