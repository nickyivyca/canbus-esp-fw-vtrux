"""The checks of gene/ and of the VCM's generator command against the truck.

  C1 receiver  0x471 as each receive rule predicts it, against the measured
               one: in blocked starts (each VCM command answered with zero by
               the inhibitor) and in free starts (no answers)
  C2 torque    the torque's answer to the command, in free starts
  C3 request   the VCM model on the truck's own 0x054, one start request at a
               time, beside what the truck's VCM commanded: the outcome, every
               stage's torque and length, and the time to the next request
  C8 count     0x5A0 in the same requests: how its B0 bit 2, B1, B2 and B5
               change, and how long after the change of 0x051 that goes with it
  C9 fault     what the VCM does as its fault flag comes up, 0x617 B7 0xCA:
               the stop of a running engine, beside the model's on the truck's
               own 0x054, and no start request while the flag is up
  C4 latch     what follows a repeated counter
  C5 state     0x053 shows the B0 of 0x051 that is in force in the inverter;
               and which frames are gone with the inverter's fuse out. Every
               0x053 comes 1 to 2 ms after the VCM's 0x051, so after the
               inhibitor's answer where that came 0.4 ms after it. So C5 does
               not tell a counter rule from the newest frame: C1 does

  C6 speed     the scale and the zero of 0x054, against the shaft's position
               and the ECM's speed (gene_speed.py)
  C7 zero      the zero of the VCM's speed reference, 0x051 B3-B4, from the
               values that the VCM sets (gene_speed.py)

    python3.13 -B shared/models/fidelity/gene_check.py [--can-fail] [--write]

How close a model must be is a project's spec, and no spec has marks for these
models yet. So C1 to C4, C8 and C9 judge nothing: they print the model's figure beside
the captures' range, IN RANGE or OUTSIDE, or its difference from the truck's.
The findings are about the truck, not about a model: C5's two, C3's, that the
VCM asks no more after 101 failed starts, C6's, that 0x054 reads 0x7FFF when
the shaft is still, C7's, that the reference has the same zero, C8's, that 0x5A0
B5 counts the failed starts, and C9's, that a fault stops the engine, is counted
as a failed start and holds the requests. They HOLD or do NOT HOLD.

--can-fail: a mutant is caught when one of its figures is further from the
unchanged model's than the captures' own range is wide. In C3, when one of its
figures is further from the truck's than the unchanged model's ever is, by more
than two cycles or 8 counts. In C8, when 0x5A0 changes otherwise than on the
truck, or by more than two cycles sooner or later than the truck's ever does. In C9, when the stop has other
values, or a time further from the truck's than the unchanged model's ever is,
by more than two cycles. This shows that the measure sees the change. When
a spec has marks, judge the mutants by them. The findings get changed captures,
and must then not hold.

The captures are pinned in gene/pins.json and vcm/pins.json, and captures.py
reads them: from the CAN log archive, or as a raw file where the archive does
not hold the log. The powertrain bus is found by content. The figures measured
in them are in each folder's reference.json, and every run measures them again.
--write writes the reference files.

Exit 0: the figures are the reference's, the findings hold and every mutant is
caught. 1: not so. 2: refused, not the pinned files. 3: VOID, no such event.

Torque is in counts, with 0x8000 as 0 (DBC: vtrux-powertrain-experimental for
0x051; 0x471 is 0.125 Nm a count in epri-pt-bus). Three to four minutes: the
raw files are parsed whole, and the longest has 615 MB.
"""

import argparse
import collections
import json
import math
import os
import statistics as st
import sys
from bisect import bisect_left, bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity import gene_speed as SP          # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402
from vtrux_models.gene import Gene, receivers as RX         # noqa: E402
from vtrux_models.gene import gene as GM                    # noqa: E402
from vtrux_models.vcm import GenCommand, VCM                # noqa: E402
from vtrux_models.vcm import gen_command as GC              # noqa: E402
from vtrux_models.vcm import speed_loop as SL               # noqa: E402

STEP = 0.010                            # the harness's pass
PHASES = (0.0, 0.0025, 0.005, 0.0075)   # of the inverter's tick, not known
IDS = (0x051, 0x053, 0x054, 0x471, 0x5A0, 0x617, 0x644)
IDS_READ = frozenset(IDS) | captures.PT_ANCHORS     # what a frames pin covers
IDS_ECM = SP.OBD_ANCHORS | SP.VEHICLE_ONLY | {SP.ECM_ID}    # and for C6
FREE, HELD, MIRRORED = "free", "blocked, B0 0x08", "blocked, B0 0x0B"
KINDS = (HELD, MIRRORED, FREE)
RULES = {"answer_b0": True}             # switched off by a can-fail


# --------------------------------------------------------------------------
# the captures
# --------------------------------------------------------------------------

def read_capture(name, cap):
    """{id: [(t, data)]} of the powertrain bus of a pinned capture, by time.
    With C6 among its checks, 0x0C9 of the OBD bus is there too, where it has
    one. Times are of the UTC day: gene_speed.flat() has a grid on the clock."""
    ecm = "C6" in cap["for"]
    c = captures.read(name, cap, IDS_READ | (IDS_ECM if ecm else set()))
    # of the day: a float holds a UTC time to 0.24 us only, and C7's 0.3 s of 30
    # frames then falls on either side
    buses, t0 = {}, (c.t0_us or 0) % 86400000000 / 1e6
    for t, bus, i, d in c.frames():
        buses.setdefault(bus, {}).setdefault(i, []).append((t0 + t, d))
    pt = buses[c.pt_bus()[0]]
    # a log can have a frame earlier than the one before it
    out = {i: sorted(pt.get(i, []), key=_t) for i in IDS}
    obd = SP.obd_bus(buses) if ecm else None
    out[SP.ECM_ID] = sorted(buses[obd].get(SP.ECM_ID, []), key=_t) if obd else []
    return out


def _t(x):
    return x[0]


def win(series, a, b):
    return series[bisect_left(series, a, key=_t):bisect_right(series, b, key=_t)]


def cmd(d):
    return (d[1] | d[2] << 8) - 32768


def fb(d):
    return (d[0] | d[1] << 8) - 32768


def tag_answers(frames, max_gap=0.005):
    """(t, data, answer). An answer has zero torque and the last VCM frame's
    counter plus one, comes within max_gap of it, and the next frame repeats
    its counter."""
    out, prev = [], None
    for k, (t, d) in enumerate(frames):
        ans = (prev is not None and cmd(d) == 0 and t - prev[0] < max_gap
               and (d[5] & 15) == ((prev[1][5] + 1) & 15) and k + 1 < len(frames)
               and (frames[k + 1][1][5] & 15) == (d[5] & 15))
        out.append((t, d, ans))
        if not ans:
            prev = (t, d)
    return out


def requests(tag, level=100, join=0.5):
    """[(start, end, kind)]: each run of VCM commands above `level`. kind is
    one of KINDS, or "mixed" when some commands had answers."""
    runs = []
    for t, d, ans in tag:
        if ans or cmd(d) < level:
            continue
        if runs and t - runs[-1][1] < join:
            runs[-1][1] = t
        else:
            runs.append([t, t])
    out = []
    for a, b in runs:
        w = win(tag, a, b)
        b0 = [d[0] for _, d, ans in w if ans]
        vcm = len(w) - len(b0)
        if vcm < 20:
            continue
        kind = FREE if not b0 else "mixed"
        if len(b0) > 0.9 * vcm:
            kind = {(0x08,): HELD, (0x0B,): MIRRORED}.get(tuple(set(b0)), "mixed")
            if not RULES["answer_b0"]:
                kind = MIRRORED
        out.append((a, b, kind))
    return out


