"""The command line.

    python -B -m vtrux_build release [--project DIR] [--check-only]
                                     [--jobs N]
    python -B -m vtrux_build build [VARIANT] [--project DIR] [--jobs N]
                                              a dev build of one variant (R31)
    python -B -m vtrux_build check-env        the IDF environment check (R32)
    python -B -m vtrux_build image BIN...     what the image library reads
                                              from each .bin, as JSON
    python -B -m vtrux_build digest DIR...    the R7 digest of each folder
    python -B -m vtrux_build pin check COMPONENT... [--project DIR]
    python -B -m vtrux_build pin where COMPONENT [--project DIR]
    python -B -m vtrux_build pin entry TAG COMPONENT [--project DIR]
                                              pins on shared components
                                              (R23; pin.main)
    python -B -m vtrux_build bootloader BOARD --tag TAG --out DIR
    python -B -m vtrux_build bootloader --folder BOARD_DIR --out DIR
                                              a board's bootloader
                                              (shared/boards B8, B9;
                                              bootloader.main)

Exit 0 on success, 1 on a refusal or an unreadable input, 2 on a usage
error.
"""

import argparse
import json
import sys

from . import bootloader, devbuild, pin, release
from .digest import component_digest
from .image import AppImage, ImageError


def _image(args):
    out, rc = {}, 0
    for p in args.bins:
        try:
            out[p] = AppImage.read(p).summary()
        except (OSError, ImageError) as e:
            out[p] = {"error": str(e)}
            rc = 1
    print(json.dumps(out, indent=2, sort_keys=True))
    return rc


def _digest(args):
    rc = 0
    for d in args.dirs:
        try:
            print("%s  %s" % (component_digest(d), d))
        except OSError as e:
            print("ERROR  %s: %s" % (d, e))
            rc = 1
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(prog="vtrux_build")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("release", help="a release build (SPEC section 3)")
    r.add_argument("--project", default=".",
                   help="the ESP-IDF project root (default: here)")
    r.add_argument("--check-only", action="store_true",
                   help="the pre-build refusals only; build nothing")
    r.add_argument("--jobs", type=int, metavar="N",
                   help="build with ninja -j N instead of idf.py build")
    b = sub.add_parser("build", help="a dev build of one variant (R31)")
    # Optional here so that a missing variant is refused with the list.
    b.add_argument("variant", nargs="?",
                   help="one of the variants the project's vtrux_build.json "
                        "lists")
    b.add_argument("--project", default=".",
                   help="the ESP-IDF project root (default: here)")
    b.add_argument("--jobs", type=int, metavar="N",
                   help="ninja -j N")
    sub.add_parser("check-env", help="the IDF environment check (R32)")
    i = sub.add_parser("image", help="read app images")
    i.add_argument("bins", nargs="+")
    d = sub.add_parser("digest", help="R7 component digests")
    d.add_argument("dirs", nargs="+")
    p = sub.add_parser("pin", help="pins on shared components (R23)")
    p.add_argument("action", choices=("check", "where", "entry"))
    p.add_argument("names", nargs="*", metavar="NAME",
                   help="check: COMPONENT...; where: COMPONENT; "
                        "entry: TAG COMPONENT")
    p.add_argument("--project", default=".",
                   help="the project root, which holds shared_pins.json "
                        "(default: here)")
    bl = sub.add_parser("bootloader", help="a board's bootloader "
                                           "(shared/boards B8, B9)")
    bl.add_argument("board", nargs="?",
                    help="the board's folder name below shared/boards/, "
                         "with --tag")
    bl.add_argument("--tag", help="build from ../shared-<TAG>/ beside this "
                                  "worktree's root")
    bl.add_argument("--folder", help="build from this board folder as it "
                                     "is on disk (not from a tag)")
    bl.add_argument("--out", required=True,
                    help="a new or empty folder for the build and its "
                         "bootloader.bin")
    args = ap.parse_args(argv)
    if args.cmd == "bootloader":
        return bootloader.main(args)
    if args.cmd == "release":
        return release.main(args)
    if args.cmd == "build":
        return devbuild.main(args)
    if args.cmd == "check-env":
        return devbuild.check_env_main(args)
    if args.cmd == "image":
        return _image(args)
    if args.cmd == "pin":
        return pin.main(args)
    return _digest(args)


if __name__ == "__main__":
    sys.exit(main())
