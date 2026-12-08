/* The port's cases on the MCP2515 fake (../SPEC.md M2 to M13, and can_port
 * C7 for an SPI port). Written from the spec and the port's header
 * (../include/mcp2515_port.h), not from its code. Each case runs in its own
 * process, because the port is set up once per program (M2), from a fresh
 * chip (mcp2515_fake.h) and a fresh ESP-IDF side (mcp_fake_idf.h).
 *
 * The Makefile builds this file three times, for the three kinds of chip
 * M12 names: MCP_FAKE_TARGET 0 (the S3, two cores, the stall known), 1 (the
 * C3, one core) and 2 (a two-core chip the stop does not know).
 *
 *   test_port_on_fake [case ...]    no names: every case
 *
 * Exit 0: every case passed. Each failed check prints its line. */
#define _POSIX_C_SOURCE 200809L
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#include "can_port.h"
#include "driver/spi_master.h"
#include "mcp2515_fake.h"
#include "mcp2515_port.h"
#include "mcp_fake_idf.h"

#ifndef MCP_FAKE_TARGET
#define MCP_FAKE_TARGET 0
#endif

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(c) check_((c), #c, __LINE__)
#define CHECKF(c, ...) checkf_((c), __LINE__, __VA_ARGS__)
static void check_(int ok, const char *what, int line) {
  g_checks++;
  if (!ok) {
    g_fails++;
    printf("  FAIL %s line %d: %s\n", g_case, line, what);
  }
}
static void checkf_(int ok, int line, const char *fmt, ...) {
  va_list ap;
  g_checks++;
  if (ok) return;
  g_fails++;
  printf("  FAIL %s line %d: ", g_case, line);
  va_start(ap, fmt);
  vprintf(fmt, ap);
  va_end(ap);
  printf("\n");
}

/* ---- helpers ------------------------------------------------------------- */

#define SEG_DEFAULT 500000u
#define SPI_DEFAULT 10000000u

static mcp2515_port_config_t g_cfg;

/* A fresh chip on a segment of `bitrate`, a fresh ESP-IDF side, and the
 * defaults for port 1 (the x2's SPI CAN port). Nothing set up. */
static void fresh(uint32_t bitrate) {
  mcp_fake_idf_reset();
#if MCP_FAKE_TARGET == 1
  mcp_fake_idf_set_two_cores(false);
#endif
  mcp_fake_power_on(bitrate, SPI_DEFAULT);
  mcp2515_port_config_defaults(&g_cfg);
  g_cfg.board_port = 1;
  g_cfg.bitrate = bitrate;
}

/* fresh(), setup with g_cfg as the case changed it, and bring-up. */
static void start_cfg(void) {
  esp_err_t e = mcp2515_port_setup(&g_cfg);
  CHECKF(e == ESP_OK, "setup returned %d", (int)e);
  e = mcp2515_port_up();
  CHECKF(e == ESP_OK, "up returned %d (step %d)", (int)e, (int)mcp2515_port_last_step());
}

static void start(void) {
  fresh(SEG_DEFAULT);
  start_cfg();
}

static uint32_t now_ms(void) { return (uint32_t)(mcp_fake_now_us() / 1000u); }
static void pass(void) { mcp2515_port_service(now_ms()); }

/* Time passes in steps of `step_us`, with a service pass after each. */
static void run_us(uint64_t us, uint32_t step_us) {
  const uint64_t end = mcp_fake_now_us() + us;
  while (mcp_fake_now_us() < end) {
    uint64_t left = end - mcp_fake_now_us();
    mcp_fake_idf_advance_us(left < step_us ? left : step_us);
    pass();
  }
}

static twai_message_t frame(uint32_t id, bool ext, uint8_t len, uint8_t tag) {
  twai_message_t m;
  int i;
  memset(&m, 0, sizeof m);
  m.identifier = id;
  m.extd = ext ? 1 : 0;
  m.data_length_code = len;
  for (i = 0; i < 8; i++) m.data[i] = (uint8_t)(tag + i * 17);
  if (len) m.data[0] = tag;
  return m;
}

static mcp_fake_frame_t wire_frame(uint32_t id, bool ext, uint8_t len, uint8_t tag) {
  mcp_fake_frame_t f;
  int i;
  memset(&f, 0, sizeof f);
  f.id = id;
  f.ext = ext;
  f.len = len;
  for (i = 0; i < 8; i++) f.data[i] = (uint8_t)(tag + i * 17);
  if (len) f.data[0] = tag;
  return f;
}

static esp_err_t send(uint32_t id, uint8_t tag) {
  twai_message_t m = frame(id, false, 8, tag);
  return mcp2515_port_send(&m);
}

static mcp2515_port_status_t st(void) {
  mcp2515_port_status_t s;
  memset(&s, 0xA5, sizeof s);
  CHECK(mcp2515_port_status(&s) == ESP_OK);
  return s;
}

/* SENT attempts on the wire, in order: their identifiers and first data
 * bytes. Returns how many. */
static size_t sent_log(uint32_t *ids, uint8_t *tags, size_t max) {
  size_t i, n = 0;
  for (i = 0; i < mcp_fake_wire_count(); i++) {
    const mcp_fake_wire_t *w = mcp_fake_wire(i);
    if (w->outcome != MCP_FAKE_TX_SENT) continue;
    if (n < max) {
      if (ids) ids[n] = w->frame.id;
      if (tags) tags[n] = w->frame.data[0];
    }
    n++;
  }
  return n;
}

static size_t outcomes(mcp_fake_tx_outcome_t o) {
  size_t i, n = 0;
  for (i = 0; i < mcp_fake_wire_count(); i++)
    if (mcp_fake_wire(i)->outcome == o) n++;
  return n;
}

/* Every frame waiting in the receive ring; returns how many. */
static size_t take_all(twai_message_t *out, size_t max) {
  size_t n = 0;
  twai_message_t m;
  while (mcp2515_port_receive(&m) == ESP_OK) {
    if (n < max) out[n] = m;
    n++;
  }
  return n;
}

static int busy_buffers(void) {
  int n, k = 0;
  for (n = 0; n < 3; n++)
    if (mcp_fake_tx_req(n)) k++;
  return k;
}

/* ======================================================================== */
/* M2: what each project chooses                                            */
/* ======================================================================== */

static void case_setup_refusals(void) {
  mcp2515_port_config_t c;
  mcp_fake_board_t b;
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_up() == ESP_ERR_INVALID_STATE);  /* before setup */
  CHECK(mcp2515_port_setup(NULL) == ESP_ERR_INVALID_ARG);
  c = g_cfg; c.rx_ring_len = 0;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
  c = g_cfg; c.tx_ring_len = 0;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
  c = g_cfg; c.spi_hz = 0;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
  c = g_cfg; c.spi_hz = MCP2515_PORT_SPI_HZ_MAX + 1;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
  c = g_cfg; c.mode = (mcp2515_port_mode_t)7;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
  c = g_cfg; c.bitrate = 100000;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
  c = g_cfg; c.bitrate = 800000;
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
  c = g_cfg; c.board_port = 0;  /* the x2's TWAI port */
  CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
  c = g_cfg; c.board_port = -1;
  CHECK(mcp2515_port_setup(&c) != ESP_OK);
  c = g_cfg; c.board_port = 5;
  CHECK(mcp2515_port_setup(&c) != ESP_OK);
  b = mcp_fake_idf_board();
  b.crystal_hz = 8000000u;
  mcp_fake_idf_set_board(&b);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_ERR_NOT_SUPPORTED);
  b.crystal_hz = 16000000u;
  mcp_fake_idf_set_board(&b);
  /* Nothing kept by any refusal. */
  CHECK(mcp_fake_idf_allocs() == mcp_fake_idf_frees());
  CHECK(!mcp_fake_idf_bus_up(1) && !mcp_fake_idf_bus_up(2));
  CHECK(mcp_fake_spi_bytes() == 0);
  /* A refused setup is not a setup: the next good one works, once. */
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_ERR_INVALID_STATE);
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_ERR_INVALID_STATE);
}

static void case_setup_spi_and_int(void) {
  mcp_fake_idf_spi_t s;
  int mode, pu, pd, intr;
  fresh(SEG_DEFAULT);
  g_cfg.spi_hz = 4000000;
  start_cfg();
  s = mcp_fake_idf_spi();
  CHECK(s.bus_inits == 1 && s.devices == 1);
  CHECK(s.host == 1);  /* SPI2_HOST, the board's (M1) */
  CHECK(s.mosi == 11 && s.miso == 13 && s.sclk == 12);
  CHECK(s.dev_mode == 0);
  CHECKF(s.dev_clock_hz == 4000000, "SPI clock %d, chosen 4 MHz", s.dev_clock_hz);
  CHECK(s.trans_bad == 0 && s.trans_unrouted == 0);
  mcp_fake_idf_gpio_cfg(3, &mode, &pu, &pd, &intr);
  CHECK(mode == GPIO_MODE_INPUT);
  CHECK(intr == GPIO_INTR_DISABLE);  /* M13: a level, no interrupt handler */
  CHECK(mcp_fake_idf_unconfigured_reads() == 0);
}

static void case_setup_fail_keeps_nothing(void) {
  uint32_t n;
  fresh(SEG_DEFAULT);
  /* The first allocation fails, then the second (the first made). */
  for (n = 1; n <= 2; n++) {
    mcp_fake_idf_fail_alloc_from(n);
    CHECKF(mcp2515_port_setup(&g_cfg) == ESP_ERR_NO_MEM, "alloc %u failed: setup not NO_MEM", n);
    CHECKF(mcp_fake_idf_allocs() == mcp_fake_idf_frees(), "alloc %u failed: %u made, %u freed", n,
           mcp_fake_idf_allocs(), mcp_fake_idf_frees());
    CHECK(!mcp_fake_idf_bus_up(1));
  }
  CHECK(mcp_fake_idf_allocs() >= 1);  /* the second pass made one */
  mcp_fake_idf_fail_alloc_from(0);
  mcp_fake_idf_fail_add_device(true);
  CHECK(mcp2515_port_setup(&g_cfg) != ESP_OK);
  CHECK(mcp_fake_idf_allocs() == mcp_fake_idf_frees());
  CHECKF(!mcp_fake_idf_bus_up(1), "bus kept after a failed spi_bus_add_device");
  mcp_fake_idf_fail_add_device(false);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  CHECK(mcp2515_port_up() == ESP_OK);
}

static void case_setup_bus_taken(void) {
  spi_bus_config_t bus;
  fresh(SEG_DEFAULT);
  memset(&bus, 0, sizeof bus);
  bus.mosi_io_num = 11; bus.miso_io_num = 13; bus.sclk_io_num = 12;
  bus.quadwp_io_num = bus.quadhd_io_num = -1;
  CHECK(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_DISABLED) == ESP_OK);
  CHECK(mcp2515_port_setup(&g_cfg) != ESP_OK);
  CHECK(mcp_fake_idf_allocs() == mcp_fake_idf_frees());
}

