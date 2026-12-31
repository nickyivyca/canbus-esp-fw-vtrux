#!/usr/bin/env python3
"""E3 / spec 12.4 row 22: the build-output checks, run on the image to flash.

    python3 build_output.py                       # newest build/*.bin
    python3 build_output.py --bin build/wican-fw_obd_abc1234.bin
    python3 build_output.py --ref-repo <a worktree of this repo>
    python3 build_output.py --records <a folder of release records>   # default $REVERSE_IT_DIR/firmware/builds/gen-inhibit

WHAT ROW 22 ASKS FOR, and each is a separate check below:

    1  CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y
    2  secure boot and flash encryption unset
    3  CONFIG_EFUSE_VIRTUAL off
    4  CONFIG_TWAI_ISR_IN_IRAM unset
    5  watchdog settings as section 9.1 records
    6  partition table byte-identical to the board's reference
    7  image size against the board's slot
    8  (retired at port step 0c: no `-dirty`)
    9  (retired at port step 0c: GIT_SHA embedded)
    10 the schema doc and the DBC consistent; since 2026-11-23 (schema 9, which retired
       DIAG_FW_VERSION and its row) the committed diag tables regenerated from the DBC
       byte for byte, its DiagSchemaHash its layout hash, and the retired revision
       bytes 0 in the emitted frames (spec 10, 12.3 item 3)

Added 2026-09-26 from review, as the source-check half of two spec 12.4 rows
that nothing implemented:

    11 GEN_INHIBIT_RX_QUEUE_LEN >= 64 (gen_inhibit.c since port step 1b; was
       can.c's CAN_RX_QUEUE_LEN), the override actually applied, and E4's own
       RX_DEPTH equal to it (spec 5.1 item 1)
    12 esp_wifi_set_storage(WIFI_STORAGE_RAM) genuinely called (spec 5.1 item 3)

Added 2026-11-23, stage (b) batch 1 (spec 12.3 item 3, setting 7, and 9.4):

    13 Bluetooth off, CONFIG_BT_ENABLED unset (an sdkconfig row, beside 1-5)

Added 2026-12-29, the port to the WiCAN Pro (spec 2, 12.3 item 3; user, Q155, Q165, Q166):

    14 the image is for its board: the chip in its header, the board in its name, and its
       build's target all name the same one
    15 the console as spec 2 names it for the board, with no secondary console
    16 CONFIG_FREERTOS_HZ 1000
    17 on the WiCAN Pro, the core options of shared/boards B12, and PSRAM off
    18 none of the engine monitor module's code (spec 1, goal 2; user, Q167). No image has the
       module yet, so every image is held to it

TWO BOARDS. An image's board is the chip in its header. A build folder's board is the target
in its project_description.json. board_ref.BOARDS holds what differs. Both boards' builds
share managed_components/, and each configure takes the other board's component out. So a
build can be judged in full only while its own board's component is there: until its board is
built again, the partition row and the two source rows are NO REFERENCE.

BEYOND ROW 22, this file also REFUSES images that are not shipping builds,
because two configurations of one commit share a filename and an embedded
version and so defeat every provenance row above -- only content separates
them. `check_no_instrument` refuses the three measurement builds
(GI_INSTRUMENT_RXQ, _TXABORT, _ABORTWIN); `check_not_rollback_rehearsal`,
added 2026-10-04 after the rehearsal was run, refuses the
OTA_HEALTH_FAULT_INJECT build, which would otherwise roll itself back 60 s
after every boot on the truck.

THE VERSION IS READ FROM THE IMAGE, NOT THE FILENAME. ESP-IDF fixes the output
filename at *configure* time, so `wican-fw_obd_37addf4-dirty.bin` can contain a
build of something else entirely -- a trap already recorded once in this
project. The authoritative string is in the `esp_app_desc_t` structure at offset
0x20 of the app image, and that is what checks 8 and 9 read.

A CHECK WITH NO REFERENCE SAYS SO. Where a comparison needs something this repo
does not hold, the row reports NO REFERENCE rather than inventing a pass -- the
same discipline config_vs_spec.py uses for a number the spec does not state. A
table whose rows do not all mean the same thing is worse than no table.
"""

import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.abspath(os.path.join(HERE, "..", ".."))   # the project folder, gen-inhibit/ since port step 0d
REPO = os.path.join(PROJECT, "firmware")                    # the WiCAN tree: main/, sdkconfig, build/
WORKTREE = os.path.dirname(PROJECT)                         # the repo root: scratch/, repo-relative git paths
sys.path.insert(0, HERE)
import board_ref  # noqa: E402  the board component: the stock partition table (port step 1a)

# The chip an app image is for: esp_image_header_t's chip_id, two bytes at offset 12.
CHIP_ID_OFF = 12

# esp_app_desc_t, at offset 0x20 of an ESP-IDF app image.
APP_DESC_OFF = 0x20
APP_DESC_MAGIC = 0xABCD5432
# The rollback-rehearsal marker as a "_"-delimited token of project_name.
FLT_TOKEN = re.compile(r"_flt(?=_|$)")

rows = []


def row(name, ok, detail, ref_missing=False):
    rows.append((name, ok, detail, ref_missing))


# ----------------------------------------------------------------- sdkconfig --

def load_sdkconfig(build_dir=None):
    """Prefer the build's own sdkconfig over the checked-in one.

    <build_dir>/config/sdkconfig.json is what the image was actually built from;
    ./sdkconfig is what the next build would use. They drift, and the image to
    be flashed is what row 22 asks about.

    `build_dir` COMES FROM THE IMAGE'S OWN PATH (2026-09-27). It used to be
    hard-coded to build/, so checking an image from build-txabort or build-rxq
    read the SHIPPING build's config and still printed "config applies to this
    image: yes" -- true only because those directories happened to be built from
    the same commit with the same sdkconfig. The trust flag exists precisely so
    that a pass is a statement about THIS image, and coincidence is not the
    mechanism it is supposed to rest on. Raised by the reviewing session.
    """
    if build_dir is None:
        build_dir = os.path.join(REPO, "build")
    j = os.path.join(build_dir, "config", "sdkconfig.json")
    if os.path.exists(j):
        import json
        with open(j) as fh:
            return json.load(fh), j

    p = os.path.join(REPO, "sdkconfig")
    cfg = {}
    with open(p) as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            if v == "y":
                cfg[k[len("CONFIG_"):]] = True
            elif v.startswith('"'):
                cfg[k[len("CONFIG_"):]] = v.strip('"')
            else:
                try:
                    cfg[k[len("CONFIG_"):]] = int(v, 0)
                except ValueError:
                    cfg[k[len("CONFIG_"):]] = v
    return cfg, p


def build_dir_version(build_dir=None):
    """The version the given build directory produced, or None."""
    if build_dir is None:
        build_dir = os.path.join(REPO, "build")
    p = os.path.join(build_dir, "project_description.json")
    if not os.path.exists(p):
        return None
    import json
    try:
        with open(p) as fh:
            return json.load(fh).get("project_version")
    except (ValueError, OSError):
        return None


CORES_ROW = "the core options and PSRAM are the board's"


def check_config(cfg, trusted, why, board=None):
    """The sdkconfig rows. board: the image's (board_of_image()); None, and the rows that
    differ by board are NO REFERENCE.

    `trusted` is False when the config on disk is not the config that produced
    the image under test. In that case every row here is reported NO REFERENCE
    rather than as a pass, because a pass would be a statement about a
    different build.

    THIS IS THE DEFECT THE REVIEWING SESSION FOUND on 2026-09-26, and it is the
    same shape as the one config_vs_spec.py was corrected for: a row that looks
    like it checked something, against a reference that does not describe the
    thing being checked. The honest answer to "is secure boot off in this
    image?" when the config belongs to another build is "this cannot tell you",
    not "yes".
    """
    def on(key):
        return cfg.get(key) is True

    def crow(name, ok, detail):
        if not trusted:
            row(name, None, "%s (%s)" % (detail, why), ref_missing=True)
        else:
            row(name, ok, detail)

    # 1 -- rollback must be enabled.
    crow("rollback enabled", on("BOOTLOADER_APP_ROLLBACK_ENABLE"),
        "CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=%s"
        % ("y" if on("BOOTLOADER_APP_ROLLBACK_ENABLE") else "NOT SET"))

    # 2 -- secure boot and flash encryption unset.
    #
    # ONLY THE ENABLES COUNT. This build has SECURE_BOOT_V2_RSA_SUPPORTED and
    # SECURE_BOOT_V2_PREFERRED set, which are a capability and a preference, not
    # the feature -- testing for those would fail a perfectly correct image. The
    # enables are SECURE_BOOT and SECURE_FLASH_ENC_ENABLED.
    sb = on("SECURE_BOOT")
    fe = on("SECURE_FLASH_ENC_ENABLED") or on("FLASH_ENCRYPTION_ENABLED")
    crow("secure boot unset", not sb,
        "CONFIG_SECURE_BOOT=%s (the _SUPPORTED/_PREFERRED flags are ignored "
        "on purpose: they are a capability, not the feature)"
        % ("y -- ENABLED" if sb else "not set"))
    crow("flash encryption unset", not fe,
        "CONFIG_SECURE_FLASH_ENC_ENABLED=%s"
        % ("y -- ENABLED" if fe else "not set"))

    # 3 -- virtual eFuses off. On a real device this being on means eFuse writes
    # go nowhere, so anything that looks burned is not.
    crow("EFUSE_VIRTUAL off", not on("EFUSE_VIRTUAL"),
        "CONFIG_EFUSE_VIRTUAL=%s" % ("y -- ON" if on("EFUSE_VIRTUAL") else "not set"))

    # 4 -- spec 5: stays at the stock setting; three runs put the flash build
    # inside the IRAM build's own spread.
    crow("TWAI_ISR_IN_IRAM unset", not on("TWAI_ISR_IN_IRAM"),
        "CONFIG_TWAI_ISR_IN_IRAM=%s"
        % ("y -- SET" if on("TWAI_ISR_IN_IRAM") else "not set"))

    # 5 -- the watchdogs, as section 9.1 RECORDS them. This is not "the
    # watchdogs are configured well" -- section 9.1 says plainly that neither
    # rescues a hung app, and that changing either is a decision rather than a
    # given. So the check is that the state still matches what was recorded,
    # and it fails if someone changes it silently in either direction.
    wdt_user = on("BOOTLOADER_WDT_DISABLE_IN_USER_CODE")
    wdt_panic = on("ESP_TASK_WDT_PANIC")
    crow("bootloader WDT still boot-only", not wdt_user,
        "CONFIG_BOOTLOADER_WDT_DISABLE_IN_USER_CODE=%s -- section 9.1 records "
        "it NOT set, so the 9 s RTC watchdog covers boot only"
        % ("y -- CHANGED" if wdt_user else "not set"))
    crow("task WDT still log-only", not wdt_panic,
        "CONFIG_ESP_TASK_WDT_PANIC=%s -- section 9.1 records it unset, so a "
        "timeout warns and continues"
        % ("y -- CHANGED" if wdt_panic else "not set"))

    # 12.3 item 3, setting 7, and 9.4: Bluetooth off, CONFIG_BT_ENABLED unset
    # (user, 2026-10-17, held until after the port; written 2026-11-21). Unset
    # is absent from the sdkconfig text ("# ... is not set") and false in the
    # build's sdkconfig.json. Any other value fails: an "n" in a hand-edited
    # sdkconfig is one Kconfig would not write, so it is not taken as off. Added 2026-11-23,
    # stage (b) batch 1; tested by test_bt_row.py.
    bt = cfg.get("BT_ENABLED")
    crow("Bluetooth off", bt is None or bt is False,
        "CONFIG_BT_ENABLED=%s" % ("not set" if bt is None or bt is False else "%r -- ON" % (bt,)))

    # 12.3 item 3: a 1 ms tick, which the spec's timings assume (written 2026-12-29).
    crow("FreeRTOS tick 1000 Hz", cfg.get("FREERTOS_HZ") == 1000, "CONFIG_FREERTOS_HZ=%s" % cfg.get("FREERTOS_HZ"))

    # 12.3 item 3, the settings that differ by board (written 2026-12-29).
    if board is None:
        for n in ("console", CORES_ROW):
            row(n, None, "the image's board is not known", ref_missing=True)
        return
    f = board_ref.BOARDS[board]
    # The console's choice has one member on. The other members' options are absent on a
    # chip that does not have them, so the one wanted is asked for, not the others' absence.
    uart = f["uart"] is None or cfg.get("ESP_CONSOLE_UART_NUM") == f["uart"]
    crow("console", on(f["console"]) and uart and on("ESP_CONSOLE_SECONDARY_NONE"),
        "%s: CONFIG_%s=%s%s, CONFIG_ESP_CONSOLE_SECONDARY_NONE=%s"
        % (f["what"], f["console"], "y" if on(f["console"]) else "NOT SET",
           "" if f["uart"] is None else ", UART%s" % cfg.get("ESP_CONSOLE_UART_NUM"),
           "y" if on("ESP_CONSOLE_SECONDARY_NONE") else "NOT SET -- a secondary console"))
    if f["options"]:
        bad = ["CONFIG_%s is %s, not %s" % (k, "y" if on(k) else "not set", "y" if want else "unset")
               for k, want in sorted(f["options"].items()) if on(k) != want]
        crow(CORES_ROW, not bad, "; ".join(bad) if bad else "%s: %s" % (f["what"], ", ".join(
            "CONFIG_%s=%s" % (k, "y" if want else "not set") for k, want in sorted(f["options"].items()))))


# ------------------------------------------------------------------- the image --

def pick_bin(explicit):
    if explicit:
        return explicit
    cands = [p for f in board_ref.BOARDS.values()
             for p in glob.glob(os.path.join(REPO, "build", "wican-fw_%s_*.bin" % f["token"]))]
    if not cands:
        return None
    return max(cands, key=os.path.getmtime)


def image_chip(path):
    """The chip id in the app image's header (esp_image_header_t), or None."""
    try:
        with open(path, "rb") as fh:
            h = fh.read(CHIP_ID_OFF + 2)
    except OSError:
        return None
    return struct.unpack_from("<H", h, CHIP_ID_OFF)[0] if len(h) == CHIP_ID_OFF + 2 and h[0] == 0xE9 else None


def board_of_image(path):
    """The WiCAN board the image is for, by the chip in its header, or None."""
    return board_ref.board_of("chip_id", image_chip(path))


def build_target(build_dir):
    """The chip a build folder's own record names, "esp32c3", or None."""
    try:
        with open(os.path.join(build_dir, "project_description.json"), encoding="utf-8") as fh:
            return json.load(fh).get("target")
    except (OSError, ValueError, AttributeError):
        return None


def board_of_build(build_dir):
    """The WiCAN board a build folder is for, by its record's target, or None."""
    return board_ref.board_of("target", build_target(build_dir))


BOARD_ROW = "the image is for its board"


def check_board(path, trusted=True):
    """Spec 12.3 item 3 (2026-12-29, user, Q166): "The name also carries the board, so a WiCAN
    Pro image cannot be taken for a WiCAN OBD image, or the other way round." The chip in the
    image's header is what the ROM loader goes by. The board token in project_name must be
    that chip's board's, and the only one. The target in the build's own record must be that
    chip too, when the record describes this image (trusted)."""
    board = board_of_image(path)
    if board is None:
        row(BOARD_ROW, False, "the chip in the image's header is %s, no WiCAN board's" % image_chip(path))
        return
    f, d = board_ref.BOARDS[board], app_desc(path)
    tokens = [] if d is None else [t for t in d[1].split("_") if t in {x["token"] for x in board_ref.BOARDS.values()}]
    bad = []
    if tokens != [f["token"]]:
        bad.append("project_name=%r names %s, not %r" % (d and d[1], tokens or "no board", f["token"]))
    target = build_target(os.path.dirname(os.path.abspath(path))) if trusted else f["target"]
    if target != f["target"]:
        bad.append("its build's record says %s" % target)
    row(BOARD_ROW, not bad, "the header's chip is %s, the %s%s" % (f["target"], f["what"], "".join("; " + b for b in bad)
        or "; project_name=%r%s" % (d[1], ", and its build's record agrees" if trusted else "")))


