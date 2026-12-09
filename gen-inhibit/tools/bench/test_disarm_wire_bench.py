#!/usr/bin/env python3
"""Test of disarm_wire_bench.py's analysis (no bench): the verdict from made-up cycles, witness
frames and bus-error frames. Gen-inhibit tester, 2026-12-09.

    python3.13 -B test_disarm_wire_bench.py [--mutants]
--mutants: ad hoc mutants of disarm_wire_bench.py, each in a copy in the worktree's scratch/,
each must make a check fail.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import disarm_wire_bench as D   # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print("  %s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %s" % (detail,)))
    if not ok:
        FAILS.append(name)


def vcm_and_device(t0, n, answered=True):
    """n VCM 0x051 every 10 ms from t0, each followed 0.3 ms later by the device's
    byte-identical copy when answered (frames [(t, id, hex)])."""
    out = []
    for k in range(n):
        h = "080080ff7f%02x" % (k & 0x0F)
        t = t0 + k * 0.010
        out.append((t, 0x051, h))
        if answered:
            out.append((t + 0.0003, 0x051, h))
    return out


def cycles(n, t0=10.0, every=4.0, live=True, posted=True):
    out = []
    for k in range(n):
        c = {"k": k, "arm_posted": t0 + k * every, "live_after_s": 1.8 if live else None}
        if posted:
            c["disarm_posted"] = t0 + k * every + 2.5
        out.append(c)
    return out


def main():
    cs = cycles(5)
    frames = []
    for c in cs:
        frames += vcm_and_device(c["disarm_posted"] - 0.6, 60, answered=True)
    frames.sort()
    a = D.analyse(cs, frames, [], 0.0, 100.0)
    check("5 live disarms, no error frames -> PASS", a["verdict"] == "PASS", a)
    check("each cycle counts the device's answers in the 0.5 s before its disarm",
          all(r["answers_before"] > 0 for r in a["per_cycle"]), [r["answers_before"] for r in a["per_cycle"]])
    a = D.analyse(cs, frames, [cs[2]["disarm_posted"] + 0.0004], 0.0, 100.0)
    check("one error frame 0.4 ms after a disarm -> FAIL, naming that cycle",
          a["verdict"] == "FAIL" and "[2]" in a["why"] and a["per_cycle"][2]["errors_near"] == 1, a["why"])
    a = D.analyse(cs, frames, [50.0], 0.0, 100.0)
    check("an error frame away from every disarm still fails the run (0 on the witness)",
          a["verdict"] == "FAIL" and a["errors_total"] == 1, a["why"])
    a = D.analyse(cs, frames, [cs[0]["disarm_posted"] - 0.09], 0.0, 100.0)
    check("an error frame 0.09 s before a disarm is listed near it", a["per_cycle"][0]["errors_near"] == 1,
          a["per_cycle"][0])
    a = D.analyse(cs, frames, [150.0], 0.0, 100.0)
    check("an error frame after the replay's end is outside the run", a["verdict"] == "PASS", a)
    bad = cycles(5)
    bad[3]["live_after_s"] = None
    a = D.analyse(bad, frames, [], 0.0, 100.0)
    check("a cycle that never went live -> VOID, not PASS", a["verdict"] == "VOID" and "4 of 5" in a["why"], a)
    a = D.analyse(cycles(5, posted=False), frames, [], 0.0, 100.0)
    check("no disarm posted -> VOID", a["verdict"] == "VOID", a)
    a = D.analyse([], frames, [], 0.0, 100.0)
    check("no cycles -> VOID", a["verdict"] == "VOID", a)
    check("device_answers: a run of two identical 0x051 holds one device frame",
          D.device_answers([(1.0, 0x051, "aa"), (1.0003, 0x051, "aa"), (1.01, 0x051, "ab")], 0.0, 2.0) == 1)
    check("device_answers: no repeat, no device frame",
          D.device_answers([(1.0, 0x051, "aa"), (1.01, 0x051, "ab")], 0.0, 2.0) == 0)
    # the witness is closed before it is read, so it is read with closed_clocked(): clocked() after
    # close() reads every closed witness as dead (run f205's B28: VOID with 30 of 30 cycles done).
    # closed_clocked() itself, on a live, a closed and a dead witness: test_busywait_witnesses.py.
    src = open(os.path.join(os.path.dirname(os.path.abspath(D.__file__)), "disarm_wire_bench.py")).read()
    tail = src[src.index("        wit.close()\n"):]
    check("run: the closed witness is read with closed_clocked(), not clocked()",
          "wit.closed_clocked()" in tail and "wit.clocked()" not in src, "")
    print("PASS" if not FAILS else "FAIL: %d" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("errors outside the disarm windows ignored", "    elif out[\"errors_total\"]:", "    elif any(r.get(\"errors_near\") for r in out[\"per_cycle\"]):"),
    ("a cycle not live still judged", "    if len(done) < len(cycles) or not cycles:", "    if not cycles:"),
    ("the run window ignored", "    out = {\"errors_total\": count_in(errs, t_start, t_end), \"per_cycle\": []}",
     "    out = {\"errors_total\": len(errs), \"per_cycle\": []}"),
    ("the window before a disarm dropped", "            row[\"errors_near\"] = count_in(errs, tp - BEFORE_S, tp + AFTER_S)",
     "            row[\"errors_near\"] = count_in(errs, tp, tp + AFTER_S)"),
    ("FAIL read as PASS", "        out[\"verdict\"] = \"FAIL\"", "        out[\"verdict\"] = \"PASS\""),
    ("the closed witness read with clocked()", "frames, errs, clock = wit.closed_clocked()",
     "frames, errs, clock = wit.clocked()"),
]


def mutants():
    top = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    root = os.path.join(top, "scratch", "gen-inhibit-tests")
    os.makedirs(root, exist_ok=True)
    base = tempfile.mkdtemp(prefix="disarm_wire_mutants-", dir=root)
    killed = 0
    try:
        src = open(os.path.join(HERE, "disarm_wire_bench.py")).read()
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("ERROR    %s: the edit matched %d times" % (name, src.count(old)))
                continue
            d = os.path.join(base, "m")
            if os.path.isdir(d):
                shutil.rmtree(d)
            os.makedirs(d)
            shutil.copy2(os.path.join(HERE, "test_disarm_wire_bench.py"), d)
            open(os.path.join(d, "disarm_wire_bench.py"), "w").write(src.replace(old, new))
            # the copy's folder first (the mutant), then this folder for what it imports
            r = subprocess.run([sys.executable, "-B", "test_disarm_wire_bench.py"], cwd=d, capture_output=True,
                               text=True, env=dict(os.environ, PYTHONPATH=HERE))
            k = r.returncode != 0 and "Traceback" not in r.stderr
            killed += k
            print("%s %s" % ("killed  " if k else "SURVIVED", name))
        print("%d of %d killed" % (killed, len(MUTANTS)))
    finally:
        shutil.rmtree(base)
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
