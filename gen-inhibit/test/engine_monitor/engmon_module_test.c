/*
 * The module as a whole: em_arm(), em_frame() and em_tick(), with the truck's
 * frames made here. The modes (M2), the answer (M3) and the trips (M7). See
 * engmon_test.c.
 */
#include <string.h>

#include "engmon_test.h"

/* The truck as the module hears it, one frame of each ID every 10 ms. */
typedef struct
{
    em_t     m;
    int64_t  t;
    int      rpm, road, gen_nm;     /* gen_nm INT_FOLLOWS: as commanded */
    int      ref, cmd_counts;       /* cmd_counts INT_FOLLOWS: the idle line */
    uint8_t  b0, fault, key, ctr;
    uint8_t  b5, b7, b6_63a;
    unsigned mute;                  /* the IDs that do not come: MUTE_... */
    int      sent;                  /* answers */
    uint8_t  answer[6];
} truck_t;

#define INT_FOLLOWS 99999
enum { MUTE_CMD = 1, MUTE_RPM = 2, MUTE_GEN = 4, MUTE_ROAD = 8, MUTE_FAULT = 16,
       MUTE_KEY = 32, MUTE_MON = 64 };

static void truck(truck_t *k)
{
    memset(k, 0, sizeof *k);
    em_init(&k->m);
    k->t = 3000 * MS; k->rpm = 750; k->road = 4500; k->gen_nm = INT_FOLLOWS;
    k->ref = 1000; k->cmd_counts = INT_FOLLOWS; k->b0 = 0x0B; k->fault = 0xC8;
    k->key = 0x10;
}

static bool feed(truck_t *k, uint32_t id, uint8_t dlc, uint8_t a, uint8_t b,
                 uint8_t c, uint8_t d, uint8_t e, uint8_t f, uint8_t g, uint8_t h)
{
    const uint8_t x[8] = { a, b, c, d, e, f, g, h };
    return em_frame(&k->m, id, dlc, x, k->t, k->answer);
}

#define LO(v) (uint8_t)((unsigned)(v) & 0xFF)
#define HI(v) (uint8_t)(((unsigned)(v) >> 8) & 0xFF)

/* One 10 ms round. True if the VCM's frame was answered. */
static bool round10(truck_t *k)
{
    bool sent = false;

    k->t += 10 * MS;
    em_tick(&k->m, k->t);
    if (!(k->mute & MUTE_KEY))  { feed(k, 0x592, 8, k->key, 0, 0, 0, 0, 0, 0, 0); }
    if (!(k->mute & MUTE_FAULT)) { feed(k, 0x617, 8, 0, 0, 0, 0, 0, 0, 0, k->fault); }
    if (!(k->mute & MUTE_ROAD)) { feed(k, 0x5A2, 8, 0, 0, LO(k->road + 32767), HI(k->road + 32767), 0, 0, 0, 0); }
    if (!(k->mute & MUTE_MON))
    {
        feed(k, 0x63A, 8, 0, 0, 0, 0, 0, 0, k->b6_63a, 0);
        feed(k, 0x63C, 8, 0, 0, 0, 0, 0, k->b5, 0, k->b7);
    }
    if (!(k->mute & MUTE_RPM))  { feed(k, 0x054, 5, LO(k->rpm + 32767), HI(k->rpm + 32767), 0, 0, 0, 0, 0, 0); }
    if (!(k->mute & MUTE_GEN))
    {
        const int g = (k->gen_nm == INT_FOLLOWS ? k->m.torque_mnm / 125 : k->gen_nm * 8) + 32768;
        feed(k, 0x471, 7, LO(g), HI(g), 0, 0, 0, 0, 0, 0);
    }
    if (!(k->mute & MUTE_CMD))
    {
        const int c = (k->cmd_counts == INT_FOLLOWS ? em_idle_line_mnm(k->rpm) / 125 : k->cmd_counts) + 32768;
        const int r = k->ref + 32767;

        k->ctr = (uint8_t)((k->ctr + 1) & 0x0F);
        sent = feed(k, 0x051, 6, k->b0, LO(c), HI(c), LO(r), HI(r), k->ctr, 0, 0);
        k->sent += sent;
    }
    return sent;
}

static void rounds(truck_t *k, int n)
{
    while (n-- > 0)
    {
        round10(k);
    }
}

