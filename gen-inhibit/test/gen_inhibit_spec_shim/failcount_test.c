/*
 * Spec 6.6 the VCM's failed-start count on the mock-HAL shim: the host half of the spec 12.4
 * row "failed-start count" (user, 2026-12-15, Q96; gen-inhibit/main b70a3ee5), with 0x5A0's
 * 1.0 s freshness window (user, 2026-12-15, Q98; gen-inhibit/main 0d6086c1). Built by
 * build.sh with NN_TEST=failcount_test.c, no switch. The row's force-inhibit clause is
 * force_test.c's fi_failcount (the forceinh build). One case per process
 * (`failcount_test <case>`; no argument lists the cases).
 *
 * What correct looks like comes from the spec, not the product:
 *   6.6: "The inhibit is released when 0x5A0 B5 reads 90 or more, and the release latches."
 *   6.6: "One reading releases, with no debounce."
 *   6.6: "After a key-on with no sleep, the first reading of 90 or more releases again."
 *   6.6: "disable_reason reads fail_count (3; diag schema 12)."
 *   6.6: "If 0x5A0 is lost while live, trip 5 ends the inhibit ... Before the inhibit goes
 *   live, gate condition 11 requires a fresh 0x5A0."
 *   6: the latching releases clear only on a key-on (7.1) or a reboot; "Nothing else clears it."
 *   6.4: a latched release clears the live flag where it latches.
 *   7: freshness, 0x5A0's window 1.0 s (Q98); gate condition 11, arm_block no_fresh_failcount
 *   (18); "The check order": "condition 11 directly after condition 4"; trip 5 with 0x5A0,
 *   and "The evidence rule for trips 3 and 5": whole-bus loss is trip 2.
 *   7.1: a key-on is an actual 0 then an actual 1 on 0x592 B0 bit 4, and clears every latch.
 *   The schema doc (schema 12): 0x7F1 B3 diag_flags (bit0 disabled, bit5 inhibit_live), B4
 *   diag_disable_reason (3 fail_count); 0x7F8 B0 diag_abort_reason (3 bus lost, 16 0x5A0 went
 *   stale), B2 diag_arm_block (6 VCM requesting engine, 12 no fresh 0x639, 18 no fresh 0x5A0).
 *
 * The 0x5A0 frame: B5 the count, the raw byte (no DBC entry); the other bytes the truck's own
 * outside M, 00 00 00 03 00 <B5> 00 00 (the PT-bus witness capture of 2026-12-15).
 *
 * The cases:
 *   fc_89_keeps       live, 2 s of B5 89: live on every read, never disabled, the device's
 *                     0x051 goes on at the rate before it.
 *   fc_90_releases    live at 89, then B5 90: the page reads fail_count, disabled, not live at
 *                     the end of the first round that carried 90; no device 0x051 completes
 *                     after that 0x5A0 was received; the last 0x7F1 reads bit0 set, bit5 clear,
 *                     disable_reason 3.
 *   fc_latch_holds    latched at 90, then 1 s of B5 0 and 1 s of B5 89: still fail_count, not
 *                     live, no device 0x051; then a re-arm (a mode request) with B5 0: still
 *                     fail_count, not live (section 6: nothing else clears it).
 *   fc_keyon_relatch  latched at 95; key off, then key on with B5 still 95 (no sleep): the page
 *                     reads not disabled right after the key-on frame, and fail_count again
 *                     right after the next 0x5A0 (95); never live in between.
 *   fc_keyon_clears   the control: latched at 90; a key cycle with B5 0 after it: live again.
 *   fc_gate_none      armed with the whole interlock set but no 0x5A0: never live in 5 s, and
 *                     the last 0x7F8 reads arm_block 18; then 0x5A0 starts: live within 1 s.
 *   fc_gate_stale     armed, 0x5A0 B5 0 heard for 2.5 s while no 0x639 holds the gate; 0x5A0
 *                     stops, and 0x639 starts once its 1.0 s window is over: never live in 5 s,
 *                     and the last 0x7F8 reads arm_block 18 (a reading heard before is not a
 *                     fresh one); then 0x5A0 comes back: live within 1 s.
 *   fc_gate_order4   no 0x5A0 and no 0x639: arm_block 12 (condition 4 before 11).
 *   fc_gate_order6    no 0x5A0 and the VCM requesting the engine (gen_rpm_ref raw 0x8000 or
 *                     more): arm_block 18 (11 before 6).
 *   fc_stale          live, then 0x5A0 stops while the rest goes on: abort_latched, not live, at
 *                     the end of a round 1.0 s to 1.0 s + two rounds after the last 0x5A0 (the
 *                     first 0x051 after its 1.0 s window, the evidence rule); the last 0x7F8
 *                     reads abort_reason 16; no device 0x051 after the latch.
 *   fc_evidence       live, 0x5A0 stops, the rest goes on 0.8 s, then the whole bus stops 1.5 s:
 *                     no 0x051 after 0x5A0's 1.0 s window, so no trip 5 on it; the latch is
 *                     trip 2, 0x7F8 abort_reason 3 (the evidence rule).
 *   fc_wholebus       live, then the whole bus stops for 1.5 s (0x5A0 with it), then comes back:
 *                     abort_latched with 0x7F8 abort_reason 3 (bus lost, trip 2), not 16.
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "esp_log.h"
#include "can.h"
#include "spec_layer.h"
#include "twai_fake.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS          1000LL
#define GO_LIVE_US  (2500 * MS)    /* spec 6.2's 1.5 s wake guard, and 1 s more */
#define FC_WINDOW_US (1000 * MS)   /* spec 7: 0x5A0's freshness window (Q98) */
#define FRAME_US    1500           /* one frame per 1.5 ms, as the other spec-shim cases */
#define ROUND_US    (7 * FRAME_US) /* a full round: 0x592 0x440 0x411 0x617 0x639 0x5A0 0x051 */

