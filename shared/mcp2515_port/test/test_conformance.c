/* The conformance sequence (../test_app/main/conformance.c) on the fake.
 * Prints the fake's transcript, the one the board's is diffed against, and
 * checks the DATASHEET and MEASURED lines against what the fake must give,
 * so a model change shows here before it shows on the bench. Moved from
 * the charge-interposer's test_conformance.cpp (843558ae). */
#include <stdio.h>
#include <string.h>

#include "conformance.h"
#include "mcp2515_fake.h"

static int g_fail, g_checks;
static void check(int cond, const char *what) {
  g_checks++;
  printf(cond ? "  ok  %s\n" : "FAIL  %s\n", what);
  if (!cond) g_fail++;
}

/* ---- the fake wearing the target ---------------------------------------- */

static size_t g_wire_mark;

static void f_cs_low(void *c) { (void)c; mcp_fake_cs_low(); }
static uint8_t f_transfer(void *c, uint8_t o) { (void)c; return mcp_fake_transfer(o); }
static void f_cs_high(void *c) { (void)c; mcp_fake_cs_high(); }
static void f_advance(void *c, uint64_t us) { (void)c; mcp_fake_advance_us(us); }
static uint64_t f_now(void *c) { (void)c; return mcp_fake_now_us(); }
/* What the bench's witness receives: every acknowledged frame, and every
 * unacknowledged attempt that failed while the chip was error-passive (its
 * error flag does not destroy the frame). Not an attempt that failed while
 * the chip was error-active. */
static size_t f_tags(void *c, uint8_t *out, size_t max) {
  size_t i, n = 0;
  (void)c;
  for (i = g_wire_mark; i < mcp_fake_wire_count() && n < max; i++) {
    const mcp_fake_wire_t *w = mcp_fake_wire(i);
    if (w->outcome == MCP_FAKE_TX_SENT || (w->outcome == MCP_FAKE_TX_NO_ACK && w->error_passive))
      out[n++] = w->frame.data[0];
  }
  return n;
}
static void f_clear(void *c) { (void)c; g_wire_mark = mcp_fake_wire_count(); }
/* For the can-fails: a witness that receives acknowledged frames only, and
 * a clear that does nothing. */
static size_t f_tags_acked_only(void *c, uint8_t *out, size_t max) {
  size_t i, n = 0;
  (void)c;
  for (i = g_wire_mark; i < mcp_fake_wire_count() && n < max; i++)
    if (mcp_fake_wire(i)->outcome == MCP_FAKE_TX_SENT) out[n++] = mcp_fake_wire(i)->frame.data[0];
  return n;
}
static void f_clear_never(void *c) { (void)c; }
/* A witness that hears retries: the fake's tags, the first one three times. */
static size_t f_tags_retries(void *c, uint8_t *out, size_t max) {
  uint8_t t[64];
  size_t n = f_tags(c, t, sizeof t), i, m = 0;
  for (i = 0; i < n && m < max; i++) {
    out[m++] = t[i];
    if (i == 0 && m + 2 <= max) {
      out[m++] = t[i];
      out[m++] = t[i];
    }
  }
  return m;
}
static bool f_can_withhold(void *c) { (void)c; return true; }
static void f_ack(void *c, bool y) { (void)c; mcp_fake_set_acknowledged(y); }
static bool f_can_inject(void *c) { (void)c; return true; }
static void f_inject(void *c, uint32_t id, bool ext, uint8_t tag, uint8_t dlc) {
  mcp_fake_frame_t f;
  int i;
  (void)c;
  memset(&f, 0, sizeof f);
  f.id = id;
  f.ext = ext;
  f.len = dlc;
  for (i = 0; i < dlc && i < 8; i++) f.data[i] = mcpc_payload_byte(tag, i);
  mcp_fake_deliver(&f);
}

static const mcpc_target_t k_fake = {
    NULL, f_cs_low, f_transfer, f_cs_high, f_advance, f_now, f_tags, f_clear,
    f_can_withhold, f_ack, f_can_inject, f_inject, "fake (shared/mcp2515_port/test)",
};

/* The board's SPI cost per byte, as the fake's SPI clock: the test app sends
 * each byte as its own polling transaction, and C17 on the X2 measured a
 * BIT MODIFY (4 bytes) at 121-122 us, about 30.5 us a byte (bench_c17.txt,
 * 2026-12-05). At this clock the fake's C17 lines match the X2's case by
 * case; C1 to C16 give the same lines at 10 MHz and here. */
