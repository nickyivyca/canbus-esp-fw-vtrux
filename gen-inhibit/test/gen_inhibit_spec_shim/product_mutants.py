#!/usr/bin/env python3
"""Can-fail of probe_test.c against the product: the implementor's spec 7 trip 7
mutants of the shipped code, each run through the tester's probe cases.

    python3.13 -B product_mutants.py [--only T3,T4] [--keep]     (Linux, madhouse-debian)
    python3.13 -B product_mutants.py --fixbatch [--only X1] [--keep]
    python3.13 -B product_mutants.py --trip6ev [--only E1] [--keep]    (2026-12-11, trip6ev_test.c)
    python3.13 -B product_mutants.py --decide [--only X9] [--keep]     (2026-12-12, decide_test.c)
    python3.13 -B product_mutants.py --bootsha [--only X15] [--keep]   (2026-12-13, boot_sha_test.c)
    python3.13 -B product_mutants.py --force [--only E23] [--keep]     (2026-12-13, force_test.c)
    python3.13 -B product_mutants.py --failcount [--only X26] [--keep] (2026-12-15, failcount_test.c and
                                                                       force_test.c's forceinh build)
    python3.13 -B product_mutants.py --hold [--only X31] [--keep]      (2026-12-16, hold_test.c)
    python3.13 -B product_mutants.py --firsttrip [--only X35] [--keep] (2026-12-28, first_trip_test.c)
    python3.13 -B product_mutants.py --page [--only X40] [--keep]      (2026-12-29, page_test.c)
    python3.13 -B product_mutants.py --arm [--only X59] [--keep]       (2026-12-29, arm_test.c, both builds)
    python3.13 -B product_mutants.py --abort [--only X70] [--keep]     (2026-12-30, abort_test.c)
    SPEC_BOARD=wican_pro python3.13 -B product_mutants.py --engmon [--only X74] [--keep]  (2026-12-30, engmon_test.c)
    SPEC_BOARD=wican_pro python3.13 -B product_mutants.py --engmon-diag [--only X140]     (2026-12-31, engmon_diag_check.py)
SPEC_BOARD in the environment names the board's configuration (build.sh; wican_v3 without it).

--fixbatch (2026-12-09): the can-fail of fixbatch_test.c (the gate review fix batch's
F5, F3 and F4 rows) instead: the implementor's G6 and G7 (spec 7 condition 10's two
halves) and the tester's own X-series below, each run through every fixbatch case. The
implementor's table has no mutant of the F5 wait or the F3 settings, so X1-X4 are the
tester's, written against the shipped gen_inhibit.c of gen-inhibit/main 5fd0b4b1; each
names what it breaks. An X edit that no longer matches is an ERROR, as any edit.
fixbatch_test.c is built twice, plainly and as the auto-arm build (AUTOARM_ARGS, its one
case f3_autoarm, the worker state machine row's clause changed 2026-12-08); every copy runs
both, and the control must give only PASS lines from each. X5 (2026-12-09, at
gen-inhibit/main 35c8b565) changes only the auto-arm build, so only f3_autoarm can catch it.

The mutants are not written here. They are the T-series entries of the implementor's
../gen_inhibit_shim/mutate.py (its MUT table: name -> (file under the project folder,
[(old, new), ...])), read from that file's text with ast, never imported, so this
file holds no product code and no reading of it. Each T mutant breaks one part of
spec 7 trip 7's decision or spec 11's probe on the same path (that file says which).

For each mutant: a copy, in this run's own folder in the worktree's scratch/, of the
project folder's parts build.sh compiles (firmware/main, test/gen_inhibit_shim's
sources and mock/, test/diag_host, this folder); the edits applied to the copy (an
edit that does not match its count is an error, never a catch); probe_test built
there by build.sh as run_spec_shim.py builds it, with the shared checkout and the
pinned shared/diag of this worktree (WICANDIR, DIAGDIR); every case run. A mutant is
CAUGHT when a case prints a RESULT line that is not PASS. A build failure, a crash
or no RESULT line is not a catch. The unmutated copy is run first and must give only
PASS lines, or the run stops: a control that fails would catch every mutant.

A survivor is reported as it is, with the cases that ran: it means these cases do
not exercise what that mutant breaks, not that the product is wrong. Exit 0 only
when the control passes and every mutant is caught. Gen-inhibit tester, 2026-11-23.
"""
import ast
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import host_env  # noqa: E402

PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
IMPL_MUTATE = os.path.join(PROJECT, "test", "gen_inhibit_shim", "mutate.py")
FIXBATCH_IMPL = ("G6_", "G7_")
# The tester's mutants for --fixbatch (2026-12-09), at gen-inhibit/main 5fd0b4b1.
TESTER_MUT = {
    # spec 8.1 rows 5, 6 (F5): no wait for the frame on the wire
    "X1_teardown_no_wait": ("firmware/main/gen_inhibit.c", [(
        "#define GI_TEARDOWN_WAIT_US  1000\n", "#define GI_TEARDOWN_WAIT_US  0\n")]),
    # ... a wait shorter than the 1 ms the rows give
    "X2_teardown_wait_400us": ("firmware/main/gen_inhibit.c", [(
        "#define GI_TEARDOWN_WAIT_US  1000\n", "#define GI_TEARDOWN_WAIT_US  400\n")]),
    # spec 3.2, 3.3 (F3): the fixed rate is not 500 kbit/s
    "X3_fixed_rate_250k": ("firmware/main/gen_inhibit.c", [(
        "    can_set_bitrate(CAN_500K);\n", "    can_set_bitrate(CAN_250K);\n")]),
    # spec 3 (F3's "listen-only in OBSERVE"): OBSERVE installs in normal mode
    "X4_observe_not_listen_only": ("firmware/main/gen_inhibit.c", [(
        "    can_set_silent(listen_only ? 1 : 0);\n", "    can_set_silent(0);\n")]),
    # the worker state machine row (changed 2026-12-08, Q39): an auto-arm build keeps the
    # stored settings (only the auto-arm build: f3_fixed's manual build is unchanged, so
    # only f3_autoarm can catch it)
    "X5_autoarm_keeps_stored": ("firmware/main/gen_inhibit.c", [("     */\n    gi_fixed_bus_settings(false);\n",
         "     */\n    if (GEN_INHIBIT_AUTOARM_MODE == GEN_INHIBIT_OFF) gi_fixed_bus_settings(false);\n"),
        ("        gi_fixed_bus_settings(want_listen_only);\n",
         "        if (GEN_INHIBIT_AUTOARM_MODE == GEN_INHIBIT_OFF) gi_fixed_bus_settings(want_listen_only);\n")]),
}
AUTOARM_ARGS = host_env.AUTOARM_ARGS   # fixbatch_test.c's second build, its one case f3_autoarm
# --trip6ev (2026-12-11, gen-inhibit/main 3638091d): the can-fail of trip6ev_test.c (spec 7 trip 6's
# error events, spec 11's err_n, drv.bus_error and ctr_bad). The implementor's E1-E7 and these two,
# for what E1-E7 leave: X6 the page's drv.bus_error giving the events, not the raw count (case e,
# bus_error_raw); X7 a W of 100 ms, not spec 7's W (case b: a storm then counts far fewer
# events than spec 7's grouping makes, and trips late). The implementor's E4 is caught by ev_both
# from 2026-12-11 (an interrupt carrying both a frame and an error, raised by the case).
# W is 200 us from 2026-12-11 (user, Q65; gen-inhibit/main 71b7f197; it was "planned: 1 ms"): X7
# matches the 200 us define, and X8 puts back the old 1 ms (ev_storm_n: 3 events for 12; ev_edge:
# W + 1 us apart is still one event).
# The implementor's trip 6 mutants by name (2026-12-13): the E prefix is not trip 6's alone (E8 is
# --decide's; E9-E13, with boot_sha256 at gen-inhibit/main 8adf6e80, are the page's: --bootsha's from
# 2026-12-13, and the bench row's other bootloader before that). A listed name missing from the
# table is an error; every other E mutant is named in the output as not run here.
# E25-E27 (2026-12-13, the implementor's trip 6 window fix 229986e8, f6c2b58d; spec 7 "any 10 ...
# wherever they fall"): the verdict on the newest 10 only, a scan of the 16-entry ring, the burst
# kept at a key-on. A table without them (before that fix) is an error, nothing run.
# E28-E30 (2026-12-13, trip 6 at 200, user Q95; gen-inhibit/main d78cb81e): the threshold back to
# 10, the ring back to 16, the page's err_n search one short.
TRIP6_IMPL = ("E1_window_chained", "E2_no_first_frame_gate", "E3_gate_kept_at_start", "E4_error_before_frame",
              "E5_window_strict", "E6_raw_count_to_core", "E7_ctr_jump_after_stale",
              "E25_trip6_newest_ten_only", "E26_trip6_ring_scan", "E27_trip6_burst_kept_at_key_on",
              "E28_trip6_threshold_10", "E29_trip6_ring_16", "E30_err_n_search_one_short")
