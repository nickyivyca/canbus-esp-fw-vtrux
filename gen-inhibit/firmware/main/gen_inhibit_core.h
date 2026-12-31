/*
 * gen_inhibit_core -- the generator-inhibit decision logic, as a pure core.
 *
 * WHY THIS FILE EXISTS
 *
 * Three real bugs were found in this logic on 2026-09-19 by a human reading
 * it, not by any test. All three were state-sequence bugs -- reachable only
 * from a particular ORDER of received frames, and invisible to a compiler:
 *
 *   1. the arm gate required fresh 0x471/0x054, so the inhibit would have gone
 *      live only once the inverter woke, or never (the "~28 s" once written
 *      here ran from the bus wake; from key-on it is 0.30-1.86 s, VALIDATION
 *      7, corrected 2026-12-08);
 *   2. the 0x471 runtime trip fired without ever having seen 0x471, so it
 *      aborted instantly on every normal key-on;
 *   3. inhibit_live survived an ordinary disarm, so telemetry claimed a live
 *      inhibit on a disarmed device.
 *
 * That is exactly the class a host harness replaying real captures catches.
 * This core is therefore written to be compiled and driven by a test program
 * on a PC, with no ESP32 present.
 *
 * WHAT THAT BUYS, PRECISELY (read before trusting a green run)
 *
 * The host harness compiles THIS SAME FILE that the target runs, so it is a
 * REGRESSION test, not a DIFFERENTIAL one. It pins behaviour against recorded
 * goldens and catches changes; it cannot catch a rule that is wrong here and
 * wrong in the golden too. Accepted deliberately by the user on 2026-09-19:
 * we have no independent reference implementation of this logic to diff
 * against (gen-inhibit/tools/inhibit.py is a different architecture --
 * proactive/scheduled, not a reactive trail -- so it is not a 1:1 oracle).
 * The interposer's charge-interposer/fw_harness/host_diff/ IS a true
 * differential because machine.py and machine.cpp are independent; do not
 * read this harness as the same kind of evidence.
 *
 * THE RULES THAT KEEP IT PURE (copied from the interposer core's machine.h,
 * which does this successfully)
 *
 *   - no dependency on ESP-IDF, FreeRTOS, or any platform header;
 *   - integer arithmetic only, no floating point;
 *   - no allocation -- the caller supplies every output buffer;
 *   - no wall-clock reads -- time arrives as a parameter;
 *   - no logging -- events are appended to a caller-supplied list as DATA,
 *     and the caller renders them.
 *
 * TIME, AND A DELIBERATE DEPARTURE FROM THE INTERPOSER CORE
 *
 * Time here is `int64_t` MICROSECONDS, monotonic from boot -- the native unit
 * of esp_timer_get_time(). The interposer core takes `uint32_t` milliseconds
 * from millis(), which wraps at 49.7 days, and so it must write every elapsed
 * test as `(uint32_t)(t - since) >= limit` and never `t >= since + limit`.
 *
 * THAT DISCIPLINE DOES NOT APPLY HERE AND MUST NOT BE COPIED IN. A signed
 * 64-bit microsecond counter does not wrap in any relevant lifetime, so the
 * plain comparisons below are correct, and rewriting them into unsigned
 * subtraction would be wrong -- unsigned arithmetic on a signed quantity
 * turns a negative interval into an enormous positive one. If the time base
 * is ever narrowed to 32 bits, that discipline becomes mandatory; until then
 * it is a hazard, not a safeguard.
 *
 * WHAT DOES CARRY OVER IS THE SENTINEL RULE, and for a different reason than
 * wraparound. "Never seen" is never encoded as a timestamp value. The old
 * code used `0` to mean never, which is safe against esp_timer_get_time() but
 * NOT safe against a host harness that rebases a recorded capture to t=0 --
 * there the very first frame is indistinguishable from "no frame ever". Each
 * timestamp therefore carries an explicit `have_*` boolean beside it.
 *
 * THE FILES (2026-12-28). The core is in layers, each with its own state in
 * gi_state_t and its own .c and .h:
 *
 *   gi_types.h          what every layer shares
 *   gi_signals.[ch]     layer 3, the truck's signals
 *   gi_intercept.[ch]   layer 2, the 0x051 intercept
 *   gi_inhibit.[ch]     layer 4, the inhibit module
 *   gm_image.h          the image's modules: the one list, and the call order
 *   gm_module.h         what a module is to the shared part (spec 3.4)
 *   gm_list.h           the core's table of the image's modules
 *   gen_inhibit_core.c  the public functions below, which call the modules of the
 *                       list; when a diag page goes; the config
 *   gi_inhibit_module.[ch]  the inhibit's adapter to the list, its mode, its
 *                       diag pages and the names of its reasons
 *   gi_engmon.[ch]      the engine monitor module, a second user of layer 2, only
 *                       in the WiCAN Pro images that have it, with its adapter
 *                       gi_engmon_module.[ch]
 *
 * Layer 1, the transmit scheduler, is gi_sched.[ch]. This header includes all
 * of the core's others, so a caller needs only this one.
 */