/* Armed, and a run on at 1800 rpm. */
static void running(truck_t *k, em_mode_t mode)
{
    truck(k);
    rounds(k, 5);
    ck_eq(em_arm(&k->m, mode, k->t), EM_ARMED, "armed");
    rounds(k, 105);
    ck(k->m.run.on, "a run is on");
    k->rpm = 1800;
    rounds(k, 10);
    ck(k->m.run.on, "and stays on at 1800 rpm");
}

static void tripped(const truck_t *k, em_trip_t why, const char *what)
{
    ck_eq(k->m.trip, why, what);
    ck_eq(k->m.run.on, why == EM_TRIP_NONE, what);
}

/* M3.2, M3.3, M5.3, M5.6 */
void case_answer(void)
{
    truck_t k;

    truck(&k);
    rounds(&k, 200);
    ck_eq(k.sent, 0, "Off answers nothing");
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    while (k.sent == 0 && k.t < 9000 * MS)
    {
        round10(&k);
    }
    ck(k.sent == 1, "armed, it answers");
    ck_eq(k.answer[0], 0x0B, "the VCM's B0");
    /* -34.0 Nm at 750 rpm is -271 counts; 40 counts towards driving */
    ck_eq(k.answer[1] | k.answer[2] << 8, 32768 - 271 + 40, "from the VCM's torque, by one step");
    ck_eq(k.answer[3] | k.answer[4] << 8, 33767, "the VCM's reference");
    ck_eq(k.answer[5], (k.ctr + 1) & 0x0F, "the VCM's next counter");
    for (int i = 0; i < 16; i++)
    {
        ck(round10(&k), "each VCM frame has one answer");
        ck_eq(k.answer[5], (k.ctr + 1) & 0x0F, "the counter, also over 15");
    }
    ck_eq(k.m.torque_mnm, 50000, "the cap");

    /* The limits win over the steps, in one frame. */
    k.rpm = 2205;
    round10(&k);
    ck_eq(k.m.torque_mnm, -17500, "the cap falls by more than a step");

    /* At a start too: the VCM's own torque is under the most braking. */
    truck(&k);
    k.rpm = 2300;
    k.cmd_counts = -400;                    /* -50 Nm, within 10 of the line */
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    while (k.sent == 0 && k.t < 9000 * MS)
    {
        round10(&k);
    }
    ck_eq(k.m.torque_mnm, -40000, "the most braking wins at a start");

    /* A frame with no counter is not answered. */
    running(&k, EM_UNTIL_PASSED);
    ck(!feed(&k, 0x051, 5, 0x0B, 0, 0x7F, 0xE7, 0x83, 0, 0, 0), "5 bytes cannot be answered");
}

/* M3.4, M4.1: the road speed's zero is 0x7FFF, as the other speeds' */
void case_road(void)
{
    truck_t k;

    truck(&k);
    feed(&k, 0x5A2, 8, 0, 0, 0xFF, 0x7F, 0, 0, 0, 0);
    ck_eq(k.m.sig.road_rpm, 0, "0x7FFF is standstill");
    feed(&k, 0x5A2, 8, 0, 0, 0x2B, 0x90, 0, 0, 0, 0);
    ck_eq(k.m.sig.road_rpm, 4140, "0x902B is 40 mph");
    feed(&k, 0x5A2, 8, 0, 0, 0xD3, 0x6F, 0, 0, 0, 0);
    ck_eq(k.m.sig.road_rpm, -4140, "0x6FD3 is as fast backwards");

    truck(&k);
    k.road = 4139;
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    rounds(&k, 200);
    ck(!k.m.run.on, "one count under 40 mph starts nothing");
    k.road = 4140;
    rounds(&k, 110);
    ck(k.m.run.on, "40 mph itself does");
}

