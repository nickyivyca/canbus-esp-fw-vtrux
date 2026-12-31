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

#include <string.h>

/* ---------------------------------------------------------------- config -- */

/* All the modules' diag pages in this image. */
static int page_count(void)
{
    int n = 0;
    for (int i = 0; i < GM_N; i++)
    {
        n += GM_LIST[i].diag_pages;
    }
    return n;
}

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
     * rotation, so the per-page period is 1.2 s / the image's pages -- five pages
     * at the old 300 ms took 1.5 s, and the measured cost of that was abort_reason
     * coverage: a reason that clears before 0x7F8's turn never reaches the wire.
     * With the engine monitor there are seven, at 171 ms (its spec, M8.3).
     */
    c->diag_period_ms = GI_DIAG_ROTATION_MS / (uint32_t)page_count();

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

void gi_notify_off(gi_state_t *st)
{
    gi_inh_off(&st->inh);
    gi_ic_off(&st->ic);
}

void gi_err_view(const gi_state_t *st, int64_t now, gi_err_view_t *out)
{
    gi_ic_err_view(&st->ic, &st->cfg, now, out);
}

/* ------------------------------------------------------------------ tick -- */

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

/* ----------------------------------------------------------------- frames -- */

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