#ifndef GEN_INHIBIT_CORE_H
#define GEN_INHIBIT_CORE_H

#include "gi_types.h"
#include "gi_signals.h"
#include "gi_intercept.h"
#include "gi_inhibit.h"
#include "gm_list.h"

#ifdef __cplusplus
extern "C" {
#endif

/* ------------------------------------------------------------------ IDs -- */

/* Timing probe. Deliberately an ID nothing on the truck consumes. */
#define GI_PROBE_ID         0x7F0

#define GI_DIAG_ID_STATUS   0x7F1
#define GI_DIAG_ID_COUNTERS 0x7F2
#define GI_DIAG_ID_BUILD    0x7F3
/*
 * Schema 4 (review B1). A fourth page rather than a repacking of the first
 * three: 0x7F1 is full to B7 and diag_flags has no spare bit, and moving a
 * field would make every recorded log need its schema version consulted to be
 * read at all. Appending leaves 0x7F1-0x7F3 byte-identical, so a schema-3
 * decoder still reads everything it used to and simply does not see this page.
 *
 * 0x7F8, AND NOT 0x7F4, WHICH THIS FIRST SHIPPED AS. The standing allocation
 * on this truck is WiCAN 0x7F1-0x7F3, charge interposer 0x7F4-0x7F7, and both
 * devices transmit on the powertrain bus and may be fitted at once. 0x7F4 is
 * the interposer's INTP_Status: two transmitters on one ID with differing
 * data, which is arbitration with bit errors, error frames feeding this
 * component's own error-rate trip, and a log in which no frame can be
 * attributed to a device.
 *
 * Caught in review, 2026-09-25. The check that missed it was run against the
 * interposer's VIRTUAL BENCH physics ids (tools/interposer/bus.py) while the
 * authoritative list is vtrux-interposer-diag.dbc and
 * interposer_diag_schema.md -- and the agreement itself is written in
 * wican_diag_schema.md, the file being edited at the time. Checking the wrong
 * artifact produced a confident "checked rather than assumed".
 *
 * The WiCAN's range is now 0x7F1-0x7F3 plus 0x7F8, and the next page on either
 * side comes out of the allocation table in both schema docs.
 * artifacts/gen-inhibit/diag_id_allocation.py reports what every Vtrux DBC
 * declares and what the corpus actually carries.
 */
#define GI_DIAG_ID_STATUS2  0x7F8

/*
 * SKIPS -> 0x7F9, schema 5 (spec section 10, user 2026-09-29; the ruling of
 * 2026-09-27 that no page met).
 *
 * WHY A CAN PAGE AND NOT ONLY THE STATUS PAGE. A skipped inhibit means the
 * generator inverter acted on the VCM's real command for one cycle. The existing
 * pages show only the TRIP that three skips within a second cause -- abort reason
 * 15 -- so an isolated skip leaves no trace whatever in a truck log, and nobody is
 * connected to the HTTP status page during a drive.
 *
 * 0x7F9 IS THE NEXT FREE ID and not a guess: 0x7F4-0x7F7 are the charge
 * interposer's, which transmits on the same powertrain bus, and the allocation
 * table in both schema docs is the authority. That nothing on the truck transmits
 * in 0x7F0-0x7FF is measured across all 2,204 captures
 * (artifacts/gen-inhibit/diag_id_allocation.txt), not assumed -- the assumption
 * had been repeated six times before anyone ran the scan.
 *
 * THE REST OF THE SCHEDULER'S COUNTERS STAY ON THE STATUS PAGE ONLY (spec section
 * 11, same ruling): the per-class telemetry counts, item 6's carried_in and held,
 * the on-time counts and the abort-loop figures. They check the scheduler on the
 * bench; on the truck, lost telemetry already shows in the CAN log as a gap in the
 * diag pages themselves.
 */
#define GI_DIAG_ID_SKIPS    0x7F9
#define GI_DIAG_PAGES       5       /* the inhibit's; a module can add its own */
#define GI_DIAG_ROTATION_MS 1200    /* all the image's pages, once (spec 10) */

/*
 * 2: added diag_flags bit4 (shutdown suppression) and bit5 (inhibit live).
 * 3: added diag_flags bit6 (key on, fresh) and bit7 (latched by a section 7
 *    abort). No field moved, so a v2 decoder still reads everything else.
 * 4: PASSIVE (diag_mode 4) and the new 0x7F8 page -- abort reason, the spec
 *    6.2 SoC-valid marker, the would-transmit count and tx_queued_behind.
 *    Again no field moved; 0x7F1-0x7F3 are byte-identical to schema 3.
 * 5: the new 0x7F9 SKIPS page (spec 5.2 item 5, section 10). Again no field
 *    moved, so a schema-4 decoder reads every page it used to and simply does
 *    not see this one.
 *
 *    THE PERIOD MOVED WITH IT, 300 -> 240 ms (user, 2026-09-29), so five pages
 *    still repeat about every 1.2 s. Five pages at the old 300 ms would have made
 *    it 1.5 s, and the measured cost was coverage: six host scenarios stopped
 *    reporting a TRANSIENT abort_reason on 0x7F8 because its turn no longer fell
 *    inside the window before the reason cleared. Section 10's rule is written as
 *    1.2 s / pages, so a sixth page changes this number again.
 *
 * gen-inhibit/diag/wican_diag_schema.md is the source of truth for the
 * layout and vtrux-wican-diag.dbc beside it is the decoder; all three change together
 * or a log becomes unreadable.
 */
/*
 * Spec 5.1 item 4: how long after an inhibit completion a diag page may still
 * be queued. Longer than one pass round the worker loop (5 us mean, 38 us max
 * measured RX-to-TX turnaround) and far shorter than the VCM's 3.97 ms minimum
 * inter-frame gap, so a page queued inside it cannot still be in the
 * controller when the next 0x051 arrives.
 */
#define GI_DIAG_AFTER_TX_US 1000

/*
 * 6 -> 7 on 2026-10-10 (user): `diag_arm_block` gains value 15, "receive
 * queue not drained" (spec 7 condition 9). An appended enum value is a schema
 * change because a decoder holding the old table reads 15 as unknown, so the
 * version is what tells it to fetch a newer table rather than to guess.
 *
 * 7 -> 8 at port step 0c (user, 2026-10-25): 0x7F3 B0-B3 carry diag_build_id,
 * the first four bytes of the image hash, where they carried diag_git_hash, an
 * FNV-1a hash of the build's name (spec 10). No byte moves; what they mean does.
 *
 * 8 -> 9 in stage (b) of the shared-code port (user, 2026-11-23): diag_fw_ver
 * (0x7F1 B1) and diag_fw_ver16 (0x7F3 B4-B5) are retired with DIAG_FW_VERSION
 * and become reserved, sent as 0 (the DBC's diag_reserved_b1 and
 * diag_reserved16). No byte moves. The frames are packed through shared/diag
 * from here on, from a table generated from the DBC.
 *
 * 9 -> 11 in the gate review fix batch (user, 2026-12-08, Q39, Q41, Q43):
 * diag_arm_block gains 16 soc_low (spec 7 condition 2) and 17 boot_writes
 * (condition 10), and 9 also covers the BMS wake guard (6.2). No byte moves.
 * Schema 10 was in no build.
 *
 * 11 -> 12 for spec 6.6 (user, 2026-12-15, Q96): diag_disable_reason gains
 * 3 fail_count, diag_abort_reason 16 stale_failcount (trip 5, 0x5A0) and
 * diag_arm_block 18 no_fresh_failcount (condition 11). No byte moves.
 *
 * 12 -> 13 for spec 6.7, the hold (user, 2026-12-16, Q103, Q104):
 * diag_flags2 gains bit4 hold, and diag_arm_block 19 fail_count_high
 * (condition 11, B5 at 90 or more). No byte moves.
 *
 * wican_diag_schema.md's entry for each version and the DBC's VERSION line and
 * DiagSchemaVersion carry the same number; they move together or a log becomes
 * unreadable. gen_inhibit_core.c checks this number against the generated
 * table's DiagSchemaVersion at compile time.
 */
#define GI_DIAG_SCHEMA_VER  13

/* ----------------------------------------------------------------- state -- */

/*
 * Everything the decision logic remembers. One struct, no statics, so a host
 * harness can run several independent instances -- and so that "reset" is a
 * visible operation on a visible object rather than a scatter of assignments.
 */
typedef struct gi_state
{
    gi_config_t cfg;

    gi_mode_t mode;             /* the inhibit's */
    uint32_t  offset_us;

    gi_signals_t sig;           /* layer 3 */
    gi_inhibit_t inh;           /* layer 4 */
    GM_MODULES(GM_STATE_OF)     /* the other modules of the image (gm_list.h) */

    /*
     * --- the boot's flash writes (spec 7 condition 10, 5.1 item 3; user
     * 2026-12-08, Q43) ---
     * Set by the platform code while the running image is pending verify or
     * the radio calibration store may still come; the gate does not let the
     * device go live while it is set. False after gi_init(), so a host build
     * of the core alone has nothing pending; gen_inhibit.c sets it at boot,
     * before anything can arm, and clears it once both writes are done.
     */
    bool       boot_writes_pending;

    /* Spec 11: why the device is in OFF, when it was not asked to be. */
    gi_self_off_t self_off;

    uint32_t other_frames;
    uint32_t rx_errors;

    /* --- diag scheduling --- */
    bool    have_last_diag; int64_t last_diag;

    /*
     * SPEC 5.1 ITEM 4: diag is scheduled around the inhibit.
     *
     * `diag_after_tx` opens when an inhibit frame is observed COMPLETE, and
     * closes as soon as a page uses it -- so at most one page per completion,
     * queued at the moment the VCM's next 0x051 is furthest away (>= 3.97 ms).
     * That gives the lowest-priority frame on the bus several milliseconds to
     * find an idle slot at ~56 % occupancy, instead of landing wherever the
     * wall clock happened to put it.
     *
     * `last_tx_done` is when that last happened, and `have_tx_done` says
     * whether it has happened AT ALL IN THIS TRANSMITTING EPISODE. Both are
     * cleared the moment the device stops being able to transmit, so a device
     * that has just gone live has no completion on record and takes the normal
     * cadence until its first one -- a device that has stopped transmitting must
     * still report, or the diagnostics go quiet exactly when something has gone
     * wrong.
     *
     * The clearing is the whole of that guarantee as of 2026-09-26. It used to
     * be a 1 s bound on `last_tx_done` instead, which is withdrawn: see the long
     * note at the clearing site in gen_inhibit_core.c, and spec 5.1 item 4.
     */
    bool    diag_after_tx;
    uint8_t diag_page;

    /* Layer 2. LAST ON PURPOSE: its last member is the error ring err_at[]. */
    gi_intercept_t ic;
} gi_state_t;

/*
 * THE QUESTIONS THAT ANY MODULE CAN SAY YES TO (spec 3.4). With the inhibit alone
 * in the list each is the plain test of the inhibit's state.
 *
 * gi_bus_wanted()    spec 8.1: something needs the bus. It is released only when
 *                    every module is off (engine monitor M8.4);
 * gm_others_wish()   the mode that the modules beside `self` want the vehicle's
 *                    port in, all together. `self` is a place in the list;
 * gi_answering()     our answers to 0x051 are going out, or would be: when a
 *                    module's end, its pending answer is withdrawn (5.2 item 5);
 * gm_refused()       a module does not allow it now.
 */
static inline gm_port_mode_t gm_others_wish(const gi_state_t *st, int self)
{
    gm_port_mode_t most = GM_PORT_OFF;
    for (int i = 0; i < GM_N; i++)
    {
        if (i != self)
        {
            const gm_port_mode_t m = GM_LIST[i].port_mode(st, GM_PORT_VEHICLE);
            most = (m > most) ? m : most;
        }
    }
    return most;
}

static inline bool gm_refused(const gi_state_t *st, gm_act_t act)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].refuses(st, act))
        {
            return true;
        }
    }
    return false;
}

