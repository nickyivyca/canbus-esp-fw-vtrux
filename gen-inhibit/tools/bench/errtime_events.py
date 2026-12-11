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
    a = ap.parse_args(argv)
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
