/*
 * Trip 6's error events and ctr_bad's stale rule on the mock-HAL shim (gen-inhibit
 * tester, 2026-12-11; the gen-inhibit reviewer's job of 2026-12-11 after the fix,
 * gen-inhibit/main 3638091d). Built by build.sh with NN_TEST=trip6ev_test.c. One case
 * per process (`trip6ev_test <case>`; no argument lists them), as nonode_test.
 *
 * What correct looks like comes from the spec, not the product:
 *   spec 7 trip 6, "Trip 6 counts error events, not interrupts" (user, 2026-12-10, Q58,
 *   Q61, Q64): an event starts at an error interrupt; every error interrupt within W
 *   after that start belongs to it; the next interrupt after W starts a new event;
 *   grouped on interrupt times. W is 200 us (user, 2026-12-11, Q65; was "planned:
 *   1 ms" until then). The cases put an event's interrupts within 60 us of its first
 *   and the next event at least 2 ms later, so they hold for any W from 60 us to 2 ms;
 *   only ev_storm_n and ev_edge use W itself (W_SPEC_US). "A continuous error storm
 *   still counts about one event per W, so it trips at once."
 *   spec 7, "No count before the controller has received a frame": after each driver
 *   start, error interrupts before the first frame received without error are not
 *   recorded for trip 6.
 *   spec 11: err_n counts section 7's events; drv.bus_error stays the raw interrupt
 *   count. ctr_bad does not count the counter jump of the first 0x051 after 0x051 was
 *   stale (Q62); it counts real missed steps.
 *
 * Trip 6's threshold is 200 events within 10 s and err_n's cap 200 (user, 2026-12-13,
 * Q95, gen-inhibit/main 90cb0f35; 10 and 16 until then). TRIP_N and ERR_N_CAP below.
 *
 *   ev_burst    live INHIBIT; 199 bursts of 11 interrupts each (5 us apart), 40 ms
 *               apart (7.96 s): not latched, err_n 199, drv.bus_error +2189; a 200th
 *               burst: trip 6 latches at the worker pass after it.        (a, e)
 *   ev_storm    live INHIBIT, the traffic on; an interrupt every 270 us: trip 6 latches before
 *               200 x 270 us + 20 ms have passed (at W 200 us each interrupt is an event).  (b)
 *   ev_storm_n  PASSIVE (records, never transmits); a 3 ms storm, one interrupt
 *               every 270 us (12 interrupts): err_n the number of events spec 7's
 *               grouping makes of those interrupt times at W; at W 200 us each
 *               interrupt is its own event (270 us > W), so 12; drv.bus_error +12.
 *               (b; at W 1 ms, until 2026-12-11: a 5 ms storm, 3 to 6 events.)
 *   ev_cap      PASSIVE; 250 events 20 ms apart (4.98 s): err_n 200 ("200 means 200 or
 *               more", spec 11); drv.bus_error +250.                        (e)
 *   ev_engine_stop  live INHIBIT; one event every 150 ms for 30 s (about 66 in any 10 s,
 *               200 in all), the engine-stop rate of the truck's night 2 (2026-12-13,
 *               episode D14; the gen-inhibit reviewer's job, user Q95): never latched,
 *               still live, err_n 64..68 at the end.                        (a)
 *   ev_prerx    armed INHIBIT on a silent bus (the driver started, no frame yet);
 *               200 interrupts 2 ms apart; then the interlock traffic: goes live,
 *               no trip 6, err_n 0, drv.bus_error 200.                      (c)
 *   ev_postrx   the control: the same, but one frame received before the 200
 *               interrupts: trip 6 latches at the go-live check, never live. (c)
 *   ev_both     the same silent bus; the first interrupt carries both the first
 *               frame and an error (an interrupt that carries the first frame is
 *               not before it), then 199 error interrupts: err_n 200, trip 6 at the
 *               go-live check, never live.                              (c, E4)
 *   ev_restart  a frame received, then a re-arm (the driver restarts) and 200 interrupts
 *               before any frame: err_n 0, then live with no trip 6.        (c)
 *   ev_edge     at W (200 us): interrupts exactly W apart are one event, W + 1 us
 *               apart two ("within" inclusive, as spec 7 reads it for the 10.0 s
 *               window; this case moves with W); three interrupts 3W/4 apart are
 *               two events (W runs from the event's first interrupt, Q64; added
 *               2026-12-11 at W 200 us, where ev_storm_n's 270 us spacing no
 *               longer tells the two readings apart).                       (a)
 *   ctr_stale   OBSERVE; 0x051 counter steps +1; 0x051 then absent 700 ms (the rest
 *               of the traffic on); the next 0x051 jumps by 5: ctr_bad unchanged;
 *               the one after jumps by 3: ctr_bad +1.                       (d)
 *   ctr_jump    the control: the jump by 5 with no gap: ctr_bad +1.         (d)
 *
 * (f) "Any 200 ... wherever they fall in time" (spec 7, "How the window moves"; added
 * 2026-12-13 at 10, the gen-inhibit reviewer's job after night 1's norm-wide case,
 * night1_shim_check.py; moved to 200 the same day, Q95). Armed with the arm gate held
 * (0x440 reading open, spec 7 condition 2), so nothing trips before the gate: one event
 * each at t0 (E1), t0 + 0.1 s (E2), then every 20 ms to t0 + 4.04 s (E3-E199) and at
 * t0 + 9.5 s (E200): E1-E200 are a qualifying burst (9.5 s). Then E201 at t0 + 10.5 s:
 * the newest 200 (E2-E201) span 10.4 s, but E1-E200 still qualify, and their newest is
 * under 10 s old until t0 + 19.5 s. Every span is 0.25 s or more from 10 s (spec 7's
 * margin for a test judged from the bus). At a history of 200 (spec 11), E201 already
 * pushes E1 out of it.
 *   ev_anyten_page  PASSIVE, gate held throughout: err_burst reads 1 after E200 (t0 +
 *                   9.6 s), after E201 (t0 + 10.6 s) and at t0 + 19.0 s; 0 at t0 + 20.0 s,
 *                   E200 10.5 s old (spec 11: err_burst is spec 7's test at the read).
 *   ev_anyten_gate  INHIBIT; after E201 the contactors close (t0 + 10.7 s): trip 6 latches
 *                   at the go-live check, never live (spec 7: "Each time the arm gate
 *                   passes, trip 6 is checked first").
 *   ev_anyten_ctl   the control: the same without E201: trip 6 at the go-live check.
 *   ev_ring_page, ev_ring_gate  (the gen-inhibit reviewer, 2026-12-13, at gen-inhibit/main
 *                   dd6ff103: a burst that outlives the ring) as ev_anyten_page and
 *                   ev_anyten_gate, with E201-E207 at t0 + 10.5 .. 11.1 s, 0.1 s apart:
 *                   after E207 the history's 200 (spec 11) hold E8-E207, E1-E7 have left,
 *                   and every run of 200 from E2 on spans 10.4 s or more; E1-E200 still
 *                   qualify (spec 7, "wherever they fall in time"). The contactors close at
 *                   t0 + 11.3 s.
 *   ev_burst_keyon  INHIBIT, gate held: 200 events 20 ms apart (a qualifying burst), the
 *                   key off for 0.3 s, then on, then the contactors close: err_burst 0 and
 *                   err_n 0 after the key-on, live, no trip 6 (spec 7: "Only a key-on
 *                   clears the error history"; 7.1). The implementor's E27 (the burst kept
 *                   at a key-on) survived every other case.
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

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS          1000LL
#define GO_LIVE_US  (2500 * MS)    /* spec 6.2's 1.5 s wake guard, and 1 s more */
#define W_SPEC_US   200            /* spec 7: "W is 200 us" (user, 2026-12-11, Q65) */
#define TRIP_N      200            /* spec 7: "200 or more error frames within a 10 s window" (Q95) */
#define ERR_N_CAP   200            /* spec 11: "err_n counts at most 200" (Q95; was 16) */
#define IN_EVENT_US 5              /* an event's interrupts: 5 us apart, 11 within 50 us */
#define APART_US    (2 * MS)       /* separate events: 2 ms apart, 10 x W */
#define STORM_US    270            /* one retry interval of an unacknowledged frame (bench 2026-12-11) */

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

