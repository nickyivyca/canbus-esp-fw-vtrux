/* The MCP2515 conformance sequence (conformance.h). C1 to C13 are the
 * charge-interposer's host_bridge sequence (843558ae) step for step; each
 * step's comments there give the history behind it. C14 to C17 are new. */
#include "conformance.h"

#include <stdio.h>
#include <string.h>

#include "mcp2515_regs.h"

/* ---- the recorder ------------------------------------------------------ */

void mcpc_rec_init(mcpc_rec_t *r) {
  r->n = 0;
  r->dropped = 0;
}

void mcpc_note(mcpc_rec_t *r, const char *step, const char *key, const char *value, mcpc_status_t st,
               const char *cite) {
  mcpc_obs_t *o;
  if (r->n >= MCPC_MAX_OBS) {
    r->dropped++;
    return;
  }
  o = &r->obs[r->n++];
  snprintf(o->step, sizeof o->step, "%s", step);
  snprintf(o->key, sizeof o->key, "%s", key);
  snprintf(o->value, sizeof o->value, "%s", value);
  o->status = st;
  o->cite = cite;
}

static void hex8(mcpc_rec_t *r, const char *step, const char *key, uint8_t v, mcpc_status_t st,
                 const char *cite) {
  char b[8];
  snprintf(b, sizeof b, "0x%02X", v);
  mcpc_note(r, step, key, b, st, cite);
}

static void dec(mcpc_rec_t *r, const char *step, const char *key, uint32_t v, mcpc_status_t st,
                const char *cite) {
  char b[16];
  snprintf(b, sizeof b, "%u", (unsigned)v);
  mcpc_note(r, step, key, b, st, cite);
}

const char *mcpc_status_name(mcpc_status_t s) {
  switch (s) {
    case MCPC_MEASURED: return "MEASURED";
    case MCPC_DATASHEET: return "DATASHEET";
    case MCPC_DEFERRED: return "DEFERRED";
    case MCPC_RECALLED: return "RECALLED";
    case MCPC_UNKNOWN: return "UNKNOWN";
    case MCPC_ASSUMED: return "ASSUMED";
    case MCPC_NOT_MODELLED: return "NOT MODELLED";
  }
  return "?";
}

void mcpc_print(const mcpc_rec_t *r, const char *subject) {
  size_t i;
  printf("# MCP2515 conformance transcript\n");
  printf("# subject: %s\n", subject);
  printf("# Diff this against the other subject's transcript. A\n");
  printf("# DATASHEET line that differs means the model or the\n");
  printf("# reading is wrong; an UNKNOWN/DEFERRED line that differs\n");
  printf("# is the bench answering what the document would not.\n");
  printf("#\n");
  printf("# %-28s %-26s %-12s %-10s %s\n", "STEP", "KEY", "VALUE", "STATUS", "RESTS ON");
  for (i = 0; i < r->n; i++) {
    const mcpc_obs_t *o = &r->obs[i];
    printf("  %-28s %-26s %-12s %-10s %s\n", o->step, o->key, o->value, mcpc_status_name(o->status),
           o->cite);
  }
  if (r->dropped) printf("# %u observations DROPPED: the recorder is full\n", (unsigned)r->dropped);
}

const char *mcpc_value(const mcpc_rec_t *r, const char *step, const char *key) {
  size_t i;
  for (i = 0; i < r->n; i++)
    if (!strcmp(r->obs[i].step, step) && !strcmp(r->obs[i].key, key)) return r->obs[i].value;
  return NULL;
}

/* ---- primitives: raw instructions, p67 Table 12-1 ---------------------- */

uint8_t mcpc_read_reg(const mcpc_target_t *t, uint8_t addr) {
  uint8_t v;
  t->cs_low(t->ctx);
  t->transfer(t->ctx, MCPR_OP_READ);
  t->transfer(t->ctx, addr);
  v = t->transfer(t->ctx, 0x00);
  t->cs_high(t->ctx);
  return v;
}

void mcpc_write_reg(const mcpc_target_t *t, uint8_t addr, uint8_t v) {
  t->cs_low(t->ctx);
  t->transfer(t->ctx, MCPR_OP_WRITE);
  t->transfer(t->ctx, addr);
  t->transfer(t->ctx, v);
  t->cs_high(t->ctx);
}

void mcpc_bit_modify(const mcpc_target_t *t, uint8_t addr, uint8_t mask, uint8_t v) {
  t->cs_low(t->ctx);
  t->transfer(t->ctx, MCPR_OP_BIT_MODIFY);
  t->transfer(t->ctx, addr);
  t->transfer(t->ctx, mask);
  t->transfer(t->ctx, v);
  t->cs_high(t->ctx);
}

uint8_t mcpc_read_status(const mcpc_target_t *t) {
  uint8_t v;
  t->cs_low(t->ctx);
  t->transfer(t->ctx, MCPR_OP_READ_STATUS);
  v = t->transfer(t->ctx, 0x00);
  t->cs_high(t->ctx);
  return v;
}

static void reset(const mcpc_target_t *t) {
  t->cs_low(t->ctx);
  t->transfer(t->ctx, MCPR_OP_RESET);
  t->cs_high(t->ctx);
  t->advance_us(t->ctx, 100);
}

/* A standard frame in TXBn, tag in data[0], data[i] A0h + i, not requested. */
static void load_buffer(const mcpc_target_t *t, int n, uint32_t id, uint8_t tag, uint8_t dlc) {
  uint8_t i;
  t->cs_low(t->ctx);
  t->transfer(t->ctx, (uint8_t)(MCPR_OP_LOAD_TX | (n << 1)));
  t->transfer(t->ctx, (uint8_t)(id >> 3));
  t->transfer(t->ctx, (uint8_t)((id & 0x07) << 5));
  t->transfer(t->ctx, 0x00);
  t->transfer(t->ctx, 0x00);
  t->transfer(t->ctx, (uint8_t)(dlc & 0x0F));
  for (i = 0; i < 8; i++) t->transfer(t->ctx, i == 0 ? tag : (uint8_t)(0xA0 + i));
  t->cs_high(t->ctx);
}