static uint32_t g_rate;
static void case_bitrate(void) {
  uint32_t ids[4];
  fresh(g_rate);
  start_cfg();
  CHECKF(mcp_fake_cnf_bitrate() == g_rate, "CNF gives %u, chosen %u", mcp_fake_cnf_bitrate(), g_rate);
  CHECK(send(0x123, 1) == ESP_OK);
  run_us(5000, 100);
  CHECK(sent_log(ids, NULL, 4) == 1 && ids[0] == 0x123);
  CHECK(mcp_fake_rate_mismatches() == 0);
}
static void case_bitrate_125k(void) { g_rate = 125000; case_bitrate(); }
static void case_bitrate_250k(void) { g_rate = 250000; case_bitrate(); }
static void case_bitrate_500k(void) { g_rate = 500000; case_bitrate(); }
static void case_bitrate_1m(void) { g_rate = 1000000; case_bitrate(); }

/* ======================================================================== */
/* M3: bring-up                                                             */
/* ======================================================================== */

static void case_bringup(void) {
  twai_message_t got[4];
  mcp_fake_frame_t f;
  fresh(SEG_DEFAULT);
  mcp_fake_set_reset_busy_ns(2000000);  /* 2 ms oscillator start-up */
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  CHECK(!mcp2515_port_is_up());
  CHECK(mcp_fake_resets() == 0);  /* setup does not bring up */
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECK(mcp2515_port_is_up());
  CHECK(mcp_fake_resets() == 1);
  CHECKF(mcp_fake_spi_while_resetting() == 0, "%u bytes in the oscillator wait",
         mcp_fake_spi_while_resetting());
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL);
  CHECKF(mcp_fake_reg(MCP_R_CANINTE) == (MCP_INTF_RX0IF | MCP_INTF_RX1IF),
         "CANINTE 0x%02x: the receive interrupts only", mcp_fake_reg(MCP_R_CANINTE));
  CHECK(mcp_fake_reg(MCP_R_RXB0CTRL) & MCP_RXB0_BUKT);
  CHECK(mcp_fake_acknowledging());
  CHECK(st().bring_ups == 1);
  CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_NONE);
  /* Every identifier accepted, and RXB0 rolls into RXB1: three frames, no
   * service between them... two buffers, so two. */
  f = wire_frame(0x7FF, false, 1, 1); mcp_fake_deliver(&f);
  f = wire_frame(0x1FFFFFFF, true, 2, 2); mcp_fake_deliver(&f);
  CHECK(mcp_fake_rx_full(0) && mcp_fake_rx_full(1));
  pass();
  f = wire_frame(0x000, false, 0, 3); mcp_fake_deliver(&f);
  f = wire_frame(0x00000001, true, 8, 4); mcp_fake_deliver(&f);
  pass();
  CHECK(take_all(got, 4) == 4);
  CHECK(got[0].identifier == 0x7FF && !got[0].extd && got[0].data[0] == 1);
  CHECK(got[1].identifier == 0x1FFFFFFF && got[1].extd && got[1].data_length_code == 2);
  CHECK(got[2].identifier == 0 && got[2].data_length_code == 0);
  CHECK(got[3].identifier == 1 && got[3].extd && got[3].data_length_code == 8);
}

static void case_bringup_resets_each_time(void) {
  start();
  CHECK(mcp2515_port_down() == ESP_OK);
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECK(mcp_fake_resets() == 2);
  CHECK(mcp2515_port_up() == ESP_OK);  /* up already: nothing */
  CHECK(mcp_fake_resets() == 2);
  CHECK(st().bring_ups == 2);
}

static void case_bringup_mode_delay(void) {
  fresh(SEG_DEFAULT);
  mcp_fake_set_mode_delay_ns(1000000);  /* 1 ms */
  start_cfg();
  CHECK(mcp2515_port_is_up());
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL);
}

static void case_bringup_mode_refused(void) {
  uint64_t t0;
  esp_err_t e;
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  mcp_fake_set_refuse_modes(1u << (MCP_MODE_NORMAL >> 5));
  t0 = mcp_fake_now_us();
  e = mcp2515_port_up();
  CHECK(e != ESP_OK);
  CHECKF(mcp_fake_now_us() - t0 <= 1000000u, "the failed bring-up took %llu us",
         (unsigned long long)(mcp_fake_now_us() - t0));
  CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_MODE);
  CHECK(!mcp2515_port_is_up());
  CHECK(!st().up);
  CHECK(send(0x10, 1) == ESP_ERR_INVALID_STATE);
  CHECK(st().bring_ups == 0);
  mcp_fake_set_refuse_modes(0);
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_NONE);
}

static void case_bringup_reset_step(void) {
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  /* The chip ignores SPI for longer than any oscillator wait: configuration
   * mode never reads back after the reset. */
  mcp_fake_set_reset_busy_ns(2000000000ull);
  CHECK(mcp2515_port_up() != ESP_OK);
  CHECKF(mcp2515_port_last_step() == MCP2515_PORT_STEP_RESET, "step %d",
         (int)mcp2515_port_last_step());
  CHECK(!mcp2515_port_is_up());
}

static void case_bringup_listen_only(void) {
  twai_message_t got[2];
  mcp_fake_frame_t f;
  fresh(SEG_DEFAULT);
  g_cfg.mode = MCP2515_PORT_MODE_LISTEN_ONLY;
  start_cfg();
  CHECK(mcp_fake_mode() == MCP_MODE_LISTEN);
  CHECK(!mcp_fake_acknowledging());
  CHECK(mcp2515_port_mode() == MCP2515_PORT_MODE_LISTEN_ONLY);
  f = wire_frame(0x321, false, 3, 9);
  mcp_fake_deliver(&f);
  pass();
  CHECK(take_all(got, 2) == 1 && got[0].identifier == 0x321);
}

static void case_bringup_loopback(void) {
  twai_message_t got[2];
  fresh(SEG_DEFAULT);
  g_cfg.mode = MCP2515_PORT_MODE_LOOPBACK;
  start_cfg();
  mcp_fake_set_acknowledged(false);
  CHECK(mcp_fake_mode() == MCP_MODE_LOOPBACK);
  {
    twai_message_t m = frame(0x1ABCDE, true, 5, 0x42);
    CHECK(mcp2515_port_send(&m) == ESP_OK);
  }
  run_us(3000, 100);
  CHECK(take_all(got, 2) == 1);
  CHECK(got[0].identifier == 0x1ABCDE && got[0].extd && got[0].data_length_code == 5 &&
        got[0].data[0] == 0x42 && got[0].data[4] == (uint8_t)(0x42 + 4 * 17));
  CHECK(outcomes(MCP_FAKE_TX_LOOPBACK) == 1);
  CHECK(outcomes(MCP_FAKE_TX_SENT) == 0 && outcomes(MCP_FAKE_TX_NO_ACK) == 0);
}

/* ======================================================================== */
/* M4: teardown and mode changes                                            */
/* ======================================================================== */

static void case_teardown(void) {
  mcp2515_port_status_t s0, s1;
  mcp_fake_frame_t f;
  uint64_t t;
  int i;
  start();
  for (i = 0; i < 3; i++) {
    f = wire_frame(0x100 + i, false, 1, (uint8_t)i);
    mcp_fake_deliver(&f);
    pass();
  }
  mcp_fake_set_acknowledged(false);
  for (i = 0; i < 6; i++) CHECK(send(0x200 + i, (uint8_t)i) == ESP_OK);
  pass();
  s0 = st();
  CHECK(s0.rx_ring_used == 3);
  CHECK(s0.tx_ring_used == 3 && s0.tx_buffers_busy == 3);
  CHECK(mcp2515_port_down() == ESP_OK);
  t = mcp_fake_now_ns();
  CHECK(!mcp2515_port_is_up());
  /* Nobody acknowledging: configuration mode once the attempt on the wire
   * ends (C17 on the X2), and the abort first (M4). */
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG);
  CHECK(!mcp_fake_acknowledging());
  CHECKF(mcp_fake_abat_sets() == 1, "%u aborts at the teardown", mcp_fake_abat_sets());
  s1 = st();
  CHECK(!s1.up);
  CHECK(s1.rx_ring_used == 0 && s1.tx_ring_used == 0);
  CHECKF(s1.rx_discarded_teardown == s0.rx_ring_used, "rx_discarded_teardown %u, ring held %u",
         s1.rx_discarded_teardown, s0.rx_ring_used);
  /* M4, M9: the ring's 3 and the 3 buffers' frames, none of which completed
   * (nobody acknowledging). */
  CHECKF(s1.tx_discarded_teardown == s0.tx_ring_used + s0.tx_buffers_busy,
         "tx_discarded_teardown %u, ring held %u, buffers %u", s1.tx_discarded_teardown,
         s0.tx_ring_used, s0.tx_buffers_busy);
  CHECK(outcomes(MCP_FAKE_TX_SENT) == 0);
  mcp_fake_set_acknowledged(true);
  mcp_fake_idf_advance_us(10000);
  CHECKF(mcp_fake_attempts_since(t + mcp_fake_abort_bound_ns()) == 0, "the chip transmitted after the teardown");
  {
    twai_message_t m;
    CHECK(mcp2515_port_receive(&m) == ESP_ERR_INVALID_STATE);
  }
  CHECK(mcp2515_port_down() == ESP_OK);  /* down already */
}

/* M4: the teardown aborts first, then asks for configuration mode. */
static void case_teardown_abort_first(void) {
  int i;
  start();
  mcp_fake_set_acknowledged(false);
  for (i = 0; i < 3; i++) CHECK(send(0x200 + i, (uint8_t)i) == ESP_OK);
  pass();
  CHECK(mcp2515_port_down() == ESP_OK);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG);
  CHECKF(mcp_fake_abat_sets() == 1 && mcp_fake_abat_set_ns() <= mcp_fake_mode_request_ns(),
         "abort %u at %llu ns, configuration asked at %llu ns", mcp_fake_abat_sets(),
         (unsigned long long)mcp_fake_abat_set_ns(), (unsigned long long)mcp_fake_mode_request_ns());
}

/* M4, M9: a frame on the wire at the teardown completes; acknowledged, it is
 * sent and not counted as discarded. The two waiting are aborted, never sent,
 * and counted with the ring's. */
static void case_teardown_completed_not_counted(void) {
  mcp2515_port_status_t s0, s1;
  int i;
  start();
  for (i = 0; i < 6; i++) CHECK(send(0x200 + i, (uint8_t)i) == ESP_OK);
  pass();
  CHECK(mcp_fake_sending_buf() >= 0);
  s0 = st();
  CHECK(s0.tx_ring_used == 3 && s0.tx_buffers_busy == 3);
  CHECK(mcp2515_port_down() == ESP_OK);
  mcp_fake_idf_advance_us(10000);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG);
  CHECKF(outcomes(MCP_FAKE_TX_SENT) == 1 && outcomes(MCP_FAKE_TX_ABORTED_WAITING) == 2,
         "sent %u, aborted waiting %u", (unsigned)outcomes(MCP_FAKE_TX_SENT),
         (unsigned)outcomes(MCP_FAKE_TX_ABORTED_WAITING));
  s1 = st();
  CHECKF(s1.tx_discarded_teardown == s0.tx_ring_used + s0.tx_buffers_busy - 1,
         "tx_discarded_teardown %u, ring held %u, buffers %u, one sent", s1.tx_discarded_teardown,
         s0.tx_ring_used, s0.tx_buffers_busy);
}

