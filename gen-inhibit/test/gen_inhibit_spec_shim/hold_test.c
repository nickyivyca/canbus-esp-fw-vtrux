/*
 * Spec 6.7 the hold, and gate condition 11's B5 clause, on the mock-HAL shim: the host half
 * of the spec 12.4 row "hold" (user, 2026-12-16, Q99 to Q104; gen-inhibit/main 69ca7cd7).
 * Built by build.sh with NN_TEST=hold_test.c, no switch: the hold is in every build. One case
 * per process (`hold_test <case>`; no argument lists the cases).
 *
 * What correct looks like comes from the spec, not the product:
 *   6.7: "The hold makes the inhibit skip the 6.6 release for the rest of the key cycle."
 *   6.7: "POST /gen_inhibit_hold?on=1 turns it on, and on=0 turns it off ... The worker
 *   applies the change, as it applies a mode request (section 3)."
 *   6.7: "Off at boot, and every key-on turns it off (7.1)."
 *   6.7: "Every other release still applies: 6.1 M mode and 6.2 low SoC. So do 6.3, the arm
 *   gate, every trip and 7.1."
 *   6.7: "Turning the hold on does not clear a 6.6 latch (Q101)."
 *   6.7: "When the hold is turned off, the next B5 reading of 90 or more latches 6.6."
 *   6.7: "The status page carries hold (0 or 1) (11). On CAN, diag_flags2 bit4 hold (diag
 *   schema 13)."
 *   7, gate condition 11: "0x5A0 fresh ... and its latest B5 below 90, unless the hold (6.7)
 *   is on. While B5 is 90 or more, arm_block reads fail_count_high (19). Why: after a key-on
 *   with B5 still 90 or more, the device must not go live until the next 0x5A0 latches 6.6."
 *   3: "A request not taken within 1 s of the setter's call is withdrawn and refused with a
 *   reason, and never applied later."
 *   6.6 / 6.4: a latched release sets disabled and disable_reason (fail_count, m_mode,
 *   low_soc), clears the live flag, and the device's 0x051 stops.
 *   The schema doc (schema 13): 0x7F8 B0 diag_abort_reason (2 VCM fault, 5 engine turning,
 *   16 0x5A0 went stale), B1 diag_flags2 bit4 hold, B2 diag_arm_block (19 failed-start count
 *   90 or more); 0x7F1 B3 diag_flags (bit0 disabled, bit5 inhibit_live), B4
 *   diag_disable_reason (3 fail_count).
 *
 * The request is the call POST /gen_inhibit_hold makes: esp_err_t gen_inhibit_set_hold(bool
 * on), declared in gen_inhibit.h in every build (the implementor's batch ae85a1e0, its
 * results those of gen_inhibit_set_force()). It is declared weak here, so a build without it
 * still links, and every case that needs it is NOT AS SPECIFIED ("no hold request").
 *
 * The page's arm_block: spec 11 does not fix its form, so an integer 19 or the name
 * fail_count_high (spec 7) or the schema 13 text ("failed-start count 90 or more") counts.
 *
 * The cases:
 *   hd_boot        the page reads hold 0 at boot; live, then B5 90 latches fail_count at
 *                  once (the hold is off at boot by its effect too).
 *   hd_page        in OFF: 0 at boot, 1 after on=1, 1 after a second on=1, 0 after on=0;
 *                  each request answers ESP_OK.
 *   hd_on_90       hold on, live, then 2 s of B5 95: fail_count never, live on every read,
 *                  the device's 0x051 goes on at the rate before it; the last 0x7F8 reads
 *                  diag_flags2 bit4 set, and 0x7F1 bit0 clear, bit5 set, disable_reason 0.
 *   hd_m           hold on, live at B5 95, then shift 4: m_mode latches, 0x051 stops.
 *   hd_soc         hold on, live at B5 95, then 0x411 at 20.00 %: low_soc latches.
 *   hd_trip1       hold on, live at B5 95, then 0x617 B7 0xCA: abort_latched, 0x051 stops,
 *                  0x7F8 diag_abort_reason 2.
 *   hd_trip4       the same with GENE_RotSpd 1000 rpm: trip 4 latches 0.3 s to 0.3 s + two
 *                  rounds after the first such 0x054, 0x7F8 diag_abort_reason 5.
 *   hd_trip5       hold on, live at B5 95, then 0x5A0 stops: trip 5, 0x7F8 abort_reason 16.
 *   hd_keyon       hold on, live through 1 s of B5 95; key off, then key on: the page reads
 *                  hold 0 right after the key-on frame, and fail_count right after the next
 *                  0x5A0 (95).
 *   hd_off         hold on, live through 1 s of B5 95, then on=0: the page reads hold 0, and
 *                  fail_count by the end of the next round (95).
 *   hd_latched     live, B5 90 latches fail_count; then on=1: page hold 1, and 1 s of B5 95
 *                  then 1 s of B5 0: fail_count on every read, never live, no device 0x051.
 *   hd_gate_held   hold on in OFF, then armed INHIBIT with B5 95 from the first round: live
 *                  within 2.5 s, and 2 s more: live on every read, fail_count never.
 *   hd_gate_19     latched at 95; key off, key on, then rounds with no 0x5A0 for 0.9 s (its
 *                  last B5, 95, stays fresh in its 1.0 s window): never live, the page's
 *                  arm_block reads 19 at the end of the gap; then 0x5A0 95: fail_count.
 *   hd_gate_90     the same at B5 90, condition 11's boundary ("90 or more").
 *   hd_gate_ctl    the control for hd_gate_19: the same with B5 back to 0 before the key
 *                  cycle: live within the 0.9 s gap (the gap itself holds nothing back).
 *   hd_no_b5       armed with 0x5A0 at DLC 5 from boot (fresh, but no B5): never live in 3 s,
 *                  arm_block 18 at the end; then DLC 8 with B5 0: live within 1 s.
 *   hd_no_b5_held  the same with the hold on: the hold waives only the B5 test.
 *   hd_diag        live at B5 0: 0x7F8 diag_flags2 bit4 clear; on=1: set; on=0: clear (each
 *                  over 1.5 s, one 0x7F8 every 1.2 s, spec 10).
 *   hd_not_taken   the worker held through the call: on=1 is refused 1-1.1 s after it, and
 *                  never applied (the page still reads hold 0 after the worker runs 300 ms).
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS. Gen-inhibit tester, 2026-12-16.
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

#define MS           1000LL
#define GO_LIVE_US   (2500 * MS)   /* spec 6.2's 1.5 s wake guard, and 1 s more */
#define FC_WINDOW_US (1000 * MS)   /* spec 7: 0x5A0's freshness window (Q98) */
#define FRAME_US     1500          /* one frame per 1.5 ms, as the other spec-shim cases */
#define ROUND_US     (8 * FRAME_US)
#define TRIP4_RPM    1000
#define TRIP4_HOLD_US (300 * MS)                    /* spec 7 trip 4: sustained 0.3 s */
#define TRIP4_LATE_US (TRIP4_HOLD_US + 2 * ROUND_US)
#define SHIFT_DRIVE  3
#define SHIFT_M      4
#define SOC_OK       5000          /* 50.00 % */
#define SOC_LOW      2000          /* 20.00 %, under spec 6.2's 21.00 % */

