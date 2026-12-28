/*
 * Spec 12.4's row "The shortest truck gaps" (added 2026-12-28, user, Q111d and
 * Q114), the whole worker's half, on the mock-HAL shim. The scheduler's half is
 * gaps_sched_test.c, with the same schedules (truck_gaps.h) and the same
 * checks (gaps_judge.h). Built by build.sh with NN_TEST=gaps_test.c and
 * host_env.GAPS_BUILD_ARGS (the two wraps below). One run per process
 * (`gaps_test <run>`; no argument lists them), as nonode_test: the firmware's
 * statics outlive ft_reset(). Gen-inhibit tester, 2026-12-28.
 *
 * THE RUNS. <case>_d<decide>_p<preemption>, for each truck_gaps.h case, decide
 * time (1001, 1315, 1373, 1600 us) and preemption (0, 2390 us): RESULT lines
 * for a realistic case's pass conditions, REPORT lines for an unrealistic case
 * and for WIRE and WITHDRAWN with the preemption (gaps_judge.h; Q123).
 * And three can-fails on the worker, each a run where a check must fail:
 *   cf_noskip  short397 at decide 4000 us, no preemption: the answer to the
 *              command before the 3.97 ms gap cannot be on time (NOSKIP);
 *   cf_wire    short397 at decide 3800 us, no preemption: queued 3800 us after
 *              its command, the answer ends after the next command at
 *              3970 us, whatever the device does (WIRE);
 *   cf_notrip  u_1s at decide 4000 us, no preemption: three misses within
 *              0.8 s (NOTRIP).
 *
 * EACH RUN. Live in INHIBIT, by the interlock rounds decide_test.c uses; then
 * every frame at 276 us of air time (ft_set_air_time(TG_AIR_US): spec 12.3's
 * figure, for the answer, the VCM's command and a diag page alike); then the
 * decide time held and the preemption added (below); then the schedule's
 * 0x051 delivered at their times. The interlock frames (0x592, 0x440, 0x411,
 * 0x617, 0x639, 0x5A0) come one at a time, half way through each gap of 8 ms
 * or more, so each is fresh about every 60 ms; none falls in a short gap or in
 * the decision before it.
 *
 * THE DECIDE TIME, HELD. Spec 11's `decide` runs from the receipt of a 0x051
 * (the worker's t_rx, gi_on_frame()'s `now`) to the end of the decision. A
 * wrap of gi_on_frame() (-Wl,--wrap=gi_on_frame), after the call returns,
 * waits with the fake's esp_rom_delay_us() until `now + decide`: on the
 * shim, a busy wait of the worker's lets virtual time and the controller run
 * and gives the test a turn at each grant (the harness's wait hook), as a
 * worker that holds the CPU would. Then the preemption: a wrap of
 * esp_timer_get_time() (-Wl,--wrap=esp_timer_get_time), armed by the
 * gi_on_frame() wrap, waits `preempt` us after the worker's next clock read
 * returns its time. That read is the one that ends `decide`, so the page's
 * `decide` reads the decision only, and the answer is queued after both, as
 * spec 12.3 counts them. Only a 0x051 is held.
 *
 * TIME. The test advances virtual time in 10 us steps from each command until
 * 1 ms after its decision and preemption end, and in one step elsewhere; a
 * worker turn can run the clock to the test's grant, so the steps bound how
 * late the worker sees a frame that waited for it. A command's time in the
 * result is when it was delivered (a clock read costs 1 us on the shim).
 *
 * WHICH ANSWER IS WHICH. The answer to a command carries the command's counter
 * plus one in byte 5's low nibble; a frame on the wire is placed at the last
 * command with that counter delivered before the frame was queued.
 *
 * A TRIP ENDS THE JUDGING: nothing answers after a latch, so the answers
 * judged are those whose deadline came before the latch was first seen.
 *
 * SETUP, never a pass (RESULT <run> setup VOID): live before the schedule; the
 * page's `decide` max from the held time to 10 us more; every 0x051 of the
 * schedule held; no frame delivered more than 50 us after its time.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "gen_inhibit_core.h"
#include "driver/twai.h"
#include "esp_log.h"
#include "can.h"
#include "spec_layer.h"
#include "twai_fake.h"
#include "truck_gaps.h"
#include "gaps_judge.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS              1000LL
#define STEP_US         10
#define FINE_PAD_US     1000
#define DECIDE_SLACK_US 10
#define LATE_MAX_US     50

static int g_pass, g_bad, g_void;

static void count(const char *v)
{
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
}

/* ------------------------------------------------- the hold (two wraps) --- */

void esp_rom_delay_us(uint32_t us);

