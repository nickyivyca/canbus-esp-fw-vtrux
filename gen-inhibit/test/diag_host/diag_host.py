#!/usr/bin/env python3
"""What a host build of gen-inhibit's core needs for its diag frames, since stage (b)
batch 2 (gen-inhibit/main db1bfeae): the frame table generated from the DBC,
firmware/main/gi_diag_table.c, and shared/diag's packer, diag_pack.c with its include
folder, from the checkout of firmware/shared_pins.json's "shared/diag" pin,
../shared-<tag>/ beside the worktree root, once gi_core_pin has checked it (shared/tools
R23, and firmware/main/idf_component.yml's vtrux/diag at the same tag; in a run copy
gi_host_run.sh or baseline_host_run.sh ships, see diag_dir()). With
--wrap, also misfit_wrap.c and the link flag that routes every diag_pack_message()
call through it, so the packer's misfit report reaches the test (spec 10, 12.3 item 2).

  diag_host.py args [--wrap] [--diag DIR]
                                 every argument a cc line adds, on one line (DIR: another
                                 shared/diag folder than the pinned one)
  diag_host.py dir               the pinned shared/diag folder
  diag_host.py core [DIR]        the core's sources in DIR (default firmware/main), on one
                                 line, each as DIR/<file>

CORE_C and CORE_H are the one list of the core's files, since the intercept-layer split
gave each layer its own (cc27655b, 2026-12-28). Every host build and every check that
reads the core's text takes them from here. A core from before one of those steps, or from
before spec 3.4's modules (2026-12-31), has fewer files: SHAPES says which sets are whole.

Exit 0, or 2 with what is missing on stderr (no pin, no checkout, no whole core).
Gen-inhibit tester, 2026-11-23.
"""

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(os.path.dirname(HERE))            # gen-inhibit/
WORKTREE = os.path.dirname(PROJECT)
FIRMWARE = os.path.join(PROJECT, "firmware")
MAIN = os.path.join(FIRMWARE, "main")
MANIFEST = os.path.join(MAIN, "idf_component.yml")
NAME = "vtrux/diag"
TABLE_C = os.path.join(MAIN, "gi_diag_table.c")
WRAP_C = os.path.join(HERE, "misfit_wrap.c")
WRAP_LD = "-Wl,--wrap=diag_pack_message"
# The core's files, and the sets of them that are a whole core. A step of spec 3.4 (2026-12-31) adds files
# only; every set but the newest is a core from before a step.
CORE_C = ("gen_inhibit_core.c", "gi_signals.c", "gi_intercept.c", "gi_inhibit.c", "gi_inhibit_module.c")
CORE_H = ("gen_inhibit_core.h", "gi_types.h", "gi_signals.h", "gi_intercept.h", "gi_inhibit.h",
          "gm_module.h", "gm_list.h", "gi_inhibit_module.h", "gm_image.h")
SHAPES = (("gen_inhibit_core.c", "gen_inhibit_core.h"),     # before the split, cc27655b
          CORE_C[:4] + CORE_H[:5],                          # before the module list, def2ffac
          CORE_C[:4] + CORE_H[:8],                          # before the image's list, cb7bbfaa
          CORE_C[:4] + CORE_H,                              # before the inhibit's hooks had a file, 6026b6a6
          CORE_C + CORE_H)


class DiagHostError(Exception):
    pass


