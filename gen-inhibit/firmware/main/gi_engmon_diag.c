/*
 * gi_engmon_diag -- the engine monitor's two diag frames, 0x7FA and 0x7FB (engine
 * monitor spec M8.3; diag/engmon_diag_schema.md is the source of truth).
 *
 * The layout is gi_engmon_diag_table.c, generated from vtrux-engmon-diag.dbc
 * (shared/diag D3). It is a table of its own, so the inhibit's frames and an image
 * without the module do not change with it. Each value goes in through one of the
 * table's fit checks (shared/diag D6), so none can overflow its signal.
 */
#include "gen_inhibit_core.h"
#include "gi_engmon_diag_table.h"

/* The names of the lists are the schema's: their last values. */
_Static_assert(EM_UNTIL_PASSED == 2 && EM_WAIT_BUSY == 6 && EM_OFF_BUS == 5
               && EM_END_ROAD_SPEED == 3 && EM_TRIP_INTERCEPT == 10,
               "a list of gi_engmon.h changed: engmon_diag_schema.md must change with it");

/* The torques' offsets and scales (0x7FB), in mNm. */
#define TORQUE_OFFSET_MNM   1000000
#define CAP_OFFSET_MNM      40000
#define CAP_COUNT_MNM       500
#define CAP_ZERO_COUNT_RPM  10

static void status_frame(const em_t *m, int64_t now, int64_t *raw)
{
    em_dbc_FIT_CONST(raw, ENGMON_Status, em_schema_ver, em_dbc_SCHEMA_VERSION);
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_mode, (uint32_t)m->mode);
    em_dbc_FIT_BIT(raw, ENGMON_Status, em_run, m->run.on);
    em_dbc_FIT_BIT(raw, ENGMON_Status, em_monitors_live, em_monitors_live(&m->sig, now));
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_monitors_done, em_monitors_done(&m->sig));
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_wait, (uint32_t)em_shown_wait(m));
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_off_reason, (uint32_t)m->off_why);
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_last_end, (uint32_t)m->run.last_end);
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_trip, (uint32_t)m->trip);
    em_dbc_FIT_CAP(raw, ENGMON_Status, em_trip_intercept,
                   (uint32_t)(m->trip == EM_TRIP_INTERCEPT ? m->ic_reason : 0));
}

/* No value below its signal's 0 goes in: a cast of one would read as the largest. */
static uint32_t from_zero(int64_t v)
{
    return v > 0 ? (uint32_t)v : 0;
}

static void values_frame(const em_t *m, int64_t *raw)
{
    const int32_t cap = em_cap_mnm(m->sig.engine_rpm);

    em_dbc_FIT_CAP(raw, ENGMON_Values, em_engine_rpm, from_zero(m->sig.engine_rpm));
    em_dbc_FIT_CAP(raw, ENGMON_Values, em_torque,
                   from_zero((m->torque_mnm + TORQUE_OFFSET_MNM) / EM_COUNT_MNM));
    /* Rounded down: the cap is never under -20 Nm, so this divides no negative. */
    em_dbc_FIT_CAP(raw, ENGMON_Values, em_cap,
                   from_zero((cap + CAP_OFFSET_MNM) / CAP_COUNT_MNM));
    em_dbc_FIT_CONST(raw, ENGMON_Values, em_cap_zero_rpm,
                     EM_CAP_ZERO_RPM / CAP_ZERO_COUNT_RPM);
    em_dbc_FIT_CAP(raw, ENGMON_Values, em_running, from_zero(m->running_us / 1000000));
}

/* The caller has cleared f and set its class. */
void gm_em_diag_page(const gi_state_t *st, const gi_bus_t *bus, int64_t now,
                     uint8_t n, gi_frame_t *f)
{
    const diag_message_t *msg = &em_dbc_messages[n];

    (void)bus;
    f->id = msg->id;
    f->dlc = msg->dlc;
    if (n == em_dbc_ENGMON_Status)
    {
        int64_t raw[em_dbc_ENGMON_Status__N];
        status_frame(&st->em, now, raw);
        (void)diag_pack_message(msg, raw, f->data, NULL);   /* the report is the tests' */
    }
    else
    {
        int64_t raw[em_dbc_ENGMON_Values__N];
        values_frame(&st->em, raw);
        (void)diag_pack_message(msg, raw, f->data, NULL);
    }
}

_Static_assert(GM_EM_DIAG_PAGES == em_dbc_MESSAGE_COUNT, "a page for each frame of the table");
