#!/usr/bin/env python3
"""Mutants of ota_rollback_rehearsal.py's unit and image reads; test_ota_rehearsal_identity.py
must fail on each BY A CHECK. A crash is not a kill, and an edit that does not apply is an
error. The unmutated copy runs first as the control.

    py -3.14 -B gen-inhibit/tools/bench/test_ota_rehearsal_identity_mutants.py

Each mutant is a copy of ota_rollback_rehearsal.py in the worktree's scratch/, one edit
applied, run through REHEARSAL_DIR. Gen-inhibit tester, 2026-10-25.
"""
import os
import shutil
import subprocess
import sys
import gi_paths  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
TEST = os.path.join(HERE, "test_ota_rehearsal_identity.py")
TARGET = "ota_rollback_rehearsal.py"
UNIT_ROW = '        ("the connected AP is the expected unit (BSSID, value-blind)",\n         state.get("unit_matches") is True),\n'
MUTANTS = [
    (None, None, None),
    ("device_state asks /check_status first, by a built path", '    gi = http_json("/gen_inhibit")\n',
     '    http_json("/check_" + "status")\n    gi = http_json("/gen_inhibit")\n'),
    ("unit_check compares 10 digits", 'if got == want else (False', 'if got[:10] == want[:10] else (False'),
    ("unit_check passes with no reading", '    if got is None:\n        return False, why\n',
     '    if got is None:\n        return True, why\n'),
    ("unit_check takes a short expectation", '    if len(want) != 12:\n', '    if not want:\n'),
    ("unit_check names both values", '(False, "the connected BSSID does not match")',
     '(False, "the connected BSSID %s does not match %s" % (got, want))'),
    ("connected_bssid takes the first of two", '    if len(found) != 1:\n', '    if not found:\n'),
    ("connected_bssid misses the Windows 11 form", r'r"^\s*(?:AP )?BSSID\s*:\s*(\S+)"', r'r"^\s*BSSID\s*:\s*(\S+)"'),
    # Linux (2026-11-12, the reviewer's Linux leftovers item 6)
    ("connected_bssid on Linux reads netsh", '    win = (platform or sys.platform) == "win32"\n    tool = "netsh"',
     '    win = True\n    tool = "netsh"'),
    ("connected_bssid on Linux takes inactive APs too",
     '[ln[len("yes:"):] for ln in out.splitlines() if ln.startswith("yes:")]',
     '[ln.split(":", 1)[1] for ln in out.splitlines() if ":" in ln]'),
    ("connected_bssid ignores nmcli's exit code", '    elif getattr(r, "returncode", 0) != 0:\n', "    elif False:\n"),
    ("ota_precondition ignores the unit", UNIT_ROW + '        ("mode is 0", state["mode"] == 0),\n        ("not live", state["inhibit_live"] is False),\n        ("bus not ours"',
     '        ("the connected AP is the expected unit (BSSID, value-blind)",\n         True),\n'
     '        ("mode is 0", state["mode"] == 0),\n        ("not live", state["inhibit_live"] is False),\n        ("bus not ours"'),
    ("phase_verify ignores the unit", UNIT_ROW + '        ("reading is >= 60 s',
     '        ("the connected AP is the expected unit (BSSID, value-blind)",\n         True),\n        ("reading is >= 60 s'),
    ("phase_verify does not compare the image",
     'bool(good.get("elf_sha256")) and state.get("elf_sha256") == good.get("elf_sha256")', 'True'),
    ("device_state records the expected id", '        "unit_why": why,\n',
     '        "unit_why": why,\n        "unit": expect_device_id,\n'),
    ("image_facts reads no elf_sha256", 'version, elf = desc["version"], desc["elf_sha256"]',
     'version, elf = desc["version"], None'),
    # the phone carries the host (2026-12-04, B27 on madhouse-debian)
    ("connected_bssid ignores the phone", "    if adb:\n        return phone_bssid(adb, run)\n",
     "    if False:\n        return phone_bssid(adb, run)\n"),
    ("an unusable block falls back to nmcli",
     "    adb, why = phone_settings(os.environ if environ is None else environ)\n    if why:\n        return None, why\n",
     "    adb, why = phone_settings(os.environ if environ is None else environ)\n"),
    ("phone_settings takes any wifi as the phone", '    if cfg.get("wifi") != "adb":\n        return None, None\n', ""),
    ("phone_bssid ignores not connected", "    if not RE_PHONE_CONNECTED.search(out):\n", "    if False:\n"),
    ("phone_bssid takes the first of two", "    if len(found) == 1:\n", "    if found:\n"),
    ("phone_bssid ignores adb's exit code", '        return None, "adb exit %s" % r.returncode\n', "        pass\n"),
    ("phone_bssid names the adb argv", '        return None, "adb failed (%s)" % type(e).__name__\n',
     '        return None, "adb failed (%s) %s" % (type(e).__name__, adb)\n'),
    ("read_after never selects", "        if select is not None:\n            try:\n                ok, why = select()",
     "        if False:\n            try:\n                ok, why = select()"),
    ("read_after keeps no rejoin", '            rejoins.append({"after_try": i + 1, "ok": bool(ok), "why": str(why)[:200]})\n',
     "            pass\n"),
    ("read_after stops at a select that raises", '                ok, why = False, "select raised %s" % type(e).__name__\n',
     "                return None, rejoins\n"),
    ("read_after has no gap", "        sleep(AFTER_GAP_S)\n", ""),
    ("_do_ota hands no rejoin to read_after", "read_after(args.expect_device_id, select)",
     "read_after(args.expect_device_id)"),
    # each phase's first read rejoins (2026-12-04, after the control phase found no route)
    ("phase_read hands read_after no select", "    state, rejoins = (after or read_after)(expect_device_id, select)\n",
     "    state, rejoins = (after or read_after)(expect_device_id, None)\n"),
    ("phase_read reads on after a refused block",
     '        return {"state": None, "rejoins": [], "why": "the hotspot rejoin settings: %s" % e,\n'
     '                "select": None, "how": None}\n',
     "        select, how = None, None\n"),
    ("phase_read gives no why for no page", '"why": None if state is not None else "no page from the device in %d reads" % AFTER_TRIES}',
     '"why": None}'),
    ("baseline reads the page directly", '    log("=== baseline ===")\n    first = phase_read(args.expect_device_id)\n    state = first["state"]\n',
     '    log("=== baseline ===")\n    first = {"rejoins": [], "why": None, "state": device_state(args.expect_device_id)}\n    state = first["state"]\n'),
    ("verify reads the page directly", '    log("=== verify ===")\n    first = phase_read(args.expect_device_id)\n    state = first["state"]\n',
     '    log("=== verify ===")\n    first = {"rejoins": [], "why": None, "state": device_state(args.expect_device_id)}\n    state = first["state"]\n'),
    ("_do_ota goes on with no page", '    if before is None:\n        log("  FAIL: %s: nothing sent" % first["why"])\n',
     '    if False:\n        log("  FAIL: %s: nothing sent" % first["why"])\n'),
    ("_do_ota keeps no first rejoins on a FAIL", '                "rejoins_before": first["rejoins"]}, 1\n', "                }, 1\n"),
    ("verify keeps no rejoins", '"assume_settled": bool(args.assume_settled), "rejoins": first["rejoins"]}',
     '"assume_settled": bool(args.assume_settled)}'),
]


