#!/usr/bin/env bash
#
# Baseline host + emulation run (baseline_run_list.md, rows H1-H10 and C7's
# config_vs_spec) of ONE commit on madhouse-debian, from `git archive` of that
# commit -- never from a hand-synced tree (gi_host_run.sh's comments record what
# a stale copy did, several times). Tester, 2026-10-15.
#
#   bash gen-inhibit/tools/bench/baseline_host_run.sh c65c45e             (from the repo root)
#   bash gen-inhibit/tools/bench/baseline_host_run.sh --b15host c65c45e   (the suite's B15host)
#
# The copy: <worktree>/scratch/gen-inhibit-host/baseline_<commit>_<pid> (b15host_<commit>_<pid>
#         for --b15host), made fresh in the worktree FW is in and removed when the run ends,
#         pass, fail or refusal (host_target.sh's host_copy; 2026-12-17: until then it was
#         ~/gi_baseline_<commit>, which nothing removed, and the user ruled that no harness
#         writes the home folder). REMOTE must name this host (default madhouse-debian):
#         the remote mode is retired, and host_run.log's first line says local mode.
# Local:  runs/baseline_<commit>/host/host_run.log, and traces_scenarios_golden.tgz
#         holding every scenario, every FULL trace (TX lines kept, including the
#         scenarios with no golden) and the goldens, so a later run can be diffed
#         line by line against this one.
# Each step prints "=== <name>" and "=== exit <code>"; a failing step does not stop
# the run, so the log shows every result. Nothing is blessed and nothing is pinned.
#
# --b15host (2026-12-17): the emulated suite's B15host, which read H's copy until then and
# now stages its own, the same copy of the same commit, since no copy may outlive its run.
# It builds that copy's host_runner and scenarios, and runs THIS harness's
# diag_decode_check.py over them, with this harness's gi_diag.py and pins.json beside it and
# gi_diag's export of the diag DBCs (made in GI_OUT/B15host_export/diag_schemas, as the suite
# made it before). Its output goes to GI_OUT/B15_diag_decode_check_host_<commit>.txt: the
# mode line first and "exit <the check's status>" last, as before.
# --b15host needs GI_OUT (2026-12-18): without it, it refuses (exit 2) before it writes
# anything. Only H may fall back to the record folder runs/baseline_<commit>/host. Until then
# a suite-test mutant with no GI_OUT wrote B15host's file and export into that record folder,
# and the manifest check failed on the changed record.
set -uo pipefail

PART=H
[ "${1:-}" = --b15host ] && { PART=b15host; shift; }
C="${1:?usage: baseline_host_run.sh [--b15host] <commit>}"
[ "$PART" = H ] || [ -n "${GI_OUT:-}" ] || {
  echo "--b15host needs GI_OUT, the run's check folder; it never writes a record folder" >&2; exit 2; }
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FW="${FW:-$(cd "$HERE/../.." && pwd)}"   # default: this project folder; any folder of a worktree will do
TOP="$(git -C "$FW" rev-parse --show-toplevel)" || { echo "$FW is in no git worktree" >&2; exit 2; }
REMOTE="${REMOTE:-madhouse-debian}"
# The host half runs here, in the run's copy (host_target.sh; the local mode, gen-inhibit
# reviewer, 2026-11-12; the remote mode retired 2026-12-17). The log's first line says so.
. "$HERE/host_target.sh" || exit 2
host_target || exit 2
echo "$HOST_MODE"
PY="${PY:-python3.13}"
# The Python that runs here, before anything is sent (the gi_diag export, wican_ref.py's tag).
# python3.13 since the bench host is madhouse-debian and the bench tooling is Linux only (user,
# 2026-11-12); it was Windows' `py -3.14`, which Linux has not (the reviewer's Linux leftovers).
LOCAL_PY="${LOCAL_PY:-python3.13}"
RROOT="${RROOT:?set RROOT to the reverse-it root on the host}"
# RROOT as one quoted word of the host script (the heredoc below is unquoted, so it is
# pasted in as text): a leading ~/ stays the host shell's $HOME, and the rest is quoted, so a
# root with spaces or other shell characters is one path (host-run commit, 2026-10-22).
case "$RROOT" in
  "~/"*) RQ='"$HOME"/'$(printf %q "${RROOT#"~/"}") ;;
  *)     RQ=$(printf %q "$RROOT") ;;
