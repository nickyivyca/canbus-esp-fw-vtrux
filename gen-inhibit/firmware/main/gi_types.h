/*
 * gi_types -- what every layer of the generator inhibitor's core shares: the
 * modes, the config, the frames and events that go out, the reason codes, the
 * platform facts, and the small helpers on them.
 *
 * It includes nothing of the layers. The rules the core obeys, and its time
 * and sentinel rules, are at the top of gen_inhibit_core.h. The helpers
 * declared here are defined in gen_inhibit_core.c.
 */
#ifndef GI_TYPES_H
#define GI_TYPES_H

#include <stdint.h>
#include <stdbool.h>

/*
 * SPEC 6.5, FORCE-INHIBIT: a test-only build switch, set to 1 by the forceinh
 * variant (main/CMakeLists.txt) and 0 in every other build.
 */
#ifndef GI_FORCE_INHIBIT
#define GI_FORCE_INHIBIT 0
#endif

/*
 * THE ENGINE MONITOR MODULE (spec 1 goal 2; engine-monitor/SPEC.md): 1 in the
 * WiCAN Pro images that contain it (main/CMakeLists.txt) and 0 in every other,
 * where none of its code is compiled: it can make a torque other than zero.
 */
#ifndef GI_ENGINE_MONITOR
#define GI_ENGINE_MONITOR 0
#endif
/*
 * WHAT THE IMAGE'S MODULES NEED OF THE SHARED FILES (spec 3.4; gm_list.h has the
 * list). The shared files test these two and no module's name.
 *
 * GM_SEVERAL        more than one module, so an answer has an owner to report to;
 * GM_ANSWERS_BYTES  a module makes its own answers to 0x051, so the intercept has
 *                   a way in for them, gi_ic_answer_bytes(). In any other image
 *                   that function does not exist, and no torque but zero can be
 *                   sent (spec 1 goal 2).
 */
#define GM_SEVERAL       GI_ENGINE_MONITOR
#define GM_ANSWERS_BYTES GI_ENGINE_MONITOR

/*
 * Its two switches for the host simulation stop every firmware build, with the
 * module or without (engine monitor spec M9.1). gi_engmon.h says the same to
 * who compiles the module alone. Here too, because every image reads this file:
 * a switch in the table must be tested in each of them (shared/tools R20).
 */
#if defined(ESP_PLATFORM) && (EM_SIM_STUCK_AT_CAP || EM_SIM_NO_CAP)
#error "EM_SIM_STUCK_AT_CAP and EM_SIM_NO_CAP are for the host simulation only (engine monitor spec M9.1)"
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* ---------------------------------------------------------------- modes -- */

/*
 * Numerically identical to gen_inhibit_mode_t in gen_inhibit.h, which is the
 * public API the HTTP handler and config_server use. The shim static-asserts
 * that they agree rather than trusting the comment.
 */
typedef enum
{
    GI_OFF = 0,
    GI_OBSERVE,
    GI_RESPOND,
    GI_INHIBIT,
    /*
     * Spec 3.1 (review B1). The complete INHIBIT decision path -- arm gate,
     * section 6 releases, 6.3 suppression, section 7 trips, 7.1 key rules --
     * on the live bus, transmitting no 0x051 and counting a would-transmit
     * where INHIBIT would transmit. Diag still goes out, reporting the state
     * the device WOULD be in, so a log of a PASSIVE drive reads as a dry run
     * of an INHIBIT drive.
     *
     * Appended rather than inserted: the numbering is on the wire (diag_mode)
     * and in the HTTP setter, and renumbering OBSERVE/RESPOND/INHIBIT would
     * silently change what every recorded log means.
     */
    GI_PASSIVE,
} gi_mode_t;

/*
 * The two modes that run the decision path. Everything the gate and the trips
 * do is identical in both; the ONE difference is what happens at the moment a
 * frame would go out, and that lives in exactly one place (gi_on_frame()).
 */
static inline bool gi_mode_decides(gi_mode_t m)
{
    return m == GI_INHIBIT || m == GI_PASSIVE;
}

