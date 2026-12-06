"""Spec 2.3's restart rule on the board, the vehicle side: before a software
restart the board takes the vehicle-side controller off the vehicle
segment, between frames (2.3, "No restart leaves the vehicle-side
controller on its bus", first sentence; spec 12 "2.3 (restart)"; the
charge-interposer reviewer's item 4, 2026-12-02, with its rulings Q4a and
Q4b of the same day).

The software restart is a crash: the crash-a fixture of
bench_coredump_readback.py (the bridge of a product commit, plus a task that
calls abort() 5 s after any boot but a panic restart). The can-fail is the
restart-noguard fixture of the same build: a task that calls
__real_esp_restart_noos() 5 s after any boot but a software restart, which
is the same software restart (rst:0xc) with only restart_guard skipped
(restart_guard G2 puts the guard on esp_restart_noos() through a link-time
wrap). Both are built beforehand by `bench_coredump_readback.py build`
(its images folder, --images).

THE RIG. Nothing acknowledges on the vehicle segment: the PCAN, the
witness, is listen-only (in a process of its own, rx_proc.ProcReader), the
Kvaser's link is taken down and read back (an up kvaser_usb link
acknowledges), and the WiCAN is unpowered and not on USB (the bench
supply's output off between checks: spec 9, "The WiCAN during interposer
bench runs"). The Innomaker, normal on the charger segment, sends
STREAM_ID (extended, source address 0xC0: a valid charger frame) at
CHG_RATE fps, which puts the vehicle port in normal mode, and the board
bridges it toward the vehicle (spec 2.3, "To normal mode"). With nothing
acknowledging, the vehicle-side controller retries the frame at the head of
its queue without end: error passive after 16 attempts, then each attempt
ends in an ACK error and a passive error flag, which the listen-only
witness reads as a complete frame (thousands a second). An attempt while
the controller is still error active ends in an active error flag, which
the witness reads as a form error at the ACK delimiter (error.h location
0x1B; bench_powerup_round's leading rows): an ACK error after a whole
frame. A frame the controller stops in the middle reads at the witness as
a stuff, form or bit error elsewhere (a cut frame: bench_powerup_round's
trailing row, stuff error in the data field).

WINDOWS. Every reset this script sends (run_scenario's
SerialTap.reset_board(): the USB-Serial-JTAG chip reset) gives two
windows, each ended by a boot B, the boot's power-up round (the first
0x7F4 of the boot whose seconds in state restart, bench_restart_stop's
boots(); with nothing acknowledging it is the first error-passive attempt,
after the round's 16 error-active attempts, which take under LEAD_S):
  hard     the chip reset to B1: recorded, not judged (the reviewer's Q4a
           ruling). Every hard window reads rst:0x15; the ESP32-S3
           technical reference manual lists it as a core reset, which
           resets the digital peripherals, the TWAI among them (from the
           manual; not measured on this board);
  crash    crash-a's abort() (its panic line on serial) to B2, whose reset
           reason must be rst:0xc: JUDGED;
  noguard  restart-noguard's restart to B2, rst:0xc with no panic line
           between B1 and B2: THE CAN-FAIL.
Per window, from the witness's rows (PCAN device stamps mapped to the host
clock), the rows before B - LEAD_S (the round's own leading attempts are
after it), within LOOKBACK_S:
  S        B - the last row (a frame or an error row): the vehicle-segment
           activity ran to S before the boot;
  cut      the stuff, form and bit error rows, other than the ACK errors
           above, from ERR_WIN_S before that last row up to B - LEAD_S,
           and whether the last row is itself one.
  crash    PASS if S >= S_MIN (the retries ended at the stop, well before
           the bring-up) and the last row is a complete retry with no cut
           row (between frames); FAIL if either is not met;
  noguard  retries SHOWN if S < S_MIN (with no guard the controller is left
           on the bus and the retries run until the bring-up); between
           SHOWN if a cut row is seen (for example from the half-rate
           traffic spec 12 "2.3 (restart)" names). Between NOT SHOWN is
           reported, not VOID: the board can-fail then covers only "the
           retries end before the restart", and the self-test shows the
           judge separates a cut frame from a complete retry (the reviewer's
           Q4b ruling).
Each window's premise: the board was retrying (at least RETRY_MIN frames
in the RETRY_SPAN_S before B - LEAD_S; the charger stream alone bridges
CHG_RATE a second), the boot was seen, B2's reset reason is rst:0xc, a
panic line for crash and none for noguard. A window without it is VOID.

The check PASSES only if every crash window PASSES and every noguard
window's retries are SHOWN; a crash FAIL with that can-fail shown FAILS it
(FAIL lines, exit 1); anything else is VOID (VOID lines, exit 3). At the
end the X2 gets --restore (the group's bridge image folder), the coredump
partition erased first. The Kvaser's link is left down (the bench lock's
rule: the next holder sets up what it needs).

    python3.13 -B bench_veh_restart_stop.py --self-test
    python3.13 -B bench_veh_restart_stop.py --can-fail
    python3.13 -B bench_veh_restart_stop.py run --images DIR --restore DIR \\
        --port P --out DIR [--cycles N]

On Linux only in bench.slice; the bench lock is the caller's (the runner's).
esptool is VTRUX_ESPTOOL_ARGV or --esptool-argv. Writes DIR/record.txt (the
judgement), DIR/rows_<phase>.txt (the witness's rows) and the serial logs.

Tester, 2026-12-02.
"""

