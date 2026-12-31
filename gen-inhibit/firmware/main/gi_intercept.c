/*
 * gi_intercept -- layer 2 of the core: the 0x051 intercept. See
 * gi_intercept.h, and gen_inhibit_core.h for the rules every file of the core
 * obeys.
 */
#include "gi_intercept.h"

#include <string.h>

void gi_ic_emit(gi_intercept_t *ic, gi_mode_t mode, gi_emit_t *out,
                const gi_frame_t *f)
{
    if (out == NULL)
    {
        return;
    }
    /*
     * THE CHOKE POINT. Every frame this core emits passes through here, so
     * this is where "PASSIVE transmits no 0x051" (spec 3.1) is made true
     * regardless of what any caller does. The dispatch already never builds
     * the frame outside INHIBIT; this is the second wall, and it is cheap.
     *
     * emit_refused must always read zero. A non-zero value means a code path
     * tried to transmit a real command from a mode that must not, which is a
     * bug in the core -- reported rather than silently corrected, because
     * "it never happened" and "it happened and we hid it" have to look
     * different in the JSON.
     */
    if (f->kind == GI_TX_INHIBIT && mode != GI_INHIBIT)
    {
        ic->emit_refused++;
        return;
    }
    if (out->n >= GI_EMIT_MAX)
    {
        /* A bug in the core, not a condition to handle: see GI_EMIT_MAX. */
        out->dropped++;
        return;
    }
#if GM_SEVERAL
    out->f[out->n] = *f;
    out->f[out->n++].owner = ic->asking;
#else
    out->f[out->n++] = *f;
#endif
}

/* The next armed read of the error counter only seeds it (trip 6). */
void gi_ic_err_reseed(gi_intercept_t *ic)
{
    ic->have_err_last = false;
}

/* A new arm: this arm's counts from zero, and nothing outstanding. */
void gi_ic_arm(gi_intercept_t *ic)
{
    gi_hist_reset(&ic->rx_gap);
    gi_hist_reset(&ic->response);
    gi_hist_reset(&ic->decide);
    ic->tx_ok = ic->tx_fail = 0;
    /*
     * SPEC 3.1 ITEM 2 (user, 2026-10-12): the would-transmit count resets on
     * every arm, as tx_ok does. It had counted since boot across every arm,
     * so a PASSIVE dry run could not be read on its own terms: the figure a
     * reader compares against this arm's tx_ok carried every previous arm's
     * too, and differencing two pages across an arm boundary was the only way
     * to get the arm's own count.
     *
     * This changes what 0x7F8 B3-B6 means, which is why it is a schema 7
     * change and why it must reach a bench in the same image as the rest of
     * 7: a reader holding the schema 6 meaning would difference a per-arm
     * count. The schema doc's version 7 entry records it.
     */
    ic->would_tx = 0;
    ic->ctr_steps_ok = ic->ctr_steps_bad = 0;
    ic->have_last_ctr = false;

    /*
     * The trip 6 error history is NOT cleared here, and that is the point of
     * the 2026-10-08 ruling. The error rate is a property of the bus, not of
     * this device's arm, so a history cleared on arming would let repeated
     * re-arms hide a real rate indefinitely. Only a key-on (7.1) clears it.
     * The trip's LATCH is still cleared, by gi_reset_stats(), as for every
     * trip -- it is only the history that carries over.
     */

    /*
     * Not in the pre-refactor reset, but it was reset in the worker's OFF
     * branch for exactly the same reason and with the same comment: a stale
     * previous-0x051 would make the first gap after the next arm the whole
     * idle interval, silently poisoning every run after the first. Doing it
     * here as well is harmless -- the value is only read when have_prev_051
     * is set -- and makes the histogram reset complete in one place.
     */
    ic->have_prev_051 = false;
    ic->prev_051 = 0;

    /*
     * Spec 7 trip 7 (review C1): no frame of ours is outstanding across an arm
     * cycle or a disarm. The previous run's frame either completed or the run
     * ended with it; carrying the flag would make the first 0x051 of the next
     * run abort on a transmit that was not this run's.
     */
    ic->tx_pending = false;
    ic->tx_pending_have_rx = false;

    /*
     * Spec section 10: the 0x7F9 page reports the count SINCE ARMING, so it is
     * cleared here and nowhere else. A reader differencing two pages across an
     * arm boundary would otherwise see a negative step.
     */
    ic->skips_withdrawn = 0;
    ic->skips_late = 0;
}

