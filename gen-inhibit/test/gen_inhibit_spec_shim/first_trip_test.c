/*
 * Spec 7 "The first trip's reason stays until its latch is cleared" (user, 2026-12-28, Q148),
 * on the mock-HAL shim: the page and the wire, with the worker running. The host half of the
 * spec 12.4 row "the first trip's reason" that needs the core called directly (the later trip
 * counted in tx_fail, its event) is ../gen_inhibit_host/first_trip_check.py's.
 * Built by build.sh with NN_TEST=first_trip_test.c, no switch. One case per process
 * (`first_trip_test <case>`; no argument lists the cases).
 *
 * What correct looks like comes from the spec, not the product:
 *   7: "The first trip's reason stays until its latch is cleared. A later trip must not
 *   replace it."
 *   12.4: with an inhibit frame in the transmit buffer, a VCM fault trips; the controller then
 *   reports that frame as failed, or the driver refuses it. "The page and the diag frames keep
 *   the VCM fault as the reason ... After a key-on or a re-arm, the next trip shows its own
 *   reason."
 *   5.2 item 6: an answer withdrawn because the inhibit stops being live is a stand-down:
 *   "A stand-down withdrawal ends the device's wait for that answer's completion." So in the
 *   worker the failure of such an answer is not a failed transmit: `standdown` counts it.
 *   The schema doc: 0x7F8 B0 diag_abort_reason (1 tx failed, 2 VCM fault, 13 not queued).
 *
 * The cases:
 *   ft_keyon         live; an answer is on the wire (3 ms of air time) when 0x617 B7 reads
 *                    0xCA; the answer then completes failed. 1.5 s of rounds: the page's
 *                    abort_reason is the one it gave at the trip, every 0x7F8 reads 2, and the
 *                    page counts one stand-down. Then a key cycle: no reason, live again; the
 *                    next answer fails: another reason, every 0x7F8 after it reads 1.
 *   ft_rearm         the same with a mode request as the clear, and the next answer refused by
 *                    the driver: 0x7F8 reads 13.
 *   ft_sweep_failed  the fault's arrival swept from the 0x051 to past the end of an answer
 *                    that fails, 25 us apart, among other frames 170 us apart (the worker sees
 *                    a completion when a frame wakes it), the page read every 20 us: what comes first
 *                    names the latch, and the reason never changes while latched. VOID unless
 *                    both orders came. The detail says how often the worker gave both the VCM
 *                    fault as the reason and a tx_fail (the row's order).
 *   ft_sweep_refused the same with an answer that waits behind a diag page on the wire (4 ms)
 *                    and is refused by the driver when its turn comes.
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS. Gen-inhibit tester, 2026-12-28.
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
#define FRAME_US     1500          /* one frame per 1.5 ms, as the other spec-shim cases */
#define AIR_US       230           /* a 0x051's own air time, about */
#define VCM_FAULT    2
#define TX_FAILED    1
#define NOT_QUEUED   13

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

typedef struct { bool live, latched; char why[96]; long tx_fail, standdown; } page_t;

static long num(const char *p, const char *key)
{
    char pat[48];
    snprintf(pat, sizeof pat, "\"%s\":", key);
    const char *q = strstr(p, pat);
    return q ? strtol(q + strlen(pat), NULL, 10) : -1;
}

static page_t page(void)
{
    static char buf[8192];
    page_t g;
    memset(&g, 0, sizeof g);
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    g.live = strstr(buf, "\"inhibit_live\":true") != NULL;
    g.latched = strstr(buf, "\"abort_latched\":true") != NULL;
    g.tx_fail = num(buf, "tx_fail");
    g.standdown = num(buf, "standdown");
    const char *q = strstr(buf, "\"abort_reason\":\"");
    if (q)
    {
        q += strlen("\"abort_reason\":\"");
        for (size_t i = 0; q[i] && q[i] != '"' && i < sizeof g.why - 1; i++) g.why[i] = q[i];
    }
    return g;
}

/* ----------------------------------------------------------- the traffic -- */

static const uint8_t CONT[8] = { 11 << 2 };                              /* closed */
static const uint8_t SOC[8]  = { 0x4E, 0x20 };                           /* 50.00 % */
static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 3 << 4 };             /* Drive */
static const uint8_t FCN[8]  = { 0, 0, 0, 0x03, 0, 0, 0, 0 };            /* 0x5A0, B5 0 */
static uint8_t g_ctr;
static bool g_key;

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

static void command(int64_t us)
{
    uint8_t cmd[6] = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };             /* engine-off null */
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, us);
}

static void fault(uint8_t b7, int64_t us)
{
    const uint8_t f[8] = { 0, 0, 0, 0, 0, 0, 0, b7 };
    feed(0x617, f, 8, us);
}

/* A frame the device does not use: it only wakes the worker, as the truck's other frames do. */
static void other_frame(int64_t us)
{
    static const uint8_t z[8] = { 0 };
    feed(0x123, z, 8, us);
}

