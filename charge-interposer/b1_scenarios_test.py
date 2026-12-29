"""Spec 3, the arm delay against the VCU's start-up transient: the judges
of run_scenario.py's five b1- scenarios (the user's Q4 ruling, 2026-12-08:
B1 runs only in the scenarios that ask for it; the charge-interposer
reviewer's five cases, 2026-12-08).

    python3.13 -B charge-interposer/b1_scenarios_test.py [--can-fail]

The tests:
  - the five scenarios as the reviewer set them (B1 off in the control; the
    holds 63, 71.9, 116, 116 s; the evap flag and SoC; each one's outcome),
    and the bench suite runs all five in m-sims and b1-transient-accepted
    and b1-transient-overridden also on the board (the reviewer's answers 1
    and 2, 2026-12-08);
  - arm_delay("none"), ("terminated") and ("override") on vehicle logs made
    here (0x7F4 and 0x7F6 frames and the VCU's lines, as vehicle_sim writes
    them), each passing case beside the cases that must fail: a core that
    acts in the delay, early or late at its end, re-arms before the VCU's
    CHARGER or late, re-arms on a flow drop, moves `modified`, or a run too
    short to show the wait;
  - the b1_transient premise, and through evaluate() a premise not held
    makes the case NOT EXERCISED.

--can-fail runs the tests against mutants (the windows widened, the run
length not required, the hold tolerance widened, `modified` not read, the
flow drop not read, the premise always held, a scenario's evap start
changed, b1-long-transient's hold back at 72 s, a b1- case added to or left
out of the board list) and requires each to fail; exit 0 only if every
mutant is caught.
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import bench_suite as B                                   # noqa: E402
import run_scenario as R                                  # noqa: E402
import vehicle_sim as VS                                  # noqa: E402

B1 = ("b1-no-transient", "b1-normal-transient", "b1-long-transient",
      "b1-transient-accepted", "b1-transient-overridden")
CODE = {"PASSTHROUGH": 0, "MONITOR": 1, "OVERRIDE": 2, "TERMINATED": 4}


# ---- vehicle logs, as vehicle_sim writes them -------------------------------

def _f7f4(t, state, in_state):
    body = bytes([5, 0, CODE[state], 0, 0x5F, 0xFF]) + \
        int(in_state).to_bytes(2, "little")
    return (t, "diagframe t=%.1f id=0x7F4 data=%s" % (t, body.hex()))


def _f7f6(t, mod):
    body = int(mod).to_bytes(4, "little") + bytes(4)
    return (t, "diagframe t=%.1f id=0x7F6 data=%s" % (t, body.hex()))


def veh(changes, end, lp=None, back=None, drop_at=None, mod_at=None,
        first_in_state=0):
    """A vehicle log: `changes` [(t, state)] from the first MONITOR on,
    each a state-change frame read 0 s in the state, then one 0x7F4 and one
    0x7F6 every 5 s to `end`; B1's Low Power `lp` (t, hold) and its return
    `back`; a flow drop at `drop_at`; `modified` 0, or 7 from `mod_at`."""
    rows = []
    for i, (t, st) in enumerate(changes):
        rows.append(_f7f4(t, st, first_in_state if i == 0 else 0))
    for k in range(1, int(end // 5) + 1):
        t = 5.0 * k + 0.4
        if t > end:
            break
        cur = [(c, s) for c, s in changes if c <= t]
        if not cur:
            continue
        c, s = cur[-1]
        rows.append(_f7f4(t, s, int(t - c)))
        rows.append(_f7f6(t, 7 if mod_at is not None and t >= mod_at else 0))
    if lp is not None:
        rows.append((lp[0], "VCM: start-up transient, CHARGER_LOW_POWER at "
                            "t=%.2fs for %.1f s" % lp))
    if drop_at is not None:
        rows.append((drop_at, "VCM: dropping energy flow, mode left at "
                              "CHARGER_LOW_POWER (charger left state 12)"))
    if back is not None:
        rows.append((back, "VCM: start-up transient over, CHARGER at "
                           "t=%.2fs" % back))
    rows.sort(key=lambda r: r[0])
    return "".join("12:00:00 veh %s\n" % line for _t, line in rows)


def judge(text, outcome):
    return R._arm_delay(text, R.parse_diag_frames(text), outcome)


def expect(ok, text, outcome, case):
    got, why = judge(text, outcome)
    assert got == ok, "%s: %s -> %s, want %s (%s)" % (outcome, case, got, ok,
                                                      why)


# ---- tests -------------------------------------------------------------------

def test_scenarios():
    """The five cases as the reviewer set them, and where they run."""
    exp = {s.name: s for s in R.SCENARIOS}
    for n in B1:
        assert n in exp, n
    want = {  # name: (hold, evap, outcome)
        "b1-no-transient": (None, False, "none"),
        "b1-normal-transient": (63.0, False, "none"),
        # 71.9 s: the return about 74.9 s after established, about 0.1 s
        # before the delay's end (the reviewer's answer 1, 2026-12-08)
        "b1-long-transient": (71.9, True, "none"),
        "b1-transient-accepted": (116.0, False, "terminated"),
        "b1-transient-overridden": (116.0, True, "override"),
    }
    for n, (hold, evap, outcome) in want.items():
        sc = exp[n]
        v = sc.vehicle
        assert ("b1_transient", hold) in sc.expect, (n, sc.expect)
        assert ("arm_delay", outcome) in sc.expect, (n, sc.expect)
        assert ("--startup-transient" in v) == (hold is not None), (n, v)
        if hold is not None:
            assert float(v[v.index("--transient-hold-s") + 1]) == hold, (n, v)
        assert ("--evap" in v) == evap, (n, v)
        soc = float(v[v.index("--soc") + 1])
        # spec 3: the core's gate is 78 %; the VCU's own cutoff comes at
        # 80 % (it would replace the transient)
        assert (78.0 <= soc < 80.0) if evap else soc < 78.0, (n, soc)
        assert "--stop-on-done" not in v and "--max-sim-s" in v, (n, v)
        assert not sc.interposer, (n, sc.interposer)
        # the run goes on past the last event the judge times
        end = float(v[v.index("--max-sim-s") + 1])
        last = (R.ARM_DELAY_S + R.ARM_LATE_S if hold is None or
                outcome == "override" else max(R.ARM_DELAY_S, hold + 3.1)
                + (R.REARM_MAX_S if outcome == "terminated" else 0.0))
        # vehicle_sim's clock runs SESSION_START_S before the VCM's CHARGER
        # (2026-12-29); the charge is established about 0.2 s after that
        last += VS.SESSION_START_S + 0.2
        assert end >= last + R.B1_AFTER_S, (n, end, last)
    assert ("intp_event", r"LOW_POWER overridden") in \
        exp["b1-transient-overridden"].expect
    assert list(B.B1_SCENARIOS) == list(B1)
    # all five in m-sims; on the board, the two that show the board's own
    # 75 s decision (the reviewer's answer 2, 2026-12-08)
    on_board = ("b1-transient-accepted", "b1-transient-overridden")
    for n in B1:
        assert B.SIM_SCENARIOS.count(n) == 1, n
        assert B.BOARD_SCENARIOS.count(n) == (1 if n in on_board else 0), n
    assert list(B.SIM_SCENARIOS[-5:]) == list(B1), B.SIM_SCENARIOS[-5:]


def test_arm_delay_none():
    """The core waits: MONITOR throughout, `modified` still, the run past
    the delay's end and the VCU's return."""
    base = dict(lp=(3.1, 63.0), back=66.1)
    expect(True, veh([(0.1, "MONITOR")], 100.0, **base), "none", "waits")
    expect(True, veh([(0.1, "MONITOR")], 100.0), "none", "no transient")
    expect(False, veh([(0.1, "MONITOR"), (70.0, "OVERRIDE")], 100.0, **base),
           "none", "overrides in the delay")
    expect(False, veh([(0.1, "MONITOR"), (74.9, "TERMINATED")], 100.0,
                      **base), "none", "accepts 0.1 s before the end")
    expect(False, veh([(0.1, "MONITOR")], 78.0, **base), "none",
           "the run ends 2.9 s after the delay's end")
    expect(False, veh([(0.1, "MONITOR")], 100.0, lp=(3.1, 90.0), back=93.1),
           "none", "the run ends 2 s after the return")
    expect(False, veh([(0.1, "MONITOR")], 100.0, mod_at=30.0, **base),
           "none", "modified moves")
    expect(False, veh([(0.1, "MONITOR")], 100.0, first_in_state=3, **base),
           "none", "established not known to the second")


def test_arm_delay_terminated():
    """At 75 s the core accepts a transient still held, then re-arms at
    the VCU's CHARGER with the flow bit on."""
    lp = (3.1, 116.0)

    def run(t_term, t_mon, back=119.1, end=140.0, t_pt=None, **kw):
        ch = [(0.1, "MONITOR"), (t_term, "TERMINATED")]
        if t_pt is not None:
            ch.append((t_pt, "PASSTHROUGH"))
        if t_mon is not None:
            ch.append((t_mon, "MONITOR"))
        return veh(ch, end, lp=lp, back=back, **kw)
    expect(True, run(75.3, 119.4), "terminated", "accepts at 75 s")
    # spec 6.1: re-armable (PASSTHROUGH) on the CHARGER, armed on the
    # observed charge (run b1-transient-accepted, 2026-12-08: both at 119.1)
    expect(True, run(75.3, 119.2, t_pt=119.1), "terminated",
           "PASSTHROUGH then MONITOR at the return")
    expect(False, run(75.3, 119.4, t_pt=100.0), "terminated",
           "PASSTHROUGH before the VCU's CHARGER")
    expect(False, run(75.3, None, t_pt=119.1), "terminated",
           "PASSTHROUGH at the return, never MONITOR")
    expect(False, run(74.7, 119.4), "terminated", "0.5 s early")
    expect(False, run(77.0, 119.4), "terminated", "1.8 s late")
    expect(False, run(75.3, 118.5), "terminated",
           "re-arms before the VCU's CHARGER")
    expect(False, run(75.3, 125.0), "terminated", "re-arms 5.9 s late")
    expect(False, run(75.3, None), "terminated", "never re-arms")
    expect(False, run(75.3, 119.4, drop_at=110.0), "terminated",
           "re-arms after a flow drop")
    expect(False, run(75.3, 119.4, end=122.0), "terminated",
           "the run ends 2.6 s after the re-arm")
    expect(False, run(75.3, 119.4, mod_at=100.0), "terminated",
           "modified moves")
    expect(False, veh([(0.1, "MONITOR"), (75.3, "OVERRIDE")], 140.0, lp=lp,
                      back=119.1), "terminated", "overrides instead")
    expect(False, veh([(0.1, "MONITOR"), (75.3, "TERMINATED"),
                       (119.4, "MONITOR"), (130.0, "OVERRIDE")], 140.0,
                      lp=lp, back=119.1), "terminated",
           "leaves MONITOR after the re-arm")
    expect(False, veh([(0.1, "MONITOR"), (75.3, "TERMINATED"),
                       (78.0, "MONITOR")], 140.0, lp=(3.1, 72.0), back=75.1),
           "terminated", "TERMINATED after the transient ended")


