/*
 * The real twai_port, compiled as shipped, on the fake (SPEC.md T10: "Both
 * projects' host builds compile the real twai_port on it").
 *
 * Built four times: with the C3's register file on the fake's C3; and on the
 * fake's S3 (-DPORT_ON_S3) with the S3's file as shipped, with the
 * unsupported file (-DPORT_UNSUPPORTED_FILE), and with the S3's file as the
 * T19 measurement build compiles it (-DPORT_S3_PROBE
 * -DTWAI_PORT_S3_PROBE=1). The S3's file is supported in every build once
 * T19 passes on the S3 (T8, T12 and T14; the implementor's
 * shared/twai_port/s3-supported, 2026-12-01), so on both S3 builds T8 and
 * T12 are supported, the two-core T12 cases run and the kept-driver switch
 * is taken; only the unsupported file reports them unsupported. The cases are
 * written from SPEC.md T2 to T9, T12 and T14 and the fake's model of the driver,
 * not from the port's code: they show the port runs on the fake and does
 * what the spec says there. They are harness self-checks. What counts for
 * twai_port's VERIFICATION.md is the acceptance run on a build the
 * reviewer names.
 *
 * The T12 cases (t12_*, the restart stop) run on the C3 and S3 builds; the
 * unsupported file's build has t12_unsupported. Built a fifth time with -DT12_STANDIN, the
 * T12 cases call the tester's own restart stop (t12_standin.c) in place of
 * the port's: as written it must pass them, and each of its broken forms
 * must fail one, which shows the cases can fail. Built with -DT8_STANDIN, the
 * T8 cases (t8_*) do the same with the tester's own T8 (t8_standin.c).
 *
 *   make -C shared/twai_port/test run
 *   make -C shared/twai_port/test t12-standins
 *   make -C shared/twai_port/test t8-standins
 */
#include "twai_port.h"
#include "twai_fake.h"
#include "hal/twai_ll.h"
#include "esp_cpu.h"

#include <stdio.h>
#include <string.h>

extern int host_error_checks, host_standby, host_log_e, host_log_w;

/* Whether the build's register file is measured for T8 and T12: the C3's,
 * and the S3's in every build once T19 passes (2026-12-01); not the
 * unsupported file. */
#if defined(PORT_UNSUPPORTED_FILE)
#define REGFILE_SUPPORTED 0
#else
#define REGFILE_SUPPORTED 1
#endif
/* Whether it takes the kept-driver switch (T14): the S3's file only. */
#if defined(PORT_ON_S3) && !defined(PORT_UNSUPPORTED_FILE)
#define SWITCH_SUPPORTED 1
#else
#define SWITCH_SUPPORTED 0
#endif

#ifdef T12_STANDIN
esp_err_t t12_standin_restart_stop(can_port_restart_report_t *out);
#define RESTART_STOP t12_standin_restart_stop
#else
#define RESTART_STOP twai_port_restart_stop
#endif

#ifdef T8_STANDIN
twai_port_buf_t t8_standin_buf_state(void);
twai_port_buf_t t8_standin_abort_if_awaiting(void);
#define BUF_STATE t8_standin_buf_state
#define ABORT_IF_AWAITING t8_standin_abort_if_awaiting
#else
#define BUF_STATE twai_port_buf_state
#define ABORT_IF_AWAITING twai_port_abort_if_awaiting
#endif

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)

static const uint8_t D8[8] = {1, 2, 3, 4, 5, 6, 7, 8};
static int g_pre_teardowns, g_install_hooks;

static void pre_teardown(void *ctx) { (void)ctx; g_pre_teardowns++; }

static void install_hook(void *ctx, twai_port_filter_t *f)
{
    (void)ctx;
    g_install_hooks++;
    if (g_install_hooks == 1)
    {
        /* The first install only: accept 0x123 alone. */
        f->acceptance_code = 0x123u << 21;
        f->acceptance_mask = ~(0x7FFu << 21);
        f->single_filter = true;
    }
}

/*
 * A fresh port and fake. The port's state is file statics with no reset
 * hook, so each case is its own process (main's argument), as the
 * interposer's L2 cases are.
 */
static void fresh(twai_port_config_t *cfg)
{
    twai_fake_reset();
#ifdef PORT_ON_S3
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
#endif
    twai_port_config_defaults(cfg);
}

