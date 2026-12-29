#!/usr/bin/env python3
"""Mutants of the 2026-10-20 batch in the baseline scripts; test_baseline_capture_stop.py
must fail on each BY A CHECK. A crash is not a kill, and an edit that does not apply is
an error.

    py -3.14 -B gen-inhibit/tools/bench/test_baseline_capture_stop_mutants.py

Run from the reverse-it root. Each mutant is a copy of this folder in the worktree's
scratch/, with the five scripts from BATCH_SRC (default: this folder) and one edit, run
through the test's BATCH_DIR. The whole folder, since the scripts run tools beside them
($A; capture_window.py among them until topic (E)'s follow-up removed it): a copy of the five alone failed the same five checks
with no edit at all. The unmutated copy runs first, as the control: if it fails a check,
no kill counts. About 25 minutes. Gen-inhibit tester, 2026-10-20.

The otagroup page-read mutants name the interpreter as the script does, $PY (bench_host.sh,
2026-11-12): with the old `py -3.14` the first matched nothing and the second inserted a
command that does not exist on Linux, so it survived.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders (harness-defects row, 2026-10-24)

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.environ.get("BATCH_SRC") or HERE
FILES = ["baseline_b21.sh", "baseline_b_noX2.sh", "baseline_b_jam.sh", "x2_release_identify.sh",
         "baseline_b_otagroup.sh", "baseline_b_hand.sh", "b6_rate_run.sh", "b6_ecc_run.sh"]
TEST = "test_baseline_capture_stop.py"
MUTANTS = [
    # B21 at the client and B11raw without a capture (topic (E), 2026-11-19)
    ("B21: the client judge never run", "baseline_b21.sh",
     '    $PY -B $A/ota_guard_client_judge.py "$run" > "$D/B21_client_${body}_$C.txt" 2>&1; echo "client $body exit $?"\n',
     '    echo "client $body skipped"\n'),
    ("B21: the client judgement of both bodies under one name", "baseline_b21.sh",
     '> "$D/B21_client_${body}_$C.txt" 2>&1; echo "client $body exit $?"', '> "$D/B21_client_$C.txt" 2>&1; echo "client $body exit $?"'),
    ("B21: no record judged anyway, the file silent", "baseline_b21.sh",
     '    echo "verdict ERROR: the probe wrote no record (${run:-no wrote line})" > "$D/B21_client_${body}_$C.txt"\n', ""),
    ("B21: the newest record in runs/ taken, not the probe's own", "baseline_b21.sh",
     '  run=$(sed -n \'s/^.*; wrote \\(.*ota_guard_raw_probe_[a-z]*_[0-9T]*\\.json\\)\\r*$/\\1/p\' "$D/B21_probe_${body}_$stamp.txt")\n',
     '  run=$(ls -t "$GI_RUNS_DIR"/ota_guard_raw_probe_*.json | head -1)\n'),
    ("B21: the capture interface needed again", "baseline_b21.sh",
     'STEPS=${GI_B21_STEPS:-guards probe}\n',
     'STEPS=${GI_B21_STEPS:-guards probe}\n[ -n "${GI_CAPTURE_IFACE:-}" ] || { echo "no capture interface"; exit 2; }\n'),
    ("B11raw: the raw POSTs dropped", "baseline_b_noX2.sh",
     '--post-schedule "10:1,20:$back" --post-raw-timeout 3', '--post-schedule "10:1,20:$back"'),
    ("jam: the dump record's ls unquoted again", "baseline_b_jam.sh",
     'rec=$(ls -t "${GI_RUNS_DIR:-$DATA/runs}"/x2_flash_custody_dump_*.json', 'rec=$(ls -t ${GI_RUNS_DIR:-$DATA/runs}/x2_flash_custody_dump_*.json'),
    ("jam: no stop on a missing dump record", "baseline_b_jam.sh",
     '    [ -n "$rec" ] || { echo "no dump record in ${GI_RUNS_DIR:-$DATA/runs}: stop"; exit 1; }\n', ""),
    ("jam: the hold record's mv unquoted again", "baseline_b_jam.sh",
     'mv "${GI_RUNS_DIR:-$DATA/runs}"/x2_hold_hold_*.json', 'mv ${GI_RUNS_DIR:-$DATA/runs}/x2_hold_hold_*.json'),
    ("release: the release record's mv unquoted again", "x2_release_identify.sh",
     'mv "${GI_RUNS_DIR:-$DATA/runs}"/x2_hold_release_*.json', 'mv ${GI_RUNS_DIR:-$DATA/runs}/x2_hold_release_*.json'),
    ("otagroup: rt_self back", "baseline_b_otagroup.sh",
     '      inert rt present --switch RESTART_GUARD_TEST\n',
     '      inert rt present --switch RESTART_GUARD_TEST\n      ota rt_self "$(img rt)"\n'),
    ("otagroup: no page read at the end of rt", "baseline_b_otagroup.sh",
     '      $PY -B $A/page_state.py --label "B12 rt end" --out "$D/B12_rt_end_page.json"; echo "rt end page exit $?"\n', ""),
    ("otagroup: the page read before test_only_inert", "baseline_b_otagroup.sh",
     '      inert rt present --switch RESTART_GUARD_TEST\n',
     '      $PY -B $A/page_state.py --label "B12 rt early" --out "$D/B12_rt_end_page.json"\n'
     '      inert rt present --switch RESTART_GUARD_TEST\n'),
    # the crash's core (2026-12-29, restart_guard G5)
    ("otagroup: the Pro's crashes with no core", "baseline_b_otagroup.sh",
     ' --core ${r#*_core}" ;;', '" ;;'),
    ("otagroup: abort never asked for", "baseline_b_otagroup.sh",
     'crash=${kind%_core?} --core', 'crash=illegal --core'),
    ("otagroup: the Pro restarts as the OBD", "baseline_b_otagroup.sh",
     'wican_pro) CYCLES="reboot crash_illegal_core0 crash_illegal_core1 reboot crash_abort_core0 crash_abort_core1"; NO_CORE=2',
     'wican_pro) CYCLES="reboot crash crash reboot reboot crash"; NO_CORE=2'),
    ("otagroup: core 1 wanted refused on the Pro", "baseline_b_otagroup.sh", 'crash_abort_core1"; NO_CORE=2', 'crash_abort_core1"; NO_CORE=1'),
    ("otagroup: no board is the OBD", "baseline_b_otagroup.sh", "        wican_v3)  CYCLES=", "        wican_v3|'')  CYCLES="),
    # the WiCAN's power as given (gen-inhibit reviewer, 2026-11-16)
    ("hand: no GI_WICAN_POWER refusal", "baseline_b_hand.sh",
     '[ -n "${GI_WICAN_POWER:-}" ] || { echo "baseline_b_hand.sh needs', ': || { echo "baseline_b_hand.sh needs'),
    ("hand: the old fixed power for the app", "baseline_b_hand.sh",
     'PW_APP="$GI_WICAN_POWER; no WiCAN console capture; $GI_PW_IMAGE;', 'PW_APP="12 V on OBD pin 16, USB unplugged; $GI_PW_IMAGE;'),
    ("otagroup: no GI_WICAN_POWER refusal", "baseline_b_otagroup.sh",
     '[ -n "${GI_WICAN_POWER:-}" ] || { echo "baseline_b_otagroup.sh needs', ': || { echo "baseline_b_otagroup.sh needs'),
    ("otagroup: the old fixed power", "baseline_b_otagroup.sh",
     'PWR="$GI_WICAN_POWER; no WiCAN console capture; X2 756d6714 not held"',
     'PWR="12 V on OBD pin 16, USB unplugged (no WiCAN console); X2 756d6714 not held"'),
    ("b6_rate: no GI_WICAN_POWER refusal", "b6_rate_run.sh",
     '[ -n "${GI_WICAN_POWER:-}" ] || { echo "b6_rate_run.sh needs', ': || { echo "b6_rate_run.sh needs'),
    ("b6_ecc: no GI_WICAN_POWER refusal", "b6_ecc_run.sh",
     '[ -n "${GI_WICAN_POWER:-}" ] || { echo "b6_ecc_run.sh needs', ': || { echo "b6_ecc_run.sh needs'),
    # forcereplay (spec 12.4 "force-inhibit", bench half, 2026-12-13)
    ("forcereplay: force on after the first shift 4", "baseline_b_otagroup.sh",
     "--force-on-key 10.73 \\\n", "--force-on-key 10.74 \\\n"),
    ("forcereplay: no force request", "baseline_b_otagroup.sh",
     "--arm idle --force-on-key 10.73 \\\n", "--arm idle \\\n"),
    ("forcereplay: the slice's window from the default start", "baseline_b_otagroup.sh",
     "        --window-start 0.0 --seconds 23 --arm idle", "        --seconds 23 --arm idle"),
    ("forcereplay: both arms", "baseline_b_otagroup.sh",
     "--seconds 23 --arm idle --force-on-key", "--seconds 23 --arm both --force-on-key"),
    ("forcereplay: the judge after a failed replay", "baseline_b_otagroup.sh",
     '      if [ "$FORCE_RC" -eq 0 ]; then\n', "      if true; then\n"),
    ("forcereplay: the replay's exit not passed on", "baseline_b_otagroup.sh",
     '[ "${FORCE_RC:-0}" -eq 0 ] || { echo "the force replay exited $FORCE_RC"; exit "$FORCE_RC"; }\n', ""),
    ("forcereplay: the judge's file under another name", "baseline_b_otagroup.sh",
     '--arm idle --out "$D/FORCE_judge.json"', '--arm idle --out "$D/FORCE_replay_judge.json"'),
    ("forcereplay: the FORCE files not masked", "baseline_b_otagroup.sh",
     ' \\\n  "$D"/FORCE_*.txt 2>/dev/null\n', " 2>/dev/null\n"),
]


def main():
    base = gi_paths.scratch("mutants-capture_stop")
    srcs = {}
    for f in FILES:
        raw = open(os.path.join(SRC_DIR, f), encoding="utf-8", newline="").read()
        srcs[f] = (raw.replace("\r\n", "\n"), "\r\n" if "\r\n" in raw else "\n")
    killed = errors = 0

    def run(label, target=None, old=None, new=None):
        # The whole of bench/, since the scripts run tools from their own folder ($A); then
        # the scripts under test.
        d = os.path.join(base, label)
        gi_paths.remove_tree(d)
        shutil.copytree(HERE, d, ignore=shutil.ignore_patterns("__pycache__"))
        for f, (t, nl) in srcs.items():
            if f == target:
                t = t.replace(old, new)
            open(os.path.join(d, f), "w", encoding="utf-8", newline="").write(t.replace("\n", nl))
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, TEST)], capture_output=True, text=True,
                           env=dict(os.environ, BATCH_DIR=d.replace("\\", "/")), timeout=1800)
        return r, [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL ")]

    # The unmutated copy first: if it fails a check, every mutant would be killed by it.
    r, fails = run("control")
    control_ok = r.returncode == 0 and not fails
    print("%s control: the unmutated copy  (exit %d, %d FAIL)%s" % (
        "PASS    " if control_ok else "FAILED  ", r.returncode, len(fails),
        "".join("\n           " + f[:130] for f in fails[:3])))
    sys.stdout.flush()
    for n, (name, target, old, new) in enumerate(MUTANTS, 1):
        if srcs[target][0].count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, srcs[target][0].count(old)))
            errors += 1
            continue
        r, fails = run("m%d" % n, target, old, new)
        dead = any("ran without raising" not in f for f in fails)
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s)" % ("KILLED  " if dead else "SURVIVED", n, name, r.returncode,
                                                  len(fails), ("; " + fails[0][:100]) if fails else ""))
        sys.stdout.flush()
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control_ok else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control_ok else 1


if __name__ == "__main__":
    sys.exit(main())
