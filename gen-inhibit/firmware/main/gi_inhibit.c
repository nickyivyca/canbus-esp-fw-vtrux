/*
 * gi_inhibit -- layer 4 of the core: the inhibit module. See gi_inhibit.h, and
 * gen_inhibit_core.h for the rules every file of the core obeys.
 */
#include "gi_inhibit.h"

/* A new arm: a clean gate. The section 6 latch and the hold are left alone. */
void gi_inh_arm(gi_inhibit_t *inh)
{
    /*
     * Live bus-derived state, not a statistic, but it must not survive an arm
     * cycle: disarming mid-0x10 and re-arming would otherwise start
     * suppressed on a stale reading until the next 0x051. It is recomputed
     * from the first frame either way; this just makes the starting point
     * honest.
     */
    inh->shutdown_suppressed = false;

    /*
     * Spec 7: a new arm starts from a clean gate. Signal freshness is
     * deliberately NOT cleared -- it is a property of the bus, not of this
     * run, and dropping it would make every arm wait a fresh round before the
     * interlocks could pass. The spec 6.2 SoC-valid marker is not cleared
     * here for the same reason: it says whether the BMS has published since
     * it last woke, which an arm cycle does not change. Contrast fb_ever
     * below, which spec 7 resets at every arm and at every key-on.
     */
    inh->inhibit_live = false;
    inh->arm_block    = GI_BLOCK_GATE_NOT_EVALUATED;
    inh->abort_reason = GI_ABORT_NONE;
    /*
     * Spec 7.1: an explicit re-arm clears the section 7 latch, exactly as it
     * always did -- a latched abort used to be expressed as mode OFF, and
     * arming out of OFF is what cleared it. The flag is what carries that now.
     * The section 6 `disabled` latch is still NOT cleared here.
     */
    inh->abort_latched = false;
    inh->rpm_over = false;
    inh->rpm_over_since = 0;
    inh->fb_ever = false;
    inh->rpm_ever = false;
}

/* At boot, after the first gi_inh_arm(). */
void gi_inh_init(gi_inhibit_t *inh)
{
    inh->last_shift_pos = 0xFF;         /* never seen */
    inh->disable_code   = GI_DISABLE_NONE;
    inh->arm_block      = GI_BLOCK_NOT_ARMED;
}

/* Into OFF, by whatever route. */
void gi_inh_off(gi_inhibit_t *inh)
{
    /*
     * Clear the live flag on EVERY route into OFF, not just on the abort
     * path. gi_reset_stats() only runs when arming, so an ordinary disarm
     * would otherwise leave inhibit_live set: harmless for transmission,
     * since the dispatch also tests the mode, but it would make diag_flags
     * bit5 and the JSON claim a live inhibit on a disarmed device -- exactly
     * the kind of reassuring-but-wrong reading these flags exist to prevent.
     */
    if (inh->inhibit_live)
    {
        inh->inhibit_live = false;
        inh->arm_block = GI_BLOCK_NOT_ARMED;
    }
}

/*
 * A section 7 abort is a LATCHED STAND-DOWN. It does NOT set mode = GI_OFF,
 * and that is a change made for spec 7.1 (2026-09-20).
 *
 * WHY IT CHANGED. Rule 2 says a key-off -> key-on transition clears the
 * latch. That is unimplementable against a mode-OFF abort: the worker's OFF
 * branch in gen_inhibit.c does not call twai_receive() at all -- it parks,
 * delays 50 ms and loops -- and the host runner reproduces that by DROPPING
 * frames while OFF. A device that aborted would therefore be deaf to the key
 * coming back, forever, which is precisely the end-of-every-drive case that
 * finding 3 measured (100 of 100 key-offs would trip the section 7 inverter
 * trip as it stood).
 *
 * WHAT DID NOT CHANGE. Nothing is less latched than it was. The gate does not
 * run while abort_latched is set, inhibit_live is false, and the transmit
 * dispatch tests both -- so the device transmits nothing, which is the whole
 * content of the old mode-OFF. It has two exits: an explicit re-arm, or (new)
 * a key-on. The section 6 `disabled` latch it now sits beside has a different
 * pair: it clears only on a key-on or a reboot, never on a re-arm (spec 6,
 * 7.1 decision 1, corrected 2026-12-08, user, Q39; gi_reset_stats() leaves
 * `disabled` alone).
 *
 * WHAT IT BUYS BESIDES. Diag keeps going out, because gi_tick() emits the
 * heartbeat whenever mode != OFF. A latched device now says so on the wire
 * for as long as it stays latched, instead of falling silent in a way that is
 * indistinguishable from having been switched off.
 *
 * THE FIRST TRIP'S REASON STAYS until the latch is cleared (spec 7; user,
 * 2026-12-28, Q148): the first one is the cause. A transmit that is reported
 * as failed or refused after another trip still raises its event here and is
 * still counted by the intercept, but it does not replace the reason.
 */
void gi_inh_abort(gi_inhibit_t *inh, gi_abort_t why, int64_t now,
                  gi_events_t *ev)
{
    if (!inh->abort_latched)
    {
        inh->abort_reason = why;
    }
    inh->inhibit_live  = false;
    inh->abort_latched = true;
    inh->arm_block     = GI_BLOCK_ABORTED;
    gi_ev_add(ev, now, GI_EV_ABORT, (int32_t)why, 0, 0);
}

/*
 * The staleness half of the spec 6.2 SoC-valid marker.
 *
 * Why here and not in interlock_runtime(): this is not a trip. It runs in every
 * non-OFF mode and whether or not the inhibit is live, because the marker's
 * whole job is to say whether the next 0x411 can be believed -- a question that
 * does not wait for the gate to pass. Trip 5 (spec 7, review B3) is the
 * separate matter of a stale interlock ENDING a live inhibit.
 *
 * Only a signal that has been seen can stop being fresh. Spec 6.2 says the
 * marker clears when 0x411 or 0x440 "stops being fresh", and never-seen never
 * started: reading it the other way makes the marker set and clear in the same
 * 15 ms at boot, which the replay in artifacts/gen-inhibit/
 * contactor_state_check.py showed before this was settled.
 */
