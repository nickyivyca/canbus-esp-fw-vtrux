/*
 * Spec 6.5 force-inhibit on the mock-HAL shim: the host half of the spec 12.4 row
 * "force-inhibit" (user, 2026-12-13, Q91; gen-inhibit/main 7ea77353; the gen-inhibit
 * reviewer's job of 2026-12-13). Built by build.sh with NN_TEST=force_test.c twice:
 * with host_env.FORCE_BUILD_ARGS (-DGI_FORCE_INHIBIT=1, the forceinh variant's switch)
 * for the fi_* cases, and without it for fi_absent. One case per process
 * (`force_test <case>`; no argument lists the cases of this build).
 *
 * What correct looks like comes from the spec, not the product:
 *   6.5: "While force-inhibit is on, shift_lever_pos == 4 does not latch the 6.1
 *   release. Nothing else changes: the 6.2 low-SoC release, the 6.3 suppression, every
 *   arm gate condition, every trip and the 7.1 key gate still apply. In PASSIVE, the dry
 *   run ignores M mode in the same way."
 *   6.5: "An m_mode latch set before force-inhibit is turned on stays latched."
 *   6.5: "It is off at boot, and every key-on turns it off (7.1)."
 *   6.5 / 11: the page carries force_inhibit, 1 while force-inhibit is on, 0 otherwise,
 *   in the forceinh build only; "Other builds do not carry the field."
 *   6.5: "Nothing changes on CAN": while live with force on, 0x7F1 reads shift_pos 4 and
 *   disable_reason 0 (the schema doc: B3 bit5 inhibit_live, B4 disable_reason 0 none,
 *   1 m_mode, 2 low_soc, B5 shift_pos).
 *   6.4 / 6.1 / 6.2: a latched release sets disabled and disable_reason, clears the live
 *   flag, and the device's 0x051 stops.
 *   7.1: a key-on is an actual 0 then an actual 1 on 0x592 B0 bit 4; a device live with
 *   nothing latched stays live through a key cycle.
 *
 * The request is the call POST /gen_inhibit_force makes (the implementor's answer,
 * 2026-12-13): esp_err_t gen_inhibit_set_force(bool on), declared in gen_inhibit.h in the
 * forceinh build only. It is declared weak here, so a forceinh build without it still
 * links, and every case that needs it is NOT AS SPECIFIED ("no force-inhibit request").
 *
 * The cases (forceinh build):
 *   fi_boot        the page reads force_inhibit 0 at boot; then live in Drive, a stretch
 *                  of shift 4 latches m_mode (force reads off at boot by its effect too).
 *   fi_page        in OFF: 0 at boot, 1 after on=1, 1 after a second on=1, 0 after on=0;
 *                  each request answers ESP_OK.
 *   fi_on_m        force on, live in Drive, 2 s of shift 4: m_mode never latches, the
 *                  inhibit stays live, the device's 0x051 continues at the Drive rate,
 *                  and 0x7F1 reads live, shift_pos 4, disable_reason 0.
 *   fi_off_m       force on, then off, live in Drive, shift 4: m_mode latches.
 *   fi_soc         force on, live in Drive, 0x411 at 20.00 %: low_soc latches, the
 *                  device's 0x051 stops.
 *   fi_keyon       force on, live in Drive, shift 4 held off by force (setup), then a key
 *                  cycle in Drive: the page reads force_inhibit 0, and shift 4 latches
 *                  m_mode.
 *   fi_latched     live in Drive, shift 4 latches m_mode; force on; Drive, then shift 4
 *                  again: m_mode stays latched, not live, no 0x051 from the device.
 *   fi_passive     force on, PASSIVE would-be live in Drive, 2 s of shift 4: m_mode never
 *                  latches, would-be live stays.
 *   fi_passive_off as fi_passive with no force request: m_mode latches (the control that
 *                  shows the PASSIVE case reaches the release).
 *   fi_not_taken   the worker applies the change (6.5, spec 3): with the worker held through
 *                  the call, on=1 is refused 1-1.1 s after it, and never applied later
 *                  (the page still reads 0 after the worker runs 300 ms).
 *   fi_trip4       "a miss still stands down" (12.4 row, user, 2026-12-13, ef07d179): force
 *                  on, live through shift 4, then GENE_RotSpd 1000 rpm: trip 4 latches
 *                  0.3 s to 0.3 s + two rounds (324 ms) after the first such 0x054, live
 *                  ends, no device 0x051 after,
 *                  0x7F8 diag_abort_reason 5.
 *   fi_trip1       the same with 0x617 B7 = 0xCA: trip 1 latches, live ends, no device 0x051
 *                  after, 0x7F8 diag_abort_reason 2.
 *   fi_passive_trip4 the PASSIVE case of a miss (b91e4a22, user, 2026-12-13): force on,
 *                  would-be live through shift 4 (would_tx rising), then GENE_RotSpd 1000 rpm:
 *                  trip 4 latches 300-324 ms after, and would_tx stops at the latch.
 *   fi_failcount   spec 6.6, "Force-inhibit (6.5) does not stop this release" (12.4 row
 *                  "failed-start count", Q96): force on, live through 1 s of shift 4 held by
 *                  force (setup), then 0x5A0 B5 90: fail_count latches at once (by the end of
 *                  that round), live ends, no device 0x051 after, 0x7F1 disable_reason 3.
 * The plain build:
 *   fi_absent      the page has no force_inhibit key, at boot and live in INHIBIT.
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

#if GI_FORCE_INHIBIT
esp_err_t gen_inhibit_set_force(bool on) __attribute__((weak));
#endif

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
__attribute__((unused)) static bool has_key(const char *p, const char *k)
{
    char t[64];
    snprintf(t, sizeof t, "\"%s\":", k);
    return strstr(p, t) != NULL;
}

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

/* force_inhibit as spec 11 gives it: -1 absent, 0 or 1, -2 any other text. */
__attribute__((unused)) static int force_val(const char *p)
{
    const char *q = strstr(p, "\"force_inhibit\":");
    if (!q) return -1;
    q += strlen("\"force_inhibit\":");
    if ((q[0] == '0' || q[0] == '1') && (q[1] == ',' || q[1] == '}' || q[1] == ' ')) return q[0] - '0';
    return -2;
}

