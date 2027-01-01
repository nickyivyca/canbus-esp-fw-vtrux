#!/usr/bin/env python3
"""Tests gi_board.py (the WiCAN board as a setting; 2026-12-29). No hardware.

The table against shared/boards: each board's chip and esptool --chip against its board.json's
target, and its slots (offset and size) against the partition table board.json names, both read by
git from the commit gen-inhibit pins for the board (firmware/shared_pins.json), or from REF for a
board it does not pin. Its supply ratio against board.h's, read at RATIO_REF, the first tag that has
it. The bench suite's images against firmware/vtrux_build.json: each is that board's build with
its own switch and no other. Then the refusals: unset, empty, another name, the X2's, settings
that name an unknown board, and an image that is not the suite's. --mutants runs the mutants on a copy of gi_board.py; each must make a check fail
(a crash is not a kill), and the unmutated copy runs first as the control.

    python3.13 -B gen-inhibit/tools/bench/test_gi_board.py [--mutants]

Gen-inhibit tester, 2026-12-29.
"""
import json
import os
import re
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402  scratch/ folders (AGENTS.md "Files and folders")

TOOL_DIR = os.environ.get("GI_BOARD_DIR") or HERE    # the mutant runner points this at its copy
sys.path.insert(0, TOOL_DIR)
import gi_board as GB  # noqa: E402

REF = "64223a7d"        # shared/main with both boards' data, for a board gen-inhibit does not pin
RATIO_REF = "9b2ddb4e"  # shared/main at tag 2026.12.29.2: board.h's supply ratio (shared/boards B5)
PINS = os.path.join(HERE, "..", "..", "firmware", "shared_pins.json")
VARIANTS = os.path.join(HERE, "..", "..", "firmware", "vtrux_build.json")
FAILS = []


