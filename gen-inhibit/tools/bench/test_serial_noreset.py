#!/usr/bin/env python3
"""Tests for every gen-inhibit tool that opens an ESP32 USB-Serial-JTAG console, against a
model of the DTR and RTS lines. No hardware, no pyserial: a stand-in `serial` module.

    python3.13 -B gen-inhibit/tools/bench/test_serial_noreset.py [--can-fail]

Gen-inhibit tester, 2026-11-11, for the gen-inhibit reviewer's condition of the first
gen-inhibit bench run on madhouse-debian: every gen-inhibit X2 serial open uses a
no-reset form on Linux, with a test that catches the old order.

THE OPEN IS THE PINNED CORE'S (the gen-inhibit reviewer's batch of 2026-12-03, group (b)
item 5): vtrux_bench.serial_open.open_quiet, from shared/bench tag 2026.12.04, which a tool
takes through gi_serial.serial_open(). It replaced gen-inhibit's serial_noreset.py, and its
docstring has the measurement. shared/bench's tests/test_serial_open.py tests open_quiet
itself; this file keeps what stays gen-inhibit's: the list of the call sites (SITES), each
site's open on the model, and the scan. On Windows open_quiet makes the charge-interposer's
measured calls, DTR low, RTS low, then open() (NT_OPS); serial_noreset.py also set both lines
low a second time after the open, and that is dropped (the gen-inhibit reviewer, 2026-12-03).

THE SCAN (scan()): no gen-inhibit tool or test helper opens a port with pyserial itself
(a call of serial.Serial() or serial_for_url(), the form that presets the lines and resets
on Linux), and every file that calls open_quiet, or imports the core's vtrux_bench.console
(whose Console opens with open_quiet), is in SITES, so its open is checked here.
Test files, mutant runners and _fake_* files are not scanned. Planted files show it can fail.
console_capture.ConsoleCapture is the core's Console from shared/bench tag 2026.12.04.2 (group
(b) item 8): its _open is the core's, checked here through ConsoleCapture("P")._open().

THE MODEL (the chip's side of one port). While the port is open, RTS asserted with DTR
not asserted holds the chip in reset; every state the lines pass through is kept, and a
reset is any such state. Opening on Linux: the kernel asserts both lines, then pyserial's
posix open() writes the configured DTR, then the configured RTS. Opening on Windows: both
lines take the configured values at the open. Closing drops both lines together. The
controls show that the model sees the old form's reset on Linux, does not see one on
Windows, and sees the wrong order of the second measured form.

The tools: x2_jammer.Console._open and x2_pins_noreset_check.read_serial (the X2), and
console_capture.ConsoleCapture._open and serial_boot_log.open_port (the WiCAN's C3, the
same USB-Serial-JTAG). Each must open on Linux with no reset, leave both lines deasserted,
and on Windows make exactly NT_OPS. python-can's slcan (B22's
`e4_device_calibration.py --flood-slcan`), whose open is python-can's, must open with
pyserial's defaults on Linux: no reset. x2_hold.py and x2_flash_custody.py open the port
only through esptool, which opens it with pyserial's defaults; they are not run here.

The modules are imported with REVERSE_IT_DIR pointed at a made-up root in this run's
scratch folder (they resolve runs/ at import), never the real one.

--can-fail runs test_serial_noreset_mutants.py.
"""
import ast
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

if "--can-fail" in sys.argv[1:]:
    import subprocess
    sys.exit(subprocess.call([sys.executable, "-B", os.path.join(HERE, "test_serial_noreset_mutants.py")]))

import gi_paths  # noqa: E402  scratch/ folders

ROOT = gi_paths.scratch("serial_noreset")          # removed at exit, pass or fail
for sub in ("canre", "projects"):
    os.makedirs(os.path.join(ROOT, sub), exist_ok=True)
os.environ["REVERSE_IT_DIR"] = ROOT                 # a made-up root: the modules resolve runs/ at import
os.environ.pop("GI_RUNS_DIR", None)
os.environ["GI_WICAN_BOARD"] = "wican_pro"         # made up: the OBD's console is refused (wican_console.py)

import gi_serial as GS                              # noqa: E402
import x2_jammer                                    # noqa: E402
import x2_pins_noreset_check                        # noqa: E402
import console_capture                              # noqa: E402
import serial_boot_log                              # noqa: E402

try:
    SO = GS.serial_open()                           # the pinned core's vtrux_bench.serial_open