TRIP6_TESTER_MUT = {
    "X6_page_bus_error_events": ("firmware/main/gen_inhibit.c", [(
        "(unsigned long)(info->bus_errors - at->bus_errors),",
        "(unsigned long)({ uint32_t errev_since_install(void); errev_since_install(); }),"),
        # the page is in a file of its own since 6026b6a6, so the count is let out of the worker's
        ("static uint32_t errev_since_install(void)\n", "uint32_t errev_since_install(void);\nuint32_t errev_since_install(void)\n")]),
    "X7_w_100ms": ("firmware/main/gi_intercept.h", [(
        "#define GI_ERR_EVENT_W_US 200", "#define GI_ERR_EVENT_W_US 100000")]),
    "X8_w_1ms": ("firmware/main/gi_intercept.h", [(
        "#define GI_ERR_EVENT_W_US 200", "#define GI_ERR_EVENT_W_US 1000")]),
    # spec 11 at 200 (Q95): the history 201 deep, so err_n counts to 201 (ev_cap). A threshold
    # of 201 alone is an equivalent mutant: the product clamps the threshold to the ring, so it
    # stays 200 (it survived every case, 17 of 18, 2026-12-13), and a mutant edits one file.
    # And the window 5 s, not 10 s (ev_engine_stop's err_n, ev_anyten).
    "X24_ring_201": ("firmware/main/gi_intercept.h", [(
        "#define GI_ERR_RING 200\n", "#define GI_ERR_RING 201\n")]),
    "X25_window_5s": ("firmware/main/gen_inhibit_core.c", [(
        "    c->err_window_us = 10000000LL;\n", "    c->err_window_us = 5000000LL;\n")]),
}


# --decide (2026-12-12, spec 11's decide histogram, its 12.4 row's host half; gen-inhibit/implementor's
# d2979ea4): the can-fail of decide_test.c. The implementor's E8 (decide in every mode) by its name, since
# the E prefix is trip 6's too, and these, for what E8 leaves:
DECIDE_IMPL = ("E8_decide_every_mode",)
_DEC_END = "                                                           : (uint32_t)d);\n}\n"
DECIDE_TESTER_MUT = {
    # not in PASSIVE (dec_passive, dec_fields, the PASSIVE bucket cases)
    "X9_decide_not_passive": ("firmware/main/gen_inhibit_core.c", [(
        "    if (id != GI_VCM_ID || !gi_mode_decides(mode))\n",
        "    if (id != GI_VCM_ID || mode != GI_INHIBIT)\n")]),
    # not while latched (dec_latched)
    "X10_decide_not_latched": ("firmware/main/gen_inhibit_core.c", [(
        "    if (id != GI_VCM_ID || !gi_mode_decides(mode))\n",
        "    if (id != GI_VCM_ID || !gi_mode_decides(mode) || st->inh.abort_latched)\n")]),
    # every frame in a deciding mode, not only 0x051 (the count cases)
    "X11_decide_every_id": ("firmware/main/gen_inhibit_core.c", [(
        "    if (id != GI_VCM_ID || !gi_mode_decides(mode))\n", "    if (!gi_mode_decides(mode))\n")]),
    # no time measured: the end is the receipt (the bucket cases: VOID)
    "X12_decide_no_time": ("firmware/main/gen_inhibit.c", [(
        "const int64_t t_decided = timed ? esp_timer_get_time() : t_rx;", "const int64_t t_decided = t_rx;")]),
    # placed one bucket up after each add, as by other edges (the bucket cases' placement)
    "X13_decide_bucket_up": ("firmware/main/gi_intercept.c", [(
        _DEC_END, _DEC_END[:-2] + "    for (int i = GI_NBUCKETS - 1; i > 0; i--)\n    {\n"
        "        ic->decide.buckets[i] += ic->decide.buckets[i - 1];\n        ic->decide.buckets[i - 1] = 0;\n"
        "    }\n}\n")]),
    # the page's decide is rx_gap's histogram (dec_observe, dec_respond)
    "X14_page_decide_is_rx_gap": ("firmware/main/gen_inhibit.c", [(
        'hist_json(&st->ic.decide, "decide"', 'hist_json(&st->ic.rx_gap, "decide"')]),
}
# --bootsha (2026-12-13, spec 11's boot_sha256 null rule, user, Q85; the reviewer's answer of
# 2026-12-13, Q2): the can-fail of boot_sha_test.c. The implementor's E9-E13 (boot_sha256 at
# gen-inhibit/main 8adf6e80) by name, and the tester's X15-X16 against the shipped gen_inhibit.c of
# 7ea77353: each makes a failure give a hash on the page instead of null.
BOOTSHA_IMPL = ("E9_boot_sha_every_page", "E10_boot_sha_app_digest", "E11_boot_sha_whole_region",
                "E12_boot_sha_at_init", "E13_boot_sha_retried")
# --force (2026-12-13, spec 6.5 force-inhibit and its 12.4 row with "a miss still stands down"): the
# can-fail of force_test.c, both builds (FORCE_BUILD_ARGS, then plain). The implementor's E14-E24
# (gen-inhibit/implementor ac625397) by name, and the tester's X17-X20 against that commit's code: the
# page's force_inhibit always 0; trip 4 with no debounce; trip 4's debounce doubled; and 0.35 s.
FORCE_IMPL = ("E14_force_m_mode_releases", "E15_force_kept_at_key_on", "E16_force_off_only_with_a_latch",
              "E17_force_off_at_arm", "E18_force_stops_low_soc", "E19_force_lifts_m_mode",
              "E20_force_not_by_the_worker", "E21_force_on_at_boot", "E22_force_inhibit_only",
              "E23_force_stops_trip4", "E24_force_stops_trip1")
FORCE_TESTER_MUT = {
    "X17_page_force_always_0": ("firmware/main/gen_inhibit.c", [(
        "st->inh.force_inhibit ? 1 : 0), buflen);", "0), buflen);")]),
    "X18_trip4_no_debounce": ("firmware/main/gi_inhibit.c", [(
        "        else if (now - inh->rpm_over_since > cfg->rpm_debounce_us)\n", "        else if (1)\n")]),
    "X19_trip4_debounce_doubled": ("firmware/main/gi_inhibit.c", [(
        "        else if (now - inh->rpm_over_since > cfg->rpm_debounce_us)\n",
        "        else if (now - inh->rpm_over_since > 2 * cfg->rpm_debounce_us)\n")]),
    # trip 4's debounce 0.35 s (the gen-inhibit reviewer, 2026-12-13: a 400 ms bound let it pass)
    "X20_trip4_debounce_350ms": ("firmware/main/gi_inhibit.c", [(
        "        else if (now - inh->rpm_over_since > cfg->rpm_debounce_us)\n",
        "        else if (now - inh->rpm_over_since > cfg->rpm_debounce_us + 50000)\n")]),
}
# --failcount (2026-12-15, spec 6.6, gate condition 11 and trip 5's 0x5A0, Q96, with Q98's 1.0 s
# window): the can-fail of failcount_test.c (plain build) and force_test.c's fi_failcount (forceinh
# build). The implementor's E31-E39 (gen-inhibit/implementor 26a49fe9) by name, and the tester's
# X26-X30 against that commit's code: the page names another reason, B5 read from B4, the wire
# reason low_soc, trip 5 on 0x5A0 named stale_shift, condition 11 named no_fresh_shift.
FAILCOUNT_IMPL = ("E31_fail_count_threshold_91", "E32_fail_count_more_than", "E33_gate_no_condition_11",
                  "E34_gate_condition_11_late", "E35_trip5_no_5a0", "E36_trip5_5a0_no_evidence",
                  "E37_5a0_window_half", "E38_5a0_evidence_window_mismatch", "E39_force_stops_fail_count")
