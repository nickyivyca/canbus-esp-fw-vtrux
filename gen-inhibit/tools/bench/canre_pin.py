#!/usr/bin/env python3
"""canre, the CAN analysis library, at the one commit the harness pins: a thin
front end over the pinned shared/tools' vtrux_pins.canre (shared/tools SPEC R35).

Gen-inhibit tester, 2026-10-26 (the canre-pin step); onto vtrux_pins 2026-12-04
(the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 3). canre comes
from the public repo at the commit of the "canre" entry of pins.json beside this
file ({repo, version, commit}, the commit in full). vtrux_pins reads that one
key and ignores the rest of the file. The captures still come from SeaDrive
through REVERSE_IT_DIR.

    python3.13 -B gen-inhibit/tools/bench/canre_pin.py install   # once per worktree
    python3.13 -B gen-inhibit/tools/bench/canre_pin.py check     # writes nothing
    python3.13 -B gen-inhibit/tools/bench/canre_pin.py where     # prints the folder
    python3.13 -B gen-inhibit/tools/bench/canre_pin.py stage DEST [--at COMMIT]
    install and where also take --pins FILE (another pins file in this worktree)

THE RULES ARE R35'S, AND THE CODE IS THE PINNED SHARED/TOOLS', NOT A COPY.
vtrux_pins.canre has the four checks in its docstring. In short: pip installs
the pinned commit with no dependencies into <worktree>/scratch/canre/<commit>/
(the worktree that holds the pins file), or the folder is $CANRE_DIR when that
is set. The folder must hold one canre dist-info of the pinned version whose
direct_url.json names the pinned repo and commit, every file must match its
RECORD, and `import canre` must load that folder. A canre imported earlier from
anywhere else is refused. install never replaces a folder that is already there.

ONE CHANGE FROM THE SELF-CONTAINED canre_pin.py. Outside a git worktree only
CANRE_DIR names the folder, and install is refused there (R35; user,
2026-11-26). Until 2026-12-04 a copy with no git used the project folder two
levels up. So the copiers install canre in the worktree, ship its folder, and set
CANRE_DIR in the copy: gi_host_run.sh and baseline_host_run.sh ship it to
<copy>/canre/<commit>/, the copy being the run's own in the worktree's
scratch/gen-inhibit-host/ (2026-12-17; ~/gi_host and ~/gi_baseline_<commit> until then).

HOW VTRUX_PINS IS REACHED (tools()).
  - In a git worktree: the "shared/tools" entry of
    gen-inhibit/firmware/shared_pins.json is checked by gi_core_pin.check
    (shared/tools R23, run by the pinned commit's own pin.py). Then vtrux_pins
    is loaded by file from the checked folder, as the package "vtrux_pins", and
    sys.path stays as it was. gi_core_pin is bench/gi_core_pin.py of this
    file's git worktree, loaded by file under a name of its own (CORE_NAME), as
    can_tools_pin.py does: a mutant copy of this file in scratch/ has no
    gi_core_pin beside it.
  - In a copy with no git (a gi_host_run.sh or baseline_host_run.sh run copy): only the staged
    copy vtrux_pins/ beside this file, and only if its record vtrux_pins.json
    beside it lists every file in it with that file's sha256: none missing,
    changed or added (__pycache__ aside). The copiers stage both with `stage`:
    from the checked folder, or with --at COMMIT from git's objects at the
    shared/tools pin of that commit's shared_pins.json, once the pin's tag is
    checked to mark the pin's commit. gi_paths.py stages the shared scratch
    helper the same way (--stage-scratch).
  A vtrux_pins imported earlier from any other folder is refused.

Every refusal is a CanrePinError. A refusal for a missing install in a worktree
also names this file's install command. test_canre_pin.py tests this module
with stand-in installs and a stand-in pip, so it needs no network.
"""
import hashlib
import importlib
import importlib.util
import json
import os
import subprocess
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
PINS_FILE = os.path.join(HERE, "pins.json")
# Held across core_pin(), _load(), tools() and each call into vtrux_pins.canre,
# whose use() changes sys.path; re-entrant, since tools() calls both loads. A
# module this file loads by file goes into sys.modules only once it has run.
# So no thread gets one half loaded (test_load_race.py, 2026-12-04).
_LOAD_LOCK = threading.RLock()
CORE_PIN = ("gen-inhibit", "tools", "bench", "gi_core_pin.py")  # in the worktree
CORE_NAME = "_canre_pin_gi_core_pin"    # not "gi_core_pin": see the docstring
TOOLS = "shared/tools"
PACKAGE = "vtrux_pins"
STAGED = PACKAGE                        # the staged package, beside this file
RECORD = "vtrux_pins.json"              # its record, beside it
PIN_REL = "gen-inhibit/firmware/shared_pins.json"
ENV = "CANRE_DIR"
IN_WORKTREE = None      # None: found from this file's folder; the tests set True or False


