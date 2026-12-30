#!/usr/bin/env python3
"""gen-inhibit's shared/bench (the core), from the checkout of the tag the project pins.

Port plan goal 20 item 8, port step 4 item 1 (the gen-inhibit reviewer's batch of
2026-11-25): gen-inhibit takes shared/bench only as a pinned tag, from its sibling
checkout ../shared-<tag>/ beside the git worktree's root, and no longer from PYTHONPATH.
The pin is the "shared/bench" entry of the IDF project's pin file, beside the build
tooling's own entry:

    gen-inhibit/firmware/shared_pins.json
    {"shared/tools": {...},                  the build tooling's (vtrux_tools.py)
     "shared/bench": {"tag": "2026.11.23.5",
                      "commit": "<40 hex: the commit the tag marks>",
                      "digest": "<64 hex: R7 of shared/bench at it>"}}

The tester owns the "shared/bench" entry. It moves only on a batch from the reviewer,
since moving it is also the decision to re-test (goal 12).

    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py where
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py entry <tag>
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py module <module> [args...]

check   runs the checks below and prints the pin; exit 0 passes, 2 refused.
where   prints the checked shared/bench folder.
entry   prints the entry the checkout ../shared-<tag>/ would give, for a pin move; it
        writes nothing.
module  runs a core module as `python -m <module> [args...]` would, after the checks,
        with the checked shared/bench first on sys.path: the chain runner is
        `module vtrux_bench.run run --suite ... --settings ...`, the bench lock
        `module vtrux_bench.bench_lock status`. Only vtrux_bench modules are taken.

THE CHECKS (check(), use_bench()). They are shared/tools R23's, run by the pinned
commit's own shared/tools code: vtrux_build/pin.py and vtrux_build/digest.py are read
from git's objects at the pin's commit (`git show`), never from the disk, and run with
the component "shared/bench". Nothing of them is copied here. In order:
  1. the pin file has the entry: a tag that is not a commit id (7 to 40 hex digits) and
     can name a folder, the 40-hex commit and the 64-hex digest;
  2. the checkout ../shared-<tag>/ beside the worktree's root exists (if not, the
     refusal prints the commands that create it, read-only);
  3. its HEAD is the pin's commit, and the tag there marks that commit;
  4. the pin's digest is R7 over shared/bench at that commit, from git's objects
     (pin.git_digest);
  5. every file git tracks under shared/bench at that commit is on disk with its bytes
     and git's mode, and none is missing (pin.tracked_differences; a read-only file
     passes);
  6. no other file is under shared/bench, beyond those the checkout's committed
     .gitignore files list, and nothing is staged there (pin.untracked_files).
use_bench() then puts the checked shared/bench first on sys.path. A vtrux_bench
imported earlier is kept only if it was imported from that folder; else it is refused.

The worktree root is git's (`git rev-parse --show-toplevel` from this file's folder),
so a copy of this file in a scratch folder inside the worktree finds the same pin and
checkout.

SHARED/TWAI_PORT'S PROBE ANALYSIS (the gen-inhibit reviewer's batch of 2026-12-02, items
1 and 4). The same pin file's "shared/twai_port" entry ({"tag", "commit", "digest"}, the
implementor's, written at its re-pin with a check that it equals main/idf_component.yml's
vtrux/twai_port version) is checked by the same six checks, with the component
"shared/twai_port" (check(component=...), entry(tag, component=...)). use_probe_analysis()
then puts the checked shared/twai_port/probe_analysis/ first on sys.path, for the probe
drivers' analysis (txabort_analysis, unacked_judge, unacked_analysis). One of those
modules imported earlier from anywhere else is refused.

    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/twai_port
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py entry <tag> shared/twai_port

SHARED/TOOLS FOR THE HARNESS (the gen-inhibit reviewer's batch of 2026-12-03, group (b)
item 4). The pin file's "shared/tools" entry (the implementor's; vtrux_tools.py starts the
build tooling from it) is checked by the same six checks, with the component
"shared/tools". use_tools() then puts the checked shared/tools/ first on sys.path, so the
harness imports the pinned tooling's packages (vtrux_pins.images, the X2's image pin, R36)
and no copy. A vtrux_build, vtrux_pins or vtrux_checks imported earlier from anywhere else
is refused.

    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/tools

EVERY OTHER PIN THROUGH THE PINNED SHARED/TOOLS (the gen-inhibit reviewer's batch of
2026-12-03, group (b) item 6). Only "shared/tools" is checked by the six checks above with
its own commit's pin.py. Every other component's pin is checked by the pinned shared/tools'
own vtrux_build/pin.py check_component(), read from git at the "shared/tools" pin's commit
(as above, never from the disk), after "shared/tools" itself has passed. check_component()
is R23's last sentence: the same checks, for any pinned component. In order:
  1. the component's entry is well formed (read_pin) and its checkout exists (the
     refusal prints the commands that create it);
  2. the "shared/tools" pin passes the six checks;
  3. check_component(gen-inhibit/firmware, component) passes;
  4. if the component is one the firmware also takes from main/idf_component.yml
     (PAIRED: shared/twai_port, shared/can_port, shared/boards/wican_v3,
     shared/boards/wican_pro, shared/wican, shared/diag, shared/web_ota and
     shared/state_copy),
     the manifest names that dependency at the pin's tag. The firmware builds from the
     manifest's version and the harness checks the pin's checkout, so the two must be
     one tag. vtrux_tools.py makes the same check before a build.
The components are shared/bench, shared/twai_port, shared/tools and, for the build checks
and the host builds (board_ref.py, ../../test/diag_host/diag_host.py, the shim's
wican_ref.py, gi_host_run.sh), the board, the stock code, diag and, from its pin entry on
gen-inhibit/main 06fb3c7c (2026-12-04), the stock CAN code shared/can_port; and, for the
OTA host tests (../../test/wican_ota_host/, ../../test/wican_upload_host/, through
run_ota_host.pinned_web_ota()), shared/web_ota, the web server, OTA upload and health gate
moved out of shared/wican (shared/web_ota SPEC N1-N10, 2026-12-04). From 2026-12-29, the
port to the WiCAN Pro, they are also shared/boards/wican_pro, that board, and
shared/state_copy, which the shim's host builds compile (spec 11). Until
firmware/shared_pins.json has a component's entry, its check is refused for that:

    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/boards/wican_v3
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/wican
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/diag
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/can_port
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/web_ota
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/boards/wican_pro
    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/state_copy

SHARED/MODELS FOR THE HARNESS (the gen-inhibit reviewer's batch of 2026-12-28, item 2a;
file map "Modeler", user 2026-12-28). The models of what gen-inhibit works with (the GENE
MCU, the VCM) are shared code in shared/models/, taken at the pin file's "shared/models"
entry, the tester's. It is checked as every other pin is, through the pinned shared/tools'
check_component(); the firmware does not take it, so it pairs with no manifest dependency.
use_models() then puts the checked shared/models/python/ first on sys.path, so the harness
imports the package vtrux_models (and through it vtrux_models.gene, vtrux_models.vcm) from
the pinned checkout and no copy. A vtrux_models imported earlier from anywhere else is
refused.

    python3.13 -B gen-inhibit/tools/bench/gi_core_pin.py check shared/models
"""
import json
import os
import re
import runpy
import subprocess
import sys
import threading
import types

