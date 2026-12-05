/* The MCP2515 conformance measurement on the board (../../SPEC.md M14): a
 * standalone ESP-IDF image for the X2 that runs conformance.c on its real
 * chip, over spi_master, and nothing of the port or any project. Moved to C
 * from the charge-interposer's c12_bench (fw_harness/c12_bench, main
 * 843558ae), with the same console protocol, so its host driver
 * (charge-interposer/bench_drivers/bench_c12.py) can drive it.
 *
 * What the board cannot do itself it asks the host for, over the USB
 * Serial/JTAG console, one request line at a time:
 *
 *   board -> host                          host -> board
 *   @REQ CANINJECT                         @YES | @NO
 *   @REQ INJECT <id hex> <ext> <tag hex> <dlc>   @OK (sent, and its echo seen)
 *   @REQ CLEAR                             @OK (start a wire capture)
 *   @REQ TAGS                              @TAGS 1,0,2 | @TAGS -
 *   @REQ CANWITHHOLD                       @YES | @NO (nothing else on the segment)
 *   @REQ ACK <0|1>                         @OK (the host's adapter listen-only, or normal)
 *
 * The host drives the board with `HELLO?` (the image's identity) and
 * `RUN <C1..C17|all>` (the transcript between `@BEGIN` and `@END`).
 *
 * The chip's pins and host come from the x2 board component
 * (board_spi_can(), shared/boards B5). CS is driven as a GPIO, because the
 * sequence frames its own instructions. SPI at 1 MHz: nothing in the
 * sequence is timed against SPI. The TWAI port is never started. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "board.h"
#include "conformance.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_app_desc.h"
#include "esp_idf_version.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#define SPI_HZ 1000000
#define SPI_PORT 1  /* the x2's SPI CAN port */

static char s_line[256];
static board_spi_can_t s_pins;
static spi_device_handle_t s_dev;

/* One line from the host, without its newline; blank lines skipped. */
static const char *read_line(void) {
  for (;;) {
    size_t n;
    if (!fgets(s_line, sizeof s_line, stdin)) {
      vTaskDelay(1);
      continue;
    }
    n = strlen(s_line);
    while (n && (s_line[n - 1] == '\n' || s_line[n - 1] == '\r')) s_line[--n] = 0;
    if (n) return s_line;
  }
}

/* One request; the host's reply is the first line starting with '@'. */
static const char *request(const char *req) {
  printf("@REQ %s\n", req);
  fflush(stdout);
  for (;;) {
    const char *r = read_line();
    if (r[0] == '@') return r;
  }
}

static bool yes(const char *req) { return strcmp(request(req), "@YES") == 0; }

static void b_cs_low(void *c) { (void)c; gpio_set_level(s_pins.cs, 0); }
static void b_cs_high(void *c) { (void)c; gpio_set_level(s_pins.cs, 1); }

static uint8_t b_transfer(void *c, uint8_t out) {
  spi_transaction_t t;
  (void)c;
  memset(&t, 0, sizeof t);
  t.length = 8;
  t.flags = SPI_TRANS_USE_TXDATA | SPI_TRANS_USE_RXDATA;
  t.tx_data[0] = out;
  spi_device_polling_transmit(s_dev, &t);
  return t.rx_data[0];
}

/* At least this long, on the 1 us esp_timer. */
static void b_advance(void *c, uint64_t us) {
  const int64_t end = esp_timer_get_time() + (int64_t)us;
  (void)c;
  for (;;) {
    const int64_t left = end - esp_timer_get_time();
    if (left <= 0) return;
    if (left > 2000 * portTICK_PERIOD_MS) vTaskDelay(1);
    else esp_rom_delay_us(left > 1000 ? 1000 : (uint32_t)left);
  }
}

static uint64_t b_now(void *c) { (void)c; return (uint64_t)esp_timer_get_time(); }

static size_t b_tags(void *c, uint8_t *out, size_t max) {
  const char *r = request("TAGS");
  const char *p;
  size_t n = 0;
  (void)c;
  if (strncmp(r, "@TAGS ", 6) != 0) return 0;
  p = r + 6;
  if (!strcmp(p, "-")) return 0;
  while (*p && n < max) {
    char *end;
    const unsigned long v = strtoul(p, &end, 10);
    if (end == p) break;
    out[n++] = (uint8_t)v;
    p = *end == ',' ? end + 1 : end;
  }
  return n;
}

