/*
 * The kept-driver switch (SPEC.md T14, T15, T17, T18) on the fake, through
 * the port's interface (../include/twai_port.h): the cases are written from
 * the spec and the fake's model, not from the port's code.
 *
 * Built against the tester's stand-in port (switch_standin.c), as the cases'
 * can-fail: as written it must pass every case, and each broken form
 * (SWITCH_BROKEN) must fail one (`make switch-standins`). Built against the
 * real twai_port.c once its code and the host-only define that lets the
 * fake's chip report the switch as supported have landed.
 *
 * The behaviours T19 measures are knobs of the fake. The environment picks
 * them for a run: SWITCH_RESET_TX (keep, resume, release) and
 * SWITCH_ABORT_REPORT (success, failed). The defaults are the fake's. Until
 * T16 is written and T19 has measured, no result here is final for the
 * frames held at a switch (charge-interposer reviewer, 2026-11-27).
 *
 * One process per case (main's argument): the port's state is file statics.
 */
#include "twai_port.h"
#include "twai_fake.h"
#include "hal/twai_ll.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)

static const uint8_t D8[8] = {1, 2, 3, 4, 5, 6, 7, 8};

/* What the switch_discard hook was handed, in order. */
#define HELDMAX 70
static struct { twai_message_t m; uint32_t tag; } g_held[HELDMAX];
static int g_n_held;

static void on_discard(void *ctx, const twai_message_t *f, uint32_t tag)
{
    (void)ctx;
    if (g_n_held < HELDMAX)
    {
        g_held[g_n_held].m = *f;
        g_held[g_n_held].tag = tag;
    }
    g_n_held++;
}

static twai_message_t msg(uint32_t id)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.data_length_code = 8;
    memcpy(m.data, D8, 8);
    m.data[7] = (uint8_t)id;
    return m;
}

static can_port_status_t st(void)
{
    can_port_status_t s;
    memset(&s, 0, sizeof(s));
    CHECK(twai_port_status(&s) == ESP_OK);
    return s;
}

static twai_port_switch_report_t rep(void)
{
    twai_port_switch_report_t r;
    memset(&r, 0, sizeof(r));
    CHECK(twai_port_last_switch(&r) == ESP_OK);
    return r;
}

static void knobs_from_env(void)
{
    const char *r = getenv("SWITCH_RESET_TX");
    const char *a = getenv("SWITCH_ABORT_REPORT");
    if (r && strcmp(r, "resume") == 0) { twai_fake_set_reset_tx(TWAI_FAKE_RESET_TX_RESUME); }
    if (r && strcmp(r, "release") == 0) { twai_fake_set_reset_tx(TWAI_FAKE_RESET_TX_RELEASE); }
    if (a && strcmp(a, "failed") == 0) { twai_fake_set_abort_report(TWAI_FAKE_ABORT_REPORTS_FAILED); }
}

/* A fresh fake on the S3 (the chip T19 measures) and a port with the switch,
 * brought up. */
static void up(twai_port_config_t *cfg, can_port_mode_t mode)
{
    twai_fake_reset();
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    knobs_from_env();
    twai_port_config_defaults(cfg);
    cfg->kept_driver_switch = true;
    cfg->switch_discard = on_discard;
    cfg->mode = mode;
    g_n_held = 0;
    CHECK(twai_port_setup(cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
}

/* A healthy run of the register calls: none outside reset mode, no exit
 * from a reset mode the driver keeps, the driver never refusing for its
 * state. */
static void clean_registers(void)
{
    CHECK(twai_fake_ll_writes_outside_reset() == 0);
    CHECK(twai_fake_ll_exits_misused() == 0);
    CHECK(twai_fake_wrong_state_calls() == 0);
}

/* ------------------------------------------------------------- cases -- */

static void case_t14_keeps_driver(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100), r;
    uint32_t calls;
    can_port_status_t s;
    g_case = "T14: to listen-only and back with the driver kept: one install, no queue discarded";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_deliver_std(0x30, D8, 8);
    twai_fake_deliver_std(0x31, D8, 8);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(twai_fake_install_count() == 1 && twai_fake_installed());
    CHECK(twai_fake_mode() == TWAI_MODE_NORMAL);            /* the driver's, fixed at install */
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_state() == TWAI_STATE_RUNNING && !twai_fake_in_reset_mode());
    CHECK(twai_fake_rx_pending() == 2 && twai_fake_rx_discarded() == 0);

    g_case = "T14: in listen-only every send refused by the port, as tx_refused; frames still received";
    calls = twai_fake_transmit_calls();
    s = st();
    CHECK(twai_port_send(&m, 0) != ESP_OK);
    CHECK(twai_port_send_tagged(&m, 0, 7) != ESP_OK);
    CHECK(twai_fake_transmit_calls() == calls);
    CHECK(st().tx_refused == s.tx_refused + 2 && st().tx_frames == s.tx_frames);
    twai_fake_deliver_std(0x32, D8, 8);
    CHECK(twai_fake_rx_pending() == 3);
    CHECK(twai_port_receive(&r, 0) == ESP_OK && r.identifier == 0x30);

    g_case = "T14: back to normal with the driver kept; sends reach the wire";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL);
    CHECK(twai_fake_install_count() == 1 && twai_fake_hw_mode() == TWAI_MODE_NORMAL);
    CHECK(twai_fake_rx_pending() == 2 && twai_fake_rx_discarded() == 0);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 1);
    clean_registers();
}

