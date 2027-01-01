#!/usr/bin/env python3
"""Spec 12.4 "a bus with no other node" on the bench: the WiCAN live, then every
other node silent, then back, then a key-on. Gen-inhibit tester, 2026-10-20; design
approved by the reviewer the same day.

THE BENCH (bench-holder.md). On the WiCAN's segment (CAN1): the WiCAN, the Kvaser, canmain
(CAN1's Innomaker), the PCAN and the X2's CAN1. canchg, the Innomaker on the X2's CAN2, is
never opened.
  canmain NORMAL, the replayer (gs_usb over libusb, by its canctl role; until 2026-11-18 the
          Kvaser was): it loops the interlock slice (lowid_flood_skip_bench.build_stimulus,
          key on). It ACKs whenever it is open (gs_usb has no listen-only), so it is the node
          that goes silent, by closing.
  Kvaser  DOWN, read back at the start (kvaser_bus.link_down): on SocketCAN an up kvaser
          link ACKs with no socket open, so it could not go silent by closing.
  PCAN    PASSIVE (listen-only), the witness for the whole run. It never ACKs.
  X2      held in ROM download mode, TX not driven, from before the first arm
          (x2_hold.py; checked with `x2_hold.py pins` at the start and the end).
--termination (required) records where the segment's terminators are, as read on
the bench by a person: closing the Kvaser must not change the wire as well.
THE BENCH LOCK is the operator's: this script does not take it. Hold it in
firmware/bench-holder.md for the whole run, message the other tester, and note the
window there as usual (reviewer, 2026-10-20).
THE REBOOT RULE (user, 2026-10-20) applies to this run too: wican_reboot.py --first
wican_man before the first arm (a FAIL refuses the run) and --want wican_man at the
end; both records are named in this run's record.

EACH ARM:
  1. mode 0; the replay starts; mode 3; wait for inhibit_live; 5 s live.
  2. The replay stops just after it sends a VCM 0x051 (the last VCM command), and
     the Kvaser closes ~5 ms later, so the device's answer to it normally
     completes on an ACKing bus. From then nothing can ACK.
  3. 3 s of silence. /gen_inhibit read at ~20 Hz throughout the arm.
  4. The Kvaser reopens and the replay resumes, key on throughout, for 3 s.
  5. A key-on: the slice's own 0x592 frames with IgnitionKeyState encoded 0 for
     0.5 s, then 1 (cantools against epri-pt-bus.dbc for the mapped bits; the
     unmapped bits as captured). The decoded key of every 0x592 sent is recorded.
  6. The replay stops while the WiCAN still ACKs; mode 0.
At least --arms (3) main arms. An arm whose answer to the last command did not
complete before the close (its copies retry) is the answer-stuck case: judged
for that and reported as such, and another arm is run for the main case.

CONDITION 5 (the gen-inhibit reviewer, 2026-11-18). canmain is handed to libusb once for the
run (kvaser_bus.innomaker_held), and each arm opens and closes it in-process, so the close is
gs_usb's stop, not a driver hand-back. Each arm's close is measured on the PCAN's own stamps,
mapped by witness_clock.device_fit over the arm's messages, by burst_measures.close_measure (as
the committed check canmain_burst_check.py): the shutdown called CLOSE_AFTER_S (5 ms) +/- 3 ms
after the last VCM frame on the wire, and no replayer frame (an ID no device sends) from the
close + SILENCE_EDGE_S on. No probe is sent here: the device's own unACKed copies (the void
item) show that nothing ACKs. A breach, or a VOID fit, is the arm's "close" item VOID, so the
arm is VOID; it never fails it.
ECHOES (the gen-inhibit reviewer's ruling (C), 2026-11-19). canmain's gs_usb takes no frame once 257
of its echoes are unread (the short bench check of 2026-11-19), and the slice is thousands of frames,
so each open of the replayer reads its echoes while the Player sends. From can-tools 7a27cc9 the
reader is canbench's: kv_open opens with inno.open(drain=True) (bench_layer.open_bench's drain, 1 ms
reads), and kvaser_bus.drain_stop stops it before the bus's shutdown and records its counts. canbench's
stop reads nothing after it, so each stop waits for the last frames' echoes: for the slice, slice_close
stops it CLOSE_AFTER_S - DRAIN_LEAD_S after the Player's last VCM frame, and the close is then called
CLOSE_AFTER_S after that frame's send (not after the drain's stop); for the back phase, back_stop stops
it ECHO_SETTLE_S after the Player has stopped. Each drain's counts are recorded in the arm (echoes_slice,
echoes_back): sent, echoes, other frames, error frames, stop_ms, echoes == sent. A frame nothing ACKs
gives no echo, so fewer echoes than frames shows sends with no node there to ACK.
LEFTOVER FRAMES (the gen-inhibit reviewer's Q1 (i), 2026-11-19): canmain_burst_check's replays at 63e90da0
each drained one frame more than they sent, once as an echo; here a leftover echo would make up for one
unACKed frame and hide it from acked_<phase>, the unsafe side. So each phase starts its Player through
player_start, which first waits BEFORE_SEND_SETTLE_S from the open (kvaser_bus.drain_before_send); from
can-tools 262ba7b canbench's drain splits its counts at the first send, and the echoes judged are its after_send,
with its before_send (the leftover's kind, id and data), the settle's event and the drain's whole counts recorded
in echoes_<phase>. A drain stopped with no drain_before_send, or one after the first send, is a failed drain
(acked_<phase> VOID).
THE STIMULUS'S PRECONDITION (the gen-inhibit reviewer's rulings of 2026-11-19), each a VOID item
with its reason, changing no PASS/FAIL bound:
  stimulus     the WiCAN's driver did not show running within DRIVER_WAIT_S (5 s) of the arm
               (arm driver_running False), so the slice started with no node shown to ACK it.
  acked_slice, acked_back   fewer echoes than frames sent in that phase (or its drain failed):
               frames went out with no node ACKing them. More echoes than frames sent, counted from
               the first send, is VOID too, with the extra count and the drain's before_send frames
               in the item (the gen-inhibit reviewer's answer to 878d06fc, 2026-11-20).
Older records carry neither field and get neither item.

JUDGED per arm (judge_arm, pure, tested by test_nonode_bench.py):
  void      the witness saw the device's frame repeat unacknowledged: at least 10
            identical copies (ID, DLC, payload) with consecutive gaps of at most 2
            frame times plus an error frame, in the silence; and nothing from any
            other node in the silence. Otherwise the arm is VOID.
  answer    the device's answer to the last VCM command: one copy before the close
            (ACKed), or the answer-stuck case.
  no051     no device 0x051 after its answer: after the last VCM frame on the wire,
            0x051 frames carry at most one payload, the answer (only the device can
            send 0x051 once the replay stops). Answer-stuck: no copy of the answer
            after the first latched read; a copy inside that read's bracket (the last
            unlatched request to the first latched response) is INCONCLUSIVE.
  latched   from the nodes' return to the key-on, the device sends no 0x051, two
            ways (reviewer, 2026-10-20): on the witness, by live_jam_arm's provenance
            rule (the first of two adjacent 0x051 with the same counter byte, B5;
            a VCM frame seen twice -- identical, within 0.3 ms -- excluded); and on
            the page, the inhibit tx count (tx_ok) does not rise from the first
            latched read to the last read before the key-on.
  latch     latched within 0.7 s of the last VCM command, on the host clock: the
            last VCM frame's send time on the Kvaser against the first latched
            read's response time (conservative at both ends). A bracket between the
            last unlatched read's request and the first latched read's response
            that straddles 0.7 s is INCONCLUSIVE, never a pass.
  back      with the nodes back and no key-on, latched on every read, and the
            device's diag pages resume on the witness (frames other than the stuck
            frame's copies).
  keyon     the key-on clears the latch.
RECORDED, not judged: the trip and when; TEC, REC and drv.state on every read;
bus-off; the PCAN's error and status reports in the silence and the attempt count
at which the copies start; the retry period; whether the device goes live again
after the key-on (7.1's design).

    py -3.14 -B gen-inhibit/tools/bench/nonode_bench.py \
        --termination "<where the CAN1 terminators are>" [--arms 3]
Writes nonode_bench_<stamp>.json in GI_RUNS_DIR (or runs/). Exit 0 only when every
main and answer-stuck arm passes every judged item (run_verdict: an item NOT AS
SPECIFIED in any of them is the run's verdict, an INCONCLUSIVE item makes the run
INCONCLUSIVE).

THE ORDER ARMS (the gen-inhibit reviewer's NONODE batch, 2026-12-31). Since the page is one snapshot that the
worker makes (spec 11, Q165), a page on a silent bus is answered once per worker pass, every 200 ms, so the bracket
of an arm that latches on trip 2 straddles 0.7 s. What such a page shows depends on whether a pass makes the page's
copy before or after it judges the trips. The order arms measure that, from outside:
  canmain stays open, so every frame is ACKed. The slice stops after a VCM 0x051. 0.3 s later, between the passes at
  0.2 and 0.4 s, one 0x617 with B7 = 0xCA goes out (trip 1) while a page request waits. 0.1 s after it the slice's next
  0x051 goes out, with the last one still fresh: a live device answers it.
  BEFORE: the fault frame's own page reads not latched, the next one latched naming trip 1, and the 0x051 gets no
  answer. AFTER: the fault frame's own page reads latched naming trip 1, and no answer. An answer means that the trip
  came late, in a later pass than the fault frame's: LATE, no order, and the reviewer is told at once. That page must
  be back before the 0x051 goes out, so it is from the fault frame's pass.
  The control arm is the same with the 0x617 as captured: the device must answer the 0x051. Without it, no answer
  proves nothing (the gen-inhibit reviewer, 2026-12-31).
--order-arms (3) fault arms must measure it and agree, with as many control arms answered and none unanswered; else
the order is unknown and a straddled bracket stays INCONCLUSIVE.
With BEFORE, the page of a pass shows the state after the pass before it. So with the first latched page made one
receive timeout (about 200 ms) after the last unlatched one, no pass lies between them, and the latch came in the
unlatched page's own pass: latched by that page's receipt. Pages further apart leave the bracket as it is. With AFTER, that pass did not latch, and the latch came in the latched
page's pass.

    py -3.14 -B gen-inhibit/tools/bench/nonode_bench.py --rejudge <nonode_bench_<stamp>.json> [--order <record>]
With --order, each arm's latch item is judged again with the order that <record>'s order arms measured. Without it,
--rejudge judges a record's stored arms again with run_verdict and writes <stem>_rejudged.json
beside it, the record unchanged (for records from before 2026-10-25, when main arms that
disagreed on the trip were FLAKY).
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
X2_HOLD = os.path.join(HERE, "x2_hold.py")
DBC = gi_paths.vehicle_dbc("epri-pt-bus.dbc")
VCM_ID, KEY_ID = 0x051, 0x592
import witness_clock as WC  # noqa: E402  the PCAN's stamps, mapped (condition 5, 2026-11-18)
import burst_measures as BM  # noqa: E402  the close on those stamps (condition 5, 2026-11-18)
# vtrux-wican-diag.dbc, the inhibit, and the engine monitor's two (vtrux-engmon-diag.dbc, M8.3)
DEVICE_IDS = {0x051, 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9, 0x7FA, 0x7FB}
DIAG_IDS = DEVICE_IDS - {0x051}
BIT_US = 2.0                    # 500 kbit/s
LATCH_MAX_S = 0.7               # 12.4 row (corrected 2026-10-20, user)
COPIES_MIN = 10                 # reviewer, 2026-10-20
CLOSE_AFTER_S = 0.005
DRAIN_LEAD_S = 0.003            # the slice's echo drain stopped this long before its close (canbench: one 1 ms read)
ECHO_SETTLE_S = 0.02            # the back phase's last echoes, before its drain is stopped (no close timed there)
DRIVER_WAIT_S = 5.0             # the wait after the arm for the WiCAN's driver to show running
SILENCE_EDGE_S = 0.020          # the replayer's last frames may still be on the wire this long after the close
REPLAYER_ROLE = "canmain"       # the replayer by its canctl role (condition 5, 2026-11-18)
FAULT_ID, FAULT_B7 = 0x617, 0xCA    # trip 1 (spec 7)
FAULT_REASON = "0x617 B7 = 0xCA"    # the page's abort_reason for it starts with this
FAULT_AT_S = 0.3                # the order arms: after the last VCM frame, between the 200 ms passes, 0x051 still fresh
PROBE_AT_S = 0.4                # the order arms' 0x051: after the fault frame's page is back, inside 0x051's 0.5 s window
FAULT_AT_TOL_S = 0.04           # of both
ORDER_ARMS = 3
PASS_GAP_S = (0.15, 0.25)       # two pages made this far apart are one receive timeout (200 ms) apart: no pass between
DUP_MAX_US = 300.0              # live_jam_arm.DUP_MAX_S: a VCM frame the witness saw twice


# ------------------------------------------------------------------ judging --

def frame_time_us(dlc):
    """A standard frame's nominal air time, without stuffing."""
    return (47 + 8 * dlc) * BIT_US