static int g_pass, g_bad, g_void;

static void result(const char *cs, const char *req, const char *v, const char *detail)
{
    printf("RESULT %s %s %s %s\n", cs, req, v, detail);
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
    fflush(stdout);
}

static void judge(const char *cs, const char *req, bool ok, const char *detail)
{
    result(cs, req, ok ? "PASS" : "NOT-AS-SPECIFIED", detail);
}

/* ------------------------------------------------------- the status page -- */

static const char *page(void)
{
    static char buf[8192];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    return buf;
}

static bool is_live(const char *p) { return strstr(p, "\"inhibit_live\":true") != NULL; }
static bool is_disabled(const char *p) { return strstr(p, "\"disabled\":true") != NULL; }
static bool is_latched(const char *p) { return strstr(p, "\"abort_latched\":true") != NULL; }

/* The page's disable_reason string ("" when absent or not a string). */
static const char *reason(const char *p)
{
    static char out[32];
    out[0] = 0;
    const char *q = strstr(p, "\"disable_reason\":\"");
    if (!q) return out;
    q += strlen("\"disable_reason\":\"");
    int i = 0;
    while (q[i] && q[i] != '"' && i < (int)sizeof out - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
    return out;
}

static bool is_fail_count(const char *p) { return !strcmp(reason(p), "fail_count"); }

/* ----------------------------------------------------------- the traffic -- */
/* The interlock set, as force_test.c sends it, encoded per the DBCs run_spec_shim.py checks
 * nonode_test.c's copy against. */
static const uint8_t CONT[8] = { 11 << 2 };
static const uint8_t SOC[8]  = { 0x4E, 0x20 };                       /* 50.00 % */
static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 3 << 4 };         /* Drive */
static const uint8_t VCM[6]  = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };   /* engine-off null */

static uint8_t g_ctr;
static int g_fcount;              /* 0x5A0 B5; < 0: no 0x5A0 in the round */
static bool g_key = true;         /* 0x592 IgnitionKeyState */
static bool g_shift = true;       /* send 0x639 */
static bool g_wants_engine;       /* 0x051 gen_rpm_ref raw 0x83E8, 0x8000 or more: spec 7 condition 6 fails */
static int64_t g_t_fc = -1;       /* when the last 0x5A0 was delivered */

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

static void feed_key(void)
{
    const uint8_t k[8] = { g_key ? 0x10 : 0x00 };
    feed(0x592, k, 8, FRAME_US);
}

