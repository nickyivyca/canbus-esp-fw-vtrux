"""The checks of the engine model, engine/, against the truck's captures.

  E1 inertia   J from windows with the fuel cut off, on all cylinders: dw/dt
               against the generator's torque and the speed
  E2 torque    fuel on, a steady throttle reading of 7 counts or more
  E3 idle      fuel on, a throttle reading of 0 to 6 counts, no push
  E4 cut off   backdriven with the fuel cut off
  E5 speed     backdriven at reading 0: the speed 0.5 s after the shaft is let go
  E6 range     the measured torque between fueled and cut off, with the ECM's own
               variation (SHIFT)
  E7 switch    how fast the torque goes from one of E6's ends to the other
  E8 runaway   the push that ran away to 4946 rpm, from 1800 rpm on
  E9 closing   the torque as the throttle shuts, and in the run-down to idle after it

    python3.13 -B shared/models/fidelity/engine_check.py [--can-fail]
    python3.13 -B shared/models/fidelity/engine_check.py --pin NAMES.json

The model itself runs in E2 to E9. The truck's torque on the shaft is
J dw/dt less the generator's torque (0x471); the speed is 0x054, the throttle
reading 0x0C9 B4 and the fuel cut-off a bit of 0x3D1. 0x0C9 B5 says whether the
engine runs on four of its six cylinders, and the model is told. All torques are means
over 0.2 s.

HOW IT IS DRIVEN. E2 and E4 hold the shaft at the truck's measured speed. E3 lets
the engine run by itself over each stretch, with the truck's generator torque; the
idle target is the truck's own, the median speed of the stretch's second half. A
model engine that has stopped counts as wrong. E3 is a weak check in one way: at a
steady idle any governor makes what the generator takes, so only the changes tell
one from another. The speed's error is printed beside it. E5 holds the shaft for
1 s and lets go. E8 does so as the push passes 1800 rpm, and the model then runs by
itself on the logged torque, reading and cut-off bit for the rest of the push. The
truck's torque falls before the bit is set, so E8 cuts the fuel LEAD_S early. E9 holds
the shaft at the truck's speed, from 1 s before the reading comes to 0 to 6 counts. It takes
the idle speed and what the governor has learned from the end of the idle that follows.

THE HALVES. engine/pins.json gives each log a half. The model was fitted on "fit"
and is judged on "check". The sessions take turns in order of time. The smog pass
of 2026-06-17 is one drive with nearly all the backdriven data: its segments take
turns, so E4 to E7 are not independent of the fit. E8 is one push of the fit half,
and it is all the data there is above 3100 rpm.

LIMITS are gen-inhibit's, approved by the user on 2026-12-28 (Q135, Q136). E6 must
hold in each speed band too (its reviewer, 2026-12-28), and here E2, E4 and E6
must hold on all cylinders and on four of them, each by itself. E3 does not: at idle
on four the truck's torque swings by itself, faster than a mean can follow. E8's is
a first limit (user, 2026-12-28, Q149). E9's are proposed values, our current selection
(user, 2026-12-29, Q162), set after the model was measured. E1 is a finding: it HOLDS when
the model's inertia lies in the measured 95 % range or within 2 % of it.

--can-fail changes one figure of the model at a time and runs the check that it
belongs to on every fourth log. That check must then fail, and must pass there
unchanged. It needs what captures.py names for the archive. Run it in build.slice
on madhouse-debian. Exit 0 all within their limits, 1 not, 2 refused.
"""

import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock                              # noqa: E402
from vtrux_models.engine import engine as EN                # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402

PINS = os.path.join(os.path.dirname(HERE), "engine", "pins.json")
SMOG = "vtrux_20260617_193900"
IDS = {0x054, 0x471, 0x0C9, 0x3D1}
JOBS = 12
J = 0.26                        # for the truck's torque: E1 measures it
N, Q, APP, BODY, CUT, FOUR = range(6)
IDLE = 6                        # counts: up to here the ECM idles
SHIFT = (24.0, -3.0)            # Nm: the ECM's own variation, for E6: the furthest
                                # windows of the fit half, rounded outward
BANDS = (1300, 1700, 2100, 2500, 2700, 3000, 5000)     # rpm: of E6
LEAD_S = 0.31                   # the torque falls before the cut-off bit (median
                                # of 39 times, with the runaway left out)
