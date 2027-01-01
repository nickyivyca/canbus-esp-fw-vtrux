#!/usr/bin/env python3
"""Gen-inhibit's two suites for the shared chain runner (shared/bench, vtrux_bench.run,
pinned at shared/main tag 2026.11.16.5 (d2b545c8; before it 2026.11.12 (ee4608aa), 2026.11.11.7 (a0e12584),
2026.11.11 (79e5f7c6), and b9896a0 on charge-interposer/main). From 2026.11.11.2 its bench lock runs on Linux, the
bench host's system (user, 2026-11-11). That core's on_start / on_end board steps reboot the WiCAN at
each run's start and release; it refuses an esptool write unless settings.esptool.chip
names the X2's type and MAC, the MAC living only in the local settings, never in a
published file; it carries --resume's carry rules (cleared by both reviewers
2026-10-20) and the bench lock (cleared 2026-10-22). The settings choose the lock
(shared/bench/SPEC.md (shared/main), sections 6 and 7). From the cutover they name
bench_lock_log, reverse-it's firmware/bench-log.jsonl: the runner takes the lock in
that log under its own PID and run id, at a PAUSE frees it with its board reads and
takes it back once the file is gone, and releases it with its board reads at the end.
Settings with no bench_lock_log keep bench_holder's Holder line, as before the cutover.
In both, a lost lock skips the end pass and the end hooks' board actions. From
2026.11.11 the core restores no board at a run's end (user, 2026-11-11; SPEC section 6
and its Ruled entries): each board stays on what its last case used, except a board on
an image this suite marks not safe to leave idle, which gets its board's idle-safe image
(IDLE_UNSAFE and IDLE_SAFE below).

Gen-inhibit tester, 2026-10-18. Two suites on the one core (user, 2026-10-17):
    bench     part B only. Holds the bench lock from start to finish. The core runs the
              groups in order, puts each board on the images a group names (flashing
              only when it is not already there), judges each check with
              suite_judges.py, and at the end leaves each board where its last case
              left it, an image marked not safe to leave idle replaced first.
    emulated  parts H and C: no hardware, no lock.
The core's rules are in its engine.py; nothing here repeats them.

The WiCAN's OTA and every join of its hotspot (core 2026.11.16.5; the gen-inhibit reviewer's
job (1), 2026-11-16). The OTA is the core's own flasher (vtrux_bench.run.ota, FLASH-SPEC
O1-O13: this suite's upload() and ota() and bench_flash.py, moved there), registered as
make_flasher(identify=<this suite's WiCAN identify>, images=<this suite's images>) with
every WiCAN image's retry policy "dual-slot": attempt 1; else the build the WiCAN runs,
uploaded over itself; then once more; a second failure stops the run; a load is (c) TOOK
and a strict page read (O10). It joins the hotspot through the Wi-Fi backend settings.ota
chooses (the phone over adb on madhouse-debian, FLASH-SPEC O4, O4a), and under the
runner's hold disarms an armed WiCAN (O7). The suite's "ota" flasher wraps it: a board that
reads wican_autoarm is first power-cycled through the bench supply, so that a latch left by
a case that ended live does not stop the load (CYCLE_FROM; gen-inhibit reviewer,
2026-12-01). Every other join goes through the same backend:
identify's join after a failed page read (join_hotspot), and the harness tools', which get
the settings.ota block as GI_OTA_SETTINGS (bench/gi_wifi.py, bench/gi_ota.py). With the
phone, the host reaches the device through a /32 route the phone's join puts on its RNDIS
link (O5), and every HTTP read of the device goes over it. Until then the suite ran
bench_flash.py, whose join was netsh.

Placement (core 2026.11.12; AGENTS.md "Parallel work on the shared machine", point 1).
The settings example gives the core's placement setting: bench.slice for the lock and
wallclock classes, build.slice for build and light, so every bench check starts in
bench.slice and every emulated one in build.slice (gen-inhibit reviewer, 2026-11-12).
With it, the core refuses a bench run, which flashes and reboots the boards in the runner
itself, unless the runner is in bench.slice, and prints the command that starts it there:
    systemd-run --user --scope --quiet --slice=bench.slice -- python3.13 -B \
        gen-inhibit/tools/bench/gi_core_pin.py module vtrux_bench.run run ...

The core is the checkout gen-inhibit pins, firmware/shared_pins.json "shared/bench"
(port step 4 item 1, 2026-11-25; PYTHONPATH named it before): the runner is started
through bench/gi_core_pin.py, which checks the checkout (shared/tools R23) and runs the
core's module from it, and the tools take the core the same way. hosts.local.env's
PYTHONPATH names no shared/bench; it still names the interposer checkout until
INTERPOSER_CODE retires (port plan goal 20 item 9):

    PYTHONPATH="<interposer clone>/charge-interposer" \
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py module vtrux_bench.run plan \
        --suite gen-inhibit/tools/suite_gen_inhibit.py:bench --settings <settings.json>
    ... run [--group G] [--check "man_app/B1"]
    ... --suite gen-inhibit/tools/suite_gen_inhibit.py:emulated

Checks run from the reverse-it root ({reverse_it}) through the recorded runners in
the harness folder (baseline_b_*.sh), so a check is the same command the e3d9437
baseline ran; a check's records go to its own folder (GI_OUT, GI_RUNS_DIR).

Settings this suite reads, besides the core's (shared/bench/README.md):
    reverse_it       the reverse-it root, forward slashes
    gi_tools         this folder (gen-inhibit/tools of the tester worktree)
    bash             bash, by full path (/usr/bin/bash on the Linux bench; on Windows,
                     Git Bash's bash.exe: a bare "bash" goes through CreateProcess,
                     which looks in System32 before PATH and finds WSL's bash.exe)
    esptool.device   the X2's USB IDs {vid, pid, serial, interface} (DEVICES-SPEC S1,
                     Linux): the core's flasher, x2_verify and bench_identify find its
                     port by them, and the tools get them as GI_X2_DEVICE
    wican.usb_device the WiCAN's USB IDs, the same form: the tools get them as
                     GI_WICAN_DEVICE (its console). No COM or tty name is a setting;
                     serial numbers are bench identifiers, local settings only
    wican.board      which WiCAN is on the bench (2026-12-29), by its shared/boards name:
                     "wican_v3" (the OBD) or "wican_pro". The tools get it as GI_WICAN_BOARD
                     (bench/gi_board.py), and the WiCAN images are that board's: its variants
                     (gi_board.py's builds: man is build/man on the OBD, build/pro_engmon on the
                     Pro, whose images have both modules) and its image files' names. The bench suite refuses settings without
                     it, or with another name
    gi_commit       the short commit the images were built from
    gi_images        the WiCAN tree holding build/<variant>/ (part C's builds): a
                     worktree's gen-inhibit/firmware/ from port step 0d (2026-10-26), its
                     root before. Since port stage (b) (2026-11-28) each image is the
                     shared tooling's dev build of its variant (shared/tools R31,
                     `vtrux_tools.py build <variant>`, through bench/baseline_builds.py),
                     in build/<variant>; build-tester-<name>/ before
    gi_prod_dir      the prod build's build/ folder. Optional since 2026-12-16 (user, through
                     the gen-inhibit reviewer: no prod build for individual bench tests).
                     Without it (absent, null or ""), the suite has no wican_prod image and
                     no prod group, the code identity is gi_images' alone (clean at
                     gi_commit, every image's descriptor naming it), and the start's boot
                     check compares the WiCAN's 0x0 with the bootloader of the wican_man dev
                     build in gi_images, of the same gi_commit, and records which build it
                     came from. With it, every rule stays as before (run B)
    gi_fw            the gen-inhibit worktree (or a folder in it) whose commit the emulated
                     suite builds and tests
    gi_checks_clone  the project folder whose test/build_checks/ c_checks_run.py runs (the
                     tester worktree's gen-inhibit/ from port step 0d, its root before)
    gi_components    the --components argument of c_checks_run.py: a managed_components
                     tree its prod build verified (12.3 item 3). C2scan also needs IDF_PATH
                     and IDF_TOOLS_PATH in hosts.local.env: c_checks_run.py exports
                     ESP-IDF from them
    gi_host_ssh      the host H and B15host run on (madhouse-debian, user, 2026-10-22): it
                     must name the host the suite runs on, and both run there without ssh
                     (host_target.sh's local mode, 2026-11-12); another host is refused,
                     since the remote mode is retired (2026-12-17)
    gi_host_root     the reverse-it root (H's and B15host's RROOT; a leading ~/ is the home
                     folder, which they read and never write)
    gi_wican_power   how the WiCAN is powered, as read on the bench by a person (12 V on OBD
                     pin 16, USB plugged or not): every check gets it as GI_WICAN_POWER, and
                     the records carry it as given (2026-11-16: they said "USB unplugged"
                     whatever the bench had). The bench suite refuses settings without it
    ota              the core flasher's block (vtrux_bench.run.ota): host (192.168.80.1, the
                     suite's HOST; another is refused), iface, profile, ssid_env (the variable
                     the suite fills with bench-holder.md's SSID; one already holding another
                     SSID is refused), wifi ("system", or "adb": the phone, with adb_serial and
                     adb; the serial a bench identifier, local settings only), capture. The
                     bench suite refuses settings without it; the tools get it as
                     GI_OTA_SETTINGS
    interposer_code_commit  the charge-interposer/main commit interposer_code is a read-only
                     detached checkout of (gen-inhibit reviewer, 2026-11-16), so the run
                     record names it; the bench suite refuses a checkout not at it, or dirty
    interposer_code  a charge-interposer/ clone (for x2_flash_custody and the X2's identify;
                     its bench_identify reads settings.serial_port, so it is handed a copy
                     of the settings with serial_port set to the X2's resolved by-id path,
                     written down in serial_device_bench_identify.txt)
    x2_pin_dir       the folder holding the X2's pinned images (vtrux_pins image): only where the
                     files are. Their files and identities are x2_pin.json's, committed
                     beside this file (user ruling 2026-11-10, through the gen-inhibit
                     reviewer), and the suite refuses files that are not the pinned bytes.
                     The old setting x2_images, which named them, is refused.
The X2 can start a run on any image (the charge-interposer's runs leave it on theirs). The
start step puts it on the first image the run needs. Before the hold and the jammer, the
suite's own flashers first put it on x2_app (written from the pin and read back), unless
identify last read it there. So a hold is a hold of x2_app, and the jammer (since the
x2_pin move, 2026-11-16: archive row JAMMER_ROW, written with no custody dump, identified
by verify-row) always replaces the pinned x2_app, which its flasher can put back. The SLCAN answers name the protocol, not the build, so identify takes
x2_slcan's identity only when esptool verify_flash finds the pinned slcan app at its offset.
esptool (gen-inhibit reviewer, 2026-11-11; bench/gi_esptool.py): settings.esptool.argv,
of the form [<python>, "-m", "esptool"], at the pinned version (4.13.0). The suite passes
it to the harness tools as GI_ESPTOOL_ARGV (x2_hold, x2_flash_custody), which refuse
without it; x2_verify checks the form and the version itself, and counts only the pinned
version's verify line. Command names are the underscore ones.
The WiCAN's SSID is read from firmware/bench-holder.md (its only home) when the suite
is loaded, passed to the checks in their environment, and redacted from every
declared output. It is never put in the settings, which the record keeps.
"""
import glob
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def _load_bench(name):
    """bench/<name>.py beside this file, by file: bench/ is not put on sys.path."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(HERE, "bench", name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The core is the checkout gen-inhibit pins (firmware/shared_pins.json "shared/bench"), never
# PYTHONPATH (port step 4 item 1, 2026-11-25): the runner is started through gi_core_pin, and a
# vtrux_bench imported from anywhere else is refused here.
GS = _load_bench("gi_serial")      # the boards' USB IDs for the tools (DEVICES-SPEC S1, 2026-11-12)
GS.core_pin().use_bench()

from vtrux_bench.run.model import Check, Figure, Group, Image, Result, Suite, SupplyPlan  # noqa: E402

sys.path.insert(0, HERE)
import suite_judges as SJ   # noqa: E402
# The X2's image pin is read by the pinned shared/tools' vtrux_pins.images (R36; the gen-inhibit
# reviewer's batch of 2026-12-03, group (b) item 4), checked through gi_core_pin as the core is.
GS.core_pin().use_tools()
from vtrux_pins import images as X2I  # noqa: E402

GE = _load_bench("gi_esptool")
GB = _load_bench("gi_board")       # which WiCAN board, for the tools (2026-12-29)
GW = _load_bench("gi_wifi")        # the hotspot through the core's Wi-Fi (settings.ota, 2026-11-16)
X2_PIN_FILE = os.path.join(HERE, "x2_pin.json")  # the committed pin; never a setting
X2_IMAGES = ("x2_app", "x2_slcan")
# Images not safe to leave idle on the bench (the core's Image.idle_safe=False, shared/main
# 2026.11.11; user, 2026-11-11), each with its reason, and each board's idle-safe image
# (Suite.idle_safe_images). The core loads it before the end release when a run would
# end with the board on a marked image. Every WiCAN image this suite builds boots idle,
# mode 0 (SPEC section 7: auto-arm is build-time and defaults to GEN_INHIBIT_OFF), but
# one: wican_autoarm (the auto-arm supply batch, gen-inhibit reviewer, 2026-11-30), the
# autoarm variant, which boots armed in INHIBIT. It is marked, and the WiCAN's idle-safe
# image is wican_man, loaded back by OTA before the end release (the core's flasher
# disarms first, FLASH-SPEC O7).
IDLE_UNSAFE = {
    "wican_autoarm": "boots armed in INHIBIT at every boot (the auto-arm build, spec 7: firmware/vtrux_build.json "
                     "variant autoarm, GEN_INHIBIT_AUTOARM=GEN_INHIBIT_INHIBIT); the gen-inhibit reviewer, "
                     "2026-11-30: wican_man is loaded back before the end release",
    "x2_held": "the X2 in ROM download mode, its app and TWAI controller not running, until "
               "a reset; the hold was approved (gen-inhibit reviewer, 2026-10-10, "
               "bench/x2_hold.py) on condition that the X2 is back in its app at the end",
    "x2_jammer": "test equipment, not for vehicle (bench/x2_jammer.py): it destroys frames on "
                 "the WiCAN's segment on a console command, and is on the charge-interposer's "
                 "board only under bench/x2_flash_custody.py's custody, which gives the board back",
}
IDLE_SAFE = {"x2": "x2_app", "wican": "wican_man"}
# The bench supply's plan for the bench suite (DEVICES-SPEC K8, core 2026.11.30; the gen-inhibit
# reviewer, 2026-11-30): 12 V, the WiCAN's OBD pin 16 supply, with a 0.2 A limit (K10: the 200 mA
# item covers the boards on the supply; bring-up step 6 read 12.00 V at 200 mA with no CC). The
# runner sets it at the run's start and reads it back before each bench check; the settings name
# the service as "supply": {"socket": ...}, and a bench run without that key is refused before
# its take. The emulated suite has no plan: it needs no bench.
SUPPLY = SupplyPlan(volts=12.0, amps=0.2)
# The power cycle before an OTA load off wican_autoarm (gen-inhibit reviewer, 2026-12-01, after run
# gen-inhibit-bench_20261201T194024_f1cc). That run ended on A2, which ends live. With the replay
# stopped, the board latched an abort ("bus lost"), and the end pass's load of wican_man stopped:
# the core's flasher disarms an armed board under the runner's hold and needs the page clean after
# the disarm (FLASH-SPEC O7), and a disarm does not clear that latch. So the suite's "ota" flasher
# (make_hooks, cycled_first) reads the page first. If the board runs CYCLE_FROM, under the runner's
# hold it turns the bench supply's output off, waits CYCLE_OFF_S, and powers up at the run's
# setpoint (the client's power_up: off, setpoint, limit, on, settled), as the runner calls the
# supply (this suite's role, the runner's pid: the flasher runs in the runner's process). Then it
# reads the page until it shows a new boot (uptime_ms below the read before the cycle), at most
# CYCLE_TRIES reads CYCLE_GAP_S apart, and hands over to the core's flasher. The board then boots
# armed with nothing latched, whichever case ran last. This covers the end pass's idle-safe load
# and a later group's load alike. Each cycle writes wican_cycle_<stamp>.json in the flash's folder.
CYCLE_FROM = "wican_autoarm"
CYCLE_OFF_S = 2.0           # case B's cut was 2 s off, and gave a power-on boot
CYCLE_TRIES = 20
CYCLE_GAP_S = 3.0
# The start hook's way out of the WiCAN's ROM download mode (make_hooks, rom_release; the gen-inhibit
# reviewer, 2026-12-05, item 2): the charge-interposer's runs leave the WiCAN there (their wican_mode
# hold), and its page does not answer. Their runs in wican_mode off leave it unpowered and off USB
# instead (user ruling, 2026-12-05), and the runner's supply step powers it on just before the start
# hook. On an unread page the start runs bench/wican_rom.py release (an esptool watchdog reset, only
# when the chip answers its ROM loader; nothing when it does not, or is not on USB), then reads the
# page until it answers: on 2026-12-05 the page answered within a minute of the reset. A page still
# unread is left to wican_reboot.py, which fails saying so.
ROM_BOOT_TRIES = 12
ROM_BOOT_GAP_S = 5.0
# the pinned esptool's verify_flash line, once per file; only the pinned version's counts
VERIFY_OK = GE.VERIFY_OK

ROLE = "tester (gen-inhibit)"
HOST = "192.168.80.1"
# Every WiCAN image's retry policy in the core's flasher (FLASH-SPEC O11): this suite's ota()
# at 40ecfa5e, moved into the core (2026-11-16)
OTA_RETRY = "dual-slot"
# The bench harness: bench/ of the gi_tools folder the settings name (moved from
# SeaDrive, goal 20, 2026-10-22). In a check's argv it is this placeholder, which the
# core fills from the settings, so no local path is recorded; the hooks join gi_tools
# themselves (harness_dir). Its data stays in SeaDrive, found through REVERSE_IT_DIR.
HARNESS = "{gi_tools}/bench"


def harness_dir(settings):
    return os.path.join(need(settings, "gi_tools"), "bench")
# The X2 jammer B5_B8 runs on (the x2_pin move, gen-inhibit reviewer's order, 2026-11-16, after
# B5-B8 passed on it but for B7, VERIFICATION.md 12.4): the ESP-IDF port's archive row in
# gi_paths.x2_test_images("jammer"), pinnable, written by x2_flash_custody.py's row route
# (x2_test_images SPEC T6, T7, T9), which checks the row's files, sizes, hashes and app
# descriptor before esptool writes. Until then the PlatformIO build a89ece8c, by
# flash-jammer --build after a custody dump.
JAMMER_ROW = "ea762c62044cb5c6"
JAMMER_VARIANT = "jammer"


def jammer_desc(image):
    """What the X2 runs once the x2-jammer flasher has run, for B5_B8's records
    (GI_JAMMER, x2_jam_cases.py --jammer; 2026-11-16): the row the flasher writes."""
    return ("x2_jammer row %s, variant %s (x2_flash_custody.py flash-jammer --no-dump --row, then verify-row)"
            % (image.params["row"], image.params["variant"]))


SSID_RX = re.compile(r"SoftAP `(WiCAN_[0-9a-fA-F]*)`")
SHA_RX = re.compile(r"^[0-9a-f]{64}$")
TEXT_EXT = (".txt", ".json", ".log", ".csv", ".md")
PORT_RX = re.compile(r"could not open port|PermissionError|FileNotFoundError", re.I)


class IdentifyError(Exception):
    """identify could not look; not the same as "on none of the images"."""


def kvaser_link_down(settings, logdir):
    """After the charge-interposer's X2 identify (gen-inhibit reviewer, 2026-11-18, condition 1):
    its bench_powerup_round's mode_link brings the Kvaser's link UP and leaves it up, and an UP
    kvaser_usb link ACKs with no socket open. Every check starts with the link DOWN (a check that
    uses the Kvaser brings it up itself through kvaser_bus), so it is brought down here and
    read back, through the harness's kvaser_bus.link_down, and the read-back is written to
    kvaser_link_after_identify_<stamp>.json in logdir. Raises IdentifyError when it is not
    down, so the core stops the bench. On a CANlib Kvaser (off Linux) a closed channel does
    not ACK: nothing to do, None. Tests replace this function."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_suite_kvaser_bus", os.path.join(harness_dir(settings),
                                                                                   "kvaser_bus.py"))
    kb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kb)
    if kb.backend() != "socketcan":
        return None
    try:
        got = kb.link_down()
    except kb.KvaserLinkError as e:
        raise IdentifyError("after the X2's identify the Kvaser's link is not shown down: %s" % e)
    path = os.path.join(logdir, "kvaser_link_after_identify_%s.json" % time.strftime("%Y%m%dT%H%M%S"))
    with open(path, "w", encoding="ascii") as f:
        json.dump({"after": "bench_identify", "link": got}, f, sort_keys=True)
    return got