/* The same with the injected-frame payload, so it can be read back whole. */
static void load_payload(const mcpc_target_t *t, int n, uint32_t id, uint8_t tag, uint8_t dlc) {
  int i;
  t->cs_low(t->ctx);
  t->transfer(t->ctx, (uint8_t)(MCPR_OP_LOAD_TX | (n << 1)));
  t->transfer(t->ctx, (uint8_t)(id >> 3));
  t->transfer(t->ctx, (uint8_t)((id & 0x07) << 5));
  t->transfer(t->ctx, 0x00);
  t->transfer(t->ctx, 0x00);
  t->transfer(t->ctx, (uint8_t)(dlc & 0x0F));
  for (i = 0; i < 8; i++) t->transfer(t->ctx, mcpc_payload_byte(tag, i));
  t->cs_high(t->ctx);
}

static void rts_together(const mcpc_target_t *t, uint8_t mask) {
  t->cs_low(t->ctx);
  t->transfer(t->ctx, (uint8_t)(MCPR_OP_RTS | (mask & 0x07)));
  t->cs_high(t->ctx);
}

static void rts_separately(const mcpc_target_t *t, uint8_t mask) {
  int n;
  for (n = 0; n < 3; n++) {
    if (!(mask & (1 << n))) continue;
    t->cs_low(t->ctx);
    t->transfer(t->ctx, (uint8_t)(MCPR_OP_RTS | (1 << n)));
    t->cs_high(t->ctx);
  }
}

static void read_rx_whole(const mcpc_target_t *t, int n, uint8_t b[13]) {
  int i;
  t->cs_low(t->ctx);
  t->transfer(t->ctx, (uint8_t)(MCPR_OP_READ_RX | (n ? 0x04 : 0x00)));
  for (i = 0; i < 13; i++) b[i] = t->transfer(t->ctx, 0);
  t->cs_high(t->ctx);
}

/* ---- helpers ------------------------------------------------------------- */

static const char *P63 = "p63 Table 11-2";
static const char *P70 = "p70 Fig 12-8 + Stage 1 anchor";
static const char *P47 = "p47 s6.7 -> ISO 11898";
static const uint64_t ONE_FRAME_US = 1200;

/* 500 kbit/s at 16 MHz, 16 TQ, sample point 87.5 % (the interposer's
 * sequence, 2026-10-13). */
#define CNF1_500K 0x00
#define CNF2_500K 0xB5
#define CNF3_500K 0x01

static void into_mode(const mcpc_target_t *t, uint8_t mode) {
  mcpc_write_reg(t, MCPR_CNF1, CNF1_500K);
  mcpc_write_reg(t, MCPR_CNF2, CNF2_500K);
  mcpc_write_reg(t, MCPR_CNF3, CNF3_500K);
  mcpc_write_reg(t, MCPR_CANCTRL, mode);
  t->advance_us(t->ctx, 100);
}
static void into_normal(const mcpc_target_t *t) { into_mode(t, MCPR_MODE_NORMAL); }

static void tag_list(const mcpc_target_t *t, char *out, size_t len) {
  uint8_t tags[64];
  size_t n = t->wire_tags(t->ctx, tags, sizeof tags), i, used = 0;
  if (n == 0) {
    snprintf(out, len, "(none)");
    return;
  }
  out[0] = 0;
  for (i = 0; i < n && used + 5 < len; i++) {
    int k = snprintf(out + used, len - used, i ? ",%u" : "%u", tags[i]);
    if (k < 0) break;
    used += (size_t)k;
  }
}

static void note_tags(const mcpc_target_t *t, mcpc_rec_t *r, const char *step, const char *key, mcpc_status_t st,
                      const char *cite) {
  char b[64];
  tag_list(t, b, sizeof b);
  mcpc_note(r, step, key, b, st, cite);
}

static uint8_t rx_flags(const mcpc_target_t *t) {
  return (uint8_t)(mcpc_read_reg(t, MCPR_CANINTF) & (MCPR_INTF_RX0IF | MCPR_INTF_RX1IF));
}
static uint8_t ovr_flags(const mcpc_target_t *t) {
  return (uint8_t)(mcpc_read_reg(t, MCPR_EFLG) & (MCPR_EFLG_RX0OVR | MCPR_EFLG_RX1OVR));
}

uint8_t mcpc_payload_byte(uint8_t tag, int i) { return i == 0 ? tag : (uint8_t)(tag + 0x1D * i); }

void mcpc_compare_whole(const uint8_t b[13], uint32_t id, bool ext, uint8_t dlc, uint8_t tag, char *out,
                        size_t outlen) {
  const bool got_ext = (b[1] & 0x08) != 0;
  const uint8_t got_dlc = (uint8_t)(b[4] & 0x0F);
  uint32_t got_id;
  int i;
  if (got_ext)
    got_id = ((uint32_t)b[0] << 21) | ((uint32_t)(b[1] & 0xE0) << 13) | ((uint32_t)(b[1] & 0x03) << 16) |
             ((uint32_t)b[2] << 8) | b[3];
  else
    got_id = ((uint32_t)b[0] << 3) | (uint32_t)(b[1] >> 5);
  out[0] = 0;
  if (got_ext != ext || got_id != id) {
    snprintf(out, outlen, "id %08lX/%d not %08lX/%d", (unsigned long)got_id, got_ext ? 1 : 0,
             (unsigned long)id, ext ? 1 : 0);
    return;
  }
  if (got_dlc != dlc) {
    snprintf(out, outlen, "dlc %u not %u", got_dlc, dlc);
    return;
  }
  for (i = 0; i < dlc && i < 8; i++)
    if (b[5 + i] != mcpc_payload_byte(tag, i)) {
      snprintf(out, outlen, "D%d %02X not %02X", i, b[5 + i], mcpc_payload_byte(tag, i));
      return;
    }
}

static void whole_text(const uint8_t b[13], char *s, size_t len) {
  snprintf(s, len, "%02X%02X%02X%02X dlc%u %02X%02X%02X%02X%02X%02X%02X%02X", b[0], b[1], b[2], b[3],
           b[4] & 0x0F, b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12]);
}

/* ---- C1 to C13 ------------------------------------------------------------ */

