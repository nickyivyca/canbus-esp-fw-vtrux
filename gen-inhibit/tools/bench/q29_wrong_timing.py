"""Q29: how an adapter at a valid but wrong bit timing presents to the WiCAN's controller (spec 14 q12).

Gen-inhibit tester, 2026-12-07, the gen-inhibit reviewer's job Q29 (user approved 2026-12-07). A MEASUREMENT,
not verification: nothing here judges the spec, and no VERIFICATION.md entry rests on it. The question
(spec 13, trip 6's count): is each error frame on the wire counted once by the WiCAN's controller, or
several times, as with the B6 jammer? Trip 6 is read here (the latch, err_n, err_burst), never
counted: the tool holds no threshold, so spec 7's move from 10 to 200 (user, 2026-12-13, Q95)
changes nothing in it (checked 2026-12-16).

Background (reverse-it projects/vtrux/notes/plans/innomaker-bus-disturbance-bench.md, steps 2-2D, and
android-app/notes/artifacts/innomaker_bench_groups_20261129/README.md): an Innomaker (canmain, V3.4.3) in
normal mode at a valid but wrong timing destroys a sender's frames, with form errors at the CRC delimiter.

One segment (CAN1): the WiCAN, the sender, the witness and the offender. The X2 is held in ROM before
this runs (x2_hold.py), and the WiCAN is powered and on the hotspot.
  sender    the PCAN (canctl role pcanfd), canbench's CanbenchPcanBus (bus states as Linux error
            frames; it resets itself 0.1 s after a bus-off), replaying the interlock slice
            (lowid_flood_skip_bench.build_stimulus, looped) so the WiCAN can go would-be-live. Its
            timing is 80 MHz, brp 1, ntq quanta per bit, SJW 7, as the deep-dive session's groups.py:
            160 = nominal, 161 = 0.62 % slow.
  witness   the Kvaser (role kvaser), normal mode: x2_jam_cases.Witness (bus-error frames on the
            hardware clock, the kept IDs, the SocketCAN link counters every 0.25 s).
  offender  canmain (role canmain), held in libusb (kvaser_bus.innomaker_held), opened once; each
            window sets its timing by gs_usb control requests: MODE=RESET (bench_layer.gs_mode),
            BITTIMING (gs_usb's set_timing: prop, seg1, seg2, SJW, brp at 48 MHz), MODE=START
            (gs_mode, normal mode); at the window's end MODE=RESET (silent). A reader reads every
            frame it hands up. Between windows it is in RESET.
  WiCAN     reset before each window (x2_jam_cases.reset_to_off, POST /system_reboot, the hotspot
            rejoined through gi_wifi), so trip 6's history starts empty; then armed in the window's
            mode (1 OBSERVE or 4 PASSIVE; PASSIVE waits for would-be-live); its /gen_inhibit page
            read back to back throughout.

Cases (offender timing, sender ntq):
  control_nom   canmain at the kernel's sound timing (6, 7, 2, 1, 6), sender 160
  p105          canmain +1.05 % (1, 15, 2, 1, 5), sender 160
  control_slow  canmain sound, sender 161
  p166          canmain +1.05 %, sender 161 (a sender 1.66 % slower than canmain)
  sound_check   canmain sound, sender 160: the last window, so canmain's last valid timing is the sound one

Each window: reset, replay 3 s with the WiCAN in mode 0, arm, (PASSIVE: wait would-be-live up to 15 s),
LEAD_S with canmain silent, canmain started for --window-s, canmain RESET, TAIL_S, mode 0, replay stopped.

    python3.13 -B q29_wrong_timing.py run --want-sha-prefix 46f8cc4e --out <dir>
            [--cases control_nom,p105,control_slow,p166] [--modes 1,4] [--window-s 60]
    python3.13 -B q29_wrong_timing.py analyse <dir>/q29_<stamp>.json    (off the bench: the windows again)
Needs GI_OTA_SETTINGS (gi_wifi) and the bench lock held by a gen-inhibit role (kvaser_bus's guard).
Writes <out>/q29_<stamp>.json and <out>/q29_<stamp>_witness.json.gz (never overwrites).
"""
import argparse
import bisect
import collections
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

