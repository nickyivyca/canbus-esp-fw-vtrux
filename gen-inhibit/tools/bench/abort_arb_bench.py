#!/usr/bin/env python3
"""Spec 12.4 "an abort in the arbitration field, on the hardware" (added 2026-12-30, user, Q199;
5.2 items 4, 5, 6 and 9), and the row "every 0x051 of the device is the expected answer, byte for
byte" (user, 2026-12-31, Q201). Gen-inhibit tester, 2026-12-30.

THE IMAGE: the product's scheduler in INHIBIT, in a test build with twai_port T23's switch: the
first abort of each telemetry page waits until the page is in its arbitration field. An image
without it can be run too, to test the stimulus; it is then not judged (exit 2).

THE STIMULUS (the PCAN, one queue, so the order on the wire is the order queued). The interlock
slice (lowid_flood_skip_bench.build_stimulus), its 0x051 put on an exact 10 ms grid; the slice's
own spacing is 1.9 to 33 ms. Its 1200 counters run on at the wrap. Every second VCM cycle is HELD:
one batch, back to back:

    VCM(k)  the slice's other frames  the filler 0x7EF ...  VCM(k+1)  the tail

A page is handed to the controller after the device's answer to VCM(k). The bus is then never free
for it, because each frame of the batch beats it: the page waits, and when VCM(k+1) comes the
device aborts it for the answer. 0x7EF differs from a page's ID (0x7F1 and up) only at the seventh
ID bit, so the page stays in arbitration for a while before it loses.
    loses   the tail is 8 filler frames. The wait for the arbitration field ends at the start of the
            tail's second frame, which beats the page. The bus stays busy after it, so the worker
            passes that see the free buffer come at once (twai_port T23).
    wins    the tail is 1 filler frame, then nothing for about 3 ms. The worker reads "awaiting"
            during that frame; the page then starts alone, and wins.
    arms    25 short arms, 2 s each, on the stimulus of "wins" with every other frame of the slice
            in the held batch: nothing is on the bus between a page and the VCM's next 0x051.
In the free cycle after it the pages go out. No page frame is due in a held cycle in particular:
about half of the pages come due in one.

THE WITNESS (the Kvaser) judges, by ORDER, not by time (its stamps are coarse at frame scale):
  - every VCM 0x051 has exactly one answer before the VCM's next one. The answer is byte-identical to
    the VCM's next frame, so each payload must come exactly twice in a row;
  - loses: the answer goes before the page, and not after the whole tail. A page that still waits when
    the tail ends goes out first and holds up the answer: BLOCKED, a FAIL. No page goes out twice.
    A page that found a gap in the tail won (counted, no fault);
  - a page goes out at most once more for each abort that it won (5.2 item 6; user, 2026-12-31, Q202).
    So each copy that is followed by another one must have won in a held cycle: right behind the VCM's
    0x051 and its tail, and right before the answer. One that did not is a copy too many: a FAIL;
  - every 0x051, over the whole record, is one of the slice's payloads and in its place: the bytes of the
    0x051 before it, or those that the slice has next. So a device's frame that is not the answer to
    the VCM's last 0x051 is found, whichever byte is wrong. A step in the counter 5 ms or more after the
    0x051 before it is the sender's (a VCM frame left out), and no answer;
  - no page has a 0x051's data, or not 8 bytes. A page with only some of its bytes changed is not found.
FROM THE DEVICE'S PAGE, as differences over the case: no skipped answer; INHIBIT live throughout; the
aborts issued in the arbitration field; the longest time from a first abort to an empty buffer, at most
1.5 ms (T23: the figure can be too long, never too short; the limit: user, 2026-12-31, Q201). It is
judged only in a run with no web traffic, so the page is read once at the start of the case and once at
its end. With --web it is read once a second, and the time is only recorded. Give --web too when another tool
reads the page during the run: this one cannot see that. The time is a maximum since the
boot. If it was over the limit before the case and did not rise in it, it says nothing of the case: VOID,
and the board needs a boot first. The test build's wait counts
in the scheduler's own bound, so abort_bound_hit may rise by the number of waits that ran out,
and not by more. RECORDED, not judged: how many abort commands came after a first one; that is no
failure on either board. The build is not for reply times or receive losses: interrupts are off
during the wait. answer_after_ms is recorded to show what the stimulus did, and is not judged.
HOW MANY ABORTS (200 in each case). The witness sees a page that won, not the abort. So the count
is a lower bound. In "loses": the port's count less the pages that won. In "wins": a page that went out
again both won and was aborted, so each copy after the first counts. If the device sends it once only, the bound is the
port's count less the events whose page went out only after the answer; that is a poor bound, because
a page that comes due in the free cycle looks the same.

THE CAN-FAIL is the same build with the abort command taken out. It must FAIL "loses" (BLOCKED). In
"wins" it gives the same order as a correct one: the page completes, then the answer goes. Only the
second copy is missing, so "wins" is then VOID, not FAIL. (On the Pro, 2026-12-30, it failed "wins"
too: the device counted three skips within 1 s and latched after 10 s.) The can-fail of the arms, and of
the bytes, is the test build of 885ec416, which put such frames on the bus.

ARMS: judged on the bytes of each 0x051 and on the bus-error frames, over each arm's whole record. An arm
counts when the device answered 50 times or more and T23 counted an abort in it; 25 must count. Lost
answers and latches are recorded: this stimulus leaves the bus silent, and the row is on the bytes.

REPEATS: the tool's sender pauses for 30 to 90 ms now and then, and VCM frames can be missing after it. A run that is VOID for
that reason alone is made again, 3 runs at most. Each stays in the record, and the last one is the verdict.

    GI_WICAN_SSID=... python3.13 -B abort_arb_bench.py --out <folder> [--cases loses,wins,arms] [--seconds 200] [--web]
    python3.13 -B abort_arb_bench.py --judge <record.json>      (a saved run; no bench)
Exit 0 PASS in each case, 1 a FAIL, 2 refused, VOID or not judged. Writes abort_arb_<stamp>.json and a
witness file for each case. Tested by test_abort_arb_bench.py (no bench).
"""
import argparse
import functools
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

