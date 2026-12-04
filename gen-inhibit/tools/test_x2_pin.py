#!/usr/bin/env python3
"""Tests for x2_pin.json, the X2's image pin, which the pinned shared/tools' vtrux_pins.images
reads (shared/tools R36; the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 4).
The loader's own rules (the pin's form, load, install, the command line) are shared/tools'
and tested there (tests/test_vtrux_pins_images.py). This file tests what is gen-inhibit's: the
committed pin's values.

    python3.13 -B gen-inhibit/tools/test_x2_pin.py

What it checks:
  - the committed pin passes vtrux_pins.images.read_pin, taken from the pinned shared/tools
    through gi_core_pin.use_tools (R23), and read_pin gives the file's own sha256;
  - the file is LF only and ASCII;
  - the gen-inhibit facts (judge()): the pin id 36edf3e55552, the folder the installs use;
    the images x2_app and x2_slcan and no other; x2_app's identity 756d6714, its image hash's
    first 8 digits (the 0x7F7 build id); x2_slcan's identity the SLCAN answers; both write
    0x0, 0x8000, 0xe000 and the app at 0x10000, with the same three boot files; the source
    charge-interposer 4a596478, src_digest 36edf3e55552; and each image hash the value the
    pin named app_elf_sha256 before the move, so the move changed no image;
  - can-fail: judge() fails each of EDITS, an edited copy of the committed pin, and passes
    the committed pin itself;
  - given GI_X2_PIN_DIR (the x2_pin_dir of the local settings), vtrux_pins.images.load
    finds every file there with its pinned bytes, image hash and code hash. Without it,
    that check is skipped and says so.

Prints "ok ..." or "FAIL ..." per check (and "skip ..."), then PASS or FAIL; exit 0 only on
PASS. Gen-inhibit tester, 2026-11-10; on vtrux_pins since 2026-12-03.
"""
import copy
import hashlib
import json
import os
import sys

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True

HERE = os.path.dirname(os.path.abspath(__file__))
PIN_FILE = os.path.join(HERE, "x2_pin.json")
sys.path.insert(0, os.path.join(HERE, "bench"))
import gi_core_pin  # noqa: E402

gi_core_pin.use_tools()
from vtrux_pins import images  # noqa: E402

PIN_ID = "36edf3e55552"
SOURCE_COMMIT = "4a596478860469ba8dbd207217a55c55e81caf88"
OFFSETS = ["0x0", "0x8000", "0xe000", "0x10000"]
# The app ELF sha256 of each image as x2_pin.json named it (app_elf_sha256) before the move
# to R36's form: the move renamed the key and changed no value.
OLD_APP_ELF = {"x2_app": "756d671428d41f2374833550bb9e9acc83301c5c1b9ad42460bb8668711a283b",
               "x2_slcan": "e52e2f7896ea49a02079002480c24e4d82406e9ffab4c1cebf0f6c12e4bbdaf3"}

fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[:300]))


def judge(pin):
    """[the gen-inhibit fact that does not hold, ...] for a pin dict; [] when all hold."""
    bad = []
    if pin.get("pin") != PIN_ID:
        bad.append("the pin id is not %s" % PIN_ID)
    im = pin.get("images") or {}
    if sorted(im) != ["x2_app", "x2_slcan"]:
        return bad + ["the images are not x2_app and x2_slcan: %s" % sorted(im)]
    app, slcan = im["x2_app"], im["x2_slcan"]
    if not (app.get("identity") == "756d6714" and str(app.get("image_hash", "")).startswith("756d6714")):
        bad.append("x2_app's identity is not 756d6714, its image hash's first 8 digits")
    if slcan.get("identity") != "slcan:V0101:NF001":
        bad.append("x2_slcan's identity is not the SLCAN answers")
    for n in ("x2_app", "x2_slcan"):
        files = im[n].get("files") or []
        if [f.get("offset") for f in files] != OFFSETS:
            bad.append("%s does not write %s" % (n, ", ".join(OFFSETS)))
        if [f.get("offset") for f in files if f.get("app")] != ["0x10000"]:
            bad.append("%s's app is not at 0x10000" % n)
        if im[n].get("image_hash") != OLD_APP_ELF[n]:
            bad.append("%s's image hash is not the app ELF sha256 the pin named before" % n)
    boot = [[(f.get("name"), f.get("size"), f.get("sha256"), f.get("md5")) for f in im[n].get("files", [])[:3]]
            for n in ("x2_app", "x2_slcan")]
    if boot[0] != boot[1]:
        bad.append("the two images' boot files differ")
    src = pin.get("source") or {}
    if not (src.get("project") == "charge-interposer" and src.get("commit") == SOURCE_COMMIT
            and src.get("src_digest") == PIN_ID):
        bad.append("the source is not charge-interposer %s, src_digest %s" % (SOURCE_COMMIT[:8], PIN_ID))
    return bad


