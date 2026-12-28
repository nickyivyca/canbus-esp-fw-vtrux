/*
 * truck_gaps.h -- the VCM 0x051 gap schedules of spec 12.4's row "The
 * shortest truck gaps" (added 2026-12-28, user, Q111d and Q114). One table for
 * both halves of the row's host test: gaps_sched_test.c (gi_sched.c on the
 * implementor's ../gen_inhibit_sched/fake_buf.c) and gaps_test.c (the whole
 * worker on the mock-HAL shim). Gen-inhibit tester, 2026-12-28.
 *
 * WHERE THE NUMBERS COME FROM. Spec 5 (corrected 2026-12-27, user, Q111a):
 * the shortest truck gap is 3.97 ms. The record is
 * $REVERSE_IT_DIR/projects/vtrux/notes/artifacts/vcm_0x051_gaps/
 * phase4_report.txt, and the gaps before and after each short gap are from
 * phase3_short_gaps.csv beside it (variant c rows; a row's time is the frame
 * that ends the short gap):
 *
 *   witness_20261210T213651.asc  +360.409262 s  3.972 ms  before 17.594  after 11.279
 *   witness_20261213T202219.asc  +969.842572 s  4.006 ms  before 17.532  after  9.998
 *   witness_20261213T202219.asc  +970.842844 s  4.033 ms  before 17.755  after 10.064
 *   witness_20261213T202219.asc  +970.943189 s  4.100 ms  before 17.926  after 10.205
 *
 * The row's first realistic case is "a 3.97 ms gap after a 16.7 ms gap": the
 * 3.97 and 16.7 ms are the row's (16.699 ms is the report's median gap before
 * a short one); the gap after is the 3.972 ms gap's measured 11.279 ms.
 *
 * FILLER. Before, between and after the measured gaps, the schedule uses gaps
 * of about 10 ms (spec 12.2: a median near 10 ms), spread so the times of the
 * short gaps are exact: the first two 2026-12-13 gaps end 1.000272 s apart and
 * the last two 0.100345 s apart, as in the capture.
 *
 * Every gap is in us. A schedule of n gaps is n + 1 commands.
 */
#ifndef TRUCK_GAPS_H
#define TRUCK_GAPS_H

#include <stdbool.h>
#include <stdint.h>

#define TG_MAX      256     /* gaps in one schedule */
#define TG_LEAD     20      /* 10 ms gaps before the measured ones */
#define TG_TAIL     5       /* 10 ms gaps after them */
#define TG_NOMINAL  10000

typedef struct
{
    const char *id;         /* a short name, for RESULT lines */
    const char *name;
    bool        realistic;  /* the row's pass conditions apply */
    int         n;          /* gaps */
    int32_t     gap[TG_MAX];
} tg_case_t;

static inline void tg_add(tg_case_t *c, int32_t gap)
{
    if (c->n < TG_MAX) { c->gap[c->n] = gap; }
    c->n++;                 /* past TG_MAX: tg_ok() says so */
}

static inline void tg_nominal(tg_case_t *c, int count)
{
    for (int i = 0; i < count; i++) { tg_add(c, TG_NOMINAL); }
}

/* Fill exactly `span` us with gaps of about 10 ms. */
static inline void tg_fill(tg_case_t *c, int32_t span)
{
    int k = (span + TG_NOMINAL / 2) / TG_NOMINAL;
    if (k < 1) { k = 1; }
    const int32_t each = span / k;
    const int32_t rem = span - each * k;
    for (int i = 0; i < k; i++) { tg_add(c, each + (i < rem ? 1 : 0)); }
}

static inline bool tg_ok(const tg_case_t *c) { return c->n <= TG_MAX; }

/*
 * The cases. Realistic (the row's pass conditions):
 *   0  short397  3.97 ms after 16.7 ms
 *   1  dec13     the three short gaps of 2026-12-13, at their measured spacing
 * Unrealistic (run and reported, no pass condition):
 *   2  u_pair    two 3.97 ms gaps back to back
 *   3  u_triple  three 3.97 ms gaps back to back
 *   4  u_1s      three 3.97 ms gaps within 1 s, each after 16.7 ms, 0.4 s apart
 *   5  u_dec13   the 2026-12-13 gaps with the first two 0.85 s apart, so all
 *                three fall within 0.95 s
 */
#define TG_CASES 6

static inline void tg_build(int which, tg_case_t *c)
{
    c->n = 0;
    c->realistic = (which <= 1);
    tg_nominal(c, TG_LEAD);
    switch (which)
    {
    case 0:
        c->id = "short397";
        c->name = "3.97 ms after 16.7 ms";
        tg_add(c, 16700); tg_add(c, 3970); tg_add(c, 11279);
        break;
    case 1:
    case 5:
        c->id = (which == 1) ? "dec13" : "u_dec13";
        c->name = (which == 1)
            ? "2026-12-13: 4.006, 4.033, 4.100 ms, 1.000272 s and 0.100345 s apart"
            : "2026-12-13's gaps, the first two 0.85 s apart";
        tg_add(c, 17532); tg_add(c, 4006); tg_add(c, 9998);
        /* The end of the first short gap to the end of the second:
         * 9998 + fill + 17755 + 4033 = 1.000272 s (0.85 s for u_dec13). */
        tg_fill(c, (which == 1) ? 968486 : 968486 - 150272);
        tg_add(c, 17755); tg_add(c, 4033); tg_add(c, 10064);
        /* 10064 + fill + 17926 + 4100 = 0.100345 s. */
        tg_fill(c, 68255);
        tg_add(c, 17926); tg_add(c, 4100); tg_add(c, 10205);
        break;
    case 2:
        c->id = "u_pair";
        c->name = "two 3.97 ms gaps back to back";
        tg_add(c, 16700); tg_add(c, 3970); tg_add(c, 3970); tg_add(c, 11279);
        break;
    case 3:
        c->id = "u_triple";
        c->name = "three 3.97 ms gaps back to back";
        tg_add(c, 16700); tg_add(c, 3970); tg_add(c, 3970); tg_add(c, 3970);
        tg_add(c, 11279);
        break;
    case 4:
        c->id = "u_1s";
        c->name = "three 3.97 ms gaps within 1 s, 0.4 s apart";
        for (int i = 0; i < 3; i++)
        {
            /* 11279 + fill + 16700 + 3970 = 0.4 s between the short gaps' ends. */
            if (i > 0) { tg_fill(c, 400000 - 11279 - 16700 - 3970); }
            tg_add(c, 16700); tg_add(c, 3970); tg_add(c, 11279);
        }
        break;
    default:
        c->id = "?";
        c->name = "?";
        break;
    }
    tg_nominal(c, TG_TAIL);
}

/* The decide times and preemptions the row runs each case at (spec 12.4;
 * 2.39 ms is spec 5's design-case preemption). */
static const int32_t TG_DECIDE_US[4] = { 1001, 1315, 1373, 1600 };
static const int32_t TG_PREEMPT_US[2] = { 0, 2390 };

/* The air time of every frame: spec 12.3's 276 us for the answer's own frame,
 * also used for the VCM's command (gaps_judge.h, "on time"). */
#define TG_AIR_US 276

#endif /* TRUCK_GAPS_H */
