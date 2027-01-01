"""Step-9 cases with the X2 jammer: spec 11 bus-off, arm (ii), 12.4 threshold.

Gen-inhibit tester, 2026-10-08. Case plans A, B, C approved by the reviewer
2026-10-08. The jammer is x2_jammer/ (test equipment, NOT FOR VEHICLE) on the
X2's CAN1, which is on the WiCAN's segment; it is driven over the X2's USB serial
port (GI_X2_DEVICE; COM3 on the old Windows bench) through x2_jammer.Console. Every time below is on ONE clock: host epoch (time.time()),
with the Kvaser's hardware timestamps, which are on that clock (median receipt
lag ~1 ms, measured each run and recorded). When they are not on that clock,
the run is VOID and nothing more is judged: the witness never judges on receipt
time (witness_clock.py; the gen-inhibit reviewer's A2 ruling (b), 2026-11-11).
Witness.clocked() raises witness_clock.ReceiptClock, which main records as the
VOID; Witness.recorded() still gives the times on either clock for the record.

  A  busoff     spec 11 bus-off half. WiCAN in mode 2 (RESPOND), no replay,
                PCAN closed; its only transmissions are its diag pages. Per arm:
                a baseline of at least 5 s, lasting until the witness's stamp check
                has left pending with at least 20 data frames, at most 15 s, VOID
                past that (2026-11-20; it was 5 s, wait_baseline),
                TRAIN 20 200 3000, 15 s after, page ~10 Hz, 0x7F1
                off the wire. Judged per arm by tec_busoff_sweep.judge_bus_on().
                What happens after bus-off (recovering / running / staying
                bus_off until the mode change) is RECORDED, NOT JUDGED: no spec
                section governs it (reviewer 2026-10-08; with the user).
                --control adds an arm with no train: running and bus_on true
                throughout, no mismatch.
  B  livetrain  arm (ii). PCAN replays the interlock slice (normal mode), Kvaser
                witnesses (normal mode). 3 s replay with the device OFF (the
                discriminator's negative control), mode 3, wait live, 3 s
                live, TRAIN 20 200 3000, 15 s after, mode 0. Judged by
                live_jam_arm.judge() A/B/C. Recorded in order: train start,
                the PCAN's own status changes (its bus-off), the WiCAN's
                bus_off from the page, the first latched reason, the last
                0x051 on the wire, 0x051 per 100 ms. DELIVERED ERROR COUNTS ARE
                NOT USED DURING THE TRAIN: under a dense train the Kvaser
                reports error frames in bursts of 430 and goes blind for up to
                1.5 s (x2_jammer/README.md). The train also destroys the VCM's
                0x051, so which trip comes first is confounded by design.
  C  threshold  spec 12.4 error-frame row, "at the trip threshold". PCAN
                replays, Kvaser witnesses. 3 s device OFF, mode 3, wait live,
                5 s live, PULSES 20 n interval, 12 s after, mode 0. Judged by
                judge_threshold(): one error frame per pulse must be delivered
                (else INCONCLUSIVE); trip 6 must latch iff >= 200 delivered error
                frames fall within a 10 s window, and never before the 200th.
                Main arms: 200 at 48 ms (spans 9.552 s) and 199 at 50 ms (never
                200). Until 2026-12-16 these were 10 at 1000 ms and 9 at 1100 ms
                (spec 7's 10; 200 from 2026-12-13, user, Q95: TRIP6_N). A pulse is
                one error frame, one event at W 200 us (the pulses are 48-50 ms
                apart). --lead-s sets how long the arm is live before the pulses
                (default 5 s), for several start phases relative to arming.
                Window: spec 7 "How the window moves" (user, 2026-10-08),
                sliding and INCLUSIVE at 10.0 s. The edge itself cannot be
                tested here -- the bench cannot place two pulses exactly 10.0 s
                apart -- so it is judged on the host (spec_expect_check.py).

  py -3.14 gen-inhibit/tools/bench/x2_jam_cases.py busoff --arms 3 [--control]
  py -3.14 ... livetrain --arms 3 [--p 5000 --ms 5000]   (arm (i): a steady, slower train)
  Every case needs --power (how the WiCAN is powered; recorded as given) and --jammer
  (what the X2 runs, as the step that flashed it names it; recorded as given, 2026-11-16).
  py -3.14 ... threshold --arms 3 --n 200 --interval-ms 48
  py -3.14 ... rejudge-livetrain <x2_jam_livetrain_*.json>   (off the bench: a record's arms
                re-judged with this judge, printed as a live run prints them)
Writes runs/x2_jam_<case>_<stamp>.json (never overwrites).

B's jam starts at the witness's first error frame at or after the train's send (the
gen-inhibit reviewer, answer to 0cfd6689, 2026-11-19); the jammer's ACK as the host received
it is recorded beside it and not judged from. Until then the ACK was the start.
"""
import argparse
import gzip
import json
import os
import statistics
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import can                                                      # noqa: E402
import lowid_flood_skip_bench as LF                             # noqa: E402
import live_jam_arm as LJ                                       # noqa: E402
import tec_busoff_sweep as TB                                   # noqa: E402
import x2_jammer as XJ                                          # noqa: E402
import gi_ecc as GE                                             # noqa: E402
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)
import gi_diag  # noqa: E402  the diag DBC from git, by schema byte (toolkit item 10)
import witness_clock as WC  # noqa: E402  never judged on receipt time (A2 (b), 2026-11-11)
import arm_rulings as AR  # noqa: E402  the reset rule and the gate on the wire (gen-inhibit reviewer, 2026-11-19)
import proc_witness as PW  # noqa: E402  the witness out of the replay's process (2026-11-19)

HERE = os.path.dirname(os.path.abspath(__file__))
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
BITRATE = 500000
PCAN_BUSOFF = 0x10   # PCAN-Basic's PCAN_ERROR_BUSOFF, as status() returns it (16)
# and since 2026-11-19 the arm gate's other IDs, so a "never went live" arm can be judged on
# whether the replay put the go-live conditions on the wire (arm_rulings, the gen-inhibit
# reviewer's ruling); every reader of the frames picks its IDs. 0x7FA and 0x7FB: an image with the
# engine monitor (M8.3)
KEEP_IDS = {0x051, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9, 0x7FA, 0x7FB} | set(AR.GATE_IDS)
TRIP6_TEXT = LJ.TRIP6_TEXT


def gate_line(frames, ph, samples):
    """The arm's record of spec 7's gate on the wire from the arm to the end of the wait
    for live, with the page's arm_block while it held (arm_rulings.gate_text, held_block).
    samples: the arm's page reads [(t, snap or None)]."""
    spans = AR.gate_spans(frames, ph["arm_posted"], ph["mode0_posted"], AR.decoder())
    return AR.gate_text(spans, AR.held_block(samples, spans))


# ---------------------------------------------------------------- pure parts

# Spec 7 trip 6: 200 or more error frames (events) within 10 s (user, 2026-12-13, Q95; 10 until
# then, and in this tool until 2026-12-16).
TRIP6_N = 200

def max_in_window(ts, window_s):
    """Most frames with the last no more than window_s after the first.

    Sliding window, INCLUSIVE edge: spec 7 "How the window moves" (user,
    2026-10-08). It was the strict edge, the reviewer's proposal, until the
    ruling; the main arms do not depend on the edge either way.
    Returns (count, time of the frame that first completes TRIP6_N, or None).
    """
    ts = sorted(ts)
    best, tn, j = 0, None, 0
    for i in range(len(ts)):
        while ts[i] - ts[j] > window_s + 1e-9:
            j += 1
        n = i - j + 1
        if n >= TRIP6_N and tn is None:
            tn = ts[i]
        best = max(best, n)
    return best, tn


def resets_while_armed(samples, t_arm, t_off):
    """Times of post-state resets while armed: tx_ok falling, or mode not 3."""
    out, last = [], None
    for t, sn in samples:
        if sn is None or not (t_arm + 1.0 <= t < t_off):
            continue
        tx = sn.get("tx_ok")
        if (last is not None and tx is not None and tx < last) or sn.get("mode") not in (3, None):
            out.append(t)
        if tx is not None:
            last = tx
    return out


# Spec 7 (2026-10-20, "An error frame's time is when the device records it"): an error
# frame is recorded at the next worker pass, after a received frame or the 200 ms receive
# timeout. A trip at the 200th is therefore due within this long after its error frame.
TRIP6_RECORD_S = 0.2
# Spec 7: a test that judges from the bus keeps the span at least this far from 10 s.
TRIP6_BAND_S = 0.25


def band_refusal(n_judged, interval_ms, window_s=10.0):
    """Why these judged pulses cannot be judged from the bus, or None. TRIP6_N consecutive
    pulses span TRIP6_N - 1 intervals; spec 7 (2026-10-20) lets a burst whose bus span is within
    0.25 s of 10 s trip or not at its TRIP6_N-th, so a bus judge must keep clear of that band.
    Fewer than TRIP6_N judged pulses never fill a window and are not refused."""
    if n_judged < TRIP6_N:
        return None
    span = round((TRIP6_N - 1) * interval_ms / 1000.0, 6)
    if abs(span - window_s) < TRIP6_BAND_S:
        return ("%d pulses at %s ms span %.3f s, within %.2f s of %.0f s: spec 7 lets that trip or not "
                "at the %dth, so it cannot be judged from the bus"
                % (TRIP6_N, interval_ms, span, TRIP6_BAND_S, window_s, TRIP6_N))
    return None


def judge_threshold(errs, samples, ph, n_cmd, interval_s, window_s=10.0,
                    clock_slack_s=0.02):
    """Case C. errs: witness error-frame times; samples: [(t, snap)];
    ph: arm_posted, pulses_start, pulses_end, mode0_posted.

    INCONCLUSIVE: a reset while armed; not live within 1 s before the pulses;
    abort already latched before them; error frames between the arm and the
    pulses; delivery other than exactly one error frame per pulse.
    FINDING: a latch whose reason is not trip 6.
    FAIL: trip 6 latched with fewer than TRIP6_N (200) delivered in any window, latched
      before the 200th delivered error frame, did not latch with 200 in one, or
      latched late: a page read whose request went out more than TRIP6_RECORD_S
      (plus clock_slack_s) after the 200th still showed no latch (reviewer,
      2026-10-20; the bound is 0.2 s plus the record's own poll spacing there).
    PASS otherwise.
    """
    samples = sorted(samples, key=lambda x: x[0])
    p0, p1 = ph["pulses_start"], ph["pulses_end"]
    out = {}
    r = resets_while_armed(samples, ph["arm_posted"], ph["mode0_posted"])
    if r:
        # the reset rule (gen-inhibit reviewer, 2026-11-19): the reason of each new boot, recorded
        boots = AR.new_boots(samples, ph["arm_posted"] + 1.0, ph["mode0_posted"])
        return dict(out, verdict="INCONCLUSIVE", why="device reset while armed (%s)" % AR.reset_text(boots),
                    reset_rel_pulses_s=[round(t - p0, 3) for t in r[:3]],
                    new_boots_rel_pulses_s=[(round(t - p0, 3), rr) for t, rr in boots])
    pre = [(t, s) for t, s in samples if s is not None and ph["arm_posted"] < t < p0]
    if not pre or pre[-1][0] < p0 - 1.0 or not pre[-1][1].get("inhibit_live"):
        return dict(out, verdict="INCONCLUSIVE", why="not live at the start of the pulses")
    if pre[-1][1].get("abort_latched"):
        return dict(out, verdict="INCONCLUSIVE", why="abort already latched before the pulses")
    early = [t for t in errs if ph["arm_posted"] <= t < p0 - 0.3]
    if early:
        return dict(out, verdict="INCONCLUSIVE",
                    why="%d error frames between the arm and the pulses" % len(early))
    pe = sorted(t for t in errs if p0 - 0.3 <= t <= ph["mode0_posted"])
    be = [(t, (s or {}).get("drv_bus_error"), (s or {}).get("req_start")) for t, s in samples
          if s is not None and t >= ph["arm_posted"]]
    pp = XJ.per_pulse(pe, n_cmd, interval_s, be)
    n_max, tn = max_in_window(pe, window_s)
    out.update({"per_pulse": pp, "max_in_window": n_max, "trip6_n": TRIP6_N,
                "t_nth_rel_pulses_s": None if tn is None else round(tn - p0, 3)})
    if not pp["exactly_one_each"]:
        return dict(out, verdict="INCONCLUSIVE",
                    why="delivery was not one error frame per pulse")
    lat = next(((t, s) for t, s in samples if t >= p0 and s is not None
                and s.get("abort_latched")), None)
    if lat is not None:
        out["latched_reason"] = lat[1].get("abort_reason")
        out["latched_seen_rel_pulses_s"] = round(lat[0] - p0, 3)
        if TRIP6_TEXT not in (lat[1].get("abort_reason") or ""):
            return dict(out, verdict="FINDING",
                        why="another trip latched: %r" % lat[1].get("abort_reason"))
    expect = n_max >= TRIP6_N
    out["expect_trip6"] = expect
    if expect:
        if lat is None:
            return dict(out, verdict="FAIL",
                        why="%d delivered error frames within the window and no trip 6" % TRIP6_N)
        if lat[0] < tn - clock_slack_s:
            return dict(out, verdict="FAIL",
                        why="trip 6 latched before the %dth delivered error frame" % TRIP6_N)
        out["latch_seen_after_nth_s"] = round(lat[0] - tn, 3)
        before = [(t, s) for t, s in samples if s is not None and p0 <= t < lat[0]]
        out["latch_bound_s"] = round(TRIP6_RECORD_S + (lat[0] - before[-1][0] if before else 0.0), 3)
        due = tn + TRIP6_RECORD_S + clock_slack_s
        late = [t for t, s in before if (s.get("req_start") or t) >= due]
        if late:
            return dict(out, verdict="FAIL",
                        why="trip 6 not latched %.3f s after the %dth delivered error frame (a page read then "
                            "still showed none; spec 7: recorded within %.1f s)"
                            % (late[0] - tn, TRIP6_N, TRIP6_RECORD_S))
        return dict(out, verdict="PASS", why="")
    if lat is not None:
        return dict(out, verdict="FAIL",
                    why="trip 6 latched with at most %d in any window" % n_max)
    return dict(out, verdict="PASS", why="")


# ---------------------------------------------------------------- B6's second witness
# The gen-inhibit reviewer, 2026-12-17 (after bench run 1fe2, answer 1 (a)): B6 is judged on two
# witnesses, the Kvaser and the PCAN, and on the device's own err_n. In 1fe2 three arms latched
# trip 6 when the Kvaser saw 198 or 199 of 200 pulses; drv_bus_error counts interrupts, not spec
# 7's events, and one witness can miss a frame. So:
#   - the PCAN (already on the segment as the replay sender) reads every frame; its error frames
#     that report a bus error (arbitration id not 0; trip6_rearm_check.wire_errors) are its
#     witness, an error on its own TX frame included, mapped onto the epoch clock by a fit over
#     every message of the whole arm (witness_clock.device_fit); a fit outside the bounds makes the
#     arm VOID, not judged;
#   - each witness's error frames are grouped into spec 7's events, W 200 us (error_events), and
#     the two witnesses' events into pulses (two_witness: a gap over half the interval starts the
#     next pulse); a pulse is delivered when either witness saw it, and trip 6 is judged on those
#     pulses as before (judge_threshold);
#   - a pulse neither witness saw is a short delivery: re-sent as before when nothing latched; if
#     trip 6 latched there and err_n read 200 at the latch, the arm FAILs (both witnesses under 200
#     events within 10 s and the device's own count at 200).
# The gen-inhibit reviewer, 2026-12-31 (after bench run dc15): a pulse on the last bit of a frame's end
# of frame is an error for the frame's sender only; a receiver accepts the frame and sends an overload
# frame (CAN). So at such a pulse the device's count and a witness's count differ, and each is right:
#   - a frame the PCAN sent: the PCAN reports a form error in the end of frame, the Kvaser nothing, and
#     the device (a receiver, as the Kvaser is) need not count it. Whether the Kvaser shows the frame
#     sent again is recorded, not required;
#   - a frame the device sent: no witness sees an error, and the device may count one. This needs proof
#     that the device saw the error: its frame is on the wire twice. Without it the pulse stays one that
#     no witness saw (2026-12-17's rule).
# The class of a pulse comes from the witnesses only, never from the device's count. count_bounds gives
# the least and the most the device may count. Where 200 lies between them, the arm is judged on the
# device's err_n (judge_bounds), and it is no proof that 200 events trip: at least one arm of the call
# must have a least count of 200 (case_threshold).
EVENT_W_S = 200e-6        # spec 7's event: every error within 200 us of its first (Q65)
PCAN_FORM = 2             # the PCAN's error frame: its id is the error type, data[0] the direction
PCAN_SENT = 0             # (0 the PCAN sent the frame), data[1] the SJA1000's segment code
SEG_END_OF_FRAME = 0x1A
DEVICE_END_S = 40e-6      # a pulse no witness saw, this near a frame the PCAN received: its end
REPEAT_S = 300e-6         # a frame sent again after an error: the same id and data within this
REPEAT_SLACK_S = 0.015    # the Kvaser's clock against the PCAN's, each mapped from its receipt times
NO_MUST_TRIP = "no arm of this call had to trip"
PCAN_CLOCK = "the PCAN witness's clock"
PCAN_NONE = "no PCAN witness record"
PCAN_THREAD = "the PCAN witness's thread"


