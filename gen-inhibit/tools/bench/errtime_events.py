"""Trip 6's W measurement (spec 7 trip 6, "Trip 6 counts error events, not interrupts"; user Q58,
Q61, Q64; the gen-inhibit reviewer's job of 2026-12-10): the error interrupts an errtime build
(GI_INSTRUMENT_ERRTIME, variants errtime and errtimeap) records, grouped into bursts, so that W can
be set from the bench.

    python3.13 -B errtime_events.py fetch --out <file.json> [--label L]
        GET /gi_errtime from the WiCAN (page_state's host), saved with the send and answer times.
    python3.13 -B errtime_events.py analyze <file.json> [...] [--gap-us G] [--out <summary.json>]
        Per file: the isr rows grouped into bursts, each burst's interrupt count, its spread
        (first to last interrupt, us), the gap to the next burst (this one's last to the next one's
        first, us), the worker passes it spans (the "reads" rows), and whether it fell between a
        driver start and that start's first received frame. Also the gaps between consecutive
        interrupts as a histogram, which shows where bursts separate.
    python3.13 -B errtime_events.py events <file.json> [...] [--w-us 50,100,200,300,500,1000] [--out <f.json>]
        Spec 7 trip 6's error events for each W (2026-12-11; spec_events, trip6): interrupts before
        a driver start's first frame dropped; an event is every interrupt within W (inclusive) of
        the event's first interrupt; each event recorded at the worker pass that took its first
        interrupt. Per driver start: the events, interrupts per event, the largest spread, the
        most events in any 10 s (inclusive) on the recorded times, and the first recorded time at
        which 200 events lie within 10 s (trip 6; 10 until 2026-12-16: spec 7's 200 from
        2026-12-13, user, Q95). A key-on, which clears the history, is not in
        the answer: the caller says where one fell.
    python3.13 -B errtime_events.py starts <file.json> [...] [--out <f.json>]
        The error interrupts after each driver start (2026-12-30, the error frame at an arm). The
        files are the reads of one boot, in the order they were taken (disarm_wire_bench.py
        --errtime-every); their rows are joined by seq and by start time. Per start with an
        interrupt: the time from the start to its first interrupt and to its first received frame,
        and each interrupt's time after the start, type, direction, segment, TEC and REC. The
        "starts" ring holds 16: a start that was overwritten between two reads is counted as
        missing, and an interrupt that may belong to it is listed with no time, never given to an
        older start.

The answer's rows, as the build's GET /gi_errtime publishes them (oldest first in each array):
  isr:    [t_us, seq, ecc, type, dir, seg, tec, rec, status, events]
  starts: [t_start_us, seq_start, t_first_rx_us, seq_first_rx, err]; the interrupts between a
          start and its first frame are the isr rows with seq_start < seq <= seq_first_rx
  reads:  [t_us, bus_error_count, isr_seq], one per worker read that saw the driver's count move;
          a pass took the isr rows with seq above the previous row's isr_seq, up to its own.
  isr_total, isr_overwritten: the ring is 512 rows; overwritten rows are lost (reported).

A burst here is a measurement grouping, not spec 7's event: consecutive interrupts closer than
--gap-us (default 5000) are one burst. The histogram is what W is read from; the grouping only
makes the per-burst figures. Exit 0 analysed, 2 refused (no file, not an errtime answer).
"""
import argparse
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

GAP_US = 5000
# edges of the consecutive-interrupt gap histogram, us
EDGES = (10, 50, 100, 200, 300, 500, 1000, 2000, 5000, 10000, 100000, 1000000)


def isr_rows(ans):
    return sorted((r for r in ans.get("isr") or [] if isinstance(r, list) and len(r) >= 2),
                  key=lambda r: r[1])


def pass_of(seq, reads):
    """The index of the worker pass (reads row) that took isr `seq`: the first read whose isr_seq
    is at or above it. None if no read has taken it yet."""
    for k, r in enumerate(reads):
        if r[2] is not None and r[2] >= seq:
            return k
    return None


