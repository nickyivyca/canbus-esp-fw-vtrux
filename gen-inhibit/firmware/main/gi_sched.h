/*
 * gi_sched -- the one transmit owner. Spec 5.2.
 *
 * PLATFORM-FREE, by item 8: this file and gi_sched.c compile unchanged on the
 * host against a virtual clock and a fake buffer. Everything that decides WHAT
 * goes next and WHEN lives here; only the calls into the TWAI driver and the
 * abort register live on the device side, behind gs_hal_t below.
 *
 * WHY A SCHEDULER AT ALL. The TWAI controller has ONE transmit buffer, fed
 * first-in-first-out by the driver, so a lowest-priority frame sitting in it
 * holds back a highest-priority frame queued behind it. On 2026-09-27 a 300 s
 * full-bus replay put one inhibit frame on the wire AFTER the VCM's next
 * command, with our diag page 0x7F3 going out 0.17 ms ahead of it having waited
 * ~10.5 ms for arbitration. The bus would have let the inhibit win; the
 * controller never offered it. Placement alone cannot fix that (5.1 item 4 is
 * amended to say so) -- preemption can.
 *
 * ------------------------------------------------------------------------
 * THE HARDWARE FACTS THIS IS BUILT ON, measured before being modelled (item 9,
 * run file artifacts/gen-inhibit/runs/txabort_full.json, firmware f6eb9ec):
 *
 *   - abort a frame AWAITING arbitration: removed, 162/162, never on the wire,
 *     buffer free in 6-21 us;
 *   - abort while TRANSMITTING on an idle bus: a no-op, the frame completes;
 *   - abort while TS = 1 UNDER CONTENTION: 7 of 8 had NO EFFECT -- the frame
 *     stayed in the buffer contending, with ARB_LOST and no completion event at
 *     all. THIS is why item 4 is a loop and not one abort;
 *   - the loop (re-abort while TS = 0, wait while TS = 1): 78 of 78 freed, at
 *     most 2 abort commands, 5/6/36 us from the first abort;
 *   - an aborted frame is reported as a SUCCESSFUL TRANSMISSION -- TX_IDLE plus
 *     TX_SUCCESS, msgs_to_tx falling to 0 -- in 169 of 169 cases where it never
 *     reached the wire.
 *
 * That last one is why the scheduler keeps its OWN record of what it handed
 * over (`held_class`, `held_seq`, `held_f`) and credits a completion from that
 * rather than from the driver. Nothing here trusts a completion by itself.
 * ------------------------------------------------------------------------
 */
#ifndef GI_SCHED_H
#define GI_SCHED_H

#include <stdbool.h>
#include <stdint.h>

#include "gen_inhibit_core.h"

/* ------------------------------------------------------- the narrow HAL --- */

/*
 * The controller's transmit buffer, as item 8 names it. Three states and not
 * two, because the difference between them is the difference between an abort
 * that works and an abort that does nothing.
 */
typedef enum
{
    GS_BUF_EMPTY = 0,       /* TBS set: nothing to abort */
    GS_BUF_AWAITING,        /* TBS clear, TS clear: abort removes it */
    GS_BUF_TRANSMITTING,    /* TBS clear, TS set: INCLUDES the arbitration
                             * field, so this does NOT mean the frame is
                             * certain to reach the wire, and an abort here may
                             * do nothing at all */
} gs_buf_t;

typedef struct
{
    /* Hand exactly one frame to the controller. false = refused. */
    bool     (*submit)(void *ctx, const gi_frame_t *f);

    /*
     * READ THE BUFFER STATE AND, IF IT IS AWAITING, ISSUE THE ABORT -- AS ONE
     * INDIVISIBLE STEP. Returns the state it found.
     *
     * WHY THIS IS ONE OPERATION AND NOT TWO. An earlier version had a separate
     * abort() and let the caller decide from buf_state(). That is unsafe on
     * hardware: the controller is independent and does not stop between the two
     * calls, so it can enter arbitration after the read and before the write, and
     * the command then lands at TS = 1 -- the measured no-effect case. On the
     * device this is the status read and the register write inside one critical
     * section, which is exactly what the item 9 probe did and for the same reason.
     *
     * It NARROWS the race; it cannot close it, because the controller keeps
     * running while our few cycles execute. The residual is the no-effect
     * outcome, and item 4's loop is what recovers from it. Raised by the
     * reviewing session, 2026-09-27, correcting my claim that the scheduler could
     * not reach that outcome at all.
     */
    gs_buf_t (*abort_if_awaiting)(void *ctx);

    /*
     * A plain read, for decisions that do not issue a command. EMPTY with no
     * driver up, so that a frame is still handed over then, and refused.
     */
    gs_buf_t (*buf_state)(void *ctx);

    /*
     * Is anything of ours still in the controller? On the device this is
     * msgs_to_tx != 0, which is attributable BY CONSTRUCTION rather than by an
     * invariant someone maintains -- the driver queues FIFO and the scheduler
     * hands over one frame at a time, so zero means our frame is done with.
     *
     * It does NOT say whether the frame reached the wire. Nothing available to
     * the device says that; see the deadline discussion below.
     */
    bool     (*outstanding)(void *ctx);

    /*
     * How many received frames are waiting in the receive queue now. On the
     * device this is msgs_to_rx.
     *
     * The scheduler reads it itself, right after outstanding() says the timed
     * inhibit has left the controller. Spec 7 trip 7 (user, 2026-11-23): the
     * count is taken after the completion is seen, not before, so it also
     * counts a frame that arrives between the two reads. A count passed in by
     * the caller is read before gs_tick() runs, which is the wrong order.
     */
    uint32_t (*rx_waiting)(void *ctx);

    /*
     * THE RE-READ PAST THE BOUND's clock and busy-wait (spec 5.2 item 5, user
     * 2026-11-27; gi_sched.c reread_past_bound()). Used only while a withdrawn
     * inhibit is held past item 4's bound.
     *   now_us:  microseconds, monotonic. On the device esp_timer.
     *   spin_us: wait `us` microseconds without blocking, so no other task
     *            runs between two reads. On the device esp_rom_delay_us().
     * Through the HAL so that a host build times them on its own clock.
     */
    int64_t  (*now_us)(void *ctx);
    void     (*spin_us)(void *ctx, uint32_t us);

    void *ctx;
} gs_hal_t;