/* --------------------------------------------------------------- config -- */

/*
 * Everything tunable, in one struct passed at init.
 *
 * This is deliberately a struct rather than the #defines it replaces. The
 * session that owns the interposer tree reports that compile-time-only config
 * has already cost them two scenarios that simply cannot run against the
 * board, because the scenarios pass values the hardware build cannot take.
 * Having the values here means a host scenario can vary them, and means the
 * shim can later accept them over the wire without touching this file.
 */
typedef struct
{
    uint32_t soc_min_raw;       /* percent * 100; below this, latch disabled */
    uint32_t soc_debounce;      /* consecutive valid sub-threshold samples */
    int64_t  soc_wake_guard_us; /* spec 6.2: 0x411 counts only this long
                                 * after the BMS wakes */
    uint32_t fail_count_release;/* spec 6.6: 0x5A0 B5 at or above this
                                 * releases, at one reading */
    int32_t  start_abort_rpm;   /* GENE rpm that counts as "engine turning" */
    int64_t  rpm_debounce_us;   /* how long it must hold before it trips */
    int64_t  fresh_us;          /* a signal older than this is not evidence */

    /*
     * 0x617's OWN FRESHNESS WINDOW: 1.0 s, where every other signal uses
     * fresh_us (0.5 s). Spec 7's "Freshness" paragraph, decided by the user
     * 2026-09-25.
     *
     * WHY ONE SIGNAL GETS ITS OWN. With a single window the SLOWEST signal
     * sets the whole device's tolerance of a brief bus dropout. 0x617 runs at
     * 4 Hz with a worst measured gap of 308 ms, so after a dropout it is
     * absent for the dropout plus up to 250 ms more -- meaning any dropout
     * over roughly 0.25-0.5 s, depending on nothing but 0x617's phase,
     * latched the inhibit off until the next key cycle AND reported it as
     * "0x617 stale" rather than as the link going down.
     *
     * At 1.0 s -- four periods, more than three times the worst measured gap
     * -- a whole-bus dropout of up to ~0.5 s rides through, bounded by
     * 0x051's own window, and anything longer is reported as trip 2 because
     * 0x051 now expires first. The cost is up to 0.5 s longer before a VCM
     * that has genuinely gone silent is noticed through 0x617; in that case
     * the truck stops anyway, and 0x051's window catches a silent VCM first.
     *
     * This does NOT replace the evidence rule. The rule still guards every
     * other signal whose window can expire before 0x051's -- 0x471, 0x054,
     * 0x639, 0x5A0, 0x411, 0x440 -- and spec 7 says so explicitly.
     */
    int64_t  fault_fresh_us;   /* 0x617 only -- spec 7 "Freshness" */
    /*
     * 0x5A0's own window, 1.0 s as 0x617's is (spec 7 "Freshness", user,
     * 2026-12-15, Q98), for gate condition 11 and trip 5 alike. At about
     * 10 Hz a 0.5 s window would end a drive on a ~0.45 s whole-bus dropout
     * at the wrong phase and blame 0x5A0 for it; the 12.4 dropout row needs
     * that dropout to ride through.
     */
    int64_t  failcount_fresh_us;
    int64_t  err_window_us;     /* sliding window for the error-frame rate */
    uint32_t err_min_trip;      /* errors within that window that trip it */
    uint32_t diag_period_ms;    /* per-page diag cadence; section 10 fixes the
                                 * FULL ROTATION at ~1.2 s, so this is
                                 * 1.2 s / GI_DIAG_PAGES and both move
                                 * together when a page is added */
    uint32_t max_rx_errors;     /* consecutive hard RX errors -> self-disarm */
    uint32_t build_id;          /* reported in diag, 0x7F3 B0-B3; the image
                                 * hash's first four bytes, byte 0 most
                                 * significant (spec 10) */
    bool     autoarm_configured;/* diag flags bit3 -- build auto-arms */
} gi_config_t;

/* The shipped values. Every field's justification is in gen_inhibit_core.c. */
void gi_config_defaults(gi_config_t *c);

/* ---------------------------------------------------------------- output -- */

