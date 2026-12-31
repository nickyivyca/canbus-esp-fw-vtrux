/*
 * gi_engmon -- the engine monitor module: holding the engine at a higher speed
 * with the generator while the VCM lets it idle.
 *
 * "Spec M<n>" is gen-inhibit/engine-monitor/SPEC.md; a bare "spec" is
 * gen-inhibit/SPEC.md. This is a second user of the 0x051 intercept, beside
 * gi_inhibit and not on top of it: it reads nothing of the inhibit's, and has
 * its own signals, because adding to gi_signals_t would change the inhibit's
 * images.
 *
 * ONLY WiCAN PRO IMAGES WITH THE MODULE MAY COMPILE THIS (spec M1.2). It can
 * make a torque value, and spec 1 goal 2 holds in the inhibit's images because
 * no such code is in them. So the core includes this header only under
 * GI_ENGINE_MONITOR (gi_types.h), and main/CMakeLists.txt lists the module's
 * files only with that switch.
 *
 * WHERE THE REST IS. This file is spec M2 to M7. gi_engmon_page.c is M8.2's
 * status, gi_engmon_diag.c M8.3's diag frames, gi_engmon_web.c M8.1's requests.
 * gi_engmon_module.c makes it a module of the shared part (gm_module.h), and
 * gi_ic_answer_bytes() in gi_intercept.c takes its answers; the bus and the
 * request's worker side are in gen_inhibit.c.
 *
 * It is pure, like the rest of the core: no clock, no log, no allocation.
 * Times are int64 microseconds. TORQUE is in mNm, above 0 when the generator
 * drives the engine; on the wire a count is 1/8 Nm. SPEED is in rpm.
 *
 * HOW IT IS CALLED. em_init() once. Then, from one task: em_frame() for every
 * received frame, em_tick() on every pass, each after em_set_busy(), and
 * em_arm() and em_disarm() on a request. em_frame() returns true for a VCM
 * 0x051 that is to be answered.
 */
#ifndef GI_ENGMON_H
#define GI_ENGMON_H

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ----------------------------------------------- the simulation's switches -- */

/*
 * Spec M9.1's two test switches, for the host simulation only, set with -D:
 *
 *   EM_SIM_STUCK_AT_CAP=1   the controller asks for all that the limits allow
 *   EM_SIM_NO_CAP=1         the cap is 50 Nm at every speed
 *
 * With both, the module drives with 50 Nm until something ends the run. A
 * firmware build with either one stops here: every ESP-IDF compile defines
 * ESP_PLATFORM.
 */
#ifndef EM_SIM_STUCK_AT_CAP
#define EM_SIM_STUCK_AT_CAP     0
#endif
#ifndef EM_SIM_NO_CAP
#define EM_SIM_NO_CAP           0
#endif
#if (EM_SIM_STUCK_AT_CAP || EM_SIM_NO_CAP) && defined(ESP_PLATFORM)
#error "EM_SIM_STUCK_AT_CAP and EM_SIM_NO_CAP are for the host simulation only (engine monitor spec M9.1)"
#endif

/* ------------------------------------------------------------ the figures -- */

/* One count of torque on 0x051 and 0x471. */
#define EM_COUNT_MNM            125

/* Spec M2.2: Until passed ends after 2 h of sending torque. */
#define EM_RUNNING_MAX_US       (2LL * 3600 * 1000000)

/* Spec M3.7: how old a signal's last frame may be. */
#define EM_FRESH_US             500000
#define EM_FRESH_FAULT_US       1000000     /* 0x617 */
/* Spec M4.1, M4.2: and the engine speed's, to start a run and to keep it on. */
#define EM_SPEED_FRESH_US       100000

/* Spec M4: the VCM idles the engine. */
#define EM_IDLE_B0              0x0B
#define EM_IDLE_REF_RPM         1000
#define EM_IDLE_MNM             (-35300)    /* its torque at 1000 rpm */
#define EM_IDLE_MNM_PER_KRPM    (-5240)     /* and for each 1000 rpm above */
#define EM_IDLE_TOL_MNM         10000

/* Spec M4.1: a run starts when all of it has held for EM_START_HOLD_US. */
#define EM_START_RPM_MIN        600
#define EM_START_RPM_MAX        2300
#define EM_START_ROAD_RPM       4140        /* 40 mph, on 0x5A2 */
#define EM_START_HOLD_US        1000000

/* Spec M4.2: and ends when the truck is slower than this, 37 mph. */
#define EM_END_ROAD_RPM         3830