static void case_t14_setup_listen_only(void)
{
    twai_port_config_t cfg;
    g_case = "T14: a port set up in listen-only installs in normal mode and reaches listen-only by the registers";
    up(&cfg, CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(twai_fake_install_count() == 1);
    CHECK(twai_fake_install_log_mode(0) == TWAI_MODE_NORMAL);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(twai_fake_rec() == 128);
    clean_registers();
}

static void case_t14_no_ack_is_t4(void)
{
    twai_port_config_t cfg;
    g_case = "T14: a change to no-ACK self-test is still T4's teardown and install";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_OK);
    CHECK(twai_fake_install_count() == 2);
    CHECK(twai_fake_mode() == TWAI_MODE_NO_ACK);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NO_ACK_SELF_TEST);
}

static void case_t14_not_running(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    g_case = "T14: a switch while bus-off: ESP_ERR_INVALID_STATE, the mode kept, nothing written";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_bus_off();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_ERR_INVALID_STATE);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL);
    CHECK(twai_fake_install_count() == 1 && twai_fake_rec_write_count() == 0);
    r = rep();
    CHECK(r.result == ESP_ERR_INVALID_STATE && r.to_mode == CAN_PORT_MODE_LISTEN_ONLY);
}

static void case_t14_held_bound(void)
{
    twai_port_config_t cfg;
    g_case = "T14/T17: setup refuses tx_queue_len + 1 above TWAI_PORT_SWITCH_HELD_MAX";
    twai_fake_reset();
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    twai_port_config_defaults(&cfg);
    cfg.kept_driver_switch = true;
    cfg.tx_queue_len = TWAI_PORT_SWITCH_HELD_MAX;
    CHECK(twai_port_setup(&cfg) == ESP_ERR_INVALID_ARG);
    cfg.tx_queue_len = TWAI_PORT_SWITCH_HELD_MAX - 1;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
}

/* The check test_port_on_fake.c's t14_refused makes on the real port, here
 * so that the stand-in, set up as a chip not measured for the switch
 * (SWITCH_UNMEASURED=1), shows it can fail. Without that it is skipped. */
static void case_t14_unmeasured_refused(void)
{
    twai_port_config_t cfg;
    g_case = "T14: setup with the kept-driver switch refused, ESP_ERR_NOT_SUPPORTED, on a chip not measured for it";
    if (getenv("SWITCH_UNMEASURED") == NULL) { return; }
    twai_fake_reset();
    twai_port_config_defaults(&cfg);
    cfg.kept_driver_switch = true;
    CHECK(twai_port_setup(&cfg) == ESP_ERR_NOT_SUPPORTED);
}

