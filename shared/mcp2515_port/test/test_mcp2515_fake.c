/* The MCP2515 fake's own tests (README.md): each case is a datasheet
 * behaviour, a measured one, or one of the knobs, checked on the chip
 * through its SPI byte stream. A fake wrong in the same direction as a
 * port would pass the port, so the fake is tested first.
 *
 * Moved from the interposer's test_mcp2515_fake.cpp (charge-interposer/main
 * 843558ae), with a case for each knob added. */
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#include "mcp2515_fake.h"

static int g_fail;
static int g_checks;

#define CHECK(cond, what)                                   \
  do {                                                      \
    g_checks++;                                             \
    if (cond) {                                             \
      printf("  ok  %s\n", what);                           \
    } else {                                                \
      printf("FAIL  %s (%s:%d)\n", what, __FILE__, __LINE__); \
      g_fail++;                                             \
    }                                                       \
  } while (0)

/* ---- a small SPI caller --------------------------------------------- */

static uint8_t rd(uint8_t a) {
  uint8_t v;
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_READ);
  mcp_fake_transfer(a);
  v = mcp_fake_transfer(0);
  mcp_fake_cs_high();
  return v;
}
static void wr(uint8_t a, uint8_t v) {
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_WRITE);
  mcp_fake_transfer(a);
  mcp_fake_transfer(v);
  mcp_fake_cs_high();
}
static void bm(uint8_t a, uint8_t mask, uint8_t v) {
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_BIT_MODIFY);
  mcp_fake_transfer(a);
  mcp_fake_transfer(mask);
  mcp_fake_transfer(v);
  mcp_fake_cs_high();
}
static uint8_t st(void) {
  uint8_t v;
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_READ_STATUS);
  v = mcp_fake_transfer(0);
  mcp_fake_cs_high();
  return v;
}
static void load(int n, uint32_t id, uint8_t tag, uint8_t len) {
  uint8_t i;
  mcp_fake_cs_low();
  mcp_fake_transfer((uint8_t)(MCP_OP_LOAD_TX | (n * 2)));
  mcp_fake_transfer((uint8_t)(id >> 21));
  mcp_fake_transfer((uint8_t)(((id >> 13) & 0xE0) | 0x08 | ((id >> 16) & 0x03)));
  mcp_fake_transfer((uint8_t)(id >> 8));
  mcp_fake_transfer((uint8_t)id);
  mcp_fake_transfer(len);
  for (i = 0; i < len; i++) mcp_fake_transfer(i == 0 ? tag : (uint8_t)(i + 1));
  mcp_fake_cs_high();
}
static void rts(uint8_t mask) {
  mcp_fake_cs_low();
  mcp_fake_transfer((uint8_t)(MCP_OP_RTS | (mask & 7)));
  mcp_fake_cs_high();
}
static uint8_t read_rx_d0(int n) {
  uint8_t v;
  mcp_fake_cs_low();
  mcp_fake_transfer((uint8_t)(MCP_OP_READ_RX | (n ? 0x04 : 0) | 0x02));
  v = mcp_fake_transfer(0);
  mcp_fake_cs_high();
  return v;
}

/* 500 kbit/s at 16 MHz: BRP 0, PropSeg 1, PS1 7, PS2 7 (16 TQ). */
static void cnf(uint8_t c1, uint8_t c2, uint8_t c3) {
  wr(MCP_R_CNF1, c1);
  wr(MCP_R_CNF2, c2);
  wr(MCP_R_CNF3, c3);
}
static void up(uint8_t mode) {
  mcp_fake_power_on(500000, 10000000);
  cnf(0x00, 0xF0, 0x86);
  wr(MCP_R_RXB0CTRL, 0x64);
  wr(MCP_R_CANCTRL, mode);
}
static mcp_fake_frame_t ext8(uint32_t id, uint8_t tag) {
  mcp_fake_frame_t f;
  memset(&f, 0, sizeof f);
  f.id = id;
  f.ext = true;
  f.len = 8;
  f.data[0] = tag;
  return f;
}
static uint64_t ext8_us(void) {
  mcp_fake_frame_t f = ext8(0x18FFD4C0, 1);
  return mcp_fake_frame_time_ns(&f) / 1000 + 1;
}
static int wire_buf(size_t i) {
  const mcp_fake_wire_t *w = mcp_fake_wire(i);
  return w ? w->buffer : -1;
}
/* The order buffers were SENT in, as a 3-digit number (e.g. 210). */
static int sent_order(void) {
  int v = 0;
  size_t i;
  for (i = 0; i < mcp_fake_wire_count(); i++)
    if (mcp_fake_wire(i)->outcome == MCP_FAKE_TX_SENT) v = v * 10 + mcp_fake_wire(i)->buffer;
  return v;
}

/* ---- cases ------------------------------------------------------------ */

static void case_register_file(void) {
  mcp_fake_power_on(500000, 10000000);
  CHECK((rd(MCP_R_CANSTAT) & MCP_MODE_MASK) == MCP_MODE_CONFIG, "power-on: configuration mode");
  CHECK(rd(MCP_R_CANCTRL) == 0x87, "power-on: CANCTRL 87h");
  wr(MCP_R_TEC, 0x55);
  CHECK(rd(MCP_R_TEC) == 0, "TEC is read-only");
  wr(MCP_R_CANINTF, 0);
  bm(MCP_R_CANINTF, MCP_INTF_TX1IF, MCP_INTF_TX1IF);
  CHECK(rd(MCP_R_CANINTF) == MCP_INTF_TX1IF, "BIT MODIFY sets one bit of CANINTF");
  wr(MCP_R_CANINTE, 0x0F);
  bm(MCP_R_CANINTE, 0x01, 0x00);
  CHECK(rd(MCP_R_CANINTE) == 0x0E, "BIT MODIFY clears one bit of CANINTE");
  bm(MCP_R_CANSTAT, 0x01, 0x01);
  CHECK((rd(MCP_R_CANSTAT) & MCP_MODE_MASK) == MCP_MODE_CONFIG, "BIT MODIFY on CANSTAT changes nothing");
  bm(MCP_R_TXB0CTRL + 1, 0x01, 0x01);  /* TXB0SIDH: not bit-modifiable */
  CHECK(rd(MCP_R_TXB0CTRL + 1) == 0x01, "BIT MODIFY on TXB0SIDH is a byte write (mask FFh)");
  wr(MCP_R_TXB0CTRL + 1, 0xF0);
  bm(MCP_R_TXB0CTRL + 1, 0x01, 0x01);
  CHECK(rd(MCP_R_TXB0CTRL + 1) == 0x01, "...which clears the other bits too");
  /* TXBO left out of the first write: a TXBO written would start a recovery
   * that recomputes the flags and hides the write. */
  wr(MCP_R_EFLG, 0x1F);
  CHECK(rd(MCP_R_EFLG) == 0x00, "EFLG: the counter flags are not writable");
  wr(MCP_R_EFLG, 0xFF);
  CHECK(rd(MCP_R_EFLG) == 0xC0, "EFLG: only RX1OVR and RX0OVR are writable");
  CHECK(rd(0x3E) == rd(MCP_R_CANSTAT) && rd(0x7F) == rd(MCP_R_CANCTRL), "CANSTAT, CANCTRL mirrored");
}

