/*
 * The port's unit tests on the S3 register file (SPEC.md T11, T14 to T19):
 * twai_port.c and twai_port_ll_esp32s3.c against the scripted stub (stub.h).
 * The S3 file is supported in every build since T19's measurement passed:
 * the kept-driver switch (T14, T15, T17, T18, with T16's place and no
 * wait), T8's buffer state and abort, and T12's restart stop with the other
 * core stalled first and its abort inline. T22's core check is here too,
 * since only this chip has two cores. Built six times (Makefile):
 *   - with neither switch, a release build;
 *   - with TWAI_PORT_S3_PROBE=1, the T19 measurement build, which adds the
 *     stall record and its R20 mark;
 *   - with TWAI_PORT_HOST_SWITCH=1 only, the testers' host build on the
 *     fake, which adds its R20 mark;
 *   - with TWAI_PORT_FORCE_FALLBACK=1, the forced fallback's measurement
 *     build, which adds the armed switches and its R20 mark;
 *   - with TWAI_PORT_ABORT_IN_ARBITRATION=1, T23's measurement build, which
 *     adds the wait before a frame's first abort (arb_cases.h) and its R20
 *     mark. The other cases run in it too, so T12 and T17 are shown unchanged;
 *   - with portNUM_PROCESSORS=2, an image with two cores, which has T22's
 *     check. The other five are images with one core, which have none.
 * Self-checks for the implementor, not verification.
 */
#include "../twai_port.c"
#include "../twai_port_ll_esp32s3.c"
#include "stub.h"

#ifndef TWAI_PORT_HOST_SWITCH
#define TWAI_PORT_HOST_SWITCH 0
#endif
#ifndef TWAI_PORT_FORCE_FALLBACK
#define TWAI_PORT_FORCE_FALLBACK 0
#endif
#ifndef TWAI_PORT_ABORT_IN_ARBITRATION
#define TWAI_PORT_ABORT_IN_ARBITRATION 0
#endif

#include <stdio.h>
#include <string.h>

static int s_fail, s_checks;
static const char *s_case;

#define CHECK(cond) do { s_checks++; if (!(cond)) { s_fail++; \
    printf("FAIL %s:%d [%s] %s\n", __FILE__, __LINE__, s_case, #cond); } } while (0)
#define CHECK_CALLS(want) do { s_checks++; if (strcmp(stub_calls(), (want)) != 0) { s_fail++; \
    printf("FAIL %s:%d [%s] calls\n  got:  %s\n  want: %s\n", __FILE__, __LINE__, \
           s_case, stub_calls(), (want)); } } while (0)

#define ST_TBS  TWAI_LL_STATUS_TBS
#define ST_TS   TWAI_LL_STATUS_TS
#define ST_RS   TWAI_LL_STATUS_RS

/* The frames the switch_discard hook was given, in order. */
#define MAX_SEEN 70
static uint32_t s_seen_tag[MAX_SEEN];
static uint32_t s_seen_id[MAX_SEEN];
static int s_seen;

#define HELPER static __attribute__((unused))

HELPER void on_discard(void *ctx, const twai_message_t *f, uint32_t tag)
{
    (void)ctx;
    if (s_seen < MAX_SEEN)
    {
        s_seen_tag[s_seen] = tag;
        s_seen_id[s_seen] = f->identifier;
        s_seen++;
    }
    if (stub.n_calls < STUB_MAX_CALLS)
    {
        stub.calls[stub.n_calls++] = "HOOK";
    }
}

static void reset(void)
{
    memset(&s_cfg, 0, sizeof(s_cfg));
    s_setup = false;
    memset(&s_timing, 0, sizeof(s_timing));
    s_mode = CAN_PORT_MODE_NORMAL;
    memset(&s_filter, 0, sizeof(s_filter));
    s_installed = false;
    s_last_step = TWAI_PORT_STEP_NONE;
    s_gen = 0;
    memset(&s_raw, 0, sizeof(s_raw));
    memset(&s_count, 0, sizeof(s_count));
    s_tx_failed_held = false;
    s_tx_block = false;
    memset(s_ring, 0, sizeof(s_ring));
    s_ring_n = 0;
    s_tx_failed_skip = 0;
    s_ev_pending = 0;
    memset(&s_switch, 0, sizeof(s_switch));
    stub_reset();
    stub_twai_dev.status = ST_TBS;      /* buffer free, bus idle */
    s_seen = 0;
#if TWAI_PORT_FORCE_FALLBACK
    s_force_left = 0;
    s_forced = 0;
    s_force_now = false;
#endif
}

HELPER twai_status_info_t st(twai_state_t s, uint32_t to_tx)
{
    twai_status_info_t x;
    memset(&x, 0, sizeof(x));
    x.state = s;
    x.msgs_to_tx = to_tx;
    return x;
}

HELPER void clear_log(void)
{
    stub.n_calls = 0;
    stub.n_standby = 0;
}

/* Set up a kept-driver port in `mode`, install it, clear the log. */
static void up(can_port_mode_t mode)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    c.kept_driver_switch = true;
    c.switch_discard = on_discard;
    c.mode = mode;
    CHECK(twai_port_setup(&c) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    clear_log();
    /* The bring-up's wait for the transceiver is not the case's. */
    stub_delays = 0;
    stub.delay_us_total = 0;
}

static void send_ids(uint32_t first, int n)
{
    for (int i = 0; i < n; i++)
    {
        twai_message_t m;
        memset(&m, 0, sizeof(m));
        m.identifier = first + (uint32_t)i;
        CHECK(twai_port_send_tagged(&m, 0, 0x100u + m.identifier) == ESP_OK);
    }
}

static twai_port_switch_report_t last(void)
{
    twai_port_switch_report_t r;
    memset(&r, 0xA5, sizeof(r));
    CHECK(twai_port_last_switch(&r) == ESP_OK);
    return r;
}

static void case_setup(void)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.kept_driver_switch = true;
    c.tx_queue_len = TWAI_PORT_SWITCH_HELD_MAX;     /* + 1 does not fit */
    CHECK(twai_port_setup(&c) == ESP_ERR_INVALID_ARG);
    CHECK(!s_setup);
    c.tx_queue_len = TWAI_PORT_SWITCH_HELD_MAX - 1;
    CHECK(twai_port_setup(&c) == ESP_OK);
    twai_port_switch_report_t r;
    CHECK(twai_port_last_switch(&r) == ESP_OK && r.seq == 0);
    CHECK(twai_port_ll_switch_supported());
}

/* Set up in listen-only: installed in normal mode, switched before the
 * transceiver leaves standby, sends refused. */
static void case_install_listen_only(void)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    c.kept_driver_switch = true;
    c.mode = CAN_PORT_MODE_LISTEN_ONLY;
    CHECK(twai_port_setup(&c) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(stub.g.mode == TWAI_MODE_NORMAL);
    CHECK_CALLS("pins install alerts start status status clear_tx read_alerts standby_off");
    CHECK(stub.delays_at_start == 0);       /* no release, so no wait before it */
    CHECK(stub_twai_dev.abort_cmds == 0);   /* nothing held: no abort */
    CHECK(stub_twai_dev.mode == TWAI_MODE_LISTEN_ONLY && stub_twai_dev.mode_set_in_reset);
    CHECK(stub_twai_dev.rec == 128 && stub_twai_dev.rec_set_in_reset);
    CHECK(stub_twai_dev.enter_reset_cmds == 1 && stub_twai_dev.exit_reset_cmds == 1);
    CHECK(!stub_twai_dev.reset_mode);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    twai_port_switch_report_t r = last();
    CHECK(r.seq == 1 && r.result == ESP_OK && r.held == 0 && !r.head_aborted);
    CHECK(r.rec_written == 128 && r.rec_read_back == 128);

    clear_log();
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    CHECK(twai_port_send(&m, 0) == ESP_ERR_INVALID_STATE);
    CHECK_CALLS("");
    CHECK(s_count.tx_refused == 1 && s_count.tx_frames == 0);
}

/* T4's exception goes by the recorded mode, not by the setup's: the mode
 * changed while the port is down, each way, before the first install. */
static void case_install_after_mode_change_down(void)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    c.kept_driver_switch = true;
    c.mode = CAN_PORT_MODE_NORMAL;
    CHECK(twai_port_setup(&c) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    /* In standby through the start and the switch, released last. */
    CHECK_CALLS("pins install alerts start status status clear_tx read_alerts standby_off");
    CHECK(stub.delays_at_start == 0);
    CHECK(stub.mode_at_release == TWAI_MODE_LISTEN_ONLY && s_tx_block);

    reset();
    c.mode = CAN_PORT_MODE_LISTEN_ONLY;
    CHECK(twai_port_setup(&c) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    /* No exception: released, awake, then started. */
    CHECK_CALLS("pins install alerts standby_off start");
    CHECK(stub.start_awake_us > 47 && !s_tx_block);
}

/*
 * Normal to listen-only with frames held, the head in transmission (TS = 1)
 * and sent in the wait (the user's T17 ruling, 2026-11-28): still in normal
 * mode the queue is cleared and the head aborted, the wait ends when the
 * driver holds no frame and TBS reads 1, and the head counts as sent. Then
 * reset mode at once (T16's place), one more alert poll (T18), listen-only
 * with REC 128 read back (T15), and the frames removed handed back oldest
 * first and counted once (T17).
 */
static void case_switch_to_listen_only(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x10, 5);
    CHECK(s_count.tx_frames == 5);
    clear_log();

    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 3),      /* the switch's check */
        st(TWAI_STATE_RUNNING, 3),      /* the count: 3 held */
        st(TWAI_STATE_RUNNING, 1),      /* the wait: the head still held */
        st(TWAI_STATE_RUNNING, 0),      /* sent: no failure counted */
    };
    stub_status(4, seq);
    stub_twai_dev.status = ST_TS;       /* in transmission */
    stub.status_change_at = 1;          /* done at the first 10 us wait */
    stub.status_after = ST_TBS;
    stub.alerts = TWAI_ALERT_BUS_ERROR;     /* raised before the switch */
    stub.alerts_then = TWAI_ALERT_TX_SUCCESS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);

    CHECK_CALLS("status status clear_tx read_alerts status status status read_alerts "
                "read_alerts HOOK HOOK");
    CHECK(stub_twai_dev.abort_cmds == 1);
    CHECK(stub_twai_dev.status_at_enter == ST_TBS);   /* the buffer empty */
    CHECK(stub_twai_dev.delays_at_enter == 1);
    twai_port_switch_report_t r = last();
    CHECK(r.seq == 1 && r.to_mode == CAN_PORT_MODE_LISTEN_ONLY && r.result == ESP_OK);
    CHECK(r.status_at_reset == ST_TBS && r.buf_at_reset == TWAI_PORT_BUF_EMPTY);
    CHECK(r.head_sent && !r.head_aborted && !r.reinstalled);
    CHECK(r.abort_wait_us == SWITCH_ABORT_WAIT_STEP_US);
    CHECK(!r.abort_timed_out && !r.driver_tx_stuck);
    CHECK(r.held == 2);
    CHECK(r.rec_written == 128 && r.rec_read_back == 128);
    CHECK(s_seen == 2);
    CHECK(s_seen_id[0] == 0x13 && s_seen_id[1] == 0x14);
    CHECK(s_seen_tag[0] == 0x113 && s_seen_tag[1] == 0x114);
    CHECK(s_count.tx_discarded_switch == 2 && s_count.tx_failed == 0);
    CHECK(s_tx_failed_skip == 0 && s_count.switch_fallbacks == 0);
    CHECK(stub_twai_dev.mode == TWAI_MODE_LISTEN_ONLY && stub_twai_dev.mode_set_in_reset);
    CHECK(stub_twai_dev.rec_set_in_reset && !stub_twai_dev.reset_mode);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);

    /* The bus error and the head's success the switch's polls took reach
     * the project's poll, once. */
    clear_log();
    CHECK(twai_port_poll_alerts() == (TWAI_PORT_EV_BUS_ERROR | TWAI_PORT_EV_TX_SUCCESS));
    CHECK(twai_port_poll_alerts() == 0);
    CHECK(!twai_port_take_tx_failed());
}