static void case_t15_rec(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T15: REC 128 written in reset mode into listen-only, read back and reported";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_error_counters(5, 3);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_rec_write_count() == 1 && twai_fake_rec_write(0) == 128);
    CHECK(twai_fake_rec() == 128);
    CHECK(twai_fake_ll_rec_reads() >= 1);
    r = rep();
    CHECK(r.seq >= 1 && r.to_mode == CAN_PORT_MODE_LISTEN_ONLY && r.result == ESP_OK);
    CHECK(r.rec_written == 128 && r.rec_read_back == 128 && r.tec_read_back == 5);

    g_case = "T15: the status's error counters from the registers in listen-only";
    s = st();
    CHECK(s.tec == 5 && s.rec == 128);

    g_case = "T15: REC 0 written on the way out, read back and reported";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_fake_rec_write_count() == 2 && twai_fake_rec_write(1) == 0);
    r = rep();
    CHECK(r.to_mode == CAN_PORT_MODE_NORMAL && r.rec_written == 0 && r.rec_read_back == 0);
    s = st();
    CHECK(s.rec == 0);
    clean_registers();
}

static void case_t15_read_back_is_read(void)
{
    twai_port_config_t cfg;
    int reads;
    g_case = "T15: the read-back is a register read after each switch";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    reads = twai_fake_ll_rec_reads();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_ll_rec_reads() > reads);
    reads = twai_fake_ll_rec_reads();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_fake_ll_rec_reads() > reads);
}

static void case_t15_no_active_flag(void)
{
    twai_port_config_t cfg;
    g_case = "T15: a listen-only controller is error-passive: a bus error sends no active error flag";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_bus_error(1);
    CHECK(twai_fake_active_error_flags() == 1);     /* error-active in normal mode */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_fake_bus_error(3);
    CHECK(twai_fake_active_error_flags() == 1);
}

static void case_t17_held(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    twai_status_info_t d;
    twai_message_t m = msg(0x200);
    can_port_status_t s;
    g_case = "T17: with no ACK, the head retrying and four queued: each removed frame handed to the hook once, "
             "head first then the queue in order, with its tag";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);     /* as on a real bus: each unacknowledged attempt is an ACK error */
    for (uint32_t i = 0; i < 5; i++)
    {
        twai_message_t f = msg(0x100 + i);
        CHECK(twai_port_send_tagged(&f, 0, 11 + i) == ESP_OK);
    }
    twai_fake_advance(500);
    (void)twai_port_poll_alerts();
    s = st();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(g_n_held == 5);
    for (int i = 0; i < 5 && i < g_n_held; i++)
    {
        CHECK(g_held[i].m.identifier == 0x100u + (uint32_t)i && g_held[i].tag == 11u + (uint32_t)i);
        CHECK(memcmp(g_held[i].m.data, msg(0x100 + (uint32_t)i).data, 8) == 0);
    }

    g_case = "T17: counted once, as tx_discarded_switch, never as tx_failed; nothing left in the driver";
    r = rep();
    CHECK(r.held == 5);
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch + 5);
    CHECK(st().tx_failed == s.tx_failed);
    CHECK(st().tx_discarded_teardown == s.tx_discarded_teardown);
    twai_fake_driver_status(&d);
    CHECK(d.msgs_to_tx == 0 && twai_fake_tx_pending() == 0);
    CHECK(!r.driver_tx_stuck);
    CHECK(twai_fake_wire_count() == 0);

    g_case = "T17: after the switch back, a send reaches the wire";
    twai_fake_set_acked(true);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x200);
    CHECK(st().tx_failed == s.tx_failed);
    clean_registers();
}

static void case_t17_none_held(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    twai_port_switch_report_t r;
    g_case = "T17: with every frame sent before the switch, nothing removed and the hook not called";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    (void)twai_port_poll_alerts();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    r = rep();
    CHECK(g_n_held == 0 && r.held == 0 && !r.head_aborted);
    CHECK(st().tx_discarded_switch == 0);
}

static void case_t17_no_hook(void)
{
    twai_port_config_t cfg;
    g_case = "T17: with no hook the held frames are still removed and counted";
    twai_fake_reset();
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    knobs_from_env();
    twai_port_config_defaults(&cfg);
    cfg.kept_driver_switch = true;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);     /* as on a real bus: each unacknowledged attempt is an ACK error */
    for (uint32_t i = 0; i < 3; i++)
    {
        twai_message_t f = msg(0x100 + i);
        CHECK(twai_port_send(&f, 0) == ESP_OK);
    }
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(st().tx_discarded_switch == 3 && twai_fake_tx_pending() == 0);
}

/* The head on the wire, acknowledged, at the switch: one tagged frame, sent
 * and 10 us into its 222 us attempt. */