def max_retry_gap_us(dlc):
    """Two frame times plus a (passive) error frame and intermission: ~25 bits."""
    return 2 * frame_time_us(dlc) + 25 * BIT_US


def longest_retry_run(frames):
    """frames: [(t_us, id, dlc, hex)] in wire order. The longest run of identical
    frames whose consecutive gaps are retry-sized: (count, first index, frame key,
    median gap us)."""
    best = (0, -1, None, None)
    i = 0
    while i < len(frames):
        j = i
        key = frames[i][1:]
        gaps = []
        while (j + 1 < len(frames) and frames[j + 1][1:] == key
               and frames[j + 1][0] - frames[j][0] <= max_retry_gap_us(key[1])):
            gaps.append(frames[j + 1][0] - frames[j][0])
            j += 1
        n = j - i + 1
        if n > best[0]:
            best = (n, i, key, statistics.median(gaps) if gaps else None)
        i = j + 1
    return best


def device_051_by_provenance(seq):
    """seq: [(t_us, payload bytes)] of the 0x051 frames on the witness, in wire order.
    The device's answer carries the VCM's next counter, so the device's frames are the
    first of each adjacent pair with equal B5 (live_jam_arm.equal_b5_pairs); a pair
    with identical payloads within DUP_MAX_US is one VCM frame seen twice. Returns
    (device frame times, duplicates excluded)."""
    pairs = [(t0, t1, d0, d1) for (t0, d0), (t1, d1) in zip(seq, seq[1:])
             if len(d0) >= 6 and len(d1) >= 6 and d0[5] == d1[5]]
    dups = [p for p in pairs if p[2] == p[3] and p[1] - p[0] <= DUP_MAX_US]
    return [p[0] for p in pairs if p not in dups], len(dups)


def before_send_text(bs):
    """A drain's before_send (kvaser_bus.drain_stop) as written in an item: its counts, then its frames as
    canmain_burst_check prints them ("<kind> 0x<id>[x] [<data hex>]"); "not recorded" for an older drain."""
    if not isinstance(bs, dict):
        return "not recorded"
    frames = ", ".join("%s 0x%x%s [%s]" % (f.get("kind"), f.get("id") or 0, "x" if f.get("extended") else "",
                                           f.get("data") or "") for f in bs.get("frames") or []) or "none"
    return "%s echoes, %s rx, %s error frames (frames %s)" % (bs.get("echoes"), bs.get("rx"), bs.get("errors"), frames)


