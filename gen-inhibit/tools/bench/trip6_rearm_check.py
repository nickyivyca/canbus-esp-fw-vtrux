"""Trip 6 across a re-arm: an expired burst must not trip, a recent one must (spec 7).

Gen-inhibit tester, 2026-10-10 (reviewer's request, the trip 6 fix check). Spec 7,
"How the window moves" (user, 2026-10-08):
  - "Only a key-on (7.1) clears the error history. Arming, an explicit re-arm and
    going live do not."
  - "Error frames are recorded whenever the device is armed ... if 10 error frames
    fell in the 10 s before going live, it fires at the first live check." (200 error
    events from 2026-12-13, user, Q95; here from 2026-12-16: TRIP6_N, error_events.)
  - "Only a recent burst trips ... After a trip 6 latch, a re-arm can therefore go
    live once the bus has been free of a qualifying burst for 10 s."

Replaces the inline check of 19:22 (runs/trip6_rearm_check_20261010T192221.json),
which found the first re-arm after a latch tripping on an expired burst.

Adapters (bench-holder.md): the PCAN loops the interlock slice (key on throughout,
so no key-off -> key-on edge can clear the history) and witnesses: it counts error
frames and the device's 0x051 (the PCAN does not receive its own frames, and the
slice holds no 0x051). The error source is the X2 jammer's pulse train (x2_jammer/, test
equipment, NOT FOR VEHICLE; the X2 under x2_flash_custody's custody, the suite's man_jammer
group): PULSES --pulse-us --pulses --interval-ms on its console, one error frame a pulse.

THE FLOOD SOURCE (the gen-inhibit reviewer, 2026-12-17, after bench run 1fe2; answer 2 (a)). Until
then the source was canmain (CAN1's Innomaker) at 250 kbit, wrong_bitrate_errors.burst, held for
the run by kvaser_bus.innomaker_held, each burst measured by burst_measures (condition 5,
2026-11-18). Spec 7's 200 events (Q95) are out of its reach: a burst's libusb open took about
1.3 s, and its back-to-back error frames grouped into a few events (1fe2: 43 and 101 events a
flood of 12 bursts), so every judged arm was VOID. Spec 12.4 calls the wrong bit rate "one way
to test it, not the only one", and B10 tests the error history across a re-arm, not the source.
So the jammer's pulses replace the bursts, and condition 5 and burst_measures drop out of B10. The
Kvaser is still brought down and read back at the start (an up kvaser link ACKs with no socket
open), as the segment's known state.

SEQUENCE, one process. A flood is one PULSES command: --pulses pulses (230) --interval-ms apart
(25 ms, 5.75 s), so that 200 events clear the count with a margin for short deliveries (a pulse
the witness does not see; 30 here). It must make 200 witness error events whose span, the 1st to
the 200th, is at least 0.25 s inside 10 s (spec 7: a check judged from the bus keeps that far from
the edge; QUALIFY_S), else the arms after it are VOID (NO_FLOOD). The reviewer's example was 215
pulses 44 ms apart; their 200 span 8.756 s, so A3, armed 2 s after the last and gated about 1.7 s
later, would see only about 145 in its 10 s, and its expected trip would not be due. flood_refusal
refuses, before the bench is touched, arguments whose 200 pulses could not qualify, could not reach
A3's gate (GATE_S), or that the jammer refuses:
  A0 flood:   arm (mode 3), wait live, the pulses -> trip 6 latches; mode 0.
  A1 expired: re-arm --expired-gap s after the last witness error frame. Must go
              live with no trip. This is the arm that tripped on cc34c80: the arm
              before it saw error frames, which is the defect's precondition.
  A2 flood:   mode 0, re-arm, wait live, the pulses -> latches; mode 0 at once.
  A3 recent:  re-arm --recent-gap s after the last error frame, so the burst is
              well inside 10 s at the first live check. Must trip at it.
  A4 expired: mode 0, re-arm --expired-gap s after A2's last error frame. Must go
              live with no trip (A3's latch cleared by the re-arm, burst expired).
Each arm is polled at --poll-hz from the arm POST for --arm-s s.

THE SLICE'S 0x617 ACROSS A RE-ARM (2026-11-20, the gen-inhibit reviewer's answer to the run (C)
report). Every arm posts mode 3 at least REARM_QUIET_S after the slice last stopped, longer than
the 1.0 s 0x617 goes stale in, so the gate can pass only on the new slice's 0x617 (first 0.143 s
in, then every 0.25 s) and not on the last one of the slice before: run C's A4 was armed ~0.8 s
after A3's slice stopped, went live 0.139 s later and was aborted "0x617 went stale while live".
The Player's host send times of 0x617 are kept (host_0x617_sent_s; the PCAN sends the slice and
does not receive its own frames, so the witness has none) and each arm's gaps over 1.0 s printed.
An expired arm that went live (a read live, a device 0x051 or tx_ok in mode 3) and was then
aborted other than by trip 6 is as specified for B10, its abort and reason in the arm line's
aborts: B10's property is that an expired arm goes live and trip 6 does not latch (the gen-inhibit
reviewer's rulings on the run (C) fixes, 2026-11-20; it read UNCLEAR for a day). Live then trip 6
stays NOT as specified, and never live is told apart from it.

    python3.13 -B trip6_rearm_check.py --x2 jammer --jammer "..." --power "..."
Writes runs/trip6_rearm_check_<stamp>.json.
"""
import argparse
import json
import os
import sys
import time
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import witness_clock as WC  # noqa: E402  the PCAN's own stamps, mapped (A2 (a), 2026-11-11)
import proc_witness as PW  # noqa: E402  the witness out of the Player's process (2026-11-19)
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
TRIP6 = "error-frame rate exceeded"
RECENT_MAX_S = 8.0     # an A3 arm later than this after the burst is too near the 10 s edge
# Spec 7 trip 6 (user, 2026-12-13, Q95; here 2026-12-16, 10 error frames before): 200 or more error
# events within 10 s, inclusive, an event being every error within W (200 us, Q65) of its first.
# A flood is the jammer's pulse train (2026-12-17; 12 canmain bursts from 2026-12-16, one before),
# and an arm after a flood whose witness error frames do not make 200 events within QUALIFY_S is
# VOID: no qualifying burst to expire or to trip on. Grouping the witness's frames can only merge
# them, never add an event the bus did not have.
TRIP6_N = 200
TRIP6_WINDOW_S = 10.0
EVENT_W_S = 200e-6
# Spec 7: a check judged from the bus keeps the span of its 1st to 200th event at least this far
# from 10 s (the gen-inhibit reviewer, 2026-12-17, for B10's flood). A flood qualifies when 200 of its
# witness's events lie within QUALIFY_S.
FLOOD_BAND_S = 0.25
QUALIFY_S = TRIP6_WINDOW_S - FLOOD_BAND_S
# The jammer refuses PULSES unless n x interval + 100 ms <= 30 s (x2_jam_cases.JAMMER_MAX_MS).
JAMMER_MAX_MS = 30000