def app_desc(path):
    """(version, project_name, idf_ver) from esp_app_desc_t, or None."""
    with open(path, "rb") as fh:
        fh.seek(APP_DESC_OFF)
        blob = fh.read(256)
    if len(blob) < 0x70:
        return None
    magic, = struct.unpack_from("<I", blob, 0)
    if magic != APP_DESC_MAGIC:
        return None
    # esp_app_desc_t, and the offsets matter:
    #   0x00 magic  0x04 secure_version  0x08 reserv1[2]
    #   0x10 version[32]   0x30 project_name[32]
    #   0x50 time[16]      0x60 date[16]      0x70 idf_ver[32]
    # The first version of this read 0x60 and reported the DATE as the IDF
    # version -- "idf='Sep 25 2026'" -- which is the kind of wrong that looks
    # like data.
    version = blob[0x10:0x30].split(b"\0")[0].decode("ascii", "replace")
    project = blob[0x30:0x50].split(b"\0")[0].decode("ascii", "replace")
    btime = blob[0x50:0x60].split(b"\0")[0].decode("ascii", "replace")
    bdate = blob[0x60:0x70].split(b"\0")[0].decode("ascii", "replace")
    idf = blob[0x70:0x90].split(b"\0")[0].decode("ascii", "replace")
    return version, project, idf, btime, bdate


HEX_RUN = re.compile(r"(?<![0-9a-fA-F])[0-9a-fA-F]{7,40}(?![0-9a-fA-F])")


def names_commit(h):
    """Does the hex run `h` resolve to a commit of this repo?"""
    r = subprocess.run(("git", "-C", REPO, "rev-parse", "--verify", "-q", h + "^{commit}"),
                       capture_output=True, text=True)
    return r.returncode == 0 and bool(r.stdout.strip())


def check_image(path):
    size = os.path.getsize(path)

    # 7 -- the slot, the board's (shared/boards).
    board = board_of_image(path)
    if board is None:
        row("image fits the OTA slot", None, "%d bytes; the image's board is not known" % size, ref_missing=True)
    else:
        slot = board_ref.BOARDS[board]["slot"]
        row("image fits the OTA slot", size <= slot,
            "%d bytes of the %s's %d (%.1f %% of the slot, %d free)"
            % (size, board_ref.BOARDS[board]["what"], slot, 100.0 * size / slot, slot - size))

    d = app_desc(path)
    if d is None:
        row("app descriptor readable", False,
            "no esp_app_desc_t magic at offset 0x%02X -- this may not be an "
            "app image" % APP_DESC_OFF)
        return
    version, project, idf, btime, bdate = d

    # 8 and 9 -- no `-dirty` and GIT_SHA embedded -- are retired (spec 12.3 item
    # 3, port step 0c, user, 2026-10-25): the version is a label that nothing
    # checks against the tree (shared/tools R6). It is shown, not judged.
    row("version (a label, not judged)", True, "embedded version %r" % version)

    # The project name is a fixed string with no commit in it (spec 12.3 item 3,
    # port step 0c; shared/tools R4), so the commit enters the image once. Read
    # by the reviewer (2026-10-25): a run of 7 or more hex digits that resolves
    # to a commit of this repo fails; the "wican-fw" prefix stays. The exact
    # string is not pinned: the spec does not state it.
    named = [h for h in HEX_RUN.findall(project) if names_commit(h)]
    row("project name", project.startswith("wican-fw") and not named,
        "project_name=%r%s" % (project, ", which names commit %s" % ", ".join(named) if named else
                               "" if project.startswith("wican-fw") else ", not wican-fw..."))
    row("build stamp", True, "idf=%r built %s %s" % (idf, bdate, btime))


# ------------------------------------------------------------ partition table --

def project_path(build_dir):
    """The project a build directory belongs to: project_description.json's
    project_path, else REPO."""
    try:
        with open(os.path.join(build_dir, "project_description.json"), encoding="utf-8") as fh:
            return json.load(fh).get("project_path") or REPO
    except (OSError, ValueError):
        return REPO


BUILD_FILE = "vtrux_build.json"      # the project's shared components, shared/tools R20


def shared_folders(project):
    """{name: folder} for the shared components the project's vtrux_build.json
    names, each the copy the build downloaded, managed_components/<a__b>/ (the
    component manager's name for a/b). {} with no file or no list."""
    try:
        with open(os.path.join(project, BUILD_FILE), encoding="utf-8") as fh:
            names = json.load(fh).get("shared_components") or []
    except (OSError, ValueError, AttributeError):
        return {}
    return {n: os.path.join(project, "managed_components", n.replace("/", "__"))
            for n in names if isinstance(n, str)}


def shipping_sources(build_dir, run=subprocess.run):
    """(files, why): the shipping source, {label: path} -- every .c and .h file
    under main/ (on disk, compiled or not), and every file the build's compiles
    read (its own record, `ninja -t deps` in the build directory and each CMake
    build folder below it, valid records only) from a shared component's copy in
    managed_components/. A label is the path from the project, `/`-separated.

    Since port step 1a the stock code is compiled from managed_components/
    (vtrux/wican, vtrux/debug_logs), so a scan of main/ alone no longer covers
    what ships (gen-inhibit reviewer, 2026-10-29). Other managed components
    (ESP-IDF's, espressif/mdns) are not this project's source.
    files is None, with why, when the record cannot be read: the scan would then
    say nothing about the shared code, and must not pass on main/ alone.

    Of the two boards' components (2026-12-29) only the build's own is in it, whatever
    the project's list names. A file the record names and the disk no longer has makes
    files None too: another board's configure has taken it out of managed_components/."""
    import build_switches as BS
    project = project_path(build_dir)
    out = {}
    main_dir = os.path.join(project, "main")
    for f in sorted(os.listdir(main_dir)) if os.path.isdir(main_dir) else ():
        if f.endswith((".c", ".h")):
            out["main/" + f] = os.path.join(main_dir, f)
    shared = shared_folders(project)
    if not shared:
        return None, "%s names no shared component" % os.path.join(project, BUILD_FILE)
    board = board_of_build(build_dir)
    if board is None:
        return None, "the build's record names no WiCAN board's chip: %s" % build_target(build_dir)
    for b in board_ref.BOARDS:
        shared.pop(board_ref.component(b), None)
    shared[board_ref.component(board)] = board_ref.managed_folder(project, board)
    ninja = BS.cache_value(build_dir, "CMAKE_MAKE_PROGRAM") or "ninja"
    seen = set()
    for folder in BS.build_folders(build_dir):
        try:
            d = run([ninja, "-t", "deps"], cwd=folder, capture_output=True, text=True)
        except OSError as e:
            return None, "cannot run ninja: %s" % e
        if d.returncode != 0:
            return None, "ninja -t deps in %s failed" % folder
        for p in BS.parse_deps(d.stdout):
            a = os.path.normpath(os.path.join(folder, p))
            for name, comp in shared.items():
                if BS._inside(a, comp) and a.endswith((".c", ".h")):
                    out[os.path.relpath(a, project).replace(os.sep, "/")] = a
                    seen.add(name)
    missing = sorted(set(shared) - seen)
    if missing:
        return None, "the build's record names no file compiled from %s" % ", ".join(missing)
    gone = sorted(rel for rel, p in out.items() if not os.path.isfile(p))
    if gone:
        return None, "the build compiled %s, which is not on the disk now (another board's build since?)" % gone[0]
    return out, None


def check_partitions(build_dir=None):
    """The table the image's OWN build produced, against stock.

    `build_dir` comes from the image's path, as for load_sdkconfig() (tester,
    2026-10-08). It used to be hard-coded to build/, so an image built with
    -B build-tester-<sha> FAILED this row for a file it never looked for --
    and, worse, an image checked while build/ held some other build would
    have been judged by that build's table.

    Stock is the board's reference table, the one copy (gen-inhibit reviewer,
    2026-10-27): the file board.json names in the copy of the board component
    this build downloaded, <project>/managed_components/vtrux__<board>/, the
    project being project_description.json's project_path (else REPO) and the
    board the one its target names (2026-12-29; until then always the OBD's).
    """
    if build_dir is None:
        build_dir = os.path.join(REPO, "build")
    built = os.path.join(build_dir, "partition_table", "partition-table.bin")
    project = project_path(build_dir)
    board = board_of_build(build_dir)
    try:
        if board is None:
            raise board_ref.BoardRefError("the build's record names no WiCAN board's chip (%s)" % build_target(build_dir))
        _board, stock = board_ref.read(board_ref.managed_folder(project, board))
    except board_ref.BoardRefError as e:
        stock, why = None, str(e)

    if not os.path.exists(built):
        row("partition table matches stock", False,
            "no %s to check" % os.path.relpath(built, REPO).replace("\\", "/"))
        return
    if stock is None or not os.path.exists(stock):
        row("partition table matches stock", None,
            "no stock reference: %s -- the board component, %s, in this build's "
            "managed_components/; another board's build takes it out"
            % (why if stock is None else "no file at %s" % stock, "vtrux/%s" % (board or "<board>")),
            ref_missing=True)
        return

    a = open(built, "rb").read()
    b = open(stock, "rb").read()
    same = a == b
    row("partition table matches stock", same,
        "built sha256 %s vs stock %s%s"
        % (hashlib.sha256(a).hexdigest()[:16],
           hashlib.sha256(b).hexdigest()[:16],
           "" if same else "  <-- DIFFERS; a device flashed with this loses "
                           "its recovery layout"))


# ------------------------------------------------------- diag schema and DBC --

# THE DBC AND THE SCHEMA DOC ARE IN THIS REPO since 2026-10-24 (gen-inhibit/diag/,
# port plan toolkit item 10), and they are read from GIT, never from a working tree:
# refs_from_git() writes HEAD's copies of --ref-repo (default this repo) to its
# scratch/ and the rows read those. Before, they came from $REVERSE_IT_DIR's frozen
# copies. The DBC's history must pass gi_diag's checks (each commit's identity, one
# layout per schema), and a working-tree DBC or doc with uncommitted changes is a FAIL
# row: the build message's "refuse a DBC with uncommitted changes". A repo without
# them is reported as NO REFERENCE, never as a pass, and never looked for elsewhere.
REF_PATHS = ("gen-inhibit/diag/vtrux-wican-diag.dbc", "gen-inhibit/diag/wican_diag_schema.md")
DIAG_REF = {}    # refs_from_git's gi_diag module and schema set, for the emitted-frames row


def _no_ref(what, path, flag="--ref-repo"):
    """The detail for a reference that is not there: where it was looked for, and how to give one."""
    how = "pass %s, a git worktree of this repo holding gen-inhibit/diag/" % flag
    return "no %s at %s -- %s" % (what, path, how) if path else "no %s given: %s" % (what, how)


def refs_from_git(repo):
    """-> (DBC path, schema doc path): HEAD's copies of both, written under this repo's
    scratch/, after gi_diag's checks; (None, None) with a row saying why if not. REF_PATHS
    are repo-relative, so repo is taken to its worktree's root first: from the project
    folder (gen-inhibit/, since port step 0d) the ls-files below would find nothing. A folder
    holding no tracked file (an ignored one under scratch/) is not taken up to the worktree
    around it: it is not a worktree of this repo."""
    name = "diag references from git"
    bench = os.path.join(PROJECT, "tools", "bench")
    if bench not in sys.path:
        sys.path.insert(0, bench)
    try:
        import gi_diag
    except Exception as e:      # noqa: BLE001
        row(name, None, "cannot import gi_diag from %s: %s" % (bench, e), ref_missing=True)
        return None, None
    try:
        if gi_diag.git(repo, "ls-files", "--", ".").strip() == b"":
            raise gi_diag.DiagError("no tracked file in it; it sits in the worktree at %s" % gi_diag.toplevel(repo))
        repo = gi_diag.toplevel(repo)
        head = gi_diag.git(repo, "rev-parse", "HEAD").decode().strip()
        missing = [rp for rp in REF_PATHS if gi_diag.git(repo, "ls-files", "--", rp).strip() == b""]
    except gi_diag.DiagError as e:
        row(name, None, _no_ref("git worktree", repo) + " (%s)" % e, ref_missing=True)
        return None, None
    if missing:
        row(name, None, _no_ref(", ".join(missing), repo), ref_missing=True)
        return None, None
    dirty = gi_diag.git(repo, "status", "--porcelain", "--", *REF_PATHS).decode().strip()
    if dirty:
        row(name, False, "uncommitted changes, refused (HEAD's are not what the tree holds): %s"
            % dirty.replace("\n", "; "))
        return None, None
    try:
        ident = gi_diag.run_identity(repo)
    except gi_diag.DiagError as e:
        row(name, False, str(e))
        return None, None
    except ImportError as e:
        # gi_diag's decode core imports cantools only when it reads a DBC, here. Without it
        # this was a traceback, and the rows file was never written (switches_cases under
        # the IDF venv, 2026-11-02): a reference this Python cannot read is NO REFERENCE.
        row(name, None, "cannot read the DBC's history: %s is not importable in %s (%s)"
            % (getattr(e, "name", None) or "a module gi_diag needs", sys.executable, e), ref_missing=True)
        return None, None
    out = os.path.join(WORKTREE, "scratch", "build-output-refs", head[:12])
    os.makedirs(out, exist_ok=True)
    paths = []
    for rp in REF_PATHS:
        dst = os.path.join(out, os.path.basename(rp))
        with open(dst, "wb") as fh:
            fh.write(gi_diag.git(repo, "show", "HEAD:%s" % rp))
        paths.append(dst)
    DIAG_REF.update(gi_diag=gi_diag, schemas=gi_diag.SchemaSet.from_git(repo), dbc=paths[0])
    row(name, True, "HEAD %s: the DBC at %s, schema %d, hash %s; the doc beside it"
        % (head[:10], ident["dbc_commit"][:10], ident["dbc_version"], ident["dbc_hash"]))
    return paths[0], paths[1]


def core_schema_ver():
    p = os.path.join(REPO, "main", "gen_inhibit_core.h")
    m = re.search(r"#define\s+GI_DIAG_SCHEMA_VER\s+(\d+)", open(p).read())
    return int(m.group(1)) if m else None


def core_diag_ids():
    p = os.path.join(REPO, "main", "gen_inhibit_core.h")
    s = open(p).read()
    out = {}
    for name, val in re.findall(r"#define\s+(GI_DIAG_ID_\w+|GI_PROBE_ID)\s+(0x[0-9A-Fa-f]+)", s):
        out[name] = int(val, 16)
    return out


def check_diag(dbc_path):
    ver = core_schema_ver()
    ids = core_diag_ids()

    row("diag schema version readable", ver is not None,
        "GI_DIAG_SCHEMA_VER = %s" % ver)

    if not ids:
        row("diag IDs readable", False, "no GI_DIAG_ID_* found in the core header")
        return
    row("diag IDs readable", True,
        ", ".join("%s=0x%03X" % (k.replace("GI_DIAG_ID_", ""), v)
                  for k, v in sorted(ids.items(), key=lambda kv: kv[1])))

    if not dbc_path or not os.path.exists(dbc_path):
        row("DBC defines every diag ID", None,
            _no_ref("DBC", dbc_path), ref_missing=True)
        return

    try:
        import cantools
    except ImportError:
        row("DBC defines every diag ID", None,
            "cantools not installed", ref_missing=True)
        return

    db = cantools.database.load_file(dbc_path)
    defined = {m.frame_id for m in db.messages}

    # ROW 22 SAYS "diag frames", AND THE PROBE IS NOT ONE. 0x7F0 is the RESPOND
    # mode's timing measurement, not a status page. Until 2026-10-12 the DBC did
    # not define it; since then (user) it does, as WICAN_Probe, with its layout
    # in wican_diag_schema.md, but it is still not a diag frame and not versioned
    # by diag_schema_ver, so this row only reports whether the DBC has it. The
    # first version of this check demanded every GI_*_ID including the probe and
    # failed a correct DBC -- an over-claim of exactly the kind config_vs_spec.py
    # was corrected for.
    diag_ids = {k: v for k, v in ids.items() if k.startswith("GI_DIAG_ID_")}
    missing = sorted(v for v in diag_ids.values() if v not in defined)
    row("DBC defines every diag page", not missing,
        "DBC has %d messages; missing %s"
        % (len(db.messages),
           ", ".join("0x%03X" % v for v in missing) if missing else "none"))

    probe = ids.get("GI_PROBE_ID")
    row("probe ID is out of scope", True,
        "0x%03X is %sin the DBC, and row 22 asks about diag frames only"
        % (probe, "" if probe in defined else "not "))

    # DECODE THE FRAMES THE HOST BUILD ACTUALLY EMITTED. This is the half of
    # row 22 that a definition check cannot do: the DBC can define every ID and
    # still disagree with the bytes the firmware puts in them. The goldens hold
    # real emitted diag frames, so they are the sample.
    _decode_emitted(dbc_path)