# --------------------------------------------------------------------------
# the models on a capture's frames
# --------------------------------------------------------------------------

def lagged(timeline, times, tau):
    """a rule's timeline through a first-order lag, at `times`"""
    y, k, cur, last, out = 0.0, 0, 0.0, None, []
    for t in times:
        while k < len(timeline) and timeline[k][0] <= t:
            tk, v = timeline[k]
            if last is not None:
                y = cur + (y - cur) * math.exp(-(tk - last) / tau)
            last, cur, k = tk, v, k + 1
        if last is not None:
            y = cur + (y - cur) * math.exp(-(t - last) / tau)
            last = t
        out.append(y)
    return out


def held_at(timeline, times):
    """the timeline's value at each of `times`"""
    out, k = [], bisect_right(timeline, times[0], key=_t) if times else 0
    for t in times:
        while k < len(timeline) and timeline[k][0] <= t:
            k += 1
        out.append(timeline[k - 1][1] if k else 0)
    return out


def run_gene(receiver, frames, end, phase, speed):
    """The inverter on a capture's 0x051, through its port, and on the shaft at the
    capture's speed (0x054): {id: [(t, d)]}."""
    clock = Clock(frames[0][0] + phase - STEP)
    g, k, out = Gene(clock, receiver), 0, {}
    n = bisect_left(speed, clock.now(), key=_t)
    g.set_input("shaft_rpm", 0.0)
    while clock.now() < end:
        clock.advance(STEP)
        while k < len(frames) and frames[k][0] <= clock.now():
            g.ports["pt"].deliver(Frame(frames[k][0], 0x051, frames[k][1]))
            k += 1
        while n < len(speed) and speed[n][0] <= clock.now():
            g.set_input("shaft_rpm", float((speed[n][1][0] | speed[n][1][1] << 8) - GM.SPEED_ZERO))
            n += 1
        g.step()
        g.emit()
        for f in g.ports["pt"].drain():
            out.setdefault(f.arb_id, []).append((f.t, f.data))
    return out


def rule_makers():
    def ticks(cls, **kw):
        return lambda: [cls(tick=0.010, phase=p, **kw) for p in PHASES]
    return {"counter": lambda: [RX.CounterValidating()],
            "counter, tolerant": lambda: [RX.CounterValidating(tolerant=True)],
            "counter, then tick": ticks(RX.CounterValidatingLastWins),
            "per frame": lambda: [RX.PerFrame()],
            "last wins": ticks(RX.LastWins)}


GENES = {"Gene counter": "counter", "Gene per_frame": "per_frame", "Gene last": "last"}
OLD_MODE = "0x053 from the engine"      # a mutant: Gene as it was before D5
# what the can-fail needs caught: in blocked starts, and in free ones
NOT_BLOCKED = ("per frame", "last wins", "Gene per_frame", "Gene last")


def predict(frames, times, times53, end, speed):
    """{model: ([0x471 at times, per phase], [share of 0x053 in mode 3])}"""
    out = {}
    for name, make in rule_makers().items():
        tq, on = [], []
        for m, s in zip(make(), make()):
            for t, d, ans in frames:
                m.deliver(t, d, ans)
                # the same rule on B0: its value in the place of the torque
                s.deliver(t, bytes((d[0], d[0], 0x80, d[3], d[4], d[5])), ans)
            m.finish(end), s.finish(end)
            tq.append(lagged(m.timeline, times, GM.TORQUE_LAG_S))
            on.append(share([v == 0x0B for v in held_at(s.timeline, times53)]))
        out[name] = tq, on
    for name, rec in GENES.items():
        tq, on = [], []
        for p in PHASES:
            sent = run_gene(rec, [x[:2] for x in frames], end, p, speed)
            tq.append(held_at([(t, fb(d)) for t, d in sent[0x471]], times))
            on.append(share([mode(d) == 3 for _, d in win(sent[0x053], times53[0], end)]
                            if times53 else []))
        out[name] = tq, on
    was, Gene.mode = Gene.mode, lambda g: GM.MODE_ON if g.rpm > 0 else GM.MODE_OFF
    try:
        sent = [run_gene("counter", [x[:2] for x in frames], end, p, speed) for p in PHASES]
    finally:
        Gene.mode = was
    out[OLD_MODE] = out["Gene counter"][0], [
        share([mode(d) == 3 for _, d in win(x[0x053], times53[0], end)] if times53 else [])
        for x in sent]
    out["deaf (mutant)"] = [[0.0] * len(times)], [0.0]
    return out


def mode(d):
    return d[0] >> 4 & 7


def share(flags):
    return st.fmean(flags) if flags else None


def rms(p, o):
    return math.sqrt(st.fmean((x - y) ** 2 for x, y in zip(p, o)))


# --------------------------------------------------------------------------
# measures: one function for captures and models
# --------------------------------------------------------------------------

def step_times(frames, series, a):
    """ms from a command's step to 50 % and 90 % of it on `series`: for the
    first stage, and for the step to the crank stage."""
    out = {}
    first = cmd(frames[0][1])
    peak = max(cmd(d) for _, d in frames)
    steps = [("stage1", a, 0, first)]
    if peak > 1.5 * first:
        steps.append(("crank", [t for t, d in frames if cmd(d) > 0.9 * peak][0],
                      first, peak))
    for name, t0, lo, hi in steps:
        for q in (50, 90):
            lim = lo + (hi - lo) * q / 100.0
            hit = [t for t, v in win(series, t0, t0 + 0.3) if v >= lim]
            out["%s_t%d_ms" % (name, q)] = (hit[0] - t0) * 1e3 if hit else None
    out["peak_ratio"] = max(v for _, v in series) / peak
    return out


STAGES = ("s1", "p1", "d1", "p2", "d2")
SAME = 8                                # counts: a level moves by this at a time
PEAKS = 40                              # and the two peaks differ by less


def ref_of(d):
    return (d[3] | d[4] << 8) - SP.ZERO


