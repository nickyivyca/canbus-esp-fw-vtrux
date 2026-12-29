#!/usr/bin/env bash
# Baseline part B, the OTA group (baseline_run_list.md): the rows that need another
# image on the WiCAN -- B12 and B19 present (_man_rt), B19 and B23 (txabort), B19
# (abortwin), B19 and B26 (rxq), B17's second half (rxq_page, on rxq; _man2 until 2026-10-25),
# B19 absent and the prod page (prod) -- then _man back. The same runs as on c65c45e. Gen-inhibit tester,
# 2026-10-16 (run by hand before; this records them).
#
#   GI_COMMIT=e3d9437 REVERSE_IT_DIR=<reverse-it root> GI_WICAN_SSID=... GI_WICAN_POWER=<how the WiCAN is powered> \
#     GI_WICAN_BOARD=<wican_v3 or wican_pro: whose images (gi_board.py, 2026-12-29)> \
#     bash baseline_b_otagroup.sh <worktree> <prod build dir> [step ...]
#   steps: rt txabort abortwin forceinh forcereplay rxq rxq_page prod man   (default: all, in that order)
#   forceinh (2026-12-13): B19 present on the forceinh image (GI_FORCE_INHIBIT, spec 6.5)
#   forcereplay (2026-12-13): spec 12.4 "force-inhibit", bench half, on the board already on forceinh:
#   the night-1 M-mode slice replayed with INHIBIT armed, force turned on once the page reads key_on and
#   before the slice's first shift_lever_pos 4 (10.7332 s), then force_replay_judge.py. The step exits
#   with the replay's exit; the suite reads the judge's verdict from FORCE_judge.json.
#   rxq_page (2026-10-25, reviewer): B17b on the board already on rxq, --other man. With reproducible
#   builds (step 0b) a second clean build (_man2, the old step) is byte-identical to _man, so the
#   rxq image, a different binary, is the control here and in the prod page check.
#   also: prod_rxq30 (B19's RXQ probe 30 s after QUIESCE, on prod; not in the default)
#   GI_NO_OTA=1: each step's own OTA is left to the chain runner (2026-10-18)
#
# Every OTA goes through ota_pcap.sh (a Wi-Fi capture around it; the open 128 KiB
# observation). An OTA that is not verdict (c) TOOK stops the group: no retry
# (reviewer, 2026-10-16). Run from the reverse-it root.
set -u
W=${1:?worktree}; P=${2:?prod build dir}; shift 2
H="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"; . "$H/bench_host.sh"; A=$(hpath "$H")   # this folder, gen-inhibit/tools/bench
cd "${REVERSE_IT_DIR:?set REVERSE_IT_DIR to the reverse-it root}" || exit 2
DATA=projects/vtrux/notes/artifacts/gen-inhibit   # the SeaDrive half, relative to REVERSE_IT_DIR: runs/ and fixtures
[ -z "${GI_FW_TOOLS:-}" ] || { echo "GI_FW_TOOLS is retired (2026-10-22): unset it"; exit 2; }
C=${GI_COMMIT:?set GI_COMMIT}
D=${GI_OUT:-$DATA/runs/baseline_$C/bench}   # GI_OUT: the chain runner's check folder (2026-10-18)
mkdir -p "$D"
STEPS=${*:-rt txabort abortwin forceinh forcereplay rxq rxq_page prod man}
# The WiCAN's power as given (gen-inhibit reviewer, 2026-11-16), not a fixed "USB unplugged".
[ -n "${GI_WICAN_POWER:-}" ] || { echo "baseline_b_otagroup.sh needs GI_WICAN_POWER (how the WiCAN is powered, as read on the bench by a person; 2026-11-16): nothing run"; exit 2; }
PWR="$GI_WICAN_POWER; no WiCAN console capture; X2 756d6714 not held"
export MSYS_NO_PATHCONV=1   # restart_error_frames' /path arguments
ota() {   # ota <label> <image>
  # GI_NO_OTA=1 (the chain runner, 2026-10-18): the runner has already put the step's
  # image on the board, so the OTA named after the step is skipped. Others still run.
  if [ -n "${GI_NO_OTA:-}" ] && [ "$1" = "$s" ]; then echo "OTA $1 left to the runner"; return 0; fi
  [ -f "$2" ] || { echo "OTA $1: no image $2: the group stops here"; exit 1; }
  local stem="$D/otagroup_$1_$(date +%Y%m%dT%H%M%S)"
  bash $A/ota_pcap.sh "$2" "$stem"
  grep -q "VERDICT: (c) TOOK" "$stem.txt" || { echo "OTA $1 did not TOOK: the group stops here ($stem.txt)"; exit 1; }
}
. "$A/bench_images.sh"   # img_in: the image of $C, named with or without the commit (port step 0c)
# each image in build/<variant> of the WiCAN tree (shared/tools R31; port stage (b), 2026-11-28), the
# variant and the file's name the board's (GI_WICAN_BOARD, 2026-12-29)
img() { img_in "$(img_dir "$1")"; }
inert() { local tag=$1 expect=$2; shift 2
  $PY -B $A/test_only_inert.py --expect $expect "$@" --power "$PWR; image $tag" > "$D/B19_${expect}_$tag.txt" 2>&1
  echo "B19 $expect $tag exit $?"; tail -2 "$D/B19_${expect}_$tag.txt"; }
