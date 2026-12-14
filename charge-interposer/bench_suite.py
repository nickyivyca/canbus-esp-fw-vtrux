"""The charge interposer's suites, for the shared chain runner.

    PYTHONPATH=<shared/bench> py -3.14 -B -m vtrux_bench.run plan \\
        --suite charge-interposer/bench_suite.py:emulated --settings <json>
    ... run [--group G]... [--check GLOB]... [--resume RUN_DIR]

<shared/bench> is the pinned one, `py -3.14 -B charge-interposer/shared_pin.py
where shared/bench` (port step 2a: the harness takes shared code only as the
tag charge-interposer/firmware/shared_pins.json pins, from its read-only
checkout ../shared-<tag>/). Loading this file refuses a vtrux_bench imported
from anywhere else (shared_pin.use_bench), so a run on another copy stops
before it starts. -B matters: bytecode in the checkout changes its R7 digest,
and the pin check then refuses it.

Tester, 2026-10-18 (reviewer's item: the chain runner and the baseline).
The checks as they stand at origin 7891a23 / src 36edf3e55552,
unshortened, closed loop at 1x (reviewer's ruling 1). Every check is one
of the evidence doc's checks; skipped ones name the spec item or ruling
that defers them.

Three suites on the one core (user's ruling, port plan "Two suites per
project", 2026-10-18):
  emulated  charge-interposer-emulated: no hardware, no lock. The builds,
            the host suites (host bridge, host unit, host diff, the
            Python logic tests), the 27 closed-loop sims at 1x and the
            capture-trace rebuild. The implementor's self-check; evidence
            when the tester runs it.
  bench     charge-interposer-bench: hardware only, holding the bench lock
            from start to finish: before the cutover the Holder line,
            taken and released by hand; under the bench log
            (settings.bench_lock_log) the runner takes and releases it
            itself. Refuses to start unless the newest emulated run is on
            the same code and matched its reference (Suite.requires).
            Its only board is the X2. The WiCAN (spec 9, "The WiCAN during
            interposer bench runs", user 2026-12-04, changed 2026-12-06:
            design B; wican_off.py) is a board of no group: the bench
            supply is its only power, so it is powered, and on USB, only
            while the supply's output is on. The suite is always an off
            run (Suite.supply = supply_plan, SupplyPlan(off=True):
            shared/bench supply_run.py, DEVICES-SPEC K8): the runner keeps
            the output off between checks and reads it back at the start,
            at each bench check's entry and end, and at the end. The X2's
            start and end hooks check that the supply reads off, that the
            WiCAN's USB IDs are not in sysfs, and that the vehicle segment
            carries no frame from its identifiers. A failed start check
            stops the bench (every group NOT-RUN); a failed end check is
            RELEASE NOT CONFIRMED. The drivers record --wican-state as
            wican_off.STATE_TEXT. A check that needs the WiCAN powered is
            a CaseOn check, Check.supply = WICAN_SUPPLY (12 V, 0.2 A): it
            turns the output on itself, loads its image over the WiCAN's
            USB, and before it ends turns the output off, reads that back
            and waits until the WiCAN is off USB. The CaseOn checks are
            group w-jammer's, the WiCAN jammer's bench checks
            (wican_test_images SPEC W13, wjam_checks); no check cycles
            the supply or has its own plan. The X2's end hook names the
            image they left on the WiCAN (wjam_image).
            The machine settings name the service: "supply": {"socket":
            ...}; without it the runner refuses the run before its take.
            The settings wican_mode and wican_state are retired with the
            usb and hold modes, and settings that name either are refused
            (wican_off.check_settings). The settings' wican_board names
            the WiCAN the bench carries (spec 9, user, 2026-12-10):
            "wican_v3", the OBD, or "wican_pro", the Pro, each with the
            steps above (the Pro takes the OBD's form: spec 9, user,
            2026-12-11); none, or another value, is refused
  harness   charge-interposer-harness: the tester's harness tests and
            mutants -- the checks that test the checks. Run when the
            harness changes.

Lanes (reviewer's ruling 3): madhouse-debian groups (m-*) and local groups
(l-*) are separate lanes. Local checks are class "build": idle priority and
one job while any wall-clock test runs on the host.

Where the m-* groups run, settings m_lanes_host (M_LANES_HOSTS):
  "madhouse" (the default; the Windows bench host NICKY-XPS) over ssh to
            hosts.madhouse, from the shipped git-less copy in its workroot
            ({work}/code, with CANRE_DIR and TWAI_FAKE_DIR naming the
            shipped canre and shared fake);
  "local"   on the bench host itself (madhouse-debian from port plan step
            3; user, 2026-11-11: "change to just run locally"), from the
            git worktree ({interposer_code}), nothing shipped, canre and
            the shared fake found as the l-* checks find them (the pinned
            install and checkout beside the worktree). Every group is then
            on host local, so the core runs them in one lane, one after
            another.

The X2's images: bridge (its idle-safe image, X2_IDLE_SAFE), witness,
truck, c12_bench, vport_bench, s3probe (X2_IDLE_UNSAFE marks the four not
safe to leave idle). s3probe, shared/twai_port T19's image, owns no bus at
boot, so identify reads its @HELLO, not 0x7F7 (2026-11-27). The interposer's images (port step 2a: ESP-IDF builds) are
taken from images_dir/<images_src>/<variant>/, as their build's
flasher_args.json gives them; each application's own descriptor must name
it (interposer_<variant>, version images_src, ESP-IDF v5.4.2), and
identify must read its build id, the ELF hash's first four bytes, back
(_interposer_image). In an acceptance run they are the list's own builds
instead (interposer_builds, from the build records: ACCEPT-SPEC A9), each
app's sha256 and descriptor ELF hash the record's. The two test images are
identified by their @HELLO and ELF sha256. witness_prerule, the pre-rule
witness build for b-prerule (M7 part (3)), is read the same way from the
setting prerule_builds ({"witness": an interposer_builds entry}), not
idle-safe; with no such setting the group's check is skipped.

Settings beyond the core's (see the NICKY-XPS settings JSON in reverse-it
interposer-firmware/): interposer_code,
images_dir, images_src, serial_port, madhouse_pio, "supply" (the bench
supply service), wican_board (the WiCAN the bench carries: "wican_v3" or
"wican_pro"; w-jammer and b-busoff load that board's jammer variants),
and wican_esptool_device's vid, pid and serial, for the
check that the WiCAN is not on USB (wican_off.py; wican_mode and
wican_state are refused). No CAN adapter is named in the settings:
each is opened by its canctl role (adapter_roles; shared/bench SPEC section
8, 2026-11-18), so pcan_channel and canchg_device are no longer read.
canchg_mode, with no setting: on Linux the run puts canchg in libusb mode
through canctl in the X2's start hook and back on gs_usb in its end hook,
each read back from canctl's role table. canx2_slcan, with
no setting: on Linux the X2's start hook detaches canx2 from the kernel's
SLCAN through canctl if it is attached, before the X2 is identified or
flashed. The diag DBC
is the git copy (paths.diag_dbc()); interposer_dbc is retired and refused
(bench_identify).

Every script a check runs is in this tree (port step 0, reviewer
2026-10-26): the bench drivers in bench_drivers/, the mutants and other
checks of the checks in harness_checks/, rebuild_capture_traces.py here.
Until then they ran from reverse-it's interposer-firmware/ folder (the
settings interposer_artifacts and reverse_it, now unread), and the run
record carried their digest as artifacts_sha256; the commit carries them
now. canre is the pinned install (canre_pin.py), shipped to madhouse.
canbench is the pinned can-tools commit's (can_tools_pin.py), and the bench
run records the pin, its folder and the clone it came from.
"""

import atexit
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shared_pin  # noqa: E402
# the pinned shared/bench, first on sys.path; a vtrux_bench from elsewhere
# already imported (the runner's own, if PYTHONPATH named another copy) is
# refused here
SHARED_BENCH = shared_pin.use_bench()

from vtrux_bench.run import (Check, Figure, Group, Image, KnownFail,  # noqa: E402
                             Result, Suite, Verdict)
from vtrux_bench.run.model import CaseOn, SupplyPlan  # noqa: E402
# The bench side's modules (bench_identify, canchg_mode, canx2_slcan,
# build_lookup, wican_off) are imported inside bench() and the functions
# only it calls, never here: loading this file for the emulated suite loads
# none of them, so the emulated suite's harness list leaves them out
# (accept_adapter.BENCH_SIDE, ACCEPT-SPEC A17; the charge-interposer
# reviewer, 2026-11-16).
import canre_pin  # noqa: E402
import can_tools_pin  # noqa: E402
import scratch_dir  # noqa: E402
# The ESP-IDF project's own inputs (port step 2a, Part B): every file of its
# one component, main/ (the sources, main/CMakeLists.txt and
# main/idf_component.yml), and the project root's build files. The board
# component and arduino-esp32 come in by dependencies.lock, which names
# their versions and hashes. Before 2a this was firmware/src plus
# build_identity.py's DIGEST_INPUTS (platformio.ini and the PlatformIO
# build scripts), all retired by Part B.
PRODUCT_MAIN = "main"
PRODUCT_ROOT_FILES = ("CMakeLists.txt", "sdkconfig", "dependencies.lock")


def product_files(root):
    """The interposer's product files in the tree at `root` (a clone root),
    for the runner's product digest (user 2026-10-20). The split is the
    component table's (reviewer, 2026-10-20): machine.py, plus the IDF
    project's inputs (PRODUCT_MAIN, PRODUCT_ROOT_FILES; .md files are
    notes, not inputs). Everything else -- the sims, run_scenario, pack.py,
    protocol.py, bus.py, replay.py, regress.py, tests -- is harness."""
    fw = os.path.join(root, "charge-interposer", "firmware")
    out = []
    for dirpath, dirs, files in os.walk(os.path.join(fw, PRODUCT_MAIN)):
        dirs.sort()
        for f in sorted(files):
            if not f.endswith(".md"):
                out.append(os.path.relpath(os.path.join(dirpath, f), root)
                           .replace(os.sep, "/"))
    for x in PRODUCT_ROOT_FILES:
        if os.path.exists(os.path.join(fw, x)):
            out.append("charge-interposer/firmware/" + x)
    out.append("charge-interposer/machine.py")
    return out

ROLE = "tester (charge-interposer)"

# The board scenarios: every run_scenario scenario except the two that are
# not runnable on a board as written (plan Step 4 run sheet, item 4) and
# three of spec 3's b1- scenarios (B1_ON_BOARD, below, adds the other two).
BOARD_SCENARIOS = [
    "charger-fault-stop", "charger-fault-stop-flow-first",
    "boot-mid-session", "restart-no-standby", "restart-after-standby",
    "hvil-before-flow-drop", "fault-during-override",
    "fault-during-override-flow-first", "override-ended-by-vcu",
    "repeat-superseded-by-vcu", "repeat-replaced-by-trip",
    "repeat-reset-by-pilot-step", "normal-full", "imbalanced-full",
    "evap-override", "evap-override-unplug", "evap-override-bms-fault",
    "evap-override-high-cell", "evap-override-high-cell-far",
    "evap-override-imbalanced", "evap-override-imbalanced-hold",
    "evap-override-above-ceiling", "evap-override-16a", "balance-hold",
    "charger-silence-after-trip",
]
NOT_ON_BOARD = ["evap-bypass", "hard-ceiling-failsafe"]
# The cases that force which input reaches the core first (run_scenario's
# forced_order premise) run on the board at two more phases of charger_sim's
# 400 ms status-page rotation, the injection moved by run_scenario's
# --fault-at-offset-s, so the order is shown across the rotation, not at
# whatever phase one run falls on (run 2a 0d0d: VOID by phase; the
# charge-interposer reviewer, 2026-11-07). The plain board.<case> is offset 0.
FORCED_ORDER_SCENARIOS = ["charger-fault-stop-flow-first",
                          "fault-during-override-flow-first"]
PHASE_OFFSETS_S = (0.13, 0.27)
# Spec 3, the arm delay against the VCU's start-up transient: the five b1-
# scenarios (the user's Q4 ruling, 2026-12-08: B1 runs only in the
# scenarios that ask for it; the charge-interposer reviewer's five cases,
# 2026-12-08). All five run in m-sims. The two that show the board's own
# 75 s decision, one termination and one takeover, also run on the board;
# the other three stay emulated only (the charge-interposer reviewer's
# answer 2, 2026-12-08). They join the board list after SIM_SCENARIOS is
# made, so m-sims keeps its order.
B1_SCENARIOS = ["b1-no-transient", "b1-normal-transient", "b1-long-transient",
                "b1-transient-accepted", "b1-transient-overridden"]
B1_ON_BOARD = ["b1-transient-accepted", "b1-transient-overridden"]
SIM_SCENARIOS = BOARD_SCENARIOS + NOT_ON_BOARD + B1_SCENARIOS
BOARD_SCENARIOS = BOARD_SCENARIOS + B1_ON_BOARD
# Spec 12 "9.1", simulator fidelity (the reviewer's design acceptance,
# 2026-12-08, step (2)): group m-fidelity, one check per behaviour, the
# models stepped in one process on a virtual clock (sim_fidelity_check.py,
# no bus, no wall clock), and fid-reference, which re-extracts the pinned
# captures and compares with sim_fidelity_ref.json.
FID_CHECKS = [("fid-startup-transient", "B1"), ("fid-stale-soc", "B2a"),
              ("fid-bms-reset", "B2b"), ("fid-hold-dither", "B3")]
# fid-charger-retry (B4) went on 2026-12-08: every retry in the captures is
# from the old charger, replaced 2026-05-03 (the user's Q3 ruling).

# Python tests in charge-interposer/ that run on madhouse (no pyserial).
# Tests of the product's logic (emulated suite):
LOGIC_PY_TESTS = [
    "test_machine.py", "test_trips.py", "test_invariants.py", "test_signals.py",
]
# Tests of the harness -- scorer, sims, capture pins, paths (harness suite):
HARNESS_PY_TESTS = [
    "test_released_into_hold.py", "test_repeat_bursts.py",
    "test_scorer_wiring.py", "test_hold_wire.py",
    "sims_test.py", "regress_offline_test.py", "capture_pins_test.py",
    "build_lookup_offline_test.py", "paths_test.py", "diag_cadence_test.py",
    "bus_gs_usb_test.py", "canre_pin_test.py", "can_tools_pin_test.py",
    "twai_fake_option_test.py", "scratch_dir_test.py", "scratch_run_test.py",
    "hw_mechanics_test.py", "serial_open_test.py", "adapter_roles_test.py",
    "wican_pin_test.py", "canchg_mode_test.py", "canx2_slcan_test.py",
    "kvaser_link_test.py", "bus_alloc_test.py",
    # 2026-11-21, after run 69d8: undefined and rebound names
    "harness_names_test.py",
    # 2026-12-08, spec 12 "9.1": the simulator fidelity measures and the
    # extractor's pins (the reviewer's design acceptance, step (1))
    "sim_fidelity_test.py",
    # step (4): each simulator mutant must FAIL its m-fidelity check
    "sim_fidelity_mutations.py",
    # spec 3, the b1- scenarios' judges (the user's Q4 ruling, 2026-12-08)
    "b1_scenarios_test.py",
]
# The ones of those also run with --can-fail, as <name>-canfail. One list
# for the harness suite and accept_adapter's catalogue, so they can't drift.
HARNESS_PY_CANFAILS = [
    "canre_pin_test.py", "can_tools_pin_test.py", "bus_gs_usb_test.py",
    "paths_test.py", "twai_fake_option_test.py", "scratch_dir_test.py",
    "scratch_run_test.py", "hw_mechanics_test.py", "serial_open_test.py",
    "adapter_roles_test.py", "wican_pin_test.py", "canchg_mode_test.py",
    "canx2_slcan_test.py", "kvaser_link_test.py", "bus_alloc_test.py",
    "harness_names_test.py",
    # 2026-11-23, after run e599: a new boot starts the state changes afresh
    "diag_cadence_test.py",
    # 2026-12-08, spec 12 "9.1" (step (1))
    "sim_fidelity_test.py",
    # 2026-12-08, spec 3's b1- scenarios
    "b1_scenarios_test.py",
]
MADHOUSE_PIO_PATH = "{madhouse_pio_dir}:/usr/local/bin:/usr/bin:/bin"
# settings m_lanes_host: where the m-* groups run (module docstring)
M_LANES_HOSTS = ("madhouse", "local")

