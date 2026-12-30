/*
 * The engine monitor module's unit tests: main/gi_engmon.c's own parts, with
 * no engine behind them. "M<n>" is gen-inhibit/engine-monitor/SPEC.md. The
 * closed loop against the models is the tester's simulation (M9.1).
 *
 * The figures below are the spec's, written out again on purpose: a test that
 * used gi_engmon.h's names would agree with any value they were given.
 *
 * This file has the module's parts, one by one. engmon_module_test.c has the
 * module as a whole.
 */
#include <stdio.h>
#include <string.h>

#include "engmon_test.h"

static int g_fail;
static const char *g_case;

void ck(bool ok, const char *what)
{
    if (!ok)
    {
        printf("  FAIL %s: %s\n", g_case, what);
        g_fail++;
    }
}

void ck_eq(long got, long want, const char *what)
{
    if (got != want)
    {
        printf("  FAIL %s: %s: got %ld, want %ld\n", g_case, what, got, want);
        g_fail++;
    }
}

/* The VCM's frame as the truck sends it at idle: torque in counts, raw ref. */
static em_cmd_t cmd(uint8_t b0, int torque_counts, int raw_ref)
{
    const unsigned t = (unsigned)(torque_counts + 32768), r = (unsigned)raw_ref;
    const uint8_t d[6] = { b0, (uint8_t)(t & 0xFF), (uint8_t)(t >> 8),
                           (uint8_t)(r & 0xFF), (uint8_t)(r >> 8), 0x07 };
    em_cmd_t c;

    memset(&c, 0, sizeof c);
    ck(em_cmd_read(6, d, &c), "a frame of 6 bytes is read");
    return c;
}

#define RAW_1000    33767       /* 1000 rpm: the zero is 0x7FFF */

static void case_command(void)
{
    const uint8_t d[6] = { 0x0B, 0xE6, 0x7E, 0xE7, 0x83, 0x00 };
    em_cmd_t c = { 1, 2, 3 };

    ck(!em_cmd_read(5, d, &c), "5 bytes carry no counter");
    ck(c.b0 == 1 && c.torque_mnm == 2 && c.ref_rpm == 3, "a short frame changes nothing");
    ck(em_cmd_read(6, d, &c), "6 bytes do");
    ck_eq(c.b0, 0x0B, "B0");
    ck_eq(c.torque_mnm, -35250, "0x7EE6 is -282 counts, -35.25 Nm");
    ck_eq(c.ref_rpm, 1000, "0x83E7 is 1000 rpm");
}

/* M4's opening paragraph. */
static void case_idle(void)
{
    ck_eq(em_idle_line_mnm(1000), -35300, "the line at 1000 rpm");
    ck_eq(em_idle_line_mnm(2000), -40540, "5.24 Nm lower at 2000");
    ck_eq(em_idle_line_mnm(4942), -55956, "at the highest speed measured");
    ck_eq(em_idle_line_mnm(750), -33990, "the same line below 1000 rpm");

    /* 10 Nm to each side of it. */
    ck(em_vcm_idles(&(em_cmd_t){ 0x0B, -45300, 1000 }, 1000), "10 Nm under the line");
    ck(!em_vcm_idles(&(em_cmd_t){ 0x0B, -45301, 1000 }, 1000), "and more than 10");
    ck(em_vcm_idles(&(em_cmd_t){ 0x0B, -25300, 1000 }, 1000), "10 Nm over the line");
    ck(!em_vcm_idles(&(em_cmd_t){ 0x0B, -25299, 1000 }, 1000), "and more than 10");

    em_cmd_t c = cmd(0x0B, -282, RAW_1000);
    ck(em_vcm_idles(&c, 1000), "the truck's own idle command");
    c = cmd(0x0B, -282, RAW_1000 + 1);
    ck(!em_vcm_idles(&c, 1000), "a reference of 1001 rpm is not idle");
    c = cmd(0x0B, -282, RAW_1000 - 1);
    ck(!em_vcm_idles(&c, 1000), "nor is 999");
    c = cmd(0x08, -282, RAW_1000);
    ck(!em_vcm_idles(&c, 1000), "nor is B0 0x08");
    /* The line follows the engine: this torque is idle at 1000, not at 3200. */
    c = cmd(0x0B, -282, RAW_1000);
    ck(!em_vcm_idles(&c, 3200), "the line is the one at the engine's speed");
}

