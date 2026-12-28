#!/usr/bin/env python3
"""Mutants of inhibit_score.py, and of what replay_inhibit.py prints of a no_frames score;
test_inhibit_score.py must fail on each BY A CHECK. A crash is not a kill, and an edit
that does not apply is an error.

    python3.13 -B gen-inhibit/tools/test_inhibit_score_mutants.py

Each mutant is a copy of inhibit_score.py in the worktree's scratch/ with one edit, which
the test loads through INHIBIT_SCORE_UNDER_TEST. The unmutated copy runs first, as the
control: if it fails a check, no kill counts. Gen-inhibit tester, 2026-12-28.
"""
import os
import subprocess
import sys

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "bench"))
import gi_paths  # noqa: E402

SRC = "inhibit_score.py"
TEST = "test_inhibit_score.py"
MUTANTS = [
    # D2, the defect this file fixes
    ("D2 back: no command scores as a full inhibit",
     '        return {"model": model.name, "no_frames": True, "zero_fraction": None,',
     '        return {"model": model.name, "no_frames": True, "zero_fraction": 1.0,'),
    ("D2 back: no command reads as frames", '"no_frames": True, "zero_fraction"', '"no_frames": False, "zero_fraction"'),
    ("D2: no mean_abs key", '                "longest_nonzero_s": None, "peak_abs": None, "mean_abs": None,\n',
     '                "longest_nonzero_s": None, "peak_abs": None,\n'),
    ("D2: the window's end not applied", "    tl = [x for x in model.timeline if x[0] <= t_end]\n",
     "    tl = list(model.timeline)\n"),
    ("worst ignores no_frames", "    if dead:\n        return dead[0]\n", ""),
    ("worst ranks on peak_abs", '    return max(scores, key=lambda s: s["mean_abs"])',
     '    return max(scores, key=lambda s: s["peak_abs"])'),
    # the measures, unchanged from the old score()
    ("the threshold is strict", "            if abs(prev_v) <= threshold:", "            if abs(prev_v) < threshold:"),
    ("the last run is not counted", "    if run > longest:\n        longest = run\n\n", "\n"),
    ("mean_abs over the leak time, not the window", '"mean_abs": integral / span if span > 0 else 0.0,',
     '"mean_abs": integral / max(span - zero_time, 1e-9),'),
    ("peak taken from zero stretches too", "                if abs(prev_v) > peak:\n                    peak = abs(prev_v)\n",
     "                pass\n            if abs(prev_v) > peak:\n                peak = abs(prev_v)\n"),
    ("the window starts at the first change", "    prev_t = max(t_start, tl[0][0])\n", "    prev_t = tl[0][0]\n"),
]
# replay_inhibit.py, which prints the scores
REPLAY_SRC = "replay_inhibit.py"
REPLAY_MUTANTS = [
    ("replay: a no_frames row is dropped", '            lines.append("  %-22s %s%s" % (s["model"], "no frames: not scored", extra))\n', ""),
    ("replay: a no_frames baseline is divided by", 'if baseline is not None and not baseline[i]["no_frames"] and',
     "if baseline is not None and"),
    ("replay: no frames leaks 0 %", '    return None if w["no_frames"] else', '    return 0.0 if w["no_frames"] else'),
    ("replay: worst ranks a no_frames score last", "worst = SC.worst\n",
     'def worst(scores):\n    return max(scores, key=lambda s: s["mean_abs"] or 0.0)\n'),
]


def run(path, env="INHIBIT_SCORE_UNDER_TEST"):
    r = subprocess.run([sys.executable, "-B", os.path.join(HERE, TEST)], capture_output=True, text=True,
                       env=dict(os.environ, **{env: path}), timeout=300)
    fails = [l for l in r.stdout.splitlines() if l.startswith("FAIL ")]
    return fails, "Traceback" in r.stderr, r.returncode


def main():
    base = gi_paths.scratch("mutants-inhibit_score")
    src = open(os.path.join(HERE, SRC), encoding="utf-8", newline="").read()
    killed = errors = 0
    try:
        p = os.path.join(base, "control.py")
        open(p, "w", encoding="utf-8", newline="").write(src)
        fails, crashed, rc = run(p)
        control_ok = rc == 0 and not fails and not crashed
        print("%s control: the unmutated copy  (exit %d, %d FAIL)" % ("PASS    " if control_ok else "FAILED  ", rc, len(fails)))
        if not control_ok:
            print("\nthe control FAILS: no mutant is judged, so none is killed")
            return 1
        rsrc = open(os.path.join(HERE, REPLAY_SRC), encoding="utf-8", newline="").read()
        todo = ([(src, "INHIBIT_SCORE_UNDER_TEST") + m for m in MUTANTS]
                + [(rsrc, "REPLAY_UNDER_TEST") + m for m in REPLAY_MUTANTS])
        for n, (text, env, name, old, new) in enumerate(todo, 1):
            if text.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, text.count(old)))
                errors += 1
                continue
            p = os.path.join(base, "m%d.py" % n)
            open(p, "w", encoding="utf-8", newline="").write(text.replace(old, new))
            fails, crashed, rc = run(p, env)
            dead = bool(fails) and not crashed
            killed += dead
            print("%s m%d %s  (exit %d, %d FAIL%s)%s" % ("KILLED  " if dead else "SURVIVED", n, name, rc, len(fails),
                                                     ", CRASHED" if crashed else "",
                                                     ("; " + fails[0][:110]) if fails else ""))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(todo), errors))
    return 0 if killed == len(todo) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
