/* The MCP2515 model (mcp2515_fake.h). Each behaviour that is not DATASHEET
 * is named in the table at the end, so a test can print what its result
 * rests on. */
#include "mcp2515_fake.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WIRE_CAP 65536
#define TAKEN_CAP 65536

typedef struct {
  bool sending;              /* this buffer's frame is on the wire */
  uint64_t start_ns;
  uint64_t done_ns;
  mcp_fake_frame_t on_wire;  /* the snapshot at SOF */
  bool abort_requested;      /* TXREQ cleared while on the wire */
  uint32_t req_order;        /* order its TXREQ was set, for the tie-break */
  bool unexplained_next;
} txb_t;

static struct {
  /* clock and wiring */
  uint64_t t_ns;
  uint32_t spi_hz;
  uint32_t seg_bitrate;
  bool acked;
  bool bus_errors_on;

  uint8_t regs[0x80];
  txb_t tx[3];
  uint32_t req_counter;
  uint16_t tec;
  uint64_t bus_off_recover_ns;

  /* knobs */
  mcp_fake_tiebreak_t tiebreak;
  bool abort_worst_case;
  mcp_fake_reload_t reload_mode;
  mcp_fake_overflow_t ovf_mode;
  uint64_t reset_busy_ns;
  uint64_t mode_delay_ns;
  uint8_t refuse_modes;
  mcp_fake_mode_wait_t mode_wait;

  /* mode request in flight */
  bool mode_pending;
  uint8_t mode_req;
  uint64_t mode_at_ns;

  /* the oscillator wait after a RESET */
  uint64_t busy_until_ns;

  /* SPI, bit level */
  bool cs;
  uint8_t resp;              /* the byte being shifted out */
  uint8_t out_idx;           /* bit of resp on MISO */
  uint8_t in_shift;
  uint8_t nin;               /* bits of the current byte sampled */
  uint32_t nbytes;           /* complete bytes in this instruction */
  uint8_t op;
  int phase;
  uint8_t addr;
  uint8_t mask;
  uint8_t rx_which;
  uint8_t rx_bytes;
  bool reload_counted;       /* this instruction's reload while sending counted */
  bool ignore_instr;         /* the opcode came while busy after RESET */

  /* receive */
  mcp_fake_frame_t mab;
  bool mab_held;
  uint32_t mab_seq;
  uint32_t store_counter;
  uint32_t rx_seq[2];
  mcp_fake_frame_t pend[2];
  bool pend_armed[2];
  bool pend_fired[2];
  bool pend_other_full[2];
  uint32_t pend_seq[2];
  uint32_t fire_seq;
  mcp_fake_frame_t mid;
  uint8_t mid_buf;
  bool mid_armed;
  bool mid_fired;
  bool mid_other_before;
  bool mid_other_after;
  mcp_fake_frame_t after0;
  uint64_t after0_ns;
  bool after0_armed;
  bool after0_scheduled;
  uint64_t after0_at_ns;
  bool after0_fired;

  /* foreign traffic */
  uint32_t foreign_fps;
  uint32_t foreign_burst;
  uint8_t foreign_dlc;
  uint32_t foreign_left;
  uint64_t foreign_next_ns;
  uint64_t foreign_busy_ns;
  bool foreign_busy_pending;
  uint64_t foreign_burst_start;
  uint32_t foreign_count;

  /* counts */
  uint32_t cut_instructions;
  uint32_t spi_while_resetting;
  uint32_t resets;
  uint32_t spi_bytes;
  uint32_t rate_mismatches;
  uint32_t same_id_coresident;
  uint32_t requests_above_pending;
  uint8_t rts_together;          /* the buffers one RTS is requesting now */
  uint32_t txp_unequal;
  uint32_t reloads_while_sending;
  uint32_t tx_writes_while_pending;
  uint32_t rx_overflow_events;
  uint32_t rx_lost;
  uint32_t rx_held_stored;
  uint32_t rx_reads;
  uint32_t taken_n;
  uint32_t taken[TAKEN_CAP];
  uint32_t bus_off_entries;
  uint32_t abat_sets;
  uint32_t abat_aborts;
  uint32_t mode_waits;
  uint64_t abat_ns;
  uint64_t mode_req_ns;
  uint64_t mode_done_ns;
  uint32_t tx_requests;
  uint32_t rx_errors_injected;
  size_t wire_n;
  uint32_t wire_dropped;
  mcp_fake_wire_t wire[WIRE_CAP];
} g;

/* ---- helpers ----------------------------------------------------------- */

static uint8_t mode_now(void) { return (uint8_t)(g.regs[MCP_R_CANSTAT] & MCP_MODE_MASK); }
static bool tx_req(int n) { return (g.regs[MCP_R_TXB0CTRL + n * 0x10] & MCP_TXB_TXREQ) != 0; }

/* What a mode request waits for (mcp_fake_set_mode_wait()). ATTEMPT, C17 on
 * silicon: the attempt on the wire (an aborted or unacknowledged attempt
 * counts until it ends). ALL_SENT, s10.0's literal reading: also every
 * TXREQ set. */
static bool mode_blocked(void) {
  int n;
  if (g.mode_wait == MCP_FAKE_MODE_WAIT_NONE) return false;
  for (n = 0; n < 3; n++)
    if (g.tx[n].sending || (g.mode_wait == MCP_FAKE_MODE_WAIT_ALL_SENT && tx_req(n))) return true;
  return false;
}

static bool mode_transmits(uint8_t m) { return m == MCP_MODE_NORMAL || m == MCP_MODE_LOOPBACK; }

/* A state no measurement covers: the test fails, the fake does not guess. */
static void unmodelled(const char *what) {
  printf("  FAIL mcp2515 fake: unmodelled: %s\n", what);
  fflush(stdout);
  exit(1);
}

uint32_t mcp_fake_can_frame_bits(const mcp_fake_frame_t *f) {
  uint8_t bits[256];
  uint32_t n = 0, i;
  int b;
  const uint32_t len = f->rtr ? 0 : (f->len > 8 ? 8 : f->len);
  uint16_t crc = 0;
  uint32_t stuffed = 0, run = 1;
  bits[n++] = 0;  /* SOF */
  if (!f->ext) {
    for (b = 10; b >= 0; b--) bits[n++] = (uint8_t)((f->id >> b) & 1);
    bits[n++] = (uint8_t)(f->rtr ? 1 : 0);
    bits[n++] = 0;  /* IDE */
    bits[n++] = 0;  /* r0 */
  } else {
    for (b = 28; b >= 18; b--) bits[n++] = (uint8_t)((f->id >> b) & 1);
    bits[n++] = 1;  /* SRR */
    bits[n++] = 1;  /* IDE */
    for (b = 17; b >= 0; b--) bits[n++] = (uint8_t)((f->id >> b) & 1);
    bits[n++] = (uint8_t)(f->rtr ? 1 : 0);
    bits[n++] = 0;  /* r1 */
    bits[n++] = 0;  /* r0 */
  }
  for (b = 3; b >= 0; b--) bits[n++] = (uint8_t)((len >> b) & 1);
  for (i = 0; i < len; i++)
    for (b = 7; b >= 0; b--) bits[n++] = (uint8_t)((f->data[i] >> b) & 1);
  for (i = 0; i < n; i++) {
    const uint8_t inv = (uint8_t)(bits[i] ^ ((crc >> 14) & 1));
    crc = (uint16_t)((crc << 1) & 0x7FFF);
    if (inv) crc ^= 0x4599;
  }
  for (b = 14; b >= 0; b--) bits[n++] = (uint8_t)((crc >> b) & 1);
  for (i = 1; i < n; i++) {
    if (bits[i] == bits[i - 1]) {
      if (++run == 5) { stuffed++; run = 1; }
    } else {
      run = 1;
    }
  }
  return n + stuffed + 13;  /* CRC delimiter, ACK slot and delimiter, EOF 7, IFS 3 */
}