/* M6.1 */
static void case_cap(void)
{
    ck_eq(em_cap_mnm(0), 50000, "never over 50 Nm");
    ck_eq(em_cap_mnm(-5), 50000, "nor below 0 rpm");
    ck_eq(em_cap_mnm(1800), 50000, "50 Nm up to 1800");
    ck_eq(em_cap_mnm(1806), 49000, "then 1 Nm less for each 6 rpm");
    ck_eq(em_cap_mnm(2100), 0, "0 at 2100");
    ck_eq(em_cap_mnm(2220), -20000, "it must brake from 2220");
    ck_eq(em_cap_mnm(9000), -20000, "never under -20 Nm");
    ck_eq(em_cap_mnm(32768), -20000, "nor at the highest reading");
    ck_eq(em_cap_mnm(2101), -167, "1/6 Nm under 0 is rounded down");
    for (int n = -1000; n < 9000; n++)
    {
        const double cap = (2100.0 - n) * 1000.0 / 6.0;

        if (n > 1800 && n < 2220 && (double)em_cap_mnm(n) > cap)
        {
            ck_eq(em_cap_mnm(n), (long)cap, "never over the line");
            break;
        }
        if (em_cap_mnm(n + 1) > em_cap_mnm(n))
        {
            ck_eq(n, 0, "never rises with the speed");
            break;
        }
    }
}

/* M6.1, M6.2, on a torque that is asked for */
static void case_limit(void)
{
    ck_eq(em_limit_mnm(30000, 1700), 30000, "between the limits it stays");
    ck_eq(em_limit_mnm(200000, 1806), 49000, "the cap");
    ck_eq(em_limit_mnm(200000, 2220), -20000, "the cap, braking");
    ck_eq(em_limit_mnm(-30000, 2220), -30000, "braking more than the cap asks");
    ck_eq(em_limit_mnm(-200000, 1700), -40000, "the most braking");
    ck_eq(em_limit_mnm(-200000, 9000), -40000, "at any speed");
    ck_eq(em_limit_mnm(1124, 1700), 1000, "whole counts, down");
    ck_eq(em_limit_mnm(-1, 1700), -125, "down is towards braking under 0");
    for (int n = 1801; n < 2220; n++)
    {
        if (em_limit_mnm(200000, n) * 6 > (2100 - n) * 1000)
        {
            ck_eq(n, 0, "what is sent is never over the cap's line");
            break;
        }
    }
}

/* M5.3: the step, and where a run starts from. */
static void case_step(void)
{
    em_ctl_t c;

    em_ctl_start(&c, -34000);
    ck_eq(em_ctl_want(&c, 750), -29000, "5 Nm a frame towards driving, from the VCM's torque");
    ck_eq(em_ctl_want(&c, 750), -29000, "asking changes nothing");
    em_ctl_sent(&c, 750, -29000);
    ck_eq(em_ctl_want(&c, 750), -24000, "the next frame starts from what was sent");
    em_ctl_sent(&c, 750, 50000);
    ck_eq(em_ctl_want(&c, 2300), 40000, "10 Nm a frame towards braking");
    em_ctl_start(&c, -40000);
    ck_eq(em_ctl_want(&c, 1900), -35000, "a new run starts from the VCM's torque again");
}

/* Runs the controller at one speed until it stops moving; what it asks for. */
static int32_t settle(em_ctl_t *c, int32_t rpm, int frames, int32_t most)
{
    int32_t t = 0;

    while (frames-- > 0)
    {
        t = em_ctl_want(c, rpm);
        t = (t > most) ? most : t;
        em_ctl_sent(c, rpm, t);
    }
    return t;
}