/* M2 */
void case_modes(void)
{
    truck_t k;

    running(&k, EM_DRY_RUN);
    ck_eq(k.m.off_why, EM_OFF_BOOT, "it has not gone to Off since the start");
    ck_eq(k.sent, 0, "a dry run sends nothing");
    k.rpm = 1700;
    rounds(&k, 10);
    ck(k.m.torque_mnm > 15000, "and shows the torque that it would send");
    ck_eq(k.sent, 0, "still with nothing sent");
    ck_eq(k.m.running_us, 0, "its time does not count");
    k.b5 = 0x40; k.b7 = 0x08;
    round10(&k);
    ck_eq(k.m.mode, EM_DRY_RUN, "the monitors do not end it");
    em_disarm(&k.m);
    ck_eq(k.m.mode, EM_OFF, "disarmed");
    ck_eq(k.m.off_why, EM_OFF_REQUEST, "by hand");
    ck_eq(k.m.torque_mnm, 0, "no torque in Off");
    ck_eq(em_arm(&k.m, EM_UNTIL_PASSED, k.t), EM_REFUSED_PASSED, "refused: complete already");
    ck_eq(k.m.mode, EM_OFF, "a refusal arms nothing");
    ck_eq(em_arm(&k.m, EM_DRY_RUN, k.t), EM_ARMED, "a dry run is not refused");
    ck_eq(k.m.off_why, EM_OFF_REQUEST, "an arm keeps the last Off's reason (M8.3)");
    ck_eq(em_arm(&k.m, EM_OFF, k.t), EM_REFUSED_MODE, "Off is not armed");
    ck_eq(k.m.mode, EM_DRY_RUN, "and that changes nothing");
    em_disarm(&k.m);
    ck_eq(em_arm(&k.m, EM_UNTIL_PASSED, k.t + 500 * MS), EM_REFUSED_PASSED, "0.5 s old counts");
    ck_eq(em_arm(&k.m, EM_UNTIL_PASSED, k.t + 501 * MS), EM_ARMED, "older bits say nothing");

    static const struct { uint8_t b5, b7; bool ends; } bits[] = {
        { 0x40, 0x00, false }, { 0x00, 0x08, false }, { 0xBF, 0xF7, false },
        { 0x40, 0x08, true } };
    for (int i = 0; i < 4; i++)
    {
        running(&k, EM_UNTIL_PASSED);
        k.b5 = bits[i].b5; k.b7 = bits[i].b7;
        rounds(&k, 2);
        ck_eq(k.m.mode == EM_OFF, bits[i].ends, "it ends with both bits, not with one");
    }
    ck_eq(k.m.off_why, EM_OFF_PASSED, "passed");
    k.b6_63a = 0x20;
    round10(&k);
    ck(k.m.sig.status_frozen, "0x63A B6 bit 5: the status is not live");
    k.b6_63a = 0xDF;
    round10(&k);
    ck(!k.m.sig.status_frozen, "and only that bit");

    /* The module runs without the bits. */
    truck(&k);
    k.mute = MUTE_MON;
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    rounds(&k, 110);
    ck(k.m.run.on, "no 0x63C, and it runs");
}

/* M2.1, M3.6 */
void case_key(void)
{
    truck_t k;

    running(&k, EM_UNTIL_PASSED);
    k.mute = MUTE_KEY;
    rounds(&k, 300);
    ck(k.m.run.on, "a missing 0x592 is not a key-off");
    k.mute = 0; k.key = 0xEF;
    ck(!round10(&k), "no answer after a key-off");
    ck_eq(k.m.mode, EM_OFF, "a key-off ends in Off");
    ck_eq(k.m.off_why, EM_OFF_KEY, "with its reason");
    k.key = 0x10;
    rounds(&k, 200);
    ck_eq(k.m.mode, EM_OFF, "a key-on does not arm it");

    truck(&k);
    k.mute = MUTE_KEY;
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    rounds(&k, 110);
    ck(k.m.run.on, "a start does not need 0x592");
}

/* M2.2, M2.8 */
void case_two_hours(void)
{
    truck_t k;

    running(&k, EM_UNTIL_PASSED);
    const int64_t a = k.m.running_us;
    ck(a > 0, "a run's time counts");
    rounds(&k, 100);
    ck_eq(k.m.running_us - a, 1000 * MS, "1 s of torque is 1 s");
    k.ref = 1100;
    rounds(&k, 500);
    ck_eq(k.m.running_us - a, 1000 * MS, "the time between runs does not count");
    k.ref = 1000;
    rounds(&k, 120);
    ck(k.m.run.on, "the next run");
    ck(k.m.running_us > a + 1000 * MS, "counts on from there");
    ck(k.m.running_us < a + 1300 * MS, "and only its own time");
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    ck_eq(k.m.running_us, 0, "a new arm starts at zero");

    running(&k, EM_UNTIL_PASSED);
    k.m.running_us = 7200LL * 1000 * MS - 25 * MS;
    rounds(&k, 2);
    ck_eq(k.m.mode, EM_UNTIL_PASSED, "just under 2 hours");
    ck(!round10(&k), "no answer at 2 hours");
    ck_eq(k.m.off_why, EM_OFF_TIME, "2 hours end it");
    ck_eq(k.m.mode, EM_OFF, "in Off");
}

