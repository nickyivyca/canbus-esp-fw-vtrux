#!/usr/bin/env python3
"""Spec 12.4 "The `decide` histogram", the bench half: every full bench run records its `decide`
max in INHIBIT and in PASSIVE (spec 11; spec 12.3; added 2026-12-12, user, Q68). Gen-inhibit
tester, 2026-12-12.

SINCE Q97 (user, 2026-12-15; gen-inhibit/main 63052dc7) the max is a reference only, and the
judged rule is spec 12.3 "The decide limit": decide's max at or below DECIDE_LIMIT_US, 1600 us,
in INHIBIT and in PASSIVE. Every page read is judged: max_us over 1600, or a count in a bucket
whose lower edge is over 1600, FAILs measure's phase and collect's run. A page saved without
bucket_edges_us (the samplers keep a subset of the page's fields) has no lower edges for its
buckets, so its max_us alone judges it: a sample over 1600 makes max_us over 1600. collect counts
such pages per mode (pages_without_edges). Until 2026-12-17 such a page stopped collect with
IndexError (bench run 1fe2's CEIL). Until Q97 the run's max
set the ceiling for layer B changes; the names below (decide_ceiling.json, "ceiling") are kept.

How the run gets the figure (the gen-inhibit reviewer's ruling, 2026-12-12, option (c)):
  (a) `measure`, a bench check: on the replay, INHIBIT for --seconds (600), then PASSIVE for
      --seconds, the whole page read every --period s (5). It gives both modes a figure; it FAILs
      if either mode's decide.count did not rise.
  (b) `collect`, a desk step at the end of the run: the largest decide.max_us over every page the
      run's checks saved, per mode (the page's own `mode`: 3 INHIBIT, 4 PASSIVE).
  The ceiling of each mode is the larger of (a) and (b), and the record names the check that gave
  it. Why (reviewer): the spec's "largest decide max of the run" is run-wide, and a truck night's
  max includes Wi-Fi and HTTP load, so a ceiling from the calm replay alone would give false
  layer A results.

measure (bench; GI_WICAN_SSID and the settings.ota block as for every hotspot join, gi_wifi):
  The PCAN replays the interlock slice (lowid_flood_skip_bench.build_stimulus,
  vtrux_20260719_190019_T4, key on, looped) at nominal timing, as disarm_wire_bench.py. The WiCAN
  must answer in mode 0. For each mode: POST it, wait up to 15 s for inhibit_live (PASSIVE reports
  would-be live in the same field, spec 3.1), then read the page every --period s for --seconds,
  then POST mode 0 and wait for it on the page. Every page read goes into
  decide_ceiling_<stamp>_pages.jsonl (one JSON line: t_req, t_resp, page or error), so (b) sees
  them too.
  JUDGED per mode (phase_figure): decide present on the page; decide.count rose over the phase.
  The figure is the largest decide.max_us read in that mode during the phase. RECORDED, not
  judged: the count at the arm against the count at the end of the previous phase (whether the
  histogram restarted at the arm), the buckets gained, and the highest bucket gained, with its
  edges from the page's bucket_edges_us.
  Exit 0 PASS, 1 FAIL (a mode with no decide or no count rise), 2 refused or VOID (never live,
  no page read in the phase).

collect <run dir> [--out <dir>] (desk, no hardware):
  Walks every file under the run folder: a .json file as one JSON document, any other text file
  line by line (a line that is a JSON document). .gz files and files over 64 MB are skipped and
  counted. In every document, every object with a "mode" of 3 or 4 and a "decide" object with
  count > 0 is a page; its decide.max_us counts for that mode. (a)'s figures come from the
  decide_ceiling_<stamp>.json record(s) in the run (tool "decide_ceiling.py"); with several, the
  largest. Writes decide_ceiling.json into --out (GI_OUT) and prints a line per mode.
  Exit 0 when (a) gave both modes a figure and its record PASSed; 1 when it did not; 2, writing
  nothing, when the run holds no measure record (an analysis of nothing is not a result).

    GI_WICAN_SSID=... python3.13 -B decide_ceiling.py measure --out <folder> [--seconds 600] [--period 5]
    python3.13 -B decide_ceiling.py collect <run dir> [--out <folder>]
GI_RUNS_DIR is measure's default --out, GI_OUT collect's (the chain runner's check folder).
Tested by test_decide_ceiling.py (the analysis, no bench).
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MODES = {3: "INHIBIT", 4: "PASSIVE"}
LIVE_TIMEOUT_S = 15.0
OFF_TIMEOUT_S = 5.0
MAX_FILE_BYTES = 64 * 1024 * 1024
RECORD_PREFIX = "decide_ceiling_"
OUT_NAME = "decide_ceiling.json"
# Spec 12.3 "The decide limit" (changed 2026-12-15, user, Q97; gen-inhibit/main 63052dc7): decide's
# max must stay at or below 1600 us, in INHIBIT and in PASSIVE. 1600 is a bucket edge, so a sample
# over the limit also shows in a bucket that starts above it. A full bench run's max is a
# reference only; before Q97 it was the ceiling for layer B changes.
DECIDE_LIMIT_US = 1600


def over_limit(d, edges):
    """Why one decide object breaks the limit, or None: its max_us over DECIDE_LIMIT_US, or a count
    in a bucket whose lower edge is over it (by the page's own edges). A bucket whose lower edge the
    page does not give (no bucket_edges_us, or too few) is not read: max_us judges it."""
    if d["max_us"] > DECIDE_LIMIT_US:
        return "max_us %d over %d" % (d["max_us"], DECIDE_LIMIT_US)
    edges = edges or []
    for i, n in enumerate(d.get("buckets") or []):
        if i > len(edges):
            break
        lo = bucket_range(edges, i)[0]
        if n and isinstance(lo, (int, float)) and lo > DECIDE_LIMIT_US:
            return "%d in the bucket from %s us" % (n, lo)
    return None


# ------------------------------------------------------------------ analysis (no bench)

def decide_of(page):
    """The page's decide object if it has the fields of a histogram, else None."""
    d = page.get("decide") if isinstance(page, dict) else None
    if isinstance(d, dict) and isinstance(d.get("count"), int) and isinstance(d.get("max_us"), int):
        return d
    return None


def pages_in(obj):
    """Every page in a JSON document: an object with a "mode" of 3 or 4 and a decide object
    with count > 0, at any depth."""
    out, stack = [], [obj]
    while stack:
        o = stack.pop()
        if isinstance(o, dict):
            d = decide_of(o)
            if d is not None and o.get("mode") in MODES and d["count"] > 0:
                out.append(o)
            stack.extend(o.values())
        elif isinstance(o, list):
            stack.extend(o)
    return out


def docs_in_file(path):
    """The JSON documents in a file: a .json file whole, any other text file per line."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return []
    if path.endswith(".json"):
        try:
            return [json.loads(text)]
        except ValueError:
            pass
    docs = []
    for line in text.splitlines():
        s = line.strip()
        if s[:1] in ("{", "[") and '"decide"' in s:
            try:
                docs.append(json.loads(s))
            except ValueError:
                continue
    return docs


def check_of(rel):
    """The check a file belongs to: its first two path parts under the run folder
    (<group>/<check>), or the path itself when it has fewer."""
    parts = rel.replace("\\", "/").split("/")
    return "/".join(parts[:2]) if len(parts) > 2 else rel.replace("\\", "/")


def scan_run(run_dir):
    """(b): {mode name: {max_us, check, file, pages}} over every saved page, and
    {skipped: n, files: n, records: [paths of measure records]}."""
    best, info = {}, {"skipped": 0, "files": 0, "records": []}
    for root, dirs, files in os.walk(run_dir):
        dirs.sort()
        for n in sorted(files):
            p = os.path.join(root, n)
            rel = os.path.relpath(p, run_dir)
            if n == OUT_NAME:
                continue
            if n.endswith(".gz") or os.path.getsize(p) > MAX_FILE_BYTES:
                info["skipped"] += 1
                continue
            info["files"] += 1
            docs = docs_in_file(p)
            for doc in docs:
                if isinstance(doc, dict) and doc.get("tool") == "decide_ceiling.py" and n.startswith(RECORD_PREFIX):
                    info["records"].append(p)
                for pg in pages_in(doc):
                    m = MODES[pg["mode"]]
                    v = decide_of(pg)["max_us"]
                    b = best.setdefault(m, {"max_us": -1, "check": None, "file": None, "pages": 0,
                                            "over_limit": 0, "first_over": None, "no_edges": 0})
                    b["pages"] += 1
                    if not pg.get("bucket_edges_us"):
                        b["no_edges"] += 1
                    if v > b["max_us"]:
                        b.update(max_us=v, check=check_of(rel), file=rel.replace("\\", "/"))
                    w = over_limit(decide_of(pg), pg.get("bucket_edges_us"))
                    if w:
                        b["over_limit"] += 1
                        if b["first_over"] is None:
                            b["first_over"] = {"why": w, "check": check_of(rel), "file": rel.replace("\\", "/")}
    return best, info


def bucket_range(edges, i):
    """[lo, hi] of bucket i by the page's edges; the catch-all has hi None."""
    return [0 if i == 0 else edges[i - 1], edges[i] if i < len(edges) else None]


def phase_figure(mode, reads, prev_count=None):
    """(a) for one phase: reads are [{t_req, t_resp, page}] in time order. Returns {mode, verdict,
    why, max_us, count_gain, reads, restarted_at_arm, buckets_gained, top_bucket}."""
    name = MODES[mode]
    pg = [r["page"] for r in reads if isinstance(r.get("page"), dict) and r["page"].get("mode") == mode]
    out = {"mode": name, "reads": len(pg)}
    if not pg:
        out.update(verdict="VOID", why="no page read in %s during the phase" % name)
        return out
    ds = [decide_of(p) for p in pg]
    if any(d is None for d in ds):
        out.update(verdict="FAIL", why="%d of %d %s pages have no decide histogram" % (
            sum(d is None for d in ds), len(ds), name))
        return out
    first, last = ds[0], ds[-1]
    out["count_first"], out["count_last"] = first["count"], last["count"]
    out["count_gain"] = last["count"] - first["count"]
    out["max_us"] = max(d["max_us"] for d in ds)
    out["restarted_at_arm"] = None if prev_count is None else first["count"] < prev_count
    fb, lb = first.get("buckets") or [], last.get("buckets") or []
    gained = [b - a for a, b in zip(fb, lb)] if len(fb) == len(lb) else None
    out["buckets_gained"] = gained
    edges = pg[-1].get("bucket_edges_us") or []
    top = max((i for i, g in enumerate(gained or []) if g > 0), default=None)
    out["top_bucket"] = None if top is None else {"index": top, "range_us": bucket_range(edges, top)}
    over = [w for w in (over_limit(d, p.get("bucket_edges_us")) for d, p in zip(ds, pg)) if w]
    out["over_limit"] = over[:5]
    if out["count_gain"] <= 0:
        out.update(verdict="FAIL", why="decide.count did not rise in %s (%d -> %d over %d reads)" % (
            name, first["count"], last["count"], len(pg)))
    elif over:
        out.update(verdict="FAIL", why="decide over the %d us limit in %s on %d of %d reads: %s (spec 12.3, Q97)" % (
            DECIDE_LIMIT_US, name, len(over), len(pg), over[0]))
    else:
        out.update(verdict="PASS", why="decide.count +%d in %s, max_us %d" % (out["count_gain"], name,
                                                                              out["max_us"]))
    return out


def measure_verdict(phases):
    """(verdict, why) over the phases: VOID if any phase is VOID or missing, FAIL if any FAILs."""
    names = [p.get("mode") for p in phases]
    missing = [m for m in MODES.values() if m not in names]
    if missing:
        return "VOID", "no phase for %s" % ", ".join(missing)
    for v in ("VOID", "FAIL"):
        bad = [p for p in phases if p.get("verdict") == v]
        if bad:
            return v, "; ".join(p["why"] for p in bad)
    return "PASS", "; ".join(p["why"] for p in phases)


def a_figures(records):
    """{mode name: {max_us, check, file}} from the measure records (the largest per mode), and
    whether every record PASSed. records: [(rel path, record dict)]."""
    figs, all_pass = {}, bool(records)
    for rel, rec in records:
        all_pass = all_pass and rec.get("verdict") == "PASS"
        for ph in rec.get("phases") or []:
            if ph.get("verdict") != "PASS" or not isinstance(ph.get("max_us"), int):
                continue
            m = ph["mode"]
            if m not in figs or ph["max_us"] > figs[m]["max_us"]:
                figs[m] = {"max_us": ph["max_us"], "check": check_of(rel), "file": rel.replace("\\", "/")}
    return figs, all_pass


def ceiling(a, b):
    """Per mode: the larger of (a) and (b), naming which and the check; (a) wins a tie, as the
    check made for the figure."""
    out = {}
    for m in MODES.values():
        fa, fb = a.get(m), b.get(m)
        row = {"a": fa, "b": fb}
        pick = None
        if fa and (not fb or fa["max_us"] >= fb["max_us"]):
            pick = ("a", fa)
        elif fb:
            pick = ("b", fb)
        if pick:
            row.update(ceiling_us=pick[1]["max_us"], source=pick[0], check=pick[1]["check"], file=pick[1]["file"])
        else:
            row.update(ceiling_us=None, source=None, check=None, file=None)
        out[m] = row
    return out


def collect(run_dir, out_dir):
    best, info = scan_run(run_dir)
    recs = []
    for p in info["records"]:
        try:
            recs.append((os.path.relpath(p, run_dir), json.load(open(p, encoding="utf-8"))))
        except ValueError:
            continue
    figs, all_pass = a_figures(recs)
    ceil = ceiling(figs, best)
    # "ceiling" keeps its name in the file; since Q97 (2026-12-15) it is the run's decide max per mode,
    # a reference only, and the verdict is the fixed limit, over every page the run saved
    over = {m: best[m]["first_over"] for m in MODES.values() if best.get(m) and best[m]["over_limit"]}
    res = {"tool": "decide_ceiling.py collect", "run_dir": os.path.abspath(run_dir), "files_read": info["files"],
           "files_skipped": info["skipped"], "measure_records": [r for r, _ in recs], "measure_all_pass": all_pass,
           "ceiling": ceil, "reference_only": True, "limit_us": DECIDE_LIMIT_US,
           "pages_over_limit": {m: best[m]["over_limit"] for m in MODES.values() if best.get(m)},
           "pages": {m: best[m]["pages"] for m in MODES.values() if best.get(m)},
           "pages_without_edges": {m: best[m]["no_edges"] for m in MODES.values() if best.get(m)}}
    if not recs:
        # an analysis of nothing is not a result: nothing written
        print("NO-INPUT: no decide_ceiling measure record in %s (nothing written)" % run_dir)
        return 2
    if over:
        res["verdict"] = "FAIL"
        res["why"] = "decide over the %d us limit (spec 12.3, Q97): %s" % (DECIDE_LIMIT_US, "; ".join(
            "%s %d page(s), first %s in %s" % (m, best[m]["over_limit"], w["why"], w["check"]) for m, w in over.items()))
        rc = 1
    elif not all_pass or any(ceil[m]["a"] is None for m in MODES.values()):
        res["verdict"] = "FAIL"
        res["why"] = "the measure check did not give %s a figure" % " and ".join(
            m for m in MODES.values() if ceil[m]["a"] is None) if any(
            ceil[m]["a"] is None for m in MODES.values()) else "a measure record did not PASS"
        rc = 1
    else:
        res["verdict"], res["why"] = "PASS", "both modes measured, every page at or below the %d us limit" % (
            DECIDE_LIMIT_US)
        rc = 0
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, OUT_NAME), "w", encoding="ascii") as fh:
        json.dump(res, fh, indent=1)
    for m in MODES.values():
        r = ceil[m]
        print("%-8s decide max %s us (reference; limit %d us), from (%s) %s; (a) %s, (b) %s; pages over the limit %s; "
              "pages %s, %s of them without bucket edges (judged on max_us)" % (
                  m, r["ceiling_us"], DECIDE_LIMIT_US, r["source"], r["check"], (r["a"] or {}).get("max_us"),
                  (r["b"] or {}).get("max_us"), (best.get(m) or {}).get("over_limit", 0),
                  (best.get(m) or {}).get("pages", 0), (best.get(m) or {}).get("no_edges", 0)))
    print("files read %d, skipped %d (.gz or over 64 MB); measure records %d" % (
        info["files"], info["skipped"], len(recs)))
    print("VERDICT %s: %s" % (res["verdict"], res["why"]))
    return rc