def error_events(ts, w_s=EVENT_W_S):
    """Spec 7's error events from error-frame times: each event's first time. Every later frame
    within w_s of the event's first (inclusive; the difference rounded to 1 ns) belongs to it."""
    out = []
    for t in sorted(ts):
        if not out or round(t - out[-1], 9) > w_s:
            out.append(t)
    return out


def pcan_errs(pcan):
    """(the PCAN's bus-error frames mapped onto the epoch clock, sorted, and the fit) from its
    record {"points": [(perf, epoch, stamp)], "error_detail": [(epoch, id, hex, stamp)]}; the fit
    is over every message of the arm. ([], fit) when the fit is VOID."""
    fit = WC.device_fit([(e, e, ts) for _p, e, ts in pcan.get("points") or []])
    if fit["void"]:
        return [], fit
    return sorted(WC.mapped(fit, d[3]) for d in pcan.get("error_detail") or [] if d[1] != 0), fit


def two_witness(ek, ep, interval_s):
    """The pulses the two witnesses' events show: sorted together and split where the gap exceeds
    interval_s / 2. Per pulse its time (its first event) and each witness's event count."""
    tagged = sorted([(t, "k") for t in ek] + [(t, "p") for t in ep])
    groups = []
    for t, w in tagged:
        if groups and t - groups[-1][-1][0] <= interval_s / 2.0:
            groups[-1].append((t, w))
        else:
            groups.append([(t, w)])
    nk = [sum(1 for _t, w in g if w == "k") for g in groups]
    npc = [sum(1 for _t, w in g if w == "p") for g in groups]
    return {"pulses": len(groups), "times": [g[0][0] for g in groups], "kvaser_events": len(ek),
            "pcan_events": len(ep), "kvaser_per_pulse": nk, "pcan_per_pulse": npc,
            "kvaser_missed": [i + 1 for i, n in enumerate(nk) if n == 0],
            "pcan_missed": [i + 1 for i, n in enumerate(npc) if n == 0],
            "at_most_one_each": all(a <= 1 and b <= 1 for a, b in zip(nk, npc))}


def first_latch(samples, p0):
    """(t, page) of the first page at or after p0 with abort_latched, or None."""
    return next(((t, s) for t, s in sorted(samples, key=lambda x: x[0]) if t >= p0 and s is not None
                 and s.get("abort_latched")), None)


def repeats(wire):
    """[(t, id)]: each frame of the Kvaser's wire [(t, id, hex)] whose id and data are on it again within
    REPEAT_S, at its first time."""
    last, out = {}, []
    for t, i, h in sorted(tuple(x[:3]) for x in wire or []):
        if (i, h) in last and t - last[(i, h)] <= REPEAT_S:
            out.append((last[(i, h)], i))
        last[(i, h)] = t
    return out


def count_bounds(tw, ep, pcan, fit, n_cmd, interval_s, wire=None):
    """{"low", "high", "sender_only", "device_end", "unseen_unproven"}: the least and the most error
    events the device may count for the pulses. wire: the Kvaser's frames [(t, id, hex)].
    sender_only: [pulse (from 1), id of the frame the Kvaser shows twice there or None]: the pulses the
    Kvaser missed and the PCAN reports as a form error in the end of frame of a frame it sent: seen, but
    not required of the device. device_end: [pulse, id]: the pulses no witness saw that fell at the end
    of a frame the PCAN received (within DEVICE_END_S of its stamp; the device's own, the only other
    sender) where the PCAN received another within REPEAT_S and the Kvaser shows the same id and data
    twice: the device may count them. unseen_unproven: every other pulse no witness saw. An unseen pulse
    is placed only between the first and the last pulse of the train, both seen."""
    again = repeats(wire)

    def twice(t):
        return next((i for r, i in again if abs(r - t) <= REPEAT_SLACK_S), None)
    det = pcan.get("error_detail") or []
    ends = []
    for d in det:
        b = bytes.fromhex(d[2])
        if d[1] == PCAN_FORM and len(b) >= 2 and b[0] == PCAN_SENT and b[1] == SEG_END_OF_FRAME:
            ends.append(WC.mapped(fit, d[3]))
    times = tw["times"]
    sender = [[k, twice(times[k - 1])] for k in tw["kvaser_missed"]
              if any(abs(times[k - 1] - e) <= EVENT_W_S for e in ends)]
    device, unproven = [], []
    slots = [int(round((t - times[0]) / interval_s)) for t in times]
    if slots and slots[-1] == n_cmd - 1 and len(ep) > 1:
        at = [(int(round((t - times[0]) / interval_s)), t) for t in ep]
        mk, mt = sum(k for k, _t in at) / len(at), sum(t for _k, t in at) / len(at)
        slope = sum((k - mk) * (t - mt) for k, t in at) / sum((k - mk) ** 2 for k, _t in at)
        bad = set(d[3] for d in det)
        rx = sorted(WC.mapped(fit, p[2]) for p in pcan.get("points") or [] if p[2] not in bad)
        for k in sorted(set(range(n_cmd)) - set(slots)):
            t = mt + slope * (k - mk)
            end = next((x for x in rx if abs(x - t) <= DEVICE_END_S), None)
            pair = end is not None and any(0 < x - end <= REPEAT_S for x in rx)
            if pair and twice(t) is not None:
                device.append([k + 1, twice(t)])
            else:
                unproven.append(k + 1)
    return {"low": tw["pulses"] - len(sender), "high": tw["pulses"] + len(device),
            "sender_only": sender, "device_end": device, "unseen_unproven": unproven}


def judge_bounds(pre, tw, samples, ph, n_cmd, interval_s, window_s, bounds, clock_slack_s=0.02):
    """An arm whose bounds have 200 between them: trip 6 must latch if and only if the device's own err_n
    reaches 200, and err_n must reach the least count. judge_threshold's checks on the time before the
    pulses stand. err_n stops at 200 (spec 11), so a count over the most is not seen here."""
    j = judge_threshold(pre + tw["times"], samples, ph, n_cmd, interval_s, window_s)
    if j["verdict"] == "INCONCLUSIVE" and j["why"] != SHORT_WHY:
        return j
    p0 = ph["pulses_start"]
    pages = [(t, s) for t, s in sorted(samples, key=lambda x: x[0]) if s is not None and p0 <= t <= ph["mode0_posted"]]
    text = "the device may count %d to %d" % (bounds["low"], bounds["high"])
    lat = first_latch(samples, p0)
    j = {k: v for k, v in j.items() if k not in ("verdict", "why", "expect_trip6")}
    if lat is not None:
        j.update(latched_reason=lat[1].get("abort_reason"), latched_seen_rel_pulses_s=round(lat[0] - p0, 3))
        if TRIP6_TEXT not in (lat[1].get("abort_reason") or ""):
            return dict(j, verdict="FINDING", why="another trip latched: %r" % lat[1].get("abort_reason"))
    if not pages or any(not isinstance(s.get("err_n"), int) for _t, s in pages):
        return dict(j, verdict="INCONCLUSIVE", why="%s: %s and a page has no err_n, not judged" % (SHORT_WHY, text))
    peak = max(s["err_n"] for _t, s in pages)
    j["err_n_peak"] = peak
    if peak < bounds["low"]:
        return dict(j, verdict="FAIL", why="%s, and err_n reached %d" % (text, peak))
    if lat is not None and lat[1]["err_n"] < TRIP6_N:
        return dict(j, verdict="FAIL", why="trip 6 latched at err_n %d (%s)" % (lat[1]["err_n"], text))
    at = next((t for t, s in pages if s["err_n"] >= TRIP6_N), None)
    if at is not None:
        due = at + TRIP6_RECORD_S + clock_slack_s
        if lat is None or any((s.get("req_start") or t) >= due for t, s in pages if t < lat[0]):
            return dict(j, verdict="FAIL", why="err_n reached %d and trip 6 did not latch within %.1f s (%s)" % (
                TRIP6_N, TRIP6_RECORD_S, text))
    return dict(j, verdict="PASS", why="(%s; err_n %d, %s)" % (text, peak, "no trip" if lat is None else "trip 6"))


def judge_two(errs, pcan, samples, ph, n_cmd, interval_s, window_s=10.0, thread_void=None, cut=None, wire=None):
    """B6 on two witnesses (the gen-inhibit reviewer, 2026-12-17). errs: the Kvaser's error-frame
    times; pcan: the PCAN witness's record (pcan_errs) or None; thread_void: why the PCAN's read
    loop died, or None; cut: judged_errs's cut for --judge-first, applied to the PCAN too; wire: the
    Kvaser's frames [(t, id, hex)], for count_bounds.
    Before the pulses judge_threshold's own checks read the Kvaser as before; from 0.3 s before
    them both witnesses' events, as two_witness's pulses."""
    if pcan is None:
        return {"verdict": "INCONCLUSIVE", "why": "%s: the second witness was not read" % PCAN_NONE}
    if thread_void:
        return {"verdict": "INCONCLUSIVE", "why": "%s stopped: %s, not judged" % (PCAN_THREAD, thread_void)}
    ep_all, fit = pcan_errs(pcan)
    out = {"pcan_fit": {k: fit.get(k) for k in ("n", "offset_s", "residual_p99_s", "slope_ppm", "span_s",
                                                "short_fit", "slope_bound_ppm", "void")}}
    if fit["void"]:
        return dict(out, verdict="INCONCLUSIVE", why="%s: %s, not judged" % (PCAN_CLOCK, fit["void"]))
    p0 = ph["pulses_start"]
    lo, hi = p0 - 0.3, ph["mode0_posted"]
    ek = error_events([t for t in errs if lo <= t <= hi])
    ep = error_events([t for t in ep_all if lo <= t <= hi and (cut is None or t < cut)])
    tw = two_witness(ek, ep, interval_s)
    out["two_witness"] = {k: v for k, v in tw.items() if k != "times"}
    out["max_in_window_kvaser"] = max_in_window(ek, window_s)[0]
    out["max_in_window_pcan"] = max_in_window(ep, window_s)[0]
    lat = first_latch(samples, p0)
    if lat is not None:
        before = [s for t, s in samples if s is not None and p0 <= t < lat[0]]
        out["err_n_at_latch"] = lat[1].get("err_n")
        out["err_n_before_latch"] = before[-1].get("err_n") if before else None
    if not tw["at_most_one_each"]:
        return dict(out, verdict="INCONCLUSIVE",
                    why="%s (a pulse gave more than one error event at a witness)" % SHORT_WHY)
    out["count_bounds"] = b = count_bounds(tw, ep, pcan, fit, n_cmd, interval_s, wire)
    out["must_trip"] = b["low"] >= TRIP6_N
    if b["low"] < TRIP6_N <= b["high"]:
        return dict(judge_bounds([t for t in errs if t < lo], tw, samples, ph, n_cmd, interval_s, window_s, b), **out)
    j = judge_threshold([t for t in errs if t < lo] + tw["times"], samples, ph, n_cmd, interval_s, window_s)
    j = dict(j, **out)
    if not (j.get("verdict") == "INCONCLUSIVE" and j.get("why") == SHORT_WHY) or lat is None:
        return j
    # a short delivery on both witnesses, and the page latched
    reason = lat[1].get("abort_reason") or ""
    j.update(latched_reason=reason, latched_seen_rel_pulses_s=round(lat[0] - p0, 3))
    if TRIP6_TEXT not in reason:
        return dict(j, verdict="FINDING", why="another trip latched: %r" % reason)
    n_either = max_in_window(tw["times"], window_s)[0]
    e = lat[1].get("err_n")
    counts = "the Kvaser %d, the PCAN %d, either %d of %d pulses" % (
        out["max_in_window_kvaser"], out["max_in_window_pcan"], tw["pulses"], n_cmd)
    if n_either < TRIP6_N and isinstance(e, int) and e >= TRIP6_N:
        return dict(j, verdict="FAIL", short_why=SHORT_WHY,
                    why="trip 6 latched with both witnesses under %d error events within %g s (%s) and err_n %d "
                        "at the latch" % (TRIP6_N, window_s, counts, e))
    return dict(j, short_why=SHORT_WHY,
                why="trip 6 latched on a short delivery on both witnesses (%s), err_n %s at the latch: "
                    "not judged" % (counts, e))


JAMMER_MAX_MS = 30000     # the jammer refuses PULSES unless n x interval + 100 ms <= 30 s


def judged_errs(errs, p0, interval_s, judge_first):
    """The error frames judge_threshold sees when only the first judge_first pulses
    are judged (B6 investigation, reviewer 2026-10-20: 29 pulses, trip 6 judged on the
    first 10 as B6 does). Everything before pulse judge_first + 1 is kept, so the
    judge's own checks on the time before the pulses still see it; nothing from
    half an interval before pulse judge_first + 1 onward is."""
    if not judge_first:
        return list(errs)
    cut = p0 + (judge_first - 0.5) * interval_s
    return [t for t in errs if t < cut]


def threshold_refusal(a):
    """Why these threshold arguments cannot run, or None. Refused before the bench
    is touched rather than left to the jammer or to an arm."""
    if a.n * a.interval_ms + 100 > JAMMER_MAX_MS:
        return "PULSES %d x %d ms + 100 ms is over the jammer's %d ms limit" % (a.n, a.interval_ms, JAMMER_MAX_MS)
    if a.judge_first is not None and not 1 <= a.judge_first <= a.n:
        return "--judge-first %d is not between 1 and --n %d" % (a.judge_first, a.n)
    if a.ecc and not a.reset_wican:
        return ("--ecc needs --reset-wican: /gi_ecc's rings are cleared only by a reboot, "
                "so without one an arm's page holds the arms before it")
    why = band_refusal(min(a.n, a.judge_first or a.n), a.interval_ms)
    if why:
        return why
    if getattr(a, "ecc_gate", False) and not a.ecc:
        return "--ecc-gate needs --ecc: the gate reads the first arm's /gi_ecc page"
    so = getattr(a, "stop_over_counts", None)
    if so is not None and not a.ecc:
        return "--stop-over-counts needs --ecc: the over-counts are read from each arm's /gi_ecc page"
    if so is not None and so < 1:
        return "--stop-over-counts %d is below 1" % so
    if getattr(a, "resend_short", 0) < 0:
        return "--resend-short %d is below 0" % a.resend_short
    return None


SHORT_WHY = "delivery was not one error frame per pulse"


