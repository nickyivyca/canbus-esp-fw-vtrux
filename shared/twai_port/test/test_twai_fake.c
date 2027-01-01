/*
 * The fake's own tests (SPEC.md T10; the harness tests the harness). Each
 * case states a behaviour of ESP-IDF v5.4.1's driver, as v5.4.2 keeps it
 * (or v5.4.2's, where the case says so), from its source
 * (README.md, "What it rests on"), and checks the fake does it. mutate.py
 * then breaks the fake one behaviour at a time and requires this to fail.
 *
 *   make -C shared/twai_port/test run
 */
#include "twai_fake.h"
#include "hal/twai_ll.h"
#include "soc/system_reg.h"
#include "soc/rtc_cntl_reg.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "esp_cpu.h"
#include "freertos/task.h"

#include <stdio.h>
#include <string.h>

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)

static const uint8_t D8[8] = {1, 2, 3, 4, 5, 6, 7, 8};

static twai_general_config_t gcfg(twai_mode_t mode, uint32_t txq, uint32_t rxq, uint32_t alerts)
{
    twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(4, 5, TWAI_MODE_NORMAL);
    g.mode = mode;
    g.tx_queue_len = txq;
    g.rx_queue_len = rxq;
    g.alerts_enabled = alerts;
    return g;
}

static const twai_timing_config_t T500 = TWAI_TIMING_CONFIG_500KBITS();
static const twai_filter_config_t FALL = TWAI_FILTER_CONFIG_ACCEPT_ALL();

/* Reset, install and (optionally) start. */
static void up(twai_mode_t mode, uint32_t txq, uint32_t rxq, uint32_t alerts, bool start)
{
    twai_general_config_t g = gcfg(mode, txq, rxq, alerts);
    twai_fake_reset();
    CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_OK);
    if (start) { CHECK(twai_start() == ESP_OK); }
}

static twai_message_t msg(uint32_t id, uint8_t dlc)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.data_length_code = dlc;
    memcpy(m.data, D8, dlc > 8 ? 8 : dlc);
    return m;
}

static uint32_t read_alerts(void)
{
    uint32_t a = 0;
    (void)twai_read_alerts(&a, 0);
    return a;
}

/* ------------------------------------------------------------- cases -- */

static void case_no_driver(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    uint32_t a;
    g_case = "no driver: every call ESP_ERR_INVALID_ARG (twai.c handle check)";
    twai_fake_reset();
    CHECK(twai_start() == ESP_ERR_INVALID_ARG);
    CHECK(twai_stop() == ESP_ERR_INVALID_ARG);
    CHECK(twai_driver_uninstall() == ESP_ERR_INVALID_ARG);
    CHECK(twai_transmit(&m, 0) == ESP_ERR_INVALID_ARG);
    CHECK(twai_receive(&m, 0) == ESP_ERR_INVALID_ARG);
    CHECK(twai_read_alerts(&a, 0) == ESP_ERR_INVALID_ARG);
    CHECK(twai_reconfigure_alerts(0, NULL) == ESP_ERR_INVALID_ARG);
    CHECK(twai_get_status_info(&s) == ESP_ERR_INVALID_ARG);
    CHECK(twai_initiate_recovery() == ESP_ERR_INVALID_ARG);
    CHECK(twai_clear_receive_queue() == ESP_ERR_INVALID_ARG);
    CHECK(twai_fake_wrong_state_calls() == 10);
}

static void case_install_args(void)
{
    twai_general_config_t g = gcfg(TWAI_MODE_NORMAL, 5, 5, 0);
    twai_timing_config_t t = T500;
    g_case = "install: argument checks, brp from the quanta, INVALID_STATE twice";
    twai_fake_reset();
    CHECK(twai_driver_install(NULL, &T500, &FALL) == ESP_ERR_INVALID_ARG);
    CHECK(twai_driver_install(&g, NULL, &FALL) == ESP_ERR_INVALID_ARG);
    CHECK(twai_driver_install(&g, &T500, NULL) == ESP_ERR_INVALID_ARG);
    g.controller_id = 1;
    CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_ERR_INVALID_ARG);
    g.controller_id = 0;
    g.rx_queue_len = 0;
    CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_ERR_INVALID_ARG);
    g.rx_queue_len = 5;
    t.quanta_resolution_hz = 3000000;           /* does not divide 80 MHz */
    CHECK(twai_driver_install(&g, &t, &FALL) == ESP_ERR_INVALID_ARG);
    t.quanta_resolution_hz = 0;
    t.brp = 7;                                  /* odd */
    CHECK(twai_driver_install(&g, &t, &FALL) == ESP_ERR_INVALID_ARG);
    t.brp = 0;
    CHECK(twai_driver_install(&g, &t, &FALL) == ESP_ERR_INVALID_ARG);
    CHECK(!twai_fake_installed());
    CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_OK);
    CHECK(twai_fake_installed_brp() == 8);
    CHECK(twai_fake_bit_ns() == 2000);
    CHECK(twai_fake_state() == TWAI_STATE_STOPPED);
    CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_ERR_INVALID_STATE);
    CHECK(twai_fake_install_count() == 1);
    twai_fake_fail_install_next(ESP_ERR_NO_MEM);
    CHECK(twai_driver_uninstall() == ESP_OK);
    CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_ERR_NO_MEM);
    CHECK(!twai_fake_installed());
}

static void case_states(void)
{
    g_case = "states: start from STOPPED only, stop from RUNNING only, uninstall from STOPPED or BUS_OFF";
    up(TWAI_MODE_NORMAL, 5, 5, 0, false);
    CHECK(twai_stop() == ESP_ERR_INVALID_STATE);
    CHECK(twai_start() == ESP_OK);
    CHECK(twai_start() == ESP_ERR_INVALID_STATE);
    CHECK(twai_driver_uninstall() == ESP_ERR_INVALID_STATE);
    CHECK(twai_initiate_recovery() == ESP_ERR_INVALID_STATE);
    CHECK(twai_stop() == ESP_OK);
    CHECK(twai_driver_uninstall() == ESP_OK);
    twai_fake_fail_start_next(ESP_ERR_INVALID_STATE);
    up(TWAI_MODE_NORMAL, 5, 5, 0, false);
    twai_fake_fail_start_next(ESP_FAIL);
    CHECK(twai_start() == ESP_FAIL);
    CHECK(twai_fake_installed() && twai_fake_state() == TWAI_STATE_STOPPED);
}

static void case_listen_only_first(void)
{
    twai_message_t m = msg(0x100, 8);
    g_case = "transmit: listen-only refused (NOT_SUPPORTED) before the state is checked";
    up(TWAI_MODE_LISTEN_ONLY, 5, 5, 0, false);
    CHECK(twai_transmit(&m, 0) == ESP_ERR_NOT_SUPPORTED);
    CHECK(twai_start() == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_ERR_NOT_SUPPORTED);
    CHECK(twai_fake_listen_only_tx_attempts() == 2);
    CHECK(twai_fake_sent_count() == 0);
    m.data_length_code = 9;
    CHECK(twai_transmit(&m, 0) == ESP_ERR_INVALID_ARG);
}

static void case_tx_capacity(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    g_case = "transmit: the buffer plus tx_queue_len; then TIMEOUT, or ESP_FAIL with no queue";
    up(TWAI_MODE_NORMAL, 2, 5, 0, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 5) == ESP_ERR_TIMEOUT);     /* no wait hook */
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 3);
    up(TWAI_MODE_NORMAL, 0, 5, 0, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_FAIL);
}

static void case_air_time(void)
{
    twai_message_t m = msg(0x100, 8);
    g_case = "air time: 111 bits at 2 us for a standard 8-byte frame, back to back";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE, true);
    CHECK(twai_fake_frame_us(8, false, false, 2000) == 222);
    CHECK(twai_fake_frame_us(0, true, false, 2000) == 134);
    CHECK(twai_fake_frame_us(8, false, true, 2000) == 94);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(221);
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->t_done == 222);
    CHECK(read_alerts() == TWAI_ALERT_TX_SUCCESS);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 2 && twai_fake_wire(1)->t_done == 444);
    CHECK(read_alerts() == (TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE));
    twai_fake_set_air_time_us(200);
    twai_fake_set_air_time_id(0x200, 50);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x200;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(250);
    CHECK(twai_fake_wire_count() == 4 && twai_fake_wire(3)->t_done == 444 + 250);
}

static void case_alerts(void)
{
    twai_message_t m = msg(0x100, 8);
    uint32_t cur = 0, a = 1;
    g_case = "alerts: latched only if enabled when they occur; reconfigure hands back the triggered";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_reconfigure_alerts(TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_BUS_ERROR, &cur) == ESP_OK);
    CHECK(cur == 0);
    CHECK(twai_read_alerts(&a, 0) == ESP_ERR_TIMEOUT && a == 0);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_reconfigure_alerts(TWAI_ALERT_TX_SUCCESS, &cur) == ESP_OK);
    CHECK(cur == TWAI_ALERT_TX_SUCCESS);     /* the triggered, not the old mask */
    /* The semaphore was given and is still there; the alerts were cleared. */
    CHECK(twai_read_alerts(&a, 0) == ESP_OK && a == 0);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_read_alerts(&a, 0) == ESP_OK && a == TWAI_ALERT_TX_SUCCESS);
    CHECK(twai_read_alerts(&a, 0) == ESP_ERR_TIMEOUT);
    twai_fake_fail_reconfigure_alerts(true);
    CHECK(twai_reconfigure_alerts(0, NULL) == ESP_ERR_INVALID_STATE);
}

static void case_rx(void)
{
    twai_message_t m;
    twai_status_info_t s;
    g_case = "receive: only while running; a full queue loses (rx_missed); a stop keeps the queue";
    up(TWAI_MODE_NORMAL, 5, 2, TWAI_ALERT_RX_QUEUE_FULL, false);
    twai_fake_deliver_std(0x10, D8, 8);
    CHECK(twai_fake_rx_not_received() == 1 && twai_fake_rx_pending() == 0);
    CHECK(twai_start() == ESP_OK);
    twai_fake_deliver_std(0x11, D8, 8);
    twai_fake_deliver_std(0x12, D8, 8);
    twai_fake_deliver_std(0x13, D8, 8);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_rx == 2 && s.rx_missed_count == 1);
    CHECK(read_alerts() == TWAI_ALERT_RX_QUEUE_FULL);
    CHECK(twai_stop() == ESP_OK);
    CHECK(twai_receive(&m, 0) == ESP_OK && m.identifier == 0x11);
    CHECK(twai_start() == ESP_OK);                      /* resets the queue */
    CHECK(twai_receive(&m, 0) == ESP_ERR_TIMEOUT);
    CHECK(twai_fake_rx_discarded() == 1);
    twai_fake_rx_overrun(3);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.rx_overrun_count == 3);
    CHECK(twai_clear_receive_queue() == ESP_OK);
}

