/*
 * Spec 11's `decide` histogram on the mock-HAL shim, the host half of its spec 12.4 row
 * (user, 2026-12-12, Q68; gen-inhibit/main 50a2a103; the gen-inhibit reviewer's job of
 * 2026-12-12). Built by build.sh with NN_TEST=decide_test.c and host_env.DECIDE_BUILD_ARGS
 * (the wrap of esp_timer_get_time below). One case per process (`decide_test <case>`; no
 * argument lists them), as nonode_test.
 *
 * What correct looks like comes from the spec, not the product:
 *   spec 11: "A third histogram, `decide`, times the decision. It runs from the receipt
 *   of a 0x051 to the end of the decision on that frame. It is updated in INHIBIT and
 *   PASSIVE, the modes that run the decision path (3). It has the same bucket edges and
 *   the same fields as rx_gap and response."
 *   spec 12.4 row: "updated for every 0x051 in INHIBIT and PASSIVE and in no other mode,
 *   with the rx_gap bucket edges".
 *   spec 3.1: PASSIVE runs "exactly the INHIBIT decision path"; so the path runs whether
 *   or not the inhibit is live, and a latched device still decides on every 0x051.
 *   spec 11: the bucket edges are 50/100/200/400/800/1600/3200/6400/12800 us; the
 *   page's own `bucket_edges_us` gives them, and every histogram has one bucket per
 *   edge plus the catch-all.
 *
 * Counts are taken as differences between two page reads in the same mode, so a reset
 * of the histogram at an arm or a mode change neither helps nor hurts a case. The setup
 * check of each count case is rx_gap: spec 11 has every received 0x051 update it in
 * every mode with the bus on, so its difference shows the 0x051s were received.
 *
 *   dec_fields     PASSIVE, would-be live: the page's decide object has rx_gap's keys, in
 *                  rx_gap's order, and as many buckets as rx_gap; the page's edges are
 *                  spec 11's.
 *   dec_inhibit    INHIBIT, live: 40 0x051s, decide.count +40.
 *   dec_passive    PASSIVE, would-be live: 40 0x051s, decide.count +40.
 *   dec_blocked    INHIBIT, never live (0x051 only, no interlock traffic, so the arm
 *                  gate stays shut): 40 0x051s, decide.count +40.
 *   dec_latched    INHIBIT, live, then trip 6 (200 error events, trip6ev_test.c's
 *                  bursts): decide.count rises by every 0x051 delivered over the window,
 *                  the trip's frame and the latched ones included.
 *   dec_observe    INHIBIT live, then OBSERVE: 40 0x051s, decide.count +0.
 *   dec_respond    PASSIVE would-be live, then RESPOND (offset 500 us): 40 0x051s,
 *                  decide.count +0.
 *   dec_off        INHIBIT live, then OFF: 40 0x051s delivered, decide.count +0.
 *   dec_bucket_<D> PASSIVE (one case INHIBIT), would-be live; then 6 0x051s, each taken
 *                  by the worker while every read of the device's clock costs D us
 *                  (below). Each of those decisions then lasts D us or more, and the
 *                  page's max_us is the largest. decide.count +6, and the 6 lie in the
 *                  buckets, by the page's edges, that hold values from D to max_us; the
 *                  bucket holding max_us gained one when max_us rose. D is prime to 10,
 *                  so D x k never falls on an edge; a value on an edge is allowed in
 *                  either bucket beside it (spec 11 does not say which).
 *
 * Every page read in every case also checks the histogram's own consistency: the buckets
 * sum to count, and min_us <= mean_us <= max_us when count > 0 (invariant line).
 *
 * THE CLOCK MODEL. The shim's esp_timer_get_time() costs 1 us per read (shim_harness.c:
 * "reading the clock costs time"), so with no more than that a decision takes a few us
 * and every value falls in the first bucket. The wrap below makes each read cost D us
 * while g_tick is D, by reading the shim's clock D times; it is a model of time passing
 * while the device's code runs, set only for the worker's turn on one 0x051. With
 * g_tick 0 it is the shim's clock unchanged. If every value stays under D, the clock the
 * device times decide with is not this one, and the case is VOID, never a pass.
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
#define N_VCM       40
#define N_TICKED    6
#define NB_MAX      16
static const long SPEC_EDGES[] = { 50, 100, 200, 400, 800, 1600, 3200, 6400, 12800 };   /* spec 11 */
#define N_SPEC_EDGES ((int)(sizeof SPEC_EDGES / sizeof SPEC_EDGES[0]))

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