/* ----------------------------------------------------------- the classes -- */

typedef enum
{
    GS_CLASS_INHIBIT = 0,   /* 0x051, highest */
    GS_CLASS_PROBE,         /* 0x7F0 RESPOND probe */
    GS_CLASS_TELEMETRY,     /* diag pages, and any later logging */
    GS_CLASS_N,
} gs_class_t;

/*
 * TELEMETRY IS A CLASS, NOT A LIST OF PAGES. The user's constraint: "even if we
 * do not have it yet now, we may in the future want to have functionality
 * logged during inhibit. So we should structure such that this is easier." A
 * later logging feature enqueues into GS_CLASS_TELEMETRY and inherits every
 * guarantee here without touching the inhibit path.
 */

#define GS_Q_INHIBIT    2   /* one live, one arriving: a third would mean the
                             * deadline logic failed, and a bigger queue would
                             * hide that instead of reporting it */
#define GS_Q_PROBE      1   /* ONE. A probe measures one 0x051, so a second
                             * queued behind it is stale by definition -- and a
                             * queue of 2 let the shim's single "last probe"
                             * record carry the wrong frame's identity. A drop is
                             * counted, which is the honest report. */
#define GS_Q_TELEMETRY  6   /* 5.2 item 6 requires drops to be COUNTED, so the
                             * depth is a tuning choice and not a guarantee */

/*
 * Skip timestamps kept for trip 7's sliding window. Larger than GS_SKIP_TRIP_N
 * so `skip_window` can report the true count in the last second rather than
 * saturating at the trip threshold -- the status page is meant to show how close
 * a run came, not just whether it crossed.
 */
#define GS_SKIP_RING    8

/* --------------------------------------------------------------- counters -- */

typedef struct
{
    uint32_t queued;
    /*
     * HANDED TO THE DRIVER. Distinct from `queued` (accepted into the class queue)
     * and from `sent` (seen to leave the controller), and all three are needed: the
     * RESPOND probe is counted at handover so its figure stays comparable with the
     * pre-scheduler record, where queueing and handing over were the same call.
     */
    uint32_t handed;
    uint32_t sent;          /* handed over AND seen to leave the controller */
    uint32_t aborted;
    uint32_t requeued;
    uint32_t dropped;       /* queue full */
    /*
     * The driver would not take the frame at handover. PER CLASS, because the
     * consequence differs: a refused INHIBIT is spec 7 trip 7's
     * GI_ABORT_TX_NOT_QUEUED and trips at once, while a refused telemetry page
     * stays queued and is retried. A single global count could not tell the
     * caller which had happened.
     */
    uint32_t refused;
    /*
     * TWO WAITS, because they answer different questions and one field could
     * only answer neither. `max_queue_us` is the spec's "longest wait" -- from
     * queued to handed to the controller. `max_hold_us` is how long the
     * CONTROLLER held it, which is the quantity item 4's one-frame guarantee is
     * about. D5 of the 2026-09-27 design review.
     */
    uint32_t max_queue_us;
    uint32_t max_hold_us;
    /*
     * FRAMES THIS ARM DID NOT QUEUE BUT MAY STILL SEE LEAVE. Spec 5.2 item 6 as
     * amended 2026-09-29.
     *
     * gs_rearm() deliberately keeps whatever the controller is holding -- the
     * hardware may really still have it, and forgetting it is the priority
     * inversion item 3 exists to prevent. The per-arm counters are cleared, so
     * without this term that frame's completion lands in the new arm as a `sent`
     * with nothing queued against it, and the balance reads one over. Measured on
     * 3 bench arms, +1 each.
     *
     * It is 0 or 1 in practice: only one frame can be in the controller. A
     * counter and not a flag because a frame carried across two re-arms in a row
     * is carried in twice, and a flag would report the second as the first.
     */
    uint32_t carried_in;
    /*
     * FRAMES GIVEN UP AND NEVER TO BE SENT (spec 5.2 item 6, 2026-09-29): at the
     * deadline, or because the inhibit stopped being live (a stand-down, see
     * gs_stats_t.standdown). Only the inhibit class can have any: item 5 forbids
     * sending a skipped inhibit later, so the frame leaves the accounting without ever
     * reaching `sent`, and without this term `queued` moves and nothing on the
     * right does.
     *
     * IT INCLUDES A FRAME THAT MAY HAVE REACHED THE WIRE LATE, which is the part
     * that reads wrong at first glance. At the deadline every outstanding inhibit
     * is handed to the abort loop -- the MAYBE_LATE verdict too -- and from then
     * on the `!aborting` guard in gs_tick() step 1 keeps the departure out of
     * note_left_controller(), so step 3 books it as aborted whether the abort
     * removed it or the controller finished it. "Withdrawn" here means withdrawn
     * from OUR accounting, not proven off the wire; the device cannot prove the
     * latter, which is what `skipped_late` and `late_on_wire` exist to say.
     *
     * So: cls[INHIBIT].withdrawn + cls[INHIBIT].dropped == skipped + standdown,
     * once any in-progress abort has completed. While one is still running the frame is
     * counted in `held` instead, which is what keeps the identity closed.
     */
    uint32_t withdrawn;
} gs_class_stats_t;