def before_first_rx(seq, starts):
    """True if `seq` falls between a driver start and that start's first received frame. A start
    whose first frame never came covers the interrupts up to the next start (a mode change stops
    the driver; bench 2026-12-11), or every later one if it is the last start."""
    ss = sorted((s for s in starts if s[1] is not None), key=lambda s: s[1])
    for k, s in enumerate(ss):
        lo, hi = s[1], s[3]
        if hi is None:
            hi = ss[k + 1][1] if k + 1 < len(ss) else None
        if seq > lo and (hi is None or seq <= hi):
            return True
    return False


def bursts(rows, gap_us=GAP_US):
    """Consecutive interrupts (by seq) closer than gap_us are one burst."""
    out = []
    for r in rows:
        if out and r[0] - out[-1][-1][0] < gap_us:
            out[-1].append(r)
        else:
            out.append([r])
    return out


TRIP_N = 200                   # spec 7 trip 6: 200 or more error events (user, 2026-12-13, Q95; was 10) ...
TRIP_WINDOW_US = 10000000      # ... within 10 s, inclusive, on the recorded times


def spec_events(rows, reads, starts, w_us):
    """Spec 7 trip 6's error events (user Q58, Q61, Q64) from the isr rows, in seq order. An
    interrupt between a driver start and that start's first received frame is not recorded and
    starts no event. An event starts at an interrupt; every later interrupt within w_us of that
    start (inclusive, by interrupt time) belongs to it; the next one after w_us starts a new event.
    Each event is recorded at the time of the worker pass that took its first interrupt (t_rec_us;
    None if no pass has taken it yet)."""
    evs = []
    for r in rows:
        if before_first_rx(r[1], starts):
            continue
        if evs and r[0] - evs[-1]["first_us"] <= w_us:
            evs[-1]["n"] += 1
            evs[-1]["spread_us"] = r[0] - evs[-1]["first_us"]
        else:
            evs.append({"first_us": r[0], "first_seq": r[1], "n": 1, "spread_us": 0})
    for e in evs:
        k = pass_of(e["first_seq"], reads)
        e["t_rec_us"] = reads[k][0] if k is not None else None
    return evs


def trip6(evs, n=TRIP_N, window_us=TRIP_WINDOW_US):
    """Spec 7's threshold on the events' recorded times: trip_at_us is the first recorded time at
    which n events lie within window_us of each other (inclusive), when trip 6 trips if the device
    is live, or latches at the next arm-gate check if not; most_in_window is the most events in any
    window_us (inclusive). Events no pass has taken are not recorded and do not count."""
    ts = sorted(e["t_rec_us"] for e in evs if e["t_rec_us"] is not None)
    trip = next((ts[i] for i in range(n - 1, len(ts)) if ts[i] - ts[i - n + 1] <= window_us), None)
    most, j = 0, 0
    for i in range(len(ts)):
        while ts[i] - ts[j] > window_us:
            j += 1
        most = max(most, i - j + 1)
    return {"recorded": len(ts), "trip_at_us": trip,
            "trip_after_first_us": trip - ts[0] if trip is not None else None, "most_in_window": most}