VCM = 0x051
FILLER = 0x7EF
PAGES = (0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9, 0x7FA, 0x7FB)       # the last two: an image with the engine monitor (M8.3)
CYCLE_S = 0.010
QUIET_S = 0.003             # after VCM(k+1): nothing else of the slice is sent for this long
TAIL = {"loses": 8, "wins": 1, "arms": 1}
WANT = 200
FREE_US = 1500              # 5.2 item 4 (it was 1000 until 2026-12-31, user, Q201)
NEAR_S = 0.005              # an answer is nearer than this to its VCM frame, and the VCM's own frames are not
TWICE_S = 0.030             # the same page, the same bytes, within this: sent again
LIVE_S = 15.0
ARMS, ARM_S, ARM_LIVE_S, ARM_ANSWERS = 25, 2.0, 1.0, 50
RUNS = 3                    # of a case, when VCM frames that the sender left out are all that is wrong
BIT_US = 2.0
ROLE_FILL, ROLE_TAIL = 0x46, 0x54
# twai_port T23's figures on the device's page, object "twai_port" (the implementor's names, 2026-12-30).
# Only an image built with the switch has them; a run without them is not judged. All count from the boot.
T23 = {"in_arbitration": "aborts_in_arbitration", "ran_out": "waits_ran_out", "longest_free_us": "free_max_us"}


# ------------------------------------------------------------------ the stimulus

