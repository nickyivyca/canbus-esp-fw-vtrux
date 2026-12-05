#!/usr/bin/env python3
"""Where the WiCAN's board component is, for the build checks: the stock partition table and
board.json come from it (shared/boards wican_v3; gen-inhibit reviewer, 2026-10-27: one copy,
the board's, git being the reference copy).

  pinned_tag()        the tag firmware/main/idf_component.yml pins vtrux/wican_v3 at
  pinned_folder()     the pinned board: the "shared/boards/wican_v3" entry of
                      firmware/shared_pins.json, checked by gi_core_pin (the pinned shared/tools'
                      check_component, R23, and the manifest at the same tag), and the board's
                      folder in its checkout ../shared-<tag>/ beside the worktree root
  managed_folder(p)   the copy a build downloaded, <project>/managed_components/vtrux__wican_v3/
  read(folder)        board.json, and the path of its reference table
  core_pin()          ../../tools/bench/gi_core_pin.py, loaded by file (also for ../diag_host/)

Gen-inhibit tester, 2026-10-27 (port step 1a C). pinned_folder() through gi_core_pin since
the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 6: before it, it found the
checkout from the manifest's tag and checked only that the folder was there.
"""

import importlib.util
import json
import os
import re
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(os.path.dirname(os.path.dirname(HERE)), "firmware")   # the WiCAN tree (port step 0d)
NAME = "vtrux/wican_v3"
MANAGED = "vtrux__wican_v3"
PATH = "shared/boards/wican_v3"
MANIFEST = os.path.join("main", "idf_component.yml")
_DEP = re.compile(r"^(\s+)%s:\s*(?:['\"]?([^'\"\s#]+)['\"]?)?\s*(?:#.*)?$" % re.escape(NAME))
_VERSION = re.compile(r"""^\s+version:\s*['"]?([^'"\s#]+)['"]?\s*(?:#.*)?$""")


class BoardRefError(ValueError):
    pass


def parse_pin(text, name=NAME):
    """The version (for a git source, the tag) a manifest's text gives `name` (vtrux/wican_v3 by
    default; ../diag_host/ asks for vtrux/diag), or None."""
    dep = _DEP if name == NAME else re.compile(
        r"^(\s+)%s:\s*(?:['\"]?([^'\"\s#]+)['\"]?)?\s*(?:#.*)?$" % re.escape(name))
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


def pinned_tag(repo=REPO):
    p = os.path.join(repo, MANIFEST)
    try:
        with open(p, encoding="utf-8") as f:
            tag = parse_pin(f.read())
    except OSError as e:
        raise BoardRefError("%s cannot be read (%s)" % (p, e))
    if not tag:
        raise BoardRefError("%s does not pin %s" % (MANIFEST.replace(os.sep, "/"), NAME))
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


def pinned_folder(repo=REPO):
    """(tag, the board's folder in ../shared-<tag>/), once gi_core_pin has checked the
    "shared/boards/wican_v3" pin of the worktree holding repo. Raises BoardRefError with
    gi_core_pin's reason if it refuses."""
    CP = core_pin()
    try:
        c = CP.check(repo, PATH)
    except CP.Refused as e:
        raise BoardRefError("the pinned board %s cannot be used: %s" % (PATH, e))
    return c["tag"], c["folder"]


def managed_folder(project):
    return os.path.join(project, "managed_components", MANAGED)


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