/* M5.1, M5.2 */
static void case_controller(void)
{
    em_ctl_t c;

    em_ctl_start(&c, 0);
    ck_eq(settle(&c, 1800, 500, 50000), 0, "at 1800 rpm it has nothing to correct");
    ck(settle(&c, 1799, 1, 50000) > 0, "under 1800 it drives");
    em_ctl_start(&c, 0);
    ck(settle(&c, 1801, 1, 50000) < 0, "over 1800 it brakes");

    /* Whatever it has learned, it brakes before the top of the band. */
    em_ctl_start(&c, 0);
    settle(&c, 1700, 60000, 200000);
    ck(c.integ_mnm > 40000, "the integral grows until its limit");
    ck(settle(&c, 2095, 50, 50000) < 0, "it brakes at 2095 rpm, whatever it learned");

    /* It learns downward too, and can hold an engine that drives itself. */
    em_ctl_start(&c, 0);
    settle(&c, 1900, 60000, 50000);
    ck_eq(c.integ_mnm, -20000, "its lower limit");

    /* How fast it learns. */
    em_ctl_start(&c, 0);
    settle(&c, 1799, 1000, 50000);
    ck_eq(c.integ_mnm, 2000, "10 s at 1 rpm under is 2 Nm");

    /*
     * Rounding to the wire is not a limit: it must not stop the integral.
     * This was a defect: the speed settled 100 rpm low.
     */
    em_ctl_start(&c, 0);
    for (int i = 0; i < 300; i++)
    {
        const int32_t t = em_ctl_want(&c, 1750);

        em_ctl_sent(&c, 1750, (t >= 0 ? t / 125 : -((124 - t) / 125)) * 125);
    }
    ck(c.integ_mnm > 25000, "it learns with every torque rounded down");
}

/* The integral rests while a limit or the step holds the torque. */
static void case_windup(void)
{
    em_ctl_t c;

    em_ctl_start(&c, -34000);
    settle(&c, 750, 300, 50000);
    ck_eq(c.integ_mnm, 0, "3 s at the cap on the way up teach it nothing");

    em_ctl_start(&c, 0);
    for (int i = 0; i < 300; i++)
    {
        em_ctl_want(&c, 2300);
        em_ctl_sent(&c, 2300, -40000);
    }
    ck_eq(c.integ_mnm, 0, "nor at the most braking");

    /* Held, but the error pulls away from the limit: it learns. */
    em_ctl_start(&c, 0);
    settle(&c, 1700, 60000, 200000);
    const int32_t before = c.integ_mnm;
    settle(&c, 1810, 100, 10000);
    ck(c.integ_mnm < before, "an error away from the limit still counts");
}

/* ------------------------------------------------------- a run's start -- */

static em_view_t good(void)
{
    const em_view_t v = { { 0x0B, -34000, 1000 }, 750, 4500, false, true, false };
    return v;
}

/* A frame of the VCM's each 10 ms from t0, until a run starts: when, or -1. */
static int64_t first_start(em_run_t *r, const em_view_t *v, int64_t t0, int64_t for_us)
{
    for (int64_t t = t0; t <= t0 + for_us; t += 10 * MS)
    {
        if (em_run_update(r, v, true, t))
        {
            return t - t0;
        }
    }
    return -1;
}

static void starts(const em_view_t *v, bool want, em_wait_t wait, const char *what)
{
    em_run_t r;

    em_run_reset(&r);
    ck_eq(first_start(&r, v, 5000 * MS, 3000 * MS) >= 0, want, what);
    ck_eq(r.wait, wait, what);
}

/* M4.1 */
static void case_start(void)
{
    em_run_t r;
    em_view_t v = good();

    em_run_reset(&r);
    ck(!r.on, "no run after a reset");
    ck_eq(first_start(&r, &v, 7 * MS, 5000 * MS), 1000 * MS, "a run starts after 1 s");
    ck(r.on, "and is on");
    ck_eq(r.wait, EM_WAIT_NONE, "it waits for nothing then");
    ck(!em_run_update(&r, &v, true, 9000 * MS), "it starts once");

    /* Each limit, on it and past it. */
    v = good(); v.engine_rpm = 600;  starts(&v, true, EM_WAIT_NONE, "600 rpm");
    v = good(); v.engine_rpm = 599;  starts(&v, false, EM_WAIT_ENGINE_SPEED, "599 rpm");
    v = good(); v.engine_rpm = 2300; v.cmd.torque_mnm = -42100;
    starts(&v, true, EM_WAIT_NONE, "2300 rpm");
    v.engine_rpm = 2301;             starts(&v, false, EM_WAIT_ENGINE_SPEED, "2301 rpm");
    v = good(); v.road_rpm = 4140;   starts(&v, true, EM_WAIT_NONE, "40 mph");
    v = good(); v.road_rpm = 4139;   starts(&v, false, EM_WAIT_ROAD_SPEED, "under 40 mph");
    v = good(); v.road_rpm = -4500;  starts(&v, false, EM_WAIT_ROAD_SPEED, "backwards");
    v = good(); v.cmd.ref_rpm = 1100; starts(&v, false, EM_WAIT_VCM_IDLE, "the VCM asks for power");
    v = good(); v.signals_ok = false; starts(&v, false, EM_WAIT_SIGNALS, "a signal is not good");
    v = good(); v.speed_old = true;   starts(&v, false, EM_WAIT_SIGNALS, "the engine speed is old");

    /* The 1 s is of all of it at once, and starts again after any gap. */
    em_run_reset(&r);
    v = good();
    ck_eq(first_start(&r, &v, 0, 990 * MS), -1, "0.99 s is not enough");
    ck_eq(r.wait, EM_WAIT_HOLD, "and the page says so");
    v.road_rpm = 4000;
    em_run_update(&r, &v, false, 995 * MS);
    v = good();
    ck_eq(first_start(&r, &v, 1000 * MS, 3000 * MS), 1000 * MS, "one slow frame starts the 1 s again");

    /* Only a VCM frame starts a run, because only that can be answered. */
    em_run_reset(&r);
    em_run_update(&r, &v, true, 0);
    ck(!em_run_update(&r, &v, false, 1500 * MS), "another frame does not start one");
    ck(!r.on, "and it is not on");
    ck(em_run_update(&r, &v, true, 1501 * MS), "the next VCM frame does");
}