static void case_cnf(void) {
  mcp_fake_power_on(500000, 10000000);
  wr(MCP_R_CNF1, 0x11);
  CHECK(rd(MCP_R_CNF1) == 0x11, "CNF1 writable in configuration mode");
  wr(MCP_R_CANCTRL, MCP_MODE_NORMAL);
  wr(MCP_R_CNF1, 0x22);
  CHECK(rd(MCP_R_CNF1) == 0x11, "CNF1 write ignored outside configuration mode");
  mcp_fake_power_on(500000, 10000000);
  cnf(0x03, 0xF0, 0x86);
  CHECK(mcp_fake_cnf_bitrate() == 125000, "CNF 03 F0 86: 125 kbit/s");
  cnf(0x01, 0xF0, 0x86);
  CHECK(mcp_fake_cnf_bitrate() == 250000, "CNF 01 F0 86: 250 kbit/s");
  cnf(0x00, 0xF0, 0x86);
  CHECK(mcp_fake_cnf_bitrate() == 500000, "CNF 00 F0 86: 500 kbit/s");
  cnf(0x00, 0xD0, 0x82);
  CHECK(mcp_fake_cnf_bitrate() == 1000000, "CNF 00 D0 82: 1 Mbit/s");
  cnf(0x00, 0x30, 0x00);  /* BTLMODE 0: PS2 = max(PS1, 2) = 7: N 16 */
  CHECK(mcp_fake_cnf_bitrate() == 500000, "BTLMODE 0: PS2 is the greater of PS1 and 2");
}

static void case_rate_mismatch(void) {
  mcp_fake_frame_t f = ext8(0x123, 1);
  up(MCP_MODE_CONFIG);
  cnf(0x01, 0xF0, 0x86);  /* 250 k on a 500 k segment */
  wr(MCP_R_CANCTRL, MCP_MODE_NORMAL);
  CHECK(!mcp_fake_acknowledging(), "wrong rate: not acknowledging");
  mcp_fake_deliver(&f);
  CHECK(!mcp_fake_rx_full(0) && mcp_fake_rate_mismatches() == 1, "wrong rate: nothing received, counted");
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(3000);
  CHECK(mcp_fake_delivered() == 0 && mcp_fake_rate_mismatches() > 1, "wrong rate: nothing sent");
  CHECK(mcp_fake_reg(MCP_R_TEC) > 0, "wrong rate: each attempt a bus error");
}

static void case_tx_engine(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x18FFD4C0, 1, 8);
  rts(1);
  CHECK((st() & MCP_ST_TX0REQ) != 0, "TXREQ set after RTS");
  CHECK((st() & MCP_ST_TX0IF) == 0, "TX0IF not yet set");
  mcp_fake_advance_us(ext8_us() + 10);
  CHECK((st() & MCP_ST_TX0REQ) == 0, "the chip clears TXREQ on success (p15 s3.3)");
  CHECK((st() & MCP_ST_TX0IF) != 0, "and sets TX0IF whether or not TX0IE is set");
  CHECK(mcp_fake_delivered() == 1, "one frame on the wire");
  CHECK(mcp_fake_wire(0)->frame.id == 0x18FFD4C0 && mcp_fake_wire(0)->frame.data[0] == 1,
        "the wire carries the frame loaded");
}

static void case_tiebreak(void) {
  static const struct { mcp_fake_tiebreak_t t; int all; int a; int b; const char *name; } k[] = {
      {MCP_FAKE_TIE_HIGHEST, 210, 120, 120, "highest (p15 s3.2)"},
      {MCP_FAKE_TIE_LOWEST, 12, 102, 102, "lowest"},
      {MCP_FAKE_TIE_OLDEST, 12, 102, 120, "oldest"},
      {MCP_FAKE_TIE_NEWEST, 210, 120, 102, "newest"},
  };
  unsigned i;
  char what[160];
  for (i = 0; i < sizeof k / sizeof k[0]; i++) {
    up(MCP_MODE_NORMAL);
    mcp_fake_set_tiebreak(k[i].t);
    load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
    rts(7);
    mcp_fake_advance_us(4 * ext8_us());
    snprintf(what, sizeof what, "tie-break %s: one RTS for all three sends %03d", k[i].name, k[i].all);
    CHECK(sent_order() == k[i].all, what);
    /* TXB1 on the wire; then 0 and 2 requested, in two orders. */
    up(MCP_MODE_NORMAL);
    mcp_fake_set_tiebreak(k[i].t);
    load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
    rts(2); rts(1); rts(4);
    mcp_fake_advance_us(4 * ext8_us());
    snprintf(what, sizeof what, "tie-break %s: TXB1 sending, then 0 then 2 requested: %03d", k[i].name, k[i].a);
    CHECK(sent_order() == k[i].a, what);
    up(MCP_MODE_NORMAL);
    mcp_fake_set_tiebreak(k[i].t);
    load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
    rts(2); rts(4); rts(1);
    mcp_fake_advance_us(4 * ext8_us());
    snprintf(what, sizeof what, "tie-break %s: TXB1 sending, then 2 then 0 requested: %03d", k[i].name, k[i].b);
    CHECK(sent_order() == k[i].b, what);
  }
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(1); rts(2); rts(4);
  mcp_fake_advance_us(4 * ext8_us());
  CHECK(wire_buf(0) == 0 && wire_buf(1) == 2 && wire_buf(2) == 1,
        "one RTS each: TXB0 starts first, the tie-break orders the rest");
  CHECK(mcp_fake_txp_unequal_choices() == 0, "equal TXP: no unequal choice counted");
}

static void case_txp(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  wr(MCP_R_TXB0CTRL, 0x03);  /* TXP 3 on TXB0 */
  rts(7);
  mcp_fake_advance_us(4 * ext8_us());
  CHECK(sent_order() == 21, "TXP 3 on TXB0: it goes first (p15 s3.2)");
  CHECK(mcp_fake_txp_unequal_choices() >= 1, "and the choice among unequal TXP is counted");
}

static void case_same_id(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x18EFC000, 1, 8); load(1, 0x18EFC000, 2, 8);
  rts(1); rts(2);
  CHECK(mcp_fake_same_id_coresident() == 1, "two frames of one identifier requested: counted");
  up(MCP_MODE_NORMAL);
  load(0, 0x18EFC000, 1, 8); load(1, 0x18EFC001, 2, 8);
  rts(3);
  CHECK(mcp_fake_same_id_coresident() == 0, "different identifiers: not counted");
  up(MCP_MODE_NORMAL);
  load(0, 0x18EFC000, 1, 8);
  rts(1);
  mcp_fake_advance_us(50);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);  /* abandoned, still on the wire */
  load(1, 0x18EFC000, 2, 8);
  rts(2);
  CHECK(mcp_fake_same_id_coresident() == 1, "a frame being abandoned on the wire still holds its identifier");
  up(MCP_MODE_NORMAL);
  load(0, 0x18EFC000, 1, 8);
  rts(1);
  mcp_fake_advance_us(ext8_us() + 5);
  load(1, 0x18EFC000, 2, 8);
  rts(2);
  CHECK(mcp_fake_same_id_coresident() == 0, "the buffer free again: not counted");
}

/* Errata DS80000179H item 1 (M7): a request above a buffer that is not free. */
static void case_requests_above(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8);
  rts(1); rts(2);
  CHECK(mcp_fake_requests_above_pending() == 1, "errata: TXB1 requested while TXB0 is pending: counted");
  up(MCP_MODE_NORMAL);
  load(1, 0x200, 1, 8); load(0, 0x100, 0, 8);
  rts(2); rts(1);
  CHECK(mcp_fake_requests_above_pending() == 0, "errata: TXB0 requested below a pending TXB1: not counted");
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8);
  rts(1);
  mcp_fake_advance_us(50);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);  /* abandoned, still on the wire */
  load(2, 0x300, 2, 8);
  rts(4);
  CHECK(mcp_fake_requests_above_pending() == 1,
        "errata: TXB2 requested while TXB0's abandoned frame is on the wire: counted");
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8);
  rts(1);
  mcp_fake_advance_us(ext8_us() + 5);
  load(2, 0x300, 2, 8);
  rts(4);
  CHECK(mcp_fake_requests_above_pending() == 0, "errata: TXB0 sent and free: not counted");
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(7);
  CHECK(mcp_fake_requests_above_pending() == 0, "errata: one RTS for all three (its workaround): not counted");
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8);
  rts(1); rts(3);
  CHECK(mcp_fake_requests_above_pending() == 1,
        "errata: TXB0 pending, then one RTS for TXB0 and TXB1: TXB1 counted");
}