def events_by_start(ans, w_us):
    """spec_events and trip6 per driver start: the events whose first interrupt has seq above the
    start's seq_start and up to the next start's (the device's history is cleared only by a key-on,
    which the answer does not show, so the caller says where a key-on fell)."""
    if not isinstance(ans, dict) or ans.get("probe") != "gi_errtime":
        raise ValueError("not a /gi_errtime answer")
    rows = isr_rows(ans)
    reads = sorted((r for r in ans.get("reads") or [] if isinstance(r, list) and len(r) >= 3), key=lambda r: r[0])
    starts = sorted((s for s in ans.get("starts") or [] if isinstance(s, list) and len(s) >= 4 and s[1] is not None),
                    key=lambda s: s[1])
    evs = spec_events(rows, reads, starts, w_us)
    out = []
    for k, s in enumerate(starts):
        hi = starts[k + 1][1] if k + 1 < len(starts) else None
        es = [e for e in evs if e["first_seq"] > s[1] and (hi is None or e["first_seq"] <= hi)]
        ns = [e["n"] for e in es]
        out.append(dict({"start_us": s[0], "first_rx_us": s[2], "events": len(es),
                         "n_per_event": sorted([[x, ns.count(x)] for x in set(ns)]),
                         "spread_us_max": max((e["spread_us"] for e in es), default=None),
                         "untaken": sum(1 for e in es if e["t_rec_us"] is None)}, **trip6(es)))
    before = [e for e in evs if not starts or e["first_seq"] <= starts[0][1]]
    return {"w_us": w_us, "isr_rows": len(rows), "isr_overwritten": ans.get("isr_overwritten"),
            "reads_overwritten": ans.get("reads_overwritten"),
            "first_isr_us": rows[0][0] if rows else None, "first_read_us": reads[0][0] if reads else None,
            "events_before_first_start": len(before), "by_start": out}


def by_driver_start(answers):
    """The error interrupts after each driver start, over the reads of one boot in the order taken.
    A start ring that lost rows between two reads leaves a hole: from the read before (or from the
    boot) to the oldest start of this read. An interrupt in a hole has no known start."""
    isrs, starts, holes = {}, {}, []
    seen_total, last_now, isr_lost = 0, None, 0
    for ans in answers:
        if not isinstance(ans, dict) or ans.get("probe") != "gi_errtime":
            raise ValueError("not a /gi_errtime answer")
        now, total = ans["now_us"], ans["starts_total"]
        if (last_now is not None and now <= last_now) or total < seen_total:
            raise ValueError("the reads are not of one boot in the order taken (now_us %s after %s)" % (now, last_now))
        rows = sorted(s for s in ans.get("starts") or [] if isinstance(s, list) and len(s) >= 5)
        if total - seen_total > len(rows):
            holes.append((last_now if last_now is not None else 0, rows[0][0] if rows else now,
                          total - seen_total - len(rows)))
        for s in rows:
            starts[s[0]] = s                    # a later read has the first frame an earlier one lacked
        for r in isr_rows(ans):
            isrs[r[1]] = r
        seen_total, last_now = total, now
        isr_lost = max(isr_lost, ans.get("isr_overwritten") or 0)
    order = sorted(starts)
    per, unknown = {}, []
    for q in sorted(isrs):
        r = isrs[q]
        s = max((t for t in order if t <= r[0]), default=None)
        if s is None or any(lo <= r[0] < hi for lo, hi, _n in holes):
            unknown.append(r)
        else:
            per.setdefault(s, []).append(r)
    out = []
    for s in sorted(per):
        rx = starts[s][2]
        out.append({"start_us": s, "err": starts[s][4], "first_rx_after_us": None if rx is None else rx - s,
                    "first_isr_after_us": per[s][0][0] - s,
                    "isr": [{"after_us": r[0] - s, "type": r[3], "dir": r[4], "seg": r[5], "tec": r[6], "rec": r[7]}
                            for r in per[s]]})
    return {"reads": len(answers), "starts_total": seen_total, "starts_seen": len(starts),
            "starts_missing": sum(n for _lo, _hi, n in holes), "isr_rows": len(isrs), "isr_overwritten": isr_lost,
            "isr_unknown_start": [[r[0], r[1]] for r in unknown], "with_isr": out}


def histogram(rows):
    gaps = [b[0] - a[0] for a, b in zip(rows, rows[1:])]
    h = {}
    for g in gaps:
        lab = next(("<%d" % e for e in EDGES if g < e), ">=%d" % EDGES[-1])
        h[lab] = h.get(lab, 0) + 1
    order = ["<%d" % e for e in EDGES] + [">=%d" % EDGES[-1]]
    return [[k, h[k]] for k in order if k in h]


