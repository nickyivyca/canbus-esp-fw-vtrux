"""The checks of gene/ and of the VCM's generator command against the truck.

  C1 receiver  0x471 as each receive rule predicts it, against the measured
               one: in blocked starts (each VCM command answered with zero by
               the inhibitor) and in free starts (no answers)
  C2 torque    the torque's answer to the command, in free starts
  C3 request   the stages, lengths and spacing of the VCM's start request
  C4 latch     what follows a repeated counter
  C5 state     0x053 shows the B0 of 0x051 that is in force in the inverter;
               and which frames are gone with the inverter's fuse out. Every
               0x053 comes 1 to 2 ms after the VCM's 0x051, so after the
               inhibitor's answer where that came 0.4 ms after it. So C5 does
               not tell a counter rule from the newest frame: C1 does

    python3.13 -B shared/models/fidelity/gene_check.py [--can-fail] [--write]

How close a model must be is a project's spec, and no spec has marks for these
models yet. So C1 to C4 judge nothing: they print the model's figure beside
the captures' range, IN RANGE or OUTSIDE. C5's two findings are about the
truck, not about a model. They HOLD or do NOT HOLD.

--can-fail: a mutant is caught when one of its figures is further from the
unchanged model's than the captures' own range is wide. This shows that the
measure sees the change. When a spec has marks, judge the mutants by them. The
findings of C5 get changed captures, and must then not hold.

The captures are pinned by sha256 in gene/pins.json and vcm/pins.json, and the
figures measured in them in each folder's reference.json, which every run
measures again. The files are in reverse-it: in CANLogs/VtruxLogs by base
name, or under projects/vtrux/notes/artifacts/. Each holds the powertrain bus
only. --write writes the reference files.

Exit 0: the figures are the reference's, the findings hold and every mutant is
caught. 1: not so. 2: refused, not the pinned files. 3: VOID, no such event.

Torque is in counts, with 0x8000 as 0 (DBC: vtrux-powertrain-experimental for
0x051; 0x471 is 0.125 Nm a count in epri-pt-bus). About 20 s.
"""

import argparse
import hashlib
import json
import math
import os
import statistics as st
import subprocess
import sys
import threading
from bisect import bisect_left, bisect_right

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402
from vtrux_models.gene import Gene, receivers as RX         # noqa: E402
from vtrux_models.gene import gene as GM                    # noqa: E402
from vtrux_models.vcm import GenCommand, VCM                # noqa: E402
from vtrux_models.vcm import gen_command as GC              # noqa: E402

STEP = 0.010                            # the harness's pass
PHASES = (0.0, 0.0025, 0.005, 0.0075)   # of the inverter's tick, not known
IDS = (0x051, 0x053, 0x054, 0x471, 0x617, 0x644)
FREE, HELD, MIRRORED = "free", "blocked, B0 0x08", "blocked, B0 0x0B"
KINDS = (HELD, MIRRORED, FREE)
RULES = {"answer_b0": True}             # switched off by a can-fail


# --------------------------------------------------------------------------
# the captures
# --------------------------------------------------------------------------

def read_capture(path):
    """(sha256, {id: [(t, data)]}) from one read of the file."""
    asc = path.endswith(".asc")
    ids = "|".join("%X" % i for i in IDS)
    pat = (r" 0?(%s) +(Rx|Tx) " if asc else r" 0?(%s)#") % ids
    g = subprocess.Popen(["grep", "-aE", pat], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE)
    h, broke = hashlib.sha256(), []

    def feed():
        try:
            with open(path, "rb") as f:
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
                    g.stdin.write(b)
        except OSError as e:
            broke.append(e)
        finally:
            g.stdin.close()
    th = threading.Thread(target=feed)
    th.start()
    out = {i: [] for i in IDS}
    for line in g.stdout:
        f = line.split()
        if asc:
            t, i = float(f[0]), int(f[2], 16)
            d = bytes(int(x, 16) for x in f[6:6 + int(f[5])])
        else:
            a, b = f[2].split(b"#")
            t, i = float(f[0].strip(b"()")), int(a, 16)
            d = bytes.fromhex(b.decode())
        out[i].append((t, d))
    th.join()
    if broke or g.wait() not in (0, 1):
        raise REF.Refused("%s: read error %s" % (path, broke))
    for v in out.values():
        v.sort(key=_t)
    return h.hexdigest(), out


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