static void case_abort_on_wire(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(50);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
  CHECK((st() & MCP_ST_TX0REQ) == 0, "TXREQ reads 0 at once");
  CHECK(mcp_fake_delivered() == 0, "the frame has not ended yet");
  CHECK((rd(MCP_R_TXB0CTRL) & MCP_TXB_ABTF) == 0, "no ABTF for a frame on the wire");
  mcp_fake_advance_us(ext8_us());
  CHECK(mcp_fake_delivered() == 1, "the frame on the wire completes (p16 s3.6 note 1)");
  CHECK((st() & MCP_ST_TX0IF) != 0, "and TX0IF says it was sent (late)");
}

static void case_abort_waiting(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x111, 1, 8); load(1, 0x222, 2, 8);
  rts(2);
  mcp_fake_advance_us(50);
  rts(1);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
  mcp_fake_advance_us(4 * ext8_us());
  CHECK(sent_order() == 1, "a buffer aborted before it started never reaches the wire");
  CHECK((st() & MCP_ST_TX0IF) == 0, "TX0IF stays clear for it");
  CHECK((rd(MCP_R_TXB0CTRL) & MCP_TXB_ABTF) != 0, "and ABTF is set (silicon C10-abort)");
}

static void case_no_ack(void) {
  up(MCP_MODE_NORMAL);
  mcp_fake_set_acknowledged(false);
  load(0, 0x18FFD4C0, 1, 8);
  rts(1);
  mcp_fake_advance_us(1000000);
  CHECK(mcp_fake_delivered() == 0, "no ACK: nothing delivered");
  CHECK((st() & MCP_ST_TX0REQ) != 0, "no ACK: TXREQ stays set, retrying");
  CHECK(mcp_fake_reg(MCP_R_TEC) == 128, "no ACK: TEC stops at 128");
  CHECK((rd(MCP_R_EFLG) & MCP_EFLG_TXEP) != 0, "no ACK: TXEP");
  CHECK((rd(MCP_R_EFLG) & (MCP_EFLG_TXWAR | MCP_EFLG_EWARN)) == (MCP_EFLG_TXWAR | MCP_EFLG_EWARN),
        "no ACK: TXWAR and EWARN at TEC 128 (silicon C9: EFLG 15h)");
  CHECK(!mcp_fake_bus_off() && mcp_fake_bus_off_entries() == 0, "no ACK: never bus-off (DEFERRED)");
  CHECK((rd(MCP_R_CANINTF) & (MCP_INTF_MERRF | MCP_INTF_ERRIF)) == (MCP_INTF_MERRF | MCP_INTF_ERRIF),
        "no ACK: MERRF, and ERRIF from EFLG changing");
  {
    /* TEC is 8 x (k - 1) before failure k, so failures 1-16 are made
     * error-active and 17 on error-passive (the passive flag leaves the
     * frame whole for a listen-only node: the X2's C9 and C17 run A). */
    size_t i, k = 0, active = 0, passive = 0, wrong = 0;
    for (i = 0; i < mcp_fake_wire_count(); i++) {
      const mcp_fake_wire_t *w = mcp_fake_wire(i);
      if (w->outcome != MCP_FAKE_TX_NO_ACK) continue;
      k++;
      if (w->error_passive) passive++;
      else active++;
      if (w->error_passive != (k >= 17)) wrong++;
    }
    CHECK(active == 16 && passive > 100 && wrong == 0,
          "no ACK: failures 1-16 error-active, 17 on error-passive (wire record error_passive)");
  }
  mcp_fake_set_acknowledged(true);
  mcp_fake_advance_us(200000);
  CHECK(mcp_fake_delivered() == 1, "acknowledged again: the frame goes");
  CHECK(mcp_fake_reg(MCP_R_TEC) == 127 && (rd(MCP_R_EFLG) & MCP_EFLG_TXEP) == 0,
        "a success lowers TEC by 1 (127), and TXEP follows TEC");
}

/* p49 Register 6-6 (EFLG): RXWAR at REC >= 96, EWARN at TEC or REC >= 96,
 * RXEP at REC >= 128. */
static void case_receive_errors(void) {
  up(MCP_MODE_NORMAL);
  mcp_fake_inject_receive_errors(95);
  CHECK(mcp_fake_reg(MCP_R_REC) == 95 && (rd(MCP_R_EFLG) & (MCP_EFLG_RXWAR | MCP_EFLG_EWARN)) == 0,
        "REC 95: no warning");
  mcp_fake_inject_receive_errors(1);
  CHECK((rd(MCP_R_EFLG) & (MCP_EFLG_RXWAR | MCP_EFLG_EWARN | MCP_EFLG_TXWAR)) ==
            (MCP_EFLG_RXWAR | MCP_EFLG_EWARN),
        "REC 96: RXWAR and EWARN, not TXWAR");
  CHECK((rd(MCP_R_EFLG) & MCP_EFLG_RXEP) == 0, "REC 96: not error-passive");
  mcp_fake_inject_receive_errors(32);
  CHECK((rd(MCP_R_EFLG) & MCP_EFLG_RXEP) != 0, "REC 128: RXEP");
  CHECK((rd(MCP_R_CANINTF) & (MCP_INTF_MERRF | MCP_INTF_ERRIF)) == (MCP_INTF_MERRF | MCP_INTF_ERRIF),
        "MERRF, and ERRIF from EFLG changing");
}

static void case_bus_off(void) {
  up(MCP_MODE_NORMAL);
  mcp_fake_set_bus_errors(true);
  load(0, 0x111, 1, 8);
  rts(1);
  {
    int us;
    for (us = 0; us < 20000 && !mcp_fake_bus_off(); us++) mcp_fake_advance_us(1);
  }
  CHECK(mcp_fake_bus_off() && mcp_fake_bus_off_entries() == 1, "bus errors: bus-off once TEC exceeds 255");
  CHECK(mcp_fake_wire_count() == 32, "after 32 failed attempts (8 each)");
  CHECK((st() & MCP_ST_TX0REQ) == 0, "the frame abandoned at bus-off");
  CHECK(mcp_fake_tec_internal() == 256, "TEC kept past 255 (256)");
  mcp_fake_set_bus_errors(false);
  {
    mcp_fake_frame_t f = ext8(0x222, 5);
    const size_t w = mcp_fake_wire_count();
    mcp_fake_deliver(&f);
    CHECK(!mcp_fake_rx_full(0), "bus-off: nothing received (p47 s6.6)");
    load(1, 0x333, 1, 8);
    rts(2);
    mcp_fake_advance_us(1000);
    CHECK(mcp_fake_wire_count() == w && (st() & MCP_ST_TX1REQ), "bus-off: nothing sent, TXREQ waits");
  }
  {
    const uint64_t back = mcp_fake_wire(31)->end_ns + mcp_fake_bus_off_recovery_ns();
    mcp_fake_advance_ns(back - 5000 - mcp_fake_now_ns());
    CHECK(mcp_fake_bus_off(), "still bus-off 5 us before 128 x 11 bits");
    mcp_fake_advance_us(10);
  }
  CHECK(!mcp_fake_bus_off() && mcp_fake_reg(MCP_R_TEC) == 0, "recovered by itself, TEC 0");
  CHECK(mcp_fake_bus_off_recovery_ns() == 2816000, "recovery 2816 us at 500 kbit/s");
}