typedef struct
{
    /*
     * SKIPPED INHIBIT FRAMES (5.2 item 5). Withdrawn because they had not
     * reached the wire by the VCM's next 0x051. Never sent, always counted.
     * `skip_window` is the count inside the current 1 s trip-7 window.
     */
    /*
     * `skipped` IS THE TOTAL OF EVERY SKIP, and `late_on_wire` below is a SUBSET
     * of it, not an addition. Never sum them. Trip 7's window counts every skip,
     * because a frame that went out late and a frame that never went have the
     * same effect -- the inverter acted on one real VCM command either way -- and
     * a persistently late transmitter has to reach the 3-in-1 s window.
     */
    uint32_t skipped;
    uint32_t skip_window;   /* skips inside the last GS_SKIP_WINDOW_US */
    /*
     * THE SAME TOTAL, BROKEN DOWN BY KIND, and the breakdown is what the caller
     * reports to the core -- one call per skip, with its kind. The first version
     * had the worker call gi_on_inhibit_skip() once per DEADLINE, so a purge that
     * withdrew two queued frames counted two skips here and reported one there,
     * and the two numbers disagreed with nothing saying why. Reported through
     * counters like everything else the caller derives, so they cannot.
     *
     * skipped == skipped_withdrawn + skipped_late, always.
     */
    uint32_t skipped_withdrawn; /* removed at the deadline, never on the wire */
    uint32_t skipped_late;      /* went out late, or may have (late_on_wire) */

    /*
     * STAND-DOWNS (spec 5.2 items 5 and 6, user 2026-10-16). Inhibit frames given
     * up because the inhibit stopped being live: a section 6 release or a section
     * 7 trip that landed while an answer was queued or still in the controller.
     * They are withdrawn on purpose and nothing failed, so they are NOT skips:
     * they reach neither `skipped` nor trip 7's window, whether or not the frame
     * reached the wire.
     *
     * Booked when gs_withdraw_inhibits() gives the frame up, as a skip is booked
     * at its deadline. A queued frame is booked `withdrawn` in the same call; one
     * in the controller only when the item 4 loop removes it, and until then it is
     * in `held`, so this reads one short mid-withdrawal:
     *
     *   cls[INHIBIT].withdrawn + cls[INHIBIT].dropped == skipped + standdown
     *
     * A RE-ARM landing while the loop is still removing an inhibit the old arm
     * gave up counts it here too, in the new arm, beside its `carried_in`
     * (gs_rearm(); spec 5.2 item 6, 2026-10-16).
     *
     * The caller reports each one to the core, which ends its wait for that
     * frame's completion. On c65c45e a frame withdrawn from the controller at
     * stand-down was booked only in `withdrawn`, which the core never hears about,
     * so its wait never ended and no diag page went out until the re-arm (bench
     * B20 `liveflag-mmode`).
     */
    uint32_t standdown;

    /*
     * D6. A telemetry frame that COMPLETES GENUINELY while an abort is in
     * progress -- the measured no-op at TS = 1 -- is indistinguishable from one
     * the abort removed, because the driver reports both as TX_SUCCESS with
     * msgs_to_tx falling to 0. The scheduler requeues it, so the page goes out
     * twice. Harmless for a diag page and NOT harmless for the statistics, so
     * this counts every departure whose cause could not be determined:
     * `aborted` and `requeued` may each include up to this many double-sends.
     * A number that states what it does not know beats one that implies
     * precision it lacks.
     */
    uint32_t ambiguous_departures;

    /*
     * THE INTEGRATION-ORDER INVARIANT, and the only thing that pins an ordering
     * this file cannot see.
     *
     * Spec item 5 requires the deadline (gs_command_received) to be evaluated
     * when the VCM's next 0x051 is dequeued, BEFORE the answer to that command is
     * queued. gs_command_received() sets a DEADLINE TOKEN;
     * gs_queue_frame(GS_CLASS_INHIBIT) requires it, counts a violation if it is
     * absent, and clears it. One command, one deadline, one inhibit.
     *
     * AN EARLIER VERSION TESTED `inhibit_outstanding` INSTEAD AND DID NOT FIRE IN
     * THE COMMON CASE. It caught the ordering only when the PREVIOUS inhibit was
     * still outstanding; normally that one completed milliseconds earlier, so with
     * the calls swapped nothing was outstanding, no violation was counted, and the
     * deadline purge then withdrew the NEW inhibit as a skip on every command.
     * Trip 7 would have fired after three -- loud, but not through the counter
     * named as the pin, so the pin was not one. Caught by the reviewing session,
     * 2026-09-27.
     *
     * Counted and not refused: refusing would turn a caller-ordering bug into a
     * missed inhibit on the truck, which is worse than sending the frame and
     * saying loudly that the order was wrong. A mock-HAL case asserts this stays
     * 0, and that is what a mutation of the call order in gen_inhibit.c moves.
     */
    uint32_t order_violations;

    /*
     * Aborts, and how hard they were (item 4's loop). `abort_cmds` counts
     * commands issued, so abort_cmds > aborts means the loop had to go round.
     * `abort_bound_hit` is the case the spec says leaves the inhibit at the
     * head of its class and keeps trying.
     */
    uint32_t aborts;
    uint32_t abort_cmds;
    uint32_t abort_bound_hit;
    uint32_t abort_max_us;

#if GI_INSTRUMENT_ABORTWIN
    /*
     * MEASUREMENT ONLY -- how often the device reaches the window the pre-fix
     * `note_left_controller()` defect needed. `reached` is the precondition
     * (`held && aborting` at the gs_command_received call site); `free` adds
     * the live `outstanding()` test, which is the exact condition the pre-fix
     * code acted on. See gs_abortwin_note() for why the split matters and why
     * the shipping build cannot observe this without being asked to.
     */
    uint32_t abortwin_reached;
    uint32_t abortwin_free;
#endif

    /*
     * ON-TIME CLAIMS THAT CANNOT BE VERIFIED, and this counter is the whole
     * point of the honesty in the deadline note below. An inhibit's completion
     * is judged against the moment the worker DEQUEUES the VCM's next 0x051,
     * which is later than that frame's arrival by the receive backlog. A
     * completion observed while frames were already waiting in the RX queue
     * therefore proves nothing about ordering on the wire.
     *
     * A completion observed with an EMPTY RX queue is a genuine proof: the
     * VCM's next command had not arrived, because if it had it would be in the
     * queue. That is exact only up to the ISR latency between a frame reaching
     * the controller's hardware FIFO and the ISR moving it into the software
     * queue -- microseconds, and worth stating rather than glossing.
     *
     * So `ontime` counts verified on-time completions and `ontime_unverified`
     * counts the rest. Reported separately on the status page, never summed,
     * because a total would be a number whose failure looks like success.
     *
     * CHANGED 2026-11-23 (spec 7 trip 7, user). With frames waiting, the
     * verdict now waits until the worker has removed the frames counted when
     * the completion was seen (gs_t.verdict_left). If the VCM's next 0x051 is
     * one of them, the frame is a late skip. If not, it is on time, "with
     * frames waiting", and is counted in `ontime_unverified`. The field names
     * stay, so tools and goldens do not change. `unverified_max_backlog` is
     * the largest count for one of these.
     */
    uint32_t ontime;
    uint32_t ontime_unverified;
    uint32_t unverified_max_backlog;

    /* Trip causes, reported rather than acted on: the core owns the trips. */
    uint32_t tx_failed;     /* the controller reported a failure */
    uint32_t tx_refused;    /* the driver would not take the frame */
    /*
     * A SUBSET OF `skipped`: the frame went out late, or may have. Spec trip 7 as
     * amended 2026-09-27 makes this a skip rather than an immediate trip, because
     * the inverter has already acted on the VCM's command with that counter and
     * ignores ours. Counted separately so the status page shows which kind of skip
     * it was.
     */
    uint32_t late_on_wire;  /* completion observed AFTER the next 0x051 was
                             * dequeued: unambiguously late, trips at once */

    gs_class_stats_t cls[GS_CLASS_N];
} gs_stats_t;