static void case_filter(void)
{
    twai_general_config_t g = gcfg(TWAI_MODE_NORMAL, 5, 5, 0);
    twai_filter_config_t f;
    g_case = "acceptance filter: single-filter mode, standard IDs in bits 31-21";
    twai_fake_reset();
    f.acceptance_code = 0x123u << 21;
    f.acceptance_mask = ~(0x7FFu << 21);
    f.single_filter = true;
    CHECK(twai_driver_install(&g, &T500, &f) == ESP_OK);
    CHECK(twai_start() == ESP_OK);
    twai_fake_deliver_std(0x124, D8, 8);
    twai_fake_deliver_std(0x123, D8, 8);
    CHECK(twai_fake_rx_pending() == 1 && twai_fake_rx_filtered() == 1);
}

static void case_bus_off(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    g_case = "bus-off: one alert per episode, queues kept, recovery ends STOPPED after 1408 bits";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_BUS_OFF | TWAI_ALERT_BUS_RECOVERED, true);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_deliver_std(0x20, D8, 8);
    twai_fake_bus_off();
    CHECK(read_alerts() == TWAI_ALERT_BUS_OFF);
    twai_fake_bus_off();                    /* already bus-off: not an event */
    CHECK(read_alerts() == 0);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.state == TWAI_STATE_BUS_OFF && s.msgs_to_tx == 2);
    CHECK(twai_receive(&m, 0) == ESP_OK && m.identifier == 0x20);
    CHECK(twai_transmit(&m, 0) == ESP_ERR_INVALID_STATE);
    CHECK(twai_stop() == ESP_ERR_INVALID_STATE);
    twai_fake_deliver_std(0x21, D8, 8);
    CHECK(twai_fake_rx_pending() == 0);
    CHECK(twai_initiate_recovery() == ESP_OK);
    CHECK(twai_fake_tx_discarded_by_recovery() == 2);
    CHECK(twai_fake_state() == TWAI_STATE_RECOVERING);
    CHECK(twai_driver_uninstall() == ESP_ERR_INVALID_STATE);
    twai_fake_advance(2815);
    CHECK(twai_fake_state() == TWAI_STATE_RECOVERING);
    twai_fake_advance(1);
    CHECK(twai_fake_state() == TWAI_STATE_STOPPED);
    CHECK(read_alerts() == TWAI_ALERT_BUS_RECOVERED);
    CHECK(twai_start() == ESP_OK);

    g_case = "bus-off: uninstall from bus-off discards the queue; manual recovery";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_auto_recovery(false);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_bus_off();
    CHECK(twai_initiate_recovery() == ESP_OK);
    twai_fake_advance(100000);
    CHECK(twai_fake_state() == TWAI_STATE_RECOVERING);
    twai_fake_complete_recovery();
    CHECK(twai_fake_state() == TWAI_STATE_STOPPED);
    CHECK(twai_start() == ESP_OK);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_bus_off();
    CHECK(twai_driver_uninstall() == ESP_OK);
    CHECK(twai_fake_tx_discarded_by_uninstall() == 1);
}

static void case_inflight_branch(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    g_case = "bus-off branch a: the frame in the buffer booked failed";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_FAILED | TWAI_ALERT_BUS_OFF, true);
    twai_fake_set_busoff_inflight_fails(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_bus_off_after_sent(1);
    twai_fake_advance(222);
    CHECK(twai_fake_state() == TWAI_STATE_BUS_OFF);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 1 && s.msgs_to_tx == 0);
    CHECK(twai_fake_tx_failed_at_busoff() == 1 && twai_fake_wire_count() == 1);
    CHECK(read_alerts() == (TWAI_ALERT_TX_FAILED | TWAI_ALERT_BUS_OFF));

    /* ESP-IDF v5.4.2 twai.c:194-197: while bus-off the handler loads no next
     * frame and raises TX_IDLE; the queued frame stays counted until
     * recovery discards it (v5.4.1 loaded it into the buffer, no TX_IDLE). */
    g_case = "bus-off branch a, a frame queued: none loaded, TX_IDLE, recovery discards it (v5.4.2)";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_FAILED | TWAI_ALERT_TX_IDLE | TWAI_ALERT_BUS_OFF, true);
    twai_fake_set_busoff_inflight_fails(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_bus_off_after_sent(1);
    twai_fake_advance(222);
    CHECK(twai_fake_state() == TWAI_STATE_BUS_OFF);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 1 && s.msgs_to_tx == 1);
    CHECK(twai_fake_tx_failed_at_busoff() == 1 && twai_fake_wire_count() == 1);
    CHECK(read_alerts() == (TWAI_ALERT_TX_FAILED | TWAI_ALERT_TX_IDLE | TWAI_ALERT_BUS_OFF));
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_total_tx_failed() == 1);
    CHECK(twai_initiate_recovery() == ESP_OK);
    CHECK(twai_fake_tx_discarded_by_recovery() == 1);
    twai_fake_advance(2816);
    CHECK(twai_fake_state() == TWAI_STATE_STOPPED && twai_start() == ESP_OK);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 0);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 2);
}

static void case_ack(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    g_case = "no ACK: normal mode retransmits for ever, single-shot fails once, no-ACK mode completes";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_FAILED, true);
    twai_fake_set_acked(false);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(100000);
    CHECK(twai_fake_wire_count() == 0 && twai_fake_tx_pending() == 1);
    twai_fake_set_acked(true);
    twai_fake_advance(221);
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1);
    twai_fake_set_acked(false);
    m.ss = 1;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 1 && s.msgs_to_tx == 0);
    CHECK(read_alerts() == TWAI_ALERT_TX_FAILED);
    up(TWAI_MODE_NO_ACK, 5, 5, 0, true);
    twai_fake_set_acked(false);
    m.ss = 0;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1);
}

static void case_stop_discards(void)
{
    twai_message_t m = msg(0x100, 8);
    g_case = "stop: the frame on the wire cut, the queue discarded, the IDs recorded";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x102;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(300);                 /* 0x100 done, 0x101 on the wire */
    CHECK(twai_stop() == ESP_OK);
    CHECK(twai_fake_wire_count() == 1);
    CHECK(twai_fake_tx_cut_by_stop() == 1 && twai_fake_tx_discarded_by_stop() == 1);
    CHECK(twai_fake_dropped_at_stop_count() == 2);
    CHECK(twai_fake_dropped_at_stop_id(0) == 0x101 && twai_fake_dropped_at_stop_id(1) == 0x102);
}

static void case_counters_reinstall(void)
{
    twai_status_info_t s;
    g_case = "reinstall: the driver's counts restart at zero; the fake's totals do not";
    up(TWAI_MODE_NORMAL, 5, 1, 0, true);
    twai_fake_deliver_std(0x1, D8, 8);
    twai_fake_deliver_std(0x2, D8, 8);
    twai_fake_bus_error(4);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.rx_missed_count == 1 && s.bus_error_count == 4);
    CHECK(twai_stop() == ESP_OK);
    CHECK(twai_driver_uninstall() == ESP_OK);
    {
        twai_general_config_t g = gcfg(TWAI_MODE_NORMAL, 5, 1, 0);
        CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_OK);
    }
    CHECK(twai_get_status_info(&s) == ESP_OK && s.rx_missed_count == 0 && s.bus_error_count == 0);
    CHECK(twai_fake_total_rx_missed() == 1);
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_error_counter == 9 && s.rx_error_counter == 7);
    up(TWAI_MODE_LISTEN_ONLY, 5, 1, 0, true);
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_error_counter == 0 && s.rx_error_counter == 0);
}

static void case_registers(twai_fake_chip_t chip)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = chip == TWAI_FAKE_CHIP_C3 ? "registers (C3): TBS, TS, and the measured abort"
                                       : "registers (S3): as the C3, every call counted unmeasured";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE, true);
    twai_fake_set_chip(chip);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_ll_get_status(hw) == 0);                 /* awaiting */
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_removed() == 1);
    CHECK(read_alerts() == TWAI_ALERT_TX_SUCCESS);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TS);  /* 0x101 loaded, on the wire */
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts_while_tx() == 1 && twai_fake_ll_removed() == 1);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x101);
    CHECK(twai_fake_ll_aborts() == 2);
    CHECK(twai_fake_ll_unmeasured_calls() == (chip == TWAI_FAKE_CHIP_C3 ? 0 : 5));
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
}

/* A wait hook that moves the clock and runs a scripted action. */
static int g_wait_calls;
static int g_wait_action;
static bool test_wait(int64_t deadline, void *ctx)
{
    (void)ctx;
    g_wait_calls++;
    if (g_wait_action == 1) { twai_fake_deliver_std(0x55, D8, 8); }
    if (g_wait_action == 2)
    {
        CHECK(twai_fake_in_receive());
        (void)twai_stop();
        (void)twai_driver_uninstall();
    }
    g_wait_action = 0;
    {
        int64_t step = deadline - twai_fake_now();
        twai_fake_advance(step < 1000 ? step : 1000);
    }
    return true;
}

static void case_wait_hook(void)
{
    twai_message_t m;
    g_case = "receive with a wait: the hook runs, the deadline holds, a teardown inside it is counted";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_wait_hook(test_wait, NULL);
    g_wait_calls = 0;
    g_wait_action = 1;
    CHECK(twai_receive(&m, 200) == ESP_OK && m.identifier == 0x55);
    CHECK(g_wait_calls == 1 && twai_fake_now() == 1000);
    CHECK(twai_receive(&m, 5) == ESP_ERR_TIMEOUT);
    CHECK(twai_fake_now() == 6000);
    g_wait_action = 2;
    CHECK(twai_receive(&m, 200) == ESP_ERR_INVALID_STATE);
    CHECK(twai_fake_unsafe_teardowns() == 2);
    twai_fake_set_wait_hook(NULL, NULL);
}

