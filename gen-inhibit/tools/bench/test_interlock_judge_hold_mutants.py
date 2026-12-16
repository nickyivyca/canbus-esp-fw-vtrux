#!/usr/bin/env python3
"""Mutants of the spec 6.7 bench cases (the hold, Q99 to Q104, and gate condition 11's B5
clause, Q104; user, 2026-12-16): interlock_judge's judge_hold, judge_gate_fc_high and their
helpers, and interlock_bench's hold stimulus edits and hold POSTs. test_interlock_judge.py must
fail on each BY A CHECK, not by crashing.

    python3.13 -B gen-inhibit/tools/bench/test_interlock_judge_hold_mutants.py

Run from the reverse-it root, which goes on PYTHONPATH (the judge finds the project root from
sys.path when run as a copy). Each mutant edits one file, interlock_judge.py or
interlock_bench.py, in a copy beside the test, which imports the copy first. A mutant counts as
killed only if the test prints at least one FAIL line. The unmutated copy runs first, as the
control: if it fails, no mutant is judged and the run exits 1. Gen-inhibit tester, 2026-12-16.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders

HERE = os.path.dirname(os.path.abspath(__file__))
JUDGE = "interlock_judge.py"
BENCH = "interlock_bench.py"
TEST = "test_interlock_judge.py"

MUTANTS = [
    # (name, file, old, new)
    ("the hold read from diag_flags2 bit3", JUDGE, "HOLD_BIT = 4 ", "HOLD_BIT = 3 "),
    ("live through not checked", JUDGE, "    v.check(name, ans and gap <= CMD_WINDOW_S,",
     "    v.check(name, True,"),
    ("live through: the 0x7F1 pages not read", JUDGE,
     "for t, d in pg if flag(d, 0) or not flag(d, 5)]", "for t, d in pg if False]"),
    ("0x7F8 bit4 not compared", JUDGE, '                 if flag(d, HOLD_BIT, "diag_flags2") != bool(want)]',
     "                 if False]"),
    ("the page's hold not compared", JUDGE, 'if s.get("hold") != int(want)]', "if False]"),
    ("boot: the hold before the POST not judged", JUDGE, "    spans = [(t_start, t_on_s, 0)]\n", "    spans = []\n"),
    ("on=0: the relatch not judged", JUDGE,
     '            silent_from(c, v, re_[0], "no device 0x051 from the first reading of 90 after on=0',
     '            silent_from(c, v, t_end + 1.0, "no device 0x051 from the first reading of 90 after on=0'),
    ("key-on: the relatch not judged", JUDGE,
     '            silent_from(c, v, re_[0], "no device 0x051 from the first reading of 90 after the key-on (it',
     '            silent_from(c, v, t_end + 1.0, "no device 0x051 from the first reading of 90 after the key-on (it'),
    ("latched: silent only up to the hold POST", JUDGE,
     '        silent_from(c, v, t90, "no device 0x051 from the first 90 on, through the hold on")',
     '        silent_from(c, v, t90, "no device 0x051 from the first 90 on, through the hold on", t_end=t_on_s)'),
    ("hold and force POSTs taken as mode changes", JUDGE,
     "             and is_mode_post(p)]\n    t_stop", "             ]\n    t_stop"),
    ("M: the release not judged", JUDGE,
     '            silent_from(c, v, m4[0], "no device 0x051 after the first position 4',
     '            silent_from(c, v, t_end + 1.0, "no device 0x051 after the first position 4'),
    ("trip: not judged under the hold", JUDGE,
     '            judge_event_trip(c, dict(case, expect=case["trip"]), v)', "            pass"),
    ("gate held: going live not required", JUDGE,
     '        v.check("goes live with B5 90 or more (condition 11 passes when held)", bool(ans),',
     '        v.check("goes live with B5 90 or more (condition 11 passes when held)", True,'),
    ("gate held: arm_block not read", JUDGE, '               if block_name(d) in ("fail_count_high", "disabled")]',
     "               if False]"),
    ("B5 clause: silent only up to the first key-off", JUDGE,
     '    silent_from(c, v, t90, "no device 0x051 from the first 90 on, through every key-on")',
     '    silent_from(c, v, t90, "no device 0x051 from the first 90 on, through every key-on",'
     ' t_end=(ko[0][0] if ko else None))'),
    ("B5 clause: arm_block not compared", JUDGE, '    wrong = [(round(t, 2), block_name(d)) for t, d in pages if block_name(d) != "fail_count_high"]',
     "    wrong = []"),
    ("B5 clause: a hold POST allowed", JUDGE, '    v.need("no hold POST (not held)", not hold_posts(c),',
     '    v.need("no hold POST (not held)", True,'),
    ("B5 clause: 0x5A0 freshness not required", JUDGE,
     "                and nxt[0][0] - prev[-1][0] < WINDOW_S[FAILCOUNT_ID]):", "                and True):"),
    ("bench: the hold URIs swapped", BENCH,
     'HOLD_ON: "/gen_inhibit_hold?on=1",\n              HOLD_OFF: "/gen_inhibit_hold?on=0"}',
     'HOLD_ON: "/gen_inhibit_hold?on=0",\n              HOLD_OFF: "/gen_inhibit_hold?on=1"}'),
    ("bench: the hold POSTs not sent", BENCH,
     "    acts += [(t, HOLD_ON if on else HOLD_OFF, 0) for t, on in (hold_at_us or [])]", "    acts += []"),
    ("bench: the 0x5A0 gaps not cut", BENCH,
     "            if any(a <= t < b for a, b in gaps):\n                continue\n", ""),
    ("bench: key_offs ignored", BENCH, '    kos += [[int(a * 1e6), int(b * 1e6)] for a, b in ed.get("key_offs", [])]',
     "    kos += []"),
    ("bench: trip 1 from fault_from not written", BENCH, "        elif i == 0x617 and ff is not None and t >= ff:",
     "        elif i == 0x617 and ff is not None and t >= ff + 99e6:"),
]


def main():
    root = os.getcwd()
    base = gi_paths.scratch("mutants-interlock_hold_mutants")   # the worktree's scratch/ (AGENTS.md)
    killed = errors = 0
    for n, (name, fname, old, new) in enumerate([("the control: the unmutated copy", None, None, None)] + MUTANTS):
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(os.path.join(d, "scratch"))
        bad = False
        for f in (JUDGE, BENCH):
            src = open(os.path.join(HERE, f), encoding="utf-8", newline="").read()
            if f == fname:
                nl = "\r\n" if "\r\n" in src else "\n"
                o, w = old.replace("\n", nl), new.replace("\n", nl)
                if src.count(o) != 1:
                    print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(o)))
                    errors += 1
                    bad = True
                    break
                src = src.replace(o, w)
            open(os.path.join(d, f), "w", encoding="utf-8", newline="").write(src)
        if bad:
            continue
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
