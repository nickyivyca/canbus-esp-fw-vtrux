/*
 * gi_sched -- the one transmit owner. See gi_sched.h for the contract and for
 * the hardware measurements every decision here rests on.
 *
 * NO PLATFORM CALLS. No printf, no allocation, no clock of its own, no spinning:
 * time arrives as an argument and the controller is reached only through
 * gs_hal_t. That is what lets the host suite compile this file unchanged and
 * drive it from a virtual clock (spec 5.2 item 8).
 */

#include <string.h>
#include <stdio.h>

#include "gi_sched.h"

/*
 * Item 4's bound: 1.5 ms (Q201, user, 2026-12-31; 1 ms before). It
 * is a backstop and not an operating parameter. The loop now ends only when the
 * aborted frame has left the wire, so it can last for the rest of that frame.
 * Reaching the bound is counted, and the spec says the inhibit then stays at the
 * head of its class and the scheduler keeps trying -- so the bound ends the
 * LOOP, not the attempt.
 *
 * EXCEPT FOR A WITHDRAWN INHIBIT (spec 5.2 item 5, user 2026-11-26): its loop
 * does not end at the bound. The bound is counted once, and the loop turns on
 * every later pass until the buffer is free (gs_tick() step 3).
 */
#define GS_ABORT_BOUND_US   1500

/*
 * THE RE-READ ON EACH PASS PAST THE BOUND (spec 5.2 item 5, user 2026-11-27,
 * tracker F5 option A): "re-read the controller about every 2 us, for up to
 * 1 ms, and issue the abort at the first read with TS = 0". The C3 measured
 * about 16 us of TS = 0 before each resend in error passive, 276 us apart
 * (VALIDATION.md 5.2), so 1 ms of reads 2 us apart meets at least three of
 * those windows. The 2 us is a busy-wait between two reads (gs_hal_t.spin_us),
 * so the reads are 2 us plus one read's own time apart.
 */
#define GS_REREAD_GAP_US    2
#define GS_REREAD_SPAN_US   1000

/* Trip 7: 3 skips within 1 s (spec 7 trip 7, amended 2026-09-27). */
#define GS_SKIP_WINDOW_US   1000000
#define GS_SKIP_TRIP_N      3

/*
 * Forward declarations. note_skip() is used by gs_queue_frame(), which sits above
 * it because the queue helpers belong together -- every path that loses an
 * inhibit frame while the inhibit is live must go through note_skip() so the
 * counters and trip 7's window cannot disagree about what happened. A frame given
 * up because the inhibit stopped being live is a stand-down instead, and goes
 * nowhere near it: see gs_withdraw_inhibits().
 */
static void     note_skip(gs_t *s, int64_t now, bool late);
static void     begin_abort(gs_t *s, int64_t now);
static void     end_verdict_wait(gs_t *s);
static uint32_t skips_in_window(const gs_t *s, int64_t now);

/* ------------------------------------------------------------- queueing --- */

static uint8_t cap_for(gs_class_t c)
{
    switch (c)
    {
    case GS_CLASS_INHIBIT:   return GS_Q_INHIBIT;
    case GS_CLASS_PROBE:     return GS_Q_PROBE;
    case GS_CLASS_TELEMETRY: return GS_Q_TELEMETRY;
    default:                 return 0;
    }
}

/*
 * MAY A FRAME OF THIS CLASS BE ABORTED to let an answer to 0x051 go first (spec
 * 5.2 item 3)? It is queued again, and goes out once more for each time it wins
 * the bus during an abort (user, 2026-12-31, Q202). Our own frames may. A class
 * whose frames must go out exactly once, such as a bridge's, says no here.
 */
static bool may_abort(gs_class_t c)
{
    switch (c)
    {
    case GS_CLASS_INHIBIT:
    case GS_CLASS_PROBE:
    case GS_CLASS_TELEMETRY:
    default:
        return true;
    }
}

static bool q_push(gs_queue_t *q, const gi_frame_t *f, int64_t now,
                   uint32_t seq, uint32_t deadline_n)
{
    if (q->n >= q->cap)
    {
        return false;
    }
    const int i = (q->head + q->n) % q->cap;
    q->q[i].f = *f;
    q->q[i].t_queued = now;
    q->q[i].seq = seq;
    /*
     * EXPLICITLY FALSE, because q_pop() does not clear the slot it leaves behind.
     * A slot reused after a requeue would otherwise still carry that frame's
     * `carried` flag and suppress this frame's max_queue_us -- a wait figure
     * reading 0 for a frame that really waited.
     */
    q->q[i].carried = false;
    q->q[i].deadline_n = deadline_n;
    q->n++;
    return true;
}

/*
 * Put a frame back AT THE HEAD, which is what item 4 requires of an aborted
 * telemetry frame: "requeues it at the head of the telemetry class". Ordinary
 * FIFO would send it behind pages queued while it was being aborted, so a page
 * could be starved by its own preemption.
 */
static bool q_push_head(gs_queue_t *q, const gs_slot_t *sl)
{
    if (q->n >= q->cap)
    {
        return false;
    }
    q->head = (uint8_t)((q->head + q->cap - 1) % q->cap);
    q->q[q->head] = *sl;
    q->n++;
    return true;
}

static const gs_slot_t *q_peek(const gs_queue_t *q)
{
    return (q->n == 0) ? NULL : &q->q[q->head];
}

static void q_pop(gs_queue_t *q)
{
    if (q->n == 0)
    {
        return;
    }
    q->head = (uint8_t)((q->head + 1) % q->cap);
    q->n--;
}

/* ---------------------------------------------------------------- set-up --- */

/* Move the head to the tail. */
static void q_to_tail(gs_queue_t *q)
{
    const gs_slot_t sl = q->q[q->head];
    q_pop(q);
    q->q[(q->head + q->n) % q->cap] = sl;
    q->n++;
}

void gs_init(gs_t *s, const gs_hal_t *hal)
{
    memset(s, 0, sizeof(*s));
    s->hal = hal;
    for (int c = 0; c < GS_CLASS_N; c++)
    {
        s->q[c].cap = cap_for((gs_class_t)c);
        s->q[c].head = 0;
        s->q[c].n = 0;
    }
    s->next_seq = 1;
    /*
     * The default is the mode the scheduler was written for, and it is also
     * what memset leaves behind -- written out so a reader does not have to
     * know that GS_CLASS_INHIBIT is 0. gs_rearm() overrides it per arm.
     */
    s->timed_class = GS_CLASS_INHIBIT;
}

void gs_reset(gs_t *s)
{
    const gs_hal_t *hal = s->hal;
    gs_init(s, hal);
}