static twai_message_t msg(uint32_t id)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.data_length_code = 8;
    memcpy(m.data, D8, 8);
    return m;
}

static can_port_status_t st(void)
{
    can_port_status_t s;
    memset(&s, 0, sizeof(s));
    CHECK(twai_port_status(&s) == ESP_OK);
    return s;
}

static bool wait_hook(int64_t deadline, void *ctx)
{
    (void)ctx;
    int64_t step = deadline - twai_fake_now();
    twai_fake_advance(step < 1000 ? step : 1000);
    return true;
}

/* ------------------------------------------------------------- cases -- */

static void case_bring_up(void)
{
    twai_port_config_t cfg;
    const uint32_t events = TWAI_ALERT_TX_FAILED | TWAI_ALERT_TX_SUCCESS
                          | TWAI_ALERT_BUS_ERROR | TWAI_ALERT_BUS_OFF
                          | TWAI_ALERT_RX_QUEUE_FULL;
    g_case = "T2/T5: defaults installed and started, the events' alerts on, out of standby";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_is_installed());
    CHECK(twai_fake_state() == TWAI_STATE_RUNNING);
    CHECK(twai_fake_mode() == TWAI_MODE_NORMAL);
    CHECK(twai_fake_installed_general()->rx_queue_len == 64);
    CHECK(twai_fake_installed_general()->tx_queue_len == 32);
    CHECK(twai_fake_installed_brp() == 8);
    CHECK((twai_fake_alerts_enabled() & events) == events);
    CHECK(host_standby == 0);
    CHECK(twai_port_install() == ESP_OK);           /* already up */
    CHECK(twai_fake_install_count() == 1);
    CHECK(twai_fake_wrong_state_calls() == 0);
}

static void case_teardown(void)
{
    twai_port_config_t cfg;
    g_case = "T3: the hook, then stop and uninstall; down only after; standby on";
    fresh(&cfg);
    cfg.pre_teardown = pre_teardown;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(g_pre_teardowns == 1);
    CHECK(!twai_port_is_installed() && !twai_fake_installed());
    CHECK(host_standby == 1);
    CHECK(twai_port_teardown() == ESP_OK);          /* already down, after the hook */
    CHECK(g_pre_teardowns == 2);
    CHECK(twai_fake_wrong_state_calls() == 0);
    CHECK(twai_fake_unsafe_teardowns() == 0);
}

static void case_teardown_recovering(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T3: refused while recovering, still installed and reported installed";
    fresh(&cfg);
    cfg.recovery = TWAI_PORT_RECOVERY_AUTO;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_auto_recovery(false);
    twai_fake_bus_off();
    (void)twai_port_poll_alerts();                  /* auto: recovery starts */
    CHECK(twai_fake_state() == TWAI_STATE_RECOVERING);
    CHECK(twai_port_teardown() == ESP_ERR_INVALID_STATE);
    CHECK(twai_port_is_installed() && twai_fake_installed());
    s = st();
    CHECK(s.state == CAN_PORT_STATE_RECOVERING);
    twai_fake_complete_recovery();
    twai_port_service();                            /* recovered: start again */
    CHECK(twai_fake_state() == TWAI_STATE_RUNNING);
    s = st();
    CHECK(s.bus_off_entries == 1 && !s.bus_off);
}

static void case_queues_at_teardown(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_status_t s;
    g_case = "T4/T7: frames in the TX and RX queues at a teardown are counted";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_deliver_std(0x10, D8, 8);
    twai_fake_deliver_std(0x11, D8, 8);
    s = st();
    CHECK(s.tx_pending == 3 && s.rx_waiting == 2);
    CHECK(twai_port_teardown() == ESP_OK);
    s = st();
    CHECK(s.tx_discarded_teardown == 3 && s.rx_discarded_teardown == 2);
    CHECK(s.state == CAN_PORT_STATE_DOWN);
}

static void case_send_counts(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_status_t s;
    g_case = "T6/T7: a full TX queue counts tx_dropped, the port down tx_refused";
    fresh(&cfg);
    cfg.tx_queue_len = 2;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) != ESP_OK);
    s = st();
    CHECK(s.tx_frames == 3 && s.tx_dropped == 1 && s.tx_refused == 0);
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(twai_port_send(&m, 0) != ESP_OK);
    s = st();
    CHECK(s.tx_dropped == 1 && s.tx_refused == 1);
}