@functools.lru_cache(maxsize=None)
def air_us(arb, data):
    """One standard data frame on the wire with its stuff bits and the 3 bits after it, in us."""
    bits = [0] + [arb >> i & 1 for i in range(10, -1, -1)] + [0, 0, 0] + [len(data) >> i & 1 for i in range(3, -1, -1)]
    for b in data:
        bits += [b >> i & 1 for i in range(7, -1, -1)]
    crc = 0
    for b in bits:
        nxt = b ^ (crc >> 14 & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    bits += [crc >> i & 1 for i in range(14, -1, -1)]
    stuffed, run, last = 0, 0, None
    for b in bits:
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            stuffed += 1
            last, run = 1 - b, 1
    return (len(bits) + stuffed + 10 + 3) * BIT_US      # CRC delimiter, ACK, ACK delimiter, EOF; IFS


def filler(event, index, role):
    return bytes([event & 0xFF, event >> 8 & 0xFF, index, role, 0xAA, 0xAA, 0xAA, 0xAA])


def on_grid(stim):
    """(VCM payloads, the other frames [(t, id, data)], the span): cycle i's 0x051 goes at i * 10 ms.
    ValueError if the counter does not run on from the last to the first, or the count is odd."""
    vcm = [d for _t, a, d in stim if a == VCM]
    if len(vcm) % 2 or not vcm:
        raise ValueError("%d VCM frames: an even number is needed" % len(vcm))
    for a, b in zip(vcm, vcm[1:] + vcm[:1]):
        if (a[5] + 1) & 15 != b[5] & 15:
            raise ValueError("the slice's 0x051 counter does not run on")
    span = len(vcm) * CYCLE_S
    return vcm, [(t, a, d) for t, a, d in stim if a != VCM and t < span], span


def batches(stim, case):
    """[(time, [(id, data or None, index, role)])] of one pass, and its span. A filler has data None:
    the sender puts the event's number in. A held batch is at each even cycle."""
    vcm, others, span = on_grid(stim)
    quiet = CYCLE_S + 1e-6 if case == "arms" else QUIET_S   # arms: every other frame in the held batch
    out = []
    held = [[] for _ in range(len(vcm) // 2)]
    for t, a, d in others:
        pair = int(t / (2 * CYCLE_S))
        if t - pair * 2 * CYCLE_S < CYCLE_S + quiet:
            held[pair].append((a, d))
        else:
            out.append((t, [(a, d, 0, 0)]))
    fill_us = air_us(FILLER, filler(0x155, 0x15, ROLE_FILL))
    for pair, frames in enumerate(held):
        first, second = vcm[2 * pair], vcm[2 * pair + 1]
        left = CYCLE_S * 1e6 - air_us(VCM, first) - air_us(VCM, second) - sum(air_us(a, d) for a, d in frames)
        n = int(left / fill_us)
        if n < 4:
            raise ValueError("no room for the filler in cycle %d" % (2 * pair))
        batch = [(VCM, first, 0, 0)] + [(a, d, 0, 0) for a, d in frames]
        batch += [(FILLER, None, i, ROLE_FILL) for i in range(n)]
        batch += [(VCM, second, 0, 0)] + [(FILLER, None, i, ROLE_TAIL) for i in range(TAIL[case])]
        out.append((pair * 2 * CYCLE_S, batch))
    return sorted(out, key=lambda b: b[0]), span


def due_after(stim):
    """{each 0x051 payload of the slice: the payload that comes next}, as hex. The second is also the right answer to the
    first. ValueError if one payload has two that follow it: then the bytes cannot be judged."""
    vcm = [d.hex() for d in on_grid(stim)[0]]
    due = {}
    for a, b in zip(vcm, vcm[1:] + vcm[:1]):
        if due.setdefault(a, b) != b:
            raise ValueError("the slice has two different frames after 0x051 %s" % a)
    return due


class Sender(threading.Thread):
    """The batches looped at their times (canbench's replay.pace); each batch queued at once."""

    def __init__(self, bus, sched, span, pacer=None):
        super().__init__(daemon=True)
        self.bus, self.sched, self.span, self.pacer = bus, sched, span, pacer
        self.stop_flag = threading.Event()
        self.event = self.sent = self.fail = 0
        self.first_errors = []
        self.batch_s = 0.0                      # the longest time to queue one batch
        self.pace_result = None

    def _batch(self, frames):
        import can
        t0 = time.perf_counter()
        for a, d, i, role in frames:
            try:
                self.bus.send(can.Message(arbitration_id=a, data=filler(self.event, i, role) if d is None else d,
                                          is_extended_id=False), timeout=0.01)
                self.sent += 1
            except Exception as e:              # noqa: BLE001  counted: a lost frame makes the run VOID
                self.fail += 1
                if len(self.first_errors) < 10:
                    self.first_errors.append("%s: %s" % (type(e).__name__, e))
        if len(frames) > 1:
            self.event += 1
            self.batch_s = max(self.batch_s, time.perf_counter() - t0)

    def run(self):
        R = self.pacer or __import__("kvaser_bus").replay()
        self.pace_result = R.pace(R.looped(self.sched, self.span), self._batch, wait="hybrid", spin_s=0.002,
                                  stop=self.stop_flag)

    def close(self):
        self.stop_flag.set()
        self.join(timeout=5.0)
        return {"sent": self.sent, "fail": self.fail, "events": self.event, "first_errors": self.first_errors,
                "longest_batch_ms": round(self.batch_s * 1e3, 2), "alive_after_stop": self.is_alive()}


# ------------------------------------------------------------------ the witness's log

def role_of(f):
    """("fill" or "tail", event, index) of a filler frame, else None. f: (t, id, hex)."""
    if f[1] != FILLER or len(f[2]) != 16:
        return None
    d = bytes.fromhex(f[2])
    return {ROLE_FILL: "fill", ROLE_TAIL: "tail"}.get(d[3], "?"), d[0] | d[1] << 8, d[2]


def answers(frames):
    """Each VCM 0x051 and its one answer: {"vcm", "missing", "extra", "left_out", "first": [...]}. Runs of one
    payload must have length 2; the first and the last run may be cut by the window.
    A VCM frame that the sender left out is no lost answer (2026-12-31): then the answer to the frame before it stands
    alone, within NEAR_S of that frame, and the next VCM frame, a cycle later, stands alone too. Such a pair counts once
    in left_out. A device that lost both answers shows the same only when two VCM frames came within NEAR_S of each other,
    after a stall of the sender; its own count of skipped answers then tells them apart, and it is judged too."""
    v = [(t, h) for t, a, h in frames if a == VCM]
    runs = []
    for t, h in v:
        if runs and runs[-1][1] == h:
            runs[-1][2] += 1
        else:
            runs.append([t, h, 1])
    ends = [t for (t, h), (_t, k) in zip(v, v[1:] + [(0, None)]) if h != k]         # each run's last frame
    out = set()                                                                     # the runs of the pairs
    for i in range(1, len(runs) - 1):
        if (i not in out and runs[i][2] == runs[i + 1][2] == 1 and runs[i][0] - ends[i - 1] < NEAR_S
                and runs[i + 1][0] - runs[i][0] >= NEAR_S):
            out |= {i, i + 1}
    pairs = len(out) // 2
    runs = [r for i, r in enumerate(runs) if i not in out and 0 < i < len(runs) - 1]
    bad = [r for r in runs if r[2] != 2]
    return {"vcm": len(runs), "missing": sum(1 for r in bad if r[2] < 2), "extra": sum(1 for r in bad if r[2] > 2), "left_out": pairs,
            "first": [[round(t, 4), h, n] for t, h, n in bad[:5]]}


def events(frames, case):
    """One dict per held cycle that is whole on the witness: its class and what it rests on.
      leaked    a page went out between the answer to VCM(k) and VCM(k+1): a gap in the batch
      won       a page went before the answer to VCM(k+1), and the tail was not over ("loses"), or it was
                ("wins", where the tail is that one frame)
      blocked   "loses" only: the whole tail, then a page, then the answer
      after     the answer first, then a page before VCM(k+2)
      none      no page in the cycle
      broken    the frames are not in the stimulus's order, or an answer is missing: not an event"""
    at = [i for i, f in enumerate(frames) if f[1] == VCM]
    n_tail = TAIL[case]
    out = []
    last = {}                                   # event -> index of its last filler before VCM(k+1)
    for i, f in enumerate(frames):
        r = role_of(f)
        if r and r[0] == "fill":
            last[r[1]] = i
    where = {i: n for n, i in enumerate(at)}
    for ev, i in sorted(last.items(), key=lambda x: x[1]):
        k1 = next((j for j in range(i + 1, min(i + 4, len(frames))) if frames[j][1] == VCM), None)
        n = where.get(k1)
        if n is None or n < 2 or n + 2 >= len(at):
            if n is None and i + 4 < len(frames):
                out.append({"event": ev, "class": "broken", "why": "no 0x051 after the last filler"})
            continue
        ans0, ans1, k2 = at[n - 1], at[n + 1], at[n + 2]
        same = frames[ans0][2] == frames[k1][2] and frames[ans1][2] == frames[k2][2] and frames[k1][2] != frames[k2][2]
        if not same:
            out.append({"event": ev, "class": "broken", "why": "not one answer to each"})
            continue
        before, after = frames[k1 + 1:ans1], frames[ans1 + 1:k2]
        tails = [j for j, f in enumerate(before) if (role_of(f) or ("",))[0] == "tail"]
        page = next((j for j, f in enumerate(before) if f[1] in PAGES), None)
        e = {"event": ev, "t": round(frames[k1][0], 5), "tail_before_answer": len(tails),
             "answer_after_ms": round((frames[ans1][0] - frames[k1][0]) * 1e3, 3),
             "leaked": sum(1 for f in frames[ans0 + 1:k1] if f[1] in PAGES)}
        if page is not None:
            tail_before_page = sum(1 for j in tails if j < page)
            e["tail_before_page"] = tail_before_page
            e["class"] = "blocked" if case == "loses" and tail_before_page >= n_tail else "won"
        elif any(f[1] in PAGES for f in after):
            e["class"] = "after"
        else:
            e["class"] = "none"
        out.append(e)
    return out


def copies(frames):
    """Each page's copies, as lists of indexes: the same ID and bytes, each within TWICE_S of the one before."""
    out, seen = [], {}
    for i, (t, a, h) in enumerate(frames):
        if a not in PAGES:
            continue
        g = seen.get((a, h))
        if g and t - frames[g[-1]][0] <= TWICE_S:
            g.append(i)
        else:
            seen[(a, h)] = g = [i]
            out.append(g)
    return out


def twice(frames):
    """The pages sent again: a list of [t, id, copies], copies 2 or more."""
    return [[round(frames[g[0]][0], 5), "0x%03X" % frames[g[0]][1], len(g)] for g in copies(frames) if len(g) > 1]


def won_here(frames, i, case):
    """The page at i won in a held cycle, by the order alone: before it the VCM's 0x051 that ends the held batch, with the tail or
    a part of it between ("loses": not the whole tail); after it the next 0x051, with only the rest of the tail between."""
    def tail(j):
        return 0 <= j < len(frames) and (role_of(frames[j]) or ("",))[0] == "tail"
    j, k = i - 1, i + 1
    while tail(j):
        j -= 1
    while tail(k):
        k += 1
    held = any((role_of(f) or ("",))[0] == "fill" for f in frames[max(0, j - 3):max(0, j)])
    return (j >= 0 and k < len(frames) and frames[j][1] == frames[k][1] == VCM and held
            and not (case == "loses" and i - 1 - j >= TAIL[case]))


def unearned(frames, case, t0, t1):
    """The copies too many of the pages that first went out in [t0, t1): [t, id, which copy]. A copy that is followed by
    another one must have won in a held cycle. One frame is in one cycle, so each has a cycle of its own."""
    return [[round(frames[g[n + 1]][0], 5), "0x%03X" % frames[i][1], n + 2] for g in copies(frames) if t0 <= frames[g[0]][0] < t1
            for n, i in enumerate(g[:-1]) if not won_here(frames, i, case)]


def wrong(frames, due):
    """Each 0x051 that is not in its place: [t, hex, why]. due: due_after()'s."""
    out, last, n = [], None, 0
    for t, a, h in frames:
        if a != VCM:
            continue
        if h not in due:
            out.append([round(t, 5), h, "not a payload of the slice"])
            continue
        if last is not None and h not in (last[1], due[last[1]]) and t - last[0] < NEAR_S:
            out.append([round(t, 5), h, "after %s" % last[1]])
            continue
        n = n + 1 if last is not None and h == last[1] else 1
        if n > 2:
            out.append([round(t, 5), h, "the same bytes for the %d. time" % n])
        last = (t, h)
    return out


def mixed(frames):
    """The pages with a 0x051's data or not 8 bytes long: [t, id, data]."""
    seen = {h for _t, a, h in frames if a == VCM}
    return [[round(t, 5), "0x%03X" % a, h] for t, a, h in frames if a in PAGES and (h in seen or len(h) != 16)]


def analyse(case, frames, errs, t0, t1, due):
    fr = [f for f in frames if t0 <= f[0] < t1]
    ev = events(fr, case)
    count = {c: sum(1 for e in ev if e["class"] == c) for c in ("won", "blocked", "after", "none", "broken")}
    tw = twice(fr)
    ms = sorted(e["answer_after_ms"] for e in ev if e["class"] == "after")
    return {"case": case, "frames": len(fr), "errors": sum(1 for t in errs if t0 <= t < t1), "answers": answers(fr),
            "events": len(ev), "classes": count, "leaked": sum(e.get("leaked", 0) for e in ev),
            "pages": sum(1 for f in fr if f[1] in PAGES), "twice": len(tw), "most_copies": max([c[2] for c in tw] or [1]),
            "again": sum(c[2] - 1 for c in tw), "unearned": unearned(frames, case, t0, t1), "wrong": wrong(frames, due),
            "answer_after_ms_when_page_after": [ms[0], ms[len(ms) // 2], ms[-1]] if ms else None,
            "tail_before_answer_most": max([e["tail_before_answer"] for e in ev if e["class"] == "after"] or [0]),
            "mixed": mixed(fr), "first_bad": [e for e in ev if e["class"] in ("blocked", "broken")][:5]}


def delta(before, after):
    """The device's figures over the case, from two readings (device())."""
    if not before or not after:
        return None
    out = {k: None if before.get(k) is None or after.get(k) is None else after[k] - before[k]
           for k in ("skipped", "in_arbitration", "ran_out", "aborted", "requeued", "dropped", "aborts", "abort_cmds",
                     "abort_bound_hit")}
    out["longest_free_us"] = after.get("longest_free_us")
    out["longest_free_us_before"] = before.get("longest_free_us")
    both = out["aborts"] is not None and out["abort_cmds"] is not None
    out["commands_after_a_first"] = out["abort_cmds"] - out["aborts"] if both else None
    return out


def judge(case, an, dev, live, sender_fail, web=False):
    """(verdict, [why]). VOID: the run cannot show it. A FAIL outranks a VOID. web: there was web traffic."""
    fails, voids, notes = [], [], []
    a, c = an["answers"], an["classes"]
    if a["missing"] or a["extra"]:
        fails.append("of %d VCM 0x051, %d with no answer before the next, %d with more than one" % (a["vcm"], a["missing"], a["extra"]))
    if c["blocked"]:
        fails.append("%d answers waited for a page behind the whole tail" % c["blocked"])
    if an["errors"]:
        fails.append("%d bus-error frames" % an["errors"])
    if an["wrong"]:
        fails.append("%d 0x051 that are not the expected answer, the first %s: %s" % (len(an["wrong"]), an["wrong"][0][1], an["wrong"][0][2]))
    if an["mixed"]:
        fails.append("%d frames with another frame's data, the first %s %s" % (len(an["mixed"]), an["mixed"][0][1], an["mixed"][0][2]))
    if not live:
        fails.append("the inhibit was not live throughout")
    if an["unearned"]:
        fails.append("%d copies too many of a page, the first of %s, its copy %d: the one before it won in no held cycle" % (
            len(an["unearned"]), an["unearned"][0][1], an["unearned"][0][2]))
    if sender_fail:
        voids.append("%d frames of the stimulus were not sent" % sender_fail)
    if a.get("left_out"):
        voids.append("%d VCM frames were left out by the sender" % a["left_out"])
    if a["vcm"] < WANT:
        voids.append("only %d VCM frames on the witness" % a["vcm"])
    if dev is None:
        voids.append("the device's page was not read")
    else:
        if dev["skipped"] is None:
            voids.append("the page has no count of skipped answers")
        elif dev["skipped"]:
            fails.append("%d answers skipped" % dev["skipped"])
        if dev["dropped"]:
            fails.append("%d pages dropped" % dev["dropped"])
        over = (dev["abort_bound_hit"] or 0) - (dev["ran_out"] or 0)
        if over > 0:
            fails.append("%d aborts passed the bound of 5.2 item 4 with no wait that ran out" % over)
        if dev["in_arbitration"] is None or dev["longest_free_us"] is None:
            voids.append("no twai_port T23 figures: not the test build")
        else:
            n = dev["in_arbitration"]
            sure = n - c["won"] if case == "loses" else min(n, c["won"], max(an["again"], n - c["after"]))
            if sure < WANT:
                voids.append("%d aborts are sure to be of this case (want %d): %d in the arbitration field, %d pages won, %d copies "
                             "went out again, %d pages after the answer" % (sure, WANT, n, c["won"], an["again"], c["after"]))
            free = dev["longest_free_us"]
            if web:
                notes.append("the buffer was empty %d us after a first abort at the latest, with web traffic: recorded" % free)
            elif free > FREE_US and free == dev["longest_free_us_before"]:
                voids.append("the longest time to an empty buffer, %d us, is from before the case: boot the board first" % free)
            elif free > FREE_US:
                fails.append("the buffer was empty %d us after a first abort (want at most %d)" % (free, FREE_US))
            else:
                notes.append("the buffer was empty %d us after a first abort at the latest" % free)
    if fails:
        return "FAIL", fails + voids
    return ("VOID", voids) if voids else ("PASS", ["%d held cycles, %s" % (an["events"], c)] + notes)


def arm(frames, errs, due, before, after):
    """One short arm's figures, over its whole record. before, after: device() at the start and the end of its live time."""
    v = [(t, h) for t, a, h in frames if a == VCM]
    got = [t for (t, h), (_t, k) in zip(v, v[1:]) if h == k]        # each VCM frame's equal before it: an answer
    live = [f for f in frames if got and got[0] <= f[0] <= got[-1] + NEAR_S]
    d = delta(before, after) or {}
    return {"answers": len(got), "missing": answers(live)["missing"], "wrong": wrong(frames, due), "mixed": mixed(frames), "errors": len(errs),
            "won": sum(1 for i, f in enumerate(frames) if f[1] in PAGES and won_here(frames, i, "arms")),
            "in_arbitration": d.get("in_arbitration"), "latched": (after or {}).get("abort_latched"), "reason": (after or {}).get("abort_reason")}


def judge_arms(rows):
    """(verdict, [why]) of the short arms: arm()'s, each with its "void" (the witness's word) or None."""
    fails, voids = [], []
    for key, what in (("wrong", "0x051 that are not the expected answer"), ("mixed", "pages with another frame's data")):
        bad = [(n, x) for n, r in enumerate(rows) for x in r[key]]
        if bad:
            fails.append("%d %s, the first in arm %d: %s" % (len(bad), what, bad[0][0], " ".join(str(x) for x in bad[0][1][1:])))
    errors = [n for n, r in enumerate(rows) if r["errors"]]
    if errors:
        fails.append("%d bus-error frames, in arms %s" % (sum(r["errors"] for r in rows), errors))
    good = [r for r in rows if not r["void"] and r["answers"] >= ARM_ANSWERS and (r["in_arbitration"] or 0) > 0]
    if len(good) < ARMS:
        voids.append("%d of %d arms count (want %d): %d with no word of the witness, %d with under %d answers, %d with no abort in the "
                     "arbitration field" % (len(good), len(rows), ARMS, sum(bool(r["void"]) for r in rows),
                                            sum(r["answers"] < ARM_ANSWERS for r in rows), ARM_ANSWERS, sum(not r["in_arbitration"] for r in rows)))
    n = [sum(r[k] or 0 for r in rows) for k in ("answers", "in_arbitration", "missing")] + [sum(bool(r["latched"]) for r in rows)]
    if fails:
        return "FAIL", fails + voids
    return ("VOID", voids) if voids else ("PASS", ["%d arms, %d answers, %d aborts in the arbitration field; recorded: %d answers missing, %d "
                                                   "arms latched" % (len(rows), *n)])


# ------------------------------------------------------------------ the device's page

def class_sum(page, key):
    cls = ((page.get("sched") or {}).get("cls") or {})
    v = [c.get(key) for c in cls.values() if isinstance(c, dict)]
    return sum(v) if v and all(isinstance(x, int) for x in v) else None


def device(page):
    if page is None:
        return None
    out = {k: page.get(k) for k in ("mode", "inhibit_live", "abort_latched", "abort_reason")}
    for k in ("skipped", "aborts", "abort_cmds", "abort_bound_hit"):
        out[k] = (page.get("sched") or {}).get(k)
    for k in ("aborted", "requeued", "dropped"):
        out[k] = class_sum(page, k)
    for k, name in T23.items():
        out[k] = None if name is None else (page.get("twai_port") or {}).get(name)
    return out


# ------------------------------------------------------------------ a run

def witness():
    """The Kvaser, normal mode, read in a child process: the bus is nearly full in a held cycle, about
    2900 frames in 1 s, over what a thread witness may be given (first run, 2026-12-30). It keeps each
    frame that is judged: 0x051, the filler and the pages."""
    import kvaser_bus as KB
    import skip_method_bench as SM
    import witness_clock as WC
    keep = {VCM, FILLER} | set(PAGES)

    class Witness(SM.Witness):
        def take(self, m):
            rx = WC.receipt(m)
            with self.lock:
                if m.is_error_frame:
                    if KB.bus_error(self.bus, m):
                        self.errors.append(WC.raw_stamp(m))
                        self.error_rx.append(rx)
                elif m.arbitration_id in keep:
                    self.frame_rx.append(rx)
                    self.frames.append((self.seq, WC.raw_stamp(m), m.arbitration_id, bytes(m.data).hex()))
                self.seq += 1

    return Witness(KB.kvaser_bus(channel=0, bitrate=500000))


def timed_page(LF):
    """device() of one page read, with the read's own time, start and end, by the PC's clock: the tool's reads are web
    traffic too, and a late look of the device can then be held against them (2026-12-31)."""
    t = time.time()
    d = device(LF.page())
    return dict(d, read=[round(t, 4), round(time.time(), 4)]) if d is not None else None


def one_case(case, stim, seconds, path, web=False, live_s=LIVE_S):
    import kvaser_bus as KB
    import lowid_flood_skip_bench as LF
    import proc_witness as PW
    import witness_clock as WC
    import x2_jam_cases as XJ
    sched, span = batches(stim, case)
    rec = {"case": case, "seconds": seconds, "web": web, "pages": []}
    wit = witness()
    wit.start()
    snd = None
    bus = None
    t0 = t1 = time.time()
    try:
        bus = KB.pcan_bus(bitrate=500000)
        time.sleep(1.0)
        snd = Sender(bus, sched, span)
        snd.start()
        time.sleep(2.0)
        LF.dev_post("/gen_inhibit_set?mode=3")
        end = time.time() + live_s
        while time.time() < end and not (LF.page() or {}).get("inhibit_live"):
            time.sleep(0.2)
        time.sleep(1.0)
        t0 = time.time()
        rec["pages"].append(timed_page(LF))
        while web and time.time() < t0 + seconds:
            time.sleep(1.0)
            rec["pages"].append(timed_page(LF))
        if not web:
            time.sleep(seconds)
            rec["pages"].append(timed_page(LF))
        t1 = time.time()
    finally:
        try:
            LF.dev_post("/gen_inhibit_set?mode=0")
        except Exception as e:      # noqa: BLE001  recorded; the page read after it says the mode
            rec["mode0"] = "%s: %s" % (type(e).__name__, e)
        time.sleep(0.5)
        if snd is not None:
            rec["sender"] = snd.close()
        if bus is not None:
            bus.shutdown()
        time.sleep(0.5)
        why = PW.void_reason(wit)               # while it still must run
        wit.stop_flag.set()
        wit.join(timeout=10.0)
        why = why or PW.void_reason(wit, running=False)
        rec["after"] = device(LF.page())
    rec["window"] = [t0, t1]
    rows, errs, clock = wit.clocked(0, 0)
    wit.bus.shutdown()
    frames = [(t, a, h) for _seq, t, a, h in rows]      # in the order read
    if not WC.judgeable(clock):
        why = why or WC.clock_void_reason(clock)
    if why:
        rec["witness_void"] = why
    rec["witness_proc"] = wit.proc_info
    rec["witness_clock"] = clock
    rec["witness_file"] = os.path.basename(path)
    XJ.save_witness(path, frames, errs, clock)
    return rec, frames, errs


def web_traffic(rec):
    """The run had web traffic: --web, or a page read that is neither at the start of the case nor at its end. A read with no time
    is from before 2026-12-31, when the page was read once a second."""
    t0, t1 = rec["window"]
    return bool(rec.get("web")) or any("read" not in p or t0 + 1.0 < p["read"][0] < t1 - 2.5 for p in [p for p in rec["pages"] if p][1:-1])


def finish(rec, frames, errs, due):
    """Judge one case's record, in place."""
    seen = [p for p in rec["pages"] if p]
    an = analyse(rec["case"], [tuple(f) for f in frames], errs, *rec["window"], due)
    dev = delta(seen[0], seen[-1]) if len(seen) > 1 else None
    live = bool(seen) and all(p["inhibit_live"] and not p["abort_latched"] for p in seen)
    v, why = judge(rec["case"], an, dev, live, (rec.get("sender") or {}).get("fail", 0), web_traffic(rec))
    if rec.get("witness_void"):
        v, why = "VOID", ["the witness: " + rec["witness_void"]]
    rec.update(analysis=an, device=dev, live=live, verdict=v, why=why)
    print("%s: %s: %s" % (rec["case"], v, "; ".join(why)))
    print("  wire: %s" % json.dumps({k: an[k] for k in (
        "events", "classes", "leaked", "pages", "twice", "most_copies", "unearned", "errors", "wrong", "mixed", "answers",
        "answer_after_ms_when_page_after", "tail_before_answer_most")}))
    print("  device: %s; live %s; sender %s" % (json.dumps(dev), live, json.dumps(rec.get("sender"))))
    return v


def finish_arms(rec, got, due):
    """Judge the short arms' record, in place. got: [(frames, errs)], an arm each."""
    rows = []
    for r, (frames, errs) in zip(rec["arms"], got):
        seen = [p for p in r["pages"] if p]
        row = arm([tuple(f) for f in frames], errs, due, seen[0] if len(seen) > 1 else None, seen[-1] if seen else None)
        rows.append(dict(row, void=r.get("witness_void")))
    v, why = judge_arms(rows)
    rec.update(rows=rows, verdict=v, why=why)
    for n, r in enumerate(rows):
        print("  arm %2d: %s" % (n, json.dumps(dict(r, wrong=r["wrong"][:3]))))
    print("arms: %s: %s" % (v, "; ".join(why)))
    return v


def only_left_out(rec):
    """The run is VOID, and for nothing but the VCM frames that the sender left out."""
    return rec["verdict"] == "VOID" and len(rec["why"]) == 1 and bool((rec.get("analysis") or {}).get("answers", {}).get("left_out"))


def repeated(once):
    """The runs of one case: once(n) makes and judges run n; again while only_left_out(), RUNS at most."""
    recs = []
    while not recs or (len(recs) < RUNS and only_left_out(recs[-1])):
        recs.append(once(len(recs)))
    return recs


def verdicts_of(cases):
    """Each run's verdict, without the runs that were made again for the sender's sake."""
    return [c["verdict"] for i, c in enumerate(cases) if not (only_left_out(c) and any(d["case"] == c["case"] for d in cases[i + 1:]))]


def exit_of(verdicts):
    return 1 if "FAIL" in verdicts else 0 if verdicts and all(v == "PASS" for v in verdicts) else 2


def judge_saved(path):
    import gzip
    import lowid_flood_skip_bench as LF

    def saved(c):
        with gzip.open(os.path.join(os.path.dirname(os.path.abspath(path)), c["witness_file"]), "rt", encoding="ascii") as fh:
            w = json.load(fh)               # x2_jam_cases.save_witness's
        return w["frames"], w["errs"]
    with open(path, encoding="ascii") as fh:
        rec = json.load(fh)
    due = due_after(LF.build_stimulus())
    for c in rec["cases"]:
        if c["case"] == "arms":
            finish_arms(c, [saved(r) for r in c["arms"]], due)
        else:
            finish(c, *saved(c), due)
    return exit_of(verdicts_of(rec["cases"]))


def run(a):
    import gi_wifi as GW
    import lowid_flood_skip_bench as LF
    GW.core_pin().use_bench()
    try:
        GW.select(GW.from_env())
    except GW.Refused as e:
        print("REFUSED: the page is read over the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    p = LF.page()
    if not p or p.get("mode") != 0:
        print("REFUSED: the WiCAN must answer in mode 0; read mode %s" % (p or {}).get("mode"))
        return 2
    os.makedirs(a.out, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    path = os.path.join(a.out, "abort_arb_%s.json" % stamp)
    rec = {"when": stamp, "tool": "abort_arb_bench.py", "elf_sha256": (p.get("elf_sha256") or "").lower(), "cases": []}
    stim = LF.build_stimulus()
    due = due_after(stim)
    try:
        for case in a.cases:
            wf = os.path.join(a.out, "abort_arb_%s_%s%%s_witness.json.gz" % (stamp, case))
            if case == "arms":
                c, got = {"case": case, "arms": []}, []
                rec["cases"].append(c)
                for n in range(ARMS):
                    r, frames, errs = one_case(case, stim, ARM_S, wf % ("_%02d" % n), live_s=ARM_LIVE_S)
                    c["arms"].append(r)
                    got.append((frames, errs))
                finish_arms(c, got, due)
                continue

            def once(n, case=case, wf=wf):
                c, frames, errs = one_case(case, stim, a.seconds, wf % ("_run%d" % (n + 1) if n else ""), web=a.web)
                rec["cases"].append(c)
                finish(c, frames, errs, due)
                return c
            repeated(once)
    finally:
        with open(path, "x", encoding="ascii", errors="replace") as fh:
            json.dump(rec, fh, indent=1)
        print("wrote", path)
    return exit_of(verdicts_of(rec["cases"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--cases", default="loses,wins,arms")
    ap.add_argument("--seconds", type=float, default=200.0)
    ap.add_argument("--web", action="store_true", help="web traffic: the page is read once a second, and the time to an empty buffer is "
                    "only recorded")
    ap.add_argument("--judge", metavar="RECORD")
    a = ap.parse_args(argv)
    if a.judge:
        return judge_saved(a.judge)
    a.cases = [c for c in a.cases.split(",") if c]
    if not a.cases or any(c not in TAIL for c in a.cases):
        print("REFUSED: --cases is one or more of %s" % ", ".join(sorted(TAIL)))
        return 2
    if not a.out:
        print("REFUSED: no --out and no GI_RUNS_DIR")
        return 2
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
