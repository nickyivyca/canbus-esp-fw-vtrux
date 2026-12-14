"""Spec 9's bench item "Vehicle-side bus-off" (spec 2, B-7c; user,
2026-12-04), check b-busoff/busoff-veh and its can-fail busoff-veh-canfail,
in the check form the charge-interposer reviewer accepted on 2026-12-07
(design f2c8f277, answers Q1-Q4):

  The WiCAN, on the jammer test image, destroys the board's frames on the
  vehicle segment until the vehicle port goes bus-off. The port then stays
  bus-off and requests no mode switch until the board restarts, and its
  serial output reports the bus-off. After a restart, the board bridges
  again.

A CaseOn(12 V, 0.2 A) check of the bench suite's off run (spec 9, "The
WiCAN during interposer bench runs"): the runner keeps the supply off
between checks, and VTRUX_SUPPLY's plan carries this check's setpoint with
"case_on". The X2 runs the bridge image (the group's), with serial output.
The WiCAN side is the pinned shared checkout's, imported unchanged:
wican_test_images/jammer/bench/wican_jammer_bench.py (Bench: the lock,
canmain and case_on preflight, the supply, flash_row.py's load, the
console; banner, banner_problems, first, row_of) and through it
x2_test_images/slcan_spi/bench/witness.py (on_wire). Only the pinned row
of the board's jammer variant is loaded (below), never a dev row (the
reviewer, 2026-12-07): its manifest row must say pinnable and the pin's
tag.

The bench: the Kvaser on the vehicle segment, link up at 500 kbit/s and
ACKing (kvaser_link), is the witness; canchg (the Innomaker, libusb) sends
the charger stream on the charger segment and its echoes are read (an echo
is a frame the board's charger port acknowledged); the PCAN and canmain
are not opened. The only node that sends data frames on the vehicle
segment is the board: the WiCAN's TWAI is never started.

Steps (times on the host's epoch clock; the board's serial stamps are
taken onto it by the stamped copy's "# wall=" line):
  1. setup: the WiCAN Bench's preflight; the supply reads off; the board's
     serial port opened and the board reset (a known start), BOOT_S; the
     Kvaser link up and its reader; canchg; the output on, the WiCAN on
     USB; the bootloader check (below); the pinned row loaded, its banner
     read: elf= the row's, the jammer's project, twai=never_started,
     transceiver=normal.
  2. premise, PREMISE_S: the charger stream (STREAM_ID, source address
     0xC0, so the vehicle port goes to normal mode, spec 2.3) at
     STREAM_RATE, a counter in its data. VOID unless every stream frame
     sent from LEAD_S after the start is seen on the vehicle segment, less
     at most SWITCH_LOSS_MAX (the listen-only -> normal switch, spec 12
     "2.3"), at least one 0x7F4 is seen, and a diag line has bridge_ok set.
  3. the jam: TRAIN 20 200 3000 (the gen-inhibit tester's bus-off train,
     x2_jam_cases case A); the stream goes on; DONE TRAIN awaited. With
     --control (the can-fail) no train: the same time passes.
  4. the window, from DONE + BLIND_S (the Kvaser can be blind up to 1.5 s
     after a dense train, x2_jammer README) to the restart: the stream ON1_S,
     off GAP_S (> 2 s: a switch to listen-only would be due, spec 2.3), on
     again ON2_S (a switch to normal would be due). The closing pulse
     (PULSES 20 1 10) at CLOSING_AT_S into the gap, where nothing else is
     sent: the witness must count it exactly once, so it heard in the
     window.
  5. the restart: the X2's EN reset over its USB (esptool's HardReset, the
     reviewer's Q3: a hardware reset is a restart), the stream on for
     AFTER_S.
  6. teardown, touching only what setup reached: the stream stopped, STOP
     if a train may run, the console closed, the output off and read back,
     the WiCAN off USB, the Kvaser reader and canchg closed, the serial
     port closed. The Kvaser link is left up and the release says so.

Judges (judge(), pure):
  premise    as step 2; the train seen (an error frame on the wire between
             its send and DONE + 0.5 s); the bus-off shown (the LOSS line's
             veh off= rose between the train and the restart); the board
             ran through the window (diag lines at most DIAG_GAP_MAX_S
             apart, no reset or boot line, canchg's sends acknowledged:
             echoes at least ACKED_MIN of the frames sent in each stream
             part); the stream really stopped in the gap; the closing pulse
             counted once. Any of these not met: VOID (exit 3).
  J1         no data frame on the vehicle segment in the window: the port
             stays bus-off through a would-be switch each way. A frame:
             FAIL, with its id.
  J2         every diag line in the window has bridge_ok (flags bit 6)
             clear (the reviewer's Q1 (a): B-7c's status-frame flag, which
             8.3's diag line carries).
  J4         from LEAD_S after the board's first diag line after the reset,
             every stream frame sent reaches the vehicle segment, less at
             most SWITCH_LOSS_MAX (the reviewer's Q2 (a)). VOID if no diag
             line came, or the reset is not shown (no rst: line or USB
             re-enumeration between the reset and that line).
  J5         MODE's switches= unchanged over the window (the bench status
             block's completed mode switches; the charge-interposer
             reviewer, 2026-12-08). A rise: FAIL, with it. No MODE line in
             the window: VOID.
  MEASURED   diag txf= before the train and before the restart (the
             implementor's note of 2026-12-05: whether the S3 counts the
             frame a bus-off clears); MODE's refused= rise over the window
             (the refused mode switch calls, recorded, not judged; until
             2026-12-08 switches= was recorded beside it); LOSS veh
             off= rise; error frames from the train's send to the window;
             the board's last frame on the vehicle segment after the
             train's first error frame.

The bootloader check (shared/boards SPEC B11, user 2026-12-12; the
charge-interposer reviewer, 2026-12-13). The WiCAN is off at the run's
start, so the runner's own check (Engine.start_boot_check) does not reach
it. This check calls the pinned core's flash.boot_check("wican", ...)
after the output on and the WiCAN on USB, before the load and any other
use of the WiCAN. Its params (boot_params): the board, --wican-board (the
suite's wican_board setting); the chip, that board's type with the WiCAN
settings' MAC; the device, the WiCAN settings' USB IDs. It gets only
esptool's argv and baud from those settings, so the X2's device, port and
chip never reach it. The check reads 0x0 over the length of the board's
bootloader.bin and compares the bytes; on a mismatch it records it, writes
the board's bootloader and reads it back. Its result is the result.json's
detail "boot_check", and its line is in the record. If it is not ok (0x0
not read, or still not the board's bootloader after the write), the check
stops before the load: VOID. The load (flash_row.py) then writes the
board's bootloader at 0x0 again (I5, B10).

The row is the jammer variant of the board --wican-board names
(jammer_variant: the variant the pinned Bench's BOARD gives that board,
with both stops): jammer on the OBD (wican_v3), pro_jammer on the Pro
(wican_pro) (the charge-interposer reviewer's batch of 2026-12-13 (3)).
A row of another variant, or a board with no such variant, is refused
before anything is touched. The banner check reads that variant's
project.

--control, the bench can-fail (busoff-veh-canfail): the same steps with no
train. J1 must FAIL (the witness hears the board's bridged frames in the
window): exit 0 "PASS can-fail shown"; J1 passing there exits 1.

    python3.13 -B bench_busoff_veh.py --self-test
    python3.13 -B bench_busoff_veh.py --can-fail
    python3.13 -B bench_busoff_veh.py run --port P --shared DIR --pin-tag TAG
        --jammer-build ROW --wican-settings FILE --wican-board BOARD
        --role ROLE --out DIR [--control]

On Linux only in bench.slice; the bench lock is the caller's (the Bench
preflight reads it). Writes DIR/record.txt, DIR/serial.txt(.stamped),
DIR/result.json (the WiCAN's banner, for the release) and the WiCAN
Bench's esptool and flash logs in DIR/wican/. Exit 0 PASS, 1 FAIL, 3 VOID,
2 refused.

Charge-interposer tester, 2026-12-07.
"""

import argparse
import json
import os
import re
import sys
import threading
import time
import types

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