static void case_counts_across_reinstall(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T7: losses carried across a reinstall as deltas, never backwards";
    fresh(&cfg);
    cfg.rx_queue_len = 2;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_deliver_std(0x10, D8, 8);
    twai_fake_deliver_std(0x11, D8, 8);
    twai_fake_deliver_std(0x12, D8, 8);
    twai_fake_rx_overrun(2);
    twai_fake_bus_error(3);
    s = st();
    CHECK(s.rx_lost == 3 && s.rx_lost_queue_full == 1 && s.rx_lost_overrun == 2);
    CHECK(s.bus_errors == 3 && s.rx_high_water == 2);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    s = st();
    CHECK(s.rx_lost == 3 && s.bus_errors == 3);
    twai_fake_deliver_std(0x13, D8, 8);
    twai_fake_deliver_std(0x14, D8, 8);
    twai_fake_deliver_std(0x15, D8, 8);
    s = st();
    CHECK(s.rx_lost == 4 && s.rx_lost_queue_full == 2);
    CHECK(s.bring_ups == 2);
}

static void case_mode_change(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_status_t s;
    g_case = "T2/T4: a mode change reinstalls; the same mode does nothing; listen-only refuses sends";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_mode() == TWAI_MODE_LISTEN_ONLY && twai_fake_install_count() == 2);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_install_count() == 2);
    CHECK(twai_port_send(&m, 0) != ESP_OK);
    s = st();
    CHECK(s.tx_refused == 1 && s.tx_dropped == 0);
    CHECK(twai_fake_sent_count() == 0);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_OK);
    CHECK(twai_fake_mode() == TWAI_MODE_NO_ACK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_fake_sent(0)->self);                 /* the chip's loopback */
    CHECK(twai_fake_rx_pending() == 1);
}

static void case_register_file(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    g_case = "T8: the buffer state and the abort-if-awaiting";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
#if !REGFILE_SUPPORTED
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_UNSUPPORTED);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_UNSUPPORTED);
    CHECK(twai_fake_ll_aborts() == 0);
    CHECK(twai_fake_ll_unmeasured_calls() == 0);
#else
    CHECK(BUF_STATE() == TWAI_PORT_BUF_EMPTY);
    CHECK(ABORT_IF_AWAITING() == TWAI_PORT_BUF_EMPTY && twai_fake_ll_aborts() == 0);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(BUF_STATE() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(ABORT_IF_AWAITING() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(twai_fake_ll_aborts() == 0);
    twai_fake_advance(1000);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(BUF_STATE() == TWAI_PORT_BUF_AWAITING);
    CHECK(ABORT_IF_AWAITING() == TWAI_PORT_BUF_AWAITING);
    CHECK(twai_fake_ll_aborts() == 1 && twai_fake_ll_removed() == 1);
    CHECK(BUF_STATE() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_wire_count() == 1);
#endif
}

#if REGFILE_SUPPORTED
/* The abort-if-awaiting lands as the frame that awaits enters arbitration, and
 * the buffer is free at once with the frame still on the wire (TBS = 1 with
 * TS = 1). The frame then loses `lose` us later, or with 0 it wins. */
static void abort_at_entry(uint32_t id, int64_t lose)
{
    twai_message_t m = msg(id);
    const int aborts = twai_fake_ll_aborts();
    const uint32_t frees = twai_fake_early_frees();
    twai_fake_set_arb_loss(lose > 0 ? TWAI_FAKE_ARB_LOSS_ABORTED : TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_set_early_free(0);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(BUF_STATE() == TWAI_PORT_BUF_AWAITING);
    twai_fake_race_next_abort(lose);
    CHECK(ABORT_IF_AWAITING() == TWAI_PORT_BUF_AWAITING);       /* as it read it */
    CHECK(twai_fake_ll_aborts() == aborts + 1 && twai_fake_early_frees() == frees + 1);     /* the premise */
    CHECK(st().tx_pending == 0);                                /* the driver holds no frame */
}

/* From now until `us` from now the state is "transmitting", and the
 * abort-if-awaiting says so and issues nothing. Then the buffer is empty. */
static void transmitting_for(int64_t us)
{
    const int aborts = twai_fake_ll_aborts();
    int wrong_states = 0, wrong_answers = 0;
    for (int64_t t = 0; t < us; t++)
    {
        if (BUF_STATE() != TWAI_PORT_BUF_TRANSMITTING) { wrong_states++; }
        if (ABORT_IF_AWAITING() != TWAI_PORT_BUF_TRANSMITTING) { wrong_answers++; }
        twai_fake_advance(1);
    }
    CHECK(wrong_states == 0);
    CHECK(wrong_answers == 0);
    CHECK(BUF_STATE() == TWAI_PORT_BUF_EMPTY);
    CHECK(ABORT_IF_AWAITING() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_ll_aborts() == aborts);
}

static void case_t8_empty(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x102);
    g_case = "T8 (Q201): an abort frees the buffer as the frame starts: \"transmitting\", and no abort, until the "
             "frame's end; then \"empty\"";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_air_time_us(222);
    abort_at_entry(0x100, 0);
    transmitting_for(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);

    g_case = "T8 (Q201): the same for a frame that then loses arbitration: until it has lost";
    abort_at_entry(0x101, 40);
    transmitting_for(40);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "T8 (Q201): a frame handed over at \"empty\" spoils nothing and goes out";
    abort_at_entry(0x100, 0);
    while (BUF_STATE() != TWAI_PORT_BUF_EMPTY && twai_fake_now() < 10000) { twai_fake_advance(1); }
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_fake_tx_spoilt() == 0 && twai_fake_wire_count() == 3);
    CHECK(twai_fake_wire_count_id(0x100) == 2 && twai_fake_wire_count_id(0x102) == 1);

    g_case = "T8 (Q201): TS = 1 just after a start reads \"transmitting\"";
    twai_fake_set_start_wait(50);
    CHECK(twai_port_teardown() == ESP_OK && twai_port_install() == ESP_OK);
    transmitting_for(50);
}
#endif