void gs_rearm(gs_t *s, const gs_hal_t *hal, gs_class_t timed)
{
    /*
     * KEEP WHAT THE HARDWARE IS HOLDING. Everything else is per-arm and is cleared.
     * See the header for why gs_init() is the wrong call here: it forgets a frame
     * that is really in the controller, and the next handover then queues behind it
     * in the driver's FIFO.
     */
    const bool       held       = s->held;
    const gs_class_t held_class = s->held_class;
    const uint32_t   held_seq   = s->held_seq;
    const int64_t    held_since = s->held_since;
    const gi_frame_t held_f     = s->held_f;
    const bool       aborting   = s->aborting;
    const int64_t    abort_since = s->abort_since;
    const uint32_t   abort_cmds_this = s->abort_cmds_this;
    const bool       abort_past_bound = s->abort_past_bound;
    const bool       held_booked = s->held_booked;

    gs_init(s, hal);
    s->timed_class = timed;

    s->held = held;
    s->held_class = held_class;
    s->held_seq = held_seq;
    s->held_since = held_since;
    s->held_f = held_f;
    s->aborting = aborting;
    s->abort_since = abort_since;
    s->abort_cmds_this = abort_cmds_this;
    s->abort_past_bound = abort_past_bound;
    s->abort_carried = aborting;
    s->held_booked = held_booked;
    /*
     * SPEC 5.2 ITEM 6 (2026-09-29): declare the carried-over frame, because this
     * arm will see it leave and did not queue it.
     *
     * `held_carried` is set from `held` rather than preserved, so a frame carried
     * across two re-arms in a row is declared in each arm it survives into -- each
     * arm sees one departure it did not queue.
     */
    s->held_carried = held;
    if (held)
    {
        s->st.cls[held_class].carried_in++;
    }
    /*
     * A RE-ARM WHILE A WITHDRAWAL IS STILL RUNNING (spec 5.2 item 6, user
     * 2026-10-16). The old arm gave this inhibit up -- as a skip or a stand-down,
     * which is what `held_booked` records -- and booked it there; the item 4 loop
     * is still removing it, and will book `withdrawn` in THIS arm. Counted as a
     * stand-down here, beside its carried_in, so this arm's
     *   withdrawn + dropped == skipped + standdown
     * holds once the loop finishes, instead of reading one over for the rest of
     * the arm.
     */
    if (held && held_class == GS_CLASS_INHIBIT && aborting && held_booked)
    {
        s->st.standdown++;
    }
    /*
     * `inhibit_outstanding` is deliberately NOT restored: a new arm has no inhibit
     * of its own outstanding, and leaving it set would make the first
     * gs_queue_frame() of this arm look like an ordering violation.
     */
}

/* Below 0, `owner` is every module. An image with one module has one owner. */
static bool is_from(const gi_frame_t *f, int owner)
{
    return GM_N == 1 || owner < 0 || f->owner == owner;
}

static void withdraw_answers(gs_t *s, int owner, int64_t now)
{
    /*
     * STAND-DOWNS, NOT SKIPS (spec 5.2 item 5, user 2026-10-16). Whatever is given
     * up here is given up on purpose, because the inhibit stopped being live.
     * Nothing failed, and booking it as a skip would feed trip 7 with frames no
     * live inhibit missed.
     *
     * Until 2026-10-16 the queued route went through note_skip() and the held
     * route was booked only in `withdrawn`. The core hears of a lost frame only
     * through these counters, so after a held withdrawal it waited for that
     * frame's completion for ever and sent no diag page until the re-arm.
     */
    gs_queue_t *q = &s->q[GS_CLASS_INHIBIT];
    for (uint8_t left = q->n; left > 0; left--)
    {
        if (is_from(&q_peek(q)->f, owner))
        {
            q_pop(q);
            s->st.cls[GS_CLASS_INHIBIT].withdrawn++;
            s->st.standdown++;
        }
        else
        {
            q_to_tail(q);       /* once round the queue keeps its order */
        }
    }
    if (s->held && s->held_class == GS_CLASS_INHIBIT && is_from(&s->held_f, owner))
    {
        /*
         * Booked now, as a skip is booked at its deadline; `withdrawn` follows
         * when the loop removes it (gs_tick step 3). Not booked if its deadline
         * got there first, because then it is already a skip.
         *
         * `inhibit_outstanding` is cleared HERE and not at removal, so that a
         * deadline evaluated while the loop is still running cannot book the
         * same frame again as a skip. Nothing is handed over meanwhile: `held`
         * is still set.
         *
         * A VERDICT THAT WAITS ENDS HERE (spec 7 trip 7, 2026-11-23). The
         * frame has left the controller, but spec 5.2 item 5 counts a
         * stand-down "whether or not it reached the wire". The abort finds the
         * buffer EMPTY, and step 3 books it `withdrawn`.
         */
        end_verdict_wait(s);
        if (!s->held_booked)
        {
            s->held_booked = true;
            s->st.standdown++;
            s->inhibit_outstanding = false;
        }
        if (!s->aborting)
        {
            begin_abort(s, now);
        }
    }
    s->st.skip_window = skips_in_window(s, now);
}

void gs_withdraw_inhibits(gs_t *s, int64_t now)
{
    withdraw_answers(s, -1, now);
}

void gs_withdraw_owner(gs_t *s, uint8_t owner, int64_t now)
{
    withdraw_answers(s, owner, now);
}

bool gs_queue_frame(gs_t *s, gs_class_t cls, const gi_frame_t *f, int64_t now)
{
    if (cls >= GS_CLASS_N)
    {
        return false;
    }
    if (cls == GS_CLASS_INHIBIT)
    {
        /*
         * THE DEADLINE TOKEN, consumed here. Absent means gs_command_received()
         * was not called for this command before its answer was queued.
         *
         * This is EXACT, unlike the `inhibit_outstanding` test it replaced: that
         * one fired only when the PREVIOUS inhibit was still in flight, which is
         * the rare case. With the calls swapped the previous frame had normally
         * completed milliseconds earlier, so nothing was outstanding, no violation
         * was counted, and the deadline purge silently withdrew the NEW inhibit on
         * every command. Caught by the reviewing session, 2026-09-27.
         */
        if (!s->deadline_token)
        {
            s->st.order_violations++;
        }
        s->deadline_token = false;
    }
    s->st.cls[cls].queued++;
    if (!q_push(&s->q[cls], f, now, s->next_seq, s->deadline_n))
    {
        /*
         * Item 6: telemetry is never lost SILENTLY. A full queue drops the
         * newest, and the drop is counted per class. Dropping the newest rather
         * than the oldest keeps the oldest page's wait bounded by its own
         * position instead of letting a burst starve it indefinitely.
         *
         * D3: FOR THE INHIBIT CLASS A DROP IS A MISSED INHIBIT, so it is also a
         * skip and feeds trip 7 -- counting it only as `dropped` would lose it
         * from the trip that exists to catch a stuck transmit path. With the
         * deadline purge below this should be unreachable, and saying so is the
         * point: if `dropped` ever moves for the inhibit class, the purge is not
         * doing its job.
         */
        s->st.cls[cls].dropped++;
        if (cls == GS_CLASS_INHIBIT)
        {
            note_skip(s, now, false);   /* never went out */
        }
        return false;
    }
    s->next_seq++;
    return true;
}

/* ------------------------------------------------------------ the engine --- */

/*
 * Record one skip. Every path that loses an inhibit frame while the inhibit is
 * live comes here, so the window and the counters cannot disagree about what
 * happened. A stand-down does not (gs_withdraw_inhibits()).
 */
static void note_skip(gs_t *s, int64_t now, bool late)
{
    s->st.skipped++;
    if (late) { s->st.skipped_late++; }
    else      { s->st.skipped_withdrawn++; }
    s->skip_ts[s->skip_ts_head] = now;
    s->skip_ts_head = (uint8_t)((s->skip_ts_head + 1) % GS_SKIP_RING);
    if (s->skip_ts_n < GS_SKIP_RING)
    {
        s->skip_ts_n++;
    }
}