static can_port_status_t head_on_wire(twai_port_config_t *cfg, uint32_t tag)
{
    twai_message_t f = msg(0x100);
    up(cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_send_tagged(&f, 0, tag) == ESP_OK);
    twai_fake_advance(10);
    (void)twai_port_poll_alerts();
    return st();
}

static void case_t17_completed_in_wait(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T17 (t17-fix-spec, 2026-11-28): the head on the wire completes in the wait: counted as sent, "
             "not handed to the hook, not discarded";
    s = head_on_wire(&cfg, 22);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_wire_count() == 1);             /* the premise: it went out in the wait */
    CHECK(g_n_held == 0);
    r = rep();
    CHECK(r.held == 0 && r.head_sent && !r.head_aborted);
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch);
    CHECK(st().tx_failed == s.tx_failed);
    clean_registers();
}

static void case_t17_arb_lost_aborted(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T17 (t17-fix-spec): the head on the wire loses arbitration in the wait and the abort takes it out, "
             "reported TX_SUCCESS: removed, handed to the hook once with its tag, never counted sent";
    s = head_on_wire(&cfg, 21);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_arb_lost_aborted() == 1);       /* the premise: lost and aborted out in the wait */
    CHECK(twai_fake_wire_count() == 0);
    CHECK(g_n_held == 1);
    CHECK(g_n_held >= 1 && g_held[0].m.identifier == 0x100 && g_held[0].tag == 21);
    r = rep();
    CHECK(r.held == 1 && r.head_aborted && !r.head_sent);
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch + 1);
    CHECK(st().tx_failed == s.tx_failed);
    clean_registers();
}

static void case_t17_arb_lost_resent(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T17 (t17-fix-spec): the head loses arbitration in the wait, is resent and sent: on the wire once, "
             "counted once, sent or removed, never as tx_failed";
    s = head_on_wire(&cfg, 23);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_RESENT);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_arb_lost_resent() == 1);        /* the premise: lost and resent in the wait */
    r = rep();
    CHECK(r.head_sent != r.head_aborted);
    CHECK(r.held == (uint32_t)g_n_held && g_n_held == (r.head_aborted ? 1 : 0));
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch + r.held);
    CHECK(st().tx_failed == s.tx_failed);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    clean_registers();
}

static void case_t17_reabort(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T17 (t17-fix-spec c8393e54, user 2026-11-29): the abort at TS = 1 has no effect and the head stays "
             "in the buffer awaiting; the abort again at a read with TS = 0 removes it: no fallback, handed to the "
             "hook once with its tag, counted once as removed, never sent";
    s = head_on_wire(&cfg, 24);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_KEPT);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_arb_lost_kept() == 1);          /* the premise: the first abort had no effect */
    CHECK(twai_fake_ll_aborts_while_tx() == 1);     /* no abort again while TS = 1 */
    CHECK(twai_fake_ll_aborts() >= 2 && twai_fake_ll_removed() == 1);
    CHECK(twai_fake_wire_count() == 0);
    CHECK(g_n_held == 1);
    CHECK(g_n_held >= 1 && g_held[0].m.identifier == 0x100 && g_held[0].tag == 24);
    r = rep();
    CHECK(r.held == 1 && r.head_aborted && !r.head_sent);
    CHECK(!r.abort_timed_out && !r.reinstalled && !r.driver_tx_stuck);
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch + 1);
    CHECK(st().tx_failed == s.tx_failed);
    CHECK(twai_fake_tx_pending() == 0);

    g_case = "T17 (c8393e54): after the switch back, the removed head is not sent";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0);
    clean_registers();
}

/* The S3 as T19 run bench_t19_f5e2b589 measured it (switchloop-noack): each
 * unacknowledged attempt raises TEC by 8 while error-active and leaves it
 * unchanged while error-passive, and the attempt that ends with the abort
 * pending raises no bus error the driver counts. No frame can complete, so
 * the head is removed with the queue, never counted as sent (T17). */