/* A number after "key": in p, from `from` (a sub-object's own key, or NULL for the page). */
static long num_in(const char *p, const char *from, const char *key)
{
    char k[64];
    if (from)
    {
        snprintf(k, sizeof(k), "\"%s\":{", from);
        p = strstr(p, k);
        if (!p) return -1;
    }
    snprintf(k, sizeof(k), "\"%s\":", key);
    const char *q = strstr(p, k);
    return q ? strtol(q + strlen(k), NULL, 10) : -1;
}

static long err_n(void)     { return num_in(page(), NULL, "err_n"); }
static long bus_error(void) { return num_in(page(), "drv", "bus_error"); }
static long ctr_bad(void)   { return num_in(page(), NULL, "ctr_bad"); }

static void abort_reason(char *out, int n)
{
    const char *p = page();
    const char *q = strstr(p, "\"abort_reason\":\"");
    out[0] = 0;
    if (!q) { snprintf(out, (size_t)n, "<none>"); return; }
    q += strlen("\"abort_reason\":\"");
    int i = 0;
    while (q[i] && q[i] != '"' && i < n - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
}

static bool trip6(void)
{
    char r[96];
    abort_reason(r, sizeof r);
    return strstr(r, "error-frame") != NULL;
}

/* ----------------------------------------------------------- the traffic -- */
/* The interlock set, as fixbatch_test.c sends it. */
static const uint8_t KEY_ON[8] = { 0x10 };
static const uint8_t CONT[8]   = { 11 << 2 };
static const uint8_t SOC[8]    = { 0x4E, 0x20 };
static const uint8_t FLT[8]    = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t SHF[8]    = { 0, 0, 0, 0, 0, 0, 2 << 4 };
static const uint8_t FCN[8]    = { 0, 0, 0, 0x03, 0, 0, 0, 0 };   /* 0x5A0 B5 0 (6.6; Q96) */
static const uint8_t VCM[6]    = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };

static const uint8_t CONT_OPEN[8] = { 0 };   /* bcm_mainc_stat 0: not 11 or 12 (spec 7 cond. 2) */
static const uint8_t *g_cont = CONT;
static const uint8_t KEY_OFF[8] = { 0x00 };   /* 0x592 B0 bit 4 clear: the key reads off (7.1) */
static const uint8_t *g_key = KEY_ON;