/* ------------------------------------------------------------ the clock -- */

int64_t __real_esp_timer_get_time(void);
static volatile int64_t g_tick;

int64_t __wrap_esp_timer_get_time(void)
{
    const int64_t d = g_tick;
    for (int64_t i = 1; i < d; i++) (void)__real_esp_timer_get_time();
    return __real_esp_timer_get_time();
}

/* ------------------------------------------------------- the status page -- */

static const char *page(void)
{
    static char buf[8192];
    buf[0] = 0;
    const int64_t t = g_tick;
    g_tick = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    g_tick = t;
    return buf;
}

static bool is_live(const char *p) { return strstr(p, "\"inhibit_live\":true") != NULL; }

static bool trip6(const char *p)
{
    const char *q = strstr(p, "\"abort_reason\":\"");
    return q && !strncmp(q + strlen("\"abort_reason\":\""), "error-frame", 11);
}

typedef struct
{
    bool found;
    long count, min_us, max_us, mean_us;
    int nb;
    long b[NB_MAX];
    char keys[160];      /* the object's keys, in order, comma separated */
} hist_t;

/* The histogram object "name":{...} of the page p. */
static hist_t hist(const char *p, const char *name)
{
    hist_t h;
    memset(&h, 0, sizeof h);
    char k[64];
    snprintf(k, sizeof k, "\"%s\":{", name);
    const char *o = strstr(p, k);
    if (!o) return h;
    o += strlen(k);
    const char *end = strchr(o, '}');
    if (!end) return h;
    h.found = true;
    h.count = h.min_us = h.max_us = h.mean_us = -1;
    const char *q = o;
    while (q < end && *q == '"')
    {
        const char *ke = strchr(q + 1, '"');
        if (!ke || ke > end) break;
        char key[32];
        int kl = (int)(ke - q - 1);
        if (kl > 31) kl = 31;
        memcpy(key, q + 1, (size_t)kl);
        key[kl] = 0;
        if (h.keys[0]) strncat(h.keys, ",", sizeof h.keys - strlen(h.keys) - 1);
        strncat(h.keys, key, sizeof h.keys - strlen(h.keys) - 1);
        const char *v = ke + 2;                 /* past "": */
        if (!strcmp(key, "buckets") && *v == '[')
        {
            v++;
            while (*v && *v != ']' && h.nb < NB_MAX)
            {
                char *e;
                h.b[h.nb++] = strtol(v, &e, 10);
                v = (*e == ',') ? e + 1 : e;
            }
            q = (*v == ']') ? v + 1 : v;
        }
        else
        {
            char *e;
            long n = strtol(v, &e, 10);
            if (!strcmp(key, "count")) h.count = n;
            else if (!strcmp(key, "min_us")) h.min_us = n;
            else if (!strcmp(key, "max_us")) h.max_us = n;
            else if (!strcmp(key, "mean_us")) h.mean_us = n;
            q = e;
        }
        if (*q == ',') q++;
    }
    return h;
}

/* The page's bucket_edges_us: its numeric edges, in order, up to the first entry that is not
 * a number (the page closes the list with the catch-all, "inf"); returns how many. */
static int edges(const char *p, long *out, int max)
{
    const char *q = strstr(p, "\"bucket_edges_us\":[");
    if (!q) return 0;
    q += strlen("\"bucket_edges_us\":[");
    int n = 0;
    while (*q && *q != ']' && n < max)
    {
        char *e;
        const long v = strtol(q, &e, 10);
        if (e == q) break;
        out[n++] = v;
        q = (*e == ',') ? e + 1 : e;
    }
    return n;
}

