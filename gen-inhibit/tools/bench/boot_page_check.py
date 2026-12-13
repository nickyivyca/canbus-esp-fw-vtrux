#!/usr/bin/env python3
"""Spec 12.4 row "the page names the bootloader" (spec 11, `boot_sha256`), the bench check.
Gen-inhibit tester, 2026-12-13 (the gen-inhibit reviewer's job 2 on gen-inhibit/main 8adf6e80).

    python3.13 -B boot_page_check.py page --label L --out page.json [--tries N]
    python3.13 -B boot_page_check.py judge --board B.bin --other O.bin \\
        --step LABEL board|other READ.json PAGE.json [ENSURE.json] ... --out judge.json

The row: "on the bench, `boot_sha256` on the page equals the SHA-256 of the board's
`bootloader.bin` and of the bytes read at `0x0` over USB, and it changes when another bootloader
is written there". Spec 11: `boot_sha256` is "the SHA-256, in hex, of the bootloader image stored
at `0x0`, over the length that the image's header gives", computed once, at the first page request.

`page` reads /gen_inhibit once (page_state.read_page; never /check_status), up to --tries times
3 s apart, and records boot_sha256, elf_sha256, uptime_ms, reset_reason and mode, with the time.

`judge` reads the records a run made, in order, one --step per state of 0x0:
  LABEL      a name for the step;
  board|other  which file should be at 0x0: --board (the board's bootloader.bin, shared/boards
             B8) or --other (another bootloader: the can-fail);
  READ.json  `wican_boot.py read --built <that file>`: the bytes read at 0x0 over USB;
  PAGE.json  `boot_page_check.py page` after that read (its release resets the WiCAN, so the
             page's first request after it computes the value again);
  ENSURE.json  `wican_boot.py ensure --built <that file>`: the write of that file at 0x0
             (needed on every step after the first; the first step is the board's, as found).
Each step passes when:
  - the ensure record (if any) is wican_boot.py ensure, exit 0, for that file;
  - the read record is wican_boot.py read, exit 0, for that file, and the bytes read are the
    file's bytes (their SHA-256 is the file's);
  - the page record has a page whose boot_sha256 is 64 lower-case hex, equal to the SHA-256 of
    the file over the length its header gives (header_len, from ESP-IDF's published image
    format: 24-byte header, segments, padding to a 16-byte boundary with the checksum as its
    last byte, then 32 bytes when hash_appended);
  - the records come in the order ensure, read, page.
The run passes when every step passes, the first step is the board's, every later step has an
ensure record, and at least one step is the other's. Since each step's page must equal its own
file's value, an other step's page then differs from the board step's ("it changes"), unless
the two files give the same value: then the run is VOID, since the can-fail could not fail.

Exit: 0 PASS, 1 FAIL, 3 VOID, 2 refused (a record or file cannot be read, or bad arguments).
Tested by test_boot_page_check.py.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import page_state as PS  # noqa: E402  read_page(timeout)

PAGE_FIELDS = ("boot_sha256", "elf_sha256", "uptime_ms", "reset_reason", "mode")
HEX64 = re.compile(r"[0-9a-f]{64}")


def header_len(data):
    """The length an ESP image's header gives (ESP-IDF's esp_image_header_t and segment
    headers, esptool's layout): None when data is not such an image or is shorter."""
    if len(data) < 24 or data[0] != 0xE9:
        return None
    pos = 24
    for _ in range(data[1]):
        if pos + 8 > len(data):
            return None
        _addr, size = struct.unpack("<II", data[pos:pos + 8])
        pos += 8 + size
    pos += 15 - (pos % 16)       # padding: the checksum is the last byte of a 16-byte block
    pos += 1                     # the checksum
    if data[23] == 1:            # hash_appended
        pos += 32
    return pos if pos <= len(data) else None