/* Into OFF, by whatever route. */
void gi_ic_off(gi_intercept_t *ic)
{
    /*
     * Unconditionally, not just on release: a stale previous-0x051 would make
     * the first gap after the next arm the whole idle interval, silently
     * poisoning every run after the first.
     */
    ic->have_prev_051 = false;
    ic->prev_051 = 0;

    /*
     * Spec 7 trip 7 (review C1): no frame of ours is outstanding across an arm
     * cycle or a disarm. The previous run's frame either completed or the run
     * ended with it; carrying the flag would make the first 0x051 of the next
     * run abort on a transmit that was not this run's.
     */
    ic->tx_pending = false;
    ic->tx_pending_have_rx = false;
}

/* A key-off -> key-on (spec 7.1), whether or not anything is latched. */
void gi_ic_key_on(gi_intercept_t *ic)
{
    /*
     * THE ONLY PLACE the trip 6 error history is cleared (spec 7, user
     * 2026-10-08), and it is UNCONDITIONAL on the key-off -> key-on
     * transition. Arming, re-arming and going live all carry the history
     * over; a key cycle does not.
     *
     * It is called on the edge itself, before gi_inh_key_on() and its "nothing
     * was latched" return, and that placement is the whole of the bug the
     * tester found on 3b8117c (err-rate-keyon-clears): with the clear below
     * that return, the history survived a key cycle whenever no latch happened
     * to be set, so a key-on cleared nothing and the control case with no key
     * cycle behaved identically.
     *
     * Why this differs from the clears after that return. Those are about
     * LIFTING A LATCH -- spec 7.1's re-entry into the arm gate, and spec 6.2's
     * rule that a device about to re-enter the gate must not do so on an SoC
     * reading it accepted before the key cycle. Both are meaningless when
     * nothing was latched. The error history is not about a latch at all: it
     * is a record of what the bus did, and spec 7 ties its lifetime to the key
     * cycle rather than to whether this device happened to trip.
     *
     * have_err_last goes with it, so the first armed read after the key cycle
     * re-seeds rather than arriving as one delta spanning the whole key-off.
     */
    ic->err_head       = 0;
    ic->err_n          = 0;
    ic->err_last       = 0;
    ic->have_err_last  = false;
    ic->err_burst_at   = 0;
    ic->have_err_burst = false;
}

/* Is the VCM's 0x051 arriving? The gate's first condition, and trip 2's test. */
bool gi_ic_link_up(const gi_signals_t *sig, const gi_config_t *cfg,
                   int64_t now)
{
    return gi_sig_fresh(sig->have_cmd, sig->seen_cmd, now, (int64_t)cfg->fresh_us);
}

/* Trip 2. Judged only while live: see gi_tick()'s load-bearing invariant. */
gi_abort_t gi_ic_link_trip(const gi_signals_t *sig, const gi_config_t *cfg,
                           int64_t now)
{
    /*
     * THE BUS ITSELF HAS GONE. 0x051 runs at ~100 Hz whenever the link is up,
     * so its absence is the anchor test for "we are no longer connected to
     * the powertrain bus" -- a pulled connector, a dropped transceiver,
     * key-off. Framed as link loss deliberately, rather than as individual
     * signals going offline: the realistic failure is the CAN connection
     * dropping entirely, in which case every signal stops together and 0x051
     * is the one to notice it by.
     *
     * THIS LATCHES. Decided 2026-09-19. The tempting alternative is to stand
     * down and re-arm when the bus returns, on the grounds that link loss is
     * an absence rather than a fault and a momentary glitch should not cost a
     * drive. That is rejected: if the link is INTERMITTENT, resuming is the
     * wrong response. A bus that drops and returns is an unreliable
     * environment, and this device does not merely observe it -- it steals
     * the VCM's rolling counter and transmits a real 0x051 onto a live
     * powertrain bus. Coming back automatically would mean doing that
     * repeatedly across a link we already have evidence is unsound, and each
     * resume would re-enter through a gate whose freshness checks a flapping
     * bus can satisfy. Latching turns an intermittent connection into one
     * clean stand-down instead of an oscillation.
     *
     * Latched, with two exits: an explicit re-arm, or a key-off -> key-on
     * transition (spec 7.1 rule 2, gi_inh_key_on()). The section 6
     * releases differ: they clear only on a key-on or a reboot, never on a
     * re-arm (7.1 decision 1, corrected 2026-12-08, user, Q39). Before 7.1 the only exit was a reboot, and a
     * re-key quick enough that the relay never opened left the inhibit
     * latched off for that second drive; that was recorded as an intended
     * reading of "do not resume" and the user overruled it on 2026-09-20.
     * What the latch still buys is that the bus coming back on its own
     * clears nothing -- only the key does, and only on a real 0 -> 1
     * reading, so a flapping link cannot clear the latch it caused.
     *
     * THIS REPLACES THE DEAD-MAN TIMER, which is removed (spec 7,
     * 2026-09-19). Every hazard the timer was still covering reduces to "the
     * signals that would release us stopped arriving", which is now split
     * between this trip and trip 5.
     *
     * The original text here said losing 0x051 and 0x411 together "has no
     * plausible cause on a healthy link". Review B3 withdrew that on
     * 2026-09-24: they are different transmitters, and the BMS LV-connector
     * disconnect test (projects/vtrux/README.md, "PT Bus Disconnect Test
     * Evidence", T2) shows 0x411 stopping while the VCM keeps broadcasting.
     * That case is trip 5, not this one.
     */
    return gi_ic_link_up(sig, cfg, now) ? GI_ABORT_NONE : GI_ABORT_BUS_LOST;
}