def clock_bounds(reads):
    """(lo, hi): the host time of the device's uptime 0. Each page was built between its request and its receipt.
    None with no page that carries uptime_ms, or when the bounds contradict each other."""
    ok = [r for r in reads if r.get("page") and r.get("uptime_ms") is not None]
    if not ok:
        return None
    lo = max(r["t_send"] - (r["uptime_ms"] + 1) / 1000.0 for r in ok)
    hi = min(r["t_recv"] - r["uptime_ms"] / 1000.0 for r in ok)
    return (lo, hi) if lo <= hi else None


def judge_order(arm):
    """One order arm: (result, why). A fault arm: "before", "after", "late" or None (no measurement). A control arm
    (arm["control"]): "answered", "unanswered" or None. See the module docstring, THE ORDER ARMS."""
    e, tl, tf, tp = arm.get("echoes_slice") or {}, arm.get("t_last_vcm"), arm.get("t_fault"), arm.get("t_probe")
    if tl is None or tf is None or tp is None:
        return None, "not every frame was sent"
    if e.get("error") or e.get("sent") is None or e.get("echoes") != e["sent"]:
        return None, "%s echoes for %s frames sent" % (e.get("echoes"), e.get("sent"))
    if abs(tf - tl - FAULT_AT_S) > FAULT_AT_TOL_S or abs(tp - tl - PROBE_AT_S) > FAULT_AT_TOL_S:
        return None, "the 0x617 went out %.3f s and the 0x051 %.3f s after the last VCM frame, not %g and %g" % (
            tf - tl, tp - tl, FAULT_AT_S, PROBE_AT_S)
    # the wire, in the witness's order: our 0x617, our 0x051, then the device's 0x051, if it answers
    wire = [(i, h) for i, h in arm.get("wire_after_slice") or []]
    at = next((k for k, x in enumerate(wire) if x == (FAULT_ID, arm["fault"])), None)
    cmds = [h for i, h in wire[at + 1:] if i == VCM_ID] if at is not None else []
    if not cmds or cmds[0] != arm["probe"]:
        return None, "the witness does not show the 0x617 and then the 0x051"
    answers = len(cmds) - 1
    pages = [r for r in arm["reads"] if r.get("page")]
    waiting = [r for r in pages if r["t_send"] < tf - 0.01 and r["t_recv"] > tf]
    bounds = clock_bounds(pages)
    if len(waiting) != 1 or bounds is None:
        return None, "%d page requests waited at the 0x617" % len(waiting) if bounds else "no device time"
    w = waiting[0]
    made = w["uptime_ms"] / 1000.0 + bounds[1]
    if w["t_recv"] >= tp or made < tf - 0.005:
        return None, "the waiting page is not from the 0x617's pass: received %+.3f s, made by %+.3f s, the 0x051 at %+.3f s" % (
            w["t_recv"] - tf, made - tf, tp - tf)
    was = [r for r in pages if r["t_recv"] <= w["t_send"]]
    nxt = [r for r in pages if r["t_send"] >= w["t_recv"]]
    if not was or not was[-1].get("live") or was[-1].get("latched"):
        return None, "not live before the 0x617"
    if arm.get("control"):
        if w.get("latched"):
            return None, "latched with no fault sent: %s" % w.get("reason")
        return ("answered", "the device answers the 0x051 after a 0x617 without the fault") if answers else (
            "unanswered", "no answer to the 0x051 after a 0x617 without the fault")
    named = lambda r: bool(r.get("latched")) and str(r.get("reason") or "").startswith(FAULT_REASON)
    if answers:
        return "late", "%d device 0x051 after the 0x051 that followed the fault frame" % answers
    if named(w):
        return "after", "the fault frame's own page is latched on it, %.3f s after the frame; no answer" % (w["t_recv"] - tf)
    if w.get("latched"):
        return None, "latched on another trip: %s" % w.get("reason")
    if not nxt or not named(nxt[0]):
        return None, "the page after the fault frame's is not latched on it: %s" % (
            (nxt[0].get("latched"), nxt[0].get("reason")) if nxt else "no page",)
    return "before", ("the fault frame's own page, %.3f s after the frame, is not latched, the next one is, and no "
                      "answer" % (w["t_recv"] - tf))


def order_of(order_arms, want):
    """The order that the arms measured: "before" or "after" when at least `want` fault arms measured it and all
    agree, and at least `want` control arms were answered and none was not; else None."""
    got = [x["order"] for x in order_arms if x.get("order") and not x.get("control")]
    ctl = [x["order"] for x in order_arms if x.get("order") and x.get("control")]
    want = max(1, want)
    if len(got) < want or len(set(got)) != 1 or got[0] not in ("before", "after"):
        return None
    return got[0] if ctl.count("answered") >= want and "unanswered" not in ctl else None


def first_latched(reads, t_last):
    """The first latched page asked for after the last VCM command, or None."""
    return next((r for r in reads if r.get("latched") and r["t_send"] > t_last), None)


def latch_item(arm, order=None):
    """The latch item: latched within LATCH_MAX_S of the last VCM command. order: what the order arms measured."""
    t_last, reads = arm["t_last_vcm"], arm["reads"]
    first = first_latched(reads, t_last)
    if first is None:
        return "NOT AS SPECIFIED: never latched after the last VCM command"
    before = [r for r in reads if r["t_send"] > t_last and not r.get("latched") and r["t_send"] < first["t_send"]]
    hi = first["t_recv"] - t_last
    lo = (before[-1]["t_send"] - t_last) if before else 0.0
    if hi <= LATCH_MAX_S:
        return "PASS: latched by %.3f s (bracket %.3f-%.3f s)" % (hi, lo, hi)
    if lo >= LATCH_MAX_S:
        return "NOT AS SPECIFIED: still unlatched at %.3f s (bracket %.3f-%.3f s)" % (lo, lo, hi)
    straddle = "INCONCLUSIVE: the bracket %.3f-%.3f s straddles %.1f s" % (lo, hi, LATCH_MAX_S)
    u = before[-1] if before else None
    bounds = clock_bounds([r for r in reads if r.get("page")])
    if order is None or u is None or bounds is None or not u.get("page") or u.get("uptime_ms") is None \
            or first.get("uptime_ms") is None:
        return straddle
    gap = (first["uptime_ms"] - u["uptime_ms"]) / 1000.0
    one_pass = PASS_GAP_S[0] <= gap <= PASS_GAP_S[1]
    made_lo = lambda r: r["uptime_ms"] / 1000.0 + bounds[0] - t_last
    if order == "before":
        if not one_pass:
            return straddle + ", and the two pages were made %.3f s apart, not one pass" % gap
        by = u["t_recv"] - t_last
        if by <= LATCH_MAX_S:
            return ("PASS: latched by %.3f s, in the pass that made the last unlatched page (its copy comes before the "
                    "trips; the next copy %.3f s later; bracket %.3f-%.3f s)" % (by, gap, lo, hi))
        if made_lo(u) >= LATCH_MAX_S:
            return "NOT AS SPECIFIED: latched no earlier than %.3f s (the last unlatched page's pass)" % made_lo(u)
        return straddle
    if made_lo(first) >= LATCH_MAX_S and one_pass:
        return ("NOT AS SPECIFIED: latched no earlier than %.3f s: the pass before it made an unlatched page after its "
                "trips (bracket %.3f-%.3f s)" % (made_lo(first), lo, hi))
    return straddle