esp_err_t gen_inhibit_set_hold(bool on) __attribute__((weak));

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

/* The page's string field `key` ("" when absent or not a string). */
static const char *str_field(const char *p, const char *key, char *out, size_t n)
{
    char pat[48];
    out[0] = 0;
    snprintf(pat, sizeof pat, "\"%s\":\"", key);
    const char *q = strstr(p, pat);
    if (!q) return out;
    q += strlen(pat);
    size_t i = 0;
    while (q[i] && q[i] != '"' && i < n - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
    return out;
}

static const char *reason(const char *p)
{
    static char out[32];
    return str_field(p, "disable_reason", out, sizeof out);
}

static bool is_fail_count(const char *p) { return !strcmp(reason(p), "fail_count"); }

/* hold as spec 11 gives it: -1 absent, 0 or 1, -2 any other text. */
static int hold_val(const char *p)
{
    const char *q = strstr(p, "\"hold\":");
    if (!q) return -1;
    q += strlen("\"hold\":");
    if ((q[0] == '0' || q[0] == '1') && (q[1] == ',' || q[1] == '}' || q[1] == ' ')) return q[0] - '0';
    return -2;
}

/* The page's arm_block: true when it is `num`, by number, by its spec 7 name or by its schema
 * doc text. `seen` gets what the page says, for the detail line. */
static bool arm_block_is(const char *p, int num, const char *name, const char *text, char *seen, size_t n)
{
    const char *q = strstr(p, "\"arm_block\":");
    snprintf(seen, n, "absent");
    if (!q) return false;
    q += strlen("\"arm_block\":");
    if (*q == '"')
    {
        char s[48];
        size_t i = 0;
        q++;
        while (q[i] && q[i] != '"' && i < sizeof s - 1) { s[i] = q[i]; i++; }
        s[i] = 0;
        snprintf(seen, n, "\"%s\"", s);
        return atoi(s) == num || !strcmp(s, name) || !strncmp(s, text, strlen(text));
    }
    const long v = strtol(q, NULL, 10);
    snprintf(seen, n, "%ld", v);
    return v == num;
}

/* Condition 11's B5 clause (19), and condition 11 not met at all (18). */
static bool arm_block_19(const char *p, char *seen, size_t n)
{
    return arm_block_is(p, 19, "fail_count_high", "failed-start count 90 or more", seen, n);
}

static bool arm_block_18(const char *p, char *seen, size_t n)
{
    return arm_block_is(p, 18, "no_fresh_failcount", "no fresh 0x5A0", seen, n);
}

/* ----------------------------------------------------------- the traffic -- */
/* The interlock set, as force_test.c sends it, with the key, the shift position, the SoC
 * and 0x5A0's B5 chosen per round. 0x411 bms_soc_hires is 14 bits big-endian from B0 bit 7,
 * 0.01 %. 0x5A0: B5 the count, the raw byte (no DBC entry), the other bytes the truck's own
 * outside M, 00 00 00 03 00 <B5> 00 00 (the PT-bus witness capture of 2026-12-15). */
static const uint8_t CONT[8] = { 11 << 2 };
static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t VCM[6]  = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };   /* engine-off null */