void gi_inh_soc_marker_tick(gi_inhibit_t *inh, const gi_signals_t *sig,
                            const gi_config_t *cfg, int64_t now,
                            gi_events_t *ev)
{
    const int64_t w = (int64_t)cfg->fresh_us;

    if (!inh->soc_valid)
    {
        return;
    }
    const bool soc_gone  = sig->have_soc
                        && !gi_sig_fresh(sig->have_soc, sig->seen_soc, now, w);
    const bool cont_gone = sig->have_cont
                        && !gi_sig_fresh(sig->have_cont, sig->seen_cont, now, w);
    if (!soc_gone && !cont_gone)
    {
        return;
    }
    /*
     * The BMS has gone away, so whatever it says next is a wake reading. On a
     * key-off this is the ordinary case: measured on
     * vtrux_20260513_174225_T4, 0x440 stops 0.45 s after the key reads 0 and
     * 0x411 0.46 s after, and the marker clears 1.0 s later.
     */
    inh->soc_valid = false;
    inh->soc_since_valid = false;
    inh->soc_low_count = 0;
    gi_ev_add(ev, now, GI_EV_SOC_VALID, 0, (int32_t)(soc_gone ? GI_SOC_ID
                                                             : GI_CONTACTOR_ID), 0);
}

/*
 * Spec 6.2's BMS wake guard (added 2026-12-08, user, Q41): does a 0x411
 * received at `now` count? Only while the marker is set, and only from
 * cfg.soc_wake_guard_us after the BMS woke. "Less than 1.5 s after" is
 * ignored, so a reading exactly at the guard counts.
 */
static bool soc_reading_counts(const gi_inhibit_t *inh, const gi_config_t *cfg,
                               int64_t now)
{
    return inh->soc_valid
        && (now - inh->soc_wake_at) >= cfg->soc_wake_guard_us;
}

/*
 * Spec 6.2: the BMS wakes at the first 0x411 received after boot or after
 * 0x411 was not fresh. Runs on every frame, BEFORE disable_monitor(), which
 * needs the wake time for this very frame. gi_sig_take() has stamped seen_soc
 * by now, so "was not fresh" is asked of the stamp it handed back.
 *
 * At a wake the marker is also cleared if it is still set. Spec 6.2 clears it
 * whenever 0x411 stops being fresh, which gi_inh_soc_marker_tick() does at the next
 * tick; a waking 0x411 handled before any tick saw the gap would otherwise
 * find a marker set, and a soc_since_valid, from before the BMS slept.
 * Clearing it here makes "arm_block reads 9 during the guard" hold in that
 * order too.
 */
static void soc_wake_monitor(gi_inhibit_t *inh, const gi_config_t *cfg,
                             uint32_t id, const gi_sig_news_t *news,
                             int64_t now, gi_events_t *ev)
{
    if (id != GI_SOC_ID)
    {
        return;
    }
    if (gi_sig_fresh(news->had_soc, news->soc_before, now, (int64_t)cfg->fresh_us))
    {
        return;                 /* the BMS was already awake */
    }
    inh->soc_wake_at = now;
    /*
     * Only a 0x411 that was seen can have stopped being fresh: the first one
     * after boot wakes the guard but clears nothing (gi_inh_soc_marker_tick()'s
     * never-seen rule).
     */
    if (news->had_soc && inh->soc_valid)
    {
        inh->soc_valid = false;
        inh->soc_since_valid = false;
        inh->soc_low_count = 0;
        gi_ev_add(ev, now, GI_EV_SOC_VALID, 0, (int32_t)GI_SOC_ID, 0);
    }
}

/*
 * Conditions that DISABLE the inhibit, latched. Both mean the
 * engine/generator is legitimately wanted, so we stop transmitting and stay
 * stopped. Two exits, neither of them SoC or M mode going away again: a
 * key-off -> key-on transition (spec 7.1 rule 2), or a power cycle, the relay
 * dropping at truck sleep being the ordinary case. A re-arm does NOT clear
 * them: gi_reset_stats() leaves `disabled` alone (spec 6; 7.1 decision 1,
 * corrected 2026-12-08, user, Q39).
 *
 *   M mode  -- driver manually commanding the engine (0x639 shift_lever_pos
 *              == 4, "Manual_generator_mode", confirmed in the powertrain
 *              DBC).
 *   Low SoC -- pack needs the generator to charge (0x411 BMS_SoC_HiRes).
 *   Failed-start count -- 0x5A0 B5 at 90 or more (spec 6.6, user,
 *              2026-12-15, Q96): the engine must stay startable, since at
 *              101 the VCM stops asking for it until a sleep.
 */
/*
 * Latch a section 6 release.
 *
 * Spec 6.4 (2026-09-19): a latched release is a STAND-DOWN, so the section 7
 * live flag clears with it. This is not cosmetic. `inhibit_live` is one of the
 * terms that authorises a transmit in gi_inh_answer(), so leaving it set means a
 * control flag reads "authorised" while transmission is forbidden, and the
 * only thing preventing a transmit is the `!disabled` term sitting beside it
 * in the same && chain. That is a one-term margin that depends on the order of
 * a boolean expression, and it is exactly the kind of thing a later edit
 * breaks silently.
 *
 * Cleared here, at the instant of the latch, rather than on the next tick, so
 * that the dispatch later in this same gi_on_frame() call already sees it
 * false and does not rely on `!disabled` at all.
 *
 * Found by the host suite. The pre-refactor code left the flag frozen true for
 * the rest of the run, because the whole interlock block is guarded by
 * `mode == INHIBIT && !disabled` and the worker never reaches its OFF branch
 * while the mode is still INHIBIT.
 */
static void latch_disable(gi_inhibit_t *inh, gi_disable_t why, int32_t detail,
                          int64_t now, gi_events_t *ev)
{
    inh->disabled = true;
    inh->disable_code = why;
    inh->inhibit_live = false;
    inh->arm_block = GI_BLOCK_DISABLED;
    gi_ev_add(ev, now, GI_EV_DISABLED, (int32_t)why, detail, 0);
}

