#!/usr/bin/env bash
# Can-fail control for the spec 2 receive-order cases (tester, 2026-10-09;
# re-aimed 2026-10-18).
#
# rx-rollover-order, rx-rollover-refill and rx-rollover-midread all PASS
# since E4 (be4c921, the rollover fix). A pass only means something if the
# same case FAILS on a driver with the defect. Rev 1 built the driver file
# from a commit before the fix (9021d5e); by 2026-10-18 that file no longer
# compiled against the current header (the chain runner's first harness
# run), so rev 2 puts the defect back into the CURRENT driver instead, one
# source edit per mutant, each confirmed to apply exactly once:
#   N2  one buffer per pass, RXB0 first -- after taking RXB0 the status is
#       forced to 0, so RXB1 waits for the next pass, where RXB0 (refilled)
#       is taken first again: the pre-fix behaviour, E3's A,C,B.
#       rx-rollover-order and rx-rollover-midread must FAIL on their order
#       check with their setup met.
#   N1  the immediate re-read removed -- RXB1 is taken in the same pass
#       only if it was flagged before the RXB0 read. rx-rollover-midread
#       (B rolls in DURING that read) must FAIL on its order check.
#   rx-rollover-refill is reported, not judged, under both.
# And first, as the positive half, the same build with the unmutated
# driver must pass all three -- so the difference is the edit alone.
#
# REV 3 (tester, 2026-12-02, the charger port's adoption): the receive
# path is shared/mcp2515_port's (M11), so the mutants are made in a copy of
# the pinned shared checkout's twai_port, can_port and mcp2515_port, which
# l2_build.sh builds from when TWAI_FAKE_DIR names the copy's fake; the
# pinned checkout is never written. The re-read is mcp2515_port.c's status
# read right after the RXB0 read. Until rev 3 it was the interposer's own
# port_mcp2515.cpp's.
#
# Run:  bash charge-interposer/harness_checks/rx_order_prefix_control.sh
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
if [ -n "${TWAI_FAKE_DIR:-}" ]; then
  echo "TWAI_FAKE_DIR is set: this control makes its own copy of the pinned" \
       "checkout and refuses another" >&2
  exit 2
fi
HB="$(cd "$CODE/fw_harness/host_bridge" && pwd)"
SRC="$(cd "$CODE/firmware/main" && pwd)"
# The fixture stays in SeaDrive (beside this script before the move): the
# runner's L3_STIMULUS if set, else under REVERSE_IT_DIR.
L3_STIMULUS="${L3_STIMULUS:-${REVERSE_IT_DIR:?REVERSE_IT_DIR is not set -- the SeaDrive reverse-it root}/projects/vtrux/notes/artifacts/interposer-firmware/l3_stimulus.txt}"
export L3_STIMULUS
# The work folder is this run's own under the tree's scratch/, never the
# system temp folder, removed when the script exits (scratch_run.sh).
. "$CODE/scratch_run.sh" || exit 2
# The shared folders, as host_bridge/run.sh finds them (port step 2b).
. "$HB/l2_build.sh"
hb_shared || exit 2
scratch_run rx-order-prefix-control || exit 2
WORK="$SCRATCH_RUN"
# The copy of the pinned shared components, writable (a pinned checkout
# may be read-only); the port file is mutated there.
PIN_SHARED="$(cd "$HB_MP/.." && pwd)"
mkdir -p "$WORK/shared"
for c in twai_port can_port mcp2515_port; do
  cp -R "$PIN_SHARED/$c" "$WORK/shared/$c" || exit 2
done
chmod -R u+w "$WORK/shared"
export TWAI_FAKE_DIR="$WORK/shared/twai_port/test"
ORIG_C="$HB_MP/mcp2515_port.c"
PORT_C="$WORK/shared/mcp2515_port/mcp2515_port.c"
cd "$WORK" || exit 2

