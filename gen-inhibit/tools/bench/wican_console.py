#!/usr/bin/env python3
"""What the harness may keep of the WiCAN's console, and whether it may open it at all. Gen-inhibit tester,
2026-12-31 (the gen-inhibit reviewer's order of that day, points 3 and 5).

WHY. The WiCAN's boot log prints its configuration. The user's limit for the WiCAN OBD is "no console capture"
(relayed by the gen-inhibit reviewer), and on 2026-12-31 the rollback rehearsal captured it all the same.

1. THE FILTER. kept(text) gives the parts of a console line that the rehearsal's phases are judged by, from the fixed
   list KEEP, or None. Only the matched parts, never the rest of their line. serial_boot_log.py --filtered writes
   those with their times, and at its end how many other lines there were. A line outside the list goes to no file and
   to no screen; it is dropped in memory.
2. THE GUARD. check_raw() refuses (exit 2) an unfiltered look at the WiCAN's console when the board on the bench is
   the WiCAN OBD (GI_WICAN_BOARD, gi_board.py), or when no board is named. Only the USER lifts that: then the settings
   get wican.console_allowed, the ruling's words and date, which gi_board.env_from_settings() gives the tools as
   GI_WICAN_CONSOLE_ALLOWED. It has no default. console_capture.ConsoleCapture() and serial_boot_log.py call it, so
   every tool that captures the WiCAN's console is behind it. The X2's console is not the WiCAN's: whose="x2".
"""
import os
import re
import sys

import gi_board

ALLOWED = gi_board.CONSOLE_ENV
UNGUARDED = ("wican_pro",)      # the user's limit is on the WiCAN OBD

# The lines that ota_rollback_rehearsal.py's phases are judged by. Each pattern takes only what the judge reads: no
# pattern has a part that runs to the end of the line.
_WORD = r"[A-Za-z0-9_]{1,24}"
KEEP = tuple(re.compile(p) for p in (
    r"ESP-ROM:esp32[a-z0-9]{0,4}\b",
    r"rst:0x[0-9a-fA-F]{1,8} \([A-Z0-9_]{1,32}\)",
    # a bootloader line's head alone, and with it its partition table's two slots and the one that it loads
    r"^(?:\x1b\[[0-9;]*m)?[EWI] \(\d{1,10}\) boot(?:_comm)?\b",
    r"boot:\s+\d{1,2}\s+(?:ota_0|ota_1)\s+[A-Za-z0-9 ]{1,40}?\s[0-9a-f]{8}\s+[0-9a-f]{8}\s*$",
    r"Loaded app from partition at offset 0x?[0-9a-fA-F]{1,8}",
    r"gate armed: running " + _WORD + r", state " + _WORD + r", waiting up to \d{1,8} ms for 0x[0-9a-fA-F]{1,8}",
    r"UNHEALTHY: after \d{1,8} ms have 0x[0-9a-fA-F]{1,8}, need 0x[0-9a-fA-F]{1,8} \(missing 0x[0-9a-fA-F]{1,8}\)",
    r"FAULT INJECT: suppressing report of 0x[0-9a-fA-F]{1,8}",
    r"subsystem up: 0x[0-9a-fA-F]{1,8}",
    r"marking image valid, rollback cancelled",
    r"image already",
    r"nothing to do",
    r"rolling back to the previous slot",
    r"no rollback target",
))


def kept(text):
    """The parts of `text` that KEEP matches, in order and with overlaps joined, or None. Two parts that do not touch
    are joined by one space."""
    spans = sorted(m.span() for p in KEEP for m in p.finditer(text))
    out = []
    for a, b in spans:
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return " ".join(text[a:b] for a, b in out) or None


def refusal(whose="wican", environ=None):
    """Why the console may not be opened unfiltered, or None."""
    environ = os.environ if environ is None else environ
    if whose != "wican" or (environ.get(ALLOWED) or "").strip():
        return None
    board = environ.get(gi_board.ENV)
    if board in UNGUARDED:
        return None
    return ("%s: no unfiltered capture of the WiCAN's console (its boot log prints its configuration). Only the user "
            "lifts this: settings.wican.console_allowed, with the ruling and its date"
            % ("the board is %s" % board if board else "%s names no board" % gi_board.ENV))


def check_raw(whose="wican", environ=None):
    """Ends the tool with exit 2 when refusal() has a reason. Nothing has been opened then."""
    why = refusal(whose, environ)
    if why:
        print("REFUSED: %s (nothing opened, no log)" % why, file=sys.stderr)
        raise SystemExit(2)