def test_arm_delay_override():
    """At 75 s the core overrides a transient still held, and not before."""
    lp = (3.1, 116.0)
    run = (lambda t, **kw: veh([(0.1, "MONITOR"), (t, "OVERRIDE")], 100.0,
                               lp=lp, back=None, **kw))
    expect(True, run(75.2), "override", "overrides at 75 s")
    expect(False, run(74.6), "override", "0.5 s early")
    expect(False, run(40.0), "override", "inside the delay")
    expect(False, run(77.0), "override", "1.8 s late")
    expect(False, run(75.2, mod_at=50.0), "override",
           "modified moves before it")
    expect(False, veh([(0.1, "MONITOR"), (75.2, "TERMINATED")], 100.0, lp=lp),
           "override", "accepts instead")
    expect(False, veh([(0.1, "MONITOR")], 100.0, lp=lp), "override",
           "never overrides")


def test_transient_premise():
    """The b1_transient premise, and evaluate() turning it into NOT
    EXERCISED."""
    from pathlib import Path
    import scratch_dir

    def prem(text, hold):
        return R._b1_transient(text, R.parse_diag_frames(text), hold)[0]
    mon = [(0.1, "MONITOR")]
    assert prem(veh(mon, 100.0, lp=(3.1, 63.0), back=66.15), 63.0)
    assert not prem(veh(mon, 100.0, lp=(3.1, 63.0), back=66.3), 63.0)
    assert not prem(veh(mon, 100.0, lp=(3.1, 63.0), back=70.0), 63.0)
    assert not prem(veh(mon, 100.0), 63.0)
    assert prem(veh(mon, 100.0, lp=(3.1, 116.0)), 116.0)    # past the end
    assert not prem(veh(mon, 140.0, lp=(3.1, 116.0)), 116.0)
    assert prem(veh(mon, 100.0), None)
    assert not prem(veh(mon, 100.0, lp=(3.1, 63.0), back=66.1), None)
    with scratch_dir.run("b1-scenarios-test") as d:
        d = Path(d)
        logs = [d / "v.log", d / "c.log", d / "i.log"]
        for p in logs[1:]:
            p.write_text("")
        sc = R.BY_NAME["b1-normal-transient"]
        logs[0].write_text(veh(mon, 100.0))            # B1 did not run
        res = R.evaluate(sc, *logs, False)
        v, why = R.verdict_of(res)
        assert v == "NOT EXERCISED" and "start-up transient" in why, (v, why)
        logs[0].write_text(veh(mon, 100.0, lp=(3.1, 63.0), back=66.1))
        res = R.evaluate(sc, *logs, False)
        assert R.verdict_of(res)[0] != "NOT EXERCISED", res["premises"]
        arm = [r for r in res["results"] if "arm delay" in r[1]]
        assert len(arm) == 1 and arm[0][0], arm