sys.dont_write_bytecode = True
_LOAD_LOCK = threading.RLock()  # checker(): one build at a time in this copy (its docstring)

HERE = os.path.dirname(os.path.abspath(__file__))
COMPONENT = "shared/bench"
TOOLS = "shared/tools"
# The components this file checks, and for those the firmware also takes from the
# manifest, the dependency each pairs with (item 6; vtrux_tools.py's PAIRED).
PAIRED = {"shared/twai_port": "vtrux/twai_port", "shared/can_port": "vtrux/can_port",
          "shared/boards/wican_v3": "vtrux/wican_v3", "shared/boards/wican_pro": "vtrux/wican_pro",
          "shared/wican": "vtrux/wican", "shared/diag": "vtrux/diag",
          "shared/web_ota": "vtrux/web_ota", "shared/state_copy": "vtrux/state_copy"}
MODELS = "shared/models"
COMPONENTS = (COMPONENT, "shared/twai_port", TOOLS, "shared/can_port", "shared/boards/wican_v3",
              "shared/boards/wican_pro", "shared/wican", "shared/diag", "shared/web_ota",
              "shared/state_copy", MODELS)
MODELS_DIR = "python"                            # under shared/models: the package's folder
MODELS_PACKAGE = "vtrux_models"
MANIFEST_REL = os.path.join("gen-inhibit", "firmware", "main", "idf_component.yml")
PROBE_DIR = "probe_analysis"                     # under shared/twai_port
PROBE_MODULES = ("txabort_analysis", "unacked_judge", "unacked_analysis")
TOOLS_PACKAGES = ("vtrux_build", "vtrux_pins", "vtrux_checks")   # shared/tools' packages
PIN_REL = os.path.join("gen-inhibit", "firmware", "shared_pins.json")
CHECKER = ("digest", "pin")         # shared/tools/vtrux_build/<name>.py, from git
CHECKER_DIR = "shared/tools/vtrux_build"
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_LOOKS_LIKE_COMMIT = re.compile(r"^[0-9a-fA-F]{7,40}$")
_SHOWN = 20
START = HERE        # where the worktree root is looked for; the tests move it
_DONE = {}          # bench folder of a passed check, per (pin file, tag, commit, digest)