/* Spec M5.1, M5.3. */
#define EM_TARGET_RPM           1800
#define EM_BAND_RPM             300
#define EM_STEP_DRIVE_MNM       5000        /* the most in one VCM frame */
#define EM_STEP_BRAKE_MNM       10000

/*
 * Spec M6.1: the cap is (EM_CAP_ZERO_RPM - n) / EM_CAP_RPM_PER_NM Nm, between
 * its two limits. Its zero point is a build setting: 2100, or 2300 if the ECM
 * does not cut the fuel at these speeds (M6.3).
 */
#ifndef EM_CAP_ZERO_RPM
#define EM_CAP_ZERO_RPM         2100
#endif
#define EM_CAP_RPM_PER_NM       6
#define EM_CAP_MAX_MNM          50000
#define EM_CAP_MIN_MNM          (-20000)
/* Spec M6.2: the most braking. */
#define EM_BRAKE_MAX_MNM        40000

#if EM_CAP_ZERO_RPM != 2100 && EM_CAP_ZERO_RPM != 2300
#error "EM_CAP_ZERO_RPM: spec M6.3 has two zero points, 2100 and 2300 rpm"
#endif

/* Spec M7. */
#define EM_OVERSPEED_RPM        3000
#define EM_OVERSPEED_FRAMES     2
#define EM_BAND_GRACE_US        5000000     /* 5 s from the run's start */
#define EM_BAND_OUT_US          3000000     /* 3 s in total */
#define EM_BAND_WINDOW_US       20000000    /* within any 20 s */
#define EM_FOLLOW_TOL_MNM       15000       /* 15 Nm */
#define EM_FOLLOW_US            300000      /* 0.3 s */
#define EM_FAULT_ACTIVE         0xCA

/* The VCM sends one 0x051 each 10 ms, and the module acts once for each. */
#define EM_FRAME_US             10000

/*
 * The controller's own figures. Not the spec's: they are how M5 is met, and
 * the simulation (M9.1) judges them. gi_engmon.c says where each comes from.
 */
#define EM_KP_MNM_PER_RPM       200
#define EM_KI_MNM_PER_RPM_FRAME 2           /* 0.2 Nm for each rpm and second */
#define EM_INTEG_MAX_MNM        48000
#define EM_INTEG_MIN_MNM        (-20000)

/* ------------------------------------------------------- the VCM's command -- */

/* The parts of a VCM 0x051 that this module reads. */
typedef struct
{
    uint8_t b0;
    int32_t torque_mnm;
    int32_t ref_rpm;
} em_cmd_t;

/*
 * False, and `out` as it was, if the frame is too short to be answered: it
 * must carry the counter in B5.
 */
bool em_cmd_read(uint8_t dlc, const uint8_t *data, em_cmd_t *out);

/* Spec M4: the VCM's own torque at idle, at this engine speed. */
int32_t em_idle_line_mnm(int32_t rpm);

/* Spec M4: does this command idle the engine? */
bool em_vcm_idles(const em_cmd_t *cmd, int32_t rpm);

/*
 * Spec M3.2: the answer to the VCM's frame `rx`: its B0 and speed reference,
 * its next counter, and `torque_mnm`, a whole number of counts.
 */
void em_answer_build(const uint8_t rx[6], int32_t torque_mnm, uint8_t out[6]);

/* ------------------------------------------------------------ the limits -- */

/* Spec M6.1: the most torque at this engine speed. Never rounded up. */
int32_t em_cap_mnm(int32_t rpm);

/*
 * Spec M6 on what the controller asks for, in whole counts, rounded towards
 * braking. The last thing done to a torque, so the limits win over the
 * steps of M5.3 (M5.6).
 */
int32_t em_limit_mnm(int32_t want_mnm, int32_t rpm);

/* ------------------------------------------------------- the controller -- */

/*
 * One torque for each VCM frame. em_ctl_want() gives what the controller asks
 * for, with no limit but M5.3's step; the caller applies M6's limits and hands
 * back what it sent with em_ctl_sent(). The controller does not know the
 * limits, so it cannot rely on them.
 */
typedef struct
{
    int32_t integ_mnm;      /* what holding the target takes, learned */
    int32_t last_mnm;       /* the torque of the last frame, the VCM's at first */
} em_ctl_t;

/* A run starts from the VCM's present torque (spec M5.3). */
void em_ctl_start(em_ctl_t *ctl, int32_t vcm_mnm);

int32_t em_ctl_want(const em_ctl_t *ctl, int32_t rpm);

/* What was sent for this frame, at the speed that em_ctl_want() was given. */
void em_ctl_sent(em_ctl_t *ctl, int32_t rpm, int32_t sent_mnm);

