"""Spec 2.3 / mcp2515_port M12 on the board: before a software restart the
board aborts the charger-side controller's pending transmissions, and the
controller still acknowledges through the restart (spec 2.3, user
2026-12-02; the charge-interposer reviewer's bench checks for the charger
port's adoption, 2026-12-02).

The software restart is a crash: the crash-a fixture of
bench_coredump_readback.py (the bridge of a product commit, plus a task that
calls abort() 5 s after any boot but a panic restart), built beforehand by
`bench_coredump_readback.py build` (its images folder, --images). Every
reset this script sends (run_scenario's SerialTap.reset_board(): the
USB-Serial-JTAG chip reset, which runs no software and so no restart
guard) gives two windows, each ended by the boot's power-up round (the
first 0x7F4 of the boot, on the PCAN). A 0x7F4 is a boot's when its
intp_t_in_state_s (the DBC's seconds in state, from 0 at the boot) is
BOOT_TOL_S or more below the previous 0x7F4's plus the time between them:
the periodic status frames the board sends in normal mode, as in phase ACK
where the charger streams, are not boots (bench_item3_66b97fdd counted
them as boots, 2026-12-02). The serial reset lines cannot place a boot: a
USB chip reset delays them 0.4-0.9 s.
  hard    the chip reset to boot B1: no guard runs, so the MCP2515 is left
          as it was until the next bring-up resets it over SPI;
  crash   the fixture's abort() (its panic line on serial) to boot B2: the
          restart guard runs before the CPU resets (restart_guard G2/G3,
          can_port C7, mcp2515_port M12). B2's reset reason must be a
          software one (rst:0xc).

Phase NOACK (M12's abort): the Innomaker, the charger segment's only other
node, is LISTEN-ONLY, so nothing acknowledges there. The PCAN, normal and
acknowledging on CAN1, sends VEH_ID at VEH_RATE fps, which the board
bridges toward the charger (spec 2.3: frames still cross toward the charger
while the vehicle port listens), so the MCP2515 always has a frame it
retries. Once it is error passive, each retry ends in a passive error flag,
which a listen-only node reads as a complete frame: the Innomaker sees the
retries as frames at far above VEH_RATE. Per window, S = B - the last
charger-segment frame before B (Innomaker hardware stamps mapped to the
host clock, dev_mapper):
  crash   PASS if S >= S_MIN: the retries ended at the stop, well before the
          bring-up; FAIL if S < S_MIN: they ran until the bring-up;
  hard    the can-fail, SHOWN if S < S_MIN: with no stop the instrument
          sees the retries run until the bring-up.
Each window's premise: the board was retrying (charger-segment frames in
the second before the last one at >= RETRY_FACTOR x VEH_RATE fps), the boot
was seen, and for crash the panic line and rst:0xc. A window without it is
VOID.

Phase ACK (spec 2.3: it still acknowledges through the restart): the
Innomaker NORMAL streams STREAM_ID at RATE fps and keeps its echoes (gs_usb
returns an echo only for a frame that completed, i.e. was acknowledged;
bench_mcp_reset's Sender and Echoes). Per crash window, from the panic line
+ LAT_S to B2 - LAT_S: PASS if the echoes are at least ACK_FRACTION of the
sends accepted there (and at least MIN_SENDS were); else FAIL. The
instrument's can-fail is mcp-reset-canfail (the Innomaker at the wrong bit
rate gets no echo), in the same group.

The check PASSES only if every crash window of both phases PASSES and
every hard window of phase NOACK is SHOWN; a crash FAIL with the can-fail
shown FAILS it; anything else is VOID (exit 3, VOID lines). At the end the
X2 gets --restore (the group's bridge image folder, its flasher_args.json),
the coredump partition erased first.

    python3.13 -B bench_restart_stop.py --self-test
    python3.13 -B bench_restart_stop.py --can-fail
    python3.13 -B bench_restart_stop.py run --images DIR --restore DIR \
        --port P --out DIR [--cycles N]

On Linux only in bench.slice; the bench lock is the caller's (the runner's).
esptool is VTRUX_ESPTOOL_ARGV or --esptool-argv. Writes DIR/record.txt, the
judgement, and DIR/*.txt raw rows.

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

VEH_ID = 0x18FF50E5
VEH_RATE = 100.0
S_MIN = 0.150
RETRY_FACTOR = 10.0
LAT_S = 0.020
ACK_FRACTION = 0.9
MIN_SENDS = 50
BOOT_TOL_S = 2.0           # a boot's 0x7F4 count is this far below the expected
LOOKBACK_S = 5.0           # the last charger frame is looked for this far back
CYCLE_S = 22.0             # reset, boot, crash at +5 s, core dump, boot, settle
SETTLE_S = 4.0
SW_RESET = "rst:0xc"
PANIC = ("Guru Meditation Error", "abort() was called")
ANY_RESET = "rst:0x"


# ---- judging (pure) ---------------------------------------------------------
def t_in_state(data):
    """0x7F4's intp_t_in_state_s (the DBC: bits 48-63, little-endian), or
    None for a short frame."""
    return data[6] | (data[7] << 8) if len(data) >= 8 else None


def boots(can1, t0, t1):
    """can1 [(host, id, err, data)]: the host time of each boot's 0x7F4 in
    [t0, t1]. A 0x7F4 is a boot's when its seconds in state is BOOT_TOL_S
    or more below the previous 0x7F4's plus the host time between them,
    or, with no 0x7F4 before it, at most BOOT_TOL_S. A state change also
    restarts the count: it reads as a boot here, so its window has too
    many boots and is VOID, never a false PASS."""
    out, prev = [], None
    for h, cid, err, data in sorted(can1, key=lambda r: r[0]):
        if err or cid != 0x7F4:
            continue
        t = t_in_state(data)
        if t is None:
            continue
        if prev is None:
            new = t <= BOOT_TOL_S
        else:
            new = t + BOOT_TOL_S < prev[1] + (h - prev[0])
        prev = (h, t)
        if new and t0 <= h <= t1:
            out.append(h)
    return out


def stop_margin(chg, b):
    """chg sorted host times of charger-segment frames, b a boot: (S, rate)
    with S = b - the last frame before b (within LOOKBACK_S) and rate the
    frames per second in the second up to that frame; (None, 0.0) if none."""
    before = [t for t in chg if b - LOOKBACK_S <= t < b]
    if not before:
        return None, 0.0
    last = before[-1]
    return b - last, float(sum(1 for t in before if last - 1.0 <= t <= last))


def first_after(stamped, t0, t1, needles):
    """(host, line) of the first stamped serial line in [t0, t1] holding any
    of needles, or None."""
    for h, ln in stamped:
        if t0 <= h <= t1 and any(n in ln for n in needles):
            return h, ln
    return None


def windows(marks, can1, stamped):
    """Per reset mark: its hard window (mark -> B1) and crash window (panic
    -> B2), as dicts; a premise missing is a fault string in "faults"."""
    out = []
    for name, m in marks:
        bs = boots(can1, m, m + CYCLE_S)
        hard = {"name": name + " hard", "kind": "hard", "start": m,
                "boot": bs[0] if bs else None, "faults": []}
        crash = {"name": name + " crash", "kind": "crash", "start": None,
                 "boot": bs[1] if len(bs) > 1 else None, "faults": []}
        if not bs:
            hard["faults"].append("no power-up round after the reset")
        if len(bs) < 2:
            crash["faults"].append("no second boot (the crash's) after the reset")
        elif len(bs) > 2:
            crash["faults"].append("%d boots after one reset, not 2" % len(bs))
        if hard["boot"] is not None and crash["boot"] is not None:
            p = first_after(stamped, hard["boot"], crash["boot"], PANIC)
            if p is None:
                crash["faults"].append("no panic line between the two boots")
            else:
                crash["start"] = p[0]
                r = first_after(stamped, p[0], crash["boot"] + 1.0, (ANY_RESET,))
                if r is None or SW_RESET not in r[1]:
                    crash["faults"].append("the crash's boot is not a software reset "
                                           "(%s)" % (r[1].strip() if r else "no rst: line"))
        out += [hard, crash]
    return out


def judge_noack(w, chg):
    """One NOACK window -> (verdict, line). crash: PASS / FAIL / VOID; hard:
    SHOWN / NOT SHOWN / VOID."""
    if w["faults"]:
        return "VOID", "; ".join(w["faults"])
    s, rate = stop_margin(chg, w["boot"])
    if s is None:
        return "VOID", "no charger-segment frame in the %.0f s before the boot" % LOOKBACK_S
    txt = "last charger-segment frame %.1f ms before the boot; %.0f fps in the second " \
          "before it" % (s * 1000, rate)
    if rate < RETRY_FACTOR * VEH_RATE:
        return "VOID", txt + (": not retrying (under %.0f fps)" % (RETRY_FACTOR * VEH_RATE))
    if w["kind"] == "crash":
        return ("PASS" if s >= S_MIN else "FAIL"), txt
    return ("SHOWN" if s < S_MIN else "NOT SHOWN"), txt


def judge_ack(w, sends, echoes):
    """One ACK crash window -> (verdict, line). sends [(host, ok)], echoes
    sorted host times."""
    if w["faults"]:
        return "VOID", "; ".join(w["faults"])
    if w["start"] is None:
        return "VOID", "no panic line"
    a, b = w["start"] + LAT_S, w["boot"] - LAT_S
    ns = sum(1 for t, ok in sends if ok and a <= t <= b)
    ne = sum(1 for t in echoes if a <= t <= b)
    txt = "panic to boot %.0f ms: %d sends accepted, %d echoed" % ((b - a) * 1000, ns, ne)
    if ns < MIN_SENDS:
        return "VOID", txt + " (under %d sends)" % MIN_SENDS
    return ("PASS" if ne >= ACK_FRACTION * ns else "FAIL"), txt


def overall(noack, ack):
    """noack, ack: [(window, verdict, line)] -> PASS / FAIL / VOID."""
    crash = [v for w, v, _l in noack + ack if w["kind"] == "crash"]
    hard = [v for w, v, _l in noack if w["kind"] == "hard"]
    shown = bool(hard) and all(v == "SHOWN" for v in hard)
    if crash and shown and all(v == "PASS" for v in crash):
        return "PASS"
    if shown and "FAIL" in crash:
        return "FAIL"
    return "VOID"


# ---- the bench --------------------------------------------------------------
class ChgRx(object):
    """The Innomaker's received frames (not its echoes): (host, dev_us)."""

    def __init__(self, bus):
        self.bus, self.rows, self.err = bus, [], 0
        self.stop_ev = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        while not self.stop_ev.is_set():
            try:
                m = self.bus.recv(timeout=0.05)
            except Exception:                              # noqa: BLE001
                continue
            if m is None:
                continue
            if m.is_error_frame:
                self.err += 1
            elif m.is_rx:
                self.rows.append((time.perf_counter(), int(round(m.timestamp * 1e6))))

    def stop(self):
        self.stop_ev.set()
        self.t.join(3.0)