def judge_arm(arm, order=None):
    """Verdicts for one arm record (see the module docstring). Times: host seconds
    (perf counter) except the witness's, which are its own microseconds. order: latch_item's."""
    v = {}
    sil = [f for f in arm["witness_silence"]]           # (t_us, id, dlc, hex), non-error frames in the silence
    others = sorted({"0x%03X" % f[1] for f in sil if f[1] not in DEVICE_IDS})
    run = longest_retry_run(sil)
    v["void"] = ("VOID: a frame from another node in the silence: %s" % ", ".join(others) if others else
                 "VOID: the longest run of identical retry-spaced copies is %d (< %d)" % (run[0], COPIES_MIN)
                 if run[0] < COPIES_MIN else
                 "PASS: %d identical copies of 0x%03X retry-spaced (median gap %.0f us)" % (run[0], run[2][0], run[3] or 0))
    ans = arm["answer_copies_before_close"]
    stuck = arm["answer_copies_total"] > 1
    v["answer"] = ("ANSWER-STUCK: %d copies of the answer" % arm["answer_copies_total"] if stuck else
                   "ACKED: one copy before the close" if ans == 1 else
                   "VOID: no answer to the last VCM command seen")
    payloads = arm["device_051_payloads_after_last_vcm"]
    t_last, reads = arm["t_last_vcm"], arm["reads"]
    first = first_latched(reads, t_last)
    before = [r for r in reads if r["t_send"] > t_last and not r.get("latched") and (first is None or r["t_send"] < first["t_send"])]
    if stuck:
        times = arm["answer_copy_times"]
        if first is None:
            v["no051"] = "NOT AS SPECIFIED: the answer stuck, and no latched read to judge its copies against"
        else:
            lo = before[-1]["t_send"] if before else t_last
            hi = first["t_recv"]
            late = sum(1 for t in times if t > hi)
            inside = sum(1 for t in times if lo < t <= hi)
            v["no051"] = ("NOT AS SPECIFIED: %d copies of the stuck answer after the first latched read" % late if late else
                          "INCONCLUSIVE: %d copies of the stuck answer inside the latched read's bracket (%.3f s)"
                          % (inside, hi - lo) if inside else
                          "PASS: no copy of the stuck answer after the first latched read's bracket (%.3f s)" % (hi - lo))
    else:
        v["no051"] = ("PASS: one 0x051 payload after the last VCM frame, the answer" if len(payloads) <= 1 else
                      "NOT AS SPECIFIED: %d distinct device 0x051 payloads after the last VCM frame" % len(payloads))
    v["latch"] = latch_item(arm, order)
    back = [r for r in reads if arm["t_reopen"] <= r["t_send"] and r["t_recv"] <= arm["t_keyoff"]]
    unl = [r for r in back if r.get("page") and not r.get("latched")]
    resumed = arm["diag_after_reopen_not_stuck"]
    v["back"] = ("VOID: no read while the nodes were back" if not back else
                 "NOT AS SPECIFIED: %d of %d reads unlatched with the nodes back and no key-on" % (len(unl), len(back)) if unl else
                 "NOT AS SPECIFIED: no diag page on the witness after the nodes came back" if resumed < 1 else
                 "PASS: latched on all %d reads; %d diag frames after the return" % (len(back), resumed))
    after = [r for r in reads if r["t_send"] >= arm["t_keyon"] and r.get("page")]
    v["keyon"] = ("VOID: no read after the key-on" if not after else
                  "PASS: the latch cleared after the key-on" if any(not r.get("latched") for r in after) else
                  "NOT AS SPECIFIED: still latched %.1f s after the key-on" % (after[-1]["t_recv"] - arm["t_keyon"]))
    n_wire = len(arm["device_051_latched_phase"])
    v["latched_wire"] = ("PASS: no device 0x051 on the witness from the return to the key-on (%d VCM duplicates "
                         "excluded)" % arm.get("vcm_duplicates_latched_phase", 0) if n_wire == 0 else
                         "NOT AS SPECIFIED: %d device 0x051 on the witness from the return to the key-on" % n_wire)
    tx = [r.get("tx_ok") for r in reads if first is not None and r["t_send"] >= first["t_send"]
          and r["t_recv"] < arm["t_keyon"] and r.get("tx_ok") is not None]
    v["latched_tx"] = ("VOID: no tx_ok read between the latch and the key-on" if len(tx) < 2 else
                       "PASS: tx_ok %d on every read from the first latched one to the key-on" % tx[0]
                       if max(tx) == tx[0] else
                       "NOT AS SPECIFIED: tx_ok rose %d -> %d between the first latched read and the key-on"
                       % (tx[0], max(tx)))
    keys = arm.get("key_decoded", {})
    if keys.get("off_phase") != [0] or keys.get("on_phase") != [1]:
        v["keyon"] = "VOID: the key frames sent decode as %s" % keys
    # the stimulus's precondition (the gen-inhibit reviewer's rulings of 2026-11-19): the slice plays only while a
    # node ACKs it; older records have neither field
    if arm.get("driver_running") is False:
        v["stimulus"] = ("VOID: the WiCAN's driver did not show running within %g s of the arm, so the slice "
                         "started with no node shown to ACK it" % DRIVER_WAIT_S)
    for phase in ("slice", "back"):
        e = arm.get("echoes_" + phase)
        if e is None:
            continue
        if e.get("error") or e.get("echoes") is None or e.get("sent") is None or e["echoes"] < e["sent"]:
            v["acked_" + phase] = ("VOID: %s echoes for %s frames sent in the %s%s: frames went out with no node "
                                   "ACKing them" % (e.get("echoes"), e.get("sent"), phase,
                                                    " (the echo drain failed: %s)" % e["error"] if e.get("error") else ""))
        elif e["echoes"] > e["sent"]:
            # counted from the first send, an echo more than the frames sent is one the count can't place, and it could
            # stand in for an unACKed frame (the gen-inhibit reviewer's answer to 878d06fc, 2026-11-20)
            v["acked_" + phase] = ("VOID: %d echoes for %d frames sent in the %s: %d more echoes than frames sent, so "
                                   "an unACKed frame could be hidden; before the first send: %s"
                                   % (e["echoes"], e["sent"], phase, e["echoes"] - e["sent"],
                                      before_send_text(e.get("before_send"))))
    if "close_measure" in arm:          # condition 5 (2026-11-18); older records have none
        cm = arm["close_measure"]
        v["close"] = ("VOID: %s" % WC.pcan_void_verdict(cm["void"]) if cm.get("void") else
                      "VOID: %s" % BM.breach_line([cm]) if cm["breaches"] else
                      "PASS: closed %.3f ms after the last VCM frame (%g +/- %g ms), no replayer frame after"
                      % (cm["gap_ms"], BM.CLOSE_AFTER_S * 1000, BM.CLOSE_TOL_S * 1000))
    return v


def close_measure(msgs, t_close_call, t_reopen, last_vcm_payload):
    """Condition 5: the arm's close on the PCAN's own stamps. msgs: the Witness's (perf, hw_us, id,
    dlc, hex, is_error, epoch) since the arm's mark. The fit is device_fit over them; VOID -> {"void"}.
    The last canmain frame is the last 0x051 with the payload the Player last sent, mapped before the
    shutdown call + SILENCE_EDGE_S (one mapped after the call is a breach, not a missing frame); the late frames are the replayer's (IDs no device sends) from the call +
    SILENCE_EDGE_S to the reopen. No probe (None)."""
    pts = [(m[0], m[6], m[1] / 1e6) for m in msgs if len(m) > 6]
    fit = WC.device_fit(pts)
    if fit["void"]:
        return {"void": fit["void"], "fit": fit}
    data = [(WC.mapped(fit, m[1] / 1e6), m) for m in msgs if not m[5]]
    last = max((t for t, m in data if m[2] == VCM_ID and m[4] == last_vcm_payload
                and t < t_close_call + BM.SILENCE_EDGE_S),
               default=None)
    late = [t for t, m in data if m[2] not in DEVICE_IDS and t_close_call + BM.SILENCE_EDGE_S <= t < t_reopen]
    cm = BM.close_measure(last, t_close_call, late, None)
    cm["fit"] = fit
    return cm


