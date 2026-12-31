/*
 * gi_intercept -- layer 2 of the core: the 0x051 intercept.
 *
 * It takes each VCM 0x051, builds the answer the active module asks for with
 * the counter the VCM uses next, and follows that answer to the wire. It owns
 * trips 2, 6, 7 and 8, all of them about the link and our own transmits. It
 * detects a trip and returns its reason; it keeps no latch. It reads the
 * truck's signals (layer 3) and nothing of any module.
 */
#ifndef GI_INTERCEPT_H
#define GI_INTERCEPT_H

#include "gi_types.h"
#include "gi_signals.h"

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Slots in the trip 6 error-frame history. It only ever has to hold
 * err_min_trip entries -- the spec's threshold is 200 (user, 2026-12-13, Q95;
 * was 10) -- and gi_init() clamps err_min_trip to this, so a fixed ring is
 * enough and there is no allocation. Spec 11 sets the history's depth, and so
 * err_n's cap, at 200 (Q95; was 16), so the ring is exactly that.
 *
 * The clamp is a real behaviour change if anyone configures past it, so it is
 * deliberately loud rather than silent: see gi_init().
 *
 * err_head and err_n are uint8_t, so the ring must stay under 256.
 */
#define GI_ERR_RING 200
_Static_assert(GI_ERR_RING <= 255, "err_head and err_n are uint8_t");

/*
 * Spec 7 trip 6's W (user, 2026-12-10, Q58 and Q61): every error interrupt
 * within W after an error event's first interrupt belongs to that event. W is
 * measured from the event's FIRST interrupt, never from the latest one, so a
 * continuous storm still counts about one event per W. A build constant, in
 * microseconds, on the interrupt times (spec 7, corrected 2026-12-10, user,
 * Q64). Spec 7: W is 200 us (user, 2026-12-11, Q65), from the bench
 * measurement of the interrupt timing (variants errtime and errtimeap;
 * VALIDATION 7). A W of 300 us or more joins separate error frames 250-270 us
 * apart. A plain define, not a -D override: an override would be a build
 * switch (shared/tools R20).
 */
#define GI_ERR_EVENT_W_US 200

/*
 * What a module answers a VCM 0x051 with: a KIND, not a torque. No torque
 * value passes into this layer, and build_inhibit() has the bytes of the one
 * kind there is, so spec 1 goal 2 still holds by the absence of a code path.
 * In an image with a module that makes its own answers (GM_ANSWERS_BYTES) there
 * is one more way in, gi_ic_answer_bytes().
 */
typedef enum
{
    GI_ANSWER_NONE = 0,         /* the VCM's command stands */
    GI_ANSWER_ZERO_TORQUE,      /* engine off, zero torque (spec 4.1) */
} gi_answer_t;

/* ----------------------------------------------------------------- state -- */

/*
 * LAYER 2, THE 0x051 INTERCEPT: each VCM 0x051, our answer to it, what became
 * of that answer, and trip 6's error history.
 */