static void b_clear(void *c) { (void)c; request("CLEAR"); }
static bool b_can_withhold(void *c) { (void)c; return yes("CANWITHHOLD"); }
static void b_ack(void *c, bool on) { (void)c; request(on ? "ACK 1" : "ACK 0"); }
static bool b_can_inject(void *c) { (void)c; return yes("CANINJECT"); }

static void b_inject(void *c, uint32_t id, bool ext, uint8_t tag, uint8_t dlc) {
  char req[64];
  (void)c;
  snprintf(req, sizeof req, "INJECT %lX %d %02X %u", (unsigned long)id, ext ? 1 : 0, tag, dlc);
  request(req);
}

static const mcpc_target_t k_board = {
    NULL, b_cs_low, b_transfer, b_cs_high, b_advance, b_now, b_tags, b_clear,
    b_can_withhold, b_ack, b_can_inject, b_inject,
    "silicon (X2 MCP2515, shared/mcp2515_port/test_app, single-adapter)",
};

static bool bring_up(void) {
  gpio_config_t cs;
  spi_bus_config_t bus;
  spi_device_interface_config_t d;
  if (board_spi_can(SPI_PORT, &s_pins) != ESP_OK) return false;
  memset(&cs, 0, sizeof cs);
  cs.pin_bit_mask = 1ULL << s_pins.cs;
  cs.mode = GPIO_MODE_OUTPUT;
  if (gpio_config(&cs) != ESP_OK) return false;
  gpio_set_level(s_pins.cs, 1);
  memset(&bus, 0, sizeof bus);
  bus.mosi_io_num = s_pins.mosi;
  bus.miso_io_num = s_pins.miso;
  bus.sclk_io_num = s_pins.sck;
  bus.quadwp_io_num = -1;
  bus.quadhd_io_num = -1;
  if (spi_bus_initialize(s_pins.host, &bus, SPI_DMA_DISABLED) != ESP_OK) return false;
  memset(&d, 0, sizeof d);
  d.mode = 0;
  d.clock_speed_hz = SPI_HZ;
  d.spics_io_num = -1;
  d.queue_size = 1;
  return spi_bus_add_device(s_pins.host, &d, &s_dev) == ESP_OK;
}

static void hello(void) {
  const esp_app_desc_t *d = esp_app_get_description();
  char sha[65];
  int i;
  for (i = 0; i < 32; i++) sprintf(sha + 2 * i, "%02x", d->app_elf_sha256[i]);
  printf("@HELLO mcp2515_conformance version=%s elf_sha256=%s idf=%s\n", d->version, sha,
         esp_get_idf_version());
  fflush(stdout);
}

static mcpc_rec_t s_rec;

void app_main(void) {
  usb_serial_jtag_driver_config_t cfg = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
  bool spi_ok;
  usb_serial_jtag_driver_install(&cfg);
  usb_serial_jtag_vfs_use_driver();
  setvbuf(stdin, NULL, _IONBF, 0);

  spi_ok = bring_up();
  hello();
  printf("@READY spi=%s\n", spi_ok ? "ok" : "FAILED");
  fflush(stdout);

  for (;;) {
    const char *cmd = read_line();
    if (!strcmp(cmd, "HELLO?")) {
      hello();
    } else if (!strncmp(cmd, "RUN ", 4)) {
      char name[16];
      snprintf(name, sizeof name, "%s", cmd + 4);
      if (!spi_ok) {
        printf("@END %s spi-failed\n", name);
      } else {
        bool known;
        mcpc_rec_init(&s_rec);
        printf("@BEGIN %s\n", name);
        known = mcpc_run_named(&k_board, &s_rec, name);
        if (known) mcpc_print(&s_rec, k_board.subject);
        printf("@END %s %s\n", name, known ? "ok" : "unknown-step");
      }
      fflush(stdout);
    } else {
      printf("@ERR unknown command: %s\n", cmd);
      fflush(stdout);
    }
  }
}
