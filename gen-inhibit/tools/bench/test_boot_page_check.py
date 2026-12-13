#!/usr/bin/env python3
"""Tests boot_page_check.py (spec 12.4 row "the page names the bootloader"; 2026-12-13): the
header length from made-up ESP images, the judge on made-up records (each rule failing on a
planted record and passing on a faithful run), the command line's exits, and the page read
against a local stand-in page server. No hardware. --mutants runs its mutants on a copy of
boot_page_check.py; each must make a check fail (a crash is not a kill), and the unmutated copy
runs first as the control.

    python3.13 -B gen-inhibit/tools/bench/test_boot_page_check.py [--mutants]

Gen-inhibit tester, 2026-12-13.
"""
import hashlib
import http.server
import importlib.util
import json
import os
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402  scratch/ folders (AGENTS.md "Files and folders")

TOOL_DIR = os.environ.get("GI_BOOT_PAGE_DIR") or HERE   # the mutant runner points this at its copy
TOOL = os.path.join(TOOL_DIR, "boot_page_check.py")
_spec = importlib.util.spec_from_file_location("boot_page_check_under_test", TOOL)
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)
FAILS = []


def check(name, ok, detail=None):
    print("%s  %s" % ("ok  " if ok else "FAIL", name))
    if not ok:
        FAILS.append(name)
        if detail is not None:
            print("        %s" % (detail,))


def sha(b):
    return hashlib.sha256(b).hexdigest()


def image(segs, hashed=False, tail=b"", magic=0xE9):
    """A made-up ESP image: the 24-byte header (segment count, hash_appended at byte 23), each
    segment's 8-byte header and data, padding to a 16-byte block whose last byte is the
    checksum, then 32 bytes when hashed; then tail (bytes past the image)."""
    h = bytearray(24)
    h[0], h[1], h[23] = magic, len(segs), 1 if hashed else 0
    out = bytes(h)
    for i, n in enumerate(segs):
        out += struct.pack("<II", 0x40380000 + i, n) + bytes((i + j) & 0xFF for j in range(n))
    out += b"\x00" * (15 - len(out) % 16) + b"\xef"
    if hashed:
        out += hashlib.sha256(out).digest()
    return out + tail


T0 = time.mktime((2026, 12, 13, 1, 0, 0, 0, 0, -1))


def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%S-0800", time.localtime(t))


class Run:
    """A folder of records for the judge."""

    def __init__(self, d, board, other):
        self.d, self.n = d, 0
        self.board, self.other = os.path.join(d, "board.bin"), os.path.join(d, "other.bin")
        for p, b in ((self.board, board), (self.other, other)):
            with open(p, "wb") as f:
                f.write(b)
        self.data = {"board": board, "other": other}

    def put(self, rec):
        self.n += 1
        p = os.path.join(self.d, "rec%d.json" % self.n)
        with open(p, "w") as f:
            json.dump(rec, f)
        return p

    def wb(self, op, which, t, **over):
        b = self.data[which]
        rec = {"tool": "wican_boot.py", "op": op, "exit": 0, "when": stamp(t),
               "built": {"bytes": len(b), "sha256": sha(b)}}
        if op == "read":
            rec["read"] = {"bytes": len(b), "sha256": sha(b), "is_built": True}
        rec.update(over)
        return rec

    def page(self, which, t, **over):
        b = self.data[which]
        rec = {"tool": "boot_page_check.py", "op": "page", "epoch": t, "when": stamp(t),
               "page": {"boot_sha256": sha(b[:B.header_len(b)]), "elf_sha256": "e" * 64, "uptime_ms": 4000}}
        rec.update(over)
        return rec

    def step(self, label, which, t, read=None, page=None, ensure=True, read_t=None, page_t=None, ensure_t=None):
        """A --step's arguments: the ensure (unless ensure is False), the read and the page, at
        t, t + 30 and t + 60 unless given."""
        r = read if read is not None else self.wb("read", which, read_t if read_t is not None else t + 30)
        p = page if page is not None else self.page(which, page_t if page_t is not None else t + 60)
        s = [label, which, self.put(r), self.put(p)]
        if ensure is not False:
            s.append(self.put(ensure if isinstance(ensure, dict) else
                              self.wb("ensure", which, ensure_t if ensure_t is not None else t, written=True)))
        return s

    def faithful(self):
        return [self.step("start", "board", T0, ensure=False),
                self.step("other", "other", T0 + 100),
                self.step("back", "board", T0 + 200)]

    def judge(self, steps, other=None):
        out = os.path.join(self.d, "j%d.json" % self.n)
        self.n += 1
        argv = [sys.executable, "-B", TOOL, "judge", "--board", self.board, "--other", other or self.other,
                "--out", out]
        for s in steps:
            argv += ["--step"] + s
        p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        rec = json.load(open(out)) if os.path.exists(out) else None
        return p.returncode, p.stdout + p.stderr, rec


