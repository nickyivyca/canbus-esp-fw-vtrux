#!/usr/bin/env python3
"""Tests wican_boot.py (the bootloader at 0x0 against a build's, written on a mismatch by
ensure; 2026-12-12, the gen-inhibit reviewer's item (c)) as a process, against the stand-in
esptool (_fake_esptool.py: FAKE_ESPTOOL_CHIP_FLASH is the chip's flash, FAKE_ESPTOOL_STATE
its "rom" or "app") and the made-up serial devices (_fake_serial.py). No hardware. Made-up
bootloader images only. --mutants runs its mutants on a copy of wican_boot.py; each must make
a check fail (a crash is not a kill), and the unmutated copy runs first as the control.

  check, match        exit 0; one verify, then wican_rom's release; the board ends in "app"
  check, mismatch     exit 1, nothing written; released
  ensure, match       exit 0, no write
  ensure, mismatch    exit 0: verify, write (flash mode, frequency, size kept), verify after
                      that matches; the chip's flash holds the build's bootloader after
  ensure, write lost  exit 1: the write printed its hash line, the verify after mismatches
  ensure, write fails exit 1, no verify after
  ensure, another chip  exit 1, not written
  --built not usable  exit 2, nothing sent: missing, not an ESP image, over 0x8000 bytes
  not on USB          exit 2, nothing sent (--usb-wait 0)
  verify reads nothing  exit 2 (a verify_flash that fails before its verify line)
  release fails       exit 1 (FAKE_ESPTOOL_WDT stays)
  record              no MAC kept; an existing record is refused

    python3.13 -B gen-inhibit/tools/bench/test_wican_boot.py [--mutants]

Gen-inhibit tester, 2026-12-12.
"""
import hashlib
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths        # noqa: E402  scratch/ folders (AGENTS.md "Files and folders")
import _fake_esptool as FE  # noqa: E402
import _fake_serial as FS   # noqa: E402

TOOL_DIR = os.environ.get("GI_WICAN_BOOT_DIR") or HERE   # the mutant runner points this at its copy
FAILS = []
FAKE_MAC = "00:00:5e:00:53:01"