/*
 * Spec 7 trip 6's VERDICT, with no side effects: does the recorded history
 * hold a burst that is both tight enough and recent enough to trip right
 * now? Lifted out of interlock_runtime() on 2026-10-10 because spec 7's
 * "Checked before going live" needs the same verdict at the arm gate, and
 * two copies of a safety trip's window test is one copy too many.
 */
static bool err_burst_qualifies(const gi_intercept_t *ic,
                                const gi_config_t *cfg, int64_t now)
{
    /*
     * Error frames, rate-based over a TRULY sliding window (user,
     * 2026-10-08). Recording happens in gi_ic_err_history_tick(), which runs on
     * every armed loop whether or not the inhibit is live; this is only the
     * verdict.
     *
     * TWO CALLERS SINCE 2026-10-10 (spec 7, "Checked before going live"):
     * interlock_runtime() while live, and gi_tick() at the moment the arm
     * gate passes, before anything is live. So it must not assume a live
     * inhibit, and it reads nothing but the ring and `now`.
     *
     * TWO SEPARATE TESTS, and keeping them separate is the whole design
     * (spec 7, "Only a recent burst trips", user 2026-10-08):
     *
     *   run's newest - run's oldest <= err_window_us   is a run tight enough
     *   now - err_burst_at          <= err_window_us   is it still recent
     *
     * The tightness test compares error frames with each other and never
     * consults `now`, which is what keeps the inclusive 10.0 s edge exact. A
     * single `now - oldest` test would have blurred the two questions together
     * and moved the edge with the phase of the tick.
     *
     * THE TIGHTNESS TEST RUNS WHEN A FRAME IS RECORDED, since 2026-12-13
     * (gi_ic_err_history_tick(); the tester's g57 norm-wide on a4e4d3d4). It tests
     * the run of err_min_trip frames that ends at each new frame and keeps the
     * newest one that qualifies in err_burst_at, so this verdict needs only
     * the recency test. Until then this function tested only the newest
     * err_min_trip entries of the ring, so one more frame that widened their
     * span past the window hid a qualifying burst whose newest frame was still
     * under 10 s old: the gate went live and the page read false while spec 7
     * ("wherever they fall in time") had it latch. gi_state_t's comment on
     * err_burst_at says why a scan of the ring would not be enough either.
     *
     * The recency test is what stops a burst tripping forever. 477171a had the
     * tightness test alone, so any qualifying burst since the last key-on
     * tripped at every later live check: a re-arm re-latched 50 ms later on
     * history alone, and a burst 32 s stale still blocked going live. Both are
     * measured, both now pass only because of the second line above.
     *
     * `<=` in BOTH, not `<`: the spec reads "within", and the user ruled the
     * edge inclusive at the recency test as well as the tightness one. Trip
     * 7's 1 s window is strict and this one is not -- the two are deliberately
     * different, so do not "harmonise" them.
     *
     * Note what the recency test does NOT do: it does not forget the history.
     * The ring still holds the arrivals, so a burst that has expired becomes
     * live again only if new error frames arrive and form a fresh qualifying
     * burst. Only a key-on clears the ring.
     *
     * This counts the controller's own bus_error_count rather than anything
     * payload-derived, so it stays distinct from the failed-transmit trip,
     * which is unambiguously about a frame of ours.
     */
    return ic->have_err_burst
           && (now - ic->err_burst_at) <= cfg->err_window_us;
}

/* Trip 6: see err_burst_qualifies() for the two tests and why they are two. */
gi_abort_t gi_ic_error_trip(const gi_intercept_t *ic, const gi_config_t *cfg,
                            int64_t now)
{
    return err_burst_qualifies(ic, cfg, now) ? GI_ABORT_ERROR_RATE : GI_ABORT_NONE;
}