RUNAWAY = SMOG + "_T25"
FROM_RPM, OVER_RPM = 1800, 2600  # E8: pushes that go over this, from there on
STOPPED = 1e6                   # Nm: the "torque" of an engine that should run

# check: (what, unit, limit, least share within it in %)
LIMITS = {
    "E2": ("torque, fuel on, steady reading", "Nm", 25, 90),
    "E3": ("torque, reading 0 to 6, fuel on", "Nm", 10, 90),
    "E4": ("torque, backdriven, fuel off", "Nm", 6, 90),
    "E5 on": ("speed after 0.5 s, fuel on", "rpm", 250, 90),
    "E5 off": ("speed after 0.5 s, fuel off", "rpm", 100, 90),
    "E6": ("torque inside the range", "", 0, 99),
    "E9 closing": ("torque, 0.3 s before the throttle shuts to 0.7 s after", "Nm", 25, 85),
    "E9 run-down": ("torque, 0.7 to 3 s after it shut", "Nm", 25, 80),
}
SELECTED = "proposed values, our current selection (user, 2026-12-29, Q162)"     # E9's two
UNDER_RPM, ABOVE_RPM = 150, 300               # E8: of the truck's highest speed. A model
                                               # that brakes too much is the unsafe one
PASS_RPM, PASS_S = 4000, 0.3                   # and this speed is reached in time


# --------------------------------------------------------------------------
# the captures, on a grid of 10 ms
# --------------------------------------------------------------------------

def hold(t, v, at, most=0.3):
    k = np.maximum(np.searchsorted(t, at, "right") - 1, 0)
    return np.where((t[k] <= at) & (at - t[k] < most), v[k], np.nan)


def lin(t, v, at, most=0.05):
    j = np.clip(np.searchsorted(t, at, "right"), 1, len(t) - 1)
    ok = (t[j] - t[j - 1] < most) & (at >= t[0]) & (at <= t[-1])
    return np.where(ok, np.interp(at, t, v), np.nan)