/* The rest of a round after the key frame. */
static void round_rest(void)
{
    uint8_t cmd[6];
    feed(0x440, CONT, 8, FRAME_US);
    feed(0x411, SOC, 8, FRAME_US);
    feed(0x617, FLT, 8, FRAME_US);
    if (g_shift) feed(0x639, SHF, 8, FRAME_US);
    if (g_fcount >= 0)
    {
        const uint8_t fc[8] = { 0, 0, 0, 0x03, 0, (uint8_t)g_fcount, 0, 0 };
        g_t_fc = ft_now();
        feed(0x5A0, fc, 8, FRAME_US);
    }
    memcpy(cmd, VCM, sizeof(cmd));
    if (g_wants_engine)
    {
        const unsigned raw = 0x83E8u;            /* gen_rpm_ref, LE */
        cmd[3] = (uint8_t)(raw & 0xFF);
        cmd[4] = (uint8_t)(raw >> 8);
    }
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, FRAME_US);
}

static void round_of(void)
{
    feed_key();
    round_rest();
}

/* What a stretch of rounds showed, read from the page after every round. */
typedef struct
{
    int reads, live, disabled, fail_count;
    int tx_first_half, tx_last_half;        /* the device's 0x051s completed on the wire */
    int64_t t0, t1;
} stretch_t;

static int wire_051_between(int64_t a, int64_t b)
{
    int n = 0;
    for (int i = 0; i < ft_wire_count(); i++)
    {
        const ft_frame_t *f = ft_wire(i);
        if (f->id == 0x051 && !f->foreign && f->t_done >= a && f->t_done < b) n++;
    }
    return n;
}

static stretch_t stretch(int64_t us)
{
    stretch_t s;
    memset(&s, 0, sizeof s);
    s.t0 = ft_now();
    const int64_t end = s.t0 + us;
    while (ft_now() < end)
    {
        round_of();
        const char *p = page();
        s.reads++;
        if (is_live(p)) s.live++;
        if (is_disabled(p)) s.disabled++;
        if (is_fail_count(p)) s.fail_count++;
    }
    s.t1 = ft_now();
    const int64_t mid = s.t0 + (s.t1 - s.t0) / 2;
    s.tx_first_half = wire_051_between(s.t0, mid);
    s.tx_last_half = wire_051_between(mid, s.t1 + 1);
    return s;
}

/* The last frame `id` the device completed in [a, b): its bytes, or false. */
static bool last_frame(uint32_t id, int64_t a, int64_t b, uint8_t out[8])
{
    bool got = false;
    for (int i = 0; i < ft_wire_count(); i++)
    {
        const ft_frame_t *f = ft_wire(i);
        if (f->id == id && !f->foreign && f->t_done >= a && f->t_done < b && f->dlc == 8)
        {
            memcpy(out, f->data, 8);
            got = true;
        }
    }
    return got;
}

static void setup(void)
{
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
    g_fcount = 0;
    g_key = true;
    g_shift = true;
    g_wants_engine = false;
    g_t_fc = -1;
}

static void teardown(void)
{
    static const uint8_t PAD[8] = { 0 };
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_deliver(0x7FF, PAD, 8);
    for (int i = 0; i < 3000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1000);
    ft_stop_worker();
}

/* Run rounds until live, at most `us`; true when live. */
static bool until_live(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end)
    {
        round_of();
        if (is_live(page())) return true;
    }
    return false;
}

/* Arm INHIBIT and run the interlock set until live, then 100 ms more. */
static bool arm_live(const char *cs)
{
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    if (until_live(GO_LIVE_US))
    {
        stretch(100 * MS);
        return true;
    }
    result(cs, "setup", "VOID", "never went live on the interlock set with 0x5A0 B5 0");
    return false;
}

/* Rounds until the page reads fail_count, at most `us`; true when it does. */
static bool until_fail_count(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end)
    {
        round_of();
        if (is_fail_count(page())) return true;
    }
    return is_fail_count(page());
}

/* Live, then B5 `count` until the page reads fail_count (setup for the latch cases). */
static bool latch_at(const char *cs, int count)
{
    char d[200];
    if (!arm_live(cs)) return false;
    g_fcount = count;
    if (until_fail_count(200 * MS)) return true;
    snprintf(d, sizeof d, "B5 %d for 200 ms did not latch fail_count (disable_reason \"%s\")", count, reason(page()));
    result(cs, "setup", "VOID", d);
    return false;
}

/* --------------------------------------------------------------- the cases -- */