esac
OUT="${GI_OUT:-${REVERSE_IT_DIR:?set REVERSE_IT_DIR}/projects/vtrux/notes/artifacts/gen-inhibit/runs/baseline_$C/host}"   # GI_OUT: the chain runner's check folder (2026-10-18)

git -C "$TOP" cat-file -e "$C^{commit}" || { echo "no commit $C in $TOP" >&2; exit 2; }
mkdir -p "$OUT"
if [ "$PART" = b15host ]; then
  B15F="$OUT/B15_diag_decode_check_host_$C.txt"
  [ -e "$B15F" ] && { echo "$B15F exists; not overwriting" >&2; exit 2; }
else
  [ -e "$OUT/host_run.log" ] && { echo "$OUT/host_run.log exists; not overwriting" >&2; exit 2; }
fi

# THE DIAG DBCS (2026-10-25). Since port plan toolkit item 10 (2026-10-24) run_tests.py and the
# host checkers decode the diag lines through the bench's gi_diag.py, which a main+test
# archive lacks, and the run's copy has no git. So a commit that has gi_diag.py also ships it and pins.json
# from its own archive, and gi_diag's diag_schemas/ export at the copy's root, made here by this
# tree's gi_diag (the DBCs from its git history), as gi_host_run.sh does. A commit before item 10
# ships neither, as before. The copy is staged in the worktree's scratch/ first.
#
# EACH COMMIT AT ITS OWN LAYOUT (port step 0d, 2026-10-26). A commit from the move on has the
# WiCAN tree in gen-inhibit/firmware/ and the harness in gen-inhibit/test/ and gen-inhibit/tools/;
# an earlier one has main/ and test/ at the repo root and the bench in tools/gen_inhibit/bench/.
# The copy keeps the commit's own layout, which its Makefiles and run_tests.py expect: firmware/main/,
# test/ and tools/bench/ for the first, main/, test/ and tools/gen_inhibit/bench/ for the second.
# Every git call runs from the worktree's top level, with each tree named in full as <commit>:<path>
# (no pathspec, which git would read against -C's folder: the first 0d move's defect, 2026-10-26).
# A commit with only part of the move (one topic of it) has neither layout, and is refused.
STAGE="$TOP/scratch/baseline-host-stage/${C}_$$"
# The stage goes when the script ends, sent or refused (AGENTS.md "Removing scratch"; until
# 2026-11-12 it stayed, found when the Linux leftovers' test run reached it), and the parent
# with it once empty; and so does the run's copy (2026-12-17). Each is this run's own (the
# pid in its name), so H and B15host, or two runs of one commit, never share one.
trap 'rc=$?; rm -rf "$STAGE"; rmdir "$TOP/scratch/baseline-host-stage" 2>/dev/null; host_copy_end; exit $rc' EXIT
rm -rf "$STAGE" && mkdir -p "$STAGE"
CNAME=baseline; [ "$PART" = b15host ] && CNAME=b15host
unset GI_HOST_COPY          # this run's copy is always its own
host_copy "$TOP" "${CNAME}_${C}_$$" || exit 2
tree() { git -C "$TOP" cat-file -e "$C:$1" 2>/dev/null; }
put() { mkdir -p "$STAGE/$2" && git -C "$TOP" archive "$C:$1" | tar -x -C "$STAGE/$2"; }   # tree $1 of C at $2 in the copy
if tree gen-inhibit/firmware/main && tree gen-inhibit/test; then
  LAYOUT=project; put gen-inhibit/firmware/main firmware/main || exit 2; put gen-inhibit/test test || exit 2
  BENCH=gen-inhibit/tools/bench; BENCH_AT=tools/bench
elif tree main && tree test && ! tree gen-inhibit/test; then
  LAYOUT=root; put main main || exit 2; put test test || exit 2
  BENCH=tools/gen_inhibit/bench; BENCH_AT=tools/gen_inhibit/bench
else
  echo "$C has neither layout (main/ and test/ at the root, or gen-inhibit/firmware/main/ and gen-inhibit/test/): refused" >&2
  exit 2