class Refused(Exception):
    """The pin is missing or wrong, or the checkout is not the pinned commit's. str() is
    the reason."""


def _git(root, *args):
    r = subprocess.run(["git", "-C", root] + list(args), capture_output=True)
    return r.returncode, r.stdout, r.stderr.decode("utf-8", "replace").strip()


def worktree_root(start=None):
    rc, out, err = _git(start or START, "rev-parse", "--show-toplevel")
    top = out.decode("utf-8", "replace").strip()
    if rc != 0 or not top:
        raise Refused("%s is not in a git worktree, so the pinned checkout ../shared-<tag>/ "
                      "cannot be found (%s)" % (start or START, err))
    return os.path.normpath(top)


def pin_file(start=None):
    return os.path.join(worktree_root(start), PIN_REL)


def read_pin(path, component=COMPONENT):
    """The component's entry ("shared/bench" by default) of the pin file at path, {"tag",
    "commit", "digest"}. Refused if the file or the entry is missing or malformed, or the
    tag is a commit id."""
    if component not in COMPONENTS:
        raise Refused("%r is not a component this file checks (%s)" % (component, ", ".join(COMPONENTS)))
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except OSError as e:
        raise Refused("no pin file: %s (%s)" % (path, e))
    except ValueError as e:
        raise Refused("%s is not valid JSON: %s" % (path, e))
    pin = data.get(component) if isinstance(data, dict) else None
    if not isinstance(pin, dict):
        raise Refused("%s has no %r entry, so %s is not pinned (port plan goal 20 item 8)"
                      % (path, component, component))
    tag, commit, digest = pin.get("tag"), pin.get("commit"), pin.get("digest")
    if not isinstance(tag, str) or not tag.strip():
        raise Refused("the %r pin in %s names no tag; it is pinned at a tag, not a commit"
                      % (component, path))
    if _LOOKS_LIKE_COMMIT.match(tag):
        raise Refused("the %r pin in %s names %r as its tag, which is a commit id; it is "
                      "pinned at a tag, not a commit" % (component, path, tag))
    if tag != tag.strip() or "/" in tag or "\\" in tag:
        raise Refused("the %r pin in %s names the tag %r, which cannot be a checkout "
                      "folder's name (../shared-<tag>/)" % (component, path, tag))
    if not isinstance(commit, str) or not _COMMIT.match(commit):
        raise Refused("the %r pin in %s must give the tag's commit as 40 lower-case hex "
                      "digits, not %r" % (component, path, commit))
    if not isinstance(digest, str) or not _DIGEST.match(digest):
        raise Refused("the %r pin in %s must give the R7 digest as 64 lower-case hex "
                      "digits, not %r" % (component, path, digest))
    return {"tag": tag, "commit": commit, "digest": digest}