except GS.Refused as e:
    SO, SO_REFUSED = None, str(e)
else:
    SO_REFUSED = None
    if getattr(SO, "__name__", None) != "vtrux_bench.serial_open" or not hasattr(SO, "open_quiet"):
        SO, SO_REFUSED = None, "gi_serial.serial_open() gave %r, not vtrux_bench.serial_open" % (SO,)

FAILS = []
OKS = [0]
RESET = (False, True)       # (dtr, rts): RTS asserted, DTR not
# Every file that opens a console with open_quiet, itself or through the core's Console
# (console_capture), and where its open is checked here.
SITES = {
    "tools/bench/x2_jammer.py": "x2_jammer.Console._open",
    "tools/bench/x2_pins_noreset_check.py": "x2_pins_noreset_check.read_serial",
    "tools/bench/console_capture.py": "console_capture.ConsoleCapture._open",
    "tools/bench/serial_boot_log.py": "serial_boot_log.open_port",
}
NT_OPS = [("dtr", False, False), ("rts", False, False), ("open",)]     # open_quiet on Windows


def check(label, ok, detail=""):
    if ok:
        OKS[0] += 1
        print("  ok   %s" % label)
    else:
        FAILS.append(label)
        print("  FAIL %s  %s" % (label, detail))


class Lines:
    """The chip's view of one port's DTR and RTS (the module docstring)."""

    def __init__(self, os_name):
        self.os_name, self.state, self.history, self.ops = os_name, None, [], []

    def put(self, dtr, rts):
        self.state = (dtr, rts)
        self.history.append(self.state)

    def resets(self):
        return sum(1 for s in self.history if s == RESET)


def fake_serial(lines):
    """A stand-in for the pyserial module, every port on `lines`."""

    class SerialException(Exception):
        pass

    class Serial:
        def __init__(self, port=None, baudrate=9600, timeout=None, do_not_open=False, **kw):
            self.port, self.baudrate, self.timeout = port, baudrate, timeout
            self._dtr = self._rts = True        # pyserial's defaults
            self.is_open = False
            if port is not None and not do_not_open:
                self.open()

        @property
        def dtr(self):
            return self._dtr

        @dtr.setter
        def dtr(self, v):
            self._dtr = bool(v)
            lines.ops.append(("dtr", bool(v), self.is_open))
            if self.is_open:
                lines.put(self._dtr, lines.state[1])

        @property
        def rts(self):
            return self._rts

        @rts.setter
        def rts(self, v):
            self._rts = bool(v)
            lines.ops.append(("rts", bool(v), self.is_open))
            if self.is_open:
                lines.put(lines.state[0], self._rts)

        def open(self):
            lines.ops.append(("open",))
            if lines.os_name == "nt":
                lines.put(self._dtr, self._rts)     # both take the configured values at the open
            else:
                lines.put(True, True)               # the kernel asserts both
                lines.put(self._dtr, True)          # pyserial's posix open(): DTR first,
                lines.put(self._dtr, self._rts)     # then RTS
            self.is_open = True

        def close(self):
            if self.is_open:
                lines.ops.append(("close",))
                lines.put(False, False)             # both dropped together
            self.is_open = False

        def read(self, n=1):
            return b""

        def read_all(self):
            return b""

        def write(self, data):
            lines.ops.append(("write", bytes(data)))
            return len(data)

        def flush(self):
            pass

        def reset_input_buffer(self):
            pass

        def reset_output_buffer(self):
            pass

        in_waiting = 0

    def serial_for_url(url, *args, **kw):
        s = Serial(None, *args, **{k: v for k, v in kw.items() if k != "do_not_open"})
        s.port = url
        if not kw.get("do_not_open"):
            s.open()
        return s

    m = types.ModuleType("serial")
    m.Serial, m.serial_for_url, m.SerialException, m.VERSION = Serial, serial_for_url, SerialException, "stand-in"
    return m


def run(os_name, fn):
    """fn(serial module) with the stand-in in sys.modules and the pinned serial_open's
    system() swapped (a test swaps that function, never os.name itself); (lines, fn's result
    or "CRASH ...")."""
    lines = Lines(os_name)
    mod = fake_serial(lines)
    old_mod = sys.modules.get("serial")
    old_sys = SO.system if SO is not None else None
    sys.modules["serial"] = mod
    if SO is not None:
        SO.system = lambda name=None: name or os_name
    try:
        got = fn(mod)
    except Exception as e:      # noqa: BLE001  a crash fails its check, never the run
        got = "CRASH %s: %s" % (type(e).__name__, e)
    finally:
        if SO is not None:
            SO.system = old_sys
        if old_mod is None:
            sys.modules.pop("serial", None)
        else:
            sys.modules["serial"] = old_mod
    return lines, got