static void fc_89_keeps(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        stretch_t s0 = stretch(1000 * MS);
        g_fcount = 89;
        stretch_t s = stretch(2000 * MS);
        snprintf(d, sizeof d, "2 s of 0x5A0 B5 89: %d reads, live on %d, disabled on %d, fail_count on %d (want all, 0, 0)",
                 s.reads, s.live, s.disabled, s.fail_count);
        judge(cs, "keeps_inhibiting", s.reads > 0 && s.live == s.reads && s.disabled == 0 && s.fail_count == 0, d);
        const int before = 2 * s0.tx_last_half;
        snprintf(d, sizeof d, "device 0x051: %d in the last 1 s of B5 89, %d per 1 s at B5 0 before it (want >= 90 %%, > 0)",
                 s.tx_last_half, before);
        judge(cs, "tx_continues", before > 0 && s.tx_last_half > 0 && 10 * s.tx_last_half >= 9 * before, d);
    }
    teardown();
}

static void fc_90_releases(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        g_fcount = 89;
        stretch_t s = stretch(500 * MS);
        if (s.live != s.reads || s.reads == 0)
        {
            result(cs, "setup", "VOID", "not live through 0.5 s of B5 89");
            teardown();
            return;
        }
        g_fcount = 90;
        round_of();
        const int64_t t90 = g_t_fc;                 /* the first 0x5A0 reading 90 */
        const char *p = page();
        snprintf(d, sizeof d, "one round with 0x5A0 B5 90: disable_reason \"%s\", disabled %d, live %d at the end of "
                 "that round (want fail_count, 1, 0)", reason(p), is_disabled(p), is_live(p));
        judge(cs, "releases_at_once", is_fail_count(p) && is_disabled(p) && !is_live(p), d);
        stretch_t a = stretch(1500 * MS);
        const int after = wire_051_between(t90 + 1, a.t1 + 1);
        snprintf(d, sizeof d, "device 0x051 completed after the first B5 90 was received, over 1.5 s more: %d (want 0)",
                 after);
        judge(cs, "tx_stops", after == 0, d);
        uint8_t b[8];
        /* 0x7F1 is one of five pages at 240 ms each, so one every 1.2 s (spec 10) */
        if (!last_frame(0x7F1, t90, a.t1 + 1, b))
            result(cs, "diag", "VOID", "no 0x7F1 from the device after the release");
        else
        {
            snprintf(d, sizeof d, "last 0x7F1 after the release: flags 0x%02x, disable_reason %d (want bit0 set, bit5 "
                     "clear, 3)", b[3], b[4]);
            judge(cs, "diag", (b[3] & 0x01) && !(b[3] & 0x20) && b[4] == 3, d);
        }
    }
    teardown();
}

static void fc_latch_holds(const char *cs)
{
    char d[300];
    setup();
    if (latch_at(cs, 90))
    {
        g_fcount = 0;
        stretch_t a = stretch(1000 * MS);
        g_fcount = 89;
        stretch_t b = stretch(1000 * MS);
        const int reads = a.reads + b.reads, fc = a.fail_count + b.fail_count, live = a.live + b.live;
        const int tx = wire_051_between(a.t0, b.t1 + 1);
        snprintf(d, sizeof d, "latched at 90, then 1 s of B5 0 and 1 s of B5 89: fail_count on %d of %d reads, live on "
                 "%d, device 0x051 %d (want all, 0, 0)", fc, reads, live, tx);
        judge(cs, "holds_when_lower", reads > 0 && fc == reads && live == 0 && tx == 0, d);
        g_fcount = 0;
        gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
        ft_run(1000);
        stretch_t r = stretch(GO_LIVE_US);
        const char *p = page();
        snprintf(d, sizeof d, "then a re-arm (INHIBIT requested again) and 2.5 s of B5 0: disable_reason \"%s\", live on "
                 "%d of %d reads, device 0x051 %d (want fail_count, 0, 0)", reason(p), r.live, r.reads,
                 wire_051_between(r.t0, r.t1 + 1));
        judge(cs, "rearm_keeps", is_fail_count(p) && r.live == 0 && wire_051_between(r.t0, r.t1 + 1) == 0, d);
    }
    teardown();
}

