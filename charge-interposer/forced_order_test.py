"""The forced-order cases' premise (run_scenario.py, 0041572d): the flow
drop must lead the fault flag by FORCED_ORDER_MIN_GAP_S on the witness (a
board) or on the core's own trace (emulation), or the case is NOT
EXERCISED, whatever its results; and the phase option that moves the
charger's --fault-at through its page rotation.

Tester, 2026-11-08: the premise test of scenario_scope_test.py, which is
retired now that port step 2a is accepted (the charge-interposer reviewer,
2026-11-08). Its scope check against c15f8c05 had one job, 2a's re-run;
this part tests harness logic that stays.

    py -3.14 -B charge-interposer/forced_order_test.py [--can-fail]

--can-fail runs the test against four mutants (the premise always held;
the order alone, without the 150 ms gap; a premise that did not hold
ignored by the verdict; a third case given the premise) and requires each
to fail; exit 0 only if every mutant is caught.

The Kvaser premise (tester, 2026-11-13; the charge-interposer reviewer's
D6): vehicle_sim's "VOID: kvaser TX stall ..." or "VOID: kvaser link ..."
line (kvaser_link) makes a case NOT EXERCISED through evaluate(), its line
(the kernel's USB/CAN lines included) in the reason; three more mutants
(the line never read, a link VOID not read, the premise ignored by the
verdict).

The PCAN diag witness's premise (tester, 2026-11-19; the charge-interposer
reviewer's PCAN ruling 1): a witness whose reader died makes the case NOT
EXERCISED with its error (run_scenario.witness_outcome), where it was an
8.2 FAIL; four more mutants (the old FAIL, the dead witness's rows scored,
the premise dropped by evaluate, the premise ignored by the verdict).

The diag witness on can-tools' canbench.reader_guard (tester, 2026-11-23;
the reviewer's reader_guard ruling): DiagWitness reads with read_loop,
drain=False, its error text "MissedFrames: ..." on an overrun row; a
bus-error row with a BMS id is not logged; stop() returns at once with
frames still queued. Mutants: blind to an overrun row (on_missed="mark"),
the recv unguarded, draining after stop, and bus-error rows logged.

The simulated truck's start (tester, 2026-12-29; the charge-interposer
reviewer's ruling of that day): a bcm_cell_vmax fill frame with the charger in
state 12 makes an emulated case NOT EXERCISED (run_scenario.fill_overlap); six
mutants.

The BMS's contactors (tester, 2026-12-31; the charge-interposer reviewer's
check of that day): a start of the VCM with the contactors open makes an
emulated case NOT EXERCISED, at the first start and after a replug
(run_scenario.start_contactors); seven mutants.
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bench_suite as B                                   # noqa: E402
import run_scenario as R                                  # noqa: E402

FORCED = ("charger-fault-stop-flow-first", "fault-during-override-flow-first")


def _witness(flag_s, drop_s):
    """PCAN witness rows (host, device s, id, data) as read_witness() gives
    them: the VCU's page 00 with flow 1, then the flagged mux-3 page (run
    0d0d's own bytes) and the page 00 with flow 0 at the given times."""
    import protocol as P
    t0 = min(flag_s, drop_s) - 1.0
    rows = [(t0, t0, 0x18EFC000, bytes(P.enc_master(1, 3))),
            (t0 + 0.1, t0 + 0.1, 0x18FFD4C0, bytes.fromhex("0301000000000000")),
            (flag_s, flag_s, 0x18FFD4C0, bytes.fromhex("0301010000000000")),
            (drop_s, drop_s, 0x18EFC000, bytes(P.enc_master(0, 3)))]
    return R.witness_fault_flow_order(rows)


