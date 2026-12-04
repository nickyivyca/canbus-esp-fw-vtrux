"""A serial console capture that keeps reading across a chip reset (toolkit
item 4; the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 8,
read by the charge-interposer reviewer; gen-inhibit tester, 2026-12-04).

Moved from gen-inhibit's console_capture.ConsoleCapture. An ESP32's
USB-Serial-JTAG console resets with the chip: the port drops and
re-enumerates, and a reader that opens once stops at the drop and never
sees the ROM banner or a panic line after it. Console records the drop and
each reopen as events and keeps reading.

  Console(port, baud=115200, redact=None, sink=None, serial_mod=None,
          os_name=None, clock=time.perf_counter, sleep=time.sleep)
        a daemon thread. Each open goes through serial_open.open_quiet
        (no reset: the lines are set in the order that does not reset the
        chip on this system), with a 0.1 s read timeout. On any error from
        the open it tries again every REOPEN_S (50 ms; the charge-interposer
        reviewer, 2026-12-03: it suits the X2 too); on any error from a read
        it records "lost: <error type>", closes the port and reopens it.
  .lines   [(t, text)]: each line, split on "\\n", decoded as latin-1, a
           trailing "\\r" removed, then passed through redact(text) when
           given, before it is kept. A partial line at stop() is dropped.
  .events  [(t, what)]: "open", "lost: <type>", "reopened",
           "rts pulsed <s> s (dtr low, rts re-written)".
           Both lists carry clock() times (perf_counter by default),
           rounded to 0.1 ms, and are guarded by .lock.
  sink(t, text)
        when given, gets each kept line as it is kept, for a caller that
        writes its own files (the charge-interposer's log and its stamped
        copy).
  lines_between(t0=None, t1=None) -> the lines with t0 <= t <= t1.
  pulse_rts(seconds=0.2) -> True, or False with no port open
        a deliberate reset: esptool's USB-Serial-JTAG hard reset, DTR low
        and RTS high for `seconds`, each line written again, since on
        Windows a DTR change reaches the device only when RTS is next
        written (a bare RTS pulse did not reset the chip, gen-inhibit,
        2026-10-08). Recorded as an event.
  stop(timeout=3.0)
        sets .stop_flag, joins the thread and closes the port.

What a quiet console means is the caller's: a console that catches nothing
proves nothing. Each project keeps its own line patterns (banners, diag
lines) and its redaction patterns.

Proof by running: tests/test_console.py.
"""

import threading
import time

from . import serial_open

REOPEN_S = 0.05
READ_TIMEOUT_S = 0.1
READ_SIZE = 4096


class Console(threading.Thread):
    """Reads the port; on any serial error closes and reopens it."""

    def __init__(self, port, baud=115200, redact=None, sink=None, serial_mod=None,
                 os_name=None, clock=time.perf_counter, sleep=time.sleep):
        super().__init__(daemon=True)
        self.port, self.baud = port, baud
        self.redact, self.sink = redact, sink
        self.serial_mod, self.os_name = serial_mod, os_name
        self.clock, self.sleep = clock, sleep
        self.stop_flag = threading.Event()
        self.lines = []        # (t, text)
        self.events = []       # (t, what)
        self.lock = threading.Lock()
        self.ser = None

    def _now(self):
        return round(self.clock(), 4)

    def _open(self):
        return serial_open.open_quiet(self.port, self.baud, READ_TIMEOUT_S,
                                      serial_mod=self.serial_mod, os_name=self.os_name)

    def _ev(self, what):
        with self.lock:
            self.events.append((self._now(), what))

    def _close(self):
        s, self.ser = self.ser, None
        if s is not None:
            try:
                s.close()
            except Exception:
                pass

    def pulse_rts(self, seconds=0.2):
        """Deliberate reset (esptool's USB-Serial-JTAG hard reset)."""
        s = self.ser
        if s is None:
            return False
        s.dtr = False
        s.rts = True
        s.dtr = False
        s.rts = True
        self.sleep(seconds)
        s.rts = False
        s.dtr = False
        s.rts = False
        self._ev("rts pulsed %.3f s (dtr low, rts re-written)" % seconds)
        return True

    def _keep(self, raw):
        text = raw.decode("latin-1").rstrip("\r")
        if self.redact is not None:
            text = self.redact(text)
        t = self._now()
        with self.lock:
            self.lines.append((t, text))
        if self.sink is not None:
            self.sink(t, text)

    def run(self):
        pending = b""
        first = True
        while not self.stop_flag.is_set():
            if self.ser is None:
                try:
                    self.ser = self._open()
                except Exception:
                    self.sleep(REOPEN_S)
                    continue
                self._ev("open" if first else "reopened")
                first = False
            try:
                chunk = self.ser.read(READ_SIZE)
            except Exception as e:
                self._ev("lost: %s" % type(e).__name__)
                self._close()
                continue
            if not chunk:
                continue
            pending += chunk
            while b"\n" in pending:
                raw, pending = pending.split(b"\n", 1)
                self._keep(raw)
        self._close()

    def lines_between(self, t0=None, t1=None):
        with self.lock:
            return [(t, x) for t, x in self.lines
                    if (t0 is None or t >= t0) and (t1 is None or t <= t1)]

    def stop(self, timeout=3.0):
        self.stop_flag.set()
        if self.is_alive():
            self.join(timeout)
        if not self.is_alive():
            self._close()
