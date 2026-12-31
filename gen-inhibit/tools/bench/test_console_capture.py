#!/usr/bin/env python3
"""Tests for console_capture.ConsoleCapture on the pinned core's Console. No hardware, no
pyserial: a stand-in `serial` module that plays a script of reads.

    python3.13 -B gen-inhibit/tools/bench/test_console_capture.py [--can-fail]

ConsoleCapture moved onto shared/bench's vtrux_bench.console.Console at tag 2026.12.04.2
(the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 8). The core's own tests
(tests/test_console.py) test the read loop. This file checks what stays gen-inhibit's:
  - the object is the pinned Console: its class comes from vtrux_bench/console.py in the
    checkout gi_core_pin checks for the "shared/bench" pin;
  - it is given redact_secrets.redact, so a password in a kept line never reaches .lines
    (both of the firmware's shapes);
  - port and baud reach the open (baud 115200 by default);
  - a read error is an event and the capture reopens and keeps reading;
  - banner_lines(t_from, t_to) gives only the lines BANNER_RE matches, within the bounds.
The open's line order is test_serial_noreset.py's.

--can-fail runs this test on mutants of console_capture.py (each a copy with one edit, in
this worktree's scratch/), the unmutated copy first as the control; each mutant must make a
check FAIL. Gen-inhibit tester, 2026-12-04.
"""
import importlib.util
import os
import subprocess
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402  scratch/ folders

FAILS = []
OKS = [0]
SECRET_JSON, SECRET_LOG = "hunter2-json", "hunter2-log"


def check(label, ok, detail=""):
    if ok:
        OKS[0] += 1
        print("  ok   %s" % label)
    else:
        FAILS.append(label)
        print("  FAIL %s  %s" % (label, detail))


def fake_serial(script, opened):
    """A stand-in pyserial module. Each read() takes the next item of script: bytes are
    returned, an exception is raised; an empty script reads b"" after a short wait.
    opened gets (port, baudrate, timeout) at each open."""

    class SerialException(Exception):
        pass

    class Serial:
        def __init__(self, *a, **kw):
            self.port = self.baudrate = self.timeout = None
            self.dtr = self.rts = True

        def open(self):
            opened.append((self.port, self.baudrate, self.timeout))

        def read(self, n=1):
            if not script:
                time.sleep(0.01)
                return b""
            item = script.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        def close(self):
            pass

    m = types.ModuleType("serial")
    m.Serial, m.SerialException = Serial, SerialException
    return m