uint32_t mcp_fake_frame_bits(const mcp_fake_frame_t *f) { return mcp_fake_can_frame_bits(f); }
uint64_t mcp_fake_frame_time_ns(const mcp_fake_frame_t *f) {
  return (uint64_t)mcp_fake_can_frame_bits(f) * 1000000000ull / g.seg_bitrate;
}
uint64_t mcp_fake_abort_bound_ns(void) {
  return (uint64_t)MCP_FAKE_MAX_FRAME_BITS * 1000000000ull / g.seg_bitrate;
}
uint64_t mcp_fake_bus_off_recovery_ns(void) {
  return (uint64_t)MCP_FAKE_BUS_OFF_RECOVERY_BITS * 1000000000ull / g.seg_bitrate;
}

/* p63 Table 11-1, the shaded cells (the interposer's model). */
bool mcp_fake_is_bit_modifiable(uint8_t a) {
  switch (a) {
    case MCP_R_BFPCTRL: case MCP_R_TXRTSCTRL:
    case MCP_R_CNF1: case MCP_R_CNF2: case MCP_R_CNF3:
    case MCP_R_CANINTE: case MCP_R_CANINTF: case MCP_R_EFLG:
    case MCP_R_TXB0CTRL: case MCP_R_TXB0CTRL + 0x10: case MCP_R_TXB0CTRL + 0x20:
    case MCP_R_RXB0CTRL: case MCP_R_RXB1CTRL:
      return true;
    default:
      return (a & 0x0F) == 0x0F;  /* CANCTRL and its mirrors */
  }
}

/* CNF1-3 with a 16 MHz crystal (section 5): TQ = 2 (BRP + 1) / Fosc; a bit
 * is SyncSeg 1 + PropSeg (PRSEG + 1) + PS1 (PHSEG1 + 1) + PS2, where PS2 is
 * PHSEG2 + 1 with BTLMODE set, and the greater of PS1 and 2 without. */
uint32_t mcp_fake_cnf_bitrate(void) {
  const uint32_t brp = g.regs[MCP_R_CNF1] & 0x3Fu;
  const uint32_t prseg = g.regs[MCP_R_CNF2] & 0x07u;
  const uint32_t ps1 = ((g.regs[MCP_R_CNF2] >> 3) & 0x07u) + 1u;
  uint32_t ps2, tq_per_bit, div;
  if (g.regs[MCP_R_CNF2] & 0x80) {
    ps2 = (g.regs[MCP_R_CNF3] & 0x07u) + 1u;
  } else {
    ps2 = ps1 > 2u ? ps1 : 2u;
  }
  tq_per_bit = 1u + prseg + 1u + ps1 + ps2;
  div = 2u * (brp + 1u) * tq_per_bit;
  if (MCP_FAKE_XTAL_HZ % div) return 0;
  return MCP_FAKE_XTAL_HZ / div;
}

static bool rate_ok(void) { return mcp_fake_cnf_bitrate() == g.seg_bitrate; }

static mcp_fake_frame_t decode_tx(int n) {
  const uint8_t *r = &g.regs[MCP_R_TXB0CTRL + n * 0x10 + 1];
  mcp_fake_frame_t f;
  uint8_t i;
  memset(&f, 0, sizeof f);
  f.ext = (r[1] & 0x08) != 0;
  if (f.ext) {
    f.id = ((uint32_t)r[0] << 21) | ((uint32_t)(r[1] & 0xE0) << 13) |
           ((uint32_t)(r[1] & 0x03) << 16) | ((uint32_t)r[2] << 8) | r[3];
  } else {
    f.id = ((uint32_t)r[0] << 3) | (uint32_t)(r[1] >> 5);
  }
  f.rtr = (r[4] & 0x40) != 0;
  f.len = (uint8_t)(r[4] & 0x0F);
  if (f.len > 8) f.len = 8;
  for (i = 0; i < 8; i++) f.data[i] = r[5 + i];
  return f;
}

static mcp_fake_wire_t *log_wire(int n, uint64_t start, const mcp_fake_frame_t *f,
                                 mcp_fake_tx_outcome_t o, bool final_attempt) {
  mcp_fake_wire_t *w;
  if (g.wire_n >= WIRE_CAP) { g.wire_dropped++; return NULL; }
  w = &g.wire[g.wire_n++];
  w->start_ns = start;
  w->end_ns = g.t_ns;
  w->buffer = (uint8_t)n;
  w->frame = *f;
  w->outcome = o;
  w->final_attempt = final_attempt;
  w->error_passive = false;
  return w;
}

static void eflg_set(uint8_t e) {
  if (e != g.regs[MCP_R_EFLG]) g.regs[MCP_R_CANINTF] |= MCP_INTF_ERRIF;
  g.regs[MCP_R_EFLG] = e;
}

/* EWARN, TXWAR, TXEP, RXEP follow the counters (p47 s6.7, p48 Figure 6-1;
 * TXWAR silicon, the interposer's C9). */
static void refresh_error_flags(void) {
  uint8_t e = (uint8_t)(g.regs[MCP_R_EFLG] &
                        ~(MCP_EFLG_EWARN | MCP_EFLG_TXEP | MCP_EFLG_RXEP | MCP_EFLG_TXWAR |
                          MCP_EFLG_RXWAR));
  const uint8_t tec = g.regs[MCP_R_TEC], rec = g.regs[MCP_R_REC];
  if (tec >= 96 || rec >= 96) e |= MCP_EFLG_EWARN;
  if (tec >= 96) e |= MCP_EFLG_TXWAR;
  if (rec >= 96) e |= MCP_EFLG_RXWAR;
  if (tec >= 128) e |= MCP_EFLG_TXEP;
  if (rec >= 128) e |= MCP_EFLG_RXEP;
  eflg_set(e);
}

static void tec_set(uint16_t v) {
  g.tec = v;
  g.regs[MCP_R_TEC] = (uint8_t)(v > 255 ? 255 : v);
}

static void store_rx(int n, const mcp_fake_frame_t *f, uint32_t seq) {
  uint8_t *r = &g.regs[n ? 0x71 : 0x61];
  uint8_t i;
  memset(r, 0, 13);
  if (f->ext) {
    r[0] = (uint8_t)(f->id >> 21);
    r[1] = (uint8_t)(((f->id >> 13) & 0xE0) | 0x08 | ((f->id >> 16) & 0x03));
    r[2] = (uint8_t)(f->id >> 8);
    r[3] = (uint8_t)f->id;
    r[4] = (uint8_t)((f->len & 0x0F) | (f->rtr ? 0x40 : 0x00));
  } else {
    r[0] = (uint8_t)(f->id >> 3);
    r[1] = (uint8_t)(((f->id & 0x07) << 5) | (f->rtr ? 0x10 : 0));
    r[4] = (uint8_t)(f->len & 0x0F);
  }
  for (i = 0; i < f->len && i < 8; i++) r[5 + i] = f->data[i];
  g.rx_seq[n] = seq;
  g.regs[MCP_R_CANINTF] |= (uint8_t)(n ? MCP_INTF_RX1IF : MCP_INTF_RX0IF);
}

bool mcp_fake_rx_full(int n) {
  return (g.regs[MCP_R_CANINTF] & (n & 1 ? MCP_INTF_RX1IF : MCP_INTF_RX0IF)) != 0;
}

/* A frame reaches the receive logic (from the segment, or by loopback). */
static void rx_frame(const mcp_fake_frame_t *f, uint32_t seq) {
  if (!mcp_fake_rx_full(0)) { store_rx(0, f, seq); return; }
  if (!(g.regs[MCP_R_RXB0CTRL] & MCP_RXB0_BUKT)) {
    g.rx_overflow_events++;
    g.rx_lost++;
    g.regs[MCP_R_EFLG] |= MCP_EFLG_RX0OVR;
    g.regs[MCP_R_CANINTF] |= MCP_INTF_ERRIF;
    return;
  }
  if (!mcp_fake_rx_full(1)) { store_rx(1, f, seq); return; }
  g.rx_overflow_events++;
  g.regs[MCP_R_CANINTF] |= MCP_INTF_ERRIF;
  switch (g.ovf_mode) {
    case MCP_FAKE_OVF_LOSE:
      g.regs[MCP_R_EFLG] |= MCP_EFLG_RX1OVR;
      g.rx_lost++;
      break;
    case MCP_FAKE_OVF_KEEP_OLDEST:
      g.regs[MCP_R_EFLG] |= MCP_EFLG_RX0OVR;
      if (g.mab_held) { g.rx_lost++; break; }
      g.mab = *f; g.mab_seq = seq; g.mab_held = true;
      break;
    case MCP_FAKE_OVF_KEEP_NEWEST:
    default:
      g.regs[MCP_R_EFLG] |= MCP_EFLG_RX0OVR;
      if (g.mab_held) g.rx_lost++;
      g.mab = *f; g.mab_seq = seq; g.mab_held = true;
      break;
  }
}

