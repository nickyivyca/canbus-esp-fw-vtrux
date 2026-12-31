/*
 * gen_inhibit_core -- the decision logic. See gen_inhibit_core.h for the
 * rules this file obeys and for why it exists at all.
 *
 * Nothing in here may include a platform header, read a clock, allocate, or
 * log. If a change needs one of those, it belongs in gen_inhibit.c.
 *
 * This file is a behaviour-preserving extraction from gen_inhibit.c as it
 * stood on 2026-09-19. Where a comment explains WHY a rule is the way it is,
 * it has been carried across verbatim in substance -- those justifications
 * are the record of what was measured on the truck, and losing them in a
 * refactor would be the expensive part.
 */
#include "gen_inhibit_core.h"
#include "gi_diag_table.h"      /* generated from the DBC (shared/diag D3) */

#include <string.h>

/* ---------------------------------------------------------------- config -- */

void gi_config_defaults(gi_config_t *c)
{
    memset(c, 0, sizeof(*c));

    /*
     * 21 %, deliberately a full percentage point above the truck's own 20.0 %
     * trigger, so we get out of the way BEFORE the VCM asks for the engine
     * rather than at the same instant. The cost is giving up inhibiting in
     * the 20-21 % band; the benefit is that there is no window in which we
     * are blocking a start the pack genuinely needs. Spec section 6.2:
     * isolating entries into charge-sustain across the whole corpus leaves
     * two events, firing at 20.02 % and 20.23 %, so the truck defends a
     * 20.0 % floor.
     */
    c->soc_min_raw = 21 * 100;

    /*
     * 0x411 reads 0 for the first samples at startup before it is valid. A
     * raw 0 is treated as "not yet valid", never as 0 %, and the
     * sub-threshold condition must persist this many valid samples before it
     * latches -- so a transient 0->real-value at boot cannot false-trip.
     */
    c->soc_debounce = 5;

    /*
     * Spec 6.2's BMS wake guard (user, 2026-12-08, Q41): a 0x411 counts only
     * from 1.5 s after the BMS wakes. The wrong wake reading lasts about 1 s;
     * the first counting reading comes about 1.3 s after key-on, so going
     * live moves by at most about 0.3 s, and the earliest engine request in
     * the corpus came 5.74 s after the first close (VALIDATION 6.2).
     */
    c->soc_wake_guard_us = 1500000;

    /*
     * Spec 6.6 (user, 2026-12-15, Q96): 0x5A0 B5 at 90 or more releases, at
     * one reading. At 101 the VCM stops asking for the engine until a sleep;
     * 90 leaves it 11 starts, and the longest natural run in the logs is 5
     * (VALIDATION 6.6).
     */
    c->fail_count_release = 90;

    /*
     * 300 rpm sustained for 0.3 s, from the laptop tool's --start-abort-rpm.
     * The debounce is not optional: a momentary crank blip is exactly what a
     * WORKING inhibit produces, and aborting on it would end the run the
     * inhibit just won.
     */
    c->start_abort_rpm = 300;
    c->rpm_debounce_us = 300000;

    /*
     * Freshness, not last-known values: a silent bus otherwise answers every
     * question you ask it. 0.5 s matches the reference tool's gene_alive().
     */
    c->fresh_us = 500000;
    c->fault_fresh_us = 1000000;    /* 0x617 only; spec 7 "Freshness" */
    c->failcount_fresh_us = 1000000; /* 0x5A0 only; spec 7 "Freshness", Q98 */

    /*
     * Error frames are rate-based, never first-strike. Aborting on the first
     * one ended three consecutive armed runs. The running-generator regime
     * produces 0.07-0.21/s and bursts to 4 in any 10 s; a background measured
     * engine-off reads ~0/s and is useless for calibration. 10 in 10 s keeps
     * 2.5x headroom over the worst observed burst, while a genuine same-ID
     * collision at 100 Hz would blow past it inside a second.
     *
     * 200, not 10, since 2026-12-13 (user, Q95): no routine burst on the
     * truck may trip it, even when the device is not live. The truck nights
     * showed bursts that 10 in 10 s tripped (VALIDATION 7). The basis above
     * is the one 10 was set on.
     */
    c->err_window_us = 10000000LL;
    c->err_min_trip  = 200;

    /*
     * 240 ms, not 300 (user, 2026-09-29). Section 10's rule is 1.2 s per full
     * rotation, so the per-page period is 1.2 s / GI_DIAG_PAGES -- five pages at
     * the old 300 ms took 1.5 s, and the measured cost of that was abort_reason
     * coverage: a reason that clears before 0x7F8's turn never reaches the wire.
     * A sixth page means 200 ms.
     */
    c->diag_period_ms = 240;

    /*
     * A run of hard receive errors means the driver is gone underneath us --
     * for example another subsystem called can_disable(). Disarm rather than
     * keep retrying, so the device parks itself in a safe, answerable state
     * instead of needing a power cycle.
     */
    c->max_rx_errors = 20;

    c->build_id   = 0;
    c->autoarm_configured = false;
}

/* ----------------------------------------------------------- reason names -- */

/*
 * LOAD-BEARING STRINGS. These are what /gen_inhibit reports as "arm_block"
 * and "abort_reason", so anything that greps them is coupled to this table.
 * See the warning in the header before changing one.
 */
const char *gi_block_name(gi_block_t b)
{
    switch (b)
    {
    case GI_BLOCK_NONE:                return "";
    case GI_BLOCK_NOT_ARMED:           return "not armed";
    case GI_BLOCK_GATE_NOT_EVALUATED:  return "gate not yet evaluated";
    case GI_BLOCK_NO_FRESH_CMD:        return "no fresh 0x051";
    case GI_BLOCK_VCM_FAULT:           return "VCM fault active";
    case GI_BLOCK_GEN_RUNNING:         return "generator running";
    case GI_BLOCK_VCM_REQ_ENGINE:      return "VCM requesting engine";
    case GI_BLOCK_VCM_TORQUE:          return "VCM commanding torque";
    case GI_BLOCK_SHUTDOWN_CMD:        return "VCM commanding 0x10";
    case GI_BLOCK_NO_SOC_VALID:        return "SoC not yet valid (contactors)";
    case GI_BLOCK_CONTACTORS_OPEN:     return "main contactors not closed";
    case GI_BLOCK_NO_FRESH_FAULT:      return "no fresh 0x617";
    case GI_BLOCK_NO_FRESH_SHIFT:      return "no fresh 0x639";
    case GI_BLOCK_DISABLED:            return "latched disable";
    case GI_BLOCK_ABORTED:             return "latched abort (key-on clears)";
    case GI_BLOCK_RX_NOT_DRAINED:      return "receive queue not drained";
    case GI_BLOCK_SOC_LOW:             return "SoC below 21 %";
    case GI_BLOCK_BOOT_WRITES:         return "boot flash writes pending";
    case GI_BLOCK_NO_FRESH_FAILCOUNT:  return "no fresh 0x5A0";
    case GI_BLOCK_FAIL_COUNT_HIGH:     return "failed-start count 90 or more";
    }
    return "?";
}

