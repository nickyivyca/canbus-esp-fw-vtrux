"""Starts the shared build tooling (shared/tools) at the version this project
pins, from its read-only checkout ../shared-<tag>/ beside this worktree's
root (shared/tools SPEC R23).

    py -3.14 -B gen-inhibit/vtrux_tools.py check-env
    py -3.14 -B gen-inhibit/vtrux_tools.py release [--check-only] [--jobs N]
    py -3.14 -B gen-inhibit/vtrux_tools.py build <variant> [--jobs N]
    py -3.14 -B gen-inhibit/vtrux_tools.py image <file.bin>...
    py -3.14 -B gen-inhibit/vtrux_tools.py digest <folder>...

Every build runs from a PowerShell exported for gen-inhibit's ESP-IDF,
v5.4.2 since port step 1d, with IDF_TOOLS_PATH set before the export
(local-paths.md), in this repo's root.

check-env  the IDF environment check (shared/tools R32): IDF_PATH set and
           not empty, IDF_TOOLS_PATH set, not empty and with no spaces
           around it, the IDF's Python environment and ROM ELF folder
           inside IDF_TOOLS_PATH. release and build run it
           themselves. gen-inhibit's bench and dev builds are still idf.py
           / ninja builds (firmware/README.md), so run check-env in the
           same shell before each of them (R32).
release    a release build (that spec's section 3), with REVERSE_IT_DIR
           set; throttled, from an Idle shell, as `release --jobs 1`
           (AGENTS.md "Builds during wall-clock tests").
build      a dev build of one variant (R31), in firmware/build/<variant>.
           The variants are firmware/vtrux_build.json's (port stage (b),
           2026-11-28): the bench images, each with the -D options it was
           built with before (man, man2, rt, rxq, txabort, abortwin,
           errtime, flt, autoarm, autopassive, errtimeap, forceinh, and the
           stock-feature images
           fmqtt ... fstation), and the WiCAN Pro's, pro_* (pro_engmon*
           with the engine monitor module, *_uni* with one core). Build one board at a time: both share
           managed_components/ (firmware/README.md). A
           variant not listed is refused, naming the list. wican_prod is
           the release build, not a variant.

The project is gen-inhibit/firmware/, the IDF build root beside this script,
which holds shared_pins.json and CMakeLists.txt; release and build are given
it as --project unless the command line names one.

It reads only the tag from firmware/shared_pins.json's "shared/tools"
entry, so that a missing checkout is named before any shared code runs.
Every check of the pin (the checkout's location, digest, commit and tag;
R23, R16) is the pinned tooling's own, in its vtrux_build/pin.py. Since the
pin moved to 2026.12.02.2 (2026-12-02) that check is R23's, through git: the
digest from git's objects, every tracked file's bytes and mode on disk, and
no other file but those the checkout's .gitignore files list.

A checkout made since that pin is not made read-only (AGENTS.md, from
methodology 567fe9e9): the R23 check finds any change, so the refusal for a
missing one prints only the worktree command.

Before any command it refuses if a shared_pins.json entry and the
firmware/main/idf_component.yml dependency it pairs with (PAIRED) name
different tags, or either is missing: "shared/twai_port" and vtrux/twai_port
(gen-inhibit reviewer, 2026-12-02); "shared/boards/wican_v3" and
vtrux/wican_v3, "shared/wican" and vtrux/wican, "shared/diag" and vtrux/diag
(the tester's pin checks, port step 4 item 6; gen-inhibit reviewer,
2026-12-03); "shared/can_port" and vtrux/can_port (the gen-inhibit
reviewer's batch of 2026-12-03, group (b) item 6: gi_host_run.sh ships
shared/can_port to the host run, so it is pinned and checked like the
others); "shared/web_ota" and vtrux/web_ota (the web server's move into
vtrux/web_ota, tag 2026.12.04.5: the tester's web_ota host tests read that
pin; gen-inhibit reviewer, 2026-12-04); "shared/boards/wican_pro" and
vtrux/wican_pro, "shared/state_copy" and vtrux/state_copy (the port to the
WiCAN Pro, 2026-12-29).

Not named vtrux_build.py: as the script's own folder is first on sys.path,
that name would shadow the tooling's vtrux_build package.
"""

import json
import os
import subprocess
import sys

# No bytecode in the checkout. The R23 check passes a __pycache__ there only
# because the checkout's .gitignore lists it; this keeps it out anyway.
sys.dont_write_bytecode = True

# The project, gen-inhibit/firmware/: the IDF build root, which holds
# shared_pins.json. The pinned checkout is beside the git worktree's root, not
# this folder.
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "firmware")
PIN_FILE = "shared_pins.json"
COMPONENT = "shared/tools"


