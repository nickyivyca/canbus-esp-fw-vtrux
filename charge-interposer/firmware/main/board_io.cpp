// board_io.h's calls on the board, with ESP-IDF v5.4.2 (spec 9, "no
// Arduino"). board_io.h says what each one does and why.

#include "board_io.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "driver/usb_serial_jtag.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "sdkconfig.h"

#if CONFIG_FREERTOS_HZ != 1000
#error "board_io: delay_ms() takes 1 tick as 1 ms (CONFIG_FREERTOS_HZ 1000)"
#endif

namespace interposer {

uint32_t now_ms() { return (uint32_t)(esp_timer_get_time() / 1000); }

uint32_t now_us() { return (uint32_t)esp_timer_get_time(); }

void delay_ms(uint32_t ms) { vTaskDelay(pdMS_TO_TICKS(ms)); }

void delay_us(uint32_t us) { esp_rom_delay_us(us); }

namespace {

// The RX ring: above the driver's 64-byte minimum. The host sends only
// short commands.
constexpr uint32_t CON_RX_RING_BYTES = 256;
// The line kept until its '\n'. Longer than any line the firmware prints
// (spec 8.3's longest, an event line, is about 154 bytes). A piece that does
// not fit is written as it is (conPut()).
constexpr size_t CON_LINE_BYTES = 512;

bool s_up = false;
bool s_dropping = false;
char s_line[CON_LINE_BYTES];
size_t s_len = 0;

// Hands n bytes to the driver as one, with no wait. False, and the line
// dropped, if the ring has no room for all of them.
bool conSend(const char* s, size_t n) {
  if (n == 0) return true;
  const bool taken = usb_serial_jtag_write_bytes(s, n, 0) == (int)n;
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
  if (!s_up || n == 0) return;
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
  if (s_up) return true;
  usb_serial_jtag_driver_config_t cfg = {};
  cfg.tx_buffer_size = (uint32_t)tx_ring_bytes;
  cfg.rx_buffer_size = CON_RX_RING_BYTES;
  s_up = usb_serial_jtag_driver_install(&cfg) == ESP_OK;
  return s_up;
}

void con_printf(const char* fmt, ...) {
  if (!s_up) return;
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
  if (!s_up) return -1;
  uint8_t c = 0;
  return usb_serial_jtag_read_bytes(&c, 1, 0) == 1 ? (int)c : -1;
}

bool con_ready() { return s_up && usb_serial_jtag_is_connected() && !s_dropping; }

bool con_write_wait(const char* s, size_t n, uint32_t wait_ms) {
  if (!s_up) return false;
  if (n == 0) return true;
  return usb_serial_jtag_write_bytes(s, n, pdMS_TO_TICKS(wait_ms)) == (int)n;
}

bool con_wait_tx_done(uint32_t wait_ms) {
  if (!s_up) return false;
  return usb_serial_jtag_wait_tx_done(pdMS_TO_TICKS(wait_ms)) == ESP_OK;
}

}  // namespace interposer