typedef struct
{
    /*
     * Spec 7 trip 6, the error-frame rate, as the user ruled it 2026-10-08
     * ("How the window moves"). The window SLIDES: the trip fires when any
     * err_min_trip error frames fall within err_window_us of each other. To
     * decide that, the only thing needed is the time of the Nth most recent
     * error frame, so this is a ring of the last GI_ERR_RING arrival times and
     * nothing else -- no window origin, no re-based count. aaab89a kept a
     * fixed 10 s block that re-based its count on expiry, which split any
     * burst straddling a block edge; 10 errors at 1 s spacing tripped from
     * only about 1 start phase in 10.
     *
     * err_last is the last bus_error_count this device saw while armed, and
     * have_err_last says whether it means anything yet. The counter is
     * cumulative since the driver was installed, so only its delta is an
     * event count. Seeding on the first armed read is what stops the whole
     * pre-arm history arriving as one burst.
     *
     * The ring itself, err_at[], is the struct's last member: see there.
     */
    uint8_t  err_head;              /* next slot to write */
    uint8_t  err_n;                 /* valid entries, saturating at the ring */
    uint32_t err_last;              /* last bus_error_count seen while armed */
    bool     have_err_last;

    /*
     * THE NEWEST QUALIFYING BURST (spec 7 trip 6, "wherever they fall in
     * time"; the tester's g57 norm-wide, 2026-12-13). err_burst_at is the
     * recorded time of the newest error frame that ends a qualifying run:
     * err_min_trip consecutive frames within err_window_us of each other.
     * gi_ic_err_history_tick() tests the run that ends at each frame as it
     * records it, so every run is tested once, at the moment it is the newest one.
     * Any err_min_trip frames within the window span at least the run that
     * starts at their oldest, so testing runs of consecutive frames is enough.
     *
     * WHY NOT THE RING ALONE. The verdict used to test only the newest
     * err_min_trip entries, so one more frame that widened that span past the
     * window hid a qualifying burst still under 10 s old. Scanning every run
     * in the ring is not enough either: a burst whose oldest frames have left
     * the GI_ERR_RING ring is no longer a run in it, and its newest frame can
     * still be recent. Kept here, the burst cannot leave until a newer one
     * replaces it or a key-on clears the history.
     */
    int64_t  err_burst_at;          /* newest frame of the newest qualifying run */
    bool     have_err_burst;        /* false: no qualifying run since key-on */

    /*
     * Spec 7 trip 7 (review C1). One inhibit frame may be outstanding at a
     * time -- the controller has a single TX buffer -- so a flag and the
     * frame's own timestamps are enough. tx_ok is incremented on COMPLETION,
     * not on queueing: "accepted into the driver's queue" is what the previous
     * implementation counted as a transmit.
     */
    bool     tx_pending;
    int64_t  tx_pending_since;      /* when it was queued */
    int64_t  tx_pending_t_rx;       /* the 0x051 it answers */
    bool     tx_pending_have_rx;
    /*
     * Spec 5 (review A4): how many inhibit frames were queued while something
     * of ours was still in the controller's single TX buffer. The diag pages
     * are the lowest-priority IDs on the bus, so one waiting for an idle gap
     * on a loaded bus delays the inhibit behind it. This is that hazard
     * happening, counted rather than assumed, and it is the number the
     * full-replay bench run exists to put a value on.
     */
    uint32_t tx_queued_behind;

    /*
     * Spec 3.1: what PASSIVE counts where INHIBIT would transmit. Deliberately
     * NOT tx_ok -- a reader of a log has to be able to tell a would-transmit
     * from a frame that really went on the wire, and conflating them would make
     * a PASSIVE drive indistinguishable from an INHIBIT drive in exactly the
     * dimension the mode exists to report on.
     */
    uint32_t would_tx;

    /*
     * A tripwire, not a statistic. gi_ic_emit() increments it when a code path
     * tries to transmit a real 0x051 from a mode that must not, which cannot happen
     * and therefore has to be visible if it ever does. Reported in the JSON;
     * any non-zero reading is a bug in the core, not a bus event.
     */
    uint32_t emit_refused;

    /*
     * SKIPPED INHIBIT FRAMES SINCE ARMING (spec 5.2 item 5), split by kind for
     * the 0x7F9 page. Counted here rather than read from the scheduler because
     * gi_on_inhibit_skip() is already called once per skip with its kind, so the
     * page and the status page cannot disagree about the count -- the failure
     * that made the split necessary in the first place, when the worker reported
     * one skip per deadline and the scheduler counted one per frame.
     *
     * skips_withdrawn -- removed at the deadline, never on the wire.
     * skips_late      -- went out late, or may have (the device cannot tell).
     * Never summed into a single field on the wire: they have different
     * meanings for a reader deciding whether the inverter saw our frame.
     */
    uint32_t skips_withdrawn;
    uint32_t skips_late;

    /* --- statistics --- */
    uint32_t tx_ok, tx_fail;
    uint32_t ctr_steps_ok, ctr_steps_bad;
    bool     have_last_ctr; uint8_t last_ctr;
    gi_hist_t rx_gap;               /* 0x051 inter-arrival */
    gi_hist_t response;             /* RX of 0x051 -> our frame queued */
    gi_hist_t decide;               /* RX of 0x051 -> gi_on_frame() done (spec 11) */
    bool     have_prev_051; int64_t prev_051;

    /* The last completion of ours: see gi_state_t's diag scheduling. */
    bool    have_tx_done; int64_t last_tx_done;

#if GM_SEVERAL
    /*
     * ONE USER AT A TIME (spec 1 goal 2). `answered`: the 0x051 just taken has
     * its answer, and a second one is refused (emit_refused). `asking`: the
     * module that is called now, by its place in gm_list.h. `owner`: the module
     * whose answer was the last one, so what becomes of it, and any trip of this
     * layer about it, is reported to that module.
     */
    bool    answered;
    uint8_t asking;
    uint8_t owner;
#endif

    /*
     * SPEC 7 TRIP 6'S ERROR RING, LAST ON PURPOSE (user, 2026-12-13, Q95: 200
     * slots, 1600 bytes). The worker copies the state for the status page
     * between two frames (spec 11's one-snapshot rule), and that must stay
     * short. So gen_inhibit.c copies everything up to this member and not the
     * ring, and takes the page's err_n, err_age_ms and err_burst with
     * gi_err_view() in the same copy (O(log n)). gen_inhibit.c checks that this
     * is the last member, so a member added below it fails the build.
     */
    int64_t  err_at[GI_ERR_RING];   /* arrival times, newest at err_head-1 */
} gi_intercept_t;

