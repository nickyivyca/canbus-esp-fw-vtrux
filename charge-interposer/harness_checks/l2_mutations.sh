#!/usr/bin/env bash
# Mutation check for test_l2_bridge, and since port step 2b for
# test_canport_contract's vehicle half (Q-X, spec 2.4's counter mapping),
# and from 2026-12-02 both ports' can_port registration (RG1-RG2).
# Y and Z (2026-11-13): main.cpp's dispatch by port, spec 2's "The
# charger's frames count only from the charger port" (sa-c0-vehicle-port).
#
# The L2 harness exists because the whole bridge loop had never run on a
# host. Its coverage assertion exists because the MCP2515 RECEIVE path had
# never run either -- the INT pin was unmodelled, every suite was green,
# and nothing said so. This script puts that back and requires the
# coverage check to catch it.
#
# Rev 2 (charge-interposer tester, 2026-10-07). Rev 1 could not fail:
#   - build() listed its sources by hand, missed l3_replay.cpp, and did not
#     link -- and nothing checked that it had;
#   - the control then listed cases from a binary that did not exist, got
#     none, looped zero times and printed "control PASSES, all cases";
#   - mutations A and B were "caught" by the same link failure;
#   - mutation C named a path that did not exist, and `cmp -s` on two
#     missing files counted as "applied" -- and the build compiled a
#     different copy of main.cpp anyway.
# Now the sources are globbed exactly as host_bridge/run.sh globs them; a
# build that fails is a failed control (or a meaningless mutation), never a
# pass; the control must find at least one case and pass every one; every
# mutation names a file under the work tree, is compared against its own
# pristine copy, and is compiled from the place it was mutated.
#
# Run:  bash charge-interposer/harness_checks/l2_mutations.sh
#       (REVERSE_IT_DIR = SeaDrive's reverse-it root, for the fixtures;
#        under WSL pass it with WSLENV=REVERSE_IT_DIR/p)
set -u

# The code is the tree this script is in (moved into git from reverse-it's
# interposer-firmware/ folder, port step 0, 2026-10-26). INTERPOSER_CODE is
# not needed; if it is set, it must name this same charge-interposer/.
CODE="$(cd "$(dirname "$0")/.." && pwd -P)"
if [ -n "${INTERPOSER_CODE:-}" ] && \
   [ "$(cd "$INTERPOSER_CODE" 2>/dev/null && pwd -P)" != "$CODE" ]; then
  echo "INTERPOSER_CODE=$INTERPOSER_CODE is not this tree's charge-interposer/ ($CODE)" >&2
  exit 2