static void c1(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C1-reset-defaults";
  reset(t);
  hex8(r, S, "CANSTAT.mode", (uint8_t)(mcpc_read_reg(t, MCPR_CANSTAT) & MCPR_MODE_MASK), MCPC_DATASHEET,
       "p60 s10.0: RESET enters Configuration mode");
  hex8(r, S, "TXB0CTRL", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_DATASHEET, P63);
  hex8(r, S, "TXB1CTRL", mcpc_read_reg(t, MCPR_TXB0CTRL + 0x10), MCPC_DATASHEET, P63);
  hex8(r, S, "TXB2CTRL", mcpc_read_reg(t, MCPR_TXB0CTRL + 0x20), MCPC_DATASHEET, P63);
  hex8(r, S, "CANINTF", mcpc_read_reg(t, MCPR_CANINTF), MCPC_DATASHEET, P63);
  hex8(r, S, "EFLG", mcpc_read_reg(t, MCPR_EFLG), MCPC_DATASHEET, P63);
  hex8(r, S, "TEC", mcpc_read_reg(t, MCPR_TEC), MCPC_DATASHEET, P63);
  hex8(r, S, "REC", mcpc_read_reg(t, MCPR_REC), MCPC_DATASHEET, P63);
}

static void c2(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C2-bit-modify";
  const uint8_t TXB0SIDH = MCPR_TXB0CTRL + 1;
  mcpc_write_reg(t, MCPR_CANINTF, 0x00);
  mcpc_bit_modify(t, MCPR_CANINTF, MCPR_INTF_TX0IF, MCPR_INTF_TX0IF);
  hex8(r, S, "CANINTF.after-set-TX0IF", mcpc_read_reg(t, MCPR_CANINTF), MCPC_DATASHEET,
       "p63 Table 11-1: CANINTF is shaded = bit-modifiable");
  mcpc_write_reg(t, MCPR_CANINTF, 0xFF);
  mcpc_bit_modify(t, MCPR_CANINTF, MCPR_INTF_TX0IF, 0x00);
  hex8(r, S, "CANINTF.after-clear-one", mcpc_read_reg(t, MCPR_CANINTF), MCPC_DATASHEET,
       "only the masked bit changes");
  mcpc_write_reg(t, TXB0SIDH, 0x00);
  mcpc_bit_modify(t, TXB0SIDH, 0x01, 0x22);
  hex8(r, S, "TXB0SIDH.after-masked-write", mcpc_read_reg(t, TXB0SIDH), MCPC_DATASHEET,
       "p66 s12.10: mask forced to FFh on non-modifiable registers");
  mcpc_write_reg(t, MCPR_TEC, 0x55);
  hex8(r, S, "TEC.after-direct-write", mcpc_read_reg(t, MCPR_TEC), MCPC_DATASHEET,
       "p47 s6.7: TEC is maintained by the chip, not host-writable");
}

static void c3(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C3-read-status-map";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  hex8(r, S, "status.idle", mcpc_read_status(t), MCPC_DATASHEET, P70);
  load_buffer(t, 0, 0x201, 0, 8);
  rts_together(t, 0x01);
  hex8(r, S, "status.TXB0-requested", mcpc_read_status(t), MCPC_DATASHEET, P70);
  t->advance_us(t->ctx, ONE_FRAME_US);
  hex8(r, S, "status.after-complete", mcpc_read_status(t), MCPC_DATASHEET, P70);
  hex8(r, S, "CANINTF.after-complete", mcpc_read_reg(t, MCPR_CANINTF), MCPC_DATASHEET, P63);
}

static void c4(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C4-txflags-on-request";
  reset(t);
  into_normal(t);
  t->clear_wire(t->ctx);
  mcpc_write_reg(t, MCPR_TXB0CTRL, (uint8_t)(MCPR_TXB_ABTF | MCPR_TXB_MLOA | MCPR_TXB_TXERR));
  hex8(r, S, "TXB0CTRL.dirtied", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_ASSUMED,
       "set directly; silicon refuses the write (0x00): unmeasured");
  t->set_acknowledged(t->ctx, true);
  load_buffer(t, 0, 0x202, 0, 8);
  rts_together(t, 0x01);
  hex8(r, S, "TXB0CTRL.after-RTS", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_UNKNOWN,
       "p15 s3.3 vs p17 flowchart -- the bench decides");
  t->advance_us(t->ctx, ONE_FRAME_US);
  hex8(r, S, "TXB0CTRL.after-complete", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_DATASHEET,
       "p18 Register 3-1: TXREQ clears on success");
}

static void three_loaded(const mcpc_target_t *t, uint32_t base) {
  load_buffer(t, 0, base, 0, 8);
  load_buffer(t, 1, base + 1, 1, 8);
  load_buffer(t, 2, base + 2, 2, 8);
}

static void c5(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C5-rts-one-instruction";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  three_loaded(t, 0x210);
  rts_together(t, 0x07);
  t->advance_us(t->ctx, ONE_FRAME_US * 4);
  note_tags(t, r, S, "wire.tag-order", MCPC_DATASHEET, "p15 s3.2: equal TXP -> highest buffer number first");
}

static void c6(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C6-rts-per-buffer";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  three_loaded(t, 0x210);
  rts_separately(t, 0x07);
  t->advance_us(t->ctx, ONE_FRAME_US * 4);
  note_tags(t, r, S, "wire.tag-order", MCPC_UNKNOWN, "fake: determinate. Silicon: timing-dependent, measure a RATE");
}

static void c7(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C7-txp-priority";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  three_loaded(t, 0x220);
  mcpc_bit_modify(t, MCPR_TXB0CTRL, MCPR_TXB_TXP, 0x03);
  mcpc_bit_modify(t, MCPR_TXB0CTRL + 0x10, MCPR_TXB_TXP, 0x02);
  mcpc_bit_modify(t, MCPR_TXB0CTRL + 0x20, MCPR_TXB_TXP, 0x01);
  rts_together(t, 0x07);
  t->advance_us(t->ctx, ONE_FRAME_US * 4);
  note_tags(t, r, S, "wire.tag-order", MCPC_DATASHEET, "p15 s3.2: TXP decides before buffer number");
}

static void c8(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C8-same-id-varying-dlc";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  load_buffer(t, 0, 0x200, 0, 2);
  load_buffer(t, 1, 0x200, 1, 8);
  load_buffer(t, 2, 0x200, 2, 5);
  rts_together(t, 0x07);
  t->advance_us(t->ctx, ONE_FRAME_US * 4);
  note_tags(t, r, S, "wire.tag-order", MCPC_UNKNOWN, "spec 2 unconfirmed 2026-10-04; the bench arm settles it");
}