# Images not safe to leave idle on the bench, and the X2's idle-safe image
# (shared/bench 2026.11.11.2: no end restore; an image marked
# idle_safe=False is replaced by its board's idle-safe image before the end
# release; user, 2026-11-11, SPEC section 6). The bridge is idle-safe by
# spec 2.3: while the charger is silent its vehicle port is listen-only and
# puts nothing on the vehicle segment, and its power-up round is bounded to
# 50 ms; the bench suite checks both on it (b-bridge powerup-round-noack,
# charger-silent; accepted at 2b, b467). The truck image differs from the
# bench build only by serial output (spec 9 C2b), so the same holds. The
# witness (the witness switch), c12_bench and vport_bench (bench targets
# outside the spec) have no such evidence, so they are marked; so is s3probe,
# shared/twai_port T19's measurement image (no bridge; 2026-11-27).
X2_IDLE_UNSAFE = ("witness", "c12_bench", "vport_bench", "s3probe")
X2_IDLE_SAFE = {"x2": "bridge"}

# Mutation / can-fail scripts in harness_checks/, run in the m-lanes: on
# madhouse from the shipped code (cwd {work}/code), or locally from the
# worktree (m_lanes_host local); each finds the code from its own place.
MADHOUSE_MUTANTS = [
    ("l2-mutations", ["bash", "harness_checks/l2_mutations.sh"]),
    # busoff-, rx-hook- and conformance-mutations retired 2026-12-02 with the
    # charger port's adoption: their subjects, test_mcp2515_busoff and this
    # project's own MCP2515 model, are gone; shared/mcp2515_port's VERIFICATION.md
    # (M10, the fake's tests, mutants and conformance sequence) covers them
    # load-order-mutations: hold-mutations until 2026-12-07, when
    # mcp2515_port M7's load rule replaced the same-identifier hold
    ("load-order-mutations", ["bash", "harness_checks/load_order_mutations.sh"]),
    ("tx-fail-banking-mutation", ["bash", "harness_checks/tx_fail_banking_mutation.sh"]),
    ("hold-cadence-gate-mutation", ["bash", "harness_checks/hold_cadence_gate_mutation.sh"]),
    ("rx-order-prefix-control", ["bash", "harness_checks/rx_order_prefix_control.sh"]),
    ("switch-discard-witness", ["@python", "harness_checks/switch_discard_witness.py"]),
    # 2026-12-05: host_bridge's board_io.h stand-in (the Arduino removal,
    # spec 9), its test shown able to fail
    ("board-io-host-mutations", ["@python", "harness_checks/board_io_host_mutations.py"]),
    ("monitor-6h-diff-canfail", ["@python", "harness_checks/monitor_6h_diff.py", "--can-fail"]),
    ("monitor-6h-diff-corrupt-pin", ["@python", "harness_checks/monitor_6h_diff.py", "--corrupt-pin"]),
]
MUTANT_JUDGES = {"monitor-6h-diff-corrupt-pin": "corrupt_pin_judge"}  # by name

# Bench drivers in bench_drivers/ with a --self-test (no hardware), run
# locally.
SELF_TESTS = [
    "bench_powerup_round", "bench_rx_order", "bench_charger_silent",
    "bench_innomaker_clock", "bench_switch_loss", "bench_switch_errors",
    "bench_switch_pending", "bench_vport", "bench_c12", "bench_flight_silence",
    "bench_usb_host", "bench_mcp_reset", "bench_hold12", "bench_topology",
    "bench_canbench_smoke", "keepalive_probe", "rx_proc", "klog_windows",
    "bench_boot_reset", "bench_boot_reset_fixture", "bench_coredump_readback",
    "reset_check", "bench_layer_check",
    # 2026-11-19, the charge-interposer reviewer's PCAN ruling 1
    # (bench_rate_feasibility's too, until it was retired with bench_pacer on
    # 2026-11-23, the reviewer's pace ruling)
    "reader_death",
    # 2026-11-23, the reviewer's pace ruling: the offer on can-tools' pace,
    # ended by time, and bench_charger_witness's offer and premise line
    "bench_offer", "bench_charger_witness",
    # 2026-11-28, stage (b) batch 1 step 3, check (c): no dominant error flag
    # in listen-only after a provoked error, the judge and its can-fail
    "bench_lom_errflag",
    # 2026-11-27 (PST), stage (b) batch 1 step 2: shared/twai_port T19 on
    # the S3, the commands with no gen-inhibit counterpart
    "bench_t19",
    # 2026-11-28 (PST), the reviewer's order: T19's txabort phases and m1-m3
    # through the pinned shared/twai_port probe_analysis/
    "bench_t19_probe",
    # 2026-12-02 (PST), the charger port's adoption: mcp2515_port M12 and
    # spec 2.3's restart sentence on the crash fixture (restart-stop)
    "bench_restart_stop",
    # 2026-12-02 (PST), the reviewer's item 4: spec 2.3's restart rule on
    # the vehicle side (veh-restart-stop)
    "bench_veh_restart_stop",
    # 2026-12-02 (PST), spec 2.3's watchdog time T: the bridge loop's
    # longest pass (loop-pass, a VALIDATION measurement)
    "bench_loop_pass",
    # 2026-12-05 (PST), the reviewer's item B: spec 9 "Bridge watchdog"
    # (watchdog)
    "bench_watchdog",
    # 2026-12-05 (PST), the reviewer's item 3 for the Arduino removal: spec
    # 8.3 on the board's ESP-IDF console (usb-lines)
    "bench_usb_lines",
    # 2026-12-07 (PST), spec 9 "Vehicle-side bus-off" (busoff-veh; the
    # reviewer's check form, 2026-12-07)
    "bench_busoff_veh",
    # 2026-12-07 (PST), M7 part (3): l3-order and l3-order-prerule (the
    # reviewer's design acceptance, 2026-12-07)
    "bench_l3_order",
]
# Bench drivers whose --can-fail runs their self-test against each of their
# MUTANTS (script_can_fail.py), run locally (test_script_coverage).
CAN_FAILS = [
    "bench_c12", "bench_mcp_reset", "bench_powerup_round", "bench_switch_loss",
    "bench_topology", "bench_usb_host", "bench_vport", "bench_hold12",
    "bench_canbench_smoke",
    # 2026-11-12, the reviewer's E3: the gs_usb stamp unwrapped
    "bench_charger_silent", "bench_rx_order",
    # 2026-11-13, the reviewer's Kvaser rulings (kvaser_link, rx_proc)
    "keepalive_probe", "rx_proc", "bench_switch_pending", "bench_switch_errors",
    "klog_windows",
    # 2026-11-18, tracker I: chip resets 0x15 with no boot panic, and its
    # bench can-fail's fixture build, flash and judging
    "bench_boot_reset", "bench_boot_reset_fixture",
    # 2026-11-18, the reviewer's follow-on to tracker I step 2: spec 9's core
    # dump read off over USB (coredump-readback)
    "bench_coredump_readback",
    # 2026-11-18, the reviewer's follow-on to the adapter roles: reset_check
    # takes the X2's port from --port (it was COM3 in the code)
    "reset_check",
    # 2026-11-19, the reviewer's bench-layer item: the hand-take bench check
    # of the harness's use of can-tools' bench_layer
    "bench_layer_check",
    # 2026-11-19, the charge-interposer reviewer's PCAN ruling 1: a PCAN
    # reader that dies is VOID, never judged on its rows (bench_rate_feasibility's
    # too, until it was retired on 2026-11-23)
    "reader_death",
    # 2026-11-23, the reviewer's pace ruling (bench_offer on can-tools' pace,
    # in place of bench_pacer) and sweep ruling on premise failures
    "bench_offer", "bench_charger_witness", "bench_innomaker_clock",
    # 2026-11-28, stage (b) batch 1 step 3, check (c)
    "bench_lom_errflag",
    # 2026-11-27 (PST), stage (b) batch 1 step 2, T19
    "bench_t19",
    # 2026-11-28 (PST), T19's txabort phases and m1-m3
    "bench_t19_probe",
    # 2026-12-02 (PST), restart-stop (mcp2515_port M12, spec 2.3)
    "bench_restart_stop",
    # 2026-12-02 (PST), veh-restart-stop (spec 2.3's restart rule, the
    # vehicle side; the reviewer's item 4)
    "bench_veh_restart_stop",
    # 2026-12-02 (PST), loop-pass (spec 2.3's watchdog time T)
    "bench_loop_pass",
    # 2026-12-05 (PST), watchdog (spec 9 "Bridge watchdog"; item B)
    "bench_watchdog",
    # 2026-12-05 (PST), usb-lines (spec 8.3 on the ESP-IDF console; the
    # Arduino removal's item 3)
    "bench_usb_lines",
    # 2026-12-07 (PST), busoff-veh (spec 9 "Vehicle-side bus-off")
    "bench_busoff_veh",
    # 2026-12-07 (PST), l3-order (M7 part (3))
    "bench_l3_order",
]
# A can-fail's timeout when it is not CAN_FAIL_TIMEOUT_S. bench_vport's ran
# past 3600 s in run 69d8 (2026-11-21) after 83 of its 149 mutants: about
# 25 s a self-test, 62 min for the whole run on 8b609320 (40e6's took
# 1,675 s); 7200 s is about twice that (the reviewer, 2026-11-21).
CAN_FAIL_TIMEOUT_S = 3600
CAN_FAIL_TIMEOUTS = {"bench_vport": 7200}

# bench_boot_reset (tracker I): chip resets per image, and the line the
# bridge and witness print at boot (spec 8.3's banner). 50 resets: the
# pre-fix bridge panicked on 22 of 22 (8b8e), 29 of 30 (b467) and 10 of 10
# (tracker I step 1) chip resets; about 5.4 s each.
BOOT_RESETS = 50
BANNER_LINE = "Vtrux charge interposer"

# Local scripts (they want pyserial or the Windows side).
EMULATED_LOCAL = [
    ("rebuild-capture-traces", ["{interposer_code}/rebuild_capture_traces.py"]),
]
# shared/bench's own tests (the decode identity, the chain runner), each run
# plain and with --can-fail (reviewer, 2026-10-22: no suite ran them).
# From port step 2a they are the pinned shared/bench's (SHARED_BENCH), which
# holds the acceptance runner's tests and scratch helpers too.
SHARED_BENCH_TESTS = [
    "test_accept_canfail.py", "test_accept_close.py", "test_accept_compile.py",
    "test_accept_hold.py",
    "test_accept_judge.py", "test_accept_list.py", "test_accept_record.py",
    "test_accept_remote.py", "test_accept_reuse.py", "test_accept_run.py",
    "test_accept_setup.py", "test_accept_suite_runs.py", "test_accept_trees.py",
    "test_bench_lock.py", "test_canfail_control.py", "test_canmain.py",
    "test_decode.py", "test_ota_outcome.py", "test_ota_policy.py",
    "test_ota_preflight.py", "test_ota_wire.py", "test_readonly_copy.py",
    "test_run_core.py", "test_run_supply.py",
    "test_scratch.py", "test_scratch_helper.py", "test_serial_dev.py",
    "test_supply.py", "test_vbus.py", "test_wican_http.py", "test_wifi.py",
    # the re-pin to 2026.12.05.2 (item V; the charge-interposer reviewer,
    # 2026-12-05): gen-inhibit's group (b) modules and their helpers
    "test_census.py", "test_console.py", "test_decode_names.py",
    "test_http_probe.py", "test_link_check.py", "test_pins.py",
    "test_serial_open.py", "test_vbus_open.py",
]
# The pinned shared/bench tests the harness does not run, each with why.
SHARED_BENCH_NOT_RUN = {
    # the charge-interposer reviewer, 2026-11-16 (re-pin to 2026.11.16.5):
    # it tests the shared test suite, not the runner's behaviour; it runs in
    # a shared/bench range's own control, and shared_pin's digest check
    # (from the re-pin to 2026.11.17.3, its R23 git check) catches a
    # dirtied checkout anyway
    "test_checkout_unchanged.py": "tests shared/bench's own test suite; "
                                  "run in the shared/bench range's control",
}