B27_SKIP = ("needs the WiCAN's USB console: the USB console checks stay out of the suite and run by hand "
            "(user, 2026-11-30, option (a)); from 2026-12-05 the WiCAN's USB stays plugged in through an "
            "adapter that cuts its 5 V, so the WiCAN is on USB only while the bench supply is on")

# No check captures the host's Wi-Fi since topic (E) (spec 3 and 9.3, user 2026-11-19: B11raw judged
# in the request-to-reply window, B21 at the client), so the capture checks and their skip on a host
# with no capture interface (run cb08, 2026-11-19) are gone (the gen-inhibit reviewer, answer to
# b07f7984).


def need(settings, key):
    v = settings.get(key)
    if not v:
        raise ValueError("settings.%s is not set" % key)
    return v


def wican_ssid(bench_holder):
    with open(bench_holder, encoding="utf-8") as f:
        m = SSID_RX.search(f.read())
    if not m:
        raise ValueError("no WiCAN SoftAP SSID in %s" % bench_holder)
    return m.group(1)


def wican_board(settings):
    """The facts of the WiCAN the settings name (gi_board), or ValueError: the images are its."""
    try:
        return GB.from_settings(settings)
    except GB.Refused as e:
        raise ValueError(str(e))


# B12's seven restarts, by board, as baseline_b_otagroup.sh's rt step names their files. On the WiCAN
# Pro each crash runs on each core (2026-12-29; restart_guard G5, user, Q178).
B12_CYCLES = {
    "wican_v3": ("live_reboot", "live_crash", "live_crash", "live_reboot", "live_reboot", "live_crash", "off_reboot"),
    "wican_pro": ("live_reboot", "live_crash_illegal_core0", "live_crash_illegal_core1", "live_reboot",
                  "live_crash_abort_core0", "live_crash_abort_core1", "off_reboot")}


def wican_builds(settings):
    """{image name: its variant (firmware/vtrux_build.json), built in build/<variant> in gi_images}, for
    the board the settings name (gi_board's builds; 2026-12-29, one table per board; one table, the
    OBD's, before). No wican_man2 since 2026-10-25: reproducible builds (step 0b) make it
    byte-identical to wican_man. wican_forceinh is spec 6.5's force-inhibit test build (2026-12-13);
    wican_autoarm boots armed in INHIBIT: in IDLE_UNSAFE (2026-11-30)."""
    return {"wican_" + image: variant for image, variant in wican_board(settings)["builds"].items()}


