/*
 * twai_fake -- see twai_fake.h for what this models and why, and README.md
 * for what each behaviour rests on.
 *
 * Every driver entry point below follows ESP-IDF v5.4.1's
 * components/driver/twai/twai.c (cited as "twai.c" with its line numbers),
 * re-read against v5.4.2's: the same but for the TX buffer handler, which
 * loads no next frame while bus-off (v5.4.2 twai.c:194-197; from v5.4.1's
 * line 196 on, v5.4.2's line numbers are 2 more), and bus recovery clearing
 * the TX-buffer-occupied flag (hal/twai_hal.h), which the fake has no
 * state for. The fake follows v5.4.2 (README.md, "ESP-IDF v5.4.2").
 * Where gen-inhibit's fake_twai.c and the interposer's twai_fake.cpp did
 * something different, the source decides, and README.md lists the change.
 */
#include "twai_fake.h"
#include "hal/twai_ll.h"
#include "soc/soc.h"
#include "soc/system_reg.h"
#include "soc/rtc_cntl_reg.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "esp_cpu.h"

#include <stdlib.h>
#include <string.h>

/* ------------------------------------------------------------- frames -- */

typedef struct {
    twai_fake_frame_t f;
    int  sent_idx;          /* its entry in the sent log, or -1 */
    bool stalled;           /* never wins arbitration */
    bool fail;              /* completes failed (fail rule) */
} qframe_t;

typedef struct {
    twai_fake_frame_t *v;
    int n, cap;
} flog_t;

static void flog_push(flog_t *l, const twai_fake_frame_t *f)
{
    if (l->n == l->cap)
    {
        int cap = l->cap ? l->cap * 2 : 256;
        twai_fake_frame_t *v = (twai_fake_frame_t *)realloc(l->v, (size_t)cap * sizeof(*v));
        if (v == NULL) { abort(); }
        l->v = v;
        l->cap = cap;
    }
    l->v[l->n++] = *f;
}

/* A FIFO of frames, sized at install as the driver's queues are. */
typedef struct {
    qframe_t *v;
    int n, cap;
} fifo_t;

static void fifo_size(fifo_t *q, int cap)
{
    int alloc = cap > 0 ? cap : 1;
    qframe_t *v = (qframe_t *)realloc(q->v, (size_t)alloc * sizeof(*v));
    if (v == NULL) { abort(); }
    q->v = v;
    q->cap = cap;
    q->n = 0;
}

static void fifo_push(fifo_t *q, const qframe_t *f) { q->v[q->n++] = *f; }

static qframe_t fifo_pop(fifo_t *q)
{
    qframe_t f = q->v[0];
    memmove(&q->v[0], &q->v[1], (size_t)(q->n - 1) * sizeof(q->v[0]));
    q->n--;
    return f;
}

/* Test knobs that pick frames: by ID or any, for n frames or for ever. */
#define RULEMAX 16
typedef struct { uint32_t id; int n; esp_err_t rc; } rule_t;
typedef struct { rule_t r[RULEMAX]; int n; } rules_t;

static void rule_add(rules_t *rs, uint32_t id, int n, esp_err_t rc)
{
    if (n == 0 || rs->n >= RULEMAX) { return; }
    rs->r[rs->n].id = id;
    rs->r[rs->n].n = n;
    rs->r[rs->n].rc = rc;
    rs->n++;
}

/* The first live rule matching `id`, consumed; NULL if none. */
static const rule_t *rule_take(rules_t *rs, uint32_t id)
{
    for (int i = 0; i < rs->n; i++)
    {
        rule_t *r = &rs->r[i];
        if (r->n == 0) { continue; }
        if (r->id != TWAI_FAKE_ANY_ID && r->id != id) { continue; }
        if (r->n > 0) { r->n--; }
        return r;
    }
    return NULL;
}

/* -------------------------------------------------------------- state -- */

/* The wiring, kept across twai_fake_reset(). */
static twai_fake_clock_fn g_clock;
static void              *g_clock_ctx;
static int64_t            g_own_now;
static int64_t            g_tick_us = 1000;
static twai_fake_wait_fn  g_wait;
static void              *g_wait_ctx;
static twai_fake_tx_fn    g_tx_hook, g_tx_acc_hook;
static void              *g_tx_hook_ctx, *g_tx_acc_hook_ctx;
static twai_fake_chip_t   g_chip = TWAI_FAKE_CHIP_C3;
static bool               g_yield_first;

/* The driver object: what twai_driver_install() allocates, zeroed. */
static bool         g_installed;
static twai_state_t g_state;
static twai_mode_t  g_mode;
static twai_general_config_t g_gcfg;
static twai_timing_config_t  g_tcfg;
static twai_filter_config_t  g_fcfg;
static uint32_t     g_brp;
static uint32_t     g_alerts_enabled, g_alerts_triggered;
static bool         g_alert_sem;            /* the driver's binary semaphore */
static uint32_t     g_rx_missed, g_rx_overrun, g_tx_failed, g_bus_errors;
static uint32_t     g_tec, g_rec;

/* The controller: one transmit buffer, the TX queue behind it, the RX queue. */
static bool     g_buf_full;
static qframe_t g_buf;
static int64_t  g_buf_start;    /* when the frame in the buffer started */
static fifo_t   g_txq, g_rxq;

/* The peripheral: its clock and reset bits, the one reset-mode entry the
 * driver does not know about (twai_ll_enter_reset_mode from outside it),
 * and a frame being received (RS). */
static bool     g_clk_on, g_rst_held;
static bool     g_rm_ll;
static int64_t  g_rx_busy_until;

/* The register-level switch (twai_port T14-T18): the mode register, which
 * the driver writes at install, start, stop and bus-off and code outside it
 * may write in reset mode; the transmit request of the frame in the buffer;
 * the driver's TX-buffer-occupied flag left set over a buffer the hardware
 * freed (TWAI_FAKE_RESET_TX_RELEASE); an abort pending on a frame being
 * retransmitted; and the attempts of that frame so far. */
static twai_mode_t g_hw_mode;
static bool     g_buf_tr;
static bool     g_phantom;
static bool     g_abort_pend;
static int64_t  g_attempts;
static uint32_t g_buf_loads;    /* frames put in the buffer, ever */
static bool     g_buf_arb_done; /* the frame in the buffer lost arbitration once (twai_fake_set_arb_loss) */

/* Knobs. */
static twai_fake_tx_timing_t g_timing;
static int64_t  g_air_us;
#define AIRMAX 16
static struct { uint32_t id; int64_t us; } g_air_id[AIRMAX];
static int      g_n_air_id;
static bool     g_acked;
static rules_t  g_stall, g_fail, g_refuse;
static bool     g_inflight_fails;
static int      g_busoff_after, g_busoff_count;
static bool     g_auto_recovery;
static int64_t  g_recovery_done;
static int      g_fail_install;            /* installs left to fail; < 0 all */
static bool     g_fail_start, g_fail_reconf;
static esp_err_t g_fail_install_rc, g_fail_start_rc;
static int      g_rx_err_n;
static bool     g_misreport;
static twai_fake_reset_tx_t      g_reset_tx;
static twai_fake_abort_report_t  g_abort_report;
static bool     g_ack_errors;
static bool     g_tec_model, g_abort_hides_bus_error;
static twai_fake_arb_loss_t      g_arb_loss;
static bool     g_race;         /* the next abort lands in the arbitration field (twai_fake_race_next_abort) */
static int64_t  g_race_lose, g_buf_lose;   /* and the frame loses this long after it; 0 = one air time */
static bool     g_enter;        /* the awaiting frame enters arbitration at g_enter_at (twai_fake_enter_arbitration) */
static int64_t  g_enter_at, g_enter_lose;
static int64_t  g_early = -1;   /* an abort this soon after the frame's start frees the buffer early; < 0 never */
static bool     g_tail_on;      /* a frame on the wire that the buffer no longer holds (twai_fake_set_early_free) */
static qframe_t g_tail;
static int64_t  g_tail_end;
static bool     g_tail_loses;
static bool     g_buf_entry;    /* this attempt began so and loses g_buf_lose after its start, abort or not */
static int64_t  g_start_wait;   /* the controller waits this long for an idle bus (twai_fake_set_start_wait) */
static int64_t  g_idle_at;      /* and until then reads TS 1 with RS 1 */

/* Logs and counts. */
static flog_t   g_sent, g_wire;
static int      g_max_inflight;
static uint32_t g_transmit_calls, g_lo_attempts, g_refused_rule, g_failed_rule;
static uint32_t g_wrong_state;
static uint32_t g_disc_stop, g_cut_stop, g_disc_uninstall, g_disc_recovery;
static uint32_t g_disc_start, g_disc_clear, g_failed_busoff;
static uint32_t *g_drop_ids;
static int      g_n_drop, g_cap_drop;
static uint32_t g_rx_not_rx, g_rx_filtered, g_rx_disc, g_rx_handed, g_self_rx;
static int64_t  g_last_rx = -1;
static uint32_t g_tot_missed, g_tot_overrun, g_tot_failed;
static bool     g_in_receive;
static int      g_unsafe;
static int      g_install_n;
#define INSTLOGMAX 256
static twai_mode_t g_inst_mode[INSTLOGMAX];
static int64_t  g_inst_time[INSTLOGMAX];
static int      g_n_inst;
static int      g_ll_aborts, g_ll_aborts_tx, g_ll_removed, g_ll_unmeasured;
static int      g_ll_rm_entries, g_ll_unclocked;
static uint32_t g_cut_reset, g_reg_reads, g_reg_unknown;
static int      g_ll_outside_reset, g_ll_exit_misused, g_ll_rec_reads;
static uint32_t g_active_flags, g_reset_kept, g_reset_released, g_aborted_attempts;
static uint32_t g_arb_lost, g_arb_lost_aborted, g_arb_lost_resent, g_arb_lost_kept;
static uint32_t g_entries_lost;
static uint32_t g_early_frees, g_tx_spoilt;
#define RECLOGMAX 64
static uint32_t g_rec_log[RECLOGMAX];
static int      g_n_rec_log;
static uint32_t g_delay_calls;
static int64_t  g_delay_total;
/* the microseconds of busy waits the clock did not see: with a clock
 * adapter and no wait hook, or a hook that gave up short of the deadline
 * (esp_timer_get_time) */
static int64_t  g_timer_unseen;

/* Two cores: the one the code under test runs on (wiring), which are
 * stalled, and the sender on the other one. */
static int      g_core;
static bool     g_stalled[2];
static int      g_stall_calls, g_unstall_calls, g_stall_misused, g_restalls;
static int      g_stall_reg_reads;
/* esp_rom_software_reset_cpu(): calls, and misuses (the C3, the own core) */
static int      g_cpu_resets, g_cpu_reset_misused;
static int      g_ll_calls, g_ll_at_stall = -1;
static bool     g_unpinned;     /* the calling task has no affinity (wiring) */
static int      g_unpinned_installs;
static int      g_isr_core;     /* the core the driver's interrupt runs on */
static bool     g_irq_off;      /* interrupts off on the calling core */
static uint32_t g_isr_held;
static bool     g_oc_on, g_oc_busy;
static twai_message_t g_oc_msg;
static int64_t  g_oc_every, g_oc_next;
static uint32_t g_oc_sent;

/* ---------------------------------------------------------------- time -- */

int64_t twai_fake_now(void)
{
    return g_clock ? g_clock(g_clock_ctx) : g_own_now;
}

/*
 * esp_timer_get_time() (host/esp_timer.h): the fake's clock plus every busy
 * wait the clock did not see, so it moves by each esp_rom_delay_us() in every
 * mode and never goes back within one; with the fake's own clock, or a wait
 * hook that reaches each deadline, it is twai_fake_now(). Weak, so a build
 * that defines its own keeps it (gen-inhibit's gen_inhibit_shim does). For
 * twai_port's switch, whose abort wait is timed on it (T17; the implementor
 * and the charge-interposer tester, 2026-11-27).
 */
__attribute__((weak)) int64_t esp_timer_get_time(void)
{
    return twai_fake_now() + g_timer_unseen;
}

static void catch_up(void);

static void other_core_run(void);

void twai_fake_advance(int64_t us)
{
    if (g_clock == NULL && us > 0) { g_own_now += us; }
    catch_up();
    other_core_run();
}