TRIP6_TEXT = "error-frame rate"          # live_jam_arm.TRIP6_TEXT: the page's trip 6 reason
KERNEL = (6, 7, 2, 1, 6)                 # prop, seg1, seg2, SJW, brp (48 MHz): canctl up canmain 500000
P105 = (1, 15, 2, 1, 5)                  # 19 tq, 505,263 bit/s: +1.05 %
CASES = {
    "control_nom": (KERNEL, 160),
    "p105": (P105, 160),
    "control_slow": (KERNEL, 161),
    "p166": (P105, 161),
    "sound_check": (KERNEL, 160),
}
MODES = {1: "OBSERVE", 4: "PASSIVE"}
LEAD_S = 5.0
TAIL_S = 5.0
DEVICE_OFF_S = 3.0
LIVE_TIMEOUT_S = 15.0
GAP_S = 0.170                            # the 2026-11-27 truck fault: about 170 ms without 0x400
MARGIN_S = 0.002                         # witness clock against host epoch (median lag ~1 ms)
STIM_IDS = (0x051, 0x054, 0x411, 0x440, 0x471, 0x592, 0x617, 0x639,
            0x5A0)                       # 0x5A0: the slice's, since spec 6.6 (Q96, 2026-12-15)
PAGE_FIELDS = ("err_n", "err_age_ms", "err_burst", "uptime_ms", "reset_reason", "would_tx",
               "decide")   # 2026-12-12: for decide_ceiling.py collect (ruling (c): run-wide)
# Linux error-frame layout (CanbenchPcanBus's bus states)
CAN_ERR_BUSOFF, CAN_ERR_RESTARTED, CAN_ERR_CNT = 0x40, 0x100, 0x200


# ------------------------------------------------------------------ analysis (no bench)

def bus_error(s):
    v = (s or {}).get("drv_bus_error")
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def reads(samples):
    """[(t_response, snap)] with a bus_error count and a request start, in response order."""
    return sorted(((t, s) for t, s in samples
                   if s is not None and bus_error(s) is not None and s.get("req_start") is not None),
                  key=lambda x: x[0])


def count_in(errs, lo, hi):
    """Error times in the open interval (lo, hi); errs sorted."""
    return max(0, bisect.bisect_left(errs, hi) - bisect.bisect_right(errs, lo))


def any_in(errs, lo, hi):
    """An error time in the closed interval [lo, hi]; errs sorted."""
    return bisect.bisect_right(errs, hi) > bisect.bisect_left(errs, lo)


def window_total(samples, errs, t_on, t_end, link=None):
    """The window's bus_error delta against its witness error frames.

    Base: the last read whose response came at or before t_on (its snapshot is before canmain started).
    End: the first read whose request started at or after t_end (its snapshot is after the window).
    Witness error frames counted between the base's response and the end's request start. link: the
    witness's SocketCAN counter samples [(t, {"bus_error": n, ...})], differenced the same way."""
    rd = reads(samples)
    errs = sorted(errs)
    base = next((x for x in reversed(rd) if x[0] <= t_on), None)
    end = next((x for x in rd if x[1]["req_start"] >= t_end), None)
    out = {"ok": False}
    if base is None or end is None:
        out["why"] = "no read before the window" if base is None else "no read after the window"
        return out
    d = bus_error(end[1]) - bus_error(base[1])
    n = count_in(errs, base[0], end[1]["req_start"])
    out.update(ok=d >= 0, base_t=base[0], end_req=end[1]["req_start"], base_bus_error=bus_error(base[1]),
               end_bus_error=bus_error(end[1]), bus_error_delta=d, witness_errors=n,
               ratio=None if n == 0 else round(d / n, 4))
    if d < 0:
        out["why"] = "bus_error fell across the window (driver re-installed)"
    lk = [(t, c) for t, c in (link or []) if isinstance(c, dict) and isinstance(c.get("bus_error"), int)]
    lb = next((x for x in reversed(lk) if x[0] <= base[0]), None)
    le = next((x for x in lk if x[0] >= end[1]["req_start"]), None)
    if lb and le:
        out["witness_link_bus_error_delta"] = le[1]["bus_error"] - lb[1]["bus_error"]
        out["witness_link_span"] = [lb[0], le[0]]
    return out