static void fc_keyon_relatch(const char *cs)
{
    char d[300];
    setup();
    if (latch_at(cs, 95))
    {
        stretch(300 * MS);
        g_key = false;
        stretch_t off = stretch(300 * MS);                 /* key off: an actual 0 */
        if (!is_fail_count(page()))
        {
            snprintf(d, sizeof d, "the latch did not hold through the key-off (disable_reason \"%s\")", reason(page()));
            result(cs, "setup", "VOID", d);
            teardown();
            return;
        }
        g_key = true;
        feed_key();                                        /* key on: an actual 1 */
        char after_key[32];
        const char *p = page();
        snprintf(after_key, sizeof after_key, "%s", reason(p));
        const bool dis_after_key = is_disabled(p), live_after_key = is_live(p);
        round_rest();                                      /* ... with 0x5A0 B5 95 in it */
        p = page();
        snprintf(d, sizeof d, "key on with B5 still 95: right after the key-on frame disabled %d (\"%s\"); right after the "
                 "next 0x5A0 (95) disable_reason \"%s\", disabled %d, live %d (want 0, then fail_count, 1, 0)",
                 dis_after_key, after_key, reason(p), is_disabled(p), is_live(p));
        judge(cs, "relatches", !dis_after_key && is_fail_count(p) && is_disabled(p) && !is_live(p), d);
        stretch_t s = stretch(1000 * MS);
        snprintf(d, sizeof d, "live on %d of %d reads in the key-off and the 1 s after the key-on; device 0x051 %d (want "
                 "0, 0)", off.live + s.live + (live_after_key ? 1 : 0), off.reads + s.reads + 1,
                 wire_051_between(off.t0, s.t1 + 1));
        judge(cs, "never_live", off.live + s.live == 0 && !live_after_key && wire_051_between(off.t0, s.t1 + 1) == 0, d);
    }
    teardown();
}

static void fc_keyon_clears(const char *cs)
{
    char d[300];
    setup();
    if (latch_at(cs, 90))
    {
        g_fcount = 0;
        stretch(300 * MS);
        g_key = false;
        stretch(300 * MS);
        g_key = true;
        const bool live = until_live(GO_LIVE_US);
        const char *p = page();
        snprintf(d, sizeof d, "latched at 90, then a key cycle with B5 0: live %d, disable_reason \"%s\" (want 1, none)",
                 live, reason(p));
        judge(cs, "keyon_clears", live && !is_disabled(p), d);
    }
    teardown();
}

/* The last 0x7F8's arm_block over [a, b), or -1. */
static int arm_block(int64_t a, int64_t b)
{
    uint8_t f[8];
    return last_frame(0x7F8, a, b, f) ? f[2] : -1;
}

static void fc_gate_none(const char *cs)
{
    char d[300];
    setup();
    g_fcount = -1;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    stretch_t s = stretch(2 * GO_LIVE_US);
    const int blk = arm_block(s.t0 + GO_LIVE_US, s.t1 + 1);
    snprintf(d, sizeof d, "armed INHIBIT, 5 s of the interlock set with no 0x5A0: live on %d of %d reads, device 0x051 "
             "%d; last 0x7F8 in its second half arm_block %d (want 0, 0, 18 no_fresh_failcount)", s.live, s.reads,
             wire_051_between(s.t0, s.t1 + 1), blk);
    judge(cs, "refuses", s.reads > 0 && s.live == 0 && wire_051_between(s.t0, s.t1 + 1) == 0 && blk == 18, d);
    g_fcount = 0;
    const int64_t t0 = ft_now();
    const bool live = until_live(1000 * MS);
    snprintf(d, sizeof d, "then 0x5A0 B5 0 starts: live %d after %lld ms (want 1, within 1 s)", live,
             (long long)((ft_now() - t0) / MS));
    judge(cs, "goes_live_with_it", live, d);
    teardown();
}

/* Condition 11 asks for a fresh 0x5A0, not for one heard since boot. Added 2026-12-28: E33
 * (no freshness in condition 11) survived every other case, because fc_gate_none never sends
 * a 0x5A0, and a core that has seen no B5 refuses on that alone. */