fi
echo "commit $C: $LAYOUT layout"
if tree "$BENCH/gi_diag.py"; then
  mkdir -p "$STAGE/$BENCH_AT"
  for f in gi_diag.py pins.json; do git -C "$TOP" show "$C:$BENCH/$f" > "$STAGE/$BENCH_AT/$f" || exit 2; done
  $LOCAL_PY -B "$TOP/gen-inhibit/tools/bench/gi_diag.py" export "$STAGE/diag_schemas" >/dev/null || exit 2
fi
# CANRE AT THE PINNED COMMIT (the canre-pin step, 2026-10-26). From that step from_capture.py
# (replays_regen, the long-arm fixture) takes canre only from canre_pin.py's install of the
# commit tools/bench/pins.json pins, in a copy with no git <copy>/scratch/canre/<commit>: the
# remote script installs it from the public repo (the canre_install step) before anything
# imports it, and every import checks it. A commit with canre_pin.py ships it beside pins.json;
# an earlier one imported canre from the project folder. Until 2026-10-29 this script shipped
# neither, so every replay regen and the long-arm fixture failed on the import (found on the
# step 1a acceptance's first emulated run).
# GI_PATHS BESIDE IT (2026-10-31). From the scratch-removal merge (488ef9f) canre_pin.py imports
# gi_paths (remove_tree), so a commit with both ships gi_paths.py beside canre_pin.py. Until this,
# the copy had canre_pin.py alone, and at 488ef9f canre_install, every replay regen, the long-arm
# fixture and the shims' longarm build failed on the import (found on the step 1b acceptance's
# emulated run).
CANRE=0
CANRE_COMMIT=
if tree "$BENCH/canre_pin.py"; then
  mkdir -p "$STAGE/$BENCH_AT"
  git -C "$TOP" show "$C:$BENCH/canre_pin.py" > "$STAGE/$BENCH_AT/canre_pin.py" || exit 2
  if tree "$BENCH/gi_paths.py"; then
    git -C "$TOP" show "$C:$BENCH/gi_paths.py" > "$STAGE/$BENCH_AT/gi_paths.py" || exit 2
    # THE SHARED SCRATCH HELPER BESIDE IT (port step 4 item 3; gen-inhibit reviewer's ruling,
    # 2026-11-26). A commit whose gi_paths takes its scratch helper from shared/bench (it
    # names gi_scratch_core.json) loads it, in a copy with no git, only from the staged
    # gi_scratch_core.py whose sha256 its record gives. So this tree's gi_paths stages both,
    # from git at the shared/bench pin of C's own shared_pins.json. An earlier commit has its
    # own removal and gets neither. The test reads the gi_paths.py just staged, with no pipe
    # (2026-11-27): under pipefail, "git show | grep -q" was false about 1 time in 4 here,
    # since grep -q exits at the first match and git show then dies of SIGPIPE (exit 141), so
    # the stage was skipped.
    if grep -q gi_scratch_core.json "$STAGE/$BENCH_AT/gi_paths.py"; then
      $LOCAL_PY -B "$TOP/gen-inhibit/tools/bench/gi_paths.py" --stage-scratch "$STAGE/$BENCH_AT" --at "$C" >/dev/null || exit 2
    fi
  fi
  CANRE=1
  # CANRE INSTALLED HERE AND SHIPPED (batch 2026-12-03 group (b) item 3, 2026-12-04). A commit
  # whose canre_pin.py is the front end over shared/tools' vtrux_pins.canre (it names
  # vtrux_pins.json) refuses an install in a copy with no git, takes canre there only from
  # $CANRE_DIR, and takes vtrux_pins only from the staged tools/bench/vtrux_pins/ whose files
  # its record vtrux_pins.json lists by sha256. So this tree's canre_pin installs the canre
  # entry of C's own pins.json into this worktree's scratch/canre/<commit> (once; after that it
  # only checks), the folder goes into the copy at canre/<commit>/ with no __pycache__, and
  # vtrux_pins is staged from git at the shared/tools pin of C's own shared_pins.json. The
  # remote script sets CANRE_DIR there and checks it (the canre_check step). CANRE_DIR is unset
  # for the calls here, so the folder is this worktree's. An earlier commit installs on the
  # remote, as before (the canre_install step).
  if grep -q vtrux_pins.json "$STAGE/$BENCH_AT/canre_pin.py"; then
    [ -e "$STAGE/$BENCH_AT/pins.json" ] || git -C "$TOP" show "$C:$BENCH/pins.json" > "$STAGE/$BENCH_AT/pins.json" || exit 2
    CP="$TOP/gen-inhibit/tools/bench/canre_pin.py"
    env -u CANRE_DIR $LOCAL_PY -B "$CP" install --pins "$STAGE/$BENCH_AT/pins.json" >/dev/null || exit 2
    CANRE_LOCAL=$(env -u CANRE_DIR $LOCAL_PY -B "$CP" where --pins "$STAGE/$BENCH_AT/pins.json") || exit 2
    CANRE_COMMIT=$(basename "$CANRE_LOCAL")
    mkdir -p "$STAGE/canre" && cp -r "$CANRE_LOCAL" "$STAGE/canre/$CANRE_COMMIT" || exit 2
    find "$STAGE/canre" -name __pycache__ -prune -exec rm -rf {} + || exit 2
    $LOCAL_PY -B "$CP" stage "$STAGE/$BENCH_AT" --at "$C" >/dev/null || exit 2
    CANRE=2
    echo "canre $CANRE_COMMIT installed here and shipped; vtrux_pins staged at $C's shared/tools pin"
  fi