def create_commands(top, tag):
    checkout = os.path.normpath(os.path.join(top, os.pardir, "shared-" + tag))
    return ('    git -C "%s" worktree add --detach ../shared-%s %s\n'
            '    chmod -R a-w "%s"' % (top, tag, tag, os.path.join(checkout, "shared")))


def checkout_of(tag, start=None, component=COMPONENT):
    """(checkout, worktree root) for tag. Refused, naming the commands that create it, if
    the checkout is missing (no component folder in it)."""
    top = worktree_root(start)
    checkout = os.path.normpath(os.path.join(top, os.pardir, "shared-" + tag))
    if not os.path.isdir(os.path.join(checkout, *component.split("/"))):
        raise Refused("the pinned checkout %s is missing. Create it, read-only and detached "
                      "at the pin's tag, with:\n%s" % (checkout, create_commands(top, tag)))
    return checkout, top


def _head_and_tag(checkout, tag):
    """(HEAD, the commit tag marks) in checkout; None for one git cannot give."""
    rc, out, _ = _git(checkout, "rev-parse", "--verify", "HEAD")
    head = out.decode().strip() if rc == 0 else None
    rc, out, _ = _git(checkout, "rev-parse", "--verify", "--quiet", "refs/tags/%s^{commit}" % tag)
    tagged = out.decode().strip() if rc == 0 else None
    return head or None, tagged or None


def checker(checkout, commit):
    """shared/tools' vtrux_build pin and digest modules as they are at commit, read from
    git's objects in checkout and run as a private package; returns the pin module.

    LOADS FROM SEVERAL THREADS (test_load_race.py, 2026-12-04). The package is built
    under a name of this call's own (pin.py imports digest relatively, so the package
    and digest are in sys.modules while they run). The pin module is published as
    <name>.pin only once both have run and pass the check below, so no thread, and no
    other copy of this file, gets it half run. One copy builds once, under _LOAD_LOCK;
    two copies may each build, and the first one published is kept."""
    name = "gi_core_pin_vtrux_build_" + commit[:12]
    with _LOAD_LOCK:
        have = sys.modules.get(name + ".pin")
        if have is not None:
            return have
        build = "%s_b%x_%x" % (name, id(_LOAD_LOCK), threading.get_ident())
        pkg = types.ModuleType(build)
        pkg.__path__ = []
        pkg.__package__ = build
        mods = {}
        for sub in CHECKER:
            path = "%s/%s.py" % (CHECKER_DIR, sub)
            rc, src, err = _git(checkout, "show", "%s:%s" % (commit, path))
            if rc != 0:
                raise Refused("the pin's commit %s has no %s, so it cannot be checked by its own "
                              "shared/tools R23 code (%s)" % (commit, path, err))
            mod = types.ModuleType(build + "." + sub)
            mod.__package__ = build
            mod.__file__ = "<git %s:%s>" % (commit[:12], path)
            mods[sub] = (mod, src, path)
        sys.modules[build] = pkg
        try:
            for sub in CHECKER:
                mod, src, path = mods[sub]
                sys.modules[mod.__name__] = mod
                exec(compile(src, mod.__file__, "exec"), mod.__dict__)
                setattr(pkg, sub, mod)
            pin = mods["pin"][0]
            for fn in ("git_digest", "tracked_differences", "untracked_files"):
                if not callable(getattr(pin, fn, None)):
                    raise Refused("shared/tools' vtrux_build/pin.py at %s has no %s(): the pin's "
                                  "commit is older than shared/tools R23's git check (2026.11.17.3)"
                                  % (commit, fn))
        except Exception:
            for sub in CHECKER:
                sys.modules.pop(build + "." + sub, None)
            sys.modules.pop(build, None)
            raise
        return sys.modules.setdefault(name + ".pin", pin)