/* gi_err_view()'s work: see the header. */
void gi_ic_err_view(const gi_intercept_t *ic, const gi_config_t *cfg,
                    int64_t now, gi_err_view_t *out)
{
    out->n           = 0;
    out->have_newest = false;
    out->newest_us   = 0;
    out->burst       = err_burst_qualifies(ic, cfg, now);

    if (ic->err_n == 0)
    {
        return;
    }

    const uint32_t ring = (uint32_t)GI_ERR_RING;
    const uint8_t newest = (uint8_t)(((uint32_t)ic->err_head + ring - 1u) % ring);

    out->have_newest = true;
    out->newest_us   = ic->err_at[newest];

    /*
     * A BINARY SEARCH for the newest entry outside the window, counting back
     * from the newest (k = 0). The ring is in arrival order, so the entries
     * inside the window are exactly the newest `n`, and `k` is in or out by
     * one comparison. O(log n), not a walk: the worker calls this while it
     * makes the page's copy, which must stay short (spec 11), and the ring is
     * 200 deep since 2026-12-13 (Q95), where a walk was up to 200 steps.
     *
     * Invariant: every entry k < lo is inside, and entry hi, when below
     * err_n, is outside. The count inside is lo when the loop ends.
     */
    uint32_t lo = 0;
    uint32_t hi = (uint32_t)ic->err_n;
    while (lo < hi)
    {
        const uint32_t k   = lo + (hi - lo) / 2u;
        const uint8_t  idx = (uint8_t)(((uint32_t)ic->err_head + ring - 1u - k)
                                       % ring);
        if ((now - ic->err_at[idx]) > cfg->err_window_us)
        {
            hi = k;
        }
        else
        {
            lo = k + 1u;
        }
    }
    out->n = lo;
}

/*
 * Spec 7 trip 6, the recording half. Runs on every armed loop, live or not,
 * because the user ruled 2026-10-08 that error frames are recorded whenever
 * the device is armed while the trip is evaluated only while live.
 *
 * bus_error_count counts error EVENTS since 2026-12-10 (gi_errev_t; spec 7,
 * Q58, Q61 and Q64): the platform groups the interrupts on their own times,
 * and each event is recorded here at the pass that sees it.
 *
 * WHAT ONE READ SHOWING SEVERAL NEW ERRORS MEANS. bus_error_count is a
 * counter, not a stream, so a delta of N tells us N error frames happened
 * since the last read but not when. They are recorded as N entries at this
 * read's time. That is the honest reading at this resolution -- the loop runs
 * every 20 ms, far finer than the 10 s window -- and it is the conservative
 * one for the trip: bunching them at one instant can only make a burst look
 * tighter, never looser, so the trip cannot be missed by it.
 *
 * The delta is clamped to the ring. More than GI_ERR_RING errors in one read
 * already means the window is saturated, and pushing the surplus would only
 * overwrite entries with copies of the same timestamp.
 */
void gi_ic_err_history_tick(gi_intercept_t *ic, const gi_config_t *cfg,
                            int64_t now, const gi_bus_t *bus)
{
    if (bus == NULL || !bus->err_valid)
    {
        return;
    }

    if (!ic->have_err_last)
    {
        /*
         * First armed read. Seed only -- the counter is cumulative since the
         * driver was installed, so treating its whole value as a delta would
         * arrive as one enormous burst and trip instantly.
         */
        ic->have_err_last = true;
        ic->err_last = bus->bus_error_count;
        return;
    }

    uint32_t d = bus->bus_error_count - ic->err_last;
    ic->err_last = bus->bus_error_count;
    if (d > GI_ERR_RING)
    {
        d = GI_ERR_RING;
    }

    for (uint32_t i = 0; i < d; i++)
    {
        ic->err_at[ic->err_head] = now;
        ic->err_head = (uint8_t)((ic->err_head + 1) % GI_ERR_RING);
        if (ic->err_n < GI_ERR_RING)
        {
            ic->err_n++;
        }

        /*
         * The tightness test, on the run of err_min_trip frames that ends at
         * the frame just recorded (err_burst_qualifies() has the two tests;
         * gi_state_t's err_burst_at says why here). Each frame is the newest
         * once, so every run is tested once. A run that qualifies is the
         * newest so far, because frames are recorded in time order.
         *
         * All unsigned, deliberately. gi_init() clamps err_min_trip to the
         * ring, so `ring - err_min_trip` cannot go negative, and keeping the
         * arithmetic in uint32_t avoids the signed/unsigned mixing that
         * -Wconversion exists to catch here.
         */
        if (ic->err_n >= cfg->err_min_trip)
        {
            const uint32_t ring  = (uint32_t)GI_ERR_RING;
            const uint8_t oldest = (uint8_t)(((uint32_t)ic->err_head
                                              + ring - cfg->err_min_trip)
                                             % ring);
            if ((now - ic->err_at[oldest]) <= cfg->err_window_us)
            {
                ic->err_burst_at   = now;
                ic->have_err_burst = true;
            }
        }
    }
}