def main():
    base = gi_paths.scratch("mutants-ota_rehearsal_identity")
    src = open(os.path.join(HERE, TARGET), encoding="utf-8", newline="").read()
    killed = errors = 0
    control_ok = False
    for n, (name, old, new) in enumerate(MUTANTS):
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
        crashed = "Traceback" in r.stderr or "ran without raising" in r.stdout or "the module loads" in r.stdout
        if old is None:
            control_ok = r.returncode == 0 and not fails and not crashed
            print("%s control: the unmutated copy  (exit %d, %d FAIL)" % (
                "PASS    " if control_ok else "FAILED  ", r.returncode, len(fails)))
            continue
        dead = bool(fails) and not crashed
        killed += dead
        print("%s m%d %s  (exit %d, %d FAIL%s%s)" % (
            "KILLED  " if dead else "SURVIVED", n, name, r.returncode, len(fails),
            ", CRASHED" if crashed else "", ("; " + fails[0][:100]) if fails else ""))
        sys.stdout.flush()
    gi_paths.remove_tree(base)
    total = len(MUTANTS) - 1
    print("\n%d of %d killed by a check, %d errors; the control %s" % (
        killed, total, errors, "passes" if control_ok else "FAILS"))
    return 0 if killed == total and not errors and control_ok else 1


if __name__ == "__main__":
    sys.exit(main())