HARNESS_LOCAL = [
    # the bench host's own pinned canbench (madhouse has no clone and
    # opens no dongle): refuses if CAN_TOOLS_DIR is unset or the pin is
    # not installed and checked
    ("can-tools-pin-check", ["{interposer_code}/can_tools_pin.py", "check"]),
    # these read the pinned checkouts ../shared-<tag>/ beside the git
    # worktree (shared_pin, vtrux_tools.tools_dir), which madhouse's
    # shipped copy, with no git, doesn't have (harness run
    # charge-interposer-harness_20261103T175908_7d3c: all three refused there)
    ("shared-pin-test", ["{interposer_code}/shared_pin_test.py"]),
    ("shared-pin-test-canfail", ["{interposer_code}/shared_pin_test.py", "--can-fail"]),
    # diag schema 5 (spec 8.2, user 2026-11-23): the DBC's schema and hash,
    # the reserved fields, and the generated tables against the pinned
    # shared/diag generator; the check runs in the emulated suite (m-host)
    ("diag-schema-check-canfail",
     ["{interposer_code}/diag_schema_check.py", "--can-fail"]),
    ("refusal-pairs-test", ["{interposer_code}/refusal_pairs_test.py"]),
    ("refusal-pairs-test-canfail",
     ["{interposer_code}/refusal_pairs_test.py", "--can-fail"]),
    # the acceptance runner's "idf" build shell (accept_adapter.py), on the
    # bench host's own ESP-IDF export (export.ps1 on Windows, export.sh on
    # Linux from port plan step 3)
    ("idf-build-shell-test", ["{interposer_code}/fw_harness/idf_build_shell_test.py"]),
    ("idf-build-shell-test-canfail",
     ["{interposer_code}/fw_harness/idf_build_shell_test.py", "--can-fail"]),
    # spec 9 C2b's "differ only by the switch" (2a acceptance (h)), on
    # stand-in build folders: its judgments and its own can-fail
    ("variant-diff-self-test", ["{interposer_code}/fw_harness/variant_diff.py", "--self-test"]),
    # spec 8's "no LED" (2a acceptance (j)), on a stand-in build: its three
    # rules, its own can-fail and its control
    ("no-led-self-test", ["{interposer_code}/fw_harness/no_led.py", "--self-test"]),
    ("board-reset-test", ["{interposer_code}/board_reset_test.py"]),
    # the forced-order cases' premise and phase option (0041572d); until
    # 2026-11-08 scenario_scope_test.py, whose scope check against c15f8c05
    # was for port step 2a's re-run only
    ("forced-order-test", ["{interposer_code}/forced_order_test.py"]),
    ("forced-order-test-canfail",
     ["{interposer_code}/forced_order_test.py", "--can-fail"]),
    ("bench-suite-test", ["{interposer_code}/bench_suite_test.py"]),
    ("bench-suite-test-canfail",
     ["{interposer_code}/bench_suite_test.py", "--can-fail"]),
    ("bench-wican-test", ["{interposer_code}/bench_wican_test.py"]),
    ("bench-wican-test-canfail",
     ["{interposer_code}/bench_wican_test.py", "--can-fail"]),
    # the WiCAN's mode, usb or off, and off mode's checks (the reviewer,
    # 2026-11-29)
    ("wican-off-test", ["{interposer_code}/wican_off_test.py"]),
    ("wican-off-test-canfail",
     ["{interposer_code}/wican_off_test.py", "--can-fail"]),
    # script_can_fail's baseline run: an unmutated script that fails where
    # the mutants run makes every catch meaningless (2026-10-24)
    ("script-can-fail-test",
     ["{interposer_code}/bench_drivers/script_can_fail_test.py"]),
    ("rebuild-capture-traces-canfail",
     ["{interposer_code}/rebuild_capture_traces.py", "--can-fail"]),
    ("clause1-fall-mutations",
     ["{interposer_code}/harness_checks/clause1_fall_mutations.py"]),
    ("clause1-fall-mutations-canfail",
     ["{interposer_code}/harness_checks/clause1_fall_mutations.py", "--can-fail"]),
    ("bypass-diag-mutations",
     ["{interposer_code}/harness_checks/bypass_diag_mutations.py"]),
    ("e5-arming-controls", ["{interposer_code}/harness_checks/e5_arming_controls.py"]),
    ("clamp-frame-cases", ["{interposer_code}/harness_checks/clamp_frame_cases.py"]),
]

RETIRED_2A = (
    "retired at port step 2a: the PlatformIO build, its manifest and the "
    "build_check / digest_recheck_check family went with Part B "
    "(reviewer 2026-11-03, Q3); the IDF builds are 2a acceptance (h)")

# Spec 12 9.1 step (3): the models are in and the four fid- checks pass on
# them, so none is a KNOWN-FAIL.
EMULATED_KNOWN_FAILS = []
# l2.bridge-ok-veh-failed's KNOWN-FAIL went on 2026-12-05 (tester, item C of
# the charge-interposer reviewer's batch of 2026-12-04): spec 8.2 since the
# user's change of 2026-12-04 counts every frame the vehicle-side controller
# reports failed (twai_port T7 tx_failed), bridged or the board's own, and
# the case passes on charge-interposer/main 9f3a91e5 (479b4980) and later.
# l2.bridge-ok-switch-discard's KNOWN-FAIL went on 2026-12-02 (tester, with
# the bridge's T14 adoption, item 3): the bridge books the bridged frames a
# switch to listen-only holds (spec 2.4, stage (b), user 2026-11-28).
# b-vport/vport-listen-wrong-rate and its KNOWN-FAIL went on 2026-11-27
# (the reviewer, on the user's ruling): spec 9 leaves the wrong bit rate out
# of the listen-only cases.
# b-witness/switch-loss's KNOWN-FAIL went on 2026-12-05 (tester, the
# charge-interposer reviewer's item 2): spec 12 "2.3" (user, 2026-12-03) lets
# a switch lose 1 vehicle frame, and bench_switch_loss judges that allowance
# per switch, so its FAIL (2 or more at one switch) is not known.
BENCH_KNOWN_FAILS = []


# ---- judges -------------------------------------------------------------
def _lines(run, pat):
    rx = re.compile(pat)
    return [ln.strip() for ln in run.log_text().splitlines() if rx.search(ln)]


def script_judge(run):
    """Exit code 0 is PASS, unless the script printed VOID verdicts and no
    PASS one: then nothing was tested, and it is VOID (a25e: noread-boots
    printed three VOID boots and exited 0). Otherwise VOID if the script
    printed a VOID verdict (its premise was not met), else FAIL. FAIL /
    VOID lines go in the detail. A PASS's detail carries the script's last
    RESULT line, if it printed one (the reviewer's sweep ruling 1,
    2026-11-21: usb-host's result names its VOID boot count).

    Exit code 3 is the bench scripts' VOID exit, so it is VOID even with
    FAIL lines: those lines were measured on a failed premise and are put
    in the detail as not judged. FAIL comes only from exit code 1, so a
    KnownFail entry matches only a script's FAIL exit (the reviewer,
    2026-12-02: b-witness/switch-loss's VOID, rc 3, showed as KNOWN-FAIL in
    bench_item3_66b97fdd). Any other exit code (2: refused or usage; a
    signal) with no VOID line is ERROR."""
    if run.rc is None:
        return Result(Verdict.ERROR, detail="no exit code (killed)")
    fails = _lines(run, r"^\s*(FAIL|VOID)\b")
    voids = [ln for ln in fails if ln.startswith("VOID")]
    fail_only = [ln for ln in fails if ln.startswith("FAIL")]
    if run.rc == 0:
        if voids and not _lines(run, r"^\s*PASS\b"):
            return Result(Verdict.VOID, detail="rc=0 but every verdict "
                          "VOID: %s" % "; ".join(voids[:3]))
        res = _lines(run, r"^\s*RESULT:")
        return Result(Verdict.PASS, detail="rc=0" + ("; " + res[-1] if res else ""))
    if run.rc == 3:
        return Result(Verdict.VOID, detail="rc=3; %s" % "; ".join(
            voids[:3] + ["not judged: " + ln for ln in fail_only[:3]]))
    if voids and not fail_only:
        return Result(Verdict.VOID, detail="; ".join(voids[:3]))
    if run.rc != 1:
        return Result(Verdict.ERROR, detail="rc=%d, not a FAIL exit (1); %s"
                      % (run.rc, "; ".join(fails[:3])))
    return Result(Verdict.FAIL, detail="rc=%d; %s" % (run.rc, "; ".join(fails[:3])))


def recorded_judge(run):
    """A measurement with no pass/fail of its own (spec 9's 'measured'
    items): PASS means it ran to completion and recorded; the figures are
    in its outputs."""
    r = script_judge(run)
    if r.verdict == Verdict.PASS:
        r.detail = "recorded (rc=0); see the check's outputs"
    return r


def c12_judge(run):
    """bench_c12 --step all: the silicon transcript against the fake. It
    exits 1 whenever a DATASHEET line differs; with --step all, C9 is not
    run (it needs --charger-segment-alone and is its own check), so C9's
    DATASHEET line always reads absent. PASS = recorded, and no DATASHEET
    line outside C9 differs; the count of differing lines is a figure."""
    out = os.path.join(run.outdir, "%s.txt" % run.check.id)
    if not os.path.exists(out):
        return Result(Verdict.ERROR, detail="no transcript %s (rc=%s)"
                      % (os.path.basename(out), run.rc))
    text = open(out, encoding="utf-8", errors="replace").read()
    m = re.search(r"^--- against the fake .*?: (\d+) line\(s\) differ ---$",
                  text, re.M)
    if not m:
        return script_judge(run)
    block = text[m.end():].split("\n\n", 1)[0].splitlines()
    ds = [ln.strip() for ln in block if "<-- a DATASHEET line" in ln]
    bad = [ln for ln in ds if not ln.startswith("C9-")]
    figs = {"lines_differ": Figure(int(m.group(1)), ""),
            "datasheet_differ_outside_c9": Figure(len(bad), "")}
    if bad:
        return Result(Verdict.FAIL, figures=figs,
                      detail="DATASHEET line(s) differ: " + " | ".join(bad)[:300])
    return Result(Verdict.PASS, figures=figs,
                  detail="recorded; %s line(s) differ from the fake, no "
                         "DATASHEET line outside C9" % m.group(1))


# bench_switch_pending (spec 2.3 / 2.4; the charge-interposer reviewer's
# ruling for port step 2b, 2026-11-08): the frames still queued toward the
# vehicle at a switch to listen-only are discarded by the teardown and not
# reported (spec 2.4; spec 12's 2.3 entry), so in NOACK they show as
# unaccounted, at most the transmit queue the interposer configures (32,
# spec 2.4) plus the frame in the transmit buffer.
SWITCH_PENDING_NOACK_MAX = 32 + 1
SP_RESULT_RE = re.compile(r"^RESULT: unaccounted NOACK (-?\d+), ACK (-?\d+)\s*$", re.M)
SP_PHASE_RE = re.compile(r"^phase (NOACK|ACK): \d+ charger frames sent")
SP_DELTAS_RE = re.compile(r"^\s*deltas (\{.*\})\s*$")
SP_FIGURES = ("veh_tx", "bridge", "drained", "switches")


def switch_pending_judge(run):
    """bench_switch_pending's out file, judged (it exits 0 whenever it ran):
    FAIL if the RESULT line is missing, if ACK's unaccounted count is not 0,
    if NOACK's is outside 0..SWITCH_PENDING_NOACK_MAX, or if in either phase
    the bridge= delta exceeds the veh tx= delta (bridge= counts a subset of
    the vehicle send failures, spec 2.4), or a phase's deltas are missing.
    Figures, for the run-records comparer: both unaccounted counts and each
    phase's veh_tx, bridge, drained and switches deltas."""
    import ast
    if run.rc is None:
        return Result(Verdict.ERROR, detail="no exit code (killed)")
    out = os.path.join(run.outdir, "%s.txt" % run.check.id)
    if not os.path.exists(out):
        return Result(Verdict.ERROR, detail="no out file %s (rc=%s)"
                      % (os.path.basename(out), run.rc))
    text = open(out, encoding="utf-8", errors="replace").read()
    # a phase whose Kvaser link was not as it needs (bench_switch_pending's
    # phase_link, 2026-11-13): not run, so not judged
    voids = [ln.strip() for ln in text.splitlines() if ln.startswith("VOID:")]
    if voids:
        return Result(Verdict.VOID, detail="; ".join(voids[:2]))
    deltas, cur = {}, None
    for ln in text.splitlines():
        m = SP_PHASE_RE.match(ln)
        if m:
            cur = m.group(1)
            continue
        m = SP_DELTAS_RE.match(ln)
        if m and cur and cur not in deltas:
            try:
                deltas[cur] = ast.literal_eval(m.group(1))
            except (ValueError, SyntaxError):
                pass
    figs, bad = {}, []
    res = SP_RESULT_RE.findall(text)
    if len(res) != 1:
        bad.append("%d RESULT line(s), not 1" % len(res))
    else:
        noack, ack = int(res[0][0]), int(res[0][1])
        figs["unaccounted_noack"] = Figure(noack, "")
        figs["unaccounted_ack"] = Figure(ack, "")
        if ack != 0:
            bad.append("ACK: %d unaccounted, not 0" % ack)
        if not 0 <= noack <= SWITCH_PENDING_NOACK_MAX:
            bad.append("NOACK: %d unaccounted, outside 0..%d"
                       % (noack, SWITCH_PENDING_NOACK_MAX))
    for ph in ("NOACK", "ACK"):
        d = deltas.get(ph)
        if not isinstance(d, dict) or not all(isinstance(d.get(k), int)
                                              for k in SP_FIGURES):
            bad.append("%s: no deltas line with %s" % (ph, ", ".join(SP_FIGURES)))
            continue
        for k in SP_FIGURES:
            figs["%s_%s" % (ph.lower(), k)] = Figure(d[k], "")
        if d["bridge"] > d["veh_tx"]:
            bad.append("%s: bridge= rose %d, more than veh tx= (%d)"
                       % (ph, d["bridge"], d["veh_tx"]))
    if bad:
        return Result(Verdict.FAIL, figures=figs, detail="; ".join(bad)[:300])
    return Result(Verdict.PASS, figures=figs,
                  detail="unaccounted NOACK %d (0..%d), ACK 0"
                  % (figs["unaccounted_noack"].value, SWITCH_PENDING_NOACK_MAX))


HB_LIST_RE = re.compile(r"^host_bridge tests \((\d+)\): ?(.*)$", re.M)
HB_CLOSE_RE = re.compile(r"^run\.sh: (\S+) exit (\d+)$", re.M)
# Tests run.sh runs one process per case, other than test_l2_bridge (whose
# cases are sub-results of their own), with the tag of their "--- <tag>: <case>
# ---" opening line. Each prints "<test>[<case>]: all checks OK" per case and
# no whole-test line (test_order_witness since the charger port's adoption).
HB_CASED = {"test_order_witness": "order witness"}


def _hb_list(text):
    """run.sh's own test list, read from its output: (tests, None), or
    ([], why) when the list is missing, printed more than once, empty, has
    a name that is not a test, a name twice, or a count that is not its
    number of names."""
    found = HB_LIST_RE.findall(text)
    if not found:
        return [], "no test list: run.sh printed no 'host_bridge tests (N): ...' line"
    if len(found) > 1:
        return [], "%d test lists: run.sh prints one" % len(found)
    n, names = int(found[0][0]), found[0][1].split()
    if not names:
        return [], "an empty test list: nothing to judge"
    bad = [x for x in names if not re.match(r"^test_\w+$", x)]
    if bad:
        return [], "not a test name in the list: %s" % " ".join(bad)
    dup = sorted(set(x for x in names if names.count(x) > 1))
    if dup:
        return [], "listed twice: %s" % " ".join(dup)
    if n != len(names):
        return [], "the list counts %d but names %d" % (n, len(names))
    return names, None