static void case_t14_refused(void)
{
    twai_port_config_t cfg;
    fresh(&cfg);
    cfg.kept_driver_switch = true;
#if !SWITCH_SUPPORTED
    g_case = "T14: setup with the kept-driver switch refused, ESP_ERR_NOT_SUPPORTED, on a chip not measured for it";
    CHECK(twai_port_setup(&cfg) == ESP_ERR_NOT_SUPPORTED);
#else
    g_case = "T14: the S3's file takes the kept-driver switch";
    CHECK(twai_port_setup(&cfg) == ESP_OK);
#endif
}

static void case_bus_off_once(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_status_t s;
    uint32_t ev;
    g_case = "T5/T7: bus-off one event and one entry per episode; never recovers by default";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_bus_off();
    ev = twai_port_poll_alerts();
    CHECK((ev & TWAI_PORT_EV_BUS_OFF) != 0);
    ev = twai_port_poll_alerts();
    CHECK((ev & TWAI_PORT_EV_BUS_OFF) == 0);
    twai_port_service();
    s = st();
    CHECK(s.bus_off_entries == 1 && s.bus_off && s.state == CAN_PORT_STATE_BUS_OFF);
    CHECK(twai_fake_state() == TWAI_STATE_BUS_OFF);
    CHECK(twai_port_teardown() == ESP_OK);          /* uninstall from bus-off */
    CHECK(!twai_fake_installed());
}

static void case_install_fail(void)
{
    twai_port_config_t cfg;
    g_case = "T2/T4: a failed install or start reported, the step named, left uninstalled";
    fresh(&cfg);
    cfg.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_fail_install_next(ESP_ERR_NO_MEM);
    CHECK(twai_port_install() != ESP_OK);
    CHECK(twai_port_last_step() == TWAI_PORT_STEP_INSTALL);
    CHECK(!twai_port_is_installed() && !twai_fake_installed());
    twai_fake_fail_start_next(ESP_ERR_INVALID_STATE);
    CHECK(twai_port_install() != ESP_OK);
    CHECK(twai_port_last_step() == TWAI_PORT_STEP_START);
    CHECK(!twai_port_is_installed() && !twai_fake_installed());
    CHECK(host_error_checks == 0);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_last_step() == TWAI_PORT_STEP_NONE || twai_port_is_installed());
}

static void case_install_fail_abort(void)
{
    twai_port_config_t cfg;
    g_case = "T2: abort on an install failure is the restart (ESP_ERROR_CHECK)";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_fail_install_next(ESP_ERR_NO_MEM);
    (void)twai_port_install();
    CHECK(host_error_checks == 1);
}