def test_forced_order_premise():
    """The premise on the witness (a board) and on the trace (emulation),
    and verdict_of: a premise that did not hold is NOT EXERCISED."""
    p = R.forced_order("flow")
    assert p == ("forced_order", {"first": "flow", "min_gap_s": 0.15}), p
    # run 0d0d's own figures: the flag first by 152.8 ms -> not held
    ok, why = R._forced_order(_witness(388010.659, 388010.812), "flow", 0.15)
    assert not ok and "the flag first by 153.0 ms" in why, why
    # 6019's: the flow drop first by 226.6 ms -> held
    ok, why = R._forced_order(_witness(1714012.006, 1714011.780), "flow", 0.15)
    assert ok and "the flow drop first by 226.0 ms" in why, why
    # flow first, but by less than the 150 ms the case forces -> not held
    ok, why = R._forced_order(_witness(10.100, 10.000), "flow", 0.15)
    assert not ok and "by at least 150 ms" in why, why
    # the core's trace in emulation, (t_flag, t_drop) ms
    assert R._forced_order((5300.0, 5000.0), "flow", 0.15)[0]
    assert not R._forced_order((5000.0, 5300.0), "flow", 0.15)[0]
    assert R._forced_order((5000.0, 5300.0), "trip", 0.15)[0]
    # nothing to read the order from, or an input missing
    assert not R._forced_order(None, "flow", 0.15)[0]
    assert not R._forced_order((None, 5000.0), "flow", 0.15)[0]
    assert not R._forced_order(dict(t_flag=None, t_drop=1.0, source="w"), "flow", 0.15)[0]
    # the verdict: a premise that did not hold is NOT EXERCISED, whatever
    # the results; without premises, PASS / FAIL as before
    bad, good = [(False, "premise, x")], [(True, "premise, x")]
    assert R.verdict_of(dict(results=[(True, "a")], premises=bad))[0] == "NOT EXERCISED"
    assert R.verdict_of(dict(results=[(False, "a")], premises=bad))[0] == "NOT EXERCISED"
    assert R.verdict_of(dict(results=[(True, "a")], premises=good)) == ("PASS", "")
    assert R.verdict_of(dict(results=[(False, "a")], premises=good)) == ("FAIL", "")
    assert R.verdict_of(dict(results=[(True, "a")])) == ("PASS", "")
    assert R.verdict_of(dict(results=[(False, "a")], premises=[])) == ("FAIL", "")
    # the two forced cases carry the premise first, and no other case does
    for s in R.SCENARIOS:
        has = [k for k, _v in s.expect if k == "forced_order"]
        if s.name in FORCED:
            assert s.expect[0] == R.forced_order("flow"), (s.name, s.expect[0])
        else:
            assert not has, s.name
    # the phase option moves --fault-at only, and refuses a case without one
    sc = R.BY_NAME[FORCED[1]]
    a = R.charger_argv(sc, 0.13)
    assert a[a.index("--fault-at") + 1] == "2500.130" and len(a) == len(sc.charger), a
    assert R.charger_argv(sc, 0.0) == list(sc.charger)
    try:
        R.charger_argv(R.BY_NAME["normal-full"], 0.13)
        raise AssertionError("normal-full has no --fault-at, and was not refused")
    except ValueError:
        pass
    # the bench suite runs both forced cases at offset 0 and at the two
    # other phases, through this option
    assert tuple(B.FORCED_ORDER_SCENARIOS) == FORCED
    assert B.PHASE_OFFSETS_S == (0.13, 0.27)


