#!/usr/bin/env python3
"""The one place gen-inhibit's harness learns which WiCAN board is on the bench, and what
differs between the two for a tool. Gen-inhibit tester, 2026-12-29 (the gen-inhibit reviewer's
WiCAN Pro batch, item 3: the board is a setting).

The board is named as shared/boards names it: "wican_v3" (the WiCAN OBD, ESP32-C3) or
"wican_pro" (the WiCAN Pro, ESP32-S3). It comes from the environment, GI_WICAN_BOARD, which the
suite sets from its local settings (settings.wican.board), as it sets GI_WICAN_DEVICE. Unset or
another name: Refused. There is no default, so a tool never judges one board by the other's
facts without a word.

BOARDS holds, per board:
  chip          the chip as esptool's "Chip is ..." line starts
  esptool_chip  esptool's --chip
  slots         the OTA slots' offsets in the board's partition table
  slot_size     the size of each of the two slots there
  supply_ratio  (numerator, denominator) of the supply voltage input's divider: the supply's
                voltage is the pin's voltage by this ratio
  release       esptool's --after that takes the chip out of its ROM loader into its app
  release_line  what esptool 4.13.0 prints for it
  port_is_chips True where the USB port is the chip's own (USB-Serial-JTAG), so it drops when the
                chip resets; False where it is a USB bridge's, which stays while the chip resets
  read_baud     esptool's --baud for a read of a whole partition; None where the port is the chip's
                own USB, which has no baud rate. At esptool's default of 115200 the Pro's 6 MB
                storage partition takes about 9 minutes; 921600 is the rate that the shared flasher
                writes the Pro at
  image_prefix  how the board's image files and project names start (firmware/CMakeLists.txt)
  image_mark    what the names of builds have after _man or _auto and before the variant's own mark:
                _em on the Pro, because its bench images have the engine monitor too
  builds        the bench suite's WiCAN images: {image: its variant in firmware/vtrux_build.json},
                in the suite's order. The Pro's have both modules (gen-inhibit SPEC 12.4 "Per board",
                user, Q166; the gen-inhibit reviewer, 2026-12-31; the pro_* ones without the module
                until then). Its txabort is a one-core image: twai_port T22 refuses the probe's calls
                from the other core

chip, esptool_chip, slots, slot_size and supply_ratio are shared/boards' data (board.json's
target, the partition table it names, and board.h's BOARD_SUPPLY_RATIO_NUM and _DEN);
test_gi_board.py compares them with those files.

release, per board:
  wican_v3   watchdog_reset. hard_reset (RTS) left it in the ROM loader, watchdog_reset took it
             out (measured 2026-12-05, wican_rom.py).
  wican_pro  watchdog_reset (measured 2026-12-29, on the Pro's first take). wican_rom.py's release
             opens the port with --before no_reset, and after that hard_reset (RTS) left the chip
             in its ROM loader, 2 of 2. After --before default_reset the same hard_reset takes it
             out: that is how the charge-interposer's jammer checks reset the Pro. This table had
             hard_reset, from those checks, until then.

    python3.13 -B gi_board.py                 prints the board GI_WICAN_BOARD names, as JSON
    python3.13 -B gi_board.py image_prefix    prints its image_prefix
    python3.13 -B gi_board.py image_mark      prints its image_mark, an empty line for the OBD
    python3.13 -B gi_board.py build <image>   prints its variant of one of the suite's images
Each prints REFUSED on stderr (exit 2) with no board, or for an image that is not in builds.
"""
import glob
import json
import os
import re
import sys