static void wait_until(const mcpc_target_t *t, uint64_t target) {
  while (t->now_us(t->ctx) < target) {
    const uint64_t left = target - t->now_us(t->ctx);
    t->advance_us(t->ctx, left > 1000 ? 1000 : left);
  }
}

static void c9(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C9-no-ack";
  static const uint32_t cp[] = {2000, 10000, 50000, 200000, 1000000};
  uint64_t t0;
  int i;
  if (!t->can_withhold_ack(t->ctx)) {
    mcpc_note(r, S, "skipped", "subject cannot withhold ACK", MCPC_NOT_MODELLED,
              "bench: needs a segment with no other node");
    return;
  }
  reset(t);
  into_normal(t);
  t->clear_wire(t->ctx);
  t->set_acknowledged(t->ctx, false);
  load_buffer(t, 0, 0x230, 0, 8);
  rts_together(t, 0x01);
  t0 = t->now_us(t->ctx);
  for (i = 0; i < 5; i++) {
    char key[48];
    wait_until(t, t0 + cp[i]);
    snprintf(key, sizeof key, "TEC.at-%ums", (unsigned)(cp[i] / 1000));
    dec(r, S, key, mcpc_read_reg(t, MCPR_TEC), MCPC_DEFERRED, P47);
  }
  hex8(r, S, "EFLG.final", mcpc_read_reg(t, MCPR_EFLG), MCPC_DEFERRED, P47);
  hex8(r, S, "EFLG.TXBO-set", (uint8_t)((mcpc_read_reg(t, MCPR_EFLG) & MCPR_EFLG_TXBO) ? 1 : 0), MCPC_DEFERRED,
       "p47 s6.7: bus-off reachability is the open question");
  hex8(r, S, "TXB0CTRL.final", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_DEFERRED,
       "TXREQ should still be set: the message is retried forever");
  /* Not s6.2's "nothing delivered": an error-passive chip's flag does not
   * destroy the frame, so a node that does not acknowledge receives every
   * retry from TEC 128 on. The X2 gave a tag 0 per retry (2026-10-14,
   * runs/step4_nohands_20261014T1730). */
  note_tags(t, r, S, "wire.delivered", MCPC_MEASURED,
            "X2 2026-10-14: an error-passive chip's unacknowledged retries reach a non-acknowledging node whole");
  t->set_acknowledged(t->ctx, true);
}

static void c10(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C10-abort";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  load_buffer(t, 0, 0x240, 0, 8);
  load_buffer(t, 1, 0x241, 1, 8);
  rts_together(t, 0x03);
  mcpc_bit_modify(t, MCPR_TXB0CTRL, MCPR_TXB_TXREQ, 0x00);
  t->advance_us(t->ctx, ONE_FRAME_US * 3);
  note_tags(t, r, S, "wire.after-abort-of-waiting", MCPC_DATASHEET,
            "p16 s3.6: clearing TXREQ on a buffer not yet sending drops it");
  hex8(r, S, "TXB0CTRL.after-abort", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_DATASHEET, "p18 Register 3-1");
}

static void c11(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C11-rx-overrun";
  reset(t);
  into_normal(t);
  hex8(r, S, "EFLG.before", mcpc_read_reg(t, MCPR_EFLG), MCPC_DATASHEET, P63);
  mcpc_bit_modify(t, MCPR_EFLG, (uint8_t)(MCPR_EFLG_RX0OVR | MCPR_EFLG_RX1OVR), 0x00);
  hex8(r, S, "EFLG.after-clear", mcpc_read_reg(t, MCPR_EFLG), MCPC_DATASHEET,
       "p63 Table 11-1: EFLG is bit-modifiable");
}