static void segment_frame(const mcp_fake_frame_t *f) {
  const uint8_t m = mode_now();
  if (g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) return;
  if (m != MCP_MODE_NORMAL && m != MCP_MODE_LISTEN) return;
  if (!rate_ok()) { g.rate_mismatches++; return; }
  rx_frame(f, ++g.store_counter);
}

void mcp_fake_deliver(const mcp_fake_frame_t *f) { segment_frame(f); }

/* After anything that can clear RXnIF: a buffer whose flag went 1 -> 0 is
 * free from this instant (p23 s4.1.3). */
static void rx_flags_changed(uint8_t before) {
  int n;
  for (n = 0; n < 2; n++) {
    const uint8_t bit = (uint8_t)(n ? MCP_INTF_RX1IF : MCP_INTF_RX0IF);
    if ((before & bit) && !(g.regs[MCP_R_CANINTF] & bit) && g.taken_n < TAKEN_CAP)
      g.taken[g.taken_n] = g.rx_seq[n], g.taken_n++;
  }
  for (n = 0; n < 2; n++) {
    const uint8_t bit = (uint8_t)(n ? MCP_INTF_RX1IF : MCP_INTF_RX0IF);
    if (!(before & bit) || (g.regs[MCP_R_CANINTF] & bit) || !g.pend_armed[n]) continue;
    g.pend_armed[n] = false;
    g.pend_fired[n] = true;
    g.pend_other_full[n] = mcp_fake_rx_full(1 - n);
    g.pend_seq[n] = ++g.fire_seq;
    segment_frame(&g.pend[n]);
  }
  for (n = 0; n < 2 && g.mab_held; n++) {
    const uint8_t bit = (uint8_t)(n ? MCP_INTF_RX1IF : MCP_INTF_RX0IF);
    if (!(before & bit) || (g.regs[MCP_R_CANINTF] & bit)) continue;
    g.mab_held = false;
    g.rx_held_stored++;
    store_rx(n, &g.mab, g.mab_seq);
  }
}

static void enter_bus_off(void) {
  int n;
  if (g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) return;
  eflg_set((uint8_t)(g.regs[MCP_R_EFLG] | MCP_EFLG_TXBO));
  g.bus_off_entries++;
  g.bus_off_recover_ns = g.t_ns + mcp_fake_bus_off_recovery_ns();
  for (n = 0; n < 3; n++) g.tx[n].sending = false;
}

static void recover_from_bus_off(void) {
  if (!(g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO)) return;
  g.regs[MCP_R_EFLG] = (uint8_t)(g.regs[MCP_R_EFLG] & ~MCP_EFLG_TXBO);
  tec_set(0);
  g.regs[MCP_R_REC] = 0;
  refresh_error_flags();
}

/* Another node's frame, requested at foreign_next_ns. It wins arbitration
 * against ours (identifier 010h), but waits for a frame already on the
 * wire. A burst's frames follow each other back to back. */
static void foreign_event(void) {
  mcp_fake_frame_t f;
  int n;
  for (n = 0; n < 3; n++)
    if (g.tx[n].sending) { g.foreign_next_ns = g.tx[n].done_ns; return; }
  memset(&f, 0, sizeof f);
  f.id = 0x010;
  f.len = g.foreign_dlc;
  memset(f.data, 0x5A, 8);
  g.foreign_busy_ns = g.t_ns + mcp_fake_frame_time_ns(&f);
  g.foreign_busy_pending = true;
  g.foreign_count++;
  if (--g.foreign_left > 0) {
    g.foreign_next_ns = g.foreign_busy_ns;
  } else {
    g.foreign_burst_start += (uint64_t)g.foreign_burst * 1000000000ull / g.foreign_fps;
    g.foreign_next_ns = g.foreign_burst_start;
    g.foreign_left = g.foreign_burst;
  }
}

static void start_if_idle(void) {
  const uint8_t m = mode_now();
  int n, best = -1;
  uint8_t best_p = 0, first_p = 0;
  bool any = false, unequal = false;
  if (m != MCP_MODE_NORMAL && m != MCP_MODE_LOOPBACK) return;
  if (m == MCP_MODE_NORMAL && g.t_ns < g.foreign_busy_ns) return;
  if (m == MCP_MODE_NORMAL && g.foreign_fps && g.foreign_next_ns <= g.t_ns) return;
  if (g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) return;
  for (n = 0; n < 3; n++)
    if (g.tx[n].sending) return;
  for (n = 0; n < 3; n++) {
    uint8_t p;
    bool better;
    if (!tx_req(n)) continue;
    p = (uint8_t)(g.regs[MCP_R_TXB0CTRL + n * 0x10] & MCP_TXB_TXP_MASK);
    if (!any) first_p = p;
    else if (p != first_p) unequal = true;
    any = true;
    if (best < 0) { best = n; best_p = p; continue; }
    if (p != best_p) {
      better = p > best_p;
    } else {
      switch (g.tiebreak) {
        case MCP_FAKE_TIE_LOWEST: better = false; break;  /* n ascends */
        case MCP_FAKE_TIE_OLDEST: better = g.tx[n].req_order < g.tx[best].req_order; break;
        case MCP_FAKE_TIE_NEWEST: better = g.tx[n].req_order > g.tx[best].req_order; break;
        case MCP_FAKE_TIE_HIGHEST:
        default: better = true; break;
      }
    }
    if (better) { best = n; best_p = p; }
  }
  if (best < 0) return;
  if (unequal) g.txp_unequal++;
  g.tx[best].sending = true;
  g.tx[best].abort_requested = false;
  g.tx[best].on_wire = decode_tx(best);
  g.tx[best].start_ns = g.t_ns;
  g.tx[best].done_ns = g.t_ns + mcp_fake_frame_time_ns(&g.tx[best].on_wire);
}

static void free_buffer(int n, uint8_t set_ctrl) {
  const uint8_t c = (uint8_t)(MCP_R_TXB0CTRL + n * 0x10);
  g.regs[c] = (uint8_t)((g.regs[c] & ~MCP_TXB_TXREQ) | set_ctrl);
}

static void complete_tx(int n) {
  txb_t *b = &g.tx[n];
  const uint8_t c = (uint8_t)(MCP_R_TXB0CTRL + n * 0x10);
  const bool loop = mode_now() == MCP_MODE_LOOPBACK;
  const bool was_passive = g.tec >= 128;  /* before this attempt's count */
  mcp_fake_wire_t *w;
  b->sending = false;

  if (!loop && (g.bus_errors_on || !rate_ok())) {
    if (!rate_ok()) g.rate_mismatches++;
    g.regs[c] |= MCP_TXB_TXERR;
    g.regs[MCP_R_CANINTF] |= MCP_INTF_MERRF;
    tec_set((uint16_t)(g.tec + 8));
    refresh_error_flags();
    if (g.tec > 255) {
      enter_bus_off();
      free_buffer(n, 0);
      log_wire(n, b->start_ns, &b->on_wire, MCP_FAKE_TX_BUS_ERROR, true);
      return;
    }
    if (b->abort_requested) {
      free_buffer(n, 0);
      log_wire(n, b->start_ns, &b->on_wire, MCP_FAKE_TX_BUS_ERROR, true);
      return;
    }
    log_wire(n, b->start_ns, &b->on_wire, MCP_FAKE_TX_BUS_ERROR, false);
    return;
  }

  if (loop || g.acked) {
    if (b->unexplained_next) {
      b->unexplained_next = false;
      free_buffer(n, 0);
      log_wire(n, b->start_ns, &b->on_wire, MCP_FAKE_TX_UNEXPLAINED, true);
      return;
    }
    free_buffer(n, 0);
    g.regs[MCP_R_CANINTF] |= (uint8_t)(MCP_INTF_TX0IF << n);
    if (!loop && g.tec > 0) tec_set((uint16_t)(g.tec - 1));
    refresh_error_flags();
    log_wire(n, b->start_ns, &b->on_wire, loop ? MCP_FAKE_TX_LOOPBACK : MCP_FAKE_TX_SENT, true);
    if (loop) rx_frame(&b->on_wire, ++g.store_counter);
    return;
  }

  /* No acknowledgement (p47 s6.2): error frame, repeated. TEC stops at 128
   * (DEFERRED: the ISO exception for an error-passive transmitter). The
   * error flag is passive if TEC was 128 or more before this failure. */
  g.regs[c] |= MCP_TXB_TXERR;
  g.regs[MCP_R_CANINTF] |= MCP_INTF_MERRF;
  tec_set((uint16_t)(g.tec + 8));
  if (g.tec >= 128) tec_set(128);
  refresh_error_flags();
  if (b->abort_requested) free_buffer(n, 0);
  w = log_wire(n, b->start_ns, &b->on_wire, MCP_FAKE_TX_NO_ACK, b->abort_requested);
  if (w) w->error_passive = was_passive;
}

