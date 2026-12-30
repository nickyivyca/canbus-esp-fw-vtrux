"""Harness test for errtime_events.py (trip 6's W measurement, 2026-12-10). Made-up /gi_errtime
answers in the published row layout; every value chosen so a wrong grouping, a wrong pass mapping
or a wrong first-frame window shows; from 2026-12-11 also spec 7's events and trip 6 (ev_answer: W
from the event's first interrupt, inclusive; recorded at the first interrupt's pass; the 10 s window
inclusive on the recorded times). Each check runs on its own: an exception in one is that check
failing, so a broken tool fails checks rather than crashing the test.

    python3.13 -B test_errtime_events.py              the checks
    python3.13 -B test_errtime_events.py --mutants    copies of the tool with one rule broken; each
                                                      must fail a check
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
TARGET = os.environ.get("EE_TARGET") or os.path.join(HERE, "errtime_events.py")
_spec = importlib.util.spec_from_file_location("errtime_events_t", TARGET)
E = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(E)
import gi_paths  # noqa: E402


def isr(t, seq, typ=0, d=1, seg=8):
    return [t, seq, 0, typ, d, seg, 0, 8, 0, 1]


def answer():
    """Bursts at the default 5,000 us:
      A seqs 1-2 (t 1,000 and 1,040), both before start 1's first frame (start at seq 0, first
        frame at seq 2);
      B seqs 3-5 (1,000,000 + 0/90/300), seqs 3-4 taken by pass 1 and seq 5 by pass 2;
      C seq 6 (2,000,500);
      D seq 7 (2,009,000; 8,500 after C, so its own burst at 5,000 and C's at 10,000); seq 7 is
        start 2's seq_start, so NOT before its first frame;
      E seqs 8-10 (3,000,000 + 0/3,000/6,000): each 3,000 from the one before, 6,000 from the
        first, so one burst only if bursts split on the gap from the previous interrupt; seq 8 is
        start 2's first-frame seq, so before it, seqs 9-10 after;
      F seq 11 (4,000,000), taken by no pass.
    The rows are given out of order."""
    return {"probe": "gi_errtime", "now_us": 5000000, "isr_total": 11, "isr_overwritten": 0,
            "driver_bus_error": 11,
            "isr": [isr(2009000, 7), isr(1000000, 3), isr(1000090, 4), isr(1000300, 5, typ=2, d=0),
                    isr(3003000, 9), isr(4000000, 11), isr(3000000, 8), isr(3006000, 10),
                    isr(2000500, 6), isr(1000, 1), isr(1040, 2)],
            "starts": [[500, 0, 1500, 2, 0], [2500000, 7, 3001000, 8, 0]],
            "reads": [[1100, 2, 2], [1000150, 4, 4], [1000400, 5, 5], [2000600, 6, 6], [2009100, 7, 7],
                      [3010000, 10, 10]]}


# start 2's 200 counted interrupts (spec 7's 200, user 2026-12-13, Q95; ten until 2026-12-16)
SEG2_T = [20001000 + k * 50000 for k in range(199)] + [30001500]
N2 = len(SEG2_T)


def ev_answer():
    """For spec 7's events (W 1,000 us in the checks).
    Start 1 (seq 0, first frame at seq 2): seqs 1-2 (t 900, 1,000) before its first frame, so not
      recorded (counted, seq 1 would start an event that took seq 3); seq 3 (1,500) starts event A;
      seq 4 (2,100) and seq 5 (2,500, exactly W after A's start) are in A; seq 6 (3,000) is 1,500
      after A's start but 500 after seq 5, so event B only if W runs from the event's first
      interrupt; seq 7 (4,001, 1,001 after B) is event C. Pass 2,000 takes seq 3, pass 2,600 seqs
      4-5, pass 3,100 seq 6, pass 4,100 seq 7: A is recorded at 2,000, not at its interrupt (1,500)
      nor at its last interrupt's pass (2,600).
    Start 2 (seq 7, first frame at seq 8): seq 8 (20,000,400) before the first frame; seqs 9-208,
      one event each (50,000 apart, then the 200th), the interrupts 10,000,500 us apart first to
      200th (over 10 s) and each recorded 100,000 later except the 200th 99,500 later, so the
      recorded span is exactly 10 s: trip 6 trips at the 200th's pass, 30,101,000, on the recorded
      times only; seq 209 (40,000,000) taken by no pass."""
    isr_ = [isr(900, 1), isr(1000, 2), isr(1500, 3), isr(2100, 4), isr(2500, 5), isr(3000, 6), isr(4001, 7),
            isr(20000400, 8)] + [isr(t, 9 + k) for k, t in enumerate(SEG2_T)] + [isr(40000000, 9 + N2)]
    reads = [[1100, 2, 2], [2000, 3, 3], [2600, 5, 5], [3100, 6, 6], [4100, 7, 7]] + \
        [[t + 100000, k + 1, 9 + k] for k, t in enumerate(SEG2_T[:-1])] + [[30101000, N2, 8 + N2]]
    return {"probe": "gi_errtime", "now_us": 50000000, "isr_total": 9 + N2, "isr_overwritten": 0, "reads_overwritten": 0,
            "isr": isr_[::-1], "starts": [[100, 0, 1000, 2, 0], [20000000, 7, 20000500, 8, 0]], "reads": reads}


def st_read(n):
    """Reads of one boot for `starts`. Starts at 1, 2, 3, 4, 5 and 6 s. The pair of the error frame at
    an arm, seqs 1-2, comes 700 and 735 us after the start at 2 s; seq 3 exactly at the start at 5 s;
    seq 4 1,200 us after the start at 6 s. Read 1 is taken at 2.0008 s, before that start's first
    frame. Read 2 has the rest. Read 3 is read 2 with a ring that kept only the last two starts, so
    those at 3 and 4 s are lost, and seq 3 is moved to 4.5 s, inside the hole."""
    pair = [[2000700, 1, 248, "other", 1, 24, 0, 1, 44, 128], [2000735, 2, 241, "other", 1, 17, 0, 9, 44, 128]]
    if n == 1:
        return {"probe": "gi_errtime", "now_us": 2000800, "starts_total": 2, "isr_overwritten": 0, "isr": pair,
                "starts": [[1000000, 0, 1000300, 0, 0], [2000000, 0, None, None, 0]], "reads": []}
    st = [[1000000, 0, 1000300, 0, 0], [2000000, 0, 2000900, 2, 0], [3000000, 2, 3000100, 2, 0],
          [4000000, 2, 4000100, 2, 0], [5000000, 2, 5000400, 3, 0], [6000000, 3, None, None, 0]]
    third = isr(5000000, 3) if n == 2 else isr(4500000, 3)
    return {"probe": "gi_errtime", "now_us": 6500000, "starts_total": 6, "isr_overwritten": 0,
            "isr": pair + [third, isr(6001200, 4)], "starts": st if n == 2 else st[-2:], "reads": []}


def evs_at(t_recs):
    return [{"first_us": t, "first_seq": k, "n": 1, "spread_us": 0, "t_rec_us": t} for k, t in enumerate(t_recs)]


def run_checks(checks):
    fails = 0
    for label, fn in checks:
        try:
            ok = bool(fn())
        except Exception as e:      # noqa: BLE001  the check failing, not the test
            ok = False
            label += "  [raised %s: %s]" % (type(e).__name__, e)
        print("  %-4s %s" % ("ok" if ok else "FAIL", label))
        fails += 0 if ok else 1
    return fails


def main():
    A = lambda **k: E.analyze(answer(), **k)                       # noqa: E731
    per = lambda **k: A(**k)["per_burst"]                          # noqa: E731
    col = lambda key, **k: [p[key] for p in per(**k)]              # noqa: E731

    def refused(ans):
        try:
            E.analyze(ans)
        except ValueError:
            return True
        return False

    checks = [
        ("rows sorted by seq whatever the answer's order",
         lambda: [r[1] for r in E.isr_rows(answer())] == list(range(1, 12))),
        ("6 bursts at the default 5,000 us: n 2, 3, 1, 1, 3, 1", lambda: col("n") == [2, 3, 1, 1, 3, 1]),
        ("a chain 3,000 apart is one burst though it spans 6,000 (split on the gap from the previous)",
         lambda: per()[4]["n"] == 3 and per()[4]["spread_us"] == 6000),
        ("spread: first to last interrupt of the burst", lambda: col("spread_us") == [40, 300, 0, 0, 6000, 0]),
        ("gap to next: this burst's last to the next one's first; the last has none",
         lambda: col("gap_to_next_us") == [1000000 - 1040, 2000500 - 1000300, 8500, 3000000 - 2009000,
                                           4000000 - 3006000, None]),
        ("a wider gap (10,000) merges C and D, 8,500 apart", lambda: col("n", gap_us=10000) == [2, 3, 2, 3, 1]),
        ("passes: B spans two (seqs 3-4 in pass 1, seq 5 in pass 2)",
         lambda: per()[1]["passes"] == [1, 2] and per()[1]["spans_passes"] is True
         and A()["bursts_spanning_passes"] == 1),
        ("passes: A 0, C 3, D 4 (seq 7 = its read's isr_seq), E 5",
         lambda: [p["passes"] for p in per()][:5] == [[0], [1, 2], [3], [4], [5]]),
        ("an interrupt no pass has taken is counted as untaken, not put in a pass",
         lambda: per()[5]["passes"] == [] and per()[5]["untaken"] == 1 and per()[4]["untaken"] == 0),
        ("before the first frame: seq_start < seq <= seq_first_rx (A's 1-2, E's 8; not D's 7)",
         lambda: col("before_first_rx") == [2, 0, 0, 0, 1, 0] and A()["bursts_before_first_rx"] == 2),
        ("a start with no first frame yet: every later interrupt is before it",
         lambda: [p["before_first_rx"] for p in E.analyze(dict(answer(), starts=[[500, 0, None, None, 0]]))
                  ["per_burst"]] == [2, 3, 1, 1, 3, 1]),
        ("a start with no first frame ends at the next start (seqs 1-7 under start 1, then start 2's 8)",
         lambda: [p["before_first_rx"] for p in E.analyze(dict(answer(), starts=[[500, 0, None, None, 0],
                                                                                [2500000, 7, 3001000, 8, 0]]))
                  ["per_burst"]] == [2, 3, 1, 1, 1, 0]),
        ("summary: n counts, spread max, gap min",
         lambda: A()["n_per_burst"]["counts"] == [[1, 3], [2, 1], [3, 2]] and A()["spread_us_max"] == 6000
         and A()["gap_to_next_us_min"] == 8500),
        ("histogram of consecutive gaps",
         lambda: A()["consecutive_gap_histogram_us"] == [["<50", 1], ["<100", 1], ["<300", 1], ["<5000", 2],
                                                         ["<10000", 1], ["<1000000", 3], [">=1000000", 1]]),
        ("types recorded per burst (type, dir, seg)", lambda: per()[1]["types"] == [(0, 1, 8), (2, 0, 8)]),
        ("the ring's counters carried",
         lambda: (A()["isr_total"], A()["isr_overwritten"], A()["driver_bus_error"]) == (11, 0, 11)),
        ("no interrupts: 0 bursts, no figures",
         lambda: (lambda z: z["bursts"] == 0 and z["spread_us_max"] is None and z["gap_to_next_us_min"] is None)(
             E.analyze({"probe": "gi_errtime", "isr": [], "starts": [], "reads": []}))),
        ("another probe's answer is refused", lambda: refused({"probe": "gi_txabort"})),
        ("a list, not an answer, is refused", lambda: refused([])),
    ]
    EV = lambda w=1000: E.events_by_start(ev_answer(), w)["by_start"]                   # noqa: E731
    seg1 = lambda w=1000: E.spec_events(E.isr_rows(ev_answer())[:7], sorted(ev_answer()["reads"]),  # noqa: E731
                                        ev_answer()["starts"], w)

    def ev_refused(ans):
        try:
            E.events_by_start(ans, 1000)
        except ValueError:
            return True
        return False

    checks += [
        ("events: interrupts before the first frame start none; A 3 (W from its first, inclusive), B 1, C 1",
         lambda: [(e["first_seq"], e["n"]) for e in seg1()] == [(3, 3), (6, 1), (7, 1)]),
        ("events: exactly W after the start is in the event; W - 1 puts it in its own",
         lambda: [e["n"] for e in seg1(999)] == [2, 2, 1] and [e["n"] for e in seg1()][0] == 3),
        ("events: spread first to last of the event (A 1,000)", lambda: [e["spread_us"] for e in seg1()] == [1000, 0, 0]),
        ("events: recorded at the pass that took the first interrupt (A 2,000; B 3,100; C 4,100)",
         lambda: [e["t_rec_us"] for e in seg1()] == [2000, 3100, 4100]),
        ("events: W 50 makes each interrupt its own event", lambda: len(seg1(50)) == 5),
        ("by start: 3 events under start 1, 201 under start 2 (seq 8 before its first frame not one)",
         lambda: [b["events"] for b in EV()] == [3, N2 + 1]
         and [b["n_per_event"] for b in EV()] == [[[1, 2], [3, 1]], [[1, N2 + 1]]]),
        ("by start: the untaken event is not recorded",
         lambda: [(b["recorded"], b["untaken"]) for b in EV()] == [(3, 0), (N2, 1)]),
        ("trip 6: 200 events recorded exactly 10 s apart trip at the 200th's pass (interrupts 10.0005 s apart)",
         lambda: (EV()[1]["trip_at_us"], EV()[1]["trip_after_first_us"]) == (30101000, 10000000)),
        ("trip 6: three events do not trip; most in 10 s 3 and 200",
         lambda: EV()[0]["trip_at_us"] is None and [b["most_in_window"] for b in EV()] == [3, N2]),
        ("trip6: 10.0 s inclusive trips, 10.000001 s does not (199 at 50 ms, then the 200th)",
         lambda: E.trip6(evs_at([k * 50000 for k in range(199)] + [10000000]))["trip_at_us"] == 10000000
         and E.trip6(evs_at([k * 50000 for k in range(199)] + [10000001]))["trip_at_us"] is None),
        ("trip6: needs 200, not 199 (199 at 50 ms, then one 20 s later)",
         lambda: E.trip6(evs_at([k * 50000 for k in range(199)] + [30000000]))["trip_at_us"] is None),
        ("trip6: 10 events no longer trip (spec 7 before 2026-12-13)",
         lambda: E.trip6(evs_at([k * 1000000 for k in range(10)]))["trip_at_us"] is None),
        ("trip6: most in a window inclusive of 10 s (0 and 10 s: 2)",
         lambda: E.trip6(evs_at([0, 10000000]))["most_in_window"] == 2
         and E.trip6(evs_at([0, 10000001]))["most_in_window"] == 1),
        ("trip6: events with the same pass time all count (200 in one pass; 199 do not trip)",
         lambda: E.trip6(evs_at([5000] * 200))["trip_at_us"] == 5000
         and E.trip6(evs_at([5000] * 199))["trip_at_us"] is None),
        ("events: another probe's answer is refused", lambda: ev_refused({"probe": "gi_txabort"})),
    ]
    ST = E.by_driver_start                                                              # noqa: E731
    firsts = lambda *rs: [(b["start_us"], b["first_isr_after_us"]) for b in ST(list(rs))["with_isr"]]  # noqa: E731

    def st_refused(*rs):
        try:
            ST(list(rs))
        except ValueError:
            return True
        return False

    checks += [
        ("starts: per start with an interrupt, the time from the start to the first one",
         lambda: firsts(st_read(1), st_read(2)) == [(2000000, 700), (5000000, 0), (6000000, 1200)]),
        ("starts: the pair's times, segments and counters",
         lambda: [(r["after_us"], r["seg"], r["tec"], r["rec"]) for r in ST([st_read(1), st_read(2)])["with_isr"][0]["isr"]]
         == [(700, 24, 0, 1), (735, 17, 0, 9)]),
        ("starts: the first frame's time comes from the later read when the earlier one lacked it",
         lambda: [b["first_rx_after_us"] for b in ST([st_read(1), st_read(2)])["with_isr"]] == [900, 400, None]
         and ST([st_read(1)])["with_isr"][0]["first_rx_after_us"] is None),
        ("starts: rows in two reads count once",
         lambda: (lambda s: (s["starts_total"], s["starts_seen"], s["starts_missing"], s["isr_rows"]))(
             ST([st_read(1), st_read(2)])) == (6, 6, 0, 4)),
        ("starts: a start lost between two reads is missing, and an interrupt in the hole has no start",
         lambda: (lambda s: (s["starts_missing"], s["isr_unknown_start"], [b["start_us"] for b in s["with_isr"]]))(
             ST([st_read(1), st_read(3)])) == (2, [[4500000, 3]], [2000000, 6000000])),
        ("starts: a first read whose ring lost rows leaves a hole back to the boot",
         lambda: (lambda s: (s["starts_missing"], len(s["isr_unknown_start"])))(ST([st_read(3)])) == (4, 3)),
        ("starts: an interrupt before any start has none",
         lambda: ST([dict(st_read(1), isr=[isr(10, 1)])])["isr_unknown_start"] == [[10, 1]]),
        ("starts: reads out of order, or of two boots, are refused",
         lambda: st_refused(st_read(2), st_read(1)) and st_refused(st_read(2), dict(st_read(2), now_us=9000000, starts_total=1))),
        ("starts: another probe's answer is refused", lambda: st_refused({"probe": "gi_txabort"})),
    ]
    d = tempfile.mkdtemp(prefix="ee_", dir=gi_paths.scratch("test_errtime_events"))
    try:
        p1, p2, p3 = (os.path.join(d, n) for n in ("fetch.json", "bare.json", "other.json"))
        with open(p1, "w") as f:
            json.dump({"label": "x", "answer": answer()}, f)
        with open(p2, "w") as f:
            json.dump(answer(), f)
        with open(p3, "w") as f:
            json.dump({"answer": {"probe": "gi_txabort"}}, f)
        out = os.path.join(d, "s.json")
        checks += [
            ("load_answer: a fetch record's answer and a bare answer are the same",
             lambda: E.load_answer(p1) == E.load_answer(p2) == answer()),
            ("analyze: a missing file is refused, exit 2", lambda: E.main(["analyze", os.path.join(d, "no.json")]) == 2),
            ("analyze: another probe's answer, exit 2", lambda: E.main(["analyze", p3]) == 2),
            ("analyze: exit 0 and a summary per file",
             lambda: E.main(["analyze", p1, "--out", out]) == 0 and json.load(open(out))["fetch.json"]["bursts"] == 6),
        ]
        p4 = os.path.join(d, "ev.json")
        with open(p4, "w") as f:
            json.dump({"label": "e", "answer": ev_answer()}, f)
        checks += [
            ("events: exit 0, per W and per start",
             lambda: E.main(["events", p4, "--w-us", "50,1000", "--out", out]) == 0
             and [[b["events"] for b in s["by_start"]] for s in json.load(open(out))["ev.json"]]
             == [[5, N2 + 1], [3, N2 + 1]]),
            ("events: a W that is not a number, exit 2", lambda: E.main(["events", p4, "--w-us", "1ms"]) == 2),
            ("events: a missing file, exit 2", lambda: E.main(["events", os.path.join(d, "no.json")]) == 2),
            ("events: another probe's answer, exit 2", lambda: E.main(["events", p3]) == 2),
        ]
        s1, s2 = os.path.join(d, "s1.json"), os.path.join(d, "s2.json")
        for p, n in ((s1, 1), (s2, 2)):
            with open(p, "w") as f:
                json.dump({"label": "s", "answer": st_read(n)}, f)
        checks += [
            ("starts: exit 0 and the summary",
             lambda: E.main(["starts", s1, s2, "--out", out]) == 0 and len(json.load(open(out))["with_isr"]) == 3),
            ("starts: a missing file, another probe's answer, or no answer, exit 2",
             lambda: E.main(["starts", os.path.join(d, "no.json")]) == 2 and E.main(["starts", p3]) == 2
             and E.main(["starts", s2, s1]) == 2),
        ]
        fails = run_checks(checks)
    finally:
        gi_paths.remove_tree(d)
    print("PASS, %d ok" % len(checks) if not fails else "FAIL: %d" % fails)
    return 1 if fails else 0


MUTANTS = [
    ("burst by the gap from the burst's first", "if out and r[0] - out[-1][-1][0] < gap_us:",
     "if out and r[0] - out[-1][0][0] < gap_us:"),
    ("gap wider than asked", "if out and r[0] - out[-1][-1][0] < gap_us:", "if out and r[0] - out[-1][-1][0] <= gap_us + 9000:"),
    ("rows by time order reversed", "key=lambda r: r[1])", "key=lambda r: -r[1])"),
    ("pass: the read before", "if r[2] is not None and r[2] >= seq:", "if r[2] is not None and r[2] > seq:"),
    ("first-frame window inclusive at the start", "if seq > lo and (hi is None", "if seq >= lo and (hi is None"),
    ("no first frame: not ended by the next start", "hi = ss[k + 1][1] if k + 1 < len(ss) else None", "hi = None"),
    ("first-frame window open at the frame", "(hi is None or seq <= hi)", "(hi is None or seq < hi)"),
    ("no first frame counts nothing", "(hi is None or seq <= hi)", "(hi is not None and seq <= hi)"),
    ("gap to next from the first", "nxt = bs[k + 1][0][0] - b[-1][0]", "nxt = bs[k + 1][0][0] - b[0][0]"),
    ("spread from the second", '"spread_us": b[-1][0] - b[0][0]', '"spread_us": b[-1][0] - b[min(1, len(b) - 1)][0]'),
    ("other probes accepted", 'ans.get("probe") != "gi_errtime":\n        raise ValueError("not a /gi_errtime answer")\n    rows = isr_rows(ans)\n    reads = sorted((r for r in ans.get("reads") or [] if isinstance(r, list) and len(r) >= 3), key=lambda r: r[0])\n    starts = [',
     'ans.get("probe") == "nothing":\n        raise ValueError("not a /gi_errtime answer")\n    rows = isr_rows(ans)\n    reads = sorted((r for r in ans.get("reads") or [] if isinstance(r, list) and len(r) >= 3), key=lambda r: r[0])\n    starts = ['),
    # spec 7's events and trip 6 (2026-12-11)
    ("event W from the previous interrupt", 'if evs and r[0] - evs[-1]["first_us"] <= w_us:',
     'if evs and r[0] - evs[-1]["first_us"] - evs[-1]["spread_us"] <= w_us:'),
    ("event W exclusive", 'if evs and r[0] - evs[-1]["first_us"] <= w_us:', 'if evs and r[0] - evs[-1]["first_us"] < w_us:'),
    ("interrupts before the first frame make events", "        if before_first_rx(r[1], starts):\n            continue\n",
     "        if False:\n            continue\n"),
    ("event recorded at its interrupt time", 'e["t_rec_us"] = reads[k][0] if k is not None else None',
     'e["t_rec_us"] = e["first_us"] if k is not None else None'),
    ("event recorded at its last interrupt's pass", 'k = pass_of(e["first_seq"], reads)',
     'k = pass_of(e["first_seq"] + e["n"] - 1, reads)'),
    ("trip window exclusive", "if ts[i] - ts[i - n + 1] <= window_us)", "if ts[i] - ts[i - n + 1] < window_us)"),
    ("trip at 199", "TRIP_N = 200 ", "TRIP_N = 199 "),
    ("trip at 201", "TRIP_N = 200 ", "TRIP_N = 201 "),
    ("trip at the old 10", "TRIP_N = 200 ", "TRIP_N = 10 "),
    ("most in window exclusive", "while ts[i] - ts[j] > window_us:", "while ts[i] - ts[j] >= window_us:"),
    ("untaken events recorded at 0", 'ts = sorted(e["t_rec_us"] for e in evs if e["t_rec_us"] is not None)',
     'ts = sorted((e["t_rec_us"] or 0) for e in evs)'),
    ("events not split by driver start", "es = [e for e in evs if e[\"first_seq\"] > s[1] and (hi is None or e[\"first_seq\"] <= hi)]",
     "es = list(evs)"),
    # starts (2026-12-30)
    ("starts: a lost start not noticed", "        if total - seen_total > len(rows):", "        if False:"),
    ("starts: an interrupt in a hole given to the older start", "if s is None or any(lo <= r[0] < hi for lo, hi, _n in holes):",
     "if s is None:"),
    ("starts: the interrupt at the start's own time given to the one before", "if t <= r[0]), default=None)",
     "if t < r[0]), default=None)"),
    ("starts: the last interrupt's time as the first", '"first_isr_after_us": per[s][0][0] - s',
     '"first_isr_after_us": per[s][-1][0] - s'),
    ("starts: the earlier read's row kept", "            starts[s[0]] = s  ", "            starts.setdefault(s[0], s)  "),
    ("starts: two boots joined", "if (last_now is not None and now <= last_now) or total < seen_total:",
     "if last_now is not None and now <= last_now:"),
    ("starts: reads out of order joined", "if (last_now is not None and now <= last_now) or total < seen_total:",
     "if False:"),
    ("events: other probes accepted",'ans.get("probe") != "gi_errtime":\n        raise ValueError("not a /gi_errtime answer")\n    rows = isr_rows(ans)\n    reads = sorted((r for r in ans.get("reads") or [] if isinstance(r, list) and len(r) >= 3), key=lambda r: r[0])\n    starts = sorted(',
     'ans.get("probe") == "nothing":\n        raise ValueError("not a /gi_errtime answer")\n    rows = isr_rows(ans)\n    reads = sorted((r for r in ans.get("reads") or [] if isinstance(r, list) and len(r) >= 3), key=lambda r: r[0])\n    starts = sorted('),
]


def mutants():
    src = open(TARGET).read()
    d = tempfile.mkdtemp(prefix="ee_mut_", dir=gi_paths.scratch("test_errtime_events"))
    caught = 0
    try:
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("NOT APPLIED  %s (%d matches)" % (name, src.count(old)))
                continue
            p = os.path.join(d, "errtime_events.py")
            open(p, "w").write(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=dict(os.environ, EE_TARGET=p),
                               capture_output=True, text=True, timeout=120)
            ok = r.returncode == 1 and "FAIL" in r.stdout and "Traceback" not in r.stderr
            caught += ok
            print("%s  mutant %-44s %s" % ("ok  " if ok else "FAIL", name, "caught" if ok else
                                          "NOT CAUGHT (exit %d)" % r.returncode), flush=True)
    finally:
        gi_paths.remove_tree(d)
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    if "--mutants" in sys.argv:
        sys.exit(mutants())
    sys.exit(main())