FAILCOUNT_TESTER_MUT = {
    "X26_page_reason_low_soc": ("firmware/main/gen_inhibit_core.c", [(
        '    case GI_DISABLE_FAIL_COUNT: return "fail_count";', '    case GI_DISABLE_FAIL_COUNT: return "low_soc";')]),
    "X27_b5_read_from_b4": ("firmware/main/gi_inhibit.c", [(
        "        const uint8_t count = data[GI_FAILCOUNT_BYTE];", "        const uint8_t count = data[GI_FAILCOUNT_BYTE - 1];")]),
    "X28_wire_reason_low_soc": ("firmware/main/gi_inhibit.c", [(
        "latch_disable(inh, GI_DISABLE_FAIL_COUNT, (int32_t)count, now, ev);",
        "latch_disable(inh, GI_DISABLE_LOW_SOC, (int32_t)count, now, ev);")]),
    "X29_trip5_named_stale_shift": ("firmware/main/gi_inhibit.c", [(
        "gi_inh_abort(inh, GI_ABORT_STALE_FAILCOUNT, now, ev);", "gi_inh_abort(inh, GI_ABORT_STALE_SHIFT, now, ev);")]),
    "X30_cond11_named_no_fresh_shift": ("firmware/main/gi_inhibit.c", [(
        "GI_BLOCK_NO_FRESH_FAILCOUNT;", "GI_BLOCK_NO_FRESH_SHIFT;")]),
}
# --hold (2026-12-16, spec 6.7 the hold and gate condition 11's B5 clause, Q99 to Q104): the can-fail
# of hold_test.c (plain build). The implementor's E40-E53 (gen-inhibit/implementor ae85a1e0 and
# aacbdbb9) by name, and the tester's X31-X34 against that code: on=0 leaves the hold on, the hold in
# diag_flags2 bit3, condition 11's B5 refusal named no_fresh_failcount (18), and the hold stops trip 1.
HOLD_IMPL = ("E40_hold_ignored_by_release", "E41_hold_kept_at_key_on", "E42_gate_no_b5_check",
             "E43_gate_b5_ignores_hold", "E44_gate_b5_more_than", "E45_diag_no_hold_bit", "E46_hold_on_clears_latch",
             "E47_page_hold_always_0", "E48_hold_stops_m_mode", "E49_hold_stops_low_soc", "E50_hold_stops_trip5",
             "E51_hold_set_by_the_poster", "E52_gate_passes_with_no_b5", "E53_hold_waives_no_b5")
HOLD_TESTER_MUT = {
    "X31_hold_off_ignored": ("firmware/main/gen_inhibit_core.c", [(
        "    st->inh.hold = on;              /* spec 6.7; see the header */\n",
        "    st->inh.hold = st->inh.hold || on;  /* spec 6.7; see the header */\n")]),
    "X32_diag_hold_bit3": ("firmware/main/gen_inhibit_core.c", [(
        "| (st->inh.hold            ? 0x10 : 0));", "| (st->inh.hold            ? 0x08 : 0));")]),
    "X33_block19_named_18": ("firmware/main/gi_inhibit.c", [(
        "        inh->arm_block = GI_BLOCK_FAIL_COUNT_HIGH;", "        inh->arm_block = GI_BLOCK_NO_FRESH_FAILCOUNT;")]),
    "X34_hold_stops_trip1": ("firmware/main/gi_inhibit.c", [(
        "        gi_inh_abort(inh, GI_ABORT_VCM_FAULT, now, ev);\n",
        "        if (!inh->hold) gi_inh_abort(inh, GI_ABORT_VCM_FAULT, now, ev);\n")]),
}
# --firsttrip (2026-12-28, spec 7 "the first trip's reason stays until its latch is cleared", Q148):
# the can-fail of first_trip_test.c (plain build), the tester's, against d4f205fd's core. The
# implementor's E54 and E55 are not here: in the worker a trip gives the pending answer up, so no
# later trip is reported and neither can show; ../gen_inhibit_host/first_trip_check.py has them.
FIRSTTRIP_TESTER_MUT = {
    # the answer given up at the trip takes the reason (page_keeps, diag_keeps, the sweeps)
    "X35_standdown_takes_reason": ("firmware/main/gen_inhibit_core.c", [(
        "void gi_on_inhibit_standdown(gi_state_t *st)\n{\n",
        "void gi_on_inhibit_standdown(gi_state_t *st)\n{\n"
        "    if (st->inh.abort_latched) st->inh.abort_reason = GI_ABORT_TX_FAILED;\n")]),
    # the first reason of all stays for ever (next_page, next_diag)
    "X36_first_reason_for_ever": ("firmware/main/gi_inhibit.c", [(
        "    if (!inh->abort_latched)\n    {\n        inh->abort_reason = why;\n",
        "    static gi_abort_t first;\n    if (!first) first = why;\n    {\n        inh->abort_reason = first;\n")]),
    # a re-arm leaves the reason, a key-on the latch (clear)
    "X37_rearm_keeps_reason": ("firmware/main/gi_inhibit.c", [(
        "    inh->arm_block    = GI_BLOCK_GATE_NOT_EVALUATED;\n    inh->abort_reason = GI_ABORT_NONE;\n",
        "    inh->arm_block    = GI_BLOCK_GATE_NOT_EVALUATED;\n")]),
    "X38_keyon_keeps_latch": ("firmware/main/gi_inhibit.c", [(
        "    inh->abort_latched = false;\n    inh->abort_reason  = GI_ABORT_NONE;\n    inh->disabled      = false;",
        "    inh->abort_reason  = GI_ABORT_NONE;\n    inh->disabled      = false;")]),
    # 0x7F8 calls every failed transmit "tx failed", a refused one too (ft_rearm's next_diag)
    "X39_diag_refused_as_failed": ("firmware/main/gen_inhibit_core.c", [(
        "WICAN_Diag_Status2, diag_abort_reason, st->inh.abort_reason,",
        "WICAN_Diag_Status2, diag_abort_reason, (gi_abort_t)(st->inh.abort_latched && st->ic.tx_fail ? "
        "GI_ABORT_TX_FAILED : st->inh.abort_reason),")]),
}
# --page (2026-12-29, spec 11 "A status reading is one snapshot", Q165): the can-fail of page_test.c,
# the tester's, against the implementor's 7efe7e02. The faults of shared/state_copy itself (a copy
# read half written, one taken for a later request's) are its own tests' to catch: that file is not
# in the copy that is changed here.
_GI = "firmware/main/gen_inhibit.c"
# the end of a page without an answer, and C that takes one key and its value out of that page
_UNANSWERED_END = '        m = gi_clamp(m + snprintf(buf + m, buflen - m, "}\\n"), buflen);\n'


def _without(key):
    return ('        {\n            char *k = strstr(buf, "\\"%s\\":"), *e = k ? strchr(k, \',\') : NULL;\n'
            '            if (e) { memmove(k, e + 1, strlen(e + 1) + 1); m = (int)strlen(buf); }\n        }\n' % key)