static inline bool gi_bus_wanted(const gi_state_t *st)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].port_mode(st, GM_PORT_VEHICLE) != GM_PORT_OFF)
        {
            return true;
        }
    }
    return false;
}

/*
 * The device lost the bus: every module goes off, but for the one at `self`, for
 * a caller that sees to that one itself. GM_N for `self` is none.
 */
static inline void gm_bus_lost(gi_state_t *st, int self, gi_self_off_t why)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (i != self)
        {
            GM_LIST[i].bus_lost(st, why);
        }
    }
}

static inline bool gi_answering(const gi_state_t *st)
{
    for (int i = 0; i < GM_N; i++)
    {
        if (GM_LIST[i].answering(st))
        {
            return true;
        }
    }
    return false;
}

/* ------------------------------------------------------------------- API -- */

/* The status page's view of trip 6's history: see gi_err_view_t. */
void gi_err_view(const gi_state_t *st, int64_t now, gi_err_view_t *out);

/* Full initialisation. `cfg` is copied; pass NULL for gi_config_defaults(). */
void gi_init(gi_state_t *st, const gi_config_t *cfg);

/*
 * Arm-cycle reset: statistics, and the section 7 gate.
 *
 * Deliberately does NOT clear signal freshness -- that is a property of the
 * bus, not of this run, and dropping it would make every arm wait a fresh
 * round before the interlocks could pass. Deliberately does NOT clear the
 * section 6 latched disable: that one is cleared by a reboot or by a key-on
 * (spec 7.1), never by re-arming. It DOES clear the section 7 abort latch,
 * which is what arming out of OFF used to do when an abort was expressed as
 * mode OFF.
 */