def header_cases():
    plain = image([100, 37])
    check("header_len: a plain image is its own length", B.header_len(plain) == len(plain), B.header_len(plain))
    hashed = image([100, 37], hashed=True)
    check("header_len: hash_appended adds 32 bytes", B.header_len(hashed) == len(hashed), B.header_len(hashed))
    check("header_len: bytes past the image are not counted",
          B.header_len(image([100], tail=b"\xff" * 64)) == len(image([100])))
    for n in range(0, 40):                   # every padding length, 0 to 15
        im = image([n])
        if B.header_len(im) != len(im):
            check("header_len: a segment of %d bytes" % n, False, (B.header_len(im), len(im)))
            break
    else:
        check("header_len: every padding length (segments of 0 to 39 bytes)", True)
    check("header_len: no segments", B.header_len(image([])) == len(image([])))
    check("header_len: not an ESP image (first byte not 0xE9)", B.header_len(image([10], magic=0xE8)) is None)
    check("header_len: shorter than its header", B.header_len(b"\xe9" + b"\x00" * 10) is None)
    im = image([100, 37])
    check("header_len: a segment past the end", B.header_len(im[:24 + 8 + 50]) is None)
    check("header_len: the checksum past the end", B.header_len(im[:-1]) is None)
    imh = image([100], hashed=True)
    check("header_len: the appended hash past the end", B.header_len(imh[:-1]) is None)