static uint8_t g_ctr;

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

static void vcm(int64_t us)
{
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, us);
}

static void round_of(int64_t us_each, bool with_051)
{
    feed(0x592, g_key, 8, us_each);
    feed(0x440, g_cont, 8, us_each);
    feed(0x411, SOC, 8, us_each);
    feed(0x617, FLT, 8, us_each);
    feed(0x639, SHF, 8, us_each);
    feed(0x5A0, FCN, 8, us_each);
    if (with_051) vcm(us_each);
}

static void traffic(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end) round_of(1500, true);
}

static int64_t traffic_until_live(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end)
    {
        round_of(1500, true);
        if (is_live(page())) return ft_now();
    }
    return -1;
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

/* One event: n interrupts IN_EVENT_US apart from now, then the clock past them. */
static void event_of(int n)
{
    const int64_t t0 = ft_now();
    for (int i = 0; i < n; i++) ft_err_irq_at(t0 + (int64_t)i * IN_EVENT_US);
    ft_run((int64_t)n * IN_EVENT_US + 10);
}

/* ------------------------------------------------------------- the cases -- */

static bool arm_live(const char *cs, gen_inhibit_mode_t mode)
{
    gen_inhibit_set_mode(mode, 500);
    ft_run(1000);
    if (traffic_until_live(GO_LIVE_US) < 0)
    {
        result(cs, "setup", "VOID", "never went (would-be) live on the interlock set");
        return false;
    }
    traffic(100 * MS);
    return true;
}

static void ev_burst(const char *cs)
{
    char d[256];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_INHIBIT)) { teardown(); return; }
    const long be0 = bus_error(), n0 = err_n();
    /* TRIP_N - 1 bursts 40 ms apart, so all TRIP_N fall within 8 s (spec 7's 10 s window). */
    for (int b = 0; b < TRIP_N - 1; b++)
    {
        event_of(11);
        traffic(40 * MS);
    }
    const long be9 = bus_error(), n9 = err_n();
    const bool t9 = trip6();
    snprintf(d, sizeof d, "after %d bursts of 11 interrupts: err_n %ld (want %d), trip 6 %s (want no)", TRIP_N - 1,
             n9 - n0, TRIP_N - 1, t9 ? "latched" : "not latched");
    judge(cs, "multi_counts_one", n0 == 0 && n9 - n0 == TRIP_N - 1 && !t9, d);
    snprintf(d, sizeof d, "drv.bus_error +%ld (want +%d, the raw interrupts) beside err_n %ld", be9 - be0,
             11 * (TRIP_N - 1), n9);
    judge(cs, "bus_error_raw", be9 - be0 == 11 * (TRIP_N - 1), d);
    const int64_t t10 = ft_now();
    event_of(11);
    int64_t latched = -1;
    for (int i = 0; i < 400 && latched < 0; i++)
    {
        round_of(250, true);
        if (trip6()) latched = ft_now();
    }
    snprintf(d, sizeof d, "burst %d: trip 6 %s %lld us after it (want within 20 ms)", TRIP_N,
             latched >= 0 ? "latched" : "NOT latched", latched >= 0 ? (long long)(latched - t10) : -1LL);
    judge(cs, "trips_at_200th_event", latched >= 0 && latched - t10 <= 20 * MS, d);
    teardown();
}

static void ev_storm(const char *cs)
{
    char d[256];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_INHIBIT)) { teardown(); return; }
    /* At W 200 us each interrupt 270 us apart is its own event (spec 7), so the 200th
     * event comes 199 x 270 us after the first; 20 ms more for the passes. */
    const int64_t t0 = ft_now(), bound = (int64_t)TRIP_N * STORM_US + 20 * MS;
    int64_t latched = -1;
    /* The traffic goes on through the storm, so the worker passes after each frame
     * (spec 8.1); with none, a pass comes only at the 200 ms receive timeout, and
     * spec 7 records each event at its pass. */
    static const uint32_t IDS[6] = { 0x592, 0x440, 0x411, 0x617, 0x639, 0x5A0 };
    static const uint8_t *DATA[6] = { KEY_ON, CONT, SOC, FLT, SHF, FCN };
    int k = 0;
    while (ft_now() - t0 < 200 * MS && latched < 0)
    {
        ft_err_irq_at(ft_now());
        feed(IDS[k % 6], DATA[k % 6], 8, STORM_US);
        k++;
        if (trip6()) latched = ft_now();
    }
    snprintf(d, sizeof d, "storm of one interrupt every %d us: trip 6 %s %lld us after its start (want within %lld)",
             STORM_US, latched >= 0 ? "latched" : "NOT latched", latched >= 0 ? (long long)(latched - t0) : -1LL,
             (long long)bound);
    judge(cs, "storm_trips_at_once", latched >= 0 && latched - t0 <= bound, d);
    teardown();
}