void gi_reset_stats(gi_state_t *st);

/* Mode change, decision side only. The shim does the driver work around it. */
void gi_set_mode(gi_state_t *st, gi_mode_t mode, uint32_t offset_us,
                 int64_t now, gi_events_t *ev);

/*
 * Entering the OFF state from the worker loop. Separate from gi_set_mode()
 * because the worker also reaches OFF without a mode request -- the RX-error
 * ceiling of gi_on_bus_error() forces it from inside the core. A section 7
 * abort no longer comes through here at all: since spec 7.1 it is a latched
 * stand-down that leaves the mode alone (see abort_latched).
 */
void gi_notify_off(gi_state_t *st);

/*
 * The periodic half: diag heartbeat and the section 7 interlocks. Call every
 * loop BEFORE the blocking receive, so both still run on a silent bus -- a
 * trip that only ran on frame arrival could not detect the absence of frames.
 */
void gi_tick(gi_state_t *st, int64_t now, const gi_bus_t *bus,
             gi_emit_t *out, gi_events_t *ev);

/*
 * One received frame. gi_on_frame() is gm_on_rx() for the vehicle's port. The
 * worker calls it as long as there is one port, and it does not pass on whether
 * the ID has 29 bits: a frame is told by its ID number alone, as it always was.
 */