def run_gene(receiver, frames, end, phase):
    """The inverter on a capture's 0x051, through its port: {id: [(t, d)]}."""
    clock = Clock(frames[0][0] + phase - STEP)
    g, k, out = Gene(clock, receiver), 0, {}
    while clock.now() < end:
        clock.advance(STEP)
        while k < len(frames) and frames[k][0] <= clock.now():
            g.ports["pt"].deliver(Frame(frames[k][0], 0x051, frames[k][1]))
            k += 1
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
# what the can-fail needs caught: in blocked starts, and in free ones
NOT_BLOCKED = ("per frame", "last wins", "Gene per_frame", "Gene last")


def predict(frames, times, times53, end):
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
            sent = run_gene(rec, [x[:2] for x in frames], end, p)
            tq.append(held_at([(t, fb(d)) for t, d in sent[0x471]], times))
            on.append(share([mode(d) == 3 for _, d in win(sent[0x053], times53[0], end)]
                            if times53 else []))
        out[name] = tq, on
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


def request_shape(vcm, status, a, b):
    """One start request, from the VCM's own 0x051 and its 0x644."""
    v = [(t, cmd(d)) for t, d, *_ in win(vcm, a, b)]
    peak = max(x for _, x in v)
    crank = [t for t, x in v if x > 0.9 * peak] if peak > 1.5 * v[0][1] else []
    dip = [x for t, x in v if crank and crank[0] < t < crank[-1] and x < 0.5 * peak]
    # B0 0x0B ends at three frames in a row without it: where the witness
    # missed a VCM frame, the lone answer is taken for the VCM's
    last, off = a, 0
    for t, d, *_ in win(vcm, a, a + 30):
        off = 0 if d[0] == 0x0B else off + 1
        if off == 3:
            break
        if not off:
            last = t
    neg = [t for t, d, *_ in win(vcm, b, b + 5) if cmd(d) < -20]
    left = [t for t, d in win(status, a + 0.05, a + 8) if d[6] != 0x90]
    return {"stage1_counts": v[0][1], "peak_counts": peak, "torque_on_s": b - a + STEP,
            "crank_starts_s": crank[0] - a if crank else None,
            "crank_ends_s": crank[-1] - a if crank else None,
            "dip_counts": min(dip) if dip else None, "last_counts": v[-1][1],
            "b0_0B_s": last - a + STEP if last - a < 29 else None,
            "negative_after_s": neg[0] - a if neg else None,
            "x644_0x90_after_torque_s": left[0] - b if left else None}


def requests_shape(tag, status):
    out, prev = [], None
    vcm = [x for x in tag if not x[2]]
    for a, b, kind in requests(tag):
        f = request_shape(vcm, status, a, b)
        near = prev and prev[1] != FREE and a - prev[0] < 15
        f.update(kind=kind, spacing_s=a - prev[0] if near else None)
        out.append(f)
        prev = (a, kind)
    return out


def analyse(name, cap, places):
    """Every figure of one capture, and of the models on its frames."""
    (rel, want), = cap["files"]
    sha, r = read_capture(captures.locate_log(rel, places)[0])
    if sha != want:
        raise REF.Refused("%s: sha256 %s, pinned %s" % (rel, sha[:16], want[:16]))
    out = {"name": name, "count": {"%03X" % i: len(v) for i, v in r.items()}}
    if not r[0x471]:                        # the fuse is out
        return out
    tag = tag_answers(r[0x051])
    out["c3"] = requests_shape(tag, r[0x644])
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
        for m, (tq, on) in predict(frames, times, [t for t, _ in x53], b).items():
            rec["models"][m] = [(st.fmean(p), max(p), rms(p, obs)) for p in tq], on
        out["c1"].append(rec)
        if kind == FREE:
            out["c2"].append(torque_answer(r, frames, a, b))
    out["c4"] = latch_figures(r, tag)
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
                sent = run_gene("counter", fr, b, p)[0x471]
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
# the VCM model's own request, for C3
# --------------------------------------------------------------------------

def vcm_request(command=None, cranking=None):
    """The figures of the model's request; `command` and `cranking` are a
    mutant's."""
    was = GC.GenCommand.command, GC.CRANKING
    try:
        if command:
            GC.GenCommand.command = lambda self, el: command(
                el - self.start_at, *was[0](self, el))
        if cranking:
            GC.CRANKING = cranking
        clock = Clock()
        v, got = VCM(clock, gen_command=GenCommand()), {0x051: [], 0x644: []}
        for _ in range(4000):
            clock.advance(STEP)
            v.step()
            v.emit()
            for f in v.ports["pt"].drain():
                if f.arb_id in got:
                    got[f.arb_id].append((f.t, f.data))
    finally:
        GC.GenCommand.command, GC.CRANKING = was
    out = requests_shape([x + (False,) for x in got[0x051]], got[0x644])
    # nothing answers here, so a second request is told by its spacing alone
    t = [a for a, _b, _k in requests([x + (False,) for x in got[0x051]])]
    for i, f in enumerate(out):
        f["spacing_s"] = t[i] - t[i - 1] if i else None
    return out