const char *gi_abort_name(gi_abort_t a)
{
    switch (a)
    {
    case GI_ABORT_NONE:            return "";
    case GI_ABORT_TX_FAILED:       return "transmit failed";
    case GI_ABORT_SKIPS:           return "3 inhibit frames skipped within 1 s";
    case GI_ABORT_VCM_FAULT:       return "0x617 B7 = 0xCA (VCM fault active)";
    case GI_ABORT_BUS_LOST:        return "bus lost -- no 0x051 (latched; CAN link down)";
    case GI_ABORT_INVERTER_LOST:   return "0x471 stopped while 0x051 still live -- inverter lost";
    case GI_ABORT_ENGINE_TURNING:  return "engine turning while armed -- the inhibit did not hold";
    case GI_ABORT_ERROR_RATE:      return "error-frame rate exceeded";
    case GI_ABORT_STALE_SOC:       return "0x411 went stale while live -- BMS lost";
    case GI_ABORT_STALE_CONTACTOR: return "0x440 went stale while live -- BMS lost";
    case GI_ABORT_STALE_FAULT:     return "0x617 went stale while live -- VCM fault flag lost";
    case GI_ABORT_STALE_SHIFT:     return "0x639 went stale while live -- shift position lost";
    case GI_ABORT_STALE_RPM:       return "0x054 stopped while live -- generator speed lost";
    case GI_ABORT_SHORT_VCM_FRAME: return "0x051 arrived with DLC < 6 -- cannot build a reply";
    case GI_ABORT_TX_NOT_QUEUED:   return "inhibit frame could not be queued";
    case GI_ABORT_TX_LATE:         return "inhibit frame still unsent when the VCM's next 0x051 arrived";
    case GI_ABORT_STALE_FAILCOUNT: return "0x5A0 went stale while live -- failed-start count lost";
    }
    return "?";
}

const char *gi_self_off_name(gi_self_off_t r)
{
    switch (r)
    {
    case GI_SELF_OFF_NONE:      return "";
    case GI_SELF_OFF_RX_ERRORS: return "receive errors -- driver gone (spec 7)";
    case GI_SELF_OFF_QUIESCE:   return "forced quiesce -- another task took the bus (spec 8)";
    }
    return "?";
}

const char *gi_disable_name(gi_disable_t d)
{
    switch (d)
    {
    case GI_DISABLE_NONE:     return "";
    case GI_DISABLE_M_MODE:   return "m_mode";
    case GI_DISABLE_LOW_SOC:  return "low_soc";
    case GI_DISABLE_FAIL_COUNT: return "fail_count";
    }
    return "?";
}

const char *gi_event_name(gi_event_kind_t k)
{
    switch (k)
    {
    case GI_EV_NONE:                return "none";
    case GI_EV_DISABLED:            return "DISABLED";
    case GI_EV_SHUTDOWN_SUPPRESS:   return "SHUTDOWN_SUPPRESS";
    case GI_EV_INHIBIT_LIVE:        return "INHIBIT_LIVE";
    case GI_EV_ABORT:               return "ABORT";
    case GI_EV_TX_FAIL:             return "TX_FAIL";
    case GI_EV_SKIP:                return "SKIP";
    case GI_EV_RX_ERROR_DISARM:     return "RX_ERROR_DISARM";
    case GI_EV_MODE:                return "MODE";
    case GI_EV_KEY:                 return "KEY";
    case GI_EV_KEY_CLEAR:           return "KEY_CLEAR";
    case GI_EV_SOC_VALID:           return "SOC_VALID";
    }
    return "?";
}

/* -------------------------------------------------------------- plumbing -- */

void gi_ev_add(gi_events_t *ev, int64_t t, gi_event_kind_t k,
               int32_t a, int32_t b, int32_t c)
{
    if (ev == NULL)
    {
        return;
    }
    if (ev->n >= GI_EVENT_MAX)
    {
        ev->dropped++;
        return;
    }
    gi_event_t *e = &ev->e[ev->n++];
    e->t_us = t;
    e->kind = (uint8_t)k;
    e->a = a;
    e->b = b;
    e->c = c;
}

/* ------------------------------------------------------------ histograms -- */

const uint32_t gi_bucket_us[GI_NBUCKETS] = {
    50, 100, 200, 400, 800, 1600, 3200, 6400, 12800, 0xFFFFFFFFu
};

void gi_hist_reset(gi_hist_t *h)
{
    memset(h, 0, sizeof(*h));
    h->min_us = 0xFFFFFFFFu;
}

void gi_hist_add(gi_hist_t *h, uint32_t us)
{
    h->count++;
    h->sum_us += us;
    if (us < h->min_us) h->min_us = us;
    if (us > h->max_us) h->max_us = us;
    for (int i = 0; i < GI_NBUCKETS; i++)
    {
        if (us < gi_bucket_us[i])
        {
            h->buckets[i]++;
            return;
        }
    }
}

/* ----------------------------------------- the public tests and switches -- */

bool gi_key_on(const gi_state_t *st, int64_t now)
{
    return gi_sig_key_on(&st->sig, now, (int64_t)st->cfg.fresh_us);
}

bool gi_fresh_w(const gi_state_t *st, bool have, int64_t stamp, int64_t now,
                int64_t window_us)
{
    (void)st;
    return gi_sig_fresh(have, stamp, now, window_us);
}

bool gi_fresh(const gi_state_t *st, bool have, int64_t stamp, int64_t now)
{
    return gi_sig_fresh(have, stamp, now, (int64_t)st->cfg.fresh_us);
}

#if GI_FORCE_INHIBIT
int gi_set_force_inhibit(gi_state_t *st, bool on)
{
    st->inh.force_inhibit = on;     /* spec 6.5; see the header */
    return 0;
}
#endif

int gi_set_hold(gi_state_t *st, bool on)
{
    st->inh.hold = on;              /* spec 6.7; see the header */
    return 0;
}

/* ------------------------------------------------------------ lifecycle -- */

void gi_reset_stats(gi_state_t *st)
{
    gi_ic_arm(&st->ic);
    st->other_frames = 0;
    st->rx_errors = 0;
    /* A new arm answers the question; the reason described the previous OFF. */
    st->self_off     = GI_SELF_OFF_NONE;
    gi_inh_arm(&st->inh);
}

void gi_init(gi_state_t *st, const gi_config_t *cfg)
{
    memset(st, 0, sizeof(*st));
    if (cfg != NULL)
    {
        st->cfg = *cfg;
    }
    else
    {
        gi_config_defaults(&st->cfg);
    }

    /*
     * Spec 7 trip 6: the error history is a fixed ring of GI_ERR_RING slots,
     * so a threshold above that could never be reached and the trip would
     * silently never fire -- the failure mode the 2026-10-08 ruling exists to
     * remove. Clamp instead, so an over-large config trips at GI_ERR_RING
     * rather than at infinity. The build check in test/build_checks compares
     * the configured value against the spec's 10, which is what catches the
     * mis-configuration itself; this only bounds the damage.
     */
    if (st->cfg.err_min_trip > GI_ERR_RING)
    {
        st->cfg.err_min_trip = GI_ERR_RING;
    }

    st->mode = GI_OFF;
    st->offset_us = 500;
    gi_sig_init(&st->sig);
    gi_reset_stats(st);
    for (int i = 0; i < GM_N; i++)
    {
        GM_LIST[i].init(st);
    }
}