import argparse
import json
import os
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import bench_restart_stop as RS                     # noqa: E402  (boots, first_after, flash)

STREAM_ID = 0x0CFF01C0     # bench_mcp_reset's: extended, source address 0xC0
CHG_RATE = 20.0            # the charger stream; spec 2.3 falls back after 2 s
S_MIN = 0.150
LEAD_S = 0.006             # the round's 16 error-active attempts: 16 x 258 us
LOOKBACK_S = 5.0
ERR_WIN_S = 1.0
RETRY_SPAN_S = 2.0
RETRY_MIN = 1000
CYCLE_S = {"crash": 22.0, "noguard": 14.0}
SETTLE_S = 4.0
SW_RESET = "rst:0xc"
ANY_RESET = "rst:0x"
PANIC = RS.PANIC
IMAGE = {"crash": "image-crash-a", "noguard": "image-restart-noguard"}
# canbench.errors' PEAK error types, and linux/can/error.h's location of the
# ACK delimiter (CAN_ERR_PROT_LOC_ACK_DEL)
E_BIT, E_FORM, E_STUFF = 1, 2, 4
LOC_ACK_DEL = 0x1B


# ---- judging (pure) ---------------------------------------------------------
def row_kind(err, etype, position):
    """One witness row -> "frame" (a complete frame), "ack" (an ACK error
    after a whole frame: a form error at the ACK delimiter), "cut" (any
    other stuff, form or bit error) or "other" (an error row of no such
    type)."""
    if not err:
        return "frame"
    if etype == E_FORM and position == LOC_ACK_DEL:
        return "ack"
    if etype in (E_BIT, E_FORM, E_STUFF):
        return "cut"
    return "other"


def windows(kind, marks, can1, stamped):
    """Per reset mark: its hard window (mark -> B1) and its kind's window
    ("crash" or "noguard", -> B2), as dicts; a premise missing is a fault
    string in "faults". can1 [(host, id, err, data)]."""
    out = []
    for name, m in marks:
        bs = RS.boots(can1, m, m + CYCLE_S[kind])
        rst = RS.first_after(stamped, m, m + 3.0, (ANY_RESET,))
        hard = {"name": name + " hard", "kind": "hard", "boot": bs[0] if bs else None,
                "faults": [], "rst": rst[1].strip() if rst else "no rst: line"}
        w2 = {"name": name + " " + kind, "kind": kind,
              "boot": bs[1] if len(bs) > 1 else None, "faults": []}
        if not bs:
            hard["faults"].append("no power-up round after the reset")
        if len(bs) < 2:
            w2["faults"].append("no second boot (the %s's) after the reset" % kind)
        elif len(bs) > 2:
            w2["faults"].append("%d boots after one reset, not 2" % len(bs))
        if hard["boot"] is not None and w2["boot"] is not None:
            p = RS.first_after(stamped, hard["boot"], w2["boot"], PANIC)
            if kind == "crash" and p is None:
                w2["faults"].append("no panic line between the two boots")
            if kind == "noguard" and p is not None:
                w2["faults"].append("a panic line between the two boots: not the "
                                    "unguarded restart (%s)" % p[1].strip()[:80])
            # the last rst: line up to B2: a chip reset's own line can come
            # after B1 (it is delayed 0.4-0.9 s, bench_restart_stop)
            rl = [(h, ln) for h, ln in stamped
                  if hard["boot"] < h <= w2["boot"] + 1.0 and ANY_RESET in ln]
            r = rl[-1] if rl else None
            if r is None or SW_RESET not in r[1]:
                w2["faults"].append("the second boot is not a software reset (%s)"
                                    % (r[1].strip() if r else "no rst: line"))
        out += [hard, w2]
    return out