# Spec 10 (schema 9, stage (b) batch 2): the hand-kept revision's bytes are reserved, sent 0.
RESERVED_SIGNALS = {0x7F1: "diag_reserved_b1", 0x7F3: "diag_reserved16"}
RESERVED_ROW = "retired revision bytes sent 0"


def _decode_emitted(dbc_path):
    """Decode every diag frame in the host goldens, each trace in order through one
    gi_diag.Decoder: by its schema byte, from the DBC's git history (toolkit item 10).
    Needs the schema set refs_from_git() read along with dbc_path; with none, or with
    a dbc_path that is not the one it wrote, the row is NO REFERENCE, never a decode
    against a DBC whose history was not checked."""
    gold = os.path.join(PROJECT, "test", "gen_inhibit_host", "golden")
    if not os.path.isdir(gold):
        row("emitted diag frames decode", None,
            "no goldens to decode", ref_missing=True)
        return
    if not DIAG_REF or DIAG_REF.get("dbc") != dbc_path:
        row("emitted diag frames decode", None,
            "no diag schema set from git for %s (refs_from_git)" % dbc_path, ref_missing=True)
        return
    G, schemas = DIAG_REF["gi_diag"], DIAG_REF["schemas"]

    seen = 0
    errs = []
    ids_seen = set()
    reserved_n, reserved_bad = 0, []
    for fn in sorted(os.listdir(gold)):
        if not fn.endswith(".trace"):
            continue
        dec = G.Decoder(schemas)
        with open(os.path.join(gold, fn)) as fh:
            for line in fh:
                if " TX DIAG " not in line:
                    continue
                m = re.search(r"id=([0-9A-Fa-f]{3}) dlc=(\d+) data=([0-9A-Fa-f]+)",
                              line)
                if not m:
                    continue
                ident = int(m.group(1), 16)
                data = bytes.fromhex(m.group(3))
                ids_seen.add(ident)
                if ident not in dec.ids:
                    errs.append("%s: 0x%03X is emitted but in no schema's DBC"
                                % (fn, ident))
                    continue
                try:
                    d = dec.feed(ident, data)
                except G.DiagError as e:
                    errs.append("%s: 0x%03X %s -- refused: %s" % (fn, ident, data.hex().upper(), e))
                    break
                except Exception as e:      # noqa: BLE001 -- report anything
                    errs.append("%s: 0x%03X %s -- %s"
                                % (fn, ident, data.hex().upper(), e))
                    continue
                if isinstance(d, G.Undecodable):
                    errs.append("%s: 0x%03X %s -- undecodable: %s" % (fn, ident, data.hex().upper(), d.reason))
                    continue
                seen += 1
                # Spec 10, schema 9: 0x7F1 B1 and 0x7F3 B4-B5 reserved, sent 0.
                rname = RESERVED_SIGNALS.get(ident)
                if rname and dec.version is not None and dec.version >= 9:
                    reserved_n += 1
                    if rname not in d or int(getattr(d[rname], "value", d[rname])) != 0:
                        reserved_bad.append("%s: 0x%03X %s -- %s = %r"
                                            % (fn, ident, data.hex().upper(), rname, d.get(rname)))

    if seen == 0 and not errs:
        row("emitted diag frames decode", None,
            "no TX DIAG lines found in the goldens, so nothing was decoded",
            ref_missing=True)
        return

    row("emitted diag frames decode", not errs,
        "%d frames on %s decoded clean%s"
        % (seen, ", ".join("0x%03X" % i for i in sorted(ids_seen)),
           "" if not errs else "; %d problem(s): %s" % (len(errs), errs[0])))
    if reserved_n == 0:
        row(RESERVED_ROW, None, "no 0x7F1 or 0x7F3 of schema 9 or later in the goldens", ref_missing=True)
    else:
        row(RESERVED_ROW, not reserved_bad, "%d pages judged, %d not 0%s"
            % (reserved_n, len(reserved_bad), "" if not reserved_bad else ", first: %s" % reserved_bad[0]))


def check_no_instrument(path):
    """Row 26: this image must NOT be ANY measurement build.

    ADDED 2026-09-26. The measurement build (spec 12.4's backlog row) reads the
    TWAI driver's queue state on every dequeue, which perturbs what it measures --
    tx_queued_behind went from 0 to 1 on the bench -- and it has no business on a
    vehicle. Two builds of one commit share a filename AND an embedded version, so
    NONE of the provenance rows above can tell them apart: "embedded 69ecae3, HEAD
    69ecae3" is equally true of both. Only the content can.

    Checked two ways because they can fail independently. The snprintf format
    string is emitted into .rodata verbatim and has to be there if the code is; the
    statics show up as ELF symbols, which is the check that keeps working if the
    JSON is ever restructured.

    EXTENDED 2026-09-27 to GI_INSTRUMENT_TXABORT (spec 5.2 item 9), and the
    reason it is now a TABLE is the gap the extension exposed. The first version
    looked only for the backlog instrument's markers, so a TX-abort measurement
    image -- one that writes the TWAI abort command register directly from
    outside the driver and exposes an HTTP endpoint to do it -- passed a row
    whose name says there is no measurement instrument in the image. A row that
    cannot fail on the thing it is named after is worse than no row, because it
    reads as coverage. Adding a second instrument to the table is now one line
    in one place instead of an edit in two.
    """
    try:
        img = open(path, "rb").read()
    except OSError as e:
        row("no measurement instrument", None,
            "cannot read %s (%s)" % (os.path.basename(path), e),
            ref_missing=True)
        return

    # (flag, image markers, ELF symbols). Every entry is an instrument that
    # must not reach a vehicle; a hit on ANY marker fails the row.
    instruments = (
        ("GI_INSTRUMENT_RXQ",
         (b'"rxq":{',),
         ("s_rxq_max", "s_rxq_samples", "rxq_sample", "rxq_reset")),
        # GI_INSTRUMENT_TXABORT until port step 1c, which moved the probe to
        # shared/twai_port's test_app/ (T13) and renamed its switch and its
        # register call; the URI and the answer are unchanged.
        ("TWAI_PORT_TXABORT_PROBE",
         (b'"probe":"gi_txabort"', b"/gi_txabort"),
         # txab_trial is NOT in this list, and the omission is the point: it
         # is static and the compiler inlines it away, so a table containing it
         # would claim coverage it does not have. The reviewer's mutation M5
         # (2026-09-27) proved it -- with only txab_trial left, the row passes on
         # a measurement image. These three are what nm actually reports:
         # twai_port_txabort_register (T), txab_handler (t, address taken by the
         # uri struct), txab_uri (d, registered with the server).
         ("twai_port_txabort_register", "txab_handler", "txab_uri")),
        # Added 2026-10-03 with the instrument. `gs_abortwin_note` is non-static
        # precisely so that nm reports it -- see M5 above.
        ("GI_INSTRUMENT_ABORTWIN",
         (b'"abortwin":{',),
         ("gs_abortwin_note",)),
        # Added 2026-12-10 with the instrument (trip 6's W measurement, Q58). The
        # symbols are what nm reports on the errtime build at 90f4942e: the URI's
        # register function (T), handler (t) and struct (d), and two of its three
        # link-time wraps (T). The third, __wrap_twai_hal_get_events, is in every
        # build from gen-inhibit/main 08844621 (trip 6's error events), so it marks
        # nothing.
        ("GI_INSTRUMENT_ERRTIME",
         (b'"probe":"gi_errtime"', b"/gi_errtime"),
         ("gi_errtime_register", "errtime_handler", "errtime_uri",
          "__wrap_twai_start", "__wrap_twai_get_status_info")),
    )

    img_hits = []
    for flag, markers, _syms in instruments:
        for m in markers:
            if m in img:
                img_hits.append("%s (%r)" % (flag, m.decode("latin-1")))
    row("no measurement instrument in the image", not img_hits,
        "image carries " + "; ".join(img_hits) + " -- a measurement build, and "
        "must not be flashed to the truck" if img_hits else
        "none of the %d instruments' markers are in the image"
        % len(instruments))

    # The ELF, where the statics live. Absent on a downloaded image, which is a
    # missing reference rather than a pass.
    elf = os.path.splitext(path)[0] + ".elf"
    if not os.path.exists(elf):
        row("no instrument symbols in the ELF", None,
            "no ELF beside the image, so the symbol check has no reference",
            ref_missing=True)
        return
    # elf_checks.py already knows where the toolchain nm is, including the
    # ~/.espressif path that is absent from PATH outside an exported IDF shell.
    # Searching separately here found nothing and quietly reported NO REFERENCE.
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from elf_checks import find_nm
    except ImportError as e:
        row("no instrument symbols in the ELF", None,
            "cannot import elf_checks.find_nm (%s)" % e, ref_missing=True)
        return
    exe = find_nm(elf)
    if exe is None:
        row("no instrument symbols in the ELF", None,
            "no nm found for the ELF's chip, so the symbol check has no reference",
            ref_missing=True)
        return
    r = subprocess.run((exe, "--defined-only", elf),
                       capture_output=True, text=True)
    if r.returncode != 0:
        row("no instrument symbols in the ELF", None,
            "nm exited %d on %s" % (r.returncode, os.path.basename(elf)),
            ref_missing=True)
        return
    nm = r.stdout
    hits = []
    nsym = 0
    for flag, _markers, syms in instruments:
        nsym += len(syms)
        for sym in syms:
            if sym in nm:
                hits.append("%s:%s" % (flag, sym))
    row("no instrument symbols in the ELF", not hits,
        "ELF defines %s" % ", ".join(hits) if hits
        else "none of the %d instrument symbols are defined" % nsym)


# The fault-injection hook (shared/wican W7): defined only in an OTA_HEALTH_FAULT_INJECT build.
FAULT_HOOK_SYM = "ota_health_fault_inject_suppress"


def elf_symbols_beside(path):
    """(defined, None): the symbols nm says the ELF beside image `path` defines; or (None, why)
    when there is no reference to judge by -- no ELF, no nm, nm failing, or nm listing nothing
    (an empty list would make every absence row pass)."""
    elf = os.path.splitext(path)[0] + ".elf"
    if not os.path.exists(elf):
        return None, "no ELF beside the image, so the symbol check has no reference"
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from elf_checks import find_nm
    except ImportError as e:
        return None, "cannot import elf_checks.find_nm (%s)" % e
    exe = find_nm(elf)
    if exe is None:
        return None, "no nm found for the ELF's chip, so the symbol check has no reference"
    r = subprocess.run((exe, "--defined-only", elf), capture_output=True, text=True)
    if r.returncode != 0:
        return None, "nm exited %d on %s" % (r.returncode, os.path.basename(elf))
    defined = {ln.split()[-1] for ln in r.stdout.splitlines() if len(ln.split()) >= 3}
    if not defined:
        return None, "nm lists no defined symbol in %s" % os.path.basename(elf)
    return defined, None


def check_not_rollback_rehearsal(path):
    """This image must NOT be the rollback-rehearsal build.

    ADDED 2026-10-04, after running the rehearsal (gap 6) exposed that nothing
    here could refuse its image. `OTA_HEALTH_FAULT_INJECT` suppresses a
    subsystem's health report so the gate times out and the image rolls back,
    which is exactly right on a bench and catastrophic on a truck: the image
    would roll back 60 s after every boot, forever, and with no console record
    of why (the stock start-up silences all logging at its end -- app_main until
    port step 1a, vtrux/wican's wican_start() since -- so the
    gate's own UNHEALTHY and "rolling back" lines never appear -- measured).

    It is a SEPARATE row from "no measurement instrument" rather than a fourth
    entry in that table, because it is not an instrument -- it changes what the
    firmware DOES, not what it reports -- and a row's name has to describe what
    it refuses or it stops being readable as coverage.

    TWO INDEPENDENT CHECKS, because the name and the content can diverge. The
    CMake plumbing adds "_flt" to the project name whenever the mask is set, so
    the name is the cheap check and the one that survives into
    esp_app_desc.project_name on the device. But the name comes from a CMake
    variable and the behaviour from a preprocessor macro, so a macro reaching
    the compiler by some other route would produce a faulty image with an
    innocent name. The content check is the one that cannot be fooled that way.

    THE CONTENT CHECK IS THE HOOK'S SYMBOL, since port step 1a2 (gen-inhibit
    reviewer, 2026-10-30, ruling 4). Until then it was the format string
    "FAULT INJECT: suppressing report of", which the fault branch logs. At
    release log levels (shared/tools R28) that log call compiles to nothing, so
    a fault build at none carries no string -- measured on the 2026.10.30 tree:
    absent with the switch on at none, present at info -- and the row passed
    on exactly the image it exists to refuse: the macro reaching the compiler
    without the CMake plumbing, which is also what brings in info level. The
    hook is now its own out-of-line function, `ota_health_fault_inject_suppress`
    (shared/wican W7, user's choice 4121019), defined only with the switch on:
    present on at none and at info, absent off. Until then there was
    deliberately no symbol row, because `ota_health_report` is in both builds
    and nothing on the fault path was a separate symbol (the shape mutation M5
    caught in the instrument table). The symbol is read with nm from the ELF
    beside the image, as the restart-test row reads its symbols.
    """
    name = "no OTA fault injection in the image"
    defined, why = elf_symbols_beside(path)
    if defined is None:
        row(name, None, why, ref_missing=True)
    else:
        hit = FAULT_HOOK_SYM in defined
        row(name, not hit,
            ("ELF defines %s -- built with OTA_HEALTH_FAULT_INJECT, so it fails "
             "its health gate and rolls back on every boot; never flash this to "
             "the truck" % FAULT_HOOK_SYM) if hit
            else "%s is not defined in the ELF, so the fault hook is not in this "
                 "image" % FAULT_HOOK_SYM)

    d = app_desc(path)
    if d is None:
        row("project name is not a rehearsal build", None,
            "no app descriptor to read the project name from",
            ref_missing=True)
        return
    project = d[1]
    # "_flt" as a whole suffix token ANYWHERE in the name, not only at the end:
    # nothing makes it the last suffix, and on the 2026-10-08 diag branch a
    # "_DIAG" appended after it would have hidden it from an endswith().
    flt = FLT_TOKEN.search(project) is not None
    row("project name is not a rehearsal build", not flt,
        "project_name=%r%s"
        % (project, "  <-- the _flt suffix marks a fault-injected "
                    "rollback-rehearsal image" if flt else ""))


RT_TOKEN = re.compile(r"_rt(?=_|$)")
RESTART_TEST_MARKERS = (b"/gi_quiesce", b'{"build":"restart-test"', b"expected ?crash=illegal|abort")
# gi_restart_test_* and gi_restart_record_get until port step 1c, which moved the
# test to shared/restart_guard's test_app/ (G5) and the record to the guard
RESTART_TEST_SYMS = ("restart_guard_test_register", "restart_guard_test_pre_install", "restart_guard_record_get")


def check_no_restart_test(path):
    """This image must NOT be the restart test build (RESTART_GUARD_TEST, until
    port step 1c GI_TEST_RESTART_QUIESCE).

    ADDED 2026-10-13 (spec 12.3 item 3, the refusal row for a test-only switch).
    The test build adds GET/POST /gi_quiesce: the restart record, and a crash
    trigger that panics the device 300 ms after a POST. That is what spec 12.4's
    "no error frames at a restart" needs on the bench, and a remotely reachable
    crash on a truck. The quiesce itself is in both builds; only the record and
    the trigger are test-only.

    The markers were picked by comparing images of 42a860d built with and without
    the switch, both from a clean tree (the test image's filename is the same as
    the default's, `wican-fw_obd_42a860d_man.bin`, so only content separates
    them). Image: the URI, the record's JSON head, and the crash-argument error
    text. ELF: three non-static functions, the shape the instrument table's M5
    note asks for -- a static that the compiler can inline away would claim
    coverage it does not have.
    """
    try:
        img = open(path, "rb").read()
    except OSError as e:
        row("no restart test feature in the image", None,
            "cannot read %s (%s)" % (os.path.basename(path), e), ref_missing=True)
        return
    hits = [m.decode("latin-1") for m in RESTART_TEST_MARKERS if m in img]
    row("no restart test feature in the image", not hits,
        "image carries %s -- built with RESTART_GUARD_TEST (a crash trigger "
        "on /gi_quiesce); never flash this to the truck" % ", ".join(repr(h) for h in hits)
        if hits else "none of the %d restart-test markers are in the image"
        % len(RESTART_TEST_MARKERS))

    # The name, from a3394ca on: CMake appends "_rt" to the project name of a
    # test build. A whole "_"-delimited token anywhere, as the _flt row reads it.
    d = app_desc(path)
    if d is None:
        row("project name is not a restart test build", None,
            "no app descriptor to read the project name from", ref_missing=True)
    else:
        rt = RT_TOKEN.search(d[1]) is not None
        row("project name is not a restart test build", not rt,
            "project_name=%r%s" % (d[1], "  <-- the _rt suffix marks a restart test build" if rt else ""))

    defined, why = elf_symbols_beside(path)
    if defined is None:
        row("no restart test symbols in the ELF", None, why, ref_missing=True)
        return
    shits = [s for s in RESTART_TEST_SYMS if s in defined]
    row("no restart test symbols in the ELF", not shits,
        "ELF defines %s" % ", ".join(shits) if shits
        else "none of the %d restart-test symbols are defined" % len(RESTART_TEST_SYMS))


