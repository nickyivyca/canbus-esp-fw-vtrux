"""Which boards are up, and which segment does each adapter see? Read off the wire.

Gen-inhibit tester, 2026-10-07. Run at the start of a bench session, before
flashing anything, so the board state recorded in firmware/bench-holder.md comes
from the wire rather than from a report.

Each adapter is opened ON ITS OWN, one after another, for --seconds, and
nothing is transmitted. Listen-only is applied by the mechanism each backend
actually honours (tools-reference.md: `listen_only=True` is swallowed):
  Kvaser  NORMAL, labelled ACKING. This Leaf Light v2 has NO silent mode
          (driver channel caps 0x000000C1; 2026-10-09): opened with
          driver_mode=False it still ACKed, so every census row before that
          date labelled "silent (driver_mode=False)" was in fact ACKING.
  PCAN    state=BusState.PASSIVE (python-can 4.6.1 has no LISTEN_ONLY member;
          PcanBus maps PASSIVE to the PCAN listen-only parameter)
  gs_usb  python-can 4.6 exposes no listen-only mode, so the Innomaker opens in
          NORMAL mode and ACKs. Its row is labelled ACKING, never passive.
A silent adapter's "0 error frames" says nothing about the segment
(tools-reference.md).

Per adapter it prints the ID census, the WiCAN diag pages decoded by gi_diag.py
(the diag DBC from git, by schema byte, checked against the run identity the record
keeps; a page on another schema is refused for that adapter, never decoded), and the
raw 0x7F4-0x7F7 payloads so the interposer side can identify its own board with its
own tool.

Usage (repo root):
  py -3.14 gen-inhibit/tools/bench/bench_census.py [--seconds 8] [--only kvaser,pcan,gs_usb]
Writes runs/bench_census_<stamp>.json (never overwrites).
"""
import argparse
import json
import os
import sys
import time


import can                                                      # noqa: E402
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)
import gi_diag  # noqa: E402  the diag DBC from git, by schema byte (toolkit item 10)

HERE = os.path.dirname(os.path.abspath(__file__))
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
BITRATE = 500000
WICAN_IDS = (0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9)
X2_IDS = (0x7F4, 0x7F5, 0x7F6, 0x7F7)


def fnv1a32(s):
    h = 0x811C9DC5
    for b in s.encode("ascii"):
        h ^= b
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def open_adapter(name):
    if name == "kvaser":
        from kvaser_bus import kvaser_bus  # noqa: E402  the pinned can-tools' Linux fixes (2026-11-11)
        return kvaser_bus(channel=0, bitrate=BITRATE,
                          driver_mode=True), "ACKING (normal; this Leaf Light v2 has no silent mode)"
    if name == "pcan":
        from kvaser_bus import pcan_bus  # noqa: E402  the PCAN by its canctl role (2026-11-18)
        return pcan_bus(bitrate=BITRATE,
                       state=can.BusState.PASSIVE), \
            "listen-only (state=BusState.PASSIVE)"
    if name == "gs_usb":
        try:
            import libusb_package
            import usb.backend.libusb1 as lb
            lb.get_backend(find_library=libusb_package.find_library)
        except Exception:
            pass
        # canmain, CAN1's Innomaker, by its canctl role (the user's ruling of 2026-11-18: never by
        # index; by index the first gs_usb device listed may be canchg, on the X2's CAN2)
        from kvaser_bus import innomaker_bus  # noqa: E402
        return innomaker_bus("canmain", bitrate=BITRATE), "ACKING (normal mode, no listen-only)"
    raise ValueError(name)


def shared_census():
    """shared/bench's vtrux_bench.census.census, at gen-inhibit's "shared/bench" pin
    (gi_core_pin; the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 7)."""
    import gi_core_pin
    gi_core_pin.use_bench()
    from vtrux_bench.census import census as shared
    return shared