def per_read(samples, errs, t0, t1, margin=MARGIN_S):
    """Counts per error frame from consecutive page reads.

    Each read's snapshot falls somewhere between its request start and its response. For two
    consecutive reads a, b, an interval is kept only when no witness error frame falls in either
    read's uncertain span (widened by margin); then the error frames between the snapshots are
    exactly those in (a's response, b's request start), and the bus_error delta is what the
    controller counted for them. Only reads inside [t0, t1] are used."""
    rd = [x for x in reads(samples) if x[1]["req_start"] >= t0 and x[0] <= t1]
    errs = sorted(errs)
    rows, amb, fell = [], 0, 0
    for (ta, a), (tb, b) in zip(rd, rd[1:]):
        if any_in(errs, a["req_start"] - margin, ta + margin) or any_in(errs, b["req_start"] - margin, tb + margin):
            amb += 1
            continue
        d = bus_error(b) - bus_error(a)
        if d < 0:
            fell += 1
            continue
        rows.append((count_in(errs, ta + margin, b["req_start"] - margin), d))
    single = collections.Counter(d for n, d in rows if n == 1)
    zero = [d for n, d in rows if n == 0]
    multi = [(n, d) for n, d in rows if n >= 2]
    return {"intervals_kept": len(rows), "intervals_ambiguous": amb, "intervals_bus_error_fell": fell,
            "single_error_intervals": sum(single.values()),
            "counts_for_one_error_frame": {str(k): v for k, v in sorted(single.items())},
            "zero_error_intervals": len(zero), "zero_error_intervals_counted": sum(1 for d in zero if d > 0),
            "zero_error_counts": sum(zero),
            "multi_error_intervals": len(multi), "multi_errors": sum(n for n, _ in multi),
            "multi_counts": sum(d for _, d in multi)}


def trip6(samples, errs, t_on, text=TRIP6_TEXT):
    """From the first witness error frame at or after t_on to the first read showing a trip 6 latch.

    latency_s_max: the latched read's response minus the first error frame. latency_s_min: the read
    before it (not latched) started its request after the latch had not yet happened, so the latch is
    later than that request start. errors_before_latch: witness error frames from t_on up to the read
    before (lo, the latch came after them all) and up to the latched read's response (hi). Any other
    latch seen first is named."""
    errs = sorted(errs)
    i = bisect.bisect_left(errs, t_on)
    first = errs[i] if i < len(errs) else None
    rd = sorted(((t, s) for t, s in samples if s is not None), key=lambda x: x[0])
    out = {"first_error_t": first, "latched": False}
    prev = None
    for t, s in rd:
        if t < t_on:
            prev = (t, s)
            continue
        if s.get("abort_latched"):
            reason = s.get("abort_reason") or ""
            out.update(latched=True, latched_t=t, reason=reason, trip6=text in reason,
                       err_n_at_latch=s.get("err_n"), err_burst_at_latch=s.get("err_burst"))
            if first is not None:
                out["latency_s_max"] = round(t - first, 4)
                if prev is not None and prev[1].get("req_start") is not None:
                    out["latency_s_min"] = round(max(0.0, prev[1]["req_start"] - first), 4)
            lo_t = prev[1].get("req_start") if prev is not None else t_on
            out["errors_before_latch"] = {"lo": count_in(errs, t_on - 1e-9, lo_t) if lo_t else None,
                                          "hi": count_in(errs, t_on - 1e-9, t + 1e-9)}
            break
        prev = (t, s)
    burst = next((t for t, s in rd if t >= t_on and s.get("err_burst")), None)
    out["first_err_burst_read_t"] = burst
    return out