/* The status reads of a wait that runs out: one at each step from 0 to the
 * 1 ms bound, both included. */
#define WAIT_READS ((int)(SWITCH_ABORT_WAIT_MAX_US / SWITCH_ABORT_WAIT_STEP_US) + 1)

/* The head frame awaiting: removed by the abort, which the driver reports
 * as a success with no failure counted (the abort sets TCS; the C3
 * measured this, 2026-09-27). It is counted once as removed, not as sent,
 * and the success event is not passed up; the interrupt is late by one
 * read. A later real failure still counts. */
static void case_switch_aborts_head(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x20, 2);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 1),      /* the interrupt not yet run */
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(4, seq);
    stub_twai_dev.status = 0;           /* awaiting: TBS 0, TS 0 */
    stub.status_change_at = 1;          /* freed by the abort */
    stub.status_after = ST_TBS;
    stub.alerts = 0;
    stub.alerts_then = TWAI_ALERT_TX_SUCCESS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK_CALLS("status status clear_tx read_alerts status status status read_alerts "
                "read_alerts HOOK HOOK");
    twai_port_switch_report_t r = last();
    CHECK(r.held == 2 && r.head_aborted && !r.head_sent);
    /* And the abort again at the first read, where the driver still holds
     * the frame and TS = 0 (the user's ruling, 2026-11-29); none at the
     * read that finds it gone. */
    CHECK(stub_twai_dev.abort_cmds == 2);
    CHECK(r.abort_wait_us == SWITCH_ABORT_WAIT_STEP_US && !r.abort_timed_out);
    CHECK(!r.driver_tx_stuck);
    CHECK(s_seen == 2 && s_seen_id[0] == 0x20 && s_seen_id[1] == 0x21);
    CHECK(s_count.tx_discarded_switch == 2 && s_count.tx_failed == 0);
    CHECK(s_tx_failed_skip == 0);
    CHECK(!twai_port_take_tx_failed());
    CHECK((twai_port_poll_alerts() & TWAI_PORT_EV_TX_SUCCESS) == 0);

    /* A later failure the driver counts is a real one. */
    twai_status_info_t later = st(TWAI_STATE_RUNNING, 0);
    later.tx_failed_count = 1;
    stub_status(1, &later);
    can_port_status_t s;
    CHECK(twai_port_status(&s) == ESP_OK && s.tx_failed == 1);
}

/* The head in transmission, its last attempt failing in the wait (nobody
 * acknowledges): the driver counts a bus error and, the abort having set
 * TCS, reports a success. It is counted as removed and handed back; the bus
 * error is passed up, the success is not. Then the same with the driver
 * counting a failure instead: removed too, the failure counted once. */
static void case_switch_head_attempt_fails(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x64, 2);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(4, seq);
    stub.status[3].bus_error_count = 1;
    stub_twai_dev.status = ST_TS;
    stub.status_change_at = 1;
    stub.status_after = ST_TBS;
    stub.alerts_then = TWAI_ALERT_BUS_ERROR | TWAI_ALERT_TX_SUCCESS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.head_aborted && !r.head_sent && r.held == 2);
    CHECK(s_seen == 2 && s_seen_id[0] == 0x64);
    CHECK(s_count.bus_errors == 1 && s_count.tx_failed == 0 && s_tx_failed_skip == 0);
    CHECK(twai_port_poll_alerts() == TWAI_PORT_EV_BUS_ERROR);

    reset();
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x68, 1);
    clear_log();
    const twai_status_info_t seq2[] = {
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(3, seq2);
    stub.status[2].tx_failed_count = 1;
    stub_twai_dev.status = ST_TS;
    stub.status_change_at = 1;
    stub.status_after = ST_TBS;
    stub.alerts_then = TWAI_ALERT_TX_FAILED;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    r = last();
    CHECK(r.head_aborted && !r.head_sent && r.held == 1 && s_seen == 1);
    CHECK(s_count.tx_failed == 0 && s_tx_failed_skip == 0);
    CHECK(!twai_port_take_tx_failed());
}

/* The head in transmission (in arbitration) losing arbitration in the wait,
 * then aborted out and reported as a success (T19 run bench_probe_35b59913,
 * phase contend: "in arbitration, lost, then aborted out"). With no failure
 * and no bus error counted, the lost arbitration alone makes it removed: it
 * is handed back and counted once, the lost arbitration is counted, and the
 * success is not passed up. */
static void case_switch_head_arb_lost(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x6C, 2);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(4, seq);
    stub.status[3].arb_lost_count = 1;
    stub_twai_dev.status = ST_TS;
    stub.status_change_at = 1;
    stub.status_after = ST_TBS;
    stub.alerts_then = TWAI_ALERT_ARB_LOST | TWAI_ALERT_TX_SUCCESS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.head_aborted && !r.head_sent && r.held == 2 && !r.abort_timed_out);
    CHECK(s_seen == 2 && s_seen_id[0] == 0x6C && s_seen_id[1] == 0x6D);
    CHECK(s_count.tx_discarded_switch == 2 && s_count.tx_failed == 0);
    CHECK(s_count.arb_lost == 1 && s_count.bus_errors == 0);
    CHECK(s_tx_failed_skip == 0);
    CHECK((twai_port_poll_alerts() & TWAI_PORT_EV_TX_SUCCESS) == 0);
}

/* The head in transmission, its last attempt unacknowledged, with no bus
 * error and no failure counted (T19 run bench_t19_f5e2b589 on the S3,
 * switchloop-noack: the driver counted 1 bus error over 20 such switches,
 * while TEC rose by 8 at each): the abort set TCS, so the driver reports a
 * success. Only TEC shows the attempt failed: it rose, where a success
 * lowers it by 1 or leaves it at 0. Removed: handed back, counted once.
 * Then the same error-passive, where an unacknowledged attempt leaves TEC
 * as it was (ISO 11898-1's exception): removed too. Then a success, TEC
 * falling by 1: sent. */
static void unacked_switch(uint32_t first, uint32_t tec_before, uint32_t tec_after)
{
    reset();
    up(CAN_PORT_MODE_NORMAL);
    send_ids(first, 2);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 2),      /* the count */
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),      /* gone: no failure, no bus error */
    };
    stub_status(4, seq);
    stub.status[0].tx_error_counter = tec_before;
    stub.status[1].tx_error_counter = tec_before;
    stub.status[2].tx_error_counter = tec_before;
    stub.status[3].tx_error_counter = tec_after;
    stub_twai_dev.status = ST_TS;
    stub.status_change_at = 1;
    stub.status_after = ST_TBS;
    stub.alerts_then = TWAI_ALERT_TX_SUCCESS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
}

static void case_switch_head_unacked(void)
{
    unacked_switch(0x70, 8, 16);
    twai_port_switch_report_t r = last();
    CHECK(r.head_aborted && !r.head_sent && r.held == 2 && !r.abort_timed_out);
    CHECK(s_seen == 2 && s_seen_id[0] == 0x70 && s_seen_id[1] == 0x71);
    CHECK(s_count.tx_discarded_switch == 2 && s_count.tx_failed == 0);
    CHECK(s_count.bus_errors == 0 && s_tx_failed_skip == 0);
    CHECK((twai_port_poll_alerts() & TWAI_PORT_EV_TX_SUCCESS) == 0);

    unacked_switch(0x74, 128, 128);     /* error-passive: TEC unchanged */
    r = last();
    CHECK(r.head_aborted && !r.head_sent && r.held == 2);
    CHECK(s_seen == 2 && s_count.tx_discarded_switch == 2);

    unacked_switch(0x78, 9, 8);         /* a success: TEC falls by 1 */
    r = last();
    CHECK(r.head_sent && !r.head_aborted && r.held == 1);
    CHECK(s_seen == 1 && s_seen_id[0] == 0x79 && s_count.tx_discarded_switch == 1);
}

/*
 * THE ABORT AGAIN (the user's ruling, 2026-11-29; gen-inhibit spec 5.2 item
 * 4's loop). The first abort meets the head in transmission (TS = 1) and has
 * no effect, as 6 of 78 did in T19 run bench_probe_35b59913's phase contend.
 * The frame loses arbitration and waits for the bus again (TS = 0, TBS = 0).
 * The read with TS = 1 issues no abort; the read with TS = 0 issues it
 * again, which removes the frame (phase retry). So the buffer empties within
 * the bound and no fallback runs. The driver's count follows the buffer.
 */
static bool s_ra_freed;

HELPER bool reabort_status(twai_status_info_t *out)
{
    memset(out, 0, sizeof(*out));
    out->state = TWAI_STATE_RUNNING;
    out->msgs_to_tx = s_ra_freed ? 0u : 1u;
    out->arb_lost_count = (stub_delays >= 1) ? 1u : 0u;  /* lost in the wait */
    return true;
}