# A3 (recent) must find 200 events in the 10 s before its gate passes, which is --recent-gap after the
# flood's last error frame plus the arm's way to the gate: live 1.57-1.71 s after the arm POST on
# this bench (bench run 1fe2: B3's OFF first answer 1.57 s, A1r boot to live 1.62-1.71 s), taken as
# GATE_S. So the last 200 pulses must span at most QUALIFY_S - recent gap - GATE_S.
GATE_S = 2.0


def flood_refusal(pulses, interval_ms, recent_gap=2.0):
    """Why a flood of `pulses` pulses `interval_ms` apart cannot run, or None: fewer than 200 pulses
    never make 200 events; 200 pulses spanning more than QUALIFY_S could never qualify; 200 pulses
    spanning more than A3 can reach (recent_gap + GATE_S before its gate) would leave A3 under 200
    events, so its expected trip would not be due; and the jammer's own limit. Refused before the
    bench is touched."""
    if pulses < TRIP6_N:
        return "--pulses %d: fewer than spec 7's %d never make a qualifying flood" % (pulses, TRIP6_N)
    if interval_ms <= 0:
        return "--interval-ms %s is not above 0" % interval_ms
    span = (TRIP6_N - 1) * interval_ms / 1000.0
    if span > QUALIFY_S:
        return ("%d pulses %d ms apart span %.3f s, over %.2f s (%g s less spec 7's %.2f s band): no flood "
                "of them could qualify" % (TRIP6_N, interval_ms, span, QUALIFY_S, TRIP6_WINDOW_S, FLOOD_BAND_S))
    reach = recent_gap + GATE_S + span
    if reach > QUALIFY_S:
        return ("%d pulses %d ms apart span %.3f s; with A3 armed %g s after the last and its gate %g s later "
                "that is %.3f s, over %.2f s: A3 would not see %d events before its gate"
                % (TRIP6_N, interval_ms, span, recent_gap, GATE_S, reach, QUALIFY_S, TRIP6_N))
    if pulses * interval_ms + 100 > JAMMER_MAX_MS:
        return "PULSES %d x %d ms + 100 ms is over the jammer's %d ms limit" % (pulses, interval_ms, JAMMER_MAX_MS)
    return None


def error_events(errs, w_s=EVENT_W_S):
    """Spec 7's error events from error-frame times: each event's first time. Every later frame
    within w_s of the event's first (inclusive; the difference rounded to 1 ns) belongs to it."""
    out = []
    for t in sorted(errs):
        if not out or round(t - out[-1], 9) > w_s:
            out.append(t)
    return out


def trip6_time(events, n=TRIP6_N, window_s=TRIP6_WINDOW_S):
    """The first event time at which n events lie within window_s (inclusive), or None."""
    return next((events[i] for i in range(n - 1, len(events)) if events[i] - events[i - n + 1] <= window_s),
                None)