static void apply_mode(uint8_t m) {
  int n;
  g.mode_pending = false;
  if (g.refuse_modes & (1u << (m >> 5))) return;
  if (mode_transmits(m) && !mode_transmits(mode_now()))
    for (n = 0; n < 3; n++)
      if (tx_req(n))
        unmodelled("normal or loopback mode entered while a TXREQ set in a mode that does not "
                   "transmit is still set (not measured; M3 resets the chip first)");
  g.regs[MCP_R_CANSTAT] = (uint8_t)((g.regs[MCP_R_CANSTAT] & ~MCP_MODE_MASK) | m);
  g.mode_done_ns = g.t_ns;
}

/* Every timed event up to `target`, in order. */
static void run_to(uint64_t target) {
  for (;;) {
    int n, next = -1;
    uint64_t when = 0;
    int kind = 0;  /* 1 tx, 2 recovery, 3 mode, 4 scheduled delivery, 5 foreign, 6 foreign end */
    for (n = 0; n < 3; n++) {
      if (!g.tx[n].sending) continue;
      if (kind == 0 || g.tx[n].done_ns < when) { kind = 1; next = n; when = g.tx[n].done_ns; }
    }
    if ((g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) && (kind == 0 || g.bus_off_recover_ns <= when)) {
      kind = 2; when = g.bus_off_recover_ns;
    }
    if (g.mode_pending && !mode_blocked()) {
      const uint64_t at = g.mode_at_ns > g.t_ns ? g.mode_at_ns : g.t_ns;
      if (kind == 0 || at <= when) { kind = 3; when = at; }
    }
    if (g.after0_scheduled && (kind == 0 || g.after0_at_ns <= when)) { kind = 4; when = g.after0_at_ns; }
    if (g.foreign_busy_pending && (kind == 0 || g.foreign_busy_ns <= when)) { kind = 6; when = g.foreign_busy_ns; }
    /* A foreign request at the same time as our completion comes after it
     * (it waits for the wire), and before any start of ours. */
    if (g.foreign_fps && (kind == 0 || g.foreign_next_ns < when)) { kind = 5; when = g.foreign_next_ns; }
    if (kind == 0 || when > target) break;
    if (when > g.t_ns) g.t_ns = when;
    switch (kind) {
      case 1: complete_tx(next); break;
      case 2: recover_from_bus_off(); break;
      case 3: apply_mode(g.mode_req); break;
      case 5: foreign_event(); break;
      case 6: g.foreign_busy_pending = false; break;
      default:
        g.after0_scheduled = false;
        g.after0_fired = true;
        segment_frame(&g.after0);
        break;
    }
    /* A mode request no longer held takes effect before the next attempt
     * starts: an unacknowledged frame's retry does not hold it (C17). */
    if (g.mode_pending && !mode_blocked() && g.mode_at_ns <= g.t_ns) apply_mode(g.mode_req);
    start_if_idle();
  }
  if (target > g.t_ns) g.t_ns = target;
  start_if_idle();
}

void mcp_fake_advance_ns(uint64_t ns) { run_to(g.t_ns + ns); }
void mcp_fake_advance_us(uint64_t us) { run_to(g.t_ns + us * 1000ull); }
uint64_t mcp_fake_now_ns(void) { return g.t_ns; }
uint64_t mcp_fake_now_us(void) { return g.t_ns / 1000ull; }

/* ---- the register file ------------------------------------------------- */

static uint8_t read_reg(uint8_t a) {
  a &= 0x7F;
  if ((a & 0x0F) == 0x0E) return g.regs[MCP_R_CANSTAT];
  if ((a & 0x0F) == 0x0F) return g.regs[MCP_R_CANCTRL];
  return g.regs[a];
}

static void abort_waiting(int n, bool by_abat) {
  const uint8_t c = (uint8_t)(MCP_R_TXB0CTRL + n * 0x10);
  mcp_fake_frame_t f = decode_tx(n);
  g.regs[c] = (uint8_t)((g.regs[c] & ~MCP_TXB_TXREQ) | MCP_TXB_ABTF);
  log_wire(n, g.t_ns, &f, MCP_FAKE_TX_ABORTED_WAITING, true);
  if (by_abat) g.abat_aborts++;
}

static void abort_sending(int n) {
  txb_t *b = &g.tx[n];
  const uint64_t latest = g.t_ns + mcp_fake_abort_bound_ns() - 1;
  b->abort_requested = true;
  if (g.abort_worst_case && b->done_ns < latest) b->done_ns = latest;
}

/* TXREQ 0 -> 1 on buffer n (by WRITE, BIT MODIFY or RTS). */
static void request(int n) {
  const uint8_t c = (uint8_t)(MCP_R_TXB0CTRL + n * 0x10);
  mcp_fake_frame_t f;
  int m;
  g.tx_requests++;
  if (g.regs[MCP_R_CANCTRL] & MCP_CANCTRL_ABAT) {
    g.regs[c] |= MCP_TXB_TXREQ;
    abort_waiting(n, true);
    return;
  }
  g.regs[c] = (uint8_t)((g.regs[c] | MCP_TXB_TXREQ) &
                        ~(MCP_TXB_ABTF | MCP_TXB_MLOA | MCP_TXB_TXERR));
  g.tx[n].req_order = ++g.req_counter;
  /* Errata DS80000179H item 1: a request above a buffer that waits, or whose
   * frame is still on the wire, can corrupt a buffer. Counted, not modelled.
   * Buffers requested by one RTS are requested together, the errata's own
   * workaround, so they do not count against each other. */
  for (m = 0; m < n; m++) {
    if (g.rts_together & (1 << m)) continue;
    if (tx_req(m) || g.tx[m].sending) { g.requests_above_pending++; break; }
  }
  f = decode_tx(n);
  for (m = 0; m < 3; m++) {
    mcp_fake_frame_t o;
    if (m == n) continue;
    if (g.tx[m].sending) o = g.tx[m].on_wire;
    else if (tx_req(m)) o = decode_tx(m);
    else continue;
    if (o.id == f.id && o.ext == f.ext) { g.same_id_coresident++; break; }
  }
}

static void unrequest(int n) {
  if (g.tx[n].sending) abort_sending(n);
  else abort_waiting(n, false);
}

static void write_txbctrl(int n, uint8_t v) {
  const uint8_t c = (uint8_t)(MCP_R_TXB0CTRL + n * 0x10);
  const uint8_t was = g.regs[c];
  /* ABTF, MLOA and TXERR are read-only (p18 Register 3-1). */
  g.regs[c] = (uint8_t)((was & 0x70) | (v & (MCP_TXB_TXP_MASK | MCP_TXB_TXREQ)) | (was & MCP_TXB_TXREQ));
  if (!(was & MCP_TXB_TXREQ) && (v & MCP_TXB_TXREQ)) {
    request(n);
    start_if_idle();
  } else if ((was & MCP_TXB_TXREQ) && !(v & MCP_TXB_TXREQ)) {
    g.regs[c] = (uint8_t)(g.regs[c] & ~MCP_TXB_TXREQ);
    unrequest(n);
  }
}

