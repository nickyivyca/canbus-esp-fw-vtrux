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
           built with before (man, man2, rt, rxq, txabort, abortwin, flt,
           autoarm, and the stock-feature images fmqtt ... fslcan). A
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

Before any command it refuses if shared_pins.json's "shared/twai_port" tag
and firmware/main/idf_component.yml's vtrux/twai_port version differ, or
either is missing (gen-inhibit reviewer, 2026-12-02).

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
TWAI_PIN = "shared/twai_port"
TWAI_DEP = "vtrux/twai_port"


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


def twai_pin_check():
    """The shared/twai_port pin in shared_pins.json and vtrux/twai_port's
    version in idf_component.yml must name the same tag (gen-inhibit
    reviewer, 2026-12-02): the firmware takes the manifest's, and the
    harness checks a checkout of shared/twai_port by the pin's commit and
    digest (R23). SystemExit, naming both, if they differ or either is
    missing."""
    pins = os.path.join(ROOT, PIN_FILE)
    manifest = os.path.join(ROOT, MANIFEST)
    try:
        with open(pins, encoding="utf-8") as f:
            pin = json.load(f)[TWAI_PIN]["tag"]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise SystemExit("vtrux_tools: no %r tag in %s (%s: %s)"
                         % (TWAI_PIN, pins, type(e).__name__, e))
    try:
        dep = _manifest_version(TWAI_DEP)
    except OSError as e:
        raise SystemExit("vtrux_tools: cannot read %s (%s)" % (manifest, e))
    if dep is None:
        raise SystemExit("vtrux_tools: no %s version in %s"
                         % (TWAI_DEP, manifest))
    if pin != dep:
        raise SystemExit(
            "vtrux_tools: the %r pin in %s is %r, and %s in %s is %r: "
            "move them together" % (TWAI_PIN, pins, pin, TWAI_DEP, manifest,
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
            "read-only and detached at the pin's tag, with:\n"
            '    git -C "%s" worktree add --detach ../shared-%s %s\n'
            '    chmod -R a-w "%s"'
            % (checkout, top, tag, tag, os.path.join(checkout, "shared")))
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
    twai_pin_check()
    sys.path.insert(0, tools_dir())
    from vtrux_build import cli
    return cli.main(argv)


if __name__ == "__main__":
    sys.exit(main())
