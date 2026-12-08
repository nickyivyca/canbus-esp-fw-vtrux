/* The port cases' can-fail (test_port_on_fake.c): the tester's own MCP2515
 * port, the whole of include/mcp2515_port.h without the bench diagnostics,
 * written from ../SPEC.md M2 to M13 and the datasheet (DS20001801J) on the
 * fake's ESP-IDF calls, not from the port's code. Built in place of
 * ../mcp2515_port.c and ../mcp2515_port_restart.c.
 *
 * As written it passes every case on the three chips. STANDIN_BROKEN=<n>
 * breaks one rule, at its B(n) sites; standins.py's BROKEN names each, and
 * `make standins` passes only if each is caught by a case's check (exit 1
 * with a FAIL line), never by a sanitizer or a hang.
 *
 * It is a stand-in, not a second port: one instance, no IRAM, no checks the
 * cases do not reach. */
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

#include "board.h"
#include "can_port.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"
#include "esp_rom_gpio.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "mcp2515_port.h"
#include "sdkconfig.h"
#include "soc/gpio_reg.h"
#include "soc/gpio_sig_map.h"
#include "soc/io_mux_reg.h"
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"
#include "soc/soc_caps.h"

#ifndef STANDIN_BROKEN
#define STANDIN_BROKEN 0
#endif
#define B(n) (STANDIN_BROKEN == (n))

/* Instructions and registers, p63 Table 11-2, p67 Table 12-1. */
#define OP_RESET 0xC0
#define OP_READ 0x03
#define OP_WRITE 0x02
#define OP_BM 0x05
#define OP_RS 0xA0
#define R_CANSTAT 0x0E
#define R_CANCTRL 0x0F
#define R_TEC 0x1C
#define R_CNF3 0x28
#define R_CANINTE 0x2B
#define R_CANINTF 0x2C
#define R_EFLG 0x2D
#define R_TXB0CTRL 0x30
#define R_RXB0CTRL 0x60
#define R_RXB1CTRL 0x70
#define MODE_NORMAL 0x00
#define MODE_LOOPBACK 0x40
#define MODE_LISTEN 0x60
#define MODE_CONFIG 0x80

typedef struct {
  twai_message_t m;
  uint32_t stamp;
} txe_t;

typedef struct {
  bool busy, abandoned, ext;
  uint32_t id, stamp;
  int64_t abandon_us;
} txb_t;

static bool s_set, s_up;
static mcp2515_port_config_t s_cfg;
static board_spi_can_t s_pins;
static spi_device_handle_t s_dev;
static mcp2515_port_mode_t s_mode;
static mcp2515_port_step_t s_step;
static twai_message_t *s_rx;
static txe_t *s_tx;
static uint32_t s_rx_head, s_rx_n, s_tx_head, s_tx_n;
static txb_t s_b[3];
static uint32_t s_last_ms, s_clock_ms;
static uint8_t s_eflg;
static bool s_bus_off;
static mcp2515_port_status_t s_c;

/* ---- SPI ----------------------------------------------------------------- */

static void xfer(const uint8_t *tx, uint8_t *rx, size_t n) {
  spi_transaction_t t;
  memset(&t, 0, sizeof t);
  t.length = n * 8;
  t.tx_buffer = tx;
  t.rx_buffer = rx;
  spi_device_polling_transmit(s_dev, &t);
}
static uint8_t rd(uint8_t a) {
  uint8_t tx[3] = {OP_READ, a, 0}, rx[3];
  xfer(tx, rx, 3);
  return rx[2];
}
static void wr(uint8_t a, uint8_t v) {
  uint8_t tx[3] = {OP_WRITE, a, v};
  xfer(tx, NULL, 3);
}
static void bm(uint8_t a, uint8_t mask, uint8_t v) {
  uint8_t tx[4] = {OP_BM, a, mask, v};
  xfer(tx, NULL, 4);
}
static uint8_t rs(void) {
  uint8_t tx[2] = {OP_RS, 0}, rx[2];
  xfer(tx, rx, 2);
  return rx[1];
}

/* ---- setup ------------------------------------------------------------- */

void mcp2515_port_config_defaults(mcp2515_port_config_t *c) {
  memset(c, 0, sizeof *c);
  c->board_port = -1;
  c->spi_hz = 10000000;
  c->bitrate = 500000;
  c->mode = MCP2515_PORT_MODE_NORMAL;
  c->rx_ring_len = 64;
  c->tx_ring_len = 64;
  c->tx_max_age_ms = 100;
}

