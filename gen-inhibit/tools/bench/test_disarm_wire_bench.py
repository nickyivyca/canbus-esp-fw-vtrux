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
import errtime_events as E      # noqa: E402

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
    check("an error frame after the replay's end is outside the run",
          a["verdict"] == "PASS" and a["errors_total"] == 0, a)
    # the error frame at an arm (2026-12-30): the next arm comes 0.6 s after a disarm, as on the bench
    near = cycles(5, every=3.1)
    arm3, off2 = near[3]["arm_posted"], near[2]["disarm_posted"]
    a = D.analyse(near, frames, [arm3 + 0.02], 0.0, 100.0)
    check("an error frame 20 ms after an arm, 0.62 s after a disarm: counted apart, not at the disarm -> PASS",
          a["verdict"] == "PASS" and a["errors_judged"] == 0 and a["per_cycle"][2]["errors_near"] == 0
          and a["per_cycle"][3]["errors_after_arm"] == 1, a)
    check("the PASS text gives the arm's error frame, its cycle and its time",
          "after an arm, counted apart: 1, cycle 3 20.0 ms" in a["why"], a["why"])
    check("the record keeps it in the total and in its own list",
          a["errors_total"] == 1 and a["errors_after_arm"] == [{"k": 3, "after_post_ms": 20.0}], a)
    a = D.analyse(near, frames, [arm3 - 0.001], 0.0, 100.0)
    check("an error frame 1 ms before the next arm is still at the disarm -> FAIL",
          a["verdict"] == "FAIL" and a["per_cycle"][2]["errors_near"] == 1, a["why"])
    a = D.analyse(near, frames, [arm3], 0.0, 100.0)
    check("an error frame at the arm's POST is after the arm", a["per_cycle"][3]["errors_after_arm"] == 1, a["why"])
    a = D.analyse(near, frames, [off2 + 0.0004, arm3 + 0.02], 0.0, 100.0)
    check("one at a disarm and one after an arm -> FAIL with 1 judged, and the arm's in the text",
          a["verdict"] == "FAIL" and a["errors_judged"] == 1 and "[2]" in a["why"]
          and "counted apart: 1, cycle 3" in a["why"], a["why"])
    a = D.analyse(near, frames, [arm3 + 0.51], 0.0, 100.0)
    check("an error frame 0.51 s after an arm is not the arm's -> FAIL, elsewhere",
          a["verdict"] == "FAIL" and a["errors_elsewhere"] == 1, a["why"])
    slow = [dict(c, arm_posted_done=c["arm_posted"] + 0.3) for c in near]
    a = D.analyse(slow, frames, [arm3 + 0.51], 0.0, 100.0)
    check("the arm's window runs from its answer when the answer was late", a["verdict"] == "PASS"
          and a["per_cycle"][3]["errors_after_arm"] == 1, a["why"])
    a = D.analyse(cs, frames, [cs[1]["disarm_posted"] + 1.45], 0.0, 100.0)
    check("no arm within 1.5 s: the disarm's window keeps its 1.5 s", a["per_cycle"][1]["errors_near"] == 1, a["why"])
    a = D.analyse(near, frames, [], 0.0, 100.0)
    check("no error frame: the text says 0 after an arm", a["why"].endswith("after an arm, counted apart: 0"), a["why"])
    early = [dict(c, disarm_posted=c["arm_posted"] + 0.4) for c in near]
    a = D.analyse(early, frames, [early[3]["disarm_posted"] - 0.05], 0.0, 100.0)
    check("in both an arm's window and a disarm's: the disarm's -> FAIL", a["verdict"] == "FAIL"
          and a["per_cycle"][3]["errors_near"] == 1, a["why"])
    check("/gi_errtime is read after every 15th cycle and after the last",
          [k for k in range(1, 41) if D.errtime_due(k, 40, 15)] == [15, 30, 40]
          and not any(D.errtime_due(k, 40, 0) for k in range(1, 41)), "")
    real_run = D.run
    try:
        D.run = lambda a: 99        # never the bench from this test
        got = [D.main(["--out", "x", "--errtime-every", n]) for n in ("17", "-1", "16", "0")]
    finally:
        D.run = real_run
    check("--errtime-every above the ring of 16, or below 0, is refused; 16 and 0 run", got == [2, 2, 99, 99], got)
    real = E.fetch
    try:
        rec = {"errtime": []}
        E.fetch = lambda f, label: {"http_status": 200, "answer": {"probe": "gi_errtime"}}
        good = D.errtime_read(rec, "/x/r.json", 15)
        E.fetch = lambda f, label: {"http_status": 404, "answer": None}
        other = D.errtime_read(rec, "/x/r.json", 30)

        def dead(f, label):
            raise OSError("no route")
        E.fetch = dead
        none = D.errtime_read(rec, "/x/r.json", 40)
    finally:
        E.fetch = real
    check("a /gi_errtime read is recorded with its file; no answer or another page is an error, not a crash",
          (good, other, none) == (True, False, False) and rec["errtime"][0] ==
          {"cycles_done": 15, "file": "r_errtime_015.json", "error": None}
          and "404" in rec["errtime"][1]["error"] and "no route" in rec["errtime"][2]["error"], rec)
    # 12.4 "No error frame at an arm" (2026-12-30)
    many = cycles(500, every=3.1)
    row = lambda cs, errs: D.arm_row(D.analyse(cs, [], errs, 0.0, 1e6))     # noqa: E731
    check("arm row: 500 arms, no error frame -> PASS", row(many, []) == ("PASS", "0 error frames after an arm in 500 arms from OFF"), row(many, []))
    got = row(many, [many[7]["arm_posted"] + 0.0152])
    check("arm row: one error frame after one arm of 500 -> FAIL, with its cycle and time", got[0] == "FAIL" and "cycle 7 15.2 ms" in got[1], got)
    check("arm row: 499 arms, no error frame -> VOID", row(many[:499], [])[0] == "VOID", row(many[:499], []))
    check("arm row: one error frame in 5 arms -> FAIL, not VOID", row(many[:5], [many[3]["arm_posted"] + 0.02])[0] == "FAIL")
    lost = [dict(c) for c in cycles(501, every=3.1)]
    lost[9]["live_after_s"] = None
    check("arm row: 500 of 501 cycles done -> VOID", row(lost, [])[0] == "VOID", row(lost, []))
    check("arm row: an error frame at a disarm is not this row's", row(many, [many[7]["disarm_posted"] + 0.01])[0] == "PASS")
    a = D.analyse(many, [], [many[7]["arm_posted"] + 0.0152], 0.0, 1e6)
    a.update(verdict="VOID", why="the witness: dead", witness_void=True)
    check("arm row: no witness -> VOID", D.arm_row(a) == ("VOID", "the witness: dead"), D.arm_row(a))
    check("both rows: the exit", [D.both_rows(*x) for x in (("PASS", "PASS"), ("PASS", "FAIL"), ("FAIL", "PASS"), ("VOID", "FAIL"),
                                                          ("PASS", "VOID"), ("VOID", "PASS"))] == [0, 1, 1, 1, 2, 2])
    d = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
    try:
        def saved(name, cs, errs, verdict="PASS", why=""):
            import gzip
            import json
            with gzip.open(os.path.join(d, name + "_w.json.gz"), "wt") as fh:
                json.dump({"clock": "", "frames": [], "errs": errs}, fh)
            p = os.path.join(d, name + ".json")
            with open(p, "w") as fh:
                json.dump({"when": name, "elf_sha256": "ab" * 32, "cycles": cs, "witness_file": name + "_w.json.gz", "replay_start": 0.0,
                           "replay_end": 1e6, "analysis": {"verdict": verdict, "why": why}}, fh)
            return p
        got = [D.main(["--judge", saved("a", many, [])]), D.main(["--judge", saved("b", many, [many[7]["arm_posted"] + 0.0152])]),
               D.main(["--judge", saved("c", many, [], "VOID", "the witness: dead")]), D.main(["--judge", saved("e", many[:100], [])])]
    finally:
        shutil.rmtree(d)
    check("--judge a saved run: PASS 0, an error frame at an arm 1, a dead witness 2, 100 arms 2", got == [0, 1, 2, 2], got)
    try:
        D.run = lambda a: 99
        got = [D.main(["--out", "x", "--arm-row", "--cycles", n]) for n in ("499", "500")]
    finally:
        D.run = real_run
    check("--arm-row with fewer than 500 cycles is refused", got == [2, 99], got)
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
    ("errors outside the disarm windows ignored", "    elif out[\"errors_judged\"]:", "    elif any(r.get(\"errors_near\") for r in out[\"per_cycle\"]):"),
    ("a cycle not live still judged", "    if len(done) < len(cycles) or not cycles:", "    if not cycles:"),
    ("the run window ignored", "    errs = [t for t in errs if t_start <= t <= t_end]\n", ""),
    ("the window before a disarm dropped", "tp - BEFORE_S <= t <= tp + AFTER_S", "tp <= t <= tp + AFTER_S"),
    ("a disarm's window not ended by the next arm", " and (nxt is None or t < nxt)", ""),
    ("the next arm's own time still the disarm's", "t < nxt)", "t <= nxt)"),
    ("a disarm's window cut to 1 s", "BEFORE_S, AFTER_S = 0.1, 1.5 ", "BEFORE_S, AFTER_S = 0.1, 1.0 "),
    ("errors after an arm judged", "\"errors_judged\": len(errs) - len(after_arm)", "\"errors_judged\": len(errs)"),
    ("errors after an arm not in the text", "    out[\"why\"] += \"; \" + arm_text\n", ""),
    ("the arm's window open to the disarm", "ARM_S = 0.5 ", "ARM_S = 5.0 "),
    ("the arm's window from its POST only", "(c.get(\"arm_posted_done\") or ta)", "ta"),
    ("an arm's window before a disarm's", "        if tp is not None and tp - BEFORE_S",
     "        if c.get(\"arm_posted\") and c[\"arm_posted\"] <= t <= c[\"arm_posted\"] + ARM_S:\n            return \"arm\", n\n"
     "        if tp is not None and tp - BEFORE_S"),
    ("/gi_errtime not read after the last cycle", "(done % every == 0 or done == cycles)", "(done % every == 0)"),
    ("more cycles between reads than the ring holds", "    if not 0 <= a.errtime_every <= ERRTIME_RING:", "    if a.errtime_every < 0:"),
    ("another page taken as a /gi_errtime answer", " and got[\"answer\"].get(\"probe\") == \"gi_errtime\"", " or True"),
    ("FAIL read as PASS", "        out[\"verdict\"] = \"FAIL\"", "        out[\"verdict\"] = \"PASS\""),
    ("arm row: error frames after an arm pass", "    if bad:\n        return \"FAIL\"", "    if False:\n        return \"FAIL\""),
    ("arm row: 100 arms are enough", "ROW_ARMS = 500 ", "ROW_ARMS = 100 "),
    ("arm row: a cycle not done is no matter", " or n < len(an[\"per_cycle\"]):", ":"),
    ("arm row: judged with no witness", "    if an.get(\"witness_void\"):\n", "    if False:\n"),
    ("both rows: a failed arm row does not fail the run", "return 1 if \"FAIL\" in (disarm, arm)", "return 1 if \"FAIL\" == disarm"),
    ("both rows: a VOID row passes", "if (disarm, arm) == (\"PASS\", \"PASS\") else 2", "if \"PASS\" in (disarm, arm) else 2"),
    ("--judge forgets that the witness was dead", "    if was[\"verdict\"] == \"VOID\" and was[\"why\"].startswith(\"the witness\"):", "    if False:"),
    ("--arm-row takes any number of cycles", "    if a.arm_row and a.cycles < ROW_ARMS:", "    if False:"),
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