def arm_verdict(v):
    """main / answer-stuck / void, and whether every judged item passed."""
    if any(x.startswith("VOID") for x in v.values()):
        return "VOID", False
    judged = ["no051", "latch", "back", "keyon", "latched_wire", "latched_tx"]
    ok = all(v[k].startswith("PASS") for k in judged)
    return ("answer-stuck" if v["answer"].startswith("ANSWER-STUCK") else "main"), ok


def run_verdict(arms, want):
    """The run's verdict from its arms (kind, passed, verdicts), main and answer-stuck alike
    (2026-10-20): NOT AS SPECIFIED if any judged arm has such an item; VOID with fewer than
    `want` main arms; INCONCLUSIVE if any judged arm has such an item; PASS if every judged
    arm passed. Arms that disagree on a judged item resolve through that order. Which trip
    latched is recorded per arm, never compared: spec 12.4's row says "Recorded, not judged:
    which trip latched (2 or 6) and when" (reviewer, 2026-10-25; until then main arms that
    disagreed on the trip were FLAKY)."""
    judged = [x for x in arms if x["kind"] in ("main", "answer-stuck")]
    mains = [x for x in judged if x["kind"] == "main"]
    items = lambda word: ["arm %d %s" % (x.get("n", i + 1), k) for i, x in enumerate(judged)
                          for k, v in x["verdicts"].items() if v.startswith(word)]
    bad, unsure = items("NOT AS SPECIFIED"), items("INCONCLUSIVE")
    if bad:
        return "NOT AS SPECIFIED: %s" % ", ".join(bad)
    if len(mains) < want:
        return "VOID: %d main arms of %d" % (len(mains), want)
    if unsure:
        return "INCONCLUSIVE: %s" % ", ".join(unsure)
    if all(x["passed"] for x in judged):
        return "PASS"
    return "ERROR: an arm did not pass, with no item NOT AS SPECIFIED or INCONCLUSIVE"


# -------------------------------------------------------------------- the rig --

class KeyFrames:
    """0x592 with IgnitionKeyState set by cantools; the unmapped bits as captured."""

    def __init__(self):
        import cantools
        self.db = cantools.database.load_file(DBC, strict=False)
        self.msg = self.db.get_message_by_frame_id(KEY_ID)
        mask = 0
        for s in self.msg.signals:
            if s.byte_order != "little_endian":
                raise ValueError("0x592 %s is not little-endian; the bit mask below would be wrong" % s.name)
            mask |= ((1 << s.length) - 1) << s.start
        self.mask = mask    # the bits the DBC maps

    def with_key(self, data, key):
        sig = self.msg.decode(data, decode_choices=False, scaling=False)
        sig["IgnitionKeyState"] = key
        enc = int.from_bytes(self.msg.encode(sig, scaling=False, strict=False), "little")
        orig = int.from_bytes(data, "little")
        out = ((orig & ~self.mask) | (enc & self.mask)).to_bytes(len(data), "little")
        return out

    def key_of(self, data):
        return self.msg.decode(data, decode_choices=False).get("IgnitionKeyState")


class Player(threading.Thread):
    """Loops the interlock slice on the Kvaser. key: None (as captured), 0 or 1.
    stop_after_vcm(): stop right after the next VCM 0x051 and return its send time."""

    def __init__(self, bus, stim, kf):
        super().__init__(daemon=True)
        self.bus, self.stim, self.kf = bus, stim, kf
        self.key = None
        self.stop_flag = threading.Event()
        self.stop_at_vcm = threading.Event()
        self.last_vcm = None            # (perf after send, payload hex)
        self.next_vcm = None            # the slice's 0x051 after that one (the order arms' probe)
        self.sent = self.fail = 0
        self.keys_sent = []             # (perf, decoded key)
        self.vcm_payloads = set()

    def _send(self, arb, data):
        import can
        try:
            self.bus.send(can.Message(arbitration_id=arb, data=data, is_extended_id=False))
            self.sent += 1
            return True
        except Exception:
            self.fail += 1
            return False

    def run(self):
        t0 = time.perf_counter()
        base = 0.0
        span = self.stim[-1][0] if self.stim else 1.0
        while not self.stop_flag.is_set():
            for k, (rel, arb, data) in enumerate(self.stim):
                if self.stop_flag.is_set():
                    return
                target = t0 + base + rel
                while True:
                    left = target - time.perf_counter()
                    if left <= 0:
                        break
                    time.sleep(min(left, 0.002))
                if arb == KEY_ID and self.key is not None:
                    data = self.kf.with_key(data, self.key)
                if arb == KEY_ID:
                    self.keys_sent.append((time.perf_counter(), self.kf.key_of(data)))
                ok = self._send(arb, data)
                if arb == VCM_ID and ok:
                    self.vcm_payloads.add(bytes(data).hex())
                    if self.stop_at_vcm.is_set():
                        self.last_vcm = (time.perf_counter(), bytes(data).hex())
                        self.next_vcm = next((bytes(d) for _, i, d in self.stim[k + 1:] + self.stim[:k] if i == VCM_ID), None)
                        self.stop_flag.set()
                        return
            base += span

    def stop_after_vcm(self, timeout=2.0):
        self.stop_at_vcm.set()
        self.join(timeout)
        return self.last_vcm


def replayer_open(inno):
    """The replayer: canmain on the held role (condition 5, 2026-11-18), opened with canbench's echo drain
    (module docstring, ECHOES)."""
    return inno.open(bitrate=500000, drain=True)


def _kb(KB):
    if KB is None:
        import kvaser_bus as KB  # noqa: N811  where it opens, as every tool here
    return KB


def player_start(kv, stim, kf, what, KB=None):
    """Waits out the open's frames before the first frame (kvaser_bus.drain_before_send; module docstring,
    LEFTOVER FRAMES), then starts a Player on `kv`. Returns the Player."""
    _kb(KB).drain_before_send(kv, what)
    pl = Player(kv, stim, kf)
    pl.start()
    return pl


def slice_close(pl, kv, KB=None):
    """Stops the slice right after its next VCM frame, stops canbench's echo drain CLOSE_AFTER_S - DRAIN_LEAD_S
    after that frame's send (kvaser_bus.drain_stop: its counts against the frames the Player sent), then calls
    the bus's shutdown CLOSE_AFTER_S after it. Returns (last, echoes, t_close_call, t_close)."""
    KB = _kb(KB)
    last = pl.stop_after_vcm()
    t_last = last[0] if last else time.perf_counter()
    time.sleep(max(0.0, t_last + CLOSE_AFTER_S - DRAIN_LEAD_S - time.perf_counter()))
    echoes = KB.drain_stop(kv, pl.sent, "nonode slice")
    time.sleep(max(0.0, t_last + CLOSE_AFTER_S - time.perf_counter()))
    t_close_call = time.perf_counter()     # condition 5's measure: from the shutdown call
    kv.shutdown()
    return last, echoes, t_close_call, time.perf_counter()


def back_stop(pl, kv, KB=None):
    """Stops the back phase's Player, then, ECHO_SETTLE_S later, canbench's echo drain (kvaser_bus.drain_stop;
    the bus is shut later, after the disarm). Returns the drain's counts."""
    KB = _kb(KB)
    pl.stop_flag.set()
    pl.join(3)
    time.sleep(ECHO_SETTLE_S)
    return KB.drain_stop(kv, pl.sent, "nonode back")