fi
# THE STOCK HEADERS (port step 1a, 2026-10-29). From the stock code's move into vtrux/wican the
# shims compile can.c and gen_inhibit.c against vtrux/wican's headers, which the shim Makefiles
# find through wican_ref.py (the pinned checkout ../shared-<tag>/ beside the worktree root), or
# WICANDIR. The copy has no such checkout, so a commit with the shim's wican_ref.py ships
# shared/wican from git at the tag the commit pins (its own wican_ref.py reads the tag from its
# idf_component.yml) at shared/wican/ in the copy, and the remote script sets WICANDIR to it.
# THE CAN PORT (port step 1b, 2026-10-31). From 1b main/can.c is gone: the shims compile the
# shared can_port (can.h is its own now) and twai_port on twai_port's host fake, from beside
# vtrux/wican (the shim Makefile's $(WICANDIR)/..). So a commit with no firmware/main/can.c
# also ships shared/can_port and shared/twai_port at the same tag, beside shared/wican, and
# the source hashes name them in place of can.c. Until this, the copy had shared/wican only
# (at shared-wican/), and a 1b commit was refused here: its tag has no shared/wican/can.h.
WICAN=0
WTAG=
CANSRC='$M/can.c'
if [ -e "$STAGE/test/gen_inhibit_shim/wican_ref.py" ]; then
  WTAG=$(git -C "$TOP" show "$C:gen-inhibit/firmware/main/idf_component.yml" |
    $LOCAL_PY -B -c "import sys; sys.path.insert(0, sys.argv[1]); import wican_ref; print(wican_ref.pinned_tag(sys.stdin.read()) or '')" \
      "$STAGE/test/gen_inhibit_shim")
  [ -n "$WTAG" ] || { echo "$C pins no vtrux/wican version" >&2; exit 2; }
  SHIP="shared/wican"
  if tree gen-inhibit/firmware/main/can.c; then
    NEED="shared/wican/can.h shared/wican/comm_server.h"
  else
    NEED="shared/wican/comm_server.h shared/can_port/include/can.h shared/can_port/can_port.c shared/can_port/can_stock.c
          shared/twai_port/twai_port.c shared/twai_port/twai_port_ll_esp32c3.c shared/twai_port/test/twai_fake.c"
    SHIP="shared/wican shared/can_port shared/twai_port"
    CANSRC="shared/can_port/can_port.c shared/can_port/can_stock.c shared/twai_port/twai_port.c shared/twai_port/twai_port_ll_esp32c3.c shared/twai_port/test/twai_fake.c"
    # THE STATUS PAGE'S COPY AND THE WICAN PRO (2026-12-29). From the port to the Pro the shim
    # compiles shared/state_copy (its page_copy.c includes it), and its Pro configuration
    # (shim_test_pro) twai_port's S3 register file. A commit with page_copy.c ships and hashes both.
    if [ -e "$STAGE/test/gen_inhibit_shim/page_copy.c" ]; then
      PROSRC="shared/state_copy/state_copy.c shared/twai_port/twai_port_ll_esp32s3.c"
      NEED="$NEED $PROSRC"
      SHIP="$SHIP shared/state_copy"
      CANSRC="$CANSRC $PROSRC"
    fi
  fi
  for f in $NEED; do
    git -C "$TOP" cat-file -e "$WTAG:$f" 2>/dev/null || { echo "no $f at $WTAG" >&2; exit 2; }
  done
  for d in $SHIP; do
    mkdir -p "$STAGE/$d" && git -C "$TOP" archive "$WTAG:$d" | tar -x -C "$STAGE/$d" || exit 2
  done
  WICAN=1
  echo "shared components at $WTAG: $SHIP"