static int64_t g_ext_clock;
static int64_t ext_clock(void *ctx) { (void)ctx; return g_ext_clock; }

static void case_clock_adapter(void)
{
    twai_message_t m = msg(0x100, 8);
    g_case = "clock adapter: the project's clock drives completions";
    twai_fake_set_clock(ext_clock, NULL);
    g_ext_clock = 5000;
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_fake_sent(0)->t_queued == 5000);
    g_ext_clock = 5221;
    CHECK(twai_fake_wire_count() == 0);
    g_ext_clock = 5222;
    CHECK(twai_fake_wire_count() == 1);
    twai_fake_set_clock(NULL, NULL);
}

static void case_self_reception(void)
{
    twai_message_t m = msg(0x51, 6);
    g_case = "self-reception: a frame sent with self = 1 comes back to the receive queue";
    up(TWAI_MODE_NO_ACK, 5, 5, 0, true);
    m.self = 1;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(twai_fake_self_received() == 1 && twai_fake_rx_pending() == 1);
}

static void case_timing_modes(void)
{
    twai_message_t m = msg(0x100, 8);
    g_case = "INSTANT completes in the call; HELD waits for the flush";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE, true);
    twai_fake_set_tx_timing(TWAI_FAKE_TX_INSTANT);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_tx_pending() == 0);
    twai_fake_set_tx_timing(TWAI_FAKE_TX_HELD);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(100000);
    CHECK(twai_fake_tx_pending() == 2);
    (void)read_alerts();
    twai_fake_flush_tx();
    CHECK(twai_fake_wire_count() == 3);
    CHECK(read_alerts() == (TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE));
    CHECK(twai_stop() == ESP_OK && twai_fake_tx_cut_by_stop() == 0);
}

static void case_rules(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    g_case = "test rules: refuse by ID with its code, fail by ID after its air time";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_refuse(0x100, 1, ESP_ERR_TIMEOUT);
    CHECK(twai_transmit(&m, 0) == ESP_ERR_TIMEOUT);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_fail(0x200, -1);
    m.identifier = 0x200;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10000);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 2);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_failed_by_rule() == 2);
    CHECK(twai_fake_refused_by_rule() == 1);
    CHECK(twai_fake_max_inflight() == 3);
}

static void case_tick_length(void)
{
    twai_message_t m;
    g_case = "tick length: a wait of n ticks is n x the tick";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_tick_us(10000);
    twai_fake_set_wait_hook(test_wait, NULL);
    CHECK(twai_receive(&m, 2) == ESP_ERR_TIMEOUT && twai_fake_now() == 20000);
    twai_fake_set_wait_hook(NULL, NULL);
    twai_fake_set_tick_us(1000);
}

/* --------------------------------------------- the peripheral (T12) -- */

static bool clk_bit(void) { return (REG_READ(SYSTEM_PERIP_CLK_EN0_REG) & SYSTEM_TWAI_CLK_EN) != 0; }
static bool rst_bit(void) { return (REG_READ(SYSTEM_PERIP_RST_EN0_REG) & SYSTEM_TWAI_RST) != 0; }

static void case_periph_driver(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "peripheral: install turns the clock on, in reset mode until start; stop; uninstall turns it off";
    twai_fake_reset();
    CHECK(!clk_bit() && !rst_bit());
    CHECK(!twai_ll_is_in_reset_mode(hw) && twai_fake_ll_unclocked_calls() == 1);
    up(TWAI_MODE_NORMAL, 5, 5, 0, false);
    CHECK(clk_bit() && !rst_bit());
    CHECK(twai_ll_is_in_reset_mode(hw));
    CHECK(twai_start() == ESP_OK);
    CHECK(!twai_ll_is_in_reset_mode(hw));
    CHECK(twai_stop() == ESP_OK);
    CHECK(twai_ll_is_in_reset_mode(hw));
    CHECK(twai_driver_uninstall() == ESP_OK);
    CHECK(!clk_bit());
    CHECK(twai_fake_ll_unclocked_calls() == 0);        /* since up()'s reset */
    CHECK(twai_fake_reg_reads() == 3 && twai_fake_reg_unknown_reads() == 0);
    CHECK(REG_READ(DR_REG_SYSTEM_BASE + 0x014) == 0 && twai_fake_reg_unknown_reads() == 1);

    g_case = "peripheral: with the reset held the registers cannot be used";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_periph(true, true);
    CHECK(clk_bit() && rst_bit());
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_ll_get_tec(hw) == 0 && twai_ll_get_status(hw) == 0);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_ll_reset_entries() == 0 && !twai_fake_in_reset_mode());
    CHECK(twai_fake_ll_unclocked_calls() == 3);
    twai_fake_set_periph(true, false);
    CHECK(twai_ll_get_tec(hw) == 9 && twai_ll_get_rec(hw) == 7);
}

static void case_periph_bus_off(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "reset mode: bus-off enters it, recovery leaves it, a completed recovery enters it; BS meanwhile";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
    twai_fake_bus_off();
    CHECK(twai_ll_is_in_reset_mode(hw));
    CHECK(twai_ll_get_status(hw) == (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_BS));
    CHECK(twai_initiate_recovery() == ESP_OK);
    CHECK(!twai_ll_is_in_reset_mode(hw));
    CHECK(twai_ll_get_status(hw) == (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_BS));
    twai_fake_advance(2816);
    CHECK(twai_fake_state() == TWAI_STATE_STOPPED);
    CHECK(twai_ll_is_in_reset_mode(hw));
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
}

static void case_ll_reset_mode(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "reset mode from outside the driver: the frame on the wire cut, nothing sent or received, the driver RUNNING";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_BUS_OFF, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(100);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TS);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_ll_is_in_reset_mode(hw) && twai_fake_ll_reset_entries() == 1);
    CHECK(twai_fake_tx_cut_by_reset() == 1);
    CHECK(twai_ll_get_status(hw) == 0);
    CHECK(twai_fake_state() == TWAI_STATE_RUNNING);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0 && twai_fake_tx_pending() == 2);
    twai_fake_deliver_std(0x30, D8, 8);
    CHECK(twai_fake_rx_pending() == 0 && twai_fake_rx_not_received() == 1);
    twai_fake_bus_off();
    CHECK(twai_fake_state() == TWAI_STATE_RUNNING && read_alerts() == 0);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_ll_reset_entries() == 1);

    g_case = "reset mode from outside the driver: an abort does nothing; start takes it out";
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts() == 1 && twai_fake_ll_removed() == 0 && twai_fake_tx_pending() == 2);
    CHECK(twai_stop() == ESP_OK && twai_start() == ESP_OK);
    CHECK(!twai_ll_is_in_reset_mode(hw));
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "reset mode from outside the driver: an awaiting frame is not cut";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_ll_reset_entries() == 1 && twai_fake_tx_cut_by_reset() == 0);

    g_case = "reset mode from outside the driver: a recovery under way does not complete";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_bus_off();
    CHECK(twai_initiate_recovery() == ESP_OK);
    twai_ll_enter_reset_mode(hw);
    twai_fake_advance(100000);
    CHECK(twai_fake_state() == TWAI_STATE_RECOVERING);
}

static void case_status_rs_es(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "status: RS while receiving, cut by reset mode; ES at an error counter of 96";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_receiving(500);
    CHECK(twai_ll_get_status(hw) == (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_RS));
    twai_fake_advance(499);
    CHECK(twai_ll_get_status(hw) & TWAI_LL_STATUS_RS);
    twai_fake_advance(1);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
    twai_fake_set_receiving(500);
    twai_ll_enter_reset_mode(hw);
    CHECK(!(twai_ll_get_status(hw) & TWAI_LL_STATUS_RS));
    CHECK(twai_stop() == ESP_OK && twai_start() == ESP_OK);
    CHECK(!(twai_ll_get_status(hw) & TWAI_LL_STATUS_RS));
    twai_fake_set_error_counters(95, 95);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
    twai_fake_set_error_counters(96, 0);
    CHECK(twai_ll_get_status(hw) == (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_ES));
    twai_fake_set_error_counters(0, 96);
    CHECK(twai_ll_get_status(hw) == (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_ES));
}

/* The controller waits for an idle bus just out of reset mode
 * (twai_fake_set_start_wait). */
static void case_start_wait(void)
{
    const uint32_t waits = TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_TS | TWAI_LL_STATUS_RS;
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "start wait: off unless set";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);

    g_case = "start wait: TS 1 with RS 1 for its length after a start, and no longer";
    twai_fake_set_start_wait(300);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);        /* from the next start on */
    CHECK(twai_stop() == ESP_OK && twai_start() == ESP_OK);
    CHECK(twai_ll_get_status(hw) == waits);
    twai_fake_advance(299);
    CHECK(twai_ll_get_status(hw) == waits);
    twai_fake_advance(1);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);

    g_case = "start wait: again after a register-level exit from reset mode; not in reset mode, which cuts nothing";
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
    twai_ll_exit_reset_mode(hw);
    CHECK(twai_ll_get_status(hw) == waits);
    twai_fake_advance(100);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS && twai_fake_tx_cut_by_reset() == 0);

    g_case = "start wait: not after a stop";
    twai_ll_exit_reset_mode(hw);
    CHECK(twai_ll_get_status(hw) == waits);
    CHECK(twai_stop() == ESP_OK);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);

    g_case = "start wait: gone at a fake reset";
    CHECK(twai_start() == ESP_OK && twai_ll_get_status(hw) == waits);
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_ll_get_status(hw) == TWAI_LL_STATUS_TBS);
}

static void case_counter_registers(void)
{
    twai_status_info_t s;
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "error counter registers: read as set, in listen-only too, where the driver reports 0";
    up(TWAI_MODE_LISTEN_ONLY, 5, 5, 0, true);
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_ll_get_tec(hw) == 9 && twai_ll_get_rec(hw) == 7);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_error_counter == 0);
}

static int g_ext_waits;
static bool ext_wait(int64_t deadline, void *ctx)
{
    (void)ctx;
    g_ext_waits++;
    g_ext_clock = deadline;
    return true;
}