static void ev_storm_n(const char *cs)
{
    char d[256];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_PASSIVE)) { teardown(); return; }
    const long be0 = bus_error(), n0 = err_n();
    const int64_t t0 = ft_now();
    int k = 0;
    /* Spec 7's grouping on the interrupt times, as the case raises them: an event starts
     * at an interrupt; every interrupt within W (inclusive) of that start belongs to it. */
    long want = 0;
    int64_t ev_start = 0;
    while (ft_now() - t0 < 3 * MS)
    {
        const int64_t t = ft_now();
        if (want == 0 || t - ev_start > W_SPEC_US) { want++; ev_start = t; }
        ft_err_irq_at(t);
        k++;
        ft_run(STORM_US);
    }
    traffic(20 * MS);
    const long n = err_n() - n0, be = bus_error() - be0;
    if (want > ERR_N_CAP) want = ERR_N_CAP;
    snprintf(d, sizeof d, "3 ms storm, %d interrupts %d us apart: err_n %ld (want %ld, spec 7's events at W %d us)", k,
             STORM_US, n, want, W_SPEC_US);
    judge(cs, "storm_events_at_w", n0 == 0 && n == want, d);
    snprintf(d, sizeof d, "drv.bus_error +%ld (want +%d, raw)", be, k);
    judge(cs, "bus_error_raw", be == k, d);
    teardown();
}

static void traffic_to(int64_t t);

/* Spec 11: "err_n counts at most 200 ..., so 200 means 200 or more". PASSIVE with the arm
 * gate held (0x440 reading open, spec 7 condition 2), so there is no go-live check; 250
 * events 20 ms apart, all within 5 s. */
static void ev_cap(const char *cs)
{
    char d[256];
    setup();
    g_cont = CONT_OPEN;
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    ft_run(1000);
    traffic(2 * GO_LIVE_US);
    if (is_live(page()) || err_n() != 0)
    {
        result(cs, "setup", "VOID", "live or errors recorded with the contactors open, before any error");
        g_cont = CONT;
        teardown();
        return;
    }
    const long be0 = bus_error();
    const int64_t t0 = ft_now();
    const int n_ev = ERR_N_CAP + 50;
    for (int i = 0; i < n_ev; i++)
    {
        traffic_to(t0 + (int64_t)i * 20 * MS);
        ft_err_irq_at(ft_now());
    }
    traffic_to(t0 + (int64_t)n_ev * 20 * MS);
    const long n = err_n(), be = bus_error() - be0;
    snprintf(d, sizeof d, "%d events 20 ms apart: err_n %ld (want %d, the cap: 200 or more)", n_ev, n, ERR_N_CAP);
    judge(cs, "err_n_caps_at_200", n == ERR_N_CAP, d);
    snprintf(d, sizeof d, "drv.bus_error +%ld (want +%d, raw)", be, n_ev);
    judge(cs, "bus_error_raw", be == n_ev, d);
    g_cont = CONT;
    teardown();
}

/* Tonight's engine-stop shape (truck night 2, 2026-12-13, episode D14: about 66 interrupts
 * in 10 s; the gen-inhibit reviewer's job, user Q95: "no routine truck burst may trip
 * it"). Live INHIBIT; one interrupt every 150 ms, each its own event (the worst case for
 * the count), for 30 s: 200 events in all, at most 67 within any 10 s (spec 7's window,
 * inclusive). It must not trip; err_n at the end counts the last 10 s only (spec 11). */
#define ES_STEP_MS 150
static void ev_engine_stop(const char *cs)
{
    char d[256];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_INHIBIT)) { teardown(); return; }
    const int64_t t0 = ft_now();
    int64_t latched = -1;
    for (int i = 0; i < TRIP_N && latched < 0; i++)
    {
        traffic_to(t0 + (int64_t)i * ES_STEP_MS * MS);
        ft_err_irq_at(ft_now());
        if (trip6()) latched = ft_now();
    }
    traffic_to(t0 + ((int64_t)(TRIP_N - 1) * ES_STEP_MS + 50) * MS);
    if (latched < 0 && trip6()) latched = ft_now();
    const bool live = is_live(page());
    const long n = err_n();
    snprintf(d, sizeof d, "one event every %d ms for %.2f s (%d in all, about 66 in any 10 s): trip 6 %s at %.2f s, "
             "%s (want never latched, live)", ES_STEP_MS, (double)(TRIP_N - 1) * ES_STEP_MS / 1000.0, TRIP_N,
             latched >= 0 ? "LATCHED" : "not latched", latched >= 0 ? (double)(latched - t0) / 1e6 : -1.0,
             live ? "live" : "NOT live");
    judge(cs, "engine_stop_no_trip", latched < 0 && live, d);
    snprintf(d, sizeof d, "err_n %ld at the end (want 64..68: the events of the last 10 s only)", n);
    judge(cs, "err_n_last_10s", n >= 64 && n <= 68, d);
    teardown();
}

/* Armed on a silent bus, TRIP_N (200) interrupts 2 ms apart, then the interlock set.
 * rx_first: one frame received (delivered whole) before the interrupts. */
