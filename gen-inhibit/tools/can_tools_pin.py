#!/usr/bin/env python3
"""canbench, the CAN adapter package, at the one can-tools commit gen-inhibit
pins: a thin wrapper over the pinned shared/tools' vtrux_pins.cantools
(shared/tools SPEC R35).

Gen-inhibit implementor, 2026-10-30; onto vtrux_pins 2026-12-04 (the
gen-inhibit reviewer's batch of 2026-12-03, group (b) item 3). canbench comes
from the can-tools clone named by CAN_TOOLS_DIR, and each project pins the
can-tools commit it uses and moves that pin itself (AGENTS.md, "can-tools:
the CAN adapter package"; user, 2026-10-30). The pin is R35's "can-tools"
entry of can_tools_pin.json, {"repo", "commit"} with the full commit, and it
is the implementor's (reviewer, 2026-10-30 and 2026-11-11). Its callers are
vehicle_runner.py's --interface auto and explicit Linux opens, and the
tester's Kvaser opener in the bench harness (bench/kvaser_bus.py).

    python3.13 -B gen-inhibit/tools/can_tools_pin.py install   # once per worktree
    python3.13 -B gen-inhibit/tools/can_tools_pin.py check     # writes nothing
    python3.13 -B gen-inhibit/tools/can_tools_pin.py where     # prints the folder

The rules are R35's and the code is the pinned shared/tools', not a copy:
vtrux_pins.cantools writes the pinned commit's canbench/ from the clone's git
blobs into <worktree>/scratch/can-tools/<commit>/ (the worktree that holds
the pins file), checks every file's blob hash against the pinned tree (none
missing, changed or added), loads it by file with nothing on sys.path, and
refuses a canbench imported from anywhere else. Install never replaces a
folder that is already there. Its docstring has the four checks.

HOW VTRUX_PINS IS REACHED (tools()). The pin file
gen-inhibit/firmware/shared_pins.json's "shared/tools" entry is checked by
bench/gi_core_pin.py's check(component="shared/tools"): shared/tools R23, run
by the pinned commit's own pin.py, the check gi_core_pin.use_tools() makes
for the harness. Then vtrux_pins is loaded by file from the checked folder,
as the package "vtrux_pins", and sys.path stays as it was (vehicle_runner.py
puts nothing on it; test_vehicle_runner_root.py checks that). A vtrux_pins
imported earlier from any other folder is refused. One loaded from the
checked folder, by this file or by use_tools(), is kept. gi_core_pin is
bench/gi_core_pin.py of this file's git worktree, loaded by file under a
name of its own (CORE_NAME), for two reasons:
  - the tester's mutant copies of this file sit in scratch/ with no bench/
    beside them (test_error_frame_sites.py);
  - a stand-in "gi_core_pin" a test puts in sys.modules, for a refused
    shared/bench, must not stand in for the shared/tools check
    (test_kvaser_bus.py's guard cases).

LOADS FROM SEVERAL THREADS (2026-12-04; found by the tester when two witness
threads loaded the core pin at once and one got it half loaded). A module
this file loads by file goes into sys.modules only once it has run, so no
other thread, and no other copy of this file, sees it half loaded. Two copies
that load it at once may each run it; the first one published is kept. In
one copy, one lock, _LOAD_LOCK, is held across core_pin(), tools() and each
call into vtrux_pins.cantools, so the module runs once. The lock also covers
vtrux_pins.cantools.use(), which puts canbench in sys.modules before it runs
it: two threads that call use() here take turns.

Every refusal, of the shared/tools check or of R35's checks, is a
CanToolsPinError. A refusal for a missing install also names this file's
install command. test_can_tools_pin.py tests it against stand-in clones.
"""
import importlib
import importlib.util
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
PINS_FILE = os.path.join(HERE, "can_tools_pin.json")   # the tests move it
CORE_PIN = ("gen-inhibit", "tools", "bench", "gi_core_pin.py")  # in the worktree
CORE_NAME = "_can_tools_pin_gi_core_pin"    # not "gi_core_pin": see core_pin()
TOOLS = "shared/tools"
PACKAGE = "vtrux_pins"
KEY = "can-tools"
ENV = "CAN_TOOLS_DIR"
# Held across every load and every call into vtrux_pins.cantools (the
# docstring's "Loads from several threads"); re-entrant, since tools() calls
# core_pin().
_LOAD_LOCK = threading.RLock()


class CanToolsPinError(RuntimeError):
    pass