# ------------------------------------------------------------------ bench parts

def read_page(timeout=3.0):
    import lowid_flood_skip_bench as LF
    t0 = time.time()
    try:
        p, _ = json.JSONDecoder().raw_decode(LF.dev_get("/gen_inhibit", timeout=timeout).lstrip())
        r = {"t_req": t0, "t_resp": time.time(), "page": p}
    except Exception as e:      # noqa: BLE001  recorded; a phase with no page read is VOID
        r = {"t_req": t0, "t_resp": time.time(), "error": "%s: %s" % (type(e).__name__, e)}
    return r


def post_mode(mode):
    import lowid_flood_skip_bench as LF
    try:
        return LF.dev_post("/gen_inhibit_set?mode=%d" % mode, timeout=3.0)
    except Exception as e:      # noqa: BLE001  recorded; the page decides
        return "%s: %s" % (type(e).__name__, e)


def wait_for(log, pred, timeout):
    t_end = time.time() + timeout
    while time.time() < t_end:
        r = log(read_page())
        if isinstance(r.get("page"), dict) and pred(r["page"]):
            return r
        time.sleep(0.2)
    return None


def run_phase(mode, seconds, period, log):
    """POST the mode, wait for live, read every period s for seconds, POST mode 0."""
    ph = {"mode_value": mode, "arm_reply": post_mode(mode), "arm_posted": time.time()}
    live = wait_for(log, lambda p: p.get("mode") == mode and p.get("inhibit_live"), LIVE_TIMEOUT_S)
    ph["live_after_s"] = None if live is None else round(live["t_resp"] - ph["arm_posted"], 2)
    reads = []
    if live is not None:
        reads.append(live)
        t_end = time.time() + seconds
        while time.time() < t_end:
            time.sleep(period)
            reads.append(log(read_page()))
    ph["off_reply"] = post_mode(0)
    off = wait_for(log, lambda p: p.get("mode") == 0, OFF_TIMEOUT_S)
    ph["mode0_read"] = off is not None
    return ph, reads