fi
# SHARED/DIAG (stage (b) batch 2, 2026-11-23). From batch 2 the core packs its diag frames
# through vtrux/diag, and every host build of it takes the packer through
# test/diag_host/diag_host.py, which looks first at <copy>/shared/diag (as gi_host_run.sh
# ships it). So a commit with test/diag_host/diag_host.py ships shared/diag from git at the
# tag its firmware/main/idf_component.yml pins vtrux/diag at (diag_host.py reads it), at
# shared/diag/ in the copy. Until this, the copy had none, and H's make stopped at
# diag_host.py (batch 2's emulated run gen-inhibit-emulated_20261123T162408_aa4c).
DIAG=0
DTAG=
if [ -e "$STAGE/test/diag_host/diag_host.py" ]; then
  DTAG=$($LOCAL_PY -B -c "import sys; sys.path.insert(0, sys.argv[1]); import diag_host; print(diag_host.pinned_tag())" \
    "$STAGE/test/diag_host") || { echo "$C: no vtrux/diag pin diag_host.py can read" >&2; exit 2; }
  [ -n "$DTAG" ] || { echo "$C pins no vtrux/diag version" >&2; exit 2; }
  for f in shared/diag/diag_pack.c shared/diag/include/diag_pack.h; do
    git -C "$TOP" cat-file -e "$DTAG:$f" 2>/dev/null || { echo "no $f at $DTAG" >&2; exit 2; }
  done
  mkdir -p "$STAGE/shared/diag" && git -C "$TOP" archive "$DTAG:shared/diag" | tar -x -C "$STAGE/shared/diag" || exit 2
  DIAG=1
  echo "shared/diag at $DTAG"
fi
if [ "$PART" = b15host ]; then
  # B15host's harness half: this harness's check, its decoder and pins, and the decoder's
  # export of the diag DBCs, in the copy's b15host/ (the copy of the commit has no git)
  # (B15_HARNESS: the folder they come from, default this script's; a test that runs a copy of
  # this script elsewhere points it at the real one, since gi_diag finds its project from where it is)
  BH="${B15_HARNESS:-$HERE}"
  mkdir -p "$STAGE/b15host" || exit 2
  for f in diag_decode_check.py gi_diag.py pins.json; do cp "$BH/$f" "$STAGE/b15host/" || exit 2; done
  $LOCAL_PY -B "$BH/gi_diag.py" export "$OUT/B15host_export/diag_schemas" >/dev/null || exit 2
  cp -r "$OUT/B15host_export/diag_schemas" "$STAGE/b15host/" || exit 2
fi
tar -C "$STAGE" -cf - . | on_host "tar xf - -C $HOST_CQ" || exit 2

if [ "$PART" = b15host ]; then
  # The commit's host_runner and scenarios, built in the copy (the build's own output is
  # kept out of the file only on success), then the check from the reverse-it root, as
  # B15host ran it before. The file's first line is the mode line, its last "exit <rc>".
  { echo "# $HOST_MODE"
    on_host "bash -s" <<EOF
cd $HOST_CQ/test/gen_inhibit_host || exit 2
if ! b=\$(make -s host_runner 2>&1 && $PY -B make_scenarios.py 2>&1); then
  printf '%s\n' "\$b"; echo "B15host: the copy's host_runner or scenarios were not built"; echo "exit 2"; exit 0
fi
cd $RQ && REVERSE_IT_DIR="\$PWD" $PY -B $HOST_CQ/b15host/diag_decode_check.py $HOST_CQ/test/gen_inhibit_host 2>&1; echo "exit \$?"
EOF
  } > "$B15F" 2>&1
  echo "B15host finished, output $B15F"
  tail -1 "$B15F"
  exit 0
fi