HELPER void reabort_on_abort(void)
{
    if (stub_twai_dev.status & (ST_TS | ST_TBS))
    {
        return;                         /* TS = 1: no effect */
    }
    stub_twai_dev.status = ST_TBS;      /* awaiting: removed */
    s_ra_freed = true;
    stub.alerts |= TWAI_ALERT_TX_SUCCESS;
}

static void case_switch_reabort_frees(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x7A, 1);
    clear_log();
    s_ra_freed = false;
    stub.on_status = reabort_status;
    stub_twai_dev.on_abort = reabort_on_abort;
    stub_twai_dev.status = ST_TS;       /* in transmission at the abort */
    stub.status_change_at = 1;          /* then lost arbitration: awaiting */
    stub.status_after = 0;
    stub.alerts = TWAI_ALERT_ARB_LOST;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    /* The first abort (no effect), none at the read with TS = 1, the abort
     * again at the read with TS = 0, none once the driver holds nothing. */
    CHECK(stub_twai_dev.abort_cmds == 2 && s_ra_freed);
    CHECK(!r.abort_timed_out && !r.reinstalled && !r.driver_tx_stuck);
    CHECK(r.abort_wait_us == 2 * SWITCH_ABORT_WAIT_STEP_US);
    CHECK(r.head_aborted && !r.head_sent && r.held == 1);
    CHECK(s_seen == 1 && s_seen_id[0] == 0x7A);
    CHECK(s_count.tx_discarded_switch == 1 && s_count.tx_failed == 0);
    CHECK(s_count.switch_fallbacks == 0 && stub_count("stop") == 0);
    CHECK(stub_twai_dev.enter_reset_cmds == 1 && r.status_at_reset == ST_TBS);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK((twai_port_poll_alerts() & TWAI_PORT_EV_TX_SUCCESS) == 0);
}

/* The wait ends only when TBS reads 1 as well (the user's T17 ruling,
 * 2026-11-28): the driver's count is 0 at the first read, but the buffer
 * reads empty only after the second 10 us wait, and reset mode comes after
 * that. */
static void case_switch_waits_for_tbs(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x5C, 1);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(3, seq);
    stub.status[2].tx_failed_count = 1;
    stub_twai_dev.status = 0;
    stub.status_change_at = 2;
    stub.status_after = ST_TBS;
    stub.alerts_then = TWAI_ALERT_TX_FAILED;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.abort_wait_us == 2 * SWITCH_ABORT_WAIT_STEP_US && !r.abort_timed_out);
    CHECK(stub_twai_dev.delays_at_enter == 2);
    CHECK(r.status_at_reset == ST_TBS && r.head_aborted && r.held == 1);
}

/* A transmit failure held from before the switch survives it. */
static void case_switch_keeps_earlier_failure(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x30, 1);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(3, seq);
    stub.status[2].tx_failed_count = 1;
    stub_twai_dev.status = ST_TBS;              /* freed by the abort at once */
    stub.alerts = TWAI_ALERT_TX_FAILED;         /* a real one, before */
    stub.alerts_then = TWAI_ALERT_TX_FAILED;    /* the abort's */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(last().head_aborted);
    CHECK(twai_port_take_tx_failed());
    CHECK((twai_port_poll_alerts() & TWAI_PORT_EV_TX_FAILED) != 0);
}

/*
 * The fallback's driver: before the stop it holds the head and counts no
 * failure; at the read after the stop the head's failure has come, late;
 * from the new install on it holds nothing. The count of driver resets (the
 * stub's install, start and stop) tells which.
 */
static int s_resets;

HELPER void count_reset(void)
{
    s_resets++;
}

HELPER bool late_failure_status(twai_status_info_t *out)
{
    memset(out, 0, sizeof(*out));
    out->state = TWAI_STATE_RUNNING;
    out->msgs_to_tx = (s_resets == 0) ? 1u : 0u;
    out->tx_failed_count = (s_resets == 1) ? 1u : 0u;
    return true;
}

/*
 * THE FALLBACK (the user's T17 ruling, 2026-11-28). The driver never lets
 * the head go and the buffer reads empty (the lost frame of T19 run
 * bench_t19_78e019b8): reported, the wait bounded at 1 ms, then T4's
 * teardown and an install in normal mode, which switches to listen-only
 * again with nothing held, before the transceiver leaves standby. The head
 * is counted once, as a frame discarded at the switch: not as a teardown
 * discard, and not as the transmit failure the driver counts for it late.
 */
static void case_switch_driver_stuck(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x40, 1);
    clear_log();
    s_resets = 0;
    stub.on_status = late_failure_status;
    stub.on_driver_reset = count_reset;
    stub_twai_dev.status = ST_TBS;      /* released, with no interrupt */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.seq == 1 && r.result == ESP_OK);
    CHECK(r.held == 1 && !r.head_aborted && !r.head_sent);
    /* The abort, then again at every read of the wait: the driver holds a
     * frame and TS = 0 (TBS = 1) at each. */
    CHECK(stub_twai_dev.abort_cmds == 1 + WAIT_READS);
    CHECK(r.abort_timed_out && r.abort_wait_us == SWITCH_ABORT_WAIT_MAX_US);
    CHECK(r.driver_tx_stuck && r.reinstalled);
    CHECK(stub.delay_us_total == SWITCH_ABORT_WAIT_MAX_US);
    /* The wait's reads fill the call log, so the stop, the install and the
     * start are counted by the driver resets. */
    CHECK(s_resets == 3 && stub.g.mode == TWAI_MODE_NORMAL);
    CHECK(s_count.bring_ups == 2 && s_installed);
    CHECK(stub.n_standby == 2 && stub.standby[0] && !stub.standby[1]);
    /* T4's exception: the port was set up in normal mode, and the fallback's
     * install starts in standby all the same, released once listen-only. */
    CHECK(stub.standby_at_start == 1);
    CHECK(stub.mode_at_release == TWAI_MODE_LISTEN_ONLY);
    CHECK(stub_twai_dev.enter_reset_cmds == 1);     /* the install's switch */
    CHECK(stub_twai_dev.mode == TWAI_MODE_LISTEN_ONLY && stub_twai_dev.rec == 128);
    CHECK(r.rec_written == 128 && r.rec_read_back == 128);
    CHECK(r.status_at_reset == ST_TBS);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY && s_tx_block);
    CHECK(s_seen == 1 && s_seen_id[0] == 0x40 && s_seen_tag[0] == 0x140);
    CHECK(s_count.tx_discarded_switch == 1 && s_count.tx_discarded_teardown == 0);
    CHECK(s_count.tx_failed == 0 && s_tx_failed_skip == 0);
    can_port_status_t s;
    CHECK(twai_port_status(&s) == ESP_OK && s.switch_fallbacks == 1);   /* T7 */
#if TWAI_PORT_FORCE_FALLBACK
    CHECK(twai_port_forced_fallbacks() == 0);   /* T20: a real one, apart */
#endif
}

/* The fallback's teardown refused (here its stop): the switch is not made.
 * The controller stays in normal mode with sends taken, and the driver
 * keeps the head, which it goes on counting, so only the queue's frames are
 * counted and handed back. */
static void case_switch_fallback_refused(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x70, 3);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 3),
        st(TWAI_STATE_RUNNING, 3),
        st(TWAI_STATE_RUNNING, 1),      /* never let go */
    };
    stub_status(3, seq);
    stub_twai_dev.status = ST_TS;
    stub.stop_ret = ESP_FAIL;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_FAIL);
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_FAIL && r.reinstalled && r.abort_timed_out);
    CHECK(!r.driver_tx_stuck);
    CHECK(r.held == 2 && s_count.tx_discarded_switch == 2);
    CHECK(s_seen == 2 && s_seen_id[0] == 0x71 && s_seen_id[1] == 0x72);
    CHECK(stub_twai_dev.enter_reset_cmds == 0 && stub_count("uninstall") == 0);
    CHECK(s_installed && twai_port_mode() == CAN_PORT_MODE_NORMAL && !s_tx_block);
    CHECK(s_tx_failed_skip == 0 && s_count.tx_discarded_teardown == 0);
    CHECK(stub.n_standby == 2 && stub.standby[0] && !stub.standby[1]);
    CHECK(s_count.switch_fallbacks == 1);   /* the fallback ran, refused */
}

/* An install's own switch nests no fallback: if the buffer does not empty,
 * ESP_ERR_TIMEOUT, nothing torn down, no reset mode, only the queue's
 * frames counted. (After an install nothing has been sent, so it holds
 * none; the case calls the switch directly.) */
static void case_switch_no_nested_fallback(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x78, 2);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 1),
    };
    stub_status(3, seq);
    stub_twai_dev.status = ST_TS;
    CHECK(kept_switch(CAN_PORT_MODE_LISTEN_ONLY, false) == ESP_ERR_TIMEOUT);
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_ERR_TIMEOUT && !r.reinstalled && r.abort_timed_out);
    CHECK(r.held == 1 && s_seen == 1 && s_seen_id[0] == 0x79);
    CHECK(stub_count("stop") == 0 && stub_twai_dev.enter_reset_cmds == 0);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL && !s_tx_block);
    CHECK(s_tx_failed_skip == 0 && s_count.switch_fallbacks == 0);
}

/*
 * THE DRIVER MODEL, for the case below only, through the stub's hooks (the
 * stub stays stateless). It keeps what ESP-IDF v5.4.2 keeps for the frames
 * to send: the driver's count (twai.c tx_msg_count, read as msgs_to_tx) and
 * the HAL's buffer-occupied flag, which only a transmit interrupt clears
 * (twai_hal_iram.c:66-71; the errata option that also clears it on other
 * interrupts is not set on the S3).
 * - A send with the count 0 writes the frame to the buffer: the flag is set
 *   and the status reads m_sent_status. Every send adds 1.
 * - Clearing the transmit queue sets the count to 1 if the flag is set,
 *   else 0 (twai.c:886).
 * - Reset mode entered with TBS = 0 and TS = 1 drops the frame: TBS reads 1
 *   and no interrupt comes (T19 run bench_t19_78e019b8).
 * - An abort with TBS = 0 frees the buffer at once, for the attempt's end,
 *   and the transmit interrupt runs: the flag is cleared and the count goes
 *   down 1. The abort sets TCS (v5.4.2 twai_ll.h:261-262), so the driver
 *   reports a success and counts no failure (twai.c:183-187), as the C3
 *   measured for a frame awaiting; with frames left the next is written.
 *   With TS = 1 the ending attempt, which no node acknowledges here, raises
 *   a bus error.
 * - An install, a start or a stop sets the count to 0 and clears the flag.
 */