def measure(w, rows):
    """rows sorted [(host, kind)] -> dict S, last kind, cut rows, retry
    frames; None if no row before the boot."""
    b = w["boot"]
    lim = b - LEAD_S
    before = [r for r in rows if b - LOOKBACK_S <= r[0] < lim]
    if not before:
        return None
    last = before[-1]
    cuts = [r for r in before if r[1] == "cut" and r[0] >= last[0] - ERR_WIN_S]
    frames = sum(1 for r in before if r[1] == "frame" and r[0] >= lim - RETRY_SPAN_S)
    return {"s": b - last[0], "last": last[1], "cuts": len(cuts), "frames": frames}


def judge(w, rows):
    """One window -> (verdict, line). crash: PASS / FAIL / VOID; noguard:
    "retries SHOWN|NOT SHOWN, between SHOWN|NOT SHOWN" or VOID; hard:
    RECORDED or VOID."""
    if w["faults"]:
        return "VOID", "; ".join(w["faults"])
    m = measure(w, rows)
    if m is None:
        return "VOID", "no vehicle-segment row in the %.0f s before the boot" % LOOKBACK_S
    txt = ("last vehicle-segment row %.1f ms before the boot (a %s); %d cut row(s) from "
           "%.0f s before it; %d frames in the %.0f s before the boot"
           % (m["s"] * 1000, m["last"], m["cuts"], ERR_WIN_S, m["frames"], RETRY_SPAN_S))
    if w["kind"] == "hard":
        return "RECORDED", txt + "; " + w["rst"]
    if m["frames"] < RETRY_MIN:
        return "VOID", txt + ": not retrying (under %d frames)" % RETRY_MIN
    stopped = m["s"] >= S_MIN
    between = m["last"] in ("frame", "ack") and m["cuts"] == 0
    if w["kind"] == "crash":
        why = [x for x, ok in (("the retries ran to the bring-up (S < %.0f ms)" % (S_MIN * 1000),
                                stopped),
                               ("not between frames (a cut frame)", between)) if not ok]
        return ("PASS" if not why else "FAIL"), txt + ("; " + "; ".join(why) if why else "")
    return ("retries %s, between %s" % ("NOT SHOWN" if stopped else "SHOWN",
                                        "NOT SHOWN" if between else "SHOWN")), txt


def overall(judged):
    """judged [(window, verdict, line)] -> PASS / FAIL / VOID."""
    crash = [v for w, v, _l in judged if w["kind"] == "crash"]
    ng = [v for w, v, _l in judged if w["kind"] == "noguard"]
    shown = bool(ng) and all(v.startswith("retries SHOWN") for v in ng)
    if crash and shown and all(v == "PASS" for v in crash):
        return "PASS"
    if shown and "FAIL" in crash:
        return "FAIL"
    return "VOID"


def between_note(judged):
    """The line on the between-frames can-fail: shown in every noguard
    window, in some, or in none (then the board can-fail covers only the
    retries ending before the restart; not VOID, the reviewer's Q4b)."""
    ng = [v for w, v, _l in judged if w["kind"] == "noguard" and v.startswith("retries")]
    n = sum(1 for v in ng if v.endswith("between SHOWN"))
    if not ng:
        return "between frames on the board: no noguard window judged"
    if n == 0:
        return ("between frames on the board: NOT SHOWN in any of %d noguard windows (no cut "
                "frame seen); the board can-fail covers only the retries ending before the "
                "restart; the judge's separation is the self-test's" % len(ng))
    return "between frames on the board: SHOWN in %d of %d noguard windows" % (n, len(ng))


# ---- the bench --------------------------------------------------------------
class _Stop(Exception):
    """A premise not met; its fault is already in the list."""


