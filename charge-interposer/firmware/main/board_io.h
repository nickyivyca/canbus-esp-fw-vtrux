// The firmware's one platform layer for time and the USB console (spec 9,
// "The interposer builds on ESP-IDF v5.4.2 with no Arduino component"; the
// charge-interposer reviewer accepted the plan 2026-12-04, go 2026-12-05).
// It replaces the Arduino core's millis(), micros(), delay(),
// delayMicroseconds() and Serial.
//
// This header only declares. On the board, board_io.cpp defines every call
// with ESP-IDF. Without ESP-IDF (the tester's host build of main.cpp), the
// host harness defines the calls main.cpp makes, on its virtual clock.
//
// TIME. now_ms() and now_us() are the 64-bit esp_timer clock, cut to 32
// bits, as Arduino's millis() and micros() were, so every wrap and every
// difference is the same as before. delay_ms() blocks the calling task
// (vTaskDelay, 1 tick = 1 ms, CONFIG_FREERTOS_HZ 1000). delay_us() is a busy
// wait (esp_rom_delay_us), as delayMicroseconds() was.
//
// THE CONSOLE (spec 8.3) is ESP-IDF's USB Serial/JTAG driver
// (esp_driver_usb_serial_jtag). It never waits on the host:
// - Output is kept per line. A line is handed to the driver whole when its
//   '\n' is printed, with a wait of 0 ticks. The driver's TX ring is a byte
//   ring, and with 0 ticks xRingbufferSend() takes the whole line or none
//   of it. So a host that does not read loses whole lines, and the bridge
//   never waits. This replaces the Arduino core's 1 ms HWCDC timeout,
//   which waited up to 1 ms once each time a host stopped reading and could
//   cut a line.
// - The zero-length packet after a burst is the driver's own. In ESP-IDF
//   v5.4.2, components/esp_driver_usb_serial_jtag/src/usb_serial_jtag.c,
//   lines 117-122: when the host has taken the last packet and the ring is
//   empty, the interrupt handler flushes the empty FIFO again, which sends
//   the zero-length packet that ends the transfer. That is the rule
//   usb_zlp.h coded before (charge-interposer reviewer, 2026-11-28), so
//   usb_zlp.h is gone.
// - con_ready() is true while USB is plugged in (the driver's
//   start-of-frame check, usb_serial_jtag_is_connected()) and the last line
//   was not dropped. It is false from a dropped line until a line is taken
//   again. Arduino's (bool)Serial was the same two parts: plugged, and a
//   flag cleared when a write timed out and set when the host took data.
//
// Only one task uses the console: the task that runs setup() and loop()
// (app_task.cpp). The line buffer is not locked.

#pragma once

#include <stddef.h>
#include <stdint.h>

namespace interposer {

// Time.
uint32_t now_ms();
uint32_t now_us();
void delay_ms(uint32_t ms);
void delay_us(uint32_t us);

// The console. con_begin() installs the driver with a TX ring of
// tx_ring_bytes; false if ESP-IDF refused it, and every later call then
// does nothing. Before con_begin(), every call does nothing.
bool con_begin(size_t tx_ring_bytes);
// printf to the console, kept until its line ends (above).
void con_printf(const char* fmt, ...) __attribute__((format(printf, 1, 2)));
// The text, kept until its line ends.
void con_print(const char* s);
// The text and "\r\n", the end Arduino's println() gave.
void con_println(const char* s);
// One byte the host sent, or -1 if none is waiting. Never waits.
int con_read_byte();
// USB plugged in and the last line not dropped (above).
bool con_ready();

#ifdef ESP_PLATFORM
// For the s3probe test image only, whose host reads every answer: write
// n bytes as one, waiting up to wait_ms for room. The whole of it or
// nothing; true if written. Not line-kept: call it with nothing pending.
bool con_write_wait(const char* s, size_t n, uint32_t wait_ms);
// For the s3probe test image only: wait up to wait_ms until the driver has
// sent everything and the zero-length packet. True if it did.
bool con_wait_tx_done(uint32_t wait_ms);
#endif

}  // namespace interposer
