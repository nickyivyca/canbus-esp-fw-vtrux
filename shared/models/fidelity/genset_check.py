"""The checks of the generator set: the VCM's speed loop, the inverter's torque
limit and the engine, connected (vtrux_models/genset.py), against the truck.

  G1 idle      the VCM's command at reference 1000 and a closed throttle
  G2 load      its command under load
  G3 starts    a start, all three models by themselves
  G4 stalls    what the VCM sends as the engine stalls
  G5 script    the old smog script itself between the VCM and the inverter: the
               speed at which each push ends, and the cycle time
  G6 overheat  the three times that the hot generator made less torque than the
               VCM asked for: the VCM's command, and the speed 1 and 2 s after the
               set is let go

    python3.13 -B shared/models/fidelity/genset_check.py [--only PART ...] [--can-fail]
    python3.13 -B shared/models/fidelity/genset_check.py --pin NAMES.json

HOW IT IS DRIVEN. G1 and G2 give the VCM the truck's speed, reference and
throttle reading over stretches of 30 s. The reading is 0x395 B7, the VCM's copy on the
powertrain bus of what the ECM reads. The loop is never set back to the truck's
command. In G4 the VCM hears the truck's speed. In G3 nothing comes from the truck
but the peak of its crank torque.

G5 runs CANsmog/generator_runner.py of reverse-it, the source that drove the truck,
pinned by its sha256 in vcm/loop_pins.json. It gets a stand-in for python-can, and
nothing else in it changes but the edge and the cap, which changed during the drive
(SCRIPT). Its frames are the inverter's 0x051. The share of the fuel, the state with extra
fuel and the cylinder mode are the truck's (fuel_state.py). A cycle runs from the truck's end of one push to the end of the next. A first push
runs from the script's first frame. A push that ended because the VCM asked for power is
left out. Each starts at the truck's speed, after 2 s with the
shaft held at it.

G6 gives the truck's reference and throttle reading, and the torque that the truck's
generator made as `brake_limit_nm` while it fell short. The truck's VCM moves the
throttle by what it sees, and a logged throttle cannot do that. So a long run on its own
drifts off, and it is printed but not judged.

LIMITS are gen-inhibit's, approved by the user: G1's and G5's on 2026-12-28 (Q136,
Q141). G2's, G3's, G4's and G6's are provisional (user, 2026-12-29, Q150): they were
set after the model was measured. G3 is judged at an idle speed of 750 rpm.

THE HALVES are the ones of the loop's tuning, and not those of engine/pins.json. The
sessions take turns in order of time. The loop's figures were tuned on the fit half, and G1
and G2 are judged on the check half. The logs of the fit half are pinned, and no check reads them
for G1 or G2. The overheat test and the smog pass were in neither. The inverter's
answer near zero torque was fitted on the smog pass's ramps, so G5's cycle time is not
independent of it.

--can-fail changes one figure of the models at a time and runs the check that it belongs
to, which must then fail.

Exit 0 all within their limits, 1 not, 2 refused.
"""

import argparse
import hashlib
import json
import os
import sys
import time
import types

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.engine import engine as EN                # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity.engine_check import hold, lin     # noqa: E402
from vtrux_models.fidelity.fuel_state import FUEL_ID, fuel_flow, fuel_state     # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402
from vtrux_models.gene import gene as GM                    # noqa: E402
from vtrux_models.genset import GenSet                      # noqa: E402
from vtrux_models.vcm import GenCommand, VCM                # noqa: E402
from vtrux_models.vcm import gen_command as GC              # noqa: E402
from vtrux_models.vcm import speed_loop as SL               # noqa: E402

PINS = os.path.join(os.path.dirname(HERE), "vcm", "loop_pins.json")
IDS = {0x051, 0x054, 0x471, 0x395, 0x0C9, 0x3D1, 0x644, 0x5A0}
SCRIPT_FILE = "projects/vtrux/CANsmog/generator_runner.py"
JOBS = 12
N, Q, CMD, REF, B0, APP, CUT, FOUR, CRANK, COUNT, FUEL, EXTRA = range(12)
SMOG = "vtrux_20260617_193900_T"
# segment: the script's lower edge and its cap there, raw
SCRIPT = {**{SMOG + str(t): (32420, 33110) for t in (15, 17, 18, 19, 20, 22, 23)},
          SMOG + "25": (32320, 33090), SMOG + "28": (32400, 33090),
          SMOG + "29": (32410, 33095), SMOG + "30": (32430, 33100)}