def _listed(items):
    shown = "\n".join("    " + s for s in items[:_SHOWN])
    if len(items) > _SHOWN:
        shown += "\n    ... and %d more" % (len(items) - _SHOWN)
    return shown


def manifest_version(path, dep):
    """The version: main/idf_component.yml at path gives dep, or None: a line reader for
    the manifest's layout (the dependency's name on its own line, its keys indented below
    it, or "name: version" inline), not a YAML parser. Refused if the file cannot be read."""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as e:
        raise Refused("cannot read the manifest %s (%s)" % (path, e))
    head = re.compile(r"^(\s+)%s:\s*(?:['\"]?([^'\"\s#]+)['\"]?)?\s*(?:#.*)?$" % re.escape(dep))
    for i, line in enumerate(lines):
        m = head.match(line)
        if not m:
            continue
        if m.group(2):
            return m.group(2)
        for sub in lines[i + 1:]:
            s = sub.strip()
            if not s or s.startswith("#"):
                continue
            if len(sub) - len(sub.lstrip()) <= len(m.group(1)):
                break
            v = re.match(r"""^version:\s*['"]?([^'"\s#]+)['"]?\s*(?:#.*)?$""", s)
            if v:
                return v.group(1)
        return None
    return None


def _check_by_tools(start, component, path, pin):
    """Steps 2 to 4 of "EVERY OTHER PIN" in the module docstring; the checked folder."""
    tools = check(start, TOOLS)
    tools_checkout = os.path.dirname(os.path.dirname(tools["folder"]))
    P = checker(tools_checkout, tools["commit"])
    if not callable(getattr(P, "check_component", None)):
        raise Refused("shared/tools' vtrux_build/pin.py at %s has no check_component(), so the "
                      "%s pin cannot be checked by the pinned tooling" % (tools["commit"], component))
    try:
        got = P.check_component(os.path.dirname(path), component)
    except P.PinError as e:
        raise Refused(str(e))
    dep = PAIRED.get(component)
    if dep is not None:
        manifest = os.path.join(worktree_root(start), MANIFEST_REL)
        version = manifest_version(manifest, dep)
        if version != pin["tag"]:
            raise Refused("the %r pin names the tag %s, and %s gives %s %s; the firmware builds "
                          "from the manifest's version and the harness checks the pin's, so the "
                          "two must be one tag" % (component, pin["tag"], manifest, dep,
                                                   version if version else "no version"))
    return got["folder"]


