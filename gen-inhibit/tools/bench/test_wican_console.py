#!/usr/bin/env python3
"""Test of wican_console.py and of the two openers behind it: no console text outside the fixed list reaches a file or
the screen, and an unfiltered capture of the WiCAN OBD's console is refused. Gen-inhibit tester, 2026-12-31 (the
gen-inhibit reviewer's order, points 3 and 5). No device: serial_boot_log.py runs on a fake port that gives a made-up
boot log with made-up credentials.

    python3.13 -B test_wican_console.py              the checks
    python3.13 -B test_wican_console.py --mutants    each planted fault in a copy must fail a check
"""
import contextlib
import glob
import importlib
import io
import json
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("WICAN_CONSOLE_DIR") or HERE
sys.path.insert(0, HERE)
sys.path.insert(0, HOME)
import gi_paths  # noqa: E402

TMP = os.path.join(gi_paths.repo_root(), "scratch", "test-wican-console-%d" % os.getpid())
FAILS = []
# Made up. None of them is a value of any device
SECRETS = ("made-up-ap-secret", "MadeUpStationName", "made-up-sta-secret", "203.0.113.77", "madeup_mqtt_user", "made-up-tail", "02:00:5E:00:53:01")
LINES = (
    "ESP-ROM:esp32c3-api1-20210207", "Build:Feb  7 2021", "rst:0x3 (RTC_SW_SYS_RST),boot:0xd (SPI_FAST_FLASH_BOOT)",
    "\x1b[0;32mI (31) boot: ESP-IDF v5.4.2 2nd stage bootloader\x1b[0m",
    "I (57) boot:  2 ota_0            OTA app          00 10 00010000 001b3000",
    "I (61) boot:  3 ota_1            OTA app          00 11 001e0000 001b3000",      # at no offset that a tool knows
    "I (66) boot:  4 storage          Unknown data     01 82 00390000 00070000",
    "I (300) boot: Loaded app from partition at offset 0x1e0000",
    '{"ap_pass":"made-up-ap-secret","sta_ssid":"MadeUpStationName","sta_pass":"made-up-sta-secret","ip":"203.0.113.77"}',
    "I (812) config_server: device_config.sta_ssid: MadeUpStationName",
    "I (813) config_server: device_config.mqtt_user: madeup_mqtt_user",
    "I (815) wifi: mac 02:00:5E:00:53:01 joins MadeUpStationName",
    "I (900) ota_health: gate armed: running ota_1, state PENDING_VERIFY, waiting up to 60000 ms for 0x03",
    "W (901) ota_health: FAULT INJECT: suppressing report of 0x01",
    "I (950) ota_health: subsystem up: 0x02 made-up-tail",                  # a kept line with a secret behind it
    "MadeUpStationName subsystem up: 0x01",                                # and one with a secret before it
    "E (960) ota_health: UNHEALTHY: after 60000 ms have 0x02, need 0x03 (missing 0x01)",
    "W (961) ota_health: rolling back to the previous slot",
    "I (970) ota_health: marking image valid, rollback cancelled",
    "I (980) ota_health: image already VALID, nothing to do (made-up-tail)",
    "E (990) ota_health: no rollback target: made-up-tail",
    "I (1000) boot_of_something: made-up-tail",
    "gate armed: running MadeUpStationName/made-up-tail, state x, waiting up to 1 ms for 0x1",
    "rst:0x1 (made-up-tail)",
)
LAST = "made-up-ap-secret with no line end"       # the capture ends in the middle of a line


def check(label, ok, detail=""):
    print("%-4s  %s%s" % ("ok" if ok else "FAIL", label, "" if ok else "  -- %s" % (detail,)))
    if not ok:
        FAILS.append(label)


class Port(object):
    """The fake console: the lines in odd pieces, then nothing."""
    def __init__(self):
        data = ("\r\n".join(LINES) + "\r\n" + LAST).encode("latin-1")
        self.chunks = [data[i:i + 37] for i in range(0, len(data), 37)]
        self.rts = False

    def read(self, _n):
        return self.chunks.pop(0) if self.chunks else b""

    def close(self):
        pass