typedef enum
{
    GI_TX_PROBE = 0,    /* 0x7F0 timing probe, honours due_us */
    GI_TX_INHIBIT,      /* 0x051: our answer to the VCM's. Zero torque, but for
                         * a module that makes its own (GM_ANSWERS_BYTES) */
    GI_TX_DIAG,         /* 0x7F1-0x7F3 self-telemetry */
} gi_tx_kind_t;

/*
 * A frame to send. `port`, `ext` and `owner` are for spec 3.4. They are in bytes
 * that were padding, so a frame is as long as before.
 */
typedef struct
{
    uint32_t id;
    uint8_t  dlc;
    uint8_t  data[8];
    uint8_t  kind;      /* gi_tx_kind_t: the frame's class */
    /*
     * Send at or after this time. Only GI_TX_PROBE sets it non-zero; the
     * busy-wait that honours it is the caller's, because spinning is a
     * platform behaviour and a host harness must not do it. `have_due` rather
     * than due_us != 0, per the sentinel rule in gen_inhibit_core.h.
     */
    bool     have_due;
    uint8_t  port;      /* the CAN port it goes to: GM_PORT_VEHICLE, 0 */
    int64_t  due_us;
    /*
     * The receive that caused this frame, so the caller can report the
     * RX-to-TX latency back without having to remember it. Zero for diag.
     */
    bool     have_t_rx;
    bool     ext;       /* a 29-bit ID */
    uint8_t  owner;     /* the module it is from: its place in gm_list.h */
    int64_t  t_rx;
} gi_frame_t;

/*
 * Bound: every entry point emits AT MOST ONE frame. gi_tick() emits a diag
 * page or nothing; gi_on_frame() emits a probe, an inhibit, or nothing. Four
 * is pure headroom.
 *
 * `dropped` non-zero means GI_EMIT_MAX was too small, which is A BUG IN THE
 * CORE, not a runtime condition to handle. Stating that is what lets the core
 * have no error path: the bound is statically knowable, so overflow cannot
 * happen without someone having added an emit site and not read this comment.
 */
#define GI_EMIT_MAX 4
typedef struct
{
    gi_frame_t f[GI_EMIT_MAX];
    uint8_t    n;
    uint8_t    dropped;
} gi_emit_t;

/*
 * Events: diagnostics as DATA. The core cannot log -- it has no printf and no
 * allocation -- so it appends fixed records and the caller renders them.
 * Payload slots a/b/c are per-kind and documented at gi_event_name().
 */
/*
 * Which kind of skip (spec 5.2 item 5). Reported as GI_EV_SKIP's `a` argument, so a
 * log says what happened to the frame rather than only that something did.
 */
typedef enum
{
    GI_SKIP_WITHDRAWN = 0,  /* removed at the deadline; never on the wire */
    GI_SKIP_MAYBE_LATE,     /* still in the buffer at the deadline: the device
                             * cannot tell a late completion from a successful
                             * abort, because both report TX_SUCCESS */
    GI_SKIP_SEEN_LATE,      /* its completion was observed only after the VCM's
                             * next 0x051 had been dequeued */
} gi_skip_kind_t;

typedef enum
{
    GI_EV_NONE = 0,
    GI_EV_DISABLED,             /* a = gi_disable_t              (latched)   */
    GI_EV_SHUTDOWN_SUPPRESS,    /* a = 1 on / 0 off, b = 0x051 B0            */
    GI_EV_INHIBIT_LIVE,         /* interlocks passed; now transmitting       */
    GI_EV_ABORT,                /* a = gi_abort_t                            */
    GI_EV_TX_FAIL,              /* a = kind                                  */
    GI_EV_SKIP,                 /* a = gi_skip_kind_t. Spec 5.2 item 5: an
                                 * inhibit frame the scheduler skipped.
                                 * DELIBERATELY NOT GI_EV_TX_FAIL, which
                                 * trips at once and increments tx_fail --
                                 * a skip does neither, so sharing the name
                                 * gave two severities one label.         */
    GI_EV_RX_ERROR_DISARM,      /* a = consecutive rx errors                 */
    GI_EV_MODE,                 /* a = new mode, b = offset_us               */
    GI_EV_KEY,                  /* a = 1 on / 0 off (spec 7.1)               */
    GI_EV_KEY_CLEAR,            /* a = gi_abort_t, b = gi_disable_t cleared  */
    GI_EV_SOC_VALID,            /* a = 1 set / 0 cleared, b = bcm_mainc_stat  */
} gi_event_kind_t;