static void disable_monitor(gi_inhibit_t *inh, const gi_config_t *cfg,
                            uint32_t id, uint8_t dlc, const uint8_t *data,
                            int64_t now, gi_events_t *ev)
{
    if (inh->disabled)
    {
        /*
         * Latched; nothing more to evaluate until it is cleared.
         *
         * THIS EARLY RETURN IS WHAT MAKES SPEC 6.2'S "UNCONDITIONAL ON SoC
         * RECOVERING" STRUCTURAL rather than a rule someone has to remember.
         * The recovery branch below cannot run once a release has latched, so
         * even a mutation that explicitly clears `disabled` there is dead code
         * -- confirmed by mutation on 2026-09-25 (K21: unkillable, because
         * unreachable, not because untested). Move this guard and that stops
         * being true.
         */
        return;
    }

    if (id == GI_MMODE_ID && dlc >= 7)
    {
        uint8_t pos = gi_shift_pos(data);
        inh->last_shift_pos = pos;
#if GI_FORCE_INHIBIT
        /*
         * Spec 6.5: force-inhibit on, so M mode does not release. Only this
         * latch: the position is still recorded above (0x7F1's shift_pos reads
         * 4), and the low-SoC branch below is untouched. In PASSIVE the dry
         * run comes through here too, so it ignores M mode the same way.
         */
        if (pos == GI_MMODE_VALUE && !inh->force_inhibit)
#else
        if (pos == GI_MMODE_VALUE)
#endif
        {
            latch_disable(inh, GI_DISABLE_M_MODE, 0, now, ev);
        }
    }
    else if (id == GI_FAILCOUNT_ID && dlc > GI_FAILCOUNT_BYTE)
    {
        /*
         * Spec 6.6 (user, 2026-12-15, Q96): 0x5A0 B5, the VCM's failed-start
         * count, at 90 or more releases. One reading, no debounce: a false
         * release only lets the engine start. Not under GI_FORCE_INHIBIT:
         * force-inhibit stops only the 6.1 release (6.5, 6.6).
         *
         * B5 does not fall until the truck sleeps, so after a key-on with no
         * sleep the first reading here latches again, as the spec says.
         *
         * Spec 6.7: while the hold is on, no reading latches. When it is
         * turned off, the next reading of 90 or more latches here.
         */
        const uint8_t count = data[GI_FAILCOUNT_BYTE];
        if (count >= cfg->fail_count_release && !inh->hold)
        {
            latch_disable(inh, GI_DISABLE_FAIL_COUNT, (int32_t)count, now, ev);
        }
    }
    else if (id == GI_SOC_ID && dlc >= 2)
    {
        uint32_t raw = gi_soc_raw(data);
        /*
         * Spec 6.2 (review A1): a reading only counts while the SoC-valid
         * marker is set -- i.e. the main contactors have reported closed and
         * the BMS has not slept since. Readings taken before that are BMS wake
         * readings, wrong by a median 13.8 % and low in 112 of 113 corpus
         * wakes, and this release latches for the rest of the drive.
         *
         * The reading is still recorded as soc_raw for telemetry: hiding what
         * the BMS said would make a log unreadable. It just does not vote.
         */
        inh->soc_raw = raw ? raw : inh->soc_raw;
        /*
         * ...and only from cfg.soc_wake_guard_us after the BMS woke (spec 6.2,
         * added 2026-12-08, user, Q41). A reading inside the guard is ignored
         * as one taken while the marker is clear is: it neither counts toward
         * the debounce nor restarts it.
         */
        if (!soc_reading_counts(inh, cfg, now))
        {
            return;
        }
        if (raw == 0)
        {
            /*
             * Startup sentinel, not 0 % -- treat as not-yet-valid. Kept even
             * though the A1 scan found no raw 0 at any of 114 wakes: a reading
             * of exactly 0 is not evidence of an empty pack whatever produced
             * it, and the marker now covers the case this was guessing at.
             */
            inh->soc_low_count = 0;
        }
        else
        {
            if (raw < cfg->soc_min_raw)
            {
                if (++inh->soc_low_count >= cfg->soc_debounce)
                {
                    latch_disable(inh, GI_DISABLE_LOW_SOC, (int32_t)raw,
                                  now, ev);
                }
            }
            else
            {
                inh->soc_low_count = 0;
            }
        }
    }
}

/*
 * What the inhibit's own rules remember of the interlock signals: the
 * once-heard flags of trips 3 and 5, and spec 6.2's SoC-valid marker with the
 * reading the gate tests. Runs on every frame whatever the mode, after
 * gi_sig_take() has the frame's value and stamp.
 */
static void interlock_monitor(gi_inhibit_t *inh, const gi_signals_t *sig,
                              const gi_config_t *cfg, uint32_t id, uint8_t dlc,
                              const uint8_t *data, int64_t now,
                              gi_events_t *ev)
{
    switch (id)
    {
    case GI_FB_ID:
        inh->fb_ever = true;
        break;
    case GI_RPM_ID:
        inh->rpm_ever = true;
        break;
    case GI_SOC_ID:
        /*
         * The gate's half of spec 6.2: soc_since_valid and the reading the
         * gate tests (condition 2) move only on a reading that COUNTS -- the
         * marker set, past the BMS wake guard (Q41), and a non-zero value,
         * since "a raw 0 never counts". A frame too short to carry the value
         * is not a reading either. Kept here rather than in disable_monitor()
         * because that returns early once a release has latched.
         */
        if (dlc >= 2 && soc_reading_counts(inh, cfg, now))
        {
            const uint32_t raw = gi_soc_raw(data);
            if (raw != 0)
            {
                inh->soc_since_valid = true;
                inh->soc_gate_raw    = raw;
            }
        }
        break;
    case GI_CONTACTOR_ID:
        /*
         * Spec 6.2: the marker is SET by a closed reading. Only SET here
         * -- clearing is staleness, which is a property of time and so
         * belongs in the tick, and the key-on clear, which is 7.1's.
         *
         * soc_since_valid is armed false on the SET so the arm gate cannot
         * pass on a close with no reading behind it. The first 0x411 after
         * the close is what sets it, in the GI_SOC_ID case above -- not in
         * disable_monitor(), which returns early once a release has
         * latched.
         */
        if (dlc >= 1
            && (sig->mainc_stat == GI_MAINC_CLOSED_DRIVE
                || sig->mainc_stat == GI_MAINC_CLOSED_CHARGE)
            && !inh->soc_valid)
        {
            inh->soc_valid = true;
            inh->soc_since_valid = false;
            inh->soc_low_count = 0;
            gi_ev_add(ev, now, GI_EV_SOC_VALID, 1, (int32_t)sig->mainc_stat, 0);
        }
        break;
    default:
        break;
    }
}