/* M4: the teardown waits for the mode, bounded. At 125 kbit/s, with a frame
 * on the wire that ends at the latest M8's bound allows, configuration mode
 * comes 183 bit times (1.46 ms) after the abort. */
static void case_teardown_waits_on_wire(void) {
  mcp2515_port_status_t s1;
  uint64_t t0;
  fresh(125000);
  start_cfg();
  mcp_fake_set_abort_worst_case(true);
  CHECK(send(0x300, 1) == ESP_OK);
  pass();
  CHECK(mcp_fake_sending_buf() >= 0);
  t0 = mcp_fake_now_ns();
  CHECK(mcp2515_port_down() == ESP_OK);
  CHECK(!mcp2515_port_is_up());
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG);
  CHECKF(mcp_fake_mode_change_ns() >= mcp_fake_abat_set_ns() + mcp_fake_abort_bound_ns() - 1,
         "configuration %llu ns after the abort, the frame ends %llu ns after it",
         (unsigned long long)(mcp_fake_mode_change_ns() - mcp_fake_abat_set_ns()),
         (unsigned long long)(mcp_fake_abort_bound_ns() - 1));
  CHECK(mcp_fake_now_ns() - t0 <= 1000000000ull);
  CHECK(outcomes(MCP_FAKE_TX_SENT) == 1);
  s1 = st();
  CHECKF(s1.tx_discarded_teardown == 0, "tx_discarded_teardown %u, the one frame was sent",
         s1.tx_discarded_teardown);
}

static void case_mode_change(void) {
  mcp2515_port_status_t s0, s1;
  uint32_t tr;
  start();
  CHECK(send(0x55, 1) == ESP_OK);
  run_us(2000, 100);
  s0 = st();
  tr = mcp_fake_idf_spi().transactions;
  CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_NORMAL) == ESP_OK);  /* no change */
  CHECK(mcp_fake_resets() == 1);
  CHECKF(mcp_fake_idf_spi().transactions == tr, "a mode change to the same mode used SPI");
  CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY) == ESP_OK);
  CHECK(mcp_fake_resets() == 2);
  CHECK(mcp_fake_mode() == MCP_MODE_LISTEN);
  CHECK(mcp2515_port_mode() == MCP2515_PORT_MODE_LISTEN_ONLY);
  CHECK(mcp2515_port_is_up());
  s1 = st();
  CHECK(s1.bring_ups == s0.bring_ups + 1);
  CHECK(s1.tx_loaded >= s0.tx_loaded && s1.tx_queued >= s0.tx_queued);
  CHECK(mcp2515_port_set_mode((mcp2515_port_mode_t)9) == ESP_ERR_INVALID_ARG);
  CHECK(mcp_fake_mode() == MCP_MODE_LISTEN);
}

static void case_mode_change_while_down(void) {
  uint32_t tr;
  start();
  CHECK(mcp2515_port_down() == ESP_OK);
  tr = mcp_fake_idf_spi().transactions;
  CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LOOPBACK) == ESP_OK);
  CHECK(mcp_fake_idf_spi().transactions == tr);
  CHECK(!mcp2515_port_is_up());
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECK(mcp_fake_mode() == MCP_MODE_LOOPBACK);
}

/* ======================================================================== */
/* M5: send                                                                 */
/* ======================================================================== */

static void case_send(void) {
  mcp2515_port_status_t s;
  twai_message_t m;
  uint32_t tr;
  uint64_t t;
  int i;
  fresh(SEG_DEFAULT);
  g_cfg.tx_ring_len = 4;
  start_cfg();
  mcp_fake_set_acknowledged(false);
  tr = mcp_fake_idf_spi().transactions;
  t = mcp_fake_now_ns();
  for (i = 0; i < 4; i++) CHECK(send(0x300 + i, (uint8_t)i) == ESP_OK);
  CHECKF(mcp_fake_idf_spi().transactions == tr, "a send used SPI");
  CHECKF(mcp_fake_now_ns() == t, "a send took time");
  CHECK(send(0x310, 9) == ESP_ERR_TIMEOUT);  /* ring full */
  CHECK(mcp2515_port_send(NULL) == ESP_ERR_INVALID_ARG);
  m = frame(0x10, false, 9, 0);
  CHECK(mcp2515_port_send(&m) == ESP_ERR_INVALID_ARG);
  m = frame(0x800, false, 1, 0);
  CHECK(mcp2515_port_send(&m) == ESP_ERR_INVALID_ARG);
  m = frame(0x20000000, true, 1, 0);
  CHECK(mcp2515_port_send(&m) == ESP_ERR_INVALID_ARG);
  s = st();
  CHECK(s.tx_queued == 4);
  CHECK(s.tx_dropped == 1);
  CHECK(s.tx_refused == 4);
  CHECK(mcp2515_port_down() == ESP_OK);
  CHECK(send(0x320, 1) == ESP_ERR_INVALID_STATE);
  s = st();
  CHECK(s.tx_refused == 5 && s.tx_dropped == 1 && s.tx_queued == 4);
}

static void case_send_stamp(void) {
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 100;
  start_cfg();
  pass();                       /* the last pass: now */
  mcp_fake_idf_advance_us(150000);
  CHECK(send(0x77, 1) == ESP_OK);  /* stamped 150 ms ago */
  pass();
  CHECKF(st().tx_aged == 1, "a send is stamped at the last pass: aged %u", st().tx_aged);
  run_us(2000, 100);
  CHECK(sent_log(NULL, NULL, 0) == 0);
  /* Sent straight after a pass: inside the bound. */
  CHECK(send(0x78, 2) == ESP_OK);
  run_us(2000, 100);
  CHECK(sent_log(NULL, NULL, 0) == 1);
}

/* ======================================================================== */
/* M6: service                                                              */
/* ======================================================================== */

static void case_service_nonblocking(void) {
  uint32_t d, td;
  uint64_t worst = 0;
  int i;
  start();
  d = mcp_fake_idf_delays();
  td = mcp_fake_idf_task_delays();
  /* Receive, send, retry, abandon and resolve, all in passes. */
  mcp_fake_set_acknowledged(false);
  for (i = 0; i < 20; i++) {
    mcp_fake_frame_t f = wire_frame(0x400 + i, false, 8, (uint8_t)i);
    uint64_t t;
    mcp_fake_deliver(&f);
    send(0x500 + i, (uint8_t)i);
    t = mcp_fake_now_ns();
    pass();
    if (mcp_fake_now_ns() - t > worst) worst = mcp_fake_now_ns() - t;
    mcp_fake_idf_advance_us(10000);
  }
  CHECKF(mcp_fake_idf_delays() == d, "esp_rom_delay_us in service: %u", mcp_fake_idf_delays() - d);
  CHECKF(mcp_fake_idf_task_delays() == td, "vTaskDelay in service");
  CHECKF(worst < 1000000u, "a pass took %llu ns", (unsigned long long)worst);
}

static void case_service_int_stuck(void) {
  uint32_t tr;
  start();
  /* INT held low by a flag the port did not enable: the receive rounds
   * still end. */
  mcp_fake_set_reg(MCP_R_CANINTE, (uint8_t)(mcp_fake_reg(MCP_R_CANINTE) | MCP_INTF_WAKIF));
  mcp_fake_set_reg(MCP_R_CANINTF, MCP_INTF_WAKIF);
  CHECK(mcp_fake_int_level() == 0);
  tr = mcp_fake_idf_spi().transactions;
  pass();
  CHECKF(mcp_fake_idf_spi().transactions - tr < 64, "one pass made %u transactions",
         mcp_fake_idf_spi().transactions - tr);
}

static void case_service_down(void) {
  uint32_t tr;
  start();
  CHECK(mcp2515_port_down() == ESP_OK);
  tr = mcp_fake_idf_spi().transactions;
  pass();
  pass();
  CHECK(mcp_fake_idf_spi().transactions == tr);
}

/* Keeping the buffers fed costs one transaction a pass: a pass with frames
 * waiting in the chip and nothing to load costs no more than an idle pass. */
static void case_service_feed_cost(void) {
  uint32_t idle, waiting, tr;
  int i;
  start();
  run_us(500, 100);
  tr = mcp_fake_idf_spi().transactions;
  pass();
  idle = mcp_fake_idf_spi().transactions - tr;
  mcp_fake_set_acknowledged(false);
  for (i = 0; i < 3; i++) send(0x600 + i, (uint8_t)i);
  pass();
  pass();
  tr = mcp_fake_idf_spi().transactions;
  pass();
  waiting = mcp_fake_idf_spi().transactions - tr;
  CHECKF(waiting == idle, "a pass with three frames waiting made %u transactions, an idle one %u",
         waiting, idle);
}

/* ======================================================================== */
/* M7: transmit order                                                       */
/* ======================================================================== */

static const mcp_fake_tiebreak_t k_ties[4] = {
    MCP_FAKE_TIE_HIGHEST, MCP_FAKE_TIE_LOWEST, MCP_FAKE_TIE_OLDEST, MCP_FAKE_TIE_NEWEST};

static void case_txp_equal(void) {
  int t, i;
  for (t = 0; t < 4; t++) {
    pid_t p = fork();
    if (p == 0) {
      g_fails = 0;
      start();
      mcp_fake_set_tiebreak(k_ties[t]);
      for (i = 0; i < 30; i++) {
        send((uint32_t)(0x700 + (i * 7) % 13), (uint8_t)i);
        if (i % 4 == 3) run_us(300, 50);
      }
      run_us(20000, 50);
      CHECK(mcp_fake_txp_unequal_choices() == 0);
      CHECK((mcp_fake_reg(MCP_R_TXB0CTRL) & 3) == (mcp_fake_reg(MCP_R_TXB0CTRL + 0x10) & 3));
      CHECK((mcp_fake_reg(MCP_R_TXB0CTRL) & 3) == (mcp_fake_reg(MCP_R_TXB0CTRL + 0x20) & 3));
      CHECK(sent_log(NULL, NULL, 0) == 30);
      fflush(stdout);
      _exit(g_fails ? 1 : 0);
    }
    {
      int status = 0;
      waitpid(p, &status, 0);
      CHECKF(WIFEXITED(status) && WEXITSTATUS(status) == 0, "tie-break %d", t);
    }
  }
}

/* The frame's first data byte in buffer k while its TXREQ is set, else -1. */
static int buf_tag(int k) { return mcp_fake_tx_req(k) ? mcp_fake_tx_frame(k).data[0] : -1; }