echo "# $HOST_MODE" > "$OUT/host_run.log"
on_host "bash -s" >> "$OUT/host_run.log" 2>&1 <<EOF
cd $HOST_CQ
echo "# baseline host/emulation run: commit $C (git archive), \$(date -Is), \$(hostname)"
echo "# \$(gcc --version | head -1); $PY \$($PY --version 2>&1)"
M=main; [ -d firmware/main ] && M=firmware/main     # the commit's own layout (port step 0d)
echo "# layout: $LAYOUT (WiCAN sources in \$M)"
# The core's other sources, where the commit has one file per layer (from cc27655b, 2026-12-28;
# the names are test/diag_host/diag_host.py's CORE_C, which test_baseline_host_run.py checks),
# and the worker's other files (from spec 3.4's step 3, 6026b6a6)
LAYERS=; for f in gi_signals.c gi_intercept.c gi_inhibit.c gi_inhibit_module.c gi_page.c gi_inhibit_dev.c; do [ -e \$M/\$f ] && LAYERS="\$LAYERS \$M/\$f"; done
sha256sum \$M/gen_inhibit_core.c \$LAYERS \$M/gen_inhibit.c \$M/gi_sched.c $CANSRC \
  test/gen_inhibit_host/host_runner.c test/gen_inhibit_host/golden/stimulus.sha256