PAGE_TESTER_MUT = {
    # built from the live state, not from the copy: the core, the scheduler, the driver, the error
    # history, a count of another task, the clock (pg_not_live)
    "X40_page_core_live": (_GI, [(
        "    const gi_state_t *st = &s_page.core;\n", "    const gi_state_t *st = &s_core;\n")]),
    "X41_page_sched_live": (_GI, [("gs_json(&s_page.sched, ", "gs_json(&s_sched, ")]),
    "X42_page_driver_live": (_GI, [(
        "    n = gi_clamp(n + drv_json(&s_page.drv, ",
        "    (void)twai_port_status(&s_page.drv);\n    n = gi_clamp(n + drv_json(&s_page.drv, ")]),
    "X43_page_errors_live": (_GI, [(
        "        const gi_err_view_t ev6 = s_page.err;\n",
        "        gi_err_view_t ev6;\n        gi_err_view(&s_core, esp_timer_get_time(), &ev6);\n")]),
    "X44_page_refused_live": (_GI, [(
        "(unsigned long)s_page.refused_can_send), buflen);", "(unsigned long)s_refused_can_send), buflen);")]),
    "X45_page_uptime_now": (_GI, [(
        "page_own_json(t_now, ", "page_own_json(esp_timer_get_time(), ")]),
    # the reader's own task makes the copy (pg_modes, pg_live)
    "X46_reader_copies": (_GI, [(
        "    (void)ctx;\n    worker_wake();\n", "    (void)ctx;\n    (void)state_copy_serve(s_page_copy);\n")]),
    # the worker makes none while OFF (pg_modes off)
    "X47_no_copy_in_off": (_GI, [("    if (s_page_copy != NULL)\n    {\n        (void)state_copy_serve(",
         "    if (s_page_copy != NULL && s_core.mode != GI_OFF)\n    {\n        (void)state_copy_serve(")]),
    # the worker waits for the page to take its copy (pg_no_wait)
    "X48_worker_waits": (_GI, [("        (void)state_copy_serve(s_page_copy);\n",
         "        if (state_copy_serve(s_page_copy)) vTaskDelay(pdMS_TO_TICKS(2));\n")]),
    # the page gives up too early, and too late (pg_held)
    "X49_page_waits_half": (_GI, [("#define GI_PAGE_WAIT_MS 1000\n", "#define GI_PAGE_WAIT_MS 500\n")]),
    "X50_page_waits_double": (_GI, [("#define GI_PAGE_WAIT_MS 1000\n", "#define GI_PAGE_WAIT_MS 2000\n")]),
    # a page without an answer: it shows the copy before it as if it were new; its uptime_ms is that
    # copy's time; it does not say so; it has no uptime_ms; it has no reset_reason (pg_held; Q177)
    "X51_old_copy_as_answer": (_GI, [("    if (!answered)\n    {\n        int m = ", "    if (0)\n    {\n        int m = ")]),
    "X52_uptime_of_the_old_copy": (_GI, [("page_own_json(esp_timer_get_time(), ", "page_own_json(s_page.t_now, ")]),
    "X53_does_not_say_so": (_GI, [('"{\\"worker_answered\\":false,"', '"{"')]),
    "X57_no_uptime": (_GI, [(_UNANSWERED_END, _without("uptime_ms") + _UNANSWERED_END)]),
    "X58_no_reset_reason": (_GI, [(_UNANSWERED_END, _without("reset_reason") + _UNANSWERED_END)]),
    # the page after it shows the old copy (pg_withdrawn, pg_writing)
    "X54_next_page_old": (_GI, [(
        "    const bool answered = s_page_copy != NULL\n",
        "    static bool gave_up;\n    const bool old = gave_up;\n    gave_up = false;\n"
        "    const bool answered = old || (s_page_copy != NULL\n"), (
        "                                 == STATE_COPY_OK;\n    if (!answered)\n    {\n",
        "                                 == STATE_COPY_OK);\n    if (!answered)\n    {\n        gave_up = true;\n")]),
    # the two times of the copies: exchanged, and the last one for both (pg_times)
    "X55_times_exchanged": (_GI, [("state_copy_times(s_page_copy, &last_us, &longest_us);",
                                   "state_copy_times(s_page_copy, &longest_us, &last_us);")]),
    "X56_longest_is_last": (_GI, [("state_copy_times(s_page_copy, &last_us, &longest_us);",
                                   "state_copy_times(s_page_copy, &last_us, NULL);\n        longest_us = last_us;")]),
}
# --arm (2026-12-29, spec 3, 3.2, 8.1 rows 1, 2 and 5): the can-fail of arm_test.c, the tester's,
# against the implementor's 254bdd63. X59 is the order of the code before it.
_ARM_FAIL = "                s_we_enabled_bus = false;\n                ESP_LOGE(TAG, \"cannot arm: port 0"
ARM_TESTER_MUT = {
    # the bus is ours only after the bring-up
    "X59_owned_after_bring_up": (_GI, [("        s_we_enabled_bus = true;\n        const esp_err_t up = ",
         "        const esp_err_t up = "),
        ("            return ESP_ERR_INVALID_STATE;\n        }\n    }\n    /*\n     * Belt and braces",
         "            return ESP_ERR_INVALID_STATE;\n        }\n        s_we_enabled_bus = true;\n    }\n    /*\n     * Belt and braces")]),
    # ... and stays ours after one that failed
    "X60_owned_after_failure": (_GI, [("            s_we_enabled_bus = false;\n            ESP_LOGE(TAG, \"cannot arm: port 0",
         "            ESP_LOGE(TAG, \"cannot arm: port 0")]),
    # a failed bring-up is answered with OK
    "X61_failure_replied_ok": (_GI, [("(int)twai_port_last_step(), esp_err_to_name(up));\n            return ESP_ERR_INVALID_STATE;\n",
         "(int)twai_port_last_step(), esp_err_to_name(up));\n            return ESP_OK;\n")]),
    # the owner is the core's mode alone
    "X62_owner_is_the_mode": (_GI, [(
        "    return gi_bus_wanted(&s_core) || s_wstate != GI_WORKER_IDLE || s_we_enabled_bus;\n",
        "    return s_core.mode != GI_OFF;\n")]),
    # the bus is given up before the driver is taken down
    "X63_given_up_before_teardown": (_GI, [(
        "                worker_teardown();      /* spec 8.1 rows 6 and 7 */\n                s_we_enabled_bus = false;",
        "                s_we_enabled_bus = false;\n                worker_teardown();")]),
    # an arm refused after a bring-up that succeeded keeps the bus (8.1 row 1's check)
    "X64_refused_arm_keeps_bus": (_GI, [(
        "    if (s_wstate == GI_WORKER_IDLE && s_we_enabled_bus)\n", "    if (0)\n"), (
        "    const esp_err_t r = apply_mode(mode, offset_us);   /* rows 1, 2, 5, 6 */\n",
        "    const esp_err_t r = apply_mode(mode, offset_us);\n    if (mode == GEN_INHIBIT_OFF) s_release_bus = true;\n")]),
    # the controller is not checked after the install
    "X65_running_not_checked": (_GI, [("    if (!controller_running())\n", "    if (0)\n")]),
    # a refused send is not counted (3.2)
    "X66_refusal_not_counted": (_GI, [("    s_refused_can_send++;\n", "")]),
    # 5.1 item 2: a narrowed filter survives the arm. Both places that force accept-all are taken
    # out: each one alone still forces it.
    "X67_filter_survives": (_GI, [("        can_set_filter(0);\n        can_set_mask(0xFFFFFFFF);\n",
         ""),
        ("    if (can_filter_narrowed())\n    {\n        ESP_LOGE(TAG, \"cannot arm: acceptance filter",
         "    if (0)\n    {\n        ESP_LOGE(TAG, \"cannot arm: acceptance filter"),
        ("        f->acceptance_code = 0;\n        f->acceptance_mask = 0xFFFFFFFF;\n",
         "")]),
    # 8.1 row 6 (2026-12-30, user, Q191): the bus released before the reply to OFF
    "X68_released_before_the_reply": (_GI, [(
        "        s_release_bus = true;\n    }\n    return ESP_OK;\n}\n",
        "        { void x68_teardown(void); x68_teardown(); }\n        s_we_enabled_bus = false;\n    }\n    return ESP_OK;\n}\n"),
        # the request is in the inhibit's own file since 6026b6a6, so the teardown is let out of the worker's
        ("\nesp_err_t port_to(gm_port_mode_t want, int mode)\n{",
         "\nvoid x68_teardown(void);\nvoid x68_teardown(void) { worker_teardown(); }\nesp_err_t port_to(gm_port_mode_t want, int mode)\n{")]),
    # ... and not in the same pass: the worker sleeps first
    "X69_released_a_pass_later": (_GI, [(
        "            if (s_release_bus)\n            {\n                s_release_bus = false;\n",
        "            static bool seen;\n            if (s_release_bus && !(seen = !seen))\n            {\n                s_release_bus = false;\n")]),
}
# --engmon (2026-12-30, engine-monitor SPEC M8, SPEC 8.1 and 9.3; user, Q188): the can-fail of
# engmon_test.c, the tester's, against the implementor's fbf35787. What the module decides by itself
# (M2 to M7) has its faults in ../../tools/engine_sim. X70 to X73 and X130 to X132 are --abort's.
_WEB = "firmware/main/gi_engmon_web.c"
_PAGE = "firmware/main/gi_engmon_page.c"
_EM = "firmware/main/gi_engmon.c"
_CORE = "firmware/main/gen_inhibit_core.c"
_CORE_H = "firmware/main/gen_inhibit_core.h"
_DEV = "firmware/main/gi_engmon_dev.c"     # its requests in the worker, since cb7bbfaa
_MOD = "firmware/main/gi_engmon_module.c"   # the module's adapter, since spec 3.4 (def2ffac)
ENGMON_TESTER_MUT = {
    # M8.1, the requests and their answers
    "X74_arm_is_a_get": (_WEB, [('.uri = "/engine_monitor_arm", .method = HTTP_POST,', '.uri = "/engine_monitor_arm", .method = HTTP_GET,')]),
    "X75_any_mode_arms": (_WEB, [('        if (strcmp(val, "until_passed") == 0)\n', "        if (val[0])\n")]),
    "X76_modes_exchanged": (_WEB, [("return apply(req, EM_DRY_RUN);", "return apply(req, EM_UNTIL_PASSED);")]),
    "X77_no_403": (_WEB, [("    if (err == ESP_ERR_NOT_ALLOWED)\n", "    if (0)\n")]),
    "X78_refused_is_400": (_WEB, [('"409 Conflict"', '"400 Bad Request"')]),
    "X79_refused_without_a_reason": (_WEB, [('"409 Conflict", why)', '"409 Conflict", "")')]),
    "X80_not_taken_is_200": (_WEB, [("    if (err != ESP_OK)      /*", "    if (0)      /*")]),
    "X81_socket_closed_at_409": (_WEB, [('"409 Conflict", why);\n        return ESP_OK;', '"409 Conflict", why);\n        return ESP_FAIL;')]),
    "X82_body_is_not_json": (_WEB, [('"application/json"', '"text/html"')]),
    # M8.1's 403, M8.4, M8.5 and SPEC 8.1, in the worker
    "X83_arms_during_an_update": (_GI, [(
        "        return ESP_ERR_NOT_ALLOWED;                     /* spec 8.1 row 12 */\n    }\n    esp_err_t r = ESP_OK;\n",
        "    }\n    esp_err_t r = ESP_OK;\n")]),
    "X84_arms_in_observe": (_DEV, [("    if (others == GM_PORT_LISTEN_ONLY)\n", "    if (0)\n")]),
    "X85_observe_while_armed": (_GI, [("    if (mode == GEN_INHIBIT_OBSERVE && others == GM_PORT_NORMAL)\n",
         "    if (0)\n")]),
    "X86_bus_released_while_armed": (_CORE_H, [("        if (GM_LIST[i].port_mode(st, GM_PORT_VEHICLE) != GM_PORT_OFF)\n", "        if (GM_LIST[i].port_mode == gm_inh_port_mode && st->mode != GI_OFF)\n")]),
    # the one place that asks for the release, since cb7bbfaa
    "X87_bus_kept_after_disarm": (_GI, [("    if (s_wstate == GI_WORKER_IDLE && s_we_enabled_bus)\n    {\n        s_release_bus = true;\n",
         "    if (0)\n    {\n        s_release_bus = true;\n")]),
    "X88_bus_comes_up_listen_only": (_GI, [("    return port_to(GM_PORT_NORMAL, -1);\n",
         "    return port_to(GM_PORT_LISTEN_ONLY, -1);\n")]),
    "X89_update_while_armed": (_GI, [("    if (s_wstate != GI_WORKER_IDLE || gm_refused(&s_core, GM_ACT_UPDATE))\n",
         "    if (s_wstate != GI_WORKER_IDLE && s_core.mode != GI_OFF)\n")]),
    # M2.3 and M8.6
    "X90_one_monitor_is_both": (_EM, [("    if (mode == EM_UNTIL_PASSED && em_monitors_complete(&sig)\n", "    if (mode == EM_UNTIL_PASSED && (sig.bit_b5 || sig.bit_b7)\n")]),
    "X91_arms_when_complete": (_EM, [("        return EM_REFUSED_PASSED;\n", "        (void)0;\n")]),
    "X92_runs_beside_the_inhibit": (_EM, [("        .busy       = m->busy,\n", "        .busy       = false,\n"), ("    if (busy && m->run.on)\n", "    if (0)\n")]),
    "X93_dry_run_sends": (_EM, [("    const bool sends = m->mode == EM_UNTIL_PASSED;\n", "    const bool sends = m->mode != EM_OFF;\n")]),
    # M8.2, the status
    "X94_no_off_reason": (_PAGE, [('m->mode == EM_OFF ? off_name(m->off_why) : ""', '""')]),
    "X95_names_exchanged": (_PAGE, [('return "vcm_idle";', 'return "engine_speed";')]),
    "X96_lost_names_exchanged": (_PAGE, [('return "lost_471";', 'return "lost_5a2";')]),
    "X97_busy_has_no_name": (_PAGE, [('return "intercept_busy";', 'return "hold";')]),
    "X98_no_intercept_reason": (_PAGE, [('m->trip == EM_TRIP_INTERCEPT ? ic_trip : ""', '""')]),
    "X99_one_monitor_reads_2": (_PAGE, [("(sig->bit_b5 ? 1 : 0) + (sig->bit_b7 ? 1 : 0)", "(sig->bit_b5 || sig->bit_b7) ? 2 : 0")]),
    "X100_not_received_reads_0": (_PAGE, [("    if (!sig->monitors_seen.have)\n", "    if (0)\n")]),
    "X101_live_with_a_scan_tool": (_PAGE, [("    return !sig->status_frozen && sig->monitors_seen.have", "    return sig->monitors_seen.have")]),
    "X102_time_in_seconds": (_PAGE, [("m->running_us / 1000, done", "m->running_us / 1000000, done")]),
    "X103_cap_at_a_fixed_speed": (_PAGE, [("NM_ARGS(em_cap_mnm(s->engine_rpm))", "NM_ARGS(em_cap_mnm(1800))")]),
    "X104_torque_without_its_sign": (_PAGE, [("(int)s->engine_rpm, NM_ARGS(m->torque_mnm),", "(int)s->engine_rpm, NM_ARGS(m->torque_mnm / 2),")]),
    "X105_time_limit_has_no_name": (_PAGE, [('return "time_limit";', 'return "request";')]),
    # M3.1 and M3.2, the answer
    "X106_counter_not_stolen": (_EM, [("    out[5] = (uint8_t)(((rx[5] & 0x0F) + 1) & 0x0F);\n", "    out[5] = rx[5];\n")]),
    "X107_b0_of_the_inhibit": (_EM, [("    out[0] = rx[0];\n", "    out[0] = 0x08;\n")]),
    "X108_no_speed_reference": (_EM, [("    out[3] = rx[3];\n", "    out[3] = 0;\n")]),
    "X109_every_other_frame": (_MOD, [("    else if (answers)\n    {\n        (void)gi_ic_answer_bytes(", "    else if (answers && (rx->data[5] & 1))\n    {\n        (void)gi_ic_answer_bytes(")]),
    # M7's last row; SPEC 7 trips 6, 7 and 8; M2.7
    "X110_short_frame_ignored": (_MOD, [("    const gi_abort_t why = (rx->dlc < 6)\n", "    const gi_abort_t why = (0)\n")]),
    "X111_error_frames_ignored": (_MOD, [
        ("                           : gi_ic_error_trip(&st->ic, &st->cfg, rx->t_us);\n", "                           : GI_ABORT_NONE;\n"),
        ("            why = gi_ic_error_trip(&st->ic, &st->cfg, now);\n", "            (void)0;\n")]),
    "X112_failed_answers_ignored": (_MOD, [("    if (r->trip != GI_ABORT_NONE)\n", "    if (0)\n")]),
    "X113_trips_with_no_run_on": (_MOD, [("    if (rx->id != GI_VCM_ID || !st->em.run.on)\n    {\n        return;\n    }\n",
                                           "    if (rx->id != GI_VCM_ID)\n    {\n        return;\n    }\n    if (rx->dlc < 6 && st->em.mode != EM_OFF) { st->em.trip = EM_TRIP_INTERCEPT; }\n"
                                           "    if (!st->em.run.on) return;\n")]),
    "X114_dry_run_judges_following": (_EM, [("    if (m->run.on && sends && got == GOT_GEN && not_following(m, now))\n", "    if (m->run.on && got == GOT_GEN && not_following(m, now))\n")]),
    "X115_dry_run_judges_the_band": (_EM, [("    if (sends)\n    {\n        if (out_of_band(m, now))\n", "    if (!sends && out_of_band(m, now)) { trip(m, EM_TRIP_BAND); return false; }\n    if (sends)\n    {\n        if (out_of_band(m, now))\n")]),
    # M8.1's other 409s, M8.4's 400, M8.2's null, M2.5
    "X117_observe_refused_without_its_reason": ("firmware/main/gi_wican.c", [("    if (GM_SEVERAL && serr == ESP_ERR_NOT_SUPPORTED)\n",
         "    if (0)\n")]),
    "X118_no_bus_is_200": (_DEV, [("            return GEN_INHIBIT_ERR_EM_BUS;\n",
         "            return ESP_OK;\n")]),
    "X119_controller_off_the_bus_arms": (_DEV, [("        if (others != GM_PORT_OFF)\n        {\n            return GEN_INHIBIT_ERR_EM_CONTROLLER;\n        }\n        if (gm_port_up() != ESP_OK)\n",
         "        if (others == GM_PORT_OFF && gm_port_up() != ESP_OK)\n")]),
    "X120_a_new_arm_forgets_the_monitors": (_EM, [("    m->sig  = sig;\n", "    m->sig  = sig;\n    m->sig.monitors_seen.have = false;\n")]),
    "X121_a_release_stops_the_module": (_MOD, [
        ("    em_set_busy(&st->em, others_answer(st));\n    em_tick(", "    em_set_busy(&st->em, others_answer(st) || st->inh.disabled);\n    em_tick("),
        ("    em_set_busy(&st->em, others_answer(st));\n    const bool answers", "    em_set_busy(&st->em, others_answer(st) || st->inh.disabled);\n    const bool answers")]),
    # X122 (diag pages with the module alone armed) went on 2026-12-31: M8.3 wants them. The old rule is X159's fault.
    # SPEC 5.1 item 3 and 7 condition 10; M8.2's off_reason bus_lost (Q196), SPEC 8.1 rows 5, 7 and 9
    "X123_arms_before_the_boot_writes": (_DEV, [("    if (st->boot_writes_pending)\n", "    if (0)\n")]),
    "X124_receive_errors_leave_it_armed": (_CORE, [("        gm_bus_lost(st, GM_N, GI_SELF_OFF_RX_ERRORS);\n",
         "        gm_inh_bus_lost(st, GI_SELF_OFF_RX_ERRORS);\n")]),
    "X125_another_caller_leaves_it_armed": (_GI, [("        gm_bus_lost(&s_core, GM_N, GI_SELF_OFF_QUIESCE);\n",
         "        gm_inh_bus_lost(&s_core, GI_SELF_OFF_QUIESCE);\n")]),
    "X126_failed_reinstall_leaves_it_armed": (_GI, [("    if (others != GM_PORT_OFF && !can_is_enabled())\n",
         "    if (0)\n")]),
    "X127_bus_lost_has_no_name": (_PAGE, [('return "bus_lost";', 'return "request";')]),
    "X128_bus_lost_is_a_trip": (_EM, [("        go_off(m, EM_OFF_BUS);\n", "        go_off(m, EM_OFF_BUS);\n        m->trip = EM_TRIP_INTERCEPT;\n")]),
    "X129_bus_lost_over_an_old_reason": (_EM, [("void em_bus_lost(em_t *m)\n{\n    if (m->mode != EM_OFF)\n", "void em_bus_lost(em_t *m)\n{\n    if (1)\n")]),
    # SPEC 5.2 item 5: the answer that waits is not given up at a run's end
    "X116_answer_not_withdrawn": (_MOD, [("bool gm_em_answering(const gi_state_t *st)\n{\n    return st->em.run.on;\n", "bool gm_em_answering(const gi_state_t *st)\n{\n    return st->em.mode != EM_OFF;\n")]),
}
# --abort (2026-12-30, spec 5.2 items 4 and 9): the can-fail of abort_test.c, the tester's, against
# gi_sched.c of gen-inhibit/main 4c947dbe.
_SC = "firmware/main/gi_sched.c"
ABORT_TESTER_MUT = {
    # one abort only: a first one with no effect leaves the page in the controller
    "X70_one_abort_only": (_SC, [(
        "    gs_buf_t b = s->hal->abort_if_awaiting(s->hal->ctx);\n",
        "    gs_buf_t b = s->abort_cmds_this ? s->hal->buf_state(s->hal->ctx) : s->hal->abort_if_awaiting(s->hal->ctx);\n")]),
    # the answer waits for the page: no abort
    "X71_no_preemption": (_SC, [("        && s->q[GS_CLASS_INHIBIT].n > 0\n        && s->hal->buf_state(s->hal->ctx) == GS_BUF_AWAITING)\n",
                                 "        && s->q[GS_CLASS_INHIBIT].n > 0 && false\n        && s->hal->buf_state(s->hal->ctx) == GS_BUF_AWAITING)\n")]),
    # the loop ends while the page is in arbitration, so an aborted page is credited as sent and lost
    "X72_loop_ends_at_ts1": (_SC, [("     * bound (a withdrawn inhibit), only a free buffer ends this loop.\n     */\n    return false;\n",
                                    "     * bound (a withdrawn inhibit), only a free buffer ends this loop.\n     */\n    return true;\n")]),
    # an aborted page is not queued again
    "X73_aborted_page_dropped": (_SC, [("                if (q_push_head(&s->q[c], &sl))\n", "                if (0)\n")]),
    # 5.2 item 6 (Q202): the page sent again is counted, and goes out once more only for the one abort that it won
    "X130_requeue_not_counted": (_SC, [("                    s->st.cls[c].requeued++;\n", "                    (void)0;\n")]),
    "X131_abort_not_counted": (_SC, [("                sl.deadline_n = s->held_deadline_n;\n                s->st.cls[c].aborted++;\n",
                                      "                sl.deadline_n = s->held_deadline_n;\n")]),
    "X132_requeued_two_times": (_SC, [("                if (q_push_head(&s->q[c], &sl))\n", "                if (q_push_head(&s->q[c], &sl) && q_push_head(&s->q[c], &sl))\n")]),
    # 5.2 item 4's bound (1.5 ms, Q201): the second abort waits 1.7 ms, so the buffer is free just after the bound
    "X160_second_abort_late": (_SC, [(
        "    gs_buf_t b = s->hal->abort_if_awaiting(s->hal->ctx);\n",
        "    gs_buf_t b = now - s->abort_since < 1700 ? s->hal->buf_state(s->hal->ctx) : s->hal->abort_if_awaiting(s->hal->ctx);\n")]),
}
BOOTSHA_TESTER_MUT = {
    # a failed read is not seen: the page carries the hash of whatever the buffer held (bs_read)
    "X15_boot_sha_read_err_ignored": ("firmware/main/gen_inhibit.c", [(
        "PART_TYPE_DATA, sha) != ESP_OK)", "PART_TYPE_DATA, sha) != ESP_OK && 0)")]),
    # a header that does not parse falls back to the whole region (bs_header)
    "X16_boot_sha_header_err_whole_region": ("firmware/main/gen_inhibit.c", [(
        "    if (esp_image_get_metadata(&region, &md) != ESP_OK\n",
        "    if (esp_image_get_metadata(&region, &md) != ESP_OK && (md.image_len = region.size, 0)\n")]),
}