static void case_flush(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T7: a flush counts what it discards, apart from the losses";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_deliver_std(0x10, D8, 8);
    twai_fake_deliver_std(0x11, D8, 8);
    twai_fake_deliver_std(0x12, D8, 8);
    twai_port_flush_rx();
    s = st();
    CHECK(s.rx_flushed == 3 && s.rx_lost == 0 && s.rx_waiting == 0);
}

static void case_receive_wait(void)
{
    twai_port_config_t cfg;
    twai_message_t m;
    int64_t t0;
    g_case = "T9: a receive waits no longer than its caller gives";
    fresh(&cfg);
    twai_fake_set_wait_hook(wait_hook, NULL);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    t0 = twai_fake_now();
    CHECK(twai_port_receive(&m, pdMS_TO_TICKS(200)) == ESP_ERR_TIMEOUT);
    CHECK(twai_fake_now() - t0 == 200000);
    twai_fake_deliver_std(0x10, D8, 8);
    CHECK(twai_port_receive(&m, pdMS_TO_TICKS(200)) == ESP_OK && m.identifier == 0x10);
    twai_fake_set_wait_hook(NULL, NULL);
}

static void case_install_hook(void)
{
    twai_port_config_t cfg;
    g_case = "T2: the install hook runs before every install and may replace that install's filter";
    fresh(&cfg);
    cfg.install_hook = install_hook;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(g_install_hooks == 1);
    CHECK(twai_fake_installed_filter()->acceptance_code == (0x123u << 21));
    twai_fake_deliver_std(0x124, D8, 8);
    twai_fake_deliver_std(0x123, D8, 8);
    CHECK(twai_fake_rx_pending() == 1);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(g_install_hooks == 2);
    CHECK(twai_fake_installed_filter()->acceptance_mask == 0xFFFFFFFFu);
}

/* --------------------------------------------- T12, the restart stop -- */

#define TS_RS (TWAI_LL_STATUS_TS | TWAI_LL_STATUS_RS)

/* The stop, its report filled beforehand with values it must overwrite:
 * every flag true, every number 0xA5A5A5A5. */
static can_port_restart_report_t stop(esp_err_t want)
{
    can_port_restart_report_t r;
    memset(&r, 0xA5, sizeof(r));
    r.clock_on = r.held_in_reset = r.was_in_reset = r.timed_out = r.entered_reset = true;
    CHECK(RESTART_STOP(&r) == want);
    return r;
}

static int64_t g_up_delays, g_up_delay_us;      /* the busy waits of up()'s install */

static void up(twai_port_config_t *cfg)
{
    fresh(cfg);
    CHECK(twai_port_setup(cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_air_time_us(300);
    g_up_delays = twai_fake_delay_calls();
    g_up_delay_us = twai_fake_delay_us_total();
}

#if REGFILE_SUPPORTED
/* A stop that touched nothing: every field but the clock and reset bits 0. */
static bool untouched(const can_port_restart_report_t *r)
{
    return !r->was_in_reset && r->status_at_entry == 0 && r->tec == 0 && r->rec == 0
           && r->status_at_reset == 0 && r->wait_us == 0 && !r->timed_out && r->aborts == 0
           && !r->entered_reset;
}

/* The wait: in steps of 2 us, and reported as the time it took. Counted from
 * the end of up(), whose install waits for the transceiver (T4, 2026-12-30). */
static void waited_in_steps(const can_port_restart_report_t *r, int64_t t0)
{
    int64_t took = twai_fake_now() - t0;
    int64_t steps = (int64_t)twai_fake_delay_calls() - g_up_delays;
    CHECK(steps > 0 && twai_fake_delay_us_total() - g_up_delay_us == 2 * steps);
    CHECK(took >= (int64_t)r->wait_us - 2 && took <= (int64_t)r->wait_us + 2);
}

static void case_t12_idle(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_restart_report_t r;
    int logs;
    g_case = "T12: running and idle: reset mode at once, the report filled, nothing logged; "
             "nothing takes it out until the next install";
    up(&cfg);
    twai_fake_set_error_counters(5, 7);
    logs = host_log_e + host_log_w;
    r = stop(ESP_OK);
    CHECK(r.clock_on && !r.held_in_reset && !r.was_in_reset);
    CHECK(r.entered_reset && !r.timed_out && r.wait_us <= 2 && r.aborts == 0);
    CHECK(r.tec == 5 && r.rec == 7);
    CHECK((r.status_at_entry & TS_RS) == 0 && (r.status_at_entry & TWAI_LL_STATUS_TBS) != 0);
    CHECK(twai_fake_in_reset_mode() && twai_fake_ll_reset_entries() == 1);
    CHECK(host_log_e + host_log_w == logs);
    (void)twai_port_poll_alerts();
    twai_port_service();
    (void)twai_port_send(&m, 0);
    twai_fake_advance(5000);
    (void)twai_port_poll_alerts();
    twai_port_service();
    CHECK(twai_fake_in_reset_mode() && twai_fake_wire_count() == 0);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);     /* the next install */
    CHECK(!twai_fake_in_reset_mode() && twai_fake_state() == TWAI_STATE_RUNNING);
    CHECK(twai_fake_ll_unclocked_calls() == 0 && twai_fake_reg_unknown_reads() == 0);
}

static void case_t12_transmitting(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_restart_report_t r;
    int64_t t0;
    g_case = "T12: a frame on the wire is let finish, polled every 2 us, then reset mode";
    up(&cfg);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(100);                         /* 200 us of its 300 left */
    t0 = twai_fake_now();
    r = stop(ESP_OK);
    CHECK((r.status_at_entry & TWAI_LL_STATUS_TS) != 0);
    CHECK((r.status_at_reset & TS_RS) == 0);
    CHECK(!r.timed_out && r.entered_reset && r.aborts == 0);
    CHECK(r.wait_us >= 196 && r.wait_us <= 202);
    waited_in_steps(&r, t0);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_tx_cut_by_reset() == 0);
    CHECK(twai_fake_in_reset_mode());
}