def load(path):
    spec = importlib.util.spec_from_file_location("console_capture_under_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_checks(cc_path):
    root = gi_paths.scratch("console_capture")
    for sub in ("canre", "projects"):
        os.makedirs(os.path.join(root, sub), exist_ok=True)
    os.environ["REVERSE_IT_DIR"] = root        # a made-up root: the module resolves runs/ at import
    os.environ.pop("GI_RUNS_DIR", None)
    os.environ["GI_WICAN_BOARD"] = "wican_pro"  # made up: the OBD's console is refused (wican_console.py)
    try:
        _checks(cc_path)
    finally:
        gi_paths.remove_tree(root)


def _checks(cc_path):
    import gi_core_pin
    import redact_secrets
    CC = load(cc_path)
    print("the pinned Console")
    try:
        folder = gi_core_pin.check()["folder"]
    except Exception as e:      # noqa: BLE001  a refused pin fails the checks below
        folder = "REFUSED %s" % e
    try:
        cap = CC.ConsoleCapture("P")
    except Exception as e:      # noqa: BLE001  a crash fails its check, never the run
        check("ConsoleCapture('P') is made", False, "%s: %s" % (type(e).__name__, e))
        return
    console_mod = sys.modules.get("vtrux_bench.console")
    bases = [c for c in type(cap).__mro__ if c.__name__ == "Console"]
    src = getattr(sys.modules.get(bases[0].__module__) if bases else None, "__file__", "") or ""
    check("ConsoleCapture() is a vtrux_bench.console.Console",
          console_mod is not None and isinstance(cap, console_mod.Console), type(cap).__mro__)
    check("that Console comes from vtrux_bench/console.py of the checked shared/bench checkout",
          os.path.basename(src) == "console.py"
          and os.path.realpath(os.path.dirname(os.path.dirname(src))) == os.path.realpath(str(folder)),
          (src, folder))
    check("it is given redact_secrets.redact", getattr(cap, "redact", None) is redact_secrets.redact,
          getattr(cap, "redact", None))
    pb = (getattr(cap, "port", None), getattr(cap, "baud", None))
    check("port as given, baud 115200 by default", pb == ("P", 115200), pb)

    print("a run on a stand-in port")
    script = [b'{"sta_pass":"' + SECRET_JSON.encode() + b'","x":1}\r\n',
              b"rst:0x1 (POWERON),boot:0x8 (SPI_FAST_FLASH_BOOT)\n",
              b"plain line\n",
              None,       # replaced by the module's SerialException below
              b"device_config.ap_pass: " + SECRET_LOG.encode() + b"\n",
              b"Guru Meditation Error: Core 0 panic'ed\n"]
    opened = []
    mod = fake_serial(script, opened)
    script[3] = mod.SerialException("device reports readiness to read but returned no data")
    old = sys.modules.get("serial")
    sys.modules["serial"] = mod
    try:
        cap = CC.ConsoleCapture("PORT-A", 460800)
        cap.start()
        end = time.monotonic() + 10.0
        while time.monotonic() < end and (script or len(cap.lines) < 5):
            time.sleep(0.02)
        cap.stop()
    except Exception as e:      # noqa: BLE001
        check("the capture runs", False, "%s: %s" % (type(e).__name__, e))
        return
    finally:
        if old is None:
            sys.modules.pop("serial", None)
        else:
            sys.modules["serial"] = old
    texts = [x for _, x in cap.lines]
    events = [e for _, e in cap.events]
    check("every line is kept, in order", len(texts) == 5 and texts[2] == "plain line", texts)
    check("no password reaches .lines (both of the firmware's shapes)",
          not any(SECRET_JSON in x or SECRET_LOG in x for x in texts)
          and sum(redact_secrets.PLACEHOLDER in x for x in texts) == 2, texts)
    check("the open is on the port and baud given", opened[:1] and opened[0][:2] == ("PORT-A", 460800), opened)
    check("a read error is recorded, and the capture reopens and keeps reading",
          events[:3] == ["open", "lost: SerialException", "reopened"] and len(opened) == 2
          and any(x.startswith("Guru Meditation") for x in texts), (events, opened))
    banners = cap.banner_lines()
    check("banner_lines gives the ROM banner and the panic line, nothing else",
          [x[:12] for _, x in banners] == ["rst:0x1 (POW", "Guru Meditat"], banners)
    # The bounds on lines of fixed times: the stand-in port reads the whole script within one
    # 0.1 ms stamp at times, so the run's own stamps cannot tell the lines apart (2026-12-04).
    fixed = CC.ConsoleCapture("P")
    fixed.lines[:] = [(1.0, "rst:0x1 (POWERON),boot:0x8 (SPI_FAST_FLASH_BOOT)"), (2.0, "plain line"),
                      (3.0, "Guru Meditation Error: Core 0 panic'ed")]
    check("banner_lines(t_from) leaves out the lines before t_from",
          [x[:12] for _, x in fixed.banner_lines(2.5)] == ["Guru Meditat"], fixed.banner_lines(2.5))
    check("banner_lines(None, t_to) leaves out the lines after t_to",
          [x[:12] for _, x in fixed.banner_lines(None, 2.5)] == ["rst:0x1 (POW"],
          fixed.banner_lines(None, 2.5))


MUTANTS = [   # (name, old, new): one edit of console_capture.py
    ("redact not given", "super().__init__(port, baud, redact=redact)", "super().__init__(port, baud)"),
    ("the baud given is ignored", "super().__init__(port, baud, redact=redact)",
     "super().__init__(port, 115200, redact=redact)"),
    ("the capture made from a class of its own, not the pinned Console",
     "        Console = pinned_console()\n",
     "        import threading as _t\n"
     "        Console = type(\"Console\", (_t.Thread,), {\"lines_between\": lambda s, a=None, b=None: [],\n"
     "                                                  \"__init__\": lambda s, *a, **k: _t.Thread.__init__(s)})\n"),
    ("banner_lines without the pattern", " if BANNER_RE.search(x)]", "]"),
    ("banner_lines without the bounds", "self.lines_between(t_from, t_to)", "self.lines_between()"),
    ("banner_lines with only the lower bound", "self.lines_between(t_from, t_to)", "self.lines_between(t_from)"),
]


def can_fail():
    src = open(os.path.join(HERE, "console_capture.py"), encoding="utf-8", newline="").read()
    base = gi_paths.scratch("mutants-console_capture")
    killed = errors = 0
    try:
        for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
            if old is not None and src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            p = os.path.join(base, "m%d" % n, "console_capture.py")
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(src if old is None else src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--module", p],
                               capture_output=True, text=True, timeout=300)
            fails = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("FAIL ")]
            crashed = "Traceback" in r.stderr
            if old is None:
                ok = r.returncode == 0 and not fails and not crashed
                print("%s m0 %s  (exit %d, %d FAIL%s)" % ("PASS    " if ok else "FAILED  ", name, r.returncode,
                                                          len(fails), ", CRASHED" if crashed else ""))
                if not ok:
                    print(r.stdout[-1500:], r.stderr[-1500:])
                    print("\nthe control FAILS: no mutant is judged, so none is killed")
                    return 1
                continue
            dead = bool(fails) and not crashed
            killed += dead
            print("%s m%d %s  (exit %d, %d FAIL%s%s)" % (
                "KILLED  " if dead else "SURVIVED", n, name, r.returncode, len(fails),
                ", CRASHED" if crashed else "", ("; " + fails[0][:100]) if fails else ""))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


def main(argv):
    if "--can-fail" in argv:
        return can_fail()
    path = argv[argv.index("--module") + 1] if "--module" in argv else os.path.join(HERE, "console_capture.py")
    run_checks(path)
    print("\n%s, %d ok, %d FAIL" % ("PASS" if not FAILS else "FAIL", OKS[0], len(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