# The one helper the implementor's table calls (its E14-E24, 2026-12-13): _IF_FORCE(on, off="") gives
# "#if GI_FORCE_INHIBIT\n" + on + ("#else\n" + off if off else "") + "#endif\n". Its body is read from the
# file and must be this one, or every entry that calls it is skipped (never guessed).
IF_FORCE_BODY = 'return "#if GI_FORCE_INHIBIT\\n" + on + ("#else\\n" + off if off else "") + "#endif\\n"'


def _if_force(on, off=""):
    return "#if GI_FORCE_INHIBIT\n" + on + ("#else\n" + off if off else "") + "#endif\n"


def _text(node, helpers):
    """The value of a table entry's node: string constants, + between strings, tuples
    and lists, and calls to a known helper with string arguments. Anything else is a
    ValueError, as ast.literal_eval gives."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        a, b = _text(node.left, helpers), _text(node.right, helpers)
        if isinstance(a, str) and isinstance(b, str):
            return a + b
        raise ValueError("+ of non-strings")
    if isinstance(node, (ast.Tuple, ast.List)):
        return tuple(_text(e, helpers) for e in node.elts)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers
            and not node.keywords and 1 <= len(node.args) <= 2):
        args = [_text(a, helpers) for a in node.args]
        if all(isinstance(a, str) for a in args):
            return helpers[node.func.id](*args)
    raise ValueError("not a literal: %s" % type(node).__name__)


def t_mutants(path=IMPL_MUTATE, prefix="T"):
    """{name: (file, [(old, new), ...])} for the MUT entries whose name starts with
    prefix, read from the file's text. An entry that is neither plain literals nor
    calls to _IF_FORCE whose body in the file is IF_FORCE_BODY (compared as syntax
    trees) is skipped and named in the second return value."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    helpers = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_IF_FORCE":
            ret = [s for s in node.body if isinstance(s, ast.Return)]
            args = [a.arg for a in node.args.args]
            if (len(ret) == 1 and args == ["on", "off"] and len(node.args.defaults) == 1
                    and ast.dump(ret[0]) == ast.dump(ast.parse(IF_FORCE_BODY).body[0])):
                helpers["_IF_FORCE"] = _if_force
    table = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "MUT" for t in node.targets):
            table = node.value
    if not isinstance(table, ast.Dict):
        raise RuntimeError("no MUT table in %s" % path)
    out, skipped = {}, []
    for k, v in zip(table.keys, table.values):
        name = ast.literal_eval(k)
        if not name.startswith(prefix):
            continue
        try:
            f, edits = _text(v, helpers)
        except ValueError:
            skipped.append(name)
            continue
        out[name] = (f, [tuple(e) for e in edits])
    return out, skipped