static uint8_t g_ctr;
static int g_fcount;              /* 0x5A0 B5; < 0: no 0x5A0 in the round */
static uint8_t g_fc_dlc;          /* 0x5A0's DLC: 8, or 5 for a frame too short to carry B5 */
static bool g_key;                /* 0x592 IgnitionKeyState */
static int g_shift;
static int g_soc;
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

/* The rest of a round after the key frame, with the 0x617 fault byte and, when rpm >= 0, a
 * 0x054 carrying GENE_RotSpd (B0-B1 little-endian, raw = rpm + 32767; BO_ 84, 5 bytes). */
static void round_rest_ex(uint8_t flt_b7, int rpm)
{
    uint8_t s[8] = { (uint8_t)((g_soc >> 6) & 0xFF), (uint8_t)((g_soc & 0x3F) << 2) };
    uint8_t sh[8] = { 0, 0, 0, 0, 0, 0, (uint8_t)(g_shift << 4) };
    uint8_t f[8];
    uint8_t cmd[6];
    memcpy(f, FLT, sizeof f);
    f[7] = flt_b7;
    feed(0x440, CONT, 8, FRAME_US);
    feed(0x411, s, 8, FRAME_US);
    feed(0x617, f, 8, FRAME_US);
    feed(0x639, sh, 8, FRAME_US);
    if (g_fcount >= 0)
    {
        const uint8_t fc[8] = { 0, 0, 0, 0x03, 0, (uint8_t)g_fcount, 0, 0 };
        g_t_fc = ft_now();
        feed(0x5A0, fc, g_fc_dlc, FRAME_US);
    }
    if (rpm >= 0)
    {
        const unsigned raw = (unsigned)(rpm + 32767);
        uint8_t g[5] = { (uint8_t)(raw & 0xFF), (uint8_t)(raw >> 8), 0, 0, 0 };
        feed(0x054, g, 5, FRAME_US);
    }
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, FRAME_US);
}

static void round_rest(void) { round_rest_ex(FLT[7], -1); }

static void round_of(void)
{
    feed_key();
    round_rest();
}

/* What a stretch of rounds showed, read from the page after every round. */
typedef struct
{
    int reads, live, disabled, fail_count, m_mode, low_soc;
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
        if (!strcmp(reason(p), "m_mode")) s.m_mode++;
        if (!strcmp(reason(p), "low_soc")) s.low_soc++;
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
    g_fc_dlc = 8;
    g_key = true;
    g_shift = SHIFT_DRIVE;
    g_soc = SOC_OK;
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
    char d[200];
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    if (until_live(GO_LIVE_US))
    {
        stretch(100 * MS);
        return true;
    }
    snprintf(d, sizeof d, "never went live on the interlock set in Drive with 0x5A0 B5 %d", g_fcount);
    result(cs, "setup", "VOID", d);
    return false;
}