static void case_delay_us(void)
{
    twai_message_t m = msg(0x100, 8);
    g_case = "esp_rom_delay_us: moves the fake's clock, frames complete in it";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    esp_rom_delay_us(2);
    esp_rom_delay_us(2);
    esp_rom_delay_us(2);
    CHECK(twai_fake_now() == 6);
    CHECK(twai_fake_delay_calls() == 3 && twai_fake_delay_us_total() == 6);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    esp_rom_delay_us(222);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "esp_rom_delay_us: with a clock adapter, the wait hook to the deadline; with none, only counted";
    twai_fake_set_clock(ext_clock, NULL);
    g_ext_clock = 1000;
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_wait_hook(ext_wait, NULL);
    g_ext_waits = 0;
    esp_rom_delay_us(50);
    CHECK(g_ext_clock == 1050 && g_ext_waits == 1);
    twai_fake_set_wait_hook(NULL, NULL);
    esp_rom_delay_us(50);
    CHECK(g_ext_clock == 1050 && twai_fake_delay_calls() == 2);
    twai_fake_set_clock(NULL, NULL);
}

static bool ext_wait_gives_up(int64_t deadline, void *ctx)
{
    (void)ctx;
    (void)deadline;
    g_ext_clock += 10;          /* moves a little, then gives up */
    return false;
}

static void case_esp_timer(void)
{
    twai_status_info_t s;
    int64_t t;
    g_case = "esp_timer_get_time: the fake's own clock, moved by advance and by delays";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    t = esp_timer_get_time();
    CHECK(t == twai_fake_now());
    twai_fake_advance(5);
    esp_rom_delay_us(10);
    CHECK(esp_timer_get_time() == t + 15 && esp_timer_get_time() == twai_fake_now());

    g_case = "esp_timer_get_time: a register read or a status read moves it not at all";
    t = esp_timer_get_time();
    (void)twai_get_status_info(&s);
    CHECK(esp_timer_get_time() == t);

    g_case = "esp_timer_get_time: an adapter whose hook reaches the deadline: the adapter's time";
    twai_fake_set_clock(ext_clock, NULL);
    g_ext_clock = 1000;
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_wait_hook(ext_wait, NULL);
    CHECK(esp_timer_get_time() == 1000);
    esp_rom_delay_us(50);
    CHECK(g_ext_clock == 1050 && esp_timer_get_time() == 1050);

    g_case = "esp_timer_get_time: an adapter and no hook: it moves by each delay, the clock does not";
    twai_fake_set_wait_hook(NULL, NULL);
    esp_rom_delay_us(50);
    esp_rom_delay_us(30);
    CHECK(g_ext_clock == 1050 && twai_fake_now() == 1050 && esp_timer_get_time() == 1130);
    g_ext_clock = 1100;                         /* the project's clock moves on */
    CHECK(esp_timer_get_time() == 1180);

    g_case = "esp_timer_get_time: a hook that gives up short of the deadline: the rest counted";
    twai_fake_set_wait_hook(ext_wait_gives_up, NULL);
    esp_rom_delay_us(40);                       /* the hook moves 10, gives up 30 short */
    CHECK(g_ext_clock == 1110 && esp_timer_get_time() == 1110 + 80 + 30);

    g_case = "esp_timer_get_time: twai_fake_reset() clears the unseen waits";
    twai_fake_set_wait_hook(NULL, NULL);
    twai_fake_reset();
    CHECK(esp_timer_get_time() == g_ext_clock);
    twai_fake_set_clock(NULL, NULL);
    twai_fake_reset();
}

static void case_periph_s3(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "peripheral (S3): REG_READ and the reset-mode and counter calls counted unmeasured";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    (void)clk_bit();
    (void)twai_ll_is_in_reset_mode(hw);
    (void)twai_ll_get_tec(hw);
    (void)twai_ll_get_rec(hw);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_ll_unmeasured_calls() == 5);
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
}

/* --------------------------------- the register-level switch (T14-T18) -- */

#define TXBITS (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_TS)
#define TXALERTS (TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_FAILED | TWAI_ALERT_BUS_ERROR)

/* Into listen-only or out of it as code outside the driver would. */
static void ll_switch(twai_mode_t mode, uint32_t rec)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_ll_enter_reset_mode(hw);
    twai_ll_set_mode(hw, mode);
    twai_ll_set_rec(hw, rec);
    twai_ll_exit_reset_mode(hw);
}

static void case_mode_register(void)
{
    g_case = "mode register: listen-only at install, the install's at start, listen-only at stop and bus-off";
    up(TWAI_MODE_NORMAL, 5, 5, 0, false);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_start() == ESP_OK);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_NORMAL);
    CHECK(twai_fake_tec() == 0 && twai_fake_rec() == 0);
    CHECK(twai_stop() == ESP_OK && twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_start() == ESP_OK);
    twai_fake_bus_off();
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);

    g_case = "error counters: install writes both 0; start in listen-only writes REC 128 (LISTEN_ONLY_DOM)";
    up(TWAI_MODE_LISTEN_ONLY, 5, 5, 0, false);
    CHECK(twai_fake_tec() == 0 && twai_fake_rec() == 0);
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_start() == ESP_OK);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_tec() == 0 && twai_fake_rec() == 128);
    CHECK(twai_fake_rec_write_count() == 0);
    twai_fake_set_error_counters(9, 7);
    CHECK(twai_stop() == ESP_OK && twai_driver_uninstall() == ESP_OK);
    {
        twai_general_config_t g = gcfg(TWAI_MODE_NORMAL, 5, 5, 0);
        CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_OK);
    }
    CHECK(twai_fake_tec() == 0 && twai_fake_rec() == 0);
    up(TWAI_MODE_NO_ACK, 5, 5, 0, true);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_NO_ACK && twai_fake_rec() == 0);
}

static void case_ll_switch(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    g_case = "switch: the mode and REC written only in reset mode; a write outside it counted and lost";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_ll_set_mode(hw, TWAI_MODE_LISTEN_ONLY);
    twai_ll_set_rec(hw, 128);
    twai_ll_set_tec(hw, 5);
    CHECK(twai_fake_ll_writes_outside_reset() == 3);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_NORMAL && twai_fake_rec() == 0 && twai_fake_tec() == 0);
    CHECK(twai_fake_rec_write_count() == 0);
    twai_ll_enter_reset_mode(hw);
    twai_ll_set_mode(hw, TWAI_MODE_LISTEN_ONLY);
    twai_ll_set_rec(hw, 128);
    twai_ll_set_tec(hw, 5);
    CHECK(twai_fake_ll_writes_outside_reset() == 3);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY && twai_fake_rec() == 128 && twai_fake_tec() == 5);
    CHECK(twai_fake_rec_write_count() == 1 && twai_fake_rec_write(0) == 128);
    twai_ll_exit_reset_mode(hw);
    CHECK(!twai_ll_is_in_reset_mode(hw) && twai_fake_ll_exits_misused() == 0);
    CHECK(twai_ll_get_rec(hw) == 128 && twai_fake_ll_rec_reads() == 1);

    g_case = "switch to listen-only: the driver still normal, its send accepted, nothing sent; frames received";
    CHECK(twai_fake_mode() == TWAI_MODE_NORMAL && twai_fake_state() == TWAI_STATE_RUNNING);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0 && twai_fake_tx_pending() == 1);
    CHECK((twai_ll_get_status(hw) & TXBITS) == 0);              /* reads as awaiting */
    twai_fake_deliver_std(0x30, D8, 8);
    CHECK(twai_fake_rx_pending() == 1);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.rx_error_counter == 128);  /* driver mode normal */

    g_case = "switch back to normal (KEEP): the held frame not sent; an abort removes it, TX_SUCCESS; the next one sent";
    twai_fake_set_tx_timing(TWAI_FAKE_TX_TIMED);
    ll_switch(TWAI_MODE_NORMAL, 0);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_NORMAL && twai_fake_rec() == 0);
    CHECK(twai_fake_tx_kept_by_reset() == 1);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0 && (twai_ll_get_status(hw) & TXBITS) == 0);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_removed() == 1 && twai_fake_tx_pending() == 0);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "switch: an exit from a reset mode the driver keeps is counted and does nothing";
    CHECK(twai_stop() == ESP_OK);
    twai_ll_exit_reset_mode(hw);
    CHECK(twai_fake_ll_exits_misused() == 1 && twai_ll_is_in_reset_mode(hw));
    CHECK(twai_start() == ESP_OK);
    twai_ll_exit_reset_mode(hw);                    /* not in reset mode: nothing */
    CHECK(twai_fake_ll_exits_misused() == 1);
}

static void case_reset_tx(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    g_case = "reset mode, a frame on the wire, RESUME: sent once reset mode is left";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_reset_tx(TWAI_FAKE_RESET_TX_RESUME);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(100);
    twai_ll_enter_reset_mode(hw);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0);
    twai_ll_exit_reset_mode(hw);
    twai_fake_advance(221);
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_tx_kept_by_reset() == 0);

    g_case = "reset mode, a frame on the wire, RELEASE: buffer free, the driver's count stuck, later sends queue for ever";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_reset_tx(TWAI_FAKE_RESET_TX_RELEASE);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(100);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_tx_released_by_reset() == 1 && twai_fake_driver_buf_stuck());
    twai_ll_exit_reset_mode(hw);
    CHECK((twai_ll_get_status(hw) & TXBITS) == TWAI_LL_STATUS_TBS);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 2);
    CHECK(twai_clear_transmit_queue() == ESP_OK);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 1);
    CHECK(twai_stop() == ESP_OK && twai_start() == ESP_OK);
    CHECK(!twai_fake_driver_buf_stuck());
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "reset mode, a frame on the wire, KEEP (default): cut, kept without its request, not sent after";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(100);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_tx_cut_by_reset() == 1 && twai_fake_tx_kept_by_reset() == 1);
    twai_ll_exit_reset_mode(hw);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0 && twai_fake_tx_pending() == 1);
    CHECK((twai_ll_get_status(hw) & TXBITS) == 0 && !twai_fake_driver_buf_stuck());
}