static void write_canctrl(uint8_t v) {
  const uint8_t was = g.regs[MCP_R_CANCTRL];
  int n;
  g.regs[MCP_R_CANCTRL] = v;
  if (!(was & MCP_CANCTRL_ABAT) && (v & MCP_CANCTRL_ABAT)) {
    g.abat_sets++;
    g.abat_ns = g.t_ns;
    for (n = 0; n < 3; n++) {
      if (!tx_req(n)) continue;
      if (g.tx[n].sending) {
        g.regs[MCP_R_TXB0CTRL + n * 0x10] &= (uint8_t)~MCP_TXB_TXREQ;
        abort_sending(n);
      } else {
        abort_waiting(n, true);
      }
    }
  }
  if ((v & MCP_MODE_MASK) != (was & MCP_MODE_MASK) || g.mode_pending ||
      (v & MCP_MODE_MASK) != mode_now()) {
    const bool blocked = mode_blocked();
    g.mode_req = (uint8_t)(v & MCP_MODE_MASK);
    if ((v & MCP_MODE_MASK) != (was & MCP_MODE_MASK)) g.mode_req_ns = g.t_ns;
    if (blocked) g.mode_waits++;
    if (g.mode_delay_ns == 0 && !blocked) {
      apply_mode(g.mode_req);
    } else {
      g.mode_pending = true;
      g.mode_at_ns = g.t_ns + g.mode_delay_ns;
    }
  }
}

static void note_tx_data_write(uint8_t a) {
  const int n = (a - 0x30) / 0x10;
  if (tx_req(n)) g.tx_writes_while_pending++;
  if (g.tx[n].sending && !g.reload_counted) {
    g.reloads_while_sending++;
    g.reload_counted = true;
  }
}

static void write_reg(uint8_t a, uint8_t v) {
  uint8_t before;
  a &= 0x7F;
  if ((a & 0x0F) == 0x0F) { write_canctrl(v); return; }
  if ((a & 0x0F) == 0x0E) return;  /* CANSTAT */
  if (a == MCP_R_TEC || a == MCP_R_REC) return;
  if ((a == MCP_R_CNF1 || a == MCP_R_CNF2 || a == MCP_R_CNF3) && mode_now() != MCP_MODE_CONFIG)
    return;  /* RECALLED */
  if (a == MCP_R_TXB0CTRL || a == MCP_R_TXB0CTRL + 0x10 || a == MCP_R_TXB0CTRL + 0x20) {
    write_txbctrl((a - MCP_R_TXB0CTRL) / 0x10, v);
    return;
  }
  if (a == MCP_R_EFLG) {  /* only RX1OVR and RX0OVR are writable */
    g.regs[a] = (uint8_t)((g.regs[a] & 0x3F) | (v & 0xC0));
    return;
  }
  if (a >= 0x31 && a <= 0x5D && ((a - 0x30) % 0x10) >= 1 && ((a - 0x30) % 0x10) <= 0x0D) {
    const int n = (a - 0x30) / 0x10;
    note_tx_data_write(a);
    g.regs[a] = v;
    if (g.tx[n].sending && g.reload_mode == MCP_FAKE_RELOAD_CORRUPTS) g.tx[n].on_wire = decode_tx(n);
    return;
  }
  before = g.regs[MCP_R_CANINTF];
  g.regs[a] = v;
  if (a == MCP_R_CANINTF) rx_flags_changed(before);
}

static void chip_reset(void) {
  uint8_t a;
  int n;
  memset(g.regs, 0, sizeof g.regs);
  for (a = 0x0E; a < 0x80; a = (uint8_t)(a + 0x10)) g.regs[a] = MCP_MODE_CONFIG;
  for (a = 0x0F; a < 0x80; a = (uint8_t)(a + 0x10)) g.regs[a] = MCP_MODE_CONFIG | 0x07;
  for (n = 0; n < 3; n++) memset(&g.tx[n], 0, sizeof g.tx[n]);
  g.tec = 0;
  g.bus_off_recover_ns = 0;
  g.mab_held = false;
  g.mode_pending = false;
  g.rx_seq[0] = g.rx_seq[1] = 0;
}

static uint8_t status_byte(void) {
  uint8_t s = 0;
  const uint8_t f = g.regs[MCP_R_CANINTF];
  if (f & MCP_INTF_RX0IF) s |= MCP_ST_RX0IF;
  if (f & MCP_INTF_RX1IF) s |= MCP_ST_RX1IF;
  if (f & MCP_INTF_TX0IF) s |= MCP_ST_TX0IF;
  if (f & MCP_INTF_TX1IF) s |= MCP_ST_TX1IF;
  if (f & MCP_INTF_TX2IF) s |= MCP_ST_TX2IF;
  if (tx_req(0)) s |= MCP_ST_TX0REQ;
  if (tx_req(1)) s |= MCP_ST_TX1REQ;
  if (tx_req(2)) s |= MCP_ST_TX2REQ;
  return s;
}

/* RX STATUS (p70 Figure 12-9): bits 7-6 the buffers holding a frame, bits
 * 4-3 the type of the frame reported (RXB0's if it has one), bits 2-0 the
 * filter match (0 here: RXF0, as with every identifier accepted). */
static uint8_t rx_status_byte(void) {
  uint8_t s = 0;
  int n = -1;
  if (mcp_fake_rx_full(0)) { s |= 0x40; n = 0; }
  if (mcp_fake_rx_full(1)) { s |= 0x80; if (n < 0) n = 1; }
  if (n >= 0) {
    const uint8_t *r = &g.regs[n ? 0x71 : 0x61];
    const bool ext = (r[1] & 0x08) != 0;
    const bool rtr = ext ? (r[4] & 0x40) != 0 : (r[1] & 0x10) != 0;
    s |= (uint8_t)((ext ? 0x10 : 0) | (rtr ? 0x08 : 0));
  }
  return s;
}

/* ---- SPI ---------------------------------------------------------------- */

/* The byte the chip shifts out next, from the state before it: no side
 * effect. */
static uint8_t peek_response(void) {
  if (!g.cs || g.ignore_instr) return 0xFF;
  if (g.nbytes == 0) return 0;
  switch (g.op) {
    case MCP_OP_READ_STATUS: return status_byte();
    case MCP_OP_RX_STATUS: return rx_status_byte();
    case MCP_OP_READ: return g.phase >= 2 ? read_reg(g.addr) : 0;
    case MCP_OP_READ_RX: return read_reg(g.addr);
    default: return 0;
  }
}