/* One request, as POST /gen_inhibit_hold?on=<on> makes it; judged ESP_OK. */
static bool hold(const char *cs, bool on)
{
    char d[200];
    if (!gen_inhibit_set_hold)
    {
        judge(cs, "request", false, "the build has no hold request (gen_inhibit_set_hold)");
        return false;
    }
    const esp_err_t e = gen_inhibit_set_hold(on);
    ft_run(1000);
    snprintf(d, sizeof d, "on=%d answered %d (want ESP_OK, %d)", on ? 1 : 0, (int)e, (int)ESP_OK);
    if (e != ESP_OK)
    {
        judge(cs, "request", false, d);
        return false;
    }
    return true;
}

/* hold on the page must read `want`. */
static void page_hold(const char *cs, const char *req, int want, const char *when)
{
    char d[200];
    const int v = hold_val(page());
    snprintf(d, sizeof d, "%s: hold %s (want %d)", when, v == -1 ? "absent" : v == -2 ? "not 0 or 1" : v ? "1" : "0",
             want);
    judge(cs, req, v == want, d);
}

/* Hold on, live, then 1 s of B5 95 with the inhibit still live (setup for the cases that go
 * on from a held count). */
static bool held_live(const char *cs)
{
    char d[200];
    if (!hold(cs, true) || !arm_live(cs)) return false;
    g_fcount = 95;
    stretch_t s = stretch(1000 * MS);
    if (s.reads == 0 || s.live != s.reads || s.fail_count)
    {
        snprintf(d, sizeof d, "the hold did not keep the inhibit live through 1 s of B5 95 (live on %d of %d reads, "
                 "fail_count on %d)", s.live, s.reads, s.fail_count);
        result(cs, "setup", "VOID", d);
        return false;
    }
    return true;
}

/* --------------------------------------------------------------- the cases -- */

static void hd_boot(const char *cs)
{
    char d[300];
    setup();
    page_hold(cs, "boot_page", 0, "at boot, no request made");
    if (arm_live(cs))
    {
        g_fcount = 90;
        round_of();
        const char *p = page();
        snprintf(d, sizeof d, "no request since boot, one round with 0x5A0 B5 90: disable_reason \"%s\", live %d (want "
                 "fail_count, 0)", reason(p), is_live(p));
        judge(cs, "boot_releases", is_fail_count(p) && !is_live(p), d);
    }
    teardown();
}

static void hd_page(const char *cs)
{
    setup();
    page_hold(cs, "boot", 0, "at boot");
    if (hold(cs, true)) page_hold(cs, "on", 1, "after on=1");
    if (hold(cs, true)) page_hold(cs, "on_again", 1, "after a second on=1");
    if (hold(cs, false)) page_hold(cs, "off", 0, "after on=0");
    teardown();
}

static void hd_on_90(const char *cs)
{
    char d[300];
    setup();
    if (hold(cs, true) && arm_live(cs))
    {
        page_hold(cs, "page_on", 1, "live, hold on");
        stretch_t s0 = stretch(1000 * MS);
        g_fcount = 95;
        stretch_t s = stretch(2000 * MS);
        snprintf(d, sizeof d, "hold on, 2 s of 0x5A0 B5 95: %d reads, live on %d, disabled on %d, fail_count on %d (want "
                 "all, 0, 0)", s.reads, s.live, s.disabled, s.fail_count);
        judge(cs, "no_release", s.reads > 0 && s.live == s.reads && s.disabled == 0 && s.fail_count == 0, d);
        const int before = 2 * s0.tx_last_half;
        snprintf(d, sizeof d, "device 0x051: %d in the last 1 s of B5 95, %d per 1 s at B5 0 before it (want >= 90 %%, "
                 "> 0)", s.tx_last_half, before);
        judge(cs, "tx_continues", before > 0 && s.tx_last_half > 0 && 10 * s.tx_last_half >= 9 * before, d);
        uint8_t b[8];
        /* 0x7F1 and 0x7F8 are two of five pages at 240 ms each, so each comes every 1.2 s */
        if (!last_frame(0x7F8, s.t0 + 500 * MS, s.t1 + 1, b))
            result(cs, "diag_hold", "VOID", "no 0x7F8 from the device in the last 1.5 s of B5 95");
        else
        {
            snprintf(d, sizeof d, "last 0x7F8 at B5 95: diag_flags2 0x%02x, arm_block %d (want bit4 set, 0)", b[1], b[2]);
            judge(cs, "diag_hold", (b[1] & 0x10) && b[2] == 0, d);
        }
        if (!last_frame(0x7F1, s.t0 + 500 * MS, s.t1 + 1, b))
            result(cs, "diag_live", "VOID", "no 0x7F1 from the device in the last 1.5 s of B5 95");
        else
        {
            snprintf(d, sizeof d, "last 0x7F1 at B5 95: flags 0x%02x, disable_reason %d (want bit0 clear, bit5 set, 0)",
                     b[3], b[4]);
            judge(cs, "diag_live", !(b[3] & 0x01) && (b[3] & 0x20) && b[4] == 0, d);
        }
    }
    teardown();
}

