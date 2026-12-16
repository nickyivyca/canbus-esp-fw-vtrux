#!/usr/bin/env python3
"""Harness test for hold_flash.py (spec 6.7 "RAM only"), on a stand-in device: the three reads,
the control, the hold requests and the verdicts. No hardware.

    python3.13 -B gen-inhibit/tools/bench/test_hold_flash.py [--mutants]

--mutants: each mutant of hold_flash.py must make this test print a FAIL line; the unmutated
copy runs first, as the control. Gen-inhibit tester, 2026-12-16.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL_DIR = os.environ.get("GI_HOLD_FLASH_DIR") or HERE    # a mutant's copy, for --mutants
sys.path.insert(0, TOOL_DIR)
sys.path.insert(1, HERE)
import hold_flash as HF  # noqa: E402
import gi_paths  # noqa: E402  scratch/ folders

FAILS = []

BASE = {"ptable": "p0", "nvs": "n0", "otadata": "o0", "phy_init": "y0"}


def data_rec(s):
    return {"exit": 0, "detail": "ok", "data": {"ptable_sha256": s["ptable"], "partitions": [
        {"label": k, "offset": 0, "size": 1, "sha256": v} for k, v in sorted(s.items()) if k != "ptable"]}}


class Fake(object):
    """snaps: the three reads' {label: sha256}; faults: names of what goes wrong."""

    def __init__(self, snaps=(BASE, BASE, BASE), faults=()):
        self.snaps, self.faults = list(snaps), set(faults)
        self.log, self.n, self.held = [], 0, 0

    def read(self, tmp):
        k = self.n
        self.n += 1
        self.log.append("read R%d" % k)
        if "read_fails" in self.faults and k == 1:
            # the exit says failed, the record still carries data: only the exit tells them apart
            return 1, dict(data_rec(self.snaps[k]), detail="the read of nvs failed")
        return 0, data_rec(self.snaps[k])

    def page_state(self):
        return ({"mode": 3 if "armed" in self.faults else 0, "uptime_ms": 1000}, 0.0, 0.1)

    def await_boot(self, before, t):
        self.log.append("boot")
        return None if "no_boot" in self.faults else ({"mode": 0, "uptime_ms": 10}, 1.0, 1.1)

    def post(self, path):
        self.log.append("POST " + path)
        if "unanswered" in self.faults:
            return False
        if "ignored" not in self.faults:
            self.held = 1 if path.endswith("on=1") else 0
        return True

    def hold(self):
        return self.held

    def sleep(self, s):
        self.log.append("sleep %g" % s)


PASSWORD = "stand-in-password-0123"
CONFIG = {"can_datarate": "500K", "can_mode": "normal", "wifi_mode": "AP", "ap_pass": PASSWORD,
          "sta_ssid": "stand-in-network", "port": 3333}


class FakeCfg(Fake):
    """The can-fail's device: a config whose NVS hash follows it (sees: the reads see a store),
    a store refused in a non-OFF mode (403), and a restore that may not land."""

    def __init__(self, faults=()):
        super().__init__(faults=faults)
        self.cfg_text = json.dumps(CONFIG, sort_keys=True)
        self.bodies = []

    def read(self, tmp):
        self.n += 1
        self.log.append("read")
        sees = "unseen" not in self.faults
        nvs = "n-" + str(abs(hash(self.cfg_text)) % 10 ** 8) if sees else "n0"
        return 0, data_rec(dict(BASE, nvs=nvs))

    def load_config(self):
        self.log.append("load")
        return self.cfg_text

    def page_state(self):
        self.pages = getattr(self, "pages", 0) + 1
        st = super().page_state()
        if "armed_at_store" in self.faults and self.pages == 2:      # the second read of the page: the store's
            return (dict(st[0], mode=3),) + st[1:]
        return st

    def store_config(self, body):
        self.log.append("store")
        self.bodies.append(body)
        if "store_refused" in self.faults and len(self.bodies) == 1:
            return 403
        if "restore_fails" in self.faults and len(self.bodies) == 2:
            return 500
        self.cfg_text = body.decode("utf-8")
        return 200