static void complete_byte(uint8_t out) {
  g.spi_bytes++;
  if (g.t_ns < g.busy_until_ns) {
    g.spi_while_resetting++;
    if (g.nbytes == 0) g.ignore_instr = true;
    g.nbytes++;
    return;
  }
  if (g.ignore_instr) { g.nbytes++; return; }
  if (g.nbytes++ == 0) {
    g.op = out;
    g.phase = 1;
    if ((out & 0xF8) == MCP_OP_LOAD_TX) {
      const uint8_t abc = (uint8_t)(out & 0x07);
      g.op = MCP_OP_LOAD_TX;
      if (abc > 5) { g.ignore_instr = true; return; }
      g.addr = (uint8_t)(0x31 + (abc >> 1) * 0x10 + ((abc & 1) ? 5 : 0));
      g.phase = 2;
    } else if ((out & 0xF8) == MCP_OP_RTS) {
      int n;
      uint8_t together = 0;
      g.op = MCP_OP_RTS;
      for (n = 0; n < 3; n++)
        if ((out & (1 << n)) && !tx_req(n)) together = (uint8_t)(together | (1 << n));
      g.rts_together = together;
      for (n = 0; n < 3; n++)
        if (together & (1 << n)) request(n);
      g.rts_together = 0;
      start_if_idle();
    } else if ((out & 0xF9) == MCP_OP_READ_RX) {
      g.op = MCP_OP_READ_RX;
      g.rx_which = (uint8_t)((out >> 2) & 1);
      g.rx_bytes = 0;
      g.addr = (uint8_t)((g.rx_which ? 0x71 : 0x61) + ((out & 0x02) ? 5 : 0));
    } else if (out == MCP_OP_RESET) {
      chip_reset();
      g.resets++;
      g.busy_until_ns = g.t_ns + g.reset_busy_ns;
    }
    return;
  }
  switch (g.op) {
    case MCP_OP_READ_RX:
      g.addr = (uint8_t)((g.addr + 1) & 0x7F);
      if (++g.rx_bytes == 1 && g.mid_armed && g.rx_which == g.mid_buf &&
          mcp_fake_rx_full(g.mid_buf)) {
        g.mid_armed = false;
        g.mid_fired = true;
        g.mid_other_before = mcp_fake_rx_full(1 - g.mid_buf);
        segment_frame(&g.mid);
        g.mid_other_after = mcp_fake_rx_full(1 - g.mid_buf);
      }
      break;
    case MCP_OP_READ:
      if (g.phase == 1) { g.addr = out; g.phase = 2; }
      else g.addr = (uint8_t)((g.addr + 1) & 0x7F);
      break;
    case MCP_OP_WRITE:
      if (g.phase == 1) { g.addr = out; g.phase = 2; break; }
      write_reg(g.addr, out);
      g.addr = (uint8_t)((g.addr + 1) & 0x7F);
      break;
    case MCP_OP_LOAD_TX:
      write_reg(g.addr, out);
      g.addr = (uint8_t)((g.addr + 1) & 0x7F);
      break;
    case MCP_OP_BIT_MODIFY:
      if (g.phase == 1) { g.addr = out; g.phase = 2; break; }
      if (g.phase == 2) { g.mask = out; g.phase = 3; break; }
      if (g.phase == 3) {
        uint8_t mask = g.mask;
        if (!mcp_fake_is_bit_modifiable(g.addr)) mask = 0xFF;
        write_reg(g.addr, (uint8_t)((read_reg(g.addr) & ~mask) | (out & mask)));
        g.phase = 4;
      }
      break;
    default:
      break;
  }
}

static uint32_t needed_bytes(uint8_t op) {
  switch (op) {
    case MCP_OP_READ: case MCP_OP_WRITE: return 3;
    case MCP_OP_BIT_MODIFY: return 4;
    case MCP_OP_READ_STATUS: case MCP_OP_RX_STATUS: case MCP_OP_READ_RX: case MCP_OP_LOAD_TX: return 2;
    default: return 1;
  }
}

void mcp_fake_cs_low(void) {
  if (g.cs) return;
  g.cs = true;
  g.nbytes = 0;
  g.nin = 0;
  g.in_shift = 0;
  g.out_idx = 0;
  g.op = 0;
  g.phase = 0;
  g.reload_counted = false;
  g.ignore_instr = false;
  g.resp = peek_response();
}

void mcp_fake_cs_high(void) {
  if (!g.cs) return;
  if (g.nin != 0 || (g.nbytes > 0 && !g.ignore_instr && g.nbytes < needed_bytes(g.op)) ||
      (g.nbytes == 0 && g.nin != 0))
    g.cut_instructions++;
  if (!g.ignore_instr && g.nbytes > 0 && g.op == MCP_OP_READ_RX) {
    /* RXnIF clears at CS high (p65 s12.4), and the buffer is free. */
    const uint8_t which = g.rx_which, before = g.regs[MCP_R_CANINTF];
    const bool had = mcp_fake_rx_full(which);
    if (had) g.rx_reads++;
    g.cs = false;
    g.regs[MCP_R_CANINTF] &= (uint8_t)~(which ? MCP_INTF_RX1IF : MCP_INTF_RX0IF);
    rx_flags_changed(before);
    if (had && which == 0 && g.after0_armed) {
      g.after0_armed = false;
      g.after0_scheduled = true;
      g.after0_at_ns = g.t_ns + g.after0_ns;
    }
  }
  g.cs = false;
  g.nin = 0;
  g.nbytes = 0;
  g.op = 0;
  g.phase = 0;
}

bool mcp_fake_cs_is_low(void) { return g.cs; }

/* One SCK rising edge: the chip samples MOSI. */
void mcp_fake_sck_rise(int mosi) {
  if (!g.cs) return;
  g.in_shift = (uint8_t)((g.in_shift << 1) | (mosi ? 1 : 0));
  if (++g.nin == 8) {
    const uint8_t b = g.in_shift;
    g.nin = 0;
    g.in_shift = 0;
    complete_byte(b);
  }
}

/* One SCK falling edge: the chip shifts out its next bit. */
void mcp_fake_sck_fall(void) {
  if (!g.cs) return;
  if (++g.out_idx == 8) {
    g.out_idx = 0;
    g.resp = peek_response();
  }
}

int mcp_fake_miso(void) {
  if (!g.cs) return 1;
  return (g.resp >> (7 - g.out_idx)) & 1;
}

static void clock_bits(uint8_t out, unsigned bits, uint8_t *in) {
  const uint64_t half = 500000000ull / g.spi_hz;
  unsigned i;
  uint8_t v = 0;
  for (i = 0; i < bits; i++) {
    run_to(g.t_ns + half);
    v = (uint8_t)((v << 1) | (uint8_t)mcp_fake_miso());
    mcp_fake_sck_rise((out >> (7 - i)) & 1);
    run_to(g.t_ns + (1000000000ull / g.spi_hz - half));
    mcp_fake_sck_fall();
  }
  if (in) *in = v;
}

uint8_t mcp_fake_transfer(uint8_t out) {
  uint8_t in = 0xFF;
  if (!g.cs) return 0xFF;
  clock_bits(out, 8, &in);
  return in;
}

void mcp_fake_transfer_bits(uint8_t out, unsigned bits) {
  if (!g.cs || bits == 0) return;
  if (bits > 7) bits = 7;
  clock_bits(out, bits, NULL);
}

/* ---- life cycle --------------------------------------------------------- */

void mcp_fake_power_on(uint32_t bitrate, uint32_t spi_hz) {
  memset(&g, 0, sizeof g);
  g.seg_bitrate = bitrate ? bitrate : 500000;
  g.spi_hz = spi_hz ? spi_hz : 10000000;
  g.acked = true;
  g.tiebreak = MCP_FAKE_TIE_HIGHEST;
  g.reload_mode = MCP_FAKE_RELOAD_IGNORED;
  g.ovf_mode = MCP_FAKE_OVF_KEEP_NEWEST;
  g.foreign_burst = 1;
  g.mode_wait = MCP_FAKE_MODE_WAIT_ATTEMPT;
  chip_reset();
}

void mcp_fake_set_spi_hz(uint32_t hz) { if (hz) g.spi_hz = hz; }

/* ---- knobs and inspection --------------------------------------------- */

void mcp_fake_set_segment_bitrate(uint32_t r) { if (r) g.seg_bitrate = r; }
uint32_t mcp_fake_segment_bitrate(void) { return g.seg_bitrate; }
uint32_t mcp_fake_rate_mismatches(void) { return g.rate_mismatches; }
void mcp_fake_set_acknowledged(bool yes) { g.acked = yes; }
void mcp_fake_set_bus_errors(bool yes) { g.bus_errors_on = yes; }
void mcp_fake_set_foreign_traffic(uint32_t fps, uint32_t burst, uint8_t dlc) {
  g.foreign_fps = fps;
  g.foreign_burst = burst ? burst : 1;
  g.foreign_dlc = dlc > 8 ? 8 : dlc;
  g.foreign_left = g.foreign_burst;
  g.foreign_burst_start = fps ? g.t_ns + (uint64_t)g.foreign_burst * 1000000000ull / fps : 0;
  g.foreign_next_ns = g.foreign_burst_start;
  g.foreign_busy_ns = 0;
  g.foreign_busy_pending = false;
  g.foreign_count = 0;
}
uint32_t mcp_fake_foreign_frames(void) { return g.foreign_count; }
void mcp_fake_inject_receive_errors(uint32_t n) {
  uint32_t rec;
  if (n == 0) return;
  rec = (uint32_t)g.regs[MCP_R_REC] + n;
  g.regs[MCP_R_REC] = (uint8_t)(rec > 255 ? 255 : rec);
  refresh_error_flags();
  g.regs[MCP_R_CANINTF] |= MCP_INTF_MERRF;
  g.rx_errors_injected += n;
}
void mcp_fake_inject_rx_overrun_flag(bool rxb1) {
  g.regs[MCP_R_EFLG] |= (uint8_t)(rxb1 ? MCP_EFLG_RX1OVR : MCP_EFLG_RX0OVR);
}