void gm_on_rx(gi_state_t *st, uint8_t port, bool ext, uint32_t id, uint8_t dlc,
              const uint8_t *data, int64_t now, gi_emit_t *out, gi_events_t *ev);
void gi_on_frame(gi_state_t *st, uint32_t id, uint8_t dlc, const uint8_t *data,
                 int64_t now, gi_emit_t *out, gi_events_t *ev);

/*
 * Spec 11's `decide` histogram (user, 2026-12-12, Q68): the time from the
 * receipt of a 0x051 (`t_rx`) to the end of gi_on_frame()'s decision on it
 * (`t_end`). The core has no clock, so the caller reads both times. `mode`
 * is the mode gi_on_frame() ran in, read before the call. Only a 0x051 in
 * INHIBIT or PASSIVE is recorded, the modes that run the decision path (3).
 */
void gi_on_decided(gi_state_t *st, uint32_t id, gi_mode_t mode, int64_t t_rx,
                   int64_t t_end);

/*
 * The QUEUE attempt for a frame the core emitted: `queued` is whether
 * twai_transmit() accepted it, and `t_tx` is when. Feeding this back is what
 * keeps the response histogram and the failed-transmit trip in the core
 * rather than in the driver shim.
 *
 * ACCEPTING A FRAME IS NOT SENDING IT (spec 7 trip 7, review C1). The
 * controller has one TX buffer and the driver queues FIFO, so an inhibit
 * frame can sit behind a diag frame waiting for an idle bus. The verdict
 * comes separately, from gi_on_tx_done().
 */
void gi_on_tx_result(gi_state_t *st, const gi_frame_t *f, bool queued,
                     bool behind, int64_t t_tx, gi_events_t *ev);