ENV = "GI_WICAN_BOARD"
SETTING = ("wican", "board")
# The user's ruling that lifts the limit on the WiCAN OBD's console (wican_console.py). No default: absent, it stands.
CONSOLE_ENV = "GI_WICAN_CONSOLE_ALLOWED"
CONSOLE_KEY = "console_allowed"
BOARDS = {
    "wican_v3": {"what": "WiCAN OBD", "chip": "ESP32-C3", "esptool_chip": "esp32c3",
                 "slots": {"ota_0": 0x10000, "ota_1": 0x1D0000}, "slot_size": 0x1B3000,
                 "supply_ratio": (116, 16),
                 "release": "watchdog_reset", "release_line": "Hard resetting with a watchdog",
                 "port_is_chips": True, "read_baud": None, "image_prefix": "wican-fw_obd_", "image_mark": "",
                 "builds": {"man": "man", "rt": "rt", "txabort": "txabort", "abortwin": "abortwin",
                            "rxq": "rxq", "forceinh": "forceinh", "autoarm": "autoarm"}},
    "wican_pro": {"what": "WiCAN Pro", "chip": "ESP32-S3", "esptool_chip": "esp32s3",
                  "slots": {"ota_0": 0x10000, "ota_1": 0x500000}, "slot_size": 0x4EE000,
                  "supply_ratio": (11, 1),
                  "release": "watchdog_reset", "release_line": "Hard resetting with a watchdog",
                  "port_is_chips": False, "read_baud": 921600, "image_prefix": "wican-fw_pro_",
                  "image_mark": "_em",
                  "builds": {"man": "pro_engmon", "rt": "pro_engmon_rt", "txabort": "pro_engmon_uni_txabort",
                             "abortwin": "pro_engmon_abortwin", "rxq": "pro_engmon_rxq",
                             "forceinh": "pro_engmon_forceinh", "autoarm": "pro_engmon_autoarm"}},
}


class Refused(Exception):
    """No board: GI_WICAN_BOARD is unset, or names no WiCAN board; or no such bench image."""


def named(name, where=ENV):
    """The board's facts, with its name as "board". Refused unless name is one of BOARDS."""
    if not isinstance(name, str) or name not in BOARDS:
        raise Refused("%s: no WiCAN board %r: one of %s (shared/boards' names)"
                      % (where, name, ", ".join(sorted(BOARDS))))
    return dict(BOARDS[name], board=name, slots=dict(BOARDS[name]["slots"]), builds=dict(BOARDS[name]["builds"]))


def image_files(folder, board=None):
    """The WiCAN app images (.bin) in folder, sorted: the named board's, or either board's when
    none is named (a host tool that is given a folder and judges what is in it)."""
    boards = [named(board)] if board else [named(n) for n in sorted(BOARDS)]
    return sorted(p for b in boards for p in glob.glob(os.path.join(glob.escape(folder), b["image_prefix"] + "*.bin")))


def wican(environ=None):
    """The facts of the board GI_WICAN_BOARD names. Refused when it is unset or names none."""
    environ = os.environ if environ is None else environ
    name = environ.get(ENV)
    if not name:
        raise Refused("%s is not set: give the WiCAN board on the bench, one of %s; the suite sets it "
                      "from settings.%s" % (ENV, ", ".join(sorted(BOARDS)), ".".join(SETTING)))
    return named(name)


def env_from_settings(settings):
    """{GI_WICAN_BOARD: settings.wican.board}, and GI_WICAN_CONSOLE_ALLOWED when the settings have
    wican.console_allowed (the user's ruling, in words with its date), or {} when the settings name no board: the tools
    that need it then refuse, naming the variable. Refused when they name an unknown one."""
    sect, key = SETTING
    name = (settings.get(sect) or {}).get(key)
    if name is None:
        return {}
    out = {ENV: named(name, "settings.%s" % ".".join(SETTING))["board"]}
    allowed = settings[sect].get(CONSOLE_KEY)
    if allowed is not None:
        if not isinstance(allowed, str) or not re.search(r"\d{4}-\d\d-\d\d", allowed):
            raise Refused("settings.%s.%s: the user's ruling in words, with its date" % (sect, CONSOLE_KEY))
        out[CONSOLE_ENV] = allowed
    return out


def from_settings(settings):
    """The facts of the board settings.wican.board names. Refused when the settings name none."""
    return named((settings.get(SETTING[0]) or {}).get(SETTING[1]), "settings.%s" % ".".join(SETTING))


def main(argv=()):
    argv = list(argv)
    try:
        got = wican()
        if argv in (["image_prefix"], ["image_mark"]):
            text = got[argv[0]]
        elif len(argv) == 2 and argv[0] == "build":
            if argv[1] not in got["builds"]:
                raise Refused("no bench image %r of the %s: one of %s"
                              % (argv[1], got["what"], ", ".join(got["builds"])))
            text = got["builds"][argv[1]]
        elif argv:
            raise Refused("unknown arguments %s: none, image_prefix, image_mark, or build <image>" % " ".join(argv))
        else:
            text = json.dumps(got, sort_keys=True)
    except Refused as e:
        print("REFUSED: %s" % e, file=sys.stderr)
        return 2
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