/* Acknowledged until `n` more frames are SENT, in 1 us steps with no service
 * pass, then nobody acknowledging. The fake judges the acknowledgement at
 * an attempt's end, so the attempt after the n-th fails. */
static void let_n_go(uint32_t n) {
  const uint32_t d = mcp_fake_delivered();
  uint32_t guard = 0;
  mcp_fake_set_acknowledged(true);
  while (mcp_fake_delivered() < d + n && guard++ < 100000) mcp_fake_idf_advance_us(1);
  mcp_fake_set_acknowledged(false);
  CHECKF(mcp_fake_delivered() == d + n, "%u frames sent, %u expected", mcp_fake_delivered() - d, n);
}

/* Frames leave in the order they were sent (M7, 2026-12-05). Under the
 * chip's own choice among equal TXP, the highest buffer first (p15 s3.2), the
 * wire carries them in send order, identifiers mixed and repeated. Under
 * every tie-break the port makes no request above a buffer that is not free
 * (errata DS80000179H item 1), since the rule does not depend on the chip's
 * choice. */
static void case_load_order_kept(void) {
  int t, i;
  for (t = 0; t < 4; t++) {
    pid_t p = fork();
    if (p == 0) {
      uint8_t tags[40];
      size_t n;
      g_fails = 0;
      start();
      mcp_fake_set_tiebreak(k_ties[t]);
      for (i = 0; i < 30; i++) {
        CHECK(send(i % 3 == 0 ? 0x0AAu : (uint32_t)(0x700 - i * 5), (uint8_t)i) == ESP_OK);
        if (i % 5 == 4) run_us(300, 50);
      }
      run_us(20000, 50);
      n = sent_log(NULL, tags, 40);
      CHECKF(n == 30, "tie-break %d: %u sent", t, (unsigned)n);
      CHECKF(mcp_fake_requests_above_pending() == 0,
             "tie-break %d: %u requests above a buffer not free (errata DS80000179H item 1)", t,
             mcp_fake_requests_above_pending());
      if (k_ties[t] == MCP_FAKE_TIE_HIGHEST)
        for (i = 0; i < (int)n && i < 30; i++) CHECKF(tags[i] == i, "frame %d left %d-th", tags[i], i);
      fflush(stdout);
      _exit(g_fails ? 1 : 0);
    }
    {
      int status = 0;
      waitpid(p, &status, 0);
      CHECKF(WIFEXITED(status) && WEXITSTATUS(status) == 0, "tie-break %d", t);
    }
  }
}

/* The port requests the highest buffer whose lower buffers are all free
 * (M7): one frame at a time, TXB2, then TXB1 and TXB0 below it; with every
 * buffer free and four frames waiting, the same three in one pass
 * (case_loads_together). */
static void case_loads_from_top(void) {
  start();
  mcp_fake_set_acknowledged(false);
  pass();
  CHECK(send(0x101, 0) == ESP_OK);
  pass();
  CHECKF(buf_tag(2) == 0 && buf_tag(1) < 0 && buf_tag(0) < 0,
         "one frame, every buffer free: TXB0..2 hold %d %d %d, not the frame in TXB2", buf_tag(0), buf_tag(1),
         buf_tag(2));
  CHECK(send(0x102, 1) == ESP_OK);
  pass();
  CHECKF(buf_tag(1) == 1 && buf_tag(0) < 0, "TXB2 waiting: the next frame in TXB1, not %d %d", buf_tag(0),
         buf_tag(1));
  CHECK(send(0x103, 2) == ESP_OK);
  pass();
  CHECKF(buf_tag(0) == 2, "TXB2 and TXB1 waiting: the next frame in TXB0, not %d", buf_tag(0));
  CHECK(mcp_fake_requests_above_pending() == 0);
}

static void case_loads_together(void) {
  start();
  mcp_fake_set_acknowledged(false);
  pass();
  CHECK(send(0x111, 0) == ESP_OK);
  CHECK(send(0x112, 1) == ESP_OK);
  CHECK(send(0x113, 2) == ESP_OK);
  CHECK(send(0x114, 3) == ESP_OK);
  pass();
  CHECKF(buf_tag(2) == 0 && buf_tag(1) == 1 && buf_tag(0) == 2,
         "four frames, every buffer free: TXB0..2 hold %d %d %d, not 2 1 0", buf_tag(0), buf_tag(1), buf_tag(2));
  CHECKF(st().tx_ring_used == 1, "ring %u", st().tx_ring_used);
  CHECKF(mcp_fake_requests_above_pending() == 0, "%u requests above a buffer not free: TXB2 not requested first",
         mcp_fake_requests_above_pending());
}

/* No buffer is requested above one that waits (M7, errata DS80000179H item
 * 1): once TXB2's frame has gone, TXB2 stays empty while TXB1 and TXB0
 * retry, and the ring waits. Then every frame leaves in send order, and the
 * next frame goes to TXB2 again. */
static void case_none_above_waiting(void) {
  uint8_t tags[8];
  size_t n, i;
  mcp2515_port_status_t s;
  start();
  mcp_fake_set_acknowledged(false);
  pass();
  for (i = 0; i < 5; i++) CHECK(send(0x120 + (uint32_t)i, (uint8_t)i) == ESP_OK);
  pass();
  CHECK(busy_buffers() == 3 && st().tx_ring_used == 2);
  let_n_go(1);
  run_us(3000, 50);
  s = st();
  CHECKF(buf_tag(2) < 0 && buf_tag(1) == 1 && buf_tag(0) == 2,
         "TXB2 sent, TXB1 and TXB0 retrying: TXB0..2 hold %d %d %d", buf_tag(0), buf_tag(1), buf_tag(2));
  CHECKF(s.tx_ring_used == 2, "ring %u: a frame loaded above a waiting buffer", s.tx_ring_used);
  CHECKF(mcp_fake_requests_above_pending() == 0, "%u requests above a waiting buffer",
         mcp_fake_requests_above_pending());
  mcp_fake_set_acknowledged(true);
  run_us(5000, 50);
  n = sent_log(NULL, tags, 8);
  CHECKF(n == 5, "%u sent", (unsigned)n);
  for (i = 0; i < n && i < 8; i++) CHECKF(tags[i] == i, "frame %d left %u-th", tags[i], (unsigned)i);
  mcp_fake_set_acknowledged(false);
  CHECK(send(0x130, 5) == ESP_OK);
  pass();
  CHECKF(buf_tag(2) == 5, "every buffer free again: the next frame not in TXB2 (TXB0..2 hold %d %d %d)",
         buf_tag(0), buf_tag(1), buf_tag(2));
  CHECK(mcp_fake_requests_above_pending() == 0);
}

/* A buffer whose frame is being abandoned (M8) is not free until its outcome
 * is read (M7). TXB0's frame is abandoned while it is on the wire, with the
 * abort's worst case, and TXB1 and TXB2 are free: the next frame is not
 * requested until that attempt has ended, and then in TXB2. */
static void case_abandoned_not_free(void) {
  size_t i;
  uint64_t t0, c_end = 0, d_start = 0;
  int d_buf = -1;
  mcp2515_port_status_t s;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 20;
  start_cfg();
  mcp_fake_set_abort_worst_case(true);
  mcp_fake_set_acknowledged(false);
  pass();
  t0 = mcp_fake_now_us();
  CHECK(send(0x140, 0) == ESP_OK);
  CHECK(send(0x141, 1) == ESP_OK);
  CHECK(send(0x142, 2) == ESP_OK);
  pass();
  CHECK(buf_tag(2) == 0 && buf_tag(1) == 1 && buf_tag(0) == 2);
  let_n_go(2);
  run_us(10000, 1000);
  CHECK(send(0x143, 3) == ESP_OK);  /* its bound ends about 10 ms after TXB0's */
  while (mcp_fake_now_us() < t0 + 19000) run_us(1000, 1000);
  CHECKF(buf_tag(0) == 2 && buf_tag(1) < 0 && buf_tag(2) < 0 && st().tx_ring_used == 1,
         "before the bound: TXB0..2 hold %d %d %d, ring %u", buf_tag(0), buf_tag(1), buf_tag(2),
         st().tx_ring_used);
  if (g_fails) return;  /* the rest rests on that state */
  /* 21.5 ms after the stamp's pass: past the 20 ms bound however the
   * millisecond clock rounds; then to the next attempt on the wire. */
  mcp_fake_idf_advance_us(t0 + 21500 - mcp_fake_now_us());
  for (i = 0; mcp_fake_sending_buf() != 0 && i < 1000; i++) mcp_fake_idf_advance_us(2);
  pass();  /* past the bound: TXREQ cleared, the frame on the wire */
  CHECKF(!mcp_fake_tx_req(0) && mcp_fake_sending_buf() == 0, "TXB0 not abandoned on the wire");
  mcp_fake_set_acknowledged(true);
  run_us(3000, 20);
  CHECKF(mcp_fake_requests_above_pending() == 0,
         "%u requests above TXB0 while its abandoned frame was on the wire", mcp_fake_requests_above_pending());
  for (i = 0; i < mcp_fake_wire_count(); i++) {
    const mcp_fake_wire_t *w = mcp_fake_wire(i);
    if (w->frame.data[0] == 2 && w->end_ns > c_end) c_end = w->end_ns;
    if (w->frame.data[0] == 3 && d_buf < 0) {
      d_buf = w->buffer;
      d_start = w->start_ns;
    }
  }
  CHECKF(d_buf == 2, "the next frame went in TXB%d, not TXB2", d_buf);
  CHECKF(d_start >= c_end, "the next frame started at %llu ns, before TXB0's abandoned attempt ended at %llu",
         (unsigned long long)d_start, (unsigned long long)c_end);
  s = st();
  CHECKF(s.tx_late + s.tx_failed == 1, "late %u, failed %u: TXB0's outcome not settled once", s.tx_late,
         s.tx_failed);
}

/* A 2 s soak at the highest-buffer choice: frames sent at random, passes at
 * random times, the acknowledgement coming and going, another node's frames,
 * and a 30 ms age bound. Every frame sent leaves at most once and in send
 * order; none is requested above a buffer not free; each frame is sent,
 * aged, failed or refused. */
