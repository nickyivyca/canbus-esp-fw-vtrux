#!/usr/bin/env bash
# Baseline part B, the desk steps: judges and analyses over bench run files, no
# hardware. The same tools and inputs as on e3d9437 (baseline_run_list.md; the
# transcripts' commands, 2026-10-17). Gen-inhibit tester, 2026-10-18, for the chain
# runner, where each bench check has its own folder; a desk step reads the folders
# named on its line and writes into GI_OUT.
#
#   GI_COMMIT=e3d9437 [GI_OUT=<dir>] bash baseline_b_desk.sh <step> <input dir> ...
#
#   B2      <app dir> <held dir>   copy the six arms' .txt in, count the X2's frames
#   B3      <B3 dir>               golive_stale_check judge, mode_entry_analysis
#   B24     <B2 app dir> <B3 dir>  b24_frame_content_judge over B2's x2app arms and B3
#                                  (on e3d9437 it ran before the x2held arms existed)
#   B25     <B20 dir>              b25_keystate_judge on B20's rekey-long record
#   B11     <B11 dir>              quiesce_analysis
#   B11raw  <B11raw dir>           b11_rawpost_judge (into B11raw_window_judge.txt since topic (E),
#                                  2026-11-19; B11raw_rawpost_judge.txt before), quiesce_analysis
#   B13     <B13 dir> <B2 app dir> <B2 held dir>
#                                  passive_analysis; respond_booking_check over B13's
#                                  PASSIVE arms and B2's RESPOND arms
#   B5      <B5 dir> <records dir> x2_jam_cases rejudge-livetrain on the four livetrain
#                                  runs' records, into <output>_rejudged.txt (2026-11-19)
#   B21client <B21 dir> <records dir>  ota_guard_client_judge on B21's two probe records, into
#                                  B21_client_<body>_<commit>.txt (topic (E), 2026-11-19)
#   B19present <rt dir> <txabort dir> <abortwin dir> <rxq dir> [<forceinh dir>]   copy the four in,
#                                  or five with forceinh (2026-12-13, spec 6.5)
#   F4      <F4 dir>               respond_entry_profile and mode_entry_analysis over the F4
#                                  arms (2026-11-27); exit 1 when the profile counts one out
#   DECIDEceil <run dir>           decide_ceiling.py collect over the whole run (2026-12-12): the
#                                  run's decide max per mode, into decide_ceiling.json; since Q97
#                                  (2026-12-15) a reference, and every page judged against 1600 us
#
# Run from the reverse-it root. A step whose inputs are missing says so and exits 2:
# an analysis of nothing is not a result.
set -u
H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; . "$H/bench_host.sh"; A=$(hpath "$H")   # this folder, gen-inhibit/tools/bench
cd "${REVERSE_IT_DIR:?set REVERSE_IT_DIR to the reverse-it root}" || exit 2
DATA=projects/vtrux/notes/artifacts/gen-inhibit   # the SeaDrive half, relative to REVERSE_IT_DIR: runs/ and fixtures
[ -z "${GI_FW_TOOLS:-}" ] || { echo "GI_FW_TOOLS is retired (2026-10-22): unset it"; exit 2; }
C=${GI_COMMIT:?set GI_COMMIT}
D=${GI_OUT:-$DATA/runs/baseline_$C/bench}
mkdir -p "$D"
s=${1:?step}; shift
need() {   # need <glob result...>: refuse an empty input set
  [ $# -gt 0 ] && [ -e "$1" ] || { echo "$s: no input files"; exit 2; }
}
case $s in
  B2)
    app=${1:?app dir}; held=${2:?held dir}
    set -- "$app"/B2_e4_presence_*_${C}_x2app.json "$held"/B2_e4_presence_*_${C}_x2held.json; need "$@"
    [ $# -eq 6 ] || { echo "B2: $# arm records, want 6"; exit 2; }
    for j in "$@"; do cp "${j%.json}.txt" "$D/"; cp "$j" "$D/"; cp "${j%.json}_idle_witness.log.gz" "$D/" 2>/dev/null; done
    $PY -B $A/x2_presence_count.py "$D"/B2_e4_presence_*_${C}_x2*.json > "$D/B2_x2_presence_count.txt" 2>&1
    echo "B2 count exit $?" ;;
  B3)
    set -- "${1:?B3 dir}"/B3_e4_golive_*_${C}_*.json; need "$@"
    $PY -B $A/golive_stale_check.py judge "$@" > "$D/B3_golive_stale_check.txt" 2>&1; echo "stale exit $?"
    $PY -B $A/mode_entry_analysis.py "$@" > "$D/B3_mode_entry_analysis.txt" 2>&1; echo "mode entry exit $?" ;;
  B24)
    app=${1:?B2 app dir}; b3=${2:?B3 dir}
    set -- "$app"/B2_e4_presence_*_${C}_x2app.json "$b3"/B3_e4_golive_*_${C}_*.json; need "$@"
    $PY -B $A/b24_frame_content_judge.py "$@" > "$D/B24_frame_content_${C}.txt" 2>&1; echo "B24 exit $?" ;;
  B25)
    set -- "${1:?B20 dir}"/interlock_rekey-long_*.json; need "$@"
    [ $# -eq 1 ] || { echo "B25: $# rekey-long records, want 1"; exit 2; }
    $PY -B $A/b25_keystate_judge.py "$1" > "$D/B25_keystate_rekey-long_${C}.txt" 2>&1; echo "B25 exit $?" ;;
  B11)
    set -- "${1:?B11 dir}"/B11_e4_quiesce_*_${C}_*.json; need "$@"
    $PY -B $A/quiesce_analysis.py "$@" > "$D/B11_quiesce_analysis.txt" 2>&1; echo "B11 exit $?" ;;
  B11raw)
    dir=${1:?B11raw dir}
    set -- "$dir"/B11raw_e4_quiesce_*.json; need "$@"
    # the request-to-reply window, from the records alone (spec 3, topic (E), 2026-11-19), into a file
    # of its own: B11raw_rawpost_judge.txt was the capture judge's
    $PY -B $A/b11_rawpost_judge.py "$@" > "$D/B11raw_window_judge.txt" 2>&1; echo "judge exit $?"
    $PY -B $A/quiesce_analysis.py "$@" > "$D/B11raw_quiesce_analysis.txt" 2>&1; echo "qa exit $?" ;;
  B13)
    b13=${1:?B13 dir}; app=${2:?B2 app dir}; held=${3:?B2 held dir}
    set -- "$b13"/B13_e4_passive_*_${C}_*.json; need "$@"
    $PY -B $A/passive_analysis.py "$@" > "$D/B13_passive_analysis.txt" 2>&1; echo "passive exit $?"
    # B2's RESPOND arms by their full names: a glob in each folder would take both
    # arms twice when the two folders are one (an offline rerun over one bench folder)
    set -- "$b13"/B13_e4_passive_*passive_${C}_*.json "$app"/B2_e4_presence_respond_${C}_x2app.json "$held"/B2_e4_presence_respond_${C}_x2held.json; need "$@"
    for j in "$@"; do [ -f "$j" ] || { echo "B13: no $j"; exit 2; }; done
    $PY -B $A/respond_booking_check.py "$@" > "$D/B13_respond_booking_check.txt" 2>&1; echo "booking exit $?" ;;
  B5)
    # The four livetrain runs' arms re-judged from their records (x2_jam_cases.py
    # rejudge-livetrain), with the jam's start the witness's first error frame at or after
    # the train's send (gen-inhibit reviewer, answer to 0cfd6689, 2026-11-19). Each run's
    # record is the one its output names on its "wrote" line; the re-judgement goes to
    # <output>_rejudged.txt, which the suite's B5 reads in place of the output. Every record
    # is found before anything is written.
    txt=${1:?B5 dir}; recs=${2:?records dir}
    set -- "$txt"/B5_livetrain_p5000.txt "$txt"/B5_livetrain_p2000_run[0-9].txt; need "$@"
    [ $# -eq 4 ] && [ -e "$4" ] || { echo "B5: $# livetrain outputs, want 4"; exit 2; }
    pairs=()
    for f in "$@"; do
      r=$(sed -n 's/^wrote .*[\\/]\(x2_jam_livetrain_[0-9T]*\.json\)\r*$/\1/p' "$f")
      [ -n "$r" ] && [ -f "$recs/$r" ] || { echo "B5: no record for $(basename "$f") (${r:-no wrote line})"; exit 2; }
      pairs+=("$f" "$recs/$r")
    done
    set -- "${pairs[@]}"
    while [ $# -gt 0 ]; do
      o="$D/$(basename "${1%.txt}")_rejudged.txt"
      $PY -B $A/x2_jam_cases.py rejudge-livetrain "$2" > "$o" 2>&1; rc=$?   # before any other expansion
      echo "B5 $(basename "$1") exit $rc"
      shift 2
    done ;;
  B21client)
    # B21's two probe runs judged at the client from their records (ota_guard_client_judge.py; spec
    # 9.3, user 2026-11-19; the gen-inhibit reviewer's readings (s)-(w), answer to b07f7984), into
    # B21_client_<body>_<commit>.txt, which the suite's B21 reads; baseline_b21.sh writes the same
    # files on a run since topic (E). Each record is the one its probe output names on its "wrote"
    # line, all found before anything is written.
    txt=${1:?B21 dir}; recs=${2:?records dir}
    pairs=()
    for body in multipart image; do
      set -- "$txt"/B21_probe_${body}_*.txt
      [ $# -eq 1 ] && [ -e "$1" ] || { echo "B21client: $# $body probe outputs, want 1"; exit 2; }
      r=$(sed -n 's/^.*; wrote .*[\\/]\(ota_guard_raw_probe_[a-z]*_[0-9T]*\.json\)\r*$/\1/p' "$1")
      [ -n "$r" ] && [ -f "$recs/$r" ] || { echo "B21client: no record for $(basename "$1") (${r:-no wrote line})"; exit 2; }
      pairs+=("$body" "$recs/$r")
    done
    set -- "${pairs[@]}"
    while [ $# -gt 0 ]; do
      $PY -B $A/ota_guard_client_judge.py "$2" > "$D/B21_client_$1_${C}.txt" 2>&1; rc=$?
      echo "B21client $1 exit $rc"
      shift 2
    done ;;
  F4)
    # F4 (2026-11-27): RESPOND's receive loss over time from the mode POST, a measurement. The
    # arms' records only (<name>_arm<n>.json), not the _provenance.json files e4 writes beside
    # them. Exit 1 when the profile counted a record out; mode_entry_analysis always exits 0.
    set -- "${1:?F4 dir}"/F4_e4_respond_entry_${C}_*_arm[0-9].json; need "$@"
    $PY -B $A/respond_entry_profile.py "$@" > "$D/F4_respond_entry_profile.txt" 2>&1; rc=$?
    echo "profile exit $rc"
    $PY -B $A/mode_entry_analysis.py "$@" > "$D/F4_mode_entry_analysis.txt" 2>&1; echo "mode entry exit $?"
    [ "$rc" -eq 0 ] || exit 1 ;;
  DECIDEceil)
    # spec 12.4 "the decide histogram", bench half (2026-12-12; the gen-inhibit reviewer's ruling (c)):
    # the run's decide ceiling per mode, the larger of (a) the DECIDE check's figure and (b) the largest
    # decide.max_us over every page the run saved, naming the check that gave it. Since Q97 (user,
    # 2026-12-15) that max is a reference only, and spec 12.3's fixed limit is judged: 1600 us on every
    # page. Exit as the tool's: 1 when a page is over the limit or DECIDE gave a mode no figure, 2 when
    # the run holds no DECIDE record.
    [ -d "${1:?run dir}" ] || { echo "no run folder $1"; exit 2; }
    o=$($PY -B $A/decide_ceiling.py collect "$1" --out "$D" 2>&1); rc=$?
    echo "$o"; [ "$rc" -ne 2 ] || exit 2           # no DECIDE record: nothing written
    printf '%s\n' "$o" > "$D/decide_ceiling.txt"; exit $rc ;;
  B19present)
    # the fifth, forceinh, from 2026-12-13 (spec 6.5, gen-inhibit reviewer Q1); e3d9437's run has four
    [ $# -eq 4 ] || [ $# -eq 5 ] || { echo "B19present: 4 or 5 dirs, got $#"; exit 2; }
    n=$#; tags="rt txabort abortwin rxq"; [ $n -eq 5 ] && tags="$tags forceinh"
    for t in $tags; do
      f="$1/B19_present_$t.txt"; shift
      [ -f "$f" ] || { echo "B19present: no $f"; exit 2; }
      cp "$f" "$D/"
    done
    echo "B19present copied $n" ;;
  *) echo "unknown step $s"; exit 2 ;;
esac