void twai_fake_poll(void) { catch_up(); }

void twai_fake_set_clock(twai_fake_clock_fn fn, void *ctx)
{
    g_clock = fn;
    g_clock_ctx = ctx;
}

void twai_fake_set_tick_us(int64_t us) { g_tick_us = us > 0 ? us : 1000; }

static int64_t deadline_for(TickType_t ticks)
{
    if (ticks == portMAX_DELAY) { return INT64_MAX; }
    return twai_fake_now() + (int64_t)ticks * g_tick_us;
}

/* -------------------------------------------------------------- alerts -- */

/*
 * twai.c:111, twai_alert_handler(): an alert is latched only if it is
 * enabled WHEN IT OCCURS, and then gives the semaphore twai_read_alerts()
 * waits on. One enabled later never shows an event from before.
 */
static void raise_alert(uint32_t a)
{
    if (g_alerts_enabled & a)
    {
        g_alerts_triggered |= a;
        g_alert_sem = true;
    }
}

/* ----------------------------------------------------------- air time -- */

int64_t twai_fake_frame_us(uint32_t dlc, bool extd, bool rtr, int64_t bit_ns)
{
    const int64_t bits = (extd ? 67 : 47) + (rtr ? 0 : 8 * (int64_t)(dlc > 8 ? 8 : dlc));
    return (bits * bit_ns + 999) / 1000;
}

int64_t twai_fake_bit_ns(void)
{
    if (!g_installed) { return 0; }
    /* 80 MHz APB: one quantum is brp x 12.5 ns, a bit 1 + tseg_1 + tseg_2. */
    return (int64_t)g_brp * (1 + g_tcfg.tseg_1 + g_tcfg.tseg_2) * 25 / 2;
}

static int64_t air_for(const twai_fake_frame_t *f)
{
    for (int i = 0; i < g_n_air_id; i++)
    {
        if (g_air_id[i].id == f->id) { return g_air_id[i].us; }
    }
    if (g_air_us > 0) { return g_air_us; }
    return twai_fake_frame_us(f->dlc, f->extd, f->rtr, twai_fake_bit_ns());
}

/* ---------------------------------------------------------- receiving -- */

/*
 * The acceptance filter in single-filter mode (ESP32-C3 TRM, TWAI chapter,
 * "Acceptance filter"; the S3's is the same): a standard frame's ID in bits
 * 31-21, RTR in bit 20 and data bytes 0 and 1 in bits 15-0; an extended
 * frame's ID in bits 31-3 and RTR in bit 2. A mask bit of 1 is don't-care.
 * Dual-filter mode is not modelled: every frame passes.
 */
static bool filter_passes(const twai_fake_frame_t *f)
{
    uint32_t v, care;
    if (!g_fcfg.single_filter) { return true; }
    if (f->extd)
    {
        v = ((f->id & TWAI_EXTD_ID_MASK) << 3) | (f->rtr ? 0x4u : 0u);
        care = 0xFFFFFFFCu;
    }
    else
    {
        v = ((f->id & TWAI_STD_ID_MASK) << 21) | (f->rtr ? 0x100000u : 0u);
        care = 0xFFF00000u;
        if (!f->rtr && f->dlc >= 1) { v |= (uint32_t)f->data[0] << 8; care |= 0xFF00u; }
        if (!f->rtr && f->dlc >= 2) { v |= f->data[1]; care |= 0xFFu; }
    }
    return ((v ^ g_fcfg.acceptance_code) & ~g_fcfg.acceptance_mask & care) == 0;
}

/* twai.c:131: a frame the controller received goes to the RX queue, or is
 * lost to a full one. Nothing is received unless running, nor in a reset
 * mode entered from outside the driver. */
static void rx_receive(const twai_fake_frame_t *f)
{
    qframe_t q;
    if (!g_installed || g_state != TWAI_STATE_RUNNING || g_rm_ll)
    {
        g_rx_not_rx++;
        return;
    }
    if (!filter_passes(f))
    {
        g_rx_filtered++;
        return;
    }
    if (g_rxq.n >= g_rxq.cap)
    {
        g_rx_missed++;
        g_tot_missed++;
        raise_alert(TWAI_ALERT_RX_QUEUE_FULL);
        return;
    }
    memset(&q, 0, sizeof(q));
    q.f = *f;
    q.sent_idx = -1;
    fifo_push(&g_rxq, &q);
    raise_alert(TWAI_ALERT_RX_DATA);
}

/* --------------------------------------------------------- transmitting -- */

static void drop_id(uint32_t id)
{
    if (g_n_drop == g_cap_drop)
    {
        int cap = g_cap_drop ? g_cap_drop * 2 : 64;
        uint32_t *v = (uint32_t *)realloc(g_drop_ids, (size_t)cap * sizeof(*v));
        if (v == NULL) { abort(); }
        g_drop_ids = v;
        g_cap_drop = cap;
    }
    g_drop_ids[g_n_drop++] = id;
}

/* Can the driver's interrupt run? It runs on the core that installed the
 * driver (esp_intr_alloc there), so not while that core has interrupts off
 * (the restart path) or is stalled. Then the controller still finishes or
 * drops the frame in its buffer, but no handler books it or loads the next. */
static bool isr_blocked(void)
{
    return (g_isr_core == g_core && g_irq_off) || g_stalled[g_isr_core];
}

static void bus_errors(uint32_t n);

/* A frame into the transmit buffer, with its transmit request set
 * (twai_hal_set_tx_buffer_and_transmit). */
static void put_in_buf(const qframe_t *q, int64_t start)
{
    if (g_tail_on)
    {
        /* A load under a frame still on the wire spoils that frame: an error
         * frame, never sent, and nothing sends it again. */
        g_tail_on = false;
        g_tx_spoilt++;
        bus_errors(1);
    }
    g_buf = *q;
    g_buf_full = true;
    g_buf_start = start;
    g_buf_tr = true;
    g_abort_pend = false;
    g_attempts = 0;
    g_buf_loads++;
    g_buf_arb_done = false;
    g_buf_lose = 0;
    g_buf_entry = false;
}

static void load_next(int64_t start)
{
    if (g_txq.n > 0)
    {
        const qframe_t q = fifo_pop(&g_txq);
        put_in_buf(&q, start);
    }
    else
    {
        g_buf_full = false;
        raise_alert(TWAI_ALERT_TX_IDLE);
    }
}

static void enter_bus_off(void);

/* A frame sent lowers TEC by 1 (ISO 11898-1), with the TEC model. */
static void tec_frame_sent(void)
{
    if (g_tec_model && g_tec > 0) { g_tec--; }
}

/* twai.c:180, twai_handle_tx_buffer_frame(): the frame in the buffer is
 * done, successfully or not; the next one is loaded, or TX_IDLE raised.
 * While bus-off (branch a's halted frame) none is loaded: TX_IDLE, and the
 * queue stays as it is, counted, until recovery or uninstall (v5.4.2
 * twai.c:194-197; v5.4.1 loaded it). */
static void complete_buf(int64_t done, bool failed)
{
    qframe_t q = g_buf;
    q.f.t_done = done;
    q.f.failed = failed;
    if (q.sent_idx >= 0)
    {
        g_sent.v[q.sent_idx].t_done = done;
        g_sent.v[q.sent_idx].failed = failed;
    }
    g_buf_full = false;
    if (!failed)
    {
        flog_push(&g_wire, &q.f);
        tec_frame_sent();
    }
    if (isr_blocked())
    {
        /* The buffer is free, but the interrupt that books it waits: the
         * driver's flag stays set and nothing more is loaded. */
        g_phantom = true;
        g_isr_held++;
        return;
    }
    if (failed)
    {
        g_tx_failed++;
        g_tot_failed++;
        raise_alert(TWAI_ALERT_TX_FAILED);
    }
    else
    {
        raise_alert(TWAI_ALERT_TX_SUCCESS);
        /* Self-reception: the controller receives its own frame. */
        if (q.f.self)
        {
            g_self_rx++;
            rx_receive(&q.f);
        }
    }
    if (g_state == TWAI_STATE_BUS_OFF)
    {
        raise_alert(TWAI_ALERT_TX_IDLE);
    }
    else
    {
        load_next(done);
    }
    if (!failed && g_busoff_after > 0 && ++g_busoff_count >= g_busoff_after)
    {
        g_busoff_after = 0;
        enter_bus_off();
    }
}

/* Is the frame in the buffer on its way to the wire? Not without its
 * transmit request (cancelled by reset mode, TWAI_FAKE_RESET_TX_KEEP), not
 * stalled, and not while the mode register says listen-only, where the
 * controller sends nothing (twai_ll.h, twai_ll_set_mode). */
static bool buf_may_send(void)
{
    return g_buf_tr && !g_buf.stalled && g_hw_mode != TWAI_MODE_LISTEN_ONLY;
}

/* Can the frame in the buffer finish? A stalled frame never starts; in
 * normal mode with nobody ACKing, a frame is retransmitted for ever unless
 * single-shot, when its one attempt fails. The mode is the mode register's:
 * no-ACK self-test needs no ACK. */
static bool buf_can_finish(bool *failed)
{
    *failed = g_buf.fail;
    if (!buf_may_send()) { return false; }
    if (g_hw_mode == TWAI_MODE_NORMAL && !g_acked)
    {
        if (!g_buf.f.ss) { return false; }
        *failed = true;
    }
    return true;
}

static void abort_remove(int64_t t);

/* An unacknowledged attempt ends (an ACK error). With ACK errors on, it
 * raises a bus error, except where an abort is pending and
 * twai_fake_set_abort_hides_bus_error() is on. With the TEC model on, TEC
 * rises by 8 while error-active (below 128) and is unchanged while
 * error-passive (ISO 11898-1: an error-passive transmitter's ACK error with
 * no dominant bit in its passive error flag does not raise TEC). T19 run
 * bench_t19_f5e2b589 on the S3, switchloop-noack: TEC rose 8 at each switch
 * (ES from the 11th, error-passive from the 15th), and one bus error was
 * counted over 20 switches whose head attempt ended with the abort pending. */
static void unacked_attempt_end(bool abort_pending)
{
    if (g_ack_errors && !(abort_pending && g_abort_hides_bus_error)) { bus_errors(1); }
    if (g_tec_model && g_tec < 128) { g_tec += 8; }
}

/* A frame retransmitted for want of an ACK, each attempt one air time,
 * back to back from g_buf_start. With ACK errors on, every attempt that
 * ends raises a bus error. An abort issued during an attempt stops the
 * retransmission: the frame ends with that attempt, never on the wire, and
 * the driver reports it as the knob says (TWAI_FAKE_ABORT_*). */
static bool unacked_retrying(void)
{
    return g_buf_full && buf_may_send() && g_hw_mode == TWAI_MODE_NORMAL && !g_acked && !g_buf.f.ss;
}

static void end_aborted_attempt(int64_t done)
{
    g_aborted_attempts++;
    if (g_abort_report == TWAI_FAKE_ABORT_REPORTS_FAILED) { complete_buf(done, true); }
    else { abort_remove(done); }
}

static void retry_attempts(int64_t t, bool ignore_air)
{
    int64_t air = air_for(&g_buf.f);
    if (air <= 0) { air = 1; }
    if (ignore_air)
    {
        if (!g_abort_pend) { return; }
        unacked_attempt_end(true);
        end_aborted_attempt(t);
        return;
    }
    while (unacked_retrying() && g_buf_start + (g_attempts + 1) * air <= t)
    {
        const int64_t end = g_buf_start + (g_attempts + 1) * air;
        g_attempts++;
        unacked_attempt_end(g_abort_pend);
        if (g_abort_pend)
        {
            end_aborted_attempt(end);
            return;
        }
    }
}

