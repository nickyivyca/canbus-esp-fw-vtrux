#!/usr/bin/env python3
"""Tests hold_phases.py without its charge (tester, 2026-12-29): the judge at
its limit, the scenario's settings, the loop's frames and the 0x410's delay,
the load step at its time, and the cases run in children. hold_phases.py's own
run has the control that shows it can fail on the core.

    python3.13 -B charge-interposer/hold_phases_test.py [--can-fail]

--can-fail runs the tests against the mutants in MUTANTS; each must be caught.
"""

import contextlib
import io
import logging
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import hold_phases as H            # noqa: E402
import run_scenario as RS          # noqa: E402

logging.disable(logging.CRITICAL)
_ORIG = {k: getattr(H, k) for k in ("judge", "scenario_args", "one_case")}
_ORIG_L = {k: getattr(H.Loop, k) for k in ("step", "_to_core")}


def test_judge():
    """Clause 1's limit: one count over passes and is still reported, two
    counts fail, and only the frames inside the window count."""
    row = [(1.0, 0.5, 0.0), (2.0, -0.1, 0.0), (3.0, 0.025, 0.0),
           (4.0, 0.275, 0.25), (6.0, 0.5, 0.0)]
    got = H.judge(row, 2.0, 5.0)
    assert abs(got[0] - 0.025) < 1e-9 and got[1] == 0, got
    got = H.judge(row + [(4.5, 0.05, 0.0)], 2.0, 5.0)
    assert abs(got[0] - 0.05) < 1e-9 and got[1] == 1, got
    try:
        H.judge(row, 10.0, 11.0)
    except ValueError:
        pass
    else:
        raise AssertionError("a window with no 0x410 was judged")


def test_scenario_args():
    """The scenario's own pack and load, with no load step of its own."""
    v, c = H.scenario_args()
    sc = RS.BY_NAME[H.SCENARIO]
    want = {sc.vehicle[i][2:].replace("-", "_"): float(sc.vehicle[i + 1])
            for i, a in enumerate(sc.vehicle)
            if a in ("--soc", "--imbalance", "--outlier-cell", "--outlier-pct",
                     "--p12-w")}
    assert len(want) == 5 and v.evap, (want, v)
    assert all(getattr(v, k) == x for k, x in want.items()), (want, v)
    assert not v.aux_step, v.aux_step
    steps = [sc.vehicle[i + 1] for i, a in enumerate(sc.vehicle)
             if a == "--aux-step"]
    assert [s.split(":")[1] for s in steps] == [
        "%g" % H.LOW_W, "%g" % H.HIGH_W] and v.p12_w == H.HIGH_W, steps
    assert not c.unplug_after_hold_s, c


def test_loop():
    """The VCM's session starts SESSION_START_S after the BMS's first frame,
    the core arms on the loop's charge, the 0x410's age stays inside one
    period, and the control's delay adds to it."""
    lp = H.Loop()
    start = H.VS.SESSION_START_S
    lp.run(start - 0.1)
    assert lp.state() == "PASSTHROUGH" and not lp.sp, (lp.state(), lp.sp)
    lp.run(start + 8.0)
    assert abs(lp.session.at - lp.session.first - start) < 1e-5, (
        lp.session.first, lp.session.at)
    assert lp.state() == "MONITOR", lp.state()
    assert lp.truck.pack.current_a > 5.0, lp.truck.pack.current_a
    period = H.BMSM.FRAME_PERIOD_S
    ages = [a for t, a in lp.ages if t > start + 4.0]
    assert len(ages) > 8 and max(ages) <= period + 1e-3, ages
    lp.delay_410_s = 0.2
    t0 = lp.t
    lp.run(t0 + 3.0)
    ages = [a for t, a in lp.ages if t > t0 + 0.5]
    last = [f for _d, f in lp.late]
    assert ages and max(ages) <= period + 1e-3, ages   # as received
    assert last and all(lp.t - f.t <= 0.2 + 1e-3 for f in last), last


def test_load_step():
    """The load changes at its own time, not at the next frame's."""
    lp = H.Loop()
    lp.run(H.VS.SESSION_START_S + 3.0)
    assert abs(lp.truck.loads.p12_w - H.HIGH_W) < 1e-9
    at = lp.t + 0.0137
    lp.load = (at, H.LOW_W)
    while lp.load is not None:
        lp.step()
    assert abs(lp.t - at) < 1e-5, (lp.t, at)
    assert abs(lp.truck.loads.p12_w - H.LOW_W) < 1e-9, lp.truck.loads.p12_w


