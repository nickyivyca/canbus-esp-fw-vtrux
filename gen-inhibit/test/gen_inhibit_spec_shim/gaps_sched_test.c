/*
 * Spec 12.4's row "The shortest truck gaps" (added 2026-12-28, user, Q111d and
 * Q114), the scheduler's half: gi_sched.c as shipped on the implementor's
 * transmit-buffer model ../gen_inhibit_sched/fake_buf.c, not edited. The whole
 * worker's half is gaps_test.c, with the same schedules (truck_gaps.h) and the
 * same checks (gaps_judge.h). Gen-inhibit tester, 2026-12-28.
 *
 *   gcc -std=c11 -O1 -I. -I../gen_inhibit_sched -I../../firmware/main \
 *       gaps_sched_test.c ../gen_inhibit_sched/fake_buf.c ../../firmware/main/gi_sched.c
 *
 * One process runs everything: the checks' can-fails on made-up results, the
 * can-fails on the scheduler, then every case at every decide time and
 * preemption. RESULT lines for the realistic cases' pass conditions and the
 * can-fails; REPORT lines for the unrealistic cases, and for WIRE and WITHDRAWN
 * of a realistic case with the added preemption (gaps_judge.h; Q123). Exit 0
 * only when every RESULT line is PASS.
 *
 * THE WORKER, AS THIS FILE DRIVES THE SCHEDULER. The calls for each dequeued
 * command are the ones gi_sched.h gives the worker, in its order:
 * gs_rx_dequeued() (with the frames waiting at the receive, if the command
 * waited for the worker), gs_tick(), gs_command_received(), gs_tick(). Then
 * the decision takes `decide` us and the preemption `preempt` us, with no
 * tick; the buffer runs on, and a command that arrives meanwhile waits in the
 * receive queue (the count the scheduler reads, fb_set_rx_waiting()). Then the
 * answer is queued and ticked, and the worker goes back to its receive: it
 * blocks, with no tick, until the next command arrives, or takes the one that
 * waited. This is the order spec 5.2 and gi_sched.h's interface give; the
 * worker that really does it is gaps_test.c's.
 *
 * THE MODEL, NOT EDITED. fake_buf transmits every frame for one air time:
 * fb_stick_transmitting(276) makes that 276 us, spec 12.3's figure for the
 * answer's own frame (truck_gaps.h, TG_AIR_US). The bus is idle: a frame
 * handed over starts 1 us later. Its wire log holds 64 frames, fewer than a
 * run sends, so this file times each frame itself: it wraps the HAL fake_buf
 * gives (submit, abort-if-awaiting, the spin), steps the model 1 us at a time
 * while a frame is in the buffer, and books the frame on the wire when the
 * buffer frees with no abort command issued for it (an abort here removes an
 * AWAITING frame: no race or no-effect episode is armed). The first 64 it
 * books are checked against fake_buf's own wire log, frame by frame (the
 * `setup` line).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fake_buf.h"
#include "gi_sched.h"
#include "truck_gaps.h"
#include "gaps_judge.h"

#define ID_INHIBIT 0x051
#define MARK       0xA5      /* data[2] of every answer of a run */

static int g_pass, g_bad, g_void;

static void count(const char *v)
{
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
}

/* ------------------------------------------------ the HAL, wrapped -------- */

static const gs_hal_t *g_fb;
static gs_hal_t g_hal;

static bool       g_have;       /* a frame of ours is in the buffer */
static bool       g_cmd_hit;    /* an abort command was issued for it */
static gi_frame_t g_frame;

#define LOG_MAX 1024
static struct { uint32_t id; uint8_t data[8]; int64_t done; } g_log[LOG_MAX];
static int g_nlog, g_log_over;

/* The buffer has freed: on the wire unless an abort command removed it. */
static void note_free(void)
{
    if (!g_have || fb_outstanding_now()) return;
    g_have = false;
    if (g_cmd_hit) return;
    if (g_nlog < LOG_MAX)
    {
        g_log[g_nlog].id = g_frame.id;
        memcpy(g_log[g_nlog].data, g_frame.data, 8);
        g_log[g_nlog].done = fb_now();
        g_nlog++;
    }
    else g_log_over++;
}

static bool w_submit(void *ctx, const gi_frame_t *f)
{
    note_free();
    const bool ok = g_fb->submit(ctx, f);
    if (ok)
    {
        g_frame = *f;
        g_have = true;
        g_cmd_hit = false;
    }
    return ok;
}