static int m_count, m_written;
static bool m_occupied;
static uint32_t m_tx_failed, m_bus_errors, m_sent_status;

HELPER void m_write(void)
{
    m_occupied = true;
    m_written++;
    stub_twai_dev.status = m_sent_status;
}

HELPER void m_on_transmit(void)
{
    if (m_count == 0)
    {
        m_write();
    }
    m_count++;
}

HELPER void m_on_clear_tx(void)
{
    m_count = m_occupied ? 1 : 0;
}

HELPER bool m_on_status(twai_status_info_t *out)
{
    memset(out, 0, sizeof(*out));
    out->state = TWAI_STATE_RUNNING;
    out->msgs_to_tx = (uint32_t)m_count;
    out->tx_failed_count = m_tx_failed;
    out->bus_error_count = m_bus_errors;
    return true;
}

HELPER void m_on_driver_reset(void)
{
    m_count = 0;
    m_occupied = false;
    stub_twai_dev.status = ST_TBS;
}

HELPER void m_on_enter_reset(void)
{
    const uint32_t s = stub_twai_dev.status;
    if (!(s & ST_TBS) && (s & ST_TS))
    {
        stub_twai_dev.status = ST_TBS;
    }
}

HELPER void m_on_abort(void)
{
    if (stub_twai_dev.status & ST_TBS)
    {
        return;
    }
    const bool transmitting = (stub_twai_dev.status & ST_TS) != 0;
    stub_twai_dev.status = ST_TBS;
    if (m_occupied)
    {
        m_occupied = false;
        m_count--;
        if (transmitting)
        {
            m_bus_errors++;
            stub.alerts |= TWAI_ALERT_BUS_ERROR;
        }
        stub.alerts |= TWAI_ALERT_TX_SUCCESS;
        if (m_count > 0)
        {
            m_write();
        }
    }
}

/* Turn the model on: the buffer free, nothing held; a written frame then
 * reads `sent_status`. reset() turns it off (stub_reset() clears the hooks). */
HELPER void model_on(uint32_t sent_status)
{
    m_sent_status = sent_status;
    m_on_driver_reset();
    m_tx_failed = 0;
    m_bus_errors = 0;
    m_written = 0;
    stub.on_transmit = m_on_transmit;
    stub.on_clear_tx = m_on_clear_tx;
    stub.on_status = m_on_status;
    stub.on_driver_reset = m_on_driver_reset;
    stub_twai_dev.on_enter_reset = m_on_enter_reset;
    stub_twai_dev.on_abort = m_on_abort;
}

/*
 * T17 on the driver model (above), from T19 run bench_t19_78e019b8: on a
 * bus where no node acknowledges, the head frame is in transmission (TS = 1)
 * when the switch comes. Reset mode entered then drops it with no transmit
 * interrupt, so ESP-IDF v5.4.2's driver keeps counting it: a later send
 * waits behind it, and a later switch counts it again. Whatever the fix,
 * after the switch the driver holds no frame, each frame is counted once
 * and not also as a transmit failure, a second switch counts none, and a
 * send in normal mode goes to the buffer.
 */
static void case_switch_head_in_transmission(void)
{
    up(CAN_PORT_MODE_NORMAL);
    model_on(ST_TS);
    send_ids(0x50, 3);
    CHECK(m_count == 3 && m_written == 1);
    clear_log();

    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(m_count == 0);                    /* the driver holds no frame */
    CHECK(!r.driver_tx_stuck && !r.abort_timed_out && !r.reinstalled);
    CHECK(r.head_aborted && !r.head_sent && stub_twai_dev.abort_cmds == 1);
    CHECK(r.buf_at_reset == TWAI_PORT_BUF_EMPTY);
    CHECK(r.held == 3 && s_count.tx_discarded_switch == 3);
    CHECK(s_seen == 3 && s_seen_id[0] == 0x50 && s_seen_id[1] == 0x51
          && s_seen_id[2] == 0x52);
    can_port_status_t s;
    CHECK(twai_port_status(&s) == ESP_OK && s.tx_failed == 0);
    /* The abort's success report is not passed up; the attempt's bus error
     * is. */
    CHECK(twai_port_poll_alerts() == TWAI_PORT_EV_BUS_ERROR);

    /* Back to normal and to listen-only again, with nothing sent. */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    r = last();
    CHECK(r.held == 0 && s_count.tx_discarded_switch == 3 && s_seen == 3);

    /* In normal mode a send goes to the buffer, not behind a lost frame. */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    const int written = m_written;
    send_ids(0x60, 1);
    CHECK(m_written == written + 1 && m_count == 1);
}

/* The abort issued, but the buffer never frees and the driver never counts
 * a failure: the wait is bounded, the fallback runs, and the failure the
 * driver never counted is not taken off a later real one. */
static void case_switch_abort_never_seen(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x48, 1);
    clear_log();
    const twai_status_info_t seq[] = { st(TWAI_STATE_RUNNING, 1) };
    stub_status(1, seq);
    stub_twai_dev.status = 0;           /* awaiting, and stays so */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(stub_twai_dev.abort_cmds == 1 + WAIT_READS);  /* again at each read */
    CHECK(!r.head_aborted && r.abort_timed_out && !r.driver_tx_stuck);
    CHECK(r.reinstalled && r.held == 1 && s_count.tx_discarded_switch == 1);
    CHECK(s_tx_failed_skip == 0);
    twai_status_info_t later = st(TWAI_STATE_RUNNING, 1);
    later.tx_failed_count = 1;
    stub_status(1, &later);
    can_port_status_t s;
    CHECK(twai_port_status(&s) == ESP_OK && s.tx_failed == 1);
}

/* The abort wait is elapsed time from esp_timer, not the sum of its 10 us
 * steps: 90 us pass outside the waits at each clock read (an interrupt or
 * another task between steps), and both the report and the 1 ms bound count
 * them. Read just after each status read, from just after the abort. */
static void case_switch_abort_wait_elapsed(void)
{
    /* Never let go: the bound is reached after 11 reads, 1090 us elapsed,
     * with only 10 waits (100 us) made. The clock reads at i-th status read:
     * 100 i - 10 us from the abort. */
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x50, 1);
    clear_log();
    const twai_status_info_t stuck[] = { st(TWAI_STATE_RUNNING, 1) };
    stub_status(1, stuck);
    stub_twai_dev.status = ST_TBS;
    stub.timer_per_read_us = 90;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.abort_timed_out && r.driver_tx_stuck && r.reinstalled);
    CHECK(r.abort_wait_us == 1090);
    CHECK(stub.delay_us_total == 100);
    CHECK(stub.timer_reads == 12);      /* t0, then one per status read */
}

/* As above, let go at the second read in the wait: 190 us, one 10 us wait. */
static void case_switch_abort_wait_elapsed_freed(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x58, 2);
    clear_log();
    const twai_status_info_t freed[] = {
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 2),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(4, freed);
    stub.status[3].tx_failed_count = 1;
    stub_twai_dev.status = 0;
    stub.status_change_at = 1;
    stub.status_after = ST_TBS;
    stub.alerts_then = TWAI_ALERT_TX_FAILED;
    stub.timer_per_read_us = 90;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    const twai_port_switch_report_t r = last();
    CHECK(r.head_aborted && !r.abort_timed_out && !r.driver_tx_stuck);
    CHECK(r.abort_wait_us == 190);
    CHECK(stub.delay_us_total == SWITCH_ABORT_WAIT_STEP_US);
    CHECK(stub.timer_reads == 3);
}

/* Back to normal: reset mode, normal, REC 0 read back, sends taken again. */
static void case_switch_to_normal(void)
{
    up(CAN_PORT_MODE_LISTEN_ONLY);
    stub_twai_dev.rec = 128;
    stub_twai_dev.tec = 0;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK_CALLS("status read_alerts");
    CHECK(stub_twai_dev.mode == TWAI_MODE_NORMAL && stub_twai_dev.mode_set_in_reset);
    CHECK(stub_twai_dev.rec == 0 && stub_twai_dev.rec_set_in_reset);
    CHECK(!stub_twai_dev.reset_mode);
    twai_port_switch_report_t r = last();
    CHECK(r.seq == 2 && r.to_mode == CAN_PORT_MODE_NORMAL && r.held == 0);
    CHECK(r.rec_written == 0 && r.rec_read_back == 0);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL);
    clear_log();
    send_ids(0x50, 1);
    CHECK_CALLS("transmit");
}

/* Not running: refused, nothing touched, the mode kept. */
static void case_switch_refused_bus_off(void)
{
    up(CAN_PORT_MODE_NORMAL);
    const twai_status_info_t seq[] = { st(TWAI_STATE_BUS_OFF, 4) };
    stub_status(1, seq);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK_CALLS("status");
    CHECK(stub_twai_dev.enter_reset_cmds == 0);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL && !s_tx_block);
    twai_port_switch_report_t r = last();
    CHECK(r.seq == 1 && r.result == ESP_ERR_INVALID_STATE);
    CHECK(r.refused_bus_off && !r.reinstalled);     /* T21, before the wait */
    CHECK(s_count.tx_discarded_switch == 0);
}

/* As up(), with the bus-off recovery given (T2). */
static void up_recovery(twai_port_recovery_t rec)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    c.kept_driver_switch = true;
    c.switch_discard = on_discard;
    c.mode = CAN_PORT_MODE_NORMAL;
    c.recovery = rec;
    CHECK(twai_port_setup(&c) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    clear_log();
}

/* T21, before the wait, with recovery auto too: refused, no fallback. */
static void case_t21_before_wait_auto(void)
{
    up_recovery(TWAI_PORT_RECOVERY_AUTO);
    send_ids(0x10, 2);
    clear_log();
    const twai_status_info_t seq[] = { st(TWAI_STATE_BUS_OFF, 2) };
    stub_status(1, seq);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK_CALLS("status");
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_ERR_INVALID_STATE && r.refused_bus_off && !r.reinstalled);
    CHECK(s_count.switch_fallbacks == 0 && s_count.bring_ups == 1);
}