# ---- stock features, off in this product (spec 3.2, 12.3 item 3; 2026-10-16) ----
#
# (switch, row, ELF symbols, ELF symbol prefixes). The symbols are the ones nm
# reported on the implementor's switch-on builds of e3d9437 (his self-check), and
# the rows were then shown failing on the tester's own switch-on builds and passing
# on the product build (test_refusal_pairs.py). Non-static functions only, the M5
# lesson in check_no_instrument: a static the compiler can inline away would claim
# coverage it does not have. A prefix catches the esp-mqtt library, whose own
# function names are not ours to list one by one.
STOCK_FEATURES = (
    ("WICAN_FEATURE_MQTT", "no MQTT feature in the ELF",
     ("mqtt_init", "mqtt_publish", "mqtt_connected"), ("esp_mqtt_client_", "mqtt_msg_")),
    ("WICAN_FEATURE_ELM327", "no ELM327 feature in the ELF",
     ("elm327_init", "elm327_process_cmd", "elm327_ready_to_receive", "elm327_get_identifier",
      "elm327_can_log"), ()),
    ("WICAN_FEATURE_AUTOPID", "no AutoPID feature in the ELF",
     ("autopid_init", "autopid_parser", "autopid_data_handler", "autopid_find_standard_pid"), ()),
)
# The image half (spec 12.3 judges the image and the ELF): strings in every
# image the tester built of e3d9437 with that feature on and in none built with it
# off (string diffs of the switch-on images against the product image, and of
# AutoPID's against MQTT+ELM327; test_refusal_pairs.py shows each row failing and
# passing). RealDash adds no string of its own, so it has no image row.
STOCK_IMAGE_MARKERS = (
    ("WICAN_FEATURE_MQTT", "no MQTT feature in the image",
     (b"MQTT_EVENTS", b"esp_mqtt_client_init", b"mqtt_parse_data")),
    ("WICAN_FEATURE_ELM327", "no ELM327 feature in the image",
     (b"ELM327 v1.3a", b"elm327_process_cmd", b"elm327_set_protocol")),
    ("WICAN_FEATURE_AUTOPID", "no AutoPID feature in the image",
     (b"autopid_task", b"/autopid_data", b"Autopid Task Started")),
)
REALDASH_ROW = "no boot-time bus enable at start-up"
# The start-up's functions (spec 3.3, shared/wican W4): app_main, which calls
# wican_init(), gen_inhibit_init() and wican_start(). Before port step 1a the stock
# boot branches were in app_main; since, they are in wican_start(). The row's name
# is the one vtrux/wican's switch table names for WICAN_FEATURE_REALDASH.
STARTUP = ("app_main", "wican_init", "wican_start")
STATION_ROW = "the Wi-Fi start reads no stored wifi_mode"
# shared/wican W19 (tag 2026.12.08.2), spec 8: "wifi_mode stays AP, permanently, whatever
# the stored wifi_mode says" (2026-12-08, user, Q39). With WICAN_FEATURE_STATION off the
# Wi-Fi start (wican.c's static wican_wifi_start) asks for the access point only; on, it
# reads the stored wifi_mode through config_server_get_wifi_mode(). No source file leaves
# the build and vtrux/web_ota keeps its station code, so no string or symbol marks the
# switch: the row counts the getter's call sites in the ELF, from every function, because
# the static Wi-Fi start may be inlined into its caller (gen-inhibit reviewer, 2026-12-09:
# every call site, not one function name). The row's name is the one vtrux/wican's switch
# table names for WICAN_FEATURE_STATION. In the 2026.12.08.2 tree the getter's only caller
# is the Wi-Fi start.
WIFI_MODE_GETTER = "config_server_get_wifi_mode"
BUS_STATE_ROW = "bus state changed only by gen_inhibit and the OTA handler (ELF call sites)"
# Spec 3.2: in every mode only gen_inhibit and the OTA handler bring the bus up or
# down or flush it, and the OTA handler takes it only through the worker (8.1 rows 4
# and 8), so it may tear down but never bring up. Callers by function name, as
# objdump reports them; can_flush_rx and can_send are not in the product image at all.
# The OTA handler's teardown: since the web server's move to vtrux/web_ota (shared tag
# 2026.12.04.5) the upload handler (upload_post_handler, web_ota.c) no longer calls
# can_disable itself. It calls the begin hook vtrux/wican's config_server.c gives it
# (.ota_begin = wican_gate_begin), and that hook calls can_disable after the worker's
# go (spec 3.3, "Bus-owner callbacks"). Until that tag, upload_post_handler called it.
# The port's own functions (2026-12-29): since port step 1b apply_mode() brings the bus up
# through shared/can_port's reporting form, can_port_stock_enable() (C3), so no image of the
# product has a can_enable(), and this row watched a name that was not there. The functions
# of can_port that change the port's state or settings are now held to their callers too.
BUS_STATE_CALLERS = {
    "can_enable": ("port_to",),
    "can_disable": ("port_to", "gen_inhibit_task", "wican_gate_begin"),
    "can_port_stock_enable": ("port_to", "can_enable"),
    "can_port_up": ("can_port_stock_enable",),
    "can_port_down": ("can_disable",),
    "can_port_configure": ("can_port_stock_enable",),
    "can_port_flush_rx": ("can_port_stock_enable",),
}
# Since spec 3.4's step 2 (cb7bbfaa, 2026-12-31) one function of the worker brings the port up, or into another
# mode, for every module: port_to(). apply_mode() and the engine monitor's own function did it before.
BUS_ENABLES = ("can_enable", "can_port_stock_enable", "can_port_up")
BUS_STATE_ABSENT = ("can_flush_rx", "can_send")
_FUNC_RE = re.compile(r"^[0-9a-f]+ <([^>]+)>:\s*$")
_CALL_MNEMONICS = ("j", "jal", "jalr", "c.j", "c.jal", "c.jalr", "tail", "call",   # RISC-V
                   "call0", "call4", "call8", "call12")                            # Xtensa
# Xtensa (the WiCAN Pro, 2026-12-29): a call too far for call8 loads the function's address
# from a literal, "l32r a8, <literal> (<address> <function>)", and calls it with callx8. The
# compiler can keep the address in the register over a branch, so the call cannot always be
# tied to its load. Every load of a target's address is therefore counted as a call site. For
# a row that allows no other caller, that errs to a FAIL, never to a silent pass.
_LITERAL_RE = re.compile(r"\([0-9a-f]+ <([^>]+)>\)\s*$")


def defined_symbols(nm_text):
    """The names nm --defined-only lists (address, type, name)."""
    return {ln.split()[-1] for ln in nm_text.splitlines() if len(ln.split()) >= 3}


def call_sites(disasm, targets):
    """{target: {caller: n}} from objdump -d text: every jump or call whose target is
    exactly <target> (not <target+0x..>, a branch inside it), by the function it is in.
    RISC-V and Xtensa; on Xtensa also every load of the target's address (_LITERAL_RE)."""
    out = {t: {} for t in targets}
    fn = None
    for ln in disasm.splitlines():
        m = _FUNC_RE.match(ln)
        if m:
            fn = m.group(1)
            continue
        parts = ln.split("\t")
        if len(parts) < 3 or not ln.rstrip().endswith((">", ">)")):
            continue
        mnem = parts[-2].strip() if len(parts) >= 4 else parts[1].strip()
        if mnem == "l32r":
            m = _LITERAL_RE.search(ln)
            tgt = m.group(1) if m else None
        elif mnem in _CALL_MNEMONICS and ln.rstrip().endswith(">"):
            tgt = ln.rstrip()[ln.rstrip().rfind("<") + 1:-1]
        else:
            continue
        if tgt in out and fn is not None and fn != tgt:
            out[tgt][fn] = out[tgt].get(fn, 0) + 1
    return out


def _elf_tools(elf):
    """((nm, objdump) paths of the toolchain that built the ELF, None), or (None, why)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from elf_checks import find_nm
    except ImportError as e:
        return None, "cannot import elf_checks.find_nm (%s)" % e
    nm = find_nm(elf)
    if nm is None:
        return None, "no nm found for the ELF's chip"
    od = os.path.join(os.path.dirname(nm), os.path.basename(nm).replace("-nm", "-objdump"))
    if os.path.dirname(nm) == "":
        od = nm.replace("-nm", "-objdump")
    return (nm, od), None


def stock_image_rows(img):
    """[(row, ok, detail)] for the stock-feature image rows, from the image bytes."""
    out = []
    for flag, name, markers in STOCK_IMAGE_MARKERS:
        hits = [m.decode("latin-1") for m in markers if m in img]
        out.append((name, not hits, "image carries %s -- built with %s, a stock feature off in this product"
                    % (", ".join(hits), flag) if hits
                    else "none of %s's %d markers are in the image" % (flag, len(markers))))
    return out


def stock_rows(defined, sites):
    """[(row, ok, detail)] for the stock-feature rows, from the ELF's defined
    symbols and its call sites (call_sites over can_enable, can_disable, the
    absent ones and WIFI_MODE_GETTER). Pure, so it is tested without a build."""
    out = []
    for flag, name, syms, prefixes in STOCK_FEATURES:
        hits = [x for x in syms if x in defined]
        hits += sorted(x for x in defined if any(x.startswith(p) for p in prefixes))
        out.append((name, not hits, "ELF defines %s -- built with %s, a stock feature off in this "
                    "product" % (", ".join(hits[:6]) + (" and %d more" % (len(hits) - 6) if len(hits) > 6 else ""),
                                 flag) if hits else "none of %s's %d symbols%s are defined"
                    % (flag, len(syms), (" or %s* names" % "/".join(prefixes)) if prefixes else "")))
    at = {}
    for e in BUS_ENABLES:
        for f, k in sites.get(e, {}).items():
            if f in STARTUP:
                at[f] = at.get(f, 0) + k
    wm = sites.get(WIFI_MODE_GETTER, {})
    out.append((STATION_ROW, not wm,
                "%s call%s %s (%s) -- the stored wifi_mode is read: built with WICAN_FEATURE_STATION, a "
                "stock feature off in this product" % (" and ".join(sorted(wm)), "s" if len(wm) == 1 else "",
                                                       WIFI_MODE_GETTER,
                                                       ", ".join("%d in %s" % (wm[f], f) for f in sorted(wm)))
                if wm else "no function calls %s" % WIFI_MODE_GETTER))
    out.append((REALDASH_ROW, not at,
                "%s call%s can_enable or its port form (%s) -- a boot-time bus enable (the RealDash, "
                "MQTT, ELM327 or AutoPID boot branch)" % (" and ".join(sorted(at)), "s" if len(at) == 1 else "",
                                             ", ".join("%d in %s" % (at[f], f) for f in sorted(at)))
                if at else "none of %s calls %s" % (", ".join(STARTUP), ", ".join(BUS_ENABLES))))
    bad = []
    for fn, allowed in sorted(BUS_STATE_CALLERS.items()):
        for caller, k in sorted(sites.get(fn, {}).items()):
            if caller not in allowed:
                bad.append("%s from %s (%d)" % (fn, caller, k))
    present = [x for x in BUS_STATE_ABSENT if x in defined]
    seen = "; ".join("%s from %s" % (fn, ", ".join(sorted(sites.get(fn, {})))) for fn in sorted(BUS_STATE_CALLERS))
    out.append((BUS_STATE_ROW, not bad and not present,
                ("other callers: %s" % "; ".join(bad) if bad else "")
                + ("; " if bad and present else "")
                + ("in the image: %s" % ", ".join(present) if present else "")
                if bad or present else "%s; %s not in the image" % (seen, " and ".join(BUS_STATE_ABSENT))))
    return out


def check_no_stock_features(path):
    """Spec 3.2 and 12.3 item 3 (2026-10-16): no stock feature that is off in this
    product is in the image, and only gen_inhibit and the OTA handler change bus state.

    Judged from the image's bytes (STOCK_IMAGE_MARKERS) and the ELF beside it --
    its symbols and the call sites objdump finds -- never from the switches, so a switch set off but not wired to its code
    is still caught. RealDash has no symbol of its own; its boot branch is a
    can_enable() call in the start-up, so its row counts those call sites in
    STARTUP's functions (0 in the product, one per enabled boot branch:
    implementor's objdump, e3d9437, when they were in app_main).
    """
    try:
        img = open(path, "rb").read()
    except OSError as e:
        img = None
        for _f, n, _m in STOCK_IMAGE_MARKERS:
            row(n, None, "cannot read the image (%s)" % e, ref_missing=True)
    if img is not None:
        for n, ok, detail in stock_image_rows(img):
            row(n, ok, detail)
    names = [r[1] for r in STOCK_FEATURES] + [STATION_ROW, REALDASH_ROW, BUS_STATE_ROW]
    elf = os.path.splitext(path)[0] + ".elf"
    if not os.path.exists(elf):
        for n in names:
            row(n, None, "no ELF beside the image, so the check has no reference", ref_missing=True)
        return
    tools, why = _elf_tools(elf)
    if tools is None:
        for n in names:
            row(n, None, why, ref_missing=True)
        return
    r = subprocess.run((tools[0], "--defined-only", elf), capture_output=True, text=True)
    d = subprocess.run((tools[1], "-d", "--no-show-raw-insn", elf), capture_output=True, text=True)
    if r.returncode != 0 or d.returncode != 0 or not d.stdout:
        for n in names:
            row(n, None, "nm exit %d / objdump exit %d on %s" % (r.returncode, d.returncode,
                os.path.basename(elf)), ref_missing=True)
        return
    sites = call_sites(d.stdout, tuple(BUS_STATE_CALLERS) + BUS_STATE_ABSENT + (WIFI_MODE_GETTER,))
    for n, ok, detail in stock_rows(defined_symbols(r.stdout), sites):
        row(n, ok, detail)


RESTART_GUARD_ROW = "the restart guard is linked"
# Spec 12.4 row "The restart guard is linked" (added 2026-12-08, user, Q39; spec 3, "No
# restart leaves the controller on the bus"): the image links the wrapper that every
# software restart passes through. The wrapper is shared/restart_guard's (its SPEC G2):
# a link-time wrap of esp_restart_noos(), set by the component itself, so every caller in
# esp_system reaches __wrap_esp_restart_noos and only the wrapper reaches the real
# function. Judged from the ELF: the wrapper is defined, nothing but the wrapper calls
# esp_restart_noos, and the software restart (esp_restart) and the crash restart
# (panic_restart) both call the wrapper. On b4700450's man image the wrapper's callers
# were call_start_cpu0, esp_restart and panic_restart, and esp_restart_noos's only caller
# the wrapper (tester's objdump, 2026-12-09).
RESTART_WRAP = "__wrap_esp_restart_noos"
RESTART_REAL = "esp_restart_noos"
RESTART_PATHS = ("esp_restart", "panic_restart")


def restart_guard_row(defined, sites):
    """(row, ok, detail) for the restart guard row, from the ELF's defined symbols and
    call_sites over RESTART_REAL and RESTART_WRAP. Pure, so it is tested without a build."""
    bad = []
    if RESTART_WRAP not in defined:
        bad.append("%s is not defined (the wrap is not on the link)" % RESTART_WRAP)
    real = sites.get(RESTART_REAL, {})
    other = sorted(f for f in real if f != RESTART_WRAP)
    if other:
        bad.append("%s is called from %s, not only through the wrapper" % (RESTART_REAL, ", ".join(other)))
    if RESTART_WRAP not in real:
        bad.append("the wrapper does not call the real %s" % RESTART_REAL)
    wrap = sites.get(RESTART_WRAP, {})
    missing = [f for f in RESTART_PATHS if f not in wrap]
    if missing:
        bad.append("%s do%s not call the wrapper" % (" and ".join(missing), "es" if len(missing) == 1 else ""))
    if bad:
        return RESTART_GUARD_ROW, False, "; ".join(bad)
    return RESTART_GUARD_ROW, True, "%s called from %s; %s only from the wrapper" % (
        RESTART_WRAP, ", ".join(sorted(wrap)), RESTART_REAL)


def check_restart_guard_linked(path):
    """Spec 12.4 "The restart guard is linked" (build check): restart_guard_row on the
    ELF beside the image."""
    elf = os.path.splitext(path)[0] + ".elf"
    if not os.path.exists(elf):
        row(RESTART_GUARD_ROW, None, "no ELF beside the image, so the check has no reference", ref_missing=True)
        return
    tools, why = _elf_tools(elf)
    if tools is None:
        row(RESTART_GUARD_ROW, None, why, ref_missing=True)
        return
    r = subprocess.run((tools[0], "--defined-only", elf), capture_output=True, text=True)
    d = subprocess.run((tools[1], "-d", "--no-show-raw-insn", elf), capture_output=True, text=True)
    if r.returncode != 0 or d.returncode != 0 or not d.stdout:
        row(RESTART_GUARD_ROW, None, "nm exit %d / objdump exit %d on %s"
            % (r.returncode, d.returncode, os.path.basename(elf)), ref_missing=True)
        return
    n, ok, detail = restart_guard_row(defined_symbols(r.stdout), call_sites(d.stdout, (RESTART_REAL, RESTART_WRAP)))
    row(n, ok, detail)


HOLD_URI_ROW = "the hold URI is in the image"
# Spec 6.7 (added 2026-12-16, user, Q99 to Q104): "The URI is in every build, prod included";
# spec 3, project URIs: /gen_inhibit_hold at every server start (Q103); the 12.4 row "hold":
# "the URI is in the prod build". Judged from the image: the URI's text as a C string, NUL
# at its end, so a longer URI that starts the same does not count. That the server registers
# it and it answers is the bench half's (POST /gen_inhibit_hold on the flashed image).
HOLD_URI = b"/gen_inhibit_hold"


def hold_uri_row(img):
    """(row, ok, detail) for the hold URI row, from the image's bytes. Pure, so it is tested
    without a build (test_hold_uri_row.py)."""
    n = img.count(HOLD_URI + b"\x00")
    if n:
        return HOLD_URI_ROW, True, "%s found as a C string (%d time%s)" % (
            HOLD_URI.decode(), n, "" if n == 1 else "s")
    return HOLD_URI_ROW, False, "%s is not in the image as a C string: a build without the hold request" % (
        HOLD_URI.decode())


def check_hold_uri(path):
    """Spec 6.7 / 12.4 "hold", the build clause: hold_uri_row on the image."""
    try:
        img = open(path, "rb").read()
    except OSError as e:
        row(HOLD_URI_ROW, None, "cannot read %s (%s)" % (os.path.basename(path), e), ref_missing=True)
        return
    n, ok, detail = hold_uri_row(img)
    row(n, ok, detail)


# ---- the modules (spec 3.4: "An image contains only the modules that it is built with"; spec 1 goal 2, 12.3 item 3)
#
# One entry for each module, and two rows for each (2026-12-31; until then the engine monitor's alone, 2026-12-29,
# user, Q167): an image that is not built with the module has none of its code, and one that is, has it.
# Three readings, and any one fails the first row:
#   the ELF     a source file symbol of the module's (`files`*), or a defined symbol with one of its `prefixes`.
#               The linker keeps an object's file symbol with any code of it, so code called by another name, or
#               static, is found too
#   the build   a compile that read one of its .c files, by the build's own record (ninja -t deps), also if the
#               linker then dropped all of it, because nothing called it
#   the hooks   its code in the files that every image shares: a symbol with `hook` in its name, or its `text` in the
#               image (its requests, its page object, its reasons)
# A header alone is no code and does not fail it. The ELF is the image's own by its hash (shared/tools R1), or the row
# has no reference.
# `token`: what an image built with the module has in its project_name. None: every image of this project has the
# module. `board`: the only board that it may be on (spec 1 goal 2, spec 2); None: any.
MODULES = {
    "ENGMON": {"what": "the engine monitor", "files": "gi_engmon", "prefixes": ("em_", "gm_em_"),
               "not_its": ("em_base_reg_lut",),       # ESP-IDF's ROM linker script, in every image of both chips
               "hook": "engmon", "text": b"engine_monitor", "main": "gi_engmon.c", "token": "em", "board": "wican_pro"},
    "INHIBIT": {"what": "the inhibit", "files": "gi_inhibit", "prefixes": ("gi_inh_", "gm_inh_"), "not_its": (),
                "hook": None, "text": None, "main": "gi_inhibit.c", "token": None, "board": None},
}
BOARD_WORDS = {"wican_pro": "WiCAN Pro", "wican_v3": "WiCAN OBD"}
ENGMON_ROW = "none of the engine monitor's code"
ENGMON_IN_ROW = "the engine monitor module, in a WiCAN Pro image named for it"


def module_rows(mod):
    """(the row of an image without the module, the row of one with it)"""
    where = "in a %s image named for it" % BOARD_WORDS[mod["board"]] if mod["board"] else "in every image"
    return "none of %s's code" % mod["what"], "%s module, %s" % (mod["what"], where)


def module_named(mod, project):
    """Whether an image's project_name says that it has the module"""
    return mod["token"] is None or (project is not None and mod["token"] in project.split("_"))