/* ----------------------------------------------------------- the traffic -- */
/* The interlock set, as decide_test.c sends it, with the key, the shift position and the
 * SoC chosen per round. 0x411 bms_soc_hires is 14 bits big-endian from B0 bit 7, 0.01 %. */
static const uint8_t CONT[8]   = { 11 << 2 };
static const uint8_t FLT[8]    = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t VCM[6]    = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };
#define SHIFT_DRIVE 3
#define SHIFT_M     4
#define SOC_OK      5000           /* 50.00 % */
#define SOC_LOW     2000           /* 20.00 %, under spec 6.2's 21.00 % */

static uint8_t g_ctr;
/* 0x5A0 B5, the VCM's failed-start count, sent every round (spec 6.6, gate condition 11;
 * Q96). No DBC entry: the truck's own bytes outside M, 00 00 00 03 00 <B5> 00 00 (witness
 * capture, 2026-12-15). 0 unless a case sets it. */
static uint8_t g_fcount;

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

/* One round with the 0x617 fault byte and, when rpm >= 0, a 0x054 carrying GENE_RotSpd
 * (B0-B1 little-endian, raw = rpm + 32767; the published powertrain DBC, BO_ 84, 5 bytes). */
static void round_ex(bool key, int shift, int soc, uint8_t flt_b7, int rpm)
{
    const int64_t us = 1500;
    uint8_t k[8] = { key ? 0x10 : 0x00 };
    uint8_t s[8] = { (uint8_t)((soc >> 6) & 0xFF), (uint8_t)((soc & 0x3F) << 2) };
    uint8_t sh[8] = { 0, 0, 0, 0, 0, 0, (uint8_t)(shift << 4) };
    uint8_t fc[8] = { 0, 0, 0, 0x03, 0, g_fcount, 0, 0 };
    uint8_t f[8];
    uint8_t cmd[6];
    memcpy(f, FLT, sizeof f);
    f[7] = flt_b7;
    feed(0x592, k, 8, us);
    feed(0x440, CONT, 8, us);
    feed(0x411, s, 8, us);
    feed(0x617, f, 8, us);
    feed(0x639, sh, 8, us);
    feed(0x5A0, fc, 8, us);
    if (rpm >= 0)
    {
        const unsigned raw = (unsigned)(rpm + 32767);
        uint8_t g[5] = { (uint8_t)(raw & 0xFF), (uint8_t)(raw >> 8), 0, 0, 0 };
        feed(0x054, g, 5, us);
    }
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, us);
}

