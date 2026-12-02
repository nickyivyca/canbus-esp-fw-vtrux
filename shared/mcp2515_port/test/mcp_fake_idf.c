/* The ESP-IDF side of the MCP2515 fake (mcp_fake_idf.h). Each behaviour
 * that is not ESP-IDF v5.4.2's own is named in README.md, "The ESP-IDF
 * calls". */
#include "mcp_fake_idf.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "board.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_rom_gpio.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/task.h"
#include "mcp2515_fake.h"
#include "soc/gpio_reg.h"
#include "soc/gpio_sig_map.h"
#include "soc/io_mux_reg.h"
#include "soc/rtc_cntl_reg.h"

#define NPINS 49
#define CPU_MHZ 240u
/* The SPI peripheral's output signals on the GPIO matrix, host-only ids. */
#define SIG_SPI_BASE 1000u
#define TX_MAX 32

enum { ROLE_NONE, ROLE_CS, ROLE_SCK, ROLE_MOSI };
enum { DRV_NONE, DRV_GPIO, DRV_PERIPH };

struct spi_device_t {
  int used;
};
static struct spi_device_t s_dev;

static struct {
  mcp_fake_board_t board;
  mcp_fake_idf_spi_t spi;
  bool bus_up[3];
  bool dev_up;
  bool fail_add;
  uint32_t dev_hz;

  int cfg_mode[NPINS], cfg_pu[NPINS], cfg_pd[NPINS], cfg_intr[NPINS];
  uint32_t gpio_configs, int_reads, unconfigured_reads;

  uint64_t out, en;
  uint32_t iomux[NPINS];
  bool matrix[NPINS];
  uint32_t out_sig[NPINS];
  int level[NPINS];
  int drv[NPINS];
  int p_cs, p_sck, p_mosi;  /* the SPI peripheral's own levels */

  uint32_t reg_writes, reg_unknown, in_no_ie, floating, sig_misuse, rom_calls;

  struct {
    bool active;
    uint8_t tx[TX_MAX];
    size_t nbits, bit;
    int phase;
    uint64_t next_ns;
  } async;
  uint32_t act_period_us;
  uint8_t act_tx[TX_MAX];
  size_t act_len;
  uint64_t act_next_ns;
  uint32_t other_started;

  bool two;
  int core;
  bool stalled[2];
  uint32_t stalls, restalls, unstalls, stall_misuse;
  bool stall_seen;
  uint32_t writes_at_stall;

  uint32_t delays, task_delays, logs, allocs, alloc_calls, frees, fail_from;
  uint64_t delay_us, task_ms;
} s;

/* ---- pads ------------------------------------------------------------- */

static int role(int pin) {
  if (pin == s.board.cs) return ROLE_CS;
  if (pin == s.board.sck) return ROLE_SCK;
  if (pin == s.board.mosi) return ROLE_MOSI;
  return ROLE_NONE;
}

static bool peripheral_owns(int pin) {
  const int r = role(pin);
  if (r == ROLE_NONE) return false;
  if (r == ROLE_CS) return s.dev_up && pin == s.spi.dev_cs;
  return s.bus_up[s.board.host] &&
         (pin == s.spi.sclk || pin == s.spi.mosi);
}

static int driver_of(int pin) {
  if (s.matrix[pin]) {
    if (s.out_sig[pin] == SIG_GPIO_OUT_IDX) return DRV_GPIO;
    if (s.out_sig[pin] == SIG_SPI_BASE + (uint32_t)role(pin) && peripheral_owns(pin)) return DRV_PERIPH;
    return DRV_NONE;
  }
  return peripheral_owns(pin) ? DRV_PERIPH : DRV_NONE;
}

static int new_level(int pin) {
  const int d = driver_of(pin);
  if (d != s.drv[pin] && d == DRV_GPIO && !((s.en >> pin) & 1)) s.floating++;
  s.drv[pin] = d;
  if (d == DRV_GPIO) return ((s.en >> pin) & 1) ? (int)((s.out >> pin) & 1) : s.level[pin];
  if (d == DRV_PERIPH) {
    switch (role(pin)) {
      case ROLE_CS: return s.p_cs;
      case ROLE_SCK: return s.p_sck;
      default: return s.p_mosi;
    }
  }
  return s.level[pin];  /* floating: keeps its level (ASSUMED) */
}

