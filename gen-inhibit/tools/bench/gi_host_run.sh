#!/usr/bin/env bash
#
# Copy the gen_inhibit core + host suite to a fresh copy and run it there, on this host.
#
# WHY THIS EXISTS. The host suite's runs that count for VERIFICATION.md are on
# madhouse-debian (gcc 14.2). NICKY-XPS has a host C compiler only in WSL
# (Ubuntu 20.04, gcc 9.4.0, ASan included), and a pass there is a self-check
# that does not count for VERIFICATION.md (user, 2026-10-24, through the
# reviewer). The run's copy is what gets built; this repo, the project folder
# this script is in ($FW below), is the source of truth. The copy has the
# project folder's layout (port step 0d, 2026-10-26): firmware/main/, test/ and
# tools/bench/. The copy is one-way and this script is the only thing that writes it.
#
# THE COPY IS THE RUN'S OWN (2026-12-17, gen-inhibit reviewer, on the user's order that
# no harness or tool writes the home folder). It is made fresh at
# <worktree>/scratch/gen-inhibit-host/gi_host_<pid> in FW's worktree and removed when the
# run ends, pass or fail (host_target.sh's host_copy). Until then it was ~/gi_host, one
# working copy kept between runs, which held what earlier runs and sessions left there;
# most of the history below is about that. GI_HOST_COPY instead names an empty folder
# under a scratch/ folder for --sync-only to fill and leave to its caller (the shim
# probes, which work in it and remove it). DEST is retired, and refused.
#
# The scenarios are generated and gitignored, and EMPTY in a git tree: the replay fixtures
# are cut from the log corpus. A fresh copy has none, so each mode that replays them
# makes them first, from the reverse-it root RROOT names: make, make_scenarios.py and
# replay_stimulus_delta.py --regen, as baseline_host_run.sh does.
#
# Usage, from the repo root (RROOT: the reverse-it root, e.g. "$REVERSE_IT_DIR"):
#   RROOT=<reverse-it root> bash gen-inhibit/tools/bench/gi_host_run.sh      # copy + full suite
#   RROOT=... bash .../gi_host_run.sh --only keyon                            # copy + subset
#   RROOT=... bash .../gi_host_run.sh --bless                                 # bless, and bring the goldens back
#   RROOT=... bash .../gi_host_run.sh --asan                                  # sanitiser build
#   RROOT=... bash .../gi_host_run.sh --signals                               # cantools cross-check
#   RROOT=... bash .../gi_host_run.sh --checks                                # the checkers run_tests.py does not invoke
#   RROOT=... bash .../gi_host_run.sh --margin                                # spec 5.1 item 5 gate on its own
#   RROOT=... bash .../gi_host_run.sh --shim                                  # E1, the shim suite
#   bash .../gi_host_run.sh --sched                                           # the transmit-scheduler cases
#   bash .../gi_host_run.sh --sync-only                                       # the copy alone (GI_HOST_COPY: for a caller)
#   bash .../gi_host_run.sh --canre                                           # check the copy's canre
# --pull-goldens and --scenarios are retired (2026-12-17): a --bless run brings the goldens
# back itself, and every run makes its own scenarios.
#
set -euo pipefail

FW="${FW:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"   # default: this project folder
REMOTE="${REMOTE:-madhouse-debian}"
PY="${PY:-python3.13}"

[ -d "$FW/firmware/main" ] || { echo "no WiCAN tree at $FW/firmware" >&2; exit 1; }
[ -z "${DEST:-}" ] || { echo "DEST is retired (2026-12-17): the copy is the run's own, under scratch/ (GI_HOST_COPY for a caller's)" >&2; exit 2; }
TOP="$(git -C "$FW" rev-parse --show-toplevel)" || { echo "$FW is in no git worktree" >&2; exit 2; }

# WHERE THE HOST COMMANDS RUN (gen-inhibit reviewer, 2026-11-12; the remote mode retired
# 2026-12-17): here, from the run's copy, REMOTE naming this host. The first line of the
# output says so (host_target.sh).
. "$(dirname "${BASH_SOURCE[0]}")/host_target.sh"
host_target || exit 2
echo "--- $HOST_MODE"