def check(label, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %r" % (str(detail)[:400],)))
    if not ok:
        FAILS.append(label)


def image(text, n):
    """A made-up ESP image of n bytes: 0xE9, then text, then padding."""
    body = b"\xe9" + text
    return body + b"\x00" * (n - len(body))


def otadata_blob(sectors):
    """0x2000 bytes of otadata: each sector None (erased) or (seq, state[, "badcrc"])."""
    import struct
    import zlib
    out = b""
    for s in sectors:
        if s is None:
            out += b"\xff" * 0x1000
            continue
        seq, state = s[0], s[1]
        crc = zlib.crc32(struct.pack("<I", seq), 0xFFFFFFFF) & 0xFFFFFFFF
        if len(s) > 2:
            crc ^= 1
        e = struct.pack("<I20sII", seq, b"\xff" * 20, state, crc)
        out += e + b"\xff" * (0x1000 - len(e))
    return out


SECRET = b"stand-in credential, never kept"
BENCH_FILES = ["bootloader.bin", "esptool.log", "flash.bin", "rec.json", "state"]   # Bench.run's own, and the record


def flash_tail(data=True):
    """(the flash from 0x8000, [(label, type, offset, bytes)]): a partition table (each entry
    magic AA 50, then the MD5 entry's EB EB), NVS holding SECRET, otadata, phy_init, and a small
    app partition (type 0) that the data op must not read. data=False: the app partition alone."""
    import struct
    parts = [("nvs", 1, 0x9000, SECRET + b"\xff" * (0x4000 - len(SECRET))),
             ("otadata", 1, 0xd000, otadata_blob([(1, 2), None])),
             ("phy_init", 1, 0xf000, bytes(range(256)) * 16),
             ("ota_0", 0, 0x10000, b"app" * 100)] if data else [("ota_0", 0, 0x10000, b"app" * 100)]
    sub = {"nvs": 2, "otadata": 0, "phy_init": 1, "ota_0": 0x10}
    pt = b"".join(struct.pack("<HBBII16sI", 0x50AA, t, sub[n], off, len(body), n.encode(), 0) for n, t, off, body in parts)
    pt += b"\xeb\xeb" + b"\xff" * 30
    pt += b"\xff" * (0xC00 - len(pt))
    flash = bytearray(b"\xff" * (0x10000 + 300 - 0x8000))
    flash[:len(pt)] = pt
    for n, t, off, body in parts:
        flash[off - 0x8000: off - 0x8000 + len(body)] = body
    return bytes(flash), parts


# Not a multiple of 0x1000, as the real bootloaders are not (19088 B on wican_v3), so a read of a
# fixed round length is not the build's length.
BUILT = image(b"this build's bootloader", 4112)
OTHER = image(b"another build's bootloader (the jammer test image's case)", 3072)


class Bench:
    def __init__(self, work):
        self.work, self.n = work, 0
        self.fake = FE.make(os.path.join(work, "fake"))
        self.argv = [sys.executable, "-m", "esptool"]
        self.serial_env, self.ports = FS.fake_bench(os.path.join(work, "serial"))
        self.unplugged_env, _ = FS.fake_bench(os.path.join(work, "serial_nowican"), wican=False)
        self.pro_env, self.pro_ports = FS.fake_bench(os.path.join(work, "serial_pro"), board="wican_pro")

    def run(self, op="check", on_chip=OTHER, built=BUILT, state="app", chip=None, wdt=None, extra=None,
            plugged=True, out_exists=False, otadata=None, no_built_arg=False, tail=None, pro=False,
            no_board=False):
        """(rc, stdout, record or None, the fake's cli lines, the state after, the chip's 0x0.. after).
        pro: the made-up bench has a WiCAN Pro. no_board: GI_WICAN_BOARD unset."""
        self.n += 1
        d = os.path.join(self.work, "r%d" % self.n)
        os.makedirs(d)
        sf, log, out = os.path.join(d, "state"), os.path.join(d, "esptool.log"), os.path.join(d, "rec.json")
        flash, bpath = os.path.join(d, "flash.bin"), os.path.join(d, "bootloader.bin")
        with open(sf, "w") as f:
            f.write(state)
        with open(flash, "wb") as f:
            f.write(on_chip + b"\xff" * (0x8000 - len(on_chip)))
            if otadata is not None:          # the partition table's room, then otadata at 0xd000
                f.write(b"\xff" * (0xd000 - 0x8000) + otadata)
            elif tail is not None:           # the flash from 0x8000 on (the data op)
                f.write(tail)
        if built is not None:
            with open(bpath, "wb") as f:
                f.write(built)
        if out_exists:
            with open(out, "w") as f:
                f.write("{}")
        env = {k: v for k, v in os.environ.items() if not k.startswith("FAKE_ESPTOOL_")
               and k not in ("GI_ESPTOOL_ARGV", "GI_WICAN_DEVICE", "GI_X2_DEVICE", "GI_WICAN_BOARD")}
        env.update(self.fake, FAKE_ESPTOOL_STATE=sf, FAKE_ESPTOOL_LOG=log, FAKE_ESPTOOL_CHIP_FLASH=flash,
                   GI_ESPTOOL_ARGV=json.dumps(self.argv))
        env.update(self.pro_env if pro else self.serial_env if plugged else self.unplugged_env)
        if pro:
            env["FAKE_ESPTOOL_CHIP"] = "ESP32-S3 (QFN56) (revision v0.2)"
        if no_board:
            del env["GI_WICAN_BOARD"]
        if chip:
            env["FAKE_ESPTOOL_CHIP"] = chip
        if wdt:
            env["FAKE_ESPTOOL_WDT"] = wdt
        env.update(extra or {})
        p = subprocess.run([sys.executable, "-B", os.path.join(TOOL_DIR, "wican_boot.py"), op]
                           + ([] if no_built_arg else ["--built", bpath]) + ["--out", out, "--usb-wait", "0"],
                           capture_output=True, text=True, env=env, timeout=120)
        rec = None
        if os.path.exists(out) and not out_exists:
            with open(out, encoding="utf-8") as f:
                rec = json.load(f)
        lines = open(log).read().splitlines() if os.path.exists(log) else []
        cli = [ln for ln in lines if ln.startswith("cli ") and " version" not in ln]
        return p.returncode, p.stdout + p.stderr, rec, cli, open(sf).read().strip(), open(flash, "rb").read()


def whats(rec):
    return [c["what"] for c in (rec or {}).get("calls", [])]


def cmds(cli):
    """The esptool command of each call, and its address and file name."""
    out = []
    for ln in cli:
        w = ln.split()
        for c in ("verify_flash", "write_flash", "chip_id", "read_flash"):
            if c in w:
                rest = [x for x in w[w.index(c) + 1:]]
                out.append((c, rest))
                break
    return out


def main():
    work = gi_paths.scratch("test_wican_boot")
    try:
        return cases(Bench(work))
    finally:
        gi_paths.remove_tree(work)


def cases(b):
    rc, out, rec, cli, st, fl = b.run(op="check", on_chip=BUILT)
    check("check, match: exit 0, before match, nothing written", rc == 0 and rec and rec["before"] == "match"
          and rec["written"] is None and whats(rec) == ["verify"], (rc, out, rec))
    c = cmds(cli)
    check("check, match: one verify_flash of the build's file at 0x0, on the WiCAN's by-id port, reset in",
          c and c[0][0] == "verify_flash" and c[0][1][-2:] == ["0x0", os.path.join(os.path.dirname(
              rec["built"]["path"]), "bootloader.bin")] and ("--port %s " % b.ports["wican"]) in cli[0]
          and "--before default_reset --after no_reset" in cli[0], cli)
    check("check, match: then wican_rom's release (the ROM check, watchdog reset, ROM check); ends in app",
          [x[0] for x in c[1:]] == ["chip_id"] * 3 and st == "app" and (rec.get("release") or {}).get("exit") == 0
          and rec["release"]["released"] is True, (c, st, rec.get("release")))
    check("check, match: the record names the build's bytes and sha256",
          rec["built"]["bytes"] == len(BUILT) and rec["built"]["sha256"] == hashlib.sha256(BUILT).hexdigest(),
          rec["built"])
    check("check, match: PASS line printed", "PASS: the bootloader at 0x0 is the build's" in out, out)
    check("record: no MAC kept", FAKE_MAC not in json.dumps(rec) and "xx:xx:xx:xx:xx:xx" in json.dumps(rec), rec)

    rc, out, rec, cli, st, fl = b.run(op="check")
    check("check, mismatch: exit 1, before mismatch, nothing written, the flash unchanged",
          rc == 1 and rec["before"] == "mismatch" and rec["written"] is None and "write_flash" not in " ".join(cli)
          and fl.startswith(OTHER), (rc, rec, cli))
    check("check, mismatch: released, ends in app", st == "app" and rec["release"]["exit"] == 0, (st, rec["release"]))
    check("check, mismatch: FAIL line printed", "FAIL: the bootloader at 0x0 is NOT the build's" in out, out)

    rc, out, rec, cli, st, fl = b.run(op="ensure", on_chip=BUILT)
    check("ensure, match: exit 0, no write", rc == 0 and rec["before"] == "match" and whats(rec) == ["verify"]
          and "write_flash" not in " ".join(cli), (rc, rec, cli))

    rc, out, rec, cli, st, fl = b.run(op="ensure")
    check("ensure, mismatch: exit 0, verify, write, verify after", rc == 0 and whats(rec) ==
          ["verify", "write", "verify after"] and rec["before"] == "mismatch" and rec["written"] is True
          and rec["after"] == "match", (rc, out, rec))
    w = [x for x in cmds(cli) if x[0] == "write_flash"]
    check("ensure, mismatch: the write keeps flash mode, frequency and size, at 0x0",
          len(w) == 1 and w[0][1][:6] == ["--flash_mode", "keep", "--flash_freq", "keep", "--flash_size", "keep"]
          and w[0][1][6] == "0x0", w)
    check("ensure, mismatch: the chip's flash holds the build's bootloader after", fl.startswith(BUILT), fl[:40])
    check("ensure, mismatch: released, ends in app", st == "app" and rec["release"]["exit"] == 0, st)

    rc, out, rec, cli, st, fl = b.run(op="ensure", extra={"FAKE_ESPTOOL_WRITE_LOST": "1"})
    check("ensure, write lost: exit 1, the verify after reads mismatch", rc == 1 and rec["written"] is True
          and rec["after"] == "mismatch", (rc, rec))

    rc, out, rec, cli, st, fl = b.run(op="ensure", extra={"FAKE_ESPTOOL_FAIL": "write_flash"})
    check("ensure, write fails: exit 1, not written, no verify after", rc == 1 and rec["written"] is False
          and whats(rec) == ["verify", "write"], (rc, rec))
    check("ensure, write fails: still released", rec["release"]["exit"] == 0 and st == "app", (rec["release"], st))

    rc, out, rec, cli, st, fl = b.run(op="ensure", chip="ESP32-S3 (QFN56) (revision v0.2)")
    check("ensure, another chip: exit 1, not written", rc == 1 and "write_flash" not in " ".join(cli)
          and "not ESP32-C3" in rec["detail"], (rc, rec, cli))

    # the WiCAN Pro (2026-12-29): the board is GI_WICAN_BOARD's
    rc, out, rec, cli, st, fl = b.run(op="ensure", pro=True)
    check("Pro, ensure, mismatch: exit 0, written, verified, released, ends in app", rc == 0
          and whats(rec) == ["verify", "write", "verify after"] and rec["after"] == "match" and fl.startswith(BUILT)
          and rec["release"]["released"] is True and st == "app", (rc, rec, st))
    check("Pro: the record names the board, and every call was on the bridge's interface 0",
          rec["board"] == "wican_pro" and cli and all(("--port %s " % b.pro_ports["wican"]) in ln for ln in cli),
          (rec["board"], cli))
    check("Pro: released by the watchdog reset, never the hard reset", "--after watchdog_reset" in " ".join(cli)
          and "hard_reset" not in " ".join(cli), cli)
    rc, out, rec, cli, st, fl = b.run(op="ensure", pro=True, chip="ESP32-C3 (QFN32) (revision v0.4)")
    check("Pro, a C3 on the port: exit 1, not written", rc == 1 and "write_flash" not in " ".join(cli)
          and "not ESP32-S3" in rec["detail"], (rc, rec, cli))
    rc, out, rec, cli, st, fl = b.run(op="check", on_chip=BUILT)
    check("OBD: the record names the board", rec["board"] == "wican_v3", rec["board"])
    for op in ("check", "ensure", "otadata", "read", "data"):
        rc, out, rec, cli, st, fl = b.run(op=op, no_board=True, no_built_arg=op in ("otadata", "data"))
        check("%s with no board named: refused (2), naming the variable, nothing sent" % op, rc == 2 and cli == []
              and "GI_WICAN_BOARD" in rec["detail"] and st == "app", (rc, rec, cli))

    for label, built in (("missing", None), ("not an ESP image", b"\x00" * 100),
                         ("over 0x8000 bytes", image(b"big", 0x8001))):
        rc, out, rec, cli, st, fl = b.run(op="ensure", built=built)
        check("--built %s: refused (2), nothing sent" % label, rc == 2 and cli == [] and rec["built"] is None
              and st == "app", (rc, rec, cli))

    rc, out, rec, cli, st, fl = b.run(op="check", plugged=False)
    check("not on USB: refused (2), nothing sent", rc == 2 and cli == [] and "not on USB" in rec["detail"], (rc, rec))

    rc, out, rec, cli, st, fl = b.run(op="ensure", extra={"FAKE_ESPTOOL_FAIL": "verify_flash"})
    check("verify reads nothing: exit 2, no write", rc == 2 and rec["before"] is None
          and "write_flash" not in " ".join(cli), (rc, rec))

    rc, out, rec, cli, st, fl = b.run(op="check", on_chip=BUILT, wdt="stays")
    check("release fails: exit 1 though the bootloader matches", rc == 1 and rec["before"] == "match"
          and "release FAILED" in rec["detail"], (rc, rec))

    rc, out, rec, cli, st, fl = b.run(op="check", out_exists=True)
    check("an existing record: refused (2), nothing sent", rc == 2 and cli == [], (rc, out, cli))

    # otadata (2026-12-12, A4): the running entry and its state, whatever the state; then released
    for label, sectors, want_rc, want in (
            ("seq 1 VALID, the other blank", [(1, 2), None], 0, (0, 1, "ota_0", "VALID")),
            ("seq 1 VALID, seq 2 PENDING_VERIFY", [(1, 2), (2, 1)], 0, (1, 2, "ota_1", "PENDING_VERIFY")),
            ("seq 3 VALID over seq 2", [(3, 2), (2, 2)], 0, (0, 3, "ota_0", "VALID")),
            # the slot comes from the seq, not the sector: seq 2 in sector 0 runs ota_1
            ("seq 2 in sector 0 over seq 1 in sector 1", [(2, 2), (1, 2)], 0, (0, 2, "ota_1", "VALID")),
            ("seq 2 INVALID is skipped (a rollback)", [(1, 2), (2, 3)], 0, (0, 1, "ota_0", "VALID")),
            ("seq 2 ABORTED is skipped", [(1, 2), (2, 4)], 0, (0, 1, "ota_0", "VALID")),
            ("seq 2 with a bad crc is skipped", [(1, 2), (2, 2, "badcrc")], 0, (0, 1, "ota_0", "VALID")),
            ("seq 2 NEW (the jammer bootloader's case)", [(1, 2), (2, 0)], 0, (1, 2, "ota_1", "NEW")),
            ("both blank: no running entry", [None, None], 1, None)):
        rc, out, rec, cli, st, fl = b.run(op="otadata", on_chip=BUILT, otadata=otadata_blob(sectors),
                                          no_built_arg=True)
        r = ((rec or {}).get("otadata") or {}).get("running")
        got = (r["sector"], r["ota_seq"], r["slot"], r["state_name"]) if r else None
        check("otadata, %s: exit %d, running %s" % (label, want_rc, want), rc == want_rc and got == want,
              (rc, got, (rec or {}).get("detail")))
    rc, out, rec, cli, st, fl = b.run(op="otadata", otadata=otadata_blob([(1, 2), None]), no_built_arg=True)
    c = cmds(cli)
    check("otadata: one read_flash 0xd000 0x2000, reset in, then the release; ends in app",
          c and c[0][0] == "read_flash" and c[0][1][:2] == ["0xd000", "0x2000"]
          and "--before default_reset --after no_reset" in cli[0] and [x[0] for x in c[1:]] == ["chip_id"] * 3
          and st == "app", (c, st))
    check("otadata: the dump is kept beside the record, 0x2000 bytes",
          rec and rec.get("dump", "").endswith("_otadata.bin") and "write_flash" not in " ".join(cli)
          and "verify_flash" not in " ".join(cli), rec)
    rc, out, rec, cli, st, fl = b.run(op="otadata", otadata=otadata_blob([(1, 2), None]), no_built_arg=True,
                                      extra={"FAKE_ESPTOOL_FAIL": "read_flash"})
    check("otadata: a failed read exits 1, still released", rc == 1 and "read failed" in rec["detail"]
          and rec["release"] is not None, (rc, rec))
    rc, out, rec, cli, st, fl = b.run(op="check", no_built_arg=True)
    check("check without --built: refused (2), nothing sent", rc == 2 and cli == [], (rc, out, cli))

    # read (2026-12-13, the 12.4 row "the page names the bootloader": the bytes read at 0x0 over USB)
    sha = lambda b_: hashlib.sha256(b_).hexdigest()  # noqa: E731
    rc, out, rec, cli, st, fl = b.run(op="read", on_chip=BUILT)
    c = cmds(cli)
    r = (rec or {}).get("read") or {}
    check("read, the build's bootloader on the chip: exit 0, its bytes, its sha256, is_built",
          rc == 0 and r.get("bytes") == len(BUILT) and r.get("sha256") == sha(BUILT) and r.get("is_built") is True,
          (rc, r, (rec or {}).get("detail")))
    dump = os.path.join(b.work, "r%d" % b.n, "rec_boot.bin")
    check("read: the bytes kept beside the record (<out>_boot.bin)",
          rec and rec.get("dump") == "rec_boot.bin" and os.path.exists(dump) and open(dump, "rb").read() == BUILT,
          (rec or {}).get("dump"))
    check("read: one read_flash 0x0 over --built's length, reset in, then the release; nothing written; ends in app",
          c and c[0][0] == "read_flash" and c[0][1][:2] == ["0x0", "0x%x" % len(BUILT)]
          and "--before default_reset --after no_reset" in cli[0] and [x[0] for x in c[1:]] == ["chip_id"] * 3
          and "write_flash" not in " ".join(cli) and "verify_flash" not in " ".join(cli) and st == "app"
          and fl[:len(BUILT)] == BUILT, (c, st))
    rc, out, rec, cli, st, fl = b.run(op="read", on_chip=OTHER)
    r = (rec or {}).get("read") or {}
    want = (OTHER + b"\xff" * len(BUILT))[:len(BUILT)]
    check("read, another bootloader on the chip: exit 0 (the caller judges), the chip's bytes' sha256, not is_built",
          rc == 0 and r.get("bytes") == len(BUILT) and r.get("sha256") == sha(want) and r.get("is_built") is False
          and "NOT --built's" in rec["detail"] and fl[:len(OTHER)] == OTHER, (rc, r, (rec or {}).get("detail")))
    rc, out, rec, cli, st, fl = b.run(op="read", on_chip=BUILT, extra={"FAKE_ESPTOOL_FAIL": "read_flash"})
    check("read: a failed read exits 1, no read record, still released",
          rc == 1 and "read of 0x0 failed" in rec["detail"] and "read" not in rec and rec["release"] is not None,
          (rc, rec))
    rc, out, rec, cli, st, fl = b.run(op="read", no_built_arg=True)
    check("read without --built: refused (2), nothing sent", rc == 2 and cli == [], (rc, out, cli))

    # data (2026-12-16, spec 6.7 "RAM only": every data partition's sha256, its bytes never kept)
    tail, parts = flash_tail()
    rc, out, rec, cli, st, fl = b.run(op="data", tail=tail, no_built_arg=True)
    c = cmds(cli)
    got = [(p["label"], p["offset"], p["size"], p["sha256"]) for p in ((rec or {}).get("data") or {}).get("partitions", [])]
    want = [(n, off, len(body), sha(body)) for n, typ, off, body in parts if typ == 1]
    check("data: exit 0, every data partition's label, offset, size and sha256, in table order",
          rc == 0 and got == want, (rc, got, (rec or {}).get("detail")))
    check("data: the table's sha256 recorded", rec and rec["data"]["ptable_sha256"] == sha(tail[:0xC00]))
    check("data: read_flash of the table (0x8000 0xc00), then each data partition whole, no app partition; "
          "then the release; nothing written; ends in app",
          [x[1][:2] for x in c if x[0] == "read_flash"] == [["0x8000", "0xc00"]]
          + [["0x%x" % off, "0x%x" % len(body)] for n, typ, off, body in parts if typ == 1]
          and [x[0] for x in c if x[0] != "read_flash"] == ["chip_id"] * 3 and "write_flash" not in " ".join(cli)
          and st == "app", c)
    d = os.path.join(b.work, "r%d" % b.n)
    check("data: no partition's bytes left on disk (only the record and the fake's own files)",
          sorted(os.listdir(d)) == BENCH_FILES and "dump" not in rec,
          sorted(os.listdir(d)))
    check("data: no partition's bytes in the record or the output",
          SECRET.hex() not in json.dumps(rec) and SECRET.decode() not in json.dumps(rec) + out)
    check("data, OBD: no baud rate given", "--baud" not in " ".join(cli), cli)
    # the Pro's reads go through a USB bridge (2026-12-29: 6 MB ran into the limit at 115200)
    rc, out, rec, cli, st, fl = b.run(op="data", tail=tail, no_built_arg=True, pro=True)
    got = [(p["label"], p["offset"], p["size"], p["sha256"]) for p in ((rec or {}).get("data") or {}).get("partitions", [])]
    reads = [ln for ln in cli if "read_flash" in ln]
    check("data, Pro: exit 0, the same partitions and sha256, every read at 921600, released", rc == 0 and got == want
          and len(reads) == 1 + len(want) and all("--baud 921600 --before default_reset" in ln for ln in reads)
          and st == "app", (rc, got, cli))
    p = subprocess.run([sys.executable, "-B", "-c", "import sys, json; sys.path[:0] = sys.argv[1:3]; import wican_boot as W; "
                        "import gi_board as G; print(json.dumps([W.read_rate(G.named(b), n) for b in "
                        "('wican_v3', 'wican_pro') for n in (0x4000, 0x600000)]))", TOOL_DIR, HERE],
                       capture_output=True, text=True, timeout=60)
    lim = json.loads(p.stdout) if p.returncode == 0 else [[None, 0]] * 4
    check("read limits: the OBD's as before; the Pro's 6 MB gets at least twice its own time at that rate (68 s), "
          "and never less than 180 s", [x[0] for x in lim] == [[], [], ["--baud", "921600"], ["--baud", "921600"]]
          and [x[1] for x in lim[:3]] == [180, 180, 180] and 180 < lim[3][1] <= 300, (lim, p.stderr[-300:]))
    rc, out, rec, cli, st, fl = b.run(op="data", tail=tail, no_built_arg=True,
                                      extra={"FAKE_ESPTOOL_FAIL": "read_flash"})
    d = os.path.join(b.work, "r%d" % b.n)
    check("data: a failed read exits 1, still released, nothing left on disk",
          rc == 1 and "read failed" in rec["detail"] and rec["release"] is not None
          and sorted(os.listdir(d)) == BENCH_FILES, (rc, rec and rec["detail"]))
    rc, out, rec, cli, st, fl = b.run(op="data", tail=tail[:0xf000 - 0x8000 + 100], no_built_arg=True)
    check("data: a short read (the chip's flash ends inside phy_init) exits 1",
          rc == 1 and "read of phy_init failed" in rec["detail"], (rc, rec and rec["detail"]))
    rc, out, rec, cli, st, fl = b.run(op="data", tail=flash_tail(data=False)[0], no_built_arg=True)
    check("data: a table with no data partition exits 1", rc == 1 and "no data partition" in rec["detail"],
          (rc, rec and rec["detail"]))

    print("\n%d failed" % len(FAILS))
    return 1 if FAILS else 0


MUTANTS = [
    ("check writes too", '    if op == "check":\n        return release(1, what)\n',
     '    if op == "nothing":\n        return release(1, what)\n'),
    ("a mismatch reads as a match", '    if found[0] == "OK":\n', '    if True:\n'),
    ("no verify line reads as a mismatch", "    if len(found) != 1:\n        return None\n",
     "    if len(found) != 1:\n        return \"mismatch\"\n"),
    ("no verify after the write", '    again = WR.call(argv, port, VERIFY + [OFFSET, facts["path"]], environ, CALL_TIMEOUT_S)\n',
     '    again = {"opts": "", "rc": 0, "out": "-- verify OK (digest matched)"}\n'),
    ("the write's hash line not required", '    rec["written"] = wr["rc"] == 0 and WRITE_OK in wr["out"]\n',
     '    rec["written"] = True\n'),
    ("any chip is written", "    if rec[\"chip\"] != board[\"chip\"]:\n", "    if False:\n"),
    ("the board is always the OBD", "        board = GB.wican(environ)\n", '        board = GB.named("wican_v3")\n'),
    ("the board is not in the record", '        rec["board"] = board["board"]\n', ""),
    ("no release", '        rc, r = WR.run("release", environ, sleep=sleep)\n',
     '        rc, r = 0, {"exit": 0, "detail": "skipped"}\n'),
    ("a failed release still exits 0", '        if rc != 0:\n            return done(1, "%s; then the release',
     '        if False:\n            return done(1, "%s; then the release'),
    ("the write at the partition table", 'OFFSET = "0x0"\n', 'OFFSET = "0x8000"\n'),
    ("the write sets flash mode, frequency and size", '"--flash_mode", "keep", "--flash_freq", "keep", "--flash_size", "keep"]',
     '"--flash_mode", "dio", "--flash_freq", "80m", "--flash_size", "4MB"]'),
    ("--built not checked for an ESP image", "    if not data or data[0] != 0xE9:\n", "    if not data:\n"),
    ("--built not checked for its size", "    if len(data) > MAX_BYTES:\n", "    if False:\n"),
    ("not on USB not looked for", "        if not wait_usb(environ, sleep, usb_wait_s):\n", "        if False:\n"),
    ("an existing record is overwritten", "    if os.path.exists(a.out):\n", "    if False:\n"),
    # otadata (2026-12-12, A4)
    ("otadata: the crc not checked", 's["crc_ok"] and s["ota_state"] not in (3, 4)]', 's["ota_state"] not in (3, 4)]'),
    ("otadata: INVALID and ABORTED not skipped", 's["crc_ok"] and s["ota_state"] not in (3, 4)]', 's["crc_ok"]]'),
    ("otadata: the slot from the sector, not the seq", '"slot": "ota_%d" % ((best["ota_seq"] - 1) % 2)',
     '"slot": "ota_%d" % best["index"]'),
    ("otadata: the lowest seq runs", "        best = max(usable,", "        best = min(usable,"),
    ("otadata: read at the partition table", '"read_flash", "0xd000", "0x2000"]', '"read_flash", "0x8000", "0x2000"]'),
    ("otadata: the crc without the 0xFFFFFFFF init", "zlib.crc32(sec[:4], 0xFFFFFFFF)", "zlib.crc32(sec[:4])"),
    ("otadata: no release", '    if op == "otadata":\n        return run_otadata(rec, argv, port, out_bin, environ, release)\n',
     '    if op == "otadata":\n        return run_otadata(rec, argv, port, out_bin, environ, done)\n'),
    # read (2026-12-13, the 12.4 row "the page names the bootloader")
    ("read: the sha256 is --built's, not the bytes read", "    sha = hashlib.sha256(blob).hexdigest()\n",
     '    sha = facts["sha256"]\n'),
    ("read: is_built always true", '"is_built": sha == facts["sha256"]}', '"is_built": True}'),
    ("read: a fixed length, not --built's", '                             "0x%x" % n, out_bin]', '                             "0x1000", out_bin]'),
    ("read: at the partition table", '"read_flash", OFFSET,', '"read_flash", "0x8000",'),
    ("read: a failed read exits 0", '        return release(1, "the read of 0x0 failed', '        return release(0, "the read of 0x0 failed'),
    ("read: no release", "        return run_read(rec, argv, port, facts, out_bin, environ, release)\n",
     "        return run_read(rec, argv, port, facts, out_bin, environ, done)\n"),
    # data (2026-12-16, spec 6.7 "RAM only")
    ("data: every partition read, the app too", '    data = [p for p in parts if p["type"] == DATA_TYPE]',
     "    data = parts"),
    ("data: the read file kept", "        if os.path.exists(path):\n            os.remove(path)\n", "        pass\n"),
    ("data: the table's bytes hashed for every partition",
     '        rec["data"]["partitions"].append(dict(p, sha256=hashlib.sha256(blob).hexdigest()))',
     '        rec["data"]["partitions"].append(dict(p, sha256=hashlib.sha256(pt).hexdigest()))'),
    ("data: a short read accepted", '        if len(blob) != p["size"]:', "        if not blob:"),
    ("data: the table read at 0x9000", "PTABLE_OFFSET = 0x8000", "PTABLE_OFFSET = 0x9000"),
    ("data: the table ends at the first data entry", "        if magic != PART_MAGIC:\n            break",
     "        if magic != PART_MAGIC or typ == 1 and out:\n            break"),
    ("data: no release", "        return run_data(rec, argv, port, out_bin, environ, release, board)\n",
     "        return run_data(rec, argv, port, out_bin, environ, done, board)\n"),
    ("data: the Pro's reads at esptool's default rate", "    if not baud:\n", "    if True:\n"),
    ("data: one limit for every size", "max(CALL_TIMEOUT_S, 3 * n * 10 // baud)", "CALL_TIMEOUT_S"),
]


def mutants():
    base = gi_paths.scratch("mutants-test_wican_boot")
    src = open(os.path.join(HERE, "wican_boot.py"), encoding="utf-8").read()
    killed = errors = 0

    def run(text, n):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        with open(os.path.join(d, "wican_boot.py"), "w", encoding="utf-8") as f:
            f.write(text)
        # the copy alone in its folder: wican_rom, gi_esptool and gi_serial are this folder's, by PYTHONPATH
        pp = os.pathsep.join(p for p in (HERE, os.environ.get("PYTHONPATH")) if p)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                           timeout=900, env=dict(os.environ, GI_WICAN_BOOT_DIR=d, PYTHONPATH=pp))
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
