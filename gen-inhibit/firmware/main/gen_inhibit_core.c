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

static void ev_add(gi_events_t *ev, int64_t t, gi_event_kind_t k,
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

/* ------------------------------------------------------------ extractors -- */

int32_t gi_le16c(const uint8_t *d, int32_t zero)
{
    return (int32_t)((uint32_t)d[0] | ((uint32_t)d[1] << 8)) - zero;
}

uint8_t gi_mainc_stat(const uint8_t *d)
{
    /*
     * bcm_mainc_stat: 4-bit unsigned at bit 2 of B0, Intel (epri-pt-bus.dbc,
     * EPRI_BCM_Data2_0440). Cross-checked against cantools over 15,188 real
     * frames by artifacts/gen-inhibit/contactor_state_check.py, which also
     * shows the whole close sequence the truck walks through:
     * 0 ALL_OPEN -> 2 CLOSE_MAINR -> 5 CLOSE_MAINN -> 7 WAIT_PRECHARGE ->
     * 8 CLOSE_MAINP -> 9 OPEN_MAINR -> 11 MAIN_PN_CLOSED_DRIVE, and
     * 13 SHUTDOWN_REQUEST -> 14 ALL_OPEN_SHUTDOWN on the way down.
     */
    return (uint8_t)((d[0] >> 2) & 0x0F);
}

uint32_t gi_soc_raw(const uint8_t *d)
{
    /* BMS_SoC_HiRes: 14-bit big-endian at bit 7, scale 0.01 %. */
    return ((uint32_t)d[0] << 6) | (uint32_t)(d[1] >> 2);
}

uint8_t gi_shift_pos(const uint8_t *d)
{
    return (uint8_t)((d[6] >> 4) & 0x07);
}

uint8_t gi_ctr(const uint8_t *d)
{
    return (uint8_t)(d[5] & 0x0F);
}

/*
 * A one-bit extractor looks too simple to be worth naming, and that is the
 * argument for naming it: it is a hand transcription of `SG_ IgnitionKeyState
 * : 4|1@1+`, and an off-by-one in a bit position is exactly the class of
 * error every other test in this suite would agree with. Exposed so
 * test_signals.py can put it against cantools like the other four.
 */
bool gi_key_bit(const uint8_t *d)
{
    return (d[0] & GI_KEY_ON_MASK) != 0;
}

/* ------------------------------------------- layer 3: the truck's signals -- */

static void gi_sig_init(gi_signals_t *sig)
{
    sig->vcm_fault  = 0xC8;             /* no fault */
    sig->mainc_stat = GI_MAINC_NEVER_SEEN;
}

/* Heard, and within `window_us` of now. */
static bool gi_sig_fresh(bool have, int64_t stamp, int64_t now, int64_t window_us)
{
    /*
     * Plain signed comparison, deliberately. See the time note in the header:
     * this is int64 microseconds and does not wrap, so the unsigned-
     * subtraction idiom the interposer core needs would be wrong here.
     */
    return have && (now - stamp) < window_us;
}

/* The key reads ON right now: value and freshness. */
static bool gi_sig_key_on(const gi_signals_t *sig, int64_t now, int64_t window_us)
{
    /*
     * Spec 7.1 rule 1, and note the order of the two terms is immaterial --
     * both must hold. Never-seen reads OFF, which is the conservative answer
     * and the literal spec: a device that has not heard 0x592 has not read
     * the key on, so it does not transmit. That is not a hypothetical on the
     * truck (0x592 was present in 1045 of 1045 powertrain epochs), but it IS
     * the state a partial bench bus produces, which is why every synthetic
     * scenario now carries a key train.
     */
    return sig->key_on
        && gi_sig_fresh(sig->have_key, sig->seen_key, now, window_us);
}

/*
 * Spec 7's EVIDENCE RULE for trips 3 and 5 (decided 2026-09-25).
 *
 * A signal going stale counts as that signal being lost only if an 0x051 has
 * arrived AFTER its freshness window expired -- i.e. the bus was demonstrably
 * alive at the moment the missing signal should have been there.
 *
 * WITHOUT IT, A WHOLE-BUS LOSS IS ALWAYS MISREPORTED. One 0.5 s window across
 * signals of different cadence means the SLOWEST expires first when everything
 * stops together: 0x617 runs at 4 Hz, so its last frame precedes 0x051's by up
 * to 250 ms and its window closes that much earlier. Measured on the host
 * suite before this rule: a trailing silence aborted at 8.380 s naming 0x617,
 * where trip 2 would have fired at 8.480 s naming the link. A pulled connector
 * would have reported "VCM fault flag lost" and sent someone after the VCM.
 *
 * Note what this is NOT. It is not a safety change -- every trip ends the
 * inhibit and latches identically, and the device stands down either way. It
 * is about the reason, which goes on the wire in section 10 and is what a log
 * gets read for.
 *
 * `now` is not used: the test is between two arrival times, not against the
 * present. A signal that expired long ago and a bus that has been quiet ever
 * since still fails this test, which is the intended answer.
 *
 * `have_x` IS CURRENTLY REDUNDANT, and that is deliberate rather than
 * overlooked. Dropping it survives every mutation test (K01, 2026-09-25):
 * every call site is already behind !gi_fresh(), the arm gate requires 0x617,
 * 0x639, 0x5A0, 0x440 and 0x411 to have been seen before the inhibit can go live, and
 * 0x054/0x471 are behind fb_ever/rpm_ever. So no caller can reach here with a
 * never-seen signal today. It stays because that is a conjunction of four
 * other rules, any one of which could be relaxed for a good reason -- and the
 * failure if one were would be a stale timestamp of 0 comparing as an ancient
 * arrival, which is precisely the sentinel trap this file's header exists to
 * warn about.
 */
static bool gi_sig_alive_since(const gi_signals_t *sig, bool have_x,
                               int64_t seen_x, int64_t window_us)
{
    return sig->have_cmd && have_x && sig->seen_cmd > seen_x + window_us;
}

/*
 * Record every signal's value AND the time it was last seen. Runs on every
 * frame whatever the mode, so the gate has history the instant a mode change
 * asks for it, rather than having to wait for a fresh round after the request.
 *
 * It runs before every rule, so it hands back the two facts about this frame
 * that its own stamps overwrite (gi_sig_news_t).
 */
typedef struct
{
    bool    key_came_on;        /* a key-off -> key-on (spec 7.1 rule 2) */
    bool    had_soc;            /* 0x411's stamp as it was before this frame, */
    int64_t soc_before;         /* for spec 6.2's BMS wake */
} gi_sig_news_t;

static gi_sig_news_t gi_sig_take(gi_signals_t *sig, uint32_t id, uint8_t dlc,
                                 const uint8_t *data, int64_t now,
                                 gi_events_t *ev)
{
    gi_sig_news_t news = { false, sig->have_soc, sig->seen_soc };

    switch (id)
    {
    case GI_KEY_ID:
        if (dlc >= 1)
        {
            const bool on = gi_key_bit(data);

            sig->have_key = true;
            sig->seen_key = now;
            if (on != sig->key_on)
            {
                sig->key_on = on;
                ev_add(ev, now, GI_EV_KEY, on ? 1 : 0, 0, 0);
            }
            /* The edge runs on readings, not on freshness: see key_seen_off. */
            news.key_came_on  = on && sig->key_seen_off;
            sig->key_seen_off = !on;
        }
        break;
    case GI_VCM_ID:
        sig->have_cmd = true;
        sig->seen_cmd = now;
        if (dlc >= 5)
        {
            sig->vcm_torque  = gi_le16c(&data[1], GI_CMD_ZERO);
            sig->vcm_rpm_ref = gi_le16c(&data[3], GI_CMD_ZERO);
        }
        break;
    case GI_FB_ID:
        /* Liveness only. The value is not used; that it arrives is the test. */
        sig->have_fb = true;
        sig->seen_fb = now;
        break;
    case GI_RPM_ID:
        sig->have_rpm = true;
        sig->seen_rpm = now;
        if (dlc >= 2)
        {
            sig->gene_rpm = gi_le16c(&data[0], GI_RPM_ZERO);
        }
        break;
    case GI_FAULT_ID:
        /*
         * Stamp freshness on ARRIVAL, not on a long-enough frame. A 0x617 that
         * arrives too short to carry B7 still proves the VCM is talking, which
         * is what the freshness test is asking; treating it as absence would
         * abort a live inhibit over a truncated frame.
         */
        sig->have_fault = true;
        sig->seen_fault = now;
        if (dlc >= 8)
        {
            sig->vcm_fault = data[7];
        }
        break;
    case GI_MMODE_ID:
        /* Freshness only; the value is disable_monitor()'s business. */
        sig->have_shift = true;
        sig->seen_shift = now;
        break;
    case GI_FAILCOUNT_ID:
        /*
         * Spec 6.6, gate condition 11, trip 5 (Q96). Freshness on arrival, as
         * for 0x617; the release itself is disable_monitor()'s business. The
         * value is kept here too, for the status page, because
         * disable_monitor() returns early once a release has latched.
         */
        sig->have_failcount = true;
        sig->seen_failcount = now;
        if (dlc > GI_FAILCOUNT_BYTE)
        {
            sig->last_fail_count     = data[GI_FAILCOUNT_BYTE];
            sig->have_fail_count_val = true;
        }
        break;
    case GI_SOC_ID:
        /*
         * Freshness only; the value is disable_monitor()'s business. Kept here
         * so that "we have heard the BMS recently" is answerable without
         * reference to whether a release has latched -- disable_monitor()
         * returns early once one has, and the spec 6.2 marker and spec 7
         * trip 5 both need the freshness regardless.
         */
        sig->have_soc = true;
        sig->seen_soc = now;
        break;
    case GI_CONTACTOR_ID:
        sig->have_cont = true;
        sig->seen_cont = now;
        if (dlc >= 1)
        {
            sig->mainc_stat = gi_mainc_stat(data);
        }
        break;
    default:
        break;
    }
    return news;
}

/* ------------------------------------------- layer 2: the 0x051 intercept -- */

/*
 * It takes each VCM 0x051, builds the answer the active module asks for with
 * the counter the VCM uses next, and follows that answer to the wire. It owns
 * trips 2, 6, 7 and 8, all of them about the link and our own transmits. It
 * detects a trip and returns its reason; it keeps no latch (report_trip()).
 */

/*
 * What a module answers a VCM 0x051 with: a KIND, not a torque. No torque
 * value passes into this layer, and build_inhibit() has the bytes of the one
 * kind there is, so spec 1 goal 2 still holds by the absence of a code path.
 */
typedef enum
{
    GI_ANSWER_NONE = 0,         /* the VCM's command stands */
    GI_ANSWER_ZERO_TORQUE,      /* engine off, zero torque (spec 4.1) */
} gi_answer_t;

static void gi_ic_emit(gi_intercept_t *ic, gi_mode_t mode, gi_emit_t *out,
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
     * bug in this file -- reported rather than silently corrected, because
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
        /* A bug in this file, not a condition to handle. See the header. */
        out->dropped++;
        return;
    }
    out->f[out->n++] = *f;
}

