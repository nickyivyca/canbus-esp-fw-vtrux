// The harness's own test of board_io_host.cpp, the host definitions of
// firmware/main/board_io.h (the Arduino removal, spec 9; the console's
// model is spec 8.3 as board_io.h gives it on the board). Its can-fail is
// ../../harness_checks/board_io_host_mutations.py: each mutant of
// board_io_host.cpp must fail it.
//
// Checked:
// - time: now_us() and now_ms() follow the virtual clock, cut to 32 bits;
//   delay_ms() and delay_us() advance it by exactly that much;
// - before con_begin(), and after a refused one, every console call does
//   nothing: no text kept or taken, no byte read, con_ready() false;
// - con_begin() records the TX ring's size;
// - output is kept until its '\n' and then taken whole; con_println() ends
//   with "\r\n", and con_println("") is the empty line; con_printf()
//   formats, past any fixed buffer's length;
// - a line the host does not take is dropped whole, nothing of it taken
//   later; con_ready() is false from that line until a line is taken;
//   con_ready() is false while unplugged;
// - con_read_byte() gives the host's bytes in order, then -1.

#include <stdint.h>
#include <stdio.h>
#include <string>

#include "board_io.h"
#include "board_io_host.h"
#include "host_clock.h"

namespace {

int failures = 0;

void check(bool ok, const std::string& what) {
  printf("  %s  %s\n", ok ? "ok  " : "FAIL", what.c_str());
  if (!ok) failures++;
}

using namespace interposer;

void time_cases() {
  const uint64_t t0 = hostclock::micros();
  check(now_us() == (uint32_t)t0, "now_us() is the clock's microseconds");
  check(now_ms() == (uint32_t)(t0 / 1000u), "now_ms() is its milliseconds");
  delay_ms(5);
  check(hostclock::micros() == t0 + 5000, "delay_ms(5) advances 5000 us (" +
            std::to_string(hostclock::micros() - t0) + ")");
  delay_us(7);
  check(hostclock::micros() == t0 + 5007, "delay_us(7) advances 7 us");
  delay_us(0);
  delay_ms(0);
  check(hostclock::micros() == t0 + 5007, "a zero delay advances nothing");
  // Past 2^32 us (71.6 min): now_us() wraps as the board's 32-bit cut of
  // esp_timer does, now_ms() does not yet.
  const uint64_t target = (1ull << 32) + 1234;
  hostclock::advance(target - hostclock::micros());
  check(hostclock::micros() == target, "the clock reaches 2^32 + 1234 us");
  check(now_us() == 1234u, "now_us() wraps at 2^32 (" +
            std::to_string(now_us()) + ")");
  check(now_ms() == (uint32_t)(target / 1000u), "now_ms() is the clock's "
        "milliseconds past 2^32 us (" + std::to_string(now_ms()) + ")");
}

void before_begin_cases() {
  hostcon::reset();
  hostcon::state().in = "x";
  con_print("a\n");
  con_println("b");
  con_printf("%d\n", 1);
  check(hostcon::out().empty() && hostcon::state().pending.empty(),
        "before con_begin() nothing is kept or taken");
  check(con_read_byte() == -1, "before con_begin() no byte is read");
  check(!con_ready(), "before con_begin() con_ready() is false");

  hostcon::reset();
  hostcon::state().begin_ok = false;
  check(!con_begin(2048), "a refused con_begin() returns false");
  hostcon::state().in = "x";
  con_println("b");
  check(hostcon::out().empty() && hostcon::state().pending.empty(),
        "after a refused con_begin() nothing is kept or taken");
  check(con_read_byte() == -1, "after a refused con_begin() no byte is read");
  check(!con_ready(), "after a refused con_begin() con_ready() is false");
}

void line_cases() {
  hostcon::reset();
  check(con_begin(2048), "con_begin(2048) succeeds");
  check(hostcon::state().ring_bytes == 2048, "the TX ring's size is kept");
  check(con_ready(), "plugged, begun and nothing dropped: con_ready()");

  con_print("ab");
  check(hostcon::out().empty(), "a part line is kept, not taken");
  con_print("c\n");
  check(hostcon::out() == "abc\n", "the line is taken whole at its '\\n': '" +
            hostcon::out() + "'");
  hostcon::out().clear();
  con_println("x");
  check(hostcon::out() == "x\r\n", "con_println() ends with \\r\\n");
  hostcon::out().clear();
  con_println("");
  check(hostcon::out() == "\r\n", "con_println(\"\") is the empty line");
  hostcon::out().clear();
  con_printf("%d-%s\n", 5, "y");
  check(hostcon::out() == "5-y\n", "con_printf() formats: '" +
            hostcon::out() + "'");
  hostcon::out().clear();
  const std::string longl(3000, 'z');
  con_printf("%s\n", longl.c_str());
  check(hostcon::out() == longl + "\n", "a 3000-character con_printf() line "
        "is taken whole (" + std::to_string(hostcon::out().size()) + ")");
  hostcon::out().clear();
  con_print("p\nq\n");
  check(hostcon::out() == "p\nq\n" && hostcon::state().lines_taken == 7,
        "two lines in one call are two lines (" +
            std::to_string(hostcon::state().lines_taken) + " taken in all)");
}

void drop_cases() {
  hostcon::reset();
  con_begin(2048);
  con_print("kept ");
  hostcon::state().host_takes = false;
  con_println("lost");
  check(hostcon::out().empty() && hostcon::state().lines_dropped == 1,
        "a line the host does not take is dropped whole");
  check(!con_ready(), "after a dropped line con_ready() is false");
  con_print("half");
  hostcon::state().host_takes = true;
  check(!con_ready(), "con_ready() stays false until a line is taken");
  con_println(" line");
  check(hostcon::out() == "half line\r\n", "the next line is taken whole, "
        "nothing of the dropped one: '" + hostcon::out() + "'");
  check(con_ready(), "a line taken: con_ready() again");
  hostcon::state().plugged = false;
  check(!con_ready(), "unplugged: con_ready() is false");
  hostcon::state().plugged = true;
  check(con_ready(), "plugged again: con_ready()");
}

void read_cases() {
  hostcon::reset();
  con_begin(2048);
  check(con_read_byte() == -1, "nothing sent: -1");
  hostcon::state().in = std::string("h\xffi", 3);
  const int a = con_read_byte(), b = con_read_byte(), c = con_read_byte();
  check(a == 'h' && b == 0xff && c == 'i', "the host's bytes in order, "
        "0xff as 255");
  check(con_read_byte() == -1, "then -1");
}

}  // namespace

int main() {
  hostclock::powerOn();
  time_cases();
  before_begin_cases();
  line_cases();
  drop_cases();
  read_cases();
  printf("\ntest_board_io_host: %s\n",
         failures ? (std::to_string(failures) + " FAILED").c_str()
                  : "all checks OK");
  return failures ? 1 : 0;
}