def _board_ref():
    p = os.path.join(PROJECT, "test", "build_checks", "board_ref.py")
    spec = importlib.util.spec_from_file_location("gi_board_ref", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def pinned_tag(manifest=MANIFEST):
    try:
        with open(manifest, encoding="utf-8") as f:
            text = f.read()
    except OSError as e:
        raise DiagHostError("cannot read %s (%s)" % (manifest, e))
    tag = _board_ref().parse_pin(text, NAME)
    if not tag:
        raise DiagHostError("%s does not pin %s" % (manifest, NAME))
    return tag


def diag_dir():
    """The pinned shared/diag folder: the "shared/diag" entry of firmware/shared_pins.json,
    checked by ../../tools/bench/gi_core_pin.py (the pinned shared/tools' check_component,
    R23, and the manifest's vtrux/diag at the same tag; the gen-inhibit reviewer's batch of
    2026-12-03, group (b) item 6). Raises DiagHostError with gi_core_pin's reason if it
    refuses.

    In a run copy that tools/bench/gi_host_run.sh builds in (the worktree's
    scratch/gen-inhibit-host/gi_host_<pid> since 2026-12-17), there is no git and no
    checkout beside the project folder: the script ships the pinned shared/diag, which
    this function gave it in the worktree, to <project>/shared/diag at every sync, so that
    folder is taken when it is there. The repo's project folder has no shared/ of its own."""
    export = os.path.join(PROJECT, "shared", "diag")
    if os.path.isfile(os.path.join(export, "diag_pack.c")):
        return export
    CP = _board_ref().core_pin()
    try:
        return CP.check(HERE, "shared/diag")["folder"]
    except CP.Refused as e:
        raise DiagHostError("the pinned shared/diag cannot be used: %s" % e)


def args(wrap=False, diag=None, table_c=TABLE_C):
    """The sources, include flags and (with wrap) the link flag, as a list."""
    d = diag or diag_dir()
    out = [table_c, os.path.join(d, "diag_pack.c"), "-I" + os.path.join(d, "include")]
    if wrap:
        out += [WRAP_C, "-I" + HERE, WRAP_LD]
    return out


def _core_files(coredir):
    """The core's files in coredir: exactly one of SHAPES. Anything between is refused: a build
    with a layer missing, or a check that reads less than the whole core, must not look like
    one that is whole. What is missing is told against the nearest set."""
    here = [n for n in CORE_C + CORE_H if os.path.isfile(os.path.join(coredir, n))]
    if set(here) not in [set(s) for s in SHAPES]:
        near = min(reversed(SHAPES), key=lambda s: len(set(s) ^ set(here)))
        gone = [n for n in near if n not in here]
        raise DiagHostError("no whole core in %s: no %s" % (coredir, ", ".join(gone)) if gone else
                            "no whole core in %s: %s, and not the rest of a newer one"
                            % (coredir, ", ".join(n for n in here if n not in near)))
    return here


def core_sources(coredir=MAIN):
    """The core's .c files in coredir, each as coredir/<file>."""
    return [os.path.join(coredir, n) for n in _core_files(coredir) if n in CORE_C]


def core_text(coredir=MAIN, names=CORE_H):
    """The text of the core's headers in coredir (names=CORE_C: of its sources), joined."""
    out = []
    for n in _core_files(coredir):
        if n in names:
            with open(os.path.join(coredir, n), encoding="utf-8") as f:
                out.append(f.read())
    return "\n".join(out)


def core_args(coredir=MAIN):
    """The core in coredir (a firmware/main) for a build with ../gen_inhibit_host's
    core_state.h: its include folder, its sources, and -DGI_FLAT_STATE for a core from before
    the intercept-layer split (0a357cfd, 2026-12-28), whose gi_state_t has no layer
    structs. A core from before port step 0c (2026-10-25) calls gi_config_t's build_id
    git_hash: -Dbuild_id=git_hash builds host_runner.c on it."""
    header = core_text(coredir)
    out = ["-I" + coredir] + core_sources(coredir)
    if "} gi_signals_t;" not in header:
        out.append("-DGI_FLAT_STATE")
    if " git_hash;" in header and " build_id;" not in header:
        out.append("-Dbuild_id=git_hash")
    return out


def main(argv):
    if not argv or argv[0] not in ("args", "dir", "core"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if argv[0] == "dir":
            print(diag_dir())
        elif argv[0] == "core":
            print(" ".join(core_sources(*argv[1:2])))
        else:
            rest = argv[1:]
            diag = rest[rest.index("--diag") + 1] if "--diag" in rest[:-1] else None
            print(" ".join(args(wrap="--wrap" in rest, diag=diag)))
    except DiagHostError as e:
        print("diag_host: %s" % e, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
