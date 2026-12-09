#!/usr/bin/env python3
"""Test of witness_log_check.py (gen-inhibit tester, 2026-12-08), no hardware.

The logs are written here, in this test's own scratch folder (gi_paths.scratch, removed
at exit):
  - TRC 2.1 in the head-unit logger's line layout (cancore TrcWriter.kt's refLine:
    "%7d %13s %s %2s %s", an all-bus record with "-" in the bus column), with its loss
    records: the all-bus EV "app dropped N frame(s) ...", an ST with PCAN's overrun bit,
    and the EV "adapter overflow flag on N frame(s)";
  - TRC 2.1 written by the pinned canbench's own TRCWriter (python-can messages);
  - a candump log with a Linux error frame carrying CAN_ERR_CRTL_RX_OVERFLOW.
0x7F3 payloads are packed as spec 10 says (test_build_id_verdict.py's packing) and
decoded through gi_diag, HEAD's diag DBC from git, by the tool's own build_id_check.
If the two head-unit sample logs named below are on this machine, the tool is also run
on them (the Android session's facts, 2026-12-08: the powertrain bus is bus 1 in the
first and bus 2 in the second, and neither has a device-ID frame).

    python3.13 -B test_witness_log_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gi_paths  # noqa: E402
import witness_log_check as W  # noqa: E402

IMG = "2bb236c4e4430a43caaa3c77e22991a8ccd05424ed187f8e1ba7a97bace5b734"
OTHER = "46f8cc4e" + "0" * 56
SAMPLES = (("vtrux_20261206_215515_T0.trc", 1), ("vtrux_20261207_182538_T0.trc", 2))
failures = []


def check(label, ok, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", label, (": " + detail) if detail else ""))
    if not ok:
        failures.append(label)


def build_payload(first8hex, schema=9):
    """Spec 10: B0-B3 the u32 whose most significant byte is the hash's first byte, sent
    little-endian; B4-B5 0 from schema 9; B6 the schema; B7 0."""
    return bytes(reversed(bytes.fromhex(first8hex))) + bytes([0, 0, schema, 0])


class Trc(object):
    """Lines in the head-unit logger's layout."""
    HEAD = (";$FILEVERSION=2.1\n;$STARTTIME=46364.0\n;$COLUMNS=N,O,T,B,I,d,R,L,D\n"
            ";   test log\n;---+-- ------+------ +- +- --+----- +- +- +--- +- -- -- -- -- -- -- --\n")

    def __init__(self):
        self.lines, self.n = [], 0

    def line(self, t, typ, bus, rest):
        self.n += 1
        self.lines.append("%7d %13s %s %2s %s" % (self.n, "%.3f" % (t * 1000.0), typ,
                                                  "-" if bus is None else str(bus), rest))

    def dt(self, t, bus, fid, data=b"\0" * 8, tx=False):
        self.line(t, "DT", bus, ("%8s %s -  %-4d %s" % ("%04X" % fid, "Tx" if tx else "Rx", len(data),
                                                         " ".join("%02X" % b for b in data))).rstrip())

    def ev(self, t, bus, text):
        self.line(t, "EV", bus, text)

    def st(self, t, bus, status):
        d = status.to_bytes(4, "big")
        self.line(t, "ST", bus, "%8s Rx -  %-4d %s" % ("-", 4, " ".join("%02X" % b for b in d)))

    def pt_traffic(self, bus, t0, t1, ids=(0x051, 0x592, 0x639), step=0.01):
        t = t0
        while t < t1:
            for i in ids:
                self.dt(t, bus, i)
            t += step

    def write(self, path):
        with open(path, "w", encoding="ascii", newline="\r\n") as f:
            f.write(self.HEAD + "\n".join(self.lines) + "\n")
        return path


def sorted_trc(build):
    """A Trc whose lines are put in time order after building (the logger writes in order)."""
    t = Trc()
    build(t)
    rows = sorted(t.lines, key=lambda s: float(s.split()[1]))
    t.lines = []
    for i, s in enumerate(rows, 1):
        parts = s.split(None, 1)
        t.lines.append("%7d %s" % (i, parts[1]))
    return t


def verdict(fn, *a, **k):
    try:
        return fn(*a, **k)["verdict"]
    except W.Refused as exc:
        return "UNRESOLVED" if "UNRESOLVED" in str(exc) else "REFUSED"
    except Exception as exc:   # a crash is a wrong result, so the check fails on it
        return "CRASH %s" % type(exc).__name__


