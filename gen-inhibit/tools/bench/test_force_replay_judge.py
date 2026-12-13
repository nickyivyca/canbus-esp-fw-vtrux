#!/usr/bin/env python3
"""Tests force_replay_judge.py on made-up slices and witnesses.

    python3.13 -B test_force_replay_judge.py              # the checks; exit 1 on a failure
    python3.13 -B test_force_replay_judge.py --mutants    # each mutant must fail a check

Gen-inhibit tester, 2026-12-13. The slice is shaped as the night-1 one: 0x051 every 10 ms,
shift_lever_pos 4 for 10 ms at 10.733 s and from 12.325 s, GENE_RotSpd at 350 rpm for 40 ms
from 19.69 s, below 300 until 19.89 s, then 800 rpm (so t300 is the 0x054 at 19.894 s, and the
first run at 19.694 s must not count). The test encodes the frames by hand from the DBCs' bit
layouts; the judge decodes them with cantools. The witness is the slice on another clock with a
modelled device: it answers each VCM 0x051 0.5 ms after it while live and not latched, with the
next counter, and sends 0x7F1 and 0x7F8 once a second. Each case changes one thing.
"""
import os
import subprocess
import sys

import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = "force_replay_judge.py"
FAILS = []
OFF = 1000.0                # the witness clock: source offset + OFF


def check(label, cond, detail=""):
    print("%s  %s%s" % ("PASS" if cond else "FAIL", label, ("  (%s)" % (detail,)) if detail != "" else ""))
    if not cond:
        FAILS.append(label)


def shift_at(t):
    if t < 6.85:
        return 0
    if 10.733 <= t < 10.743 or t >= 12.325:
        return 4
    return 3


def rpm_at(t, hold=None):
    if 19.69 <= t < 19.73:
        return 350
    if 19.73 <= t < 19.89:
        return -100
    if t >= 19.89 and (hold is None or t < 19.89 + hold):
        return 800
    return 0


def build(latch=20.195, live_from=0.5, rpm_hold=None, dr=lambda t: 0, live_bit=True, pages=True,
          abort=5, extra_dev=None, drop_replayed=False, seconds=23.0):
    """(src, wire): src [(offset, id, data)], wire [(t, id, data)] sorted."""
    src, wire = [], []
    n = int(round(seconds / 0.01))
    for k in range(n):
        t = k * 0.01
        src.append((t, 0x051, bytes([0x08, 0x00, 0x80, 0x00, 0x00, k & 0x0F])))
        src.append((t + 0.002, 0x639, bytes(6) + bytes([shift_at(t + 0.002) << 4, 0])))
        raw = rpm_at(t + 0.004, rpm_hold) + 32767
        src.append((t + 0.004, 0x054, bytes([raw & 0xFF, raw >> 8, 0, 0, 0])))
    for j, (t, i, d) in enumerate(src):
        if drop_replayed and j == len(src) - 1:       # only the count is short
            continue
        wire.append((t + OFF, i, d))
        if i == 0x051 and live_from <= t and (latch is None or t < latch):
            wire.append((t + 0.0005 + OFF, 0x051, d[:5] + bytes([(d[5] + 1) & 0x0F])))
    for s in range(int(seconds)):
        t = s + 0.3
        latched = latch is not None and t >= latch
        flags = (0xC2 if latched else (0x42 | (0x20 if live_bit else 0x00))) if t >= live_from else 0x42
        sp = shift_at(t)
        if pages:
            wire.append((t + OFF, 0x7F1, bytes([10, 0, 3, flags, dr(t), sp, 0x10, 0x27])))
        r = abort if latched else 0
        wire.append((t + 0.05 + OFF, 0x7F8, bytes([r, 0, 0, 0, 0, 0, 0, 0])))
    for t in extra_dev or []:
        wire.append((t + OFF, 0x051, bytes([0x08, 0x00, 0x80, 0x00, 0x00, 0x05])))
    wire.sort(key=lambda f: f[0])
    return src, wire


FORCE_OK = {"outcome": "posted", "key_read_s": 0.9, "post_s": [0.95, 0.97], "post_http": 200,
            "post_body": '{"force_inhibit":1}', "after": [0.97, 200, 1, True, 3], "deadline_s": 10.7}


def run(J, P, decoders, force=None, arm_void=(), **kw):
    src, wire = build(**kw)
    res = P.classify(src, wire, None, keep_frames=True)
    return J.judge(src, wire, res, FORCE_OK if force is None else force, list(arm_void), decoders)