/* How many skips fall inside the last GS_SKIP_WINDOW_US, ending now. */
static uint32_t skips_in_window(const gs_t *s, int64_t now)
{
    uint32_t k = 0;
    for (uint8_t i = 0; i < s->skip_ts_n; i++)
    {
        if (now - s->skip_ts[i] < GS_SKIP_WINDOW_US)
        {
            k++;
        }
    }
    return k;
}

/*
 * Does the held frame's verdict wait (gs_t.credit_hold, gs_t.verdict_left)?
 * Only a frame of the arm's timed class: the inhibit, or RESPOND's probe,
 * which takes the same path (spec 11, user 2026-11-23). Any other class's
 * departure is credited as it is seen.
 */
static bool credit_held(const gs_t *s)
{
    return s->held && s->held_class == s->timed_class
        && (s->credit_hold || s->verdict_left > 0);
}

/* The verdict no longer waits: credited, booked late, or withdrawn. */
static void end_verdict_wait(gs_t *s)
{
    s->credit_hold = false;
    s->verdict_left = 0;
    s->verdict_backlog = 0;
}

static void note_left_controller(gs_t *s, int64_t now, uint32_t rx_backlog)
{
    end_verdict_wait(s);

    const gs_class_t c = s->held_class;
    const int64_t held_us = now - s->held_since;

    s->st.cls[c].sent++;
    /*
     * THE COMPLETION IS COUNTED; THE DURATION IS NOT, for a frame carried in
     * across a re-arm (spec 5.2 item 6, 2026-09-29). `sent` has to move or the
     * frame vanishes from the balance -- `carried_in` is the term that pays for
     * it -- but `held_since` is in the previous arm, so this arm cannot say how
     * long the hold was. It is not clamped to the re-arm instant either: that
     * would be a figure the device never measured, reported as if it had.
     */
    if (!s->held_carried
        && held_us > 0 && (uint32_t)held_us > s->st.cls[c].max_hold_us)
    {
        s->st.cls[c].max_hold_us = (uint32_t)held_us;
    }

    if (c == s->timed_class && s->held_deadline_n == s->deadline_n)
    {
        /*
         * AN ON-TIME CLAIM IS ONLY AS GOOD AS THE RECEIVE QUEUE WAS EMPTY.
         *
         * This completion happened before the worker dequeued the VCM's next
         * 0x051 -- that is what makes it "on time" in the only sense the device
         * can evaluate. But the dequeue lags the arrival by the backlog, so if
         * frames were already waiting here, the VCM's next command may ALREADY
         * have been on the wire when this frame completed, and the frame was
         * physically late. An empty queue rules that out, because an arrived
         * frame would be in it.
         *
         * Exact only up to the ISR latency between a frame reaching the
         * controller's hardware FIFO and the ISR moving it to the software
         * queue. Microseconds against a 3.97 ms minimum truck gap, but stated
         * rather than glossed.
         *
         * THE CLASS IS THE ARM'S, NOT ALWAYS INHIBIT (spec 11, user
         * 2026-10-12). The deadline is the same in either case -- the VCM's
         * next 0x051 -- and so is everything above it; what changes is which
         * answer to that command is being timed. See `timed_class`.
         *
         * AND IT MUST STILL BE THIS FRAME'S DEADLINE (reviewer, 2026-10-12).
         * The argument above is about a completion observed BEFORE the next
         * command was dequeued. A frame that outlived that command is timed
         * by neither counter: the empty queue it completed against says
         * nothing about whether it was punctual. The inhibit class cannot
         * reach here in that state -- the deadline withdraws it and books a
         * skip or late_on_wire -- but a probe can, because nothing withdraws
         * a probe and nothing should: it is not the frame the inverter acts
         * on, so it is never a skip and never a trip.
         */
        if (rx_backlog == 0)
        {
            s->st.ontime++;
        }
        else
        {
            s->st.ontime_unverified++;
            if (rx_backlog > s->st.unverified_max_backlog)
            {
                s->st.unverified_max_backlog = rx_backlog;
            }
        }
    }

    /*
     * SEPARATE FROM THE BOOKING ABOVE, and it stays keyed on INHIBIT whatever
     * the arm times. This flag is the deadline machinery's -- "an inhibit of
     * ours is in the controller" -- and clearing it on a probe's completion
     * would tell gs_command_received() that an outstanding inhibit had gone.
     */
    if (c == GS_CLASS_INHIBIT)
    {
        s->inhibit_outstanding = false;
    }

    s->held = false;
    s->held_carried = false;
    s->aborting = false;
}

/*
 * The frames counted at the completion are all removed, and none was the VCM's
 * next 0x051: on time, with frames waiting (spec 7 trip 7). Booked at the
 * instant the completion was seen, so the wait for the dequeues does not count
 * in the frame's hold.
 */
static void credit_after_wait(gs_t *s)
{
    const uint32_t backlog = s->verdict_backlog;
    note_left_controller(s, s->seen_at, backlog);
}

/*
 * outstanding() just said the held frame has left the controller.
 *
 * FOR A FRAME OF THE TIMED CLASS AT ITS OWN DEADLINE, THE QUEUE IS COUNTED
 * NOW, after that read and not before it (spec 7 trip 7, user 2026-11-23).
 * The timed class is the inhibit, or RESPOND's probe, which takes the same
 * path (spec 11, user 2026-11-23). The receive queue is first in, first out,
 * so every frame counted here arrived before the completion was seen. A frame
 * that arrives between the two reads is counted too: that is why the count is
 * read here and not passed in by the caller, who reads before gs_tick() runs.
 *   - 0: on time. An arrived 0x051 would be in the queue.
 *   - n > 0: the verdict waits until the worker has removed n frames
 *     (gs_rx_dequeued()). At the deadline it can not wait: see
 *     gs_command_received().
 *
 * Every other frame is credited at once and is not timed.
 */
static void see_departure(gs_t *s, int64_t now, bool at_deadline)
{
    uint32_t waiting = 0;
    if (s->held_class == s->timed_class && s->held_deadline_n == s->deadline_n)
    {
        waiting = s->hal->rx_waiting(s->hal->ctx);
        if (waiting > 0 && !at_deadline)
        {
            s->verdict_left = waiting;
            s->verdict_backlog = waiting;
            s->seen_at = now;
            return;
        }
    }
    note_left_controller(s, now, waiting);
}

/*
 * Start withdrawing whatever the controller holds. Item 4: re-abort while the
 * buffer is AWAITING, wait while it is TRANSMITTING. The first command is issued
 * here so that the common case -- the buffer already awaiting -- costs one tick
 * rather than two.
 */
static void begin_abort(gs_t *s, int64_t now)
{
    s->aborting = true;
    s->abort_since = now;
    s->abort_cmds_this = 0;
    s->abort_past_bound = false;
    s->abort_carried = false;
    s->st.aborts++;

    /*
     * ONE call, which reads the state and issues the command only if it is
     * AWAITING. Doing it as two calls let the controller slip into arbitration
     * in between, putting the command exactly where the measurement says it has
     * no effect.
     */
    if (s->hal->abort_if_awaiting(s->hal->ctx) == GS_BUF_AWAITING)
    {
        s->abort_cmds_this++;
        s->st.abort_cmds++;
    }
}