static void case_tx_order_soak(void) {
  uint32_t lcg = 12345u, seq = 0, last = 0, sent = 0;
  uint64_t end, next_ack;
  size_t i;
  bool first = true, in_order = true;
  mcp2515_port_status_t s;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 30;
  start_cfg();
  mcp_fake_set_foreign_traffic(400, 2, 8);
  end = mcp_fake_now_us() + 2000000u;
  next_ack = mcp_fake_now_us() + 20000u;
  while (mcp_fake_now_us() < end) {
    uint32_t k;
    lcg = lcg * 1103515245u + 12345u;
    for (k = (lcg >> 16) % 4; k > 0; k--) {
      twai_message_t m = frame(0x300 + (seq % 7) * 3, (seq % 5) == 0, 8, 0);
      m.data[0] = (uint8_t)seq;
      m.data[1] = (uint8_t)(seq >> 8);
      (void)mcp2515_port_send(&m);
      seq++;
    }
    lcg = lcg * 1103515245u + 12345u;
    mcp_fake_idf_advance_us(100 + (lcg >> 16) % 900);
    pass();
    if (mcp_fake_now_us() >= next_ack) {
      lcg = lcg * 1103515245u + 12345u;
      mcp_fake_set_acknowledged(((lcg >> 16) % 10) < 8);
      next_ack = mcp_fake_now_us() + 5000 + (lcg >> 16) % 40000;
    }
  }
  mcp_fake_set_foreign_traffic(0, 0, 0);
  mcp_fake_set_acknowledged(true);
  run_us(100000, 200);
  for (i = 0; i < mcp_fake_wire_count(); i++) {
    const mcp_fake_wire_t *w = mcp_fake_wire(i);
    uint32_t v;
    if (w->outcome != MCP_FAKE_TX_SENT) continue;
    v = (uint32_t)w->frame.data[0] | ((uint32_t)w->frame.data[1] << 8);
    if (!first && v <= last && in_order) {
      in_order = false;
      CHECKF(0, "frame %u sent after frame %u", v, last);
    }
    first = false;
    last = v;
    sent++;
  }
  s = st();
  CHECKF(sent > 1000, "only %u frames sent in the soak", sent);
  CHECKF(mcp_fake_requests_above_pending() == 0, "%u requests above a buffer not free",
         mcp_fake_requests_above_pending());
  CHECKF(s.tx_ring_used == 0 && s.tx_buffers_busy == 0, "ring %u, buffers %u after the drain", s.tx_ring_used,
         s.tx_buffers_busy);
  CHECKF(sent + s.tx_aged + s.tx_failed + s.tx_dropped + s.tx_refused == seq,
         "%u sent + %u aged + %u failed + %u dropped + %u refused != %u frames", sent, s.tx_aged, s.tx_failed,
         s.tx_dropped, s.tx_refused, seq);
}

/* ======================================================================== */
/* M8: the transmit age bound                                               */
/* ======================================================================== */

static void case_aged_and_failed(void) {
  mcp2515_port_status_t s;
  int i;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 50;
  start_cfg();
  mcp_fake_set_acknowledged(false);
  pass();
  for (i = 0; i < 5; i++) CHECK(send(0x200 + (uint32_t)i, (uint8_t)i) == ESP_OK);
  run_us(60000, 1000);
  run_us(3000, 100);
  s = st();
  CHECKF(s.tx_aged == 2, "aged %u", s.tx_aged);
  CHECKF(s.tx_failed == 3, "failed %u", s.tx_failed);
  CHECK(s.tx_late == 0 && s.tx_unexplained == 0);
  CHECK(s.tx_aged + s.tx_failed + s.tx_refused + s.tx_dropped == 5);
  CHECK(busy_buffers() == 0);
  mcp_fake_set_acknowledged(true);
  run_us(5000, 100);
  CHECK(sent_log(NULL, NULL, 0) == 0);
}

/* The head is aged on every pass, whether or not a buffer is free (M8, the
 * charge-interposer reviewer's reading, 2026-12-02): four frames with one
 * stamp; on the first pass past the bound the three buffers are abandoned and
 * still in their resolve wait, and the head is aged in that same pass. */
static void case_aged_no_buffer_free(void) {
  mcp2515_port_status_t s;
  int i, guard = 0;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 50;
  start_cfg();
  mcp_fake_set_acknowledged(false);
  pass();
  for (i = 0; i < 4; i++) CHECK(send(0x220 + (uint32_t)i, (uint8_t)i) == ESP_OK);
  pass();
  CHECK(busy_buffers() == 3 && st().tx_ring_used == 1);
  while (busy_buffers() == 3 && guard++ < 200) {
    mcp_fake_idf_advance_us(1000);
    pass();
  }
  s = st();
  CHECKF(busy_buffers() == 0, "the pass past the bound left %d buffers requested", busy_buffers());
  CHECKF(s.tx_buffers_busy == 3 && s.tx_failed == 0, "buffers busy %u, failed %u: not in their resolve wait",
         s.tx_buffers_busy, s.tx_failed);
  CHECKF(s.tx_aged == 1 && s.tx_ring_used == 0, "aged %u, ring %u, in the pass no buffer was free", s.tx_aged,
         s.tx_ring_used);
}

/* The bound counts from the stamp, not from the load. Four frames with one
 * stamp; the three in the buffers go at 40 ms, so the fourth is loaded then,
 * once every buffer is free (M7), and abandoned at its stamp's bound. */
static void case_bound_from_stamp(void) {
  uint64_t t0;
  int k;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 50;
  start_cfg();
  mcp_fake_set_acknowledged(false);
  pass();
  t0 = mcp_fake_now_us();
  for (k = 0; k < 4; k++) CHECK(send(0x210 + (uint32_t)k, (uint8_t)k) == ESP_OK);
  run_us(40000, 1000);
  let_n_go(3);
  pass();
  CHECKF(busy_buffers() == 1 && buf_tag(2) == 3, "the fourth frame was not loaded at 40 ms (TXB0..2 hold %d %d %d)",
         buf_tag(0), buf_tag(1), buf_tag(2));
  while (mcp_fake_now_us() < t0 + 56000) run_us(500, 500);
  CHECKF(busy_buffers() == 0, "frames still requested 6 ms past their bound: %d", busy_buffers());
  CHECKF(st().tx_failed == 1, "failed %u (the fourth frame's bound counts from its send)", st().tx_failed);
}

static void case_late(void) {
  mcp2515_port_status_t s;
  uint64_t t0;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 20;
  start_cfg();
  mcp_fake_set_abort_worst_case(true);
  mcp_fake_set_acknowledged(false);
  pass();
  t0 = mcp_fake_now_us();
  CHECK(send(0x0D4, 1) == ESP_OK);
  while (mcp_fake_now_us() < t0 + 19000) run_us(1000, 1000);
  /* 21.5 ms after the stamp's pass: past the 20 ms bound however the
   * millisecond clock rounds. */
  mcp_fake_idf_advance_us(t0 + 21500 - mcp_fake_now_us());
  while (mcp_fake_sending_buf() < 0) mcp_fake_idf_advance_us(2);
  /* The attempt on the wire now will be acknowledged. */
  mcp_fake_set_acknowledged(true);
  pass();  /* past the bound: TXREQ cleared, the frame on the wire */
  run_us(2000, 20);
  s = st();
  CHECKF(s.tx_late == 1, "late %u", s.tx_late);
  CHECKF(s.tx_failed == 0, "failed %u: TXnIF read before the frame could end", s.tx_failed);
  CHECK(outcomes(MCP_FAKE_TX_SENT) == 1);
}

static void case_failed(void) {
  mcp2515_port_status_t s;
  uint64_t t;
  fresh(SEG_DEFAULT);
  g_cfg.tx_max_age_ms = 20;
  start_cfg();
  mcp_fake_set_acknowledged(false);
  pass();
  CHECK(send(0x0E5, 1) == ESP_OK);
  run_us(23000, 100);
  t = mcp_fake_now_ns();
  s = st();
  CHECK(s.tx_failed == 1 && s.tx_late == 0 && s.tx_unexplained == 0);
  CHECK(busy_buffers() == 0);
  mcp_fake_idf_advance_us(5000);
  CHECK(mcp_fake_attempts_since(t) == 0);
}

static void case_unexplained(void) {
  mcp2515_port_status_t s;
  start();
  mcp_fake_inject_unexplained(0);
  mcp_fake_inject_unexplained(1);
  mcp_fake_inject_unexplained(2);
  CHECK(send(0x0F6, 1) == ESP_OK);
  run_us(3000, 100);
  s = st();
  CHECKF(s.tx_unexplained == 1, "unexplained %u", s.tx_unexplained);
  CHECKF(s.tx_failed == 1, "failed %u (an unexplained buffer is failed too)", s.tx_failed);
  CHECK(s.tx_late == 0);
}

static void case_retries_inside_bound(void) {
  mcp2515_port_status_t s;
  start();
  CHECK((mcp_fake_reg(MCP_R_CANCTRL) & 0x08) == 0);  /* not one-shot */
  mcp_fake_set_acknowledged(false);
  CHECK(send(0x111, 1) == ESP_OK);
  run_us(10000, 200);
  CHECK(outcomes(MCP_FAKE_TX_NO_ACK) > 3);
  mcp_fake_set_bus_errors(true);
  mcp_fake_set_acknowledged(true);
  run_us(1000, 200);
  CHECK(outcomes(MCP_FAKE_TX_BUS_ERROR) > 0);
  mcp_fake_set_bus_errors(false);
  run_us(2000, 200);
  CHECK(outcomes(MCP_FAKE_TX_SENT) == 1);
  s = st();
  CHECK(s.tx_failed == 0 && s.tx_late == 0 && s.tx_aged == 0);
}

/* ======================================================================== */
/* M9: counters and status                                                  */
/* ======================================================================== */

static void case_status_before_setup(void) {
  mcp2515_port_status_t s, zero;
  fresh(SEG_DEFAULT);
  memset(&s, 0xA5, sizeof s);
  memset(&zero, 0, sizeof zero);
  CHECK(mcp2515_port_status(&s) == ESP_OK);
  CHECK(memcmp(&s, &zero, sizeof s) == 0);
  CHECK(mcp2515_port_status(NULL) == ESP_ERR_INVALID_ARG);
}

static void case_rx_ring_full(void) {
  twai_message_t got[8];
  mcp2515_port_status_t s;
  int i;
  fresh(SEG_DEFAULT);
  g_cfg.rx_ring_len = 4;
  start_cfg();
  for (i = 0; i < 10; i++) {
    mcp_fake_frame_t f = wire_frame(0x150, false, 1, (uint8_t)i);
    mcp_fake_deliver(&f);
    pass();
  }
  s = st();
  CHECKF(s.rx_ring_full == 6, "rx_ring_full %u", s.rx_ring_full);
  CHECK(s.rx_high_water == 4 && s.rx_ring_used == 4);
  CHECK(s.rx_overruns == 0);
  CHECK(take_all(got, 8) == 4);
  for (i = 0; i < 4; i++) CHECK(got[i].data[0] == i);
  s = st();
  CHECK(s.rx_taken == 4);
}

static void case_rx_overrun_bound(void) {
  mcp2515_port_status_t s0, s1;
  int i;
  start();
  for (i = 0; i < 5; i++) {
    mcp_fake_frame_t f = wire_frame(0x160, false, 1, (uint8_t)i);
    mcp_fake_deliver(&f);
  }
  CHECK(mcp_fake_rx_overflow_events() == 3);
  s0 = st();
  pass();
  s1 = st();
  CHECKF(s1.rx_overruns - s0.rx_overruns >= 1 && s1.rx_overruns - s0.rx_overruns <= 2,
         "one pass counted %u overruns", s1.rx_overruns - s0.rx_overruns);
  pass();
  pass();
  CHECK(st().rx_overruns == s1.rx_overruns);
  CHECK(st().bus_errors == s0.bus_errors);  /* the overrun flags apart */
  s0 = st();
  mcp_fake_inject_rx_overrun_flag(false);
  pass();
  CHECK(st().rx_overruns == s0.rx_overruns + 1);
  CHECK(st().bus_errors == s0.bus_errors);
}

