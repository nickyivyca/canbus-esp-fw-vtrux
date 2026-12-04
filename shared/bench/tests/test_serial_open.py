"""Tests of the no-reset serial open (vtrux_bench.serial_open). No hardware, no
pyserial: stand-in serial modules.

    python -B shared/bench/tests/test_serial_open.py            every test
    python -B shared/bench/tests/test_serial_open.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_serial_open.py NAME...     some tests

Written from the measured facts in serial_open.py's docstring, and taken from
the charge-interposer's serial_open_test.py (order-posix, order-nt,
lines-low) and gen-inhibit's test_serial_noreset.py (the line model):

  test_order_posix  Linux: open() with pyserial's defaults, then RTS low, then
                    DTR low; nothing set before the open; ORDER["posix"]
  test_order_nt     Windows: DTR low, RTS low, then open(), and nothing after
                    it; ORDER["nt"]
  test_lines_low    both systems leave the port open with DTR and RTS low,
                    and the port, baud rate and timeout set as given
  test_defaults     115200 baud and a 0.1 s timeout when none are given
  test_system       system() follows os.name (this host's, and stand-ins of
                    "nt", "posix" and another name), and a name given wins
  test_no_reset     on a model of the chip's lines (RTS asserted while DTR is
                    not is a reset; on Linux the kernel asserts both at the
                    open and pyserial then writes DTR, then RTS; on Windows
                    both take their set values at the open), open_quiet passes
                    through no reset on either system; the control: the model
                    sees the reset of the old form (both preset low) on Linux

The call sites and the scan for a bare serial.Serial() with lines preset are
each project's, not this file's.

A mutant is a text edit of serial_open.py's source, executed into the module;
an edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench import serial_open as SO          # noqa: E402

SRC = SO.__file__
RESET = (False, True)       # (dtr, rts): RTS asserted, DTR not


class FakePort:
    """Records each line change as ("pre"|"post", name, value), and open()."""

    def __init__(self, *a, **k):
        object.__setattr__(self, "events", [])
        object.__setattr__(self, "is_open", False)
        object.__setattr__(self, "lines", {"dtr": True, "rts": True})
        if a or k.get("port"):
            self.open()

    def __setattr__(self, name, value):
        if name in ("dtr", "rts"):
            self.events.append(("post" if self.is_open else "pre", name, value))
            self.lines[name] = value
            return
        object.__setattr__(self, name, value)

    def __getattr__(self, name):
        if name in ("dtr", "rts"):
            return self.lines[name]
        raise AttributeError(name)

    def open(self):
        object.__setattr__(self, "is_open", True)
        self.events.append(("open",))


RECORDING = types.SimpleNamespace(Serial=FakePort)


def model(os_name):
    """(a stand-in serial module, the list of (dtr, rts) states the chip sees)
    for one port on the model in this file's docstring."""
    seen = []

    class Serial:
        def __init__(self, port=None, **kw):
            self.port = port
            self._dtr = self._rts = True          # pyserial's defaults
            self.is_open = False
            if port is not None:
                self.open()

        @property
        def dtr(self):
            return self._dtr

        @dtr.setter
        def dtr(self, v):
            self._dtr = bool(v)
            if self.is_open:
                seen.append((self._dtr, seen[-1][1]))

        @property
        def rts(self):
            return self._rts

        @rts.setter
        def rts(self, v):
            self._rts = bool(v)
            if self.is_open:
                seen.append((seen[-1][0], self._rts))

        def open(self):
            if os_name == "nt":
                seen.append((self._dtr, self._rts))
            else:
                seen.append((True, True))              # the kernel asserts both
                seen.append((self._dtr, True))         # pyserial's posix open(): DTR,
                seen.append((self._dtr, self._rts))    # then RTS
            self.is_open = True

    return types.SimpleNamespace(Serial=Serial), seen


def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def test_order_posix():
    s = SO.open_quiet("/dev/x", 115200, 0.2, serial_mod=RECORDING, os_name="posix")
    want = [("open",), ("post", "rts", False), ("post", "dtr", False)]
    check(s.events == want, "posix: %r, want %r" % (s.events, want))
    check(SO.ORDER["posix"] == want, "ORDER['posix'] is %r" % (SO.ORDER["posix"],))


def test_order_nt():
    s = SO.open_quiet("COM3", 115200, 0.2, serial_mod=RECORDING, os_name="nt")
    want = [("pre", "dtr", False), ("pre", "rts", False), ("open",)]
    check(s.events == want, "nt: %r, want %r" % (s.events, want))
    check(SO.ORDER["nt"] == want, "ORDER['nt'] is %r" % (SO.ORDER["nt"],))


