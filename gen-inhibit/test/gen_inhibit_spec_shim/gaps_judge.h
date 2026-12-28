/*
 * gaps_judge.h -- the checks of spec 12.4's row "The shortest truck gaps"
 * (added 2026-12-28, user, Q111d and Q114), as pure functions of what a run
 * observed, and their can-fails on made-up results. One copy for both halves:
 * gaps_sched_test.c and gaps_test.c. Gen-inhibit tester, 2026-12-28.
 *
 * THE ROW: "In INHIBIT, the VCM's 0x051 arrives at the shortest gaps measured
 * on the truck (5), with the decide time held at 1001, 1315, 1373 and
 * 1600 us, each with no added preemption and with the design-case preemption
 * of 2.39 ms (5). ... Required in each realistic case: every answer that
 * misses its deadline is counted as a skip, whether it was withdrawn or
 * reached the wire late (5.2); trip 7 does not latch; and with no added
 * preemption, no skip and no inhibit frame on the wire after the VCM's next
 * 0x051 ... Unrealistic cases ... are run and their results reported, with no
 * pass condition." (Corrected 2026-12-28, user, Q123, at gen-inhibit/main
 * 2a893409. Until then every missed answer had to be withdrawn, and no answer
 * could reach the wire late in any case; the runs on a2f31980 were judged so.)
 *
 * A RUN'S RESULT (gres_t): when each command arrived, when each of the run's
 * answers completed on the wire, and the device's skip counters and trip.
 * Answer k answers command k; its deadline is command k + 1. The answers
 * judged are 0 .. judged_to - 1: every one but the last, whose deadline is not
 * in the schedule; in the shim, only those whose deadline came before a latch
 * was seen, since nothing answers after it.
 *
 * ON TIME. An answer is on time if it is on the wire exactly once and
 * completes before its deadline. Neither harness puts the VCM's own frame on
 * its wire: the fakes have no other node. Both give every frame the same air
 * time (truck_gaps.h, TG_AIR_US, 276 us), and the command "arrives" when its
 * frame ends, at T. On a bus, an answer that starts before the VCM's frame
 * starts (T - 276 us) is on the wire first and holds the VCM's frame back. One
 * handed to the controller at or after that waits for the VCM's frame, and
 * starts about 6 us after it ends (the intermission), before the device can
 * have received the command and withdrawn it: it goes on the wire after the
 * VCM's next 0x051. With equal air times, "starts before T - 276 us" is "ends
 * before T". So an answer that completes at or after T, in these fakes,
 * reached the wire after the VCM's next 0x051.
 *
 * THE CHECKS:
 *   WIRE       no answer completes at or after its deadline, none is on the
 *              wire twice, and every inhibit frame on the wire is placed;
 *   COUNTED    the skips the device counted equal the answers that missed, and
 *              every inhibit frame on the wire is placed (one the harness
 *              cannot place could be a miss nobody counted);
 *   WITHDRAWN  no answer that missed reached the wire, and the device booked
 *              no skip as late (skipped_late 0, late_on_wire 0);
 *   NOTRIP     no trip latched (trip 7, or any other);
 *   NOSKIP     with no added preemption: no skip and no miss.
 *
 * WHICH ARE PASS CONDITIONS of a realistic run (gj_pass_condition(); Q123):
 * COUNTED and NOTRIP in every run; WIRE, WITHDRAWN and NOSKIP only with no
 * added preemption. With it, WIRE and WITHDRAWN are information (REPORT lines).
 */
#ifndef GAPS_JUDGE_H
#define GAPS_JUDGE_H

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "truck_gaps.h"

typedef struct
{
    const char *name;
    int64_t  decide, preempt;
    int      ncmd;
    int      judged_to;             /* answers 0 .. judged_to - 1 are judged */
    int64_t  t[TG_MAX + 1];         /* when command k arrived (its frame ended) */
    int      on_wire[TG_MAX + 1];   /* answer k's frames on the wire */
    int64_t  done[TG_MAX + 1];      /* when answer k completed; -1: never */
    int      unplaced;              /* inhibit frames the harness cannot place */
    uint32_t skipped, skipped_withdrawn, skipped_late, late_on_wire;
    uint32_t max_window;
    bool     trip;
    char     trip_reason[96];
} gres_t;

enum { CK_WIRE, CK_COUNTED, CK_WITHDRAWN, CK_NOTRIP, CK_NOSKIP, CK_N };
static const char *const CK_NAME[CK_N] = {
    "WIRE", "COUNTED", "WITHDRAWN", "NOTRIP", "NOSKIP"
};

/* Is check ck a pass condition of a realistic run r? (THE CHECKS above.) */
static inline bool gj_pass_condition(int ck, const gres_t *r)
{
    return ck == CK_COUNTED || ck == CK_NOTRIP || r->preempt == 0;
}

static inline bool gj_on_time(const gres_t *r, int k)
{
    return r->on_wire[k] == 1 && r->done[k] < r->t[k + 1];
}