def test_kvaser_premise():
    """vehicle_sim's Kvaser VOID line (kvaser_link: a TX stall or a link
    not set) makes the case NOT EXERCISED, its line in the reason; a log
    without one, or with an unrelated VOID, leaves the verdict alone."""
    from pathlib import Path
    import scratch_dir
    stall = ("12:00:00 veh VOID: kvaser TX stall: no own echo 120 ms after send returned "
             "at 12:00:01.000; kernel USB/CAN lines 1 in the window 12:00:00..12:00:02: "
             "2026-11-13T12:00:01.5 usb 1-3.2.1: error -71\n")
    link = "12:00:00 veh VOID: kvaser link: the kvaser link reads down in sysfs\n"
    with scratch_dir.run("forced-order-test") as d:
        d = Path(d)
        logs = [d / "v.log", d / "c.log", d / "i.log"]
        for p in logs[1:]:
            p.write_text("")
        for text, want in ((stall, "kvaser TX stall"), (link, "kvaser link")):
            logs[0].write_text("12:00:00 veh started\n" + text)
            res = R.evaluate(R.BY_NAME["normal-full"], *logs, False)
            v, why = R.verdict_of(res)
            assert v == "NOT EXERCISED" and want in why, (v, why)
            if want == "kvaser TX stall":
                assert "error -71" in why, why
        for text in ("12:00:00 veh started\n", "12:00:00 veh VOID: something else\n"):
            logs[0].write_text(text)
            res = R.evaluate(R.BY_NAME["normal-full"], *logs, False)
            assert R.verdict_of(res)[0] != "NOT EXERCISED", res["premises"]
    assert R.kvaser_void("x VOID: kvaser TX stall: y") == "kvaser TX stall: y"
    assert R.kvaser_void("x VOID: kvaser linked") is None


def test_witness_premise():
    """The PCAN diag witness's reader died (the charge-interposer reviewer's
    PCAN ruling 1, 2026-11-19): the case is NOT EXERCISED with its error,
    never an 8.2 FAIL (it was "8.2: the witness failed", a FAIL); a live
    witness is scored as before. DiagWitness keeps the error's type."""
    import inspect
    import time
    import types
    from pathlib import Path
    import can
    import adapter_roles
    import diag_cadence
    import scratch_dir
    sys.path.insert(0, os.path.join(HERE, "bench_drivers"))
    import reader_death
    called = []

    def score():
        called.append(1)
        return (True, "8.2: planted")
    err = "RuntimeError: A PCAN status 0x40000 BUSPASSIVE"
    assert R.witness_outcome(None, score) == (None, None) and not called
    d82, void = R.witness_outcome(types.SimpleNamespace(error=err), score)
    assert d82 is None and void and err in void and "not judged" in void, (d82, void)
    assert not called, "a dead witness's rows were scored"
    assert R.witness_outcome(types.SimpleNamespace(error=None), score) == (
        (True, "8.2: planted"), None) and called
    src = inspect.getsource(R.run_one)
    assert "diag82, witness_void = witness_outcome(witness, score82)" in src
    assert "witness_void=witness_void," in src, "run_one does not pass it on"
    # schema 5 (2026-11-24): misfits= follows it in the same call
    assert "board_start=board_start," in src, "run_one does not pass the start premise on"
    assert "the witness failed" not in src, "run_one still FAILS 8.2 on it"
    with scratch_dir.run("forced-order-witness") as d:
        d = Path(d)
        logs = [d / "v.log", d / "c.log", d / "i.log"]
        for p in logs:
            p.write_text("")
        res = R.evaluate(R.BY_NAME["normal-full"], *logs, False, witness_void=void)
        v, why = R.verdict_of(res)
        assert v == "NOT EXERCISED" and err in why, (v, why)
        assert not any(w.startswith("spec 8.2") for _ok, w in res["results"])
        res = R.evaluate(R.BY_NAME["normal-full"], *logs, False)
        assert R.verdict_of(res)[0] != "NOT EXERCISED", res["premises"]
        # the old form, for contrast: an 8.2 FAIL line is a FAIL of the case
        res = R.evaluate(R.BY_NAME["normal-full"], *logs, False,
                         diag82=(False, "8.2: the witness failed: %s" % err))
        assert R.verdict_of(res)[0] == "FAIL"
        # DiagWitness on a stand-in bus that raises: the error with its type
        saved = adapter_roles.pcanfd_report
        try:
            adapter_roles.pcanfd_report = lambda *a, **k: reader_death.RaisingBus(
                [], RuntimeError("A PCAN status 0x40000 BUSPASSIVE"))
            w = diag_cadence.DiagWitness(str(d / "w.txt")).start()
            w._t.join(2.0)
            w.stop()
            # the reviewer's PCAN item 2 (2026-11-20): the PCAN opened with bus
            # states reported; a state row is not logged and an overrun row
            # ends the reader with MissedFrames (canbench.reader_guard since
            # 2026-11-23; LostFrames before): NOT EXERCISED, never scored
            Rw = reader_death.report_rows()
            adapter_roles.pcanfd_report = lambda *a, **k: reader_death.report_bus(
                [Rw["passive"], Rw["ack"], Rw["overrun"]], delay=0.05)
            w2 = diag_cadence.DiagWitness(str(d / "w2.txt")).start()
            w2._t.join(2.0)
            w2.stop()
            # 2026-11-23, the reviewer's reader_guard ruling: a bus-error row
            # is not logged, whatever its id (reader_guard.screen keeps bus
            # errors as rows; the witness drops them, as its own loop did):
            # an error frame with a BMS id, a bus error off CanbenchPcanBus
            ef = can.Message(arbitration_id=0x420, is_error_frame=True,
                             is_extended_id=False, data=bytes(8))
            adapter_roles.pcanfd_report = lambda *a, **k: reader_death.RaisingBus(
                [ef], RuntimeError("A PCAN status 0x40000 BUSPASSIVE"))
            w4 = diag_cadence.DiagWitness(str(d / "w4.txt")).start()
            w4._t.join(2.0)
            w4.stop()
            # ... and drain=False: the witness stops at the first read after
            # stop, frames still queued then left unread (it never drained)
            many = reader_death.report_bus([Rw["frame"]] * 3000, delay=0.002)
            adapter_roles.pcanfd_report = lambda *a, **k: many
            w3 = diag_cadence.DiagWitness(str(d / "w3.txt")).start()
            time.sleep(0.1)
            t_stop = time.monotonic()
            w3.stop()
            took = time.monotonic() - t_stop
        finally:
            adapter_roles.pcanfd_report = saved
        assert w.error == err, w.error
        assert w2.error and w2.error.startswith("MissedFrames:") and w2.n == 0, (w2.error, w2.n)
        assert "reports frames lost" in w2.error, w2.error
        d82, void2 = R.witness_outcome(w2, score)
        assert d82 is None and "MissedFrames" in void2 and "lost frames" in void2, void2
        assert w4.n == 0 and w4.error and "BUSPASSIVE" in w4.error, (w4.n, w4.error)
        assert took < 1.5 and w3.error is None and w3.n > 0 and len(many.left) > 2000, \
            (took, w3.error, w3.n, len(many.left))


