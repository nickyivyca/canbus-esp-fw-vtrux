#!/usr/bin/env python3
"""Mutants of the arms scripts' exit codes; test_arms_exit.py must fail on each BY A
CHECK. A crash or a time-out is not a kill, and an edit that does not apply is an error.

    py -3.14 -B gen-inhibit/tools/bench/test_arms_exit_mutants.py

Each mutant is a copy of the three scripts (with bench_images.sh and bench_host.sh, which
they call from their own folder; capture_window.py too until topic (E)) in the worktree's scratch/, one
edit applied, run through BATCH_DIR. About 2 minutes a mutant. Gen-inhibit tester, 2026-10-25.

The unmutated copy runs first, as the control (2026-10-30): if it fails, no mutant is
judged and the run exits 1.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TEST = os.path.join(HERE, "test_arms_exit.py")
NOX2, B3, HAND = "baseline_b_noX2.sh", "baseline_b3_golive.sh", "baseline_b_hand.sh"
FILES = (NOX2, B3, HAND, "bench_images.sh", "bench_host.sh", "gi_board.py")   # gi_board.py: whose images (2026-12-29)
COUNT = "[ $r -eq 0 ] || ARMS_FAILED=$((ARMS_FAILED + 1))"
MUTANTS = [
    ("noX2: an e4 arm is not counted", NOX2, '  echo "  exit $r"\n  ' + COUNT, '  echo "  exit $r"\n  true'),
    ("noX2: no exit at the end", NOX2,
     '[ "$ARMS_FAILED" -eq 0 ] || { echo "$ARMS_FAILED arm(s) exited non-zero"; exit 1; }', ""),
    ("noX2: stops at the first failed arm", NOX2, '  echo "  exit $r"\n  ' + COUNT,
     '  echo "  exit $r"\n  [ $r -eq 0 ] || { echo "exited non-zero"; exit 1; }'),
    ("noX2: B4 counted as an arm", NOX2, '      echo "B4 exit $?"',
     '      r=$?; echo "B4 exit $r"; [ $r -eq 0 ] || ARMS_FAILED=1'),
    ("B3: an arm is not counted", B3, '    echo "  exit $r"\n    ' + COUNT, '    echo "  exit $r"\n    true'),
    ("B3: no exit at the end", B3, '[ "$ARMS_FAILED" -eq 0 ] || { echo "$ARMS_FAILED arm(s) exited non-zero"; exit 1; }', ""),
    ("B3: stops at the first failed arm", B3, '    echo "  exit $r"\n    ' + COUNT,
     '    echo "  exit $r"\n    [ $r -eq 0 ] || { echo "exited non-zero"; exit 1; }'),
    ("hand: a B2 arm is not counted", HAND, '  echo "$n exit $r"\n  ' + COUNT, '  echo "$n exit $r"\n  true'),
    ("hand: no exit at the end", HAND,
     '[ "$ARMS_FAILED" -eq 0 ] || { echo "$ARMS_FAILED B2 or F4 arm(s) exited non-zero"; exit 1; }', ""),
    # F4 (2026-11-27): nine arms through the same e4 function
    ("hand: F4 stops after its first round of three arms", HAND, "      for n in 1 2 3; do\n",
     "      for n in 1; do\n"),
    ("hand: F4's unpolled arms polled too", HAND, '*) poll="" ;;', '*) poll="--poll-hz 2" ;;'),
    ("hand: F4 POSTs at the replay's start", HAND, "--mode respond --arm-after 5 $poll", "--mode respond $poll"),
    ("hand: F4's replay 35 s, as B3's", HAND, "--window-start 20 --seconds 65", "--window-start 20 --seconds 35"),
    ("hand: stops at the first failed arm", HAND, '  echo "$n exit $r"\n  ' + COUNT,
     '  echo "$n exit $r"\n  [ $r -eq 0 ] || { echo "exited non-zero"; exit 1; }'),
    # F5 (2026-11-27): unacked_bench.py's exit is the script's
    ("hand: F5's exit dropped", HAND, '[ "${F5_RC:-0}" -eq 0 ] || { echo "F5 exited $F5_RC"; exit "$F5_RC"; }', ""),
    ("hand: F5's exit flattened to 1", HAND, 'echo "F5 exited $F5_RC"; exit "$F5_RC"; }', 'echo "F5 exited $F5_RC"; exit 1; }'),
    ("hand: GI_F5_PLAN not passed", HAND, ' ${GI_F5_PLAN:+--plan "$GI_F5_PLAN"}', ""),
    ("hand: F5 before the B2 check, a failed arm lost", HAND,
     '[ "$ARMS_FAILED" -eq 0 ] || { echo "$ARMS_FAILED B2 or F4 arm(s) exited non-zero"; exit 1; }\n[ "${F5_RC:-0}" -eq 0 ] || { echo "F5 exited $F5_RC"; exit "$F5_RC"; }',
     '[ "${F5_RC:-0}" -eq 0 ] || { echo "F5 exited $F5_RC"; exit "$F5_RC"; }\nexit 0'),
    # DECIDE (2026-12-12): decide_ceiling.py measure's exit is the script's
    ("hand: DECIDE's exit dropped", HAND,
     '[ "${DECIDE_RC:-0}" -eq 0 ] || { echo "DECIDE exited $DECIDE_RC"; exit "$DECIDE_RC"; }', ""),
    ("hand: DECIDE's exit flattened to 1", HAND, 'echo "DECIDE exited $DECIDE_RC"; exit "$DECIDE_RC"; }',
     'echo "DECIDE exited $DECIDE_RC"; exit 1; }'),
    ("hand: DECIDE 60 s per mode", HAND, '--seconds "${GI_DECIDE_S:-600}"', '--seconds "${GI_DECIDE_S:-60}"'),
    # C1r and C1 (2026-11-30): upload_cut_probe.py's runs
    ("hand: an upload cut run not counted", HAND, "[ $rc -eq 0 ] || CUT_FAILED=$((CUT_FAILED + 1))", "true"),
    ("hand: no exit for the upload cut runs", HAND,
     '[ "$CUT_FAILED" -eq 0 ] || { echo "$CUT_FAILED upload cut run(s) exited non-zero"; exit 1; }', ""),
    ("hand: C1r runs once", HAND, 'RUNS="kill:0.5:1 kill:0.5:2"', 'RUNS="kill:0.5:1"'),
    ("hand: C1 cuts at 25 % twice", HAND, 'RUNS="powercut:0.25:1 powercut:0.75:2"',
     'RUNS="powercut:0.25:1 powercut:0.25:2"'),
    ("hand: C1 runs the kill kind", HAND, 'RUNS="powercut:0.25:1 powercut:0.75:2"', 'RUNS="kill:0.25:1 kill:0.75:2"'),
    ("hand: a refused run does not stop the step", HAND, "[ $rc -ne 2 ] || break", "true"),
    ("hand: C1 uploads _man, not _rt", HAND, '--other "$P"', '--other "$M"'),
    # ruling (a), 2026-12-01: _rt from build/rt/, not the prod stand-in
    ("hand: C1 uploads the prod stand-in again", HAND, 'P=$(img_in "$(img_dir rt)" "_rt")',
     'P=$(img_in "${GI_PROD_DIR:?set GI_PROD_DIR}" "")'),
    # A1, A2, A3 and B (2026-11-30): autoarm_supply_cases.py's exit is the script's
    ("hand: an auto-arm case's exit dropped", HAND,
     '[ "${CASE_RC:-0}" -eq 0 ] || { echo "an auto-arm supply case exited $CASE_RC"; exit "$CASE_RC"; }', ""),
    ("hand: an auto-arm case's exit flattened to 1", HAND, 'echo "an auto-arm supply case exited $CASE_RC"; exit "$CASE_RC"; }',
     'echo "an auto-arm supply case exited $CASE_RC"; exit 1; }'),
    # matched twice from A4's step (2026-12-09) until 2026-12-12: now the A1-B step's line alone
    ("hand: an auto-arm case's exit not kept", HAND,
     '      red "$D/${s}_autoarm_supply_cases.txt"\n      [ "$rc" -le "${CASE_RC:-0}" ] || CASE_RC=$rc ;;',
     '      red "$D/${s}_autoarm_supply_cases.txt"\n      true ;;'),
    ("hand: the auto-arm cases all run A1", HAND, '--case "$s" --power "$PW_APP"', '--case A1 --power "$PW_APP"'),
    # A1r (2026-12-01, gen-inhibit reviewer)
    ("hand: no A1r step", HAND, '    A1|A1r|A2|A3|B)', '    A1|A2|A3|B)'),
    # the images by the board (GI_WICAN_BOARD, 2026-12-29)
    ("hand: C1 uploads the OBD's _rt on every board", HAND, 'P=$(img_in "$(img_dir rt)" "_rt")',
     'P=$(img_in "$W/build/rt" "_rt")'),
    ("hand: A4 takes the OBD's folder on every board", HAND, 'M=$(img_auto "$(img_dir autoarm)")',
     'M=$(img_auto "$W/build/autoarm")'),
    ("hand: A4 goes on with no single image", HAND, ' || { echo "A4: not one auto-arm image: $M"; exit 2; }', ""),
]


def main():
    base = gi_paths.scratch("mutants-arms_exit")
    srcs = {f: open(os.path.join(HERE, f), encoding="utf-8", newline="").read() for f in FILES}
    killed = errors = 0
    # the unmutated copy runs first as the control (2026-10-30): where the test cannot pass,
    # every mutant would read killed
    for n, (name, target, old, new) in enumerate([("the control: the unmutated copy", None, None, None)] + MUTANTS):
        if old is not None and srcs[target].count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times in %s" % (n, name, srcs[target].count(old), target))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(d)
        for f, s in srcs.items():
            open(os.path.join(d, f), "w", encoding="utf-8", newline="").write(s.replace(old, new) if f == target else s)
        try:
            r = subprocess.run([sys.executable, "-B", TEST], env=dict(os.environ, BATCH_DIR=d),
                               capture_output=True, text=True, timeout=900)
            out, err, rc = r.stdout, r.stderr, r.returncode
        except subprocess.TimeoutExpired:
            out, err, rc = "", "TIMED OUT", None
        fails = [l.strip() for l in out.splitlines() if l.startswith("FAIL ")]
        crashed = "Traceback" in err or "TIMED OUT" in err
        if old is None:
            ok = rc == 0 and not fails and not crashed
            print("%s m0 %s  (exit %s, %d FAIL%s%s)" % (
                "PASS    " if ok else "FAILED  ", name, rc, len(fails),
                ", CRASHED: " + err.strip()[-120:] if crashed else "", ("; " + fails[0][:100]) if fails else ""))
            if not ok:
                gi_paths.remove_tree(base)
                print("\nthe control FAILS: no mutant is judged, so none is killed")
                return 1
            sys.stdout.flush()
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (exit %s, %d FAIL%s%s)" % (
            "KILLED  " if dead else "SURVIVED", n, name, rc, len(fails),
            ", CRASHED: " + err.strip()[-120:] if crashed else "", ("; " + fails[0][:100]) if fails else ""))
        sys.stdout.flush()
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
