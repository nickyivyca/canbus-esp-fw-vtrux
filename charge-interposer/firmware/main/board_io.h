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
// THE CONSOLE (spec 8.3: "output a host is not reading is dropped rather
// than held, after at most 2 ms once each time a host stops reading") is
// the S3's USB Serial/JTAG, driven here at register level
// (hal/usb_serial_jtag_ll.h). ESP-IDF's driver is not used for it: its TX
// ring keeps what a host does not read, with no call to empty it, and sends
// it to the next host that opens the port (charge-interposer reviewer,
// 2026-12-05: run bench_pair3_04c156e0 got a line 135 s old at the open).
// - Output is kept per line. A line goes whole into this file's TX ring
//   when its '\n' is printed, or is dropped whole: when no host reads, or
//   when the ring has no room. The printing task never waits.
// - The feed, a periodic esp_timer every 0.5 ms on the esp_timer task
//   (CPU0), moves the ring to the 64-byte FIFO, one packet per tick, and
//   tells whether a host reads. A host reads from when it takes a packet.
//   It has stopped when a packet stays in the FIFO for 1.4 ms, which the
//   third tick after the hand-over sees. Then the feed drops the whole
//   ring, and every line after is dropped as printed. So output is dropped
//   at most 2 ms (one tick, then three) after the host's last read, if the
//   esp_timer task runs on time, and nothing waits.
// - Nothing printed while no host reads reaches a host that opens later.
//   When a host takes the packet that waited, the feed drops the ring again
//   before it sends anything. Data goes to the FIFO only in the tick that
//   saw the host take the packet before it. After an idle time the feed
//   first sends a zero-length packet, the probe, which no host shows to its
//   reader. So what waits in the FIFO for a host that stopped is the probe,
//   or at most one packet of output handed to the FIFO within one tick
//   after the host's last read. That packet stays: the S3's serial IN
//   endpoint has no reset short of resetting the whole USB device
//   (board_io.cpp gives the registers). It is spec 8.3's one exception
//   (user, 2026-12-06): the host reads it first when it reads again, and
//   the feed sends a line break before the next line, so the fragment is a
//   line of its own and the line after it is whole. The break is "\n"
//   alone, as the bridge's lines end. None if the last byte sent was
//   already '\n'.
// - The zero-length packet that ends a transfer whose last packet was a
//   full 64 bytes is the feed's: when the host has taken it and the ring is
//   empty. That is the rule usb_zlp.h coded before (charge-interposer
//   reviewer, 2026-11-28).
// - Commands are read from the RX FIFO itself, one byte per call.
// - con_ready() is true while USB is plugged in (ESP-IDF's start-of-frame
//   check, usb_serial_jtag_is_connected()), a host reads, and the last line
//   was not dropped. Arduino's (bool)Serial was the same: plugged, and a
//   flag set when the host took data and cleared when a write timed out.
//
// Only one task prints: the task that runs setup() and loop()
// (app_task.cpp). The line buffer is not locked. The ring has one writer
// on each side, through atomics.
//
// The s3probe test image is the exception: its host reads every answer, so
// its console (con_begin_waiting()) is ESP-IDF's driver, and its writes wait
// for room.

#pragma once

#include <stddef.h>
#include <stdint.h>

namespace interposer {

// Time.
uint32_t now_ms();
uint32_t now_us();
void delay_ms(uint32_t ms);
void delay_us(uint32_t us);

// The console. con_begin() makes the TX ring of tx_ring_bytes and starts
// the feed; false if ESP-IDF refused either, and every later call then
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
// USB plugged in, a host reading and the last line not dropped (above).
bool con_ready();

#ifdef ESP_PLATFORM
// For the s3probe test image only, in place of con_begin(): ESP-IDF's
// driver with a TX ring of tx_ring_bytes. con_read_byte() works on it, and
// the line calls above do nothing.
bool con_begin_waiting(size_t tx_ring_bytes);
// For the s3probe test image only, whose host reads every answer: write
// n bytes as one, waiting up to wait_ms for room. The whole of it or
// nothing; true if written. Not line-kept: call it with nothing pending.
bool con_write_wait(const char* s, size_t n, uint32_t wait_ms);
// For the s3probe test image only: wait up to wait_ms until the driver has
// sent everything and the zero-length packet. True if it did.
bool con_wait_tx_done(uint32_t wait_ms);
#endif

}  // namespace interposer