void gi_set_mode(gi_state_t *st, gi_mode_t mode, uint32_t offset_us,
                 int64_t now, gi_events_t *ev)
{
    st->offset_us = offset_us;
    /*
     * Reset only when arming. Clearing on disarm too meant a client that did
     * the obvious thing -- stop, then read the results -- got zeros back,
     * which is indistinguishable from "the device received nothing".
     * Statistics now survive the disarm and live until the next arm.
     */
    if (mode != GI_OFF)
    {
        gi_reset_stats(st);

        /*
         * SPEC 7 TRIP 6: RE-SEED THE BASELINE ON EVERY ARM. The baseline is
         * err_last, the controller's cumulative error count at the last armed
         * read; the HISTORY is the err_at ring. The spec ties only the
         * history's lifetime to the key cycle, and this does not touch it.
         *
         * WHY IT HAS TO BE HERE. bus_error_count is cumulative SINCE THE
         * DRIVER WAS INSTALLED, and arming from OFF reinstalls the driver, so
         * the count restarts at 0 while err_last still holds the previous
         * arm's value. `count - err_last` is unsigned (gi_ic_err_history_tick()),
         * so it WRAPS to about four billion, the clamp turns that into a full
         * ring, and every entry is stamped at this instant -- a burst of
         * exactly err_min_trip with zero width and zero age, which is the most
         * trippable value the window test can be given. One error frame in the
         * previous armed arm was enough.
         *
         * gi_tick()'s unarmed branch already tries to do this, and its comment
         * states the hazard precisely. It cannot work: gi_tick() has one call
         * site and the worker's OFF branch returns before reaching it, so the
         * drop never ran in mode 0 -- the one state it was written for. Found
         * 2026-10-10 from the tester's trip6_rearm_check arms; reviewer ruled
         * it a defect against spec 7 as written, not a spec change. That
         * branch is kept: it is correct for OBSERVE and RESPOND, which do
         * reach gi_tick.
         *
         * HERE RATHER THAN IN THE OFF BRANCH because this runs synchronously
         * with the mode POST, before the worker can take an armed tick, so no
         * loop structure can skip it -- which is the mistake being fixed.
         * gi_notify_off() clears have_prev_051 for the identical reason one
         * field over, and that is the shape to copy.
         */
        gi_ic_err_reseed(&st->ic);
    }
    /*
     * With another module armed the worker stays on the bus and does not come
     * to gi_notify_off(), so the inhibit's live state ends here. The
     * intercept's part of gi_notify_off() does not apply: that module still
     * uses it. An image with one module has no such case.
     */
    else if (GM_N > 1)
    {
        gi_inh_off(&st->inh);
    }
    st->mode = mode;
    gi_ev_add(ev, now, GI_EV_MODE, (int32_t)mode, (int32_t)offset_us, 0);
}

void gi_notify_off(gi_state_t *st)
{
    gi_inh_off(&st->inh);
    gi_ic_off(&st->ic);
}

/* ------------------------------------------------------------- interlocks -- */

/*
 * A trip the intercept layer has detected (2, 6, 7 or 8), or GI_ABORT_NONE.
 * That layer keeps no latch and no reason: the module it answers for latches.
 * A trip reported while that latch is set raises its event and leaves the
 * first trip's reason (spec 7; gi_inh_abort()).
 */
static void report_trip(gi_state_t *st, gi_abort_t why, int64_t now,
                        gi_events_t *ev)
{
    if (why != GI_ABORT_NONE)
    {
        gi_inh_abort(&st->inh, why, now, ev);
    }
}

/*
 * Spec 7: the trips that end a live run. Called every loop, not only on an
 * 0x051, so a bus that goes quiet is caught by the receive timeout.
 *
 * The order decides which reason is reported when several hold at once, and
 * that is why the two layers' trips are interleaved: 1, 2, 5, 3, 4, 6.
 */
static void interlock_runtime(gi_state_t *st, int64_t now, gi_events_t *ev)
{
    if (gi_inh_fault_trip(&st->inh, &st->sig, now, ev))
    {
        return;
    }
    const gi_abort_t why = gi_ic_link_trip(&st->sig, &st->cfg, now);
    if (why != GI_ABORT_NONE)
    {
        report_trip(st, why, now, ev);
        return;
    }
    if (gi_inh_trips(&st->inh, &st->sig, &st->cfg, now, ev))
    {
        return;
    }
    report_trip(st, gi_ic_error_trip(&st->ic, &st->cfg, now), now, ev);
}

/* Spec 7 condition 10: the boot's flash writes are done. */
static bool boot_writes_done(const gi_state_t *st)
{
    return !st->boot_writes_pending;
}

/*
 * Spec 7 condition 9: nothing waits in the receive queue.
 *
 * bus == NULL means the platform told us nothing this tick, which is not
 * evidence of a backlog, so it reads as drained -- the same reading as a
 * caller that does not fill the field.
 */
static bool rx_drained(const gi_bus_t *bus)
{
    return bus == NULL || bus->rx_waiting == 0;
}

void gi_err_view(const gi_state_t *st, int64_t now, gi_err_view_t *out)
{
    gi_ic_err_view(&st->ic, &st->cfg, now, out);
}


/* ------------------------------------------------------------------ diag -- */

/*
 * THE FRAMES ARE PACKED THROUGH shared/diag (port step 4, stage (b)): the
 * layout is gi_diag_table.c, generated from gen-inhibit/diag/vtrux-wican-diag.dbc,
 * and nothing here knows a byte position. Each builder fills one raw value
 * per signal and hands them to diag_pack_message().
 *
 * NO VALUE CAN OVERFLOW ITS SIGNAL (spec 10). Every field goes in through one
 * of the GI_PUT macros below, each of which is checked at compile time
 * against the table's width for that signal:
 *   GI_PUT       the expression's type fits: unsigned, and no wider than the
 *                signal;
 *   GI_PUT_CAP   the core caps it at the signal's maximum;
 *   GI_PUT_ENUM  an enum whose last value, named at the call, fits;
 *   GI_PUT_CONST a constant that fits.
 * The packer's misfit report is the tests' (spec 12.3 item 2): the device does
 * nothing with it, and a field that did not fit would go out as 0.
 *
 * Every gen-inhibit diag signal is unsigned, and each macro checks that too.
 */
#define GI_SIG(M, S)        gi_dbc_##M##__##S
#define GI_SIG_BITS(M, S)   gi_dbc_##M##__##S##__BITS
#define GI_SIG_MAX(M, S)    (GI_SIG_BITS(M, S) >= 63 ? INT64_MAX \
                             : (int64_t)((UINT64_C(1) << GI_SIG_BITS(M, S)) - 1))
