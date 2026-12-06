#!/usr/bin/env python3
"""Tests wican_rom.py (the WiCAN out of its ROM download mode; 2026-12-05) as a process,
against the stand-in esptool (_fake_esptool.py, its FAKE_ESPTOOL_STATE file: "rom" or "app")
and the made-up serial devices (_fake_serial.py). No hardware. --mutants runs its mutants on
a copy of wican_rom.py; each must make a check fail (a crash is not a kill), and the
unmutated copy runs first as the control.

    python3.13 -B gen-inhibit/tools/bench/test_wican_rom.py [--mutants]

Gen-inhibit tester, 2026-12-05.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths        # noqa: E402  scratch/ folders (AGENTS.md "Files and folders")
import _fake_esptool as FE  # noqa: E402
import _fake_serial as FS   # noqa: E402

TOOL_DIR = os.environ.get("GI_WICAN_ROM_DIR") or HERE   # the mutant runner points this at its copy
FAILS = []
FAKE_MAC = "00:00:5e:00:53:01"
CHECK = "--before no_reset --after no_reset --no-stub --connect-attempts 1 chip_id"
RELEASE = "--before no_reset --after watchdog_reset --no-stub chip_id"


def check(label, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %r" % (detail,)))
    if not ok:
        FAILS.append(label)


class Bench:
    def __init__(self, work):
        self.work, self.n = work, 0
        self.fake = FE.make(os.path.join(work, "fake"))
        self.argv = [sys.executable, "-m", "esptool"]
        self.serial_env, self.ports = FS.fake_bench(os.path.join(work, "serial"))
        self.unplugged_env, _ = FS.fake_bench(os.path.join(work, "serial_nowican"), wican=False)

    def run(self, op="release", state="rom", chip=None, wdt=None, version="4.13.0", plugged=True,
            out_exists=False):
        """(rc, stdout, record or None, the fake's log lines, the state after)."""
        self.n += 1
        d = os.path.join(self.work, "r%d" % self.n)
        os.makedirs(d)
        sf, log, out = os.path.join(d, "state"), os.path.join(d, "esptool.log"), os.path.join(d, "rec.json")
        with open(sf, "w") as f:
            f.write(state)
        if out_exists:
            with open(out, "w") as f:
                f.write("{}")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_ESPTOOL_")
               and k not in ("GI_ESPTOOL_ARGV", "GI_WICAN_DEVICE", "GI_X2_DEVICE")}
        env.update(self.fake, FAKE_ESPTOOL_STATE=sf, FAKE_ESPTOOL_LOG=log, FAKE_ESPTOOL_VERSION=version,
                   GI_ESPTOOL_ARGV=json.dumps(self.argv))
        env.update(self.serial_env if plugged else self.unplugged_env)
        if chip:
            env["FAKE_ESPTOOL_CHIP"] = chip
        if wdt:
            env["FAKE_ESPTOOL_WDT"] = wdt
        p = subprocess.run([sys.executable, "-B", os.path.join(TOOL_DIR, "wican_rom.py"), op, "--out", out],
                           capture_output=True, text=True, env=env, timeout=120)
        rec = None
        if os.path.exists(out) and not out_exists:
            with open(out, encoding="utf-8") as f:
                rec = json.load(f)
        lines = open(log).read().splitlines() if os.path.exists(log) else []
        cli = [ln for ln in lines if ln.startswith("cli ") and " version" not in ln]
        return p.returncode, p.stdout + p.stderr, rec, cli, open(sf).read().strip()


def opts_of(rec):
    return [c["opts"] for c in (rec or {}).get("calls", [])]