def wican_states(samples, t0, t1):
    """The WiCAN's controller over [t0, t1]: driver states seen, worst TEC and REC, error-passive
    (TEC or REC at 128 or more), bus-off seen."""
    ss = [s for t, s in samples if s is not None and t0 <= t <= t1]
    tec = [s.get("drv_tec") for s in ss if isinstance(s.get("drv_tec"), int)]
    rec = [s.get("drv_rec") for s in ss if isinstance(s.get("drv_rec"), int)]
    states = sorted({str(s.get("drv_state")) for s in ss})
    return {"reads": len(ss), "states": states, "max_tec": max(tec) if tec else None,
            "max_rec": max(rec) if rec else None,
            "error_passive_seen": any(v >= 128 for v in tec + rec),
            "bus_off_seen": "bus_off" in states,
            "err_n_max": max((s.get("err_n") for s in ss if isinstance(s.get("err_n"), int)), default=None)}


def sender_summary(serrs, t_on, t_off):
    """The sender's own error frames (t, id, data hex) over [t_on, t_off]: bus-offs, restarts, worst TEC."""
    w = [(t, a, h) for t, a, h in serrs if t_on <= t <= t_off]
    tec = [int(h[12:14], 16) for _, a, h in w if a & CAN_ERR_CNT and len(h) >= 16]
    bo = [t for t, a, _ in w if a & CAN_ERR_BUSOFF]
    return {"error_frames": len(w), "bus_offs": len(bo),
            "restarted": sum(1 for _, a, _ in w if a & CAN_ERR_RESTARTED),
            "max_tec": max(tec) if tec else None,
            "first_bus_off_s": round(bo[0] - t_on, 4) if bo else None}


def gaps(frames, ids, t0, t1, min_gap=GAP_S):
    """Gaps of min_gap or more between frames of `ids` at the witness over [t0, t1] (t0 and t1 count
    as edges, so a window with no frame is one gap)."""
    ts = sorted(t for t, a, _ in frames if a in ids and t0 <= t <= t1)
    edges = [t0] + ts + [t1]
    g = [(round(a - t0, 4), round(b - a, 4)) for a, b in zip(edges, edges[1:]) if b - a >= min_gap]
    mx = max((b - a for a, b in zip(edges, edges[1:])), default=t1 - t0)
    return {"frames": len(ts), "max_gap_ms": round(mx * 1000, 1), "gaps_ge_%dms" % int(min_gap * 1000): len(g),
            "gaps_first": g[:20]}


