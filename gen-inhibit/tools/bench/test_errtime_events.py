"""Harness test for errtime_events.py (trip 6's W measurement, 2026-12-10). Made-up /gi_errtime
answers in the published row layout; every value chosen so a wrong grouping, a wrong pass mapping
or a wrong first-frame window shows. Each check runs on its own: an exception in one is that check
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
    ("other probes accepted", 'ans.get("probe") != "gi_errtime"', 'ans.get("probe") == "nothing"'),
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