/* An abort issued on an acknowledged frame on the wire, with the knob set
 * (twai_fake_set_arb_loss): at the end of its attempt it has lost
 * arbitration, once per frame. The driver counts it (arb_lost_count) and
 * raises ARB_LOST, unless its interrupt is held. Then:
 *   ABORTED  the pending abort takes the frame out of the buffer, never on
 *            the wire, reported TX_SUCCESS (abort_remove: TCS set);
 *   RESENT   the abort has no effect: the frame is resent from then, as one
 *            nobody aborted, and is sent one air time later;
 *   KEPT     the abort has no effect: the frame stays in the buffer awaiting
 *            arbitration, never winning it again (stalled), until an abort
 *            removes it or the driver discards it.
 * T19 run bench_probe_35b59913 on the S3 (phase contend, the PCAN's flood):
 * of 9 aborts issued with TS set on a frame that lost arbitration, 3 were
 * aborted out and reported TX_SUCCESS, 6 stayed in the buffer with no
 * completion. */
static void arb_lost_at(int64_t t)
{
    g_buf_arb_done = true;
    if (!isr_blocked())
    {
        g_arb_lost++;
        raise_alert(TWAI_ALERT_ARB_LOST);
    }
    if (g_arb_loss == TWAI_FAKE_ARB_LOSS_ABORTED)
    {
        g_arb_lost_aborted++;
        abort_remove(t);
        return;
    }
    if (g_arb_loss == TWAI_FAKE_ARB_LOSS_KEPT)
    {
        g_arb_lost_kept++;
        g_abort_pend = false;
        g_buf.stalled = true;
        return;
    }
    g_arb_lost_resent++;
    g_abort_pend = false;
    g_buf_start = t;
    g_attempts = 0;
}

/* The entry that twai_fake_enter_arbitration() armed, if it is due by `t`: the
 * frame that awaits in the buffer enters arbitration at the entry's time. A
 * frame that came to the buffer, or left reset mode, after that time does not:
 * the entry found nothing and is spent. */
static void enter_due(int64_t t)
{
    if (!g_enter || t < g_enter_at) { return; }
    if (!g_buf.stalled || !g_buf_tr || g_hw_mode == TWAI_MODE_LISTEN_ONLY || g_enter_at < g_buf_start) { return; }
    g_enter = g_buf.stalled = g_buf_arb_done = false;
    g_buf_start = g_enter_at;
    g_attempts = 0;
    g_buf_lose = g_enter_lose;
    g_buf_entry = g_enter_lose > 0;
}

/* The frame that entered loses, and no abort is pending that arb_lost_at()
 * would act on: it awaits again. */
static void entry_lost_at(int64_t t)
{
    if (!isr_blocked())
    {
        g_arb_lost++;
        raise_alert(TWAI_ALERT_ARB_LOST);
    }
    g_entries_lost++;
    g_abort_pend = false;
    g_buf.stalled = true;
    g_buf_start = t;
}

/* The frame that an abort left on the wire with the buffer free comes to its
 * end. The driver has booked it already, so only the wire and the controller's
 * own counts change. It lost arbitration, or nobody acknowledged it (the abort
 * stops the retransmission), or it is sent. */
static void tail_run(int64_t t, bool ignore_air)
{
    if (!g_tail_on || (!ignore_air && t < g_tail_end)) { return; }
    g_tail_on = false;
    if (g_tail_loses)
    {
        if (!isr_blocked())
        {
            g_arb_lost++;
            raise_alert(TWAI_ALERT_ARB_LOST);
        }
        return;
    }
    if (g_hw_mode == TWAI_MODE_NORMAL && !g_acked)
    {
        g_aborted_attempts++;
        unacked_attempt_end(true);
        return;
    }
    g_tail.f.t_done = ignore_air ? t : g_tail_end;
    if (g_tail.sent_idx >= 0) { g_sent.v[g_tail.sent_idx].t_done = g_tail.f.t_done; }
    flog_push(&g_wire, &g_tail.f);
    tec_frame_sent();
    if (g_tail.f.self && !isr_blocked())
    {
        g_self_rx++;
        rx_receive(&g_tail.f);
    }
    if (g_busoff_after > 0 && ++g_busoff_count >= g_busoff_after)
    {
        g_busoff_after = 0;
        enter_bus_off();
    }
}

/* Run the transmit side up to `t` (TIMED), or as far as it can go now
 * (INSTANT, and HELD's flush). */
static void tx_advance(int64_t t, bool ignore_air)
{
    tail_run(t, ignore_air);
    while (g_buf_full && g_installed && g_state == TWAI_STATE_RUNNING && !g_rm_ll)
    {
        bool failed;
        int64_t done;
        if (!ignore_air) { enter_due(t); }
        if (!buf_can_finish(&failed))
        {
            const uint32_t loads = g_buf_loads;
            if (!unacked_retrying()) { return; }
            retry_attempts(t, ignore_air);
            /* Go on only if the aborted frame left (the loop ends if the
             * buffer is empty, or runs the next one); a frame still
             * retrying waits for the clock. */
            if (g_buf_full && g_buf_loads == loads) { return; }
            continue;
        }
        const bool loses = g_abort_pend && !failed && g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE && !g_buf_arb_done;
        done = ignore_air ? t : g_buf_start + (loses && g_buf_lose > 0 ? g_buf_lose : air_for(&g_buf.f));
        const bool entry = g_buf_entry && !failed && !ignore_air;
        if (entry) { done = g_buf_start + g_buf_lose; }
        if (!ignore_air && t < done) { return; }
        g_buf_entry = false;
        if (entry && !loses)
        {
            entry_lost_at(done);
            continue;
        }
        if (loses)
        {
            arb_lost_at(done);
            continue;
        }
        if (failed && g_hw_mode == TWAI_MODE_NORMAL && !g_acked) { unacked_attempt_end(g_abort_pend); }
        complete_buf(done, failed);
    }
}

static void complete_recovery(void)
{
    if (g_state != TWAI_STATE_RECOVERING) { return; }
    g_state = TWAI_STATE_STOPPED;           /* twai.c:242 */
    raise_alert(TWAI_ALERT_BUS_RECOVERED);
}

static void catch_up(void)
{
    const int64_t t = twai_fake_now();
    if (g_state == TWAI_STATE_RECOVERING && g_auto_recovery && !g_rm_ll && t >= g_recovery_done)
    {
        complete_recovery();
    }
    if (g_timing == TWAI_FAKE_TX_TIMED) { tx_advance(t, false); }
}

/* twai.c:238: bus-off. The state and the alert; queues untouched. A
 * controller already off the bus in reset mode cannot go bus-off. */
static void enter_bus_off(void)
{
    if (!g_installed || g_state != TWAI_STATE_RUNNING || g_rm_ll) { return; }
    g_state = TWAI_STATE_BUS_OFF;
    g_tail_on = false;                      /* halted, never sent */
    g_hw_mode = TWAI_MODE_LISTEN_ONLY;      /* twai_hal_iram.c, twai_hal_get_events */
    raise_alert(TWAI_ALERT_BUS_OFF);
    if (g_inflight_fails && g_buf_full)
    {
        /* Branch a: a TX-buffer-free event for the halted frame books it
         * failed and takes it out of the count (twai.c:186-191). */
        complete_buf(twai_fake_now(), true);
        g_failed_busoff++;
    }
}

/* Throw away every frame in the controller, counting them in `*count`. */
static void discard_tx(uint32_t *count, bool record_ids, bool cut_head)
{
    /* The driver's count and its TX-buffer-occupied flag reset with the
     * queue (twai.c:613, :645, :826), a flag left over a freed buffer too. */
    g_phantom = false;
    g_abort_pend = false;
    if (g_buf_full)
    {
        if (record_ids) { drop_id(g_buf.f.id); }
        if (cut_head) { g_cut_stop++; } else { (*count)++; }
        g_buf_full = false;
    }
    while (g_txq.n > 0)
    {
        qframe_t q = fifo_pop(&g_txq);
        if (record_ids) { drop_id(q.f.id); }
        (*count)++;
    }
}

static void discard_rx(void)
{
    g_rx_disc += (uint32_t)g_rxq.n;
    g_rxq.n = 0;
}

/* --------------------------------------------------------- the driver -- */

static esp_err_t no_driver(void)
{
    /* twai.c's handle-less calls pass g_twai_objs[0], NULL with no driver,
     * and TWAI_CHECK(handle != NULL, ESP_ERR_INVALID_ARG) refuses it. */
    g_wrong_state++;
    return ESP_ERR_INVALID_ARG;
}

static esp_err_t wrong_state(void)
{
    g_wrong_state++;
    return ESP_ERR_INVALID_STATE;
}

esp_err_t twai_driver_install(const twai_general_config_t *g,
                              const twai_timing_config_t *t,
                              const twai_filter_config_t *f)
{
    uint32_t brp;
    catch_up();
    /* twai.c:436-467 and :541 */
    if (g == NULL || t == NULL || f == NULL) { return ESP_ERR_INVALID_ARG; }
    if (g->controller_id != 0) { return ESP_ERR_INVALID_ARG; }
    if (g->rx_queue_len == 0) { return ESP_ERR_INVALID_ARG; }
    if (g_installed) { return wrong_state(); }
    brp = t->brp;
    if (t->quanta_resolution_hz)
    {
        if (80000000u % t->quanta_resolution_hz != 0) { return ESP_ERR_INVALID_ARG; }
        brp = 80000000u / t->quanta_resolution_hz;
    }
    if (brp < TWAI_BRP_MIN || brp > TWAI_BRP_MAX || (brp & 1u)) { return ESP_ERR_INVALID_ARG; }
    if (g_fail_install != 0)
    {
        if (g_fail_install > 0) { g_fail_install--; }
        return g_fail_install_rc;
    }

    /* A fresh driver object (twai.c:358, calloc): every count zero. */
    g_installed = true;
    g_state = TWAI_STATE_STOPPED;
    g_mode = g->mode;
    g_gcfg = *g;
    g_tcfg = *t;
    g_fcfg = *f;
    g_brp = brp;
    g_alerts_enabled = g->alerts_enabled;
    g_alerts_triggered = 0;
    g_alert_sem = false;
    g_arb_lost = 0;     /* a new driver object, its counts 0 (twai.c, twai_driver_install) */
    g_rx_missed = g_rx_overrun = g_tx_failed = g_bus_errors = 0;
    g_buf_full = false;
    fifo_size(&g_txq, (int)g->tx_queue_len);
    fifo_size(&g_rxq, (int)g->rx_queue_len);
    /* twai.c:497-499: the bus clock on and the module reset (pulsed, so not
     * held); twai_hal.c:27, the controller into reset mode, which STOPPED
     * gives. */
    g_clk_on = true;
    g_rst_held = false;
    g_rm_ll = false;
    g_rx_busy_until = 0;
    /* twai_hal.c:34-37, twai_hal_init: listen-only to freeze REC, both
     * error counters 0. */
    g_hw_mode = TWAI_MODE_LISTEN_ONLY;
    g_tec = g_rec = 0;
    g_phantom = false;
    g_isr_core = g_core;
    g_install_n++;
    if (g_unpinned && g_chip != TWAI_FAKE_CHIP_C3) { g_unpinned_installs++; }
    if (g_n_inst < INSTLOGMAX)
    {
        g_inst_mode[g_n_inst] = g->mode;
        g_inst_time[g_n_inst] = twai_fake_now();
        g_n_inst++;
    }
    return ESP_OK;
}

esp_err_t twai_driver_uninstall(void)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    /* twai.c:558 */
    if (g_state != TWAI_STATE_STOPPED && g_state != TWAI_STATE_BUS_OFF)
    {
        return wrong_state();
    }
    if (g_in_receive) { g_unsafe++; }
    discard_tx(&g_disc_uninstall, true, false);
    discard_rx();
    g_installed = false;
    g_state = TWAI_STATE_STOPPED;
    g_rm_ll = false;
    g_clk_on = false;                       /* twai.c:568-571 */
    return ESP_OK;
}

esp_err_t twai_start(void)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (g_fail_start)
    {
        g_fail_start = false;
        return g_fail_start_rc;
    }
    if (g_state != TWAI_STATE_STOPPED) { return wrong_state(); }
    /* twai.c:605-611: both queues reset. */
    discard_rx();
    discard_tx(&g_disc_start, false, false);
    /* twai_hal.c:73-87, twai_hal_start: the install's mode, TEC 0, and REC
     * 128 in listen-only (CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM, on for
     * the C3 and the S3), else 0. */
    g_hw_mode = g_mode;
    g_tec = 0;
    g_rec = g_mode == TWAI_MODE_LISTEN_ONLY ? 128u : 0u;
    g_state = TWAI_STATE_RUNNING;
    g_rm_ll = false;                        /* twai_hal.c:91, out of reset mode */
    g_idle_at = twai_fake_now() + g_start_wait;
    return ESP_OK;
}

