#!/usr/bin/env python3
"""Takes the WiCAN out of its ROM download mode, where the charge-interposer's runs leave it.
Gen-inhibit tester, 2026-12-05 (the gen-inhibit reviewer's assignment of 2026-12-05, item 2:
the bench suite's start must get the WiCAN out of that mode, by a supply power cycle or an
esptool watchdog reset, the tester's choice).

The charge-interposer's wican_mode "hold" (its spec 9) resets the WiCAN into its ROM loader
through its USB (`esptool --before default_reset --after no_reset --no-stub chip_id`) and
leaves it there. Its application does not run, so its page does not answer, and the suite's
start hook (wican_reboot.py) fails "no page". On 2026-12-05 (n13_2026.12.04.5/bench_hand):
  - `--before no_reset --after hard_reset` (RTS) left it in the ROM loader: the ROM check
    after it still got an answer;
  - `--before no_reset --after watchdog_reset` took it out: the check after it got none, and
    the page answered, mode 0.
So the watchdog reset is the release. It needs no supply, so it works in every bench state
where the WiCAN's USB data lines are connected.

That was the WiCAN OBD. From 2026-12-29 the board is a setting (GI_WICAN_BOARD, gi_board.py),
and it gives the chip that must answer and the reset that releases it: the watchdog reset on the
OBD (ESP32-C3) and on the WiCAN Pro (ESP32-S3). Measured on the Pro on 2026-12-29, its first take
(runs/pro_bringup_20261229): after --before no_reset, --after hard_reset left it in the ROM loader,
2 of 2, and --after watchdog_reset took it out. On Linux the open sets DTR and RTS, and no_reset
leaves DTR set; with both set, the Pro's reset circuit does not pull EN low, so the RTS pulse
resets nothing (from esptool's code). After --before default_reset the hard reset does work.

    python3.13 -B wican_rom.py check|release --out <record.json>

  check    the ROM check only: CHECK, on the WiCAN's port. Nothing resets the chip and no
           stub loads, so it answers only if the chip is in its ROM loader (the
           charge-interposer's own release check). An app that runs takes no input on the
           port, and esptool fails.
  release  the ROM check; if the chip answers as the board's, the board's release
           (release_opts), SETTLE_S, then the ROM check again, which must get no answer.

The port is the WiCAN's by-id link, resolved from GI_WICAN_DEVICE (its USB IDs) through
gi_serial with esptool=True. No device matching the IDs is "not on USB": nothing to release.
esptool is GI_ESPTOOL_ARGV at the pinned version (gi_esptool). The record keeps each call's
options, exit and output, with MACs masked. It is written for every outcome but a usage error.

Exit 0: not held (no answer, or not on USB), or held and released. 1: held, and still in
the ROM loader after the release (or the release failed). 2: refused, nothing reset: no board
named, esptool not usable, the WiCAN's IDs wrong or several devices matching, or a chip that
answered but is not the board's.

Tested by test_wican_rom.py against the stand-in esptool (_fake_esptool.py, its
FAKE_ESPTOOL_STATE) and the made-up serial devices (_fake_serial.py).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_board as GB    # noqa: E402
import gi_esptool as GE  # noqa: E402
import gi_serial as GS   # noqa: E402

CHECK = ["--before", "no_reset", "--after", "no_reset", "--no-stub", "--connect-attempts", "1", "chip_id"]
SETTLE_S = 3.0
CALL_TIMEOUT_S = 60
CHIP_RX = re.compile(r"^Chip is (\S+)", re.M)
MAC_RX = re.compile(r"([0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}")


def mask(text):
    return MAC_RX.sub("xx:xx:xx:xx:xx:xx", text or "")


def call(argv, port, opts, environ=None, timeout=CALL_TIMEOUT_S):
    """{"opts", "rc", "out"}: esptool on the port with opts; rc None when it could not run."""
    try:
        p = subprocess.run(list(argv) + ["--port", port] + list(opts), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           env=dict(os.environ if environ is None else environ, PYTHONIOENCODING="utf-8"))
        rc, out = p.returncode, p.stdout + p.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        rc, out = None, "%s: %s" % (type(e).__name__, e)
    return {"opts": " ".join(opts), "rc": rc, "out": mask(out)}


def chip_of(c):
    """The chip a call read (esptool's "Chip is ..." line) if it exited 0, else None."""
    m = CHIP_RX.search(c["out"]) if c["rc"] == 0 else None
    return m.group(1) if m else None


def release_opts(board):
    """esptool's options for the board's release (gi_board's facts)."""
    return ["--before", "no_reset", "--after", board["release"], "--no-stub", "chip_id"]


def run(op, environ=None, sleep=time.sleep):
    """(exit, record) of check or release."""
    environ = os.environ if environ is None else environ
    rec = {"tool": "wican_rom.py", "op": op, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "calls": [],
           "board": None, "held": None, "released": None}

    def done(code, detail):
        rec.update(exit=code, detail=detail)
        return code, rec
    try:
        board = GB.wican(environ)
        rec["board"] = board["board"]
        rec["esptool"] = GE.checked(environ)
        if not GS.present("wican", environ):
            rec["held"] = False
            return done(0, "the WiCAN is not on USB (no device matches GI_WICAN_DEVICE): nothing to release")
        port = GS.port("wican", environ, esptool=True)
    except (GB.Refused, GE.Refused, GS.Refused) as e:
        return done(2, "refused, nothing sent to the WiCAN: %s" % e)
    argv = rec["esptool"]["argv"]
    first = call(argv, port, CHECK, environ)
    rec["calls"].append(dict(first, what="check"))
    chip = chip_of(first)
    if chip is None:
        rec["held"] = False
        return done(0, "not in its ROM loader: the ROM check got no answer (esptool exit %s)" % first["rc"])
    if chip != board["chip"]:
        return done(2, "refused: the chip on the WiCAN's port answered as %s, not %s (%s): nothing reset"
                    % (chip, board["chip"], board["board"]))
    rec["held"] = True
    if op == "check":
        return done(0, "held: the chip (%s) answered its ROM loader with no reset and no stub" % chip)
    how = board["release"].replace("_", " ")
    rel = call(argv, port, release_opts(board), environ)
    rec["calls"].append(dict(rel, what="release"))
    seen = board["release_line"] in rel["out"]
    if rel["rc"] != 0 or not seen:
        rec["released"] = False
        return done(1, "held, and the %s failed (esptool exit %s, its line %r %s)"
                    % (how, rel["rc"], board["release_line"], "seen" if seen else "not seen"))
    sleep(SETTLE_S)
    after = call(argv, port, CHECK, environ)
    rec["calls"].append(dict(after, what="check after"))
    if chip_of(after) is not None:
        rec["released"] = False
        return done(1, "held, and still in its ROM loader after the %s: the ROM check "
                    "%.0f s after it got an answer" % (how, SETTLE_S))
    rec["released"] = True
    return done(0, "held in its ROM loader (%s answered with no reset and no stub); released by an esptool "
                "%s; the ROM check %.0f s after it got no answer (esptool exit %s)"
                % (chip, how, SETTLE_S, after["rc"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("op", choices=["check", "release"])
    ap.add_argument("--out", required=True, help="the record (JSON); refused if it exists")
    a = ap.parse_args(argv)
    if os.path.exists(a.out):
        print("refused: %s exists" % a.out)
        return 2
    code, rec = run(a.op)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
    for c in rec["calls"]:
        print("esptool %s: exit %s" % (c["opts"], c["rc"]))
    print("%s: %s" % ("PASS" if code == 0 else "FAIL" if code == 1 else "REFUSED", rec["detail"]))
    print("wrote %s" % a.out)
    return code


if __name__ == "__main__":
    sys.exit(main())