def measure(a):
    import gi_wifi as GW
    import lowid_flood_skip_bench as LF
    import q29_wrong_timing as Q
    GW.core_pin().use_bench()
    try:
        cfg = GW.from_env()
    except GW.Refused as e:
        print("REFUSED: the page is read over the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    stamp = time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "%s%s.json" % (RECORD_PREFIX, stamp))
    ppath = os.path.join(a.out, "%s%s_pages.jsonl" % (RECORD_PREFIX, stamp))
    pages = open(ppath, "x", encoding="ascii", errors="replace")

    def log(r):
        pages.write(json.dumps(r) + "\n")
        pages.flush()
        return r

    rec = {"when": stamp, "tool": "decide_ceiling.py", "args": vars(a), "pages_file": os.path.basename(ppath)}
    first = None
    for _ in range(3):
        first = log(read_page())
        if isinstance(first.get("page"), dict):
            break
        GW.select(cfg)
    p = first.get("page") if first else None
    if not isinstance(p, dict) or p.get("mode") != 0:
        pages.close()
        print("REFUSED: the WiCAN must answer in mode 0; read %s" % ((p or {}).get("mode") if p else first))
        return 2
    rec["elf_sha256"] = (p.get("elf_sha256") or "").lower()
    stim = LF.build_stimulus()
    rec["stimulus"] = "lowid_flood_skip_bench.build_stimulus (vtrux_20260719_190019_T4 interlock slice, looped)"
    snd = Q.Sender(160, stim)
    rec["replay_start"] = time.time()
    snd.start()
    time.sleep(2.0)
    phases, prev = [], None
    try:
        for mode in (3, 4):
            ph, reads = run_phase(mode, a.seconds, a.period, log)
            fig = phase_figure(mode, reads, prev)
            fig.update(ph)
            phases.append(fig)
            prev = fig.get("count_last", prev)
            print("%s: live after %s s, %s" % (MODES[mode], ph["live_after_s"], fig["why"]), flush=True)
    finally:
        rec["replay_end"] = time.time()
        post_mode(0)
        rec["sender"] = snd.close()
        rec["sender_errs"] = snd.errs
        pages.close()
    rec["phases"] = phases
    rec["verdict"], rec["why"] = measure_verdict(phases)
    with open(path, "x", encoding="ascii", errors="replace") as fh:
        json.dump(rec, fh, indent=1)
    print("VERDICT %s: %s" % (rec["verdict"], rec["why"]))
    print("wrote", path)
    return {"PASS": 0, "FAIL": 1}.get(rec["verdict"], 2)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("measure")
    m.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    m.add_argument("--seconds", type=float, default=600.0)
    m.add_argument("--period", type=float, default=5.0)
    c = sub.add_parser("collect")
    c.add_argument("run_dir")
    c.add_argument("--out", default=os.environ.get("GI_OUT"))
    a = ap.parse_args(argv)
    if not a.out:
        print("REFUSED: give --out or %s" % ("GI_RUNS_DIR" if a.cmd == "measure" else "GI_OUT"))
        return 2
    if a.cmd == "measure":
        return measure(a)
    if not os.path.isdir(a.run_dir):
        print("REFUSED: no run folder %s" % a.run_dir)
        return 2
    return collect(a.run_dir, a.out)


if __name__ == "__main__":
    sys.exit(main())