/*
 * THE NUMBERS OF em_wait_t, em_end_t, em_mode_t, em_off_t AND em_trip_t GO OUT ON
 * 0x7FA (spec M8.3, diag/engmon_diag_schema.md). A new value goes at the end, and
 * the schema and its DBC change with it.
 */

/* ------------------------------------------------- a run's start and end -- */

/* What a start waits for (spec M8.2): the first of these that does not hold. */
typedef enum
{
    EM_WAIT_NONE = 0,       /* a run is on */
    EM_WAIT_SIGNALS,        /* a VCM fault, or a signal that is not fresh */
    EM_WAIT_VCM_IDLE,       /* the VCM does not idle the engine */
    EM_WAIT_ENGINE_SPEED,
    EM_WAIT_ROAD_SPEED,
    EM_WAIT_HOLD,           /* all of it holds, but not yet for 1 s */
    EM_WAIT_BUSY,           /* the inhibit has the intercept (M8.6); judged first */
} em_wait_t;

/* Why the last run ended by itself (spec M4.2). A trip is not one of these. */
typedef enum
{
    EM_END_NONE = 0,
    EM_END_SPEED_OLD,       /* the last engine speed is over 0.1 s old */
    EM_END_VCM,             /* the VCM no longer idles the engine */
    EM_END_ROAD_SPEED,
} em_end_t;

/* What the start and the end are judged on, as it is now. */
typedef struct
{
    em_cmd_t cmd;           /* the VCM's newest 0x051 */
    int32_t  engine_rpm;    /* 0x054 */
    int32_t  road_rpm;      /* 0x5A2, above 0 when the truck moves forward */
    bool     speed_old;     /* M4.2: 0x054's last frame is over 0.1 s old */
    bool     signals_ok;    /* no VCM fault, and M4.1's signals are fresh */
    bool     busy;          /* M8.6: the inhibit has the intercept */
} em_view_t;

typedef struct
{
    bool      on;
    bool      holding;      /* M4.1 holds, since hold_since */
    int64_t   hold_since;
    em_wait_t wait;
    em_end_t  last_end;
} em_run_t;

/* No run, and the 1 s starts from nothing. */
void em_run_reset(em_run_t *run);

/*
 * After every received frame, and on every pass without one. `at_cmd` is true
 * for a VCM 0x051: a run starts only there, because it needs a frame to answer.
 * Returns true for the frame that starts one.
 *
 * It does not end a run for `signals_ok`: that is a trip (spec M7).
 */
bool em_run_update(em_run_t *run, const em_view_t *v, bool at_cmd, int64_t now);

/* ------------------------------------------------------------ the module -- */

/* Spec M2. */
typedef enum
{
    EM_OFF = 0,
    EM_DRY_RUN,
    EM_UNTIL_PASSED,
} em_mode_t;

/* Why the module last went to Off. An arm keeps it. */
typedef enum
{
    EM_OFF_BOOT = 0,        /* it has not gone to Off since the start */
    EM_OFF_REQUEST,
    EM_OFF_KEY,             /* a key-off (M3.6) */
    EM_OFF_PASSED,          /* both monitors are complete (M2.2) */
    EM_OFF_TIME,            /* 2 hours of running time (M2.2) */
    EM_OFF_BUS,             /* the device lost the bus (spec 8.1 rows 7 and 9) */
} em_off_t;

/* Spec M7. A trip is latched until the module is armed again. */
typedef enum
{
    EM_TRIP_NONE = 0,
    EM_TRIP_OVERSPEED,
    EM_TRIP_BAND,
    EM_TRIP_FOLLOW,
    EM_TRIP_VCM_FAULT,
    EM_TRIP_LOST_CMD,       /* 0x051 */
    EM_TRIP_LOST_SPEED,     /* 0x054 */
    EM_TRIP_LOST_GEN,       /* 0x471 */
    EM_TRIP_LOST_ROAD,      /* 0x5A2 */
    EM_TRIP_LOST_FAULT,     /* 0x617 */
    EM_TRIP_INTERCEPT,      /* the intercept's own: see ic_reason */
} em_trip_t;

/* The answer to an arm request. */
typedef enum
{
    EM_ARMED = 0,
    EM_REFUSED_PASSED,      /* both monitors are complete already (M2.3) */
    EM_REFUSED_MODE,        /* not a mode that can be armed */
} em_arm_t;

/* When a signal last came. `have` and not a time of 0: see gen_inhibit_core.h. */
typedef struct
{
    bool    have;
    int64_t at;
} em_seen_t;

/*
 * The signals of spec M3.4. A frame too short to carry its signal is not
 * counted as one: the module drives the engine on these values.
 */