static int64_t g_hold_decide, g_hold_preempt, g_preempt_armed;
static int     g_holds;

void __real_gi_on_frame(gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data,
                        int64_t now, gi_emit_t *out, gi_events_t *ev);
void __wrap_gi_on_frame(gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data,
                        int64_t now, gi_emit_t *out, gi_events_t *ev);
int64_t __real_esp_timer_get_time(void);
int64_t __wrap_esp_timer_get_time(void);

void __wrap_gi_on_frame(gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data,
                        int64_t now, gi_emit_t *out, gi_events_t *ev)
{
    __real_gi_on_frame(st, id, dlc, data, now, out, ev);
    if (g_hold_decide > 0 && id == 0x051)
    {
        const int64_t until = now + g_hold_decide;
        if (ft_now() < until) esp_rom_delay_us((uint32_t)(until - ft_now()));
        g_preempt_armed = g_hold_preempt;
        g_holds++;
    }
}

int64_t __wrap_esp_timer_get_time(void)
{
    const int64_t t = __real_esp_timer_get_time();
    if (g_preempt_armed > 0)
    {
        const int64_t p = g_preempt_armed;
        g_preempt_armed = 0;
        esp_rom_delay_us((uint32_t)p);
    }
    return t;
}

/* ------------------------------------------------------- the status page -- */

static const char *page(void)
{
    static char buf[8192];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    return buf;
}

static long num(const char *p, const char *key)
{
    const char *q = strstr(p, key);
    return q ? strtol(q + strlen(key), NULL, 10) : -1;
}

static bool is_live(const char *p) { return strstr(p, "\"inhibit_live\":true") != NULL; }

/* The page's decide max_us, or -1. */
static long decide_max(const char *p)
{
    const char *o = strstr(p, "\"decide\":{");
    return o ? num(o, "\"max_us\":") : -1;
}

/* ----------------------------------------------------------- the traffic -- */

static const uint8_t KEY_ON[8] = { 0x10 };
static const uint8_t CONT[8]   = { 11 << 2 };
static const uint8_t SOC[8]    = { 0x4E, 0x20 };
static const uint8_t FLT[8]    = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t SHF[8]    = { 0, 0, 0, 0, 0, 0, 2 << 4 };
static const uint8_t FCN[8]    = { 0, 0, 0, 0x03, 0, 0, 0, 0 };   /* 0x5A0 B5 0 (6.6; Q96) */
static const uint8_t VCM[6]    = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };

static uint8_t g_ctr;

static void drain(void)
{
    for (int i = 0; i < 64 && ft_rx_pending() > 0 && ft_in_receive(); i++) ft_run(0);
}

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    drain();
}

static void round_of(int64_t us_each)
{
    uint8_t cmd[6];
    feed(0x592, KEY_ON, 8, us_each);
    feed(0x440, CONT, 8, us_each);
    feed(0x411, SOC, 8, us_each);
    feed(0x617, FLT, 8, us_each);
    feed(0x639, SHF, 8, us_each);
    feed(0x5A0, FCN, 8, us_each);
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, us_each);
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
    g_hold_decide = g_hold_preempt = g_preempt_armed = 0;
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_deliver(0x7FF, PAD, 8);
    for (int i = 0; i < 3000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1000);
    ft_stop_worker();
}

/* ------------------------------------------------------------ one run ---- */

typedef struct
{
    int64_t  at;
    uint32_t id;
    uint8_t  dlc;
    uint8_t  data[8];
    int      cmd;        /* the command's index, or -1 */
} ev_t;

static ev_t g_ev[2 * (TG_MAX + 1) + 8];

static void note_page(gres_t *r)
{
    const char *p = page();
    const long w = num(p, "\"skip_window\":");
    if (w > (long)r->max_window) r->max_window = (uint32_t)w;
    if (!r->trip && strstr(p, "\"abort_latched\":true"))
    {
        r->trip = true;
        int seen = 0;
        while (seen < r->ncmd && r->t[seen] > 0 && r->t[seen] <= ft_now()) seen++;
        r->judged_to = (seen > 0) ? seen - 1 : 0;
        const char *a = strstr(p, "\"abort_reason\":\"");
        if (a)
        {
            a += strlen("\"abort_reason\":\"");
            int n = 0;
            while (a[n] && a[n] != '"' && n < (int)sizeof(r->trip_reason) - 1) n++;
            memcpy(r->trip_reason, a, (size_t)n);
            r->trip_reason[n] = 0;
        }
    }
}