/*
 * A WITHDRAWN INHIBIT PAST THE BOUND, re-read densely (spec 5.2 item 5, user
 * 2026-11-27). Called with the pass's first read TRANSMITTING. Reads again
 * through abort_if_awaiting() (T8, unchanged) every GS_REREAD_GAP_US, for up to
 * GS_REREAD_SPAN_US from the first, and stops at the first read that is not
 * TRANSMITTING:
 *   - AWAITING: that read issued the command. The buffer frees some
 *     microseconds later, so the next pass reads the result (F7: a read that
 *     issued the command never ends the loop).
 *   - EMPTY: the frame is gone.
 * Returns the last read's state; TRANSMITTING when the span ran out.
 *
 * WHY A BUSY-WAIT IN THE PASS. With no other node a pass comes only every
 * 200 ms, at the worker's receive timeout, so one read per pass seldom lands
 * in the C3's 16 us of TS = 0 between resends. While the controller is error
 * active TS never reads 0 (VALIDATION.md 5.2, "Known limit"), and the pass
 * then spends the whole 1 ms and issues nothing.
 *
 * THE WAIT AND THE CLOCK ARE THE HAL'S (gs_hal_t.spin_us, now_us), so the host
 * builds time them on their own clocks.
 */
static gs_buf_t reread_past_bound(gs_t *s)
{
    const gs_hal_t *h = s->hal;
    const int64_t t0 = h->now_us(h->ctx);
    gs_buf_t b = GS_BUF_TRANSMITTING;

    while (b == GS_BUF_TRANSMITTING
           && h->now_us(h->ctx) - t0 < GS_REREAD_SPAN_US)
    {
        h->spin_us(h->ctx, GS_REREAD_GAP_US);
        b = h->abort_if_awaiting(h->ctx);
    }
    return b;
}

/*
 * One turn of item 4's loop. Returns true when the abort is finished with --
 * either the buffer is free, or the bound was reached.
 *
 * IT DOES NOT RE-ISSUE THE COMMAND WHILE TRANSMITTING. That is the case the
 * measurement showed has no effect (7 of 8 under contention), and repeating it
 * there would burn the bound on a no-op instead of waiting for the window where
 * the abort works -- which is the instant the frame loses arbitration and TS
 * falls to 0. Past the bound, for a withdrawn inhibit, it waits for that
 * window by re-reading for up to 1 ms (reread_past_bound()).
 */
static bool abort_step(gs_t *s, int64_t now)
{
    /*
     * The read and the conditional command are one operation, so there is no
     * window here for the controller to enter arbitration between deciding and
     * acting. What it returns is the state it actually acted on.
     */
    gs_buf_t b = s->hal->abort_if_awaiting(s->hal->ctx);

    /*
     * THE BOUND (item 4), checked at the pass's first read, and only while no
     * command could be issued. It is counted once, on the pass that reaches it.
     * A lower class ends the loop here; gs_tick() step 2 opens a new one later.
     *
     * A WITHDRAWN INHIBIT STAYS IN THE LOOP, and this same pass re-reads (spec
     * 5.2 item 5, user 2026-11-27): the limit is a time, so every pass that
     * starts past it re-reads, the first one too. 709b69ff set the past-bound
     * state in step 3 and returned, so the re-read began on the next
     * gs_tick(), up to 200 ms later on a quiet bus. (In the tester's emulation,
     * 2026-11-27, that next gs_tick() came 3 us later, from dispatch_emits()'s
     * tick for the pass's page. Its dense pass at +400 ms from the latch had
     * another cause: the latch's withdrawal came a pass late, at +200 ms.
     * gen_inhibit.c live_fell() says why.)
     */
    if (b == GS_BUF_TRANSMITTING && !s->abort_past_bound
        && now - s->abort_since >= GS_ABORT_BOUND_US)
    {
        s->st.abort_bound_hit++;
        if (!(s->held && s->held_class == GS_CLASS_INHIBIT))
        {
            return true;
        }
        s->abort_past_bound = true;
    }

    /* Past the bound, a withdrawn inhibit only (spec 5.2 item 5): see above. */
    if (s->abort_past_bound && b == GS_BUF_TRANSMITTING)
    {
        b = reread_past_bound(s);
    }

    if (b == GS_BUF_EMPTY)
    {
        const int64_t took = now - s->abort_since;
        if (!s->abort_carried
            && took > 0 && (uint32_t)took > s->st.abort_max_us)
        {
            s->st.abort_max_us = (uint32_t)took;
        }
        return true;
    }
    if (b == GS_BUF_AWAITING)
    {
        s->abort_cmds_this++;
        s->st.abort_cmds++;
        /*
         * A READ THAT ISSUED THE COMMAND NEVER ENDS THE LOOP, not even at the
         * bound (spec 5.2 item 6, tracker F7, user 2026-11-26). The command
         * frees the buffer 6-21 us later, so the frame is still there when
         * this returns. Ending the loop here left a lower-class frame held
         * with `aborting` clear, and the next pass's step 1 saw the buffer
         * free and credited it `sent`: a page that never reached the wire,
         * booked as if it had, so lost silently. The next pass reads the
         * result instead: EMPTY books it aborted and requeued (step 3).
         */
        return false;
    }
    /*
     * GS_BUF_TRANSMITTING: no command was issued. Wait for TS to fall. Past the
     * bound (a withdrawn inhibit), only a free buffer ends this loop.
     */
    return false;
}

static gs_class_t next_class(const gs_t *s, bool *found)
{
    for (int c = 0; c < GS_CLASS_N; c++)
    {
        if (s->q[c].n > 0)
        {
            *found = true;
            return (gs_class_t)c;
        }
    }
    *found = false;
    return GS_CLASS_N;
}