def checks(J, P):
    dec = J.dbcs()
    v, f, r = run(J, P, dec)
    check("latch just after t300 + 0.3 s: PASS", v == "PASS", r)
    check("t300 is the 0x054 at 19.894 (the 40 ms run at 19.694 does not count)",
          f.get("t300_wire") is not None and abs(f["t300_wire"] - (OFF + 19.894)) < 1e-6
          and f["runs_before_t300"] and abs(f["runs_before_t300"][0][0] - (OFF + 19.694)) < 1e-6,
          (f.get("t300_wire"), f.get("runs_before_t300")))
    # 0x639 goes at k * 10 ms + 2 ms: the first one at or after 10.733 s is at 10.742 s
    check("shift 4 found at 10.742", f.get("shift4_src_s") is not None
          and abs(f["shift4_src_s"] - 10.742) < 1e-6, f.get("shift4_src_s"))
    check("the first unanswered is number 1", f.get("first_unanswered_place") == 1,
          f.get("first_unanswered_place"))
    check("0x7F1 pages with shift_pos 4 read", any(p[3] == 4 for p in f.get("status_0x7F1_through_shift4", [])),
          f.get("status_0x7F1_through_shift4"))
    check("the first 0x7F8 after reads 5", (f.get("first_0x7F8_after") or [0, 0])[1] == 5,
          f.get("first_0x7F8_after"))

    v, f, r = run(J, P, dec, latch=20.2001)
    check("latch after the first VCM 0x051 past the edge (number 2): PASS",
          v == "PASS" and f.get("first_unanswered_place") == 2, (v, f.get("first_unanswered_place"), r))
    v, f, r = run(J, P, dec, latch=20.2101)
    check("number 3 after the edge: FAIL", v == "FAIL" and f.get("first_unanswered_place") == 3,
          (v, f.get("first_unanswered_place"), r))
    v, f, r = run(J, P, dec, latch=19.995)
    check("latched 0.3 s after the 40 ms run (no restart on the dip): FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, latch=20.145)
    check("latched 0.25 s after t300: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, latch=None)
    check("never latched: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, extra_dev=[21.5055])
    check("a device 0x051 after the first unanswered: FAIL", v == "FAIL"
          and f.get("device_0x051_after_first_unanswered") == 1, r)
    v, f, r = run(J, P, dec, latch=12.33, dr=lambda t: 1 if t >= 12.33 else 0)
    check("M mode released at shift 4 (force not holding): FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, latch=10.745)
    check("stopped at the 10 ms shift 4 at 10.733: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, dr=lambda t: 1 if 14 <= t < 15 else 0)
    check("a 0x7F1 with disable_reason 1 while still answering: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, live_bit=False)
    check("0x7F1 shift_pos 4 with inhibit_live clear: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, pages=False)
    check("no 0x7F1 at all: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, abort=2)
    check("0x7F8 after the latch reads 2: FAIL", v == "FAIL", r)

    v, f, r = run(J, P, dec, force=dict(FORCE_OK, outcome="no key_on before the deadline", post_s=None))
    check("force never sent: VOID", v == "VOID", r)
    v, f, r = run(J, P, dec, force=dict(FORCE_OK, post_s=[10.70, 10.742]))
    check("force reply at the first shift 4: VOID", v == "VOID", r)
    v, f, r = run(J, P, dec, force=dict(FORCE_OK, post_s=[10.70, 10.741]))
    check("force reply 1 ms before the first shift 4: judged", v == "PASS", r)
    v, f, r = run(J, P, dec, force=dict(FORCE_OK, post_http=503))
    check("force answered 503: VOID", v == "VOID", r)
    v, f, r = run(J, P, dec, force=dict(FORCE_OK, after=[0.97, 200, 0, True, 3]))
    check("force answered 200, the page reads 0: FAIL", v == "FAIL", r)
    v, f, r = run(J, P, dec, live_from=11.0)
    check("not live before shift 4: VOID", v == "VOID", r)
    v, f, r = run(J, P, dec, arm_void=["the witness clock is host time"])
    check("an arm void reason: VOID", v == "VOID", r)
    v, f, r = run(J, P, dec, rpm_hold=0.25)
    check("no 0.3 s run in the slice: VOID", v == "VOID", r)
    v, f, r = run(J, P, dec, drop_replayed=True)
    check("a replayed frame missing from the witness: VOID", v == "VOID", r)

    check("trip4_start: a run that reaches 0.3 s exactly counts",
          J.trip4_start([(0.0, 300), (0.15, 400), (0.3, 300)])[0] == 0.0)
    check("trip4_start: a reading of 299 restarts",
          J.trip4_start([(0.0, 300), (0.1, 299), (0.2, 300), (0.45, 300), (0.49, 300)])[0] is None)
    check("trip4_start: 300 rpm counts, 299 does not",
          J.trip4_start([(0.0, 299), (0.1, 300), (0.4, 300)])[0] == 0.1)


def run_checks(path):
    import importlib.util
    sys.path.insert(0, os.path.dirname(path))
    spec = importlib.util.spec_from_file_location("force_replay_judge_under_test", path)
    J = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(J)
    import provenance_classifier as P
    checks(J, P)
    print("\n%d failure(s)" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("a dip below 300 does not restart", "        elif start is not None:\n            runs.append(",
     "        elif False:\n            runs.append("),
    ("299 rpm counts", "        if v >= TRIP4_RPM:\n", "        if v >= TRIP4_RPM - 1:\n"),
    ("the third after the edge allowed", "MAX_PLACE = 2 ", "MAX_PLACE = 3 "),
    ("unanswered before the edge allowed", "        if first_un < edge:\n", "        if False:\n"),
    ("device 0x051 after it not checked", "        if late:\n            fail.append(",
     "        if False:\n            fail.append("),
    ("disable_reason not checked", "    if bad_dr:\n", "    if False:\n"),
    ("inhibit_live not checked", "    if not_live:\n", "    if False:\n"),
    ("no shift 4 page passes", "    if not s4_pages:\n", "    if False:\n"),
    ("never latched passes",
     '        fail.append("every VCM 0x051 from shift 4 to the end was answered: trip 4 never stood down")',
     "        pass"),
    ("the force reply's time not checked", "        if s4 is not None and f[\"post_s\"][1] >= src[s4][0]:",
     "        if False:"),
    ("the page after force not checked", "        elif after[2] != 1:", "        elif False:"),
    ("a 503 reply judged", '    elif f.get("post_http") != 200:', "    elif False:"),
    ("not live before shift 4 judged", '    if not facts["last_vcm_before_shift4_answered"]:',
     "    if False:"),
    ("arm void reasons ignored", "    facts, fail, void = {}, [], list(arm_void or [])",
     "    facts, fail, void = {}, [], []"),
    ("unresolved ignored", '    if res.get("unresolved"):', "    if False:"),
    ("0x7F8 not checked", "        if st2 and st2[0][1] != ENGINE_TURNING:", "        if False:"),
    ("no 0.3 s run judged", "    if t300 is None:\n        void.append(", "    if False:\n        void.append("),
]


def mutants():
    base = gi_paths.scratch("mutants-force_replay_judge")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    me = open(os.path.abspath(__file__), encoding="utf-8", newline="").read()
    killed = errors = 0
    control_ok = False

    def run_one(name, text):
        d = os.path.join(base, name)
        os.makedirs(d)
        open(os.path.join(d, TARGET), "w", encoding="utf-8", newline="").write(text)
        open(os.path.join(d, "test_force_replay_judge.py"), "w", encoding="utf-8", newline="").write(me)
        return subprocess.run([sys.executable, "-B", os.path.join(d, "test_force_replay_judge.py")],
                              capture_output=True, text=True, cwd=d, timeout=600,
                              env=dict(os.environ, PYTHONPATH=HERE))

    try:
        r = run_one("control", src)
        control_ok = r.returncode == 0
        print("%s control  (exit %d) %s" % ("PASS    " if control_ok else "FAILED  ", r.returncode,
                                            (r.stdout.strip().splitlines() or [r.stderr[-200:]])[-1]))
        for n, (label, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, label, src.count(old)))
                errors += 1
                continue
            r = run_one("m%d" % n, src.replace(old, new))
            fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            # a judge that raises gives no verdict, so it is caught too; the line says which
            crashed = "Traceback" in r.stderr
            dead = r.returncode != 0 and (bool(fails) or crashed)
            if crashed and not fails:
                fails = ["the judge raised: %s" % r.stderr.strip().splitlines()[-1]]
            killed += dead
            print("%s m%d %s  (exit %d, %d FAIL; %s)" % ("KILLED  " if dead else "SURVIVED", n, label,
                                                         r.returncode, len(fails),
                                                         (fails[0] if fails else r.stderr[-150:])[:110]))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control_ok else 1


if __name__ == "__main__":
    if "--mutants" in sys.argv[1:]:
        sys.exit(mutants())
    sys.exit(run_checks(os.path.join(HERE, TARGET)))