def request_shape(vcm, status, a):
    """The start request that begins at `a`, from the VCM's own 0x051 and its
    0x644, on the truck or in the model; None when it has not all five stages.
    The request ends well ("caught") when the speed reference goes to 1000."""
    w = [(t - a, d) for t, d in win(vcm, a, a + 11)]
    # a missed VCM frame leaves our answer to it in the list, alone
    w = [x for i, x in enumerate(w) if not 0 < i < len(w) - 1
         or x[1][0] == 0x0B or w[i - 1][1][0] != 0x0B or w[i + 1][1][0] != 0x0B]
    lv, last = [], None                 # (start, first value, highest value)
    for t, d in w:
        v = max(cmd(d), 0)
        if last is None or abs(v - last) > SAME:
            lv.append([t, v, v])
        last = v
        lv[-1][2] = max(lv[-1][2], v)
        if len(lv) == 6:
            break
    v = [x[1] for x in lv]
    if (len(v) < 6 or v[5] or abs(v[1] - v[3]) > PEAKS or v[1] < 1.5 * v[0]
            or not 0 < v[2] < v[1]):
        return None
    end, f = lv[5][0], {}
    for i, n in enumerate(STAGES):
        f[n + "_counts"], f[n + "_s"] = v[i], lv[i + 1][0] - lv[i][0]
    f["torque_ends_s"], f["highest_counts"] = end, max(lv[1][2], lv[3][2])
    refs = [r for t, d in w if end < t < end + 0.1 for r in (ref_of(d),)]
    f["caught"] = 1000 in refs
    seq = []
    for t, d in w:
        if t < end + 0.1 and ref_of(d) not in seq[-1:]:
            seq.append(ref_of(d))
    f["refs"] = seq
    x = [t - a - end for t, d in win(status, a + 0.05, a + 8) if d[6] != 0x90]
    f["x644_off_after_s"] = x[0] if x else None
    f["b0_off_after_s"] = f["back_counts"] = f["next_after_b0_s"] = None
    f["load_after_s"] = f["load_counts"] = None
    if f["caught"]:
        neg = [t for t, d in w if t >= end and cmd(d) < -100]
        f["load_after_s"] = neg[0] - end if neg else None
        near = [cmd(d) for t, d in w if end + 0.95 < t < end + 1.05]
        f["load_counts"] = st.median(near) if near else None
        return f
    # three frames in a row: the witness can miss two VCM frames together
    k = next((i for i, (t, d) in enumerate(w) if t > end
              and len(w) - i > 2 and all(x[1][0] != 0x0B for x in w[i:i + 3])), None)
    if k is not None:
        off = w[k][0]
        f["b0_off_after_s"] = off - end
        f["back_counts"] = min(cmd(d) for t, d in w[k:k + 6])
        nxt = [t for t, d in w[k:] if d[0] == 0x0B]
        f["next_after_b0_s"] = nxt[0] - off if nxt else None
    return f


FIGURES = tuple(n + u for u in ("_counts", "_s") for n in STAGES) + (
    "torque_ends_s", "b0_off_after_s", "back_counts", "next_after_b0_s",
    "x644_off_after_s", "load_after_s", "load_counts")


def count_shape(x5a0, a, f):
    """0x5A0 in the request that begins at `a` with the figures `f`: the values
    each byte takes, from just before the request until 1 s after a catch, or
    until B0 of 0x051 has gone back; and the time of a change after the change
    of 0x051 that goes with it. None: not whole in the capture."""
    end = a + f["torque_ends_s"]
    if not f["caught"] and f["b0_off_after_s"] is None:
        return None
    off = None if f["caught"] else end + f["b0_off_after_s"]
    w = [x for x in win(x5a0, a - 0.15, end + 1.0 if f["caught"] else off + 0.15)
         if len(x[1]) == 8]
    if not w or w[0][0] >= a:
        return None
    first = max(i for i, (t, _d) in enumerate(w) if t < a)
    out, when = {}, {}
    for name, get in COUNT_PARTS.items():
        seq = []
        for t, d in w[first:]:
            if get(d) not in seq[-1:]:
                seq.append(get(d))
                when[name, len(seq)] = t
        out[name] = seq
    d2 = end - f["d2_s"]
    marks = {"request": (("B2", 2), a), "d2": (("B2", 3), d2), "torque ends": (("B2", 4), end)}
    if off is not None:
        marks["count"] = ("B5", 2), off
    out["late_s"] = {k: when[x] - t if x in when else None for k, (x, t) in marks.items()}
    return out


COUNT_PARTS = {"B0 bit 2": lambda d: d[0] >> 2 & 1, "B1": lambda d: d[1],
               "B2": lambda d: d[2], "B5": lambda d: d[5]}


def same_count(truck, model):
    """0x5A0 takes the same values in the model as on the truck."""
    return model is not None and all(truck[k] == model[k] for k in COUNT_PARTS)


def model_request(speed, a, peak, seconds, failed=0):
    """The model's request at `a`, on the truck's 0x054, after `failed` starts
    that failed."""
    clock = Clock(-0.5)
    v = VCM(clock, gen_command=GenCommand(start_at=0.5, peak=peak, failed_starts=failed))
    speed = [(t - a, d) for t, d in win(speed, a - 0.6, a + seconds)]
    got, k = {0x051: [], 0x644: [], 0x5A0: []}, 0
    while clock.now() < seconds:
        clock.advance(STEP)
        while k < len(speed) and speed[k][0] <= clock.now():
            v.ports["pt"].deliver(Frame(speed[k][0], 0x054, speed[k][1]))
            k += 1
        v.step()
        v.emit()
        for f in v.ports["pt"].drain():
            if f.arb_id in got:
                got[f.arb_id].append((f.t, f.data))
    first = next((t for t, d in got[0x051] if d[0] == 0x0B), None)
    f = request_shape(got[0x051], got[0x644], first) if first is not None else None
    if f is not None:
        f["x5a0"] = count_shape(got[0x5A0], first, f)
    return f


def c3_requests(r, tag):
    """[(kind, truck's figures, model's, {mutant: figures})], and the number
    of requests left out because they have not all five stages in the capture.
    The highest peak picks the model's levels. The mutants run on each 12th
    blocked request and on every other one."""
    vcm, out, n, left_out = [x[:2] for x in tag if not x[2]], [], 0, 0
    for a, _b, kind in requests(tag):
        truck = request_shape(vcm, r[0x644], a)
        if truck is None or not win(r[0x054], a, a + 1):
            left_out += 1
            continue
        truck["x5a0"] = count_shape(r[0x5A0], a, truck)
        what = "caught" if truck["caught"] else "failed" if kind == FREE else "blocked"
        secs = truck["torque_ends_s"] + 1.2 if truck["caught"] else 10.6
        run = r[0x054], a, max(GC.LEVELS[0][0], min(GC.LEVELS[-1][0], truck["highest_counts"])), secs, (
            truck["x5a0"]["B5"][0] if truck["x5a0"] else 0)
        muts = {}
        if what != "blocked" or n % 12 == 0:
            for m, change in list(VCM_MUTANTS.items()) + list(COUNT_MUTANTS.items()):
                undo = change()
                try:
                    muts[m] = model_request(*run)
                finally:
                    undo()
        n += what == "blocked"
        out.append((what, truck, model_request(*run), muts))
    return out, left_out


def give_up(r, tag):
    """The highest 0x5A0 B5 at a request's start, and for how long after the
    count came to 101 the VCM still sent 0x051, and asked no more."""
    b5 = [(t, d[5]) for t, d in r[0x5A0] if len(d) > 5]
    starts = [a for a, _b, _k in requests(tag)]
    at = [x[-1][1] for a in starts for x in (win(b5, a - 0.5, a),) if x]
    full = [t for t, n in b5 if n >= GC.GIVE_UP]
    if not full:
        return None
    end = max(t for t, n in b5 if n >= GC.GIVE_UP)
    return {"highest_count_at_a_request": max(at),
            "requests_after": sum(full[0] < a < end for a in starts),
            "quiet_s": end - full[0]}