def judge_cases(base):
    board, other = image([300, 64], hashed=True), image([200], hashed=True)

    def fresh(name, b=board, o=other):
        d = os.path.join(base, name)
        os.makedirs(d)
        return Run(d, b, o)

    r = fresh("faithful")
    rc, out, rec = r.judge(r.faithful())
    check("judge: a faithful run (board, other written, board back) PASSes, exit 0",
          rc == 0 and rec and rec["verdict"] == "PASS" and not rec["failures"], out[-600:])
    check("judge: the record names each step's page value and its files",
          rec and [s["boot_sha256"] for s in rec["steps"]] == [sha(board), sha(other), sha(board)]
          and all(len(s["records"]) in (2, 3) for s in rec["steps"]), rec and rec["steps"])

    def fails(name, steps_of, words, b=board, o=other):
        r = fresh(name, b, o)
        rc, out, rec = r.judge(steps_of(r))
        ok = rc == 1 and rec and rec["verdict"] == "FAIL" and any(words in f for f in rec["failures"])
        check("judge FAILs: %s" % name, ok, (rc, rec and rec["failures"], out[-400:]))

    def swap(i, **kw):
        def f(r):
            s = r.faithful()
            t = T0 + 100 * i
            which = s[i][1]
            s[i] = r.step(s[i][0], which, t, ensure=(i > 0), **{k: (v(r, which, t) if callable(v) else v)
                                                                 for k, v in kw.items()})
            return s
        return f

    fails("the board step's page names the other bootloader",
          swap(0, page=lambda r, w, t: r.page("other", t + 60)), "is not --board's SHA-256")
    fails("the other step's page still names the board's",
          swap(1, page=lambda r, w, t: r.page("board", t + 60)), "is not --other's SHA-256")
    fails("the page's boot_sha256 in upper case",
          swap(0, page=lambda r, w, t: r.page(w, t + 60, page={"boot_sha256": sha(board).upper()})),
          "not 64 lower-case hex")
    fails("no boot_sha256 on the page (null)",
          swap(0, page=lambda r, w, t: r.page(w, t + 60, page={"boot_sha256": None})), "not 64 lower-case hex")
    fails("no page read",
          swap(2, page=lambda r, w, t: r.page(w, t + 60, page=None)), "no page read")
    fails("the bytes read at 0x0 are not the file's",
          swap(0, read=lambda r, w, t: r.wb("read", w, t + 30, read={"bytes": 1, "sha256": "0" * 64})),
          "are not --board's")
    fails("the read exited 1", swap(1, read=lambda r, w, t: r.wb("read", w, t + 30, exit=1)), "the read exited 1")
    fails("the read record is a check, not a read",
          swap(0, read=lambda r, w, t: r.wb("check", w, t + 30, read={"sha256": sha(board)})),
          "is not wican_boot.py read")
    fails("the read was over the other file",
          swap(0, read=lambda r, w, t: r.wb("read", "other", t + 30, read={"sha256": sha(board)})),
          "over another file than --board")
    fails("the ensure exited 1",
          lambda r: [r.faithful()[0], r.step("other", "other", T0 + 100, ensure=r.wb("ensure", "other", T0 + 100, exit=1)),
                     r.faithful()[2]], "the ensure exited 1")
    fails("the ensure wrote the board's file in the other step",
          lambda r: [r.faithful()[0], r.step("other", "other", T0 + 100, ensure=r.wb("ensure", "board", T0 + 100)),
                     r.faithful()[2]], "the ensure wrote another file than --other")
    fails("the ensure record is a check",
          lambda r: [r.faithful()[0], r.step("other", "other", T0 + 100, ensure=r.wb("check", "other", T0 + 100)),
                     r.faithful()[2]], "is not wican_boot.py ensure")
    fails("no ensure in a later step",
          lambda r: [r.faithful()[0], r.step("other", "other", T0 + 100, ensure=False), r.faithful()[2]],
          "no ensure record")
    fails("the first step is the other's",
          lambda r: [r.step("o", "other", T0, ensure=False), r.step("b", "board", T0 + 100)],
          "the first step is not the board's")
    fails("no step with the other bootloader",
          lambda r: [r.step("start", "board", T0, ensure=False), r.step("again", "board", T0 + 100)],
          "no step with --other")
    fails("the page read before the read",
          lambda r: [r.step("start", "board", T0, ensure=False, read_t=T0 + 60, page_t=T0 + 30)]
          + r.faithful()[1:], "not in the order")
    fails("the read before the ensure",
          lambda r: [r.faithful()[0], r.step("other", "other", T0 + 100, ensure_t=T0 + 150)]
          + r.faithful()[2:], "not in the order")
    fails("a record without a time",
          swap(0, read=lambda r, w, t: r.wb("read", w, t + 30, when=None)), "has no time")

    # over the header's length, not the file's: a bootloader with bytes past its image
    tailed = board + b"\xa5" * 48
    r = fresh("tailed-pass", tailed, other)
    rc, out, rec = r.judge(r.faithful())
    check("judge: a file with bytes past its image: the page's value over the header's length PASSes",
          rc == 0 and rec["files"]["board"]["header_len"] == len(board)
          and rec["files"]["board"]["value"] == sha(board) and rec["files"]["board"]["sha256"] == sha(tailed),
          (rc, out[-400:]))
    fails("the page's value over the whole file, not the header's length",
          lambda r: [r.step("start", "board", T0, ensure=False,
                            page=r.page("board", T0 + 60, page={"boot_sha256": sha(tailed)}))] + r.faithful()[1:],
          "over its header's length", b=tailed)
    fails("a file that is not an ESP image", lambda r: r.faithful()[:1] + [r.step("o", "other", T0 + 100)],
          "not an ESP image", o=b"\x00" * 64)

    r = fresh("void")
    rc, out, rec = r.judge([r.step("start", "board", T0, ensure=False), r.step("other", "board", T0 + 100)],
                           other=r.board)
    check("judge: --other the same as --board is VOID, exit 3", rc == 3 and rec and rec["verdict"] == "VOID",
          (rc, out[-300:]))

    r = fresh("usage")
    s = r.faithful()
    rc, out, rec = r.judge([s[0][:3]])
    check("judge: a --step with 3 values is refused (2)", rc == 2 and rec is None, (rc, out[-200:]))
    rc, out, rec = r.judge([[s[0][0], "neither"] + s[0][2:]])
    check("judge: a --step naming neither board nor other is refused (2)", rc == 2 and rec is None, (rc, out[-200:]))
    rc, out, rec = r.judge([s[0][:2] + [os.path.join(r.d, "missing.json")] + s[0][3:]])
    check("judge: a record that cannot be read is refused (2)", rc == 2 and rec is None, (rc, out[-200:]))
    out_path = os.path.join(r.d, "exists.json")
    with open(out_path, "w") as f:
        f.write("{}")
    p = subprocess.run([sys.executable, "-B", TOOL, "judge", "--board", r.board, "--other", r.other,
                        "--step"] + s[0] + ["--out", out_path], capture_output=True, text=True, timeout=60)
    check("judge: an existing --out is refused (2), not overwritten",
          p.returncode == 2 and open(out_path).read() == "{}", p.stdout)