/* The histogram's own consistency, at every read. */
static int g_reads, g_inconsistent;
static char g_first_bad[200];

static hist_t decide_read(const char *p)
{
    hist_t h = hist(p, "decide");
    if (!h.found) return h;
    g_reads++;
    long sum = 0;
    for (int i = 0; i < h.nb; i++) sum += h.b[i];
    bool ok = sum == h.count && (h.count == 0 || (h.min_us <= h.mean_us && h.mean_us <= h.max_us));
    if (!ok && !g_inconsistent++)
        snprintf(g_first_bad, sizeof g_first_bad, "count %ld, buckets sum %ld, min %ld mean %ld max %ld", h.count,
                 sum, h.min_us, h.mean_us, h.max_us);
    return h;
}

static void invariant_line(const char *cs)
{
    char d[300];
    if (g_inconsistent)
        snprintf(d, sizeof d, "%d of %d reads inconsistent; the first: %s", g_inconsistent, g_reads, g_first_bad);
    else
        snprintf(d, sizeof d, "%d reads: buckets sum to count, min_us <= mean_us <= max_us", g_reads);
    judge(cs, "invariant", g_reads > 0 && !g_inconsistent, d);
}

/* ----------------------------------------------------------- the traffic -- */
/* The interlock set, as trip6ev_test.c sends it. */
static const uint8_t KEY_ON[8] = { 0x10 };
static const uint8_t CONT[8]   = { 11 << 2 };
static const uint8_t SOC[8]    = { 0x4E, 0x20 };
static const uint8_t FLT[8]    = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t SHF[8]    = { 0, 0, 0, 0, 0, 0, 2 << 4 };
static const uint8_t FCN[8]    = { 0, 0, 0, 0x03, 0, 0, 0, 0 };   /* 0x5A0 B5 0 (6.6; Q96) */
static const uint8_t VCM[6]    = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };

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

/* One 0x051, taken by the worker in a turn in which each clock read costs tick us. */
static void vcm_ticked(int64_t us, int64_t tick)
{
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    g_tick = tick;
    ft_run(0);
    for (int i = 0; i < 4 && ft_rx_pending() > 0; i++) ft_run(0);
    g_tick = 0;
    ft_run(us);
}

static void round_of(int64_t us_each, bool with_051)
{
    feed(0x592, KEY_ON, 8, us_each);
    feed(0x440, CONT, 8, us_each);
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
    g_tick = 0;
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_deliver(0x7FF, PAD, 8);
    for (int i = 0; i < 3000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1000);
    ft_stop_worker();
}

/* One event: n interrupts 5 us apart from now, then the clock past them (trip6ev_test.c). */
static void event_of(int n)
{
    const int64_t t0 = ft_now();
    for (int i = 0; i < n; i++) ft_err_irq_at(t0 + (int64_t)i * 5);
    ft_run((int64_t)n * 5 + 10);
}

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

static void set_mode(gen_inhibit_mode_t mode)
{
    gen_inhibit_set_mode(mode, 500);
    ft_run(1000);
    traffic(100 * MS);
}

static const char *mode_name(gen_inhibit_mode_t m)
{
    switch (m)
    {
    case GEN_INHIBIT_OFF: return "OFF";
    case GEN_INHIBIT_OBSERVE: return "OBSERVE";
    case GEN_INHIBIT_RESPOND: return "RESPOND";
    case GEN_INHIBIT_INHIBIT: return "INHIBIT";
    case GEN_INHIBIT_PASSIVE: return "PASSIVE";
    default: return "?";
    }
}

/* ------------------------------------------------------------- the cases -- */

static bool need_decide(const char *cs, const hist_t *h)
{
    if (h->found) return true;
    judge(cs, "present", false, "the status page has no decide object");
    return false;
}

/* N_VCM rounds with a 0x051 each, in the mode the case is in: decide's and rx_gap's
 * differences, and how many 0x051s the test delivered. */