def host_bridge_judge(run):
    """host_bridge/run.sh: one sub-result per test, and per test_l2_bridge
    case. The tests are the list run.sh printed (tester, 2026-11-08, the
    charge-interposer reviewer's follow-up (B) after port step 2a; until
    then the judge's own checkout's test_*.cpp). ERROR, the test-list
    sub-result: no list, more than one, an empty one, a name twice, a count
    that is not its number of names (and then every result is unlisted). ERROR:
    a result line for a test not in the list; a listed test with no closing
    line ("run.sh: <test> exit <rc>" or "<test> DID NOT BUILD"), or with
    more than one; a test that did not build; an L2 case that opened (---
    l2: X ---) but never closed. A listed test that closed: PASS on exit 0
    with its "all checks OK" line, otherwise FAIL. A test in HB_CASED:
    PASS on exit 0 with at least one case opened and each opened case's
    "<test>[<case>]: all checks OK" line, otherwise FAIL. An L2 case with no
    failure and "N check(s) not judged in <case>" (a check whose premise did
    not hold; the charge-interposer reviewer, 2026-12-05) is VOID, with its
    NOT JUDGED lines as the detail."""
    text = run.log_text()
    out = []
    tests, why = _hb_list(text)
    out.append(Result(Verdict.ERROR, "test-list", detail=why) if why else
               Result(Verdict.PASS, "test-list", detail="%d test(s) listed by run.sh: %s"
                      % (len(tests), " ".join(tests))))
    closes = {}
    for t, rc in HB_CLOSE_RE.findall(text):
        closes.setdefault(t, []).append(int(rc))
    built_not = set(re.findall(r"^(test_\w+) DID NOT BUILD$", text, re.M))
    named = set(re.findall(r"^(test_\w+): all checks OK", text, re.M)) | built_not \
        | set(closes)
    for t in ("test_l2_bridge",) + tuple(HB_CASED):
        if re.search(r"^%s\[" % t, text, re.M):
            named.add(t)
    for t in sorted(named - set(tests)):
        out.append(Result(Verdict.ERROR, t, detail="not listed: a result line for a "
                          "test run.sh's list does not name"))
    pin = "capture pin: l3_stimulus.txt matches its pin" in text
    out.append(Result(Verdict.PASS if pin else Verdict.FAIL, "capture-pin",
                      detail="pin line %s" % ("present" if pin else "MISSING")))
    opened = re.findall(r"^--- l2: (\S+) ---", text, re.M)
    passed = set(re.findall(r"^test_l2_bridge\[(\S+?)\]: all checks OK", text, re.M))
    failed = dict((c, n) for n, c in re.findall(r"^(\d+) failure\(s\) in (\S+)",
                                                text, re.M))
    unjudged = dict((c, n) for n, c in re.findall(
        r"^(\d+) check\(s\) not judged in (\S+)", text, re.M))
    for c in opened:
        body = text.split("--- l2: %s ---" % c, 1)[1].split("\n--- l2:", 1)[0]
        if c in passed:
            out.append(Result(Verdict.PASS, "l2." + c, detail="all checks OK"))
        elif c in failed:
            fl = [ln for ln in body.splitlines() if ln.startswith("FAIL")]
            out.append(Result(Verdict.FAIL, "l2." + c, detail="%s failure(s): %s"
                              % (failed[c], " | ".join(fl)[:300])))
        elif c in unjudged:
            # A check whose premise did not hold (test_l2_bridge's
            # notJudged(); the charge-interposer reviewer, 2026-12-05):
            # VOID, the runner's verdict for not judged, never PASS.
            nj = [ln for ln in body.splitlines() if ln.startswith("NOT JUDGED")]
            out.append(Result(Verdict.VOID, "l2." + c, detail="%s check(s) not "
                              "judged: %s" % (unjudged[c], " | ".join(nj)[:300])))
        else:
            out.append(Result(Verdict.ERROR, "l2." + c,
                              detail="case opened but never reported"))
    for t in tests:
        rcs = closes.get(t, [])
        if t in built_not:
            out.append(Result(Verdict.ERROR, t, detail="did not build"))
        elif not rcs:
            out.append(Result(Verdict.ERROR, t, detail="no result: listed, but run.sh "
                              "printed no closing line for it"))
        elif len(rcs) > 1:
            out.append(Result(Verdict.ERROR, t, detail="%d closing lines: run.sh "
                              "prints one" % len(rcs)))
        elif t == "test_l2_bridge":
            if rcs[0] != 0 and not any(c in failed for c in opened) \
                    and all(c in passed for c in opened):
                # every case reported OK, yet the test exited non-zero
                out.append(Result(Verdict.FAIL, t, detail="exit %d with every "
                                  "case OK" % rcs[0]))
        elif t in HB_CASED:
            cases = re.findall(r"^--- %s: (\S+) ---" % re.escape(HB_CASED[t]),
                               text, re.M)
            ok = set(re.findall(r"^%s\[(\S+?)\]: all checks OK" % t, text, re.M))
            notok = [c for c in cases if c not in ok]
            if rcs[0] == 0 and cases and not notok:
                out.append(Result(Verdict.PASS, t, detail="%d case(s), each with "
                                  "its 'all checks OK' line" % len(cases)))
            else:
                out.append(Result(Verdict.FAIL, t, detail="exit %d, %d case(s) "
                                  "opened, without an 'all checks OK' line: %s" % (
                                      rcs[0], len(cases), " ".join(notok) or "-")))
        elif rcs[0] == 0 and re.search(r"^%s: all checks OK" % t, text, re.M):
            out.append(Result(Verdict.PASS, t, detail="all checks OK"))
        else:
            ok = bool(re.search(r"^%s: all checks OK" % t, text, re.M))
            out.append(Result(Verdict.FAIL, t, detail="exit %d, %s" % (
                rcs[0], "its 'all checks OK' line too" if ok else
                "no 'all checks OK' line")))
    if "test_l2_bridge" in tests and len(opened) < 35:
        out.append(Result(Verdict.FAIL, "l2.population",
                          detail="only %d L2 cases ran; 35 at the baseline"
                          % len(opened)))
    return out


def corrupt_pin_judge(run):
    """monitor_6h_diff.py --corrupt-pin flips each expected trace pin; its
    documented outcome is both pin checks FAILING (exit 1) while both
    machine.cpp replays still read IDENTICAL. PASS is exactly that."""
    if run.rc is None:
        return Result(Verdict.ERROR, detail="no exit code (killed)")
    fails = _lines(run, r"^\s*FAIL\b")
    pin = [ln for ln in fails if "do NOT match their pins" in ln]
    other = [ln for ln in fails if ln not in pin]
    same = _lines(run, r"^\s*ok\s+\S+ on machine\.cpp: IDENTICAL")
    if run.rc == 1 and len(pin) == 2 and not other and len(same) == 2:
        return Result(Verdict.PASS, detail="both corrupted pins caught; both "
                      "replays IDENTICAL")
    return Result(Verdict.FAIL, detail="rc=%s, %d pin FAIL(s) (want 2), "
                  "%d other FAIL(s), %d IDENTICAL (want 2)%s" % (
                      run.rc, len(pin), len(other), len(same),
                      ("; " + other[0][:100]) if other else ""))


def scenario_judge(run):
    """run_scenario.py: its final '-> PASS' / '-> FAIL' line. '-> NOT
    EXERCISED' (a forced_order premise that did not hold, ACCEPT-SPEC A11) is
    VOID, the runner's verdict for a case not judged: never PASS or FAIL (the
    charge-interposer reviewer, 2026-11-07)."""
    v = _lines(run, r"^\s*-> (PASS|FAIL|NOT EXERCISED)")
    if not v:
        return Result(Verdict.ERROR, detail="no '-> PASS/FAIL' line (rc=%s)" % run.rc)
    if "-> NOT EXERCISED" in v[-1]:
        return Result(Verdict.VOID, detail="NOT EXERCISED: " + v[-1].split(
            "-> NOT EXERCISED", 1)[1].strip(" (")[:240])
    fails = _lines(run, r"^\s*(FAIL|VOID)\b")
    if "-> PASS" in v[-1] and run.rc == 0:
        return Result(Verdict.PASS, detail=v[-1][:120])
    return Result(Verdict.FAIL, detail="%s; %s" % (v[-1][:80], "; ".join(fails[:3])))


# ---- images -------------------------------------------------------------
# The X2 the esptool flasher must find on the port before it writes
# (methodology, 2026-10-20: a chip_id mismatch writes nothing, and an image
# that names no chip is refused). The repo is public, so the MAC is never a
# literal here: it comes from the local, unpublished settings (x2_mac); the
# WiCAN is an ESP32-C3.
X2_CHIP_TYPE = "ESP32-S3"


def _x2_chip(settings):
    return {"type": X2_CHIP_TYPE, "mac": settings.get("x2_mac")}


# shared/boards B10 (user, 2026-12-12; the charge-interposer reviewer,
# 2026-12-13): a USB load writes the board's own bootloader.bin at 0x0,
# never the image's build's. The pinned core flasher writes it from the
# pinned checkout's shared/boards/<board>/, and refuses an image with no
# params["board"] or with a file of its own at 0x0. So every X2 image
# gives the board, and no file at 0x0. The runner's bootloader check
# (B11, Engine.start_boot_check) reads 0x0 of the X2 at the run's start
# from the same params.
X2_BOARD = "x2"
X2_LOAD_OFFS = ("0x8000", "0xe000", "0x10000")


def _x2_params(files, settings, md5=None):
    """An X2 image's esptool params: its files (none at 0x0), their md5s
    when given, the board's shared/boards name and its chip."""
    p = {"files": [[o, f] for o, f in files], "board": X2_BOARD,
         "chip": _x2_chip(settings)}
    if md5 is not None:
        p["md5"] = md5
    return p


# The interposer's images are built with ESP-IDF v5.4.2 (user, 2026-11-03);
# the bench's own test images (c12_bench, vport_bench) stay on v5.4.1
# (reviewer, 2026-11-03), so _idf_image does not check this.
INTERPOSER_IDF = "v5.4.2"


def _md5(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def _interposer_dir(variant, settings):
    """The folder _interposer_image flashes the variant from: the acceptance
    build's dir, else images_dir/<images_src>/<variant>/; None if neither
    is set (2026-12-02: restart-stop restores the group's bridge from it)."""
    pin = (settings.get("interposer_builds") or {}).get(variant)
    if pin:
        return pin["dir"]
    if settings.get("images_dir") and settings.get("images_src"):
        return os.path.join(settings["images_dir"], settings["images_src"], variant)
    return None


def _interposer_image(variant, settings, hello=None):
    """An ESP-IDF image of the interposer (port step 2a), from the folder
    images_dir/<images_src>/<variant>/, which holds the build's
    flasher_args.json and the files it names at their paths (the build's
    bootloader, partition table, otadata and application). Flashed as
    flasher_args.json gives them, otadata included (the build's
    ota_data_initial.bin, not PlatformIO's boot_app0.bin), except the
    build's own bootloader: no file at 0x0 is loaded, and the image names
    the board, "x2", whose bootloader.bin the core writes there
    (shared/boards B10; X2_BOARD). The build's files other than 0x0 must
    be the X2's partition table, otadata and app (X2_LOAD_OFFS); a 0x0
    file in flasher_args.json is neither required nor loaded.

    The identity is the application's own descriptor (spec 8.2): its
    project name must be interposer_<variant>, its version the folder's
    images_src (ESP-IDF's git describe of the commit; never -dirty), its
    ESP-IDF INTERPOSER_IDF, and identify must read the first four bytes of
    its ELF hash back from 0x7F7. A folder that does not say so is refused
    when the suite is built, before anything is flashed.

    In an acceptance run (shared/bench ACCEPT-SPEC A9, the list's
    images_from) the settings carry interposer_builds, {variant: {"dir",
    "build", "elf_sha256", "app_sha256"}}, from the build records the
    acceptance runner wrote (accept_adapter.suite_settings), and the images
    are the list's own builds, read from their build folders: a variant
    none of them gives is refused. The version is then the build's own (any
    but -dirty), and the record pins the bytes instead: the app's sha256
    must be the record's, and its descriptor's ELF hash the record's ELF
    sha256, so the bytes flashed, and the build id identify reads back,
    are those of the build the acceptance record names (the
    charge-interposer reviewer, 2026-11-04). The image's note names the
    build and its ELF sha256, for the nested run's record.

    With hello (the s3probe variant, shared/twai_port T19's image, which
    owns no bus at boot and so sends no 0x7F7), identify reads the image
    from its @HELLO line instead: the expect is "<hello>:<ELF sha256>", as
    bench_identify.read_hello gives it (2026-11-27)."""
    import build_lookup
    builds = settings.get("interposer_builds")
    pin = None
    if builds is not None:
        pin = builds.get(variant)
        if not pin:
            raise ValueError("the bench suite flashes the %s image, and no build of the "
                             "acceptance list gives it (its images_from gives %s)"
                             % (variant, ", ".join(sorted(builds)) or "none"))
        src, d = None, pin["dir"]
    else:
        src = settings["images_src"]
        d = os.path.join(settings["images_dir"], src, variant)
    fa_path = os.path.join(d, "flasher_args.json")
    with open(fa_path, encoding="utf-8") as f:
        fa = json.load(f)
    app_rel = (fa.get("app") or {}).get("file")
    files = sorted(((off, os.path.join(d, *rel.split("/")))
                    for off, rel in (fa.get("flash_files") or {}).items()
                    if int(off, 16) != 0),
                   key=lambda x: int(x[0], 16))
    if set(o for o, _p in files) != set(X2_LOAD_OFFS):
        raise ValueError("%s: flash_files other than 0x0 at %s, not the X2's "
                         "partition table, otadata and app (%s)"
                         % (fa_path, sorted(o for o, _p in files),
                            sorted(X2_LOAD_OFFS)))
    app = os.path.join(d, *(app_rel or "?").split("/"))
    if dict(files).get("0x10000") != app:
        raise ValueError("%s: its app is not the file at 0x10000" % fa_path)
    desc = build_lookup.app_desc_of_bin(app)
    if desc is None:
        raise ValueError("%s is not an ESP-IDF application image" % app)
    project = "interposer_%s" % variant
    for what, got, want in (("project name", desc["project_name"], project),
                            ("version", desc["version"], src),
                            ("ESP-IDF", desc["idf_ver"], INTERPOSER_IDF)):
        if want is not None and got != want:
            raise ValueError("%s: its %s is %r, not %r" % (app, what, got,
                                                          want))
    sha = desc["elf_sha256"]
    build_note = ""
    if pin is not None:
        if desc["version"].endswith("-dirty"):
            raise ValueError("%s: its version %r is a dirty tree's"
                             % (app, desc["version"]))
        if _sha256(app) != pin["app_sha256"]:
            raise ValueError("%s: its sha256 is not build %s's record's (%s)"
                             % (app, pin["build"], pin["app_sha256"][:16]))
        if sha != pin["elf_sha256"]:
            raise ValueError("%s: its descriptor's ELF hash %s is not build %s's "
                             "ELF sha256 %s" % (app, sha[:16], pin["build"],
                                                pin["elf_sha256"][:16]))
        build_note = "; list build %s, ELF sha256 %s" % (pin["build"],
                                                         pin["elf_sha256"])
    expect = "%s:%s" % (hello, sha) if hello else sha[:8]
    return Image(variant, "esptool", board="x2", expect=expect,
                 params=_x2_params(files, settings,
                                   md5={p: _md5(p) for _o, p in files}),
                 note="%s %s, %s, ELF %s%s" % (project, desc["version"],
                                               desc["idf_ver"], sha[:16], build_note))


def _idf_image(name, settings):
    d = os.path.join(settings["images_dir"], "idf", name)
    elf = os.path.join(d, "%s.elf" % name)
    with open(elf, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    # B10: the folder's bootloader.bin is not loaded; the board's is
    return Image(name, "esptool", board="x2", expect="%s:%s" % (name, sha),
                 params=_x2_params(
                     [["0x8000", os.path.join(d, "partition-table.bin")],
                      ["0x10000", os.path.join(d, "%s.bin" % name)]], settings),
                 note="ELF %s" % sha[:8])


# ---- staging for madhouse -----------------------------------------------
_STAGED = {}                # commit -> its gitb folder, in this process


def _remove_at_exit(path):
    """scratch_dir.remove(path) when this process exits."""
    atexit.register(scratch_dir.remove, path)


def _stage_git_bundle(code):
    """A git bundle of the clone's HEAD, for build-check on madhouse
    (build_check_in_clone.py): the shipped copy has no .git, and a build
    there gets no manifest row (e7d4, 2026-10-19). -> (dir, full commit).
    The bundle goes in gitb/ of a scratch_dir run folder that this
    process owns, scratch/cih/runner-stage/<pid>-<rand>/, made once per
    commit and removed when
    the process exits: the runner ships it from there when the m-build
    group starts, so it lives as long as the run. A folder a killed
    run left is pruned by the next one. Never the system temp folder
    (AGENTS.md; reviewer, 2026-10-31: 170 MB there after one day). A
    bundle takes under a second to make, so none is kept between runs."""
    import subprocess
    repo = os.path.dirname(code)
    commit = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"],
                            capture_output=True, text=True,
                            check=True).stdout.strip()
    if commit in _STAGED:
        return _STAGED[commit], commit
    run = scratch_dir.make("runner-stage")
    _remove_at_exit(run)
    d = os.path.join(run, "gitb")
    os.makedirs(d)
    subprocess.run(["git", "-C", repo, "bundle", "create",
                    os.path.join(d, "repo.bundle"), "HEAD"],
                   capture_output=True, check=True)
    _STAGED[commit] = d
    return d, commit


def can_tools_info():
    """The can-tools pin the bench's canbench comes from (pins.json, beside
    canre's; user ruling 2026-10-30, via the reviewer): its repo and
    commit, the folder can_tools_pin.py wrote that commit's canbench/ to,
    and the clone at CAN_TOOLS_DIR it came from, once the folder passes
    the pin's checks. The clone's own HEAD plays no part. A pin that fails
    its checks, or CAN_TOOLS_DIR unset, is recorded as the refusal, with
    the pin still named; the checks that open a dongle other than gs_usb
    then refuse with it themselves."""
    p = can_tools_pin.pin()
    out = {"repo": p["repo"], "commit": p["commit"]}
    try:
        clone = can_tools_pin.clone()
        out["folder"] = can_tools_pin.verify(can_tools_pin.folder(p), p, clone)
        out["clone"] = clone
    except can_tools_pin.CanToolsPinError as e:
        out["error"] = str(e)
    return out


NOT_READ = "not read: "


def toolchain_identity(settings):
    """The toolchain the emulated suite builds and runs with, for ACCEPT-SPEC
    A17: no build environment pin exists, so its identities are recorded
    instead, and a reused emulated run needs them unchanged (the
    charge-interposer reviewer, 2026-11-16). {"gcc --version": its first
    line, "python sys.version": the version string of the host's python
    from the settings (hosts.local.python)}, read on this host, where the
    m-* groups build and run when m_lanes_host is "local". Each run's
    code_info records it as harness_identity, and accept_adapter's
    harness_identity reads it again at an acceptance's start. A string
    that could not be read starts with NOT_READ (so does each one when the
    m-* groups run on another host), and the adapter refuses a reuse on
    it."""
    import subprocess
    host = settings.get("m_lanes_host", "madhouse")
    if host != "local":
        why = NOT_READ + "the m-* groups run on host %s" % host
        return {"gcc --version": why, "python sys.version": why}

    def out(argv, first):
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError) as e:
            return NOT_READ + "%s: %s" % (argv[0], e)
        text = (r.stdout or "").strip()
        if r.returncode or not text:
            return NOT_READ + "%s: rc %s %s" % (argv[0], r.returncode,
                                               (r.stderr or "").strip()[:200])
        return text.splitlines()[0] if first else text
    py = list(((settings.get("hosts") or {}).get("local") or {}).get("python")
              or [sys.executable])
    return {"gcc --version": out(["gcc", "--version"], True),
            "python sys.version": out(py + ["-c", "import sys; sys.stdout.write(sys.version)"],
                                      False)}