#define GI_IS_UNSIGNED(e)   ((__typeof__(e))-1 > 0)
#define GI_SIG_UNSIGNED(M, S) \
    _Static_assert(!gi_dbc_##M##__##S##__SIGNED, #M "." #S " is signed: the GI_PUT macros take unsigned signals")

#define GI_PUT(v, M, S, e) do {                                                \
        GI_SIG_UNSIGNED(M, S);                                                 \
        _Static_assert(GI_IS_UNSIGNED(e) && sizeof(e) * 8 <= GI_SIG_BITS(M, S),\
                       #M "." #S ": the type of " #e " could exceed the signal "\
                       "-- cap it (spec 10)");                                 \
        (v)[GI_SIG(M, S)] = (int64_t)(e);                                      \
    } while (0)

#define GI_PUT_CAP(v, M, S, e) do {                                            \
        GI_SIG_UNSIGNED(M, S);                                                 \
        _Static_assert(GI_IS_UNSIGNED(e), #M "." #S ": " #e " is signed");     \
        (v)[GI_SIG(M, S)] = (uint64_t)(e) > (uint64_t)GI_SIG_MAX(M, S)         \
                          ? GI_SIG_MAX(M, S) : (int64_t)(e);                   \
    } while (0)

#define GI_PUT_ENUM(v, M, S, e, last) do {                                     \
        GI_SIG_UNSIGNED(M, S);                                                 \
        _Static_assert((last) >= 0 && (last) <= GI_SIG_MAX(M, S),              \
                       #M "." #S ": " #last " exceeds the signal");            \
        (v)[GI_SIG(M, S)] = (int64_t)(e);                                      \
    } while (0)

#define GI_PUT_CONST(v, M, S, c) do {                                          \
        GI_SIG_UNSIGNED(M, S);                                                 \
        _Static_assert((c) >= 0 && (c) <= GI_SIG_MAX(M, S),                    \
                       #M "." #S ": " #c " exceeds the signal");               \
        (v)[GI_SIG(M, S)] = (int64_t)(c);                                      \
    } while (0)

/* The table's ids are the ones the rest of the firmware names. */
_Static_assert(gi_dbc_WICAN_Probe__ID         == GI_PROBE_ID,         "0x7F0 drift");
_Static_assert(gi_dbc_WICAN_Diag_Status__ID   == GI_DIAG_ID_STATUS,   "0x7F1 drift");
_Static_assert(gi_dbc_WICAN_Diag_Counters__ID == GI_DIAG_ID_COUNTERS, "0x7F2 drift");
_Static_assert(gi_dbc_WICAN_Diag_Build__ID    == GI_DIAG_ID_BUILD,    "0x7F3 drift");
_Static_assert(gi_dbc_WICAN_Diag_Status2__ID  == GI_DIAG_ID_STATUS2,  "0x7F8 drift");
_Static_assert(gi_dbc_WICAN_Diag_Skips__ID    == GI_DIAG_ID_SKIPS,    "0x7F9 drift");
/* The schema byte the frames carry is the DBC's DiagSchemaVersion. */
_Static_assert(gi_dbc_SCHEMA_VERSION == GI_DIAG_SCHEMA_VER,
               "GI_DIAG_SCHEMA_VER and the DBC's DiagSchemaVersion differ");

/* Fills f's id, DLC and data from message `m` of the table. */
static void pack_frame(int m, const int64_t *raw, gi_frame_t *f)
{
    const diag_message_t *msg = &gi_dbc_messages[m];
    f->id = msg->id;
    f->dlc = msg->dlc;
    (void)diag_pack_message(msg, raw, f->data, NULL);   /* the report is the tests' */
}

