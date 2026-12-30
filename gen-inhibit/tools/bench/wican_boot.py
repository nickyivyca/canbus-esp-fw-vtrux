#!/usr/bin/env python3
"""Checks the bootloader at 0x0 on the WiCAN against a build's, over its USB, and writes it on
a mismatch when asked. Gen-inhibit tester, 2026-12-12 (the gen-inhibit reviewer's item (c) of
the jammer bootloader finding: the truck prep's USB load verifies 0x0 and writes it on a
mismatch, and the chain run's start hook reads 0x0 and stops on a mismatch).

Why: an OTA load and the USB loads at 0xd000 and 0x10000 never touch 0x0, so the WiCAN keeps
the bootloader of the last load that wrote there. From 2026-12-08 13:09 to 2026-12-12 21:47
that was the charge interposer's WiCAN jammer test image's. On it a new image boots in state
NEW, never PENDING_VERIFY, and is never rolled back (B27 try 1 on 7edc49af, 2026-12-12).

    python3.13 -B wican_boot.py check|ensure|read --built <bootloader.bin> --out <record.json> [--usb-wait S]
    python3.13 -B wican_boot.py otadata --out <record.json> [--usb-wait S]

  check    VERIFY: esptool verify_flash of --built at 0x0 (on-chip digest). Nothing written.
  ensure   VERIFY; on a mismatch, WRITE --built at 0x0 (flash mode, frequency and size kept,
           as the image header on the chip has them), which must print esptool's "Hash of data
           verified.", then VERIFY again, which must match.
  otadata  (added 2026-12-12 for A4, the gen-inhibit reviewer's reading of the Q73 rerun) READ
           the otadata partition (0xd000, 0x2000 bytes) to <out>_otadata.bin, and record both
           entries and the one the bootloader runs, with its state (parse_otadata). No --built.
           Exit 0 when the read gave a running entry, whatever its state: the caller judges it.
  read     (added 2026-12-13 for the 12.4 row "the page names the bootloader": "the bytes read
           at 0x0 over USB") READ 0x0 over --built's length to <out>_boot.bin, and record the
           bytes' SHA-256 and whether they are --built's. Nothing written. Exit 0 when the read
           gave that many bytes, whether or not they are --built's: the caller judges it.
  data     (added 2026-12-16 for spec 6.7 "RAM only", hold_flash.py) READ the partition table
           at 0x8000 (0xC00 bytes), then every data partition (type 1) it lists, whole, and
           record each one's label, offset, size and sha256. No --built. Each read goes to
           <out>_read.tmp and is REMOVED at once: NVS holds the WiFi credentials, so no data
           partition's bytes are kept or printed. Exit 0 when every read gave its length.
  All five end with wican_rom.py's release (its watchdog reset): VERIFY and WRITE reset the WiCAN
  into its ROM loader and leave it there (--after no_reset), and its application runs only
  after the release.

--built must be an ESP image (first byte 0xE9) of at most 0x8000 bytes: the build's
build/bootloader/bootloader.bin. The port is the WiCAN's by-id link from GI_WICAN_DEVICE (its
USB IDs) through gi_serial with esptool=True; the WiCAN is on USB only while the bench supply
is on, so the tool waits up to USB_WAIT_S for it. esptool is GI_ESPTOOL_ARGV at the pinned
version (gi_esptool). The board is GI_WICAN_BOARD's (gi_board; from 2026-12-29), refused if
unset, and a chip that does not answer as that board's is not written. The record
keeps each call's options, exit and output, with MACs masked, and is written for every
outcome but a usage error.

Exit 0: the bootloader at 0x0 is --built's (ensure: after a write if it was not), and the
release passed. 1: it is not (check), or the write or the verify after it failed (ensure), or
the release failed; for otadata, the read failed or gave no running entry, or the release
failed; for read, the read failed or gave another length, or the release failed. 2: refused, nothing sent: --built not usable, esptool not usable, the
WiCAN not on USB or several devices matching, or the verify could not read the chip.

Tested by test_wican_boot.py against the stand-in esptool (_fake_esptool.py: its
FAKE_ESPTOOL_CHIP_FLASH and FAKE_ESPTOOL_STATE) and the made-up serial devices (_fake_serial.py).
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import time
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_board as GB    # noqa: E402
import gi_esptool as GE  # noqa: E402
import gi_serial as GS   # noqa: E402
import wican_rom as WR   # noqa: E402  call(), mask(), chip_of(), and the release

OFFSET = "0x0"
MAX_BYTES = 0x8000           # the partition table starts here
USB_WAIT_S = 20.0
USB_GAP_S = 1.0
VERIFY = ["--before", "default_reset", "--after", "no_reset", "verify_flash"]
WRITE = ["--before", "default_reset", "--after", "no_reset", "write_flash",
         "--flash_mode", "keep", "--flash_freq", "keep", "--flash_size", "keep"]
WRITE_OK = "Hash of data verified."
READ_OTADATA = ["--before", "default_reset", "--after", "no_reset", "read_flash", "0xd000", "0x2000"]
OTA_STATE = {0: "NEW", 1: "PENDING_VERIFY", 2: "VALID", 3: "INVALID", 4: "ABORTED", 0xFFFFFFFF: "UNDEFINED"}
CALL_TIMEOUT_S = 180
# esptool 4.x: "Verifying 0x<n> (<n>) bytes @ 0x<off> in flash against <file>..." and then
# "-- verify OK (digest matched)" or "-- verify FAILED (digest mismatch)"
VERIFY_RX = re.compile(r"^-- verify (OK|FAILED)", re.M)
CHIP_RX = re.compile(r"^Chip is (\S+)", re.M)


def built_facts(path):
    """({bytes, sha256}, None) for a usable --built, else (None, why)."""
    try:
        data = open(path, "rb").read()
    except OSError as e:
        return None, "--built cannot be read: %s" % e
    if not data or data[0] != 0xE9:
        return None, "--built is not an ESP image (first byte not 0xE9): %s" % path
    if len(data) > MAX_BYTES:
        return None, "--built is %d bytes, more than 0x8000: %s" % (len(data), path)
    return {"path": os.path.abspath(path), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}, None


def verdict_of(c):
    """"match", "mismatch" or None (no verify line: the chip was not read) for a VERIFY call."""
    found = VERIFY_RX.findall(c["out"])
    if len(found) != 1:
        return None
    if found[0] == "OK":
        return "match" if c["rc"] == 0 else None
    return "mismatch"


def chip_in(c):
    m = CHIP_RX.search(c["out"])
    return m.group(1) if m else None


def wait_usb(environ, sleep, wait_s=USB_WAIT_S):
    """True once a device matches GI_WICAN_DEVICE, within wait_s."""
    t = 0.0
    while True:
        if GS.present("wican", environ):
            return True
        if t >= wait_s:
            return False
        sleep(USB_GAP_S)
        t += USB_GAP_S


def parse_otadata(blob):
    """The two otadata entries of a 0x2000 read, and the one the bootloader runs.

    Each entry (esp_ota_select_entry_t): uint32 ota_seq, 20-byte label, uint32 ota_state,
    uint32 crc. The crc is esp_rom_crc32_le(UINT32_MAX, &ota_seq, 4), which is zlib's crc32
    from an init of 0xFFFFFFFF (measured on this WiCAN 2026-10-04: ota_rollback_rehearsal's
    parse_otadata, which this follows). An erased entry (seq 0xFFFFFFFF) is blank. The running
    entry is the highest ota_seq among those with a good crc and not INVALID or ABORTED, its
    slot ota_((seq - 1) % 2): the bootloader skips INVALID and ABORTED entries under rollback."""
    out = []
    for i in range(2):
        sec = blob[i * 0x1000: i * 0x1000 + 32]
        if len(sec) < 32:
            out.append({"index": i, "error": "short read"})
            continue
        seq, _label, state, crc = struct.unpack("<I20sII", sec)
        blank = seq == 0xFFFFFFFF
        out.append({"index": i, "ota_seq": seq, "blank": blank, "ota_state": state,
                    "state_name": OTA_STATE.get(state, "0x%08X" % state),
                    "crc_ok": None if blank else (zlib.crc32(sec[:4], 0xFFFFFFFF) & 0xFFFFFFFF) == crc})
    usable = [s for s in out if "error" not in s and not s["blank"] and s["crc_ok"] and s["ota_state"] not in (3, 4)]
    running = None
    if usable:
        best = max(usable, key=lambda s: s["ota_seq"])
        running = {"sector": best["index"], "ota_seq": best["ota_seq"], "slot": "ota_%d" % ((best["ota_seq"] - 1) % 2),
                   "state_name": best["state_name"]}
    return {"sectors": out, "running": running}


def run_otadata(rec, argv, port, out_bin, environ, release):
    """The otadata op, once the port is known: READ_OTADATA into out_bin, parsed into rec."""
    rec["dump"] = os.path.basename(out_bin)
    c = WR.call(argv, port, READ_OTADATA + [out_bin], environ, CALL_TIMEOUT_S)
    rec["calls"].append(dict(c, what="read otadata"))
    rec["chip"] = chip_in(c)
    try:
        blob = open(out_bin, "rb").read() if c["rc"] == 0 else b""
    except OSError:
        blob = b""
    if len(blob) != 0x2000:
        return release(1, "the otadata read failed (esptool exit %s, %d bytes)" % (c["rc"], len(blob)))
    rec["otadata"] = parse_otadata(blob)
    r = rec["otadata"]["running"]
    if r is None:
        return release(1, "otadata read; no entry the bootloader would run (sectors %s)"
                       % [(s.get("ota_seq"), s.get("state_name"), s.get("crc_ok")) for s in rec["otadata"]["sectors"]])
    return release(0, "otadata read: the running entry is sector %d, seq %d, slot %s, state %s"
                   % (r["sector"], r["ota_seq"], r["slot"], r["state_name"]))


def run_read(rec, argv, port, facts, out_bin, environ, release):
    """The read op, once the port is known: 0x0 over --built's length into out_bin."""
    rec["dump"] = os.path.basename(out_bin)
    n = facts["bytes"]
    c = WR.call(argv, port, ["--before", "default_reset", "--after", "no_reset", "read_flash", OFFSET,
                             "0x%x" % n, out_bin], environ, CALL_TIMEOUT_S)
    rec["calls"].append(dict(c, what="read 0x0"))
    rec["chip"] = chip_in(c)
    try:
        blob = open(out_bin, "rb").read() if c["rc"] == 0 else b""
    except OSError:
        blob = b""
    if len(blob) != n:
        return release(1, "the read of 0x0 failed (esptool exit %s, %d of %d bytes)" % (c["rc"], len(blob), n))
    sha = hashlib.sha256(blob).hexdigest()
    rec["read"] = {"bytes": len(blob), "sha256": sha, "is_built": sha == facts["sha256"]}
    return release(0, "read 0x0 over %d B: sha256 %s, %s --built's (sha256 %s)"
                   % (n, sha[:8], "the same as" if sha == facts["sha256"] else "NOT", facts["sha256"][:8]))