class VehSender(object):
    """VEH_ID at VEH_RATE on the PCAN, a counter in the data."""

    def __init__(self, bus):
        self.bus, self.sent, self.failed = bus, 0, 0
        self.stop_ev = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        import can
        nxt, n = time.perf_counter(), 0
        while not self.stop_ev.is_set():
            msg = can.Message(arbitration_id=VEH_ID, is_extended_id=True,
                              data=bytearray(n.to_bytes(4, "big") + b"\0\0\0\0"))
            try:
                self.bus.send(msg, timeout=0.05)
                self.sent += 1
            except Exception:                              # noqa: BLE001
                self.failed += 1
            n = (n + 1) & 0xFFFFFFFF
            nxt += 1.0 / VEH_RATE
            time.sleep(max(0.0, nxt - time.perf_counter()))

    def stop(self):
        self.stop_ev.set()
        self.t.join(3.0)


def set_mode(gs, listen_only):
    from gs_usb.constants import (GS_CAN_MODE_HW_TIMESTAMP, GS_CAN_MODE_LISTEN_ONLY,
                                  GS_CAN_MODE_NORMAL)
    gs.stop()
    gs.start((GS_CAN_MODE_LISTEN_ONLY if listen_only else GS_CAN_MODE_NORMAL)
             | GS_CAN_MODE_HW_TIMESTAMP)