static void c12(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C12-rx-rollover";
  const char *P23 = "p23 s4.1.3 + s4.2.1";
  const char *P26 = "p26 Fig 4-3 (rendered)";
  const char *P68 = "p65 s12.4, p68 Fig 12-3";
  const uint32_t ID = 0x18FF60E5;
  uint8_t got[13], b94[13], e0;
  int i;
  if (!t->can_inject(t->ctx)) {
    mcpc_note(r, S, "not-run", "no sender on the segment", MCPC_UNKNOWN, "Target::canInject");
    return;
  }
  reset(t);
  mcpc_write_reg(t, MCPR_RXB0CTRL, 0x64);
  mcpc_write_reg(t, MCPR_RXB1CTRL, 0x60);
  into_normal(t);
  t->inject_frame(t->ctx, ID, true, 0xA0, 8);
  t->inject_frame(t->ctx, ID, true, 0xB0, 8);
  hex8(r, S, "AB.rx-flags", rx_flags(t), MCPC_DATASHEET, P23);
  hex8(r, S, "AB.RXB0D0", mcpc_read_reg(t, 0x66), MCPC_DATASHEET, P23);
  hex8(r, S, "AB.RXB1D0", mcpc_read_reg(t, 0x76), MCPC_DATASHEET, "p23 s4.2.1: rolls over into RXB1");
  hex8(r, S, "AB.overflow", ovr_flags(t), MCPC_DATASHEET, P26);
  t->cs_low(t->ctx);
  t->transfer(t->ctx, MCPR_OP_READ_RX);
  for (i = 0; i < 13; i++) got[i] = t->transfer(t->ctx, 0);
  t->cs_high(t->ctx);
  hex8(r, S, "takeA.D0-read", got[5], MCPC_DATASHEET, P68);
  hex8(r, S, "takeA.rx-flags", rx_flags(t), MCPC_DATASHEET, "p65 s12.4: RX0IF cleared at CS high");
  t->inject_frame(t->ctx, ID, true, 0xC0, 8);
  hex8(r, S, "C.rx-flags", rx_flags(t), MCPC_DATASHEET, P23);
  hex8(r, S, "C.RXB0D0", mcpc_read_reg(t, 0x66), MCPC_DATASHEET, "p23 s4.1.3 / p26: RXB0 free, so it takes C");
  hex8(r, S, "C.RXB1D0", mcpc_read_reg(t, 0x76), MCPC_DATASHEET, "B is still in RXB1, OLDER than C in RXB0");
  t->inject_frame(t->ctx, ID, true, 0xD0, 8);
  hex8(r, S, "D.overflow", ovr_flags(t), MCPC_DATASHEET, P26);
  hex8(r, S, "D.RXB0D0", mcpc_read_reg(t, 0x66), MCPC_DATASHEET, P26);
  hex8(r, S, "D.RXB1D0", mcpc_read_reg(t, 0x76), MCPC_DATASHEET, P26);
  mcpc_bit_modify(t, MCPR_CANINTF, MCPR_INTF_RX1IF, 0x00);
  t->inject_frame(t->ctx, ID, true, 0xE0, 8);
  hex8(r, S, "E.RXB1D0", mcpc_read_reg(t, 0x76), MCPC_DATASHEET, "p23 s4.1.3: the flag is the lockout");
  t->cs_low(t->ctx);
  t->transfer(t->ctx, (uint8_t)(MCPR_OP_READ_RX | 0x06));
  e0 = t->transfer(t->ctx, 0);
  t->cs_high(t->ctx);
  hex8(r, S, "E.read96-first-byte", e0, MCPC_DATASHEET, P68);
  hex8(r, S, "E.read96-rx-flags", rx_flags(t), MCPC_DATASHEET, P68);
  mcpc_bit_modify(t, MCPR_EFLG, (uint8_t)(MCPR_EFLG_RX0OVR | MCPR_EFLG_RX1OVR), 0x00);
  t->inject_frame(t->ctx, ID, true, 0x90, 8);
  hex8(r, S, "G.overflow", ovr_flags(t), MCPC_UNKNOWN, "silicon decides (D's was RX0OVR)");
  t->cs_low(t->ctx);
  t->transfer(t->ctx, (uint8_t)(MCPR_OP_READ_RX | 0x04));
  for (i = 0; i < 13; i++) b94[i] = t->transfer(t->ctx, 0);
  t->cs_high(t->ctx);
  hex8(r, S, "G.read94-D0", b94[5], MCPC_DATASHEET, "p68 Fig 12-3: 0x94 starts at RXB1SIDH, D0 is the 6th byte");
  hex8(r, S, "G.read94-rx-flags", rx_flags(t), MCPC_UNKNOWN, "re-asserts as after 0x96? (silicon decides)");
  hex8(r, S, "G.read94-then-RXB1D0", mcpc_read_reg(t, 0x76), MCPC_UNKNOWN,
       "the held frame moved in? (silicon decides)");
  mcpc_write_reg(t, MCPR_EFLG, 0x00);
  mcpc_write_reg(t, MCPR_CANINTF, 0x00);
  mcpc_write_reg(t, MCPR_RXB0CTRL, 0x60);
  t->inject_frame(t->ctx, ID, true, 0xF0, 8);
  t->inject_frame(t->ctx, ID, true, 0xF1, 8);
  hex8(r, S, "noBUKT.overflow", ovr_flags(t), MCPC_DATASHEET, P26);
  hex8(r, S, "noBUKT.rx-flags", rx_flags(t), MCPC_DATASHEET, P26);
  hex8(r, S, "noBUKT.RXB0D0", mcpc_read_reg(t, 0x66), MCPC_DATASHEET, P26);
}

typedef struct {
  uint32_t id;
  uint8_t dlc;
  uint8_t tag;
  const char *name;
} held_t;

static void which(const uint8_t b[13], const held_t *hs, int n, char *out, size_t len) {
  int k;
  char d[96], w[64];
  for (k = 0; k < n; k++) {
    mcpc_compare_whole(b, hs[k].id, true, hs[k].dlc, hs[k].tag, d, sizeof d);
    if (!d[0]) {
      snprintf(out, len, "%s", hs[k].name);
      return;
    }
  }
  whole_text(b, w, sizeof w);
  snprintf(out, len, "none whole (%s)", w);
}

static void c13(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C13-held-frames";
  const char *P23 = "p23 s4.1.3 note: the buffer is overwritten with the MAB";
  const uint32_t ID = 0x18FF60E5;
  const held_t H = {0x1ABCD5E7, 6, 0xD5, "H"};
  const held_t P = {0x1BCDE6F8, 6, 0x5A, "P"};
  const held_t Q = {0x1CDEF709, 3, 0x6B, "Q"};
  const held_t X = {0x18FF60E5, 8, 0xA2, "X"};
  const held_t Y = {0x18FF60E5, 8, 0xB2, "Y"};
  held_t all[5];
  uint8_t b[13];
  char s[96], d[96];
  if (!t->can_inject(t->ctx)) {
    mcpc_note(r, S, "not-run", "no sender on the segment", MCPC_UNKNOWN, "Target::canInject");
    return;
  }
  all[0] = X; all[1] = Y; all[2] = P; all[3] = Q; all[4] = H;
  reset(t);
  mcpc_write_reg(t, MCPR_RXB0CTRL, 0x64);
  mcpc_write_reg(t, MCPR_RXB1CTRL, 0x60);
  into_normal(t);
  t->inject_frame(t->ctx, ID, true, 0xA1, 8);
  t->inject_frame(t->ctx, ID, true, 0xB1, 8);
  t->inject_frame(t->ctx, H.id, true, H.tag, H.dlc);
  hex8(r, S, "H.overflow", ovr_flags(t), MCPC_UNKNOWN, "C12 D: RX0OVR on silicon");
  mcpc_bit_modify(t, MCPR_CANINTF, MCPR_INTF_RX1IF, 0x00);
  hex8(r, S, "H.rx-flags-after-free", rx_flags(t), MCPC_UNKNOWN, "C12 E: 0x03");
  read_rx_whole(t, 1, b);
  whole_text(b, s, sizeof s);
  mcpc_note(r, S, "H.read94-whole", s, MCPC_UNKNOWN, "silicon decides");
  mcpc_compare_whole(b, H.id, true, H.dlc, H.tag, d, sizeof d);
  mcpc_note(r, S, "H.read94-intact", d[0] ? d : "intact", MCPC_DATASHEET, P23);
  mcpc_write_reg(t, MCPR_CANINTF, 0x00);
  mcpc_bit_modify(t, MCPR_EFLG, (uint8_t)(MCPR_EFLG_RX0OVR | MCPR_EFLG_RX1OVR), 0x00);
  t->inject_frame(t->ctx, X.id, true, X.tag, X.dlc);
  t->inject_frame(t->ctx, Y.id, true, Y.tag, Y.dlc);
  t->inject_frame(t->ctx, P.id, true, P.tag, P.dlc);
  hex8(r, S, "P.overflow", ovr_flags(t), MCPC_UNKNOWN, "silicon decides");
  mcpc_bit_modify(t, MCPR_EFLG, (uint8_t)(MCPR_EFLG_RX0OVR | MCPR_EFLG_RX1OVR), 0x00);
  t->inject_frame(t->ctx, Q.id, true, Q.tag, Q.dlc);
  hex8(r, S, "Q.overflow", ovr_flags(t), MCPC_UNKNOWN, "silicon decides");
  read_rx_whole(t, 1, b);
  which(b, all, 5, s, sizeof s);
  mcpc_note(r, S, "free1.read94-was", s, MCPC_UNKNOWN, "Y expected");
  hex8(r, S, "free1.rx-flags", rx_flags(t), MCPC_UNKNOWN, "a held frame moved in?");
  read_rx_whole(t, 1, b);
  which(b, all, 5, s, sizeof s);
  mcpc_note(r, S, "free1.moved-in", s, MCPC_UNKNOWN, "the held one (P) or the newest (Q)?");
  hex8(r, S, "free2.rx-flags", rx_flags(t), MCPC_UNKNOWN, "a second held frame moved in?");
  read_rx_whole(t, 1, b);
  which(b, all, 5, s, sizeof s);
  mcpc_note(r, S, "free2.read94", s, MCPC_UNKNOWN, "stale or another held frame");
  read_rx_whole(t, 0, b);
  which(b, all, 5, s, sizeof s);
  mcpc_note(r, S, "rxb0.read90-was", s, MCPC_UNKNOWN, "X expected");
  hex8(r, S, "end.rx-flags", rx_flags(t), MCPC_UNKNOWN, "anything left held?");
}