void gs_tick(gs_t *s, int64_t now)
{
    /* Trip 7's window slides; nothing to advance, only to recompute. */
    s->st.skip_window = skips_in_window(s, now);

    /*
     * 1. Has what the controller held left it? This is the only completion
     *    signal available, and it cannot distinguish a real transmission from an
     *    aborted one -- the driver reports both as TX_SUCCESS. The scheduler's
     *    own record of WHAT it handed over is what makes the credit correct
     *    (item 5), which is why held_class is consulted and not the alert.
     */
    /*
     *    THE `!s->aborting` GUARD IS LOAD-BEARING. The driver reports an aborted
     *    frame exactly as it reports a real transmission, so "it left the
     *    controller" alone would credit an ABORTED frame as sent -- which is the
     *    same confusion item 5 exists to prevent, one level down in the class
     *    statistics. While an abort is in progress the departure belongs to step
     *    3, which counts it as aborted and requeues it.
     *
     *    `!credit_held(s)`: the held timed frame's verdict waits, for the
     *    deadline or for counted frames (gs_t.credit_hold, gs_t.verdict_left),
     *    so its departure is not credited here.
     */
    if (s->held && !s->aborting && !credit_held(s)
        && !s->hal->outstanding(s->hal->ctx))
    {
        see_departure(s, now, false);
    }

    /*
     * 2. Preemption. An inhibit is waiting and the controller holds something
     *    of a lower class: abort it (item 4) and put it back at the head of its
     *    class (item 6 -- aborted and requeued, both counted).
     */
    if (!s->aborting && s->held && s->held_class != GS_CLASS_INHIBIT
        && may_abort(s->held_class)
        && s->q[GS_CLASS_INHIBIT].n > 0
        && s->hal->buf_state(s->hal->ctx) == GS_BUF_AWAITING)
    {
        /*
         * ONLY WHEN THE BUFFER IS AWAITING. If it is TRANSMITTING we simply
         * WAIT -- we do not enter the abort state at all -- and step 1 credits
         * the frame as sent when it finishes.
         *
         * THE FIRST VERSION ENTERED THE ABORT STATE REGARDLESS, and a test
         * caught what that costs. With the buffer transmitting, no command can
         * be issued (item 4 waits), so the scheduler sat in the abort state until
         * the frame COMPLETED ON THE WIRE -- and then, because the `!aborting`
         * guard had skipped the completion path, treated the departure as an
         * abort and REQUEUED it. Every preempted-but-completed telemetry page
         * went out TWICE. That is worse than a statistics error: it doubles
         * telemetry traffic in exactly the contended situation where the
         * scheduler exists to protect the bus.
         *
         * Waiting instead is also what spec 5.2 item 4 actually says: "A frame
         * already being transmitted cannot be aborted (the controller finishes
         * it); the inhibit waits for it." If the frame later loses arbitration
         * the buffer returns to AWAITING and the next tick aborts it -- which is
         * the only window where the command works.
         */
        begin_abort(s, now);
    }

    /*
     * 3. Turn the abort loop. Nothing is handed over while it runs: item 3 says
     *    at most one frame is with the driver at a time, and handing over during
     *    an abort would put the new frame behind the one being removed.
     */
    if (s->aborting)
    {
        if (!abort_step(s, now))
        {
            return;
        }
        s->aborting = false;
        if (s->held && !s->hal->outstanding(s->hal->ctx))
        {
            /*
             * The aborted frame is gone. Requeue it at the head of its class --
             * unless it was the inhibit being withdrawn at its deadline, which
             * gs_command_received() has already accounted for as a skip and
             * must NOT be sent later.
             */
            const gs_class_t c = s->held_class;
            /*
             * D6. The frame left during an abort, and the device CANNOT tell
             * whether the abort removed it or it completed on the wire -- the
             * driver reports both as TX_SUCCESS with msgs_to_tx 0. Requeueing is
             * the safe choice for telemetry (a page sent again is harmless; one
             * silently lost is not), but it means `aborted` and `requeued` may
             * include double-sends, bounded by this counter.
             */
            s->st.ambiguous_departures++;
            if (c != GS_CLASS_INHIBIT)
            {
                gs_slot_t sl;
                sl.f = s->held_f;
                sl.t_queued = s->held_since;
                sl.seq = s->held_seq;
                /*
                 * `t_queued` here is the handover instant of an EARLIER ARM when
                 * the frame was carried in, so the flag travels with the frame
                 * and the next handover leaves max_queue_us alone.
                 */
                sl.carried = s->held_carried;
                /*
                 * The frame still answers the command it was queued for; an
                 * abort and a requeue do not give it a new deadline. Without
                 * this the field is whatever was on the stack.
                 */
                sl.deadline_n = s->held_deadline_n;
                s->st.cls[c].aborted++;
                if (q_push_head(&s->q[c], &sl))
                {
                    s->st.cls[c].requeued++;
                }
                else
                {
                    s->st.cls[c].dropped++;
                }
            }
            else
            {
                s->st.cls[GS_CLASS_INHIBIT].aborted++;
                /*
                 * An inhibit only ever reaches the abort loop to be WITHDRAWN:
                 * preemption (step 2) aborts lower classes, never this one, so
                 * the only callers are gs_withdraw_inhibits() and the deadline.
                 * Item 5 forbids sending it later, so this is where the frame
                 * leaves the accounting and the identity's term is booked.
                 */
                s->st.cls[GS_CLASS_INHIBIT].withdrawn++;
                s->inhibit_outstanding = false;
                end_verdict_wait(s);
            }
            s->held = false;
            s->held_carried = false;
        }
        else if (s->held)
        {
            /*
             * The loop ended and the driver still counts the frame. Nothing is
             * handed over.
             *
             * A lower class: the bound was reached. Step 2 starts a new abort
             * on a later pass, while an inhibit waits and the buffer reads
             * AWAITING (item 4).
             *
             * An inhibit gets here only when the buffer read EMPTY before the
             * driver's count fell: abort_step() never ends a withdrawn
             * inhibit's loop at the bound, and from the pass that reaches it
             * re-reads on that pass and every later one. The loop is kept
             * open, as below, and the next pass reads the result.
             *
             * A WITHDRAWN INHIBIT STAYS IN THE LOOP (spec 5.2 item 5, user
             * 2026-11-26). An inhibit is here only to be withdrawn, at its
             * deadline or as a stand-down, and nothing else would abort it
             * again: step 2 aborts lower classes only, a stand-down calls
             * gs_withdraw_inhibits() once, on the falling edge of the live
             * flag, and a frame already booked is not booked again at the next
             * deadline. On a bus with no other node the controller retries it
             * unacknowledged, so a single read every 200 ms may never land
             * between retries; it then stayed in the controller for good and
             * went out, stale, when a node came back. So the loop stays open,
             * and the abort is issued again on every later pass until the
             * buffer is free. Telemetry waits behind it. The pass that reaches
             * the bound, and each later one, re-reads the buffer for up to
             * 1 ms (abort_step(),
             * reread_past_bound(); user 2026-11-27), since one read a pass
             * seldom lands in the 16 us of TS = 0 the C3 has between resends.
             *
             * Keeping `aborting` set also keeps the departure out of step 1
             * and gs_command_received(): step 3 books it `withdrawn`, never
             * `sent` (item 6).
             */
            if (s->held_class == GS_CLASS_INHIBIT)
            {
                s->aborting = true;
                s->abort_past_bound = true;
            }
            return;
        }
    }

    /*
     * 4. Hand over the next frame, highest class first, FIFO within a class.
     *    Item 7 falls out of this rather than being a separate rule: while an
     *    inhibit is outstanding, `held` is true, so nothing else can go.
     */
    if (!s->held)
    {
        bool found = false;
        const gs_class_t c = next_class(s, &found);
        if (!found)
        {
            return;
        }
        const gs_slot_t *sl = q_peek(&s->q[c]);
        if (sl == NULL)
        {
            return;
        }
        /*
         * A probe honours its due time; the caller owns the wait (the core's
         * `have_due` contract says spinning is a platform behaviour). If it is
         * not due yet, nothing else may jump it: the classes are a priority
         * order, not a race.
         */
        if (sl->f.have_due && now < sl->f.due_us)
        {
            return;
        }
        /*
         * NOT WHILE THE CONTROLLER IS STILL SENDING (Q201, user,
         * 2026-12-31). The driver can hold nothing with a frame of ours still
         * on the wire: an abort that met it as it started. What is loaded then
         * takes its place on the wire. The step 3 loop does not cover it: past
         * the bound a page's loop ends, and a new arm begins with no loop. The
         * next look is soon if an answer waits (gs_answer_waits()).
         */
        if (s->hal->buf_state(s->hal->ctx) == GS_BUF_TRANSMITTING)
        {
            return;
        }

        const int64_t wait_us = now - sl->t_queued;
        if (!sl->carried
            && wait_us > 0 && (uint32_t)wait_us > s->st.cls[c].max_queue_us)
        {
            s->st.cls[c].max_queue_us = (uint32_t)wait_us;
        }

        if (!s->hal->submit(s->hal->ctx, &sl->f))
        {
            /*
             * The driver refused. Trip 7 counts this at once for an inhibit;
             * for anything else it stays queued and is retried next tick, which
             * is why it is counted but not dropped.
             */
            s->st.tx_refused++;
            s->st.cls[c].refused++;
            return;
        }

        s->st.cls[c].handed++;
        s->held = true;
        s->held_class = c;
        s->held_seq = sl->seq;
        s->held_f = sl->f;
        s->held_since = now;
        s->held_carried = sl->carried;
        s->held_deadline_n = sl->deadline_n;
        s->held_booked = false;
        if (c == GS_CLASS_INHIBIT)
        {
            s->inhibit_outstanding = true;
            s->inhibit_seq = sl->seq;
            s->inhibit_handed = now;
        }
        q_pop(&s->q[c]);
    }
}