NO_FLOOD = "VOID: the flood before it made no qualifying burst (fewer than %d witness error events within %g s)" % (
    TRIP6_N, QUALIFY_S)


ID_0x617 = 0x617
# 0x617 older than this aborts a live arm; the gen-inhibit reviewer's figure for the gaps to find
# (answer to the run (C) report, 2026-11-20: "every gap over 1.0 s")
STALE_0x617_S = 1.0
# Every arm posts mode 3 at least this long after the slice last stopped, so the gate cannot pass
# on the previous slice's last 0x617 and then go stale before the new slice's first (run C's A4:
# armed ~0.8 s after A3's slice stopped, live 0.139 s later, aborted "0x617 went stale while live").
REARM_QUIET_S = 1.5


def went_live(reads, device_0x051):
    """Whether the arm went live: a page read live, a device 0x051 on the witness since the arm,
    or tx_ok above 0 on a read in mode 3 (tx_ok restarts at the arm; a read still in the old mode
    can carry the last arm's count). A live spell shorter than the 5 Hz reads is seen by the last
    two (run C's B10 A4: tx_ok 6, first 0x051 0.139 s after the arm, no read live)."""
    return (any(r.get("live") for r in reads) or bool(device_0x051)
            or any(r.get("mode") == 3 and isinstance(r.get("tx_ok"), int) and r["tx_ok"] > 0 for r in reads))


def judge_expired(reads, errors_since_arm, device_0x051=0, qualified=True):
    """An arm whose last burst has expired: live, and never the trip 6 abort.
    qualified: the flood before it made a qualifying burst on the witness; if not -> VOID (NO_FLOOD).
    A new error frame since arming would make a trip legitimate -> VOID. Live, then aborted by
    something other than trip 6 has shown B10's property (live, no trip 6 latch), so it is as
    specified, its abort and reason in the arm line's aborts (the gen-inhibit reviewer, 2026-11-20);
    went_live tells it apart from never live."""
    if not qualified:
        return NO_FLOOD
    if errors_since_arm:
        return "VOID: %d witness error frames since arming" % errors_since_arm
    if any(r.get("abort") == TRIP6 for r in reads):
        return "NOT as specified: trip 6 on an expired burst"
    if not went_live(reads, device_0x051):
        return "NOT as specified: never live"
    return "as specified"


def host_0x617_gaps(sent, armed_at, end_at, over=STALE_0x617_S):
    """The slice's 0x617 around an arm, from the Player's host send times (not wire times; the
    witness PCAN is the sender and does not receive its own frames): {"last_before_arm_s",
    "first_after_arm_s" (each from the arm), "gaps_over_s": [[send, gap], ...]} for every gap over
    `over` between consecutive sends from the last before the arm to the arm's end. All times on
    the run's clock (s from t0)."""
    sent = sorted(sent)
    before = [t for t in sent if t < armed_at]
    span = before[-1:] + [t for t in sent if armed_at <= t <= end_at]
    after = [t for t in sent if armed_at <= t <= end_at]
    return {"last_before_arm_s": round(before[-1] - armed_at, 4) if before else None,
            "first_after_arm_s": round(after[0] - armed_at, 4) if after else None,
            "gaps_over_s": [[round(p, 4), round(q - p, 4)] for p, q in zip(span, span[1:]) if q - p > over]}


def judge_recent(reads, arm_after_last_error_s, device_0x051, qualified=True):
    """An arm made inside 10 s of a qualifying burst. Spec 7, "Checked before going live"
    (user, 2026-10-10): trip 6 is checked each time the gate passes, BEFORE going live,
    so it latches there, the device never goes live and no inhibit frame is sent.
    device_0x051: the witness's device 0x051 since the arm POST. (Until 2026-10-10 the
    check came after the first answer, and one frame before the latch was accepted.)
    qualified: the flood before it made a qualifying burst on the witness; if not -> VOID."""
    if not qualified:
        return NO_FLOOD
    if arm_after_last_error_s is None or arm_after_last_error_s > RECENT_MAX_S:
        return "VOID: armed %s s after the burst (needs <= %g)" % (arm_after_last_error_s, RECENT_MAX_S)
    if not any(r.get("abort") == TRIP6 for r in reads):
        return "NOT as specified: no trip 6"
    if device_0x051:
        return "NOT as specified: %d inhibit frame(s) sent before the latch" % device_0x051
    if any(r.get("live") for r in reads):
        return "NOT as specified: went live before the latch"
    return "as specified"


# Spec 11, "Trip 6's error history is reported" (user, 2026-10-12): err_n (error frames
# recorded in the 10 s before the reading), err_age_ms (since the newest, null if none
# since key-on), err_burst (trip 6's test evaluated at the reading, "so it shows ahead of
# time that going live would latch trip 6"). Read once just before each re-arm.
AGE_TOL_S = 0.5        # test tolerance: witness host timestamps vs the device's own clock
ERR_FIELDS = ("err_n", "err_age_ms", "err_burst")