/* The three pads' levels after any change, each change an edge at the
 * chip: CS rising first, then MOSI, then SCK, then CS falling. */
static void apply_pads(void) {
  const int cs = s.board.cs, sck = s.board.sck, mosi = s.board.mosi;
  const int ncs = new_level(cs), nsck = new_level(sck), nmosi = new_level(mosi);
  if (s.level[cs] == 0 && ncs == 1) { s.level[cs] = 1; mcp_fake_cs_high(); }
  s.level[mosi] = nmosi;
  if (s.level[sck] == 0 && nsck == 1) { s.level[sck] = 1; mcp_fake_sck_rise(s.level[mosi]); }
  if (s.level[sck] == 1 && nsck == 0) { s.level[sck] = 0; mcp_fake_sck_fall(); }
  if (s.level[cs] == 1 && ncs == 0) { s.level[cs] = 0; mcp_fake_cs_low(); }
}

static bool routed(void) {
  return driver_of(s.board.cs) == DRV_PERIPH && driver_of(s.board.sck) == DRV_PERIPH &&
         driver_of(s.board.mosi) == DRV_PERIPH;
}

/* ---- the SPI peripheral ------------------------------------------------ */

static uint64_t half_ns(void) { return 500000000ull / (s.dev_hz ? s.dev_hz : 10000000u); }
static uint64_t full_ns(void) { return 1000000000ull / (s.dev_hz ? s.dev_hz : 10000000u); }
static int tx_bit(const uint8_t *tx, size_t i) { return (tx[i / 8] >> (7 - i % 8)) & 1; }

/* One transaction of this core, clocked at once. */
static void trans_sync(const uint8_t *tx, uint8_t *rx, size_t nbits) {
  size_t i;
  s.p_cs = 0;
  apply_pads();
  for (i = 0; i < nbits; i++) {
    int b;
    mcp_fake_advance_ns(half_ns());
    s.p_mosi = tx_bit(tx, i);
    apply_pads();
    s.p_sck = 1;
    apply_pads();
    b = mcp_fake_miso();
    if (rx) {
      if (i % 8 == 0) rx[i / 8] = 0;
      rx[i / 8] = (uint8_t)(rx[i / 8] | (b << (7 - i % 8)));
    }
    mcp_fake_advance_ns(full_ns() - half_ns());
    s.p_sck = 0;
    apply_pads();
  }
  s.p_cs = 1;
  apply_pads();
}

static void async_start(const uint8_t *tx, size_t len, unsigned bits_now) {
  size_t i;
  if (len > TX_MAX) len = TX_MAX;
  memcpy(s.async.tx, tx, len);
  s.async.nbits = len * 8;
  s.async.bit = 0;
  s.async.phase = 0;
  s.async.active = true;
  s.other_started++;
  s.p_cs = 0;
  apply_pads();
  for (i = 0; i < bits_now && i < s.async.nbits; i++) {
    mcp_fake_advance_ns(half_ns());
    s.p_mosi = tx_bit(s.async.tx, i);
    apply_pads();
    s.p_sck = 1;
    apply_pads();
    mcp_fake_advance_ns(full_ns() - half_ns());
    s.p_sck = 0;
    apply_pads();
    s.async.bit++;
  }
  s.async.next_ns = mcp_fake_now_ns() + half_ns();
  if (s.async.bit >= s.async.nbits) {
    s.async.active = false;
    s.p_cs = 1;
    apply_pads();
  }
}

static void async_step(void) {
  if (s.async.phase == 0) {
    s.p_mosi = tx_bit(s.async.tx, s.async.bit);
    apply_pads();
    s.p_sck = 1;
    apply_pads();
    s.async.phase = 1;
    s.async.next_ns += full_ns() - half_ns();
    return;
  }
  s.p_sck = 0;
  apply_pads();
  s.async.phase = 0;
  if (++s.async.bit >= s.async.nbits) {
    s.async.active = false;
    s.p_cs = 1;
    apply_pads();
    return;
  }
  s.async.next_ns += half_ns();
}

static bool other_running(void) { return s.two && !s.stalled[1 - s.core]; }