static void hd_m(const char *cs)
{
    char d[300];
    setup();
    if (held_live(cs))
    {
        g_shift = SHIFT_M;
        stretch_t s = stretch(1000 * MS);
        const char *p = page();
        snprintf(d, sizeof d, "hold on, B5 95, then 1 s of shift 4: disable_reason \"%s\", disabled %d, live %d; device "
                 "0x051 in the last half %d (want m_mode, 1, 0, 0)", reason(p), is_disabled(p), is_live(p),
                 s.tx_last_half);
        judge(cs, "m_latches", !strcmp(reason(p), "m_mode") && is_disabled(p) && !is_live(p) && s.tx_last_half == 0, d);
    }
    teardown();
}

static void hd_soc(const char *cs)
{
    char d[300];
    setup();
    if (held_live(cs))
    {
        g_soc = SOC_LOW;
        stretch_t s = stretch(1000 * MS);
        const char *p = page();
        snprintf(d, sizeof d, "hold on, B5 95, then 1 s of 0x411 at 20.00 %%: disable_reason \"%s\", disabled %d, live "
                 "%d; device 0x051 in the last half %d (want low_soc, 1, 0, 0)", reason(p), is_disabled(p), is_live(p),
                 s.tx_last_half);
        judge(cs, "low_soc_latches",
              !strcmp(reason(p), "low_soc") && is_disabled(p) && !is_live(p) && s.tx_last_half == 0, d);
    }
    teardown();
}

/* Trips 1 and 4 with the hold keeping the inhibit live at B5 95 (as force_test.c's
 * fi_trip_case does with force holding it through shift 4). */
static void trip_case(const char *cs, int trip)
{
    char d[300];
    setup();
    if (held_live(cs))
    {
        const int64_t t_first = ft_now();
        int64_t t_latch = -1, t_last_live = -1;
        while (ft_now() < t_first + 1500 * MS)
        {
            feed_key();
            if (trip == 4) round_rest_ex(FLT[7], TRIP4_RPM);
            else round_rest_ex(0xCA, -1);
            const char *p = page();
            if (is_live(p)) t_last_live = ft_now();
            if (t_latch < 0 && is_latched(p)) t_latch = ft_now();
        }
        const int64_t t_end = ft_now();
        const char *p = page();
        snprintf(d, sizeof d, "hold on, B5 95, %s: abort_latched %d, live %d at %lld ms (want 1, 0)",
                 trip == 4 ? "GENE_RotSpd 1000 rpm" : "0x617 B7 0xCA", is_latched(p), is_live(p),
                 (long long)((t_end - t_first) / MS));
        judge(cs, "latches", is_latched(p) && !is_live(p), d);
        if (t_latch >= 0)
        {
            const int after = wire_051_between(t_latch, t_end + 1);
            snprintf(d, sizeof d, "device 0x051 after the page first read abort_latched (+%lld ms): %d (want 0)",
                     (long long)((t_latch - t_first) / MS), after);
            judge(cs, "tx_stops", after == 0, d);
            if (trip == 4)
            {
                const int64_t dt = t_latch - t_first;
                snprintf(d, sizeof d, "latched %lld us after the first 0x054 at %d rpm; live last read at +%lld us "
                         "(want %lld-%lld us: sustained 0.3 s, then at most two rounds)", (long long)dt, TRIP4_RPM,
                         (long long)(t_last_live - t_first), (long long)TRIP4_HOLD_US, (long long)TRIP4_LATE_US);
                judge(cs, "debounce", dt >= TRIP4_HOLD_US && dt <= TRIP4_LATE_US, d);
            }
            uint8_t b[8];
            if (!last_frame(0x7F8, t_latch, t_end + 1, b))
                result(cs, "diag", "VOID", "no 0x7F8 from the device after the latch");
            else
            {
                const int want = trip == 4 ? 5 : 2;
                snprintf(d, sizeof d, "last 0x7F8 after the latch: diag_abort_reason %d (want %d)", b[0], want);
                judge(cs, "diag", b[0] == want, d);
            }
        }
    }
    teardown();
}

