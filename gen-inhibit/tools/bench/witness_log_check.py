#!/usr/bin/env python3
"""The truck witness's log file, read for two bring-up checks (gen-inhibit tester,
2026-12-08; the gen-inhibit reviewer's job of that day, item 4, Q34).

The bring-up doc ($REVERSE_IT_DIR/projects/vtrux/notes/gen-inhibit-truck-bringup.md)
needs two reads that come from the witness's own log, not from the device:
  build-id  precondition 1.5's wire read: every 0x7F3 page (diag_build_id) on the
            device's bus, decoded with the diag DBC through gi_diag, equals the first
            four bytes of the image hash.
  silent    2.1 step 4: no frame with a device ID (0x7DF, 0x7E0, 0x7F0-0x7F3, 0x7F8,
            0x7F9) on the device's bus in a window; with --set observe, 2.2 step 6a's
            set (0x7F1-0x7F3, 0x7F8, 0x7F9).

    python3.13 -B witness_log_check.py build-id <log> (--image <.bin> | --image-hash <hex>) [--out J]
    python3.13 -B witness_log_check.py silent <log> [--from S] [--to S] [--set mode0|observe] [--out J]

THE LOG. Any format the pinned canbench reads by content (canbench.parsers.parse_file):
the Vtrux head-unit logger's PEAK TRC 2.1 (com.reverseit.vtrux 1.14; its writer copies
can-tools' trcwriter.py layout), can-tools' can_logger output (.trc or candump), and
the others canbench lists. Times are offsets from the file's first record, in seconds.

THE DEVICE'S BUS, BY CONTENT. A bus number in a log is the logger's, not the vehicle's:
the head-unit logger numbers its dongles in first-seen order, and the numbers swap
between sessions (the Android session, 2026-12-08). So the bus is picked by the
powertrain anchors of $REVERSE_IT_DIR/projects/vtrux/README.md ("Bus Identification"):
0x051 plus 21 IDs exclusive to the powertrain bus. The WiCAN reads 0x051 there, so the
bus that carries it is the device's. pick_bus() takes a bus only if it carries 0x051
and at least MIN_ANCHORS distinct anchors on its own evidence, and every other bus
carries none. Anything else is UNRESOLVED (exit 2), never a winner by elimination.

LOSSES MAKE A ZERO VOID. The head-unit logger records what it lost (the Android
session, 2026-12-08): an all-bus EV "app dropped N frame(s) ..." and, per bus, an ST
record with the overrun bit and an EV "adapter overflow flag on N frame(s)". A
candump log carries a Linux error frame with CAN_ERR_CRTL_RX_OVERFLOW. Any of these in
the window, on the device's bus or on no bus, makes `silent` VOID. So does a window
with no frame heard on the device's bus: a zero needs the bus to have been heard.

TX ROWS. A row the logger marks Tx is the logger's own send, not the device's. It is
counted and listed apart, and does not decide the verdict. The head-unit logger runs
its dongles listen-only and never sends, so every row it writes is Rx.

Exit: 0 PASS or SILENT; 1 FAIL or FRAMES; 2 VOID, UNRESOLVED or refused. Tested by
test_witness_log_check.py.
"""
import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

PT_ANCHORS = frozenset((0x051, 0x592, 0x594, 0x596, 0x597, 0x599, 0x5A0, 0x5A2, 0x639, 0x63A,
                        0x63C, 0x63D, 0x63F, 0x640, 0x644, 0x645, 0x646, 0x647, 0x648, 0x649,
                        0x64A, 0x64B))
CMD = 0x051
MIN_ANCHORS = 3
BUILD_ID = 0x7F3
DIAG_IDS = (0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9)
ID_SETS = {
    "mode0": (0x7DF, 0x7E0, 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9),
    "observe": (0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9),
}
LOSS_TEXT = re.compile(r"dropped|overflow|overrun", re.I)
PCAN_OVERRUN_BITS = 0x00002 | 0x00040   # PCAN_ERROR_OVERRUN | PCAN_ERROR_QOVERRUN
CAN_ERR_CRTL_RX_OVERFLOW = 0x01


class Refused(Exception):
    pass


# ---------------------------------------------------------------- reading the log

