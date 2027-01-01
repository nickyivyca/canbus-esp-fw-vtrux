#!/usr/bin/env python3
"""Break the fake one behaviour at a time; test_twai_fake must fail on each.

A check that cannot fail is not a check (AGENTS.md; the tester skill). Each
mutant below undoes one behaviour README.md says the fake has, in a copy of
twai_fake.c under the worktree's scratch/, and builds test_twai_fake.c
against the copy. The run passes only if the unmutated build passes and
every mutant build fails.

    python3 shared/twai_port/test/mutate.py [--out DIR] [--cc gcc]

DIR must not exist: the run makes it and removes it when it ends, pass or fail
(AGENTS.md, "Removing scratch"). A folder it cannot remove is printed with the
reason. By default DIR is this run's own folder,
scratch/twai_fake-mutants/<time>_<pid>/ at the worktree's root, as unit/mutate.py
does, so a folder left by a killed run (which no finally covers) does not stop
the next run.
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
RUNS = os.path.join(ROOT, "scratch", "twai_fake-mutants")


def long_path(p):
    """p made absolute, and on Windows in the \\\\?\\ form, which has no 260-character limit."""
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        p = "\\\\?\\" + p
    return p


def remove_tree(path):
    """Remove path and everything in it. A file or folder that will not go is made
    writable and tried again (Git for Windows' objects are read-only, which
    shutil.rmtree alone cannot remove on Windows). True if path is gone; otherwise
    the path and the reason are printed and False is returned."""
    failed = []

    def again(func, p, exc):
        try:
            os.chmod(p, stat.S_IREAD | stat.S_IWRITE | (stat.S_IEXEC if os.path.isdir(p) else 0))
            func(p)
        except OSError as e:
            failed.append((p, e))

    lp = long_path(path)
    if not os.path.lexists(lp):
        return True
    if sys.version_info >= (3, 12):
        shutil.rmtree(lp, onexc=again)
    else:
        shutil.rmtree(lp, onerror=lambda func, p, ei: again(func, p, ei[1]))
    if os.path.lexists(lp):
        why = failed[0] if failed else (path, "still there after removal")
        print("could not remove %s: %s (%s)" % (path, why[1], why[0]), file=sys.stderr)
        return False
    return True

# (name, text in twai_fake.c, its replacement). Each text occurs once.
MUTANTS = [
    ("no driver reads INVALID_STATE",
     "g_wrong_state++;\n    return ESP_ERR_INVALID_ARG;",
     "g_wrong_state++;\n    return ESP_ERR_INVALID_STATE;"),
    ("alerts latched when disabled",
     "if (g_alerts_enabled & a)\n    {",
     "if (1)\n    {"),
    ("reconfigure hands back the old mask",
     "*current_alerts = g_alerts_triggered;",
     "*current_alerts = g_alerts_enabled;"),
    ("TX queue holds one more",
     "if (g_txq.n >= g_txq.cap)\n",
     "if (g_txq.n > g_txq.cap)\n"),
    ("listen-only transmits",
     "if (g_mode == TWAI_MODE_LISTEN_ONLY)\n    {\n        g_lo_attempts++;",
     "if (0)\n    {\n        g_lo_attempts++;"),
    ("stop clears the RX queue",
     "discard_tx(&g_disc_stop, true, cut);",
     "discard_tx(&g_disc_stop, true, cut);\n    discard_rx();"),
    ("bus-off loads the next frame (v5.4.1)",
     "if (g_state == TWAI_STATE_BUS_OFF)\n    {\n        raise_alert(TWAI_ALERT_TX_IDLE);\n    }\n    else\n    {\n        load_next(done);\n    }",
     "load_next(done);"),
    ("bus-off clears the RX queue",
     "/* twai_hal_iram.c, twai_hal_get_events */\n    raise_alert(TWAI_ALERT_BUS_OFF);",
     "/* twai_hal_iram.c, twai_hal_get_events */\n    g_rxq.n = 0;\n    raise_alert(TWAI_ALERT_BUS_OFF);"),
    ("bus-off re-enters while bus-off",
     "if (!g_installed || g_state != TWAI_STATE_RUNNING || g_rm_ll) { return; }\n    g_state = TWAI_STATE_BUS_OFF;",
     "if (!g_installed || g_state == TWAI_STATE_STOPPED || g_rm_ll) { return; }\n    g_state = TWAI_STATE_BUS_OFF;"),
    ("recovery ends running",
     "g_state = TWAI_STATE_STOPPED;           /* twai.c:242 */",
     "g_state = TWAI_STATE_RUNNING;"),
    ("install keeps the counts",
     "g_rx_missed = g_rx_overrun = g_tx_failed = g_bus_errors = 0;\n    g_buf_full = false;\n    fifo_size",
     "g_buf_full = false;\n    fifo_size"),
    ("standard frame one bit short",
     "(extd ? 67 : 47)",
     "(extd ? 67 : 46)"),
    ("received while stopped",
     "if (!g_installed || g_state != TWAI_STATE_RUNNING || g_rm_ll)\n    {\n        g_rx_not_rx++;",
     "if (!g_installed || g_rm_ll)\n    {\n        g_rx_not_rx++;"),
    ("filter ignored",
     "if (!g_fcfg.single_filter) { return true; }",
     "return true;"),
    ("abort puts the frame on the wire",
     "    g_ll_removed++;\n    abort_frees_buf(t);\n",
     "    flog_push(&g_wire, &g_buf.f);\n    g_ll_removed++;\n    abort_frees_buf(t);\n"),
    ("abort reports no TX_SUCCESS",
     "    }\n    raise_alert(TWAI_ALERT_TX_SUCCESS);\n    load_next(t);",
     "    }\n    load_next(t);"),
    ("the S3 counted as measured",
     "static bool ll_usable(twai_dev_t *hw)\n{\n    g_ll_calls++;\n    if (g_chip != TWAI_FAKE_CHIP_C3) { g_ll_unmeasured++; }",
     "static bool ll_usable(twai_dev_t *hw)\n{\n    g_ll_calls++;"),
    ("unacked normal frame completes",
     "if (!g_buf.f.ss) { return false; }",
     "if (!g_buf.f.ss) { return true; }"),
    ("start keeps the RX queue",
     "/* twai.c:605-611: both queues reset. */\n    discard_rx();",
     "/* twai.c:605-611: both queues reset. */"),
    ("uninstall from running",
     "if (g_state != TWAI_STATE_STOPPED && g_state != TWAI_STATE_BUS_OFF)\n    {\n        return wrong_state();",
     "if (g_state == TWAI_STATE_RECOVERING)\n    {\n        return wrong_state();"),
    ("stop never cuts the head",
     "cut = g_timing == TWAI_FAKE_TX_TIMED",
     "cut = false && g_timing == TWAI_FAKE_TX_TIMED"),
    ("no self-reception",
     "if (q.f.self)\n        {",
     "if (0)\n        {"),
    ("recovery keeps the TX queue",
     "discard_tx(&g_disc_recovery, false, false);",
     ";"),
    ("full RX queue not counted",
     "g_rx_missed++;\n        g_tot_missed++;",
     "g_tot_missed++;"),
    ("transmit queue ignores the wait",
     "if (g_txq.cap == 0) { return ESP_FAIL; }",
     "if (g_txq.cap == 0) { return ESP_ERR_TIMEOUT; }"),
    ("teardown in a receive not counted",
     "if (g_in_receive) { g_unsafe++; }\n    discard_tx(&g_disc_uninstall",
     "discard_tx(&g_disc_uninstall"),
    ("brp parity not checked",
     "|| (brp & 1u)",
     ""),
    ("listen-only error counters reported",
     "if (g_mode != TWAI_MODE_LISTEN_ONLY)\n    {\n        s->tx_error_counter",
     "if (1)\n    {\n        s->tx_error_counter"),
    # The peripheral and reset mode (twai_port T12).
    ("power-on with the clock on",
     "g_clk_on = g_rst_held = false;",
     "g_clk_on = true;\n    g_rst_held = false;"),
    ("install leaves the clock off",
     "    g_clk_on = true;\n    g_rst_held = false;",
     "    g_rst_held = false;"),
    ("uninstall keeps the clock on",
     "g_clk_on = false;                       /* twai.c:568-571 */",
     ";"),
    ("start stays in reset mode",
     "g_rm_ll = false;                        /* twai_hal.c:91, out of reset mode */",
     ";"),
    ("stopped not in reset mode",
     "return !(g_installed && (g_state == TWAI_STATE_RUNNING || g_state == TWAI_STATE_RECOVERING));",
     "return !g_installed;"),
    ("recovering in reset mode",
     "(g_state == TWAI_STATE_RUNNING || g_state == TWAI_STATE_RECOVERING));",
     "(g_state == TWAI_STATE_RUNNING));"),
    ("registers usable with the clock off or reset held",
     "if (!g_clk_on || g_rst_held)",
     "if (0)"),
    ("registers usable with the reset held",
     "if (!g_clk_on || g_rst_held)",
     "if (!g_clk_on)"),
    ("reset mode does not cut the frame on the wire",
     "if (buf_transmitting()) { g_cut_reset++; }",
     ""),
    ("frames sent in outside reset mode",
     "g_state == TWAI_STATE_RUNNING && !g_rm_ll)\n    {",
     "g_state == TWAI_STATE_RUNNING)\n    {"),
    ("frames received in outside reset mode",
     "|| g_rm_ll)\n    {\n        g_rx_not_rx++;",
     ")\n    {\n        g_rx_not_rx++;"),
    ("bus-off in outside reset mode",
     "g_state != TWAI_STATE_RUNNING || g_rm_ll) { return; }\n    g_state = TWAI_STATE_BUS_OFF;",
     "g_state != TWAI_STATE_RUNNING) { return; }\n    g_state = TWAI_STATE_BUS_OFF;"),
    ("reset mode entered twice",
     "if (in_reset_mode()) { return; }\n    if (buf_transmitting())",
     "if (buf_transmitting())"),
    ("abort works in reset mode",
     "if (!g_buf_full || in_reset_mode()) { return; }",
     "if (!g_buf_full) { return; }"),
    ("recovery completes in outside reset mode",
     "g_auto_recovery && !g_rm_ll && t",
     "g_auto_recovery && t"),
    ("RS never set",
     "if (receiving()) { st |= TWAI_LL_STATUS_RS; }",
     ""),
    ("reset mode does not cut the receive",
     "g_rx_busy_until = 0;\n    g_ll_rm_entries++;",
     "g_ll_rm_entries++;"),
    ("BS never set",
     "st |= TWAI_LL_STATUS_BS;",
     ";"),
    ("ES only above 96",
     "if (g_tec >= 96 || g_rec >= 96)",
     "if (g_tec > 96 || g_rec > 96)"),
    ("TEC register reads 0 in listen-only",
     "return ll_usable(hw) ? g_tec : 0u;",
     "return ll_usable(hw) && g_mode != TWAI_MODE_LISTEN_ONLY ? g_tec : 0u;"),
    ("clock bit never set",
     "return g_clk_on ? (uint32_t)SYSTEM_TWAI_CLK_EN : 0u;",
     "return 0u;"),
    ("reset bit never set",
     "return g_rst_held ? (uint32_t)SYSTEM_TWAI_RST : 0u;",
     "return 0u;"),
    ("unknown register reads not counted",
     "g_reg_unknown++;\n    return 0;",
     "return 0;"),
    ("REG_READ on the S3 counted as measured",
     "    g_ll_calls++;\n    if (g_chip != TWAI_FAKE_CHIP_C3) { g_ll_unmeasured++; }\n    if (addr == (uint32_t)SYSTEM_PERIP_CLK_EN0_REG)",
     "    g_ll_calls++;\n    if (addr == (uint32_t)SYSTEM_PERIP_CLK_EN0_REG)"),
    ("the stall fields read 0",
     "    else { return false; }\n    g_stall_reg_reads++;",
     "    else { return false; }\n    *val = 0;\n    g_stall_reg_reads++;"),
    ("a second stall not counted",
     "if (g_stalled[core_id]) { g_restalls++; }",
     ""),
    ("delay does not move the clock",
     "        g_own_now += us;\n    }\n    else if (g_wait",
     "    }\n    else if (g_wait"),
    ("delay ignores the wait hook",
     "while (twai_fake_now() < deadline && g_wait(deadline, g_wait_ctx)) { }",
     "(void)deadline;"),
    # esp_timer_get_time (2026-11-27, for the switch's abort wait, T17).
    ("esp_timer: the clock alone",
     "    return twai_fake_now() + g_timer_unseen;", "    return twai_fake_now();"),
    ("esp_timer: a delay with no hook not counted",
     "    else\n    {\n        g_timer_unseen += us;\n    }\n", ""),
    ("esp_timer: a hook that gave up not counted",
     "        if (twai_fake_now() < deadline) { g_timer_unseen += deadline - twai_fake_now(); }\n",
     ""),
    ("esp_timer: reset keeps the unseen waits", "    g_timer_unseen = 0;\n", ""),
    ("esp_timer: strong, a build's own clashes",
     "__attribute__((weak)) int64_t esp_timer_get_time(void)",
     "int64_t esp_timer_get_time(void)"),
    # The register-level switch (twai_port T14-T18).
    ("install leaves the mode register",
     "    g_hw_mode = TWAI_MODE_LISTEN_ONLY;\n    g_tec = g_rec = 0;",
     "    g_tec = g_rec = 0;"),
    ("install leaves the error counters",
     "    g_tec = g_rec = 0;\n    g_phantom = false;\n    g_isr_core = g_core;",
     "    g_phantom = false;\n    g_isr_core = g_core;"),
    ("start leaves the mode register",
     "    g_hw_mode = g_mode;\n",
     ""),
    ("start leaves TEC",
     "    g_tec = 0;\n    g_rec = g_mode",
     "    g_rec = g_mode"),
    ("listen-only start writes REC 0",
     "g_rec = g_mode == TWAI_MODE_LISTEN_ONLY ? 128u : 0u;",
     "g_rec = 0u;"),
    ("stop leaves the mode register",
     "    g_hw_mode = TWAI_MODE_LISTEN_ONLY;      /* twai_hal.c:98, REC frozen */\n",
     ""),
    ("bus-off leaves the mode register",
     "    g_hw_mode = TWAI_MODE_LISTEN_ONLY;      /* twai_hal_iram.c, twai_hal_get_events */\n",
     ""),
    ("writes allowed outside reset mode",
     "    if (!in_reset_mode())\n    {\n        g_ll_outside_reset++;",
     "    if (0)\n    {\n        g_ll_outside_reset++;"),
    ("set_mode ignored",
     "if (ll_writable(hw)) { g_hw_mode = mode; }",
     "(void)ll_writable(hw); (void)mode;"),
    ("set_rec ignored",
     "g_rec = rec & 0xFFu;",
     "(void)rec;"),
    ("REC writes not logged",
     "if (g_n_rec_log < RECLOGMAX) { g_rec_log[g_n_rec_log++] = g_rec; }",
     ""),
    ("set_tec ignored",
     "if (ll_writable(hw)) { g_tec = tec & 0xFFu; }",
     "(void)ll_writable(hw); (void)tec;"),
    ("REC reads not counted",
     "    g_ll_rec_reads++;\n",
     ""),
    ("exit does not leave reset mode",
     "    g_rm_ll = false;\n    g_idle_at = twai_fake_now() + g_start_wait;\n    if (g_buf_full",
     "    g_idle_at = twai_fake_now() + g_start_wait;\n    if (g_buf_full"),
    ("exit from the driver's reset mode not counted",
     "if (in_reset_mode()) { g_ll_exit_misused++; }",
     ""),
    ("listen-only sends",
     " && g_hw_mode != TWAI_MODE_LISTEN_ONLY;",
     ";"),
    ("KEEP leaves the transmit request",
     "        g_buf_tr = false;\n        g_reset_kept++;",
     "        g_reset_kept++;"),
    ("RESUME without a fresh attempt",
     "        g_buf_start = twai_fake_now();      /* RESUME: a fresh attempt */\n",
     ""),
    ("RELEASE keeps the buffer",
     "        g_buf_full = false;\n        g_phantom = true;",
     "        g_phantom = true;"),
    ("RELEASE leaves no stuck flag",
     "        g_phantom = true;\n        g_reset_released++;",
     "        g_reset_released++;"),
    ("the driver sends past its stuck flag",
     "if (!g_buf_full && !g_phantom)",
     "if (!g_buf_full)"),
    ("msgs_to_tx ignores the stuck flag",
     "(g_buf_full || g_phantom ? 1 : 0)",
     "(g_buf_full ? 1 : 0)"),
    ("a stop leaves the stuck flag",
     "    g_phantom = false;\n    g_abort_pend = false;\n    if (g_buf_full)",
     "    g_abort_pend = false;\n    if (g_buf_full)"),
    ("abort on a frame on the wire forgotten",
     "        g_abort_pend = true;\n",
     ""),
    ("aborted attempt retransmitted",
     "        if (g_abort_pend)\n        {\n            end_aborted_attempt(end);",
     "        if (0)\n        {\n            end_aborted_attempt(end);"),
    ("aborted attempt ends at the abort",
     "if (g_timing == TWAI_FAKE_TX_INSTANT) { tx_advance(twai_fake_now(), true); }\n        return;",
     "tx_advance(twai_fake_now(), true);\n        return;"),
    ("aborted attempt reported failed by default",
     "if (g_abort_report == TWAI_FAKE_ABORT_REPORTS_FAILED)",
     "if (g_abort_report != TWAI_FAKE_ABORT_REPORTS_FAILED)"),
    ("attempt ends one microsecond late",
     "while (unacked_retrying() && g_buf_start + (g_attempts + 1) * air <= t)",
     "while (unacked_retrying() && g_buf_start + (g_attempts + 1) * air < t)"),
    ("no ACK error per attempt",
     "        g_attempts++;\n        unacked_attempt_end(g_abort_pend);",
     "        g_attempts++;"),
    ("ACK errors whether asked for or not",
     "    if (g_ack_errors && !(abort_pending && g_abort_hides_bus_error)) { bus_errors(1); }",
     "    if (!(abort_pending && g_abort_hides_bus_error)) { bus_errors(1); }"),
    ("single-shot unacknowledged raises no ACK error",
     "        if (failed && g_hw_mode == TWAI_MODE_NORMAL && !g_acked) { unacked_attempt_end(g_abort_pend); }",
     ""),
    ("TEC +1 per unacknowledged attempt", "{ g_tec += 8; }", "{ g_tec += 1; }"),
    ("TEC rises while error-passive", "if (g_tec_model && g_tec < 128) { g_tec += 8; }",
     "if (g_tec_model) { g_tec += 8; }"),
    ("TEC rises with the model off", "if (g_tec_model && g_tec < 128) { g_tec += 8; }",
     "if (g_tec < 128) { g_tec += 8; }"),
    ("a frame sent does not lower TEC", "        tec_frame_sent();\n", ""),
    ("TEC lowered below 0", "if (g_tec_model && g_tec > 0) { g_tec--; }",
     "if (g_tec_model) { g_tec--; }"),
    ("a frame sent lowers TEC with the model off", "if (g_tec_model && g_tec > 0) { g_tec--; }",
     "if (g_tec > 0) { g_tec--; }"),
    ("the abort never hides the bus error", "!(abort_pending && g_abort_hides_bus_error)",
     "!(abort_pending && false)"),
    ("the abort hides every attempt's bus error", "!(abort_pending && g_abort_hides_bus_error)",
     "!g_abort_hides_bus_error"),
    ("the instant abort's attempt taken as not aborted",
     "        unacked_attempt_end(true);\n        end_aborted_attempt(t);",
     "        unacked_attempt_end(false);\n        end_aborted_attempt(t);"),
    ("the S3 knobs kept over a reset", "    g_tec_model = g_abort_hides_bus_error = false;\n", ""),
    ("active flags while error-passive",
     " && g_tec < 128 && g_rec < 128)",
     ")"),
    ("active flags not counted",
     "        g_active_flags += n;\n",
     ""),
    ("active flags in reset mode",
     "if (g_state == TWAI_STATE_RUNNING && !g_rm_ll && g_tec < 128",
     "if (g_state == TWAI_STATE_RUNNING && g_tec < 128"),
    # Two cores (twai_port T12, 2026-11-27).
    ("stall does nothing",
     "    g_stalled[core_id] = true;\n",
     ""),
    ("stall of the calling core allowed",
     " || core_id != other_core())",
     ")"),
    ("stall allowed on the C3",
     "if (g_chip == TWAI_FAKE_CHIP_C3 || core_id",
     "if (core_id"),
    ("unstall does nothing",
     "if (core_id == 0 || core_id == 1) { g_stalled[core_id] = false; }",
     ""),
    ("the sender runs while stalled",
     "while (!g_stalled[other_core()] && g_oc_next <= now)",
     "while (g_oc_next <= now)"),
    ("the sender runs on the C3",
     "if (!g_oc_on || g_oc_busy || g_chip == TWAI_FAKE_CHIP_C3) { return; }",
     "if (!g_oc_on || g_oc_busy) { return; }"),
    ("a busy wait does not run the other core",
     "    catch_up();\n    other_core_run();\n}\n\n/* ----",
     "    catch_up();\n}\n\n/* ----"),
    ("the ll calls at the stall not recorded",
     "{ g_ll_at_stall = g_ll_calls; }",
     "{ }"),
    # A core's reset (twai_port T12: the stop resets no core, user 2026-12-01).
    ("cpu reset not counted",
     "    g_cpu_resets++;\n",
     ""),
    ("cpu reset misuse not counted",
     "{ g_cpu_reset_misused++; }",
     "{ }"),
    ("cpu reset of the calling core allowed",
     "if (g_chip == TWAI_FAKE_CHIP_C3 || cpu_no != other_core()) { g_cpu_reset_misused++; }",
     "if (g_chip == TWAI_FAKE_CHIP_C3) { g_cpu_reset_misused++; }"),
    ("cpu reset allowed on the C3",
     "if (g_chip == TWAI_FAKE_CHIP_C3 || cpu_no != other_core()) { g_cpu_reset_misused++; }",
     "if (cpu_no != other_core()) { g_cpu_reset_misused++; }"),
    ("cpu reset stalls the core",
     "    g_cpu_resets++;\n",
     "    g_cpu_resets++;\n    g_stalled[cpu_no] = true;\n"),
    ("cpu reset unstalls the core",
     "    g_cpu_resets++;\n",
     "    g_cpu_resets++;\n    g_stalled[cpu_no] = false;\n"),
    ("cpu reset stops the sender",
     "    g_cpu_resets++;\n",
     "    g_cpu_resets++;\n    g_oc_on = false;\n"),
    ("cpu reset counts kept at a fake reset",
     "    g_cpu_resets = g_cpu_reset_misused = 0;\n",
     ""),
    ("the interrupt runs with interrupts off",
     "return (g_isr_core == g_core && g_irq_off) || g_stalled[g_isr_core];",
     "return g_stalled[g_isr_core];"),
    ("the interrupt runs on a stalled core",
     "return (g_isr_core == g_core && g_irq_off) || g_stalled[g_isr_core];",
     "return (g_isr_core == g_core && g_irq_off);"),
    ("the interrupt core not taken at install",
     "    g_isr_core = g_core;\n    g_install_n++;",
     "    g_install_n++;"),
    # The calling task's core (twai_port T22, 2026-12-29).
    ("the task's core always 0",
     "    return g_unpinned ? (BaseType_t)FAKE_NO_AFFINITY : (BaseType_t)g_core;",
     "    return g_unpinned ? (BaseType_t)FAKE_NO_AFFINITY : 0;"),
    ("no affinity reads as the running core",
     "    return g_unpinned ? (BaseType_t)FAKE_NO_AFFINITY : (BaseType_t)g_core;",
     "    return (BaseType_t)g_core;"),
    ("no affinity on the C3",
     "    if (g_chip == TWAI_FAKE_CHIP_C3) { return 0; }\n    return g_unpinned",
     "    return g_unpinned"),
    ("set_core does not pin the task",
     "g_core = core == 1 ? 1 : 0; g_unpinned = false; }",
     "g_core = core == 1 ? 1 : 0; }"),
    ("set_unpinned cannot pin again",
     "{ g_unpinned = unpinned; }",
     "{ (void)unpinned; g_unpinned = true; }"),
    ("a fake reset pins the task",
     "    g_unpinned_installs = 0;\n",
     "    g_unpinned_installs = 0;\n    g_unpinned = false;\n"),
    ("an unpinned install not counted",
     "{ g_unpinned_installs++; }",
     "{ }"),
    ("every install counted as unpinned",
     "    if (g_unpinned && g_chip != TWAI_FAKE_CHIP_C3) { g_unpinned_installs++; }",
     "    if (g_chip != TWAI_FAKE_CHIP_C3) { g_unpinned_installs++; }"),
    ("an unpinned install counted on the C3",
     "    if (g_unpinned && g_chip != TWAI_FAKE_CHIP_C3) { g_unpinned_installs++; }",
     "    if (g_unpinned) { g_unpinned_installs++; }"),
    ("unpinned installs kept at a fake reset",
     "    g_unpinned_installs = 0;\n",
     ""),
    ("a held completion is booked",
     "        g_isr_held++;\n        return;\n    }\n    if (failed)",
     "        g_isr_held++;\n    }\n    if (failed)"),
    ("a held completion leaves no stuck flag",
     "nothing more is loaded. */\n        g_phantom = true;",
     "nothing more is loaded. */"),
    ("a held abort is booked",
     "        g_isr_held++;\n        return;\n    }\n    raise_alert(TWAI_ALERT_TX_SUCCESS);\n    load_next(t);",
     "        g_isr_held++;\n    }\n    raise_alert(TWAI_ALERT_TX_SUCCESS);\n    load_next(t);"),
    # the lost arbitration at an abort (twai_fake_set_arb_loss; T19 run
    # bench_probe_35b59913, phase contend)
    ("arbitration never lost",
     "        const bool loses = g_abort_pend && !failed && g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE && !g_buf_arb_done;",
     "        const bool loses = false;"),
    ("arbitration lost with no abort",
     "        const bool loses = g_abort_pend && !failed && g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE && !g_buf_arb_done;",
     "        const bool loses = !failed && g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE && !g_buf_arb_done;"),
    ("arbitration lost twice by one frame",
     "        const bool loses = g_abort_pend && !failed && g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE && !g_buf_arb_done;",
     "        const bool loses = g_abort_pend && !failed && g_arb_loss != TWAI_FAKE_ARB_LOSS_NONE;"),
    ("arbitration lost by default",
     "    g_arb_loss = TWAI_FAKE_ARB_LOSS_NONE;\n",
     "    g_arb_loss = TWAI_FAKE_ARB_LOSS_ABORTED;\n"),
    ("the lost-arbitration count not in the status",
     "    s->arb_lost_count = g_arb_lost;\n",
     ""),
    ("ARB_LOST not raised",
     "        raise_alert(TWAI_ALERT_ARB_LOST);\n    }\n    if (g_arb_loss",
     "    }\n    if (g_arb_loss"),
    ("ABORTED resent",
     "    if (g_arb_loss == TWAI_FAKE_ARB_LOSS_ABORTED)\n    {\n        g_arb_lost_aborted++;",
     "    if (0)\n    {\n        g_arb_lost_aborted++;"),
    ("RESENT sent on its first attempt's time",
     "    g_abort_pend = false;\n    g_buf_start = t;\n    g_attempts = 0;\n}",
     "    g_abort_pend = false;\n    g_attempts = 0;\n}"),
    ("the lost arbitration kept for the next frame",
     "    g_buf_loads++;\n    g_buf_arb_done = false;\n",
     "    g_buf_loads++;\n"),
    ("the lost-arbitration count kept at an install",
     "    g_arb_lost = 0;     /* a new driver object",
     "    (void)0;     /* a new driver object"),
    ("the lost-arbitration counts kept at a fake reset",
     "    g_arb_lost = g_arb_lost_aborted = g_arb_lost_resent = g_arb_lost_kept = 0;\n",
     "    g_arb_lost = 0;\n"),
    # KEPT: the abort with no effect and the frame left awaiting (T19 run
    # bench_probe_35b59913, contend: 6 of 9 left in the buffer)
    ("KEPT resent", "    if (g_arb_loss == TWAI_FAKE_ARB_LOSS_KEPT)\n", "    if (0)\n"),
    ("KEPT removed by the abort it lost to",
     "        g_buf.stalled = true;\n        return;\n",
     "        abort_remove(t);\n        return;\n"),
    ("KEPT tried again", "        g_buf.stalled = true;\n        return;\n", "        return;\n"),
    ("KEPT not counted", "        g_arb_lost_kept++;\n", ""),
    # an abort that lands as the frame enters arbitration (twai_fake_race_next_abort)
    ("no race", "    if (g_race && g_buf_tr && !buf_transmitting())\n", "    if (0)\n"),
    ("the race at every abort", "        g_race = g_buf.stalled = false;\n", "        g_buf.stalled = false;\n"),
    ("the race starts no attempt", "        g_race = g_buf.stalled = false;\n", "        g_race = false;\n"),
    ("the raced attempt dated from the frame's load",
     "        g_buf_start = twai_fake_now();\n        g_attempts = 0;\n        g_buf_lose = g_race_lose;\n",
     "        g_attempts = 0;\n        g_buf_lose = g_race_lose;\n"),
    ("the raced frame loses at its air time's end", "        g_buf_lose = g_race_lose;\n", ""),
    ("the raced loss kept for a frame that wins",
     "(loses && g_buf_lose > 0 ? g_buf_lose : air_for(&g_buf.f))", "(g_buf_lose > 0 ? g_buf_lose : air_for(&g_buf.f))"),
    ("the race left armed at a fake reset", "    g_race = false;\n    g_race_lose", "    g_race_lose"),
    # a frame that enters arbitration by itself (twai_fake_enter_arbitration)
    ("no entry", "        if (!ignore_air) { enter_due(t); }\n", ""),
    ("an entry late", "    if (!g_enter || t < g_enter_at) { return; }", "    if (!g_enter || t <= g_enter_at) { return; }"),
    ("an entry early", "    g_enter_at = twai_fake_now() + in_us;\n", "    g_enter_at = twai_fake_now() + in_us - 1;\n"),
    ("an entry dated from the look", "    g_buf_start = g_enter_at;\n", "    g_buf_start = t;\n"),
    ("an entry of a frame that came later", " || g_enter_at < g_buf_start) { return; }", ") { return; }"),
    ("an entry in listen-only", " || g_hw_mode == TWAI_MODE_LISTEN_ONLY || g_enter_at", " || g_enter_at"),
    ("an entry's loss forgotten", "    g_buf_entry = g_enter_lose > 0;\n", ""),
    ("an entry that wins loses", "    g_buf_entry = g_enter_lose > 0;\n", "    g_buf_entry = true;\n"),
    ("a second entry loses to no abort", "    g_enter = g_buf.stalled = g_buf_arb_done = false;\n",
     "    g_enter = g_buf.stalled = false;\n"),
    ("the entry's loss at the air time's end", "        if (entry) { done = g_buf_start + g_buf_lose; }\n", ""),
    ("an abort pending ignored at an entry's loss", "        if (entry && !loses)\n", "        if (entry)\n"),
    ("a lost entry tried again at once", "    g_entries_lost++;\n    g_abort_pend = false;\n    g_buf.stalled = true;\n",
     "    g_entries_lost++;\n    g_abort_pend = false;\n"),
    ("a lost entry not in the driver's count",
     "        g_arb_lost++;\n        raise_alert(TWAI_ALERT_ARB_LOST);\n    }\n    g_entries_lost++;",
     "        raise_alert(TWAI_ALERT_ARB_LOST);\n    }\n    g_entries_lost++;"),
    ("a lost entry raises no alert",
     "        raise_alert(TWAI_ALERT_ARB_LOST);\n    }\n    g_entries_lost++;", "    }\n    g_entries_lost++;"),
    ("a lost entry not counted", "    g_entries_lost++;\n", ""),
    ("the entry left armed at a fake reset", "    g_enter = g_buf_entry = false;\n    g_enter_at = g_enter_lose = 0;\n", ""),
    ("the lost entries kept at a fake reset", "    g_entries_lost = 0;\n", ""),
    # an abort at the entry that frees the buffer early (twai_fake_set_early_free)
    ("no early free", " && !g_buf.fail && twai_fake_now() - g_buf_start <= g_early)", " && 0)"),
    ("the early free a microsecond short", "twai_fake_now() - g_buf_start <= g_early)", "twai_fake_now() - g_buf_start < g_early)"),
    ("the early free at any time", "twai_fake_now() - g_buf_start <= g_early)", "g_early >= 0)"),
    ("the early free on by default", "    g_early = -1;\n", "    g_early = 0;\n"),
    ("the early free in HELD", "g_timing == TWAI_FAKE_TX_TIMED && !g_buf.fail", "!g_buf.fail"),
    ("the early free of a frame to fail", " && !g_buf.fail && twai_fake_now()", " && twai_fake_now()"),
    ("the early free drops the frame", "    g_tail_on = true;\n", ""),
    ("no TS after an early free", "    if (g_tail_on) { st |= TWAI_LL_STATUS_TS; }\n", ""),
    ("the early free's loss forgotten", "    g_tail_loses = g_buf_entry || lost;\n", "    g_tail_loses = false;\n"),
    ("the early free's entry loss forgotten", "    g_tail_loses = g_buf_entry || lost;\n", "    g_tail_loses = lost;\n"),
    ("the early free's abort loss forgotten", "    g_tail_loses = g_buf_entry || lost;\n", "    g_tail_loses = g_buf_entry;\n"),
    ("the early free's loss at the air time's end", "(g_tail_loses && g_buf_lose > 0 ? g_buf_lose : air_for(&g_buf.f))", "air_for(&g_buf.f)"),
    ("the early free's win at the loss's time", "(g_tail_loses && g_buf_lose > 0 ?", "(g_buf_lose > 0 ?"),
    ("the early free not counted", "    g_early_frees++;\n", ""),
    ("the early free not booked", "    g_early_frees++;\n    abort_frees_buf(t);\n", "    g_early_frees++;\n    g_buf_full = false;\n"),
    ("a load spoils nothing", "    if (g_tail_on)\n    {\n        /* A load", "    if (0)\n    {\n        /* A load"),
    ("a spoilt frame still sent", "        g_tail_on = false;\n        g_tx_spoilt++;\n", "        g_tx_spoilt++;\n"),
    ("a spoilt frame not counted", "        g_tx_spoilt++;\n", ""),
    ("a spoilt frame with no bus error", "        g_tx_spoilt++;\n        bus_errors(1);\n", "        g_tx_spoilt++;\n"),
    ("the tail never ends", "    tail_run(t, ignore_air);\n", ""),
    ("the tail ends late", "t < g_tail_end)) { return; }", "t <= g_tail_end)) { return; }"),
    ("the tail not ended by a flush", "(!ignore_air && t < g_tail_end)", "(t < g_tail_end)"),
    ("the tail dated from the look", "ignore_air ? t : g_tail_end;", "t;"),
    ("the tail's time not in the sent log", "    if (g_tail.sent_idx >= 0) { g_sent.v[g_tail.sent_idx].t_done = g_tail.f.t_done; }\n", ""),
    ("the tail not on the wire", "    flog_push(&g_wire, &g_tail.f);\n", ""),
    ("the tail's loss with no ARB_LOST",
     "            g_arb_lost++;\n            raise_alert(TWAI_ALERT_ARB_LOST);\n        }\n        return;", "            g_arb_lost++;\n        }\n        return;"),
    ("the tail's loss not counted",
     "            g_arb_lost++;\n            raise_alert(TWAI_ALERT_ARB_LOST);\n        }\n        return;",
     "            raise_alert(TWAI_ALERT_ARB_LOST);\n        }\n        return;"),
    ("the tail sent with no ACK", "    if (g_hw_mode == TWAI_MODE_NORMAL && !g_acked)\n    {\n        g_aborted_attempts++;", "    if (0)\n    {\n        g_aborted_attempts++;"),
    ("the tail's unacknowledged attempt not counted", "        g_aborted_attempts++;\n        unacked_attempt_end(true);\n        return;", "        unacked_attempt_end(true);\n        return;"),
    ("the tail's unacknowledged attempt with no bus error", "        g_aborted_attempts++;\n        unacked_attempt_end(true);\n        return;", "        g_aborted_attempts++;\n        return;"),
    ("the tail leaves TEC", "    flog_push(&g_wire, &g_tail.f);\n    tec_frame_sent();\n", "    flog_push(&g_wire, &g_tail.f);\n"),
    ("the tail not received by itself", "        rx_receive(&g_tail.f);\n", ""),
    ("the tail received though not asked for", "    if (g_tail.f.self && !isr_blocked())\n", "    if (!isr_blocked())\n"),
    ("the tail not in the bus-off count", "    if (g_busoff_after > 0 && ++g_busoff_count >= g_busoff_after)\n", "    if (0)\n"),
    ("the tail goes on in bus-off", "    g_tail_on = false;                      /* halted, never sent */\n", ""),
    ("the tail goes on after a stop", "        g_tail_on = false;\n        g_cut_stop++;\n", "        g_cut_stop++;\n"),
    ("the tail's cut by a stop not counted", "        g_tail_on = false;\n        g_cut_stop++;\n", "        g_tail_on = false;\n"),
    ("the tail goes on in reset mode", "        g_tail_on = false;\n        g_cut_reset++;\n", "        g_cut_reset++;\n"),
    ("the tail's cut by reset mode not counted", "        g_tail_on = false;\n        g_cut_reset++;\n", "        g_tail_on = false;\n"),
    ("the tail left on at a fake reset", "    g_tail_on = g_tail_loses = false;\n", ""),
    ("the early free's counts kept at a fake reset", "    g_early_frees = g_tx_spoilt = 0;\n", ""),
    # the wait for an idle bus just out of reset mode (twai_fake_set_start_wait)
    ("no start wait after a start", "    g_idle_at = twai_fake_now() + g_start_wait;\n    return ESP_OK;", "    return ESP_OK;"),
    ("no start wait after a register-level exit", "    g_idle_at = twai_fake_now() + g_start_wait;\n    if (g_buf_full", "    if (g_buf_full"),
    ("the start wait on by default", "    g_start_wait = g_idle_at = 0;\n", "    g_start_wait = 300;\n    g_idle_at = 0;\n"),
    ("the start wait kept at a fake reset", "    g_start_wait = g_idle_at = 0;\n", ""),
    ("the start wait from the knob's call", "{ g_start_wait = us; }", "{ g_start_wait = us; g_idle_at = twai_fake_now() + us; }"),
    ("the start wait a microsecond long", "twai_fake_now() < g_idle_at;", "twai_fake_now() <= g_idle_at;"),
    ("the start wait in reset mode", " && !g_rm_ll && twai_fake_now() < g_idle_at;", " && twai_fake_now() < g_idle_at;"),
    ("the start wait after a stop",
     "    return g_installed && g_state == TWAI_STATE_RUNNING && !g_rm_ll && twai_fake_now() < g_idle_at;",
     "    return g_installed && !g_rm_ll && twai_fake_now() < g_idle_at;"),
    ("the start wait with no TS", "{ st |= TWAI_LL_STATUS_TS | TWAI_LL_STATUS_RS; }", "{ st |= TWAI_LL_STATUS_RS; }"),
    ("the start wait with no RS", "{ st |= TWAI_LL_STATUS_TS | TWAI_LL_STATUS_RS; }", "{ st |= TWAI_LL_STATUS_TS; }"),
]


def run(cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True).returncode


def build_and_run(cc, src, out, name):
    """test_twai_fake.c on src: "did not build", "fail" or "pass". Then, if
    it passed, test_esp_timer_strong.c on src: a build with its own
    esp_timer_get_time must link and keep its own, so a fake whose
    definition clashes or wins is "fail" (2026-11-27)."""
    exe = os.path.join(out, name)
    flags = [cc, "-std=c11", "-O1", "-w", "-I" + os.path.join(HERE, "include"),
             "-I" + os.path.join(HERE, "host"), "-I" + HERE]
    rc = run(flags + ["-o", exe, os.path.join(HERE, "test_twai_fake.c"), src])
    if rc != 0:
        return "did not build"
    if run([exe]) != 0:
        return "fail"
    strong = exe + "_strong"
    if run(flags + ["-o", strong, os.path.join(HERE, "test_esp_timer_strong.c"), src]) != 0:
        return "fail"
    return "pass" if run([strong]) == 0 else "fail"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", help="the run's folder, which must not exist (default: a new "
                    "<time>_<pid> folder under scratch/twai_fake-mutants/)")
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    a = ap.parse_args(argv)
    if a.out is None:
        a.out = os.path.join(RUNS, "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    if os.path.lexists(a.out):
        print("%s already exists: remove it or give another --out (this run removes the folder "
              "it makes, so it does not run in one it did not make)" % a.out, file=sys.stderr)
        return 2
    os.makedirs(a.out)
    try:
        return run_mutants(a)
    finally:
        remove_tree(a.out)


def run_mutants(a):
    with open(os.path.join(HERE, "twai_fake.c"), encoding="utf-8") as f:
        base = f.read()

    clean = build_and_run(a.cc, os.path.join(HERE, "twai_fake.c"), a.out, "clean")
    print("unmutated: %s" % clean)
    ok = clean == "pass"
    for i, (name, old, new) in enumerate(MUTANTS):
        n = base.count(old)
        if n != 1:
            print("M%02d %-40s BAD MUTANT: its text occurs %d times" % (i, name, n))
            ok = False
            continue
        src = os.path.join(a.out, "m%02d.c" % i)
        with open(src, "w", encoding="utf-8", newline="\n") as f:
            f.write(base.replace(old, new))
        verdict = build_and_run(a.cc, src, a.out, "m%02d" % i)
        killed = verdict == "fail"
        print("M%02d %-40s %s" % (i, name, "killed" if killed else "SURVIVED (" + verdict + ")"))
        ok = ok and killed
    print("mutants: %d, %s" % (len(MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