static void ev_rx(const char *cs, bool rx_first)
{
    char d[256];
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(50 * MS);
    if (!can_is_enabled())
    {
        result(cs, "setup", "VOID", "the driver was not started by the arm");
        teardown();
        return;
    }
    if (rx_first) feed(0x7FF, KEY_ON, 8, 1000);
    const long be0 = bus_error();
    for (int i = 0; i < TRIP_N; i++)
    {
        ft_err_irq_at(ft_now());
        ft_run(APART_US);
    }
    const long be = bus_error() - be0;
    if (be != TRIP_N)
    {
        snprintf(d, sizeof d, "the %d interrupts did not reach the driver (bus_error +%ld)", TRIP_N, be);
        result(cs, "setup", "VOID", d);
        teardown();
        return;
    }
    /* 400 ms quiet in 10 ms steps, so the worker takes its 200 ms receive-timeout pass
     * (spec 7: each event is recorded at the pass that sees it; a single long
     * ft_run() step gave it no turn). When err_n moves is recorded, not judged. */
    {
        const int64_t q0 = ft_now();
        long prev = err_n();
        for (int i = 0; i < 40; i++)
        {
            ft_run(10 * MS);
            const long cur = err_n();
            if (cur != prev)
            {
                printf("NOTE %s err_n %ld -> %ld at +%lld ms after the last interrupt\n", cs, prev, cur,
                       (long long)((ft_now() - q0) / 1000));
                prev = cur;
            }
        }
    }
    const long n = err_n();
    const int64_t live = traffic_until_live(GO_LIVE_US);
    const bool t = trip6();
    if (!rx_first)
    {
        snprintf(d, sizeof d, "%d interrupts before the first frame: err_n %ld (want 0), drv.bus_error +%ld (want %d)",
                 TRIP_N, n, be, TRIP_N);
        judge(cs, "not_counted_before_first_rx", n == 0 && be == TRIP_N, d);
        snprintf(d, sizeof d, "then the interlock set: %s, trip 6 %s (want live, no trip 6)",
                 live >= 0 ? "live" : "never live", t ? "latched" : "not latched");
        judge(cs, "goes_live", live >= 0 && !t, d);
    }
    else
    {
        snprintf(d, sizeof d, "%d interrupts after a frame received: err_n %ld (want %d)", TRIP_N, n, TRIP_N);
        judge(cs, "counted_after_first_rx", n == TRIP_N, d);
        snprintf(d, sizeof d, "then the interlock set: %s, trip 6 %s (want never live, trip 6 at the go-live check)",
                 live >= 0 ? "live" : "never live", t ? "latched" : "not latched");
        judge(cs, "trips_at_go_live", live < 0 && t, d);
    }
    teardown();
}

/* ONE INTERRUPT CARRYING BOTH A RECEIVED FRAME AND A BUS ERROR (added 2026-12-11, the
 * gen-inhibit reviewer's job: E4 survived because the harness had none). On the device one
 * read of the controller's events can hold both, and both go to gen_inhibit_err_irq()
 * together. The shim harness raises only one or the other, so this case raises it on top
 * of the fakes, not in them: the driver's raw count +1 (the fake's own call, as the
 * harness makes for an error), then the interrupt with both flags and no frame queued
 * (as ft_rx_irq_at()). */
static void both_irq_at(int64_t t_us)
{
    twai_fake_bus_error(1);
    gen_inhibit_err_irq(true, true, t_us);
}

/* Spec 7: error interrupts "before the first frame received without error are not
 * recorded". An interrupt that carries the first frame is not before it, so its error is
 * recorded. Armed on a silent bus; the first interrupt carries the first frame and an
 * error; TRIP_N - 1 (199) error interrupts follow, 2 ms apart; then the interlock set. */
static void ev_both(const char *cs)
{
    char d[256];
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(50 * MS);
    if (!can_is_enabled())
    {
        result(cs, "setup", "VOID", "the driver was not started by the arm");
        teardown();
        return;
    }
    const long be0 = bus_error();
    both_irq_at(ft_now());
    ft_run(APART_US);
    for (int i = 0; i < TRIP_N - 1; i++)
    {
        ft_err_irq_at(ft_now());
        ft_run(APART_US);
    }
    const long be = bus_error() - be0;
    if (be != TRIP_N)
    {
        snprintf(d, sizeof d, "the %d interrupts' errors did not reach the driver (bus_error +%ld)", TRIP_N, be);
        result(cs, "setup", "VOID", d);
        teardown();
        return;
    }
    for (int i = 0; i < 40; i++) ft_run(10 * MS);    /* the 200 ms receive-timeout pass (ev_rx) */
    const long n = err_n();
    const int64_t live = traffic_until_live(GO_LIVE_US);
    const bool t = trip6();
    snprintf(d, sizeof d, "first interrupt with the first frame and an error, then %d errors: err_n %ld (want %d), "
             "drv.bus_error +%ld (want %d)", TRIP_N - 1, n, TRIP_N, be, TRIP_N);
    judge(cs, "frame_and_error_counted", n == TRIP_N, d);
    snprintf(d, sizeof d, "then the interlock set: %s, trip 6 %s (want never live, trip 6 at the go-live check)",
             live >= 0 ? "live" : "never live", t ? "latched" : "not latched");
    judge(cs, "trips_at_go_live", live < 0 && t, d);
    teardown();
}

/* Spec 7: "After each driver start" -- a frame received before a restart opens nothing
 * after it. Armed, a frame received, a re-arm (OFF, then INHIBIT: the driver restarts),
 * TRIP_N (200) interrupts on the silent bus, then the interlock set. */