class CanrePinError(RuntimeError):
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


def home(start=None, exists=os.path.exists):
    """Where a test's scratch/ goes: the git worktree holding start (default this
    file), else the project folder two above this file's folder (a copy with no
    git). test_build_longarm.py uses it. It is not canre's folder: see folder()."""
    wt = _worktree(start or HERE, exists)
    if wt is not None:
        return wt
    return os.path.normpath(os.path.join(os.path.abspath(start or HERE), "..", ".."))


def in_worktree():
    """True if this file is in a git worktree (a .git upwards from it)."""
    if IN_WORKTREE is not None:
        return bool(IN_WORKTREE)
    return _worktree(HERE) is not None


def core_pin():
    """gi_core_pin, loaded by file from this file's git worktree as CORE_NAME. It
    goes there only once it has run (_LOAD_LOCK)."""
    with _LOAD_LOCK:
        mod = sys.modules.get(CORE_NAME)
        if mod is not None:
            return mod
        wt = _worktree(HERE)
        if wt is None:
            raise CanrePinError("%s is in no git worktree, so the pinned shared/tools "
                                "cannot be found" % HERE)
        path = os.path.join(wt, *CORE_PIN)
        if not os.path.isfile(path):
            raise CanrePinError("the worktree %s has no %s, which checks the pinned "
                                "shared/tools" % (wt, "/".join(CORE_PIN)))
        spec = importlib.util.spec_from_file_location(CORE_NAME, path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return sys.modules.setdefault(CORE_NAME, mod)


def _same(a, b):
    return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))


def _checked_tools():
    """gi_core_pin's check of the shared/tools pin: {tag, commit, folder, ...}."""
    gcp = core_pin()
    try:
        return gcp.check(start=HERE, component=TOOLS)
    except gcp.Refused as e:
        raise CanrePinError("the pinned shared/tools is refused (gi_core_pin): %s" % e)


def _sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _files(pkg):
    """{path under pkg, with /: full path} of every file, __pycache__ aside."""
    out = {}
    for dp, dns, fns in os.walk(pkg):
        dns[:] = sorted(x for x in dns if x != "__pycache__")
        for f in fns:
            full = os.path.join(dp, f)
            out[os.path.relpath(full, pkg).replace(os.sep, "/")] = full
    return out


def _staged():
    """The folder holding the staged vtrux_pins (this file's), once every file in
    it matches its record."""
    rec_path, pkg = os.path.join(HERE, RECORD), os.path.join(HERE, STAGED)
    try:
        with open(rec_path, encoding="utf-8") as fh:
            rec = json.load(fh)
        want = rec["sha256"]
        if not (isinstance(want, dict) and "canre.py" in want and all(
                isinstance(k, str) and isinstance(v, str) and len(v) == 64
                and not v.strip("0123456789abcdef") for k, v in want.items())):
            raise ValueError("its sha256 is not {file: 64 lower-case hex digits} with canre.py")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CanrePinError("%s is in no git worktree, so shared/tools' %s is taken only from the "
                            "staged %s/ with its record %s, and the record is missing or not valid "
                            "(%s: %s). The copier stages both (canre_pin.py stage)"
                            % (HERE, PACKAGE, STAGED, RECORD, type(e).__name__, e))
    have = _files(pkg) if os.path.isdir(pkg) else {}
    missing = sorted(set(want) - set(have))
    added = sorted(set(have) - set(want))
    changed = sorted(f for f in set(want) & set(have) if _sha256(have[f]) != want[f])
    if missing or added or changed:
        raise CanrePinError("the staged %s does not match its record %s (shared/tools %s at %s): "
                            "missing %s, changed %s, not in the record %s"
                            % (pkg, RECORD, rec.get("tag"), rec.get("commit"), missing, changed, added))
    return HERE