/* The inhibit's diag pages. The caller has cleared f and set its class. */
void gm_inh_diag_page(const gi_state_t *st, const gi_bus_t *bus, int64_t now,
                      uint8_t which, gi_frame_t *f)
{
    if (which == 0)     /* STATUS -> 0x7F1 */
    {
        uint8_t flags = (uint8_t)
              ((st->inh.disabled                 ? 0x01 : 0)
             | ((bus && bus->can_enabled)    ? 0x02 : 0)
             | ((bus && bus->bus_ours)       ? 0x04 : 0)
             | (st->cfg.autoarm_configured   ? 0x08 : 0)
             /*
              * bit4: live, non-latching. Spec 6.4 puts this in the flags
              * rather than disable_reason precisely because it comes and goes
              * -- a reason code that appeared and vanished as the truck
              * parked and woke could not be told apart from a past one when
              * reading a log.
              */
             | (st->inh.shutdown_suppressed      ? 0x10 : 0)
             /*
              * bit5: spec 7 interlocks satisfied and transmitting. Distinct
              * from mode 3, which is only what was asked for -- the two
              * differ for the whole time the gate is waiting on the bus, and
              * that gap is the interesting thing to see in a log.
              */
             | (st->inh.inhibit_live             ? 0x20 : 0)
             /*
              * bit6: spec 7.1 rule 1 -- the key reads on AND 0x592 is fresh,
              * i.e. transmission is permitted. Reads 0 both for a key-off and
              * for a bus where 0x592 never arrived, which is the same thing
              * as far as this gate is concerned; bit1/bit2 separate them.
              *
              * Computed with the diag frame's own timestamp rather than
              * stored, so it cannot go stale in the way it is reporting on.
              */
             | (gi_key_on(st, now)           ? 0x40 : 0)
             /*
              * bit7: spec 7.1 -- a section 7 abort has latched. Before 7.1
              * this state was reported by diag going silent, because the
              * abort set mode OFF; the device now stays armed and says so.
              */
             | (st->inh.abort_latched            ? 0x80 : 0));

        int64_t v[gi_dbc_WICAN_Diag_Status__N] = { 0 };
        GI_PUT_CONST(v, WICAN_Diag_Status, diag_schema_ver, GI_DIAG_SCHEMA_VER);
        /* Schema 9: B1 was diag_fw_ver, retired in stage (b); sent as 0. */
        GI_PUT_CONST(v, WICAN_Diag_Status, diag_reserved_b1, 0);
        GI_PUT_ENUM(v, WICAN_Diag_Status, diag_mode, st->mode, GI_PASSIVE);
        GI_PUT(v, WICAN_Diag_Status, diag_flags, flags);
        GI_PUT_ENUM(v, WICAN_Diag_Status, diag_disable_reason, st->inh.disable_code,
                    GI_DISABLE_FAIL_COUNT);
        GI_PUT(v, WICAN_Diag_Status, diag_shift_pos, st->inh.last_shift_pos);
        /* A 16-bit wire field held in a u32: the cap never acts. */
        GI_PUT_CAP(v, WICAN_Diag_Status, diag_soc_x100, st->inh.soc_raw);
        pack_frame(gi_dbc_WICAN_Diag_Status, v, f);
    }
    else if (which == 3)    /* STATUS2 -> 0x7F8 (schema 4) */
    {
        int64_t v[gi_dbc_WICAN_Diag_Status2__N] = { 0 };
        /*
         * Spec 10: the abort reason on the wire. diag_flags bit7 says THAT a
         * section 7 trip latched; with the trips now numbering eight, a log
         * has to say WHICH, and the PASSIVE dry run depends on it -- a dry run
         * that reports "something tripped" is not a dry run of anything.
         */
        GI_PUT_ENUM(v, WICAN_Diag_Status2, diag_abort_reason, st->inh.abort_reason,
                    GI_ABORT_STALE_FAILCOUNT);
        /*
         * Spec 6.2's SoC-valid marker, so a log shows when SoC started
         * counting, plus the arm block so a reader can see WHY it was not
         * live rather than only that it was not.
         */
        const uint8_t flags2 = (uint8_t)((st->inh.soc_valid       ? 0x01 : 0)
                                       | (st->inh.soc_since_valid ? 0x02 : 0)
                                       | (st->ic.tx_pending      ? 0x04 : 0)
                                       | (st->ic.emit_refused    ? 0x08 : 0)
                                       /* bit4: spec 6.7 hold, schema 13 */
                                       | (st->inh.hold            ? 0x10 : 0));
        GI_PUT(v, WICAN_Diag_Status2, diag_flags2, flags2);
        GI_PUT_ENUM(v, WICAN_Diag_Status2, diag_arm_block, st->inh.arm_block,
                    GI_BLOCK_FAIL_COUNT_HIGH);
        /*
         * The would-transmit count (spec 3.1), as its OWN field rather than
         * tx_ok reinterpreted by mode. Spec 10 allowed either; a separate
         * field is chosen because a decoder that ignores diag_mode then cannot
         * silently read a dry run as a drive in which the device transmitted
         * 18,000 times. The two counters are mutually exclusive by mode, and
         * that is a property worth being able to CHECK rather than one a
         * reader has to apply.
         */
        GI_PUT(v, WICAN_Diag_Status2, diag_would_tx, st->ic.would_tx);
        /* Spec 5's hazard, saturating: any non-zero value is the point. */
        GI_PUT_CAP(v, WICAN_Diag_Status2, diag_tx_queued_behind, st->ic.tx_queued_behind);
        pack_frame(gi_dbc_WICAN_Diag_Status2, v, f);
    }
    else if (which == 4)    /* SKIPS -> 0x7F9 (schema 5) */
    {
        /*
         * Spec 5.2 item 5 and section 10: the skip count since arming, split
         * into withdrawn and late. Two u32 fields fill the page exactly.
         *
         * NOT SATURATED AND NOT SUMMED. A stuck transmit path skips every
         * command -- ~360,000 in an hour at 100 Hz -- so a u16 would report the
         * worst case and the tenth-worst identically; and the two kinds mean
         * different things to a reader deciding whether the inverter ever saw
         * our frame, which a total would destroy.
         */
        int64_t v[gi_dbc_WICAN_Diag_Skips__N] = { 0 };
        GI_PUT(v, WICAN_Diag_Skips, diag_skips_withdrawn, st->ic.skips_withdrawn);
        GI_PUT(v, WICAN_Diag_Skips, diag_skips_late, st->ic.skips_late);
        pack_frame(gi_dbc_WICAN_Diag_Skips, v, f);
    }
    else if (which == 1)    /* COUNTERS -> 0x7F2 */
    {
        int64_t v[gi_dbc_WICAN_Diag_Counters__N] = { 0 };
        GI_PUT(v, WICAN_Diag_Counters, diag_tx_ok, st->ic.tx_ok);
        GI_PUT_CAP(v, WICAN_Diag_Counters, diag_tx_fail, st->ic.tx_fail);
        GI_PUT_CAP(v, WICAN_Diag_Counters, diag_ctr_bad, st->ic.ctr_steps_bad);
        GI_PUT_CAP(v, WICAN_Diag_Counters, diag_rx_errors, st->rx_errors);
        pack_frame(gi_dbc_WICAN_Diag_Counters, v, f);
    }
    else                    /* BUILD -> 0x7F3 */
    {
        int64_t v[gi_dbc_WICAN_Diag_Build__N] = { 0 };
        GI_PUT(v, WICAN_Diag_Build, diag_build_id, st->cfg.build_id);
        /* Schema 9: B4-B5 were diag_fw_ver16, retired in stage (b); sent as 0. */
        GI_PUT_CONST(v, WICAN_Diag_Build, diag_reserved16, 0);
        GI_PUT_CONST(v, WICAN_Diag_Build, diag_schema_ver_build, GI_DIAG_SCHEMA_VER);
        pack_frame(gi_dbc_WICAN_Diag_Build, v, f);
    }
}

/* ------------------------------------------------------------------ tick -- */

/* The inhibit's pages are the DBC's: one number, in two headers. */
_Static_assert(GM_INH_DIAG_PAGES == GI_DIAG_PAGES, "the inhibit's diag pages");

/* Page `n` of all the modules' pages, in the list's order. */
static void build_page(gi_state_t *st, const gi_bus_t *bus, int64_t now, int n,
                       gi_frame_t *f)
{
    memset(f, 0, sizeof(*f));
    f->kind = GI_TX_DIAG;
    for (int i = 0; i < GM_N; i++)
    {
        if (n < GM_LIST[i].diag_pages)
        {
            gi_ic_set_asking(&st->ic, i);
            GM_LIST[i].diag_page(st, bus, now, (uint8_t)n, f);
            return;
        }
        n -= GM_LIST[i].diag_pages;
    }
}

static int page_count(void)
{
    int n = 0;
    for (int i = 0; i < GM_N; i++)
    {
        n += GM_LIST[i].diag_pages;
    }
    return n;
}

/* Diag pages go out while a module that has some is armed (spec 10). */
static bool pages_wanted(const gi_state_t *st)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].diag_pages > 0
            && GM_LIST[i].port_mode(st, GM_PORT_VEHICLE) != GM_PORT_OFF)
        {
            return true;
        }
    }
    return false;
}

/* Answers of a module's are going on the wire now. */
static bool any_sending(const gi_state_t *st, int64_t now)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].sending(st, now))
        {
            return true;
        }
    }
    return false;
}