/* T21, when the wait ends: running at the switch's start, then bus-off
 * through step 2. The driver never lets the head go (no transmit interrupt
 * at bus-off), so the wait runs out. With recovery never: refused, no
 * fallback, no teardown, no reset mode; the queue's frames removed and
 * handed back, the head kept by the driver, as for a refused fallback. */
static void case_t21_bus_off_when_wait_ends(void)
{
    up(CAN_PORT_MODE_NORMAL);       /* the defaults: recovery never */
    CHECK(s_cfg.recovery == TWAI_PORT_RECOVERY_NEVER);
    send_ids(0x20, 3);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 3),      /* the start: running */
        st(TWAI_STATE_BUS_OFF, 3),      /* step 2 and every read of the wait */
    };
    stub_status(2, seq);
    stub_twai_dev.status = ST_TS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    twai_port_switch_report_t r = last();
    CHECK(r.seq == 1 && r.result == ESP_ERR_INVALID_STATE);
    CHECK(r.refused_bus_off && !r.reinstalled && r.abort_timed_out);
    CHECK(r.abort_wait_us == SWITCH_ABORT_WAIT_MAX_US);
    CHECK(stub_count("uninstall") == 0 && stub_count("install") == 0);
    CHECK(stub_count("stop") == 0 && stub_count("start") == 0);
    CHECK(stub_count("recovery") == 0);
    CHECK(stub_twai_dev.enter_reset_cmds == 0 && stub.n_standby == 0);
    CHECK(s_installed && twai_port_mode() == CAN_PORT_MODE_NORMAL && !s_tx_block);
    CHECK(s_count.switch_fallbacks == 0 && s_count.bring_ups == 1);
    CHECK(r.held == 2 && s_count.tx_discarded_switch == 2);
    CHECK(s_seen == 2 && s_seen_id[0] == 0x21 && s_seen_id[1] == 0x22);
    CHECK(s_tx_failed_skip == 0 && s_count.tx_discarded_teardown == 0);
#if TWAI_PORT_FORCE_FALLBACK
    CHECK(twai_port_forced_fallbacks() == 0);
#endif
}

/* The same, with the bus lost in the wait: step 2's first read says running. */
static void case_t21_bus_off_in_a_wait_that_runs_out(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x20, 1);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_BUS_OFF, 1),
    };
    stub_status(4, seq);
    stub_twai_dev.status = ST_TS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    const twai_port_switch_report_t r = last();
    CHECK(r.abort_timed_out && r.refused_bus_off && !r.reinstalled);
    CHECK(s_count.switch_fallbacks == 0 && s_count.bring_ups == 1);
}

/* The same with recovery auto: T21 does not apply, and the wait that runs
 * out falls back as T14 says. */
static void case_t21_auto_still_falls_back(void)
{
    up_recovery(TWAI_PORT_RECOVERY_AUTO);
    send_ids(0x20, 3);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 3),
        st(TWAI_STATE_BUS_OFF, 3),
    };
    stub_status(2, seq);
    stub_twai_dev.status = ST_TS;
    (void)twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY);
    twai_port_switch_report_t r = last();
    CHECK(r.reinstalled && !r.refused_bus_off);
    CHECK(s_count.switch_fallbacks == 1);
}

/* T21 when the wait ends with the buffer emptied: the last read finds no
 * frame held and the buffer free, but the controller bus-off. With recovery
 * never: refused all the same, and no reset mode. */
static void case_t21_bus_off_buffer_emptied(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x30, 1);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 1),      /* the start */
        st(TWAI_STATE_RUNNING, 1),      /* step 2's count */
        st(TWAI_STATE_BUS_OFF, 0),      /* the wait's read: gone, bus-off */
    };
    stub_status(3, seq);
    stub_twai_dev.status = ST_TBS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_ERR_INVALID_STATE && r.refused_bus_off);
    CHECK(!r.reinstalled && !r.abort_timed_out);
    CHECK(stub_twai_dev.enter_reset_cmds == 0 && stub_count("uninstall") == 0);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL && !s_tx_block);
    CHECK(s_count.switch_fallbacks == 0);
}

/* T21 with nothing held, so no wait: step 2's one read finds the
 * controller bus-off. With recovery never: refused, no reset mode. With
 * recovery auto the switch goes on, as before T21. */
static void case_t21_bus_off_nothing_held(void)
{
    up(CAN_PORT_MODE_NORMAL);
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_BUS_OFF, 0),
    };
    stub_status(2, seq);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK_CALLS("status status clear_tx");
    twai_port_switch_report_t r = last();
    CHECK(r.refused_bus_off && r.held == 0 && !r.reinstalled);
    CHECK(stub_twai_dev.enter_reset_cmds == 0);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL && !s_tx_block);

    reset();
    up_recovery(TWAI_PORT_RECOVERY_AUTO);
    stub_status(2, seq);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(!last().refused_bus_off);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
}

/* A change to or from no-ACK self-test is still T4's teardown and install. */
static void case_no_ack_is_t4(void)
{
    up(CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_OK);
    CHECK(stub_count("uninstall") == 1 && stub_count("install") == 1);
    CHECK(stub.g.mode == TWAI_MODE_NO_ACK);
    clear_log();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(stub_count("uninstall") == 1 && stub_count("install") == 1);
    CHECK(stub.g.mode == TWAI_MODE_NORMAL && s_tx_block);
}

/* T15: on a kept-driver port the counters come from the registers. */
static void case_counters_from_registers(void)
{
    up(CAN_PORT_MODE_LISTEN_ONLY);
    twai_status_info_t x = st(TWAI_STATE_RUNNING, 0);
    x.tx_error_counter = 0;
    x.rx_error_counter = 0;
    stub_status(1, &x);
    stub_twai_dev.tec = 7;
    stub_twai_dev.rec = 130;
    can_port_status_t s;
    CHECK(twai_port_status(&s) == ESP_OK && s.tec == 7 && s.rec == 130);
}

/* The record of frames sent wraps: the newest are the ones handed back. */
static void case_ring_wraps(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x100, (int)TWAI_PORT_SWITCH_HELD_MAX + 5);
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 4),
        st(TWAI_STATE_RUNNING, 4),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(3, seq);
    stub_twai_dev.status = 0;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    const uint32_t newest = 0x100 + TWAI_PORT_SWITCH_HELD_MAX + 4;
    CHECK(s_seen == 4 && s_seen_id[0] == newest - 3 && s_seen_id[3] == newest);
}

/* T8 on the S3. */
static void case_s3_abort(void)
{
    stub_twai_dev.status = ST_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_EMPTY);
    stub_twai_dev.status = ST_TS;
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(stub_twai_dev.abort_cmds == 0);
    stub_twai_dev.status = 0;
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(stub_twai_dev.abort_cmds == 1);
    /* TS wins over TBS, as on the C3. */
    stub_twai_dev.status = ST_TBS | ST_TS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(stub_twai_dev.abort_cmds == 1);
}

/*
 * T17, THE BUFFER FREE BEFORE THE FRAME ENDS (Q201). The abort meets the head
 * as it starts: TBS = 1 at once and the driver holds nothing, with TS = 1 for
 * two more waits. Reset mode only after that, and no second abort. The head is
 * then counted by what the bus says of it: sent; not acknowledged (a bus error);
 * lost in arbitration.
 */
static void case_switch_early_free(void)
{
    for (int how = 0; how < 3; how++)
    {
        reset();
        up(CAN_PORT_MODE_NORMAL);
        send_ids(0x60, 1);
        clear_log();
        const twai_status_info_t seq[] = {
            st(TWAI_STATE_RUNNING, 1),
            st(TWAI_STATE_RUNNING, 1),
            st(TWAI_STATE_RUNNING, 0),
        };
        stub_status(3, seq);
        stub.status[2].bus_error_count = (how == 1) ? 1 : 0;
        stub.status[2].arb_lost_count = (how == 2) ? 1 : 0;
        stub_twai_dev.status = ST_TBS | ST_TS;
        stub.status_change_at = 2;
        stub.status_after = ST_TBS;
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
        const twai_port_switch_report_t r = last();
        CHECK(stub_twai_dev.status_at_enter == ST_TBS && stub_twai_dev.delays_at_enter == 2);
        CHECK(stub_twai_dev.abort_cmds == 1);
        CHECK(r.abort_wait_us == 2 * SWITCH_ABORT_WAIT_STEP_US && !r.abort_timed_out);
        CHECK(!r.reinstalled && !r.driver_tx_stuck);
        CHECK(r.head_sent == (how == 0) && r.head_aborted == (how != 0));
        CHECK(r.held == (how == 0 ? 0u : 1u));
        CHECK(s_count.tx_discarded_switch == (how == 0 ? 0u : 1u));
    }
}

/* T17 with nothing held (Q201): a frame that the project aborted is still going
 * out. The switch waits for its end, with no abort and nothing counted. */
static void case_switch_nothing_held_waits(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);      /* sent and gone: the driver holds nothing */
    clear_log();
    const twai_status_info_t seq[] = { st(TWAI_STATE_RUNNING, 0) };
    stub_status(1, seq);
    stub_twai_dev.status = ST_TBS | ST_TS;
    stub.status_change_at = 3;
    stub.status_after = ST_TBS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(stub_twai_dev.status_at_enter == ST_TBS && stub_twai_dev.delays_at_enter == 3);
    CHECK(stub_twai_dev.abort_cmds == 0 && stub_twai_dev.enter_reset_cmds == 1);
    CHECK(r.held == 0 && !r.head_sent && !r.head_aborted);
    CHECK(!r.abort_timed_out && !r.reinstalled);
    CHECK(r.abort_wait_us == 2 * SWITCH_ABORT_WAIT_STEP_US);    /* at the last look that said no */
    CHECK(s_seen == 0 && s_count.tx_discarded_switch == 0 && s_count.switch_fallbacks == 0);

    /* The buffer awaiting, or free with no frame: no wait. */
    static const uint32_t go[] = { ST_TBS, 0 };
    for (unsigned i = 0; i < 2; i++)
    {
        reset();
        up(CAN_PORT_MODE_NORMAL);
        send_ids(0x60, 1);
        clear_log();
        stub_status(1, seq);
        stub_twai_dev.status = go[i];
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
        CHECK(stub.delay_us_total == 0 && last().abort_wait_us == 0);
    }
}