static void ev_restart(const char *cs)
{
    char d[256];
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(50 * MS);
    feed(0x7FF, KEY_ON, 8, 1000);
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    for (int i = 0; i < 100; i++) ft_run(10 * MS);
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(50 * MS);
    if (!can_is_enabled())
    {
        result(cs, "setup", "VOID", "the driver was not restarted by the re-arm");
        teardown();
        return;
    }
    for (int i = 0; i < TRIP_N; i++)
    {
        ft_err_irq_at(ft_now());
        ft_run(APART_US);
    }
    for (int i = 0; i < 40; i++) ft_run(10 * MS);
    const long n = err_n();
    const int64_t live = traffic_until_live(GO_LIVE_US);
    snprintf(d, sizeof d, "a frame before the restart, %d interrupts after it before any frame: err_n %ld (want 0); "
             "then %s, trip 6 %s (want live, no trip 6)", TRIP_N, n, live >= 0 ? "live" : "never live",
             trip6() ? "latched" : "not latched");
    judge(cs, "gate_closed_at_restart", n == 0 && live >= 0 && !trip6(), d);
    teardown();
}

/* Spec 7: "Every error interrupt within W after that start belongs to the same event";
 * "within" inclusive, as the section reads it for the 10.0 s window. At W (W_SPEC_US,
 * 200 us; this case moves with W): interrupts at t0 and t0 + W are one event; at t1 and
 * t1 + W + 1 us, two. */
static void ev_edge(const char *cs)
{
    char d[256];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_PASSIVE)) { teardown(); return; }
    const long n0 = err_n();
    const int64_t t0 = ft_now();
    ft_err_irq_at(t0);
    ft_err_irq_at(t0 + W_SPEC_US);
    ft_run(W_SPEC_US + 10);
    traffic(20 * MS);
    const long n1 = err_n() - n0;
    const int64_t t1 = ft_now();
    ft_err_irq_at(t1);
    ft_err_irq_at(t1 + W_SPEC_US + 1);
    ft_run(W_SPEC_US + 10);
    traffic(20 * MS);
    const long n2 = err_n() - n0 - n1;
    snprintf(d, sizeof d, "two interrupts exactly W (%d us) apart: %ld event(s) (want 1); W + 1 us apart: %ld (want 2)",
             W_SPEC_US, n1, n2);
    judge(cs, "within_w_inclusive", n1 == 1 && n2 == 2, d);
    /* W runs from the event's first interrupt, not from the one before (Q64): three
     * interrupts 3W/4 apart; the third is 3W/2 after the first, so it starts a new event. */
    const int64_t t2 = ft_now(), step = (3 * W_SPEC_US) / 4;
    for (int i = 0; i < 3; i++) ft_err_irq_at(t2 + i * step);
    ft_run(2 * step + 10);
    traffic(20 * MS);
    const long n3 = err_n() - n0 - n1 - n2;
    snprintf(d, sizeof d, "three interrupts %lld us apart (W %d us): %ld event(s) (want 2; the third is %lld us after "
             "the event's first)", (long long)step, W_SPEC_US, n3, (long long)(2 * step));
    judge(cs, "w_from_event_first", n3 == 2, d);
    teardown();
}

static void ctr_case(const char *cs, bool stale)
{
    char d[256];
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    ft_run(1000);
    for (int i = 0; i < 20; i++) round_of(1500, true);
    const long c0 = ctr_bad();
    if (stale)
    {
        const int64_t end = ft_now() + 700 * MS;
        while (ft_now() < end) round_of(1500, false);
    }
    g_ctr = (uint8_t)(g_ctr + 4);       /* the next 0x051's counter jumps by 5 */
    vcm(1500);
    for (int i = 0; i < 3; i++) round_of(1500, false);
    const long c1 = ctr_bad();
    if (stale)
    {
        snprintf(d, sizeof d, "the first 0x051 after 700 ms without one jumps by 5: ctr_bad +%ld (want +0)", c1 - c0);
        judge(cs, "stale_jump_not_counted", c1 - c0 == 0, d);
        g_ctr = (uint8_t)(g_ctr + 2);   /* the next jumps by 3 */
        vcm(1500);
        for (int i = 0; i < 3; i++) round_of(1500, false);
        const long c2 = ctr_bad();
        snprintf(d, sizeof d, "the 0x051 after it jumps by 3: ctr_bad +%ld (want +1)", c2 - c1);
        judge(cs, "next_jump_counted", c2 - c1 == 1, d);
    }
    else
    {
        snprintf(d, sizeof d, "a jump by 5 with 0x051 fresh: ctr_bad +%ld (want +1)", c1 - c0);
        judge(cs, "fresh_jump_counted", c1 - c0 == 1, d);
    }
    teardown();
}

/* (f) Any 200 events, wherever they fall in time. The traffic runs to t (in rounds of
 * 9 ms), then one interrupt is raised at the clock's time; events are 20 ms or more apart,
 * so each is its own event and gets its own worker pass. */
static void traffic_to(int64_t t)
{
    while (ft_now() < t) round_of(1500, true);
}

static bool burst_flag(void) { return strstr(page(), "\"err_burst\":true") != NULL; }

