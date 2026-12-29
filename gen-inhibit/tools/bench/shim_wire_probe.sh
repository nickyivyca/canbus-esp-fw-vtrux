#!/usr/bin/env bash
#
# Build shim_wire_probe.c on madhouse-debian against a copy of a project folder,
# replay the named host scenarios through the shim, and save each one's wire listing
# in a run folder. Gen-inhibit tester, 2026-10-16 (reviewer: liveflag-mmode's diag
# gap, in emulation first).
#
# THE RUN FOLDER is GI_OUT, or else reverse-it's gen-inhibit runs/shim_wire_probe_<stamp>
# (2026-11-12: it was bench/runs/ beside this script while the harness lived in
# SeaDrive, and no such folder has been here since it moved into the repo).
#
# WHERE IT RUNS (host_target.sh, 2026-11-12, gen-inhibit reviewer): here, REMOTE naming
# this host (the remote mode is retired, 2026-12-17). Its first output line and each
# output file's first line say local mode. The probe source goes into the copy as the
# stdin of `cat` (scp before).
#
# THE COPY IS THE PROBE'S OWN (2026-12-17, gen-inhibit reviewer, on the user's order that
# no harness or tool writes the home folder). Until then the probe took DEST, a tree
# synced under ~ by gi_host_run.sh --sync-only and --scenarios, and nothing removed it.
# Now it makes an empty copy at <worktree>/scratch/gen-inhibit-host/wireprobe_<pid>
# (host_copy), has gi_host_run.sh --sync-only fill it from the project folder FW (default
# this one) with GI_HOST_COPY naming it, makes the synthetic host scenarios there, and
# removes it when it ends, pass or fail. DEST is refused. GI_HOST_SYNC names the sync
# script (default gi_host_run.sh beside this one), so a test can stand in for it.
#
# The copy's shim folder is copied to <copy>/test/gen_inhibit_shim_wireprobe
# (a sibling of gen_inhibit_host, so replay_scn finds the host scenarios) and the
# probe is built there.
#
# It builds what the shim's Makefile builds, with the probe in shim_test.c's place
# (the probe #includes it): since port step 1b (2026-10-31) the CAN code is the
# shared can_port and twai_port, on twai_port's host fake, which replaced
# main/can.c and the shim's own driver model (fake_twai.c, now shim_harness.c).
# They come from <copy>/shared/, which gi_host_run.sh syncs from the pinned
# checkout. main/ is <copy>/firmware/main since port step 0d (2026-10-26).
# Since 2026-12-28 the shim's own Makefile builds it, with the probe in shim_test.c's place in
# SRC, so its sources, include folders and link wraps are always the shim's. The list this
# script had of its own missed the diag table, the packer and the shim's newer stand-ins, so
# the probe no longer linked.
#
# Usage, from the repo root:
#   [FW=<project folder>] bash gen-inhibit/tools/bench/shim_wire_probe.sh \
#       disable-clears-live-flag rearm-keeps-section6-latch
set -euo pipefail
REMOTE="${REMOTE:-madhouse-debian}"
PY="${PY:-python3.13}"
[ -z "${DEST:-}" ] || { echo "DEST is retired (2026-12-17): the probe copies FW (default this project folder) itself" >&2; exit 2; }
HERE="$(cd "$(dirname "$0")" && pwd)"
FW="${FW:-$(cd "$HERE/../.." && pwd)}"
TOP="$(git -C "$HERE" rev-parse --show-toplevel)" || { echo "$HERE is in no git worktree" >&2; exit 2; }
. "$HERE/host_target.sh"
host_target || exit 2
echo "$HOST_MODE"
STAMP="$(date +%Y%m%dT%H%M%S)"
OUT="${GI_OUT:-${REVERSE_IT_DIR:?set REVERSE_IT_DIR or GI_OUT}/projects/vtrux/notes/artifacts/gen-inhibit/runs/shim_wire_probe_$STAMP}"
mkdir -p "$OUT"
trap 'rc=$?; host_copy_end; exit $rc' EXIT
unset GI_HOST_COPY
host_copy "$TOP" "wireprobe_$$" || exit 2
echo "--- the copy: $HOST_COPY, from $FW"
GI_HOST_COPY="$HOST_COPY" FW="$FW" REMOTE="$REMOTE" PY="$PY" bash "${GI_HOST_SYNC:-$HERE/gi_host_run.sh}" --sync-only >&2
QD="$HOST_CQ"
ID="$(on_host "bash -s" < "$HERE/host_identity.sh")"   # host and compiler; stops here if missing
echo "$ID"
on_host "cd $QD/test/gen_inhibit_host && $PY -B make_scenarios.py >/dev/null"
on_host "cat > $QD/test/shim_wire_probe.c" < "$HERE/shim_wire_probe.c"
on_host "bash -s $QD" <<'EOS'
set -euo pipefail
t="$1/test"
rm -rf "$t/gen_inhibit_shim_wireprobe"
cp -r "$t/gen_inhibit_shim" "$t/gen_inhibit_shim_wireprobe"
cp "$t/shim_wire_probe.c" "$t/gen_inhibit_shim_wireprobe/"
cd "$t/gen_inhibit_shim_wireprobe"
M=../../firmware/main
S="$1/shared"
F="$S/twai_port/test"
for d in "$M" "$S/wican" "$S/can_port" "$F"; do
  [ -d "$d" ] || { echo "missing $d: the sync did not ship it" >&2; exit 1; }
done
export WICANDIR="$S/wican"
SRC=$(make -s --eval='print-src: ; @echo $(SRC)' print-src)
case " $SRC " in *" shim_test.c "*) ;; *) echo "no shim_test.c in the shim Makefile's SRC: $SRC" >&2; exit 1 ;; esac
rm -f shim_test
# -o longarm: the probe replays no long-arm capture, so its fixture is not made
make -s -o longarm shim_test SRC="${SRC/shim_test.c/shim_wire_probe.c}"
mv shim_test shim_wire_probe
echo "built"
EOS
for name in "$@"; do
  printf -v QN %q "$name"
  out="$OUT/shim_wire_probe_${name}_${STAMP}.txt"
  { echo "# $HOST_MODE"; echo "$ID"; } > "$out"
  on_host "cd $QD/test/gen_inhibit_shim_wireprobe && timeout 120 ./shim_wire_probe $QN" >> "$out" \
    || echo "$name: exit $? (124 = the 120 s timeout)"
  echo "$name -> $out ($(grep -c '^W ' "$out") wire frames; $(sed -n 3p "$out"))"
done