def analyse_window(w, frames, errs):
    """Every figure the job asks for, from one window's record and the witness's frames and errors."""
    ph = w["phases"]
    if "on" not in ph or "off" not in ph:
        return {"ok": False, "why": "the window never started canmain"}
    t_on, t_off = ph["on"], ph["off"]
    t_end = t_off + TAIL_S * 0.8
    we = sorted(t for t in errs if ph["replay_start"] - 1 <= t <= ph.get("mode0_posted", t_off) + 1)
    lead = count_in(we, ph.get("arm_posted", ph["replay_start"]), t_on)
    on_errs = count_in(we, t_on - 1e-9, t_off + 1e-9)
    a = {"witness_errors_lead": lead, "witness_errors_window": on_errs,
         "witness_errors_tail": count_in(we, t_off, t_end),
         "total": window_total(w["samples"], we, t_on, t_end, w.get("link_status")),
         "per_read": per_read(w["samples"], we, t_on - 1.0, t_end + 1.0),
         "wican": wican_states(w["samples"], t_on, t_end),
         "sender": sender_summary(w.get("sender_errs") or [], t_on, t_off),
         "gaps_0x051": gaps(frames, (0x051,), t_on, t_off),
         "gaps_any_stimulus": gaps(frames, STIM_IDS, t_on, t_off)}
    if w.get("mode") == 4:
        a["trip6"] = trip6(w["samples"], we, t_on)
    rd = reads([x for x in w["samples"] if t_on <= x[0] <= t_end])
    sp = [b[0] - x[0] for x, b in zip(rd, rd[1:])]
    a["page_read_spacing_ms"] = {"reads": len(rd), "median": round(sorted(sp)[len(sp) // 2] * 1000, 1) if sp else None,
                                 "max": round(max(sp) * 1000, 1) if sp else None}
    a["enough_errors"] = on_errs >= 30
    return a


def window_line(w):
    a = w.get("analysis") or {}
    t, pr, s = a.get("total") or {}, a.get("per_read") or {}, a.get("sender") or {}
    line = ("%s %s: witness %s err (lead %s); bus_error +%s ratio %s (link %s); one-error reads %s %s; "
            "zero-error reads counted %s/%s; sender bus-offs %s TEC %s; WiCAN %s TEC %s REC %s; "
            "0x051 max gap %s ms, >=170 ms %s" % (
                w.get("case"), MODES.get(w.get("mode")), a.get("witness_errors_window"), a.get("witness_errors_lead"),
                t.get("bus_error_delta"), t.get("ratio"), t.get("witness_link_bus_error_delta"),
                pr.get("single_error_intervals"), pr.get("counts_for_one_error_frame"),
                pr.get("zero_error_intervals_counted"), pr.get("zero_error_intervals"),
                s.get("bus_offs"), s.get("max_tec"), (a.get("wican") or {}).get("states"),
                (a.get("wican") or {}).get("max_tec"), (a.get("wican") or {}).get("max_rec"),
                (a.get("gaps_0x051") or {}).get("max_gap_ms"), (a.get("gaps_0x051") or {}).get("gaps_ge_170ms")))
    if "trip6" in a:
        tr = a["trip6"]
        line += "; latch %s %r after %s-%s s, errors before %s" % (
            tr.get("latched"), tr.get("reason"), tr.get("latency_s_min"), tr.get("latency_s_max"),
            tr.get("errors_before_latch"))
    return line


# ------------------------------------------------------------------ bench parts

def sender_timing(ntq):
    """groups.py's PCAN timing: 80 MHz, brp 1, ntq quanta, tseg2 = round(ntq / 8), SJW 7."""
    import can
    tseg2 = round(ntq * 0.125)
    return can.BitTimingFd(f_clock=80_000_000, nom_brp=1, nom_tseg1=ntq - 1 - tseg2, nom_tseg2=tseg2, nom_sjw=7,
                           data_brp=1, data_tseg1=29, data_tseg2=10, data_sjw=10)


class Sender(threading.Thread):
    """The PCAN by role, CanbenchPcanBus (bus_states="report"), replaying the stimulus looped on an absolute
    schedule. Before each send it reads what the bus has (so canbench's bus-off reset runs, and the bus
    states are kept as (epoch, id, data hex))."""

    def __init__(self, ntq, stim):
        super().__init__(daemon=True)
        import kvaser_bus as KB
        self.ntq = ntq
        self.bus = KB.pcan_bus(500000, bus_states="report", timing=sender_timing(ntq))
        self.stim, self.span = stim, stim[-1][0] + 0.01
        self.stop_flag = threading.Event()
        self.sent = self.fail = 0
        self.errs = []

    def _read(self):
        while True:
            m = self.bus.recv(timeout=0)
            if m is None:
                return
            if m.is_error_frame:
                self.errs.append((time.time(), m.arbitration_id, bytes(m.data).hex()))

    def run(self):
        import can
        p0, k = time.perf_counter(), 0
        while not self.stop_flag.is_set():
            for t, a, d in self.stim:
                if self.stop_flag.is_set():
                    break
                self._read()
                due = p0 + k * self.span + t
                while not self.stop_flag.is_set():
                    now = time.perf_counter()
                    if now >= due:
                        break
                    time.sleep(min(due - now, 0.002))
                try:
                    self.bus.send(can.Message(arbitration_id=a, data=d, is_extended_id=False), timeout=0.01)
                    self.sent += 1
                except can.CanError:
                    self.fail += 1
            k += 1

    def close(self):
        self.stop_flag.set()
        self.join(timeout=3.0)
        self._read()
        res = getattr(self.bus, "busoff_resets", None)
        self.bus.shutdown()
        return {"ntq": self.ntq, "sent": self.sent, "send_fail": self.fail, "busoff_resets": res,
                "alive_after_stop": self.is_alive()}


class Offender:
    """canmain on its held libusb role: opened once, RESET at once; start(timing) / stop() per window; a
    reader thread counts what it hands up."""

    def __init__(self, held):
        import kvaser_bus as KB
        self.bl = KB.layer()
        self.bus = held.open(500000)
        self.log = []
        self.timing = None
        self._mode(False, "reset after open")
        self.frames = self.errors = 0
        self.stop_flag = threading.Event()
        self.th = threading.Thread(target=self._read, daemon=True)
        self.th.start()

    def _mode(self, start, what):
        t0, t1 = self.bl.gs_mode(self.bus, start)
        self.log.append((time.time(), what, round((t1 - t0) * 1000, 2)))

    def _read(self):
        while not self.stop_flag.is_set():
            try:
                m = self.bus.recv(timeout=0.02)
            except Exception as e:      # noqa: BLE001  kept; the witness shows the wire
                self.log.append((time.time(), "read failed: %s: %s" % (type(e).__name__, e), None))
                time.sleep(0.05)
                continue
            if m is None:
                continue
            if m.is_error_frame:
                self.errors += 1
            else:
                self.frames += 1

    def set_timing(self, timing):
        """RESET, then BITTIMING: the controller stays off."""
        self._mode(False, "reset")
        prop, s1, s2, sjw, brp = timing
        self.bus.gs_usb.set_timing(prop, s1, s2, sjw, brp)
        self.timing = tuple(timing)
        self.log.append((time.time(), "bittiming %s" % (self.timing,), None))

    def start(self, timing):
        self.set_timing(timing)
        c0 = (self.frames, self.errors)
        self._mode(True, "start normal")
        return time.time(), c0

    def stop(self):
        self._mode(False, "reset")
        return time.time(), (self.frames, self.errors)

    def close(self):
        self.stop_flag.set()
        self.th.join(timeout=2.0)


class Poller(threading.Thread):
    """/gen_inhibit back to back: (response time, snap with req_start), x2_jam_cases.timed_page's form plus
    trip 6's history fields."""

    def __init__(self, every=0.0):
        super().__init__(daemon=True)
        self.every, self.samples = every, []
        self.stop_flag = threading.Event()

    def run(self):
        import lowid_flood_skip_bench as LF
        while not self.stop_flag.is_set():
            t0 = time.time()
            p = LF.page()
            t1 = time.time()
            s = LF.snap(p)
            if s is not None:
                s["req_start"] = t0
                for k in PAGE_FIELDS:
                    s[k] = p.get(k)
            self.samples.append((t1, s))
            if self.every:
                time.sleep(self.every)


def wait_live(timeout):
    import lowid_flood_skip_bench as LF
    t0 = time.time()
    while time.time() - t0 < timeout:
        p = LF.page()
        if p and p.get("inhibit_live"):
            return time.time()
        time.sleep(0.2)
    return None


def run_window(case, mode, a, off, wit, stim, select):
    import lowid_flood_skip_bench as LF
    import x2_jam_cases as XJ
    timing, ntq = CASES[case]
    w = {"case": case, "mode": mode, "canmain_timing": timing, "sender_ntq": ntq,
         "sender_offset_pct": round((160 / ntq - 1) * 100, 3), "window_s": a.window_s}
    w["wican_reset_before"] = XJ.reset_to_off(None, LF.page, LF.dev_post, time.time, time.sleep, select=select)
    ph = {}
    w["phases"] = ph
    if not w["wican_reset_before"]["ok"]:
        w["skipped"] = "the reset before it was not shown: %s" % w["wican_reset_before"]["why"]
        return w
    snd = Sender(ntq, stim)
    ph["replay_start"] = time.time()
    snd.start()
    pol = Poller()
    pol.start()
    link0 = len(wit.link_status)
    try:
        time.sleep(DEVICE_OFF_S)
        ph["arm_posted"] = time.time()
        w["arm_reply_ok"] = LF.dev_post("/gen_inhibit_set?mode=%d" % mode)
        if mode == 4:
            tl = wait_live(LIVE_TIMEOUT_S)
            w["would_be_live_after_s"] = None if tl is None else round(tl - ph["arm_posted"], 2)
        time.sleep(LEAD_S)
        ph["on"], w["offender_counts_on"] = off.start(timing)
        time.sleep(a.window_s)
        ph["off"], w["offender_counts_off"] = off.stop()
        time.sleep(TAIL_S)
    finally:
        try:
            off.stop()
        except Exception as e:      # noqa: BLE001  recorded; the witness shows the wire
            w["offender_stop_error"] = "%s: %s" % (type(e).__name__, e)
        ph["mode0_posted"] = time.time()
        try:
            w["mode0_reply_ok"] = LF.dev_post("/gen_inhibit_set?mode=0")
        except Exception as e:      # noqa: BLE001
            w["mode0_reply_ok"] = "%s: %s" % (type(e).__name__, e)
        time.sleep(1.0)
        pol.stop_flag.set()
        pol.join(timeout=10.0)
        w["sender"] = snd.close()
        w["sender_errs"] = snd.errs
    w["samples"] = pol.samples
    w["link_status"] = list(wit.link_status[max(0, link0 - 4):])
    return w


def run(a):
    import lowid_flood_skip_bench as LF
    import kvaser_bus as KB
    import x2_jam_cases as XJ
    import gi_wifi as GW
    cases = [c for c in a.cases.split(",") if c]
    modes = [int(m) for m in a.modes.split(",") if m]
    bad = [c for c in cases if c not in CASES] + [str(m) for m in modes if m not in MODES]
    if bad:
        print("REFUSED: unknown case or mode %s (nothing run)" % bad)
        return 2
    try:
        cfg = GW.from_env()
    except GW.Refused as e:
        print("REFUSED: the WiCAN reset rejoins the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    select = lambda: GW.select(cfg)    # noqa: E731
    p = LF.page()
    sha = ((p or {}).get("elf_sha256") or "").lower()
    if p is None or p.get("mode") != 0 or not sha.startswith(a.want_sha_prefix.lower()):
        print("REFUSED: the WiCAN must answer in mode 0 on elf_sha256 %s...; read mode %s, elf_sha256 %s"
              % (a.want_sha_prefix, (p or {}).get("mode"), sha or None))
        return 2
    stamp = time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "q29_%s.json" % stamp)
    rec = {"when": stamp, "tool": "q29_wrong_timing.py", "args": vars(a), "elf_sha256": sha,
           "page_before": {k: p.get(k) for k in ("mode", "uptime_ms", "reset_reason")},
           "cases": {c: {"canmain_timing_prop_seg1_seg2_sjw_brp": CASES[c][0], "sender_ntq_80MHz": CASES[c][1]}
                     for c in cases + ["sound_check"]},
           "stimulus": "lowid_flood_skip_bench.build_stimulus (vtrux_20260719_190019_T4 interlock slice, looped)",
           "windows": []}
    stim = LF.build_stimulus()
    rec["stimulus_frames_per_s"] = round(len(stim) / (stim[-1][0] + 0.01), 1)
    wit = XJ.Witness()
    wit.start()
    time.sleep(1.0)
    try:
        with KB.innomaker_held("canmain") as held:
            off = Offender(held)
            try:
                plan = [(c, m) for c in cases for m in modes] + [("sound_check", 1)]
                for c, m in plan:
                    w = run_window(c, m, a if c != "sound_check" else argparse.Namespace(window_s=a.sound_s),
                                   off, wit, stim, select)
                    rec["windows"].append(w)
                    if a.errtime and not w.get("skipped"):
                        w["errtime"] = errtime_after(len(rec["windows"]) - 1, w, a.out, stamp, http_get)
                    print("%s %s done%s" % (c, MODES[m], " (skipped: %s)" % w["skipped"] if w.get("skipped") else ""),
                          flush=True)
            finally:
                try:
                    off.set_timing(KERNEL)       # the last valid timing canmain is given: the sound one
                    rec["canmain_left"] = ("BITTIMING %s (the kernel's sound 500k timing) sent last, then RESET; "
                                           "handed back to socketcan by innomaker_held" % (KERNEL,))
                except Exception as e:      # noqa: BLE001
                    rec["canmain_left"] = "setting the sound timing failed: %s: %s" % (type(e).__name__, e)
                rec["offender_log"] = off.log
                rec["offender_totals"] = {"frames": off.frames, "error_frames": off.errors}
                off.close()
    finally:
        try:
            LF.dev_post("/gen_inhibit_set?mode=0")
        except Exception:
            pass
        wit.close()
        frames, errs, clock = wit.recorded()
        rec["witness_clock"] = clock
        rec["witness_not_bus_error_frames"] = wit.not_bus_errors
        rec["witness_status_error"] = wit.status_error
        wpath = os.path.join(a.out, "q29_%s_witness.json.gz" % stamp)
        XJ.save_witness(wpath, frames, errs, clock)
        rec["witness_file"] = os.path.basename(wpath)
        for w in rec["windows"]:
            if not w.get("skipped"):
                w["analysis"] = analyse_window(w, frames, errs)
                print(window_line(w), flush=True)
        rec["page_after"] = LF.snap(LF.page())
        with open(path, "x", encoding="ascii", errors="replace") as fh:
            json.dump(rec, fh, indent=1)
        print("wrote", path)
    return 0


def http_get(path, timeout=8.0):
    import urllib.request
    import lowid_flood_skip_bench as LF
    with urllib.request.urlopen("http://%s%s" % (LF.HOST, path), timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def errtime_after(k, w, out, stamp, getter):
    """--errtime (2026-12-11, trip 6's W measurement; the gen-inhibit reviewer): GET /gi_errtime once
    window k has ended (mode 0, the replay stopped) and before the next window's reset clears the
    ring. The answer goes beside the record, in errtime_events.py's fetch form ("answer"); the
    window keeps its file name and the ring's totals."""
    name = "q29_%s_errtime_%02d_%s_%s.json" % (stamp, k, w["case"], MODES.get(w["mode"], w["mode"]))
    rec = {"label": "q29 window %d %s %s" % (k, w["case"], MODES.get(w["mode"], w["mode"])),
           "t_sent": time.time(), "t_done": None, "http_status": None, "answer": None, "body": None, "error": None}
    try:
        status, body = getter("/gi_errtime")
        rec["t_done"], rec["http_status"] = time.time(), status
        try:
            rec["answer"] = json.loads(body)
        except ValueError:
            rec["body"] = body[:2000]
    except Exception as e:      # noqa: BLE001  recorded; the run goes on
        rec["error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
    with open(os.path.join(out, name), "w", encoding="ascii") as fh:
        json.dump(rec, fh, indent=1)
    ans = rec["answer"] or {}
    return {"file": name, "http_status": rec["http_status"], "isr_total": ans.get("isr_total"),
            "isr_overwritten": ans.get("isr_overwritten"), "error": rec["error"]}


def analyse(path):
    import gzip
    rec = json.load(open(path, encoding="ascii"))
    wit = json.load(gzip.open(os.path.join(os.path.dirname(path), rec["witness_file"]), "rt", encoding="ascii"))
    frames, errs = wit["frames"], wit["errs"]
    for w in rec["windows"]:
        if not w.get("skipped"):
            w["analysis"] = analyse_window(w, frames, errs)
            print(window_line(w))
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--want-sha-prefix", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--cases", default="control_nom,p105,control_slow,p166")
    r.add_argument("--modes", default="1,4")
    r.add_argument("--window-s", type=float, default=60.0)
    r.add_argument("--sound-s", type=float, default=20.0)
    r.add_argument("--errtime", action="store_true",
                   help="an errtime build: GET /gi_errtime after each window, before the next reset clears it")
    s = sub.add_parser("analyse")
    s.add_argument("record")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        return run(a)
    analyse(a.record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