def _worktree(start, exists=os.path.exists):
    d = os.path.abspath(start)
    while True:
        if exists(os.path.join(d, ".git")):
            return d
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def core_pin():
    """gi_core_pin, loaded by file from this file's git worktree as CORE_NAME
    (kept there, so a fresh load of this file reuses its checks). It goes
    there only once it has run."""
    with _LOAD_LOCK:
        mod = sys.modules.get(CORE_NAME)
        if mod is not None:
            return mod
        wt = _worktree(HERE)
        if wt is None:
            raise CanToolsPinError("%s is in no git worktree, so the pinned "
                                   "shared/tools cannot be found" % HERE)
        path = os.path.join(wt, *CORE_PIN)
        if not os.path.isfile(path):
            raise CanToolsPinError("the worktree %s has no %s, which checks the "
                                   "pinned shared/tools" % (wt, "/".join(CORE_PIN)))
        spec = importlib.util.spec_from_file_location(CORE_NAME, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return sys.modules.setdefault(CORE_NAME, mod)


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def tools():
    """vtrux_pins.cantools from the pinned shared/tools, checked (R23) and
    loaded by file, with sys.path unchanged. The package goes into sys.modules
    only once it has run; its __init__.py imports nothing of its own."""
    with _LOAD_LOCK:
        gcp = core_pin()
        try:
            folder = gcp.check(start=HERE, component=TOOLS)["folder"]
        except gcp.Refused as e:
            raise CanToolsPinError("the pinned shared/tools is refused "
                                   "(gi_core_pin): %s" % e)
        have = sys.modules.get(PACKAGE)
        if have is None:
            pkg = os.path.join(folder, PACKAGE)
            spec = importlib.util.spec_from_file_location(
                PACKAGE, os.path.join(pkg, "__init__.py"),
                submodule_search_locations=[pkg])
            if spec is None or not os.path.isfile(os.path.join(pkg, "cantools.py")):
                raise CanToolsPinError("the pinned shared/tools %s has no "
                                       "%s/cantools.py (R35)" % (folder, PACKAGE))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # Another loader (another copy of this file, or gi_core_pin's
            # use_tools()) may have published one meanwhile: checked below.
            have = sys.modules.setdefault(PACKAGE, mod)
        f = getattr(have, "__file__", None)
        got = os.path.dirname(os.path.dirname(os.path.abspath(f))) if f else None
        if got is None or not _same(got, folder):
            raise CanToolsPinError("shared/tools' package %s is already imported "
                                   "from %s, not from the pinned %s"
                                   % (PACKAGE, got or "(no file)", folder))
        return importlib.import_module(PACKAGE + ".cantools")


def install_command():
    return "%s -B %s install" % (sys.executable, os.path.abspath(__file__))


def _call(fn, *args, **kw):
    """fn of vtrux_pins.cantools, under _LOAD_LOCK; its PinsError becomes a
    CanToolsPinError."""
    with _LOAD_LOCK:
        ct = tools()
        try:
            return getattr(ct, fn)(*args, **kw)
        except ct.PinsError as e:
            msg = str(e)
            try:
                d = ct.folder(PINS_FILE)
            except ct.PinsError:
                d = None
            if d is not None and not os.path.isdir(os.path.join(d, "canbench")):
                msg += "; in gen-inhibit: %s" % install_command()
            raise CanToolsPinError(msg)


def pin(path=None):
    """The pins file's can-tools entry: {repo, commit}, the commit in full."""
    return _call("pin", path or PINS_FILE)


def clone(environ=None):
    """The can-tools clone, from CAN_TOOLS_DIR. No default."""
    return _call("clone", environ)


def folder(p=None):
    """The pinned commit's folder: <worktree>/scratch/can-tools/<commit>."""
    return _call("folder", PINS_FILE, p)


def tree(c, p):
    """{path under canbench/: blob hash} at the pinned commit, in clone c."""
    return _call("tree", c, p)


def verify(d, p=None, c=None):
    """R35's file check on the folder d. Returns d."""
    return _call("verify", d, p or pin(), c or clone(), PINS_FILE)


def check(environ=None):
    """The clone, the commit and the folder checked. Returns the folder."""
    return _call("check", PINS_FILE, environ)


def use(environ=None):
    """All the checks; canbench loaded by file from the folder. Returns the
    module."""
    return _call("use", PINS_FILE, environ)


def install(environ=None):
    """Write the pinned commit's canbench/ if it is not there, then check it.
    Returns (folder, written now)."""
    return _call("install", PINS_FILE, environ)


def main(argv):
    if argv not in (["install"], ["check"], ["where"]):
        print("usage: can_tools_pin.py install | check | where", file=sys.stderr)
        return 2
    try:
        p = pin()
        if argv == ["install"]:
            d, now = install()
            print("can-tools %s canbench/ %s at %s" % (
                p["commit"], "written and checked" if now
                else "already there, checked", d))
        elif argv == ["where"]:
            print(folder(p))
        else:
            d = check()
            print("can-tools %s canbench/ checked at %s" % (p["commit"], d))
    except CanToolsPinError as e:
        print("can_tools_pin: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