static void case_abort_unacked(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    g_case = "abort during an unacknowledged attempt: ends with the attempt, never on the wire, TX_SUCCESS (default)";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(500);                         /* into the third attempt */
    CHECK((twai_ll_get_status(hw) & TXBITS) == TWAI_LL_STATUS_TS);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts_while_tx() == 1 && twai_fake_aborted_attempts() == 0);
    twai_fake_advance(165);                         /* 665: the third attempt ends at 666 */
    CHECK(twai_fake_aborted_attempts() == 0 && twai_fake_tx_pending() == 2);
    twai_fake_advance(1);
    CHECK(twai_fake_aborted_attempts() == 1 && twai_fake_tx_pending() == 1);
    CHECK(read_alerts() == TWAI_ALERT_TX_SUCCESS);
    CHECK(twai_fake_wire_count() == 0 && twai_fake_sent(0)->t_done == -1);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 0 && s.bus_error_count == 0);
    twai_fake_advance(10000);                       /* 0x101 loaded, retrying, never aborted */
    CHECK(twai_fake_aborted_attempts() == 1 && twai_fake_tx_pending() == 1);

    g_case = "abort during an unacknowledged attempt, reported failed: TX_FAILED, tx_failed_count";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_abort_report(TWAI_FAKE_ABORT_REPORTS_FAILED);
    twai_fake_set_acked(false);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(212);
    CHECK(twai_fake_aborted_attempts() == 1 && read_alerts() == TWAI_ALERT_TX_FAILED);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 1 && s.msgs_to_tx == 0);
    CHECK(twai_fake_wire_count() == 0);

    g_case = "abort on an acknowledged frame on the wire: sent as normal; INSTANT unacked: ends at once";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(212);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_aborted_attempts() == 0);
    twai_fake_set_acked(false);
    twai_fake_set_tx_timing(TWAI_FAKE_TX_INSTANT);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_fake_tx_pending() == 1);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_aborted_attempts() == 1 && twai_fake_tx_pending() == 0);
}

/* twai_fake_set_arb_loss(): an 8-byte standard frame at 500k is 222 us. */
static void case_arb_loss(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    const uint32_t al = TXALERTS | TWAI_ALERT_ARB_LOST;
    g_case = "no lost arbitration by default: an abort on an acknowledged frame on the wire, sent, none counted";
    up(TWAI_MODE_NORMAL, 5, 5, al, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(212);
    CHECK(twai_fake_wire_count() == 1 && read_alerts() == TWAI_ALERT_TX_SUCCESS);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 0);

    g_case = "ABORTED set, no abort: the frame is sent, no arbitration lost";
    up(TWAI_MODE_NORMAL, 5, 5, al, true);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && read_alerts() == TWAI_ALERT_TX_SUCCESS);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 0 && twai_fake_arb_lost_aborted() == 0);

    g_case = "ABORTED: out at the attempt's end, never on the wire, TX_SUCCESS and ARB_LOST, counted once";
    up(TWAI_MODE_NORMAL, 5, 5, al, true);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10);
    CHECK((twai_ll_get_status(hw) & TXBITS) == TWAI_LL_STATUS_TS);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(211);                         /* 221 */
    CHECK(twai_fake_arb_lost_aborted() == 0 && twai_fake_tx_pending() == 2);
    twai_fake_advance(1);                           /* 222 */
    CHECK(twai_fake_arb_lost_aborted() == 1 && twai_fake_arb_lost_resent() == 0);
    CHECK(read_alerts() == (TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_ARB_LOST));
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 1 && s.tx_failed_count == 0
          && s.bus_error_count == 0 && s.msgs_to_tx == 1);
    CHECK(twai_fake_wire_count() == 0 && twai_fake_sent(0)->t_done == -1);

    g_case = "ABORTED: the next frame, loaded at 222, loses arbitration at its own abort too";
    twai_fake_advance(10);                          /* 232: 0x101 on the wire */
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(212);                         /* 444 */
    CHECK(twai_fake_arb_lost_aborted() == 2 && twai_fake_wire_count() == 0);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 2 && s.msgs_to_tx == 0);

    g_case = "ABORTED: a new driver counts from 0";
    {
        twai_general_config_t g = gcfg(TWAI_MODE_NORMAL, 5, 5, al);
        CHECK(twai_stop() == ESP_OK && twai_driver_uninstall() == ESP_OK);
        CHECK(twai_driver_install(&g, &T500, &FALL) == ESP_OK);
        CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 0);
    }

    g_case = "RESENT: the abort has no effect; resent at 222 and on the wire once at 444; a second abort loses nothing more";
    up(TWAI_MODE_NORMAL, 5, 5, al, true);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_RESENT);
    m.identifier = 0x100;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(212);                         /* 222: lost, resent */
    CHECK(twai_fake_arb_lost_resent() == 1 && twai_fake_arb_lost_aborted() == 0);
    CHECK(read_alerts() == TWAI_ALERT_ARB_LOST && twai_fake_tx_pending() == 1);
    CHECK((twai_ll_get_status(hw) & TXBITS) == TWAI_LL_STATUS_TS);
    twai_fake_advance(78);                          /* 300 */
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(143);                         /* 443 */
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);                           /* 444 */
    CHECK(twai_fake_wire_count() == 1 && read_alerts() == TWAI_ALERT_TX_SUCCESS);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 1 && s.msgs_to_tx == 0);
    CHECK(twai_fake_arb_lost_resent() == 1);

    g_case = "KEPT: the abort has no effect; at 222 the frame stays in the buffer awaiting (TS 0, TBS 0), no completion";
    up(TWAI_MODE_NORMAL, 5, 5, al, true);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_KEPT);
    m.identifier = 0x100;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(10);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts_while_tx() == 1);
    twai_fake_advance(211);                         /* 221 */
    CHECK(twai_fake_arb_lost_kept() == 0 && (twai_ll_get_status(hw) & TXBITS) == TWAI_LL_STATUS_TS);
    twai_fake_advance(1);                           /* 222: lost, kept */
    CHECK(twai_fake_arb_lost_kept() == 1 && twai_fake_arb_lost_aborted() == 0 && twai_fake_arb_lost_resent() == 0);
    CHECK(read_alerts() == TWAI_ALERT_ARB_LOST);
    CHECK((twai_ll_get_status(hw) & TXBITS) == 0);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 1 && s.msgs_to_tx == 2);

    g_case = "KEPT: no further attempt, an acknowledging node joining included: still in the buffer 10 ms later";
    twai_fake_set_acked(false);
    twai_fake_set_acked(true);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 0 && read_alerts() == 0 && twai_fake_tx_pending() == 2);
    CHECK((twai_ll_get_status(hw) & TXBITS) == 0);

    g_case = "KEPT: an abort at TS 0 removes it at once, TX_SUCCESS; the next frame is sent, no more arbitration lost";
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts_while_tx() == 1 && twai_fake_ll_removed() == 1);
    CHECK(read_alerts() == TWAI_ALERT_TX_SUCCESS && twai_fake_wire_count() == 0);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x101);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 1 && s.msgs_to_tx == 0);
    CHECK(twai_fake_arb_lost_kept() == 1);
}

/* An abort that lands as the frame enters arbitration (twai_fake_race_next_abort). */
static void raced(twai_fake_arb_loss_t loss, int64_t lose_after)
{
    twai_message_t m = msg(0x100, 8);
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS | TWAI_ALERT_ARB_LOST, true);
    twai_fake_set_arb_loss(loss);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    twai_fake_race_next_abort(lose_after);
    CHECK((twai_ll_get_status(TWAI_LL_GET_HW(0)) & TXBITS) == 0);       /* awaiting, as the caller reads it */
    twai_ll_set_cmd_abort_tx(TWAI_LL_GET_HW(0));
    CHECK((twai_ll_get_status(TWAI_LL_GET_HW(0)) & TXBITS) == TWAI_LL_STATUS_TS);
    CHECK(twai_fake_ll_aborts() == 1 && twai_fake_ll_aborts_while_tx() == 1 && twai_fake_ll_removed() == 0);
}

static void case_abort_race(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "race, ABORTED (the Pro's S3): out 30 us after the abort, TX_SUCCESS and ARB_LOST, never on the wire";
    raced(TWAI_FAKE_ARB_LOSS_ABORTED, 30);
    twai_fake_advance(29);
    CHECK(twai_fake_arb_lost_aborted() == 0 && twai_fake_tx_pending() == 2);
    twai_fake_advance(1);
    CHECK(twai_fake_arb_lost_aborted() == 1 && twai_fake_tx_pending() == 1);
    CHECK(read_alerts() == (TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_ARB_LOST) && twai_fake_wire_count() == 0);
    g_case = "race: the next frame is an ordinary one, sent after its whole air time";
    twai_fake_advance(221);
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x101);

    g_case = "race, KEPT (the C3): no effect, ARB_LOST only; awaiting again at 30 us, where the next abort removes it";
    raced(TWAI_FAKE_ARB_LOSS_KEPT, 30);
    twai_fake_advance(30);
    CHECK(twai_fake_arb_lost_kept() == 1 && read_alerts() == TWAI_ALERT_ARB_LOST && twai_fake_tx_pending() == 2);
    CHECK((twai_ll_get_status(hw) & TXBITS) == 0);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts_while_tx() == 1 && twai_fake_ll_removed() == 1);
    CHECK(read_alerts() == TWAI_ALERT_TX_SUCCESS && twai_fake_wire_count() == 0);

    g_case = "race, no loss: the frame wins and is sent one air time after the abort";
    raced(TWAI_FAKE_ARB_LOSS_NONE, 30);
    twai_fake_advance(221);
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100 && read_alerts() == TWAI_ALERT_TX_SUCCESS);

    g_case = "race, 0: the frame loses at the end of its air time";
    raced(TWAI_FAKE_ARB_LOSS_ABORTED, 0);
    twai_fake_advance(221);
    CHECK(twai_fake_arb_lost_aborted() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_arb_lost_aborted() == 1);

    g_case = "race: one abort only, and none left over at a reset";
    {
        twai_message_t m = msg(0x102, 8);
        raced(TWAI_FAKE_ARB_LOSS_ABORTED, 30);
        twai_fake_advance(1000);
        twai_fake_stall_next(1);
        CHECK(twai_transmit(&m, 0) == ESP_OK);
        twai_ll_set_cmd_abort_tx(hw);
        CHECK(twai_fake_ll_removed() == 2 && twai_fake_ll_aborts_while_tx() == 1);  /* the raced one, then this */
        twai_fake_race_next_abort(30);
        up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
        twai_fake_stall_next(1);
        CHECK(twai_transmit(&m, 0) == ESP_OK);
        twai_ll_set_cmd_abort_tx(hw);
        CHECK(twai_fake_ll_removed() == 1 && twai_fake_ll_aborts_while_tx() == 0);
    }
}

/* A frame that enters arbitration by itself (twai_fake_enter_arbitration). */
static uint32_t txbits(void) { return twai_ll_get_status(TWAI_LL_GET_HW(0)) & TXBITS; }

