/*
 * gi_engmon -- the engine monitor module. See gi_engmon.h.
 */
#include <string.h>

#include "gi_engmon.h"

/* The IDs of spec M3.4. */
#define ID_CMD          0x051
#define ID_SPEED        0x054
#define ID_GEN          0x471
#define ID_KEY          0x592
#define ID_ROAD         0x5A2
#define ID_FAULT        0x617
#define ID_STATUS       0x63A
#define ID_MONITORS     0x63C

/*
 * Two zeros: 0x8000 for the torques, and 0x7FFF for the speeds: the engine
 * speed on 0x054 and the speed reference in 0x051 (measured:
 * shared/models/gene/gene.md, C6, and shared/models/vcm/vcm.md, C7), and the
 * road speed on 0x5A2 (user, Q144).
 * gi_signals reads the reference with 0x8000, so its vcm_rpm_ref is 1 rpm low:
 * the inhibit only asks for its sign. Here the value has to be right, because
 * spec M4 asks for exactly 1000 rpm.
 */
#define ZERO_8000       32768
#define ZERO_7FFF       32767

static int32_t le16(const uint8_t *d)
{
    return (int32_t)((uint32_t)d[0] | ((uint32_t)d[1] << 8));
}

static int32_t clamp(int32_t x, int32_t lo, int32_t hi)
{
    return (x < lo) ? lo : (x > hi) ? hi : x;
}

/* x / by, down. C rounds towards 0, which is up when x is under 0. */
static int32_t div_down(int32_t x, int32_t by)
{
    return x / by - ((x < 0 && x % by != 0) ? 1 : 0);
}

/* ------------------------------------------------------- the VCM's command -- */

bool em_cmd_read(uint8_t dlc, const uint8_t *data, em_cmd_t *out)
{
    if (dlc < 6)
    {
        return false;
    }
    out->b0         = data[0];
    out->torque_mnm = (le16(&data[1]) - ZERO_8000) * EM_COUNT_MNM;
    out->ref_rpm    = le16(&data[3]) - ZERO_7FFF;
    return true;
}

int32_t em_idle_line_mnm(int32_t rpm)
{
    /*
     * The same line below 1000 rpm. That is how the spec's 99.9 % within
     * 10 Nm was measured (VALIDATION M4, idle_speed_highway.py); the truck's
     * command there is up to 8 Nm weaker than the line, at 600 rpm and under.
     */
    return EM_IDLE_MNM + EM_IDLE_MNM_PER_KRPM * (rpm - EM_IDLE_REF_RPM) / 1000;
}

bool em_vcm_idles(const em_cmd_t *cmd, int32_t rpm)
{
    const int32_t off = cmd->torque_mnm - em_idle_line_mnm(rpm);

    return cmd->b0 == EM_IDLE_B0 && cmd->ref_rpm == EM_IDLE_REF_RPM
        && off >= -EM_IDLE_TOL_MNM && off <= EM_IDLE_TOL_MNM;
}

void em_answer_build(const uint8_t rx[6], int32_t torque_mnm, uint8_t out[6])
{
    const uint32_t raw = (uint32_t)(torque_mnm / EM_COUNT_MNM + ZERO_8000);

    out[0] = rx[0];
    out[1] = (uint8_t)(raw & 0xFF);
    out[2] = (uint8_t)((raw >> 8) & 0xFF);
    out[3] = rx[3];
    out[4] = rx[4];
    out[5] = (uint8_t)(((rx[5] & 0x0F) + 1) & 0x0F);
}

/* ------------------------------------------------------------ the limits -- */

int32_t em_cap_mnm(int32_t rpm)
{
#if EM_SIM_NO_CAP
    (void)rpm;
    return EM_CAP_MAX_MNM;
#else
    return clamp(div_down((EM_CAP_ZERO_RPM - rpm) * 1000, EM_CAP_RPM_PER_NM),
                 EM_CAP_MIN_MNM, EM_CAP_MAX_MNM);
#endif
}

int32_t em_limit_mnm(int32_t want_mnm, int32_t rpm)
{
    return div_down(clamp(want_mnm, -EM_BRAKE_MAX_MNM, em_cap_mnm(rpm)),
                    EM_COUNT_MNM) * EM_COUNT_MNM;
}

_Static_assert(EM_BRAKE_MAX_MNM % EM_COUNT_MNM == 0,
               "rounding towards braking must not pass the most braking");
_Static_assert(-EM_BRAKE_MAX_MNM <= EM_CAP_MIN_MNM, "the limits must not cross");