/*
 * Spec 11, "Trip 6's error history is reported" (user, 2026-10-12). What the
 * status page says about the trip 6 ring, taken from one state copy at one
 * time so the three values cannot disagree with each other.
 *
 * WHY A VIEW AND NOT THREE READS. `burst` is the trip's own verdict and the
 * page must not carry a second copy of the window test -- the whole point of
 * the user's 2026-10-08 ruling is that tightness and recency are two separate
 * comparisons, and a paraphrase on the page would drift from the trip it is
 * supposed to predict. So this calls the same err_burst_qualifies() the trip
 * calls.
 *
 * `n` is NOT gi_state_t's err_n. That one is how many entries the ring holds
 * since key-on; this is how many of them fall within the trip window of
 * `now`, which is what the spec asks for and what a reader will compare
 * against err_min_trip.
 */
typedef struct
{
    uint32_t n;             /* entries within err_window_us of `now` */
    bool     have_newest;   /* false when nothing has been recorded since key-on */
    int64_t  newest_us;     /* arrival time of the newest entry */
    bool     burst;         /* the trip 6 verdict evaluated at `now` */
} gi_err_view_t;

/*
 * Spec 7 trip 6's error EVENTS, from the controller's interrupts (user,
 * 2026-12-10, Q58 and Q61). Pure: the platform calls it from the TWAI
 * interrupt with that interrupt's decoded events and its time, and reads
 * `events` from the worker. `events` is what gi_bus_t's bus_error_count
 * carries to the core, so the core's ring holds events, recorded at the pass
 * that saw them, and its window and recency tests are unchanged.
 *
 * Two rules:
 *   - No count before the controller has received a frame. gi_errev_start()
 *     closes the gate at each driver start; the first interrupt that carries
 *     a frame received without error opens it. Until then error interrupts
 *     are dropped.
 *   - An event starts at an error interrupt, and every error interrupt within
 *     w_us after that START (inclusive) belongs to it. The first one after
 *     that starts the next event.
 *
 * ONE INTERRUPT CARRYING BOTH a received frame and a bus error is taken frame
 * first, so its error counts: the controller had received a frame whole by
 * the time it was read. Counting is the trip's conservative side.
 */
typedef struct
{
    bool     gate_open;     /* a frame has been received since the start */
    bool     in_event;      /* ev_start_us holds the current event's start */
    int64_t  ev_start_us;   /* time of the current event's first interrupt */
    uint32_t events;        /* error events counted, free-running */
    uint32_t dropped;       /* error interrupts before the gate opened */
} gi_errev_t;