static gs_buf_t w_abort(void *ctx)
{
    const gs_buf_t s = g_fb->abort_if_awaiting(ctx);
    if (s == GS_BUF_AWAITING) g_cmd_hit = true;     /* the command was issued */
    return s;
}

static void w_spin(void *ctx, uint32_t us)
{
    for (uint32_t i = 0; i < us; i++)
    {
        g_fb->spin_us(ctx, 1);
        note_free();
    }
}

static const gs_hal_t *hal(void)
{
    g_fb = fb_hal();
    g_hal = *g_fb;
    g_hal.submit = w_submit;
    g_hal.abort_if_awaiting = w_abort;
    g_hal.spin_us = w_spin;
    return &g_hal;
}

/* Run the model to t: 1 us at a time while a frame is in the buffer. */
static void adv_to(int64_t t)
{
    while (fb_now() < t)
    {
        if (g_have)
        {
            fb_advance(1);
            note_free();
        }
        else fb_advance(t - fb_now());
    }
}

/* ------------------------------------------------------------ one run ---- */

static bool run(const tg_case_t *c, int64_t decide, int64_t preempt, gres_t *r,
                char *setup, int setup_len)
{
    memset(r, 0, sizeof(*r));
    r->name = c->name;
    r->decide = decide;
    r->preempt = preempt;
    r->ncmd = c->n + 1;
    r->judged_to = r->ncmd - 1;
    r->t[0] = 1000;
    for (int k = 0; k < c->n; k++) r->t[k + 1] = r->t[k] + c->gap[k];
    for (int k = 0; k < r->ncmd; k++) r->done[k] = -1;

    fb_reset();
    fb_stick_transmitting(TG_AIR_US);
    g_have = false;
    g_nlog = g_log_over = 0;
    gs_t s;
    gs_init(&s, hal());
    int refused = 0;

    for (int k = 0; k < r->ncmd; k++)
    {
        bool waited = false;
        if (fb_now() < r->t[k]) adv_to(r->t[k]);
        else waited = true;

        uint32_t behind = 0;
        for (int j = k + 1; j < r->ncmd && r->t[j] <= fb_now(); j++) behind++;
        fb_set_rx_waiting(behind);

        const uint32_t wb = (waited && gs_timed_in_flight(&s)) ? 1 + behind : 0;
        gs_rx_dequeued(&s, true, wb);
        gs_tick(&s, fb_now());
        (void)gs_command_received(&s, fb_now());
        gs_tick(&s, fb_now());
        note_free();
        if (gs_skip_trip(&s)) r->trip = true;
        if (gs_stats(&s)->skip_window > r->max_window) r->max_window = gs_stats(&s)->skip_window;

        adv_to(fb_now() + decide + preempt);

        behind = 0;
        for (int j = k + 1; j < r->ncmd && r->t[j] <= fb_now(); j++) behind++;
        fb_set_rx_waiting(behind);

        gi_frame_t a;
        memset(&a, 0, sizeof(a));
        a.id = ID_INHIBIT;
        a.dlc = 6;
        a.kind = GI_TX_INHIBIT;
        a.data[0] = (uint8_t)(k & 0xFF);
        a.data[1] = (uint8_t)(k >> 8);
        a.data[2] = MARK;
        if (!gs_queue_frame(&s, GS_CLASS_INHIBIT, &a, fb_now())) refused++;
        gs_tick(&s, fb_now());
        note_free();
        if (gs_skip_trip(&s)) r->trip = true;
    }
    adv_to(fb_now() + 20000);       /* the last answer, which has no deadline */
    note_free();
    if (r->trip) snprintf(r->trip_reason, sizeof r->trip_reason, "trip 7 latched (gs_skip_trip)");

    for (int i = 0; i < g_nlog; i++)
    {
        if (g_log[i].id != ID_INHIBIT) continue;
        const int k = g_log[i].data[0] | (g_log[i].data[1] << 8);
        if (g_log[i].data[2] != MARK || k >= r->ncmd) { r->unplaced++; continue; }
        r->on_wire[k]++;
        r->done[k] = g_log[i].done;
    }
    const gs_stats_t *st = gs_stats(&s);
    r->skipped = st->skipped;
    r->skipped_withdrawn = st->skipped_withdrawn;
    r->skipped_late = st->skipped_late;
    r->late_on_wire = st->late_on_wire;

    /* The harness's own checks: this file's timing against fake_buf's wire log. */
    int mism = 0;
    const int nw = fb_wire_count();
    for (int i = 0; i < nw && i < g_nlog; i++)
    {
        if (fb_wire_id(i) != g_log[i].id || memcmp(fb_wire_data(i), g_log[i].data, 8)) mism++;
    }
    const bool ok = !mism && g_log_over == 0 && (g_nlog >= 64 ? nw >= 64 : nw == g_nlog)
                    && st->order_violations == 0 && refused == 0;
    snprintf(setup, (size_t)setup_len, "%d frames timed, fake_buf's log %d (holds 64), %d differ, "
             "%d past this log; order_violations %u, %d answers refused", g_nlog, nw, mism,
             g_log_over, st->order_violations, refused);
    return ok;
}

