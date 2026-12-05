#!/usr/bin/env bash
# Build and run every host C++ unit test in this folder.
#
# These are the pieces of the firmware that are pure enough to compile on a
# PC without faking a peripheral. The bridge loop itself needs the fake
# ports of spec 9.1 L2 and lives in ../fw_harness/host_bridge/, not here.
#
# One test, test_vehicle_port, compiles ../firmware/main/vehicle_port.cpp
# against the shared twai_port and can_port headers at the tag
# ../firmware/shared_pins.json pins, from that tag's read-only checkout
# beside this worktree (../../../shared-<tag>/, AGENTS.md "Worktrees and
# branches"), with twai_port's own host stand-ins for the ESP-IDF headers
# (shared/twai_port/unit/mock/). A missing checkout fails that test and
# prints the command that creates it.
#
# On Windows run under WSL:
#   wsl bash "/mnt/c/.../charge-interposer/host_unit/run.sh"
#
# The binaries are built in this run's own folder under the tree's scratch/,
# never the system temp folder, removed when the script exits
# (charge-interposer/scratch_run.sh; tester, 2026-11-02).
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
SRC="$HERE/../firmware/main"
PINS="$HERE/../firmware/shared_pins.json"
. "$HERE/../scratch_run.sh" || exit 2
scratch_run host-unit || exit 2

# The tag shared_pins.json pins for one shared component.
pin_tag() {
  sed -n "/\"shared\/$1\"/,/}/s/.*\"tag\": *\"\([^\"]*\)\".*/\1/p" "$PINS"
}

# The extra compile inputs of a test that needs them, in EXTRA.
extra_inputs() {
  EXTRA=()
  case "$1" in
    test_vehicle_port)
      local tp cp sh_tp sh_cp
      tp="$(pin_tag twai_port)"
      cp="$(pin_tag can_port)"
      sh_tp="$HERE/../../../shared-$tp/shared"
      sh_cp="$HERE/../../../shared-$cp/shared"
      if [ -z "$tp" ] || [ -z "$cp" ] ||
         [ ! -d "$sh_tp/twai_port" ] || [ ! -d "$sh_cp/can_port" ]; then
        echo "$1: no checkout of the pinned shared tags (twai_port '$tp'," \
             "can_port '$cp'); create it from the anchor:" \
             "git -C ../anchor worktree add --detach ../shared-$tp $tp"
        return 1
      fi
      EXTRA=(-I "$sh_tp/twai_port/unit/mock" -I "$sh_tp/twai_port/include"
             -I "$sh_cp/can_port/include" "$SRC/vehicle_port.cpp")
      ;;
  esac
  return 0
}

fail=0
for t in "$HERE"/test_*.cpp; do
  name="$(basename "$t" .cpp)"
  bin="$SCRATCH_RUN/$name"
  if ! extra_inputs "$name" ||
     ! g++ -std=c++11 -O2 -Wall -Wextra -I "$SRC" ${EXTRA[@]+"${EXTRA[@]}"} \
       -o "$bin" "$t"; then
    echo "$name DID NOT BUILD"
    fail=1
    continue
  fi
  if "$bin"; then :; else fail=1; fi
  rm -f "$bin"
done
exit $fail