static void case_t12_receiving(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    int64_t t0;
    g_case = "T12: a frame being received is let finish, then reset mode";
    up(&cfg);
    twai_fake_set_receiving(150);
    t0 = twai_fake_now();
    r = stop(ESP_OK);
    CHECK((r.status_at_entry & TWAI_LL_STATUS_RS) != 0 && (r.status_at_reset & TS_RS) == 0);
    CHECK(!r.timed_out && r.entered_reset);
    CHECK(r.wait_us >= 146 && r.wait_us <= 152);
    waited_in_steps(&r, t0);
    CHECK(twai_fake_in_reset_mode());
}

static void case_t12_timeout_rx(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    int64_t t0;
    g_case = "T12: a reception outlasting 1 ms: the wait runs out at 1 ms, reset mode anyway";
    up(&cfg);
    twai_fake_set_receiving(5000);
    t0 = twai_fake_now();
    r = stop(ESP_OK);
    CHECK((r.status_at_entry & TWAI_LL_STATUS_RS) != 0);
    CHECK(r.timed_out && r.entered_reset);
    CHECK(r.wait_us >= 998 && r.wait_us <= 1002);
    waited_in_steps(&r, t0);
    CHECK(twai_fake_in_reset_mode() && twai_fake_ll_reset_entries() == 1);
}

static void case_t12_timeout_tx(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_restart_report_t r;
    int64_t t0;
    g_case = "T12: a transmission outlasting 1 ms: the wait runs out, the frame cut by reset mode";
    up(&cfg);
    twai_fake_set_air_time_us(5000);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    t0 = twai_fake_now();
    r = stop(ESP_OK);
    CHECK((r.status_at_entry & TWAI_LL_STATUS_TS) != 0);
    CHECK(r.timed_out && r.entered_reset);
    CHECK(r.wait_us >= 998 && r.wait_us <= 1002);
    waited_in_steps(&r, t0);
    CHECK(twai_fake_tx_cut_by_reset() == 1 && twai_fake_in_reset_mode());
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0);
}

static void case_t12_awaiting(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_restart_report_t r;
    g_case = "T12: a frame awaiting arbitration is aborted by T8's abort-if-awaiting, then reset mode";
    up(&cfg);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    r = stop(ESP_OK);
    CHECK((r.status_at_entry & (TS_RS | TWAI_LL_STATUS_TBS)) == 0);
    CHECK(r.aborts == 1 && twai_fake_ll_removed() == 1);
    CHECK(!r.timed_out && r.entered_reset && twai_fake_in_reset_mode());
    twai_fake_advance(5000);
    CHECK(twai_fake_wire_count() == 0);
}