void gi_errev_init(gi_errev_t *ev);
void gi_errev_start(gi_errev_t *ev);
void gi_errev_irq(gi_errev_t *ev, bool rx_frame, bool bus_error,
                  int64_t t_us, int64_t w_us);

/* ------------------------------------------------------------- functions -- */

/* A new arm; into OFF by whatever route; a key-off -> key-on (spec 7.1). */
void gi_ic_arm(gi_intercept_t *ic);
void gi_ic_off(gi_intercept_t *ic);
void gi_ic_key_on(gi_intercept_t *ic);

/* Every received 0x051, then the module's answer to it (returns trip 8). */
void gi_ic_take(gi_intercept_t *ic, const gi_config_t *cfg, uint8_t dlc,
                const uint8_t *data, int64_t now);
gi_abort_t gi_ic_answer(gi_intercept_t *ic, gi_mode_t mode,
                        gi_answer_t answer, uint8_t dlc,
                        const uint8_t *data, int64_t now, gi_emit_t *out);
#if GM_ANSWERS_BYTES
/*
 * A module's own answer to the 0x051 just taken: the 6 bytes that it made for
 * it. False, and nothing sent, if that 0x051 has an answer already.
 */
bool gi_ic_answer_bytes(gi_intercept_t *ic, const uint8_t answer[6],
                        int64_t now, gi_emit_t *out);
#endif

/* The module that is called now, and the one whose answer was the last one. */
static inline void gi_ic_set_asking(gi_intercept_t *ic, int module)
{
#if GM_SEVERAL
    ic->asking = (uint8_t)module;
#else
    (void)ic;
    (void)module;
#endif
}

static inline int gi_ic_owner(const gi_intercept_t *ic)
{
#if GM_SEVERAL
    return ic->owner;
#else
    (void)ic;
    return 0;
#endif
}
void gi_ic_decided(gi_intercept_t *ic, int64_t t_rx, int64_t t_end);

/* The one way out for every frame the core emits. */
void gi_ic_emit(gi_intercept_t *ic, gi_mode_t mode, gi_emit_t *out,
                const gi_frame_t *f);

/* What became of our answer. Each returns trip 7, or GI_ABORT_NONE. */
gi_abort_t gi_ic_tx_result(gi_intercept_t *ic, const gi_frame_t *f,
                           bool queued, bool behind, int64_t t_tx,
                           gi_events_t *ev);
gi_abort_t gi_ic_tx_done(gi_intercept_t *ic, bool ok, int64_t t_done,
                         gi_events_t *ev);
gi_abort_t gi_ic_skip(gi_intercept_t *ic, gi_skip_kind_t kind, bool trip,
                      bool live, int64_t now, gi_events_t *ev);

/* The scheduler gave the frame up at a stand-down: end the wait for it. */
void gi_ic_standdown(gi_intercept_t *ic);

/* The link: is the VCM's 0x051 arriving, and trip 2, judged only while live. */
bool gi_ic_link_up(const gi_signals_t *sig, const gi_config_t *cfg,
                   int64_t now);
gi_abort_t gi_ic_link_trip(const gi_signals_t *sig, const gi_config_t *cfg,
                           int64_t now);

/* Trip 6: the history, recorded on every armed loop, its verdict and its view. */
void gi_ic_err_reseed(gi_intercept_t *ic);
void gi_ic_err_history_tick(gi_intercept_t *ic, const gi_config_t *cfg,
                            int64_t now, const gi_bus_t *bus);
gi_abort_t gi_ic_error_trip(const gi_intercept_t *ic, const gi_config_t *cfg,
                            int64_t now);
void gi_ic_err_view(const gi_intercept_t *ic, const gi_config_t *cfg,
                    int64_t now, gi_err_view_t *out);

/*
 * The name of a skip kind. In the core because the core owns the enum, like
 * gi_abort_name() and gi_disable_name() -- and because a renderer that has to
 * spell the kinds itself is a second table that can disagree with this one.
 */
const char *gi_skip_name(gi_skip_kind_t k);

#ifdef __cplusplus
}
#endif

#endif /* GI_INTERCEPT_H */