# ---- check builders -----------------------------------------------------
class _Build:
    """The check builders and shared pieces the three suites use."""

    def __init__(self, settings):
        self.settings = settings
        self.code = settings["interposer_code"]
        # madhouse gets the pinned canre this host checked, beside the code
        # (canre_pin.py: CANRE_DIR names it in a copy with no git, and the
        # same checks run there before any import).
        canre = canre_pin.folder()
        canre_pin.verify(canre)
        # and the shared/ of the pinned twai_port's checkout (port step 2b):
        # host_bridge builds on its twai_port/test fake, with its twai_port
        # and can_port, so both pins are checked here (shared_pin.folder,
        # the R7 digest) and are the firmware's versions (idf-match); madhouse
        # has no checkout, so TWAI_FAKE_DIR names the shipped copy's fake
        shared_pin.idf_match()
        twai_port = shared_pin.folder("shared/twai_port")
        can_port = shared_pin.folder("shared/can_port")
        shared = os.path.dirname(twai_port)
        if os.path.normcase(os.path.dirname(can_port)) != os.path.normcase(shared):
            raise shared_pin.SharedPinError(
                "the pinned shared/twai_port (%s) and shared/can_port (%s) are not one "
                "checkout's" % (twai_port, can_port))
        self.ship = {"code": self.code, "canre": canre, "shared": shared}
        # where the m-* groups run (the docstring's "Where the m-* groups run")
        self.m_host = settings.get("m_lanes_host", "madhouse")
        if self.m_host not in M_LANES_HOSTS:
            raise ValueError("settings m_lanes_host is %r, not one of %s"
                             % (self.m_host, ", ".join(M_LANES_HOSTS)))
        if self.m_host == "local":
            self.m_ship = None
            self.m_cwd = "{interposer_code}"
            self.mad_env = {"INTERPOSER_CODE": "{interposer_code}",
                            "L3_STIMULUS": "{madhouse_artifacts}/l3_stimulus.txt"}
        else:
            self.m_ship = self.ship
            self.m_cwd = "{work}/code"
            self.mad_env = {"INTERPOSER_CODE": "{work}/code",
                            "CANRE_DIR": "{work}/canre",
                            "TWAI_FAKE_DIR": "{work}/shared/twai_port/test",
                            "L3_STIMULUS": "{madhouse_artifacts}/l3_stimulus.txt"}

    def mgroup(self, name, checks):
        """An m-* group, on m_lanes_host."""
        return Group(name, host=self.m_host, ship=self.m_ship, checks=checks)

    def mpy(self, cid, argv, **kw):
        kw.setdefault("judge", script_judge)
        kw.setdefault("cwd", self.m_cwd)
        kw.setdefault("env", dict(self.mad_env))
        return Check(cid, argv, python=True, **kw)

    def mbash(self, cid, argv, **kw):
        kw.setdefault("judge", script_judge)
        kw.setdefault("cwd", self.m_cwd)
        kw.setdefault("env", dict(self.mad_env))
        return Check(cid, argv, **kw)

    def mpio(self, cid, argv, **kw):
        """A madhouse check that runs PlatformIO."""
        kw["env"] = dict(self.mad_env, PATH=MADHOUSE_PIO_PATH)
        return self.mpy(cid, argv, **kw)

    def lpy(self, cid, argv, **kw):
        kw.setdefault("judge", script_judge)
        kw.setdefault("cls", "build")    # idle priority beside a wall-clock test
        kw.setdefault("cwd", "{interposer_code}")
        return Check(cid, argv, python=True, **kw)

    def bpy(self, cid, script, args, **kw):
        # --out is a folder for these two drivers and a file for the rest
        if os.path.basename(script) not in ("bench_powerup_round.py",
                                            "bench_usb_host.py"):
            args = [("{outdir}/%s.txt" % cid) if a == "{outdir}" else a
                    for a in args]
        kw.setdefault("judge", script_judge)
        kw.setdefault("cls", "wallclock")
        kw.setdefault("cwd", "{interposer_code}")
        kw.setdefault("timeout_s", 3600)
        return Check(cid, ["{interposer_code}/bench_drivers/%s" % script] + args,
                     python=True, **kw)

    def code_info(self, images=None):
        """What the run tested. For the emulated and bench suites the
        identity is the product digest over product_files(), which the core
        adds (user 2026-10-20); the commit and dirty state are the harness
        identity, recorded and not gated: every script a check runs is in
        the tree since port step 0 (2026-10-26), so the artifacts digest
        of the scripts in reverse-it is no longer recorded. The
        harness suite gives no product files, so its identity stays the
        commit of a clean tree."""
        code, settings = self.code, self.settings

        def info(ctx):
            import subprocess
            repo = os.path.dirname(code)
            head = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"],
                                  capture_output=True, text=True).stdout.strip()
            dirty = subprocess.run(["git", "-C", repo, "status", "--porcelain"],
                                   capture_output=True, text=True).stdout.strip()
            out = {"repo": repo, "commit": head, "dirty": bool(dirty),
                   "dirty_files": dirty.splitlines()[:20],
                   "code_hash": None,
                   # the toolchain, for a reuse of this run (ACCEPT-SPEC A17)
                   "harness_identity": toolchain_identity(settings)}
            if images:
                if settings.get("interposer_builds") is not None:
                    # an acceptance run's own builds (ACCEPT-SPEC A9)
                    out["interposer_builds"] = {
                        v: {"build": b["build"], "elf_sha256": b["elf_sha256"]}
                        for v, b in sorted(settings["interposer_builds"].items())}
                else:
                    out["images_src"] = settings["images_src"]
                out["images"] = {k: v.note for k, v in images.items()}
                out["can_tools"] = can_tools_info()
            return out
        return info


# ---- emulated -----------------------------------------------------------
# The virtual segments a sim opens, run_scenario.BUS_SEGMENTS: the names the
# core's allocation (VTRUX_BUS_ALLOC) uses for them (shared/bench job B,
# 2026-11-16; bench_suite_test checks the two agree).
SIM_BUS = ("vehicle", "charger", "physics")


def emulated(settings):
    """No hardware, no lock: builds, host suites, the 1x sims, the capture
    trace rebuild."""
    b = _Build(settings)
    # RETIRED at port step 2a (Part B): the PlatformIO build and its
    # manifest are gone (platformio.ini, manifest.py and its two tests,
    # build_check's environments), and build_check / digest_recheck_check
    # retire with them (reviewer, 2026-11-03, Q3). Listed, not counted
    # (2a acceptance (c)); the IDF builds are checked by acceptance (h).
    m_build = Group("m-build", checks=[
        Check(cid, ["-"], skip=RETIRED_2A) for cid in
        ("build-check", "manifest-test", "manifest-offline-test")])
    m_host = b.mgroup("m-host", [
        b.mbash("host-bridge", ["bash", "fw_harness/host_bridge/run.sh"],
                cls="build", timeout_s=3600, judge=host_bridge_judge),
        b.mbash("host-unit", ["bash", "host_unit/run.sh"],
                cls="build", timeout_s=1800),
        b.mbash("host-diff", ["bash", "fw_harness/host_diff/diff_all.sh"],
                cls="build", timeout_s=7200),
        b.mpy("check-port", ["fw_harness/host_diff/check_port.py"]),
        # diag schema 5 (spec 8.2): the DBC and the generated tables; its
        # can-fail is in the harness suite (HARNESS_LOCAL)
        b.mpy("diag-schema-check", ["diag_schema_check.py"]),
        b.mpy("regress-all", ["regress.py", "--all"], cls="build", timeout_s=7200),
    ] + [b.mpy(t[:-3].replace("_", "-"), [t], cls="build", timeout_s=3600)
         for t in LOGIC_PY_TESTS])
    # The sims are wall-clock. They come last in the lane. Each names its
    # three virtual segments (SIM_BUS), so with the settings' bus_alloc the
    # core gives it a bus of its own and watches it, and up to the host's
    # wallclock_slots run side by side (shared/bench job B); without it,
    # one at a time on bus.py's groups, as before.
    m_sims = b.mgroup("m-sims", [
        b.mpy("sim." + s, ["run_scenario.py", s, "--time-scale", "1",
                           "--keep-traces", "--outdir", "{outdir}"],
              cls="wallclock", timeout_s=4 * 3600, judge=scenario_judge,
              bus=list(SIM_BUS))
        for s in SIM_SCENARIOS])
    # spec 12 9.1: emulated time, so build class; before the wall-clock sims
    m_fidelity = b.mgroup("m-fidelity", [
        b.mpy(cid, ["sim_fidelity_check.py", beh], cls="build", timeout_s=1800)
        for cid, beh in FID_CHECKS] + [
        b.mpy("fid-reference", ["sim_fidelity_ref.py", "--check"],
              cls="build", timeout_s=7200)])
    l_emulated = Group("l-emulated", checks=[
        b.lpy(cid, argv, timeout_s=3600) for cid, argv in EMULATED_LOCAL])
    return Suite(
        name="charge-interposer-emulated", role=ROLE,
        groups=[m_build, m_host, m_fidelity, m_sims, l_emulated],
        known_fails=EMULATED_KNOWN_FAILS, code_info=b.code_info(),
        product_files=product_files)


# ---- bench --------------------------------------------------------------
# Every bench adapter a check opens is asked for by its canctl role
# (shared/bench SPEC section 8, 2026-11-18; adapter_roles.py): canchg,
# kvaser, pcanfd. So no check takes an adapter's identity from the settings:
# the PCAN's channel ({pcan_channel}, PCAN_USBBUS1) and canchg's USB serial
# (canchg_device, passed as VTRUX_CANCHG_DEVICE from 2026-11-12, the
# reviewer's E2) are no longer read; a settings file may still hold them.


# The esptool a bench driver runs itself (bench_mcp_reset's ROM holds) is
# the core flasher's, the settings' esptool.argv, passed as
# VTRUX_ESPTOOL_ARGV, a JSON list (tester, 2026-11-12; the reviewer,
# 2026-11-11). Absent, the driver keeps its Windows default and refuses on
# Linux.
ESPTOOL_ENV = "VTRUX_ESPTOOL_ARGV"
KVASER_STOP_ENV = "VTRUX_KVASER_STOP"       # kvaser_link.STOP_ENV


def esptool_env(settings):
    """{VTRUX_ESPTOOL_ARGV: json list} from the settings' esptool.argv, {}
    when it is absent; ValueError when it is not a list of non-empty
    strings, or holds a brace (the runner formats env values)."""
    argv = (settings.get("esptool") or {}).get("argv")
    if argv is None:
        return {}
    if not (isinstance(argv, list) and argv
            and all(isinstance(x, str) and x and "{" not in x and "}" not in x
                    for x in argv)):
        raise ValueError("settings esptool.argv is %r, not a list of non-empty "
                         "strings without braces" % (argv,))
    return {ESPTOOL_ENV: json.dumps(argv)}


