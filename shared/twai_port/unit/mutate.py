#!/usr/bin/env python3
"""Break twai_port one behaviour at a time; its unit tests must fail on each.

The implementor's (SPEC.md T11), beside the unit tests it scores. Each mutant
below undoes one behaviour in a copy of twai_port.c, a register file
(twai_port_ll_esp32c3.c, twai_port_ll_esp32s3.c) or T23's wait
(twai_port_ll_arb.h), and builds and runs the ten unit binaries against the
copy; a mutant is caught when any of them fails, or does not end in 20 s (a
wait with no bound). The run passes only if the unmutated build passes and every mutant
builds and fails. A mutant that does not build is not a catch, and one whose text does
not occur exactly once ran nothing; either fails the run. Self-checks, not
verification: acceptance is the testers', on the T10 fake in test/.

    python3 shared/twai_port/unit/mutate.py [--only N,N...] [--cc gcc]

From the repo root, where make and the C compiler are (Linux, or WSL). The
copies and binaries go in this run's own folder in the worktree's scratch/,
scratch/twai_port-unit-mutants/<time>_<pid>/, removed when the run ends, pass
or fail (AGENTS.md "Removing scratch").
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
COMPONENTS = ("shared/twai_port", "shared/can_port")   # the unit build reads both
UNIT = "shared/twai_port/unit"
TP = "shared/twai_port/twai_port.c"
LL = "shared/twai_port/twai_port_ll_esp32c3.c"
S3 = "shared/twai_port/twai_port_ll_esp32s3.c"
ARB = "shared/twai_port/twai_port_ll_arb.h"
BINS = ("test_twai_port", "test_twai_port_c3_probe", "test_twai_port_c3_force",
        "test_twai_port_c3_arb",
        "test_twai_port_s3", "test_twai_port_s3_probe", "test_twai_port_s3_host",
        "test_twai_port_s3_force", "test_twai_port_s3_arb", "test_twai_port_s3_2core")
TEST_TIMEOUT_S = 20

# T23 in twai_port.c: the call at a frame that the driver took, and the one
# after the driver's uninstall.
SENT = ("    const esp_err_t err = twai_transmit(&tx, wait);\n"
        "    if (err == ESP_OK)\n    {\n"
        "#if defined(TWAI_PORT_ABORT_IN_ARBITRATION) && TWAI_PORT_ABORT_IN_ARBITRATION\n")
TAKEN = "        twai_port_ll_arb_taken();       /* T23, test only: this frame's first abort */\n"
GONE = "    twai_port_ll_arb_gone();            /* T23, test only: its frame went with the driver */\n"

# The wait's buffer read, with the abort again while the driver holds a
# frame (the user's T17 ruling, 2026-11-29), as twai_port.c has it.
REABORT = ("        /* While the driver holds a frame, the abort again at each read with\n"
           "         * TS = 0 (twai_port_ll_reabort()); with TS = 1, the wait. */\n"
           "        buf_empty = ((read && st.msgs_to_tx > 0) ? twai_port_ll_reabort()\n"
           "                                                 : twai_port_ll_buf_state())\n"
           "                    == TWAI_PORT_BUF_EMPTY;\n")

# The wait's T21 read: whether the driver is still running (bus-off).
BUSOFF_READ = "        *ended_bus_off = read && st.state != TWAI_STATE_RUNNING;\n"

# The bring-up (T4, T5): the driver's install, the alerts' enable, the
# transceiver's release and wait, the start after them, and the standby a
# failed start goes back to.
DRIVER_INSTALL = "    err = twai_driver_install(&g, &s_timing, &f);\n"
ALERTS = ("    err = twai_reconfigure_alerts(TWAI_PORT_ALERTS, NULL);\n"
          "    if (err != ESP_OK)\n    {\n"
          "        (void)twai_driver_uninstall();\n"
          "        return install_failed(TWAI_PORT_STEP_ALERTS, err);\n    }\n")
RELEASE =("    const bool released = !kept_lom(s_mode);\n"
           "    if (released && board_can_standby(s_cfg.board_port, false) == ESP_OK)\n"
           "    {\n        esp_rom_delay_us(TRANSCEIVER_WAKE_WAIT_US);\n    }\n")
START = "    err = twai_start();\n"
STANDBY_ON = ("        if (released)\n        {\n"
              "            (void)board_can_standby(s_cfg.board_port, true);\n        }\n")
START_FAILED = ("        return install_failed(TWAI_PORT_STEP_START, err);\n    }\n")

# (name, file, text, its replacement). Each text occurs once in its file. A
# mutant that moves code gives two tuples of the same length, each text and
# its own replacement, made in order: the removal first.
MUTANTS = [
    ("hook skipped when down", TP,
     "    if (s_cfg.pre_teardown != NULL)\n    {\n        s_cfg.pre_teardown(s_cfg.hook_ctx);\n    }\n    if (!s_installed)\n    {\n        return ESP_OK;\n    }",
     "    if (!s_installed)\n    {\n        return ESP_OK;\n    }\n    if (s_cfg.pre_teardown != NULL)\n    {\n        s_cfg.pre_teardown(s_cfg.hook_ctx);\n    }"),
    ("no recovering refusal", TP,
     "    if (st.state == TWAI_STATE_RECOVERING)\n    {\n        /*",
     "    if (0)\n    {\n        /*"),
    ("stop from any state", TP,
     "    if (st.state == TWAI_STATE_RUNNING)\n    {\n        err = twai_stop();",
     "    if (1)\n    {\n        err = twai_stop();"),
    ("restart losses not counted", TP,
     "            s_count.rx_lost_restart += st.msgs_to_rx;\n", ""),
    ("restart losses outside the total", TP,
     "                      + s_count.rx_lost_restart;", ";"),
    ("flush not counted", TP,
     "            count_add(&s_count.rx_flushed, st.msgs_to_rx);", "            (void)st;"),
    ("flush counted as a loss", TP,
     "            count_add(&s_count.rx_flushed, st.msgs_to_rx);",
     "            count_add(&s_count.rx_lost_queue_full, st.msgs_to_rx);"),
    ("flush counted though the clear failed", TP,
     "        if (twai_clear_receive_queue() == ESP_OK && have)",
     "        (void)twai_clear_receive_queue();\n        if (have)"),
    ("no standby restore on refused uninstall", TP,
     "         * when the stop is refused. */\n        (void)board_can_standby(s_cfg.board_port, false);",
     "         * when the stop is refused. */"),
    ("rx read before stop", TP,
     "            rx_gone = st.msgs_to_rx;", "            (void)0;"),
    ("discards booked on a failed uninstall", TP,
     "    err = twai_driver_uninstall();\n    if (err != ESP_OK)\n    {",
     "    s_count.tx_discarded_teardown += tx_gone;\n    s_count.rx_discarded_teardown += rx_gone;\n    err = twai_driver_uninstall();\n    if (err != ESP_OK)\n    {"),
    ("mode recorded before the teardown", TP,
     "    /* The new mode is recorded only once the teardown has succeeded. */\n    const esp_err_t err = twai_port_teardown();",
     "    s_mode = mode;\n    const esp_err_t err = twai_port_teardown();"),
    ("same mode reinstalls", TP,
     "    if (mode == s_mode)\n    {\n        return ESP_OK;\n    }\n    if (!s_installed)",
     "    if (!s_installed)"),
    ("counts taken as the raw value", TP,
     "        *total += raw - *base;", "        *total = raw;"),
    ("bus-off counted per read", TP,
     "    if (!s_count.bus_off)\n    {\n        s_count.bus_off_entries++;",
     "    {\n        s_count.bus_off_entries++;"),
    ("every refusal tx_dropped", TP,
     "    else if (err == ESP_ERR_TIMEOUT || err == ESP_FAIL)", "    else if (1)"),
    ("no single-shot", TP, "        tx.ss = 1;", "        (void)0;"),
    ("no self-reception", TP,
     "        tx.self = 1;    /* the chip's loopback: each frame sent is received */",
     "        (void)0;"),
    ("tx failed not held", TP,
     "        s_tx_failed_held = true;    /* until the project takes it */", "        (void)0;"),
    ("recovery before counting", TP,
     "            twai_status_info_t st;\n            if (read_status(&st) == ESP_OK)\n            {\n                count_add(&s_count.tx_discarded_bus_off, st.msgs_to_tx);\n            }\n            const esp_err_t err = twai_initiate_recovery();",
     "            const esp_err_t err = twai_initiate_recovery();\n            twai_status_info_t st;\n            if (read_status(&st) == ESP_OK)\n            {\n                count_add(&s_count.tx_discarded_bus_off, st.msgs_to_tx);\n            }"),
    ("dropped rtr restarts the wait", TP,
     "            left = (spent >= wait) ? 0 : wait - spent;", "            left = wait; (void)spent;"),
    ("rtr never dropped", TP,
     "        if (!(s_cfg.drop_rtr && out->rtr))", "        if (1)"),
    ("alerts failure leaves it installed", TP,
     "        (void)twai_driver_uninstall();\n        return install_failed(TWAI_PORT_STEP_ALERTS, err);",
     "        return install_failed(TWAI_PORT_STEP_ALERTS, err);"),
    ("install hook after install", TP,
     "    twai_port_filter_t filter = s_filter;\n    if (s_cfg.install_hook != NULL)\n    {\n        s_cfg.install_hook(s_cfg.hook_ctx, &filter);\n    }",
     "    twai_port_filter_t filter = s_filter;"),
    ("no standby release", TP,
     "    if (released && board_can_standby(s_cfg.board_port, false) == ESP_OK)",
     "    if (0)"),
    ("no abort on failure", TP, "        ESP_ERROR_CHECK(err);", "        (void)0;"),
    ("down status calls the driver", TP,
     "    if (s_installed)\n    {\n        const esp_err_t err = read_status(&st);",
     "    if (1)\n    {\n        const esp_err_t err = read_status(&st);"),
    ("listen-only installs normal", TP,
     "    case CAN_PORT_MODE_LISTEN_ONLY:      *out = TWAI_MODE_LISTEN_ONLY; return true;",
     "    case CAN_PORT_MODE_LISTEN_ONLY:      *out = TWAI_MODE_NORMAL; return true;"),
    ("abort while transmitting", LL,
     "    if (seen == TWAI_PORT_BUF_AWAITING)\n    {\n        twai_ll_set_cmd_abort_tx(hw);",
     "    if (seen != TWAI_PORT_BUF_EMPTY)\n    {\n        twai_ll_set_cmd_abort_tx(hw);"),
    # T12, the restart stop.
    ("restart stop with the clock off", LL,
     "    if (!r->clock_on || r->held_in_reset)\n    {\n        return ESP_OK;\n    }",
     "    if (0)\n    {\n        return ESP_OK;\n    }"),
    ("restart stop while held in reset", LL,
     "    if (!r->clock_on || r->held_in_reset)", "    if (!r->clock_on)"),
    ("restart stop waits for TS only", LL,
     "             (TWAI_LL_STATUS_TS | TWAI_LL_STATUS_RS)) == 0 ||",
     "             (TWAI_LL_STATUS_TS)) == 0 ||"),
    ("restart stop never waits", LL,
     "            waited >= RESTART_WAIT_MAX_US)\n", "            1)\n"),
    ("restart stop aborts once", LL,
     "    for (;;)\n    {\n        if (twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING)\n        {\n            r->aborts++;\n        }\n",
     "    if (twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING)\n    {\n        r->aborts++;\n    }\n    for (;;)\n    {\n"),
    ("restart stop no reset mode on time-out", LL,
     "    r->status_at_reset = twai_ll_get_status(hw);\n    twai_ll_enter_reset_mode(hw);",
     "    r->status_at_reset = twai_ll_get_status(hw);\n    if (!r->timed_out) { twai_ll_enter_reset_mode(hw); }"),
    ("restart stop bound 2 ms", LL,
     "#define RESTART_WAIT_MAX_US  1000u", "#define RESTART_WAIT_MAX_US  2000u"),
    ("restart stop steps of 1 us", LL,
     "#define RESTART_WAIT_STEP_US 2u", "#define RESTART_WAIT_STEP_US 1u"),
    ("restart stop entry status read late", LL,
     "    r->was_in_reset    = twai_ll_is_in_reset_mode(hw);\n    r->status_at_entry = twai_ll_get_status(hw);",
     "    r->was_in_reset    = twai_ll_is_in_reset_mode(hw);\n    r->status_at_entry = TWAI_LL_STATUS_TBS;"),
    # R20's mark for TWAI_PORT_S3_PROBE on the C3.
    ("C3 probe mark defined with the switch off", LL,
     "#if defined(TWAI_PORT_S3_PROBE) && TWAI_PORT_S3_PROBE\nconst char twai_port_s3_probe_build[]",
     "#if 1\nconst char twai_port_s3_probe_build[]"),
    # T14 to T18, the kept-driver switch.
    ("switch allowed where unmeasured", TP,
     "        if (!twai_port_ll_switch_supported())", "        if (0)"),
    ("kept port installs in listen-only", TP,
     "        /* T14: the driver's mode is fixed at install and gates every send. */\n        mode = TWAI_MODE_NORMAL;",
     "        /* T14 */"),
    ("sends taken in listen-only", TP,
     "    if (!s_installed || s_tx_block)", "    if (!s_installed)"),
    ("no-ACK through the switch", TP,
     "    return s_cfg.kept_driver_switch && from_kept && to_kept;",
     "    return s_cfg.kept_driver_switch && (from_kept || to_kept);"),
    ("switch while not running", TP,
     "    if (err == ESP_OK && st.state != TWAI_STATE_RUNNING)", "    if (0)"),
    ("no alert poll at the switch", TP,
     "     * bus error up to the switch. */\n    (void)switch_poll();\n",
     "     * bus error up to the switch. */\n"),
    ("switch's events lost", TP,
     "    uint32_t ev = s_ev_pending;", "    uint32_t ev = 0;"),
    ("held frames not counted", TP,
     "    s_count.tx_discarded_switch += held;\n", ""),
    ("queue not cleared at the switch", TP,
     "    (void)twai_clear_transmit_queue();\n", ""),
    ("oldest frames handed back", TP,
     "(recorded - held + i) % TWAI_PORT_SWITCH_HELD_MAX",
     "(recorded - recorded + i) % TWAI_PORT_SWITCH_HELD_MAX"),
    ("aborted frame counted twice", TP,
     "    s_tx_failed_skip++;\n", ""),
    ("abort's event passed up", TP,
     "        s_ev_pending = (s_ev_pending & ~head_events) | events_were;\n        s_tx_failed_held = failed_was_held;\n",
     "        (void)events_were;\n        (void)failed_was_held;\n"),
    ("removed head's success passed up", TP,
     "    const uint32_t head_events = TWAI_PORT_EV_TX_FAILED | TWAI_PORT_EV_TX_SUCCESS;",
     "    const uint32_t head_events = TWAI_PORT_EV_TX_FAILED;"),
    ("awaiting head counted as sent", TP,
     "                     && (seen == TWAI_PORT_BUF_EMPTY\n",
     "                     && (seen != TWAI_PORT_BUF_TRANSMITTING\n"),
    ("head's bus error ignored", TP,
     "(seen == TWAI_PORT_BUF_TRANSMITTING && !bus_error\n",
     "(seen == TWAI_PORT_BUF_TRANSMITTING && (bus_error || !bus_error)\n"),
    ("head's lost arbitration ignored", TP,
     "                             && !arb_lost && tec_says_sent));",
     "                             && (arb_lost || !arb_lost) && tec_says_sent));"),
    ("head in transmission sent whatever TEC did", TP,
     "                             && !arb_lost && tec_says_sent));",
     "                             && !arb_lost && (tec_says_sent || !tec_says_sent)));"),
    ("TEC unchanged taken as a success", TP,
     "    const bool tec_says_sent = st.tx_error_counter < tec_before\n",
     "    const bool tec_says_sent = st.tx_error_counter <= tec_before\n"),
    ("TEC staying at 0 not taken as a success", TP,
     "                               || (tec_before == 0 && st.tx_error_counter == 0);",
     "                               || false;"),
    ("TEC before read after the abort", TP,
     "    const uint32_t tec_before = st.tx_error_counter;\n",
     "    uint32_t tec_before = 0;\n"),
    ("lost arbitration read from the bus-error count", TP,
     "    const bool arb_lost = st.arb_lost_count != arb_lost_before;\n",
     "    (void)arb_lost_before;\n    const bool arb_lost = st.bus_error_count != bus_errors_before;\n"),
    ("head's failure ignored", TP,
     "    rep->head_sent = gone && !failed\n", "    rep->head_sent = gone\n"),
    ("uncounted abort eats a later failure", TP,
     "    taskENTER_CRITICAL(&s_lock);\n    s_tx_failed_skip = 0;\n    taskEXIT_CRITICAL(&s_lock);\n    if (!rep->head_aborted",
     "    if (!rep->head_aborted"),
    ("sent head eats a later failure", TP,
     "    if (gone && !failed && s_tx_failed_skip > 0)", "    if (0)"),
    # T17's fix (the user's ruling, 2026-11-28): abort and wait before reset
    # mode, the fallback if the wait runs out.
    ("no abort before reset mode", TP,
     "    const twai_port_buf_t seen = twai_port_ll_abort();",
     "    const twai_port_buf_t seen = twai_port_ll_buf_state();"),
    ("abort wait ignores TBS", TP,
     "        if (read && st.msgs_to_tx == 0 && buf_empty && !FORCED_NOW())",
     "        if (read && st.msgs_to_tx == 0 && !FORCED_NOW())"),
    ("sent head counted as removed", TP,
     "    if (rep->head_sent)\n    {\n        rep->held--;\n    }", ""),
    ("no fallback", TP,
     "            return may_reinstall\n", "            return (may_reinstall && 0)\n"),
    ("fallback not counted", TP,
     "    count_add(&s_count.switch_fallbacks, 1u);      /* T7 */\n", "    (void)0;\n"),
    ("fallback head counted at the teardown too", TP,
     "    esp_err_t err = teardown(false);", "    esp_err_t err = teardown(true);"),
    ("fallback counts the head's late failure", TP,
     "    rep->reinstalled = true;\n", "    rep->reinstalled = true;\n    s_tx_failed_skip = 0;\n"),
    ("fallback report keeps the first try's REC", TP,
     "        rep->rec_read_back = s_switch.rec_read_back;\n", ""),
    ("switch not made hands back the head", TP,
     "    if (!rep->head_aborted && rep->held > 0)\n    {\n        rep->held--;\n    }", ""),
    ("switch not made leaves sends refused", TP,
     "    s_tx_block = kept_lom(s_mode);\n    taskENTER_CRITICAL(&s_lock);\n    s_tx_failed_skip = 0;\n",
     "    s_tx_block = true;\n    taskENTER_CRITICAL(&s_lock);\n    s_tx_failed_skip = 0;\n"),
    ("REC 127 into listen-only", TP,
     "    rep.rec_written = to_lom ? 128u : 0u;", "    rep.rec_written = to_lom ? 127u : 0u;"),
    ("counters from the driver", TP,
     "            twai_port_ll_counters(&out->tec, &out->rec);", "            (void)0;"),
    ("no bound on the abort wait", TP,
     "            break;\n        }\n        if (waited >= SWITCH_ABORT_WAIT_MAX_US)\n",
     "            break;\n        }\n        if (waited >= 100u * SWITCH_ABORT_WAIT_MAX_US)\n"),
    ("abort wait summed from its steps", TP,
     "        waited = esp_timer_get_time() - t0;\n        if (read && st.msgs_to_tx == 0",
     "        (void)t0;\n        waited += SWITCH_ABORT_WAIT_STEP_US;\n        if (read && st.msgs_to_tx == 0"),
    ("abort wait from the first status read", TP,
     "    const int64_t t0 = esp_timer_get_time();\n    int64_t waited = 0;\n    bool gone = false;\n    bool buf_empty = false;\n    for (;;)\n    {\n        const bool read = read_status(&st) == ESP_OK;\n" + BUSOFF_READ + REABORT + "        waited = esp_timer_get_time() - t0;",
     "    int64_t t0 = -1;\n    int64_t waited = 0;\n    bool gone = false;\n    bool buf_empty = false;\n    for (;;)\n    {\n        const bool read = read_status(&st) == ESP_OK;\n" + BUSOFF_READ + REABORT + "        const int64_t now = esp_timer_get_time();\n        if (t0 < 0) { t0 = now; }\n        waited = now - t0;"),
    # The abort again during the wait (the user's ruling, 2026-11-29).
    ("no abort again in the wait", TP,
     "        buf_empty = ((read && st.msgs_to_tx > 0) ? twai_port_ll_reabort()\n",
     "        buf_empty = ((read && st.msgs_to_tx > 0) ? twai_port_ll_buf_state()\n"),
    ("abort again with the driver holding nothing", TP,
     "        buf_empty = ((read && st.msgs_to_tx > 0) ? twai_port_ll_reabort()\n",
     "        buf_empty = (read ? twai_port_ll_reabort()\n"),
    ("S3 abort again with TS = 1", S3,
     "    if (seen != TWAI_PORT_BUF_TRANSMITTING)\n    {\n        twai_ll_set_cmd_abort_tx(hw);",
     "    {\n        twai_ll_set_cmd_abort_tx(hw);"),
    ("S3 abort again only while awaiting", S3,
     "    if (seen != TWAI_PORT_BUF_TRANSMITTING)\n    {\n        twai_ll_set_cmd_abort_tx(hw);",
     "    if (seen == TWAI_PORT_BUF_AWAITING)\n    {\n        twai_ll_set_cmd_abort_tx(hw);"),
    # The S3 register file (T19).
    ("host switch ignored", S3,
     "#define S3_SWITCH_SUPPORTED 1", "#define S3_SWITCH_SUPPORTED 0"),
    ("switch aborts only an awaiting frame", TP,
     "    const twai_port_buf_t seen = twai_port_ll_abort();",
     "    const twai_port_buf_t seen = twai_port_abort_if_awaiting();"),
    ("S3 switch abort only if awaiting", S3,
     "    const twai_port_buf_t seen = buf_from_status(twai_ll_get_status(hw));\n    twai_ll_set_cmd_abort_tx(hw);",
     "    const twai_port_buf_t seen = abort_if_awaiting_raw(hw);"),
    ("S3 supported only in the measurement build", S3,
     "#define S3_SUPPORTED 1                  /* measured (T19) */",
     "#define S3_SUPPORTED S3_PROBE_BUILD"),
    ("S3 abort while transmitting", S3,
     "    if (seen == TWAI_PORT_BUF_AWAITING)\n    {\n        twai_ll_set_cmd_abort_tx(hw);",
     "    if (seen != TWAI_PORT_BUF_EMPTY)\n    {\n        twai_ll_set_cmd_abort_tx(hw);"),
    ("S3 switch without reset mode", S3,
     "    out->buf = buf_from_status(out->status);\n    twai_ll_enter_reset_mode(hw);",
     "    out->buf = buf_from_status(out->status);"),
    ("S3 REC written after reset mode", S3,
     "    twai_ll_set_rec(hw, rec);\n    *rec_back = twai_ll_get_rec(hw);\n    *tec_back = twai_ll_get_tec(hw);\n    twai_ll_exit_reset_mode(hw);",
     "    twai_ll_exit_reset_mode(hw);\n    twai_ll_set_rec(hw, rec);\n    *rec_back = twai_ll_get_rec(hw);\n    *tec_back = twai_ll_get_tec(hw);"),
    # T12: no reset before the stall (the user's ruling, 2026-12-01,
    # replacing the reset of 2026-11-28).
    ("S3 restart stop resets the other core before the stall", S3,
     "    if (!stalled_at_entry)\n    {\n        esp_cpu_stall(other);",
     "    if (!stalled_at_entry)\n    {\n        esp_rom_software_reset_cpu(other);\n        esp_cpu_stall(other);"),
    ("S3 restart stop resets the other core after the stall", S3,
     "    if (!stalled_at_entry)\n    {\n        esp_cpu_stall(other);",
     "    if (!stalled_at_entry)\n    {\n        esp_cpu_stall(other);\n        esp_rom_software_reset_cpu(other);"),
    ("S3 restart stop resets a stalled core", S3,
     "    if (!stalled_at_entry)\n    {\n        esp_cpu_stall(other);",
     "    esp_rom_software_reset_cpu(other);\n    if (!stalled_at_entry)\n    {\n        esp_cpu_stall(other);"),
    ("S3 restart stop no stall", S3,
     "        esp_cpu_stall(other);", "        (void)other;"),
    ("S3 restart stop stalls a stalled core", S3,
     "    if (!stalled_at_entry)\n    {\n        esp_cpu_stall(other);",
     "    if (stalled_at_entry || !stalled_at_entry)\n    {\n        esp_cpu_stall(other);"),
    ("S3 restart stop stalls its own core", S3,
     "    const int other = (core == 0) ? 1 : 0;",
     "    const int other = core;"),
    ("S3 stall record before reset mode", S3,
     "    twai_ll_enter_reset_mode(hw);\n    r->entered_reset   = true;\n    STALL_RECORD(core, other, stalled_at_entry, !stalled_at_entry, true);",
     "    STALL_RECORD(core, other, stalled_at_entry, !stalled_at_entry, true);\n    twai_ll_enter_reset_mode(hw);\n    r->entered_reset   = true;"),
    ("S3 stall record not at the early return", S3,
     "        STALL_RECORD(core, other, stalled_at_entry, !stalled_at_entry, false);\n", ""),
    ("S3 stall record called from the entry read", S3,
     "s_stall_rec.stall_called = (called_) ? 1u : 0u;",
     "s_stall_rec.stall_called = (stalled_) ? 1u : 0u;"),
    ("S3 stall record core swapped", S3,
     "s_stall_rec.core = (uint32_t)(core_);", "s_stall_rec.core = (uint32_t)(other_);"),
    ("S3 stall record C0 fields from the C1 register", S3,
     "cap_options0 = REG_READ(RTC_CNTL_OPTIONS0_REG)",
     "cap_options0 = REG_READ(RTC_CNTL_SW_CPU_STALL_REG)"),
    ("S3 stall record check not read", S3,
     "    return out->magic == TWAI_PORT_S3_STALL_MAGIC\n           && out->check == stall_check(out);",
     "    return out->magic == TWAI_PORT_S3_STALL_MAGIC;"),
    ("S3 stall record not cleared", S3,
     "    s_stall_rec.magic = 0;\n    s_stall_rec.check = 0;", "    (void)0;"),
    ("S3 restart stop no abort", S3,
     "        if (abort_if_awaiting_raw(hw) == TWAI_PORT_BUF_AWAITING)\n        {\n            r->aborts++;\n        }\n",
     ""),
    ("S3 restart stop no reset mode", S3,
     "    r->status_at_reset = twai_ll_get_status(hw);\n    twai_ll_enter_reset_mode(hw);",
     "    r->status_at_reset = twai_ll_get_status(hw);"),
    # T20, the forced fallback (TWAI_PORT_FORCE_FALLBACK), caught by the
    # force build.
    ("forced wait ends when the frame is gone", TP,
     "buf_empty && !FORCED_NOW())", "buf_empty)"),
    ("forced switch with nothing held not forced", TP,
     "        if (s_force_now)\n        {\n            return false;   /* T20",
     "        if (0)\n        {\n            return false;   /* T20"),
    ("forced fallback counted as a real one too", TP,
     "    else\n#endif\n    count_add(&s_count.switch_fallbacks, 1u);",
     "\n#endif\n    count_add(&s_count.switch_fallbacks, 1u);"),
    ("install's own switch takes an arming", TP,
     "    s_force_now = may_reinstall && s_force_left > 0;",
     "    s_force_now = (may_reinstall || 1) && s_force_left > 0;"),
    ("armings not used up", TP,
     "    if (s_force_now)\n    {\n        s_force_left--;\n    }\n", ""),
    ("forced fallbacks not counted", TP,
     "    s_forced++;\n", ""),
    ("arming never taken", TP,
     "        force_take(may_reinstall);\n", "        force_take(false);\n"),
    # T21: with recovery never, no fallback for a controller found bus-off.
    ("T21: bus-off when step 2 ends not refused", TP,
     "        if (ended_bus_off && s_cfg.recovery == TWAI_PORT_RECOVERY_NEVER)",
     "        if (0)"),
    ("T21: refused with recovery auto too", TP,
     "        if (ended_bus_off && s_cfg.recovery == TWAI_PORT_RECOVERY_NEVER)",
     "        if (ended_bus_off)"),
    ("T21: refusal falls back", TP,
     "            rep.refused_bus_off = true;\n"
     "            return switch_not_made(&rep, recorded, ESP_ERR_INVALID_STATE);",
     "            rep.refused_bus_off = true;\n"
     "            return switch_reinstall(&rep, recorded);"),
    ("T21: refusal reported as a timeout", TP,
     "            return switch_not_made(&rep, recorded, ESP_ERR_INVALID_STATE);",
     "            return switch_not_made(&rep, recorded, ESP_ERR_TIMEOUT);"),
    ("T21: the wait's last read not taken", TP,
     "        *ended_bus_off = read && st.state != TWAI_STATE_RUNNING;\n", ""),
    ("T21: step 2's first read not taken", TP,
     "    *ended_bus_off = first_read && st.state != TWAI_STATE_RUNNING;",
     "    *ended_bus_off = false;"),
    ("T21: end refusal not flagged", TP,
     "            rep.refused_bus_off = true;\n            return switch_not_made",
     "            return switch_not_made"),
    ("T21: start refusal not flagged", TP,
     "        rep.refused_bus_off = true;     /* T21, before the wait */\n", ""),
    # T22, the driver is installed on the CAN core.
    ("T22: install not checked", TP,
     "    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n    s_last_step = TWAI_PORT_STEP_NONE;",
     "    s_last_step = TWAI_PORT_STEP_NONE;"),
    ("T22: install checked after its record", TP,
     "    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n    s_last_step = TWAI_PORT_STEP_NONE;",
     "    s_last_step = TWAI_PORT_STEP_NONE;\n    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }"),
    ("T22: a refused install aborts", TP,
     "    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n    s_last_step = TWAI_PORT_STEP_NONE;",
     "    if (wrong_core())\n    {\n        return install_failed(TWAI_PORT_STEP_INSTALL, TWAI_PORT_ERR_WRONG_CORE);\n    }\n    s_last_step = TWAI_PORT_STEP_NONE;"),
    ("T22: mode change checked at its install only", TP,
     "    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n    if (kept_change(s_mode, mode))",
     "    if (kept_change(s_mode, mode))"),
    ("T22: kept-driver switch not checked", TP,
     "    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n    if (kept_change(s_mode, mode))\n    {\n        return kept_switch(mode, true);\n    }",
     "    if (kept_change(s_mode, mode))\n    {\n        return kept_switch(mode, true);\n    }\n    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }"),
    ("T22: new settings checked at their install only", TP,
     "        if (wrong_core())\n        {\n            return TWAI_PORT_ERR_WRONG_CORE;\n        }\n        const esp_err_t err = twai_port_teardown();",
     "        const esp_err_t err = twai_port_teardown();"),
    ("T22: a mode recorded while down is checked", TP,
     "    if (!s_installed)\n    {\n        s_mode = mode;\n        return ESP_OK;\n    }\n    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }",
     "    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n    if (!s_installed)\n    {\n        s_mode = mode;\n        return ESP_OK;\n    }"),
    ("T22: a teardown on its own is checked", TP,
     "esp_err_t twai_port_teardown(void)\n{\n",
     "esp_err_t twai_port_teardown(void)\n{\n    if (wrong_core())\n    {\n        return TWAI_PORT_ERR_WRONG_CORE;\n    }\n"),
    ("T22: a task with no affinity passes", TP,
     "        && xTaskGetCoreID(NULL) != s_cfg.install_core)",
     "        && xTaskGetCoreID(NULL) != tskNO_AFFINITY\n        && xTaskGetCoreID(NULL) != s_cfg.install_core)"),
    ("T22: core 0 taken for none", TP,
     "    if (s_cfg.install_core != TWAI_PORT_CORE_ANY\n",
     "    if (s_cfg.install_core > 0\n"),
    ("T22: checked with no core named", TP,
     "    if (s_cfg.install_core != TWAI_PORT_CORE_ANY\n        && xTaskGetCoreID",
     "    if (xTaskGetCoreID"),
    ("T22: checked in an image with one core", TP,
     "#if portNUM_PROCESSORS > 1\n", "#if 1\n"),
    ("T22: a core named by default", TP,
     "    cfg->install_core = TWAI_PORT_CORE_ANY;\n", "    cfg->install_core = 0;\n"),
    # T4's bring-up order: out of standby, the wait, then the start.
    ("order: started in standby", TP,
     RELEASE + START, START + RELEASE),
    ("order: no wait for the transceiver", TP,
     "        esp_rom_delay_us(TRANSCEIVER_WAKE_WAIT_US);\n", "        (void)0;\n"),
    ("order: the wait before the release", TP,
     RELEASE,
     "    esp_rom_delay_us(TRANSCEIVER_WAKE_WAIT_US);\n"
     "    const bool released = !kept_lom(s_mode);\n"
     "    if (released)\n    {\n"
     "        (void)board_can_standby(s_cfg.board_port, false);\n    }\n"),
    ("order: a wait with no standby line", TP,
     "    if (released && board_can_standby(s_cfg.board_port, false) == ESP_OK)\n    {",
     "    if (released)\n    {\n        (void)board_can_standby(s_cfg.board_port, false);"),
    ("order: a failed start leaves it out of standby", TP,
     STANDBY_ON + "        (void)twai_driver_uninstall();\n        return install_failed(TWAI_PORT_STEP_START, err);",
     "        (void)twai_driver_uninstall();\n        return install_failed(TWAI_PORT_STEP_START, err);"),
    # T5: enabled after the start, an alert raised between the two is lost.
    ("order: alerts enabled after the start", TP,
     (ALERTS, START_FAILED), ("", START_FAILED + ALERTS)),
    ("order: alerts enabled between the release and the start", TP,
     (ALERTS, START), ("", ALERTS + START)),
    ("order: kept listen-only released before its switch", TP,
     "    const bool released = !kept_lom(s_mode);", "    const bool released = true;"),
    # The exception by the recorded mode: a first install after a mode change
    # made while down, and T14's fallback, each on its own.
    ("order: a first install's exception by the setup's mode", TP,
     "    const bool released = !kept_lom(s_mode);",
     "    const bool released = !kept_lom(s_count.bring_ups == 0 ? s_cfg.mode : s_mode);"),
    ("order: a later install's exception by the setup's mode", TP,
     "    const bool released = !kept_lom(s_mode);",
     "    const bool released = !kept_lom(s_count.bring_ups != 0 ? s_cfg.mode : s_mode);"),
    ("order: released before the driver's install", TP,
     (RELEASE, DRIVER_INSTALL), ("", RELEASE + DRIVER_INSTALL)),
    ("order: kept listen-only never released", TP,
     "        (void)board_can_standby(s_cfg.board_port, false);\n    }\n    return ESP_OK;\n}",
     "    }\n    return ESP_OK;\n}"),
    # T23, an abort in the arbitration field, caught by the two arb builds.
    ("T23: no wait", ARB,
     "TWAI_PORT_BUF_AWAITING || !s_arb.armed)", "TWAI_PORT_BUF_AWAITING || 1)"),
    ("T23: every abort waits", ARB,
     "    s_arb.armed = false;\n    s_arb.open = true;\n", "    s_arb.open = true;\n"),
    ("T23: no abort at TS = 1", ARB,
     "            seen = TWAI_PORT_BUF_AWAITING;      /* the command follows */\n", ""),
    ("T23: an abort at TS = 1 not counted", ARB,
     "            s_arb.n.aborts_in_arbitration++;\n", ""),
    ("T23: a clock read between TS = 1 and the abort", ARB,
     "    s_arb.first_us = now;\n", "    s_arb.first_us = esp_timer_get_time();\n"),
    ("T23: an abort with a buffer that came free", ARB,
     "            return seen;            /* the frame is gone: nothing to abort */\n",
     "            seen = TWAI_PORT_BUF_AWAITING;\n            break;\n"),
    ("T23: a wait of 2 ms", ARB,
     "#define ARB_WAIT_MAX_US 1000\n", "#define ARB_WAIT_MAX_US 2000\n"),
    ("T23: a wait with no bound", ARB,
     "        if (now - t0 >= ARB_WAIT_MAX_US)\n", "        if (now < t0)\n"),
    ("T23: a wait that ran out not counted", ARB,
     "            s_arb.n.waits_ran_out++;\n", ""),
    ("T23: no new read when the wait ran out", ARB,
     "            s_arb.n.waits_ran_out++;\n"
     "            seen = buf_from_status(twai_ll_get_status(hw));\n",
     "            s_arb.n.waits_ran_out++;\n"),
    ("T23: no abort when the wait ran out", ARB,
     "            if (seen != TWAI_PORT_BUF_AWAITING)\n            {\n",
     "            if (seen == TWAI_PORT_BUF_AWAITING)\n            {\n"
     "                return TWAI_PORT_BUF_TRANSMITTING;\n            }\n"
     "            if (seen != TWAI_PORT_BUF_AWAITING)\n            {\n"),
    ("T23: a call with no abort uses up the first one", ARB,
     "                return seen;        /* no abort yet, so it stays armed */\n",
     "                s_arb.armed = false;\n                return seen;\n"),
    ("T23: the time from the call, not the abort", ARB,
     "    s_arb.first_us = now;\n", "    s_arb.first_us = t0;\n"),
    ("T23: a later abort starts the time again", ARB,
     "    if (seen != TWAI_PORT_BUF_AWAITING || !s_arb.armed)\n    {\n",
     "    if (seen != TWAI_PORT_BUF_AWAITING || !s_arb.armed)\n    {\n"
     "        s_arb.first_us = (seen == TWAI_PORT_BUF_AWAITING) ? esp_timer_get_time()\n"
     "                                                          : s_arb.first_us;\n"),
    ("T23: a free buffer does not end the time", ARB,
     "    s_arb.open = false;\n    const int64_t took", "    const int64_t took"),
    ("T23: the last time, not the longest", ARB,
     "    if (took > (int64_t)s_arb.n.free_max_us)\n", "    if (took >= 0)\n"),
    ("T23: a long time wraps", ARB,
     "(took > (int64_t)UINT32_MAX) ? UINT32_MAX : (uint32_t)took;", "(uint32_t)took;"),
    ("T23: the abort-if-awaiting does not end the time", ARB,
     "        arb_free();\n        return seen;\n", "        return seen;\n"),
    ("T23: the next frame does not end the time", ARB,
     "    arb_free();\n    s_arb.armed = true;\n",
     "    s_arb.open = false;\n    s_arb.armed = true;\n"),
    ("T23: a frame taken arms nothing", ARB,
     "    arb_free();\n    s_arb.armed = true;\n", "    arb_free();\n"),
    ("T23: a teardown keeps the open time", ARB,
     "    s_arb.armed = false;\n    s_arb.open = false;\n    taskEXIT",
     "    s_arb.armed = false;\n    taskEXIT"),
    ("T23: a teardown keeps the wait armed", ARB,
     "    s_arb.armed = false;\n    s_arb.open = false;\n    taskEXIT",
     "    s_arb.open = false;\n    taskEXIT"),
    ("T23: a refused send arms the wait", TP,
     (TAKEN, SENT), ("", SENT.replace("    if (err", "    twai_port_ll_arb_taken();\n    if (err")
                     .replace("    twai_port", "#if defined(TWAI_PORT_ABORT_IN_ARBITRATION)\n"
                              "    twai_port").replace("taken();\n", "taken();\n#endif\n"))),
    ("T23: a teardown not told", TP, GONE, ""),
    ("T23: a refused teardown drops the time", TP,
     "    err = twai_driver_uninstall();\n    if (err != ESP_OK)\n    {\n        ESP_LOGE",
     "#if defined(TWAI_PORT_ABORT_IN_ARBITRATION)\n    twai_port_ll_arb_gone();\n#endif\n"
     "    err = twai_driver_uninstall();\n    if (err != ESP_OK)\n    {\n        ESP_LOGE"),
    ("T23: the restart stop's abort waits, C3", LL,
     "    ARB_OFF();                  /* T23 build: T12's aborts are T8's, no wait */\n", ""),
    ("T23: the restart stop's abort waits, S3", S3,
     "    ARB_OFF();                  /* T23 build: T12's aborts are T8's, no wait */\n", ""),
    ("T23: the restart stop keeps the open time", ARB,
     "do { s_arb.armed = false; s_arb.open = false; } while (0)",
     "do { s_arb.armed = false; } while (0)"),
    ("T23: the state read does not end the time, C3", LL,
     "    ARB_STATE_READ(seen);\n", ""),
    ("T23: the state read does not end the time, S3", S3,
     "    ARB_STATE_READ(seen);\n", ""),
    ("T23: the switch's own abort waits, S3", S3,
     "    const twai_port_buf_t seen = buf_from_status(twai_ll_get_status(hw));\n    twai_ll_set_cmd_abort_tx(hw);",
     "    twai_port_buf_t seen = buf_from_status(twai_ll_get_status(hw));\n    ARB_WAIT(hw, seen);\n    twai_ll_set_cmd_abort_tx(hw);"),
    # Q201: the buffer free with the frame still going out.
    ("the old order: TBS before TS, C3", LL,
     "    if (st & TWAI_LL_STATUS_TS)  { return TWAI_PORT_BUF_TRANSMITTING; }\n    if (st & TWAI_LL_STATUS_TBS) { return TWAI_PORT_BUF_EMPTY; }\n",
     "    if (st & TWAI_LL_STATUS_TBS) { return TWAI_PORT_BUF_EMPTY; }\n    if (st & TWAI_LL_STATUS_TS)  { return TWAI_PORT_BUF_TRANSMITTING; }\n"),
    ("the old order: TBS before TS, S3", S3,
     "    if (st & TWAI_LL_STATUS_TS)  { return TWAI_PORT_BUF_TRANSMITTING; }\n    if (st & TWAI_LL_STATUS_TBS) { return TWAI_PORT_BUF_EMPTY; }\n",
     "    if (st & TWAI_LL_STATUS_TBS) { return TWAI_PORT_BUF_EMPTY; }\n    if (st & TWAI_LL_STATUS_TS)  { return TWAI_PORT_BUF_TRANSMITTING; }\n"),
    ("nothing held: no wait for the wire", TP,
     "        return recorded == 0 || switch_wait_wire(rep, ended_bus_off);\n",
     "        (void)switch_wait_wire;\n        return true;\n"),
    ("nothing held: the wait has no bound", TP,
     "            rep->abort_timed_out = true;\n            return false;\n", "            rep->abort_timed_out = true;\n            return true;\n"),
    ("nothing held: the bus lost in the wait", TP,
     "        *ended_bus_off = read_status(&st) == ESP_OK && st.state != TWAI_STATE_RUNNING;\n        rep->abort_wait_us",
     "        (void)ended_bus_off;\n        (void)read_status(&st);\n        rep->abort_wait_us"),
    ("nothing held: the wait not reported", TP,
     "        if (waited >= SWITCH_ABORT_WAIT_MAX_US)\n        {\n            rep->abort_timed_out = true;\n",
     "        rep->abort_wait_us = 0;\n        if (waited >= SWITCH_ABORT_WAIT_MAX_US)\n        {\n            rep->abort_timed_out = true;\n"),
    # T17: no wait with no frame since the install, and the last status read.
    ("no frame since the install: the wait all the same", TP,
     "        return recorded == 0 || switch_wait_wire(rep, ended_bus_off);\n",
     "        return switch_wait_wire(rep, ended_bus_off);\n"),
    ("nothing held: no status read at the wait's end", TP,
     "    }\n    *ended_bus_off = read_status(&st) == ESP_OK && st.state != TWAI_STATE_RUNNING;\n    return true;\n",
     "    }\n    return true;\n"),
    ("no status read after the frame is gone", TP,
     "            (void)read_status(&st);     /* the last status read, above */\n", ""),
    ("last status read: the bus state not taken", TP,
     "            *ended_bus_off = st.state != TWAI_STATE_RUNNING;\n            break;\n", "            break;\n"),
]


def long_path(p):
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        return "\\\\?\\" + p
    return p


def remove_tree(p):
    """Remove `p`, clearing read-only flags and retrying, and say so when it
    can't (AGENTS.md "Removing scratch": never ignore_errors=True)."""
    def retry(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError as e:
            print("could not remove %s: %s" % (path, e))
    if os.path.lexists(p):
        if sys.version_info >= (3, 12):
            shutil.rmtree(long_path(p), onexc=retry)
        else:
            shutil.rmtree(long_path(p), onerror=retry)
    if os.path.lexists(p):
        print("LEFT BEHIND: %s" % p)
        return False
    return True


def run(cmd, cwd, timeout=None):
    """The exit code and the output; the code is None if `timeout` ran out."""
    try:
        p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, ""
    return p.returncode, p.stdout


def score(cc, copy, out):
    """'pass', 'fail' or 'did not build', for the copy at `copy`: 'fail' if
    any of the unit binaries fails."""
    rc, _ = run(["make", "-s", "-C", UNIT, "CC=" + cc, "OUT=" + out, "all"], copy)
    if rc != 0:
        return "did not build"
    for b in BINS:
        rc, _ = run([os.path.join(out, b)], copy, TEST_TIMEOUT_S)
        if rc != 0:
            return "fail"
    return "pass"


def fresh_copy(run_dir):
    copy = os.path.join(run_dir, "copy")
    if not remove_tree(copy):
        sys.exit("the last mutant's copy is still there (above)")
    for d in COMPONENTS:
        shutil.copytree(os.path.join(ROOT, d), os.path.join(copy, d))
    return copy


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated mutant numbers")
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    a = ap.parse_args()
    only = None if not a.only else {int(n) for n in a.only.split(",")}

    run_dir = os.path.join(ROOT, "scratch", "twai_port-unit-mutants",
                           "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(run_dir)
    try:
        copy = fresh_copy(run_dir)
        clean = score(a.cc, copy, os.path.join(run_dir, "bin"))
        print("unmutated: %s" % clean)
        if clean != "pass":
            print("the unmutated build must pass before any mutant means anything")
            return 2
        ok = True
        for i, (name, f, old, new) in enumerate(MUTANTS):
            if only is not None and i not in only:
                continue
            copy = fresh_copy(run_dir)
            p = os.path.join(copy, f)
            with open(p, encoding="utf-8", newline="") as fh:
                s = fh.read()
            pairs = [(old, new)] if isinstance(old, str) else list(zip(old, new, strict=True))
            bad = [s.count(o) for o, _ in pairs if s.count(o) != 1]
            if bad:
                print("M%02d %-40s BAD MUTANT: its text occurs %d times" % (i, name, bad[0]))
                ok = False
                continue
            for o, r in pairs:
                s = s.replace(o, r)
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write(s)
            verdict = score(a.cc, copy, os.path.join(run_dir, "bin"))
            killed = verdict == "fail"
            print("M%02d %-40s %s" % (i, name, "killed" if killed
                                      else "SURVIVED (" + verdict + ")"), flush=True)
            ok = ok and killed
        print("mutants: %d, %s" % (len(MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
        return 0 if ok else 1
    finally:
        remove_tree(run_dir)


if __name__ == "__main__":
    sys.exit(main())