def test_can_fail():
    import bus_settings_bench as BS
    f = FakeCfg()
    code, rec, sec = HF.run_can_fail(f, "/nonexistent/tmp")
    check("can-fail: the store changes NVS: PASS, exit 0, nvs named", code == 0 and rec["verdict"] == "PASS"
          and rec["r2_differs"] == ["nvs"], (code, rec.get("detail")))
    check("can-fail: the order: R1, load, the changed store, a boot, load, R2, the restore, a boot, load, R3",
          f.log == ["read", "boot", "load", "store", "boot", "load", "read", "boot", "store", "boot", "load",
                    "read", "boot"], f.log)
    check("can-fail: the changed store changes only the three fields; the restore is the loaded text byte for byte",
          json.loads(f.bodies[0]) == dict(CONFIG, **BS.CHANGED) and f.bodies[1] == json.dumps(CONFIG, sort_keys=True)
          .encode("utf-8"), f.bodies)
    check("can-fail: the three fields recorded: original, stored, restored; R3 matches R1 (recorded)",
          rec["original"] == BS.three(CONFIG) and rec["store"]["fields"] == BS.CHANGED
          and rec["restored"]["fields"] == BS.three(CONFIG) and rec["r3_matches_r1"] is True, rec)
    check("can-fail: no other loaded value in the record; the guard knows the password",
          PASSWORD in sec and "stand-in-network" in sec and PASSWORD not in json.dumps(rec)
          and "stand-in-network" not in json.dumps(rec))
    f = FakeCfg(faults=["unseen"])
    code, rec, sec = HF.run_can_fail(f, "/nonexistent/tmp")
    check("can-fail: the store changes nothing the read sees: FAIL, exit 1; restored all the same",
          code == 1 and rec["verdict"] == "FAIL" and rec["restored"].get("status") == 200, (code, rec.get("detail")))
    f = FakeCfg(faults=["store_refused"])
    code, rec, sec = HF.run_can_fail(f, "/nonexistent/tmp")
    check("can-fail: the changed store refused (403): VOID, exit 2, no R2; the restore still sent",
          code == 2 and rec["verdict"] == "VOID" and [r["label"] for r in rec["reads"]] == ["R1", "R3"]
          and len(f.bodies) == 2, (code, rec.get("detail"), f.log))
    f = FakeCfg(faults=["armed"])
    code, rec, sec = HF.run_can_fail(f, "/nonexistent/tmp")
    check("can-fail: not in mode OFF: VOID before any read or store", code == 2 and "not 0" in rec["detail"]
          and "store" not in f.log and "read" not in f.log, (code, rec.get("detail"), f.log))
    f = FakeCfg(faults=["armed_at_store"])
    code, rec, sec = HF.run_can_fail(f, "/nonexistent/tmp")
    check("can-fail: armed at the changed store: VOID, nothing changed stored (only the restore's original text)",
          code == 2 and "not in mode 0" in rec["detail"] and f.bodies == [json.dumps(CONFIG, sort_keys=True)
                                                                         .encode("utf-8")], (code, rec.get("detail")))
    f = FakeCfg(faults=["restore_fails"])
    code, rec, sec = HF.run_can_fail(f, "/nonexistent/tmp")
    check("can-fail: a restore that does not land: FAIL, exit 1, named", code == 1 and "RESTORE" in rec["detail"],
          (code, rec.get("detail")))


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else "  -- %r" % (detail,)))
    if not ok:
        FAILS.append(name)


def go(fake, rounds=3, idle=10.0):
    code, rec = HF.run(fake, "/nonexistent/tmp", rounds=rounds, idle=idle)
    return code, rec