/* ------------------------------------------------------------- the state -- */

typedef struct
{
    gi_frame_t f;
    int64_t    t_queued;
    uint32_t   seq;         /* identity, so a completion can be attributed */
    /*
     * THIS FRAME'S WAIT STARTED IN AN EARLIER ARM, so no wait figure in this arm
     * may be computed from `t_queued`. Set when a carried-in frame is aborted and
     * requeued: the requeue puts the OLD arm's timestamp back into the slot
     * (there is nowhere else to get one from -- the frame really has been waiting
     * that long), and the next handover would otherwise book an arm-length
     * max_queue_us. Same argument the spec makes for max_hold_us: it would be a
     * measurement the device did not make.
     */
    bool       carried;
    /*
     * WHICH DEADLINE THIS FRAME ANSWERS (spec 11, user 2026-10-12; reviewer's
     * reading, same day). `gs_t.deadline_n` as it stood when the frame was
     * QUEUED. Its completion is timed only while the two still agree, i.e.
     * while no further 0x051 has been dequeued since -- so a frame that
     * completed after the command it was racing is neither on time nor
     * unverified. It is not a skip either, and reaches no trip: the withdrawal
     * and trip 7 are the inhibit class's, and this only decides whether the
     * three timing figures take the completion.
     *
     * STAMPED AT QUEUE TIME AND NOT AT HANDOVER. A frame handed over after the
     * next command was dequeued would carry THAT command's number and be timed
     * against a deadline it was never racing -- which is the case this stamp
     * exists to catch, scored as a pass.
     */
    uint32_t   deadline_n;
} gs_slot_t;