FIRST = 32420                   # the script's first command of a push, raw
ZERO = 32768
BINS = range(700, 2750, 50)     # rpm: of G1
IDLE_NM = 1.0                   # Nm: G1's limit
END_RPM, CYCLE = 50, 0.20       # G5's limits
PROVISIONAL = "provisional (user, 2026-12-29, Q150)"     # G2, G3, G4 and G6
LOAD = ((15, 70), (30, 90))     # G2: within this (Nm), at least this share (%)
MOVES, MOVING = 15, ((30, 75),)  # and this while the throttle moves (counts in 1 s)
START_IDLE = 750.0              # rpm: G3 is judged at this idle speed
STALL_S = 0.05                  # G4: each time within this
HOT_NM, HOT_RPM = (15, 80), (450, 90)   # G6: the share of the commands within
                                # this, and of the speeds after 1 s


# --------------------------------------------------------------------------
# the captures, on a grid of 10 ms
# --------------------------------------------------------------------------

def grid(recs, channels):
    """[rows of N ... EXTRA] of each run of the engine in one log. The fuel by
    fuel_state.py where the log's pin has FUEL_ID, else by the cut-off bit"""
    d = recs["data"].copy().view("u1").reshape(-1, 8).astype(float)

    def of(can_id, bus="pt"):
        m = (recs["id"] == can_id) & np.isin(recs["bus"], channels[bus])
        o = np.argsort(recs["t"][m], kind="stable")
        return recs["t"][m][o], d[m][o]
    g, q, c, s, k, a = (of(i) for i in (0x054, 0x471, 0x051, 0x644, 0x5A0, 0x395))
    e, x = of(0x0C9, "obd"), of(0x3D1, "obd")
    if min(len(v[0]) for v in (g, q, c, a, e, x)) < 2:
        return []
    t0 = g[0][0]
    at = np.arange(0, (g[0][-1] - t0) / 1e6, 0.01)

    def put(how, v, f, *most):
        return how((v[0] - t0) / 1e6, f(v[1]), at, *most) if len(v[0]) > 1 else np.full(len(at), np.nan)
    y = np.column_stack([
        put(lin, g, lambda b: b[:, 0] + 256 * b[:, 1] - 0x7FFF), put(lin, q, lambda b: (b[:, 0] + 256 * b[:, 1] - ZERO) / 8),
        put(hold, c, lambda b: b[:, 1] + 256 * b[:, 2] - ZERO), put(hold, c, lambda b: b[:, 3] + 256 * b[:, 4] - 0x7FFF),
        put(hold, c, lambda b: b[:, 0]), put(hold, a, lambda b: b[:, 7]), put(hold, x, lambda b: b[:, 2] // 64 % 2),
        put(hold, e, lambda b: b[:, 5] // 4 % 4 == 2), put(hold, s, lambda b: b[:, 6] == 0x90), put(hold, k, lambda b: b[:, 5], 0.6)])
    f = of(FUEL_ID, "obd")
    if len(f[0]):
        share, extra = fuel_state(y[:, N], y[:, APP], y[:, CUT], y[:, FOUR], put(hold, f, fuel_flow, 0.1))
    else:
        share, extra = 1.0 - np.nan_to_num(y[:, CUT]), np.zeros(len(y))
    y = np.column_stack([y, share, extra])
    near = np.convolve(np.nan_to_num(y[:, N]) > 50, np.ones(2001), "same") > 0
    e = np.flatnonzero(np.diff(np.concatenate([[0], near.astype(int), [0]])))
    return [y[a:b] for a, b in zip(e[::2], e[1::2]) if b - a > 700]


def script_source(pin):
    path = os.path.join(captures.raw_path(pin["path"]))
    with open(path, "rb") as f:
        src = f.read()
    if hashlib.sha256(src).hexdigest() != pin["sha256"]:
        raise captures.CaptureError("%s is not its pin" % pin["path"])
    return src


# --------------------------------------------------------------------------
# the models on the truck's inputs
# --------------------------------------------------------------------------

def spans(m):
    e = np.flatnonzero(np.diff(np.concatenate([[0], np.asarray(m).astype(int), [0]])))
    return list(zip(e[::2].tolist(), e[1::2].tolist()))


def loop_rows(z):
    """G1, G2: rows of (speed, truck's command, model's, idle or not,
    the throttle moved by MOVES counts or more in the last second or not), Nm. Of the
    stretches that idle under 1000 rpm all the time, every fifth"""
    ok = np.isfinite(z[:, [N, CMD, REF, B0, APP]]).all(axis=1) & (z[:, B0] == 11) & (z[:, N] > 300) & (z[:, REF] >= 1000) & (z[:, REF] != 1200)
    out = []
    for a, b in spans(ok):
        for i in range(a, b - 299, 3000):
            w, loop = z[i:min(b, i + 3000)], SL.SpeedLoop()
            if i // 3000 % 5 and w[:, N].max() < 1000 and (w[:, REF] == SL.IDLE_REF).all() and w[:, APP].max() <= SL.IDLE_COUNTS:
                continue
            loop._ff = SL.interp(w[0, APP], SL.FF_AT, SL.FF_NM)
            loop._pct = [w[0, APP]] * len(loop._pct)
            loop._err = w[0, N] - w[0, REF]
            loop._sum = loop._ff - w[0, CMD] / 8
            m = [loop.step(r[N], int(r[REF]), r[APP] / SL.COUNTS) for r in w]
            idle = (w[:, REF] == SL.IDLE_REF) & (w[:, APP] <= SL.IDLE_COUNTS)
            moved = np.zeros(len(w), bool)
            moved[100:] = abs(w[100:, APP] - w[:-100, APP]) >= MOVES
            out.append(np.column_stack([w[:, N], w[:, CMD] / 8, m, idle, moved])[300:])
    return np.concatenate(out) if out else np.empty((0, 5))


def running(rpm, torque, between=None, idle=750.0):
    """The set with the engine running and the VCM long past the catch"""
    c = Clock()
    g = GenSet(c, gen_command=dict(start_at=0.0), engine=dict(rpm=rpm, idle_rpm=idle), between=between, extra_fuel=False)
    k = g.vcm.gen_command
    k.stage, k.stage_t, k.rpm = "run", -100.0, int(rpm)
    k.loop._ff = 0.0
    k._ref = SL.IDLE_REF
    g.gene.torque = g.gene.mailbox = torque * 8.0
    return g


def start_figures(t, n, cmd):
    """Of one start, from the first crank torque: s to 200, 500 and 900 rpm for
    good, the highest speed in 2 s, and the speeds after 2 and 4 s"""
    def last_under(v):
        w = np.flatnonzero(n[t < 1.5] < v)
        return t[w[-1]] if len(w) else np.nan
    return (t[np.argmax(n > 200)], last_under(500), last_under(900), n[t < 2].max(), n[np.argmin(abs(t - 2))], n[np.argmin(abs(t - 4))])


def starts(z):
    """G3: (peak in counts, the figures) of each caught start"""
    out = []
    for a, b in spans(np.nan_to_num(z[:, CMD]) >= 1500):
        if a < 60 or a + 500 > len(z) or np.nanmax(z[a - 50:a, CMD]) > 400 or not np.isfinite(z[a - 50:a + 500, N]).all():
            continue
        w = z[a:a + 500]
        if abs(z[a - 50:a, N]).max() < 60 and (w[150:, N] > 400).all() and (w[250:, B0] == 11).all():
            out.append((np.nanmax(w[:60, CMD]), start_figures(np.arange(500) / 100, w[:, N], None)))
    return out


def model_start(peak, idle):
    c = Clock()
    g = GenSet(c, gen_command=dict(start_at=0.5, peak=int(max(1600, min(1842, peak)))), engine=dict(idle_rpm=idle), extra_fuel=False)
    n, t0 = [], None
    while t0 is None or len(n) < 500:
        c.advance(0.01)
        g.run_pass()
        if t0 is None and g.vcm.gen_command.stage == "p1":
            t0 = c.now()
        if t0 is not None:
            n.append(g.engine.rpm)
    return start_figures(np.arange(500) / 100, np.array(n), None)


def stall_times(ref, b0, crank, count):
    """s from the first row: the reference at 100, 0x644 at 0x90, B0 at 0x08, the
    next request; and what the count went up by"""
    def first(m):
        return np.argmax(m) / 100 if np.any(m) else np.nan
    off = first(b0 == 8)
    again = first((b0 == 11) & (np.arange(len(b0)) > (off * 100 if off == off else 1e9)))
    k = count[np.isfinite(count)]
    return first(ref == 100), first(crank == 1), off, again, k.max() - k[0] if len(k) else np.nan


def stalls(z):
    """G4: (truck's times, model's) of each stall, from the first speed under 200"""
    out = []
    run = (z[:, B0] == 11) & (z[:, REF] >= 1000) & (z[:, REF] != 1200)
    for a, b in spans(run & (np.nan_to_num(z[:, N], nan=999) < 260)):
        if a < 200 or a + 1000 > len(z) or not run[a - 100:a].all() or not (z[a - 200:a - 100, N] > 450).all():
            continue
        w = z[a - 10:a + 1000]
        gone = np.flatnonzero(w[:, REF] == 100)
        if not len(gone) or gone[0] > 60:
            back = w[:60, N].min()
            out.append((None, (back,)))
            continue
        c = Clock()
        v = VCM(c, gen_command=GenCommand(start_at=0.0))
        k = v.gen_command
        k.stage, k.stage_t, k._ref = "run", -100.0, 1000
        rows = []
        for r in w:
            v.ports["pt"].deliver(Frame(c.now(), 0x054, (0x7FFF + int(round(np.nan_to_num(r[N])))).to_bytes(2, "little")))
            c.advance(0.01)
            v.step()
            v.emit()
            for f in v.ports["pt"].drain():
                if f.arb_id == 0x051:
                    rows.append([(f.data[3] | f.data[4] << 8) - 0x7FFF, f.data[0], k.stage in ("stalled", "dropped", "s1", "p1", "d1", "p2", "d2"), k.failed_starts])
        m = np.array(rows, float)
        out.append((stall_times(w[:, REF], w[:, B0], w[:, CRANK], w[:, COUNT]), stall_times(m[:, 0], m[:, 1], m[:, 2], m[:, 3])))
    return out


class Script(object):
    """The old script itself, with a stand-in for python-can"""

    def __init__(self, source, edge, cap):
        self.out = []
        me = self

        class Bus(object):
            def __init__(self, channel=None, **_kw):
                self.channel = channel

            def send(self, message):
                me.out.append(bytes(message.data))
        can, notifier = types.ModuleType("can"), types.ModuleType("can.notifier")
        can.Bus, can.Notifier, can.notifier = Bus, lambda *a, **k: None, notifier
        notifier.MessageRecipient = object
        was = {k: sys.modules.get(k) for k in ("can", "can.notifier")}
        sys.modules.update({"can": can, "can.notifier": notifier})
        try:
            self.ns = {"__name__": "generator_runner", "print": lambda *a, **k: None}
            exec(compile(source, "generator_runner.py", "exec"), self.ns)
        finally:
            for k, v in was.items():
                if v is None:
                    del sys.modules[k]
                else:
                    sys.modules[k] = v
        self.ns.update(idle_torque_threshold_low=edge, coasting_torque_command=cap)
        self.raw = ZERO                  # the last torque it let through

    def __call__(self, frame, to):
        m = types.SimpleNamespace(arbitration_id=frame.arb_id, data=bytearray(frame.data), timestamp=frame.t)
        self.out = []
        self.ns["receive_hybrid" if to == "gene" else "receive_gm"](m)
        if frame.arb_id == 0x051:
            self.raw = self.out[0][1] | self.out[0][2] << 8
        return [frame._replace(data=x) for x in self.out]


def feed(g, r):
    g.engine.set_input("fueling", float(np.nan_to_num(r[FUEL], nan=1.0)))
    g.engine.set_input("extra_fuel", bool(r[EXTRA] == 1))
    g.engine.set_input("four_cylinders", bool(r[FOUR] == 1))
    g.vcm.set_input("load_ref_rpm", float(r[REF]))
    g.vcm.set_input("load_throttle_pct", float(r[APP]) / SL.COUNTS)
    g.clock.advance(0.01)
    g.run_pass()


def find_pushes(z, edge):
    """The script's pushes in one run of the engine, from the truck's frames alone:
    [(its first row, the row at which the truck ended it, a cycle or not)]. `edge`:
    the script's lower edge there, raw (SCRIPT)"""
    raw, out = np.nan_to_num(z[:, CMD]) + ZERO, []
    ends = [i for i in range(300, len(z)) if raw[i - 1] > 32850 and edge - 60 < raw[i] <= edge + 2 and z[i, REF] == 1000 and z[i, APP] <= 6 and z[i, N] > 2000]
    for j, e in enumerate(ends):
        s = ends[j - 1] if j else -1
        cycle = bool(s > 0 and e - s < 700 and np.nanmax(z[s:e, APP]) <= 6)
        if not cycle:
            low = np.flatnonzero(raw[:e] == FIRST)
            if not len(low):
                continue
            s = int(low[-1])
        if s >= 200 and np.isfinite(z[s - 200:e, [N, Q, REF, APP, CUT, FOUR, FUEL, EXTRA]]).all():
            out.append((s, e, cycle))
    return out


def run_push(z, s, e, cycle, script):
    """The three models and the script through one push: the model's speeds, one a
    row from s until the script ends the push. [nan]: it never did"""
    g = running(z[s - 200, N], z[s - 200, Q], between=script)
    script.ns.update(armed=cycle, running=cycle, ramped_command=script.ns["coasting_torque_command"])
    for i in range(s - 200, s):
        feed(g, z[i])
        g.engine.rpm = float(z[i, N])
        g.gene.torque = z[i, Q] * 8
    script.ns["armed"] = True
    n, was = [], script.raw
    for i in range(s, min(len(z), e + 500)):
        feed(g, z[i])
        n.append(g.engine.rpm)
        if was > 32850 and script.raw < 32700 and len(n) > 100:
            return n
        was = script.raw
    return [np.nan]


def pushes(z, edge, cap, source):
    """G5: rows of (a cycle or not, truck's speed at the end, model's, truck's
    length, model's, truck's lowest speed, model's)"""
    out = []
    for s, e, cycle in find_pushes(z, edge):
        n = run_push(z, s, e, cycle, Script(source, edge, cap))
        out.append((cycle, z[e, N], n[-1], (e - s) / 100, len(n) / 100 if n[-1] == n[-1] else np.nan, z[s:e, N].min(), min(n)))
    return out


def overheat(z, part=0, parts=1):
    """G6: (open loop: truck's and model's command over the time that the generator
    fell short; restarts: seconds on, speed error with the limit as logged, with none;
    the whole time from 5 s before: s, truck's and model's highest speed). One of
    `parts` shares of the work"""
    cmd = z[:, CMD] / 8
    top = np.maximum.reduce([np.roll(cmd, k) for k in (0, 5, 10)])
    short = (z[:, Q] - top > 15) & (np.roll(cmd, 10) < -30) & (z[:, N] > 450)
    whole = [(a, b) for a, b in spans(short) if b - a >= 100 and a >= 500]
    limit = np.full(len(z), np.inf)
    for a, b in whole:
        limit[a:b] = np.maximum(0.0, -z[a:b, Q])

    def free(a, start, b, limited):
        """The set from `a`, the shaft held at the truck's speed up to `start`"""
        g = running(z[a, N], z[a, Q])
        loop = g.vcm.gen_command.loop
        loop._ff = SL.interp(z[a, APP], SL.FF_AT, SL.FF_NM)
        loop._pct = [z[a, APP]] * len(loop._pct)
        loop._err = z[a, N] - z[a, REF]
        loop._sum = loop._ff - cmd[a]
        n, c = np.zeros(b - a), np.zeros(b - a)
        for i in range(a, b):
            g.gene.set_input("brake_limit_nm", float(limit[i]) if limited else float("inf"))
            feed(g, z[i])
            if i < start:
                g.engine.rpm = float(z[i, N])
            n[i - a], c[i - a] = g.engine.rpm, g.vcm.gen_command._loop_nm
        return n, c
    out = []
    for j, (a, b) in enumerate(whole):
        if j == part % parts:
            _n, c = free(a - 200, b, b, True)
            out.append(("command", np.column_stack([cmd[a:b], c[200:]])))
        for i in range(a + 100 * part, b - 200, 100 * parts):
            with_, none = free(i - 100, i, i + 201, True)[0], free(i - 100, i, i + 201, False)[0]
            out.append(("restart", [(k, with_[100 + 100 * k] - z[i + 100 * k, N], none[100 + 100 * k] - z[i + 100 * k, N]) for k in (1, 2)]))
        if j == (part - 3) % parts:
            n, _c = free(a - 500, a - 499, b, True)
            out.append(("whole", ((b - a) / 100, z[a:b, N].max(), n[500:].max())))
    return out


# --------------------------------------------------------------------------
# the checks
# --------------------------------------------------------------------------

PARTS = ("loop", "starts", "stalls", "script", "overheat")


def parts_of(cap):
    """The parts of the check that read this log. G1 and G2 read none of the sessions
    that the loop was tuned on"""
    use = set(cap["use"]) - {"fit"}
    if "loop" in use and cap["half"] != "check":
        raise captures.CaptureError("a log for G1 and G2 is not of the check half")
    if "stall" in use or "loop" in use or "overheat" in use:
        use |= {"starts", "stalls"}
    return use & set(PARTS)


def pieces(data, caps, want):
    out = []
    for name, rs in data.items():
        use = caps[name]["use"]
        for z in rs:
            if "loop" in use and "loop" in want:
                out.append(("loop", name, z, ()))
            if "starts" in parts_of(caps[name]) & set(want):
                out.append(("starts", name, z, ()))
            if "stalls" in parts_of(caps[name]) & set(want):
                out.append(("stalls", name, z, ()))
            if "script" in use and "script" in want:
                out.append(("script", name, z, ()))
            if "overheat" in use and "overheat" in want:
                out += [("overheat", name, z, (k, JOBS)) for k in range(JOBS)]
    return out


def measure(data, caps, source, want=PARTS):
    ps = pieces(data, caps, want)

    def one(i):
        what, name, z, share = ps[i]
        if what == "script":
            return [(name,) + x for x in pushes(z, *SCRIPT[name], source)]
        return {"loop": loop_rows, "starts": starts, "stalls": stalls, "overheat": overheat}[what](z, *share)
    got = pmap(one, len(ps), jobs=JOBS)
    out = {w: [] for w in want}
    for (what, *_p), r in zip(ps, got):
        if what == "loop":
            out[what].append(r)
        else:
            out[what] += r
    if "loop" in out:
        out["loop"] = np.concatenate(out["loop"])
    return out


def idle_bins(w):
    """[(speed, truck's median, model's, rows)] of G1"""
    w = w[w[:, 3] == 1]
    out = []
    for b in BINS:
        m = (w[:, 0] >= b) & (w[:, 0] < b + 50)
        if m.sum() >= 50:
            out.append((b + 25, np.median(w[m, 1]), np.median(w[m, 2]), int(m.sum())))
    return out


def verdicts(m):
    v = {}
    if "loop" in m:
        bins = idle_bins(m["loop"])
        v["G1"] = len(bins) >= 0.8 * len(BINS) and all(abs(b[1] - b[2]) <= IDLE_NM for b in bins)
        w = m["loop"][m["loop"][:, 3] == 0]
        e = abs(w[:, 2] - w[:, 1])
        v["G2"] = w[:, 4].any() and all(100 * (e <= nm).mean() >= share for nm, share in LOAD) and all(
            100 * (e[w[:, 4] == 1] <= nm).mean() >= share for nm, share in MOVING)
    if "starts" in m:
        v["G3"] = starts_ok(m["starts"])
    if "stalls" in m:
        real = [x for x in m["stalls"] if x[0]]
        v["G4"] = len(real) >= 5 and all(
            np.nan_to_num(abs(np.array(t[:4]) - k[:4])).max() <= STALL_S and t[4] == k[4] and k[2] == k[2] for t, k in real)
    if "script" in m:
        s = m["script"]
        v["G5"] = ({SCRIPT[x[0]][0] for x in s} == {e for e, _c in SCRIPT.values()}
                   and all(abs(x[2] - x[3]) <= END_RPM for x in s)
                   and abs(cycle_ratio(s) - 1) <= CYCLE)
    if "overheat" in m:
        e, d = hot(m["overheat"])
        v["G6"] = bool(100 * (abs(e) <= HOT_NM[0]).mean() >= HOT_NM[1]
                       and 100 * (abs(d[:, 0, 1]) <= HOT_RPM[0]).mean() >= HOT_RPM[1])
    return v


def hot(m):
    """G6: (commands' errors, [speed errors after 1 s and 2 s, with the limit and with none])"""
    w = np.concatenate([x[1] for x in m if x[0] == "command"])
    return w[:, 1] - w[:, 0], np.array([x[1] for x in m if x[0] == "restart"])


def cycle_ratio(s):
    """the model's mean cycle time by the truck's"""
    c = np.array([x[4:6] for x in s if x[1]])
    return c[:, 1].mean() / c[:, 0].mean()


START_WHAT = ("s to 200 rpm", "s to 500 rpm for good", "s to 900 rpm for good", "highest speed", "speed after 2 s", "speed after 4 s")


def starts_ok(s):
    """The model's figures up to the highest speed within the truck's middle 90 %"""
    t = np.array([x[1] for x in s])
    lo, hi = np.nanpercentile(t, [5, 95], axis=0)
    k = np.array(model_start(np.median([x[0] for x in s]), START_IDLE))
    return bool(((k >= lo - 0.011) & (k <= hi + 0.011))[:4].all())


def report(m):
    v = verdicts(m)
    say = lambda k: "PASS" if v[k] else "FAIL"               # noqa: E731
    if "loop" in m:
        print("\nG1 the idle command within %g Nm of the truck's median, %d to %d rpm: %s" % (IDLE_NM, BINS[0], BINS[-1] + 50, say("G1")))
        b = idle_bins(m["loop"])
        print("    %d of %d speed bins have data; largest difference %.2f Nm" % (len(b), len(BINS), max(abs(x[1] - x[2]) for x in b)))
        print("    " + "; ".join("%d: %.1f %.1f (%d)" % x for x in b[::4]))
        w = m["loop"][m["loop"][:, 3] == 0]
        e = w[:, 2] - w[:, 1]
        print("\nG2 the command under load, model less truck, %.1f h; %s: %s: %s" % (len(w) / 360000, PROVISIONAL, ", ".join("%d %% within %d Nm" % x[::-1] for x in LOAD), say("G2")))
        print("    within 15 Nm %.1f %%, 30 Nm %.1f %%; p5 p50 p95 %s Nm" % (100 * (abs(e) <= 15).mean(), 100 * (abs(e) <= 30).mean(), " ".join("%+.1f" % x for x in np.percentile(e, [5, 50, 95]))))
        e = e[w[:, 4] == 1]
        print("    with the throttle moving by %d counts or more in 1 s (%.0f s; provisional: %s): within 15 Nm %.1f %%, 30 Nm %.1f %%" % (
            MOVES, len(e) / 100, ", ".join("%d %% within %d Nm" % x[::-1] for x in MOVING), 100 * (abs(e) <= 15).mean(), 100 * (abs(e) <= 30).mean()))
    if "starts" in m:
        t = np.array([x[1] for x in m["starts"]])
        print("\nG3 %d starts; %s: the model, judged at an idle of %.0f rpm, within the truck's 5 to 95 %% up to the highest speed: %s" % (
            len(t), PROVISIONAL, START_IDLE, say("G3")))
        ks = [model_start(np.median([x[0] for x in m["starts"]]), i) for i in (546.0, START_IDLE, 1060.0)]
        for i, what in enumerate(START_WHAT):
            print("    %-24s truck p5 p50 p95 %s | model, idling at 546, 750, 1060 rpm: %s" % (
                what, " ".join("%7.2f" % x for x in np.nanpercentile(t[:, i], [5, 50, 95])), " ".join("%7.2f" % k[i] for k in ks)))
    if "stalls" in m:
        real, back = [x for x in m["stalls"] if x[0]], [x[1][0] for x in m["stalls"] if not x[0]]
        print("\nG4 %d stalls; %s: each time within %g s, and the same count: %s" % (len(real), PROVISIONAL, STALL_S, say("G4")))
        d = np.array([np.array(k) - t for t, k in real])
        for i, what in enumerate(("reference 100", "0x644 at 0x90", "B0 at 0x08", "the next request", "count up by")):
            t = np.array([x[0][i] for x in real])
            print("    %-18s truck %6.2f to %6.2f, model less truck %+.2f to %+.2f" % (what, np.nanmin(t), np.nanmax(t), np.nanmin(d[:, i]), np.nanmax(d[:, i])))
        print("    the engine came back by itself %d times; the lowest speeds %s" % (len(back), " ".join("%.0f" % x for x in sorted(back))))
    if "script" in m:
        s = m["script"]
        print("\nG5 the old script: each push ends within %d rpm of the truck's speed, at five edges; cycle time within %d %%: %s" % (END_RPM, 100 * CYCLE, say("G5")))
        for edge in sorted({e for e, _c in SCRIPT.values()}):
            w = [x for x in s if SCRIPT[x[0]][0] == edge]
            c = np.array([x[4:6] for x in w if x[1]])
            print("    edge %d: %2d pushes end at %s rpm on the truck, model less truck %s; lowest speed %s" % (
                edge, len(w), "%.0f to %.0f" % (min(x[2] for x in w), max(x[2] for x in w)), "%+.0f to %+.0f" % (min(x[3] - x[2] for x in w), max(x[3] - x[2] for x in w)),
                "%+.0f to %+.0f" % (min(x[7] - x[6] for x in w), max(x[7] - x[6] for x in w))))
            if len(c):
                print("       %d cycles: truck %.2f s, model %.2f s (means); one by one, model by truck: %s" % (len(c), c[:, 0].mean(), c[:, 1].mean(), " ".join("%.2f" % x for x in c[:, 1] / c[:, 0])))
        for x in s:
            if not x[1]:
                print("       first push %s: truck %.2f s, model %.2f s, end %.0f / %.0f" % (x[0][-3:], x[4], x[5], x[2], x[3]))
    if "overheat" in m:
        print("\nG6 the overheat test; %s: %d %% of the commands within %d Nm, %d %% of the speeds after 1 s within %d rpm: %s" % (PROVISIONAL, *HOT_NM[::-1], *HOT_RPM[::-1], say("G6")))
        e, d = hot(m["overheat"])
        print("    the command on the truck's speed, %.0f s: within 15 Nm %.1f %%, 30 Nm %.1f %%; p5 p50 p95 %s Nm" % (
            len(e) / 100, 100 * (abs(e) <= 15).mean(), 100 * (abs(e) <= 30).mean(), " ".join("%+.1f" % x for x in np.percentile(e, [5, 50, 95]))))
        for k in range(2):
            print("    the set let go, %d times, speed after %d s: error p5 p50 p95 %s rpm, 90 %% within %.0f; with no limit %s rpm" % (
                len(d), k + 1, " ".join("%+.0f" % x for x in np.percentile(d[:, k, 1], [5, 50, 95])), np.percentile(abs(d[:, k, 1]), 90),
                " ".join("%+.0f" % x for x in np.percentile(d[:, k, 2], [5, 50, 95]))))
        for x in sorted(x[1] for x in m["overheat"] if x[0] == "whole"):
            print("    by itself for all of its %.1f s: highest speed truck %.0f, model %.0f rpm" % x)
    return v


# --------------------------------------------------------------------------
# can-fail
# --------------------------------------------------------------------------

LINE = SL.IDLE_NM
MUTANTS = [         # what, [(module, figure, value)], part, the check that must fail
    ("an idle line 1.2 Nm lower", [(SL, "IDLE_NM", tuple(v - 1.2 for v in LINE))], "loop", "G1"),
    ("an idle line that does not fall with speed", [(SL, "IDLE_NM", LINE[:-1] + (-36.0,))], "loop", "G1"),
    ("a loop that expects 30 % less of the engine", [(SL, "FF_NM", tuple(0.7 * v for v in SL.FF_NM))], "loop", "G2"),
    ("a loop that sees the throttle 1 s late", [(SL, "DELAY", 100)], "loop", "G2"),
    ("a loop with ten times the integral", [(SL, "KI", 10 * SL.KI)], "loop", "G2"),
    ("an inverter that takes 0.15 s", [(GM, "TORQUE_LAG_S", 0.15)], "starts", "G3"),
    ("an engine that fires 0.5 s late", [(EN, "FIRE_S", 0.6)], "starts", "G3"),
    ("a shaft with half the inertia", [(EN, "INERTIA", 0.13)], "starts", "G3"),
    ("a stall seen at 100 rpm", [(GC, "STALL_RPM", 100)], "stalls", "G4"),
    ("a VCM that sees no stall", [(GC, "STALL_RPM", -999)], "stalls", "G4"),
    ("the next request 0.2 s later", [(GC, "WAIT_S", GC.WAIT_S + 0.2)], "stalls", "G4"),
    ("an idle line 0.5 Nm lower above 1000 rpm", [(SL, "IDLE_NM", LINE[:-2] + (-35.8, -56.76))], "script", "G5"),
    ("an inverter that makes 3 Nm less than it did", [(GM, "OVER_DRIVE", -6)], "script", "G5"),
    ("no drag with the fuel off", [(EN, "CUT_NM", tuple(0.0 for _v in EN.CUT_NM))], "script", "G5"),
    ("an inverter with no limit", [(GM, "limited", lambda aim, limit: aim)], "overheat", "G6"),
    ("a loop that asks for half as much", [(SL, "FF_NM", tuple(0.5 * v for v in SL.FF_NM)), (SL, "MOST_NM", tuple(0.5 * v for v in SL.MOST_NM)),
                                          (SL, "LEAST_NM", tuple(0.5 * v for v in SL.LEAST_NM))], "overheat", "G6"),
]


def can_fail(data, caps, source, want):
    caught, all_ = 0, [m for m in MUTANTS if m[2] in want]
    for what, change, part, check in all_:
        was = [(o, k, getattr(o, k)) for o, k, _v in change]
        for o, k, v in change:
            setattr(o, k, v)
        try:
            got = not verdicts(measure(data, caps, source, (part,)))[check]
        finally:
            for o, k, v in was:
                setattr(o, k, v)
        caught += got
        print("    %-10s %-3s %s" % ("caught" if got else "SURVIVED", check, what), flush=True)
    print("can-fail: %d of %d caught" % (caught, len(all_)))
    return caught == len(all_)


def ids_of(use):
    """The ids read of a log: G5 needs the fuel flow too"""
    return IDS | ({FUEL_ID} if "script" in use else set())


def load(pins, want=PARTS):
    caps = pins["captures"]
    names = [n for n in caps if parts_of(caps[n]) & set(want)]

    def one(i):
        try:
            c = captures.read(names[i], {k: caps[names[i]][k] for k in ("frames",)}, ids_of(caps[names[i]]["use"]))
            return grid(c.recs, caps[names[i]]["channels"])
        except captures.CaptureError as e:
            return str(e)
    got = dict(zip(names, pmap(one, len(names), jobs=JOBS)))
    bad = [v for v in got.values() if isinstance(v, str)]
    if bad:
        raise captures.CaptureError("; ".join(bad))
    return got


def make_pins(path):
    """vcm/loop_pins.json from {name: {"log", "half", "channels", "use"}}"""
    with open(path, encoding="utf-8") as f:
        want = json.load(f)
    names = list(want)

    def one(i):
        w = want[names[i]]
        return dict(half=w["half"], use=w["use"], channels=w["channels"], **captures.make_frames_pin([w["log"]], ids_of(w["use"])))
    pins = pmap(one, len(names), jobs=JOBS)
    with open(captures.raw_path(SCRIPT_FILE), "rb") as f:
        script = dict(path=SCRIPT_FILE, sha256=hashlib.sha256(f.read()).hexdigest())
    with open(PINS, "w", encoding="utf-8", newline="\n") as f:
        f.write('{\n "script": %s,\n "captures": {\n' % json.dumps(script))
        f.write(",\n".join("  %s: %s" % (json.dumps(n), json.dumps(p)) for n, p in zip(names, pins)))
        f.write("\n }\n}\n")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", action="append", choices=PARTS, help="these parts, with the logs they need")
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--pin", metavar="NAMES.json", help="write vcm/loop_pins.json for these logs")
    a = ap.parse_args()
    t0 = time.monotonic()
    try:
        if a.pin:
            return make_pins(a.pin)
        with open(PINS, encoding="utf-8") as f:
            pins = json.load(f)
        want = tuple(a.only or PARTS)
        source, data = script_source(pins["script"]), load(pins, want)
    except captures.CaptureError as e:
        print("REFUSED: %s" % e)
        return 2
    print("%d logs, each its pin; read in %.0f s" % (len(data), time.monotonic() - t0), flush=True)
    v, caught = report(measure(data, pins["captures"], source, want)), True
    if a.can_fail:
        print()
        caught = can_fail(data, pins["captures"], source, want)
    print("\nRESULT: generator set checks: %s%s" % (
        "every one within its limit" if all(v.values()) else "NOT within the limit: " + ", ".join(k for k in v if not v[k]),
        "" if not a.can_fail else "; can-fail %s" % ("all caught" if caught else "NOT all caught")))
    return 0 if all(v.values()) and caught else 1


if __name__ == "__main__":
    sys.exit(main())