static void case_abort_bound(void) {
  int k;
  up(MCP_MODE_NORMAL);
  CHECK(mcp_fake_abort_bound_ns() == 366000, "183 bits at 500 kbit/s: 366 us");
  for (k = 0; k < 2; k++) {
    up(MCP_MODE_NORMAL);
    mcp_fake_set_abort_worst_case(true);
    load(0, 0x111, 1, 8);
    rts(1);
    mcp_fake_advance_us(10);
    /* The clear takes effect on the last rising edge of the BIT MODIFY,
     * half an SPI bit (50 ns) before it returns. */
    bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
    mcp_fake_advance_ns(mcp_fake_abort_bound_ns() - (k ? 0 : 2000));
    if (k == 0)
      CHECK(mcp_fake_delivered() == 0 && (mcp_fake_reg(MCP_R_CANINTF) & MCP_INTF_TX0IF) == 0,
            "worst case: 2 us before the bound, TX0IF still clear");
    else
      CHECK(mcp_fake_delivered() == 1 && (mcp_fake_reg(MCP_R_CANINTF) & MCP_INTF_TX0IF) != 0,
            "worst case: at the bound, the frame sent and TX0IF set");
  }
  up(MCP_MODE_NORMAL);
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(10);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
  mcp_fake_advance_us(ext8_us());
  CHECK(mcp_fake_delivered() == 1, "knob off: the frame ends with its own bits");
}

static void case_unexplained(void) {
  up(MCP_MODE_NORMAL);
  mcp_fake_inject_unexplained(1);
  load(1, 0x111, 1, 8);
  rts(2);
  mcp_fake_advance_us(2 * ext8_us());
  CHECK((st() & (MCP_ST_TX1REQ | MCP_ST_TX1IF)) == 0, "unexplained: TXREQ clear and TX1IF clear");
  CHECK(mcp_fake_delivered() == 0 && mcp_fake_wire(0)->outcome == MCP_FAKE_TX_UNEXPLAINED,
        "unexplained: not sent, logged");
  load(1, 0x111, 2, 8);
  rts(2);
  mcp_fake_advance_us(2 * ext8_us());
  CHECK(mcp_fake_delivered() == 1, "unexplained: one attempt only");
}

static void case_spi_time(void) {
  int i;
  uint64_t t0;
  mcp_fake_power_on(500000, 10000000);
  t0 = mcp_fake_now_ns();
  for (i = 0; i < 100; i++) {
    mcp_fake_cs_low();
    mcp_fake_transfer(MCP_OP_READ_STATUS);
    mcp_fake_cs_high();
  }
  CHECK(mcp_fake_now_ns() - t0 == 80000, "100 SPI bytes at 10 MHz: 80 us");
  CHECK(mcp_fake_cut_instructions() == 100, "a READ STATUS with no read byte is cut");
}

static void case_frame_bits(void) {
  mcp_fake_frame_t e8 = ext8(0, 0), e0, s8;
  memset(e8.data, 0, 8);
  e0 = e8; e0.len = 0;
  s8 = e8; s8.ext = false;
  CHECK(mcp_fake_frame_bits(&e8) > mcp_fake_frame_bits(&e0), "a longer DLC is a longer frame");
  CHECK(mcp_fake_frame_bits(&e8) > mcp_fake_frame_bits(&s8), "an extended identifier is longer");
  CHECK(mcp_fake_frame_bits(&e8) <= 160 && mcp_fake_frame_bits(&e8) >= 128,
        "extended 8 bytes: 128 to 160 bits, stuffing from the bits");
  /* Unstuffed, an extended 8-byte frame is 118 bits to the CRC's end plus
   * 13: 131. All-zero data and identifier stuff a bit every 5. */
  CHECK(mcp_fake_frame_bits(&e8) >= 141, "all zeros: at least 10 stuff bits");
  memset(e8.data, 0x55, 8);
  e8.id = 0x15555555;
  CHECK(mcp_fake_frame_bits(&e8) < 141, "alternating bits: fewer stuff bits");
}

static void case_stamp(void) {
  uint64_t t0, want;
  mcp_fake_frame_t f;
  up(MCP_MODE_NORMAL);
  load(0, 0x18FFD4C0, 1, 8);
  f = mcp_fake_tx_frame(0);
  want = mcp_fake_frame_time_ns(&f);
  t0 = mcp_fake_now_ns();
  rts(1);
  mcp_fake_advance_us(10000);
  CHECK(mcp_fake_wire_count() == 1 && mcp_fake_wire(0)->end_ns - t0 <= want + 1000,
        "a completion is stamped when it happened");
}

static void case_reselect(void) {
  size_t i;
  up(MCP_MODE_NORMAL);
  mcp_fake_set_acknowledged(false);
  load(0, 0x100, 0, 8);
  rts(1);
  mcp_fake_advance_us(2000);
  load(2, 0x300, 2, 8);
  rts(4);
  mcp_fake_advance_us(20000);
  mcp_fake_set_acknowledged(true);
  mcp_fake_advance_us(5000);
  for (i = 0; i < mcp_fake_wire_count(); i++)
    if (mcp_fake_wire(i)->outcome == MCP_FAKE_TX_SENT) break;
  CHECK(i < mcp_fake_wire_count() && mcp_fake_wire(i)->buffer == 2,
        "after a failed attempt the tie-break runs again: TXB2 first");
}

static void case_int(void) {
  up(MCP_MODE_NORMAL);
  wr(MCP_R_CANINTE, 0);
  wr(MCP_R_CANINTF, 0);
  CHECK(!mcp_fake_int_asserted() && mcp_fake_int_level() == 1, "INT high with nothing pending");
  wr(MCP_R_CANINTF, MCP_INTF_RX0IF);
  CHECK(!mcp_fake_int_asserted(), "a flag with CANINTE clear does not assert INT");
  wr(MCP_R_CANINTE, MCP_INTF_RX0IF);
  CHECK(mcp_fake_int_asserted() && mcp_fake_int_level() == 0, "enabled: INT low");
  wr(MCP_R_CANINTF, 0);
  CHECK(!mcp_fake_int_asserted(), "INT is a level: high again when the flag clears");
  wr(MCP_R_CANINTF, MCP_INTF_TX0IF);
  CHECK(!mcp_fake_int_asserted(), "a TX flag with only RX enabled leaves INT high");
}

static void case_reload(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(50);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
  load(0, 0x222, 9, 8);
  mcp_fake_advance_us(5000);
  CHECK(mcp_fake_reloads_while_sending() == 1, "a reload while the frame is on the wire is counted once");
  CHECK(mcp_fake_wire(0)->frame.id == 0x111, "RELOAD_IGNORED: the wire carries the frame at SOF");
  up(MCP_MODE_NORMAL);
  mcp_fake_set_reload_while_sending(MCP_FAKE_RELOAD_CORRUPTS);
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(50);
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
  load(0, 0x222, 9, 8);
  mcp_fake_advance_us(5000);
  CHECK(mcp_fake_wire(0)->frame.id == 0x222, "RELOAD_CORRUPTS: the wire carries the new frame");
  up(MCP_MODE_NORMAL);
  mcp_fake_set_acknowledged(false);
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(500);
  wr(MCP_R_TXB0CTRL + 6, 0x77);
  CHECK(mcp_fake_tx_writes_while_pending() == 1, "a write to a buffer with TXREQ set is counted");
}

static void case_load_d0(void) {
  up(MCP_MODE_CONFIG);
  load(1, 0x1234567, 0xAA, 8);
  mcp_fake_cs_low();
  mcp_fake_transfer((uint8_t)(MCP_OP_LOAD_TX | 0x03));  /* TXB1 from D0 */
  mcp_fake_transfer(0x55);
  mcp_fake_cs_high();
  CHECK(mcp_fake_tx_frame(1).id == 0x1234567 && mcp_fake_tx_frame(1).data[0] == 0x55 &&
        mcp_fake_tx_frame(1).data[1] == 2, "LOAD TX 43h: TXB1 from D0, the header and later bytes kept");
}