static void hd_trip1(const char *cs) { trip_case(cs, 1); }
static void hd_trip4(const char *cs) { trip_case(cs, 4); }

static void hd_trip5(const char *cs)
{
    char d[300];
    setup();
    if (held_live(cs))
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
        snprintf(d, sizeof d, "hold on, B5 95, then 0x5A0 stops while the rest goes on: abort_latched %d, live %d; first "
                 "latched read %lld us after the last 0x5A0 (want 1, 0, %lld-%lld us)", is_latched(p), is_live(p),
                 (long long)dt, (long long)FC_WINDOW_US, (long long)(FC_WINDOW_US + 2 * ROUND_US));
        judge(cs, "trip5", is_latched(p) && !is_live(p) && dt >= FC_WINDOW_US && dt <= FC_WINDOW_US + 2 * ROUND_US, d);
        uint8_t b[8];
        if (t_latch < 0 || !last_frame(0x7F8, t_latch, ft_now() + 1, b))
            result(cs, "diag", "VOID", "no 0x7F8 from the device after the latch");
        else
        {
            snprintf(d, sizeof d, "last 0x7F8 after the latch: diag_abort_reason %d (want 16)", b[0]);
            judge(cs, "diag", b[0] == 16, d);
        }
    }
    teardown();
}

static void hd_keyon(const char *cs)
{
    char d[300];
    setup();
    if (held_live(cs))
    {
        g_key = false;
        stretch_t off = stretch(300 * MS);                 /* key off: an actual 0 */
        if (off.fail_count)
        {
            result(cs, "setup", "VOID", "fail_count latched in the key-off with the hold on");
            teardown();
            return;
        }
        g_key = true;
        feed_key();                                        /* key on: an actual 1 */
        const int h = hold_val(page());
        round_rest();                                      /* ... with 0x5A0 B5 95 in it */
        const char *p = page();
        snprintf(d, sizeof d, "hold on, key off, key on with B5 95: hold %d right after the key-on frame; right after the "
                 "next 0x5A0 (95) disable_reason \"%s\", live %d (want 0, then fail_count, 0)", h, reason(p), is_live(p));
        judge(cs, "keyon_ends_hold", h == 0 && is_fail_count(p) && !is_live(p), d);
    }
    teardown();
}

static void hd_off(const char *cs)
{
    char d[300];
    setup();
    if (held_live(cs) && hold(cs, false))
    {
        const int h = hold_val(page());
        round_of();
        const char *p = page();
        snprintf(d, sizeof d, "hold on, B5 95, then on=0: hold %d; after the next round (B5 95) disable_reason \"%s\", "
                 "live %d (want 0, fail_count, 0)", h, reason(p), is_live(p));
        judge(cs, "off_releases", h == 0 && is_fail_count(p) && !is_live(p), d);
    }
    teardown();
}

static void hd_latched(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        g_fcount = 90;
        round_of();
        if (!is_fail_count(page()))
        {
            snprintf(d, sizeof d, "B5 90 with the hold off did not latch fail_count (disable_reason \"%s\")",
                     reason(page()));
            result(cs, "setup", "VOID", d);
        }
        else if (hold(cs, true))
        {
            page_hold(cs, "page_on", 1, "fail_count latched, then on=1");
            g_fcount = 95;
            stretch_t a = stretch(1000 * MS);
            g_fcount = 0;
            stretch_t b = stretch(1000 * MS);
            const int reads = a.reads + b.reads, fc = a.fail_count + b.fail_count, live = a.live + b.live;
            const int tx = wire_051_between(a.t0, b.t1 + 1);
            snprintf(d, sizeof d, "hold on after the latch, 1 s of B5 95 then 1 s of B5 0: fail_count on %d of %d reads, "
                     "live on %d, device 0x051 %d (want all, 0, 0)", fc, reads, live, tx);
            judge(cs, "latch_stays", reads > 0 && fc == reads && live == 0 && tx == 0, d);
        }
    }
    teardown();
}

static void hd_gate_held(const char *cs)
{
    char d[300];
    setup();
    if (hold(cs, true))
    {
        g_fcount = 95;
        gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
        ft_run(1000);
        const int64_t t0 = ft_now();
        const bool live = until_live(GO_LIVE_US);
        snprintf(d, sizeof d, "hold on, armed INHIBIT with 0x5A0 B5 95 from the first round: live %d after %lld ms, "
                 "disable_reason \"%s\" (want 1 within 2.5 s, none)", live, (long long)((ft_now() - t0) / MS),
                 reason(page()));
        judge(cs, "goes_live", live && !is_disabled(page()), d);
        if (live)
        {
            stretch_t s = stretch(2000 * MS);
            snprintf(d, sizeof d, "2 s more of B5 95: live on %d of %d reads, fail_count on %d (want all, 0)", s.live,
                     s.reads, s.fail_count);
            judge(cs, "stays_live", s.reads > 0 && s.live == s.reads && s.fail_count == 0, d);
        }
    }
    teardown();
}