def test_lines_low():
    for name in ("posix", "nt"):
        s = SO.open_quiet("p", 57600, 0.3, serial_mod=RECORDING, os_name=name)
        check(s.is_open and s.lines == {"dtr": False, "rts": False},
              "%s: open %s, lines %r" % (name, s.is_open, s.lines))
        check((s.port, s.baudrate, s.timeout) == ("p", 57600, 0.3),
              "%s: port, baud rate and timeout %r" % (name, (s.port, s.baudrate, s.timeout)))


def test_defaults():
    s = SO.open_quiet("p", serial_mod=RECORDING, os_name="posix")
    check((s.baudrate, s.timeout) == (115200, 0.1), "defaults %r" % ((s.baudrate, s.timeout),))


def test_system():
    check(SO.system("nt") == "nt" and SO.system("posix") == "posix", "a name given does not win")
    want = "nt" if os.name == "nt" else "posix"
    check(SO.system() == want, "system() is %r on os.name %r" % (SO.system(), os.name))
    real = SO.os
    try:
        for name, want in (("nt", "nt"), ("posix", "posix"), ("java", "posix")):
            SO.os = types.SimpleNamespace(name=name)
            check(SO.system() == want, "system() is %r on a stand-in os.name %r" % (SO.system(), name))
    finally:
        SO.os = real


def test_no_reset():
    for name in ("posix", "nt"):
        mod, seen = model(name)
        SO.open_quiet("p", serial_mod=mod, os_name=name)
        check(RESET not in seen, "%s: the chip sees a reset: %r" % (name, seen))
        check(seen[-1] == (False, False), "%s: the lines end %r" % (name, seen[-1]))
    mod, seen = model("posix")
    s = mod.Serial()
    s.port = "p"
    s.dtr = False
    s.rts = False
    s.open()
    check(RESET in seen, "control: the model does not see the old form's reset on Linux: %r" % seen)


TESTS = [test_order_posix, test_order_nt, test_lines_low, test_defaults, test_system,
         test_no_reset]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), SO.__dict__)


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


POSIX_BODY = ("        s.open()            # the kernel asserts both lines: no reset\n"
              "        s.rts = False       # RTS first: DTR asserted with RTS clear is no reset\n"
              "        s.dtr = False\n")

MUTANTS = {
    "test_order_posix": [
        ("the Windows order everywhere", _edit('    if system(os_name) == "nt":', "    if True:")),
        ("DTR before RTS on Linux",
         _edit(POSIX_BODY, "        s.open()\n        s.dtr = False\n        s.rts = False\n")),
        ("ORDER's posix row wrong",
         _edit('    "posix": [("open",), ("post", "rts", False), ("post", "dtr", False)],',
               '    "posix": [("open",), ("post", "dtr", False), ("post", "rts", False)],')),
    ],
    "test_order_nt": [
        ("the Linux order everywhere", _edit('    if system(os_name) == "nt":', "    if False:")),
        ("gen-inhibit's second writes after open() on Windows",
         _edit("        s.rts = False\n        s.open()\n",
               "        s.rts = False\n        s.open()\n        s.dtr = False\n        s.rts = False\n")),
        ("ORDER's nt row wrong",
         _edit('    "nt": [("pre", "dtr", False), ("pre", "rts", False), ("open",)],',
               '    "nt": [("open",), ("post", "dtr", False), ("post", "rts", False)],')),
    ],
    "test_lines_low": [
        ("DTR left high on Linux",
         _edit(POSIX_BODY, "        s.open()\n        s.rts = False\n")),
        ("the timeout not set",
         _edit("    s.port, s.baudrate, s.timeout = port, baudrate, timeout",
               "    s.port, s.baudrate = port, baudrate")),
    ],
    "test_defaults": [
        ("pyserial's 9600 baud by default",
         _edit("def open_quiet(port, baudrate=115200,", "def open_quiet(port, baudrate=9600,")),
        ("no timeout by default",
         _edit("timeout=0.1, serial_mod=None,", "timeout=None, serial_mod=None,")),
    ],
    "test_system": [
        ("the name given ignored",
         _edit('    return name or ("nt" if os.name == "nt" else "posix")',
               '    return "nt" if os.name == "nt" else "posix"')),
        ("always posix",
         _edit('    return name or ("nt" if os.name == "nt" else "posix")',
               '    return name or "posix"')),
    ],
    "test_no_reset": [
        ("both preset low on Linux too", _edit('    if system(os_name) == "nt":', "    if True:")),
        ("RTS cleared after DTR on Linux",
         _edit(POSIX_BODY, "        s.open()\n        s.dtr = False\n        s.rts = False\n")),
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
                print("FAIL  %-18s %-48s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-18s %-48s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"))
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