# --engmon-diag (2026-12-31, engine-monitor SPEC M8.3; user, Q204): the can-fail of engmon_diag_check.py, on the
# frames 0x7FA and 0x7FB. Only that judge decides here, not engmon_test.c's own lines.
_EDIAG = "firmware/main/gi_engmon_diag.c"
_ETAB = "firmware/main/gi_engmon_diag_table.c"
_S, _V = "    em_dbc_FIT_CAP(raw, ENGMON_Status, ", "    em_dbc_FIT_CAP(raw, ENGMON_Values, "
ENGDIAG_TESTER_MUT = {
    "X140_mode_always_dry_run": (_EDIAG, [(_S + "em_mode, (uint32_t)m->mode);", _S + "em_mode, m->mode ? 1u : 0u);")]),
    "X141_run_is_armed": (_EDIAG, [("em_run, m->run.on);", "em_run, m->mode != EM_OFF);")]),
    "X142_live_is_always": (_EDIAG, [("em_monitors_live, em_monitors_live(&m->sig, now));", "em_monitors_live, 1);")]),
    "X143_not_received_reads_none": (_EDIAG, [("em_monitors_done, em_monitors_done(&m->sig));", "em_monitors_done, em_monitors_done(&m->sig) % 3u);")]),
    "X144_the_wait_not_the_shown_one": (_EDIAG, [("(uint32_t)em_shown_wait(m));", "0u);")]),
    "X145_off_reason_gone_while_armed": (_EDIAG, [("(uint32_t)m->off_why);", "m->mode == EM_OFF ? (uint32_t)m->off_why : 0u);")]),
    "X146_last_end_only_with_no_run": (_EDIAG, [("(uint32_t)m->run.last_end);", "m->run.on ? 0u : (uint32_t)m->run.last_end);")]),
    "X147_trip_gone_when_off": (_EDIAG, [(_S + "em_trip, (uint32_t)m->trip);", _S + "em_trip, m->mode ? (uint32_t)m->trip : 0u);")]),
    "X148_the_intercepts_trip_left_out": (_EDIAG, [("(uint32_t)(m->trip == EM_TRIP_INTERCEPT ? m->ic_reason : 0));", "0u);")]),
    "X149_speed_below_0_is_large": (_EDIAG, [("em_engine_rpm, from_zero(m->sig.engine_rpm));", "em_engine_rpm, (uint32_t)m->sig.engine_rpm);")]),
    "X150_torque_sign": (_EDIAG, [("(m->torque_mnm + TORQUE_OFFSET_MNM)", "(TORQUE_OFFSET_MNM - m->torque_mnm)")]),
    "X151_torque_offset": (_EDIAG, [("#define TORQUE_OFFSET_MNM   1000000", "#define TORQUE_OFFSET_MNM   1001000")]),
    "X152_cap_rounded_up": (_EDIAG, [("(cap + CAP_OFFSET_MNM) / CAP_COUNT_MNM", "(cap + CAP_OFFSET_MNM + CAP_COUNT_MNM - 1) / CAP_COUNT_MNM")]),
    "X153_cap_zero_in_rpm": (_EDIAG, [("EM_CAP_ZERO_RPM / CAP_ZERO_COUNT_RPM);", "EM_CAP_ZERO_RPM / 100);")]),
    "X154_running_in_100_ms": (_EDIAG, [("from_zero(m->running_us / 1000000));", "from_zero(m->running_us / 100000));")]),
    "X155_schema_byte": (_EDIAG, [("em_schema_ver, em_dbc_SCHEMA_VERSION);", "em_schema_ver, em_dbc_SCHEMA_VERSION + 1);")]),
    "X156_the_two_ids_exchanged": (_ETAB, [('"ENGMON_Status", 0x7FAu,', '"ENGMON_Status", 0x7FBu,'), ('"ENGMON_Values", 0x7FBu,', '"ENGMON_Values", 0x7FAu,')]),
    "X157_dlc_7": (_EDIAG, [("    f->dlc = msg->dlc;\n", "    f->dlc = 7;\n")]),
    "X158_one_page_of_the_two": ("firmware/main/gen_inhibit_core.c", [("        st->diag_page = (uint8_t)((st->diag_page + 1) % page_count());\n",
        "        st->diag_page = (uint8_t)((st->diag_page + 1) % page_count());\n        if (page_count() == 7 && st->diag_page == 1) st->diag_page = 2;\n")]),
    "X159_pages_only_with_the_inhibit_armed": ("firmware/main/gen_inhibit_core.c", [("        if (GM_LIST[i].diag_pages > 0\n",
        "        if (GM_LIST[i].diag_pages > 0 && GM_LIST[i].port_mode == gm_inh_port_mode\n")]),
}