/*
 * Spec 7 trip 6's error events (user, 2026-12-10, Q58, Q61 and Q64): see
 * gi_errev_t in the header. The platform calls these, from the interrupt and
 * from the driver's install; nothing in the core's tick reads the struct.
 */
void gi_errev_init(gi_errev_t *ev)
{
    memset(ev, 0, sizeof(*ev));
}

void gi_errev_start(gi_errev_t *ev)
{
    /*
     * "After each driver start": the gate closes, and the current event ends
     * with it, so the first error after the next good frame starts an event
     * of its own however soon it comes.
     */
    ev->gate_open = false;
    ev->in_event  = false;
}

void gi_errev_irq(gi_errev_t *ev, bool rx_frame, bool bus_error,
                  int64_t t_us, int64_t w_us)
{
    if (rx_frame)
    {
        ev->gate_open = true;
    }
    if (!bus_error)
    {
        return;
    }
    if (!ev->gate_open)
    {
        ev->dropped++;
        return;
    }
    /*
     * From the event's START, not from the latest interrupt: a test against
     * the latest one would chain a storm into one endless event. `<=` because
     * "within W" includes W.
     */
    if (ev->in_event && (t_us - ev->ev_start_us) <= w_us)
    {
        return;
    }
    ev->in_event    = true;
    ev->ev_start_us = t_us;
    ev->events++;
}

/* Every received 0x051: the counter's steps and the gaps between arrivals. */
void gi_ic_take(gi_intercept_t *ic, const gi_config_t *cfg, uint8_t dlc,
                const uint8_t *data, int64_t now)
{
    /*
     * BOOKKEEPING FIRST, FOR EVERY RECEIVED 0x051 (spec 11, changed 2026-09-26
     * by the user). This used to sit after the TX_LATE check, which
     * returned -- so the frame that triggered an abort was received and never
     * counted, the NEXT frame failed the +1 test, and ctr_bad reported a
     * dropped frame that was never dropped. rx_gap recorded one doubled gap in
     * place of two real ones.
     *
     * Measured on hardware before the fix: a 300 s arm reported ctr_bad 1 with
     * the driver's rx_missed and rx_overrun both 0. 29,992 commands on the wire,
     * 29,990 steps counted, one skipped here.
     *
     * A COUNTER JUMP AFTER 0x051 WAS STALE IS NOT A MISSED STEP (spec 11,
     * user, 2026-12-10, Q62: the VCM's counter restarts after a sleep). Stale
     * as section 7 judges 0x051, fresh_us, and judged on the previous 0x051
     * before this one replaces it. No previous one reads stale.
     */
    const bool stale_051 = !gi_sig_fresh(ic->have_prev_051, ic->prev_051, now,
                                          (int64_t)cfg->fresh_us);
    if (ic->have_prev_051)
    {
        gi_hist_add(&ic->rx_gap, (uint32_t)(now - ic->prev_051));
    }
    ic->have_prev_051 = true;
    ic->prev_051 = now;
#if GM_SEVERAL
    ic->answered = false;
#endif

    if (dlc >= 6)
    {
        uint8_t ctr_now = gi_ctr(data);
        if (ic->have_last_ctr)
        {
            if (((ic->last_ctr + 1) & 0x0F) == ctr_now) ic->ctr_steps_ok++;
            else if (!stale_051)                       ic->ctr_steps_bad++;
        }
        ic->last_ctr = ctr_now;
        ic->have_last_ctr = true;
    }

    /*
     * THE TX_LATE ABORT USED TO BE HERE and is gone (spec 7 trip 7, amended
     * 2026-09-27, user). A frame still outstanding when the VCM's next 0x051
     * arrives is no longer a trip on its own: the transmit scheduler evaluates
     * that deadline BEFORE the frame reaches the core, withdraws the frame, and
     * reports a skip, which arrives here through gi_on_inhibit_skip(). Three
     * within a second trip.
     *
     * The ordering matters and is checked on the other side: gi_sched counts an
     * `order_violations` if an inhibit is queued without a deadline having been
     * evaluated for that command first.
     *
     * `tx_pending` is still maintained -- gi_tick() reads it to place a diag page
     * after a completion (5.1 item 4), which item 6 keeps as an optimisation.
     */
}