/* M7's first row, M7.1 */
void case_overspeed(void)
{
    truck_t k;

    running(&k, EM_UNTIL_PASSED);
    k.rpm = 3000;
    round10(&k);
    k.rpm = 2999;
    round10(&k);
    k.rpm = 3000;
    round10(&k);
    tripped(&k, EM_TRIP_NONE, "one frame at 3000, twice, is not two in a row");
    ck(!round10(&k), "the second in a row: no answer");
    tripped(&k, EM_TRIP_OVERSPEED, "overspeed");
    k.rpm = 750;
    k.fault = 0xCA;
    rounds(&k, 200);
    tripped(&k, EM_TRIP_OVERSPEED, "it stays, with the first reason");
    k.fault = 0xC8;
    rounds(&k, 200);
    tripped(&k, EM_TRIP_OVERSPEED, "all is well again, and it still does not run");
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    ck_eq(k.m.trip, EM_TRIP_NONE, "a new arm clears it");
    rounds(&k, 110);
    ck(k.m.run.on, "and it runs again");

    running(&k, EM_DRY_RUN);
    k.rpm = 3100;
    rounds(&k, 2);
    tripped(&k, EM_TRIP_OVERSPEED, "in a dry run too");

    /* Under load the VCM takes the engine there: no run, no trip. */
    truck(&k);
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    k.rpm = 3500; k.ref = 1900;
    rounds(&k, 200);
    ck_eq(k.m.trip, EM_TRIP_NONE, "no trip with no run on");
}

/* M7's second row, M7.3, M2.7 */
void case_band(void)
{
    truck_t k;

    truck(&k);
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    for (int i = 0; i < 200 && !k.m.run.on; i++)
    {
        round10(&k);
    }
    ck(k.m.run.on, "a run is on");
    k.rpm = 1499;
    rounds(&k, 500);
    tripped(&k, EM_TRIP_NONE, "the first 5 s do not count");
    rounds(&k, 299);
    tripped(&k, EM_TRIP_NONE, "2.99 s outside");
    round10(&k);
    tripped(&k, EM_TRIP_BAND, "3 s outside");

    running(&k, EM_UNTIL_PASSED);
    rounds(&k, 600);
    k.rpm = 1500;
    rounds(&k, 1000);
    k.rpm = 2100;
    rounds(&k, 1000);
    tripped(&k, EM_TRIP_NONE, "both edges are inside");
    for (int i = 0; i < 30; i++)            /* 0.28 s in each 2 s: 2.8 s in 20 */
    {
        k.rpm = 2101;
        rounds(&k, 28);
        k.rpm = 1800;
        rounds(&k, 172);
    }
    tripped(&k, EM_TRIP_NONE, "2.8 s in every 20 s, for 60 s");
    for (int i = 0; i < 10; i++)
    {
        k.rpm = 2101;
        rounds(&k, 30);
        k.rpm = 1800;
        rounds(&k, 170);
    }
    tripped(&k, EM_TRIP_BAND, "3 s in 20 s, in ten parts");

    /* New with each run. */
    running(&k, EM_UNTIL_PASSED);
    rounds(&k, 600);
    k.rpm = 2150;
    rounds(&k, 250);
    k.ref = 1100;
    round10(&k);
    k.ref = 1000; k.rpm = 1800;
    rounds(&k, 110);
    ck(k.m.run.on, "the next run");
    k.rpm = 2150;
    rounds(&k, 700);
    tripped(&k, EM_TRIP_NONE, "2.5 s of the last run are forgotten, and 5 s are free again");

    running(&k, EM_DRY_RUN);
    k.rpm = 750;
    rounds(&k, 3000);
    tripped(&k, EM_TRIP_NONE, "a dry run does not judge it");
}

