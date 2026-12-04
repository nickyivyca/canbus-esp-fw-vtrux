"""Tests of the console capture that keeps reading across a reset
(vtrux_bench.console). No hardware, no pyserial: a stand-in serial module
whose ports play a script.

    python -B shared/bench/tests/test_console.py            every test
    python -B shared/bench/tests/test_console.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_console.py NAME...     some tests

Taken from gen-inhibit's console_capture.ConsoleCapture, whose behaviour
moved here:

  test_lines        lines split across reads, "\\r" removed, redact applied
                    before a line is kept, sink given each kept line with its
                    time, a partial line at the end dropped, clock() times
  test_reset        a read error is recorded as "lost: <type>", the port is
                    closed and reopened, failed opens retried every 50 ms,
                    "reopened" recorded, and lines after the reset kept
  test_quiet_open   every open, the first and each reopen, goes through
                    serial_open.open_quiet: port, baud rate and a 0.1 s
                    timeout, and the line order of serial_open.ORDER on each
                    system
  test_between      lines_between's bounds are inclusive; None is open
  test_pulse_rts    esptool's USB-Serial-JTAG reset with each line written
                    again, the sleep given, an event; False with no port
  test_stop         a running capture stops, its thread ends and its port is
                    closed

A mutant is a text edit of console.py's source, executed into the module; an
edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench import console as C            # noqa: E402
from vtrux_bench import serial_open as SO       # noqa: E402

SRC = C.__file__


class SerialException(Exception):
    pass


class FakePort:
    """A port of World: records each line change as ("pre"|"post", name, value)
    and open(); plays its part of the script on read()."""

    def __init__(self, world):
        object.__setattr__(self, "world", world)
        object.__setattr__(self, "events", [])
        object.__setattr__(self, "is_open", False)
        object.__setattr__(self, "closed", False)
        object.__setattr__(self, "reads", None)

    def __setattr__(self, k, v):
        if k in ("dtr", "rts"):
            self.events.append(("post" if self.is_open else "pre", k, v))
            self.world.writes.append((k, v))
        object.__setattr__(self, k, v)

    def open(self):
        self.events.append(("open",))
        step = self.world.opens.pop(0) if self.world.opens else None
        if step is None:
            raise SerialException("no such device")
        object.__setattr__(self, "reads", list(step))
        object.__setattr__(self, "is_open", True)
        self.world.ports.append(self)

    def read(self, n):
        if not self.reads:
            if self.world.stop_when_done and self.world.console is not None:
                self.world.console.stop_flag.set()
            return b""
        x = self.reads.pop(0)
        if isinstance(x, BaseException):
            raise x
        return x

    def close(self):
        object.__setattr__(self, "closed", True)


class World:
    """A stand-in serial module. opens: one item per open() call, None for an
    open that fails, else the list of what each read() gives (bytes, or an
    exception to raise). When a port's reads run out, the console is stopped
    (stop_when_done), else each read gives b""."""

    def __init__(self, opens, stop_when_done=True):
        self.opens = list(opens)
        self.ports = []
        self.writes = []
        self.console = None
        self.stop_when_done = stop_when_done

    def Serial(self, *a, **k):
        return FakePort(self)


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 1.0
        return self.t


def make(world, **kw):
    sleeps = []
    kw.setdefault("clock", Clock())
    kw.setdefault("sleep", sleeps.append)
    c = C.Console("PORT", serial_mod=world, os_name=kw.pop("os_name", "posix"), **kw)
    world.console = c
    return c, sleeps


def drive(c, timeout=5.0):
    c.start()
    c.join(timeout)
    if c.is_alive():
        c.stop_flag.set()
        c.join(1.0)
        raise AssertionError("the capture did not end within %.0f s" % timeout)


def check(ok, what):
    if not ok:
        raise AssertionError(what)


# ---- tests --------------------------------------------------------------

def test_lines():
    w = World([[b"hello wor", b"ld\r\nline2\n", b"pw=secret\n", b"partial"]])
    sunk = []
    c, _ = make(w, redact=lambda s: s.replace("secret", "***"),
                sink=lambda t, x: sunk.append((t, x)))
    drive(c)
    texts = [x for _t, x in c.lines]
    check(texts == ["hello world", "line2", "pw=***"], "lines %r" % texts)
    check(sunk == c.lines, "sink got %r, kept %r" % (sunk, c.lines))
    ts = [t for t, _x in c.lines]
    check(ts == sorted(ts) and len(set(ts)) == 3 and all(t == int(t) for t in ts),
          "times not from clock(): %r" % ts)


def test_reset():
    w = World([[b"before\n", SerialException("gone")], None, None, [b"rst:0x15 (x)\n"]])
    c, sleeps = make(w)
    drive(c)
    what = [e for _t, e in c.events]
    check(what == ["open", "lost: SerialException", "reopened"], "events %r" % what)
    check([x for _t, x in c.lines] == ["before", "rst:0x15 (x)"], "lines %r" % c.lines)
    check(sleeps == [0.05, 0.05], "failed opens retried after %r" % sleeps)
    check(w.ports[0].closed, "the lost port was not closed")
    check(w.ports[-1].closed, "the last port was not closed at the end")


def test_quiet_open():
    for name in ("posix", "nt"):
        w = World([[SerialException("drop")], [b"x\n"]])
        c, _ = make(w, os_name=name)
        drive(c)
        check(len(w.ports) == 2, "%s: %d ports opened, not 2" % (name, len(w.ports)))
        for p in w.ports:
            check(p.events == SO.ORDER[name], "%s: line changes %r, not %r"
                  % (name, p.events, SO.ORDER[name]))
            check((p.port, p.baudrate, p.timeout) == ("PORT", 115200, 0.1),
                  "%s: opened as %r" % (name, (p.port, p.baudrate, p.timeout)))
            check(p.dtr is False and p.rts is False, "%s: lines not left low" % name)


def test_between():
    c, _ = make(World([]))
    c.lines = [(1.0, "a"), (2.0, "b"), (3.0, "c")]
    check(c.lines_between(2.0, 3.0) == [(2.0, "b"), (3.0, "c")], "bounds not inclusive")
    check(c.lines_between(None, 1.0) == [(1.0, "a")], "None start not open")
    check(c.lines_between(3.0) == [(3.0, "c")], "None end not open")


def test_pulse_rts():
    w = World([])
    c, sleeps = make(w)
    check(c.pulse_rts() is False, "a pulse with no port did not give False")
    c.ser = FakePort(w)
    calls = []
    c.sleep = lambda s: (calls.append(s), w.writes.append(("sleep", s)))
    check(c.pulse_rts(0.3) is True, "the pulse did not give True")
    check(w.writes == [("dtr", False), ("rts", True), ("dtr", False), ("rts", True),
                       ("sleep", 0.3), ("rts", False), ("dtr", False), ("rts", False)],
          "line writes %r" % w.writes)
    check([e for _t, e in c.events] == ["rts pulsed 0.300 s (dtr low, rts re-written)"],
          "events %r" % c.events)


def test_stop():
    w = World([[]], stop_when_done=False)
    c, _ = make(w)
    c.start()
    try:
        for _ in range(200):
            if w.ports:
                break
            c.join(0.01)
        check(w.ports, "the capture never opened its port")
        c.stop(timeout=3.0)
        check(not c.is_alive(), "the thread still runs after stop()")
        check(w.ports[0].closed and c.ser is None, "the port was not closed")
    finally:
        c.stop_flag.set()           # a mutant's thread must not run on
        c.join(1.0)


TESTS = [test_lines, test_reset, test_quiet_open, test_between, test_pulse_rts, test_stop]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), C.__dict__)


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


MUTANTS = {
    "test_lines": [
        ("redact not applied", _edit("        if self.redact is not None:\n",
                                     "        if False:\n")),
        ("redact after the line is kept",
         _edit("            self.lines.append((t, text))",
               "            self.lines.append((t, raw.decode(\"latin-1\").rstrip(\"\\r\")))")),
        ("\\r kept", _edit('        text = raw.decode("latin-1").rstrip("\\r")',
                           '        text = raw.decode("latin-1")')),
        ("no sink", _edit("        if self.sink is not None:\n", "        if False:\n")),
        ("a partial line kept at the end", _edit("        self._close()\n\n    def lines_between",
                                                 "        if pending:\n            self._keep(pending)\n"
                                                 "        self._close()\n\n    def lines_between")),
    ],
    "test_reset": [
        ("a read error ends the capture", _edit('                self._ev("lost: %s" % type(e).__name__)\n'
                                                "                self._close()\n                continue",
                                                '                self._ev("lost: %s" % type(e).__name__)\n'
                                                "                break")),
        ("reopen every 0.5 s", _edit("REOPEN_S = 0.05", "REOPEN_S = 0.5")),
        ("every open called open", _edit('                self._ev("open" if first else "reopened")',
                                         '                self._ev("open")')),
        ("the lost port left open", _edit("            try:\n                s.close()",
                                          "            try:\n                pass")),
    ],
    "test_quiet_open": [
        ("lines preset low before the open on every system",
         _edit("        return serial_open.open_quiet(self.port, self.baud, READ_TIMEOUT_S,\n"
               "                                      serial_mod=self.serial_mod, os_name=self.os_name)",
               "        s = self.serial_mod.Serial()\n"
               "        s.port, s.baudrate, s.timeout = self.port, self.baud, READ_TIMEOUT_S\n"
               "        s.dtr = False\n        s.rts = False\n        s.open()\n        return s")),
        ("pyserial's default timeout", _edit("READ_TIMEOUT_S = 0.1", "READ_TIMEOUT_S = None")),
    ],
    "test_between": [
        ("bounds exclusive", _edit("if (t0 is None or t >= t0) and (t1 is None or t <= t1)]",
                                   "if (t0 is None or t > t0) and (t1 is None or t < t1)]")),
    ],
    "test_pulse_rts": [
        ("a bare RTS pulse", _edit("        s.dtr = False\n        s.rts = True\n        s.dtr = False\n"
                                   "        s.rts = True\n", "        s.rts = True\n")),
        ("no hold", _edit("        self.sleep(seconds)\n", "")),
        ("no event", _edit('        self._ev("rts pulsed %.3f s (dtr low, rts re-written)" % seconds)\n',
                           "")),
    ],
    "test_stop": [
        ("stop does not stop", _edit("        self.stop_flag.set()\n        if self.is_alive():",
                                     "        if self.is_alive():")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""))
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-18s %-44s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-18s %-44s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"))
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