typedef struct
{
    em_seen_t cmd_seen, speed_seen, gen_seen, road_seen, fault_seen;
    em_cmd_t  cmd;
    int32_t   engine_rpm;
    int32_t   gen_mnm;          /* 0x471: the torque that the generator makes */
    int32_t   road_rpm;
    uint8_t   vcm_fault;        /* 0x617 B7 */

    /* The monitors, M2.2 to M2.4: 0x63C's two bits, and 0x63A's. */
    em_seen_t monitors_seen;
    bool      bit_b5, bit_b7;   /* B5 bit 6 and B7 bit 3: 1 is complete */
    bool      status_frozen;    /* a scan tool is connected: the bits stand still */
} em_signals_t;

#define EM_BAND_FRAMES  (EM_BAND_WINDOW_US / EM_FRAME_US)

typedef struct
{
    em_mode_t    mode;
    em_off_t     off_why;
    bool         busy;          /* em_set_busy() */
    em_trip_t    trip;          /* the first since the last arm */
    uint8_t      ic_reason;     /* a gi_abort_t, with EM_TRIP_INTERCEPT */
    em_signals_t sig;
    em_run_t     run;
    em_ctl_t     ctl;
    int32_t      torque_mnm;    /* sent, or what a dry run would send; 0 with no run */

    /* M2.8: the time that torque was sent, over all runs since the arm. */
    int64_t      running_us;
    int64_t      sent_at;       /* the last answer of this run */

    /* M7.4: a run ended because the engine speed was old, and it still is. */
    bool         speed_lost;
    uint8_t      over_n;        /* overspeed frames in a row */
    bool         astray;        /* the generator does not follow, since: */
    int64_t      astray_since;
    /*
     * "Out of the band": one bit for each answered 0x051 of the last 20 s, 1
     * where the speed was outside, and how many are 1. New with each run (M7.3).
     */
    int64_t      run_since;
    uint16_t     band_i, band_out;
    uint8_t      band[(EM_BAND_FRAMES + 7) / 8];
} em_t;

/* At boot: Off, no signal seen. */
void em_init(em_t *m);

/*
 * Arms `mode`, also from a trip or from another mode: everything but the
 * signals starts new. A refusal changes nothing.
 */
em_arm_t em_arm(em_t *m, em_mode_t mode, int64_t now);
void em_disarm(em_t *m);

/* The device lost the bus, so nothing is left to serve an armed module. */
void em_bus_lost(em_t *m);

/*
 * Spec M8.6: whether the inhibit has the intercept. No run starts meanwhile.
 * The two are never live together (spec 1 goal 2); if they were, the run would
 * end here, and it would not be a trip.
 */
void em_set_busy(em_t *m, bool busy);

/* A run is on and its answers go on the bus: not a dry run's. */
bool em_sending(const em_t *m);

/*
 * A received frame of any ID. Returns true if it is a VCM 0x051 that the
 * module answers: `answer` is then the 6 bytes to send. A dry run gives none.
 */
bool em_frame(em_t *m, uint32_t id, uint8_t dlc, const uint8_t *data,
              int64_t now, uint8_t answer[6]);

/* Every pass, with a frame or without: what only time can end. */
void em_tick(em_t *m, int64_t now);

/*
 * The intercept's trips (spec M7, last row), judged by the intercept on the
 * module's own answers. `reason` is its gi_abort_t. Nothing if no run is on.
 */
void em_intercept_trip(em_t *m, uint8_t reason);

/* Spec M2.2: both monitors are complete, by the last 0x63C. */
bool em_monitors_complete(const em_signals_t *sig);

/* -------------------------------------------------------- gi_engmon_page.c -- */

/*
 * What the status page (M8.2) and the diag frames (M8.3) both say.
 *
 * em_shown_wait()     what a start waits for: nothing in Off, after a trip or in
 *                     a run.
 * em_monitors_live()  M2.4.
 * em_monitors_done()  0, 1 or 2 of the two, or EM_MONITORS_NOT_RECEIVED.
 */
#define EM_MONITORS_NOT_RECEIVED 3
em_wait_t em_shown_wait(const em_t *m);
bool em_monitors_live(const em_signals_t *sig, int64_t now);
uint8_t em_monitors_done(const em_signals_t *sig);

/*
 * Spec M8.2: `"engine_monitor":{...}`, with no comma at either end. Returns
 * the length that it needs, as snprintf() does. `ic_trip` is the name of the
 * intercept's trip in m->ic_reason: the names are the core's.
 */
int em_json(const em_t *m, const char *ic_trip, int64_t now, char *buf,
            size_t buflen);

#ifdef __cplusplus
}
#endif

#endif /* GI_ENGMON_H */
