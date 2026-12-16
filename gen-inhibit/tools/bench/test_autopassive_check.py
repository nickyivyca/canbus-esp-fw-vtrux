#!/usr/bin/env python3
"""Harness test for autopassive_check.py (gen-inhibit tester, 2026-12-10).

Made-up autoarm_boot_to_live records, each with a witness log of diag pages encoded by the
diag DBC's layout (schema 13 since Q103 and Q104, 2026-12-16; 12 since Q96; 11 before), in this run's scratch folder;
decoded through gi_diag from git
as on the bench. A good cycle passes; each planted fault fails its rule (or voids the cycle);
the whole verdict and the exit codes follow the cycles; refusals.

    python3.13 -B gen-inhibit/tools/bench/test_autopassive_check.py
"""
import gzip
import json
import os
import shutil
import stat
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import autopassive_check as AP  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
SHA = "30356025" + "48c77d6aeb63910012a335863d0e3c923ee00c549d8c10dacd9403d7"
FAILS = []


def check(name, ok, detail=""):
    print("  %s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  (%s)" % detail))
    if not ok:
        FAILS.append(name)


def p7f1(mode=4, flags=0x0A, schema=13):
    return bytes([schema, 0, mode, flags, 0, 0]) + struct.pack("<H", 5000)


def p7f2():
    return struct.pack("<I", 0) + bytes([0, 0, 0, 0])


def p7f3(sha=SHA, schema=13, swap=False):
    """diag_build_id as the DBC packs it: hash byte 0 most significant, sent little-endian
    (swap: the hash's bytes sent in order, which decodes to them reversed)."""
    bid = bytes.fromhex(sha[:8]) if swap else struct.pack("<I", int(sha[:8], 16))
    return bid + b"\x00\x00" + bytes([schema, 0])


def p7f8(block, would):
    return bytes([0, 0, block]) + struct.pack("<I", would) + b"\x00"


def p7f9():
    return struct.pack("<II", 0, 0)


def frames(boot_wire=100.0, n=8, live_from=3, **kw):
    """One page set per second from 1 s before the boot to n s after; arm_block 1 before
    live_from s, then 0 with would_tx counting."""
    out = []
    for k in range(-1, n):
        t = boot_wire + k + 0.5
        block = 1 if k < live_from else 0
        would = 0 if k < live_from else (k - live_from + 1) * 37
        page = {0x7F1: kw.get("f1", p7f1)(), 0x7F2: p7f2(), 0x7F3: kw.get("f3", p7f3)(),
                0x7F8: kw.get("f8", p7f8)(block, would), 0x7F9: p7f9()}
        for i, d in sorted(page.items()):
            if i in kw.get("drop", ()):
                continue
            out.append((t + i * 1e-4, i, d))
    out += [(boot_wire + 0.3, 0x051, bytes(8))]
    return sorted(out)


def record(**over):
    reads = [(1000.0 + k, 1000 * k, 4, k >= 3, "" if k >= 3 else "gate", "POWERON", None, 0, 0, 0, 0)
             for k in range(1, 8)]
    r = {"boot_epoch": 1000.0, "boot_wire": 100.0, "supply": {"reads_before_on": 0},
         "reads": reads, "provenance": {"device_frames": 0}, "device_0x051_after_boot": 0,
         "witness_count": {"sent": 10, "logged": 12, "kept_up": True},
         "capture": "scottsvalley_armable_300s.log", "power_on_at": 20.0}
    r.update(over)
    return r


def write(folder, name, rec, fr):
    wl = name + "_witness.log.gz"
    with gzip.open(os.path.join(folder, wl), "wt") as fh:
        for t, i, d in fr:
            fh.write("(%.6f) can0 %03X#%s\n" % (t, i, d.hex().upper()))
    rec = dict(rec, witness_raw=wl)
    p = os.path.join(folder, name + ".json")
    with open(p, "w", encoding="ascii") as f:
        json.dump(rec, f)
    return p


def image(folder, sha=SHA):
    import autoarm_supply_cases as AS
    p = os.path.join(folder, "img.bin")
    with open(p, "wb") as f:
        f.write(b"\xE9" + b"\x00" * (AS.APP_ELF_SHA_OFF - 1) + bytes.fromhex(sha) + b"\x00" * 64)
    return p


def one(folder, name, rec, fr, img):
    p = write(folder, name, rec, fr)
    return AP.check([p], img)["cycles"][0]


def rm_error(func, path, _exc):
    os.chmod(path, stat.S_IWRITE)
    func(path)