void mcp_fake_set_tiebreak(mcp_fake_tiebreak_t t) { g.tiebreak = t; }
uint32_t mcp_fake_same_id_coresident(void) { return g.same_id_coresident; }
uint32_t mcp_fake_requests_above_pending(void) { return g.requests_above_pending; }
uint32_t mcp_fake_txp_unequal_choices(void) { return g.txp_unequal; }

void mcp_fake_set_abort_worst_case(bool on) { g.abort_worst_case = on; }
void mcp_fake_inject_unexplained(int n) { g.tx[n % 3].unexplained_next = true; }
void mcp_fake_set_reload_while_sending(mcp_fake_reload_t m) { g.reload_mode = m; }
uint32_t mcp_fake_reloads_while_sending(void) { return g.reloads_while_sending; }
uint32_t mcp_fake_tx_writes_while_pending(void) { return g.tx_writes_while_pending; }

void mcp_fake_set_rx_overflow(mcp_fake_overflow_t m) { g.ovf_mode = m; }
uint32_t mcp_fake_rx_overflow_events(void) { return g.rx_overflow_events; }
uint32_t mcp_fake_rx_lost(void) { return g.rx_lost; }
uint32_t mcp_fake_rx_held_stored(void) { return g.rx_held_stored; }
void mcp_fake_deliver_when_freed(int n, const mcp_fake_frame_t *f) {
  n &= 1;
  g.pend[n] = *f;
  g.pend_armed[n] = true;
  g.pend_fired[n] = false;
}
bool mcp_fake_fired_when_freed(int n) { return g.pend_fired[n & 1]; }
bool mcp_fake_other_full_when_fired(int n) { return g.pend_other_full[n & 1]; }
uint32_t mcp_fake_fired_seq(int n) { return g.pend_seq[n & 1]; }
void mcp_fake_deliver_during_read(int n, const mcp_fake_frame_t *f) {
  g.mid = *f;
  g.mid_buf = (uint8_t)(n & 1);
  g.mid_armed = true;
  g.mid_fired = false;
}
bool mcp_fake_fired_during_read(void) { return g.mid_fired; }
bool mcp_fake_other_full_before_mid(void) { return g.mid_other_before; }
bool mcp_fake_other_full_after_mid(void) { return g.mid_other_after; }
void mcp_fake_deliver_after_rxb0_read(uint64_t ns, const mcp_fake_frame_t *f) {
  g.after0 = *f;
  g.after0_ns = ns;
  g.after0_armed = true;
  g.after0_scheduled = false;
  g.after0_fired = false;
}
bool mcp_fake_fired_after_rxb0_read(void) { return g.after0_fired; }
uint32_t mcp_fake_rx_reads(void) { return g.rx_reads; }
uint32_t mcp_fake_rx_taken(void) { return g.taken_n; }
uint32_t mcp_fake_rx_taken_seq(uint32_t i) { return i < g.taken_n ? g.taken[i] : 0; }
uint32_t mcp_fake_rx_store_seq(int n) { return mcp_fake_rx_full(n) ? g.rx_seq[n & 1] : 0; }
uint32_t mcp_fake_rx_stored(void) { return g.store_counter; }

void mcp_fake_set_reset_busy_ns(uint64_t ns) { g.reset_busy_ns = ns; }
void mcp_fake_set_mode_delay_ns(uint64_t ns) { g.mode_delay_ns = ns; }
void mcp_fake_set_refuse_modes(uint8_t mask) { g.refuse_modes = mask; }
void mcp_fake_set_mode_wait(mcp_fake_mode_wait_t w) { g.mode_wait = w; }
uint32_t mcp_fake_mode_waits(void) { return g.mode_waits; }
uint64_t mcp_fake_abat_set_ns(void) { return g.abat_ns; }
uint64_t mcp_fake_mode_request_ns(void) { return g.mode_req_ns; }
uint64_t mcp_fake_mode_change_ns(void) { return g.mode_done_ns; }
bool mcp_fake_mode_pending(void) { return g.mode_pending; }
uint8_t mcp_fake_mode(void) { return mode_now(); }
bool mcp_fake_acknowledging(void) {
  return mode_now() == MCP_MODE_NORMAL && !(g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) && rate_ok();
}

bool mcp_fake_bus_off(void) { return (g.regs[MCP_R_EFLG] & MCP_EFLG_TXBO) != 0; }
uint32_t mcp_fake_bus_off_entries(void) { return g.bus_off_entries; }
uint16_t mcp_fake_tec_internal(void) { return g.tec; }

uint32_t mcp_fake_abat_sets(void) { return g.abat_sets; }
uint32_t mcp_fake_abat_aborts(void) { return g.abat_aborts; }

uint32_t mcp_fake_cut_instructions(void) { return g.cut_instructions; }
uint32_t mcp_fake_spi_while_resetting(void) { return g.spi_while_resetting; }
uint32_t mcp_fake_resets(void) { return g.resets; }
uint32_t mcp_fake_spi_bytes(void) { return g.spi_bytes; }

bool mcp_fake_int_asserted(void) {
  return (g.regs[MCP_R_CANINTF] & g.regs[MCP_R_CANINTE]) != 0;
}
int mcp_fake_int_level(void) { return mcp_fake_int_asserted() ? 0 : 1; }

uint8_t mcp_fake_reg(uint8_t a) { return read_reg(a); }
void mcp_fake_set_reg(uint8_t a, uint8_t v) { g.regs[a & 0x7F] = v; }
size_t mcp_fake_wire_count(void) { return g.wire_n; }
const mcp_fake_wire_t *mcp_fake_wire(size_t i) { return i < g.wire_n ? &g.wire[i] : NULL; }
uint32_t mcp_fake_wire_dropped(void) { return g.wire_dropped; }
uint32_t mcp_fake_delivered(void) {
  uint32_t n = 0;
  size_t i;
  for (i = 0; i < g.wire_n; i++)
    if (g.wire[i].outcome == MCP_FAKE_TX_SENT) n++;
  return n;
}
uint32_t mcp_fake_attempts_since(uint64_t t) {
  uint32_t n = 0;
  size_t i;
  for (i = 0; i < g.wire_n; i++) {
    const mcp_fake_tx_outcome_t o = g.wire[i].outcome;
    if ((o == MCP_FAKE_TX_SENT || o == MCP_FAKE_TX_NO_ACK || o == MCP_FAKE_TX_BUS_ERROR) &&
        g.wire[i].start_ns >= t)
      n++;
  }
  for (i = 0; i < 3; i++)
    if (g.tx[i].sending && g.tx[i].start_ns >= t) n++;
  return n;
}
int mcp_fake_sending_buf(void) {
  int n;
  for (n = 0; n < 3; n++)
    if (g.tx[n].sending) return n;
  return -1;
}
bool mcp_fake_tx_req(int n) { return tx_req(n % 3); }
mcp_fake_frame_t mcp_fake_tx_frame(int n) { return decode_tx(n % 3); }
uint32_t mcp_fake_tx_requests(void) { return g.tx_requests; }

/* ---- what the model rests on ------------------------------------------ */