static void idf_advance_to(uint64_t target) {
  for (;;) {
    uint64_t next = UINT64_MAX;
    int kind = 0;
    if (s.async.active && s.async.next_ns < next) { next = s.async.next_ns; kind = 1; }
    if (s.act_period_us && other_running() && s.act_next_ns < next) { next = s.act_next_ns; kind = 2; }
    if (kind == 0 || next > target) break;
    if (next > mcp_fake_now_ns()) mcp_fake_advance_ns(next - mcp_fake_now_ns());
    if (kind == 1) {
      async_step();
    } else {
      if (!s.async.active) async_start(s.act_tx, s.act_len, 0);
      s.act_next_ns += (uint64_t)s.act_period_us * 1000ull;
    }
  }
  if (target > mcp_fake_now_ns()) mcp_fake_advance_ns(target - mcp_fake_now_ns());
}

/* ---- reset and the board --------------------------------------------- */

void mcp_fake_idf_reset(void) {
  int i;
  memset(&s, 0, sizeof s);
  s.board.ports = 2;
  s.board.spi_port = 1;
  s.board.host = SPI2_HOST;
  s.board.cs = 10;
  s.board.sck = 12;
  s.board.miso = 13;
  s.board.mosi = 11;
  s.board.irq = 3;
  s.board.crystal_hz = 16000000u;
  s.board.iomux = true;
  s.spi.host = s.spi.mosi = s.spi.miso = s.spi.sclk = s.spi.dev_cs = -1;
  s.spi.dma = s.spi.dev_mode = -1;
  for (i = 0; i < NPINS; i++) {
    s.cfg_mode[i] = s.cfg_pu[i] = s.cfg_pd[i] = s.cfg_intr[i] = -1;
    s.matrix[i] = true;
    s.out_sig[i] = SIG_GPIO_OUT_IDX;
    s.iomux[i] = (uint32_t)PIN_FUNC_GPIO << MCU_SEL_S;
    s.drv[i] = DRV_GPIO;
  }
  s.level[s.board.cs] = 1;
  s.p_cs = 1;
  s.two = true;
}

void mcp_fake_idf_set_board(const mcp_fake_board_t *b) {
  s.board = *b;
  s.level[b->cs] = 1;
}
mcp_fake_board_t mcp_fake_idf_board(void) { return s.board; }

int board_can_ports(void) { return s.board.ports; }
board_can_kind_t board_can_kind(int port) {
  if (port == s.board.spi_port) return BOARD_CAN_SPI;
  if (port >= 0 && port < s.board.ports) return BOARD_CAN_TWAI;
  return BOARD_CAN_NONE;
}
/* As the x2's board.c answers: no such port or no `out`, invalid argument;
 * a port that is not SPI, not supported. */
esp_err_t board_spi_can(int port, board_spi_can_t *out) {
  if (!out || port < 0 || port >= s.board.ports) return ESP_ERR_INVALID_ARG;
  if (board_can_kind(port) != BOARD_CAN_SPI) return ESP_ERR_NOT_SUPPORTED;
  out->controller = BOARD_SPI_CAN_MCP2515;
  out->host = (spi_host_device_t)s.board.host;
  out->cs = (gpio_num_t)s.board.cs;
  out->sck = (gpio_num_t)s.board.sck;
  out->miso = (gpio_num_t)s.board.miso;
  out->mosi = (gpio_num_t)s.board.mosi;
  out->irq = (gpio_num_t)s.board.irq;
  out->crystal_hz = s.board.crystal_hz;
  return ESP_OK;
}

/* ---- spi_master -------------------------------------------------------- */

static void route_to_peripheral(int pin) {
  if (pin < 0 || pin >= NPINS) return;
  if (s.board.iomux) {
    s.matrix[pin] = false;
    s.iomux[pin] = (s.iomux[pin] & ~((uint32_t)MCU_SEL << MCU_SEL_S)) | (4u << MCU_SEL_S);
  } else {
    s.matrix[pin] = true;
    s.out_sig[pin] = SIG_SPI_BASE + (uint32_t)role(pin);
  }
}