static inline int gj_misses(const gres_t *r)
{
    int m = 0;
    for (int k = 0; k < r->judged_to; k++) { m += !gj_on_time(r, k); }
    return m;
}

/* Which checks fail, one bit each; `why` gets the detail of every check. */
static inline unsigned gj_judge(const gres_t *r, char why[CK_N][240])
{
    unsigned f = 0;
    const int m = gj_misses(r);
    int late = 0, twice = 0, first_late = -1, missed_on_wire = 0;
    for (int k = 0; k < r->judged_to; k++)
    {
        if (r->on_wire[k] > 1) { twice++; }
        if (r->on_wire[k] >= 1 && r->done[k] >= r->t[k + 1])
        {
            late++;
            if (first_late < 0) { first_late = k; }
        }
        if (!gj_on_time(r, k) && r->on_wire[k] > 0) { missed_on_wire++; }
    }
    if (late || twice || r->unplaced) { f |= 1u << CK_WIRE; }
    if (first_late >= 0)
    {
        snprintf(why[CK_WIRE], 240,
                 "%d of %d answers completed at or after the VCM's next 0x051 (the first: "
                 "answer %d, done +%lld us after its command, the next command at +%lld us); "
                 "%d on the wire twice; %d not placed", late, r->judged_to, first_late,
                 (long long)(r->done[first_late] - r->t[first_late]),
                 (long long)(r->t[first_late + 1] - r->t[first_late]), twice, r->unplaced);
    }
    else
    {
        snprintf(why[CK_WIRE], 240, "%d of %d answers completed after the VCM's next 0x051; "
                 "%d on the wire twice; %d not placed", late, r->judged_to, twice, r->unplaced);
    }

    if (r->skipped != (uint32_t)m || r->unplaced) { f |= 1u << CK_COUNTED; }
    snprintf(why[CK_COUNTED], 240, "%d answers missed their deadline; the device counted %u "
             "skips; %d inhibit frames not placed", m, r->skipped, r->unplaced);

    if (missed_on_wire || r->skipped_late || r->late_on_wire) { f |= 1u << CK_WITHDRAWN; }
    snprintf(why[CK_WITHDRAWN], 240, "%d missed answers reached the wire; skipped_withdrawn "
             "%u, skipped_late %u, late_on_wire %u", missed_on_wire, r->skipped_withdrawn,
             r->skipped_late, r->late_on_wire);

    if (r->trip) { f |= 1u << CK_NOTRIP; }
    snprintf(why[CK_NOTRIP], 240, "%s; skip_window reached %u",
             r->trip ? (r->trip_reason[0] ? r->trip_reason : "a trip latched")
                     : "no trip latched", r->max_window);

    if (r->preempt == 0 && (r->skipped || m)) { f |= 1u << CK_NOSKIP; }
    snprintf(why[CK_NOSKIP], 240, "no added preemption: %u skips, %d misses", r->skipped, m);
    return f;
}

/*
 * The lines of one run. A realistic run: one RESULT line per pass condition,
 * and a REPORT line for a check that is only information there (WIRE and
 * WITHDRAWN with the added preemption). An unrealistic run: REPORT lines only.
 * A REPORT line says "holds" or "fails"; run_spec_shim.py records it and does
 * not judge it. NOSKIP has a line only with no added preemption.
 */
static inline unsigned gj_lines(const char *run, const gres_t *r, bool realistic)
{
    char why[CK_N][240];
    const unsigned f = gj_judge(r, why);
    printf("NOTE %s decide %lld us, preemption %lld us: %d commands, %d answers judged, %d "
           "missed; skipped %u (withdrawn %u, late %u), late_on_wire %u, skip_window max %u, "
           "trip %s\n", run, (long long)r->decide, (long long)r->preempt, r->ncmd,
           r->judged_to, gj_misses(r), r->skipped, r->skipped_withdrawn, r->skipped_late,
           r->late_on_wire, r->max_window, r->trip ? "yes" : "no");
    for (int i = 0; i < CK_N; i++)
    {
        if (i == CK_NOSKIP && r->preempt != 0) { continue; }
        const bool bad = (f & (1u << i)) != 0;
        if (realistic && gj_pass_condition(i, r))
        {
            printf("RESULT %s %s %s %s\n", run, CK_NAME[i], bad ? "NOT-AS-SPECIFIED" : "PASS",
                   why[i]);
        }
        else
        {
            printf("REPORT %s %s %s %s\n", run, CK_NAME[i], bad ? "fails" : "holds", why[i]);
        }
    }
    fflush(stdout);
    return f;
}

/* ------------------------------------------- can-fails on made-up results -- */

/* One made-up result: the checks that fail must be exactly `want`, and those of
 * them that are pass conditions of a realistic run exactly `want_judged`. */