static void fc_gate_stale(const char *cs)
{
    char d[300];
    setup();
    g_shift = false;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    stretch_t h = stretch(GO_LIVE_US);
    const int64_t t_last = g_t_fc;
    if (h.live != 0 || t_last < 0)
    {
        result(cs, "setup", "VOID", "live with no 0x639, or no 0x5A0 sent");
        teardown();
        return;
    }
    g_fcount = -1;
    while (ft_now() < t_last + FC_WINDOW_US + ROUND_US) round_of();
    g_shift = true;
    stretch_t s = stretch(2 * GO_LIVE_US);
    const int blk = arm_block(s.t0 + GO_LIVE_US, s.t1 + 1);
    snprintf(d, sizeof d, "0x5A0 B5 0 heard, then stopped %lld ms before 0x639 starts: live on %d of %d reads over 5 s, "
             "device 0x051 %d; last 0x7F8 in its second half arm_block %d (want 0, 0, 18 no_fresh_failcount)",
             (long long)((s.t0 - t_last) / MS), s.live, s.reads, wire_051_between(s.t0, s.t1 + 1), blk);
    judge(cs, "refuses", s.reads > 0 && s.live == 0 && wire_051_between(s.t0, s.t1 + 1) == 0 && blk == 18, d);
    g_fcount = 0;
    const int64_t t0 = ft_now();
    const bool live = until_live(1000 * MS);
    snprintf(d, sizeof d, "then 0x5A0 B5 0 comes back: live %d after %lld ms (want 1, within 1 s)", live,
             (long long)((ft_now() - t0) / MS));
    judge(cs, "goes_live_with_it", live, d);
    teardown();
}

/* "The check order": with two conditions failing, arm_block names the first. */
static void gate_order(const char *cs, const char *req, bool no_shift, bool wants_engine, int want, const char *what)
{
    char d[300];
    setup();
    g_fcount = -1;
    g_shift = !no_shift;
    g_wants_engine = wants_engine;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    stretch_t s = stretch(2 * GO_LIVE_US);
    const int blk = arm_block(s.t0 + GO_LIVE_US, s.t1 + 1);
    snprintf(d, sizeof d, "%s: live on %d of %d reads, last 0x7F8 in the second half arm_block %d (want 0, %d)", what,
             s.live, s.reads, blk, want);
    judge(cs, req, s.reads > 0 && s.live == 0 && blk == want, d);
    teardown();
}

static void fc_gate_order4(const char *cs)
{
    gate_order(cs, "cond4_first", true, false, 12, "no 0x5A0 and no 0x639 (condition 4 before condition 11)");
}

static void fc_gate_order6(const char *cs)
{
    gate_order(cs, "cond11_before_6", false, true, 18,
               "no 0x5A0 and gen_rpm_ref raw 0x83E8 (condition 11 before condition 6)");
}

static void fc_stale(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        const int64_t t_last = g_t_fc;
        g_fcount = -1;
        int64_t t_latch = -1;
        const int64_t end = ft_now() + 2 * FC_WINDOW_US;
        while (ft_now() < end)
        {
            round_of();
            if (t_latch < 0 && is_latched(page())) t_latch = ft_now();
        }
        const char *p = page();
        const int64_t dt = t_latch < 0 ? -1 : t_latch - t_last;
        snprintf(d, sizeof d, "0x5A0 stops while live, the rest goes on: abort_latched %d, live %d; first latched read "
                 "%lld us after the last 0x5A0 (want 1, 0, %lld-%lld us: its 1.0 s window, then the next 0x051)",
                 is_latched(p), is_live(p), (long long)dt, (long long)FC_WINDOW_US,
                 (long long)(FC_WINDOW_US + 2 * ROUND_US));
        judge(cs, "trip5", is_latched(p) && !is_live(p) && dt >= FC_WINDOW_US && dt <= FC_WINDOW_US + 2 * ROUND_US, d);
        if (t_latch >= 0)
        {
            const int after = wire_051_between(t_latch, ft_now() + 1);
            snprintf(d, sizeof d, "device 0x051 after the first latched read: %d (want 0)", after);
            judge(cs, "tx_stops", after == 0, d);
            uint8_t b[8];
            if (!last_frame(0x7F8, t_latch, ft_now() + 1, b))
                result(cs, "diag", "VOID", "no 0x7F8 from the device after the latch");
            else
            {
                snprintf(d, sizeof d, "last 0x7F8 after the latch: diag_abort_reason %d (want 16)", b[0]);
                judge(cs, "diag", b[0] == 16, d);
            }
        }
    }
    teardown();
}