#define GI_EVENT_MAX 16
typedef struct
{
    int64_t t_us;
    uint8_t kind;               /* gi_event_kind_t */
    int32_t a, b, c;
} gi_event_t;

typedef struct
{
    gi_event_t e[GI_EVENT_MAX];
    uint8_t    n;
    uint8_t    dropped;
} gi_events_t;

/* Append one event. A NULL list drops it; a full one counts the drop. */
void gi_ev_add(gi_events_t *ev, int64_t t, gi_event_kind_t k,
               int32_t a, int32_t b, int32_t c);

/* ----------------------------------------------------------- reason codes -- */

/*
 * Why the inhibit is not live, and why a live run ended.
 *
 * These were `const char *` assigned at each site. They are enums now because
 * an enum is comparable in a test; the strings are recovered by the pure
 * lookups below.
 *
 * LOAD-BEARING: gi_block_name() and gi_abort_name() return the EXACT strings
 * that appear in the /gen_inhibit JSON as "arm_block" and "abort_reason".
 * Any bench harness or log analysis that matches on those strings is coupled
 * to this table, and renaming one breaks that matching with no compiler
 * error. Change a string only together with whatever reads it.
 */
typedef enum
{
    GI_BLOCK_NONE = 0,          /* "" -- the gate is satisfied */
    GI_BLOCK_NOT_ARMED,
    GI_BLOCK_GATE_NOT_EVALUATED,
    GI_BLOCK_NO_FRESH_CMD,
    GI_BLOCK_VCM_FAULT,
    GI_BLOCK_GEN_RUNNING,
    GI_BLOCK_VCM_REQ_ENGINE,
    GI_BLOCK_VCM_TORQUE,
    GI_BLOCK_SHUTDOWN_CMD,
    GI_BLOCK_NO_SOC_VALID,      /* no closed reading yet, or no 0x411 since */
    GI_BLOCK_CONTACTORS_OPEN,   /* marker set, but 0x440 reads open now */
    GI_BLOCK_NO_FRESH_FAULT,    /* 0x617 stale (spec 7 condition 3) */
    GI_BLOCK_NO_FRESH_SHIFT,    /* 0x639 stale (spec 7 condition 4) */
    GI_BLOCK_DISABLED,          /* a section 6 release has latched */
    GI_BLOCK_ABORTED,           /* a section 7 abort has latched (spec 7.1) */
    /*
     * Spec 7 condition 9 (added 2026-10-10, user). The receive queue was not
     * drained at the moment the gate was evaluated, so going live would
     * answer a command the VCM has already passed.
     *
     * APPEND ONLY, and this one is published twice over: `diag_arm_block` 15
     * in wican_diag_schema.md and `VAL_ 2040 diag_arm_block ... 15
     * "rx_not_drained"` in vtrux-wican-diag.dbc. Both are spec. Inserting a
     * value above this one renumbers a published wire field.
     */
    GI_BLOCK_RX_NOT_DRAINED,
    /*
     * Spec 7 condition 2's SoC test (added 2026-12-08, user, F7): the latest
     * 0x411 reading that counts (spec 6.2) is below 21.00 %. One reading, no
     * debounce; the low-SoC release still needs five. `diag_arm_block` 16
     * "soc_low", diag schema 10. Append only, as above.
     */
    GI_BLOCK_SOC_LOW,
    /*
     * Spec 7 condition 10 (added 2026-12-08, user, Q43; 5.1 item 3): the
     * boot's flash writes are not done -- the running image is still pending
     * verify (9.1), or the radio calibration store may still come.
     * `diag_arm_block` 17 "boot_writes", diag schema 11. Append only.
     */
    GI_BLOCK_BOOT_WRITES,
    /*
     * Spec 7 condition 11 (added 2026-12-15, user, Q96): 0x5A0 not fresh, so
     * the 6.6 release would not be evaluating a real reading. Also while no
     * 0x5A0 long enough to carry B5 has been seen since boot, hold or not
     * (reviewer, 2026-12-16). `diag_arm_block` 18 "no_fresh_failcount",
     * diag schema 12. Append only.
     */
    GI_BLOCK_NO_FRESH_FAILCOUNT,
    /*
     * Spec 7 condition 11's second half (added 2026-12-16, user, Q104): the
     * latest 0x5A0 B5 reads 90 or more and the hold (6.7) is off. After a
     * key-on with B5 still that high, the device waits for the next 0x5A0 to
     * latch 6.6, as condition 2 does for SoC. `diag_arm_block` 19
     * "fail_count_high", diag schema 13. Append only.
     */
    GI_BLOCK_FAIL_COUNT_HIGH,
} gi_block_t;

