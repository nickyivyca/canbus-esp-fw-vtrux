#!/usr/bin/env python3
"""The simulation that engine-monitor/SPEC.md M9.1 and M9.2 ask for: the engine monitor
module's real code against the models of the VCM, the inverter and the engine.

    python3.13 -B gen-inhibit/tools/engine_sim/engmon_check.py [--part PART,...] [--csv FILE]
        [--minutes 10] [--seeds 10] [--jobs 8] [--main DIR]

Gen-inhibit tester, 2026-12-29 (user, 2026-12-28, Q141; 2026-12-29, Q186 and Q187). engmon_sim.py
is the simulation. Run it in build.slice: it is on virtual time.

THE PARTS
  cases    each condition of a start, each end and each trip, each from its own cause, with its
           limits and times; what a dry run does and does not judge; the 2 hours; the key.
           These are judged.
  hold     the module as it is, --minutes long, in every state of the ECM and with the four
           drives. M9.1: in the band [95 %] of the time, and no limit cycle.
  cap      the controller stuck at the cap: the speed stays below [2300] rpm
  nocap    stuck, and no cap: 50 Nm until a trip. The overspeed trip ends the run
  control  M9.2: the user's old script in the same simulation. It must show its limit cycle
  ending   M10.2: a run that ends suddenly, and the same with a ramp. Shown, not judged

THE ECM'S STATES. Fuel normal or extra, six or four cylinders, and ecm_shift_nm at the least, at
0 and at the most that engine.md gives for the state; and the fuel cut off.

THE FOUR DRIVES (M9.1)
  measured   the share of the fuel, the state and the cylinders of the truck's pushes of
             2026-06-17, one push after another, again and again. It needs the log archive
             (CANARCHIVE_LOCAL or CANARCHIVE_SSH) and canbench, as g5_live.py does. Without them
             the part's result is NOT-RUN, never a pass
  steps      the fuel on and off, suddenly, in turns of 0.3, 1, 3 and 10 s; and the ECM's own
             order (M5.5): normal, extra fuel, a short cut-off, a long one
  random     engine_bench.py's Random, by a seed
  worst      engine_bench.py's Worst: the most torque over a speed, and the least under it. The
             speed is the target, and for `cap` others too

A run that a trip ends is armed again, so that its state is seen for the whole time.

THE JUDGE OF A LIMIT CYCLE is this file's, not the spec's: with the ECM in one state all the
time, the speed swings by CYCLE_RPM or more in each 10 s of the second half of the run. The
swing itself is in the table.

Each number in [brackets] in the spec is open. The table gives what the simulation shows, and
the RESULT lines judge against the spec's first value.

Exit 0 every judged line passes, 1 not, 2 refused.
"""
import argparse
import csv
import json
import multiprocessing as mp
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import engine_bench as EB                                   # noqa: E402  first: it takes the pins
import numpy as np                                          # noqa: E402
import engmon_sim as S                                      # noqa: E402
from engmon_sim import DRY, OFF, UNTIL, Module, Sim         # noqa: E402

PARTS = ("cases", "hold", "cap", "nocap", "control", "ending")
BAND = (1500, 2100)                 # M5.1
IN_BAND, STUCK_MAX = 95.0, 2300     # M9.1's first values: %, rpm
SETTLE_S = 5.0                      # M7: after a run's first [5 s]
FOLLOW_S = 0.3                      # M7: does not follow for [0.3 s]
CYCLE_RPM = 100                     # this file's own
LOW_RPM = 1200                      # and this: see Fueled
TARGET_RPM = 10                     # and this: how near the mean speed comes to 1800
OLD_EDGE, OLD_CAP = 32420, 33110    # the old script's own figures (genset_check.py, SCRIPT)
MAIN_DIR = S.MAIN


# ---- the drives ----------------------------------------------------------------

class Steady(object):
    def __init__(self, **state):
        self.state = state

    def at(self, _t, _sim):
        out, self.state = self.state, {}
        return out


class Toggle(object):
    """The fuel on for `every` seconds, off for `every` seconds. With the fuel on the ECM gives
    its most torque, and with it off its least."""

    def __init__(self, every, extra, four):
        self.every, self.extra, self.four, self.was = every, extra, four, None

    def at(self, t, _sim):
        on = int(t / self.every + 1e-6) % 2 == 0
        if on == self.was:
            return {}
        self.was, least_most = on, EB.shift_range(1.0 if on else 0.0, self.extra)
        return dict(fueling=float(on), extra_fuel=self.extra, four_cylinders=self.four, ecm_shift_nm=least_most[1] if on else least_most[0])


class Again(object):
    """A list of (seconds, inputs), one after another, again and again"""

    def __init__(self, items):
        self.items, self.whole = items, sum(s for s, _i in items)

    def at(self, t, _sim):
        t %= self.whole
        for s, inputs in self.items:
            if t < s:
                return inputs
            t -= s
        return self.items[-1][1]


def ecm_order(four):
    """M5.5: with extra fuel and a short cut-off before the long one"""
    def st(fueling, extra):
        return dict(fueling=fueling, extra_fuel=extra, four_cylinders=four, ecm_shift_nm=0.0 if fueling else S.COUNT * -24)
    return Again([(20, st(1.0, False)), (20, st(1.0, True)), (1.5, st(0.0, True)), (8, st(1.0, True)), (90, st(0.0, True)), (10, st(1.0, True))])


class Looped(EB.Measured):
    def row(self, t):
        return int(t / self.every + 1e-6) % self.rows


class Fueled(object):
    """`drive`, but under LOW_RPM the ECM always gives fuel: a cut-off there would stall the engine
    at its idle, and the ECM does not do that. With a run on, the speed is far over it."""

    def __init__(self, drive):
        self.drive, self.now, self.low = drive, {}, None

    def at(self, t, sim):
        new = self.drive.at(t, sim)
        self.now.update(new)
        low = sim.gs.engine.rpm < LOW_RPM
        if not new and low == self.low:
            return {}
        self.low = low
        return dict(self.now, fueling=1.0, ecm_shift_nm=0.0) if low else dict(self.now)


