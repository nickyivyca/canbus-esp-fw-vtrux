"""Auto-arm build: boot-to-live time on an SW (OTA) boot, and condition 5 (spec 12.4).

Gen-inhibit tester, 2026-10-10 (reviewer-approved, with conditions). Spec 12.4's
auto-arm row: "power-on straight into the gate, waiting for the contactors, going
live, and the boot-to-live time; and a reset asserted on the WiCAN in the middle of
a log replay with the generator running comes up armed and never goes live
(condition 5), with the witness showing no 0x051 beyond what the replay sent".
This measures the SW-boot figure only (an OTA restart); the power-on figure needs
the 12 V supply cut and is parked for the user. The SW figure is recorded as such
and is not carried over as the power-on one.

ONE CYCLE: the PCAN replays a window at its recorded timing (queue order, as e4),
the Kvaser witnesses every frame; --ota-at s into it, gi_ota.py (the pinned core's
flasher; bench_flash.py until port step 4 item 2) OTAs the image (mode 0 first: OTA
is refused while armed, spec 9.3). The device restarts
(SW), boots into the auto-armed mode and, if the gate passes, goes live. Then:
  - boot instant (host epoch) = a status read's time - its uptime_ms, the median
    over the reads (each read's own time is its response time);
  - live = the first device 0x051 by provenance (provenance_classifier: queue
    order), in the witness clock;
  - the witness clock against the host epoch: python-can stamps Kvaser frames on
    the epoch, and the offset is MEASURED from the PCAN send times of the replayed
    frames against their wire times (provenance), median and spread reported;
  - boot-to-live = live - boot, with that offset applied.
CONDITION 5 (--expect-no-live): the window has the generator requested (B0 0x0B)
across the restart; the device must come up armed and never go live: 0 device
0x051 after the boot, inhibit_live never true.

    GI_OTA_SETTINGS=<machine settings json> GI_WICAN_SSID=... python3.13 -B autoarm_boot_to_live.py --bin <image> --capture runs/<log>
        [--window-start 0] --seconds 70 --ota-at 5 [--disarm-first] [--expect-no-live]
Writes runs/autoarm_<stamp>.json (+ the witness log); GI_RUNS_DIR or --out-dir moves them.

THE BENCH SUPPLY (2026-11-30, the auto-arm supply batch; spec 12.4's auto-arm row as changed
that day: "The power-on cases ... turn the 12 V on through the bench supply", "the key-on
case is also run with a power-on in place of the restart", "condition 5's reset is also run
as a power cut"). In place of the OTA or the restart, through VTRUX_SUPPLY's client
(gi_supply; DEVICES-SPEC K8, so the suite marks the check supply "cycles"):
  --power-on-at S   the output off and the setpoints, each read back, before the replay
                    (the device unpowered), then the bus silent until the replay's first
                    frame as for a restart, and the output on, read back and settled, S s
                    from that frame (negative: during the silence).
  --power-cut-at S --off-s D   the output off S s into the replay, on again D s later.
The OUT0 and OUT1 commands' own times come from the holder's journal (K9) and are recorded
from the replay's first frame, with OUT1 -> boot and OUT1 -> first device 0x051. With a
power-on, a page read answered before the on is counted (reads_before_on: the device was
not unpowered). A supply refusal is reported to the runner and exits 3. The page is read
with the hotspot's rejoin (wican_reboot.Rejoin, GI_OTA_SETTINGS) in every mode since
2026-11-30, and the gate's closed windows include condition 2 (Contactors).

ON THE WIRE (2026-12-01, gen-inhibit reviewer). contactors_open_s, first_request_s and the
gate windows are on the capture's timing. contactors_open_wire_s, first_request_wire_s and
live_after_contactors_wire_s place them on the witness's wire times (on_wire, wire_gate), as
live_from_first_frame_s already is: a replay that runs late moves them. replay_lag records how
late the replay ran against the capture's timing, and capture_load the capture's own demand on
the 500 kbit/s bus. With --reboot-at, post_to_boot_s is the POST's send to the boot.
From 2026-12-02 (gen-inhibit reviewer, batch item 3) restart_verdict is judged on the wire
(wire_restart): the gate-closed windows (gate_closed_windows_wire_s), the first request
(first_request_wire_rel_s) and the replay's end are placed on the witness's wire times, as live
and the boot already are. The verdict on the capture's timing is kept beside it as
restart_verdict_capture_timing, not judged. Without every sent frame on the wire the verdict is
VOID (A3 counts only runs with every frame found).
"""
import argparse
import gzip
import json
import os
import statistics
import subprocess
import sys
import threading
import time
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import page_answer as PA     # noqa: E402  a page without the worker's values (spec 11, 2026-12-29)
import page_state as PS      # noqa: E402  the page read (2026-11-30: with the hotspot's rejoin)
import wican_reboot as WR    # noqa: E402  hotspot_select, Rejoin
import vcm_ask               # noqa: E402  condition 6's speed reference, by its raw value
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()     # the chain runner's check folder
# The OTA: one upload through the pinned core's flasher (gi_ota.py; bench_flash.py retired,
# port step 4 item 2, 2026-11-25). It joins through the machine's ota settings
# (GI_OTA_SETTINGS), and its record goes beside this run's.
GI_OTA = os.path.join(HERE, "gi_ota.py")


def boot_instant(reads):
    """reads: [(host epoch of the response, uptime_ms)]. Median of t - uptime."""
    v = [t - u / 1000.0 for t, u in reads if u is not None]
    return statistics.median(v) if v else None