/*
 * The truck-validated inhibit frame (DBC + inhibit.py + 18k decoded frames).
 * Rebuilt from the VCM frame we just received:
 *   B0     HELD     0x08, the engine-off state (spec 4.1; was mirrored)
 *   B1,B2  00 80    gen_torque_cmd = 0 (raw 0x8000, 16-bit LE, offset -32768)
 *   B3,B4  mirror   gen_rpm_ref
 *   B5     ctr+1    steal the counter the VCM is about to use (hi nibble 0)
 * DLC 6. B3/B4 and the stolen counter still make this byte-identical to the
 * VCM's next genuine frame whenever the VCM is also in 0x08, which is what
 * makes a counter-validating GENE MCU reject the VCM's real command as a
 * duplicate and accept only our zero.
 *
 * B0 is HELD at the engine-off state, not mirrored (spec 4.1, changed
 * 2026-09-19). Mirroring meant that when the VCM asked for a start it sent
 * 0x0B, we echoed 0x0B with zero torque, and the inverter drew ~10x its
 * engine-off power for the whole inhibit: gen_power median -0.11 kW with
 * excursions to -2.89 kW, against -0.01 kW engine-off. The VCM itself never
 * sustains (0x0B, zero torque) -- the longest such run in the corpus is
 * 0.19 s, a transition it passes through -- so the only sustained instance of
 * that combination anywhere was our own inhibit.
 *
 * Never transmit 0x10: that value is the VCM commanding generator shutdown,
 * and asserting it is the opposite of what this does. Holding a constant 0x08
 * makes that structurally impossible here.
 */
static void build_inhibit(const uint8_t *rx, int64_t t_rx, gi_frame_t *f)
{
    memset(f, 0, sizeof(*f));
    f->id = GI_VCM_ID;      /* 0x051 -- the real command ID */
    f->dlc = 6;
    f->kind = GI_TX_INHIBIT;

    f->data[0] = GI_B0_ENGINE_OFF;
    f->data[1] = 0x00;
    f->data[2] = 0x80;
    f->data[3] = rx[3];
    f->data[4] = rx[4];
    f->data[5] = (uint8_t)(((rx[5] & 0x0F) + 1) & 0x0F);

    /* Reactive trail: transmit immediately, no offset wait -- no due_us. */
    f->have_t_rx = true;
    f->t_rx = t_rx;
}

/*
 * Answer the 0x051 just taken, as the module asks. Returns trip 8, or
 * GI_ABORT_NONE.
 */
gi_abort_t gi_ic_answer(gi_intercept_t *ic, gi_mode_t mode,
                        gi_answer_t answer, uint8_t dlc,
                        const uint8_t *data, int64_t now, gi_emit_t *out)
{
    if (answer == GI_ANSWER_NONE)
    {
        return GI_ABORT_NONE;
    }
    /*
     * Spec 7 trip 8 (review C2b). This is ON RECEIVE: the VCM's frame
     * arrived too short to carry the rolling counter, so there is nothing
     * to steal and no reply can be built.
     *
     * It used to increment tx_fail and return -- no abort, no event, and a
     * counter whose name says the failure was ours. It is not: we never
     * attempted a transmit. A VCM emitting short 0x051 on a bus we are
     * inhibiting is a state nobody has seen and nobody can explain, and
     * quietly skipping frames while continuing to inhibit is the wrong
     * response to not understanding what the truck is doing.
     *
     * Tripping before gi_ic_emit() matters: the inhibit frame is built from
     * THIS frame, so standing down here is what guarantees no malformed reply
     * reaches the wire.
     */
    if (dlc < 6)
    {
        /*
         * Trip 8 fires in PASSIVE too. It is about the frame the VCM SENT,
         * not about a transmit of ours -- spec 3.1 excuses PASSIVE only
         * from the trips that concern our own transmission, which is trip
         * 7 alone.
         *
         * NO tx_fail HERE (spec 7 trip 8 as written; user 2026-10-16). The
         * increment survived the change described above, so the trip read
         * as an abort AND a failed transmit of ours, for a frame we never
         * attempted.
         */
        return GI_ABORT_SHORT_VCM_FRAME;
    }

    /*
     * SPEC 3.1: THE ONE PLACE THE TWO MODES DIFFER, and the only place a
     * 0x051 of ours is ever constructed.
     *
     * PASSIVE does not build a frame and then decline to send it -- it
     * never builds one. That is the same shape as goal 2, where commanding
     * a non-zero torque is impossible because no code path writes anything
     * but 00 80 into B1-B2: the guarantee is the absence of a code path,
     * not a check somebody has to remember to keep. gi_ic_emit() enforces
     * the same thing again at the choke point, so even a future edit that
     * reached here in PASSIVE could not put the frame on the wire.
     */
    if (mode == GI_PASSIVE)
    {
        ic->would_tx++;
        return GI_ABORT_NONE;
    }

#if GM_SEVERAL
    /* Spec 1 goal 2's backstop: another module has answered this one. */
    if (ic->answered)
    {
        ic->emit_refused++;
        return GI_ABORT_NONE;
    }
    ic->answered = true;
    ic->owner    = ic->asking;
#endif
    gi_frame_t f;
    build_inhibit(data, now, &f);
    gi_ic_emit(ic, mode, out, &f);
    return GI_ABORT_NONE;
}

