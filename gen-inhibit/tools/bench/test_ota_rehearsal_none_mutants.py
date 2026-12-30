#!/usr/bin/env python3
"""Mutants of ota_rollback_rehearsal.py's log-level-none changes (port step 1a2; gen-inhibit
reviewer, 2026-10-30); test_ota_rehearsal_none.py must fail on each BY A CHECK. A crash is
not a kill, and an edit that does not apply is an error. The unmutated copy runs first, as
the control: if it fails, no mutant is judged and the run exits 1.

    py -3.14 -B gen-inhibit/tools/bench/test_ota_rehearsal_none_mutants.py

Each mutant is a copy of ota_rollback_rehearsal.py in the worktree's scratch/, one edit
applied, loaded by the test through REHEARSAL_DIR. A second or two each. Gen-inhibit
tester, 2026-10-30.
"""
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402

TEST = os.path.join(HERE, "test_ota_rehearsal_none.py")
TARGET = "ota_rollback_rehearsal.py"
BOOT_START = 'if k == "rom" or (k == "reset" and not (cur and cur["banner"] == ["rom"])):'
MUTANTS = [
    ("boots keyed on the bootloader's Loaded line again", BOOT_START, 'if k == "boot_load":'),
    ("every rst: line starts a boot", BOOT_START, 'if k == "rom" or k == "reset":'),
    ("an rst: line never starts a boot", BOOT_START, 'if k == "rom":'),
    ("the ESP-ROM: line is not an event", "        if RE_ROM.search(text):\n", "        if False:\n"),
    ("bootloader lines not counted", '        elif k == "bootloader_log":\n            cur["bootloader_lines"] += 1\n',
     '        elif k == "bootloader_log":\n            pass\n'),
    ("control: the reboot's verdict not required", 'rb.get("verdict") == "PASS"),', "True),"),
    ("control: marked valid read from the page before the reboot",
     'bool(good) and rb.get("found_sha") == good),', 'bool(good) and after.get("elf_sha256") == good),'),
    ("control: up time not required", '(after.get("uptime_ms") or 0) >= GATE_SETTLED_MS),', "True),"),
    ("control: the change row never asked", "    if require_change:\n", "    if False:\n"),
    ("fault: back on the good image not required",
     '("back on the good image afterwards (page elf_sha256)",\n         bool(good) and after.get("elf_sha256") == good),',
     '("back on the good image afterwards (page elf_sha256)",\n         bool(good)),'),
    ("fault: the good image before not required", 'bool(good) and before.get("elf_sha256") == good),', "True),"),
    ("fault: the faulty and good images not compared", "bool(good) and bool(faulty) and good != faulty),", "True),"),
    ("fault: any gap up to 75 s", "gap is not None and 55.0 <= gap <= 75.0),", "gap is not None and gap <= 75.0),"),
    ("_do_ota never reboots", "    if reboot and after is not None:\n", "    if False:\n"),
    ("run_ota_phase reboots no phase", "reboot=judger is judge_control)", "reboot=False)"),
    ("run_ota_phase judges restore as control", 'rows = judger(rec, require_change=label == "control")',
     "rows = judger(rec)"),
    ("reboot_check wants no image", '"--known", "good=%s" % good_sha, "--want", "good"]',
     '"--known", "good=%s" % good_sha, "--first", "good"]'),
    ("reboot_check asks with no hash", "    if not (isinstance(good_sha, str) and len(good_sha) == 64):\n",
     "    if False:\n"),
    ("the bootloader's level is its least verbose marker", 'found[0] if found else "none of the markers"',
     'found[-1] if found else "none of the markers"'),
    ("the appended hash left out of the length", "    if data[23] == 1:\n        off += 32\n",
     "    if False:\n        off += 32\n"),
    ("no checksum alignment", "    off += 15 - off % 16 + 1\n", "    off += 1\n"),
    ("phase_bootloader records no device bootloader", '        rec["device_bootloader"] = dev\n',
     "        pass\n"),
    # the bootloader as a stop condition (2026-12-12, gen-inhibit reviewer, item (c))
    ("phase_bootloader only records again", "    return 0 if not fails else 1\n\n\ndef rejudge", "    return 0\n\n\ndef rejudge"),
    ("phase_bootloader's verdict always PASS", '    rec["verdict"] = "PASS" if not fails else "FAIL"\n    if fails:\n        log("  STOP',
     '    rec["verdict"] = "PASS"\n    if fails:\n        log("  STOP'),
    ("the remainder row judged", "fails = [n for n, ok in rows if not ok and n not in recorded_only]",
     "fails = [n for n, ok in rows if not ok]"),
    ("the identity row not judged", '    recorded_only = ("remainder to 0x8000 is erased",)\n',
     '    recorded_only = ("remainder to 0x8000 is erased", "device bootloader == this project\'s build")\n'),
    ("fault_refusal never refuses", '    if "fault" not in phases:\n        return None\n',
     '    if True:\n        return None\n'),
    ("fault_refusal takes the bootloader phase anywhere in the call",
     '"bootloader" not in phases[:phases.index("fault")]', '"bootloader" not in phases'),
    ("fault_refusal takes a --bootloader-file dump", "    if bootloader_file:\n        return \"the fault",
     "    if False:\n        return \"the fault"),
    ("main ignores fault_refusal", "    if refused:\n        log(\"REFUSED", "    if False:\n        log(\"REFUSED"),
    ("the esptool output keeps the MAC", '            res[k] = RE_ESPTOOL_MAC.sub("MAC: <redacted>", res[k])\n',
     "            pass\n"),
    ("any MAC esptool prints is the unit's", "    return True, m.group(1).lower() == EXPECT_MAC\n",
     "    return True, True\n"),
    # DEVICES-SPEC S1/S3 (2026-11-12): the port from GI_WICAN_DEVICE, and the match recorded
    ("esptool's port a fixed tty, not from GI_WICAN_DEVICE", "    port = wican_port()\n    try:\n        info = esptool_info()",
     '    port = "/dev/ttyACM0"\n    try:\n        info = esptool_info()'),
    # esptool from gi_esptool (2026-11-12, the reviewer's Linux leftovers item 6)
    ("a bare esptool.py again", '    cmd = info["argv"] + ["--chip",', '    cmd = ["esptool.py"] + ["--chip",'),
    # the board is a setting (2026-12-29)
    ("esptool's --chip is always the OBD's", '["--chip", BOARD["esptool_chip"],', '["--chip", "esp32c3",'),
    ("the slots are always the OBD's", 'BOARD["slots"].items()', 'GB.named("wican_v3")["slots"].items()'),
    ("the board's offsets come before the capture's own table", "        m.setdefault(off, label)\n",
     "        m = dict([(o, s) for o, s in m.items() if s != label] + [(off, label)])\n"),
    ("no board named is the OBD", "        return GB.wican()\n",
     '        return GB.named(os.environ.get("GI_WICAN_BOARD") or "wican_v3")\n'),
    ("the run file names no board", '    record["wican_board"] = BOARD["board"]\n', ""),
    ("esptool's refusal not caught", '    except GE.Refused as e:\n        return {"ran": False, "cmd": None, "why": "esptool refused',
     '    except ():\n        return {"ran": False, "cmd": None, "why": "esptool refused'),
    ("the run file names no esptool version", '"esptool_version": info["version"]}', '"esptool_version": None}'),
    ("the otadata read at another address", 'esptool_read("0xd000", "0x2000"', 'esptool_read("0xe000", "0x2000"'),
    ("the bootloader read too short", 'esptool_read("0x0", "0x8000"', 'esptool_read("0x0", "0x7000"'),
    ("the run file keeps no serial_device", 'record["serial_device"] = dict(SERIAL_DEVICE) or None',
     'record["serial_device"] = None'),
    ("an unresolved port is not refused", '            raise SystemExit("REFUSED: %s (nothing run on the board)" % e)\n',
     '            SERIAL_DEVICE.update(port="/dev/ttyACM0")\n'),
]


def main():
    base = gi_paths.scratch("mutants-ota_rehearsal_none")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    killed = errors = 0
    for n, (name, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and src.count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
            errors += 1
            continue
        d = os.path.join(base, "m%d" % n)
        gi_paths.remove_tree(d)
        os.makedirs(d)
        open(os.path.join(d, TARGET), "w", encoding="utf-8", newline="").write(
            src if old is None else src.replace(old, new))
        r = subprocess.run([sys.executable, "-B", TEST], env=dict(os.environ, REHEARSAL_DIR=d),
                           capture_output=True, text=True, timeout=300)
        fails = [l.strip() for l in r.stdout.splitlines() if l.startswith("FAIL ")]
        crashed = "Traceback" in r.stderr or "ran without raising" in r.stdout
        if old is None:
            ok = r.returncode == 0 and not fails and not crashed
            print("%s m0 %s  (exit %d, %d FAIL%s%s)" % ("PASS    " if ok else "FAILED  ", name, r.returncode,
                                                       len(fails), ", CRASHED" if crashed else "",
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
            ", CRASHED" if crashed else "", ("; " + fails[0][:100]) if fails else ""))
        sys.stdout.flush()
    gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control passes" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(main())