def read_log(path):
    """Every record of the log through the pinned canbench, as plain dicts:
    {"t", "bus", "kind" ("frame", "error" or the TRC record type), "id", "data", "tx", "text"},
    t in seconds from the first record."""
    sys.path.insert(0, os.path.dirname(HERE))
    import can_tools_pin  # noqa: E402  the tools/ folder's pin tool
    can_tools_pin.use()
    from canbench.parsers import parse_file
    out, t0 = [], None
    for r in parse_file(path, include_errors=True, include_events=True):
        if t0 is None:
            t0 = r.timestamp
        if type(r).__name__ == "CANFrame":
            kind = "error" if r.is_error else "frame"
            text = ""
        else:
            kind, text = r.kind, r.text or ""
        out.append({"t": r.timestamp - t0, "bus": r.bus, "kind": kind,
                    "id": r.arbitration_id, "data": bytes(r.data or b""),
                    "tx": bool(r.is_tx), "text": text})
    return out


def is_loss(rec):
    """A record that says frames were lost: an EV naming a drop, an overflow or an overrun;
    an ST whose status has PEAK's overrun bit; a Linux error frame with the rx overflow
    bit. A canbench raw-text EV beside an error record ("canbench-raw linux id=... data=...")
    names no loss word, so it counts only through its ST record."""
    k = rec["kind"]
    if k == "EV":
        return bool(LOSS_TEXT.search(rec["text"]))
    if k == "ST":
        d = rec["data"]
        return len(d) == 4 and bool(int.from_bytes(d, "big") & PCAN_OVERRUN_BITS)
    if k in ("error", "ERR"):   # candump's error frame: a CANEvent ERR when events are asked for
        d = rec["data"]
        return len(d) > 1 and bool(d[1] & CAN_ERR_CRTL_RX_OVERFLOW)
    return False


# ---------------------------------------------------------------- the device's bus

def pick_bus(records):
    """(bus, why): the one bus that carries 0x051 and >= MIN_ANCHORS distinct powertrain
    anchors, with no anchor on any other bus. Raises Refused (UNRESOLVED) otherwise."""
    anchors = {}
    for r in records:
        if r["kind"] == "frame" and r["id"] in PT_ANCHORS:
            anchors.setdefault(r["bus"], set()).add(r["id"])
    score = {b: sorted(s) for b, s in anchors.items()}
    shown = ", ".join("bus %s: %d anchor(s)%s" % (b, len(s), " with 0x051" if CMD in s else "")
                      for b, s in sorted(score.items(), key=lambda x: str(x[0]))) or "no anchor on any bus"
    if len(score) != 1:
        raise Refused("UNRESOLVED: anchors on %d buses (%s); a bus is taken only if it alone "
                      "carries them" % (len(score), shown))
    (bus, ids), = score.items()
    if CMD not in ids or len(ids) < MIN_ANCHORS:
        raise Refused("UNRESOLVED: %s; the device's bus must carry 0x051 and at least %d "
                      "distinct powertrain anchors" % (shown, MIN_ANCHORS))
    return bus, "bus %s: 0x051 and %d distinct powertrain anchors (%s); no anchor on any other bus" % (
        bus, len(ids), " ".join("%03X" % i for i in ids))


# ---------------------------------------------------------------- build-id

def image_hash_of(image=None, image_hash=None):
    if image:
        import image_elf_sha
        return image_elf_sha.read_file(image)["elf_sha256"]
    h = (image_hash or "").lower()
    if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
        raise Refused("refused: --image-hash must be 64 hex digits")
    return h


def build_id_check(records, img_hash, decode=None):
    """Every 0x7F3 page on the device's bus (Rx), decoded with the diag DBC, against the
    image hash's first four bytes. decode: [(t, id, data)] -> [(t, id, page)] (default
    gi_diag.decode_pages). Returns the result dict."""
    bus, why = pick_bus(records)
    frames = [(r["t"], r["id"], r["data"]) for r in records
              if r["kind"] == "frame" and r["bus"] == bus and not r["tx"] and r["id"] in DIAG_IDS]
    if decode is None:
        import gi_diag
        decode = lambda fr: gi_diag.decode_pages(fr)[0]  # noqa: E731
    want = img_hash[:8]
    pages, bad = [], []
    for t, fid, page in decode(frames):
        if fid != BUILD_ID:
            continue
        bid = page.get("diag_build_id") if isinstance(page, dict) else None
        wire = "%08x" % bid if isinstance(bid, int) and 0 <= bid <= 0xFFFFFFFF else None
        pages.append({"t": round(t, 3), "diag_build_id": wire})
        if wire != want:
            bad.append(pages[-1])
    counts = {"%03X" % i: sum(1 for f in frames if f[1] == i) for i in DIAG_IDS}
    if not pages:
        verdict, reason = "FAIL", "no 0x7F3 page on the device's bus (diag pages per ID: %s)" % counts
    elif bad:
        verdict, reason = "FAIL", "%d of %d 0x7F3 pages do not carry %s: first %s" % (
            len(bad), len(pages), want, bad[0])
    else:
        verdict, reason = "PASS", "all %d 0x7F3 pages carry diag_build_id %s" % (len(pages), want)
    return {"check": "build-id", "verdict": verdict, "reason": reason, "bus": bus, "bus_why": why,
            "image_hash": img_hash, "want": want, "pages": len(pages), "mismatches": bad[:20],
            "first_page_t": pages[0]["t"] if pages else None, "diag_counts": counts}