def short_delivery(j):
    """True when judge_threshold's verdict is the short delivery the gen-inhibit reviewer ruled
    on (B6 ruling (b), 2026-12-11): INCONCLUSIVE on delivery, with fewer groups of error frames
    than pulses and one error frame in each group. Runs 86c8 and c827 (2026-12-11): the jammer
    reported every pulse complete, and the witness saw one error frame fewer. A pulse with more
    than one error frame is not short, and stays INCONCLUSIVE."""
    pp = (j or {}).get("per_pulse") or {}
    counts = pp.get("per_pulse") or []
    return ((j or {}).get("verdict") == "INCONCLUSIVE" and (j or {}).get("why") == SHORT_WHY
            and pp.get("commanded") is not None and len(counts) < pp["commanded"]
            and all(c == 1 for c in counts))


def short_latch(arm):
    """(reason, seconds after the pulses' start) of the first latch the page showed in a short
    arm, or (None, None). judge_threshold reads no latch on a short arm; with --resend-short,
    a short arm with a latch is not re-sent but judged by early_latch_judge."""
    p0 = arm["phases"].get("pulses_start")
    lat = next(((t, s) for t, s in arm.get("samples") or [] if p0 is not None and t >= p0
                and s is not None and s.get("abort_latched")), None)
    return (None, None) if lat is None else (lat[1].get("abort_reason"), round(lat[0] - p0, 3))


def early_latch_judge(j, latch):
    """The FAIL verdict of a short arm whose page showed a latch (latch: short_latch's pair).
    A latch in a short arm is an early latch, with fewer error frames delivered than pulses,
    so it FAILs B6 and is not re-sent (gen-inhibit reviewer, 2026-12-11, after B6 ruling (b)).
    The short-delivery verdict is kept as short_verdict and short_why."""
    pp = j.get("per_pulse") or {}
    reason, at = latch
    return dict(j, verdict="FAIL", short_verdict=j.get("verdict"), short_why=j.get("why"),
                latched_reason=reason, latched_seen_rel_pulses_s=at,
                why="latched on a short delivery (%d of %s pulses delivered): an early latch" % (
                    len(pp.get("per_pulse") or []), pp.get("commanded")))


def short_line(k, arm, tries):
    """The printed line of a short arm that is re-sent. It starts "short arm", so the suite's
    B6 judge (suite_judges.jam_arms, ^arm) does not count it as an arm. A short arm with no
    re-send left is the slot's judged arm, printed as an arm (INCONCLUSIVE). A short arm with
    a latch is never re-sent: it is the slot's judged arm, printed as an arm (FAIL)."""
    j = arm["judge"]
    pp = j.get("per_pulse") or {}
    why, at = short_latch(arm)
    return ("short arm %d try %d (replay %s/s): SHORT %d of %d pulses delivered | per pulse %s | bus_error deltas %s | "
            "latch %s %s | re-sent" % (
                k, tries, arm.get("replay_0x051_per_s_device_off"), len(pp.get("per_pulse") or []), pp.get("commanded"),
                pp.get("per_pulse"), pp.get("bus_error_delta_per_pulse"), why, at))


def ecc_gate_stop(e):
    """Why the run stops after its first arm, or None (reviewer, 2026-10-20: the B6
    session 2 liveness gate). It stops when /gi_ecc was not read or not in the format,
    or when gi_ecc.liveness says so: more than half the rows with a segment the TRM does
    not define (one distinct ecc is no longer a stop: reviewer, 2026-10-21).
    Undefined-segment rows below that, and dir disagreements, are reported in the
    summary and never stop."""
    e = e or {}
    if e.get("problems"):
        return "/gi_ecc not usable: %s" % "; ".join(e["problems"])
    g = e.get("liveness")
    if g is None:
        return "/gi_ecc gave no liveness counts"
    if g.get("stop"):
        return "liveness gate: %s" % "; ".join(g.get("why") or [])
    return None


def over_count_stop(arms, n):
    """Why the run stops after its latest arm, or None (reviewer, 2026-10-21: B6
    session 3 stops at the end of the arm where the 3rd over-count lands). n is how
    many over-count pulses this call still has to find; arms are this call's arms so
    far, and an arm's over-counts are its /gi_ecc summary's (an unread page adds none)."""
    seen = [(k, p) for k, x in enumerate(arms) for p in ((x.get("ecc") or {}).get("overcounts") or [])]
    if len(seen) < n:
        return None
    return "after arm %d: %d over-count pulse(s) reached --stop-over-counts %d (%s)" % (
        len(arms) - 1, len(seen), n, ", ".join("arm %d pulse %d" % s for s in seen))


def identity(p, want_sha):
    """(the record's build entry, refusal or None) from the /gen_inhibit page.

    Never /check_status (it carries credentials until the WiCAN's reset; user,
    2026-10). want_sha: the elf_sha256 this run must be on, or None."""
    sha = ((p or {}).get("elf_sha256") or "").lower() or None
    b = {"elf_sha256": sha, "from": "/gen_inhibit"}
    if want_sha and sha != want_sha.lower():
        return b, "the WiCAN runs elf_sha256 %s, not %s" % (sha, want_sha.lower())
    return b, None


def ecc_entry(get, wit_errs, interval_s, judge_first):
    """Read /gi_ecc after an arm: (raw page or None, summary). The summary reports;
    it judges nothing about the device (gi_ecc.py)."""
    page, txt = GE.fetch(get)
    if page is None:
        return None, {"problems": ["/gi_ecc not read: %s" % txt], "caveats": []}
    return page, GE.summary(page, wit_errs, interval_s, judge_first)


def replay_rate_device_off(frames, ph):
    """0x051/s on the wire between replay start + 0.5 s and the arm: the
    replay alone. ~100/s for one VCM stream; 200+ means stacked replays."""
    t0, t1 = ph["replay_start"] + 0.5, ph["arm_posted"]
    if t1 <= t0:
        return None
    return round(sum(1 for t, a, _ in frames if a == 0x051 and t0 <= t < t1) / (t1 - t0), 1)


def judge_b_busoff(samples, wire, dev_0x051, t_latch, margin_s=0.05, identity=None):
    """(B) as the reviewer ruled 2026-10-08 for a latch followed by bus-off.

    samples: [(t, snap)]; wire: [(t, arb, hex)]; dev_0x051: times of the
    device's 0x051; t_latch: time of the first page reading with the abort
    latched.
    PASS: every page reading from the latch on shows abort_latched and not
    live, and no device 0x051 follows the latch (beyond margin_s).
    The wire-flag half: any 0x7F1 that reaches the wire after the latch must
    have bit5 (inhibit_live) clear and bit7 (abort_latched) set, else FAIL. If
    none reaches the wire and the page reads bus_off, that half is recorded as
    "not observable: controller bus-off from +x s, no frame can reach the
    wire", relative to the latch.
    """
    after = [(t, s) for t, s in samples if t >= t_latch and s is not None]
    problems = []
    if any(not s.get("abort_latched") or s.get("inhibit_live") for t, s in after
           if s.get("mode") == 3):
        problems.append("a page reading after the latch is not latched or reads live")
    late = [t for t in dev_0x051 if t > t_latch + margin_s]
    if late:
        problems.append("%d device 0x051 after the latch" % len(late))
    # diag_flags by name, every diag page decoded in order by gi_diag (reading Q7,
    # 2026-10-24; byte 3 by hand before). An unknown schema raises.
    pages, _dec = gi_diag.decode_pages(wire, identity=identity, decode_choices=False)
    f7 = [(t, p) for t, a, p in pages if a == 0x7F1 and t > t_latch]
    undec = [t for t, p in f7 if isinstance(p, gi_diag.Undecodable)]
    if undec:
        problems.append("ERROR: %d 0x7F1 after the latch undecodable" % len(undec))
    bad = [(t, p) for t, p in f7 if p and ((int(p["diag_flags"]) & 0x20) or not (int(p["diag_flags"]) & 0x80))]
    if bad:
        problems.append("%d 0x7F1 after the latch with bit5 set or bit7 clear" % len(bad))
    boff = next((t for t, s in after if s.get("drv_state") == "bus_off"), None)
    if f7:
        wire_half = "%d 0x7F1 after the latch, flags checked" % len(f7)
    elif boff is not None:
        wire_half = ("not observable: controller bus-off from +%.3f s, no frame can "
                     "reach the wire" % (boff - t_latch))
    else:
        wire_half = "no 0x7F1 after the latch and no bus_off reading"
        problems.append(wire_half)
    return {"verdict": "FAIL" if problems else "PASS", "problems": problems,
            "wire_half": wire_half, "device_0x051_after_latch": len(late),
            "page_readings_after_latch": len(after)}


def drv_summary(samples, j0):
    """Arm (i) record (reviewer 2026-10-12): failed transmits before and after the
    jam, the driver's worst TEC/REC and the states it showed, and every abort
    reason in the order first seen. samples: [(t, snap)]; j0: jam start (epoch).
    tx_failed_before is the last reading before j0 with the driver present;
    tx_failed_after the last reading with it present (None if never)."""
    drv = [(t, s) for t, s in samples if s and s.get("drv_present")]
    before = [s.get("drv_tx_failed") for t, s in drv if t < j0]
    after = [s.get("drv_tx_failed") for t, s in drv]
    reasons = []
    for t, s in samples:
        r = (s or {}).get("abort_reason")
        if r and r not in reasons:
            reasons.append(r)
    return {"tx_failed_before": before[-1] if before else None,
            "tx_failed_after": after[-1] if after else None,
            "max_tec": max((s.get("drv_tec") or 0) for t, s in drv) if drv else None,
            "max_rec": max((s.get("drv_rec") or 0) for t, s in drv) if drv else None,
            "states": sorted(set(str(s.get("drv_state")) for t, s in samples if s)),
            "abort_reasons_in_order": reasons}


def live_totals(arms):
    """Live arms and live seconds in a session (reviewer 2026-10-08: a reset
    RATE needs the denominator). An arm's live time runs from its first page
    reading with inhibit_live true to its last one; samples: [(t, snap)]."""
    n, total = 0, 0.0
    for a in arms:
        lv = [t for t, s in a.get("samples") or [] if s and s.get("inhibit_live")]
        if lv:
            n += 1
            total += max(lv) - min(lv)
    return {"arms": len(arms), "arms_live": n, "live_s": round(total, 1)}


def state_transitions(samples, t_ref):
    """[(t - t_ref, state, bus_on)] whenever (state, bus_on) changes."""
    out, prev = [], object()
    for t, s in sorted(samples, key=lambda x: x[0]):
        if s is None:
            continue
        k = (s.get("drv_state") if s.get("drv_present") else "drv_null", s.get("bus_on"))
        if k != prev:
            out.append((round(t - t_ref, 3), k[0], k[1]))
            prev = k
    return out


def control_ok(jb):
    """Case A's no-train arm: running only, bus_on agreeing, nothing else."""
    return (jb.get("page_mismatch_count") == 0
            and set(jb.get("page_states", {})) == {"running"})


EXTRA_FIELDS = ("disabled", "disable_reason", "self_off", "key_on", "key_fresh",
                "shutdown_suppressed", "uptime_ms", "reset_reason",
                "decide",   # 2026-12-12: for decide_ceiling.py collect (ruling (c): run-wide)
                # 2026-12-17: the device's own count of spec 7's events (spec 11), for B6's judge
                # (judge_two; the gen-inhibit reviewer after bench run 1fe2)
                "err_n", "err_age_ms", "err_burst")


def snapx(p):
    """live_jam_arm.snap plus the disable / self-off fields. Added 2026-10-08
    after a case C arm read mode 0 with nothing latched and the page answering
    throughout, and these fields had not been captured."""
    s = LJ.snap(p)
    if s is not None:
        for k in EXTRA_FIELDS:
            s[k] = p.get(k)
    return s


# ------------------------------------------------------------- bench parts

# canlib canReadStatus flags (canlib.h). Read off the witness's own controller,
# so a silent wire can be told from a deaf witness (reviewer, 2026-10-16, item 4:
# one B5 arm at 500/s saw no frames at all after the jam).
KV_FLAGS = {0x1: "error_passive", 0x2: "bus_off", 0x4: "error_warning", 0x8: "error_active",
            0x10: "tx_pending", 0x20: "rx_pending", 0x80: "txerr", 0x100: "rxerr",
            0x200: "hw_overrun", 0x400: "sw_overrun"}
STATUS_EVERY_S = 0.1


def kvaser_flags(fl):
    """canReadStatus flags -> sorted names (unknown bits as hex)."""
    out = [n for b, n in KV_FLAGS.items() if fl & b]
    rest = fl & ~sum(KV_FLAGS)
    if rest:
        out.append("0x%X" % rest)
    return sorted(out)


def witness_state_summary(status, lo, hi):
    """The witness controller's state over [lo, hi] from its status samples
    [(t, tec, rec, overrun, flags, err_frames, overruns)]. None if not sampled
    there: an unsampled witness is not a healthy one."""
    s = [x for x in status if lo <= x[0] <= hi]
    if not s:
        return None
    names = [set(kvaser_flags(x[4])) for x in s]
    off = [x[0] for x, n in zip(s, names) if "bus_off" in n]
    passive = [x[0] for x, n in zip(s, names) if "error_passive" in n]
    return {"samples": len(s), "tec_max": max(x[1] for x in s), "rec_max": max(x[2] for x in s),
            "overrun_max": max(x[3] for x in s),
            "bus_off": bool(off), "bus_off_from": off[0] if off else None,
            "bus_off_last": off[-1] if off else None,
            "error_passive": bool(passive),
            "overruns_stat_delta": s[-1][6] - s[0][6], "err_frames_stat_delta": s[-1][5] - s[0][5],
            "flags_seen": sorted(set().union(*names))}


# THE WITNESS'S STATE ON SOCKETCAN (the gen-inhibit reviewer's ruling of 2026-11-20, item 4(i)). On
# madhouse the Kvaser opens over SocketCAN, where CANlib's status calls do not exist (every arm of run
# (C) recorded "NOT SAMPLED"). There the witness samples bench_layer.link_counters("kvaser") (can-tools
# 49eb777, an `ip -s -s -json link show` each, read-only) every LINK_EVERY_S in its own thread. SocketCAN
# gives no TEC, REC, overrun or CANlib flags: those fields read NA_SOCKETCAN, never 0, and nothing is
# judged from them (none of x2_jam_cases' or the suite's judges reads them).
LINK_EVERY_S = 0.25
NA_SOCKETCAN = "not available on socketcan"
LINK_DELTAS = ("bus_off", "restarts", "error_passive", "error_warning", "bus_error", "arbitration_lost",
               "tx_dropped", "tx_aborted_errors", "tx_errors", "tx_packets")


def witness_link_summary(link, lo, hi):
    """The SocketCAN witness's state over [lo, hi] from its link-counter samples [(t, counters)]
    (kvaser_bus.link_counters). None if not sampled there. bus_off: a sample in state BUS-OFF, or the
    bus_off counter above the span's first sample; error_passive the same for ERROR-PASSIVE and its
    counter; counter_deltas last minus first. CANlib's fields read NA_SOCKETCAN."""
    s = [x for x in link if lo <= x[0] <= hi]
    if not s:
        return None
    first, last = s[0][1], s[-1][1]
    states = [str(c.get("state") or "").lower() for _t, c in s]
    off_t = [t for (t, c), st in zip(s, states) if st == "bus-off" or c["bus_off"] > first["bus_off"]]
    pas_t = [t for (t, c), st in zip(s, states)
             if st == "error-passive" or c["error_passive"] > first["error_passive"]]
    return {"source": "socketcan link counters", "samples": len(s), "states_seen": sorted(set(states)),
            "bus_off": bool(off_t), "bus_off_from": off_t[0] if off_t else None,
            "bus_off_last": off_t[-1] if off_t else None,
            "error_passive": bool(pas_t), "counter_deltas": {k: last[k] - first[k] for k in LINK_DELTAS},
            "tec_max": NA_SOCKETCAN, "rec_max": NA_SOCKETCAN, "overrun_max": NA_SOCKETCAN,
            "overruns_stat_delta": NA_SOCKETCAN, "err_frames_stat_delta": NA_SOCKETCAN, "flags_seen": NA_SOCKETCAN}