esp_err_t twai_stop(void)
{
    bool cut;
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (g_state != TWAI_STATE_RUNNING) { return wrong_state(); }
    if (g_in_receive) { g_unsafe++; }
    /* twai.c:637-643: the controller to reset mode, the TX queue reset. A
     * frame already on the wire is cut off mid-frame. The RX queue stays. */
    cut = g_timing == TWAI_FAKE_TX_TIMED && g_buf_full && !g_buf.stalled
          && twai_fake_now() >= g_buf_start;
    discard_tx(&g_disc_stop, true, cut);
    if (g_tail_on)
    {
        g_tail_on = false;
        g_cut_stop++;
    }
    g_hw_mode = TWAI_MODE_LISTEN_ONLY;      /* twai_hal.c:98, REC frozen */
    g_state = TWAI_STATE_STOPPED;
    return ESP_OK;
}

static void note_inflight(void)
{
    int ours = (g_buf_full && !g_buf.f.foreign) ? 1 : 0;
    for (int i = 0; i < g_txq.n; i++)
    {
        if (!g_txq.v[i].f.foreign) { ours++; }
    }
    if (ours > g_max_inflight) { g_max_inflight = ours; }
}

static esp_err_t transmit(const twai_message_t *m, TickType_t ticks, bool foreign)
{
    qframe_t q;
    const rule_t *r;
    g_transmit_calls++;
    if (!foreign && g_tx_hook) { g_tx_hook(m, g_tx_hook_ctx); }
    catch_up();
    if (!g_installed) { return no_driver(); }
    /* twai.c:660-673: the arguments, then listen-only, then the state. */
    if (m == NULL) { return ESP_ERR_INVALID_ARG; }
    if (m->data_length_code > TWAI_FRAME_MAX_DLC && !m->dlc_non_comp) { return ESP_ERR_INVALID_ARG; }
    if (g_mode == TWAI_MODE_LISTEN_ONLY)
    {
        g_lo_attempts++;
        return ESP_ERR_NOT_SUPPORTED;
    }
    if (g_state != TWAI_STATE_RUNNING) { return wrong_state(); }
    r = rule_take(&g_refuse, m->identifier);
    if (r != NULL)
    {
        g_refused_rule++;
        return r->rc;
    }

    memset(&q, 0, sizeof(q));
    q.f.t_queued = twai_fake_now();
    q.f.t_done = -1;
    q.f.id = m->identifier;
    q.f.dlc = m->data_length_code > 8 ? 8 : m->data_length_code;
    memcpy(q.f.data, m->data, q.f.dlc);
    q.f.extd = m->extd != 0;
    q.f.rtr = m->rtr != 0;
    q.f.ss = m->ss != 0;
    q.f.self = m->self != 0;
    q.f.foreign = foreign;

    /* The driver goes by its own count (twai.c:682), so a flag left set
     * over a freed buffer (g_phantom) sends every frame to the queue. */
    if (g_buf_full || g_phantom)
    {
        /* twai.c:688-718: into the queue, waiting for space. */
        if (g_txq.cap == 0) { return ESP_FAIL; }
        if (g_txq.n >= g_txq.cap)
        {
            const int64_t deadline = deadline_for(ticks);
            for (;;)
            {
                if (ticks == 0 || g_wait == NULL || twai_fake_now() >= deadline
                    || !g_wait(deadline, g_wait_ctx))
                {
                    return ESP_ERR_TIMEOUT;
                }
                catch_up();
                if (!g_installed || g_state != TWAI_STATE_RUNNING) { return wrong_state(); }
                if (g_txq.n < g_txq.cap || !(g_buf_full || g_phantom)) { break; }
            }
        }
    }

    q.stalled = rule_take(&g_stall, q.f.id) != NULL;
    q.fail = rule_take(&g_fail, q.f.id) != NULL;
    if (q.fail) { g_failed_rule++; }
    q.sent_idx = g_sent.n;
    flog_push(&g_sent, &q.f);
    if (!g_buf_full && !g_phantom)
    {
        /* twai.c:680: nothing waiting, so straight into the buffer. */
        put_in_buf(&q, q.f.t_queued);
    }
    else
    {
        fifo_push(&g_txq, &q);
    }
    note_inflight();
    if (!foreign && g_tx_acc_hook) { g_tx_acc_hook(m, g_tx_acc_hook_ctx); }
    if (g_timing == TWAI_FAKE_TX_INSTANT) { tx_advance(twai_fake_now(), true); }
    return ESP_OK;
}

esp_err_t twai_transmit(const twai_message_t *message, TickType_t ticks_to_wait)
{
    return transmit(message, ticks_to_wait, false);
}

esp_err_t twai_fake_foreign_transmit(const twai_message_t *m)
{
    return transmit(m, 0, true);
}

esp_err_t twai_receive(twai_message_t *message, TickType_t ticks_to_wait)
{
    const int64_t deadline = deadline_for(ticks_to_wait);
    bool yielded = false;
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (message == NULL) { return ESP_ERR_INVALID_ARG; }
    for (;;)
    {
        bool ok = true;
        /* twai.c:738: a receive waits on the queue in any state. */
        if ((g_yield_first && !yielded) || g_rxq.n == 0)
        {
            if (ticks_to_wait == 0 || g_wait == NULL || twai_fake_now() >= deadline)
            {
                if (g_rxq.n == 0) { return ESP_ERR_TIMEOUT; }
            }
            else
            {
                g_in_receive = true;
                ok = g_wait(deadline, g_wait_ctx);
                g_in_receive = false;
                yielded = true;
                catch_up();
                /* The driver went away underneath the call: on the device
                 * a use-after-free, counted at the teardown. */
                if (!g_installed) { return ESP_ERR_INVALID_STATE; }
            }
        }
        if (g_rx_err_n > 0)
        {
            g_rx_err_n--;
            return ESP_FAIL;
        }
        if (g_rxq.n > 0)
        {
            const qframe_t q = fifo_pop(&g_rxq);
            memset(message, 0, sizeof(*message));
            message->identifier = q.f.id;
            message->extd = q.f.extd;
            message->rtr = q.f.rtr;
            message->data_length_code = q.f.dlc;
            memcpy(message->data, q.f.data, q.f.dlc);
            g_rx_handed++;
            g_last_rx = twai_fake_now();
            return ESP_OK;
        }
        if (!ok || twai_fake_now() >= deadline) { return ESP_ERR_TIMEOUT; }
    }
}

esp_err_t twai_read_alerts(uint32_t *alerts, TickType_t ticks_to_wait)
{
    const int64_t deadline = deadline_for(ticks_to_wait);
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (alerts == NULL) { return ESP_ERR_INVALID_ARG; }
    for (;;)
    {
        /* twai.c:766-775 */
        if (g_alert_sem)
        {
            g_alert_sem = false;
            *alerts = g_alerts_triggered;
            g_alerts_triggered = 0;
            return ESP_OK;
        }
        if (ticks_to_wait == 0 || g_wait == NULL || twai_fake_now() >= deadline
            || !g_wait(deadline, g_wait_ctx))
        {
            *alerts = 0;
            return ESP_ERR_TIMEOUT;
        }
        catch_up();
        if (!g_installed) { return ESP_ERR_INVALID_STATE; }
    }
}

esp_err_t twai_reconfigure_alerts(uint32_t alerts_enabled, uint32_t *current_alerts)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (g_fail_reconf) { return ESP_ERR_INVALID_STATE; }
    /* twai.c:790-797: hands back the alerts triggered and not yet read, and
     * clears them; the semaphore is left as it was. */
    if (current_alerts != NULL) { *current_alerts = g_alerts_triggered; }
    g_alerts_triggered = 0;
    g_alerts_enabled = alerts_enabled;
    return ESP_OK;
}

esp_err_t twai_initiate_recovery(void)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (g_state != TWAI_STATE_BUS_OFF) { return wrong_state(); }
    /* twai.c:820-828: the TX queue and the count reset, recovery started. */
    discard_tx(&g_disc_recovery, false, false);
    g_state = TWAI_STATE_RECOVERING;
    g_rm_ll = false;                        /* twai_hal_iram.c:162-165 */
    g_recovery_done = twai_fake_now() + (1408 * twai_fake_bit_ns() + 999) / 1000;
    return ESP_OK;
}

static void fill_status(twai_status_info_t *s)
{
    memset(s, 0, sizeof(*s));
    if (!g_installed) { return; }
    /* twai.c:848-863 */
    if (g_mode != TWAI_MODE_LISTEN_ONLY)
    {
        s->tx_error_counter = g_tec;
        s->rx_error_counter = g_rec;
    }
    s->msgs_to_tx = g_misreport ? 0u : (uint32_t)((g_buf_full || g_phantom ? 1 : 0) + g_txq.n);
    s->msgs_to_rx = (uint32_t)g_rxq.n;
    s->tx_failed_count = g_tx_failed;
    s->rx_missed_count = g_rx_missed;
    s->rx_overrun_count = g_rx_overrun;
    s->bus_error_count = g_bus_errors;
    s->arb_lost_count = g_arb_lost;
    s->state = g_state;
}

esp_err_t twai_get_status_info(twai_status_info_t *s)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (s == NULL) { return ESP_ERR_INVALID_ARG; }
    fill_status(s);
    return ESP_OK;
}

void twai_fake_driver_status(twai_status_info_t *s)
{
    catch_up();
    fill_status(s);
}

esp_err_t twai_clear_transmit_queue(void)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    if (g_txq.cap == 0) { return ESP_ERR_NOT_SUPPORTED; }
    /* twai.c:884-885: the queue, not the frame in the buffer. */
    g_disc_clear += (uint32_t)g_txq.n;
    g_txq.n = 0;
    return ESP_OK;
}

esp_err_t twai_clear_receive_queue(void)
{
    catch_up();
    if (!g_installed) { return no_driver(); }
    discard_rx();
    return ESP_OK;
}

/* ------------------------------------------------- the register model -- */

/*
 * The transmit buffer's status register, DERIVED from the buffer, never
 * tracked beside it (gen-inhibit's fake_twai.c, which found two sources of
 * truth disagreeing):
 *
 *   buffer empty                        TBS set
 *   frame that has not won arbitration  TBS clear, TS clear  (awaiting)
 *   frame on the wire                   TBS clear, TS set    (transmitting)
 *   frame on the wire that an abort     TBS set,   TS set
 *   took from the buffer at its start (twai_fake_set_early_free)
 *   just out of reset mode, waiting     TS set with RS set, whatever the
 *   for an idle bus                     buffer (twai_fake_set_start_wait)
 *
 * The rest of the status register: RS while a frame is being received
 * (twai_fake_set_receiving), BS while bus-off or recovering, ES while
 * either error counter is at 96 or more. RS and TS are clear in reset mode.
 *
 * The abort, as measured on the C3 (2026-09-27, reverse-it
 * projects/vtrux/notes/artifacts/gen-inhibit/runs/txabort_full.json):
 * awaiting, the frame is removed and never reaches the wire, and the
 * driver reports TX_SUCCESS anyway; transmitting, a no-op; empty, nothing.
 * In reset mode it does nothing (assumed).
 *
 * Reset mode (T12) is derived from the driver's state, as ESP-IDF drives
 * it (twai_fake.h, "The peripheral and reset mode"), plus g_rm_ll for a
 * twai_ll_enter_reset_mode() the driver does not know about. The frame on
 * the wire when it is entered is cut and stays in the buffer, never sent.
 */
static char g_hw_token;

twai_dev_t *twai_fake_ll_hw(int controller_id)
{
    return controller_id == 0 ? (twai_dev_t *)(void *)&g_hw_token : (twai_dev_t *)0;
}

static bool in_reset_mode(void)
{
    if (g_rm_ll) { return true; }
    return !(g_installed && (g_state == TWAI_STATE_RUNNING || g_state == TWAI_STATE_RECOVERING));
}

static bool buf_transmitting(void)
{
    return g_buf_full && buf_may_send() && g_installed && !g_rm_ll
           && g_state == TWAI_STATE_RUNNING && twai_fake_now() >= g_buf_start;
}