/* ------------------------------------------------------- the controller -- */

/*
 * PROPORTIONAL PLUS INTEGRAL, on the speed's error.
 *
 * The shaft gains about 37 rpm/s for each Nm (0.26 kg m2, shared/models/engine).
 * The integral is what holding the target takes: 8 to 22 Nm with the fuel on,
 * 43.5 Nm with it off (spec M5.5).
 *
 * WHERE THE TORQUE GOES THROUGH ZERO (spec M5.2). At target + integral / Kp.
 * With the integral at its limit that is 1800 + 48 / 0.2 = 2040 rpm, inside
 * the band whatever the integral has learned. The assertion below keeps the
 * three figures together.
 *
 * THE INTEGRAL RESTS while what was sent is not what the controller asked for
 * and the error pushes further that way: from a start at 750 rpm to the
 * target, the step and the cap hold the torque, and an integral that ran on
 * would carry the engine over the band.
 */
_Static_assert(EM_INTEG_MAX_MNM < EM_KP_MNM_PER_RPM * EM_BAND_RPM,
               "spec M5.2: the torque must go through zero inside the band");

static int32_t pi_mnm(const em_ctl_t *ctl, int32_t rpm)
{
    return EM_KP_MNM_PER_RPM * (EM_TARGET_RPM - rpm) + ctl->integ_mnm;
}

void em_ctl_start(em_ctl_t *ctl, int32_t vcm_mnm)
{
    ctl->integ_mnm = 0;
    ctl->last_mnm  = vcm_mnm;
}

int32_t em_ctl_want(const em_ctl_t *ctl, int32_t rpm)
{
#if EM_SIM_STUCK_AT_CAP
    (void)ctl;
    (void)rpm;
    return EM_CAP_MAX_MNM;
#else
    return clamp(pi_mnm(ctl, rpm), ctl->last_mnm - EM_STEP_BRAKE_MNM,
                 ctl->last_mnm + EM_STEP_DRIVE_MNM);
#endif
}

void em_ctl_sent(em_ctl_t *ctl, int32_t rpm, int32_t sent_mnm)
{
    const int32_t err  = EM_TARGET_RPM - rpm;
    const int32_t want = pi_mnm(ctl, rpm);
    /*
     * One count of difference is the rounding to the wire, not a limit. Taken
     * as one, it stops the integral for good below the target, and the speed
     * settles about 100 rpm low.
     */
    const bool    held = (want - sent_mnm >= EM_COUNT_MNM && err > 0)
                      || (sent_mnm - want >= EM_COUNT_MNM && err < 0);

    ctl->last_mnm = sent_mnm;
    if (!held)
    {
        ctl->integ_mnm = clamp(ctl->integ_mnm + EM_KI_MNM_PER_RPM_FRAME * err,
                               EM_INTEG_MIN_MNM, EM_INTEG_MAX_MNM);
    }
}

/* ------------------------------------------------- a run's start and end -- */

void em_run_reset(em_run_t *run)
{
    memset(run, 0, sizeof *run);
    run->wait = EM_WAIT_SIGNALS;
}

/* Spec M4.1 but for the 1 s: what does not hold, or EM_WAIT_HOLD. */
static em_wait_t start_wait(const em_view_t *v)
{
    if (v->busy)
    {
        return EM_WAIT_BUSY;
    }
    if (!v->signals_ok || v->speed_old)
    {
        return EM_WAIT_SIGNALS;
    }
    if (!em_vcm_idles(&v->cmd, v->engine_rpm))
    {
        return EM_WAIT_VCM_IDLE;
    }
    if (v->engine_rpm < EM_START_RPM_MIN || v->engine_rpm > EM_START_RPM_MAX)
    {
        return EM_WAIT_ENGINE_SPEED;
    }
    if (v->road_rpm < EM_START_ROAD_RPM)
    {
        return EM_WAIT_ROAD_SPEED;
    }
    return EM_WAIT_HOLD;
}

/* Spec M4.2. The old speed first: M7.4 may make a trip of that one. */
static em_end_t normal_end(const em_view_t *v)
{
    if (v->speed_old)
    {
        return EM_END_SPEED_OLD;
    }
    if (!em_vcm_idles(&v->cmd, v->engine_rpm))
    {
        return EM_END_VCM;
    }
    return (v->road_rpm < EM_END_ROAD_RPM) ? EM_END_ROAD_SPEED : EM_END_NONE;
}