static bool cnf_for(uint32_t rate, uint8_t *c1, uint8_t *c2, uint8_t *c3) {
  /* 16 MHz: 16 TQ of 2 x (BRP+1) / 16 MHz, sync 1, PRSEG 1, PS1 7, PS2 7;
   * 1 Mbit/s: 8 TQ at BRP 0 (PS1 3, PS2 3). */
  *c2 = 0xF0; *c3 = 0x86;
  switch (rate) {
    case 125000: *c1 = B(40) ? 0x07 : 0x03; return true;
    case 250000: *c1 = 0x01; return true;
    case 500000: *c1 = 0x00; return true;
    case 1000000: *c1 = 0x00; *c2 = 0xD0; *c3 = 0x82; return true;
    default: return false;
  }
}

esp_err_t mcp2515_port_setup(const mcp2515_port_config_t *cfg) {
  uint8_t c1, c2, c3;
  spi_bus_config_t bus;
  spi_device_interface_config_t d;
  gpio_config_t g;
  esp_err_t e;
  if (s_set) return ESP_ERR_INVALID_STATE;
  if (!cfg || !cfg->rx_ring_len || !cfg->tx_ring_len || !cfg->spi_hz || cfg->spi_hz > MCP2515_PORT_SPI_HZ_MAX ||
      (unsigned)cfg->mode > MCP2515_PORT_MODE_LOOPBACK)
    return ESP_ERR_INVALID_ARG;
  e = board_spi_can(cfg->board_port, &s_pins);
  if (e != ESP_OK) return e;
  if (s_pins.controller != BOARD_SPI_CAN_MCP2515 || s_pins.crystal_hz != 16000000u ||
      !cnf_for(cfg->bitrate, &c1, &c2, &c3))
    return ESP_ERR_NOT_SUPPORTED;
  s_rx = (twai_message_t *)heap_caps_calloc(cfg->rx_ring_len, sizeof *s_rx, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  s_tx = (txe_t *)heap_caps_calloc(cfg->tx_ring_len, sizeof *s_tx, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (!s_rx || !s_tx) {
    if (!B(38)) { heap_caps_free(s_rx); heap_caps_free(s_tx); }
    return ESP_ERR_NO_MEM;
  }
  memset(&bus, 0, sizeof bus);
  bus.mosi_io_num = s_pins.mosi;
  bus.miso_io_num = s_pins.miso;
  bus.sclk_io_num = s_pins.sck;
  bus.quadwp_io_num = bus.quadhd_io_num = -1;
  e = spi_bus_initialize(s_pins.host, &bus, SPI_DMA_DISABLED);
  if (e == ESP_OK) {
    memset(&d, 0, sizeof d);
    d.mode = 0;
    d.clock_speed_hz = B(39) ? 10000000 : (int)cfg->spi_hz;
    d.spics_io_num = s_pins.cs;
    d.queue_size = 1;
    e = spi_bus_add_device(s_pins.host, &d, &s_dev);
    if (e != ESP_OK) spi_bus_free(s_pins.host);
  }
  if (e == ESP_OK) {
    memset(&g, 0, sizeof g);
    g.pin_bit_mask = 1ull << s_pins.irq;
    g.mode = GPIO_MODE_INPUT;
    g.pull_up_en = GPIO_PULLUP_ENABLE;
    g.intr_type = B(37) ? (gpio_int_type_t)2 : GPIO_INTR_DISABLE;
    e = gpio_config(&g);
  }
  if (e != ESP_OK) {
    heap_caps_free(s_rx);
    heap_caps_free(s_tx);
    return e;
  }
  s_cfg = *cfg;
  s_mode = cfg->mode;
  s_set = true;
  return ESP_OK;
}

/* ---- bring-up and teardown (M3, M4) ------------------------------------- */

static bool mode_reads(uint8_t m) {
  int i;
  for (i = 0; i < (B(6) ? 2000 : 20); i++) {
    if ((rd(R_CANSTAT) & 0xE0) == m) return true;
    if (B(6)) vTaskDelay(1); else esp_rom_delay_us(200);
  }
  return false;
}

static uint8_t mode_bits(mcp2515_port_mode_t m) {
  if (m == MCP2515_PORT_MODE_LISTEN_ONLY) return B(47) ? MODE_NORMAL : MODE_LISTEN;
  if (m == MCP2515_PORT_MODE_LOOPBACK) return B(46) ? MODE_NORMAL : MODE_LOOPBACK;
  return MODE_NORMAL;
}

esp_err_t mcp2515_port_up(void) {
  uint8_t c1, c2, c3, m;
  if (!s_set) return ESP_ERR_INVALID_STATE;
  if (s_up) return ESP_OK;
  if (B(36)) heap_caps_free(heap_caps_calloc(1, 4, MALLOC_CAP_8BIT));
  if (!B(1)) {
    uint8_t r = OP_RESET;
    xfer(&r, NULL, 1);
  }
  if (!B(2)) vTaskDelay(pdMS_TO_TICKS(10));
  if ((rd(R_CANSTAT) & 0xE0) != MODE_CONFIG) {
    s_step = MCP2515_PORT_STEP_RESET;
    return ESP_ERR_INVALID_RESPONSE;
  }
  cnf_for(s_cfg.bitrate, &c1, &c2, &c3);
  {
    uint8_t tx[5] = {OP_WRITE, R_CNF3, c3, c2, c1};
    xfer(tx, NULL, 5);
  }
  wr(R_RXB0CTRL, B(4) ? 0x60 : 0x64);  /* RXM 11, BUKT */
  wr(R_RXB1CTRL, 0x60);
  wr(R_CANINTE, B(3) ? 0xFF : 0x03);
  wr(R_CANINTF, 0x00);
  if (rd(R_CNF3) != c3 || rd(R_CANINTE) != (B(3) ? 0xFF : 0x03)) {
    s_step = MCP2515_PORT_STEP_CONFIG;
    return ESP_ERR_INVALID_RESPONSE;
  }
  m = mode_bits(s_mode);
  wr(R_CANCTRL, (uint8_t)(m | (B(19) ? 0x08 : 0)));
  if (!mode_reads(m) && !B(5)) {
    s_step = MCP2515_PORT_STEP_MODE;
    return ESP_ERR_TIMEOUT;
  }
  memset(s_b, 0, sizeof s_b);
  s_eflg = 0;
  s_bus_off = false;
  s_step = MCP2515_PORT_STEP_NONE;
  s_up = true;
  s_c.bring_ups++;
  if (B(26)) { s_c.tx_queued = 0; s_c.rx_read = 0; }
  return ESP_OK;
}

esp_err_t mcp2515_port_down(void) {
  bool ok;
  uint8_t st;
  int n;
  if (!s_up) return ESP_OK;
  /* M4: abort first, so no buffer keeps TXREQ in configuration mode (C17 on
   * the X2: the mode changes once the attempt on the wire ends, and the
   * buffers not sent keep TXREQ); a frame on the wire completes, or fails
   * and is not retried. Then
   * configuration mode, in a bounded wait. */
  if (B(62)) {
    wr(R_CANCTRL, MODE_CONFIG);
    bm(R_CANCTRL, 0x10, 0x10);
  } else {
    if (!B(58)) bm(R_CANCTRL, 0x10, 0x10);
    wr(R_CANCTRL, (uint8_t)(MODE_CONFIG | (B(58) ? 0 : 0x10)));
  }
  ok = B(61) ? (rd(R_CANSTAT) & 0xE0) == MODE_CONFIG : mode_reads(MODE_CONFIG);
  st = rs();
  if (!B(7)) {
    s_c.rx_discarded_teardown += s_rx_n;
    s_c.tx_discarded_teardown += s_tx_n;
  }
  /* M4, M9: each frame in a transmit buffer that did not complete (TXnIF
   * clear) is discarded with the rings'. */
  for (n = 0; n < 3; n++)
    if (s_b[n].busy && (!((st >> (3 + 2 * n)) & 1) || B(60)) && !B(59)) s_c.tx_discarded_teardown++;
  s_rx_n = s_tx_n = 0;
  memset(s_b, 0, sizeof s_b);
  s_up = false;
  return ok ? ESP_OK : ESP_ERR_TIMEOUT;
}

bool mcp2515_port_is_up(void) { return s_up; }
mcp2515_port_step_t mcp2515_port_last_step(void) { return s_step; }
mcp2515_port_mode_t mcp2515_port_mode(void) { return s_mode; }

esp_err_t mcp2515_port_set_mode(mcp2515_port_mode_t m) {
  if ((unsigned)m > MCP2515_PORT_MODE_LOOPBACK) return ESP_ERR_INVALID_ARG;
  if (m == s_mode && !B(8)) return ESP_OK;
  s_mode = m;
  if (!s_up) return ESP_OK;
  mcp2515_port_down();
  return mcp2515_port_up();
}

/* ---- send and receive (M5) ----------------------------------------------- */

static void load(int n, const twai_message_t *m);

esp_err_t mcp2515_port_send(const twai_message_t *m) {
  txe_t *e;
  if (!s_up) { s_c.tx_refused++; return ESP_ERR_INVALID_STATE; }
  if (!m || m->data_length_code > 8 || m->identifier > (m->extd ? 0x1FFFFFFFu : 0x7FFu)) {
    s_c.tx_refused++;
    return ESP_ERR_INVALID_ARG;
  }
  if (s_tx_n >= s_cfg.tx_ring_len) {
    if (B(52)) s_c.tx_refused++; else s_c.tx_dropped++;
    return ESP_ERR_TIMEOUT;
  }
  if (B(9)) {
    int n;
    for (n = 0; n < 3; n++)
      if (!s_b[n].busy) { load(n, m); s_b[n].stamp = s_last_ms; s_c.tx_queued++; return ESP_OK; }
  }
  e = &s_tx[(s_tx_head + s_tx_n) % s_cfg.tx_ring_len];
  e->m = *m;
  e->stamp = B(10) ? (uint32_t)(esp_timer_get_time() / 1000) : s_last_ms;
  s_tx_n++;
  s_c.tx_queued++;
  if (s_tx_n > s_c.tx_high_water && !B(43)) s_c.tx_high_water = s_tx_n;
  return ESP_OK;
}

esp_err_t mcp2515_port_receive(twai_message_t *out) {
  if (!s_up) return ESP_ERR_INVALID_STATE;
  if (!s_rx_n) return ESP_ERR_TIMEOUT;
  *out = s_rx[s_rx_head];
  s_rx_head = (s_rx_head + 1) % s_cfg.rx_ring_len;
  s_rx_n--;
  s_c.rx_taken++;
  return ESP_OK;
}

void mcp2515_port_flush_rx(void) {
  if (!B(44)) s_c.rx_flushed += s_rx_n;
  s_rx_n = 0;
}

/* ---- service (M6 to M11) --------------------------------------------- */

static void read_rx(int n) {
  uint8_t tx[14] = {0}, rx[14];
  twai_message_t m;
  const uint8_t *r = rx + 1;
  int i;
  tx[0] = (uint8_t)(0x90 | (n ? 0x04 : 0));
  xfer(tx, rx, 14);
  memset(&m, 0, sizeof m);
  m.extd = (r[1] & 0x08) ? 1 : 0;
  if (m.extd) {
    m.identifier = ((uint32_t)r[0] << 21) | ((uint32_t)(r[1] & 0xE0) << 13) |
                   ((uint32_t)(r[1] & 0x03) << (B(41) ? 15 : 16)) | ((uint32_t)r[2] << 8) | r[3];
    m.rtr = (r[4] & 0x40) ? 1 : 0;
  } else {
    m.identifier = ((uint32_t)r[0] << 3) | (r[1] >> 5);
    m.rtr = (r[1] & 0x10) ? 1 : 0;
  }
  m.data_length_code = (uint8_t)(r[4] & 0x0F);
  if (m.data_length_code > 8) m.data_length_code = 8;
  for (i = 0; i < 8; i++) m.data[i] = r[5 + i];
  if (m.rtr && s_cfg.drop_rtr && !B(25)) return;
  if (s_rx_n >= s_cfg.rx_ring_len) {
    if (!B(42)) s_c.rx_ring_full++;
    return;
  }
  s_rx[(s_rx_head + s_rx_n) % s_cfg.rx_ring_len] = m;
  s_rx_n++;
  s_c.rx_read++;
  if (s_rx_n > s_c.rx_high_water && !B(43)) s_c.rx_high_water = s_rx_n;
}

static void service_rx(void) {
  int round;
  for (round = 0; round < 8 && gpio_get_level(s_pins.irq) == 0; round++) {
    uint8_t st = rs();
    if (st & 0x01) {
      read_rx(0);
      /* M11: buffer 1 filled during that read rolled off the frame just
       * read, so it comes next. */
      if (B(24)) continue;
      if (rs() & 0x02) read_rx(1);
    } else if (st & 0x02) {
      read_rx(1);
    } else {
      break;
    }
  }
}

static void rts_mask(uint8_t mask) {
  uint8_t r = (uint8_t)(0x80 | (mask & 7));
  xfer(&r, NULL, 1);
}

/* Buffer n loaded with m and marked busy; requested by RTS if `request`. */
static void fill(int n, const twai_message_t *m, bool request) {
  uint8_t tx[14];
  int i;
  memset(tx, 0, sizeof tx);
  tx[0] = (uint8_t)(0x40 | (n * 2));
  if (m->extd) {
    tx[1] = (uint8_t)(m->identifier >> 21);
    tx[2] = (uint8_t)(((m->identifier >> 13) & 0xE0) | 0x08 | ((m->identifier >> 16) & 0x03));
    tx[3] = (uint8_t)(m->identifier >> 8);
    tx[4] = (uint8_t)m->identifier;
  } else {
    tx[1] = (uint8_t)(m->identifier >> 3);
    tx[2] = (uint8_t)((m->identifier & 7) << 5);
  }
  tx[5] = (uint8_t)(m->data_length_code | (m->rtr ? 0x40 : 0));
  for (i = 0; i < 8; i++) tx[6 + i] = m->data[i];
  xfer(tx, NULL, 14);
  if (B(12)) wr((uint8_t)(R_TXB0CTRL + n * 0x10), (uint8_t)(3 - n));
  if (request) rts_mask((uint8_t)(1 << n));
  s_b[n].busy = true;
  s_b[n].abandoned = false;
  s_b[n].id = m->identifier;
  s_b[n].ext = m->extd;
  s_c.tx_loaded++;
}

static void load(int n, const twai_message_t *m) { fill(n, m, true); }

/* M7: buffer j may be requested only while every lower buffer is free. A
 * buffer being abandoned is busy until its outcome is read. */
static bool lower_free(int j) {
  int i;
  if (B(13)) return true;
  for (i = 0; i < j; i++)
    if (s_b[i].busy && !(B(14) && s_b[i].abandoned)) return false;
  return true;
}

static bool past(uint32_t stamp, uint32_t now) { return now - stamp > s_cfg.tx_max_age_ms; }

static void service_tx(uint32_t now) {
  const int64_t resolve_us = (int64_t)(183ull * 1000000ull / s_cfg.bitrate) + 50;
  int64_t t_st;
  uint8_t st;
  int n;
  bool any_free = false;
  t_st = esp_timer_get_time();
  st = rs();
  for (n = 0; n < 3; n++) {
    txb_t *b = &s_b[n];
    const bool req = (st >> (2 + 2 * n)) & 1, txif = (st >> (3 + 2 * n)) & 1;
    if (!b->busy) continue;
    if (b->abandoned) {
      if (B(11)) { esp_rom_delay_us((uint32_t)resolve_us); t_st = esp_timer_get_time(); st = rs(); }
      if (t_st - b->abandon_us >= resolve_us || B(17)) {
        const bool sent = B(11) ? ((st >> (3 + 2 * n)) & 1) : txif;
        if (sent) { s_c.tx_late++; bm(R_CANINTF, (uint8_t)(0x04 << n), 0); }
        else s_c.tx_failed++;
        b->busy = false;
      }
      continue;
    }
    if (!req) {
      if (txif) bm(R_CANINTF, (uint8_t)(0x04 << n), 0);
      else { s_c.tx_unexplained++; if (!B(20)) s_c.tx_failed++; }
      b->busy = false;
      continue;
    }
    if (past(b->stamp, now)) {
      bm((uint8_t)(R_TXB0CTRL + n * 0x10), 0x08, 0x00);
      b->abandoned = true;
      b->abandon_us = esp_timer_get_time();
      if (B(17)) { b->abandon_us -= resolve_us; }
    }
  }
  for (n = 0; n < 3; n++)
    if (!s_b[n].busy) any_free = true;
  /* M8: the head aged on every pass, whether or not a buffer is free. */
  while (s_tx_n && past(s_tx[s_tx_head].stamp, now) && (any_free || !B(18))) {
    s_tx_head = (s_tx_head + 1) % s_cfg.tx_ring_len;
    s_tx_n--;
    s_c.tx_aged++;
  }
  /* B(54), B(55): with every buffer free, the three loaded first and
   * requested after, from TXB0 up by one RTS, or TXB0 first one by one. */
  if ((B(54) || B(55)) && !s_b[0].busy && !s_b[1].busy && !s_b[2].busy && s_tx_n) {
    uint8_t mask = 0;
    for (n = 0; n < 3 && s_tx_n; n++) {
      const int k = B(54) ? n : 2 - n;
      txe_t *h = &s_tx[s_tx_head];
      fill(k, &h->m, false);
      s_b[k].stamp = B(16) ? now : h->stamp;
      s_tx_head = (s_tx_head + 1) % s_cfg.tx_ring_len;
      s_tx_n--;
      mask = (uint8_t)(mask | (1 << k));
    }
    if (B(54)) rts_mask(mask);
    else
      for (n = 0; n < 3; n++)
        if (mask & (1 << n)) rts_mask((uint8_t)(1 << n));
    return;
  }
  /* M7: the highest buffer whose lower buffers are all free, again and
   * again, from the head of the ring. */
  while (s_tx_n) {
    int k = -1, j;
    txe_t *h;
    for (j = 2; j >= 0; j--)
      if (!s_b[j].busy && lower_free(j)) {
        k = j;
        if (!B(53)) break;  /* B(53): the lowest such buffer */
      }
    if (k < 0) break;
    h = &s_tx[(s_tx_head + (B(15) ? s_tx_n - 1 : 0)) % s_cfg.tx_ring_len];
    load(k, &h->m);
    s_b[k].stamp = B(16) ? now : h->stamp;
    if (B(15)) s_tx_n--; else { s_tx_head = (s_tx_head + 1) % s_cfg.tx_ring_len; s_tx_n--; }
  }
}

static void service_err(void) {
  const uint8_t e = rd(R_EFLG);
  const bool bo = (e & 0x20) != 0;
  if (B(22) ? e != s_eflg : (e & 0x3F) != (s_eflg & 0x3F)) s_c.bus_errors++;
  if (e & 0x40) s_c.rx_overruns += B(21) ? 2 : 1;
  if (e & 0x80) s_c.rx_overruns++;
  if (e & 0xC0) bm(R_EFLG, 0xC0, 0x00);
  if (bo && (!s_bus_off || B(23))) s_c.bus_off_entries++;
  s_bus_off = bo;
  s_eflg = (uint8_t)(e & 0x3F);
}

void mcp2515_port_service(uint32_t now_ms) {
  s_last_ms = now_ms;
  if (!s_up) return;
  service_rx();
  service_tx(now_ms);
  service_err();
}

void mcp2515_port_clock(uint32_t now_ms) { s_clock_ms = now_ms; }

esp_err_t mcp2515_port_status(mcp2515_port_status_t *out) {
  int n;
  if (!out) return ESP_ERR_INVALID_ARG;
  *out = s_c;
  out->up = s_up;
  out->bus_off = s_up && s_bus_off;
  out->eflg = s_up ? s_eflg : 0;
  out->rx_ring_used = s_rx_n;
  out->tx_ring_used = s_tx_n;
  out->tx_buffers_busy = 0;
  out->tec = out->rec = 0;
  for (n = 0; n < 3; n++)
    if (s_b[n].busy) out->tx_buffers_busy++;
  if (s_up) {
    uint8_t tx[4] = {OP_READ, R_TEC, 0, 0}, rx[4];
    xfer(tx, rx, 4);
    out->tec = rx[2];
    out->rec = rx[3];
  }
  return ESP_OK;
}

/* ---- M12, the restart stop -------------------------------------------- */

#define STOP_KNOWN (!(SOC_CPU_CORES_NUM > 1 && !CONFIG_IDF_TARGET_ESP32S3))
#if STOP_KNOWN

static void out_set(int pin, int v) {
  if (pin < 32) REG_WRITE(v ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG, 1u << pin);
  else REG_WRITE(v ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG, 1u << (pin - 32));
}
static void out_en(int pin) {
  if (pin < 32) REG_WRITE(GPIO_ENABLE_W1TS_REG, 1u << pin);
  else REG_WRITE(GPIO_ENABLE1_W1TS_REG, 1u << (pin - 32));
}
static int in_get(int pin) {
  return pin < 32 ? (int)((REG_READ(GPIO_IN_REG) >> pin) & 1) : (int)((REG_READ(GPIO_IN1_REG) >> (pin - 32)) & 1);
}
static void to_gpio(int pin) {
  esp_rom_gpio_connect_out_signal((uint32_t)pin, SIG_GPIO_OUT_IDX, false, false);
  esp_rom_gpio_pad_select_gpio((uint32_t)pin);
}
static uint8_t bb_byte(uint8_t out) {
  uint8_t in = 0;
  int i;
  for (i = 7; i >= 0; i--) {
    out_set(s_pins.mosi, (out >> i) & 1);
    esp_rom_delay_us(B(51) ? 10 : 1);
    out_set(s_pins.sck, 1);
    in = (uint8_t)((in << 1) | in_get(s_pins.miso));
    esp_rom_delay_us(B(51) ? 10 : 1);
    out_set(s_pins.sck, 0);
  }
  return in;
}
static void bb(const uint8_t *tx, uint8_t *rx, int n) {
  int i;
  out_set(s_pins.cs, 0);
  for (i = 0; i < n; i++) {
    uint8_t v = bb_byte(tx[i]);
    if (rx) rx[i] = v;
  }
  out_set(s_pins.cs, 1);
  esp_rom_delay_us(1);
}

#if CONFIG_IDF_TARGET_ESP32S3
static bool stalled(int c) {
  const uint32_t o = REG_READ(RTC_CNTL_OPTIONS0_REG), w = REG_READ(RTC_CNTL_SW_CPU_STALL_REG);
  const uint32_t c0 = (o >> (c ? RTC_CNTL_SW_STALL_APPCPU_C0_S : RTC_CNTL_SW_STALL_PROCPU_C0_S)) & 3;
  const uint32_t c1 = (w >> (c ? RTC_CNTL_SW_STALL_APPCPU_C1_S : RTC_CNTL_SW_STALL_PROCPU_C1_S)) & 0x3F;
  return c0 == 2 && c1 == 0x21;
}
#endif
#endif

esp_err_t mcp2515_port_restart_stop(int board_port, can_port_restart_report_t *out) {
  if (!out) return ESP_ERR_INVALID_ARG;
#if !STOP_KNOWN
  (void)board_port;
  return ESP_ERR_NOT_SUPPORTED;
#else
  uint32_t c0;
  memset(out, 0, sizeof *out);
  c0 = esp_cpu_get_cycle_count();
#if CONFIG_IDF_TARGET_ESP32S3
  {
    const int other = 1 - esp_cpu_get_core_id();
    if (!B(27) && !B(28) && (B(29) || !stalled(other))) esp_cpu_stall(other);
  }
#endif
  if ((s_set && board_port == s_cfg.board_port) || B(32) || (B(33) && s_set)) {
    uint8_t tx[4], rx[4];
    out->set_up = true;
    if (B(30)) {
      to_gpio(s_pins.cs);
      out_set(s_pins.cs, 1);
      out_en(s_pins.cs);
    } else {
      out_set(s_pins.cs, 1);
      out_en(s_pins.cs);
      to_gpio(s_pins.cs);
    }
    out_set(s_pins.sck, 0);
    out_en(s_pins.sck);
    to_gpio(s_pins.sck);
    out_set(s_pins.mosi, 0);
    out_en(s_pins.mosi);
    to_gpio(s_pins.mosi);
    REG_WRITE(IO_MUX_GPIO0_REG + 4u * (uint32_t)s_pins.miso, REG_READ(IO_MUX_GPIO0_REG + 4u * (uint32_t)s_pins.miso) | FUN_IE);
    if (B(31)) { tx[0] = OP_RESET; bb(tx, NULL, 1); }
    tx[0] = OP_RS; tx[1] = 0;
    bb(tx, rx, 2);
    if (B(34)) out->txreq = (uint32_t)(((rx[1] >> 6) & 1) | (((rx[1] >> 4) & 1) << 1) | (((rx[1] >> 2) & 1) << 2));
    else out->txreq = (uint32_t)(((rx[1] >> 2) & 1) | (((rx[1] >> 4) & 1) << 1) | (((rx[1] >> 6) & 1) << 2));
    tx[0] = OP_BM; tx[1] = R_CANCTRL; tx[2] = 0x10; tx[3] = 0x10;
    bb(tx, NULL, 4);
    tx[0] = OP_READ; tx[1] = R_CANCTRL; tx[2] = 0;
    bb(tx, rx, 3);
    out->abort_set = (rx[2] & 0x10) != 0;
  }
#if CONFIG_IDF_TARGET_ESP32S3
  if (B(28)) esp_cpu_stall(1 - esp_cpu_get_core_id());
#endif
  if (!B(35)) out->elapsed_us = (esp_cpu_get_cycle_count() - c0) / esp_rom_get_cpu_ticks_per_us();
  return ESP_OK;
#endif
}

/* ---- the can_port backend ---------------------------------------------- */

static esp_err_t o_up(void *c) { (void)c; return mcp2515_port_up(); }
static esp_err_t o_down(void *c) { (void)c; return mcp2515_port_down(); }
static bool o_is_up(void *c) { (void)c; return mcp2515_port_is_up(); }
static esp_err_t o_set_mode(void *c, can_port_mode_t m) {
  (void)c;
  if (m == CAN_PORT_MODE_NORMAL) return mcp2515_port_set_mode(MCP2515_PORT_MODE_NORMAL);
  if (m == CAN_PORT_MODE_LISTEN_ONLY) return mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY);
  if (B(48)) return mcp2515_port_set_mode(MCP2515_PORT_MODE_LOOPBACK);
  return ESP_ERR_NOT_SUPPORTED;
}
static esp_err_t o_configure(void *c, const can_port_settings_t *s) { (void)c; (void)s; return ESP_ERR_NOT_SUPPORTED; }
static esp_err_t o_receive(void *c, twai_message_t *m, TickType_t w) { (void)c; (void)w; return mcp2515_port_receive(m); }
static esp_err_t o_send(void *c, const twai_message_t *m, TickType_t w) { (void)c; (void)w; return mcp2515_port_send(m); }
static void o_service(void *c) { (void)c; mcp2515_port_service(s_clock_ms); }
static esp_err_t o_status(void *c, can_port_status_t *o) {
  mcp2515_port_status_t s;
  (void)c;
  mcp2515_port_status(&s);
  return mcp2515_port_can_status(&s, o);
}

esp_err_t mcp2515_port_can_status(const mcp2515_port_status_t *sp, can_port_status_t *o) {
  mcp2515_port_status_t s;
  if (!sp || !o) return ESP_ERR_INVALID_ARG;
  s = *sp;
  if (B(56)) mcp2515_port_status(&s);
  memset(o, 0, sizeof *o);
  o->state = !s.up ? CAN_PORT_STATE_DOWN : s.bus_off ? CAN_PORT_STATE_BUS_OFF : CAN_PORT_STATE_RUNNING;
  o->tx_pending = s.tx_ring_used + s.tx_buffers_busy;
  o->rx_waiting = s.rx_ring_used;
  o->tec = s.tec;
  o->rec = s.rec;
  o->rx_queue_len = B(57) ? 0 : s_cfg.rx_ring_len;
  o->bus_off = s.bus_off;
  o->rx_frames = s.rx_taken;
  o->tx_frames = s.tx_queued;
  o->rx_lost_queue_full = s.rx_ring_full;
  o->rx_lost_overrun = s.rx_overruns;
  o->rx_lost = s.rx_ring_full + s.rx_overruns;
  o->rx_lost_is_bound = !B(49);
  o->tx_dropped = s.tx_dropped;
  o->tx_refused = s.tx_refused;
  o->tx_failed = s.tx_failed;
  o->bus_errors = s.bus_errors;
  o->bus_off_entries = s.bus_off_entries;
  o->tx_discarded_teardown = s.tx_discarded_teardown;
  o->rx_discarded_teardown = s.rx_discarded_teardown;
  o->rx_flushed = s.rx_flushed;
  o->rx_high_water = s.rx_high_water;
  o->bring_ups = s.bring_ups;
  return ESP_OK;
}
static void o_flush(void *c) { (void)c; mcp2515_port_flush_rx(); }

const can_port_ops_t mcp2515_port_ops = {
    "mcp2515_port (stand-in)", o_up, o_down, o_is_up, o_set_mode, o_configure,
    o_receive, o_send, o_service, o_status, o_flush,
};
