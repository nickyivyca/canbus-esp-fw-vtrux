#!/usr/bin/env python3
"""Tests cut_replay_window.py's window and its --drop option, on a made-up canutils capture.

    python3.13 -B test_cut_replay_window.py              # the checks; exit 1 on a failure
    python3.13 -B test_cut_replay_window.py --mutants    # each mutant must fail a check

Gen-inhibit tester, 2026-12-13. --drop came with the force-inhibit replay (spec 12.4
"force-inhibit"; the gen-inhibit reviewer: cut from 23:00:17 and drop 0x7F0-0x7FF). The capture
has one 0x051 bus, 11-bit ids at and next to the range's edges (0x7EF, 0x7F0, 0x7F1, 0x7FF), and
an extended id whose low bits fall in the range (0x18FF07F1). The checks: the frames inside the
window, the range's ids left out at both edges, the ids next to it kept, the extended id kept and
written with 8 hex digits, the count dropped printed, times re-based to --base, and bad ranges
refused.
"""
import os
import re
import subprocess
import sys

import gi_paths  # noqa: E402  scratch/ folders

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = "cut_replay_window.py"
FAILS = []

# (offset s, id text, data hex); 0x051 at 10 ms, the rest between.
FRAMES = []
for k in range(40):
    t = 0.010 * k
    FRAMES.append((t, "051", "0800000000%02X" % (k & 0x0F)))
    FRAMES.append((t + 0.001, "7EF", "01"))
    FRAMES.append((t + 0.002, "7F0", "02"))
    FRAMES.append((t + 0.003, "7F1", "03"))
    FRAMES.append((t + 0.004, "7FF", "04"))
    FRAMES.append((t + 0.005, "18FF07F1", "05"))
    FRAMES.append((t + 0.006, "054", "FFFF000000"))
LINE = re.compile(r"\((\d+\.\d+)\) can0 ([0-9A-F]+)#([0-9A-F]*)$")

MUTANTS = [
    ("--drop ignored", "            if dropped(f.arbitration_id, f.is_extended, ranges):\n",
     "            if False:\n"),
    ("the range's top edge kept", "    return (not is_ext) and any(lo <= ident <= hi for lo, hi in ranges)",
     "    return (not is_ext) and any(lo <= ident < hi for lo, hi in ranges)"),
    ("the range's bottom edge kept", "    return (not is_ext) and any(lo <= ident <= hi for lo, hi in ranges)",
     "    return (not is_ext) and any(lo < ident <= hi for lo, hi in ranges)"),
    ("extended ids dropped too", "    return (not is_ext) and any(lo <= ident <= hi for lo, hi in ranges)",
     "    return any(lo <= (ident & 0x7FF) <= hi for lo, hi in ranges)"),
    ("a one-id range drops nothing", "        hi = lo if not hi else int(hi, 16)",
     "        hi = lo - 1 if not hi else int(hi, 16)"),
    ("a bad range accepted", "        if hi < lo or hi > 0x7FF:", "        if False:"),
    ("the count dropped not printed", '        print("  dropped %d frames with ids in %s"',
     '        print("  left %d frames with ids in %s"'),
]


def check(label, cond, detail=""):
    print("%s  %s%s" % ("PASS" if cond else "FAIL", label, ("  (%s)" % (detail,)) if detail != "" else ""))
    if not cond:
        FAILS.append(label)


def run_cut(tool, d, extra):
    cap = os.path.join(d, "capture.log")
    if not os.path.exists(cap):
        with open(cap, "w") as fh:
            for t, i, data in FRAMES:
                fh.write("(%.6f) can0 %s#%s\n" % (1000.0 + t, i, data))
    out = os.path.join(d, "slice_%d.log" % len(os.listdir(d)))
    # 0.1005-0.3005 s: no frame sits on an edge, so float rounding cannot move one across
    r = subprocess.run([sys.executable, "-B", tool, "--capture", cap, "--start", "0.1005",
                        "--seconds", "0.2", "--base", "5000", "--out", out] + extra,
                       capture_output=True, text=True, cwd=os.path.dirname(tool), timeout=120)
    rows = []
    if os.path.exists(out):
        for ln in open(out):
            m = LINE.match(ln.rstrip("\n"))
            rows.append((float(m.group(1)), m.group(2), m.group(3)) if m else (None, ln, None))
    return r, rows