static void begun(em_run_t *r)
{
    const em_view_t v = good();

    em_run_reset(r);
    first_start(r, &v, 0, 2000 * MS);
    ck(r->on, "a run is on");
}

/* M4.2 */
static void case_end(void)
{
    em_run_t r;
    em_view_t v = good();

    begun(&r);
    v.road_rpm = 3830;
    em_run_update(&r, &v, false, 3000 * MS);
    ck(r.on, "37 mph is not under 37 mph");
    v.engine_rpm = 2600; v.cmd.torque_mnm = -43700;
    em_run_update(&r, &v, true, 3010 * MS);
    ck(r.on, "the engine's speed ends no run by itself");
    v.signals_ok = false;
    em_run_update(&r, &v, true, 3015 * MS);
    ck(r.on, "a lost signal is a trip, not a normal end");
    v = good(); v.road_rpm = 3829;
    em_run_update(&r, &v, false, 3020 * MS);
    ck(!r.on, "under 37 mph ends it at once, on any frame");
    ck_eq(r.last_end, EM_END_ROAD_SPEED, "with its reason");
    ck_eq(r.wait, EM_WAIT_ROAD_SPEED, "and the next start waits for 40 mph");
    v.road_rpm = 4000;
    ck_eq(first_start(&r, &v, 3030 * MS, 3000 * MS), -1, "38 mph starts none");
    v = good();
    ck_eq(first_start(&r, &v, 7000 * MS, 3000 * MS), 1000 * MS, "40 mph for 1 s starts the next by itself");

    begun(&r);
    v = good(); v.cmd.ref_rpm = 1010;
    ck(!em_run_update(&r, &v, true, 3000 * MS), "the frame that ends a run starts none");
    ck(!r.on, "the VCM leaving idle ends it at that frame");
    ck_eq(r.last_end, EM_END_VCM, "with its reason");
    v = good();
    ck_eq(first_start(&r, &v, 3010 * MS, 3000 * MS), 1000 * MS, "the next start needs a new 1 s");

    em_run_reset(&r);
    ck_eq(r.last_end, EM_END_NONE, "a new arm forgets the last end");
}

int main(void)
{
    static const struct { const char *name; void (*run)(void); } cases[] = {
        { "command", case_command },       { "idle", case_idle },
        { "cap", case_cap },               { "step", case_step },
        { "controller", case_controller }, { "windup", case_windup },
        { "start", case_start },           { "end", case_end },
        { "limit", case_limit },           { "answer", case_answer },
        { "modes", case_modes },           { "key", case_key },
        { "two_hours", case_two_hours },   { "overspeed", case_overspeed },
        { "band", case_band },             { "follow", case_follow },
        { "lost", case_lost },             { "intercept", case_intercept },
        { "road", case_road },             { "busy", case_busy },
        { "bus", case_bus },               { "page", case_page },
        { "names", case_names },
    };

    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++)
    {
        const int before = g_fail;

        g_case = cases[i].name;
        cases[i].run();
        printf("%s %s\n", g_fail == before ? "ok  " : "FAIL", g_case);
    }
    printf("%s\n", g_fail ? "SOME CASES FAIL" : "all engine monitor cases pass");
    return g_fail != 0;
}