/* Every received frame, after gi_sig_take() and, on its edge, the key-on. */
void gi_inh_take(gi_inhibit_t *inh, const gi_signals_t *sig,
                 const gi_config_t *cfg, uint32_t id, uint8_t dlc,
                 const uint8_t *data, const gi_sig_news_t *news,
                 int64_t now, gi_events_t *ev)
{
    /* Spec 6.2's BMS wake (Q41), before both readers of it below. */
    soc_wake_monitor(inh, cfg, id, news, now, ev);

    /*
     * Watch for M mode / low SoC / the failed-start count on every frame --
     * latches the disable.
     */
    disable_monitor(inh, cfg, id, dlc, data, now, ev);

    interlock_monitor(inh, sig, cfg, id, dlc, data, now, ev);
}

/* Every received 0x051. */
void gi_inh_take_command(gi_inhibit_t *inh, uint8_t dlc,
                         const uint8_t *data, int64_t now,
                         gi_events_t *ev)
{
    /*
     * Spec 6.3: track the VCM's shutdown command live, on every 0x051.
     * Recomputed from the current frame rather than latched, so leaving 0x10
     * resumes transmission by itself with no clearing step. Reported on the
     * edge only -- an episode can last 561 s and a per-frame event at 100 Hz
     * would bury everything else.
     */
    if (dlc >= 1)
    {
        bool now_shutdown = (data[0] == GI_B0_SHUTDOWN);
        if (now_shutdown != inh->shutdown_suppressed)
        {
            inh->shutdown_suppressed = now_shutdown;
            gi_ev_add(ev, now, GI_EV_SHUTDOWN_SUPPRESS,
                      now_shutdown ? 1 : 0, (int32_t)data[0], 0);
        }
    }
}

/*
 * Spec 7.1 rule 2: a key-off -> key-on transition clears every latch and the
 * device re-enters the normal arm gate.
 *
 * WHAT IS CLEARED, AND WHY IT IS "EVERY". The user's ruling was literal --
 * "clears any latch. it does re enter the normal arm gate" -- and the reason
 * it is safe to read it that way is that a key cycle is morally the reboot
 * that these latches were always documented to wait for -- section 6 and the
 * bus-loss trip both used to say they cleared only by a reboot, which the
 * relay dropping at truck sleep provides. A re-key quick enough that the
 * relay never opens is the same event with the power never interrupted, and
 * leaving the device latched across it was recorded as a known consequence,
 * not as a wish. Those comments now name this function as the second exit.
 *
 * Neither section 6 release survives on evidence, either: M mode has to be
 * re-selected by the driver on the new drive before disable_monitor() can see
 * it again, and a low SoC re-latches after cfg.soc_debounce valid samples of
 * 0x411 -- about five frames. Clearing them is a re-evaluation, not an
 * override.
 *
 * fb_ever and rpm_ever ARE reset, at EVERY key-off -> key-on, latched or not
 * (spec 7 trips 3 and 5, 7.1 "Every key-on resets the once-heard rules"; user
 * 2026-12-08, Q39). The inverter stops sending 0.15-0.36 s after a key-off and
 * starts again 0.30-1.86 s after a key-on (VALIDATION 7, the key-on timing
 * sweep), and in some key-ons only after the contactors close. A hearing from
 * before the key-off says nothing about the inverter now, so going live with
 * either flag still true would abort on GI_ABORT_INVERTER_LOST (or a trip 5
 * stale_rpm) the instant the inhibit went live -- bug 2 from 2026-09-19
 * reintroduced through a different door.
 *
 * Statistics are deliberately NOT reset: tx_ok and the histograms span the
 * device's whole powered life, and a re-key is not a new measurement.
 */
void gi_inh_key_on(gi_inhibit_t *inh, int64_t now, gi_events_t *ev)
{
    /*
     * The once-heard flags of trips 3 and 5, BEFORE the "nothing was
     * latched" return (spec 7.1, "Every key-on resets the once-heard rules";
     * user 2026-12-08, Q39). With them below the return, as before 2026-12-08
     * (gate review F2), a device armed and not live that heard 0x471, then
     * sat through a key cycle with nothing latched, latched "inverter lost"
     * when it went live if 0x471 had not yet returned. Like the error history,
     * they are not about a latch: they record what the bus did, and spec 7
     * ties them to the later of the last arm and the last key-on.
     */
    inh->fb_ever       = false;
    inh->rpm_ever      = false;

#if GI_FORCE_INHIBIT
    /*
     * Spec 6.5: every key-on turns force-inhibit off (Q88), latched or not, so
     * each drive starts with the normal M-mode release. Above the return for
     * the same reason as the clear before it: it is not about a latch.
     */
    inh->force_inhibit = false;
#endif

    /*
     * Spec 6.7: every key-on turns the hold off, latched or not, so each key
     * cycle starts with the 6.6 release. Above the return for the reason
     * force-inhibit's clear is.
     */
    inh->hold = false;

    if (!inh->abort_latched && !inh->disabled)
    {
        return;                 /* nothing was latched */
    }

    gi_ev_add(ev, now, GI_EV_KEY_CLEAR, (int32_t)inh->abort_reason,
              (int32_t)inh->disable_code, 0);

    inh->abort_latched = false;
    inh->abort_reason  = GI_ABORT_NONE;
    inh->disabled      = false;
    inh->disable_code  = GI_DISABLE_NONE;
    inh->soc_low_count = 0;

    /*
     * Spec 6.2: the SoC-valid marker is cleared on every key-on latch clear.
     *
     * Deliberately inside the "something was latched" branch, which is the
     * literal rule and also the right behaviour. A re-key where the BMS
     * actually slept has already cleared the marker through staleness
     * (gi_inh_soc_marker_tick()); a re-key quick enough that it did not sleep leaves
     * genuinely valid readings, and spec 6.2 says the contactors merely
     * opening does not invalidate them. What this covers is the case where a
     * latch is being lifted: the device is about to re-enter the gate, and it
     * must not do so on a reading it accepted before the key cycle.
     *
     * The cost when the contactors are still closed is about 100 ms -- the
     * marker re-sets on the next 0x440 (~20 Hz) and soc_since_valid on the
     * next 0x411 (~20 Hz).
     */
    inh->soc_valid       = false;
    inh->soc_since_valid = false;

    inh->inhibit_live  = false;
    inh->arm_block     = GI_BLOCK_GATE_NOT_EVALUATED;
    inh->rpm_over      = false;
    inh->rpm_over_since = 0;
    /*
     * The once-heard flags fb_ever and rpm_ever were cleared earlier in this
     * function, above the "nothing was latched" return, and the trip 6 error
     * history by gi_ic_key_on(), because spec 7 and 7.1 make them unconditional
     * on the key transition. They are deliberately NOT repeated here.
     */
}