bool em_run_update(em_run_t *run, const em_view_t *v, bool at_cmd, int64_t now)
{
    if (run->on)
    {
        const em_end_t why = normal_end(v);

        if (why == EM_END_NONE)
        {
            return false;
        }
        run->on       = false;
        run->last_end = why;
    }

    /* Every end is also something that a start waits for, so this clears
     * `holding`, and the next start needs a new 1 s. */
    run->wait = start_wait(v);
    if (run->wait != EM_WAIT_HOLD)
    {
        run->holding = false;
        return false;
    }
    if (!run->holding)
    {
        run->holding    = true;
        run->hold_since = now;
    }
    if (!at_cmd || now - run->hold_since < EM_START_HOLD_US)
    {
        return false;
    }
    run->on   = true;
    run->wait = EM_WAIT_NONE;
    return true;
}

/* ----------------------------------------------------------- the signals -- */

static void saw(em_seen_t *s, int64_t now)
{
    s->have = true;
    s->at   = now;
}

/* Spec M3.7: at most `most_us` old. */
static bool fresh(const em_seen_t *s, int64_t now, int64_t most_us)
{
    return s->have && now - s->at <= most_us;
}

bool em_monitors_complete(const em_signals_t *sig)
{
    return sig->bit_b5 && sig->bit_b7;
}

/* What a frame is to the module, once its signal is taken. */
typedef enum
{
    GOT_OTHER = 0,
    GOT_CMD,
    GOT_SPEED,
    GOT_GEN,
    GOT_KEY_OFF,
    GOT_MONITORS,
} got_t;

static got_t take(em_signals_t *s, uint32_t id, uint8_t dlc,
                  const uint8_t *data, int64_t now)
{
    switch (id)
    {
    case ID_CMD:
        if (em_cmd_read(dlc, data, &s->cmd))
        {
            saw(&s->cmd_seen, now);
            return GOT_CMD;
        }
        break;
    case ID_SPEED:
        if (dlc >= 2)
        {
            s->engine_rpm = le16(data) - ZERO_7FFF;
            saw(&s->speed_seen, now);
            return GOT_SPEED;
        }
        break;
    case ID_GEN:
        if (dlc >= 2)
        {
            s->gen_mnm = (le16(data) - ZERO_8000) * EM_COUNT_MNM;
            saw(&s->gen_seen, now);
            return GOT_GEN;
        }
        break;
    case ID_ROAD:
        if (dlc >= 4)
        {
            s->road_rpm = le16(&data[2]) - ZERO_7FFF;
            saw(&s->road_seen, now);
        }
        break;
    case ID_FAULT:
        if (dlc >= 8)
        {
            s->vcm_fault = data[7];
            saw(&s->fault_seen, now);
        }
        break;
    case ID_KEY:
        /* Spec M3.6, and spec 7.1: B0 bit 4, 1 with the key on. */
        if (dlc >= 1 && (data[0] & 0x10) == 0)
        {
            return GOT_KEY_OFF;
        }
        break;
    case ID_STATUS:
        if (dlc >= 7)
        {
            s->status_frozen = (data[6] & 0x20) != 0;
        }
        break;
    case ID_MONITORS:
        if (dlc >= 8)
        {
            s->bit_b5 = (data[5] & 0x40) != 0;
            s->bit_b7 = (data[7] & 0x08) != 0;
            saw(&s->monitors_seen, now);
            return GOT_MONITORS;
        }
        break;
    default:
        break;
    }
    return GOT_OTHER;
}

/*
 * The signal of spec M4.1 that is not fresh, as its trip, or EM_TRIP_NONE. The
 * engine speed's 0.1 s is not in here: that ends a run without a trip (M4.2).
 */
static em_trip_t lost(const em_signals_t *s, int64_t now)
{
    return !fresh(&s->cmd_seen, now, EM_FRESH_US)         ? EM_TRIP_LOST_CMD
         : !fresh(&s->speed_seen, now, EM_FRESH_US)       ? EM_TRIP_LOST_SPEED
         : !fresh(&s->gen_seen, now, EM_FRESH_US)         ? EM_TRIP_LOST_GEN
         : !fresh(&s->road_seen, now, EM_FRESH_US)        ? EM_TRIP_LOST_ROAD
         : !fresh(&s->fault_seen, now, EM_FRESH_FAULT_US) ? EM_TRIP_LOST_FAULT
                                                          : EM_TRIP_NONE;
}