#if GM_ANSWERS_BYTES
/*
 * THE ONLY WAY A TORQUE OTHER THAN ZERO GETS OUT, and only in an image with a
 * module that makes its own answers, the engine monitor (spec 1 goal 2). The
 * frame is an answer like the inhibit's, of the same kind, so the scheduler, the
 * deadline and trip 7 treat it the same.
 *
 * GI_INHIBIT goes to gi_ic_emit() as the mode: its choke point asks whether a
 * real 0x051 may go out, and the module says yes for itself, by its own mode.
 * A dry run of the module never calls this (em_frame() returns false).
 */
bool gi_ic_answer_bytes(gi_intercept_t *ic, const uint8_t answer[6],
                        int64_t now, gi_emit_t *out)
{
    if (ic->answered)
    {
        ic->emit_refused++;
        return false;
    }
    ic->answered = true;
    ic->owner    = ic->asking;

    gi_frame_t f;
    memset(&f, 0, sizeof(f));
    f.id   = GI_VCM_ID;
    f.dlc  = 6;
    f.kind = GI_TX_INHIBIT;
    memcpy(f.data, answer, 6);
    f.have_t_rx = true;
    f.t_rx      = now;
    gi_ic_emit(ic, GI_INHIBIT, out, &f);
    return true;
}
#endif

/* Spec 11's `decide`: from the 0x051's receipt to the end of the decision. */
void gi_ic_decided(gi_intercept_t *ic, int64_t t_rx, int64_t t_end)
{
    const int64_t d = t_end - t_rx;
    gi_hist_add(&ic->decide,
                (d <= 0) ? 0u : (d >= (int64_t)0xFFFFFFFF) ? 0xFFFFFFFFu
                                                           : (uint32_t)d);
}

/* gi_on_tx_result()'s work. Returns the trip, or GI_ABORT_NONE. */
gi_abort_t gi_ic_tx_result(gi_intercept_t *ic, const gi_frame_t *f,
                           bool queued, bool behind, int64_t t_tx,
                           gi_events_t *ev)
{
    if (behind && f->kind == GI_TX_INHIBIT)
    {
        /*
         * Spec 5: this frame went into the queue behind something of ours that
         * had not finished. Counted, not aborted -- it is a timing hazard, not
         * a failure, and whether it actually cost anything shows up as tx_ok
         * not rising or as a TX_LATE abort.
         */
        ic->tx_queued_behind++;
    }
    if (f->kind == GI_TX_DIAG)
    {
        /* Best-effort; fails silently in listen-only, and is not counted. */
        return GI_ABORT_NONE;
    }

    if (queued)
    {
        /*
         * Queued, not sent. Spec 7 trip 7: an inhibit frame counts only once
         * the controller says it completed, which arrives later via
         * gi_on_tx_done(). Until then it is outstanding, and if the VCM's next
         * 0x051 turns up first it has lost the counter race (gi_on_frame()).
         */
        if (f->kind == GI_TX_INHIBIT)
        {
            ic->tx_pending = true;
            ic->tx_pending_since = t_tx;
            ic->tx_pending_t_rx = f->t_rx;
            ic->tx_pending_have_rx = f->have_t_rx;
        }
        else
        {
            /*
             * The probe is a measurement, not a command: a late or lost one
             * costs a data point, not a safety property. Counted at the queue
             * as it always was, so the RESPOND timing sweeps stay comparable
             * with every figure recorded before this change.
             */
            ic->tx_ok++;
            if (f->have_t_rx)
            {
                gi_hist_add(&ic->response, (uint32_t)(t_tx - f->t_rx));
            }
        }
        return GI_ABORT_NONE;
    }

    ic->tx_fail++;
    gi_ev_add(ev, t_tx, GI_EV_TX_FAIL, (int32_t)f->kind, 0, 0);

    /*
     * Spec 7: abort immediately on a failed transmit. Unlike an error frame,
     * which is a property of the bus and is therefore judged on a rate, a
     * failed transmit is unambiguously OURS -- our frame did not go out, so
     * the VCM's command stands and we are not inhibiting anything. There is
     * nothing to average over.
     *
     * Only for the inhibit frame: a dropped timing probe costs a measurement,
     * not a safety property, and the pre-refactor code did not abort on it.
     */
    return (f->kind == GI_TX_INHIBIT) ? GI_ABORT_TX_NOT_QUEUED : GI_ABORT_NONE;
}

const char *gi_skip_name(gi_skip_kind_t k)
{
    switch (k)
    {
    case GI_SKIP_WITHDRAWN:  return "withdrawn before the wire";
    case GI_SKIP_MAYBE_LATE: return "may have gone out late";
    case GI_SKIP_SEEN_LATE:  return "seen late";
    default:                 return "unknown";
    }
}