esp_err_t spi_bus_initialize(spi_host_device_t host, const spi_bus_config_t *cfg, spi_dma_chan_t dma) {
  if ((int)host < 0 || (int)host > 2 || !cfg) { s.spi.bus_init_refused++; return ESP_ERR_INVALID_ARG; }
  if (s.bus_up[host]) { s.spi.bus_init_refused++; return ESP_ERR_INVALID_STATE; }
  if (cfg->mosi_io_num >= NPINS || cfg->miso_io_num >= NPINS || cfg->sclk_io_num >= NPINS) {
    s.spi.bus_init_refused++;
    return ESP_ERR_INVALID_ARG;
  }
  s.bus_up[host] = true;
  s.spi.bus_inits++;
  s.spi.host = (int)host;
  s.spi.mosi = cfg->mosi_io_num;
  s.spi.miso = cfg->miso_io_num;
  s.spi.sclk = cfg->sclk_io_num;
  s.spi.dma = (int)dma;
  s.p_sck = 0;
  s.p_mosi = cfg->data_io_default_level ? 1 : 0;
  route_to_peripheral(cfg->sclk_io_num);
  route_to_peripheral(cfg->mosi_io_num);
  if (cfg->miso_io_num >= 0) s.iomux[cfg->miso_io_num] |= FUN_IE;
  apply_pads();
  return ESP_OK;
}

esp_err_t spi_bus_add_device(spi_host_device_t host, const spi_device_interface_config_t *cfg,
                             spi_device_handle_t *handle) {
  if (!cfg || !handle || (int)host < 0 || (int)host > 2) return ESP_ERR_INVALID_ARG;
  if (!s.bus_up[host]) return ESP_ERR_INVALID_STATE;
  if (cfg->clock_speed_hz <= 0 || cfg->spics_io_num >= NPINS) return ESP_ERR_INVALID_ARG;
  if (s.fail_add) return ESP_ERR_NO_MEM;
  s.spi.devices++;
  s.spi.dev_mode = cfg->mode;
  s.spi.dev_clock_hz = cfg->clock_speed_hz;
  s.spi.dev_cs = cfg->spics_io_num;
  s.spi.dev_queue_size = cfg->queue_size;
  s.spi.dev_flags = cfg->flags;
  s.dev_hz = (uint32_t)cfg->clock_speed_hz;
  /* The peripheral times each bit itself (trans_sync); this keeps the
   * chip's own byte calls at the same rate for a test that mixes them. */
  mcp_fake_set_spi_hz(s.dev_hz);
  s.dev_up = true;
  s.p_cs = 1;
  route_to_peripheral(cfg->spics_io_num);
  apply_pads();
  *handle = &s_dev;
  return ESP_OK;
}

esp_err_t spi_device_polling_transmit(spi_device_handle_t h, spi_transaction_t *t) {
  const uint8_t *tx;
  uint8_t *rx;
  uint8_t rxtmp[TX_MAX];
  size_t nbytes;
  s.spi.transactions++;
  if (!h || !s.dev_up || !t || t->length == 0 || t->length % 8 ||
      (!(t->flags & SPI_TRANS_USE_TXDATA) && !t->tx_buffer) || t->length / 8 > TX_MAX) {
    s.spi.trans_bad++;
    return ESP_ERR_INVALID_ARG;
  }
  if (t->flags) s.spi.trans_flags++;
  if (!routed()) s.spi.trans_unrouted++;
  if (s.async.active) s.spi.trans_during_other++;
  nbytes = t->length / 8;
  tx = (t->flags & SPI_TRANS_USE_TXDATA) ? t->tx_data : (const uint8_t *)t->tx_buffer;
  rx = (t->flags & SPI_TRANS_USE_RXDATA) ? t->rx_data : (uint8_t *)t->rx_buffer;
  trans_sync(tx, rxtmp, nbytes * 8);
  if (rx) {
    size_t n = t->rxlength ? t->rxlength / 8 : nbytes;
    if (n > nbytes) n = nbytes;
    memcpy(rx, rxtmp, n);
  }
  return ESP_OK;
}

esp_err_t spi_bus_free(spi_host_device_t host) {
  if ((int)host < 0 || (int)host > 2) { s.spi.bus_free_refused++; return ESP_ERR_INVALID_ARG; }
  if (!s.bus_up[host] || (s.dev_up && s.spi.host == (int)host)) {
    s.spi.bus_free_refused++;
    return ESP_ERR_INVALID_STATE;
  }
  s.bus_up[host] = false;
  s.spi.bus_frees++;
  apply_pads();
  return ESP_OK;
}