/* Gate condition 11's B5 clause after a key-on. Latched at `count`, B5 then `after` until the
 * key cycle, a key cycle, then rounds with no 0x5A0 for `gap_us` (its last B5 stays fresh),
 * then 0x5A0 `after` again. Returns the gap's stretch and the page's arm_block at its end. */
typedef struct { bool ok; stretch_t gap; bool block19; char block[64]; } keyon_gap_t;

static keyon_gap_t keyon_gap(const char *cs, int count, int after, int64_t gap_us)
{
    keyon_gap_t r;
    memset(&r, 0, sizeof r);
    if (!arm_live(cs)) return r;
    g_fcount = count;
    round_of();
    if (!is_fail_count(page()))
    {
        result(cs, "setup", "VOID", "the first B5 at 90 or more did not latch fail_count");
        return r;
    }
    g_fcount = after;
    stretch(300 * MS);
    g_key = false;
    stretch(300 * MS);
    g_key = true;
    g_fcount = -1;
    r.gap = stretch(gap_us);
    r.block19 = arm_block_19(page(), r.block, sizeof r.block);
    r.ok = true;
    return r;
}

static void gate_b5_case(const char *cs, int count)
{
    char d[300];
    setup();
    keyon_gap_t r = keyon_gap(cs, count, count, 900 * MS);
    if (r.ok)
    {
        snprintf(d, sizeof d, "latched at %d, key cycle with B5 still %d, then 0.9 s with no 0x5A0 (its last B5 still "
                 "fresh): live on %d of %d reads, device 0x051 %d; arm_block at the end %s (want 0, 0, 19 "
                 "fail_count_high)", count, count, r.gap.live, r.gap.reads, wire_051_between(r.gap.t0, r.gap.t1 + 1),
                 r.block);
        judge(cs, "refuses_19", r.gap.reads > 0 && r.gap.live == 0 && wire_051_between(r.gap.t0, r.gap.t1 + 1) == 0
              && r.block19, d);
        g_fcount = count;
        round_of();
        const char *p = page();
        snprintf(d, sizeof d, "then 0x5A0 B5 %d: disable_reason \"%s\", live %d (want fail_count, 0)", count, reason(p),
                 is_live(p));
        judge(cs, "next_latches", is_fail_count(p) && !is_live(p), d);
    }
    teardown();
}

static void hd_gate_19(const char *cs) { gate_b5_case(cs, 95); }
/* 7 condition 11: "While B5 is 90 or more": the boundary. Added 2026-12-16: the implementor's
 * E44 (the gate's test "more than 90") survived every other case. */
static void hd_gate_90(const char *cs) { gate_b5_case(cs, 90); }

static void hd_gate_ctl(const char *cs)
{
    char d[300];
    setup();
    keyon_gap_t r = keyon_gap(cs, 90, 0, 900 * MS);
    if (r.ok)
    {
        snprintf(d, sizeof d, "latched at 90, B5 0 before the key cycle, then 0.9 s with no 0x5A0 (its last B5 0 still "
                 "fresh): live on %d of %d reads (want > 0: the gap alone holds nothing back)", r.gap.live, r.gap.reads);
        judge(cs, "control", r.gap.live > 0, d);
    }
    teardown();
}

/* Gate condition 11 needs "its latest B5", and 7: "never-seen is never fresh". 0x5A0 at DLC 5
 * from boot is fresh but carries no B5, so there is no latest B5 to be below 90: the gate
 * refuses, arm_block 18 (19 is "B5 90 or more"), and the hold, which waives only the B5 test,
 * does not change that (the gen-inhibit reviewer, 2026-12-16, with aacbdbb9). Then DLC 8 with
 * B5 0: live. */