def _start_rows(fills, state12, vmax=8.19):
    """A start as a trace has it: 0x430 with `vmax` at each of `fills` (ms),
    then a real voltage; the charger's status page every 100 ms, in state 12
    from `state12` on; bcm_mainc_stat 11."""
    import protocol as P
    # charger_sim's own page 0, with the state in B5
    page = {s: bytes.fromhex("00bf301e80%02x0000" % s) for s in (1, 12)}
    assert [P.decode(P.BEL, 0x18FFD4C0, page[s])["BELINV_state"]
            for s in (1, 12)] == [1, 12]
    cell = {v: P.encode(P.EPRI, 0x430, {"bcm_cell_vmax": v})
            for v in (vmax, 3.36)}
    rows = [("C", t, 0x18FFD4C0, page[12 if t >= state12 else 1])
            for t in range(0, 3000, 100)]
    rows += [("V", t, 0x430, cell[vmax]) for t in fills]
    rows += [("V", t, 0x430, cell[3.36]) for t in (2500, 2550)]
    rows.append(("V", 5, 0x440, P.encode(P.EPRI, 0x440,
                                         {"bcm_mainc_stat": 11})))
    return sorted(rows, key=lambda r: r[1])


def test_fill_premise():
    """The simulated truck's start (the charge-interposer reviewer,
    2026-12-29): a bcm_cell_vmax fill frame with the charger's newest state 12
    makes the case NOT EXERCISED, at any wake of the BMS; so does a trace with
    no fill frame. run_one reads it from the trace before the L1 replay
    removes it."""
    import inspect
    from pathlib import Path
    import scratch_dir
    ok, why = R.fill_overlap(_start_rows([110, 160], 1000))
    assert ok and why.startswith("2 bcm_cell_vmax fill frames, none"), why
    ok, why = R.fill_overlap(_start_rows([110, 160], 100))
    assert not ok and "2 of 2" in why and "at 110 ms" in why \
        and "bcm_mainc_stat 11" in why, why
    # one of the two, as at the 9 starts of emulated_sc_56d86adb
    ok, why = R.fill_overlap(_start_rows([190, 240], 200))
    assert not ok and "1 of 2" in why, why
    # a later wake counts too, and the charger's newest state decides
    ok, why = R.fill_overlap(_start_rows([110, 160, 2210], 1000))
    assert not ok and "1 of 3" in why and "at 2210 ms" in why, why
    off = [r for r in _start_rows([110, 160, 2210], 1000) if r[1] < 2100]
    off += [("C", 2150) + _start_rows([], 9999)[0][2:]] + [
        r for r in _start_rows([110, 160, 2210], 1000)
        if r[1] >= 2100 and r[0] == "V"]
    assert R.fill_overlap(off)[0], R.fill_overlap(off)
    # nothing to judge it on
    ok, why = R.fill_overlap(_start_rows([], 1000))
    assert not ok and "no bcm_cell_vmax fill value" in why, why
    assert R.fill_overlap(None) is None
    src = inspect.getsource(R.run_one)
    assert "misfits=misfits, fill=fill, closing" in src, "run_one does not pass it on"
    assert 0 < src.find("fill = fill_overlap(trace_rows(trace_path))") \
        < src.find("l1 = check_flight_core(trace_path"), "read after the replay"
    with scratch_dir.run("forced-order-fill") as d:
        d = Path(d)
        tr = d / "x.l1.trace"
        assert R.trace_rows(tr) is None
        rows = _start_rows([190, 240], 200)
        tr.write_text("K x 1\nT 0\n" + "".join(
            "%s %d %X %d %s\n" % (s, t, i, i > 0x7FF, b.hex())
            for s, t, i, b in rows))
        assert list(R.trace_rows(tr)) == rows
        logs = [d / "v.log", d / "c.log", d / "i.log"]
        for p in logs:
            p.write_text("")
        for fill, void in ((R.fill_overlap(rows), True), ((True, "x"), False),
                           (None, False)):
            res = R.evaluate(R.BY_NAME["normal-full"], *logs, False, fill=fill)
            v, why = R.verdict_of(res)
            assert (v == "NOT EXERCISED") == void, (v, why)
            assert not void or "the BMS's wake" in why, why