def old_form(mod):
    """The form the tools used until 2026-11-11."""
    s = mod.Serial()
    s.port, s.baudrate, s.timeout = "P", 115200, 0.1
    s.dtr = False
    s.rts = False
    s.open()
    s.dtr = False
    s.rts = False
    return s


OLD_OPS = [("dtr", False, False), ("rts", False, False), ("open",), ("dtr", False, True), ("rts", False, True)]


def model_controls():
    print("the model")
    lines, _ = run("posix", old_form)
    check("control: the old form (both pre-set low, then open) resets on Linux", lines.resets() >= 1, lines.history)
    lines, _ = run("nt", old_form)
    check("control: the old form does not reset on Windows", lines.resets() == 0 and lines.ops == OLD_OPS,
          (lines.history, lines.ops))

    def wrong_order(mod):
        s = mod.Serial()
        s.port = "P"
        s.open()
        s.dtr = False
        s.rts = False
        return s
    lines, _ = run("posix", wrong_order)
    check("control: defaults, then dtr=False, then rts=False resets on Linux", lines.resets() >= 1, lines.history)

    def url_preset(mod):
        s = mod.serial_for_url("P", do_not_open=True)
        s.dtr = False
        s.rts = False
        s.open()
        return s
    lines, _ = run("posix", url_preset)
    check("control: serial_for_url, both pre-set low, then open resets on Linux", lines.resets() >= 1, lines.history)
    lines, _ = run("posix", lambda mod: mod.serial_for_url("P"))
    check("control: pyserial's defaults alone do not reset on Linux", lines.resets() == 0 and lines.history,
          lines.history)


def no_reset_open(label, os_name, lines, port):
    """The checks every opener gets on Linux: open, no reset, both lines deasserted."""
    check("%s: open on Linux with no reset" % label,
          lines.resets() == 0 and getattr(port, "is_open", False), (lines.history, port))
    check("%s: both lines deasserted after the open on Linux" % label, lines.state == (False, False), lines.state)


def the_pinned_open():
    print("gi_serial.serial_open: the pinned core's open_quiet")
    check("gi_serial.serial_open() gives vtrux_bench.serial_open (the pin is not refused)", SO is not None,
          SO_REFUSED)
    # In a fresh process, where nothing has put the pinned checkout on sys.path yet: the module
    # must still come from it (serial_open() takes the pin itself).
    import subprocess
    probe = ("import gi_serial as GS\n"
             "try:\n    print(GS.serial_open().__file__)\nexcept GS.Refused as e:\n    print('REFUSED', e)\n")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    p = subprocess.run([sys.executable, "-B", "-c", probe], cwd=os.path.dirname(os.path.abspath(GS.__file__)),
                       capture_output=True, text=True, env=env, timeout=120)
    fresh = p.stdout.strip()
    try:
        folder = GS.core_pin().check()["folder"]
    except Exception as e:      # noqa: BLE001  a refused pin fails the checks below
        folder = "REFUSED %s" % e
    check("in a fresh process gi_serial.serial_open() takes serial_open.py from the checked shared/bench "
          "checkout", p.returncode == 0 and fresh.endswith("serial_open.py")
          and os.path.realpath(os.path.dirname(os.path.dirname(fresh))) == os.path.realpath(str(folder)),
          (p.returncode, fresh, p.stderr[-300:], folder))
    if SO is None:
        return
    got = os.path.dirname(os.path.dirname(os.path.abspath(SO.__file__)))
    check("the module is vtrux_bench/serial_open.py of the checked shared/bench checkout",
          os.path.basename(SO.__file__) == "serial_open.py"
          and os.path.realpath(got) == os.path.realpath(str(folder)), (SO.__file__, folder))
    lines, s = run("posix", lambda mod: SO.open_quiet("P", 115200, 0.1))
    no_reset_open("open_quiet", "posix", lines, s)
    check("open_quiet: on Linux opens with pyserial's defaults (nothing set before the open)",
          lines.ops[:1] == [("open",)], lines.ops)
    lines, s = run("nt", lambda mod: SO.open_quiet("P", 115200, 0.1))
    check("open_quiet: on Windows DTR low, RTS low, then open, and nothing after it",
          lines.ops == NT_OPS and lines.resets() == 0, lines.ops)
    check("SO.ORDER says the same as this file's NT_OPS",
          [o[1:] if o[0] == "pre" else o for o in SO.ORDER.get("nt", [])]
          == [("dtr", False), ("rts", False), ("open",)], getattr(SO, "ORDER", None))