# test_l2_bridge as run.sh builds it (l2_build.sh), on the copy.
build() {
  rm -f "$WORK/run"
  if ! bash "$HB/l2_build.sh" "$WORK/run" "$HB" "$SRC" \
       > "$WORK/build.txt" 2>&1; then
    head -5 "$WORK/build.txt"
    return 1
  fi
  [ -x "$WORK/run" ]
}

rc=0
echo "=== POSITIVE: the current driver, unmutated ==="
if ! build; then echo "*** current tree did not build"; exit 1; fi
for c in rx-rollover-order rx-rollover-refill rx-rollover-midread; do
  if "$WORK/run" "$c" > "$WORK/pos_$c.txt" 2>&1; then
    echo "  $c PASS"
  else
    echo "*** $c FAILS on the current driver -- the control below means nothing"
    grep '^FAIL' "$WORK/pos_$c.txt" | head -3; rc=1
  fi
done

# $1 case, $2 setup-check text that must be ok, $3 order text that must FAIL
expect_order_fail() {
  local c="$1" setup="$2" ord="$3"
  "$WORK/run" "$c" > "$WORK/neg_$c.txt" 2>&1
  local st=$?
  grep '^  --  rep' "$WORK/neg_$c.txt" | head -2 | sed 's/^/    /'
  if [ "$st" -eq 0 ]; then
    echo "*** $c PASSED on the mutant -- the case cannot see the defect"; rc=1; return
  fi
  if [ -n "$setup" ] && grep '^FAIL' "$WORK/neg_$c.txt" | grep -qF "$setup"; then
    echo "*** $c failed on its SETUP, not its order -- the window never opened"; rc=1; return
  fi
  if grep '^FAIL' "$WORK/neg_$c.txt" | grep -qF "$ord"; then
    echo "  $c FAILS on the mutant, on its order check ($(grep -c '^FAIL' "$WORK/neg_$c.txt") FAIL lines)"
  else
    echo "*** $c failed, but not on the order check -- incidental"; rc=1
  fi
}
REREAD='            st = read_status();'

# $1 label, $2 sed expression; the re-read line must be in the port once
mutant() {
  echo
  echo "=== NEGATIVE $1 ==="
  cp "$ORIG_C" "$PORT_C"
  local n
  n=$(grep -cxF "$REREAD" "$ORIG_C")
  if [ "$n" -ne 1 ]; then
    echo "*** the re-read line is in the port $n time(s), not once -- re-aim this control"
    rc=1; return 1
  fi
  sed -i "$2" "$PORT_C"
  if cmp -s "$ORIG_C" "$PORT_C" || grep -qxF "$REREAD" "$PORT_C"; then
    echo "*** the mutation did not apply -- meaningless"; rc=1; return 1
  fi
  if ! build; then echo "*** the mutated driver did not build -- meaningless"; rc=1; return 1; fi
  return 0
}

refill_report() {
  "$WORK/run" rx-rollover-refill > "$WORK/neg_refill.txt" 2>&1
  echo "  rx-rollover-refill (reported only): exit $?," \
       "$(grep -c '^FAIL' "$WORK/neg_refill.txt") FAIL lines"
}

if mutant "N2: one buffer per pass, RXB0 first (the pre-fix form)" \
     's#^            st = read_status();$#            st = 0;#'; then
  expect_order_fail rx-rollover-order "setup held" "per spec 2"
  expect_order_fail rx-rollover-midread "the interleaving happened" "per spec 2"
  refill_report
fi
if mutant "N1: the immediate re-read removed" \
     '\#^            st = read_status();$#d'; then
  expect_order_fail rx-rollover-midread "the interleaving happened" "per spec 2"
  "$WORK/run" rx-rollover-order > "$WORK/neg_n1_order.txt" 2>&1
  echo "  rx-rollover-order (reported only; both flags were set before the read): exit $?"
  refill_report
fi

echo
if [ "$rc" -eq 0 ]; then
  echo "CONTROL HOLDS: the current driver passes all three; N2 fails order and midread, N1 fails midread, each on its order check."
else
  echo "CONTROL DOES NOT HOLD -- see the markers above."
fi
exit "$rc"