typedef struct
{
    gs_slot_t q[GS_Q_TELEMETRY > GS_Q_INHIBIT ? GS_Q_TELEMETRY : GS_Q_INHIBIT];
    uint8_t   head;
    uint8_t   n;
    uint8_t   cap;
} gs_queue_t;

typedef struct
{
    const gs_hal_t *hal;

    gs_queue_t q[GS_CLASS_N];
    uint32_t   next_seq;

    /* What is in the controller right now, if anything. */
    bool       held;
    gs_class_t held_class;
    uint32_t   held_seq;
    int64_t    held_since;
    /*
     * A COPY of the frame handed over, not a pointer into the queue. It has been
     * popped, so a pointer would dangle -- and an aborted frame has to be
     * requeued from somewhere. This is also the record item 5 requires: the
     * scheduler knows which frame it aborted, because the driver cannot tell it.
     */
    gi_frame_t held_f;
    /*
     * THE HELD FRAME WAS HANDED OVER IN AN EARLIER ARM (spec 5.2 item 6, 2026-09-29).
     * Its hold began before this arm's counters existed, so its completion is
     * counted -- in `sent`, balanced by `carried_in` -- but contributes to no
     * duration. Booking it into max_hold_us produced 142-310 s figures on 90 s
     * arms, which is what put the whole identity in doubt.
     */
    bool       held_carried;
    /* The held frame's gs_slot_t.deadline_n, carried across the handover. */
    uint32_t   held_deadline_n;
    /*
     * THE HELD INHIBIT HAS ALREADY BEEN GIVEN UP AND BOOKED, as a skip at its
     * deadline or as a stand-down, so nothing may book it again. Without it a
     * stand-down landing while a deadline's abort was still running would count
     * one frame in both totals. Cleared at every handover.
     */
    bool       held_booked;

    /*
     * THE ABORT LOOP's state, kept across ticks so the loop does not block the
     * worker. Item 4: re-abort while the buffer is AWAITING, wait while it is
     * TRANSMITTING, bounded (GS_ABORT_BOUND_US); on the bound the inhibit stays
     * at the head of its class and we keep trying.
     */
    bool       aborting;
    int64_t    abort_since;
    uint32_t   abort_cmds_this;
    /*
     * A WITHDRAWN INHIBIT OUTLIVED THE BOUND (spec 5.2 item 5, user
     * 2026-11-26). The bound has been counted once for this abort; the loop
     * stays open and turns on every later pass until the buffer is free, with
     * nothing handed over behind it. Set by abort_step() on the pass that
     * reaches the bound; that pass and each later one re-reads the buffer for
     * up to 1 ms (2026-11-27). See abort_step(), gs_tick() step 3 and
     * reread_past_bound(). Cleared by begin_abort().
     */
    bool       abort_past_bound;
    /*
     * The loop was begun in an earlier arm (gs_rearm()). abort_max_us leaves it
     * out: its start is that arm's, and the time between the two arms is not the
     * loop's (Q201; as max_hold_us does for a carried frame, item 6).
     */
    bool     abort_carried;

    /*
     * WHICH CLASS'S COMPLETIONS ARE TIMED (spec 11, user 2026-10-12).
     * `ontime`, `ontime_unverified` and `unverified_max_backlog` are booked
     * for this class and for no other. Every other per-class figure, and the
     * whole skip and deadline machinery, is unaffected: those are about an
     * inhibit frame that may have reached the wire after the command it
     * answers, and spec 11 moves these three figures only.
     *
     * INHIBIT in every mode but RESPOND, where it is PROBE. RESPOND sends no
     * inhibit frame, so with the class fixed at INHIBIT its timing figures
     * read 0 -- a structural zero indistinguishable from a measurement of
     * perfect punctuality, which is the failure this ruling removes. The
     * probe answers the same command against the same deadline (the VCM's
     * next 0x051), so booking it is what lets RESPOND report the receive
     * backlog behind its own timing figures. RESPOND's clock starts after the
     * dequeue, so time a frame spent queued is otherwise invisible there.
     *
     * OBSERVE and PASSIVE keep INHIBIT and so read 0, which spec 11 asks for
     * and which is honest in those modes: neither puts a 0x051 on the wire,
     * so there is no completion to time.
     *
     * A PARAMETER OF gs_rearm() rather than a setter, for the same reason the
     * HAL is one: a mode change that forgot the setter would report that
     * structural zero again and nothing in the output would say so.
     */
    gs_class_t timed_class;

    /* The inhibit's deadline is the VCM's next 0x051 (item 5). */
    bool       inhibit_outstanding;
    uint32_t   inhibit_seq;
    int64_t    inhibit_handed;

    /*
     * THE INHIBIT'S VERDICT WAITS (spec 7 trip 7, user 2026-11-23). Two
     * states. In both, the held inhibit's departure is not credited as sent:
     * it stays `held` and outstanding, so nothing is handed over behind it
     * (item 7 is unchanged).
     *
     * `credit_hold`: the deadline books the frame late. Set by
     * gs_rx_dequeued() when the worker removes the VCM's next 0x051 and the
     * frame's completion can not be placed before it:
     *   - path (ii), B4 l3s at gen-inhibit-bench_20261123T171226_4b15: the
     *     command was already waiting at the receive, and the completion was
     *     not yet seen;
     *   - path (i): the completion was seen with frames waiting, and the
     *     command is one of the frames counted then.
     * gs_command_received() then finds the inhibit outstanding with the
     * buffer EMPTY, and the EMPTY branch books late_on_wire and a late skip.
     * It ends the hold.
     *
     * `verdict_left`: the completion was seen with this many frames waiting
     * (counted after the completion read). The worker must remove that many
     * frames before the scheduler decides. Each gs_rx_dequeued() of another
     * frame takes one off. At 0 the frame is credited as sent and on time,
     * with frames waiting (`ontime_unverified`), at `seen_at`, with
     * `verdict_backlog` as its count.
     *
     * A STATE ON THE SCHEDULER, NOT A PARAMETER of gs_command_received(),
     * because the credit to stop is the one gs_tick() makes first, and the
     * wait lasts across several worker turns.
     */
    bool       credit_hold;
    uint32_t   verdict_left;
    uint32_t   verdict_backlog;
    int64_t    seen_at;

    /*
     * THE DEADLINE TOKEN. Set by gs_command_received(), consumed by queueing an
     * inhibit. One bit, because the property is one bit: "has a deadline been
     * evaluated since the last inhibit was queued". A counter would invite
     * reasoning about how far apart the two calls are, which is not the question.
     */
    bool       deadline_token;

    /*
     * HOW MANY DEADLINES THIS ARM HAS EVALUATED. Incremented by
     * gs_command_received(), AFTER it has observed a completion -- a frame
     * that finished before this dequeue is on time in the only sense the
     * device can evaluate, and incrementing first would score every on-time
     * completion as a straggler.
     *
     * A counter and not the one-bit token beside it: the question here is
     * "which deadline", not "has one been evaluated", and the token is
     * consumed by a queueing while this must outlive one.
     *
     * Per arm, like every other figure. gs_rearm() leaves both this and
     * held_deadline_n at 0, so a frame carried in across the re-arm is timed
     * against the new arm's first command -- which is the behaviour an
     * outstanding frame had before this field existed.
     */
    uint32_t   deadline_n;

    /*
     * TRIP 7'S SLIDING WINDOW. A ring of recent skip timestamps, because "3
     * within 1 s" is a sliding window and the first implementation made it a
     * fixed one: it started at the first skip and reset a second later, so three
     * skips inside 0.15 s that straddled the reset never tripped. D2 of the
     * 2026-09-27 review.
     *
     * There is no sentinel. The old code used `start == 0` for "not started",
     * which is a legal timestamp on a virtual clock that begins at 0 -- the same
     * trap gen_inhibit_core.h records for due_us, in a file that had just
     * quoted it.
     */
    int64_t    skip_ts[GS_SKIP_RING];
    uint8_t    skip_ts_n;   /* valid entries, saturating at GS_SKIP_RING */
    uint8_t    skip_ts_head;

    gs_stats_t st;
} gs_t;