def _set(path, value):
    def edit(pin):
        d = pin
        for k in path[:-1]:
            d = d[k]
        d[path[-1]] = value
    return edit


def _drop_slcan(pin):
    del pin["images"]["x2_slcan"]


def _move_app(pin):
    pin["images"]["x2_app"]["files"][3]["offset"] = "0x20000"


def _boot_differs(pin):
    pin["images"]["x2_slcan"]["files"][0]["sha256"] = "0" * 64


EDITS = [
    ("another pin id", _set(["pin"], "36edf3e55553")),
    ("x2_app's identity changed", _set(["images", "x2_app", "identity"], "756d6715")),
    ("x2_slcan's identity changed", _set(["images", "x2_slcan", "identity"], "slcan:V0102:NF001")),
    ("x2_slcan dropped", _drop_slcan),
    ("an extra image", _set(["images", "x2_other"], {})),
    ("x2_app's app at another offset", _move_app),
    ("the boot files differ", _boot_differs),
    ("x2_app's image hash changed", _set(["images", "x2_app", "image_hash"], "756d6714" + "0" * 56)),
    ("x2_slcan's image hash changed", _set(["images", "x2_slcan", "image_hash"], "e" * 64)),
    ("another source commit", _set(["source", "commit"], "4a596478" + "0" * 32)),
    ("another source project", _set(["source", "project"], "gen-inhibit")),
]


def main():
    try:
        pin, sha = images.read_pin(PIN_FILE)
        err = None
    except images.Refused as e:
        pin, sha, err = None, None, e
    check("the committed pin passes vtrux_pins.images.read_pin (R36)", err is None, err)
    if pin is None:
        print("\nFAIL, %d ok, %d FAIL" % (oks, len(fails)))
        return 1
    with open(PIN_FILE, "rb") as f:
        raw = f.read()
    check("read_pin gives the pin file's own sha256", sha == hashlib.sha256(raw).hexdigest())
    check("the committed pin is LF only, ASCII", b"\r" not in raw and max(raw) < 0x80)
    bad = judge(pin)
    check("the committed pin's gen-inhibit facts hold", not bad, bad)
    caught = 0
    for what, edit in EDITS:
        p = copy.deepcopy(pin)
        edit(p)
        if judge(p):
            caught += 1
        else:
            print("     not caught: %s" % what)
    check("can-fail: judge() fails each of %d edited copies" % len(EDITS), caught == len(EDITS),
          "%d of %d" % (caught, len(EDITS)))
    d = os.environ.get("GI_X2_PIN_DIR")
    if not d:
        print("skip load of the installed files: GI_X2_PIN_DIR is not set")
    else:
        try:
            got = images.load(PIN_FILE, d)
            err = None
        except (images.Refused, images.Mismatch) as e:
            got, err = None, e
        check("load: every installed file in GI_X2_PIN_DIR is the pinned one, with its image and code hash",
              err is None and sorted(got["images"]) == ["x2_app", "x2_slcan"], err)
    print("\n%s, %d ok, %d FAIL" % ("PASS" if not fails else "FAIL", oks, len(fails)))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
