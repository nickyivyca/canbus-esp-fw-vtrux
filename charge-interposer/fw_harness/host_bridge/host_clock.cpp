#include "host_clock.h"

#include "twai_fake.h"   // the TWAI fake's C++ interface, which includes its C model
#include "test/mcp2515_fake.h"
#include "test/mcp_fake_idf.h"

namespace {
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