def main():
    f = Fake()
    code, rec = go(f)
    check("same before and after: PASS, exit 0", code == 0 and rec["verdict"] == "PASS" and rec["differs"] == [],
          (code, rec.get("detail")))
    uris = ["POST /gen_inhibit_hold?on=1", "POST /gen_inhibit_hold?on=0"] * 3
    check("the order: R0, a boot, the idle, R1, a boot, three on/off rounds, the idle, R2, a boot",
          f.log == ["read R0", "boot", "sleep 10", "read R1", "boot"] + uris + ["sleep 10", "read R2", "boot"], f.log)
    check("each request recorded answered, the page's hold following it",
          [(p["on"], p["answered"], p["page_hold"]) for p in rec["posts"]] == [(1, True, 1), (0, True, 0)] * 3,
          rec["posts"])
    check("the record keeps each read's labels and sha256 only", [r["label"] for r in rec["reads"]] == ["R0", "R1", "R2"]
          and rec["reads"][2]["data"]["partitions"][0].keys() == {"label", "offset", "size", "sha256"})
    for label in ("nvs", "phy_init", "ptable"):
        after = dict(BASE, **{label: "changed"})
        code, rec = go(Fake((BASE, BASE, after)))
        check("%s changed across the requests: FAIL, exit 1, named" % label,
              code == 1 and rec["verdict"] == "FAIL" and rec["differs"] == [label], (code, rec.get("detail")))
    gone = {k: v for k, v in BASE.items() if k != "otadata"}
    code, rec = go(Fake((BASE, BASE, gone)))
    check("a partition missing after the requests: FAIL", code == 1 and rec["differs"] == ["otadata"], rec.get("detail"))
    f = Fake((BASE, dict(BASE, nvs="boot write"), BASE))
    code, rec = go(f)
    check("the control differs (a write with no request): VOID, exit 2, no request sent",
          code == 2 and rec["verdict"] == "VOID" and "control" in rec["detail"]
          and not any(x.startswith("POST") for x in f.log), (code, rec.get("detail"), f.log))
    for fault, why in (("read_fails", "read failed"), ("no_boot", "new boot"), ("unanswered", "NOT answered"),
                       ("ignored", "hold read"), ("armed", "not 0")):
        code, rec = go(Fake(faults=[fault]))
        check("%s: VOID, exit 2" % fault, code == 2 and rec["verdict"] == "VOID" and why in rec["detail"],
              (code, rec.get("detail")))
    f = Fake()
    code, rec = go(f, rounds=1, idle=2.5)
    check("--rounds and --idle used", f.log.count("POST /gen_inhibit_hold?on=1") == 1 and "sleep 2.5" in f.log, f.log)
    test_can_fail()
    print("\n%d failed" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("a missing partition not counted", "    return sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))",
     "    return sorted(k for k in set(a) & set(b) if a.get(k) != b.get(k))"),
    ("the table not compared", '    out = {"ptable": d["ptable_sha256"]}', "    out = {}"),
    ("the control not judged", "        if rec[\"control_differs\"]:\n            raise Void(",
     "        if False:\n            raise Void("),
    ("the page's hold not required", "                if not ok or seen != on:", "                if not ok:"),
    ("an unanswered request accepted", "                if not ok or seen != on:", "                if seen != on and ok:"),
    ("no new boot needed", "        if dev.await_boot(before, t) is None:", "        if False:"),
    ("mode 0 not required", '        if before is None or before[0].get("mode") != 0:\n            raise Void("before %s: %s"',
     '        if before is None:\n            raise Void("before %s: %s"'),
    ("only on=1 sent", "            for on in (1, 0):", "            for on in (1, 1):"),
    ("a failed read accepted", "        if code != 0 or s is None:", "        if s is None and False:"),
    ("R2 compared with R0", '    rec["differs"] = differ(s1, s2)', '    rec["differs"] = differ(s0, s0)'),
    ("no idle before R2", "        dev.sleep(idle)\n        s2 = read(\"R2\")", "        s2 = read(\"R2\")"),
    # --can-fail (2026-12-16)
    ("can-fail: R2 not compared", "        code = 0 if rec[\"r2_differs\"] else 1", "        code = 0"),
    ("can-fail: no restore", "        if original_text is not None:\n            rs = {}",
     "        if False:\n            rs = {}"),
    ("can-fail: the restore sends the changed config", '                status, back, fields = store("restore", original_text.encode("utf-8"))',
     '                status, back, fields = store("restore", json.dumps(BS.changed(cfg0)).encode("utf-8"))'),
    ("can-fail: a store in any mode", '            raise Void("before the %s store: not in mode 0 (OFF)" % label)',
     "            pass"),
    ("can-fail: the changed store not checked", "        if status != 200 or not back or fields != BS.CHANGED:",
     "        if False:"),
    ("can-fail: a failed restore accepted", '            if rs.get("status") != 200 or rs.get("fields") != rec.get("original"):',
     "            if False:"),
]


def mutants():
    base = gi_paths.scratch("mutants-test_hold_flash")
    src = open(os.path.join(HERE, "hold_flash.py"), encoding="utf-8").read()
    killed = errors = 0

    def run(text, n):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "hold_flash.py"), "w", encoding="utf-8") as f:
            f.write(text)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=300, env=dict(os.environ, GI_HOLD_FLASH_DIR=d))
        return r, [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")], "Traceback" in r.stderr

    try:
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
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