def rehearsal():
    """ota_rollback_rehearsal, which reads the board and the WiCAN's identity when it is imported: made-up ones."""
    path = os.path.join(TMP, "chain_settings_fake.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"wican": {"base_mac": "02:00:5e:00:53:20", "device_id": "02005e005320"}}, fh)
    old = dict(os.environ)
    os.environ.update({"GI_CHAIN_SETTINGS": path, "GI_WICAN_BOARD": "wican_v3"})
    try:
        return importlib.import_module("ota_rollback_rehearsal")
    finally:
        os.environ.clear()
        os.environ.update(old)


def boot_log(argv, env):
    """(exit code, what it printed, the file's text or None, how often the port was opened)"""
    import gi_serial as GS
    SBL = importlib.import_module("serial_boot_log")
    out = os.path.join(TMP, "log.txt")
    if os.path.exists(out):
        os.remove(out)
    real = (GS.resolve, SBL.open_port, dict(os.environ), sys.argv)
    opened, said = [], io.StringIO()
    try:
        GS.resolve = lambda board, *a, **k: {"port": "/fake/port", "board": board}
        SBL.open_port = lambda *a: opened.append(a) or Port()
        for k in ("GI_WICAN_BOARD", "GI_WICAN_CONSOLE_ALLOWED"):
            os.environ.pop(k, None)
        os.environ.update(env)
        sys.argv = ["serial_boot_log.py", "--out", out, "--seconds", "0.3"] + argv
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            try:
                rc = SBL.main()
            except SystemExit as e:
                rc = e.code
    finally:
        GS.resolve, SBL.open_port, _e, sys.argv = real
        os.environ.clear()
        os.environ.update(real[2])
    text = open(out, encoding="utf-8").read() if os.path.exists(out) else None
    return rc, said.getvalue(), text, len(opened)


def leaks(text):
    return [s for s in SECRETS if s in (text or "")]


OBD, PRO = {"GI_WICAN_BOARD": "wican_v3"}, {"GI_WICAN_BOARD": "wican_pro"}
RULED = {"GI_WICAN_CONSOLE_ALLOWED": "a made-up ruling, 2026-01-01"}


def the_filter():
    R = rehearsal()
    rc, said, text, n = boot_log(["--filtered"], OBD)
    check("filtered, on the OBD: it runs", rc == 0 and n == 1 and text, (rc, said, n))
    check("filtered: no made-up secret in the file", not leaks(text), leaks(text))
    check("filtered: none on the screen", not leaks(said), leaks(said))
    body = [ln for ln in (text or "").splitlines() if not ln.startswith("#")]
    check("filtered: every line has its time and is all of the fixed list's",
          body and all(re.match(r"^\[ *\d+\.\d{3}\] ", ln) for ln in body), body[:3])
    kept = [ln.split("] ", 1)[1] for ln in body]
    # 8 of the made-up lines, and the one cut in the middle, match nothing
    end = [ln for ln in (text or "").splitlines() if ln.startswith("# end")]
    check("filtered: the end says how many lines it did not write", len(kept) + 8 == len(LINES) and end and ", 9 others not written" in end[0],
          (len(kept), len(LINES), end))
    # what the rehearsal judges is the same from the filtered log as from the lines themselves
    # (but for the three made-up lines that only look like one: the rehearsal's own patterns are wider)
    whole = [(1.0, ln) for ln in LINES[:-3]]
    part = [(1.0, ln) for ln in kept]

    def events(lines):
        return [{k: v for k, v in e.items() if k != "text"} for e in R.console_events(lines)]
    a, b = events(whole), events(part)
    check("filtered: the rehearsal reads the same events from it", a == b and len(a) >= 14,
          [x for x in a if x not in b] + [x for x in b if x not in a] + [len(a), len(b)])
    check("filtered: every kind of event the rehearsal knows is in the made-up log",
          {e["kind"] for e in a} == set(re.findall(r'"kind": "(\w+)"', open(R.__file__, encoding="utf-8").read())), {e["kind"] for e in a})
    check("filtered: the slot of the partition table's row", [e.get("slot") for e in b if e["kind"] == "boot_load"] == ["ota_1"], b)


def the_guard():
    import wican_console as W
    import gi_board as GB
    for what, env, argv, opens in (("the OBD", OBD, [], False), ("no board named", {}, [], False), ("an unknown board", {"GI_WICAN_BOARD": "x"}, [], False),
                                   ("the OBD, the user's ruling in the settings", dict(OBD, **RULED), [], True),
                                   ("the OBD, an empty ruling", dict(OBD, GI_WICAN_CONSOLE_ALLOWED=" "), [], False),
                                   ("the Pro", PRO, [], True), ("the X2's console, the OBD on the bench", OBD, ["--board", "x2"], True)):
        rc, said, text, n = boot_log(argv, env)
        check("unfiltered: %s: %s" % (what, "it runs" if opens else "refused, nothing opened, no log"),
              (rc, n, text is not None) == ((0, 1, True) if opens else (2, 0, False)) and ("REFUSED" in said) != opens, (rc, n, said))
    rc, _said, text, _n = boot_log([], PRO)
    check("control: unfiltered, the made-up secrets do reach the file, so the filter's checks can fail", len(leaks(text)) >= 4, leaks(text))
    import console_capture as CC
    made = []
    real, CC.capture_class = CC.capture_class, lambda: lambda port, baud: made.append(port) or "cap"
    old = dict(os.environ)
    try:
        for what, env, kw, want in (("the OBD", OBD, {}, False), ("no board named", {}, {}, False), ("the Pro", PRO, {}, True),
                                    ("the OBD, the user's ruling", dict(OBD, **RULED), {}, True), ("the X2's", OBD, {"whose": "x2"}, True)):
            for k in ("GI_WICAN_BOARD", "GI_WICAN_CONSOLE_ALLOWED"):
                os.environ.pop(k, None)
            os.environ.update(env)
            made.clear()
            with contextlib.redirect_stderr(io.StringIO()):
                try:
                    CC.ConsoleCapture("P", **kw)
                    rc = 0
                except SystemExit as e:
                    rc = e.code
            check("ConsoleCapture: %s: %s" % (what, "made" if want else "refused"), (rc, bool(made)) == ((0, True) if want else (2, False)), (rc, made))
    finally:
        CC.capture_class = real
        os.environ.clear()
        os.environ.update(old)
    check("settings: with no ruling, the tools get none", GB.env_from_settings({"wican": {"board": "wican_v3"}}) == OBD)
    check("settings: a ruling goes to the tools", GB.env_from_settings({"wican": {"board": "wican_v3", "console_allowed": RULED[W.ALLOWED]}}) == dict(OBD, **RULED))
    for bad in (True, "yes", "", 1):
        try:
            GB.env_from_settings({"wican": {"board": "wican_v3", "console_allowed": bad}})
            ok = False
        except GB.Refused:
            ok = True
        check("settings: %r is no ruling" % (bad,), ok)


def the_tools():
    """No tool opens the WiCAN's console past the two openers, and the rehearsal asks for the filtered form."""
    src = {os.path.basename(p): open(p, encoding="utf-8").read() for p in glob.glob(os.path.join(HOME, "*.py"))}
    direct = sorted(n for n, t in src.items() if re.search(r"\.open_quiet\(", re.sub(r'(?s)""".*?"""|#[^\n]*', "", t)) and not n.startswith(("test_", "_")))
    check("only the known files open a serial port", direct == ["serial_boot_log.py", "x2_jammer.py", "x2_pins_noreset_check.py"], direct)
    others = sorted(n for n, t in src.items() if "vtrux_bench.console import" in t and not n.startswith("test_"))
    check("only console_capture.py takes the pinned Console", others == ["console_capture.py"], others)
    raw = sorted(n for n, t in src.items() if re.search(r'os\.path\.join\(HERE, "serial_boot_log\.py"\)', t) and '"--filtered"' not in t and not n.startswith("test_"))
    check("every tool that starts serial_boot_log.py asks for the filtered form", not raw, raw)
    R = rehearsal()
    real, runs, port = R.subprocess.Popen, R.RUNS, R.wican_port
    argv = []

    class Started(object):
        def __init__(self, cmd, **_k):
            argv.extend(cmd)
            open(cmd[cmd.index("--out") + 1], "w").write("# made up\n")
    try:
        R.subprocess.Popen, R.RUNS, R.wican_port = Started, TMP, lambda: "/fake/port"
        R.start_serial("rollback_x_console.log", 1.0)
    finally:
        R.subprocess.Popen, R.RUNS, R.wican_port = real, runs, port
    check("the rehearsal starts it filtered", "--filtered" in argv, argv)


MUTANTS = (
    ("wican_console.py", "the whole line is kept when a part matches", 'return " ".join(text[a:b] for a, b in out) or None', 'return text if out else None'),
    ("wican_console.py", "a pattern that runs to the end of the line", 'r"subsystem up: 0x[0-9a-fA-F]{1,8}"', 'r"subsystem up: 0x.*"'),
    ("wican_console.py", "the reset reason takes any text", r'\([A-Z0-9_]{1,32}\)"', r'\([^)]*\)"'),
    ("wican_console.py", "the slot takes any text", '_WORD = r"[A-Za-z0-9_]{1,24}"', '_WORD = r"\\S+"'),
    ("wican_console.py", "a line of the application passes for the bootloader's", r"\) boot(?:_comm)?\b", r"\) [a-z]"),
    ("wican_console.py", "the partition table not kept", 'r"boot:\\s+', 'r"not:\\s+'),
    ("wican_console.py", "the gate's line not kept", 'r"gate armed: running "', 'r"gate closed: running "'),
    ("wican_console.py", "the OBD is not guarded", 'UNGUARDED = ("wican_pro",)', 'UNGUARDED = ("wican_pro", "wican_v3")'),
    ("wican_console.py", "no board is let through", "    if board in UNGUARDED:", "    if not board or board in UNGUARDED:"),
    ("wican_console.py", "an empty ruling lifts it", '(environ.get(ALLOWED) or "").strip()', "environ.get(ALLOWED) is not None"),
    ("wican_console.py", "it says REFUSED and goes on", "        raise SystemExit(2)\n", ""),
    ("wican_console.py", "the X2's console is refused too", 'if whose != "wican" or', "if"),
    ("serial_boot_log.py", "the filter is not used", "if args.filtered else redact", "if False else redact"),
    ("serial_boot_log.py", "the cut line at the end is not filtered", 'txt = keep(pending.decode("latin-1"))', 'txt = pending.decode("latin-1")'),
    ("serial_boot_log.py", "a dropped line goes to the screen", "                    dropped += 1\n                    continue\n", "                    dropped += 1\n                    print(raw)\n                    continue\n"),
    ("serial_boot_log.py", "the others not counted", "                    dropped += 1\n                    continue\n", "                    continue\n"),
    ("serial_boot_log.py", "no guard", "        wican_console.check_raw(args.board)\n", "        pass\n"),
    ("console_capture.py", "no guard", "    wican_console.check_raw(whose)\n", ""),
    ("ota_rollback_rehearsal.py", "the rehearsal starts it unfiltered", '"--filtered", ', ""),
    ("gi_board.py", "any text is a ruling", 'or not re.search(r"\\d{4}-\\d\\d-\\d\\d", allowed)', ""),
    ("gi_board.py", "the ruling does not reach the tools", "        out[CONSOLE_ENV] = allowed\n", ""),
)


def mutants():
    left = 0
    for i, (name, what, old, new) in enumerate((("", "control", "", ""),) + MUTANTS):
        d = os.path.join(TMP, "m%d" % i)
        os.makedirs(d)
        for p in glob.glob(os.path.join(HERE, "*.py")) + glob.glob(os.path.join(HERE, "*.json")):
            shutil.copy(p, d)
        if name:
            p = os.path.join(d, name)
            text = open(p, encoding="utf-8").read()
            if text.count(old) != 1:
                print("ERROR     %s: %s: %d matches" % (name, what, text.count(old)))
                left += 1
                continue
            open(p, "w", encoding="utf-8").write(text.replace(old, new))
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, os.path.basename(__file__))], capture_output=True, text=True,
                           env=dict(os.environ, WICAN_CONSOLE_DIR=d))
        hit = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        good = (r.returncode == 0 and not hit) if not name else bool(hit)
        left += not good
        print("%s %s: %s  %s" % (("ok       " if good else "ERROR    ") if not name else "CAUGHT   " if good else "SURVIVED ", name, what,
                                 (hit[0][6:120] if hit else r.stderr[-200:]) if name or not good else ""))
        gi_paths.remove_tree(d)
    print("%d of %d planted faults caught" % (len(MUTANTS) - left, len(MUTANTS)))
    return 1 if left else 0


def main():
    os.makedirs(TMP)
    try:
        if "--mutants" in sys.argv[1:]:
            return mutants()
        for t in (the_filter, the_guard, the_tools):
            t()
    finally:
        gi_paths.remove_tree(TMP)
    print("%d FAIL" % len(FAILS) if FAILS else "all checks pass")
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
