// The host side of firmware/main/board_io.h: the console capture its host
// definitions (board_io_host.cpp) write into, and the knobs a test sets.
//
// board_io.h is the firmware's one platform layer for time and the USB
// console since the Arduino removal (spec 9, "The interposer builds on
// ESP-IDF v5.4.2 with no Arduino component"). Without ESP_PLATFORM it only
// declares; board_io_host.cpp defines every call:
// - time on the virtual clock (host_clock.h): now_us() and now_ms() are
//   its microseconds and milliseconds cut to 32 bits, as on the board;
//   delay_ms() and delay_us() ADVANCE it, so a timeout is reachable in a
//   test and nothing sleeps;
// - the console as board_io.h gives it on the board (spec 8.3): nothing
//   before con_begin() or after a refused one; output kept per line and
//   handed on whole at its '\n'; a line the host does not take is dropped
//   whole, and con_ready() is false from then until a line is taken;
//   con_ready() also needs USB plugged in; con_read_byte() never waits.
//
// The capture replaces the Arduino shim's capturing Serial (Arduino.h,
// retired with the Arduino component). test_event_layout reads it.

#pragma once

#include <stddef.h>
#include <string>

namespace hostcon {

struct State {
  // Knobs, set by a test.
  bool begin_ok = true;   // con_begin() succeeds
  bool plugged = true;    // USB plugged in (the driver's start-of-frame)
  bool host_takes = true; // the host reads, so each whole line is taken
  std::string in;         // bytes the host sent, read by con_read_byte()

  // What the console did.
  bool begun = false;        // con_begin() called and it succeeded
  size_t ring_bytes = 0;     // con_begin()'s TX ring size
  bool last_dropped = false; // the last whole line was dropped
  std::string pending;       // the line being kept, up to its '\n'
  std::string out;           // every line taken, whole, in order
  unsigned lines_taken = 0;
  unsigned lines_dropped = 0;
};

// The one console's state.
State& state();

// Back to the start: no con_begin() yet, nothing kept, taken or sent, the
// knobs at their defaults.
void reset();

// Shorthand for state().out.
std::string& out();

}  // namespace hostcon