def check(start=None, component=COMPONENT):
    """The checks in the module docstring, for component ("shared/bench" by default).
    Returns {"tag", "commit", "digest", "folder", "pin_file"}: the pin's, now checked, and
    the checked component folder."""
    path = pin_file(start)
    pin = read_pin(path, component)
    key = (path, component, pin["tag"], pin["commit"], pin["digest"])
    if key in _DONE:
        return dict(pin, folder=_DONE[key], pin_file=path)
    checkout, _ = checkout_of(pin["tag"], start, component)
    if component != TOOLS:
        folder = _check_by_tools(start, component, path, pin)
        _DONE[key] = folder
        return dict(pin, folder=folder, pin_file=path)
    head, tagged = _head_and_tag(checkout, pin["tag"])
    if head != pin["commit"]:
        raise Refused("the checkout %s is at %s, and the pin says %s"
                      % (checkout, head or "(unreadable)", pin["commit"]))
    if tagged is None:
        raise Refused("the pin names %r as its tag, and the checkout's repository has no tag "
                      "of that name; %s is pinned at a tag" % (pin["tag"], component))
    if tagged != pin["commit"]:
        raise Refused("the tag %s marks %s, and the pin says %s"
                      % (pin["tag"], tagged, pin["commit"]))
    P = checker(checkout, pin["commit"])
    try:
        digest = P.git_digest(checkout, pin["commit"], component)
        if digest != pin["digest"]:
            raise Refused("%s at %s has the digest %s in git, and the pin says %s"
                          % (component, pin["commit"], digest, pin["digest"]))
        folder = os.path.join(checkout, *component.split("/"))
        changed = P.tracked_differences(checkout, pin["commit"], component)
        if changed:
            raise Refused("%d file(s) git tracks under %s differ on disk from the pinned "
                          "commit %s:\n%s" % (len(changed), folder, pin["commit"], _listed(changed)))
        extra = P.untracked_files(checkout, pin["commit"], component)
        if extra:
            raise Refused("%s holds %d file(s) the pinned commit does not, beyond those its "
                          "committed .gitignore files list:\n%s"
                          % (folder, len(extra), _listed(extra)))
    except P.PinError as e:
        raise Refused(str(e))
    _DONE[key] = folder
    return dict(pin, folder=folder, pin_file=path)


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def use_bench(start=None):
    """The checked shared/bench folder, first on sys.path. Refused if the checks fail, or
    if a vtrux_bench imported earlier came from anywhere else."""
    folder = check(start)["folder"]
    vb = sys.modules.get("vtrux_bench")
    if vb is not None:
        f = getattr(vb, "__file__", None)
        got = os.path.dirname(os.path.dirname(os.path.abspath(f))) if f else None
        if got is None or not _same(got, folder):
            raise Refused("vtrux_bench is already imported from %s, not from the pinned %s"
                          % (got or "(no file)", folder))
    if not sys.path or not _same(sys.path[0], folder):
        sys.path[:] = [p for p in sys.path if not (p and _same(p, folder))]
        sys.path.insert(0, folder)
    return folder


def use_probe_analysis(start=None):
    """The checked shared/twai_port/probe_analysis/ folder, first on sys.path, for the probe
    drivers (wican_txabort_bench.py, unacked_bench.py). Refused if the "shared/twai_port"
    checks fail, if the folder is missing at the pinned tag, or if one of PROBE_MODULES
    was imported earlier from anywhere else."""
    folder = os.path.join(check(start, "shared/twai_port")["folder"], PROBE_DIR)
    if not os.path.isdir(folder):
        raise Refused("the pinned shared/twai_port has no %s/ (it is there from tag 2026.11.28.2)" % PROBE_DIR)
    for name in PROBE_MODULES:
        m = sys.modules.get(name)
        if m is None:
            continue
        f = getattr(m, "__file__", None)
        got = os.path.dirname(os.path.abspath(f)) if f else None
        if got is None or not _same(got, folder):
            raise Refused("%s is already imported from %s, not from the pinned %s"
                          % (name, got or "(no file)", folder))
    if not sys.path or not _same(sys.path[0], folder):
        sys.path[:] = [p for p in sys.path if not (p and _same(p, folder))]
        sys.path.insert(0, folder)
    return folder


def use_tools(start=None):
    """The checked shared/tools folder, first on sys.path, for the harness's use of the
    pinned tooling's packages (vtrux_pins: the X2's image pin, the gen-inhibit reviewer's
    batch of 2026-12-03, group (b) item 4). Refused if the "shared/tools" checks fail, or
    if one of TOOLS_PACKAGES was imported earlier from anywhere else."""
    folder = check(start, TOOLS)["folder"]
    for name in TOOLS_PACKAGES:
        m = sys.modules.get(name)
        if m is None:
            continue
        f = getattr(m, "__file__", None)
        got = os.path.dirname(os.path.dirname(os.path.abspath(f))) if f else None
        if got is None or not _same(got, folder):
            raise Refused("shared/tools' package %s is already imported from %s, not from the "
                          "pinned %s" % (name, got or "(no file)", folder))
    if not sys.path or not _same(sys.path[0], folder):
        sys.path[:] = [p for p in sys.path if not (p and _same(p, folder))]
        sys.path.insert(0, folder)
    return folder