#if GI_INSTRUMENT_ABORTWIN
/*
 * Count how often this call is entered in the state the pre-fix defect needed.
 *
 * NOT static, deliberately: a static helper is inlined away and then an ELF
 * symbol check naming it passes on a measurement image, which is the exact gap
 * the reviewer's M5 mutation found in the txabort row of E3.
 *
 * The early return is what keeps this free. `outstanding()` is a
 * twai_get_status_info() call on the device, and the shipping code never makes
 * it while aborting -- `!s->aborting` short-circuits ahead of it -- so the read
 * has to be added here, and it is added ONLY inside the state being measured.
 *
 * WHAT IT MEASURED, 2026-10-04, bench WiCAN, 90 s saturated case 3 arm:
 * reached 0, free 0, against 1463 aborts / 8997 commands / 8983 transmissions.
 * The precondition was never reached. Since `reached` was 0 the added
 * twai_get_status_info() never ran either, so the arm cannot have been
 * perturbed by its own instrument.
 *
 * WHY IT IS 0, AND THIS CORRECTS 19577a8's COMMIT MESSAGE, which says the 1 ms
 * bound closes each abort before the next command arrives. IT DOES NOT, and the
 * counters say so: abort_step() tests GS_BUF_EMPTY *before* it tests the bound,
 * `abort_bound_hit` is 0 in every recorded arm, and `abort_max_us` -- which is
 * `now - abort_since` at the EMPTY exit -- is 0 in all but one (f977d81's single
 * 73 us sample). So every abort closed inside the tick that opened it; the bound
 * never engaged. Two distinct claims, both true, which that message conflated:
 *
 *   OBSERVED   aborts open and close within one tick, having begun 17-161 us
 *              after the inhibit was queued (inhibit max_queue_us across the
 *              arms, i.e. just after a command), while the next command is
 *              >= 2503 us away (rx_gap min). Nothing survives to the
 *              gs_command_received() call, so `reached` is 0.
 *   GUARANTEED abort_step() closes ANY abort at `now - abort_since >= 1000 us`
 *              whatever opened it -- preemption, the deadline path below, or
 *              gs_withdraw_inhibits() -- so an abort's life is capped near 1 ms
 *              even if in-tick resolution stopped happening. The bound is a cap,
 *              not an observed event. It is evaluated only when gs_tick() runs,
 *              so the real cap is 1 ms plus the wait for the next tick.
 *              (2026-11-26: no longer for a withdrawn inhibit. Spec 5.2 item 5
 *              keeps its loop open past the bound until the buffer is free;
 *              see gs_tick() step 3. 2026-12-31: the bound is
 *              GS_ABORT_BOUND_US, now 1.5 ms.)
 *
 * THE CAP DOES NOT COVER THE SKIP REGIME, and an earlier revision of this
 * comment wrongly said it did. The cap limits how OLD an abort can get. The
 * abort that matters in a skip is brand new: step 2 at :470 calls begin_abort()
 * BEFORE step 3's abort block at :478, step 3 steps it at once, and if
 * abort_step() has not seen EMPTY yet it returns false and gs_tick() returns
 * early with `aborting` and `held` still true -- so this function is entered
 * microseconds later with an abort ~0 us old, which no 1 ms cap touches.
 *
 * What excludes the NON-skip arms is the minimum command gap, not the cap: at
 * the :1234 tick an inhibit is queued only if a stale one survives, because
 * gi_on_frame() queues the new command's inhibit only after this function
 * returns. So step 2 cannot fire there, and any older abort is >= 2503 us old
 * and long gone.
 *
 * UNTESTED, therefore: `skipped` is 0 on every recorded arm, so no arm has ever
 * had an inhibit still queued when the next 0x051 was dequeued, and the skip
 * regime is where a fresh step-2 abort could appear at :1234. Whether it occurs
 * physically is unknown. If an arm ever reports a skip, build this instrument
 * again rather than reasoning about it. Post-fix this is moot for correctness --
 * the `!s->aborting` guard handles it, and
 * case_departure_during_abort_is_not_sent in the sched suite builds exactly this
 * sequence -- but the historical account needs it.
 */
void gs_abortwin_note(gs_t *s)
{
    if (!s->held || !s->aborting)
    {
        return;
    }
    s->st.abortwin_reached++;
    if (!s->hal->outstanding(s->hal->ctx))
    {
        /*
         * Pre-fix, THIS is the instant the frame was credited as sent while an
         * abort was removing it. Post-fix the guard declines and step 3 books
         * it. Either way nothing here decides anything -- this counts only.
         */
        s->st.abortwin_free++;
    }
}
#endif