def _tag():
    path = os.path.join(ROOT, PIN_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            tag = json.load(f)[COMPONENT]["tag"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SystemExit("vtrux_tools: no %r tag in %s (%s: %s)"
                         % (COMPONENT, path, type(e).__name__, e))
    if not isinstance(tag, str) or not tag:
        raise SystemExit("vtrux_tools: the %r pin in %s names no tag"
                         % (COMPONENT, path))
    return tag


MANIFEST = os.path.join("main", "idf_component.yml")
# Each shared_pins.json entry for a component the firmware also takes from
# the manifest, with that dependency: shared/twai_port (gen-inhibit reviewer,
# 2026-12-02), and the board, the stock code and diag, for the tester's pin
# checks (port step 4 item 6; gen-inhibit reviewer, 2026-12-03), and
# shared/can_port, which gi_host_run.sh ships to the host run (the
# reviewer's batch of 2026-12-03, group (b) item 6), and shared/web_ota,
# whose pin the tester's web_ota host tests read (the move into
# vtrux/web_ota, tag 2026.12.04.5; gen-inhibit reviewer, 2026-12-04), and the
# WiCAN Pro's board and shared/state_copy, which the shim compiles (the port to
# the Pro, 2026-12-29).
PAIRED = (("shared/twai_port", "vtrux/twai_port"),
          ("shared/can_port", "vtrux/can_port"),
          ("shared/boards/wican_v3", "vtrux/wican_v3"),
          ("shared/boards/wican_pro", "vtrux/wican_pro"),
          ("shared/wican", "vtrux/wican"),
          ("shared/diag", "vtrux/diag"),
          ("shared/web_ota", "vtrux/web_ota"),
          ("shared/state_copy", "vtrux/state_copy"))


def _manifest_version(dep):
    """The version: of dep in firmware/main/idf_component.yml, or None. A
    line reader for the manifest's one layout (a dependency's name on its
    own line, its keys indented below it), not a YAML parser."""
    path = os.path.join(ROOT, MANIFEST)
    with open(path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    for i, line in enumerate(lines):
        if line.strip() != dep + ":":
            continue
        indent = len(line) - len(line.lstrip())
        for sub in lines[i + 1:]:
            s = sub.strip()
            if not s or s.startswith("#"):
                continue
            if len(sub) - len(sub.lstrip()) <= indent:
                break
            if s.startswith("version:"):
                return s[len("version:"):].strip().strip("\"'")
        return None
    return None


def paired_pin_check():
    """Each PAIRED pin in shared_pins.json and its dependency's version in
    idf_component.yml must name the same tag (gen-inhibit reviewer,
    2026-12-02 and 2026-12-03): the firmware takes the manifest's, and the
    harness checks a checkout of the component by the pin's commit and
    digest (R23). SystemExit at the first pair that differs or has either
    side missing, naming both sides."""
    pins = os.path.join(ROOT, PIN_FILE)
    manifest = os.path.join(ROOT, MANIFEST)
    try:
        with open(pins, encoding="utf-8") as f:
            entries = json.load(f)
    except (OSError, ValueError) as e:
        raise SystemExit("vtrux_tools: cannot read %s (%s: %s)"
                         % (pins, type(e).__name__, e))
    for name, depname in PAIRED:
        try:
            pin = entries[name]["tag"]
        except (KeyError, TypeError) as e:
            raise SystemExit("vtrux_tools: no %r tag in %s (%s: %s)"
                             % (name, pins, type(e).__name__, e))
        try:
            dep = _manifest_version(depname)
        except OSError as e:
            raise SystemExit("vtrux_tools: cannot read %s (%s)"
                             % (manifest, e))
        if dep is None:
            raise SystemExit("vtrux_tools: no %s version in %s"
                             % (depname, manifest))
        if pin != dep:
            raise SystemExit(
                "vtrux_tools: the %r pin in %s is %r, and %s in %s is %r: "
                "move them together" % (name, pins, pin, depname, manifest,
                                        dep))


def tools_dir():
    """shared/tools in the pinned checkout. SystemExit, naming the command
    that creates it, if it is missing."""
    tag = _tag()
    r = subprocess.run(["git", "-C", ROOT, "rev-parse", "--show-toplevel"],
                       capture_output=True, text=True)
    top = r.stdout.strip()
    if r.returncode != 0 or not top:
        raise SystemExit("vtrux_tools: %s is not in a git worktree" % ROOT)
    checkout = os.path.normpath(os.path.join(top, os.pardir, "shared-" + tag))
    tools = os.path.join(checkout, "shared", "tools")
    if not os.path.isdir(os.path.join(tools, "vtrux_build")):
        raise SystemExit(
            "vtrux_tools: the pinned checkout %s is missing. Create it, "
            "detached at the pin's tag, with:\n"
            '    git -C "%s" worktree add --detach ../shared-%s %s'
            % (checkout, top, tag, tag))
    return tools


def _with_project(argv):
    """argv, with --project ROOT added to a release or build that names
    none: the tooling's own default is the current folder, which is the repo
    root. argparse takes an abbreviation (--proj) as the option, so one
    counts."""
    if argv[:1] not in (["release"], ["build"]):
        return argv
    for a in argv[1:]:
        opt = a.split("=", 1)[0]
        if len(opt) >= 3 and "--project".startswith(opt):
            return argv
    return argv + ["--project", ROOT]


def main(argv=None):
    argv = _with_project(sys.argv[1:] if argv is None else list(argv))
    _tag()
    paired_pin_check()
    sys.path.insert(0, tools_dir())
    from vtrux_build import cli
    return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main())