def analyse(name, cap):
    """Every figure of one capture, and of the models on its frames."""
    r = read_capture(name, cap)
    ecm = r.pop(SP.ECM_ID)
    out = {"name": name, "count": {"%03X" % i: len(v) for i, v in r.items()},
           "fuse_out": not r[0x471]}
    if out["fuse_out"]:
        return out
    tag = tag_answers(r[0x051])
    if "C9" in cap["for"]:
        out["c9"] = fault_stops(r, tag)
    if "C3" in cap["for"]:
        out["c3"], out["c3_left_out"] = c3_requests(r, tag)
        out["c7"] = SP.held_references([x[:2] for x in tag if not x[2]])
        out["give_up"] = give_up(r, tag)
        x = [t for t, _ in r[0x5A0]]
        out["x5a0_gap_ms"] = st.median(b - a for a, b in zip(x, x[1:])) * 1e3
        out["x5a0_dlc"] = sorted({len(d) for _, d in r[0x5A0]})
    if "C6" in cap["for"]:
        out["c6"] = SP.measure(r[0x054], ecm)
        out["c6_mutants"] = {m: SP.measure(r[0x054], ecm, f) for m, f in SP.MUTANTS.items()}
    if "C1" not in cap["for"]:
        return out
    out["c1"], out["c2"] = [], []
    for a, b, kind in requests(tag):
        if kind == "mixed":
            continue
        w = win(r[0x471], a, b)
        times, obs = [t for t, _ in w], [fb(d) for _, d in w]
        x53 = win(r[0x053], a + 0.2, b)
        frames = win(tag, a - 0.3, b)
        rec = {"kind": kind, "mean": st.fmean(obs), "peak": max(obs),
               "mode3": share([mode(d) == 3 for _, d in x53]), "n53": len(x53),
               "models": {}}
        for m, (tq, on) in predict(frames, times, [t for t, _ in x53], b, r[0x054]).items():
            rec["models"][m] = [(st.fmean(p), max(p), rms(p, obs)) for p in tq], on
        out["c1"].append(rec)
        if kind == FREE:
            out["c2"].append(torque_answer(r, frames, a, b))
    out["c4"] = latch_figures(r, tag)
    return out


FAULT_RUN = 0xCA
STOP_FIGURES = ("x644_on_s", "x644_off_s", "ref_100_s", "ref_0_s", "count_s")


def fault_runs(x617):
    """[(first, last, the frame before, or None)] of each run of 0xCA on 0x617
    B7, with no gap over 1 s"""
    out, prev = [], None
    for t, d in x617:
        if d[7] == FAULT_RUN:
            if prev and prev[1][7] == FAULT_RUN and t - prev[0] < 1.0:
                out[-1][1] = t
            else:
                out.append([t, t, prev if prev and t - prev[0] < 1.0 else None])
        prev = t, d
    return out


def stop_shape(vcm, status, x5a0, off):
    """What follows as B0 of 0x051 leaves 0x0B at `off` with a fault, up to 4 s
    on, on the truck or in the model. Times are from `off`."""
    w = [(t - off, d) for t, d in win(vcm, off - 0.1, off + 4.0)]
    after = [x for x in w if x[0] >= 0]
    on = [t - off for t, d in win(status, off - 0.02, off + 4.0) if d[6] == 0x90]
    b5 = [(t - off, d[5]) for t, d in win(x5a0, off - 0.15, off + 4.0)]
    up = next((t for (_t0, n), (t, m) in zip(b5, b5[1:]) if m != n), None)

    def first(rpm):
        return next((t for t, d in after if ref_of(d) == rpm), None)
    return {"b0_after": sorted({d[0] for _t, d in after}),
            "torque_after": rng([cmd(d) for _t, d in after]),
            "torque_before": next((cmd(d) for t, d in reversed(w) if t < 0), None),
            "refs": [k for i, k in enumerate([ref_of(d) for _t, d in after])
                     if not i or k != ref_of(after[i - 1][1])],
            "x644_on_s": on[0] if on else None, "x644_off_s": on[-1] if on else None,
            "ref_100_s": first(100), "ref_0_s": first(0), "count_s": up,
            "count_up_by": b5[-1][1] - b5[0][1] if b5 else None}


def model_stop(speed, a, off, peak):
    """The model's stop on the truck's 0x054, with the request at `a` and the
    fault at `off`; None when it does not catch or does not stop."""
    clock = Clock(-0.5)
    v = VCM(clock, gen_command=GenCommand(start_at=0.5, peak=peak,
                                          fault_at=off - a + 0.5))
    speed = [(t - a, d) for t, d in win(speed, a - 0.6, off + 4.5)]
    got, k = {0x051: [], 0x644: [], 0x5A0: []}, 0
    while clock.now() < off - a + 4.5:
        clock.advance(STEP)
        while k < len(speed) and speed[k][0] <= clock.now():
            v.ports["pt"].deliver(Frame(speed[k][0], 0x054, speed[k][1]))
            k += 1
        v.step()
        v.emit()
        for f in v.ports["pt"].drain():
            if f.arb_id in got:
                got[f.arb_id].append((f.t, f.data))
    at = next((t for t, d in got[0x051] if t >= off - a - 0.02 and d[0] != 0x0B), None)
    return None if at is None else stop_shape(got[0x051], got[0x644], got[0x5A0], at)


def fault_stops(r, tag):
    """C9 of one capture: each fault that came up with the engine running, and
    the VCM's start requests while a fault is up."""
    vcm = [x[:2] for x in tag if not x[2]]
    asked = [a for a, _b, _k in requests(tag)]
    out = {"runs": 0, "frames": 0, "crank_frames": 0, "stops": [], "not_whole": 0}
    for first, last, before in fault_runs(r[0x617]):
        out["runs"] += 1
        w = win(vcm, first, last)
        out["frames"] += len(w)
        out["crank_frames"] += sum(cmd(d) > 100 for _t, d in w)
        if before is None or not any(d[0] == 0x0B for _t, d in win(vcm, first - 0.5, first)):
            continue
        off = next((t for t, d in win(vcm, first - 0.5, first + 0.5) if d[0] != 0x0B), None)
        start = [a for a in asked if off and a < off]
        if not start:
            out["not_whole"] += 1
            continue
        a = start[-1]
        peak = max(cmd(d) for _t, d in win(vcm, a, a + 3))
        run = r[0x054], a, off, max(GC.LEVELS[0][0], min(GC.LEVELS[-1][0], peak))
        muts = {}
        for m, change in STOP_MUTANTS.items():
            undo = change()
            try:
                muts[m] = model_stop(*run)
            finally:
                undo()
        out["stops"].append({"truck": dict(stop_shape(vcm, r[0x644], r[0x5A0], off),
                                           b0_after_flag_s=off - first),
                             "model": model_stop(*run), "mutants": muts})
    return out