static void case_t12_clock_off(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    g_case = "T12: the TWAI clock off (never installed, then after a teardown): touches nothing";
    fresh(&cfg);                                    /* the port never set up */
    r = stop(ESP_OK);
    CHECK(!r.clock_on && !r.held_in_reset && untouched(&r));
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_teardown() == ESP_OK);          /* the uninstall turns the clock off */
    r = stop(ESP_OK);
    CHECK(!r.clock_on && !r.held_in_reset && untouched(&r));
    CHECK(twai_fake_ll_unclocked_calls() == 0 && twai_fake_reg_unknown_reads() == 0);
    CHECK(twai_fake_ll_reset_entries() == 0);
}

static void case_t12_reset_held(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    g_case = "T12: the peripheral held in reset: touches nothing";
    fresh(&cfg);
    twai_fake_set_periph(true, true);
    r = stop(ESP_OK);
    CHECK(r.clock_on && r.held_in_reset && untouched(&r));
    CHECK(twai_fake_ll_unclocked_calls() == 0 && twai_fake_reg_unknown_reads() == 0);
}

static void case_t12_no_port(void)
{
    twai_port_config_t cfg;
    const twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(0, 1, TWAI_MODE_NORMAL);
    const twai_timing_config_t t = TWAI_TIMING_CONFIG_500KBITS();
    const twai_filter_config_t f = TWAI_FILTER_CONFIG_ACCEPT_ALL();
    can_port_restart_report_t r;
    g_case = "T12: the driver running with the port never set up: it reads the registers and acts";
    fresh(&cfg);
    CHECK(twai_driver_install(&g, &t, &f) == ESP_OK && twai_start() == ESP_OK);
    r = stop(ESP_OK);
    CHECK(r.clock_on && !r.held_in_reset && !r.was_in_reset && r.entered_reset);
    CHECK(twai_fake_in_reset_mode() && twai_fake_ll_reset_entries() == 1);
}

static void case_t12_already_reset(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    g_case = "T12: bus-off, so already in reset mode: reported, and still in reset mode";
    up(&cfg);
    twai_fake_bus_off();
    r = stop(ESP_OK);
    CHECK(r.clock_on && r.was_in_reset && !r.timed_out && r.wait_us <= 2);
    CHECK((r.status_at_entry & TWAI_LL_STATUS_BS) != 0);
    CHECK(twai_fake_in_reset_mode() && twai_fake_ll_unclocked_calls() == 0);
}

static void case_t12_null(void)
{
    twai_port_config_t cfg;
    g_case = "T12: a NULL report is ESP_ERR_INVALID_ARG and the controller left on the bus";
    up(&cfg);
    CHECK(RESTART_STOP(NULL) == ESP_ERR_INVALID_ARG);
    CHECK(!twai_fake_in_reset_mode() && twai_fake_ll_reset_entries() == 0);
}

#ifndef PORT_ON_S3
static void case_t12_one_core(void)
{
    twai_port_config_t cfg;
    g_case = "T12: on the C3, one core: the stop stalls and resets no core";
    up(&cfg);
    (void)stop(ESP_OK);
    CHECK(twai_fake_stall_calls() == 0 && twai_fake_stall_misused() == 0);
    CHECK(twai_fake_cpu_resets() == 0);
}
#else
/*
 * T12 on a chip with two cores (added 2026-11-27, user): the other core
 * stalled first, before any of T12's steps, and never started again; it is
 * not reset before it is stalled (user, 2026-12-01, replacing the reset of
 * 2026-11-28), so no core is reset at all. The
 * driver was installed from the other core, so its interrupt runs there,
 * and a task there sends every 100 us. Interrupts are off on the stop's own
 * core, as on the restart path.
 */