/* Spec 7, "The evidence rule for trips 3 and 5": a single signal going stale counts as trip 5
 * only if a 0x051 has been received after that signal's freshness window expired. 0x5A0 stops,
 * the rest goes on for 0.8 s (so 0x051 arrives after 0.5 s but not after 0x5A0's 1.0 s window),
 * then the whole bus stops for 1.5 s and comes back: no 0x051 came after 0x5A0's window expired,
 * so trip 5 must not fire on it, and the latch is trip 2 (0x7F8 abort_reason 3, not 16). Added
 * 2026-12-15: the implementor's E36 (no evidence rule for 0x5A0) and E38 (the evidence test on
 * 0.5 s) survived every other case. */
static void fc_evidence(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        const int64_t t_last = g_t_fc;
        g_fcount = -1;
        while (ft_now() < t_last + 800 * MS) round_of();
        const int64_t t_stop = ft_now();
        const bool latched_before = is_latched(page());
        for (int i = 0; i < 1500; i++) ft_run(1000);       /* 1.5 s of nothing on the bus */
        g_fcount = 0;
        stretch(1500 * MS);
        const char *p = page();
        uint8_t b[8];
        const bool got = last_frame(0x7F8, t_stop + 500 * MS, ft_now() + 1, b);
        snprintf(d, sizeof d, "0x5A0 stops, 0x051 goes on 0.8 s (past 0.5 s, not past 0x5A0's 1.0 s), then the whole "
                 "bus stops 1.5 s: latched before the stop %d; then abort_latched %d, live %d, last 0x7F8 "
                 "diag_abort_reason %d (want 0; 1, 0, 3 bus lost: no 0x051 after 0x5A0's window, so not 16)",
                 latched_before, is_latched(p), is_live(p), got ? b[0] : -1);
        if (!got) result(cs, "evidence", "VOID", d);
        else judge(cs, "evidence", !latched_before && is_latched(p) && !is_live(p) && b[0] == 3, d);
    }
    teardown();
}

static void fc_wholebus(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        const int64_t t_stop = ft_now();
        for (int i = 0; i < 1500; i++) ft_run(1000);       /* 1.5 s of nothing on the bus */
        /* 0x7F8 is one of five pages at 240 ms each, so one every 1.2 s (spec 10) */
        stretch(1500 * MS);
        const char *p = page();
        uint8_t b[8];
        const bool got = last_frame(0x7F8, t_stop + 500 * MS, ft_now() + 1, b);
        snprintf(d, sizeof d, "the whole bus stops for 1.5 s, 0x5A0 with it, then comes back: abort_latched %d, live %d; "
                 "last 0x7F8 diag_abort_reason %d (want 1, 0, 3 bus lost: trip 2, not 16)", is_latched(p), is_live(p),
                 got ? b[0] : -1);
        if (!got) result(cs, "link", "VOID", d);
        else judge(cs, "link", is_latched(p) && !is_live(p) && b[0] == 3, d);
    }
    teardown();
}

/* --------------------------------------------------------------- the main -- */

typedef struct { const char *name; void (*fn)(const char *); } case_t;

static const case_t CASES[] = {
    { "fc_89_keeps", fc_89_keeps },
    { "fc_90_releases", fc_90_releases },
    { "fc_latch_holds", fc_latch_holds },
    { "fc_keyon_relatch", fc_keyon_relatch },
    { "fc_keyon_clears", fc_keyon_clears },
    { "fc_gate_none", fc_gate_none },
    { "fc_gate_stale", fc_gate_stale },
    { "fc_gate_order4", fc_gate_order4 },
    { "fc_gate_order6", fc_gate_order6 },
    { "fc_stale", fc_stale },
    { "fc_evidence", fc_evidence },
    { "fc_wholebus", fc_wholebus },
};
#define N_CASES ((int)(sizeof CASES / sizeof CASES[0]))

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (int i = 0; i < N_CASES; i++) printf("%s\n", CASES[i].name);
        return 0;
    }
    for (int i = 0; i < N_CASES; i++)
    {
        if (strcmp(argv[1], CASES[i].name)) continue;
        CASES[i].fn(CASES[i].name);
        if (g_pass + g_bad + g_void == 0) result(argv[1], "ran", "VOID", "no verdict");
        printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", argv[1], g_pass, g_bad, g_void);
        return (g_bad || g_void) ? 1 : 0;
    }
    fprintf(stderr, "no case %s\n", argv[1]);
    return 2;
}