def torque_answer(r, frames, a, b):
    w = win(r[0x471], a - 0.05, b)
    times, obs = [t for t, _ in w], [fb(d) for _, d in w]
    on = [x[:2] for x in win(frames, a, b)]
    tl = [(t, cmd(d)) for t, d, _ in frames]
    fit = min((rms(lagged([(t + dl / 1e3, v) for t, v in tl], times, ta / 1e3), obs), dl, ta)
              for dl in range(0, 21) for ta in range(4, 31, 2))
    out = {"truck": step_times(on, list(zip(times, obs)), a),
           "fit": {"rms": fit[0], "delay_ms": fit[1], "lag_ms": fit[2]}, "gene": {}}
    for what, (lag, sign, late) in GENE_MUTANTS.items():
        was, GM.TORQUE_LAG_S = GM.TORQUE_LAG_S, GM.TORQUE_LAG_S * lag
        try:
            out["gene"][what] = []
            for p in PHASES:
                fr = [(t + late, d) for t, d, _ in frames]
                sent = run_gene("counter", fr, b, p, r[0x054])[0x471]
                s = [sign * x for x in held_at([(t, fb(d)) for t, d in sent], times)]
                f = step_times(on, list(zip(times, s)), a)
                f["rms"] = rms(s, obs)
                out["gene"][what].append(f)
        finally:
            GM.TORQUE_LAG_S = was
    return out


GENE_MUTANTS = {"Gene": (1, 1, 0.0), "the lag five times as long": (5, 1, 0.0),
                "the torque's sign": (1, -1, 0.0), "60 ms late": (1, 1, 0.060)}


def latch_figures(r, tag):
    c, times = r[0x051], [t for t, _ in r[0x471]]
    rep = [y[0] for x, y in zip(c, c[1:])
           if (x[1][5] & 15) == (y[1][5] & 15) and y[0] - x[0] < 0.05]
    wait = [times[i] - t for t in rep for i in (bisect_right(times, t),) if i < len(times)]
    out = {"repeats": len(rep), "wait_ms": max(wait) * 1e3 if wait else None, "gene": {}}
    for on in (False, True):
        g = Gene(Clock(), latch_on_dup=on)
        for t, d in win(c, rep[0] - 2.0, c[-1][0]) if rep else ():
            g.ports["pt"].deliver(Frame(t, 0x051, d))
            if g.latched:
                break
        out["gene"]["on" if on else "off"] = g.latched
    return out


# --------------------------------------------------------------------------
# the changes to the VCM model, for C3
# --------------------------------------------------------------------------

def _set(obj, name, value):
    def do():
        was = getattr(obj, name)
        setattr(obj, name, value)
        return lambda: setattr(obj, name, was)
    return do


def _stage(name, *new):
    def do():
        was = GC.STAGES[name]
        GC.STAGES[name] = tuple(w if n is None else n for w, n in zip(was, new))
        return lambda: GC.STAGES.__setitem__(name, was)
    return do


VCM_MUTANTS = {
    "the speed not heard": _set(GC.GenCommand, "hear", lambda self, data: None),
    "p1 to 300 rpm": _set(GC, "P1_RPM", 300),
    "p2 to 650 rpm": _set(GC, "P2_RPM", 650),
    "caught at 1000 rpm": _set(GC, "CAUGHT_RPM", 1000),
    "peaks of 0.45 s": _set(GC, "PEAK_S", 0.45),
    "one row of levels": _set(GC, "LEVELS", tuple((p,) + GC.LEVELS[5][1:] for p in (1600, 1842))),
    "the next request after 4.9 s": _set(GC, "WAIT_S", 4.9),
    "no torque back": _set(GC, "BACK_CMD", 0),
    "B0 0x08 as the torque ends": _stage("held", 0x08, None, None),
    "0x644 follows the torque": _stage("held", None, None, 0xF0),
    "the load at once": _set(GC, "RAMP", -1e6),
    "a load of 400 counts": _set(SL, "IDLE_NM", tuple(-50.0 for _v in SL.IDLE_NM)),
}


def _bytes(name, *new):
    def do():
        was = GC.COUNT_BYTES[name]
        GC.COUNT_BYTES[name] = new
        return lambda: GC.COUNT_BYTES.__setitem__(name, was)
    return do


def _count_at(stage):
    """the count goes up as `stage` begins, and not as B0 goes back"""
    def advance(self, t, _was=GC.GenCommand._advance):
        n, before = self.failed_starts, self.stage
        _was(self, t)
        self.failed_starts = n + (self.stage == stage != before)
    return _set(GC.GenCommand, "_advance", advance)


COUNT_MUTANTS = {
    "B5 stands still": _count_at(None),
    "B5 up as the torque ends": _count_at("held"),
    "B5 up at a catch too": _count_at("run"),
    "B5 up as a request begins": _count_at("s1"),
    "0x5A0 at 5 Hz": _set(GC, "COUNT_EVERY", 20),
    "B0 bit 2 from the request": _bytes("s1", 0x06, 0, 1),
    "B1 always 0": _bytes("held", 0x02, 0, 4),
    "B2 stays 2 after a failure": _bytes("held", 0x02, 1, 2),
}


def _no_drop(self, t, _was=GC.GenCommand._next_stage):
    return None if self.stage == "run" else _was(self, t)


def _uncounted(self, t, _was=GC.GenCommand._advance):
    n, before = self.failed_starts, self.stage
    _was(self, t)
    if before == "dropped":
        self.failed_starts = n


STOP_MUTANTS = {
    "the fault stops nothing": _set(GC.GenCommand, "_next_stage", _no_drop),
    "0x644 0.3 s after B0": _set(GC, "CUT_S", 0.3),
    "0x644 without the stop": _stage("dropped", None, None, 0xF0),
    "a stop of 2.1 s": _set(GC, "PEAK_S", 0.4),
    "the reference to 0 at once": _stage("dropped", None, 0, None),
    "the stop not counted": _set(GC.GenCommand, "_advance", _uncounted),
    "torque after the stop": _set(GC.GenCommand, "torque", lambda self, t: -200),
}


# --------------------------------------------------------------------------
# the report
# --------------------------------------------------------------------------

def rng(v):
    v = [x for x in v if x is not None]
    return [round(min(v), 3), round(max(v), 3)] if v else None


def show(r):
    if r is None:
        return "none"
    return "..".join("%.2f" % x if abs(x) < 30 and x != int(x) else "%d" % round(x) for x in r)


def where(m, r):
    if m is None or r is None:
        return "SAME" if m is r else "OUTSIDE"
    return "IN RANGE" if r[0] <= m[0] and m[1] <= r[1] else "OUTSIDE"


def caught(model, mutant, cap):
    if (model is None) != (mutant is None):
        return True
    if model is None:
        return False
    width = cap[1] - cap[0] if cap else 0.0
    return max(abs(mutant[0] - model[0]), abs(mutant[1] - model[1])) > width


class Report(object):
    def __init__(self, can_fail):
        self.can_fail = can_fail
        self.n = self.missed = 0

    def mutant(self, what, hits):
        if not self.can_fail:
            return
        self.n += 1
        self.missed += not hits
        print("    %s  can-fail, %s: %s" % ("ok  " if hits else "FAIL", what,
                                            "caught" if hits else "SURVIVED"))


C2_KEYS = ("stage1_t50_ms", "stage1_t90_ms", "crank_t50_ms", "crank_t90_ms", "peak_ratio")


OUTCOMES = ("blocked", "failed", "caught")


def all_held(res):
    return sum((r["c7"] for r in res if "c7" in r), collections.Counter())