/* --------------------------------------------------------------- the API -- */

void gs_init(gs_t *s, const gs_hal_t *hal);

/*
 * Reset the counters and drop every queue, as an arm does. Does NOT touch the
 * controller: the caller owns bus bring-up and teardown.
 */
void gs_reset(gs_t *s);

/*
 * Re-arm: clear the queues and the counters, KEEP the hardware-facing state.
 *
 * Use this on a mode change, never gs_init(). gs_init() memsets everything
 * including `held`, `held_f` and `aborting`, and the controller may still be
 * holding a frame from the previous arm -- a diag page awaiting arbitration, or an
 * inhibit on an INHIBIT->INHIBIT re-arm. A scheduler that has forgotten what the
 * hardware holds will hand over the next frame, twai_transmit will queue it BEHIND
 * the old one in the driver's FIFO, and that is the priority inversion item 3
 * exists to prevent -- with the old frame's departure credited to the new one.
 *
 * `timed` NAMES THE CLASS WHOSE COMPLETIONS ARE TIMED -- GS_CLASS_PROBE in
 * RESPOND, GS_CLASS_INHIBIT everywhere else (spec 11, user 2026-10-12). It is
 * a parameter and not a setter so that a mode change cannot leave the previous
 * arm's answer in place; see `timed_class`.
 *
 * THE HAL IS A PARAMETER AND NOT PRESERVED FROM THE STRUCT. The first version took
 * only `s` and kept the existing pointer, which is NULL on a statically-allocated
 * scheduler that has never been gs_init()ed -- so the very first arm produced a
 * scheduler with no HAL and segfaulted on the first submit. Passing it makes that
 * state unreachable instead of relying on an init call nobody can see from here.
 */