def measured_rows():
    """The columns of the truck's pushes, one after another; or a text that says why not"""
    from vtrux_models.fidelity import captures
    GC = S.GC
    try:
        captures.use_canbench(os.path.join(HERE, "capture_pins.json"))
        with open(GC.PINS, encoding="utf-8") as f:
            data = GC.load(json.load(f), ("script",))
    except captures.CaptureError as e:
        return str(e)
    parts = [z[s:e] for name, zs in data.items() for z in zs for s, e, _c in GC.find_pushes(z, GC.SCRIPT[name][0])]
    if not parts:
        return "no push in the logs"
    z = np.concatenate(parts)
    return dict(fueling=[float(v) for v in np.nan_to_num(z[:, GC.FUEL], nan=1.0)], extra_fuel=[bool(v == 1) for v in z[:, GC.EXTRA]],
                four_cylinders=[bool(v == 1) for v in z[:, GC.FOUR]])


def states():
    """(name, inputs) of every steady state of the ECM"""
    for extra in (False, True):
        least, most = EB.shift_range(1.0, extra)
        for four in (False, True):
            for shift in (least, 0.0, most):
                yield ("%s fuel, %d cyl, %+.0f Nm" % ("extra" if extra else "normal", 4 if four else 6, shift),
                       dict(fueling=1.0, extra_fuel=extra, four_cylinders=four, ecm_shift_nm=shift))
    for four in (False, True):
        for shift in (EB.CUT_SHIFT_NM, 0.0):
            yield ("cut off, %d cyl, %+.0f Nm" % (4 if four else 6, shift), dict(fueling=0.0, extra_fuel=False, four_cylinders=four, ecm_shift_nm=shift))


def drives(seeds, measured, over):
    """(kind, name, a function that makes the drive). over: the speeds of Worst"""
    for name, st in states():
        yield "steady", name, (lambda st=st: Steady(**st))
    for every in (0.3, 1.0, 3.0, 10.0):
        for extra in (False, True):
            for four in (False, True):
                yield "steps", "%s fuel, %d cyl, each %.1f s" % ("extra" if extra else "normal", 4 if four else 6, every), (
                    lambda a=(every, extra, four): Toggle(*a))
    for four in (False, True):
        yield "steps", "the ECM's own order, %d cyl" % (4 if four else 6), (lambda four=four: ecm_order(four))
    for seed in range(seeds):
        yield "random", "seed %d" % seed, (lambda seed=seed: EB.Random(seed))
    for rpm in over:
        for extra in (False, True):
            yield "worst", "over %d rpm, %s fuel" % (rpm, "extra" if extra else "normal"), (lambda a=(rpm, extra): EB.Worst(*a))
    if isinstance(measured, dict):
        yield "measured", "the pushes of 2026-06-17", (lambda: Looped(measured))


def closing(pct, ref):
    """Before the run: the engine carries a load, and the throttle then shuts (M4.3)"""
    def start(sim):
        sim.gs.engine.rpm = float(ref)
        sim.run(8.0, Steady(load_throttle_pct=pct, load_ref_rpm=ref))
        sim.step(dict(load_throttle_pct=0.0, load_ref_rpm=1000))
    return start


# ---- one long run ----------------------------------------------------------------

FIELDS = ("part", "kind", "name", "seconds", "peak", "low", "in_band", "swing", "runs", "ends", "trips", "bad", "mean", "to_band_s", "apart_0.3s",
          "apart_most")


def swings(rpm, window_s=10):
    n = int(window_s / S.PASS_S)
    return [float(np.ptp(rpm[i:i + n])) for i in range(0, len(rpm) - n + 1, n)]