def measured(res):
    """What reference.json holds, for gene/ and for vcm/."""
    c1 = [c for r in res for c in r.get("c1", ())]
    c2 = [c for r in res for c in r.get("c2", ())]
    c3 = [c for r in res for c in r.get("c3", ())]
    gave = {r["name"]: {k: rng([v]) for k, v in r["give_up"].items()}
            for r in res if r.get("give_up")}
    by = {k: [c for c in c1 if c["kind"] == k] for k in KINDS}
    gene = {
        "C1": {k: {"requests": len(v), "x471_mean_counts": rng([c["mean"] for c in v]),
                   "x471_peak_counts": rng([c["peak"] for c in v])} for k, v in by.items()},
        "C2": dict({k: rng([c["truck"][k] for c in c2]) for k in C2_KEYS},
                   **{"fit_" + k: rng([c["fit"][k] for c in c2])
                      for k in ("rms", "delay_ms", "lag_ms")}),
        "C4": {r["name"]: {"repeats": r["c4"]["repeats"],
                           "longest_wait_for_0x471_ms": rng([r["c4"]["wait_ms"]])}
               for r in res if "c4" in r},
        "C6": SP.figures([r["c6"] for r in res if "c6" in r]),
        "C5": {"x053_frames": {k: sum(c["n53"] for c in v) for k, v in by.items()},
               "x053_share_in_mode_3": {k: rng([c["mode3"] for c in v]) for k, v in by.items()},
               "frames_with_the_fuse_out": {r["name"]: r["count"] for r in res if r["fuse_out"]}},
    }
    vcm = {"C3": {k: dict({f: rng([t[f] for w, t, _m, _x in c3 if w == k]) for f in FIGURES},
                          requests=sum(w == k for w, *_ in c3)) for k in OUTCOMES},
           "C3 give-up": gave,
           "C7": SP.reference_figures(all_held(res)),
           "C8": dict({k: count_figures([t["x5a0"] for w, t, _m, _x in c3 if w == k])
                       for k in OUTCOMES},
                      x5a0_gap_ms=rng([r.get("x5a0_gap_ms") for r in res]),
                      x5a0_dlc=sorted({n for r in res for n in r.get("x5a0_dlc", ())})),
           "C3 left out": sum(r.get("c3_left_out", 0) for r in res),
           "C9": stop_figures([r["c9"] for r in res if "c9" in r])}
    return {"gene": gene, "vcm": vcm}


def report_c1_c5(res, ref, rep):
    c1 = [c for r in res for c in r.get("c1", ())]
    print("\nC1 receiver: 0x471 in counts. C5 state: share of 0x053 with OperationMode 3")
    print("  (each model: lowest..highest over the requests and the tick's phases)")
    for kind in KINDS:
        recs, figs = [c for c in c1 if c["kind"] == kind], {}
        truck = ref["C1"][kind]
        tm, tp = truck["x471_mean_counts"], truck["x471_peak_counts"]
        ts = ref["C5"]["x053_share_in_mode_3"][kind]
        print("  %s: %d requests. Truck: mean %s, peak %s, mode 3 %s" % (
            kind, len(recs), show(tm), show(tp), show(ts)))
        for m in recs[0]["models"]:
            p = [x for c in recs for x in c["models"][m][0]]
            figs[m] = (rng([x[0] for x in p]), rng([x[1] for x in p]),
                       rng([x for c in recs for x in c["models"][m][1]]))
            print("    %-21s mean %-13s peak %-13s rms median %-5.0f mode 3 %s" % (
                m, show(figs[m][0]), show(figs[m][1]), st.median(x[2] for x in p),
                show(figs[m][2])))
        base = figs["counter"]
        for m in (("deaf (mutant)",) if kind == FREE else NOT_BLOCKED):
            rep.mutant("C1 " + m, caught(base[0], figs[m][0], tm)
                       or caught(base[1], figs[m][1], tp))
        g = figs["Gene counter"][2]
        print("    0x053 of Gene against the truck's: %s" % where(g, ts))
        if kind != HELD:                # there the engine is off, and the mode 0
            rep.mutant("C5 " + OLD_MODE, where(figs[OLD_MODE][2], ts) == "OUTSIDE")
        if kind != MIRRORED:            # there both senders have B0 0x0B
            for m in (("deaf (mutant)",) if kind == FREE else ("last wins",)):
                rep.mutant("C5 " + m, caught(base[2], figs[m][2], ts))


def report_c2(res, ref, rep):
    c2 = [c for r in res for c in r.get("c2", ())]
    print("\nC2 torque answer, %d free starts" % len(c2))
    fig = {m: {k: rng([p[k] for c in c2 for p in c["gene"][m]]) for k in C2_KEYS + ("rms",)}
           for m in GENE_MUTANTS}
    for k in C2_KEYS:
        print("    %-15s truck %-14s Gene %-14s %s" % (
            k, show(ref["C2"][k]), show(fig["Gene"][k]), where(fig["Gene"][k], ref["C2"][k])))
    print("    rms against 0x471: Gene %s counts. The best delay and lag for the truck: "
          "%s ms and %s ms, rms %s" % (show(fig["Gene"]["rms"]), *(
              show(ref["C2"]["fit_" + k]) for k in ("delay_ms", "lag_ms", "rms"))))
    for m in list(GENE_MUTANTS)[1:]:
        rep.mutant("C2 " + m, any(caught(fig["Gene"][k], fig[m][k], ref["C2"][k])
                                  for k in C2_KEYS))


def off_by(truck, model):
    """{figure: model less truck} of one request, or None: another outcome"""
    if model is None or truck["caught"] != model["caught"]:
        return None
    return {k: model[k] - truck[k] if None not in (model[k], truck[k]) else None
            for k in FIGURES}


def finding_give_up(gave):
    """The VCM asks at a count of 100, and at 101 it asks no more."""
    return bool(gave) and all(
        g["highest_count_at_a_request"] == GC.GIVE_UP - 1 and not g["requests_after"]
        and g["quiet_s"] > 60 for g in gave)


def report_c3(res, ref, rep):
    c3 = [c for r in res for c in r.get("c3", ())]
    print("\nC3 the VCM's request, the model on the truck's 0x054, one request at a time")
    print("  left out, not whole in the capture: %d" % ref["C3 left out"])
    worst = {}
    for kind in OUTCOMES:
        reqs = [(t, m) for w, t, m, _x in c3 if w == kind]
        diffs = [off_by(t, m) for t, m in reqs]
        same = [d for d in diffs if d]
        print("  %s: %d requests, %d end the same in the model, %d with the same speed references" % (
            kind, len(reqs), len(same), sum(m is not None and t["refs"] == m["refs"] for t, m in reqs)))
        for k in FIGURES:
            d = [x[k] for x in same if x[k] is not None]
            if not d:
                continue
            worst[kind, k] = max(map(abs, d))
            print("    %-18s truck %-13s model %-13s model less truck: median %+.3f, %+.3f to %+.3f" % (
                k, show(ref["C3"][kind][k]), show(rng([m[k] for _t, m in reqs if m])),
                st.median(d), min(d), max(d)))
    for m in VCM_MUTANTS:
        hit = []
        for kind, t, _m, muts in c3:
            if m in muts:
                d = off_by(t, muts[m])
                hit += ["outcome"] if d is None else [
                    k for k, x in d.items() if x is not None
                    and abs(x) > worst.get((kind, k), 0) + (0.02 if k.endswith("_s") else SAME)]
        rep.mutant("C3 " + m, bool(hit))
    gave = [r["give_up"] for r in res if r.get("give_up")]
    holds = finding_give_up(gave)
    print("    the VCM asks no more after 101 failed starts, %d captures (then %s s with no request): %s" % (
        len(gave), show(rng([g["quiet_s"] for g in gave])), "HOLDS" if holds else "DOES NOT HOLD"))
    for what, kw in (("one request more", dict(requests_after=1)),
                     ("a give-up at 100", dict(highest_count_at_a_request=99)),
                     ("the capture ends at once", dict(quiet_s=5))):
        rep.mutant("C3 " + what, not finding_give_up([dict(gave[0], **kw)] + gave[1:]))
    return holds


