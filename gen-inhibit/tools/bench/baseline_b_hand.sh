#!/usr/bin/env bash
# Baseline part B, the rows run by hand on e3d9437 (baseline_run_list.md): B1, B2's
# six arms, B9, B10, B14, B15-B18 and B20, with the arguments of those runs as the
# transcripts recorded them (2026-10-17). Gen-inhibit tester, 2026-10-18, for the
# chain runner; each step is one check.
#
#   GI_COMMIT=e3d9437 REVERSE_IT_DIR=<reverse-it root> GI_IMAGES=<WiCAN tree with build/<variant>/, port stage (b)> \
#   GI_PW_IMAGE="image e3d9437 _man (md5 95977df0, elf 25f50ac0)" GI_WICAN_POWER=<how the WiCAN is powered> \
#   [GI_OUT=<dir>] [GI_WICAN_BOARD=<wican_v3 or wican_pro: whose images, for the steps that take one; gi_board.py>] \
#   bash baseline_b_hand.sh <step> ...
#   steps: B1 B2app B2held B9 B14 B15 B16 B17a B18 B20 NONODE F4 F5 C1r C1 A1 A1r A2 A3 B DECIDE FC FCforce
#          HOLD HOLDflash HOLDcanfail
#   (B10 moved to baseline_b_jam.sh on 2026-12-17: its floods are the X2 jammer's pulse train now,
#   the gen-inhibit reviewer's answer after bench run 1fe2.)
#
# HOLD and HOLDflash (2026-12-16) are spec 6.7's bench cases (the 12.4 row "hold" and gate
# condition 11's B5 clause, Q99 to Q104) on the _man image: interlock_bench's hold-* cases and
# gate-fc-high (HOLD; B20 runs them too, so HOLD is for a run without B20), and hold_flash.py,
# the row's "no flash write on either request" over USB (HOLDflash, judged on its exit).
# HOLDcanfail is HOLDflash's device-level can-fail (hold_flash.py --can-fail: B29's config round
# trip between two reads, which must differ; the gen-inhibit reviewer, 2026-12-16), its exit.
#
# FC and FCforce (2026-12-15) are spec 6.6's bench cases (the 12.4 row "failed-start count", Q96):
# interlock_bench's failcount-latch, failcount-keyon, trip5-0x5A0 and gate-no-0x5A0 on the _man
# image (FC; B20 runs them too, so FC is for a run without B20), and failcount-force with
# --forceinh on the _forceinh image (FCforce).
#
# DECIDE (2026-12-12) is decide_ceiling.py measure, part (a) of the run's decide max (spec
# 12.4 "the decide histogram"): INHIBIT then PASSIVE on the replay, GI_DECIDE_S (600) s each.
# Since Q97 (2026-12-15) that max is a reference, and each page is judged against 1600 us.
#
# A1, A2, A3 and B (2026-11-30, the auto-arm supply batch) are autoarm_supply_cases.py --case
# <step>, on the auto-arm image, each cycle's records and <step>_summary.json in $D. It has no
# judge, so its exit (0, 1, or 3 for a supply refusal) is the script's, after the others'.
# A1r (2026-12-01, gen-inhibit reviewer) is the same script's restart case beside A1.
#
# C1r and C1 (2026-11-30, the auto-arm supply batch) are upload_cut_probe.py: an upload of
# _rt (build/rt/ of $C) cut part way on the _man image, then the next boot and two full
# uploads, back to _man. _rt, not the prod stand-in, since 2026-12-01 (gen-inhibit reviewer,
# ruling (a)): the prod stand-in and _man are one ELF, so the probe refused the upload. C1r, the rehearsal (not a spec row; user, 2026-11-30): --kind kill at
# 50 %, then /system_reboot, two runs. C1, spec 12.4 "a power cut during an OTA upload":
# --kind powercut at 25 % and at 75 %, one run each, through the bench supply (VTRUX_SUPPLY,
# so the suite marks the check supply "cycles"). Either exits 1 when a run fails.
#
# F4 (2026-11-27) is the RESPOND entry measurement: nine e4 arms, RESPOND POSTed into live
# traffic, six of them polled at 2 Hz. It needs the X2 on its own image.
#
# NONODE (2026-10-20) is nonode_bench.py, spec 12.4 "a bus with no other node"; it
# needs GI_TERMINATION and GI_MAN_SHA, and writes its record beside its .txt.
# F5 (2026-11-27) is unacked_bench.py, the probe's no-acknowledge modes (shared/twai_port
# T13), on the _txabort image with the X2 held; GI_F5_PLAN picks its plan (default full).
# Its exit (0, 1 control failed or a call failed, 2 refused) is the script's.
# The X2's state is not changed here: B2held, B9, B14, NONODE and F5 need it held in ROM
# (x2_hold.py), the rest need it on its own image, and the runner sees to that. The
# power line says which. GI_WICAN_SSID is read from firmware/bench-holder.md when
# unset (that file is its only home) and redacted from this script's .txt outputs.
# Run from the reverse-it root.
set -u
H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; . "$H/bench_host.sh"; A=$(hpath "$H")   # this folder, gen-inhibit/tools/bench
cd "${REVERSE_IT_DIR:?set REVERSE_IT_DIR to the reverse-it root}" || exit 2
DATA=projects/vtrux/notes/artifacts/gen-inhibit   # the SeaDrive half, relative to REVERSE_IT_DIR: runs/ and fixtures
[ -z "${GI_FW_TOOLS:-}" ] || { echo "GI_FW_TOOLS is retired (2026-10-22): unset it"; exit 2; }
C=${GI_COMMIT:?set GI_COMMIT}
D=${GI_OUT:-$DATA/runs/baseline_$C/bench}
W=${GI_IMAGES:-}
mkdir -p "$D"
: "${GI_PW_IMAGE:?set GI_PW_IMAGE (the image line of the power record)}"
export GI_WICAN_SSID=${GI_WICAN_SSID:-$(grep -o 'SoftAP `WiCAN_[0-9a-fA-F]*`' firmware/bench-holder.md | head -1 | grep -o 'WiCAN_[0-9a-fA-F]*')}
[ -n "$GI_WICAN_SSID" ] || { echo "no WiCAN SSID in firmware/bench-holder.md"; exit 2; }
G=$A
GD=$(hpath "$PWD/$DATA")
# The WiCAN's power as given (gen-inhibit reviewer, 2026-11-16): the records said "USB unplugged"
# whatever the bench had. From 2026-11-30 the WiCAN is on the bench supply's 12 V (user, 2026-11-30).
# From 2026-12-05 its USB stays plugged in through an adapter that cuts the 5 V, so the supply is its
# only power and it is on USB only while the supply is on (AGENTS.md); the settings' gi_wican_power
# says so.
[ -n "${GI_WICAN_POWER:-}" ] || { echo "baseline_b_hand.sh needs GI_WICAN_POWER (how the WiCAN is powered, as read on the bench by a person; 2026-11-16): nothing run"; exit 2; }
PW_APP="$GI_WICAN_POWER; no WiCAN console capture; $GI_PW_IMAGE; X2 756d6714 not held"
PW_HELD="$GI_WICAN_POWER; no WiCAN console capture; $GI_PW_IMAGE; X2 756d6714 held in ROM (x2_hold.py)"
# A B2 arm that exits non-zero makes the script exit 1 after the
# rest have run (reviewer, 2026-10-25): the arms cases have no judge, so they were a
# PASS on exit 0 while every arm failed (6926fb0 re-run 2, a Wi-Fi outage).
# The judged steps are judged from their own outputs and are not counted.
ARMS_FAILED=0
CUT_FAILED=0
e4() {   # e4 <name> <args...>: one e4 arm, as B2 on e3d9437
  local n=$1; shift
  $PY -B "$G/e4_device_calibration.py" --arm idle --offset-us 500 "$@" --out "$D/$n.json" > "$D/$n.txt" 2>&1
  local r=$?
  echo "$n exit $r"
  [ $r -eq 0 ] || ARMS_FAILED=$((ARMS_FAILED + 1))
}
red() { for f in "$@"; do [ -f "$f" ] && sed -i "s/$GI_WICAN_SSID/<GI_WICAN_SSID>/g" "$f"; done; }
. "$A/bench_images.sh"   # img_in: the image of $C, named with or without the commit (port step 0c)
b2() {   # b2 <x2app|x2held>
  e4 B2_e4_presence_inhibit_${C}_$1 --capture "$GD/runs/truck_passive2.log" --window-start 0 --seconds 30 --mode inhibit
  e4 B2_e4_presence_respond_${C}_$1 --capture "$GD/runs/truck_passive2.log" --window-start 20 --seconds 30 --mode respond
  e4 B2_e4_presence_longarm_${C}_$1 --capture "$GD/runs/scottsvalley_armable_300s.log" --window-start 0 --seconds 300 --mode inhibit
  red "$D"/B2_e4_presence_*_${C}_$1.txt
}
for s in "$@"; do
  echo "== $(date +%H:%M:%S) $s"
  case $s in
    B1)
      $PY -B $A/slcan_refusal_probe.py --power "$PW_APP" > "$D/B1_slcan_refusal_stdout.txt" 2>&1; echo "B1 exit $?"
      red "$D/B1_slcan_refusal_stdout.txt" ;;
    B2app) b2 x2app ;;
    B2held) b2 x2held ;;
    B9)
      $PY -B $A/wrong_bitrate_errors.py calibrate --x2 held --power "$PW_HELD" > "$D/B9_wrong_bitrate_calibrate.txt" 2>&1; echo "B9 exit $?"
      red "$D/B9_wrong_bitrate_calibrate.txt" ;;
    B14)
      $PY -B $A/observe_ack_probe.py --power "$PW_HELD" --x2 held > "$D/B14_observe_ack_probe.txt" 2>&1; echo "B14 exit $?"
      red "$D/B14_observe_ack_probe.txt" ;;
    B15)
      $PY -B $A/wican_segment_probe.py > "$D/B15_wican_segment_probe.txt" 2>&1; echo "B15 exit $?"
      red "$D/B15_wican_segment_probe.txt" ;;
    B16)
      $PY -B $A/page_only_baseline.py --power "$PW_APP" --seconds 360 > "$D/B16_page_only_baseline.txt" 2>&1; echo "B16 exit $?"
      red "$D/B16_page_only_baseline.txt" ;;
    B17a)
      [ -n "$W" ] || { echo "B17a needs GI_IMAGES"; exit 2; }
      # --other: the rxq image, a different binary (reviewer, 2026-10-25): with reproducible builds
      # (step 0b) a second clean build, man2, is byte-identical to man and can be no control.
      M=$(img_in "$(img_dir man)" "") && M2=$(img_in "$(img_dir rxq)" "") || exit 2
      $PY -B $A/spec11_page_check.py --image "$M" \
        --other "$M2" --out "$D/B17_spec11_page_${C}_man.json" \
        > "$D/B17_spec11_page_${C}_man.txt" 2>&1; echo "B17a exit $?"
      red "$D/B17_spec11_page_${C}_man.txt" ;;
    B18)   # schema 8 (port step 0c): the build id against the flashed _man image; --expect-sha for schema 7
      [ -n "$W" ] || { echo "B18 needs GI_IMAGES"; exit 2; }
      M=$(img_in "$(img_dir man)" "") || exit 2
      $PY -B $A/diag_build_page_check.py --image "$M" --expect-sha $C \
        --out "$D/B18_diag_build_page_check.json" \
        > "$D/B18_diag_build_page_check.txt" 2>&1; echo "B18 exit $?"
      red "$D/B18_diag_build_page_check.txt" ;;
    B20)   # every case interlock_bench lists, as on e3d9437 (28 then)
      CASES=$($PY -B $A/interlock_bench.py list 2>/dev/null | awk 'NF>=4 && $1 ~ /^[a-z0-9]+(-[a-z0-9.]+)+$/ {print $1}' | tr '\n' ' ')
      echo "cases: $(echo $CASES | wc -w)"
      [ -n "$CASES" ] || { echo "interlock_bench list gave no cases"; exit 2; }
      $PY -B $A/interlock_bench.py run $CASES --power "$PW_APP" > "$D/B20_interlock_bench_run.txt" 2>&1; echo "B20 exit $?"
      red "$D/B20_interlock_bench_run.txt" ;;
    FC)    # spec 6.6's cases on the _man image (2026-12-15)
      $PY -B $A/interlock_bench.py run failcount-latch failcount-keyon trip5-0x5A0 gate-no-0x5A0 --power "$PW_APP" \
        > "$D/FC_interlock_bench_run.txt" 2>&1; echo "FC exit $?"
      red "$D/FC_interlock_bench_run.txt" ;;
    HOLD)  # spec 6.7's cases and gate condition 11's B5 clause on the _man image (2026-12-16)
      $PY -B $A/interlock_bench.py run hold-90 hold-climb hold-off hold-keyon hold-latched hold-m hold-trip1 hold-gate \
        gate-fc-high --power "$PW_APP" > "$D/HOLD_interlock_bench_run.txt" 2>&1; echo "HOLD exit $?"
      red "$D/HOLD_interlock_bench_run.txt" ;;
    HOLDflash)   # spec 6.7 "RAM only": no flash write on either hold request (2026-12-16); its exit
      $PY -B $A/hold_flash.py --out "$D" > "$D/HOLDflash_hold_flash.txt" 2>&1; HOLDFLASH_RC=$?
      echo "HOLDflash exit $HOLDFLASH_RC"
      red "$D/HOLDflash_hold_flash.txt" ;;
    HOLDcanfail)   # HOLDflash's device-level can-fail (the gen-inhibit reviewer, 2026-12-16; Q45's conditions):
                   # a config store between two reads must show; restored; its exit
      $PY -B $A/hold_flash.py --out "$D" --can-fail > "$D/HOLDcanfail_hold_flash.txt" 2>&1; HOLDCANFAIL_RC=$?
      echo "HOLDcanfail exit $HOLDCANFAIL_RC"
      red "$D/HOLDcanfail_hold_flash.txt" ;;
    FCforce)   # spec 6.6 with force-inhibit on, on the _forceinh image (2026-12-15)
      $PY -B $A/interlock_bench.py run failcount-force --forceinh --power "$PW_APP" \
        > "$D/FCforce_interlock_bench_run.txt" 2>&1; echo "FCforce exit $?"
      red "$D/FCforce_interlock_bench_run.txt" ;;
    NONODE)
      : "${GI_TERMINATION:?set GI_TERMINATION (where the CAN1 terminators are, as read on the bench)}"
      : "${GI_MAN_SHA:?set GI_MAN_SHA (wican_man elf_sha256)}"
      GI_RUNS_DIR=$D $PY -B $A/nonode_bench.py --termination "$GI_TERMINATION" --man-sha "$GI_MAN_SHA" \
        > "$D/NONODE_nonode_bench.txt" 2>&1; echo "NONODE exit $?"
      red "$D/NONODE_nonode_bench.txt" ;;
    F4)   # F4 (gen-inhibit reviewer, 2026-11-26; tester, 2026-11-27): RESPOND entered from OFF into
          # live traffic, one POST per arm (phase 1: one POST per truck wake), 5 s into the replay,
          # then 60 s of it. Six arms poll the page at 2 Hz (rx_missed and ctr_bad over time from the
          # POST); three are unpolled, since polling may change the loss (2026-10-10: 1 Hz arms 0, 0, 0
          # against 15, 0, 0 unpolled). Interleaved. A measurement: respond_entry_profile.py and
          # mode_entry_analysis.py read them (baseline_b_desk.sh F4).
      for n in 1 2 3; do
        for v in p2hz_a p2hz_b unpolled; do
          case $v in p2hz*) poll="--poll-hz 2" ;; *) poll="" ;; esac
          e4 F4_e4_respond_entry_${C}_${v}_arm$n --capture "$GD/runs/scottsvalley_armable_300s.log" \
            --window-start 20 --seconds 65 --mode respond --arm-after 5 $poll
        done
      done
      red "$D"/F4_e4_respond_entry_${C}_*.txt ;;
    F5)    # unacked_bench.py: the probe's no-acknowledge modes (F5, 2026-11-27); no judge, so its exit is the script's
      GI_RUNS_DIR=$D $PY -B $A/unacked_bench.py ${GI_F5_PLAN:+--plan "$GI_F5_PLAN"} \
        > "$D/F5_unacked_bench.txt" 2>&1; F5_RC=$?; echo "F5 exit $F5_RC"
      red "$D/F5_unacked_bench.txt" ;;
    A4)   # spec 12.4 "the boot's flash writes come before going live", bench clause (a) (2026-12-09): the
          # auto-arm image uploaded by OTA into the replay, then a reboot on it; autoarm_supply_cases.py, its exit
      [ -n "$W" ] || { echo "A4 needs GI_IMAGES"; exit 2; }
      M=$(img_auto "$(img_dir autoarm)") || { echo "A4: not one auto-arm image: $M"; exit 2; }
      $PY -B $A/autoarm_supply_cases.py --case A4 --bin "$M" --power "$PW_APP" --out-dir "$D" \
        > "$D/A4_autoarm_supply_cases.txt" 2>&1; rc=$?; echo "A4 exit $rc"
      red "$D/A4_autoarm_supply_cases.txt"
      [ "$rc" -le "${CASE_RC:-0}" ] || CASE_RC=$rc ;;
    B28)  # spec 12.4 "a disarm waits for the frame on the wire", bench half (2026-12-09): repeated disarms from
          # live INHIBIT on the replay, 0 witness error frames (those after an arm are counted apart and
          # printed, 2026-12-30); disarm_wire_bench.py, judged on its exit
      $PY -B $A/disarm_wire_bench.py --out "$D" --cycles "${GI_B28_CYCLES:-30}" \
        > "$D/B28_disarm_wire_bench.txt" 2>&1; B28_RC=$?; echo "B28 exit $B28_RC"
      red "$D/B28_disarm_wire_bench.txt" ;;
    B29)  # spec 12.4 "the bus settings are fixed", bench half (2026-12-09; the config round trip as the user
          # ruled Q45): stored 250K, silent, APStation; hotspot up, 500 kbit/s normal, listen-only OBSERVE; restored
      $PY -B $A/bus_settings_bench.py --out "$D" > "$D/B29_bus_settings_bench.txt" 2>&1; B29_RC=$?; echo "B29 exit $B29_RC"
      red "$D/B29_bus_settings_bench.txt" ;;
    DECIDE)   # spec 12.4 "the decide histogram", bench half (2026-12-12, user, Q68; the gen-inhibit reviewer's
              # ruling (c)): INHIBIT then PASSIVE on the replay, 10 min each, the page read every 5 s; part (a)
              # of the run's decide max (a reference since Q97, 2026-12-15; each page judged against
              # 1600 us). decide_ceiling.py measure, judged on its exit
      $PY -B $A/decide_ceiling.py measure --out "$D" --seconds "${GI_DECIDE_S:-600}" \
        > "$D/DECIDE_decide_ceiling.txt" 2>&1; DECIDE_RC=$?; echo "DECIDE exit $DECIDE_RC"
      red "$D/DECIDE_decide_ceiling.txt" ;;
    A1|A1r|A2|A3|B)   # autoarm_supply_cases.py (2026-11-30; A1r 2026-12-01): the auto-arm image's power cases; no judge, its exit is the script's
      $PY -B $A/autoarm_supply_cases.py --case "$s" --power "$PW_APP" --out-dir "$D" \
        > "$D/${s}_autoarm_supply_cases.txt" 2>&1; rc=$?; echo "$s exit $rc"
      red "$D/${s}_autoarm_supply_cases.txt"
      [ "$rc" -le "${CASE_RC:-0}" ] || CASE_RC=$rc ;;
    C1r|C1)   # upload_cut_probe.py (2026-11-30): the _man image runs; _rt is uploaded (ruling (a), 2026-12-01)
      [ -n "$W" ] || { echo "$s needs GI_IMAGES"; exit 2; }
      M=$(img_in "$(img_dir man)" "") && P=$(img_in "$(img_dir rt)" "_rt") || exit 2
      if [ "$s" = C1r ]; then RUNS="kill:0.5:1 kill:0.5:2"; else RUNS="powercut:0.25:1 powercut:0.75:2"; fi
      for r in $RUNS; do
        k=${r%%:*}; rest=${r#*:}; at=${rest%%:*}; n=${rest#*:}
        o="$D/${s}_upload_cut_${k}_at${at}_run$n"
        $PY -B $A/upload_cut_probe.py --kind "$k" --image "$M" --other "$P" --at "$at" --out "$o.json" \
          > "$o.txt" 2>&1; rc=$?; echo "$s $k at $at run $n exit $rc"
        red "$o.txt"
        [ $rc -eq 0 ] || CUT_FAILED=$((CUT_FAILED + 1))
        [ $rc -ne 2 ] || break          # refused: the device is not as the next run needs
      done ;;
    *) echo "unknown step $s"; exit 2 ;;
  esac
