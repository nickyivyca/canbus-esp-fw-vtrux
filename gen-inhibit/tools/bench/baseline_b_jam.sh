#!/usr/bin/env bash
# Baseline part B, the X2 jammer rows B5-B8 (baseline_run_list.md), the same runs
# as on c65c45e, with the X2 under the gen-inhibit tester's custody. Gen-inhibit
# tester, 2026-10-16 (on c65c45e these were run by hand; this records them).
#
#   GI_COMMIT=e3d9437 REVERSE_IT_DIR=<reverse-it root> GI_WICAN_SSID=... INTERPOSER_CODE=... \
#     [GI_JAMMER=<what the X2 runs> GI_WICAN_POWER=<how the WiCAN is powered> \
#      GI_OTA_SETTINGS=<settings.ota as JSON: B6's --reset-wican rejoins through it>] \
#     bash baseline_b_jam.sh custody|jam|B10|restore
#
#   custody  dump the X2 (two reads must match; the dump holds NVS and is
#            SENSITIVE: only its path, size and sha256 are recorded), flash the
#            jammer a89ece8c, read its banner (x2_jammer.py id)
#   jam      B5 livetrain 200/s (--p 5000) once and 500/s (--p 2000) three times;
#            B6 threshold n200 at 48 ms with leads 1.5/5/8.5, controls n199 at 50 ms
#            with leads 1.5/5 (spec 7's 200, user 2026-12-13, Q95; n10 at 1.0 s and
#            n9 at 1.1 s until 2026-12-16), 2 arms each, --reset-wican, --resend-short 2 (an arm
#            whose delivery fell short is recorded and re-sent, up to twice; gen-inhibit
#            reviewer, B6 ruling (b), 2026-12-11; a short arm with a latch is not
#            re-sent but FAILs, gen-inhibit reviewer, 2026-12-11); B7 busoff-rearm
#            --expect reinstalls; B8 busoff --control; 3 arms where not stated.
#            jam refuses (exit 2, nothing run) without GI_JAMMER, what the X2 runs as
#            the step that flashed it names it, and GI_WICAN_POWER, how the WiCAN is
#            powered; both go into every record as given (2026-11-16: the records named
#            the PlatformIO jammer a89ece8c and "USB unplugged" whatever the bench had).
#            Never a WiCAN console capture (--no-wican-console; reviewer 2026-10-20,
#            until the WiCAN's factory reset): --reset-wican resets by POST /system_reboot
#   B10      trip6_rearm_check.py --x2 jammer: trip 6 across a re-arm, each flood the jammer's
#            pulse train (230 pulses 25 ms apart; gen-inhibit reviewer, 2026-12-17). Refuses
#            (exit 2, nothing run) without GI_JAMMER and GI_WICAN_POWER, as jam does
#   restore  restore from the dump (verify-flash digest), hold it in ROM, then
#            release it with the PCAN ACKing and read 0x7F7 off the wire
# Run from the reverse-it root. Each step's stdout is kept in
# runs/baseline_<commit>/bench/ (x2/ for custody).
set -u
H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; . "$H/bench_host.sh"; A=$(hpath "$H")   # this folder, gen-inhibit/tools/bench
cd "${REVERSE_IT_DIR:?set REVERSE_IT_DIR to the reverse-it root}" || exit 2
DATA=projects/vtrux/notes/artifacts/gen-inhibit   # the SeaDrive half, relative to REVERSE_IT_DIR: runs/ and fixtures
[ -z "${GI_FW_TOOLS:-}" ] || { echo "GI_FW_TOOLS is retired (2026-10-22): unset it"; exit 2; }
C=${GI_COMMIT:?set GI_COMMIT}
D=${GI_OUT:-$DATA/runs/baseline_$C/bench}   # GI_OUT: the chain runner's check folder (2026-10-18)
X=$D/x2
JAMMER_MD5=a89ece8c467f90723a3ac26e72924aa8
mkdir -p "$X"
case ${1:?custody, jam, B10 or restore} in
  custody)
    $PY -B $A/x2_flash_custody.py dump --expect-elf 756d6714 > "$X/custody_dump.txt" 2>&1; echo "dump exit $?"
    rec=$(ls -t "${GI_RUNS_DIR:-$DATA/runs}"/x2_flash_custody_dump_*.json | head -1)
    [ -n "$rec" ] || { echo "no dump record in ${GI_RUNS_DIR:-$DATA/runs}: stop"; exit 1; }
    grep -q '"verdict": "PASS"\|-> PASS' "$X/custody_dump.txt" || { echo "dump did not PASS: stop"; exit 1; }
    $PY -B $A/x2_flash_custody.py flash-jammer --dump-record "$rec" --build $JAMMER_MD5 > "$X/custody_flash_jammer.txt" 2>&1
    echo "flash-jammer exit $?"
    $PY -B $A/x2_jammer.py id > "$X/jammer_id.txt" 2>&1; echo "jammer id exit $?"
    echo "dump record: $rec"
    ;;
  jam)
    [ -n "${GI_JAMMER:-}" ] || { echo "jam needs GI_JAMMER (what the X2 runs, as the step that flashed it names it): nothing run"; exit 2; }
    [ -n "${GI_WICAN_POWER:-}" ] || { echo "jam needs GI_WICAN_POWER (how the WiCAN is powered): nothing run"; exit 2; }
    PW="$GI_WICAN_POWER; no WiCAN console capture; WiCAN $C _man"
    j() { local n=$1; shift; echo "$(date +%H:%M:%S) $n"; $PY -B $A/x2_jam_cases.py "$@" --power "$PW" --jammer "$GI_JAMMER" --no-wican-console > "$D/$n.txt" 2>&1; echo "  exit $?"; }
    j B5_livetrain_p5000 livetrain --arms 3 --p 5000 --ms 5000
    for r in 1 2 3; do j B5_livetrain_p2000_run$r livetrain --arms 3 --p 2000 --ms 5000; done
    # B6 on two witnesses, the Kvaser and the PCAN, and the page's err_n (gen-inhibit reviewer, 2026-12-17)
    for l in 1.5 5 8.5; do j B6_threshold_n200_lead$l threshold --arms 2 --n 200 --interval-ms 48 --lead-s $l --reset-wican --resend-short 2 --second-witness; done
    for l in 1.5 5; do j B6_threshold_n199_lead$l threshold --arms 2 --n 199 --interval-ms 50 --lead-s $l --reset-wican --resend-short 2 --second-witness; done
    j B7_busoff_rearm busoff-rearm --arms 3 --expect reinstalls
    j B8_busoff busoff --arms 3 --control
    ;;
  restore)
    rec=${2:?restore needs the dump record}
    $PY -B $A/x2_flash_custody.py restore --dump-record "$rec" > "$X/custody_restore.txt" 2>&1; echo "restore exit $?"
    grep -q "Verification successful (digest matched)" "$X/custody_restore.txt" && echo "digest matched" || echo "DIGEST NOT CONFIRMED"
    $PY -B $A/x2_hold.py hold > "$X/restore_hold.txt" 2>&1; echo "hold exit $?"
    mv "${GI_RUNS_DIR:-$DATA/runs}"/x2_hold_hold_*.json "$X/" 2>/dev/null
    bash $A/x2_release_identify.sh "$X" pcan
    ;;
  B10)
    # B10, trip 6 across a re-arm, its floods the jammer's pulse train (gen-inhibit reviewer, 2026-12-17,
    # after bench run 1fe2; on baseline_b_hand.sh with canmain's bursts and the X2 held until then)
    [ -n "${GI_JAMMER:-}" ] && [ -n "${GI_WICAN_POWER:-}" ] || { echo "B10 needs GI_JAMMER and GI_WICAN_POWER: nothing run"; exit 2; }
    $PY -B $A/trip6_rearm_check.py --x2 jammer --jammer "$GI_JAMMER" \
      --power "$GI_WICAN_POWER; no WiCAN console capture; WiCAN $C _man" > "$D/B10_trip6_rearm_check.txt" 2>&1
    echo "B10 exit $?"
    ;;
esac