step() { n="\$1"; shift; echo; echo "=== \$n"; "\$@"; echo "=== exit \$? (\$n)"; }
# The project folder (methodology, 2026-10-20): \$REVERSE_IT_DIR, and --project-dir on
# from_capture.py, from the commit whose test/gen_inhibit_host/project_dir.py exists.
# Earlier commits read \$GEN_INHIBIT_REPO and take --repo, and the flag is chosen by the
# archive itself. GEN_INHIBIT_REPO is set for those commits only, and unset for the others:
# gi_paths refuses it as retired when imported (2026-10-31, the step 1b acceptance).
RR=$RQ
export REVERSE_IT_DIR="\$RR"
if [ -e test/gen_inhibit_host/project_dir.py ]; then PDFLAG=--project-dir; unset GEN_INHIBIT_REPO; else PDFLAG=--repo; export GEN_INHIBIT_REPO="\$RR"; fi
echo "# project folder: \$RR (from_capture \$PDFLAG)"
# vtrux/wican's headers for the shims, shipped at the tag the commit pins (port step 1a), and
# from 1b can_port and twai_port beside them (the source hashes above)
if [ $WICAN = 1 ]; then export WICANDIR=$HOST_CQ/shared/wican; echo "# shared components: $WTAG, comm_server.h sha256 \$(sha256sum < shared/wican/comm_server.h | cut -c1-16)"; fi
# shared/diag's packer, shipped at the tag the commit pins vtrux/diag at (batch 2)
if [ $DIAG = 1 ]; then echo "# shared/diag: $DTAG, diag_pack.c sha256 \$(sha256sum < shared/diag/diag_pack.c | cut -c1-16)"; fi
# canre at the pinned commit, before replays_regen and the long-arm fixture import it
if [ $CANRE = 1 ]; then step canre_install $PY -B $BENCH_AT/canre_pin.py install; fi
# from item 3 (2026-12-04): the canre shipped from this side, named by CANRE_DIR
if [ $CANRE = 2 ]; then export CANRE_DIR=$HOST_CQ/canre/$CANRE_COMMIT; step canre_check $PY -B $BENCH_AT/canre_pin.py check; fi
cd test/gen_inhibit_host
step make make -s
step make_scenarios $PY make_scenarios.py
step replays_regen $PY replay_stimulus_delta.py --regen
step run_tests $PY run_tests.py
mkdir -p traces
for f in scenarios/*.scn; do ./host_runner < "\$f" > "traces/\$(basename "\$f" .scn).trace" 2>&1; done
echo; echo "=== traces: \$(ls traces | wc -l) full traces kept"
step test_signals $PY test_signals.py
step invariants $PY invariants.py
step passive_diff $PY passive_diff.py
step fuzz_sequences $PY fuzz_sequences.py --seed 0
step load_margin $PY load_margin.py
step spec_expect_selftest $PY spec_expect_check.py --selftest
step spec_expect_check $PY spec_expect_check.py
step bus_on_check $PY bus_on_check.py
step drained_selftest $PY drained_check.py --selftest
step drained_check $PY drained_check.py
# The gate review fix batch's host rows (F2, F7, Q41; spec 12.4, 2026-12-08), where the archive has them.
if [ -e gate_fix_check.py ]; then step gate_fix_selftest $PY gate_fix_check.py --selftest; step gate_fix_check $PY gate_fix_check.py; fi
# The first trip's reason (spec 7, 12.4; Q148, 2026-12-28), where the archive has it.
if [ -e first_trip_check.py ]; then step first_trip_selftest $PY first_trip_check.py --selftest; step first_trip_check $PY first_trip_check.py; fi
# 0x7F3's build id through the runner's cfg key (port step 0c, 2026-10-25), where the archive has it.
if [ -e test_cfg_build_id.py ]; then step test_cfg_build_id $PY test_cfg_build_id.py; fi
# Shim case 33's long-arm stimulus is generated, not in git (test/gen_inhibit_shim/
# README.md). The 2026-10-15 baseline's first shim run lacked it and failed case 33
# on the missing file alone (runs/baseline_c65c45e/host/shim_rerun.log).
# scenarios/ is not in git either, so a git archive has no such folder and the fixture
# could not be written: every run before 2026-10-16 failed this step on that alone
# (found on 65e9446). Make it, and check the size, so a missing or truncated fixture
# fails here by name rather than in shim case 33/53.
mkdir -p ../gen_inhibit_shim/scenarios
step longarm_fixture $PY from_capture.py "\$RR/projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log" \$PDFLAG "\$RR" --channel 0 --at 0 --for 300 --all-ids --out ../gen_inhibit_shim/scenarios/replay-longarm-300s-all.scn
echo "fixture: \$(wc -c < ../gen_inhibit_shim/scenarios/replay-longarm-300s-all.scn) bytes (README: 23241533)"
step fixture_size test "\$(wc -c < ../gen_inhibit_shim/scenarios/replay-longarm-300s-all.scn)" = 23241533
# The fixture is not in git, so its hash is the only proof a later run used the same one
# (c65c45e baseline: runs/baseline_c65c45e/host/shim_fixture.sha256).
echo "fixture sha256: \$(sha256sum < ../gen_inhibit_shim/scenarios/replay-longarm-300s-all.scn | cut -d' ' -f1)"
echo "fixture source sha256: \$(sha256sum < "\$RR/projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log" | cut -d' ' -f1)"
cd ../gen_inhibit_shim
step shim_E1 bash -c 'make -s clean && make -s && ./shim_test'
step shim_asan bash -c 'make -s clean && make -s asan && ./shim_test'
# The auto-arm build (e3d9437 on, spec 3.2 "arming comes after it"): a second binary,
# which "make run" also runs (no backticks here: this heredoc is unquoted, so they would run locally). The asan target builds only shim_test, so the sanitiser
# goes in through CC, which compiles and links, leaving the Makefile's CFLAGS as they are.
step shim_autoarm bash -c 'make -s clean && make -s shim_test_autoarm && ./shim_test_autoarm'
step shim_autoarm_asan bash -c 'make -s clean && make -s CC="gcc -fsanitize=address,undefined -fno-omit-frame-pointer" shim_test_autoarm && ./shim_test_autoarm'
# The same cases in the WiCAN Pro's configuration (spec 12.4 "Per board": a host row passes for both
# boards only if it ran for each), where the archive has that build. The scheduler, core and
# config suites below and above compile nothing that differs between the boards.
if grep -q '^shim_test_pro:' Makefile; then
  step shim_pro bash -c 'make -s clean && make -s shim_test_pro && ./shim_test_pro'
  step shim_pro_asan bash -c 'make -s clean && make -s CC="gcc -fsanitize=address,undefined -fno-omit-frame-pointer" shim_test_pro && ./shim_test_pro'
fi
cd ../gen_inhibit_sched
step sched bash -c 'make -s clean && make -s && ./sched_test'
step sched_asan bash -c 'make -s clean && make -s asan && ./sched_test'
cd ../build_checks
step config_vs_spec bash -c 'make -s -C . config_probe && $PY config_vs_spec.py'
EOF
echo "host run finished, log $OUT/host_run.log"
on_host "cd $HOST_CQ/test/gen_inhibit_host && tar czf - traces scenarios golden" \
  > "$OUT/traces_scenarios_golden.tgz"
grep -E "^=== exit|^=== traces" "$OUT/host_run.log"