static void count_window(const char *cs, gen_inhibit_mode_t mode, bool rounds, long want)
{
    char d[300];
    const char *p0 = page();
    hist_t d0 = decide_read(p0), r0 = hist(p0, "rx_gap");
    if (!need_decide(cs, &d0)) return;
    const int v0 = ft_delivered_count_id(0x051);
    for (int i = 0; i < N_VCM; i++)
    {
        if (rounds) round_of(1500, true);
        else vcm(9 * MS);
    }
    const char *p1 = page();
    hist_t d1 = decide_read(p1), r1 = hist(p1, "rx_gap");
    const long nv = ft_delivered_count_id(0x051) - v0;
    const long dr = r1.count - r0.count, dd = d1.count - d0.count;
    const bool bus = mode != GEN_INHIBIT_OFF;
    if (bus && dr != nv)
    {
        snprintf(d, sizeof d, "%s: rx_gap.count +%ld for %ld 0x051s delivered: they were not all received", mode_name(mode),
                 dr, nv);
        result(cs, "setup", "VOID", d);
        return;
    }
    if (want < 0) want = nv;
    snprintf(d, sizeof d, "%s: %ld 0x051s delivered (rx_gap.count +%ld): decide.count +%ld (want +%ld)", mode_name(mode),
             nv, dr, dd, want);
    judge(cs, "count", dd == want, d);
}

static void dec_mode(const char *cs, gen_inhibit_mode_t mode)
{
    setup();
    if (!arm_live(cs, mode)) { teardown(); return; }
    count_window(cs, mode, true, -1);
    invariant_line(cs);
    teardown();
}

static void dec_blocked(const char *cs)
{
    char d[200];
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
    for (int i = 0; i < 20; i++) vcm(9 * MS);
    count_window(cs, GEN_INHIBIT_INHIBIT, false, -1);
    const bool live = is_live(page());
    snprintf(d, sizeof d, "0x051 only, no interlock traffic: the inhibit %s (want: not live)", live ? "went live" : "not live");
    result(cs, "setup_not_live", live ? "VOID" : "PASS", d);
    invariant_line(cs);
    teardown();
}

static void dec_latched(const char *cs)
{
    char d[300];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_INHIBIT)) { teardown(); return; }
    const char *p0 = page();
    hist_t d0 = decide_read(p0);
    if (!need_decide(cs, &d0)) { teardown(); return; }
    const int v0 = ft_delivered_count_id(0x051);
    /* 200 error events 40 ms apart (spec 7's 200 within 10 s, Q95; 10 events 200 ms apart
     * until 2026-12-13), as trip6ev_test.c's ev_burst */
    for (int b = 0; b < 200; b++)
    {
        event_of(11);
        traffic(40 * MS);
    }
    for (int i = 0; i < N_VCM; i++) round_of(1500, true);
    const char *p1 = page();
    const bool latched = trip6(p1);
    hist_t d1 = decide_read(p1);
    const long nv = ft_delivered_count_id(0x051) - v0;
    snprintf(d, sizeof d, "200 error events, then %d rounds: trip 6 %s (want latched)", N_VCM,
             latched ? "latched" : "NOT latched");
    result(cs, "setup_latched", latched ? "PASS" : "VOID", d);
    snprintf(d, sizeof d, "INHIBIT through trip 6 and latched: %ld 0x051s delivered, decide.count +%ld (want +%ld)", nv,
             d1.count - d0.count, nv);
    judge(cs, "count", d1.count - d0.count == nv, d);
    invariant_line(cs);
    teardown();
}

static void dec_other(const char *cs, gen_inhibit_mode_t from, gen_inhibit_mode_t to)
{
    setup();
    if (!arm_live(cs, from)) { teardown(); return; }
    set_mode(to);
    count_window(cs, to, true, 0);
    invariant_line(cs);
    teardown();
}