# The Check.supply of a bench check that needs the WiCAN powered (spec 9,
# "The WiCAN during interposer bench runs", 2026-12-06): the check turns the
# output on itself at 12 V with a 0.2 A limit, and off before it ends
# (shared/bench DEVICES-SPEC K8, CaseOn). The WiCAN is the only board on the
# supply; the X2 is USB-powered (DEVICES-SPEC K10).
WICAN_SUPPLY = CaseOn(12.0, 0.2)


def supply_plan(settings):
    """Suite.supply (shared/bench supply_run.py, DEVICES-SPEC K8), called by
    the runner once at a bench run's start: the output off for the whole
    run, a check that needs the WiCAN turning it on itself (WICAN_SUPPLY).
    Settings that name a retired key raise wican_off.WicanSettingsError
    (the runner refuses the run before its take)."""
    import wican_off
    wican_off.check_settings(settings)
    return SupplyPlan(off=True)


# ---- the WiCAN jammer's bench checks (group w-jammer) --------------------
# wican_test_images SPEC W13: the WiCAN jammer's own bench checks, before any
# result rests on it (the interposer spec 9's "Vehicle-side bus-off" uses
# it), as CaseOn checks of this suite's off run (the charge-interposer
# reviewer's placement, 2026-12-06). The judges were reviewed by the
# gen-inhibit tester before the code (W4, 2026-12-06), and are the
# script's: shared/wican_test_images jammer/bench/wican_jammer_bench.py,
# one check per process. It takes ../../test_image_tools and
# ../../x2_test_images by path and imports ../../bench, so it runs from one
# shared checkout: the pins of WJAM_PINS name shared/bench's tag.
#
# In this order, so the WiCAN is never left on stop_b_only, which has no
# deadline timer (W4 review, item 5); each check's can-fail follows it.
WJAM_CHECKS = (("jam-stop-a", "jam-stop", "stop_a_only"),
               ("jam-stop-b", "jam-stop", "stop_b_only"),
               ("jam-cap", "jam-cap", "jammer"),
               ("jam-boot-silence", "jam-boot-silence", "jammer"))
WJAM_PINS = ("shared/wican_test_images", "shared/test_image_tools",
             "shared/x2_test_images")
WJAM_SCRIPT = ("wican_test_images", "jammer", "bench", "wican_jammer_bench.py")
# Each WiCAN board's names of the WJAM_CHECKS variants (the jammer's README,
# "Variants"): the OBD's as above, the Pro's with "pro_" before them. The
# checks load the variants of the board the settings' wican_board names
# (the charge-interposer reviewer's batch of 2026-12-13 (3)).
WJAM_VARIANT_PREFIX = {"wican_v3": "", "wican_pro": "pro_"}
# The variants a tag may pin (the jammer's README, "Variants"); the stop_a_only
# and stop_b_only variants of each board are never pinnable, so their rows are
# dev rows (--dev).
WJAM_PINNABLE = ("jammer", "pro_jammer")
# Settings: the archived rows' folders, {variant: "<app sha256, 16 hex>"};
# the local settings the script and its flasher read (the WiCAN's USB IDs and
# MAC, the X2's esptool device, esptool.argv); and, for a trial only, a
# shared/ folder to run the script from in place of the pinned checkout.
WJAM_BUILDS = "wican_jammer_builds"
WJAM_SETTINGS = "wican_jammer_settings"
WJAM_TRIAL = "wican_jammer_trial_shared"
WJAM_TIMEOUT_S = 900
WJAM_RESULT = "result.json"
# spec 9's "Vehicle-side bus-off" (group b-busoff, busoff_checks): the check
# and its can-fail (--control: no train), after w-jammer, so the jammer's own
# checks come first in a run; the driver's folder under each check's outdir
BUSOFF_CHECKS = (("busoff-veh", False), ("busoff-veh-canfail", True))
BUSOFF_OUT = "busoff_veh"
BUSOFF_TIMEOUT_S = 900


def wjam_variant(settings, variant):
    """The name of a WJAM_CHECKS variant on the board the settings'
    wican_board names (WJAM_VARIANT_PREFIX): "jammer" -> "pro_jammer" on
    the Pro. Settings with no board, or an unknown one, raise
    wican_off.WicanSettingsError."""
    import wican_off
    return WJAM_VARIANT_PREFIX[wican_off.board(settings)] + variant


def wjam_shared(settings):
    """-> (shared folder, trial, None), or (None, False, why not).

    With settings WJAM_TRIAL, that folder (it must hold the script), as a
    trial: every check's PASS is then VOID (wjam_judge), so a trial is never
    a result. Otherwise the pinned checkout: each pin of WJAM_PINS checked
    (shared_pin.folder) and at shared/bench's tag."""
    trial = settings.get(WJAM_TRIAL)
    if trial is not None:
        if not (isinstance(trial, str) and
                os.path.isfile(os.path.join(trial, *WJAM_SCRIPT))):
            raise ValueError("settings %s is %r, not a shared/ folder that holds "
                             "%s" % (WJAM_TRIAL, trial, "/".join(WJAM_SCRIPT)))
        return os.path.abspath(trial), True, None
    try:
        tag = shared_pin.read("shared/bench")["tag"]
        dirs = []
        for name in WJAM_PINS:
            got = shared_pin.read(name)["tag"]
            if got != tag:
                raise shared_pin.SharedPinError(
                    "the %s pin is at %s, not at shared/bench's tag %s (the "
                    "script runs from one checkout)" % (name, got, tag))
            dirs.append(shared_pin.folder(name))
    except shared_pin.SharedPinError as e:
        return None, False, str(e)
    return os.path.dirname(dirs[0]), False, None


def _wjam_num(v):
    """A record's value as a number, or None: DONE's fields are the line's
    text ("elapsed_us": "3000516", trial_wjam_32923be1)."""
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return v
    for conv in (int, float):
        try:
            return conv(v)
        except (TypeError, ValueError):
            pass
    return None