typedef enum
{
    GI_ABORT_NONE = 0,
    GI_ABORT_TX_FAILED,
    GI_ABORT_VCM_FAULT,
    GI_ABORT_BUS_LOST,
    GI_ABORT_INVERTER_LOST,
    GI_ABORT_ENGINE_TURNING,
    GI_ABORT_ERROR_RATE,
    /*
     * Spec 7 trip 5 (review B3, decided 2026-09-24 as option c): an interlock
     * signal going stale while the inhibit is LIVE is a latched abort, not a
     * non-latching gate on transmission.
     *
     * ONE REASON PER SIGNAL, deliberately. Spec 7 requires every trip to name
     * itself in the JSON and on the wire, and "a signal went stale" would send
     * a reader to the logs to find out which -- the BMS dropping off while the
     * VCM keeps talking (which the LV-connector disconnect test shows happens)
     * is a different event from the VCM going quiet, and the whole point of
     * option (c) over (b) is that these are worth stopping the drive for.
     */
    GI_ABORT_STALE_SOC,         /* 0x411 */
    GI_ABORT_STALE_CONTACTOR,   /* 0x440 */
    GI_ABORT_STALE_FAULT,       /* 0x617 */
    GI_ABORT_STALE_SHIFT,       /* 0x639 */
    GI_ABORT_STALE_RPM,         /* 0x054, once heard this arm cycle */
    GI_ABORT_SHORT_VCM_FRAME,   /* spec 7 trip 8: 0x051 with DLC < 6 */
    /*
     * Spec 7 trip 7 (review C1). "Failed transmit" has three forms, worth
     * telling apart in a log because they point at different things:
     *   NOT_QUEUED -- twai_transmit() refused it. Our software.
     *   TX_FAILED  -- the controller reported the attempt failed (arbitration
     *                 lost repeatedly, no ACK, bus-off). The wire.
     *   TX_LATE    -- RETIRED 2026-09-27 as an immediate trip. It is kept in
     *                 the enum so an older log or golden naming it still
     *                 decodes, and nothing sets it any more. What it used to
     *                 catch -- still outstanding when the VCM's next 0x051
     *                 arrived -- is now a SKIP, detected by the transmit
     *                 scheduler (spec 5.2 item 5) and tripped only when three
     *                 fall within one second.
     *   SKIPS      -- three skipped inhibit frames within 1 s (spec 7 trip 7 as
     *                 amended). The single skip is not a trip because the
     *                 inverter has already acted on the VCM's command carrying
     *                 that counter and ignores ours, so one skip costs one
     *                 slot; a stuck transmit path costs every slot, and this is
     *                 what tells them apart.
     */
    GI_ABORT_TX_NOT_QUEUED,
    GI_ABORT_TX_LATE,
    GI_ABORT_SKIPS,
    /*
     * Spec 7 trip 5 for 0x5A0 (added 2026-12-15, user, Q96): the failed-start
     * count went stale while live, under the evidence rule.
     * `diag_abort_reason` 16 "stale_failcount", diag schema 12. Append only.
     */
    GI_ABORT_STALE_FAILCOUNT,
} gi_abort_t;