/* M7's third row, M2.7 */
void case_follow(void)
{
    truck_t k;

    running(&k, EM_UNTIL_PASSED);
    rounds(&k, 100);
    const int asked = k.m.torque_mnm / 1000;
    k.gen_nm = asked + 15;
    rounds(&k, 100);
    tripped(&k, EM_TRIP_NONE, "15 Nm is not over 15");
    k.gen_nm = asked - 17;
    rounds(&k, 30);
    tripped(&k, EM_TRIP_NONE, "0.29 s");
    k.gen_nm = INT_FOLLOWS;
    round10(&k);
    k.gen_nm = asked + 17;
    rounds(&k, 30);
    tripped(&k, EM_TRIP_NONE, "and a new 0.29 s after it followed");
    round10(&k);
    tripped(&k, EM_TRIP_FOLLOW, "0.3 s");

    running(&k, EM_UNTIL_PASSED);
    rounds(&k, 100);
    k.gen_nm = k.m.torque_mnm / 1000 - 17;
    rounds(&k, 31);
    tripped(&k, EM_TRIP_FOLLOW, "too little torque too");

    running(&k, EM_DRY_RUN);
    k.gen_nm = -34;
    rounds(&k, 300);
    tripped(&k, EM_TRIP_NONE, "a dry run does not judge it");
}

/* Mutes in a run; the first trip or end within 1.5 s, and when in ms. */
static int lose(truck_t *k, unsigned mute)
{
    running(k, EM_UNTIL_PASSED);
    const int64_t t0 = k->t;

    k->mute = mute;
    while (k->m.trip == EM_TRIP_NONE && k->t - t0 < 1500 * MS)
    {
        round10(k);
    }
    return (int)((k->t - t0) / MS);
}

/* M7's fourth row, M3.7, M4.2, M7.4 */
void case_lost(void)
{
    truck_t k;

    ck_eq(lose(&k, MUTE_GEN), 510, "0x471: 0.5 s is fresh, and more is not");
    tripped(&k, EM_TRIP_LOST_GEN, "0x471");
    ck_eq(lose(&k, MUTE_ROAD), 510, "0x5A2");
    tripped(&k, EM_TRIP_LOST_ROAD, "0x5A2");
    ck_eq(lose(&k, MUTE_FAULT), 1010, "0x617 has 1 s");
    tripped(&k, EM_TRIP_LOST_FAULT, "0x617");
    ck_eq(lose(&k, MUTE_CMD), 510, "0x051");
    tripped(&k, EM_TRIP_LOST_CMD, "0x051");
    ck_eq(lose(&k, MUTE_RPM), 510, "0x054 trips at 0.5 s");
    ck_eq(k.m.trip, EM_TRIP_LOST_SPEED, "0x054");
    ck_eq(k.m.run.last_end, EM_END_SPEED_OLD, "and ended the run before that");

    running(&k, EM_UNTIL_PASSED);
    k.fault = 0xCA;
    ck(!round10(&k), "no answer with a VCM fault");
    tripped(&k, EM_TRIP_VCM_FAULT, "a VCM fault");

    /* The engine speed: 0.1 s ends the run, and it may come back. */
    running(&k, EM_UNTIL_PASSED);
    k.mute = MUTE_RPM;
    rounds(&k, 10);
    ck(k.m.run.on, "0.1 s old is not too old");
    round10(&k);
    ck(!k.m.run.on, "older is");
    ck_eq(k.m.run.last_end, EM_END_SPEED_OLD, "a normal end");
    ck_eq(k.m.torque_mnm, 0, "with no torque");
    rounds(&k, 35);
    k.mute = 0;
    rounds(&k, 5);
    k.mute = MUTE_RPM;
    rounds(&k, 100);
    ck_eq(k.m.trip, EM_TRIP_NONE, "it came back, so no trip, also when it is lost later");
    k.mute = 0;
    rounds(&k, 110);
    ck(k.m.run.on, "the next run starts by itself");

    /* An end for another reason is no lost speed. */
    k.ref = 1100;
    round10(&k);
    ck_eq(k.m.run.last_end, EM_END_VCM, "the VCM's end");
    k.mute = MUTE_RPM;
    rounds(&k, 100);
    ck_eq(k.m.trip, EM_TRIP_NONE, "a speed lost after that is no trip");

    /* With no run on, a lost signal only keeps a run from starting. */
    static const unsigned each[] = { MUTE_CMD, MUTE_RPM, MUTE_GEN, MUTE_ROAD, MUTE_FAULT };
    for (int i = 0; i < 5; i++)
    {
        truck(&k);
        k.mute = each[i];
        em_arm(&k.m, EM_UNTIL_PASSED, k.t);
        rounds(&k, 300);
        ck(!k.m.run.on, "no start without the signal");
        ck_eq(k.m.trip, EM_TRIP_NONE, "and no trip");
        ck_eq(k.m.run.wait, EM_WAIT_SIGNALS, "it waits for the signals");
        k.mute = 0;
        rounds(&k, 110);
        ck(k.m.run.on, "it starts when the signal comes");
    }
    truck(&k);
    k.fault = 0xCA;
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    rounds(&k, 300);
    ck(!k.m.run.on && k.m.trip == EM_TRIP_NONE, "a VCM fault only keeps it from starting");

    /* A pass that comes 0.6 s late, with the run still on. */
    running(&k, EM_UNTIL_PASSED);
    em_tick(&k.m, k.t + 600 * MS);
    ck(k.m.trip != EM_TRIP_NONE && !k.m.run.on, "a late pass trips at once");

    /* A speed frame too short to carry the speed is none. */
    running(&k, EM_UNTIL_PASSED);
    k.mute = MUTE_RPM;
    for (int i = 0; i < 12; i++)
    {
        round10(&k);
        feed(&k, 0x054, 1, 0, 0, 0, 0, 0, 0, 0, 0);
    }
    ck(!k.m.run.on, "a short 0x054 does not keep the speed fresh");
    ck_eq(k.m.run.last_end, EM_END_SPEED_OLD, "nor is it read as a speed");
}