#define BOARD_SPI_BYTE_HZ 262295u

static void fresh(void) {
  mcp_fake_power_on(500000, BOARD_SPI_BYTE_HZ);
  g_wire_mark = 0;
}

static mcpc_rec_t g_rec, g_r2;

static void expect(const mcpc_rec_t *r, const char *step, const char *key, const char *want) {
  const char *got = mcpc_value(r, step, key);
  char msg[256];
  if (!got) {
    snprintf(msg, sizeof msg, "%s/%s MISSING from the transcript", step, key);
    check(0, msg);
    return;
  }
  snprintf(msg, sizeof msg, "%s/%s = %s (want %s)", step, key, got, want);
  check(!strcmp(got, want), msg);
}

/* A line whose count is the subject's timing: its form only. */
static void expect_form(const mcpc_rec_t *r, const char *step, const char *key, const char *prefix,
                        const char *suffix) {
  const char *got = mcpc_value(r, step, key);
  const size_t lp = strlen(prefix), ls = strlen(suffix);
  char msg[256];
  snprintf(msg, sizeof msg, "%s/%s = %s (want %s<count>%s)", step, key, got ? got : "MISSING", prefix, suffix);
  check(got && strlen(got) > lp + ls && !strncmp(got, prefix, lp) && !strcmp(got + strlen(got) - ls, suffix),
        msg);
}

/* A comma list of one tag, at least once: "0,0,0". */
static void expect_tag_repeated(const mcpc_rec_t *r, const char *step, const char *key, const char *tag) {
  const char *got = mcpc_value(r, step, key), *p = got;
  const size_t lt = strlen(tag);
  int ok = got != NULL;
  char msg[256];
  while (ok) {
    if (strncmp(p, tag, lt)) ok = 0;
    else if (p[lt] == 0) break;
    else if (p[lt] != ',') ok = 0;
    else p += lt + 1;
  }
  snprintf(msg, sizeof msg, "%s/%s = %s (want tag %s, once or more)", step, key, got ? got : "MISSING", tag);
  check(ok, msg);
}

