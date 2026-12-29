/*
 * gi_inhibit -- layer 4 of the core: the inhibit module.
 *
 * When to command zero torque, and when to stop: the arm gate, trips 1, 3, 4
 * and 5, the section 6 releases, the hold and the key rules. It reads the
 * truck's signals (layer 3) and the config, and answers each 0x051 for the
 * intercept (layer 2). It holds the one latch and reason, also for a trip the
 * intercept reports.
 */
#ifndef GI_INHIBIT_H
#define GI_INHIBIT_H

#include "gi_types.h"
#include "gi_signals.h"
#include "gi_intercept.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ----------------------------------------------------------------- state -- */

/*
 * LAYER 4, THE INHIBIT MODULE: the arm gate's answer, the latches (section 6
 * and section 7), the hold, and what the rules behind them remember.
 */
typedef struct
{
    /*
     * --- latched disable (section 6) ---
     * Survives arm cycles and does not survive a reboot. Since spec 7.1 it is
     * also cleared by a key-off -> key-on transition (gi_inh_key_on()), which is
     * the only thing besides a power cycle that clears it -- SoC recovering or
     * M mode being deselected does not.
     */
    bool         disabled;
    gi_disable_t disable_code;
    uint32_t     soc_raw;           /* last valid SoC, percent * 100 */
    uint32_t     soc_low_count;
    uint8_t      last_shift_pos;    /* 0xFF = never seen */
    /*
     * Spec 6.7, the hold (user, 2026-12-16, Q99 to Q104), in every build:
     * while set, 0x5A0 B5 at 90 or more does not latch the 6.6 release, and
     * gate condition 11 does not refuse on it. Off at boot (gi_init() zeroes
     * the struct), set and cleared only by gi_set_hold(), on a request, and
     * cleared at every key-off -> key-on (gi_inh_key_on()). Nothing sets it
     * automatically. An arm or a re-arm leaves it alone. It clears no latch:
     * a 6.6 latch already set stays. No trip reads it.
     */
    bool         hold;
#if GI_FORCE_INHIBIT
    /*
     * Spec 6.5, force-inhibit, in the forceinh test build only: while set,
     * shift_lever_pos 4 does not latch the 6.1 release. Off at boot (gi_init()
     * zeroes the struct), set and cleared only by gi_set_force_inhibit(), and
     * cleared at every key-off -> key-on (gi_inh_key_on()). An arm or a re-arm
     * leaves it alone. Only disable_monitor()'s M-mode test reads it: no trip
     * does, so a miss still stands down (spec 6.5, user, 2026-12-13; trip 4,
     * the engine turning, ends a forced inhibit and latches). Not in any
     * other build, so the prod image's struct and
     * code are as they were (spec 6.5, "must not change the prod image's code
     * hash").
     */
    bool         force_inhibit;
#endif

    /*
     * --- the SoC-valid marker (spec 6.2, review A1) ---
     *
     * WHY IT EXISTS. 0x411 is wrong for about a second every time the BMS
     * wakes: 113 of 114 corpus wakes open on a false value, 112 of them LOW by
     * a median 13.8 %, correcting 0.32-1.15 s later. A release that latches
     * for the rest of the drive cannot be allowed to run on that. The spec
     * used to call 0x411 "valid during startup"; that is withdrawn.
     *
     * WHY THE CONTACTORS ARE THE GATE and not a timer: in all 103 scanned
     * wakes where the contactors closed, SoC had already corrected BEFORE the
     * first closed state -- 0 after, smallest margin 0.07 s -- and the
     * correction lands at ~1.03 s even where they never close, so the two are
     * independent. Gating on the close makes a wake reading unusable by
     * construction rather than by a timing window, and costs nothing: the
     * engine is cranked by the HV generator inverter, so no start is possible
     * before the contactors close and there is nothing to inhibit until then.
     *
     * soc_valid       -- set by a closed bcm_mainc_stat, cleared when 0x411 or
     *                    0x440 stops being fresh (the BMS went away, so its
     *                    next reading is a wake reading), on every key-on
     *                    latch clear, and at init.
     * soc_since_valid -- an 0x411 that counts (below) has arrived since it
     *                    was set. The arm gate
     *                    needs this as well, so the inhibit never goes live on
     *                    a close with no reading behind it.
     */
    bool         soc_valid;
    bool         soc_since_valid;

    /*
     * --- the BMS wake guard (spec 6.2, added 2026-12-08, user, Q41) ---
     *
     * The BMS wakes at the first 0x411 received after boot or after 0x411 was
     * not fresh. A reading received less than cfg.soc_wake_guard_us (1.5 s)
     * after that counts toward nothing: not the low-SoC release, not the
     * gate. The contactor rule above alone held only because the correction
     * has always come before the close, by as little as 0.035 s
     * (VALIDATION 6.2, the key-on timing sweep).
     *
     * A reading COUNTS when the marker is set, it arrived at least the guard
     * after soc_wake_at, and (for the gate) it carries a non-zero raw value
     * (spec 6.2: "A raw 0 never counts"). soc_since_valid now means "a
     * reading that counts has arrived since the marker was set".
     *
     * soc_wake_at  -- arrival time of the 0x411 that woke the BMS.
     * soc_gate_raw -- the latest reading that counts; spec 7 condition 2
     *                 needs it at 21.00 % or more (F7). Meaningful only
     *                 while soc_since_valid is set.
     */
    int64_t      soc_wake_at;
    uint32_t     soc_gate_raw;

    /* --- non-latching shutdown suppression (section 6.3) --- */
    bool shutdown_suppressed;

    /* --- interlocks (section 7) --- */
    bool       inhibit_live;
    gi_block_t arm_block;
    gi_abort_t abort_reason;    /* the first trip's, until the latch clears */
    /*
     * Spec 7.1. A section 7 abort used to set mode = GI_OFF, and that made
     * rule 2 unimplementable: the worker's OFF branch does not receive, so a
     * device that had aborted could never see the key come back. The abort is
     * a LATCHED STAND-DOWN now, the same shape as the section 6 `disabled`
     * latch beside it -- the mode is left alone, the worker keeps receiving,
     * and nothing transmits because inhibit_live is false and the gate will
     * not run while this is set. What is latched has not weakened; what has
     * changed is that the device stays awake to hear the key.
     */
    bool       abort_latched;

    /*
     * 0x471 heard since the later of the last arm and the last key-on (spec 7
     * trip 3; user 2026-12-08, Q39). Reset by gi_reset_stats() and at every
     * key-off -> key-on in gi_inh_key_on(), latched or not.
     */
    bool    fb_ever;
    /*
     * Spec 7 trip 5. 0x054 gets the same once-heard qualification as 0x471:
     * the GENE family is legitimately absent until the inverter wakes
     * (0.30-1.86 s after key-on, VALIDATION 7, the key-on timing sweep; never
     * on the U0120 days), so a never-seen-is-stale rule would reintroduce bug
     * 2 of 2026-09-19 through a second door. Reset with fb_ever: at every arm
     * and every key-on.
     */
    bool    rpm_ever;
    bool    rpm_over;   int64_t rpm_over_since;
} gi_inhibit_t;