static void case_bus_errors_and_counters(void) {
  mcp2515_port_status_t s;
  start();
  mcp_fake_inject_receive_errors(96);
  pass();
  s = st();
  CHECKF(s.bus_errors >= 1, "bus_errors %u after EWARN and RXWAR set", s.bus_errors);
  CHECKF(s.eflg & MCP_EFLG_RXWAR, "eflg 0x%02x, the chip's 0x%02x", s.eflg, mcp_fake_reg(MCP_R_EFLG));
  CHECKF(s.rec == 96, "rec %u", s.rec);
  mcp_fake_set_acknowledged(false);
  CHECK(send(0x170, 1) == ESP_OK);
  run_us(2000, 100);
  s = st();
  CHECKF(s.tec == mcp_fake_reg(MCP_R_TEC) && s.tec > 0, "tec %u, chip %u", s.tec, mcp_fake_reg(MCP_R_TEC));
}

static void case_counters_monotonic(void) {
  mcp2515_port_status_t a, b;
  uint32_t *pa, *pb;
  size_t i, n;
  int k;
  start();
  mcp_fake_set_acknowledged(false);
  for (k = 0; k < 6; k++) send(0x180 + (uint32_t)k, (uint8_t)k);
  for (k = 0; k < 3; k++) {
    mcp_fake_frame_t f = wire_frame(0x190, false, 1, (uint8_t)k);
    mcp_fake_deliver(&f);
    pass();
  }
  run_us(2000, 100);
  a = st();
  CHECK(mcp2515_port_down() == ESP_OK);
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY) == ESP_OK);
  b = st();
  /* The counts run from rx_read to bring_ups, all uint32_t. */
  pa = &a.rx_read;
  pb = &b.rx_read;
  n = (size_t)(&a.bring_ups - &a.rx_read) + 1;
  for (i = 0; i < n; i++) CHECKF(pb[i] >= pa[i], "count %u went from %u to %u", (unsigned)i, pa[i], pb[i]);
  CHECK(b.tx_high_water >= 3);
  CHECK(b.rx_flushed == 0);
}

static void case_flush(void) {
  int k;
  start();
  for (k = 0; k < 2; k++) {
    mcp_fake_frame_t f = wire_frame(0x1A0, false, 1, (uint8_t)k);
    mcp_fake_deliver(&f);
  }
  pass();
  mcp2515_port_flush_rx();
  CHECK(st().rx_flushed == 2 && st().rx_ring_used == 0);
}

/* ======================================================================== */
/* M10: bus-off                                                             */
/* ======================================================================== */

static void case_bus_off_once(void) {
  int guard = 0;
  start();
  mcp_fake_set_bus_errors(true);
  CHECK(send(0x1B0, 1) == ESP_OK);
  while (!mcp_fake_bus_off() && guard++ < 1000) run_us(100, 100);
  CHECK(mcp_fake_bus_off());
  pass();
  CHECK(st().bus_off);
  run_us(500, 50);
  CHECKF(st().bus_off_entries == 1, "entries %u in one episode", st().bus_off_entries);
  mcp_fake_set_bus_errors(false);
  run_us(5000, 100);
  CHECK(!mcp_fake_bus_off());
  CHECK(!st().bus_off);
  CHECK(st().bus_off_entries == 1);
  mcp_fake_set_bus_errors(true);
  CHECK(send(0x1B1, 2) == ESP_OK);
  guard = 0;
  while (!mcp_fake_bus_off() && guard++ < 1000) run_us(100, 100);
  pass();
  CHECK(st().bus_off_entries == 2);
}

/* ======================================================================== */
/* M11: receive order                                                       */
/* ======================================================================== */

static void deliver_tag(uint8_t tag) {
  mcp_fake_frame_t f = wire_frame(0x1C0, false, 1, tag);
  mcp_fake_deliver(&f);
}

static void case_order_two_buffers(void) {
  twai_message_t got[4];
  start();
  deliver_tag(1);
  deliver_tag(2);
  pass();
  CHECK(take_all(got, 4) == 2 && got[0].data[0] == 1 && got[1].data[0] == 2);
}

static void case_order_during_read(void) {
  twai_message_t got[4];
  mcp_fake_frame_t f = wire_frame(0x1C0, false, 1, 2);
  size_t n;
  start();
  deliver_tag(1);
  mcp_fake_deliver_during_read(0, &f);
  pass();
  pass();
  CHECK(mcp_fake_fired_during_read());
  n = take_all(got, 4);
  CHECK(n == 2 && got[0].data[0] == 1 && got[1].data[0] == 2);
  CHECK(mcp_fake_rx_taken_seq(0) < mcp_fake_rx_taken_seq(1));
}

static void case_order_after_rxb0_read(void) {
  twai_message_t got[4];
  mcp_fake_frame_t f = wire_frame(0x1C0, false, 1, 3);
  size_t n;
  start();
  deliver_tag(1);
  deliver_tag(2);   /* rolls into RXB1 */
  mcp_fake_deliver_after_rxb0_read(500, &f);
  pass();
  pass();
  CHECK(mcp_fake_fired_after_rxb0_read());
  n = take_all(got, 4);
  CHECKF(n == 3 && got[0].data[0] == 1 && got[1].data[0] == 2 && got[2].data[0] == 3,
         "order %d %d %d", got[0].data[0], got[1].data[0], got[2].data[0]);
}

static void case_order_when_freed(void) {
  twai_message_t got[4];
  mcp_fake_frame_t f = wire_frame(0x1C0, false, 1, 3);
  size_t n;
  start();
  deliver_tag(1);
  deliver_tag(2);
  mcp_fake_deliver_when_freed(0, &f);
  pass();
  pass();
  CHECK(mcp_fake_fired_when_freed(0));
  n = take_all(got, 4);
  CHECKF(n == 3 && got[0].data[0] == 1 && got[1].data[0] == 2 && got[2].data[0] == 3,
         "order %d %d %d", got[0].data[0], got[1].data[0], got[2].data[0]);
}

/* Frames at random times, passes at random times: delivered in arrival
 * order; what the chip lost is counted. */
static uint32_t g_expect, g_gaps;
static void soak_take(void) {
  twai_message_t m;
  while (mcp2515_port_receive(&m) == ESP_OK) {
    uint32_t s = ((uint32_t)m.data[0] << 8) | m.data[1];
    if (s < g_expect) CHECKF(0, "frame %u delivered after %u", s, g_expect - 1);
    if (s > g_expect) g_gaps += s - g_expect;
    g_expect = s + 1;
  }
}

static void case_order_soak(void) {
  uint32_t rng = 12345;
  uint64_t next_frame, next_pass;
  uint16_t seq = 0;
  const uint64_t end = 4000000;  /* 4 s */
  fresh(SEG_DEFAULT);
  start_cfg();
  next_frame = mcp_fake_now_us() + 100;
  next_pass = mcp_fake_now_us() + 50;
  while (mcp_fake_now_us() < end) {
    rng = rng * 1103515245u + 12345u;
    if (next_frame <= next_pass) {
      mcp_fake_frame_t f;
      mcp_fake_idf_advance_us(next_frame - mcp_fake_now_us());
      f = wire_frame(0x1D0, false, 2, 0);
      f.data[0] = (uint8_t)(seq >> 8);
      f.data[1] = (uint8_t)seq;
      seq++;
      mcp_fake_deliver(&f);
      next_frame += 120 + (rng >> 16) % 300;
    } else {
      mcp_fake_idf_advance_us(next_pass - mcp_fake_now_us());
      pass();
      soak_take();
      next_pass += 30 + (rng >> 20) % 700;
    }
  }
  run_us(2000, 100);
  soak_take();
  CHECKF(g_expect <= seq, "more frames than sent");
  g_gaps += seq - g_expect;
  CHECKF(g_gaps == mcp_fake_rx_lost(), "gaps %u, the chip lost %u", g_gaps, mcp_fake_rx_lost());
  CHECKF(mcp_fake_rx_lost() > 0, "the soak lost nothing: no overrun was tested");
  if (mcp_fake_rx_lost()) CHECK(st().rx_overruns >= 1);
  CHECK(st().rx_ring_full == 0);
  CHECKF(mcp_fake_rx_lost() < seq / 10u, "the chip lost %u of %u", mcp_fake_rx_lost(), seq);
}

static void case_drop_rtr(void) {
  twai_message_t got[4];
  mcp_fake_frame_t f;
  int pass_no;
  for (pass_no = 0; pass_no < 2; pass_no++) {
    pid_t p = fork();
    if (p == 0) {
      size_t n;
      g_fails = 0;
      fresh(SEG_DEFAULT);
      g_cfg.drop_rtr = pass_no == 0;
      start_cfg();
      f = wire_frame(0x1E0, false, 0, 0);
      f.rtr = true;
      f.len = 4;
      mcp_fake_deliver(&f);
      f = wire_frame(0x1E1, false, 1, 7);
      mcp_fake_deliver(&f);
      pass();
      n = take_all(got, 4);
      if (pass_no == 0) {
        CHECK(n == 1 && got[0].identifier == 0x1E1);
      } else {
        CHECK(n == 2 && got[0].identifier == 0x1E0 && got[0].rtr && got[1].identifier == 0x1E1);
      }
      fflush(stdout);
      _exit(g_fails ? 1 : 0);
    }
    {
      int status = 0;
      waitpid(p, &status, 0);
      CHECKF(WIFEXITED(status) && WEXITSTATUS(status) == 0, "drop_rtr %d", pass_no == 0);
    }
  }
}

/* ======================================================================== */
/* M12: the restart stop                                                    */
/* ======================================================================== */

static void report_fill(can_port_restart_report_t *r) { memset(r, 0xA5, sizeof *r); }

#if MCP_FAKE_TARGET == 2
/* A two-core chip the stop does not know: refused, nothing touched. */
static void case_stop_unknown_chip(void) {
  can_port_restart_report_t r;
  uint32_t b;
  start();
  b = mcp_fake_spi_bytes();
  report_fill(&r);
  CHECK(mcp2515_port_restart_stop(1, &r) == ESP_ERR_NOT_SUPPORTED);
  CHECK(mcp_fake_idf_stalls() == 0 && mcp_fake_idf_restalls() == 0);
  CHECK(mcp_fake_spi_bytes() == b && mcp_fake_abat_sets() == 0);
  CHECK(mcp_fake_idf_reg_writes() == 0);
}
#else

/* The TWAI kind's fields all 0 (can_port.h: each stop leaves the other
 * kind's fields at 0). */