/* Just out of reset mode, the controller waits for an idle bus. */
static bool waits_for_idle(void)
{
    return g_installed && g_state == TWAI_STATE_RUNNING && !g_rm_ll && twai_fake_now() < g_idle_at;
}

static bool receiving(void)
{
    return g_installed && g_state == TWAI_STATE_RUNNING && !g_rm_ll
           && twai_fake_now() < g_rx_busy_until;
}

/* Every twai_ll call: counted if on the S3, brought up to now, and refused
 * for another controller, or with the clock off or the reset held. */
static bool ll_usable(twai_dev_t *hw)
{
    g_ll_calls++;
    if (g_chip != TWAI_FAKE_CHIP_C3) { g_ll_unmeasured++; }
    catch_up();
    if (hw != twai_fake_ll_hw(0)) { return false; }
    if (!g_clk_on || g_rst_held)
    {
        g_ll_unclocked++;
        return false;
    }
    return true;
}

uint32_t twai_ll_get_status(twai_dev_t *hw)
{
    uint32_t st = 0;
    if (!ll_usable(hw)) { return 0; }
    if (!g_buf_full) { st |= TWAI_LL_STATUS_TBS; }
    else if (buf_transmitting()) { st |= TWAI_LL_STATUS_TS; }
    if (g_tail_on) { st |= TWAI_LL_STATUS_TS; }
    if (waits_for_idle()) { st |= TWAI_LL_STATUS_TS | TWAI_LL_STATUS_RS; }
    if (receiving()) { st |= TWAI_LL_STATUS_RS; }
    if (g_installed && (g_state == TWAI_STATE_BUS_OFF || g_state == TWAI_STATE_RECOVERING))
    {
        st |= TWAI_LL_STATUS_BS;
    }
    if (g_tec >= 96 || g_rec >= 96) { st |= TWAI_LL_STATUS_ES; }
    return st;
}

bool twai_ll_is_in_reset_mode(twai_dev_t *hw)
{
    if (!ll_usable(hw)) { return false; }
    return in_reset_mode();
}

/*
 * Reset mode entered from outside the driver. A frame in the buffer, on
 * the wire or awaiting arbitration, then meets one of three behaviours, as
 * the knob says (twai_fake_set_reset_tx); none is measured (twai_port T19):
 *   KEEP     it stays in the buffer with its transmit request cancelled:
 *            never sent, the buffer occupied, until an abort removes it or
 *            the driver discards it (the default);
 *   RESUME   its request survives: it is sent once reset mode is left;
 *   RELEASE  the hardware frees the buffer with no transmit interrupt, so
 *            the driver's TX-buffer-occupied flag and its count stay set,
 *            and every later send queues behind a frame that is not there
 *            until the driver discards its queue.
 */
void twai_ll_enter_reset_mode(twai_dev_t *hw)
{
    if (!ll_usable(hw)) { return; }
    if (in_reset_mode()) { return; }
    if (buf_transmitting()) { g_cut_reset++; }
    g_rm_ll = true;
    g_rx_busy_until = 0;
    g_ll_rm_entries++;
    g_abort_pend = false;
    if (g_tail_on)
    {
        g_tail_on = false;
        g_cut_reset++;
    }
    if (!g_buf_full) { return; }
    if (g_reset_tx == TWAI_FAKE_RESET_TX_RELEASE)
    {
        g_buf_full = false;
        g_phantom = true;
        g_reset_released++;
    }
    else if (g_reset_tx == TWAI_FAKE_RESET_TX_KEEP)
    {
        g_buf_tr = false;
        g_reset_kept++;
    }
}

/* Out of a reset mode this file's twai_ll_enter_reset_mode() entered; the
 * controller takes part in the bus again in the mode register's mode. Out
 * of one the driver keeps (stopped, bus-off, recovered, not installed) is a
 * write the driver does not expect: counted, and the model left as it is. */
void twai_ll_exit_reset_mode(twai_dev_t *hw)
{
    if (!ll_usable(hw)) { return; }
    if (!g_rm_ll)
    {
        if (in_reset_mode()) { g_ll_exit_misused++; }
        return;
    }
    g_rm_ll = false;
    g_idle_at = twai_fake_now() + g_start_wait;
    if (g_buf_full && g_buf_tr)
    {
        g_buf_start = twai_fake_now();      /* RESUME: a fresh attempt */
        g_attempts = 0;
    }
}

/* The mode register and the error counters are written only in reset mode
 * (twai_ll.h: "Must be called in reset mode"); a write outside it is
 * counted and does nothing (assumed). */
static bool ll_writable(twai_dev_t *hw)
{
    if (!ll_usable(hw)) { return false; }
    if (!in_reset_mode())
    {
        g_ll_outside_reset++;
        return false;
    }
    return true;
}

void twai_ll_set_mode(twai_dev_t *hw, twai_mode_t mode)
{
    if (ll_writable(hw)) { g_hw_mode = mode; }
}

void twai_ll_set_rec(twai_dev_t *hw, uint32_t rec)
{
    if (!ll_writable(hw)) { return; }
    g_rec = rec & 0xFFu;
    if (g_n_rec_log < RECLOGMAX) { g_rec_log[g_n_rec_log++] = g_rec; }
}

void twai_ll_set_tec(twai_dev_t *hw, uint32_t tec)
{
    if (ll_writable(hw)) { g_tec = tec & 0xFFu; }
}

/* The counters themselves, frozen or not: the driver's status reads 0 in
 * listen-only (fill_status), the registers do not. */
uint32_t twai_ll_get_tec(twai_dev_t *hw) { return ll_usable(hw) ? g_tec : 0u; }
uint32_t twai_ll_get_rec(twai_dev_t *hw)
{
    if (!ll_usable(hw)) { return 0u; }
    g_ll_rec_reads++;
    return g_rec;
}

/* The buffer freed by an abort: the ISR handles it as a completion, which
 * reads TCS set (twai_ll.h, twai_ll_set_cmd_abort_tx) and so reports
 * TX_SUCCESS (twai.c:183-206). */
static void abort_frees_buf(int64_t t)
{
    g_buf_full = false;
    g_abort_pend = false;
    if (isr_blocked())
    {
        g_phantom = true;
        g_isr_held++;
        return;
    }
    raise_alert(TWAI_ALERT_TX_SUCCESS);
    load_next(t);
}

/* Removed from the buffer by an abort: the sent log keeps t_done -1, and the
 * wire log is not touched. */
static void abort_remove(int64_t t)
{
    g_ll_removed++;
    abort_frees_buf(t);
}

/* An abort that lands as the frame enters arbitration, with the knob set
 * (twai_fake_set_early_free): the buffer is free at once and the driver books
 * the frame, but the frame stays on the wire until its end, so TBS and TS both
 * read 1. It ends as twai_fake_set_arb_loss() and the entry say, but it can
 * not come back to the buffer: with a loss it is gone. */
static void abort_frees_early(int64_t t)
{
    const bool lost = g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE && !g_buf_arb_done;
    g_tail_loses = g_buf_entry || lost;
    g_tail_end = g_buf_start + (g_tail_loses && g_buf_lose > 0 ? g_buf_lose : air_for(&g_buf.f));
    g_tail = g_buf;
    g_tail_on = true;
    g_early_frees++;
    abort_frees_buf(t);
}

/* Awaiting arbitration, or held without its request (KEEP, or listen-only
 * in the mode register): removed. Being transmitted: not stopped, but not
 * retransmitted either (twai_ll.h), which matters only to a frame nobody
 * ACKs: it ends with its attempt (retry_attempts). */
void twai_ll_set_cmd_abort_tx(twai_dev_t *hw)
{
    if (!ll_usable(hw)) { return; }
    g_ll_aborts++;
    if (!g_buf_full || in_reset_mode()) { return; }
    if (g_race && g_buf_tr && !buf_transmitting())
    {
        /* The controller entered arbitration after the caller's read. */
        g_race = g_buf.stalled = false;
        g_buf_start = twai_fake_now();
        g_attempts = 0;
        g_buf_lose = g_race_lose;
    }
    if (buf_transmitting())
    {
        g_ll_aborts_tx++;
        if (g_timing == TWAI_FAKE_TX_TIMED && !g_buf.fail && twai_fake_now() - g_buf_start <= g_early)
        {
            abort_frees_early(twai_fake_now());
            return;
        }
        g_abort_pend = true;
        if (g_timing == TWAI_FAKE_TX_INSTANT) { tx_advance(twai_fake_now(), true); }
        return;
    }
    abort_remove(twai_fake_now());
}

/* The stall code's two fields per core, as esp_cpu_stall() writes them (2
 * in C0, 0x21 in C1); 0 for a core running. Not a TWAI register, so not in
 * twai_fake_ll_calls(). */
static bool stall_reg_read(uint32_t addr, uint32_t *val)
{
    if (addr == (uint32_t)RTC_CNTL_OPTIONS0_REG)
    {
        *val = (g_stalled[0] ? 2u << RTC_CNTL_SW_STALL_PROCPU_C0_S : 0u)
             | (g_stalled[1] ? 2u << RTC_CNTL_SW_STALL_APPCPU_C0_S : 0u);
    }
    else if (addr == (uint32_t)RTC_CNTL_SW_CPU_STALL_REG)
    {
        *val = (g_stalled[0] ? 0x21u << RTC_CNTL_SW_STALL_PROCPU_C1_S : 0u)
             | (g_stalled[1] ? 0x21u << RTC_CNTL_SW_STALL_APPCPU_C1_S : 0u);
    }
    else { return false; }
    g_stall_reg_reads++;
    if (g_chip != TWAI_FAKE_CHIP_C3) { g_ll_unmeasured++; }
    return true;
}

/* REG_READ (soc/soc.h): the TWAI's bit of the two system registers, 0 for
 * their other bits, and the cores' stall fields; any other address is
 * counted and reads 0. */
uint32_t twai_fake_reg_read(uint32_t addr)
{
    uint32_t v;
    if (stall_reg_read(addr, &v)) { return v; }
    g_ll_calls++;
    if (g_chip != TWAI_FAKE_CHIP_C3) { g_ll_unmeasured++; }
    if (addr == (uint32_t)SYSTEM_PERIP_CLK_EN0_REG)
    {
        g_reg_reads++;
        return g_clk_on ? (uint32_t)SYSTEM_TWAI_CLK_EN : 0u;
    }
    if (addr == (uint32_t)SYSTEM_PERIP_RST_EN0_REG)
    {
        g_reg_reads++;
        return g_rst_held ? (uint32_t)SYSTEM_TWAI_RST : 0u;
    }
    g_reg_unknown++;
    return 0;
}

/* ----------------------------------------------------------- busy waits -- */

void esp_rom_delay_us(uint32_t us)
{
    g_delay_calls++;
    g_delay_total += us;
    if (g_clock == NULL)
    {
        g_own_now += us;
    }
    else if (g_wait != NULL)
    {
        const int64_t deadline = twai_fake_now() + (int64_t)us;
        while (twai_fake_now() < deadline && g_wait(deadline, g_wait_ctx)) { }
        if (twai_fake_now() < deadline) { g_timer_unseen += deadline - twai_fake_now(); }
    }
    else
    {
        g_timer_unseen += us;
    }
    catch_up();
    other_core_run();
}

/* ------------------------------------------------------------ two cores -- */

static int other_core(void) { return g_core == 0 ? 1 : 0; }

/* The other core's sender: every frame due by now, while that core runs. */
static void other_core_run(void)
{
    const int64_t now = twai_fake_now();
    if (!g_oc_on || g_oc_busy || g_chip == TWAI_FAKE_CHIP_C3) { return; }
    g_oc_busy = true;
    while (!g_stalled[other_core()] && g_oc_next <= now)
    {
        g_oc_next += g_oc_every;
        if (transmit(&g_oc_msg, 0, true) == ESP_OK) { g_oc_sent++; }
    }
    g_oc_busy = false;
}