fi
HB="$(cd "$CODE/fw_harness/host_bridge" && pwd)"
SRC="$(cd "$CODE/firmware/main" && pwd)"
# The work tree is outside the project, so l3_replay.cpp's relative
# candidates for its pinned stimulus cannot resolve; it reads this first.
# The fixture stays in SeaDrive (beside this script before the move): the
# runner's L3_STIMULUS if set, else under REVERSE_IT_DIR.
L3_STIMULUS="${L3_STIMULUS:-${REVERSE_IT_DIR:?REVERSE_IT_DIR is not set -- the SeaDrive reverse-it root}/projects/vtrux/notes/artifacts/interposer-firmware/l3_stimulus.txt}"
export L3_STIMULUS
# The shared folders, found as host_bridge/run.sh finds them, by its
# l2_build.sh (port step 2b: the vehicle port is the shared twai_port behind
# can_port, on the shared TWAI driver fake). They are compiled from where
# they are, never mutated here: every mutation below is of the interposer's
# own code or of this harness.
. "$HB/l2_build.sh"
hb_shared || exit 2
# The work folder is this run's own under the tree's scratch/, never the
# system temp folder, removed when the script exits (scratch_run.sh).
. "$CODE/scratch_run.sh" || exit 2
scratch_run l2-mutations || exit 2
WORK="$SCRATCH_RUN"
mkdir -p "$WORK/fw" "$WORK/obj" "$WORK/PRISTINE/fw"
cp "$HB"/*.cpp "$HB"/*.h "$WORK"/
# main/'s .c files too: hb_c_objs builds the generated intp_diag_table.c
# from the fw folder (schema 5)
cp "$SRC"/*.cpp "$SRC"/*.h "$SRC"/*.c "$WORK/fw"/
cp "$HB"/*.cpp "$HB"/*.h "$WORK/PRISTINE"/
cp "$SRC"/*.cpp "$SRC"/*.h "$SRC"/*.c "$WORK/PRISTINE/fw"/
cd "$WORK" || exit 2
INC=(-I . -I fw "${HB_INC_SHARED[@]}")
# The C sources, once, as C, as run.sh compiles them.
if ! hb_c_objs "$WORK/obj" "$WORK" "$WORK/fw" > "$WORK/build.txt" 2>&1; then
  head -5 "$WORK/build.txt"
  echo "*** the C sources DID NOT BUILD -- nothing below would mean anything ***"
  exit 1
fi

# The same source set as host_bridge/run.sh builds test_l2_bridge from:
# every non-test .cpp in host_bridge (globbed, so a new shim cannot be
# missed the way l3_replay.cpp was), the shared fake's C++ interface, plus
# main.cpp, both ports and the core, from fw/ so a mutation of fw/main.cpp
# is the main.cpp that is compiled, and the C objects above.
# -> 0 if it built, 1 if not. The binary is removed first, so a failed
# build can never leave the previous one behind to be run.
build() {
  rm -f "$WORK/run"
  hb_test_inputs test_l2_bridge "$WORK" "$WORK/fw" "$WORK/obj"
  if ! g++ -std=c++11 -O2 "${INC[@]}" "${HB_T_DEFS[@]}" -o "$WORK/run" \
       "${HB_T_SRCS[@]}" "${HB_T_OBJS[@]}" > "$WORK/build.txt" 2>&1; then
    head -5 "$WORK/build.txt"
    return 1
  fi
  [ -x "$WORK/run" ]
}

# test_canport_contract, as run.sh builds it (since port step 2b it checks
# the vehicle port's PortView too, so port_view.h's counter mapping is
# mutated against it below, Q-X): from fw/, so a mutation of fw/port_view.h
# is the one compiled. -> 0 if it built, 1 if not; the binary is removed
# first.
build_contract() {
  rm -f "$WORK/contract"
  hb_test_inputs test_canport_contract "$WORK" "$WORK/fw" "$WORK/obj"
  if ! g++ -std=c++11 -O2 "${INC[@]}" ${HB_T_DEFS[@]+"${HB_T_DEFS[@]}"} \
       -o "$WORK/contract" "${HB_T_SRCS[@]}" "${HB_T_OBJS[@]}" \
       > "$WORK/build.txt" 2>&1; then
    head -5 "$WORK/build.txt"
    return 1
  fi
  [ -x "$WORK/contract" ]
}

rc=0

echo "=== CONTROL (unmutated) ==="
if ! build; then
  echo "*** CONTROL DID NOT BUILD -- nothing below would mean anything ***"
  exit 1
fi
# Rev 3 (2026-10-09): the control GATES on the cases the mutations run
# (NEED), each of which must pass unmutated. Every other case is run and
# reported, but a failure there does not void the script: since
# 2026-10-08 rx-rollover-order and rx-rollover-refill fail on a known
# product defect (evidence 2), and rev 2's all-cases gate then refused to
# run any mutation at all.
NEED="boot failed-start rtr-not-forwarded busoff-charger busoff-vehicle switch-wait-busoff round-busoff bridge-ok-veh-refused bridge-ok-veh-failed bridge-ok-diag-failed bridge-ok-rx-missed bridge-ok-rx-overrun failed-start-vehicle listen-only-switch listen-only-revert sa-c0-vehicle-port"
cases="$("$WORK/run")"
n=0
failing=""
for c in $cases; do
  n=$((n + 1))
  "$WORK/run" "$c" > "$WORK/c_$c.txt" 2>&1 || failing="$failing $c"
done
if [ "$n" -eq 0 ]; then
  echo "*** CONTROL LISTED NO CASES -- a loop over nothing is not a pass ***"
  exit 1
fi
# gate CASES FAILING -> prints the refusal and returns 1 if a NEED case is
# missing from CASES or present in FAILING.
gate() {
  local all="$1" bad="$2" need
  for need in $NEED; do
    case " $all " in
      *" $need "*) ;;
      *) echo "*** the control has no case '$need', which a mutation below needs ***"
         return 1 ;;
    esac
    case " $bad " in
      *" $need "*)
        echo "*** CONTROL FAILED on '$need', which a mutation below runs -- fix that first ***"
        [ -f "$WORK/c_$need.txt" ] && grep -h '^FAIL' "$WORK/c_$need.txt" | head
        return 1 ;;
    esac
  done
  return 0
}
# The gate's own can-fail: a needed case failing, or missing, is refused.
if gate "boot cadence failed-start" " boot" > /dev/null || \
   gate "cadence failed-start" "" > /dev/null; then
  echo "*** GATE SELF-TEST FAILED: it let a failing or missing needed case through ***"
  exit 1
fi
gate "$(echo $cases)" "$failing" || exit 1
echo "control: the cases the mutations run all PASS ($NEED); $n cases listed"
if [ -n "$failing" ]; then
  echo "  failing in the control, used by no mutation here:$failing"
fi
# The contract test's control: it builds and passes unmutated.
if ! build_contract; then
  echo "*** CONTROL test_canport_contract DID NOT BUILD -- Q-X would mean nothing ***"
  exit 1
fi
if ! "$WORK/contract" > "$WORK/c_contract.txt" 2>&1; then
  echo "*** CONTROL FAILED on test_canport_contract, which Q-X run -- fix that first ***"
  grep -h '^FAIL' "$WORK/c_contract.txt" | head
  exit 1
fi
echo "control: test_canport_contract PASSES"

# $1 label, $2 file (relative to the work tree), $3 sed expr, $4 case of
# test_l2_bridge, or @contract for test_canport_contract, $5 expected
# failure text
mutate() {
  local label="$1" file="$2" expr="$3" case_name="$4" want="$5"
  echo
  echo "=== $label ==="
  if [ ! -f "PRISTINE/$file" ]; then
    echo "*** no such file '$file' -- the mutation names nothing; meaningless"
    rc=1
    return
  fi
  cp "PRISTINE/$file" "$file"
  sed -i "$expr" "$file"
  if cmp -s "PRISTINE/$file" "$file"; then
    echo "*** MUTATION DID NOT APPLY (file unchanged) -- meaningless"
    rc=1
    return
  fi
  local bld=build cmd=("$WORK/run" "$case_name")
  if [ "$case_name" = "@contract" ]; then
    bld=build_contract
    cmd=("$WORK/contract")
  fi
  if ! "$bld"; then
    echo "*** the mutated tree did not build -- meaningless, not caught"
    rc=1
    cp "PRISTINE/$file" "$file"
    return
  fi
  if "${cmd[@]}" > "$WORK/out.txt" 2>&1; then
    echo "*** case '$case_name' STILL PASSED. Not constrained. ***"
    rc=1
  else
    echo "caught it:"
    grep '^FAIL' "$WORK/out.txt" | sed 's/^/    /' | head -3
    if grep '^FAIL' "$WORK/out.txt" | grep -qF "$want"; then
      echo "    (and on the expected check)"
    else
      echo "*** failed, but not on the expected check -- incidental ***"
      rc=1
    fi
  fi
  cp "PRISTINE/$file" "$file"
}

# A check whose premise does not hold is not judged (test_l2_bridge's
# notJudged(), the charge-interposer reviewer, 2026-12-05): the case exits
# 3 with a "NOT JUDGED" line and no "all checks OK", so it is never PASS.
# mutate_nj shows that path works: the mutant takes the premise away, and
# the case must exit 3, print a NOT JUDGED line with the expected text, and
# print no FAIL line. Same arguments as mutate, test_l2_bridge cases only.
mutate_nj() {
  local label="$1" file="$2" expr="$3" case_name="$4" want="$5" got
  echo
  echo "=== $label ==="
  if [ ! -f "PRISTINE/$file" ]; then
    echo "*** no such file '$file' -- the mutation names nothing; meaningless"
    rc=1
    return
  fi
  cp "PRISTINE/$file" "$file"
  sed -i "$expr" "$file"
  if cmp -s "PRISTINE/$file" "$file"; then
    echo "*** MUTATION DID NOT APPLY (file unchanged) -- meaningless"
    rc=1
    return
  fi
  if ! build; then
    echo "*** the mutated tree did not build -- meaningless, not caught"
    rc=1
    cp "PRISTINE/$file" "$file"
    return
  fi
  "$WORK/run" "$case_name" > "$WORK/out.txt" 2>&1
  got=$?
  grep -E '^(FAIL|NOT JUDGED)' "$WORK/out.txt" | sed 's/^/    /' | head -3
  if [ "$got" -ne 3 ]; then
    echo "*** case '$case_name' exited $got, not 3 (not judged) ***"
    rc=1
  elif grep -q '^FAIL' "$WORK/out.txt" || grep -q 'all checks OK' "$WORK/out.txt"; then
    echo "*** exit 3, but with a FAIL or an 'all checks OK' line ***"
    rc=1
  elif grep '^NOT JUDGED' "$WORK/out.txt" | grep -qF "$want"; then
    echo "not judged, on the expected check"
  else
    echo "*** exit 3, but not on the expected check ***"
    rc=1
  fi
  cp "PRISTINE/$file" "$file"
}

# A: THE regression this coverage assertion exists for. With the INT pin
# unmodelled the driver's drain loop never runs, the receive path never
# executes, and before the assertion existed everything stayed green.
# Since the charger port's adoption (2026-12-02) INT is the MCP2515 fake's
# own (gpio_get_level() of the board's INT pin, mcp_fake_idf.c, held by the
# fake's own tests), and this folder's pin model is gone. What the
# assertion still guards is a harness whose charger frames never reach the
# chip: the mutant makes chip_view.h's delivery do nothing. (A port given
# another INT pin was tried first and still read the buffers: the port
# reads the status whenever INT reads low, and an undriven pad reads low.)
mutate "A: the harness's charger frames never reach the chip" \
  chip_view.h \
  's|  void deliverFrame(const CanFrame\& f) { mcp_fake_deliver(\&f); }|  void deliverFrame(const CanFrame\& f) { (void)f; }|' \
  boot \
  'the MCP2515 receive path actually ran'

# B (INT ignoring the CANINTE enable mask) MOVED, 2026-10-09, to
# rx_hook_mutations.sh as O. It is a datasheet behaviour of the chip model
# (p51 s7.0), asserted directly in test_mcp2515_fake ("a pending flag with
# CANINTE clear does NOT assert INT"), whose comment says no L2 assertion
# can see it: it only changes how long the drain loop spins. Run here
# against the cadence case it "survived" from 2026-10-07 -- aimed at the
# wrong test, not a gap. There it is caught on its own check.
# (rx_hook_mutations.sh retired 2026-12-02 with this folder's chip model:
# the chip's datasheet behaviours are the shared MCP2515 fake's, held by
# its own tests and mutate.py, shared/mcp2515_port/test.)

# C RETIRED 2026-10-16: "a board that did not start sends all four
# diagnostic frames" is now what the spec requires. Since 2026-10-13 (8.2's
# B-7d row, d8c9e87d058abd52) such a board sends ONE power-up round of all
# four and then stays listen-only, and failed-start checks exactly that.
# C's pattern stopped applying when main.cpp changed for it, which the
# 2026-10-16 run reported as "MUTATION DID NOT APPLY".

# D, E (2026-10-09): spec 2's RTR exception, one driver at a time. Each
# port forwards remote frames; rtr-not-forwarded must fail on that
# direction's own check.
# D's site moved at port step 2b: the vehicle port is twai_port, which drops
# RTR frames when the interposer's setup asks it to (spec 2.4).
mutate "D: the vehicle port (TWAI) forwards RTR frames" \
  fw/vehicle_port.cpp \
  's|  c.drop_rtr = true;|  c.drop_rtr = false;|' \
  rtr-not-forwarded \
  'vehicle->charger: no RTR forwarded'

# E's site moved with the charger port's adoption (2026-12-02): the
# charger port is mcp2515_port, which drops RTR frames when the
# interposer's setup asks it to (charger_port.h, spec 2.4).
mutate "E: the charger port (MCP2515) forwards RTR frames" \
  fw/charger_port.h \
  's|  c.drop_rtr = true;|  c.drop_rtr = false;|' \
  rtr-not-forwarded \
  'charger->vehicle: no RTR forwarded'

# F, G, H (2026-10-09): spec 2 B-7c / 8.2 bus-off through main.cpp.
mutate "F: a charger-side bus-off is left out of bridge_ok" \
  fw/main.cpp \
  's|  const uint32_t boe = vehicle.busOffEvents() + charger.busOffEvents();|  const uint32_t boe = vehicle.busOffEvents();|' \
  busoff-charger \
  'first status frame after the bus-off reports'

# G RETIRED 2026-12-05 (item C): it took the vehicle side's bus-off out of
# bridge_ok and was caught on "the first status frame after recovery". Since
# spec 2 B-7c of 2026-12-04 (user) the vehicle side never recovers, so no
# status frame reaches the vehicle after its bus-off.

# H, inverted 2026-12-05 (item C; the charge-interposer reviewer's "can-fail
# with automatic recovery"): spec 2 B-7c and 2.4's "bus-off recovery never".
# Until then H took the automatic recovery away. The interposer's setup
# chooses the recovery (twai_port T2); with automatic recovery the port
# recovers the controller, and twai_port T21 does not apply, so a switch
# whose wait ends bus-off falls back and reinstalls it. Each of the four
# cases that judge "stays bus-off" must catch it.
mutate "H: the vehicle port recovers from bus-off automatically (busoff-vehicle)" \
  fw/vehicle_port.cpp \
  's|  c.recovery = TWAI_PORT_RECOVERY_NEVER;|  c.recovery = TWAI_PORT_RECOVERY_AUTO;|' \
  busoff-vehicle \
  'the vehicle-side controller stays bus-off'

mutate "H2: the vehicle port recovers from bus-off automatically (switch-wait-busoff)" \
  fw/vehicle_port.cpp \
  's|  c.recovery = TWAI_PORT_RECOVERY_NEVER;|  c.recovery = TWAI_PORT_RECOVERY_AUTO;|' \
  switch-wait-busoff \
  'does not fall back'

mutate "H3: the vehicle port recovers from bus-off automatically (round-busoff)" \
  fw/vehicle_port.cpp \
  's|  c.recovery = TWAI_PORT_RECOVERY_NEVER;|  c.recovery = TWAI_PORT_RECOVERY_AUTO;|' \
  round-busoff \
  'stays bus-off after the power-up round'

mutate "H4: the vehicle port recovers from bus-off automatically (contract)" \
  fw/vehicle_port.cpp \
  's|  c.recovery = TWAI_PORT_RECOVERY_NEVER;|  c.recovery = TWAI_PORT_RECOVERY_AUTO;|' \
  @contract \
  'the vehicle port does not recover from bus-off'

# SW, SW2 (2026-12-05, item C): spec 2 B-7c, "the board requests no mode
# switch of the vehicle port while it is bus-off". The bridge's switch rule
# (vehicle_mode.h) asks for a switch whatever the bus-off level.
mutate "SW: a switch is asked for while the vehicle port is bus-off (busoff-vehicle)" \
  fw/vehicle_mode.h \
  's|^  return !bus_off;$|  return true;|' \
  busoff-vehicle \
  'requests no mode switch'

mutate "SW2: a switch is asked for while the vehicle port is bus-off (round-busoff)" \
  fw/vehicle_mode.h \
  's|^  return !bus_off;$|  return true;|' \
  round-busoff \
  'requests no mode switch'

# TF, TF2 (2026-12-05, item C; the charge-interposer reviewer's note (3) of
# 2026-12-04): spec 8.2 as changed 2026-12-04, a frame the vehicle-side
# controller reports failed (twai_port T7 tx_failed) clears bridge_ok,
# bridged or the board's own. bridge_health.h's tx_failed input removed.
mutate "TF: the vehicle port's tx_failed is left out of bridge_ok (own frames)" \
  fw/bridge_health.h \
  's|^           veh_tx_failed == prev_veh_tx_failed_;$|           true;|' \
  bridge-ok-diag-failed \
  "first status frame after the board's own frame was reported failed"

mutate "TF2: the vehicle port's tx_failed is left out of bridge_ok (bridged frames)" \
  fw/bridge_health.h \
  's|^           veh_tx_failed == prev_veh_tx_failed_;$|           true;|' \
  bridge-ok-veh-failed \
  'accepted and then failed toward the vehicle clears it'

# BO-BO3 (2026-12-05, item C; the charge-interposer reviewer's answer (b)
# to Q1): spec 2 B-7c, "bridge_ok is clear while a controller is bus-off",
# judged on every 0x7F4 the board hands the vehicle driver while that side
# is bus-off. main.cpp's bus-off input to bridge_ok reads the charger port
# only, so the flag stays set while the vehicle side is bus-off.
mutate "BO: bridge_ok kept set while the vehicle port is bus-off (busoff-vehicle)" \
  fw/main.cpp \
  's#vehicle.busOff() || charger.busOff())#charger.busOff())#' \
  busoff-vehicle \
  'bridge_ok is clear while a controller is bus-off'

mutate "BO2: bridge_ok kept set while the vehicle port is bus-off (switch-wait-busoff)" \
  fw/main.cpp \
  's#vehicle.busOff() || charger.busOff())#charger.busOff())#' \
  switch-wait-busoff \
  'bridge_ok is clear while a controller is bus-off'

mutate "BO3: bridge_ok kept set while the vehicle port is bus-off (round-busoff)" \
  fw/main.cpp \
  's#vehicle.busOff() || charger.busOff())#charger.busOff())#' \
  round-busoff \
  'bridge_ok is clear while a controller is bus-off'

# NJ (2026-12-05, same ruling): with no 0x7F4 handed over while bus-off,
# the check is not judged and the case is not PASS. The board sends no
# status frame while the vehicle port is bus-off (allowed by the spec), so
# the premise is gone.
mutate_nj "NJ: no status frame handed over while the vehicle port is bus-off" \
  fw/main.cpp \
  's#^  const bool quiet = vehicleListenOnly();$#  const bool quiet = vehicleListenOnly() || vehicle.busOff();#' \
  busoff-vehicle \
  "bridge_ok of the 0x7F4s handed to the vehicle driver while it was bus-off"

# mutate_nj's own can-fail: BO's mutant makes the case FAIL (exit 1), which
# is not "not judged", so mutate_nj must mark it.
rc_kept=$rc
rc=0
mutate_nj "NJ self-test: a case that FAILs is not taken as not judged" \
  fw/main.cpp \
  's#vehicle.busOff() || charger.busOff())#charger.busOff())#' \
  busoff-vehicle \
  "bridge_ok of the 0x7F4s handed to the vehicle driver while it was bus-off" \
  > /dev/null
if [ "$rc" -eq 0 ]; then
  echo "*** mutate_nj SELF-TEST FAILED: it took a FAILing case as not judged ***"
  rc_kept=1
else
  echo "mutate_nj self-test: a FAILing case is not taken as not judged"
fi
rc=$rc_kept

# I (2026-10-09): spec 2.1 B-7d, a half-open bridge -- the board bridges
# when EITHER controller started. Expected check changed 2026-10-16: since
# 2026-10-13 a board that did not start is listen-only on the vehicle side
# after its power-up round, and its charger controller never left
# configuration mode, so a half-open bridge puts nothing on either wire and
# failed-start's two "nothing" checks cannot see it (on 2026-10-09 the
# vehicle-side one did). It is caught on bridge_ok, which `healthy` drives:
# the board would report a bridge it is not running.
mutate "I: a half-open bridge runs when only one controller started" \
  fw/main.cpp \
  's|  healthy = v_ok \&\& c_ok;|  healthy = v_ok \|\| c_ok;|' \
  failed-start \
  'bridge_ok is CLEAR on a board that is not bridging'

# J, K, L (2026-10-16, coverage gap 1): spec 8.2's other bridge_ok inputs.
# J removes the refused bridged send; K and L each drop one of the two TWAI
# receive-loss counters (both count: spec 461cf456998e419d). The accepted-
# then-failed route has no mutation: it FAILS unmutated (bridge-ok-veh-
# failed, a finding against the baseline, reported to the reviewer).
mutate "J: a bridged frame refused toward the vehicle is left out of bridge_ok" \
  fw/main.cpp \
  's|      if (e.port == TO_VEHICLE \&\& !mirror) veh_bridge_fail++;|      ;|' \
  bridge-ok-veh-refused \
  'refused toward the vehicle clears it'

# K and L's site moved at port step 2b: the board's RX-loss count is the
# vehicle port's rx_lost (twai_port T7) as port_view reads it, and each
# mutation takes one of its parts back out.
mutate "K: frames lost to the TWAI driver's full RX queue are not counted" \
  fw/port_view.h \
  's|  uint32_t rxDropped() const override { return snap_.rx_lost; }|  uint32_t rxDropped() const override { return snap_.rx_lost - snap_.rx_lost_queue_full; }|' \
  bridge-ok-rx-missed \
  "full RX queue clear it"

mutate "L: a TWAI FIFO overrun is not counted" \
  fw/port_view.h \
  's|  uint32_t rxDropped() const override { return snap_.rx_lost; }|  uint32_t rxDropped() const override { return snap_.rx_lost - snap_.rx_lost_overrun; }|' \
  bridge-ok-rx-overrun \
  'FIFO overrun clears it'

# M RETIRED 2026-12-05 (item C), with its case rx-lost-at-recovery: spec
# 2.4's D3 of 2026-11-08 counted frames lost at the restart after automatic
# bus-off recovery; since spec 2 B-7c of 2026-12-04 the vehicle port never
# recovers, so there is no such restart.

# N (port step 2b; the charge-interposer reviewer's ruling (c),
# 2026-11-08): I's half-open bridge against failed-start-vehicle. Before 2b
# it SURVIVED there (2026-10-09: no wire showed it, and the attempt was
# refused before twai_transmit, so the attempt count stayed zero). The case
# now also judges the vehicle port's tx_refused, which counts that refusal.
mutate "N: a half-open bridge, judged with the vehicle controller down" \
  fw/main.cpp \
  's|  healthy = v_ok \&\& c_ok;|  healthy = v_ok \|\| c_ok;|' \
  failed-start-vehicle \
  'no send refused by the vehicle port'

# O, P (port step 2b, the same ruling): the board tries to send toward the
# vehicle while the port is listen-only -- O a forwarded charger frame (the
# listen-only gate of dispatch() removed), P its own status frames (the
# quiet gate removed). twai_port refuses both, so each case's "no transmit
# attempted" must see it.
mutate "O: frames toward the vehicle are sent in listen-only" \
  fw/main.cpp \
  's|    if (e.port == TO_VEHICLE \&\& vehicleListenOnly()) {|    if (false) {|' \
  listen-only-switch \
  'no transmit was attempted while the controller was listen-only'

mutate "P: the status frames are sent in listen-only" \
  fw/main.cpp \
  's|  const bool quiet = vehicleListenOnly();|  const bool quiet = false;|' \
  listen-only-revert \
  'no transmit attempted'

# KS1-KS3 (tester, 2026-12-02; the charge-interposer reviewer's order for the
# bridge's kept-driver switch, item 3): test_l2_bridge reads the vehicle
# CONTROLLER's mode (twai_fake_hw_mode()), not the driver's install mode,
# which with twai_port T14 stays normal. Each mutant is one the old reading
# passed: KS1 never leaves normal, so the old power-up measure and every
# "listen-only" read the same either way; KS2 never comes back to normal,
# which the old "normal" reads passed; KS3 hands frames to twai_transmit()
# with the controller listen-only, which the old count (calls while the
# DRIVER is listen-only) could not see, and the port's tx_refused does not
# see either, since the call goes past the port.
mutate "KS1: the vehicle port never switches (power-up switch timed from the controller)" \
  fw/main.cpp \
  's|^  esp_err_t err = twai_port_set_mode(mode);$|  esp_err_t err = ESP_OK;|' \
  listen-only-boot \
  'the wait ends EARLY'

mutate "KS2: the vehicle port never comes back to normal" \
  fw/main.cpp \
  's|^  esp_err_t err = twai_port_set_mode(mode);$|  esp_err_t err = twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY);|' \
  listen-only-switch \
  'switches the port to normal'

mutate "KS3: a vehicle-bound frame goes to twai_transmit with the controller listen-only" \
  fw/main.cpp \
  's|^    if (e.port == TO_VEHICLE \&\& vehicleListenOnly()) {$|&\n      { twai_message_t m = {}; m.identifier = e.id; m.extd = e.ext; m.data_length_code = e.len; memcpy(m.data, e.data, e.len); twai_transmit(\&m, 0); }|' \
  listen-only-switch \
  'no transmit was attempted while the controller was listen-only'

# FB (tester, 2026-12-02; the charge-interposer reviewer's yes to the
# fallback case): spec 2.4's "the RX overflow count (8.2) includes received
# frames that a switch's fallback teardown (twai_port T14) discards". The
# frames a fallback discards are left out of main.cpp's overflow sum.
mutate "FB: a switch fallback's RX discards left out of the RX overflow count" \
  fw/main.cpp \
  's|^                       + veh_rx_fallback_lost;$|                       + 0;|' \
  fallback-rx-overflow \
  "fallback teardown discards are counted as RX overflow"

# Q-X (tester, 2026-11-09; the charge-interposer reviewer's ruling on the
# 2b fit): spec 2.4's counter mapping, port_view.h's lines, each against
# test_canport_contract's vehicle half (the PortView through CanPort&).
# Q, R and S take K, L and M's edits there; T-X are the other lines. Since
# the charger port's adoption (2026-12-02) each counter reads the service
# pass's snapshot, snap_, not a fresh status(): the same lines, refitted.
mutate "Q: rxDropped() leaves out the full receive queue (contract)" \
  fw/port_view.h \
  's|  uint32_t rxDropped() const override { return snap_.rx_lost; }|  uint32_t rxDropped() const override { return snap_.rx_lost - snap_.rx_lost_queue_full; }|' \
  @contract \
  'frames lost to the full receive queue raise rxDropped()'

mutate "R: rxDropped() leaves out the FIFO overrun (contract)" \
  fw/port_view.h \
  's|  uint32_t rxDropped() const override { return snap_.rx_lost; }|  uint32_t rxDropped() const override { return snap_.rx_lost - snap_.rx_lost_overrun; }|' \
  @contract \
  'frames lost to a FIFO overrun raise rxDropped()'

# S RETIRED 2026-12-05 (item C), as M: no restart after recovery exists.

mutate "T: txDropped() leaves out the sends refused for another reason (D2)" \
  fw/port_view.h \
  's|    return snap_.tx_dropped + snap_.tx_refused;|    return snap_.tx_dropped;|' \
  @contract \
  'refused with the port down raises txDropped()'

mutate "U: txDropped() leaves out the sends refused for a full queue (D2)" \
  fw/port_view.h \
  's|    return snap_.tx_dropped + snap_.tx_refused;|    return snap_.tx_refused;|' \
  @contract \
  'refused for a full queue raises txDropped()'

mutate "V: busErrors() is not the driver's count (D1)" \
  fw/port_view.h \
  's|  uint32_t busErrors() const override { return snap_.bus_errors; }|  uint32_t busErrors() const override { return snap_.bus_off_entries; }|' \
  @contract \
  'busErrors() rises by one per bus error'

# W and X moved 2026-12-05 (item C) from the contract's vehicle half, whose
# controller no longer recovers (spec 2 B-7c), to busoff-charger, where the
# charger-side controller recovers by itself: port_view.h's two lines serve
# both ports. W's stuck level keeps bridge_ok clear after the recovery; X's
# level in place of the count is back to 0 long before the next status
# frame, so the bus-off no longer clears it.
mutate "W: busOff() is not the level (it stays set once an episode was seen)" \
  fw/port_view.h \
  's|  bool busOff() const override { return snap_.bus_off; }|  bool busOff() const override { return snap_.bus_off_entries > 0; }|' \
  busoff-charger \
  'a later one reports it SET again'

mutate "X: busOffEvents() is the level, not the count of episodes" \
  fw/port_view.h \
  's|  uint32_t busOffEvents() const override { return snap_.bus_off_entries; }|  uint32_t busOffEvents() const override { return snap_.bus_off ? 1u : 0u; }|' \
  busoff-charger \
  'first status frame after the bus-off reports'

# RG1-RG2 (tester, 2026-12-02; the charge-interposer reviewer's Q1 on spec
# 12 "2.4, 9.1"): spec 2.4, each port registered with can_port, its backend
# the shared component's. Each mutant leaves the port's setup reporting
# success but registers nothing, against test_canport_contract's
# registration line, which reads can_port itself (can_port_registered,
# can_port_name).
mutate "RG1: the charger port is not registered with can_port" \
  fw/charger_port.h \
  's|      can_port_register(CHARGER_PORT, &mcp2515_port_ops, nullptr) == ESP_OK;|      true;  /* RG1 */|' \
  @contract \
  "registration: can_port's backend for the charger port is mcp2515_port"