mode="suite"
case "${1:-}" in
  --sync-only)     mode=sync;      shift ;;
  --asan)          mode=asan;      shift ;;
  --signals)       mode=signals;   shift ;;
  --checks)        mode=checks;    shift ;;
  --margin)        mode=margin;    shift ;;
  --shim)          mode=shim;      shift ;;
  --sched)         mode=sched;     shift ;;
  --canre)         mode=canre;     shift ;;
  --pull-goldens|--scenarios)
    echo "$1 is retired (2026-12-17): the copy is the run's own, so a --bless run brings the goldens back itself and every run makes its own scenarios" >&2
    exit 2 ;;
esac

# THE PROJECT FOLDER (2026-10-26, port step 0d finding 5). The shim's Makefile builds the
# long-arm stimulus from a capture in the reverse-it folder (build_longarm.py),
# test_signals.py finds its logs through project_dir.py, and (2026-12-17) the replay
# scenarios are cut from its logs, all from $REVERSE_IT_DIR with no default. The host
# command's shell does not have it (host_target.sh), so RROOT names the reverse-it root,
# as baseline_host_run.sh takes it (the suite's gi_host_root), with no default, checked
# before the copy is made. It goes into the host command as one quoted word, a leading ~/
# kept as that shell's $HOME, and is exported there. test_gi_host_run_env.py runs the
# modes' host commands.
RX=""
case "$mode" in
  shim|signals|suite|asan|checks|margin)
    RROOT="${RROOT:?set RROOT to the reverse-it root (this mode needs it)}"
    case "$RROOT" in
      "~/"*) RQ='"$HOME"/'$(printf %q "${RROOT#"~/"}") ;;
      *)     RQ=$(printf %q "$RROOT") ;;
    esac
    RX="export REVERSE_IT_DIR=$RQ && "
    ;;
esac

# THE RUN'S COPY AND ITS EXPORT FOLDER, removed when the run ends (2026-12-17).
EXPORT_PARENT="$TOP/scratch/gi-host-export/$$"
trap 'rc=$?; host_copy_end; rm -rf "$EXPORT_PARENT" || true; rmdir "$TOP/scratch/gi-host-export" 2>/dev/null || true; exit $rc' EXIT
host_copy "$TOP" "gi_host_$$" || exit 2

# The files the host suite AND the shim suite compile.
#
# THIS COMMENT USED TO SAY the opposite -- "gen_inhibit.c and the rest of the
# shim are ESP-IDF-only and would not build here; sending them would invite
# someone to try" -- and it was wrong by the time E1 existed. The shim
# (test/gen_inhibit_shim) compiles gen_inhibit.c and gen_inhibit_core.c on the
# host against the mock platform headers in its own mock/ directory, which is the
# whole point of it: the CAN code is built AS SHIPPED rather than reimplemented.
# Since port step 1b that CAN code is the shared components can_port and
# twai_port, which replaced main/can.c, with twai_port's host fake as the driver;
# they and vtrux/wican's headers come from the pinned shared checkout (below).
#
# Because the shim was outside this sync, ~/gi_host held whatever a previous
# session had copied by hand. On 2026-09-26 all five of its inputs -- can.c,
# can.h, gen_inhibit.c, fake_twai.c, shim_test.c -- differed from the repo, so an
# E1 run there was reporting on files nobody had chosen. Same failure as the four
# checkers further down: a stale pass is indistinguishable from a pass.
#
# AND IT HAPPENED AGAIN, with gi_sched.c (2026-10-03). The shim's Makefile
# compiles $(COREDIR)/gi_sched.c -- spec 5.2's scheduler, as shipped -- and
# neither it nor gi_sched.h was in this list, so ~/gi_host had no copy at all
# and `--shim` here could not build the shim the repo has. The scheduler suite
# (test/gen_inhibit_sched) was outside the sync too and had no mode, so its
# cases were only ever run from hand-made copies on the remote -- six of them
# existed, three carrying a different gi_sched.c from the repo's. The case 3
# verdict's emulation half rests on that suite. All three paths are in the
# list below now; check a hash before believing a pass from anywhere else.
# EVERY main/ HEADER, globbed inside $FW rather than named here. Naming them
# individually was wrong three times (see above): can.h and friends in
# 2026-09, gi_sched.h and gen_inhibit.h in 2026-10. The last one carried
# GI_STATUS_PAGE_CAP, which had just moved 2048 -> 3072, so the build failed
# loudly -- but only because the value changed. A stale header whose values
# still compile gives a clean pass on the wrong source, which is the failure
# this file keeps having. 28 headers, 268K: the glob costs nothing.
#
# The .c list stays explicit. Which sources the host suites compile IS a
# deliberate choice, and a glob there would pull in ESP-IDF-only files.
#
# FOURTH INSTANCE, 2026-10-03, and it was live in a GATE: test/build_checks was
# never in this list, but a hand-copied one sat in ~/gi_host with a DIFFERENT
# config_vs_spec.py from the repo's (3baf912a against 125595a2). That script is
# the check comparing the firmware's defaults against the numbers the spec
# states, so a stale copy of it passes exactly like a current one. Added below.
#
# E3 IS SPLIT ACROSS TWO MACHINES BY NECESSITY, which is why this was easy to
# miss: build_output.py and elf_checks.py need the built image and ELF and so
# run where ESP-IDF is (NICKY-XPS), while config_vs_spec.py compiles
# config_probe.c and needs a host C compiler, which NICKY-XPS does not have.
MAIN_HDRS="$(cd "$FW" && ls firmware/main/*.h)"