class Witness(threading.Thread):
    """The PCAN, passive. Every message with its own timestamp (us) and the host's."""

    def __init__(self, bus):
        super().__init__(daemon=True)
        self.bus = bus
        self.msgs = []      # (perf, hw_us, id, dlc, hex, is_error, epoch): epoch for device_fit (condition 5)
        self.states = []    # (perf, text): bus states python-can's pcan raised from recv (2026-11-19)
        self.stop = threading.Event()
        self.lock = threading.Lock()

    def run(self):
        while not self.stop.is_set():
            try:
                m = self.bus.recv(timeout=0.05)
                while m is not None:
                    with self.lock:
                        self.msgs.append((time.perf_counter(), m.timestamp * 1e6, m.arbitration_id, m.dlc,
                                          bytes(m.data).hex(), bool(m.is_error_frame), time.time()))
                    m = self.bus.recv(timeout=0.0)
            except Exception as e:      # noqa: BLE001  a bus state (error passive), not an end: recorded, read on
                # python-can's pcan raises the PCAN's error-passive state from recv; canmain_burst_check's witness
                # died of it on the bench (2026-11-19), and this PCAN, passive, counts receive errors in the silence
                with self.lock:
                    self.states.append((time.perf_counter(), "%s: %s" % (type(e).__name__, e)))
                time.sleep(0.001)

    def mark(self):
        with self.lock:
            return len(self.msgs)

    def since(self, i):
        with self.lock:
            return list(self.msgs[i:])