STREAM_ID = 0x0CFF01C0     # source 0xC0: the vehicle port goes normal (bench_loop_pass)
STATUS_ID = 0x7F4
STREAM_RATE = 100.0
BOOT_S = 8.0
PREMISE_S = 5.0
LEAD_S = 1.0               # stream frames judged from this long after a start
ARRIVE_S = 0.5             # a frame sent before a window's end may arrive this late
TRAIN_W_US, TRAIN_P_US, TRAIN_MS = 20, 200, 3000
DONE_GRACE_S = 3.0
BLIND_S = 2.0
ON1_S, GAP_S, ON2_S = 10.0, 3.0, 10.0
CLOSING = "PULSES 20 1 10"
CLOSING_AT_S = 2.5         # into the gap: past spec 2.3's 2 s, nothing else sent
CLOSING_LEAD_S = 0.05      # its count window opens this long before its send
CLOSING_S = 0.4            # and closes this long after
AFTER_S = 10.0
SWITCH_LOSS_MAX = 1        # spec 12 "2.3": a switch may lose 1 frame
DIAG_GAP_MAX_S = 2.5       # the diag line is at 1 Hz (8.3)
ACKED_MIN = 0.9            # canchg echoes per frame sent, each stream part
BRIDGE_OK = 0x40           # 0x7F4 B4 bit 6, the diag line's flags=
USB_WAIT_S = 10.0
# the chip type esptool's chip_id prints, per WiCAN board (shared/boards
# board.json targets esp32c3 and esp32s3)
WICAN_CHIP = {"wican_v3": "ESP32-C3", "wican_pro": "ESP32-S3"}

DIAG_RE = re.compile(r"\bdiag st=\S+ .*?\bflags=0x([0-9a-fA-F]{2})\b.*?\btxf=(\d+)\b"
                     r".*?\bbuild=([0-9a-f]{8})\b")
LOSS_RE = re.compile(r"LOSS veh\(.*?\boff=(\d+).*?\) chg\(.*?\boff=(\d+)")
MODE_RE = re.compile(r"MODE veh=(\S+) core wants (\S+) \| switches=(\d+) refused=(\d+)")
RST_RE = re.compile(r"\brst:0x[0-9a-f]+")
WALL_RE = re.compile(r"^# wall=([0-9.]+)$")
MARK_RE = re.compile(r"^# (SERIAL LOST|SERIAL BACK|RESET SENT|START RESET SENT)")


# ---- pure ---------------------------------------------------------------------
def serial_epoch(stamped):
    """SerialTap's stamped rows [(perf, text)] -> [(epoch, text)], by the
    copy's "# wall=" line (perf and wall read together at its start)."""
    for h, s in stamped:
        m = WALL_RE.match(s)
        if m:
            off = float(m.group(1)) - h
            return [(h + off, s) for h, s in stamped]
    raise ValueError("the stamped serial copy has no '# wall=' line")


def parse_serial(rows):
    """[(t, text)] -> dict of lists: diag (t, flags, txf, build), loss (t,
    veh_off, chg_off), mode (t, veh, wants, switches, refused), rst (t,
    text), marks (t, mark)."""
    out = {k: [] for k in ("diag", "loss", "mode", "rst", "marks")}
    for t, s in rows:
        m = MARK_RE.match(s)
        if m:
            out["marks"].append((t, m.group(1)))
            continue
        m = DIAG_RE.search(s)
        if m:
            out["diag"].append((t, int(m.group(1), 16), int(m.group(2)), m.group(3)))
        m = LOSS_RE.search(s)
        if m:
            out["loss"].append((t, int(m.group(1)), int(m.group(2))))
        m = MODE_RE.search(s)
        if m:
            out["mode"].append((t, m.group(1), m.group(2), int(m.group(3)), int(m.group(4))))
        if RST_RE.search(s):
            out["rst"].append((t, s.strip()))
    return out


def growth(rows, idx, w0, w1, base=None):
    """The rise of a cumulative counter (column idx of rows (t, ...)) over
    [w0, w1]: the last value in the window minus the last before it (or,
    with no row before it, base, or the first in it when base is None); a
    drop (a boot) counts from the drop. None with no row in the window."""
    before = [r for r in rows if r[0] < w0]
    inside = [r for r in rows if w0 <= r[0] <= w1]
    if not inside:
        return None
    cur = before[-1][idx] if before else (inside[0][idx] if base is None else base)
    tot = 0
    for r in inside:
        v = r[idx]
        tot += v - cur if v >= cur else v
        cur = v
    return tot


def counter_of(data):
    """A stream frame's counter: its first four data bytes, big-endian."""
    return int.from_bytes(bytes(data[:4]), "big") if len(data) >= 4 else None


def missing(sent, vframes, t0, t1, arrive_by):
    """The stream frames sent in [t0, t1] -> (how many, [the counters of
    those not seen on the vehicle segment by arrive_by])."""
    want = [n for n, t in sent if t0 <= t <= t1]
    got = set(counter_of(d) for t, i, d in vframes if i == STREAM_ID and t <= arrive_by)
    return len(want), [n for n in want if n not in got]


def frames_in(vframes, t0, t1, ident=None):
    return [(t, i) for t, i, _ in vframes if t0 <= t <= t1 and (ident is None or i == ident)]


def count_in(times, t0, t1):
    return sum(1 for t in times if t0 <= t <= t1)


def diag_gaps(diag, w0, w1):
    """The longest stretch of [w0, w1] with no diag line."""
    ts = [w0] + [r[0] for r in diag if w0 <= r[0] <= w1] + [w1]
    return max(b - a for a, b in zip(ts, ts[1:]))