def mapped(rows):
    """[(host, dev_us)] -> sorted host times from the device stamps, or None."""
    import bench_mcp_reset as MR
    dev = MR.unwrap_us([d for _h, d in rows])
    f = MR.dev_mapper([(h, d) for (h, _d), d in zip(rows, dev)])
    return None if f is None else sorted(f(d) for d in dev)


def flash(run, esp, port, baud, folder, erase):
    import bench_boot_reset_fixture as brf
    with open(os.path.join(folder, "flasher_args.json"), encoding="utf-8") as f:
        fa = json.load(f)
    pt = [v for k, v in fa["flash_files"].items() if int(k, 16) == 0x8000]
    with open(os.path.join(folder, *pt[0].split("/")), "rb") as f:
        region = brf.coredump_region(f.read())
    steps = brf.esptool_steps(esp, port, baud, fa, region)
    for name, argv in (steps if erase else steps[1:]):
        rc, text = run.sh("%s-%s" % (name, os.path.basename(folder.rstrip("/"))), argv,
                          cwd=folder, timeout=600)
        want = len(fa["flash_files"]) if name == "write-flash" else 0
        got = text.count("Hash of data verified")
        ok = rc == 0 and (name != "write-flash" or got == want)
        run.note("%s %s exit %s%s" % (name, folder, rc, "" if ok else "  FAIL"))
        if not ok:
            return False
    return True