class Page(http.server.BaseHTTPRequestHandler):
    body = b"{}"
    hits = []

    def do_GET(self):  # noqa: N802
        Page.hits.append(self.path)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(Page.body)

    def log_message(self, *a):
        pass


def page_cases(base):
    srv = http.server.HTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    host = "127.0.0.1:%d" % srv.server_address[1]
    try:
        Page.body = json.dumps({"boot_sha256": "a" * 64, "elf_sha256": "b" * 64, "uptime_ms": 5639,
                                "reset_reason": "SW", "mode": 0, "arm_block": 9, "ssid": "SECRET"}).encode()
        out = os.path.join(base, "page.json")
        t0 = time.time()
        p = subprocess.run([sys.executable, "-B", TOOL, "page", "--label", "x", "--out", out, "--tries", "1"],
                           capture_output=True, text=True, timeout=60, env=dict(os.environ, GI_WICAN_HOST=host))
        rec = json.load(open(out)) if os.path.exists(out) else {}
        pg = rec.get("page") or {}
        check("page: one read of /gen_inhibit, exit 0", p.returncode == 0 and Page.hits == ["/gen_inhibit"],
              (p.returncode, Page.hits, p.stdout))
        check("page: boot_sha256 and the image fields kept, nothing else",
              pg == {"boot_sha256": "a" * 64, "elf_sha256": "b" * 64, "uptime_ms": 5639, "reset_reason": "SW",
                     "mode": 0}, pg)
        check("page: the read's time kept (epoch, when)",
              isinstance(rec.get("epoch"), float) and t0 <= rec["epoch"] <= time.time() and rec.get("when"), rec)
    finally:
        srv.shutdown()
        srv.server_close()
    out = os.path.join(base, "page_down.json")
    p = subprocess.run([sys.executable, "-B", TOOL, "page", "--label", "x", "--out", out, "--tries", "1",
                        "--timeout", "2"], capture_output=True, text=True, timeout=60,
                       env=dict(os.environ, GI_WICAN_HOST=host))
    rec = json.load(open(out)) if os.path.exists(out) else {}
    check("page: no answer: exit 1, page null, the error kept",
          p.returncode == 1 and rec.get("page") is None and rec.get("errors"), (p.returncode, rec))