static void check_twai_fields_zero(const can_port_restart_report_t *r) {
  CHECK(!r->clock_on && !r->held_in_reset && !r->was_in_reset);
  CHECK(r->status_at_entry == 0 && r->tec == 0 && r->rec == 0 && r->status_at_reset == 0);
  CHECK(r->wait_us == 0 && !r->timed_out && r->aborts == 0 && !r->entered_reset);
}

static void stop_ok(can_port_restart_report_t *r) {
  esp_err_t e;
  report_fill(r);
  e = mcp2515_port_restart_stop(1, r);
  CHECKF(e == ESP_OK, "restart stop returned %d", (int)e);
}

static void check_stalled_first(void) {
#if MCP_FAKE_TARGET == 0
  CHECK(mcp_fake_idf_stall_seen());
  CHECK(mcp_fake_idf_stalls() == 1);
  CHECK(mcp_fake_idf_stalled(1));
  CHECKF(mcp_fake_idf_writes_at_first_stall() == 0, "%u pad edges or writes before the stall",
         mcp_fake_idf_writes_at_first_stall());
#else
  CHECK(mcp_fake_idf_stalls() == 0 && mcp_fake_idf_restalls() == 0);
#endif
  CHECK(mcp_fake_idf_stall_misused() == 0);
}

static void case_stop_not_set_up(void) {
  can_port_restart_report_t r;
  fresh(SEG_DEFAULT);
  stop_ok(&r);
  CHECK(!r.set_up && !r.abort_set && r.txreq == 0);
  check_twai_fields_zero(&r);
  CHECK(mcp_fake_spi_bytes() == 0 && mcp_fake_abat_sets() == 0);
  CHECK(mcp_fake_idf_reg_writes() == 0);
  check_stalled_first();
}

static void case_stop_set_up_not_up(void) {
  can_port_restart_report_t r;
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  stop_ok(&r);
  CHECK(r.set_up);
  CHECK(mcp_fake_abat_sets() == 1 && r.abort_set);
}

static void case_stop_other_port(void) {
  can_port_restart_report_t r;
  uint32_t b;
  start();
  b = mcp_fake_spi_bytes();
  report_fill(&r);
  CHECK(mcp2515_port_restart_stop(0, &r) == ESP_OK);
  CHECK(!r.set_up && !r.abort_set && r.txreq == 0);
  CHECK(mcp_fake_spi_bytes() == b && mcp_fake_abat_sets() == 0);
  report_fill(&r);
  CHECK(mcp2515_port_restart_stop(1, NULL) == ESP_ERR_INVALID_ARG);
}

static void case_stop_idle(void) {
  can_port_restart_report_t r;
  uint32_t allocs, logs, td;
  uint64_t t0, dt;
  start();
  run_us(1000, 100);
  allocs = mcp_fake_idf_allocs();
  logs = mcp_fake_idf_logs();
  td = mcp_fake_idf_task_delays();
  t0 = mcp_fake_now_us();
  stop_ok(&r);
  dt = mcp_fake_now_us() - t0;
  CHECK(r.set_up && r.abort_set && r.txreq == 0);
  check_twai_fields_zero(&r);
  CHECK(mcp_fake_abat_sets() == 1);
  CHECK(mcp_fake_reg(MCP_R_CANCTRL) & MCP_CANCTRL_ABAT);
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL);
  CHECK(mcp_fake_acknowledging());
  CHECKF(dt <= 1000, "the stop took %llu us", (unsigned long long)dt);
  CHECKF(r.elapsed_us <= dt + 1 && r.elapsed_us + 2 >= dt, "elapsed_us %u, the stop took %llu us",
         r.elapsed_us, (unsigned long long)dt);
  CHECK(mcp_fake_idf_allocs() == allocs && mcp_fake_idf_logs() == logs && mcp_fake_idf_task_delays() == td);
  CHECK(mcp_fake_resets() == 1);  /* no software reset in the stop */
  check_stalled_first();
  CHECK(mcp_fake_idf_floating() == 0 && mcp_fake_idf_in_reads_no_ie() == 0);
  CHECK(mcp_fake_idf_signal_misuse() == 0 && mcp_fake_idf_reg_unknown() == 0);
  CHECK(mcp_fake_cut_instructions() == 0);
}

static void case_stop_pending(void) {
  can_port_restart_report_t r;
  uint64_t t;
  int i;
  start();
  mcp_fake_set_acknowledged(false);
  for (i = 0; i < 3; i++) send(0x2A0 + (uint32_t)i, (uint8_t)i);
  pass();
  CHECK(busy_buffers() == 3);
  stop_ok(&r);
  CHECKF(r.txreq == 0x7, "txreq 0x%x before the abort, three buffers requested", r.txreq);
  CHECK(r.abort_set);
  t = mcp_fake_now_ns() + mcp_fake_abort_bound_ns();
  mcp_fake_idf_advance_us(3000);
  CHECK(busy_buffers() == 0);
  CHECK(mcp_fake_attempts_since(t) == 0);
  mcp_fake_set_acknowledged(true);
  mcp_fake_idf_advance_us(3000);
  CHECK(sent_log(NULL, NULL, 0) == 0);
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL && mcp_fake_acknowledging());
}

static void case_stop_one_pending(void) {
  can_port_restart_report_t r;
  int k, buf = -1;
  start();
  mcp_fake_set_acknowledged(false);
  send(0x2B0, 1);
  pass();
  for (k = 0; k < 3; k++)
    if (mcp_fake_tx_req(k)) buf = k;
  CHECK(buf >= 0);
  stop_ok(&r);
  CHECKF(r.txreq == (1u << buf), "txreq 0x%x, buffer %d requested", r.txreq, buf);
}

/* The other core is inside an SPI transaction: the stop ends it, so the
 * chip discards the partial instruction, and its own instructions work. */
static void case_stop_cuts_transaction(void) {
  can_port_restart_report_t r;
  const uint8_t wr[4] = {MCP_OP_WRITE, MCP_R_TXB0CTRL + 0x10 + 6, 0x5A, 0x5A};
  uint8_t before;
  start();
  before = mcp_fake_reg(MCP_R_TXB0CTRL + 0x10 + 6);
  mcp_fake_idf_other_core_in_transaction(wr, sizeof wr, 19);
  CHECK(mcp_fake_idf_other_transaction_running());
  stop_ok(&r);
  CHECK(r.set_up && r.abort_set);
  CHECK(mcp_fake_abat_sets() == 1);
  CHECK(mcp_fake_cut_instructions() >= 1);
  mcp_fake_idf_advance_us(100);
  CHECK(mcp_fake_reg(MCP_R_TXB0CTRL + 0x10 + 6) == before);
}

static void case_stop_other_core_active(void) {
  can_port_restart_report_t r;
  const uint8_t rs[2] = {MCP_OP_READ_STATUS, 0};
  uint32_t n;
  start();
  mcp_fake_idf_set_other_core_activity(37, rs, sizeof rs);
  mcp_fake_idf_advance_us(500);
  stop_ok(&r);
  CHECK(r.abort_set);
  n = mcp_fake_idf_other_core_transactions();
  mcp_fake_idf_advance_us(1000);
#if MCP_FAKE_TARGET == 0
  CHECKF(mcp_fake_idf_other_core_transactions() == n, "the other core kept talking to the chip");
#else
  (void)n;
#endif
}

static void case_stop_already_stalled(void) {
  can_port_restart_report_t r;
  start();
#if MCP_FAKE_TARGET == 0
  mcp_fake_idf_set_stalled(1, true);
#endif
  stop_ok(&r);
  CHECK(r.abort_set);
  CHECK(mcp_fake_idf_stalls() == 0 && mcp_fake_idf_restalls() == 0);
}

static void case_stop_from_core1(void) {
  can_port_restart_report_t r;
  start();
#if MCP_FAKE_TARGET == 0
  mcp_fake_idf_set_core(1);
#endif
  stop_ok(&r);
  CHECK(r.abort_set);
#if MCP_FAKE_TARGET == 0
  CHECK(mcp_fake_idf_stalled(0) && mcp_fake_idf_stall_misused() == 0);
#endif
}

/* The SPI clock does not set the stop's time: it bit-bangs. 1 ms in all. */
static void case_stop_slow_spi(void) {
  can_port_restart_report_t r;
  uint64_t t0;
  fresh(SEG_DEFAULT);
  g_cfg.spi_hz = 1000000;
  start_cfg();
  t0 = mcp_fake_now_us();
  stop_ok(&r);
  CHECK(r.abort_set);
  CHECK(mcp_fake_now_us() - t0 <= 1000);
}

/* can_port C7: the stop of an SPI port is mcp2515_port's. */
static void case_c7_dispatch(void) {
  can_port_restart_report_t r;
  start();
  report_fill(&r);
  CHECK(can_port_restart_stop(1, &r) == ESP_OK);
  CHECK(r.set_up && r.abort_set);
  check_twai_fields_zero(&r);
  CHECK(mcp_fake_abat_sets() == 1);
  report_fill(&r);
  CHECK(can_port_restart_stop(0, &r) == ESP_ERR_NOT_SUPPORTED);  /* TWAI, not in this build */
  CHECK(can_port_restart_stop(2, &r) == ESP_ERR_INVALID_ARG);
  CHECK(can_port_restart_stop(1, NULL) == ESP_ERR_INVALID_ARG);
}
#endif

/* ======================================================================== */
/* M13: rules                                                               */
/* ======================================================================== */

static void case_no_alloc_after_setup(void) {
  uint32_t a;
  int i;
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  a = mcp_fake_idf_allocs();
  CHECK(mcp2515_port_up() == ESP_OK);
  for (i = 0; i < 10; i++) {
    mcp_fake_frame_t f = wire_frame(0x2D0, false, 1, (uint8_t)i);
    mcp_fake_deliver(&f);
    send(0x2E0 + (uint32_t)i, (uint8_t)i);
    run_us(300, 100);
  }
  CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY) == ESP_OK);
  CHECK(mcp2515_port_down() == ESP_OK);
  CHECK(mcp2515_port_up() == ESP_OK);
  CHECKF(mcp_fake_idf_allocs() == a, "%u allocations after setup", mcp_fake_idf_allocs() - a);
}

static void case_waits_bounded(void) {
  uint64_t t0;
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  mcp_fake_set_refuse_modes(0xFF);
  t0 = mcp_fake_now_us();
  CHECK(mcp2515_port_up() != ESP_OK);
  CHECK(mcp_fake_now_us() - t0 <= 1000000);
  mcp_fake_set_refuse_modes(0);
  CHECK(mcp2515_port_up() == ESP_OK);
  mcp_fake_set_refuse_modes(1u << (MCP_MODE_CONFIG >> 5));
  t0 = mcp_fake_now_us();
  CHECK(mcp2515_port_down() == ESP_ERR_TIMEOUT);
  CHECK(mcp_fake_now_us() - t0 <= 1000000);
  CHECK(!mcp2515_port_is_up());
}