/* The next armed read of the error counter only seeds it (trip 6). */
static void gi_ic_err_reseed(gi_intercept_t *ic)
{
    ic->have_err_last = false;
}

/* A new arm: this arm's counts from zero, and nothing outstanding. */
static void gi_ic_arm(gi_intercept_t *ic)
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
static void gi_ic_off(gi_intercept_t *ic)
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
static void gi_ic_key_on(gi_intercept_t *ic)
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
static bool gi_ic_link_up(const gi_signals_t *sig, const gi_config_t *cfg,
                          int64_t now)
{
    return gi_sig_fresh(sig->have_cmd, sig->seen_cmd, now, (int64_t)cfg->fresh_us);
}

/* Trip 2. Judged only while live: see gi_tick()'s load-bearing invariant. */
static gi_abort_t gi_ic_link_trip(const gi_signals_t *sig, const gi_config_t *cfg,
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
     * transition (spec 7.1 rule 2, gi_inh_key_on() below). The section 6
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
     * between this trip and trip 5 above.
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
static gi_abort_t gi_ic_error_trip(const gi_intercept_t *ic, const gi_config_t *cfg,
                                   int64_t now)
{
    return err_burst_qualifies(ic, cfg, now) ? GI_ABORT_ERROR_RATE : GI_ABORT_NONE;
}

/* gi_err_view()'s work: see the header. */
static void gi_ic_err_view(const gi_intercept_t *ic, const gi_config_t *cfg,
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
     * one comparison. O(log n), not a walk: gen_inhibit.c calls this inside
     * the page's critical section, and the ring is 200 deep since 2026-12-13
     * (spec 11, Q95), where a walk was up to 200 steps with the worker held.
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
static void gi_ic_err_history_tick(gi_intercept_t *ic, const gi_config_t *cfg,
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
static void gi_ic_take(gi_intercept_t *ic, const gi_config_t *cfg, uint8_t dlc,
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
static gi_abort_t gi_ic_answer(gi_intercept_t *ic, gi_mode_t mode,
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

    gi_frame_t f;
    build_inhibit(data, now, &f);
    gi_ic_emit(ic, mode, out, &f);
    return GI_ABORT_NONE;
}

/* Spec 11's `decide`: from the 0x051's receipt to the end of the decision. */
static void gi_ic_decided(gi_intercept_t *ic, int64_t t_rx, int64_t t_end)
{
    const int64_t d = t_end - t_rx;
    gi_hist_add(&ic->decide,
                (d <= 0) ? 0u : (d >= (int64_t)0xFFFFFFFF) ? 0xFFFFFFFFu
                                                           : (uint32_t)d);
}

/* gi_on_tx_result()'s work. Returns the trip, or GI_ABORT_NONE. */
static gi_abort_t gi_ic_tx_result(gi_intercept_t *ic, const gi_frame_t *f,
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
    ev_add(ev, t_tx, GI_EV_TX_FAIL, (int32_t)f->kind, 0, 0);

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
static gi_abort_t gi_ic_skip(gi_intercept_t *ic, gi_skip_kind_t kind, bool trip,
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
    ev_add(ev, now, GI_EV_SKIP, (int32_t)kind, 0, 0);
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
static void gi_ic_standdown(gi_intercept_t *ic)
{
    ic->tx_pending = false;
    ic->tx_pending_have_rx = false;
}

/*
 * The controller's verdict on the outstanding frame. Returns trip 7's failed
 * transmit, or GI_ABORT_NONE.
 */
static gi_abort_t gi_ic_tx_done(gi_intercept_t *ic, bool ok, int64_t t_done,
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
    ev_add(ev, t_done, GI_EV_TX_FAIL, (int32_t)GI_TX_INHIBIT, 0, 0);
    return GI_ABORT_TX_FAILED;
}

/* ------------------------------------------- layer 4: the inhibit module -- */

/*
 * When to command zero torque, and when to stop: the arm gate, trips 1, 3, 4
 * and 5, the section 6 releases, the hold and the key rules. It reads the
 * truck's signals and the config, and holds the one latch and reason, also for
 * a trip the intercept layer reports.
 */

/* A new arm: a clean gate. The section 6 latch and the hold are left alone. */
static void gi_inh_arm(gi_inhibit_t *inh)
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
static void gi_inh_init(gi_inhibit_t *inh)
{
    inh->last_shift_pos = 0xFF;         /* never seen */
    inh->disable_code   = GI_DISABLE_NONE;
    inh->arm_block      = GI_BLOCK_NOT_ARMED;
}

/* Into OFF, by whatever route. */
static void gi_inh_off(gi_inhibit_t *inh)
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
 */
static void gi_inh_abort(gi_inhibit_t *inh, gi_abort_t why, int64_t now,
                         gi_events_t *ev)
{
    inh->abort_reason  = why;
    inh->inhibit_live  = false;
    inh->abort_latched = true;
    inh->arm_block     = GI_BLOCK_ABORTED;
    ev_add(ev, now, GI_EV_ABORT, (int32_t)why, 0, 0);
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
static void gi_inh_soc_marker_tick(gi_inhibit_t *inh, const gi_signals_t *sig,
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
    ev_add(ev, now, GI_EV_SOC_VALID, 0, (int32_t)(soc_gone ? GI_SOC_ID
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
        ev_add(ev, now, GI_EV_SOC_VALID, 0, (int32_t)GI_SOC_ID, 0);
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
    ev_add(ev, now, GI_EV_DISABLED, (int32_t)why, detail, 0);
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
            ev_add(ev, now, GI_EV_SOC_VALID, 1, (int32_t)sig->mainc_stat, 0);
        }
        break;
    default:
        break;
    }
}

/* Every received frame, after gi_sig_take() and, on its edge, the key-on. */
static void gi_inh_take(gi_inhibit_t *inh, const gi_signals_t *sig,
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
static void gi_inh_take_command(gi_inhibit_t *inh, uint8_t dlc,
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
            ev_add(ev, now, GI_EV_SHUTDOWN_SUPPRESS,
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
static void gi_inh_key_on(gi_inhibit_t *inh, int64_t now, gi_events_t *ev)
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

    ev_add(ev, now, GI_EV_KEY_CLEAR, (int32_t)inh->abort_reason,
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
static bool gi_inh_gate_ok(gi_inhibit_t *inh, const gi_signals_t *sig,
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
static bool gi_inh_latched_off(gi_inhibit_t *inh)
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
static void gi_inh_go_live(gi_inhibit_t *inh, int64_t now, gi_events_t *ev)
{
    inh->inhibit_live = true;
    inh->rpm_over = false;
    inh->rpm_over_since = 0;
    inh->abort_reason = GI_ABORT_NONE;
    ev_add(ev, now, GI_EV_INHIBIT_LIVE, 0, 0, 0);
}

/* Trip 1, judged before the link's trip 2. True if it tripped. */
static bool gi_inh_fault_trip(gi_inhibit_t *inh, const gi_signals_t *sig,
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
static bool gi_inh_trips(gi_inhibit_t *inh, const gi_signals_t *sig,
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
     * This runs AFTER the 0x617-fault and 0x051-link tests above, so a whole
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
static gi_answer_t gi_inh_answer(const gi_inhibit_t *inh, const gi_signals_t *sig,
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
    gi_inh_init(&st->inh);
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
    st->mode = mode;
    ev_add(ev, now, GI_EV_MODE, (int32_t)mode, (int32_t)offset_us, 0);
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
 * The last trip wins, whichever layer it came from, as it always has: a
 * transmit that fails after another trip replaces that trip's reason.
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

static void build_diag(const gi_state_t *st, const gi_bus_t *bus, int64_t now,
                       uint8_t which, gi_frame_t *f)
{
    memset(f, 0, sizeof(*f));
    f->kind = GI_TX_DIAG;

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

void gi_tick(gi_state_t *st, int64_t now, const gi_bus_t *bus,
             gi_emit_t *out, gi_events_t *ev)
{
    if (st->mode == GI_OFF)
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
     */
    const bool suppressed = st->inh.shutdown_suppressed;
    const bool sending = st->mode == GI_INHIBIT
        && st->inh.inhibit_live && gi_key_on(st, now) && !suppressed;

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
        build_diag(st, bus, now, st->diag_page, &f);
        gi_ic_emit(&st->ic, st->mode, out, &f);
        st->diag_page = (uint8_t)((st->diag_page + 1) % GI_DIAG_PAGES);
    }

    gi_inh_soc_marker_tick(&st->inh, &st->sig, &st->cfg, now, ev);

    /*
     * Spec 7 trip 6 recording, deliberately OUTSIDE the live branch below and
     * governed by a different rule from the trips. The user ruled 2026-10-08
     * that error frames are recorded whenever the device is armed, while the
     * trip is still evaluated only while live, so that 10 error frames in the
     * 10 s before going live fire at the first live check. Recording here and
     * judging in interlock_runtime() is what separates the two.
     *
     * Not recorded while unarmed: `have_err_last` is dropped in that case so
     * the next arm re-seeds. Without that, errors accumulated across a long
     * disarmed gap would all arrive as one burst at the moment of re-arming.
     * The arrival history itself survives, because only a key-on clears it.
     */
    if (gi_mode_decides(st->mode))
    {
        gi_ic_err_history_tick(&st->ic, &st->cfg, now, bus);
    }
    else
    {
        gi_ic_err_reseed(&st->ic);
    }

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

void gi_on_frame(gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data,
                 int64_t now, gi_emit_t *out, gi_events_t *ev)
{
    /*
     * Spec 7: freshness and values, first, so every rule below reads this
     * frame's. Before the 0x051 filter too -- 0x471, 0x054 and 0x617 are all
     * "other frames" as far as the inhibit is concerned, and they are exactly
     * the ones the safety trips depend on.
     */
    const gi_sig_news_t news = gi_sig_take(&st->sig, id, dlc, data, now, ev);

    /*
     * Spec 7.1 rule 2 before the monitors, so a key-on clears the section 6
     * latch before disable_monitor() gets its early return on it. Safe in the
     * other direction too: the frame that clears is 0x592, which is not a
     * frame disable_monitor() can re-latch from.
     */
    if (news.key_came_on)
    {
        gi_ic_key_on(&st->ic);
        gi_inh_key_on(&st->inh, now, ev);
    }

    gi_inh_take(&st->inh, &st->sig, &st->cfg, id, dlc, data, &news, now, ev);

    if (id != GI_VCM_ID)
    {
        st->other_frames++;
        return;
    }

    gi_ic_take(&st->ic, &st->cfg, dlc, data, now);
    gi_inh_take_command(&st->inh, dlc, data, now, ev);

    if (st->mode == GI_RESPOND)
    {
        gi_frame_t f;
        build_probe(st, now, &f);
        gi_ic_emit(&st->ic, st->mode, out, &f);
    }
    else if (gi_mode_decides(st->mode))
    {
        const gi_answer_t a = gi_inh_answer(&st->inh, &st->sig, &st->cfg, now);
        report_trip(st, gi_ic_answer(&st->ic, st->mode, a, dlc, data, now, out),
                    now, ev);
    }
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

void gi_on_tx_result(gi_state_t *st, const gi_frame_t *f, bool queued,
                     bool behind, int64_t t_tx, gi_events_t *ev)
{
    report_trip(st, gi_ic_tx_result(&st->ic, f, queued, behind, t_tx, ev),
                t_tx, ev);
}

void gi_on_inhibit_skip(gi_state_t *st, gi_skip_kind_t kind, bool trip,
                        int64_t now, gi_events_t *ev)
{
    report_trip(st, gi_ic_skip(&st->ic, kind, trip, st->inh.inhibit_live, now, ev),
                now, ev);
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
    report_trip(st, gi_ic_tx_done(&st->ic, ok, t_done, ev), t_done, ev);
}

bool gi_on_rx_error(gi_state_t *st, int64_t now, gi_events_t *ev)
{
    st->rx_errors++;
    if (st->rx_errors >= st->cfg.max_rx_errors)
    {
        ev_add(ev, now, GI_EV_RX_ERROR_DISARM, (int32_t)st->rx_errors, 0, 0);
        /*
         * Spec 11: say why. In OFF the worker stops receiving, so this cannot
         * clear itself and nothing further goes out on the wire -- which makes
         * it look exactly like a deliberate disarm to anyone reading the JSON
         * afterwards.
         */
        st->self_off = GI_SELF_OFF_RX_ERRORS;
        st->mode = GI_OFF;
        st->rx_errors = 0;
        return true;
    }
    return false;
}

void gi_on_rx_ok(gi_state_t *st)
{
    st->rx_errors = 0;
}