static void case_rx(void) {
  mcp_fake_frame_t f = ext8(0x18FF60E5, 0);
  up(MCP_MODE_NORMAL);
  f.data[0] = 0xA0; mcp_fake_deliver(&f);
  f.data[0] = 0xB0; mcp_fake_deliver(&f);
  CHECK(mcp_fake_rx_full(0) && mcp_fake_rx_full(1) && rd(0x66) == 0xA0 && rd(0x76) == 0xB0,
        "A in RXB0, B rolled into RXB1; a plain READ returns them");
  CHECK(mcp_fake_rx_full(0) && mcp_fake_rx_full(1), "a READ frees neither");
  CHECK(read_rx_d0(0) == 0xA0, "READ RX 92h starts at RXB0D0");
  CHECK(!mcp_fake_rx_full(0) && mcp_fake_rx_full(1), "CS high freed RXB0 alone");
  f.data[0] = 0xC0; mcp_fake_deliver(&f);
  CHECK(rd(0x66) == 0xC0 && rd(0x76) == 0xB0, "C lands in RXB0, newer than B in RXB1");
  f.data[0] = 0xD0; mcp_fake_deliver(&f);
  CHECK((rd(MCP_R_EFLG) & 0xC0) == MCP_EFLG_RX0OVR, "both full: RX0OVR (silicon C12 D)");
  CHECK(mcp_fake_rx_overflow_events() == 1 && mcp_fake_rx_lost() == 0 && mcp_fake_rx_held_stored() == 0,
        "D held, not lost");
  bm(MCP_R_CANINTF, MCP_INTF_RX1IF, 0);
  CHECK(mcp_fake_rx_full(1) && rd(0x76) == 0xD0 && mcp_fake_rx_held_stored() == 1,
        "RX1IF cleared by BIT MODIFY: D written into RXB1 at once (silicon C12 E)");
  f.data[0] = 0xE0; mcp_fake_deliver(&f);
  f.data[0] = 0xF0; mcp_fake_deliver(&f);
  CHECK(mcp_fake_rx_lost() == 1, "keep newest: F replaces the held E, E lost");
  CHECK(read_rx_d0(1) == 0xD0 && rd(0x76) == 0xF0, "READ RX 96h returns D, F moves in");
  {
    uint32_t i;
    const uint32_t want[] = {1, 2, 4, 6};  /* A, B, D, F: the takes so far */
    bool ok = mcp_fake_rx_taken() == 3;
    /* takes: A (READ RX), B (BIT MODIFY), D (READ RX) */
    for (i = 0; i < 3 && ok; i++) ok = mcp_fake_rx_taken_seq(i) == (i == 2 ? want[2] : want[i]);
    CHECK(ok, "the taken log gives the arrival sequence of each frame freed");
    CHECK(mcp_fake_rx_store_seq(1) == 6 && mcp_fake_rx_store_seq(0) == 3,
          "RXB1 holds F (6th), RXB0 holds C (3rd)");
  }
}

static void case_overflow_knobs(void) {
  mcp_fake_frame_t f = ext8(0x100, 0);
  int k;
  for (k = 0; k < 2; k++) {
    up(MCP_MODE_NORMAL);
    mcp_fake_set_rx_overflow(k ? MCP_FAKE_OVF_LOSE : MCP_FAKE_OVF_KEEP_OLDEST);
    f.data[0] = 0xA0; mcp_fake_deliver(&f);
    f.data[0] = 0xB0; mcp_fake_deliver(&f);
    f.data[0] = 0xC0; mcp_fake_deliver(&f);
    f.data[0] = 0xD0; mcp_fake_deliver(&f);
    bm(MCP_R_CANINTF, MCP_INTF_RX0IF, 0);
    if (k == 0) {
      CHECK(rd(0x66) == 0xC0 && mcp_fake_rx_lost() == 1 && (rd(MCP_R_EFLG) & 0xC0) == MCP_EFLG_RX0OVR,
            "keep oldest: C kept and stored, D lost, RX0OVR");
    } else {
      CHECK(!mcp_fake_rx_full(0) && mcp_fake_rx_lost() == 2 && (rd(MCP_R_EFLG) & 0xC0) == MCP_EFLG_RX1OVR,
            "lose: C and D lost, RX1OVR, nothing stored later");
    }
  }
  up(MCP_MODE_NORMAL);
  wr(MCP_R_RXB0CTRL, 0x60);
  f.data[0] = 0xF0; mcp_fake_deliver(&f);
  f.data[0] = 0xF1; mcp_fake_deliver(&f);
  CHECK((rd(MCP_R_EFLG) & 0xC0) == MCP_EFLG_RX0OVR && !mcp_fake_rx_full(1) && rd(0x66) == 0xF0 &&
        mcp_fake_rx_lost() == 1, "BUKT clear: the second frame lost, RX0OVR");
}

static void case_hooks(void) {
  mcp_fake_frame_t f = ext8(0x18FF60E5, 0);
  uint8_t got[13];
  int i;
  up(MCP_MODE_NORMAL);
  f.data[0] = 0xA0; mcp_fake_deliver(&f);
  f.data[0] = 0xC0; mcp_fake_deliver_when_freed(0, &f);
  rd(0x66); st();
  CHECK(!mcp_fake_fired_when_freed(0) && rd(0x66) == 0xA0, "when-freed: a READ does not free RXB0");
  bm(MCP_R_CANINTF, MCP_INTF_RX0IF, 0);
  CHECK(mcp_fake_fired_when_freed(0) && rd(0x66) == 0xC0, "when-freed: BIT MODIFY delivers it");
  f.data[0] = 0xC1; mcp_fake_deliver_when_freed(0, &f);
  mcp_fake_cs_low(); mcp_fake_transfer(MCP_OP_READ_RX); mcp_fake_transfer(0);
  CHECK(!mcp_fake_fired_when_freed(0), "when-freed: not while CS is low");
  mcp_fake_cs_high();
  CHECK(mcp_fake_fired_when_freed(0) && rd(0x66) == 0xC1, "when-freed: READ RX delivers at CS high");

  up(MCP_MODE_NORMAL);
  f.data[0] = 0xA0; mcp_fake_deliver(&f);
  f.data[0] = 0xB0; mcp_fake_deliver(&f);
  f.data[0] = 0xC0; mcp_fake_deliver_when_freed(0, &f);
  f.data[0] = 0xD0; mcp_fake_deliver_when_freed(1, &f);
  bm(MCP_R_CANINTF, MCP_INTF_RX0IF, 0);
  bm(MCP_R_CANINTF, MCP_INTF_RX1IF, 0);
  CHECK(mcp_fake_fired_seq(0) == 1 && mcp_fake_fired_seq(1) == 2 &&
        mcp_fake_other_full_when_fired(0) && mcp_fake_other_full_when_fired(1),
        "when-freed on both: order and the other buffer's state recorded");

  up(MCP_MODE_NORMAL);
  f.data[0] = 0xA0; mcp_fake_deliver(&f);
  f.data[0] = 0xB0; mcp_fake_deliver_during_read(0, &f);
  rd(0x66); st();
  CHECK(!mcp_fake_fired_during_read(), "midread: a READ is not a READ RX");
  mcp_fake_cs_low(); mcp_fake_transfer((uint8_t)(MCP_OP_READ_RX | 0x04)); mcp_fake_transfer(0); mcp_fake_cs_high();
  CHECK(!mcp_fake_fired_during_read(), "midread: a READ RX of the other buffer does not fire it");
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_READ_RX);
  CHECK(!mcp_fake_fired_during_read(), "midread: not on the instruction byte");
  for (i = 0; i < 13; i++) got[i] = mcp_fake_transfer(0);
  CHECK(mcp_fake_fired_during_read() && !mcp_fake_other_full_before_mid() &&
        mcp_fake_other_full_after_mid() && mcp_fake_rx_full(0),
        "midread: fired during the read, rolled into RXB1, RX0IF set until CS high");
  mcp_fake_cs_high();
  CHECK(got[5] == 0xA0 && !mcp_fake_rx_full(0) && rd(0x76) == 0xB0, "midread: A read intact, B in RXB1");

  up(MCP_MODE_NORMAL);
  f.data[0] = 0xA0; mcp_fake_deliver(&f);
  f.data[0] = 0xE0; mcp_fake_deliver_after_rxb0_read(20000, &f);
  read_rx_d0(0);
  CHECK(!mcp_fake_fired_after_rxb0_read(), "after-read: not at CS high");
  st();
  CHECK(!mcp_fake_fired_after_rxb0_read(), "after-read: a status read at once comes first");
  mcp_fake_advance_us(20);
  CHECK(mcp_fake_fired_after_rxb0_read() && mcp_fake_rx_full(0) && rd(0x66) == 0xE0,
        "after-read: delivered 20 us after the buffer 0 read");
}