/* A diag page, if one is due and this is the moment for it. */
static void diag_step(gi_state_t *st, int64_t now, const gi_bus_t *bus,
                      gi_emit_t *out)
{
    if (!pages_wanted(st))
    {
        return;
    }

    /*
     * Self-telemetry heartbeat, round-robin across the three diag IDs. Runs
     * before the blocking receive so it still fires on a quiet bus. Armed
     * only.
     */
    /*
     * Spec 10 and spec 7 trip 7: the diag page waits while an inhibit frame is
     * outstanding. Two reasons, and both are load-bearing.
     *
     * TIMING (spec 10, review A4): the diag frames are the lowest-priority IDs
     * on the bus and share the controller's single TX buffer with the inhibit
     * frame, so a diag page queued behind one delays it -- and the whole
     * design is a reactive trail inside the VCM's inter-frame gap.
     *
     * ATTRIBUTION (review C1, 2026-09-25): the driver's TX alerts are latched
     * bits shared by every frame, and TWAI_ALERT_TX_SUCCESS does not say which
     * frame completed. If a diag frame can complete while an inhibit is in
     * flight, the shim cannot tell whose completion it is holding, and the
     * inhibit gets credited for the diag frame's success -- masking the exact
     * case trip 7 exists to catch. Keeping at most one of our frames in flight
     * is what makes the alert attributable at all.
     *
     * Deferring costs nothing: diag is a ~1 Hz heartbeat per page and the
     * outstanding frame resolves within one VCM gap or aborts.
     */
    const bool diag_due = !st->have_last_diag
        || (now - st->last_diag) >= (int64_t)st->cfg.diag_period_ms * 1000;

    /*
     * SPEC 5.1 ITEM 4: WHERE in the gap the page goes, not just whether it is
     * due.
     *
     * While inhibit frames are actually being transmitted, a due page waits for
     * the moment just after an inhibit completes -- which is when the VCM's next
     * 0x051 is furthest away. Queued anywhere else, the lowest-priority frame on
     * the bus can still be in the controller's single TX buffer when the next
     * 0x051 arrives, and the inhibit answering it goes in behind. E4 measured
     * that as tx_behind = 2 over a 5 s run before this existed.
     *
     * "Being transmitted" is live AND key on, because those are the two things
     * that make an inhibit frame happen at all. In every other case -- not live,
     * key off, PASSIVE, RESPOND -- no inhibit is competing for the buffer, so
     * the normal cadence applies and nothing is gained by waiting.
     *
     * AND IT MUST NOT BE ABLE TO GO QUIET. If no completion has been observed
     * for a second, the normal cadence resumes regardless: a device that has
     * stopped transmitting is exactly when the diagnostics are worth having, and
     * a rule that silenced them then would be worse than the timing it fixes.
     */
    /*
     * "IMMEDIATELY after" IS THE OPERATIVE WORD, and the first version of this
     * dropped it.
     *
     * A flag that stays open until a page uses it is not a window: a page that
     * falls due ten milliseconds after a completion still fires at once, and by
     * then the VCM's next 0x051 may be 179 us away. That is exactly what
     * happened -- load-diag-delays-inhibit still reported tx_behind = 2, with
     * the diag at 1060211 us and an inhibit queued behind it at 1060390 us.
     *
     * So the window is BOUNDED IN TIME. 1 ms is comfortably more than one pass
     * round the worker loop (the measured RX-to-TX turnaround is 5 us mean,
     * 38 us max) and comfortably less than the VCM's 3.97 ms minimum gap, which
     * is the whole point: a page queued inside it has ~3 ms of room to find an
     * idle slot at ~56 % occupancy. A page that misses the window waits for the
     * next completion, which is at most one VCM gap away.
     */
    /*
     * PASSIVE IS NOT SENDING, and the first version of this got it wrong in a
     * way the comment above already contradicted.
     *
     * `inhibit_live` is set in PASSIVE as much as in INHIBIT -- gi_mode_decides()
     * is the whole point of spec 3.1, the two modes run one decision path and
     * differ only at the moment of transmission. So a test of inhibit_live and
     * the key says "this device has decided to inhibit", not "this device is
     * putting frames on the wire", and PASSIVE puts none there.
     *
     * Without the mode term, switching INHIBIT -> PASSIVE within a second of a
     * completion held diag for up to that second, waiting for a completion that
     * by construction could never arrive. Spec 5.1 item 4 names PASSIVE in its
     * list of cases that keep the normal cadence, so this was a conformance
     * defect and not a judgement call. Found by review, 2026-09-26.
     *
     * Each module says it for itself (gm_inh_sending() for the inhibit): the
     * answers of any of them compete for the buffer.
     */
    const bool sending = any_sending(st, now);

    /*
     * THE COMPLETION RECORD BELONGS TO ONE TRANSMITTING EPISODE, and until
     * 2026-09-26 it belonged to the device's whole life: `have_tx_done` was set
     * in gi_on_tx_done() and cleared NOWHERE -- not on a disarm, not on a
     * section 7 abort, not on a mode change. A device that tripped and then came
     * back on a key cycle went live again carrying a timestamp from before the
     * trip.
     *
     * Clearing it here, on the one condition that matters, rather than at each
     * transition that produces it. `sending` false means no inhibit frame can be
     * going out, so any completion on record is from a previous episode and must
     * not gate the next one. Doing it this way needs no enumeration of the ways
     * a device can stop transmitting -- disarm, abort, key off, PASSIVE, 6.3
     * suppression all arrive here identically -- and cannot be left stale by a
     * route somebody forgets to add.
     *
     * `last_tx_done` is deliberately not cleared: it is only ever read behind
     * `have_tx_done`, so zeroing it would add a write that no reader can observe
     * and invite the reader to think otherwise.
     *
     * Spec 5.1 item 4 was amended for this, and the 1 s fallback it used to
     * carry is withdrawn in the same change (user, 2026-09-26). That fallback
     * read `(now - last_tx_done) < 1000000` here. What it was really covering
     * was the PASSIVE defect above -- with no mode term, PASSIVE waited for a
     * completion that could never come, and only the 1 s bound broke the wait.
     * Naming the mode fixes that at the cause, and clearing the record fixes the
     * staleness directly, which leaves the bound redundant: removing it changed
     * none of the 74 host goldens and none of 200 randomised sequences. The
     * worst case it now guards against is a diag hold from going live to the
     * first completion -- one 0x051 gap, 3.97 ms or more -- not silence.
     */
    if (!sending)
    {
        st->ic.have_tx_done  = false;
        st->diag_after_tx = false;
    }

    const bool in_window = st->ic.have_tx_done
        && (now - st->ic.last_tx_done) <= GI_DIAG_AFTER_TX_US;

    bool diag_ok = true;
    if (diag_due && sending && st->ic.have_tx_done)
    {
        diag_ok = st->diag_after_tx && in_window;
    }

    if (st->ic.tx_pending)
    {
        /* fall through to the interlocks; the page goes out next tick */
    }
    else if (diag_due && diag_ok)
    {
        gi_frame_t f;
        st->have_last_diag = true;
        st->last_diag = now;
        st->diag_after_tx = false;      /* one page per completion */
        build_page(st, bus, now, st->diag_page, &f);
        gi_ic_emit(&st->ic, st->mode, out, &f);
        st->diag_page = (uint8_t)((st->diag_page + 1) % page_count());
    }
}

/*
 * Spec 7 trip 6 recording, deliberately apart from the trips and governed by a
 * different rule. The user ruled 2026-10-08 that error frames are recorded
 * whenever the device is armed, while the trip is still evaluated only while
 * live, so that 10 error frames in the 10 s before going live fire at the first
 * live check. Recording here and judging in interlock_runtime() is what
 * separates the two.
 *
 * Not recorded while unarmed: `have_err_last` is dropped in that case so the
 * next arm re-seeds. Without that, errors accumulated across a long disarmed
 * gap would all arrive as one burst at the moment of re-arming. The arrival
 * history itself survives, because only a key-on clears it.
 */
static void record_errors(gi_state_t *st, int64_t now, const gi_bus_t *bus)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].records_errors(st))
        {
            gi_ic_err_history_tick(&st->ic, &st->cfg, now, bus);
            return;
        }
    }
    gi_ic_err_reseed(&st->ic);
}