# THE DIAG DBCS (2026-10-24, port plan toolkit item 10). run_tests.py compares the
# goldens' diag lines decoded by name, and the probes decode too, all through
# tools/bench/gi_diag.py, which reads the DBCs from git. The copy has
# no git, so gi_diag exports them here first -- one DBC per schema from the DBC's
# history, the pinned vtrux_bench decode.py, the interposer's DBC at its pin and
# this tree's run identity -- and they go to the copy's diag_schemas/, with gi_diag.py
# and pins.json beside the rest. The export refuses
# a working-tree DBC that is not HEAD's, which stops the run here.
LOCAL_PY="${LOCAL_PY:-python3.13}"   # Windows' py -3.14 until the reviewer's Linux leftovers (2026-11-12)
mkdir -p "$EXPORT_PARENT"            # this run's (2026-12-17: the pid in its name; it goes at the run's end)
$LOCAL_PY -B "$FW/tools/bench/gi_diag.py" export "$EXPORT_PARENT/diag_schemas" >/dev/null

# THE SHARED SCRATCH HELPER (port step 4 item 3; gen-inhibit reviewer's ruling,
# 2026-11-26). gi_paths takes its scratch removal from shared/bench's
# vtrux_bench/scratch.py (canre_pin.py's install called it until 2026-12-04). The copy has no git, so
# its gi_paths loads only the staged tools/bench/gi_scratch_core.py whose sha256 the
# record gi_scratch_core.json beside it gives. This tree's gi_paths stages both here,
# from the checkout this worktree pins (after gi_core_pin's check), and they ship
# beside gi_paths.py.
$LOCAL_PY -B "$FW/tools/bench/gi_paths.py" --stage-scratch "$EXPORT_PARENT/core/tools/bench" >/dev/null

# CANRE, INSTALLED HERE AND SHIPPED (batch 2026-12-03 group (b) item 3, 2026-12-04). From
# then canre_pin.py is a front end over the pinned shared/tools' vtrux_pins.canre (R35).
# Outside a git worktree it takes canre only from $CANRE_DIR and refuses an install, and it
# takes vtrux_pins only from the staged tools/bench/vtrux_pins/ whose files its record
# vtrux_pins.json lists by sha256. So canre_pin installs the pin here (once per worktree;
# after that it only checks), stages vtrux_pins beside gi_scratch_core.py, and the pin's
# folder ships to the copy's canre/<commit>/. --canre, --shim and the modes that make the
# scenarios set CANRE_DIR there. CANRE_DIR is unset for the two calls here, so the folder
# is this worktree's scratch/canre/<commit>. A refusal stops the run here. Until this, the
# remote installed canre into its copy's scratch/canre/<commit> itself.
CANRE_PY="$FW/tools/bench/canre_pin.py"
env -u CANRE_DIR $LOCAL_PY -B "$CANRE_PY" install >/dev/null
CANRE_LOCAL="$(env -u CANRE_DIR $LOCAL_PY -B "$CANRE_PY" where)"
CANRE_COMMIT="$(basename "$CANRE_LOCAL")"
CANRE_SCRATCH="$(dirname "$(dirname "$CANRE_LOCAL")")"
$LOCAL_PY -B "$CANRE_PY" stage "$EXPORT_PARENT/core/tools/bench" >/dev/null
CX="export CANRE_DIR=$HOST_CQ/canre/$CANRE_COMMIT && "