void esp_cpu_stall(int core_id)
{
    g_stall_calls++;
    if (g_chip == TWAI_FAKE_CHIP_C3 || core_id != other_core())
    {
        g_stall_misused++;
        return;
    }
    /* A second stall clears and sets the fields again, letting the core run
     * for about one register write, twice (ESP-IDF v5.4.2
     * cpu_utility_ll_stall_cpu): counted, as a stop must not do it. */
    if (g_stalled[core_id]) { g_restalls++; }
    if (!g_stalled[core_id] && g_ll_at_stall < 0) { g_ll_at_stall = g_ll_calls; }
    g_stalled[core_id] = true;
}

/* The ROM's software_reset_cpu(): the core restarts. It does not stall the
 * core, and a core that restarts and is not stalled runs again, so its
 * sender goes on (ESP-IDF v5.4.2 esp_restart_noos() stalls it right after,
 * system_internal.c:107-115). The stall fields are not the core's, so a
 * reset of a stalled core leaves it stalled. twai_port T12 says the stop
 * does not call it (user, 2026-12-01): a case checks the count. */
void esp_rom_software_reset_cpu(int cpu_no)
{
    g_cpu_resets++;
    if (g_chip == TWAI_FAKE_CHIP_C3 || cpu_no != other_core()) { g_cpu_reset_misused++; }
}

void esp_cpu_unstall(int core_id)
{
    g_unstall_calls++;
    if (core_id == 0 || core_id == 1) { g_stalled[core_id] = false; }
}

int esp_cpu_get_core_id(void) { return g_core; }

/*
 * xTaskGetCoreID() (ESP-IDF v5.4.2 idf_additions.h): the core a task is
 * pinned to, or tskNO_AFFINITY; 0 in an image with one core
 * (freertos_tasks_c_additions.h). The fake has one task, the caller, so the
 * handle is not looked at. Declared here, not taken from freertos/task.h,
 * because a project's own stand-in for that header may type the handle
 * differently. Weak, so a project whose mock has its own keeps it.
 */
#define FAKE_NO_AFFINITY 0x7FFFFFFF
#ifdef __cplusplus
extern "C" {
#endif
BaseType_t xTaskGetCoreID(void *task);
#ifdef __cplusplus
}
#endif
__attribute__((weak)) BaseType_t xTaskGetCoreID(void *task)
{
    (void)task;
    if (g_chip == TWAI_FAKE_CHIP_C3) { return 0; }
    return g_unpinned ? (BaseType_t)FAKE_NO_AFFINITY : (BaseType_t)g_core;
}

void twai_fake_set_core(int core) { g_core = core == 1 ? 1 : 0; g_unpinned = false; }
void twai_fake_set_unpinned(bool unpinned) { g_unpinned = unpinned; }
int  twai_fake_unpinned_installs(void) { return g_unpinned_installs; }
void twai_fake_set_interrupts_off(bool off) { catch_up(); g_irq_off = off; }
uint32_t twai_fake_isr_held(void) { return g_isr_held; }
int  twai_fake_isr_core(void) { return g_isr_core; }

void twai_fake_set_other_core_sender(const twai_message_t *m, int64_t every_us)
{
    catch_up();
    g_oc_on = m != NULL && every_us > 0;
    if (!g_oc_on) { return; }
    g_oc_msg = *m;
    g_oc_every = every_us;
    g_oc_next = twai_fake_now();
    other_core_run();
}

uint32_t twai_fake_other_core_sent(void) { return g_oc_sent; }
bool     twai_fake_core_stalled(int core) { return (core == 0 || core == 1) && g_stalled[core]; }
int      twai_fake_stall_calls(void) { return g_stall_calls; }
int      twai_fake_unstall_calls(void) { return g_unstall_calls; }
int      twai_fake_stall_misused(void) { return g_stall_misused; }
int      twai_fake_restalls(void) { return g_restalls; }
int      twai_fake_stall_reg_reads(void) { return g_stall_reg_reads; }
int      twai_fake_ll_calls(void) { return g_ll_calls; }
int      twai_fake_ll_calls_at_stall(void) { return g_ll_at_stall; }
int      twai_fake_cpu_resets(void) { return g_cpu_resets; }
int      twai_fake_cpu_reset_misused(void) { return g_cpu_reset_misused; }

uint32_t twai_fake_delay_calls(void) { return g_delay_calls; }
int64_t  twai_fake_delay_us_total(void) { return g_delay_total; }

/* ------------------------------------------------------------ the knobs -- */

void twai_fake_set_wait_hook(twai_fake_wait_fn fn, void *ctx) { g_wait = fn; g_wait_ctx = ctx; }
void twai_fake_set_tx_hook(twai_fake_tx_fn fn, void *ctx) { g_tx_hook = fn; g_tx_hook_ctx = ctx; }
void twai_fake_set_tx_accepted_hook(twai_fake_tx_fn fn, void *ctx) { g_tx_acc_hook = fn; g_tx_acc_hook_ctx = ctx; }
void twai_fake_set_chip(twai_fake_chip_t chip) { g_chip = chip; }
void twai_fake_set_receive_yields_first(bool on) { g_yield_first = on; }
void twai_fake_set_periph(bool clock_on, bool reset_held) { catch_up(); g_clk_on = clock_on; g_rst_held = reset_held; }

void twai_fake_set_receiving(int64_t us)
{
    catch_up();
    g_rx_busy_until = us > 0 ? twai_fake_now() + us : 0;
}

void twai_fake_set_tx_timing(twai_fake_tx_timing_t t)
{
    catch_up();
    g_timing = t;
    catch_up();
}

void twai_fake_flush_tx(void) { tx_advance(twai_fake_now(), true); }

void twai_fake_set_air_time_us(int64_t us) { catch_up(); g_air_us = us; }

void twai_fake_set_air_time_id(uint32_t id, int64_t us)
{
    catch_up();
    for (int i = 0; i < g_n_air_id; i++)
    {
        if (g_air_id[i].id == id)
        {
            g_air_id[i].us = us;
            if (us == 0) { g_air_id[i] = g_air_id[--g_n_air_id]; }
            return;
        }
    }
    if (us != 0 && g_n_air_id < AIRMAX)
    {
        g_air_id[g_n_air_id].id = id;
        g_air_id[g_n_air_id].us = us;
        g_n_air_id++;
    }
}

void twai_fake_set_acked(bool acked)
{
    catch_up();
    /* An ACKer arriving: the attempt it ACKs starts now. */
    if (acked && !g_acked && g_buf_full) { g_buf_start = twai_fake_now(); g_attempts = 0; }
    g_acked = acked;
    if (g_timing == TWAI_FAKE_TX_INSTANT) { tx_advance(twai_fake_now(), true); }
}

void twai_fake_stall_next(int n) { rule_add(&g_stall, TWAI_FAKE_ANY_ID, n, ESP_OK); }
void twai_fake_stall_id(uint32_t id, int n) { rule_add(&g_stall, id, n, ESP_OK); }
void twai_fake_fail(uint32_t id, int n) { rule_add(&g_fail, id, n, ESP_OK); }
void twai_fake_clear_fail_rules(void) { g_fail.n = 0; }
void twai_fake_refuse(uint32_t id, int n, esp_err_t rc) { rule_add(&g_refuse, id, n, rc); }
void twai_fake_clear_refuse_rules(void) { g_refuse.n = 0; }

void twai_fake_deliver(const twai_message_t *m)
{
    twai_fake_frame_t f;
    catch_up();
    memset(&f, 0, sizeof(f));
    f.t_queued = twai_fake_now();
    f.t_done = f.t_queued;
    f.id = m->identifier;
    f.dlc = m->data_length_code > 8 ? 8 : m->data_length_code;
    memcpy(f.data, m->data, f.dlc);
    f.extd = m->extd != 0;
    f.rtr = m->rtr != 0;
    rx_receive(&f);
}

void twai_fake_deliver_std(uint32_t id, const uint8_t *data, uint8_t dlc)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.data_length_code = dlc > 8 ? 8 : dlc;
    if (data != NULL) { memcpy(m.data, data, m.data_length_code); }
    twai_fake_deliver(&m);
}

void twai_fake_rx_overrun(uint32_t n)
{
    catch_up();
    if (n == 0 || !g_installed || g_state != TWAI_STATE_RUNNING) { return; }
    g_rx_overrun += n;
    g_tot_overrun += n;
    raise_alert(TWAI_ALERT_RX_FIFO_OVERRUN);
}

/* Bus errors: counted, TWAI_ALERT_BUS_ERROR. A controller on the bus
 * (running, out of reset mode) and error-active (both counters below 128)
 * answers each with an active error flag, six dominant bits, in
 * listen-only too: the errata CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM works
 * around by writing REC 128 (twai_hal.c:76-85). */
static void bus_errors(uint32_t n)
{
    if (n == 0 || !g_installed) { return; }
    g_bus_errors += n;
    raise_alert(TWAI_ALERT_BUS_ERROR);
    if (g_state == TWAI_STATE_RUNNING && !g_rm_ll && g_tec < 128 && g_rec < 128)
    {
        g_active_flags += n;
    }
}

void twai_fake_bus_error(uint32_t n)
{
    catch_up();
    bus_errors(n);
}

void twai_fake_set_error_counters(uint32_t tec, uint32_t rec) { g_tec = tec; g_rec = rec; }

void twai_fake_bus_off(void)
{
    catch_up();
    enter_bus_off();
}

void twai_fake_set_busoff_inflight_fails(bool on) { g_inflight_fails = on; }

void twai_fake_bus_off_after_sent(int n)
{
    catch_up();
    g_busoff_after = n > 0 ? n : 0;
    g_busoff_count = 0;
}

void twai_fake_set_auto_recovery(bool on) { catch_up(); g_auto_recovery = on; catch_up(); }

void twai_fake_complete_recovery(void)
{
    catch_up();
    complete_recovery();
}

void twai_fake_fail_install_next(esp_err_t rc) { twai_fake_fail_installs(1, rc); }
void twai_fake_fail_installs(int n, esp_err_t rc) { g_fail_install = n; g_fail_install_rc = rc; }
void twai_fake_fail_start_next(esp_err_t rc) { g_fail_start = true; g_fail_start_rc = rc; }
void twai_fake_fail_reconfigure_alerts(bool fail) { g_fail_reconf = fail; }
void twai_fake_rx_error_next(int n) { g_rx_err_n = n; }
void twai_fake_misreport_msgs_to_tx(bool on) { g_misreport = on; }
void twai_fake_set_reset_tx(twai_fake_reset_tx_t b) { catch_up(); g_reset_tx = b; }
void twai_fake_set_abort_report(twai_fake_abort_report_t r) { catch_up(); g_abort_report = r; }
void twai_fake_set_ack_errors(bool on) { catch_up(); g_ack_errors = on; }
void twai_fake_set_tec_model(bool on) { catch_up(); g_tec_model = on; }
void twai_fake_set_abort_hides_bus_error(bool on) { catch_up(); g_abort_hides_bus_error = on; }
void twai_fake_set_arb_loss(twai_fake_arb_loss_t a) { catch_up(); g_arb_loss = a; }
void twai_fake_race_next_abort(int64_t lose_after_us) { catch_up(); g_race = true; g_race_lose = lose_after_us; }
void twai_fake_enter_arbitration(int64_t in_us, int64_t lose_after_us)
{
    catch_up();
    g_enter = true;
    g_enter_at = twai_fake_now() + in_us;
    g_enter_lose = lose_after_us;
    catch_up();
}

void twai_fake_set_early_free(int64_t within_us) { catch_up(); g_early = within_us; }
void twai_fake_set_start_wait(int64_t us) { g_start_wait = us; }

/* ---------------------------------------------------------- inspection -- */

twai_state_t twai_fake_state(void) { catch_up(); return g_state; }
bool         twai_fake_installed(void) { return g_installed; }
twai_mode_t  twai_fake_mode(void) { return g_mode; }
uint32_t     twai_fake_alerts_enabled(void) { return g_alerts_enabled; }
const twai_general_config_t *twai_fake_installed_general(void) { return &g_gcfg; }
const twai_timing_config_t  *twai_fake_installed_timing(void) { return &g_tcfg; }
const twai_filter_config_t  *twai_fake_installed_filter(void) { return &g_fcfg; }
uint32_t twai_fake_installed_brp(void) { return g_brp; }
int      twai_fake_install_count(void) { return g_install_n; }
int          twai_fake_install_log_count(void) { return g_n_inst; }
twai_mode_t  twai_fake_install_log_mode(int i) { return g_inst_mode[i]; }
int64_t      twai_fake_install_log_time(int i) { return g_inst_time[i]; }