/* A pass of the shared part: gm_module.h has the order. */
void gi_tick(gi_state_t *st, int64_t now, const gi_bus_t *bus,
             gi_emit_t *out, gi_events_t *ev)
{
    if (!gi_bus_wanted(st))
    {
        return;
    }
    record_errors(st, now, bus);
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].tick != NULL)
        {
            GM_LIST[i].tick(st, now);
        }
    }
    diag_step(st, now, bus, out);
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].check != NULL)
        {
            GM_LIST[i].check(st, now, bus, ev);
        }
    }
}

/* ------------------------------------------------------ the inhibit's hooks -- */

void gm_inh_init(gi_state_t *st)
{
    gi_inh_init(&st->inh);
}

/* OBSERVE listens. Every other mode but OFF sends (spec 3). */
gm_port_mode_t gm_inh_port_mode(const gi_state_t *st, uint8_t port)
{
    if (port != GM_PORT_VEHICLE || st->mode == GI_OFF)
    {
        return GM_PORT_OFF;
    }
    return (st->mode == GI_OBSERVE) ? GM_PORT_LISTEN_ONLY : GM_PORT_NORMAL;
}

bool gm_inh_answering(const gi_state_t *st)
{
    return st->inh.inhibit_live;
}

/* An inhibit frame goes out for each 0x051: see diag_step(). */
bool gm_inh_sending(const gi_state_t *st, int64_t now)
{
    return st->mode == GI_INHIBIT && st->inh.inhibit_live && gi_key_on(st, now)
        && !st->inh.shutdown_suppressed;
}

bool gm_inh_records_errors(const gi_state_t *st)
{
    return gi_mode_decides(st->mode);
}

/* Spec 5.1 item 3 and 9.3: no update and no other flash write while armed. */
bool gm_inh_refuses(const gi_state_t *st, gm_act_t act)
{
    return act != GM_ACT_RESTART && st->mode != GI_OFF;
}

/* Trip 7 is the one trip about an answer: the module it was from latches. */
void gm_inh_sent(gi_state_t *st, const gm_sent_t *r, int64_t now,
                 gi_events_t *ev)
{
    report_trip(st, r->trip, now, ev);
}

void gm_inh_bus_lost(gi_state_t *st, gi_self_off_t why)
{
    /*
     * Spec 11: say why. In OFF the worker stops receiving, so this cannot
     * clear itself and nothing further goes out on the wire -- which makes
     * it look exactly like a deliberate disarm to anyone reading the JSON
     * afterwards.
     */
    st->self_off = why;
    st->mode = GI_OFF;
}

/* The arm gate and the trips. */
void gm_inh_check(gi_state_t *st, int64_t now, const gi_bus_t *bus,
                  gi_events_t *ev)
{
    if (st->mode == GI_OFF)
    {
        return;
    }
    gi_inh_soc_marker_tick(&st->inh, &st->sig, &st->cfg, now, ev);

    /*
     * LOAD-BEARING INVARIANT: interlock_runtime() runs ONLY once the inhibit
     * is live, never on the path to going live. The bus-loss trip inside it
     * latches, and before key-on there is legitimately no 0x051 at all
     * (measured: the PT bus is silent until the key turns, and the GENE
     * family for 0.30-1.86 s after that, or the whole drive on the U0120
     * days; VALIDATION 7, the key-on timing sweep). Running the trips on a not-yet-live
     * inhibit would therefore latch the device off during the ordinary
     * pre-key-on wait -- on an auto-arm build, before it had ever inhibited
     * anything. Absence of the bus BEFORE going live is "not ready yet",
     * handled by gi_inh_gate_ok(); absence AFTER going live is "the link we were
     * using has dropped". Do not merge these paths.
     */
    if (!gi_mode_decides(st->mode) || gi_inh_latched_off(&st->inh))
    {
        return;
    }
    if (st->inh.inhibit_live)
    {
        interlock_runtime(st, now, ev);
    }
    else if (gi_inh_gate_ok(&st->inh, &st->sig, &st->cfg, now,
                            boot_writes_done(st), rx_drained(bus)))
    {
        /*
         * SPEC 7, "CHECKED BEFORE GOING LIVE" (user, 2026-10-10). The
         * order at this moment is conditions 1-9, then trip 6, then live.
         *
         * Before this the first trip 6 check was interlock_runtime()'s,
         * which runs only once live -- so a device re-armed into a recent
         * burst went live, answered one 0x051, and latched on the next
         * tick. One inhibit frame on the wire that the spec did not want
         * (bench trip6_rearm_check A3 on fb61892, shim case 38).
         *
         * Latching HERE means inhibit_live is never set, so nothing is
         * queued and nothing goes out: gi_inh_abort() clears the flag,
         * but the point is that it was never true. The return is what
         * keeps it never true -- the lines below it would set the flag on
         * a device that has just latched -- and it is the tail of
         * gi_tick(), so it skips nothing else.
         *
         * Trip 6 is the only trip that moves. The gate above covers 1-5
         * (0x051 fresh, 0x617 without the fault code, 0x639 fresh, the
         * generator stopped, and the VCM not asking), and trips 7 and 8
         * are judged per answered frame, so neither has anything to say
         * before the first answer exists.
         */
        const gi_abort_t why = gi_ic_error_trip(&st->ic, &st->cfg, now);
        if (why != GI_ABORT_NONE)
        {
            report_trip(st, why, now, ev);
            return;
        }
        /*
         * The trip 6 history is NOT cleared on going live either (user,
         * 2026-10-08). Clearing it here is precisely what made the old
         * window's origin the moment of going live, and it is what the
         * spec now forbids: 10 error frames in the 10 s before going live
         * must trip at the first live check, which cannot happen if going
         * live throws them away.
         */
        gi_inh_go_live(&st->inh, now, ev);
    }
}

/* ----------------------------------------------------------------- frames -- */

static void build_probe(const gi_state_t *st, int64_t t_rx, gi_frame_t *f)
{
    memset(f, 0, sizeof(*f));
    f->kind = GI_TX_PROBE;

    /*
     * Echo the RX timestamp so a capture can be aligned without guessing: its
     * low 32 bits, by the DBC's definition of probe_rx_time_us.
     */
    const uint32_t lo = (uint32_t)t_rx;
    int64_t v[gi_dbc_WICAN_Probe__N] = { 0 };
    GI_PUT(v, WICAN_Probe, probe_rx_time_us, lo);
    /* The mode request refuses an offset over 4000 us: the cap never acts. */
    GI_PUT_CAP(v, WICAN_Probe, probe_offset_us, st->offset_us);
    GI_PUT(v, WICAN_Probe, probe_vcm_ctr, st->ic.last_ctr);
    GI_PUT_CONST(v, WICAN_Probe, probe_marker, 0x5A);
    pack_frame(gi_dbc_WICAN_Probe, v, f);

    f->have_due = true;
    f->due_us   = t_rx + (int64_t)st->offset_us;
    f->have_t_rx = true;
    f->t_rx = t_rx;
}