# THE SHARED COMPONENTS THE SHIM COMPILES (port steps 1a and 1b, 2026-10-31).
# vtrux/wican's headers (can.h, comm_server.h) since 1a, and since 1b can_port
# (can_port.c, can_stock.c, which replaced main/can.c) and twai_port with its one
# host fake (twai_port/test/twai_fake.c). They are the version gen-inhibit pins:
# the read-only checkout ../shared-<tag>/ the shim's wican_ref.py finds. CHECKED
# FOLDERS (batch 2026-12-03 group (b) item 6, 2026-12-04): wican_ref.py prints the
# shared/wican folder only after gi_core_pin.check has passed shared/wican,
# shared/can_port, shared/twai_port and shared/diag (each pin by the pinned
# shared/tools' check_component, and the manifest at the pin's tag) and found them
# in one checkout, so the three folders shipped from $SHARED_ROOT are checked ones;
# a refusal prints nothing and stops the run below. The copy
# has no checkout beside it, so the three folders go to the copy's shared/,
# and --shim gives the shim's make WICANDIR there.
# Before this, --shim had no wican headers on the remote at all (since 1a), and
# the sync named main/can.c, which 1b deleted, so tar stopped the sync.
# AND shared/state_copy since the port to the WiCAN Pro (2026-12-29): the shim's page_copy.c
# includes it (spec 11, the status page's copy). It is pinned at the same tag and checked with
# the others.
WICAN_LOCAL="$(cd "$FW/test/gen_inhibit_shim" && $LOCAL_PY -B wican_ref.py)"
[ -n "$WICAN_LOCAL" ] || { echo "no pinned vtrux/wican checkout (wican_ref.py above)" >&2; exit 1; }
SHARED_ROOT="$(cd "$WICAN_LOCAL/../.." && pwd)"
# AND shared/diag (stage (b) batch 2, 2026-11-23): every host build of the core packs
# its diag frames through the pinned vtrux/diag's diag_pack.c and the generated
# firmware/main/gi_diag_table.c, as test/diag_host/diag_host.py gives them. It ships to
# the copy's shared/diag beside the others, where diag_host.py looks first, from its own
# pinned checkout (the same tag as vtrux/wican's today, but read on its own).
DIAG_LOCAL="$(cd "$FW/test/diag_host" && $LOCAL_PY -B diag_host.py dir)"
[ -n "$DIAG_LOCAL" ] || { echo "no pinned vtrux/diag checkout (diag_host.py above)" >&2; exit 1; }
DIAG_ROOT="$(cd "$DIAG_LOCAL/../.." && pwd)"

# THE SYNC REPLACED WHAT IT SHIPPED (port step 1b acceptance, 2026-10-31), while the copy
# was kept between runs. tar only adds and overwrites, so a file the repo dropped stayed in
# ~/gi_host: at the first sync after 1b the shim folder still held 1a's mock/driver/twai.h
# and fake_twai.c, and firmware/main 1b's deleted can.c and 25 headers the repo no longer
# had, and the stale twai.h hid the fake's. Since 2026-12-17 the copy is made empty for
# each run (host_copy), so nothing stale can be in it, and the step that dropped each
# shipped folder before unpacking is gone with the kept copy.