int twai_fake_sent_count(void) { catch_up(); return g_sent.n; }
const twai_fake_frame_t *twai_fake_sent(int i) { return &g_sent.v[i]; }
int twai_fake_wire_count(void) { catch_up(); return g_wire.n; }
const twai_fake_frame_t *twai_fake_wire(int i) { return &g_wire.v[i]; }

static int count_id(const flog_t *l, uint32_t id)
{
    int n = 0;
    for (int i = 0; i < l->n; i++) { if (l->v[i].id == id) { n++; } }
    return n;
}

int twai_fake_sent_count_id(uint32_t id) { catch_up(); return count_id(&g_sent, id); }
int twai_fake_wire_count_id(uint32_t id) { catch_up(); return count_id(&g_wire, id); }

int      twai_fake_tx_pending(void) { catch_up(); return (g_buf_full ? 1 : 0) + g_txq.n; }
int      twai_fake_max_inflight(void) { return g_max_inflight; }
int      twai_fake_rx_pending(void) { catch_up(); return g_rxq.n; }
uint32_t twai_fake_transmit_calls(void) { return g_transmit_calls; }
uint32_t twai_fake_listen_only_tx_attempts(void) { return g_lo_attempts; }
uint32_t twai_fake_refused_by_rule(void) { return g_refused_rule; }
uint32_t twai_fake_failed_by_rule(void) { return g_failed_rule; }
uint32_t twai_fake_wrong_state_calls(void) { return g_wrong_state; }
uint32_t twai_fake_tx_discarded_by_stop(void) { return g_disc_stop; }
uint32_t twai_fake_tx_cut_by_stop(void) { return g_cut_stop; }
uint32_t twai_fake_tx_discarded_by_uninstall(void) { return g_disc_uninstall; }
uint32_t twai_fake_tx_discarded_by_recovery(void) { return g_disc_recovery; }
uint32_t twai_fake_tx_discarded_by_start(void) { return g_disc_start; }
uint32_t twai_fake_tx_discarded_by_clear(void) { return g_disc_clear; }
uint32_t twai_fake_tx_failed_at_busoff(void) { return g_failed_busoff; }
int      twai_fake_dropped_at_stop_count(void) { return g_n_drop; }
uint32_t twai_fake_dropped_at_stop_id(int i) { return g_drop_ids[i]; }
uint32_t twai_fake_rx_not_received(void) { return g_rx_not_rx; }
uint32_t twai_fake_rx_filtered(void) { return g_rx_filtered; }
uint32_t twai_fake_rx_discarded(void) { return g_rx_disc; }
uint32_t twai_fake_rx_handed_out(void) { return g_rx_handed; }
uint32_t twai_fake_self_received(void) { return g_self_rx; }
int64_t  twai_fake_last_rx_time(void) { return g_last_rx; }
uint32_t twai_fake_total_rx_missed(void) { return g_tot_missed; }
uint32_t twai_fake_total_rx_overrun(void) { return g_tot_overrun; }
uint32_t twai_fake_total_tx_failed(void) { return g_tot_failed; }
bool     twai_fake_in_receive(void) { return g_in_receive; }
int      twai_fake_unsafe_teardowns(void) { return g_unsafe; }
int      twai_fake_ll_aborts(void) { return g_ll_aborts; }
int      twai_fake_ll_aborts_while_tx(void) { return g_ll_aborts_tx; }
int      twai_fake_ll_removed(void) { return g_ll_removed; }
int      twai_fake_ll_unmeasured_calls(void) { return g_ll_unmeasured; }
int      twai_fake_ll_reset_entries(void) { return g_ll_rm_entries; }
int      twai_fake_ll_unclocked_calls(void) { return g_ll_unclocked; }
uint32_t twai_fake_tx_cut_by_reset(void) { return g_cut_reset; }
uint32_t twai_fake_reg_reads(void) { return g_reg_reads; }
uint32_t twai_fake_reg_unknown_reads(void) { return g_reg_unknown; }
bool     twai_fake_periph_clock(void) { return g_clk_on; }
bool     twai_fake_periph_reset_held(void) { return g_rst_held; }
bool     twai_fake_in_reset_mode(void) { catch_up(); return in_reset_mode(); }
twai_mode_t twai_fake_hw_mode(void) { return g_hw_mode; }
uint32_t twai_fake_tec(void) { return g_tec; }
uint32_t twai_fake_rec(void) { return g_rec; }
bool     twai_fake_driver_buf_stuck(void) { catch_up(); return g_phantom; }
int      twai_fake_ll_writes_outside_reset(void) { return g_ll_outside_reset; }
int      twai_fake_ll_exits_misused(void) { return g_ll_exit_misused; }
int      twai_fake_ll_rec_reads(void) { return g_ll_rec_reads; }
int      twai_fake_rec_write_count(void) { return g_n_rec_log; }
uint32_t twai_fake_rec_write(int i) { return g_rec_log[i]; }
uint32_t twai_fake_active_error_flags(void) { return g_active_flags; }
uint32_t twai_fake_tx_kept_by_reset(void) { return g_reset_kept; }
uint32_t twai_fake_tx_released_by_reset(void) { return g_reset_released; }
uint32_t twai_fake_aborted_attempts(void) { return g_aborted_attempts; }
uint32_t twai_fake_entries_lost(void) { return g_entries_lost; }
uint32_t twai_fake_early_frees(void) { return g_early_frees; }
uint32_t twai_fake_tx_spoilt(void) { return g_tx_spoilt; }
uint32_t twai_fake_arb_lost_aborted(void) { return g_arb_lost_aborted; }
uint32_t twai_fake_arb_lost_resent(void) { return g_arb_lost_resent; }
uint32_t twai_fake_arb_lost_kept(void) { return g_arb_lost_kept; }

/* --------------------------------------------------------------- reset -- */

void twai_fake_reset(void)
{
    g_own_now = 0;
    g_installed = false;
    g_state = TWAI_STATE_STOPPED;
    g_mode = TWAI_MODE_NORMAL;
    memset(&g_gcfg, 0, sizeof(g_gcfg));
    memset(&g_tcfg, 0, sizeof(g_tcfg));
    memset(&g_fcfg, 0, sizeof(g_fcfg));
    g_brp = 0;
    g_alerts_enabled = g_alerts_triggered = 0;
    g_alert_sem = false;
    g_rx_missed = g_rx_overrun = g_tx_failed = g_bus_errors = 0;
    g_tec = g_rec = 0;
    g_buf_full = false;
    g_buf_start = 0;
    g_txq.n = g_rxq.n = 0;
    g_clk_on = g_rst_held = false;
    g_rm_ll = false;
    g_rx_busy_until = 0;
    g_hw_mode = TWAI_MODE_NORMAL;
    g_buf_tr = g_phantom = g_abort_pend = g_buf_arb_done = false;
    g_attempts = 0;

    g_timing = TWAI_FAKE_TX_TIMED;
    g_reset_tx = TWAI_FAKE_RESET_TX_KEEP;
    g_abort_report = TWAI_FAKE_ABORT_REPORTS_SUCCESS;
    g_ack_errors = false;
    g_tec_model = g_abort_hides_bus_error = false;
    g_arb_loss = TWAI_FAKE_ARB_LOSS_NONE;
    g_race = false;
    g_race_lose = g_buf_lose = 0;
    g_enter = g_buf_entry = false;
    g_enter_at = g_enter_lose = 0;
    g_early = -1;
    g_tail_on = g_tail_loses = false;
    g_tail_end = 0;
    g_start_wait = g_idle_at = 0;
    g_air_us = 0;
    g_n_air_id = 0;
    g_acked = true;
    g_stall.n = g_fail.n = g_refuse.n = 0;
    g_inflight_fails = false;
    g_busoff_after = g_busoff_count = 0;
    g_auto_recovery = true;
    g_recovery_done = 0;
    g_fail_install = 0;
    g_fail_start = g_fail_reconf = false;
    g_rx_err_n = 0;
    g_misreport = false;

    g_sent.n = g_wire.n = 0;
    g_max_inflight = 0;
    g_transmit_calls = g_lo_attempts = g_refused_rule = g_failed_rule = 0;
    g_wrong_state = 0;
    g_disc_stop = g_cut_stop = g_disc_uninstall = g_disc_recovery = 0;
    g_disc_start = g_disc_clear = g_failed_busoff = 0;
    g_n_drop = 0;
    g_rx_not_rx = g_rx_filtered = g_rx_disc = g_rx_handed = g_self_rx = 0;
    g_last_rx = -1;
    g_tot_missed = g_tot_overrun = g_tot_failed = 0;
    g_in_receive = false;
    g_unsafe = 0;
    g_install_n = 0;
    g_n_inst = 0;
    g_ll_aborts = g_ll_aborts_tx = g_ll_removed = g_ll_unmeasured = 0;
    g_ll_rm_entries = g_ll_unclocked = 0;
    g_cut_reset = g_reg_reads = g_reg_unknown = 0;
    g_ll_outside_reset = g_ll_exit_misused = g_ll_rec_reads = 0;
    g_active_flags = g_reset_kept = g_reset_released = g_aborted_attempts = 0;
    g_arb_lost = g_arb_lost_aborted = g_arb_lost_resent = g_arb_lost_kept = 0;
    g_entries_lost = 0;
    g_early_frees = g_tx_spoilt = 0;
    g_n_rec_log = 0;
    g_stalled[0] = g_stalled[1] = false;
    g_stall_calls = g_unstall_calls = g_stall_misused = g_restalls = 0;
    g_stall_reg_reads = 0;
    g_cpu_resets = g_cpu_reset_misused = 0;
    g_ll_calls = 0;
    g_ll_at_stall = -1;
    g_isr_core = 0;
    g_unpinned_installs = 0;
    g_irq_off = false;
    g_isr_held = 0;
    g_oc_on = g_oc_busy = false;
    g_oc_every = g_oc_next = 0;
    g_oc_sent = 0;
    g_delay_calls = 0;
    g_delay_total = 0;
    g_timer_unseen = 0;
}

/* --------------------------------------------------- what this rests on -- */

