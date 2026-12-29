#!/usr/bin/env python3
"""Print the folder of the stock WiCAN component, vtrux/wican, at the version
gen-inhibit pins, for the shim's include path (shared/wican W3, port step 1a).

gen_inhibit.c, compiled here as shipped, includes the stock header
comm_server.h, which is the component's now, and since port step 1b the shim
compiles vtrux/can_port and vtrux/twai_port as shipped, from beside it, on
twai_port's TWAI driver fake (shared/twai_port/test/), and since stage (b)
batch 2 vtrux/diag's packer and build id (shared/diag/). The shim compiles
against the pinned checkout ../shared-<tag>/ beside the worktree root, so it
tests the headers the firmware builds with. The Makefile takes all of them
from beside the folder printed here (WICANDIR/..).

THE CHECKS (the gen-inhibit reviewer's batch of 2026-12-03, group (b) item
6). Each component the shim compiles from the checkout is checked by
gi_core_pin.check(start, component): its firmware/shared_pins.json entry,
checked by the pinned shared/tools' check_component() (R23), and the
manifest firmware/main/idf_component.yml naming the paired dependency at the
pin's tag. CHECKED lists them: shared/wican (the stock code), shared/twai_port
(the port and its fake) and shared/diag (the packer). shared/can_port and
shared/state_copy (the status page's copy) are checked too where gi_core_pin
takes them (its COMPONENTS); where it does not, their shared_pins.json entries
are checked by vtrux_tools.py's PAIRED tag check only.
All of them must be in one checkout, since the Makefile takes them from
beside shared/wican; so all their pins must name one tag. No path is built
here: each folder is the one gi_core_pin checked.

gi_core_pin is gen-inhibit/tools/bench/gi_core_pin.py of this file's git
worktree, loaded by file under a name of its own (CORE_NAME), so a module
another tool put in sys.modules as "gi_core_pin" is never taken for it.
The load holds a lock of its own and puts the module in sys.modules only
once it has run, so two threads never get it half loaded (the gen-inhibit
reviewer's batch of 2026-12-04, as the harness's loaders since its
load-race merge; test_wican_ref.py races it with
gen-inhibit/tools/test_load_race.py).

Prints the folder and exits 0, or names the refusal on stderr and exits 2.
The Makefile's WICANDIR overrides it, e.g. in a copy of the project folder
outside the worktree, or on a machine whose checkout is elsewhere.

pinned_tag(), MANIFEST and WORKTREE stay for the tools that read the tag the
manifest gives (run_spec_shim.py, baseline_host_run.sh and others).
"""

import importlib.util
import os
import re
import sys
import threading

sys.dont_write_bytecode = True      # gi_core_pin is loaded by file below

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))            # gen-inhibit/
WORKTREE = os.path.dirname(PROJECT)
MANIFEST = os.path.join(PROJECT, "firmware", "main", "idf_component.yml")
NAME = "vtrux/wican"
CORE_PIN = ("gen-inhibit", "tools", "bench", "gi_core_pin.py")   # in the worktree
CORE_NAME = "_wican_ref_gi_core_pin"    # not "gi_core_pin": see the docstring
STOCK = "shared/wican"
CHECKED = (STOCK, "shared/twai_port", "shared/diag")
LATER = ("shared/can_port", "shared/state_copy")    # checked where gi_core_pin takes them
# Files the shim's Makefile compiles or includes, by component: a short
# reason, not a check (the pin check covers every tracked file).
NEEDS = {"shared/wican": ("comm_server.h",),
         "shared/can_port": (os.path.join("include", "can.h"),),
         "shared/twai_port": ("twai_port.c", os.path.join("test", "twai_fake.c")),
         "shared/diag": ("diag_pack.c",),
         "shared/state_copy": ("state_copy.c", os.path.join("include", "state_copy.h"))}

_LOAD_LOCK = threading.RLock()     # core_pin(): one load at a time (test_load_race.py)

_VERSION = re.compile(r"""^\s+version:\s*['"]?([^'"\s#]+)['"]?\s*(?:#.*)?$""")


class WicanRefError(Exception):
    """A pin is refused, or the components are not in one checkout. str() is
    the reason."""


def pinned_tag(text, name=NAME):
    """The version a manifest's text gives a component (vtrux/wican unless
    named), or None."""
    dep = re.compile(r"^(\s+)%s:\s*(?:#.*)?$" % re.escape(name))
    lines = text.splitlines()
    for i, ln in enumerate(lines):
        m = dep.match(ln)
        if not m:
            continue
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


def _worktree(start):
    d = os.path.abspath(start)
    while True:
        if os.path.exists(os.path.join(d, ".git")):
            return d
        up = os.path.dirname(d)
        if up == d:
            return None
        d = up


def core_pin():
    """gi_core_pin, loaded by file from this file's git worktree as
    CORE_NAME. It goes into sys.modules only once it has run, under
    _LOAD_LOCK, so no thread gets it half loaded, and a load that raises
    leaves nothing there (gen-inhibit/tools/test_load_race.py)."""
    with _LOAD_LOCK:
        mod = sys.modules.get(CORE_NAME)
        if mod is not None:
            return mod
        wt = _worktree(HERE)
        if wt is None:
            raise WicanRefError("%s is in no git worktree, so the pinned checkout "
                                "cannot be found" % HERE)
        path = os.path.join(wt, *CORE_PIN)
        if not os.path.isfile(path):
            raise WicanRefError("the worktree %s has no %s, which checks the pins"
                                % (wt, "/".join(CORE_PIN)))
        spec = importlib.util.spec_from_file_location(CORE_NAME, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return sys.modules.setdefault(CORE_NAME, mod)


def components(gcp):
    """CHECKED, and those of LATER that gi_core_pin takes."""
    return CHECKED + tuple(c for c in LATER if c in getattr(gcp, "COMPONENTS", ()))


def checked(start=None):
    """{component: folder}, each folder checked by gi_core_pin.check(start,
    component), for components(). WicanRefError at the first refusal, or if
    they are not all in one checkout's shared/ folder."""
    gcp = core_pin()
    start = start or HERE
    folders = {}
    for comp in components(gcp):
        try:
            folders[comp] = gcp.check(start, comp)["folder"]
        except gcp.Refused as e:
            raise WicanRefError("the %s pin is refused (gi_core_pin): %s" % (comp, e))
    shared = os.path.dirname(folders[STOCK])
    for comp, folder in folders.items():
        want = os.path.join(shared, *comp.split("/")[1:])
        if os.path.normcase(os.path.realpath(folder)) != os.path.normcase(os.path.realpath(want)):
            raise WicanRefError("the %s pin's folder is %s, not %s beside %s: the shim "
                                "takes every component from one checkout, so their pins "
                                "must name one tag" % (comp, folder, want, STOCK))
    for comp in NEEDS:
        for f in NEEDS[comp]:
            p = os.path.join(shared, *comp.split("/")[1:] + [f])
            if not os.path.isfile(p):
                raise WicanRefError("the checked checkout has no %s, which the shim "
                                    "compiles" % p)
    return folders


def folder(start=None):
    """The checked shared/wican folder (checked())."""
    return checked(start)[STOCK]


def main():
    try:
        f = folder()
    except WicanRefError as e:
        print("wican_ref: %s\nor pass WICANDIR=<folder> to make" % e, file=sys.stderr)
        return 2
    print(f.replace("\\", "/"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