static void advance_to(int64_t t, int64_t fine_until, gres_t *r)
{
    while (ft_now() < t)
    {
        int64_t step = t - ft_now();
        if (ft_now() < fine_until && step > STEP_US) step = STEP_US;
        ft_run(step);
        drain();
    }
    note_page(r);
}

/* Returns false, with `setup` saying why, when the run did not set up. */
static bool run(const tg_case_t *c, int64_t decide, int64_t preempt, gres_t *r,
                char *why, int why_len)
{
    memset(r, 0, sizeof(*r));
    r->name = c->name;
    r->decide = decide;
    r->preempt = preempt;
    r->ncmd = c->n + 1;
    r->judged_to = r->ncmd - 1;
    why[0] = 0;

    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int64_t live_by = ft_now() + 2500 * MS;     /* spec 6.2's 1.5 s wake guard, 1 s more */
    while (ft_now() < live_by && !is_live(page())) round_of(1500);
    if (!is_live(page()))
    {
        snprintf(why, (size_t)why_len, "not live 2.5 s after the arm");
        teardown();
        return false;
    }
    round_of(1500);
    ft_set_air_time(TG_AIR_US);
    const char *p = page();
    const long sk0 = num(p, "\"skipped\":"), skw0 = num(p, "\"skipped_withdrawn\":");
    const long skl0 = num(p, "\"skipped_late\":"), low0 = num(p, "\"late_on_wire\":");
    if (sk0 < 0 || skw0 < 0 || skl0 < 0 || low0 < 0)
    {
        snprintf(why, (size_t)why_len, "the page has no skipped, skipped_withdrawn, skipped_late "
                 "or late_on_wire");
        teardown();
        return false;
    }
    const int w0 = ft_wire_count();
    g_hold_decide = decide;
    g_hold_preempt = preempt;
    g_holds = 0;

    /* The schedule, with the interlock frames between its commands. */
    static const struct { uint32_t id; const uint8_t *d; } IL[6] = {
        { 0x592, KEY_ON }, { 0x440, CONT }, { 0x411, SOC }, { 0x617, FLT }, { 0x639, SHF },
        { 0x5A0, FCN },
    };
    uint8_t ctrs[TG_MAX + 1];
    int nev = 0, il = 0;
    int64_t at = ft_now() + 5000;
    for (int k = 0; k < r->ncmd; k++)
    {
        if (k > 0) at += c->gap[k - 1];
        ctrs[k] = (uint8_t)(g_ctr++ & 0x0F);
        ev_t *e = &g_ev[nev++];
        memset(e, 0, sizeof(*e));
        e->at = at;
        e->id = 0x051;
        e->dlc = 6;
        memcpy(e->data, VCM, 6);
        e->data[5] = ctrs[k];
        e->cmd = k;
        if (k < c->n && c->gap[k] >= 8000)
        {
            ev_t *f = &g_ev[nev++];
            memset(f, 0, sizeof(*f));
            f->at = at + c->gap[k] / 2;
            f->id = IL[il].id;
            f->dlc = 8;
            memcpy(f->data, IL[il].d, 8);
            f->cmd = -1;
            il = (il + 1) % 6;
        }
    }

    int64_t fine_until = 0, max_behind = 0;
    for (int i = 0; i < nev; i++)
    {
        const ev_t *e = &g_ev[i];
        advance_to(e->at, fine_until, r);
        if (ft_now() - e->at > max_behind) max_behind = ft_now() - e->at;
        ft_deliver(e->id, e->data, e->dlc);
        if (e->cmd >= 0)
        {
            r->t[e->cmd] = ft_now();
            fine_until = e->at + decide + preempt + FINE_PAD_US;
        }
        drain();
    }
    advance_to(r->t[r->ncmd - 1] + 20000, fine_until, r);   /* the last answer */

    for (int i = w0; i < ft_wire_count(); i++)
    {
        const ft_frame_t *f = ft_wire(i);
        if (f->id != 0x051 || f->t_queued < r->t[0]) continue;
        int k = -1;
        for (int j = 0; j < r->ncmd && r->t[j] <= f->t_queued; j++)
        {
            if (((ctrs[j] + 1) & 0x0F) == (f->data[5] & 0x0F)) k = j;
        }
        if (k < 0) { r->unplaced++; continue; }
        r->on_wire[k]++;
        r->done[k] = f->t_done;
    }
    for (int k = 0; k < r->ncmd; k++) if (!r->on_wire[k]) r->done[k] = -1;
    p = page();
    r->skipped = (uint32_t)(num(p, "\"skipped\":") - sk0);
    r->skipped_withdrawn = (uint32_t)(num(p, "\"skipped_withdrawn\":") - skw0);
    r->skipped_late = (uint32_t)(num(p, "\"skipped_late\":") - skl0);
    r->late_on_wire = (uint32_t)(num(p, "\"late_on_wire\":") - low0);
    const long dmax = decide_max(p);
    const int held = g_holds;
    g_hold_decide = g_hold_preempt = 0;
    teardown();

    if (max_behind > LATE_MAX_US)
    {
        snprintf(why, (size_t)why_len, "a frame was delivered %lld us after its time (at most %d)",
                 (long long)max_behind, LATE_MAX_US);
        return false;
    }
    if (!r->trip && (dmax < decide || dmax > decide + DECIDE_SLACK_US || held != r->ncmd))
    {
        snprintf(why, (size_t)why_len, "the hold did not take: decide max_us %ld for %lld held, "
                 "%d of %d commands held", dmax, (long long)decide, held, r->ncmd);
        return false;
    }
    printf("NOTE %s_d%lld_p%lld decide max_us %ld; frames delivered up to %lld us after their "
           "times\n", c->id, (long long)decide, (long long)preempt, dmax, (long long)max_behind);
    return true;
}