def judge_history(pre, gap_s, expect_recent, events_in_10s=None):
    """The history fields on the page read just before a re-arm, gap_s after the last
    witness error frame. A recent arm (A3) follows a qualifying burst: err_burst true and
    err_n at least 1; err_n is 200 (it counts at most 200, so 200 means 200 or more; spec 11,
    Q95) when events_in_10s, the witness's error events from 10 s - AGE_TOL_S before the read
    up to it, is 200 or more. An expired arm (A1, A4) is 15 s after: err_burst false and err_n
    0 (so an err_n above its cap of 200 fails either way). err_age_ms within AGE_TOL_S of the witness's gap. (Until
    2026-12-16: err_n >= 10, spec 7's old count.)"""
    if pre is None or any(k not in pre for k in ERR_FIELDS):
        return "UNRESOLVED: the page carries no %s" % "/".join(ERR_FIELDS)
    if gap_s is None:
        return "VOID: no witness error frame to measure the age against"
    bad = []
    if pre["err_age_ms"] is None:
        bad.append("err_age_ms null after a burst since key-on")
    elif abs(pre["err_age_ms"] / 1000.0 - gap_s) > AGE_TOL_S:
        bad.append("err_age_ms %s against the witness's %.3f s" % (pre["err_age_ms"], gap_s))
    if expect_recent:
        if pre["err_burst"] is not True:
            bad.append("err_burst %r %.3f s after a qualifying burst" % (pre["err_burst"], gap_s))
        if not isinstance(pre["err_n"], int) or pre["err_n"] < 1:
            bad.append("err_n %r after a qualifying burst" % pre["err_n"])
        elif events_in_10s is not None and events_in_10s >= TRIP6_N and pre["err_n"] != TRIP6_N:
            bad.append("err_n %r with %d witness error events in the last 10 s" % (pre["err_n"], events_in_10s))
    else:
        if pre["err_burst"] is not False:
            bad.append("err_burst %r %.3f s after the last error" % (pre["err_burst"], gap_s))
        if pre["err_n"] != 0:
            bad.append("err_n %r with no error in the last 10 s" % pre["err_n"])
    return "NOT as specified: " + "; ".join(bad) if bad else "as specified"


def judge_prediction(pre, reads):
    """err_burst before the arm must say whether going live latches trip 6."""
    if pre is None or "err_burst" not in pre:
        return "UNRESOLVED: no err_burst on the page"
    latched = any(r.get("abort") == TRIP6 for r in reads)
    if bool(pre["err_burst"]) == latched:
        return "as specified"
    return "NOT as specified: err_burst %r before the arm, trip 6 %s" % (
        pre["err_burst"], "latched" if latched else "did not latch")


def wire_errors(detail):
    """The witness's error frames that report a bus error, from (t, arbitration_id, hex).
    PCAN-Basic error-frame messages carry the error TYPE in the id (bit, form, stuff,
    other: non-zero) and the RX/TX error counters in the data. After a flood the PCAN also
    delivers id-0 reports with error code 0 and a counter stepping down by one each time
    (00 00 7a 00, 00 00 79 00, ...): its own counters recovering, not error frames on the
    wire -- the WiCAN's bus_error stays 0 through them (2026-10-10 20:03). Those are not
    counted here; they are kept in the record."""
    return [d for d in detail if d[1] != 0]


class Witness(PW.ThreadWitness):
    """The PCAN's messages. Receipt times (perf_counter) pace the live sequence; the PCAN's
    own stamps, mapped onto perf_counter after the run, are what is judged (judge_arms,
    A2 (a), 2026-11-11). points: every message's (perf, epoch, stamp), for the clock fit.
    Read in a thread beside the Player (at the slice's rate its pacer did not starve a thread
    witness, test_busywait_witnesses); a loop that dies is recorded and the run VOID, with the
    "witness VOID" line (proc_witness.ThreadWitness, gen-inhibit reviewer 2026-11-19)."""

    def __init__(self, bus):
        super().__init__(daemon=True)
        self.bus, self.errors, self.dev051, self.frames = bus, [], [], 0
        self.dev051_ts = []         # the PCAN's stamp of each device 0x051, beside dev051
        self.error_detail = []      # (perf, arbitration_id, data hex, stamp): what the PCAN reported
        self.points = []
        self.stop = self.event()

    def take(self, m):
        """One row: its receipt and stamp to points; an error frame's to errors and error_detail,
        a data frame counted, a device 0x051's kept."""
        t, e = time.perf_counter(), time.time()
        self.points.append((t, e, m.timestamp))
        if m.is_error_frame:
            self.errors.append(t)
            self.error_detail.append((t, m.arbitration_id, bytes(m.data).hex(), m.timestamp))
        else:
            self.frames += 1
            if m.arbitration_id == 0x051:
                self.dev051.append(t)
                self.dev051_ts.append(m.timestamp)

    def run(self):
        """canbench's read loop (proc_witness.read_guarded, 2026-12-03): every frame a row, as before;
        no drain, as before."""
        self.read_guarded(self.take, self.stop, read_s=0.1, drain=False)