def _wjam_verdict(run, can_fail):
    """The script's verdict -> Result. It prints "RESULT: <verdict>" and
    writes WJAM_RESULT; it exits 0 on PASS (with --can-fail, on FAIL), 1
    otherwise, 2 refused."""
    if run.rc is None:
        return Result(Verdict.ERROR, detail="no exit code (killed or timed out)")
    res = _lines(run, r"^RESULT: ")
    got = res[-1].split(":", 1)[1].strip() if res else None
    try:
        with open(os.path.join(run.outdir, WJAM_RESULT), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    det = rec.get("detail") or {}
    recs = dict(det.get("records") or {})
    if "last_offset_s" in det:
        recs["last_offset_s"] = det["last_offset_s"]
    figs = {k: Figure(n) for k, n in sorted((k, _wjam_num(v)) for k, v in recs.items())
            if n is not None}
    why = "; ".join(str(p) for p in (rec.get("problems") or [])[:4])
    if run.rc == 2:
        return Result(Verdict.ERROR, detail="refused (rc=2): %s" % "; ".join(
            _lines(run, r"^REFUSED: ")[:2]))
    if rec.get("verdict") != got:
        return Result(Verdict.ERROR, detail="%s says %s, the log's RESULT %s (rc=%d)"
                      % (WJAM_RESULT, rec.get("verdict"), got, run.rc))
    if got in ("VOID", "NOT-RUN"):
        return Result(Verdict.VOID, figures=figs, detail="%s (rc=%d): %s"
                      % (got, run.rc, why))
    if can_fail:
        if got == "FAIL" and run.rc == 0:
            return Result(Verdict.PASS, figures=figs, detail="can-fail shown: "
                          "the broken condition FAILs: %s" % why)
        if got == "PASS" and run.rc == 1:
            return Result(Verdict.FAIL, figures=figs, detail="can-fail NOT "
                          "shown: the broken condition passed")
    else:
        if got == "PASS" and run.rc == 0:
            return Result(Verdict.PASS, figures=figs, detail="rc=0; RESULT: PASS")
        if got == "FAIL" and run.rc == 1:
            return Result(Verdict.FAIL, figures=figs, detail="rc=1; %s" % why)
    return Result(Verdict.ERROR, detail="rc=%d with RESULT %s" % (run.rc, got))


def wjam_judge(can_fail, trial):
    """The judge of one w-jammer check; a trial's PASS is VOID."""
    def judge(run):
        r = _wjam_verdict(run, can_fail)
        if trial and r.verdict == Verdict.PASS:
            return Result(Verdict.VOID, figures=r.figures, detail=(
                "trial: the script from settings %s, not its pinned tag; "
                "would be PASS (%s)" % (WJAM_TRIAL, r.detail)))
        return r
    return judge


def wjam_checks(settings):
    """The w-jammer checks, in WJAM_CHECKS' order, each followed by its
    can-fail, on the variants of the settings' WiCAN board (wjam_variant);
    each skipped with the reason when its script, build or settings is
    missing."""
    shared, trial, why = wjam_shared(settings)
    builds = settings.get(WJAM_BUILDS) or {}
    if not isinstance(builds, dict):
        raise ValueError("settings %s is %r, not {variant: build folder}"
                         % (WJAM_BUILDS, builds))
    js = settings.get(WJAM_SETTINGS)
    out = []
    for cid, check, base in WJAM_CHECKS:
        variant = wjam_variant(settings, base)
        build = builds.get(variant)
        for can_fail in (False, True):
            name = cid + ("-canfail" if can_fail else "")
            skip = None
            if shared is None:
                skip = ("the WiCAN jammer's bench check (wican_test_images "
                        "spec W13): its script is not pinned: %s" % why)
            elif not (isinstance(build, str) and build):
                skip = ("the WiCAN jammer's bench check (wican_test_images "
                        "spec W13): needs settings %s.%s, the archived row's "
                        "folder" % (WJAM_BUILDS, variant))
            elif not (isinstance(js, str) and js):
                skip = ("the WiCAN jammer's bench check (wican_test_images "
                        "spec W13): needs settings %s, the local settings the "
                        "script reads" % WJAM_SETTINGS)
            if skip:
                out.append(Check(name, ["-"], skip=skip))
                continue
            script = os.path.join(shared, *WJAM_SCRIPT)
            argv = [script, "--check", check, "--build", build,
                    "--settings", js, "--role", ROLE, "--out", "{outdir}"]
            if trial or variant not in WJAM_PINNABLE:
                argv.append("--dev")
            if can_fail:
                argv.append("--can-fail")
            out.append(Check(name, argv, python=True, cls="wallclock",
                             cwd=os.path.dirname(script),
                             timeout_s=WJAM_TIMEOUT_S, supply=WICAN_SUPPLY,
                             outputs=[WJAM_RESULT],
                             judge=wjam_judge(can_fail, trial)))
    return out


def busoff_checks(settings):
    """b-busoff's checks: spec 9 "Vehicle-side bus-off" (spec 2, B-7c), in
    the check form the charge-interposer reviewer accepted on 2026-12-07
    (bench_drivers/bench_busoff_veh.py's docstring), and its can-fail (no
    train: J1 must FAIL). Each a wall-clock CaseOn check, WICAN_SUPPLY,
    that loads the pinned jammer row of the settings' WiCAN board
    (settings WJAM_BUILDS' jammer on the OBD, pro_jammer on the Pro;
    wjam_variant) from the pinned checkout wjam_shared gives, never a dev
    row or a trial's folder (the reviewer, 2026-12-07); each skipped with
    the reason when the pins, the row or the settings path are missing.
    Each passes the settings' wican_board, for the WiCAN's bootloader check
    (shared/boards B11) the driver runs after the power-up, and for the
    driver's own check that the row is that board's jammer."""
    import wican_off
    shared, trial, why = wjam_shared(settings)
    builds = settings.get(WJAM_BUILDS) or {}
    jv = wjam_variant(settings, "jammer")
    build = builds.get(jv) if isinstance(builds, dict) else None
    js = settings.get(WJAM_SETTINGS)
    out = []
    for cid, control in BUSOFF_CHECKS:
        skip = None
        if trial:
            skip = ("spec 9 \"Vehicle-side bus-off\": settings %s names a trial "
                    "folder; this check loads only the pinned jammer row" % WJAM_TRIAL)
        elif shared is None:
            skip = ("spec 9 \"Vehicle-side bus-off\": the WiCAN jammer is not "
                    "pinned: %s" % why)
        elif not (isinstance(build, str) and build):
            skip = ("spec 9 \"Vehicle-side bus-off\": needs settings %s.%s, "
                    "the pinned row's folder" % (WJAM_BUILDS, jv))
        elif not (isinstance(js, str) and js):
            skip = ("spec 9 \"Vehicle-side bus-off\": needs settings %s, the "
                    "local settings the WiCAN side reads" % WJAM_SETTINGS)
        if skip:
            out.append(Check(cid, ["-"], skip=skip))
            continue
        tag = shared_pin.read("shared/wican_test_images")["tag"]
        # --wican-board: the board whose bootloader the check's B11 check
        # compares 0x0 with (the settings' wican_board, checked by
        # wican_off.check_settings before the suite is built)
        argv = ["{interposer_code}/bench_drivers/bench_busoff_veh.py", "run",
                "--port", "{serial_port}", "--shared", shared, "--pin-tag", tag,
                "--jammer-build", build, "--wican-settings", js,
                "--wican-board", wican_off.board(settings), "--role", ROLE,
                "--out", "{outdir}/" + BUSOFF_OUT] + (["--control"] if control else [])
        out.append(Check(cid, argv, python=True, cls="wallclock",
                         cwd="{interposer_code}", timeout_s=BUSOFF_TIMEOUT_S,
                         supply=WICAN_SUPPLY, judge=script_judge))
    return out


# M7 part (3) (the charge-interposer reviewer's design acceptance,
# 2026-12-07): b-witness/l3-order, spec 2's order of every frame under the
# pinned L3 stimulus (bench_drivers/bench_l3_order.py), and its hardware
# can-fail record b-prerule/l3-order-prerule, the same replays on the
# pre-rule witness build, inversions recorded, not judged
L3_ORDER_REPLAYS = 3
L3_ORDER_ARGS = ["run", "--port", "{serial_port}", "--stimulus",
                 "{madhouse_artifacts}/l3_stimulus.txt", "--replays",
                 str(L3_ORDER_REPLAYS), "--out", "{outdir}"]
PRERULE_IMAGE = "witness_prerule"
# settings: {"witness": {"dir", "build", "elf_sha256", "app_sha256"}}, an
# interposer_builds entry (the form the acceptance build records give) for
# the pre-rule witness build
PRERULE_BUILDS = "prerule_builds"


def prerule_image(settings):
    """The pre-rule witness image from settings PRERULE_BUILDS, or None
    when the settings name none. Read as an interposer_builds entry, so its
    app's sha256 and its descriptor's ELF hash must be the entry's, and
    identify reads that ELF hash back from 0x7F7; marked not idle-safe, as
    the witness is."""
    import dataclasses
    builds = settings.get(PRERULE_BUILDS)
    if not builds:
        return None
    img = _interposer_image("witness", dict(settings, interposer_builds=builds))
    return dataclasses.replace(img, name=PRERULE_IMAGE, idle_safe=False,
                               note="pre-rule build: " + img.note)


def prerule_checks(settings, bpy):
    """b-prerule's check: l3-order-prerule, the order check's replays with
    --record-only (recorded_judge: rc 0 with the inversions recorded, VOID
    only on a premise line); skipped with the reason when the settings
    name no pre-rule build."""
    if not settings.get(PRERULE_BUILDS):
        return [Check("l3-order-prerule", ["-"], skip=(
            "spec 2's order check, its hardware can-fail record (the "
            "reviewer's M7 part (3)): needs settings %s, the pre-rule witness "
            "build" % PRERULE_BUILDS))]
    return [bpy("l3-order-prerule", "bench_l3_order.py",
                L3_ORDER_ARGS[:-2] + ["--record-only", "--out", "{outdir}"],
                judge=recorded_judge)]


def wican_results():
    """Where each check that loads the WiCAN writes its result, in run
    order: (label, path parts under the run folder)."""
    for cid, _check, _variant in WJAM_CHECKS:
        for name in (cid, cid + "-canfail"):
            yield "w-jammer/" + name, ("w-jammer", name, WJAM_RESULT)
    for cid, _control in BUSOFF_CHECKS:
        yield "b-busoff/" + cid, ("b-busoff", cid, BUSOFF_OUT, WJAM_RESULT)


def wjam_image(run_dir):
    """The WiCAN's image after the run's w-jammer and b-busoff checks, as
    text for the release (W4 review, item 5: named by the last banner's
    elf=; the charge-interposer reviewer, 2026-12-07, for b-busoff). A
    check that loaded a build and read no banner after it leaves it
    unknown."""
    last = "WiCAN image: no w-jammer check loaded one in this run, nor a b-busoff check"
    for name, parts in wican_results():
        p = os.path.join(run_dir or "", *parts)
        try:
            with open(p, encoding="utf-8") as f:
                d = (json.load(f).get("detail") or {})
        except (OSError, ValueError):
            continue
        if not d.get("flash"):
            continue
        banners = [b.get("banner") for b in d.get("boots") or []]
        banners.insert(0, (d.get("identity") or {}).get("banner"))
        banners = [b for b in banners if b]
        if banners and banners[-1].get("elf"):
            last = ("WiCAN image: %s elf=%s (the last banner, %s)"
                    % (banners[-1].get("project"), banners[-1]["elf"], name))
        else:
            last = ("WiCAN image: UNKNOWN (%s loaded a build and read no banner "
                    "after it)" % name)
    return last


def wjam_end(end, x2_board):
    """The end hook with the WiCAN's image (wjam_image) added on the X2's
    step, where the WiCAN's checks run."""
    def hook(board, img, ctx, logdir):
        out = end(board, img, ctx, logdir)
        if board != x2_board:
            return out
        return dict(out, detail="%s; %s" % (out.get("detail"),
                                             wjam_image((ctx or {}).get("run_dir"))))
    return hook


def bench(settings):
    """Hardware only, the lock from start to finish; requires a matched
    emulated run on the same code."""
    import bench_identify
    import canchg_mode
    import canx2_slcan
    import wican_off
    b = _Build(settings)
    bpy = b.bpy
    # the WiCAN off between checks (wican_off.py; spec 9, 2026-12-06):
    # settings that name wican_mode or wican_state, or have no USB IDs for
    # the WiCAN, refuse the suite; the drivers record STATE_TEXT as
    # --wican-state
    wican_off.check_settings(settings)
    ws = wican_off.STATE_TEXT
    # built first: mcp-reset is given the bridge image's build id, which
    # each boot's 0x7F7 must read (2026-11-21; it was fixed in the driver)
    images = {
        "bridge": _interposer_image("bridge", settings),
        "witness": _interposer_image("witness", settings),
        "truck": _interposer_image("truck", settings),
        "c12_bench": _idf_image("c12_bench", settings),
        "vport_bench": _idf_image("vport_bench", settings),
        "s3probe": _interposer_image("s3probe", settings, hello="s3probe"),
    }
    pre = prerule_image(settings)
    if pre is not None:
        images[PRERULE_IMAGE] = pre
    board_args = ["--external-interposer", "--serial-port", "{serial_port}",
                  "--vehicle-transport", "kvaser", "--vehicle-channel",
                  "kvaser", "--charger-transport", "gs_usb",
                  "--charger-channel", "canchg", "--diag-witness", "pcanfd",
                  "--outdir", "{outdir}"]

    def boot_reset(image):
        # spec 9, core dumps: chip resets 0x15 with no boot panic, on each
        # image the suite loads from the product (tracker I, the
        # charge-interposer reviewer, 2026-11-18); the truck prints no line
        # of its own after its bootloader (spec 8.3), so it has no app line
        return bpy("boot-reset-0x15", "bench_boot_reset.py",
                   ["--port", "{serial_port}", "--resets", str(BOOT_RESETS)]
                   + ([] if image == "truck" else ["--app-line", BANNER_LINE])
                   + ["--out", "{outdir}/boot_reset_%s.txt" % image])

    # In image order: bridge, witness, truck, c12_bench, vport_bench, s3probe. The
    # core restores nothing at the end; it loads the bridge only if the X2
    # is left on an image marked not idle-safe (X2_IDLE_UNSAFE).
    b_bridge = Group("b-bridge", needs_lock=True, image="bridge", checks=[
        bpy("powerup-round-ack", "bench_powerup_round.py",
            ["--port", "{serial_port}", "--mode", "ack", "--boots", "5",
             "--wican-state", ws, "--out", "{outdir}"]),
        # --strict-port from 2026-12-02 (the reviewer: tracker item (f),
        # user 2026-10-22; shared/twai_port T18 on the bridge's T14
        # switch): the board's count equals the witness's attempts up to
        # the last valid one (u = 0), at most one cut attempt (t <= 1)
        bpy("powerup-round-noack", "bench_powerup_round.py",
            ["--port", "{serial_port}", "--mode", "noack", "--boots", "3",
             "--strict-port", "--wican-state", ws, "--out", "{outdir}"]),
        bpy("powerup-round-com3", "bench_powerup_round.py",
            ["--port", "{serial_port}", "--mode", "com3",
             "--wican-state", ws, "--out", "{outdir}"],
            judge=recorded_judge),
        bpy("charger-silent", "bench_charger_silent.py",
            ["--port", "{serial_port}", "--out", "{outdir}"]),
        Check("charger-silent-unplugged", ["-"], skip=(
            "spec 2.2, the form with the Innomaker physically unplugged: needs "
            "hands (no-hands sheet, DEFERRED until the user is back)")),
        bpy("switch-pending", "bench_switch_pending.py",
            ["--port", "{serial_port}", "--out", "{outdir}"],
            judge=switch_pending_judge),
        bpy("switch-errors", "bench_switch_errors.py",
            ["--port", "{serial_port}", "--out", "{outdir}"]),
        bpy("rx-order", "bench_rx_order.py",
            ["--port", "{serial_port}", "--bursts", "2000", "--out", "{outdir}"]),
        # --build: the bridge image's build id (its ELF hash's first four
        # bytes, identify's expect), which each boot's 0x7F7 must read; a
        # boot that faults is a VOID line and exit 3 (2026-11-21)
        bpy("mcp-reset", "bench_mcp_reset.py",
            ["run", "--port", "{serial_port}", "--build",
             images["bridge"].expect, "--out", "{outdir}"]),
        bpy("mcp-reset-canfail", "bench_mcp_reset.py",
            ["canfail", "--port", "{serial_port}", "--out", "{outdir}"]),
        # mcp2515_port M12 and spec 2.3 (user, 2026-12-02): the charger-side
        # controller's pending transmissions aborted before a software
        # restart, and it still acknowledges through it; on the crash-a
        # fixture of bench_coredump_readback.py build (setting
        # restart_stop_images, its images folder), the group's bridge
        # flashed back at the end (the charge-interposer reviewer,
        # 2026-12-02, the adoption's bench checks)
        (bpy("restart-stop", "bench_restart_stop.py",
             ["run", "--images", "{restart_stop_images}", "--restore",
              _interposer_dir("bridge", settings), "--port", "{serial_port}",
              "--out", "{outdir}/restart_stop"])
         if settings.get("restart_stop_images") and _interposer_dir("bridge", settings)
         else Check("restart-stop", ["-"], skip=(
             "spec 2.3 / mcp2515_port M12: needs the setting "
             "restart_stop_images, the crash fixtures of "
             "bench_coredump_readback.py build at the run's product commit"))),
        # spec 2.3's restart rule, the vehicle side (its first sentence; spec
        # 12 "2.3 (restart)"): the vehicle-side controller off the segment,
        # between frames, before a software restart; crash-a judged, the
        # restart-noguard fixture the can-fail, from the same images folder
        # (the charge-interposer reviewer's item 4 and its Q4a/Q4b rulings,
        # 2026-12-02)
        (bpy("veh-restart-stop", "bench_veh_restart_stop.py",
             ["run", "--images", "{restart_stop_images}", "--restore",
              _interposer_dir("bridge", settings), "--port", "{serial_port}",
              "--out", "{outdir}/veh_restart_stop"])
         if settings.get("restart_stop_images") and _interposer_dir("bridge", settings)
         else Check("veh-restart-stop", ["-"], skip=(
             "spec 2.3 (restart, the vehicle side): needs the setting "
             "restart_stop_images, the crash-a and restart-noguard fixtures of "
             "bench_coredump_readback.py build at the run's product commit"))),
        # spec 2.3's watchdog time T: the bridge loop's longest pass per case
        # (boots, bus-offs, switches, a control) on the looptime image, a
        # measurement for VALIDATION, not a verification (the
        # charge-interposer reviewer, 2026-12-02; spec 12 "2.3 (watchdog)");
        # the group's bridge flashed back at its end
        (bpy("loop-pass", "bench_loop_pass.py",
             ["run", "--image", "{looptime_image}", "--restore",
              _interposer_dir("bridge", settings), "--port", "{serial_port}",
              "--out", "{outdir}/loop_pass"],
             judge=recorded_judge)
         if settings.get("looptime_image") and _interposer_dir("bridge", settings)
         else Check("loop-pass", ["-"], skip=(
             "spec 2.3 (watchdog T, a VALIDATION measurement): needs the setting "
             "looptime_image, the looptime variant's build folder at the run's "
             "product commit"))),
        # spec 9 "Bridge watchdog" (2.3; user, 2026-12-04): the looptime
        # image's S2500 restarts the board, task watchdog lines naming the
        # bridge task then rst:0xc, through the restart guard (restart-stop's
        # NOACK and ACK judges, the chip reset the can-fail); S1500 does not
        # (the check form: the charge-interposer reviewer, 2026-12-05); the
        # group's bridge flashed back at its end
        (bpy("watchdog", "bench_watchdog.py",
             ["run", "--image", "{looptime_image}", "--restore",
              _interposer_dir("bridge", settings), "--port", "{serial_port}",
              "--out", "{outdir}/watchdog"])
         if settings.get("looptime_image") and _interposer_dir("bridge", settings)
         else Check("watchdog", ["-"], skip=(
             "spec 9 \"Bridge watchdog\": needs the setting looptime_image, the "
             "looptime variant's build folder at the run's product commit"))),
        # moved from reverse-it's runs/step4_nohands_20261014T1730/; the
        # serial log now goes to the check's own folder; the X2's port is
        # the settings' as for every other driver (it was COM3 in the
        # script until 2026-11-18); it exits 1 on RESET PROVEN: NO since
        # 2026-11-19 (0 either way before: the check could not fail)
        bpy("reset-check", "reset_check.py",
            ["--port", "{serial_port}",
             "--serial-log", "{outdir}/reset_check.serial.log"]),
        # spec 8.3 from port step 2a: no framework log line from the image
        # (ESP-IDF's esp_log, the Arduino core's log_x), its own lines
        # allowed; the truck's flight-silence is the stronger form (the
        # charge-interposer reviewer, 2026-11-04)
        bpy("idf-log", "bench_flight_silence.py",
            ["--idf-log", "--port", "{serial_port}", "--out", "{outdir}/idf_log_bridge.txt"]),
        boot_reset("bridge"),
        bpy("keepalive-probe", "keepalive_probe.py",
            ["--port", "{serial_port}"],
            judge=recorded_judge),
        bpy("usb-host-baseline-ack", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "baseline-boots", "--ack",
             "--wican-state", ws, "--out", "{outdir}"]),
        # The dependent cases read their baseline from the folder of the
        # case that wrote it (a25e: each case has its own folder, and
        # close-ack / bridge-cycles found none; test_usb_baselines).
        # Stop lengths: 600 s for the bridge cycles, as the 2026-10-14 runs
        # that met the premise (reverse-it
        # runs/bench_usbhost_control_20261014T0528/CODE.txt); 720 s for the
        # not-reading boots (reviewer ruling 2026-10-22: the host side held
        # 12.6 kB on 2026-10-14 and 98.6 kB in 700f, so no fitted stop; 700f
        # noread-ack VOID at 480 s, about 539 s needed at its rate;
        # runs/noread_rate_compare_20261022.txt; test_usb_stops).
        bpy("usb-host-noread-ack", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "noread-boots", "--ack",
             "--stop-s", "720",
             "--wican-state", ws, "--out", "{outdir}",
             "--baseline-dir", "{outdir}/../usb-host-baseline-ack"]),
        bpy("usb-host-close-ack", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "close-boots", "--ack",
             "--wican-state", ws, "--out", "{outdir}",
             "--baseline-dir", "{outdir}/../usb-host-baseline-ack"]),
        bpy("usb-host-baseline-noack", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "baseline-boots", "--noack",
             "--wican-state", ws, "--out", "{outdir}"]),
        bpy("usb-host-noread-noack", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "noread-boots", "--noack",
             "--stop-s", "720",
             "--wican-state", ws, "--out", "{outdir}",
             "--baseline-dir", "{outdir}/../usb-host-baseline-noack"]),
        bpy("usb-host-bridge-absent", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "bridge", "--com3", "absent",
             "--wican-state", ws, "--out", "{outdir}"]),
        bpy("usb-host-bridge-cycles", "bench_usb_host.py",
            ["--port", "{serial_port}", "--case", "bridge", "--com3", "cycles",
             "--stop-s", "600", "--wican-state", ws,
             "--out", "{outdir}",
             "--baseline-dir", "{outdir}/../usb-host-bridge-absent"],
            timeout_s=3 * 3600),
        # spec 8.3 on the board's console from the Arduino removal (spec 9;
        # the charge-interposer reviewer's item 3 for the pair with the
        # implementor's 5dfdf3b6, 2026-12-05): every line whole while
        # reading, no stall at a burst's end (the driver's zero-length
        # packet), whole lines lost when the reads stop; serial_attached
        # recorded. 900 s reading, a 300 s stop, 60 s after: about 21 min
        bpy("usb-lines", "bench_usb_lines.py",
            ["--port", "{serial_port}", "--out", "{outdir}/usb_lines"],
            timeout_s=3600),
        # spec 8.3's drop for the lines printed before a host first opens
        # the port (the charge-interposer reviewer, 2026-12-06): a reset
        # with the port closed at once, 22.8 s with no host, 30 s of reads;
        # no status, boot or extra diag line printed before the open
        # arrives, every line whole; ROM and bootloader lines recorded, not
        # judged (reviewer, 2026-12-06, answer (a)). About 1 min
        bpy("usb-first-open", "bench_usb_lines.py",
            ["--port", "{serial_port}", "--case", "first-open",
             "--out", "{outdir}/usb_first_open"],
            timeout_s=600),
        Check("brownout-cold-boot", ["-"], skip=(
            "spec 10 hardware mechanics, 'reset and brownout': a power cycle "
            "or brownout needs hands (no-hands sheet, DEFERRED)")),
    ] + [Check("board." + s, ["{interposer_code}/run_scenario.py", s] + board_args,
               python=True, cls="wallclock", cwd="{interposer_code}",
               timeout_s=4 * 3600, judge=scenario_judge)
         for s in BOARD_SCENARIOS] + [
        Check("board.%s.phase-%dms" % (s, round(off * 1000)),
              ["{interposer_code}/run_scenario.py", s, "--fault-at-offset-s",
               "%g" % off] + board_args,
              python=True, cls="wallclock", cwd="{interposer_code}",
              timeout_s=4 * 3600, judge=scenario_judge)
        for s in FORCED_ORDER_SCENARIOS for off in PHASE_OFFSETS_S] + [
        Check("board." + s, ["-"], skip=(
            "not runnable on a board as written (plan Step 4 run sheet, "
            "item 4: the scenario disables or bypasses the core in the sim)"))
        for s in NOT_ON_BOARD])

    b_witness = Group("b-witness", needs_lock=True, image="witness", checks=[
        bpy("topology", "bench_topology.py", [], judge=recorded_judge),
        bpy("hold12", "bench_hold12.py",
            ["--port", "{serial_port}", "--out", "{outdir}"]),
        # spec 2's order of every frame under the truck's own traffic
        # (mcp2515_port M7; the charge-interposer reviewer's design
        # acceptance, 2026-12-07, M7 part (3)): 3 replays of the pinned L3
        # stimulus, the board's witness the judge
        bpy("l3-order", "bench_l3_order.py", L3_ORDER_ARGS),
        bpy("switch-loss", "bench_switch_loss.py",
            ["--port", "{serial_port}", "--out", "{outdir}"]),
        bpy("innomaker-clock", "bench_innomaker_clock.py",
            ["--out", "{outdir}", "clock", "--seconds", "120", "--rate", "100"],
            judge=recorded_judge),
        bpy("innomaker-echo", "bench_innomaker_clock.py",
            ["--out", "{outdir}", "echo"], judge=recorded_judge),
        bpy("innomaker-rate-runs-idle", "bench_innomaker_clock.py",
            ["--out", "{outdir}", "rate-runs", "--between", "idle:60"]),
        bpy("innomaker-rate-runs-reopen", "bench_innomaker_clock.py",
            ["--out", "{outdir}", "rate-runs", "--between", "reopen"],
            skip=("plan Step 4 no-hands sheet item 1 (2026-10-14): reopening "
                  "the Innomaker in the same process fails with libusb "
                  "'Access denied', a harness defect, not fixed (a25e and "
                  "4cdb failed the same way); reviewer 2026-10-22: a skip "
                  "until it reopens in a fresh process")),
        # spec 8.3, as on the bridge (the output named for the image, so the
        # two checks' command lines differ, as test_suites asks of any two)
        bpy("idf-log", "bench_flight_silence.py",
            ["--idf-log", "--port", "{serial_port}", "--out", "{outdir}/idf_log_witness.txt"]),
        boot_reset("witness"),
        Check("innomaker-replug", ["-"], skip=(
            "plan Step 4 no-hands sheet item 1: the Innomaker replug remedy "
            "needs hands (DEFERRED)")),
        Check("sameid-arm-12e2", ["-"], skip=(
            "spec 12 entry 2, the same-identifier arm: BLOCKED (reviewer "
            "2026-10-14: F items 27, 28, 30 with the user, and the published "
            "deferral count)")),
    ])
    b_truck = Group("b-truck", needs_lock=True, image="truck", checks=[
        # --pcan is a flag: the script opens the PCAN itself (a25e passed
        # it a value and the script refused the argument line).
        bpy("flight-silence", "bench_flight_silence.py",
            ["--port", "{serial_port}", "--pcan", "--out", "{outdir}"]),
        bpy("hold12-flight", "bench_hold12.py",
            ["--port", "{serial_port}", "--flight", "--out", "{outdir}"]),
        boot_reset("truck"),
    ])
    b_c12 = Group("b-c12", needs_lock=True, image="c12_bench", checks=[
        bpy("c12-all", "bench_c12.py",
            ["--port", "{serial_port}", "--step", "all", "--elf",
             "{images_dir}/idf/c12_bench/c12_bench.elf", "--out", "{outdir}"],
            judge=c12_judge),
        bpy("c9-noack", "bench_c12.py",
            ["--port", "{serial_port}", "--step", "C9",
             "--charger-segment-alone", "--elf",
             "{images_dir}/idf/c12_bench/c12_bench.elf", "--out", "{outdir}"],
            judge=recorded_judge),
    ])
    def vport(cid, st, extra=()):
        return bpy(cid, "bench_vport.py",
                   ["--port", "{serial_port}", "--elf",
                    "{images_dir}/idf/vport_bench/vport_bench.elf", "--steps",
                    st] + list(extra) + ["--out", "{outdir}"],
                   judge=recorded_judge if st in ("bitrate", "flood",
                                                  "dominant", "recstart")
                   else script_judge)

    # vport-listen's two wrong-rate arms ran as their own KNOWN-FAIL check,
    # vport-listen-wrong-rate (reviewer, 2026-10-21), until 2026-11-27: spec
    # 9 now leaves the wrong bit rate out of the listen-only cases (the
    # reviewer, on the user's ruling), so the check and the arms are gone.
    b_vport = Group("b-vport", needs_lock=True, image="vport_bench", checks=[
        vport("vport-listen", "listen",
              ["--listen-arms", "no-ack,idle,flood-7F4,flood-649,stall"])] + [
        vport("vport-" + st, st)
        for st in ("bitrate", "flood", "stall", "dominant", "recstart")] + [
        # stage (b) batch 1 step 3, check (c) (the reviewer, 2026-11-28): the
        # judge of "no dominant error flag in listen-only after a provoked
        # error" and its can-fail, the register listen-only with no REC
        # write (vport_bench LOMREG); exit 0 PASS, 1 FAIL, 3 VOID
        bpy("lom-errflag-vport", "bench_lom_errflag.py",
            ["--board", "vport", "--port", "{serial_port}", "--elf",
             "{images_dir}/idf/vport_bench/vport_bench.elf", "--out", "{outdir}"])])

    # stage (b) batch 1 step 2 (the reviewer, 2026-11-27/28): shared/twai_port
    # T19 on the S3, the s3probe image's commands with no gen-inhibit
    # counterpart (T12, T14, T15, T17 judged; resetprobe measured). The image
    # is identified by its @HELLO, and the driver checks it again by the
    # same ELF sha256; exit 0 PASS, 1 FAIL, 3 VOID.
    # t19-probe (the reviewer's order, 2026-11-28): T13's probe through the
    # app's txabort command, judged by the pinned shared/twai_port
    # probe_analysis/: the older phases measured, m1-m3 with the positive
    # control judged; exit 0 PASS, 1 FAIL, 3 VOID
    b_s3probe = Group("b-s3probe", needs_lock=True, image="s3probe", checks=[
        bpy("t19-s3probe", "bench_t19.py",
            ["--port", "{serial_port}", "--elf-sha256",
             images["s3probe"].expect.split(":", 1)[1], "--out", "{outdir}"]),
        bpy("t19-probe", "bench_t19_probe.py",
            ["--port", "{serial_port}", "--elf-sha256",
             images["s3probe"].expect.split(":", 1)[1], "--out", "{outdir}"])])

    # wican_test_images SPEC W13 (wjam_checks): the WiCAN jammer's bench
    # checks, each a CaseOn check that powers the WiCAN itself and turns it
    # off before it ends. The X2 is on the bridge, which each check holds in
    # its ROM download mode and resets back to; the runner identifies it
    # again after each check (DEVICES-SPEC K8)
    w_jammer = Group("w-jammer", needs_lock=True, image="bridge",
                     checks=wjam_checks(settings))

    # spec 9 "Vehicle-side bus-off" (spec 2, B-7c; busoff_checks): the
    # pinned jammer drives the bridge's vehicle port bus-off; each check
    # powers the WiCAN itself and turns it off before it ends
    b_busoff = Group("b-busoff", needs_lock=True, image="bridge",
                     checks=busoff_checks(settings))

    # the order check's hardware can-fail record (M7 part (3)): the same
    # replays on the pre-rule witness build, inversions recorded, not
    # judged; its image from settings prerule_builds (prerule_image). With
    # none, its one check is skipped and the group names the witness, the
    # image b-witness left on the X2
    b_prerule = Group("b-prerule", needs_lock=True,
                      image=PRERULE_IMAGE if PRERULE_IMAGE in images else "witness",
                      checks=prerule_checks(settings, bpy))

    truck_only =Group("truck-only", checks=[
        Check("spec10-item%d" % i, ["-"], skip=(
            "spec 10 item %d: only the truck can answer" % i))
        for i in range(1, 10)] + [
        Check("spec2.1-offline-board", ["-"], skip=(
            "spec 2.1: what the truck does with the board offline needs the "
            "truck (spec 10 item 6)")),
    ])

    for name in X2_IDLE_UNSAFE + (PRERULE_IMAGE,):
        if name in images:
            images[name].idle_safe = False
    # the WiCAN (wican_off.py) is a board of no group, so the runner never
    # reaches it; its checks run in the X2's hooks, and the release records
    # it as not read (the reviewer, 2026-11-29). A CaseOn check that loads
    # an image on it does that itself, over the WiCAN's USB
    wican_start, wican_end = wican_off.hooks(settings)
    # and the release names the image the w-jammer checks left on it
    wican_end = wjam_end(wican_end, wican_off.X2_BOARD)
    # the core flasher's esptool for a driver that runs esptool itself, and
    # where a check that met a Kvaser TX stall it could not recover from
    # stops the bench: the run's own STOP file, so every later case is
    # NOT-RUN "STOP: kvaser recovery failed ..." (kvaser_link.recover; the
    # charge-interposer reviewer, 2026-11-13). No adapter identity: each is
    # opened by its role (adapter_roles; SPEC section 8, 2026-11-18)
    env = dict(esptool_env(settings))
    env[KVASER_STOP_ENV] = "{run_dir}/STOP"
    for g in (b_bridge, b_witness, b_prerule, b_truck, b_c12, b_vport, b_s3probe,
              w_jammer, b_busoff, truck_only):
        for c in g.checks:
            c.env.update(env)

    def identify(image, ctx, logdir):
        return bench_identify.identify(image, ctx, logdir, settings)

    # On Linux the run sets canchg's mode itself (tester, 2026-11-12, the
    # reviewer's canchg-mode batch): `canctl mode canchg libusb` and the
    # canchg re-check in the X2's start hook, before anything opens it;
    # `canctl mode canchg socketcan` and the bound-again check in its end
    # hook, after every check's process has exited, however the run ended
    # (canchg_mode.py). wican_off's checks run on the X2 after canchg's
    # start step and before its end step.
    on_start, on_end = canchg_mode.hooks(wican_start, wican_end)
    # Before that, on the X2 (tester, 2026-11-13, the reviewer's run-start
    # batch; shared/bench SPEC section 8, the lock as a mutex): canx2
    # detached from the kernel's SLCAN through canctl if it is attached,
    # before the start pass identifies or flashes the X2 on the same tty,
    # at start and at every resume; no end step, nothing is put back
    # (canx2_slcan.py).
    on_start, on_end = canx2_slcan.hooks(on_start, on_end)

    return Suite(
        name="charge-interposer-bench", role=ROLE,
        groups=[b_bridge, b_witness, b_prerule, b_truck, b_c12, b_vport,
                b_s3probe, w_jammer, b_busoff, truck_only],
        images=images,
        idle_safe_images=dict(X2_IDLE_SAFE),
        flashers={},
        on_start=on_start, on_end=on_end,
        supply=supply_plan,
        known_fails=BENCH_KNOWN_FAILS, identify=identify,
        code_info=b.code_info(images),
        requires="charge-interposer-emulated",
        product_files=product_files)