/* --------------------------------------------------------------- the runs -- */

static const struct { const char *name; const char *what; int which; int decide, ck; } CF[3] = {
    { "cf_noskip", "decide 4000 us, no preemption, 3.97 ms after 16.7 ms", 0, 4000, CK_NOSKIP },
    { "cf_wire",   "decide 3800 us, no preemption, 3.97 ms after 16.7 ms", 0, 3800, CK_WIRE },
    { "cf_notrip", "decide 4000 us, no preemption, three 3.97 ms gaps 0.4 s apart", 4, 4000,
      CK_NOTRIP },
};

static void list_runs(void)
{
    for (int i = 0; i < 3; i++) printf("%s\n", CF[i].name);
    tg_case_t c;
    for (int w = 0; w < TG_CASES; w++)
    {
        tg_build(w, &c);
        for (int di = 0; di < 4; di++)
            for (int pi = 0; pi < 2; pi++)
                printf("%s_d%d_p%d\n", c.id, (int)TG_DECIDE_US[di], (int)TG_PREEMPT_US[pi]);
    }
}

int main(int argc, char **argv)
{
    if (argc < 2) { list_runs(); return 0; }
    const char *name = argv[1];
    tg_case_t c;
    gres_t r;
    char why[200];

    for (int i = 0; i < 3; i++)
    {
        if (strcmp(name, CF[i].name)) continue;
        tg_build(CF[i].which, &c);
        if (!run(&c, CF[i].decide, 0, &r, why, sizeof why))
        {
            printf("RESULT %s can_fail VOID %s\n", name, why);
            count("VOID");
        }
        else
        {
            char w[CK_N][240];
            const unsigned f = gj_judge(&r, w);
            const bool failed = (f & (1u << CF[i].ck)) != 0;
            printf("RESULT %s can_fail %s %s: %s %s (%s)\n", name,
                   failed ? "PASS" : "NOT-AS-SPECIFIED", CF[i].what, CK_NAME[CF[i].ck],
                   failed ? "fails" : "DID NOT FAIL", w[CF[i].ck]);
            count(failed ? "PASS" : "NOT-AS-SPECIFIED");
        }
        printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", name, g_pass, g_bad, g_void);
        return (g_bad || g_void) ? 1 : 0;
    }

    for (int w = 0; w < TG_CASES; w++)
    {
        tg_build(w, &c);
        for (int di = 0; di < 4; di++)
        {
            for (int pi = 0; pi < 2; pi++)
            {
                char rn[80];
                snprintf(rn, sizeof rn, "%s_d%d_p%d", c.id, (int)TG_DECIDE_US[di],
                         (int)TG_PREEMPT_US[pi]);
                if (strcmp(rn, name)) continue;
                if (!tg_ok(&c) || !run(&c, TG_DECIDE_US[di], TG_PREEMPT_US[pi], &r, why, sizeof why))
                {
                    printf("RESULT %s setup VOID %s\n", rn, tg_ok(&c) ? why : "the schedule is too long");
                    count("VOID");
                }
                else
                {
                    const unsigned f = gj_lines(rn, &r, c.realistic);
                    if (c.realistic)
                    {
                        for (int i = 0; i < CK_N; i++)
                        {
                            if (!gj_pass_condition(i, &r)) continue;
                            count((f & (1u << i)) ? "NOT-AS-SPECIFIED" : "PASS");
                        }
                    }
                }
                printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", rn, g_pass, g_bad,
                       g_void);
                return (g_bad || g_void) ? 1 : 0;
            }
        }
    }
    fprintf(stderr, "unknown run %s\n", name);
    return 2;
}