def clock_offset(msgs):
    """host perf (s) minus witness time (s), by the median over received messages,
    and its spread: maps witness times onto the host clock (receipt lags the wire)."""
    d = [p - hw / 1e6 for p, hw, *_ in msgs]
    if not d:
        return None, None
    d.sort()
    return statistics.median(d), d[len(d) * 9 // 10] - d[len(d) // 10]


def read_page(LF, t0):
    t_send = time.perf_counter()
    p = LF.page()
    t_recv = time.perf_counter()
    r = {"t_send": t_send, "t_recv": t_recv, "page": p is not None}
    if p is not None:
        drv = p.get("drv") or {}
        sch = p.get("sched") or {}
        r.update(mode=p.get("mode"), live=p.get("inhibit_live"), latched=p.get("abort_latched"), tx_ok=p.get("tx_ok"),
                 reason=p.get("abort_reason"), key_on=p.get("key_on"), err_n=p.get("err_n"),
                 state=drv.get("state"), tec=drv.get("tec"), rec=drv.get("rec"), bus_error=drv.get("bus_error"),
                 msgs_to_tx=drv.get("msgs_to_tx"), standdown=sch.get("standdown"), skipped=sch.get("skipped"),
                 uptime_ms=p.get("uptime_ms"))
    return r


class Poller(threading.Thread):
    def __init__(self, LF, hz):
        super().__init__(daemon=True)
        self.LF, self.period = LF, 1.0 / hz
        self.reads = []
        self.stop = threading.Event()

    def run(self):
        while not self.stop.is_set():
            t = time.perf_counter()
            self.reads.append(read_page(self.LF, 0))
            time.sleep(max(0.0, self.period - (time.perf_counter() - t)))


def x2_pins(logdir, tool=None):
    """`x2_hold.py pins` (the tool beside this one): whether the X2's CAN1 TX is driven. The tool's verdict line."""
    p = subprocess.run([sys.executable, "-B", tool or X2_HOLD, "pins"], capture_output=True,
                       text=True, timeout=120, cwd=os.getcwd())
    line = next((l for l in p.stdout.splitlines() if l.startswith("pins:")), None)
    if line is None:
        # the tool's own last line, so a refusal says why (run cb08, 2026-11-19, kept only "rc 2":
        # the tool had refused "GI_ESPTOOL_ARGV is not set")
        said = [l for l in p.stdout.splitlines() if l.strip()]
        line = "no pins line (rc %s): %s" % (p.returncode, said[-1] if said else "no output")
    return line


def x2_held(line):
    """Whether a `x2_hold.py pins` line shows CAN1 TX not driven: the verdict is "recessive" or "not driven, level
    unreadable" (the ROM leaves the input disabled). "dominant" (not driven but reads 0), "driven", "unknown" or
    no pins line is not held."""
    m = re.match(r"pins: TX \(GPIO\d+\) (.*?) -- ", line)
    return bool(m) and m.group(1) in ("recessive", "not driven, level unreadable")


def start_refusal(rec):
    """Why the run must not start, as (verdict, message), or None: the start reboot did not confirm, or the X2
    is not shown held."""
    if rec["reboot_start"]["rc"] != 0:
        return ("start reboot not confirmed", "the start reboot did not confirm: %s" % rec["reboot_start"]["line"])
    if not x2_held(rec["x2_pins_start"]):
        return ("X2 not held", "the X2 is not shown held (x2_hold.py pins: %s); hold it before the run"
                % rec["x2_pins_start"])
    return None


def reboot(step, a, stamp):
    """wican_reboot.py, --first wican_man (start) or --want wican_man (end): its verdict line and record."""
    out = os.path.join(RUNS, "nonode_bench_%s_reboot_%s.json" % (stamp, step))
    want = ["--first", "wican_man"] if step == "start" else ["--want", "wican_man"]
    p = subprocess.run([sys.executable, "-B", os.path.join(HERE, "wican_reboot.py"), "--label", "nonode %s" % step,
                        "--out", out, "--known", "wican_man=%s" % a.man_sha] + want, capture_output=True, text=True,
                       timeout=300)
    return {"rc": p.returncode, "line": (p.stdout.strip().splitlines() or [""])[-1], "record": os.path.basename(out)}


def run_arm(n, kv_open, pc_wit, LF, stim, kf, a):
    arm = {"n": n}
    poll = Poller(LF, a.poll_hz)
    t_start = time.perf_counter()
    # THE SLICE PLAYS ONLY WHILE THE WICAN IS ARMED (trip6_rearm_check.py, 2026-10-10): with
    # the X2 held and the PCAN passive, nothing but the WiCAN's running driver ACKs the
    # Kvaser, and unacknowledged replay frames are error frames the device would count the
    # moment it arms. So: arm on a quiet bus, start the slice once the driver runs; at the
    # end, stop the slice while the WiCAN still ACKs, then disarm.
    LF.dev_post("/gen_inhibit_set?mode=0")
    time.sleep(0.5)
    kv = kv_open()
    poll.start()
    LF.dev_post("/gen_inhibit_set?mode=3")
    t_arm = time.perf_counter()
    while time.perf_counter() - t_arm < DRIVER_WAIT_S and not (poll.reads and poll.reads[-1].get("state") == "running"):
        time.sleep(0.02)
    arm["driver_running_after_arm_s"] = round(time.perf_counter() - t_arm, 3)
    arm["driver_running"] = bool(poll.reads and poll.reads[-1].get("state") == "running")   # (i), judged
    pl = player_start(kv, stim, kf, "nonode slice")
    while time.perf_counter() - t_arm < 15 and not (poll.reads and poll.reads[-1].get("live")):
        time.sleep(0.05)
    arm["live_after_arm_s"] = (round(time.perf_counter() - t_arm, 3)
                               if poll.reads and poll.reads[-1].get("live") else None)
    time.sleep(a.live_s)
    w0 = pc_wit.mark()
    last, arm["echoes_slice"], t_close_call, t_close = slice_close(pl, kv)
    arm["vcm_payloads"] = sorted(pl.vcm_payloads)
    time.sleep(a.silence_s)
    t_reopen = time.perf_counter()
    kv = kv_open()
    pl2 = player_start(kv, stim, kf, "nonode back")
    time.sleep(a.back_s)
    t_keyoff = time.perf_counter()
    pl2.key = 0
    time.sleep(a.keyoff_s)
    t_keyon = time.perf_counter()
    pl2.key = 1
    time.sleep(a.keyon_s)
    arm["echoes_back"] = back_stop(pl2, kv)
    time.sleep(0.2)
    LF.dev_post("/gen_inhibit_set?mode=0")
    time.sleep(0.3)
    poll.stop.set()
    poll.join(10)
    kv.shutdown()
    msgs = pc_wit.since(w0)

    off, spread = clock_offset([m for m in msgs if not m[5]])
    arm["t_close_call"] = t_close_call
    arm["close_measure"] = close_measure(msgs, t_close_call, t_reopen, last[1] if last else None)
    arm.update(t_start=t_start, t_arm=t_arm, t_last_vcm=last[0] if last else None, t_close=t_close, t_reopen=t_reopen,
               t_keyoff=t_keyoff, t_keyon=t_keyon, last_vcm_payload=last[1] if last else None,
               clock={"host": "time.perf_counter (s)", "witness": "PCAN message timestamps (us)",
                      "offset_host_minus_witness_s": off, "offset_spread_p10_p90_s": spread},
               reads=poll.reads)

    def host(m):
        return m[1] / 1e6 + off if off is not None else m[0]

    data = [m for m in msgs if not m[5]]
    errs = [m for m in msgs if m[5]]
    # the last VCM frame on the wire: the last 0x051 with the payload the Player last sent
    i_last = max((i for i, m in enumerate(data) if m[2] == VCM_ID and m[4] == arm["last_vcm_payload"]
                  and host(m) <= t_close + SILENCE_EDGE_S), default=None)
    after = data[i_last + 1:] if i_last is not None else []
    dev051 = [m for m in after if m[2] == VCM_ID and host(m) < t_reopen]
    answer = dev051[0][4] if dev051 else None
    arm.update(
        answer_payload=answer,
        answer_copies_total=sum(1 for m in dev051 if m[4] == answer),
        answer_copies_before_close=sum(1 for m in dev051 if m[4] == answer and host(m) <= t_close),
        answer_copy_times=[host(m) for m in dev051 if m[4] == answer],
        device_051_payloads_after_last_vcm=sorted({m[4] for m in dev051}),
        witness_silence=[(m[1], m[2], m[3], m[4]) for m in data
                         if t_close + SILENCE_EDGE_S <= host(m) <= t_reopen],
        witness_error_reports_silence=[(round(host(m) - t_close, 6), m[2], m[4]) for m in errs
                                       if t_close <= host(m) <= t_reopen][:2000],
        witness_frames_total=len(data), witness_error_reports_total=len(errs))
    # from the nodes' return to the key-on: the device's 0x051 by provenance (live_jam_arm):
    # the first of two adjacent 0x051 with equal B5; a VCM frame seen twice (identical,
    # within DUP_MAX_US on the witness clock) is a duplicate, not the device
    seq = [(m[1], bytes.fromhex(m[4])) for m in data if m[2] == VCM_ID and t_reopen <= host(m) < t_keyon]
    dev, ndup = device_051_by_provenance(seq)
    arm["device_051_latched_phase"] = [round((t - seq[0][0]) / 1e6, 6) for t in dev]
    arm["vcm_duplicates_latched_phase"] = ndup
    run = longest_retry_run(arm["witness_silence"])
    stuck_key = run[2]
    arm["retry_run"] = {"copies": run[0], "frame": ("0x%03X" % stuck_key[0], stuck_key[1], stuck_key[2]) if stuck_key else None,
                        "median_gap_us": run[3],
                        "error_reports_before_first_copy": (
                            sum(1 for m in errs if t_close <= host(m) and run[1] >= 0
                                and m[1] < arm["witness_silence"][run[1]][0]) if run[1] >= 0 else None)}
    arm["diag_after_reopen_not_stuck"] = sum(1 for m in data if host(m) >= t_reopen and m[2] in DIAG_IDS
                                             and (stuck_key is None or (m[2], m[3], m[4]) != stuck_key))
    ks = pl2.keys_sent
    arm["key_decoded"] = {"off_phase": sorted({k for t, k in ks if t_keyoff + 0.05 <= t < t_keyon}),
                          "on_phase": sorted({k for t, k in ks if t >= t_keyon + 0.05}),
                          "back_phase": sorted({k for t, k in ks if t < t_keyoff})}
    arm["live_again_after_keyon"] = any(r.get("live") for r in poll.reads if r["t_send"] >= t_keyon)
    lr = [r for r in poll.reads if r.get("page")]
    arm["recorded"] = {
        "trip": next((r.get("reason") for r in lr if r.get("latched")), None),
        "tec": [r.get("tec") for r in lr if t_close <= r["t_send"] <= t_reopen],
        "rec": [r.get("rec") for r in lr if t_close <= r["t_send"] <= t_reopen],
        "states": sorted({str(r.get("state")) for r in lr}),
        "bus_off_seen": any(str(r.get("state")).lower().replace("-", "_") == "bus_off" for r in lr),
        "bus_error_max": max([r.get("bus_error") or 0 for r in lr], default=None),
        "err_n_max": max([r.get("err_n") or 0 for r in lr], default=None)}
    for r in poll.reads:          # times relative to the arm start, for reading
        r["t_send_rel"] = round(r["t_send"] - t_start, 4)
    return arm


def run_order_arm(n, control, kv_open, pc_wit, LF, stim, kf, a):
    """One order arm (module docstring): the record judge_order reads."""
    import can
    arm = {"n": n, "control": control}
    fault = bytearray(next(d for _, i, d in stim if i == FAULT_ID))
    if not control:
        fault[7] = FAULT_B7
    send = lambda i, d: kv.send(can.Message(arbitration_id=i, data=bytes(d), is_extended_id=False))
    poll = Poller(LF, a.poll_hz)
    LF.dev_post("/gen_inhibit_set?mode=0")
    time.sleep(0.5)
    kv = kv_open()
    try:
        poll.start()
        LF.dev_post("/gen_inhibit_set?mode=3")
        t_arm = time.perf_counter()
        while time.perf_counter() - t_arm < DRIVER_WAIT_S and not (poll.reads and poll.reads[-1].get("state") == "running"):
            time.sleep(0.02)
        pl = player_start(kv, stim, kf, "nonode order")
        while time.perf_counter() - t_arm < 15 and not (poll.reads and poll.reads[-1].get("live")):
            time.sleep(0.05)
        time.sleep(1.0)
        last = pl.stop_after_vcm()
        sent = pl.sent
        if last:
            time.sleep(FAULT_AT_S / 2)          # the slice's own frames are off the wire and read: the mark is after them
            w0 = pc_wit.mark()
            time.sleep(max(0.0, last[0] + FAULT_AT_S - time.perf_counter()))
            send(FAULT_ID, fault)
            arm["t_fault"] = time.perf_counter()
            time.sleep(max(0.0, last[0] + PROBE_AT_S - time.perf_counter()))
            send(VCM_ID, pl.next_vcm)
            arm["t_probe"] = time.perf_counter()
            sent += 2
        time.sleep(1.0)
        arm.update(t_last_vcm=last[0] if last else None, fault=bytes(fault).hex(),
                   probe=pl.next_vcm.hex() if pl.next_vcm else None)
        if last:
            arm["wire_after_slice"] = [(m[2], m[4]) for m in pc_wit.since(w0) if not m[5]]
        arm["echoes_slice"] = _kb(None).drain_stop(kv, sent, "nonode order")
        LF.dev_post("/gen_inhibit_set?mode=0")
    finally:
        poll.stop.set()
        if poll.ident:
            poll.join(10)
        kv.shutdown()
    arm["reads"] = poll.reads
    return arm


def rejudge(path, order_path=None):
    """--rejudge <nonode_bench_<stamp>.json>: run_verdict again over the record's stored arms,
    with the run's own --arms, and write <stem>_rejudged.json beside it. The record itself is
    not changed, and the arms' own verdicts (judge_arm) are taken as stored. For a record made
    before the trip stopped being compared (reviewer, 2026-10-25)."""
    with open(path, encoding="utf-8") as fh:
        rec = json.load(fh)
    want = (rec.get("args") or {}).get("arms", 3)
    order = None
    if order_path:          # the latch item again, with the order another run's order arms measured
        with open(order_path, encoding="utf-8") as fh:
            orec = json.load(fh)
        order = order_of(orec.get("order_arms") or [], (orec.get("args") or {}).get("order_arms", ORDER_ARMS))
        for x in rec["arms"]:
            x["verdicts"]["latch"] = latch_item(x, order)
            x["kind"], x["passed"] = arm_verdict(x["verdicts"])
    out = {"rejudged_from": os.path.basename(path), "rejudged_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "rule": "run_verdict without the trip comparison (spec 12.4: the trip is recorded, not judged)",
           "order": order, "order_from": os.path.basename(order_path) if order_path else None,
           "want_main_arms": want, "verdict_before": rec.get("verdict"),
           "verdict": run_verdict(rec["arms"], want),
           "arms": [{"n": x.get("n"), "kind": x["kind"], "passed": x["passed"],
                     "trip": (x.get("recorded") or {}).get("trip"), "latch": x["verdicts"].get("latch")}
                    for x in rec["arms"]]}
    dst = os.path.splitext(path)[0] + "_rejudged.json"
    if order_path:
        print("order: %s (%s)" % (order, out["order_from"]))
        for x in out["arms"]:
            print("arm %s: %s  latch %s" % (x["n"], x["kind"], x["latch"]))
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1)
    print("verdict: %s (was %s); wrote %s" % (out["verdict"], out["verdict_before"], dst))
    return 0 if out["verdict"] == "PASS" else 1