static void s3_unacked(uint32_t tec0)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    twai_status_info_t d;
    can_port_status_t s;
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    twai_fake_set_tec_model(true);
    twai_fake_set_abort_hides_bus_error(true);
    if (tec0) { twai_fake_set_error_counters(tec0, 0); }
    for (uint32_t i = 0; i < 4; i++)
    {
        twai_message_t f = msg(0x100 + i);
        CHECK(twai_port_send_tagged(&f, 0, 31 + i) == ESP_OK);
    }
    twai_fake_advance(500);
    (void)twai_port_poll_alerts();
    s = st();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    r = rep();
    CHECK(twai_fake_aborted_attempts() == 1);       /* the premise: the head's attempt ended aborted */
    CHECK(!r.head_sent);
    CHECK(r.held == 4 && g_n_held == 4);
    for (int i = 0; i < 4 && i < g_n_held; i++)
    {
        CHECK(g_held[i].m.identifier == 0x100u + (uint32_t)i && g_held[i].tag == 31u + (uint32_t)i);
    }
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch + 4);
    CHECK(st().tx_failed == s.tx_failed);
    twai_fake_driver_status(&d);
    CHECK(d.msgs_to_tx == 0 && twai_fake_tx_pending() == 0);
    CHECK(twai_fake_wire_count() == 0);
    clean_registers();
}

static void case_t17_s3_unacked_active(void)
{
    g_case = "T17 on the S3's unacknowledged head, error-active (TEC from 0, +8 per attempt, no bus error "
             "for the aborted attempt): removed with the queue, handed to the hook, never counted as sent";
    s3_unacked(0);
}

static void case_t17_s3_unacked_passive(void)
{
    g_case = "T17 on the S3's unacknowledged head, error-passive (TEC 128, unchanged by the attempts, no bus "
             "error for the aborted attempt): removed with the queue, handed to the hook, never counted as sent";
    s3_unacked(128);
}

/* ---- T17 with T8's "empty" (user, 2026-12-31, Q201): TBS = 1 with TS = 1 -- */

/* One tagged frame of `air` us, 3 us on the wire, and an abort in its first
 * 5 us frees the buffer with the frame still going out. The caller sets what
 * becomes of the frame, then switches. */
static can_port_status_t head_just_started(twai_port_config_t *cfg, uint32_t tag, int64_t air)
{
    twai_message_t f = msg(0x100);
    up(cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_air_time_us(air);
    twai_fake_set_early_free(5);
    CHECK(twai_port_send_tagged(&f, 0, tag) == ESP_OK);
    twai_fake_advance(3);
    (void)twai_port_poll_alerts();
    return st();
}

/* To listen-only with the buffer freed early and `left` us of the frame to go:
 * it waited for the frame's end, inside the 1 ms, with no second abort (the
 * driver held no frame after the first), cut nothing and did not fall back. */
static void switch_waits_for_end(int64_t left)
{
    const int64_t t0 = twai_fake_now();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_early_frees() == 1);            /* the premise: TBS 1 with TS 1 */
    CHECK(twai_fake_now() - t0 >= left && twai_fake_now() - t0 <= left + 20);
    CHECK(twai_fake_tx_cut_by_reset() == 0 && twai_fake_tx_cut_by_stop() == 0 && twai_fake_tx_spoilt() == 0);
    CHECK(twai_fake_ll_aborts() == 1);
    CHECK(!rep().abort_timed_out && !rep().reinstalled);
    CHECK(rep().buf_at_reset == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_install_count() == 1 && st().switch_fallbacks == 0);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
}

/* The head was removed: handed to the hook once with its tag, counted once. */
static void head_removed(const can_port_status_t *before, uint32_t tag)
{
    const twai_port_switch_report_t r = rep();
    CHECK(twai_fake_wire_count() == 0);
    CHECK(g_n_held == 1);
    CHECK(g_n_held >= 1 && g_held[0].m.identifier == 0x100 && g_held[0].tag == tag);
    CHECK(r.held == 1 && r.head_aborted && !r.head_sent);
    CHECK(st().tx_discarded_switch == before->tx_discarded_switch + 1);
    CHECK(st().tx_failed == before->tx_failed);
    CHECK(st().tx_discarded_teardown == before->tx_discarded_teardown);
}

static void case_t17_early_sent(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T17 (Q201): the abort frees the buffer as the head starts; the switch waits for TS = 0: the head is on "
             "the wire whole and counts as sent";
    s = head_just_started(&cfg, 41, 222);
    switch_waits_for_end(219);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    r = rep();
    CHECK(g_n_held == 0 && r.held == 0 && r.head_sent && !r.head_aborted);
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch);
    CHECK(st().tx_failed == s.tx_failed);
    clean_registers();
}

