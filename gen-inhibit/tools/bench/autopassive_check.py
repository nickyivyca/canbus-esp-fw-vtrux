#!/usr/bin/env python3
"""The autopassive build's bench check: power-on cycles of autoarm_boot_to_live.py, judged.

Gen-inhibit tester, 2026-12-10, the gen-inhibit reviewer's job of that day (the autopassive
variant, GEN_INHIBIT_AUTOARM=GEN_INHIBIT_PASSIVE, gen-inhibit/main 7c593a3b; user Q49 and Q53,
the parked truck steps). A measurement image, not the flight build: no VERIFICATION.md entry
rests on this; the run record goes in reverse-it.

Each record is autoarm_boot_to_live.py's, from a --power-on-at cycle (the bench supply's output
off before the replay, on into it), with its witness log beside it (witness_raw, the Kvaser's
"(t) can0 ID#DATA" lines on the wire clock). Every rule is on what follows the boot
(boot_wire on the wire, the reads after the on on the page):

  boot      a boot after the on (boot_epoch and boot_wire), and no page read answered before
            the on (supply.reads_before_on 0: the device was unpowered).
  mode      spec 3.1, the auto-arm build: every page read after the boot reads mode 4 (PASSIVE),
            and at least one was read; on the wire, every 0x7F1 after the boot has diag_mode 4
            and diag_flags bit3 (autoarm_build) set.
  wouldlive spec 3.1 item 3: would-be-live once the gate passes. At least one 0x7F8 after the
            boot with diag_arm_block 0, diag_would_tx higher on the last such page than on the
            first (would-transmits counting), and at least one page read with inhibit_live true.
  no051     spec 3.1 item 2: the witness sees no 0x051 from the device. provenance_classifier
            (in the record) attributes 0 frames to the device and device_0x051_after_boot is 0.
            A witness that did not keep up (witness_count.kept_up false) makes the cycle VOID.
  pages     spec 10: 0x7F1, 0x7F2, 0x7F3, 0x7F8 and 0x7F9 each on the wire after the boot,
            decoded through gi_diag with none undecodable; diag_schema_ver (0x7F1) and
            diag_schema_ver_build (0x7F3) read SCHEMA (13 since Q103 and Q104; 12 since Q96;
            11 before) on every page;
            every 0x7F3's diag_build_id is
            the first four bytes of the image's hash (--image).

A cycle is PASS when every rule holds, VOID when it has no boot or the witness did not keep
up, else FAIL. The whole is PASS when every cycle is PASS, else FAIL if any cycle FAILs, else
VOID. Exit 0, 1 or 3 (VOID); 2 refused (no records, an unreadable record or image).

    python3.13 -B autopassive_check.py --image <autopassive .bin> --out <summary.json> <record.json> ...
"""
import argparse
import gzip
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

DIAG_IDS = (0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9)
SCHEMA = 13                 # diag schema 13 since Q103 and Q104 (gen-inhibit/main 69ca7cd7, 2026-12-16)
MODE_PASSIVE = 4
AUTOARM_BIT = 0x08          # diag_flags bit3 autoarm_build
R_MODE, R_LIVE, R_BLOCK = 2, 3, 4   # autoarm_boot_to_live's read tuple


def image_sha(path):
    import autoarm_supply_cases as AS
    return AS.image_sha(path)


def witness_frames(path):
    """[(t, id, hex)] of the diag ids in a witness log, in file order."""
    out = []
    with gzip.open(path, "rt") as fh:
        for ln in fh:
            try:
                ts, _bus, f = ln.split()
                i, d = f.split("#")
                t, i = float(ts.strip("()")), int(i, 16)
            except ValueError:
                continue
            if i in DIAG_IDS:
                out.append((t, i, d))
    return out


def decode(frames):
    import gi_diag
    pages, dec = gi_diag.decode_pages(frames, None, decode_choices=False)
    return pages, dec


def build_id_of(sha):
    """diag_build_id as decoded for an image hash. The DBC: "hash byte 0 most significant, sent
    little-endian, so this unsigned value printed as eight hex digits reads as the hash's first
    four bytes in order"."""
    return int(sha[:8], 16)