# ---- harness ------------------------------------------------------------
def harness(settings):
    """The tester's checks of the checks: harness tests, mutants, can-fails
    and the bench drivers' self-tests. Run when the harness changes."""
    b = _Build(settings)
    m_harness = b.mgroup("m-harness", [
        # retired with build_check / digest_recheck_check (emulated m-build)
        Check(cid, ["-"], skip=RETIRED_2A) for cid in (
            "build-check-links-test", "build-check-manifest-test",
            "build-check-schema-test", "build-check-schema-test-canfail",
            "build-check-in-clone-test", "build-check-in-clone-test-canfail",
            "digest-recheck-check", "digest-recheck-check-canfail")
    ] + [b.mpy(t[:-3].replace("_", "-"), [t], cls="build", timeout_s=3600)
         for t in HARNESS_PY_TESTS] + [
        b.mpy(t[:-3].replace("_", "-") + "-canfail", [t, "--can-fail"],
              cls="build", timeout_s=3600)
        for t in HARNESS_PY_CANFAILS])
    def mutant(cid, argv):
        kw = dict(cls="build", timeout_s=7200,
                  judge=globals()[MUTANT_JUDGES.get(cid, "script_judge")])
        if argv[0] == "@python":
            return b.mpy(cid, argv[1:], **kw)
        return b.mbash(cid, argv, **kw)
    m_mut = b.mgroup("m-mutants", [
        mutant(cid, argv) for cid, argv in MADHOUSE_MUTANTS])
    l_harness = Group("l-harness", checks=[
        b.lpy("st." + s.replace("_", "-"),
              ["{interposer_code}/bench_drivers/%s.py" % s, "--self-test"],
              timeout_s=1800)
        for s in SELF_TESTS] + [
        b.lpy("cf." + s.replace("_", "-"),
              ["{interposer_code}/bench_drivers/%s.py" % s, "--can-fail"],
              timeout_s=CAN_FAIL_TIMEOUTS.get(s, CAN_FAIL_TIMEOUT_S))
        for s in CAN_FAILS] + [b.lpy(cid, argv, timeout_s=3600)
                                for cid, argv in HARNESS_LOCAL] + [
        b.lpy("sb.%s%s" % (t[:-3].replace("_", "-"), sfx),
              [os.path.join(SHARED_BENCH, "tests", t).replace(os.sep, "/")]
              + arg,
              timeout_s=3600)
        for t in SHARED_BENCH_TESTS
        for sfx, arg in (("", []), ("-canfail", ["--can-fail"]))] + [
        Check("cutover-verify-test", ["-"], skip=(
            "historical: the one-time 2026-10-08 cutover, verified then "
            "(reviewer 2026-10-18); cutover_verify_test.py and its "
            "--guard-test retired, nothing left to guard (reviewer "
            "2026-10-31)"))])
    return Suite(
        name="charge-interposer-harness", role=ROLE,
        groups=[m_harness, m_mut, l_harness], code_info=b.code_info())