static void early_unacked(uint32_t tec0)
{
    twai_port_config_t cfg;
    can_port_status_t s = head_just_started(&cfg, 42, 222);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    twai_fake_set_abort_hides_bus_error(true);      /* as T19 measured it: TEC alone can tell */
    twai_fake_set_tec_model(true);
    if (tec0) { twai_fake_set_error_counters(tec0, 0); }
    switch_waits_for_end(219);
    CHECK(twai_fake_aborted_attempts() == 1);       /* the premise: its one attempt ended */
    head_removed(&s, 42);
    clean_registers();
}

static void case_t17_early_unacked(void)
{
    g_case = "T17 (Q201): the same, and nobody acknowledges the head, error-active: removed, to the hook once, "
             "never counted as sent";
    early_unacked(0);
}

static void case_t17_early_unacked_passive(void)
{
    g_case = "T17 (Q201): the same, and nobody acknowledges the head, error-passive (TEC unchanged): removed, to the "
             "hook once, never counted as sent";
    early_unacked(128);
}

static void case_t17_early_arb_lost(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T17 (Q201): the same, and the head loses arbitration after the buffer is free: removed, to the hook "
             "once, never counted as sent";
    s = head_just_started(&cfg, 43, 222);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    switch_waits_for_end(219);
    head_removed(&s, 43);
    clean_registers();
}

static void case_t17_early_queue(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t r;
    can_port_status_t s;
    g_case = "T17 (Q201): the same with two frames queued behind the head: neither goes out under it; the head "
             "counts as sent, and the two are removed in order";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_air_time_us(222);
    twai_fake_set_early_free(5);
    for (uint32_t i = 0; i < 3; i++)
    {
        twai_message_t f = msg(0x100 + i);
        CHECK(twai_port_send_tagged(&f, 0, 51 + i) == ESP_OK);
    }
    twai_fake_advance(3);
    (void)twai_port_poll_alerts();
    s = st();
    switch_waits_for_end(219);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    r = rep();
    CHECK(r.held == 2 && g_n_held == 2 && r.head_sent);
    for (int i = 0; i < 2 && i < g_n_held; i++)
    {
        CHECK(g_held[i].m.identifier == 0x101u + (uint32_t)i && g_held[i].tag == 52u + (uint32_t)i);
    }
    CHECK(st().tx_discarded_switch == s.tx_discarded_switch + 2);
    CHECK(twai_fake_tx_pending() == 0);
    clean_registers();
}

/* A switch whose wait runs out, with `counted` frames removed: it waited its
 * 1 ms and no longer, then T14's fallback: one teardown and one install in
 * normal mode, and listen-only reached by the registers. */
static void switch_falls_back(const can_port_status_t *before, uint32_t counted)
{
    const int64_t t0 = twai_fake_now();
    twai_port_switch_report_t r;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_early_frees() == 1);            /* the premise: TBS 1 with TS 1 */
    CHECK(twai_fake_ll_aborts() == 1);
    CHECK(twai_fake_install_count() == 2);
    CHECK(twai_fake_install_log_mode(1) == TWAI_MODE_NORMAL);
    CHECK(twai_fake_install_log_time(1) - t0 >= 990 && twai_fake_install_log_time(1) - t0 <= 1020);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY && twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_rec() == 128);
    r = rep();
    CHECK(r.result == ESP_OK && r.abort_timed_out && r.reinstalled);
    CHECK(r.held == counted && !r.head_sent && g_n_held == (int)counted);
    CHECK(st().switch_fallbacks == before->switch_fallbacks + 1);
    CHECK(st().tx_discarded_switch == before->tx_discarded_switch + counted);
    CHECK(st().tx_discarded_teardown == before->tx_discarded_teardown);
    CHECK(st().tx_failed == before->tx_failed);
    clean_registers();
}

static void case_t17_early_ran_out(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T17/T14 (Q201): the buffer free, the head still going out when the 1 ms ends: the fallback, and the "
             "head counts as removed at the switch, not at the teardown";
    s = head_just_started(&cfg, 44, 1500);
    switch_falls_back(&s, 1);
    CHECK(g_n_held >= 1 && g_held[0].m.identifier == 0x100 && g_held[0].tag == 44);
}