def main():
    d = gi_paths.scratch("test-witness-log-check")
    p = lambda name: os.path.join(d, name)  # noqa: E731

    print("pick_bus: the device's bus by powertrain anchors")
    ok_log = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.5, 2, 0x0C9))).write(p("ok.trc"))
    recs = W.read_log(ok_log)
    check("one bus with 0x051 and 3 anchors, none elsewhere -> that bus", W.pick_bus(recs)[0] == 1)
    two = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.5, 2, 0x592))).write(p("two.trc"))
    check("an anchor on a second bus -> UNRESOLVED", verdict(W.silent_check, W.read_log(two)) == "UNRESOLVED")
    no51 = sorted_trc(lambda t: t.pt_traffic(1, 0, 1, ids=(0x592, 0x639, 0x640))).write(p("no51.trc"))
    check("no 0x051 -> UNRESOLVED", verdict(W.silent_check, W.read_log(no51)) == "UNRESOLVED")
    few = sorted_trc(lambda t: t.pt_traffic(1, 0, 1, ids=(0x051, 0x592))).write(p("few.trc"))
    check("0x051 and only 2 anchors -> UNRESOLVED", verdict(W.silent_check, W.read_log(few)) == "UNRESOLVED")
    none = sorted_trc(lambda t: t.dt(0.1, 1, 0x0C9)).write(p("none.trc"))
    check("no anchor at all -> UNRESOLVED", verdict(W.silent_check, W.read_log(none)) == "UNRESOLVED")
    swapped = sorted_trc(lambda t: (t.pt_traffic(2, 0, 1), t.dt(0.5, 1, 0x0C9))).write(p("swap.trc"))
    check("the same traffic on bus 2 -> bus 2", W.pick_bus(W.read_log(swapped))[0] == 2)

    print("silent: 2.1 step 4 and 2.2 step 6a")
    check("clean -> SILENT", verdict(W.silent_check, recs) == "SILENT")
    for fid in W.ID_SETS["mode0"]:
        lg = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.4, 1, fid))).write(p("dev%03X.trc" % fid))
        check("an Rx 0x%03X on the device's bus -> FRAMES" % fid, verdict(W.silent_check, W.read_log(lg)) == "FRAMES")
    other = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.4, 2, 0x7DF))).write(p("other.trc"))
    r = W.silent_check(W.read_log(other))
    check("0x7DF on another bus only -> SILENT, listed", r["verdict"] == "SILENT"
          and r["ids_on_other_buses"] == [("2", "7DF")], str(r["ids_on_other_buses"]))
    tx = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.4, 1, 0x7F1, tx=True))).write(p("tx.trc"))
    r = W.silent_check(W.read_log(tx))
    check("a Tx 0x7F1 (the logger's own) -> SILENT, listed as logger_tx",
          r["verdict"] == "SILENT" and len(r["logger_tx"]) == 1)
    out = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.9, 1, 0x7F3))).write(p("out.trc"))
    rr = W.read_log(out)
    check("a device frame after the window -> SILENT", verdict(W.silent_check, rr, 0.0, 0.8) == "SILENT")
    check("the same frame inside the window -> FRAMES", verdict(W.silent_check, rr, 0.0, 0.95) == "FRAMES")
    obs = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.4, 1, 0x7DF))).write(p("obs.trc"))
    ro = W.read_log(obs)
    check("0x7DF: FRAMES with --set mode0", verdict(W.silent_check, ro, id_set="mode0") == "FRAMES")
    check("0x7DF: SILENT with --set observe", verdict(W.silent_check, ro, id_set="observe") == "SILENT")
    check("an unknown --set is refused", verdict(W.silent_check, ro, id_set="nope") == "REFUSED")

    print("silent: loss records make a zero VOID")
    cases = (
        ("all-bus EV app dropped", lambda t: t.ev(0.5, None, "app dropped 3 frame(s) (flow pipe.log, tryEmit)"), "VOID"),
        ("EV adapter overflow on the device's bus", lambda t: t.ev(0.5, 1, "adapter overflow flag on 2 frame(s)"), "VOID"),
        ("ST overrun on the device's bus", lambda t: t.st(0.5, 1, 0x00002), "VOID"),
        ("ST queue overrun on the device's bus", lambda t: t.st(0.5, 1, 0x00040), "VOID"),
        ("ST overrun on the other bus", lambda t: t.st(0.5, 2, 0x00002), "SILENT"),
        ("ST state only (error passive), no overrun", lambda t: t.st(0.5, 1, 0x00010 | 0x00020), "SILENT"),
        ("canbench raw-text EV of an error frame", lambda t: t.ev(0.5, 1, "canbench-raw linux id=0000000C data=00 00 02 00 00 00 00 01"), "SILENT"),
    )
    for label, add, want in cases:
        lg = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.5, 2, 0x0C9), add(t))).write(p("loss.trc"))
        got = verdict(W.silent_check, W.read_log(lg))
        check("%s -> %s" % (label, want), got == want, got)
    late = sorted_trc(lambda t: (t.pt_traffic(1, 0, 1), t.ev(0.9, None, "app dropped 1 frame(s) (flow x, tryEmit)"))).write(p("late.trc"))
    check("a drop after the window -> SILENT", verdict(W.silent_check, W.read_log(late), 0.0, 0.8) == "SILENT")
    quiet = sorted_trc(lambda t: (t.pt_traffic(1, 0, 0.3), t.pt_traffic(1, 2.0, 2.3))).write(p("quiet.trc"))
    check("no frame on the device's bus in the window -> VOID",
          verdict(W.silent_check, W.read_log(quiet), 0.5, 1.5) == "VOID")
    check("an empty window is refused", verdict(W.silent_check, recs, 0.5, 0.5) == "REFUSED")

    print("silent: a candump log, Linux error frame with rx overflow")
    cd = p("cd.log")
    with open(cd, "w", encoding="ascii") as f:
        for i in range(100):
            for fid in (0x051, 0x592, 0x639):
                f.write("(%.6f) can0 %03X#0000000000000000\n" % (1700000000.0 + i * 0.01, fid))
        f.write("(%.6f) can0 20000004#0001000000000000\n" % 1700000000.5)
    rc = W.read_log(cd)
    check("candump: the overflow error frame read as a loss", any(W.is_loss(r) for r in rc))
    check("candump: overflow in the window -> VOID", verdict(W.silent_check, rc) == "VOID")
    check("candump: the window before it -> SILENT", verdict(W.silent_check, rc, 0.0, 0.4) == "SILENT")

    print("build-id: precondition 1.5's wire read, through gi_diag")
    def with_pages(first8, bus=1, tx=False):
        return lambda t: (t.pt_traffic(1, 0, 1), [t.dt(0.1 + 0.24 * k, bus, 0x7F3, build_payload(first8), tx=tx)
                                                  for k in range(3)])
    good = W.read_log(sorted_trc(with_pages(IMG[:8])).write(p("good.trc")))
    r = W.build_id_check(good, IMG)
    check("3 pages carrying 2bb236c4 -> PASS", r["verdict"] == "PASS" and r["pages"] == 3, r["reason"])
    r = W.build_id_check(good, OTHER)
    check("the same pages against another image -> FAIL", r["verdict"] == "FAIL" and len(r["mismatches"]) == 3)
    wrong_order = lambda t: (t.pt_traffic(1, 0, 1), t.dt(0.1, 1, 0x7F3, bytes.fromhex(IMG[:8]) + bytes([0, 0, 9, 0])))  # noqa: E731
    r = W.build_id_check(W.read_log(sorted_trc(wrong_order).write(p("order.trc"))), IMG)
    check("the hash bytes sent in order (not spec 10's u32) -> FAIL", r["verdict"] == "FAIL", r["reason"])
    r = W.build_id_check(recs, IMG)
    check("no 0x7F3 -> FAIL, naming it", r["verdict"] == "FAIL" and "no 0x7F3" in r["reason"])
    r = W.build_id_check(W.read_log(sorted_trc(with_pages(IMG[:8], bus=2)).write(p("pg2.trc"))), IMG)
    check("0x7F3 only on another bus -> FAIL", r["verdict"] == "FAIL" and r["pages"] == 0)
    r = W.build_id_check(W.read_log(sorted_trc(with_pages(IMG[:8], tx=True)).write(p("pgtx.trc"))), IMG)
    check("0x7F3 only as Tx rows -> FAIL", r["verdict"] == "FAIL" and r["pages"] == 0)
    check("--image-hash must be 64 hex digits", verdict(lambda: {"verdict": W.image_hash_of(None, "2bb236c4")}) == "REFUSED")

    print("build-id: a log from the pinned canbench's TRCWriter (python-can messages)")
    import can
    from canbench.trcwriter import TRCWriter
    cw = p("canbench.trc")
    w = TRCWriter(cw)
    t0 = 1765000000.0
    for k in range(60):
        for fid in (0x051, 0x592, 0x639):
            w.on_message_received(can.Message(timestamp=t0 + k * 0.01, arbitration_id=fid, data=bytes(8),
                                              is_extended_id=False, channel=0))
        if k % 24 == 0:
            w.on_message_received(can.Message(timestamp=t0 + k * 0.01 + 0.001, arbitration_id=0x7F3,
                                              data=build_payload(IMG[:8]), is_extended_id=False, channel=0))
    w.stop()
    rw = W.read_log(cw)
    r = W.build_id_check(rw, IMG)
    check("TRCWriter log: build-id PASS on 3 pages", r["verdict"] == "PASS" and r["pages"] == 3, r["reason"])
    check("TRCWriter log: silent -> FRAMES (0x7F3 is in the set)", verdict(W.silent_check, rw) == "FRAMES")

    print("command line")
    rcode = W.main(["silent", ok_log, "--out", p("o.json")])
    check("silent on a clean log exits 0 and writes --out", rcode == 0 and os.path.exists(p("o.json")))
    check("build-id with no page exits 1", W.main(["build-id", ok_log, "--image-hash", IMG]) == 1)
    check("an unresolved bus exits 2", W.main(["silent", two]) == 2)

    print("the head-unit logger's own logs (Android session, 2026-12-08)")
    logs = os.path.join(os.environ.get("REVERSE_IT_DIR", ""), "..", "..", "CANLogs", "VtruxLogs")
    for name, bus in SAMPLES:
        path = os.path.join(logs, name)
        if not os.path.exists(path):
            print("  skip %s: not on this machine" % name)
            continue
        rs = W.read_log(path)
        r = W.silent_check(rs)
        check("%s: device's bus is bus %d, SILENT" % (name, bus), r["bus"] == bus and r["verdict"] == "SILENT",
              "%s %s" % (r["bus"], r["verdict"]))

    print("\n%d failure(s)" % len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
