/*
 * gi_engmon_module -- the engine monitor's adapter: gm_module.h's hooks on
 * gi_engmon.h's functions (spec 3.4; engine-monitor/SPEC.md).
 *
 * It keeps the rules of gen_inhibit_core.c: no platform header, no clock, no
 * allocation, no log.
 */
#include "gen_inhibit_core.h"

void gm_em_init(gi_state_t *st)
{
    em_init(&st->em);
}

em_arm_t gi_engmon_arm(gi_state_t *st, em_mode_t mode, bool new_bus,
                       int64_t now)
{
    const em_arm_t r = em_arm(&st->em, mode, now);

    if (r == EM_ARMED && new_bus)
    {
        /* gi_set_mode()'s part for the link, with nothing of gi_inh_arm(). */
        gi_ic_arm(&st->ic);
        gi_ic_err_reseed(&st->ic);
        st->other_frames  = 0;
        st->rx_errors     = 0;
        st->self_off      = GI_SELF_OFF_NONE;
    }
    return r;
}

/* Another module answers the VCM, so this one waits (M8.6). */
static bool others_answer(const gi_state_t *st)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].answering != gm_em_answering && GM_LIST[i].answering(st))
        {
            return true;
        }
    }
    return false;
}

/*
 * What became of an answer of the module's. A trip about it goes to the module
 * whose answer it was (engine monitor spec M7, last row). With no run on, the
 * module takes no notice of it (em_intercept_trip()).
 */
void gm_em_sent(gi_state_t *st, const gm_sent_t *r, int64_t now,
                gi_events_t *ev)
{
    (void)now;
    (void)ev;
    if (r->trip != GI_ABORT_NONE)
    {
        em_intercept_trip(&st->em, (uint8_t)r->trip);
    }
}

/*
 * The module's part of a pass: what only time can end, and trips 2 and 6 while
 * a run is on. The shared part has recorded the error history before this.
 *
 * em_tick() first: a 0x051 that stopped reads `lost_051`, the module's own row
 * of M7, and not the intercept's link loss, which has the same 0.5 s.
 */
void gm_em_tick(gi_state_t *st, int64_t now)
{
    if (st->em.mode == EM_OFF)
    {
        return;
    }
    em_set_busy(&st->em, others_answer(st));
    em_tick(&st->em, now);
    if (st->em.run.on)
    {
        gi_abort_t why = gi_ic_link_trip(&st->sig, &st->cfg, now);
        if (why == GI_ABORT_NONE)
        {
            why = gi_ic_error_trip(&st->ic, &st->cfg, now);
        }
        if (why != GI_ABORT_NONE)
        {
            em_intercept_trip(&st->em, (uint8_t)why);
        }
    }
}

/*
 * The module's part of a received frame, in every mode of the inhibit, so its
 * signals have a history when it is armed. It comes after every module has read
 * the frame, so it knows whether the inhibit still answers.
 *
 * For a 0x051 in a run, the trips of the intercept that a frame can show come
 * before the answer: trip 8, a frame too short to answer, and trip 6, so a run
 * that starts into a recent error burst sends nothing (spec 7, "Checked before
 * going live"). Both apply in a dry run too (M2.7).
 */
void gm_em_decide(gi_state_t *st, const gm_rx_t *rx, gi_emit_t *out,
                  gi_events_t *ev)
{
    uint8_t answer[6];

    (void)ev;
    em_set_busy(&st->em, others_answer(st));
    const bool answers = em_frame(&st->em, rx->id, rx->dlc, rx->data, rx->t_us,
                                  answer);

    if (rx->id != GI_VCM_ID || !st->em.run.on)
    {
        return;
    }
    const gi_abort_t why = (rx->dlc < 6)
                           ? GI_ABORT_SHORT_VCM_FRAME
                           : gi_ic_error_trip(&st->ic, &st->cfg, rx->t_us);
    if (why != GI_ABORT_NONE)
    {
        em_intercept_trip(&st->em, (uint8_t)why);
    }
    else if (answers)
    {
        (void)gi_ic_answer_bytes(&st->ic, answer, rx->t_us, out);
    }
}

void gm_em_bus_lost(gi_state_t *st, gi_self_off_t why)
{
    (void)why;
    em_bus_lost(&st->em);
}

/* An arm brings the bus up in normal mode, in a dry run too (M8.4). */
gm_port_mode_t gm_em_port_mode(const gi_state_t *st, uint8_t port)
{
    return (port == GM_PORT_VEHICLE && st->em.mode != EM_OFF) ? GM_PORT_NORMAL
                                                              : GM_PORT_OFF;
}

bool gm_em_answering(const gi_state_t *st)
{
    return st->em.run.on;
}

bool gm_em_sending(const gi_state_t *st, int64_t now)
{
    (void)now;
    return em_sending(&st->em);
}

/* While it is armed, as for the inhibit (spec 7 trip 6). */
bool gm_em_records_errors(const gi_state_t *st)
{
    return st->em.mode != EM_OFF;
}

/* M8.5: no update and no other flash write while it is armed. */
bool gm_em_refuses(const gi_state_t *st, gm_act_t act)
{
    return act != GM_ACT_RESTART && st->em.mode != EM_OFF;
}

/* M8.2: the object `engine_monitor`. */
int gm_em_status_json(const gi_state_t *st, int64_t now, char *buf,
                      size_t buflen)
{
    return em_json(&st->em, gi_abort_name((gi_abort_t)st->em.ic_reason), now,
                   buf, buflen);
}
