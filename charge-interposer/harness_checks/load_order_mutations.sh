#!/usr/bin/env bash
# Mutation check for spec 2's order of every frame on the charger port, as
# test_l2_bridge's sameid-* cases judge it: mcp2515_port M7's load rule
# (rev 3, 2026-12-07, the adoption of mcp2515_port 2026.12.07.3; the
# charge-interposer reviewer's M7 item 2). Until rev 3 this was
# hold_mutations.sh, the mutation check for the same-identifier hold
# (tester, 2026-10-09; rev 2, 2026-12-02), which M7 deleted (user,
# 2026-12-05).
#
# M7's rule: a buffer is requested only while every lower-numbered buffer
# is free, the highest such buffer first, so with equal TXP the chip sends
# in load order. Each mutation below breaks the rule one way, and the
# cases must fail on that way's own check:
#   A  every free buffer requested, highest first, even above a buffer
#      that waits (the errata DS80000179H item 1 request): caught on the
#      fake's count of requests above a buffer not free;
#   B  the free buffers loaded from TXB0 up: the chip sends the later
#      frames first, caught on the order.
#
# REV 2: SINCE THE ADOPTION THE ORDER IS shared/mcp2515_port's (M7), and the
# cases are test_l2_bridge's sameid-highest, -lowest, -oldest, -newest and
# -interleaved, through main.cpp and can_port (the charge-interposer
# reviewer's choice (a) for test_sameid_hold, which drove the interposer's
# own driver directly and is retired). The mutants are made in a copy of
# the pinned shared checkout's twai_port, can_port and mcp2515_port, which
# l2_build.sh builds from when TWAI_FAKE_DIR names the copy's fake; the
# pinned checkout itself is never written. Until rev 2 the mutants were of
# the interposer's own port_mcp2515.cpp, against test_sameid_hold.
#
# Same discipline as before: the pattern must be in the source first, the
# file must change, the binary is removed before every build, and a failed
# build is never a result.
#
# Run:  bash charge-interposer/harness_checks/load_order_mutations.sh
set -u

# The code is the tree this script is in. INTERPOSER_CODE is not needed;
# if it is set, it must name this same charge-interposer/.
CODE="$(cd "$(dirname "$0")/.." && pwd -P)"
if [ -n "${INTERPOSER_CODE:-}" ] && \
   [ "$(cd "$INTERPOSER_CODE" 2>/dev/null && pwd -P)" != "$CODE" ]; then
  echo "INTERPOSER_CODE=$INTERPOSER_CODE is not this tree's charge-interposer/ ($CODE)" >&2
  exit 2
fi
if [ -n "${TWAI_FAKE_DIR:-}" ]; then
  echo "TWAI_FAKE_DIR is set: this check makes its own copy of the pinned" \
       "checkout and refuses another" >&2
  exit 2
fi
HB="$(cd "$CODE/fw_harness/host_bridge" && pwd)"
SRC="$(cd "$CODE/firmware/main" && pwd)"
# The pinned folders (l2_build.sh refuses if they are not there)
. "$HB/l2_build.sh"
hb_shared || exit 2
PIN_SHARED="$(cd "$HB_MP/.." && pwd)"
# The work folder is this run's own under the tree's scratch/, never the
# system temp folder, removed when the script exits (scratch_run.sh).
. "$CODE/scratch_run.sh" || exit 2
scratch_run load-order-mutations || exit 2
WORK="$SCRATCH_RUN"
# The copy: the three components l2_build.sh takes from the fake's
# checkout, writable (a pinned checkout may be read-only).
mkdir -p "$WORK/shared"
for c in twai_port can_port mcp2515_port; do
  cp -R "$PIN_SHARED/$c" "$WORK/shared/$c" || exit 2
done
chmod -R u+w "$WORK/shared"
export TWAI_FAKE_DIR="$WORK/shared/twai_port/test"
PORT_C="$WORK/shared/mcp2515_port/mcp2515_port.c"
ORIG_C="$HB_MP/mcp2515_port.c"
CASES="sameid-highest sameid-lowest sameid-oldest sameid-newest sameid-interleaved"

