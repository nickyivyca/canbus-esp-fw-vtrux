"""C6 of gene_check.py: the scale and the zero of 0x054's speed, B0-B1.

It is measured against two references that need no DBC for 0x054:
  position  B2-B3 of the same frame, LE16. It turns with the shaft, 65536
            counts a turn. Its turns in a window give the mean speed.
  ECM       0x0C9 Engine_Speed, 0.25 rpm a count, on the OBD bus. Only
            windows where both speeds are flat are used, so a delay between
            the buses cannot bend the fit.
x is the raw value less 0x7FFF. In y = a x + b, a zero of 0x7FFF and a scale of
1 give a = 1 and b = 0. A value rounded down adds 0.5 to b while the shaft
turns.
"""

import collections
import statistics as st

ZERO = 0x7FFF
TURN = 65536
WINDOW_S = 4.0
ECM_ID = 0x0C9
OBD_ANCHORS = {0x040, 0x041, 0x042, 0x043, 0x044}   # the traction inverter's
VEHICLE_ONLY = {0x1E5, 0x500}                       # there 0x0C9 is the VCM's


def obd_bus(buses):
    """The one bus with at least three of the OBD bus's own ids and none of
    the vehicle bus's; None when not exactly one has them. `buses` is
    {bus: {id: frames}}."""
    got = [b for b, by in buses.items()
           if len(OBD_ANCHORS & set(by)) >= 3 and not VEHICLE_ONLY & set(by)]
    return got[0] if len(got) == 1 else None


def decode(frames):
    """[(t, speed, position)] of 0x054"""
    return [(t, (d[0] | d[1] << 8) - ZERO, d[2] | d[3] << 8)
            for t, d in frames if len(d) >= 4]


def turning(r):
    """[(mean speed read, speed by the position, highest reading off 0)] in
    windows of 4 s with no gap over 25 ms"""
    out, i = [], 0
    while i < len(r) - 1:
        j, counts, area = i, 0, 0.0
        while j + 1 < len(r) and r[j][0] - r[i][0] < WINDOW_S:
            dt = r[j + 1][0] - r[j][0]
            if dt > 0.025:
                break
            v = (r[j][1] + r[j + 1][1]) / 2
            step = (r[j + 1][2] - r[j][2]) % TURN
            counts += step + TURN * round((v / 60 * dt * TURN - step) / TURN)
            area += v * dt
            j += 1
        span = r[j][0] - r[i][0]
        if span >= WINDOW_S - 0.1:
            still = len({p for _t, _v, p in r[i:j + 1]}) == 1
            out.append((area / span, counts / TURN / span * 60, still))
        i = max(j, i + 1)
    return out


def flat(r, ecm):
    """[(mean speed read, the ECM's)] in windows of 2 s, flat on both"""
    a, b = collections.defaultdict(list), collections.defaultdict(list)
    for t, v, _p in r:
        a[int(t // 0.25)].append(v)
    for t, d in ecm:
        b[int(t // 0.25)].append((d[1] << 8 | d[2]) / 4.0)
    out, done = [], -1
    for k in sorted(a):
        ks = range(k, k + 8)
        if k <= done or any(len(a.get(n, ())) < 15 or len(b.get(n, ())) < 5 for n in ks):
            continue
        x, y = [st.fmean(a[n]) for n in ks], [st.fmean(b[n]) for n in ks]
        if (st.fmean(y) > 400 and max(x) - min(x) < 8 and max(y) - min(y) < 8
                and all(abs(st.fmean(s[4:]) - st.fmean(s[:4])) < 2 for s in (x, y))):
            out.append((st.fmean(x), st.fmean(y)))
            done = k + 7
    return out


def line(p):
    """a, b, and b with a = 1, of y = a x + b"""
    x, y = [q[0] for q in p], [q[1] for q in p]
    f = st.linear_regression(x, y)
    return f.slope, f.intercept, st.fmean(q - w for w, q in p)


def measure(r054, ecm, change=lambda v: v):
    """One capture's windows. `change` is a mutant's, on the speed read."""
    r = [(t, change(v), p) for t, v, p in decode(r054)]
    w = turning(r)
    return {"still": [x for x, _y, still in w if still],
            "turning": [(x, y) for x, y, _s in w if y > 300],
            "flat": flat(r, ecm) if ecm else []}


MUTANTS = {"a zero of 0x8000": lambda v: v - 1,
           "a scale of 0.9996": lambda v: v / 0.9996,
           "speeds rounded down to 4 rpm": lambda v: v // 4 * 4}


def figures(ms):
    """The figures of all the captures together."""
    still = [x for m in ms for x in m["still"]]
    turn = [p for m in ms for p in m["turning"]]
    ecm = [p for m in ms for p in m["flat"]]
    out = {"still_windows": len(still), "turning_windows": len(turn), "flat_windows": len(ecm)}
    if still:
        out["read_while_still_rpm"] = [round(min(still), 3), round(max(still), 3)]
    for name, p in (("position", turn), ("ecm", ecm)):
        if len(p) > 20:
            a, b, b1 = line(p)
            out[name] = {"rpm_a_count": round(a, 6), "rpm_at_0x7FFF": round(b, 3),
                         "rpm_at_0x7FFF_with_1_a_count": round(b1, 3),
                         "from_to_rpm": [round(min(x for x, _ in p)), round(max(x for x, _ in p))]}
    return out


def finding(f):
    """With the shaft still to one count of 65536 for 4 s, 0x054 reads
    0x7FFF. At 1 rpm the shaft would turn 4369 counts in that time."""
    lo, hi = f.get("read_while_still_rpm", (9, 9))
    return f["still_windows"] >= 20 and abs(lo) < 0.1 and abs(hi) < 0.1


def report(ms, muts, rep):
    f = figures(ms)
    print("\nC6 the speed on 0x054, x = raw - 0x7FFF")
    print("    still: %d windows of 4 s in which the position did not move by one count; read %s rpm" % (
        f["still_windows"], f.get("read_while_still_rpm")))
    for name, n in (("position", "turning_windows"), ("ecm", "flat_windows")):
        g = f.get(name)
        if g:
            print("    against %-8s %5d windows, %d to %d rpm: %.6f rpm a count, %+.3f rpm at 0x7FFF; with 1 a count, %+.3f" % (
                name + ":", f[n], *g["from_to_rpm"], g["rpm_a_count"], g["rpm_at_0x7FFF"],
                g["rpm_at_0x7FFF_with_1_a_count"]))
    ok = finding(f)
    print("    the still shaft reads 0x7FFF: %s" % ("HOLDS" if ok else "DOES NOT HOLD"))
    for m, res in muts.items():
        g = figures(res)
        hit = not finding(g) or any(
            abs(g[k]["rpm_a_count"] - f[k]["rpm_a_count"]) > 0.0002
            or abs(g[k]["rpm_at_0x7FFF_with_1_a_count"] - f[k]["rpm_at_0x7FFF_with_1_a_count"]) > 0.3
            for k in ("position", "ecm") if k in f)
        rep.mutant("C6 " + m, hit)
    rep.mutant("C6 no still window", not finding(dict(f, still_windows=0)))
    return ok
