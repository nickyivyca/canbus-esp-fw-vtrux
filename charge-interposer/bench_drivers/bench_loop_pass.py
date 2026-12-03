"""Spec 2.3, "A hung bridge restarts the board": the bridge loop's longest
pass on the bench, the basis for the watchdog time T (T must be longer
than the longest legitimate pass: the power-up window, a bus-off recovery,
a mode switch). A measurement for VALIDATION, not a VERIFICATION entry
(the charge-interposer reviewer, 2026-12-02; spec 12 "2.3 (watchdog)").

The board runs the looptime image (variant `looptime`, the implementor's
batch 2aa50ae8/7cf30010), which prints once a second (firmware/README.md,
"looptime"):

  looptime t=<ms> n=<passes> pass_us=<us> cause=<c> gap_us=<us>
    gap_cause=<c> boot_pass_us=<us> boot_cause=<c> boot_gap_us=<us>
    boot_gap_cause=<c> setup_us=<us> cost_ns=<ns>

and once, at the end of setup(), "looptime build: setup_us=<us>
cost_ns=<ns> ...". pass is loop() from entry to return, gap from one entry
to the next (what a watchdog fed once per pass sees); n, pass_us and gap_us
cover the time since the previous line, boot_* the time since boot. The
causes are vbusoff, cbusoff, listen, normal, fallback, refused, drain,
events, diag, status and print, joined by '+', or '-'.

Cases, each repeated (the counts are the constants below):
  boot-ack    BOOTS esptool hard resets (USB-Serial-JTAG, rst:0x15) with the
              Kvaser acknowledging; the board is USB-powered, so no supply
              power-up (user, 2026-12-02). Each boot records its rst: line,
              whether the USB device re-enumerated (SerialTap's SERIAL
              LOST / BACK marks), setup_us and the boot's largest gap and
              pass. Premise: MODE's round=4/4.
  boot-noack  the same with nothing acknowledging (Kvaser down, PCAN
              closed): the 50 ms power-up window. Premise: round=0/4.
  busoff-veh  the charger stream (Innomaker, 1,000 fps, its echoes drained;
              STREAM_ID) bridged toward the vehicle, so the vehicle port is
              in normal mode (2.3), the PCAN acknowledging at 500k, and the
              Kvaser at ERR_RATE sending all-zero frames for BURST_S,
              BUSOFF_N times, QUIET_S apart (its own bus-offs restart it in
              100 ms, error-active again).
  busoff-chg  an identifier with no 0xC0 source (PCAN, 2,000 fps) bridged
              toward the charger, so the vehicle port stays in listen-only,
              the Kvaser acknowledging at 500k, and the Innomaker at
              ERR_RATE sending bursts on the charger segment, reopened at
              500k between them (acknowledging, its echoes drained).
              The 2026-12-02 hand probes on the bridge image caused no
              bus-off on either port with these, nor with collision bursts
              (a second node at 500k sending the bridged identifier with
              all-zero data) or a receive-only node at 125k: the board took
              up to about 215,000 errors and delivered every bridged frame.
              These are the methods that gave the most errors; with no
              bus-off the case is NOT SHOWN, and its lines show the passes
              under that error load.
  switch      bench_switch_loss's schedule: the identifier at 2,000 fps on
              the vehicle segment, the filler (bursts of 8 at 1,000 fps)
              SW_CYCLES times on for ON_S, off for OFF_S: one switch to
              normal and one to listen-only a cycle.
  control     then the filler on throughout for CONTROL_S, no event; read
              as CONTROL_WINDOWS windows.
  fallback    the teardown fallback (twai_port T14). The bench cannot force
              it with the product image; a line whose cause holds
              "fallback" is read where one occurs, and with none the record
              says "fallback not forced" (the reviewer's Q2, 2026-12-02).

Per case: the largest gap_us and pass_us over the case's lines, each with
its cause, the number of events (boots, bus-offs from the LOSS line's off=
counts, switches from MODE's switches=) and of lines. A bus-off case whose
counts do not rise is NOT SHOWN, reported, not VOID. VOID: the image not
the looptime image (diag build= not the ELF's), no looptime line, a boot
case whose round premise fails, a sender or adapter that did not open.

    python3.13 -B bench_loop_pass.py --self-test
    python3.13 -B bench_loop_pass.py --can-fail
    python3.13 -B bench_loop_pass.py run --image DIR --restore DIR \\
        --port P --out DIR [--cases a,b,...]
    python3.13 -B bench_loop_pass.py run --no-flash --port P --out DIR \\
        --cases busoff-veh,busoff-chg    (a probe on the image on the board:
                                          no build check, no restore)

On Linux only in bench.slice; the bench lock is the caller's. Writes
DIR/record.txt and DIR/serial.txt(.stamped).

Tester, 2026-12-02.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

CASES = ("boot-ack", "boot-noack", "busoff-veh", "busoff-chg", "switch", "control")
BOOTS = 30
BOOT_S = 8.0               # the status lines at t=5 s carry MODE's round=
BUSOFF_N = 30
BURST_S = 0.3
QUIET_S = 1.7
ERR_RATE = 125000          # the error source's wrong bit rate
# Per bus-off case, the stream the board bridges onto that port's segment.
# Vehicle: the charger stream, source 0xC0, which keeps the vehicle port in
# normal mode (2.3), so the board transmits there. Charger: a source other
# than 0xC0, so the vehicle port stays in listen-only.
STREAM_ID = {"busoff-veh": 0x0CFF01C0, "busoff-chg": 0x1ABCDE01}
SW_CYCLES = 40
ON_S = 1.5
OFF_S = 2.8                # > 2 s: the port is back in listen-only each cycle
CONTROL_S = 180.0
CONTROL_WINDOWS = 3
REVERT_S = 2.0             # spec 2.3: listen-only 2 s after the last charger frame
# each bus-off case's LOSS column (parse's loss rows: 1 vehicle, 2 charger)
# and its looptime cause
BUSOFF_COL = {"busoff-veh": (1, "vbusoff"), "busoff-chg": (2, "cbusoff")}

LT_RE = re.compile(
    r"looptime t=(\d+) n=(\d+) pass_us=(\d+) cause=(\S+) gap_us=(\d+) "
    r"gap_cause=(\S+) boot_pass_us=(\d+) boot_cause=(\S+) boot_gap_us=(\d+) "
    r"boot_gap_cause=(\S+) setup_us=(\d+) cost_ns=(\d+)")
LTB_RE = re.compile(r"looptime build: setup_us=(\d+) cost_ns=(\d+)")
LOSS_RE = re.compile(r"LOSS veh\(.*?\boff=(\d+).*?\) chg\(.*?\boff=(\d+)")
MODE_RE = re.compile(r"MODE veh=.*?\bswitches=(\d+).*?\bfallbacks=(\d+).*?\bround=(\d+)/(\d+)")
BUILD_RE = re.compile(r"\bdiag .*\bbuild=([0-9a-f]{8})\b")
RST_RE = re.compile(r"\brst:0x[0-9a-f]+")
MARK_RE = re.compile(r"^# (SERIAL LOST|SERIAL BACK|RESET SENT)")


# ---- pure ---------------------------------------------------------------------
def parse(stamped):
    """SerialTap's stamped lines [(host, text)] -> dict of lists, each item
    (host, ...): lt (looptime lines as dicts), ltb (build lines), loss
    (veh_off, chg_off), mode (switches, fallbacks, round_ok, round_of),
    build (8 hex), rst (the line), marks (the mark's text)."""
    out = {k: [] for k in ("lt", "ltb", "loss", "mode", "build", "rst", "marks")}
    for h, s in stamped:
        m = LT_RE.search(s)
        if m:
            g = m.groups()
            out["lt"].append(dict(
                h=h, t=int(g[0]), n=int(g[1]), pass_us=int(g[2]), cause=g[3],
                gap_us=int(g[4]), gap_cause=g[5], boot_pass_us=int(g[6]),
                boot_cause=g[7], boot_gap_us=int(g[8]), boot_gap_cause=g[9],
                setup_us=int(g[10]), cost_ns=int(g[11])))
            continue
        m = LTB_RE.search(s)
        if m:
            out["ltb"].append((h, int(m.group(1)), int(m.group(2))))
            continue
        m = LOSS_RE.search(s)
        if m:
            out["loss"].append((h, int(m.group(1)), int(m.group(2))))
        m = MODE_RE.search(s)
        if m:
            out["mode"].append((h,) + tuple(int(x) for x in m.groups()))
        m = BUILD_RE.search(s)
        if m:
            out["build"].append((h, m.group(1)))
        m = RST_RE.search(s)
        if m:
            out["rst"].append((h, s.strip()))
        m = MARK_RE.search(s)
        if m:
            out["marks"].append((h, s[2:].strip()))
    return out


def covered(lt, w0, w1):
    """The looptime lines whose interval lies inside [w0, w1]: a line at host
    time h covers (previous line's h, h], so a line counts if the previous
    line came at or after w0 and the line itself at or before w1. The first
    line of a boot (t < its previous line's t) covers its boot from its
    start; its previous line is then not one of its boot, and it counts if
    it came inside the window."""
    got = []
    for i, ln in enumerate(lt):
        if not w0 <= ln["h"] <= w1:
            continue
        prev = lt[i - 1] if i > 0 else None
        if prev is not None and prev["t"] < ln["t"] and prev["h"] < w0:
            continue
        got.append(ln)
    return got


def largest(lines, field, cause_field, want=None):
    """-> (value, cause, h) of the line with the largest `field` among
    `lines`, only those whose cause_field holds the cause `want` if given;
    None if there is none."""
    best = None
    for ln in lines:
        if want is not None and want not in ln[cause_field].split("+"):
            continue
        if best is None or ln[field] > best[0]:
            best = (ln[field], ln[cause_field], ln["h"])
    return best


def with_cause(lines, want):
    """The lines whose pass or gap cause holds `want`."""
    return [ln for ln in lines
            if want in ln["cause"].split("+") or want in ln["gap_cause"].split("+")]


def growth(rows, idx, w0, w1):
    """The rise of a cumulative counter (column idx of rows (host, ...))
    over [w0, w1]: the last value in the window minus the last before it
    (or the first in it). None with no row in the window. A drop (a boot
    in between) counts from the drop."""
    before = [r for r in rows if r[0] < w0]
    inside = [r for r in rows if w0 <= r[0] <= w1]
    if not inside:
        return None
    base = before[-1][idx] if before else inside[0][idx]
    tot, cur = 0, base
    for r in inside:
        v = r[idx]
        tot += v - cur if v >= cur else v
        cur = v
    return tot


def fmt(b):
    return "-" if b is None else "%d us (%s)" % (b[0], b[1])


def summarise(name, lines, events, event_word):
    """One case's figures: the largest gap and pass over its lines."""
    g = largest(lines, "gap_us", "gap_cause")
    p = largest(lines, "pass_us", "cause")
    return dict(name=name, lines=len(lines), events=events, gap=g, pass_=p,
                text="%s: %s %s, %d looptime lines; largest gap %s, largest pass %s"
                % (name, "-" if events is None else events, event_word, len(lines),
                   fmt(g), fmt(p)))


def boot_case(name, p, marks, want_round, settle_s=BOOT_S):
    """A boot case: marks [(label, reset host time)] -> (summary, per-boot
    lines, faults). Each boot's window runs from its reset to settle_s
    later. Per boot: its rst: line, re-enumeration (SERIAL LOST and BACK
    marks in the window), setup_us from its build line, its largest gap
    and pass (boot_* on its last looptime line), MODE's round. A boot with
    no build line, no looptime line, no MODE line or a round not
    want_round (4: all four sent; 0: none) is a fault."""
    rows, faults, all_lines, setups = [], [], [], []
    for label, t0 in marks:
        t1 = t0 + settle_s
        lt = [ln for ln in p["lt"] if t0 < ln["h"] <= t1]
        ltb = [b for b in p["ltb"] if t0 < b[0] <= t1]
        rst = [r for r in p["rst"] if t0 < r[0] <= t1]
        mk = [m for m in p["marks"] if t0 < m[0] <= t1 and m[1].startswith("SERIAL")]
        md = [m for m in p["mode"] if t0 < m[0] <= t1]
        renum = ("yes (" + ", ".join(m[1] for m in mk) + ")") if any(
            m[1].startswith("SERIAL LOST") for m in mk) else "no"
        if not ltb or not lt or not md:
            faults.append("%s %s: %s" % (name, label, "; ".join(
                w for w, ok in (("no looptime build line", ltb), ("no looptime line", lt),
                                ("no MODE line", md)) if not ok)))
            continue
        last = lt[-1]
        rnd = md[-1][3]
        if rnd != want_round:
            faults.append("%s %s: round=%d/%d, not %d (the premise)"
                          % (name, label, rnd, md[-1][4], want_round))
            continue
        setups.append(ltb[-1][1])
        all_lines += lt
        rows.append("%s %s: %s; USB re-enumerated %s; setup_us %d; boot gap %d us (%s), "
                    "boot pass %d us (%s); round=%d/%d"
                    % (name, label, rst[0][1] if rst else "no rst: line", renum,
                       ltb[-1][1], last["boot_gap_us"], last["boot_gap_cause"],
                       last["boot_pass_us"], last["boot_cause"], rnd, md[-1][4]))
    s = summarise(name, all_lines, len(setups), "boots")
    bg = max([(ln["boot_gap_us"], ln["boot_gap_cause"], ln["h"]) for ln in all_lines],
             default=None)
    s["setup_max"] = max(setups) if setups else None
    s["text"] += "; largest setup_us %s; largest boot gap %s" % (
        "-" if not setups else "%d" % max(setups), fmt(bg))
    return s, rows, faults


def busoff_case(name, p, w0, w1, col, cause):
    """A bus-off case over [w0, w1]: bus-offs = the LOSS line's off= rise
    (col 1 vehicle, 2 charger); NOT SHOWN if it did not rise. The figures
    over all lines in the window, and over the lines whose cause holds
    `cause` (vbusoff, cbusoff)."""
    lines = covered(p["lt"], w0, w1)
    n = growth(p["loss"], col, w0, w1)
    s = summarise(name, lines, n, "bus-offs (LOSS off=)")
    bl = with_cause(lines, cause)
    s["cause_lines"] = len(bl)
    s["text"] += "; %d lines with %s, their largest gap %s" % (
        len(bl), cause, fmt(largest(bl, "gap_us", "gap_cause")))
    s["shown"] = bool(n)
    return s


def switch_case(p, w0, w1):
    """The switch case over [w0, w1]: switches = MODE's switches= rise; the
    figures over all lines, and over the lines with each direction's
    cause."""
    lines = covered(p["lt"], w0, w1)
    n = growth(p["mode"], 1, w0, w1)
    s = summarise("switch", lines, n, "switches (MODE switches=)")
    for d in ("normal", "listen"):
        dl = with_cause(lines, d)
        s["text"] += "; %d lines with %s, their largest gap %s" % (
            len(dl), d, fmt(largest(dl, "gap_us", "gap_cause")))
    return s


def control_case(p, c0, c1, k=CONTROL_WINDOWS):
    """The control: [c0, c1] cut in k windows; each window's figures; any
    line with an event cause (a switch, a bus-off, a fallback) named."""
    parts, lines = [], []
    for i in range(k):
        a = c0 + (c1 - c0) * i / k
        b = c0 + (c1 - c0) * (i + 1) / k
        wl = covered(p["lt"], a, b)
        lines += wl
        parts.append(summarise("control %d" % (i + 1), wl, round(b - a), "s"))
    s = summarise("control", lines, round(c1 - c0), "s")
    ev = [ln for ln in lines for c in ("listen", "normal", "vbusoff", "cbusoff", "fallback")
          if c in ln["cause"].split("+") + ln["gap_cause"].split("+")]
    s["text"] += "; lines with an event cause: %d" % len(ev)
    s["parts"] = parts
    s["events_seen"] = len(ev)
    return s


def fallback_note(p, w0, w1):
    """The teardown fallback over [w0, w1]: lines with cause fallback, and
    MODE's fallbacks= rise. With neither: "fallback not forced"."""
    lines = with_cause(covered(p["lt"], w0, w1), "fallback")
    n = growth(p["mode"], 2, w0, w1)
    if not lines and not n:
        return ("fallback: fallback not forced (no line with cause fallback, MODE "
                "fallbacks= +%s); T's basis does not cover it from this run"
                % ("-" if n is None else n)), False
    return ("fallback: %d lines with cause fallback, MODE fallbacks= +%s; largest gap %s, "
            "largest pass %s" % (len(lines), "-" if n is None else n,
                                 fmt(largest(lines, "gap_us", "gap_cause")),
                                 fmt(largest(lines, "pass_us", "cause")))), True


def image_fault(p, want_build):
    """None if the board printed the looptime image's build id and looptime
    lines; else the fault."""
    builds = sorted(set(b[1] for b in p["build"]))
    if want_build is not None and builds != [want_build]:
        return "diag build= %s, not the looptime image's %s" % (builds or "none", want_build)
    if not p["lt"]:
        return "no looptime line: not the looptime image"
    return None


def build_id(folder):
    """The build id the board prints (8.3 diag build=): the ELF's sha256,
    first four bytes."""
    with open(os.path.join(folder, "project_description.json"), encoding="utf-8") as f:
        elf = json.load(f)["app_elf"]
    h = hashlib.sha256()
    with open(os.path.join(folder, elf), "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()[:8]


# ---- bench --------------------------------------------------------------------
class _Stop(Exception):
    """A premise not met; its fault is already in the list."""


def stream_data(n):
    """A stream frame's data: the counter n, big-endian, then four zeros."""
    return bytearray(n.to_bytes(4, "big") + b"\0\0\0\0")


def burst_data():
    """An error burst frame's data: all zero, the most dominant bits."""
    return bytearray(8)


def burst_send(bus, seconds, arb=0x000):
    """Frames (standard `arb`, burst_data()) back to back on `bus` for
    `seconds`; refused sends (a full queue, a bus-off) are counted, not
    raised. -> (sent, refused)."""
    import can
    msg = can.Message(arbitration_id=arb, is_extended_id=False, data=burst_data())
    sent = refused = 0
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        try:
            bus.send(msg, timeout=0.01)
            sent += 1
        except Exception:                                  # noqa: BLE001
            refused += 1
            time.sleep(0.001)
    return sent, refused


class Stream(object):
    """`arb` (extended) at `rate` on `bus`, a counter in the data, in a
    thread that sleeps between sends."""

    def __init__(self, bus, arb, rate, burst=1):
        self.bus, self.arb, self.rate, self.burst = bus, arb, rate, burst
        self.sent = self.failed = 0
        self.stop_ev = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        import can
        nxt, n = time.perf_counter(), 0
        while not self.stop_ev.is_set():
            for _ in range(self.burst):
                msg = can.Message(arbitration_id=self.arb, is_extended_id=True,
                                  data=stream_data(n))
                try:
                    self.bus.send(msg, timeout=0.05)
                    self.sent += 1
                except Exception:                          # noqa: BLE001
                    self.failed += 1
                n = (n + 1) & 0xFFFFFFFF
            nxt += self.burst / self.rate
            self.stop_ev.wait(max(0.0, nxt - time.perf_counter()))

    def stop(self):
        self.stop_ev.set()
        self.t.join(3.0)


class Drain(object):
    """Reads and drops what `bus` receives (an acknowledger's receive queue
    kept empty), counting frames and error frames."""

    def __init__(self, bus):
        self.bus, self.frames, self.errors = bus, 0, 0
        self.stop_ev = threading.Event()
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        while not self.stop_ev.is_set():
            try:
                m = self.bus.recv(timeout=0.05)
            except Exception:                              # noqa: BLE001
                time.sleep(0.01)
                continue
            if m is None:
                continue
            if m.is_error_frame:
                self.errors += 1
            else:
                self.frames += 1

    def stop(self):
        self.stop_ev.set()
        self.t.join(3.0)


def run_boots(run, tap, kvaser_link, ack, n, faults):
    """n resets with the Kvaser up (ack) or down. -> marks."""
    t0 = time.time()
    try:
        run.note("kvaser link (%s): %s" % ("acknowledging" if ack else "down",
                                           kvaser_link.set_link(ack)))
    except kvaser_link.LinkError as e:
        faults.append(kvaser_link.link_void(e, t0, time.time()))
        raise _Stop()
    time.sleep(1.0)
    marks = []
    for i in range(n):
        prev = tap.reset_host_t
        tap.reset_board()
        end = time.perf_counter() + 5.0
        while tap.reset_host_t == prev and time.perf_counter() < end:
            time.sleep(0.01)
        if tap.reset_host_t != prev:
            marks.append(("boot %d" % (i + 1), tap.reset_host_t))
        time.sleep(BOOT_S)
    return marks


def run_busoff_veh(run, kvaser_link, a, faults):
    """The vehicle-side bus-off bursts. -> (w0, w1)."""
    import adapter_roles
    import bench_mcp_reset as MR
    chg = pc = kv = st = dr = cdr = None
    arb = STREAM_ID["busoff-veh"]
    t0 = time.time()
    try:
        chg = MR.open_innomaker(500000)[0]
        cdr = Drain(chg)                   # its echoes read, or its sends stall
        pc = adapter_roles.pcanfd_report(500000, auto_reset=True)
        dr = Drain(pc)
        st = Stream(chg, arb, 1000.0, burst=8)
        try:
            run.note("kvaser link (error source): %s"
                     % kvaser_link.set_link(True, bitrate=ERR_RATE, restart_ms=100))
        except kvaser_link.LinkError as e:
            faults.append(kvaser_link.link_void(e, t0, time.time()))
            raise _Stop()
        kv = kvaser_link.open_bus(receive_own_messages=False, error_frames=False)
        time.sleep(2.0)
        w0 = time.perf_counter()
        tot = [0, 0]
        for _ in range(a.busoff_n):
            s, r = burst_send(kv, BURST_S)
            tot[0] += s
            tot[1] += r
            time.sleep(QUIET_S)
        w1 = time.perf_counter()
        run.note("busoff-veh: Kvaser at %d: %d sent, %d refused in %d bursts of %.1f s; "
                 "charger stream 0x%08X %d sent, %d failed; PCAN (acknowledging) read %d "
                 "frames, %d error frames" % (
                     ERR_RATE, tot[0], tot[1], a.busoff_n, BURST_S, arb, st.sent,
                     st.failed, dr.frames, dr.errors))
        return w0, w1
    finally:
        for x in (st, dr, cdr):
            if x is not None:
                x.stop()
        for b in (kv, chg, pc):
            if b is not None:
                try:
                    b.shutdown()
                except Exception:                          # noqa: BLE001
                    pass


def run_busoff_chg(run, kvaser_link, a, faults):
    """The charger-side bus-off bursts. -> (w0, w1)."""
    import adapter_roles
    import bench_mcp_reset as MR
    pc = st = chg = dr = None
    arb = STREAM_ID["busoff-chg"]
    t0 = time.time()
    try:
        try:
            run.note("kvaser link (acknowledging): %s" % kvaser_link.set_link(True))
        except kvaser_link.LinkError as e:
            faults.append(kvaser_link.link_void(e, t0, time.time()))
            raise _Stop()
        pc = adapter_roles.pcanfd_report(500000, auto_reset=True)
        st = Stream(pc, arb, 2000.0)
        chg = MR.open_innomaker(500000)[0]
        dr = Drain(chg)                    # acknowledges; its echoes read
        time.sleep(2.0)
        w0 = time.perf_counter()
        tot, acked = [0, 0], [0, 0]
        for _ in range(a.busoff_n):
            dr.stop()
            acked[0] += dr.frames
            acked[1] += dr.errors
            chg.shutdown()
            chg = dr = None
            chg = MR.open_innomaker(ERR_RATE)[0]
            dr = Drain(chg)
            s, r = burst_send(chg, BURST_S)
            tot[0] += s
            tot[1] += r
            dr.stop()
            chg.shutdown()
            chg = dr = None
            chg = MR.open_innomaker(500000)[0]
            dr = Drain(chg)
            time.sleep(QUIET_S)
        w1 = time.perf_counter()
        run.note("busoff-chg: Innomaker at %d: %d sent, %d refused in %d bursts of %.1f s; "
                 "at 500k it read %d frames, %d error frames; identifier 0x%08X %d sent, "
                 "%d failed" % (ERR_RATE, tot[0], tot[1], a.busoff_n, BURST_S, acked[0],
                                acked[1], arb, st.sent, st.failed))
        return w0, w1
    finally:
        for x in (st, dr):
            if x is not None:
                x.stop()
        for b in (chg, pc):
            if b is not None:
                try:
                    b.shutdown()
                except Exception:                          # noqa: BLE001
                    pass


def run_switch_control(run, kvaser_link, a, faults):
    """bench_switch_loss's schedule, then the control. -> (sched dict)."""
    import multiprocessing as mp
    import bench_hold12 as H
    import bench_switch_loss as SL
    t0 = time.time()
    try:
        run.note("kvaser link (acknowledging): %s" % kvaser_link.set_link(True))
    except kvaser_link.LinkError as e:
        faults.append(kvaser_link.link_void(e, t0, time.time()))
        raise _Stop()
    switch_s = a.cycles * (ON_S + OFF_S)
    total = 1.0 + switch_s + a.control_s + 2.0
    ctx = mp.get_context("spawn")
    go, done = ctx.Event(), ctx.Event()
    fgo, fready, fstop = ctx.Event(), ctx.Event(), ctx.Event()
    rows_path = os.path.join(a.out, "switch_charger_rows.txt")
    sent_path = os.path.join(a.out, "switch_identifier_sent.json")
    pf = ctx.Process(target=SL.proc_filler_sched, args=(
        fgo, fready, rows_path, a.cycles, ON_S, OFF_S, a.control_s, fstop))
    pv = ctx.Process(target=H.proc_identifier, args=(go, done, sent_path, total))
    pf.start()
    pv.start()
    if not fready.wait(30):
        faults.append("the filler's process was not ready within 30 s (exit code %s)"
                      % pf.exitcode)
        for x in (pf, pv):
            x.terminate()
            x.join(10)
        raise _Stop()
    go.set()
    time.sleep(1.0)
    fgo.set()
    done.wait(total + 60)
    fstop.set()
    pf.join(120)
    pv.join(30)
    with open(rows_path, encoding="utf-8") as f:
        sched = json.loads(f.readline().split("SCHEDULE ", 1)[1])
    try:
        sent = json.load(open(sent_path, encoding="utf-8"))
    except (OSError, ValueError) as e:
        faults.append("the identifier's summary was not written: %s" % e)
        raise _Stop()
    run.note("identifier sender: sent %s, errors %s, reader %s"
             % (sent.get("sent"), sent.get("errs"), sent.get("reader")))
    if sent.get("reader"):
        faults.append("identifier sender: %s" % sent["reader"])
    return sched


def bench(a):
    import bench_boot_reset_fixture as brf
    import bench_restart_stop as RS
    import diag_cadence
    import kvaser_link
    import run_scenario as R
    brf.need_slice("bench.slice")
    cases = [c.strip() for c in a.cases.split(",") if c.strip()]
    bad = [c for c in cases if c not in CASES]
    if bad:
        raise SystemExit("bench_loop_pass: unknown case(s) %s; known %s" % (bad, CASES))
    run = brf.Run(a.out)
    run.note("bench_loop_pass run %s; cases %s%s" % (
        time.strftime("%Y-%m-%d %H:%M:%S %z"), ",".join(cases),
        "; PROBE: no flash, no build check, no restore (not a measurement of the "
        "looptime image)" if a.no_flash else ""))
    esp = None if a.no_flash else brf.esptool_base(a)
    want = None
    if not a.no_flash:
        for d in (a.image, a.restore):
            pth = os.path.join(os.path.abspath(d), "flasher_args.json")
            run.note("%s sha256 %s" % (pth, brf.sha256(pth)))
        want = build_id(os.path.abspath(a.image))
        run.note("looptime image build id %s" % want)
    faults, results, tap = [], [], None
    win = {}
    try:
        if not a.no_flash and not RS.flash(run, esp, a.port, a.baud,
                                           os.path.abspath(a.image), erase=False):
            faults.append("the looptime image was not flashed")
            raise _Stop()
        tap = R.SerialTap(a.port, 115200, os.path.join(a.out, "serial.txt"))
        tap.start()
        time.sleep(3.0)
        prev = tap.reset_host_t
        tap.reset_board()                  # a known start: a fresh boot
        time.sleep(BOOT_S)
        for c in cases:
            run.note("case %s starts" % c)
            if c in ("boot-ack", "boot-noack"):
                win[c] = run_boots(run, tap, kvaser_link, c == "boot-ack", a.boots, faults)
            elif c == "busoff-veh":
                win[c] = run_busoff_veh(run, kvaser_link, a, faults)
            elif c == "busoff-chg":
                win[c] = run_busoff_chg(run, kvaser_link, a, faults)
            elif c == "switch":
                win[c] = run_switch_control(run, kvaser_link, a, faults)
            time.sleep(3.0)
        del prev
    except _Stop:
        pass
    except Exception as e:                                 # noqa: BLE001
        faults.append("stopped: %s: %s" % (type(e).__name__, e))
    finally:
        if tap is not None:
            tap.stop()
        try:
            run.note("kvaser link at the end: %s" % kvaser_link.set_link(False))
        except Exception as e:                             # noqa: BLE001
            run.note("kvaser link at the end: not brought down: %s" % e)
        if not a.no_flash:
            if not RS.flash(run, esp, a.port, a.baud, os.path.abspath(a.restore), erase=True):
                faults.append("the restore image was not flashed")
    p = parse(diag_cadence.read_stamped(tap.stamped_path)) if tap is not None else None
    if p is not None and not a.no_flash:
        f = image_fault(p, want)
        if f:
            faults.append(f)
    if p is not None:
        if p["ltb"]:
            run.note("looptime build lines: %d; cost_ns %s" % (
                len(p["ltb"]), sorted(set(b[2] for b in p["ltb"]))))
        for c in cases:
            if c not in win:
                continue
            if c in ("boot-ack", "boot-noack"):
                s, rows, bf = boot_case(c, p, win[c], 4 if c == "boot-ack" else 0)
                for r in rows:
                    run.note("  " + r)
                faults += bf
                results.append("MEASURED %s" % s["text"])
            elif c in ("busoff-veh", "busoff-chg"):
                col, cause = BUSOFF_COL[c]
                s = busoff_case(c, p, win[c][0], win[c][1] + 1.5, col, cause)
                results.append(("MEASURED %s" if s["shown"] else "NOT SHOWN %s") % s["text"])
            elif c == "switch":
                sc = win[c]
                w0, w1 = sc["starts"][0] - 0.5, sc["control"][0] - 0.2
                results.append("MEASURED %s" % switch_case(p, w0, w1)["text"])
                results.append(fallback_note(p, w0, sc["control"][1])[0])
                ct = control_case(p, sc["control"][0] + REVERT_S, sc["control"][1])
                for part in ct["parts"]:
                    run.note("  " + part["text"])
                results.append("MEASURED %s" % ct["text"])
    for r in results:
        run.note(r)
    for f in faults:
        run.note("VOID  %s" % f)
    result = "VOID" if faults else ("PROBE" if a.no_flash else "MEASURED")
    run.note("RESULT: %s" % result)
    run.write()
    return 3 if faults else 0


# ---- self-test ----------------------------------------------------------------
def _lt(h, t, gap, gcause="-", pas=None, cause="-", bgap=None, bcause="-", setup=40000):
    return (h, "looptime t=%d n=1000 pass_us=%d cause=%s gap_us=%d gap_cause=%s "
               "boot_pass_us=%d boot_cause=%s boot_gap_us=%d boot_gap_cause=%s "
               "setup_us=%d cost_ns=120" % (t, gap - 5 if pas is None else pas, cause, gap,
                                            gcause, gap - 5 if pas is None else pas, cause,
                                            gap if bgap is None else bgap, bcause, setup))


def _boot(t0, rnd, setup=40000, renum=True, gaps=(900, 2100, 800), bgap=2300):
    """One boot's stamped lines from reset time t0."""
    out = [(t0 + 0.0005, "# RESET SENT host=%.6f" % t0)]
    if renum:
        out += [(t0 + 0.3, "# SERIAL LOST: x"), (t0 + 0.9, "# SERIAL BACK gap=0.6 s")]
    out += [(t0 + 1.0, "rst:0x15 (USB_UART_CHIP_RESET),boot:0x28 (SPI_FAST_FLASH_BOOT)"),
            (t0 + 1.2, "looptime build: setup_us=%d cost_ns=120 (per pass, 1000 passes)" % setup)]
    for i, g in enumerate(gaps):
        out.append(_lt(t0 + 2.2 + i, 1000 * (i + 1), g, bgap=bgap, bcause="status"))
    out.append((t0 + 5.3, "  MODE veh=listen-only core wants listen-only | switches=1 "
                          "refused=0 suppressed=0 | held bridged=0 own=0 fallbacks=0 | "
                          "round=%d/4 in 682us | boot=12045us" % rnd))
    out.append((t0 + 5.3, "diag st=PASSTHROUGH trip=0 flags=0xc0 build=1a2b3c4d schema=5"))
    return out


def _loss(h, voff, coff):
    return (h, "  LOSS veh(rx=0 tx=0 err=0 off=%d peak=2) chg(rx=2 tx=0 err=0 off=%d "
               "ring=0/0) bridge=0 emit=0" % (voff, coff))


def _mode(h, sw, fb):
    return (h, "  MODE veh=normal core wants normal | switches=%d refused=0 suppressed=0 | "
               "held bridged=0 own=0 fallbacks=%d | round=4/4 in 682us" % (sw, fb))


def self_test():
    fails = []

    def ok(cond, what):
        print(("  ok  " if cond else "FAIL  ") + what)
        if not cond:
            fails.append(what)

    # parse: every line kind, and a line that is none of them
    st = [_lt(10.0, 5000, 1234, "diag+print", 600, "events"),
          (10.1, "looptime build: setup_us=51000 cost_ns=118 (per pass, 1000 passes)"),
          _loss(10.2, 3, 1), _mode(10.3, 7, 2),
          (10.4, "diag st=PASSTHROUGH flags=0xc0 build=deadbeef schema=5"),
          (10.5, "rst:0x15 (USB_UART_CHIP_RESET),boot:0x28"),
          (10.6, "# SERIAL LOST: device reports readiness"), (10.7, "something else")]
    p = parse(st)
    ok(len(p["lt"]) == 1 and p["lt"][0]["gap_us"] == 1234 and p["lt"][0]["gap_cause"]
       == "diag+print" and p["lt"][0]["pass_us"] == 600 and p["lt"][0]["t"] == 5000,
       "parse: a looptime line's fields")
    ok(p["ltb"] == [(10.1, 51000, 118)], "parse: the build line")
    ok(p["loss"] == [(10.2, 3, 1)], "parse: LOSS off= for each port")
    ok(p["mode"] == [(10.3, 7, 2, 4, 4)], "parse: MODE switches, fallbacks, round")
    ok(p["build"] == [(10.4, "deadbeef")] and len(p["rst"]) == 1 and len(p["marks"]) == 1,
       "parse: build id, rst: line, a mark")

    # covered: a line covers the second before it
    lt = parse([_lt(h, int(h * 1000), 100 + i) for i, h in enumerate(
        [1.0, 2.0, 3.0, 4.0, 5.0])])["lt"]
    got = [ln["h"] for ln in covered(lt, 2.0, 4.0)]
    ok(got == [3.0, 4.0], "covered: lines whose second lies in the window (%s)" % got)
    ok([ln["h"] for ln in covered(lt, 1.5, 4.5)] == [3.0, 4.0],
       "covered: a line whose second starts before the window is left out")
    # a boot in the window: its first line covers its boot from the start
    lt2 = parse([_lt(1.0, 9000, 10), _lt(2.0, 1000, 20), _lt(3.0, 2000, 30)])["lt"]
    ok([ln["h"] for ln in covered(lt2, 1.5, 3.0)] == [2.0, 3.0],
       "covered: a boot's first line counts in the window it came in")

    # largest and its cause filter
    lines = parse([_lt(1, 1, 500, "diag"), _lt(2, 2, 3000, "vbusoff+drain"),
                   _lt(3, 3, 900, "vbusoff")])["lt"]
    ok(largest(lines, "gap_us", "gap_cause")[:2] == (3000, "vbusoff+drain"),
       "largest: the longest gap and its cause")
    ok(largest(lines, "gap_us", "gap_cause", "diag")[0] == 500,
       "largest: only the lines with the cause asked")
    ok(largest(lines, "gap_us", "gap_cause", "cbusoff") is None,
       "largest: None when no line has the cause")
    ok(len(with_cause(lines, "vbusoff")) == 2, "with_cause: a cause inside a '+' list")
    ok(len(with_cause(parse([_lt(1, 1, 5, "-", 5, "vbusoffx")])["lt"], "vbusoff")) == 0,
       "with_cause: a cause's name is matched whole")

    # growth of a cumulative counter, across a boot
    rows = [(1.0, 2), (2.0, 5), (3.0, 9), (4.0, 1), (5.0, 4)]
    ok(growth(rows, 1, 1.5, 3.5) == 7, "growth: from the last value before the window")
    ok(growth(rows, 1, 1.5, 5.5) == 7 + 1 + 3, "growth: a counter that restarts at a boot")
    ok(growth(rows, 1, 6.0, 7.0) is None, "growth: None with no row in the window")
    ok(growth([(2.0, 3), (3.0, 3)], 1, 0.0, 4.0) == 0, "growth: no rise is 0")

    # boot cases
    st = _boot(100.0, 4, setup=41000, gaps=(900, 2100, 800), bgap=2300) + \
        _boot(110.0, 4, setup=43000, renum=False, gaps=(700, 600, 650), bgap=1900)
    p = parse(st)
    s, rows, bf = boot_case("boot-ack", p, [("boot 1", 100.0), ("boot 2", 110.0)], 4)
    ok(not bf and s["events"] == 2, "boot_case: two boots, no fault (%s)" % bf)
    ok(s["gap"][0] == 2100 and s["setup_max"] == 43000,
       "boot_case: the largest gap over the boots and the largest setup_us")
    ok("USB re-enumerated yes" in rows[0] and "USB re-enumerated no" in rows[1],
       "boot_case: re-enumeration read from the SERIAL marks")
    ok("rst:0x15" in rows[0] and "boot gap 2300 us (status)" in rows[0],
       "boot_case: the rst: line and the boot's largest gap")
    s, rows, bf = boot_case("boot-noack", p, [("boot 1", 100.0)], 0)
    ok(len(bf) == 1 and "round=4/4, not 0" in bf[0], "boot_case: a round not the premise is a fault")
    p2 = parse([x for x in _boot(100.0, 0) if "looptime build" not in x[1]])
    s, rows, bf = boot_case("boot-noack", p2, [("boot 1", 100.0)], 0)
    ok(len(bf) == 1 and "no looptime build line" in bf[0], "boot_case: a boot with no build line")
    p3 = parse(_boot(100.0, 0))
    s, rows, bf = boot_case("boot-noack", p3, [("boot 1", 100.0)], 0)
    ok(not bf and s["events"] == 1, "boot_case: a noack boot with round=0/4")

    # bus-off: counted from LOSS, NOT SHOWN with no rise
    st = [_loss(9.0, 2, 0), _lt(10.0, 10000, 800), _lt(11.0, 11000, 4200, "vbusoff+drain"),
          _loss(11.5, 5, 0), _lt(12.0, 12000, 900), _loss(12.5, 6, 0)]
    p = parse(st)
    s = busoff_case("busoff-veh", p, 9.5, 12.6, *BUSOFF_COL["busoff-veh"])
    ok(s["shown"] and s["events"] == 4 and s["gap"][0] == 4200 and s["cause_lines"] == 1,
       "busoff_case: bus-offs from off=, the largest gap and its cause line (%s)" % s["text"])
    s = busoff_case("busoff-chg", p, 9.5, 12.6, *BUSOFF_COL["busoff-chg"])
    ok(not s["shown"], "busoff_case: no rise of off= is NOT SHOWN")

    # the bus-off streams: extended; the vehicle one from source 0xC0 (the
    # port in normal mode, so the board transmits there), the charger one
    # not (the vehicle port in listen-only); the error bursts all-zero
    veh, chg = STREAM_ID["busoff-veh"], STREAM_ID["busoff-chg"]
    ok(0x7FF < veh <= 0x1FFFFFFF and 0x7FF < chg <= 0x1FFFFFFF,
       "bus-off streams: both identifiers are extended")
    ok(veh & 0xFF == 0xC0, "bus-off streams: the vehicle case's is from source 0xC0")
    ok(chg & 0xFF != 0xC0, "bus-off streams: the charger case's is not from source 0xC0")
    bd = burst_data()
    ok(len(bd) == 8 and not any(bd), "error bursts: all-zero data, 8 bytes")
    ok(stream_data(0x01020304) == bytearray(b"\x01\x02\x03\x04\0\0\0\0"),
       "stream data: the counter big-endian, then four zeros")

    # switches and the fallback note
    st = [_mode(9.0, 1, 0), _lt(10.0, 10000, 700, "normal+events"), _mode(10.5, 2, 0),
          _lt(11.0, 11000, 1500, "listen+drain"), _mode(11.5, 3, 0),
          _lt(12.0, 12000, 600)]
    p = parse(st)
    s = switch_case(p, 9.5, 12.5)
    ok(s["events"] == 2 and s["gap"][0] == 1500 and "1 lines with normal, their largest gap "
       "700 us" in s["text"] and "1 lines with listen" in s["text"],
       "switch_case: switches and each direction's lines (%s)" % s["text"])
    txt, shown = fallback_note(p, 9.5, 12.5)
    ok(not shown and "fallback not forced" in txt, "fallback_note: none -> not forced")
    p = parse(st + [_mode(12.2, 4, 1), _lt(12.4, 12400, 9000, "fallback+listen")])
    txt, shown = fallback_note(p, 9.5, 12.5)
    ok(shown and "1 lines with cause fallback" in txt and "9000 us" in txt,
       "fallback_note: a fallback line read with its gap")

    # control: three windows, events named
    st = [_lt(100.0 + i, 1000 * i + 1000, 500 + (300 if i == 7 else 0)) for i in range(10)]
    p = parse(st)
    s = control_case(p, 100.0, 109.0)
    ok(len(s["parts"]) == 3 and s["gap"][0] == 800 and s["events_seen"] == 0,
       "control_case: three windows, the largest gap (%s)" % s["text"])
    p = parse(st + [_lt(109.5, 99999, 100, "normal")])
    ok(control_case(p, 100.0, 110.0)["events_seen"] == 1,
       "control_case: a line with an event cause is counted")

    # the image check
    p = parse([_lt(1, 1, 100), (2, "diag st=X build=1a2b3c4d schema=5")])
    ok(image_fault(p, "1a2b3c4d") is None, "image_fault: the looptime image's build id")
    ok(image_fault(p, "00000000") is not None, "image_fault: another build id is a fault")
    ok(image_fault(parse([(2, "diag st=X build=1a2b3c4d schema=5")]), "1a2b3c4d") is not None,
       "image_fault: no looptime line is a fault")

    print("SELF-TEST %s (%d failure(s))" % ("OK" if not fails else "FAILED", len(fails)))
    return 1 if fails else 0


MUTANTS = [
    ("parse: the gap read as the pass", "                gap_us=int(g[4]), gap_cause=g[5],",
     "                gap_us=int(g[2]), gap_cause=g[5],"),
    ("covered: the window's start not judged",
     "        if prev is not None and prev[\"t\"] < ln[\"t\"] and prev[\"h\"] < w0:",
     "        if False:"),
    ("covered: a boot's first line left out",
     "        if prev is not None and prev[\"t\"] < ln[\"t\"] and prev[\"h\"] < w0:",
     "        if prev is not None and prev[\"h\"] < w0:"),
    ("largest: the smallest, not the largest", "        if best is None or ln[field] > best[0]:",
     "        if best is None or ln[field] < best[0]:"),
    ("largest: the cause filter ignored",
     "        if want is not None and want not in ln[cause_field].split(\"+\"):",
     "        if False:"),
    ("with_cause: a substring match",
     "            if want in ln[\"cause\"].split(\"+\") or want in ln[\"gap_cause\"].split(\"+\")]",
     "            if want in ln[\"cause\"] or want in ln[\"gap_cause\"]]"),
    ("growth: from the first value in the window",
     "    base = before[-1][idx] if before else inside[0][idx]", "    base = inside[0][idx]"),
    ("growth: a restart read as a drop", "        tot += v - cur if v >= cur else v",
     "        tot += v - cur"),
    ("boot_case: the round premise ignored", "        if rnd != want_round:", "        if False:"),
    ("boot_case: re-enumeration never seen",
     "            m[1].startswith(\"SERIAL LOST\") for m in mk) else \"no\"",
     "            m[1].startswith(\"SERIAL NEVER\") for m in mk) else \"no\""),
    ("boot_case: setup_us of the first boot only", "    s[\"setup_max\"] = max(setups) if setups else None",
     "    s[\"setup_max\"] = setups[0] if setups else None"),
    ("busoff_case: always shown", "    s[\"shown\"] = bool(n)", "    s[\"shown\"] = True"),
    ("busoff: the vehicle case reads the charger's count",
     "BUSOFF_COL = {\"busoff-veh\": (1, \"vbusoff\")", "BUSOFF_COL = {\"busoff-veh\": (2, \"vbusoff\")"),
    ("busoff: the charger case reads the vehicle's count",
     "\"busoff-chg\": (2, \"cbusoff\")}", "\"busoff-chg\": (1, \"cbusoff\")}"),
    ("bus-off streams: the vehicle stream not from source 0xC0",
     "STREAM_ID = {\"busoff-veh\": 0x0CFF01C0,", "STREAM_ID = {\"busoff-veh\": 0x0CFF0127,"),
    ("bus-off streams: the charger identifier from source 0xC0",
     "\"busoff-chg\": 0x1ABCDE01}", "\"busoff-chg\": 0x1ABCDEC0}"),
    ("bus-off streams: a standard identifier", "\"busoff-chg\": 0x1ABCDE01}",
     "\"busoff-chg\": 0x701}"),
    ("error bursts: data with 1 bits", "    return bytearray(8)\n",
     "    return bytearray(b\"\\xff\" * 8)\n"),
    ("stream data: little-endian counter", "n.to_bytes(4, \"big\")", "n.to_bytes(4, \"little\")"),
    ("fallback_note: always forced", "    if not lines and not n:", "    if False:"),
    ("control_case: events never counted",
     "    s[\"events_seen\"] = len(ev)", "    s[\"events_seen\"] = 0"),
    ("image_fault: the build id not checked",
     "    if want_build is not None and builds != [want_build]:", "    if False:"),
    ("image_fault: no looptime line accepted", "    if not p[\"lt\"]:", "    if False:"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(prog="bench_loop_pass.py")
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--can-fail", action="store_true",
                    help="run the self-test under each of MUTANTS")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run")
    r.add_argument("--image", help="the looptime build folder")
    r.add_argument("--restore", help="the bridge build folder flashed at the end")
    r.add_argument("--no-flash", action="store_true",
                   help="a probe on the image on the board: no flash, no build check, "
                        "no restore")
    r.add_argument("--port", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--cases", default=",".join(CASES))
    r.add_argument("--boots", type=int, default=BOOTS)
    r.add_argument("--busoff-n", type=int, default=BUSOFF_N)
    r.add_argument("--cycles", type=int, default=SW_CYCLES)
    r.add_argument("--control-s", type=float, default=CONTROL_S)
    r.add_argument("--baud", type=int, default=460800)
    r.add_argument("--esptool-argv")
    a = ap.parse_args(argv)
    if a.self_test:
        return self_test()
    if a.can_fail:
        import script_can_fail
        return script_can_fail.run(__file__, MUTANTS)
    if a.cmd == "run":
        if not a.no_flash and not (a.image and a.restore):
            ap.error("run needs --image and --restore, or --no-flash")
        return bench(a)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