# test_l2_bridge as run.sh builds it (l2_build.sh's own build), from the
# copy. -> 0 built, 1 not. The binary is removed first.
build() {
  rm -f "$WORK/run"
  if ! bash "$HB/l2_build.sh" "$WORK/run" "$HB" "$SRC" > "$WORK/build.txt" 2>&1; then
    grep -E 'error|DID NOT BUILD|refused' "$WORK/build.txt" | head -5
    return 1
  fi
  [ -x "$WORK/run" ]
}

# Every case, its output in $WORK/out.txt; 0 if all passed.
run_cases() {
  local c r=0
  : > "$WORK/out.txt"
  for c in $CASES; do
    "$WORK/run" "$c" >> "$WORK/out.txt" 2>&1 || r=1
  done
  return $r
}

rc=0
echo "=== CONTROL (the copy, unmutated) ==="
if ! build; then echo "*** CONTROL DID NOT BUILD ***"; exit 1; fi
if run_cases; then
  echo "control PASSES, $(grep -c '^  ok' "$WORK/out.txt") checks ok over: $CASES"
else
  echo "*** CONTROL FAILED ***"; grep '^FAIL' "$WORK/out.txt" | head; exit 1
fi

# $1 label, $2 sed expression, $3 string that must vanish, $4 text the
# failing check must contain
mutate() {
  local label="$1" expr="$2" gone="$3" want="$4"
  echo
  echo "=== $label ==="
  if ! grep -qF "$gone" "$ORIG_C"; then
    echo "*** PATTERN NOT IN THE SOURCE -- result meaningless"; rc=1; return
  fi
  cp "$ORIG_C" "$PORT_C"
  sed -i "$expr" "$PORT_C"
  if cmp -s "$ORIG_C" "$PORT_C" || grep -qF "$gone" "$PORT_C"; then
    echo "*** MUTATION DID NOT APPLY -- result meaningless"; rc=1
    cp "$ORIG_C" "$PORT_C"; return
  fi
  if ! build; then
    echo "*** the mutated tree did not build -- meaningless"; rc=1
    cp "$ORIG_C" "$PORT_C"; return
  fi
  if run_cases; then
    echo "*** THE CASES STILL PASSED -- not covered ***"; rc=1
  else
    grep '^FAIL' "$WORK/out.txt" | sort -u | sed 's/^/    /' | head -4
    if grep '^FAIL' "$WORK/out.txt" | grep -qF "$want"; then
      echo "    caught, on the expected check ($want)"
    else
      echo "*** failed, but not on the expected check ($want) -- incidental ***"; rc=1
    fi
  fi
  cp "$ORIG_C" "$PORT_C"
}

# A: every free buffer is requested, highest first, whether or not a
# lower-numbered buffer waits -- the request errata DS80000179H item 1
# warns of. The loop walks TXB2..TXB0 and skips only busy buffers.
mutate "A: a buffer requested above one that waits" \
  's|^    for (int n = low - 1; n >= 0; n--)$|    for (int n = 2; n >= 0; n--) if (!s_buf[n].busy)|' \
  '    for (int n = low - 1; n >= 0; n--)' \
  'no transmit request above a buffer that is not free'

# B: the free buffers below the lowest busy one are loaded from TXB0 up,
# so with equal TXP the chip sends the later frames first.
mutate "B: the free buffers loaded from TXB0 up" \
  's|^    for (int n = low - 1; n >= 0; n--)$|    for (int n = 0; n < low; n++)|' \
  '    for (int n = low - 1; n >= 0; n--)' \
  'in the order they arrived'

st=$( rc=0; mutate "SELFTEST: a stale pattern" 's/NO_SUCH_CODE_XYZ/;/' 'NO_SUCH_CODE_XYZ' 'none'; echo "rc=$rc" )
if echo "$st" | grep -q "PATTERN NOT IN THE SOURCE" && echo "$st" | grep -q "rc=1"; then
  echo
  echo "self-test: a pattern absent from the source is refused"
else
  echo "*** SELF-TEST FAILED: a stale pattern was not refused"; rc=1
fi
if [ -n "$(git -C "$PIN_SHARED" status --porcelain -- . 2>/dev/null)" ]; then
  echo "*** the pinned checkout changed -- it must never be written"; rc=1
fi

echo
if [ "$rc" -eq 0 ]; then echo "ALL MUTATIONS CAUGHT."; else echo "SOMETHING IS NOT COVERED."; fi
exit "$rc"
