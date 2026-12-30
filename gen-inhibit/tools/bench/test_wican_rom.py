#!/usr/bin/env python3
"""Tests wican_rom.py (the WiCAN out of its ROM download mode; 2026-12-05) as a process,
against the stand-in esptool (_fake_esptool.py, its FAKE_ESPTOOL_STATE file: "rom" or "app")
and the made-up serial devices (_fake_serial.py). No hardware. --mutants runs its mutants on
a copy of wican_rom.py; each must make a check fail (a crash is not a kill), and the
unmutated copy runs first as the control.

From 2026-12-29 on both boards (GI_WICAN_BOARD, gi_board.py): the WiCAN OBD and the WiCAN Pro,
each released by the watchdog reset (the Pro's was the hard reset until its first take, where it
left the chip in its ROM loader); the other board's chip answering is refused on each, and so is a
run with no board named.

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
C3, S3 = "ESP32-C3 (QFN32) (revision v0.4)", "ESP32-S3 (QFN56) (revision v0.2)"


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
        self.pro_env, self.pro_ports = FS.fake_bench(os.path.join(work, "serial_pro"), board="wican_pro")

    def run(self, op="release", state="rom", chip=None, wdt=None, version="4.13.0", plugged=True,
            out_exists=False, pro=False, board=None):
        """(rc, stdout, record or None, the fake's log lines, the state after). pro: the made-up
        bench has a WiCAN Pro. board: GI_WICAN_BOARD in place of the bench's ("" leaves it unset)."""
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
               and k not in ("GI_ESPTOOL_ARGV", "GI_WICAN_DEVICE", "GI_X2_DEVICE", "GI_WICAN_BOARD")}
        env.update(self.fake, FAKE_ESPTOOL_STATE=sf, FAKE_ESPTOOL_LOG=log, FAKE_ESPTOOL_VERSION=version,
                   GI_ESPTOOL_ARGV=json.dumps(self.argv))
        env.update(self.pro_env if pro else self.serial_env if plugged else self.unplugged_env)
        if board is not None:
            env["GI_WICAN_BOARD"] = board
            if not board:
                del env["GI_WICAN_BOARD"]
        if pro:
            env["FAKE_ESPTOOL_CHIP"] = S3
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
    rc, out, rec, cli, st = b.run(wdt="noline")
    check("esptool did not print the reset's line: exit 1, the release failed, no check after", rc == 1
          and rec["released"] is False and "not seen" in rec["detail"] and opts_of(rec) == [CHECK, RELEASE], (rc, rec))

    rc, out, rec, cli, st = b.run(op="check")
    check("check op: held is read, nothing reset", rc == 0 and rec["held"] is True and opts_of(rec) == [CHECK]
          and st == "rom", (rc, rec, st))

    check("held: the record names the board", (b.run()[2] or {}).get("board") == "wican_v3")
    rc, out, rec, cli, st = b.run(chip=S3)
    check("another chip answering: refused (2), nothing reset", rc == 2 and opts_of(rec) == [CHECK]
          and "not ESP32-C3" in rec["detail"] and st == "rom", (rc, rec))

    # the WiCAN Pro (2026-12-29)
    rc, out, rec, cli, st = b.run(pro=True)
    check("Pro, held: exit 0, released by the watchdog reset, out of the ROM loader", rc == 0 and rec["held"] is True
          and rec["released"] is True and opts_of(rec) == [CHECK, RELEASE, CHECK] and st == "app", (rc, rec, st))
    check("Pro, held: the record names the board and the reset used", rec["board"] == "wican_pro"
          and "watchdog reset" in rec["detail"] and "hard reset" not in rec["detail"], rec)
    check("Pro, held: esptool ran on the bridge's interface 0, three times", len(cli) == 3 and all(
        ("--port %s " % b.pro_ports["wican"]) in ln for ln in cli), cli)
    rc, out, rec, cli, st = b.run(pro=True, wdt="stays")
    check("Pro, a watchdog reset that does not take: exit 1, held, not released", rc == 1 and rec["released"] is False
          and "still in its ROM loader after the watchdog reset" in rec["detail"], (rc, rec))
    rc, out, rec, cli, st = b.run(pro=True, chip=C3)
    check("Pro, a C3 answering: refused (2), nothing reset", rc == 2 and opts_of(rec) == [CHECK]
          and "not ESP32-S3" in rec["detail"] and st == "rom", (rc, rec))
    rc, out, rec, cli, st = b.run(pro=True, state="app")
    check("Pro, running app: exit 0, not held, no reset", rc == 0 and rec["held"] is False
          and opts_of(rec) == [CHECK], (rc, rec))
    for label, bad in (("no board named", ""), ("another board named", "x2")):
        rc, out, rec, cli, st = b.run(board=bad)
        check("%s: refused (2), naming the variable, no call on a port" % label, rc == 2 and cli == []
              and "GI_WICAN_BOARD" in rec["detail"] and st == "rom", (rc, rec, cli))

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
     '"--after", board["release"]', '"--after", "hard_reset"'),
    ("the release's own line is not looked for", '    seen = board["release_line"] in rel["out"]\n',
     '    seen = True\n'),
    ("the board is always the OBD", "        board = GB.wican(environ)\n", '        board = GB.named("wican_v3")\n'),
    ("the board is not in the record", '        rec["board"] = board["board"]\n', ""),
    ("no ROM check after the release",
     '    after = call(argv, port, CHECK, environ)\n', '    after = {"opts": "", "rc": 1, "out": ""}\n'),
    ("any chip that answers is the WiCAN", '    if chip != board["chip"]:\n', "    if False:\n"),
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