def analyze(ans, gap_us=GAP_US):
    if not isinstance(ans, dict) or ans.get("probe") != "gi_errtime":
        raise ValueError("not a /gi_errtime answer")
    rows = isr_rows(ans)
    reads = sorted((r for r in ans.get("reads") or [] if isinstance(r, list) and len(r) >= 3), key=lambda r: r[0])
    starts = [s for s in ans.get("starts") or [] if isinstance(s, list) and len(s) >= 4]
    bs = bursts(rows, gap_us)
    per = []
    for k, b in enumerate(bs):
        passes = sorted({p for p in (pass_of(r[1], reads) for r in b) if p is not None})
        nxt = bs[k + 1][0][0] - b[-1][0] if k + 1 < len(bs) else None
        per.append({"first_us": b[0][0], "first_seq": b[0][1], "n": len(b), "spread_us": b[-1][0] - b[0][0],
                    "gap_to_next_us": nxt, "passes": passes, "spans_passes": len(passes) > 1,
                    "untaken": sum(1 for r in b if pass_of(r[1], reads) is None),
                    "before_first_rx": sum(1 for r in b if before_first_rx(r[1], starts)),
                    "types": sorted({tuple(r[3:6]) for r in b if len(r) >= 6})})
    ns = [p["n"] for p in per]
    spreads = [p["spread_us"] for p in per]
    gaps = [p["gap_to_next_us"] for p in per if p["gap_to_next_us"] is not None]
    return {"isr_rows": len(rows), "isr_total": ans.get("isr_total"), "isr_overwritten": ans.get("isr_overwritten"),
            "driver_bus_error": ans.get("driver_bus_error"), "starts": len(starts), "reads": len(reads),
            "gap_us": gap_us, "bursts": len(per),
            "n_per_burst": {"min": min(ns) if ns else None, "max": max(ns) if ns else None,
                            "counts": sorted([[n, ns.count(n)] for n in set(ns)])},
            "spread_us_max": max(spreads) if spreads else None,
            "gap_to_next_us_min": min(gaps) if gaps else None,
            "bursts_spanning_passes": sum(1 for p in per if p["spans_passes"]),
            "bursts_before_first_rx": sum(1 for p in per if p["before_first_rx"]),
            "consecutive_gap_histogram_us": histogram(rows),
            "per_burst": per}


def fetch(out, label=None, timeout=8.0):
    import page_state as PS
    t0 = time.time()
    with urllib.request.urlopen("http://%s/gi_errtime" % PS.HOST, timeout=timeout) as r:
        status = r.status
        body = r.read().decode("utf-8", "replace")
    t1 = time.time()
    try:
        ans = json.loads(body)
    except ValueError:
        ans = None
    rec = {"label": label, "t_sent": t0, "t_done": t1, "http_status": status, "answer": ans,
           "body": None if ans is not None else body[:2000]}
    with open(out, "w", encoding="ascii") as f:
        json.dump(rec, f, indent=1)
    return rec