LATE = ("request", "d2", "torque ends", "count")


def count_figures(shapes):
    """0x5A0 in requests of one outcome."""
    got = [x for x in shapes if x]
    return {"requests": len(got), "not_whole": len(shapes) - len(got),
            "values": {k: sorted({"-".join(map(str, x[k])) for x in got}) for k in COUNT_PARTS
                       if k != "B5"},
            "count_up_by": sorted({x["B5"][-1] - x["B5"][0] for x in got}),
            "late_s": {k: rng([x["late_s"].get(k) for x in got]) for k in LATE}}


def finding_count(c3):
    """B5 goes up by one in each request that failed, blocked or not, within
    0.2 s after B0 of 0x051 goes back to 0x08, and in no request that caught."""
    got = [(w, t["x5a0"]) for w, t in c3 if t["x5a0"]]
    return {w for w, _x in got} == set(OUTCOMES) and all(
        len(x["B5"]) == 1 if w == "caught" else
        x["B5"][1:] == [x["B5"][0] + 1] and 0 <= x["late_s"]["count"] < 0.2 for w, x in got)


def report_c8(res, ref, rep):
    c3 = [c for r in res for c in r.get("c3", ())]
    truck, worst = ref["C8"], {}
    print("\nC8 the count of failed starts: 0x5A0 in the same requests")
    print("  a frame each %s ms (the model: %d)" % (
        show(truck["x5a0_gap_ms"]), round(GC.COUNT_EVERY * GC.PERIOD_S * 1e3)))
    for kind in OUTCOMES:
        reqs = [(t["x5a0"], m and m["x5a0"]) for w, t, m, _x in c3 if w == kind and t["x5a0"]]
        print("  %s: %d requests, %d not whole in the capture; 0x5A0 takes the same values in %d" % (
            kind, len(reqs), truck[kind]["not_whole"], sum(same_count(t, m) for t, m in reqs)))
        for k in LATE:
            v = truck[kind]["late_s"][k]
            if v:
                worst[kind, k] = v[1]
                print("    after %-12s truck %.3f to %.3f s, model %.3f to %.3f s" % (
                    k, *v, *rng([m["late_s"][k] for _t, m in reqs if m])))
    for m in COUNT_MUTANTS:
        rep.mutant("C8 " + m, any(
            not same_count(t["x5a0"], muts[m] and muts[m]["x5a0"])
            or any(v is not None and not -0.02 <= v <= worst[kind, k] + 0.02
                   for k, v in muts[m]["x5a0"]["late_s"].items())
            for kind, t, was, muts in c3
            if m in muts and t["x5a0"] and same_count(t["x5a0"], was and was["x5a0"])))
    pairs = [(w, t) for w, t, _m, _x in c3]
    holds = finding_count(pairs)
    print("    B5 counts each failed start as B0 goes back, and no caught one: %s" % (
        "HOLDS" if holds else "DOES NOT HOLD"))

    def changed(kind, **kw):
        i = next(i for i, (w, t) in enumerate(pairs) if w == kind and t["x5a0"])
        t = pairs[i][1]
        return pairs[:i] + [(kind, dict(t, x5a0=dict(t["x5a0"], **kw)))] + pairs[i + 1:]
    for what, kind, kw in (("one blocked start not counted", "blocked", dict(B5=[3])),
                           ("one caught start counted", "caught", dict(B5=[3, 4])),
                           ("one start counted twice", "failed", dict(B5=[3, 5])),
                           ("one count 1 s late", "failed", dict(late_s={"count": 1.0}))):
        rep.mutant("C8 " + what, not finding_count(changed(kind, **kw)))
    return holds


STOP_SAME = ("b0_after", "torque_after", "refs", "count_up_by")


def stop_figures(c9):
    """What the captures show of a fault, for reference.json."""
    t = [x["truck"] for c in c9 for x in c["stops"]]
    return dict({k: sum(c[k] for c in c9) for k in ("runs", "frames", "crank_frames", "not_whole")},
                stops=len(t), refs=sorted({"-".join(map(str, x["refs"])) for x in t}),
                b0_after=sorted({b for x in t for b in x["b0_after"]}),
                torque_after=rng([v for x in t for v in x["torque_after"]]),
                count_up_by=sorted({x["count_up_by"] for x in t}),
                **{k: rng([x[k] for x in t])
                   for k in ("b0_after_flag_s", "torque_before") + STOP_FIGURES})


def finding_fault(c9):
    """A fault that comes up with the engine running takes B0 to 0x08 within
    0.3 s of the first 0xCA, with no torque after it, and counts one more
    failed start; and no start is asked for while a fault is up."""
    t = [x["truck"] for c in c9 for x in c["stops"]]
    return len(t) >= 5 and all(
        x["b0_after"] == [0x08] and x["torque_after"] == [0, 0] and x["count_up_by"] == 1
        and abs(x["b0_after_flag_s"]) < 0.3 for x in t) and not any(
        c["crank_frames"] for c in c9) and sum(c["frames"] for c in c9) > 1000


def report_c9(res, ref, rep):
    c9, truck = [r["c9"] for r in res if "c9" in r], ref["C9"]
    stops = [x for c in c9 for x in c["stops"]]
    print("\nC9 a VCM fault, 0x617 B7 0xCA: the VCM stops a running engine")
    print("  %d times 0xCA, %d of them with the engine running and its request in the capture (%d more "
          "without the request)" % (truck["runs"], truck["stops"], truck["not_whole"]))
    print("  B0 leaves 0x0B %s s after the first 0xCA (0x617 comes each 0.25 s)" % show(truck["b0_after_flag_s"]))
    same = sum(x["model"] is not None and all(x["truck"][k] == x["model"][k] for k in STOP_SAME)
               for x in stops)
    print("  B0, torque, references and count the same in the model: %d of %d" % (same, len(stops)))
    worst = {}
    for k in STOP_FIGURES:
        d = [x["model"][k] - x["truck"][k] for x in stops
             if x["model"] and None not in (x["model"][k], x["truck"][k])]
        worst[k] = max(map(abs, d)) if d else 0.0
        print("    %-11s after B0: truck %s, model %s, model less truck %s" % (
            k, show(truck[k]), show(rng([x["model"][k] for x in stops if x["model"]])), show(rng(d))))
    for m in STOP_MUTANTS:
        rep.mutant("C9 " + m, any(
            y is None or any(x["model"] and x["model"][k] != y[k] for k in STOP_SAME)
            or any((y[k] is None) != (x["truck"][k] is None)
                   or y[k] is not None and abs(y[k] - x["truck"][k]) > worst[k] + 0.02 for k in STOP_FIGURES)
            for x in stops for y in (x["mutants"][m],)))
    holds = finding_fault(c9)
    print("    the VCM stops the engine, counts it, and asks for none in %d frames with the fault up: %s" % (
        truck["frames"], "HOLDS" if holds else "DOES NOT HOLD"))
    i = next(i for i, c in enumerate(c9) if c["stops"])

    def changed(**kw):
        s = c9[i]["stops"]
        return c9[:i] + [dict(c9[i], stops=[dict(s[0], truck=dict(s[0]["truck"], **kw))] + s[1:])] + c9[i + 1:]
    for what, other in (("one stop with torque after it", changed(torque_after=[-20, 0])),
                        ("one stop not counted", changed(count_up_by=0)),
                        ("one stop 1 s late", changed(b0_after_flag_s=1.0)),
                        ("one stop with B0 0x0B after it", changed(b0_after=[0x08, 0x0B])),
                        ("one crank frame with the fault up", [dict(c9[0], crank_frames=1)] + c9[1:]),
                        ("too few stops", [dict(c, stops=c["stops"][:0]) for c in c9])):
        rep.mutant("C9 " + what, not finding_fault(other))
    return holds