static void case_modes(void) {
  mcp_fake_frame_t f = ext8(0x100, 1);
  up(MCP_MODE_LISTEN);
  CHECK(mcp_fake_mode() == MCP_MODE_LISTEN && !mcp_fake_acknowledging(), "listen-only: not acknowledging");
  mcp_fake_deliver(&f);
  CHECK(mcp_fake_rx_full(0), "listen-only: receives");
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(2000);
  CHECK(mcp_fake_wire_count() == 0 && (st() & MCP_ST_TX0REQ), "listen-only: sends nothing, TXREQ stays");

  up(MCP_MODE_LOOPBACK);
  mcp_fake_set_acknowledged(false);
  load(0, 0x111, 7, 8);
  rts(1);
  mcp_fake_advance_us(2 * ext8_us());
  CHECK(mcp_fake_wire_count() == 1 && mcp_fake_wire(0)->outcome == MCP_FAKE_TX_LOOPBACK &&
        mcp_fake_delivered() == 0, "loopback: sent with nobody acknowledging, not on the wire");
  CHECK((st() & MCP_ST_TX0IF) && mcp_fake_rx_full(0) && rd(0x66) == 7, "loopback: received in RXB0, TX0IF");
  mcp_fake_deliver(&f);
  CHECK(!mcp_fake_rx_full(1), "loopback: nothing from the segment");

  up(MCP_MODE_NORMAL);
  CHECK(mcp_fake_acknowledging(), "normal at the segment's rate: acknowledging");
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  CHECK(!mcp_fake_acknowledging(), "configuration mode: not acknowledging");
  mcp_fake_deliver(&f);
  CHECK(!mcp_fake_rx_full(0), "configuration mode: receives nothing");

  up(MCP_MODE_CONFIG);
  mcp_fake_set_mode_delay_ns(50000);
  wr(MCP_R_CANCTRL, MCP_MODE_NORMAL);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG, "mode delay: not yet");
  mcp_fake_advance_us(51);
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL, "mode delay: after 50 us");
  up(MCP_MODE_CONFIG);
  mcp_fake_set_refuse_modes((uint8_t)(1u << (MCP_MODE_NORMAL >> 5)));
  wr(MCP_R_CANCTRL, MCP_MODE_NORMAL);
  mcp_fake_advance_us(10);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG, "refused mode: CANSTAT keeps configuration");
  wr(MCP_R_CANCTRL, MCP_MODE_LISTEN);
  CHECK(mcp_fake_mode() == MCP_MODE_LISTEN, "refused mode: other modes still taken");
}

/* The last wire entry's end, 0 with none. */
static uint64_t last_end_ns(void) {
  size_t n = mcp_fake_wire_count();
  return n ? mcp_fake_wire(n - 1)->end_ns : 0;
}

static uint8_t txb(int n) { return rd((uint8_t)(MCP_R_TXB0CTRL + n * 0x10)); }

/* Config mode with TXREQ set on buffers 0 and 1 (C17's no-ABAT state). */
static void config_with_txreq(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(7);
  mcp_fake_advance_us(20);
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  mcp_fake_advance_us(2 * ext8_us());
}

/* In a child process, stdout dropped: config_with_txreq(), then `then`.
 * -> the child's exit status, -1 if it did not exit normally. */
static int child_exit(void (*then)(void)) {
  pid_t p;
  int status = 0;
  fflush(stdout);
  p = fork();
  if (p == 0) {
    if (!freopen("/dev/null", "w", stdout)) _exit(3);
    config_with_txreq();
    then();
    mcp_fake_advance_us(ext8_us());
    _exit(0);
  }
  if (p < 0 || waitpid(p, &status, 0) != p || !WIFEXITED(status)) return -1;
  return WEXITSTATUS(status);
}
static void then_normal(void) { wr(MCP_R_CANCTRL, MCP_MODE_NORMAL); }
static void then_loopback(void) { wr(MCP_R_CANCTRL, MCP_MODE_LOOPBACK); }
static void then_clear_then_normal(void) {
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, 0);
  bm((uint8_t)(MCP_R_TXB0CTRL + 0x10), MCP_TXB_TXREQ, 0);
  wr(MCP_R_CANCTRL, MCP_MODE_NORMAL);
}
static void then_reset_then_normal(void) {
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_RESET);
  mcp_fake_cs_high();
  mcp_fake_advance_us(100);
  cnf(0x00, 0xF0, 0x86);
  wr(MCP_R_CANCTRL, MCP_MODE_NORMAL);
}

/* M4, C17 on silicon (2026-12-05): a mode request waits for the attempt on
 * the wire, acknowledged or not, and no longer; the buffers not yet sent
 * keep TXREQ. s10.0's literal reading (ALL_SENT) and NONE are knobs. */