static void dec_fields(const char *cs)
{
    char d[400];
    setup();
    if (!arm_live(cs, GEN_INHIBIT_PASSIVE)) { teardown(); return; }
    const char *p = page();
    hist_t dh = decide_read(p), rh = hist(p, "rx_gap");
    if (!need_decide(cs, &dh)) { teardown(); return; }
    snprintf(d, sizeof d, "decide keys [%s], rx_gap keys [%s]", dh.keys, rh.keys);
    judge(cs, "same_fields", rh.found && !strcmp(dh.keys, rh.keys), d);
    long e[NB_MAX];
    const int ne = edges(p, e, NB_MAX);
    bool spec = ne == N_SPEC_EDGES || ne == N_SPEC_EDGES + 1;
    for (int i = 0; spec && i < N_SPEC_EDGES; i++) spec = e[i] == SPEC_EDGES[i];
    snprintf(d, sizeof d, "bucket_edges_us has %d edges, the first %d %s spec 11's 50..12800", ne, N_SPEC_EDGES,
             spec ? "are" : "are NOT");
    judge(cs, "edges_spec", spec, d);
    snprintf(d, sizeof d, "decide has %d buckets, rx_gap %d, the page's edges %d (want rx_gap's, one per edge and the "
             "catch-all)", dh.nb, rh.nb, ne);
    judge(cs, "buckets", rh.nb > 0 && dh.nb == rh.nb && (dh.nb == ne + 1 || dh.nb == ne), d);
    snprintf(d, sizeof d, "decide.count %ld after the go-live traffic (want > 0: PASSIVE decides on every 0x051)",
             dh.count);
    judge(cs, "populated", dh.count > 0, d);
    invariant_line(cs);
    teardown();
}

/* The bucket i holds values in [lo, hi], inclusive at both ends (spec 11 does not say
 * which bucket a value on an edge goes in); the catch-all has no hi. */
static long lo_of(const long *e, int ne, int i) { (void)ne; return i == 0 ? 0 : e[i - 1]; }
static long hi_of(const long *e, int ne, int i) { return i < ne ? e[i] : 0x7FFFFFFFL; }

static void dec_bucket(const char *cs, gen_inhibit_mode_t mode, int64_t tick)
{
    char d[400];
    setup();
    if (!arm_live(cs, mode)) { teardown(); return; }
    const char *p0 = page();
    hist_t h0 = decide_read(p0);
    if (!need_decide(cs, &h0)) { teardown(); return; }
    long e[NB_MAX];
    const int ne = edges(p0, e, NB_MAX);
    for (int i = 0; i < N_TICKED; i++)
    {
        round_of(1500, false);
        vcm_ticked(1500, tick);
    }
    const char *p1 = page();
    hist_t h1 = decide_read(p1);
    const long dc = h1.count - h0.count;
    snprintf(d, sizeof d, "%s: %d 0x051s with each clock read costing %lld us: decide.count +%ld (want +%d)",
             mode_name(mode), N_TICKED, (long long)tick, dc, N_TICKED);
    judge(cs, "count", dc == N_TICKED, d);
    if (h1.nb != h0.nb || h1.nb < 2 || ne < 1)
    {
        snprintf(d, sizeof d, "decide has %d buckets, the page %d edges", h1.nb, ne);
        judge(cs, "placed", false, d);
        invariant_line(cs);
        teardown();
        return;
    }
    if (h1.max_us < tick)
    {
        snprintf(d, sizeof d, "max_us %ld under the %lld us one clock read costs: decide is not timed on the device's "
                 "esp_timer clock, so this model does not reach it", h1.max_us, (long long)tick);
        result(cs, "placed", "VOID", d);
        invariant_line(cs);
        teardown();
        return;
    }
    /* The N_TICKED new values lie in [tick, max_us1]: every bucket that gained must
     * overlap that range, and the gains must account for them all. */
    char got[200] = "";
    long gained = 0, outside = 0;
    for (int i = 0; i < h1.nb; i++)
    {
        const long g = h1.b[i] - h0.b[i];
        if (g <= 0) continue;
        char one[32];
        snprintf(one, sizeof one, "%s%d:+%ld", got[0] ? " " : "", i, g);
        strncat(got, one, sizeof got - strlen(got) - 1);
        gained += g;
        if (hi_of(e, ne, i) < tick || lo_of(e, ne, i) > h1.max_us) outside += g;
    }
    int want_lo = -1, want_hi = -1;
    for (int i = 0; i < h1.nb; i++)
    {
        if (hi_of(e, ne, i) >= tick && lo_of(e, ne, i) <= h1.max_us)
        {
            if (want_lo < 0) want_lo = i;
            want_hi = i;
        }
    }
    snprintf(d, sizeof d, "values from %lld to max_us %ld: buckets gained %s (want %d in buckets %d..%d by the page's "
             "edges, none outside)", (long long)tick, h1.max_us, got[0] ? got : "none", N_TICKED, want_lo, want_hi);
    judge(cs, "placed", gained == N_TICKED && outside == 0, d);
    if (h1.max_us > h0.max_us)
    {
        int bm = -1;
        for (int i = 0; i < h1.nb; i++)
        {
            if (h1.max_us >= lo_of(e, ne, i) && h1.max_us <= hi_of(e, ne, i) && h1.b[i] - h0.b[i] > 0) bm = i;
        }
        snprintf(d, sizeof d, "max_us rose %ld -> %ld: a bucket holding %ld %s", h0.max_us, h1.max_us, h1.max_us,
                 bm >= 0 ? "gained" : "did NOT gain");
        judge(cs, "max_bucket", bm >= 0, d);
    }
    invariant_line(cs);
    teardown();
}