static void round_of(bool key, int shift, int soc) { round_ex(key, shift, soc, FLT[7], -1); }

/* What a stretch of rounds showed, read from the page after every round. */
typedef struct
{
    int reads, live, disabled, m_mode, low_soc;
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

static stretch_t stretch(int64_t us, bool key, int shift, int soc)
{
    stretch_t s;
    memset(&s, 0, sizeof s);
    s.t0 = ft_now();
    const int64_t end = s.t0 + us;
    while (ft_now() < end)
    {
        round_of(key, shift, soc);
        const char *p = page();
        s.reads++;
        if (is_live(p)) s.live++;
        if (is_disabled(p)) s.disabled++;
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
__attribute__((unused)) static bool last_frame(uint32_t id, int64_t a, int64_t b, uint8_t out[8])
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

__attribute__((unused)) static bool last_7f1(int64_t a, int64_t b, uint8_t out[8])
{
    return last_frame(0x7F1, a, b, out);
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

/* Arm `mode` and run the interlock set in Drive until (would-be) live, then 100 ms more. */
static bool arm_live(const char *cs, gen_inhibit_mode_t mode)
{
    gen_inhibit_set_mode(mode, 500);
    ft_run(1000);
    const int64_t end = ft_now() + GO_LIVE_US;
    while (ft_now() < end)
    {
        round_of(true, SHIFT_DRIVE, SOC_OK);
        if (is_live(page()))
        {
            stretch(100 * MS, true, SHIFT_DRIVE, SOC_OK);
            return true;
        }
    }
    result(cs, "setup", "VOID", "never went (would-be) live on the interlock set in Drive");
    return false;
}

#if GI_FORCE_INHIBIT
/* One request, as POST /gen_inhibit_force?on=<on> makes it; judged ESP_OK. */
static bool force(const char *cs, bool on)
{
    char d[200];
    if (!gen_inhibit_set_force)
    {
        judge(cs, "request", false, "the forceinh build has no force-inhibit request (gen_inhibit_set_force)");
        return false;
    }
    const esp_err_t e = gen_inhibit_set_force(on);
    ft_run(1000);
    snprintf(d, sizeof d, "on=%d answered %d (want ESP_OK, %d)", on ? 1 : 0, (int)e, (int)ESP_OK);
    if (e != ESP_OK)
    {
        judge(cs, "request", false, d);
        return false;
    }
    return true;
}

/* force_inhibit on the page must read `want`. */
static void page_force(const char *cs, const char *req, int want, const char *when)
{
    char d[200];
    const int v = force_val(page());
    snprintf(d, sizeof d, "%s: force_inhibit %s (want %d)", when,
             v == -1 ? "absent" : v == -2 ? "not 0 or 1" : v ? "1" : "0", want);
    judge(cs, req, v == want, d);
}

/* A stretch of shift 4 that must latch m_mode: latched, disabled, not live by its end, and
 * no 0x051 from the device in its last half. */
static void judge_m_latches(const char *cs, const char *req, const stretch_t *s, const char *when)
{
    char d[300];
    const char *p = page();
    const bool ok = !strcmp(reason(p), "m_mode") && is_disabled(p) && !is_live(p) && s->tx_last_half == 0;
    snprintf(d, sizeof d, "%s: after %lld ms of shift 4, disable_reason \"%s\", disabled %d, live %d; device 0x051 "
             "in the last half %d (want m_mode, 1, 0, 0)", when, (long long)((s->t1 - s->t0) / MS), reason(p),
             is_disabled(p), is_live(p), s->tx_last_half);
    judge(cs, req, ok, d);
}

static void fi_boot(const char *cs)
{
    setup();
    page_force(cs, "boot_page", 0, "at boot, no request made");
    if (arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        stretch_t s = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
        judge_m_latches(cs, "boot_m_latches", &s, "no request since boot");
    }
    teardown();
}

static void fi_page(const char *cs)
{
    setup();
    page_force(cs, "boot", 0, "at boot");
    if (force(cs, true)) page_force(cs, "on", 1, "after on=1");
    if (force(cs, true)) page_force(cs, "on_again", 1, "after a second on=1");
    if (force(cs, false)) page_force(cs, "off", 0, "after on=0");
    teardown();
}

static void fi_on_m(const char *cs)
{
    char d[300];
    setup();
    if (force(cs, true) && arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        page_force(cs, "page_on", 1, "live, force on");
        stretch_t s0 = stretch(1000 * MS, true, SHIFT_DRIVE, SOC_OK);
        stretch_t s = stretch(2000 * MS, true, SHIFT_M, SOC_OK);
        snprintf(d, sizeof d, "%d reads over 2 s of shift 4: m_mode on %d, disabled on %d", s.reads, s.m_mode,
                 s.disabled);
        judge(cs, "no_m_latch", s.reads > 0 && s.m_mode == 0 && s.disabled == 0, d);
        snprintf(d, sizeof d, "live on %d of %d reads", s.live, s.reads);
        judge(cs, "live", s.reads > 0 && s.live == s.reads, d);
        /* the device's 0x051 continues: the last second of shift 4 against the last half
         * second of Drive before it, scaled to the same length */
        const int drive = 2 * s0.tx_last_half;
        snprintf(d, sizeof d, "device 0x051: %d in the last 1 s of shift 4, %d per 1 s of Drive before it (want >= "
                 "90 %%, > 0)", s.tx_last_half, drive);
        judge(cs, "tx_continues", drive > 0 && s.tx_last_half > 0 && 10 * s.tx_last_half >= 9 * drive, d);
        uint8_t b[8];
        /* 0x7F1 is one of five pages at 240 ms each, so one every 1.2 s (spec 10) */
        if (!last_7f1(s.t0 + 500 * MS, s.t1 + 1, b))
            result(cs, "diag", "VOID", "no 0x7F1 from the device in the last 1.5 s of shift 4");
        else
        {
            snprintf(d, sizeof d, "last 0x7F1 in shift 4: flags 0x%02x (bit5 live), disable_reason %d, shift_pos %d "
                     "(want bit5 set, 0, 4)", b[3], b[4], b[5]);
            judge(cs, "diag", (b[3] & 0x20) && b[4] == 0 && b[5] == 4, d);
        }
    }
    teardown();
}

/* 6.5: "The worker applies the change, as it applies a mode request (section 3)." Spec 3: "A
 * request not taken within 1 s of the setter's call is withdrawn and refused with a reason, and
 * never applied later." The worker is held off (ft_hold_worker) through the call: the request
 * must not answer ESP_OK, the refusal must come 1-1.1 s after the call, and after the worker
 * then runs for 300 ms the page must still read force_inhibit 0. */
static void fi_not_taken(const char *cs)
{
    char d[300];
    setup();
    page_force(cs, "before", 0, "at boot");
    if (!gen_inhibit_set_force)
    {
        judge(cs, "request", false, "the forceinh build has no force-inhibit request (gen_inhibit_set_force)");
        teardown();
        return;
    }
    ft_hold_worker(true);
    const int64_t t0 = ft_now();
    const esp_err_t e = gen_inhibit_set_force(true);
    const int64_t took = ft_now() - t0;
    ft_hold_worker(false);
    snprintf(d, sizeof d, "worker held through the call: on=1 answered %d after %lld us (want not ESP_OK, %d, "
             "after 1-1.1 s)", (int)e, (long long)took, (int)ESP_OK);
    judge(cs, "refused", e != ESP_OK && took >= 1000 * MS && took < 1100 * MS, d);
    for (int i = 0; i < 300; i++) ft_run(1000);
    page_force(cs, "never_applied", 0, "the worker then ran 300 ms");
    teardown();
}

static void fi_off_m(const char *cs)
{
    setup();
    if (force(cs, true) && force(cs, false))
    {
        page_force(cs, "page_off", 0, "after on=1 then on=0");
        if (arm_live(cs, GEN_INHIBIT_INHIBIT))
        {
            stretch_t s = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
            judge_m_latches(cs, "m_latches", &s, "force turned off");
        }
    }
    teardown();
}

static void fi_soc(const char *cs)
{
    char d[300];
    setup();
    if (force(cs, true) && arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        stretch_t s = stretch(1000 * MS, true, SHIFT_DRIVE, SOC_LOW);
        const char *p = page();
        const bool ok = !strcmp(reason(p), "low_soc") && is_disabled(p) && !is_live(p) && s.tx_last_half == 0;
        snprintf(d, sizeof d, "force on, 1 s of 0x411 at 20.00 %%: disable_reason \"%s\", disabled %d, live %d; device "
                 "0x051 in the last half %d (want low_soc, 1, 0, 0)", reason(p), is_disabled(p), is_live(p),
                 s.tx_last_half);
        judge(cs, "low_soc_latches", ok, d);
    }
    teardown();
}

static void fi_keyon(const char *cs)
{
    char d[300];
    setup();
    if (force(cs, true) && arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        stretch_t s = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
        if (s.m_mode || s.live != s.reads)
        {
            snprintf(d, sizeof d, "force did not hold the inhibit through shift 4 before the key cycle (m_mode on %d, "
                     "live on %d of %d reads)", s.m_mode, s.live, s.reads);
            result(cs, "setup", "VOID", d);
            teardown();
            return;
        }
        stretch(300 * MS, true, SHIFT_DRIVE, SOC_OK);
        stretch(300 * MS, false, SHIFT_DRIVE, SOC_OK);       /* key off: an actual 0 */
        stretch(300 * MS, true, SHIFT_DRIVE, SOC_OK);        /* key on: an actual 1 */
        page_force(cs, "keyon_off", 0, "after a key-off -> key-on");
        if (!is_live(page()))
        {
            const int64_t end = ft_now() + GO_LIVE_US;
            while (ft_now() < end && !is_live(page())) round_of(true, SHIFT_DRIVE, SOC_OK);
        }
        if (!is_live(page()))
            result(cs, "setup", "VOID", "not live in Drive after the key cycle");
        else
        {
            stretch_t m = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
            judge_m_latches(cs, "m_latches_after_keyon", &m, "after the key-on");
        }
    }
    teardown();
}

static void fi_latched(const char *cs)
{
    char d[300];
    setup();
    if (arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        stretch(500 * MS, true, SHIFT_M, SOC_OK);
        if (strcmp(reason(page()), "m_mode"))
        {
            snprintf(d, sizeof d, "shift 4 with force off did not latch m_mode (disable_reason \"%s\")", reason(page()));
            result(cs, "setup", "VOID", d);
        }
        else if (force(cs, true))
        {
            page_force(cs, "page_on", 1, "m_mode latched, then on=1");
            stretch_t a = stretch(1000 * MS, true, SHIFT_DRIVE, SOC_OK);
            stretch_t b = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
            const int reads = a.reads + b.reads, m = a.m_mode + b.m_mode, live = a.live + b.live;
            const int tx = a.tx_first_half + a.tx_last_half + b.tx_first_half + b.tx_last_half;
            snprintf(d, sizeof d, "force on, 1 s of Drive then 1 s of shift 4: m_mode on %d of %d reads, live on %d, "
                     "device 0x051 %d (want all, 0, 0)", m, reads, live, tx);
            judge(cs, "stays_latched", reads > 0 && m == reads && live == 0 && tx == 0, d);
        }
    }
    teardown();
}

static void fi_passive_case(const char *cs, bool with_force)
{
    char d[300];
    setup();
    if ((!with_force || force(cs, true)) && arm_live(cs, GEN_INHIBIT_PASSIVE))
    {
        stretch_t s = stretch(2000 * MS, true, SHIFT_M, SOC_OK);
        const char *p = page();
        if (with_force)
        {
            snprintf(d, sizeof d, "PASSIVE, force on, 2 s of shift 4: m_mode on %d of %d reads, disabled on %d, "
                     "would-be live on %d (want 0, 0, all)", s.m_mode, s.reads, s.disabled, s.live);
            judge(cs, "no_m_latch", s.reads > 0 && s.m_mode == 0 && s.disabled == 0 && s.live == s.reads, d);
        }
        else
        {
            snprintf(d, sizeof d, "PASSIVE, no request, 2 s of shift 4: disable_reason \"%s\", disabled %d, would-be "
                     "live %d (want m_mode, 1, 0)", reason(p), is_disabled(p), is_live(p));
            judge(cs, "m_latches", !strcmp(reason(p), "m_mode") && is_disabled(p) && !is_live(p), d);
        }
    }
    teardown();
}

/* "A miss still stands down" (12.4 row, user, 2026-12-13; gen-inhibit/main ef07d179): force
 * on, live in Drive, 1 s of shift 4 held live by force (setup), then shift 4 with the engine
 * turning (trip 4: GENE_RotSpd 1000 rpm on 0x054 every round) or a VCM fault (trip 1: 0x617
 * B7 = 0xCA). Spec 7: each trip ends live and latches (abort_latched, section 7 decision 1);
 * the device's 0x051 stops; 0x7F8 B0 diag_abort_reason reads 5 (engine turning) or 2 (VCM
 * fault), the schema doc's table. Trip 4 is debounced: not before 0.3 s of >= 300 rpm, and
 * by 0.3 s plus two host rounds (the gen-inhibit reviewer, 2026-12-13: the core evaluates on
 * every frame, so the latch comes at the first frame after 0.3 s, read on the page at the end
 * of that round; a round with 0x054 was 7 frames of 1.5 ms, 10.5 ms, so 321 ms; since 0x5A0
 * joined the round (spec 6.6, Q96, 2026-12-15) it is 8 frames, 12 ms, so 324 ms). */
#define TRIP4_RPM      1000
#define ROUND_054_US   (8 * 1500)
#define TRIP4_HOLD_US  (300 * MS)
#define TRIP4_LATE_US  (TRIP4_HOLD_US + 2 * ROUND_054_US)

static bool is_latched(const char *p) { return strstr(p, "\"abort_latched\":true") != NULL; }

/* The page's would_tx, the PASSIVE would-transmit count (spec 11; 0x7F8 diag_would_tx); -1 absent. */
static long would_tx(const char *p)
{
    const char *q = strstr(p, "\"would_tx\":");
    return q ? strtol(q + strlen("\"would_tx\":"), NULL, 10) : -1;
}

/* PASSIVE (b91e4a22, user, 2026-12-13): force on, would-be live through shift 4, then
 * GENE_RotSpd 1000 rpm: trip 4 latches (would-be live ends), and the would-transmit count
 * stops at the latch: it rose over the shift 4 hold (the control), and it reads the same
 * from the first latched read to the end. */
static void fi_passive_trip4(const char *cs)
{
    char d[300];
    setup();
    if (force(cs, true) && arm_live(cs, GEN_INHIBIT_PASSIVE))
    {
        const long w0 = would_tx(page());
        stretch_t s = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
        const long w1 = would_tx(page());
        if (s.m_mode || s.live != s.reads || s.reads == 0 || w0 < 0 || w1 <= w0)
        {
            snprintf(d, sizeof d, "force did not hold PASSIVE would-be live through shift 4, or would_tx did not rise "
                     "(m_mode on %d, would-be live on %d of %d reads; would_tx %ld -> %ld)", s.m_mode, s.live, s.reads,
                     w0, w1);
            result(cs, "setup", "VOID", d);
            teardown();
            return;
        }
        const int64_t t_first = ft_now();
        int64_t t_latch = -1;
        long w_latch = -1;
        while (ft_now() < t_first + 1500 * MS)
        {
            round_ex(true, SHIFT_M, SOC_OK, FLT[7], TRIP4_RPM);
            const char *p = page();
            if (t_latch < 0 && is_latched(p)) { t_latch = ft_now(); w_latch = would_tx(p); }
        }
        const char *p = page();
        const long w_end = would_tx(p);
        snprintf(d, sizeof d, "PASSIVE, force on, shift 4, GENE_RotSpd %d rpm: abort_latched %d, would-be live %d, "
                 "first latched read at +%lld us (want 1, 0, %lld-%lld us)", TRIP4_RPM, is_latched(p), is_live(p),
                 t_latch < 0 ? -1LL : (long long)(t_latch - t_first), (long long)TRIP4_HOLD_US,
                 (long long)TRIP4_LATE_US);
        judge(cs, "latches", is_latched(p) && !is_live(p) && t_latch >= 0 && t_latch - t_first >= TRIP4_HOLD_US &&
              t_latch - t_first <= TRIP4_LATE_US, d);
        snprintf(d, sizeof d, "would_tx %ld over the shift 4 hold, %ld at the first latched read, %ld 1.5 s after the "
                 "first 0x054 (want the last two equal)", w1, w_latch, w_end);
        judge(cs, "would_tx_stops", t_latch >= 0 && w_latch >= w1 && w_end == w_latch, d);
    }
    teardown();
}

static void fi_trip_case(const char *cs, int trip)
{
    char d[300];
    setup();
    if (force(cs, true) && arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        stretch_t s = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
        if (s.m_mode || s.live != s.reads || s.reads == 0)
        {
            snprintf(d, sizeof d, "force did not hold the inhibit live through shift 4 (m_mode on %d, live on %d of "
                     "%d reads)", s.m_mode, s.live, s.reads);
            result(cs, "setup", "VOID", d);
            teardown();
            return;
        }
        const int64_t t_first = ft_now();
        int64_t t_latch = -1, t_last_live = -1;
        while (ft_now() < t_first + 1500 * MS)
        {
            if (trip == 4) round_ex(true, SHIFT_M, SOC_OK, FLT[7], TRIP4_RPM);
            else round_ex(true, SHIFT_M, SOC_OK, 0xCA, -1);
            const char *p = page();
            if (is_live(p)) t_last_live = ft_now();
            if (t_latch < 0 && is_latched(p)) t_latch = ft_now();
        }
        const int64_t t_end = ft_now();
        const char *p = page();
        snprintf(d, sizeof d, "force on, shift 4, %s: abort_latched %d, live %d, disable_reason \"%s\" at %lld ms "
                 "(want 1, 0, none: a section 7 latch, not a release)", trip == 4 ? "GENE_RotSpd 1000 rpm" :
                 "0x617 B7 0xCA", is_latched(p), is_live(p), reason(p), (long long)((t_end - t_first) / MS));
        judge(cs, "latches", is_latched(p) && !is_live(p) && strcmp(reason(p), "m_mode") != 0, d);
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
            /* 0x7F8 is one of five diag pages at 240 ms each: one every 1.2 s (spec 10) */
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

/* Spec 6.6 (Q96, user, 2026-12-15): "Force-inhibit (6.5) does not stop this release." Force on,
 * live in INHIBIT through 1 s of shift 4 held by force (setup, as fi_trip_case), then 0x5A0 B5
 * 90 from the next round on. "One reading releases, with no debounce": the page must read
 * disable_reason fail_count, disabled, not live, at the end of the first round that carried
 * 90 (6.4: the live flag clears where the release latches). The device's 0x051 stops after
 * that read, and the last 0x7F1 reads disable_reason 3 (diag schema 12). */
static void fi_failcount(const char *cs)
{
    char d[300];
    setup();
    if (force(cs, true) && arm_live(cs, GEN_INHIBIT_INHIBIT))
    {
        stretch_t s = stretch(1000 * MS, true, SHIFT_M, SOC_OK);
        if (s.m_mode || s.live != s.reads || s.reads == 0)
        {
            snprintf(d, sizeof d, "force did not hold the inhibit live through shift 4 (m_mode on %d, live on %d of "
                     "%d reads)", s.m_mode, s.live, s.reads);
            result(cs, "setup", "VOID", d);
            teardown();
            return;
        }
        g_fcount = 90;
        round_of(true, SHIFT_M, SOC_OK);
        const int64_t t_first = ft_now();
        const char *p = page();
        snprintf(d, sizeof d, "force on, shift 4, then one round with 0x5A0 B5 90: disable_reason \"%s\", disabled "
                 "%d, live %d at the end of that round (want fail_count, 1, 0)", reason(p), is_disabled(p), is_live(p));
        judge(cs, "releases_at_once", !strcmp(reason(p), "fail_count") && is_disabled(p) && !is_live(p), d);
        stretch_t a = stretch(1500 * MS, true, SHIFT_M, SOC_OK);
        p = page();
        const int after = wire_051_between(t_first, a.t1 + 1);
        snprintf(d, sizeof d, "1.5 s more of shift 4 and B5 90: disable_reason \"%s\", live on %d of %d reads, device "
                 "0x051 after the release %d (want fail_count, 0, 0)", reason(p), a.live, a.reads, after);
        judge(cs, "stays_released", !strcmp(reason(p), "fail_count") && a.live == 0 && after == 0, d);
        uint8_t b[8];
        if (!last_7f1(t_first, a.t1 + 1, b))
            result(cs, "diag", "VOID", "no 0x7F1 from the device after the release");
        else
        {
            snprintf(d, sizeof d, "last 0x7F1 after the release: flags 0x%02x, disable_reason %d (want bit0 disabled "
                     "set, bit5 live clear, 3)", b[3], b[4]);
            judge(cs, "diag", (b[3] & 0x01) && !(b[3] & 0x20) && b[4] == 3, d);
        }
    }
    teardown();
}

static void fi_trip4(const char *cs) { fi_trip_case(cs, 4); }
static void fi_trip1(const char *cs) { fi_trip_case(cs, 1); }

static void fi_passive(const char *cs) { fi_passive_case(cs, true); }
static void fi_passive_off(const char *cs) { fi_passive_case(cs, false); }

#else   /* the plain build */

static void fi_absent(const char *cs)
{
    char d[200];
    setup();
    const bool at_boot = has_key(page(), "force_inhibit");
    bool live_has = false;
    if (arm_live(cs, GEN_INHIBIT_INHIBIT)) live_has = has_key(page(), "force_inhibit");
    snprintf(d, sizeof d, "a build without GI_FORCE_INHIBIT: force_inhibit at boot %s, live in INHIBIT %s (want "
             "absent, absent)", at_boot ? "present" : "absent", live_has ? "present" : "absent");
    judge(cs, "absent", !at_boot && !live_has, d);
    teardown();
}
#endif

/* --------------------------------------------------------------- the main -- */

typedef struct { const char *name; void (*fn)(const char *); } case_t;

static const case_t CASES[] = {
#if GI_FORCE_INHIBIT
    { "fi_boot", fi_boot },
    { "fi_page", fi_page },
    { "fi_on_m", fi_on_m },
    { "fi_off_m", fi_off_m },
    { "fi_soc", fi_soc },
    { "fi_keyon", fi_keyon },
    { "fi_latched", fi_latched },
    { "fi_passive", fi_passive },
    { "fi_passive_off", fi_passive_off },
    { "fi_not_taken", fi_not_taken },
    { "fi_trip4", fi_trip4 },
    { "fi_trip1", fi_trip1 },
    { "fi_passive_trip4", fi_passive_trip4 },
    { "fi_failcount", fi_failcount },
#else
    { "fi_absent", fi_absent },
#endif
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