static void case_mode_waits_for_tx(void) {
  uint64_t t;
  /* A frame on the wire, acknowledged: configuration only after it ends. */
  up(MCP_MODE_NORMAL);
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(20);
  t = mcp_fake_now_ns();
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL && mcp_fake_mode_pending() && mcp_fake_mode_waits() == 1,
        "on the wire: the request waits, counted");
  CHECK(mcp_fake_mode_request_ns() > t && mcp_fake_mode_request_ns() <= mcp_fake_now_ns(),
        "on the wire: the request's time recorded");
  {
    const uint64_t r = mcp_fake_mode_request_ns();
    mcp_fake_advance_us(5);
    bm(MCP_R_CANCTRL, MCP_MODE_MASK, MCP_MODE_CONFIG);
    CHECK(mcp_fake_mode_request_ns() == r && mcp_fake_mode_pending(),
          "on the wire: a write that keeps REQOP is not a new request");
  }
  mcp_fake_advance_us(ext8_us());
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && mcp_fake_delivered() == 1,
        "on the wire: the frame is sent, then configuration");
  CHECK(mcp_fake_mode_change_ns() == last_end_ns(), "on the wire: the change at the frame's end");

  /* One on the wire and two waiting (C17 ack, no ABAT): the change after
   * the first; the other two keep TXREQ (0x08), as on silicon. */
  config_with_txreq();
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && sent_order() == 2 && mcp_fake_mode_change_ns() == last_end_ns(),
        "three pending: the change once the frame on the wire ends");
  CHECK(txb(0) == 0x08 && txb(1) == 0x08 && txb(2) == 0x00,
        "three pending: TXB 08 08 00, the two not sent keep TXREQ");
  mcp_fake_advance_us(3 * ext8_us());
  CHECK(mcp_fake_delivered() == 1, "three pending: nothing sent in configuration mode");

  /* Nobody acknowledging, no ABAT (C17 noack, no ABAT): the attempt on the
   * wire ends with TXERR, the change follows before the retry. */
  up(MCP_MODE_NORMAL);
  mcp_fake_set_acknowledged(false);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(7);
  mcp_fake_advance_us(20);
  t = mcp_fake_now_ns();
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  mcp_fake_advance_us(ext8_us());
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && mcp_fake_mode_change_ns() - t < ext8_us() * 1000ull,
        "no ACK: configuration once the attempt on the wire ends, inside one frame");
  CHECK(txb(0) == 0x08 && txb(1) == 0x08 && txb(2) == 0x18,
        "no ACK: TXB 08 08 18, the attempted one TXREQ and TXERR");
  CHECK(mcp_fake_attempts_since(mcp_fake_mode_change_ns()) == 0 && mcp_fake_delivered() == 0,
        "no ACK: nothing on the wire after the change");

  /* Nobody acknowledging, ABAT first (C17 noack, ABAT): the two not sent
   * get ABTF, the attempt on the wire ends with TXERR, TXREQ clear. */
  up(MCP_MODE_NORMAL);
  mcp_fake_set_acknowledged(false);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(7);
  mcp_fake_advance_us(20);
  t = mcp_fake_now_ns();
  {
    const uint64_t r = mcp_fake_mode_request_ns();
    bm(MCP_R_CANCTRL, MCP_CANCTRL_ABAT, MCP_CANCTRL_ABAT);
    CHECK(mcp_fake_mode_request_ns() == r, "ABAT: a write that keeps REQOP is not a new request");
  }
  bm(MCP_R_CANCTRL, MCP_MODE_MASK, MCP_MODE_CONFIG);
  CHECK(mcp_fake_sending_buf() >= 0 && mcp_fake_mode() == MCP_MODE_NORMAL && mcp_fake_mode_pending(),
        "ABAT: the aborted attempt still on the wire holds the mode");
  mcp_fake_advance_us(ext8_us());
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && mcp_fake_mode_change_ns() - t <= mcp_fake_abort_bound_ns(),
        "ABAT: configuration once the attempt ends, inside the abort bound");
  CHECK(txb(0) == 0x40 && txb(1) == 0x40 && (txb(2) & (MCP_TXB_TXREQ | MCP_TXB_TXERR)) == MCP_TXB_TXERR,
        "ABAT: TXB 40 40, the attempted one TXERR with TXREQ clear");
  CHECK(txb(2) == 0x10, "ABAT: the attempted one 0x10, no ABTF (the fake's choice of C17's 0x10)");

  /* Acknowledged, ABAT first (C17 ack, ABAT): the frame on the wire completes. */
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(7);
  mcp_fake_advance_us(20);
  bm(MCP_R_CANCTRL, MCP_CANCTRL_ABAT, MCP_CANCTRL_ABAT);
  bm(MCP_R_CANCTRL, MCP_MODE_MASK, MCP_MODE_CONFIG);
  mcp_fake_advance_us(ext8_us());
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && txb(0) == 0x40 && txb(1) == 0x40 && txb(2) == 0x00 &&
            sent_order() == 2,
        "ABAT, acknowledged: TXB 40 40 00, the frame on the wire sent");

  /* Nothing pending: at once. */
  up(MCP_MODE_NORMAL);
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && mcp_fake_mode_waits() == 0, "nothing pending: at once, not counted");

  /* ALL_SENT (s10.0's literal reading): the change after all three; with
   * nobody acknowledging, never without ABAT. */
  up(MCP_MODE_NORMAL);
  mcp_fake_set_mode_wait(MCP_FAKE_MODE_WAIT_ALL_SENT);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(7);
  mcp_fake_advance_us(20);
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  mcp_fake_advance_us(2 * ext8_us());
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL, "ALL_SENT: still normal after two frames");
  mcp_fake_advance_us(2 * ext8_us());
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && sent_order() == 210 && mcp_fake_mode_change_ns() == last_end_ns(),
        "ALL_SENT: all three sent, then configuration");
  up(MCP_MODE_NORMAL);
  mcp_fake_set_mode_wait(MCP_FAKE_MODE_WAIT_ALL_SENT);
  mcp_fake_set_acknowledged(false);
  load(0, 0x100, 0, 8);
  rts(1);
  mcp_fake_advance_us(20);
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  mcp_fake_advance_us(100000);
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL && (st() & MCP_ST_TX0REQ),
        "ALL_SENT, no ACK: 100 ms on, still normal, still retrying");

  /* NONE: at once, the frame on the wire completes, the waiting TXREQ stays. */
  up(MCP_MODE_NORMAL);
  mcp_fake_set_mode_wait(MCP_FAKE_MODE_WAIT_NONE);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8);
  rts(3);
  mcp_fake_advance_us(20);
  wr(MCP_R_CANCTRL, MCP_MODE_CONFIG);
  CHECK(mcp_fake_mode() == MCP_MODE_CONFIG && mcp_fake_mode_waits() == 0, "NONE: at once");
  mcp_fake_advance_us(3 * ext8_us());
  CHECK(mcp_fake_delivered() == 1 && (st() & MCP_ST_TX0REQ), "NONE: the frame on the wire completes, TXREQ stays");

  /* Not measured, so not modelled: normal or loopback mode from
   * configuration with a TXREQ still set ends the test (exit 1). Clearing
   * the TXREQs, or the SPI reset M3 starts with, first is modelled. */
  CHECK(child_exit(then_normal) == 1, "unmodelled: normal mode with TXREQ set from config exits 1");
  CHECK(child_exit(then_loopback) == 1, "unmodelled: loopback mode with TXREQ set from config exits 1");
  CHECK(child_exit(then_clear_then_normal) == 0, "TXREQs cleared first: normal mode, no exit");
  CHECK(child_exit(then_reset_then_normal) == 0, "SPI reset first (M3): normal mode, no exit");
}

static void case_reset(void) {
  up(MCP_MODE_NORMAL);
  mcp_fake_set_reset_busy_ns(100000);
  mcp_fake_cs_low(); mcp_fake_transfer(MCP_OP_RESET); mcp_fake_cs_high();
  CHECK(mcp_fake_resets() == 1 && mcp_fake_mode() == MCP_MODE_CONFIG, "RESET: configuration mode");
  CHECK(rd(MCP_R_CNF2) == 0xFF || mcp_fake_spi_while_resetting() > 0, "RESET: a read in the wait does nothing");
  wr(MCP_R_CNF1, 0x33);
  CHECK(mcp_fake_spi_while_resetting() >= 6, "RESET: bytes in the oscillator wait counted");
  mcp_fake_advance_us(100);
  CHECK(rd(MCP_R_CNF1) == 0x00, "RESET: the write in the wait was lost");
  wr(MCP_R_CNF1, 0x33);
  CHECK(rd(MCP_R_CNF1) == 0x33, "RESET: after the wait, writes work");
}

static void case_abat(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8); load(1, 0x200, 1, 8); load(2, 0x300, 2, 8);
  rts(1);
  mcp_fake_advance_us(20);
  rts(6);
  {
    const uint64_t t0 = mcp_fake_now_ns();
    bm(MCP_R_CANCTRL, MCP_CANCTRL_ABAT, MCP_CANCTRL_ABAT);
    CHECK(mcp_fake_abat_set_ns() > t0 && mcp_fake_abat_set_ns() <= mcp_fake_now_ns(),
          "ABAT: its time recorded");
  }
  CHECK((st() & (MCP_ST_TX0REQ | MCP_ST_TX1REQ | MCP_ST_TX2REQ)) == 0, "ABAT: every TXREQ clear");
  CHECK(mcp_fake_abat_sets() == 1 && mcp_fake_abat_aborts() == 2, "ABAT: the two waiting aborted");
  CHECK((rd(MCP_R_TXB0CTRL + 0x10) & MCP_TXB_ABTF) && (rd(MCP_R_TXB0CTRL + 0x20) & MCP_TXB_ABTF),
        "ABAT: ABTF on the aborted buffers");
  CHECK(mcp_fake_mode() == MCP_MODE_NORMAL && mcp_fake_acknowledging(), "ABAT: mode kept, still acknowledging");
  mcp_fake_advance_us(2 * ext8_us());
  CHECK(sent_order() == 0 && mcp_fake_delivered() == 1, "ABAT: the frame on the wire completes, nothing else");
  rts(1);
  CHECK((st() & MCP_ST_TX0REQ) == 0 && mcp_fake_abat_aborts() == 3, "ABAT still set: a new request aborted at once");
  CHECK((rd(MCP_R_CANCTRL) & MCP_CANCTRL_ABAT) != 0, "ABAT reads back set");
  mcp_fake_cs_low(); mcp_fake_transfer(MCP_OP_RESET); mcp_fake_cs_high();
  CHECK((rd(MCP_R_CANCTRL) & MCP_CANCTRL_ABAT) == 0, "RESET clears ABAT");

  up(MCP_MODE_NORMAL);
  mcp_fake_set_acknowledged(false);
  load(0, 0x100, 0, 8);
  rts(1);
  mcp_fake_advance_us(1000);
  bm(MCP_R_CANCTRL, MCP_CANCTRL_ABAT, MCP_CANCTRL_ABAT);
  {
    const uint64_t t = mcp_fake_now_ns() + mcp_fake_abort_bound_ns();
    mcp_fake_advance_us(400);
    CHECK(mcp_fake_attempts_since(t) == 0 && (st() & MCP_ST_TX0REQ) == 0,
          "ABAT with nobody acknowledging: the retries end with the attempt on the wire");
  }
}

