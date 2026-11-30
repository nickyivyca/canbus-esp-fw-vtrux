// Host stand-in for ESP-IDF's hal/usb_serial_jtag_ll.h: the two calls the
// bench builds' serial code in main.cpp makes (its zero-length USB packet at
// the end of each burst of output, charge-interposer a944b067). Found
// through -I on this folder's parent, ahead of any ESP-IDF path, so
// test_event_layout, which #includes main.cpp built with serial, compiles
// main.cpp as it ships.
//
// No spec rule rests on the zero-length packet (the charge-interposer
// reviewer ruled it implementation inside spec 8.3, 2026-11-28), so no test
// reads these. The FIFO always takes bytes, and a flush is only counted.

#pragma once

#include <stdint.h>

namespace hostusb {
// Flushes main.cpp asked for. Read by nothing; kept so a debugger or a
// later test can see the call happened.
inline uint32_t& flushes() {
  static uint32_t n = 0;
  return n;
}
}  // namespace hostusb

static inline uint32_t usb_serial_jtag_ll_txfifo_writable(void) { return 1; }
static inline void usb_serial_jtag_ll_txfifo_flush(void) { hostusb::flushes()++; }