def judge_arms(arms, judged, wit, t0):
    """After the run (A2 (a), 2026-11-11): every arm's witness figures from the PCAN's stamps,
    mapped onto perf_counter, and each judged arm's verdicts on them. judged: [(arm, kind,
    last)], kind "expired" or "recent", last the previous flood's last wire error (perf, id,
    hex, stamp) or None. The previous flood is the last arm before it in arms with bursts; a
    judged arm after a flood that did not qualify (spec 7's 200) is NO_FLOOD, its history too.
    The live sequence paced on receipt time; a judged gap from the mapped
    stamps that disagrees with the receipt gap beyond the fit's bound is VOID. If the fit is
    VOID, so is every witness verdict (err_burst's prediction needs no witness time). Returns
    the fit."""
    fit = WC.device_fit(wit.points)
    if fit["void"]:
        v = WC.pcan_void_verdict(fit["void"])
        for arm, _kind, _last in judged:
            arm["verdict"] = arm["history_verdict"] = v
            arm["prediction_verdict"] = judge_prediction(arm["pre_arm_read"], arm["reads"])
        return fit
    det = [(WC.mapped(fit, d[3]), d) for d in wit.error_detail]
    wire = [t for t, d in det if d[1] != 0]
    d051 = [WC.mapped(fit, s) for s in wit.dev051_ts]
    # spec 7's 200: each flood's witness error frames, from the PULSES command to its DONE + 1 s, as
    # error events, and whether 200 of them lie within QUALIFY_S (0.25 s inside 10 s; 2026-12-17)
    events = error_events(wire)
    for arm in arms:
        if arm.get("_flood"):
            lo, hi = arm["_flood"][0], arm["_flood"][1] + 1.0
            fe = [t for t in events if lo <= t <= hi]
            tq = trip6_time(fe, window_s=QUALIFY_S)
            first = next((i for i in range(TRIP6_N - 1, len(fe)) if fe[i] == tq), None)
            arm["flood_witness_error_frames"] = sum(1 for t in wire if lo <= t <= hi)
            arm["flood_error_events"] = len(fe)
            arm["flood_qualifying_at_s"] = None if tq is None else round(tq - lo, 4)
            arm["flood_qualifying_span_s"] = None if first is None else round(fe[first] - fe[first - TRIP6_N + 1], 4)
            arm["flood_qualified"] = tq is not None
    for arm in arms:
        ta, te = arm["_ta"], arm["_t_end"]
        arm["error_times_since_arm"] = [round(t - ta, 4) for t, _d in det if ta <= t <= te][:100]
        arm["errors_since_arm"] = sum(1 for t in wire if ta <= t <= te)
        arm["device_0x051_since_arm"] = sum(1 for t in d051 if ta <= t <= te)
        first = next((t for t in d051 if t >= ta), None)
        arm["first_0x051_after_arm_s"] = None if first is None or first > te else round(first - ta, 3)
    for arm, kind, last in judged:
        pre = arm["pre_arm_read"]
        if last is None:
            gap = gap_r = hgap = None
        else:
            lm = WC.mapped(fit, last[3])
            gap = round(arm["armed_at"] - (lm - t0), 3)
            gap_r = round(arm["armed_at"] - (last[0] - t0), 3)
            hgap = round(pre["t"] - (lm - t0), 3) if (pre and "t" in pre) else None
        arm["armed_after_last_error_s"] = gap
        arm["armed_after_last_error_receipt_s"] = gap_r
        arm["pre_arm_after_last_error_s"] = hgap
        arm["prediction_verdict"] = judge_prediction(pre, arm["reads"])
        if last is not None and not WC.gap_agrees(gap, gap_r):
            v = ("VOID: the gap from the PCAN's stamps (%.3f s) and the receipt gap the sequence paced "
                 "on (%.3f s) differ by more than %g s" % (gap, gap_r, WC.RESIDUAL_P99_MAX_S))
            arm["verdict"] = arm["history_verdict"] = v
            continue
        fl = [x for x in arms[:arms.index(arm)] if x.get("_flood")]
        qualified = bool(fl) and fl[-1].get("flood_qualified", False)
        if kind == "recent":
            arm["verdict"] = judge_recent(arm["reads"], gap, arm["device_0x051_since_arm"], qualified)
        else:
            arm["verdict"] = judge_expired(arm["reads"], arm["errors_since_arm"], arm["device_0x051_since_arm"],
                                           qualified)
        n10 = None
        if pre and "t" in pre:
            tp = pre["t"] + t0
            n10 = sum(1 for t in events if tp - TRIP6_WINDOW_S + AGE_TOL_S <= t <= tp)
        arm["pre_arm_witness_events_in_10s"] = n10
        arm["history_verdict"] = (NO_FLOOD if not qualified
                                  else judge_history(pre, hgap, kind == "recent", n10))
    return fit


