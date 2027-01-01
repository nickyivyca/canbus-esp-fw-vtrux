#!/usr/bin/env python3
"""Mutants of interlock_judge's spec 6.6 judges (the failed-start count, Q96 and Q98, user,
2026-12-15): judge_failcount, judge_failcount_keyon, the gate's no_fresh_failcount and 0x5A0 in
trip 5. test_interlock_judge.py must fail on each BY A CHECK, not by crashing.

    python3.13 -B gen-inhibit/tools/bench/test_interlock_judge_failcount_mutants.py

Run from the reverse-it root, which goes on PYTHONPATH (the judge finds the project root from
sys.path when run as a copy). A mutant counts as killed only if the test prints at least one
FAIL line. The unmutated copy runs first, as the control: if it fails, no mutant is judged and
the run exits 1. Gen-inhibit tester, 2026-12-15.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "interlock_judge.py"
TEST = "test_interlock_judge.py"

MUTANTS = [
    ("release at 91, not 90", "FAILCOUNT_RELEASE = 90 ", "FAILCOUNT_RELEASE = 91 "),
    ("B5 read from B4", "int(h[10:12], 16)) for t, h in c.by_id", "int(h[8:10], 16)) for t, h in c.by_id"),
    ("a debounce: silent only from the next reading",
     'silent_from(c, v, t90, "no device 0x051 from the first reading of 90 on',
     'silent_from(c, v, (hi[1:] or hi)[0], "no device 0x051 from the first reading of 90 on'),
    ("the latch not judged", '    latch_and_flag(c, v, t90, "fail_count", t_end)\n',
     '    pass\n'),
    ("89 keeps inhibiting not checked", "            v.check(\"%d keeps inhibiting\" % below, not dis and gap,",
     "            v.check(\"%d keeps inhibiting\" % below, True,"),
    ("force POST not required", "        v.need(\"force-inhibit turned on (POST answered 200) before the first 90\", fp and fp[0].get(\"ok\")",
     "        v.need(\"force-inhibit turned on (POST answered 200) before the first 90\", True or fp[0].get(\"ok\")"),
    ("force: M held not required", "        v.need(\"force held the inhibit live in M up to the first 90\", n > 0,",
     "        v.need(\"force held the inhibit live in M up to the first 90\", True,"),
    ("key-on: the relatch not judged",
     '    silent_from(c, v, t_re, "no device 0x051 from the first reading of 90 after the key-on',
     '    silent_from(c, v, t_end + 1.0, "no device 0x051 from the first reading of 90 after the key-on'),
    ("key-on: the key-off not required", '    v.need("the key reads off after the first latch", len(off) >= 5,',
     '    v.need("the key reads off after the first latch", True,'),
    ("gate: 0x5A0 may be present", '        v.need("no 0x5A0 from the stimulus", not c.times(FAILCOUNT_ID),',
     '        v.need("no 0x5A0 from the stimulus", True,'),
    ("gate: 0x5A0 not among the other conditions",
     "           and (blk == \"no_fresh_failcount\" or c.times(FAILCOUNT_ID)), \"\")",
     "           and True, \"\")"),
    ("trip 5: 0x5A0's window 0.5 s", "0x054: 0.5, 0x471: 0.5, 0x5A0: 1.0}", "0x054: 0.5, 0x471: 0.5, 0x5A0: 0.5}"),
    ("trip 5: 0x5A0 named stale_shift", '0x639: "stale_shift", 0x5A0: "stale_failcount"}',
     '0x639: "stale_shift", 0x5A0: "stale_shift"}'),
    # The window of the gate's block (2026-12-31, run dc15)
    ("gate: the block judged to the recording's end", "if i < 0x7F0)", "if i < 0x800)"),
    ("gate: the block's window ends 1.5 s early", "stimulus_end(c))\n", "stimulus_end(c) - 1.5)\n"),
    ("gate: no abort judged only in the block's window",
     '"%d pages" % len(pages))\n    v.check("no abort", not ab, "abort at %s s" % ab if ab else "")',
     '"%d pages" % len(pages))\n    v.check("no abort", not [1 for t, d in pages if int(d["diag_abort_reason"]) != 0], "")'),
    ("gate: the pages counted over the recording",
     '    pages = pages_between(pages, t_arm, stimulus_end(c))\n    v.need("0x7F8 pages while armed", len(pages) >= 2, "%d" % len(pages))\n',
     '    v.need("0x7F8 pages while armed", len(pages) >= 2, "%d" % len(pages))\n    pages = pages_between(pages, t_arm, stimulus_end(c))\n'),
]


def main():
    root = os.getcwd()
    base = gi_paths.scratch("mutants-interlock_failcount_mutants")   # the worktree's scratch/ (AGENTS.md)
    killed = errors = 0
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(os.path.join(d, "scratch"))
        src = open(os.path.join(HERE, SRC), encoding="utf-8", newline="").read()
        nl = "\r\n" if "\r\n" in src else "\n"
        o, w = (old or "").replace("\n", nl), (new or "").replace("\n", nl)
        if old is not None and src.count(o) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(o)))
            errors += 1
            continue
        open(os.path.join(d, SRC), "w", encoding="utf-8", newline="").write(src if old is None else src.replace(o, w))
        shutil.copy(os.path.join(HERE, TEST), d)
        r = subprocess.run([sys.executable, os.path.join(d, TEST), os.path.join(d, "scratch")],
                           cwd=root, env=dict(os.environ, PYTHONPATH=HERE + os.pathsep + root),
                           capture_output=True, text=True)
        fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL")]
        crashed = "Traceback" in r.stderr
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d, %d FAIL%s%s)" % ("PASS    " if ok else "FAILED  ", name, r.returncode,
                                                       len(fails), ", CRASHED" if crashed else "",
                                                       ("; " + fails[0][:90]) if fails else ""))
            if not ok:
                gi_paths.remove_tree(base)
                print("\nthe control FAILS: no mutant is judged, so none is killed")
                return 1
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s%s)" % (
            "KILLED  " if dead else "SURVIVED", n, name, r.returncode, len(fails),
            ", CRASHED" if crashed else "", ("; " + fails[0][:90]) if fails else ""))
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