def report_c4(res, rep):
    print("\nC4 latch")
    for r in res:
        c = r.get("c4")
        if not c or not c["repeats"]:
            continue
        print("    %-9s %6d repeated counters; the next 0x471 came within %.1f ms each time. "
              "Gene latches: %s; with latch_on_dup: %s" % (
                  r["name"], c["repeats"], c["wait_ms"], c["gene"]["off"], c["gene"]["on"]))
        rep.mutant("C4 the latch on, %s" % r["name"], c["gene"]["on"] != c["gene"]["off"])


def finding_state(c1):
    """0x053's OperationMode is 0 in every frame of a request whose answers
    had B0 0x08, and 3 in every frame of the others."""
    return bool(c1) and all(c["n53"] > 0 and c["mode3"] == (0 if c["kind"] == HELD else 1)
                            for c in c1) and {c["kind"] for c in c1} == set(KINDS)


def finding_fuse(counts):
    """No 0x053, 0x054 or 0x471 with the fuse out, with the VCM's 0x051,
    0x617 and 0x644 on the bus."""
    return bool(counts) and all(
        not (c["053"] or c["054"] or c["471"]) and c["051"] and c["617"] and c["644"]
        for c in counts)


def report_c5(res, rep):
    c1 = [c for r in res for c in r.get("c1", ())]
    out = [r["count"] for r in res if r["fuse_out"]]
    into = [r["count"] for r in res if "c1" in r]
    state, fuse = finding_state(c1), finding_fuse(out)
    print("\nC5 findings")
    print("    0x053 follows our B0 where we answer, else the VCM's, %d of %d requests: %s" % (
        sum(c["mode3"] == (0 if c["kind"] == HELD else 1) for c in c1), len(c1),
        "HOLDS" if state else "DOES NOT HOLD"))
    print("    0x053 goes with the inverter's fuse, %d captures: %s" % (
        len(out), "HOLDS" if fuse else "DOES NOT HOLD"))

    def changed(kind, **kw):
        k = next(i for i, c in enumerate(c1) if c["kind"] == kind)
        return c1[:k] + [dict(c1[k], **kw)] + c1[k + 1:]
    n = next(c["n53"] for c in c1 if c["kind"] == HELD)
    rep.mutant("C5 one 0x053 in mode 3 in one held request",
               not finding_state(changed(HELD, mode3=1.0 / n)))
    rep.mutant("C5 one 0x053 in mode 0 in one free start",
               not finding_state(changed(FREE, mode3=0.95)))
    rep.mutant("C5 no 0x053 in one request", not finding_state(changed(HELD, n53=0, mode3=None)))
    rep.mutant("C5 the answer's B0 not looked at",
               not finding_state([dict(c, kind=FREE if c["kind"] == FREE else MIRRORED) for c in c1]))
    rep.mutant("C5 a capture with the fuse in", not finding_fuse(out + into[:1]))
    return state and fuse


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    try:
        caps = {}
        for m in ("gene", "vcm"):
            for name, c in REF.load_pins(m)["captures"].items():
                was = caps.setdefault(name, dict(c, **{"for": []}))
                if captures.check_pin(name, was) != captures.check_pin(name, c):
                    raise REF.Refused("%s is pinned differently by two models" % name)
                was["for"] = was["for"] + c["for"]
        names = list(caps)

        def one(i):
            try:
                return analyse(names[i], caps[names[i]])
            except (REF.Refused, captures.CaptureError, captures.BusUnresolved) as e:
                return str(e)
        res = pmap(one, len(names), jobs=10)
        bad = [r for r in res if isinstance(r, str)]
        if bad:
            raise REF.Refused("; ".join(bad))
    except (REF.Refused, captures.CaptureError) as e:
        print("REFUSED: %s" % e)
        return 2
    print("%d captures, each its pin" % len(res))
    for r in res:
        print("    %-26s %s" % (r["name"], r["count"]))
    kinds = {c["kind"] for r in res for c in r.get("c1", ())}
    if kinds != set(KINDS):
        print("VOID: no request of kind %s" % ", ".join(sorted(set(KINDS) - kinds)))
        return 3
    ref = json.loads(json.dumps(measured(res)))
    differs = []
    for m, figures in ref.items():
        path = REF.ref_path(m)
        if a.write:
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(REF.dumps(figures))
            print("wrote %s (sha256 %s); pin it in %s/pins.json" % (path, REF.sha256_file(path), m))
            continue
        problems = REF.check_json(m)
        if problems:
            print("REFUSED: %s" % "; ".join(problems))
            return 2
        with open(path, encoding="utf-8") as f:
            differs += ["%s: %s" % (m, x) for x in REF.diff(json.load(f), figures)]
    print("the captures' figures against reference.json: %s" % (
        "written" if a.write else "the same" if not differs else "%d differ: %s" % (
            len(differs), "; ".join(differs[:5]))))
    rep = Report(a.can_fail)
    report_c1_c5(res, ref["gene"], rep)
    report_c2(res, ref["gene"], rep)
    gives_up = report_c3(res, ref["vcm"], rep)
    gives_up = report_c8(res, ref["vcm"], rep) and gives_up
    gives_up = report_c9(res, ref["vcm"], rep) and gives_up
    report_c4(res, rep)
    holds = report_c5(res, rep) and gives_up
    c6 = [r for r in res if "c6" in r]
    holds = SP.report([r["c6"] for r in c6], {m: [r["c6_mutants"][m] for r in c6]
                                              for m in SP.MUTANTS}, rep) and holds
    holds = SP.report_reference(ref["vcm"]["C7"], all_held(res), rep) and holds
    ok = holds and not differs and not rep.missed
    print("\nRESULT: gene and VCM command checks: figures %s, findings %s%s" % (
        "differ" if differs else "as pinned", "hold" if holds else "DO NOT HOLD",
        ", can-fail %d of %d caught" % (rep.n - rep.missed, rep.n) if a.can_fail else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
