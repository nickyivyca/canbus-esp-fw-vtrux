#!/usr/bin/env python3
"""Mutants of the tools that open a console with the pinned core's open_quiet, and of
gi_serial.serial_open, which hands it to them; test_serial_noreset.py must fail on each BY A
CHECK. A crash is not a kill, and an edit that does not apply is an error.

    python3.13 -B gen-inhibit/tools/bench/test_serial_noreset_mutants.py

Each mutant is a copy of the files in the worktree's scratch/, one edit applied to one of
them. The unmutated copy runs first, as the control: if it fails, no mutant is judged and
the run exits 1. Among the mutants, each tool put back on the old form (DTR and RTS pre-set
low, then open), which is what the test must catch on Linux. Gen-inhibit tester,
2026-11-11. The mutants of serial_noreset.py's own open went with it to shared/bench's
tests/test_serial_open.py --can-fail (the gen-inhibit reviewer's batch of 2026-12-03,
group (b) item 5). console_capture's open is the core Console's from shared/bench tag
2026.12.04.2 (group (b) item 8): its mutants edit what it hands Console, or give its capture
class an open of its own.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402  scratch/ folders

HERE = os.path.dirname(os.path.abspath(__file__))
TEST = "test_serial_noreset.py"
FILES = ("gi_serial.py", "x2_jammer.py", "x2_pins_noreset_check.py", "console_capture.py",
         "serial_boot_log.py", "gi_paths.py", "bench_held.py", "redact_secrets.py", "wican_console.py", "gi_board.py",
         "witness_clock.py",      # x2_jammer imports it since 2026-11-11 (A2 (b))
         "witness_anchor.py", "bench_witness.py",   # and these since 2026-11-13 (ruling (C))
         "gi_core_pin.py")   # gi_paths takes the shared scratch helper through it (port step 4 item 3)
def old_inline(indent, port, baud, timeout, ret):
    """The tools' open as it was until 2026-11-11, at the given indent."""
    lines = ["import serial", "s = serial.Serial()", "s.port, s.baudrate, s.timeout = %s, %s, %s" % (port, baud, timeout),
             "s.dtr = False", "s.rts = False", "s.open()", "s.dtr = False", "s.rts = False"] + ([ret] if ret else [])
    return "".join(indent + ln + "\n" for ln in lines)


MUTANTS = [
    ("x2_jammer's console back on the old form", "x2_jammer.py",
     "        import gi_serial as GS\n        return GS.serial_open().open_quiet(self.port, 115200, 0.05)\n",
     old_inline("        ", "self.port", "115200", "0.05", "return s")),
    ("x2_jammer's console on another port", "x2_jammer.py",
     "        return GS.serial_open().open_quiet(self.port, 115200, 0.05)\n",
     '        return GS.serial_open().open_quiet("COM3", 115200, 0.05)\n'),
    ("x2_jammer's console opened as on Windows on every system", "x2_jammer.py",
     "        return GS.serial_open().open_quiet(self.port, 115200, 0.05)\n",
     '        return GS.serial_open().open_quiet(self.port, 115200, 0.05, os_name="nt")\n'),
    ("x2_pins' serial read back on the old form", "x2_pins_noreset_check.py",
     "    import gi_serial as GS\n    s = GS.serial_open().open_quiet(port, 115200, 0.2)\n",
     old_inline("    ", "port", "115200", "0.2", None)),
    ("x2_pins' serial read never closes", "x2_pins_noreset_check.py",
     "    finally:\n        s.close()\n", "    finally:\n        pass\n"),
    # console_capture's open is the core Console's (shared/bench 2026.12.04.2): the mutants
    # put an open of its own back on its capture class, or change what it hands Console.
    ("console_capture back on the old form", "console_capture.py",
     "                super().__init__(port, baud, redact=redact)\n",
     "                super().__init__(port, baud, redact=redact)\n\n"
     "            def _open(self):\n" + old_inline("                ", "self.port", "self.baud", "0.1", "return s")),
    ("console_capture's console on another port", "console_capture.py",
     "                super().__init__(port, baud, redact=redact)\n",
     '                super().__init__("COM3", baud, redact=redact)\n'),
    ("console_capture's console opened as on Windows on every system", "console_capture.py",
     "                super().__init__(port, baud, redact=redact)\n",
     '                super().__init__(port, baud, redact=redact, os_name="nt")\n'),
    ("serial_boot_log back on the old form", "serial_boot_log.py",
     "    import gi_serial as GS\n    return GS.serial_open().open_quiet(port, baud, 0.2)\n",
     old_inline("    ", "port", "baud", "0.2", "return s")),
    ("serial_boot_log opened as on Linux on every system", "serial_boot_log.py",
     "    return GS.serial_open().open_quiet(port, baud, 0.2)\n",
     '    return GS.serial_open().open_quiet(port, baud, 0.2, os_name="posix")\n'),
    # gi_serial.serial_open: the open must be the pinned core's
    ("serial_open skips the pin and imports any vtrux_bench", "gi_serial.py",
     "        core_pin().use_bench()\n        from vtrux_bench import serial_open as SO\n",
     "        sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), \"elsewhere\"))\n"
     "        from vtrux_bench import serial_open as SO\n"),
    ("serial_open hands over serial_dev", "gi_serial.py",
     "        from vtrux_bench import serial_open as SO\n", "        from vtrux_bench import serial_dev as SO\n"),
]


def main():
    base = gi_paths.scratch("mutants-serial_noreset")
    srcs = {f: open(os.path.join(HERE, f), encoding="utf-8", newline="").read() for f in FILES}
    killed = errors = 0
    for n, (name, target, old, new) in enumerate([("the control: the unmutated copy", None, None, None)] + MUTANTS):
        if old is not None and srcs[target].count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times in %s" % (n, name, srcs[target].count(old), target))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(d)
        for f, s in srcs.items():
            open(os.path.join(d, f), "w", encoding="utf-8", newline="").write(s.replace(old, new) if f == target else s)
        shutil.copy(os.path.join(HERE, TEST), d)
        r = subprocess.run([sys.executable, "-B", os.path.join(d, TEST)], cwd=d, capture_output=True, text=True)
        fails = [l.strip() for l in r.stdout.splitlines() if l.strip().startswith("FAIL ")]
        crashed = "Traceback" in r.stderr or "CRASH" in r.stdout
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d, %d FAIL%s%s)" % (
                "PASS    " if ok else "FAILED  ", name, r.returncode, len(fails),
                ", CRASHED: " + (r.stderr.strip().splitlines() or ["CRASH in a check"])[-1][:120] if crashed else "",
                ("; " + fails[0][:100]) if fails else ""))
            if not ok:
                gi_paths.remove_tree(base)
                print("\nthe control FAILS: no mutant is judged, so none is killed")
                return 1
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s%s)" % (
            "KILLED  " if dead else "SURVIVED", n, name, r.returncode, len(fails),
            ", CRASHED: " + (r.stderr.strip().splitlines() or ["CRASH in a check"])[-1][:120] if crashed else "",
            ("; " + fails[0][:100]) if fails else ""))
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