void mcp_fake_idf_fail_add_device(bool fail) { s.fail_add = fail; }
bool mcp_fake_idf_bus_up(int host) { return host >= 0 && host <= 2 && s.bus_up[host]; }

mcp_fake_idf_spi_t mcp_fake_idf_spi(void) { return s.spi; }

/* ---- gpio --------------------------------------------------------------- */

esp_err_t gpio_config(const gpio_config_t *c) {
  int i;
  if (!c || !c->pin_bit_mask || (c->pin_bit_mask >> NPINS)) return ESP_ERR_INVALID_ARG;
  s.gpio_configs++;
  for (i = 0; i < NPINS; i++) {
    if (!((c->pin_bit_mask >> i) & 1)) continue;
    s.cfg_mode[i] = (int)c->mode;
    s.cfg_pu[i] = (int)c->pull_up_en;
    s.cfg_pd[i] = (int)c->pull_down_en;
    s.cfg_intr[i] = (int)c->intr_type;
    if (c->mode & GPIO_MODE_INPUT) s.iomux[i] |= FUN_IE;
  }
  return ESP_OK;
}

int gpio_get_level(gpio_num_t pin) {
  if ((int)pin < 0 || (int)pin >= NPINS) return 0;
  if (s.cfg_mode[pin] < 0 || !(s.cfg_mode[pin] & GPIO_MODE_INPUT)) s.unconfigured_reads++;
  if ((int)pin == s.board.irq) {
    s.int_reads++;
    return mcp_fake_int_level();
  }
  if ((int)pin == s.board.miso) return mcp_fake_miso();
  return s.level[pin];
}

uint32_t mcp_fake_idf_gpio_configs(void) { return s.gpio_configs; }
void mcp_fake_idf_gpio_cfg(int pin, int *mode, int *pu, int *pd, int *intr) {
  if (pin < 0 || pin >= NPINS) { *mode = *pu = *pd = *intr = -1; return; }
  *mode = s.cfg_mode[pin];
  *pu = s.cfg_pu[pin];
  *pd = s.cfg_pd[pin];
  *intr = s.cfg_intr[pin];
}
uint32_t mcp_fake_idf_int_reads(void) { return s.int_reads; }
uint32_t mcp_fake_idf_unconfigured_reads(void) { return s.unconfigured_reads; }

/* ---- registers ---------------------------------------------------------- */

static uint32_t in_bits(int base) {
  uint32_t v = 0;
  int i;
  for (i = base; i < base + 32 && i < NPINS; i++) {
    int lvl;
    if (!(s.iomux[i] & FUN_IE)) {
      if (i == s.board.miso) s.in_no_ie++;
      continue;
    }
    if (i == s.board.irq) lvl = mcp_fake_int_level();
    else if (i == s.board.miso) lvl = mcp_fake_miso();
    else lvl = s.level[i];
    if (lvl) v |= 1u << (i - base);
  }
  return v;
}

uint32_t mcp_fake_idf_reg_read(uint32_t a) {
  if (a == GPIO_OUT_REG) return (uint32_t)s.out;
  if (a == GPIO_OUT1_REG) return (uint32_t)(s.out >> 32);
  if (a == GPIO_ENABLE_REG) return (uint32_t)s.en;
  if (a == GPIO_ENABLE1_REG) return (uint32_t)(s.en >> 32);
  if (a == GPIO_IN_REG) return in_bits(0);
  if (a == GPIO_IN1_REG) return in_bits(32);
  if (a >= IO_MUX_GPIO0_REG && a < IO_MUX_GPIO0_REG + 4u * NPINS && (a - IO_MUX_GPIO0_REG) % 4 == 0)
    return s.iomux[(a - IO_MUX_GPIO0_REG) / 4];
  if (a == RTC_CNTL_OPTIONS0_REG)
    return (s.stalled[0] ? 2u << RTC_CNTL_SW_STALL_PROCPU_C0_S : 0u) |
           (s.stalled[1] ? 2u << RTC_CNTL_SW_STALL_APPCPU_C0_S : 0u);
  if (a == RTC_CNTL_SW_CPU_STALL_REG)
    return (s.stalled[0] ? 0x21u << RTC_CNTL_SW_STALL_PROCPU_C1_S : 0u) |
           (s.stalled[1] ? 0x21u << RTC_CNTL_SW_STALL_APPCPU_C1_S : 0u);
  s.reg_unknown++;
  return 0;
}