/*
 * The scheduler skipped an inhibit frame (spec 5.2 item 5). `trip` is the
 * scheduler's 3-within-1 s verdict, which it owns because it owns the window.
 *
 * WHY THE DECISION IS STILL HERE. Every trip in section 7 ends a live inhibit and
 * latches, and that is the core's job -- the scheduler measures, the core decides.
 * Passing the verdict in rather than the timestamps keeps the sliding window in one
 * place instead of two that could disagree.
 *
 * `live` is the module's: is it live now? Returns the trip, or GI_ABORT_NONE.
 */
gi_abort_t gi_ic_skip(gi_intercept_t *ic, gi_skip_kind_t kind, bool trip,
                      bool live, int64_t now, gi_events_t *ev)
{
    ic->tx_pending = false;
    ic->tx_pending_have_rx = false;
    /*
     * ITS OWN EVENT, not GI_EV_TX_FAIL. A skip is counted and tolerated; TX_FAILED
     * trips at once. Emitting one under the other's name gave two severities a
     * single label AND left tx_fail unincremented, so the event contradicted its own
     * counter and a reader had to know which call site produced it. Raised by the
     * reviewing session, 2026-09-27.
     */
    /*
     * THREE KINDS, TWO FIELDS, AND THE SPLIT IS BY MEANING NOT BY ONE EQUALITY.
     * An earlier version tested `kind == GI_SKIP_MAYBE_LATE` and put everything
     * else in `withdrawn`, which filed GI_SKIP_SEEN_LATE -- a frame whose
     * completion was observed AFTER the VCM's next 0x051, i.e. unambiguously on
     * the wire late -- under "never reached the wire". The skip-third-trips
     * scenario emits all three kinds and the page read withdrawn 2 / late 1 where
     * the truth was 1 / 2.
     *
     * Only GI_SKIP_WITHDRAWN is a certainty that the inverter never saw our
     * frame, so it is the narrow case and everything else is `late`. A kind added
     * later therefore defaults to the uncertain side, which is the honest
     * direction: reporting "it may have gone out" when it did not is a smaller
     * error than reporting "it never went out" when it did.
     */
    if (kind == GI_SKIP_WITHDRAWN)
    {
        ic->skips_withdrawn++;
    }
    else
    {
        ic->skips_late++;
    }
    gi_ev_add(ev, now, GI_EV_SKIP, (int32_t)kind, 0, 0);
    return (trip && live) ? GI_ABORT_SKIPS : GI_ABORT_NONE;
}

/*
 * The scheduler gave up an inhibit frame because the inhibit stopped being live
 * (spec 5.2 items 5 and 6, user 2026-10-16). Not a skip, so nothing is counted
 * here and nothing trips: the scheduler counts it as `standdown`. What it does is
 * END THE WAIT for that frame's completion, which will never be reported.
 *
 * Without it `tx_pending` stayed set, and gi_tick() builds no diag page while it
 * is: on c65c45e an M-mode release 260 us after a 0x051 left the pages silent
 * until the re-arm (bench B20 `liveflag-mmode`). latch_disable() and
 * gi_inh_abort() do not clear it themselves, because the frame may still be in
 * the controller then and it is the scheduler that knows when it has gone.
 */
void gi_ic_standdown(gi_intercept_t *ic)
{
    ic->tx_pending = false;
    ic->tx_pending_have_rx = false;
}

/*
 * The controller's verdict on the outstanding frame. Returns trip 7's failed
 * transmit, or GI_ABORT_NONE.
 */
gi_abort_t gi_ic_tx_done(gi_intercept_t *ic, bool ok, int64_t t_done,
                         gi_events_t *ev)
{
    ic->tx_pending = false;
    ic->have_tx_done = true;
    ic->last_tx_done = t_done;

    if (ok)
    {
        ic->tx_ok++;
        if (ic->tx_pending_have_rx)
        {
            /*
             * RX to COMPLETION, where this used to be RX to queueing. The
             * histogram therefore now includes the frame's time on the wire
             * and reads higher than every figure recorded before this change
             * by about one frame's air time -- which is exactly the constant
             * offset section 12.1 says the independent witness should show
             * against the device's own number. Comparing a post-C1 sweep with
             * a pre-C1 one without allowing for that will look like a
             * regression and is not one.
             */
            gi_hist_add(&ic->response, (uint32_t)(t_done - ic->tx_pending_t_rx));
        }
        return GI_ABORT_NONE;
    }

    ic->tx_fail++;
    gi_ev_add(ev, t_done, GI_EV_TX_FAIL, (int32_t)GI_TX_INHIBIT, 0, 0);
    return GI_ABORT_TX_FAILED;
}
