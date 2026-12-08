// The host definitions of firmware/main/board_io.h, on the virtual clock,
// with the console captured (board_io_host.h has the model). Linked into
// every host_bridge test (run.sh globs every non-test .cpp here); a test
// that never calls a board_io.h function is not changed by it.

#include "board_io.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "board_io_host.h"
#include "host_clock.h"

namespace hostcon {

State& state() {
  static State s;
  return s;
}

void reset() { state() = State(); }

std::string& out() { return state().out; }

}  // namespace hostcon

namespace {

// Text to the console: kept, and each whole line ending in '\n' handed on
// as one, taken or dropped whole (board_io.h, "THE CONSOLE").
void keep(const char* s, size_t n) {
  hostcon::State& c = hostcon::state();
  if (!c.begun) return;
  for (size_t i = 0; i < n; i++) {
    c.pending += s[i];
    if (s[i] != '\n') continue;
    if (c.host_takes) {
      c.out += c.pending;
      c.lines_taken++;
      c.last_dropped = false;
    } else {
      c.lines_dropped++;
      c.last_dropped = true;
    }
    c.pending.clear();
  }
}

}  // namespace

namespace interposer {

uint32_t now_us() { return (uint32_t)hostclock::micros(); }

uint32_t now_ms() { return (uint32_t)(hostclock::micros() / 1000u); }

void delay_ms(uint32_t ms) { hostclock::advance((uint64_t)ms * 1000u); }

void delay_us(uint32_t us) { hostclock::advance(us); }

bool con_begin(size_t tx_ring_bytes) {
  hostcon::State& c = hostcon::state();
  c.ring_bytes = tx_ring_bytes;
  c.begun = c.begin_ok;
  return c.begun;
}

void con_printf(const char* fmt, ...) {
  if (!hostcon::state().begun) return;
  va_list ap;
  va_start(ap, fmt);
  va_list ap2;
  va_copy(ap2, ap);
  const int n = vsnprintf(nullptr, 0, fmt, ap);
  va_end(ap);
  if (n > 0) {
    std::string buf((size_t)n + 1, '\0');
    vsnprintf(&buf[0], buf.size(), fmt, ap2);
    keep(buf.data(), (size_t)n);
  }
  va_end(ap2);
}

void con_print(const char* s) { keep(s, strlen(s)); }

void con_println(const char* s) {
  keep(s, strlen(s));
  keep("\r\n", 2);
}

int con_read_byte() {
  hostcon::State& c = hostcon::state();
  if (!c.begun || c.in.empty()) return -1;
  const unsigned char b = (unsigned char)c.in[0];
  c.in.erase(0, 1);
  return b;
}

bool con_ready() {
  const hostcon::State& c = hostcon::state();
  return c.begun && c.plugged && !c.last_dropped;
}

}  // namespace interposer
