/*
 * gi_engmon_page -- the engine monitor module's status, spec M8.2: the object
 * `engine_monitor` in GET /gen_inhibit. See gi_engmon.h.
 *
 * The names are a published interface: a new one needs the user's approval.
 * A field with nothing to say is an empty string, as the page's other reasons
 * are (spec 11).
 */
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>

#include "gi_engmon.h"

static const char *mode_name(em_mode_t mode)
{
    switch (mode)
    {
    case EM_OFF:            return "off";
    case EM_DRY_RUN:        return "dry_run";
    case EM_UNTIL_PASSED:   return "until_passed";
    }
    return "?";
}

static const char *off_name(em_off_t why)
{
    switch (why)
    {
    case EM_OFF_BOOT:       return "boot";
    case EM_OFF_REQUEST:    return "request";
    case EM_OFF_KEY:        return "key_off";
    case EM_OFF_PASSED:     return "passed";
    case EM_OFF_TIME:       return "time_limit";
    case EM_OFF_BUS:        return "bus_lost";
    }
    return "?";
}

static const char *wait_name(em_wait_t wait)
{
    switch (wait)
    {
    case EM_WAIT_NONE:          return "";
    case EM_WAIT_SIGNALS:       return "signals";
    case EM_WAIT_VCM_IDLE:      return "vcm_idle";
    case EM_WAIT_ENGINE_SPEED:  return "engine_speed";
    case EM_WAIT_ROAD_SPEED:    return "road_speed";
    case EM_WAIT_HOLD:          return "hold";
    case EM_WAIT_BUSY:          return "intercept_busy";
    }
    return "?";
}

static const char *end_name(em_end_t why)
{
    switch (why)
    {
    case EM_END_NONE:       return "";
    case EM_END_SPEED_OLD:  return "speed_old";
    case EM_END_VCM:        return "vcm";
    case EM_END_ROAD_SPEED: return "road_speed";
    }
    return "?";
}

static const char *trip_name(em_trip_t why)
{
    switch (why)
    {
    case EM_TRIP_NONE:          return "";
    case EM_TRIP_OVERSPEED:     return "overspeed";
    case EM_TRIP_BAND:          return "out_of_band";
    case EM_TRIP_FOLLOW:        return "not_following";
    case EM_TRIP_VCM_FAULT:     return "vcm_fault";
    case EM_TRIP_LOST_CMD:      return "lost_051";
    case EM_TRIP_LOST_SPEED:    return "lost_054";
    case EM_TRIP_LOST_GEN:      return "lost_471";
    case EM_TRIP_LOST_ROAD:     return "lost_5a2";
    case EM_TRIP_LOST_FAULT:    return "lost_617";
    case EM_TRIP_INTERCEPT:     return "intercept";
    }
    return "?";
}

em_wait_t em_shown_wait(const em_t *m)
{
    const bool starting = m->mode != EM_OFF && m->trip == EM_TRIP_NONE && !m->run.on;
    return starting ? m->run.wait : EM_WAIT_NONE;
}

bool em_monitors_live(const em_signals_t *sig, int64_t now)
{
    return !sig->status_frozen && sig->monitors_seen.have
           && now - sig->monitors_seen.at <= EM_FRESH_US;
}

uint8_t em_monitors_done(const em_signals_t *sig)
{
    if (!sig->monitors_seen.have)
    {
        return EM_MONITORS_NOT_RECEIVED;
    }
    return (uint8_t)((sig->bit_b5 ? 1 : 0) + (sig->bit_b7 ? 1 : 0));
}

/* A torque in Nm, with the sign of one under 1 Nm kept. */
#define NM_FMT          "%s%d.%03d"
#define NM_ARGS(mnm)    ((mnm) < 0 ? "-" : ""), abs((int)(mnm)) / 1000, \
                        abs((int)(mnm)) % 1000

int em_json(const em_t *m, const char *ic_trip, int64_t now, char *buf,
            size_t buflen)
{
    const em_signals_t *s = &m->sig;
    static const char *const done[] = { "0", "1", "2", "null" };

    return snprintf(buf, buflen,
                    "\"engine_monitor\":{\"mode\":\"%s\",\"off_reason\":\"%s\","
                    "\"run\":%s,\"wait\":\"%s\",\"last_end\":\"%s\","
                    "\"trip\":\"%s\",\"trip_intercept\":\"%s\","
                    "\"engine_rpm\":%d,\"torque_nm\":" NM_FMT ","
                    "\"cap_nm\":" NM_FMT ",\"cap_zero_rpm\":%d,"
                    "\"running_ms\":%" PRId64 ",\"monitors_done\":%s,"
                    "\"monitors_live\":%s}",
                    mode_name(m->mode),
                    m->mode == EM_OFF ? off_name(m->off_why) : "",
                    m->run.on ? "true" : "false",
                    wait_name(em_shown_wait(m)),
                    end_name(m->run.last_end),
                    trip_name(m->trip),
                    m->trip == EM_TRIP_INTERCEPT ? ic_trip : "",
                    (int)s->engine_rpm, NM_ARGS(m->torque_mnm),
                    NM_ARGS(em_cap_mnm(s->engine_rpm)), EM_CAP_ZERO_RPM,
                    m->running_us / 1000, done[em_monitors_done(s)],
                    em_monitors_live(s, now) ? "true" : "false");
}