/* E1-E200 in ms from t0: E1 at 0, E2 at 100, E3-E199 every 20 ms to 4040, E200 at 9500. */
static int64_t at_ms(int i)
{
    if (i == 0) return 0;
    if (i == TRIP_N - 1) return 9500;
    return 100 + (int64_t)(i - 1) * 20;
}

/* The events after E200, in ms from t0. E201 alone (the newest 200 widened), none (the
 * control), or E201-E207 (the burst outlives the ring: after E207 the ring of 200 holds
 * E8-E207). For each k from E2 on, E(k+199) - E(k) is 10.4 s or more, so no other run of
 * 200 qualifies. */
static const int64_t TAIL_E11[]  = { 10500 };
static const int64_t TAIL_RING[] = { 10500, 10600, 10700, 10800, 10900, 11000, 11100 };

/* kind: 0 the page case (PASSIVE, gate held), 1 the gate case, 2 its control (no E201),
 * 3 the ring page case, 4 the ring gate case. */
static void ev_anyten(const char *cs, int kind)
{
    char d[320];
    const int64_t *tail = kind == 2 ? NULL : (kind >= 3 ? TAIL_RING : TAIL_E11);
    const int n_tail = kind == 2 ? 0 : (kind >= 3 ? (int)(sizeof TAIL_RING / sizeof TAIL_RING[0]) : 1);
    const int64_t last_ms = n_tail ? tail[n_tail - 1] : 10500;
    const bool page_case = kind == 0 || kind == 3;
    setup();
    g_cont = CONT_OPEN;
    gen_inhibit_set_mode(page_case ? GEN_INHIBIT_PASSIVE : GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    traffic(2 * GO_LIVE_US);           /* past spec 6.2's wake guard, the gate held on 0x440 */
    if (is_live(page()) || err_n() != 0 || trip6())
    {
        result(cs, "setup", "VOID", "live, latched or errors recorded with the contactors open, before any error");
        g_cont = CONT;
        teardown();
        return;
    }
    const int64_t t0 = ft_now();
    for (int i = 0; i < TRIP_N; i++)    /* E1-E200 */
    {
        traffic_to(t0 + at_ms(i) * MS);
        ft_err_irq_at(ft_now());
    }
    traffic_to(t0 + 9600 * MS);
    const long n10 = err_n();
    const bool b10 = burst_flag();
    if (n10 != TRIP_N || is_live(page()) || trip6())
    {
        snprintf(d, sizeof d, "after E1-E200 with the gate held: err_n %ld (want %d), %s, trip 6 %s", n10, TRIP_N,
                 is_live(page()) ? "live" : "not live", trip6() ? "latched" : "not latched");
        result(cs, "setup", "VOID", d);
        g_cont = CONT;
        teardown();
        return;
    }
    for (int i = 0; i < n_tail; i++)
    {
        traffic_to(t0 + tail[i] * MS);
        ft_err_irq_at(ft_now());       /* E201 on: every later run of 200 spans 10.4 s or more */
    }
    traffic_to(t0 + (last_ms + 100) * MS);
    const bool b11 = burst_flag();
    const char *what = kind >= 3 ? "after E207 (E1-E7 have left the ring of 200)" : "after E201";
    if (page_case)
    {
        traffic_to(t0 + 19000 * MS);
        const bool b19 = burst_flag();
        traffic_to(t0 + 20000 * MS);
        const bool b20 = burst_flag();
        snprintf(d, sizeof d, "err_burst after E200 %d, %s %d, at t0 + 19.0 s %d (want 1 each: E1-E200 within "
                 "9.5 s, newest under 10 s old); at t0 + 20.0 s %d (want 0: E200 10.5 s old)", b10, what, b11, b19,
                 b20);
        judge(cs, kind == 3 ? "outlives_ring_on_page" : "any_200_on_page", b10 && b11 && b19 && !b20, d);
        g_cont = CONT;
        teardown();
        return;
    }
    if (is_live(page()) || trip6())
    {
        result(cs, "setup", "VOID", "live or latched before the contactors closed");
        g_cont = CONT;
        teardown();
        return;
    }
    traffic_to(t0 + (last_ms + 200) * MS);
    g_cont = CONT;                     /* the contactors close: the gate can pass */
    const int64_t rel = ft_now();
    int64_t live = -1, latched = -1;
    while (ft_now() - rel < GO_LIVE_US && live < 0 && latched < 0)
    {
        round_of(1500, true);
        if (trip6()) latched = ft_now();
        else if (is_live(page())) live = ft_now();
    }
    traffic(100 * MS);
    const bool ever_live = live >= 0 || is_live(page());
    snprintf(d, sizeof d, "%s; the contactors close at t0 + %.1f s: %s, trip 6 %s (want never live, trip 6 at the "
             "go-live check: E1-E200 qualify, E200 %.1f s old)",
             kind == 1 ? "E201 at t0 + 10.5 s (newest 200 span 10.4 s)"
             : kind == 4 ? "E201-E207 at t0 + 10.5 .. 11.1 s (E1-E7 have left the ring of 200)"
             : "no E201 (the control)",
             (double)(last_ms + 200) / 1000.0, ever_live ? "live" : "never live",
             latched >= 0 ? "latched" : "not latched", (double)(last_ms + 200 - 9500) / 1000.0);
    judge(cs, kind == 1 ? "any_200_at_gate" : kind == 4 ? "outlives_ring_at_gate" : "burst_at_gate",
          !ever_live && latched >= 0, d);
    if (latched >= 0) printf("NOTE %s trip 6 %lld us after the contactors closed\n", cs, (long long)(latched - rel));
    teardown();
}

/* Spec 7, "Only a key-on (7.1) clears the error history", and 7.1: a qualifying burst
 * recorded with the gate held, then a key-off -> key-on, then the contactors close: the
 * burst went with the history, so the device goes live with no trip 6. ev_anyten_ctl is the
 * same burst at the gate with no key cycle: trip 6. */
static void ev_burst_keyon(const char *cs)
{
    char d[320];
    setup();
    g_cont = CONT_OPEN;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    traffic(2 * GO_LIVE_US);
    if (is_live(page()) || err_n() != 0 || trip6())
    {
        result(cs, "setup", "VOID", "live, latched or errors recorded with the contactors open, before any error");
        g_cont = CONT;
        teardown();
        return;
    }
    const int64_t t0 = ft_now();
    for (int i = 0; i < TRIP_N; i++)
    {
        traffic_to(t0 + (int64_t)i * 20 * MS);
        ft_err_irq_at(ft_now());
    }
    traffic_to(t0 + 4000 * MS);
    if (!burst_flag() || err_n() != TRIP_N)
    {
        snprintf(d, sizeof d, "%d events 20 ms apart with the gate held: err_n %ld, err_burst %d (want %d, 1)", TRIP_N,
                 err_n(), burst_flag(), TRIP_N);
        result(cs, "setup", "VOID", d);
        g_cont = CONT;
        teardown();
        return;
    }
    g_key = KEY_OFF;
    traffic_to(t0 + 4300 * MS);
    g_key = KEY_ON;                    /* the key-off -> key-on: 7.1 */
    traffic_to(t0 + 4400 * MS);
    const bool b_on = burst_flag();
    const long n_on = err_n();
    g_cont = CONT;                     /* the contactors close */
    const int64_t rel = ft_now();
    int64_t live = -1, latched = -1;
    while (ft_now() - rel < GO_LIVE_US && live < 0 && latched < 0)
    {
        round_of(1500, true);
        if (trip6()) latched = ft_now();
        else if (is_live(page())) live = ft_now();
    }
    snprintf(d, sizeof d, "a qualifying burst (200 events in 3.98 s), then the key off 0.3 s and on: err_burst %d, "
             "err_n %ld (want 0, 0); the contactors close: %s, trip 6 %s (want live, no trip 6)", b_on, n_on,
             live >= 0 ? "live" : "never live", latched >= 0 ? "latched" : "not latched");
    judge(cs, "keyon_clears_burst", !b_on && n_on == 0 && live >= 0 && latched < 0, d);
    teardown();
}

/* ------------------------------------------------------------------ main -- */

static const char *CASES[] = { "ev_burst", "ev_storm", "ev_storm_n", "ev_prerx", "ev_postrx", "ev_both",
                               "ev_restart", "ev_edge", "ctr_stale", "ctr_jump", "ev_anyten_page",
                               "ev_anyten_gate", "ev_anyten_ctl", "ev_ring_page", "ev_ring_gate",
                               "ev_burst_keyon", "ev_cap", "ev_engine_stop" };

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (unsigned i = 0; i < sizeof CASES / sizeof CASES[0]; i++) printf("%s\n", CASES[i]);
        return 0;
    }
    const char *c = argv[1];
    if      (!strcmp(c, "ev_burst"))   ev_burst(c);
    else if (!strcmp(c, "ev_storm"))   ev_storm(c);
    else if (!strcmp(c, "ev_storm_n")) ev_storm_n(c);
    else if (!strcmp(c, "ev_prerx"))   ev_rx(c, false);
    else if (!strcmp(c, "ev_postrx"))  ev_rx(c, true);
    else if (!strcmp(c, "ev_both"))    ev_both(c);
    else if (!strcmp(c, "ev_restart")) ev_restart(c);
    else if (!strcmp(c, "ev_edge"))    ev_edge(c);
    else if (!strcmp(c, "ctr_stale"))  ctr_case(c, true);
    else if (!strcmp(c, "ctr_jump"))   ctr_case(c, false);
    else if (!strcmp(c, "ev_anyten_page")) ev_anyten(c, 0);
    else if (!strcmp(c, "ev_anyten_gate")) ev_anyten(c, 1);
    else if (!strcmp(c, "ev_anyten_ctl"))  ev_anyten(c, 2);
    else if (!strcmp(c, "ev_ring_page"))   ev_anyten(c, 3);
    else if (!strcmp(c, "ev_ring_gate"))   ev_anyten(c, 4);
    else if (!strcmp(c, "ev_burst_keyon")) ev_burst_keyon(c);
    else if (!strcmp(c, "ev_cap"))         ev_cap(c);
    else if (!strcmp(c, "ev_engine_stop")) ev_engine_stop(c);
    else { fprintf(stderr, "unknown case %s\n", c); return 2; }
    printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", c, g_pass, g_bad, g_void);
    return (g_bad || g_void) ? 1 : 0;
}