void gs_rearm(gs_t *s, const gs_hal_t *hal, gs_class_t timed);

/*
 * Withdraw every inhibit: purge the class queue and start the abort loop on a held
 * one. Each frame given up, queued or held, is counted as a stand-down
 * (`standdown`), never as a skip (spec 5.2 item 5, user 2026-10-16), unless its
 * deadline has already booked it as one.
 *
 * CALL THIS WHENEVER THE CORE STOPS BEING LIVE -- any abort, any disable, any mode
 * change out of INHIBIT. Without it a refused inhibit stays queued and is retried
 * every tick: the core latches off on the refusal, the retry then succeeds, and an
 * inhibit frame reaches the wire AFTER the trip that was supposed to stop us
 * transmitting.
 */
void gs_withdraw_inhibits(gs_t *s, int64_t now);

/*
 * The same for the answers of one module: `owner` is its place in the image's
 * list (gi_frame_t's owner, spec 3.4). No other module's frame is touched.
 */
void gs_withdraw_owner(gs_t *s, uint8_t owner, int64_t now);

/*
 * Enqueue one frame. false = the class queue was full and the frame was
 * DROPPED, which is counted (item 6: telemetry is never lost silently).
 */
bool gs_queue_frame(gs_t *s, gs_class_t cls, const gi_frame_t *f, int64_t now);

/*
 * Drive the scheduler. Call on every worker iteration, not at one point: a
 * completion is then observed whenever it happens rather than only inside a
 * window, and the reactive path carries no blocking call.
 *
 * NO RECEIVE COUNT IS PASSED IN since 2026-11-23. A timed frame's count is
 * read through the HAL after its completion is seen (gs_hal_t.rx_waiting,
 * spec 7 trip 7), and no other frame is timed. Until then the caller read
 * msgs_to_rx before every call, which was the wrong order, and RESPOND's probe
 * was timed with it (spec 11 now puts the probe on the inhibit's path).
 */
void gs_tick(gs_t *s, int64_t now);

/*
 * What the deadline found. Three values and not a bool, because "skipped" and
 * "may have reached the wire late" feed DIFFERENT trips -- 3-within-1s for the
 * first, immediately for the second -- and a bool would have to pick one.
 */
typedef enum
{
    GS_DEADLINE_OK = 0,     /* the inhibit had already left the controller */
    GS_DEADLINE_SKIPPED,    /* withdrawn while awaiting: never on the wire */
    GS_DEADLINE_MAYBE_LATE, /* it went out late, or may have -- see below */
} gs_deadline_t;

/*
 * BOTH NON-OK VERDICTS ARE SKIPS and both move trip 7's window (spec trip 7,
 * amended 2026-09-27). They are distinct only so the caller and the status page
 * can say WHICH kind: never sent, or sent late. Neither trips on its own; only
 * TX_FAILED and a driver refusal still do.
 */