def _wake_rows(t0, closed, cmd, drop=None):
    """One wake of the BMS as a trace has it: 0x410 and 0x440 every 50 ms from
    `t0` (ms) for 12 s, bcm_mainc_stat 0 and from t0 + `closed` on 12 (None:
    never), the VCM's CHARGER with the flow bit on at t0 + `cmd`, sent 3 times,
    and its flow drop at t0 + `drop`."""
    import protocol as P
    main = {s: P.encode(P.EPRI, 0x440, {"bcm_mainc_stat": s}) for s in (0, 12)}
    rows = []
    for t in range(0, 12000, 50):
        rows.append(("V", t0 + t, 0x410, bytes(8)))
        shut = closed is not None and t >= closed
        rows.append(("V", t0 + t, 0x440, main[12 if shut else 0]))
    rows += [("V", t0 + cmd + 100 * k, 0x18EFC000,
              bytes(P.enc_master(1, P.MODE_CHARGER))) for k in range(3)]
    if drop is not None:
        rows.append(("V", t0 + drop, 0x18EFC000,
                     bytes(P.enc_master(0, P.MODE_CHARGER))))
    return sorted(rows, key=lambda r: r[1])


def test_contactor_premise():
    """The charge-interposer reviewer, 2026-12-31: at each start the BMS's
    contactors close before the VCM's first command with the flow bit on, or
    the case is NOT EXERCISED. A later start is judged on its own wake."""
    import inspect
    from pathlib import Path
    import scratch_dir
    good = _wake_rows(70, 6100, 9110, drop=11000)
    ok, why = R.start_contactors(good)
    assert ok and why.startswith("1 start,") and "closed at 6.10 s, the " \
        "command at 9.11 s" in why, why
    # the models until 2026.12.29 after a replug: 2 s after the handle
    ok, why = R.start_contactors(good + _wake_rows(60000, 6100, 2000))
    assert not ok and why.startswith("2 starts") and \
        "NOT closed (bcm_mainc_stat 0) at the command at 2.00 s" in why, why
    ok, why = R.start_contactors(good + _wake_rows(60000, 6100, 9100))
    assert ok and why.count("closed at 6.10 s") == 2 and "9.10 s" in why, why
    # they never close at the second wake: the first wake's 12 does not count,
    # even with no 0x440 before the command
    late = _wake_rows(60000, None, 9100)
    assert not R.start_contactors(good + late)[0]
    ok, why = R.start_contactors(good + [r for r in late if r[2] != 0x440])
    assert not ok and "bcm_mainc_stat None" in why, why
    assert not R.start_contactors(_wake_rows(0, 6100, 6000))[0]
    # the flow bit off starts nothing, and a repeat of the command is no start
    ok, why = R.start_contactors([r for r in good if r[2] != 0x18EFC000
                                  or r[3][1] == 0])
    assert not ok and "no command with the flow bit on" in why, why
    # a trace with 0x440 but no 0x410 is judged, not an error
    assert R.start_contactors([r for r in good if r[2] != 0x410])[0]
    assert R.start_contactors(None) is None
    src = inspect.getsource(R.run_one)
    assert "fill=fill, closing=closing)" in src, "run_one does not pass it on"
    assert 0 < src.find("closing = start_contactors(trace_rows(trace_path))") \
        < src.find("l1 = check_flight_core(trace_path"), "read after the replay"
    with scratch_dir.run("forced-order-contactors") as d:
        logs = [Path(d) / n for n in ("v.log", "c.log", "i.log")]
        for p in logs:
            p.write_text("")
        for closing, void in ((R.start_contactors(_wake_rows(0, None, 9100)),
                               True), ((True, "x"), False), (None, False)):
            res = R.evaluate(R.BY_NAME["normal-full"], *logs, False,
                             closing=closing)
            v, why = R.verdict_of(res)
            assert (v == "NOT EXERCISED") == void, (v, why)
            assert not void or "the contactors: 1 start" in why, why