def grid(recs, channels):
    """[rows of N, Q, APP, BODY, CUT, FOUR] of each run of the engine in one log."""
    d = recs["data"].copy().view("u1").reshape(-1, 8).astype(float)

    def of(can_id, bus):
        m = (recs["id"] == can_id) & np.isin(recs["bus"], channels[bus])
        o = np.argsort(recs["t"][m], kind="stable")
        return recs["t"][m][o], d[m][o]
    (gt, g), (qt, q), (et, e), (dt, s) = (of(*x) for x in (
        (0x054, "pt"), (0x471, "pt"), (0x0C9, "obd"), (0x3D1, "obd")))
    if min(map(len, (gt, qt, et, dt))) < 2:
        return []
    t0 = gt[0]
    gt, qt, et, dt = ((t - t0) / 1e6 for t in (gt, qt, et, dt))
    at = np.arange(0, gt[-1], 0.01)
    x = np.column_stack([
        lin(gt, g[:, 0] + 256 * g[:, 1] - 0x7FFF, at),
        lin(qt, (q[:, 0] + 256 * q[:, 1] - 0x8000) * 0.125, at),
        hold(et, e[:, 4], at), hold(dt, s[:, 1], at), hold(dt, s[:, 2] // 64 % 2, at),
        hold(et, e[:, 5] // 4 % 4 == 2, at)])
    near = np.convolve(np.nan_to_num(x[:, N]) > 50, np.ones(601), "same") > 0
    e = np.flatnonzero(np.diff(np.concatenate([[0], near.astype(int), [0]])))
    return [x[a:b].astype(np.float32) for a, b in zip(e[::2], e[1::2]) if b - a > 700]


def load(caps):
    """{name: its runs}; CaptureError for a log that is not its pin."""
    names = list(caps)

    def one(i):
        try:
            c = captures.read(names[i], caps[names[i]], IDS)
            return grid(c.recs, caps[names[i]]["channels"])
        except captures.CaptureError as e:
            return str(e)
    got = dict(zip(names, pmap(one, len(names), jobs=JOBS)))
    bad = [v for v in got.values() if isinstance(v, str)]
    if bad:
        raise captures.CaptureError("; ".join(bad))
    return got


# --------------------------------------------------------------------------
# the model on the truck's inputs
# --------------------------------------------------------------------------

def new(rpm, idle=750.0):
    e = EN.Engine(Clock(), idle_rpm=idle, rpm=rpm)
    return e


def feed(e, row, held=None):
    """10 ms on the truck's inputs; `held`: the shaft is kept at that speed."""
    e.set_input("gen_torque_nm", float(row[Q]))
    e.set_input("throttle_pct", float(row[APP]) / 2.55)
    e.set_input("fueling", 1.0 - float(row[CUT]))
    e.set_input("four_cylinders", bool(row[FOUR]))
    e.clock.advance(0.01)
    e.step()
    if held is not None:
        e.rpm = float(held)


def truck(y, a, b):
    """The mean torque on the shaft over rows a to b."""
    return J * EN.RPM * (y[b, N] - y[a, N]) / ((b - a) * 0.01) - y[a - 1:b - 1, Q].mean()


def whole(y, least=250):
    """The parts of a run with every signal there."""
    bad = np.flatnonzero(~np.isfinite(y).all(axis=1))
    edge = np.concatenate([[-1], bad, [len(y)]])
    return [y[a + 1:b].astype(float) for a, b in zip(edge, edge[1:]) if b - a > least]


def held_shaft(z):
    """The model's torque in each row, the shaft at the truck's speed"""
    e, out = new(z[0, N]), np.zeros(len(z))
    for i in range(len(z)):
        if z[i, N] > 500:
            e.running = True
            feed(e, z[i], z[i, N])
            out[i] = e.torque_nm
    return out


def torque_errors(z, smog):
    """E2 and E4: model less truck"""
    m, e2, e4 = held_shaft(z), [], []
    for i in range(110, len(z) - 22, 20):
        w = z[i - 100:i + 20]
        if w[:, N].min() < 700:
            continue
        d = m[i:i + 20].mean() - truck(z, i, i + 20)
        if w[:, APP].min() > IDLE and np.ptp(w[:, APP]) <= 3 and not w[:, CUT].any():
            e2.append((d, z[i, FOUR], z[i, APP]))
        if (smog and w[:, APP].max() == 0 and w[80:, CUT].all() and z[i:i + 20, Q].min() > 10
                and z[i, N] > 1200):
            e4.append((d, z[i, FOUR]))
    return e2, e4


def idle_errors(z):
    """E3: model less truck, the engine on its own"""
    q = (z[:, APP] <= IDLE) & (z[:, CUT] == 0) & (z[:, N] > 500)
    edge, out = np.flatnonzero(np.diff(np.concatenate([[0], q.astype(int), [0]]))), []
    for a, b in zip(edge[::2], edge[1::2]):
        if b - a < 200 or z[a:b, Q].max() > 10:
            continue
        half = (a + b) // 2
        e, m, n = new(z[a, N], float(np.median(z[half:b, N]))), np.zeros(b - a), np.zeros(b - a)
        e.governor_nm = -z[half:b, Q].mean()
        if a > 1:
            e.air_nm = truck(z, a, a + 10)
        for i in range(a, b):
            feed(e, z[i])
            m[i - a], n[i - a] = e.torque_nm if e.running else STOPPED, e.rpm
        out += [(m[i - a:i - a + 20].mean() - truck(z, i, i + 20), z[i, FOUR], z[i, Q], n[i - a] - z[i, N])
                for i in range(a + 100, b - 21, 20)]
    return out


def closing_errors(z):
    """E9: ([model less truck as the throttle shuts], [in the run-down after it]),
    each with the cylinder mode and the speed"""
    out = [], []
    for i in np.flatnonzero((z[1:, APP] <= IDLE) & (z[:-1, APP] > IDLE)) + 1:
        b = i + int(np.argmax(np.r_[z[i:, APP] > IDLE, True]))
        if i < 150 or b - i < 300 or z[i - 100:i, APP].max() < 25 or z[i - 150:i + 320, CUT].any() or z[i - 100:b, Q].max() > 10 or z[i, N] < 1000:
            continue
        b = min(b, i + 6000)
        half = (i + b) // 2
        e, m = new(z[i - 100, N], float(np.median(z[half:b, N]))), np.zeros(430)
        e.governor_nm, e.air_nm = -z[half:b, Q].mean(), truck(z, i - 100, i - 90)
        for k in range(min(430, len(z) - i + 100)):
            feed(e, z[i - 100 + k], z[i - 100 + k, N])
            m[k] = e.torque_nm
        for k in range(i - 30, min(b, i + 300) - 20, 20):
            out[int(k >= i + 70)].append((m[k - i + 100:k - i + 120].mean() - truck(z, k, k + 20), z[k, FOUR], z[k, N]))
    return out


def speed_errors(z, rows=50):
    """E5: {fuel cut off or not: model less truck}"""
    out = {0: [], 1: []}
    for i in range(110, len(z) - rows - 1, rows):
        w = z[i:i + rows]
        if (z[i - 10:i + rows, APP].any() or np.ptp(w[:, CUT]) or w[:, Q].min() <= 10
                or w[:, N].min() < 900):
            continue
        e = new(z[i - 100, N])
        for k in range(i - 100, i):
            feed(e, z[k], z[k, N])
        e.rpm = float(z[i, N])
        for k in range(i, i + rows):
            feed(e, z[k])
        out[int(w[0, CUT])].append(e.rpm - z[i + rows, N])
    return out


def inside(z):
    """E6: how far each measured torque lies over the fueled end and over the
    cut-off end of its mode, four cylinders or not, speed"""
    out = []
    for i in range(20, len(z) - 22, 20):
        w = z[i:i + 20]
        if w[:, APP].any() or w[:, Q].min() <= 10 or w[:, N].min() < 1300:
            continue
        t, n = truck(z, i, i + 20), w[:, N].mean()
        h = bool(z[i, FOUR])
        if np.ptp(w[:, FOUR]) == 0:
            out.append((t - EN.floor_torque(n, h), t - EN.cut_torque(n, h), h, n))
    return out


def pushes(z):
    """E8: (peak of the truck, of the model, s from FROM_RPM to PASS_RPM of the
    truck, of the model, the model's largest error) of each push that goes over
    OVER_RPM; nan: it never got there"""
    q = (z[:, APP] == 0) & (z[:, Q] > 10)
    edge, out = np.flatnonzero(np.diff(np.concatenate([[0], q.astype(int), [0]]))), []
    for a, b in zip(edge[::2], edge[1::2]):
        if b - a < 60 or a < 130 or z[a:b, N].max() < OVER_RPM:
            continue
        a += int(np.argmax(z[a:b, N] > FROM_RPM))
        w = z[a - 100:b].copy()
        for i in np.flatnonzero(np.diff(w[:, CUT]) > 0) + 1:
            w[max(0, i - int(LEAD_S * 100)):i, CUT] = 1
        e, n = new(w[0, N]), np.zeros(b - a)
        for i in range(len(w)):
            feed(e, w[i], w[i, N] if i < 100 else None)
            if i >= 100:
                n[i - 100] = e.rpm
        t = z[a:b, N]
        first = [np.argmax(v > PASS_RPM) / 100 if v.max() > PASS_RPM else np.nan for v in (t, n)]
        out.append((t.max(), n.max(), *first, (n - t)[np.argmax(np.abs(n - t))]))
    return out


def cut_windows(z):
    """E1: (dw/dt, generator torque, speed), 0.2 s, fuel off, all cylinders"""
    out, t = [], np.arange(20) - 9.5
    for i in range(12, len(z) - 32, 20):
        if z[i - 12:i + 32, CUT].min() == 1 and not z[i - 12:i + 32, FOUR].any() and 1250 < z[i:i + 20, N].mean() < 2750:
            out.append((EN.RPM * 100 * (z[i:i + 20, N] * t).sum() / (t * t).sum(), z[i - 1:i + 19, Q].mean(),
                        z[i:i + 20, N].mean() / 1000))
    return out


def switches(z):
    """E7: ({cut off or on: the largest change of torque in 0.1, 0.2, 0.3 s}),
    the generator steady"""
    out = {0: [], 1: []}
    c = z[:, CUT].astype(int)
    for i in np.flatnonzero(np.diff(c)) + 1:
        if (i < 100 or i + 70 > len(z) or (c[i - 30:i] == c[i]).any() or z[i, N] < 1000
                or z[i - 80:i + 50, APP].any() or np.ptp(z[i - 80:i + 50, Q]) > 25):
            continue
        t = np.array([truck(z, k - 5, k + 5) for k in range(i - 80, i + 50)]) * (1 - 2 * c[i])
        out[c[i]].append([(t[d:] - t[:-d]).max() for d in (10, 20, 30)])
    return out


def model_switch(to, rpm, shift=SHIFT):
    """The same of the model, for a step of `fueling`, and of `ecm_shift_nm`
    between the values it has at the two ends"""
    e, t = new(rpm), []
    e.set_input("gen_torque_nm", 40.0)
    for k in range(200):
        now = to if k >= 100 else 1 - to
        e.set_input("fueling", float(now))
        e.set_input("ecm_shift_nm", shift[0] if now else shift[1])
        e.clock.advance(0.01)
        e.step()
        e.rpm = rpm
        t.append(e.torque_nm)
    t = np.convolve(t, np.ones(10) / 10, "valid") * (2 * to - 1)
    return [(t[d:] - t[:-d]).max() for d in (10, 20, 30)]


WHAT = ("E1", "E2", "E3", "E5", "E6", "E7", "E8", "E9")


def measure(data, caps, names, what=WHAT):
    """{check: its figures, per half} of these logs"""
    def one(i):
        name, r = names[i], {k: [] for k in ("E1", "E2", "E3", "E4", "E5 on", "E5 off", "E6", "E7 on", "E7 off", "E8", "E8 T25",
                                          "E9 closing", "E9 run-down")}
        smog = name.startswith(SMOG)
        for y in data[name]:
            for z in whole(y):
                if "E2" in what:
                    a, b = torque_errors(z, smog)
                    r["E2" if not smog else "E4"] += a if not smog else b
                if "E3" in what and not smog:
                    r["E3"] += idle_errors(z)
                if "E9" in what and not smog:
                    v = closing_errors(z)
                    r["E9 closing"] += v[0]
                    r["E9 run-down"] += v[1]
                if not smog:
                    continue
                if "E1" in what:
                    r["E1"] += cut_windows(z)
                if "E5" in what:
                    v = speed_errors(z)
                    r["E5 on"] += v[0]
                    r["E5 off"] += v[1]
                if "E6" in what:
                    r["E6"] += inside(z)
                if "E8" in what:
                    r["E8 T25" if name == RUNAWAY else "E8"] += pushes(z)
                if "E7" in what:
                    v = switches(z)
                    r["E7 on"] += v[0]          # the fuel comes on again
                    r["E7 off"] += v[1]
        return caps[name]["half"], r
    # the longest first, so that no long one is left for the end
    names = sorted(names, key=lambda n: -sum(map(len, data[n])))
    got = pmap(one, len(names), jobs=JOBS)
    return {h: {k: np.array([v for g, r in got if g == h for v in r[k]], float) for k in got[0][1]}
            for h in ("check", "fit")}


# --------------------------------------------------------------------------
# judging
# --------------------------------------------------------------------------

def share(check, v):
    """(the share within the limit in %, does it pass)"""
    _what, _unit, limit, least = LIMITS[check]
    if len(v) < 10:
        return float("nan"), False
    e = v if v.ndim == 1 else v[:, 0]
    s = 100 * float(np.mean(np.abs(e) <= limit))
    return s, s >= least


def by_mode(v):
    return [v[v[:, 1] == h] for h in (0, 1)]


def each_mode(check, v):
    """Within the limit over all, and on all cylinders and on four by itself"""
    return share(check, v)[1] and all(share(check, w)[1] for w in by_mode(v))


def inertia(v):
    """(J, its 95 % range from blocks of time)"""
    def fit(w):
        X = np.column_stack([w[:, 1], np.ones(len(w)), w[:, 2], w[:, 2] ** 2])
        return 1 / np.linalg.lstsq(X, w[:, 0], rcond=None)[0][0]
    rng, blocks = np.random.default_rng(1), np.array_split(v, 40)
    bs = [fit(np.concatenate([blocks[k] for k in rng.integers(0, 40, 40)])) for _ in range(300)]
    return fit(v), np.percentile(bs, 2.5), np.percentile(bs, 97.5)


def inertia_holds(v):
    _j, lo, hi = inertia(v)
    return 0.98 * lo <= EN.INERTIA <= 1.02 * hi


# the speed at which the truck's fuel went off and came back (medians)
SWITCHES = ((0, "E7 off", 2300.0, "the fuel goes off"), (1, "E7 on", 1280.0, "the fuel comes back"))


def switch_holds(m):
    """At least as fast as the truck's median, each way and over each time"""
    return all(a >= b for to, k, rpm, _what in SWITCHES
               for a, b in zip(model_switch(to, rpm), np.median(m[k], axis=0)))


def both(m, k):
    return np.concatenate([v for v in (m["fit"][k], m["check"][k]) if len(v)])


def in_range(v):
    """The share of these windows inside the model's range, in %"""
    return 100 * float(((v[:, 0] <= SHIFT[0]) & (v[:, 1] >= SHIFT[1])).mean()) if len(v) else float("nan")


def range_holds(v):
    """In every band and mode that has windows, and so over all"""
    return len(v) > 0 and all(in_range(w) >= LIMITS["E6"][3] for _h, _a, _b, w in in_bands(v))


def in_bands(v):
    """[(four cylinders or not, from, to rpm, its windows)]"""
    w = [(h, a, b, v[(v[:, 2] == h) & (v[:, 3] >= a) & (v[:, 3] < b)]) for h in (0, 1) for a, b in zip(BANDS, BANDS[1:])]
    return [x for x in w if len(x[3])]


def runaway_holds(v):
    """The highest speed at most UNDER_RPM under and ABOVE_RPM over the truck's,
    and PASS_RPM reached within PASS_S of it"""
    return len(v) == 1 and bool(-UNDER_RPM <= v[0, 1] - v[0, 0] <= ABOVE_RPM and abs(v[0, 3] - v[0, 2]) <= PASS_S)


def verdicts(m, what=WHAT):
    """{check: does it pass}, on the half that the model was not fitted on. E1,
    E6 and E7 take both halves: the smog pass is one drive. E8 is one push."""
    out = {k: (each_mode if k in ("E2", "E4") else share)(k, m["check"][k]) for k in ("E2", "E3", "E4", "E5 on", "E5 off", "E9 closing", "E9 run-down")
           if k.split()[0] in what or k == "E4" and "E2" in what}
    out = {k: v if isinstance(v, bool) else v[1] for k, v in out.items()}
    if "E1" in what:
        out["E1"] = inertia_holds(both(m, "E1"))
    if "E6" in what:
        out["E6"] = range_holds(both(m, "E6"))
    if "E7" in what:
        out["E7"] = switch_holds({k: both(m, k) for k in ("E7 on", "E7 off")})
    if "E8" in what:
        out["E8"] = runaway_holds(m["fit"]["E8 T25"])
    return out


def line(label, v, check):
    e = v if v.ndim == 1 else v[:, 0]
    if len(e) < 10:
        return print("    %-34s %6d: too few" % (label, len(e)))
    print("    %-34s %6d: p5 %6.1f  p50 %6.1f  p95 %6.1f; within the limit %.1f %%" % (
        label, len(e), *np.percentile(e, [5, 50, 95]), share(check, v)[0]))


def report(m):
    v = verdicts(m)
    ok = lambda k: "PASS" if v[k] else "FAIL"                 # noqa: E731
    print("\nE1 inertia, fuel cut off, %d windows: %.3f kg m2 (95 %%: %.3f to %.3f); the model has %.3f: %s" % (
        len(both(m, "E1")), *inertia(both(m, "E1")), EN.INERTIA, "HOLDS" if v["E1"] else "DOES NOT HOLD"))
    for k in ("E2", "E3", "E4", "E5 on", "E5 off"):
        what, unit, limit, least = LIMITS[k]
        print("\n%s %s: %d %% within %g %s: %s" % (k, what, least, limit, unit, ok(k)))
        line("the check half", m["check"][k], k)
        line("the half it was fitted on", m["fit"][k], k)
        if k in ("E2", "E3", "E4"):
            for w, name in zip(by_mode(m["check"][k]), ("all cylinders", "four of them")):
                line("  check half, on " + name, w, k)
        if k == "E2":
            for lo, hi in ((7, 26), (26, 77), (77, 128), (128, 256)):
                w = m["check"][k]
                line("  check half, reading %d to %d" % (lo, hi - 1), w[(w[:, 2] >= lo) & (w[:, 2] < hi)], k)
        if k == "E3":
            w = m["check"][k]
            line("  check half, generator over -20 Nm", w[w[:, 2] > -20], k)
            print("      the model's engine had stopped in %d windows; its speed: within 100 rpm of the truck's in %.1f %%, error p50 %.0f, 90 %% %.0f rpm" % (
                (w[:, 0] > STOPPED / 100).sum(), 100 * (np.abs(w[:, 3]) <= 100).mean(), *np.percentile(np.abs(w[:, 3]), [50, 90])))
    print("\nE6 the range from fueled %+g Nm to cut off %+g Nm holds %d %% of the measured torque, in each speed band and mode: %s" % (*SHIFT, LIMITS["E6"][3], ok("E6")))
    for h in ("check", "fit"):
        w = m[h]["E6"]
        print("    the %s half: %.1f %% of %d; the furthest over the fueled end %+.1f, under the cut-off end %+.1f Nm" % (h, in_range(w), len(w), w[:, 0].max(), w[:, 1].min()))
    for h, a, b, w in in_bands(both(m, "E6")):
        print("    %s cylinders, %d to %d rpm: %.1f %% of %d; the furthest %+.1f / %+.1f Nm" % (("all", "four")[h], a, b, in_range(w), len(w), w[:, 0].max(), w[:, 1].min()))
    print("\nE7 the switch, largest change of torque in 0.1 / 0.2 / 0.3 s, Nm; the model at least as fast as the truck's median: %s" % ok("E7"))
    text = lambda a: " ".join("%.0f" % x for x in a)          # noqa: E731
    for to, k, rpm, what in SWITCHES:
        w = both(m, k)
        print("    %-20s truck, %2d times: median %s, 90 %% %s; model %s; with no shift %s" % (what, len(w), text(np.median(w, axis=0)),
              text(np.percentile(w, 90, axis=0)), text(model_switch(to, rpm)), text(model_switch(to, rpm, (0.0, 0.0)))))
    print("\nE8 the runaway, from %d rpm: highest speed at most %d rpm under the truck's and %d over, %d rpm within %.1f s of it: %s" % (FROM_RPM, UNDER_RPM, ABOVE_RPM, PASS_RPM, PASS_S, ok("E8")))
    for h, k, what in (("fit", "E8 T25", "the runaway"), ("check", "E8", "other pushes, check half"), ("fit", "E8", "other pushes, fit half")):
        for t, n, t4, n4, e in m[h][k]:
            print("    %-26s highest: truck %.0f, model %.0f rpm; largest error %+.0f rpm%s" % (
                what, t, n, e, "" if np.isnan(t4) else "; %d rpm after %.2f s, model %.2f s" % (PASS_RPM, t4, n4)))
    print("\nE9 as the throttle shuts, from a reading of 25 counts or more")
    for k in ("E9 closing", "E9 run-down"):
        what, unit, limit, least = LIMITS[k]
        print("   %s: %d %% within %g %s (%s): %s" % (what, least, limit, unit, SELECTED, ok(k)))
        for h, name in (("check", "the check half"), ("fit", "the half it was fitted on")):
            line(name, m[h][k], k)
            if len(m[h][k]):
                print("      rms %.1f Nm" % np.sqrt((m[h][k][:, 0] ** 2).mean()))
    return v


# --------------------------------------------------------------------------
# can-fail
# --------------------------------------------------------------------------

MUTANTS = [         # what, the figures changed, the check that must fail
    ("an inertia of 0.185", {"INERTIA": 0.185}, "E1"),
    ("an inertia of 0.276", {"INERTIA": 0.276}, "E1"),
    ("four cylinders make what all six do", {"FOUR_MAP_NM": 0.0}, "E2"),
    ("a map 15 % too low", {"MAP_NM": tuple(tuple(0.85 * v for v in r) for r in EN.MAP_NM)}, "E2"),
    ("a map that the reading reaches one column late", {"MAP_PCT": EN.MAP_PCT[1:] + (120.0,)}, "E2"),
    ("no idle governor", {"GOV_MAX": 0.0}, "E3"),
    ("the ECM idles at reading 0 only", {"IDLE_PCT": 0.0, "GOV_P": 0.0}, "E3"),
    ("four cylinders drag as all six do", {"FOUR_CUT_NM": 0.0}, "E4"),
    ("8 Nm less drag with the fuel off", {"CUT_NM": tuple(v + 8 for v in EN.CUT_NM)}, "E4"),
    ("no drag with the fuel off", {"CUT_NM": tuple(0.0 for _v in EN.CUT_NM)}, "E5 off"),
    ("25 Nm more at the floor", {"FLOOR_NM": tuple(v + 25 for v in EN.FLOOR_NM)}, "E5 on"),
    ("a shaft with half the inertia", {"INERTIA": 0.13}, "E5 on"),
    ("a fueled end 25 Nm lower", {"FLOOR_NM": tuple(v - 25 for v in EN.FLOOR_NM)}, "E6"),
    ("a cut-off end that stays at -41 Nm above 2500 rpm", {"CUT_NM": EN.CUT_NM[:3] + (-41.1,) * 3}, "E6"),
    ("fueling that takes 0.3 s", {"FUEL_LAG_S": 0.3}, "E7"),
    ("a floor that runs on in a straight line above 2500 rpm",
     {"FLOOR_NM": EN.FLOOR_NM[:5] + tuple(5.1 - 0.01176 * n for n in EN.FLOOR_RPM[5:])}, "E8"),
    ("a manifold that empties as fast as it fills", {"SHUT_LAG_S": 0.07}, "E9 closing"),
    ("a manifold that takes 0.8 s to empty", {"SHUT_LAG_S": 0.8, "CLOSING_S": 3.0}, "E9 closing"),
    ("a governor that learns all the way down to idle", {"LEARN_RPM": 1e9}, "E9 run-down"),
    ("a floor 5 Nm lower above 2500 rpm", {"FLOOR_NM": EN.FLOOR_NM[:5] + tuple(v - 5 for v in EN.FLOOR_NM[5:])}, "E8"),
]


def can_fail(data, caps):
    """Each mutant on the logs its check needs: the smog pass, or every fourth
    of the check half's others."""
    smog = [n for n in caps if n.startswith(SMOG)]
    rest = [n for n in caps if caps[n]["half"] == "check" and n not in smog][::4]
    need = {"E2": rest, "E3": rest, "E9 closing": rest, "E9 run-down": rest}
    caught = 0

    def run(check):
        w = "E2" if check == "E4" else check.split()[0]
        return verdicts(measure(data, caps, need.get(check, smog), (w,)), (w,))[check]
    control = {c: run(c) for c in sorted({m[2] for m in MUTANTS})}
    print("\ncan-fail, unchanged: %s" % ", ".join("%s %s" % (c, "passes" if v else "FAILS") for c, v in control.items()))
    for what, change, check in MUTANTS:
        was = {k: getattr(EN, k) for k in change}
        for k, v in change.items():
            setattr(EN, k, v)
        try:
            got = control[check] and not run(check)
        finally:
            for k, v in was.items():
                setattr(EN, k, v)
        caught += got
        print("    %-10s %-6s %s" % ("caught" if got else "SURVIVED", check, what))
    print("can-fail: %d of %d caught" % (caught, len(MUTANTS)))
    return caught == len(MUTANTS)


def make_pins(path):
    """engine/pins.json from {name: {"log", "half", "channels"}}"""
    with open(path, encoding="utf-8") as f:
        want = json.load(f)
    names = list(want)

    def one(i):
        w = want[names[i]]
        return dict(half=w["half"], channels=w["channels"], **captures.make_frames_pin([w["log"]], IDS))
    pins = pmap(one, len(names), jobs=JOBS)
    with open(PINS, "w", encoding="utf-8", newline="\n") as f:
        f.write('{\n "captures": {\n')
        f.write(",\n".join("  %s: %s" % (json.dumps(n), json.dumps(p)) for n, p in zip(names, pins)))
        f.write("\n }\n}\n")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--pin", metavar="NAMES.json", help="write engine/pins.json for these logs")
    a = ap.parse_args()
    t0 = time.monotonic()
    try:
        if a.pin:
            return make_pins(a.pin)
        with open(PINS, encoding="utf-8") as f:
            caps = json.load(f)["captures"]
        data = load(caps)
    except captures.CaptureError as e:
        print("REFUSED: %s" % e)
        return 2
    print("%d logs, each its pin (%d fit, %d check); %.1f h with the engine turning; read in %.0f s" % (
        len(caps), sum(c["half"] == "fit" for c in caps.values()), sum(c["half"] == "check" for c in caps.values()),
        sum(len(y) for r in data.values() for y in r) / 360000, time.monotonic() - t0))
    v = report(measure(data, caps, list(caps)))
    good, caught = all(v.values()), True
    if a.can_fail:
        caught = can_fail(data, caps)
    print("\nRESULT: engine checks: %s%s" % (
        "every one within its limit" if all(v.values()) else "NOT within the limit: " + ", ".join(k for k in v if not v[k]),
        "" if not a.can_fail else "; can-fail %s" % ("all caught" if caught else "NOT all caught")))
    return 0 if good and caught else 1


if __name__ == "__main__":
    sys.exit(main())