def judge(d, control=False):
    """A run's record d -> (verdict, lines). d: sent [(counter, t)], vframes
    [(t, id, data)], verrs [t] (on-wire error frames), echoes [t], serial
    [(t, text)], m {p0, p1, tr, done, w0, g0, g1, c0, w1, a1} (tr None
    with control). Verdict PASS, FAIL or VOID; with control, PASS means
    the can-fail is shown (J1 FAILs)."""
    m = d["m"]
    P = parse_serial(d["serial"])
    sent, vf, ve, ech = d["sent"], d["vframes"], d["verrs"], d["echoes"]
    void, fail, ok, meas = [], [], [], []

    # premise: the board bridges and reports bridge_ok before the jam
    n, miss = missing(sent, vf, m["p0"] + LEAD_S, m["p1"], m["p1"] + ARRIVE_S)
    if n == 0:
        void.append("premise: no stream frame sent in the premise window")
    elif len(miss) > SWITCH_LOSS_MAX:
        void.append("premise: %d of %d stream frames not bridged (more than %d): "
                    "bridging not shown before the jam" % (len(miss), n, SWITCH_LOSS_MAX))
    if not frames_in(vf, m["p0"], m["p1"], STATUS_ID):
        void.append("premise: no 0x7F4 on the vehicle segment before the jam")
    if not [r for r in P["diag"] if m["p0"] <= r[0] <= m["p1"] and r[1] & BRIDGE_OK]:
        void.append("premise: no diag line with bridge_ok set before the jam")

    # the jam and the bus-off it must cause
    if not control:
        if count_in(ve, m["tr"], m["done"] + 0.5) == 0:
            void.append("the train not seen: no error frame on the wire from its send "
                        "to DONE + 0.5 s")
        # base 0: the board prints its LOSS line only once a loss or a
        # bus-off counts (firmware README), and it was reset at the start
        g = growth(P["loss"], 1, m["tr"], m["w1"], base=0)
        if not g:
            void.append("no bus-off shown: the LOSS line's veh off= did not rise from the "
                        "train to the restart (%s)" % ("no LOSS line" if g is None else "+0"))
        else:
            meas.append("LOSS veh off= +%d from the train to the restart" % g)

    # the board ran through the window
    w0, w1 = m["w0"], m["w1"]
    gap = diag_gaps(P["diag"], w0, w1)
    if gap > DIAG_GAP_MAX_S:
        void.append("the board's diag lines stopped for %.1f s in the window (bound %.1f)"
                    % (gap, DIAG_GAP_MAX_S))
    boots = [t for t, _ in P["rst"] if w0 <= t < w1] + \
        [t for t, k in P["marks"] if w0 <= t < w1 and k != "SERIAL BACK"]
    if boots:
        void.append("the board reset or re-enumerated in the window (at +%.1f s)"
                    % (boots[0] - w0))
    for name, a, b in (("first", w0, m["g0"]), ("second", m["g1"], w1)):
        ns = count_in([t for _, t in sent], a, b)
        ne = count_in(ech, a, b)
        if ns == 0 or ne < ACKED_MIN * ns:
            void.append("the charger stream's %s part not acknowledged: %d echoes for %d "
                        "frames sent" % (name, ne, ns))
    if count_in([t for _, t in sent], m["g0"] + 0.05, m["g1"] - 0.05):
        void.append("the stream did not stop in the gap")
    nc = count_in(ve, m["c0"] - CLOSING_LEAD_S, m["c0"] + CLOSING_S)
    if nc != 1:
        void.append("the closing pulse counted %d times, not once: the witness not shown "
                    "hearing in the window" % nc)

    # J1: the port stays bus-off
    f = frames_in(vf, w0, w1)
    if f:
        ids = sorted(set("0x%X" % i for _, i in f))
        fail.append("J1 (B-7c, stays bus-off): %d data frame(s) on the vehicle segment in "
                    "the window, ids %s, the first at +%.3f s" % (len(f), ", ".join(ids[:8]),
                                                                  f[0][0] - w0))
    else:
        ok.append("J1 (B-7c, stays bus-off): no data frame on the vehicle segment in %.1f s, "
                  "through a would-be switch to listen-only and back" % (w1 - w0))

    # J2: the serial output reports it
    dl = [r for r in P["diag"] if w0 <= r[0] <= w1]
    lit = [r for r in dl if r[1] & BRIDGE_OK]
    if not dl:
        void.append("J2: no diag line in the window")
    elif lit:
        fail.append("J2 (8.2, 8.3): %d of %d diag lines in the window have bridge_ok set, "
                    "the first at +%.1f s (flags=0x%02x)" % (len(lit), len(dl), lit[0][0] - w0,
                                                             lit[0][1]))
    else:
        ok.append("J2 (8.2, 8.3): all %d diag lines in the window have bridge_ok clear" % len(dl))

    # J4: after the restart the board bridges again
    after = [r for r in P["diag"] if w1 < r[0] <= m["a1"]]
    if not after:
        void.append("J4: no diag line after the restart")
    else:
        td = after[0][0]
        shown = [t for t, _ in P["rst"] if w1 <= t <= td] + \
            [t for t, k in P["marks"] if w1 <= t <= td and k == "SERIAL LOST"]
        if not shown:
            void.append("J4: the restart not shown (no rst: line and no re-enumeration "
                        "between the reset and the first diag line)")
        n, miss = missing(sent, vf, td + LEAD_S, m["a1"] - ARRIVE_S, m["a1"])
        if n == 0:
            void.append("J4: no stream frame sent after the restart")
        elif len(miss) > SWITCH_LOSS_MAX:
            fail.append("J4 (B-7c, bridges again): %d of %d stream frames sent from %.1f s "
                        "after the first diag line not on the vehicle segment (counters %s)"
                        % (len(miss), n, LEAD_S, miss[:8]))
        else:
            ok.append("J4 (B-7c, bridges again): %d of %d stream frames bridged after the "
                      "restart (%d lost, at most %d)" % (n - len(miss), n, len(miss),
                                                         SWITCH_LOSS_MAX))

    # J5: no mode switch while bus-off (the charge-interposer reviewer,
    # 2026-12-08): the bench status block's MODE switches= unchanged over
    # the window; its refused= is recorded below, not judged
    sw = growth(P["mode"], 3, w0, w1)
    if sw is None:
        void.append("J5: no MODE line in the window")
    elif sw:
        fail.append("J5 (no mode switch while bus-off): MODE switches= +%d over the "
                    "window" % sw)
    else:
        ok.append("J5 (no mode switch while bus-off): MODE switches= +0 over the "
                  "%.1f s window" % (w1 - w0))

    # measured, not judged
    t_jam = m["tr"] if not control else m["p1"]
    pre = [r for r in P["diag"] if r[0] <= t_jam]
    end = [r for r in P["diag"] if r[0] <= w1]
    meas.append("diag txf= %s before the train, %s before the restart" % (
        pre[-1][2] if pre else "-", end[-1][2] if end else "-"))
    meas.append("MODE refused= +%s over the window (recorded, not judged)"
                % growth(P["mode"], 4, w0, w1))
    if not control:
        errs = [t for t in ve if m["tr"] <= t <= w0]
        last = frames_in(vf, errs[0], w0) if errs else []
        meas.append("%d error frames from the train's send to the window; the board's last "
                    "frame %s" % (len(errs), "%.4f s after the train's first error frame"
                                  % (last[-1][0] - errs[0]) if last else
                                  "before the train's first error frame"))

    lines = ["MEASURED %s" % x for x in meas]
    if void:
        return "VOID", lines + ["VOID  %s" % x for x in void] + \
            ["not judged: %s" % x for x in fail + ok]
    if control:
        j1 = [x for x in fail if x.startswith("J1")]
        rest = ["(control) %s" % x for x in fail + ok if not x.startswith("J1")]
        if j1:
            return "PASS", lines + rest + ["PASS  can-fail shown: with no train %s" % j1[0]]
        return "FAIL", lines + rest + ["FAIL  can-fail NOT shown: with no train J1 passed"]
    return ("FAIL" if fail else "PASS"), lines + ["PASS  %s" % x for x in ok] + \
        ["FAIL  %s" % x for x in fail]


# ---- the bench ----------------------------------------------------------------
class Refused(Exception):
    """Nothing was touched, or the check cannot be judged at all."""


class VehReader(threading.Thread):
    """The Kvaser's frames [(host t, id, data)] and on-wire error frames
    [host t]; any other error frame counted apart."""

    def __init__(self, bus, on_wire):
        super().__init__(daemon=True)
        self.bus, self.on_wire = bus, on_wire
        self.frames, self.errors, self.other = [], [], 0
        self.failed, self.alive_at_finish = None, None
        self.stop_ev = threading.Event()
        self.start()

    def run(self):
        try:
            while not self.stop_ev.is_set():
                msg = self.bus.recv(0.05)
                if msg is None:
                    continue
                h = time.time()
                if msg.is_error_frame:
                    if self.on_wire(msg.arbitration_id):
                        self.errors.append(h)
                    else:
                        self.other += 1
                else:
                    self.frames.append((h, msg.arbitration_id, bytes(msg.data)))
        except Exception as e:                              # noqa: BLE001
            self.failed = "%s: %s" % (type(e).__name__, e)

    def finish(self):
        self.alive_at_finish = self.is_alive()
        self.stop_ev.set()
        self.join(2.0)
        try:
            self.bus.shutdown()
        except Exception:                                   # noqa: BLE001
            pass


class ChgStream(object):
    """STREAM_ID at STREAM_RATE on canchg, a counter in the data; each
    accepted send (counter, host t); pause() and resume(); and a reader
    of the echoes (frames of STREAM_ID back: the board's charger port
    acknowledged them)."""

    def __init__(self, bus):
        self.bus, self.sent, self.failed, self.echoes, self.other = bus, [], 0, [], 0
        self.go, self.stop_ev = threading.Event(), threading.Event()
        self.tx = threading.Thread(target=self._send, daemon=True)
        self.rx = threading.Thread(target=self._read, daemon=True)
        self.rx.start()
        self.tx.start()

    def _send(self):
        import can
        n, nxt = 0, time.perf_counter()
        while not self.stop_ev.is_set():
            if not self.go.is_set():
                self.go.wait(0.05)
                nxt = time.perf_counter()
                continue
            msg = can.Message(arbitration_id=STREAM_ID, is_extended_id=True,
                              data=bytearray(n.to_bytes(4, "big") + b"\0\0\0\0"))
            t = time.time()
            try:
                self.bus.send(msg, timeout=0.05)
                self.sent.append((n, t))
            except Exception:                               # noqa: BLE001
                self.failed += 1
            n = (n + 1) & 0xFFFFFFFF
            nxt += 1.0 / STREAM_RATE
            self.stop_ev.wait(max(0.0, nxt - time.perf_counter()))

    def _read(self):
        while not self.stop_ev.is_set():
            try:
                msg = self.bus.recv(timeout=0.05)
            except Exception:                               # noqa: BLE001
                time.sleep(0.01)
                continue
            if msg is None or msg.is_error_frame:
                continue
            if msg.arbitration_id == STREAM_ID:
                self.echoes.append(time.time())
            else:
                self.other += 1

    def resume(self):
        self.go.set()
        return time.time()

    def pause(self):
        self.go.clear()
        return time.time()

    def stop(self):
        self.go.clear()
        self.stop_ev.set()
        self.tx.join(2.0)
        self.rx.join(2.0)
        try:
            self.bus.shutdown()
        except Exception:                                   # noqa: BLE001
            pass