# --mode=u+w (2026-11-23): the pinned shared checkouts are read-only (AGENTS.md), and tar
# carried that mode across, so the next sync's rm -rf of the kept copy's shared/ failed
# halfway. Every shipped file is writable in the copy, so its removal at the run's end works.
echo "--- sync $FW -> $HOST_COPY"
tar --mode=u+w -C "$FW" -czf - \
    $MAIN_HDRS \
    tools/bench/gi_diag.py \
    tools/bench/pins.json \
    tools/bench/canre_pin.py \
    tools/bench/gi_paths.py \
    firmware/main/gen_inhibit.c \
    firmware/main/gi_page.c \
    firmware/main/gi_inhibit_dev.c \
    test/gen_inhibit_shim \
    firmware/main/gen_inhibit_core.c \
    firmware/main/gi_signals.c \
    firmware/main/gi_intercept.c \
    firmware/main/gi_inhibit.c \
    firmware/main/gi_inhibit_module.c \
    firmware/main/gi_sched.c \
    firmware/main/gi_diag_table.c \
    test/gen_inhibit_sched \
    test/build_checks \
    test/diag_host \
    test/gen_inhibit_host/Makefile \
    test/gen_inhibit_host/README.md \
    test/gen_inhibit_host/host_runner.c \
    test/gen_inhibit_host/core_state.h \
    test/gen_inhibit_host/extract_probe.c \
    test/gen_inhibit_host/make_scenarios.py \
    test/gen_inhibit_host/from_capture.py \
    test/gen_inhibit_host/project_dir.py \
    test/gen_inhibit_host/run_tests.py \
    test/gen_inhibit_host/test_signals.py \
    test/gen_inhibit_host/invariants.py \
    test/gen_inhibit_host/passive_diff.py \
    test/gen_inhibit_host/fuzz_sequences.py \
    test/gen_inhibit_host/load_margin.py \
    test/gen_inhibit_host/spec_expect_check.py \
    test/gen_inhibit_host/bus_on_check.py \
    test/gen_inhibit_host/drained_check.py \
    test/gen_inhibit_host/gate_fix_check.py \
    test/gen_inhibit_host/first_trip_check.py \
    test/gen_inhibit_host/test_cfg_build_id.py \
    test/gen_inhibit_host/replay_stimulus_delta.py \
    test/gen_inhibit_host/golden \
    -C "$SHARED_ROOT" shared/wican shared/can_port shared/twai_port shared/state_copy \
    -C "$DIAG_ROOT" shared/diag \
    -C "$EXPORT_PARENT" diag_schemas \
    -C "$EXPORT_PARENT/core" tools/bench/gi_scratch_core.py tools/bench/gi_scratch_core.json \
      tools/bench/vtrux_pins tools/bench/vtrux_pins.json \
    -C "$CANRE_SCRATCH" --exclude=__pycache__ "canre/$CANRE_COMMIT" \
  | on_host "tar xzf - -C $HOST_CQ"

# project_dir.py WAS MISSING UNTIL 2026-10-26: from_capture.py,
# replay_stimulus_delta.py and test_signals.py import it, so none of them could run
# in ~/gi_host, and its replay files went stale. test_gi_host_run_list.py now checks that every module a
# shipped host .py imports from its own folder is shipped too.
#
# THE FOUR ABOVE run_tests.py WERE MISSING UNTIL 2026-09-26, and the way that
# fails is the reason the golden warning further up exists.
#
# run_tests.py does not invoke invariants.py, passive_diff.py,
# fuzz_sequences.py or load_margin.py -- they were run by hand on the remote, and
# since 2026-12-17 are run by --checks (the copy is gone when a run ends).
# They were not in this list, so they were whatever a previous session had left
# in ~/gi_host, while being edited here. Editing one locally and running it
# remotely then reports on the OLD file, and a pass is indistinguishable from a
# pass. Any new checker added beside run_tests.py belongs in this list on the
# same commit.
#
# AND AGAIN, 2026-10-12: spec_expect_check.py, bus_on_check.py and
# replay_stimulus_delta.py had been added beside run_tests.py without joining
# this list; drained_check.py was added the same day. All four are in it now,
# and the three spec judges run under --checks.

# The host and compiler every mode below builds with, first in the run's output
# (2026-10-24); the run stops here if either is missing.
on_host "bash -s" < "$(dirname "${BASH_SOURCE[0]}")/host_identity.sh"

# THE SCENARIOS, MADE IN THE COPY (2026-12-17): the modes that replay them first build the
# host runner and make them, the synthetic ones and the replays cut from RROOT's logs with
# the copy's canre, as baseline_host_run.sh does. A failure here stops the run.
PREP="${RX}${CX}cd $HOST_CQ/test/gen_inhibit_host && make -s && $PY make_scenarios.py && $PY replay_stimulus_delta.py --regen && "

