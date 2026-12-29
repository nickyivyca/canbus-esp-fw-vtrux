/*
 * gi_signals -- layer 3 of the core: the truck's signals. See gi_signals.h,
 * and gen_inhibit_core.h for the rules every file of the core obeys.
 */
#include "gi_signals.h"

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

void gi_sig_init(gi_signals_t *sig)
{
    sig->vcm_fault  = 0xC8;             /* no fault */
    sig->mainc_stat = GI_MAINC_NEVER_SEEN;
}

/* Heard, and within `window_us` of now. */
bool gi_sig_fresh(bool have, int64_t stamp, int64_t now, int64_t window_us)
{
    /*
     * Plain signed comparison, deliberately. See the time note in
     * gen_inhibit_core.h: this is int64 microseconds and does not wrap, so the
     * unsigned-subtraction idiom the interposer core needs would be wrong here.
     */
    return have && (now - stamp) < window_us;
}

/* The key reads ON right now: value and freshness. */
bool gi_sig_key_on(const gi_signals_t *sig, int64_t now, int64_t window_us)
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
 * arrival, which is precisely the sentinel trap gen_inhibit_core.h's note exists
 * to warn about.
 */
bool gi_sig_alive_since(const gi_signals_t *sig, bool have_x,
                        int64_t seen_x, int64_t window_us)
{
    return sig->have_cmd && have_x && sig->seen_cmd > seen_x + window_us;
}

/*
 * Record every signal's value AND the time it was last seen. Runs on every
 * frame whatever the mode, so the gate has history the instant a mode change
 * asks for it, rather than having to wait for a fresh round after the request.
 */
gi_sig_news_t gi_sig_take(gi_signals_t *sig, uint32_t id, uint8_t dlc,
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
                gi_ev_add(ev, now, GI_EV_KEY, on ? 1 : 0, 0, 0);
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