def check(label, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %r" % (str(detail)[:400],)))
    if not ok:
        FAILS.append(label)


def git_bytes(commit, path):
    return subprocess.run(["git", "-C", HERE, "show", "%s:%s" % (commit, path)], capture_output=True,
                          check=True).stdout


def board_data(name):
    """(target, {label: offset}, {label: size} of the app slots) from shared/boards/<name> at the
    pin or REF."""
    with open(PINS, encoding="utf-8") as f:
        commit = (json.load(f).get("shared/boards/" + name) or {}).get("commit") or REF
    folder = "shared/boards/%s/" % name
    bj = json.loads(git_bytes(commit, folder + "board.json"))
    table, slots, sizes = git_bytes(commit, folder + bj["partition_table"]), {}, {}
    for k in range(0, len(table) - 31, 32):
        magic, typ, sub, off, size, label, _fl = struct.unpack("<HBBII16sI", table[k:k + 32])
        if magic != 0x50AA:
            break
        if typ == 0 and 0x10 <= sub < 0x20:
            label = label.split(b"\0")[0].decode("ascii")
            slots[label], sizes[label] = off, size
    return bj["target"], slots, sizes


def board_ratio(name):
    """(numerator, denominator) of the supply input's divider in shared/boards/<name>'s board.h."""
    text = git_bytes(RATIO_REF, "shared/boards/%s/include/board.h" % name).decode("utf-8")
    return tuple(int(re.search(r"#define BOARD_SUPPLY_RATIO_%s\s+(\d+)" % k, text).group(1)) for k in ("NUM", "DEN"))


def refused(fn, *words):
    """True when fn() raises Refused and its text has every word."""
    try:
        fn()
    except GB.Refused as e:
        return all(w in str(e) for w in words)
    return False


def main():
    check("the boards are the two WiCANs", sorted(GB.BOARDS) == ["wican_pro", "wican_v3"], sorted(GB.BOARDS))
    for name in ("wican_v3", "wican_pro"):
        b = GB.wican({"GI_WICAN_BOARD": name})
        target, slots, sizes = board_data(name)
        check("%s: named in what is returned" % name, b["board"] == name, b)
        check("%s: esptool's --chip is board.json's target" % name, b["esptool_chip"] == target, (b, target))
        check("%s: the chip's printed name is that target's" % name,
              b["chip"].lower().replace("-", "") == target, (b, target))
        check("%s: the slots are the partition table's" % name, len(slots) == 2 and b["slots"] == slots, (b, slots))
        check("%s: the slot size is both slots' in the partition table" % name,
              set(sizes.values()) == {b["slot_size"]}, (b, sizes))
        check("%s: the supply ratio is board.h's" % name, tuple(b["supply_ratio"]) == board_ratio(name),
              (b, board_ratio(name)))
    v3, pro = GB.named("wican_v3"), GB.named("wican_pro")
    check("release: the OBD by the watchdog reset, as measured 2026-12-05",
          v3["release"] == "watchdog_reset" and "watchdog" in v3["release_line"], v3)
    check("release: the Pro by the watchdog reset, as measured 2026-12-29",
          pro["release"] == "watchdog_reset" and "watchdog" in pro["release_line"], pro)
    check("the port is the chip's own on the OBD, a bridge's on the Pro",
          v3["port_is_chips"] is True and pro["port_is_chips"] is False, (v3, pro))
    check("a baud rate for long reads on the Pro's bridge only", v3["read_baud"] is None and pro["read_baud"] == 921600,
          (v3, pro))
    v3["slots"]["ota_1"] = 0
    check("a caller's change does not reach the table", GB.named("wican_v3")["slots"]["ota_1"] != 0)

    # the images (2026-12-29): each variant against the tree's own build variants and their board
    with open(VARIANTS, encoding="utf-8") as f:
        variants = json.load(f)["variants"]
    # the switch that makes each of the suite's images what it is; man has none
    switch = {"man": {}, "rt": {"RESTART_GUARD_TEST": "1"}, "txabort": {"TWAI_PORT_TXABORT_PROBE": "1"},
              "abortwin": {"GI_INSTRUMENT_ABORTWIN": "1"}, "rxq": {"GI_INSTRUMENT_RXQ": "1"},
              "forceinh": {"GI_FORCE_INHIBIT": "1"}, "autoarm": {"GEN_INHIBIT_AUTOARM": "GEN_INHIBIT_INHIBIT"}}
    # the Pro's have both modules (SPEC 12.4 "Per board"; the gen-inhibit reviewer, 2026-12-31)
    for name, own in (("wican_v3", {}), ("wican_pro", {"GI_BOARD": "wican_pro", "GI_ENGINE_MONITOR": "1"})):
        b = GB.named(name)
        check("%s: builds has the suite's seven images, in its order" % name, list(b["builds"]) == list(switch),
              b["builds"])
        for img in switch:
            want = dict(switch[img], **own)
            if (name, img) == ("wican_pro", "txabort"):
                want["GI_ONE_CORE"] = "1"       # twai_port T22: the probe's calls need the worker's core
            got = variants.get(b["builds"].get(img))
            check("%s: %s's variant is that board's build with that switch only" % (name, img), got == want,
                  (b["builds"].get(img), got, want))
    check("the image names start with the board's token",
          (v3["image_prefix"], pro["image_prefix"]) == ("wican-fw_obd_", "wican-fw_pro_"), (v3, pro))
    v3["builds"]["man"] = "other"
    check("a caller's change of builds does not reach the table", GB.named("wican_v3")["builds"]["man"] == "man")
    folder = gi_paths.scratch("test-gi_board-images", start=__file__)
    for n in ("wican-fw_obd_man.bin", "wican-fw_pro_man.bin", "wican-fw_pro_man.elf", "wican-fw_prod.bin",
              "ota_data_initial.bin"):
        open(os.path.join(folder, n), "wb").close()

    def names(*a):
        return [os.path.basename(p) for p in GB.image_files(folder, *a)]
    check("image_files: the OBD's only", names("wican_v3") == ["wican-fw_obd_man.bin"], names("wican_v3"))
    check("image_files: the Pro's only, no .elf", names("wican_pro") == ["wican-fw_pro_man.bin"], names("wican_pro"))
    check("image_files: no board named: both boards', nothing else",
          names() == ["wican-fw_obd_man.bin", "wican-fw_pro_man.bin"], names())
    check("image_files: an unknown board is refused", refused(lambda: GB.image_files(folder, "x2"), "wican_pro"))
    check("from_settings: the board the settings name",
          GB.from_settings({"wican": {"board": "wican_pro"}})["board"] == "wican_pro")
    for label, s in (("no board", {"wican": {}}), ("no wican block", {}), ("another name", {"wican": {"board": "x2"}})):
        check("from_settings: %s: refused, naming the setting" % label,
              refused(lambda: GB.from_settings(s), "settings.wican.board"))

    check("unset: refused, naming the variable and the setting",
          refused(lambda: GB.wican({}), "GI_WICAN_BOARD", "settings.wican.board"))
    check("empty: refused", refused(lambda: GB.wican({"GI_WICAN_BOARD": ""}), "GI_WICAN_BOARD"))
    for bad in ("x2", "wican", "WICAN_PRO", "esp32s3"):
        check("%r: refused, naming the boards" % bad,
              refused(lambda: GB.wican({"GI_WICAN_BOARD": bad}), "wican_pro", "wican_v3"))

    check("settings: the board to GI_WICAN_BOARD",
          GB.env_from_settings({"wican": {"board": "wican_pro"}}) == {"GI_WICAN_BOARD": "wican_pro"})
    check("settings with no board: nothing set, so a tool that needs it refuses",
          GB.env_from_settings({"wican": {}}) == {} and GB.env_from_settings({}) == {})
    for bad in ("wican_obd", 3, ["wican_v3"], ""):
        check("settings naming %r: refused, naming the setting" % (bad,),
              refused(lambda: GB.env_from_settings({"wican": {"board": bad}}), "settings.wican.board"))

    env = {k: v for k, v in os.environ.items() if k != "GI_WICAN_BOARD"}
    tool = [sys.executable, "-B", os.path.join(TOOL_DIR, "gi_board.py")]
    p = subprocess.run(tool, capture_output=True, text=True, env=env)
    check("command line, unset: exit 2, REFUSED on stderr", p.returncode == 2 and p.stderr.startswith("REFUSED")
          and not p.stdout, (p.returncode, p.stdout, p.stderr))
    p = subprocess.run(tool, capture_output=True, text=True, env=dict(env, GI_WICAN_BOARD="wican_pro"))
    check("command line: the board's facts as JSON", p.returncode == 0
          and json.loads(p.stdout)["board"] == "wican_pro", (p.returncode, p.stdout, p.stderr))
    for board, args, want in (("wican_v3", ["image_prefix"], "wican-fw_obd_"), ("wican_pro", ["image_prefix"], "wican-fw_pro_"),
                              ("wican_v3", ["image_mark"], ""), ("wican_pro", ["image_mark"], "_em"),
                              ("wican_v3", ["build", "txabort"], "txabort"),
                              ("wican_pro", ["build", "txabort"], "pro_engmon_uni_txabort")):
        p = subprocess.run(tool + args, capture_output=True, text=True, env=dict(env, GI_WICAN_BOARD=board))
        check("command line, %s: %s" % (board, " ".join(args)), p.returncode == 0 and p.stdout == want + "\n",
              (p.returncode, p.stdout, p.stderr))
    for label, args, e in (("no board", ["build", "man"], env), ("an unknown image", ["build", "flt"], None),
                           ("an unknown word", ["variant", "man"], None), ("no image named", ["build"], None)):
        p = subprocess.run(tool + args, capture_output=True, text=True, env=e or dict(env, GI_WICAN_BOARD="wican_pro"))
        check("command line, %s: exit 2, REFUSED, nothing on stdout" % label, p.returncode == 2
              and p.stderr.startswith("REFUSED") and not p.stdout, (p.returncode, p.stdout, p.stderr))
    print("\n%d failed" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("the Pro's second slot is the OBD's", '"ota_1": 0x500000', '"ota_1": 0x1D0000'),
    ("the OBD's second slot is the computed one", '"ota_1": 0x1D0000', '"ota_1": 0x1C3000'),
    ("the Pro's slot size is the OBD's", '"slot_size": 0x4EE000', '"slot_size": 0x1B3000'),
    ("the OBD's slot size is the Pro's", '"slot_size": 0x1B3000', '"slot_size": 0x4EE000'),
    ("the Pro's supply ratio is the OBD's", '"supply_ratio": (11, 1)', '"supply_ratio": (116, 16)'),
    ("the OBD's supply ratio is the Pro's", '"supply_ratio": (116, 16)', '"supply_ratio": (11, 1)'),
    ("the Pro's --chip is the OBD's",'"esptool_chip": "esp32s3"', '"esptool_chip": "esp32c3"'),
    ("the Pro's chip name is the OBD's", '"chip": "ESP32-S3"', '"chip": "ESP32-C3"'),
    ("the OBD is released by the hard reset", '"supply_ratio": (116, 16),\n                 "release": "watchdog_reset"',
     '"supply_ratio": (116, 16),\n                 "release": "hard_reset"'),
    ("the Pro is released by the hard reset (as until its first take, 2026-12-29)",
     '"supply_ratio": (11, 1),\n                  "release": "watchdog_reset"',
     '"supply_ratio": (11, 1),\n                  "release": "hard_reset"'),
    ("the Pro's port drops with the chip", '"port_is_chips": False', '"port_is_chips": True'),
    ("the Pro's long reads are at esptool's default rate", '"read_baud": 921600', '"read_baud": None'),
    ("unset is the OBD", "    name = environ.get(ENV)\n", '    name = environ.get(ENV) or "wican_v3"\n'),
    ("an unknown name is the OBD", "        raise Refused(\"%s: no WiCAN board %r: one of %s (shared/boards' names)\"\n"
     '                      % (where, name, ", ".join(sorted(BOARDS))))\n', '        name = "wican_v3"\n'),
    ("the caller gets the table's own slots", 'slots=dict(BOARDS[name]["slots"])', 'slots=BOARDS[name]["slots"]'),
    ("settings: an empty name is no board", "    if name is None:\n", "    if not name:\n"),
    ("settings: the board is not checked", 'named(name, "settings.%s" % ".".join(SETTING))["board"]', "name"),
    ("the Pro's plain image is the OBD's", '"man": "pro_engmon"', '"man": "man"'),
    ("the Pro's plain image has no engine monitor", '"man": "pro_engmon"', '"man": "pro_man"'),
    ("the Pro's abort probe is a two-core name", '"txabort": "pro_engmon_uni_txabort"', '"txabort": "pro_engmon_txabort"'),
    ("the Pro's rxq is its one-core build", '"rxq": "pro_engmon_rxq"', '"rxq": "pro_engmon_uni_rxq"'),
    ("the Pro's rt has no engine monitor", '"rt": "pro_engmon_rt"', '"rt": "pro_rt"'),
    ("the Pro has no force-inhibit image", '"forceinh": "pro_engmon_forceinh", ', ""),
    ("the Pro's names have no mark", '"image_mark": "_em"', '"image_mark": ""'),
    ("the OBD's names have the Pro's mark", '"image_mark": ""', '"image_mark": "_em"'),
    ("command line: the mark is the prefix", "            text = got[argv[0]]\n", '            text = got["image_prefix"]\n'),
    ("the Pro's images are looked up by the OBD's name", '"image_prefix": "wican-fw_pro_"', '"image_prefix": "wican-fw_obd_"'),
    ("the Pro's prefix takes a prod name too", '"image_prefix": "wican-fw_pro_"', '"image_prefix": "wican-fw_pro"'),
    ("the caller gets the table's own builds", 'builds=dict(BOARDS[name]["builds"])', 'builds=BOARDS[name]["builds"]'),
    ("image_files: the board is not looked at", "boards = [named(board)] if board else", "boards = [] if False else"),
    ("command line: an unknown image is its own variant", '            if argv[1] not in got["builds"]:\n',
     "            if False:\n"),
    ("command line: unknown words print the facts", "        elif argv:\n", "        elif False:\n"),
    ("from_settings: no board is the OBD", "get(SETTING[1]), ", 'get(SETTING[1]) or "wican_v3", '),
]


def mutants():
    base = gi_paths.scratch("mutants-test_gi_board")
    with open(os.path.join(HERE, "gi_board.py"), encoding="utf-8") as f:
        src = f.read()
    killed = errors = 0

    def run(text, n):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "gi_board.py"), "w", encoding="utf-8") as f:
            f.write(text)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=600, env=dict(os.environ, GI_BOARD_DIR=d))
        return r, [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")], "Traceback" in r.stderr

    r, fails, crash = run(src, 0)
    control = r.returncode == 0 and not fails and not crash
    print("%s control: the unmutated copy (exit %d, %d FAIL)" % ("PASS    " if control else "FAILED  ",
                                                                 r.returncode, len(fails)))
    for n, (name, old, new) in enumerate(MUTANTS, 1):
        if src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        r, fails, crash = run(src.replace(old, new), n)
        killed += bool(fails)
        print("%s m%d %s%s" % ("KILLED  " if fails else "SURVIVED", n, name,
                               ("; " + fails[0][:100]) if fails else (", CRASHED" if crash else "")))
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