class ChgSender(object):
    """STREAM_ID at CHG_RATE on the Innomaker, a counter in the data. It
    sleeps between sends (no spin), so the process's other threads keep the
    interpreter (bench_hold12's lesson, 2026-12-02)."""

    def __init__(self, bus):
        self.bus, self.sent, self.failed = bus, 0, 0
        self.stop_ev = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        import can
        nxt, n = time.perf_counter(), 0
        while not self.stop_ev.is_set():
            msg = can.Message(arbitration_id=STREAM_ID, is_extended_id=True,
                              data=bytearray(n.to_bytes(4, "big") + b"\0\0\0\0"))
            try:
                self.bus.send(msg, timeout=0.05)
                self.sent += 1
            except Exception:                              # noqa: BLE001
                self.failed += 1
            n = (n + 1) & 0xFFFFFFFF
            nxt += 1.0 / CHG_RATE
            self.stop_ev.wait(max(0.0, nxt - time.perf_counter()))

    def stop(self):
        self.stop_ev.set()
        self.t.join(3.0)


def classify(res_rows):
    """rx_proc rows (t_dev, t_host, id, ext, dlc, data_hex, is_rx, is_err)
    -> (can1 [(host, id, err, data)], rows [(host, kind)]) on the host
    clock, or None if the device stamps cannot be mapped."""
    import can
    import adapter_roles
    import bench_mcp_reset as MR
    f = MR.dev_mapper([(r[1], r[0]) for r in res_rows])
    if f is None:
        return None
    E = adapter_roles.errors()
    full = []
    for r in res_rows:
        h, data = f(r[0]), bytes.fromhex(r[5])
        if r[7]:
            rep = E.decode(can.Message(arbitration_id=r[2], is_error_frame=True, data=data))
            k = row_kind(True, rep.error_type if rep else None, rep.position if rep else None)
        else:
            k = "frame"
        full.append((h, r[2], bool(r[7]), data, k))
    full.sort(key=lambda x: x[0])
    return full


def phase(kind, a, run, esp, faults):
    """Flash kind's fixture, then a.cycles resets with the witness reading.
    -> (judged list) or None (a fault, in faults)."""
    import rx_proc
    import run_scenario as R
    import diag_cadence
    folder = os.path.abspath(os.path.join(a.images, IMAGE[kind]))
    if not RS.flash(run, esp, a.port, a.baud, folder, erase=False):
        faults.append("the %s fixture was not flashed" % IMAGE[kind])
        return None
    time.sleep(CYCLE_S[kind])          # it restarts once after the flash's reset
    pr = rx_proc.ProcReader("bench_usb_host", "open_pcan", {"acks": False}, name="pcan")
    if not pr.wait_ready():
        res = pr.finish()
        faults.append("the PCAN witness did not open: %s" % res.get("error"))
        return None
    serial = os.path.join(a.out, "serial_%s.txt" % kind)
    tap = R.SerialTap(a.port, 115200, serial)
    marks = []
    e0 = time.time()
    try:
        tap.start()
        time.sleep(SETTLE_S)
        for i in range(a.cycles):
            prev = tap.reset_host_t
            tap.reset_board()
            end = time.perf_counter() + 5.0
            while tap.reset_host_t == prev and time.perf_counter() < end:
                time.sleep(0.01)
            if tap.reset_host_t != prev:
                marks.append(("%s %d" % (kind, i + 1), tap.reset_host_t))
            time.sleep(CYCLE_S[kind])
    finally:
        tap.stop()
        res = pr.finish()
    void = rx_proc.witness_void("pcan", res, e0, time.time())
    if void:
        faults.append(void)
        return None
    full = classify(res["rows"])
    if full is None:
        faults.append("too few PCAN rows to map its clock (%d)" % len(res["rows"]))
        return None
    can1 = [x[:4] for x in full]
    rows = [(x[0], x[4]) for x in full]
    with open(os.path.join(a.out, "rows_%s.txt" % kind), "w", encoding="utf-8") as f:
        f.write("# marks %s\n# host id err data kind\n" % marks)
        for h, cid, err, data, k in full:
            f.write("%.6f %X %d %s %s\n" % (h, cid, err, data.hex(), k))
    run.note("%s phase: %d witness rows (%d error rows); %d resets marked"
             % (kind, len(rows), sum(1 for r in can1 if r[2]), len(marks)))
    stamped = diag_cadence.read_stamped(tap.stamped_path)
    return [(w,) + judge(w, rows) for w in windows(kind, marks, can1, stamped)]