/* A round of the interlock set, no fault in it; the command last. */
static void round_of(void)
{
    const uint8_t k[8] = { g_key ? 0x10 : 0x00 };
    feed(0x592, k, 8, FRAME_US);
    feed(0x440, CONT, 8, FRAME_US);
    feed(0x411, SOC, 8, FRAME_US);
    fault(0xC8, FRAME_US);
    feed(0x639, SHF, 8, FRAME_US);
    feed(0x5A0, FCN, 8, FRAME_US);
    command(FRAME_US);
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
    g_key = true;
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

static void arm(void)
{
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(1000);
}

static bool until_live(void)
{
    const int64_t end = ft_now() + GO_LIVE_US;
    while (ft_now() < end)
    {
        round_of();
        if (page().live) return true;
    }
    return false;
}

static void rounds(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end) round_of();
}

/* 0x7F8 B0 on the wire in [a, b): how many frames, and how many do not read `want`. */
static void pages_7f8(int64_t a, int64_t b, int want, int *n, int *other, int *last)
{
    *n = *other = 0;
    *last = -1;
    for (int i = 0; i < ft_wire_count(); i++)
    {
        const ft_frame_t *f = ft_wire(i);
        if (f->id != 0x7F8 || f->foreign || f->t_queued < a || f->t_done >= b) continue;
        ++*n;
        *last = f->data[0];
        if (f->data[0] != want) ++*other;
    }
}

/* The device's newest 0x051 handed to the driver, or NULL. */
static const ft_frame_t *newest_answer(void)
{
    for (int i = ft_sent_count() - 1; i >= 0; i--)
        if (ft_sent(i)->id == 0x051 && !ft_sent(i)->foreign) return ft_sent(i);
    return NULL;
}

/* --------------------------------------------------------------- the cases -- */

static void clear_case(const char *cs, bool keyon)
{
    char d[400];
    int n, other, last;
    setup();
    arm();
    if (!until_live())
    {
        result(cs, "setup", "VOID", "never went live on the interlock set");
        teardown();
        return;
    }
    rounds(100 * MS);
    const page_t p0 = page();

    /* An answer with 3 ms of air time, marked to fail; the fault 300 us into it. */
    ft_set_air_time_id(0x051, 3000);
    ft_fail_id(0x051, 1);
    command(300);
    fault(0xCA, 300);
    const int64_t t_trip = ft_now();
    const page_t p1 = page();
    const ft_frame_t *a = newest_answer();
    const bool in_buffer = a && a->t_done < 0;
    ft_run(4000);
    a = newest_answer();
    const bool failed = a && a->failed && a->t_done > t_trip;
    ft_set_air_time_id(0x051, AIR_US);
    if (!p0.live || !p1.latched || !p1.why[0] || !in_buffer || !failed)
    {
        snprintf(d, sizeof d, "the order was not made: live %d, latched %d on \"%s\", answer in the buffer %d, then "
                 "failed %d", p0.live, p1.latched, p1.why, in_buffer, failed);
        result(cs, "order", "VOID", d);
        teardown();
        return;
    }
    rounds(1500 * MS);                      /* one 0x7F8 every 1.2 s (spec 10) */
    const int64_t t_clear = ft_now();
    const page_t p2 = page();
    snprintf(d, sizeof d, "reason \"%s\" at the trip, \"%s\" 1.5 s after the answer failed, latched %d", p1.why, p2.why,
             p2.latched);
    judge(cs, "page_keeps", p2.latched && !strcmp(p1.why, p2.why) && strstr(p1.why, "0x617") != NULL, d);
    pages_7f8(t_trip, t_clear, VCM_FAULT, &n, &other, &last);
    snprintf(d, sizeof d, "%d 0x7F8 since the trip, %d not reading 2, the last %d", n, other, last);
    if (!n) result(cs, "diag_keeps", "VOID", d);
    else judge(cs, "diag_keeps", other == 0, d);
    snprintf(d, sizeof d, "standdown %ld -> %ld (want up by 1); recorded: tx_fail %ld -> %ld", p0.standdown,
             p2.standdown, p0.tx_fail, p2.tx_fail);
    judge(cs, "standdown", p0.standdown >= 0 && p2.standdown == p0.standdown + 1, d);

    if (keyon)
    {
        g_key = false;
        rounds(100 * MS);
        g_key = true;
        round_of();
    }
    else arm();
    const page_t p3 = page();
    snprintf(d, sizeof d, "after the %s: latched %d, reason \"%s\" (want 0, none)", keyon ? "key-on" : "re-arm",
             p3.latched, p3.why);
    judge(cs, "clear", !p3.latched && strcmp(p3.why, p1.why) != 0, d);
    if (!until_live())
    {
        result(cs, "live_again", "VOID", "did not go live again after the clear");
        teardown();
        return;
    }
    if (keyon) ft_fail_id(0x051, 1);
    else ft_refuse_id(0x051, 1);
    const int64_t t_next = ft_now();
    command(FRAME_US);
    round_of();
    const page_t p4 = page();
    rounds(1500 * MS);
    const page_t p5 = page();
    const int want = keyon ? TX_FAILED : NOT_QUEUED;
    snprintf(d, sizeof d, "the next answer %s: latched %d, reason \"%s\", 1.5 s later \"%s\" (want its own, not \"%s\")",
             keyon ? "fails" : "is refused", p4.latched, p4.why, p5.why, p1.why);
    judge(cs, "next_page", p4.latched && p4.why[0] && strcmp(p4.why, p1.why) && !strcmp(p4.why, p5.why), d);
    pages_7f8(t_next + 5 * MS, ft_now(), want, &n, &other, &last);
    snprintf(d, sizeof d, "%d 0x7F8 since that trip, %d not reading %d, the last %d", n, other, want, last);
    if (!n) result(cs, "next_diag", "VOID", d);
    else judge(cs, "next_diag", other == 0, d);
    teardown();
}

