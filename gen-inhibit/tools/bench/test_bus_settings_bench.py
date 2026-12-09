#!/usr/bin/env python3
"""Test of bus_settings_bench.py with no bench: the guard (Q45 condition 3, user, 2026-12-09:
a check that the text holds no value of any other config field, and its can-fail on a planted
value), the changed config, and the verdicts. Every config here is made up.
Gen-inhibit tester, 2026-12-09.

    python3.13 -B test_bus_settings_bench.py [--mutants]
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bus_settings_bench as B   # noqa: E402

FAILS = []


def check(name, ok, detail=""):
    print("  %s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %s" % (detail,)))
    if not ok:
        FAILS.append(name)


CFG = {"wifi_mode": "AP", "ap_ch": "6", "sta_ssid": "made-up-network", "sta_pass": "made-up-pass-1234",
       "ap_pass": "zz9-made-up", "can_datarate": "500K", "can_mode": "normal", "port": "3333",
       "protocol": "slcan", "mqtt": {"url": "mqtt://made-up.example", "user": "nobody-made-up", "pass": "x9x9x9x9"},
       "list": ["alpha-made-up", 12345], "flag": True, "none": None}


def refuses(text, sec):
    try:
        B.guard(text, sec)
    except B.Refused as e:
        return str(e)
    return None


def main():
    sec = B.secrets(CFG)
    check("secrets: the other fields' values of 4 characters or more, nested ones too",
          {"made-up-network", "made-up-pass-1234", "zz9-made-up", "3333", "slcan", "mqtt://made-up.example",
           "nobody-made-up", "x9x9x9x9", "alpha-made-up", "12345"} == sec, sorted(sec))
    check("secrets: the three fields' own values and shorter values are not compared",
          not ({"AP", "500K", "normal", "6", "250K", "silent", "APStation"} & sec))
    # Q45 condition 3's can-fail: a planted value stops the print or the write
    for planted in ("made-up-pass-1234", "x9x9x9x9", "12345", "nobody-made-up"):
        msg = refuses("stored now: {'can_mode': 'silent'} %s" % planted, sec)
        check("guard: a planted %s is refused" % ("value of %d chars" % len(planted)), msg is not None)
        check("guard: ... and the refusal names no value", msg is not None and planted not in msg, msg)
    check("guard: the record of the three fields passes",
          refuses(str(B.three(CFG)) + " " + str(B.CHANGED), sec) is None)
    check("guard: a value inside a longer word is still refused", refuses("xxmade-up-networkxx", sec) is not None)
    ch = B.changed(CFG)
    check("changed: only the three fields differ, each to its CHANGED value",
          {k for k in CFG if CFG[k] != ch[k]} == set(B.FIELDS) and B.three(ch) == B.CHANGED
          and all(ch[k] == CFG[k] for k in CFG if k not in B.FIELDS))
    check("changed: the original is not modified", CFG["can_mode"] == "normal")
    try:
        B.changed({"wifi_mode": "AP", "can_mode": "normal"})
        check("changed: a config without can_datarate is refused", False)
    except B.Refused as e:
        check("changed: a config without can_datarate is refused", "can_datarate" in str(e))

    good = {"original": B.three(CFG), "stored": dict(B.CHANGED),
            "hotspot": {"ok": True, "new_boot": True, "after_s": 9.0, "uptime_before_ms": 50000, "uptime_after_ms": 6000},
            "inhibit": {"live_after_s": 1.9, "answers": 290, "errors": 0, "bus_on": True},
            "observe": {"mode": 1, "device_frames": 0, "errors": 0},
            "restored": {"fields": B.three(CFG), "page": True}}
    v, o = B.judge(good)
    check("judge: everything as specified -> PASS", o == "PASS" and all(x[0] == "PASS" for x in v.values()), v)
    for label, change, key, want in (
            ("the stored values did not land -> VOID", {"stored": B.three(CFG)}, "stored", "VOID"),
            ("no page over the hotspot -> FAIL", {"hotspot": dict(good["hotspot"], ok=False)}, "hotspot", "FAIL"),
            ("no new boot -> FAIL", {"hotspot": dict(good["hotspot"], new_boot=False)}, "hotspot", "FAIL"),
            ("never live -> FAIL", {"inhibit": dict(good["inhibit"], live_after_s=None)}, "inhibit", "FAIL"),
            ("no answers -> FAIL", {"inhibit": dict(good["inhibit"], answers=0)}, "inhibit", "FAIL"),
            ("error frames while armed (250K) -> FAIL", {"inhibit": dict(good["inhibit"], errors=40)}, "inhibit", "FAIL"),
            ("errors not counted -> FAIL", {"inhibit": dict(good["inhibit"], errors=None)}, "inhibit", "FAIL"),
            ("bus_on false -> FAIL", {"inhibit": dict(good["inhibit"], bus_on=False)}, "inhibit", "FAIL"),
            ("device frames in OBSERVE -> FAIL", {"observe": dict(good["observe"], device_frames=12)}, "observe", "FAIL"),
            ("OBSERVE not read as mode 1 -> FAIL", {"observe": dict(good["observe"], mode=0)}, "observe", "FAIL"),
            ("error frames in OBSERVE -> FAIL", {"observe": dict(good["observe"], errors=3)}, "observe", "FAIL"),
            ("not restored -> FAIL", {"restored": {"fields": dict(B.CHANGED), "page": True}}, "restored", "FAIL"),
            ("restore with no page -> FAIL", {"restored": {"fields": B.three(CFG), "page": False}}, "restored", "FAIL")):
        v, o = B.judge(dict(good, **change))
        check("judge: %s" % label, v[key][0] == want and o == want, (v[key], o))
    v, o = B.judge(dict(good, stored=B.three(CFG), inhibit=dict(good["inhibit"], answers=0)))
    check("judge: the stored values did not land, beside a failed check -> VOID (the stimulus was not given)",
          o == "VOID", (v, o))
    # a witness that cannot be judged (run f205, 2026-12-09: its counts None read as FAILs)
    dead = dict(good, witness_clock="VOID: WitnessFailed: the witness thread failed: OSError: x",
                inhibit=dict(good["inhibit"], answers=None, errors=None),
                observe=dict(good["observe"], device_frames=None, errors=None))
    v, o = B.judge(dead)
    check("judge: the witness VOID -> inhibit and observe VOID, the run VOID, not FAIL",
          v["inhibit"][0] == "VOID" and v["observe"][0] == "VOID" and o == "VOID", (v, o))
    v, o = B.judge(dict(dead, inhibit=dict(dead["inhibit"], live_after_s=None)))
    check("judge: the witness VOID, never live on the page -> FAIL stands", v["inhibit"][0] == "FAIL" and o == "FAIL",
          (v["inhibit"], o))
    v, o = B.judge(dict(dead, observe=dict(dead["observe"], mode=0)))
    check("judge: the witness VOID, OBSERVE not mode 1 on the page -> FAIL stands",
          v["observe"][0] == "FAIL" and o == "FAIL", (v["observe"], o))
    v, o = B.judge(dict(dead, restored={"fields": dict(B.CHANGED), "page": True}))
    check("judge: the witness VOID beside a failed restore -> FAIL", o == "FAIL", o)
    v, o = B.judge(dict(good, witness_clock="hardware stamps, offset 0.001 s"))
    check("judge: a witness on a judging clock is judged as before (the control)", o == "PASS", (v, o))
    # the witness is closed before it is read, so it is read with closed_clocked(): clocked() after
    # close() reads every closed witness as dead (run f205's B29)
    src = open(os.path.join(os.path.dirname(os.path.abspath(B.__file__)), "bus_settings_bench.py")).read()
    tail = src[src.index("                wit.close()\n"):]
    check("run: the closed witness is read with closed_clocked(), not clocked()",
          "wit.closed_clocked()" in tail and "wit.clocked()" not in src, "")
    print("PASS" if not FAILS else "FAIL: %d" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("guard never refuses", "    if n:\n        raise Refused(", "    if False:\n        raise Refused("),
    ("nested values not compared", "    if isinstance(x, dict):\n        for v in x.values():\n            yield from _values(v)",
     "    if isinstance(x, dict):\n        return"),
    ("numbers not compared", "    elif isinstance(x, (str, int, float)):", "    elif isinstance(x, str):"),
    ("the length floor at 16", "MIN_SECRET = 4", "MIN_SECRET = 16"),
    ("errors while armed not judged", "    if inh.get(\"errors\") != 0:", "    if False:"),
    ("OBSERVE frames not judged", "    if ob.get(\"device_frames\") != 0:", "    if False:"),
    ("restore not judged", "if rs.get(\"fields\") == rec.get(\"original\") and rs.get(\"page\")", "if True"),
    ("the stored check not VOID", "    overall = \"VOID\" if v[\"stored\"][0] == \"VOID\" else", "    overall ="),
    ("a witness VOID read as FAIL", "    if isinstance(wc, str) and wc.startswith(\"VOID\"):", "    if False:"),
    ("a VOID part read as PASS", "(\"VOID\" if \"VOID\" in order else \"PASS\")", "\"PASS\""),
    ("the closed witness read with clocked()", "frames, errs, clock = wit.closed_clocked()",
     "frames, errs, clock = wit.clocked()"),
]


def mutants():
    top = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], capture_output=True, text=True).stdout.strip()
    root = os.path.join(top, "scratch", "gen-inhibit-tests")
    os.makedirs(root, exist_ok=True)
    base = tempfile.mkdtemp(prefix="bus_settings_mutants-", dir=root)
    killed = 0
    try:
        src = open(os.path.join(HERE, "bus_settings_bench.py")).read()
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("ERROR    %s: the edit matched %d times" % (name, src.count(old)))
                continue
            d = os.path.join(base, "m")
            if os.path.isdir(d):
                shutil.rmtree(d)
            os.makedirs(d)
            shutil.copy2(os.path.join(HERE, "test_bus_settings_bench.py"), d)
            open(os.path.join(d, "bus_settings_bench.py"), "w").write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", "test_bus_settings_bench.py"], cwd=d, capture_output=True,
                               text=True, env=dict(os.environ, PYTHONPATH=HERE))
            k = r.returncode != 0 and "Traceback" not in r.stderr
            killed += k
            print("%s %s" % ("killed  " if k else "SURVIVED", name))
        print("%d of %d killed" % (killed, len(MUTANTS)))
    finally:
        shutil.rmtree(base)
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