TESTS = [test_scenarios, test_arm_delay_none, test_arm_delay_terminated,
         test_arm_delay_override, test_transient_premise]


# ---- can-fail ------------------------------------------------------------------

_ORIG = {k: getattr(R, k) for k in (
    "ARM_EARLY_S", "ARM_LATE_S", "REARM_MAX_S", "B1_AFTER_S",
    "B1_HOLD_TOL_S", "_arm_delay", "_b1_lines", "_b1_transient",
    "SCENARIOS", "BY_NAME")}
_ORIG_B = {k: list(getattr(B, k)) for k in (
    "BOARD_SCENARIOS", "SIM_SCENARIOS")}
_ORIG_START_S = VS.SESSION_START_S


def _mods_unread():
    orig = _ORIG["_arm_delay"]

    def f(veh_text, diag, outcome):
        return orig(veh_text, [(t, i, bytes(8) if i == 0x7F6 else b)
                               for t, i, b in diag], outcome)
    return f


def _passthrough_unread():
    orig = _ORIG["_arm_delay"]

    def f(veh_text, diag, outcome):
        return orig(veh_text, [(t, i, b[:2] + bytes([4]) + b[3:]
                                if i == 0x7F4 and b[2] == 0 else b)
                               for t, i, b in diag], outcome)
    return f