/* It never ends: the bound, then the fallback, with nothing handed back. */
static void case_switch_nothing_held_runs_out(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);      /* sent and gone: the driver holds nothing */
    clear_log();
    s_resets = 0;
    stub.on_driver_reset = count_reset;
    const twai_status_info_t seq[] = { st(TWAI_STATE_RUNNING, 0) };
    stub_status(1, seq);
    stub_twai_dev.status = ST_TBS | ST_TS;
    /* The bus goes quiet with the new install's start. */
    stub.status_change_at = (int)(SWITCH_ABORT_WAIT_MAX_US / SWITCH_ABORT_WAIT_STEP_US) + 1;
    stub.status_after = ST_TBS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.abort_timed_out && r.abort_wait_us == SWITCH_ABORT_WAIT_MAX_US && r.reinstalled);
    CHECK(!r.driver_tx_stuck && r.held == 0 && stub_twai_dev.abort_cmds == 0);
    CHECK(s_resets == 3 && s_count.switch_fallbacks == 1);
    CHECK(s_seen == 0 && s_count.tx_discarded_switch == 0);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
}

/* T21: the bus lost in that wait refuses the switch, as in the other one. */
static void case_switch_nothing_held_bus_off(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);      /* sent and gone: the driver holds nothing */
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_BUS_OFF, 0),
    };
    stub_status(4, seq);
    stub_twai_dev.status = ST_TBS | ST_TS;
    stub.status_change_at = 2;
    stub.status_after = ST_TBS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK(last().refused_bus_off && !last().reinstalled);
    CHECK(stub_twai_dev.enter_reset_cmds == 0 && !s_tx_block);
}

/* The same when the wait runs out: no fallback, which would recover the bus. */
static void case_switch_nothing_held_bus_off_runs_out(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_BUS_OFF, 0),
    };
    stub_status(3, seq);
    stub_twai_dev.status = ST_TBS | ST_TS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK(last().abort_timed_out && last().refused_bus_off && !last().reinstalled);
}

/* And when the bus is lost between the status read and the buffer read that
 * ends the wait, in the same turn. */
static void case_switch_nothing_held_bus_off_at_the_end(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_RUNNING, 0),
        st(TWAI_STATE_BUS_OFF, 0),
    };
    stub_status(4, seq);
    stub_twai_dev.status = ST_TBS | ST_TS;
    stub_twai_dev.change_at_read = stub_twai_dev.status_reads + 2;
    stub_twai_dev.change_to = ST_TBS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK(last().refused_bus_off && !last().reinstalled);
    CHECK(stub_twai_dev.enter_reset_cmds == 0 && !s_tx_block);
}

/*
 * NO WAIT WITH NO FRAME SENT SINCE THE INSTALL (the interposer reviewer,
 * 2026-12-31). TS = 1 just after a start can mean "waiting for an idle bus", and
 * on a bus that is never idle it stays. An install in listen-only must still be
 * made, and so must the one that a fallback runs.
 */
static void case_switch_no_frame_no_wait(void)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    c.kept_driver_switch = true;
    c.mode = CAN_PORT_MODE_LISTEN_ONLY;
    CHECK(twai_port_setup(&c) == ESP_OK);
    stub_twai_dev.status = ST_TBS | ST_TS | ST_RS;
    CHECK(twai_port_install() == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_OK && !r.abort_timed_out && r.abort_wait_us == 0);
    CHECK(stub_twai_dev.mode == TWAI_MODE_LISTEN_ONLY);

    reset();
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(3, seq);
    stub_twai_dev.status = ST_TBS | ST_TS | ST_RS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    r = last();
    CHECK(r.result == ESP_OK && r.reinstalled && r.abort_timed_out);
    CHECK(s_count.switch_fallbacks == 1 && r.held == 1);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(stub_twai_dev.mode == TWAI_MODE_LISTEN_ONLY);
}

/*
 * THE LAST STATUS READ (the interposer reviewer, 2026-12-31). The driver holds no
 * frame, but the frame is still going out. It fails, or loses, or takes the
 * controller to bus-off between a turn's status read and its buffer read, so
 * only a status read after that buffer read shows it.
 */
static void case_switch_fails_at_the_end(void)
{
    for (int how = 0; how < 5; how++)
    {
        reset();
        up(CAN_PORT_MODE_NORMAL);
        send_ids(0x60, 1);
        clear_log();
        twai_status_info_t seq[] = {
            st(TWAI_STATE_RUNNING, 1),
            st(TWAI_STATE_RUNNING, 1),
            st(TWAI_STATE_RUNNING, 0),
            st(TWAI_STATE_RUNNING, 0),
        };
        if (how == 1) { seq[3].arb_lost_count = 1; }
        if (how == 2) { seq[3].bus_error_count = 1; }
        if (how == 3) { seq[3].tx_error_counter = 8; }
        if (how == 4) { seq[3].state = TWAI_STATE_BUS_OFF; }
        stub_status(4, seq);
        stub_twai_dev.status = ST_TBS | ST_TS;
        stub_twai_dev.change_at_read = stub_twai_dev.status_reads + 2;
        stub_twai_dev.change_to = ST_TBS;
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY)
              == (how == 4 ? ESP_ERR_INVALID_STATE : ESP_OK));
        const twai_port_switch_report_t r = last();
        CHECK(!r.abort_timed_out && !r.reinstalled);
        CHECK(r.refused_bus_off == (how == 4));
        if (how < 4)
        {
            CHECK(r.head_sent == (how == 0) && r.head_aborted == (how != 0));
            CHECK(r.held == (how == 0 ? 0u : 1u));
            CHECK(s_count.tx_discarded_switch == (how == 0 ? 0u : 1u));
        }
    }
}

/* A known limit: the abort's read says "awaiting", the frame starts before the
 * command and is sent. The port cannot tell, so it counts it as removed. */
static void case_switch_starts_at_the_command(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x60, 1);
    clear_log();
    const twai_status_info_t seq[] = {
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 1),
        st(TWAI_STATE_RUNNING, 0),
    };
    stub_status(3, seq);
    stub_twai_dev.status = 0;
    stub_twai_dev.change_at_read = stub_twai_dev.status_reads + 2;
    stub_twai_dev.change_to = ST_TBS | ST_TS;
    stub.status_change_at = 3;
    stub.status_after = ST_TBS;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    const twai_port_switch_report_t r = last();
    CHECK(stub_twai_dev.status_at_enter == ST_TBS && !r.abort_timed_out);
    CHECK(!r.head_sent && r.head_aborted && r.held == 1);
    CHECK(s_count.tx_discarded_switch == 1);
}

/* T12 on the S3: the other core stalled and not reset (the user's ruling,
 * 2026-12-01, replacing the reset of 2026-11-28), unless already stalled;
 * then the C3's steps, with the abort inline. No case of the stop resets a
 * core. */
static void case_s3_restart_stop(void)
{
    can_port_restart_report_t r;
    memset(&r, 0xA5, sizeof(r));        /* a stop that returns early leaves it */
    CHECK(twai_port_restart_stop(NULL) == ESP_ERR_INVALID_ARG);

    /* a NULL report: nothing done */
    CHECK(stub.stalls == 0 && stub.cpu_resets == 0);

    /* The other core stalled, first, even with the clock off, and not
     * reset. */
    stub.core_id = 1;
    stub.clk_en0 = 0;                   /* clock off: TWAI not touched */
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK_CALLS("cpu_stall");
    CHECK(stub.cpu_resets == 0);
    CHECK(stub.stalls == 1 && stub.stalled_core == 0);
    CHECK(!r.clock_on && !r.entered_reset && stub_twai_dev.enter_reset_cmds == 0);

    /* Already stalled (the panic handler's): not stalled again. Core 0's
     * code: C0 = 2 at bit 2, C1 = 0x21 at bit 26. */
    stub.rtc_options0 = 0x2u << 2;
    stub.rtc_sw_stall = 0x21u << 26;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(stub.stalls == 1 && stub.cpu_resets == 0);
    stub.rtc_sw_stall = 0x20u << 26;    /* half a code: not stalled */
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(stub.stalls == 2 && stub.stalled_core == 0);
    CHECK(stub.cpu_resets == 0);

    /* From core 0, core 1's fields. */
    stub.core_id = 0;
    stub.rtc_options0 = 0x2u << 0;
    stub.rtc_sw_stall = 0x21u << 20;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(stub.stalls == 2 && stub.cpu_resets == 0);
    stub.rtc_options0 = 0;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(stub.stalls == 3 && stub.stalled_core == 1);
    CHECK(stub.cpu_resets == 0);

    stub.clk_en0 = SYSTEM_TWAI_CLK_EN;
    stub.rst_en0 = SYSTEM_TWAI_RST;     /* held in reset: nothing touched */
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(r.held_in_reset && !r.entered_reset && stub_twai_dev.enter_reset_cmds == 0);

    stub.rst_en0 = 0;                   /* ours awaiting, another node's frame on */
    stub_twai_dev.status = ST_RS;
    stub_twai_dev.tec = 3;
    stub_twai_dev.rec = 9;
    stub.status_change_at = 5;
    stub.status_after = ST_TBS;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(r.clock_on && !r.held_in_reset && r.status_at_entry == ST_RS);
    CHECK(r.tec == 3 && r.rec == 9);
    CHECK(r.aborts == 5 && stub_twai_dev.abort_cmds == 5);  /* every poll */
    CHECK(r.wait_us == 10 && !r.timed_out);
    CHECK(r.entered_reset && stub_twai_dev.reset_mode);
    CHECK(r.status_at_reset == ST_TBS);

    stub_twai_dev.reset_mode = false;   /* never frees: the 1 ms bound */
    stub_twai_dev.status = ST_TS;
    stub.status_change_at = 0;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(r.timed_out && r.wait_us == RESTART_WAIT_MAX_US && r.entered_reset);
}

#if TWAI_PORT_S3_PROBE

/* T19's stall record (twai_port_ll.h): the fields read at entry, written
 * only after T12's steps. */
static uint32_t s_magic_at_reset;
static void look_at_reset(void)
{
    s_magic_at_reset = s_stall_rec.magic;
}