def cases(d):
    img = image(d)
    good = one(d, "good", record(), frames(), img)
    check("good: PASS", good["verdict"] == "PASS", good)
    faults = {
        "a page read in mode 3": ("mode", record(reads=record()["reads"][:-1] + [
            (1008.0, 8000, 3, True, "", "POWERON", None, 0, 0, 0, 0)]), frames()),
        # no read at all also leaves no read would-be-live
        "no page read after the boot": (("mode", "wouldlive"), record(reads=[]), frames()),
        "a 0x7F1 in mode 3": ("mode", record(), frames(f1=lambda: p7f1(mode=3))),
        "autoarm_build clear on 0x7F1": ("mode", record(), frames(f1=lambda: p7f1(flags=0x02))),
        "never arm_block 0": ("wouldlive", record(), frames(live_from=99)),
        "would_tx flat": ("wouldlive", record(), frames(f8=lambda b, w: p7f8(b, 0))),
        "no page read would-be-live": ("wouldlive", record(reads=[r[:3] + (False,) + r[4:]
                                                                 for r in record()["reads"]]), frames()),
        "a device 0x051 (provenance)": ("no051", record(provenance={"device_frames": 1}), frames()),
        "a device 0x051 after the boot": ("no051", record(device_0x051_after_boot=2), frames()),
        "no 0x7F9 on the wire": ("pages", record(), frames(drop=(0x7F9,))),
        "no 0x7F2 on the wire": ("pages", record(), frames(drop=(0x7F2,))),
        "0x7F3 names another image": ("pages", record(), frames(f3=lambda: p7f3(sha="deadbeef" + SHA[8:]))),
        # the byte order the first version of the tool expected (bench, 2026-12-10: the device's
        # 0x7F3 read 30356025 for image 30356025... and that version wanted 25603530)
        "0x7F3 build id byte-swapped": ("pages", record(), frames(f3=lambda: p7f3(swap=True))),
    }
    for k, (name, (rule, rec, fr)) in enumerate(faults.items()):
        rules = rule if isinstance(rule, tuple) else (rule,)
        c = one(d, "f%d" % k, rec, fr, img)
        check("%s: FAIL on rule(s) %s only" % (name, "+".join(rules)),
              c["verdict"].startswith("FAIL") and all(not c["rules"][r]["ok"] for r in rules)
              and all(v["ok"] for r, v in c["rules"].items() if r not in rules), c)
    v1 = one(d, "v1", record(boot_wire=None), frames(), img)
    check("no boot on the wire: VOID", v1["verdict"].startswith("VOID"), v1)
    v2 = one(d, "v2", record(supply={"reads_before_on": 1}), frames(), img)
    check("a read before the on: VOID", v2["verdict"].startswith("VOID"), v2)
    v3 = one(d, "v3", record(witness_count={"sent": 10, "logged": 5, "kept_up": False}), frames(), img)
    check("witness not kept up: VOID", v3["verdict"].startswith("VOID"), v3)
    pages_before = frames()
    # pages only before the boot do not count
    early = [(t - 50.0, i, x) for t, i, x in pages_before]
    e = one(d, "early", record(), early, img)
    check("pages only before the boot: FAIL", e["verdict"].startswith("FAIL") and not e["rules"]["pages"]["ok"], e)
    # the whole and the exit codes
    pg = write(d, "wg", record(), frames())
    pf = write(d, "wf", record(), frames(drop=(0x7F9,)))
    pv = write(d, "wv", record(witness_count={"kept_up": False}), frames())
    out = os.path.join(d, "s.json")
    check("all PASS: exit 0", AP.main(["--image", img, "--out", out, pg, pg]) == 0)
    check("a FAIL among them: exit 1", AP.main(["--image", img, "--out", out, pg, pf, pv]) == 1)
    check("PASS and VOID: exit 3", AP.main(["--image", img, "--out", out, pg, pv]) == 3)
    check("summary names the image hash", json.load(open(out))["image_sha256"] == SHA)
    check("no records: refused (2)", AP.main(["--image", img, "--out", out]) == 2)
    check("missing record: refused (2)", AP.main(["--image", img, "--out", out, os.path.join(d, "nope.json")]) == 2)
    check("an image with no hash: refused (2)",
          AP.main(["--image", os.path.join(d, "nope.bin"), "--out", out, pg]) == 2)


def main():
    d = os.path.join(ROOT, "scratch", "test-autopassive-check", time.strftime("%Y%m%dT%H%M%S"))
    os.makedirs(d)
    try:
        cases(d)
    finally:
        try:
            shutil.rmtree(d, onerror=rm_error)
        except OSError as e:
            print("could not remove %s: %s" % (d, e))
    print("%s, %d failed" % ("PASS" if not FAILS else "FAIL", len(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__":
    sys.exit(main())