TESTS = [test_forced_order_premise, test_kvaser_premise, test_witness_premise,
         test_fill_premise, test_contactor_premise]


# ---- can-fail -------------------------------------------------------------
def _premise_always(order, first, min_gap_s):
    return (True, "held")


def _premise_no_gap(order, first, min_gap_s):
    return _ORIG_PREMISE(order, first, 0.0)


def _verdict_no_premises(res):
    return ("PASS" if all(r[0] for r in res["results"]) else "FAIL", "")


def _third_premise():
    import copy
    scs = copy.deepcopy(_ORIG_SCEN)
    s = next(x for x in scs if x.name == "fault-during-override")
    s.expect = [R.forced_order("trip")] + list(s.expect)
    return scs


_ORIG_PREMISE = R._forced_order
_ORIG_VERDICT = R.verdict_of
_ORIG_SCEN = R.SCENARIOS
_ORIG_KV = R.kvaser_void
_ORIG_WO = R.witness_outcome
_ORIG_EVAL = R.evaluate
_ORIG_FILL = R.fill_overlap
_ORIG_FILL_V = R.FILL_VMAX_V
_ORIG_CLOSING = R.start_contactors
_ORIG_CLOSED = R.MAINC_CLOSED
_ORIG_GAP = R.BMS_WAKE_GAP_MS


def _closing_first_start(rows):
    """start_contactors over the first 20 s alone."""
    return (None if rows is None
            else _ORIG_CLOSING([r for r in rows if r[1] < 20000]))