static void case_s3_stall_record(void)
{
    twai_port_s3_stall_record_t s;
    can_port_restart_report_t r;
    twai_port_ll_s3_stall_record_clear();
    CHECK(!twai_port_ll_s3_stall_record(&s));

    /* Running from core 1, core 0 not stalled: not yet written as reset
     * mode is entered, written after it, with the raw fields as read. */
    stub.core_id = 1;
    stub.clk_en0 = SYSTEM_TWAI_CLK_EN;
    stub.rtc_options0 = 0x1u << 2;
    stub.rtc_sw_stall = 0x5u << 26;
    stub_twai_dev.status = ST_TBS;
    stub_twai_dev.on_enter_reset = look_at_reset;
    s_magic_at_reset = 1;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(r.entered_reset && stub_twai_dev.enter_reset_cmds == 1);
    CHECK(s_magic_at_reset == 0);
    CHECK(twai_port_ll_s3_stall_record(&s));
    CHECK(s.magic == TWAI_PORT_S3_STALL_MAGIC && s.core == 1 && s.other == 0);
    CHECK(s.options0 == (0x1u << 2) && s.sw_cpu_stall == (0x5u << 26));
    CHECK(s.stalled_at_entry == 0 && s.stall_called == 1 && s.entered_reset == 1);
    CHECK(stub.stalls == 1 && stub.stalled_core == 0);

    /* Cleared: not read again. */
    twai_port_ll_s3_stall_record_clear();
    CHECK(!twai_port_ll_s3_stall_record(&s));

    /* From core 0, core 1 already stalled, clock off: written at that
     * return too, with no stall called and no reset mode. */
    stub.core_id = 0;
    stub.clk_en0 = 0;
    stub.rtc_options0 = 0x2u << 0;
    stub.rtc_sw_stall = 0x21u << 20;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(twai_port_ll_s3_stall_record(&s));
    CHECK(s.core == 0 && s.other == 1);
    CHECK(s.options0 == (0x2u << 0) && s.sw_cpu_stall == (0x21u << 20));
    CHECK(s.stalled_at_entry == 1 && s.stall_called == 0 && s.entered_reset == 0);
    CHECK(stub.stalls == 1);

    /* Held in reset: written at that return as well. */
    twai_port_ll_s3_stall_record_clear();
    stub.clk_en0 = SYSTEM_TWAI_CLK_EN;
    stub.rst_en0 = SYSTEM_TWAI_RST;
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(twai_port_ll_s3_stall_record(&s) && s.entered_reset == 0);

    /* A field changed after the write: the check refuses the record. */
    s_stall_rec.stall_called ^= 1u;
    CHECK(!twai_port_ll_s3_stall_record(&s));

    /* A NULL report: nothing done, nothing written. */
    twai_port_ll_s3_stall_record_clear();
    CHECK(twai_port_restart_stop(NULL) == ESP_ERR_INVALID_ARG);
    CHECK(!twai_port_ll_s3_stall_record(&s));
}

/* R20's mark for the measurement build (twai_port_ll.h). */
static void case_s3_probe_mark(void)
{
    CHECK(strstr(twai_port_s3_probe_build, "S3 probe build") != NULL);
}

#endif

#if TWAI_PORT_HOST_SWITCH
/* R20's mark for the host-only switch (twai_port_ll.h). */
static void case_host_switch_mark(void)
{
    CHECK(strstr(twai_port_host_switch_build, "host switch build") != NULL);
}
#endif

#if TWAI_PORT_FORCE_FALLBACK
/*
 * T20, THE FORCED FALLBACK (TWAI_PORT_FORCE_FALLBACK). The driver holds one
 * frame, the head, until the
 * first 10 us wait, and none after: a wait that is not forced ends at its
 * second read, with the head sent.
 */
HELPER bool head_sent_status(twai_status_info_t *out)
{
    memset(out, 0, sizeof(*out));
    out->state = TWAI_STATE_RUNNING;
    out->msgs_to_tx = (s_resets == 0 && stub.delay_us_total == 0) ? 1u : 0u;
    return true;
}

/* Armed, with the head held and sent in the wait: the abort and the
 * re-aborts run as always, the wait runs to its bound though the frame is
 * gone, and the real fallback follows: the teardown and the install in
 * normal mode that switches again, the head counted as held, as a wait that
 * ran out counts it. It is counted as forced, not in switch_fallbacks. */
static void case_force_held(void)
{
    up(CAN_PORT_MODE_NORMAL);
    send_ids(0x50, 1);
    clear_log();
    s_resets = 0;
    stub.on_status = head_sent_status;
    stub.on_driver_reset = count_reset;
    stub_twai_dev.status = ST_TBS;
    twai_port_force_fallback(1);
    CHECK(twai_port_force_left() == 1);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_OK && r.reinstalled && r.abort_timed_out);
    CHECK(r.abort_wait_us == SWITCH_ABORT_WAIT_MAX_US);
    CHECK(stub.delay_us_total == SWITCH_ABORT_WAIT_MAX_US);
    CHECK(!r.driver_tx_stuck && !r.head_sent && r.held == 1);
    CHECK(stub_twai_dev.abort_cmds == 1 + 1);   /* the abort, again at the
                                                 * one read with a frame */
    CHECK(s_resets == 3 && s_count.bring_ups == 2 && s_installed);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(s_seen == 1 && s_seen_id[0] == 0x50);
    CHECK(s_count.tx_discarded_switch == 1 && s_count.tx_discarded_teardown == 0);
    CHECK(s_count.switch_fallbacks == 0 && twai_port_forced_fallbacks() == 1);
    CHECK(twai_port_force_left() == 0 && !s_force_now);

    /* The arming used up: the next switch to listen-only is not forced. */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    send_ids(0x58, 1);
    s_resets = 0;
    stub.delay_us_total = 0;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    r = last();
    CHECK(!r.reinstalled && !r.abort_timed_out && r.head_sent);
    CHECK(r.abort_wait_us == SWITCH_ABORT_WAIT_STEP_US);
    CHECK(s_count.switch_fallbacks == 0 && twai_port_forced_fallbacks() == 1);
}

/* Armed, with nothing held: no abort and no wait, then the real fallback. */
static void case_force_nothing_held(void)
{
    up(CAN_PORT_MODE_NORMAL);
    s_resets = 0;
    stub.on_status = head_sent_status;  /* holds 1 only before a wait... */
    stub.delay_us_total = 1;            /* ...so here none at all */
    stub.on_driver_reset = count_reset;
    twai_port_force_fallback(1);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_switch_report_t r = last();
    CHECK(r.result == ESP_OK && r.reinstalled && !r.abort_timed_out);
    CHECK(r.held == 0 && !r.head_sent && !r.head_aborted && s_seen == 0);
    CHECK(stub_twai_dev.abort_cmds == 0);
    CHECK(r.abort_wait_us == 0 && stub.delay_us_total == 1);
    CHECK(s_resets == 3 && s_installed);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(s_count.switch_fallbacks == 0 && twai_port_forced_fallbacks() == 1);
    CHECK(twai_port_force_left() == 0 && !s_force_now);
}

/* Armings: n switches forced, then none; 0 disarms; an install's own switch
 * (to listen-only, may_reinstall false) takes none. */
static void case_force_armings(void)
{
    twai_port_force_fallback(1);
    up(CAN_PORT_MODE_LISTEN_ONLY);      /* the install's own switch */
    CHECK(last().seq == 1 && !last().reinstalled);
    CHECK(twai_port_force_left() == 1 && twai_port_forced_fallbacks() == 0);
    twai_port_force_fallback(0);
    CHECK(twai_port_force_left() == 0);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);

    twai_port_force_fallback(2);
    for (int i = 0; i < 3; i++)
    {
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
        CHECK(last().reinstalled == (i < 2));
        CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    }
    CHECK(twai_port_forced_fallbacks() == 2 && s_count.switch_fallbacks == 0);
    CHECK(twai_port_force_left() == 0);

    /* A switch to normal takes no arming. */
    twai_port_force_fallback(1);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_force_left() == 1);
    /* A switch refused before step 2 (bus-off) takes none. */
    const twai_status_info_t off[] = { st(TWAI_STATE_BUS_OFF, 0) };
    stub_status(1, off);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK(twai_port_force_left() == 1);
}

static void case_force_mark(void)
{
    CHECK(strstr(twai_port_force_fallback_build, "forced fallback build") != NULL);
}
#endif

/* ------------------------------------------------ T22, the CAN core -- */

static int s_t22_hooks;

HELPER void t22_install_hook(void *ctx, twai_port_filter_t *f)
{
    (void)ctx;
    (void)f;
    s_t22_hooks++;
}

HELPER void t22_pre_teardown(void *ctx)
{
    (void)ctx;
    s_t22_hooks++;
}

/* Set up with `core` named, abort chosen for a failed install, and both
 * hooks. The stub's task is pinned to core 0 until the case says otherwise. */
HELPER void t22_setup(int core, bool kept)
{
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    CHECK(c.install_core == TWAI_PORT_CORE_ANY);
    c.install_core = core;
    c.kept_driver_switch = kept;
    c.install_hook = t22_install_hook;
    c.pre_teardown = t22_pre_teardown;
    CHECK(twai_port_setup(&c) == ESP_OK);   /* the setup: not checked */
    CHECK(stub.task_core_reads == 0);
}

/* The same, then installed from the core named; the logs cleared. */
HELPER void t22_up(int core, bool kept)
{
    t22_setup(core, kept);
    stub.task_core = core;
    CHECK(twai_port_install() == ESP_OK);
    clear_log();
    s_t22_hooks = 0;
}

#if portNUM_PROCESSORS > 1

/* Every record a refusal must leave as it was. */
typedef struct {
    can_port_mode_t mode;
    twai_timing_config_t timing;
    twai_port_filter_t filter;
    twai_port_step_t step;
    twai_port_switch_report_t sw;
    can_port_status_t count;
    bool installed, tx_block;
    uint32_t gen;
} t22_records_t;

static t22_records_t t22_records(void)
{
    t22_records_t r;
    memset(&r, 0, sizeof(r));
    r.mode = s_mode;
    r.timing = s_timing;
    r.filter = s_filter;
    r.step = s_last_step;
    memcpy(&r.sw, &s_switch, sizeof(r.sw));
    memcpy(&r.count, &s_count, sizeof(r.count));
    r.installed = s_installed;
    r.tx_block = s_tx_block;
    r.gen = s_gen;
    return r;
}

/* `call` is refused: its own error, no hook, no driver or board call, no
 * abort, no register touched, and every record as it was. */
#define CHECK_REFUSED(call) do { \
    clear_log(); \
    s_t22_hooks = 0; \
    const t22_records_t before = t22_records(); \
    const twai_dev_t dev = stub_twai_dev; \
    CHECK((call) == TWAI_PORT_ERR_WRONG_CORE); \
    const t22_records_t after = t22_records(); \
    CHECK_CALLS(""); \
    CHECK(s_t22_hooks == 0); \
    CHECK(memcmp(&before, &after, sizeof(before)) == 0); \
    CHECK(memcmp(&dev, &stub_twai_dev, sizeof(dev)) == 0); \
} while (0)