/* ---- C14: internal loopback (M2's loopback mode, M14) -------------------- */

static void c14(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C14-loopback";
  const char *LB = "section 10: loopback, sent frames received, nothing on the wire";
  const bool withheld = t->can_withhold_ack(t->ctx);
  uint8_t b[13];
  char d[96];
  reset(t);
  mcpc_write_reg(t, MCPR_RXB0CTRL, 0x64);
  mcpc_write_reg(t, MCPR_RXB1CTRL, 0x60);
  into_mode(t, MCPR_MODE_LOOPBACK);
  hex8(r, S, "CANSTAT.mode", (uint8_t)(mcpc_read_reg(t, MCPR_CANSTAT) & MCPR_MODE_MASK), MCPC_RECALLED,
       "REQOP 010 reads back in OPMOD");
  /* With nothing acknowledging where the subject can arrange it, so the
   * frame's return shows loopback needs no acknowledgement. */
  if (withheld) t->set_acknowledged(t->ctx, false);
  mcpc_note(r, S, "ack-withheld", withheld ? "yes" : "no", MCPC_ASSUMED, "subject's segment");
  t->clear_wire(t->ctx);
  load_payload(t, 0, 0x250, 0x3C, 8);
  rts_together(t, 0x01);
  t->advance_us(t->ctx, ONE_FRAME_US);
  hex8(r, S, "status.after", mcpc_read_status(t), MCPC_RECALLED, "TX0IF and RX0IF: sent and received");
  read_rx_whole(t, 0, b);
  mcpc_compare_whole(b, 0x250, false, 8, 0x3C, d, sizeof d);
  mcpc_note(r, S, "RXB0.whole", d[0] ? d : "intact", MCPC_RECALLED, LB);
  hex8(r, S, "TXB0CTRL.after", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_RECALLED, "TXREQ clears on success");
  if (withheld) t->set_acknowledged(t->ctx, true);
  note_tags(t, r, S, "wire.tags", MCPC_RECALLED, LB);
}

/* ---- C15: ABAT (M12) ----------------------------------------------------- */

static void c15(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C15-abat";
  const char *AB = "s3.4: ABAT aborts pending; a frame on the wire completes";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, true);
  t->clear_wire(t->ctx);
  three_loaded(t, 0x260);
  rts_together(t, 0x07);
  mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, MCPR_CANCTRL_ABAT);
  t->advance_us(t->ctx, ONE_FRAME_US * 4);
  note_tags(t, r, S, "wire.tag-order", MCPC_RECALLED, AB);
  hex8(r, S, "TXB0CTRL", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_RECALLED, "ABTF set, TXREQ clear");
  hex8(r, S, "TXB1CTRL", mcpc_read_reg(t, MCPR_TXB0CTRL + 0x10), MCPC_RECALLED, "ABTF set, TXREQ clear");
  hex8(r, S, "TXB2CTRL", mcpc_read_reg(t, MCPR_TXB0CTRL + 0x20), MCPC_RECALLED, "sent: TXREQ clear, no ABTF");
  hex8(r, S, "CANSTAT.mode", (uint8_t)(mcpc_read_reg(t, MCPR_CANSTAT) & MCPR_MODE_MASK), MCPC_RECALLED,
       "ABAT does not change the mode");
  hex8(r, S, "CANCTRL.ABAT", (uint8_t)(mcpc_read_reg(t, MCPR_CANCTRL) & MCPR_CANCTRL_ABAT), MCPC_RECALLED,
       "reads back set");
  t->clear_wire(t->ctx);
  rts_together(t, 0x01);
  t->advance_us(t->ctx, ONE_FRAME_US * 2);
  hex8(r, S, "TXB0CTRL.rts-while-set", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_UNKNOWN,
       "a request while ABAT stays set: aborted at once? (silicon decides)");
  note_tags(t, r, S, "wire.rts-while-set", MCPC_UNKNOWN, "silicon decides");
  mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, 0x00);
  t->clear_wire(t->ctx);
  rts_together(t, 0x01);
  t->advance_us(t->ctx, ONE_FRAME_US * 2);
  note_tags(t, r, S, "wire.after-clear", MCPC_RECALLED, "ABAT cleared: transmission resumes");
}

/* ---- C16: ABAT with nothing acknowledging (M12's restart case) ---------- */