/*
 * Spec 7: may the inhibit go live right now? Every check is against FRESHNESS
 * as well as value -- a silent bus otherwise answers every question you ask
 * it, and answers them all reassuringly.
 */
/*
 * Spec 7's arm gate. Every condition must hold before the inhibit goes live.
 *
 * The checks below are NOT in the spec's numbered order, and that is on
 * purpose: the order decides which reason gets reported when several conditions
 * fail at once, so reordering it would rewrite arm_block in a pile of goldens
 * without changing whether anything goes live. The mapping is:
 *
 *   spec 1 (0x051 fresh)          first check
 *   spec 3 (0x617 fresh, no fault) second and third
 *   spec 4 (0x639 fresh)           fourth
 *   spec 11 (0x5A0 fresh, then     directly after spec 4 (the spec's order)
 *    B5 below 90 unless held)
 *   spec 5 (generator stopped)     fifth
 *   spec 6 (VCM not asking)        sixth and seventh
 *   spec 7 (not 0x10-suppressed)   eighth
 *   spec 2 (contactors + 0x411)    second to last
 *   spec 9 (receive queue drained) last, and last on purpose: see there
 *   spec 8 (no latch)              not here -- gi_tick() does not call this
 *                                  function at all while a latch is set
 *
 * Conditions 1, 10 and 9 are facts about the link and the device, not about
 * the inhibit: gi_ic_link_up(), boot_writes_done() and rx_drained() say them.
 */