def _closing_none_ok(rows):
    """start_contactors that takes a trace with no start."""
    got = _ORIG_CLOSING(rows)
    return (True, got[1]) if got and "no command" in got[1] else got


def _fill_first_wake(rows):
    """fill_overlap over the first 2 s alone."""
    return None if rows is None else _ORIG_FILL(r for r in rows if r[1] < 2000)


def _fill_none_ok(rows):
    """fill_overlap that takes a trace with no fill frame."""
    got = _ORIG_FILL(rows)
    return (True, "none") if got and "sent no" in got[1] else got


def _outcome_as_before(witness, score):
    """witness_outcome as it was before 2026-11-19: a dead witness an 8.2 FAIL."""
    if witness is None:
        return None, None
    if witness.error:
        return (False, "8.2: the witness failed: %s" % witness.error), None
    return score(), None


def _outcome_scores_dead(witness, score):
    """A dead witness's rows scored as well as voided."""
    d82, void = _ORIG_WO(witness, score)
    return (score() if witness is not None else d82), void


def _blind_witness():
    """DiagWitness that never stops on frames lost: reader_guard's screen
    marks a missed-frames row instead of raising (until 2026-11-23 this
    mutant blinded the witness's own adapter_roles.missed)."""
    class Blind(_ORIG_DW):
        def _run(self):
            self.rg.read_loop(self.bus, self.rec, self._stop, self._row,
                              read_s=0.2, on_missed="mark", drain=False)
    return Blind


def _unguarded_witness():
    """DiagWitness whose loop keeps no raise: screened, but a recv that
    raises ends the thread unrecorded (its hand copy kept it from
    2026-11-19; reader_guard's loop since 2026-11-23)."""
    class Unguarded(_ORIG_DW):
        def _run(self):
            while not self._stop.is_set():
                m = self.rg.screen(self.bus, self.bus.recv(0.2), self.rec)
                if m is not None:
                    self._row(m)
    return Unguarded


def _draining_witness():
    """DiagWitness that drains after stop (reader_guard's default), not
    drain=False (the reviewer's reader_guard ruling, 2026-11-23)."""
    class Draining(_ORIG_DW):
        def _run(self):
            self.rg.read_loop(self.bus, self.rec, self._stop, self._row,
                              read_s=0.2, drain=True)
    return Draining


def _logs_bus_errors():
    """DiagWitness that logs a bus-error row screen keeps (its own loop
    dropped every error frame)."""
    import types

    class Logs(_ORIG_DW):
        def _row(self, m):
            m = types.SimpleNamespace(is_error_frame=False, arbitration_id=m.arbitration_id,
                                      is_extended_id=m.is_extended_id,
                                      timestamp=m.timestamp, data=m.data)
            _ORIG_DW._row(self, m)
    return Logs


import diag_cadence as _DC                                  # noqa: E402
_ORIG_DW = _DC.DiagWitness