static void c16(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C16-abat-no-ack";
  if (!t->can_withhold_ack(t->ctx)) {
    mcpc_note(r, S, "skipped", "subject cannot withhold ACK", MCPC_NOT_MODELLED,
              "bench: needs a segment with no other node");
    return;
  }
  reset(t);
  into_normal(t);
  t->clear_wire(t->ctx);
  t->set_acknowledged(t->ctx, false);
  load_buffer(t, 0, 0x270, 0, 8);
  rts_together(t, 0x01);
  wait_until(t, t->now_us(t->ctx) + 5000);
  hex8(r, S, "TXB0CTRL.retrying", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_DEFERRED, "TXREQ set: retried");
  mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, MCPR_CANCTRL_ABAT);
  t->advance_us(t->ctx, 1000);
  hex8(r, S, "TXB0CTRL.after-abat", mcpc_read_reg(t, MCPR_TXB0CTRL), MCPC_UNKNOWN,
       "TXREQ clear once the attempt on the wire fails (silicon decides the flags)");
  hex8(r, S, "CANSTAT.mode", (uint8_t)(mcpc_read_reg(t, MCPR_CANSTAT) & MCPR_MODE_MASK), MCPC_RECALLED,
       "still normal: still acknowledging others");
  /* The retries the witness heard while nothing acknowledged: those from
   * TEC 128 on (error-passive; C9). Then the wire is cleared, so the last
   * line holds only what came after acknowledgement returned. Until
   * 2026-12-07 it was not, and the X2's line held these retries. */
  note_tags(t, r, S, "wire.while-withheld", MCPC_UNKNOWN, "the retries from TEC 128 on, whole (C9)");
  t->clear_wire(t->ctx);
  t->set_acknowledged(t->ctx, true);
  t->advance_us(t->ctx, ONE_FRAME_US * 3);
  note_tags(t, r, S, "wire.when-acked-again", MCPC_RECALLED,
            "the aborted frame never reaches a node that returns (M12)");
}

/* ---- C17: the teardown on the chip (M4, M14) ---------------------------- */

/* The delays swept, from the request of three loaded buffers to the
 * teardown: 0 to past one frame time. A frame here (standard identifier,
 * DLC 8) is 111 bits before stuffing, 222 us at 500 kbit/s. */
static const uint32_t k_c17_delay_us[] = {0, 40, 80, 120, 160, 200, 240, 280, 320, 400};
/* The bounded wait for configuration mode, and the pause between CANSTAT
 * reads inside it. On the board one read is three 1 MHz SPI transactions of
 * about 30.5 us each, so the poll period is about 100 us, not 5 us. */
#define C17_WAIT_US 5000u
#define C17_POLL_US 5u

/* The tags since clear_wire(), run-length: "2,1x3,0", "(none)". The
 * bench's listen-only adapter delivers whole valid frames only. An
 * unacknowledged attempt is whole only if the chip is error-passive (TEC
 * 128 or more): an error-active chip's flag destroys it. So the sweep's
 * lines without acknowledgement, all made error-active, are "(none)" (C17 on
 * the X2, 2026-12-05), and run A's give one tag many times over ("2x26",
 * 2026-12-07). */
static void c17_wire(const mcpc_target_t *t, char *out, size_t len) {
  uint8_t tags[64];
  size_t n = t->wire_tags(t->ctx, tags, sizeof tags), i = 0, used = 0;
  if (n == 0) {
    snprintf(out, len, "(none)");
    return;
  }
  out[0] = 0;
  while (i < n && used + 8 < len) {
    size_t j = i;
    int k;
    while (j < n && tags[j] == tags[i]) j++;
    k = (j - i > 1) ? snprintf(out + used, len - used, "%s%ux%u", used ? "," : "", tags[i], (unsigned)(j - i))
                    : snprintf(out + used, len - used, "%s%u", used ? "," : "", tags[i]);
    if (k < 0) break;
    used += (size_t)k;
    i = j;
  }
}

/* The configuration-mode request, then CANSTAT polled until it shows
 * configuration mode or the bounded wait ends. -> the time it took, in us,
 * or -1 if it never did: from the start of the request's own BIT MODIFY
 * (about 122 us on the board) to the start of the read that showed
 * configuration mode, not the moment CANSTAT was sampled. ABAT, if set,
 * stays set. */
static int64_t c17_into_config(const mcpc_target_t *t) {
  const uint64_t t0 = t->now_us(t->ctx);
  mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_MODE_MASK, MCPR_MODE_CONFIG);
  for (;;) {
    const uint64_t now = t->now_us(t->ctx);
    if ((mcpc_read_reg(t, MCPR_CANSTAT) & MCPR_MODE_MASK) == MCPR_MODE_CONFIG) return (int64_t)(now - t0);
    if (now - t0 > C17_WAIT_US) return -1;
    t->advance_us(t->ctx, C17_POLL_US);
  }
}

static void c17_case(const mcpc_target_t *t, mcpc_rec_t *r, uint32_t d, bool ack, bool abat) {
  const char *S = "C17-teardown";
  char key[32], val[64], wire[38];
  int64_t us;
  uint8_t f0, f1, f2;
  mcpc_status_t st = MCPC_UNKNOWN;
  const char *cite = "s3.4, s10.0: silicon decides which frame was on the wire";
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, ack);
  t->clear_wire(t->ctx);
  three_loaded(t, 0x280);
  rts_together(t, 0x07);
  wait_until(t, t->now_us(t->ctx) + d);
  if (abat) mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, MCPR_CANCTRL_ABAT);
  us = c17_into_config(t);
  f0 = mcpc_read_reg(t, MCPR_TXB0CTRL);
  f1 = mcpc_read_reg(t, MCPR_TXB0CTRL + 0x10);
  f2 = mcpc_read_reg(t, MCPR_TXB0CTRL + 0x20);
  /* Clean up a request the chip never took: abort, so the next case starts
   * from a chip that is not retrying. */
  if (us < 0) {
    mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, MCPR_CANCTRL_ABAT);
    t->advance_us(t->ctx, ONE_FRAME_US);
  }
  mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, 0x00);
  if (!ack) t->set_acknowledged(t->ctx, true);
  t->advance_us(t->ctx, ONE_FRAME_US);
  c17_wire(t, wire, sizeof wire);
  /* Without the abort: C17 on the X2 (2026-12-05) overturned s10.0's
   * literal reading ("until all pending message transmissions are
   * complete"). */
  if (!abat) {
    st = MCPC_MEASURED;
    cite = "C17, X2 2026-12-05: mode changes once the attempt on the wire ends; unsent keep TXREQ";
  }
  snprintf(key, sizeof key, "d%03u.%s.%s", (unsigned)d, ack ? "ack" : "noack", abat ? "abat" : "noabat");
  snprintf(val, sizeof val, "wire %s TXB %02X %02X %02X cfg %s", wire, f0, f1, f2, us < 0 ? "no" : "yes");
  mcpc_note(r, S, key, val, st, cite);
  snprintf(key, sizeof key, "d%03u.%s.%s.us", (unsigned)d, ack ? "ack" : "noack", abat ? "abat" : "noabat");
  if (us < 0)
    snprintf(val, sizeof val, "none in %u", (unsigned)C17_WAIT_US);
  else
    snprintf(val, sizeof val, "%lld", (long long)us);
  mcpc_note(r, S, key, val, MCPC_UNKNOWN, "the mode change's time, request to CANSTAT, polled");
}