/* The project's own abort (T8) frees the buffer as its frame starts: the
 * driver holds no frame, and the state is "transmitting" for `air` us. */
static can_port_status_t aborted_at_entry(twai_port_config_t *cfg, int64_t air)
{
    twai_message_t f = msg(0x100);
    twai_status_info_t d;
    up(cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_air_time_us(air);
    twai_fake_set_early_free(0);
    twai_fake_stall_next(1);
    CHECK(twai_port_send_tagged(&f, 0, 61) == ESP_OK);
    twai_fake_advance(100);
    twai_fake_race_next_abort(0);
    twai_ll_set_cmd_abort_tx(TWAI_LL_GET_HW(0));    /* what T8's abort-if-awaiting issues */
    twai_fake_driver_status(&d);
    CHECK(d.msgs_to_tx == 0 && twai_fake_early_frees() == 1);
    (void)twai_port_poll_alerts();
    return st();
}

/* No frame is the switch's: none to the hook, none counted, none reported. */
static void nothing_counted(const can_port_status_t *before)
{
    const twai_port_switch_report_t r = rep();
    CHECK(g_n_held == 0 && r.held == 0 && !r.head_sent && !r.head_aborted);
    CHECK(st().tx_discarded_switch == before->tx_discarded_switch);
    CHECK(st().tx_discarded_teardown == before->tx_discarded_teardown);
    CHECK(st().tx_failed == before->tx_failed);
}

static void case_t17_none_held_waits(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T17 (Q201): the driver holds no frame, and the one that the project aborted is still going out: the "
             "switch waits for TS = 0 with no abort, and counts no frame";
    s = aborted_at_entry(&cfg, 222);
    switch_waits_for_end(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    nothing_counted(&s);
    clean_registers();
}

static void case_t17_none_held_bound(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T17 (Q201): a frame that ends 50 us before the 1 ms does is waited for";
    s = aborted_at_entry(&cfg, 950);
    switch_waits_for_end(950);
    CHECK(twai_fake_wire_count() == 1);
    nothing_counted(&s);
    clean_registers();
}

static void case_t17_none_held_ran_out(void)
{
    twai_port_config_t cfg;
    can_port_status_t s;
    g_case = "T17/T14 (Q201): one that ends 50 us after it: the wait runs out and the switch falls back, once, also "
             "with TS = 1 just after the fallback's start; no frame is counted";
    s = aborted_at_entry(&cfg, 1050);
    twai_fake_set_start_wait(5000);
    switch_falls_back(&s, 0);
    nothing_counted(&s);
}

static void case_t17_no_frame_sent(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_status_t s;
    int64_t t0;
    g_case = "T17 (Q201): TS = 1 just after the start and no frame sent since the install: the switch does not wait "
             "and does not fall back";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_start_wait(5000);
    CHECK(twai_port_teardown() == ESP_OK && twai_port_install() == ESP_OK);
    s = st();
    t0 = twai_fake_now();
    CHECK(twai_ll_get_status(TWAI_LL_GET_HW(0)) & TWAI_LL_STATUS_TS);       /* the premise */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_now() == t0);
    CHECK(twai_fake_ll_aborts() == 0 && twai_fake_install_count() == 2);
    CHECK(!rep().abort_timed_out && !rep().reinstalled && st().switch_fallbacks == 0);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    nothing_counted(&s);

    g_case = "T17 (Q201): nor does a frame sent before the install count";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    twai_fake_set_start_wait(0);
    CHECK(twai_port_teardown() == ESP_OK && twai_port_install() == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 1);
    twai_fake_set_start_wait(5000);
    CHECK(twai_port_teardown() == ESP_OK && twai_port_install() == ESP_OK);
    t0 = twai_fake_now();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_now() == t0 && twai_fake_install_count() == 4 && st().switch_fallbacks == 0);
    clean_registers();
}