def main():
    if sys.argv[1:2] == ["--rejudge"]:
        return rejudge(sys.argv[2], sys.argv[4] if sys.argv[3:4] == ["--order"] else None)
    ap = argparse.ArgumentParser()
    ap.add_argument("--termination", required=True, help="where the CAN1 terminators are, as read on the bench")
    ap.add_argument("--man-sha", required=True, help="wican_man's elf_sha256 (64 hex), for wican_reboot.py")
    ap.add_argument("--arms", type=int, default=3)
    ap.add_argument("--max-arms", type=int, default=6)
    ap.add_argument("--order-arms", type=int, default=ORDER_ARMS)
    ap.add_argument("--live-s", type=float, default=5.0)
    ap.add_argument("--silence-s", type=float, default=3.0)
    ap.add_argument("--back-s", type=float, default=3.0)
    ap.add_argument("--keyoff-s", type=float, default=0.5)
    ap.add_argument("--keyon-s", type=float, default=2.5)
    ap.add_argument("--poll-hz", type=float, default=20.0)
    a = ap.parse_args()
    import can
    import lowid_flood_skip_bench as LF
    stamp = time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(RUNS, exist_ok=True)
    kf = KeyFrames()
    stim = LF.build_stimulus()
    rec = {"when": stamp, "args": vars(a), "termination": a.termination,
           "nodes": {"WiCAN": "on CAN1 (the device)",
                     "canmain": "CAN1's Innomaker, NORMAL, the replayer (gs_usb over libusb, by its canctl role); "
                                "closed in the silence",
                     "Kvaser": "CAN1, link down (read back in kvaser_link_start)",
                     "PCAN": "CAN1, PASSIVE (listen-only), the witness", "X2": "CAN1, held in ROM (see x2_pins)",
                     "canchg": "on the X2's CAN2, not CAN1 (bench-holder.md); never opened"},
           "reboot_start": reboot("start", a, stamp), "x2_pins_start": x2_pins(RUNS),
           "page_start": read_page(LF, 0), "arms": []}
    refused = start_refusal(rec)
    if refused:
        print("REFUSED: %s" % refused[1])
        rec["verdict"] = "REFUSED: %s" % refused[0]
        with open(os.path.join(RUNS, "nonode_bench_%s.json" % stamp), "w", encoding="utf-8") as fh:
            json.dump(rec, fh, indent=1, default=str)
        return 2
    pc = None
    import kvaser_bus as KB  # noqa: E402  the adapters by their canctl roles
    # the Kvaser down, read back: an up kvaser link ACKs with no socket open (condition 5)
    rec["kvaser_link_start"] = KB.link_down()
    held = KB.innomaker_held(REPLAYER_ROLE)
    inno = held.__enter__()
    try:
        pc = KB.pcan_bus(bitrate=500000, state=can.BusState.PASSIVE)    # the PCAN by its canctl role (2026-11-18)
        wit = Witness(pc)
        wit.start()

        def kv_open():
            return replayer_open(inno)
        rec["order_arms"] = []
        for n in range(1, 4 * a.order_arms + 1):            # fault and control in turn
            arm = run_order_arm(n, n % 2 == 0, kv_open, wit, LF, stim, kf, a)
            arm["order"], arm["why"] = judge_order(arm)
            rec["order_arms"].append(arm)
            print("order %d%s: %s  %s" % (n, " control" if arm["control"] else "", arm["order"], arm["why"]))
            sys.stdout.flush()
            done = [sum(1 for x in rec["order_arms"] if x["order"] and x["control"] == c) for c in (False, True)]
            if min(done) >= a.order_arms:
                break
            time.sleep(2.0)
        rec["order"] = order_of(rec["order_arms"], a.order_arms)
        print("the page's copy and the trips of one pass: %s" % (rec["order"] or "not measured"))
        main_done = 0
        for n in range(1, a.max_arms + 1):
            arm = run_arm(n, kv_open, wit, LF, stim, kf, a)
            arm["verdicts"] = judge_arm(arm, rec["order"])
            kind, ok = arm_verdict(arm["verdicts"])
            arm["kind"], arm["passed"] = kind, ok
            rec["arms"].append(arm)
            print("arm %d: %s %s  %s" % (n, kind, "PASS" if ok else "--", arm["verdicts"]))
            sys.stdout.flush()
            main_done += kind == "main"
            if main_done >= a.arms:
                break
            time.sleep(2.0)
        wit.stop.set()
        wit.join(3)
        rec["witness_states"] = [(round(t, 6), s) for t, s in wit.states]    # host perf s
    finally:
        try:
            LF.dev_post("/gen_inhibit_set?mode=0")
        except Exception:
            pass
        if pc is not None:
            try:
                rec["pcan_status_end"] = pc.status_string()
            except Exception:
                pass
            pc.shutdown()
        held.__exit__(*sys.exc_info())      # canmain back to socketcan, down, read back
    rec["x2_pins_end"] = x2_pins(RUNS)
    rec["reboot_end"] = reboot("release", a, stamp)
    if rec["reboot_end"]["rc"] != 0:
        rec["release_not_confirmed"] = rec["reboot_end"]["line"]
    rec["page_end"] = read_page(LF, 0)
    rec["verdict"] = run_verdict(rec["arms"], a.arms)
    path = os.path.join(RUNS, "nonode_bench_%s.json" % stamp)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1, default=str)
    print("verdict: %s; wrote %s" % (rec["verdict"], path))
    return 0 if rec["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