def census(name, seconds, schemas, ident=None):
    """One adapter's census. The ID count, the last payload per id and the error-frame
    count are shared/bench's census() (from 2026-12-04); its on_frame hands each WiCAN
    diag page, in the order received, to one gi_diag.Decoder, and the last page of each
    WiCAN id is kept decoded. Opening by role, the decode, the labels and the record stay
    here."""
    out = {"adapter": name}
    count = shared_census()     # a pin refusal stops the census; it is not an open failure
    try:
        bus, how = open_adapter(name)
    except Exception as e:
        out["error"] = "open failed: %r" % (e,)
        return out
    out["mode"] = how
    dec = gi_diag.Decoder(schemas, ident)
    wican = {}
    refused = [None]

    def on_frame(m):
        if m.arbitration_id not in WICAN_IDS or refused[0] is not None:
            return
        key = "0x%03X" % m.arbitration_id
        try:
            d = dec.feed(m.arbitration_id, bytes(m.data), t=m.timestamp, decode_choices=False)
        except gi_diag.DiagError as e:
            refused[0] = "%s: %s" % (type(e).__name__, e)
            return
        except Exception as e:
            wican[key] = "decode failed: %r" % (e,)
            return
        if isinstance(d, gi_diag.Undecodable):
            wican[key] = "undecodable: %s" % d.reason
        else:
            wican[key] = {k: (int(v) if float(v).is_integer() else float(v)) for k, v in d.items()}
    try:
        c = count(bus, seconds, on_frame=on_frame)
    finally:
        # an Innomaker's shutdown frees its pyusb handle and hands canmain back to socketcan, down
        bus.shutdown()
    out["frames"] = c["frames"]
    out["error_frames"] = c["error_frames"]
    out["seconds"] = seconds
    out["ids"] = {"0x%03X" % k: v for k, v in sorted(c["ids"].items())}
    if refused[0]:
        wican = {}
    out["wican_last_decoded"] = wican
    out["wican_decode"] = dict(dec.summary(), refused=refused[0])
    out["x2_last_raw"] = {"0x%03X" % f: c["last"][f].hex() for f in X2_IDS
                          if f in c["last"]}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--only", default="kvaser,pcan,gs_usb")
    a = ap.parse_args()
    schemas = gi_diag.SchemaSet.from_git()
    ident = gi_diag.run_identity(schemas=schemas)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    rec = {"when": stamp, "decoder": ident, "adapters": []}
    for name in a.only.split(","):
        print("--- %s, %.0f s" % (name, a.seconds))
        r = census(name, a.seconds, schemas, ident)
        rec["adapters"].append(r)
        if "error" in r:
            print("  %s" % r["error"])
            continue
        print("  mode %s: %d frames, %d error frames, %d ids"
              % (r["mode"], r["frames"], r["error_frames"], len(r["ids"])))
        print("  ids: %s" % ", ".join("%s:%d" % kv for kv in r["ids"].items()))
        if r["wican_decode"]["refused"]:
            print("  wican pages REFUSED, not decoded: %s" % r["wican_decode"]["refused"])
        for fid, d in r["wican_last_decoded"].items():
            print("  wican %s %s" % (fid, d))
        b = r["wican_last_decoded"].get("0x7F3")
        if isinstance(b, dict) and "diag_build_id" in b:   # schema 8 on (port step 0c)
            print("  0x7F3 build id %08x" % b["diag_build_id"])
        elif isinstance(b, dict) and "diag_git_hash" in b:
            print("  0x7F3 hash 0x%08X" % b["diag_git_hash"])
        for fid, raw in r["x2_last_raw"].items():
            print("  x2 %s raw %s" % (fid, raw))
    os.makedirs(RUNS, exist_ok=True)
    path = os.path.join(RUNS, "bench_census_%s.json" % stamp)
    with open(path, "x", encoding="ascii") as fh:
        json.dump(rec, fh, indent=2, sort_keys=True)
    print("wrote %s" % path)
    for sha in ("3373f49", "6771edf", "2dafff9", "aaab89a"):
        print("  reference fnv1a32(%s) = 0x%08X" % (sha, fnv1a32(sha)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