gs_deadline_t gs_command_received(gs_t *s, int64_t now)
{
    /*
     * The deadline has been evaluated for this command. Set before anything else,
     * so every return path below leaves it set: a deadline that found nothing to
     * withdraw is still a deadline, and the ordering check asks whether it RAN,
     * not what it found.
     */
    s->deadline_token = true;

    /*
     * Observe a completion FIRST. A frame that finished before this dequeue is
     * on time in the only sense the device can evaluate, and checking after the
     * withdrawal decision would score it as a skip.
     *
     * `!s->aborting` IS THE SAME LOAD-BEARING GUARD AS IN gs_tick (step 1), AND
     * IT WAS MISSING HERE. The driver reports an aborted frame exactly as it
     * reports a real transmission, so "it left the controller" alone credits an
     * ABORTED frame as SENT -- and on this path that lost the frame outright:
     * booked sent, `aborted` and `requeued` never incremented, and the page never
     * on the wire. The identity still closed (queued 1 = sent 1), which is why no
     * balance check in the suite noticed a page that had vanished.
     *
     * Found 2026-10-03 by the reviewing session while tracing why a mutation of
     * this call site survived; spec 5.2 item 6 requires aborted and requeued to
     * both be counted. A departure during an abort belongs to gs_tick's step 3,
     * which is the code that knows how to book it.
     *
     * The window on the device is narrow but real: gen_inhibit.c runs
     * sched_advance() at :1234 and this function at :1257, so an abort command
     * issued in that tick and taking effect between the two status reads -- 6-21
     * us, measured in item 9's table -- arrives here with a frame held
     * mid-abort. It needs a contended bus, which is the condition the scheduler
     * exists for.
     */
#if GI_INSTRUMENT_ABORTWIN
    gs_abortwin_note(s);
#endif
    /*
     * UNLESS THE VERDICT WAITS (spec 7 trip 7, user 2026-11-23).
     *
     * `credit_hold` (gs_rx_dequeued()): this command can not be placed after
     * the completion. Either it was already waiting at the receive and the
     * completion was not yet seen (path (ii)), or it is one of the frames
     * counted when the completion was seen (path (i)). Left uncredited, the
     * inhibit is still outstanding below, the buffer reads EMPTY, and the
     * EMPTY branch books it as went-out-late.
     *
     * `verdict_left` without `credit_hold`: the completion was seen after the
     * worker removed this command, with frames waiting behind it. Those frames
     * arrived after this command, so none of them is it: on time, with frames
     * waiting. A departure first seen here is the same case, so see_departure()
     * credits it at once with its count.
     *
     * The wait ends here, whatever is found. Until 2026-11-23 a completion
     * first seen here was credited with a count read after the command had
     * been taken out of the queue, so it read 0 and the frame was booked
     * `ontime`: B4's l3s, one of three late frames counted on time.
     */
    const bool late_hold = credit_held(s) && s->credit_hold;
    const bool waited = credit_held(s) && !s->credit_hold;
    if (waited && !s->aborting)
    {
        credit_after_wait(s);
    }
    else if (s->held && !s->aborting && !late_hold && !waited
             && !s->hal->outstanding(s->hal->ctx))
    {
        see_departure(s, now, true);
    }
    end_verdict_wait(s);

    /*
     * THE DEADLINE HAS NOW PASSED, and the increment goes here rather than at
     * the top of the function for the reason gs_t.deadline_n gives: everything
     * above is about a completion that beat this dequeue, and every frame
     * queued below answers THIS command. See gs_slot_t.deadline_n.
     */
    s->deadline_n++;

    /*
     * D1, THE ONE THAT LOST A SKIP AND A TRIP. Purge every inhibit still sitting
     * in its class queue. The first version asked only about
     * `inhibit_outstanding`, which is set at HANDOVER, so an inhibit that had
     * never been handed over was invisible here: it stayed queued and went out
     * AFTER the VCM's next command, with no skip counted and no trip -- exactly
     * the scenario the skip rule was written for, inverted.
     *
     * It gets into that state three ways, all reachable: the abort loop is still
     * freeing a telemetry frame, item 4's bound was hit, or the driver refused
     * the frame and it was left queued for a retry. Found by the reviewing
     * session, 2026-09-27.
     */
    uint32_t purged = 0;
    while (s->q[GS_CLASS_INHIBIT].n > 0)
    {
        q_pop(&s->q[GS_CLASS_INHIBIT]);
        s->st.cls[GS_CLASS_INHIBIT].withdrawn++;
        note_skip(s, now, false);       /* never handed over, never on the wire */
        purged++;
    }
    s->st.skip_window = skips_in_window(s, now);

    /*
     * `held_booked`: the held inhibit was already given up at an earlier
     * deadline, and the item 4 loop is still removing it (spec 5.2 item 5,
     * 2026-11-26: past the bound it stays in the loop until the buffer is
     * free). It is one skip, booked then; booking it again here would count
     * one frame twice in `skipped` and in trip 7's window, and break
     * withdrawn + dropped == skipped + standdown (item 6). A stand-down has
     * already cleared `inhibit_outstanding`.
     */
    if (!s->inhibit_outstanding || s->held_booked)
    {
        return (purged > 0) ? GS_DEADLINE_SKIPPED : GS_DEADLINE_OK;
    }

    /*
     * Still outstanding at the deadline. The frame is withdrawn either way; what
     * differs is what we can honestly say happened to it.
     */
    const gs_buf_t b = s->hal->buf_state(s->hal->ctx);
    gs_deadline_t verdict;

    /*
     * EVERY PATH HERE IS A SKIP, and note_skip() is called on all of them so trip
     * 7's window sees them. The three differ only in what can honestly be said
     * about where the frame went.
     *
     * Spec trip 7, amended 2026-09-27: a frame that went out late, or may have, is
     * a skip and not an immediate trip. The inverter has already acted on the
     * VCM's command carrying that counter and ignores ours, so the effect is one
     * real command acted on -- the same as a skip -- and the 3-in-1 s window is
     * the safety net if the transmitter is persistently late.
     */
    if (b == GS_BUF_TRANSMITTING)
    {
        /*
         * It may reach the wire late, and the device cannot tell that from the
         * abort succeeding: both end as TX_SUCCESS with msgs_to_tx 0.
         */
        s->st.late_on_wire++;
        verdict = GS_DEADLINE_MAYBE_LATE;
    }
    else if (b == GS_BUF_EMPTY)
    {
        /*
         * THE BUFFER IS EMPTY AND THE FRAME IS STILL OUTSTANDING, so it LEFT the
         * buffer -- and the only two ways out are the wire and an abort, which we
         * had not issued. It went out, late. Scored as a clean skip until
         * 2026-09-27, which said it never reached the wire when the evidence says
         * the opposite.
         *
         * Since 2026-11-23 this is also where a HELD credit lands: a departure
         * that can not be placed before this command (gs_t.credit_hold).
         */
        s->st.late_on_wire++;
        verdict = GS_DEADLINE_MAYBE_LATE;
    }
    else
    {
        /* AWAITING: the loop will remove it, and it never reaches the wire. */
        verdict = GS_DEADLINE_SKIPPED;
    }
    note_skip(s, now, verdict == GS_DEADLINE_MAYBE_LATE);
    s->held_booked = true;      /* a later stand-down must not book it again */
    s->st.skip_window = skips_in_window(s, now);

    /* Withdraw it. The loop runs on subsequent ticks; the frame is never
     * requeued, because a skipped frame is never sent (item 5). */
    if (!s->aborting)
    {
        begin_abort(s, now);
    }
    return verdict;
}

void gs_rx_dequeued(gs_t *s, bool vcm_cmd, uint32_t waiting_before)
{
    /* Only a held frame of the timed class is at stake; see gi_sched.h. */
    if (!s->held || s->held_class != s->timed_class || s->aborting)
    {
        return;
    }
    if (s->verdict_left > 0)
    {
        if (vcm_cmd)
        {
            /* The VCM's next 0x051 is one of the counted frames: late. */
            s->verdict_left = 0;
            s->credit_hold = true;
            return;
        }
        s->verdict_left--;
        if (s->verdict_left == 0)
        {
            credit_after_wait(s);
        }
        return;
    }
    if (vcm_cmd && waiting_before > 0 && s->held_deadline_n == s->deadline_n)
    {
        /* Path (ii): the command was waiting, the completion is not yet seen. */
        s->credit_hold = true;
    }
}