def phase(name, marks_out, tap, cycles):
    for i in range(cycles):
        prev = tap.reset_host_t
        tap.reset_board()
        end = time.perf_counter() + 5.0
        while tap.reset_host_t == prev and time.perf_counter() < end:
            time.sleep(0.01)
        if tap.reset_host_t != prev:
            marks_out.append(("%s %d" % (name, i + 1), tap.reset_host_t))
        time.sleep(CYCLE_S)


def bench(a):
    import bench_boot_reset_fixture as brf
    import bench_mcp_reset as MR
    import bench_usb_host as U
    import diag_cadence
    import run_scenario as R
    brf.need_slice("bench.slice")
    esp = brf.esptool_base(a)
    run = brf.Run(a.out)
    run.note("bench_restart_stop run %s" % time.strftime("%Y-%m-%d %H:%M:%S %z"))
    crash_dir = os.path.abspath(os.path.join(a.images, "image-crash-a"))
    for d in (crash_dir, a.restore):
        for rel in ("flasher_args.json",):
            p = os.path.join(d, rel)
            run.note("%s sha256 %s" % (p, brf.sha256(p)))
    faults, result = [], "VOID"
    try:
        if not flash(run, esp, a.port, a.baud, crash_dir, erase=False):
            faults.append("the crash-a fixture was not flashed")
            raise RuntimeError("flash")
        time.sleep(CYCLE_S)            # it crashes once after the flash's reset
        bus = MR.open_innomaker(500000)[0]
        gs = bus.gs_usb
        pc = U.Rx(U.open_pcan(True), "pcan")
        tap = R.SerialTap(a.port, 115200, os.path.join(a.out, "serial.txt"))
        tap.start()
        veh = VehSender(pc.bus)
        time.sleep(SETTLE_S)
        marks_n, marks_a = [], []
        try:
            set_mode(gs, True)
            rx = ChgRx(bus)
            phase("noack", marks_n, tap, a.cycles)
            rx.stop()
            set_mode(gs, False)
            ech = MR.Echoes(bus)
            snd = MR.Sender(bus, MR.RATE)
            phase("ack", marks_a, tap, a.cycles)
            snd.stop()
            time.sleep(1.0)
            ech.stop()
        finally:
            veh.stop()
            tap.stop()
            rows = pc.take() if hasattr(pc, "take") else list(pc.rows)
            pc.stop_ev.set()
            pc.t.join(2.0)
            for b in (pc.bus, bus):
                try:
                    b.shutdown()
                except Exception:                          # noqa: BLE001
                    pass
        void = MR.pcan_void(pc)
        if void:
            faults.append(void)
            raise RuntimeError("pcan")
        can1 = [(r[1], r[2], bool(r[3]), bytes(r[4])) for r in rows]
        stamped = diag_cadence.read_stamped(tap.stamped_path)
        chg = mapped(rx.rows)
        if chg is None:
            faults.append("too few charger-segment frames to map the Innomaker's clock "
                          "(%d)" % len(rx.rows))
            raise RuntimeError("map")
        ech_t = mapped([(r[0], r[1]) for r in ech.rows]) or []
        sends = [(t, ok) for t, _s, ok in snd.log]
        with open(os.path.join(a.out, "rows.txt"), "w", encoding="utf-8") as f:
            f.write("# marks noack %s\n# marks ack %s\n" % (marks_n, marks_a))
            for h, cid, err, data in can1:
                f.write("pcan %.6f %X %d%s\n" % (h, cid, err, (" " + data.hex())
                                                if 0x7F4 <= cid <= 0x7F7 else ""))
            for t in chg:
                f.write("chg %.6f\n" % t)
            for t in ech_t:
                f.write("echo %.6f\n" % t)
            for t, ok in sends:
                f.write("send %.6f %d\n" % (t, ok))
        run.note("vehicle stream: %d sent, %d failed; Innomaker error frames %d (noack), "
                 "%d (ack)" % (veh.sent, veh.failed, rx.err, ech.err))
        noack = [(w,) + judge_noack(w, chg) for w in windows(marks_n, can1, stamped)]
        ack = [(w,) + judge_ack(w, sends, ech_t)
               for w in windows(marks_a, can1, stamped) if w["kind"] == "crash"]
        for title, rows_ in (("NOACK (M12's abort)", noack),
                             ("ACK (still acknowledging)", ack)):
            run.note("== " + title)
            for w, v, line in rows_:
                run.note("%-14s %-9s %s" % (w["name"], v, line))
        result = overall(noack, ack)
    except RuntimeError:
        pass
    finally:
        if not flash(run, esp, a.port, a.baud, os.path.abspath(a.restore), erase=True):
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
        return bytes([5, 0, 1, 0, 0xD2, 0, secs & 0xFF, secs >> 8])

    def can1_boots(*ts):
        return [(t + k * 0.001, 0x7F4 + k, False, st(0)) for t in ts for k in range(4)]

    def retries(t0, t1, fps=3000.0):
        n = int((t1 - t0) * fps)
        return [t0 + i / fps for i in range(n)]

    # boots: one per burst, error rows and other ids ignored
    rows = can1_boots(10.0, 16.0) + [(13.5, 0x7F4, True, st(0)),
                                     (13.0, 0x123, False, st(0))]
    check(boots(rows, 0, 30) == [10.0, 16.0], "boots: one per power-up round")
    check(boots(rows + [(10.2, 0x7F4, False, st(0))], 0, 30) == [10.0, 16.0],
          "boots: a 0x7F4 0.2 s after the boot's, still 0 s in state, is the same boot")
    # phase ACK (bench_item3_66b97fdd): the periodic status frames, ~1.0 s
    # apart with the seconds in state rising, are not boots; reset at 9.7,
    # B1 10.0, crash boot B2 16.5; before B1 the board was 17 s in state
    per = [(9.7 - 0.6 - k * 1.002, 0x7F4, False, st(17 - k)) for k in range(5)]
    per += [(10.0 + k * 1.002, 0x7F4, False, st(k)) for k in range(1, 7)]
    per += [(16.5 + k * 1.002, 0x7F4, False, st(k)) for k in range(1, 6)]
    got = boots(per + can1_boots(10.0, 16.5), 0, 30)
    check(got == [10.0, 16.5], "boots: periodic status frames are not boots -> %s" % got)
    sc = [(t, c, e, st(0) if abs(t - 13.006) < 1e-6 else d) for t, c, e, d in per]
    got = boots(sc + can1_boots(10.0, 16.5), 0, 30)
    check(got == [10.0, 13.006, 16.5],
          "boots: a count that restarts mid-run (a state change) reads as a boot -> %s" % got)
    check(boots(per[:3], 0, 30) == [], "boots: a first 0x7F4 17 s in state is not a boot")
    check(t_in_state(bytes.fromhex("05000100d2002c01")) == 300
          and t_in_state(b"\x05\x00\x01") is None,
          "boots: seconds in state is B6-B7 little-endian (the DBC's 48|16@1+)")
    # a whole cycle: reset at 9.7, B1 10.0, panic 15.0, B2 16.5
    stamped = [(9.75, "ESP-ROM:esp32s3 rst:0x15 (USB_UART_CHIP_RESET)"),
               (15.0, "abort() was called at PC 0x42001234"),
               (16.2, "ESP-ROM:esp32s3 rst:0xc (RTC_SW_CPU_RST)")]
    can1 = can1_boots(10.0, 16.5)
    ws = windows([("noack 1", 9.7)], can1, stamped)
    check([w["kind"] for w in ws] == ["hard", "crash"] and ws[1]["start"] == 15.0
          and not ws[0]["faults"] and not ws[1]["faults"], "windows: hard then crash, panic found")
    # M12 met: retries to 9.995 (hard: until the bring-up), and to 15.9 (crash:
    # the stop, 0.6 s before B2)
    good = retries(8.0, 9.995) + retries(10.1, 15.9)
    v = [judge_noack(w, good)[0] for w in ws]
    check(v == ["SHOWN", "PASS"], "noack: hard SHOWN, crash PASS -> %s" % v)
    # M12 not met: the crash's retries run to the bring-up
    nostop = retries(8.0, 9.995) + retries(10.1, 16.49)
    v2 = [judge_noack(w, nostop)[0] for w in ws]
    check(v2 == ["SHOWN", "FAIL"], "noack: retries to the crash's boot FAIL -> %s" % v2)
    # the can-fail not shown: the hard window's retries stop early
    early = retries(8.0, 9.0) + retries(10.1, 15.9)
    v3 = [judge_noack(w, early)[0] for w in ws]
    check(v3 == ["NOT SHOWN", "PASS"], "noack: hard stop early is NOT SHOWN -> %s" % v3)
    # not retrying: only the vehicle stream's rate reaches the segment
    slow = retries(8.0, 9.995, 100.0) + retries(10.1, 15.9, 100.0)
    v4 = [judge_noack(w, slow)[0] for w in ws]
    check(v4 == ["VOID", "VOID"], "noack: no retries is VOID -> %s" % v4)
    # the crash's boot not a software reset
    ws_hw = windows([("noack 1", 9.7)], can1, stamped[:2] + [(16.2, "rst:0x15 (USB)")])
    check(judge_noack(ws_hw[1], good)[0] == "VOID", "noack: a crash boot without rst:0xc is VOID")
    # no panic line
    ws_np = windows([("noack 1", 9.7)], can1, [stamped[0], stamped[2]])
    check(judge_noack(ws_np[1], good)[0] == "VOID", "noack: no panic line is VOID")
    # three boots after one reset
    ws3 = windows([("noack 1", 9.7)], can1_boots(10.0, 16.5, 20.0), stamped)
    check(bool(ws3[1]["faults"]), "windows: three boots after a reset is a fault")
    # ACK phase: echoes through the crash window
    sends = [(15.0 + i * 0.002, True) for i in range(750)]
    echoes = [t for t, _ok in sends]
    check(judge_ack(ws[1], sends, echoes)[0] == "PASS", "ack: every send echoed PASS")
    check(judge_ack(ws[1], sends, echoes[:200])[0] == "FAIL", "ack: echoes stop FAIL")
    check(judge_ack(ws[1], sends[:10], echoes[:10])[0] == "VOID", "ack: too few sends VOID")
    # overall
    n_ok = [(ws[0], "SHOWN", ""), (ws[1], "PASS", "")]
    a_ok = [(ws[1], "PASS", "")]
    check(overall(n_ok, a_ok) == "PASS", "overall: all met PASS")
    check(overall([(ws[0], "SHOWN", ""), (ws[1], "FAIL", "")], a_ok) == "FAIL",
          "overall: a crash FAIL with the can-fail shown FAILS")
    check(overall(n_ok, [(ws[1], "FAIL", "")]) == "FAIL", "overall: an ACK FAIL FAILS")
    check(overall([(ws[0], "NOT SHOWN", ""), (ws[1], "PASS", "")], a_ok) == "VOID",
          "overall: the can-fail not shown is VOID")
    check(overall([(ws[0], "SHOWN", ""), (ws[1], "VOID", "")], a_ok) == "VOID",
          "overall: a VOID crash window is VOID")
    check(overall([], []) == "VOID", "overall: nothing measured is VOID")
    print("\nbench_restart_stop --self-test: %s" % ("all checks OK" if not bad
                                                   else "%d FAILED" % bad))
    return 1 if bad else 0