def test_children():
    """Each offset runs from the same state in a child, and the parent's
    charge does not move. A child that fails stops the check."""
    lp = H.Loop()
    lp.run(H.VS.SESSION_START_S + 2.0)
    t0 = lp.t
    H.one_case = lambda p, off, d: {
        "offset_ms": off * 1000.0, "t": p.t, "delay": d,
        "ran": (p.run(p.t + 0.05), p.t)[1]}
    try:
        rows = H.fork_cases(lp, [0.010, 0.005, 0.0], 0.1, 2)
        assert [r["offset_ms"] for r in rows] == [0.0, 5.0, 10.0], rows
        assert all(r["t"] == t0 and r["delay"] == 0.1 and r["ran"] > t0
                   for r in rows), rows
        assert lp.t == t0, (lp.t, t0)

        def bad(_p, _off, _d):
            raise RuntimeError("on purpose")
        H.one_case = bad
        try:
            H.fork_cases(lp, [0.0], 0.0, 1)
        except RuntimeError as e:
            assert "a case failed" in str(e), e
        else:
            raise AssertionError("a failed child was not reported")
    finally:
        H.one_case = _ORIG["one_case"]


def test_report():
    """The count and the worst case of each age."""
    rows = [dict(sweep=0, age_ms=10.0, over=0, excess_a=0.025, offset_ms=5.0,
                 to_page01_ms=100.0),
            dict(sweep=0, age_ms=11.0, over=3, excess_a=0.05, offset_ms=10.0,
                 to_page01_ms=95.0),
            dict(sweep=1, age_ms=40.0, over=0, excess_a=0.0, offset_ms=0.0,
                 to_page01_ms=7.0)]
    lines = []
    assert H.report(rows, lines.append) == 1
    assert len(lines) == 2 and "1 of 2 offsets over" in lines[0] \
        and "+0.050 A (offset 10 ms, 95 ms" in lines[0], lines
    assert "0 of 1 offsets over" in lines[1], lines


TESTS = [test_judge, test_scenario_args, test_loop, test_load_step,
         test_children, test_report]


# ---- can-fail ----------------------------------------------------------------

def _judge_two_counts(ibat, since, until):
    ex = [a - cm for t, a, cm in ibat if since <= t <= until]
    return max(ex), sum(e > 0.05 + 1e-6 for e in ex)


def _judge_no_window(ibat, _since, _until):
    return _ORIG["judge"](ibat, 0.0, 1e9)


def _keeps_steps():
    sc = RS.BY_NAME[H.SCENARIO]
    return (H.VS.parse_args(list(sc.vehicle)),
            H.CS.build_parser().parse_args(list(sc.charger)))


def _late_step(self):
    """The load step taken at the pass after its time."""
    load, self.load = self.load, None
    _ORIG_L["step"](self)
    if load is not None and self.t >= load[0]:
        self.truck.schedule.p12_w = load[1]
    else:
        self.load = load


def _no_410(self, f):
    if f.arb_id != 0x410:
        _ORIG_L["_to_core"](self, f)


def _start_at_once(self, _t):
    """The session with the loop's first pass, as before 2026-12-29."""
    if self.at is None:
        self.at = 0.0
        self.cc.start()


# (what, the object, the attribute, its replacement, the test that catches it)
MUTANTS = [
    ("the session started at once", H.VS.SessionStart, "run", _start_at_once,
     test_loop),
    ("two counts allowed", H, "judge", _judge_two_counts, test_judge),
    ("the window not read", H, "judge", _judge_no_window, test_judge),
    ("the scenario's own load steps kept", H, "scenario_args", _keeps_steps,
     test_scenario_args),
    ("the load step a pass late", H.Loop, "step", _late_step, test_load_step),
    ("no 0x410 to the core", H.Loop, "_to_core", _no_410, test_loop),
]


def can_fail():
    bad = 0
    for what, obj, name, new, test in MUTANTS:
        old = getattr(obj, name)
        setattr(obj, name, new)
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                test()
        except Exception as e:                          # noqa: BLE001
            print("caught    %s: %s" % (what, str(e)[:100].replace("\n", " ")))
        else:
            bad += 1
            print("SURVIVED  %s" % what)
        finally:
            setattr(obj, name, old)
    print("%d of %d mutants caught" % (len(MUTANTS) - bad, len(MUTANTS)))
    return 1 if bad else 0


def main():
    if sys.argv[1:] == ["--can-fail"]:
        return can_fail()
    bad = 0
    for t in TESTS:
        try:
            t()
            print("ok    %s" % t.__name__)
        except Exception as e:                          # noqa: BLE001
            bad += 1
            print("FAIL  %s: %s: %s" % (t.__name__, type(e).__name__, e))
    print("%d of %d passed" % (len(TESTS) - bad, len(TESTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