bool gs_verdict_pending(const gs_t *s)
{
    return credit_held(s) && s->verdict_left > 0;
}

bool gs_timed_in_flight(const gs_t *s)
{
    return s->held && s->held_class == s->timed_class && !s->aborting
        && s->held_deadline_n == s->deadline_n && !credit_held(s);
}

bool gs_answer_waits(const gs_t *s)
{
    return s->q[GS_CLASS_INHIBIT].n > 0
        && !(s->held && s->held_class == GS_CLASS_INHIBIT && s->aborting
             && s->abort_past_bound);
}

bool gs_inhibit_outstanding(const gs_t *s)
{
    return s->inhibit_outstanding;
}

bool gs_skip_trip(const gs_t *s)
{
    /*
     * A GENUINE SLIDING WINDOW: the newest GS_SKIP_TRIP_N skips must span less
     * than a second. The fixed-window version missed three skips inside 0.15 s
     * that straddled its reset.
     *
     * Read from the ring rather than from `skip_window`, so the trip does not
     * depend on gs_tick() having run since the last skip.
     */
    if (s->skip_ts_n < GS_SKIP_TRIP_N)
    {
        return false;
    }
    int64_t newest = s->skip_ts[0];
    for (uint8_t i = 1; i < s->skip_ts_n; i++)
    {
        if (s->skip_ts[i] > newest) { newest = s->skip_ts[i]; }
    }
    /* The GS_SKIP_TRIP_N newest: count how many fall inside the window ending
     * at the newest skip. */
    uint32_t k = 0;
    for (uint8_t i = 0; i < s->skip_ts_n; i++)
    {
        if (newest - s->skip_ts[i] < GS_SKIP_WINDOW_US) { k++; }
    }
    return k >= GS_SKIP_TRIP_N;
}

const gs_stats_t *gs_stats(const gs_t *s)
{
    return &s->st;
}

/* --------------------------------------------------------------- the JSON -- */

static int clamp(int n, int buflen)
{
    if (n < 0)      { return 0; }
    if (n > buflen) { return buflen; }
    return n;
}

int gs_json(const gs_t *s, char *buf, int buflen)
{
    static const char *NAMES[GS_CLASS_N] = { "inhibit", "probe", "telemetry" };
    int n = 0;

    n = clamp(n + snprintf(buf + n, buflen - n,
        "\"sched\":{\"skipped\":%lu,\"skip_window\":%lu,"
        "\"skipped_withdrawn\":%lu,\"skipped_late\":%lu,"
        /*
         * Beside the skips because the inhibit-class identity pairs them:
         * withdrawn + dropped == skipped + standdown (spec 5.2 item 6). Status
         * page only (spec 11); the CAN diag page carries the skip counts alone.
         */
        "\"standdown\":%lu,"
        "\"aborts\":%lu,\"abort_cmds\":%lu,\"abort_bound_hit\":%lu,"
        "\"abort_max_us\":%lu,"
        "\"ontime\":%lu,\"ontime_unverified\":%lu,"
        "\"unverified_max_backlog\":%lu,"
        "\"tx_failed\":%lu,\"tx_refused\":%lu,\"late_on_wire\":%lu,"
        "\"ambiguous_departures\":%lu,\"order_violations\":%lu,"
        "\"cls\":{",
        (unsigned long)s->st.skipped, (unsigned long)s->st.skip_window,
        (unsigned long)s->st.skipped_withdrawn,
        (unsigned long)s->st.skipped_late,
        (unsigned long)s->st.standdown,
        (unsigned long)s->st.aborts, (unsigned long)s->st.abort_cmds,
        (unsigned long)s->st.abort_bound_hit,
        (unsigned long)s->st.abort_max_us,
        (unsigned long)s->st.ontime, (unsigned long)s->st.ontime_unverified,
        (unsigned long)s->st.unverified_max_backlog,
        (unsigned long)s->st.tx_failed, (unsigned long)s->st.tx_refused,
        (unsigned long)s->st.late_on_wire,
        (unsigned long)s->st.ambiguous_departures,
        (unsigned long)s->st.order_violations), buflen);

    for (int c = 0; c < GS_CLASS_N; c++)
    {
        n = clamp(n + snprintf(buf + n, buflen - n,
            "%s\"%s\":{\"queued\":%lu,\"sent\":%lu,\"aborted\":%lu,"
            "\"handed\":%lu,\"requeued\":%lu,\"dropped\":%lu,"
            "\"refused\":%lu,"
            "\"max_queue_us\":%lu,\"max_hold_us\":%lu,\"depth\":%u,"
            /*
             * SPEC 5.2 ITEM 6's TWO NEW TERMS (2026-09-29), status page only --
             * section 11 keeps them off the diag CAN page, which is why they are
             * here in gs_json() and not in the core's build_diag().
             *
             * `held` IS PER CLASS, so the balance closes inside one object:
             *   queued + carried_in == sent + dropped + withdrawn + depth + held
             * At most one class can read 1, because the controller holds at most
             * one frame -- and which class that is is the "with its class" half
             * of the spec's wording.
             */
            "\"carried_in\":%lu,\"withdrawn\":%lu,\"held\":%u}",
            (c == 0) ? "" : ",", NAMES[c],
            (unsigned long)s->st.cls[c].queued,
            (unsigned long)s->st.cls[c].sent,
            (unsigned long)s->st.cls[c].aborted,
            (unsigned long)s->st.cls[c].handed,
            (unsigned long)s->st.cls[c].requeued,
            (unsigned long)s->st.cls[c].dropped,
            (unsigned long)s->st.cls[c].refused,
            (unsigned long)s->st.cls[c].max_queue_us,
            (unsigned long)s->st.cls[c].max_hold_us,
            (unsigned)s->q[c].n,
            (unsigned long)s->st.cls[c].carried_in,
            (unsigned long)s->st.cls[c].withdrawn,
            (unsigned)((s->held && s->held_class == (gs_class_t)c) ? 1 : 0)),
            buflen);
    }

    /*
     * `}` closes `cls`; `}` closes `sched`. The measurement object, when it
     * exists at all, goes BETWEEN them -- a sibling of `cls`, never a member of
     * it. An earlier revision of this instrument appended it straight after
     * `"cls":{` was opened, which is valid JSON and therefore silent: it put a
     * counter inside the map of transmit classes, where anything iterating the
     * classes meets a record that is not one. (`case3_run_compare.py` iterates
     * the three class names explicitly, so it would not have caught it either.)
     *
     * Done here rather than before `"cls":{` so that the instrument-off build's
     * format literal stays the `"}}"` it always was, and gs_json() gains no call
     * on the shipping path. The whole instrument is then additive inside #if.
     */
#if GI_INSTRUMENT_ABORTWIN
    n = clamp(n + snprintf(buf + n, buflen - n,
        "},\"abortwin\":{\"reached\":%lu,\"free\":%lu}}",
        (unsigned long)s->st.abortwin_reached,
        (unsigned long)s->st.abortwin_free), buflen);
#else
    n = clamp(n + snprintf(buf + n, buflen - n, "}}"), buflen);
#endif
    return (buflen > 0 && n >= buflen) ? buflen - 1 : n;
}