def _between(lo, hi, new):
    return lambda el, *old: new if lo <= el < hi else old


VCM_MUTANTS = {
    "the first stage at 500 counts": dict(command=_between(0, 1, (500, -1, 0x0B))),
    "a request of 3 s": dict(command=_between(0, 3, (328, -1, 0x0B))),
    "a crank stage": dict(command=_between(0.7, 1, (1800, -1, 0x0B))),
    "a second request after 9.6 s": dict(command=_between(9.6, 10.6, (328, -1, 0x0B))),
    "no request": dict(command=lambda el, *old: (0, -1, 0x08)),
    "0x644 without the crank state": dict(cranking=0xF0),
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


def measured(res):
    """What reference.json holds, for gene/ and for vcm/."""
    c1 = [c for r in res for c in r.get("c1", ())]
    c2 = [c for r in res for c in r.get("c2", ())]
    c3 = [c for r in res for c in r.get("c3", ())]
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
        "C5": {"x053_frames": {k: sum(c["n53"] for c in v) for k, v in by.items()},
               "x053_share_in_mode_3": {k: rng([c["mode3"] for c in v]) for k, v in by.items()},
               "frames_with_the_fuse_out": {r["name"]: r["count"] for r in res if "c1" not in r}},
    }
    keys = [k for k in c3[0] if k != "kind"] if c3 else []
    vcm = {"C3": {kind: dict({k: rng([c[k] for c in c3 if (c["kind"] == FREE) == (kind == FREE)
                                      and c["kind"] != "mixed"]) for k in keys},
                             requests=sum((c["kind"] == FREE) == (kind == FREE) for c in c3))
                  for kind in (FREE, "blocked")}}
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
            print("    %-19s mean %-13s peak %-13s rms median %-5.0f mode 3 %s" % (
                m, show(figs[m][0]), show(figs[m][1]), st.median(x[2] for x in p),
                show(figs[m][2])))
        base = figs["counter"]
        for m in (("deaf (mutant)",) if kind == FREE else NOT_BLOCKED):
            rep.mutant("C1 " + m, caught(base[0], figs[m][0], tm)
                       or caught(base[1], figs[m][1], tp))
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


def report_c3(ref, rep):
    def figures(**kw):
        s = vcm_request(**kw)
        return {k: rng([x[k] for x in s]) for k in keys}
    keys = [k for k in ref["C3"][FREE] if k != "requests"]
    mod = figures()
    print("\nC3 the VCM's request: %d blocked, %d free" % (
        ref["C3"]["blocked"]["requests"], ref["C3"][FREE]["requests"]))
    for k in keys:
        b, f = ref["C3"]["blocked"][k], ref["C3"][FREE][k]
        print("    %-25s model %-11s truck: free %-12s %-9s blocked %-12s %s" % (
            k, show(mod[k]), show(f), where(mod[k], f), show(b), where(mod[k], b)))
    for what, kw in VCM_MUTANTS.items():
        s = figures(**kw)
        rep.mutant("C3 " + what, any(caught(mod[k], s[k], ref["C3"][FREE][k]) for k in keys))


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
    out = [r["count"] for r in res if "c1" not in r]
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
                if caps.setdefault(name, c)["files"] != c["files"]:
                    raise REF.Refused("%s is pinned differently by two models" % name)
        canlogs, logs = captures.default_places()
        places = canlogs, os.path.join(os.path.dirname(logs), "notes", "artifacts")
        names = list(caps)

        def one(i):
            try:
                return analyse(names[i], caps[names[i]], places)
            except (REF.Refused, captures.CaptureError) as e:
                return str(e)
        res = pmap(one, len(names), jobs=8)
        bad = [r for r in res if isinstance(r, str)]
        if bad:
            raise REF.Refused("; ".join(bad))
    except (REF.Refused, captures.CaptureError) as e:
        print("REFUSED: %s" % e)
        return 2
    print("%d captures, each its pinned file" % len(res))
    for r in res:
        print("    %-10s %s" % (r["name"], r["count"]))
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
    report_c3(ref["vcm"], rep)
    report_c4(res, rep)
    holds = report_c5(res, rep)
    ok = holds and not differs and not rep.missed
    print("\nRESULT: gene and VCM command checks: figures %s, findings %s%s" % (
        "differ" if differs else "as pinned", "hold" if holds else "DO NOT HOLD",
        ", can-fail %d of %d caught" % (rep.n - rep.missed, rep.n) if a.can_fail else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