# ---------------------------------------------------------------- silent

def silent_check(records, t_from=None, t_to=None, id_set="mode0"):
    """No frame with a device ID on the device's bus in [t_from, t_to]. Returns the result."""
    if id_set not in ID_SETS:
        raise Refused("refused: --set must be one of %s" % ", ".join(sorted(ID_SETS)))
    ids = ID_SETS[id_set]
    bus, why = pick_bus(records)
    lo = 0.0 if t_from is None else t_from
    hi = max([r["t"] for r in records] or [0.0]) if t_to is None else t_to
    if hi <= lo:
        raise Refused("refused: the window %.3f-%.3f s is empty" % (lo, hi))
    win = [r for r in records if lo <= r["t"] <= hi]
    heard = sum(1 for r in win if r["kind"] == "frame" and r["bus"] == bus)
    losses = [{"t": round(r["t"], 3), "bus": r["bus"], "kind": r["kind"], "text": r["text"][:120]}
              for r in win if is_loss(r) and r["bus"] in (bus, None, 0)]
    dev = [r for r in win if r["kind"] == "frame" and r["id"] in ids and r["bus"] == bus]
    found = [{"t": round(r["t"], 3), "id": "%03X" % r["id"], "data": r["data"].hex()} for r in dev if not r["tx"]]
    own_tx = [{"t": round(r["t"], 3), "id": "%03X" % r["id"]} for r in dev if r["tx"]]
    elsewhere = sorted({(str(r["bus"]), "%03X" % r["id"]) for r in win
                        if r["kind"] == "frame" and r["id"] in ids and r["bus"] != bus})
    errors = sum(1 for r in win if r["bus"] == bus and r["kind"] in ("error", "ER", "ERR"))
    if found:
        verdict, reason = "FRAMES", "%d frame(s) with a device ID on the device's bus; first %s" % (
            len(found), found[0])
    elif losses:
        verdict, reason = "VOID", "%d loss record(s) in the window; first %s" % (len(losses), losses[0])
    elif not heard:
        verdict, reason = "VOID", "no frame heard on the device's bus in the window"
    else:
        verdict, reason = "SILENT", "no device-ID frame among %d frames on the device's bus" % heard
    return {"check": "silent", "verdict": verdict, "reason": reason, "set": id_set,
            "ids": ["%03X" % i for i in ids], "bus": bus, "bus_why": why,
            "window_s": [round(lo, 3), round(hi, 3)], "frames_heard": heard, "error_records": errors,
            "losses": losses[:20], "device_frames": found[:50], "logger_tx": own_tx[:50],
            "ids_on_other_buses": elsewhere}


EXIT = {"PASS": 0, "SILENT": 0, "FAIL": 1, "FRAMES": 1, "VOID": 2}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build-id")
    b.add_argument("log")
    g = b.add_mutually_exclusive_group(required=True)
    g.add_argument("--image")
    g.add_argument("--image-hash")
    b.add_argument("--out")
    s = sub.add_parser("silent")
    s.add_argument("log")
    s.add_argument("--from", dest="t_from", type=float)
    s.add_argument("--to", dest="t_to", type=float)
    s.add_argument("--set", default="mode0")
    s.add_argument("--out")
    a = ap.parse_args(argv)
    try:
        recs = read_log(a.log)
        if a.cmd == "build-id":
            res = build_id_check(recs, image_hash_of(a.image, a.image_hash))
        else:
            res = silent_check(recs, a.t_from, a.t_to, a.set)
    except Refused as exc:
        res = {"check": a.cmd, "verdict": "UNRESOLVED" if "UNRESOLVED" in str(exc) else "REFUSED",
               "reason": str(exc)}
    res["log"] = os.path.abspath(a.log)
    print("%s %s: %s" % (res["check"], res["verdict"], res["reason"]))
    if res.get("bus_why"):
        print("  device's bus: %s" % res["bus_why"])
    if a.out:
        with open(a.out, "w", encoding="ascii") as f:
            json.dump(res, f, indent=1)
            f.write("\n")
    return EXIT.get(res["verdict"], 2)


if __name__ == "__main__":
    sys.exit(main())