/* The callers that are refused on a port that names core 1: pinned to the
 * other core, and not pinned at all. */
static const int s_t22_wrong[] = { 0, tskNO_AFFINITY };
#define T22_WRONG   (sizeof(s_t22_wrong) / sizeof(s_t22_wrong[0]))

static void case_t22_install(void)
{
    t22_setup(1, false);
    s_last_step = TWAI_PORT_STEP_START;     /* an earlier failure's record */
    for (unsigned i = 0; i < T22_WRONG; i++)
    {
        stub.task_core = s_t22_wrong[i];
        CHECK_REFUSED(twai_port_install());
        CHECK_REFUSED(twai_port_ops.up(NULL));
    }
    stub.task_core = 1;
    CHECK(twai_port_install() == ESP_OK);
    CHECK_CALLS("pins install alerts standby_off start");
    CHECK(s_t22_hooks == 1);

    /* Already up: it installs nothing, so it is not checked. */
    clear_log();
    stub.task_core = 0;
    CHECK(twai_port_install() == ESP_OK);
    CHECK_CALLS("");
}

/* T4's mode change and new settings, while the driver is up. */
static void case_t22_reinstalls(void)
{
    t22_up(1, false);
    twai_timing_config_t t = s_timing;
    t.brp += 2;
    twai_port_filter_t f = s_filter;
    f.acceptance_code = 0x51;
    for (unsigned i = 0; i < T22_WRONG; i++)
    {
        stub.task_core = s_t22_wrong[i];
        CHECK_REFUSED(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY));
        CHECK_REFUSED(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST));
        CHECK_REFUSED(twai_port_configure(&t, s_mode, &s_filter));
        CHECK_REFUSED(twai_port_configure(&s_timing, CAN_PORT_MODE_LISTEN_ONLY, &s_filter));
        CHECK_REFUSED(twai_port_configure(&s_timing, s_mode, &f));

        /* Calls that change nothing (T4), and bad arguments. */
        CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
        CHECK(twai_port_configure(&s_timing, s_mode, &s_filter) == ESP_OK);
        CHECK(twai_port_set_mode((can_port_mode_t)7) == ESP_ERR_INVALID_ARG);
        CHECK_CALLS("");
    }
    stub.task_core = 1;
    clear_log();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(stub_count("uninstall") == 1 && stub_count("install") == 1);
    CHECK(twai_port_configure(&t, s_mode, &f) == ESP_OK);
    CHECK(stub_count("uninstall") == 2 && stub_count("install") == 2);
    CHECK(s_timing.brp == t.brp && s_filter.acceptance_code == 0x51);
}

/* The kept-driver switch, both ways: refused before its first status read,
 * so also in place of the refusal in bus-off, and with no report. */
static void case_t22_kept_switch(void)
{
    t22_up(1, true);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(last().seq == 1);
    for (unsigned i = 0; i < T22_WRONG; i++)
    {
        stub.task_core = s_t22_wrong[i];
        CHECK_REFUSED(twai_port_set_mode(CAN_PORT_MODE_NORMAL));
    }
    stub.task_core = 1;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(last().seq == 2);
    const twai_status_info_t off[] = { st(TWAI_STATE_BUS_OFF, 0) };
    stub_status(1, off);
    for (unsigned i = 0; i < T22_WRONG; i++)
    {
        stub.task_core = s_t22_wrong[i];
        CHECK_REFUSED(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY));
        CHECK_REFUSED(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST));
    }
    CHECK(last().seq == 2 && !last().refused_bus_off);
}

/* A teardown on its own, and a change while the driver is down, from any
 * task; the next install is checked, and takes the settings recorded. */
static void case_t22_not_checked(void)
{
    t22_up(1, false);
    stub.task_core = 0;
    stub.task_core_reads = 0;
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(!twai_port_is_installed() && s_t22_hooks == 1);
    clear_log();
    stub.task_core = tskNO_AFFINITY;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_port_filter_t f = s_filter;
    f.acceptance_code = 0x51;
    CHECK(twai_port_configure(&s_timing, CAN_PORT_MODE_LISTEN_ONLY, &f) == ESP_OK);
    CHECK_CALLS("");
    CHECK(stub.task_core_reads == 0);
    CHECK_REFUSED(twai_port_install());
    stub.task_core = 1;
    CHECK(twai_port_install() == ESP_OK);
    CHECK(stub.g.mode == TWAI_MODE_LISTEN_ONLY && stub.f.acceptance_code == 0x51);
}

/* No core named: no check, so a task with no affinity installs. */
static void case_t22_no_core_named(void)
{
    t22_setup(TWAI_PORT_CORE_ANY, true);
    stub.task_core = tskNO_AFFINITY;
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_OK);
    CHECK(stub.task_core_reads == 0);
}

/* Core 0 named: it is a core like the other, not "none". */
static void case_t22_core_0(void)
{
    t22_setup(0, false);
    stub.task_core = 1;
    CHECK_REFUSED(twai_port_install());
    stub.task_core = 0;
    CHECK(twai_port_install() == ESP_OK);
}

#else

/* An image with one core: no check, whatever core is named. */
static void case_t22_one_core(void)
{
    t22_up(1, true);
    stub.task_core = 0;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_OK);
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(stub.task_core_reads == 0);
}

#endif

#if TWAI_PORT_ABORT_IN_ARBITRATION
#define ARB_UP() up(CAN_PORT_MODE_NORMAL)
#include "arb_cases.h"
#endif

int main(void)
{
    static const struct { const char *name; void (*fn)(void); } cases[] = {
        { "setup", case_setup },
        { "install_listen_only", case_install_listen_only },
        { "install_after_mode_change_down", case_install_after_mode_change_down },
        { "switch_to_listen_only", case_switch_to_listen_only },
        { "switch_aborts_head", case_switch_aborts_head },
        { "switch_head_attempt_fails", case_switch_head_attempt_fails },
        { "switch_head_arb_lost", case_switch_head_arb_lost },
        { "switch_head_unacked", case_switch_head_unacked },
        { "switch_reabort_frees", case_switch_reabort_frees },
        { "switch_waits_for_tbs", case_switch_waits_for_tbs },
        { "switch_keeps_earlier_failure", case_switch_keeps_earlier_failure },
        { "switch_driver_stuck", case_switch_driver_stuck },
        { "switch_fallback_refused", case_switch_fallback_refused },
        { "switch_no_nested_fallback", case_switch_no_nested_fallback },
        { "switch_abort_never_seen", case_switch_abort_never_seen },
        { "switch_head_in_transmission", case_switch_head_in_transmission },
        { "switch_abort_wait_elapsed", case_switch_abort_wait_elapsed },
        { "switch_abort_wait_elapsed_freed", case_switch_abort_wait_elapsed_freed },
        { "switch_to_normal", case_switch_to_normal },
        { "switch_refused_bus_off", case_switch_refused_bus_off },
        { "t21_before_wait_auto", case_t21_before_wait_auto },
        { "t21_bus_off_when_wait_ends", case_t21_bus_off_when_wait_ends },
        { "t21_bus_off_in_a_wait_that_runs_out", case_t21_bus_off_in_a_wait_that_runs_out },
        { "t21_auto_still_falls_back", case_t21_auto_still_falls_back },
        { "t21_bus_off_buffer_emptied", case_t21_bus_off_buffer_emptied },
        { "t21_bus_off_nothing_held", case_t21_bus_off_nothing_held },
        { "no_ack_is_t4", case_no_ack_is_t4 },
        { "counters_from_registers", case_counters_from_registers },
        { "ring_wraps", case_ring_wraps },
        { "s3_abort", case_s3_abort },
        { "switch_early_free", case_switch_early_free },
        { "switch_nothing_held_waits", case_switch_nothing_held_waits },
        { "switch_nothing_held_runs_out", case_switch_nothing_held_runs_out },
        { "switch_nothing_held_bus_off", case_switch_nothing_held_bus_off },
        { "switch_nothing_held_bus_off_runs_out", case_switch_nothing_held_bus_off_runs_out },
        { "switch_nothing_held_bus_off_at_the_end", case_switch_nothing_held_bus_off_at_the_end },
        { "switch_no_frame_no_wait", case_switch_no_frame_no_wait },
        { "switch_fails_at_the_end", case_switch_fails_at_the_end },
        { "switch_starts_at_the_command", case_switch_starts_at_the_command },
        { "s3_restart_stop", case_s3_restart_stop },
#if TWAI_PORT_S3_PROBE
        { "s3_stall_record", case_s3_stall_record },
        { "s3_probe_mark", case_s3_probe_mark },
#endif
#if TWAI_PORT_HOST_SWITCH
        { "host_switch_mark", case_host_switch_mark },
#endif
#if TWAI_PORT_FORCE_FALLBACK
        { "force_held", case_force_held },
        { "force_nothing_held", case_force_nothing_held },
        { "force_armings", case_force_armings },
        { "force_mark", case_force_mark },
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
        ARB_CASES
#endif
#if portNUM_PROCESSORS > 1
        { "t22_install", case_t22_install },
        { "t22_reinstalls", case_t22_reinstalls },
        { "t22_kept_switch", case_t22_kept_switch },
        { "t22_not_checked", case_t22_not_checked },
        { "t22_no_core_named", case_t22_no_core_named },
        { "t22_core_0", case_t22_core_0 },
#else
        { "t22_one_core", case_t22_one_core },
#endif
    };
    for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++)
    {
        s_case = cases[i].name;
        reset();
        cases[i].fn();
    }
    printf("%s: %d checks, %d failed, %u cases (S3%s)\n", s_fail ? "FAIL" : "PASS",
           s_checks, s_fail, (unsigned)(sizeof(cases) / sizeof(cases[0])),
           TWAI_PORT_S3_PROBE ? ", measurement build"
           : TWAI_PORT_HOST_SWITCH ? ", host switch"
           : TWAI_PORT_FORCE_FALLBACK ? ", forced fallback"
           : TWAI_PORT_ABORT_IN_ARBITRATION ? ", abort in arbitration"
           : portNUM_PROCESSORS > 1 ? ", two cores" : "");
    return s_fail ? 1 : 0;
}