static const twai_fake_assumption_t k_assumptions[] = {
    {TWAI_FAKE_SOURCE, "twai.c:433-543, twai_driver_install",
     "the argument checks (controller 0, rx_queue_len > 0, an even brp of 2 to "
     "16384 or a quanta resolution dividing 80 MHz), ESP_ERR_INVALID_STATE if "
     "installed, and a fresh calloc'd object: every count zero, STOPPED"},
    {TWAI_FAKE_SOURCE, "twai.c:545-623, uninstall and start",
     "uninstall only from STOPPED or BUS_OFF; start only from STOPPED, and it "
     "resets both queues"},
    {TWAI_FAKE_SOURCE, "twai.c:625-648, twai_stop",
     "only from RUNNING; the TX queue reset, the frame on the wire cut off; "
     "the RX queue left readable"},
    {TWAI_FAKE_SOURCE, "twai.c:541, :547, :596 ... TWAI_CHECK(handle != NULL)",
     "with no driver every call returns ESP_ERR_INVALID_ARG, though the header "
     "documents ESP_ERR_INVALID_STATE for 'not installed'"},
    {TWAI_FAKE_SOURCE, "twai.c:656-721, twai_transmit",
     "arguments, then listen-only (ESP_ERR_NOT_SUPPORTED), then RUNNING; a frame "
     "goes straight to the buffer when nothing is waiting, else to the queue, "
     "so msgs_to_tx reaches tx_queue_len + 1; a full queue waits, then "
     "ESP_ERR_TIMEOUT; with no queue, ESP_FAIL"},
    {TWAI_FAKE_SOURCE, "twai.c:729-755, twai_receive",
     "no state check: frames received before a stop or a bus-off stay readable"},
    {TWAI_FAKE_SOURCE, "twai.c:111-129, twai_alert_handler",
     "an alert is latched only if enabled when it occurs; read_alerts returns "
     "and clears them all; reconfigure_alerts hands back the triggered ones and "
     "clears them"},
    {TWAI_FAKE_SOURCE, "twai.c:131-207, the RX and TX buffer handlers",
     "a full RX queue loses the frame (rx_missed_count, RX_QUEUE_FULL); a "
     "completed frame raises TX_SUCCESS or TX_FAILED (tx_failed_count), then "
     "the next is loaded or TX_IDLE raised; while bus-off none is loaded and "
     "TX_IDLE is raised, the queue kept (v5.4.2 twai.c:194-197)"},
    {TWAI_FAKE_SOURCE, "twai.c:238-245, :808-838",
     "bus-off sets the state and the alert and touches no queue; recovery is "
     "allowed only from bus-off, resets the TX queue, and ends in STOPPED with "
     "BUS_RECOVERED"},
    {TWAI_FAKE_SOURCE, "driver/twai.h, twai_initiate_recovery",
     "recovery waits for 128 occurrences of the bus-free signal: 1408 bit times"},
    {TWAI_FAKE_SOURCE, "twai.c:848-855, twai_get_status_info",
     "the error counters read 0 in listen-only"},
    {TWAI_FAKE_SOURCE, "hal/esp32c3 and esp32s3 twai_ll.h; soc_caps.h; Kconfig",
     "the C3 and the S3 have the same TWAI registers (only the clock enable's "
     "field names differ), the same capabilities, and the same errata options "
     "(none of the four ESP32-only ones; LISTEN_ONLY_DOM on both)"},
    {TWAI_FAKE_MEASURED, "gen-inhibit runs/txabort_full.json (2026-09-27), C3",
     "the abort removes an awaiting frame without putting it on the wire and the "
     "driver reports TX_SUCCESS; on a transmitting frame it does nothing"},
    {TWAI_FAKE_ASSUMED, "the S3: no measurement",
     "the S3's abort and buffer state are modelled as the C3's (the registers are "
     "the same), but every twai_ll call there is counted as unmeasured"},
    {TWAI_FAKE_ASSUMED, "frame length arithmetic; interposer bench boot 2026-10-13",
     "air time is the unstuffed frame length at the installed bit timing, one "
     "frame at a time, back to back: a lower bound"},
    {TWAI_FAKE_ASSUMED, "normal-mode CAN retransmission",
     "with nobody ACKing, a normal-mode frame is retransmitted for ever and never "
     "completes; single-shot, it fails once; no-ACK mode needs no ACK"},
    {TWAI_FAKE_ASSUMED, "not settled from IDF source (twai_hal_iram.c)",
     "the frame in the buffer at bus-off stays counted and recovery discards it; "
     "twai_fake_set_busoff_inflight_fails() gives the other branch"},
    {TWAI_FAKE_ASSUMED, "ESP32-C3 TRM, acceptance filter, single-filter mode",
     "the filter's bit layout; data bytes a frame does not carry match anything"},
    {TWAI_FAKE_SOURCE, "twai.c:497-499, :568-571; twai_hal.c:27, :91, :96; twai_hal_iram.c:110, :162-165",
     "install turns the bus clock on and pulses the module reset, and leaves the "
     "controller in reset mode; start takes it out; stop, bus-off and a completed "
     "recovery put it back; recovery takes it out; uninstall turns the clock off"},
    {TWAI_FAKE_SOURCE, "hal/esp32c3 twai_ll.h; soc/system_reg.h, reg_base.h",
     "the reset-mode, error-counter and status calls, and the clock-enable and "
     "reset bits (bit 19 of SYSTEM_PERIP_CLK_EN0_REG and SYSTEM_PERIP_RST_EN0_REG)"},
    {TWAI_FAKE_ASSUMED, "power-on, before the first install",
     "the bus clock off and the reset not held; with the clock off or the reset "
     "held the TWAI registers read 0 and ignore writes"},
    {TWAI_FAKE_ASSUMED, "reset mode entered from outside the driver",
     "the frame on the wire is cut and stays in the buffer unsent, nothing is sent "
     "or received and no bus-off happens until start, recovery or an install; an "
     "abort in reset mode does nothing"},
    {TWAI_FAKE_ASSUMED, "status register bit names (hal/twai_ll.h)",
     "RS while a frame is being received, BS while bus-off or recovering, ES with "
     "an error counter at 96 or more; RS and TS clear in reset mode"},
    {TWAI_FAKE_SOURCE, "twai_hal.c:34-37, :73-87, :98; twai_hal_iram.c (bus-off)",
     "the mode register: listen-only at install, the install's mode at start, "
     "listen-only at stop and at bus-off; start writes TEC 0 and REC 128 in "
     "listen-only (LISTEN_ONLY_DOM errata) or 0; install writes both 0"},
    {TWAI_FAKE_SOURCE, "hal/esp32s3 twai_ll.h:163-215, :524-570 (the C3's the same)",
     "reset mode entered and left, the mode register and the error counters "
     "written only in reset mode; listen-only sends nothing; REC is not frozen "
     "in reset mode"},
    {TWAI_FAKE_ASSUMED, "a write outside reset mode",
     "a mode or error-counter write outside reset mode does nothing; counted"},
    {TWAI_FAKE_ASSUMED, "reset mode with a frame in the buffer (twai_port T19 measures it)",
     "KEEP by default: the frame stays with its transmit request cancelled; "
     "twai_fake_set_reset_tx() gives RESUME (sent after reset mode) and RELEASE "
     "(buffer freed with no transmit interrupt, the driver's count left set)"},
    {TWAI_FAKE_SOURCE, "hal/esp32s3 twai_ll.h:258-276, twai_ll_set_cmd_abort_tx",
     "an abort does not stop a frame being transmitted but stops its "
     "retransmission; it sets TCS"},
    {TWAI_FAKE_ASSUMED, "an abort during an unacknowledged attempt (twai_port T19 measures it)",
     "the frame ends with that attempt, never on the wire, reported TX_SUCCESS "
     "(TCS set, as the C3's awaiting abort measured); twai_fake_set_abort_report() "
     "gives TX_FAILED; each attempt one air time, back to back, with no error "
     "frame, intermission or suspend between them; TS stays set throughout"},
    {TWAI_FAKE_ASSUMED, "CAN error signalling (ISO 11898-1); LISTEN_ONLY_DOM errata",
     "a bus error on a controller on the bus with both counters below 128 sends "
     "an active error flag, in listen-only too; an unacknowledged attempt raises "
     "a bus error only with twai_fake_set_ack_errors()"},
    {TWAI_FAKE_MEASURED, "twai_port T19 run bench_probe_35b59913 (2026-11-28), S3, phase contend",
     "an abort issued with TS set on a frame that then lost arbitration: 3 of 9 "
     "aborted out, never on the wire, reported TX_SUCCESS; 6 of 9 left in the "
     "buffer with no completion. twai_fake_set_arb_loss() gives either "
     "(ABORTED; KEPT, the frame left awaiting with no further attempt until an "
     "abort removes it; RESENT); off by default. The loss falls at the end of the "
     "attempt; a RESENT frame wins and is sent one air time later, and a KEPT one "
     "never wins again (assumed)"},
    {TWAI_FAKE_MEASURED, "gen-inhibit 5.2 item 9: the C3 (2026-09-27); the WiCAN Pro's S3, b_txabort (2026-12-29)",
     "an abort issued as our frame enters arbitration, which it then loses: on the C3 7 of 8 "
     "left in the buffer (KEPT), on the Pro's S3 16 of 16 aborted out (ABORTED), the buffer "
     "free 17 to 41 us after the abort. twai_fake_race_next_abort() puts the next abort there"},
    {TWAI_FAKE_ASSUMED, "a frame that enters arbitration by itself (twai_port T23)",
     "TS reads 1 from the entry at the time the test gives. If it then loses with no abort "
     "pending it awaits again: twai_fake_enter_arbitration()"},
    {TWAI_FAKE_MEASURED, "gen-inhibit runs/pro_bringup_20261229/b_txabort.json, held, trial 15 (the WiCAN Pro's S3)",
     "an abort after a read of TS = 0 that landed as the frame entered arbitration: the read "
     "straight after it gave TBS = 1 with TS = 1, and the driver had booked the frame (its count "
     "0) while it was on the wire. One trial; that frame then lost arbitration. "
     "twai_fake_set_early_free()"},
    {TWAI_FAKE_MEASURED, "gen-inhibit 12.4, runs/abort_arb_25838863_20261230 and trial_empty_after_ts_3e1ba86c_20261230 (the Pro's S3)",
     "an abort at the entry of a frame that wins: with the next frame loaded at TBS = 1, 668 "
     "error frames in 690 aborts and 655 in 665; with the load held back until TS = 0, none in "
     "691. So the frame is still on the wire at TBS = 1, and a load then spoils it"},
    {TWAI_FAKE_MEASURED, "txabort_full.json (2026-09-27, C3), b_txabort.json (2026-12-29, the Pro's S3) and four T19 runs "
     "(the X2's S3: bench_probe_35b59913, _deaf269f, _ea96a2ce, _eee1d24c_5), idle",
     "an abort a few us or more into the frame leaves TBS = 0 with TS = 1, and the frame completes: 37 of 37 "
     "in each run, the first 2 to 4 us after the driver took the frame. So the early free has "
     "a window from the entry, which the test gives"},
    {TWAI_FAKE_ASSUMED, "the C3: no abort at the entry of a frame that wins is measured",
     "whether its buffer comes free early too. The test chooses, not the chip"},
    {TWAI_FAKE_ASSUMED, "an early free, what no run shows by itself",
     "the window's length; TS = 1 to the frame's very end; a spoilt frame gives one bus error "
     "and is gone, and the loaded frame starts at once and whole. On the Pro a few loads gave a "
     "frame with mixed data instead (5 in 690 aborts, 1 in 665): not modelled"},
    {TWAI_FAKE_ASSUMED, "the SJA1000 data sheet, p. 30, note 3 (twai_port VALIDATION T8); not measured on a chip",
     "just out of reset mode TS reads 1 with RS 1 while the controller waits for an idle bus. "
     "twai_fake_set_start_wait() gives its length; off by default. It delays no frame"},
    {TWAI_FAKE_SOURCE, "soc_caps.h (S3 two cores, C3 one); esp_cpu.h; twai_port T12 (2026-11-27)",
     "the S3's other core can queue frames through the driver until it is stalled; "
     "the C3 has no other core to stall"},
    {TWAI_FAKE_SOURCE, "ESP-IDF v5.4.2 intr_alloc.c; freertos_tasks_c_additions.h, xTaskGetCoreID",
     "the driver's interrupt runs on the core that installs the driver; a task's "
     "core is the one it is pinned to, or tskNO_AFFINITY, and 0 on one core"},
    {TWAI_FAKE_ASSUMED, "the other core's sender",
     "a fixed period in the fake's time, through the same driver queue; time passes "
     "for it only in twai_fake_advance() and esp_rom_delay_us()"},
    {TWAI_FAKE_MEASURED, "twai_port T19 run bench_t19_f5e2b589 (2026-11-30), S3, switchloop-noack",
     "with no node acknowledging, TEC rose by 8 at each switch's unacknowledged head "
     "attempt (ES from the 11th switch, error-passive from the 15th), and one bus "
     "error was counted over 20 switches whose head attempt ended with the abort "
     "pending. twai_fake_set_tec_model() gives TEC +8 per unacknowledged attempt "
     "while below 128, unchanged at 128 or more, and -1 per frame sent (ISO "
     "11898-1); twai_fake_set_abort_hides_bus_error() gives no bus error for an "
     "attempt that ends with an abort pending. Both off by default. Why the S3 "
     "counted no bus error is not known"},
    {TWAI_FAKE_NOT_MODELLED, "nothing here raises them",
     "arbitration (but twai_fake_set_arb_loss()'s one loss at an abort), error "
     "frames, the error counters climbing (but twai_fake_set_tec_model()'s "
     "TEC), error passive and warning alerts, RECOVERY_IN_PROGRESS, dual-filter mode, the "
     "ESP32-only errata workarounds, the DLC > 8 non-compliant frames, and the "
     "error counters' changes at bus-off"},
};

const twai_fake_assumption_t *twai_fake_assumptions(int *count)
{
    if (count != NULL) { *count = (int)(sizeof(k_assumptions) / sizeof(k_assumptions[0])); }
    return k_assumptions;
}