def _load(folder, what):
    """vtrux_pins.canre from folder/vtrux_pins, loaded by file as the package
    vtrux_pins; one already imported must come from folder. The package goes into
    sys.modules only once it has run (_LOAD_LOCK); its __init__.py imports
    nothing of its own."""
    with _LOAD_LOCK:
        have = sys.modules.get(PACKAGE)
        if have is None:
            pkg = os.path.join(folder, PACKAGE)
            if not os.path.isfile(os.path.join(pkg, "canre.py")):
                raise CanrePinError("the %s %s has no %s/canre.py (R35)" % (what, folder, PACKAGE))
            spec = importlib.util.spec_from_file_location(
                PACKAGE, os.path.join(pkg, "__init__.py"), submodule_search_locations=[pkg])
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            # Another loader (can_tools_pin.py, or gi_core_pin's use_tools()) may
            # have published one meanwhile: checked below.
            have = sys.modules.setdefault(PACKAGE, mod)
        f = getattr(have, "__file__", None)
        got = os.path.dirname(os.path.dirname(os.path.abspath(f))) if f else None
        if got is None or not _same(got, folder):
            raise CanrePinError("shared/tools' package %s is already imported from %s, not from "
                                "the %s %s" % (PACKAGE, got or "(no file)", what, folder))
        return importlib.import_module(PACKAGE + ".canre")


def tools():
    """vtrux_pins.canre: from the checked shared/tools in a worktree, else from
    the staged copy beside this file. sys.path is not changed."""
    with _LOAD_LOCK:
        if in_worktree():
            return _load(_checked_tools()["folder"], "pinned shared/tools")
        return _load(_staged(), "staged copy")


def install_command():
    return "%s -B %s install" % (sys.executable, os.path.abspath(__file__))


def _call(fn, *args, **kw):
    """fn of vtrux_pins.canre, under _LOAD_LOCK; its PinsError becomes a
    CanrePinError."""
    with _LOAD_LOCK:
        cr = tools()
        try:
            return getattr(cr, fn)(*args, **kw)
        except cr.PinsError as e:
            msg = str(e)
            if in_worktree() and "is not installed at" in msg:
                msg += "; in gen-inhibit: %s" % install_command()
            raise CanrePinError(msg)


def pin(path=None):
    """The pins file's canre entry: {repo, version, commit}, the commit in full."""
    return _call("pin", path or PINS_FILE)


def folder(p=None, pins=None, environ=None):
    """The checked folder: $CANRE_DIR when it is set, else
    <worktree>/scratch/canre/<commit>."""
    return _call("folder", pins or PINS_FILE, p, environ)


def verify(d, p=None, pins=None):
    """R35's checks 1 to 3 on the folder d. Returns its dist-info folder."""
    return _call("verify", d, p or pin(pins), pins or PINS_FILE)


def check(pins=None, environ=None):
    """Checks 1 to 3 on the pin's folder. Returns the folder."""
    return _call("check", pins or PINS_FILE, environ)


def use(d=None, environ=None):
    """All four checks; the folder goes first on sys.path. Returns it. d, when
    given, is taken as CANRE_DIR."""
    if d is not None:
        environ = dict(os.environ if environ is None else environ, **{ENV: d})
    return _call("use", PINS_FILE, environ)


def install(pins=None):
    """Install the pinned commit into the worktree if it is not there, then check
    it. Returns (folder, installed now)."""
    return _call("install", pins or PINS_FILE)


def _git(repo, *args):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True)
    if r.returncode != 0:
        raise CanrePinError("git %s: %s" % (" ".join(args), r.stderr.decode("utf-8", "replace").strip()))
    return r.stdout