/* Run A (the charge-interposer reviewer's queue, 2026-12-05): the teardown
 * in the error-passive state. Nothing acknowledges; the three are requested,
 * then after C17_PASSIVE_US (TEC 128 from 10 ms on: C9 on the board) TEC
 * and EFLG are read, then the teardown, with ABAT or not. Three lines: the
 * state before the teardown, then the line and the time as in c17_case.
 * The X2 gave (2026-12-07, runs/c17_passive_7235e291): TEC 128 EFLG 15;
 * configuration mode within one attempt; TXB 08 08 18 without the abort and
 * 40 40 10 with it; and the wire "2x26", the retries made error-passive
 * (C9). The no-abort line is MEASURED; the abort line stays UNKNOWN, as in
 * c17_case. */
#define C17_PASSIVE_US 10000u

static void c17_passive_case(const mcpc_target_t *t, mcpc_rec_t *r, bool abat) {
  const char *S = "C17-teardown";
  const char *ab = abat ? "abat" : "noabat";
  const char *cite = abat ? "s3.4, s10.0: silicon decides which frame was on the wire"
                          : "run A, X2 2026-12-07: error-passive too, the mode changes once the attempt ends";
  char key[32], val[64], wire[38];
  int64_t us;
  uint8_t tec, eflg, f0, f1, f2;
  reset(t);
  into_normal(t);
  t->set_acknowledged(t->ctx, false);
  t->clear_wire(t->ctx);
  three_loaded(t, 0x280);
  rts_together(t, 0x07);
  wait_until(t, t->now_us(t->ctx) + C17_PASSIVE_US);
  tec = mcpc_read_reg(t, MCPR_TEC);
  eflg = mcpc_read_reg(t, MCPR_EFLG);
  if (abat) mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, MCPR_CANCTRL_ABAT);
  us = c17_into_config(t);
  f0 = mcpc_read_reg(t, MCPR_TXB0CTRL);
  f1 = mcpc_read_reg(t, MCPR_TXB0CTRL + 0x10);
  f2 = mcpc_read_reg(t, MCPR_TXB0CTRL + 0x20);
  if (us < 0) {
    mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, MCPR_CANCTRL_ABAT);
    t->advance_us(t->ctx, ONE_FRAME_US);
  }
  mcpc_bit_modify(t, MCPR_CANCTRL, MCPR_CANCTRL_ABAT, 0x00);
  t->set_acknowledged(t->ctx, true);
  t->advance_us(t->ctx, ONE_FRAME_US);
  c17_wire(t, wire, sizeof wire);
  snprintf(key, sizeof key, "passive.noack.%s.state", ab);
  snprintf(val, sizeof val, "TEC %u EFLG %02X", (unsigned)tec, eflg);
  mcpc_note(r, S, key, val, MCPC_UNKNOWN, "before the teardown: TEC 128 and TXEP mean error-passive (p47 s6.7)");
  snprintf(key, sizeof key, "passive.noack.%s", ab);
  snprintf(val, sizeof val, "wire %s TXB %02X %02X %02X cfg %s", wire, f0, f1, f2, us < 0 ? "no" : "yes");
  mcpc_note(r, S, key, val, abat ? MCPC_UNKNOWN : MCPC_MEASURED, cite);
  snprintf(key, sizeof key, "passive.noack.%s.us", ab);
  if (us < 0)
    snprintf(val, sizeof val, "none in %u", (unsigned)C17_WAIT_US);
  else
    snprintf(val, sizeof val, "%lld", (long long)us);
  mcpc_note(r, S, key, val, MCPC_UNKNOWN, "the mode change's time, request to CANSTAT, polled");
}

static void c17(const mcpc_target_t *t, mcpc_rec_t *r) {
  const char *S = "C17-teardown";
  const bool withhold = t->can_withhold_ack(t->ctx);
  size_t i;
  int ack, abat;
  if (!withhold)
    mcpc_note(r, S, "noack-skipped", "subject cannot withhold ACK", MCPC_NOT_MODELLED,
              "bench: needs a segment with no other node");
  for (ack = 1; ack >= 0; ack--) {
    if (!ack && !withhold) continue;
    for (abat = 0; abat <= 1; abat++)
      for (i = 0; i < sizeof k_c17_delay_us / sizeof k_c17_delay_us[0]; i++)
        c17_case(t, r, k_c17_delay_us[i], ack != 0, abat != 0);
  }
  if (withhold)
    for (abat = 0; abat <= 1; abat++) c17_passive_case(t, r, abat != 0);
  t->set_acknowledged(t->ctx, true);
}

/* ---- running ----------------------------------------------------------- */

typedef void (*step_fn)(const mcpc_target_t *, mcpc_rec_t *);
static const struct {
  const char *name;
  step_fn fn;
} k_steps[] = {
    {"C1", c1},   {"C2", c2},   {"C3", c3},   {"C4", c4},   {"C5", c5},   {"C6", c6},
    {"C7", c7},   {"C8", c8},   {"C9", c9},   {"C10", c10}, {"C11", c11}, {"C12", c12},
    {"C13", c13}, {"C14", c14}, {"C15", c15}, {"C16", c16}, {"C17", c17},
};

void mcpc_run(const mcpc_target_t *t, mcpc_rec_t *r) {
  size_t i;
  for (i = 0; i < sizeof k_steps / sizeof k_steps[0]; i++) k_steps[i].fn(t, r);
}

bool mcpc_run_named(const mcpc_target_t *t, mcpc_rec_t *r, const char *name) {
  size_t i;
  if (!strcmp(name, "all")) {
    mcpc_run(t, r);
    return true;
  }
  for (i = 0; i < sizeof k_steps / sizeof k_steps[0]; i++)
    if (!strcmp(name, k_steps[i].name)) {
      k_steps[i].fn(t, r);
      return true;
    }
  return false;
}
