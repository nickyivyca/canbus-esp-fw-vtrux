#!/usr/bin/env python3
"""Test of decide_ceiling.py's analysis (no bench): (a)'s phase figure and verdict from made-up
page reads, (b)'s scan over a made-up run folder, and the ceiling per mode. Gen-inhibit tester,
2026-12-12.

    python3.13 -B test_decide_ceiling.py [--mutants]
--mutants: mutants of decide_ceiling.py, each in a copy in the worktree's scratch/; each must make
a check fail.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import decide_ceiling as D   # noqa: E402
import gi_paths              # noqa: E402

FAILS = []
EDGES = [50, 100, 200, 400, 800, 1600, 3200, 6400, 12800]


def check(name, ok, detail=""):
    print("  %s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %s" % (detail,)))
    if not ok:
        FAILS.append(name)


def hist(count, max_us, buckets=None):
    b = buckets if buckets is not None else [count] + [0] * 9
    return {"count": count, "min_us": 1 if count else 0, "max_us": max_us, "mean_us": max_us // 2 if count else 0,
            "buckets": b}


def page(mode, count, max_us, buckets=None, live=True, decide=True):
    p = {"mode": mode, "inhibit_live": live, "rx_gap": hist(count + 5, 20000), "bucket_edges_us": EDGES}
    if decide:
        p["decide"] = hist(count, max_us, buckets)
    return p


def rd(p, t=0.0):
    return {"t_req": t, "t_resp": t + 0.05, "page": p}


def test_phase():
    print("phase_figure (a)")
    reads = [rd(page(3, 10, 30, [10] + [0] * 9)), rd(page(3, 500, 140, [480, 15, 5] + [0] * 7)),
             rd(page(3, 1000, 120, [960, 30, 10] + [0] * 7))]
    f = D.phase_figure(3, reads, prev_count=2000)
    check("a rising count PASSes", f["verdict"] == "PASS", f)
    check("the figure is the largest max_us read in the phase, not the last", f.get("max_us") == 140, f)
    check("count gain from the first read to the last", f.get("count_gain") == 990, f)
    check("a count at the arm below the previous phase's end: restarted", f.get("restarted_at_arm") is True, f)
    check("buckets gained", f.get("buckets_gained") == [950, 30, 10] + [0] * 7, f)
    check("top bucket gained is 2, 100..200 us", f.get("top_bucket") == {"index": 2, "range_us": [100, 200]}, f)
    f2 = D.phase_figure(3, reads, prev_count=5)
    check("a count at the arm above the previous phase's end: not restarted", f2.get("restarted_at_arm") is False, f2)
    f3 = D.phase_figure(4, [rd(page(4, 7, 30)), rd(page(4, 7, 30))])
    check("a count that does not rise FAILs", f3["verdict"] == "FAIL", f3)
    f4 = D.phase_figure(4, [rd(page(4, 7, 30)), rd(page(4, 9, 30, decide=False))])
    check("a page without decide FAILs", f4["verdict"] == "FAIL", f4)
    f5 = D.phase_figure(4, [rd(page(3, 7, 30)), {"t_req": 0, "t_resp": 1, "error": "timeout"}])
    check("no page read in the phase's own mode is VOID", f5["verdict"] == "VOID", f5)
    f6 = D.phase_figure(4, [rd(page(4, 1, 30)), rd(page(3, 99, 9000)), rd(page(4, 5, 60))])
    check("a page of another mode does not give the figure", f6.get("max_us") == 60, f6)
    top = D.phase_figure(4, [rd(page(4, 0, 0, [0] * 10)), rd(page(4, 3, 20000, [0] * 9 + [3]))])
    check("the catch-all's range has no top", top.get("top_bucket") == {"index": 9, "range_us": [12800, None]}, top)


def test_limit():
    """Spec 12.3 "The decide limit" (user, 2026-12-15, Q97): max at or below 1600 us in INHIBIT and
    PASSIVE; 1600 is a bucket edge (EDGES[5]), so bucket 6 runs from 1600 and bucket 7 from 3200."""
    print("the 1600 us limit (Q97)")
    check("the limit is 1600 us", D.DECIDE_LIMIT_US == 1600, D.DECIDE_LIMIT_US)
    at = D.phase_figure(3, [rd(page(3, 1, 100)), rd(page(3, 9, 1600, [5, 0, 0, 0, 0, 0, 4, 0, 0, 0]))])
    check("max 1600 us, in the bucket from 1600: PASS (at the limit)", at["verdict"] == "PASS", at)
    over = D.phase_figure(4, [rd(page(4, 1, 100)), rd(page(4, 9, 1601, [5, 0, 0, 0, 0, 0, 4, 0, 0, 0]))])
    check("max 1601 us in PASSIVE: FAIL, naming the limit", over["verdict"] == "FAIL" and "1600 us limit" in over["why"],
          over)
    over_i = D.phase_figure(3, [rd(page(3, 1, 100)), rd(page(3, 9, 1601))])
    check("max 1601 us in INHIBIT: FAIL", over_i["verdict"] == "FAIL", over_i)
    early = D.phase_figure(3, [rd(page(3, 1, 1700)), rd(page(3, 9, 1500))])
    check("over the limit on an early read only: FAIL", early["verdict"] == "FAIL", early)
    bucket = D.phase_figure(3, [rd(page(3, 1, 100)), rd(page(3, 9, 1500, [5, 0, 0, 0, 0, 0, 0, 4, 0, 0]))])
    check("a count in the bucket from 3200 with max read 1500: FAIL (the bucket shows it)",
          bucket["verdict"] == "FAIL" and "bucket" in bucket["why"], bucket)
    check("over_limit: a decide under the limit gives None",
          D.over_limit({"count": 3, "max_us": 1200, "buckets": [3] + [0] * 9}, EDGES) is None)


def test_verdict():
    print("measure_verdict")
    ok = {"mode": "INHIBIT", "verdict": "PASS", "why": "i"}
    okp = {"mode": "PASSIVE", "verdict": "PASS", "why": "p"}
    check("both PASS: PASS", D.measure_verdict([ok, okp])[0] == "PASS")
    check("one FAIL: FAIL", D.measure_verdict([ok, dict(okp, verdict="FAIL")])[0] == "FAIL")
    check("one VOID: VOID", D.measure_verdict([dict(ok, verdict="VOID"), dict(okp, verdict="FAIL")])[0] == "VOID")
    check("PASSIVE missing: VOID", D.measure_verdict([ok])[0] == "VOID")


def write(path, obj, lines=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        if lines:
            for o in obj:
                fh.write(json.dumps(o) + "\n")
        else:
            json.dump(obj, fh, indent=1)


def make_run(base, a_inhibit=200, a_passive=150, a_verdict="PASS", with_record=True, passive_phase=True):
    run = os.path.join(base, "run")
    # (a)'s record and its pages
    phases = [{"mode": "INHIBIT", "verdict": "PASS", "max_us": a_inhibit, "why": "x"}]
    if passive_phase:
        phases.append({"mode": "PASSIVE", "verdict": "PASS", "max_us": a_passive, "why": "x"})
    if with_record:
        write(os.path.join(run, "man_app", "DECIDE", "decide_ceiling_20261212T100000.json"),
              {"tool": "decide_ceiling.py", "verdict": a_verdict, "phases": phases})
        write(os.path.join(run, "man_app", "DECIDE", "decide_ceiling_20261212T100000_pages.jsonl"),
              [rd(page(3, 10, a_inhibit)), rd(page(4, 10, a_passive))], lines=True)
    # (b): an earlier check (it sorts first) with a smaller INHIBIT figure, so the largest is not the first
    write(os.path.join(run, "man_app", "A0", "early.json"), {"page": page(3, 4, 100)})
    # (b): a record that nests pages under samples, at a higher INHIBIT max (a check under load)
    write(os.path.join(run, "man_app", "B20", "interlock_x.json"),
          {"tool": "interlock_bench.py", "samples": [[1.0, page(3, 50, 900)], [2.0, page(0, 5, 99999)],
                                                    [3.0, page(4, 0, 77777)]]})
    # a jsonl of full pages, PASSIVE lower than (a)
    write(os.path.join(run, "man_held", "B13", "passive_pages.jsonl"),
          [{"t_req": 1, "page": page(4, 9, 120)}, {"t_req": 2, "error": "timeout"}], lines=True)
    # a text log with one JSON line and noise
    os.makedirs(os.path.join(run, "rt", "B12"), exist_ok=True)
    with open(os.path.join(run, "rt", "B12", "check.log"), "w") as fh:
        fh.write("noise line\n" + json.dumps(page(4, 3, 130)) + "\n{not json \"decide\"\n")
    # skipped: a .gz with a huge figure in it
    with open(os.path.join(run, "rt", "B12", "w.json.gz"), "w") as fh:
        fh.write(json.dumps(page(3, 1, 999999)))
    return run


def test_scan_and_collect(base):
    print("scan_run (b), a_figures, ceiling, collect")
    run = make_run(base)
    best, info = D.scan_run(run)
    check("(b) INHIBIT max is B20's 900 us", best.get("INHIBIT", {}).get("max_us") == 900, best)
    check("(b) names the check of the figure", best.get("INHIBIT", {}).get("check") == "man_app/B20", best)
    check("(b) PASSIVE max is (a)'s pages' 150 us", best.get("PASSIVE", {}).get("max_us") == 150, best)
    check("a mode-0 page does not count", all(b["max_us"] != 99999 for b in best.values()), best)
    check("a count-0 decide does not count", all(b["max_us"] != 77777 for b in best.values()), best)
    check("a .gz file is skipped and counted", info["skipped"] == 1 and all(b["max_us"] != 999999
                                                                           for b in best.values()), info)
    check("a JSON line in a text log is read", best.get("PASSIVE", {}).get("pages", 0) >= 3, best)
    check("the measure record is found", len(info["records"]) == 1, info)
    out = os.path.join(base, "out")
    rc = D.collect(run, out)
    res = json.load(open(os.path.join(out, D.OUT_NAME)))
    ci, cp = res["ceiling"]["INHIBIT"], res["ceiling"]["PASSIVE"]
    check("collect PASS: exit 0", rc == 0 and res["verdict"] == "PASS", res)
    check("INHIBIT ceiling is (b)'s 900 from man_app/B20", (ci["ceiling_us"], ci["source"], ci["check"]) ==
          (900, "b", "man_app/B20"), ci)
    check("PASSIVE ceiling is (a)'s 150 (a wins a tie)", (cp["ceiling_us"], cp["source"], cp["check"]) ==
          (150, "a", "man_app/DECIDE"), cp)
    check("both figures are kept beside the ceiling", (ci.get("a") or {}).get("max_us") == 200 and
          (ci.get("b") or {}).get("max_us") == 900, ci)
    # a second collect over the same run does not read its own output
    own = os.path.join(run, "decide_ceiling", "CEIL")
    rc2 = D.collect(run, own)
    n2 = json.load(open(os.path.join(own, D.OUT_NAME)))["files_read"]
    rc3 = D.collect(run, own)
    n3 = json.load(open(os.path.join(own, D.OUT_NAME)))["files_read"]
    check("collect skips its own output", rc2 == rc3 == 0 and n2 == n3 == 6, (n2, n3))
    gi_paths.remove_tree(run)
    run = make_run(base, a_passive=1000)
    D.collect(run, out)
    res = json.load(open(os.path.join(out, D.OUT_NAME)))
    check("(a) larger than (b): the ceiling is (a)'s", res["ceiling"]["PASSIVE"]["ceiling_us"] == 1000 and
          res["ceiling"]["PASSIVE"]["source"] == "a", res["ceiling"]["PASSIVE"])
    gi_paths.remove_tree(run)
    run = make_run(base, passive_phase=False)
    rc = D.collect(run, out)
    res = json.load(open(os.path.join(out, D.OUT_NAME)))
    check("(a) gave PASSIVE no figure: FAIL, exit 1, though (b) has one", rc == 1 and res["verdict"] == "FAIL"
          and res["ceiling"]["PASSIVE"]["source"] == "b", res)
    gi_paths.remove_tree(run)
    run = make_run(base, a_verdict="FAIL")
    rc = D.collect(run, out)
    check("a measure record that did not PASS: exit 1", rc == 1)
    gi_paths.remove_tree(run)
    run = make_run(base, with_record=False)
    gi_paths.remove_tree(out)
    rc = D.collect(run, out)
    check("no measure record: exit 2, nothing written", rc == 2 and not os.path.exists(os.path.join(out, D.OUT_NAME)))
    gi_paths.remove_tree(run)
    figs, ok = D.a_figures([("g/c/x.json", {"verdict": "PASS", "phases": [
        {"mode": "INHIBIT", "verdict": "PASS", "max_us": 10}, {"mode": "INHIBIT", "verdict": "FAIL", "max_us": 99}]}),
        ("g/d/y.json", {"verdict": "PASS", "phases": [{"mode": "INHIBIT", "verdict": "PASS", "max_us": 40}]})])
    check("a_figures: the largest PASS phase per mode, a FAIL phase ignored", figs["INHIBIT"]["max_us"] == 40 and
          figs["INHIBIT"]["check"] == "g/d" and ok, figs)
    # Q97 (2026-12-15): a page over the 1600 us limit anywhere in the run FAILs collect, naming the check
    run = make_run(base)
    write(os.path.join(run, "man_held", "B10", "late.json"), {"page": page(4, 6, 1700)})
    rc = D.collect(run, out)
    res = json.load(open(os.path.join(out, D.OUT_NAME)))
    check("collect: a PASSIVE page at 1700 us in man_held/B10: FAIL, exit 1, naming it", rc == 1
          and res["verdict"] == "FAIL" and "man_held/B10" in res["why"] and "1600 us limit" in res["why"]
          and res["pages_over_limit"].get("PASSIVE") == 1 and res["pages_over_limit"].get("INHIBIT") == 0, res)
    check("collect: the run's max kept as a reference, with the limit", res.get("reference_only") is True
          and res.get("limit_us") == 1600 and res["ceiling"]["PASSIVE"]["ceiling_us"] == 1700, res)
    gi_paths.remove_tree(run)


def test_no_edges(base):
    """A page saved without bucket_edges_us (the samplers keep a subset of the page's fields; bench
    run 1fe2, 2026-12-17: B20, B28, FC, HOLD, FCforce and B5_B8 pages) is judged on its max_us alone.
    Each call is guarded: a crash is a FAIL here, so a mutant that brings the crash back is killed."""
    print("pages without bucket edges (run 1fe2's CEIL)")
    over_b = [5, 0, 0, 0, 0, 0, 0, 4, 0, 0]     # 4 in bucket 7 (from 3200 by EDGES)

    def call(name, fn, want):
        try:
            got = fn()
        except Exception as e:      # noqa: BLE001  a crash is this check's FAIL
            check(name, False, "%s: %s" % (type(e).__name__, e))
            return
        check(name, want(got), got)
    call("over_limit, no edges, max 1500 with a count in bucket 7: None (max_us judges)",
         lambda: D.over_limit({"count": 9, "max_us": 1500, "buckets": over_b}, None), lambda g: g is None)
    call("over_limit, edges [], max 1500: None",
         lambda: D.over_limit({"count": 9, "max_us": 1500, "buckets": over_b}, []), lambda g: g is None)
    call("over_limit, no edges, max 1700: over, by max_us",
         lambda: D.over_limit({"count": 9, "max_us": 1700, "buckets": over_b}, None),
         lambda g: g == "max_us 1700 over 1600")
    call("over_limit, edges for buckets 0-3 only, a count in bucket 7: None",
         lambda: D.over_limit({"count": 9, "max_us": 1500, "buckets": over_b}, EDGES[:3]), lambda g: g is None)
    call("over_limit, edges up to bucket 7's lower edge (3200): the bucket shows it",
         lambda: D.over_limit({"count": 9, "max_us": 1500, "buckets": over_b}, EDGES[:7]),
         lambda g: g is not None and "bucket from 3200" in g)

    def bare(p):
        return {k: v for k, v in p.items() if k != "bucket_edges_us"}
    run = make_run(base)
    try:
        write(os.path.join(run, "man_app", "B28", "disarm.json"), {"samples": [[1.0, bare(page(3, 8, 1364))]]})
        out = os.path.join(base, "out_noedges")

        def collect():
            rc = D.collect(run, out)
            return rc, json.load(open(os.path.join(out, D.OUT_NAME)))
        call("collect over a run with a page without edges, max 1364: PASS, exit 0, the page counted",
             collect, lambda g: g[0] == 0 and g[1]["verdict"] == "PASS"
             and g[1]["pages_without_edges"].get("INHIBIT") == 1
             and g[1]["ceiling"]["INHIBIT"]["ceiling_us"] == 1364)
        write(os.path.join(run, "man_app", "HOLD", "hold.json"), {"samples": [[1.0, bare(page(3, 8, 1650))]]})
        call("collect: a page without edges at 1650 us in man_app/HOLD: FAIL, exit 1, naming it", collect,
             lambda g: g[0] == 1 and g[1]["verdict"] == "FAIL" and "man_app/HOLD" in g[1]["why"]
             and g[1]["pages_without_edges"].get("INHIBIT") == 2)
    finally:
        gi_paths.remove_tree(run)


def test_samplers():
    """(b) is run-wide only if the page samples the run's checks save keep decide beside mode (the
    gen-inhibit reviewer, 2026-12-12): each sampler's sample of a page, made as that sampler makes it,
    must be a page to pages_in()."""
    print("the samplers keep decide (b)")
    import importlib.util

    def load(name):
        """The module from this test's own folder, by its path: bench modules put their folder first on
        sys.path when imported, so a plain import in a mutant's copy finds this folder's file instead."""
        spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                                         name + ".py"))
        m = importlib.util.module_from_spec(spec)
        sys.modules[name] = m
        spec.loader.exec_module(m)
        return m
    import lowid_flood_skip_bench as LF
    here = set(os.listdir(os.path.dirname(os.path.abspath(__file__))))
    mods = {n: (load(n) if n + ".py" in here else __import__(n))
            for n in ("brownout_sag", "interlock_bench", "q29_wrong_timing", "x2_jam_cases")}
    BO, IB, Q, XJ = (mods[n] for n in ("brownout_sag", "interlock_bench", "q29_wrong_timing", "x2_jam_cases"))
    p = page(3, 5, 321)
    p.update(drv={}, sched={})
    samples = {
        "brownout_sag.Poller": {k: p.get(k) for k in BO.PAGE_FIELDS},
        "interlock_bench.Poller": {k: p.get(k) for k in IB.PAGE_FIELDS},
        "q29_wrong_timing.Poller": dict(LF.snap(p), **{k: p.get(k) for k in Q.PAGE_FIELDS}),
        "x2_jam_cases.snapx": XJ.snapx(p),
    }
    for name, s in samples.items():
        got = D.pages_in([1.0, s])
        check("%s's sample is a page to (b), decide max 321" % name,
              len(got) == 1 and D.decide_of(got[0])["max_us"] == 321, s)


def main():
    base = gi_paths.scratch("decide_ceiling_test", start=HERE)
    try:
        test_phase()
        test_limit()
        test_verdict()
        test_scan_and_collect(base)
        test_no_edges(base)
        test_samplers()
    finally:
        gi_paths.remove_tree(base)
    print("%d FAIL" % len(FAILS) if FAILS else "all ok")
    return 1 if FAILS else 0


MUTANTS = [
    ("the figure is the last read, not the largest", '    out["max_us"] = max(d["max_us"] for d in ds)',
     '    out["max_us"] = ds[-1]["max_us"]'),
    ("a count that does not rise passes", '    if out["count_gain"] <= 0:', '    if out["count_gain"] < 0:'),
    ("a page of another mode counts in the phase",
     '    pg = [r["page"] for r in reads if isinstance(r.get("page"), dict) and r["page"].get("mode") == mode]',
     '    pg = [r["page"] for r in reads if isinstance(r.get("page"), dict)]'),
    ("a page without decide is not a FAIL", '        out.update(verdict="FAIL", why="%d of %d %s pages have no decide',
     '        out.update(verdict="PASS", why="%d of %d %s pages have no decide'),
    ("restart test inverted", '    out["restarted_at_arm"] = None if prev_count is None else first["count"] < prev_count',
     '    out["restarted_at_arm"] = None if prev_count is None else first["count"] > prev_count'),
    ("FAIL read before VOID", '    for v in ("VOID", "FAIL"):', '    for v in ("FAIL", "VOID"):'),
    ("a missing phase not VOID", '    missing = [m for m in MODES.values() if m not in names]', '    missing = []'),
    ("(b) puts every page under INHIBIT", '                    m = MODES[pg["mode"]]', '                    m = MODES[3]'),
    ("(b) counts a count-0 decide", '            if d is not None and o.get("mode") in MODES and d["count"] > 0:',
     '            if d is not None and o.get("mode") in MODES:'),
    ("(b) does not walk into nested values", "            stack.extend(o.values())", "            pass"),
    ("(b) does not walk into lists", "            stack.extend(o)", "            pass"),
    ("(b) reads .gz files", '            if n.endswith(".gz") or os.path.getsize(p) > MAX_FILE_BYTES:',
     '            if os.path.getsize(p) > MAX_FILE_BYTES:'),
    ("(b) reads no text lines", "        if s[:1] in (\"{\", \"[\") and '\"decide\"' in s:", "        if False:"),
    ("(b) keeps the first page, not the largest", "                    if v > b[\"max_us\"]:",
     "                    if b[\"check\"] is None:"),
    ("check named by one part", '    return "/".join(parts[:2]) if len(parts) > 2 else rel.replace("\\\\", "/")',
     '    return "/".join(parts[:1]) if len(parts) > 2 else rel.replace("\\\\", "/")'),
    ("collect reads its own output", "            if n == OUT_NAME:\n                continue\n", ""),
    ("the ceiling is (a) whenever it exists", '        if fa and (not fb or fa["max_us"] >= fb["max_us"]):',
     "        if fa:"),
    ("the ceiling is the smaller", '        if fa and (not fb or fa["max_us"] >= fb["max_us"]):',
     '        if fa and (not fb or fa["max_us"] <= fb["max_us"]):'),
    ("a_figures takes a FAIL phase", '            if ph.get("verdict") != "PASS" or not isinstance(ph.get("max_us"), int):',
     '            if not isinstance(ph.get("max_us"), int):'),
    ("a_figures keeps the first record's figure", '            if m not in figs or ph["max_us"] > figs[m]["max_us"]:',
     "            if m not in figs:"),
    ("a measure record that FAILed passes", '        all_pass = all_pass and rec.get("verdict") == "PASS"', "        pass"),
    ("(a) missing a mode passes", '    elif not all_pass or any(ceil[m]["a"] is None for m in MODES.values()):',
     "    elif not all_pass:"),
    ("no record is not exit 2", "        return 2\n    if over:", "        pass\n    if over:"),
    # Q97 (2026-12-15): the 1600 us limit
    ("the limit 1700 us", "DECIDE_LIMIT_US = 1600", "DECIDE_LIMIT_US = 1700"),
    ("a max at the limit fails", '    if d["max_us"] > DECIDE_LIMIT_US:', '    if d["max_us"] >= DECIDE_LIMIT_US:'),
    ("the buckets not read", "        if n and isinstance(lo, (int, float)) and lo > DECIDE_LIMIT_US:",
     "        if False:"),
    ("the bucket from the limit itself counts over", "        if n and isinstance(lo, (int, float)) and lo > DECIDE_LIMIT_US:",
     "        if n and isinstance(lo, (int, float)) and lo >= DECIDE_LIMIT_US:"),
    ("measure: only the last read judged", "    over = [w for w in (over_limit(d, p.get(\"bucket_edges_us\")) for d, p in zip(ds, pg)) if w]",
     "    over = [w for w in [over_limit(ds[-1], pg[-1].get(\"bucket_edges_us\"))] if w]"),
    ("measure: the limit not judged", "    elif over:\n        out.update(verdict=\"FAIL\"", "    elif False:\n        out.update(verdict=\"FAIL\""),
    ("collect: the limit not judged", "    if over:\n        res[\"verdict\"] = \"FAIL\"", "    if False:\n        res[\"verdict\"] = \"FAIL\""),
    # 2026-12-17 (bench run 1fe2's CEIL): pages saved without bucket_edges_us
    ("no edges: the guard removed (run 1fe2's crash)", "        if i > len(edges):\n            break\n", ""),
    ("no edges: the guard stops one bucket early", "        if i > len(edges):", "        if i >= len(edges):"),
    ("no edges: such pages not counted", '                        b["no_edges"] += 1', "                        pass"),
]


# The samplers (2026-12-12): decide left out of each field list. (name, file, old, new)
SAMPLER_MUTANTS = [
    ("brownout_sag keeps no decide", "brownout_sag.py", '"elf_sha256", "bus_on", "decide")', '"elf_sha256", "bus_on")'),
    # re-anchored 2026-12-17: 623ad2e4 (2026-12-16) added "hold" after "decide", so the old edit matched 0 times
    ("interlock_bench keeps no decide", "interlock_bench.py",
     '               "decide",   # 2026-12-12: for decide_ceiling.py collect (ruling (c): run-wide)\n', ""),
    ("q29_wrong_timing keeps no decide", "q29_wrong_timing.py", '"would_tx",\n               "decide")', '"would_tx")'),
    # re-anchored 2026-12-17: err_n, err_age_ms and err_burst follow "decide" in EXTRA_FIELDS now
    ("x2_jam_cases keeps no decide", "x2_jam_cases.py",
     '                "decide",   # 2026-12-12: for decide_ceiling.py collect (ruling (c): run-wide)\n', ""),
]


def mutants():
    base = gi_paths.scratch("decide_ceiling_mutants", start=HERE)
    killed = 0
    try:
        src = open(os.path.join(HERE, "decide_ceiling.py"), encoding="utf-8").read()
        for name, f, old, new in SAMPLER_MUTANTS:
            s = open(os.path.join(HERE, f), encoding="utf-8").read()
            if s.count(old) != 1:
                print("ERROR    %s: the edit matched %d times" % (name, s.count(old)))
                continue
            d = os.path.join(base, "m")
            if os.path.isdir(d):
                gi_paths.remove_tree(d)
            os.makedirs(d)
            shutil.copy2(os.path.join(HERE, "test_decide_ceiling.py"), d)
            shutil.copy2(os.path.join(HERE, "decide_ceiling.py"), d)
            open(os.path.join(d, f), "w", encoding="utf-8").write(s.replace(old, new))
            r = subprocess.run([sys.executable, "-B", "test_decide_ceiling.py"], cwd=d, capture_output=True,
                               text=True, env=dict(os.environ, PYTHONPATH=HERE))
            k = r.returncode != 0 and "Traceback" not in r.stderr
            killed += k
            print("%s %s" % ("killed  " if k else "SURVIVED", name))
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("ERROR    %s: the edit matched %d times" % (name, src.count(old)))
                continue
            d = os.path.join(base, "m")
            if os.path.isdir(d):
                gi_paths.remove_tree(d)
            os.makedirs(d)
            shutil.copy2(os.path.join(HERE, "test_decide_ceiling.py"), d)
            open(os.path.join(d, "decide_ceiling.py"), "w", encoding="utf-8").write(src.replace(old, new))
            # the copy's folder first (the mutant), then this folder for what it imports
            r = subprocess.run([sys.executable, "-B", "test_decide_ceiling.py"], cwd=d, capture_output=True,
                               text=True, env=dict(os.environ, PYTHONPATH=HERE))
            k = r.returncode != 0 and "Traceback" not in r.stderr
            killed += k
            print("%s %s" % ("killed  " if k else "SURVIVED", name))
        n = len(MUTANTS) + len(SAMPLER_MUTANTS)
        print("%d of %d killed" % (killed, n))
    finally:
        gi_paths.remove_tree(base)
    return 0 if killed == n else 1


if __name__ == "__main__":
    sys.exit(mutants() if "--mutants" in sys.argv else main())