mutate "RG2: the vehicle port is not registered with can_port" \
  fw/vehicle_port.cpp \
  's|  return can_port_register(VEHICLE_PORT, &twai_port_ops, nullptr) == ESP_OK;|  return true;  /* RG2 */|' \
  @contract \
  "registration: can_port's backend for the vehicle port is twai_port"

# Spec 2, "The charger's frames count only from the charger port" (user,
# 2026-11-12; tracker G; tester, 2026-11-13): main.cpp's dispatch by port.
mutate "Y: vehicle-port SA 0xC0 frames go to the core's charger handler instead" \
  fw/main.cpp \
  's|^    core->onVehicleFrame(f.id, f.ext, f.data, f.len, t_ms, out);$|    if (f.ext \&\& (f.id \& 0xFF) == 0xC0) { core->onChargerFrame(f.id, f.ext, f.data, f.len, t_ms, out); applyVehicleMode(t_ms); } else core->onVehicleFrame(f.id, f.ext, f.data, f.len, t_ms, out);|' \
  sa-c0-vehicle-port \
  'SA 0xC0 [mode]'

mutate "Z: vehicle-port SA 0xC0 frames also read as charger frames, forwarded as before" \
  fw/main.cpp \
  's|^    core->onVehicleFrame(f.id, f.ext, f.data, f.len, t_ms, out);$|&\n    if (f.ext \&\& (f.id \& 0xFF) == 0xC0) { EmitList x; core->onChargerFrame(f.id, f.ext, f.data, f.len, t_ms, x); }|' \
  sa-c0-vehicle-port \
  'SA 0xC0 [arm]'