def _drop_unread():
    orig = _ORIG["_b1_lines"]
    return lambda veh_text: orig(veh_text)[:3] + (False,)


def _overridden_without_evap():
    import copy
    scs = []
    for s in _ORIG["SCENARIOS"]:
        if s.name == "b1-transient-overridden":
            s = copy.copy(s)
            s.vehicle = [a for a in s.vehicle if a != "--evap"]
        scs.append(s)
    return scs


def _long_hold_72():
    import copy
    scs = []
    for s in _ORIG["SCENARIOS"]:
        if s.name == "b1-long-transient":
            s = copy.copy(s)
            v = list(s.vehicle)
            v[v.index("--transient-hold-s") + 1] = "72"
            s.vehicle = v
            s.expect = [("b1_transient", 72.0) if e[0] == "b1_transient"
                        else e for e in s.expect]
        scs.append(s)
    return scs


def _set_scenarios(scs):
    R.SCENARIOS = scs
    R.BY_NAME = {s.name: s for s in scs}


MUTANTS = {
    "test_scenarios": [
        (lambda: _set_scenarios(_overridden_without_evap()),
         "b1-transient-overridden started without the evap flag"),
        (lambda: setattr(R, "B1_AFTER_S", 40.0),
         "a run length the scenarios do not give (B1_AFTER_S 40)"),
        (lambda: setattr(VS, "SESSION_START_S", 30.0),
         "a session start the run lengths do not leave room for (30 s)"),
        (lambda: _set_scenarios(_long_hold_72()),
         "b1-long-transient held 72 s (a margin of about 0.02 s)"),
        (lambda: setattr(B, "BOARD_SCENARIOS", _ORIG_B["BOARD_SCENARIOS"]
                         + ["b1-long-transient"]),
         "b1-long-transient on the board"),
        (lambda: setattr(B, "BOARD_SCENARIOS", [
            s for s in _ORIG_B["BOARD_SCENARIOS"]
            if s != "b1-transient-overridden"]),
         "b1-transient-overridden not on the board")],
    "test_arm_delay_none": [
        (lambda: setattr(R, "B1_AFTER_S", 0.0),
         "the run need not go past the delay's end (B1_AFTER_S 0)"),
        (lambda: setattr(R, "_arm_delay", _mods_unread()),
         "modified not read")],
    "test_arm_delay_terminated": [
        (lambda: setattr(R, "ARM_EARLY_S", 1.0),
         "0.5 s early accepted (ARM_EARLY_S 1.0)"),
        (lambda: setattr(R, "ARM_LATE_S", 3.0),
         "1.8 s late accepted (ARM_LATE_S 3.0)"),
        (lambda: setattr(R, "REARM_MAX_S", 10.0),
         "a re-arm 5.9 s late accepted (REARM_MAX_S 10)"),
        (lambda: setattr(R, "_b1_lines", _drop_unread()),
         "the flow drop not read"),
        (lambda: setattr(R, "_arm_delay", _passthrough_unread()),
         "a PASSTHROUGH before the VCU's CHARGER not read")],
    "test_arm_delay_override": [
        (lambda: setattr(R, "ARM_EARLY_S", 1.0),
         "0.5 s early accepted (ARM_EARLY_S 1.0)"),
        (lambda: setattr(R, "_arm_delay", _mods_unread()),
         "modified not read")],
    "test_transient_premise": [
        (lambda: setattr(R, "B1_HOLD_TOL_S", 5.0),
         "the hold +/- 5 s (B1_HOLD_TOL_S 5)"),
        (lambda: setattr(R, "_b1_transient",
                         lambda *a: (True, "always held")),
         "the premise always held")],
}


def main():
    can_fail = "--can-fail" in sys.argv[1:]
    bad = n = 0
    for t in TESTS:
        runs = [(None, None)] if not can_fail else MUTANTS[t.__name__]
        for make, what in runs:
            n += 1
            if make is not None:
                make()
            try:
                t()
                if make is None:
                    print("ok    %s" % t.__name__)
                else:
                    bad += 1
                    print("FAIL  %s survived: %s" % (t.__name__, what))
            except Exception as e:
                if make is None:
                    bad += 1
                    print("FAIL  %s\n%s" % (t.__name__,
                                           traceback.format_exc()[-1200:]))
                else:
                    print("ok    %s caught: %s (%s: %s)" % (
                        t.__name__, what, type(e).__name__, str(e)[:100]))
            finally:
                for k, v in _ORIG.items():
                    setattr(R, k, v)
                for k, v in _ORIG_B.items():
                    setattr(B, k, list(v))
                VS.SESSION_START_S = _ORIG_START_S
    print("\n%d of %d %s" % (n - bad, n, "mutants caught" if can_fail
                                         else "passed"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