done
echo "== $(date +%H:%M:%S) done"
[ "$ARMS_FAILED" -eq 0 ] || { echo "$ARMS_FAILED B2 or F4 arm(s) exited non-zero"; exit 1; }
[ "${F5_RC:-0}" -eq 0 ] || { echo "F5 exited $F5_RC"; exit "$F5_RC"; }
[ "${B28_RC:-0}" -eq 0 ] || { echo "B28 exited $B28_RC"; exit "$B28_RC"; }
[ "${B29_RC:-0}" -eq 0 ] || { echo "B29 exited $B29_RC"; exit "$B29_RC"; }
[ "${DECIDE_RC:-0}" -eq 0 ] || { echo "DECIDE exited $DECIDE_RC"; exit "$DECIDE_RC"; }
[ "${HOLDFLASH_RC:-0}" -eq 0 ] || { echo "HOLDflash exited $HOLDFLASH_RC"; exit "$HOLDFLASH_RC"; }
[ "${HOLDCANFAIL_RC:-0}" -eq 0 ] || { echo "HOLDcanfail exited $HOLDCANFAIL_RC"; exit "$HOLDCANFAIL_RC"; }
[ "$CUT_FAILED" -eq 0 ] || { echo "$CUT_FAILED upload cut run(s) exited non-zero"; exit 1; }
[ "${CASE_RC:-0}" -eq 0 ] || { echo "an auto-arm supply case exited $CASE_RC"; exit "$CASE_RC"; }