def load_jammer_bench(shared):
    """The pinned checkout's wican_jammer_bench, by path, unchanged."""
    folder = os.path.join(shared, "wican_test_images", "jammer", "bench")
    if not os.path.isfile(os.path.join(folder, "wican_jammer_bench.py")):
        raise Refused("no wican_jammer_bench.py under %s" % folder)
    sys.path.insert(0, folder)
    import wican_jammer_bench
    return wican_jammer_bench


def check_row(row, tag, variant, wjb):
    """The manifest row of the build to load -> [problems]: only the pinned
    row of the board's jammer variant (jammer_variant), with that variant's
    project name (the pinned Bench's PROJECT), of the pin's tag (the
    reviewer, 2026-12-07)."""
    p = []
    if row.get("variant") != variant:
        p.append("variant %s, not %s" % (row.get("variant"), variant))
    project = wjb.PROJECT[variant]
    if row.get("project_name") != project:
        p.append("project %s, not %s" % (row.get("project_name"), project))
    if row.get("pinnable") is not True:
        p.append("not pinnable (a dev row)")
    if row.get("shared_tag") != tag:
        p.append("shared_tag %s, not the pin's %s" % (row.get("shared_tag"), tag))
    return p


def jammer_variant(board, wjb):
    """The jammer variant of the WiCAN the bench carries: the one variant
    that the pinned Bench's BOARD gives to `board` and whose STOPS are both
    stops ("a+b"): jammer on the OBD, pro_jammer on the Pro (the
    charge-interposer reviewer's batch of 2026-12-13 (3)). Refused when
    there is none, or more than one."""
    vs = sorted(v for v, b in wjb.BOARD.items()
                if b == board and wjb.STOPS.get(v) == "a+b")
    if len(vs) != 1:
        raise Refused("the bench carries %s, and the pinned jammer has %s for it"
                      % (board, "no jammer variant" if not vs else
                         "more than one jammer variant (%s)" % ", ".join(vs)))
    return vs[0]


def boot_params(board, settings):
    """(params, esptool settings) for the core's boot_check on the WiCAN
    (B11): params {board, chip {type, mac}, device}, the device and MAC at
    the keys the WiCAN Bench and flash_row.py read them (wican.usb_device
    or wican_esptool_device; wican.base_mac or wican_mac); the settings
    only {"esptool": {argv, baud}}, so nothing of the X2's (its device,
    port or chip) reaches the check. Refused when one is missing."""
    if board not in WICAN_CHIP:
        raise Refused("the WiCAN board %r is not one of %s"
                      % (board, ", ".join(sorted(WICAN_CHIP))))
    w = settings.get("wican") or {}
    dev = w.get("usb_device") or settings.get("wican_esptool_device")
    mac = w.get("base_mac") or settings.get("wican_mac")
    et = settings.get("esptool") or {}
    for what, v in (("the WiCAN's USB IDs (wican_esptool_device)", dev),
                    ("the WiCAN's MAC (wican_mac)", mac),
                    ("esptool.argv", et.get("argv"))):
        if not v:
            raise Refused("the bootloader check needs %s in the WiCAN settings" % what)
    params = {"board": board, "chip": {"type": WICAN_CHIP[board], "mac": mac},
              "device": dict(dev)}
    return params, {"esptool": {k: et[k] for k in ("argv", "baud") if k in et}}


class Hw(object):
    """Everything run() does to the hardware. The self-test replaces it."""

    def __init__(self, a, wjb, out):
        self.a, self.wjb = a, wjb
        with open(a.wican_settings, encoding="utf-8") as f:
            settings = json.load(f)
        # board: the pinned Bench reads it (its console and esptool's --chip)
        ns = types.SimpleNamespace(role=a.role, out=os.path.join(out, "wican"),
                                   build=a.jammer_build, settings=a.wican_settings, dev=False,
                                   board=a.wican_board)
        os.makedirs(ns.out, exist_ok=True)
        self.wican = wjb.Bench(ns, settings)
        self.settings = settings
        self.out = out

    def boot_check(self):
        """The core's flash.boot_check on the WiCAN (B11), from the pinned
        checkout (--shared), its files in out/wican/bootcheck/."""
        from vtrux_bench.run import flash
        shared = os.path.realpath(self.a.shared)
        if not os.path.realpath(flash.__file__).startswith(shared + os.sep):
            raise Refused("vtrux_bench.run.flash is %s, not the pinned checkout's (%s)"
                          % (flash.__file__, shared))
        params, st = boot_params(self.a.wican_board, self.settings)
        d = os.path.join(self.out, "wican", "bootcheck")
        os.makedirs(d, exist_ok=True)
        return flash.boot_check("wican", params, st, d)

    def open_tap(self):
        import run_scenario as R
        tap = R.SerialTap(self.a.port, 115200, os.path.join(self.out, "serial.txt"))
        tap.start()
        return tap

    def open_kvaser(self):
        import kvaser_link
        note = kvaser_link.set_link(True)
        return note, VehReader(kvaser_link.open_bus(receive_own_messages=False),
                               self.wjb.witness.on_wire)

    def open_chg(self):
        import bench_mcp_reset as MR
        return ChgStream(MR.open_innomaker(500000)[0])


def shown(wjb, console, since=0):
    """The banner from line `since`, else ID up to wjb.ID_TRIES times."""
    b = console.wait(wjb.banner, wjb.BANNER_WAIT_S, since)
    if b:
        return b, "boot banner"
    for k in range(1, wjb.ID_TRIES + 1):
        n = len(console.lines)
        console.send("ID")
        b = console.wait(wjb.banner, wjb.ID_WAIT_S, n)
        if b:
            return b, "ID reply (ID %d)" % k
    return None, "no banner and no reply to %d ID" % wjb.ID_TRIES


def wait_reset(tap, prev, timeout=5.0):
    end = time.perf_counter() + timeout
    while tap.reset_host_t == prev and time.perf_counter() < end:
        time.sleep(0.01)
    return tap.reset_host_t if tap.reset_host_t != prev else None