/*
 * Why the device put ITSELF in OFF (spec 7's receive-error self-disarm, spec
 * 8's forced quiesce), reported in the JSON per spec 11.
 *
 * WHY THIS EXISTS AT ALL. Both paths set mode OFF and, in OFF, the worker no
 * longer receives -- so no key-on can clear it, no diag goes out, and the
 * device is indistinguishable from one somebody disarmed on purpose. Recovery
 * is a re-arm or a reboot, and a human deciding which needs to know which of
 * the three it is looking at. Cleared when the device is next armed, so it
 * describes the CURRENT OFF and not a previous one.
 */
typedef enum
{
    GI_SELF_OFF_NONE = 0,       /* not off, or off because someone asked */
    GI_SELF_OFF_RX_ERRORS,      /* spec 7: the driver went out from under us */
    GI_SELF_OFF_QUIESCE,        /* spec 8: another task is tearing the bus down */
} gi_self_off_t;

const char *gi_self_off_name(gi_self_off_t r);

typedef enum
{
    GI_DISABLE_NONE = 0,
    GI_DISABLE_M_MODE = 1,      /* wire values: diag byte 4, schema v2 */
    GI_DISABLE_LOW_SOC = 2,
    GI_DISABLE_FAIL_COUNT = 3,  /* spec 6.6, diag schema 12 (Q96) */
} gi_disable_t;

/* Pure lookups. No formatting, no state. */
const char *gi_block_name(gi_block_t b);
const char *gi_abort_name(gi_abort_t a);
const char *gi_disable_name(gi_disable_t d);
const char *gi_event_name(gi_event_kind_t k);

/* ------------------------------------------------------------ histograms -- */

#define GI_NBUCKETS 10
typedef struct
{
    uint32_t count;
    uint32_t min_us;
    uint32_t max_us;
    uint64_t sum_us;
    uint32_t buckets[GI_NBUCKETS];
} gi_hist_t;

/* Upper edges, microseconds; the last is the catch-all. */
extern const uint32_t gi_bucket_us[GI_NBUCKETS];

/* Histogram helpers, pure. */
void gi_hist_reset(gi_hist_t *h);
void gi_hist_add(gi_hist_t *h, uint32_t us);

/* -------------------------------------------------------- platform facts -- */

/*
 * Platform facts the core needs but must not go and read for itself. Supplied
 * fresh on each tick.
 */
typedef struct
{
    bool     can_enabled;       /* controller RUNNING, as spec 11 bus_on; name is a misnomer */
    bool     bus_ours;          /* we were the ones who enabled it */
    bool     err_valid;         /* bus_error_count below is meaningful */
    /*
     * Trip 6's error EVENTS since the driver's install (gi_errev_t, spec 7,
     * from 2026-12-10, Q58 and Q61), not the driver's raw interrupt count,
     * which the page reports as drv.bus_error. The name stays: the host runner
     * sets it, and each count it gives reads as one event.
     */
    uint32_t bus_error_count;
    /*
     * Frames STILL WAITING in the receive queue, not counting the one the
     * caller has just taken (spec 7 condition 9, added 2026-10-10, user).
     * Zero means drained, and the gate requires zero before going live.
     *
     * ZERO IS THE SAFE DEFAULT ON PURPOSE. A caller that memsets this struct
     * and fills only the fields it cares about -- which is what the host
     * runner does -- reads as "drained" and behaves exactly as it did before
     * condition 9 existed. The alternative, a separate validity flag whose
     * false reading blocks the gate, would stop such a caller going live at
     * all and would report a queue depth it never measured.
     *
     * The cost of that choice is that condition 9 is unexercised, not failed,
     * in a harness that leaves the field alone: it can only ever read
     * "drained" there. The shim's driver fake reports its own queue depth,
     * so the shim exercises it for real.
     */
    uint32_t rx_waiting;
} gi_bus_t;

#ifdef __cplusplus
}
#endif

#endif /* GI_TYPES_H */