def bench(a):
    import bench_boot_reset_fixture as brf
    import bench_mcp_reset as MR
    import kvaser_link
    brf.need_slice("bench.slice")
    esp = brf.esptool_base(a)
    run = brf.Run(a.out)
    run.note("bench_veh_restart_stop run %s" % time.strftime("%Y-%m-%d %H:%M:%S %z"))
    for d in [os.path.join(a.images, IMAGE[k]) for k in ("crash", "noguard")] + [a.restore]:
        p = os.path.join(os.path.abspath(d), "flasher_args.json")
        run.note("%s sha256 %s" % (p, brf.sha256(p)))
    faults, judged, result = [], [], "VOID"
    snd = ech = bus = None
    try:
        t0 = time.time()
        try:
            run.note("kvaser link: %s" % kvaser_link.set_link(False))
        except kvaser_link.LinkError as e:
            faults.append(kvaser_link.link_void(e, t0, time.time()))
            raise _Stop()
        bus = MR.open_innomaker(500000)[0]
        ech = MR.Echoes(bus)
        snd = ChgSender(bus)
        for kind in ("crash", "noguard"):
            got = phase(kind, a, run, esp, faults)
            if got is None:
                raise _Stop()
            judged += got
        run.note("charger stream: %d sent, %d failed, %d echoed; Innomaker error frames %d"
                 % (snd.sent, snd.failed, len(ech.rows), ech.err))
        for w, v, line in judged:
            run.note("%-16s %-34s %s" % (w["name"], v, line))
        run.note(between_note(judged))
        result = overall(judged)
        if result == "FAIL":
            for w, v, line in judged:
                if v == "FAIL":
                    run.note("FAIL %s: %s" % (w["name"], line))
        elif result == "VOID":
            for w, v, line in judged:
                if v == "VOID" and w["kind"] != "hard":
                    run.note("VOID %s: %s" % (w["name"], line))
                elif w["kind"] == "noguard" and v.startswith("retries NOT SHOWN"):
                    run.note("VOID %s: the can-fail not shown: %s" % (w["name"], line))
    except _Stop:
        pass
    except Exception as e:                                 # noqa: BLE001
        # a premise not met, never a FAIL: an uncaught exception would exit
        # 1, which the suite reads as FAIL
        faults.append("stopped: %s: %s" % (type(e).__name__, e))
    finally:
        for x in (snd, ech):
            if x is not None:
                x.stop()
        if bus is not None:
            try:
                bus.shutdown()
            except Exception:                              # noqa: BLE001
                pass
        if not RS.flash(run, esp, a.port, a.baud, os.path.abspath(a.restore), erase=True):
            faults.append("the restore image was not flashed")
        time.sleep(SETTLE_S)
        for f in faults:
            run.note("VOID  %s" % f)
        if faults:
            result = "VOID"
        run.note("RESULT: %s" % result)
        run.write()
    return {"PASS": 0, "FAIL": 1}.get(result, 3)