static void one(const tg_case_t *c, int64_t decide, int64_t preempt)
{
    char run_name[80], setup[200];
    snprintf(run_name, sizeof run_name, "s_%s_d%lld_p%lld", c->id, (long long)decide,
             (long long)preempt);
    gres_t r;
    if (!run(c, decide, preempt, &r, setup, sizeof setup))
    {
        printf("RESULT %s setup VOID %s\n", run_name, setup);
        count("VOID");
        return;
    }
    const unsigned f = gj_lines(run_name, &r, c->realistic);
    if (c->realistic)
    {
        for (int i = 0; i < CK_N; i++)
        {
            if (!gj_pass_condition(i, &r)) continue;
            count((f & (1u << i)) ? "NOT-AS-SPECIFIED" : "PASS");
        }
    }
}

/* A check that must fail on the scheduler: the run's can-fail line. */
static void live_can_fail(const char *run_name, const char *what, int which, int64_t decide,
                          int64_t preempt, int ck)
{
    tg_case_t c;
    gres_t r;
    char why[CK_N][240], setup[200];
    tg_build(which, &c);
    if (!run(&c, decide, preempt, &r, setup, sizeof setup))
    {
        printf("RESULT %s can_fail VOID %s\n", run_name, setup);
        count("VOID");
        return;
    }
    const unsigned f = gj_judge(&r, why);
    const bool failed = (f & (1u << ck)) != 0;
    printf("RESULT %s can_fail %s %s: %s %s (%s)\n", run_name,
           failed ? "PASS" : "NOT-AS-SPECIFIED", what, CK_NAME[ck],
           failed ? "fails" : "DID NOT FAIL", why[ck]);
    count(failed ? "PASS" : "NOT-AS-SPECIFIED");
}

int main(void)
{
    printf("gaps_sched_test: spec 12.4 \"The shortest truck gaps\", gi_sched.c on fake_buf, "
           "air time %d us\n", TG_AIR_US);
    tg_case_t c;
    for (int w = 0; w < TG_CASES; w++)
    {
        tg_build(w, &c);
        if (!tg_ok(&c))
        {
            printf("RESULT s_%s setup VOID the schedule has %d gaps, more than %d\n", c.id, c.n,
                   TG_MAX);
            return 1;
        }
    }

    const int bad_made_up = gj_made_up_can_fails();
    g_pass += GJ_MADE_UP - bad_made_up;
    g_bad += bad_made_up;

    /* A decision longer than the 3.97 ms gap: its answer misses. */
    live_can_fail("s_cf_noskip", "decide 4000 us, no preemption, 3.97 ms after 16.7 ms", 0,
                  4000, 0, CK_NOSKIP);
    /* Queued 3800 us after its command, the answer ends at 4077 us, after the next command
     * at 3970 us: on the wire after it, whatever the scheduler does. */
    live_can_fail("s_cf_wire", "decide 3800 us, no preemption, 3.97 ms after 16.7 ms", 0,
                  3800, 0, CK_WIRE);
    /* Three misses within 0.8 s. */
    live_can_fail("s_cf_notrip", "decide 4000 us, no preemption, three 3.97 ms gaps 0.4 s "
                  "apart", 4, 4000, 0, CK_NOTRIP);

    for (int w = 0; w < TG_CASES; w++)
    {
        tg_build(w, &c);
        for (int di = 0; di < 4; di++)
            for (int pi = 0; pi < 2; pi++) one(&c, TG_DECIDE_US[di], TG_PREEMPT_US[pi]);
    }
    printf("SUMMARY gaps_sched %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", g_pass, g_bad, g_void);
    return (g_bad || g_void) ? 1 : 0;
}