static inline bool gj_expect(const char *run, const char *what, const gres_t *r,
                             unsigned want, unsigned want_judged)
{
    char why[CK_N][240];
    const unsigned got = gj_judge(r, why);
    unsigned judged = 0;
    char names[80] = "";
    for (int i = 0; i < CK_N; i++)
    {
        if ((got & (1u << i)) && gj_pass_condition(i, r)) { judged |= 1u << i; }
        if (want & (1u << i))
        {
            strncat(names, " ", sizeof names - strlen(names) - 1);
            strncat(names, CK_NAME[i], sizeof names - strlen(names) - 1);
        }
    }
    const bool ok = got == want && judged == want_judged;
    printf("RESULT %s can_fail %s %s: checks failing 0x%02x, want 0x%02x (%s); pass "
           "conditions among them 0x%02x, want 0x%02x\n", run,
           ok ? "PASS" : "NOT-AS-SPECIFIED", what, got, want, want ? names + 1 : "none",
           judged, want_judged);
    fflush(stdout);
    return ok;
}

/* Six commands 10 ms apart, every answer on time, with the preemption. */
static inline void gj_good_result(gres_t *r)
{
    memset(r, 0, sizeof(*r));
    r->name = "made up";
    r->ncmd = 6;
    r->judged_to = 5;
    r->preempt = 2390;
    for (int k = 0; k < r->ncmd; k++)
    {
        r->t[k] = 1000 + 10000LL * k;
        r->on_wire[k] = 1;
        r->done[k] = r->t[k] + 3000;
    }
}

#define GJ_MADE_UP 10               /* gj_made_up_can_fails()'s RESULT lines */

/* Each check fails on a made-up result that breaks it, and only the checks
 * that result breaks fail. Returns how many did not. */
static inline int gj_made_up_can_fails(void)
{
    gres_t r;
    int bad = 0;

    gj_good_result(&r);
    bad += !gj_expect("madeup_control", "every answer on time", &r, 0, 0);

    /* Answer 2 completes exactly as the next command arrives, counted, booked
     * late: allowed with the added preemption (Q123), not without it. */
    gj_good_result(&r);
    r.done[2] = r.t[3];
    r.skipped = 1;
    r.skipped_late = 1;
    r.late_on_wire = 1;
    bad += !gj_expect("madeup_late", "an answer completing at the next command, counted, "
                      "booked late, with the added preemption",
                      &r, (1u << CK_WIRE) | (1u << CK_WITHDRAWN), 0);
    r.preempt = 0;
    bad += !gj_expect("madeup_late_p0", "the same with no added preemption", &r,
                      (1u << CK_WIRE) | (1u << CK_WITHDRAWN) | (1u << CK_NOSKIP),
                      (1u << CK_WIRE) | (1u << CK_WITHDRAWN) | (1u << CK_NOSKIP));

    /* The same late answer, and the device counted no skip. */
    gj_good_result(&r);
    r.done[2] = r.t[3];
    bad += !gj_expect("madeup_late_uncounted", "a late answer nothing counted, with the added "
                      "preemption", &r,
                      (1u << CK_WIRE) | (1u << CK_COUNTED) | (1u << CK_WITHDRAWN),
                      1u << CK_COUNTED);

    gj_good_result(&r);
    r.on_wire[1] = 2;
    bad += !gj_expect("madeup_twice", "an answer on the wire twice", &r,
                      (1u << CK_WIRE) | (1u << CK_COUNTED) | (1u << CK_WITHDRAWN),
                      1u << CK_COUNTED);

    gj_good_result(&r);
    r.unplaced = 1;
    bad += !gj_expect("madeup_unplaced", "an inhibit frame the harness cannot place", &r,
                      (1u << CK_WIRE) | (1u << CK_COUNTED), 1u << CK_COUNTED);

    /* Answer 3 never reached the wire and nothing counted it. */
    gj_good_result(&r);
    r.on_wire[3] = 0;
    r.done[3] = -1;
    bad += !gj_expect("madeup_uncounted", "a miss withdrawn but not counted", &r,
                      1u << CK_COUNTED, 1u << CK_COUNTED);

    /* Never on the wire and counted, but booked as sent late. */
    gj_good_result(&r);
    r.on_wire[3] = 0;
    r.done[3] = -1;
    r.skipped = 1;
    r.skipped_late = 1;
    bad += !gj_expect("madeup_booked_late", "a withdrawn miss booked as late", &r,
                      1u << CK_WITHDRAWN, 0);

    gj_good_result(&r);
    r.trip = true;
    bad += !gj_expect("madeup_trip", "a trip latched", &r, 1u << CK_NOTRIP, 1u << CK_NOTRIP);

    /* No added preemption, one miss, withdrawn and counted. */
    gj_good_result(&r);
    r.preempt = 0;
    r.on_wire[3] = 0;
    r.done[3] = -1;
    r.skipped = 1;
    r.skipped_withdrawn = 1;
    bad += !gj_expect("madeup_skip", "a skip with no added preemption", &r, 1u << CK_NOSKIP,
                      1u << CK_NOSKIP);
    return bad;
}

#endif /* GAPS_JUDGE_H */