case "$mode" in
  sync)
    on_host "ls -l firmware/main test/gen_inhibit_host | head -20"
    ;;
  # THE FOUR CHECKERS run_tests.py DOES NOT INVOKE, run in one place with their
  # exit codes propagated.
  #
  # They used to be run from memory, one ssh command at a time, and that is how
  # spec 5.1 item 5 ended up with no enforcement at all: load_margin.py always
  # exited 0 and nothing called it, so its margin was a table a person compared
  # by eye. Mutations that moved the boundary survived every suite. `set -e`
  # above means the first non-zero here stops the run.
  checks)
    on_host "${PREP}echo '--- invariants' && $PY invariants.py \
      && echo '--- passive_diff' && $PY passive_diff.py \
      && echo '--- fuzz_sequences' && $PY fuzz_sequences.py \
      && echo '--- load_margin (spec 5.1 item 5 gate)' && $PY load_margin.py \
      && echo '--- spec_expect_check (trip 6)' && $PY spec_expect_check.py \
      && echo '--- bus_on_check' && $PY bus_on_check.py \
      && echo '--- drained_check (gate condition 9)' && $PY drained_check.py \
      && echo '--- gate_fix_check (F2, F7, Q41)' && $PY gate_fix_check.py \
      && echo '--- first_trip_check (spec 7, Q148)' && $PY first_trip_check.py \
      && echo '--- test_cfg_build_id (0x7F3 build id, port step 0c)' && $PY test_cfg_build_id.py"
    ;;
  margin)
    on_host "${PREP}$PY load_margin.py $*"
    ;;
  # E1, the shim suite. Builds gen_inhibit.c, gen_inhibit_core.c and gi_sched.c on
  # the host against test/gen_inhibit_shim/mock, with can_port and twai_port (on its
  # fake) from the copy's shared/, so it needs the sync above to have carried main/ --
  # which it did not until 2026-09-26 -- and the shared folders (2026-10-31).
  #
  # CANRE AT THE PINNED COMMIT (the canre-pin step, 2026-10-26). from_capture.py takes
  # canre only through canre_pin.py, at the commit pins.json pins. In the copy (no git
  # there) that is the folder the sync shipped, <copy>/canre/<commit>, named by
  # CANRE_DIR (2026-12-04; before, the remote installed it into its own scratch/canre/).
  # --canre checks it on its own; --shim checks it before the build, since the
  # shim's long-arm stimulus is cut with from_capture.py; the modes that make the
  # scenarios set it for replay_stimulus_delta.py --regen. test_gi_host_run_env.py runs
  # the host commands.
  canre)
    on_host "${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check"
    ;;
  shim)
    on_host "${RX}${CX}$PY -B $HOST_CQ/tools/bench/canre_pin.py check && cd $HOST_CQ/test/gen_inhibit_shim && make -s clean && make -s WICANDIR=$HOST_CQ/shared/wican && ./shim_test && echo '--- the WiCAN Pro configuration (spec 12.4 Per board)' && ./shim_test_pro"
    ;;
  # The transmit-scheduler cases (spec 5.2 item 10's emulation half), against
  # fake_buf's calibrated buffer model. Needs main/gi_sched.c from the sync.
  sched)
    on_host "cd $HOST_CQ/test/gen_inhibit_sched && make -s clean && make -s && ./sched_test"
    ;;
  asan)
    on_host "${PREP}make -s clean && make -s asan && $PY run_tests.py $*"
    ;;
  signals)
    on_host "${RX}cd $HOST_CQ/test/gen_inhibit_host && make -s clean && make -s && $PY test_signals.py"
    ;;
  *)
    on_host "${PREP}$PY run_tests.py $*"
    # BLESSING HAPPENS IN THE COPY, SO THE GOLDENS HAVE TO COME BACK, and before the copy
    # goes (2026-12-17; until then by hand, with the retired --pull-goldens). The sync is
    # one-way and includes golden/, so goldens left in the copy would be lost, and the
    # next run would test the repo's old ones: a suite that "fails" on a build you just
    # made pass. That happened once, with the kept copy.
    case " $* " in
      *" --bless "*)
        echo "--- the blessed goldens, $HOST_COPY -> $FW"
        on_host "tar -C $HOST_CQ -czf - test/gen_inhibit_host/golden" | tar -C "$FW" -xzf -
        git -C "$FW" status --short test/gen_inhibit_host/golden | head -50
        ;;
    esac
    ;;
esac