static void no_b5_case(const char *cs, bool held)
{
    char d[300], blk[64];
    setup();
    if (!held || hold(cs, true))
    {
        g_fc_dlc = 5;
        gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
        ft_run(1000);
        stretch_t s = stretch(GO_LIVE_US + 500 * MS);
        const bool b18 = arm_block_18(page(), blk, sizeof blk);
        snprintf(d, sizeof d, "hold %s, armed INHIBIT, 3 s of 0x5A0 at DLC 5 (no B5): live on %d of %d reads, device "
                 "0x051 %d; arm_block at the end %s (want 0, 0, 18 no_fresh_failcount)", held ? "on" : "off", s.live,
                 s.reads, wire_051_between(s.t0, s.t1 + 1), blk);
        judge(cs, "refuses", s.reads > 0 && s.live == 0 && wire_051_between(s.t0, s.t1 + 1) == 0 && b18, d);
        g_fc_dlc = 8;
        const int64_t t0 = ft_now();
        const bool live = until_live(1000 * MS);
        snprintf(d, sizeof d, "then 0x5A0 at DLC 8, B5 0: live %d after %lld ms (want 1, within 1 s)", live,
                 (long long)((ft_now() - t0) / MS));
        judge(cs, "goes_live_with_b5", live, d);
    }
    teardown();
}

static void hd_no_b5(const char *cs) { no_b5_case(cs, false); }
static void hd_no_b5_held(const char *cs) { no_b5_case(cs, true); }

static void hd_diag(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs))
    {
        const char *when[3] = { "hold off since boot", "after on=1", "after on=0" };
        for (int i = 0; i < 3; i++)
        {
            if (i > 0 && !hold(cs, i == 1)) break;
            const int64_t t0 = ft_now();
            stretch(1500 * MS);
            uint8_t b[8];
            /* 0x7F8 is one of five pages at 240 ms each, so one every 1.2 s */
            if (!last_frame(0x7F8, t0 + 100 * MS, ft_now() + 1, b))
            {
                result(cs, "diag_flags2", "VOID", "no 0x7F8 from the device in 1.4 s");
                break;
            }
            const bool want = i == 1;
            snprintf(d, sizeof d, "%s: last 0x7F8 diag_flags2 0x%02x, page hold %d (want bit4 %s, %d)", when[i], b[1],
                     hold_val(page()), want ? "set" : "clear", want ? 1 : 0);
            judge(cs, i == 0 ? "boot" : i == 1 ? "on" : "off", (((b[1] & 0x10) != 0) == want) &&
                  hold_val(page()) == (want ? 1 : 0), d);
        }
    }
    teardown();
}

/* Spec 3: "A request not taken within 1 s of the setter's call is withdrawn and refused with a
 * reason, and never applied later." The worker is held off (ft_hold_worker) through the call. */
static void hd_not_taken(const char *cs)
{
    char d[300];
    setup();
    page_hold(cs, "before", 0, "at boot");
    if (!gen_inhibit_set_hold)
    {
        judge(cs, "request", false, "the build has no hold request (gen_inhibit_set_hold)");
        teardown();
        return;
    }
    ft_hold_worker(true);
    const int64_t t0 = ft_now();
    const esp_err_t e = gen_inhibit_set_hold(true);
    const int64_t took = ft_now() - t0;
    ft_hold_worker(false);
    snprintf(d, sizeof d, "worker held through the call: on=1 answered %d after %lld us (want not ESP_OK, %d, after "
             "1-1.1 s)", (int)e, (long long)took, (int)ESP_OK);
    judge(cs, "refused", e != ESP_OK && took >= 1000 * MS && took < 1100 * MS, d);
    for (int i = 0; i < 300; i++) ft_run(1000);
    page_hold(cs, "never_applied", 0, "the worker then ran 300 ms");
    teardown();
}

/* --------------------------------------------------------------- the main -- */

typedef struct { const char *name; void (*fn)(const char *); } case_t;

static const case_t CASES[] = {
    { "hd_boot", hd_boot },
    { "hd_page", hd_page },
    { "hd_on_90", hd_on_90 },
    { "hd_m", hd_m },
    { "hd_soc", hd_soc },
    { "hd_trip1", hd_trip1 },
    { "hd_trip4", hd_trip4 },
    { "hd_trip5", hd_trip5 },
    { "hd_keyon", hd_keyon },
    { "hd_off", hd_off },
    { "hd_latched", hd_latched },
    { "hd_gate_held", hd_gate_held },
    { "hd_gate_19", hd_gate_19 },
    { "hd_gate_90", hd_gate_90 },
    { "hd_gate_ctl", hd_gate_ctl },
    { "hd_no_b5", hd_no_b5 },
    { "hd_no_b5_held", hd_no_b5_held },
    { "hd_diag", hd_diag },
    { "hd_not_taken", hd_not_taken },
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
