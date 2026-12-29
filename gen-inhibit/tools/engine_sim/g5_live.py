#!/usr/bin/env python3
"""The user's old script against the generator set in real time, judged against the real logs
of 2026-06-17: the live form of G5 of shared/models' fidelity/genset_check.py.

    python3.13 -B gen-inhibit/tools/engine_sim/g5_live.py [--jobs N] [--out FILE] [--can-fail]

Gen-inhibit tester, 2026-12-28 (user, 2026-12-28, Q141). The limits are the user's (Q136): each
push ends within 50 rpm of the truck's speed, at all five band edges, and the cycle time is
within 20 %.

WHAT IS G5'S: the logs and their pins, the script and its pin, its edge and cap in each log
(SCRIPT), the fuel's sequence, the set at the truck's state (running()), the verdict and the
report. G5 gives the script its frames in one process, on virtual time.

WHAT IS NOT: here the script is a process of its own, between two virtual segments
(engine_bench.py), and all of it runs on the host's time.
- A cycle starts with the script armed, 2 s before the truck's push ended, with the shaft
  held at the truck's speed. So the script is in the middle of its ramp, or at its cap, by
  itself when the shaft is let go. G5 sets its variables.
- A first push gets its Enter at the truck's first scripted frame.

pushes_of() finds the pushes as G5's pushes() does, which gives no list of them. Every run
compares the truck's figures of the two, push by push, and is refused if one differs. It
also prints the live run less G5: what the buses, the processes and the real time add.

A run whose models lost time, because the host did not run them, is marked. Its failure is
not a result (AGENTS.md, "Parallel work", point 2).

--can-fail changes one thing at a time, and the verdict must then be FAIL.

The archive of the CAN logs must be reachable (CANARCHIVE_LOCAL or CANARCHIVE_SSH), and
canbench installed at capture_pins.json's commit; the refusal says how.

Exit 0 within the limits, 1 not, 2 refused.
"""
import argparse
import csv
import json
import multiprocessing as mp
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import engine_bench as EB                                   # noqa: E402  first: it takes the pins
import numpy as np                                          # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity import genset_check as GC        # noqa: E402

PINS = os.path.join(HERE, "capture_pins.json")
JOBS = 4
HOLD = 200                      # rows of 10 ms with the shaft held, as in G5
PUSHED, DROPPED = 32850, 32700  # raw: the script pushes over the first; under the second it let go
SLOT = 40                       # a job's segments: 239.0.2.(SLOT + 2 k), port 43240 + 2 k
BASE_PORT = 43240
FIELDS = ("log", "cycle", "truck_end", "end", "truck_s", "s", "truck_low", "low", "lost_s", "delay_p50_ms", "delay_max_ms")
# what --can-fail changes for the live run only: {name: how}
CHANGE = {}
OWN_MUTANTS = ("the script never armed", "an edge 10 counts lower", "the fuel never cut off", "the script's cap 10 Nm lower")


def pushes_of(z, edge):
    """[(cycle or not, first row, last row)] of the pushes that G5 judges"""
    raw = np.nan_to_num(z[:, GC.CMD]) + GC.ZERO
    ends = [i for i in range(300, len(z)) if raw[i - 1] > PUSHED and edge - 60 < raw[i] <= edge + 2
            and z[i, GC.REF] == 1000 and z[i, GC.APP] <= 6 and z[i, GC.N] > 2000]
    out = []
    for j, e in enumerate(ends):
        s = ends[j - 1] if j else -1
        cycle = s > 0 and e - s < 700 and np.nanmax(z[s:e, GC.APP]) <= 6
        if not cycle:
            low = np.flatnonzero(raw[:e] == GC.FIRST)
            if not len(low):
                continue
            s = int(low[-1])
        if s >= HOLD and np.isfinite(z[s - HOLD:e, [GC.N, GC.Q, GC.REF, GC.APP, GC.CUT, GC.HALF]]).all():
            out.append((bool(cycle), s, e))
    return out


def drive_of(z, a, b):
    """The truck's fuel cut-off, cylinder mode, reference and throttle reading, from row a to b"""
    cut = np.zeros(b - a) if "the fuel never cut off" in CHANGE else GC.early(z[:, GC.CUT])[a:b]
    return EB.Measured({"fueling": 1.0 - cut, "half_cylinders": z[a:b, GC.HALF] == 1,
                        "load_ref_rpm": z[a:b, GC.REF], "load_throttle_pct": z[a:b, GC.APP] / GC.SL.COUNTS})


def live_push(z, push, edge, cap, script, slot):
    """One push in real time -> (its end speed, its length, its lowest speed, the bench)"""
    cycle, s, e = push
    a, b = s - HOLD, min(len(z), e + 500)
    if "an edge 10 counts lower" in CHANGE:
        edge -= 10
    if "the script's cap 10 Nm lower" in CHANGE:
        cap -= 80
    armed = "the script never armed" not in CHANGE
    drive, start = drive_of(z, a, b), HOLD / 100
    g = GC.running(z[a, GC.N], z[a, GC.Q])
    low, was, end = [np.inf], [None], [np.nan, np.nan]
    at = [("239.0.2.%d" % (SLOT + 2 * slot + k), BASE_PORT + 2 * slot + k) for k in (0, 1)]
    with EB.Bench(g, EB.OldScript(script["path"], script["sha256"], edge, cap), *at) as bench:
        if cycle and armed:
            bench.bridge.arm()
            time.sleep(0.05)

        def each(t):
            if t < start:
                i = a + drive.row(t)
                g.engine.rpm, g.gene.torque = float(z[i, GC.N]), z[i, GC.Q] * 8
                return False
            if armed:
                bench.bridge.arm()
            low[0] = min(low[0], g.engine.rpm)
            before, was[0] = was[0], bench.heard
            if t - start > 1.0 and before is not None and before > PUSHED and bench.heard < DROPPED:
                end[:] = [g.engine.rpm, t - start]
                return True
            return False
        bench.run((b - a) / 100, drive, each)
    return end[0], end[1], low[0], bench