/* M7's last row */
void case_intercept(void)
{
    truck_t k;

    truck(&k);
    em_arm(&k.m, EM_UNTIL_PASSED, k.t);
    em_intercept_trip(&k.m, 7);
    ck_eq(k.m.trip, EM_TRIP_NONE, "no run, no trip");
    rounds(&k, 110);
    em_intercept_trip(&k.m, 7);
    tripped(&k, EM_TRIP_INTERCEPT, "the intercept's trip");
    ck_eq(k.m.ic_reason, 7, "with its own reason");
    ck(!round10(&k), "no answer after it");
}

/* M8.6: the inhibit has the intercept */
void case_busy(void)
{
    truck_t k;

    truck(&k);
    em_set_busy(&k.m, true);
    rounds(&k, 5);
    ck_eq(em_arm(&k.m, EM_UNTIL_PASSED, k.t), EM_ARMED, "the module arms all the same");
    rounds(&k, 300);
    ck_eq(k.sent, 0, "no answer while it is busy");
    ck_eq(k.m.run.wait, EM_WAIT_BUSY, "and it says why");
    ck_eq(k.m.trip, EM_TRIP_NONE, "which is no trip");
    k.b0 = 0x08;
    rounds(&k, 5);
    ck_eq(k.m.run.wait, EM_WAIT_BUSY, "before any other reason");
    k.b0 = 0x0B;
    em_set_busy(&k.m, false);
    rounds(&k, 100);
    ck_eq(k.sent, 0, "the 1 s starts when it is free");
    rounds(&k, 2);
    ck(k.sent > 0, "and then a run starts");
    ck(em_sending(&k.m), "whose answers go out");

    em_set_busy(&k.m, true);
    ck(!k.m.run.on, "a busy intercept ends a run");
    ck_eq(k.m.torque_mnm, 0, "with no torque");
    ck_eq(k.m.run.wait, EM_WAIT_BUSY, "for the same reason");
    ck_eq(k.m.trip, EM_TRIP_NONE, "without a trip");

    running(&k, EM_DRY_RUN);
    ck(!em_sending(&k.m), "a dry run sends nothing");
}

/* The device lost the bus (spec 8.1 rows 7 and 9) */
void case_bus(void)
{
    truck_t k;

    truck(&k);
    em_bus_lost(&k.m);
    ck_eq(k.m.off_why, EM_OFF_BOOT, "Off keeps the reason it has");
    running(&k, EM_UNTIL_PASSED);
    em_bus_lost(&k.m);
    ck_eq(k.m.mode, EM_OFF, "an armed module goes to Off");
    ck_eq(k.m.off_why, EM_OFF_BUS, "and says why");
    ck(!k.m.run.on && k.m.torque_mnm == 0, "with no run");
    ck_eq(k.m.trip, EM_TRIP_NONE, "and no trip");
}