PTABLE_OFFSET = 0x8000
PTABLE_LEN = 0xC00
PART_MAGIC = 0x50AA          # an ESP-IDF partition entry's first two bytes, AA 50
DATA_TYPE = 1


def parse_ptable(blob):
    """[{label, type, subtype, offset, size}] of an ESP-IDF partition table: 32-byte entries
    (uint16 magic 0x50AA, uint8 type, uint8 subtype, uint32 offset, uint32 size, 16-byte label,
    uint32 flags), ending at the first entry without the magic (the MD5 entry, or erased bytes)."""
    out = []
    for k in range(0, len(blob) - 31, 32):
        magic, typ, sub, off, size, label, _flags = struct.unpack("<HBBII16sI", blob[k:k + 32])
        if magic != PART_MAGIC:
            break
        out.append({"label": label.split(b"\x00")[0].decode("ascii", "replace"), "type": typ,
                    "subtype": sub, "offset": off, "size": size})
    return out


def read_rate(board, n):
    """(esptool's options, the call's limit in s) for a read of n bytes from the board. Behind a USB
    bridge (the Pro's), the board's read_baud, and three times the read's own time (10 bits a byte)
    where that is over CALL_TIMEOUT_S; on the chip's own USB, neither (2026-12-29: the Pro's 6 MB
    storage ran into CALL_TIMEOUT_S at esptool's default 115200)."""
    baud = board["read_baud"]
    if not baud:
        return [], CALL_TIMEOUT_S
    return ["--baud", str(baud)], max(CALL_TIMEOUT_S, 3 * n * 10 // baud)


def read_gone(rec, argv, port, off, n, path, environ, what, board):
    """read_flash off n into path, its bytes returned and path REMOVED at once, read or not: a
    data partition (NVS) holds the WiFi credentials, so its bytes are never kept or printed."""
    try:
        rate, limit = read_rate(board, n)
        c = WR.call(argv, port, rate + ["--before", "default_reset", "--after", "no_reset", "read_flash",
                                        "0x%x" % off, "0x%x" % n, path], environ, limit)
        rec["calls"].append(dict(c, what=what))
        blob = open(path, "rb").read() if c["rc"] == 0 and os.path.exists(path) else b""
    finally:
        if os.path.exists(path):
            os.remove(path)
    return c, blob


def run_data(rec, argv, port, out_bin, environ, release, board):
    """The data op (2026-12-16, spec 6.7 "RAM only"): the partition table at 0x8000, then every
    data partition (type 1) it lists, each read whole into out_bin and removed at once. Only each
    one's sha256, offset and size are recorded."""
    c, pt = read_gone(rec, argv, port, PTABLE_OFFSET, PTABLE_LEN, out_bin, environ, "read the partition table",
                      board)
    rec["chip"] = chip_in(c)
    if len(pt) != PTABLE_LEN:
        return release(1, "the partition table read failed (esptool exit %s, %d bytes)" % (c["rc"], len(pt)))
    parts = parse_ptable(pt)
    data = [p for p in parts if p["type"] == DATA_TYPE]
    rec["data"] = {"ptable_sha256": hashlib.sha256(pt).hexdigest(), "partitions": []}
    if not data:
        return release(1, "the partition table lists no data partition (%d entries)" % len(parts))
    for p in data:
        c, blob = read_gone(rec, argv, port, p["offset"], p["size"], out_bin, environ, "read " + p["label"], board)
        if len(blob) != p["size"]:
            return release(1, "the read of %s failed (esptool exit %s, %d of %d bytes)"
                           % (p["label"], c["rc"], len(blob), p["size"]))
        rec["data"]["partitions"].append(dict(p, sha256=hashlib.sha256(blob).hexdigest()))
    return release(0, "read the partition table and %d data partitions: %s"
                   % (len(data), ", ".join("%s %s" % (p["label"], p["sha256"][:8]) for p in rec["data"]["partitions"])))


def run(op, built, environ=None, sleep=time.sleep, usb_wait_s=USB_WAIT_S, out_bin=None):
    """(exit, record) of check, ensure, otadata, read or data (out_bin: where the otadata or read
    op's bytes go; for data, the scratch file each read goes to and is removed from)."""
    environ = os.environ if environ is None else environ
    rec = {"tool": "wican_boot.py", "op": op, "when": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "calls": [],
           "board": None, "offset": OFFSET, "before": None, "written": None, "after": None, "release": None}

    def done(code, detail):
        rec.update(exit=code, detail=detail)
        return code, rec
    if op in ("otadata", "data"):
        facts = None
        if not out_bin:
            return done(2, "refused, nothing sent: no file for the %s read" % op)
    else:
        facts, why = built_facts(built)
        rec["built"] = facts
        if facts is None:
            return done(2, "refused, nothing sent to the WiCAN: %s" % why)
        if op == "read" and not out_bin:
            return done(2, "refused, nothing sent: no file for the read")
    try:
        board = GB.wican(environ)
        rec["board"] = board["board"]
        rec["esptool"] = GE.checked(environ)
        if not wait_usb(environ, sleep, usb_wait_s):
            return done(2, "refused, nothing sent: the WiCAN is not on USB (no device matches GI_WICAN_DEVICE "
                        "in %.0f s); the bench supply must be on" % usb_wait_s)
        port = GS.port("wican", environ, esptool=True)
    except (GB.Refused, GE.Refused, GS.Refused) as e:
        return done(2, "refused, nothing sent to the WiCAN: %s" % e)
    argv = rec["esptool"]["argv"]

    def release(code, detail):
        """wican_rom.py's release, whatever came before: VERIFY and WRITE left the chip in its
        ROM loader. A release that fails makes the exit 1."""
        rc, r = WR.run("release", environ, sleep=sleep)
        rec["release"] = {k: r.get(k) for k in ("exit", "held", "released", "detail", "calls")}
        if rc != 0:
            return done(1, "%s; then the release FAILED: %s" % (detail, r.get("detail")))
        return done(code, "%s; released (%s)" % (detail, r.get("detail")))

    if op == "otadata":
        return run_otadata(rec, argv, port, out_bin, environ, release)
    if op == "read":
        return run_read(rec, argv, port, facts, out_bin, environ, release)
    if op == "data":
        return run_data(rec, argv, port, out_bin, environ, release, board)
    first = WR.call(argv, port, VERIFY + [OFFSET, facts["path"]], environ, CALL_TIMEOUT_S)
    rec["calls"].append(dict(first, what="verify"))
    rec["chip"] = chip_in(first)
    rec["before"] = verdict_of(first)
    if rec["before"] is None:
        return release(2, "the verify did not read the chip (esptool exit %s, no verify line)" % first["rc"])
    if rec["before"] == "match":
        return release(0, "the bootloader at 0x0 is the build's (%d B, sha256 %s)"
                       % (facts["bytes"], facts["sha256"][:8]))
    what = "the bootloader at 0x0 is NOT the build's (%d B, sha256 %s)" % (facts["bytes"], facts["sha256"][:8])
    if op == "check":
        return release(1, what)
    if rec["chip"] != board["chip"]:
        return release(1, "%s, and the chip answered as %s, not %s (%s): not written"
                       % (what, rec["chip"], board["chip"], board["board"]))
    wr = WR.call(argv, port, WRITE + [OFFSET, facts["path"]], environ, CALL_TIMEOUT_S)
    rec["calls"].append(dict(wr, what="write"))
    rec["written"] = wr["rc"] == 0 and WRITE_OK in wr["out"]
    if not rec["written"]:
        return release(1, "%s; the write FAILED (esptool exit %s, %r %s)"
                       % (what, wr["rc"], WRITE_OK, "seen" if WRITE_OK in wr["out"] else "not seen"))
    again = WR.call(argv, port, VERIFY + [OFFSET, facts["path"]], environ, CALL_TIMEOUT_S)
    rec["calls"].append(dict(again, what="verify after"))
    rec["after"] = verdict_of(again)
    if rec["after"] != "match":
        return release(1, "%s; written, and the verify after it read %s" % (what, rec["after"]))
    return release(0, "%s; written, and the verify after it matched" % what)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("op", choices=["check", "ensure", "otadata", "read", "data"])
    ap.add_argument("--built", help="a bootloader.bin (check, ensure and read)")
    ap.add_argument("--out", required=True, help="the record (JSON); refused if it exists")
    ap.add_argument("--usb-wait", type=float, default=USB_WAIT_S,
                    help="seconds to wait for the WiCAN on USB (default %(default)s)")
    a = ap.parse_args(argv)
    if os.path.exists(a.out):
        print("refused: %s exists" % a.out)
        return 2
    if a.op not in ("otadata", "data") and not a.built:
        print("refused: %s needs --built" % a.op)
        return 2
    stem = a.out[:-len(".json")] if a.out.endswith(".json") else a.out
    out_bin = {"otadata": stem + "_otadata.bin", "read": stem + "_boot.bin", "data": stem + "_read.tmp"}.get(a.op)
    code, rec = run(a.op, a.built, usb_wait_s=a.usb_wait, out_bin=out_bin)
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
    for c in rec["calls"]:
        print("esptool %s: exit %s" % (c["opts"], c["rc"]))
    print("%s: %s" % ("PASS" if code == 0 else "FAIL" if code == 1 else "REFUSED", rec["detail"]))
    print("wrote %s" % a.out)
    return code


if __name__ == "__main__":
    sys.exit(main())