/*
 * The worker dequeued a VCM 0x051. This is the inhibit's DEADLINE (item 5).
 *
 * GS_DEADLINE_MAYBE_LATE IS DELIBERATELY PESSIMISTIC, and this is the one place
 * the measurement forces a judgement call. If the buffer is TRANSMITTING at the
 * deadline, the frame may complete on the wire (late) or the item 4 loop may
 * remove it -- and the device CANNOT TELL THOSE APART, because the driver
 * reports an aborted frame and a real completion identically, as TX_SUCCESS
 * with msgs_to_tx falling to 0 (169 of 169 measured). Spec 7 trip 7 says a frame
 * reaching the wire after the VCM's next command trips at once, so the safe
 * reading of an ambiguous case is the trip: under-reporting a late frame would
 * let a silently ineffective inhibit look healthy, which is the worst failure
 * this firmware has. The bench witness is what resolves it for real.
 *
 * WHY THIS IS THE DEQUEUE AND NOT THE ARRIVAL, stated here because it is the
 * limit of what the device can know. twai_message_t carries no timestamp in the
 * public API, and msgs_to_rx > 0 does not mean a 0x051 has arrived -- the
 * acceptance filter is accept-all, so the backlog holds every ID. There is no
 * way to learn the true arrival instant, so the deadline is evaluated here, and
 * the gap between arrival and dequeue is exposure that only the bench witness
 * can measure. It is NOT bounded by one frame time: a frame handed over earlier
 * can complete in that gap, physically late, and the device would see its
 * completion first and score it on time. Corrected 2026-09-27 after the
 * reviewing session showed the one-frame-time bound was wrong.
 *
 * SINCE 2026-11-23 THE DEVICE CLOSES THAT GAP (spec 7 trip 7, user). The
 * receive queue is first in, first out. So the frames counted when the
 * completion is seen arrived before the completion was seen. The verdict waits
 * until the worker has removed them (gs_rx_dequeued()):
 *   - The VCM's next 0x051 is one of them: `credit_hold` is set, and this
 *     call books a late skip through the EMPTY branch.
 *   - It is not: the frame is credited on time, with frames waiting.
 * A command that was already waiting at the receive, with the completion not
 * yet seen, is a late skip the same way (path (ii)).
 *
 * If this call finds a verdict still waiting without `credit_hold`, the
 * frames counted came after this command, which the worker removed first. So
 * none of them is this command, and the frame is on time, with frames
 * waiting. A departure first seen here is counted the same way. When the
 * receive blocked, the wake is the command's arrival, so a completion seen
 * then preceded it.
 *
 * RESPOND'S PROBE TAKES THE SAME PATH (spec 11, user 2026-11-23), with one
 * difference here: a probe is never withdrawn and is never a skip. A probe
 * held late (`credit_hold`) is left in the controller's record. Its departure
 * is credited as sent once this deadline has passed, so it is in neither
 * on-time count.
 */
gs_deadline_t gs_command_received(gs_t *s, int64_t now);

/*
 * The worker removed one frame from the receive queue. Call it after every
 * successful receive, before the sched_advance() that follows it.
 *
 * `vcm_cmd`: the frame is the VCM's 0x051. `waiting_before`: the frames
 * waiting when the worker called its receive, read only while an inhibit's
 * completion is not yet seen (0 otherwise).
 *
 * Only the verdict of a held frame of the timed class changes (the inhibit,
 * or RESPOND's probe, spec 11):
 *   - The verdict waits for counted frames (`verdict_left`). If this frame is
 *     the VCM's 0x051, the deadline books a late skip (`credit_hold`).
 *     Otherwise one counted frame is gone, and after the last one the frame
 *     is credited on time, with frames waiting.
 *   - No verdict waits, the frame is the VCM's 0x051 and it was already
 *     waiting: the deadline books a late skip (path (ii), spec 7 trip 7: "its
 *     completion was seen only after the VCM's next 0x051 had been
 *     dequeued").
 * gs_command_received() ends the hold, whatever it finds.
 */
void gs_rx_dequeued(gs_t *s, bool vcm_cmd, uint32_t waiting_before);

/* Does a timed frame's verdict wait for counted frames? */
bool gs_verdict_pending(const gs_t *s);

/*
 * Is a frame of the timed class (the inhibit, or RESPOND's probe) handed over
 * for this deadline, with its completion not yet seen and no verdict yet?
 * Only then does the worker need the count before its receive: path (ii)
 * applies to a completion not yet seen.
 */
bool gs_timed_in_flight(const gs_t *s);

/*
 * AN ANSWER WAITS FOR THE BUFFER (Q201, a draft until the user's yes): one is
 * queued, and only a look at the buffer can let it go. No event comes when the
 * controller ends an aborted frame, so the worker must look again soon and not
 * sleep until the next frame. False while a withdrawn answer is held past the
 * item 4 bound: each pass then reads the buffer for up to 1 ms (gs_tick() step
 * 3), and passes that follow at once would keep the core busy.
 */
bool gs_answer_waits(const gs_t *s);

/* Is an inhibit frame outstanding? Section 10: no telemetry goes out while one
 * is, which item 7 makes a property of the scheduler rather than a rule. */
bool gs_inhibit_outstanding(const gs_t *s);

/* Trip 7: 3 skips within 1 s. The window is advanced by gs_tick(). */
bool gs_skip_trip(const gs_t *s);

const gs_stats_t *gs_stats(const gs_t *s);

/* Rendered by the caller; the scheduler has no printf. */
int gs_json(const gs_t *s, char *buf, int buflen);

#if GI_INSTRUMENT_ABORTWIN
/* Measurement build only. See the definition in gi_sched.c. */
void gs_abortwin_note(gs_t *s);
#endif

#endif /* GI_SCHED_H */