void mcp_fake_idf_reg_write(uint32_t a, uint32_t v) {
  const uint64_t lo = v, hi = (uint64_t)v << 32;
  if (a == GPIO_OUT_W1TS_REG) s.out |= lo;
  else if (a == GPIO_OUT_W1TC_REG) s.out &= ~lo;
  else if (a == GPIO_OUT1_W1TS_REG) s.out |= hi;
  else if (a == GPIO_OUT1_W1TC_REG) s.out &= ~hi;
  else if (a == GPIO_OUT_REG) s.out = (s.out & ~0xFFFFFFFFull) | lo;
  else if (a == GPIO_OUT1_REG) s.out = (s.out & 0xFFFFFFFFull) | hi;
  else if (a == GPIO_ENABLE_W1TS_REG) s.en |= lo;
  else if (a == GPIO_ENABLE_W1TC_REG) s.en &= ~lo;
  else if (a == GPIO_ENABLE1_W1TS_REG) s.en |= hi;
  else if (a == GPIO_ENABLE1_W1TC_REG) s.en &= ~hi;
  else if (a == GPIO_ENABLE_REG) s.en = (s.en & ~0xFFFFFFFFull) | lo;
  else if (a == GPIO_ENABLE1_REG) s.en = (s.en & 0xFFFFFFFFull) | hi;
  else if (a >= IO_MUX_GPIO0_REG && a < IO_MUX_GPIO0_REG + 4u * NPINS && (a - IO_MUX_GPIO0_REG) % 4 == 0) {
    const int n = (int)((a - IO_MUX_GPIO0_REG) / 4);
    s.iomux[n] = v;
    s.matrix[n] = ((v >> MCU_SEL_S) & MCU_SEL) == PIN_FUNC_GPIO;
  } else {
    s.reg_unknown++;
    return;
  }
  s.reg_writes++;
  apply_pads();
}

void esp_rom_gpio_pad_select_gpio(uint32_t n) {
  if (n >= NPINS) { s.reg_unknown++; return; }
  s.rom_calls++;
  s.iomux[n] = (s.iomux[n] & ~((uint32_t)MCU_SEL << MCU_SEL_S)) | ((uint32_t)PIN_FUNC_GPIO << MCU_SEL_S);
  s.matrix[n] = true;
  apply_pads();
}

void esp_rom_gpio_connect_out_signal(uint32_t n, uint32_t sig, bool out_inv, bool oen_inv) {
  if (n >= NPINS) { s.reg_unknown++; return; }
  s.rom_calls++;
  if (out_inv || oen_inv || sig != SIG_GPIO_OUT_IDX) s.sig_misuse++;
  s.out_sig[n] = sig;
  apply_pads();
}

int mcp_fake_idf_pad_level(int pin) { return (pin >= 0 && pin < NPINS) ? s.level[pin] : -1; }
bool mcp_fake_idf_pad_on_gpio(int pin) { return pin >= 0 && pin < NPINS && driver_of(pin) == DRV_GPIO; }
uint32_t mcp_fake_idf_reg_writes(void) { return s.reg_writes; }
uint32_t mcp_fake_idf_reg_unknown(void) { return s.reg_unknown; }
uint32_t mcp_fake_idf_in_reads_no_ie(void) { return s.in_no_ie; }
uint32_t mcp_fake_idf_floating(void) { return s.floating; }
uint32_t mcp_fake_idf_signal_misuse(void) { return s.sig_misuse; }

/* ---- the other core ----------------------------------------------------- */

void mcp_fake_idf_other_core_in_transaction(const uint8_t *tx, size_t len, unsigned bits_now) {
  async_start(tx, len, bits_now);
}
void mcp_fake_idf_set_other_core_activity(uint32_t period_us, const uint8_t *tx, size_t len) {
  s.act_period_us = period_us;
  if (len > TX_MAX) len = TX_MAX;
  if (tx) memcpy(s.act_tx, tx, len);
  s.act_len = len;
  s.act_next_ns = mcp_fake_now_ns() + (uint64_t)period_us * 1000ull;
}
uint32_t mcp_fake_idf_other_core_transactions(void) { return s.other_started; }
bool mcp_fake_idf_other_transaction_running(void) { return s.async.active; }