def file_facts(path):
    data = open(path, "rb").read()
    n = header_len(data)
    return {"path": os.path.abspath(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "header_len": n, "value": hashlib.sha256(data[:n]).hexdigest() if n else None}


def epoch(stamp):
    """wican_boot.py's "when" (%Y-%m-%dT%H:%M:%S%z) as an epoch, or None."""
    try:
        return time.mktime(time.strptime(stamp[:19], "%Y-%m-%dT%H:%M:%S")) if stamp else None
    except ValueError:
        return None


def load(path):
    with open(path, encoding="utf-8") as f:
        r = json.load(f)
    if not isinstance(r, dict):
        raise ValueError("%s is not a JSON object" % path)
    return r


def judge_step(step, files):
    """The failures of one step, as lines."""
    bad = []
    f = files[step["expect"]]
    e = step.get("ensure")
    if e is not None:
        if e.get("tool") != "wican_boot.py" or e.get("op") != "ensure":
            bad.append("the ensure record is not wican_boot.py ensure")
        if e.get("exit") != 0:
            bad.append("the ensure exited %r" % e.get("exit"))
        if (e.get("built") or {}).get("sha256") != f["sha256"]:
            bad.append("the ensure wrote another file than --%s" % step["expect"])
    r = step["read"]
    if r.get("tool") != "wican_boot.py" or r.get("op") != "read":
        bad.append("the read record is not wican_boot.py read")
    if r.get("exit") != 0:
        bad.append("the read exited %r" % r.get("exit"))
    if (r.get("built") or {}).get("sha256") != f["sha256"]:
        bad.append("the read was over another file than --%s" % step["expect"])
    got = (r.get("read") or {}).get("sha256")
    if got != f["sha256"]:
        bad.append("the bytes read at 0x0 (sha256 %s) are not --%s's (%s)" % (got, step["expect"], f["sha256"]))
    p = step["page"].get("page")
    v = p.get("boot_sha256") if isinstance(p, dict) else None
    if not isinstance(p, dict):
        bad.append("no page read")
    elif not isinstance(v, str) or not HEX64.fullmatch(v):
        bad.append("boot_sha256 on the page is not 64 lower-case hex: %r" % (v,))
    elif v != f["value"]:
        bad.append("boot_sha256 on the page %s is not --%s's SHA-256 over its header's length (%s)"
                   % (v, step["expect"], f["value"]))
    t_e, t_r, t_p = epoch((e or {}).get("when")), epoch(r.get("when")), step["page"].get("epoch")
    if t_r is None or t_p is None or (e is not None and t_e is None):
        bad.append("a record has no time")
    elif (e is not None and t_e > t_r) or t_r > t_p:
        bad.append("the records are not in the order ensure, read, page")
    return bad


def judge(steps, files):
    """(verdict, failures, per-step results)."""
    res = []
    for s in steps:
        p = s["page"].get("page")
        res.append({"label": s["label"], "expect": s["expect"], "fails": judge_step(s, files),
                    "boot_sha256": p.get("boot_sha256") if isinstance(p, dict) else None})
    bad = ["%s: %s" % (x["label"], f) for x in res for f in x["fails"]]
    if not steps or steps[0]["expect"] != "board":
        bad.append("the first step is not the board's bootloader")
    for s in steps[1:]:
        if s.get("ensure") is None:
            bad.append("%s: no ensure record (a step after the first writes its file)" % s["label"])
    if not [x for x in res if x["expect"] == "other"]:
        bad.append("no step with --other at 0x0: the change is not shown")
    if files["board"]["value"] is None or files["other"]["value"] is None:
        bad.append("a file is not an ESP image whose header gives a length within it")
    elif files["board"]["value"] == files["other"]["value"]:
        return "VOID", ["--board and --other give the same value: the can-fail cannot fail"], res
    return ("FAIL" if bad else "PASS"), bad, res


def cmd_page(a):
    rec = {"tool": "boot_page_check.py", "op": "page", "label": a.label, "host": PS.HOST, "page": None,
           "errors": []}
    for i in range(a.tries):
        try:
            p = PS.read_page(a.timeout)
            rec["epoch"] = time.time()
            rec["when"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            rec["page"] = {k: p.get(k) for k in PAGE_FIELDS}
            break
        except Exception as e:  # noqa: BLE001  any failed read is recorded and tried again
            rec["errors"].append("%s: %s" % (type(e).__name__, e))
            if i + 1 < a.tries:
                time.sleep(3)
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(rec, fh, indent=1, sort_keys=True)
    p = rec["page"]
    print("page %s: %s" % (a.label, "boot_sha256 %s, elf_sha256 %s, uptime %s ms" % (
        p.get("boot_sha256"), p.get("elf_sha256"), p.get("uptime_ms")) if p else "no read: %s" % rec["errors"][-1:]))
    return 0 if p else 1


def cmd_judge(a):
    try:
        files = {"board": file_facts(a.board), "other": file_facts(a.other)}
        steps = []
        for s in a.step:
            if len(s) not in (4, 5) or s[1] not in ("board", "other"):
                print("refused: --step LABEL board|other READ.json PAGE.json [ENSURE.json]: %s" % s)
                return 2
            steps.append({"label": s[0], "expect": s[1], "read": load(s[2]), "page": load(s[3]),
                          "ensure": load(s[4]) if len(s) == 5 else None, "files": s[2:]})
    except (OSError, ValueError) as e:
        print("refused: %s" % e)
        return 2
    verdict, bad, res = judge(steps, files)
    out = {"tool": "boot_page_check.py", "op": "judge", "verdict": verdict, "failures": bad, "files": files,
           "steps": [dict(x, records=s["files"]) for x, s in zip(res, steps)]}
    with open(a.out, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    for k in ("board", "other"):
        f = files[k]
        print("--%-5s %d B, header gives %s, sha256 %s, over the header's length %s"
              % (k, f["bytes"], f["header_len"], f["sha256"], f["value"]))
    for x in res:
        print("  %-12s %-5s page boot_sha256 %s: %s" % (x["label"], x["expect"], x["boot_sha256"],
                                                          "ok" if not x["fails"] else "; ".join(x["fails"])))
    print("%s%s" % (verdict, "" if not bad else ": " + "; ".join(bad)))
    return {"PASS": 0, "FAIL": 1, "VOID": 3}[verdict]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="op", required=True)
    p = sub.add_parser("page")
    p.add_argument("--label", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--tries", type=int, default=10)
    p.add_argument("--timeout", type=float, default=8.0)
    j = sub.add_parser("judge")
    j.add_argument("--board", required=True, help="the board's bootloader.bin (shared/boards B8)")
    j.add_argument("--other", required=True, help="another bootloader (the can-fail)")
    j.add_argument("--step", nargs="+", action="append", required=True,
                   metavar="LABEL board|other READ.json PAGE.json [ENSURE.json]")
    j.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if os.path.exists(a.out):
        print("refused: %s exists" % a.out)
        return 2
    return cmd_page(a) if a.op == "page" else cmd_judge(a)


if __name__ == "__main__":
    sys.exit(main())