/* ------------------------------------------------------------------ main -- */

typedef struct { const char *name; gen_inhibit_mode_t mode; int64_t tick; } bucket_case_t;
static const bucket_case_t BUCKETS[] = {
    { "dec_bucket_23", GEN_INHIBIT_PASSIVE, 23 },       { "dec_bucket_71", GEN_INHIBIT_PASSIVE, 71 },
    { "dec_bucket_143", GEN_INHIBIT_PASSIVE, 143 },     { "dec_bucket_307", GEN_INHIBIT_PASSIVE, 307 },
    { "dec_bucket_1201", GEN_INHIBIT_PASSIVE, 1201 },   { "dec_bucket_5003", GEN_INHIBIT_PASSIVE, 5003 },
    { "dec_bucket_20011", GEN_INHIBIT_PASSIVE, 20011 }, { "dec_bucket_inhibit_607", GEN_INHIBIT_INHIBIT, 607 },
};
#define N_BUCKETS ((int)(sizeof BUCKETS / sizeof BUCKETS[0]))

static const char *CASES[] = { "dec_fields", "dec_inhibit", "dec_passive", "dec_blocked", "dec_latched",
                               "dec_observe", "dec_respond", "dec_off" };

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (unsigned i = 0; i < sizeof CASES / sizeof CASES[0]; i++) printf("%s\n", CASES[i]);
        for (int i = 0; i < N_BUCKETS; i++) printf("%s\n", BUCKETS[i].name);
        return 0;
    }
    const char *c = argv[1];
    if      (!strcmp(c, "dec_fields"))  dec_fields(c);
    else if (!strcmp(c, "dec_inhibit")) dec_mode(c, GEN_INHIBIT_INHIBIT);
    else if (!strcmp(c, "dec_passive")) dec_mode(c, GEN_INHIBIT_PASSIVE);
    else if (!strcmp(c, "dec_blocked")) dec_blocked(c);
    else if (!strcmp(c, "dec_latched")) dec_latched(c);
    else if (!strcmp(c, "dec_observe")) dec_other(c, GEN_INHIBIT_INHIBIT, GEN_INHIBIT_OBSERVE);
    else if (!strcmp(c, "dec_respond")) dec_other(c, GEN_INHIBIT_PASSIVE, GEN_INHIBIT_RESPOND);
    else if (!strcmp(c, "dec_off"))     dec_other(c, GEN_INHIBIT_INHIBIT, GEN_INHIBIT_OFF);
    else
    {
        int i = 0;
        while (i < N_BUCKETS && strcmp(c, BUCKETS[i].name)) i++;
        if (i == N_BUCKETS) { fprintf(stderr, "unknown case %s\n", c); return 2; }
        dec_bucket(c, BUCKETS[i].mode, BUCKETS[i].tick);
    }
    printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", c, g_pass, g_bad, g_void);
    return (g_bad || g_void) ? 1 : 0;
}