def engmon_named(project):
    return module_named(MODULES["ENGMON"], project)


def module_row(mod, nm_text, compiled, img=b"", project=None, board=None):
    """(row, ok, detail) from `nm -a --defined-only` of the ELF, the paths that the build's
    compiles read, the image's bytes, its project_name and its board by its header's chip; None where
    one cannot be read. ok None: no reference. Pure, so it is tested without a build
    (test_engmon_row.py)."""
    out_row, in_row = module_rows(mod)
    if module_named(mod, project):
        return module_in_row(mod, in_row, nm_text, compiled, project, board)
    bad = []
    if nm_text is not None:
        syms = [ln.split() for ln in nm_text.splitlines()]
        files = sorted({s[-1] for s in syms if len(s) >= 3 and s[1] == "a" and s[-1].startswith(mod["files"])})
        names = sorted({s[-1] for s in syms if len(s) >= 3 and s[1] != "a" and s[-1].startswith(mod["prefixes"])}
                       - set(mod["not_its"]))
        if files:
            bad.append("the ELF has code of %s" % ", ".join(files))
        if names:
            bad.append("the ELF defines %s%s" % (", ".join(names[:4]),
                                                 " and %d more" % (len(names) - 4) if len(names) > 4 else ""))
    if compiled is not None:
        src = sorted({os.path.basename(p) for p in compiled
                      if os.path.basename(p).startswith(mod["files"]) and not p.endswith((".h", ".hpp"))})
        if src:
            bad.append("the build compiled %s" % ", ".join(src))
    if nm_text is not None and mod["hook"]:
        hooks = sorted({s[-1] for s in syms if len(s) >= 3 and mod["hook"] in s[-1] and s[1] != "a"})
        if hooks:
            bad.append("a shared file has its code: %s" % ", ".join(hooks[:4]))
    if img and mod["text"] and mod["text"] in img:
        bad.append("the image has the text %r" % mod["text"].decode())
    if bad:
        return out_row, False, "; ".join(bad) + "; and project_name %r has no _%s" % (project, mod["token"])
    missing = [w for w, x in (("the ELF's symbols", nm_text), ("the build's record of its compiles", compiled), ("the image", img is not None))
               if not x]
    if missing:
        return out_row, None, "cannot read %s" % " or ".join(missing)
    return out_row, True, "no %s* source is compiled or linked, no %s symbol is defined, and no shared file has its hooks" % (
        mod["files"], " or ".join(x + "*" for x in mod["prefixes"]))


def module_in_row(mod, in_row, nm_text, compiled, project, board):
    """module_row for an image that says it has the module"""
    if mod["board"] and board != mod["board"]:
        return in_row, False, "project_name %r names the module, and the image is for %s: only a %s image may have it" % (
            project, board or "no WiCAN board", BOARD_WORDS[mod["board"]])
    missing = [w for w, x in (("the ELF's symbols", nm_text), ("the build's record of its compiles", compiled)) if not x]
    if missing:
        return in_row, None, "cannot read %s" % " or ".join(missing)
    syms = [ln.split() for ln in nm_text.splitlines()]
    linked = any(len(s) >= 3 and s[1] == "a" and s[-1] == mod["main"] for s in syms)
    built = any(os.path.basename(p) == mod["main"] for p in compiled)
    if not linked or not built:
        return in_row, False, "project_name %r: %s is not %s" % (
            project, mod["main"], " and not ".join([w for w, x in (("compiled", built), ("linked", linked)) if not x]))
    return in_row, True, "project_name %r, with %s" % (
        project, ", ".join(sorted({s[-1] for s in syms if len(s) >= 3 and s[1] == "a" and s[-1].startswith(mod["files"])})))


def engmon_row(nm_text, compiled, img=b"", project=None, board=None):
    return module_row(MODULES["ENGMON"], nm_text, compiled, img, project, board)


# The engine monitor's cap has two zero points (engine-monitor SPEC M6.3): 2100 rpm, and 2300 rpm in an image whose
# name says _z23 after _em. The define is read from the build's own record of its compiles, for every file of the module.
ZERO_ROW = "engine monitor's zero point of the cap is the one its name says"
ZERO_DEFINE, ZERO_DEFAULT, ZERO_NAMES = "EM_CAP_ZERO_RPM", "2100", ("z23",)      # a name is z and the hundreds


def zero_defines(commands):
    """{file of the module: the values of EM_CAP_ZERO_RPM that it was compiled with} from compile_commands.json's list.
    A file compiled without the define has the default."""
    out = {}
    for c in commands:
        name = os.path.basename(c.get("file", ""))
        if name.startswith(MODULES["ENGMON"]["files"]) and name.endswith(".c"):
            args = c.get("command") or " ".join(c.get("arguments", []))
            out[name] = sorted(set(re.findall(r"-D%s=(\w+)" % ZERO_DEFINE, args))) or [ZERO_DEFAULT]
    return out


def zero_row(project, defines):
    """(row, ok, detail) from an image's project_name and zero_defines(), None where that cannot be read. Pure
    (test_engmon_row.py)."""
    tokens = (project or "").split("_")
    marks = [t for t in tokens if re.fullmatch(r"z\d+", t)]
    if not engmon_named(project):
        return ZERO_ROW, not marks, "project_name %r has no module%s" % (project, ", and names a zero point" if marks else "")
    if not defines:
        return ZERO_ROW, None, "cannot read the compiles of the module"
    if any(t not in ZERO_NAMES for t in marks) or len(marks) > 1 or marks and tokens[tokens.index(marks[0]) - 1] != MODULES["ENGMON"]["token"]:
        return ZERO_ROW, False, "project_name %r: %s names no zero point of M6.3" % (project, " ".join(marks))
    want = [marks[0][1:] + "00" if marks else ZERO_DEFAULT]
    bad = {f: v for f, v in sorted(defines.items()) if v != want}
    return ZERO_ROW, not bad, "project_name %r says %s rpm; compiled with %s" % (
        project, want[0], "another in %s" % bad if bad else "it, in %d files" % len(defines))