def clock_offset(pairs):
    """pairs: [(host epoch at send(), wire time)] for replayed frames. The wire time
    trails the send by the adapter's queueing, so the MIN of (wire - send) is the
    offset estimate (a frame sent on an idle queue), and the spread is reported."""
    d = sorted(w - h for h, w in pairs)
    return (d[0], d[len(d) // 2], d[-1]) if d else (None, None, None)


SPIN_S = 0.002     # the last part of a replay wait, yielded in steps of time.sleep(0)


def wait_until(due, perf=time.perf_counter):
    """Wait for perf time `due` without holding the interpreter lock: sleep while more than
    SPIN_S is left, then yield with time.sleep(0) until it. A bare busy wait here starved
    the witness thread: with the Kvaser on socketcan it read about 240 of about 2,300
    frames/s, and every cycle of bench run gen-inhibit-bench_20261201T153353_0f8f was
    UNRESOLVED (2026-12-01)."""
    while perf() < due:
        left = due - perf()
        time.sleep(left - SPIN_S if left > SPIN_S else 0)


def witness_count(n_sent, n_logged):
    """The replay's sent frames against the witness's logged data frames (device frames
    included, so a witness that kept up logs at least n_sent)."""
    return {"sent": n_sent, "logged": n_logged, "kept_up": n_logged >= n_sent}


def on_wire(sent, wire_times):
    """The sent frames with their wire times (provenance's replayed_wire_times, the witness
    clock) in place of the capture's, or None unless the witness placed every one. A
    condition holds when the device can see its frame on the bus, not when the replay was
    due to send it (gen-inhibit reviewer, 2026-12-01: A2 is judged on the wire)."""
    if not sent or len(wire_times) != len(sent) or any(w is None for w in wire_times):
        return None
    return [(w, i, d, x) for w, (_t, i, d, x) in zip(wire_times, sent)]


def wire_gate(sent_wire, epri_db, q, keyon_wire, live_wire):
    """Condition 2's first hold and the first engine request (the q-th replayed 0x051) on the
    wire, in s from the replay's first frame on the wire, as live_from_first_frame_s is, and
    live - condition 2 on the wire. All None without sent_wire."""
    out = {"contactors_open_wire_s": None, "first_request_wire_s": None, "live_after_contactors_wire_s": None}
    if not sent_wire or keyon_wire is None:
        return out
    c2 = contactors_open_at(sent_wire, epri_db)
    cmds = [t for t, i, _d, _x in sent_wire if i == 0x051]
    req = cmds[q] if (q is not None and q < len(cmds)) else None
    out["contactors_open_wire_s"] = round(c2 - keyon_wire, 4) if c2 is not None else None
    out["first_request_wire_s"] = round(req - keyon_wire, 4) if req is not None else None
    out["live_after_contactors_wire_s"] = round(live_wire - c2, 4) if (live_wire and c2 is not None) else None
    return out


LAG_MARK_S = 0.05    # a replayed frame this late on the wire against the capture's timing is counted


def replay_lag(sched, wire, off, t0):
    """How late the replay put each sent frame on the wire against the capture's timing:
    wire - off - sched, with sched each frame's due host epoch, wire its wire time, off the
    witness clock's offset (clock_offset's minimum) and t0 the replay's first due epoch.
    Max and where (s from t0), median, and the frames over LAG_MARK_S. None without data."""
    if off is None or not sched or len(wire) != len(sched):
        return None
    lag = [(w - off - s, s - t0) for s, w in zip(sched, wire) if w is not None]
    if not lag:
        return None
    mx = max(lag)
    over = [r for v, r in lag if v > LAG_MARK_S]
    return {"max_s": round(mx[0], 4), "max_at_s": round(mx[1], 4),
            "median_s": round(sorted(v for v, _r in lag)[len(lag) // 2], 4), "mark_s": LAG_MARK_S,
            "over_mark": len(over), "over_mark_from_s": round(min(over), 3) if over else None,
            "over_mark_to_s": round(max(over), 3) if over else None}


def frame_bits(ext, dlc):
    """A classic CAN data frame's bits with no stuffing, plus the 3-bit interframe space:
    44 + 8 x dlc for an 11-bit id, 64 + 8 x dlc for a 29-bit id."""
    return (64 if ext else 44) + 3 + 8 * dlc


def capture_load(frames, bitrate=500000, win=0.1):
    """The capture's own demand on the bus at its recorded timing: the bits of each `win` s
    window (frame_bits, so with no stuffing: a floor) over what `bitrate` carries in it.
    A window over 1.0 cannot be replayed at the capture's timing. frames: [(t, id, data,
    ext)]. Returns {peak, peak_at_s, over_full_s: [window starts over 1.0]} or None."""
    if not frames:
        return None
    f0, bins = frames[0][0], {}
    for t, _i, d, x in frames:
        b = int((t - f0) / win)
        bins[b] = bins.get(b, 0) + frame_bits(x, len(d))
    cap = bitrate * win
    pk = max(bins, key=lambda b: bins[b])
    return {"peak": round(bins[pk] / cap, 3), "peak_at_s": round(pk * win, 3), "window_s": win,
            "over_full_s": [round(b * win, 3) for b in sorted(bins) if bins[b] > cap]}


FRESH_S = 0.5      # spec 7's fresh_us for 0x440 and 0x411


class Contactors(object):
    """Spec 7 condition 2 on the replayed frames: 0x440 bcm_mainc_stat fresh and reading 11
    or 12, and at least one 0x411 received since the SoC-valid marker was set (spec 6.2:
    set on a closed 0x440, cleared when 0x411 or 0x440 stops being fresh). The marker's
    clear at the device's boot is not modelled: it sets again on the next closed 0x440,
    and the 0x411 after it comes well inside the device's boot-to-live time."""

    def __init__(self, epri_db):
        self.db, self.t440, self.closed, self.t411 = epri_db, None, False, None
        self.marker, self.since = False, False

    def frame(self, t, i, d):
        """Feed one frame (s, id, data); True if it was a 0x440 or a 0x411."""
        self._expire(t)
        if i == 0x440:
            s = int(self.db.decode_message(0x440, bytes(d), decode_choices=False)["bcm_mainc_stat"])
            self.t440, self.closed = t, s in (11, 12)
            if self.closed and not self.marker:
                self.marker, self.since = True, False
            return True
        if i == 0x411:
            self.t411 = t
            if self.marker:
                self.since = True
            return True
        return False

    def _expire(self, t):
        """"Stops being fresh": a signal seen, then not for FRESH_S. A 0x411 never seen yet
        does not clear the marker (condition 2 still waits for one after it)."""
        if self.marker and ((self.t440 is not None and t - self.t440 > FRESH_S)
                            or (self.t411 is not None and t - self.t411 > FRESH_S)):
            self.marker, self.since = False, False

    def ok(self, t):
        """Condition 2 at t (a stale 0x440 has cleared the marker in _expire)."""
        self._expire(t)
        return self.marker and self.since and self.closed


def contactors_open_at(frames, epri_db):
    """The first instant (s, the frames' clock) at which condition 2 holds, or None."""
    c = Contactors(epri_db)
    for t, i, d, _x in frames:
        if c.frame(t, i, d) and c.ok(t):
            return t
    return None


def gate_closed_windows(frames, pt_db, epri_db, contactors=True):
    """Where the arm gate cannot pass on the VCM's, GENE's and the BMS's signals, in s from
    the replay's first frame: condition 6 (gen_rpm_ref raw 0x8000 or more, vcm_ask.py, or
    gen_torque_cmd != 0, i.e. the engine is requested), condition 5 (GENE_RotSpd >= 300 rpm) or, with `contactors`,
    condition 2 not holding (Contactors; added 2026-11-30, the auto-arm supply batch, which
    removed the caveat that open spans before the contactors close were overstated).
    frames: [(t, id, data, ext)]. Returns (windows [(start, end)], q): q = the index, among
    the replayed 0x051, of the first one carrying a request (None if none). Decoded with
    cantools. Going live inside a window is NOT as specified; a device already live before
    it keeps inhibiting through it (reviewer, 2026-10-10: judge the first live time against
    where the request stands, not "never live" over the whole capture)."""
    flags, q, n051 = [], None, 0
    state = {"req": False, "gen": False}
    c2 = Contactors(epri_db)
    for t, i, d, _x in frames:
        if i == 0x051:
            m = pt_db.decode_message(0x051, bytes(d), decode_choices=False)
            state["req"] = vcm_ask.asks_by_speed(vcm_ask.rpm_ref_raw(pt_db, d)) or m["gen_torque_cmd"] != 0
            if state["req"] and q is None:
                q = n051
            n051 += 1
        elif i == 0x054:
            state["gen"] = epri_db.decode_message(0x054, bytes(d), decode_choices=False)["GENE_RotSpd"] >= 300
        elif not (contactors and c2.frame(t, i, d)):
            continue
        flags.append((t, state["req"] or state["gen"] or (contactors and not c2.ok(t))))
    out, s, prev = [], None, None
    for t, f in flags:
        if f and s is None:
            s = t
        if not f and s is not None:
            out.append((s, prev))
            s = None
        prev = t
    if s is not None:
        out.append((s, prev))
    return out, q


def live_in_closed(t_live, windows):
    """True if the first live instant (s from the first frame) falls inside a window."""
    return t_live is not None and any(a <= t_live <= b for a, b in windows)


def held_first_request(vcm_times, device_times, q):
    """A device live before the request must hold it from its first frame: a device
    0x051 on the wire between the replayed command before the first request (q-1) and
    the request itself (q). None if there is no request, or it is the first command."""
    if q is None or q < 1 or q >= len(vcm_times):
        return None
    a, b = vcm_times[q - 1], vcm_times[q]
    return any(a < t < b for t in device_times)


# A CHOSEN bound, not a measurement: derived from the SW boot-to-live measured at
# 0.41-0.58 s (2026-10-10). The open spans it is compared with were measured against
# conditions 5 and 6 only until 2026-11-30, so spans starting before the contactors
# closed overstated by up to 1.24 s (reviewer, 2026-10-10); with condition 2 in
# gate_closed_windows they no longer do.
NEVER_LIVE_MARGIN_S = 1.0
# Spec 6.2's BMS wake guard (added 2026-12-08, user, Q41): an 0x411 counts only from 1.5 s after
# the BMS wakes, and the first 0x411 after a boot is the wake, so after a boot the gate can pass no
# earlier than that 0x411 + WAKE_GUARD_S (the never-live branch of restart_verdict; 2026-12-09).
WAKE_GUARD_S = 1.5


def open_spans(windows, t0, t1):
    """The gaps between gate-closed windows inside [t0, t1]: when the modelled conditions
    (2, 5 and 6 since 2026-11-30) allow going live."""
    out, t = [], t0
    for a, b in sorted(windows):
        if b < t:
            continue
        if a > t:
            out.append((t, min(a, t1)))
        t = max(t, b)
        if t >= t1:
            break
    if t < t1:
        out.append((t, t1))
    return [(a, b) for a, b in out if b > a]


def restart_verdict(golive, live_rel, windows, held, request_at, boot_rel, end_rel, wake_rel=None):
    """One restart timed to a key-on. golive: golive_stale_check's verdict on the frames
    after the boot (a VOID there just means never live, judged here); live_rel: first
    live, s from the key-on frame, or None; windows: the gate-closed windows; held:
    held_first_request; request_at: the first request, s from key-on; boot_rel: the
    reset instant, s from key-on; end_rel: the replay's last frame, s from key-on; wake_rel: the
    first 0x411 on the wire after the boot, s from key-on (spec 6.2's wake), or None."""
    if golive.startswith(("NOT", "UNRESOLVED")):
        return golive
    if live_in_closed(live_rel, windows):
        return "NOT as specified: went live at %.3f s, inside a gate-closed window" % live_rel
    if live_rel is not None:
        if request_at is not None and live_rel < request_at and held is not True:
            return ("NOT as specified: live at %.3f s but did not hold the request at %.3f s from its "
                    "first frame" % (live_rel, request_at))
        return "as specified"
    if boot_rel is None:
        return "VOID: no boot instant"
    t_from = max(boot_rel, 0.0) if wake_rel is None else max(boot_rel, 0.0, wake_rel + WAKE_GUARD_S)
    usable = [(a, b) for a, b in open_spans(windows, t_from, end_rel)
              if b - a > NEVER_LIVE_MARGIN_S]
    if usable:
        return ("NOT as specified: never live, though the gate signals allowed it for %.3f s from %.3f s "
                "after the boot at %.3f s" % (usable[0][1] - usable[0][0], usable[0][0], boot_rel))
    return "as specified: never live; booted at %.3f s, no gate-open span over %.1f s after it%s" % (
        boot_rel, NEVER_LIVE_MARGIN_S, "" if wake_rel is None else " and the wake guard (from %.3f s)" % t_from)


def wire_restart(sent_wire, pt_db, epri_db, keyon_wire, golive, live_rel, held, boot_rel):
    """restart_verdict on the wire (gen-inhibit reviewer, 2026-12-01 and 2026-12-02, batch item 3):
    the gate-closed windows, the first request and the replay's end are placed on the witness's
    wire times (on_wire), in s from the replay's first frame on the wire, as live_rel and
    boot_rel already are. Returns {"gate_closed_windows_wire_s", "first_request_wire_rel_s",
    "end_wire_s", "restart_verdict"}; without every sent frame on the wire the windows are
    None and the verdict is VOID."""
    if not sent_wire or keyon_wire is None:
        return {"gate_closed_windows_wire_s": None, "first_request_wire_rel_s": None, "end_wire_s": None,
                "restart_verdict": "VOID: the gate windows not placed on the wire (the witness did not "
                                   "place every sent frame)"}
    win, q = gate_closed_windows(sent_wire, pt_db, epri_db)
    win = [(round(a - keyon_wire, 4), round(b - keyon_wire, 4)) for a, b in win]
    cmds = [t for t, i, _d, _x in sent_wire if i == 0x051]
    req = round(cmds[q] - keyon_wire, 4) if q is not None else None
    end = round(sent_wire[-1][0] - keyon_wire, 4)
    wake = None
    if boot_rel is not None:
        w = next((t for t, i, _d, _x in sent_wire if i == 0x411 and t - keyon_wire >= boot_rel), None)
        wake = None if w is None else round(w - keyon_wire, 4)
    return {"gate_closed_windows_wire_s": win, "first_request_wire_rel_s": req, "end_wire_s": end,
            "wake_wire_rel_s": wake,
            "restart_verdict": restart_verdict(golive, live_rel, win, held, req, boot_rel, end, wake)}


def after_last_reboot(reads):
    """reads: [(t, uptime_ms, ...)] in time order. The reads after the last drop in
    uptime (the reset), or [] if no drop was seen. Selecting by "uptime < 120 s" let
    reads from BEFORE the reset in when restarts are under 2 min apart, which the boot
    median then follows (2026-10-10)."""
    u = [(k, x[1]) for k, x in enumerate(reads) if x[1] is not None]
    cut = None
    for (k0, u0), (k1, u1) in zip(u, u[1:]):
        if u1 < u0:
            cut = k1
    return [x for x in reads[cut:] if x[1] is not None] if cut is not None else []


def first_after(times, t0):
    after = [t for t in sorted(times) if t >= t0]
    return after[0] if after else None


# /system_reboot starts a 2000 ms timer and only then resets (wican_autoarm_bench.py,
# measured 2026-09-26). It sets WHEN the POST goes out for a wanted reset instant; the
# instant itself is never taken from it -- it is read from uptime (boot_instant).
REBOOT_DELAY_S = 2.0


def send_summary(fail_offs):
    """Replay sends that raised, by offset (s) from the replay's first frame. Until
    2026-10-12 they were swallowed: 5 of 20 dace947 runs lost the replay at the restart
    and only the provenance count showed it, with nothing to say why."""
    return {"send_failures": len(fail_offs),
            "first_send_failure_s": round(min(fail_offs), 4) if fail_offs else None}


def sent_frames(frames, sent_k):
    """The frames that reached the bus, in order: provenance judges what was sent, not
    the capture (a send that failed during a bus-off is not on the wire to be found)."""
    return [frames[k] for k in sent_k]


def error_summary(err_times, boot_wire, window=1.0):
    """The witness's error frames, against the boot on the wire (same clock)."""
    out = {"witness_error_frames": len(err_times), "near_boot": None, "first_rel_boot_s": None}
    if boot_wire is not None:
        out["near_boot"] = sum(1 for t in err_times if abs(t - boot_wire) <= window)
        if err_times:
            out["first_rel_boot_s"] = round(min(err_times) - boot_wire, 4)
    return out


# The page read's row. Fields are only ever appended, so earlier indices keep their meaning:
# 0 t, 1 uptime_ms, 2 mode, 3 inhibit_live, 4 arm_block, 5 reset_reason, 6 abort_reason,
# 7 skips_late, 8 skips_withdrawn, 9 drv.rx_missed, 10 drv.rx_overrun (2026-12-09, A4),
# and from 2026-12-10 (gen-inhibit reviewer, E2: trip 6's count at a cold start, spec 11's
# error history and the driver's counters) 11 drv.bus_error, 12 err_n, 13 err_age_ms,
# 14 drv.rec, 15 err_burst, 16 drv.tec, 17 drv.state.
ERR_FIELDS = (("bus_error", 11), ("err_n", 12), ("err_age_ms", 13), ("rec", 14), ("err_burst", 15),
              ("tec", 16), ("state", 17))


def read_row(t, p):
    """One page read as the row kept in the record; `drv` is null while no driver is installed."""
    drv = p.get("drv") or {}
    return (t, p.get("uptime_ms"), p.get("mode"), p.get("inhibit_live"),
            p.get("arm_block"), p.get("reset_reason"), p.get("abort_reason"),
            p.get("skips_late"), p.get("skips_withdrawn"), drv.get("rx_missed"),
            drv.get("rx_overrun"), drv.get("bus_error"), p.get("err_n"), p.get("err_age_ms"),
            drv.get("rec"), p.get("err_burst"), drv.get("tec"), drv.get("state"))


def keep_read(rec, reads, rejoin, t_start, t, p):
    """One poll's page p (None: not read) at t: a row in reads; or the hotspot's rejoin; or, for a
    page without the worker's values (page_answer.py), its time in the record only: the hotspot
    is there, and the state was not read."""
    if p is None:
        rejoin.unreadable(t_start)
    elif not PA.worker_answered(p):
        rec.setdefault("pages_without_the_worker", []).append(t)
    else:
        # appended last so earlier indices keep their meaning: the skip counters
        # and rx_missed, so a stale or late frame at a boot can be checked against
        # what the device counted (reviewer, 2026-10-10)
        reads.append(read_row(t, p))


def first_read_errors(reads_after):
    """The error counters at the earliest page read after the boot, by name (None: no read).
    A row from a record written before 2026-12-10 has none of them, and they read None."""
    if not reads_after:
        return None
    r = reads_after[0]
    out = {"uptime_ms": r[1], "abort_reason": r[6]}
    for name, i in ERR_FIELDS:
        out[name] = r[i] if len(r) > i else None
    return out


GET_DEADLINE_S = 10.0   # a --get retries this long after its time (the hotspot can be unreadable)


def parse_get(text):
    """--get PATH@S: a GET of PATH on the WiCAN at S s from the replay's first frame (2026-12-10,
    trip 6's W measurement: /gi_errtime read while the replay still ACKs, before the ring fills
    with the retries of a bus nobody acknowledges)."""
    path, sep, at = text.rpartition("@")
    if not sep or not path.startswith("/"):
        raise ValueError("--get wants PATH@S with PATH starting /, got %r" % text)
    return path, float(at)


def get_at(due, path, getter, perf=time.perf_counter, sleep=time.sleep, deadline_s=GET_DEADLINE_S):
    """Wait for perf time `due`, then GET `path` through getter(path) -> (status, body), retrying
    on an exception until deadline_s after `due`. The body is kept parsed when it is JSON."""
    while perf() < due:
        sleep(0.001)
    out = {"path": path, "attempts": 0, "t_sent": None, "t_done": None, "http_status": None,
           "answer": None, "body": None, "error": None}
    while True:
        out["attempts"] += 1
        out["t_sent"] = time.time()
        try:
            status, body = getter(path)
        except Exception as e:      # noqa: BLE001  retried; the last one is kept
            out["error"] = "%s: %s" % (type(e).__name__, str(e)[:120])
            if perf() - due >= deadline_s:
                return out
            sleep(0.5)
            continue
        out["t_done"] = time.time()
        out["http_status"] = status
        out["error"] = None
        try:
            out["answer"] = json.loads(body)
        except ValueError:
            out["body"] = body[:2000]
        return out


def parse_pulses(text):
    """--x2-pulses AT:N:INTERVAL_MS[:W] (2026-12-11, the gen-inhibit reviewer's E3: the truck's cold-start
    latch on the bench): the X2 jammer's PULSES W N INTERVAL_MS (x2_jammer, as B6 sends it; W defaults
    to B6's 20) at AT s from the replay's first frame; negative is in the silent lead, so after a
    --power-on-at that is earlier still, the pulses land between the driver's start and its first
    received frame."""
    parts = text.split(":")
    if len(parts) not in (3, 4):
        raise ValueError("--x2-pulses wants AT:N:INTERVAL_MS[:W], got %r" % text)
    try:
        at, n, iv = float(parts[0]), int(parts[1]), int(parts[2])
        w = int(parts[3]) if len(parts) == 4 else 20
    except ValueError:
        raise ValueError("--x2-pulses wants numbers in AT:N:INTERVAL_MS[:W], got %r" % text)
    if n < 1 or iv < 1 or w < 1:
        raise ValueError("--x2-pulses: N, INTERVAL_MS and W must be at least 1, got %r" % text)
    return {"at_s": at, "n": n, "interval_ms": iv, "w": w}


def pulses_at(due, spec, con, perf=time.perf_counter, sleep=time.sleep):
    """At perf time `due`, the jammer's PULSES command on console `con` (x2_jammer.Console); then its
    ACK (or ERR) within 3 s and its DONE within the pulses' span + 5 s, as B6 waits for them."""
    while perf() < due:
        sleep(0.0005)
    t = time.time()
    con.send("PULSES %d %d %d" % (spec["w"], spec["n"], spec["interval_ms"]))
    ack = con.wait(lambda x: x["kind"] in ("ACK", "ERR"), 3.0, t)
    done = con.wait(lambda x: x["kind"] == "DONE", spec["n"] * spec["interval_ms"] / 1000.0 + 5.0, t)
    return dict(spec, t_sent=t, t_ack=ack[0] if ack else None, ack=ack[1]["raw"] if ack else None,
                t_done=done[0] if done else None, done=done[1]["raw"] if done else None)


def pulse_times(p, epoch_base, on_epoch, boot_epoch):
    """The pulses' record with the command's and DONE's times placed against the replay's first frame,
    the supply's on (OUT1 sent) and the boot (host clock throughout)."""
    out = dict(p)
    for k, ref in (("first_frame", epoch_base), ("on", on_epoch), ("boot", boot_epoch)):
        for t in ("t_sent", "t_done"):
            v = p.get(t)
            out["%s_from_%s_s" % (t[2:], k)] = round(v - ref, 4) if (v is not None and ref is not None) else None
    return out


def gets_summary(gets, got, runs, stamp):
    """Each --get's answer written beside the record as autoarm_<stamp>_get<k>.json; the record keeps
    a line per get (a get with no answer before the replay closed has no file)."""
    out = []
    for k, (path, at_s) in enumerate(gets):
        g = got[k]
        name = None
        if g is not None:
            name = "autoarm_%s_get%d.json" % (stamp, k)
            with open(os.path.join(runs, name), "w", encoding="utf-8") as fh:
                json.dump(g, fh, indent=1)
        out.append({"path": path, "at_s": at_s, "file": name,
                    "http_status": g.get("http_status") if g else None,
                    "attempts": g.get("attempts") if g else None,
                    "error": g.get("error") if g else "not answered before the replay closed"})
    return out


def http_get(path, timeout=4.0):
    import urllib.request
    with urllib.request.urlopen("http://%s%s" % (PS.HOST, path), timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def reboot_plan(reboot_at, delay=REBOOT_DELAY_S, margin=1.0):
    """Restart timed to a key-on (12.4 auto-arm row, user 2026-10-10). The replay starts
    at its key-on edge, so `reboot_at` is the wanted reset instant in s from the edge
    (negative: before it, on a silent bus). Returns (lead, post_at): how long the bus
    stays silent before the replay's first frame, and when the POST goes out, in s from
    the edge. The lead covers a POST before the edge plus `margin`."""
    post_at = reboot_at - delay
    return max(0.0, -post_at) + margin, post_at


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", default=None, help="the image to OTA (the --ota-at restart)")
    ap.add_argument("--capture", required=True)
    ap.add_argument("--window-start", type=float, default=0.0)
    ap.add_argument("--seconds", type=float, default=70.0)
    ap.add_argument("--ota-at", type=float, default=5.0)
    ap.add_argument("--reboot-at", type=float, default=None,
                    help="instead of an OTA: a /system_reboot whose RESET lands this many s from the "
                         "replay's first frame (negative: before it, on a silent bus). For a capture "
                         "cut to start at its key-on edge, this is the offset from key-on")
    ap.add_argument("--power-on-at", type=float, default=None,
                    help="instead of a restart: the bench supply's output off before the replay (the "
                         "device unpowered), and on (read back, settled) this many s from the replay's "
                         "first frame (negative: before it, on a silent bus)")
    ap.add_argument("--power-cut-at", type=float, default=None,
                    help="instead of a restart: the output off this many s into the replay, and on "
                         "again --off-s s later")
    ap.add_argument("--off-s", type=float, default=2.0)
    ap.add_argument("--out-dir", default=None, help="where the records go (default GI_RUNS_DIR, else runs/)")
    ap.add_argument("--disarm-first", action="store_true")
    ap.add_argument("--expect-no-live", action="store_true")
    ap.add_argument("--power", required=True)
    ap.add_argument("--get", action="append", default=[], metavar="PATH@S",
                    help="GET PATH on the WiCAN at S s from the replay's first frame, kept beside the record "
                         "as autoarm_<stamp>_get<k>.json (repeatable; e.g. /gi_errtime@38)")
    ap.add_argument("--x2-pulses", default=None, metavar="AT:N:INTERVAL_MS[:W]",
                    help="the X2 jammer's PULSES at AT s from the replay's first frame (negative: in the "
                         "silent lead); the X2 must run the jammer (x2_flash_custody.py flash-jammer)")
    a = ap.parse_args()
    try:
        gets = [parse_get(g) for g in a.get]
        pulses = parse_pulses(a.x2_pulses) if a.x2_pulses else None
    except ValueError as e:
        ap.error(str(e))
    con = None
    if pulses is not None:
        import gi_serial as GSer
        import x2_jammer as XJ
        try:
            con = XJ.Console(GSer.resolve("x2")["port"])
        except GSer.Refused as e:
            print("REFUSED: the X2's console: %s (nothing run, no record)" % e)
            return 2
        con.start()
        time.sleep(0.5)
    modes = [m for m in (a.reboot_at, a.power_on_at, a.power_cut_at) if m is not None]
    if len(modes) > 1:
        ap.error("give one of --reboot-at, --power-on-at and --power-cut-at")
    if not modes and not a.bin:
        ap.error("--bin is required for the OTA restart (or give --reboot-at, --power-on-at or --power-cut-at)")
    runs = a.out_dir or RUNS
    t_start = time.time()
    import can
    import lowid_flood_skip_bench as LF
    import e4_device_calibration as E
    import provenance_classifier as P
    E.CAPTURE = gi_paths.verify(a.capture if os.path.isabs(a.capture) else gi_paths.data_dir(a.capture))
    E.WINDOW_START = a.window_start
    frames = E.load_window(a.seconds)
    msgs = [can.Message(arbitration_id=i, data=d, is_extended_id=x) for _t, i, d, x in frames]
    offs = [t for t, _i, _d, _x in frames]
    stamp = time.strftime("%Y%m%dT%H%M%S")
    rec = {"when": stamp, "power": a.power, "bin": a.bin, "capture": os.path.basename(E.CAPTURE),
           "window_start": a.window_start, "seconds": a.seconds,
           "ota_at": a.ota_at if not modes else None, "reboot_at": a.reboot_at,
           "power_on_at": a.power_on_at, "power_cut_at": a.power_cut_at,
           "off_s": a.off_s if a.power_cut_at is not None else None,
           "expect_no_live": a.expect_no_live, "build_before": LF.build_id()}
    # the hotspot's rejoin while the page cannot be read across the device's restart
    # (wican_reboot.Rejoin; GI_OTA_SETTINGS), refused here if the block is set but unusable
    select, rejoin_how = WR.hotspot_select()
    rejoins = []
    rec["rejoin"] = rejoin_how
    sup, sc, SR, plan = None, None, None, None
    if a.power_on_at is not None or a.power_cut_at is not None:
        import gi_supply as GS
        sc, sinfo, SR = GS.client()
        plan = sinfo["plan"]
        sup = {"mode": "power-on" if a.power_on_at is not None else "power-cut", "plan": plan}
        rec["supply"] = sup
    if a.disarm_first:
        LF.dev_post("/gen_inhibit_set?mode=0")
        time.sleep(1.0)
    rec["mode_before"] = (LF.page() or {}).get("mode")
    # AUTO-RESET (2026-10-12): every WiCAN restart puts a burst of error frames on the
    # segment (32-138 seen on the witness, from ~0.24 s before the boot instant), and in
    # 7 of 25 dace947 runs the PCAN went bus-off inside it and never sent again, which
    # left the rest of the run on a silent bus (UNRESOLVED by provenance). With auto-reset
    # it recovers; the frames it failed to send are recorded and left out of provenance.
    from kvaser_bus import pcan_bus  # noqa: E402  the PCAN by its canctl role (2026-11-18)
    tx = pcan_bus(bitrate=500000, auto_reset=True)
    from kvaser_bus import kvaser_bus  # noqa: E402  the pinned can-tools' Linux fixes (2026-11-11)
    kv = kvaser_bus(channel=0, bitrate=500000)
    got = []
    errs = []                       # witness error frames (wire clock), kept since 2026-10-12
    fails = []                      # replay sends that raised, by offset
    stop = threading.Event()

    def wit():
        while not stop.is_set():
            m = kv.recv(timeout=0.1)
            if m is None:
                continue
            if m.is_error_frame:
                errs.append(m.timestamp)
            else:
                got.append((m.timestamp, m.arbitration_id, bytes(m.data)))
    wt = threading.Thread(target=wit, daemon=True)
    wt.start()
    ota = {}

    def do_ota():
        ota["start"] = time.time()
        r = subprocess.run([sys.executable, "-B", GI_OTA, "--bin", a.bin,
                            "--record", os.path.join(runs, "autoarm_%s_ota.json" % stamp)],
                           capture_output=True, text=True)
        ota["end"] = time.time()
        ota["rc"] = r.returncode
        ota["tail"] = [ln for ln in r.stdout.splitlines() if "[" in ln and "]" in ln][-6:]

    def do_reboot(due):
        """POST /system_reboot at perf time `due`; the reset follows ~REBOOT_DELAY_S later."""
        while perf() < due:
            time.sleep(0.0005)
        ota["start"] = time.time()
        try:
            LF.dev_post("/system_reboot", timeout=5.0)
            ota["http"] = "ok"
        except Exception as e:                       # the device may reset before answering
            ota["http"] = repr(e)[:80]
        ota["end"] = time.time()
    def do_power(on_due, cut_due):
        """The bench supply inside the check (DEVICES-SPEC K8, 2026-11-30): at perf time
        cut_due (if any) the output off, read back; at on_due the output on, read back,
        settled (gi_supply). A refusal is reported to the runner (the check NOT-RUN)."""
        try:
            if cut_due is not None:
                while perf() < cut_due:
                    time.sleep(0.0005)
                sup["cut"] = GS.cut(sc)
            while perf() < on_due:
                time.sleep(0.0005)
            sup["on"] = GS.power_on(sc, plan)
        except Exception as e:      # noqa: BLE001  recorded; a refusal also reported
            sup["error"] = "%s: %s" % (type(e).__name__, e)
            if GS.is_refusal(e, SR):
                SR.report_refusal(e)
                sup["refused"] = True
    reads = []
    rejoin = WR.Rejoin(select, rejoins)

    def read_page():
        try:
            return PS.read_page(2.0)
        except Exception:           # noqa: BLE001  unreadable: the rejoin below
            return None

    def poll():
        while not stop.is_set():
            p = read_page()
            keep_read(rec, reads, rejoin, t_start, time.time(), p)
            stop.wait(0.2)
    send_epoch = []
    sent_k = []                     # indices of the frames that were sent
    perf = time.perf_counter
    ota_t = None
    pt = None
    if a.reboot_at is not None:
        # the bus stays SILENT until the replay's first frame (the key-on edge of a cut
        # capture); the POST may go out during that silence
        lead, post_at = reboot_plan(a.reboot_at)
        rec["reboot_plan"] = {"silent_lead_s": lead, "post_at_s": post_at, "delay_s": REBOOT_DELAY_S}
        base = perf() + lead
        ota_t = threading.Thread(target=do_reboot, args=(base + post_at,), daemon=True)
        ota_t.start()
        pt = threading.Thread(target=poll, daemon=True)
        pt.start()
    elif a.power_on_at is not None:
        # the device unpowered first: off and the setpoints, each read back (gi_supply.prepare);
        # then, as for a restart, the bus silent until the replay's first frame, with the on
        # landing during that silence for a negative offset
        try:
            sup["prepare"] = GS.prepare(sc, plan)
        except Exception as e:      # noqa: BLE001  nothing replayed
            sup["error"] = "%s: %s" % (type(e).__name__, e)
            if GS.is_refusal(e, SR):
                SR.report_refusal(e)
                sup["refused"] = True
            tx.shutdown()
            kv.shutdown()
            stop.set()
            return finish_refused(rec, runs, stamp)
        time.sleep(1.0)             # the WiCAN's rails down before the replay's lead starts
        lead = max(0.0, -a.power_on_at) + 1.0
        rec["power_plan"] = {"silent_lead_s": lead, "on_at_s": a.power_on_at}
        base = perf() + lead
        ota_t = threading.Thread(target=do_power, args=(base + a.power_on_at, None), daemon=True)
        ota_t.start()
        pt = threading.Thread(target=poll, daemon=True)
        pt.start()
    elif a.power_cut_at is not None:
        base = perf()
        rec["power_plan"] = {"cut_at_s": a.power_cut_at, "off_s": a.off_s}
        ota_t = threading.Thread(target=do_power, args=(base + a.power_cut_at + a.off_s,
                                                        base + a.power_cut_at), daemon=True)
        ota_t.start()
        pt = threading.Thread(target=poll, daemon=True)
        pt.start()
    else:
        base = perf()
    epoch_base = time.time() + (base - perf())
    got_gets = [None] * len(gets)

    def do_get(k, path, at_s):
        got_gets[k] = dict(get_at(base + at_s, path, http_get), at_s=at_s)
    get_ts = [threading.Thread(target=do_get, args=(k, p, s), daemon=True) for k, (p, s) in enumerate(gets)]
    pulse_rec = {}
    if pulses is not None:
        def do_pulses():
            try:
                pulse_rec.update(pulses_at(base + pulses["at_s"], pulses, con))
            except Exception as e:      # noqa: BLE001  recorded; the replay goes on
                pulse_rec.update(pulses, error="%s: %s" % (type(e).__name__, e))
        get_ts.append(threading.Thread(target=do_pulses, daemon=True))
    for t in get_ts:
        t.start()
    try:
        for k in range(len(msgs)):
            due = base + offs[k]
            if ota_t is None and offs[k] >= a.ota_at:
                ota_t = threading.Thread(target=do_ota, daemon=True)
                ota_t.start()
                pt = threading.Thread(target=poll, daemon=True)
                pt.start()
            wait_until(due, perf)
            try:
                tx.send(msgs[k], timeout=0.5)
                sent_k.append(k)
            except can.CanError:
                fails.append(offs[k])
                continue
            if len(sent_k) % 200 == 1:
                # indexed by position among the SENT frames, which is how provenance's
                # replayed_wire_times are indexed
                send_epoch.append((len(sent_k) - 1, epoch_base + (perf() - base)))
        if ota_t is not None:
            ota_t.join(120)
        for t in get_ts:            # the PCAN stays open (and ACKs) until every --get has answered
            t.join(GET_DEADLINE_S + 15)
        time.sleep(1.0)
    finally:
        stop.set()
        wt.join(3)
        if pt is not None:
            pt.join(3)
        try:
            rec["pcan_status_end"] = tx.status_string()
        except Exception as e:              # not every backend has it
            rec["pcan_status_end"] = "unread: %s" % type(e).__name__
        tx.shutdown()
        kv.shutdown()
        if con is not None:
            try:
                con.send("STOP")
                time.sleep(0.3)
            except Exception:       # noqa: BLE001  the console may be gone; the jammer stops by DONE
                pass
            con.stop_flag.set()
    got.sort(key=lambda x: x[0])
    wl = os.path.join(runs, "autoarm_%s_witness.log.gz" % stamp)
    with gzip.open(wl, "wt") as fh:
        for t, i, d in got:
            fh.write("(%.6f) can0 %03X#%s\n" % (t, i, d.hex().upper()))
    sent = sent_frames(frames, sent_k)
    src = [(t, i, d) for t, i, d, _x in sent]
    r = P.classify(src, got, None, keep_frames=True)
    rep = r.get("replayed_wire_times") or []
    pairs = [(h, rep[k]) for k, h in send_epoch if k < len(rep)]
    off_min, off_med, off_max = clock_offset(pairs)
    if a.power_on_at is not None:
        # the device was unpowered before the on: every read after the on is of this boot,
        # and a read before it means it was not unpowered (recorded, judged by the caller)
        t_on = (sup.get("on") or {}).get("epoch_sent")
        sup["reads_before_on"] = len([x for x in reads if t_on is None or x[0] < t_on])
        post = [x for x in reads if t_on is not None and x[0] >= t_on and x[1] is not None]
    else:
        post = after_last_reboot(reads)
    if sup is not None:
        power_times(sup, GS.out_epochs(sc, t_start), epoch_base)
    boot = boot_instant([(t, u) for t, u, *_ in post])
    live_wire = first_after(r.get("device_times") or [], (boot + off_min) if (boot and off_min is not None) else 0)
    boot_wire = (boot + off_min) if (boot and off_min is not None) else None
    keyon_wire = rep[0] if rep else None         # the replay's first frame on the wire
    import golive_stale_check as G
    n_after = len([t for t in (r.get("device_times") or []) if boot_wire is not None and t >= boot_wire])
    rec.update({"ota": ota, "provenance": {k: r.get(k) for k in ("verdict", "replayed_found",
                                                               "replayed_frames", "device_frames",
                                                               "late", "double", "unresolved",
                                                               "unexplained", "on_time")},
                "boot_wire": boot_wire,
                # restart timed to a key-on: for a capture cut at its key-on edge the
                # replay's first frame IS the edge, so these are from key-on
                "first_replayed": ("%03X#%s" % (frames[0][1], frames[0][2].hex())) if frames else None,
                "restart_from_first_frame_s": (round(boot_wire - keyon_wire, 4)
                                               if (boot_wire is not None and keyon_wire) else None),
                "live_from_first_frame_s": (round(live_wire - keyon_wire, 4)
                                            if (live_wire and keyon_wire) else None),
                # spec 12.4 "no stale answers on going live" / condition 9, on the device
                # frames after the boot only
                "golive_verdict": (G.judge(r, n_after, boot_wire) if boot_wire is not None
                                   else "VOID: no boot instant"),
                "clock_offset_s": {"min": off_min, "median": off_med, "max": off_max, "pairs": len(pairs)},
                "boot_epoch": boot, "reads_after_boot": len(post),
                "first_read": post[0] if post else None, "last_read": post[-1] if post else None,
                # 2026-12-10 (gen-inhibit reviewer, E2): trip 6's counters at the earliest read
                "first_read_errors": first_read_errors(post),
                # every read after the boot, as read_row keeps it (see ERR_FIELDS' comment): the
                # first runs kept only the first and last, so condition 5's block
                # reason DURING the generator request was not recorded (2026-10-10)
                "reads": post,
                "first_live_read": next((x for x in post if x[3]), None),
                "live_wire": live_wire,
                "boot_to_live_s": (round(live_wire - off_min - boot, 4)
                                   if (live_wire and boot and off_min is not None) else None),
                "device_0x051_after_boot": len([t for t in (r.get("device_times") or [])
                                                if boot and off_min is not None and t >= boot + off_min]),
                "build_after": LF.build_id(), "witness_raw": os.path.basename(wl),
                "replay_sends": send_summary(fails),
                "witness_count": witness_count(len(sent_k), len(got)),
                "witness_errors": error_summary(errs, boot_wire),
                # 2026-12-01 (gen-inhibit reviewer): how late the replay ran on the wire, and the
                # capture's own demand on the bus, which a replay at its timing cannot exceed
                "replay_lag": replay_lag([epoch_base + offs[k] for k in sent_k], rep, off_min,
                                         epoch_base + offs[0] if offs else None),
                "capture_load": capture_load(frames)})
    if a.reboot_at is not None:
        # the restart figure (gen-inhibit reviewer, 2026-12-01): the POST's send to the boot;
        # the device's own timer (REBOOT_DELAY_S) is inside it
        rec["post_to_boot_s"] = (round(boot - ota["start"], 4) if (boot and ota.get("start")) else None)
    if a.expect_no_live:
        rec["verdict"] = ("as specified: armed after the restart, never live, 0 device 0x051"
                          if rec["device_0x051_after_boot"] == 0 and not rec["first_live_read"]
                          and post and post[-1][2] == 3 else "NOT as specified")
    if sup is not None:
        o1 = sup.get("out1_epoch")
        rec["out1_to_live_s"] = (round(live_wire - off_min - o1, 4)
                                 if (live_wire and o1 and off_min is not None) else None)
        rec["out1_to_boot_s"] = round(boot - o1, 4) if (boot and o1) else None
    if modes and frames:
        # a restart or a power-on timed to a key-on, and the power cases: judge the first live
        # time against where the gate's conditions 2, 5 and 6 stand in this capture (reviewer,
        # 2026-10-10; condition 2 from 2026-11-30)
        import cantools
        epri = cantools.database.load_file(gi_paths.vehicle_dbc("epri-pt-bus.dbc"), strict=False)
        pt = cantools.database.load_file(gi_paths.vehicle_dbc("vtrux-powertrain-experimental.dbc"), strict=False)
        win, q = gate_closed_windows(sent, pt, epri)
        f0 = frames[0][0]               # the capture's first frame: the key-on edge
        win = [(round(x - f0, 4), round(y - f0, 4)) for x, y in win]
        c2 = contactors_open_at(sent, epri)
        rec["contactors_open_s"] = round(c2 - f0, 4) if c2 is not None else None
        cmd_offs = [t for t, i, _d, _x in sent if i == 0x051]   # indexed as vcm_times is
        request_at = round(cmd_offs[q] - f0, 4) if q is not None else None
        after_boot = [t for t in (r.get("device_times") or []) if boot_wire is not None and t >= boot_wire]
        held = held_first_request(r.get("vcm_times") or [], after_boot, q)
        # condition 2 and the first request on the wire (gen-inhibit reviewer, 2026-12-01): the
        # fields above are on the capture's timing, which a late replay does not keep
        sw = on_wire(sent, rep)
        rec.update(wire_gate(sw, epri, q, keyon_wire, live_wire))
        rec.update({"gate_closed_windows_s": win, "first_request_s": request_at, "held_first_request": held,
                    # the capture's timing, recorded beside the verdict on the wire (2026-12-02)
                    "restart_verdict_capture_timing": restart_verdict(
                        rec["golive_verdict"], rec["live_from_first_frame_s"], win, held, request_at,
                        rec["restart_from_first_frame_s"], round(frames[-1][0] - f0, 4))})
        # the verdict on the wire (gen-inhibit reviewer, 2026-12-02, batch item 3): the windows,
        # the request and the end where the witness saw them, as live and the boot are
        rec.update(wire_restart(sw, pt, epri, keyon_wire, rec["golive_verdict"], rec["live_from_first_frame_s"],
                                held, rec["restart_from_first_frame_s"]))
        rec["live_inside_closed_window"] = live_in_closed(rec["live_from_first_frame_s"],
                                                          rec["gate_closed_windows_wire_s"] or [])
    rec["gets"] = gets_summary(gets, got_gets, runs, stamp)
    if pulses is not None:
        rec["x2_pulses"] = pulse_times(pulse_rec, epoch_base, (sup or {}).get("on", {}).get("epoch_sent")
                                       if sup else None, rec.get("boot_epoch"))
    path = os.path.join(runs, "autoarm_%s.json" % stamp)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1)
    for k in ("ota", "reboot_plan", "power_plan", "build_after", "boot_epoch", "first_read", "first_read_errors",
              "first_live_read",
              "boot_to_live_s", "out1_to_boot_s", "out1_to_live_s", "restart_from_first_frame_s",
              "live_from_first_frame_s", "contactors_open_s", "contactors_open_wire_s", "first_request_wire_s",
              "live_after_contactors_wire_s", "post_to_boot_s", "replay_lag", "capture_load", "device_0x051_after_boot",
              "golive_verdict", "first_request_s", "first_request_wire_rel_s", "held_first_request",
              "restart_verdict_capture_timing", "restart_verdict", "clock_offset_s",
              "verdict"):
        print(k, rec.get(k))
    print("replay_sends", rec.get("replay_sends"), "witness_errors", rec.get("witness_errors"),
          "pcan_status_end", rec.get("pcan_status_end"))
    print("provenance", rec["provenance"]["verdict"], "wrote", path)
    if sup is not None and sup.get("refused"):
        print("SUPPLY REFUSED: %s" % sup.get("error"))
        return 3
    return 0


def power_times(sup, journal, epoch_base):
    """Into sup: the journal's OUT0 and OUT1 for this check's off and on (the first at or
    after each call was sent, less 0.5 s for the clocks' rounding), and each from the
    replay's first frame."""
    sup["journal"] = journal
    for cmd, step, key in (("OUT1", "on", "out1"), ("OUT0", "cut", "out0")):
        sent = (sup.get(step) or {}).get("epoch_sent")
        got = [t for t in journal.get(cmd, []) if sent is not None and t >= sent - 0.5]
        sup[key + "_epoch"] = got[0] if got else None
        sup[key + "_from_first_frame_s"] = round(got[0] - epoch_base, 4) if got else None


def finish_refused(rec, runs, stamp):
    """The supply refused before the replay: the record says so, exit 3 (the runner makes
    the check NOT-RUN from the refusal it was given)."""
    path = os.path.join(runs, "autoarm_%s.json" % stamp)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1)
    print("SUPPLY REFUSED: %s; wrote %s" % ((rec.get("supply") or {}).get("error"), path))
    return 3


if __name__ == "__main__":
    sys.exit(main())