static void case_cut(void) {
  up(MCP_MODE_NORMAL);
  load(0, 0x100, 0, 8);
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_BIT_MODIFY);
  mcp_fake_transfer(MCP_R_TXB0CTRL);
  mcp_fake_transfer(MCP_TXB_TXREQ);
  mcp_fake_transfer_bits(MCP_TXB_TXREQ, 5);
  mcp_fake_cs_high();
  CHECK((st() & MCP_ST_TX0REQ) == 0 && mcp_fake_cut_instructions() == 1,
        "a BIT MODIFY cut in its last byte does nothing, and is counted");
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_WRITE);
  mcp_fake_transfer(MCP_R_CANINTE);
  mcp_fake_transfer(0x03);
  mcp_fake_transfer_bits(0xFF, 7);
  mcp_fake_cs_high();
  CHECK(rd(MCP_R_CANINTE) == 0x03 && rd(MCP_R_CANINTF) == 0x00 && mcp_fake_cut_instructions() == 2,
        "a WRITE cut in its second data byte keeps the first (p65 s12.5)");
  bm(MCP_R_TXB0CTRL, MCP_TXB_TXREQ, MCP_TXB_TXREQ);
  CHECK((st() & MCP_ST_TX0REQ) != 0 && mcp_fake_cut_instructions() == 2, "a whole BIT MODIFY works, not counted");
  mcp_fake_cs_low();
  mcp_fake_transfer_bits(MCP_OP_RESET, 6);
  mcp_fake_cs_high();
  CHECK(mcp_fake_resets() == 0 && mcp_fake_cut_instructions() == 3, "a RESET cut in its byte does nothing");
}

static void case_bitbang(void) {
  uint8_t v = 0;
  int i;
  const uint8_t bytes[2] = {MCP_OP_READ, MCP_R_CANSTAT};
  int b;
  up(MCP_MODE_LISTEN);
  mcp_fake_cs_low();
  for (b = 0; b < 2; b++)
    for (i = 7; i >= 0; i--) {
      mcp_fake_sck_rise((bytes[b] >> i) & 1);
      mcp_fake_sck_fall();
    }
  for (i = 0; i < 8; i++) {
    v = (uint8_t)((v << 1) | (uint8_t)mcp_fake_miso());
    mcp_fake_sck_rise(0);
    mcp_fake_sck_fall();
  }
  mcp_fake_cs_high();
  CHECK(v == MCP_MODE_LISTEN, "edge by edge: READ CANSTAT gives listen-only (60h)");
  CHECK(mcp_fake_cut_instructions() == 0, "and is not cut");
  mcp_fake_cs_low();
  CHECK(mcp_fake_miso() == 0, "MISO 0 for the instruction byte");
  mcp_fake_cs_high();
  CHECK(mcp_fake_miso() == 1, "MISO reads 1 with CS high");
}

static void case_rx_status(void) {
  mcp_fake_frame_t f = ext8(0x100, 0);
  uint8_t v;
  up(MCP_MODE_NORMAL);
  f.rtr = true;
  mcp_fake_deliver(&f);
  mcp_fake_cs_low();
  mcp_fake_transfer(MCP_OP_RX_STATUS);
  v = mcp_fake_transfer(0);
  mcp_fake_cs_high();
  CHECK(v == 0x58, "RX STATUS: RXB0, extended remote (58h)");
}

static void case_foreign(void) {
  up(MCP_MODE_NORMAL);
  mcp_fake_set_foreign_traffic(2000, 1, 8);  /* the first one 500 us on */
  mcp_fake_advance_us(510);
  CHECK(mcp_fake_foreign_frames() == 1, "a foreign frame on the wire");
  load(0, 0x111, 1, 8);
  rts(1);
  mcp_fake_advance_us(5000);
  CHECK(mcp_fake_foreign_frames() > 1 && mcp_fake_delivered() == 1, "foreign frames run; ours still goes");
  CHECK(mcp_fake_wire(0)->start_ns > 700000, "ours starts only after the foreign frame ends");
}

static void case_table(void) {
  int n = 0, i;
  bool has_nm = false;
  const mcp_fake_assumption_t *a = mcp_fake_assumptions(&n);
  for (i = 0; i < n; i++)
    if (a[i].status == MCP_FAKE_NOT_MODELLED) has_nm = true;
  CHECK(n > 20 && has_nm, "the table names its gaps");
  printf("\nWhat this model rests on, other than the datasheet and the bench:\n");
  for (i = 0; i < n; i++) {
    if (a[i].status == MCP_FAKE_DATASHEET || a[i].status == MCP_FAKE_MEASURED) continue;
    printf("  [%-12s] %s (%s)\n", mcp_fake_status_name(a[i].status), a[i].what, a[i].cite);
  }
}

typedef void (*case_fn)(void);
static const struct { const char *name; case_fn fn; } k_cases[] = {
    {"register_file", case_register_file}, {"cnf", case_cnf}, {"rate_mismatch", case_rate_mismatch},
    {"tx_engine", case_tx_engine}, {"tiebreak", case_tiebreak}, {"txp", case_txp},
    {"same_id", case_same_id}, {"requests_above", case_requests_above}, {"abort_on_wire", case_abort_on_wire},
    {"abort_waiting", case_abort_waiting}, {"no_ack", case_no_ack}, {"receive_errors", case_receive_errors},{"bus_off", case_bus_off},
    {"abort_bound", case_abort_bound}, {"unexplained", case_unexplained}, {"spi_time", case_spi_time},
    {"frame_bits", case_frame_bits}, {"stamp", case_stamp}, {"reselect", case_reselect},
    {"int", case_int}, {"reload", case_reload}, {"load_d0", case_load_d0}, {"rx", case_rx},
    {"overflow_knobs", case_overflow_knobs}, {"hooks", case_hooks}, {"modes", case_modes},
    {"mode_waits_for_tx", case_mode_waits_for_tx},
    {"reset", case_reset}, {"abat", case_abat}, {"cut", case_cut}, {"bitbang", case_bitbang},
    {"rx_status", case_rx_status}, {"foreign", case_foreign}, {"table", case_table},
};

int main(void) {
  unsigned i;
  for (i = 0; i < sizeof k_cases / sizeof k_cases[0]; i++) {
    printf("-- %s\n", k_cases[i].name);
    k_cases[i].fn();
  }
  if (g_fail) {
    printf("\ntest_mcp2515_fake: %d of %d checks FAILED\n", g_fail, g_checks);
    return 1;
  }
  printf("\ntest_mcp2515_fake: all %d checks OK (%u cases)\n", g_checks,
         (unsigned)(sizeof k_cases / sizeof k_cases[0]));
  return 0;
}