def use_models(start=None):
    """The checked shared/models/python/ folder, first on sys.path, for the harness's use of
    the pinned models (vtrux_models; the gen-inhibit reviewer's batch of 2026-12-28, item
    2a). Refused if the "shared/models" checks fail, if the folder is missing at the pinned
    tag, or if vtrux_models was imported earlier from anywhere else."""
    folder = os.path.join(check(start, MODELS)["folder"], MODELS_DIR)
    if not os.path.isfile(os.path.join(folder, MODELS_PACKAGE, "__init__.py")):
        raise Refused("the pinned shared/models has no %s/%s/ package" % (MODELS_DIR, MODELS_PACKAGE))
    m = sys.modules.get(MODELS_PACKAGE)
    if m is not None:
        f = getattr(m, "__file__", None)
        got = os.path.dirname(os.path.dirname(os.path.abspath(f))) if f else None
        if got is None or not _same(got, folder):
            raise Refused("%s is already imported from %s, not from the pinned %s"
                          % (MODELS_PACKAGE, got or "(no file)", folder))
    if not sys.path or not _same(sys.path[0], folder):
        sys.path[:] = [p for p in sys.path if not (p and _same(p, folder))]
        sys.path.insert(0, folder)
    return folder


def entry(tag, start=None, component=COMPONENT):
    """The component's entry ("shared/bench" by default) the checkout ../shared-<tag>/
    gives: its HEAD, checked to be the tag's commit, and R7 of the component there from
    git's objects."""
    if component not in COMPONENTS:
        raise Refused("%r is not a component this file checks (%s)" % (component, ", ".join(COMPONENTS)))
    checkout, _ = checkout_of(tag, start, component)
    head, tagged = _head_and_tag(checkout, tag)
    if head is None or tagged != head:
        raise Refused("the checkout %s is at %s, and the tag %s marks %s"
                      % (checkout, head, tag, tagged))
    P = checker(checkout, head)
    try:
        digest = P.git_digest(checkout, head, component)
    except P.PinError as e:
        raise Refused(str(e))
    return {"tag": tag, "commit": head, "digest": digest}


def run_module(name, args):
    """Runs the core module name as `python -m name args` would, after use_bench()."""
    if name != "vtrux_bench" and not name.startswith("vtrux_bench."):
        raise Refused("only vtrux_bench modules are run here, not %r" % name)
    use_bench()
    sys.argv = [name] + list(args)
    runpy.run_module(name, run_name="__main__", alter_sys=True)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd = argv[0] if argv else None
    try:
        if cmd == "check" and len(argv) in (1, 2):
            comp = argv[1] if len(argv) == 2 else COMPONENT
            c = check(component=comp)
            print("%s %s %s digest %s: checked (%s)"
                  % (comp, c["tag"], c["commit"], c["digest"], c["folder"]))
            return 0
        if cmd == "where" and len(argv) == 1:
            print(use_bench())
            return 0
        if cmd == "entry" and len(argv) in (2, 3):
            comp = argv[2] if len(argv) == 3 else COMPONENT
            print(json.dumps({comp: entry(argv[1], component=comp)}, indent=2))
            return 0
        if cmd == "module" and len(argv) >= 2:
            run_module(argv[1], argv[2:])
            return 0
    except Refused as e:
        print("gi_core_pin: REFUSED: %s" % e, file=sys.stderr)
        return 2
    print("usage: gi_core_pin.py check [component] | where | entry <tag> [component] | "
          "module <vtrux_bench module> [args...]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