def compile_commands(build_dir):
    """compile_commands.json's list, or None if it cannot be read."""
    try:
        with open(os.path.join(build_dir, "compile_commands.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


# The modules by the image's one list, main/gm_image.h's X(NAME)s (spec 3.4). A tree from before the list has the
# modules of MODULES by its own files.
LIST_FILE = "gm_image.h"
LISTED_ROW = "every module of the image's list has its rows"


def listed_modules(text):
    """The names in gm_image.h's definitions of GM_MODULES(X), in every branch."""
    return sorted(set(re.findall(r"\bX\((\w+)\)", " ".join(re.findall(r"^\s*#define\s+GM_MODULES\(X\)(.*)$", text, re.M)))))


# ---- a module only decides (spec 3.4): "It does not know the board, the CAN driver, the clock, the web server or the
# flash." The files of each module that decide, and what they include, by the text of the files themselves, include by
# include. The test is a list of what they may include, so a new header must be put on it on purpose: the C headers
# below, which have no input, output or time, and the core's own files. diag_pack.h is shared/diag's packer.
DECIDES_ROW = "a module only decides: no board, driver, clock, web or flash header"
C_HEADERS = {"stdint.h", "stdbool.h", "stddef.h", "string.h", "inttypes.h", "limits.h", "assert.h", "math.h", "type_traits"}
PACKER = {"diag_pack.h"}
# The device side of a module's requests, *_web.* and *_dev.*, is on the shared part's side (gen-inhibit reviewer,
# 2026-12-31): it is not held to this row, and no file that decides may include it, whatever is in it.
DECIDES = {"ENGMON": ("gi_engmon.c", "gi_engmon_module.c", "gi_engmon_diag.c"), "INHIBIT": ("gi_inhibit.c", "gi_inhibit_module.c")}
DECIDES_SHARED = ("gi_signals.c", "gi_intercept.c")     # what they decide with
DEVICE_SIDE = ("_web.h", "_dev.h")


def included(name, read):
    """{header: the file that includes it}, from a file and every file of ours that it includes. read(name): the text of
    a file of firmware/main, or None for any other. Every #include counts, in every #if branch."""
    out, todo, seen = {}, [name], set()
    while todo:
        f = todo.pop()
        text = read(f)
        if f in seen or text is None:
            continue
        seen.add(f)
        text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
        for ln in text.splitlines():
            m = re.match(r"\s*#\s*include\s*(.*)", ln)
            if m:
                h = re.match(r'[<"]([^>"]+)[>"]', m.group(1))
                h = h.group(1) if h else "a macro: %s" % m.group(1).strip()
                out.setdefault(h, f)
                todo.append(h)
    return out


def decides_row(read, decides=None):
    """(row, ok, detail): spec 3.4, on each file of `decides` that the tree has. Pure (test_engmon_row.py)."""
    bad, n, absent = [], 0, []
    decides = decides or dict(DECIDES, **{"": DECIDES_SHARED})
    for mod, files in sorted(decides.items()):
        for f in files:
            if read(f) is None:
                absent.append(f)
                continue
            n += 1
            for h, by in sorted(included(f, read).items()):
                if h.endswith(DEVICE_SIDE) or h not in C_HEADERS | PACKER and read(h) is None:
                    bad.append("%s includes %s%s" % (f, h, " through %s" % by if by != f else ""))
    if bad:
        return DECIDES_ROW, False, "; ".join(bad[:6]) + (" and %d more" % (len(bad) - 6) if len(bad) > 6 else "")
    if absent:
        return DECIDES_ROW, None, "no %s in firmware/main" % ", ".join(absent)
    return DECIDES_ROW, True, "%d files; they include only the core's files, C headers and the packer" % n


def main_text(name, main=None):
    p = os.path.join(main or os.path.join(REPO, "main"), name)
    try:
        with open(p, encoding="utf-8") as fh:
            return fh.read()
    except (OSError, ValueError):
        return None


def check_module_sources():
    """Spec 3.4 on the tree's own text: the list's modules are known here, and each module only decides."""
    name, ok, detail = decides_row(main_text)
    row(name, ok, detail, ref_missing=ok is None)
    text = main_text(LIST_FILE)
    if text is None:
        row(LISTED_ROW, None, "no main/%s: a tree from before the list of modules" % LIST_FILE, ref_missing=True)
        return
    names = listed_modules(text)
    unknown = [m for m in names if m not in MODULES or m not in DECIDES]
    row(LISTED_ROW, bool(names) and not unknown,
        "not known to these checks: %s" % ", ".join(unknown) if unknown else
        "%s, each in MODULES and DECIDES" % ", ".join(names) if names else "no GM_MODULES(X) in main/%s" % LIST_FILE)


def compiled_paths(build_dir, run=subprocess.run):
    """Every path that the build's compiles read, by `ninja -t deps` in the build folder and in
    each CMake build folder below it (valid records only), or None if one cannot be read."""
    import build_switches as BS
    ninja = BS.cache_value(build_dir, "CMAKE_MAKE_PROGRAM") or "ninja"
    out = []
    for folder in BS.build_folders(build_dir):
        try:
            d = run([ninja, "-t", "deps"], cwd=folder, capture_output=True, text=True)
        except OSError:
            return None
        if d.returncode != 0:
            return None
        out += BS.parse_deps(d.stdout)
    return out


def check_no_engine_monitor(path, run=subprocess.run):
    """Spec 3.4, 1 goal 2 and 12.3 item 3: module_row for each module, on the image's own ELF and its build folder."""
    elf = os.path.splitext(path)[0] + ".elf"
    text = None
    try:
        with open(elf, "rb") as fh:
            own = hashlib.sha256(fh.read()).hexdigest() == image_hash(path)
    except OSError:
        own = False
    tools = _elf_tools(elf)[0] if own else None
    if tools is not None:
        r = run((tools[0], "-a", "--defined-only", elf), capture_output=True, text=True)
        text = r.stdout if r.returncode == 0 else None
    try:
        with open(path, "rb") as fh:
            img = fh.read()
    except OSError:
        img = None
    desc = app_desc(path) if img else None
    compiled = compiled_paths(os.path.dirname(os.path.abspath(path)), run)
    for mod in MODULES.values():
        n, ok, detail = module_row(mod, text, compiled, img, desc and desc[1], board_of_image(path) if img else None)
        if not own:
            detail += "; the file beside the image is not its ELF, by the hash in the image"
        row(n, ok, detail, ref_missing=ok is None)
    n, ok, detail = zero_row(desc and desc[1], zero_defines(compile_commands(os.path.dirname(os.path.abspath(path))) or []))
    row(n, ok, detail, ref_missing=ok is None)


def check_switches_classified(build_dir=None):
    """Spec 12.3 item 3 (added 2026-10-13, user): every build-time switch is
    classified, and an unclassified one fails the build checks.

    The CMake files come from the record of the image's own build directory
    (build_switches.read_record); a record that cannot be read or trusted
    fails the row rather than falling back to a list.

    The scan and the table are in build_switches.py, which tests itself
    (test_build_switches.py). These rows report its three findings separately,
    because they mean different things: an unlisted symbol is a switch nobody
    has decided about; a stale entry is coverage that no longer covers anything
    (a renamed switch leaves one behind); a malformed entry is a decision with
    no reason or no refusal row.
    """
    try:
        import build_switches as BS
    except ImportError as e:
        row("every build-time switch classified", None,
            "cannot import build_switches (%s)" % e, ref_missing=True)
        return
    try:
        rec = BS.read_record(REPO, build_dir or os.path.join(REPO, "build"))
    except BS.RecordError as e:
        row("every build-time switch classified", False,
            "the build's record of its CMake files cannot be used: %s" % e)
        return
    found = BS.scan(REPO, rec)
    unlisted, stale, bad = BS.classify(found)
    counts = {}
    for s in found:
        if s in BS.SWITCHES:
            c = BS.SWITCHES[s][0]
            counts[c] = counts.get(c, 0) + 1
    row("every build-time switch classified", not unlisted,
        ("UNLISTED: " + "; ".join("%s (%s)" % (s, ", ".join(found[s][:2])) for s in unlisted))
        if unlisted else "%d symbols tested, all listed (%s)"
        % (len(found), ", ".join("%d %s" % (n, c) for c, n in sorted(counts.items()))))
    row("no stale switch entries", not stale,
        "listed but no longer tested: " + ", ".join(stale) if stale
        else "every listed switch is still tested")
    row("switch table well-formed", not bad, "; ".join(bad) if bad
        else "every entry has a class, a reason, and (test-only) a refusal row")


APP_ELF_SHA_OFF = 0xB0           # esp_app_desc_t.app_elf_sha256, at 0x90 in the descriptor
ROWS_FILE = "vtrux_project_rows.json"


def image_hash(path):
    """The ELF's SHA-256 the image embeds (shared/tools SPEC R1), hex, or None."""
    try:
        with open(path, "rb") as fh:
            fh.seek(APP_ELF_SHA_OFF)
            b = fh.read(32)
    except OSError:
        return None
    return b.hex() if len(b) == 32 and app_desc(path) is not None else None


def judge_rule(rule, img, syms, project, produced):
    """(ok, detail) for one of a switch's refusal rules, as shared/tools R20 reads
    them. ok None: no reference (no image, no ELF or no nm). syms: the ELF's
    defined symbols or None; produced: {row name: ok} of the rows this run wrote."""
    (k, v), = rule.items()
    if k == "project_row":
        if v not in produced:
            return False, "row %r was not produced by this run" % v
        return True, "row %r produced" % v
    if k == "bin_strings_absent":
        if img is None:
            return None, "no image"
        hits = [x for x in v if x.encode("latin-1") in img]
        return not hits, "image carries %s" % ", ".join(repr(h) for h in hits) if hits else "%d strings absent" % len(v)
    if k == "project_name_token_absent":
        if project is None:
            return None, "no project name"
        hit = v.strip("_") in project.split("_")
        return not hit, "project_name %r%s" % (project, " has the token %r" % v if hit else "")
    if syms is None:
        return None, "no ELF symbols"
    if k == "elf_symbols_absent":
        hits = sorted(x for x in v if x in syms)
    else:
        hits = sorted(x for x in syms if any(x.startswith(pre) for pre in v))
    return not hits, "ELF defines %s" % ", ".join(hits[:3]) if hits else "none defined"


def check_test_only_refused(path=None):
    """Each test-only switch's, and each stock feature's, refusal rules pass on
    this image.

    Run AFTER the image rows. The rules are the table's (vtrux_checks.json,
    "build_switches", moved there 2026-10-24 so the shared R20 check reads the
    same table): strings absent from the image, symbols absent from the ELF,
    a project-name token absent, or a row this run produced. A project_row rule
    whose row was never produced -- renamed, or never written -- would otherwise
    be a refusal on paper only. Evaluated here as well as by the shared check, so
    this gate stays as strong as it was until gen-inhibit's release builds move
    to the shared tooling (reviewer, 2026-10-24).
    """
    try:
        import build_switches as BS
    except ImportError as e:
        for label in ("test-only switch", "stock feature off in this product"):
            row("every %s has a refusal row" % label, None,
                "cannot import build_switches (%s)" % e, ref_missing=True)
        return
    produced = {r[0]: r[1] for r in rows}
    img = syms = project = None
    if path is not None:
        try:
            img = open(path, "rb").read()
        except OSError:
            img = None
        d = app_desc(path) if img is not None else None
        project = d[1] if d else None
        elf = os.path.splitext(path)[0] + ".elf"
        exe = None
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from elf_checks import find_nm
            exe = find_nm(elf)
        except ImportError:
            pass
        if exe and os.path.exists(elf):
            r = subprocess.run((exe, "--defined-only", elf), capture_output=True, text=True)
            if r.returncode == 0:
                syms = defined_symbols(r.stdout)
    for cls, label in ((BS.TEST, "test-only switch"), (BS.STOCK, "stock feature off in this product")):
        entries = sorted((s, e) for s, e in BS.SWITCHES.items() if e[0] == cls)
        bad, noref = [], []
        for s, e in entries:
            rules = e[3] if isinstance(e[3], list) else []
            if not rules:
                bad.append("%s: no refusal rules" % s)
            for rule in rules:
                if not (isinstance(rule, dict) and len(rule) == 1):
                    bad.append("%s: malformed rule %r" % (s, rule))
                    continue
                ok, detail = judge_rule(rule, img, syms, project, produced)
                if ok is None:
                    noref.append("%s: %s" % (s, detail))
                elif not ok:
                    bad.append("%s: %s" % (s, detail))
        if bad:
            row("every %s has a refusal row" % label, False, "; ".join(bad))
        elif noref:
            row("every %s has a refusal row" % label, None, "no reference: " + "; ".join(noref),
                ref_missing=True)
        else:
            row("every %s has a refusal row" % label, True,
                "all %d pass their table rules on this image" % len(entries))


def write_project_rows(path):
    """build/vtrux_project_rows.json for the shared R20 check (Q8, reviewer
    2026-10-24): this run's rows, PASS or FAIL (a NO REF is not a pass), bound to
    the image they judged by its image hash. Written beside the image, in its
    build directory. Returns the file's path, or None with no image hash."""
    h = image_hash(path)
    if h is None:
        return None
    verdicts = {}
    for name, ok, _detail, ref_missing in rows:
        v = "PASS" if ok is True and not ref_missing else "FAIL"
        verdicts[name] = "FAIL" if verdicts.get(name) == "FAIL" else v
    out = os.path.join(os.path.dirname(os.path.abspath(path)), ROWS_FILE)
    with open(out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump({"image_hash": h, "rows": verdicts}, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return out


def _count_calls(p, needle):
    """How many times `needle(` is called in the file at p, comments excluded,
    or None with no file.

    Crude on purpose. A real parser would be better and is not available here; what
    matters is that the count is CONSERVATIVE -- a commented-out call is skipped, so
    the row cannot pass because a real call hid behind a comment marker.
    """
    if not os.path.exists(p):
        return None
    n = 0
    for line in open(p, encoding="utf-8", errors="replace"):
        t = line.strip()
        if t.startswith("*") or t.startswith("//") or t.startswith("/*"):
            continue
        n += t.count(needle + "(")
    return n


def _code_of(p):
    """The file's text with its comments taken out."""
    text = open(p, encoding="utf-8", errors="replace").read()
    return re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.S)


def _sites_by_function(p, needle):
    """[the function each call of `needle(` in the file at p is in], in the file's order, comments
    excluded; "no function" for one outside every body (a macro)."""
    code = _code_of(p)
    out = []
    bodies = []
    for m in re.finditer(r"^[A-Za-z_][\w \t*]*?\b(\w+)\s*\([^;{}]*\)\s*\{", code, re.M):
        depth, k = 1, m.end()
        while k < len(code) and depth:
            depth += {"{": 1, "}": -1}.get(code[k], 0)
            k += 1
        bodies.append((m.end(), k, m.group(1)))
    for c in re.finditer(r"\b%s\s*\(" % re.escape(needle), code):
        out.append(next((name for a, b, name in bodies if a <= c.start() < b), "no function"))
    return out


# The instrument-only abort probe: never in a flight build, refused by the
# integrity check (spec 3.2's exemption). main/gi_txabort_probe.c until port
# step 1c moved it to shared/twai_port's test_app/ (T13).
PROBE = "managed_components/vtrux__twai_port/test_app/twai_port_txabort_probe.c"

# The shared TWAI port (shared/twai_port), since port step 1b: its files as the
# shipping source labels them, from the copy the build downloaded.
TWAI_PORT_C = "managed_components/vtrux__twai_port/twai_port.c"
TWAI_PORT_LL = "managed_components/vtrux__twai_port/twai_port_ll_%s.c"     # % the chip (T8)
TWAI_PORT_DIR = "managed_components/vtrux__twai_port/"
# The function of each file that holds T8's abort, and those of T17's two, of the kept-driver switch,
# which the ESP32-S3's file alone has (spec 12.4, user, 2026-12-29, Q179).
T8_ABORT = {"esp32c3": "twai_port_abort_if_awaiting", "esp32s3": "abort_if_awaiting_raw"}
T17_ABORTS = {"esp32c3": (), "esp32s3": ("twai_port_ll_abort", "twai_port_ll_reabort")}
KEPT_SWITCH = "kept_driver_switch"


def check_one_transmit_owner(build_dir=None, run=subprocess.run):
    """Spec 5.2 item 1: one transmit owner, asserted in the source.

    The image cannot show this -- a call is a call -- so it lives with the other
    source rows. Since port step 1b (spec 5.2 item 1 and 3.3, user, 2026-10-31)
    one caller of twai_transmit() is allowed and no more:

      twai_port.c  twai_port_send(), shared/twai_port's send: "only twai_port's
                   send calls the TWAI transmit API" (twai_port T6). Both of
                   gen-inhibit's senders reach the driver through it: the
                   scheduler's device HAL in gen_inhibit.c, and the stock send
                   (can_port on port 0), which is refused whenever gen_inhibit
                   owns the bus (spec 3.2; can_port C4).
                   That refusal is ALSO a trip-7 correctness requirement: the
                   inhibit is judged complete from msgs_to_tx == 0, which proves our
                   frame went out only because nothing else can be queued behind it.

    Until step 1b the two callers were main/can.c's can_send() and
    gen_inhibit.c's device HAL; can.c is gone and gen_inhibit.c now calls the
    port. A second caller anywhere in the shipping source (shipping_sources():
    main/ and the shared components the build compiled) would break trip 7
    silently, which is why this is a check and not a comment.
    """
    name = "one transmit owner (spec 5.2 item 1)"
    files, why = shipping_sources(build_dir or os.path.join(REPO, "build"), run)
    if files is None:
        row(name, None, "the shipping source cannot be listed: %s" % why, ref_missing=True)
        return
    allowed = {TWAI_PORT_C: 1}
    bad = []
    total = 0
    for rel, limit in sorted(allowed.items()):
        n = _count_calls(files.get(rel, ""), "twai_transmit")
        if n is None:
            row(name, None, "%s is missing" % rel, ref_missing=True)
            return
        total += n
        if n > limit:
            bad.append("%s has %d (at most %d)" % (rel, n, limit))

    # Anything else in the shipping source must not call it at all.
    for rel in sorted(files):
        if rel in allowed or rel == PROBE:
            continue
        n = _count_calls(files[rel], "twai_transmit")
        if n:
            bad.append("%s calls it %d time(s) and must not" % (rel, n))
            total += n

    row(name, not bad,
        "; ".join(bad) if bad else
        "twai_transmit is called only by twai_port's send (%d call sites in %d "
        "files)" % (total, len(files)))


def check_private_abort_confined(build_dir=None, run=subprocess.run):
    """The private HAL abort appears exactly ONCE, in twai_port's register file; on the WiCAN Pro
    also at the two sites of the kept-driver switch, while nothing chooses that switch.

    twai_ll_set_cmd_abort_tx() is below the public driver API. Spec 5.2 items 4 and
    9 sanction its use -- item 4's abort-and-recheck loop is built on it -- so it
    legitimately ships. But it is exactly the kind of call that spreads, and the
    measurement build existed specifically to keep it OUT of a shipping image, so
    the no-instrument rows say nothing about it.

    Since port step 1b the register-level code is shared/twai_port's, "in one
    file per chip" (twai_port T8): one site, in the register file of the build's
    chip, twai_port_ll_esp32c3.c or twai_port_ll_esp32s3.c, inside the critical section that makes the read and the write indivisible.
    Anywhere else in the shipping source (shipping_sources()) is a finding;
    until step 1b the one site was in gen_inhibit.c. The scheduler reaches it
    through the port's twai_port_abort_if_awaiting(), so once the scheduler is
    wired in, gen_inhibit.c must call that, or the abort has been lost.

    THE ESP32-S3's FILE HAS TWO MORE (spec 12.4, user, 2026-12-29, Q179): twai_port T17's, of the
    kept-driver switch. "They are allowed only while no gen-inhibit source sets
    kept_driver_switch; the check names each site by its function and looks for that setting."
    So each site is judged by its function, at most once each. The setting is looked for in every
    shipping source but twai_port's own, which defines it: any mention outside a comment counts.
    """
    name = "the private TWAI abort is confined"
    files, why = shipping_sources(build_dir or os.path.join(REPO, "build"), run)
    if files is None:
        row(name, None, "the shipping source cannot be listed: %s" % why, ref_missing=True)
        return
    chip = build_target(build_dir or os.path.join(REPO, "build"))
    ll = TWAI_PORT_LL % chip
    hits = []
    for rel in sorted(files):
        if rel == PROBE:
            continue
        sites = _sites_by_function(files[rel], "twai_ll_set_cmd_abort_tx")
        if sites:
            hits.append((rel, sites))
    t8, t17 = T8_ABORT.get(chip), T17_ABORTS.get(chip, ())
    in_ll = dict(hits).get(ll, [])
    extra = [f for f in in_ll if f != t8]
    keeps = sorted(rel for rel in files if not rel.startswith(TWAI_PORT_DIR)
                   and re.search(r"\b%s\b" % KEPT_SWITCH, _code_of(files[rel])))

    # IS THE SCHEDULER WIRED IN? Keyed on gen_inhibit.c including gi_sched.h,
    # because that is what makes the port's abort mandatory for gen-inhibit rather
    # than merely available. Wired in, no call would mean the abort had been LOST
    # -- an inhibit that can never preempt telemetry, which is the whole point of
    # section 5.2. So the requirement flips with the integration instead of
    # needing someone to remember to tighten it.
    gi = files.get("main/gen_inhibit.c", "")
    wired, port_calls = False, 0
    if os.path.exists(gi):
        for line in open(gi, encoding="utf-8", errors="replace"):
            if line.strip().startswith('#include "gi_sched.h"'):
                wired = True
                break
        port_calls = _count_calls(gi, "twai_port_abort_if_awaiting")

    problems = []
    if not (len(hits) == 1 and in_ll.count(t8) == 1
            and len(set(extra)) == len(extra) and set(extra) <= set(t17)):
        problems.append(
            "no shipping source calls twai_ll_set_cmd_abort_tx: twai_port's register file "
            "has lost it (T8)" if not hits else
            "called from %s -- it may appear ONCE, in %s's %s%s, and nowhere else"
            % (", ".join("%s x%d (%s)" % (rel, len(s), ", ".join(s)) for rel, s in hits), ll, t8,
               ", and once each in T17's %s" % " and ".join(t17) if t17 else ""))
    if extra and keeps:
        problems.append("%s names %s: T17's %s may then run (spec 12.4, Q179)" % (
            ", ".join(keeps), KEPT_SWITCH, " and ".join(extra)))
    if wired and not port_calls:
        problems.append(
            "the scheduler IS wired in but gen_inhibit.c never calls "
            "twai_port_abort_if_awaiting -- the abort has been lost, so an inhibit "
            "can never preempt telemetry")
    row(name, not problems,
        "; ".join(problems) if problems else
        "exactly one site, %s in %s (T8)%s%s"
        % (t8, os.path.basename(ll), "; also T17's %s, and no other source names %s" % (
            " and ".join(extra), KEPT_SWITCH) if extra else "", ", reached from gen_inhibit.c's device HAL through "
           "twai_port_abort_if_awaiting (x%d)" % port_calls if wired else
           "; the scheduler is not wired in"))


def check_abort_reason_parity(dbc_path):
    """Every gi_abort_t value has a VAL_ entry for diag_abort_reason.

    Counts VALUES, not names. The DBC's CM_ for this signal says APPEND ONLY --
    position is meaning, because reordering changes what every recorded log means --
    so if the enum has N values the VAL_ table must define 0..N-1. Names are
    deliberately not compared: the DBC shortens them, so a name check would be noisy
    and the row would get loosened. A missing VALUE is unambiguous.

    This exists because "DBC defines every diag page" covers MESSAGES and nothing
    covered this enum, so GI_ABORT_SKIPS = 15 reached the core while the DBC stopped
    at 14 -- a capture would have decoded it as a bare integer beside a column of
    names, which reads like a data problem rather than a missing definition.
    """
    dh = _diag_host()
    try:
        src = dh.core_text(os.path.join(REPO, "main"))     # one header per layer since 2026-12-28
    except dh.DiagHostError as e:
        row("abort reasons are all in the DBC", None, str(e), ref_missing=True)
        return
    j = src.find("} gi_abort_t;")
    i = src.rfind("typedef enum", 0, max(j, 0))
    if i < 0 or j < 0:
        row("abort reasons are all in the DBC", None,
            "could not find the gi_abort_t enum", ref_missing=True)
        return
    names = []
    for line in src[i:j].split("\n"):
        t = line.strip()
        if t.startswith("GI_ABORT_"):
            names.append(t.split(",")[0].split()[0])
    if not names:
        row("abort reasons are all in the DBC", None,
            "no GI_ABORT_ names parsed", ref_missing=True)
        return

    if not dbc_path or not os.path.exists(dbc_path):
        row("abort reasons are all in the DBC", None,
            _no_ref("DBC", dbc_path), ref_missing=True)
        return
    val_line = None
    for line in open(dbc_path, encoding="utf-8", errors="replace"):
        if line.startswith("VAL_ ") and "diag_abort_reason" in line:
            val_line = line
            break
    if val_line is None:
        row("abort reasons are all in the DBC", False,
            "the DBC has no VAL_ table for diag_abort_reason at all")
        return

    defined = set()
    toks = val_line.split()
    for k in range(len(toks) - 1):
        if toks[k].isdigit() and toks[k + 1].startswith('"'):
            defined.add(int(toks[k]))

    missing = [v for v in range(len(names)) if v not in defined]
    row("abort reasons are all in the DBC", not missing,
        "the enum has %d values and the DBC defines %d; MISSING %s (%s)"
        % (len(names), len(defined), missing,
           ", ".join(names[v] for v in missing if v < len(names)))
        if missing else
        "all %d gi_abort_t values have a VAL_ entry" % len(names))


def _strip_c(text):
    """C text without its comments."""
    return re.sub(r"//[^\n]*", " ", re.sub(r"/\*.*?\*/", " ", text, flags=re.S))


def core_raises_tx_late(text):
    """True if the core's text (its .c files) has a call of its abort with GI_ABORT_TX_LATE.
    The abort is gi_inh_abort() since the intercept-layer split (67573160, 2026-12-28) and was
    inhibit_abort(); until 2026-12-28 this looked for the old name only, in one file, so it
    could not have seen the core raise it."""
    return bool(re.search(r"\b(?:gi_inh_abort|inhibit_abort)\s*\([^;{}]*\bGI_ABORT_TX_LATE\b", _strip_c(text)))


def check_lateness_has_a_detector():
    """Something must actually call gi_on_inhibit_skip().

    Spec 7 trip 7 as amended moved lateness detection out of the core: the core no
    longer trips when an inhibit is still outstanding at the VCM's next 0x051, and
    the transmit scheduler is what withdraws the frame and reports a skip. Between
    those two changes there is a window in which the core has stopped checking and
    nothing has started -- and an image built there detects NO late or withdrawn
    inhibit at all. No trip, no skip, no count. That is worse than the build before
    the rework began.

    So this row fails until gen_inhibit.c calls gi_on_inhibit_skip(), which refuses
    every image built in that window. It replaces remembering, and the bench counts:
    the bench is exactly where an image gets flashed without thinking.
    """
    gi = os.path.join(REPO, "main", "gen_inhibit.c")
    dh = _diag_host()
    try:
        core = dh.core_text(os.path.join(REPO, "main"), dh.CORE_C)
        with open(gi, encoding="utf-8", errors="replace") as fh:
            shim_reports = "gi_on_inhibit_skip(" in _strip_c(fh.read())
    except (dh.DiagHostError, OSError) as e:
        row("lateness has a detector", None, "main sources missing: %s" % e,
            ref_missing=True)
        return

    # The core's own TX_LATE abort: present only if something still raises it.
    raises_tx_late = core_raises_tx_late(core)

    ok = shim_reports or raises_tx_late
    row("lateness has a detector", ok,
        "gen_inhibit.c calls gi_on_inhibit_skip()" if shim_reports else
        ("the core still raises GI_ABORT_TX_LATE itself" if raises_tx_late else
         "NOTHING DETECTS A LATE OR WITHDRAWN INHIBIT. The core's TX_LATE abort is "
         "gone (spec 7 trip 7, amended) and gen_inhibit.c does not call "
         "gi_on_inhibit_skip(), so this image has no lateness check of any kind -- "
         "no trip, no skip, no count. Do not flash it anywhere, bench included."))


RECORDS = ("firmware", "builds", "gen-inhibit")


def records_dir():
    """Where shared/tools SPEC R13 puts gen-inhibit's release records:
    `$REVERSE_IT_DIR/firmware/builds/gen-inhibit/`, or None with the variable unset."""
    ri = os.environ.get("REVERSE_IT_DIR")
    return os.path.join(ri, *RECORDS) if ri else None


def check_prod_record(path, folder=None):
    """Spec 12.3 item 3: a truck image must have its release build record.

    A prod build is a release build of the shared build tooling at the pinned
    version (moved there at port step 0, user, 2026-10-25; `tools/prod_build.py`
    and its `<image>.prod.json` are retired). That build refuses a worktree with
    uncommitted changes, reconfigures first and checks the downloaded
    components, and only then writes one record, named by the image hash, with
    the image beside it (shared/tools SPEC R13), in `folder` (default
    `records_dir()`). So the record's existence is the evidence that those
    refusals ran: the record holds no flag for them to assert.

    WHY THE RECORD RATHER THAN RE-CHECKING HERE. The conditions are about the
    MOMENT OF THE BUILD and cannot be reconstructed afterwards: the tree can be
    committed after a dirty build, a component can be restored after being
    modified, and `git describe` has already been baked in at configure time.
    Re-running the checks now would pass on an image that was built when they
    would have failed -- which is the same trap the retired sources-older row
    (port step 0c) existed for, one level up.

    NO RECORD IS NO REFERENCE, NOT A FAILURE (spec 12.3 item 3, changed
    2026-10-07, user). An image with no record is "not a prod build". A bench
    image is normally built on a dirty tree, so a FAIL here fired on every
    bench run and meant nothing. The truck pre-flash checklist is what refuses
    such an image (bring-up row 1.3b), not this row. A record that IS present
    but unreadable or disagrees with the image is still a FAIL: that is a
    claim to be a prod build that does not hold. The record is found by the
    image hash read from the image itself, never by the file's name.

    WHICH .bin IS THE RECORD'S. R13 puts the `.bin` beside the record but does
    not name it, so the one the record names under `image.bin` is read, and
    with none named, `<image hash>.bin`. Either must be this image, byte for
    byte: the image hash is the ELF's, so it alone would not see bytes changed
    after the build.
    """
    name = "prod-build record present"
    h = image_hash(path)
    if h is None:
        row(name, None, "not a prod build: no image hash can be read from the image, so no release record "
            "(shared/tools R13) can name it; the pre-flash checklist refuses this one", ref_missing=True)
        return
    folder = folder or records_dir()
    if folder is None:
        row(name, None, "REVERSE_IT_DIR is unset, so the release records (shared/tools R13) cannot be looked "
            "for; give the folder with --records", ref_missing=True)
        return
    rec_path = os.path.join(folder, h + ".json")
    if not os.path.isfile(rec_path):
        row(name, None, "not a prod build: no release record %s.json in %s, so nothing establishes it was "
            "built by the shared tooling's release build (spec 12.3 item 3); the pre-flash checklist "
            "refuses this one" % (h, folder), ref_missing=True)
        return
    try:
        with open(rec_path, encoding="utf-8") as fh:
            rec = json.load(fh)
        if not isinstance(rec, dict):
            raise ValueError("not a JSON object")
    except Exception as e:
        row(name, False, "%s.json is unreadable: %s" % (h, e))
        return

    data = open(path, "rb").read()
    problems = []
    if rec.get("image_hash") != h:
        problems.append("image hash %s != recorded %s" % (h, rec.get("image_hash")))
    if rec.get("project") != "gen-inhibit":
        problems.append("project %r, not gen-inhibit" % rec.get("project"))
    if rec.get("image_size") != len(data):
        problems.append("size %d != recorded %s" % (len(data), rec.get("image_size")))
    named = (rec.get("image") or {}).get("bin") if isinstance(rec.get("image"), dict) else None
    beside = os.path.join(folder, os.path.basename(named) if isinstance(named, str) and named else h + ".bin")
    if not os.path.isfile(beside):
        problems.append("no %s beside the record" % os.path.basename(beside))
    elif open(beside, "rb").read() != data:
        problems.append("%s beside the record is not this image" % os.path.basename(beside))
    tooling = rec.get("tooling") if isinstance(rec.get("tooling"), dict) else {}
    row(name, not problems,
        "; ".join(problems) if problems else
        "release record %s.json: built from %s by shared/tools %s, image beside it identical"
        % (h[:16], (rec.get("commit") or "?")[:7], tooling.get("tag") or "?"))


WICAN = "vtrux/wican"     # the shared stock code (shared/wican), since port step 1a
WEB_OTA = "vtrux/web_ota"  # the web server and WiFi start-up, since shared tag 2026.12.04.5
RXQ = "GEN_INHIBIT_RX_QUEUE_LEN"     # gen_inhibit.c, since port step 1b (was can.c's CAN_RX_QUEUE_LEN)
RXQ_ROW = "%s >= 64" % RXQ


def check_source(build_dir=None):
    """Spec 5.1 items 1 and 3: two facts that live only in the source.

    Neither can be read from the image, and both are things the host suite is
    structurally unable to see -- so without these rows they rest on nobody
    having changed a constant.

    RX QUEUE DEPTH, TWICE OVER. Spec 12.4 asks for ">= 64 whenever the driver
    is installed (E1 reads the depth the driver was installed with; E3 or a
    source check pins it)". This is the pinning half, and it also closes a gap
    that existed in the other direction: E4's load model carries its own
    RX_DEPTH in make_scenarios.py, independent of the firmware's
    constant, with nothing requiring them to agree. If they drifted, the
    model would quietly stop describing the device and every E4 result would
    still pass. Review 2026-09-26 confirmed both mutations survived every suite:
    removing the override line, and setting 32 back to 5. Since port step 1b
    the constant is gen_inhibit.c's GEN_INHIBIT_RX_QUEUE_LEN, which gen-inhibit
    puts in port 0's twai_port configuration (spec 3.3: "an RX queue of at
    least 64"); until then it was main/can.c's CAN_RX_QUEUE_LEN. Read from the
    project the build belongs to (project_path()).

    WIFI STORAGE. Spec 5.1 item 3's argument that no flash write happens while
    the inhibitor owns the bus depends on the WiFi driver keeping its
    configuration in RAM -- the spec says "asserted, not assumed". This asserts
    it. Since port step 1a the WiFi start-up is the stock code's, wifi_network.c
    in vtrux/wican, read from the copy the image's build downloaded
    (shared_folders()), as the partition row reads the board's. Since the web
    server's move (shared tag 2026.12.04.5) wifi_network.c is vtrux/web_ota's:
    when the project lists vtrux/web_ota, the row reads only its copy, and a
    copy left in vtrux/wican does not rescue a missing one.
    """
    project = project_path(build_dir or os.path.join(REPO, "build"))
    gi_c = os.path.join(project, "main", "gen_inhibit.c")
    ms_py = os.path.join(PROJECT, "test", "gen_inhibit_host", "make_scenarios.py")
    folders = shared_folders(project)
    wifi_home = WEB_OTA if WEB_OTA in folders else WICAN
    wifi_dir = folders.get(wifi_home)
    wifi_c = os.path.join(wifi_dir, "wifi_network.c") if wifi_dir else None
    wifi_rel = "%s's wifi_network.c" % wifi_home

    fw_depth = None
    if os.path.exists(gi_c):
        text = open(gi_c, encoding="utf-8", errors="replace").read()
        m = re.search(r"^#define\s+%s\s+(\d+)" % RXQ, text, re.M)
        if m:
            fw_depth = int(m.group(1))
        # The constant existing is not the same as it reaching the driver.
        #
        # LINE BY LINE, SKIPPING COMMENTS. The first version of this row matched
        # the whole file with a regex, so a COMMENTED-OUT
        # `// g_config.rx_queue_len = CAN_RX_QUEUE_LEN;` satisfied it -- the
        # reviewer demonstrated the mutation passing on 2026-09-26. A check that
        # a comment can satisfy is not a check, and the same discipline was
        # already being used two rows down for the WiFi storage call, which is
        # what makes the miss embarrassing rather than subtle.
        applied = None
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith("//") or s.startswith("*") or s.startswith("/*"):
                continue
            if re.search(r"rx_queue_len\s*=\s*%s\b" % RXQ, s):
                applied = s
                break
        row("rx_queue_len override applied", applied is not None,
            "main/gen_inhibit.c assigns %s" % applied if applied else
            "no live assignment of rx_queue_len from %s in main/gen_inhibit.c, so "
            "port 0's RX depth is twai_port's default, not gen-inhibit's own "
            "(spec 3.3)" % RXQ)
    else:
        row("rx_queue_len override applied", None,
            "no main/gen_inhibit.c at %s" % gi_c, ref_missing=True)

    if fw_depth is None:
        row(RXQ_ROW, None,
            "could not read %s from main/gen_inhibit.c" % RXQ, ref_missing=True)
    else:
        row(RXQ_ROW, fw_depth >= 64,
            "%s is %d (spec 5.1 item 1 requires at least 64)" % (RXQ, fw_depth))

    model_depth = None
    if os.path.exists(ms_py):
        m = re.search(r"^RX_DEPTH\s*=\s*(\d+)",
                      open(ms_py, encoding="utf-8", errors="replace").read(), re.M)
        if m:
            model_depth = int(m.group(1))
    if fw_depth is None or model_depth is None:
        row("E4 RX_DEPTH matches firmware", None,
            "firmware=%r model=%r -- one of them could not be read"
            % (fw_depth, model_depth), ref_missing=True)
    else:
        row("E4 RX_DEPTH matches firmware", model_depth == fw_depth,
            "make_scenarios.RX_DEPTH=%d, %s=%d"
            % (model_depth, RXQ, fw_depth))

    if wifi_c is None or not os.path.exists(wifi_c):
        row("WiFi storage is RAM-only", None,
            "no %s: %s" % (wifi_rel, "%s is not a shared component in %s" % (wifi_home, BUILD_FILE)
                           if wifi_c is None else "no file at %s" % wifi_c), ref_missing=True)
    else:
        text = open(wifi_c, encoding="utf-8", errors="replace").read()
        # Called, not merely mentioned: the argument must be WIFI_STORAGE_RAM and
        # the line must not be commented out.
        hit = None
        for ln in text.splitlines():
            s = ln.strip()
            if s.startswith("//") or s.startswith("*") or s.startswith("/*"):
                continue
            if "esp_wifi_set_storage" in s and "WIFI_STORAGE_RAM" in s:
                hit = s
                break
        row("WiFi storage is RAM-only", hit is not None,
            "%s calls %s" % (wifi_rel, hit) if hit else
            "no live esp_wifi_set_storage(WIFI_STORAGE_RAM) call found, so spec "
            "5.1 item 3's claim that the WiFi driver writes no NVS is unbacked")


def check_schema_doc(doc_path):
    """The schema doc's stated version against the core's."""
    ver = core_schema_ver()
    if not doc_path or not os.path.exists(doc_path):
        row("schema doc version matches", None,
            _no_ref("schema doc", doc_path), ref_missing=True)
        return
    text = open(doc_path, encoding="utf-8").read()
    m = re.search(r"diag_schema_ver[^|]*\|[^|]*?\*\*(\d+)\*\*", text)
    if not m:
        m = re.search(r"schema version \(currently \*\*(\d+)\*\*\)", text)
    if not m:
        row("schema doc version matches", None,
            "could not find a stated version in the doc", ref_missing=True)
        return
    doc_ver = int(m.group(1))
    row("schema doc version matches", doc_ver == ver,
        "doc says %d, GI_DIAG_SCHEMA_VER is %s" % (doc_ver, ver))


# THE DIAG_FW_VERSION ROW IS RETIRED (stage (b) batch 2, 2026-11-23). From 2026-10-09 it
# compared main/gen_inhibit.c's DIAG_FW_VERSION with the schema doc's rev table. Schema 9
# retires the hand-kept revision (spec 10): the define is gone, the rev table is history,
# and 0x7F1 B1 and 0x7F3 B4-B5 are reserved and sent 0, which _decode_emitted() now
# checks in the frames the host build emitted. In its place, spec 12.3 item 3's other
# diag rows: the committed tables regenerated from the DBC byte for byte, and the DBC's
# DiagSchemaHash its own layout hash.

TABLE_ROW = "diag table regenerated from the DBC byte for byte"
HASH_ROW = "DBC's DiagSchemaHash is its layout hash"
# The prefix and file names the committed tables were generated with: the implementor's
# regenerate command (batch 2 message, 2026-11-23), "diag_table_gen.py <the DBC> --prefix
# gi_dbc --c-header firmware/main/gi_diag_table.h --c-source firmware/main/gi_diag_table.c
# --python tools/gi_diag_table.py", the file map's paths (reviewer, 2026-11-23).
TABLE_PREFIX = "gi_dbc"


# The engine monitor's own frames (engine-monitor SPEC M8.3; user, 2026-12-31, Q204) have a DBC, a schema doc and
# generated tables of their own. The same rows, on that set, judged with every image: the tables are in the tree, and
# "none of the engine monitor's code" keeps them out of an image without the module.
ENGMON_TABLE_ROW = "engine monitor's diag table regenerated from its DBC byte for byte"
ENGMON_HASH_ROW = "engine monitor's DBC: DiagSchemaHash is its layout hash"
ENGMON_DOC_ROW = "engine monitor's schema doc states its DBC's version and hash"
ENGMON_TABLE_PREFIX = "em_dbc"
ENGMON_DBC_REL = "gen-inhibit/engine-monitor/diag/vtrux-engmon-diag.dbc"
ENGMON_DOC_REL = "gen-inhibit/engine-monitor/diag/engmon_diag_schema.md"


def committed_tables(stem="gi_diag_table"):
    """{generated file name: the committed copy's path}, the file map's three."""
    return {stem + ".h": os.path.join(REPO, "main", stem + ".h"),
            stem + ".c": os.path.join(REPO, "main", stem + ".c"),
            stem + ".py": os.path.join(PROJECT, "tools", stem + ".py")}


def check_engmon_doc(doc_path, dbc_path):
    """The engine monitor's schema doc: the version of 0x7FA B0 and the last row of its version table, with the
    hash, are the DBC's own DiagSchemaVersion and DiagSchemaHash."""
    if not doc_path or not dbc_path or not os.path.exists(doc_path) or not os.path.exists(dbc_path):
        row(ENGMON_DOC_ROW, None, _no_ref("schema doc or DBC", doc_path), ref_missing=True)
        return
    doc, dbc = (open(p, encoding="utf-8").read() for p in (doc_path, dbc_path))
    ver, digest = re.search(r'^BA_ "DiagSchemaVersion" (\d+);', dbc, re.M), re.search(r'^BA_ "DiagSchemaHash" "(\w+)";', dbc, re.M)
    byte = re.search(r"em_schema_ver[^|]*\|[^|]*?\*\*(\d+)\*\*", doc)
    last = re.findall(r"^\| (\d+) \| [^|]*\|[^|\n]*`DiagSchemaHash` `(\w+)`", doc, re.M)
    want = (ver and ver.group(1), digest and digest.group(1))
    got = (byte and byte.group(1), last[-1] if last else None)
    ok = None not in want and got == (want[0], want)
    row(ENGMON_DOC_ROW, ok, "the DBC: version %s, hash %s; the doc: 0x7FA B0 %s, its last version %s" % (want + got))


def reference_file(repo, rel, folder):
    """`rel` as the repo's HEAD has it, written to `folder`; None when it has none (a tree from before it)."""
    r = subprocess.run(["git", "-C", repo, "show", "HEAD:" + rel], capture_output=True)
    if r.returncode:
        return None
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, os.path.basename(rel))
    with open(p, "wb") as fh:
        fh.write(r.stdout)
    return p


def check_engmon_diag(repo):
    """Spec 12.3 item 3 on the engine monitor's frames: check_diag_table() and check_engmon_doc() on its DBC and doc,
    from the repo's HEAD."""
    tmp = os.path.join(WORKTREE, "scratch", "build-checks", "engmon-ref-%d" % os.getpid())
    try:
        dbc, doc = reference_file(repo, ENGMON_DBC_REL, tmp), reference_file(repo, ENGMON_DOC_REL, tmp)
        check_diag_table(dbc, committed_tables("gi_engmon_diag_table"), rows_=(ENGMON_TABLE_ROW, ENGMON_HASH_ROW), prefix=ENGMON_TABLE_PREFIX,
                         stem="gi_engmon_diag_table")
        check_engmon_doc(doc, dbc)
    finally:
        shutil.rmtree(tmp, ignore_errors=False) if os.path.isdir(tmp) else None


def _diag_host():
    import importlib.util
    p = os.path.join(PROJECT, "test", "diag_host", "diag_host.py")
    spec = importlib.util.spec_from_file_location("gi_diag_host", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _first_diff(a, b):
    al, bl = a.splitlines(), b.splitlines()
    for k, (x, y) in enumerate(zip(al, bl)):
        if x != y:
            return "line %d: committed %r, regenerated %r" % (k + 1, x[:80], y[:80])
    return "lengths differ: committed %d lines, regenerated %d" % (len(al), len(bl))


def check_diag_table(dbc_path, committed=None, gen=None, rows_=None, prefix=TABLE_PREFIX, stem="gi_diag_table"):
    """Spec 12.3 item 3: the committed C and Python tables regenerated from the DBC byte
    for byte (shared/diag D3, D4), with the generator of the shared/diag tag gen-inhibit
    pins, and the DBC's DiagSchemaHash its own layout hash (D5). `committed` and `gen`
    are for the row's own test: {name: path} and a generator script."""
    committed = committed or committed_tables()
    table_row, hash_row = rows_ or (TABLE_ROW, HASH_ROW)
    if not dbc_path or not os.path.exists(dbc_path):
        for n in (table_row, hash_row):
            row(n, None, _no_ref("DBC", dbc_path), ref_missing=True)
        return
    # The hash row. gi_diag's core is shared/bench's decode.py, whose layout_hash the spec names.
    try:
        bench = os.path.join(PROJECT, "tools", "bench")
        if bench not in sys.path:
            sys.path.insert(0, bench)
        import gi_diag
        D = gi_diag.core()
        probs = D.check_identity(D.load(text=open(dbc_path, encoding="utf-8").read()))
        row(hash_row, not probs, "; ".join(probs) if probs else "%s: DiagSchemaHash = layout_hash"
            % os.path.basename(dbc_path))
    except Exception as e:      # noqa: BLE001 -- a reference this Python cannot read
        row(hash_row, None, "cannot read the DBC with gi_diag's core: %s" % e, ref_missing=True)
    # The table row.
    if gen is None:
        try:
            gen = os.path.join(_diag_host().diag_dir(), "tools", "diag_table_gen.py")
        except Exception as e:  # noqa: BLE001 -- DiagHostError, or the pin unreadable
            row(table_row, None, "no pinned shared/diag generator: %s" % e, ref_missing=True)
            return
    if not os.path.isfile(gen):
        row(table_row, None, "no generator at %s" % gen, ref_missing=True)
        return
    missing = [n for n, p in sorted(committed.items()) if not os.path.isfile(p)]
    if missing:
        row(table_row, False, "no committed %s" % ", ".join(missing))
        return
    tmp = os.path.join(WORKTREE, "scratch", "build-checks", "diag-table-%d" % os.getpid())
    bench = os.path.join(PROJECT, "tools", "bench")
    if bench not in sys.path:
        sys.path.insert(0, bench)
    import gi_paths
    gi_paths.remove_tree(tmp)
    os.makedirs(tmp)
    try:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        r = subprocess.run([sys.executable, "-B", gen, os.path.abspath(dbc_path), "--prefix", prefix,
                            "--c-header", stem + ".h", "--c-source", stem + ".c",
                            "--python", stem + ".py"], cwd=tmp, capture_output=True, text=True, env=env)
        if r.returncode != 0:
            err = (r.stderr or r.stdout).strip().splitlines()
            if any("cantools" in x for x in err):
                row(table_row, None, "the generator needs cantools: %s" % err[-1], ref_missing=True)
            else:
                row(table_row, False, "the generator refused the DBC (exit %d): %s"
                    % (r.returncode, err[-1] if err else ""))
            return
        diffs = []
        for n, p in sorted(committed.items()):
            want = open(os.path.join(tmp, n), "rb").read()
            got = open(p, "rb").read()
            if want != got:
                diffs.append("%s (%s)" % (n, _first_diff(got.decode("utf-8", "replace"),
                                                         want.decode("utf-8", "replace"))))
        row(table_row, not diffs, "differs: %s" % "; ".join(diffs) if diffs else
            "%s regenerated from %s with %s: identical"
            % (", ".join(sorted(committed)), os.path.basename(dbc_path), os.path.relpath(gen, WORKTREE)
               if gen.startswith(WORKTREE) else gen))
    finally:
        gi_paths.remove_tree(tmp)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bin")
    ap.add_argument("--ref-repo", default=WORKTREE,
                    help="the git worktree whose HEAD gives the diag DBC and schema doc (default this repo)")
    ap.add_argument("--records",
                    help="the folder of gen-inhibit's release records (default $REVERSE_IT_DIR/firmware/builds/gen-inhibit)")
    args = ap.parse_args()

    b = pick_bin(args.bin)

    # The build directory is the image's own parent, so every config row below is
    # about the image that was handed in rather than about whatever build/ holds.
    build_dir = (os.path.dirname(os.path.abspath(b)) if b is not None
                 else os.path.join(REPO, "build"))
    cfg, cfg_src = load_sdkconfig(build_dir)

    img_ver = None
    if b is not None:
        d = app_desc(b)
        if d:
            img_ver = d[0]

    # DOES THE CONFIG ON DISK DESCRIBE THIS IMAGE? The build directory records
    # what it produced, so the two can be compared instead of assumed.
    bd_ver = build_dir_version(build_dir)
    trusted = True
    why = ""
    if img_ver is None:
        trusted = False
        why = "no version could be read from the image"
    elif bd_ver is None:
        trusted = False
        why = "%s/project_description.json is missing, so the config cannot "\
              "be tied to this image" % os.path.relpath(build_dir, REPO)
    elif bd_ver != img_ver:
        trusted = False
        why = "the build directory holds %r but this image is %r" % (bd_ver, img_ver)

    print("sdkconfig from %s" % os.path.relpath(cfg_src, REPO))
    if b is not None:
        print("image      %s" % os.path.relpath(b, REPO))
    print("config applies to this image: %s%s"
          % ("yes" if trusted else "NO", "" if trusted else " -- " + why))

    check_config(cfg, trusted, why, board_of_image(b) if b is not None else None)

    if b is None:
        row("an image to check", False, "no build/wican-fw_obd_*.bin or wican-fw_pro_*.bin found")
    else:
        check_board(b, trusted)
        check_image(b)

    check_partitions(build_dir)
    dbc, doc = refs_from_git(os.path.abspath(args.ref_repo))
    check_diag(dbc)
    check_schema_doc(doc)
    check_diag_table(dbc)
    check_engmon_diag(args.ref_repo)
    check_module_sources()
    check_source(build_dir)
    check_one_transmit_owner(build_dir)
    check_lateness_has_a_detector()
    check_abort_reason_parity(dbc)
    check_private_abort_confined(build_dir)
    check_switches_classified(build_dir)
    if b is not None:
        check_no_instrument(b)
        check_not_rollback_rehearsal(b)
        check_no_restart_test(b)
        check_restart_guard_linked(b)
        check_hold_uri(b)
        check_no_engine_monitor(b)
        check_no_stock_features(b)
        check_prod_record(b, args.records)
    else:
        row("no measurement instrument in the image", None,
            "no image to inspect", ref_missing=True)
        row("no OTA fault injection in the image", None,
            "no image to inspect", ref_missing=True)
        row("no restart test feature in the image", None,
            "no image to inspect", ref_missing=True)
        for _f, n, _m in STOCK_IMAGE_MARKERS:
            row(n, None, "no image to inspect", ref_missing=True)
        for _f, n, _s, _p in STOCK_FEATURES:
            row(n, None, "no image to inspect", ref_missing=True)
        row(STATION_ROW, None, "no image to inspect", ref_missing=True)
        row(REALDASH_ROW, None, "no image to inspect", ref_missing=True)
        row(BUS_STATE_ROW, None, "no image to inspect", ref_missing=True)
        row(RESTART_GUARD_ROW, None, "no image to inspect", ref_missing=True)
        row(HOLD_URI_ROW, None, "no image to inspect", ref_missing=True)
        row(ENGMON_ROW, None, "no image to inspect", ref_missing=True)
        row("prod-build record present", None,
            "no image to inspect", ref_missing=True)
    check_test_only_refused(b)
    if b is not None:
        rf = write_project_rows(b)
        print("project rows for shared/tools R20: %s" % (rf or "not written (no image hash)"))

    print()
    bad = 0
    noref = 0
    for name, ok, detail, ref_missing in rows:
        if ok is None or ref_missing:
            mark = "NO REF"
            noref += 1
        elif ok:
            mark = "  ok  "
        else:
            mark = " FAIL "
            bad += 1
        print("[%s] %-32s %s" % (mark, name, detail))

    print()
    if bad:
        print("%d check(s) FAILED. This image must not be flashed to the truck "
              "until each is understood -- row 22 exists because every one of "
              "them is a way to brick a device with no EXTERNAL USB port and no "
              "factory reset: recovery is bootloader rollback, or taking "
              "the case off to reach the USB port inside "
              "(user, 2026-09-27)." % bad)
    else:
        print("every check with a reference passed")
    if noref:
        print("%d check(s) had NO REFERENCE and proved nothing. They are not "
              "passes." % noref)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