int main(void) {
  static const char *steps[] = {"C1-reset-defaults", "C2-bit-modify", "C3-read-status-map",
                                "C4-txflags-on-request", "C5-rts-one-instruction", "C6-rts-per-buffer",
                                "C7-txp-priority", "C8-same-id-varying-dlc", "C9-no-ack", "C10-abort",
                                "C11-rx-overrun", "C12-rx-rollover", "C13-held-frames", "C14-loopback",
                                "C15-abat", "C16-abat-no-ack", "C17-teardown"};
  size_t i, open = 0, full;
  char msg[200];

  fresh();
  mcpc_rec_init(&g_rec);
  mcpc_run(&k_fake, &g_rec);
  mcpc_print(&g_rec, k_fake.subject);
  printf("\n--- assertions ---\n");

  expect(&g_rec, "C1-reset-defaults", "CANSTAT.mode", "0x80");
  expect(&g_rec, "C1-reset-defaults", "TXB0CTRL", "0x00");
  expect(&g_rec, "C1-reset-defaults", "CANINTF", "0x00");
  expect(&g_rec, "C1-reset-defaults", "TEC", "0x00");
  expect(&g_rec, "C2-bit-modify", "CANINTF.after-set-TX0IF", "0x04");
  expect(&g_rec, "C2-bit-modify", "CANINTF.after-clear-one", "0xFB");
  expect(&g_rec, "C2-bit-modify", "TXB0SIDH.after-masked-write", "0x22");
  expect(&g_rec, "C2-bit-modify", "TEC.after-direct-write", "0x00");
  expect(&g_rec, "C3-read-status-map", "status.idle", "0x00");
  expect(&g_rec, "C3-read-status-map", "status.TXB0-requested", "0x04");
  expect(&g_rec, "C3-read-status-map", "status.after-complete", "0x08");
  expect(&g_rec, "C3-read-status-map", "CANINTF.after-complete", "0x04");
  /* Silicon (the interposer's step 4 item 8): the write leaves 0x00, as this fake does. */
  expect(&g_rec, "C4-txflags-on-request", "TXB0CTRL.dirtied", "0x00");
  expect(&g_rec, "C4-txflags-on-request", "TXB0CTRL.after-complete", "0x00");
  expect(&g_rec, "C5-rts-one-instruction", "wire.tag-order", "2,1,0");
  expect(&g_rec, "C6-rts-per-buffer", "wire.tag-order", "0,2,1");
  expect(&g_rec, "C7-txp-priority", "wire.tag-order", "0,1,2");
  expect(&g_rec, "C9-no-ack", "TEC.at-1000ms", "128");
  expect(&g_rec, "C9-no-ack", "EFLG.TXBO-set", "0x00");
  expect(&g_rec, "C9-no-ack", "EFLG.final", "0x15");
  /* The retries from TEC 128 on reach the witness whole (the X2, 2026-10-14). */
  expect_tag_repeated(&g_rec, "C9-no-ack", "wire.delivered", "0");
  expect(&g_rec, "C10-abort", "wire.after-abort-of-waiting", "1");
  expect(&g_rec, "C10-abort", "TXB0CTRL.after-abort", "0x40");
  expect(&g_rec, "C12-rx-rollover", "AB.rx-flags", "0x03");
  expect(&g_rec, "C12-rx-rollover", "AB.RXB0D0", "0xA0");
  expect(&g_rec, "C12-rx-rollover", "AB.RXB1D0", "0xB0");
  expect(&g_rec, "C12-rx-rollover", "takeA.D0-read", "0xA0");
  expect(&g_rec, "C12-rx-rollover", "takeA.rx-flags", "0x02");
  expect(&g_rec, "C12-rx-rollover", "C.RXB0D0", "0xC0");
  expect(&g_rec, "C12-rx-rollover", "C.RXB1D0", "0xB0");
  expect(&g_rec, "C12-rx-rollover", "D.overflow", "0x40");
  expect(&g_rec, "C12-rx-rollover", "E.RXB1D0", "0xD0");
  expect(&g_rec, "C12-rx-rollover", "E.read96-first-byte", "0xD0");
  expect(&g_rec, "C12-rx-rollover", "E.read96-rx-flags", "0x03");
  expect(&g_rec, "C12-rx-rollover", "G.read94-D0", "0xE0");
  expect(&g_rec, "C12-rx-rollover", "noBUKT.overflow", "0x40");
  expect(&g_rec, "C12-rx-rollover", "noBUKT.rx-flags", "0x01");
  expect(&g_rec, "C12-rx-rollover", "noBUKT.RXB0D0", "0xF0");
  expect(&g_rec, "C13-held-frames", "H.read94-intact", "intact");
  /* New: the fake's answers, for the board to agree with or correct. */
  expect(&g_rec, "C14-loopback", "CANSTAT.mode", "0x40");
  expect(&g_rec, "C14-loopback", "ack-withheld", "yes");
  expect(&g_rec, "C14-loopback", "status.after", "0x09");
  expect(&g_rec, "C14-loopback", "RXB0.whole", "intact");
  expect(&g_rec, "C14-loopback", "TXB0CTRL.after", "0x00");
  expect(&g_rec, "C14-loopback", "wire.tags", "(none)");
  expect(&g_rec, "C15-abat", "wire.tag-order", "2");
  expect(&g_rec, "C15-abat", "TXB0CTRL", "0x40");
  expect(&g_rec, "C15-abat", "TXB1CTRL", "0x40");
  expect(&g_rec, "C15-abat", "TXB2CTRL", "0x00");
  expect(&g_rec, "C15-abat", "CANSTAT.mode", "0x00");
  expect(&g_rec, "C15-abat", "CANCTRL.ABAT", "0x10");
  expect(&g_rec, "C15-abat", "TXB0CTRL.rts-while-set", "0x40");
  expect(&g_rec, "C15-abat", "wire.rts-while-set", "(none)");
  expect(&g_rec, "C15-abat", "wire.after-clear", "0");
  expect(&g_rec, "C16-abat-no-ack", "TXB0CTRL.retrying", "0x18");
  expect(&g_rec, "C16-abat-no-ack", "TXB0CTRL.after-abat", "0x10");
  expect(&g_rec, "C16-abat-no-ack", "CANSTAT.mode", "0x00");
  /* The 5 ms withheld reach TEC 128, so the witness hears retries; the line
   * after acknowledgement returns holds none of them (the X2's did until
   * the wire was cleared between the two, 2026-12-07). */
  expect_tag_repeated(&g_rec, "C16-abat-no-ack", "wire.while-withheld", "0");
  expect(&g_rec, "C16-abat-no-ack", "wire.when-acked-again", "(none)");
  /* C17, the teardown (M4, M14; the charge-interposer reviewer's item 3b,
   * 2026-12-05): every delay of the sweep, both acknowledgement cases, both
   * abort cases, each the value the X2 gave in bench_c17.txt (the clean
   * build of 6ea50fc0, 2026-12-05 14:23 PST), case by case. The times are
   * the subject's own (SPI and polling), so only their form is checked. */
  {
    static const unsigned delays[] = {0, 40, 80, 120, 160, 200, 240, 280, 320, 400};
    static const char *const ack_noabat[] = {
        "wire 2 TXB 08 08 00 cfg yes",       "wire 2 TXB 08 08 00 cfg yes",
        "wire 2 TXB 08 08 00 cfg yes",       "wire 2,1 TXB 08 00 00 cfg yes",
        "wire 2,1 TXB 08 00 00 cfg yes",     "wire 2,1 TXB 08 00 00 cfg yes",
        "wire 2,1 TXB 08 00 00 cfg yes",     "wire 2,1 TXB 08 00 00 cfg yes",
        "wire 2,1 TXB 08 00 00 cfg yes",     "wire 2,1,0 TXB 00 00 00 cfg yes"};
    static const char *const ack_abat[] = {
        "wire 2 TXB 40 40 00 cfg yes",       "wire 2 TXB 40 40 00 cfg yes",
        "wire 2 TXB 40 40 00 cfg yes",       "wire 2,1 TXB 40 00 00 cfg yes",
        "wire 2,1 TXB 40 00 00 cfg yes",     "wire 2,1 TXB 40 00 00 cfg yes",
        "wire 2,1 TXB 40 00 00 cfg yes",     "wire 2,1 TXB 40 00 00 cfg yes",
        "wire 2,1,0 TXB 00 00 00 cfg yes",   "wire 2,1,0 TXB 00 00 00 cfg yes"};
    static const char *const sfx[] = {"ack.noabat", "ack.abat", "noack.noabat", "noack.abat"};
    size_t k, j;
    for (k = 0; k < sizeof delays / sizeof delays[0]; k++) {
      char key[40];
      const char *v;
      snprintf(key, sizeof key, "d%03u.ack.noabat", delays[k]);
      expect(&g_rec, "C17-teardown", key, ack_noabat[k]);
      snprintf(key, sizeof key, "d%03u.ack.abat", delays[k]);
      if (delays[k] == 320) {
        /* A frame boundary: the X2 gave each of these once (bench_c17.txt
         * and the build before the commit, 2026-12-05). */
        v = mcpc_value(&g_rec, "C17-teardown", key);
        snprintf(msg, sizeof msg, "C17-teardown/%s is one of the X2's two (%s)", key, v ? v : "MISSING");
        check(v && (!strcmp(v, "wire 2,1,0 TXB 00 00 00 cfg yes") || !strcmp(v, "wire 2,1 TXB 40 00 00 cfg yes")),
              msg);
      } else {
        expect(&g_rec, "C17-teardown", key, ack_abat[k]);
      }
      snprintf(key, sizeof key, "d%03u.noack.noabat", delays[k]);
      expect(&g_rec, "C17-teardown", key, "wire (none) TXB 08 08 18 cfg yes");
      snprintf(key, sizeof key, "d%03u.noack.abat", delays[k]);
      expect(&g_rec, "C17-teardown", key, "wire (none) TXB 40 40 10 cfg yes");
      for (j = 0; j < 4; j++) {
        snprintf(key, sizeof key, "d%03u.%s.us", delays[k], sfx[j]);
        v = mcpc_value(&g_rec, "C17-teardown", key);
        snprintf(msg, sizeof msg, "C17-teardown/%s is a time in us (%s)", key, v ? v : "MISSING");
        check(v && v[0] >= '0' && v[0] <= '9', msg);
      }
    }
    /* Run A, the teardown in the error-passive state (the charge-interposer
     * reviewer's queue, 2026-12-05): TEC 128 and TXEP before it, then C17's
     * rule: configuration mode reached, the waiting buffers' flags kept
     * without the abort, ABTF with it, the failed frame TXERR. The X2 gave
     * these, with the wire "2x26" (runs/c17_passive_7235e291, 2026-12-07):
     * the retries made error-passive, a count that is the subject's timing. */
    for (j = 0; j < 2; j++) {
      char key[40];
      const char *v;
      const char *ab = j ? "abat" : "noabat";
      snprintf(key, sizeof key, "passive.noack.%s.state", ab);
      expect(&g_rec, "C17-teardown", key, "TEC 128 EFLG 15");
      snprintf(key, sizeof key, "passive.noack.%s", ab);
      expect_form(&g_rec, "C17-teardown", key, "wire 2x",
                  j ? " TXB 40 40 10 cfg yes" : " TXB 08 08 18 cfg yes");
      snprintf(key, sizeof key, "passive.noack.%s.us", ab);
      v = mcpc_value(&g_rec, "C17-teardown", key);
      snprintf(msg, sizeof msg, "C17-teardown/%s is a time in us (%s)", key, v ? v : "MISSING");
      check(v && v[0] >= '0' && v[0] <= '9', msg);
    }
  }

  {
    uint8_t b[13] = {0};
    char d[96];
    const uint32_t id = 0x1ABCD5E7;
    int k;
    b[0] = (uint8_t)(id >> 21);
    b[1] = (uint8_t)(((id >> 13) & 0xE0) | 0x08 | ((id >> 16) & 0x03));
    b[2] = (uint8_t)(id >> 8);
    b[3] = (uint8_t)id;
    b[4] = 6;
    for (k = 0; k < 6; k++) b[5 + k] = mcpc_payload_byte(0xD5, k);
    mcpc_compare_whole(b, id, true, 6, 0xD5, d, sizeof d);
    check(!d[0], "compare_whole: the frame as injected reads intact");
    mcpc_compare_whole(b, id, true, 6, 0xD6, d, sizeof d);
    check(d[0] != 0, "can-fail: a different payload is refused");
    mcpc_compare_whole(b, id + 1, true, 6, 0xD5, d, sizeof d);
    check(d[0] != 0, "can-fail: a different identifier is refused");
    mcpc_compare_whole(b, id, true, 5, 0xD5, d, sizeof d);
    check(d[0] != 0, "can-fail: a different DLC is refused");
    mcpc_compare_whole(b, id, false, 6, 0xD5, d, sizeof d);
    check(d[0] != 0, "can-fail: a standard frame is refused for an extended one");
  }

  for (i = 0; i < sizeof steps / sizeof steps[0]; i++) {
    size_t j, n = 0;
    for (j = 0; j < g_rec.n; j++)
      if (!strcmp(g_rec.obs[j].step, steps[i])) n++;
    snprintf(msg, sizeof msg, "%s contributed %u transcript lines", steps[i], (unsigned)n);
    check(n > 0, msg);
  }
  for (i = 0; i < g_rec.n; i++)
    if (g_rec.obs[i].status == MCPC_UNKNOWN || g_rec.obs[i].status == MCPC_DEFERRED) open++;
  snprintf(msg, sizeof msg, "%u lines still UNKNOWN or DEFERRED: what the bench is for", (unsigned)open);
  check(open > 0, msg);
  check(g_rec.dropped == 0, "the recorder kept every observation");

  full = g_rec.n;
  fresh();
  mcpc_rec_init(&g_r2);
  check(mcpc_run_named(&k_fake, &g_r2, "C12") && g_r2.n > 0, "run_named(C12) records C12");
  {
    size_t j, other = 0;
    for (j = 0; j < g_r2.n; j++)
      if (strcmp(g_r2.obs[j].step, "C12-rx-rollover")) other++;
    check(other == 0, "...and nothing else");
  }
  check(mcpc_read_reg(&k_fake, 0x2A) == 0x00 && mcpc_read_reg(&k_fake, 0x29) == 0xB5 &&
            mcpc_read_reg(&k_fake, 0x28) == 0x01 && mcp_fake_cnf_bitrate() == 500000,
        "normal mode entered with CNF 00 B5 01: 500 kbit/s at 16 MHz");
  fresh();
  mcpc_rec_init(&g_r2);
  check(mcpc_run_named(&k_fake, &g_r2, "all") && g_r2.n == full, "run_named(all) records the whole sequence");
  fresh();
  mcpc_rec_init(&g_r2);
  check(!mcpc_run_named(&k_fake, &g_r2, "C18") && g_r2.n == 0, "run_named(C18) refused, nothing recorded");

  /* C17's expects can fail: on a chip that follows s10.0's literal reading
   * (the mode waits for every pending frame), the no-abort lines differ
   * from the X2's. */
  fresh();
  mcp_fake_set_mode_wait(MCP_FAKE_MODE_WAIT_ALL_SENT);
  mcpc_rec_init(&g_r2);
  check(mcpc_run_named(&k_fake, &g_r2, "C17") && g_r2.n == 86 && g_r2.dropped == 0,
        "run_named(C17) records its 86 lines");
  {
    const char *v = mcpc_value(&g_r2, "C17-teardown", "d000.noack.noabat");
    const char *w = mcpc_value(&g_r2, "C17-teardown", "d000.ack.noabat");
    const char *p = mcpc_value(&g_r2, "C17-teardown", "passive.noack.noabat");
    /* Each still retrying through the 5 ms wait, so error-passive, so the
     * witness hears retries: the wire part is a count. */
    static const char no_cfg[] = " TXB 08 08 18 cfg no";
    const size_t ln = sizeof no_cfg - 1;
    snprintf(msg, sizeof msg, "can-fail: on s10.0's literal reading, error-passive without the abort "
             "never reaches configuration (%s)", p ? p : "MISSING");
    check(p && !strncmp(p, "wire 2x", 7) && strlen(p) > ln && !strcmp(p + strlen(p) - ln, no_cfg), msg);
    snprintf(msg, sizeof msg, "can-fail: on s10.0's literal reading, no ACK never reaches configuration (%s)",
             v ? v : "MISSING");
    check(v && !strncmp(v, "wire 2x", 7) && strlen(v) > ln && !strcmp(v + strlen(v) - ln, no_cfg), msg);
    snprintf(msg, sizeof msg, "can-fail: on s10.0's literal reading, all three go before configuration (%s)",
             w ? w : "MISSING");
    check(w && strcmp(w, "wire 2,1,0 TXB 00 00 00 cfg yes") == 0, msg);
  }
  /* The wire run-length: a witness that hears a frame's retries (a stand-in
   * here, on an acknowledged case) gives its tag once with a count. */
  {
    mcpc_target_t rt = k_fake;
    rt.wire_tags = f_tags_retries;
    fresh();
    mcpc_rec_init(&g_r2);
    mcpc_run_named(&rt, &g_r2, "C17");
    expect(&g_r2, "C17-teardown", "d400.ack.noabat", "wire 2x3,1,0 TXB 00 00 00 cfg yes");
  }
  /* The witness expects can fail: a witness that receives acknowledged
   * frames only (this file's model until 2026-12-07) gives no retry, which
   * the run A and C9 lines refuse. */
  {
    mcpc_target_t rt = k_fake;
    const char *v, *u;
    rt.wire_tags = f_tags_acked_only;
    fresh();
    mcpc_rec_init(&g_r2);
    mcpc_run_named(&rt, &g_r2, "C17");
    v = mcpc_value(&g_r2, "C17-teardown", "passive.noack.noabat");
    snprintf(msg, sizeof msg, "can-fail: an acknowledged-only witness gives run A's wire as (none) (%s)",
             v ? v : "MISSING");
    check(v && !strcmp(v, "wire (none) TXB 08 08 18 cfg yes"), msg);
    fresh();
    mcpc_rec_init(&g_r2);
    mcpc_run_named(&rt, &g_r2, "C9");
    u = mcpc_value(&g_r2, "C9-no-ack", "wire.delivered");
    snprintf(msg, sizeof msg, "can-fail: ...and C9's as (none) (%s)", u ? u : "MISSING");
    check(u && !strcmp(u, "(none)"), msg);
  }
  /* C16's last line can fail: with the wire never cleared, it holds the
   * retries heard while nothing acknowledged, as the X2's did before the
   * clear (runs/c17_passive_7235e291, "0,0,0,0,0,0"). */
  {
    mcpc_target_t rt = k_fake;
    const char *v;
    rt.clear_wire = f_clear_never;
    fresh();
    mcpc_rec_init(&g_r2);
    mcpc_run_named(&rt, &g_r2, "C16");
    v = mcpc_value(&g_r2, "C16-abat-no-ack", "wire.when-acked-again");
    snprintf(msg, sizeof msg, "can-fail: C16 with the wire never cleared gives retries after the return (%s)",
             v ? v : "MISSING");
    check(v && v[0] == '0', msg);
  }

  if (g_fail) {
    printf("\ntest_conformance: %d of %d checks FAILED\n", g_fail, g_checks);
    return 1;
  }
  printf("\ntest_conformance: all %d checks OK\n", g_checks);
  return 0;
}