static void awaiting(twai_fake_arb_loss_t loss)
{
    twai_message_t m = msg(0x100, 8);
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS | TWAI_ALERT_ARB_LOST, true);
    twai_fake_set_arb_loss(loss);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
}

static void case_enter_arbitration(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    twai_message_t m = msg(0x102, 8);

    g_case = "entry, 0: TS 0 to the microsecond before it, TS 1 from it, sent one air time after it, the next frame after";
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_enter_arbitration(300, 0);
    twai_fake_advance(299);
    CHECK(txbits() == 0);
    twai_fake_advance(1);
    CHECK(txbits() == TWAI_LL_STATUS_TS);
    twai_fake_advance(221);
    CHECK(txbits() == TWAI_LL_STATUS_TS && twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 2 && twai_fake_entries_lost() == 0);

    g_case = "entry in one long step: dated from its own time, not from the look";
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_enter_arbitration(300, 0);
    twai_fake_advance(300 + 222);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "entry, now: TS 1 at once";
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_enter_arbitration(0, 0);
    CHECK(txbits() == TWAI_LL_STATUS_TS);

    g_case = "entry, a loss with no abort: awaits again 40 us after the entry, ARB_LOST counted; a second entry works";
    awaiting(TWAI_FAKE_ARB_LOSS_ABORTED);
    twai_fake_enter_arbitration(10, 40);
    twai_fake_advance(49);
    CHECK(txbits() == TWAI_LL_STATUS_TS && twai_fake_entries_lost() == 0);
    twai_fake_advance(1);
    CHECK(txbits() == 0 && twai_fake_entries_lost() == 1 && twai_fake_arb_lost_aborted() == 0);
    CHECK(read_alerts() == TWAI_ALERT_ARB_LOST && twai_fake_tx_pending() == 2);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 1);
    twai_fake_advance(5000);
    CHECK(txbits() == 0 && twai_fake_wire_count() == 0);
    twai_fake_enter_arbitration(10, 0);
    twai_fake_advance(10 + 222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_entries_lost() == 1);

    g_case = "entry, an abort at TS 1, ABORTED: out at the loss, 40 us after the entry, never on the wire";
    awaiting(TWAI_FAKE_ARB_LOSS_ABORTED);
    twai_fake_enter_arbitration(10, 40);
    twai_fake_advance(15);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts_while_tx() == 1);
    twai_fake_advance(34);
    CHECK(twai_fake_arb_lost_aborted() == 0 && twai_fake_tx_pending() == 2);
    twai_fake_advance(1);
    CHECK(twai_fake_arb_lost_aborted() == 1 && twai_fake_tx_pending() == 1 && twai_fake_wire_count() == 0);
    CHECK(twai_fake_entries_lost() == 0);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x101);

    g_case = "entry, an abort at TS 1, KEPT: awaits again; a second entry loses again; the next abort at TS 0 removes it";
    awaiting(TWAI_FAKE_ARB_LOSS_KEPT);
    for (int i = 0; i < 2; i++)
    {
        twai_fake_enter_arbitration(10, 40);
        twai_fake_advance(15);
        twai_ll_set_cmd_abort_tx(hw);
        twai_fake_advance(35);
        CHECK(txbits() == 0 && twai_fake_arb_lost_kept() == (uint32_t)i + 1 && twai_fake_entries_lost() == 0);
    }
    CHECK(twai_fake_ll_removed() == 0);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_removed() == 1 && twai_fake_wire_count() == 0);

    g_case = "entry, an abort at TS 1, NONE: a loss that the abort does not change; it awaits again";
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_enter_arbitration(10, 40);
    twai_fake_advance(15);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(35);
    CHECK(txbits() == 0 && twai_fake_entries_lost() == 1 && twai_fake_ll_removed() == 0);

    g_case = "entry, 0, an abort at TS 1, ABORTED: the loss at the end of the air time";
    awaiting(TWAI_FAKE_ARB_LOSS_ABORTED);
    twai_fake_enter_arbitration(10, 0);
    twai_fake_advance(15);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(216);
    CHECK(twai_fake_arb_lost_aborted() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_arb_lost_aborted() == 1 && twai_fake_entries_lost() == 0);

    g_case = "entry: spent if no frame awaits at its time, also one that comes to await in the same step";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_enter_arbitration(50, 0);
    twai_fake_advance(100);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    CHECK(txbits() == 0 && twai_fake_wire_count() == 0);
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);          /* on the wire for 222 us */
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);          /* awaits from then on */
    twai_fake_enter_arbitration(100, 0);
    twai_fake_advance(1000);
    CHECK(txbits() == 0 && twai_fake_wire_count() == 1);

    g_case = "entry: none in listen-only, nor later for that one, and none left over at a reset";
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_set_reset_tx(TWAI_FAKE_RESET_TX_RESUME);
    twai_ll_enter_reset_mode(hw);
    twai_ll_set_mode(hw, TWAI_MODE_LISTEN_ONLY);
    twai_ll_exit_reset_mode(hw);
    twai_fake_enter_arbitration(50, 0);
    twai_fake_advance(1000);
    CHECK(txbits() == 0 && twai_fake_wire_count() == 0);
    twai_ll_enter_reset_mode(hw);
    twai_ll_set_mode(hw, TWAI_MODE_NORMAL);
    twai_ll_exit_reset_mode(hw);
    twai_fake_advance(1000);
    CHECK(txbits() == 0 && twai_fake_wire_count() == 0 && twai_fake_tx_pending() == 2);
    twai_fake_enter_arbitration(50, 0);             /* and it can still enter */
    twai_fake_advance(50 + 222);
    CHECK(twai_fake_wire_count() == 1);
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_enter_arbitration(500, 40);
    twai_fake_advance(500);
    twai_fake_advance(40);
    CHECK(twai_fake_entries_lost() == 1);
    twai_fake_enter_arbitration(500, 0);
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_advance(10000);
    CHECK(txbits() == 0 && twai_fake_entries_lost() == 0 && twai_fake_wire_count() == 0);
}

/* An abort at a frame's entry that frees the buffer with the frame still on the
 * wire (twai_fake_set_early_free). One frame, awaiting; it enters 10 us from now
 * and the abort comes `after` us after that. */
static void early(twai_fake_arb_loss_t loss, int64_t lose_after, int64_t within, int64_t after)
{
    twai_message_t m = msg(0x100, 8);
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS | TWAI_ALERT_ARB_LOST | TWAI_ALERT_BUS_ERROR | TWAI_ALERT_TX_IDLE, true);
    twai_fake_set_arb_loss(loss);
    twai_fake_set_early_free(within);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    twai_fake_enter_arbitration(10, lose_after);
    twai_fake_advance(10 + after);
    CHECK(txbits() == TWAI_LL_STATUS_TS && read_alerts() == 0);
    twai_ll_set_cmd_abort_tx(TWAI_LL_GET_HW(0));
}