/* ------------------------------------------------------------ the module -- */

/* A run is over, and its reason is written already. */
static void stop(em_t *m)
{
    m->run.on      = false;
    m->run.holding = false;
    m->torque_mnm  = 0;
}

static void go_off(em_t *m, em_off_t why)
{
    stop(m);
    m->mode       = EM_OFF;
    m->off_why    = why;
    m->speed_lost = false;
}

/* Spec M7: at once, and stopped until the next arm. */
static void trip(em_t *m, em_trip_t why)
{
    stop(m);
    m->trip       = why;
    m->speed_lost = false;
}

void em_init(em_t *m)
{
    memset(m, 0, sizeof *m);
    em_run_reset(&m->run);
}

em_arm_t em_arm(em_t *m, em_mode_t mode, int64_t now)
{
    const em_signals_t sig = m->sig;
    const bool busy = m->busy;
    const em_off_t off_why = m->off_why;    /* only the next Off changes it (M8.3) */

    if (mode != EM_DRY_RUN && mode != EM_UNTIL_PASSED)
    {
        return EM_REFUSED_MODE;
    }
    /*
     * Spec M2.3, for Until passed: a dry run does not wait for the bits. Only
     * on a fresh 0x63C: bits kept from an earlier drive say nothing, and the
     * module runs without them (M2.4).
     */
    if (mode == EM_UNTIL_PASSED && em_monitors_complete(&sig)
        && fresh(&sig.monitors_seen, now, EM_FRESH_US))
    {
        return EM_REFUSED_PASSED;
    }
    em_init(m);
    m->sig  = sig;
    m->off_why = off_why;
    m->busy = busy;
    m->mode = mode;
    return EM_ARMED;
}

void em_disarm(em_t *m)
{
    if (m->mode != EM_OFF)
    {
        go_off(m, EM_OFF_REQUEST);
    }
}

void em_bus_lost(em_t *m)
{
    if (m->mode != EM_OFF)
    {
        go_off(m, EM_OFF_BUS);
    }
}

void em_set_busy(em_t *m, bool busy)
{
    m->busy = busy;
    if (busy && m->run.on)
    {
        stop(m);
        m->run.wait = EM_WAIT_BUSY;
    }
}

bool em_sending(const em_t *m)
{
    return m->run.on && m->mode == EM_UNTIL_PASSED;
}

void em_intercept_trip(em_t *m, uint8_t reason)
{
    if (m->run.on)
    {
        trip(m, EM_TRIP_INTERCEPT);
        m->ic_reason = reason;
    }
}

static void run_begins(em_t *m, int64_t now)
{
    em_ctl_start(&m->ctl, m->sig.cmd.torque_mnm);
    m->over_n    = 0;
    m->astray    = false;
    m->run_since = now;
    m->sent_at   = now;
    m->band_i    = 0;
    m->band_out  = 0;
    memset(m->band, 0, sizeof m->band);
}

/*
 * What time and the signals' values decide, after every frame and on every
 * pass: a lost signal, a VCM fault, and the run's start and normal end.
 */
static void judge(em_t *m, bool at_cmd, int64_t now)
{
    const em_signals_t *s = &m->sig;
    const em_trip_t gone = lost(s, now);
    const bool fault = s->vcm_fault == EM_FAULT_ACTIVE;
    const em_view_t v = {
        .cmd        = s->cmd,
        .engine_rpm = s->engine_rpm,
        .road_rpm   = s->road_rpm,
        .speed_old  = !fresh(&s->speed_seen, now, EM_SPEED_FRESH_US),
        .signals_ok = gone == EM_TRIP_NONE && !fault,
        .busy       = m->busy,
    };

    /* Spec M7.4: the engine speed ended the run, and has not come back. */
    if (m->speed_lost)
    {
        if (!v.speed_old)
        {
            m->speed_lost = false;
        }
        else if (!fresh(&s->speed_seen, now, EM_FRESH_US))
        {
            trip(m, EM_TRIP_LOST_SPEED);
            return;
        }
    }
    if (m->run.on && fault)
    {
        trip(m, EM_TRIP_VCM_FAULT);
        return;
    }
    /*
     * A pass that comes late can find the speed over 0.5 s old with the run
     * still on. That is M7.4 too: ended and tripped in one.
     */
    if (m->run.on && gone != EM_TRIP_NONE)
    {
        trip(m, gone);
        return;
    }

    const bool was_on = m->run.on;

    if (em_run_update(&m->run, &v, at_cmd, now))
    {
        run_begins(m, now);
    }
    else if (was_on && !m->run.on)
    {
        m->torque_mnm = 0;
        m->speed_lost = m->run.last_end == EM_END_SPEED_OLD;
    }
}