def the_tools():
    for label, fn in (
            ("x2_jammer.Console._open", lambda mod: x2_jammer.Console("P")._open()),
            ("console_capture.ConsoleCapture._open", lambda mod: console_capture.ConsoleCapture("P", 115200)._open()),
            ("serial_boot_log.open_port", lambda mod: serial_boot_log.open_port("P", 115200))):
        print(label)
        lines, s = run("posix", fn)
        no_reset_open(label, "posix", lines, s)
        check("%s: on the port given" % label, getattr(s, "port", None) == "P", s)
        lines, s = run("nt", fn)
        check("%s: on Windows DTR low, RTS low, then open (open_quiet's calls)" % label,
              lines.ops == NT_OPS and lines.resets() == 0, lines.ops)
    label = "x2_pins_noreset_check.read_serial"
    print(label)
    lines, got = run("posix", lambda mod: x2_pins_noreset_check.read_serial("P", 0))
    check("%s: no reset on Linux, from the open to the close" % label,
          lines.resets() == 0 and isinstance(got, list) and ("open",) in lines.ops, (lines.history, got))
    check("%s: both lines deasserted before the read on Linux" % label,
          len(lines.history) >= 2 and lines.history[-2] == (False, False), lines.history)
    check("%s: closes the port and writes nothing" % label,
          ("close",) in lines.ops and not any(o[0] == "write" for o in lines.ops), lines.ops)
    lines, got = run("nt", lambda mod: x2_pins_noreset_check.read_serial("P", 0))
    check("%s: on Windows open_quiet's calls, then the close" % label,
          lines.ops == NT_OPS + [("close",)] and lines.resets() == 0, lines.ops)


def slcan():
    print("python-can's slcan (B22's --flood-slcan)")
    try:
        import can
        import can.interfaces.slcan as SL
    except ImportError as e:
        print("  NOT RUN (other env): python-can is not importable here (%s)" % e)
        return
    for os_name in ("posix", "nt"):
        def open_bus(mod):
            real = SL.serial
            SL.serial = mod
            try:
                bus = can.Bus(interface="slcan", channel="P", bitrate=500000, sleep_after_open=0)
                bus.shutdown()
            finally:
                SL.serial = real
            return bus
        lines, got = run(os_name, open_bus)
        first = lines.ops.index(("open",)) if ("open",) in lines.ops else None
        check("slcan (python-can %s) on %s: opens with pyserial's defaults, no reset"
              % (can.__version__, "Linux" if os_name == "posix" else "Windows"),
              not str(got).startswith("CRASH") and first == 0 and lines.resets() == 0, (got, lines.ops, lines.history))


SKIP = ("test_", "_fake_")
OPENERS = ("Serial", "serial_for_url")
CONSOLE_MODULE = "vtrux_bench.console"      # the core's Console opens with open_quiet


def imports_console(node):
    """True if node imports the core's console module (any import form)."""
    if isinstance(node, ast.Import):
        return any(a.name == CONSOLE_MODULE for a in node.names)
    if isinstance(node, ast.ImportFrom) and node.level == 0:
        return node.module == CONSOLE_MODULE or (
            node.module == "vtrux_bench" and any(a.name == "console" for a in node.names))
    return False