def checks(tool, d):
    r, rows = run_cut(tool, d, ["--drop", "0x7F0-0x7FF,0x054"])
    check("exit 0 with --drop", r.returncode == 0, (r.stdout + r.stderr)[-300:])
    ids = [i for _t, i, _d in rows]
    want_n = 7 * 20          # 7 ids, 20 of each in 0.1005-0.3005 s
    check("every row is a canutils frame line", all(t is not None for t, _i, _d in rows))
    check("0x7F0 (the range's bottom) left out", "7F0" not in ids, ids.count("7F0"))
    check("0x7F1 (inside) left out", "7F1" not in ids, ids.count("7F1"))
    check("0x7FF (the range's top) left out", "7FF" not in ids, ids.count("7FF"))
    check("0x054 (a one-id range) left out", "054" not in ids, ids.count("054"))
    check("0x7EF (below the range) kept", ids.count("7EF") == 20, ids.count("7EF"))
    check("0x051 kept", ids.count("051") == 20, ids.count("051"))
    check("the extended 0x18FF07F1 kept, with 8 hex digits", ids.count("18FF07F1") == 20,
          ids.count("18FF07F1"))
    check("frames from the window only", len(rows) == want_n - 4 * 20, (len(rows), want_n))
    # the first kept frame is 0x7EF at 0.101 s, 0.0005 s after --start
    check("times re-based to --base", rows and abs(rows[0][0] - 5000.0005) < 1e-6, rows[:1])
    m = re.search(r"dropped (\d+) frames with ids in 0x7F0-0x7FF, 0x054-0x054", r.stdout)
    check("the count dropped printed", m is not None and int(m.group(1)) == 80, r.stdout[-200:])

    r, rows = run_cut(tool, d, [])
    ids = [i for _t, i, _d in rows]
    check("without --drop: nothing left out", len(rows) == want_n and ids.count("7F1") == 20,
          (len(rows), want_n))
    check("without --drop: no dropped line", not re.search(r"dropped \d+ frames", r.stdout),
          r.stdout[-200:])

    for bad in ("0x7FF-0x7F0", "0x7F0-0x800"):
        r, rows = run_cut(tool, d, ["--drop", bad])
        check("bad range %s refused, nothing written" % bad, r.returncode != 0 and not rows,
              (r.returncode, len(rows)))


def run_checks(tool):
    d = gi_paths.scratch("test-cut_replay_window")
    try:
        checks(tool, d)
    finally:
        gi_paths.remove_tree(d)
    print("\n%d failure(s)" % len(FAILS))
    return 1 if FAILS else 0


def mutants():
    base = gi_paths.scratch("mutants-cut_replay_window")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    killed = errors = 0

    def run(name, text):
        d = os.path.join(base, name)
        os.makedirs(d)
        open(os.path.join(d, TARGET), "w", encoding="utf-8", newline="").write(text)
        open(os.path.join(d, "test_cut_replay_window.py"), "w", encoding="utf-8", newline="").write(
            open(os.path.abspath(__file__), encoding="utf-8", newline="").read())
        # gi_paths from this folder (PYTHONPATH), not a copy: it finds the repo from its own place
        return subprocess.run([sys.executable, "-B", os.path.join(d, "test_cut_replay_window.py")],
                              capture_output=True, text=True, cwd=d, timeout=600,
                              env=dict(os.environ, PYTHONPATH=HERE))

    try:
        r = run("control", src)
        control_ok = r.returncode == 0
        print("%s control  (exit %d) %s" % ("PASS    " if control_ok else "FAILED  ", r.returncode,
                                            r.stdout.strip().splitlines()[-1:] if r.stdout else r.stderr[-200:]))
        for n, (label, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, label, src.count(old)))
                errors += 1
                continue
            r = run("m%d" % n, src.replace(old, new))
            fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            dead = r.returncode == 1 and bool(fails)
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