def main():
    base = gi_paths.scratch("test_boot_page_check")
    try:
        header_cases()
        judge_cases(base)
        page_cases(base)
    finally:
        gi_paths.remove_tree(base)
    print("\n%d failed" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("header_len: no padding", "    pos += 15 - (pos % 16)", "    pos += 0"),
    ("header_len: hash_appended ignored", "    if data[23] == 1:            # hash_appended\n",
     "    if False:\n"),
    ("header_len: the segment headers not counted", "        pos += 8 + size\n", "        pos += size\n"),
    ("header_len: no checksum byte", "    pos += 1                     # the checksum\n", "    pos += 0\n"),
    ("header_len: past the end accepted", "    return pos if pos <= len(data) else None\n", "    return pos\n"),
    ("the value over the whole file", '"value": hashlib.sha256(data[:n]).hexdigest() if n else None}',
     '"value": hashlib.sha256(data).hexdigest() if n else None}'),
    ("the page's value not compared", '    elif v != f["value"]:\n', "    elif False:\n"),
    ("any string passes as hex", "    elif not isinstance(v, str) or not HEX64.fullmatch(v):\n",
     "    elif not isinstance(v, str):\n"),
    ("the bytes read not compared", '    if got != f["sha256"]:\n', "    if False:\n"),
    ("the read's exit not judged", '    if r.get("exit") != 0:\n        bad.append("the read exited',
     '    if False:\n        bad.append("the read exited'),
    ("the read's op not judged", '    if r.get("tool") != "wican_boot.py" or r.get("op") != "read":\n', "    if False:\n"),
    ("the read's file not judged", '    if (r.get("built") or {}).get("sha256") != f["sha256"]:\n', "    if False:\n"),
    ("the ensure's exit not judged", '        if e.get("exit") != 0:\n', "        if False:\n"),
    ("the ensure's file not judged", '        if (e.get("built") or {}).get("sha256") != f["sha256"]:\n', "        if False:\n"),
    ("the ensure's op not judged", '        if e.get("tool") != "wican_boot.py" or e.get("op") != "ensure":\n',
     "        if False:\n"),
    ("a later step without an ensure passes", '        if s.get("ensure") is None:\n', "        if False:\n"),
    ("the first step may be the other's", '    if not steps or steps[0]["expect"] != "board":\n', "    if not steps:\n"),
    ("no other step needed", '    if not [x for x in res if x["expect"] == "other"]:\n', "    if False:\n"),
    ("the order not judged", '    elif (e is not None and t_e > t_r) or t_r > t_p:\n', "    elif False:\n"),
    ("the same files are not VOID", '    elif files["board"]["value"] == files["other"]["value"]:\n', "    elif False:\n"),
    ("a FAIL exits 0", '    return {"PASS": 0, "FAIL": 1, "VOID": 3}[verdict]', '    return {"PASS": 0, "FAIL": 0, "VOID": 3}[verdict]'),
    ("the page keeps the whole page", '            rec["page"] = {k: p.get(k) for k in PAGE_FIELDS}\n',
     '            rec["page"] = p\n'),
    ("an existing --out is overwritten", "    if os.path.exists(a.out):\n", "    if False:\n"),
]


def mutants():
    base = gi_paths.scratch("mutants-test_boot_page_check")
    src = open(os.path.join(HERE, "boot_page_check.py"), encoding="utf-8").read()
    killed = errors = 0
    control = False

    def run(text, n):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "boot_page_check.py"), "w", encoding="utf-8") as f:
            f.write(text)
        pp = os.pathsep.join(p for p in (HERE, os.environ.get("PYTHONPATH")) if p)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=900, env=dict(os.environ, GI_BOOT_PAGE_DIR=d, PYTHONPATH=pp))
        fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        return r, fails, "Traceback" in r.stderr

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
            sys.stdout.flush()
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors; the control %s"
          % (killed, len(MUTANTS), errors, "passes" if control else "DOES NOT PASS"))
    return 0 if killed == len(MUTANTS) and not errors and control else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
