#!/usr/bin/env python3
"""Where the WiCAN's board component is, for the build checks: the stock partition table and
board.json come from it (shared/boards; gen-inhibit reviewer, 2026-10-27: one copy, the
board's, git being the reference copy). And BOARDS, what spec 2 and 12.3 item 3 say of each of
the two boards' images.

Each function takes a board, "wican_v3" (the WiCAN OBD, the default) or "wican_pro":

  pinned_tag()        the tag firmware/main/idf_component.yml pins vtrux/<board> at
  pinned_folder()     the pinned board: the "shared/boards/<board>" entry of
                      firmware/shared_pins.json, checked by gi_core_pin (the pinned shared/tools'
                      check_component, R23, and the manifest at the same tag), and the board's
                      folder in its checkout ../shared-<tag>/ beside the worktree root
  managed_folder(p)   the copy a build downloaded, <project>/managed_components/vtrux__<board>/
  read(folder)        board.json, and the path of its reference table
  core_pin()          ../../tools/bench/gi_core_pin.py, loaded by file (also for ../diag_host/)
  board_of(key, v)    the board whose BOARDS fact `key` is v, or None

Gen-inhibit tester, 2026-10-27 (port step 1a C). pinned_folder() through gi_core_pin since
the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 6: before it, it found the
checkout from the manifest's tag and checked only that the folder was there. Two boards since
2026-12-29 (the port to the WiCAN Pro, user, Q155 and Q166).
"""

import importlib.util
import json
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(os.path.dirname(os.path.dirname(HERE)), "firmware")   # the WiCAN tree (port step 0d)
MANIFEST = os.path.join("main", "idf_component.yml")
_VERSION = re.compile(r"""^\s+version:\s*['"]?([^'"\s#]+)['"]?\s*(?:#.*)?$""")

# Per board, what the build checks hold an image to:
#   what      spec 2's name for the board
#   target    ESP-IDF's name of its chip (spec 2; board.json's target)
#   chip_id   the chip in an app image's header (ESP-IDF's esp_chip_id_t)
#   machine   the ELF header's machine: 243 RISC-V, 94 Xtensa
#   token     the board in the image's name (spec 12.3 item 3, user, Q166)
#   slot      the bytes of one OTA slot (spec 2: 1740 K and 5048 K)
#   console   the sdkconfig option of the console spec 2 names
#   uart      the UART number where that console is a UART, else None
#   options   {option: wanted} that 12.3 item 3 asks of this board alone: the core options of
#             shared/boards B12, and PSRAM off
DEFAULT = "wican_v3"
BOARDS = {
    "wican_v3": {"what": "WiCAN OBD", "target": "esp32c3", "chip_id": 5, "machine": 243,
                 "token": "obd", "slot": 1740 * 1024,
                 "console": "ESP_CONSOLE_USB_SERIAL_JTAG", "uart": None, "options": {}},
    "wican_pro": {"what": "WiCAN Pro", "target": "esp32s3", "chip_id": 9, "machine": 94,
                  "token": "pro", "slot": 5048 * 1024,
                  "console": "ESP_CONSOLE_UART_DEFAULT", "uart": 0,
                  "options": {"FREERTOS_UNICORE": False, "ESP_WIFI_TASK_PINNED_TO_CORE_0": True,
                              "LWIP_TCPIP_TASK_AFFINITY_CPU0": True,
                              "FREERTOS_TIMER_TASK_AFFINITY_CPU0": True, "SPIRAM": False}},
}


class BoardRefError(ValueError):
    pass


def board_of(key, value):
    """The board whose BOARDS fact `key` is `value`, or None."""
    return next((b for b, f in sorted(BOARDS.items()) if f[key] == value), None)


def component(board=DEFAULT):
    """The board's component as the manifest names it, "vtrux/<board>"."""
    if board not in BOARDS:
        raise BoardRefError("no WiCAN board %r: one of %s" % (board, ", ".join(sorted(BOARDS))))
    return "vtrux/" + board