static void case_early_free(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    twai_message_t m = msg(0x101, 8);
    const uint32_t booked = TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE;

    g_case = "early free: TBS 1 and TS 1 at once, the driver's count 0 and TX_SUCCESS; TS 0 and on the wire at the frame's end";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 1);
    CHECK(txbits() == TXBITS && read_alerts() == booked);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 0 && twai_fake_tx_pending() == 0);
    CHECK(twai_fake_early_frees() == 1 && twai_fake_ll_aborts_while_tx() == 1 && twai_fake_ll_removed() == 0);
    twai_fake_advance(220);
    CHECK(txbits() == TXBITS && twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(txbits() == TWAI_LL_STATUS_TBS && twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    CHECK(twai_fake_wire(0)->t_done == 1000 + 10 + 222 && twai_fake_sent(0)->t_done == 1000 + 10 + 222);
    CHECK(read_alerts() == 0 && twai_fake_tx_spoilt() == 0);

    g_case = "early free: a load after the end spoils nothing";
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 2 && twai_fake_wire(1)->id == 0x101 && twai_fake_tx_spoilt() == 0);

    g_case = "early free, looked at long after the end: dated from its own end; not received, as it did not ask for it";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 1);
    twai_fake_advance(5000);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->t_done == 1000 + 10 + 222);
    CHECK(twai_fake_self_received() == 0 && twai_fake_rx_pending() == 0);

    g_case = "early free: a load before the end spoils the frame, one bus error; only the loaded frame is sent, from the load";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    CHECK(read_alerts() == booked);
    twai_fake_advance(221);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    CHECK(twai_fake_tx_spoilt() == 1 && read_alerts() == TWAI_ALERT_BUS_ERROR && txbits() == TWAI_LL_STATUS_TS);
    twai_fake_advance(221);
    CHECK(twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x101 && twai_fake_sent(0)->t_done == -1);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 1);

    g_case = "early free: the driver's own queue is loaded at once and spoils it";
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_set_early_free(0);
    twai_fake_enter_arbitration(0, 0);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_early_frees() == 1 && twai_fake_tx_spoilt() == 1 && txbits() == TWAI_LL_STATUS_TS);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x101);

    g_case = "early free: only to the window's last microsecond; after it the abort does nothing and TBS stays 0 to the end";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 3, 3);
    CHECK(twai_fake_early_frees() == 1);
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 3, 4);
    CHECK(twai_fake_early_frees() == 0 && txbits() == TWAI_LL_STATUS_TS && read_alerts() == 0);
    twai_fake_advance(218);
    CHECK(twai_fake_wire_count() == 1 && txbits() == TWAI_LL_STATUS_TBS);

    g_case = "early free: off unless set, and none left over at a reset";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, -1, 0);
    CHECK(twai_fake_early_frees() == 0 && txbits() == TWAI_LL_STATUS_TS);
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    CHECK(twai_fake_early_frees() == 1);
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    CHECK(twai_fake_early_frees() == 0 && txbits() == 0);
    twai_fake_enter_arbitration(0, 0);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_early_frees() == 0 && txbits() == TWAI_LL_STATUS_TS);

    g_case = "early free, a loss (as the Pro's trial 15): booked at once, ARB_LOST and TS 0 at the loss, never on the wire, not tried again";
    for (int i = 0; i < 4; i++)
    {
        early((twai_fake_arb_loss_t)i, 40, 1, 1);
        CHECK(txbits() == TXBITS && read_alerts() == booked);
        twai_fake_advance(38);
        CHECK(txbits() == TXBITS && read_alerts() == 0);
        twai_fake_advance(1);
        CHECK(txbits() == TWAI_LL_STATUS_TBS && read_alerts() == TWAI_ALERT_ARB_LOST);
        twai_fake_advance(1000);
        CHECK(twai_fake_wire_count() == 0 && twai_fake_entries_lost() == 0 && twai_fake_arb_lost_kept() == 0);
        CHECK(twai_get_status_info(&s) == ESP_OK && s.arb_lost_count == 1 && s.bus_error_count == 0);
    }

    g_case = "early free, a loss at the air time's end: ABORTED with 0";
    early(TWAI_FAKE_ARB_LOSS_ABORTED, 0, 1, 1);
    twai_fake_advance(220);
    CHECK(txbits() == TXBITS);
    twai_fake_advance(1);
    CHECK(txbits() == TWAI_LL_STATUS_TBS && twai_fake_wire_count() == 0 && read_alerts() == (booked | TWAI_ALERT_ARB_LOST));

    g_case = "early free at the raced abort: with 0 as the window; it wins at the end of its whole air time";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_early_free(0);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(1000);
    twai_fake_race_next_abort(30);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(txbits() == TXBITS && twai_fake_early_frees() == 1);
    twai_fake_advance(221);
    CHECK(txbits() == TXBITS && twai_fake_wire_count() == 0);
    twai_fake_advance(1);
    CHECK(txbits() == TWAI_LL_STATUS_TBS && twai_fake_wire_count() == 1);

    g_case = "early free: a second abort does nothing";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_aborts() == 2 && twai_fake_ll_aborts_while_tx() == 1 && twai_fake_early_frees() == 1);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "early free: a stop, a reset mode and bus-off cut the frame; TS 0 and never sent";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    CHECK(twai_stop() == ESP_OK && twai_fake_tx_cut_by_stop() == 1 && txbits() == TWAI_LL_STATUS_TBS);
    CHECK(twai_start() == ESP_OK && txbits() == TWAI_LL_STATUS_TBS);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 0);
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    twai_ll_enter_reset_mode(hw);
    CHECK(twai_fake_tx_cut_by_reset() == 1 && txbits() == TWAI_LL_STATUS_TBS);
    twai_ll_exit_reset_mode(hw);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 0 && txbits() == TWAI_LL_STATUS_TBS);
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    twai_fake_bus_off();
    CHECK(txbits() == TWAI_LL_STATUS_TBS);
    twai_fake_advance(1000);
    CHECK(twai_fake_wire_count() == 0);

    g_case = "early free, nobody acknowledges: one attempt, never on the wire, a bus error as an aborted attempt gives";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    twai_fake_set_ack_errors(true);
    twai_fake_set_acked(false);
    CHECK(read_alerts() == booked);
    twai_fake_advance(222);
    CHECK(txbits() == TWAI_LL_STATUS_TBS && twai_fake_wire_count() == 0 && twai_fake_aborted_attempts() == 1);
    CHECK(read_alerts() == TWAI_ALERT_BUS_ERROR);

    g_case = "early free: a frame sent lowers TEC, counts for a bus-off after it, and is received if it asks for it";
    up(TWAI_MODE_NO_ACK, 5, 5, TXALERTS, true);
    twai_fake_set_early_free(1);
    twai_fake_set_tec_model(true);
    twai_fake_set_error_counters(5, 0);
    twai_fake_bus_off_after_sent(2);
    m.self = 1;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_early_frees() == 1 && twai_fake_self_received() == 0 && twai_fake_tec() == 5);
    twai_fake_advance(222);
    CHECK(twai_fake_self_received() == 1 && twai_fake_rx_pending() == 1 && twai_fake_tec() == 4);
    CHECK(twai_fake_state() == TWAI_STATE_RUNNING);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(222);
    CHECK(twai_fake_state() == TWAI_STATE_BUS_OFF && twai_fake_wire_count() == 2);

    g_case = "early free: TIMED only, and never for a frame that is to complete failed";
    m.self = 0;
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_early_free(1000);
    twai_fake_set_tx_timing(TWAI_FAKE_TX_HELD);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_early_frees() == 0 && txbits() == TWAI_LL_STATUS_TS);
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_early_free(1000);
    twai_fake_fail(TWAI_FAKE_ANY_ID, 1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(222);
    CHECK(twai_fake_early_frees() == 0 && read_alerts() == TWAI_ALERT_TX_FAILED);

    g_case = "early free: the flush ends the frame that is on the wire, and the driver's held interrupt books nothing";
    early(TWAI_FAKE_ARB_LOSS_NONE, 0, 1, 0);
    twai_fake_flush_tx();
    CHECK(txbits() == TWAI_LL_STATUS_TBS && twai_fake_wire_count() == 1);
    awaiting(TWAI_FAKE_ARB_LOSS_NONE);
    twai_fake_set_early_free(1);
    twai_fake_enter_arbitration(0, 0);
    twai_fake_set_interrupts_off(true);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(txbits() == TXBITS && read_alerts() == 0 && twai_fake_isr_held() == 1);
    CHECK(twai_fake_driver_buf_stuck() && twai_fake_tx_pending() == 1);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_tx_spoilt() == 0 && txbits() == TWAI_LL_STATUS_TBS);
}

static void case_ack_errors_and_flags(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_status_info_t s;
    g_case = "ACK errors: one bus error per unacknowledged attempt, only when asked for; active flags while error-active";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(666);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 0);
    twai_fake_set_ack_errors(true);
    twai_fake_advance(666);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 3);
    CHECK(read_alerts() == TWAI_ALERT_BUS_ERROR && twai_fake_active_error_flags() == 3);
    twai_fake_set_error_counters(128, 0);
    twai_fake_advance(222);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 4);
    CHECK(twai_fake_active_error_flags() == 3);
    m.ss = 1;
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 1 && s.tx_failed_count == 1);

    g_case = "active error flags: listen-only with REC 0 sends them (the errata), with REC 128 not, nor in reset mode";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_bus_error(1);
    CHECK(twai_fake_active_error_flags() == 1);
    ll_switch(TWAI_MODE_LISTEN_ONLY, 0);
    twai_fake_bus_error(1);
    CHECK(twai_fake_active_error_flags() == 2);
    ll_switch(TWAI_MODE_LISTEN_ONLY, 128);
    twai_fake_bus_error(1);
    CHECK(twai_fake_active_error_flags() == 2);
    ll_switch(TWAI_MODE_NORMAL, 0);
    twai_ll_enter_reset_mode(TWAI_LL_GET_HW(0));
    twai_fake_bus_error(1);
    CHECK(twai_fake_active_error_flags() == 2);
    up(TWAI_MODE_LISTEN_ONLY, 5, 5, 0, true);
    twai_fake_bus_error(1);
    CHECK(twai_fake_active_error_flags() == 0);
}

static void case_switch_s3(void)
{
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "switch (S3): exit, mode and counter writes counted unmeasured";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    twai_ll_enter_reset_mode(hw);
    twai_ll_set_mode(hw, TWAI_MODE_LISTEN_ONLY);
    twai_ll_set_rec(hw, 128);
    twai_ll_set_tec(hw, 0);
    twai_ll_exit_reset_mode(hw);
    CHECK(twai_fake_ll_unmeasured_calls() == 5);
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY && twai_fake_rec() == 128);
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
}