# ---- self-test ----------------------------------------------------------------
def self_test():
    bad = 0

    def check(c, what):
        nonlocal bad
        bad += not c
        print("%s %s" % ("ok   " if c else "FAIL ", what))

    def st(secs):
        return bytes([5, 0, 0, 0, 0xC0, 0xFF, secs & 0xFF, secs >> 8])

    def round_rows(b):
        """A boot's power-up round as the witness reads it with nothing
        acknowledging: one error row (the driver passes on one of the 16
        identical active flags) 4.156 ms before the first error-passive
        attempt, then attempts 274 us apart for 50 ms."""
        out = [(b - 0.004156, 0x288, True, bytes.fromhex("0000021b00000000"))]
        out += [(b + i * 0.000274, 0x7F4, False, st(0)) for i in range(180)]
        return out

    def stuck(t0, t1, fps=3000.0):
        n = int((t1 - t0) * fps)
        return [(t0 + i / fps, STREAM_ID, False, b"\0" * 8) for i in range(n)]

    def kinds(can1):
        out = []
        for h, cid, err, data in can1:
            if err:
                out.append((h, row_kind(True, {2: E_FORM, 4: E_STUFF, 1: E_BIT}.get(
                    data[2] & 7), data[3])))
            else:
                out.append((h, "frame"))
        return sorted(out)

    cut_row = bytes.fromhex("0000040a00000000")      # stuff error, data field
    ack_row = bytes.fromhex("0000021b00000000")      # form error, ACK delimiter
    # row kinds, from the raw rows of bench_item3*_66b97fdd's noack witness
    check(row_kind(False, None, None) == "frame", "kind: a data row is a frame")
    check(row_kind(True, E_FORM, LOC_ACK_DEL) == "ack",
          "kind: a form error at the ACK delimiter is an ACK error after a whole frame")
    check(row_kind(True, E_STUFF, 0x0A) == "cut", "kind: a stuff error in the data is a cut frame")
    check(row_kind(True, E_FORM, 0x0A) == "cut", "kind: a form error elsewhere is a cut frame")
    check(row_kind(True, E_BIT, LOC_ACK_DEL) == "cut", "kind: a bit error is a cut frame")
    check(row_kind(True, 8, 0) == "other", "kind: an error row of no type is other")
    try:
        import adapter_roles
        E = adapter_roles.errors()
        import can
        got = [E.decode(can.Message(arbitration_id=0x288, is_error_frame=True, data=d))
               for d in (ack_row, cut_row)]
        check([row_kind(True, g.error_type, g.position) for g in got] == ["ack", "cut"],
              "kind: the pinned canbench decode of the bench's raw rows")
    except Exception as e:                                 # noqa: BLE001
        check(False, "kind: the pinned canbench decode (%s: %s)" % (type(e).__name__, e))
    # a crash cycle: reset 9.7, B1 10.0, panic 15.0, stop 16.18, B2 16.5
    stamped = [(9.75, "ESP-ROM:esp32s3 rst:0x15 (USB_UART_CHIP_RESET),boot:0x8"),
               (15.0, "abort() was called at PC 0x42001234"),
               (16.2, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST),boot:0x8")]
    base = round_rows(10.0) + round_rows(16.5)
    ws = windows("crash", [("crash 1", 9.7)], base, stamped)
    check([w["kind"] for w in ws] == ["hard", "crash"] and not ws[0]["faults"]
          and not ws[1]["faults"] and ws[0]["rst"].startswith("ESP-ROM:esp32s3 rst:0x15"),
          "windows: hard then crash, rst:0x15 quoted")
    good = base + stuck(7.0, 9.69) + stuck(10.1, 16.18)
    v = [judge(w, kinds(good))[0] for w in ws]
    check(v == ["RECORDED", "PASS"], "crash: stopped between frames 320 ms before the boot "
          "PASSES, hard RECORDED -> %s" % v)
    # the guard stops the controller in the middle of a frame: the last row
    # is a cut frame
    cut = good + [(16.1801, 0x288, True, cut_row)]
    v = judge(ws[1], kinds(cut))
    check(v[0] == "FAIL" and "between" in v[1], "crash: a cut frame at the stop FAILS -> %s" % v[0])
    # a cut frame 0.5 s before the stop, the retries then go on
    cut2 = good + [(15.68, 0x288, True, cut_row)]
    check(judge(ws[1], kinds(cut2))[0] == "FAIL",
          "crash: a cut frame in the second before the stop FAILS")
    cut3 = good + [(13.0, 0x288, True, cut_row)]
    check(judge(ws[1], kinds(cut3))[0] == "PASS",
          "crash: a cut frame 3 s before the stop is outside the window")
    # complete retries still error active (form at the ACK delimiter) are
    # not cut frames
    ack = good + [(16.1799, 0x288, True, ack_row)]
    check(judge(ws[1], kinds(ack))[0] == "PASS",
          "crash: the last attempt an ACK error after a whole frame PASSES")
    # the last row an error row of no type: not shown to be a complete retry
    oth = kinds(good) + [(16.1799, "other")]
    check(judge(ws[1], sorted(oth))[0] == "FAIL",
          "crash: the last row an error of no type is not a complete retry: FAIL")
    # the round's own leading error row is not activity before the boot
    check(abs(measure(ws[1], kinds(good))["s"] - (16.5 - (16.18 - 1 / 3000.0))) < 0.002,
          "crash: S from the last stuck retry, not the round's own error row")
    # the retries run to the bring-up
    late = base + stuck(7.0, 9.69) + stuck(10.1, 16.49)
    v = judge(ws[1], kinds(late))
    check(v[0] == "FAIL" and "bring-up" in v[1], "crash: retries to the boot FAIL -> %s" % v[0])
    # not retrying (something acknowledged): only the charger stream's rate
    slow = base + stuck(7.0, 9.69, 20.0) + stuck(10.1, 16.18, 20.0)
    check(judge(ws[1], kinds(slow))[0] == "VOID", "crash: not retrying is VOID")
    check(judge(ws[1], [])[0] == "VOID", "crash: no row before the boot is VOID")
    ws_np = windows("crash", [("crash 1", 9.7)], base, [stamped[0], stamped[2]])
    check(judge(ws_np[1], kinds(good))[0] == "VOID", "crash: no panic line is VOID")
    ws_hw = windows("crash", [("crash 1", 9.7)], base,
                    stamped[:2] + [(16.2, "ESP-ROM:esp32s3 rst:0x15 (USB_UART_CHIP_RESET)")])
    check(judge(ws_hw[1], kinds(good))[0] == "VOID", "crash: a second boot not rst:0xc is VOID")
    ws3 = windows("crash", [("crash 1", 9.7)], base + round_rows(19.0), stamped)
    check(bool(ws3[1]["faults"]), "windows: three boots after a reset is a fault")
    ws1 = windows("crash", [("crash 1", 9.7)], round_rows(10.0), stamped)
    check(bool(ws1[1]["faults"]) and not ws1[0]["faults"], "windows: one boot faults the crash")
    # the noguard can-fail: reset 9.7, B1 10.0, restart 15.0 (no panic), B2 15.3
    # the chip reset's own rst: line delayed past B1 (0.4-0.9 s on the bench)
    sn = [(10.4, "ESP-ROM:esp32s3 rst:0x15 (USB_UART_CHIP_RESET)"),
          (15.25, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST),boot:0x8")]
    nb = round_rows(10.0) + round_rows(15.3)
    wn = windows("noguard", [("noguard 1", 9.7)], nb, sn)
    check([w["kind"] for w in wn] == ["hard", "noguard"] and not wn[1]["faults"]
          and "rst:0x15" in wn[0]["rst"],
          "windows: hard then noguard, the chip reset's line after B1 not taken for B2's")
    # left on the bus: half-rate errors from 15.0, then full-rate retries
    # until the bring-up, 5 ms before the round
    halfrate = [(15.0 + i * 0.001, 0x288, True, bytes.fromhex("0000040600000000"))
                for i in range(5)]
    left = nb + stuck(10.1, 15.0) + halfrate + stuck(15.1, 15.3 - 0.0105)
    v = judge(wn[1], kinds(left))
    check(v[0] == "retries SHOWN, between SHOWN", "noguard: left on the bus, both shown -> %s"
          % v[0])
    noerr = nb + stuck(10.1, 15.0) + stuck(15.1, 15.3 - 0.0105)
    check(judge(wn[1], kinds(noerr))[0] == "retries SHOWN, between NOT SHOWN",
          "noguard: no half-rate errors: between NOT SHOWN")
    gone = nb + stuck(10.1, 15.0)
    check(judge(wn[1], kinds(gone))[0] == "retries NOT SHOWN, between NOT SHOWN",
          "noguard: the retries stopped at the restart: NOT SHOWN")
    wnp = windows("noguard", [("noguard 1", 9.7)], nb,
                  sn[:1] + [(15.0, "abort() was called at PC 0x1")] + sn[1:])
    check(judge(wnp[1], kinds(left))[0] == "VOID", "noguard: a panic line is VOID")
    wnr = windows("noguard", [("noguard 1", 9.7)], nb, sn[:1])
    check(judge(wnr[1], kinds(left))[0] == "VOID", "noguard: no rst:0xc line is VOID")
    # overall
    c_ok, c_bad = (ws[1], "PASS", ""), (ws[1], "FAIL", "")
    n_ok = (wn[1], "retries SHOWN, between NOT SHOWN", "")
    n_no = (wn[1], "retries NOT SHOWN, between NOT SHOWN", "")
    h = (ws[0], "RECORDED", "")
    check(overall([h, c_ok, n_ok]) == "PASS", "overall: crash PASS, can-fail shown: PASS")
    check(overall([h, c_bad, n_ok]) == "FAIL", "overall: crash FAIL, can-fail shown: FAIL")
    check(overall([h, c_ok, n_no]) == "VOID", "overall: the can-fail not shown: VOID")
    check(overall([h, c_bad, n_no]) == "VOID", "overall: a FAIL without the can-fail: VOID")
    check(overall([h, (ws[1], "VOID", ""), n_ok]) == "VOID", "overall: a VOID crash: VOID")
    check(overall([h, c_ok]) == "VOID", "overall: no noguard window: VOID")
    check(overall([h, n_ok]) == "VOID", "overall: no crash window: VOID")
    check(overall([h, c_ok, n_ok, (wn[1], "VOID", "")]) == "VOID",
          "overall: a VOID noguard window: VOID")
    check(overall([h, c_ok, n_ok, n_no]) == "VOID",
          "overall: one noguard window of two not shown: VOID")
    check("NOT SHOWN in any of 1" in between_note([n_ok]) and
          "SHOWN in 1 of 1" in between_note([(wn[1], "retries SHOWN, between SHOWN", "")]),
          "the between-frames line says whether the board showed it")
    print("\nbench_veh_restart_stop --self-test: %s" % ("all checks OK" if not bad
                                                       else "%d FAILED" % bad))
    return 1 if bad else 0


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    ("kind: an ACK error read as a cut frame", "    if etype == E_FORM and position == LOC_ACK_DEL:",
     "    if False:"),
    ("kind: any form error an ACK error", "    if etype == E_FORM and position == LOC_ACK_DEL:",
     "    if etype == E_FORM:"),
    ("kind: a stuff error not a cut frame", "    if etype in (E_BIT, E_FORM, E_STUFF):",
     "    if etype in (E_BIT, E_FORM):"),
    ("kind: a bit error not a cut frame", "    if etype in (E_BIT, E_FORM, E_STUFF):",
     "    if etype in (E_FORM, E_STUFF):"),
    ("kind: the ACK delimiter's location wrong", "LOC_ACK_DEL = 0x1B", "LOC_ACK_DEL = 0x19"),
    ("measure: the round's lead counted", "    lim = b - LEAD_S", "    lim = b"),
    ("measure: the first row, not the last", "    last = before[-1]", "    last = before[0]"),
    ("measure: cut rows from the whole lookback",
     "r[1] == \"cut\" and r[0] >= last[0] - ERR_WIN_S]", "r[1] == \"cut\"]"),
    ("judge: between not judged", "    between = m[\"last\"] in (\"frame\", \"ack\") and m[\"cuts\"] == 0",
     "    between = True"),
    ("judge: only the last row judged for between",
     "    between = m[\"last\"] in (\"frame\", \"ack\") and m[\"cuts\"] == 0",
     "    between = m[\"last\"] in (\"frame\", \"ack\")"),
    ("judge: only the cut rows judged for between",
     "    between = m[\"last\"] in (\"frame\", \"ack\") and m[\"cuts\"] == 0",
     "    between = m[\"cuts\"] == 0"),
    ("judge: the stop judged the other way round", "    stopped = m[\"s\"] >= S_MIN",
     "    stopped = m[\"s\"] < S_MIN"),
    ("judge: no retry premise", "    if m[\"frames\"] < RETRY_MIN:", "    if False:"),
    ("judge: faults ignored", "    if w[\"faults\"]:\n        return \"VOID\", \"; \".join(w[\"faults\"])\n    m = ",
     "    if False:\n        return \"VOID\", \"\"\n    m = "),
    ("windows: a crash without its panic line", "            if kind == \"crash\" and p is None:",
     "            if False:"),
    ("windows: a noguard window with a panic line",
     "            if kind == \"noguard\" and p is not None:", "            if False:"),
    ("windows: any reset a software one", "            if r is None or SW_RESET not in r[1]:",
     "            if r is None:"),
    ("windows: the first rst: line after B1, not the last", "            r = rl[-1] if rl else None",
     "            r = rl[0] if rl else None"),
    ("windows: three boots accepted", "        elif len(bs) > 2:", "        elif False:"),
    ("overall: the can-fail not needed",
     "    shown = bool(ng) and all(v.startswith(\"retries SHOWN\") for v in ng)",
     "    shown = True"),
    ("overall: one shown noguard window enough",
     "    shown = bool(ng) and all(v.startswith(\"retries SHOWN\") for v in ng)",
     "    shown = any(v.startswith(\"retries SHOWN\") for v in ng)"),
    ("overall: a VOID crash passes", "all(v == \"PASS\" for v in crash)",
     "all(v in (\"PASS\", \"VOID\") for v in crash)"),
    ("between note: always shown", "    if n == 0:\n        return (\"between frames on the board: NOT",
     "    if False:\n        return (\"between frames on the board: NOT"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bench_veh_restart_stop.py")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--images", required=True)
    r.add_argument("--restore", required=True)
    r.add_argument("--port", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--cycles", type=int, default=3)
    r.add_argument("--baud", type=int, default=460800)
    r.add_argument("--esptool-argv")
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
