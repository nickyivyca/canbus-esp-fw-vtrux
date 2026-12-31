#!/usr/bin/env python3
"""evap_start_bench.py's judge on made-up wires, with no bench. Gen-inhibit tester, 2026-12-31.
    python3.13 -B test_evap_start_bench.py [--mutants]"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("EVAP_START_DIR") or HERE)
sys.path.append(HERE)
import evap_start_bench as E            # noqa: E402

CHECKS = []
RPM = lambda d: int.from_bytes(d[:2], "little")         # noqa: E731
KEY = lambda d: d[0] >> 4 & 1                           # noqa: E731


def check(name, ok, detail=""):
    CHECKS.append(bool(ok))
    print("%-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else ": %s" % (detail,)))


def wire(live=2.0, ask=2.9, turn=3.7, end=6.0, key_on=None, skip=(), stale=False, trip=0.3, page=False, speed_only=False, late=0.0003, edges=1, double=(), torque_first=False):
    """(the replay, the witness's frames). The VCM's 0x051 every 10 ms, but each 7th comes 1 ms after the one before it, as in the truck's
    logs; other frames behind each; the engine turns from `turn`."""
    rep, wit = [], [(9.0, 0x7F1, bytes(8))] if page else []
    for n in range(int(end * 100)):
        t = n * 0.010 - (0.009 if n % 7 == 6 else 0)
        d = bytes([0x08, 0, 0x80, 0xFF, 0x7F, n & 15])
        if ask is not None and n >= round(ask * 100):
            d = bytes([0x0B, 0, 0x80, 0x20, 0x83, n & 15]) if speed_only else bytes([0x0B, 0x48, 0x81, 0x20, 0x83, n & 15])
            if torque_first and n < round(ask * 100) + 2:          # as on the truck: the torque comes before the speed reference
                d = bytes([0x0B, 0x48, 0x81, 0xFF, 0x7F, n & 15])
        rep.append((t, 0x051, d))
        wit.append((10 + t, 0x051, d))
        if live is not None and n >= round(live * 100) and (turn is None or t < turn + trip) and n not in skip:
            a = bytes([8, 0, 0x80, d[3], d[4], (d[5] + (0 if stale else 1)) & 15])
            wit.append((10 + t + late, 0x051, a))
            if n in double:
                wit.append((10 + t + late + 0.0001, 0x051, a))
        if key_on is None:
            k = 1
        else:
            k = 0 if key_on - 1 <= t < key_on or (edges == 2 and key_on + 0.5 <= t < key_on + 1) else 1
        for i, x in ((0x592, bytes([k << 4])), (0x054, (800 if turn is not None and t >= turn else 0).to_bytes(2, "little"))):
            rep.append((t + 0.0006, i, x))
            wit.append((10 + t + 0.0006, i, x))
    return rep, sorted(wit, key=lambda f: f[0])


def run(case="cold", drop=0, drop_last=False, out1=None, want=None, **kw):
    rep, wit = wire(**kw)
    if drop:
        n = [i for i, f in enumerate(wit) if f[1] == 0x592][:drop]
        wit = [f for i, f in enumerate(wit) if i not in n]
    if drop_last:
        wit = [f for f in wit if f[0] < 15.0 or f[1] != 0x592]
    v, why, fig = E.judge(case, wit, rep, RPM, KEY, out1=out1, want_out1=want)
    return v, "; ".join(why), fig


def checks():
    v, why, f = run()
    check("live before the request, each frame answered: PASS", v == "PASS", (v, why))
    check("the margin, live and the request are measured", (f["live_s"], f["first_request_s"], f["margin_s"], f["turning_s"]) == (2.0003, 2.9, 0.8997, 3.7106), f)
    check("the answers after the engine turns are recorded", 0.2 < f["last_answer_after_turning_s"] < 0.3 and f["asking"] == 82, f)
    check("a speed reference alone is a request", run(speed_only=True)[2].get("first_request_s") == 2.9)
    check("a torque alone is a request", run(torque_first=True)[2].get("first_request_s") == 2.9, run(torque_first=True))
    v, why, f = run(live=2.95)
    check("live after the first request: FAIL", v == "FAIL" and "after the first request" in why and f["margin_s"] < 0, (v, why, f))
    check("live at the very frame of the request: FAIL", run(live=2.9)[0] == "FAIL", run(live=2.9))
    v, why, f = run(live=None)
    check("a bus with no device is never live, though VCM frames come 1 ms apart", v == "FAIL" and why == "never live" and f["margin_s"] is None, (v, why, f))
    v, why, f = run(skip=(320,))
    check("one request with no answer: FAIL", v == "FAIL" and "1 of" in why and f["missing"] == 1, (v, why, f))
    check("one frame before the request with no answer: FAIL", run(skip=(250,))[0] == "FAIL")
    check("a missing answer after the engine turns is none", run(skip=(380, 381))[0] == "PASS")
    v, why, f = run(stale=True)
    check("a device with the VCM's own counter fails, by its frames", v == "FAIL" and "not the answer" in why, (v, why))
    v, why, f = run(double=(310,))
    check("a second answer fails", v == "FAIL" and "1 0x051 of the device" in why, (v, why))
    check("no request: VOID", run(ask=None)[0] == "VOID")
    check("the engine turns before the request: VOID", run(turn=2.5)[0] == "VOID")
    check("the engine turns too soon: VOID", run(turn=2.95)[0] == "VOID")
    check("50 requests are enough, 49 are not", run(turn=3.385)[2]["asking"] == 50 and run(turn=3.385)[0] == "PASS" and run(turn=3.375)[0] == "VOID", run(turn=3.385))
    check("an engine that never turns is judged to the end", run(turn=None)[0] == "PASS", run(turn=None))
    check("a witness that lost a frame: VOID", run(drop=1)[0] == "VOID")
    check("... but not one after the engine turned", run(drop_last=True)[0] == "PASS", run(drop_last=True))
    check("the 12 V at its place", run(out1=-1.40, want=-1.49)[0] == "PASS")
    check("the 12 V 0.2 s late, or not known: VOID", run(out1=-1.29, want=-1.49)[0] == "VOID" == run(want=-1.49)[0])
    check("... but a FAIL stays a FAIL", run(want=-1.49, skip=(320,))[0] == "FAIL" and run(want=-1.49, live=None)[0] == "FAIL")
    check("the device's own page before the replay is not its start", run(page=True)[2]["live_s"] == 2.0003, run(page=True)[2])
    v, why, f = run("rekey", key_on=1.5)
    check("rekey: the times count from the key-on", v == "PASS" and f["live_s"] == 0.4997 and f["first_request_s"] == 1.3994, (v, why, f))
    check("rekey: an answer from before the key-off is not live", run("rekey", key_on=1.5, live=0.2, skip=range(50, 600))[1] == "never live")
    check("rekey: no key-on edge, or two: VOID", run("rekey")[0] == "VOID" == run("rekey", key_on=1.5, edges=2)[0])
    rows = lambda *v: [{"verdict": x, "must": m} for x, m in v]                 # noqa: E731
    check("the case: a recorded row does not count", E.overall(rows(("PASS", True), ("FAIL", False))) == "PASS")
    check("the case: FAIL before VOID, and VOID is no PASS", E.overall(rows(("VOID", True), ("FAIL", True))) == "FAIL" and E.overall(rows(("VOID", True), ("PASS", True))) == "VOID"
          and E.overall([]) == "VOID")
    p = E.plan("cold")
    check("cold: each start with the 12 V 1.49 s before and at the first frame; only the first must pass", len(p) == 6 and
          [(x[2], x[3]) for x in p[:2]] == [(-1.49, True), (0.0, False)] and len({x[1] for x in p}) == 3 and all(x[3] for x in E.plan("rekey")), p)


MUTANTS = [
    ("a request by speed is not seen", ' or (d[3] | d[4] << 8) >= 0x8000', ""),
    ("a request by torque is not seen", 'd[1:3] != b"\\x00\\x80" or ', ""),
    ("the answer's bytes are not checked", "answer_to(by_time[vcm]) in bytes_at[t] and", "True and"),
    ("a second answer is one", "and vcm not in answered\n", "\n"),
    ("odd frames do not fail", "    if odd:\n", "    if False:\n"),
    ("odd frames after the engine turned count", "elif t <= at[end]:", "elif t >= at[end]:"),
    ("live at the request passes", "live is None or live >= at[req]", "live is None or live >= at[req] + 0.02"),
    ("late is not judged", "live is None or live >= at[req]", "live is None"),
    ("missing answers do not fail", "    if lost:\n", "    if False:\n"),
    ("answers are wanted after the engine turns", "end = turn if turn is not None else len(src) - 1", "end = len(src) - 1"),
    ("too few requests pass", "if len(asking) < MIN_ASKING:", "if False:"),
    ("49 requests are enough", "MIN_ASKING = 300, 50", "MIN_ASKING = 300, 49"),
    ("a witness that lost frames passes", 'return "VOID", voids + ["the witness has no', 'return "PASS", voids + ["the witness has no'),
    ("the whole replay must be there", "if len(at) <= end:", "if len(at) < len(src):"),
    ("the 12 V's place is not judged", "abs(out1 - want_out1) > OUT1_TOL_S", "False"),
    ("an unknown 12 V passes", "(out1 is None or abs(out1 - want_out1) > OUT1_TOL_S)", "(out1 is not None and abs(out1 - want_out1) > OUT1_TOL_S)"),
    ("rekey counts from the first frame", "zip(k, k[1:]) if not a[1] and b[1]] if case", "zip(k, k[1:]) if not a[1] and b[1]][:1] and [0] if case"),
    ("two key-ons are one", "if len(on) != 1:", "if not on:"),
    ("an answer from before the key-on is live", "        if t < start:\n            continue\n", ""),
    ("a VOID outranks a FAIL", '    if fails:\n        return "FAIL"', '    if fails and not voids:\n        return "FAIL"'),
    ("a recorded row counts", 'for r in rows if r["must"]]', "for r in rows]"),
    ("a VOID row is no matter", 'all(x == "PASS" for x in v)', 'all(x != "FAIL" for x in v)'),
    ("the 12 V at the first frame must pass", "(0.0, False)", "(0.0, True)"),
    ("the engine turns at 900 rpm", "TURNING_RPM, MIN_ASKING = 300,", "TURNING_RPM, MIN_ASKING = 900,"),
]


def mutants():
    import shutil
    import tempfile
    src, bad = open(os.path.join(HERE, "evap_start_bench.py"), encoding="utf-8").read(), 0
    base = os.path.join(HERE, "..", "..", "..", "scratch", "gen-inhibit-tests")
    for name, old, new in MUTANTS:
        d = tempfile.mkdtemp(prefix="evap_start_", dir=base)
        try:
            if src.count(old) != 1:
                print("ERROR    %s: its text is there %d times" % (name, src.count(old)))
                bad += 1
                continue
            with open(os.path.join(d, "evap_start_bench.py"), "w", encoding="utf-8") as fh:
                fh.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=dict(os.environ, EVAP_START_DIR=d), capture_output=True, text=True)
            hit = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            print("%-8s %s: %s" % ("KILLED" if hit else "SURVIVED" if r.returncode == 0 else "ERROR", name, hit[0][:120] if hit else r.stderr[-200:]))
            bad += not hit
        finally:
            shutil.rmtree(d)
    print("%d of %d planted faults caught" % (len(MUTANTS) - bad, len(MUTANTS)))
    return bad


if __name__ == "__main__":
    checks()
    print("%d checks, %d failed" % (len(CHECKS), CHECKS.count(False)))
    sys.exit(1 if False in CHECKS or ("--mutants" in sys.argv and mutants()) else 0)