def read(LF, t0):
    p = LF.page()
    t = time.perf_counter()
    if p is None:
        return {"t": round(t - t0, 3), "page": None}
    drv = p.get("drv") or {}
    hist = {k: p[k] for k in ERR_FIELDS if k in p}     # absent stays absent
    return {"t": round(t - t0, 3), **hist, "mode": p.get("mode"), "live": p.get("inhibit_live"),
            "block": p.get("arm_block"), "abort": p.get("abort_reason"),
            "tx_ok": p.get("tx_ok"), "state": drv.get("state"), "tec": drv.get("tec"),
            "rec": drv.get("rec"), "bus_error": drv.get("bus_error"),
            "uptime_ms": p.get("uptime_ms"), "reset_reason": p.get("reset_reason")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--x2", required=True, choices=["jammer"],
                    help="what the X2 runs: the jammer, under custody (2026-12-17; held until then)")
    ap.add_argument("--jammer", required=True,
                    help="what the X2 runs, as the step that flashed it names it, recorded as given")
    ap.add_argument("--power", required=True)
    # the flood (gen-inhibit reviewer, 2026-12-17: enough pulses to clear 200 with a margin, e.g. 215 at
    # 44 ms): 230 pulses 25 ms apart, 5.75 s; 200 of them span 4.975 s, so 30 may go unseen, and A3 armed
    # --recent-gap after the last still has 200 in its 10 s at its gate (215 at 44 ms would not: flood_refusal)
    ap.add_argument("--pulses", type=int, default=230)
    ap.add_argument("--interval-ms", type=int, default=25)
    ap.add_argument("--pulse-us", type=int, default=20)
    ap.add_argument("--expired-gap", type=float, default=15.0)
    ap.add_argument("--recent-gap", type=float, default=2.0)
    ap.add_argument("--arm-s", type=float, default=12.0)
    ap.add_argument("--poll-hz", type=float, default=5.0)
    a = ap.parse_args()
    why = flood_refusal(a.pulses, a.interval_ms, a.recent_gap)
    if why:
        print("REFUSED: %s (nothing run, no record)" % why)
        return 2
    import can
    import lowid_flood_skip_bench as LF
    import skip_method_bench as S
    import x2_jammer as XJ
    import gi_serial as GS
    try:
        x2 = GS.resolve("x2")
    except GS.Refused as e:
        print("REFUSED: %s (nothing run, no record)" % e)
        return 2
    stamp = time.strftime("%Y%m%dT%H%M%S")
    rec = {"when": stamp, "x2": a.x2, "jammer": a.jammer, "power": a.power, "build": LF.build_id(),
           "args": vars(a), "arms": [], "host_0x617_sent_s": [], "serial_devices": {"x2": x2}}
    pc = wit = None
    pl = {"p": None, "stopped": None}
    stim = LF.build_stimulus()
    t0 = time.perf_counter()

    def post(mode):
        LF.dev_post("/gen_inhibit_set?mode=%d" % mode)

    # THE SLICE PLAYS ONLY WHILE THE WICAN IS ARMED. With the X2 held, the Kvaser closed
    # and the WiCAN in mode 0 (driver not installed), nothing on the segment ACKs the
    # PCAN: its frames retransmit as a continuous stream of ACK-error frames, which the
    # WiCAN then counts the moment it re-arms. The first version kept the slice playing
    # through mode 0 and saw 220-342 witness error frames in every arm (19:58, VOID).
    # So: stop the slice while the WiCAN still ACKs, let the PCAN's queue drain, THEN
    # disarm; and on a re-arm, start the slice only once the driver reports running.
    def play():
        pl["p"] = S.Player(pc, stim, record_ids=(ID_0x617,))   # 0x617's host send times kept
        pl["p"].start()

    def silence():
        if pl["p"] is not None:
            pl["p"].stop_flag.set()
            pl["p"].join(15)
            rec["host_0x617_sent_s"] += [round(t - t0, 4) for t in pl["p"].sent_at[ID_0x617]]
            pl["p"] = None
            pl["stopped"] = time.perf_counter()
        time.sleep(0.15)

    def disarm():
        silence()
        post(0)

    def poll_arm(name, seconds):
        """Arm (mode 3) on a quiet bus, start the slice once the driver runs, and poll;
        returns the arm record (times from t0). Posts no sooner than REARM_QUIET_S after the slice
        last stopped (2026-11-20)."""
        if pl["stopped"] is not None:
            wait_until(pl["stopped"] + REARM_QUIET_S)
        quiet = None if pl["stopped"] is None else round(time.perf_counter() - pl["stopped"], 3)
        wit.sync()
        n_err, n_051 = len(wit.errors), len(wit.dev051)
        pre = read(LF, t0)          # the trip 6 history the arm is about to act on
        ta = time.perf_counter()
        post(3)
        reads = []
        while time.perf_counter() - ta < 3.0:
            r = read(LF, t0)
            reads.append(r)
            if r.get("state") == "running":
                break
            time.sleep(0.05)
        play()
        slice_at = time.perf_counter()
        while time.perf_counter() - ta < seconds:
            reads.append(read(LF, t0))
            time.sleep(1.0 / a.poll_hz)
        t_end = time.perf_counter()
        wit.sync()
        kinds = {}
        for d in wit.error_detail[n_err:]:
            kinds["%X:%s" % (d[1], d[2])] = kinds.get("%X:%s" % (d[1], d[2]), 0) + 1
        # The since-arm witness figures here are on receipt time, for the live sequence;
        # judge_arms replaces them from the PCAN's mapped stamps after the run (A2 (a)).
        arm = {"arm": name, "armed_at": round(ta - t0, 3), "slice_at": round(slice_at - t0, 3),
               "end_at": round(t_end - t0, 3), "slice_quiet_before_arm_s": quiet,
               "_ta": ta, "_t_end": t_end,
               "pre_arm_read": pre, "reads": reads, "error_kinds_since_arm": kinds,
               "device_bus_error_max": max([r.get("bus_error") or 0 for r in reads], default=None),
               "error_times_since_arm": [round(d[0] - ta, 4) for d in wit.error_detail[n_err:]][:100],
               "witness_reports_since_arm": len(wit.errors) - n_err,
               "errors_since_arm": len(wire_errors(wit.error_detail[n_err:])),
               "device_0x051_since_arm": len(wit.dev051) - n_051,
               "first_0x051_after_arm_s": (round(wit.dev051[n_051] - ta, 3)
                                           if len(wit.dev051) > n_051 else None)}
        rec["arms"].append(arm)
        return arm

    def flood(name):
        arm = poll_arm(name, 4.0)
        wit.sync()
        n_err = len(wit.errors)
        # the jammer's pulse train (2026-12-17): one PULSES command; its ACK and DONE as the host read
        # them are recorded, the window judged is from the send to the DONE + 1 s on the PCAN's stamps
        ts, te = time.perf_counter(), time.time()
        con.send("PULSES %d %d %d" % (a.pulse_us, a.pulses, a.interval_ms))
        ack = con.wait(lambda x: x["kind"] in ("ACK", "ERR"), 3.0, te)
        done = con.wait(lambda x: x["kind"] == "DONE", a.pulses * a.interval_ms / 1000.0 + 5.0, te) \
            if ack and ack[1]["kind"] == "ACK" else None
        td = time.perf_counter()
        time.sleep(1.0)
        wit.sync()
        arm["_flood"] = (ts, td)
        arm["jammer_ack"] = ack[1]["raw"] if ack else None
        arm["jammer_done"] = done[1]["raw"] if done else None
        arm["flood_at"] = round(ts - t0, 3)
        arm["flood_s"] = round(td - ts, 3)
        burst = wit.error_detail[n_err:]
        wire = wire_errors(burst)
        arm["burst_reports"] = len(burst)
        arm["burst_error_frames"] = len(wire)
        by_id = {}
        for d in burst:
            by_id["%X" % d[1]] = by_id.get("%X" % d[1], 0) + 1
        arm["burst_reports_by_id"] = by_id
        last = wire[-1] if wire else None       # (perf, id, hex, stamp): perf paces, the stamp is judged
        arm["reads"].append(read(LF, t0))
        disarm()
        arm["mode0_at"] = round(time.perf_counter() - t0, 3)
        arm["errors_after_burst_to_mode0"] = len(wire_errors(wit.error_detail[n_err:])) - len(wire)
        return last

    def wait_until(t_abs):
        while time.perf_counter() < t_abs:
            time.sleep(0.05)

    # The sequence paces on receipt time (wait_until the last error's receipt + gap); every
    # judged number comes from the PCAN's stamps after the run (judge_arms, A2 (a)).
    judged = []
    import kvaser_bus as KB  # noqa: E402  the adapters by their canctl roles
    # the Kvaser down, read back: an up kvaser link ACKs with no socket open (the segment's known state)
    rec["kvaser_link_start"] = KB.link_down()
    rec["source"] = ("the X2 jammer's pulse train: PULSES %d us x %d, %d ms apart (%s)"
                     % (a.pulse_us, a.pulses, a.interval_ms, a.jammer))
    con = XJ.Console(x2["port"])
    con.start()
    time.sleep(0.5)
    try:
        pc = KB.pcan_bus(bitrate=500000)      # the PCAN by its canctl role (2026-11-18)
        wit = Witness(pc)
        wit.start()
        post(0)
        time.sleep(2.0)
        wit.sync()
        rec["errors_quiet_before"] = len(wit.errors)
        last = flood("A0 flood")
        rec["A0_last_error_at_receipt"] = round(last[0] - t0, 3) if last else None
        if last is not None:
            wait_until(last[0] + a.expired_gap)
        judged.append((poll_arm("A1 expired", a.arm_s), "expired", last))
        disarm()
        time.sleep(1.0)
        last = flood("A2 flood")
        rec["A2_last_error_at_receipt"] = round(last[0] - t0, 3) if last else None
        if last is not None:
            wait_until(last[0] + a.recent_gap)
        judged.append((poll_arm("A3 recent", a.arm_s), "recent", last))
        disarm()
        if last is not None:
            wait_until(last[0] + a.expired_gap)
        judged.append((poll_arm("A4 expired", a.arm_s), "expired", last))
    finally:
        try:
            disarm()
        except Exception:
            pass
        if wit is not None:
            wit.stop.set()
            wit.join(3)
            rec["witness_proc"] = wit.proc_info
        if pc is not None:
            try:
                rec["pcan_status_end"] = pc.status_string()
            except Exception:
                pass
            pc.shutdown()
        try:
            con.send("STOP")
            time.sleep(0.3)
        except Exception:
            pass
        rec["console"] = XJ._console_dump(con)
        con.stop_flag.set()
        con.join(timeout=2.0)
    time.sleep(1.0)
    rec["after"] = read(LF, t0)
    rec["witness_error_frames"] = len(wit.errors) if wit else None
    # the bus states the witness PCAN raised and read on past (kvaser_bus.pcan_bus; run cb08's witness
    # thread died of "error passive" before the first burst; F6, 2026-11-19), on the perf clock
    rec["pcan_states"] = [[round(p, 6), s] for p, s in (getattr(pc, "vtrux_states", None) or [])]
    fit = judge_arms(rec["arms"], judged, wit, t0)
    rec["witness_clock"] = fit
    if fit["void"]:
        rec["witness_clock_void"] = fit["void"]
    # the witness loop died before the run's end: a short witness, never judged
    proc_void, void_line = PW.void_line(wit) if wit is not None else (None, None)
    if proc_void:
        rec["witness_proc_void"] = proc_void
    for arm in rec["arms"]:
        arm.pop("_ta", None)
        arm.pop("_t_end", None)
        arm.pop("_flood", None)
        # the slice's 0x617 around the arm, on the Player's host send times (recorded, not judged)
        arm["host_0x617"] = host_0x617_gaps(rec["host_0x617_sent_s"], arm["armed_at"], arm["end_at"])
    path = os.path.join(RUNS, "trip6_rearm_check_%s.json" % stamp)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1)
    print(WC.fit_line(fit))
    if void_line:
        # the suite's B10 judge reads this line before the others: VOID, never judged (2026-11-19)
        print(void_line)
    if fit["void"]:
        # the suite's B10 judge reads this line first: VOID, never judged (A2 (a))
        print("witness clock VOID: %s" % fit["void"])
    for arm in rec["arms"]:
        aborts = sorted({r.get("abort") for r in arm["reads"] if r.get("abort")})
        lives = [r["t"] for r in arm["reads"] if r.get("live")]
        print("%-11s armed %7.3f  after-burst %-7s errs %-5d devbe %-5s burst %-5s dev0x051 %-5d live-from %-7s aborts %s  %s"
              % (arm["arm"], arm["armed_at"], arm.get("armed_after_last_error_s"), arm["errors_since_arm"], arm.get("device_bus_error_max"),
                 arm.get("burst_error_frames"), arm["device_0x051_since_arm"],
                 (round(lives[0] - arm["armed_at"], 3) if lives else None), aborts, arm.get("verdict", "")))
        if "history_verdict" in arm:
            print("            history %s | prediction %s" % (arm["history_verdict"], arm["prediction_verdict"]))
        if "jammer_ack" in arm:
            print("        flood: %d pulses %d ms apart (jammer %s | %s), %s witness error frames, %s error events, "
                  "%d within %g s %s" % (
                      a.pulses, a.interval_ms, arm.get("jammer_ack"), arm.get("jammer_done"),
                      arm.get("flood_witness_error_frames"), arm.get("flood_error_events"), TRIP6_N, QUALIFY_S,
                      "at %s s, span %s s" % (arm["flood_qualifying_at_s"], arm.get("flood_qualifying_span_s"))
                      if arm.get("flood_qualified") else "never: no qualifying burst"))
        h = arm["host_0x617"]
        print("            0x617 host sends: quiet before the arm %s s, last before the arm %s s, first after %s s, "
              "gaps over %g s %s" % (arm.get("slice_quiet_before_arm_s"), h["last_before_arm_s"],
                                     h["first_after_arm_s"], STALE_0x617_S, h["gaps_over_s"]))
    print("build", rec["build"], "after", rec["after"].get("mode"), "wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