bool gi_inh_gate_ok(gi_inhibit_t *inh, const gi_signals_t *sig,
                    const gi_config_t *cfg, int64_t now,
                    bool boot_writes_done, bool rx_drained)
{
    const int64_t w = (int64_t)cfg->fresh_us;

    if (!gi_ic_link_up(sig, cfg, now))
    {
        inh->arm_block = GI_BLOCK_NO_FRESH_CMD;
        return false;
    }
    /*
     * 0x471 and 0x054 are deliberately NOT required here, and that is a
     * correction (2026-09-19) rather than an omission.
     *
     * Measured across key-ons in the corpus (VALIDATION 7, the key-on timing
     * sweep, 2026-12-08; it corrected an earlier "~28 s" that ran from the
     * bus wake): the GENE family (0x471, 0x054) appears 0.30-1.86 s after
     * key-on, in some key-ons 0.13-0.43 s after the contactors close, and on
     * the U0120 days not at all. Requiring them to arm would mean the inhibit
     * went live later than it could at best and never at worst.
     *
     * It is also self-defeating: requiring fresh 0x471 means arming only once
     * the inverter is powered, which is the neighbourhood of the state spec 7
     * explicitly refuses to arm into. Their absence is positive evidence the
     * generator is NOT running.
     *
     * Spec 7 lists 0x471 only as a DISARM condition -- "disarm if the
     * inverter goes quiet (0x471 stops)" -- and "stops" presupposes it was
     * going. The runtime trip below honours that by firing only once it has
     * been seen.
     */
    /*
     * Spec 7 condition 3 (review B2/B3). Freshness FIRST, then the value: a
     * never-seen 0x617 used to read as "no fault" because vcm_fault is
     * initialised to 0xC8, which is a silent bus answering a safety question
     * in the reassuring direction. 0x617 is the tightest signal here against
     * the 0.5 s window -- 4 Hz, worst measured gap 308 ms -- so this is the
     * condition most likely to block on a marginal bus, which is the intended
     * direction.
     */
    /* 0x617 on its own 1.0 s window -- spec 7 "Freshness". */
    if (!gi_sig_fresh(sig->have_fault, sig->seen_fault, now,
                      (int64_t)cfg->fault_fresh_us))
    {
        inh->arm_block = GI_BLOCK_NO_FRESH_FAULT;
        return false;
    }
    if (sig->vcm_fault == GI_FAULT_ACTIVE)
    {
        inh->arm_block = GI_BLOCK_VCM_FAULT;
        return false;
    }
    /*
     * Spec 7 condition 4: 0x639 fresh, so the section 6.1 M-mode release is
     * evaluating a real reading rather than last_shift_pos's 0xFF sentinel.
     */
    if (!gi_sig_fresh(sig->have_shift, sig->seen_shift, now, w))
    {
        inh->arm_block = GI_BLOCK_NO_FRESH_SHIFT;
        return false;
    }
    /*
     * Spec 7 condition 11 (added 2026-12-15, user, Q96): 0x5A0 fresh, so the
     * 6.6 failed-start release is evaluating a real reading. Directly after
     * condition 4, as the spec's check order says: both are a release's
     * source signal.
     *
     * With no B5 seen since boot (every 0x5A0 so far too short to carry it,
     * or none), there is no latest B5, so condition 11 fails here too, with
     * the same block, whether or not the hold is on: the device must not
     * inhibit while it cannot see the count (reviewer, 2026-12-16, on the
     * Q103/Q104 batch).
     */
    if (!gi_sig_fresh(sig->have_failcount, sig->seen_failcount, now,
                      cfg->failcount_fresh_us)
        || !sig->have_fail_count_val)
    {
        inh->arm_block = GI_BLOCK_NO_FRESH_FAILCOUNT;
        return false;
    }
    /*
     * Condition 11's second half (added 2026-12-16, user, Q104): the latest
     * B5 below 90, unless the hold (6.7) is on. After a key-on with B5 still
     * 90 or more, the device must not go live before the next 0x5A0 latches
     * 6.6. "Latest" is the last 0x5A0 long enough to carry B5; the frame is
     * fresh by the check above, and a B5 has been seen.
     */
    if (!inh->hold && sig->last_fail_count >= cfg->fail_count_release)
    {
        inh->arm_block = GI_BLOCK_FAIL_COUNT_HIGH;
        return false;
    }
    /*
     * Refuse while the generator is already running or the VCM is asking for
     * torque. Taking over a loaded generator and commanding zero sheds the
     * engine's whole load in one frame -- a load dump on a running engine,
     * and the wrong way to find out whether the mechanism works. The only
     * transition this arms into is "engine off, VCM tries to start it, we
     * stop it".
     *
     * Only meaningful if 0x054 is actually arriving. A stale reading cannot
     * say the generator is running -- but nor can it say it is stopped, so
     * this leans on the GENE family's silence being evidence of an unpowered
     * inverter rather than trusting a last-known value.
     */
    if (gi_sig_fresh(sig->have_rpm, sig->seen_rpm, now, w)
        && sig->gene_rpm >= cfg->start_abort_rpm)
    {
        inh->arm_block = GI_BLOCK_GEN_RUNNING;
        return false;
    }
    if (sig->vcm_rpm_ref >= 0)
    {
        inh->arm_block = GI_BLOCK_VCM_REQ_ENGINE;
        return false;
    }
    if (sig->vcm_torque != 0)
    {
        inh->arm_block = GI_BLOCK_VCM_TORQUE;
        return false;
    }
    if (inh->shutdown_suppressed)
    {
        inh->arm_block = GI_BLOCK_SHUTDOWN_CMD;
        return false;
    }
    /*
     * Spec 7 condition 2, spec 6.2 (review A1). The main contactors must
     * report closed and an 0x411 that counts must have arrived since (past
     * the BMS wake guard, non-zero; Q41), so the inhibit never goes live on a
     * SoC the BMS has not published since waking. During the guard this
     * reads 9 (diag schema 10).
     *
     * This costs nothing in coverage: the engine is cranked by the HV
     * generator inverter, which cannot run with the contactors open, so there
     * is no start to inhibit before the close. What it buys is that the
     * low-SoC release -- which latches for the whole drive -- is never decided
     * by a wake reading. Measured on vtrux_20260513_174225_T4: 0x411 comes
     * back at 202.289 s reading 18.77 % against a real 24.41 %, and
     * bcm_mainc_stat does not reach 11 until 203.459 s, so all 24 false
     * readings fall outside the marker.
     *
     * The staleness half of the marker is gi_inh_soc_marker_tick()'s;
     * the reason this is only a gate check is that the marker must also stop
     * SoC from voting, which it does in disable_monitor().
     */
    if (!inh->soc_valid || !inh->soc_since_valid)
    {
        inh->arm_block = GI_BLOCK_NO_SOC_VALID;
        return false;
    }
    /*
     * ...and the latest reading that counts must be 21.00 % or more (spec 7
     * condition 2, 6.2; added 2026-12-08, user, F7). One reading, no
     * debounce: a refusal to go live latches nothing, so there is nothing to
     * protect against a single low sample. Without it the device went live
     * at the first counting 0x411 while the release latched only at the
     * fifth, about 0.2 s later, and inhibited a low pack in that window (gate
     * review F7).
     *
     * Same threshold as the release (cfg.soc_min_raw), same comparison: a
     * reading below it blocks, one at it passes.
     *
     * Directly after the "no reading yet" test, since it is the same
     * condition's SoC half; the contactors' current reading follows.
     */
    if (inh->soc_gate_raw < cfg->soc_min_raw)
    {
        inh->arm_block = GI_BLOCK_SOC_LOW;
        return false;
    }
    /*
     * ...and the contactors must read closed NOW, not merely have done
     * (user, 2026-09-25, resolving spec 6.2 against spec 7 condition 2).
     *
     * The marker deliberately survives the contactors opening while the BMS
     * stays awake -- no wake has happened, so the readings are still good, and
     * that is spec 6.2's rule for the VALIDITY of a reading. But validity is
     * not permission: with the contactors open there is no HV, the inverter
     * cannot crank, and an arm evaluated in that window (a POST during a
     * key-off with the BMS still talking) would go live with nothing to
     * inhibit. Spec 7 is the stricter of the two and it wins.
     *
     * Freshness comes free: gi_inh_soc_marker_tick() clears the marker on a stale
     * 0x440 and runs earlier in the same gi_tick(), so reaching here with
     * soc_valid set means 0x440 was fresh this tick. The reading is what still
     * has to be tested.
     */
    if (sig->mainc_stat != GI_MAINC_CLOSED_DRIVE
        && sig->mainc_stat != GI_MAINC_CLOSED_CHARGE)
    {
        inh->arm_block = GI_BLOCK_CONTACTORS_OPEN;
        return false;
    }
    /*
     * SPEC 7 CONDITION 10, THE BOOT'S FLASH WRITES ARE DONE (user,
     * 2026-12-08, Q43; 5.1 item 3): the running image is not pending verify
     * (9.1), and no radio calibration store is still to come. Spec 5.1 item 3
     * allows both writes after an arm, before going live, so the device waits
     * them out here. gen_inhibit.c works out the flag (boot_writes_pending);
     * the core only refuses while it is set.
     *
     * After the truck's conditions and before condition 9, which stays last:
     * like condition 9 it is about this device, not the truck, and it lasts
     * about 1 s on the first boot after an OTA load and nothing on any other.
     */
    if (!boot_writes_done)
    {
        inh->arm_block = GI_BLOCK_BOOT_WRITES;
        return false;
    }
    /*
     * SPEC 7 CONDITION 9, the receive queue is drained (user, 2026-10-10).
     * Going live with frames still queued answers commands the VCM has
     * already passed: the first frames we send carry stale counters, and the
     * device scores its own answers as on time because it judges the deadline
     * at the dequeue and the dequeue lags the arrival by the backlog (trip 7,
     * "What the device can see of lateness").
     *
     * LAST, so it never masks another reason. Every condition above is a fact
     * about the truck that a human reads off arm_block and acts on; this one
     * is about us, it is expected to be true within a few milliseconds, and
     * reporting it ahead of, say, open contactors would send someone looking
     * at the wrong thing.
     *
     * Spec 3's wake on a mode change removes the two measured causes of a
     * backlog at this moment (a re-arm from OBSERVE, an auto-arm boot). This
     * is the backstop for every other cause -- WiFi or lwIP preemption at our
     * own priority -- which is why it stays even though the wake landed in
     * the same batch.
     *
     * A backlog that builds once live is NOT this condition's business: trip
     * 7 owns that, and the gate is not re-run.
     */
    if (!rx_drained)
    {
        inh->arm_block = GI_BLOCK_RX_NOT_DRAINED;
        return false;
    }
    inh->arm_block = GI_BLOCK_NONE;
    return true;
}