/*
 * Spec M7.1: on the raw speed, before the controller sees it. Only in a run:
 * under load the VCM takes the engine this high by itself.
 */
static bool overspeed(em_t *m)
{
    m->over_n = (m->sig.engine_rpm >= EM_OVERSPEED_RPM)
                    ? (uint8_t)(m->over_n + 1) : 0;
    return m->over_n >= EM_OVERSPEED_FRAMES;
}

/* Spec M7: 0x471 against the last command, on each 0x471. */
static bool not_following(em_t *m, int64_t now)
{
    const int32_t off = m->sig.gen_mnm - m->torque_mnm;

    if (off <= EM_FOLLOW_TOL_MNM && off >= -EM_FOLLOW_TOL_MNM)
    {
        m->astray = false;
        return false;
    }
    if (!m->astray)
    {
        m->astray       = true;
        m->astray_since = now;
    }
    return now - m->astray_since >= EM_FOLLOW_US;
}

/*
 * Spec M7: 3 s in total outside the band within any 20 s. One bit for each
 * answered frame, so the window is 2000 frames; a VCM frame that is missed
 * makes it a little longer than 20 s, never shorter.
 */
static bool out_of_band(em_t *m, int64_t now)
{
    if (now - m->run_since <= EM_BAND_GRACE_US)
    {
        return false;
    }
    const bool out = m->sig.engine_rpm < EM_TARGET_RPM - EM_BAND_RPM
                  || m->sig.engine_rpm > EM_TARGET_RPM + EM_BAND_RPM;
    uint8_t *b = &m->band[m->band_i / 8];
    const uint8_t bit = (uint8_t)(1u << (m->band_i % 8));

    m->band_out = (uint16_t)(m->band_out - ((*b & bit) ? 1 : 0) + (out ? 1 : 0));
    *b = (uint8_t)(out ? (*b | bit) : (*b & ~bit));
    m->band_i = (uint16_t)((m->band_i + 1) % EM_BAND_FRAMES);
    return m->band_out >= EM_BAND_OUT_US / EM_FRAME_US;
}

bool em_frame(em_t *m, uint32_t id, uint8_t dlc, const uint8_t *data,
              int64_t now, uint8_t answer[6])
{
    const got_t got = take(&m->sig, id, dlc, data, now);
    const bool sends = m->mode == EM_UNTIL_PASSED;

    if (m->mode == EM_OFF)
    {
        return false;
    }
    if (got == GOT_KEY_OFF)
    {
        go_off(m, EM_OFF_KEY);
        return false;
    }
    if (sends && got == GOT_MONITORS && em_monitors_complete(&m->sig))
    {
        go_off(m, EM_OFF_PASSED);
        return false;
    }
    if (m->trip != EM_TRIP_NONE)
    {
        return false;
    }

    if (m->run.on && got == GOT_SPEED && overspeed(m))
    {
        trip(m, EM_TRIP_OVERSPEED);
        return false;
    }
    /* Spec M2.7: a dry run's torque is not on the shaft. */
    if (m->run.on && sends && got == GOT_GEN && not_following(m, now))
    {
        trip(m, EM_TRIP_FOLLOW);
        return false;
    }
    judge(m, got == GOT_CMD, now);
    if (!m->run.on || got != GOT_CMD)
    {
        return false;
    }

    /* A VCM frame in a run. */
    if (sends)
    {
        if (out_of_band(m, now))
        {
            trip(m, EM_TRIP_BAND);
            return false;
        }
        m->running_us += now - m->sent_at;
        m->sent_at     = now;
        if (m->running_us >= EM_RUNNING_MAX_US)
        {
            go_off(m, EM_OFF_TIME);
            return false;
        }
    }
    m->torque_mnm = em_limit_mnm(em_ctl_want(&m->ctl, m->sig.engine_rpm),
                                 m->sig.engine_rpm);
    em_ctl_sent(&m->ctl, m->sig.engine_rpm, m->torque_mnm);
    if (sends)
    {
        em_answer_build(data, m->torque_mnm, answer);
    }
    return sends;
}

void em_tick(em_t *m, int64_t now)
{
    if (m->mode != EM_OFF && m->trip == EM_TRIP_NONE)
    {
        judge(m, false, now);
    }
}