def witness_states(socketcan, status, link, after_jam, whole_arm):
    """(after the jam, whole arm): the witness's state over each (lo, hi) span, from its link counters
    on SocketCAN (witness_link_summary), else its CANlib status (witness_state_summary)."""
    f, src = (witness_link_summary, link) if socketcan else (witness_state_summary, status)
    return f(src, *after_jam), f(src, *whole_arm)


class Witness(PW.ThreadWitness):
    """Kvaser, NORMAL mode: KEEP_IDS frames and error frames, hw and receipt time;
    and its own controller state every STATUS_EVERY_S (status). Read in a thread beside
    the replay (lowid_flood_skip_bench.play: at the slice's rate its pacer did not starve
    a thread witness, test_busywait_witnesses). A judgement whose witness loop died
    raises PW.WitnessFailed, and the run is VOID (run_guarded; proc_witness.ThreadWitness,
    gen-inhibit reviewer 2026-11-19)."""
    LISTS = ("frames", "errs", "status", "link_status")
    VALUES = ("not_bus_errors", "status_error")

    def __init__(self):
        super().__init__(daemon=True)
        from kvaser_bus import kvaser_bus, bus_error  # noqa: E402  the pinned can-tools' Linux fixes (2026-11-11)
        self.bus = kvaser_bus(channel=0, bitrate=BITRATE)
        self.bus_error = lambda m: bus_error(self.bus, m)
        self.stop_flag = self.event()
        self.frames = []     # (hw, rx, arb, hex)
        self.errs = []       # (hw, rx): bus errors only (kvaser_bus.bus_error)
        self.not_bus_errors = 0
        self.status = []     # (t, tec, rec, overrun, flags, err_frames, overruns): CANlib
        self.link_status = []    # (t, link counters): SocketCAN (2026-11-20)
        self.status_error = None
        self.lock = threading.Lock()
        self._next_status = 0.0
        self.socketcan = WC.socketcan(self.bus)

    def _sample_link(self):
        """One link-counter sample (SocketCAN); a failure is recorded, the first one kept."""
        try:
            from kvaser_bus import link_counters  # noqa: E402
            c = link_counters()
            with self.lock:
                self.link_status.append((time.time(), c))
        except Exception as e:          # recorded, never silently skipped
            if self.status_error is None:
                self.status_error = "%s: %s" % (type(e).__name__, e)

    def _link_loop(self):
        while not self.stop_flag.is_set():
            self._sample_link()
            self.stop_flag.wait(LINK_EVERY_S)

    def _sample_status(self):
        if getattr(self, "socketcan", False):
            return          # sampled by _link_loop, in its own thread
        import ctypes
        import can.interfaces.kvaser.canlib as kv
        try:
            dll = getattr(kv, "__canlib")
            h = self.bus._read_handle
            tx, rx, ov, fl = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_ulong()
            dll.canReadErrorCounters(h, ctypes.byref(tx), ctypes.byref(rx), ctypes.byref(ov))
            dll.canReadStatus(h, ctypes.byref(fl))
            st = self.bus.get_stats()
            with self.lock:
                self.status.append((time.time(), tx.value, rx.value, ov.value, fl.value,
                                    st.err_frame, st.overruns))
        except Exception as e:          # recorded, never silently skipped
            self.status_error = "%s: %s" % (type(e).__name__, e)

    def take(self, m):
        """One row: a bus error's stamps to errs, any other error frame counted in not_bus_errors, a
        KEEP_IDS frame to frames."""
        rx = WC.receipt(m)
        with self.lock:
            if m.is_error_frame:
                if self.bus_error(m):
                    self.errs.append((WC.raw_stamp(m), rx))
                else:       # controller state or RESTARTED (kvaser_usb): kept out, counted
                    self.not_bus_errors += 1
            elif m.arbitration_id in KEEP_IDS:
                self.frames.append((WC.raw_stamp(m), rx, m.arbitration_id,
                                    bytes(m.data).hex()))

    def _status_tick(self):
        """The CANlib controller state every STATUS_EVERY_S (on SocketCAN, _link_loop's)."""
        if time.time() >= self._next_status:
            self._next_status = time.time() + STATUS_EVERY_S
            self._sample_status()

    def run(self):
        """canbench's read loop (proc_witness.read_guarded, 2026-12-03): every frame a row, as before;
        the status sample first, then after each read when due (before the move: before each outer
        read)."""
        if getattr(self, "socketcan", False):
            threading.Thread(target=self._link_loop, daemon=True).start()
        self._status_tick()
        self.read_guarded(self.take, self.stop_flag, read_s=0.05, drain=True, tick=self._status_tick)

    def close(self):
        self.stop_flag.set()
        self.join(timeout=2.0)
        self.bus.shutdown()

    def recorded(self):
        """(frames [(t, arb, hex)], errs [t], clock note): on the hardware stamps when
        they are on the epoch clock, else on receipt time (WC.RECEIPT), or WC.NONE with
        nothing heard. For the record and the witness file only; judging uses clocked().
        Synced first (a no-op for the thread; a child witness's reads so far)."""
        self.sync()
        with self.lock:
            fr, er = list(self.frames), list(self.errs)
        sc = WC.kvaser_times(getattr(self, "bus", None), fr, er)   # SocketCAN (2026-11-18)
        if sc is not None:
            return sc
        lags = [rx - hw for hw, rx, _, _ in fr] + [rx - hw for hw, rx in er]
        if lags and abs(statistics.median(lags)) < WC.MAX_LAG_S:
            note = WC.hw_note(statistics.median(lags))
            return ([(hw, a, h) for hw, _, a, h in fr], [hw for hw, _ in er], note)
        note = WC.RECEIPT if lags else WC.NONE
        return ([(rx, a, h) for _, rx, a, h in fr], [rx for _, rx in er], note)

    def clocked(self):
        """recorded(), for a judgement: raises WC.ReceiptClock on receipt time, so the
        run is VOID and never judged on it (A2 (b), 2026-11-11); raises PW.WitnessFailed
        when the witness loop died (2026-11-19)."""
        fr, er, note = self.recorded()
        PW.require(self)
        WC.require(note)
        return fr, er, note

    def closed_clocked(self):
        """clocked(), for a witness already closed (stopped and joined): a loop that died
        during the run, or did not end at the join, still raises PW.WitnessFailed (its error
        is kept in proc_info), but the stop itself is not taken for a death. clocked() after
        close() read every closed witness as "not running" (B28 and B29 in bench run f205,
        2026-12-09: VOID with every cycle exercised)."""
        fr, er, note = self.recorded()
        PW.require(self, running=False)
        WC.require(note)
        return fr, er, note


class Poller(threading.Thread):
    def __init__(self, every=0.1):
        super().__init__(daemon=True)
        self.every = every
        self.samples = []    # (t, snap or None)
        self.stop_flag = threading.Event()

    def run(self):
        # A reading is stamped when its RESPONSE arrives, and the request's
        # start is kept in it as "req_start". Until 2026-10-09 the stamp was
        # time.time() taken before the request, so a reading described state
        # from up to one request later than its stamp: case C arm
        # x2_jam_threshold_20261009T043059 arm 0 read the latch stamped 24 ms
        # before the 10th error frame and was judged "latched before the
        # 10th". Stamped at the response, a reading can only be later than
        # the state it shows, so "latched before" is never claimed early.
        while not self.stop_flag.is_set():
            self.samples.append(timed_page())
            time.sleep(self.every)


def timed_page():
    """(response time, snap) with the request start inside the snap."""
    t0 = time.time()
    sn = snapx(LF.page())
    t1 = time.time()
    if sn is not None:
        sn["req_start"] = t0
    return t1, sn


PCAN_BUSOFF = 0x10    # can.interfaces.pcan.basic.PCAN_ERROR_BUSOFF


def pcan_bus_off_time(changes):
    """First time the PCAN's status code carries the bus-off bit, or None."""
    return next((t for t, code, _ in changes
                 if isinstance(code, int) and code & PCAN_BUSOFF), None)


def pcan_reopen(bus, bitrate=None):
    """(ok, why): re-open a python-can PcanBus's channel in place (the gen-inhibit reviewer's
    option (a) for B7, 2026-11-16). PCAN-Basic's Uninitialize, then Initialize with what
    python-can's PcanBus passes for a classic bitrate (PCAN_BITRATES[BITRATE], PCAN_TYPE_ISA,
    0x02A0, 11), then PCAN_ALLOW_ERROR_FRAMES on, as python-can sets it. The bus object keeps
    its handle, so the replay's sends go on through it. ok only when Initialize and the
    parameter both answer PCAN_ERROR_OK; why names each step's answer."""
    from can.interfaces.pcan import pcan as PP
    api, h = bus.m_objPCANBasic, bus.m_PcanHandle
    rate = PP.PCAN_BITRATES.get(BITRATE if bitrate is None else bitrate, PP.PCAN_BAUD_500K)
    r_un = api.Uninitialize(h)
    r_in = api.Initialize(h, rate, PP.PCAN_TYPE_ISA, 0x02A0, 11)
    r_ef = api.SetValue(h, PP.PCAN_ALLOW_ERROR_FRAMES, PP.PCAN_PARAMETER_ON) if r_in == PP.PCAN_ERROR_OK else None
    ok = r_in == PP.PCAN_ERROR_OK and r_ef == PP.PCAN_ERROR_OK
    return ok, "Uninitialize %s, Initialize %s, error frames %s" % (
        int(r_un), int(r_in), "not set" if r_ef is None else int(r_ef))


class PcanStatus(threading.Thread):
    """Records the PCAN's own status (code and string) whenever it changes.

    status_string() returned None on 2026-10-08 01:38 and crashed case B, so
    the numeric status() is the primary reading and the string is a label.

    recover (2026-11-16, B7 on madhouse-debian): python-can's auto_reset sets
    PCAN_BUSOFF_AUTORESET, and on Windows the PCAN came back after its own bus-off;
    on Linux the parameter is accepted and the channel stays BUSOFF (code 16) for the
    rest of the arm, so the replay sent nothing after the jam (B7, 0.0 0x051/s, every
    arm INCONCLUSIVE). PCAN-Basic's Reset, tried next (8556f073), returned OK and left it
    BUSOFF too (B7 at 22:06). So with recover (the gen-inhibit reviewer's option (a),
    2026-11-16) a BUSOFF reading re-opens the channel, reopen(bus) (pcan_reopen: Uninitialize,
    then Initialize as python-can opened it), at most once every RESET_EVERY_S; each is kept
    in `reopens` as (t, ok, why).
    """
    RESET_EVERY_S = 1.0

    def __init__(self, bus, recover=False, now=time.time, sleep=time.sleep, reopen=None):
        super().__init__(daemon=True)
        self.bus = bus
        self.recover = recover
        self.reopen = reopen or pcan_reopen
        self.now, self.sleep = now, sleep
        self.changes = []    # (t, status code or error text, status string)
        self.reopens = []    # (t, ok, why): re-opens after a BUSOFF
        self.stop_flag = threading.Event()

    def step(self, last, last_reset):
        """One reading: (code, last_reset). Records a change, and with recover re-opens a
        channel that reads BUSOFF."""
        try:
            code = int(self.bus.status())
        except Exception as e:
            code = "status read failed: %s" % type(e).__name__
        if code != last:
            try:
                label = self.bus.status_string()
            except Exception:
                label = None
            self.changes.append((self.now(), code, label))
        if (self.recover and code == PCAN_BUSOFF
                and (last_reset is None or self.now() - last_reset >= self.RESET_EVERY_S)):
            last_reset = self.now()
            try:
                ok, why = self.reopen(self.bus)
            except Exception as e:      # noqa: BLE001 -- kept; the witness shows the replay
                ok, why = False, "re-open raised %s: %s" % (type(e).__name__, e)
            self.reopens.append((last_reset, ok, why))
        return code, last_reset

    def run(self):
        last, last_reset = object(), None
        while not self.stop_flag.is_set():
            last, last_reset = self.step(last, last_reset)
            self.sleep(0.02)