MUTANTS = {
    "test_forced_order_premise": [
        ("_forced_order", lambda: _premise_always, "the premise always held"),
        ("_forced_order", lambda: _premise_no_gap, "the order alone, no 150 ms gap"),
        ("verdict_of", lambda: _verdict_no_premises,
         "a premise that did not hold ignored by the verdict"),
        ("SCENARIOS", _third_premise, "fault-during-override given a premise")],
    "test_kvaser_premise": [
        ("kvaser_void", lambda: (lambda text: None), "the Kvaser's VOID line never read"),
        ("kvaser_void", lambda: (lambda text: _ORIG_KV(text) if text and "stall" in text
                                 else None), "a link VOID not read"),
        ("verdict_of", lambda: _verdict_no_premises,
         "a Kvaser premise ignored by the verdict")],
    "test_witness_premise": [
        ("witness_outcome", lambda: _outcome_as_before,
         "a dead witness an 8.2 FAIL, as before 2026-11-19"),
        ("witness_outcome", lambda: _outcome_scores_dead,
         "a dead witness's rows scored"),
        ("evaluate", lambda: (lambda *a, **k: _ORIG_EVAL(*a, **dict(k, witness_void=None))),
         "the witness premise dropped by evaluate"),
        ("verdict_of", lambda: _verdict_no_premises,
         "a witness premise ignored by the verdict"),
        ("D:DiagWitness", _blind_witness,
         "the diag witness blind to an overrun row (PCAN item 2)"),
        # 2026-11-23, the reviewer's reader_guard ruling
        ("D:DiagWitness", _unguarded_witness,
         "the diag witness's recv unguarded (a raise not kept)"),
        ("D:DiagWitness", _draining_witness,
         "the diag witness drains after stop (drain=False not passed)"),
        ("D:DiagWitness", _logs_bus_errors,
         "the diag witness logs a bus-error row reader_guard.screen keeps")],
    "test_fill_premise": [
        ("fill_overlap", lambda: (lambda rows: None if rows is None
                                  else (True, "2 bcm_cell_vmax fill frames, none")),
         "the BMS's wake never judged"),
        ("fill_overlap", lambda: _fill_first_wake,
         "only the BMS's first wake judged"),
        ("fill_overlap", lambda: _fill_none_ok,
         "a trace with no fill frame accepted"),
        ("FILL_VMAX_V", lambda: 9.0, "the fill value not recognised"),
        ("evaluate", lambda: (lambda *a, **k: _ORIG_EVAL(*a, **dict(k, fill=None))),
         "the wake's premise dropped by evaluate"),
        ("verdict_of", lambda: _verdict_no_premises,
         "the wake's premise ignored by the verdict")],
    "test_contactor_premise": [
        ("start_contactors", lambda: (lambda rows: None if rows is None
                                      else (True, _ORIG_CLOSING(rows)[1])),
         "the contactors never judged"),
        ("start_contactors", lambda: _closing_first_start,
         "only the first start judged"),
        ("start_contactors", lambda: _closing_none_ok,
         "a trace with no start accepted"),
        ("MAINC_CLOSED", lambda: (0, 11, 12), "open contactors taken as closed"),
        ("BMS_WAKE_GAP_MS", lambda: 10**9,
         "the last wake's closed contactors counted at the next"),
        ("evaluate", lambda: (lambda *a, **k: _ORIG_EVAL(*a, **dict(k, closing=None))),
         "the contactors' premise dropped by evaluate"),
        ("verdict_of", lambda: _verdict_no_premises,
         "the contactors' premise ignored by the verdict")],
}


def main():
    can_fail = "--can-fail" in sys.argv[1:]
    bad = n = 0
    for t in TESTS:
        if not can_fail:
            n += 1
            try:
                t()
                print("ok    %s" % t.__name__)
            except Exception:
                bad += 1
                print("FAIL  %s\n%s" % (t.__name__, traceback.format_exc()[-900:]))
            continue
        for name, make, what in MUTANTS[t.__name__]:
            n += 1
            if name.startswith("D:"):
                setattr(_DC, name[2:], make())         # a diag_cadence name
            else:
                setattr(R, name, make())
            try:
                t()
                bad += 1
                print("FAIL  %s survived: %s" % (t.__name__, what))
            except Exception as e:
                print("ok    %s caught: %s (%s: %s)" % (
                    t.__name__, what, type(e).__name__, str(e)[:100]))
            finally:
                R._forced_order = _ORIG_PREMISE
                R.verdict_of = _ORIG_VERDICT
                R.SCENARIOS = _ORIG_SCEN
                R.kvaser_void = _ORIG_KV
                R.witness_outcome = _ORIG_WO
                R.evaluate = _ORIG_EVAL
                R.fill_overlap = _ORIG_FILL
                R.FILL_VMAX_V = _ORIG_FILL_V
                R.start_contactors = _ORIG_CLOSING
                R.MAINC_CLOSED = _ORIG_CLOSED
                R.BMS_WAKE_GAP_MS = _ORIG_GAP
                _DC.DiagWitness = _ORIG_DW
    print("\n%d of %d %s" % (n - bad, n, "mutants caught" if can_fail else "passed"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