_slots = None


def _take_slot(queue):
    global _slots
    _slots = queue.get()


def _work(job):
    name, z, push, edge, cap, script = job
    try:
        end, length, low, bench = live_push(z, push, edge, cap, script, _slots)
    except (EB.BenchError, SystemExit) as e:
        return "%s: %s" % (name, e)
    cycle, s, e = push
    d = np.array(bench.delays or [np.nan]) * 1e3
    return (name, cycle, z[e, GC.N], end, (e - s) / 100, length, z[s:e, GC.N].min(), low, bench.lost_s, np.median(d), d.max())


def live(data, script, jobs):
    """The rows (FIELDS) of every push, in G5's order"""
    todo = [(name, z, p, *GC.SCRIPT[name], script) for name, rs in data.items() for z in rs for p in pushes_of(z, GC.SCRIPT[name][0])]
    ctx = mp.get_context("fork")
    slots = ctx.Queue()
    for k in range(jobs):
        slots.put(k)
    with ctx.Pool(jobs, _take_slot, (slots,)) as pool:
        rows = pool.map(_work, todo, chunksize=1)
    bad = [r for r in rows if isinstance(r, str)]
    if bad:
        raise EB.BenchError("; ".join(bad))
    return rows


def in_process(data, caps, source):
    """G5's own rows"""
    return GC.measure(data, caps, source, ("script",))["script"]


def same_truck(rows, g5):
    """The truck's figures of every push are the ones G5 has"""
    def truck(r):
        return (r[0], bool(r[1]), float(r[2]), float(r[4]), float(r[6]))
    return [truck(r) for r in rows] == [truck(r) for r in g5]


def passed(rows):
    return GC.verdicts({"script": [r[:8] for r in rows]})["G5"]


def spread(x):
    return "p5 p50 p95 %s, largest %.2f" % (" ".join("%+.2f" % v for v in np.nanpercentile(x, [5, 50, 95])), np.nanmax(abs(x)))


def show(rows, g5):
    GC.report({"script": [r[:8] for r in rows]})
    r, m = (np.array([x[2:8] for x in v], float) for v in (rows, g5))
    print("\nthe live run less G5's own, %d pushes:" % len(rows))
    print("    end speed, rpm: %s" % spread(r[:, 1] - m[:, 1]))
    print("    length, s:      %s" % spread(r[:, 3] - m[:, 3]))
    late = [x for x in rows if x[8] > 0]
    print("the bridge took %.2f ms (median of the pushes' medians), %.2f ms at most" % (np.median([x[9] for x in rows]), max(x[10] for x in rows)))
    print("the host left out %d of %d pushes for a time%s" % (len(late), len(rows), "".join("; %s %.3f s" % (x[0][-3:], x[8]) for x in late)))


def can_fail(data, script, jobs):
    """Every one of G5's mutants of the models, and OWN_MUTANTS"""
    caught, todo = 0, [m for m in GC.MUTANTS if m[2] == "script"] + [(w, [], "script", "G5") for w in OWN_MUTANTS]
    for what, change, _part, _check in todo:
        was = [(o, k, getattr(o, k)) for o, k, _v in change]
        for o, k, v in change:
            setattr(o, k, v)
        if not change:
            CHANGE[what] = True
        try:
            rows = live(data, script, jobs)
        finally:
            CHANGE.clear()
            for o, k, v in was:
                setattr(o, k, v)
        got = not passed(rows)
        caught += got
        lost = sum(x[8] for x in rows)
        print("    %-9s %s%s" % ("caught" if got else "SURVIVED", what, "" if not lost else "  (the host left out %.3f s)" % lost), flush=True)
    print("can-fail: %d of %d caught" % (caught, len(todo)))
    return caught == len(todo)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--jobs", type=int, default=JOBS, help="pushes side by side, each on two segments of its own")
    ap.add_argument("--out", metavar="FILE.csv", help="a row for each push")
    ap.add_argument("--can-fail", action="store_true")
    a = ap.parse_args()
    try:
        captures.use_canbench(PINS)
        with open(GC.PINS, encoding="utf-8") as f:
            pins = json.load(f)
        source, data = GC.script_source(pins["script"]), GC.load(pins, ("script",))
        script = dict(path=captures.raw_path(pins["script"]["path"]), sha256=pins["script"]["sha256"])
        g5 = in_process(data, pins["captures"], source)
        t0 = time.monotonic()
        rows = live(data, script, a.jobs)
    except (captures.CaptureError, EB.BenchError) as e:
        print("REFUSED: %s" % e)
        return 2
    if not same_truck(rows, g5):
        print("REFUSED: the pushes are not the ones that G5 judges")
        return 2
    print("%d pushes in %.0f s, %d side by side" % (len(rows), time.monotonic() - t0, a.jobs))
    if a.out:
        with open(a.out, "w", encoding="utf-8", newline="\n") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(FIELDS)
            w.writerows(rows)
    show(rows, g5)
    ok, caught = passed(rows), True
    if a.can_fail:
        print()
        caught = can_fail(data, script, a.jobs)
    print("\nRESULT: the old script in real time: %s%s" % (
        "within the limits" if ok else "NOT within the limits", "" if not a.can_fail else "; can-fail %s" % ("all caught" if caught else "NOT all caught")))
    return 0 if ok and caught else 1


if __name__ == "__main__":
    sys.exit(main())