/* ---- cores -------------------------------------------------------------- */

void mcp_fake_idf_set_two_cores(bool two) { s.two = two; }
void mcp_fake_idf_set_core(int core) { s.core = core & 1; }
void mcp_fake_idf_set_stalled(int core, bool st) { s.stalled[core & 1] = st; }
bool mcp_fake_idf_stalled(int core) { return s.stalled[core & 1]; }

int esp_cpu_get_core_id(void) { return s.core; }

void esp_cpu_stall(int c) {
  if (!s.two || c == s.core || c < 0 || c > 1) { s.stall_misuse++; return; }
  if (s.stalled[c]) s.restalls++;
  else s.stalls++;
  if (!s.stall_seen) {
    s.stall_seen = true;
    s.writes_at_stall = s.reg_writes + s.rom_calls;
  }
  s.stalled[c] = true;
}

void esp_cpu_unstall(int c) {
  if (c < 0 || c > 1) return;
  s.unstalls++;
  s.stalled[c] = false;
}

uint32_t mcp_fake_idf_stalls(void) { return s.stalls; }
uint32_t mcp_fake_idf_restalls(void) { return s.restalls; }
uint32_t mcp_fake_idf_unstalls(void) { return s.unstalls; }
uint32_t mcp_fake_idf_stall_misused(void) { return s.stall_misuse; }
uint32_t mcp_fake_idf_writes_at_first_stall(void) { return s.writes_at_stall; }
bool mcp_fake_idf_stall_seen(void) { return s.stall_seen; }

/* ---- time and the rest ------------------------------------------------ */

__attribute__((weak)) int64_t esp_timer_get_time(void) { return (int64_t)mcp_fake_now_us(); }

void esp_rom_delay_us(uint32_t us) {
  s.delays++;
  s.delay_us += us;
  idf_advance_to(mcp_fake_now_ns() + (uint64_t)us * 1000ull);
}

uint32_t esp_rom_get_cpu_ticks_per_us(void) { return CPU_MHZ; }

esp_cpu_cycle_count_t esp_cpu_get_cycle_count(void) {
  return (esp_cpu_cycle_count_t)(mcp_fake_now_ns() * CPU_MHZ / 1000ull);
}

void vTaskDelay(const TickType_t ticks) {
  const uint64_t ms = (uint64_t)ticks * 1000ull / configTICK_RATE_HZ;
  s.task_delays++;
  s.task_ms += ms;
  idf_advance_to(mcp_fake_now_ns() + ms * 1000000ull);
}

void mcp_fake_idf_advance_us(uint64_t us) { idf_advance_to(mcp_fake_now_ns() + us * 1000ull); }

void *heap_caps_calloc(size_t n, size_t size, uint32_t caps) {
  (void)caps;
  s.alloc_calls++;
  if (s.fail_from && s.alloc_calls >= s.fail_from) return NULL;
  s.allocs++;
  return calloc(n, size);
}

void heap_caps_free(void *p) {
  if (p) s.frees++;
  free(p);
}

void mcp_fake_idf_log(char level, const char *tag, const char *fmt, ...) {
  s.logs++;
  if (getenv("MCP_FAKE_LOG_PRINT")) {
    va_list ap;
    va_start(ap, fmt);
    printf("%c (%s) ", level, tag);
    vprintf(fmt, ap);
    printf("\n");
    va_end(ap);
  }
}

uint32_t mcp_fake_idf_delays(void) { return s.delays; }
uint64_t mcp_fake_idf_delay_us_total(void) { return s.delay_us; }
uint32_t mcp_fake_idf_task_delays(void) { return s.task_delays; }
uint64_t mcp_fake_idf_task_delay_ms_total(void) { return s.task_ms; }
uint32_t mcp_fake_idf_logs(void) { return s.logs; }
uint32_t mcp_fake_idf_allocs(void) { return s.allocs; }
uint32_t mcp_fake_idf_frees(void) { return s.frees; }
void mcp_fake_idf_fail_alloc_from(uint32_t n) { s.fail_from = n ? s.alloc_calls + n : 0; }