static const mcp_fake_assumption_t k_assumptions[] = {
    {MCP_FAKE_DATASHEET, "p67 Table 12-1",
     "instruction set: RESET C0, READ 03, WRITE 02, RTS 80|nnn, READ STATUS A0, RX STATUS B0, "
     "BIT MODIFY 05, READ RX 90|0nm0, LOAD TX 40|0abc"},
    {MCP_FAKE_DATASHEET, "p63 Table 11-2", "register addresses and every bit position used here"},
    {MCP_FAKE_DATASHEET, "p63 Table 11-1 (shading)",
     "which registers accept BIT MODIFY; on the rest the mask is forced to FFh"},
    {MCP_FAKE_DATASHEET, "p70 Fig 12-8, oriented by silicon (the interposer's Stage 1, 2026-09-11)",
     "READ STATUS byte layout"},
    {MCP_FAKE_RECALLED, "p70 Fig 12-9", "RX STATUS byte: buffers 7-6, type 4-3; filter bits 2-0 read 0"},
    {MCP_FAKE_DATASHEET, "p65 s12.5, s12.6",
     "WRITE and LOAD TX write each complete byte at once, sequentially; CS high before a byte's "
     "eighth bit aborts that byte and keeps the earlier ones. LOAD TX abc picks TXBn SIDH or D0"},
    {MCP_FAKE_DATASHEET, "p65 s12.4, p68 Fig 12-3",
     "READ RX: n picks the buffer, m starts at D0; RXnIF clears when CS rises"},
    {MCP_FAKE_ASSUMED, "SPI mode 0",
     "MISO presents each bit from CS low or the previous falling edge; MOSI sampled on the rising "
     "edge; MISO reads 1 while CS is high. Each bit takes 1/spi_hz, no gap between bytes"},
    {MCP_FAKE_DATASHEET, "p15 s3.2", "equal TXP: the higher-numbered buffer transmits first "
     "(mcp_fake_set_tiebreak() gives the other orders as knobs)"},
    {MCP_FAKE_DATASHEET, "p16 s3.6 note 1",
     "clearing TXREQ aborts only a frame that has not started; one on the wire completes, "
     "or fails and is then aborted"},
    {MCP_FAKE_MEASURED, "the interposer's step 4 item 8 C10-abort, 2026-10-15",
     "clearing TXREQ of a waiting frame sets ABTF"},
    {MCP_FAKE_UNKNOWN, "p15 s3.3 vs p17 flowchart",
     "ABTF, MLOA and TXERR clear when TXREQ is set (the flowchart)"},
    {MCP_FAKE_DATASHEET, "p15 s3.3, p17, p18 Register 3-1",
     "TXREQ is cleared by the chip only on success, which sets TXnIF; "
     "mcp_fake_inject_unexplained() breaks this on purpose (M8)"},
    {MCP_FAKE_RECALLED, "s3.4 (ABAT)",
     "ABAT 0 -> 1 clears every pending TXREQ not on the wire and sets ABTF; a frame on the wire "
     "completes; RESET clears ABAT"},
    {MCP_FAKE_UNKNOWN, "not in the document read here",
     "a TXREQ set while ABAT stays set is aborted at once"},
    {MCP_FAKE_ASSUMED, "M8's bound",
     "mcp_fake_set_abort_worst_case(): a frame on the wire at its abort ends 183 bit times less "
     "1 ns after the clear"},
    {MCP_FAKE_DATASHEET, "p47 s6.7, p48 Fig 6-1",
     "error thresholds 96 / 128, bus-off when TEC exceeds 255, recovery after 128 x 11 recessive "
     "bits with no MCU action, back to error-active with both counters 0"},
    {MCP_FAKE_DEFERRED, "p47 s6.7 defers to ISO 11898",
     "TEC +8 per failed attempt, -1 per success; a no-ACK transmitter stops at 128 and never "
     "reaches bus-off; bus errors (setBusErrors) do reach it"},
    {MCP_FAKE_MEASURED, "the interposer's step 4 item 8 C9, 2026-10-15", "TXWAR at TEC 128"},
    {MCP_FAKE_RECALLED, "Register 7-2", "ERRIF set whenever EFLG changes; MERRF on a failed attempt"},
    {MCP_FAKE_RECALLED, "Register 6-3", "EFLG: only RX1OVR and RX0OVR are writable"},
    {MCP_FAKE_RECALLED, "section 5",
     "the bit rate from CNF1-3 at 16 MHz; a chip at another rate than the segment's sends nothing "
     "acknowledged and receives nothing"},
    {MCP_FAKE_RECALLED, "section 10", "CNF1-3 writable only in configuration mode"},
    {MCP_FAKE_RECALLED, "section 10",
     "configuration and sleep: no transmit, no receive; listen-only: receive, no transmit, no "
     "ACK; loopback: frames sent are received, nothing from the segment, no ACK needed"},
    {MCP_FAKE_MEASURED, "C17 on the X2, 2026-12-05 (bench_c17.txt, shared/mcp2515_port 6ea50fc0)",
     "a request for configuration mode takes effect once the attempt on the wire ends, "
     "acknowledged or not; the buffers not yet sent keep TXREQ (TXnCTRL 0x08, an unacknowledged "
     "one 0x18). With ABAT first: the buffers not yet sent end 0x40 (ABTF), an acknowledged "
     "frame on the wire completes (0x00), an unacknowledged attempt ends 0x10 (TXERR, no ABTF; "
     "0x50 in 3 of the 40 noack.abat lines to 2026-12-07, so no test rests on ABTF for a failed "
     "frame). The fake gives the "
     "same rule for every mode request (default mcp_fake_set_mode_wait(ATTEMPT))"},
    {MCP_FAKE_RECALLED, "s10.0's literal reading; C17 contradicts it",
     "mcp_fake_set_mode_wait(ALL_SENT): a mode request takes effect only once no TXREQ is set "
     "and no frame is on the wire"},
    {MCP_FAKE_ASSUMED, "no evidence",
     "mcp_fake_set_mode_wait(NONE): the change at once; a frame on the wire completes, pending "
     "TXREQs stay"},
    {MCP_FAKE_NOT_MODELLED, "not measured; M3 resets the chip before normal mode",
     "normal or loopback mode entered from a mode that does not transmit while a TXREQ is set: "
     "the fake prints a FAIL line and exits 1"},
    {MCP_FAKE_ASSUMED, "M3",
     "mcp_fake_set_reset_busy_ns(): bytes in the oscillator wait after RESET do nothing"},
    {MCP_FAKE_DATASHEET, "p23 s4.1.3, p26 Fig 4-3",
     "a receive buffer is full while its RXnIF is set; clearing it by any means frees it"},
    {MCP_FAKE_DATASHEET, "p27 s4.2.1", "BUKT: a frame for a full RXB0 rolls into RXB1"},
    {MCP_FAKE_MEASURED, "the interposer's step 4 item 8 C12 D and E, 2026-10-15",
     "both full with BUKT: RX0OVR, the frame kept and written into the first buffer freed"},
    {MCP_FAKE_UNKNOWN, "not measured",
     "which frame is kept when another arrives while one is held (a knob: newest, oldest, lost)"},
    {MCP_FAKE_DATASHEET, "p24 s7.0", "INT is low while any enabled CANINTF flag is set"},
    {MCP_FAKE_UNKNOWN, "not in the document",
     "a reload of a buffer whose aborted frame is still on the wire (a knob)"},
    {MCP_FAKE_NOT_MODELLED, "",
     "bitwise arbitration (another node's frames are wire occupancy only), acceptance filters, "
     "RXnBF and TXnRTS pins, sleep and wake-up, one-shot mode, REC beyond "
     "mcp_fake_inject_receive_errors(), CLKOUT"},
};

const mcp_fake_assumption_t *mcp_fake_assumptions(int *count) {
  *count = (int)(sizeof k_assumptions / sizeof k_assumptions[0]);
  return k_assumptions;
}

const char *mcp_fake_status_name(mcp_fake_status_t s) {
  switch (s) {
    case MCP_FAKE_MEASURED: return "MEASURED";
    case MCP_FAKE_DATASHEET: return "DATASHEET";
    case MCP_FAKE_DEFERRED: return "DEFERRED";
    case MCP_FAKE_RECALLED: return "RECALLED";
    case MCP_FAKE_UNKNOWN: return "UNKNOWN";
    case MCP_FAKE_ASSUMED: return "ASSUMED";
    default: return "NOT MODELLED";
  }
}