def run(hw, control, variant, elf, note, sleep=time.sleep):
    """The steps on hw, loading the row of `variant` (jammer_variant) whose
    ELF is `elf`. -> (record d for judge(), detail for result.json,
    problems that make the run VOID however it is judged)."""
    wjb, wican = hw.wjb, hw.wican
    reached, prob, det, m = set(), [], {}, {}
    tap = kv = chg = None
    try:
        det["preflight"] = wican.preflight()
        det["supply_entry"] = wican.read_supply()
        if det["supply_entry"].get("on"):
            raise Refused("the supply is on at the check's entry")
        tap = hw.open_tap()
        reached.add("tap")
        sleep(3.0)
        prev = tap.reset_host_t
        tap.reset_board()                              # a known start: a fresh boot
        if wait_reset(tap, prev) is None:
            raise Refused("the board's start reset was not sent")
        sleep(BOOT_S)
        kn, kv = hw.open_kvaser()
        reached.add("kvaser")
        note("kvaser: %s" % kn)
        chg = hw.open_chg()
        reached.add("chg")
        wican.power_on()
        reached.add("power")
        if not wican.wait_usb("wican", True, USB_WAIT_S):
            raise Refused("the WiCAN did not come on USB within %g s of the output on"
                          % USB_WAIT_S)
        # B11: 0x0 checked before the WiCAN is first used (its load)
        bc = hw.boot_check()
        det["boot_check"] = bc
        note("WiCAN bootloader check (B11): %s%s" % (
            "ok" if bc.get("ok") else "FAILED", ": %s" % bc.get("detail")))
        if not bc.get("ok"):
            raise Refused("the WiCAN's bootloader check (shared/boards B11) failed: %s"
                          % bc.get("detail"))
        rc, line = wican.flash(variant)
        det["flash"] = {"rc": rc, "line": line}
        if rc != 0:
            raise Refused("flash_row.py exit %s" % rc)
        wican.wait_usb("wican", True, USB_WAIT_S)
        console = wican.open_console()
        reached.add("console")
        ban, how = shown(wjb, console)
        det["identity"] = {"banner": ban, "how": how}
        bp = wjb.banner_problems(ban, variant, elf)
        if bp:
            raise Refused("the WiCAN's identity: %s" % "; ".join(bp))
        note("WiCAN: %s elf=%s (%s)" % (ban.get("project"), ban.get("elf"), how))

        m["p0"] = chg.resume()
        sleep(PREMISE_S)
        m["p1"] = time.time()
        sleep(ARRIVE_S)
        if control:
            m["tr"] = None
            sleep(TRAIN_MS / 1000.0)
            m["done"] = time.time()
        else:
            n = len(console.lines)
            m["tr"] = console.send("TRAIN %d %d %d" % (TRAIN_W_US, TRAIN_P_US, TRAIN_MS))
            reached.add("train")
            done = console.wait(lambda ls: wjb.first(ls, "DONE", "TRAIN"),
                                TRAIN_MS / 1000.0 + DONE_GRACE_S, n)
            if not done:
                console.send("STOP")
                prob.append("no DONE TRAIN within %g s of the deadline: STOP sent"
                            % DONE_GRACE_S)
                m["done"] = time.time()
            else:
                m["done"] = done[0]
                det["done"] = done[1]
                reached.discard("train")
        sleep(max(0.0, m["done"] + BLIND_S - time.time()))
        m["w0"] = time.time()
        sleep(ON1_S)
        m["g0"] = chg.pause()
        sleep(CLOSING_AT_S)
        n = len(console.lines)
        m["c0"] = console.send(CLOSING)
        det["closing_done"] = bool(console.wait(lambda ls: wjb.first(ls, "DONE", "PULSES"),
                                                1.0, n))
        sleep(max(0.0, m["g0"] + GAP_S - time.time()))
        m["g1"] = chg.resume()
        sleep(ON2_S)
        prev = tap.reset_host_t
        tap.reset_board()
        got = wait_reset(tap, prev)
        if got is None:
            prob.append("the restart's reset was not sent")
            m["w1"] = time.time()
        else:
            import kvaser_link
            m["w1"] = kvaser_link.epoch_of(got)
        sleep(AFTER_S)
        m["a1"] = time.time()
    finally:
        det["teardown"] = teardown(hw, reached, tap, kv, chg)
    rec = {"m": m, "sent": list(chg.sent), "echoes": list(chg.echoes),
           "vframes": list(kv.frames), "verrs": list(kv.errors)}
    det["kvaser"] = {"frames": len(kv.frames), "errors": len(kv.errors), "other": kv.other,
                     "failed": kv.failed, "alive_at_finish": kv.alive_at_finish}
    det["chg"] = {"sent": len(chg.sent), "failed": chg.failed, "echoes": len(chg.echoes),
                  "other": chg.other}
    if kv.failed or not kv.alive_at_finish:
        prob.append("the Kvaser reader %s" % (kv.failed or "had ended before finish()"))
    return rec, det, prob


def teardown(hw, reached, tap, kv, chg):
    """Only what setup reached (the reviewer's follow-up, 2026-12-07)."""
    out = {}
    wican = hw.wican
    try:
        if "chg" in reached:
            chg.stop()
        if "console" in reached:
            if "train" in reached:
                wican.console.send("STOP")
            wican.close_console()
        if "power" in reached:
            out["off"] = wican.power_off()
            out["off_usb"] = wican.wait_usb("wican", False, USB_WAIT_S)
    except Exception as e:                                 # noqa: BLE001
        out["error"] = "%s: %s" % (type(e).__name__, e)
    if "kvaser" in reached:
        kv.finish()
        out["kvaser_link"] = "left up (nothing is put back)"
    if "tap" in reached:
        tap.stop()
    out["reached"] = sorted(reached)
    return out


