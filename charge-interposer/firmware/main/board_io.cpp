// board_io.h's calls on the board, with ESP-IDF v5.4.2 (spec 9, "no
// Arduino"). board_io.h says what each one does and why.

#include "board_io.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <atomic>

#include "driver/usb_serial_jtag.h"
#include "esp_heap_caps.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"
// The S3's register struct, through the LL header, uses compound
// assignments on volatile fields, which C++20 warns about (as the Arduino
// core's HWCDC.cpp did, it is silenced around the include only).
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wvolatile"
#include "hal/usb_serial_jtag_ll.h"
#pragma GCC diagnostic pop

#if CONFIG_FREERTOS_HZ != 1000
#error "board_io: delay_ms() takes 1 tick as 1 ms (CONFIG_FREERTOS_HZ 1000)"
#endif

namespace interposer {

uint32_t now_ms() { return (uint32_t)(esp_timer_get_time() / 1000); }

uint32_t now_us() { return (uint32_t)esp_timer_get_time(); }

void delay_ms(uint32_t ms) { vTaskDelay(pdMS_TO_TICKS(ms)); }

void delay_us(uint32_t us) { esp_rom_delay_us(us); }

namespace {

// The line kept until its '\n'. Longer than any line the firmware prints
// (spec 8.3's longest, an event line, is about 154 bytes). A piece that does
// not fit is written as it is (conPut()).
constexpr size_t CON_LINE_BYTES = 512;
// The USB Serial/JTAG's IN endpoint: one FIFO of 64 bytes.
constexpr uint32_t USJ_EP_BYTES = 64;
// The feed's period (board_io.h, THE CONSOLE).
constexpr uint64_t CON_TICK_US = 500;
// A packet the host has not taken this long after it was handed to the
// FIFO means the host has stopped reading. Below 3 ticks, so the third tick
// after the hand-over sees it even if that tick runs a little early. With
// the tick, output is dropped at most 2 ms after the host's last read
// (board_io.h).
constexpr int64_t CON_STALE_US = 1400;
// The s3probe console's RX ring (con_begin_waiting()): above the driver's
// 64-byte minimum. The host sends only short commands.
constexpr uint32_t CON_RX_RING_BYTES = 256;

enum class Con : uint8_t { DOWN, LINES, WAITING };
Con s_con = Con::DOWN;

// --- the line console (con_begin()) -----------------------------------
// The TX ring, one producer (the task that prints) and one consumer
// (conTick(), on the esp_timer task). s_head and s_tail count bytes since
// con_begin(); they wrap, and head - tail is what is queued. Only the
// producer moves s_head. Only the consumer moves s_tail, to send or to
// drop everything queued.
uint8_t* s_ring = nullptr;
uint32_t s_ring_bytes = 0;
std::atomic<uint32_t> s_head{0};
std::atomic<uint32_t> s_tail{0};
// True while a host reads (board_io.h). Written by the consumer only.
std::atomic<bool> s_reading{false};
// The producer's: the last line was dropped.
bool s_dropping = false;
char s_line[CON_LINE_BYTES];
size_t s_len = 0;
// The consumer's: a packet (data or zero-length) handed to the FIFO and
// not yet taken, since when, and whether the last data packet was a full
// 64 bytes and needs a zero-length packet to end its transfer.
bool s_inflight = false;
int64_t s_inflight_us = 0;
bool s_need_zlp = false;
// The consumer's: the last data byte handed to the FIFO ('\n' before any),
// and whether a line break goes before the next data (conTick()).
uint8_t s_last_sent = '\n';
bool s_need_break = false;

void conHand(int64_t now) {
  usb_serial_jtag_ll_txfifo_flush();
  s_inflight = true;
  s_inflight_us = now;
}

// Drops everything queued. The consumer's only.
void conDropQueued() {
  s_tail.store(s_head.load(std::memory_order_acquire),
               std::memory_order_release);
}

// The feed, every CON_TICK_US on the esp_timer task (board_io.h says what
// it does and why).
void conTick(void*) {
  const int64_t now = esp_timer_get_time();
  bool taken_now = false;
  if (s_inflight) {
    if (usb_serial_jtag_ll_txfifo_writable()) {
      s_inflight = false;
      taken_now = true;
      if (!s_reading.load(std::memory_order_relaxed)) {
        // A host took the packet that waited: it reads again. What is still
        // queued was printed while no host read, so it is dropped.
        //
        // THE HELD PACKET (spec 8.3's one exception, user 2026-12-06). The
        // packet that waited may be data: the last packet handed before the
        // host stopped, part of a line whose rest the stop dropped. The S3
        // cannot drop a packet already in the serial IN endpoint (EP1)
        // without taking the whole USB device off the bus (ESP-IDF v5.4.2,
        // soc/esp32s3/register/soc/usb_serial_jtag_struct.h and
        // hal/esp32s3/include/hal/usb_serial_jtag_ll.h, as the S3 TRM's
        // register list):
        // - EP1_CONF has 3 bits only: WR_DONE (write-only, commits the
        //   packet), SERIAL_IN_EP_DATA_FREE (read-only, 0 after WR_DONE
        //   until the host reads the packet) and SERIAL_OUT_EP_DATA_AVAIL
        //   (read-only). No clear, abort or reset bit for EP1.
        // - IN_EP1_ST (state, wr_addr, rd_addr) is read-only.
        // - JFIFO_ST's IN_FIFO_RESET and OUT_FIFO_RESET are the JTAG FIFO's.
        // - MEM_CONF.USB_MEM_PD powers down the USB RAM, not the endpoint's
        //   state: the endpoint still sends a packet of the old length.
        // - Only a reset of the whole peripheral, SYSTEM
        //   PERIP_RST_EN1.USB_DEVICE_RST (usb_serial_jtag_ll_reset_register),
        //   empties EP1. It clears the device's USB address too, so the host
        //   loses the device and its open port, and JTAG goes. Clearing
        //   USB_PAD_ENABLE or the D+ pull-up is a disconnect, the same.
        // - The LL header has no other EP1 call: write_txfifo, txfifo_flush
        //   (WR_DONE) and txfifo_writable.
        // So the host reads that packet first, and a line break goes before
        // the next data, so the fragment is a line of its own and the line
        // after it is whole. None if the last data byte handed was already
        // '\n': the host's stream then ends at a line's end.
        conDropQueued();
        s_need_zlp = false;
        s_need_break = s_last_sent != '\n';
        s_reading.store(true, std::memory_order_release);
      }
    } else {
      if (now - s_inflight_us >= CON_STALE_US &&
          s_reading.load(std::memory_order_relaxed)) {
        s_reading.store(false, std::memory_order_release);
        conDropQueued();
        s_need_zlp = false;
      }
      return;
    }
  }
  if (!usb_serial_jtag_ll_txfifo_writable()) {
    // A packet that is not the feed's, such as the ROM's at boot: waited on
    // as the feed's own.
    s_inflight = true;
    s_inflight_us = now;
    return;
  }
  // The FIFO is free.
  const uint32_t tail = s_tail.load(std::memory_order_relaxed);
  const uint32_t queued = s_head.load(std::memory_order_acquire) - tail;
  const bool reading = s_reading.load(std::memory_order_relaxed);
  if (queued > 0 && reading && taken_now) {
    uint8_t pkt[USJ_EP_BYTES];
    // The line break after a held fragment, first in the packet: "\r\n",
    // con_println()'s end, or "\n" alone if the fragment ended with '\r'.
    uint32_t brk = 0;
    if (s_need_break) {
      if (s_last_sent != '\r') pkt[brk++] = '\r';
      pkt[brk++] = '\n';
    }
    const uint32_t room = USJ_EP_BYTES - brk;
    const uint32_t n = queued < room ? queued : room;
    for (uint32_t i = 0; i < n; i++) {
      pkt[brk + i] = s_ring[(tail + i) % s_ring_bytes];
    }
    const uint32_t sent = usb_serial_jtag_ll_write_txfifo(pkt, brk + n);
    if (sent > 0) s_last_sent = pkt[sent - 1];
    // A break cut short is sent again from what s_last_sent now is.
    if (sent >= brk) {
      s_need_break = false;
      s_tail.store(tail + (sent - brk), std::memory_order_release);
    }
    s_need_zlp = sent == USJ_EP_BYTES;
    conHand(now);
  } else if (s_need_zlp && queued == 0) {
    s_need_zlp = false;
    conHand(now);
  } else if (queued > 0 || !reading) {
    // The probe: a zero-length packet, which no host shows to its reader.
    conHand(now);
  }
}

// Queues n bytes as one, with no wait. False, and the line dropped, if no
// host reads or the ring has no room for all of them.
bool conSend(const char* s, size_t n) {
  if (n == 0) return true;
  bool taken = false;
  if (s_reading.load(std::memory_order_acquire)) {
    const uint32_t head = s_head.load(std::memory_order_relaxed);
    const uint32_t queued = head - s_tail.load(std::memory_order_acquire);
    if (n <= (size_t)(s_ring_bytes - queued)) {
      for (size_t i = 0; i < n; i++) {
        s_ring[(head + (uint32_t)i) % s_ring_bytes] = (uint8_t)s[i];
      }
      s_head.store(head + (uint32_t)n, std::memory_order_release);
      taken = true;
    }
  }
  s_dropping = !taken;
  return taken;
}

// Writes the kept line, whole or not at all, and starts a new one.
void conFlushLine() {
  (void)conSend(s_line, s_len);
  s_len = 0;
}

// Adds n bytes to the kept line and writes it if they end it. A piece that
// does not fit beside what is kept writes what is kept first; a piece
// longer than the whole buffer is written by itself.
void conPut(const char* s, size_t n) {
  if (s_con != Con::LINES || n == 0) return;
  if (s_len + n > CON_LINE_BYTES) {
    conFlushLine();
    if (n > CON_LINE_BYTES) {
      (void)conSend(s, n);
      return;
    }
  }
  memcpy(s_line + s_len, s, n);
  s_len += n;
  if (s_line[s_len - 1] == '\n') conFlushLine();
}

}  // namespace

bool con_begin(size_t tx_ring_bytes) {
  if (s_con != Con::DOWN) return s_con == Con::LINES;
  if (tx_ring_bytes == 0 || tx_ring_bytes > UINT32_MAX / 2) return false;
  s_ring = (uint8_t*)heap_caps_malloc(tx_ring_bytes,
                                      MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (s_ring == nullptr) return false;
  s_ring_bytes = (uint32_t)tx_ring_bytes;
  esp_timer_handle_t tick = nullptr;
  esp_timer_create_args_t args = {};
  args.callback = conTick;
  args.dispatch_method = ESP_TIMER_TASK;
  args.name = "con_feed";
  if (esp_timer_create(&args, &tick) != ESP_OK) {
    heap_caps_free(s_ring);
    s_ring = nullptr;
    return false;
  }
  if (esp_timer_start_periodic(tick, CON_TICK_US) != ESP_OK) {
    (void)esp_timer_delete(tick);
    heap_caps_free(s_ring);
    s_ring = nullptr;
    return false;
  }
  s_con = Con::LINES;
  return true;
}

bool con_begin_waiting(size_t tx_ring_bytes) {
  if (s_con != Con::DOWN) return s_con == Con::WAITING;
  usb_serial_jtag_driver_config_t cfg = {};
  cfg.tx_buffer_size = (uint32_t)tx_ring_bytes;
  cfg.rx_buffer_size = CON_RX_RING_BYTES;
  if (usb_serial_jtag_driver_install(&cfg) != ESP_OK) return false;
  s_con = Con::WAITING;
  return true;
}

void con_printf(const char* fmt, ...) {
  if (s_con != Con::LINES) return;
  char buf[CON_LINE_BYTES];
  va_list ap;
  va_start(ap, fmt);
  const int n = vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  if (n <= 0) return;
  if ((size_t)n < sizeof(buf)) {
    conPut(buf, (size_t)n);
    return;
  }
  // Longer than the buffer, which no line of this firmware is: format it
  // again on the heap, so nothing is cut.
  char* big = (char*)malloc((size_t)n + 1);
  if (big == nullptr) return;
  va_start(ap, fmt);
  vsnprintf(big, (size_t)n + 1, fmt, ap);
  va_end(ap);
  conPut(big, (size_t)n);
  free(big);
}

void con_print(const char* s) { conPut(s, strlen(s)); }

void con_println(const char* s) {
  conPut(s, strlen(s));
  conPut("\r\n", 2);
}

int con_read_byte() {
  uint8_t c = 0;
  if (s_con == Con::WAITING) {
    return usb_serial_jtag_read_bytes(&c, 1, 0) == 1 ? (int)c : -1;
  }
  if (s_con != Con::LINES) return -1;
  // The RX FIFO itself: the host sends only short commands, and the caller
  // reads one byte per pass. The host's next packet waits until the FIFO
  // is read empty.
  return usb_serial_jtag_ll_read_rxfifo(&c, 1) == 1 ? (int)c : -1;
}

bool con_ready() {
  return s_con == Con::LINES && usb_serial_jtag_is_connected() &&
         s_reading.load(std::memory_order_acquire) && !s_dropping;
}

bool con_write_wait(const char* s, size_t n, uint32_t wait_ms) {
  if (s_con != Con::WAITING) return false;
  if (n == 0) return true;
  return usb_serial_jtag_write_bytes(s, n, pdMS_TO_TICKS(wait_ms)) == (int)n;
}

bool con_wait_tx_done(uint32_t wait_ms) {
  if (s_con != Con::WAITING) return false;
  return usb_serial_jtag_wait_tx_done(pdMS_TO_TICKS(wait_ms)) == ESP_OK;
}

}  // namespace interposer