def stage(dest, commit=None):
    """Stage shared/tools' vtrux_pins for a copy with no git: dest/vtrux_pins/,
    then its record dest/vtrux_pins.json {component, tag, commit, sha256}.
    Without commit, from the folder gi_core_pin checks; with commit, from git's
    objects at the shared/tools pin that commit's shared_pins.json gives, once
    the pin's tag is checked to mark the pin's commit. dest/vtrux_pins must not
    exist. Returns the record."""
    wt = _worktree(HERE)
    if wt is None:
        raise CanrePinError("nothing staged: %s is in no git worktree" % HERE)
    if commit is None:
        c = _checked_tools()
        tag, pin_commit = c["tag"], c["commit"]
        data = {}
        for rel, full in _files(os.path.join(c["folder"], PACKAGE)).items():
            if not rel.endswith(".pyc"):
                with open(full, "rb") as fh:
                    data[rel] = fh.read()
    else:
        try:
            p = json.loads(_git(wt, "show", "%s:%s" % (commit, PIN_REL)).decode("utf-8"))[TOOLS]
            tag, pin_commit = p["tag"], p["commit"]
        except (CanrePinError, ValueError, KeyError, TypeError) as e:
            raise CanrePinError("nothing staged: %s at %s has no %s pin (%s: %s)"
                                % (PIN_REL, commit, TOOLS, type(e).__name__, e))
        tagged = _git(wt, "rev-parse", "--verify", "refs/tags/%s^{commit}" % tag).decode().strip()
        if tagged != pin_commit:
            raise CanrePinError("nothing staged: the tag %s marks %s, and %s at %s says %s"
                                % (tag, tagged, PIN_REL, commit, pin_commit))
        top = "%s/%s" % (TOOLS, PACKAGE)
        names = _git(wt, "ls-tree", "-r", "--name-only", pin_commit, top + "/").decode("utf-8").splitlines()
        data = {n[len(top) + 1:]: _git(wt, "show", "%s:%s" % (pin_commit, n)) for n in names}
    if "canre.py" not in data:
        raise CanrePinError("nothing staged: shared/tools %s (%s) has no %s/canre.py" % (tag, pin_commit, PACKAGE))
    pkg = os.path.join(dest, STAGED)
    if os.path.lexists(pkg):
        raise CanrePinError("nothing staged: %s is there already" % pkg)
    for rel, b in sorted(data.items()):
        out = os.path.join(pkg, *rel.split("/"))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        with open(out, "wb") as fh:
            fh.write(b)
    rec = {"component": TOOLS, "tag": tag, "commit": pin_commit,
           "sha256": {rel: hashlib.sha256(b).hexdigest() for rel, b in data.items()}}
    with open(os.path.join(dest, RECORD), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
        fh.write("\n")
    return rec


USAGE = ("usage: canre_pin.py install [--pins FILE] | check | where [--pins FILE] | "
         "stage DEST [--at COMMIT]")


def main(argv):
    cmd, rest = (argv[0], argv[1:]) if argv else (None, [])
    pins = None
    if cmd in ("install", "where") and len(rest) == 2 and rest[0] == "--pins":
        pins = os.path.abspath(rest[1])
    elif cmd == "stage" and (len(rest) == 1 or (len(rest) == 3 and rest[1] == "--at")):
        pass
    elif cmd not in ("install", "check", "where") or rest:
        print(USAGE, file=sys.stderr)
        return 2
    try:
        if cmd == "stage":
            r = stage(rest[0], rest[2] if len(rest) == 3 else None)
            print("staged %s %s (%s) %s/, %d files, in %s"
                  % (r["component"], r["tag"], r["commit"][:12], PACKAGE, len(r["sha256"]), rest[0]))
            return 0
        p = pin(pins)
        if cmd == "install":
            d, now = install(pins)
            print("canre %s %s at %s" % (p["commit"], "installed and checked" if now
                                         else "already installed, checked", d))
        elif cmd == "where":
            print(folder(p, pins))
        else:
            d = check()
            print("canre %s checked at %s" % (p["commit"], d))
    except CanrePinError as e:
        print("canre_pin: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