def load_answer(path):
    """A fetch record (its "answer") or a bare /gi_errtime answer; a GET from autoarm_boot_to_live's
    --get also keeps it under "answer"."""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return d.get("answer") if isinstance(d, dict) and "answer" in d else d


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--out", required=True)
    f.add_argument("--label", default=None)
    an = sub.add_parser("analyze")
    an.add_argument("files", nargs="+")
    an.add_argument("--gap-us", type=int, default=GAP_US)
    an.add_argument("--out", default=None)
    ev = sub.add_parser("events")
    ev.add_argument("files", nargs="+")
    ev.add_argument("--w-us", default="50,100,200,300,500,1000")
    ev.add_argument("--out", default=None)
    st = sub.add_parser("starts")
    st.add_argument("files", nargs="+")
    st.add_argument("--out", default=None)
    a = ap.parse_args(argv)
    if a.cmd == "starts":
        try:
            s = by_driver_start([load_answer(p) for p in a.files])
        except (OSError, ValueError, KeyError, TypeError) as e:
            print("REFUSED: %s: %s" % (type(e).__name__, e))
            return 2
        print("%d reads: driver starts %d, seen %d, missing %d; isr rows %d, overwritten %d, with no known start %d"
              % (s["reads"], s["starts_total"], s["starts_seen"], s["starts_missing"], s["isr_rows"],
                 s["isr_overwritten"], len(s["isr_unknown_start"])))
        for b in s["with_isr"]:
            print("  start at %.6f s: first frame %s us after it, first interrupt %d us after it; %s"
                  % (b["start_us"] / 1e6, b["first_rx_after_us"], b["first_isr_after_us"], "; ".join(
                      "+%d us %s dir %s seg %s TEC %s REC %s" % (r["after_us"], r["type"], r["dir"], r["seg"],
                                                                 r["tec"], r["rec"]) for r in b["isr"])))
        for t, q in s["isr_unknown_start"]:
            print("  interrupt seq %d at %.6f s: its start is not in the reads" % (q, t / 1e6))
        if a.out:
            with open(a.out, "w", encoding="ascii") as f:
                json.dump(s, f, indent=1)
        return 0
    if a.cmd == "events":
        try:
            ws = [int(x) for x in a.w_us.split(",")]
        except ValueError:
            print("REFUSED: --w-us must be integers, comma-separated")
            return 2
        res = {}
        for p in a.files:
            if not os.path.exists(p):
                print("REFUSED: no file %s" % p)
                return 2
            try:
                ans = load_answer(p)
                res[os.path.basename(p)] = [events_by_start(ans, w) for w in ws]
            except ValueError as e:
                print("REFUSED: %s: %s" % (p, e))
                return 2
            for s in res[os.path.basename(p)]:
                for k, b in enumerate(s["by_start"]):
                    print("%s W %d start %d: events %d %s spread max %s; recorded %d, most in 10 s %d, trip %s"
                          % (os.path.basename(p), s["w_us"], k, b["events"], b["n_per_event"], b["spread_us_max"],
                             b["recorded"], b["most_in_window"],
                             "at %.3f s (%.3f s after the first)" % (b["trip_at_us"] / 1e6,
                                                                     b["trip_after_first_us"] / 1e6)
                             if b["trip_at_us"] is not None else "no"))
        if a.out:
            with open(a.out, "w", encoding="ascii") as f:
                json.dump(res, f, indent=1)
        return 0
    if a.cmd == "fetch":
        rec = fetch(a.out, a.label)
        ans = rec["answer"] or {}
        print("fetch: http %s, isr rows %d, isr_total %s, overwritten %s, driver_bus_error %s -> %s"
              % (rec["http_status"], len(ans.get("isr") or []), ans.get("isr_total"), ans.get("isr_overwritten"),
                 ans.get("driver_bus_error"), a.out))
        return 0 if rec["answer"] is not None else 2
    res = {}
    for p in a.files:
        if not os.path.exists(p):
            print("REFUSED: no file %s" % p)
            return 2
        try:
            s = analyze(load_answer(p), a.gap_us)
        except ValueError as e:
            print("REFUSED: %s: %s" % (p, e))
            return 2
        res[os.path.basename(p)] = s
        print("%s: isr rows %d (total %s, overwritten %s); bursts %d (gap %d us); n per burst %s; spread max %s us;"
              " gap to next min %s us; spanning passes %d; before first rx %d"
              % (os.path.basename(p), s["isr_rows"], s["isr_total"], s["isr_overwritten"], s["bursts"], s["gap_us"],
                 s["n_per_burst"]["counts"], s["spread_us_max"], s["gap_to_next_us_min"],
                 s["bursts_spanning_passes"], s["bursts_before_first_rx"]))
        print("  consecutive gaps: %s" % s["consecutive_gap_histogram_us"])
    if a.out:
        with open(a.out, "w", encoding="ascii") as f:
            json.dump(res, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