def bench(a):
    import bench_boot_reset_fixture as brf
    brf.need_slice("bench.slice")
    reverse_it = os.environ.get("REVERSE_IT_DIR")
    if not reverse_it:
        print("REFUSED: REVERSE_IT_DIR is not set")
        return 2
    rn = brf.Run(a.out)
    rn.note("bench_busoff_veh %s%s" % (time.strftime("%Y-%m-%d %H:%M:%S %z"),
                                       "; --control (the can-fail: no train)"
                                       if a.control else ""))
    result = {"check": "busoff-veh" + ("-canfail" if a.control else ""),
              "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    try:
        wjb = load_jammer_bench(os.path.abspath(a.shared))
        variant = jammer_variant(a.wican_board, wjb)
        row = wjb.row_of(a.jammer_build, reverse_it)
        rp = check_row(row, a.pin_tag, variant, wjb)
        if rp:
            raise Refused("the jammer build %s: %s" % (a.jammer_build, "; ".join(rp)))
        elf = row["app_elf_sha256"]
        rn.note("jammer row %s (%s on %s; %s, %s), elf %s" % (
            row.get("folder"), variant, a.wican_board, row.get("version"),
            row.get("shared_tag"), elf))
        hw = Hw(a, wjb, a.out)
    except (Refused, wjb_fail(), OSError, ValueError, KeyError) as e:
        rn.note("REFUSED: %s" % e)
        rn.note("RESULT: NOT-RUN")
        rn.write()
        return 2
    detail, verdict, lines = {}, "VOID", []
    try:
        rec, detail, prob = run(hw, a.control, variant, elf, rn.note)
        stamped = os.path.join(a.out, "serial.txt.stamped")
        import diag_cadence
        rec["serial"] = serial_epoch(diag_cadence.read_stamped(stamped))
        verdict, lines = judge(rec, a.control)
        if prob:
            lines = ["VOID  %s" % x for x in prob] + lines
            verdict = "VOID"
        with open(os.path.join(a.out, "record.json"), "w", encoding="utf-8") as f:
            json.dump(rec, f, default=lambda o: bytes(o).hex())
    except (Refused, wjb.Fail) as e:
        lines = ["VOID  %s" % e]
    except Exception as e:                                 # noqa: BLE001
        lines = ["VOID  stopped: %s: %s" % (type(e).__name__, e)]
    td = detail.get("teardown") or {}
    if td.get("error") or ("power" in td.get("reached", []) and not td.get("off_usb")):
        lines.append("VOID  the end: output off read back %s, off USB %s%s" % (
            td.get("off"), td.get("off_usb"), (", " + td["error"]) if td.get("error") else ""))
        verdict = "VOID"
    for ln in lines:
        rn.note(ln)
    result.update({"verdict": verdict, "lines": lines, "detail": detail,
                   "ended": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    with open(os.path.join(a.out, "result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, default=str)
    rn.note("RESULT: %s" % verdict)
    rn.write()
    return {"PASS": 0, "FAIL": 1}.get(verdict, 3)


def wjb_fail():
    """The jammer Bench's Fail, once it is loaded; a stand-in before."""
    mod = sys.modules.get("wican_jammer_bench")
    return mod.Fail if mod else Refused


# ---- self-test ----------------------------------------------------------------
def _diag(t, flags, txf=0, build="7f197bfd"):
    return (t, "diag st=1 trip=0 flags=0x%02x ilim=0 vmax=0 chgmax=0 soc=0 evap=0 chg=0 "
               "mod=0 synth=0 ovf=0 txf=%d silent=0 build=%s schema=5" % (flags, txf, build))


def _record(jam=True, recover_at=None, lit_in_window=False, restart_bridges=True,
            premise_ok=True, closing=1, diag_stop=False, acked=True, boot_in_window=False,
            loss=True, reset_shown=True, gap_sends=False, switch_at=None, refused_at=None,
            mode_lines=True):
    """A synthetic record of the steps' timeline (t0 = 1000 s): the board
    bridges, the jam at 1010, bus-off, the window 1015-1038, the restart
    at 1038, bridging again from 1040. MODE's switches= reads 1, and 2
    from switch_at on; refused= 0, and 1 from refused_at on; no MODE line
    at all with mode_lines False."""
    T = 1000.0
    inf = float("inf")
    m = {"p0": T + 2, "p1": T + 7, "tr": T + 7.5 if jam else None, "done": T + 10.5,
         "w0": T + 12.5, "g0": T + 22.5, "c0": T + 25.0, "g1": T + 25.5, "w1": T + 35.5,
         "a1": T + 45.5}
    sent, vf, ech, serial, ve = [], [], [], [], []
    n = 0
    t = m["p0"]
    while t < m["a1"]:
        if not (m["g0"] < t < m["g1"]) or gap_sends:
            sent.append((n, t))
            if acked:
                ech.append(t + 0.001)
            tr = m["tr"] if jam else inf
            on_bus = t < tr if t < m["w1"] else t > m["w1"] + 1.2
            if recover_at is not None and t >= recover_at and t < m["w1"]:
                on_bus = True
            if not premise_ok and t < m["p1"]:
                on_bus = False
            if not restart_bridges and t > m["w1"]:
                on_bus = False
            if on_bus:
                vf.append((t + 0.002, STREAM_ID, n.to_bytes(4, "big") + b"\0" * 4))
            n += 1
        t += 0.01
    for k in range(int(m["p0"]), int(m["a1"])):
        tr = m["tr"] if jam else inf
        busoff = jam and tr < k < m["w1"] and recover_at is None
        if premise_ok or k > m["p1"]:
            if k < m["w1"] or k > m["w1"] + 0.3:
                if not (diag_stop and m["w0"] + 3 < k < m["w0"] + 7):
                    fl = 0x00 if busoff and not lit_in_window else 0x40
                    serial.append(_diag(k + 0.5, fl, txf=3 if k > tr + 1 else 0))
        if k < tr or (k > m["w1"] + 1 and restart_bridges) or \
                (recover_at and recover_at < k < m["w1"]):
            if premise_ok or k > m["p1"]:
                vf.append((k + 0.6, STATUS_ID, b"\0" * 8))
        if k % 5 == 0 and mode_lines:
            serial.append((k + 0.7, "  MODE veh=normal core wants normal | switches=%d "
                                    "refused=%d suppressed=0 | boot=12000us"
                           % (2 if switch_at is not None and k >= switch_at else 1,
                              1 if refused_at is not None and k >= refused_at else 0)))
            if loss and k > tr:
                serial.append((k + 0.71, "  LOSS veh(rx=0 tx=4 err=300 off=1 peak=2) "
                                         "chg(rx=0 tx=0 err=0 off=0 peak=0)"))
    if jam:
        ve += [m["tr"] + 0.01 + i * 0.0002 for i in range(200)]
    ve += [m["c0"] + 0.01 * (i + 1) for i in range(closing)]
    if boot_in_window:
        serial.append((m["w0"] + 4, "ESP-ROM:esp32s3-20210327 rst:0x15 (USB_UART_CHIP_RESET)"))
    if reset_shown:
        serial.append((m["w1"] + 0.2, "# SERIAL LOST"))
        serial.append((m["w1"] + 0.6, "rst:0x15 (USB_UART_CHIP_RESET),boot:0x8"))
    vf.sort()
    serial.sort()
    return {"m": m, "sent": sent, "vframes": vf, "verrs": sorted(ve), "echoes": ech,
            "serial": serial}


def self_test():
    fails = []

    def check(cond, what):
        print("%s  %s" % ("ok  " if cond else "FAIL", what))
        if not cond:
            fails.append(what)

    def has(lines, s):
        return any(s in ln for ln in lines)

    v, ls = judge(_record())
    check(v == "PASS", "a jam, bus-off kept to the restart, bridging after it -> PASS")
    check(has(ls, "PASS  J1") and has(ls, "PASS  J2") and has(ls, "PASS  J4"),
          "...J1, J2 and J4 each PASS")
    check(has(ls, "MEASURED LOSS veh off= +1"), "...the LOSS rise measured")
    check(has(ls, "MEASURED diag txf= 0 before the train, 3 before the restart"),
          "...txf= before and after recorded")
    check(has(ls, "PASS  J5") and has(ls, "MODE switches= +0 over the"),
          "...J5 PASS: MODE's switches= unchanged over the window")
    check(has(ls, "MEASURED MODE refused= +0 over the window"), "...MODE's refused= recorded")
    # J5 (the charge-interposer reviewer, 2026-12-08): MODE switches=
    # unchanged over the bus-off window; refused= recorded, not judged
    v, ls = judge(_record(switch_at=1020))
    check(v == "FAIL" and has(ls, "FAIL  J5") and has(ls, "MODE switches= +1"),
          "can-fail: a mode switch in the bus-off window -> J5 FAIL with the count")
    v, ls = judge(_record(switch_at=1040))
    check(v == "PASS" and has(ls, "PASS  J5"),
          "a mode switch after the restart is outside the window -> J5 PASS")
    v, ls = judge(_record(refused_at=1020))
    check(v == "PASS" and has(ls, "MEASURED MODE refused= +1 over the window"),
          "a refused switch in the window is recorded, not judged -> PASS")
    v, ls = judge(_record(mode_lines=False))
    check(v == "VOID" and has(ls, "VOID  J5: no MODE line in the window"),
          "can-fail: no MODE line in the window -> VOID, not a silent J5 pass")

    v, ls = judge(_record(recover_at=1020.0))
    check(v == "FAIL" and has(ls, "FAIL  J1") and has(ls, "0xCFF01C0"),
          "the port back on the bus in the window -> J1 FAIL with the id")
    v, ls = judge(_record(lit_in_window=True))
    check(v == "FAIL" and has(ls, "FAIL  J2"), "bridge_ok set on a window diag line -> J2 FAIL")
    v, ls = judge(_record(restart_bridges=False))
    check(v == "FAIL" and has(ls, "FAIL  J4"), "no bridging after the restart -> J4 FAIL")
    v, ls = judge(_record(premise_ok=False))
    check(v == "VOID" and has(ls, "VOID  premise"), "not bridging before the jam -> VOID")
    r = _record()
    r["vframes"] = [x for x in r["vframes"]
                    if not (x[1] == STREAM_ID and x[0] < r["m"]["p1"] + ARRIVE_S)]
    v, ls = judge(r)
    check(v == "VOID" and has(ls, "not bridged") and
          not has(ls, "no 0x7F4") and not has(ls, "no diag line with bridge_ok"),
          "the stream alone not bridged before the jam -> VOID")
    v, ls = judge(_record(closing=0))
    check(v == "VOID" and has(ls, "closing pulse counted 0"), "closing pulse unheard -> VOID")
    v, ls = judge(_record(closing=2))
    check(v == "VOID" and has(ls, "closing pulse counted 2"), "closing pulse twice -> VOID")
    v, ls = judge(_record(diag_stop=True))
    check(v == "VOID" and has(ls, "diag lines stopped"), "diag lines stop in window -> VOID")
    v, ls = judge(_record(acked=False))
    check(v == "VOID" and has(ls, "not acknowledged"), "charger stream not ACKed -> VOID")
    v, ls = judge(_record(boot_in_window=True))
    check(v == "VOID" and has(ls, "reset or re-enumerated"), "a boot in the window -> VOID")
    v, ls = judge(_record(loss=False))
    check(v == "VOID" and has(ls, "no bus-off shown"), "no LOSS off= rise -> VOID")
    v, ls = judge(_record(reset_shown=False))
    check(v == "VOID" and has(ls, "restart not shown"), "the restart not shown -> VOID")
    v, ls = judge(_record(gap_sends=True))
    check(v == "VOID" and has(ls, "did not stop in the gap"), "stream on in the gap -> VOID")
    r = _record()
    r["verrs"] = [t for t in r["verrs"] if t > r["m"]["done"] + 0.5]
    v, ls = judge(r)
    check(v == "VOID" and has(ls, "the train not seen"), "no error frame in the train -> VOID")

    v, ls = judge(_record(jam=False), control=True)
    check(v == "PASS" and has(ls, "can-fail shown"), "control: frames in the window -> shown")
    r = _record(jam=False)
    r["vframes"] = [x for x in r["vframes"] if not r["m"]["w0"] <= x[0] <= r["m"]["w1"]]
    v, ls = judge(r, control=True)
    check(v == "FAIL" and has(ls, "can-fail NOT shown"), "control: J1 passing -> not shown")

    # the pinned jammer's tables as wican_jammer_bench.py has them from tag
    # 2026.12.11.3 (the Pro's variants)
    wjb_t = types.SimpleNamespace(
        BOARD={"jammer": "wican_v3", "stop_a_only": "wican_v3", "stop_b_only": "wican_v3",
               "pro_jammer": "wican_pro", "pro_stop_a_only": "wican_pro",
               "pro_stop_b_only": "wican_pro"},
        STOPS={"jammer": "a+b", "stop_a_only": "a_only", "stop_b_only": "b_only",
               "pro_jammer": "a+b", "pro_stop_a_only": "a_only", "pro_stop_b_only": "b_only"},
        PROJECT={"jammer": "P", "stop_a_only": "Q", "pro_jammer": "PP",
                 "pro_stop_a_only": "PQ"})
    check(check_row({"variant": "jammer", "project_name": "P", "pinnable": True,
                     "shared_tag": "t"}, "t", "jammer", wjb_t) == [],
          "row: the pinned row accepted")
    check(len(check_row({"variant": "jammer", "project_name": "P", "pinnable": False,
                         "shared_tag": "t"}, "t", "jammer", wjb_t)) == 1,
          "row: a dev row refused")
    check(len(check_row({"variant": "jammer", "project_name": "P", "pinnable": True,
                         "shared_tag": "u"}, "t", "jammer", wjb_t)) == 1,
          "row: another tag refused")
    check(len(check_row({"variant": "stop_a_only", "project_name": "Q", "pinnable": True,
                         "shared_tag": "t"}, "t", "jammer", wjb_t)) == 2,
          "row: another variant refused")
    check(check_row({"variant": "pro_jammer", "project_name": "PP", "pinnable": True,
                     "shared_tag": "t"}, "t", "pro_jammer", wjb_t) == [],
          "row: the Pro's pinned row accepted for pro_jammer")
    check(len(check_row({"variant": "jammer", "project_name": "P", "pinnable": True,
                         "shared_tag": "t"}, "t", "pro_jammer", wjb_t)) == 2,
          "row: the OBD's row refused for pro_jammer (its variant and project)")
    check(len(check_row({"variant": "pro_jammer", "project_name": "P", "pinnable": True,
                         "shared_tag": "t"}, "t", "pro_jammer", wjb_t)) == 1,
          "row: another project refused for pro_jammer")
    # the board's jammer variant (the reviewer's batch of 2026-12-13 (3))
    check(jammer_variant("wican_v3", wjb_t) == "jammer", "variant: the OBD's is jammer")
    check(jammer_variant("wican_pro", wjb_t) == "pro_jammer",
          "variant: the Pro's is pro_jammer")
    two = types.SimpleNamespace(BOARD=dict(wjb_t.BOARD, extra="wican_pro"),
                                STOPS=dict(wjb_t.STOPS, extra="a+b"))
    for b, t, why in (("x2", wjb_t, "a board with no jammer variant"),
                      ("wican_pro", two, "a board with two jammer variants")):
        try:
            jammer_variant(b, t)
            check(False, "variant: %s refused" % why)
        except Refused:
            check(True, "variant: %s refused" % why)

    rows = serial_epoch([(5.0, "# wall=1005.5"), (6.0, "x")])
    check(rows == [(1005.5, "# wall=1005.5"), (1006.5, "x")], "serial_epoch: the wall offset")
    try:
        serial_epoch([(5.0, "x")])
        check(False, "serial_epoch: no wall line refused")
    except ValueError:
        check(True, "serial_epoch: no wall line refused")
    p = parse_serial([_diag(1.0, 0x40, 7)])
    check(p["diag"] == [(1.0, 0x40, 7, "7f197bfd")], "parse: the diag line's flags, txf, build")
    check(growth([(1, 2), (2, 3), (3, 0), (4, 1)], 1, 1.5, 4) == 2,
          "growth: a drop counts from the drop")

    # B11 (the charge-interposer reviewer, 2026-12-13): boot_params
    ws = {"wican_esptool_device": {"vid": "1", "pid": "2", "serial": "W", "interface": 0},
          "wican_mac": "02:00:00:00:00:0a",
          "esptool": {"argv": ["esptool"], "baud": 921600,
                      "device": {"vid": "1", "pid": "2", "serial": "X2", "interface": 0},
                      "port": "/dev/x2", "chip": {"type": "ESP32-S3", "mac": "x2"}}}
    p, st = boot_params("wican_v3", ws)
    check(p == {"board": "wican_v3", "chip": {"type": "ESP32-C3", "mac": ws["wican_mac"]},
                "device": ws["wican_esptool_device"]},
          "boot_params: the board, its chip with the WiCAN's MAC, the WiCAN's device")
    check(st == {"esptool": {"argv": ["esptool"], "baud": 921600}},
          "boot_params: only esptool's argv and baud; nothing of the X2's")
    check(boot_params("wican_pro", ws)[0]["chip"]["type"] == "ESP32-S3"
          and boot_params("wican_pro", ws)[0]["board"] == "wican_pro",
          "boot_params: the Pro's board and chip")
    w2 = dict(ws, wican={"usb_device": {"serial": "W2"}, "base_mac": "m2"})
    check(boot_params("wican_v3", w2)[0]["device"] == {"serial": "W2"}
          and boot_params("wican_v3", w2)[0]["chip"]["mac"] == "m2",
          "boot_params: wican.usb_device and wican.base_mac first, as the Bench reads them")
    for bad, why in ((("x2", ws), "board x2"),
                     (("wican_v3", dict(ws, wican_esptool_device=None)), "no device"),
                     (("wican_v3", dict(ws, wican_mac=None)), "no MAC"),
                     (("wican_v3", dict(ws, esptool={})), "no esptool argv")):
        try:
            boot_params(*bad)
            check(False, "boot_params: %s refused" % why)
        except Refused:
            check(True, "boot_params: %s refused" % why)

    # B11 in run(): after the WiCAN is on USB, before the load; a failed
    # check stops it before the load, and the teardown turns the output off.
    # With load_rc 0: the load and the banner check of the variant run()
    # was given (the banner check refuses, which ends the stand-in there)
    def _run(bc, load_rc=1, variant="jammer"):
        calls = []

        class _Console(object):
            lines = []

            def wait(self, *x):
                return {"project": "x", "elf": "e" * 64}

            def send(self, s):
                calls.append(("send", s))

        class _Tap(object):
            reset_host_t = 0

            def reset_board(self):
                self.reset_host_t += 1

            def stop(self):
                calls.append("tap-stop")
        kvs = types.SimpleNamespace(finish=lambda: None)
        chs = types.SimpleNamespace(stop=lambda: None)
        wican = types.SimpleNamespace(
            preflight=lambda: {}, read_supply=lambda: {"on": False},
            power_on=lambda: calls.append("on"), console=None,
            wait_usb=lambda *x: calls.append("usb") or True,
            flash=lambda tag: calls.append(("flash", tag)) or (load_rc, None),
            open_console=_Console, close_console=lambda: None,
            power_off=lambda: calls.append("off") or {"on": False})
        wjb = types.SimpleNamespace(
            banner=None, BANNER_WAIT_S=0, ID_TRIES=0, ID_WAIT_S=0,
            banner_problems=lambda ban, v, elf: calls.append(("banner", v)) or ["stand-in"])
        hw = types.SimpleNamespace(
            wjb=wjb, wican=wican, open_tap=_Tap,
            open_kvaser=lambda: ("k", kvs), open_chg=lambda: chs,
            boot_check=lambda: calls.append("boot") or bc)
        try:
            run(hw, False, variant, "e" * 64, lambda s: None, sleep=lambda s: None)
            return calls, None
        except Refused as e:
            return calls, str(e)

    loads = lambda cs: [c for c in cs if isinstance(c, tuple) and c[0] == "flash"]
    calls, err = _run({"ok": True, "detail": "0x0 holds the board's bootloader"})
    check(calls[:4] == ["on", "usb", "boot", ("flash", "jammer")]
          and "flash_row.py exit 1" in (err or ""),
          "run: the bootloader check after the WiCAN is on USB, before the load")
    calls, err = _run({"ok": True, "mismatch": True, "written": True,
                       "detail": "BOOTLOADER MISMATCH ... written, read back"})
    check(loads(calls) and "flash_row.py" in (err or ""),
          "run: a mismatch rewritten and read back goes on to the load")
    calls, err = _run({"ok": False, "detail": "0x0 not read"})
    check(not loads(calls) and "B11" in (err or "") and "0x0 not read" in (err or ""),
          "run: a failed bootloader check stops the check before the load")
    check("off" in calls, "run: after a failed bootloader check the output is turned off")
    calls, err = _run({"ok": True, "detail": "ok"}, load_rc=0, variant="pro_jammer")
    check(("banner", "pro_jammer") in calls and "identity" in (err or ""),
          "run: the banner checked against the variant run() was given (pro_jammer)")
    check(loads(calls) == [("flash", "pro_jammer")],
          "run: the load's log named by the variant run() was given")

    td = []

    class _Hw(object):
        wican = types.SimpleNamespace(console=None,
                                      close_console=lambda: td.append("console"),
                                      power_off=lambda: td.append("off") or {"on": False},
                                      wait_usb=lambda *x: td.append("usb") or True)
    teardown(_Hw(), set(), None, None, None)
    check(td == [], "teardown: nothing reached, nothing touched")
    teardown(_Hw(), {"power"}, None, None, None)
    check(td == ["off", "usb"], "teardown: the power reached, only the output turned off")

    print("self-test: %s" % ("PASS" if not fails else "FAIL (%d)" % len(fails)))
    return 1 if fails else 0


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    ("J1 never fails", "    f = frames_in(vf, w0, w1)\n", "    f = []\n"),
    ("J1 judged only on the stream id", "    f = frames_in(vf, w0, w1)\n",
     "    f = frames_in(vf, w0, w1, STATUS_ID)\n"),
    ("J2 never fails", "    lit = [r for r in dl if r[1] & BRIDGE_OK]\n", "    lit = []\n"),
    ("J2 reads the wrong bit", "BRIDGE_OK = 0x40 ", "BRIDGE_OK = 0x80 "),
    ("J4 allows any loss", "        elif len(miss) > SWITCH_LOSS_MAX:\n            fail.append",
     "        elif False:\n            fail.append"),
    ("premise bridging not checked",
     "    elif len(miss) > SWITCH_LOSS_MAX:\n        void.append(\"premise",
     "    elif False:\n        void.append(\"premise"),
    ("closing count not checked", "    if nc != 1:\n", "    if False:\n"),
    ("diag gap not checked", "    if gap > DIAG_GAP_MAX_S:\n", "    if False:\n"),
    ("echoes not checked", "        if ns == 0 or ne < ACKED_MIN * ns:\n",
     "        if ns == 0:\n"),
    ("a boot in the window not checked", "    if boots:\n", "    if False:\n"),
    ("bus-off not required", "        if not g:\n            void.append",
     "        if g is None and False:\n            void.append"),
    ("the LOSS rise counted from the first line, not from 0",
     "m[\"tr\"], m[\"w1\"], base=0)", "m[\"tr\"], m[\"w1\"])"),
    ("the train's errors not required",
     "        if count_in(ve, m[\"tr\"], m[\"done\"] + 0.5) == 0:\n",
     "        if False:\n"),
    ("the restart's evidence not required", "        if not shown:\n", "        if False:\n"),
    ("the gap not checked", "    if count_in([t for _, t in sent], m[\"g0\"] + 0.05, m[\"g1\"] - 0.05):\n",
     "    if False:\n"),
    ("control: shown without J1", "        if j1:\n            return \"PASS\"",
     "        if True:\n            return \"PASS\""),
    ("a dev row accepted", "    if row.get(\"pinnable\") is not True:\n", "    if False:\n"),
    ("another tag accepted", "    if row.get(\"shared_tag\") != tag:\n", "    if False:\n"),
    ("teardown turns the output off unreached", "        if \"power\" in reached:\n",
     "        if True:\n"),
    ("a VOID premise judged anyway", "    if void:\n        return \"VOID\"",
     "    if False:\n        return \"VOID\""),
    # J5, the charge-interposer reviewer, 2026-12-08
    ("J5 never fails", "    elif sw:\n        fail.append(\"J5", "    elif False:\n        fail.append(\"J5"),
    ("J5 reads refused=, not switches=", "    sw = growth(P[\"mode\"], 3, w0, w1)\n",
     "    sw = growth(P[\"mode\"], 4, w0, w1)\n"),
    ("J5 over the whole record, not the window", "    sw = growth(P[\"mode\"], 3, w0, w1)\n",
     "    sw = growth(P[\"mode\"], 3, 0.0, 1e12)\n"),
    ("J5: no MODE line passes", "    if sw is None:\n        void.append(\"J5",
     "    if False:\n        void.append(\"J5"),
    # B11, the charge-interposer reviewer, 2026-12-13
    ("the bootloader check skipped", "        bc = hw.boot_check()\n",
     "        bc = {\"ok\": True, \"detail\": \"not run\"}\n"),
    ("a failed bootloader check does not stop the check",
     "        if not bc.get(\"ok\"):\n            raise Refused(\"the WiCAN's bootloader",
     "        if False:\n            raise Refused(\"the WiCAN's bootloader"),
    ("the X2's esptool settings reach the bootloader check",
     "    return params, {\"esptool\": {k: et[k] for k in (\"argv\", \"baud\") if k in et}}",
     "    return params, {\"esptool\": dict(et)}"),
    ("the WiCAN's MAC not given to the bootloader check",
     "    params = {\"board\": board, \"chip\": {\"type\": WICAN_CHIP[board], \"mac\": mac},",
     "    params = {\"board\": board, \"chip\": {\"type\": WICAN_CHIP[board]},"),
    ("no device given (the core takes the X2's)",
     "              \"device\": dict(dev)}\n", "              }\n"),
    ("the board fixed to the OBD",
     "    params = {\"board\": board,", "    params = {\"board\": \"wican_v3\","),
    ("a missing setting accepted", "        if not v:\n            raise Refused(\"the bootloader",
     "        if False:\n            raise Refused(\"the bootloader"),
    # the board's jammer variant, the charge-interposer reviewer's batch of
    # 2026-12-13 (3)
    ("the variant fixed to the OBD's jammer", "    return vs[0]\n", "    return \"jammer\"\n"),
    ("the variant's board not matched", "                if b == board and wjb.STOPS",
     "                if True and wjb.STOPS"),
    ("a stop-only variant taken as the jammer",
     "                if b == board and wjb.STOPS.get(v) == \"a+b\")",
     "                if b == board)"),
    ("two jammer variants for a board accepted", "    if len(vs) != 1:\n",
     "    if not vs:\n"),
    ("a row of another variant accepted", "    if row.get(\"variant\") != variant:\n",
     "    if False:\n"),
    ("the row's project checked against the OBD's jammer",
     "    project = wjb.PROJECT[variant]\n", "    project = wjb.PROJECT[\"jammer\"]\n"),
    ("the banner checked against the OBD's jammer",
     "        bp = wjb.banner_problems(ban, variant, elf)\n",
     "        bp = wjb.banner_problems(ban, \"jammer\", elf)\n"),
    ("the load logged as the OBD's jammer", "        rc, line = wican.flash(variant)\n",
     "        rc, line = wican.flash(\"jammer\")\n"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--port", required=True)
    r.add_argument("--shared", required=True, help="the pinned shared/ checkout")
    r.add_argument("--pin-tag", required=True)
    r.add_argument("--jammer-build", required=True)
    r.add_argument("--wican-settings", required=True)
    r.add_argument("--wican-board", required=True, choices=sorted(WICAN_CHIP),
                   help="the suite's wican_board setting")
    r.add_argument("--role", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--control", action="store_true")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if a.cmd == "run":
        return bench(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