for s in $STEPS; do
  echo "== $(date +%H:%M:%S) $s"
  case $s in
    rt)
      ota rt "$(img rt)"
      # The crash's core (2026-12-29; restart_guard G5, user, Q178). On the WiCAN Pro, each crash on each
      # core: the restart stop first stalls the other core, so each is a case of its own. The OBD has
      # one core and keeps its order of before. A core that the image does not have is refused.
      case "${GI_WICAN_BOARD:-}" in
        wican_v3)  CYCLES="reboot crash crash reboot reboot crash"; NO_CORE=1 ;;
        wican_pro) CYCLES="reboot crash_illegal_core0 crash_illegal_core1 reboot crash_abort_core0 crash_abort_core1"; NO_CORE=2 ;;
        *) echo "B12: GI_WICAN_BOARD is '${GI_WICAN_BOARD:-}', not wican_v3 or wican_pro: nothing run"; exit 2 ;;
      esac
      k=0
      for r in $CYCLES; do
        k=$((k + 1))
        case $r in
          reboot) extra="--restart reboot" ;;
          crash)  extra="--restart crash --crash-path /gi_quiesce?crash=illegal" ;;
          *) kind=${r#crash_}; extra="--restart crash --crash-path /gi_quiesce?crash=${kind%_core?} --core ${r#*_core}" ;;
        esac
        $PY -B $A/restart_error_frames.py --condition live --cycles 1 $extra \
          --record-get /gi_quiesce --power "$PWR; image $C _man_rt" > "$D/B12_${k}_live_$r.txt" 2>&1
        echo "B12 $k live $r exit $?"
      done
      $PY -B $A/restart_error_frames.py --condition off --restart crash --crash-path "/gi_quiesce?crash=illegal" \
        --want-refused $NO_CORE --power "$PWR; image $C _man_rt" > "$D/B12_core_refused.txt" 2>&1
      echo "B12 core $NO_CORE refused exit $?"
      $PY -B $A/restart_error_frames.py --condition off --cycles 1 --restart reboot \
        --record-get /gi_quiesce --power "$PWR; image $C _man_rt" > "$D/B12_7_off_reboot.txt" 2>&1
      echo "B12 7 off reboot exit $?"
      inert rt present --switch RESTART_GUARD_TEST
      # The page as the rt step leaves it: mode, uptime, latch (reviewer, 2026-10-20).
      # Without rt_self's OTA the next step starts from this state, not a fresh boot.
      $PY -B $A/page_state.py --label "B12 rt end" --out "$D/B12_rt_end_page.json"; echo "rt end page exit $?"
      # No second OTA of _man_rt over itself ("rt_self", dropped 2026-10-20, reviewer). An
      # OTA always writes the slot that is not running, and a failed or rolled-back next
      # upload falls back to the image running when it started: _man_rt either way, with
      # or without rt_self, and _man is never that fallback. The c65c45e B19 addendum's
      # STEP 2 (_man2 over _man2 "so both slots hold it") is the same move, no effect.
      ;;
    txabort)
      ota txabort "$(img txabort)"
      inert txabort present --switch TWAI_PORT_TXABORT_PROBE
      $PY -B $A/wican_txabort_bench.py --no-ixxat > "$D/B23_txabort_bench.txt" 2>&1; echo "B23 exit $?"
      ;;
    abortwin)
      ota abortwin "$(img abortwin)"
      inert abortwin present --switch GI_INSTRUMENT_ABORTWIN
      ;;
    forceinh)   # spec 6.5's test build (2026-12-13, gen-inhibit reviewer, Q1)
      ota forceinh "$(img forceinh)"
      inert forceinh present --switch GI_FORCE_INHIBIT
      ;;
    forcereplay)   # spec 12.4 "force-inhibit", bench half (gen-inhibit/main 5943d7f6; reviewer's order, 2026-12-13)
      $PY -B $A/e4_device_calibration.py --capture "$(hpath "$PWD/$DATA/runs/night1_m_230017_23s.log")" \
        --window-start 0.0 --seconds 23 --arm idle --force-on-key 10.73 \
        --out "$D/FORCE_replay.json" > "$D/FORCE_replay.txt" 2>&1
      FORCE_RC=$?; echo "FORCE replay exit $FORCE_RC"
      if [ "$FORCE_RC" -eq 0 ]; then
        $PY -B $A/force_replay_judge.py "$D/FORCE_replay.json" --arm idle --out "$D/FORCE_judge.json" \
          > "$D/FORCE_judge.txt" 2>&1
        echo "FORCE judge exit $?"; head -1 "$D/FORCE_judge.txt"
      fi
      ;;
    rxq)
      ota rxq "$(img rxq)"
      inert rxq present --switch GI_INSTRUMENT_RXQ
      for a in idle_a idle_b loaded; do
        arm=idle; [ $a = loaded ] && arm=loaded
        $PY -B $A/e4_device_calibration.py --capture "$(hpath "$PWD/$DATA/runs/truck_passive2.log")" \
          --window-start 0.0 --seconds 35 --arm $arm --out "$D/B26_rxq_$a.json" > "$D/B26_rxq_$a.txt" 2>&1
        echo "B26 $a exit $?"
      done
      ;;
    prod)
      ota prod "$(img_in "$P" "")"
      # GI_FORCE_INHIBIT and GI_INSTRUMENT_ERRTIME from 2026-12-13 (gen-inhibit reviewer, Q1),
      # before the rollback probe, which may leave the other slot running.
      inert prod absent --switch RESTART_GUARD_TEST --switch GI_INSTRUMENT_RXQ \
        --switch GI_INSTRUMENT_ABORTWIN --switch GI_FORCE_INHIBIT --switch GI_INSTRUMENT_ERRTIME \
        --switch OTA_HEALTH_FAULT_INJECT
      inert prod_txabort absent --switch TWAI_PORT_TXABORT_PROBE
      $PY -B $A/spec11_page_check.py --image "$(img_in "$P" "")" --other "$(img rxq)" \
        --out "$D/B19_spec11_page_prod.json" > "$D/B19_spec11_page_prod.txt" 2>&1; echo "prod page exit $?"
      ;;
    prod_rxq30)   # RXQ again 30 s after the QUIESCE probe, on prod (reviewer, 2026-10-17; e3d9437 00:58)
      $PY -B $A/test_only_inert.py --expect absent --switch RESTART_GUARD_TEST --switch GI_INSTRUMENT_RXQ \
        --gap-s 30 --power "$PWR; image prod" > "$D/B19_absent_prod_rxq_gap30.txt" 2>&1
      echo "B19 absent prod rxq gap30 exit $?"; tail -3 "$D/B19_absent_prod_rxq_gap30.txt"
      ;;
    rxq_page)   # B17b, the board already on rxq (no OTA here: the rxq step made it)
      $PY -B $A/spec11_page_check.py --image "$(img rxq)" --other "$(img man)" \
        --out "$D/B17_spec11_page_${C}_rxq.json" > "$D/B17_spec11_page_${C}_rxq.txt" 2>&1; echo "B17b exit $?"
      ;;
    man)
      ota man_back "$(img man)"
      ;;
    *) echo "unknown step $s"; exit 2 ;;
  esac
done
sed -i "s/$GI_WICAN_SSID/<GI_WICAN_SSID>/g" "$D"/B12_*.txt "$D"/B19_*.txt "$D"/B23_*.txt "$D"/B26_*.txt "$D"/B17_*.txt \
  "$D"/FORCE_*.txt 2>/dev/null
echo "== $(date +%H:%M:%S) done"
[ "${FORCE_RC:-0}" -eq 0 ] || { echo "the force replay exited $FORCE_RC"; exit "$FORCE_RC"; }
