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

Exit 0, or 2 with what is missing on stderr (no pin, no checkout). Gen-inhibit
tester, 2026-11-23.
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


def core_args(coredir=MAIN):
    """The core in coredir (a firmware/main) for a build with ../gen_inhibit_host's
    core_state.h: its include folder, its source, and -DGI_FLAT_STATE for a core from before
    the intercept-layer split (0a357cfd, 2026-12-28), whose gi_state_t has no layer
    structs. A core from before port step 0c (2026-10-25) calls gi_config_t's build_id
    git_hash: -Dbuild_id=git_hash builds host_runner.c on it."""
    try:
        with open(os.path.join(coredir, "gen_inhibit_core.h"), encoding="utf-8") as f:
            header = f.read()
    except OSError as e:
        raise DiagHostError("no core in %s (%s)" % (coredir, e))
    out = ["-I" + coredir, os.path.join(coredir, "gen_inhibit_core.c")]
    if "} gi_signals_t;" not in header:
        out.append("-DGI_FLAT_STATE")
    if " git_hash;" in header and " build_id;" not in header:
        out.append("-Dbuild_id=git_hash")
    return out


def main(argv):
    if not argv or argv[0] not in ("args", "dir"):
        print(__doc__, file=sys.stderr)
        return 2
    try:
        if argv[0] == "dir":
            print(diag_dir())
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