def judge(rec, pages, sha):
    """{rule: (ok, detail)} and the cycle's verdict, from a record and its decoded pages
    [(t, id, page)] on the wire clock."""
    res = {}
    boot, boot_wire = rec.get("boot_epoch"), rec.get("boot_wire")
    before = (rec.get("supply") or {}).get("reads_before_on")
    res["boot"] = (boot is not None and boot_wire is not None and before == 0,
                   "boot_epoch %s, boot_wire %s, reads before the on %s" % (boot, boot_wire, before))
    reads = [r for r in rec.get("reads") or [] if r and r[R_MODE] is not None]
    after = [(t, i, p) for t, i, p in pages if boot_wire is not None and t >= boot_wire]
    by = {i: [p for _t, j, p in after if j == i] for i in DIAG_IDS}
    s1 = [p for p in by[0x7F1] if isinstance(p, dict)]
    bad_mode = sorted({r[R_MODE] for r in reads if r[R_MODE] != MODE_PASSIVE})
    bad_w = [(int(p["diag_mode"]), int(p["diag_flags"])) for p in s1
             if int(p["diag_mode"]) != MODE_PASSIVE or not int(p["diag_flags"]) & AUTOARM_BIT]
    res["mode"] = (bool(reads) and not bad_mode and bool(s1) and not bad_w,
                   "%d page reads, modes other than 4: %s; %d 0x7F1, not mode 4 with autoarm_build: %s"
                   % (len(reads), bad_mode, len(s1), bad_w[:5]))
    s8 = [p for p in by[0x7F8] if isinstance(p, dict)]
    zero = [int(p["diag_would_tx"]) for p in s8 if int(p["diag_arm_block"]) == 0]
    live_reads = [r for r in reads if r[R_LIVE]]
    counting = len(zero) >= 2 and zero[-1] > zero[0]
    res["wouldlive"] = (bool(zero) and counting and bool(live_reads),
                        "%d 0x7F8 with arm_block 0 (would_tx %s -> %s); %d page reads would-be-live"
                        % (len(zero), zero[0] if zero else None, zero[-1] if zero else None, len(live_reads)))
    prov = rec.get("provenance") or {}
    dev, dev_after = prov.get("device_frames"), rec.get("device_0x051_after_boot")
    res["no051"] = (dev == 0 and dev_after == 0,
                    "device 0x051 by provenance %s, after the boot %s" % (dev, dev_after))
    undec = sum(1 for _t, _i, p in after if not isinstance(p, dict))
    missing = ["0x%03X" % i for i in DIAG_IDS if not [p for p in by[i] if isinstance(p, dict)]]
    s3 = [p for p in by[0x7F3] if isinstance(p, dict)]
    schema = sorted({int(p["diag_schema_ver"]) for p in s1} | {int(p["diag_schema_ver_build"]) for p in s3})
    want_id = build_id_of(sha) if sha else None
    ids = sorted({int(p["diag_build_id"]) for p in s3})
    res["pages"] = (not missing and undec == 0 and schema == [SCHEMA] and ids == [want_id],
                    "pages per id %s, missing %s, undecodable %d, schema %s, build_id %s (want %s)"
                    % ({"0x%03X" % i: len(by[i]) for i in DIAG_IDS}, missing, undec, schema,
                       ["%08x" % x for x in ids], "%08x" % want_id if want_id is not None else None))
    kept = (rec.get("witness_count") or {}).get("kept_up")
    if not res["boot"][0]:
        verdict = "VOID: no boot after the on (or a read before it)"
    elif not kept:
        verdict = "VOID: the witness did not keep up (%s)" % rec.get("witness_count")
    elif all(ok for ok, _d in res.values()):
        verdict = "PASS"
    else:
        verdict = "FAIL: " + ", ".join(k for k, (ok, _d) in res.items() if not ok)
    return res, verdict


def check(paths, image):
    sha = image_sha(image)
    if not sha:
        raise ValueError("no image hash in %s" % image)
    cycles = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            rec = json.load(f)
        wl = os.path.join(os.path.dirname(os.path.abspath(p)), rec["witness_raw"])
        pages, _dec = decode(witness_frames(wl))
        res, verdict = judge(rec, pages, sha)
        cycles.append({"record": os.path.basename(p), "verdict": verdict,
                       "rules": {k: {"ok": ok, "detail": d} for k, (ok, d) in res.items()},
                       "capture": rec.get("capture"), "power_on_at": rec.get("power_on_at")})
    vs = [c["verdict"] for c in cycles]
    whole = ("PASS" if vs and all(v == "PASS" for v in vs)
             else "FAIL" if any(v.startswith("FAIL") for v in vs) else "VOID")
    return {"tool": "autopassive_check.py", "image": os.path.basename(image), "image_sha256": sha,
            "verdict": whole, "cycles": cycles}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("records", nargs="*")
    a = ap.parse_args(argv)
    if not a.records:
        print("REFUSED: no records")
        return 2
    try:
        s = check(a.records, a.image)
    except (OSError, ValueError, KeyError) as e:
        print("REFUSED: %s: %s" % (type(e).__name__, e))
        return 2
    with open(a.out, "w", encoding="ascii") as f:
        json.dump(s, f, indent=1)
    for c in s["cycles"]:
        print("%s: %s" % (c["record"], c["verdict"]))
        for k, r in c["rules"].items():
            print("  %-9s %s  %s" % (k, "ok  " if r["ok"] else "FAIL", r["detail"]))
    print("autopassive check: %s" % s["verdict"])
    return {"PASS": 0, "FAIL": 1}.get(s["verdict"], 3)


if __name__ == "__main__":
    sys.exit(main())