static void two_core_bus(twai_port_config_t *cfg)
{
    twai_message_t o = msg(0x300);
    twai_message_t m = msg(0x100);
    fresh(cfg);
    twai_fake_set_core(1);                          /* install from core 1 */
    CHECK(twai_port_setup(cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_core(0);
    CHECK(twai_fake_isr_core() == 1);
    twai_fake_set_air_time_us(300);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_set_other_core_sender(&o, 100);
    twai_fake_advance(150);                         /* our frame on the wire, two queued behind */
    twai_fake_set_interrupts_off(true);
}

static void case_t12_two_cores(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    int ll0;
    uint32_t sent;
    g_case = "T12 (two cores): the other core stalled with no reset first, before any step, never "
             "started again; with it sending, no frame cut";
    two_core_bus(&cfg);
    ll0 = twai_fake_ll_calls();
    r = stop(ESP_OK);
    CHECK(twai_fake_stall_calls() == 1 && twai_fake_core_stalled(1));
    CHECK(twai_fake_ll_calls_at_stall() == ll0);
    CHECK(twai_fake_cpu_resets() == 0);
    CHECK(twai_fake_unstall_calls() == 0 && twai_fake_restalls() == 0 && twai_fake_stall_misused() == 0);
    CHECK(r.entered_reset && !r.timed_out);
    CHECK(twai_fake_tx_cut_by_reset() == 0);
    sent = twai_fake_other_core_sent();
    twai_fake_advance(10000);
    CHECK(twai_fake_other_core_sent() == sent && twai_fake_core_stalled(1));
}

static void case_t12_already_stalled(void)
{
    twai_port_config_t cfg;
    can_port_restart_report_t r;
    g_case = "T12 (two cores): a core already stalled (a panic) is left as it is: not stalled again, "
             "not reset";
    two_core_bus(&cfg);
    esp_cpu_stall(1);                               /* the panic handler's */
    r = stop(ESP_OK);
    CHECK(twai_fake_stall_calls() == 1 && twai_fake_restalls() == 0);
    CHECK(twai_fake_cpu_resets() == 0);
    CHECK(twai_fake_stall_reg_reads() >= 2);        /* both fields read */
    CHECK(twai_fake_core_stalled(1) && r.entered_reset);
    CHECK(twai_fake_tx_cut_by_reset() == 0);
}
#endif
#else
static void case_t12_unsupported(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    g_case = "T12: on a chip with no measured file, not supported, touching nothing";
    up(&cfg);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    (void)stop(ESP_ERR_NOT_SUPPORTED);
    CHECK(twai_fake_reg_reads() == 0 && twai_fake_ll_unmeasured_calls() == 0);
    CHECK(twai_fake_stall_calls() == 0 && twai_fake_cpu_resets() == 0);
    CHECK(!twai_fake_in_reset_mode() && twai_fake_state() == TWAI_STATE_RUNNING);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 1);
}
#endif

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    {"bring_up", case_bring_up},
    {"teardown", case_teardown},
    {"teardown_recovering", case_teardown_recovering},
    {"queues_at_teardown", case_queues_at_teardown},
    {"send_counts", case_send_counts},
    {"counts_across_reinstall", case_counts_across_reinstall},
    {"mode_change", case_mode_change},
    {"register_file", case_register_file},
    {"bus_off_once", case_bus_off_once},
    {"install_fail", case_install_fail},
    {"install_fail_abort", case_install_fail_abort},
    {"flush", case_flush},
    {"receive_wait", case_receive_wait},
    {"install_hook", case_install_hook},
    {"t14_refused", case_t14_refused},
#if REGFILE_SUPPORTED
    {"t8_empty", case_t8_empty},
    {"t12_idle", case_t12_idle},
    {"t12_transmitting", case_t12_transmitting},
    {"t12_receiving", case_t12_receiving},
    {"t12_timeout_rx", case_t12_timeout_rx},
    {"t12_timeout_tx", case_t12_timeout_tx},
    {"t12_awaiting", case_t12_awaiting},
    {"t12_clock_off", case_t12_clock_off},
    {"t12_reset_held", case_t12_reset_held},
    {"t12_no_port", case_t12_no_port},
    {"t12_already_reset", case_t12_already_reset},
    {"t12_null", case_t12_null},
#ifndef PORT_ON_S3
    {"t12_one_core", case_t12_one_core},
#else
    {"t12_two_cores", case_t12_two_cores},
    {"t12_already_stalled", case_t12_already_stalled},
#endif
#else
    {"t12_unsupported", case_t12_unsupported},
#endif
};
#define NCASES ((int)(sizeof(CASES) / sizeof(CASES[0])))

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (int i = 0; i < NCASES; i++) { printf("%s\n", CASES[i].name); }
        return 0;
    }
    for (int i = 0; i < NCASES; i++)
    {
        if (strcmp(argv[1], CASES[i].name) == 0)
        {
            CASES[i].fn();
            printf("%s %s: %d checks, %d failed\n",
#ifdef PORT_ON_S3
                   "S3",
#else
                   "C3",
#endif
                   CASES[i].name, g_checks, g_fails);
            return g_fails ? 1 : 0;
        }
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