def pin_path(board=DEFAULT):
    """The board's entry in firmware/shared_pins.json."""
    return "shared/boards/" + component(board).split("/")[1]


def parse_pin(text, name=component()):
    """The version (for a git source, the tag) a manifest's text gives `name` (vtrux/wican_v3 by
    default; ../diag_host/ asks for vtrux/diag), or None."""
    dep = re.compile(r"^(\s+)%s:\s*(?:['\"]?([^'\"\s#]+)['\"]?)?\s*(?:#.*)?$" % re.escape(name))
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = dep.match(ln)
        if not m:
            continue
        if m.group(2):
            return m.group(2)                   # the inline form, "vtrux/wican_v3: <version>"
        indent = len(m.group(1))
        for sub in lines[i + 1:]:
            if not sub.strip() or sub.lstrip().startswith("#"):
                continue
            if len(sub) - len(sub.lstrip()) <= indent:
                break
            v = _VERSION.match(sub)
            if v:
                return v.group(1)
        return None
    return None


def pinned_tag(repo=REPO, board=DEFAULT):
    p = os.path.join(repo, MANIFEST)
    try:
        with open(p, encoding="utf-8") as f:
            tag = parse_pin(f.read(), component(board))
    except OSError as e:
        raise BoardRefError("%s cannot be read (%s)" % (p, e))
    if not tag:
        raise BoardRefError("%s does not pin %s" % (MANIFEST.replace(os.sep, "/"), component(board)))
    return tag


CORE_PIN = os.path.join(os.path.dirname(os.path.dirname(HERE)), "tools", "bench", "gi_core_pin.py")


def _core_pin_file():
    """CORE_PIN, or, in a copy of this folder under the worktree's scratch/ (the mutant
    runners'), which has no tools/bench/, the worktree's own gen-inhibit/tools/bench/."""
    if os.path.isfile(CORE_PIN):
        return CORE_PIN
    import subprocess
    r = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if r.returncode != 0:
        raise BoardRefError("no %s, and %s is in no git worktree" % (CORE_PIN, HERE))
    return os.path.join(r.stdout.strip(), "gen-inhibit", "tools", "bench", "gi_core_pin.py")


_LOAD_LOCK = threading.RLock()     # core_pin(): one load at a time (tools/test_load_race.py)


def core_pin():
    """gi_core_pin: the one already imported, else loaded by file from tools/bench/. It
    goes into sys.modules only once it has run, under _LOAD_LOCK, so no thread gets it
    half loaded (tools/test_load_race.py)."""
    with _LOAD_LOCK:
        mod = sys.modules.get("gi_core_pin")
        if mod is None:
            spec = importlib.util.spec_from_file_location("gi_core_pin", _core_pin_file())
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            mod = sys.modules.setdefault("gi_core_pin", mod)
    return mod


def pinned_folder(repo=REPO, board=DEFAULT):
    """(tag, the board's folder in ../shared-<tag>/), once gi_core_pin has checked the
    "shared/boards/<board>" pin of the worktree holding repo. Raises BoardRefError with
    gi_core_pin's reason if it refuses."""
    path = pin_path(board)
    CP = core_pin()
    try:
        c = CP.check(repo, path)
    except CP.Refused as e:
        raise BoardRefError("the pinned board %s cannot be used: %s" % (path, e))
    return c["tag"], c["folder"]


def managed_folder(project, board=DEFAULT):
    return os.path.join(project, "managed_components", component(board).replace("/", "__"))


def read(folder):
    """(board.json as an object, the absolute path of its reference table)."""
    p = os.path.join(folder, "board.json")
    try:
        with open(p, encoding="utf-8") as f:
            board = json.load(f)
    except (OSError, ValueError) as e:
        raise BoardRefError("%s cannot be read (%s)" % (p, e))
    rel = board.get("partition_table") if isinstance(board, dict) else None
    if not isinstance(rel, str) or not rel:
        raise BoardRefError("%s names no partition_table" % p)
    return board, os.path.normpath(os.path.join(folder, rel))