def scan(root):
    """[(rel, what)] of every offence under root (a gen-inhibit folder): a call of
    serial.Serial() or serial_for_url() in a scanned file, or open_quiet called, or the
    core's console module imported, by a file not in SITES. rel is relative to root,
    with "/"."""
    out = []
    for sub in ("tools", "test"):
        for dirpath, dirs, files in os.walk(os.path.join(root, sub)):
            dirs[:] = sorted(d for d in dirs if d != "__pycache__")
            for n in sorted(files):
                if not n.endswith(".py") or n.startswith(SKIP) or n.endswith("_mutants.py"):
                    continue
                p = os.path.join(dirpath, n)
                rel = os.path.relpath(p, root).replace(os.sep, "/")
                try:
                    tree = ast.parse(open(p, encoding="utf-8", errors="replace").read())
                except SyntaxError as e:
                    out.append((rel, "does not parse: %s" % e))
                    continue
                quiet = False
                for node in ast.walk(tree):
                    if imports_console(node):
                        quiet = True
                        continue
                    if not isinstance(node, ast.Call):
                        continue
                    f = node.func
                    name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
                    if name in OPENERS:
                        out.append((rel, "line %d calls %s(): a pyserial open of its own, not open_quiet"
                                    % (node.lineno, name)))
                    quiet = quiet or name == "open_quiet"
                if quiet and rel not in SITES:
                    out.append((rel, "calls open_quiet or imports %s but is not in SITES, so its open "
                                "is not checked" % CONSOLE_MODULE))
    return out


PLANTED = {
    "tools/bench/planted_bare.py": ("import serial\n\ndef go(p):\n    s = serial.Serial()\n    s.port = p\n"
                                    "    s.dtr = False\n    s.rts = False\n    s.open()\n    return s\n"),
    "tools/planted_url.py": "from serial import serial_for_url\n\ndef go(p):\n    return serial_for_url(p)\n",
    "test/diag_host/planted_site.py": ("import gi_serial as GS\n\ndef go(p):\n"
                                       "    return GS.serial_open().open_quiet(p, 115200, 0.1)\n"),
    "tools/bench/planted_console.py": ("import gi_core_pin\n\ndef go(p):\n    gi_core_pin.use_bench()\n"
                                       "    from vtrux_bench.console import Console\n    return Console(p)\n"),
    "tools/planted_console_from.py": ("def go(p):\n    from vtrux_bench import console\n"
                                      "    return console.Console(p)\n"),
}
CLEAN = {
    "tools/bench/clean_tool.py": ('"""serial.Serial() in prose is not a call."""\nimport gi_serial as GS\n\n'
                                  "def go():\n    return GS.port(\"x2\")\n"),
    "tools/bench/test_clean.py": "import serial\nserial.Serial()\n",
}


def scan_checks():
    print("the scan")
    check("SITES names exactly the opens the_tools checks",
          set(SITES.values()) == {"x2_jammer.Console._open", "console_capture.ConsoleCapture._open",
                                  "serial_boot_log.open_port", "x2_pins_noreset_check.read_serial"}, SITES)
    try:
        root = os.path.join(GS.core_pin().worktree_root(HERE), "gen-inhibit")
    except Exception as e:      # noqa: BLE001  no worktree: the scan cannot run, which fails
        root = None
        check("the scan finds this worktree's gen-inhibit folder", False, e)
    if root is not None:
        found = scan(root)
        check("scan: no gen-inhibit tool opens a port with pyserial itself, and every open_quiet "
              "caller is in SITES", not found, found)
        check("scan: it read every file in SITES", all(os.path.isfile(os.path.join(root, r)) for r in SITES),
              [r for r in SITES if not os.path.isfile(os.path.join(root, r))])
    t = os.path.join(ROOT, "scan_tree")
    for rel, text in CLEAN.items():
        os.makedirs(os.path.dirname(os.path.join(t, rel)), exist_ok=True)
        with open(os.path.join(t, rel), "w", encoding="utf-8") as f:
            f.write(text)
    for rel in SITES:          # the real sites' files are clean when they call open_quiet
        os.makedirs(os.path.dirname(os.path.join(t, rel)), exist_ok=True)
        with open(os.path.join(t, rel), "w", encoding="utf-8") as f:
            f.write("import gi_serial as GS\nGS.serial_open().open_quiet('P', 115200, 0.1)\n")
    got = scan(t)
    check("scan can-fail control: a made-up tree with only clean files passes (prose and a test "
          "file may name serial.Serial)", not got, got)
    for rel, text in PLANTED.items():
        p = os.path.join(t, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
        got = scan(t)
        os.remove(p)
        check("scan can-fail: the planted %s is caught" % rel, any(f == rel for f, _ in got), got)


def main():
    try:
        model_controls()
        the_pinned_open()
        if SO is not None:
            the_tools()
        else:
            check("the tools' opens are checked (they need the pinned open_quiet)", False, SO_REFUSED)
        slcan()
        scan_checks()
    finally:
        gi_paths.remove_tree(ROOT)
    print("\n%s, %d ok, %d FAIL" % ("PASS" if not FAILS else "FAIL", OKS[0], len(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