# --can-fail (script_can_fail.py): each edit must make --self-test fail
MUTANTS = [
    ("boots: every 0x7F4 a boot", "            new = t + BOOT_TOL_S < prev[1] + (h - prev[0])",
     "            new = True"),
    ("boots: the old gap rule", "            new = t + BOOT_TOL_S < prev[1] + (h - prev[0])",
     "            new = h - prev[0] >= 1.0"),
    ("boots: no tolerance", "            new = t + BOOT_TOL_S < prev[1] + (h - prev[0])",
     "            new = t < prev[1] + (h - prev[0])"),
    ("boots: the count never restarts", "            new = t + BOOT_TOL_S < prev[1] + (h - prev[0])",
     "            new = False"),
    ("boots: a first 0x7F4 always a boot", "            new = t <= BOOT_TOL_S",
     "            new = True"),
    ("boots: a first 0x7F4 never a boot", "            new = t <= BOOT_TOL_S",
     "            new = False"),
    ("boots: the count read big-endian", "    return data[6] | (data[7] << 8) if",
     "    return (data[6] << 8) | data[7] if"),
    ("boots: error rows counted", "        if err or cid != 0x7F4:",
     "        if cid != 0x7F4:"),
    ("margin: the first frame, not the last", "    last = before[-1]", "    last = before[0]"),
    ("noack: the crash judged the other way round",
     "        return (\"PASS\" if s >= S_MIN else \"FAIL\"), txt",
     "        return (\"PASS\" if s < S_MIN else \"FAIL\"), txt"),
    ("noack: the can-fail always shown",
     "    return (\"SHOWN\" if s < S_MIN else \"NOT SHOWN\"), txt",
     "    return \"SHOWN\", txt"),
    ("noack: no retry premise", "    if rate < RETRY_FACTOR * VEH_RATE:", "    if False:"),
    ("noack: faults ignored", "    if w[\"faults\"]:\n        return \"VOID\", \"; \".join(w[\"faults\"])\n    s, rate",
     "    if False:\n        return \"VOID\", \"\"\n    s, rate"),
    ("windows: any reset a software one", "                if r is None or SW_RESET not in r[1]:",
     "                if r is None:"),
    ("windows: no panic accepted", "            if p is None:\n                crash[\"faults\"]",
     "            if False:\n                crash[\"faults\"]"),
    ("windows: three boots accepted", "        elif len(bs) > 2:", "        elif False:"),
    ("ack: half the echoes enough", "ne >= ACK_FRACTION * ns", "ne >= 0.2 * ns"),
    ("ack: no minimum of sends", "    if ns < MIN_SENDS:", "    if False:"),
    ("overall: the can-fail not needed", "    shown = bool(hard) and all(v == \"SHOWN\" for v in hard)",
     "    shown = True"),
    ("overall: a VOID crash passes", "all(v == \"PASS\" for v in crash)",
     "all(v in (\"PASS\", \"VOID\") for v in crash)"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bench_restart_stop.py")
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