def variant_dir(images_dir, variant, sep=os.sep):
    """Where a variant's image is in gi_images: build/<variant>, the shared tooling's dev
    build folder (shared/tools R31; port stage (b), 2026-11-28). sep "/" for an argv
    placeholder, which names no local path."""
    return sep.join((images_dir, "build", variant))


def has_prod(settings):
    """True when the settings name a prod tree (gi_prod_dir). Without one (user, 2026-12-16,
    through the gen-inhibit reviewer: no prod build for individual bench tests) the suite has
    no wican_prod image and no prod group, so no run of it can select a prod image."""
    return bool(settings.get("gi_prod_dir"))


def boot_reference(settings):
    """(bootloader.bin path, record): what the start's boot check compares the WiCAN's 0x0
    with. With a prod tree, the prod build's, as before; without one, the wican_man dev
    build's in gi_images, of the same gi_commit (user, 2026-12-16, through the gen-inhibit
    reviewer). The record names the build, the path and the file's sha256 (None when it
    cannot be read: wican_boot.py then refuses the check)."""
    if has_prod(settings):
        build = "prod build %s" % settings.get("gi_commit")
        path = os.path.join(settings["gi_prod_dir"], "bootloader", "bootloader.bin")
    else:
        variant = wican_builds(settings)["wican_man"]
        build = "dev build %s of %s (gi_images; no prod tree in the settings)" % (variant, settings.get("gi_commit"))
        path = os.path.join(variant_dir(need(settings, "gi_images"), variant), "bootloader", "bootloader.bin")
    try:
        with open(path, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
    except OSError:
        sha = None
    return path, {"build": build, "path": path, "sha256": sha}


def image_bin(folder, board):
    """The one app image in folder that is the named board's (its file name says so, spec 12.3 item 3)."""
    got = GB.image_files(folder, board)
    if len(got) != 1:
        raise ValueError("%d images of the %s in %s, want 1" % (len(got), board, folder))
    return got[0]


def elf_sha256_of_bin(path):
    """The app descriptor's ELF SHA-256 (offset 0xB0 of an ESP32 app image)."""
    with open(path, "rb") as f:
        head = f.read(0xD0)
    if len(head) < 0xD0 or head[0] != 0xE9 or head[0x20:0x24] != b"\x32\x54\xcd\xab":
        raise ValueError("%s is not an ESP32 app image with a descriptor" % path)
    return head[0xB0:0xD0].hex()


# ---------------------------------------------------------------- the judge adapter

def judged(*ids):
    """A core judge running suite_judges' judges on the check's own folder. Each result
    is named by its judge (sub), which is the id in the baseline index."""
    def judge(run):
        out = []
        for cid in ids:
            for r in SJ.judge_one(cid, run.outdir):
                out.append(Result(r["verdict"], sub=cid, detail=r["detail"],
                                  figures={k: Figure(v["value"], v["unit"]) for k, v in r["figures"].items()}))
        if run.rc != 0:
            out.append(Result("ERROR", sub="rc", detail="the runner script exited %s (see check.log)" % run.rc))
        return out
    judge.ids = ids
    return judge


def interlock_judged(cid):
    """Spec 6.6's bench cases (the 12.4 row "failed-start count", Q96; gen-inhibit tester,
    2026-12-15): the interlock_bench run in <cid>_interlock_bench_run.txt judged as B20 is
    (suite_judges.interlock_cases). Not in the baseline index, so no .ids; a non-zero exit of
    the step adds ERROR sub=rc."""
    def judge(run):
        try:
            with open(os.path.join(run.outdir, "%s_interlock_bench_run.txt" % cid), encoding="utf-8",
                      errors="replace") as f:
                t = f.read()
        except OSError as e:
            return [Result("ERROR", sub=cid, detail="no %s_interlock_bench_run.txt to read: %s" % (cid, e))]
        out = [Result(r["verdict"], sub=cid, detail=r["detail"],
                      figures={k: Figure(v["value"], v["unit"]) for k, v in r["figures"].items()})
               for r in SJ.interlock_cases(t, cid)]
        if run.rc != 0:
            out.append(Result("ERROR", sub="rc", detail="the runner script exited %s (see check.log)" % run.rc))
        return out
    return judge


FORCE_JUDGE_FILE = "FORCE_judge.json"


def force_replay_judged(run):
    """The force-inhibit bench replay (spec 12.4 "force-inhibit", bench half; gen-inhibit tester,
    2026-12-13): the verdict force_replay_judge.py wrote to FORCE_judge.json, PASS, FAIL or VOID,
    with its reasons. Not the exit code alone: the core's exit_code_judge reads the judge's VOID
    (exit 2) as FAIL. No judge file, or another verdict in it, is ERROR; a non-zero exit of the
    step (the replay did not end) adds ERROR sub=rc. Not in the baseline index, so no .ids."""
    out = []
    try:
        with open(os.path.join(run.outdir, FORCE_JUDGE_FILE), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        d = None
        out.append(Result("ERROR", sub="FORCEreplay", detail="no %s to read: %s" % (FORCE_JUDGE_FILE, e)))
    if d is not None:
        v = d.get("verdict") if isinstance(d, dict) else None
        if v in ("PASS", "FAIL", "VOID"):
            facts = d.get("facts") or {}
            detail = "; ".join(d.get("reasons") or []) or "no reason against the row"
            detail += " (first unanswered VCM 0x051 at %s, place %s after t300 + 0.3 s)" % (
                facts.get("first_unanswered"), facts.get("first_unanswered_place"))
            out.append(Result(v, sub="FORCEreplay", detail=detail))
        else:
            out.append(Result("ERROR", sub="FORCEreplay",
                              detail="%s's verdict %r is not PASS, FAIL or VOID" % (FORCE_JUDGE_FILE, v)))
    if run.rc != 0:
        out.append(Result("ERROR", sub="rc", detail="the runner script exited %s (see check.log)" % run.rc))
    return out


# ---------------------------------------------------------------- flashers and identify

def _py(settings):
    return list(((settings.get("hosts") or {}).get("local") or {}).get("python") or ["py", "-3.14", "-B"])


def _run(argv, logpath, env_extra, cwd, timeout):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", **env_extra)
    with open(logpath, "w", encoding="utf-8") as f:
        try:
            p = subprocess.run(argv, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT, timeout=timeout)
            return p.returncode
        except subprocess.TimeoutExpired:
            f.write("\nTIMED OUT after %s s\n" % timeout)
            return None


def _x2_write(image, params, settings, logdir):
    """The core's own esptool flasher (vtrux_bench.run.flash): md5s, the chip_id and MAC check,
    verified writes, the auto-reset check after. The hold and jammer flashers write x2_app
    through it first."""
    from vtrux_bench.run.flash import esptool_flash
    return esptool_flash(image, params, settings, logdir)


def esptool_env(settings):
    """{GI_ESPTOOL_ARGV: settings.esptool.argv as JSON} for the harness tools, or {} when the
    settings name none (the tools then refuse, naming the variable)."""
    argv = (settings.get("esptool") or {}).get("argv")
    return {GE.ENV: json.dumps(argv)} if argv else {}


def serial_env(settings):
    """{GI_X2_DEVICE, GI_WICAN_DEVICE, GI_WICAN_BOARD} for the harness tools, from
    settings.esptool.device and settings.wican.usb_device (gi_serial.py; DEVICES-SPEC S1,
    2026-11-12) and settings.wican.board (gi_board.py, 2026-12-29). What the settings do not name
    is left out, and the tools that need it refuse, naming the variable. A board name that is not
    a WiCAN's raises GB.Refused."""
    return dict(GS.env_from_settings(settings), **GB.env_from_settings(settings))


def x2_port(settings, logdir, use):
    """The X2's port, resolved by the core flasher's own device_port from settings.esptool
    (on Linux its device by USB IDs; a port setting is refused there, DEVICES-SPEC S1), and
    written to serial_device_<use>.txt in logdir in the core's serial_device.txt form, with
    what it was used for (S3). Raises IdentifyError when it cannot be had."""
    from vtrux_bench.run import flash as CF
    et = settings.get("esptool") or {}
    try:
        port, dev = CF.device_port({}, et)
    except CF.SD.Refused as e:
        raise IdentifyError("the X2's port (%s): %s" % (use, e))
    with open(os.path.join(logdir, "serial_device_%s.txt" % use), "w", encoding="utf-8") as f:
        f.write("used by: %s\nport: %s\n" % (X2_PORT_USES[use], port))
        for k in CF.SD.KEYS + ("usb", "tty"):
            f.write("%s: %s\n" % (k, (dev or {}).get(k)))
    return port


# what serial_device_<use>.txt says the X2's resolved port was used for
X2_PORT_USES = {
    "x2_verify": "x2_verify: esptool verify_flash --port",
    # The interposer's bench_identify (interposer_code) reads settings["serial_port"] as a
    # port name. It is handed a copy of the settings with serial_port set to the by-id path
    # resolved here, so no tty name is written in this suite's settings (gen-inhibit
    # reviewer, 2026-11-12, who asked for the hand-off to be recorded beside the S3 entry).
    "bench_identify": "bench_identify (charge-interposer), handed as settings.serial_port in a "
                      "copy of the settings",
}


def x2_verify(settings, files, logpath):
    """esptool verify_flash of [[offset, path], ...] on the X2's port: True when esptool exits 0
    and prints the pinned version's verify line once per file, False when it read a different
    flash. Raises IdentifyError when it could not look (no esptool settings, an argv of another
    form or another version than the pin, no single device for the X2's USB IDs, a port that
    would not open, a timeout). Writes nothing. The log starts with the version read; the port
    and the IDs matched are in serial_device_x2_verify.txt beside it."""
    et = settings.get("esptool") or {}
    argv0 = et.get("argv")
    if not argv0:
        raise IdentifyError("settings.esptool needs argv to verify the X2's flash")
    try:
        argv0 = GE.check_form(argv0)
        ver = GE.check_version(argv0)
    except GE.Refused as e:
        raise IdentifyError("x2_verify: %s" % e)
    port = x2_port(settings, os.path.dirname(os.path.abspath(logpath)), "x2_verify")
    cmd = argv0 + ["--port", port, "--baud", str(et.get("baud") or 921600), "verify_flash"]
    for off, path in files:
        cmd += [str(off), path]
    rc = _run(cmd, logpath, {}, None, 300)
    t = _text(logpath)
    with open(logpath, "w", encoding="utf-8") as f:
        f.write("esptool version: %s (pinned %s)\n%s" % (ver, GE.PINNED, t))
    if rc is None:
        raise IdentifyError("esptool verify_flash timed out (see %s)" % os.path.basename(logpath))
    if PORT_RX.search(t) or "Failed to connect" in t:
        raise IdentifyError("esptool verify_flash could not reach the X2 (rc %s)" % rc)
    return rc == 0 and t.count(VERIFY_OK) == len(files)


def wican_page():
    with urllib.request.urlopen("http://%s/gen_inhibit" % HOST, timeout=8) as r:
        return json.load(r)


def supply_client(settings):
    """The bench supply's client as the runner calls it (the core's RunSupply: this suite's role
    and the runner's pid; the "ota" flasher runs in the runner's process), at the socket the
    settings name. ValueError when they name none."""
    from vtrux_bench.run import supply_run as SR
    cfg = SR.config(settings)
    if cfg is None:
        raise ValueError("the settings name no bench supply (\"supply\": {\"socket\": ...})")
    return SR.SC.Supply(ROLE, os.getpid(), socket_path=cfg["socket"])


def join_hotspot(settings):
    """(ok, why): joins the WiCAN's hotspot through the Wi-Fi backend settings.ota chooses
    (gi_wifi; the phone selects its saved network explicitly and puts the host's /32 route
    to the device through it). Settings without a usable ota block join nothing, saying why."""
    try:
        cfg = GW.config(settings.get("ota"))
    except GW.Refused as e:
        return False, "no join: %s" % e
    return GW.join(cfg)


def ota_tools_env(settings, ssid):
    """{GI_OTA_SETTINGS: the settings.ota block} for the tools, or {} without one; and the
    variable settings.ota.ssid_env names filled with bench-holder.md's SSID in this process,
    where the core's flasher reads it. ValueError when that variable already holds another
    SSID, or the block names a host other than the suite's."""
    ota = settings.get("ota")
    if not ota:
        return {}
    if (ota.get("host") or HOST) != HOST:
        raise ValueError("settings.ota.host is %s; the suite and its tools reach the WiCAN at %s"
                         % (ota.get("host"), HOST))
    var = ota.get("ssid_env")
    if var:
        have = os.environ.get(var)
        if have and have != ssid:
            raise ValueError("the environment variable %s (settings.ota.ssid_env) holds an SSID other than "
                             "bench-holder.md's" % var)
        os.environ[var] = ssid
    return {GW.ENV: GW.env_value(ota)}


_sleep = time.sleep


def new_records(folder, pattern, before):
    """The records a tool wrote in this call: an older one must not stand in for it."""
    return sorted(set(glob.glob(os.path.join(folder, pattern))) - before)


def _text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def make_hooks(settings, ssid, images=None):
    """images: the suite's {name: Image}, filled in after this is called; the OTA's
    dual-slot restore looks up the build the WiCAN is running in it."""
    images = {} if images is None else images
    root = need(settings, "reverse_it")
    harness = harness_dir(settings)
    # GI_FW_TOOLS is retired (2026-10-22): the bench tools find gen-inhibit/tools/ as
    # their parent, and refuse it if set. REVERSE_IT_DIR is where their data is.
    base_env = {"GI_WICAN_SSID": ssid, "REVERSE_IT_DIR": root, "INTERPOSER_CODE": settings.get("interposer_code") or ""}
    base_env.update(esptool_env(settings))     # GI_ESPTOOL_ARGV (gi_esptool.py, 2026-11-11)
    base_env.update(serial_env(settings))      # GI_X2_DEVICE, GI_WICAN_DEVICE (gi_serial.py, 2026-11-12)
    # ssid_env's variable filled for the core's flasher (2026-11-16), and GI_OTA_SETTINGS for
    # the hooks' tools: wican_reboot.py rejoins the hotspot through it (2026-11-18; before,
    # its value was dropped and the phone was never asked back after a reboot)
    base_env.update(ota_tools_env(settings, ssid))

    def redact(paths):
        """The SSID out of every text file named; anything else (a flash dump) untouched."""
        for p in paths:
            if os.path.splitext(p)[1].lower() not in TEXT_EXT:
                continue
            try:
                s = _text(p)
            except OSError:
                continue
            if ssid in s:
                with open(p, "w", encoding="utf-8") as f:
                    f.write(s.replace(ssid, "<GI_WICAN_SSID>"))

    def run(argv, logpath, env_extra, timeout):
        """A hook's tool, from the reverse-it root; then the SSID out of its log and of
        every text record it left in the log folder."""
        before = set(os.listdir(os.path.dirname(logpath)))
        rc = _run(argv, logpath, env_extra, root, timeout)
        d = os.path.dirname(logpath)
        redact([logpath] + [os.path.join(d, n) for n in sorted(set(os.listdir(d)) - before)])
        return rc

    x2_last = {}     # what identify last read off the X2 in this process ("read"), or nothing

    def x2_app_first(settings_, logdir):
        """Puts the X2 on x2_app unless identify last read it there: the pinned files through the
        core's esptool flasher, then identify must read x2_app's identity. Returns None when the
        X2 is on x2_app (detail in x2_last["first"]), else the flasher's failure dict."""
        app = images["x2_app"]
        read = x2_last.get("read")
        if read == app.expect:
            x2_last["first"] = "on x2_app already (read %s)" % read
            return None
        sub = os.path.join(logdir, "x2_app_first")
        os.makedirs(sub, exist_ok=True)
        res = _x2_write(app, app.params, settings_, sub)
        if not res.get("ok"):
            return dict(ok=False, phase="x2-app-first:%s" % res.get("phase"), recoverable=res.get("recoverable"),
                        detail="writing x2_app first (the X2 read %s) failed: %s" % (read, res.get("detail")))
        try:
            got = identify(app, None, sub)
        except Exception as e:      # could not look: the core would not flash on that either
            return dict(ok=False, phase="x2-app-first:identify", recoverable=True,
                        detail="wrote x2_app first (the X2 read %s), then identify failed: %r" % (read, e))
        if got != app.expect:
            return dict(ok=False, phase="x2-app-first:identify", recoverable=True,
                        detail="wrote x2_app first (the X2 read %s), but identify read %s" % (read, got))
        x2_last["first"] = "x2_app written first (the X2 read %s): %s; read %s" % (read, res.get("detail"), got)
        return None

    def x2_hold(image, params, settings_, logdir):
        """x2_app first (so a hold is a hold of x2_app), then x2_hold.py hold."""
        bad = x2_app_first(settings_, logdir)
        if bad:
            return bad
        first = x2_last.get("first")
        txt = os.path.join(logdir, "x2_hold_hold_%s.txt" % time.strftime("%Y%m%dT%H%M%S"))
        rc = run(_py(settings_) + [os.path.join(harness, "x2_hold.py"), "hold"], txt,
                 dict(base_env, GI_RUNS_DIR=logdir), 180)
        t = _text(txt)
        ok = rc == 0 and "TX (GPIO7) not driven" in t
        line = [ln for ln in t.splitlines() if "TX (GPIO7)" in ln]
        return dict(ok=ok, phase="hold", detail="%s; %s (rc %s)" % (first, line[-1] if line else "no pin line", rc),
                    recoverable=True)

    def x2_jammer(image, params, settings_, logdir):
        """x2_app first, then the jammer from its archive row (x2_flash_custody flash-jammer
        --no-dump --row --variant), then verify-row, which is the board's identity (the
        banner prints 9 digits of the ELF; x2_test_images T8). No custody dump: x2_app_first
        leaves the board on the pinned x2_app, and the gen-inhibit reviewer's custody ruling
        for the row route (2026-11-13) dumps only a board found on an image other than the
        pin. x2_app comes back from x2_pin.json through its flasher with the next group that
        needs it, or at the end pass as the X2's idle-safe image (the jammer is marked not
        safe to leave idle)."""
        bad = x2_app_first(settings_, logdir)
        if bad:
            return bad
        env = dict(base_env, GI_RUNS_DIR=logdir)
        py = _py(settings_)
        custody = os.path.join(harness, "x2_flash_custody.py")
        row = ["--row", params["row"], "--variant", params["variant"]]
        fl = os.path.join(logdir, "custody_flash_jammer.txt")
        rc = run(py + [custody, "flash-jammer", "--no-dump"] + row, fl, env, 900)
        if rc != 0:
            return dict(ok=False, phase="flash-jammer", detail="flash-jammer rc %s" % rc, recoverable=False)
        vr = os.path.join(logdir, "custody_verify_row.txt")
        before = set(glob.glob(os.path.join(logdir, "x2_flash_custody_verify-row_*.json")))
        rc = run(py + [custody, "verify-row"] + row, vr, env, 900)
        recs = new_records(logdir, "x2_flash_custody_verify-row_*.json", before)
        verdict = None
        if len(recs) == 1:
            with open(recs[0], encoding="utf-8") as f:
                verdict = json.load(f).get("verdict")
        if rc != 0 or verdict != "PASS":
            return dict(ok=False, phase="verify-row", detail="verify-row rc %s, %d records, verdict %s"
                        % (rc, len(recs), verdict), recoverable=False)
        return dict(ok=True, phase="done", detail="%s; jammer row %s (%s); verify-row PASS (%s)" % (
            x2_last.get("first"), params["row"], params["variant"], os.path.basename(recs[0])), recoverable=True)

    def wican_read():
        """The WiCAN's page, or IdentifyError (could not look)."""
        for attempt in range(3):
            try:
                return wican_page()
            except Exception as e:
                last = e
                if attempt == 0:
                    join_hotspot(settings)      # the backend settings.ota chooses (2026-11-16)
                _sleep(3)
        raise IdentifyError("the WiCAN's /gen_inhibit could not be read: %r" % (last,))

    def wican_sha():
        """The WiCAN's elf_sha256 off its page, or IdentifyError (could not look)."""
        page = wican_read()
        sha = page.get("elf_sha256") if isinstance(page, dict) else None
        if not (isinstance(sha, str) and SHA_RX.match(sha)):
            raise IdentifyError("the WiCAN's page has no elf_sha256 (%r)" % (sha,))
        return sha

    def identify(image, ctx, logdir):
        """What the board is on, whatever image is wanted: the engine compares it with
        image.expect. None means "on none of these"; a tool that could not look RAISES,
        and the engine then stops the bench without flashing (core df5d2ec on). Each X2
        read is kept for the hold and jammer flashers (x2_app_first); a failed one clears it."""
        if image.board == "wican":
            return wican_sha()
        x2_last.pop("read", None)
        got = x2_identify(image, ctx, logdir)
        x2_last["read"] = got
        return got

    def x2_slcan_pinned(logdir, stamp):
        """True when the X2's flash holds x2_slcan's pinned app at its offset (verify_flash)."""
        sl = images.get("x2_slcan")
        if sl is None or not sl.params.get("app"):
            return False
        return x2_verify(settings, [sl.params["app"]], os.path.join(logdir, "x2_slcan_verify_%s.txt" % stamp))

    def x2_identify(image, ctx, logdir):
        stamp = time.strftime("%Y%m%dT%H%M%S")
        # The X2, in an order that cannot disturb what it finds. 1: the pins, read
        # without a reset, find a hold (on a running image esptool cannot sync).
        txt = os.path.join(logdir, "x2_hold_pins_%s.txt" % stamp)
        before = set(glob.glob(os.path.join(logdir, "x2_hold_pins_*.json")))
        rc = run(_py(settings) + [os.path.join(harness, "x2_hold.py"), "pins"], txt,
                 dict(base_env, GI_RUNS_DIR=logdir), 120)
        t = _text(txt)
        recs = new_records(logdir, "x2_hold_pins_*.json", before)
        if len(recs) != 1:
            raise IdentifyError("x2_hold pins wrote %d records, want 1 (rc %s)" % (len(recs), rc))
        if PORT_RX.search(t + _text(recs[-1])):     # esptool's errors are in the record
            raise IdentifyError("x2_hold pins could not open the X2's port (rc %s)" % rc)
        # A port that takes no input (an esptool call past x2_hold's own limit, or its Write
        # timeout) is no hold: the reason is written to the log folder, and step 2 reads the
        # board, as for a running app that gives "No serial data" (gen-inhibit reviewer,
        # ruling (b), 2026-11-30). Before, five blocked calls ran into the 120 s here with no
        # output, and identify stopped.
        try:
            blocked = json.loads(_text(recs[-1])).get("blocked")
        except (ValueError, AttributeError):
            raise IdentifyError("x2_hold pins wrote a record that is not a JSON object (rc %s)" % rc)
        if blocked:
            with open(os.path.join(logdir, "x2_identify_blocked_%s.txt" % stamp), "w", encoding="utf-8") as f:
                f.write("x2_hold pins (rc %s): esptool blocked on the X2's port: %s. The X2 takes no input "
                        "on its USB serial port, so it is not held; step 2 (bench_identify, with a reset) "
                        "reads it.\n" % (rc, blocked))
        elif rc == 0 and "TX (GPIO7) not driven" in t:
            return "held:not driven"
        # 2: the charge-interposer tester's identify (resets the board): its own image, slcan.
        import bench_identify as BI
        bi_settings = dict(settings, serial_port=x2_port(settings, logdir, "bench_identify"))
        try:
            got = BI.identify(image, ctx, logdir, bi_settings)
        finally:
            # its mode_link leaves the Kvaser UP and ACKing: down again, read back, whatever it
            # found (gen-inhibit reviewer, 2026-11-18); a failed down stops the bench
            kvaser_link_down(settings, logdir)
        if got and got.startswith("slcan:"):
            # any SLCAN build gives the same answers: the pinned app must be on the flash too
            return got if x2_slcan_pinned(logdir, stamp) else got + ":unpinned"
        if got:
            return got
        # 3: the jammer answers ID with its banner. Sent only to a board 1 and 2 do not know.
        txt = os.path.join(logdir, "x2_jammer_id_%s.txt" % stamp)
        before = set(glob.glob(os.path.join(logdir, "x2_jammer_id_*.json")))
        rc = run(_py(settings) + [os.path.join(harness, "x2_jammer.py"), "id"], txt,
                 dict(base_env, GI_RUNS_DIR=logdir), 120)
        recs = new_records(logdir, "x2_jammer_id_*.json", before)
        if len(recs) != 1:
            raise IdentifyError("x2_jammer id wrote %d records, want 1 (rc %s)" % (len(recs), rc))
        with open(recs[-1], encoding="utf-8") as f:
            jrec = json.load(f)
        # A reset of the X2 between the console's open and the reply (the port lost or
        # reopened, or an uptime shorter than the time since the open) is not explained by
        # anything identify did: it stops the bench rather than reading "on none of the
        # images" (gen-inhibit reviewer, 2026-11-11).
        if jrec.get("reset_since_open") is True:
            raise IdentifyError("x2_jammer id: the X2 reset after its console was opened "
                                "(reset_since_open), which nothing in identify explains")
        return "jammer:banner" if jrec.get("banner_ok") else None

    def rom_release(logdir, stamp):
        """The start's way out of the ROM download mode the charge-interposer's runs leave the
        WiCAN in (its wican_mode hold; gen-inhibit reviewer, 2026-12-05, item 2), run when the
        page cannot be read: bench/wican_rom.py release, its record wican_rom_start_<stamp>.json
        in logdir. Released, not held, or not on USB yet, the page is then read until it answers
        (ROM_BOOT_TRIES reads ROM_BOOT_GAP_S apart, each with wican_read's rejoin): after a
        charge-interposer run in wican_mode off the WiCAN was unpowered and off USB, and the
        runner's supply step has only just powered it on. -> {ok, detail, held, released,
        record, page}: not ok when the tool refused, left no record, or could not release."""
        rec_path = os.path.join(logdir, "wican_rom_start_%s.json" % stamp)
        rc = run(_py(settings) + [os.path.join(harness, "wican_rom.py"), "release", "--out", rec_path],
                 rec_path[:-len(".json")] + ".txt", base_env, 300)
        try:
            with open(rec_path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            return dict(ok=False, detail="wican_rom.py left no record (rc %s)" % rc, record=None)
        out = dict(held=rec.get("held"), released=rec.get("released"), record=os.path.basename(rec_path),
                   detail="wican_rom.py: %s" % rec.get("detail"))
        if rc != 0 or rec.get("exit") != 0:
            what = "held in its ROM download mode, not released" if rec.get("held") else "refused"
            return dict(out, ok=False, detail="START: the WiCAN's page did not answer, and wican_rom.py %s "
                        "(rc %s): %s" % (what, rc, rec.get("detail")))
        # Released, or not held: either way the board may still be booting (released, or just
        # powered on by the runner's supply step after a run that left it unpowered and off USB;
        # user ruling, 2026-12-05). The page is read until it answers.
        out["page"] = "no answer in %d reads" % ROM_BOOT_TRIES
        for i in range(ROM_BOOT_TRIES):
            try:
                wican_sha()
                out["page"] = "answered at read %d" % (i + 1)
                break
            except IdentifyError:
                _sleep(ROM_BOOT_GAP_S)
        return dict(out, ok=True)

    def boot_check(logdir, stamp):
        """The start's bootloader check (gen-inhibit tester, 2026-12-12; the gen-inhibit reviewer's
        item (c) of the jammer bootloader finding): bench/wican_boot.py check of the bootloader at
        0x0 against boot_reference's bootloader.bin: the prod build's (gi_prod_dir's
        bootloader/bootloader.bin), or with no prod tree in the settings the wican_man dev build's
        of the same gi_commit (2026-12-16), recorded as "reference"; over the WiCAN's
        USB, which the bench has whenever the supply is on. Its verify resets the WiCAN into its
        ROM loader, and the tool releases it after. A serial load that writes 0x0 (the charge
        interposer's WiCAN test images do) changes the bootloader, and OTA and the USB loads at
        0xd000 and 0x10000 never put it back; on the jammer test image's bootloader a new image
        booted in state NEW and was never rolled back (B27 try 1 on 7edc49af). -> {ok, detail,
        exit, before, record}: ok only on exit 0 (the build's bootloader, and released)."""
        rec_path = os.path.join(logdir, "wican_boot_start_%s.json" % stamp)
        built, reference = boot_reference(settings)
        rc = run(_py(settings) + [os.path.join(harness, "wican_boot.py"), "check", "--built", built,
                                  "--out", rec_path], rec_path[:-len(".json")] + ".txt", base_env, 600)
        try:
            with open(rec_path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            return dict(ok=False, detail="START: wican_boot.py left no record (rc %s)" % rc, record=None)
        out = dict(exit=rec.get("exit"), before=rec.get("before"), record=os.path.basename(rec_path),
                   reference=reference, detail="wican_boot.py: %s" % rec.get("detail"))
        if rc != 0 or rec.get("exit") != 0:
            return dict(out, ok=False, detail="START: the WiCAN's bootloader check did not pass (wican_boot.py "
                        "rc %s): %s" % (rc, rec.get("detail")))
        return dict(out, ok=True)

    def board_step(step):
        """The core's on_start / on_end for the WiCAN (port plan, board images step 4; user
        2026-10-20): wican_reboot.py reboots it, reads the page until a new boot shows,
        disarms whatever comes up armed, and passes only on a SW reset, mode 0, nothing
        latched or disabled, and the image (start: any image the page names, one of this
        suite's or not; an unknown one is recorded as found_unknown with its hash and as
        differing from the first, so the core's flasher loads the first image over it
        (gen-inhibit reviewer, 2026-11-18); end: the one the core believes the board is
        on). The X2 has no such step. At the start, a page that cannot be read first goes to
        rom_release (bench/wican_rom.py: out of the ROM download mode the charge-interposer's
        runs leave the WiCAN in; 2026-12-05), whose result is found["rom"]; one that fails
        fails the step before wican_reboot.py runs. Before all of that, the start (and so every
        resume) runs boot_check (bench/wican_boot.py check, 2026-12-12), whose result is
        found["boot"]; a bootloader that is not the prod build's fails the step, and nothing
        else runs."""
        def hook(board, image, ctx, logdir):
            if board != "wican":
                return dict(ok=True, detail="no %s step for the %s" % (step, board))
            stamp = time.strftime("%Y%m%dT%H%M%S")
            rec_path = os.path.join(logdir, "wican_reboot_%s_%s.json" % (step, stamp))
            known = []
            for n, im in sorted(images.items()):
                if im.board == "wican":
                    known += ["--known", "%s=%s" % (n, im.expect)]
            if step == "start":
                want = ["--first", image.name]
            else:
                want = ["--want", image.name] if image is not None else ["--want-unknown"]
            rom = boot = None
            if step == "start":
                # the bootloader first, at every start and resume (2026-12-12): a mismatch stops
                # the bench before anything is identified or flashed
                boot = boot_check(logdir, stamp)
                if not boot["ok"]:
                    return dict(ok=False, detail=boot["detail"], found={"boot": boot})
            try:
                wican_sha()          # joins the WiCAN's AP when its page cannot be read
            except IdentifyError:
                if step == "start":
                    rom = rom_release(logdir, stamp)
                    if not rom["ok"]:
                        return dict(ok=False, detail=rom["detail"], found={"rom": rom})
                # else wican_reboot.py finds no page and fails, saying so
            rc = run(_py(settings) + [os.path.join(harness, "wican_reboot.py"), "--label", "%s %s" % (step, board),
                                      "--out", rec_path] + known + want,
                     rec_path[:-len(".json")] + ".txt", base_env, 300)
            try:
                with open(rec_path, encoding="utf-8") as f:
                    rec = json.load(f)
            except (OSError, ValueError):
                return dict(ok=False, detail="wican_reboot.py left no record (rc %s)" % rc)
            before = rec.get("before") or {}
            found = {k: rec.get(k) for k in ("found_image", "found_sha", "found_unknown",
                                             "differs_from_first", "came_up_armed", "disarmed")}
            found.update(before_mode=before.get("mode"),
                         before_latched=(before.get("reasons") or {}).get("abort_latched"),
                         record=os.path.basename(rec_path))
            if rom is not None:
                found["rom"] = rom
            if boot is not None:
                found["boot"] = boot
            return dict(ok=rc == 0 and rec.get("verdict") == "PASS",
                        detail=rec.get("detail") or "wican_reboot.py rc %s" % rc, found=found)
        return hook

    # The WiCAN's OTA: the core's flasher with this suite's identify and images (dual-slot,
    # FLASH-SPEC O11; core 2026.11.16.5). It takes the runner's hold (takes_hold).
    from vtrux_bench.run import ota as OTA

    def cycle(before, settings_, logdir, hold):
        """(ok, text): the power cycle off CYCLE_FROM (see CYCLE_FROM): under the runner's hold
        only, the output off, CYCLE_OFF_S, power_up at SUPPLY; then the page until it shows a
        new boot. Recorded in logdir as wican_cycle_<stamp>.json."""
        path = os.path.join(logdir, "wican_cycle_%s.json" % time.strftime("%Y%m%dT%H%M%S"))
        rec = {"from": CYCLE_FROM, "before": OTA.state(before), "off_s": CYCLE_OFF_S,
               "plan": {"volts": SUPPLY.volts, "amps": SUPPLY.amps}}

        def done(ok, text):
            rec.update(ok=ok, detail=text)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                json.dump(rec, f, indent=1, sort_keys=True)
            return ok, text
        held, why = OTA.is_held(hold)
        rec["hold"] = why
        what = "the WiCAN read %s" % CYCLE_FROM
        if not held:
            return done(False, "%s; not power-cycled: the bench is not held by the runner (%s)" % (what, why))
        try:
            c = supply_client(settings_)
            t_off = time.time()
            c.output(False)
            _sleep(CYCLE_OFF_S)
            got = c.power_up(SUPPLY.volts, SUPPLY.amps)
            rec["supply"] = {"off_sent": t_off, "on_settled": time.time(),
                             "volts_out": (got or {}).get("volts_out") if isinstance(got, dict) else None}
        except Exception as e:      # noqa: BLE001 -- a refusal, an unsettled output, no service
            return done(False, "%s; the power cycle failed: %s: %s" % (what, type(e).__name__, e))
        up0 = before.get("uptime_ms")
        last = "no read"
        for i in range(CYCLE_TRIES):
            if i:
                _sleep(CYCLE_GAP_S)
            try:
                p = wican_page()
            except Exception as e:      # noqa: BLE001 -- the board still booting, or the hotspot
                last = "page not read: %r" % (e,)
                if i % 5 == 0:
                    join_hotspot(settings_)
                continue
            up = p.get("uptime_ms") if isinstance(p, dict) else None
            if isinstance(up, int) and isinstance(up0, int) and up < up0:
                rec["after"] = OTA.state(p)
                r = rec["after"]["reasons"]
                return done(True, "%s: power-cycled (off %.1f s, on at %s V); a new boot: uptime %d ms "
                            "(%d before), mode %s, abort_latched %s" % (
                                what, CYCLE_OFF_S, SUPPLY.volts, up, up0, p.get("mode"), r.get("abort_latched")))
            last = "no new boot: uptime_ms %r, %r before the cycle" % (up, up0)
        return done(False, "%s; power-cycled, and the page showed no new boot in %d reads: %s"
                    % (what, CYCLE_TRIES, last))

    def cycled_first(core):
        """The suite's "ota" flasher: core (the core's flasher), after the power cycle off
        CYCLE_FROM when the page reads it. A failed cycle sends nothing and is not recoverable."""
        def flasher(image, params, settings_, logdir, hold=None):
            marked = images.get(CYCLE_FROM)
            try:
                before = wican_read()
            except IdentifyError:
                before = None       # the core's flasher looks again, and says why it cannot
            on = before.get("elf_sha256") if isinstance(before, dict) else None
            if marked is None or on != marked.expect:
                return core(image, params, settings_, logdir, hold=hold)
            ok, text = cycle(before, settings_, logdir, hold)
            if not ok:
                return dict(ok=False, phase="cycle", detail="%s: nothing sent" % text, recoverable=False)
            out = core(image, params, settings_, logdir, hold=hold)
            return dict(out, detail="%s; %s" % (text, out.get("detail")))
        flasher.takes_hold = True
        return flasher

    ota = cycled_first(OTA.make_flasher(identify=wican_sha, images=images))
    return dict(redact=redact, ota=ota, x2_hold=x2_hold, x2_jammer=x2_jammer, identify=identify,
                on_start=board_step("start"), on_end=board_step("release"))


# ---------------------------------------------------------------- the suite

# The pinned installs gi_tools' bench tools load (gen-inhibit reviewer, 2026-11-18, gap 1): each
# pin tool's own `check`, run from the gi_tools folder, so it looks in that worktree's scratch/.
# Run gen-inhibit-bench_20261118T141143_de6e pointed at a fresh gi_tools worktree with neither
# installed, and nearly every check raised CanrePinError or CanToolsPinError.
PIN_CHECKS = (("canre", ("bench", "canre_pin.py")), ("can-tools", ("can_tools_pin.py",)))


def pins_installed(settings):
    """ValueError unless every pin tool in PIN_CHECKS passes `check` in settings.gi_tools;
    the refusal names each that failed, with its last line, and the install command."""
    tools = need(settings, "gi_tools")
    bad = []
    for name, rel in PIN_CHECKS:
        argv = _py(settings) + [os.path.join(tools, *rel), "check"]
        try:
            p = subprocess.run(argv, capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=120,
                               env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            rc, said = p.returncode, (p.stderr.strip() or p.stdout.strip())
        except (OSError, subprocess.TimeoutExpired) as e:
            rc, said = None, "could not run: %s" % e
        if rc != 0:
            bad.append("%s (rc %s): %s" % (name, rc, said.splitlines()[-1] if said else "no output"))
    if bad:
        raise ValueError("settings.gi_tools %s lacks its pinned installs; run each pin tool's install "
                         "there (%s): %s" % (tools, ", ".join("/".join(r) + " install" for _, r in PIN_CHECKS),
                                             "; ".join(bad)))


def interposer_code_at(settings):
    """The read-only charge-interposer checkout interposer_code names must be clean at
    interposer_code_commit (gen-inhibit reviewer, 2026-11-16), so the run record names the
    interposer code the X2's identify ran. ValueError otherwise."""
    commit = need(settings, "interposer_code_commit")
    st = tree_at(need(settings, "interposer_code"), commit)
    if not (st["at"] and st["clean"]):
        raise ValueError("settings.interposer_code is not a clean checkout at interposer_code_commit %s "
                         "(head %s, clean %s)" % (commit, st["head"], st["clean"]))
    return st


def x2_pinned(settings):
    """The X2's pinned images (vtrux_pins.images.load) from settings.x2_pin_dir, or ValueError. The old
    setting x2_images is refused: it named the files and identities, which are the pin's now."""
    if "x2_images" in settings:
        raise ValueError("settings.x2_images is retired (2026-11-10): the X2's images are pinned in "
                         "gen-inhibit/tools/x2_pin.json; give only x2_pin_dir, the folder holding their files")
    try:
        pin = X2I.load(X2_PIN_FILE, need(settings, "x2_pin_dir"))
    except (X2I.Refused, X2I.Mismatch) as e:
        raise ValueError("the X2's pinned images: %s" % e)
    missing = [n for n in X2_IMAGES if n not in pin["images"]]
    if missing:
        raise ValueError("the X2's pin has no %s" % ", ".join(missing))
    return pin


def suite(settings):
    root = need(settings, "reverse_it")
    commit = need(settings, "gi_commit")
    images_dir = need(settings, "gi_images")
    prod_dir = settings["gi_prod_dir"] if has_prod(settings) else None     # optional since 2026-12-16
    ssid = wican_ssid(need(settings, "bench_holder"))
    need(settings, "gi_can1_termination")      # NONODE's --termination: read on the bench by a person
    need(settings, "gi_wican_power")           # B5_B8's power text: read on the bench by a person
    board, builds = wican_board(settings)["board"], wican_builds(settings)     # before the hooks take it
    images = {}
    hooks = make_hooks(settings, ssid, images)
    try:
        GW.config(settings.get("ota"))      # the core's own check of the block, before a run
    except GW.Refused as e:
        raise ValueError("settings.ota: %s" % e)
    interposer_code_at(settings)
    pins_installed(settings)                # before the bench is taken (reviewer, 2026-11-18)
    H = HARNESS

    desc = {}
    for name, d in builds.items():
        b = image_bin(variant_dir(images_dir, d), board)
        images[name] = Image(name, "ota", {"bin": b, "retry": OTA_RETRY}, elf_sha256_of_bin(b), board="wican")
        desc[name] = "image %s %s (elf %s)" % (commit, d, images[name].expect[:8])
    if prod_dir:
        b = image_bin(prod_dir, board)
        images["wican_prod"] = Image("wican_prod", "ota", {"bin": b, "retry": OTA_RETRY}, elf_sha256_of_bin(b),
                                     board="wican")
        desc["wican_prod"] = "image %s prod (elf %s)" % (commit, images["wican_prod"].expect[:8])
    pin = x2_pinned(settings)
    for name in X2_IMAGES:
        p = pin["images"][name]
        images[name] = Image(name, "esptool", {"files": p["files"], "md5": p["md5"], "app": p["app"]},
                             p["identity"], board="x2", note="pin %s (x2_pin.json)" % pin["pin"])
    images["x2_held"] = Image("x2_held", "x2-hold", {}, "held:not driven", board="x2",
                              note="x2_app, then in ROM download mode, CAN1 TX not driven (x2_hold.py)")
    images["x2_jammer"] = Image("x2_jammer", "x2-jammer",
                                {"row": JAMMER_ROW, "variant": JAMMER_VARIANT},
                                "jammer:banner", board="x2",
                                note="x2_app, then x2_flash_custody: the jammer row %s (%s), verify-row"
                                % (JAMMER_ROW, JAMMER_VARIANT))
    for name, why in IDLE_UNSAFE.items():
        images[name].idle_safe = False
        images[name].note += "; not safe to leave idle: " + why
    # C1r and C1 upload wican_rt while wican_man runs (gen-inhibit reviewer, ruling (a), 2026-12-01),
    # and the boot after the cut tells the two apart only by elf_sha256. One ELF is refused here,
    # before the take (run gen-inhibit-bench_20261201T131347_174a: the prod stand-in it uploaded
    # was _man's ELF, and upload_cut_probe refused at the upload, with the bench taken).
    if images["wican_rt"].expect == images["wican_man"].expect:
        raise ValueError("C1r and C1 upload wican_rt while wican_man runs, and the two are one ELF "
                         "(elf_sha256 %s...): the boot after the cut cannot tell them apart"
                         % images["wican_man"].expect[:8])

    env0 = {"GI_OUT": "{outdir}", "GI_RUNS_DIR": "{outdir}", "GI_COMMIT": commit, "REVERSE_IT_DIR": "{reverse_it}",
            "GI_IMAGES": "{gi_images}", "GI_WICAN_SSID": ssid, "INTERPOSER_CODE": "{interposer_code}",
            # the WiCAN's power for every record, as read on the bench (2026-11-16: baseline_b_hand,
            # baseline_b_otagroup and baseline_b_jam refuse without it; they wrote "USB unplugged")
            "GI_WICAN_POWER": "{gi_wican_power}"}
    # the settings.ota block for the tools' joins (gi_wifi), its braces doubled for the core's
    # placeholder formatting
    env0.update({k: v.replace("{", "{{").replace("}", "}}") for k, v in ota_tools_env(settings, ssid).items()})
    # the esptool argv and the boards' USB IDs for the checks' tools, as the hooks' base_env has
    # them, braces doubled likewise (run gen-inhibit-bench_20261119T032517_cb08: B5-B8's jammer
    # refused "GI_X2_DEVICE is not set", and NONODE's `x2_hold.py pins` refused "GI_ESPTOOL_ARGV
    # is not set"; gen-inhibit reviewer, 2026-11-19)
    env0.update({k: v.replace("{", "{{").replace("}", "}}") for k, v in esptool_env(settings).items()})
    env0.update({k: v.replace("{", "{{").replace("}", "}}") for k, v in serial_env(settings).items()})

    def chk(cid, script, args, judge=None, outputs=(), timeout=3600, pw="wican_man", env=None, cls="wallclock",
            supply="keep"):
        e = dict(env0, GI_PW_IMAGE=desc[pw])
        e.update(env or {})
        kw = dict(id=cid, argv=["{bash}", "%s/%s" % (H, script)] + list(args), cwd="{reverse_it}", env=e,
                  timeout_s=timeout, cls=cls, outputs=list(outputs) + ["check.log"], supply=supply)
        if judge:
            kw["judge"] = judge
        return Check(**kw)

    def desk(cid, step, inputs, judge, outputs):
        return chk(cid, "baseline_b_desk.sh", [step] + ["{run_dir}/%s" % i for i in inputs], judge, outputs,
                   timeout=1800, cls="light")

    C = commit
    # argv names the images through the settings, so a plan line carries no local path
    man_bin = variant_dir("{gi_images}", builds["wican_man"], sep="/") + "/" \
        + os.path.basename(images["wican_man"].params["bin"])
    groups = [
        Group("man_app", needs_lock=True, image=["wican_man", "x2_app"], checks=[
            chk("B1", "baseline_b_hand.sh", ["B1"], judged("B1"), ["B1_slcan_refusal_stdout.txt"], 1200),
            chk("B2app", "baseline_b_hand.sh", ["B2app"], None, timeout=1200),
            chk("B3arms", "baseline_b3_golive.sh", [], None, timeout=3600),
            desk("B3", "B3", ["man_app/B3arms"], judged("B3"), ["B3_golive_stale_check.txt", "B3_mode_entry_analysis.txt"]),
            desk("B24", "B24", ["man_app/B2app", "man_app/B3arms"], judged("B24"), ["B24_frame_content_%s.txt" % C]),
            chk("B4", "baseline_b_noX2.sh", ["B4"], judged("B4"), ["B4_skip_method_stdout.txt"], 1800),
            chk("B11arms", "baseline_b_noX2.sh", ["B11"], None, timeout=1800),
            desk("B11", "B11", ["man_app/B11arms"], judged("B11"), ["B11_quiesce_analysis.txt"]),
            chk("B11rawarms", "baseline_b_noX2.sh", ["B11raw"], None, timeout=1800),
            desk("B11raw", "B11raw", ["man_app/B11rawarms"], judged("B11raw"),
                 ["B11raw_window_judge.txt", "B11raw_quiesce_analysis.txt"]),
            chk("B13arms", "baseline_b_noX2.sh", ["B13"], None, timeout=1800),
            chk("B15", "baseline_b_hand.sh", ["B15"], judged("B15"), ["B15_wican_segment_probe.txt"], 900),
            chk("B16", "baseline_b_hand.sh", ["B16"], judged("B16"), ["B16_page_only_baseline.txt"], 900),
            chk("B17a", "baseline_b_hand.sh", ["B17a"], judged("B17a"), ["B17_spec11_page_%s_man.txt" % C], 600),
            chk("B18", "baseline_b_hand.sh", ["B18"], judged("B18"), ["B18_diag_build_page_check.txt"], 600),
            chk("B20", "baseline_b_hand.sh", ["B20"], judged("B20"), ["B20_interlock_bench_run.txt"], 5400),
            # FC (spec 12.4 "failed-start count", bench half; added 2026-12-15, user, Q96): spec 6.6's
            # four cases on the _man image; B20 runs them too, so FC is for a partial run without B20
            chk("FC", "baseline_b_hand.sh", ["FC"], interlock_judged("FC"), ["FC_interlock_bench_run.txt"], 1800),
            # HOLD and HOLDflash (spec 12.4 "hold" and gate condition 11's B5 clause, bench half; added
            # 2026-12-16, user, Q99 to Q104): spec 6.7's nine cases on the _man image (B20 runs them too,
            # so HOLD is for a partial run without B20), judged as B20 is; and the row's "no flash write
            # on either request", hold_flash.py over USB, judged on its exit
            chk("HOLD", "baseline_b_hand.sh", ["HOLD"], interlock_judged("HOLD"), ["HOLD_interlock_bench_run.txt"],
                2400),
            chk("HOLDflash", "baseline_b_hand.sh", ["HOLDflash"], None, ["HOLDflash_hold_flash.txt"], 1200),
            # HOLDflash's device-level can-fail (the gen-inhibit reviewer, 2026-12-16; Q45's conditions):
            # a config store between two reads must show in them; the config restored; judged on its exit
            chk("HOLDcanfail", "baseline_b_hand.sh", ["HOLDcanfail"], None, ["HOLDcanfail_hold_flash.txt"], 1200),
            desk("B25", "B25", ["man_app/B20"], judged("B25"), ["B25_keystate_rekey-long_%s.txt" % C]),
            chk("B21", "baseline_b21.sh", [man_bin], judged("B21"),
                ["B21_bench_flash_guard.txt", "B21_bench_ota_guard.txt",
                 "B21_client_multipart_%s.txt" % C, "B21_client_image_%s.txt" % C], 3600),
            # F4 (gen-inhibit reviewer, 2026-11-26; tester, 2026-11-27): RESPOND's receive loss over
            # time from the mode POST, into live traffic. A measurement, so no judge: the arms pass on
            # their exit, the desk step on the profile's (1 when it counts a record out).
            # B28 (spec 12.4 "A disarm waits for the frame on the wire", bench half; added 2026-12-08, user,
            # F5; tester, 2026-12-09): repeated disarms from live INHIBIT on the replay, 0 witness error
            # frames (those after an arm are counted apart and printed, 2026-12-30);
            # disarm_wire_bench.py, judged on its exit
            chk("B28", "baseline_b_hand.sh", ["B28"], None, ["B28_disarm_wire_bench.txt"], 1800),
            # B29 (spec 12.4 "The bus settings are fixed", bench half; added 2026-12-08, user, Q39; the config
            # round trip as the user ruled Q45, 2026-12-09): bus_settings_bench.py, judged on its exit
            chk("B29", "baseline_b_hand.sh", ["B29"], None, ["B29_bus_settings_bench.txt"], 1800),
            # DECIDE (spec 12.4 "The decide histogram", bench half; added 2026-12-12, user, Q68; the gen-inhibit
            # reviewer's ruling (c), 2026-12-12): INHIBIT then PASSIVE on the replay, 10 min each, part (a) of
            # the run's decide max (decide_ceiling/CEIL below; a reference since Q97, 2026-12-15, each page
            # judged against spec 12.3's 1600 us limit); decide_ceiling.py measure, judged on its exit
            chk("DECIDE", "baseline_b_hand.sh", ["DECIDE"], None, ["DECIDE_decide_ceiling.txt"], 3600),
            chk("F4arms", "baseline_b_hand.sh", ["F4"], None, timeout=3600),
            desk("F4", "F4", ["man_app/F4arms"], None, ["F4_respond_entry_profile.txt", "F4_mode_entry_analysis.txt"]),
        ]),
        Group("man_held", needs_lock=True, image=["wican_man", "x2_held"], checks=[
            chk("B2held", "baseline_b_hand.sh", ["B2held"], None, timeout=1200),
            desk("B2", "B2", ["man_app/B2app", "man_held/B2held"], judged("B2"), ["B2_x2_presence_count.txt"]),
            chk("B9", "baseline_b_hand.sh", ["B9"], judged("B9"), ["B9_wrong_bitrate_calibrate.txt"], 900),
            chk("B14", "baseline_b_hand.sh", ["B14"], judged("B14"), ["B14_observe_ack_probe.txt"], 900),
            chk("NONODE", "baseline_b_hand.sh", ["NONODE"], judged("NONODE"), ["NONODE_nonode_bench.txt"], 1200,
                env={"GI_TERMINATION": "{gi_can1_termination}", "GI_MAN_SHA": images["wican_man"].expect}),
            desk("B13", "B13", ["man_app/B13arms", "man_app/B2app", "man_held/B2held"], judged("B13"),
                 ["B13_passive_analysis.txt", "B13_respond_booking_check.txt"]),
        ]),
    ]
    ota_env = {"GI_NO_OTA": "1"}
    otag = lambda cid, step, judge, outputs, pw, t=3600: chk(
        cid, "baseline_b_otagroup.sh", ["{gi_images}", "{gi_prod_dir}" if prod_dir else "none"] + step.split(), judge,
        outputs, t, pw, ota_env)
    groups += [
        Group("rt", needs_lock=True, image=["wican_rt", "x2_app"], checks=[
            otag("B12", "rt", judged("B12"), ["B12_%d_%s.txt" % (k, n) for k, n in enumerate(B12_CYCLES[board], 1)]
                 + ["B12_core_refused.txt", "B19_present_rt.txt"], "wican_rt")]),
        Group("txabort", needs_lock=True, image=["wican_txabort", "x2_app"], checks=[
            otag("B23", "txabort", judged("B23"), ["B23_txabort_bench.txt", "B19_present_txabort.txt"], "wican_txabort")]),
        # F5 (gen-inhibit tracker F5, shared/twai_port T13's 2026-11-27 addition): the probe's no-acknowledge modes on
        # the _txabort image, the X2 held so no node ACKs; a measurement judged on its exit (unacked_bench.py: 1 when
        # the positive control fails or a call fails, 2 refused)
        Group("txabort_held", needs_lock=True, image=["wican_txabort", "x2_held"], checks=[
            chk("F5unacked", "baseline_b_hand.sh", ["F5"], None, ["F5_unacked_bench.txt"], 1800, "wican_txabort")]),
        Group("abortwin", needs_lock=True, image=["wican_abortwin", "x2_app"], checks=[
            otag("abortwin", "abortwin", None, ["B19_present_abortwin.txt"], "wican_abortwin")]),
        # B19 present on spec 6.5's forceinh build (gen-inhibit reviewer, 2026-12-13, Q1); judged in B19present.
        # FORCEreplay (spec 12.4 "force-inhibit", bench half; gen-inhibit/main 5943d7f6): the night-1 M-mode
        # slice on the same board, judged on force_replay_judge.py's verdict (force_replay_judged)
        Group("forceinh", needs_lock=True, image=["wican_forceinh", "x2_app"], checks=[
            otag("forceinh", "forceinh", None, ["B19_present_forceinh.txt"], "wican_forceinh"),
            otag("FORCEreplay", "forcereplay", force_replay_judged, ["FORCE_replay.txt", "FORCE_judge.txt"],
                 "wican_forceinh", 1800),
            # FCforce (spec 12.4 "failed-start count", its force-inhibit clause; added 2026-12-15, user,
            # Q96): interlock_bench's failcount-force on the forceinh image
            chk("FCforce", "baseline_b_hand.sh", ["FCforce"], interlock_judged("FCforce"),
                ["FCforce_interlock_bench_run.txt"], 1800, "wican_forceinh")]),
        Group("rxq", needs_lock=True, image=["wican_rxq", "x2_app"], checks=[
            otag("B26", "rxq", judged("B26"), ["B26_rxq_idle_a.txt", "B26_rxq_idle_b.txt", "B26_rxq_loaded.txt",
                                               "B19_present_rxq.txt"], "wican_rxq"),
            # B17b on rxq after B26 (reviewer, 2026-10-25): an OTA to a different binary, then the page names
            # it; until then on _man2, which reproducible builds made identical to _man.
            otag("B17b", "rxq_page", judged("B17b"), ["B17_spec11_page_%s_rxq.txt" % C], "wican_rxq"),
            desk("B19present", "B19present", ["rt/B12", "txabort/B23", "abortwin/abortwin", "rxq/B26",
                                              "forceinh/forceinh"],
                 judged("B19present"), [])]),
        # only with a prod tree in the settings (has_prod; user, 2026-12-16, through the gen-inhibit
        # reviewer): without one there is no prod group, so no check of the run can select a prod image
        *([Group("prod", needs_lock=True, image=["wican_prod", "x2_app"], checks=[
            otag("B19absent", "prod prod_rxq30", judged("B19absent", "B19page"),
                 ["B19_absent_prod.txt", "B19_absent_prod_txabort.txt", "B19_absent_prod_rxq_gap30.txt",
                  "B19_spec11_page_prod.txt"], "wican_prod")])] if prod_dir else []),
        Group("man_jammer", needs_lock=True, image=["wican_man", "x2_jammer"], checks=[
            chk("B5_B8", "baseline_b_jam.sh", ["jam"], judged("B5", "B6", "B7", "B8"),
                ["B5_livetrain_p5000.txt"] + ["B5_livetrain_p2000_run%d.txt" % r for r in (1, 2, 3)]
                # B6 at spec 7's 200 (n10/n9 until 2026-12-16)
                + ["B6_threshold_n200_lead%s.txt" % l for l in ("1.5", "5", "8.5")]
                + ["B6_threshold_n199_lead%s.txt" % l for l in ("1.5", "5")] + ["B7_busoff_rearm.txt", "B8_busoff.txt"],
                5400, env={"GI_JAMMER": jammer_desc(images["x2_jammer"]), "GI_WICAN_POWER": "{gi_wican_power}"}),
            # B10 (trip 6 across a re-arm): its floods the jammer's pulse train since 2026-12-17 (the
            # gen-inhibit reviewer, after bench run 1fe2: canmain's bursts could not make spec 7's 200
            # events); in man_held, on baseline_b_hand.sh, until then
            chk("B10", "baseline_b_jam.sh", ["B10"], judged("B10"), ["B10_trip6_rearm_check.txt"], 1200,
                env={"GI_JAMMER": jammer_desc(images["x2_jammer"]), "GI_WICAN_POWER": "{gi_wican_power}"})]),
        Group("man_slcan", needs_lock=True, image=["wican_man", "x2_slcan"], checks=[
            chk("B22", "baseline_b22.sh", [], judged("B22"),
                ["B22_case3_%s_man_a.txt" % C, "B22_case3_%s_man_b.txt" % C], 1800),
            Check(id="B27", argv=["true"], skip=B27_SKIP)]),
        # The auto-arm build's power cases (spec 12.4's auto-arm row, changed 2026-11-30, user; the auto-arm
        # supply batch, gen-inhibit reviewer, 2026-11-30): autoarm_supply_cases.py, each check turning the
        # bench supply's output off and on itself (DEVICES-SPEC K8, supply "cycles"), judged on its exit.
        # A1r (gen-inhibit reviewer, 2026-12-01): A1's restart figure, a /system_reboot in place of the
        # power-on, so the output stays on at the setpoint in force (supply "keep").
        # A4 (2026-12-09; the gen-inhibit reviewer's reading of the F4 row's bench clause): the first boot
        # after an OTA load of the auto-arm image into the replay goes live with no skip, trip 7 or
        # overrun, and a reboot keeps the image (marked valid, no roll back); supply "keep".
        Group("autoarm", needs_lock=True, image=["wican_autoarm", "x2_app"], checks=[
            chk(cid, "baseline_b_hand.sh", [cid], None, ["%s_autoarm_supply_cases.txt" % cid, "%s_summary.json" % cid],
                t, "wican_autoarm", supply=sup)
            for cid, t, sup in (("A1", 1800, "cycles"), ("A1r", 1800, "keep"), ("A2", 1200, "cycles"),
                                ("A3", 3600, "cycles"), ("B", 1200, "cycles"),
                                # A4 (spec 12.4 "The boot's flash writes come before going live", bench
                                # clause (a); 2026-12-09): an OTA of the image itself, then a reboot
                                ("A4", 2400, "keep"))]),
        # C1r (the auto-arm supply batch, gen-inhibit reviewer, 2026-11-30): upload_cut_probe.py's kill kind,
        # the rehearsal of spec 12.4's "a power cut during an OTA upload" (not a spec row; user, 2026-11-30:
        # a rehearsal for our own testing, because the USB recovery is not set up yet). wican_rt is
        # uploaded (ruling (a), 2026-12-01; the prod stand-in before) and cut at 50 % ACKed, then
        # /system_reboot; two runs; judged on the script's exit.
        # C1, that row: the powercut kind at 25 % and 75 % ACKed, the check turning the output off and on
        # itself (supply "cycles").
        Group("upload_cut", needs_lock=True, image=["wican_man", "x2_app"], checks=[
            chk("C1r", "baseline_b_hand.sh", ["C1r"], None,
                [f % n for n in (1, 2) for f in ("C1r_upload_cut_kill_at0.5_run%d.txt",
                                                 "C1r_upload_cut_kill_at0.5_run%d.json")],
                1800),
            chk("C1", "baseline_b_hand.sh", ["C1"], None,
                [f % (at, n) for at, n in (("0.25", 1), ("0.75", 2)) for f in (
                    "C1_upload_cut_powercut_at%s_run%d.txt", "C1_upload_cut_powercut_at%s_run%d.json")],
                1800, supply="cycles"),
            # CEIL, the run's decide max (spec 12.4 "The decide histogram", bench half; 2026-12-12, the
            # gen-inhibit reviewer's ruling (c)): the last check of the last group, so it reads every page the
            # run saved before it. Per mode, the larger of (a) man_app/DECIDE's figure and (b) the largest
            # decide.max_us over those pages, naming the check; a desk step, no hardware. Since Q97 (user,
            # 2026-12-15) that max is a reference only, and the check FAILs on any page over spec 12.3's
            # fixed 1600 us limit. Its argv names the
            # whole run folder, not a check's, so reads() gives it no inputs: a re-run of CEIL alone reads only
            # its own run.
            chk("CEIL", "baseline_b_desk.sh", ["DECIDEceil", "{run_dir}"], None,
                ["decide_ceiling.json", "decide_ceiling.txt"], 1800, cls="light")]),
    ]

    return Suite(
        name="gen-inhibit-bench", role=ROLE, groups=groups, images=images, code_info=code_info_for(settings, images, pin),
        requires="gen-inhibit-emulated",   # user, 2026-10-17: the emulated run on this code first
        idle_safe_images=dict(IDLE_SAFE),
        supply=SUPPLY,
        flashers={"ota": hooks["ota"], "x2-hold": hooks["x2_hold"], "x2-jammer": hooks["x2_jammer"]},
        identify=hooks["identify"], redact=hooks["redact"],
        on_start=hooks["on_start"], on_end=hooks["on_end"])


bench = suite


def reads(s):
    """{"group/check": ["group/check", ...]}: the checks whose folders a check's argv
    names ({run_dir}/<group>/<check>, the desk steps). A re-run of a check takes these
    with it, since a new run's folder holds only what that run ran."""
    out = {}
    for g in s.groups:
        for c in g.checks:
            out["%s/%s" % (g.name, c.id)] = [a[len("{run_dir}/"):] for a in c.argv if a.startswith("{run_dir}/")]
    return out


def app_version(path):
    """The app descriptor's version field (the commit the image says it was built from)."""
    with open(path, "rb") as f:
        head = f.read(0x50)
    return head[0x30:0x50].split(b"\0", 1)[0].decode("ascii", "replace")


def git_state(path):
    def g(*a):
        try:
            return subprocess.run(["git", "-C", path] + list(a), capture_output=True, text=True,
                                  timeout=30).stdout.strip()
        except Exception:
            return None
    head = g("rev-parse", "HEAD")
    st = g("status", "--porcelain")
    return {"head": head or None, "clean": None if st is None else st == ""}


def tree_at(path, commit):
    """{"head", "clean", "at"}: the tree's HEAD, whether it is clean, and whether HEAD
    is the commit (a short commit is a prefix of HEAD)."""
    st = git_state(path)
    st["at"] = bool(st["head"] and commit and st["head"].startswith(commit))
    return st


def core_pin():
    """The core's pin as the record keeps it (port plan goal 20 item 8: the tag, the commit
    and the digest), checked again: {"tag", "commit", "digest", "folder"}."""
    c = GS.core_pin().check()
    return {k: c[k] for k in ("tag", "commit", "digest", "folder")}


def code_info_for(settings, images, pin=None):
    """What the record keeps about the code (user, 2026-10-17), and what the core's
    Suite.requires compares: commit and dirty. Until the code-hash tool exists the
    code is the commit, and only from a clean tree; so dirty is False only when the
    image worktree and the prod tree are both clean at gi_commit and every WiCAN
    image's descriptor names that commit. Read off the trees, never from settings.
    Since 2026-12-16 (user, through the gen-inhibit reviewer), settings with no prod tree
    (has_prod) give a suite with no wican_prod image, and the code is gi_images' alone: clean
    at gi_commit, every image's descriptor naming it; "prod_tree" records which rule ran.
    The X2's pinned images (pin: vtrux_pins.images.load's) record the pin, its sha256 and each
    file's sha256; they are the harness's tools, not the code under test."""
    commit = settings.get("gi_commit")

    def code_info(ctx):
        trees = {"gi_images": tree_at(need(settings, "gi_images"), commit)}
        # without a prod tree (has_prod; user, 2026-12-16): gi_images' alone, and the suite has
        # no wican_prod image; with one, the prod tree must be clean at gi_commit too (run B)
        if has_prod(settings):
            trees["gi_prod_dir"] = tree_at(settings["gi_prod_dir"], commit)
        per = {}
        for n, im in images.items():
            b = im.params.get("bin")
            if not b:
                per[n] = {"board": im.board, "expect": im.expect, "code_hash": None, "note": im.note}
                if pin and n in pin["images"]:
                    per[n].update(pin=pin["pin"], pin_sha256=pin["pin_sha256"],
                                  sha256=dict(pin["images"][n]["sha256"]))
                continue
            tree = trees["gi_prod_dir" if n == "wican_prod" else "gi_images"]
            v = app_version(b)
            per[n] = {"board": im.board, "elf_sha256": im.expect, "code_hash": None,
                      "commit_clean": "%s clean=%s" % (v, tree["clean"] and tree["at"] and v == commit)}
        clean = all(t["clean"] and t["at"] for t in trees.values()) and all(
            app_version(im.params["bin"]) == commit for im in images.values() if im.params.get("bin"))
        return {"commit": commit, "dirty": not clean, "code_hash": None, "trees": trees, "images": per,
                "prod_tree": has_prod(settings),
                "gi_tools": git_state(need(settings, "gi_tools")), "core": core_pin(),
                "interposer_code": dict(tree_at(need(settings, "interposer_code"),
                                                settings.get("interposer_code_commit")),
                                        commit=settings.get("interposer_code_commit"))}
    return code_info


def emulated_code_info(settings):
    """The emulated suite's code: gi_fw, clean at gi_commit (same rule as the bench's)."""
    commit = settings.get("gi_commit")

    def code_info(ctx):
        t = tree_at(need(settings, "gi_fw"), commit)
        return {"commit": commit, "dirty": not (t["clean"] and t["at"]), "code_hash": None, "gi_fw": t,
                "images": {}, "gi_tools": git_state(need(settings, "gi_tools")), "core": core_pin()}
    return code_info


def emulated(settings):
    """Parts H and C: no hardware, no bench lock (user, 2026-10-17: two suites per
    project). H runs on the host gi_host_ssh names from a git archive of the commit
    (baseline_host_run.sh); C's checks run idf.py here and are build-class, so with
    the placement setting they start in build.slice with every core (core 2026.11.12)."""
    commit = need(settings, "gi_commit")
    C = commit
    # H and B15host run this clone's harness (host-run commit, 2026-10-22), never the
    # host's SeaDrive copy, from a git archive of the commit. The data they read is the
    # reverse-it root gi_host_root names; gi_paths checks the DBCs there against this
    # clone's pins. Both run here through host_target.sh, gi_host_ssh naming this host
    # (the local mode, 2026-11-12; the remote mode retired 2026-12-17). H's record is
    # host_run.log's first line, B15host's its output file's first line, "# local mode:
    # ...", and their judges keep it.
    # NO HOME-FOLDER COPIES (2026-12-17, gen-inhibit reviewer, on the user's order). Each
    # makes its own copy of the commit in gi_fw's worktree's scratch/gen-inhibit-host/ and
    # removes it when it ends, pass or fail. Until then H's copy was ~/gi_baseline_<commit>,
    # B15host copied its files to ~/gi_bench_<commit> and read H's copy, and nothing removed
    # either. So B15host is baseline_host_run.sh --b15host: H's staging, its own copy.
    groups = [
        Group("host", checks=[
            Check(id="H", argv=["{bash}", "%s/baseline_host_run.sh" % HARNESS, C], cwd="{reverse_it}",
                  env={"GI_OUT": "{outdir}", "FW": "{gi_fw}", "REMOTE": "{gi_host_ssh}", "RROOT": "{gi_host_root}"},
                  timeout_s=7200, outputs=["host_run.log"], judge=judged("H")),
            Check(id="B15host", argv=["{bash}", "%s/baseline_host_run.sh" % HARNESS, "--b15host", C],
                  cwd="{reverse_it}", timeout_s=900,
                  env={"GI_OUT": "{outdir}", "FW": "{gi_fw}", "REMOTE": "{gi_host_ssh}", "RROOT": "{gi_host_root}"},
                  outputs=["B15_diag_decode_check_host_%s.txt" % C], judge=judged("B15host")),
        ]),
        Group("build_checks", checks=[
            # c_checks_run.py exports ESP-IDF itself from IDF_PATH and IDF_TOOLS_PATH (the
            # settings' hosts.local.env), as c_checks_run.ps1 did (item 1, 2026-11-16)
            Check(id="C2scan", argv=["%s/c_checks_run.py" % HARNESS, "--clone", "{gi_checks_clone}", "--commit", C,
                                     "--components", "{gi_components}", "--outdir", "{outdir}"],
                  python=True, cwd="{reverse_it}", timeout_s=7200, cls="build",
                  outputs=["scan_scope_check_%s.txt" % C],
                  judge=judged("C2scan")),
            Check(id="C1C7", argv=["true"], skip="its command (tester_rows_on_images.py over the built images) is not yet in the suite"),
            Check(id="C3", argv=["true"], skip="its command (test_refusal_pairs.py) is not yet in the suite"),
        ]),
    ]
    return Suite(name="gen-inhibit-emulated", role=ROLE, groups=groups,
                 code_info=emulated_code_info(settings))