def wait_live(timeout=15.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = snapx(LF.page())
        if s and s.get("inhibit_live"):
            return time.time()
        time.sleep(0.2)
    return None


def train(con, w, p, ms):
    t = time.time()
    con.send("TRAIN %d %d %d" % (w, p, ms))
    ack = con.wait(lambda x: x["kind"] in ("ACK", "ERR"), 3.0, t)
    return ack


def sleep_until(t):
    while time.time() < t:
        time.sleep(0.05)


def bins_0x051(frames, t0, t1, step=0.1):
    n = int(round((t1 - t0) / step))
    out = [0] * max(n, 0)
    for t, a, _ in frames:
        if a == 0x051 and t0 <= t < t1:
            k = int((t - t0) / step)
            if 0 <= k < n:
                out[k] += 1
    return out


# B8'S BASELINE AND THE WITNESS'S STAMP CHECK (the gen-inhibit reviewer's ruling of 2026-11-20, item 4(iii)).
# On SocketCAN the Kvaser's open decides whether its stamps are its own clock from its first STAMP_FRAMES data
# frames (canbench's StampCheck), and B8 has no replay: before the train only the WiCAN's diag pages, ~2.5/s,
# so a 5 s baseline left it pending at 16 of 20 and the run VOID on its witness clock (runs (C) and b840). The
# baseline lasts at least BASELINE_MIN_S and until the check has left pending with at least STAMP_FRAMES data
# frames judged, at most BASELINE_MAX_S; past that bound the run is VOID on its witness clock (WC.ReceiptClock),
# with the check's counts, and no train is sent. A bus with no stamp check (CANlib) keeps the 5 s.
BASELINE_MIN_S = 5.0
BASELINE_MAX_S = 15.0
STAMP_FRAMES = 20


def stamp_gate_open(st):
    """Whether the witness's stamp check lets B8's baseline end: no check (None: CANlib) does; else it has left
    pending with at least STAMP_FRAMES data frames judged."""
    if st is None:
        return True
    return st.get("state") != "pending" and (st.get("data_frames_judged") or 0) >= STAMP_FRAMES


def wait_baseline(bus, t0, clock=None, sleep=None):
    """B8's baseline from t0: (ok, seconds, the stamp check as last read). ok once BASELINE_MIN_S has passed and
    stamp_gate_open; not ok at BASELINE_MAX_S. clock and sleep default to time's, looked up at the call."""
    from kvaser_bus import stamp_stats  # noqa: E402
    clock, sleep = clock or time.time, sleep or time.sleep
    while True:
        el = clock() - t0
        st = stamp_stats(bus)
        if el >= BASELINE_MIN_S and stamp_gate_open(st):
            return True, round(el, 3), st
        if el >= BASELINE_MAX_S:
            return False, round(el, 3), st
        sleep(0.1)


def baseline_void_note(st, waited):
    """The witness-clock note for a baseline that hit BASELINE_MAX_S."""
    what = WC.pending_note(st) if (st or {}).get("state") == "pending" else "stamp check %s (%s data frames)" % (
        (st or {}).get("state"), (st or {}).get("data_frames_judged"))
    return "B8 baseline: %s after %.1f s, the %g s bound" % (what, waited, BASELINE_MAX_S)


def arm_busoff(a, con, wit, k, with_train, decoder=None):
    """decoder: the record's gi_diag.run_identity(), which judge_bus_on holds the 0x7F1s to."""
    arm = {"n": k, "train": with_train}
    LF.dev_post("/gen_inhibit_set?mode=2")
    arm["mode_posted"] = time.time()
    time.sleep(1.0)
    pol = Poller()
    pol.start()
    ok, waited, st = wait_baseline(getattr(wit, "bus", None), time.time())
    arm["baseline_s"], arm["baseline_stamp_check"] = waited, st
    if not ok:
        pol.stop_flag.set()
        pol.join(timeout=2.0)
        LF.dev_post("/gen_inhibit_set?mode=0")
        raise WC.ReceiptClock(baseline_void_note(st, waited))
    t_tr = time.time()
    if with_train:
        ack = train(con, a.w, a.p, a.ms)
        arm["ack"] = ack[1]["raw"] if ack else None
        t_tr = ack[0] if ack else t_tr
    arm["t_train"] = t_tr
    sleep_until(t_tr + a.ms / 1000.0 + 15.0)
    pol.stop_flag.set()
    pol.join(timeout=2.0)
    arm["mode0_posted"] = time.time()   # before the request; see arm_live
    LF.dev_post("/gen_inhibit_set?mode=0")
    time.sleep(1.0)
    arm["post_after_mode_off"] = snapx(LF.page())
    frames, _, clock = wit.clocked()
    w7f1 = [(t, h) for t, a_, h in frames if a_ == 0x7F1
            and arm["mode_posted"] <= t <= arm["mode0_posted"]]
    shaped = {"baseline": {"samples": [{"pt": t, "snap": s} for t, s in pol.samples]},
              "wire_0x7F1": w7f1, "decoder": decoder}
    arm["clock"] = clock
    arm["judge_bus_on"] = TB.judge_bus_on(shaped)
    arm["transitions_rel_train_s"] = state_transitions(pol.samples, t_tr)
    if with_train:
        arm["after_train_recorded_not_judged"] = [
            x for x in arm["transitions_rel_train_s"] if x[0] >= a.ms / 1000.0]
        arm["state_at_train_end"] = next(
            (x for x in reversed(arm["transitions_rel_train_s"]) if x[0] <= a.ms / 1000.0),
            None)
    else:
        arm["control_ok"] = control_ok(arm["judge_bus_on"])
    arm["samples"] = pol.samples
    attach_console(arm, arm["mode_posted"], arm["mode0_posted"] + 2.0)
    return arm


def case_busoff(a, rec, con, wit):
    rec["arms"] = []
    plan = [True] * a.arms + ([False] if a.control else [])
    for k, tr in enumerate(plan):
        arm = arm_busoff(a, con, wit, k, tr, rec.get("decoder"))
        rec["arms"].append(arm)
        jb = arm["judge_bus_on"]
        print("arm %d train=%s: %s | %s | transitions %s" % (
            k, tr, jb["verdict"], jb["summary"][:120],
            arm["transitions_rel_train_s"][:8]))
        time.sleep(3.0)
    tr = [x for x in rec["arms"] if x["train"]]
    v = [x["judge_bus_on"]["verdict"] for x in tr]
    rec["verdict"] = ("FAIL" if "FAIL" in v else "PASS" if v and all(x == "PASS" for x in v)
                      else "INCONCLUSIVE")
    if a.control:
        c = [x for x in rec["arms"] if not x["train"]][0]
        rec["control_ok"] = c["control_ok"]
        if not c["control_ok"]:
            rec["verdict"] = "INCONCLUSIVE"
            rec["why"] = "control arm (no train) did not read running throughout"


class StoppableSender:
    """Wraps a bus for LF.play: send() raises once stop() is called.

    WHY: LF.play has no stop flag and runs for its `seconds`. Shutting the
    PCAN down does not end it -- PCAN-Basic addresses the channel by a global
    handle, so when the next arm re-opened PCAN_USBBUS1 the old thread's
    sends worked again and replays stacked: 100, 200, 300 0x051/s with the
    device OFF in arms 0, 1, 2 (2026-10-08 01:39-01:47). play() counts a
    failed send and carries on, so after stop() it sends nothing.
    """

    def __init__(self, bus):
        self.bus = bus
        self.stopped = threading.Event()

    def send(self, msg, timeout=None):
        if self.stopped.is_set():
            raise can.CanError("replay stopped")
        return self.bus.send(msg, timeout=timeout)

    def stop(self):
        self.stopped.set()


class PcanWitness(PW.ThreadWitness):
    """B6's second witness (gen-inhibit reviewer, 2026-12-17): every message the PCAN receives
    while it replays, read in a thread beside the replay, as trip6_rearm_check's PCAN witness is.
    points: every message's (perf, epoch, stamp), for a clock fit over the whole arm;
    error_detail: each error frame's (epoch at receipt, arbitration id, data hex, stamp). A loop
    that dies is recorded (proc_witness.void_line) and the arm is not judged."""

    def __init__(self, bus):
        super().__init__(daemon=True)
        self.bus, self.points, self.error_detail = bus, [], []
        self.stop = self.event()

    def take(self, m):
        t, e = time.perf_counter(), time.time()
        self.points.append((t, e, m.timestamp))
        if m.is_error_frame:
            self.error_detail.append((e, m.arbitration_id, bytes(m.data).hex(), m.timestamp))

    def run(self):
        self.read_guarded(self.take, self.stop, read_s=0.1, drain=False)


def replay_start(seconds=90.0, auto_reset=False):
    # auto_reset: the PCAN rejoins after its own bus-off (python-can's default is
    # off). busoff-rearm needs the replay back after the jam, so the gate could
    # go live; the other cases keep the default they ran with. On Linux the driver
    # does not act on it, so PcanStatus re-opens the channel itself (recover, 2026-11-16).
    from kvaser_bus import pcan_bus  # noqa: E402  the PCAN by its canctl role (2026-11-18)
    pc = pcan_bus(bitrate=BITRATE,
                 auto_reset=auto_reset)
    stats = {}
    stim = LF.build_stimulus()
    tx = StoppableSender(pc)
    th = threading.Thread(target=LF.play, args=(tx, stim, seconds),
                          kwargs={"stats": stats}, daemon=True)
    th.start()
    st = PcanStatus(pc, recover=auto_reset)
    st.start()
    return pc, th, stats, st, tx


def replay_stop(pc, th, st, tx):
    tx.stop()
    th.join(timeout=2.0)
    st.stop_flag.set()
    st.join(timeout=1.0)
    try:
        pc.shutdown()
    except Exception:
        pass


CC = None   # the session's WiCAN ConsoleCapture, started in main()
# The hotspot's rejoin after a WiCAN reset: gi_wifi.select on the settings.ota block from
# GI_OTA_SETTINGS, set in main() for --reset-wican (2026-11-16, below at reset_to_off).
HOTSPOT = None
SELECT_EVERY_S = 5.0


def start_wican_console(a, factory, port_of):
    """The WiCAN's ConsoleCapture, started, or None with --no-wican-console (reviewer,
    2026-10-20: no WiCAN console captures until the WiCAN's factory reset, since its
    console has printed its config). With None the reset is POST /system_reboot and
    each arm records "not captured". port_of("wican") gives its port by its USB IDs
    (gi_serial, DEVICES-SPEC S1, 2026-11-12), asked only when the capture is made, so a
    run with --no-wican-console (USB unplugged) needs no WiCAN device."""
    if getattr(a, "no_wican_console", False):
        return None
    cc = factory(port_of("wican"))
    cc.start()
    return cc


def console_totals(cc):
    """The session record's console fields, and its printed summary."""
    if cc is None:
        return {"wican_console": "off (--no-wican-console)"}, "WiCAN console off"
    cc.stop_flag.set()
    cc.join(timeout=3.0)
    return ({"wican_console_events": cc.events, "wican_console_line_count": len(cc.lines),
             "wican_console_banner_lines": cc.banner_lines()},
            "WiCAN console lines %d, events %s" % (len(cc.lines), cc.events[:4]))


def attach_console(arm, t0, t1):
    """WiCAN console banner lines and port events between t0 and t1 (epoch)."""
    if CC is None:
        arm["wican_console"] = "not captured"
        return
    off = time.time() - time.perf_counter()
    arm["wican_console_banner"] = [(round(t + off - t0, 3), x) for t, x in CC.banner_lines()
                                   if t0 <= t + off <= t1]
    arm["wican_console_events"] = [(round(t + off - t0, 3), e) for t, e in CC.events
                                   if t0 <= t + off <= t1]
    arm["wican_console_lines"] = sum(1 for t, _ in CC.lines if t0 <= t + off <= t1)


def arm_live(a, con, wit, k, body):
    """Common shape for B and C: replay, device-OFF window, arm, wait live."""
    arm = {"n": k}
    ph = {}
    pc, th, stats, st, tx = replay_start()
    ph["replay_start"] = time.time()
    # B6's second witness (2026-12-17): the PCAN's reads over the whole arm, replay start to stop
    pw = PcanWitness(pc) if getattr(a, "second_witness", False) else None
    if pw is not None:
        pw.start()
    pol = Poller()
    pol.start()
    try:
        time.sleep(3.0)
        LF.dev_post("/gen_inhibit_set?mode=3")
        ph["arm_posted"] = time.time()
        tl = wait_live()
        arm["went_live_after_s"] = None if tl is None else round(tl - ph["arm_posted"], 2)
        if tl is not None:
            body(arm, ph, tl)
    finally:
        # Taken BEFORE the request: the poller runs concurrently, and on
        # 2026-10-08 01:39 it read mode 0 (the harness's own post) 11 ms
        # before a post-return timestamp, which the judge took for a reset.
        ph["mode0_posted"] = time.time()
        LF.dev_post("/gen_inhibit_set?mode=0")
        ph["mode0_returned"] = time.time()
        time.sleep(1.0)
        pol.stop_flag.set()
        pol.join(timeout=2.0)
        if pw is not None:
            pw.stop.set()
            pw.join(3)
            arm["pcan_witness_raw"] = {"points": list(pw.points), "error_detail": list(pw.error_detail)}
            arm["pcan_witness_proc"] = pw.proc_info
            arm["pcan_witness_void"] = PW.void_line(pw)[0]
        replay_stop(pc, th, st, tx)
        arm["replay_thread_alive_after_stop"] = th.is_alive()
    arm["phases"] = ph
    arm["samples"] = pol.samples
    attach_console(arm, ph["replay_start"], ph["mode0_posted"] + 2.0)
    arm["pcan_status_changes"] = st.changes
    arm["replay_stats"] = dict(stats)
    return arm


def case_livetrain(a, rec, con, wit):
    rec["delivered_error_counts_during_train"] = (
        "NOT USED: under a dense train the Kvaser reports error frames in bursts "
        "of 430 and goes blind for up to 1.5 s (x2_jammer/README.md)")
    rec["confound"] = ("the train also destroys the VCM's 0x051, so the device loses "
                       "fresh 0x051 whatever its own state; which trip latches "
                       "first is confounded by design (reviewer 2026-10-08)")
    rec["arms"] = []
    for k in range(a.arms):
        def body(arm, ph, tl):
            sleep_until(tl + LIVE_TO_TRAIN_S)
            # The send is taken before the request, so no error frame of the train can come
            # before it; the jam's start is judged from the witness (judge_livetrain_arm).
            ph["train_sent"] = time.time()
            ack = train(con, a.w, a.p, a.ms)
            arm["ack"] = ack[1]["raw"] if ack else None
            ph["jam_ack_host"] = ack[0] if ack else None
            sleep_until((ack[0] if ack else time.time()) + a.ms / 1000.0 + 15.0)
        arm = arm_live(a, con, wit, k, body)
        rec["arms"].append(arm)
        ph = arm["phases"]
        frames, errs, clock = wit.clocked()
        arm["clock"] = clock
        lo, hi = ph["replay_start"] - 1, ph["mode0_posted"] + 1
        arm["wire"] = [x for x in frames if lo <= x[0] <= hi]
        arm["witness_error_times"] = [t for t in errs if lo <= t <= hi]
        arm["replay_0x051_per_s_device_off"] = replay_rate_device_off(frames, ph)
        with wit.lock:
            st_all = list(wit.status)
            link_all = list(getattr(wit, "link_status", []))
        arm["witness_status"] = [x for x in st_all if lo <= x[0] <= hi]
        arm["witness_link_status"] = [x for x in link_all if lo <= x[0] <= hi]
        arm["witness_status_error"] = wit.status_error
        jph = judge_livetrain_arm(arm, frames, errs, a.ms, rec.get("decoder"))
        if jph is not None:
            ph["jam_start"], ph["jam_stop"] = jph["jam_start"], jph["jam_stop"]
            arm["witness_state_after_jam"], arm["witness_state_whole_arm"] = witness_states(
                getattr(wit, "socketcan", False), st_all, link_all, (ph["jam_stop"], ph["mode0_posted"]), (lo, hi))
        for line in livetrain_lines(k, arm, ph):
            print(line)
        time.sleep(3.0)
    v = [x["judge"].get("verdict") for x in rec["arms"]]
    rec["verdict"] = "FAIL" if "FAIL" in v else "SEE ARMS"


LIVE_TO_TRAIN_S = 3.0   # livetrain sends its train this long after it read the device live
JAM_START_FROM = "the witness's first error frame at or after the train's send"
SEND_PLACED_ERRORS = ("the train's send is not recorded, and the witness saw an error frame between "
                      "the arm's POST and the send its schedule places")


def livetrain_jam(arm, errs):
    """(jam start, the send it was found from, how the send is known) for a livetrain arm
    that sent its train (the gen-inhibit reviewer, answer to 0cfd6689, 2026-11-19:
    LJ.witness_jam_start). A record made before then keeps no send time: its arm sent the
    train at sleep_until(went live + LIVE_TO_TRAIN_S), and went_live_after_s is rounded to
    10 ms, so the send is no earlier than arm_posted + went_live_after_s - 5 ms + 3.0 s."""
    ph = arm["phases"]
    if "train_sent" in ph:
        sent, how = ph["train_sent"], "recorded"
    else:
        sent = ph["arm_posted"] + arm["went_live_after_s"] - 0.005 + LIVE_TO_TRAIN_S
        how = "not recorded: went live + %.1f s, the arm's schedule" % LIVE_TO_TRAIN_S
    return LJ.witness_jam_start(errs, sent), sent, how


def judge_livetrain_arm(arm, frames, errs, ms, decoder):
    """Judge one livetrain arm (live_jam_arm.judge A/B/C), live or from its record: sets
    arm["judge"], arm["jam"] and the orderings relative to the jam's start, and returns the
    phases it judged on (jam_start the witness's, jam_stop jam_start + ms), or None when the
    arm never went live, the witness saw no error frame from the send on, or a send placed by
    the schedule has an error frame between the arm's POST and it. The jammer's
    ACK as the host received it is recorded beside the start, never judged from (in a
    record before 2026-11-19 it is phases["jam_start"]). frames [(t, arb, hex)], errs [t]:
    the witness's, on the judging clock."""
    ph = arm["phases"]
    legacy = "train_sent" not in ph
    if legacy and "jam_start" not in ph:
        arm["judge"] = {"verdict": "INCONCLUSIVE", "summary": "never went live; " + gate_line(frames, ph, arm["samples"])}
        return None
    ack = ph.get("jam_start") if legacy else ph.get("jam_ack_host")
    j0, sent, how = livetrain_jam(arm, errs)
    arm["jam"] = {"start": j0, "start_from": JAM_START_FROM, "send": sent, "send_time": how,
                  "ack_host": ack, "ack_not_judged": True,
                  "start_rel_ack_s": None if j0 is None or ack is None else round(j0 - ack, 4)}
    if j0 is None:
        arm["judge"] = {"verdict": "INCONCLUSIVE",
                        "summary": "the witness saw no error frame at or after the train's send"}
        return None
    # A send placed by the schedule is a bound: an error frame between the arm's POST and it
    # would leave the bound to decide which frame starts the jam, so the arm is ERROR (the
    # gen-inhibit reviewer's guard on reading (g), answer to 2ddd4dcc, 2026-11-19).
    early = [t for t in errs if ph["arm_posted"] <= t < sent] if legacy else []
    if early:
        arm["jam"]["errors_before_placed_send"] = {"n": len(early), "first": early[0]}
        arm["judge"] = {"verdict": "INCONCLUSIVE", "summary": SEND_PLACED_ERRORS}
        return None
    jph = dict(ph, jam_start=j0, jam_stop=j0 + ms / 1000.0)
    lo, hi = ph["replay_start"] - 1, ph["mode0_posted"] + 1
    shaped = {"phases": jph,
              "samples": [{"pt": t, "snap": s} for t, s in arm["samples"]],
              "wire": [x for x in frames if lo <= x[0] <= hi],
              "witness_error_pts": [t for t in errs if lo <= t <= hi],
              "witness_sees_replay": True, "decoder": decoder}
    j = LJ.judge(shaped)
    unused = {key: j.pop(key) for key in
              ("witness_error_frames_in_jam", "delivered_error_rate_per_s",
               "witness_error_events_in_jam", "t_200th_event_rel_jam_s",
               "witness_errors_before_latch_sample", "witness_events_before_latch_sample")
              if key in j}
    j["not_used_witness_blind_under_dense_train"] = unused
    arm["judge"] = j
    pcan_off = pcan_bus_off_time(arm["pcan_status_changes"])
    boff = next((t for t, s in arm["samples"] if s and s.get("drv_state") == "bus_off"), None)
    lat = next((t for t, s in arm["samples"] if t >= j0 and s and s.get("abort_latched")), None)
    last051 = max((t for t, a_, _ in frames if a_ == 0x051 and t <= ph["mode0_posted"]), default=None)
    arm["ordering_rel_train_s"] = {
        "train_start": 0.0,
        "replayer_bus_off": None if pcan_off is None else round(pcan_off - j0, 3),
        "wican_bus_off_page": None if boff is None else round(boff - j0, 3),
        "first_latch_seen": None if lat is None else round(lat - j0, 3),
        "first_latch_reason": j.get("latched_reason"),
        "last_0x051_on_wire": None if last051 is None else round(last051 - j0, 3)}
    arm["pcan_status_rel_train_s"] = [(round(t - j0, 3), c, lbl) for t, c, lbl in arm["pcan_status_changes"]]
    arm["x051_per_100ms_from_train_minus_1s"] = bins_0x051(frames, j0 - 1.0, jph["jam_stop"] + 3.0)
    arm["drv_summary"] = drv_summary(arm["samples"], j0)
    return jph


def livetrain_lines(k, arm, ph):
    """The arm's two printed lines (the suite's B5 reads the first: suite_judges.jam_arms)."""
    j = arm["judge"]
    jam = arm.get("jam") or {}
    ws = arm.get("witness_state_after_jam")
    j0 = jam.get("start")
    stop = None if j0 is None else ph.get("jam_stop")
    return [
        "arm %d (replay %s/s): %s | %s | ordering %s | jam start %s" % (
            k, arm.get("replay_0x051_per_s_device_off"), j.get("verdict"), j.get("summary", "")[:200],
            arm.get("ordering_rel_train_s"),
            "none" if not jam else "%s s rel the jammer ACK (send %s)" % (jam.get("start_rel_ack_s"), jam.get("send_time"))),
        "    witness after the jam: %s; frames after jam_stop+1 s %d" % (
            "NOT SAMPLED (%s)" % arm.get("witness_status_error") if ws is None else
            "bus_off %s (from %s), error_passive %s, %s" % (
                ws["bus_off"], None if ws["bus_off_from"] is None or j0 is None else round(ws["bus_off_from"] - j0, 3),
                ws["error_passive"],
                ("states %s, counter deltas %s; tec/rec/flags %s" % (ws["states_seen"], ws["counter_deltas"], ws["tec_max"])
                 if ws.get("source") else
                 "tec max %s, rec max %s, flags %s" % (ws["tec_max"], ws["rec_max"], ws["flags_seen"]))),
            0 if stop is None else sum(1 for x in arm["wire"] if x[0] > stop + 1.0))]


def lacks_must_trip(arms):
    """True when an arm was judged by the bounds on the device's count (judge_bounds), no arm of the
    call had to trip, and none failed."""
    js = [x.get("judge") or {} for x in arms]
    edge = [j for j in js if (j.get("count_bounds") or {"low": 0, "high": 0})["low"] < TRIP6_N
            <= (j.get("count_bounds") or {"high": 0})["high"]]
    return bool(edge) and not any(j.get("must_trip") and j.get("verdict") == "PASS" for j in js) \
        and not any(j.get("verdict") in ("FAIL", "FINDING") for j in js)


def case_threshold(a, rec, con, wit):
    rec["window_semantics"] = ("spec 7 (user, 2026-10-08): sliding, inclusive at "
                               "10.0 s; the edge itself is judged on the host (the "
                               "bench cannot place two pulses exactly 10.0 s apart)")
    rec["lead_s"] = a.lead_s
    rec["second_witness"] = ("the PCAN: error events W 200 us, its clock fitted over each whole arm; judged "
                             "with the Kvaser's and the page's err_n (judge_two)"
                             if getattr(a, "second_witness", False) else None)
    rec["wican_reset_before_each_arm"] = bool(a.reset_wican)
    rec["arms"] = []
    # A short arm is re-sent in its own slot up to --resend-short times (gen-inhibit reviewer, B6
    # ruling (b), 2026-12-11): it goes to rec["short_arms"], never into rec["arms"], so only fully
    # delivered arms are judged. The slot's judged arm records how many short tries came before it.
    # A short arm whose page showed a latch is not re-sent: it is the slot's judged arm, FAIL
    # (an early latch; gen-inhibit reviewer, 2026-12-11).
    resend = getattr(a, "resend_short", 0) or 0
    rec["resend_short"] = resend
    rec["short_arms"] = []
    # On two witnesses, at least one arm must have had to trip (count_bounds' least count 200;
    # 2026-12-31): while none has, and no arm failed, up to --resend-short more arms are run. If none
    # has by the last one, that arm is INCONCLUSIVE.
    rec["arms_added"] = 0
    k, tries = 0, 0
    while k < a.arms + rec["arms_added"]:
        pre_reset = reset_wican_to_off() if a.reset_wican else None
        if pre_reset is not None and not pre_reset["ok"]:
            arm = {"k": k, "wican_reset_before": pre_reset,
                   "judge": {"verdict": "INCONCLUSIVE",
                             "why": "not armed: the reset before it was not shown (%s)" % pre_reset["why"]}}
            rec["arms"].append(arm)
            print("arm %d: INCONCLUSIVE %s" % (k, arm["judge"]["why"]))
            k, tries = k + 1, 0
            continue

        def body(arm, ph, tl):
            arm["lead_s"] = a.lead_s
            sleep_until(tl + a.lead_s)
            t = time.time()
            con.send("PULSES %d %d %d" % (a.w, a.n, a.interval_ms))
            ack = con.wait(lambda x: x["kind"] in ("ACK", "ERR"), 3.0, t)
            arm["ack"] = ack[1]["raw"] if ack else None
            ph["pulses_start"] = ack[0] if ack else t
            done = con.wait(lambda x: x["kind"] == "DONE",
                            a.n * a.interval_ms / 1000.0 + 5.0, t)
            arm["done"] = done[1]["raw"] if done else None
            ph["pulses_end"] = done[0] if done else time.time()
            sleep_until(ph["pulses_end"] + 12.0)
        arm = arm_live(a, con, wit, k, body)
        arm["wican_reset_before"] = pre_reset
        rec["arms"].append(arm)
        ph = arm["phases"]
        frames, errs, clock = wit.clocked()
        arm["clock"] = clock
        lo, hi = ph["replay_start"] - 1, ph["mode0_posted"] + 1
        arm["wire"] = [x for x in frames if lo <= x[0] <= hi]
        arm["witness_error_times"] = [t for t in errs if lo <= t <= hi]
        arm["replay_0x051_per_s_device_off"] = replay_rate_device_off(frames, ph)
        iv = a.interval_ms / 1000.0
        jf = a.judge_first or a.n
        if "pulses_start" not in ph:
            arm["judge"] = {"verdict": "INCONCLUSIVE", "why": "never went live; " + gate_line(frames, ph, arm["samples"])}
        elif getattr(a, "second_witness", False):
            # B6 on two witnesses and err_n (gen-inhibit reviewer, 2026-12-17)
            cut = ph["pulses_start"] + (a.judge_first - 0.5) * iv if a.judge_first else None
            arm["judge"] = judge_two(judged_errs(errs, ph["pulses_start"], iv, a.judge_first),
                                     arm.get("pcan_witness_raw"), arm["samples"], ph, jf, iv,
                                     thread_void=arm.get("pcan_witness_void"), cut=cut, wire=arm["wire"])
        else:
            arm["judge"] = judge_threshold(judged_errs(errs, ph["pulses_start"], iv, a.judge_first),
                                           arm["samples"], ph, jf, iv)
            arm["err_rel_pulses_s"] = [round(t - ph["pulses_start"], 4) for t in errs
                                       if ph["arm_posted"] <= t <= ph["mode0_posted"]]
            pe = sorted(t for t in errs if ph["pulses_start"] - 0.3 <= t <= ph["mode0_posted"])
            if a.judge_first:
                be = [(t, (s or {}).get("drv_bus_error"), (s or {}).get("req_start"))
                      for t, s in arm["samples"] if s is not None and t >= ph["arm_posted"]]
                arm["judged_first"] = jf
                arm["all_pulses"] = XJ.per_pulse(pe, a.n, iv, be)
            if a.ecc:
                arm["ecc_page"], arm["ecc"] = ecc_entry(LF.dev_get, pe, iv, jf)
        j = arm["judge"]
        latch = short_latch(arm) if resend and short_delivery(j) else (None, None)
        if latch[1] is not None:
            # an early latch: FAIL, not re-sent (gen-inhibit reviewer, 2026-12-11)
            arm["short_latch"] = list(latch)
            arm["judge"] = j = early_latch_judge(j, latch)
        elif short_delivery(j) and tries < resend:
            rec["arms"].pop()
            tries += 1
            arm["short_try"] = tries
            arm["short_latch"] = list(latch)
            rec["short_arms"].append(arm)
            print(short_line(k, arm, tries))
            time.sleep(3.0)
            continue
        if tries:
            arm["after_short_tries"] = tries
        if k + 1 == a.arms + rec["arms_added"] and lacks_must_trip(rec["arms"]):
            if rec["arms_added"] < resend:
                rec["arms_added"] += 1
            elif j["verdict"] == "PASS":
                arm["judge"] = j = dict(j, verdict="INCONCLUSIVE", why="%s: %s %s" % (SHORT_WHY, NO_MUST_TRIP, j["why"]))
        print("arm %d (replay %s/s): %s %s | per pulse %s | bus_error deltas %s | max in window %s | latch %s %s%s" % (
            k, arm.get("replay_0x051_per_s_device_off"), j.get("verdict"), j.get("why"),
            (j.get("per_pulse") or {}).get("per_pulse"),
            (j.get("per_pulse") or {}).get("bus_error_delta_per_pulse"),
            j.get("max_in_window"), j.get("latched_reason"), j.get("latched_seen_rel_pulses_s"),
            " | re-sent after %d short" % tries if tries else ""))
        if j.get("two_witness"):
            tw = j["two_witness"]
            print("  witnesses: Kvaser %d events, PCAN %d events, pulses seen by either %d of %d; missed by the "
                  "Kvaser %s, by the PCAN %s | err_n at the latch %s, before it %s | PCAN clock slope %s ppm, n %s" % (
                      tw["kvaser_events"], tw["pcan_events"], tw["pulses"], jf, tw["kvaser_missed"][:12],
                      tw["pcan_missed"][:12], j.get("err_n_at_latch"), j.get("err_n_before_latch"),
                      (j.get("pcan_fit") or {}).get("slope_ppm"), (j.get("pcan_fit") or {}).get("n")))
            b = j.get("count_bounds")
            if b:
                print("  the device may count %d to %d: an error for the PCAN only at [pulse, id sent twice] %s, for the "
                      "device only at %s, at no witness and not proven %s" % (
                          b["low"], b["high"], b["sender_only"], b["device_end"], b["unseen_unproven"]))
        if a.judge_first and arm.get("all_pulses"):
            print("  all %d pulses: per pulse %s | bus_error deltas %s" % (
                a.n, arm["all_pulses"]["per_pulse"], arm["all_pulses"]["bus_error_delta_per_pulse"]))
        if a.ecc:
            e = arm.get("ecc") or {}
            print("  /gi_ecc: problems %s | aligned %s %s | over-counts %s | caveats %d" % (
                e.get("problems"), e.get("aligned"), e.get("why", ""), e.get("overcounts"), len(e.get("caveats") or [])))
            g, dc = e.get("liveness") or {}, e.get("dir") or {}
            print("  /gi_ecc liveness: rows %s distinct ecc %s undefined seg %s stop %s | dir TX %s RX %s "
                  "not judged %s disagree %d" % (
                      g.get("rows"), g.get("distinct_ecc"), g.get("undefined_seg"), g.get("stop"), dc.get("TX"),
                      dc.get("RX"), dc.get("not judged"), len(dc.get("disagree") or [])))
        if getattr(a, "ecc_gate", False) and k == 0:
            why = ecc_gate_stop(arm.get("ecc"))
            if why:
                rec["stopped"] = "after arm 0: %s" % why
                rec["stopped_by"] = "gate"
                print("STOPPED %s" % rec["stopped"])
                break
        if getattr(a, "stop_over_counts", None) is not None:
            why = over_count_stop(rec["arms"], a.stop_over_counts)
            if why:
                rec["stopped"] = why
                rec["stopped_by"] = "over-count"
                print("STOPPED %s" % why)
                break
        time.sleep(3.0)
        k, tries = k + 1, 0
    if resend:
        print("short arms re-sent in this call: %d" % len(rec["short_arms"]))
    if rec["arms_added"]:
        print("arms added because none had to trip: %d" % rec["arms_added"])
    if getattr(a, "stop_over_counts", None) is not None:
        rec["over_count_pulses"] = sum(len((x.get("ecc") or {}).get("overcounts") or []) for x in rec["arms"])
        print("over-count pulses in this call: %d" % rec["over_count_pulses"])
    v = [x["judge"].get("verdict") for x in rec["arms"]]
    rec["verdict"] = ("FAIL" if "FAIL" in v else "FINDING" if "FINDING" in v else
                      "PASS" if v and all(x == "PASS" for x in v) else "INCONCLUSIVE")
    if rec.get("stopped"):
        rec["verdict"] = "STOPPED"


def reset_wican_to_off():
    """Reset the WiCAN, then wait for its page in mode 0 with nothing latched.

    A trip 6 latch carries across a disarm and re-arm until a key-on (spec
    7.1), so threshold arms after the first need a cleared device; a chip
    reset clears it. Returns a record of what was done and read; `ok` says
    whether the reset is SHOWN (see reset_to_off)."""
    return reset_to_off(CC, LF.page, LF.dev_post, time.time, time.sleep, select=HOTSPOT)


def reset_to_off(cc, page, post, now, sleep, timeout_s=40.0, select=None):
    """The reset, with its proof. USB-JTAG through the WiCAN's console port (COM4 on the
    old Windows bench; GI_WICAN_DEVICE now) when the console is open, else POST
    /system_reboot (the WiCAN's USB has been unplugged since 2026-10-09). The record's
    "how" named COM4 until 2026-11-12 (the reviewer's Linux leftovers item 6).

    2026-10-16: this used to pulse COM4 and return whatever the page said. With
    USB unplugged there was no COM4, nothing reset, and every --reset-wican arm
    ran on a device still latched from the case before (baseline B6, voided).
    Now the reset counts only if the page comes back in mode 0 with an uptime
    BELOW the one read before it and nothing latched; otherwise ok is False and
    the caller does not arm.

    2026-11-16 (B5-B8 on jammer row ea762c62044cb5c6, madhouse-debian): the reboot takes
    the hotspot down, and the phone that carries the host to it (gi_wifi, the settings.ota
    backend) does not rejoin by itself: the page stayed unread for the whole 40 s, and the
    next arm's POST met "Network is unreachable". The old Windows host's own Wi-Fi rejoined
    unasked. So while the page cannot be read, select(), the backend's connect by its saved
    network (gi_wifi.select, as page_only_baseline's poll does), is called, at most once
    every SELECT_EVERY_S; each call is kept in "rejoins" (seconds after the reset, ok, why)."""
    p0 = page() or {}
    out = {"t": now(), "uptime_before_ms": p0.get("uptime_ms")}
    out["rejoin"] = ("gi_wifi.select (settings.ota's backend) while the page cannot be read, every %.0f s"
                     % SELECT_EVERY_S) if select is not None else None
    out["rejoins"] = []
    last_select = None
    if cc is not None and getattr(cc, "ser", None) is not None:
        out["how"] = "usb-jtag (WiCAN console)"
        out["pulsed"] = cc.pulse_rts(0.2)
    else:
        out["how"] = "POST /system_reboot (no WiCAN console)"
        try:
            out["posted"] = post("/system_reboot")
        except Exception as e:
            out["posted"] = "%s: %s" % (type(e).__name__, e)
    sleep(1.0)
    t_end = now() + timeout_s
    after = None
    while now() < t_end:
        p = page()
        if (p is not None and p.get("mode") == 0 and p.get("uptime_ms") is not None
                and out["uptime_before_ms"] is not None
                and p["uptime_ms"] < out["uptime_before_ms"]):
            after = p
            break
        if p is None and select is not None and (last_select is None
                                                 or now() - last_select >= SELECT_EVERY_S):
            last_select = now()
            try:
                ok, why = select()
            except Exception as e:      # noqa: BLE001 -- recorded; the page read decides
                ok, why = False, "%s: %s" % (type(e).__name__, e)
            out["rejoins"].append({"after_s": round(last_select - out["t"], 1), "ok": ok, "why": why})
        sleep(1.0)
    out["after"] = snapx(after) if after is not None else snapx(page())
    if out["uptime_before_ms"] is None:
        out["ok"], out["why"] = False, "no uptime before the reset, so a reset cannot be shown"
    elif after is None:
        out["ok"], out["why"] = False, "no page in mode 0 with a lower uptime within %.0f s" % timeout_s
    elif after.get("abort_latched"):
        out["ok"], out["why"] = False, "reset, but still latched: %r" % after.get("abort_reason")
    else:
        out["ok"], out["why"] = True, "reset shown: uptime %s -> %s ms, mode 0, nothing latched" % (
            out["uptime_before_ms"], after["uptime_ms"])
    return out


def case_rearm(a, rec, con, wit):
    """Dry INHIBIT arms, NO jammer command: error frames right after arming.

    Added 2026-10-08 after case B: on re-arms following a bus-off arm the
    witness saw 16 error frames ~0.12-0.18 s after mode 3, with no command
    sent to the jammer. --reset-wican resets the WiCAN through its console port's
    USB-JTAG (console_capture.pulse_rts) before the first arm, to tell a
    state that persists across arms from one cleared by a chip reset.
    """
    rec["jammer_commands"] = "none: the jammer is idle for this case"
    if a.reset_wican:
        r = reset_wican_to_off()
        rec["wican_reset"] = r
        rec["after_reset"] = r["after"]
        if not r["ok"]:
            rec["arms"] = []
            rec["verdict"] = "INCONCLUSIVE"
            rec["why"] = "not armed: the reset before the first arm was not shown (%s)" % r["why"]
            print(rec["why"])
            return
    rec["arms"] = []
    for k in range(a.arms):
        def body(arm, ph, tl):
            sleep_until(tl + 5.0)
        arm = arm_live(a, con, wit, k, body)
        rec["arms"].append(arm)
        ph = arm["phases"]
        frames, errs, clock = wit.clocked()
        ap = ph["arm_posted"]
        e = [t for t in errs if ap <= t <= ph["mode0_posted"]]
        arm["clock"] = clock
        arm["witness_error_times"] = [t for t in errs if ph["replay_start"] - 1 <= t
                                      <= ph["mode0_posted"] + 1]
        arm["err_rel_arm_s"] = [round(t - ap, 4) for t in e]
        lat = next(((t, s) for t, s in arm["samples"] if t > ap and s and s.get("abort_latched")),
                   None)
        st = [s for t, s in arm["samples"] if t > ap and s]
        arm["summary"] = {"errors_while_armed": len(e),
                          "latched": None if lat is None else (round(lat[0] - ap, 3),
                                                               lat[1].get("abort_reason")),
                          "max_tec": max((s.get("drv_tec") or 0) for s in st) if st else None,
                          "states": sorted(set(str(s.get("drv_state")) for s in st))}
        print("arm %d: live after %s s | %s" % (k, arm.get("went_live_after_s"), arm["summary"]))
        time.sleep(3.0)


# ------------------------------------------------- spec 7: bus-off and re-arm

TRAIL_S = 0.003      # the superseded trail window, still reported beside the content split
WINDOW_S = 30.0      # each observation window (reviewer, 2026-10-14)
MIN_VCM_PER_S = 50.0  # the replay is "running" in a window only above this


def split_0x051(frames, t0, t1):
    """(VCM 0x051 times, device 0x051 times) in [t0, t1), by CONTENT.

    The device's 0x051 is byte-identical to a VCM command (zero torque, the
    VCM's next counter), so each device frame puts two identical 0x051 next to
    each other on the wire, before the VCM's own copy (on time) or after it
    (late). The replayed slice never repeats a payload in adjacent 0x051 (its
    counter advances every frame). So a run of n adjacent identical 0x051 holds
    n - 1 device frames; the first n - 1 are booked as the device's.

    WHY NOT TIME (2026-10-14). The first version booked any 0x051 under
    TRAIL_S behind the previous one, the trail window e4 already marks
    SUPERSEDED. On the 08:23 e998385 run it booked 11, 87 and 25 frames per
    30 s as the device's while the page read bus_off at every poll: the slice
    itself has one 0x051 pair 1.9 ms apart per 12 s loop, and the replay
    thread bunches frames after a stall. LIMIT: a device frame whose VCM copy
    the replay lost is not seen (it reads as a normal counter step)."""
    fr = sorted((t, h) for t, a_, h in frames if a_ == 0x051)
    vcm, dev = [], []
    for i, (t, h) in enumerate(fr):
        mine = i + 1 < len(fr) and fr[i + 1][1] == h
        if t0 <= t < t1:
            (dev if mine else vcm).append(t)
    return vcm, dev


def trail_0x051(frames, t0, t1):
    """The superseded count: 0x051 under TRAIL_S behind the previous 0x051 in
    [t0, t1). Reported only, never judged (see split_0x051)."""
    ts = sorted(t for t, a_, _ in frames if a_ == 0x051)
    return sum(1 for p, t in zip(ts, ts[1:]) if t0 <= t < t1 and t - p < TRAIL_S)


def save_witness(path, frames, errs, clock):
    """Every kept witness frame and error frame, so a run can be judged again."""
    with gzip.open(path, "wt", encoding="ascii") as fh:
        json.dump({"clock": clock, "frames": frames, "errs": errs}, fh)
    return path


def window_states(samples, t0, t1):
    """The answered page readings in [t0, t1): [(t, drv_state, bus_on, inhibit_live)]."""
    return [(t, s.get("drv_state"), s.get("bus_on"), s.get("inhibit_live"))
            for t, s in samples if t0 <= t < t1 and s]


def judge_busoff_rearm(samples, frames, ph, reply_status, expect):
    """Spec 7, "A bus-off ends the device's part until a re-arm or a reboot"
    (2026-10-14, user). Phases (epoch): jam_start, jam_stop, rearm_posted,
    rearm_end. expect: "stays" (the build before the change: a direct re-arm
    leaves the controller bus_off) or "reinstalls" (the change: it runs again).

    Preconditions, each INCONCLUSIVE if unmet: the page read bus_off after the
    jam; each window has >= 20 answered readings; the replay runs (>= 50 VCM
    0x051/s) in the window after the re-arm, so the gate could go live.
    No-arm window [jam_stop, rearm_posted): any reading other than bus_off is
    an automatic recovery, which the spec rules out in both halves."""
    out = {"expect": expect, "reply_status": reply_status}
    boff = next((t for t, st, _, _ in window_states(samples, ph["jam_start"], ph["rearm_posted"])
                 if st == "bus_off"), None)
    out["bus_off_page_rel_jam_s"] = None if boff is None else round(boff - ph["jam_start"], 3)
    noarm = window_states(samples, ph["jam_stop"], ph["rearm_posted"])
    after = window_states(samples, ph["rearm_posted"], ph["rearm_end"])
    vcm_a, dev_a = split_0x051(frames, ph["rearm_posted"], ph["rearm_end"])
    _, dev_n = split_0x051(frames, ph["jam_stop"], ph["rearm_posted"])
    span = ph["rearm_end"] - ph["rearm_posted"]
    out.update(noarm_readings=len(noarm), after_readings=len(after),
               noarm_states=sorted(set(str(x[1]) for x in noarm)),
               after_states=sorted(set(str(x[1]) for x in after)),
               vcm_0x051_per_s_after=round(len(vcm_a) / span, 1) if span > 0 else None,
               device_0x051_noarm=len(dev_n), device_0x051_after=len(dev_a),
               trail_0x051_noarm=trail_0x051(frames, ph["jam_stop"], ph["rearm_posted"]),
               trail_0x051_after=trail_0x051(frames, ph["rearm_posted"], ph["rearm_end"]))
    # A reboot at the re-arm: uptime falls below what it was before (reviewer,
    # 2026-10-14: an install failure aborts in can.c). Checked before the reply,
    # which a reboot leaves missing.
    up_before = [s.get("uptime_ms") for t, s in samples
                 if s and t < ph["rearm_posted"] and s.get("uptime_ms") is not None]
    up_after = [(t, s.get("uptime_ms")) for t, s in samples
                if s and ph["rearm_posted"] <= t < ph["rearm_end"] and s.get("uptime_ms") is not None]
    drop = next((t for t, u in up_after if up_before and u < max(up_before)), None)
    out["reboot_after_rearm_rel_s"] = None if drop is None else round(drop - ph["rearm_posted"], 3)
    last_after = next((s for t, s in reversed(samples)
                       if s and ph["rearm_posted"] <= t < ph["rearm_end"]), None) or {}
    out["after_mode_self_off"] = [last_after.get("mode"), last_after.get("self_off")]
    run_after = next((x for x in after if x[1] == "running" and x[2] is True), None)
    live_after = next((x for x in after if x[3]), None)
    out["running_after_rel_rearm_s"] = None if run_after is None else round(run_after[0] - ph["rearm_posted"], 3)
    out["live_after_rel_rearm_s"] = None if live_after is None else round(live_after[0] - ph["rearm_posted"], 3)
    out["first_device_0x051_after_rel_rearm_s"] = (round(dev_a[0] - ph["rearm_posted"], 3)
                                                   if dev_a else None)
    if boff is None:
        # the device's, unless no page read was answered (device silent): the count is the
        # record the gen-inhibit reviewer's ruling reads (2026-11-19, arm_rulings.b7_arm)
        out["verdict"] = ("INCONCLUSIVE: the page never read bus_off after the jam (%d answered readings "
                          "from the jam to the re-arm)"
                          % len(window_states(samples, ph["jam_start"], ph["rearm_posted"])))
    elif len(noarm) < 20 or len(after) < 20:
        out["verdict"] = "INCONCLUSIVE: too few answered readings (%d no-arm, %d after)" % (len(noarm), len(after))
    elif any(x[1] != "bus_off" for x in noarm) or dev_n:
        out["verdict"] = ("NOT AS SPECIFIED: recovered with no arm (states %s, device 0x051 %d)"
                          % (out["noarm_states"], len(dev_n)))
    elif out["vcm_0x051_per_s_after"] is None or out["vcm_0x051_per_s_after"] < MIN_VCM_PER_S:
        out["verdict"] = ("INCONCLUSIVE: the replay was not running after the re-arm (%s VCM 0x051/s)"
                          % out["vcm_0x051_per_s_after"])
    elif drop is not None:
        out["verdict"] = ("NOT AS SPECIFIED: the device rebooted at the re-arm (uptime fell, %.1f s "
                          "after it; an install failure)" % (drop - ph["rearm_posted"]))
    elif reply_status == 400:
        out["verdict"] = ("NOT AS SPECIFIED: 400 'cannot arm' -- the specified refusal when the "
                          "controller is not running after the reinstall (page after: mode %s, "
                          "self_off %r)" % tuple(out["after_mode_self_off"]))
    elif reply_status != 200:
        out["verdict"] = "NOT AS SPECIFIED: the re-arm answered %s, not 200" % reply_status
    elif expect == "stays":
        if run_after is None and not dev_a and all(x[1] == "bus_off" for x in after):
            out["verdict"] = "FAILS AS EXPECTED: 200, still bus_off for %.0f s, no device 0x051" % span
        else:
            out["verdict"] = ("NOT AS EXPECTED: the old build came back (states %s, device 0x051 %d)"
                              % (out["after_states"], len(dev_a)))
    else:
        if run_after is not None and live_after is not None and dev_a:
            out["verdict"] = "AS SPECIFIED: running and bus_on, live, device 0x051 on the wire"
        elif run_after is not None:
            out["verdict"] = ("SEE ARM: running and bus_on after the re-arm, but not live "
                              "(live %s, device 0x051 %d); the gate's reason is in the readings"
                              % (live_after is not None, len(dev_a)))
        else:
            out["verdict"] = "NOT AS SPECIFIED: still %s after the re-arm" % out["after_states"]
    return out


LATCH_FIELDS = ("mode", "inhibit_live", "abort_latched", "abort_reason", "arm_block", "bus_on",
                "self_off", "err_burst", "err_n", "uptime_ms")


def latch_fields(p):
    """The page's arm/abort/latch fields and the driver state, with the read time."""
    if p is None:
        return {"t": time.time(), "answered": False}
    out = {k: p.get(k) for k in LATCH_FIELDS}
    out["drv_state"] = (p.get("drv") or {}).get("state")
    out["t"] = time.time()
    return out


def restore_controller():
    """mode 0, then an arm, until the page reads running and bus_on; then mode 0.
    A reboot if that fails. Returns what was done and read (reviewer step 4)."""
    out = {"t": time.time(), "method": "mode 0 then arm"}
    LF.dev_post("/gen_inhibit_set?mode=0")
    time.sleep(1.0)
    LF.dev_post("/gen_inhibit_set?mode=3")
    t_end = time.time() + 10.0
    ok = None
    while time.time() < t_end:
        s = snapx(LF.page())
        if s and s.get("drv_state") == "running" and s.get("bus_on") is True:
            ok = s
            break
        time.sleep(0.5)
    LF.dev_post("/gen_inhibit_set?mode=0")
    out["running_after_arm"] = ok
    if ok is None:
        out["method"] = "reboot (mode 0 then arm did not bring the controller back)"
        p0 = LF.page() or {}
        out["uptime_before_ms"] = p0.get("uptime_ms")
        try:
            LF.dev_post("/system_reboot")
        except Exception as e:
            out["reboot_post"] = "%s: %s" % (type(e).__name__, e)
        t_end = time.time() + 40.0
        time.sleep(3.0)
        while time.time() < t_end:
            p = LF.page()
            if p is not None and p.get("uptime_ms") is not None and (
                    out["uptime_before_ms"] is None or p["uptime_ms"] < out["uptime_before_ms"]):
                out["after_reboot"] = {"uptime_ms": p.get("uptime_ms"),
                                       "reset_reason": p.get("reset_reason"), "mode": p.get("mode")}
                break
            time.sleep(1.0)
    return out


def case_busoff_rearm(a, rec, con, wit):
    """Spec 7 re-arm after bus-off (reviewer's method, 2026-10-14), per arm:
    replay (PCAN, auto_reset on, so it resumes after the jam), mode 3, wait live,
    TRAIN to bus-off, stop; 30 s with no arm; POST mode=3 directly, the reply
    kept whole (shared/bench http_probe.raw_request, gen-inhibit's raw_http_probe.py until
    shared/bench 2026.12.04.2); 30 s; restore (mode 0 then arm, or a reboot)."""
    import gi_core_pin
    gi_core_pin.use_bench()
    from vtrux_bench.run import http_probe as HP
    if a.expect is None:
        raise SystemExit("busoff-rearm needs --expect stays|reinstalls")
    rec["expect"] = a.expect
    rec["replay_source"] = "PCAN: lowid_flood_skip_bench.build_stimulus (the interlock slice), auto_reset on, and a BUSOFF reading re-opens the channel (PcanStatus recover, pcan_reopen)"
    rec["x2_state_rule6"] = "jammer"
    rec["arms"] = []
    for k in range(a.arms):
        arm, ph = {"n": k}, {}
        pc, th, stats, st, tx = replay_start(seconds=150.0, auto_reset=True)
        ph["replay_start"] = time.time()
        pol = Poller(every=1.0)
        pol.start()
        try:
            time.sleep(3.0)
            LF.dev_post("/gen_inhibit_set?mode=3")
            ph["arm_posted"] = time.time()
            tl = wait_live()
            arm["went_live_after_s"] = None if tl is None else round(tl - ph["arm_posted"], 2)
            if tl is not None:
                sleep_until(tl + 3.0)
                ack = train(con, a.w, a.p, a.ms)
                arm["ack"] = ack[1]["raw"] if ack else None
                ph["jam_start"] = ack[0] if ack else time.time()
                ph["jam_stop"] = ph["jam_start"] + a.ms / 1000.0
                sleep_until(ph["jam_stop"] + WINDOW_S)
                # The abort/latch fields either side of the re-arm (reviewer,
                # 2026-10-14): a device that reinstalls but does not go live is
                # then told apart -- a trip still latched, or a controller off the bus.
                arm["page_before_rearm"] = latch_fields(LF.page())
                ph["rearm_posted"] = time.time()
                r = HP.raw_request(RHP_HOST, "/gen_inhibit_set?mode=3", timeout=10.0, method="POST")
                arm["rearm_reply"] = r
                arm["page_after_rearm"] = latch_fields(LF.page())
                sleep_until(ph["rearm_posted"] + WINDOW_S)
                ph["rearm_end"] = time.time()
                arm["restore"] = restore_controller()
        finally:
            ph["mode0_posted"] = time.time()
            LF.dev_post("/gen_inhibit_set?mode=0")
            time.sleep(1.0)
            pol.stop_flag.set()
            pol.join(timeout=3.0)
            replay_stop(pc, th, st, tx)
        arm["phases"] = ph
        arm["samples"] = pol.samples
        arm["pcan_status_changes"] = st.changes
        arm["pcan_reopens"] = st.reopens
        arm["replay_stats"] = dict(stats)
        frames, errs, clock = wit.clocked()
        arm["clock"] = clock
        if "rearm_end" in ph:
            st_line = (arm["rearm_reply"].get("status_line") or "").split()
            status = int(st_line[1]) if len(st_line) > 1 and st_line[1].isdigit() else None
            arm["judge"] = judge_busoff_rearm(pol.samples, frames, ph, status, a.expect)
            arm["x051_per_s"] = {name: round(len(split_0x051(frames, t0, t1)[0]) / (t1 - t0), 1)
                                 for name, t0, t1 in (("before_jam", ph["arm_posted"], ph["jam_start"]),
                                                      ("noarm", ph["jam_stop"], ph["rearm_posted"]),
                                                      ("after", ph["rearm_posted"], ph["rearm_end"]))}
        else:
            arm["judge"] = {"verdict": "INCONCLUSIVE: never went live before the jam; " + gate_line(frames, ph, pol.samples)}
        arm["witness_error_count"] = sum(1 for t in errs if ph["replay_start"] - 1 <= t <= ph["mode0_posted"] + 1)
        rec["arms"].append(arm)
        print("arm %d: %s | restore %s" % (k, arm["judge"]["verdict"],
                                           (arm.get("restore") or {}).get("method")))
        time.sleep(3.0)
    v = [x["judge"]["verdict"] for x in rec["arms"]]
    rec["verdict"] = ("NOT AS SPECIFIED" if any(x.startswith("NOT") for x in v)
                      else "INCONCLUSIVE" if any(x.startswith("INCONCLUSIVE") for x in v)
                      else v[0].split(":")[0] if len(set(x.split(":")[0] for x in v)) == 1 else "SEE ARMS")


RHP_HOST = "192.168.80.1"

CASES = {"busoff": case_busoff, "livetrain": case_livetrain, "threshold": case_threshold,
         "rearm": case_rearm, "busoff-rearm": case_busoff_rearm}


def build_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument("case", choices=sorted(CASES))
    ap.add_argument("--power", required=True,
                    help="how the WiCAN is powered, recorded as given (since 2026-10-12; "
                         "it was a fixed 'USB only (PC)', wrong once USB was unplugged)")
    ap.add_argument("--jammer", required=True,
                    help="what the X2 runs, as the step that flashed it names it, recorded as given "
                         "(since 2026-11-16; it was a fixed 'x2_jammer bb20e4a37b64 / md5 a89ece8c...', "
                         "wrong once the jammer's ESP-IDF port is flashed)")
    ap.add_argument("--arms", type=int, default=3)
    ap.add_argument("--control", action="store_true")
    ap.add_argument("--w", type=int, default=20)
    ap.add_argument("--p", type=int, default=200)
    ap.add_argument("--ms", type=int, default=3000)
    ap.add_argument("--n", type=int, default=200)          # spec 7's 200 (10 and 1000 ms until 2026-12-16)
    ap.add_argument("--interval-ms", type=int, default=48)
    ap.add_argument("--lead-s", type=float, default=5.0,
                    help="threshold: seconds live before the pulses start")
    ap.add_argument("--reset-wican", action="store_true",
                    help="rearm: one USB-JTAG reset before the first arm; threshold: "
                         "one before EVERY arm, since a trip 6 latch survives re-arming. "
                         "Needs GI_OTA_SETTINGS (gi_wifi): the hotspot is rejoined through it "
                         "after each reboot")
    ap.add_argument("--judge-first", type=int, default=None,
                    help="threshold: judge trip 6 on the first N pulses only (B6 investigation: "
                         "--n 29 --judge-first 10 at trip 6's old 10; at 200, e.g. --n 290 "
                         "--judge-first 200 --interval-ms 48); every pulse is still recorded")
    ap.add_argument("--ecc", action="store_true",
                    help="threshold: read /gi_ecc (the _ecc measurement build) after each arm; "
                         "needs --reset-wican")
    ap.add_argument("--ecc-gate", action="store_true",
                    help="threshold: stop after the first arm if its /gi_ecc page fails the liveness "
                         "gate (gi_ecc.liveness); exit 3. Needs --ecc")
    ap.add_argument("--stop-over-counts", type=int, default=None,
                    help="threshold: stop at the end of the arm where this call's over-count pulses "
                         "(from each arm's /gi_ecc summary) reach N; exit 4. Needs --ecc")
    ap.add_argument("--resend-short", type=int, default=0,
                    help="threshold: re-send an arm whose delivery fell short (fewer error frames "
                         "than pulses, one per group) up to N times; the short arm is recorded and "
                         "printed as a 'short arm' line, never judged (gen-inhibit reviewer, B6 ruling (b), "
                         "2026-12-11); a short arm with a latch is not re-sent but judged FAIL (an early "
                         "latch; gen-inhibit reviewer, 2026-12-11)")
    ap.add_argument("--second-witness", action="store_true",
                    help="threshold: the PCAN is B6's second witness, and each arm is judged on both "
                         "witnesses' error events and the page's err_n (judge_two; the gen-inhibit "
                         "reviewer, 2026-12-17, after bench run 1fe2)")
    ap.add_argument("--want-sha", default=None,
                    help="refuse unless the WiCAN's /gen_inhibit elf_sha256 is this")
    ap.add_argument("--no-wican-console", action="store_true",
                    help="no console capture of the WiCAN; resets go by POST /system_reboot")
    ap.add_argument("--expect", choices=("stays", "reinstalls"), default=None,
                    help="busoff-rearm: 'stays' on the build before the spec 7 change "
                         "(a direct re-arm leaves the controller bus_off), 'reinstalls' after it")
    return ap


def session_record(a, build, decoder, serial_devices):
    """The record's opening fields. The jammer and the power are recorded as the caller
    gives them (--jammer, --power): nothing here knows which image the X2 runs."""
    return {"when": time.strftime("%Y%m%dT%H%M%S"), "case": a.case, "args": vars(a),
            "build": build, "power": a.power, "decoder": decoder,
            "jammer": "X2 CAN1, %s" % a.jammer,
            "witness": "Kvaser, normal mode", "serial_devices": serial_devices}


def run_guarded(case, a, rec, con, wit):
    """Run one case. If the witness is on receipt time when a judgement asks for its
    times (Witness.clocked() raises WC.ReceiptClock), the run is VOID: arms judged
    before that keep their judge in the record, and the run's verdict is the VOID. So is a
    witness whose loop died (PW.WitnessFailed, 2026-11-19)."""
    try:
        case(a, rec, con, wit)
    except WC.ReceiptClock as e:
        WC.void(rec, e.note)
        print(rec["verdict"])
    except PW.WitnessFailed as e:
        rec["verdict"] = PW.void_verdict(e.reason)
        rec["why"] = "witness: %s" % e.reason
        print(rec["verdict"])


def hotspot_refusal(a, environ=None):
    """Why --reset-wican cannot run, or None, setting HOTSPOT (2026-11-16). A reset reboots
    the WiCAN and takes its hotspot down; the host gets back to it only through the Wi-Fi
    backend settings.ota chooses (gi_wifi, GI_OTA_SETTINGS), which is never left to rejoin
    by itself. Without a usable block the reset could not be shown, so it refuses before
    the bench is touched. Without --reset-wican nothing is read and HOTSPOT stays None."""
    global HOTSPOT
    HOTSPOT = None
    if not a.reset_wican:
        return None
    import gi_wifi as GW
    try:
        cfg = GW.from_env(environ)
    except GW.Refused as e:
        return "--reset-wican rejoins the hotspot after each reboot through gi_wifi: %s" % e
    HOTSPOT = lambda: GW.select(cfg)
    return None


REJUDGE = "rejudge-livetrain"


def rejudge_livetrain(path, out=print):
    """Re-judge a livetrain record's arms with this file's judge, off the bench, printing the
    lines a live run prints (the suite's B5 reads them) and its verdict line. An arm whose
    witness was not on a judging clock ends it VOID, as the live run's Witness.clocked()
    did. Returns 0, or 2 for a record that is not a livetrain one (nothing printed but why)."""
    with open(path, encoding="utf-8") as fh:
        rec = json.load(fh)
    if rec.get("case") != "livetrain" or not isinstance(rec.get("arms"), list):
        out("REFUSED: %s is not a livetrain record" % os.path.basename(path))
        return 2
    ms = (rec.get("args") or {}).get("ms")
    out("rejudged from %s (its own verdict %s); jam start: %s" % (
        os.path.basename(path), rec.get("verdict"), JAM_START_FROM))
    v = []
    for k, arm in enumerate(rec["arms"]):
        if not WC.judgeable(arm.get("clock")):
            out("verdict %s" % WC.void_verdict(arm.get("clock")))
            return 0
        jph = judge_livetrain_arm(arm, arm["wire"], arm["witness_error_times"], ms, rec.get("decoder"))
        for line in livetrain_lines(arm.get("n", k), arm, jph or arm["phases"]):
            out(line)
        v.append(arm["judge"].get("verdict"))
    out("verdict %s" % ("FAIL" if "FAIL" in v else "SEE ARMS"))
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == REJUDGE:
        if len(sys.argv) != 3:
            print("usage: x2_jam_cases.py %s <x2_jam_livetrain_*.json>" % REJUDGE)
            return 2
        return rejudge_livetrain(sys.argv[2])
    a = build_parser().parse_args()
    if a.case == "threshold":
        why = threshold_refusal(a)
        if why:
            print("REFUSED: %s" % why)
            return 2
    why = hotspot_refusal(a)
    if why:
        print("REFUSED: %s (nothing run, no record)" % why)
        return 2
    p = LF.page()
    if p is None or p.get("mode") != 0:
        print("FAIL: device must be in mode 0")
        return 1
    build, why = identity(p, a.want_sha)
    if why:
        print("REFUSED: %s" % why)
        return 2
    # the boards' ports by their USB IDs (DEVICES-SPEC S1; gen-inhibit reviewer,
    # 2026-11-12): the X2's always, the WiCAN's only for its console capture. No device,
    # or not exactly one, refuses before anything opens (exit 2, no record).
    import gi_serial as GS
    serial_devices = {}

    def port_of(board):
        serial_devices[board] = GS.resolve(board)
        return serial_devices[board]["port"]
    try:
        x2_port = port_of("x2")
        if not a.no_wican_console:
            port_of("wican")
    except GS.Refused as e:
        print("REFUSED: %s (nothing run, no record)" % e)
        return 2
    rec = session_record(a, build, gi_diag.run_identity(), serial_devices)
    global CC
    from console_capture import ConsoleCapture
    CC = start_wican_console(a, ConsoleCapture, port_of)      # every live arm (reviewer 2026-10-08)
    con = XJ.Console(x2_port)
    con.start()
    wit = None
    time.sleep(0.5)
    try:
        wit = Witness()
        wit.start()
        time.sleep(1.0)
        run_guarded(CASES[a.case], a, rec, con, wit)
    finally:
        try:
            con.send("STOP")
            time.sleep(0.3)
        except Exception:
            pass
        try:
            LF.dev_post("/gen_inhibit_set?mode=0")
        except Exception:
            pass
        rec["console"] = XJ._console_dump(con)
        con.stop_flag.set()
        con.join(timeout=2.0)
        if wit is not None:
            wit.close()         # stopped and joined first, so its death is known
            rec["witness_proc"] = getattr(wit, "proc_info", None)
            frames, errs, clock = wit.recorded()     # on either clock, labelled: kept, not judged
            rec["witness_clock"] = clock
            rec["witness_err_total"] = len(errs)
            rec["witness_not_bus_error_frames"] = wit.not_bus_errors
            rec["witness_frames_kept"] = len(frames)
            os.makedirs(RUNS, exist_ok=True)
            rec["witness_file"] = os.path.basename(save_witness(
                os.path.join(RUNS, "x2_jam_%s_%s_witness.json.gz" % (a.case, rec["when"])),
                frames, errs, clock))
        rec["post"] = snapx(LF.page())
        rec["live_totals"] = live_totals(rec.get("arms") or [])
        fields, line = console_totals(CC)
        rec.update(fields)
        print("live totals %s; %s" % (rec["live_totals"], line))
        os.makedirs(RUNS, exist_ok=True)
        path = os.path.join(RUNS, "x2_jam_%s_%s.json" % (a.case, rec["when"]))
        with open(path, "x", encoding="ascii", errors="replace") as fh:
            json.dump(rec, fh, indent=1)
        print("verdict %s %s" % (rec.get("verdict"), rec.get("why", "")))
        print("wrote", path)
    # 3: the --ecc-gate stopped the run after its first arm; 4: --stop-over-counts stopped
    # it after the arm that reached N (b6_ecc_run.sh stops the session on either).
    return 4 if rec.get("stopped_by") == "over-count" else 3 if rec.get("stopped") else 0


if __name__ == "__main__":
    sys.exit(main())