def make_copy(dst):
    """The project folder's parts build.sh compiles, at the same relative paths."""
    shutil.copytree(os.path.join(PROJECT, "firmware", "main"), os.path.join(dst, "firmware", "main"))
    shutil.copytree(os.path.join(PROJECT, "test", "diag_host"), os.path.join(dst, "test", "diag_host"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(HERE, os.path.join(dst, "test", "gen_inhibit_spec_shim"),
                    ignore=shutil.ignore_patterns("__pycache__"))
    shim = os.path.join(PROJECT, "test", "gen_inhibit_shim")
    d = os.path.join(dst, "test", "gen_inhibit_shim")
    shutil.copytree(os.path.join(shim, "mock"), os.path.join(d, "mock"))
    for n in os.listdir(shim):
        if n.endswith((".c", ".h", ".py")):
            shutil.copy2(os.path.join(shim, n), d)


def where(dst, f, old):
    """The file under dst that holds an edit's text: f, or, when f does not have it, the one other
    file of firmware/main that does (2026-12-31: spec 3.4 moves code between files, and a moved
    piece is the same mutant). (file, None), or (None, why): the text must occur exactly once in
    the file, and in no more than one other file."""
    main = os.path.join("firmware", "main")

    def count(rel):
        with open(os.path.join(dst, rel), encoding="utf-8", newline="") as fh:
            return fh.read().count(old)
    here = count(f) if os.path.exists(os.path.join(dst, f)) else 0
    if here == 1:
        return f, None
    others = {}
    if here == 0 and f.startswith("firmware/main/"):
        others = {n: count(os.path.join(main, n)) for n in sorted(os.listdir(os.path.join(dst, main))) if n.endswith((".c", ".h"))}
        others = {n: k for n, k in others.items() if k}
        if list(others.values()) == [1]:
            return "firmware/main/" + list(others)[0], None
    return None, "edit matched %d times in %s%s: %r" % (
        here, f, ", and in %s" % ", ".join("%s x%d" % x for x in others.items()) if others else "", old[:60])


def apply(dst, f, edits):
    """Apply edits to dst/f, each in the file where() names; returns an error string or None."""
    for old, new in edits:
        g, why = where(dst, f, old)
        if why:
            return why
        p = os.path.join(dst, g)
        with open(p, encoding="utf-8", newline="") as fh:
            src = fh.read()
        with open(p, "w", encoding="utf-8", newline="") as fh:
            fh.write(src.replace(old, new))
    return None


def run_cases(dst, env, test="probe_test.c", args=None, judge=None):
    """Build the test (probe_test.c by default) in the copy and run every case:
    (RESULT lines, build log). judge: a script of this folder that runs the test's cases itself and
    prints the RESULT lines, in place of the test's own."""
    spec = os.path.join(dst, "test", "gen_inhibit_spec_shim")
    exe = os.path.join(spec, test[:-2] + "_bin")
    b = subprocess.run("NN_TEST=%s bash build.sh %s %s" % (test, exe, host_env.PROBE_BUILD_ARGS if args is None
                                                            else args),
                       shell=True, cwd=spec, capture_output=True, text=True, env=env)
    if b.returncode or not os.path.exists(exe):
        return [], (b.stdout + b.stderr)[-400:]
    if judge:
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, judge), exe], capture_output=True, text=True, env=env)
        res = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
        return res, "" if res else r.stderr[-300:]
    cases = subprocess.run([exe], capture_output=True, text=True, env=env).stdout.split()
    res = []
    for c in cases:
        try:
            r = subprocess.run([exe, c], capture_output=True, text=True, timeout=300, env=env)
            res += [l for l in r.stdout.splitlines() if l.startswith("RESULT ")]
        except subprocess.TimeoutExpired:
            pass
    return res, ""