static void ft_keyon(const char *cs) { clear_case(cs, true); }
static void ft_rearm(const char *cs) { clear_case(cs, false); }

/* Rounds until a diag page is on the wire, 200 us or less into it; true when one is. The
 * worker hands a page over in the pass after an answer completes. */
static bool diag_on_wire(void)
{
    for (int i = 0; i < 100; i++)
    {
        round_of();
        other_frame(200);
        const ft_frame_t *f = ft_sent_count() ? ft_sent(ft_sent_count() - 1) : NULL;
        if (f && f->id != 0x051 && !f->foreign && f->t_done < 0) return true;
    }
    return false;
}

static void sweep(const char *cs, bool refused)
{
    char d[600], fault_text[96] = "", first_bad[260] = "";
    int runs = 0, by_fault = 0, by_tx = 0, changed = 0, row_order = 0, not_made = 0;
    bool last_tx = false;       /* the last arrival, long after the answer's end, must lose */
    const int step = refused ? 100 : 25, end = refused ? 6000 : 1500;
    setup();
    arm();
    if (refused)
        for (uint32_t id = 0x7F1; id <= 0x7F9; id++) ft_set_air_time_id(id, 4000);
    for (int off = -step; off <= end; off += step)
    {
        /* the first pass has no failure in it: the fault's own text */
        const bool ctl = off < 0;
        if (off >= 0) arm();
        if (!until_live() || (refused && !diag_on_wire()) || !page().live)
        {
            not_made++;
            continue;
        }
        const page_t p0 = page();
        if (!refused) ft_set_air_time_id(0x051, 1000);
        if (!ctl && refused) ft_refuse_id(0x051, 1);
        if (!ctl && !refused) ft_fail_id(0x051, 1);
        const int64_t t0 = ft_now();
        char why[96] = "";
        bool given = false, bad = false;
        int64_t t_other = t0 + 90;
        command(0);
        while (ft_now() < t0 + end + 6 * MS)
        {
            if (!given && ft_now() - t0 >= (ctl ? 0 : off))
            {
                fault(0xCA, 0);
                given = true;
            }
            if (ft_now() >= t_other)
            {
                other_frame(0);
                t_other += 170;
            }
            ft_run(20);
            const page_t p = page();
            if (!p.latched) continue;
            if (!why[0]) snprintf(why, sizeof why, "%s", p.why);
            else if (strcmp(why, p.why) && !bad)
            {
                bad = true;
                snprintf(first_bad, sizeof first_bad, "; at %d us \"%s\" became \"%s\"", off, why, p.why);
            }
        }
        const page_t p1 = page();
        ft_set_air_time_id(0x051, AIR_US);
        twai_fake_clear_fail_rules();   /* an answer given up first leaves its rule unused */
        twai_fake_clear_refuse_rules();
        if (ctl)
        {
            snprintf(fault_text, sizeof fault_text, "%s", why);
            continue;
        }
        runs++;
        changed += bad;
        if (!strcmp(why, fault_text)) by_fault++;
        else if (why[0]) by_tx++;
        else not_made++;
        last_tx = why[0] && strcmp(why, fault_text);
        if (!strcmp(p1.why, fault_text) && p1.tx_fail > p0.tx_fail) row_order++;
    }
    snprintf(d, sizeof d, "%d arrivals %d us apart: %d latched on the fault, %d on the failed transmit, %d on neither; the "
             "reason changed while latched in %d%s; recorded: the fault as the reason and a tx_fail in %d", runs, step,
             by_fault, by_tx, not_made, changed, first_bad, row_order);
    if (!fault_text[0] || !by_fault || !by_tx || !last_tx || not_made) result(cs, "first_stays", "VOID", d);
    else judge(cs, "first_stays", changed == 0, d);
    teardown();
}

static void ft_sweep_failed(const char *cs) { sweep(cs, false); }
static void ft_sweep_refused(const char *cs) { sweep(cs, true); }

/* --------------------------------------------------------------- the main -- */

typedef struct { const char *name; void (*fn)(const char *); } case_t;

static const case_t CASES[] = {
    { "ft_keyon", ft_keyon },
    { "ft_rearm", ft_rearm },
    { "ft_sweep_failed", ft_sweep_failed },
    { "ft_sweep_refused", ft_sweep_refused },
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