/* ======================================================================== */
/* The port as a can_port backend                                           */
/* ======================================================================== */

static void case_can_port_backend(void) {
  can_port_status_t cs;
  twai_message_t m = frame(0x2F0, false, 2, 5), got;
  mcp_fake_frame_t f = wire_frame(0x2F1, false, 1, 6);
  fresh(SEG_DEFAULT);
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  CHECK(can_port_register(1, &mcp2515_port_ops, NULL) == ESP_OK);
  CHECK(can_port_up(1) == ESP_OK);
  CHECK(can_port_is_up(1));
  CHECK(can_port_set_mode(1, CAN_PORT_MODE_NO_ACK_SELF_TEST) != ESP_OK);
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL);
  CHECK(can_port_send(1, &m, 0) == ESP_OK);
  mcp_fake_deliver(&f);
  mcp2515_port_clock(now_ms());
  can_port_service(1);
  mcp_fake_idf_advance_us(2000);
  mcp2515_port_clock(now_ms());
  can_port_service(1);
  CHECK(can_port_receive(1, &got, 0) == ESP_OK && got.identifier == 0x2F1);
  CHECK(sent_log(NULL, NULL, 0) == 1);
  CHECK(can_port_status(1, &cs) == ESP_OK);
  CHECK(cs.tx_frames == 1 && cs.rx_frames == 1);
  CHECK(cs.rx_lost_is_bound);  /* M9: the overruns are a bound (can_port C2) */
  CHECK(can_port_set_mode(1, CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
  CHECK(mcp_fake_mode() == MCP_MODE_LISTEN);
  CHECK(can_port_down(1) == ESP_OK);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG);
}

/* mcp2515_port_can_status() (the header; can_port C2, M9): can_port's view
 * of a status already read, the same as can_port_status() gives for the
 * port, from the status handed in, with no SPI transaction. */
#define SAME(f) CHECKF(v.f == cs.f, #f " %u from the status read, %u from can_port", (unsigned)v.f, \
                       (unsigned)cs.f)
static void case_can_status_view(void) {
  can_port_status_t cs, v;
  mcp2515_port_status_t s, s2;
  uint32_t tr;
  int i;
  mcp_fake_frame_t f = wire_frame(0x2E1, false, 1, 6);
  fresh(SEG_DEFAULT);
  g_cfg.rx_ring_len = 5;
  CHECK(mcp2515_port_setup(&g_cfg) == ESP_OK);
  CHECK(can_port_register(1, &mcp2515_port_ops, NULL) == ESP_OK);
  CHECK(can_port_up(1) == ESP_OK);
  mcp_fake_set_acknowledged(false);
  for (i = 0; i < 4; i++) CHECK(send(0x2E0 + (uint32_t)i, (uint8_t)i) == ESP_OK);
  for (i = 0; i < 7; i++) {
    mcp_fake_deliver(&f);
    run_us(1000, 100);
  }
  CHECK(mcp2515_port_status(&s) == ESP_OK);
  tr = mcp_fake_idf_spi().transactions;
  CHECK(mcp2515_port_can_status(&s, &v) == ESP_OK);
  CHECKF(mcp_fake_idf_spi().transactions == tr, "%u SPI transactions in mcp2515_port_can_status()",
         (unsigned)(mcp_fake_idf_spi().transactions - tr));
  CHECK(can_port_status(1, &cs) == ESP_OK);
  SAME(state); SAME(tx_pending); SAME(rx_waiting); SAME(tec); SAME(rec); SAME(rx_queue_len);
  SAME(bus_off); SAME(rx_frames); SAME(tx_frames); SAME(rx_lost); SAME(rx_lost_queue_full);
  SAME(rx_lost_overrun); SAME(rx_lost_restart); SAME(rx_lost_is_bound); SAME(tx_dropped);
  SAME(tx_refused); SAME(tx_failed); SAME(bus_errors); SAME(arb_lost); SAME(bus_off_entries);
  SAME(tx_discarded_bus_off); SAME(tx_discarded_teardown); SAME(rx_discarded_teardown);
  SAME(rx_flushed); SAME(rx_high_water); SAME(bring_ups); SAME(tx_discarded_switch);
  SAME(switch_fallbacks);
  CHECKF(v.rx_queue_len == 5, "rx_queue_len %u, the ring is 5", v.rx_queue_len);
  CHECKF(v.tx_pending == 4 && v.rx_lost_queue_full >= 1, "the case made no traffic: pending %u, lost %u",
         v.tx_pending, v.rx_lost_queue_full);
  /* From the status handed in, not a new read. */
  s2 = s;
  s2.up = false;
  s2.tx_dropped = 77;
  s2.rx_taken = 55;
  CHECK(mcp2515_port_can_status(&s2, &v) == ESP_OK);
  CHECKF(v.state == CAN_PORT_STATE_DOWN && v.tx_dropped == 77 && v.rx_frames == 55,
         "state %d, tx_dropped %u, rx_frames %u: not from the status handed in", (int)v.state, v.tx_dropped,
         v.rx_frames);
  CHECK(mcp2515_port_can_status(NULL, &v) == ESP_ERR_INVALID_ARG);
  CHECK(mcp2515_port_can_status(&s, NULL) == ESP_ERR_INVALID_ARG);
}
#undef SAME

/* ======================================================================== */

typedef struct {
  const char *name;
  void (*fn)(void);
} case_t;

static const case_t k_cases[] = {
    {"setup_refusals", case_setup_refusals},
    {"setup_spi_and_int", case_setup_spi_and_int},
    {"setup_fail_keeps_nothing", case_setup_fail_keeps_nothing},
    {"setup_bus_taken", case_setup_bus_taken},
    {"bitrate_125k", case_bitrate_125k},
    {"bitrate_250k", case_bitrate_250k},
    {"bitrate_500k", case_bitrate_500k},
    {"bitrate_1m", case_bitrate_1m},
    {"bringup", case_bringup},
    {"bringup_resets_each_time", case_bringup_resets_each_time},
    {"bringup_mode_delay", case_bringup_mode_delay},
    {"bringup_mode_refused", case_bringup_mode_refused},
    {"bringup_reset_step", case_bringup_reset_step},
    {"bringup_listen_only", case_bringup_listen_only},
    {"bringup_loopback", case_bringup_loopback},
    {"teardown", case_teardown},
    {"teardown_abort_first", case_teardown_abort_first},
    {"teardown_completed_not_counted", case_teardown_completed_not_counted},
    {"teardown_waits_on_wire", case_teardown_waits_on_wire},
    {"mode_change", case_mode_change},
    {"mode_change_while_down", case_mode_change_while_down},
    {"send", case_send},
    {"send_stamp", case_send_stamp},
    {"service_nonblocking", case_service_nonblocking},
    {"service_int_stuck", case_service_int_stuck},
    {"service_down", case_service_down},
    {"service_feed_cost", case_service_feed_cost},
    {"txp_equal", case_txp_equal},
    {"load_order_kept", case_load_order_kept},
    {"loads_from_top", case_loads_from_top},
    {"loads_together", case_loads_together},
    {"none_above_waiting", case_none_above_waiting},
    {"abandoned_not_free", case_abandoned_not_free},
    {"tx_order_soak", case_tx_order_soak},
    {"aged_and_failed", case_aged_and_failed},
    {"aged_no_buffer_free", case_aged_no_buffer_free},
    {"bound_from_stamp", case_bound_from_stamp},
    {"late", case_late},
    {"failed", case_failed},
    {"unexplained", case_unexplained},
    {"retries_inside_bound", case_retries_inside_bound},
    {"status_before_setup", case_status_before_setup},
    {"rx_ring_full", case_rx_ring_full},
    {"rx_overrun_bound", case_rx_overrun_bound},
    {"bus_errors_and_counters", case_bus_errors_and_counters},
    {"counters_monotonic", case_counters_monotonic},
    {"flush", case_flush},
    {"bus_off_once", case_bus_off_once},
    {"order_two_buffers", case_order_two_buffers},
    {"order_during_read", case_order_during_read},
    {"order_after_rxb0_read", case_order_after_rxb0_read},
    {"order_when_freed", case_order_when_freed},
    {"order_soak", case_order_soak},
    {"drop_rtr", case_drop_rtr},
#if MCP_FAKE_TARGET == 2
    {"stop_unknown_chip", case_stop_unknown_chip},
#else
    {"stop_not_set_up", case_stop_not_set_up},
    {"stop_set_up_not_up", case_stop_set_up_not_up},
    {"stop_other_port", case_stop_other_port},
    {"stop_idle", case_stop_idle},
    {"stop_pending", case_stop_pending},
    {"stop_one_pending", case_stop_one_pending},
    {"stop_cuts_transaction", case_stop_cuts_transaction},
    {"stop_other_core_active", case_stop_other_core_active},
    {"stop_already_stalled", case_stop_already_stalled},
    {"stop_from_core1", case_stop_from_core1},
    {"stop_slow_spi", case_stop_slow_spi},
    {"c7_dispatch", case_c7_dispatch},
#endif
    {"no_alloc_after_setup", case_no_alloc_after_setup},
    {"waits_bounded", case_waits_bounded},
    {"can_port_backend", case_can_port_backend},
    {"can_status_view", case_can_status_view},
};

static int run_case(const case_t *c) {
  pid_t p;
  int status = 0;
  fflush(stdout);
  p = fork();
  if (p < 0) {
    perror("fork");
    return 1;
  }
  if (p == 0) {
    alarm(60);
    g_case = c->name;
    g_fails = g_checks = 0;
    c->fn();
    printf("%-28s %s (%d checks)\n", c->name, g_fails ? "FAIL" : "ok", g_checks);
    fflush(stdout);
    exit(g_fails ? 1 : 0);
  }
  waitpid(p, &status, 0);
  if (WIFEXITED(status)) return WEXITSTATUS(status) ? 1 : 0;
  printf("%-28s FAIL (%s %d)\n", c->name, WIFSIGNALED(status) ? "signal" : "status",
         WIFSIGNALED(status) ? WTERMSIG(status) : status);
  return 1;
}

int main(int argc, char **argv) {
  size_t i, n = sizeof k_cases / sizeof k_cases[0];
  int failed = 0, ran = 0, a;
  setvbuf(stdout, NULL, _IOLBF, 0);
  printf("test_port_on_fake: target %d (%s)\n", MCP_FAKE_TARGET,
         MCP_FAKE_TARGET == 0 ? "esp32s3" : MCP_FAKE_TARGET == 1 ? "esp32c3" : "unknown two-core");
  for (i = 0; i < n; i++) {
    bool want = argc < 2;
    for (a = 1; a < argc; a++)
      if (!strcmp(argv[a], k_cases[i].name)) want = true;
    if (!want) continue;
    ran++;
    failed += run_case(&k_cases[i]);
  }
  printf("test_port_on_fake: %d of %d cases failed\n", failed, ran);
  return failed ? 1 : 0;
}
