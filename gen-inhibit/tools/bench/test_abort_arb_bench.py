#!/usr/bin/env python3
"""The stimulus and the judge of abort_arb_bench.py (spec 12.4 "an abort in the arbitration field, on
the hardware"), with no bench. Gen-inhibit tester, 2026-12-30.

    python3.13 -B test_abort_arb_bench.py             the checks
    python3.13 -B test_abort_arb_bench.py --mutants   and each broken form of the tool must fail them

The wire is made by a small model: one bus, arbitration by ID, the adapter's queue in order, and a
device that answers each VCM 0x051 and hands a page to its controller after an answer. The device is
the correct one, or has one fault. The stimulus is made up here: no capture is read.
"""
import concurrent.futures
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("ABORT_ARB_DIR") or HERE)
sys.path.append(HERE)
import abort_arb_bench as AB            # noqa: E402

CHECKS = []


def check(name, ok, detail=""):
    CHECKS.append((name, bool(ok)))
    print("%-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else ": %s" % (detail,)))


def slice_(n=1200, first=3, jitter=True):
    """A slice like the real one: n 0x051 with uneven times and a running counter, and other frames."""
    out = []
    for i in range(n):
        t = i * 0.01 + (0.004 * ((i * 7) % 3) if jitter else 0)
        out.append((t, 0x051, bytes([8, 0, 0x80, 0xFF, 0x7F, (first + i) & 15])))
        for a in (0x054, 0x639, 0x471):
            out.append((i * 0.01 + 0.0031, a, bytes([a & 0xFF] * 7 + [i & 0xFF])))
        if i % 5 == 0:
            out.append((i * 0.01 + 0.0072, 0x440, bytes(8)))
            out.append((i * 0.01 + 0.0015, 0x592, bytes(8)))        # in the quiet time, if i is odd
    return sorted(out, key=lambda f: f[0])


def wire(case, seconds=60.0, abort=True, resend=True, latency=60.0, gap_every=0, skip_every=0, extra_every=0, copies=1,
         drop_page=False, page_every=0.09, leave_out=0, rewin=0):
    """(frames as the witness has them, the device's counts). Times in us inside. rewin: so many times the device sends the
    copy of a page that won not in the free cycle but in the next held one, where it wins once more."""
    sched, span = AB.batches(slice_(), case)
    q, ev, base, n_sent = [], 0, 0.0, 0
    while base < seconds:
        for t, batch in sched:
            for k, (a, d, i, role) in enumerate(batch):
                n_sent += a == 0x051
                if leave_out and a == 0x051 and n_sent % leave_out == 0:
                    continue            # the sender leaves this VCM frame out
                late = 60.0 if gap_every and len(batch) > 1 and ev % gap_every == 0 and k == len(batch) - 7 else 0.0
                q.append(((base + t) * 1e6, a, AB.filler(ev, i, role) if d is None else d, late))
            ev += len(batch) > 1
        base += span
    out, dev = [], {"in_arbitration": 0, "skipped": 0, "aborted": 0}
    t, head, head_t = 0.0, 0, 0.0
    buf = None                  # [id, data, ready]: what the controller holds
    answer = None               # an answer that waits for the buffer: (data, ready)
    pages, n_page, due, armed, n_vcm = [], 0, 0.0, None, 0
    sent_again, rewon, not_now = set(), {}, 0
    while head < len(q) and t < seconds * 1e6:
        ready, a, d, late = q[head]
        ready = max(ready, head_t + late) if late else ready
        mine = buf is not None and buf[2] <= t
        theirs = ready <= t
        if not mine and not theirs:
            t = min(ready, buf[2] if buf else ready)
            continue
        if armed is not None and mine and buf[0] != 0x051 and armed <= t:
            dev["in_arbitration"] += 1          # the abort lands as this arbitration starts
            won = not theirs or buf[0] < a
            armed = None
            page = buf[:2]
            n = 1 if page[1] in sent_again else copies
            sent_again.add(page[1])
            if won:
                end = t + AB.air_us(*page)
                out.append((end / 1e6, page[0], page[1].hex()))
                t = end
                again = [page] * n if resend else []
                if rewon.setdefault(page[1], 0) < rewin:
                    rewon[page[1]] += 1
                    not_now = 1
            else:
                again = [page] * n
            dev["aborted"] += 1
            if not drop_page:
                pages = again + pages
            buf = [0x051, answer[0], t + 30.0]
            answer = None
            continue
        if mine and (not theirs or buf[0] < a):
            t += AB.air_us(buf[0], buf[1])
            out.append((t / 1e6, buf[0], buf[1].hex()))
            was, buf = buf[0], None
            if answer is not None:
                buf, answer, armed = [0x051, answer[0], max(t + 5.0, answer[1])], None, None
            elif was == 0x051:
                if not pages and t >= due:
                    n_page += 1
                    pages.append([AB.PAGES[n_page % 5], n_page.to_bytes(8, "big")])
                    due = t + page_every * 1e6
                if pages and not_now:
                    not_now = 0
                elif pages:
                    p = pages.pop(0)
                    buf = [p[0], p[1], t + 20.0]
            continue
        t += AB.air_us(a, d)
        head, head_t = head + 1, t
        out.append((t / 1e6, a, d.hex()))
        if a == 0x051:
            n_vcm += 1
            if skip_every and n_vcm % skip_every == 0:
                dev["skipped"] += 1
                continue
            data = d[:5] + bytes([(d[5] + 1) & 15])
            if extra_every and n_vcm % extra_every == 0:
                out.append((t / 1e6 + 1e-5, 0x051, data.hex()))
            if buf is None:
                buf = [0x051, data, t + latency]
            else:
                answer = (data, t + latency)
                armed = t + latency if abort else None
    return out, dev


def counts(dev, **kw):
    out = {"skipped": dev["skipped"], "in_arbitration": dev["in_arbitration"], "ran_out": 0, "aborted": dev["aborted"],
           "requeued": dev["aborted"], "dropped": 0, "aborts": dev["aborted"], "abort_cmds": dev["aborted"], "abort_bound_hit": 0,
           "longest_free_us": 400, "longest_free_us_before": 120}
    out.update(kw)
    return out


WIRES = {}                  # each device's wire is made once
DUE = AB.due_after(slice_())


def verdict(case, dev_kw=None, live=True, fail=0, errs=(), no_dev=False, web=False, **kw):
    key = (case, tuple(errs), tuple(sorted(kw.items())))
    if key not in WIRES:
        fr, dev = wire(case, **kw)
        WIRES[key] = AB.analyse(case, fr, list(errs), 0.05, 59.9, DUE), dev
    an, dev = WIRES[key]
    v, why = AB.judge(case, an, None if no_dev else counts(dev, **(dev_kw or {})), live, fail, web)
    return v, "; ".join(why), an, dev


def stimulus():
    st = slice_()
    for case, n_tail in (("loses", 8), ("wins", 1)):
        sched, span = AB.batches(st, case)
        held = [(t, b) for t, b in sched if len(b) > 1]
        check("%s: a held batch at each second cycle, span 12 s" % case,
              len(held) == 600 and span == 12.0 and all(abs(t - 0.02 * i) < 1e-9 for i, (t, _b) in enumerate(held)), (len(held), span))
        shape = all(b[0][0] == 0x051 and [f[0] for f in b].count(0x051) == 2 and b[-1 - n_tail][0] == 0x051
                    and all(f[0] == AB.FILLER and f[3] == AB.ROLE_TAIL for f in b[-n_tail:])
                    and b[-2 - n_tail][3] == AB.ROLE_FILL for _t, b in held)
        check("%s: VCM(k), the filler, VCM(k+1), then a tail of %d" % (case, n_tail), shape)
        long_ = [sum(AB.air_us(a, AB.filler(0x155, i, r) if d is None else d) for a, d, i, r in b[:-n_tail]) for _t, b in held]
        check("%s: VCM(k+1) ends 9.6 to 10.05 ms after the batch starts, the answer's 0.2 ms not counted" % case,
              9500 < min(long_) and max(long_) < 10050, (min(long_), max(long_)))
        loose = [t for t, b in sched if len(b) == 1]
        check("%s: nothing else is sent for 3 ms after VCM(k+1)" % case,
              loose and all(t % 0.02 >= 0.013 - 1e-9 for t in loose), loose[:3])
        vcm = sum(1 for _t, b in sched for f in b if f[0] == 0x051)
        rest = sum(1 for _t, b in sched for f in b if f[0] not in (0x051, AB.FILLER))
        check("%s: each frame of the slice once" % case, vcm == 1200 and rest == sum(1 for f in st if f[1] != 0x051), (vcm, rest))
        seq = [d[5] & 15 for _t, b in sched for a, d, _i, _r in b if a == 0x051]
        check("%s: the VCM's counter runs on, at the wrap too" % case, all((x + 1) & 15 == y for x, y in zip(seq, seq[1:] + seq[:1])))
    sched, _span = AB.batches(st, "arms")
    check("arms: every frame of the slice is in a held batch, with a tail of one", all(len(b) > 1 and b[-1][3] == AB.ROLE_TAIL and b[-2][0] == 0x051 for _t, b in sched)
          and sum(1 for _t, b in sched for f in b if f[0] != AB.FILLER) == len(st), len(sched))
    check("the slice's next payload is known for each, over the wrap", len(DUE) == 16 and all((bytes.fromhex(a)[5] + 1) & 15 == bytes.fromhex(b)[5] for a, b in DUE.items()), DUE)
    twist = slice_()
    k = next(i for i, f in enumerate(twist) if f[0] > 5.0 and f[1] == 0x051)
    twist[k] = (twist[k][0], 0x051, b"\x09" + twist[k][2][1:])
    try:
        AB.due_after(twist)
        check("refused: a payload with two that follow it", False)
    except ValueError:
        check("refused: a payload with two that follow it", True)
    for name, bad in (("a counter that does not run on at the wrap", slice_(1198)), ("an odd number of 0x051", slice_(1201))):
        try:
            AB.batches(bad, "loses")
            check("refused: " + name, False)
        except ValueError:
            check("refused: " + name, True)
    # 0x555 with 8 bytes of 0x55: no stuff bit before the CRC field, so 111 bits and what the CRC adds.
    # All zeros: a stuff bit after each 5 of the first 15 bits and of the 64 data bits, so 15 at the least.
    check("a frame's time on the wire", 222.0 <= AB.air_us(0x555, bytes([0x55] * 8)) <= 228.0
          and 252.0 <= AB.air_us(0x000, bytes(8)) <= 260.0,(AB.air_us(0x555, bytes([0x55] * 8)), AB.air_us(0, bytes(8))))


class FakeBus(object):
    def __init__(self, fail_at=None):
        self.got, self.fail_at = [], fail_at

    def send(self, m, timeout=None):
        if len(self.got) == self.fail_at:
            self.fail_at = None
            raise RuntimeError("full")
        self.got.append((m.arbitration_id, bytes(m.data)))


class FakePace(object):
    """canbench.replay's looped and pace, with no waiting: two passes."""
    looped = staticmethod(lambda frames, span: [f for _ in range(2) for f in frames])

    @staticmethod
    def pace(frames, send, **_kw):
        for _t, item in frames:
            send(item)
        return "paced"


def sender():
    sched, span = AB.batches(slice_(), "wins")
    b = FakeBus()
    s = AB.Sender(b, sched, span, pacer=FakePace)
    s.run()
    n = 2 * sum(len(x) for _t, x in sched)
    ev = [AB.role_of((0, a, d.hex())) for a, d in b.got if a == AB.FILLER]
    tails = [e[1] for e in ev if e[0] == "tail"]
    check("the sender numbers each held cycle, over the passes", len(b.got) == n == s.sent and tails == list(range(1200)) and s.fail == 0,
          (len(b.got), n, tails[:3]))
    s = AB.Sender(FakeBus(fail_at=10), sched, span, pacer=FakePace)
    s.run()
    check("a frame that the adapter refuses is counted", s.fail == 1 and s.sent == n - 1 and len(s.first_errors) == 1, (s.fail, s.sent))


def pairing():
    """answers() on made-up frames: (what, [(ms, counter)], missing, extra, left_out). Counter n: the VCM's frame n, or the
    answer to n - 1."""
    base = [(10 * k + d, k + (d > 0)) for k in range(3) for d in (0, 0.4)]          # 0, its answer 1, VCM 1, ...
    end = [(10 * k + d, k + (d > 0)) for k in range(6, 9) for d in (0, 0.4)]
    for what, mid, want in (
            ("every frame answered", [(30, 3), (30.4, 4), (40, 4), (40.4, 5), (50, 5), (50.4, 6)], (0, 0, 0)),
            ("one answer lost", [(30, 3), (40, 4), (40.4, 5), (50, 5), (50.4, 6)], (1, 0, 0)),
            ("two answers lost, one after the other", [(30, 3), (40, 4), (50, 5), (50.4, 6)], (2, 0, 0)),
            ("one VCM frame left out", [(30, 3), (30.4, 4), (50, 5), (50.4, 6)], (0, 0, 1)),
            ("two VCM frames left out, with an answered one between", [(40, 4), (40.4, 5)], (0, 0, 2)),
            ("a late answer, 4 ms, is still an answer", [(30, 3), (34, 4), (50, 5), (50.4, 6)], (0, 0, 1)),
            ("an answer twice", [(30, 3), (30.4, 4), (31, 4), (40, 4), (40.4, 5), (50, 5), (50.4, 6)], (0, 1, 0))):
        got = AB.answers([(t / 1e3, 0x051, "080080ff7f%02x" % n) for t, n in base + mid + end])
        check("pairs: %s" % what, (got["missing"], got["extra"], got["left_out"]) == want, got)


def copying():
    """unearned() on made-up frames: a held cycle in which the page wins, and what follows."""
    def held(t, ev, n_tail=1, page=True, answer=True):
        f = [(t, AB.FILLER, AB.filler(ev, 5, AB.ROLE_FILL).hex()), (t + 0.0002, 0x051, "aa")]
        f += [(t + 0.0003 + 0.0002 * i, AB.FILLER, AB.filler(ev, i, AB.ROLE_TAIL).hex()) for i in range(n_tail)]
        f += [(t + 0.0025, 0x7F1, "0102030405060708")] if page else []
        return f + ([(t + 0.0027, 0x051, "bb")] if answer else [])
    again = [(1.004, 0x7F1, "0102030405060708")]
    for what, case, fr, want in (
            ("won, then sent again", "wins", held(1.0, 1) + again, []),
            ("won with the tail behind it", "wins", held(1.0, 1, n_tail=0)[:2] + [held(1.0, 1)[3], held(1.0, 1)[2], held(1.0, 1)[4]] + again, []),
            ("won in two held cycles, then sent again", "wins", held(1.0, 1) + held(1.02, 2) + [(1.024,) + again[0][1:]], []),
            ("the second copy won nothing, and a third came", "wins", held(1.0, 1) + again + [(1.005,) + again[0][1:]], [3]),
            ("no answer behind it", "wins", held(1.0, 1, answer=False) + again + [(1.005, 0x300, "")], [2]),
            ("the VCM's frame before it is missing", "wins", [(0.9998,) + held(1.0, 1)[0][1:], held(1.0, 1)[0]] + held(1.0, 1)[3:] + again, [2]),
            ("not at the end of a held batch", "wins", held(1.0, 1)[1:] + again, [2]),
            ("alone in the free cycle, twice", "wins", held(1.0, 1, page=False) + again + [(1.005,) + again[0][1:]], [2]),
            ("loses: won in a gap of the tail", "loses", held(1.0, 1, n_tail=3) + again, []),
            ("loses: only after the whole tail", "loses", held(1.0, 1, n_tail=8) + again, [2])):
        got = AB.unearned(fr, case, 0.0, 9.0)
        check("copies: %s" % what, [x[2] for x in got] == want, got)
    fr = held(1.0, 1, page=False) + again + [(1.005,) + again[0][1:]]
    check("copies: a page from outside the window is not judged", AB.unearned(fr, "wins", 1.0045, 9.0) == [] == AB.unearned(fr, "wins", 0.0, 1.004))


def placing(fr, dev):
    """wrong() on a correct wire with one 0x051 of the device changed: whichever byte it is, it is found."""
    check("each 0x051 of a correct device is in its place", AB.wrong(fr, DUE) == [])
    v = [i for i, f in enumerate(fr) if f[1] == 0x051 and f[0] > 30.0]
    j = next(b for a, b, c in zip(v, v[1:], v[2:]) if fr[b][2] == fr[c][2])         # an answer: the VCM's next is its equal
    good = fr[j][2]
    late = (int(good[10:12], 16) - 1) & 15
    for name, h in [("byte %d" % n, good[:2 * n] + "%02x" % (int(good[2 * n:2 * n + 2], 16) ^ 0x10) + good[2 * n + 2:]) for n in range(6)] + [
            ("the counter one too high", good[:10] + "%02x" % ((late + 2) & 15)), ("the counter two too low", good[:10] + "%02x" % ((late - 1) & 15)),
            ("a byte too many", good + "00"), ("a byte too few", good[:10])]:
        got = fr[:j] + [(fr[j][0], 0x051, h)] + fr[j + 1:]
        w = AB.wrong(got, DUE)
        v_, why = AB.judge("wins", AB.analyse("wins", got, [], 0.05, 59.9, DUE), counts(dev), True, 0)
        check("an answer with %s is found, and fails" % name, w and w[0][1] == h and v_ == "FAIL" and any("not the expected answer" in x and h in x for x in why), (w[:2], why))
    w = AB.wrong(fr[:j] + [(fr[j][0], 0x051, fr[v[v.index(j) - 1]][2])] + fr[j + 1:], DUE)
    check("the VCM's own last bytes sent back are found", len(w) == 1 and "3. time" in w[0][2], w)
    w = AB.wrong(fr[:j + 1] + [(fr[j][0] + 0.0003, 0x051, good)] + fr[j + 1:], DUE)
    check("an answer given twice is found", len(w) == 1 and "3. time" in w[0][2], w)
    P = ["080080ff7f%02x" % n for n in range(16)]
    two = [(0.0, 0x051, P[3]), (0.0004, 0x051, P[4]), (0.030, 0x051, P[6]), (0.0304, 0x051, P[7])]
    check("two VCM frames left out one after the other are no wrong answer", AB.wrong(two, DUE) == [], AB.wrong(two, DUE))
    near = two[:2] + [(0.0048, 0x051, P[6])]
    check("the same step within 5 ms is the device's", len(AB.wrong(near, DUE)) == 1, AB.wrong(near, DUE))
    check("VCM frames that the sender left out are no wrong answers", AB.wrong(wire("wins", seconds=20.0, leave_out=101)[0], DUE) == [])


def short_arms():
    fr, dev = wire("arms", seconds=2.0)
    a, b = AB.delta, {"in_arbitration": 3, "abort_latched": False, "abort_reason": "none"}
    row = dict(AB.arm(fr, [], DUE, {"in_arbitration": 0}, b), void=None)
    check("arms: a short arm of a correct device", row["answers"] > 150 and not row["wrong"] and not row["mixed"] and row["missing"] == 0 and row["won"] > 5
          and row["in_arbitration"] == 3 and a(None, b) is None, dict(row))
    check("arms: a lost answer is counted", AB.arm(wire("arms", seconds=2.0, skip_every=50)[0], [], DUE, None, None)["missing"] >= 2)
    quiet = [f for f in fr if f[1] != 0x051 or f[0] > 1.0]
    check("arms: before the device is live nothing is wrong", AB.arm(quiet, [], DUE, None, None)["wrong"] == [])
    k = next(i for i, f in enumerate(fr) if f[1] == 0x051 and f[0] > 1.0)
    odd = fr[:k] + [(fr[k][0], 0x051, "080080ff7f7f")] + fr[k + 1:]
    p = next(i for i, f in enumerate(fr) if f[1] in AB.PAGES)
    page = fr[:p] + [(fr[p][0], fr[p][1], "080080ff7f")] + fr[p + 1:]
    J = lambda rows: AB.judge_arms(rows)                                        # noqa: E731
    all_ = [row] * 25
    check("arms: 25 good ones pass", J(all_)[0] == "PASS", J(all_))
    check("arms: 24 are VOID", J(all_[1:])[0] == "VOID", J(all_[1:]))
    for what, kw in (("the witness's word against it", {"void": "gone"}), ("49 answers", {"answers": 49}), ("no abort", {"in_arbitration": 0}), ("no T23 figure", {"in_arbitration": None})):
        check("arms: one with %s does not count: VOID" % what, J([dict(row, **kw)] + all_[1:])[0] == "VOID")
    check("arms: 50 answers count", J([dict(row, answers=50)] + all_[1:])[0] == "PASS")
    check("arms: lost answers and a latch are recorded", (lambda x: x[0] == "PASS" and "2 answers missing, 1 arms latched" in x[1][0])(J([dict(row, missing=2, latched=True)] + all_[1:])))
    for what, bad, errs in (("a wrong 0x051", odd, []), ("a page with a 0x051's data", page, []), ("a bus-error frame", fr, [1.0])):
        r_ = dict(AB.arm(bad, errs, DUE, {"in_arbitration": 0}, b), void=None)
        check("arms: %s in one arm fails" % what, J([r_] + all_[1:])[0] == "FAIL", J([r_] + all_[1:]))
        check("arms: %s outranks a VOID" % what, J([r_])[0] == "FAIL")
    rec = {"arms": [{"pages": [dict(b, in_arbitration=0), dict(b)]}] * 25}
    check("arms: the whole record is judged", AB.finish_arms(rec, [(fr, [])] * 25, DUE) == "PASS" and len(rec["rows"]) == 25)
    rec = {"arms": [{"pages": [None, dict(b)]}] * 25}
    check("arms: one reading of the page gives no abort count: VOID", AB.finish_arms(rec, [(fr, [])] * 25, DUE) == "VOID")


def traffic():
    page = lambda t: {"read": [t, t + 0.03]}                                    # noqa: E731
    w = {"window": [100.0, 300.1]}
    check("web traffic: a read at each end is none", not AB.web_traffic(dict(w, pages=[page(100.0), page(300.0)])))
    check("web traffic: two reads at the end are none", not AB.web_traffic(dict(w, pages=[page(100.0), page(299.0), page(300.0)])))
    check("web traffic: a read in between is", AB.web_traffic(dict(w, pages=[page(100.0), page(200.0), page(300.0)])))
    check("web traffic: reads with no time are", AB.web_traffic(dict(w, pages=[{"mode": 3}] * 3)))
    check("web traffic: --web is", AB.web_traffic(dict(w, web=True, pages=[page(100.0), page(300.0)])))


def repeats():
    out = lambda v, why, n=1, case="wins": {"case": case, "verdict": v, "why": why, "analysis": {"answers": {"left_out": n}}}       # noqa: E731
    void, good = out("VOID", ["2 VCM frames were left out by the sender"]), out("PASS", ["ok"], 0)
    for what, runs, want in (("a good run is made once", [good], 1), ("a run that the sender spoiled is made again", [void, good], 2),
                             ("three times at most", [void, void, void, good], 3),
                             ("not for a FAIL", [out("FAIL", ["8 answers skipped", "2 left out"]), good], 1),
                             ("not when something else is VOID too", [out("VOID", ["2 left out", "only 150 aborts"]), good], 1),
                             ("not for another VOID", [out("VOID", ["only 150 aborts"], 0), good], 1)):
        got = AB.repeated(lambda n, runs=runs: runs[n])
        check("repeats: %s" % what, got == runs[:want], len(got))
    lost = out("PASS", ["ok"], 0, "loses")
    check("repeats: the last run is the verdict", AB.verdicts_of([lost, void, good]) == ["PASS", "PASS"])
    check("repeats: the last run counts when it is VOID too", AB.verdicts_of([lost, void, void]) == ["PASS", "VOID"])
    check("repeats: another case's run does not stand for it", AB.verdicts_of([void, lost]) == ["VOID", "PASS"])
    check("repeats: a FAIL stays, whatever follows", AB.verdicts_of([out("FAIL", ["x"]), good]) == ["FAIL", "PASS"])


def reads():
    class LF(object):
        @staticmethod
        def page():
            time.sleep(0.02)
            return {"mode": 3, "inhibit_live": True, "sched": {"skipped": 0}}
    t = time.time()
    got = AB.timed_page(LF)
    check("a page read has its start and its end", got["mode"] == 3 and abs(got["read"][0] - t) < 0.015 and 0.015 < got["read"][1] - got["read"][0] < 1.0, got)
    LF.page = staticmethod(lambda: None)
    check("no page, no read", AB.timed_page(LF) is None)


def judging():
    pairing()
    reads()
    traffic()
    repeats()
    for case in ("loses", "wins"):
        v, why, an, dev = verdict(case)
        check("%s: the correct device passes, with 200 aborts and more" % case, v == "PASS" and dev["in_arbitration"] >= 200, (v, why, an, dev))
        key = "after" if case == "loses" else "won"
        check("%s: every abort is seen as its own class" % case, an["classes"][key] >= dev["in_arbitration"] - 2 and an["classes"]["broken"] == 0
              and an["leaked"] == 0, an)
        check("%s: skipped answers fail" % case, verdict(case, skip_every=501)[0] == "FAIL")
        check("%s: a second answer fails" % case, verdict(case, extra_every=501, dev_kw={"skipped": 0})[0] == "FAIL")
        check("%s: a skip on the page alone fails" % case, verdict(case, dev_kw={"skipped": 1})[0] == "FAIL")
        check("%s: a missing answer on the wire alone fails" % case, verdict(case, skip_every=501, dev_kw={"skipped": 0})[0] == "FAIL")
        v, why, an, _dev = verdict(case, leave_out=501)
        check("%s: VCM frames that the sender left out are VOID, and no lost answers" % case,
              v == "VOID" and an["answers"]["left_out"] >= 5 and an["answers"]["missing"] == 0 and "left out by the sender" in why, (v, why, an["answers"]))
        check("%s: ... and with an answer lost too it fails" % case, verdict(case, leave_out=501, skip_every=701)[0] == "FAIL")
        check("%s: a bus-error frame fails" % case, verdict(case, errs=[30.0])[0] == "FAIL")
        check("%s: not live throughout fails" % case, verdict(case, live=False)[0] == "FAIL")
        check("%s: a dropped page fails" % case, verdict(case, dev_kw={"dropped": 1})[0] == "FAIL")
        check("%s: 199 sure aborts are VOID" % case, verdict(case, dev_kw={"in_arbitration": 199})[0] == "VOID")
        check("%s: an image without T23's figures is VOID" % case, verdict(case, dev_kw={"in_arbitration": None})[0] == "VOID")
        check("%s: a stimulus frame that was not sent is VOID" % case, verdict(case, fail=1)[0] == "VOID")
        check("%s: no page of the device is VOID" % case, verdict(case, no_dev=True)[0] == "VOID")
        check("%s: more commands than aborts is no failure" % case, verdict(case, dev_kw={"abort_cmds": 900})[0] == "PASS")
        check("%s: the 1 ms bound passed, with as many waits that ran out, passes" % case,
              verdict(case, dev_kw={"abort_bound_hit": 2, "ran_out": 2})[0] == "PASS")
        check("%s: passed once more than that fails" % case, verdict(case, dev_kw={"abort_bound_hit": 3, "ran_out": 2})[0] == "FAIL")
    v, why, an, _dev = verdict("loses", abort=False, dev_kw={"in_arbitration": 500})
    check("loses: the can-fail (no abort) fails, as BLOCKED", v == "FAIL" and an["classes"]["blocked"] > 200 and "behind the whole tail" in why, (v, why, an["classes"]))
    v, why, an, _dev = verdict("wins", abort=False, dev_kw={"in_arbitration": 500})
    check("wins: the can-fail gives the order of a correct device, but no page twice, so it is not counted: VOID",
          v == "VOID" and an["twice"] == 0 and an["classes"]["won"] > 200, (v, why))
    v, why, _an, _dev = verdict("loses", copies=2)
    check("loses: a page sent twice fails", v == "FAIL" and "copies too many" in why, (v, why))
    v, _why, an, _dev = verdict("wins")
    check("wins: the page goes out twice, and that passes", v == "PASS" and an["twice"] > 200 and an["most_copies"] == 2, an)
    v, _why, an, _dev = verdict("wins", resend=False)
    check("wins: once only is no fault, but the bound is too poor: VOID", v == "VOID" and an["twice"] == 0 and an["classes"]["won"] > 200, an)
    check("wins: with enough aborts it passes", verdict("wins", resend=False, dev_kw={"in_arbitration": 900})[0] == "PASS")
    v, why, an, _dev = verdict("wins", copies=2)
    check("wins: a third copy, where the second won in no held cycle, fails", v == "FAIL" and an["most_copies"] > 2 and "copies too many" in why, (v, why))
    for n in (1, 2):
        v, why, an, _dev = verdict("wins", rewin=n)
        check("wins: %d copies pass, when each but the last won in a held cycle" % (n + 2), v == "PASS" and an["most_copies"] == n + 2 and not an["unearned"], (v, why))
    copying()
    check("a FAIL outranks a VOID", verdict("loses", live=False, fail=1)[0] == "FAIL")
    three = [(10.0 + 0.001 * i, 0x7F1, "0102030405060708") for i in range(3)]
    check("three copies are counted as three, and a page of the same bytes 0.1 s later is another one",
          [c[2] for c in AB.twice(three + [(10.2, 0x7F1, "0102030405060708")])] == [3])
    old = {"longest_free_us": 5000, "longest_free_us_before": 5000}
    for case in ("loses", "wins"):
        check("%s: a buffer empty after 1501 us fails" % case, verdict(case, dev_kw={"longest_free_us": 1501})[0] == "FAIL")
        check("%s: after 1500 us it passes" % case, verdict(case, dev_kw={"longest_free_us": 1500})[0] == "PASS")
        check("%s: a time over the limit from before the case is VOID" % case, verdict(case, dev_kw=old)[0] == "VOID")
        check("%s: one that rose in the case fails" % case, verdict(case, dev_kw=dict(old, longest_free_us=5001))[0] == "FAIL")
        v, why, _an, _dev = verdict(case, dev_kw=dict(old, longest_free_us=5001), web=True)
        check("%s: with web traffic it is recorded, not judged" % case, v == "PASS" and "5001 us" in why and "recorded" in why, (v, why))
        check("%s: no time on the page is VOID" % case, verdict(case, dev_kw={"longest_free_us": None})[0] == "VOID")
    v, why, an, _dev = verdict("wins", latency=300.0)
    check("wins: a worker later than the one tail frame gives no abort, so VOID", v == "VOID", (v, why, an["classes"]))
    v, _why, an, dev = verdict("loses", gap_every=3)
    check("loses: a gap in the tail lets pages win; they are taken off the count", an["classes"]["won"] > 0
          and v == ("PASS" if dev["in_arbitration"] - an["classes"]["won"] >= 200 else "VOID"), (v, an["classes"], dev))
    fr, dev = wire("wins")
    check("a correct device mixes no frame", AB.mixed(fr) == [])
    vcm = next(f[2] for f in fr if f[1] == 0x051)
    k = next(i for i, f in enumerate(fr) if f[1] in AB.PAGES and f[0] > 30.0)
    for name, bad in (("a page with a 0x051's data", (fr[k][0], fr[k][1], vcm)), ("a page of 6 bytes", (fr[k][0], fr[k][1], "0102030405ff"))):
        got = fr[:k] + [bad] + fr[k + 1:]
        v, why = AB.judge("wins", AB.analyse("wins", got, [], 0.05, 59.9, DUE), counts(dev), True, 0)
        check("%s fails, and is named" % name, v == "FAIL" and "another frame's data" in why[0] and bad[2] in why[0], (v, why))
    placing(fr, dev)
    short_arms()
    fr, _dev = wire("loses", seconds=5.0)
    cut = [f for i, f in enumerate(fr) if not (f[1] == AB.FILLER and i > len(fr) // 2 and AB.role_of(f)[0] == "fill")]
    check("frames that the witness lost make no false event", all(e["class"] != "blocked" for e in AB.events(cut, "loses")))
    check("exit: PASS, PASS is 0; a FAIL is 1; a VOID is 2; none is 2",
          [AB.exit_of(v) for v in (["PASS", "PASS"], ["VOID", "FAIL"], ["PASS", "VOID"], [])] == [0, 1, 2, 2])


def the_page():
    p = {"mode": 3, "inhibit_live": True, "abort_latched": False, "abort_reason": "none",
         "sched": {"skipped": 4, "aborts": 7, "abort_cmds": 9, "abort_bound_hit": 1,
                   "cls": {"inhibit": {"aborted": 1, "requeued": 0, "dropped": 0}, "telemetry": {"aborted": 6, "requeued": 6, "dropped": 2}}}}
    d = AB.device(p)
    check("the device's figures from its page", (d["skipped"], d["aborts"], d["abort_cmds"], d["aborted"], d["requeued"], d["dropped"]) == (4, 7, 9, 7, 6, 2)
          and d["in_arbitration"] is None, d)
    q = dict(d, skipped=5, abort_cmds=12, aborts=8)
    x = AB.delta(d, q)
    check("their differences over a case", (x["skipped"], x["commands_after_a_first"], x["in_arbitration"]) == (1, 2, None), x)
    a = AB.device(dict(p, twai_port={"aborts_in_arbitration": 10, "waits_ran_out": 1, "free_max_us": 90}))
    b = AB.device(dict(p, twai_port={"aborts_in_arbitration": 260, "waits_ran_out": 3, "free_max_us": 130}))
    x = AB.delta(a, b)
    check("T23's figures by their names on the page", (x["in_arbitration"], x["ran_out"], x["longest_free_us"], x["longest_free_us_before"])
          == (250, 2, 130, 90), x)
    check("no reading, no figures", AB.device(None) is None and AB.delta(None, d) is None)


MUTANTS = [
    ("a page read has one time", "read=[round(t, 4), round(time.time(), 4)]", "read=[round(t, 4), round(t, 4)]"),
    ("a VCM frame that was left out is a lost answer", "    pairs = len(out) // 2\n", "    out = set()\n    pairs = 0\n"),
    ("two answers lost in a row are a frame left out", "and runs[i][0] - ends[i - 1] < NEAR_S\n", "\n"),
    ("a frame left out is not named", '    if a.get("left_out"):\n', "    if False:\n"),
    ("the tail of loses is one frame", 'TAIL = {"loses": 8,', 'TAIL = {"loses": 1,'),
    ("the slice goes on in the quiet time", "< CYCLE_S + quiet:", "< CYCLE_S:"),
    ("no filler", "n = int(left / fill_us)", "n = 4"),
    ("a jump of the counter is taken", "if (a[5] + 1) & 15 != b[5] & 15:", "if False:"),
    ("the event number stands still", "            self.event += 1\n", "            self.event += 0\n"),
    ("a refused frame is not counted", "                self.fail += 1\n", "                self.fail += 0\n"),
    ("missing answers are not seen", "sum(1 for r in bad if r[2] < 2)", "0"),
    ("a second answer is not seen", "sum(1 for r in bad if r[2] > 2)", "0"),
    ("blocked reads as won", '"blocked" if case == "loses" and tail_before_page >= n_tail else "won"', '"won"'),
    ("won reads as blocked", "tail_before_page >= n_tail", "tail_before_page >= 0"),
    ("a page before the answer is not looked for", "        if page is not None:\n", "        if False:\n"),
    ("a page twice is not seen", "if g and t - frames[g[-1]][0] <= TWICE_S:", "if False:"),
    ("the same page much later is a copy", "TWICE_S = 0.030", "TWICE_S = 0.300"),
    ("blocked does not fail", '    if c["blocked"]:\n', "    if False:\n"),
    ("bus errors do not fail", '    if an["errors"]:\n', "    if False:\n"),
    ("a wrong 0x051 does not fail", '    if an["wrong"]:\n', "    if False:\n"),
    ("a payload that is not the slice's is not found", '            out.append([round(t, 5), h, "not a payload of the slice"])\n', ""),
    ("a wrong counter is not found", '            out.append([round(t, 5), h, "after %s" % last[1]])\n', ""),
    ("a wrong counter is called the sender's", "and t - last[0] < NEAR_S:\n            out", "and False:\n            out"),
    ("a frame that the sender left out is a wrong answer", "due[last[1]]) and t - last[0] < NEAR_S:", "due[last[1]]):"),
    ("the same bytes three times are not found", "        if n > 2:\n", "        if False:\n"),
    ("a payload with two next ones is taken", "        if due.setdefault(a, b) != b:\n", "        if False:\n"),
    ("copies too many do not fail", '    if an["unearned"]:\n', "    if False:\n"),
    ("the answer behind the page is not looked for", "frames[j][1] == frames[k][1] == VCM", "frames[j][1] == VCM"),
    ("the VCM's frame before the page is not looked for", "frames[j][1] == frames[k][1] == VCM", "frames[k][1] == VCM"),
    ("the held batch is not looked for", "== VCM and held\n", "== VCM\n"),
    ("a page after the whole tail has won", "and not (case == \"loses\" and i - 1 - j >= TAIL[case])", ""),
    ("only the second copy is judged", "enumerate(g[:-1]) if", "enumerate(g[:-1][:1]) if"),
    ("pages from outside the window are judged", "if t0 <= frames[g[0]][0] < t1", "if True"),
    ("arms: the slice goes on behind the page", 'if case == "arms" else QUIET_S', 'if False else QUIET_S'),
    ("arms: wrong frames do not fail", "        if bad:\n            fails", "        if False:\n            fails"),
    ("arms: bus errors do not fail", "    if errors:\n", "    if False:\n"),
    ("arms: too few pass", "    if len(good) < ARMS:\n", "    if False:\n"),
    ("arms: the witness's word is not heard", 'if not r["void"] and r["answers"]', 'if r["answers"]'),
    ("arms: an arm with no answers counts", 'r["answers"] >= ARM_ANSWERS and', "True and"),
    ("arms: an arm with no abort counts", 'and (r["in_arbitration"] or 0) > 0]', "]"),
    ("arms: a VOID outranks a FAIL", '    if fails:\n        return "FAIL", fails + voids\n    return ("VOID", voids) if voids else ("PASS", ["%d arms',
     '    if fails and not voids:\n        return "FAIL", fails + voids\n    return ("VOID", voids) if voids else ("PASS", ["%d arms'),
    ("web traffic is not seen", "t0 + 1.0 < p", "False and t0 + 1.0 < p"),
    ("--web is not heard", 'bool(rec.get("web")) or', "False or"),
    ("the read at the end is web traffic", "< t1 - 2.5 for", "< t1 + 9 for"),
    ("the time is judged with web traffic too", "            if web:\n", "            if False:\n"),
    ("a mixed frame does not fail", '    if an["mixed"]:\n', "    if False:\n"),
    ("a page with a 0x051's data is not found", "(h in seen or len(h) != 16)", "len(h) not in (12, 16)"),
    ("a page's length is not read", "(h in seen or len(h) != 16)", "h in seen"),
    ("not live does not fail", "    if not live:\n", "    if False:\n"),
    ("a lost stimulus frame is no matter", "    if sender_fail:\n", "    if False:\n"),
    ("a skip on the page does not fail", '        elif dev["skipped"]:\n', "        elif False:\n"),
    ("a dropped page does not fail", '        if dev["dropped"]:\n', "        if False:\n"),
    ("loses: the won pages stay in the count", 'sure = n - c["won"] if', "sure = n if"),
    ("wins: a page after the answer stays in the count", 'n - c["after"]))', "n))"),
    ("wins: a page twice does not count", 'max(an["again"], n - c["after"])', 'n - c["after"]'),
    ("the count is not judged", "            if sure < WANT:\n", "            if False:\n"),
    ("the time to an empty buffer is not judged", "            elif free > FREE_US:\n", "            elif False:\n"),
    ("1500 us is too long", "            elif free > FREE_US:\n", "            elif free >= FREE_US:\n"),
    ("the limit is still 1 ms", "FREE_US = 1500", "FREE_US = 1000"),
    ("a time from before the case fails it", 'elif free > FREE_US and free == dev["longest_free_us_before"]:', "elif False:"),
    ("a time that rose is taken as one from before", 'free == dev["longest_free_us_before"]:', 'dev["longest_free_us_before"]:'),
    ("a spoiled run is not made again", "len(recs) < RUNS and only_left_out(recs[-1])", "False"),
    ("a spoiled run is made again for ever", "len(recs) < RUNS and", "len(recs) < 4 and"),
    ("a run with another fault is made again too", 'and len(rec["why"]) == 1 and', "and"),
    ("a run is made again whatever is wrong", 'return rec["verdict"] == "VOID" and', "return"),
    ("a spoiled run stays in the verdict", 'if not (only_left_out(c) and', "if not (False and"),
    ("another case stands for a spoiled run", 'any(d["case"] == c["case"] for d in cases[i + 1:])', "any(cases[i + 1:])"),
    ("T23's count by another name", '"aborts_in_arbitration"', '"in_arbitration"'),
    ("T23's waits by another name", '"waits_ran_out"', '"ran_out"'),
    ("T23's time by another name", '"free_max_us"', '"free_us"'),
    ("the bound is not judged", "        if over > 0:\n", "        if False:\n"),
    ("the waits that ran out are not taken off", '- (dev["ran_out"] or 0)', "- 0"),
    ("a VOID outranks a FAIL", '    if fails:\n        return "FAIL", fails + voids\n    return ("VOID", voids) if voids else ("PASS", ["%d held',
     '    if fails and not voids:\n        return "FAIL", fails + voids\n    return ("VOID", voids) if voids else ("PASS", ["%d held'),
    ("a VOID exits 0", 'all(v == "PASS" for v in verdicts)', 'all(v != "FAIL" for v in verdicts)'),
    ("the classes' counts are not summed", "return sum(v) if v and", "return v[0] if v and"),
]


def mutants():
    import shutil
    import tempfile
    src = open(os.path.join(HERE, "abort_arb_bench.py"), encoding="utf-8").read()
    base = os.path.join(HERE, "..", "..", "..", "scratch", "gen-inhibit-tests")
    os.makedirs(base, exist_ok=True)

    def one(m):
        name, old, new = m
        if src.count(old) != 1:
            return "ERROR    %s: its text is there %d times" % (name, src.count(old))
        d = tempfile.mkdtemp(prefix="abort_arb_", dir=base)
        try:
            with open(os.path.join(d, "abort_arb_bench.py"), "w", encoding="utf-8") as fh:
                fh.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=dict(os.environ, ABORT_ARB_DIR=d),
                               capture_output=True, text=True)
            hit = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            return "%-8s %s: %s" % ("KILLED" if hit else "SURVIVED" if r.returncode == 0 else "ERROR", name, hit[0][:150] if hit else r.stderr[-200:])
        finally:
            shutil.rmtree(d)
    bad = 0
    with concurrent.futures.ThreadPoolExecutor(6) as pool:
        for line in pool.map(one, MUTANTS):
            print(line, flush=True)
            bad += not line.startswith("KILLED")
    print("%d of %d broken forms fail a check" % (len(MUTANTS) - bad, len(MUTANTS)))
    return bad


def main():
    stimulus()
    sender()
    judging()
    the_page()
    bad = [n for n, ok in CHECKS if not ok]
    print("%d checks, %d failed" % (len(CHECKS), len(bad)))
    if bad:
        return 1
    return 1 if "--mutants" in sys.argv and mutants() else 0


if __name__ == "__main__":
    sys.exit(main())
