/*
 * The engine monitor module (firmware/main/gi_engmon.c) as a shared library, for
 * engmon_sim.py. The simulation gives it frames and passes, and reads its state through
 * eh_look(), so Python needs no picture of em_t. Nothing here judges or changes anything.
 *
 * Gen-inhibit tester, 2026-12-29 (engine-monitor SPEC M9.1).
 */
#include "gi_engmon.h"

#include <stddef.h>

typedef struct
{
    int64_t running_us;
    int32_t mode, off_why, trip, ic_reason;
    int32_t run_on, wait, last_end;
    int32_t torque_mnm;
    int32_t frozen, complete;
} eh_view_t;

size_t eh_size(void);
void eh_init(em_t *m);
int32_t eh_arm(em_t *m, int32_t mode, int64_t now);
void eh_disarm(em_t *m);
int32_t eh_frame(em_t *m, uint32_t id, uint8_t dlc, const uint8_t *data, int64_t now, uint8_t *answer);
void eh_tick(em_t *m, int64_t now);
void eh_intercept_trip(em_t *m, uint8_t reason);
void eh_look(const em_t *m, eh_view_t *v);

size_t eh_size(void)
{
    return sizeof(em_t);
}

void eh_init(em_t *m)
{
    em_init(m);
}

int32_t eh_arm(em_t *m, int32_t mode, int64_t now)
{
    return (int32_t)em_arm(m, (em_mode_t)mode, now);
}

void eh_disarm(em_t *m)
{
    em_disarm(m);
}

int32_t eh_frame(em_t *m, uint32_t id, uint8_t dlc, const uint8_t *data, int64_t now, uint8_t *answer)
{
    return em_frame(m, id, dlc, data, now, answer) ? 1 : 0;
}

void eh_tick(em_t *m, int64_t now)
{
    em_tick(m, now);
}

void eh_intercept_trip(em_t *m, uint8_t reason)
{
    em_intercept_trip(m, reason);
}

void eh_look(const em_t *m, eh_view_t *v)
{
    v->running_us = m->running_us;
    v->mode = (int32_t)m->mode;
    v->off_why = (int32_t)m->off_why;
    v->trip = (int32_t)m->trip;
    v->ic_reason = m->ic_reason;
    v->run_on = m->run.on ? 1 : 0;
    v->wait = (int32_t)m->run.wait;
    v->last_end = (int32_t)m->run.last_end;
    v->torque_mnm = m->torque_mnm;
    v->frozen = m->sig.status_frozen ? 1 : 0;
    v->complete = em_monitors_complete(&m->sig) ? 1 : 0;
}
