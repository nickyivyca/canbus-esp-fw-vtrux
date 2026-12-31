"""WiCAN console capture that SURVIVES a chip reset: reopens the port and keeps logging.

Gen-inhibit tester, 2026-10-08, for the reset-rate measurement. The WiCAN's
only console is USB-Serial-JTAG (its USB serial number is its MAC; named by its USB
IDs in GI_WICAN_DEVICE and found through gi_serial and the core's serial_dev,
DEVICES-SPEC S1, 2026-11-12: ConsoleCapture takes the port it resolved, with no
default, never a tty name). That USB device resets with the chip, so the port drops
and re-enumerates, and serial_boot_log.py -- which opens once -- stops at the
drop and never sees the ROM banner ("rst:0x..") or a panic line that follows.
This class records the drop and the re-open as events and keeps reading.

WHAT A QUIET CONSOLE MEANS: NOTHING. The firmware turns logging off after
startup, there is no UART and no core dump, and a panic or brownout line races
the port dropping. So the capture is evidence only when it CATCHES something;
a reset is counted from the device's post-state, never from the console.
Whether this capture catches a ROM banner at all is measured by --selftest,
and that result bounds how much any later quiet console could ever mean.

THE CAPTURE IS THE PINNED CORE'S (the gen-inhibit reviewer's batch of 2026-12-03, group
(b) item 8): ConsoleCapture(port, baud) makes a vtrux_bench.console.Console, from the
checkout gi_core_pin checks for the "shared/bench" pin (tag 2026.12.04.2 onwards), with
redact_secrets.redact as its redact, plus banner_lines(). The read loop, the reopen every
50 ms, the events and pulse_rts are the core's; BANNER_RE, banner_lines, the redaction
patterns and selftest stay here. ConsoleCapture is a function that returns that object,
not a class: the pin is checked at the first call (gi_core_pin.Refused), not at import,
so importing this module needs no pin.

ATTACH WITHOUT RESET: Console opens the port with the core's
vtrux_bench.serial_open.open_quiet (on the C3, DTR and RTS drive reset/boot-select), as
serial_boot_log.py does through gi_serial.serial_open. Until
2026-11-11 DTR and RTS were deasserted before the open, which on Linux reset
the X2's S3 through the same USB-Serial-JTAG (not measured on the C3). Lines are redacted with redact_secrets before they are
kept, because the boot log prints the device's config including passwords.

  py -3.14 gen-inhibit/tools/bench/console_capture.py --selftest
      opens the WiCAN's console (GI_WICAN_DEVICE; refused, exit 2, without one),
      puts the WiCAN in mode 3, pulses RTS for 200 ms (esptool's
      USB-JTAG hard-reset timing), and reports: did the post-state show a reset
      (mode 0, tx_ok 0, drv null), did the port drop and come back, and did any
      ROM banner line arrive. Writes runs/console_selftest_<stamp>.json.
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from redact_secrets import redact                               # noqa: E402
import wican_console                                            # noqa: E402
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = gi_paths.runs()
BANNER_RE = re.compile(r"rst:0x[0-9a-fA-F]+|ESP-ROM|Brownout|Guru Meditation|"
                       r"panic|abort\(\)|Backtrace|boot:0x", re.I)


_CLASS = []     # the capture class, made once from the pinned Console


def pinned_console():
    """shared/bench's vtrux_bench.console.Console, from the checkout gi_core_pin checks
    (gi_core_pin.Refused if the pin is wrong)."""
    import gi_core_pin
    gi_core_pin.use_bench()
    from vtrux_bench.console import Console
    return Console


def capture_class():
    """The pinned Console with redact_secrets.redact and banner_lines()."""
    if not _CLASS:
        Console = pinned_console()

        class Capture(Console):
            """Reads the port; on any serial error closes and reopens it (the core's)."""

            def __init__(self, port, baud=115200):
                super().__init__(port, baud, redact=redact)

            def banner_lines(self, t_from=None, t_to=None):
                return [(t, x) for t, x in self.lines_between(t_from, t_to) if BANNER_RE.search(x)]

        Capture.__name__ = Capture.__qualname__ = "ConsoleCapture"
        _CLASS.append(Capture)
    return _CLASS[0]


def ConsoleCapture(port, baud=115200, whose="wican"):
    """A started-later daemon thread reading port: the pinned Console (module docstring).
    .lines and .events are [(perf_counter, text)]; .stop_flag, .lock, .pulse_rts(seconds)
    and .stop() are the core's; .banner_lines(t_from, t_to) is this module's. The WiCAN OBD's
    console is refused, exit 2, unless the user has lifted the limit (wican_console.py); whose="x2"
    for the X2's."""
    wican_console.check_raw(whose)
    return capture_class()(port, baud)


def selftest():
    import lowid_flood_skip_bench as LF
    import gi_serial as GS
    stamp = time.strftime("%Y%m%dT%H%M%S")
    try:
        dev = GS.resolve("wican")     # its port by its USB IDs (DEVICES-SPEC S1, 2026-11-12)
    except GS.Refused as e:
        print("REFUSED: %s (nothing run, no record)" % e)
        return 2
    rec = {"when": stamp, "what": "deliberate reset: RTS 200 ms with DTR low",
           "port": dev["port"], "serial_device": dev}
    p = LF.page()
    if p is None or p.get("mode") != 0:
        print("FAIL: device must be in mode 0")
        return 1
    cc = ConsoleCapture(dev["port"])
    cc.start()
    time.sleep(1.5)
    LF.dev_post("/gen_inhibit_set?mode=3")
    time.sleep(1.5)
    before = LF.page()
    rec["before"] = {k: (before or {}).get(k) for k in ("mode", "tx_ok")}
    rec["before"]["drv_null"] = (before or {}).get("drv") is None
    t_pulse = time.perf_counter()
    rec["pulsed"] = cc.pulse_rts(0.2)
    after = None
    t_end = time.perf_counter() + 25.0
    while time.perf_counter() < t_end:
        time.sleep(1.0)
        after = LF.page()
        if after is not None and time.perf_counter() - t_pulse > 4.0:
            break
    time.sleep(2.0)
    cc.stop_flag.set()
    cc.join(timeout=3.0)
    rec["after"] = {k: (after or {}).get(k) for k in ("mode", "tx_ok")}
    rec["after"]["drv_null"] = (after or {}).get("drv") is None
    reset = (after is not None and after.get("mode") == 0
             and (after.get("tx_ok") or 0) <= (rec["before"].get("tx_ok") or 0)
             and after.get("drv") is None)
    rec["reset_by_post_state"] = bool(reset)
    rec["port_events_rel_pulse_s"] = [(round(t - t_pulse, 3), e)
                                      for t, e in cc.events]
    rec["banner_lines_rel_pulse_s"] = [(round(t - t_pulse, 3), x)
                                       for t, x in cc.banner_lines(t_pulse)]
    rec["all_lines_after_pulse"] = sum(1 for t, _ in cc.lines if t >= t_pulse)
    try:
        LF.dev_post("/gen_inhibit_set?mode=0")
    except Exception:
        pass
    print(json.dumps({k: rec[k] for k in ("before", "after",
                                          "reset_by_post_state",
                                          "port_events_rel_pulse_s",
                                          "all_lines_after_pulse")}, indent=1))
    for t, x in rec["banner_lines_rel_pulse_s"][:12]:
        print("  banner %+.3f  %s" % (t, x[:110]))
    os.makedirs(RUNS, exist_ok=True)
    path = os.path.join(RUNS, "console_selftest_%s.json" % stamp)
    with open(path, "x", encoding="ascii", errors="replace") as fh:
        json.dump(rec, fh, indent=1)
    print("wrote", path)
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    sys.exit(selftest() if a.selftest else 0)