static void case_two_cores(void)
{
    twai_message_t m = msg(0x300, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    g_case = "two cores (S3): the other core's sender queues frames until stalled; the ll calls before the stall counted";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    twai_fake_set_core(0);
    CHECK(esp_cpu_get_core_id() == 0);
    twai_fake_set_other_core_sender(&m, 300);       /* t = 0, 300, 600, 900 */
    twai_fake_advance(1000);
    CHECK(twai_fake_other_core_sent() == 4 && twai_fake_sent_count() == 4);
    CHECK(twai_fake_sent(0)->foreign);
    CHECK(twai_fake_ll_calls_at_stall() == -1);
    (void)twai_ll_get_status(hw);
    (void)twai_ll_get_tec(hw);
    esp_rom_delay_us(150);                          /* 1150: nothing due */
    esp_rom_delay_us(50);                           /* 1200: one due */
    CHECK(twai_fake_other_core_sent() == 5);
    CHECK(REG_READ(RTC_CNTL_OPTIONS0_REG) == 0 && REG_READ(RTC_CNTL_SW_CPU_STALL_REG) == 0);
    /* A reset of the other core: counted (T12 says the stop does not reset
     * it, user 2026-12-01); it neither stalls the core nor stops its
     * sender, as the core restarts. */
    CHECK(twai_fake_cpu_resets() == 0);
    esp_rom_software_reset_cpu(1);
    CHECK(twai_fake_cpu_resets() == 1 && twai_fake_cpu_reset_misused() == 0);
    CHECK(!twai_fake_core_stalled(1) && twai_fake_stall_calls() == 0);
    CHECK(twai_fake_ll_calls_at_stall() == -1);
    esp_rom_delay_us(300);                          /* 1500: one due */
    CHECK(twai_fake_other_core_sent() == 6);
    esp_cpu_stall(1);
    CHECK(twai_fake_core_stalled(1) && twai_fake_ll_calls_at_stall() == 2);
    CHECK(REG_READ(RTC_CNTL_OPTIONS0_REG) == (2u << RTC_CNTL_SW_STALL_APPCPU_C0_S));
    CHECK(REG_READ(RTC_CNTL_SW_CPU_STALL_REG) == (0x21u << RTC_CNTL_SW_STALL_APPCPU_C1_S));
    CHECK(twai_fake_stall_reg_reads() == 4 && twai_fake_ll_calls() == 2);   /* not TWAI calls */
    CHECK(twai_fake_restalls() == 0);
    esp_cpu_stall(1);
    CHECK(twai_fake_restalls() == 1 && twai_fake_stall_calls() == 2);
    esp_rom_software_reset_cpu(1);                  /* a stalled core stays stalled */
    CHECK(twai_fake_cpu_resets() == 2 && twai_fake_cpu_reset_misused() == 0);
    CHECK(twai_fake_core_stalled(1));
    esp_rom_software_reset_cpu(0);                  /* its own core */
    CHECK(twai_fake_cpu_reset_misused() == 1 && twai_fake_cpu_resets() == 3);
    CHECK(twai_fake_core_stalled(1) && !twai_fake_core_stalled(0));
    twai_fake_advance(10000);
    esp_rom_delay_us(1000);
    CHECK(twai_fake_other_core_sent() == 6 && twai_fake_stall_misused() == 0);
    CHECK(twai_fake_stall_calls() == 2 && twai_fake_unstall_calls() == 0);
    esp_cpu_stall(0);                               /* its own core */
    CHECK(twai_fake_stall_misused() == 1 && !twai_fake_core_stalled(0));
    esp_cpu_unstall(1);
    twai_fake_advance(1);
    CHECK(twai_fake_unstall_calls() == 1 && twai_fake_other_core_sent() > 6);

    g_case = "two cores: on core 1 the other core is 0; the C3 has no other core";
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_core(1);
    CHECK(esp_cpu_get_core_id() == 1);
    esp_cpu_stall(0);
    CHECK(twai_fake_stall_misused() == 1);          /* chip is the C3 */
    CHECK(twai_fake_cpu_resets() == 0);
    esp_rom_software_reset_cpu(0);
    CHECK(twai_fake_cpu_reset_misused() == 1 && twai_fake_cpu_resets() == 1);   /* the C3 */
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    esp_cpu_stall(0);
    CHECK(twai_fake_stall_misused() == 1 && twai_fake_core_stalled(0));
    esp_rom_software_reset_cpu(0);                  /* the other core, stalled */
    CHECK(twai_fake_cpu_reset_misused() == 1 && twai_fake_cpu_resets() == 2);
    CHECK(twai_fake_core_stalled(0));
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
    twai_fake_set_core(0);
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_other_core_sender(&m, 300);
    twai_fake_advance(1000);
    CHECK(twai_fake_other_core_sent() == 0);
    twai_fake_set_other_core_sender(NULL, 0);
}

static void case_isr_blocked(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    g_case = "interrupt held (interrupts off): the frame on the wire finishes, nothing books it or loads the next";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_IDLE, true);
    CHECK(twai_fake_isr_core() == 0);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    m.identifier = 0x101;
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_set_interrupts_off(true);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_isr_held() == 1);
    CHECK((twai_ll_get_status(hw) & TXBITS) == TWAI_LL_STATUS_TBS);
    CHECK(twai_fake_driver_buf_stuck() && twai_fake_tx_pending() == 1);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.msgs_to_tx == 2);
    CHECK(read_alerts() == 0);
    twai_fake_advance(10000);
    CHECK(twai_fake_wire_count() == 1);

    g_case = "interrupt held: an abort removes the awaiting frame, nothing books it";
    up(TWAI_MODE_NORMAL, 5, 5, TWAI_ALERT_TX_SUCCESS, true);
    twai_fake_stall_next(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_set_interrupts_off(true);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_ll_removed() == 1 && twai_fake_isr_held() == 1);
    CHECK(twai_fake_driver_buf_stuck() && read_alerts() == 0);
    twai_fake_set_interrupts_off(false);

    g_case = "interrupt held (S3): on the core that installed the driver, held while that core is stalled";
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    twai_fake_set_core(1);
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    twai_fake_set_core(0);
    CHECK(twai_fake_isr_core() == 1);
    twai_fake_set_interrupts_off(true);             /* off on core 0: the interrupt runs on 1 */
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_isr_held() == 0 && twai_fake_wire_count() == 1);
    esp_cpu_stall(1);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_isr_held() == 1 && twai_fake_driver_buf_stuck());
    twai_fake_set_interrupts_off(false);
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
}

/* The calling task's core (twai_port T22): xTaskGetCoreID() as ESP-IDF v5.4.2
 * gives it, and the installs of a task with no affinity counted. */
static void case_task_core(void)
{
    g_case = "task core (S3): pinned to the core set_core names, whichever task handle; no affinity while unpinned";
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
    twai_fake_reset();
    twai_fake_set_core(0);
    CHECK(xTaskGetCoreID(NULL) == 0);
    twai_fake_set_core(1);
    CHECK(xTaskGetCoreID(NULL) == 1);
    twai_fake_set_unpinned(true);
    CHECK(xTaskGetCoreID(NULL) == tskNO_AFFINITY);
    CHECK(esp_cpu_get_core_id() == 1);              /* it still runs on core 1 */
    twai_fake_set_unpinned(false);
    CHECK(xTaskGetCoreID(NULL) == 1);
    twai_fake_set_unpinned(true);
    twai_fake_set_core(0);                          /* pins it again */
    CHECK(xTaskGetCoreID(NULL) == 0);
    twai_fake_set_core(1);
    twai_fake_set_unpinned(true);
    twai_fake_reset();                              /* wiring: kept */
    CHECK(xTaskGetCoreID(NULL) == tskNO_AFFINITY && esp_cpu_get_core_id() == 1);

    g_case = "task core (S3): an install by a task with no affinity counted, with the interrupt where it ran";
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_fake_unpinned_installs() == 1 && twai_fake_isr_core() == 1);
    twai_fake_set_unpinned(false);
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);            /* up() resets: the count is new */
    CHECK(twai_fake_unpinned_installs() == 0 && twai_fake_isr_core() == 1);

    g_case = "task core (C3): one core, always 0, and no install counted";
    twai_fake_set_chip(TWAI_FAKE_CHIP_C3);
    CHECK(xTaskGetCoreID(NULL) == 0);
    twai_fake_set_unpinned(true);
    CHECK(xTaskGetCoreID(NULL) == 0);
    up(TWAI_MODE_NORMAL, 5, 5, 0, true);
    CHECK(twai_fake_unpinned_installs() == 0);
    twai_fake_set_core(0);
}

/* The S3 as T19 run bench_t19_f5e2b589 measured it: twai_fake_set_tec_model()
 * and twai_fake_set_abort_hides_bus_error(). An 8-byte standard frame at
 * 500k is 222 us. */
static void case_s3_tec(void)
{
    twai_message_t m = msg(0x100, 8);
    twai_dev_t *hw = TWAI_LL_GET_HW(0);
    twai_status_info_t s;
    g_case = "TEC model: off by default; on, +8 per unacknowledged attempt below 128, unchanged at 128 or more";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(666);
    CHECK(twai_fake_tec() == 0);
    twai_fake_set_tec_model(true);
    twai_fake_advance(666);
    CHECK(twai_fake_tec() == 24 && twai_ll_get_tec(hw) == 24);
    twai_fake_set_error_counters(120, 0);
    twai_fake_advance(222);
    CHECK(twai_fake_tec() == 128);
    CHECK(twai_ll_get_status(hw) & TWAI_LL_STATUS_ES);
    twai_fake_advance(444);
    CHECK(twai_fake_tec() == 128);

    g_case = "TEC model: a frame sent lowers TEC by 1, not below 0; with the model off it does not";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_error_counters(5, 0);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_tec() == 5);
    twai_fake_set_tec_model(true);
    twai_fake_set_error_counters(2, 0);
    for (int i = 0; i < 3; i++)
    {
        CHECK(twai_transmit(&m, 0) == ESP_OK);
        twai_fake_advance(222);
    }
    CHECK(twai_fake_wire_count() == 4 && twai_fake_tec() == 0);
    m.ss = 1;
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(222);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.tx_failed_count == 1 && s.bus_error_count == 1);
    CHECK(twai_fake_tec() == 8);                     /* single-shot unacknowledged: +8 too */
    m.ss = 0;

    g_case = "abort hides the bus error: the attempt that ends with an abort pending raises none, TEC +8 still; "
             "the attempts before it raise one each";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    twai_fake_set_tec_model(true);
    twai_fake_set_abort_hides_bus_error(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(500);                          /* two attempts ended, into the third */
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 2 && twai_fake_tec() == 16);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(166);                          /* the third ends at 666, aborted */
    CHECK(twai_fake_aborted_attempts() == 1 && twai_fake_tx_pending() == 0);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 2 && twai_fake_tec() == 24);
    CHECK(twai_fake_wire_count() == 0);

    g_case = "abort hides the bus error: off, the aborted attempt raises one as before";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(500);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(166);
    CHECK(twai_fake_aborted_attempts() == 1);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 3);

    g_case = "abort hides the bus error: INSTANT timing, the abort ends the attempt at once with none raised";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    twai_fake_set_tec_model(true);
    twai_fake_set_abort_hides_bus_error(true);
    twai_fake_set_tx_timing(TWAI_FAKE_TX_INSTANT);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_ll_set_cmd_abort_tx(hw);
    CHECK(twai_fake_aborted_attempts() == 1);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 0 && twai_fake_tec() == 8);

    g_case = "both knobs off again after a reset";
    up(TWAI_MODE_NORMAL, 5, 5, TXALERTS, true);
    twai_fake_set_acked(false);
    twai_fake_set_ack_errors(true);
    CHECK(twai_transmit(&m, 0) == ESP_OK);
    twai_fake_advance(500);
    twai_ll_set_cmd_abort_tx(hw);
    twai_fake_advance(166);
    CHECK(twai_fake_tec() == 0);
    CHECK(twai_get_status_info(&s) == ESP_OK && s.bus_error_count == 3);
}

int main(void)
{
    case_no_driver();
    case_install_args();
    case_states();
    case_listen_only_first();
    case_tx_capacity();
    case_air_time();
    case_alerts();
    case_rx();
    case_filter();
    case_bus_off();
    case_inflight_branch();
    case_ack();
    case_stop_discards();
    case_counters_reinstall();
    case_registers(TWAI_FAKE_CHIP_C3);
    case_registers(TWAI_FAKE_CHIP_S3);
    case_wait_hook();
    case_clock_adapter();
    case_self_reception();
    case_timing_modes();
    case_rules();
    case_tick_length();
    case_periph_driver();
    case_periph_bus_off();
    case_ll_reset_mode();
    case_status_rs_es();
    case_start_wait();
    case_counter_registers();
    case_delay_us();
    case_esp_timer();
    case_periph_s3();
    case_mode_register();
    case_ll_switch();
    case_reset_tx();
    case_abort_unacked();
    case_arb_loss();
    case_abort_race();
    case_enter_arbitration();
    case_early_free();
    case_ack_errors_and_flags();
    case_switch_s3();
    case_two_cores();
    case_isr_blocked();
    case_task_core();
    case_s3_tec();
    printf("test_twai_fake: %d checks, %d failed\n", g_checks, g_fails);
    return g_fails ? 1 : 0;
}
