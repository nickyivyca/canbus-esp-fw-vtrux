#!/usr/bin/env bash
# Mutation check for spec 2's same-identifier hold, as test_l2_bridge's
# sameid-* cases judge it (tester, 2026-10-09; rev 2, 2026-12-02, the
# charger port's adoption).
#
# Spec 2's same-identifier hold has two halves: one buffer per identifier
# (with order kept), and "nothing behind it is loaded" while a frame is
# held. Each mutation below puts the port back to one way of breaking a
# half, and the cases must fail on that half's own check.
#
# REV 2: SINCE THE ADOPTION THE HOLD IS shared/mcp2515_port's (M7), and the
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
# Run:  bash charge-interposer/harness_checks/hold_mutations.sh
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
scratch_run hold-mutations || exit 2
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

# A: the held head is moved to the ring's tail and the frame behind it is
# tried -- the skip-ahead spec 2 forbids ("nothing behind it is loaded").
# The hold itself stays: the new head is held in turn if its identifier
# is in a buffer, so the chip still never holds one identifier twice, and
# only the order can show it (the hold's test is respaced, so the pattern
# vanishes).
mutate "A: a held frame is requeued and the frame behind it is loaded" \
  's|^        if (id_held(head->m.identifier, head->m.extd != 0))$|        if (id_held(head->m.identifier, head->m.extd != 0) \&\& s_tx.used > 1) { slot_t h_; ring_pop(\&s_tx, \&h_); ring_push(\&s_tx, \&h_.m, h_.t_ms); head = ring_peek(\&s_tx); }\n        if (id_held(head->m.identifier, head->m.extd != 0) )|' \
  '        if (id_held(head->m.identifier, head->m.extd != 0))' \
  'in the order they arrived'

# B: no hold at all -- two buffers may hold one identifier.
mutate "B: the hold is removed" \
  's|^        if (id_held(head->m.identifier, head->m.extd != 0))$|        if (0)|' \
  '        if (id_held(head->m.identifier, head->m.extd != 0))' \
  'never holds two frames of one identifier'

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