/* Is a release or an abort latched? If so, the gate must not run. */
bool gi_inh_latched_off(gi_inhibit_t *inh)
{
    if (!inh->disabled && !inh->abort_latched)
    {
        return false;
    }
    /*
     * Latched off. latch_disable() and gi_inh_abort() both already
     * cleared the live flag at the instant of the latch; this covers the
     * other route to the same state -- re-arming while a release is still
     * latched, where gi_reset_stats() would otherwise leave arm_block
     * reading "gate not yet evaluated" and hide the reason the gate will
     * never run. Belt and braces on the flag too, since it is
     * load-bearing.
     *
     * A section 6 disable outranks a section 7 abort in the reporting
     * when both are set: it is the one that a key-on used to be unable to
     * clear, and it is the one a human has to act on.
     */
    inh->inhibit_live = false;
    inh->arm_block = inh->disabled ? GI_BLOCK_DISABLED : GI_BLOCK_ABORTED;
    return true;
}

/* The gate has passed and nothing tripped at it. */
void gi_inh_go_live(gi_inhibit_t *inh, int64_t now, gi_events_t *ev)
{
    inh->inhibit_live = true;
    inh->rpm_over = false;
    inh->rpm_over_since = 0;
    inh->abort_reason = GI_ABORT_NONE;
    gi_ev_add(ev, now, GI_EV_INHIBIT_LIVE, 0, 0, 0);
}

/* Trip 1, judged before the link's trip 2. True if it tripped. */
bool gi_inh_fault_trip(gi_inhibit_t *inh, const gi_signals_t *sig,
                       int64_t now, gi_events_t *ev)
{
    if (sig->vcm_fault == GI_FAULT_ACTIVE)
    {
        gi_inh_abort(inh, GI_ABORT_VCM_FAULT, now, ev);
        return true;
    }
    return false;
}