/* ------------------------------------------------------------- functions -- */

/* A new arm; at boot, after the first arm; into OFF; a key-off -> key-on. */
void gi_inh_arm(gi_inhibit_t *inh);
void gi_inh_init(gi_inhibit_t *inh);
void gi_inh_off(gi_inhibit_t *inh);
void gi_inh_key_on(gi_inhibit_t *inh, int64_t now, gi_events_t *ev);

/* Every received frame, after gi_sig_take(); then every received 0x051. */
void gi_inh_take(gi_inhibit_t *inh, const gi_signals_t *sig,
                 const gi_config_t *cfg, uint32_t id, uint8_t dlc,
                 const uint8_t *data, const gi_sig_news_t *news,
                 int64_t now, gi_events_t *ev);
void gi_inh_take_command(gi_inhibit_t *inh, uint8_t dlc,
                         const uint8_t *data, int64_t now,
                         gi_events_t *ev);

/* The answer to the 0x051 just taken. */
gi_answer_t gi_inh_answer(const gi_inhibit_t *inh, const gi_signals_t *sig,
                          const gi_config_t *cfg, int64_t now);

/* Every armed loop: the SoC-valid marker's staleness half (spec 6.2). */
void gi_inh_soc_marker_tick(gi_inhibit_t *inh, const gi_signals_t *sig,
                            const gi_config_t *cfg, int64_t now,
                            gi_events_t *ev);

/* Not live: a latch keeps the gate from running; the gate; then live. */
bool gi_inh_latched_off(gi_inhibit_t *inh);
bool gi_inh_gate_ok(gi_inhibit_t *inh, const gi_signals_t *sig,
                    const gi_config_t *cfg, int64_t now,
                    bool boot_writes_done, bool rx_drained);
void gi_inh_go_live(gi_inhibit_t *inh, int64_t now, gi_events_t *ev);

/* Live: trip 1, then trips 5, 3 and 4. True if one tripped. */
bool gi_inh_fault_trip(gi_inhibit_t *inh, const gi_signals_t *sig,
                       int64_t now, gi_events_t *ev);
bool gi_inh_trips(gi_inhibit_t *inh, const gi_signals_t *sig,
                  const gi_config_t *cfg, int64_t now, gi_events_t *ev);

/* The one latch, for a trip of this module or one the intercept reports. */
void gi_inh_abort(gi_inhibit_t *inh, gi_abort_t why, int64_t now,
                  gi_events_t *ev);

#ifdef __cplusplus
}
#endif

#endif /* GI_INHIBIT_H */