/*
 * The CONTROLLER'S VERDICT on the inhibit frame it was given. This is what
 * makes tx_ok mean "on the wire" rather than "handed to the driver".
 *
 * The caller decides HOW it knows. The shim does not use the TX_SUCCESS alert
 * for this, because that alert is a latched bit shared by every frame and
 * cannot say which frame it belongs to -- see poll_tx_completion() in
 * gen_inhibit.c.
 *
 * A caller with no way to know -- a host harness with no driver -- calls it
 * with ok=true immediately, which models a controller that always completes
 * and should be documented as the model it is.
 */
void gi_on_tx_done(gi_state_t *st, bool ok, int64_t t_done, gi_events_t *ev);

/*
 * The transmit scheduler skipped an inhibit frame (spec 5.2 item 5, trip 7 as
 * amended). `trip` is the scheduler's "3 within 1 s" verdict: it owns the sliding
 * window, the core owns the abort. A single skip is counted and reported and does
 * NOT end the inhibit.
 */
void gi_on_inhibit_skip(gi_state_t *st, gi_skip_kind_t kind, bool trip,
                        int64_t now, gi_events_t *ev);

/*
 * The transmit scheduler gave up an inhibit frame because the inhibit stopped
 * being live (a stand-down, spec 5.2 items 5 and 6). Not a skip: it ends the
 * core's wait for that frame's completion, and does nothing else.
 */
void gi_on_inhibit_standdown(gi_state_t *st);

/* A hard (non-timeout) receive error. Returns true if it self-disarmed. */
bool gi_on_rx_error(gi_state_t *st, int64_t now, gi_events_t *ev);

/* Reset the consecutive-error counter after a good receive. */
void gi_on_rx_ok(gi_state_t *st);

/* Freshness test, exposed so a test can drive it directly. */
bool gi_fresh(const gi_state_t *st, bool have, int64_t stamp, int64_t now);

/*
 * Freshness against an EXPLICIT window, for the signals that do not use
 * fresh_us. Today that is 0x617 (cfg.fault_fresh_us) and 0x5A0
 * (cfg.failcount_fresh_us; Q98).
 *
 * The window is passed rather than looked up from the signal, so that every
 * call site states which window it means. A lookup table would put that choice
 * somewhere other than where the decision is made, and a signal silently
 * falling through to the default is exactly the failure this split exists to
 * fix.
 */
bool gi_fresh_w(const gi_state_t *st, bool have, int64_t stamp, int64_t now,
                int64_t window_us);

/*
 * Spec 7.1 rule 1: the key reads ON right now -- value AND freshness, never a
 * last-known value. This gates TRANSMISSION only. Arming is deliberately not
 * gated: the device arms during a key-off and sits armed but silent, because
 * every arm-gate condition is satisfied there (0x051 outlives the key by a
 * median 77 s, the generator is stopped, gen_rpm_ref reads its engine-off
 * null and torque is zero) and because being already armed before the VCU
 * asserts is the point.
 */
bool gi_key_on(const gi_state_t *st, int64_t now);

/*
 * Spec 6.5: turn force-inhibit on or off. The worker calls it, through the
 * request slot, as it applies a mode change (spec 3), and hands its 0 back as
 * the request's result (ESP_OK). It changes nothing else: an m_mode latch
 * already set stays, and turning it off does not latch one either -- the next
 * 0x639 does that, as it would on any frame.
 *
 * Defined in the forceinh build only. It is declared in every build because
 * gen_inhibit.c's one call to it is `GI_FORCE_INHIBIT && ...`, which is a
 * constant 0 elsewhere, so the compiler drops the call: no line of
 * gen_inhibit.c moves, and with it no __LINE__ an ESP_ERROR_CHECK puts in the
 * image (the prod code hash must not change, spec 6.5). A build that kept the
 * call would fail to link, not ship it.
 */
int gi_set_force_inhibit(gi_state_t *st, bool on);

/*
 * Spec 6.7: turn the hold on or off. The worker calls it, through the request
 * slot, as it applies a mode change (spec 3), and hands its 0 back as the
 * request's result (ESP_OK). It changes nothing else: a fail_count latch
 * already set stays, and turning it off latches nothing -- the next 0x5A0
 * with B5 at 90 or more does that, as it would on any frame. RAM only.
 */
int gi_set_hold(gi_state_t *st, bool on);

#ifdef __cplusplus
}
#endif

#endif /* GEN_INHIBIT_CORE_H */