/* Trips 5, 3 and 4, judged after the link's trip 2. True if one tripped. */
bool gi_inh_trips(gi_inhibit_t *inh, const gi_signals_t *sig,
                  const gi_config_t *cfg, int64_t now, gi_events_t *ev)
{
    const int64_t w = (int64_t)cfg->fresh_us;

    /*
     * Spec 7 trip 5 (review B3, option c). A stale interlock signal while live
     * is a LATCHED abort.
     *
     * The user's reasoning for that severity: if the VCM or the BMS genuinely
     * goes offline the truck stops, or the inhibitor has lost the truck --
     * either way there is nothing left to protect by continuing to transmit a
     * real 0x051 built from readings we can no longer see.
     *
     * ORDER MATTERS HERE, and not for correctness but for what a log says.
     * This runs AFTER the 0x617-fault and 0x051-link tests, so a whole
     * bus going away is still reported as link loss rather than as whichever
     * signal this function happens to check first. At the end of a drive the
     * BMS stops ~0.26 s after the key reads 0, so on a healthy truck this trip
     * is usually beaten to it by the inverter-lost trip (measured on
     * vtrux_20260513_174225_T4: inverter lost at 168.071 s, 0x440 stale at
     * 168.18 s) -- whichever fires, the next key-on clears it.
     *
     * 0x054 carries the once-heard qualification; the other five cannot be
     * never-seen while live, because the arm gate requires all of them.
     */
    if (!gi_sig_fresh(sig->have_soc, sig->seen_soc, now, w)
        && gi_sig_alive_since(sig, sig->have_soc, sig->seen_soc, w))
    {
        gi_inh_abort(inh, GI_ABORT_STALE_SOC, now, ev);
        return true;
    }
    if (!gi_sig_fresh(sig->have_cont, sig->seen_cont, now, w)
        && gi_sig_alive_since(sig, sig->have_cont, sig->seen_cont, w))
    {
        gi_inh_abort(inh, GI_ABORT_STALE_CONTACTOR, now, ev);
        return true;
    }
    /*
     * 0x617 on its own 1.0 s window, BOTH here and in the evidence test. The
     * rule is "an 0x051 arrived after this signal's window expired", so the
     * window used to judge staleness and the window used to judge the
     * evidence have to be the same one -- mixing them would ask for an 0x051
     * after 0.5 s while calling the signal stale at 1.0 s, which is a
     * different and much weaker rule than the spec states.
     */
    if (!gi_sig_fresh(sig->have_fault, sig->seen_fault, now,
                      (int64_t)cfg->fault_fresh_us)
        && gi_sig_alive_since(sig, sig->have_fault, sig->seen_fault,
                              (int64_t)cfg->fault_fresh_us))
    {
        gi_inh_abort(inh, GI_ABORT_STALE_FAULT, now, ev);
        return true;
    }
    if (!gi_sig_fresh(sig->have_shift, sig->seen_shift, now, w)
        && gi_sig_alive_since(sig, sig->have_shift, sig->seen_shift, w))
    {
        gi_inh_abort(inh, GI_ABORT_STALE_SHIFT, now, ev);
        return true;
    }
    /*
     * 0x5A0, the failed-start count (spec 7 trip 5, added 2026-12-15, user,
     * Q96): the device can no longer see the count the 6.6 release reads.
     * On its own 1.0 s window (Q98), in the stale test and the evidence test
     * alike, for the reason given at 0x617's above. Never-seen cannot reach
     * here while live, because gate condition 11 requires it.
     */
    if (!gi_sig_fresh(sig->have_failcount, sig->seen_failcount, now,
                      cfg->failcount_fresh_us)
        && gi_sig_alive_since(sig, sig->have_failcount, sig->seen_failcount,
                              cfg->failcount_fresh_us))
    {
        gi_inh_abort(inh, GI_ABORT_STALE_FAILCOUNT, now, ev);
        return true;
    }
    /*
     * "Disarm if the inverter goes QUIET (0x471 STOPS)" -- so this can only
     * fire once 0x471 has actually been heard. Without fb_ever the trip would
     * fire the instant we went live on a bus whose inverter has not started
     * sending yet. Timed from key-on, 0x471 starts 0.30-1.86 s after it, in
     * some key-ons 0.13-0.43 s after the contactors close, and on the U0120
     * days not at all (VALIDATION 7, the key-on timing sweep, 2026-12-08). It
     * stops 0.15-0.36 s after a key-off. Never-seen is not the same as
     * stopped. "Heard" means since the later of the last arm and the last
     * key-on (spec 7 trip 3, user 2026-12-08, Q39): gi_reset_stats() and
     * gi_inh_key_on() reset fb_ever.
     *
     * 0x051 is known fresh by this point, AND gi_sig_alive_since() requires an
     * 0x051 to have arrived after 0x471's window closed -- so this is
     * unambiguously the inverter specifically dropping off a live bus, the
     * alarming case and the distinction the laptop tool could not make.
     *
     * The freshness test alone was not enough, and that is not theoretical
     * even here where both signals run at ~100 Hz: if 0x471's last frame
     * straddles a tick boundary before 0x051's, a whole-bus loss reports the
     * inverter. Rarer than the 0x617 case that prompted the rule, same shape.
     */
    if (inh->fb_ever && !gi_sig_fresh(sig->have_fb, sig->seen_fb, now, w)
        && gi_sig_alive_since(sig, sig->have_fb, sig->seen_fb, w))
    {
        gi_inh_abort(inh, GI_ABORT_INVERTER_LOST, now, ev);
        return true;
    }

    /*
     * 0x054 IS CHECKED AFTER 0x471, AND THE ORDER IS THE RULE.
     *
     * Spec 7, trip 5, decided by the user 2026-09-25: when the GENE family
     * goes quiet TOGETHER -- 0x054 and 0x471 both stale -- it is reported as
     * trip 3, inverter lost, and not as a stale 0x054. A stale 0x054 is trip 5
     * only while 0x471 is still fresh.
     *
     * Checking 0x471 first is the whole implementation. Both frames run at
     * ~100 Hz off the same module, so when the inverter drops they expire
     * within a tick of each other and WHICHEVER TEST RAN FIRST WON -- which
     * made the reported reason depend on nothing but which frame happened to
     * arrive last. The two identical end-of-drive events in replay-rekey-long
     * reported one each, from the same capture, for the same physical event.
     *
     * Trip 3 is the better of the two answers: 0x471 stopping IS the inverter
     * going away, whereas 0x054 stopping is a symptom of it. A reader who sees
     * "generator speed lost" has to work out that the inverter went with it.
     */
    if (inh->rpm_ever && !gi_sig_fresh(sig->have_rpm, sig->seen_rpm, now, w)
        && gi_sig_alive_since(sig, sig->have_rpm, sig->seen_rpm, w))
    {
        gi_inh_abort(inh, GI_ABORT_STALE_RPM, now, ev);
        return true;
    }

    /*
     * Note this reads gene_rpm WITHOUT a freshness test, where the arm gate
     * above tests freshness. That asymmetry is pre-refactor behaviour and is
     * preserved deliberately rather than tidied: once live, the last known
     * "the engine is turning" is the conservative reading, and whole-bus loss
     * has already been handled above. Flagged in the verification table as
     * something to confirm on the bench rather than assume.
     */
    if (sig->gene_rpm >= cfg->start_abort_rpm)
    {
        if (!inh->rpm_over)
        {
            inh->rpm_over = true;
            inh->rpm_over_since = now;
        }
        else if (now - inh->rpm_over_since > cfg->rpm_debounce_us)
        {
            gi_inh_abort(inh, GI_ABORT_ENGINE_TURNING, now, ev);
            return true;
        }
    }
    else
    {
        inh->rpm_over = false;
        inh->rpm_over_since = 0;
    }
    return false;
}

/* The answer to the 0x051 just taken: zero torque while live, else none. */
gi_answer_t gi_inh_answer(const gi_inhibit_t *inh, const gi_signals_t *sig,
                          const gi_config_t *cfg, int64_t now)
{
    /*
     * Spec 7.1 rule 1 adds gi_sig_key_on() to this chain, and abort_latched
     * beside `disabled` for the same reason that term is there: inhibit_live
     * is already false in both cases, but a one-term margin that depends on
     * the order of a boolean expression is exactly what a later edit breaks
     * silently.
     *
     * The key gates ONLY this -- the real 0x051 onto a live powertrain bus.
     * It does not gate the 0x7F0 timing probe or the 0x7F1-0x7F3 diag pages:
     * those are IDs nothing on the truck consumes, and silencing the diag
     * heartbeat at key-off would take away the telemetry precisely when the
     * end-of-drive behaviour this rule exists for is happening.
     */
    return (!inh->disabled && !inh->abort_latched
            && !inh->shutdown_suppressed && inh->inhibit_live
            && gi_sig_key_on(sig, now, (int64_t)cfg->fresh_us))
           ? GI_ANSWER_ZERO_TORQUE : GI_ANSWER_NONE;
}