def main(argv):
    if os.name != "posix":
        print("ERROR    Linux only (madhouse-debian); nothing run")
        return 2
    only = None
    if "--only" in argv:
        only = set(argv[argv.index("--only") + 1].split(","))
    fixbatch = "--fixbatch" in argv
    left = []
    if "--engmon-diag" in argv:
        if os.environ.get("SPEC_BOARD") != "wican_pro":
            print("ERROR    --engmon-diag needs SPEC_BOARD=wican_pro: only the WiCAN Pro has the module; nothing run")
            return 2
        muts, skipped = dict(ENGDIAG_TESTER_MUT), []
        test, builds = "engmon_test.c", [host_env.ENGMON_BUILD_ARGS]
    elif "--engmon" in argv:
        if os.environ.get("SPEC_BOARD") != "wican_pro":
            print("ERROR    --engmon needs SPEC_BOARD=wican_pro: only the WiCAN Pro has the module; nothing run")
            return 2
        muts, skipped = dict(ENGMON_TESTER_MUT), []
        test, builds = "engmon_test.c", [host_env.ENGMON_BUILD_ARGS]
    elif "--abort" in argv:
        muts, skipped = dict(ABORT_TESTER_MUT), []
        test, builds = "abort_test.c", [""]
    elif "--arm" in argv:
        muts, skipped = dict(ARM_TESTER_MUT), []
        test, builds = "arm_test.c", [host_env.ARM_BUILD_ARGS, host_env.ARM_BUILD_ARGS + " " + AUTOARM_ARGS]
    elif "--page" in argv:
        muts, skipped = dict(PAGE_TESTER_MUT), []
        test, builds = "page_test.c", [host_env.PAGE_BUILD_ARGS]
    elif "--firsttrip" in argv:
        muts, skipped = dict(FIRSTTRIP_TESTER_MUT), []
        test, builds = "first_trip_test.c", [""]
    elif "--hold" in argv:
        impl, skipped = t_mutants(prefix="E")
        muts = {k: v for k, v in impl.items() if k in HOLD_IMPL}
        gone = [k for k in HOLD_IMPL if k not in impl]
        if gone:
            print("ERROR    hold mutants not in the implementor's table: %s; nothing run" % ", ".join(gone))
            return 1
        muts.update(HOLD_TESTER_MUT)
        test, builds = "hold_test.c", [""]
    elif "--failcount" in argv:
        impl, skipped = t_mutants(prefix="E")
        muts = {k: v for k, v in impl.items() if k in FAILCOUNT_IMPL}
        gone = [k for k in FAILCOUNT_IMPL if k not in impl]
        if gone:
            print("ERROR    failed-start count mutants not in the implementor's table: %s; nothing run" % ", ".join(gone))
            return 1
        muts.update(FAILCOUNT_TESTER_MUT)
        # two test files: a build entry (file, args) names its own
        test, builds = "failcount_test.c", [("failcount_test.c", ""), ("force_test.c", host_env.FORCE_BUILD_ARGS)]
    elif "--force" in argv:
        impl, skipped = t_mutants(prefix="E")
        muts = {k: v for k, v in impl.items() if k in FORCE_IMPL}
        gone = [k for k in FORCE_IMPL if k not in impl]
        if gone:
            print("ERROR    force-inhibit mutants not in the implementor's table: %s; nothing run" % ", ".join(gone))
            return 1
        muts.update(FORCE_TESTER_MUT)
        test, builds = "force_test.c", [host_env.FORCE_BUILD_ARGS, ""]
    elif "--bootsha" in argv:
        impl, skipped = t_mutants(prefix="E")
        muts = {k: v for k, v in impl.items() if k in BOOTSHA_IMPL}
        gone = [k for k in BOOTSHA_IMPL if k not in impl]
        if gone:
            print("ERROR    boot_sha256 mutants not in the implementor's table: %s; nothing run" % ", ".join(gone))
            return 1
        muts.update(BOOTSHA_TESTER_MUT)
        test, builds = "boot_sha_test.c", [""]
    elif "--decide" in argv:
        impl, skipped = t_mutants(prefix="E")
        muts = {k: v for k, v in impl.items() if k in DECIDE_IMPL}
        muts.update(DECIDE_TESTER_MUT)
        test, builds = "decide_test.c", [host_env.DECIDE_BUILD_ARGS]
    elif "--trip6ev" in argv:
        impl, skipped = t_mutants(prefix="E")
        muts = {k: v for k, v in impl.items() if k in TRIP6_IMPL}
        gone = [k for k in TRIP6_IMPL if k not in impl]
        if gone:
            print("ERROR    trip 6 mutants not in the implementor's table: %s; nothing run" % ", ".join(gone))
            return 1
        left = sorted(k for k in impl if k not in TRIP6_IMPL)
        muts.update(TRIP6_TESTER_MUT)
        test, builds = "trip6ev_test.c", [""]
    elif fixbatch:
        impl, skipped = t_mutants(prefix="G")
        muts = {k: v for k, v in impl.items() if k.startswith(FIXBATCH_IMPL)}
        muts.update(TESTER_MUT)
        test, builds = "fixbatch_test.c", ["", AUTOARM_ARGS]
    else:
        muts, skipped = t_mutants()
        test, builds = "probe_test.c", [None]

    def run_builds(d):
        """Every build's RESULT lines (fixbatch: the plain build, then the auto-arm one)."""
        out, logs = [], []
        for bargs in builds:
            t, b = bargs if isinstance(bargs, tuple) else (test, bargs)
            res, log = run_cases(d, env, t, b, "engmon_diag_check.py" if "--engmon-diag" in argv else None)
            out += res
            if log or not res:
                logs.append(log or "no RESULT line from the build with %r" % (bargs,))
        return out, "; ".join(logs)
    if only:
        muts = {k: v for k, v in muts.items() if k.split("_")[0] in only or k in only}
    ident = host_env.host_identity(True)
    print(host_env.describe(ident))
    if host_env.missing(ident):
        print("ERROR    not recorded: %s" % ", ".join(host_env.missing(ident)))
        return 1
    if skipped:
        print("note     not plain literals, not run: %s" % ", ".join(skipped))
    if left:
        print("note     E mutants that are not trip 6's, not run here: %s" % ", ".join(left))
    py = sys.executable
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHON=py)
    for var, cmd in (("WICANDIR", [py, "-B", os.path.join(PROJECT, "test", "gen_inhibit_shim", "wican_ref.py")]),
                     ("DIAGDIR", [py, "-B", os.path.join(PROJECT, "test", "diag_host", "diag_host.py"), "dir"])):
        if not env.get(var):
            env[var] = subprocess.run(cmd, capture_output=True, text=True, env=env).stdout.strip()
        if not env[var]:
            print("ERROR    no %s" % var)
            return 1
    base = host_env.scratch_dir("product-mutants-spec_shim")
    print("work folder: %s" % base)
    rc = 0
    try:
        ctl = os.path.join(base, "control")
        make_copy(ctl)
        res, log = run_builds(ctl)
        bad = [l for l in res if l.split()[3] != "PASS"]
        print("%s control: %d RESULT lines, %d not PASS%s" % ("ok      " if res and not bad and not log
                                                              else "ERROR   ", len(res),
                                                              len(bad), ("; " + log) if log else ""))
        if not res or bad or log:
            for l in bad[:5]:
                print("         " + l)
            return 1
        caught = errors = 0
        for name in sorted(muts):
            f, edits = muts[name]
            d = os.path.join(base, name)
            make_copy(d)
            err = apply(d, f, edits)
            if err:
                print("ERROR    %s: %s" % (name, err))
                errors += 1
                continue
            res, log = run_builds(d)
            hits = [l for l in res if l.split()[3] != "PASS"]
            caught += bool(hits)
            print("%s %s  (%s%s)" % ("CAUGHT  " if hits else "SURVIVED", name,
                                     "%d of %d lines not PASS" % (len(hits), len(res)) if res
                                     else "NO RESULT: build or crash; " + log,
                                     ("; " + hits[0][:150]) if hits else ""))
            sys.stdout.flush()
            if "--keep" not in argv:
                host_env.remove(d)
        print("\n%d of %d caught by a case, %d errors" % (caught, len(muts), errors))
        rc = 0 if caught == len(muts) and not errors else 1
    finally:
        if "--keep" not in argv:
            host_env.remove(base)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