def main():
    work = gi_paths.scratch("test_wican_rom")
    b = Bench(work)

    rc, out, rec, cli, st = b.run()
    check("held: release exits 0, held and released", rc == 0 and rec and rec["held"] is True
          and rec["released"] is True and rec["exit"] == 0, (rc, out, rec))
    check("held: the calls are the ROM check, the watchdog reset, the ROM check", opts_of(rec) == [CHECK, RELEASE, CHECK]
          and [c["what"] for c in rec["calls"]] == ["check", "release", "check after"], opts_of(rec))
    check("held: esptool ran on the WiCAN's by-id port, three times", len(cli) == 3 and all(
        ("--port %s " % b.ports["wican"]) in ln for ln in cli), cli)
    check("held: the board ends out of the ROM loader (the stand-in's state)", st == "app", st)
    check("held: no MAC is kept in the record", FAKE_MAC not in json.dumps(rec) and "xx:xx:xx:xx:xx:xx" in json.dumps(rec),
          rec)
    check("held: the record names the esptool version read", (rec or {}).get("esptool", {}).get("version") == "4.13.0",
          rec)
    check("held: the PASS line and the record path are printed", "PASS: held in its ROM loader" in out
          and "wrote " in out, out)

    rc, out, rec, cli, st = b.run(state="app")
    check("running app: exit 0, not held, nothing released", rc == 0 and rec["held"] is False
          and rec["released"] is None, (rc, rec))
    check("running app: only the ROM check ran, no reset", opts_of(rec) == [CHECK] and len(cli) == 1
          and "watchdog_reset" not in " ".join(cli), (opts_of(rec), cli))

    rc, out, rec, cli, st = b.run(wdt="stays")
    check("watchdog reset that does not take: exit 1, held, not released", rc == 1 and rec["held"] is True
          and rec["released"] is False and "still in its ROM loader" in rec["detail"], (rc, rec))
    check("watchdog reset that does not take: the check after it ran", opts_of(rec) == [CHECK, RELEASE, CHECK],
          opts_of(rec))

    rc, out, rec, cli, st = b.run(op="check")
    check("check op: held is read, nothing reset", rc == 0 and rec["held"] is True and opts_of(rec) == [CHECK]
          and st == "rom", (rc, rec, st))

    rc, out, rec, cli, st = b.run(chip="ESP32-S3 (QFN56) (revision v0.2)")
    check("another chip answering: refused (2), nothing reset", rc == 2 and opts_of(rec) == [CHECK]
          and "not ESP32-C3" in rec["detail"] and st == "rom", (rc, rec))

    rc, out, rec, cli, st = b.run(plugged=False)
    check("WiCAN not on USB: exit 0, not held, no esptool call on a port", rc == 0 and rec["held"] is False
          and cli == [] and "not on USB" in rec["detail"], (rc, rec, cli))

    rc, out, rec, cli, st = b.run(version="4.11.0")
    check("esptool not the pinned version: refused (2), no call on a port", rc == 2 and cli == []
          and "refused" in rec["detail"] and st == "rom", (rc, rec, cli))

    rc, out, rec, cli, st = b.run(out_exists=True)
    check("an existing record: refused (2), nothing sent", rc == 2 and cli == [] and st == "rom", (rc, out, cli))

    print("\n%d failed" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("the release is the RTS hard reset (as at 10:32 on 2026-12-05)",
     '"--after", "watchdog_reset"', '"--after", "hard_reset"'),
    ("no ROM check after the release",
     '    after = call(argv, port, CHECK, environ)\n', '    after = {"opts": "", "rc": 1, "out": ""}\n'),
    ("any chip that answers is the WiCAN", "    if chip != CHIP:\n", "    if False:\n"),
    ("released when not held", "    if chip is None:\n        rec[\"held\"] = False\n        return done(0,",
     "    if chip is None and False:\n        rec[\"held\"] = False\n        return done(0,"),
    ("not on USB is not looked for", '        if not GS.present("wican", environ):\n',
     '        if False:\n'),
    ("the version is not checked", '        rec["esptool"] = GE.checked(environ)\n',
     '        rec["esptool"] = {"argv": GE.from_env(environ), "version": None}\n'),
    ("MACs kept", '    return MAC_RX.sub("xx:xx:xx:xx:xx:xx", text or "")', '    return text or ""'),
    ("the check op resets too", '    if op == "check":\n', '    if op == "nothing":\n'),
    ("an existing record is overwritten", "    if os.path.exists(a.out):\n", "    if False:\n"),
]


def mutants():
    base = gi_paths.scratch("mutants-test_wican_rom")
    src = open(os.path.join(HERE, "wican_rom.py"), encoding="utf-8").read()
    killed = errors = 0

    def run(text, n):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "wican_rom.py"), "w", encoding="utf-8") as f:
            f.write(text)
        # the copy alone in its folder: gi_esptool and gi_serial are this folder's, by PYTHONPATH
        pp = os.pathsep.join(p for p in (HERE, os.environ.get("PYTHONPATH")) if p)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=600, env=dict(os.environ, GI_WICAN_ROM_DIR=d, PYTHONPATH=pp))
        fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        return r, fails, "Traceback" in r.stderr

    r, fails, crash = run(src, 0)
    control = r.returncode == 0 and not fails and not crash
    print("%s control: the unmutated copy (exit %d, %d FAIL)" % ("PASS    " if control else "FAILED  ",
                                                                 r.returncode, len(fails)))
    for n, (name, old, new) in enumerate(MUTANTS, 1):
        if src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        r, fails, crash = run(src.replace(old, new), n)
        killed += bool(fails)
        print("%s m%d %s%s" % ("KILLED  " if fails else "SURVIVED", n, name,
                               ("; " + fails[0][:100]) if fails else (", CRASHED" if crash else "")))
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