/* The inhibit reads a frame, with the signals already up to date. */
void gm_inh_take(gi_state_t *st, const gm_rx_t *rx, gi_events_t *ev)
{
    /*
     * Spec 7.1 rule 2 before the monitors, so a key-on clears the section 6
     * latch before disable_monitor() gets its early return on it. Safe in the
     * other direction too: the frame that clears is 0x592, which is not a
     * frame disable_monitor() can re-latch from.
     */
    if (rx->news->key_came_on)
    {
        gi_inh_key_on(&st->inh, rx->t_us, ev);
    }
    gi_inh_take(&st->inh, &st->sig, &st->cfg, rx->id, rx->dlc, rx->data,
                rx->news, rx->t_us, ev);
    if (rx->id == GI_VCM_ID)
    {
        gi_inh_take_command(&st->inh, rx->dlc, rx->data, rx->t_us, ev);
    }
}

/* The inhibit's answer to a 0x051: RESPOND's probe, or the inhibit frame. */
void gm_inh_decide(gi_state_t *st, const gm_rx_t *rx, gi_emit_t *out,
                   gi_events_t *ev)
{
    if (rx->id != GI_VCM_ID)
    {
        return;
    }
    if (st->mode == GI_RESPOND)
    {
        gi_frame_t f;
        build_probe(st, rx->t_us, &f);
        gi_ic_emit(&st->ic, st->mode, out, &f);
    }
    else if (gi_mode_decides(st->mode))
    {
        const gi_answer_t a = gi_inh_answer(&st->inh, &st->sig, &st->cfg,
                                            rx->t_us);
        report_trip(st, gi_ic_answer(&st->ic, st->mode, a, rx->dlc, rx->data,
                                     rx->t_us, out),
                    rx->t_us, ev);
    }
}

/* A received frame, for every module: gm_module.h has the order. */
void gm_on_rx(gi_state_t *st, uint8_t port, bool ext, uint32_t id, uint8_t dlc,
              const uint8_t *data, int64_t now, gi_emit_t *out, gi_events_t *ev)
{
    /*
     * Spec 7: freshness and values, first, so every rule below reads this
     * frame's. Before the 0x051 filter too -- 0x471, 0x054 and 0x617 are all
     * "other frames" as far as the inhibit is concerned, and they are exactly
     * the ones the safety trips depend on.
     */
    const gi_sig_news_t news = gi_sig_take(&st->sig, id, dlc, data, now, ev);

    if (news.key_came_on)
    {
        gi_ic_key_on(&st->ic);
    }
    if (id == GI_VCM_ID)
    {
        gi_ic_take(&st->ic, &st->cfg, dlc, data, now);
    }
    else
    {
        st->other_frames++;
    }

    const gm_rx_t rx = {
        .port = port, .ext = ext, .dlc = dlc, .id = id, .data = data,
        .t_us = now, .news = &news,
    };
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].take != NULL)
        {
            GM_LIST[i].take(st, &rx, ev);
        }
    }
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].decide != NULL)
        {
            gi_ic_set_asking(&st->ic, i);
            GM_LIST[i].decide(st, &rx, out, ev);
        }
    }
}

void gi_on_frame(gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data,
                 int64_t now, gi_emit_t *out, gi_events_t *ev)
{
    gm_on_rx(st, GM_PORT_VEHICLE, false, id, dlc, data, now, out, ev);
}

void gi_on_decided(gi_state_t *st, uint32_t id, gi_mode_t mode, int64_t t_rx,
                   int64_t t_end)
{
    /*
     * Spec 11 (user, 2026-12-12, Q68): every 0x051 in INHIBIT and PASSIVE,
     * and in no other mode. Every such frame, not only those that reach the
     * transmit decision: a frame the gate holds still ran the decision path.
     * PASSIVE is here because it queues nothing, so `response` stays empty
     * there and only this shows what the decision costs (12.3, layer B).
     */
    if (id != GI_VCM_ID || !gi_mode_decides(mode))
    {
        return;
    }
    gi_ic_decided(&st->ic, t_rx, t_end);
}

/*
 * What became of a frame, to the module that it was from. `trip` is the
 * intercept's trip 7, if this is one: the module whose answer it was latches.
 */
static void report_sent(gi_state_t *st, int owner, gm_sent_kind_t what, bool ok,
                        uint8_t cls, gi_abort_t trip, int64_t now,
                        gi_events_t *ev)
{
    const gm_sent_t r = {
        .what = what, .ok = ok, .port = GM_PORT_VEHICLE, .cls = cls, .trip = trip,
    };
    GM_LIST[GM_N > 1 ? owner : 0].sent(st, &r, now, ev);
}

void gi_on_tx_result(gi_state_t *st, const gi_frame_t *f, bool queued,
                     bool behind, int64_t t_tx, gi_events_t *ev)
{
    const gi_abort_t trip = gi_ic_tx_result(&st->ic, f, queued, behind, t_tx, ev);
    report_sent(st, f->owner, GM_SENT_QUEUED, queued, f->kind, trip, t_tx, ev);
}

void gi_on_inhibit_skip(gi_state_t *st, gi_skip_kind_t kind, bool trip,
                        int64_t now, gi_events_t *ev)
{
    const gi_abort_t why = gi_ic_skip(&st->ic, kind, trip, gi_answering(st), now, ev);
    report_sent(st, gi_ic_owner(&st->ic), GM_SENT_SKIPPED, false, GI_TX_INHIBIT,
                why, now, ev);
}

void gi_on_inhibit_standdown(gi_state_t *st)
{
    gi_ic_standdown(&st->ic);
}

void gi_on_tx_done(gi_state_t *st, bool ok, int64_t t_done, gi_events_t *ev)
{
    if (!st->ic.tx_pending)
    {
        /*
         * A verdict for a frame we are not waiting on. The alert watcher can
         * deliver one for a diag frame, which is best-effort and uncounted, so
         * this is not an error -- but it must not credit or fail an inhibit
         * frame that is not outstanding.
         */
        return;
    }
    /*
     * SPEC 5.1 ITEM 4: the window for a diag page opens here and nowhere else.
     *
     * This is the moment an inhibit frame has left the controller, which is the
     * moment the VCM's next 0x051 is furthest away. gi_tick() spends it on a
     * page if one is due. Recording the TIME as well as the flag is what lets
     * the normal cadence resume after a second of silence, so a device that has
     * stopped transmitting still reports -- which is exactly when a reader
     * needs it to.
     */
    st->diag_after_tx = true;
    const gi_abort_t trip = gi_ic_tx_done(&st->ic, ok, t_done, ev);
    report_sent(st, gi_ic_owner(&st->ic), GM_SENT_DONE, ok, GI_TX_INHIBIT, trip,
                t_done, ev);
}

bool gi_on_rx_error(gi_state_t *st, int64_t now, gi_events_t *ev)
{
    st->rx_errors++;
    if (st->rx_errors >= st->cfg.max_rx_errors)
    {
        gi_ev_add(ev, now, GI_EV_RX_ERROR_DISARM, (int32_t)st->rx_errors, 0, 0);
        gm_bus_lost(st, GM_N, GI_SELF_OFF_RX_ERRORS);
        st->rx_errors = 0;
        return true;
    }
    return false;
}

void gi_on_rx_ok(gi_state_t *st)
{
    st->rx_errors = 0;
}