static void case_t17_listen_again(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    can_port_status_t s;
    int64_t t_normal, t0, waited;
    g_case = "T17 (Q201): a frame sent and gone, then listen-only: TS = 0, so no wait";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_send_tagged(&m, 0, 71) == ESP_OK);
    twai_fake_advance(1000);
    (void)twai_port_poll_alerts();
    CHECK(twai_fake_wire_count() == 1);
    s = st();
    twai_fake_set_start_wait(300);
    t0 = twai_fake_now();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_now() == t0);
    twai_fake_advance(1000);

    g_case = "T17 (Q201): normal, and soon listen-only again, with TS = 1 since the exit from reset mode and a frame "
             "sent earlier under the same install: the switch waits for TS = 0 with no abort, counts no frame and "
             "does not fall back";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    t_normal = twai_fake_now();
    twai_fake_advance(20);
    CHECK(twai_ll_get_status(TWAI_LL_GET_HW(0)) & TWAI_LL_STATUS_TS);       /* the premise */
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    waited = twai_fake_now() - t_normal;
    CHECK(waited >= 300 && waited <= 320);
    CHECK(twai_fake_ll_aborts() == 0);
    CHECK(!rep().abort_timed_out && !rep().reinstalled);
    CHECK(rep().buf_at_reset == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_install_count() == 1 && st().switch_fallbacks == s.switch_fallbacks);
    CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY && twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_wire_count() == 1);
    nothing_counted(&s);
    clean_registers();
}

static void case_t18_bus_errors(void)
{
    twai_port_config_t cfg;
    twai_status_info_t d;
    uint32_t at_switch;
    g_case = "T18: every bus error up to the switch counted, the last ones with no poll between them and the switch";
    up(&cfg, CAN_PORT_MODE_NORMAL);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    {
        twai_message_t f = msg(0x100);
        CHECK(twai_port_send(&f, 0) == ESP_OK);
    }
    twai_fake_advance(300);
    (void)twai_port_poll_alerts();                  /* one ACK error seen */
    twai_fake_advance(700);                         /* three more, not polled */
    twai_fake_bus_error(2);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    twai_fake_driver_status(&d);
    at_switch = d.bus_error_count;
    CHECK(at_switch >= 6);
    CHECK(st().bus_errors == at_switch);
    twai_fake_advance(10000);                       /* listen-only: nothing sent, no more ACK errors */
    twai_fake_driver_status(&d);
    CHECK(d.bus_error_count == at_switch);
}

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    {"t14_keeps_driver", case_t14_keeps_driver},
    {"t14_setup_listen_only", case_t14_setup_listen_only},
    {"t14_no_ack_is_t4", case_t14_no_ack_is_t4},
    {"t14_not_running", case_t14_not_running},
    {"t14_held_bound", case_t14_held_bound},
    {"t14_unmeasured_refused", case_t14_unmeasured_refused},
    {"t15_rec", case_t15_rec},
    {"t15_read_back_is_read", case_t15_read_back_is_read},
    {"t15_no_active_flag", case_t15_no_active_flag},
    {"t17_held", case_t17_held},
    {"t17_none_held", case_t17_none_held},
    {"t17_no_hook", case_t17_no_hook},
    {"t17_completed_in_wait", case_t17_completed_in_wait},
    {"t17_arb_lost_aborted", case_t17_arb_lost_aborted},
    {"t17_arb_lost_resent", case_t17_arb_lost_resent},
    {"t17_reabort", case_t17_reabort},
    {"t17_s3_unacked_active", case_t17_s3_unacked_active},
    {"t17_s3_unacked_passive", case_t17_s3_unacked_passive},
    {"t17_early_sent", case_t17_early_sent},
    {"t17_early_unacked", case_t17_early_unacked},
    {"t17_early_unacked_passive", case_t17_early_unacked_passive},
    {"t17_early_arb_lost", case_t17_early_arb_lost},
    {"t17_early_queue", case_t17_early_queue},
    {"t17_early_ran_out", case_t17_early_ran_out},
    {"t17_none_held_waits", case_t17_none_held_waits},
    {"t17_none_held_bound", case_t17_none_held_bound},
    {"t17_none_held_ran_out", case_t17_none_held_ran_out},
    {"t17_no_frame_sent", case_t17_no_frame_sent},
    {"t17_listen_again", case_t17_listen_again},
    {"t18_bus_errors", case_t18_bus_errors},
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
            printf("switch %s: %d checks, %d failed\n", CASES[i].name, g_checks, g_fails);
            return g_fails ? 1 : 0;
        }
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
