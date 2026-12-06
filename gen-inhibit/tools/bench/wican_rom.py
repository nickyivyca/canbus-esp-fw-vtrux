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

    python3.13 -B wican_rom.py check|release --out <record.json>

  check    the ROM check only: CHECK, on the WiCAN's port. Nothing resets the chip and no
           stub loads, so it answers only if the chip is in its ROM loader (the
           charge-interposer's own release check). An app that runs takes no input on the
           port, and esptool fails.
  release  the ROM check; if the chip answers as an ESP32-C3, RELEASE (the watchdog reset),
           SETTLE_S, then the ROM check again, which must get no answer.

The port is the WiCAN's by-id link, resolved from GI_WICAN_DEVICE (its USB IDs) through
gi_serial with esptool=True. No device matching the IDs is "not on USB": nothing to release.
esptool is GI_ESPTOOL_ARGV at the pinned version (gi_esptool). The record keeps each call's
options, exit and output, with MACs masked. It is written for every outcome but a usage error.

Exit 0: not held (no answer, or not on USB), or held and released. 1: held, and still in
the ROM loader after RELEASE (or RELEASE failed). 2: refused, nothing reset: esptool not
usable, the WiCAN's IDs wrong or several devices matching, or a chip that answered but is
not an ESP32-C3.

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
import gi_esptool as GE  # noqa: E402
import gi_serial as GS   # noqa: E402

CHIP = "ESP32-C3"
CHECK = ["--before", "no_reset", "--after", "no_reset", "--no-stub", "--connect-attempts", "1", "chip_id"]
RELEASE = ["--before", "no_reset", "--after", "watchdog_reset", "--no-stub", "chip_id"]
WATCHDOG_LINE = "Hard resetting with a watchdog"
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


def run(op, environ=None, sleep=time.sleep):
    """(exit, record) of check or release."""
    environ = os.environ if environ is None else environ
    rec = {"tool": "wican_rom.py", "op": op, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "calls": [],
           "held": None, "released": None}

    def done(code, detail):
        rec.update(exit=code, detail=detail)
        return code, rec
    try:
        rec["esptool"] = GE.checked(environ)
        if not GS.present("wican", environ):
            rec["held"] = False
            return done(0, "the WiCAN is not on USB (no device matches GI_WICAN_DEVICE): nothing to release")
        port = GS.port("wican", environ, esptool=True)
    except (GE.Refused, GS.Refused) as e:
        return done(2, "refused, nothing sent to the WiCAN: %s" % e)
    argv = rec["esptool"]["argv"]
    first = call(argv, port, CHECK, environ)
    rec["calls"].append(dict(first, what="check"))
    chip = chip_of(first)
    if chip is None:
        rec["held"] = False
        return done(0, "not in its ROM loader: the ROM check got no answer (esptool exit %s)" % first["rc"])
    if chip != CHIP:
        return done(2, "refused: the chip on the WiCAN's port answered as %s, not %s: nothing reset" % (chip, CHIP))
    rec["held"] = True
    if op == "check":
        return done(0, "held: the chip (%s) answered its ROM loader with no reset and no stub" % chip)
    rel = call(argv, port, RELEASE, environ)
    rec["calls"].append(dict(rel, what="release"))
    if rel["rc"] != 0 or WATCHDOG_LINE not in rel["out"]:
        rec["released"] = False
        return done(1, "held, and the watchdog reset failed (esptool exit %s, watchdog line %s)"
                    % (rel["rc"], "seen" if WATCHDOG_LINE in rel["out"] else "not seen"))
    sleep(SETTLE_S)
    after = call(argv, port, CHECK, environ)
    rec["calls"].append(dict(after, what="check after"))
    if chip_of(after) is not None:
        rec["released"] = False
        return done(1, "held, and still in its ROM loader after the watchdog reset: the ROM check "
                    "%.0f s after it got an answer" % SETTLE_S)
    rec["released"] = True
    return done(0, "held in its ROM loader (%s answered with no reset and no stub); released by an esptool "
                "watchdog reset; the ROM check %.0f s after it got no answer (esptool exit %s)"
                % (chip, SETTLE_S, after["rc"]))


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