# Diag schema 5 (spec 8.2, user 2026-11-23; tester, 2026-11-24): every
# case ends on the packer's misfit count being 0, and the fields case reads
# the reserved bytes as 0.
mutate "S5a: one misfit counted on every diag report" \
  fw/main.cpp \
  's|^  diag_misfits += (uint32_t)core->diagFrames(|  diag_misfits += 1u + (uint32_t)core->diagFrames(|' \
  cadence \
  'misfit count is 0'

mutate "S5b: 0x7F4 B1 carries the retired firmware version 9 again" \
  fw/machine.cpp \
  's|intp_dbc_FIT_CONST(s, INTP_Status, intp_reserved_b1, 0);|intp_dbc_FIT_CONST(s, INTP_Status, intp_reserved_b1, 9);|' \
  fields \
  '0x7F4 byte 1 reserved'

mutate "S5c: 0x7F7 B4-B5 carry the retired firmware version 9 again" \
  fw/machine.cpp \
  's|intp_dbc_FIT_CONST(b, INTP_Build, intp_reserved16, 0);|intp_dbc_FIT_CONST(b, INTP_Build, intp_reserved16, 9);|' \
  fields \
  '0x7F7 bytes 4-5 reserved'

echo
if [ "$rc" -eq 0 ]; then
  echo "ALL MUTATIONS CAUGHT, each on its own check."
else
  echo "SOMETHING IS NOT COVERED -- see the markers above."
fi
exit "$rc"