def long_run(part, kind, name, make, seconds, defines=(), zero=2100, before=None, between=None):
    """-> a row of FIELDS. The peak counts from the first run on, with what comes after it"""
    if between is not None:
        sim = Sim(between=between)
    else:
        sim = Sim(Module(tuple(defines) + (("EM_CAP_ZERO_RPM=%d" % zero,) if zero != 2100 else ()), MAIN_DIR), zero=zero)
    if before is not None:
        before(sim)
    drive, first = Fueled(make()), len(sim.log)
    runs, ends, trips, was, t0, started = 0, {}, {}, False, sim.t, []
    while sim.t - t0 < seconds - 1e-9:
        v = sim.step(drive.at(sim.t - t0, sim))
        if v is None:
            continue
        if v.run_on and not was:
            runs += 1
            started.append(len(sim.log))
        if was and not v.run_on:
            if v.trip:
                trips[S.TRIPS[v.trip]] = trips.get(S.TRIPS[v.trip], 0) + 1
                sim.m.arm(UNTIL, sim.us)
            else:
                ends[S.ENDS[v.last_end]] = ends.get(S.ENDS[v.last_end], 0) + 1
        was = bool(v.run_on)
    log = np.array([(x[0], x[1], x[3], x[4]) for x in sim.log[first:]], float)
    on = log[:, 2] > 0 if sim.m is not None else np.ones(len(log), bool)
    from_ = np.argmax(on) if on.any() else 0
    judged = log[from_ + int(SETTLE_S / S.PASS_S):]
    inside = (judged[:, 1] >= BAND[0]) & (judged[:, 1] <= BAND[1])
    if sim.m is not None:
        inside &= judged[:, 2] > 0                  # with no run there is no band to hold
    # what the open numbers of M7 have to allow for: the time to the band, and the generator's own lag
    speeds = log[from_:, 1]
    there = np.flatnonzero((speeds >= BAND[0]) & (speeds <= BAND[1]))
    to_band = there[0] * S.PASS_S if len(there) and on.any() else np.nan
    off = np.where(log[:, 2] > 0, abs(log[:, 3]), 0.0)
    n = int(FOLLOW_S / S.PASS_S)
    apart = float(np.lib.stride_tricks.sliding_window_view(off, n).min(axis=1).max()) if len(off) >= n else np.nan
    half = judged[len(judged) // 2:, 1]
    sw = swings(half)
    return (part, kind, name, seconds, float(log[from_:, 1].max()), float(judged[:, 1].min()) if len(judged) else np.nan,
            100.0 * inside.mean() if len(judged) else np.nan, min(sw) if sw else np.nan, runs,
            "; ".join("%s %d" % x for x in sorted(ends.items())), "; ".join("%s %d" % x for x in sorted(trips.items())),
            "; ".join("%.2f s %s" % b for b in sim.watch.bad[:3]), float(half.mean()) if len(half) else np.nan, to_band, apart, float(off.max()))


_jobs = []


def _one(i):
    try:
        return long_run(**_jobs[i])
    except Exception as e:                          # a worker's error is the table's, not a hang
        return "%s: %s: %s" % (_jobs[i]["name"], type(e).__name__, e)


def table(jobs, workers):
    """The rows of `jobs`, side by side"""
    S.build(main=MAIN_DIR)
    _jobs[:] = jobs
    with mp.get_context("fork").Pool(workers) as pool:
        rows = pool.map(_one, range(len(jobs)), chunksize=1)
    bad = [r for r in rows if isinstance(r, str)]
    if bad:
        raise S.SimError("; ".join(bad[:3]))
    return rows


# ---- the cases -------------------------------------------------------------------

class Cases(object):
    def __init__(self):
        self.rows = []

    def check(self, name, ok, detail=""):
        self.rows.append((name, bool(ok), str(detail)))


def still(mode=UNTIL, **force):
    """With no engine; force: broken from the start"""
    s = Sim(Module((), MAIN_DIR), mode=mode, models=False)
    for k, v in force.items():
        s.force[k] = v
    return s


def live(mode=UNTIL, seconds=12.0):
    """With the engine, in the middle of a run (or idling, in a dry run)"""
    s = Sim(Module((), MAIN_DIR), mode=mode)
    v = s.run(seconds)
    if not v.run_on:
        raise S.SimError("no run to start from: waits for %d, trip %s" % (v.wait, S.TRIPS[v.trip]))
    return s


def until_on(s, most=5.0):
    """-> seconds until a run is on, or None"""
    t0 = s.t
    v = s.run(most, until=lambda v: v.run_on)
    return round(s.t - t0, 3) if v.run_on else None


def on_line(off, rpm=1800):
    return S.idle_line(rpm) + off


# name: (broken, the last value that is good)
START = [
    ("B0 0x08", dict(b0=0x08), dict(b0=0x0B)),
    ("B0 0x0A", dict(b0=0x0A), dict(b0=0x0B)),
    ("reference 1001 rpm", dict(ref=1001), dict(ref=1000)),
    ("reference 999 rpm", dict(ref=999), dict(ref=1000)),
    ("torque 10.2 Nm over the idle line", dict(torque=on_line(10.2)), dict(torque=on_line(9.8))),
    ("torque 10.2 Nm under the idle line", dict(torque=on_line(-10.2)), dict(torque=on_line(-9.8))),
    ("the line at 1000 rpm", dict(rpm=1000, torque=-35.3 + 10.2), dict(rpm=1000, torque=-35.3 + 9.8)),
    ("the line at 2300 rpm", dict(rpm=2300, torque=on_line(-10.2, 2300)), dict(rpm=2300, torque=on_line(-9.8, 2300))),
    ("engine 599 rpm", dict(rpm=599), dict(rpm=600)),
    ("engine 2301 rpm", dict(rpm=2301), dict(rpm=2300)),
    ("truck 4139 rpm", dict(road=4139), dict(road=4140)),
    ("a VCM fault", dict(fault=0xCA), dict(fault=0xC8)),
]
SIGNALS = [("0x051", S.CMD, 50, 0.5), ("0x054", S.SPEED, 10, 0.1), ("0x471", S.TORQUE, 50, 0.5), ("0x5A2", S.ROAD, 50, 0.5), ("0x617", S.FAULT, 100, 1.0)]


def one_second(t):
    """The start came 1 s after the last condition held. A frame of the condition may come 0.25 s
    later (0x617 at 4 Hz), and the start needs a VCM frame"""
    return t is not None and 0.99 <= t <= 1.03


def case_starts(c):
    for mode, word in ((UNTIL, "until passed"), (DRY, "dry run")):
        for name, broken, good in START:
            s = still(mode, **broken)
            v = s.run(4.0)
            stayed = not v.run_on and s.watch.answers == 0
            for k, x in good.items():
                s.force[k] = x
            t = until_on(s)
            slack = 0.25 if "fault" in good else 0.0
            c.check("M4.1 %s: %s: no run in 4 s; put right, a run 1 s later" % (word, name), stayed and t is not None and one_second(max(0.99, t - slack)) and t >= 0.99,
                    "%s, a run after %s s" % ("no run" if stayed else "A RUN", t))
        for name, can_id, n, limit in SIGNALS:
            s = still(mode)
            s.block.add(can_id)
            v = s.run(4.0)
            stayed = not v.run_on
            s.block.clear()
            t = until_on(s)
            c.check("M4.1, M3.7 %s: no %s: no run in 4 s; back, a run 1 s later" % (word, name), stayed and t is not None and 0.99 <= t <= 1.28,
                    "%s, a run after %s s" % ("no run" if stayed else "A RUN", t))
    for name, can_id, n, limit in SIGNALS[1:]:
        s = still()
        s.every[can_id] = n
        t = until_on(s, 6.0)
        s = still()
        if can_id == S.FAULT:
            # its limit is as long as the 1 s: the rest holds only 0.1 s after its only frame
            s.every[can_id] = 10**6
            s.force["ref"] = 1100
            s.run(0.1)
            s.force.clear()
        else:
            s.every[can_id] = n + n // 10
        late = until_on(s, 12.0)
        c.check("M3.7, M4.1: %s each %.1f s: a run; %s: none" % (name, limit, "one frame, 0.1 s before the rest" if can_id == S.FAULT else "each %.2f s" % (limit * 1.1)),
                t is not None and late is None, "%s, %s" % (t, late))
    for name, broken, _good in START:
        s = still()
        s.every[S.FAULT] = 1
        s.run(0.9)
        for k, x in broken.items():
            s.force[k] = x
        v = s.run(0.02)
        s.force.clear()
        t = until_on(s)
        c.check("M4.1: %s for a moment after 0.9 s: the 1 s starts again" % name, not v.run_on and t is not None and t >= 0.99, "a run %s s after" % t)
    for name, ids in (("the key 0x592", (S.KEY,)), ("the monitors 0x63A and 0x63C", (S.SCAN, S.MONITORS))):
        s = still()
        s.block.update(ids)
        c.check("M4.1: a run starts without %s" % name, until_on(s) is not None)


def case_limits(c):
    s = still(rpm=2300)
    until_on(s)
    first = s.sent_nm
    s.run(2.0)
    c.check("M5.6: a start at 2300 rpm, where the VCM asks for -42.1 Nm: the first answer is -40", first == -40.0 and not s.watch.bad, "%s, %s" % (first, s.watch.bad[:2]))
    s = still(rpm=1700)
    until_on(s)
    s.run(3.0)
    was = s.sent_nm
    s.force["rpm"] = lambda sim: min(2290, 1700 + 80 * max(0, sim.k - k0))
    k0 = s.k
    s.run(0.2)
    c.check("M5.6: the speed rises by 80 rpm in each frame: every answer is within the cap", was > 30 and not s.watch.bad, "from %s Nm; %s" % (was, s.watch.bad[:2]))
    s = still(rpm=1800)
    until_on(s)
    s.run(3.0)
    was = s.sent_nm
    s.force["rpm"] = 1950
    s.run(0.3)
    c.check("M5.3: a speed that jumps by 150 rpm: at most 10 Nm a frame towards braking", s.sent_nm < was - 20 and not s.watch.bad, "from %s to %s Nm; %s" % (was, s.sent_nm, s.watch.bad[:2]))
    s = live()
    c.check("M3.2, M5.3, M6: every answer of a run", s.watch.answers > 1000 and not s.watch.bad, "%d answers; %s" % (s.watch.answers, s.watch.bad[:2]))


# name, what breaks it, em_end_t
LEAVES = [
    ("B0 0x08", dict(b0=0x08), 2),
    ("a reference of 1100 rpm", dict(ref=1100), 2),
    ("15 Nm over the idle line", dict(torque=lambda s: S.idle_line(s.heard_rpm) + 15), 2),
    ("15 Nm under the idle line", dict(torque=lambda s: S.idle_line(s.heard_rpm) - 15), 2),
    ("the truck at 3829 rpm", dict(road=3829), 3),
]


def case_ends(c):
    for mode, word in ((UNTIL, "until passed"), (DRY, "dry run")):
        for name, broken, why in LEAVES:
            s = live(mode)
            for k, x in broken.items():
                s.force[k] = x
            v = s.step()
            at_once = not v.run_on and s.answered == 0 and v.last_end == why and v.trip == 0
            v = s.run(3.0)
            stayed = not v.run_on and v.mode == mode and v.trip == 0
            s.force.clear()
            t = until_on(s)
            c.check("M4.2 %s: %s ends the run at that frame, and a run starts by itself 1 s after it is over" % (word, name), at_once and stayed and one_second(t),
                    "at once %s (%s), stayed off %s, a run after %s s" % (at_once, S.ENDS[v.last_end], stayed, t))
        s = live(mode)
        s.block.add(S.SPEED)
        t0 = s.t
        v = s.run(0.3, until=lambda v: not v.run_on)
        t = round(s.t - t0, 3)
        v = s.run(0.4 - t)
        ok = 0.09 < t <= 0.12 and v.last_end == 1 and v.trip == 0
        s.block.clear()
        again = until_on(s)
        c.check("M4.2, M7.4 %s: 0x054 over 0.1 s old ends the run; back at 0.4 s, no trip, and a run 1 s later" % word, ok and one_second(again),
                "ended after %s s (%s), trip %s, a run after %s s" % (t, S.ENDS[v.last_end], S.TRIPS[v.trip], again))
    s = live()
    s.force["road"] = 3830
    held = s.run(5.0).run_on
    s.force["road"] = 3829
    s.run(1.0)
    s.force["road"] = 4139
    none = s.run(4.0).run_on
    s.force["road"] = 4140
    t = until_on(s)
    c.check("M4.1, M4.2: 3830 rpm holds a run, and after its end only 4140 rpm starts one", held and not none and one_second(t), "%s, %s, %s" % (held, none, t))
    s = live()
    s.gs.vcm.set_input("load_ref_rpm", 1800)
    s.gs.vcm.set_input("load_throttle_pct", 30.0)
    v = s.run(3.0)
    c.check("M4.4: the VCM's own model asks for power: the run ends, no trip", not v.run_on and v.last_end == 2 and v.trip == 0, "%s, %s" % (S.ENDS[v.last_end], S.TRIPS[v.trip]))


def off_and_stays(s, why):
    v = s.run(4.0)
    return v.mode == OFF and v.off_why == why and not v.run_on and v.trip == 0


def case_off(c):
    for bit in ("b5", "b7"):
        s = live()
        s.force[bit] = 1
        v = s.run(3.0)
        c.check("M2.2: one monitor bit alone (%s) does not end it" % bit, v.run_on and v.mode == UNTIL)
    s = live()
    s.force["b5"] = s.force["b7"] = 1
    v = s.run(0.12)
    c.check("M2.2: both monitor bits end it, in Off", not v.run_on and off_and_stays(s, 3), S.OFFS[v.off_why])
    s = live()
    s.m.disarm()
    c.check("M2: a disarm ends in Off", off_and_stays(s, 1) and s.answered == 0)
    for mode, word in ((UNTIL, "until passed"), (DRY, "dry run")):
        s = live(mode)
        s.force["key"] = 0
        v = s.run(0.12)
        gone = v.mode == OFF and v.off_why == 2
        s.force.clear()
        c.check("M3.6 %s: a received key-off ends in Off, and the key back on arms nothing" % word, gone and off_and_stays(s, 2), S.OFFS[v.off_why])
        s = live(mode)
        s.block.add(S.KEY)
        c.check("M3.6 %s: a missing 0x592 is not a key-off" % word, s.run(5.0).run_on)
    s = Sim(Module((), MAIN_DIR), mode=None)
    s.force["b5"] = s.force["b7"] = 1
    s.run(1.0)
    got = s.m.arm(UNTIL, s.us)
    c.check("M2.3: both bits are 1 already: the request is refused with that reason", got == S.REFUSED_PASSED and s.run(3.0).mode == OFF, got)
    s = Sim(Module((), MAIN_DIR), mode=None)
    s.force["b5"] = 1
    s.run(1.0)
    c.check("M2.3: one bit is 1: the request is taken", s.m.arm(UNTIL, s.us) == S.ARMED)
    s = live()
    s.force["scan"] = 1
    v = s.run(0.5)
    c.check("M2.4: 0x63A B6 bit 5: the status is not live, and the run goes on", v.frozen and v.run_on)


def case_two_hours(c):
    s = still()
    s.keep, sent, v = False, 0, None
    while s.t < 8000 and (v is None or v.mode == UNTIL):
        if s.k % 100000 == 99999:                   # each 1000 s the VCM asks for power for 5 s
            s.force["ref"] = 1100
        elif s.k % 100000 == 499:
            s.force.clear()
        v = s.step()
        sent += s.answered
    c.check("M2.2, M2.8: Until passed ends after 2 h of sent torque, over all its runs", v.mode == OFF and v.off_why == 4 and abs(sent * S.PASS_S - 7200) < 1.0 and s.t > 7230,
            "%.2f s of answers in %.0f s: %s" % (sent * S.PASS_S, s.t, S.OFFS[v.off_why]))
    s.force.clear()
    s.m.arm(UNTIL, s.us)
    v = s.run(100.0)
    c.check("M2.8: a new arm starts at zero", v.run_on and 90e6 < v.running_us < 101e6, v.running_us)
    s = still(DRY)
    s.keep = False
    v = s.run(7400.0)
    c.check("M2.2: a dry run sends nothing, so the 2 h do not end it", v.mode == DRY and v.run_on and v.running_us == 0 and s.watch.answers == 0, v.running_us)


def tripped(s, trip, again="fault"):
    """The trip is there, nothing is sent for 5 s of good conditions, a second cause does not
    change the reason, and only an arm starts a run again. -> "" or what is wrong"""
    mode = s.mode
    v = s.m.look()
    if v.trip != trip or v.run_on:
        return "trip %s, run on %d" % (S.TRIPS[v.trip], v.run_on)
    n = s.watch.answers
    s.force.clear()
    s.block.clear()
    if s.run(5.0).run_on or s.watch.answers != n:
        return "a run by itself after the trip"
    s.force["fault"] = 0xCA
    s.run(0.5)
    s.force.clear()
    if s.run(0.5).trip != trip:
        return "the reason changed to %s" % S.TRIPS[s.m.look().trip]
    s.m.arm(mode, s.us)
    t = until_on(s)
    return "" if t is not None and s.m.look().trip == 0 else "no run after a new arm"


def timed(s, most):
    """-> seconds until a trip, or None"""
    t0 = s.t
    v = s.run(most, until=lambda v: v.trip)
    return round(s.t - t0, 3) if v.trip else None


def case_trips(c):
    def force(s, **kw):
        for k, x in kw.items():
            s.force[k] = x
        if "rpm" in kw:                             # the VCM idles at the last speed on the bus
            s.force["torque"] = lambda s: S.idle_line(s.heard_rpm)

    for mode, word in ((UNTIL, "until passed"), (DRY, "dry run")):
        s = live(mode)
        # in two steps: a speed 2250 rpm from the VCM's last command puts that off the idle line
        force(s, rpm=2000)
        s.run(0.02)
        force(s, rpm=3000)
        s.run(0.02)
        c.check("M7 %s: 3000 rpm on 2 frames in a row: overspeed" % word, tripped(s, 1) == "", S.TRIPS[s.m.look().trip])
        s = live(mode)
        for rpm in (3000, 1800, 3000, 1800, 2999, 2999, 2999):
            force(s, rpm=rpm)
            v = s.step()
        c.check("M7 %s: 3000 rpm on 1 frame, twice, and 2999 rpm on 3: no trip" % word, v.trip == 0, S.TRIPS[v.trip])
        s = live(mode)
        force(s, fault=0xCA)
        t = timed(s, 1.0)
        c.check("M7 %s: 0x617 B7 at 0xCA: VCM fault" % word, t is not None and tripped(s, 4) == "", "%s, %s" % (t, S.TRIPS[s.m.look().trip]))
        s = live(mode)
        force(s, fault=0xC9)
        c.check("M7 %s: 0x617 B7 at 0xC9: no trip" % word, s.run(1.0).run_on)
        for (name, can_id, n, limit), trip in zip(SIGNALS, (5, 6, 7, 8, 9)):
            s = live(mode)
            s.run(1.0)
            s.block.add(can_id)
            t = timed(s, 3.0)
            wrong = tripped(s, trip)
            most = 0.5 if can_id == S.SPEED else limit
            c.check("M7, M3.7 %s: %s lost for %.1f s: a trip of its own" % (word, name, most), t is not None and most - 0.11 <= t <= most + 0.03 and not wrong, "after %s s; %s" % (t, wrong))
        s = live(mode)
        s.m.intercept_trip(5)
        v = s.step()
        c.check("M7 %s: a trip of the intercept, with its reason" % word, v.ic_reason == 5 and tripped(s, 10) == "", S.TRIPS[v.trip])
    for name, can_id, n, limit in SIGNALS[1:]:
        s = live()
        s.every[can_id] = n
        v = s.run(10.0)
        c.check("M3.7: %s each %.1f s: the run goes on for 10 s" % (name, limit), v.run_on and v.last_end == 0, "%s, %s" % (S.TRIPS[v.trip], S.ENDS[v.last_end]))
    for name, can_id, n, limit in SIGNALS:
        s = still(ref=1100)
        s.run(3.0)
        s.block.add(can_id)
        v = s.run(3.0)
        s.block.clear()
        s.force.clear()
        t = until_on(s)
        c.check("M7.4: no run on, and %s lost for 3 s: no trip, and a run starts later" % name, v.trip == 0 and t is not None, "%s, %s" % (S.TRIPS[v.trip], t))
    s = still(ref=1100)
    s.run(1.0)
    s.m.intercept_trip(5)
    c.check("M7: with no run on, the intercept's trip is nothing", s.step().trip == 0)

    # out of the band: 1500 and 2100 are inside it
    def band(rpm, seconds, mode=UNTIL):
        s = live(mode, 12.0)
        force(s, rpm=rpm)
        return s, timed(s, seconds)
    for rpm in (1500, 2100):
        c.check("M7, M5.1: 25 s at %d rpm: no trip" % rpm, band(rpm, 25.0)[1] is None)
    for rpm in (1499, 2101):
        s, t = band(rpm, 25.0)
        c.check("M7, M5.1: %d rpm: out of the band after 3 s" % rpm, t is not None and 2.98 <= t <= 3.05 and tripped(s, 2) == "", "after %s s, %s" % (t, S.TRIPS[s.m.look().trip]))
    s = still(rpm=2150)
    on = until_on(s)
    t = timed(s, 20.0)
    c.check("M7: out of the band from a run's start: a trip after 5 s and 3 s more", on is not None and t is not None and 7.95 <= t <= 8.05, t)
    s = live()
    for rpm, seconds in ((2150, 1.6), (1800, 5.0)):
        force(s, rpm=rpm)
        s.run(seconds)
    force(s, rpm=2150)
    t = timed(s, 3.0)
    c.check("M7: 1.6 s out, 5 s in, out again: a trip at 3 s in total", t is not None and 1.38 <= t <= 1.45, t)
    s = live()
    for rpm, seconds in ((2150, 2.9), (1800, 17.2), (2150, 2.9), (1800, 1.0)):
        force(s, rpm=rpm)
        v = s.run(seconds, until=lambda v: v.trip)
    c.check("M7: 2.9 s out, 17.2 s in, 2.9 s out: never 3 s within any 20 s, no trip", v.trip == 0 and v.run_on, S.TRIPS[v.trip])
    s = live()
    force(s, rpm=2150)
    s.run(2.9)
    force(s, ref=1100)
    s.run(0.5)
    s.force.clear()
    force(s, rpm=2150)
    on = until_on(s)
    t = timed(s, 12.0)
    c.check("M7.3: the 5 s and the window start new with each run", on is not None and t is not None and 7.95 <= t <= 8.05, "%s, %s" % (on, t))

    # the generator does not follow
    def told(s):
        return s.sent_nm if s.sent_nm is not None else s.vcm_nm
    for off in (15.5, -15.5):
        s = live()
        force(s, gen=lambda s, off=off: told(s) + off)
        t = timed(s, 2.0)
        c.check("M7: 0x471 %+.1f Nm from the command for 0.3 s: does not follow" % off, t is not None and 0.28 <= t <= 0.34 and tripped(s, 3) == "", "after %s s, %s" % (t, S.TRIPS[s.m.look().trip]))
    for off in (14.5, -14.5):
        s = live()
        force(s, gen=lambda s, off=off: told(s) + off)
        c.check("M7: 0x471 %+.1f Nm from the command: no trip" % off, s.run(5.0).run_on, S.TRIPS[s.m.look().trip])
    s = live()
    for _i in range(5):
        force(s, gen=lambda s: told(s) + 20)
        s.run(0.27)
        s.force.clear()
        v = s.run(0.05)
    c.check("M7: 0x471 20 Nm off for 0.27 s, five times: no trip", v.run_on, S.TRIPS[v.trip])


def case_dry(c):
    s = Sim(Module((), MAIN_DIR), mode=DRY)
    v, seen = None, []
    for _i in range(6000):
        v = s.step()
        if v.run_on:
            seen.append((v.torque_mnm / 1000.0, s.heard_rpm))
    over = [x for x in seen if x[0] > S.cap(x[1]) + 1e-9 or x[0] < -S.BRAKE]
    c.check("M2: a dry run of 60 s sends no 0x051, and shows the torque that it would send, within the limits", s.watch.answers == 0 and v.run_on and len(seen) > 5000 and not over and seen[-1][0] > 0,
            "%d answers, %d passes, %s" % (s.watch.answers, len(seen), seen[-1:]))
    c.check("M2.7: the engine idles out of the band for 60 s of a dry run: no trip", v.trip == 0 and s.rpm < BAND[0], "%.0f rpm, %s" % (s.rpm, S.TRIPS[v.trip]))
    s.force["gen"] = lambda s: 100.0
    v = s.run(5.0)
    c.check("M2.7: 0x471 at 100 Nm for 5 s of a dry run: no trip", v.trip == 0 and v.run_on, S.TRIPS[v.trip])


def case_switches(c):
    def compiles(*defines):
        r = subprocess.run(["gcc", "-std=c11", "-fsyntax-only", "-I", MAIN_DIR] + ["-D" + d for d in defines] + [os.path.join(MAIN_DIR, "gi_engmon.c")], capture_output=True, text=True)
        return r.returncode == 0
    c.check("M9.1: a firmware compile of the module goes through", compiles("ESP_PLATFORM"))
    for d in (S.STUCK, S.NO_CAP):
        c.check("M9.1: a firmware compile with %s stops, and the host's does not" % d, not compiles("ESP_PLATFORM", d) and compiles(d))


CASES = (case_starts, case_limits, case_ends, case_off, case_two_hours, case_trips, case_dry, case_switches)


def _case(i):
    c = Cases()
    try:
        CASES[i](c)
    except Exception as e:
        c.check("%s ran to its end" % CASES[i].__name__, False, "%s: %s" % (type(e).__name__, e))
    return c.rows


# ---- the parts ---------------------------------------------------------------------

class Report(object):
    def __init__(self):
        self.failed, self.rows = [], []

    def result(self, name, ok, detail=""):
        """ok None: shown, not judged"""
        word = "NOT-RUN" if ok == "NOT-RUN" else "REPORT" if ok is None else "PASS" if ok else "NOT-AS-SPECIFIED"
        print("RESULT %s %s%s" % (word, name, "  -- %s" % detail if detail else ""), flush=True)
        if ok == "NOT-RUN" or ok is not None and not ok:
            self.failed.append(name)

    def show(self, rows):
        for r in rows:
            print("    %-6s %-9s %-34s peak %4.0f  lowest %4.0f  in the band %5.1f %%  swing %4.0f  runs %d%s%s%s" % (
                r[0], r[1], r[2], r[4], r[5], r[6], r[7], r[8], "  ends: " + r[9] if r[9] else "", "  trips: " + r[10] if r[10] else "", "  BAD: " + r[11] if r[11] else ""))
        self.rows += rows


def job(part, d, seconds, **kw):
    return dict(part=part, kind=d[0], name=d[1], make=d[2], seconds=seconds, **kw)


STARTS = [("the throttle shuts from %d %% at %d rpm" % (p, n), closing(p, n)) for p, n in ((20, 1500), (30, 2000), (45, 2200), (60, 2200))]


def part_cases(rep, a):
    S.build(main=MAIN_DIR)
    which = [i for i, f in enumerate(CASES) if not a.cases or f.__name__[5:] in a.cases.split(",")]
    with mp.get_context("fork").Pool(min(a.jobs, len(which))) as pool:
        got = pool.map(_case, which, chunksize=1)
    for rows in got:
        for name, ok, detail in rows:
            rep.result(name, ok, detail)


def broken_rules(rep, part, rows):
    bad = [r for r in rows if r[11]]
    rep.result("%s: every answer keeps M3 to M6" % part, not bad, "; ".join("%s: %s" % (r[2], r[11]) for r in bad[:3]))


def no_measured(rep, part, measured):
    if not isinstance(measured, dict):
        rep.result("%s: the measured drive" % part, "NOT-RUN", measured)


def part_hold(rep, a, measured):
    seconds = a.minutes * 60.0
    jobs = [job("hold", d, seconds) for d in drives(a.seeds, measured, (S_TARGET,))]
    jobs += [dict(part="hold", kind="start", name=n, make=lambda: Steady(fueling=1.0, extra_fuel=True, four_cylinders=True, ecm_shift_nm=16.0), seconds=60.0, before=b) for n, b in STARTS]
    rows = table(jobs, a.jobs)
    rep.show(rows)
    for kind in ("steady", "steps", "random", "worst", "measured", "start"):
        rs = [r for r in rows if r[1] == kind]
        if rs:
            low = min(rs, key=lambda r: r[6])
            rep.result("hold, %s: in the band for [95 %%] of the time" % kind, low[6] >= IN_BAND, "least %.1f %%: %s" % (low[6], low[2]))
            rep.result("hold, %s: no trip" % kind, not any(r[10] for r in rs), "; ".join("%s: %s" % (r[2], r[10]) for r in rs if r[10])[:300])
    still_ = [r for r in rows if r[1] == "steady"]
    most = max(still_, key=lambda r: r[7])
    rep.result("hold: no limit cycle over %g min, in every steady state" % a.minutes, most[7] < CYCLE_RPM, "largest swing %.1f rpm: %s" % (most[7], most[2]))
    far = max(still_, key=lambda r: abs(r[12] - S_TARGET))
    rep.result("hold, steady: the speed comes to the target of M5.1", abs(far[12] - S_TARGET) <= TARGET_RPM, "%.1f rpm at most from 1800: %s" % (abs(far[12] - S_TARGET), far[2]))
    slow, lag, most = max(rows, key=lambda r: r[13]), max(rows, key=lambda r: r[14]), max(rows, key=lambda r: r[15])
    rep.result("hold, for M7's [5 s]: the time from a run's start to the band", None, "%.2f s at most: %s" % (slow[13], slow[2]))
    rep.result("hold, for M7's [15 Nm] and [0.3 s]: 0x471 against the command", None, "never more than %.1f Nm for 0.3 s: %s; %.1f Nm in one frame: %s" % (lag[14], lag[2], most[15], most[2]))
    no_measured(rep, "hold", measured)
    broken_rules(rep, "hold", rows)


S_TARGET = 1800
OVER = (1800, 1950, 2000, 2050, 2100, 2150, 2200)


def part_cap(rep, a, measured):
    jobs = [job("cap", d, 120.0, defines=(S.STUCK,)) for d in drives(a.seeds, measured, OVER)]
    jobs += [dict(part="cap", kind="start", name=n, make=lambda: Steady(fueling=1.0, extra_fuel=True, four_cylinders=True, ecm_shift_nm=16.0), seconds=60.0, before=b, defines=(S.STUCK,)) for n, b in STARTS]
    rows = table(jobs, a.jobs)
    rep.show(rows)
    for kind in ("steady", "steps", "random", "worst", "measured", "start"):
        rs = [r for r in rows if r[1] == kind]
        if rs:
            top = max(rs, key=lambda r: r[4])
            rep.result("cap, %s: stuck at the cap, the speed stays below [2300] rpm" % kind, top[4] < STUCK_MAX, "highest %.0f rpm: %s" % (top[4], top[2]))
    no_measured(rep, "cap", measured)
    broken_rules(rep, "cap", rows)
    rows = table([job("cap2300", d, 120.0, defines=(S.STUCK,), zero=2300) for d in drives(0, None, OVER)], a.jobs)
    top = max(rows, key=lambda r: r[4])
    rep.rows += rows
    rep.result("cap: the same with M6.3's other zero point, 2300 rpm", None, "highest %.0f rpm: %s" % (top[4], top[2]))
    rep.result("cap: with either zero point the speed stays below the overspeed trip (M6.4)", top[4] < 3000 and not any("overspeed" in r[10] for r in rows))
    broken_rules(rep, "cap2300", rows)


def part_nocap(rep, a, measured):
    jobs = [job("nocap", d, 60.0, defines=(S.STUCK, S.NO_CAP)) for d in drives(a.seeds, measured, (S_TARGET, 2500, 2900))]
    rows = table(jobs, a.jobs)
    rep.show(rows)
    fueled = [r for r in rows if r[1] == "steady" and not r[2].startswith("cut")]
    missed = [r for r in fueled if "overspeed" not in r[10] or ";" in r[10]]
    rep.result("nocap: 50 Nm with the fuel on: the overspeed trip ends every run", not missed, "; ".join("%s: %s" % (r[2], r[10] or "no trip") for r in missed)[:300])
    top = max(rows, key=lambda r: r[4])
    rep.result("nocap: the highest speed after the trip", None, "%.0f rpm: %s %s" % (top[4], top[1], top[2]))
    other = [r for r in rows if r not in fueled and "overspeed" not in r[10]]
    rep.result("nocap: drives in which 50 Nm does not reach 3000 rpm", None, "; ".join("%s: %.0f rpm, %s" % (r[2], r[4], r[10] or "no trip") for r in other)[:600])
    no_measured(rep, "nocap", measured)
    broken_rules(rep, "nocap", rows)


def part_control(rep, a):
    seconds = a.minutes * 60.0
    rows = table([dict(part="control", kind="steady", name=n, make=lambda st=st: Steady(**st), seconds=seconds, between=S.old_script(OLD_EDGE, OLD_CAP)) for n, st in states()
                  if st["ecm_shift_nm"] == 0.0 and st["fueling"] == 1.0], 1)
    rep.show(rows)
    least = min(rows, key=lambda r: r[7])
    rep.result("control (M9.2): the old script shows its limit cycle in the same simulation", least[7] >= CYCLE_RPM, "smallest swing %.0f rpm: %s; in the band at most %.1f %%" % (
        least[7], least[2], max(r[6] for r in rows)))


def part_ending(rep, _a):
    """The VCM asks for power at 12 s, as when the driver speeds up. The engine and the torque after it"""
    for name, st in list(states()):
        if st["ecm_shift_nm"] != 0.0:
            continue
        got = []
        for ramp in (0.0, 0.5, 1.0):
            s = Sim(Module((), MAIN_DIR), ramp_s=ramp)
            s.run(12.0, Fueled(Steady(**st)))
            k = len(s.log)
            s.force["b0"] = 0x0B
            s.force["ref"] = 1001                   # the VCM leaves idle, and asks for nothing yet
            s.run(4.0, Fueled(Steady(**st)))
            n = np.array([x[1] for x in s.log[k - 1:]])
            got.append("%s: %.0f rpm, lowest %.0f, the largest fall in 0.1 s %.0f" % ("sudden" if not ramp else "%.1f s ramp" % ramp, n[0], n.min(), (n[:-10] - n[10:]).max()))
        rep.result("ending (M10.2), %s" % name, None, "; ".join(got))


def main():
    global MAIN_DIR
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--part", default=",".join(PARTS))
    ap.add_argument("--cases", help="of the part cases, only these: %s" % ",".join(f.__name__[5:] for f in CASES))
    ap.add_argument("--minutes", type=float, default=10)
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--jobs", type=int, default=8)
    ap.add_argument("--csv", metavar="FILE")
    ap.add_argument("--main", default=S.MAIN, metavar="DIR", help="the folder of gi_engmon.c")
    ap.add_argument("--no-measured", action="store_true", help="for the can-fail: the measured drive is NOT-RUN")
    a = ap.parse_args()
    want = a.part.split(",")
    if set(want) - set(PARTS):
        ap.error("the parts are %s" % ", ".join(PARTS))
    MAIN_DIR, rep = os.path.abspath(a.main), Report()
    try:
        measured = "left out" if a.no_measured else measured_rows() if {"hold", "cap", "nocap"} & set(want) else ""
        for p in PARTS:
            if p in want:
                print("== %s" % p, flush=True)
                globals()["part_" + p](*([rep, a, measured] if p in ("hold", "cap", "nocap") else [rep, a]))
    except S.SimError as e:
        print("REFUSED: %s" % e)
        return 2
    if a.csv:
        with open(a.csv, "w", encoding="utf-8", newline="\n") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(FIELDS)
            w.writerows(rep.rows)
    print("\n%s" % ("PASS" if not rep.failed else "%d NOT AS SPECIFIED or NOT-RUN" % len(rep.failed)))
    return 1 if rep.failed else 0


if __name__ == "__main__":
    sys.exit(main())
