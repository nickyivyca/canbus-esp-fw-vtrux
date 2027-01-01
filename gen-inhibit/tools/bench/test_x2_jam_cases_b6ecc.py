#!/usr/bin/env python3
"""Test x2_jam_cases.py's B6-investigation additions (2026-10-20): judged_errs,
threshold_refusal, identity (from /gen_inhibit, never /check_status), ecc_entry, and
case_threshold run end to end with stubs for the bench (arm_live, the reset, the
witness, /gi_ecc). Synthetic, no hardware.

    py -3.14 -B gen-inhibit/tools/bench/test_x2_jam_cases_b6ecc.py
    py -3.14 -B gen-inhibit/tools/bench/test_x2_jam_cases_b6ecc.py --mutants

The reviewer's plan: 29 pulses at 1000 ms in one PULSES command (the jammer's limit
is n x interval + 100 ms <= 30 s), trip 6 judged on the first 10 as B6 does, every
pulse recorded, /gi_ecc read after each arm with a reset before each. Gen-inhibit tester.
"""
import argparse
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_gi_ecc as TG                                        # noqa: E402
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)

T6 = "error-frame rate exceeded"
FAILS = []
SHA = "ab" * 32


def check(name, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else "  -- %r" % (detail,)))
    if not ok:
        FAILS.append(name)


def load(path):
    spec = importlib.util.spec_from_file_location("x2_jam_cases_under_test", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ns(**k):
    d = dict(n=29, judge_first=10, ecc=True, reset_wican=True, interval_ms=1000, lead_s=5.0,
             w=20, arms=1, want_sha=None)
    d.update(k)
    return argparse.Namespace(**d)


def wit_errs(n, per=None, start=110.001, iv=1.0):
    out = []
    for k in range(n):
        out += [start + k * iv + j * 0.0003 for j in range((per or {}).get(k + 1, 1))]
    return out


def page_samples(n, latch_at, end, iv=1.0):
    out, t, tx = [], 100.5, 100
    while t < end:
        k = sum(1 for i in range(n) if 110.001 + i * iv < t)
        lat = latch_at is not None and t >= latch_at
        tx += 10
        out.append((round(t, 3), {"mode": 3, "inhibit_live": not lat, "abort_latched": lat,
                                  "abort_reason": T6 if lat else "", "tx_ok": tx, "drv_bus_error": k}))
        t += 0.1
    return out


class FakeWit:
    def __init__(self, errs):
        self.errs = errs

    def clocked(self):
        return [], list(self.errs), {"stub": True}


def run_case(C, a, errs, latch_at, ecc_page, get_raises=False):
    """case_threshold with the bench stubbed; returns (rec, arm, gets)."""
    iv = a.interval_ms / 1000.0
    end = 110.0 + a.n * iv + 12.0
    ph = {"replay_start": 95.0, "arm_posted": 100.0, "pulses_start": 110.0,
          "pulses_end": 110.0 + a.n * iv, "mode0_posted": end}
    gets = []

    def get(path):
        gets.append(path)
        if get_raises:
            raise OSError("timed out")
        if isinstance(ecc_page, list):          # one page per arm
            return json.dumps(ecc_page[len(gets) - 1])
        return json.dumps(ecc_page)
    C.reset_wican_to_off = lambda: {"ok": True, "why": "stub"}
    C.arm_live = lambda a_, con, wit, k, body: {"n": k, "phases": dict(ph),
                                                "samples": page_samples(a.n, latch_at, end, iv)}
    C.replay_rate_device_off = lambda frames, ph_: 100.0
    C.LF.dev_get = get
    C.time.sleep = lambda s: None
    rec = {}
    C.case_threshold(a, rec, None, FakeWit(errs))
    return rec, rec["arms"][0], gets


class FakeCC:
    made = 0

    def __init__(self, port=None):
        FakeCC.made += 1
        self.port = port
        self.started = self.stopped = self.joined = False
        self.events, self.lines = [(1.0, "open")], [(1.0, "x"), (2.0, "y")]

        class Flag:
            def set(flag):
                self.stopped = True
        self.stop_flag = Flag()

    def start(self):
        self.started = True

    def join(self, timeout=None):
        self.joined = True

    def banner_lines(self):
        return []


def tried(fn):
    """fn's value, or the exception's name: a crash in the code under test reads as a
    value no check accepts, so it FAILs the check rather than the run."""
    try:
        return fn()
    except Exception as e:      # noqa: BLE001
        return "raised %s" % type(e).__name__


def console_checks(C):
    """--no-wican-console (reviewer, 2026-10-20: no WiCAN console captures until the
    factory reset)."""
    p = tried(lambda: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j", "--no-wican-console"]))
    check("the parser takes --no-wican-console", getattr(p, "no_wican_console", None) is True, p)
    p = tried(lambda: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j"]))
    check("the console is on unless asked off", getattr(p, "no_wican_console", None) is False, p)
    FakeCC.made = 0
    asked = []

    def port_of(board):
        asked.append(board)
        return "/dev/serial/by-id/usb-Made_Up_%s-if00" % board
    cc = tried(lambda: C.start_wican_console(ns(no_wican_console=True), FakeCC, port_of))
    check("with --no-wican-console no capture is made, none returned, and no WiCAN port asked for",
          cc is None and FakeCC.made == 0 and asked == [], (cc, FakeCC.made, asked))
    cc = tried(lambda: C.start_wican_console(ns(no_wican_console=False), FakeCC, port_of))
    check("without it the capture is made and started", isinstance(cc, FakeCC) and cc.started, cc)
    check("on the WiCAN's port by its USB IDs (gi_serial, DEVICES-SPEC S1)",
          asked == ["wican"] and getattr(cc, "port", None) == "/dev/serial/by-id/usb-Made_Up_wican-if00",
          (asked, getattr(cc, "port", None)))
    got = tried(lambda: C.console_totals(None))
    check("with no capture the record says the console was off",
          isinstance(got, tuple) and got[0] == {"wican_console": "off (--no-wican-console)"}
          and "off" in got[1], got)
    cc = FakeCC()
    got = tried(lambda: C.console_totals(cc))
    check("with a capture it is stopped and joined, and its counts recorded",
          isinstance(got, tuple) and cc.stopped and cc.joined and got[0].get("wican_console_line_count") == 2
          and got[0].get("wican_console_events") == [(1.0, "open")], got)
    src = open(C.__file__, encoding="utf-8").read()
    check("main makes the capture only through start_wican_console",
          "ConsoleCapture()" not in src and "CC = start_wican_console(a, ConsoleCapture, port_of)" in src)
    out = tried(lambda: C.reset_to_off(None, iter([{"uptime_ms": 900, "mode": 0}, {"uptime_ms": 5, "mode": 0}]).__next__,
                                      lambda path: (200, ""), iter(range(1000)).__next__, lambda s: None))
    check("with no capture the reset is POST /system_reboot", isinstance(out, dict) and
          out.get("how") == "POST /system_reboot (no WiCAN console)" and out.get("ok") is True, out)


def checks(C):
    """Spec 7's trip 6 is 200 (user, 2026-12-13, Q95). The B6 investigation (--judge-first, --ecc,
    2026-10-20) and the short-arm re-send (B6 ruling (b), 2026-12-11) were built and ruled at the
    old 10, and their fixtures (the /gi_ecc pages, session 1's record) are at that scale; their
    plumbing is checked here with the tool's TRIP6_N set to 10 (old_scale_checks). The threshold
    itself at 200 is test_x2_jam_cases.py's; here the band and one plain B6 arm at 200 are checked
    on the tool's own TRIP6_N (2026-12-16)."""
    spec_n = C.TRIP6_N
    check("the tool's trip 6 count is spec 7's 200", spec_n == 200, spec_n)
    console_checks(C)
    C.TRIP6_N = 10
    try:
        old_scale_checks(C)
    finally:
        C.TRIP6_N = spec_n
    band_checks(C)
    plain_200_checks(C)


def plain_200_checks(C):
    """Plain B6 at spec 7's 200: 200 pulses at 48 ms PASS with a latch after the 200th (110.001 +
    199 x 0.048 = 119.553), FAIL with one at the old 10th; 199 at 50 ms PASS with no latch."""
    a = ns(n=200, judge_first=None, ecc=False, reset_wican=False, interval_ms=48)
    rec, arm, gets = run_case(C, a, wit_errs(200, iv=0.048), 119.65, None)
    check("200 at 48 ms, latch after the 200th: PASS, no /gi_ecc read",
          arm["judge"]["verdict"] == "PASS" and gets == [] and rec["verdict"] == "PASS", arm["judge"])
    rec, arm, _ = run_case(C, a, wit_errs(200, iv=0.048), 110.5, None)
    check("200 at 48 ms, latch at about the 10th: FAIL, before the 200th",
          arm["judge"]["verdict"] == "FAIL" and "before the 200th" in arm["judge"].get("why", ""), arm["judge"])
    a = ns(n=199, judge_first=None, ecc=False, reset_wican=False, interval_ms=50)
    rec, arm, _ = run_case(C, a, wit_errs(199, iv=0.05), None, None)
    check("199 at 50 ms, no latch: PASS", arm["judge"]["verdict"] == "PASS", arm["judge"])
    rec, arm, _ = run_case(C, a, wit_errs(199, iv=0.05), 119.95, None)
    check("199 at 50 ms, a latch: FAIL", arm["judge"]["verdict"] == "FAIL", arm["judge"])


def old_scale_checks(C):
    # ---- judged_errs
    e = [105.0] + wit_errs(29)
    j = C.judged_errs(e, 110.0, 1.0, 10)
    check("judged_errs keeps the first 10 pulses and what came before them",
          j == [105.0] + wit_errs(10), (len(j), j[-1:]))
    check("judged_errs cuts half an interval before pulse 11",
          C.judged_errs([119.49, 119.51], 110.0, 1.0, 10) == [119.49], C.judged_errs([119.49, 119.51], 110.0, 1.0, 10))
    check("judged_errs with no judge_first keeps everything", C.judged_errs(e, 110.0, 1.0, None) == e)

    # ---- threshold_refusal
    check("29 x 1000 ms is inside the jammer's limit", C.threshold_refusal(ns()) is None, C.threshold_refusal(ns()))
    r = C.threshold_refusal(ns(n=30))
    check("30 x 1000 ms is refused before the bench", r is not None and "30000" in r, r)
    check("10 x 1000 ms (plain B6) runs without --judge-first or --ecc",
          C.threshold_refusal(ns(n=10, judge_first=None, ecc=False, reset_wican=False)) is None)
    for jf in (0, 30):
        r = C.threshold_refusal(ns(judge_first=jf))
        check("--judge-first %d is refused" % jf, r is not None and "--judge-first" in r, r)
    r = C.threshold_refusal(ns(reset_wican=False))
    check("--ecc without --reset-wican is refused", r is not None and "--reset-wican" in r, r)

    # ---- identity
    b, why = C.identity({"elf_sha256": SHA.upper()}, SHA)
    check("identity: the page's elf_sha256 matches, whatever its case", why is None and b["elf_sha256"] == SHA, (b, why))
    b, why = C.identity({"elf_sha256": "cd" * 32}, SHA)
    check("identity: another image is refused, naming both", why is not None and "cd" * 32 in why and SHA in why, why)
    b, why = C.identity({}, SHA)
    check("identity: no elf_sha256 on the page is refused", why is not None, why)
    b, why = C.identity({"elf_sha256": SHA}, None)
    check("identity: with no --want-sha it records and does not refuse",
          why is None and b == {"elf_sha256": SHA, "from": "/gen_inhibit"}, (b, why))
    src = open(C.__file__, encoding="utf-8").read()
    check("main takes the build from the page, and nothing calls build_id or /check_status",
          "build_id(" not in src and '"/check_status"' not in src and '"build": build' in src)

    # ---- ecc_entry
    pg, s = C.ecc_entry(lambda p: (_ for _ in ()).throw(OSError("timed out")), [], 1.0, 10)
    check("ecc_entry: a failed read is a problem, not an empty page",
          pg is None and s["problems"] and "timed out" in s["problems"][0], s)

    # ---- the case, end to end
    rec, arm, gets = run_case(C, ns(), wit_errs(29), 119.15, TG.page())
    check("29 pulses, trip 6 after the 10th: the arm is judged on the first 10 and PASSes",
          arm["judge"]["verdict"] == "PASS" and arm.get("judged_first") == 10 and rec["verdict"] == "PASS",
          arm["judge"])
    ap = arm.get("all_pulses") or {}
    check("every pulse is still recorded: 29 groups, one error frame each",
          ap.get("groups") == 29 and ap.get("exactly_one_each") is True, ap)
    check("/gi_ecc is read once, after the arm", gets == ["/gi_ecc"], gets)
    e = arm.get("ecc") or {}
    check("its summary aligns and finds no over-count", e.get("aligned") is True and e.get("overcounts") == [], e.get("why"))
    check("the raw page is kept beside it", (arm.get("ecc_page") or {}).get("probe") == "gi_ecc")
    check("pulses 11-29 are marked not judged",
          [k["judged"] for k in e.get("pulses", [])] == [True] * 10 + [False] * 19)

    rec, arm, _ = run_case(C, ns(), wit_errs(29), 119.15, TG.page(over={15: 11}))
    e = arm.get("ecc") or {}
    check("a post-latch over-count leaves the judged arm PASS and is reported as pulse 15, post-latch",
          arm["judge"]["verdict"] == "PASS" and e.get("overcounts") == [15] and
          e["pulses"][14]["phase"] == "post-latch", (arm["judge"]["verdict"], e.get("overcounts")))

    rec, arm, _ = run_case(C, ns(), wit_errs(29), 111.3, TG.page(over={2: 11}, latch_pulse=2))
    e = arm.get("ecc") or {}
    check("a pre-latch over-count with an early latch: the arm FAILs as B6 does, pulse 2 reported",
          arm["judge"]["verdict"] == "FAIL" and "before the 10th" in arm["judge"].get("why", "") and
          e.get("overcounts") == [2], (arm["judge"], e.get("overcounts")))

    rec, arm, gets = run_case(C, ns(ecc=False), wit_errs(29), 119.15, TG.page())
    check("without --ecc nothing is read and no ecc entry is written", gets == [] and "ecc" not in arm, gets)
    rec, arm, gets = run_case(C, ns(n=10, judge_first=None, ecc=False), wit_errs(10), 119.15, TG.page(n=10))
    check("plain B6 (n 10, no --judge-first) is judged as before, with no all_pulses",
          arm["judge"]["verdict"] == "PASS" and "all_pulses" not in arm and "judged_first" not in arm, arm["judge"])
    rec, arm, _ = run_case(C, ns(), wit_errs(29), 119.15, TG.page(), get_raises=True)
    check("a failed /gi_ecc read is recorded as a problem in the arm",
          (arm.get("ecc") or {}).get("problems") and arm.get("ecc_page") is None, arm.get("ecc"))
    gate_checks(C)
    resend_checks(C)
    second_witness_checks(C)


def second_witness_checks(C):
    """--second-witness (gen-inhibit reviewer, 2026-12-17): case_threshold judges each arm with
    judge_two on the Kvaser's and the PCAN's error frames, and prints the witnesses' line. Run at the
    old scale, as resend_checks: 10 pulses, trip 6 at the 10th, the latch at 119.15 s."""
    full, short = wit_errs(10), short_errs(10, {5})
    a = ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2, second_witness=True)
    rec, out, tries = tried(lambda: run_seq(C, a, [short, full], [119.15, 119.15],
                                            pcan_seq=[full, full])) or ({}, "", [])
    arms = rec.get("arms") or []
    tw = (arms[0]["judge"].get("two_witness") or {}) if arms else {}
    check("--second-witness: the Kvaser misses pulse 5, the PCAN sees it: one try, PASS, not re-sent",
          tries == [0] and [x["judge"].get("verdict") for x in arms] == ["PASS"] and rec.get("short_arms") == []
          and tw.get("kvaser_missed") == [5] and tw.get("pcan_missed") == [], (tries, tw))
    check("--second-witness: the arm prints the witnesses' line, naming the Kvaser's miss",
          any(ln.startswith("  witnesses: Kvaser 9 events, PCAN 10 events, pulses seen by either 10 of 10; "
                            "missed by the Kvaser [5], by the PCAN []") for ln in out.splitlines()), out[-600:])
    check("--second-witness: the record names the second witness", "the PCAN" in str(rec.get("second_witness")),
          rec.get("second_witness"))
    rec, out, tries = tried(lambda: run_seq(C, a, [short, full], [None, 119.15],
                                            pcan_seq=[short, full])) or ({}, "", [])
    check("--second-witness: both miss pulse 5: re-sent once, then PASS",
          tries == [0, 0] and [x["judge"].get("verdict") for x in rec.get("arms") or []] == ["PASS"]
          and len(rec.get("short_arms") or []) == 1, (tries, [x["judge"].get("verdict") for x in rec.get("arms") or []]))
    rec, out, tries = tried(lambda: run_seq(C, a, [full])) or ({}, "", [])
    check("--second-witness with no PCAN record: not judged (INCONCLUSIVE, VOID by arm_rulings)",
          [C.AR.b6_arm(x["judge"].get("why", "")) for x in rec.get("arms") or []] == [C.AR.BENCH],
          [x["judge"].get("why") for x in rec.get("arms") or []])
    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2),
                                            [short, full], pcan_seq=[full, full])) or ({}, "", [])
    check("without --second-witness the PCAN record is not read: the Kvaser's short arm is re-sent",
          tries == [0, 0] and len(rec.get("short_arms") or []) == 1 and rec.get("second_witness") is None, tries)
    must_trip_checks(C)


def must_trip_checks(C):
    """At least one arm of a call must have had to trip (gen-inhibit reviewer, 2026-12-31, after bench run
    dc15): an arm whose pulse 5 is an error for the PCAN only is judged by the bounds on the device's
    count and proves nothing about the 10th event, so up to --resend-short more arms are run."""
    full, short = wit_errs(10), short_errs(10, {5})
    t5 = full[4]
    edge, must = (short, full, {t5}, short, None), (full, full, set(), full, 119.15)
    bad = (full, full, set(), full, None)           # had to trip and did not

    def go(seq, **k):
        a = ns(n=10, judge_first=None, ecc=False, resend_short=2, second_witness=True, **k)
        rec, out, tries = tried(lambda: run_seq(C, a, [s[0] for s in seq], [s[4] for s in seq], pcan_seq=[s[1] for s in seq],
                                                eof_seq=[s[2] for s in seq], counted=[s[3] for s in seq])) or ({}, "", [])
        return rec, out, tries, [x["judge"].get("verdict") for x in rec.get("arms") or []]
    rec, out, tries, v = go([edge, edge, must], arms=2)
    check("two arms judged by bounds: one arm more, which had to trip: PASS",
          tries == [0, 1, 2] and v == ["PASS"] * 3 and rec.get("arms_added") == 1 and rec.get("verdict") == "PASS", (tries, v))
    check("... and the call says that it added one", "arms added because none had to trip: 1" in out, out[-300:])
    check("... and the arm's bounds are printed", "  the device may count 9 to 10: an error for the PCAN only at [pulse, id sent "
          "twice] [[5, None]], for the device only at [], at no witness and not proven []" in out, out[-900:])
    rec, out, tries, v = go([edge, must], arms=2)
    check("one arm judged by bounds and one that had to trip: none added", tries == [0, 1] and v == ["PASS"] * 2
          and rec.get("arms_added") == 0 and "arms added" not in out, (tries, v))
    rec, out, tries, v = go([edge], arms=1)
    last = ((rec.get("arms") or [{}])[-1].get("judge") or {}).get("why", "")
    check("none had to trip in 1 + 2 arms: the last is INCONCLUSIVE, and so is the call",
          tries == [0, 1, 2] and v == ["PASS", "PASS", "INCONCLUSIVE"] and rec.get("verdict") == "INCONCLUSIVE", (tries, v))
    check("... with the reason, which the suite reads as INCONCLUSIVE", C.NO_MUST_TRIP in last
          and C.AR.b6_arm(last) == "inconclusive" and "arm 2 (replay 100.0/s): INCONCLUSIVE" in out, last)
    rec, out, tries, v = go([edge, bad], arms=2)
    check("the arm that had to trip failed: none added", tries == [0, 1] and v == ["PASS", "FAIL"]
          and rec.get("verdict") == "FAIL", (tries, v))
    pair = [t5 - 12e-6, t5 + 230e-6]
    own = [(t5, 0x051, "080080ff7f0f"), (t5 + 0.000171, 0x051, "080080ff7f0f")]
    a = ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2, second_witness=True)
    rec, out, tries = tried(lambda: run_seq(C, a, [short, full], [119.15, 119.15], pcan_seq=[short, full], counted=[full, full],
                                            rx_seq=[pair, []], wire_seq=[own, []])) or ({}, "", [])
    v = [x["judge"].get("verdict") for x in rec.get("arms") or []]
    check("the arm's wire reaches the judge: the device's frame sent again at the pulse no witness saw",
          v == ["PASS", "PASS"] and rec["arms"][0]["judge"]["count_bounds"]["device_end"] == [[5, 0x051]], (tries, v))


def band_checks(C):
    """band_refusal (reviewer, 2026-10-20; spec 7): judged pulses whose 200-pulse span (199
    intervals; 10 and 9 until 2026-12-16) is within 0.25 s of 10 s cannot be judged from the bus,
    and are refused before the bench. The band at 199 intervals: 49.0-51.5 ms (the edges 48.995
    and 51.508 ms)."""
    for iv, refused in ((48, False), (48.99, False), (49, True), (50, True), (51.5, True), (51.51, False),
                        (52, False)):
        r = C.band_refusal(200, iv)
        check("200 pulses at %g ms (span %.3f s): %s" % (iv, 199 * iv / 1000.0, "refused" if refused else "judged"),
              (r is not None) == refused and (not refused or "spec 7" in r), r)
    check("exactly 0.25 s from 10 s is judged (span 9.75 s)", C.band_refusal(200, 9750 / 199.0) is None,
          C.band_refusal(200, 9750 / 199.0))
    check("199 judged pulses are never refused (no window fills)", C.band_refusal(199, 50) is None)
    check("10 pulses at 1100 ms (the old band) are not refused: no window of 200 fills",
          C.band_refusal(10, 1100) is None)
    r = C.threshold_refusal(ns(n=200, judge_first=None, ecc=False, reset_wican=False, interval_ms=50))
    check("threshold refuses n 200 at 50 ms before the bench", r is not None and "9.950 s" in r, r)
    r = C.threshold_refusal(ns(n=290, judge_first=200, ecc=False, reset_wican=False, interval_ms=50))
    check("n 290 judged on the first 200 at 50 ms is refused (the judged 200 span 9.95 s)",
          r is not None and "9.950 s" in r, r)
    r = C.threshold_refusal(ns(n=290, judge_first=199, ecc=False, reset_wican=False, interval_ms=50))
    check("--judge-first 199 at 50 ms is judged (199 pulses)", r is None, r)
    check("the B6 arms in use are judged: n 200 at 48 ms, n 199 at 50 ms",
          C.threshold_refusal(ns(n=200, judge_first=None, ecc=False, reset_wican=False, interval_ms=48)) is None and
          C.threshold_refusal(ns(n=199, judge_first=None, ecc=False, reset_wican=False, interval_ms=50)) is None)


S1 = gi_paths.verify(gi_paths.runs("b6_ecc_20261020T214017", "x2_jam_threshold_20261020T214653.json"))


def gate_checks(C):
    """--ecc-gate (reviewer, 2026-10-20): stop after the first arm when its /gi_ecc page
    fails gi_ecc.liveness; exit 3."""
    p = tried(lambda: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j", "--ecc", "--reset-wican", "--ecc-gate"]))
    check("the parser takes --ecc-gate", getattr(p, "ecc_gate", None) is True, p)
    r = C.threshold_refusal(ns(ecc=False, reset_wican=False, ecc_gate=True))
    check("--ecc-gate without --ecc is refused", r is not None and "--ecc-gate needs --ecc" in r, r)
    check("--ecc-gate with --ecc runs", C.threshold_refusal(ns(ecc_gate=True)) is None)
    check("ecc_gate_stop: a page that was not read stops",
          "not usable" in str(tried(lambda: C.ecc_gate_stop({"problems": ["/gi_ecc not read: x"]}))))
    check("ecc_gate_stop: no liveness counts stops", "no liveness" in str(tried(lambda: C.ecc_gate_stop({"problems": []}))))
    check("ecc_gate_stop: a live page does not stop",
          tried(lambda: C.ecc_gate_stop({"problems": [], "liveness": {"stop": False}})) is None)
    s1 = json.load(open(S1))["arms"][0]
    w = s1["witness_error_times"]
    why = tried(lambda: C.ecc_gate_stop(C.GE.summary(s1["ecc_page"], w, 1.0, 10)))
    check("session 1's first arm (positive control) stops the gate on its undefined segments",
          "liveness gate:" in str(why) and "29 of 29 isr rows have a segment the TRM does not define" in str(why)
          and "every one of" not in str(why), why)
    dead, live = TG.seg_page([0] * 29), TG.page()
    one = TG.page(ecc_alt=False)              # one live code on every row (session 2's 0xa2 arms)
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=2, ecc_gate=True), wit_errs(29), 119.15, [one, live])) or ({}, {}, [])
    check("one live code on every row of the first page does not stop the gate",
          len(rec.get("arms", [])) == 2 and rec.get("stopped") is None, (len(rec.get("arms", [])), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=2, ecc_gate=True), wit_errs(29), 119.15, [dead, live])) or ({}, {}, [])
    check("a dead first page with --ecc-gate: one arm, STOPPED, the reason recorded",
          len(rec.get("arms", [])) == 1 and rec.get("verdict") == "STOPPED" and gets == ["/gi_ecc"]
          and "after arm 0: liveness gate: 29 of 29 isr rows have a segment the TRM does not define"
          in str(rec.get("stopped")),
          (len(rec.get("arms", [])), rec.get("verdict"), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=2, ecc_gate=True), wit_errs(29), 119.15, [live, dead])) or ({}, {}, [])
    check("a live first page: both arms run; a dead second page does not stop (the gate is on the first arm)",
          len(rec.get("arms", [])) == 2 and rec.get("stopped") is None and rec.get("verdict") == "PASS",
          (len(rec.get("arms", [])), rec.get("verdict"), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=2), wit_errs(29), 119.15, [dead, dead])) or ({}, {}, [])
    check("without --ecc-gate a dead page stops nothing", len(rec.get("arms", [])) == 2 and rec.get("stopped") is None,
          len(rec.get("arms", [])))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=2, ecc_gate=True), wit_errs(29), 119.15, live, get_raises=True)) or ({}, {}, [])
    check("an unread first page with --ecc-gate stops", len(rec.get("arms", [])) == 1 and "not usable" in str(rec.get("stopped")),
          rec.get("stopped"))
    src = open(C.__file__, encoding="utf-8").read()
    check("main exits 4 on an over-count stop, 3 on the gate, else 0",
          'return 4 if rec.get("stopped_by") == "over-count" else 3 if rec.get("stopped") else 0' in src)
    over_checks(C)


def short_errs(n, missing):
    """wit_errs(n) with the pulses in missing (1-based) not delivered: the shortfall of runs
    86c8 and c827 (2026-12-11), the jammer reporting every pulse and the witness one fewer."""
    return [t for k, t in enumerate(wit_errs(n), 1) if k not in missing]


class SeqWit:
    """A witness that gives each arm its own error frames, and its own frames (wire), in order."""
    def __init__(self, seq, wire=None):
        self.seq, self.wire, self.calls = list(seq), wire, 0

    def clocked(self):
        e = self.seq[min(self.calls, len(self.seq) - 1)]
        w = self.wire[min(self.calls, len(self.wire) - 1)] if self.wire else []
        self.calls += 1
        return list(w), list(e), {"stub": True}


def pcan_raw(err_times, end, eof=(), rx=()):
    """A PcanWitness record: a message every 50 ms from 95 s to end, one per error frame (id 4);
    device stamps 5000 s behind, receipt 1 ms after (x2_jam_cases.judge_two, 2026-12-17). eof: the error
    times that are a form error in the end of frame of a frame it sent; rx: more frames it received."""
    pts, det, t = [], [], 95.0
    while t < end:
        pts.append((t, t + 0.001, t - 5000.0))
        t += 0.05
    for t in err_times:
        pts.append((t, t + 0.001, t - 5000.0))
        det.append((t + 0.001,) + ((2, "001a0000") if t in eof else (4, "0000")) + (t - 5000.0,))
    for t in rx:
        pts.append((t, t + 0.001, t - 5000.0))
    return {"points": pts, "error_detail": det}


def run_seq(C, a, seq, latches=None, pcan_seq=None, eof_seq=None, counted=None, rx_seq=None, wire_seq=None):
    """case_threshold with the bench stubbed, one (errs, latch_at) per arm try; returns
    (rec, printed text, the witness). pcan_seq: the PCAN's error frames per try (--second-witness);
    eof_seq, rx_seq: pcan_raw's eof and rx per try; counted: the errors the device counts per try, as
    err_n on every page; wire_seq: the Kvaser's frames per try."""
    end = 110.0 + a.n + 12.0
    ph = {"replay_start": 95.0, "arm_posted": 100.0, "pulses_start": 110.0,
          "pulses_end": 110.0 + a.n, "mode0_posted": end}
    latches = list(latches or [None] * len(seq))
    tries = []

    def arm_live(a_, con, wit, k, body):
        i = len(tries)
        tries.append(k)
        lat = latches[min(i, len(latches) - 1)]
        arm = {"n": k, "phases": dict(ph), "samples": page_samples(a.n, lat, end)}

        def nth(s, default):
            return s[min(i, len(s) - 1)] if s else default
        if counted is not None:
            arm["samples"] = [(t, dict(s, err_n=sum(1 for e in nth(counted, []) if e < t))) for t, s in arm["samples"]]
        if pcan_seq is not None:
            arm["pcan_witness_raw"] = pcan_raw(nth(pcan_seq, []), end + 1.0, nth(eof_seq, ()), nth(rx_seq, ()))
        return arm
    C.reset_wican_to_off = lambda: {"ok": True, "why": "stub"}
    C.arm_live = arm_live
    C.replay_rate_device_off = lambda frames, ph_: 100.0
    C.time.sleep = lambda s: None
    wit = SeqWit(seq, wire_seq)
    rec, buf = {}, io.StringIO()
    with contextlib.redirect_stdout(buf):
        C.case_threshold(a, rec, None, wit)
    return rec, buf.getvalue(), tries


def resend_checks(C):
    """--resend-short (gen-inhibit reviewer, B6 ruling (b), 2026-12-11): an arm whose delivery
    falls short is recorded and re-sent in its slot; only fully delivered arms are judged."""
    p = tried(lambda: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j", "--resend-short", "2"]))
    check("the parser takes --resend-short N", getattr(p, "resend_short", None) == 2, p)
    p = tried(lambda: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j"]))
    check("--resend-short defaults to 0, no re-send", getattr(p, "resend_short", None) == 0, p)
    r = C.threshold_refusal(ns(n=10, judge_first=None, ecc=False, resend_short=-1))
    check("--resend-short -1 is refused", r is not None and "--resend-short" in str(r), r)
    check("--resend-short 2 runs", C.threshold_refusal(ns(n=10, judge_first=None, ecc=False, resend_short=2)) is None)

    sd = lambda j: tried(lambda: C.short_delivery(j))
    pp = lambda counts, n: {"commanded": n, "per_pulse": counts}
    check("short_delivery: 9 single frames for 10 pulses is short",
          sd({"verdict": "INCONCLUSIVE", "why": C.SHORT_WHY, "per_pulse": pp([1] * 9, 10)}) is True)
    check("short_delivery: a pulse with 2 frames is not short, even with one missing",
          sd({"verdict": "INCONCLUSIVE", "why": C.SHORT_WHY, "per_pulse": pp([1] * 7 + [2], 10)}) is False)
    check("short_delivery: 11 frames for 10 pulses is not short",
          sd({"verdict": "INCONCLUSIVE", "why": C.SHORT_WHY, "per_pulse": pp([1] * 11, 10)}) is False)
    check("short_delivery: another INCONCLUSIVE reason is not short",
          sd({"verdict": "INCONCLUSIVE", "why": "not live at the start of the pulses", "per_pulse": pp([1] * 9, 10)}) is False)
    check("short_delivery: a PASS or FAIL is not short",
          sd({"verdict": "PASS", "why": "", "per_pulse": pp([1] * 9, 10)}) is False
          and sd({"verdict": "FAIL", "why": C.SHORT_WHY, "per_pulse": pp([1] * 9, 10)}) is False)
    check("short_delivery: one frame for each of 10 pulses is not short",
          sd({"verdict": "INCONCLUSIVE", "why": C.SHORT_WHY, "per_pulse": pp([1] * 10, 10)}) is False)
    check("short_delivery: no per-pulse record is not short", sd({"verdict": "INCONCLUSIVE", "why": C.SHORT_WHY}) is False)

    full, short = wit_errs(10), short_errs(10, {5})
    a = ns(n=10, judge_first=None, ecc=False, arms=2, resend_short=2)
    rec, out, tries = tried(lambda: run_seq(C, a, [short, full, full], [None, 119.15, 119.15])) or ({}, "", [])
    arms, sh = rec.get("arms") or [], rec.get("short_arms") or []
    check("a short arm 0 is re-sent in slot 0: tries in slots 0, 0, 1", tries == [0, 0, 1], tries)
    check("both judged arms are fully delivered and PASS, the run PASS",
          [x["judge"].get("verdict") for x in arms] == ["PASS", "PASS"] and rec.get("verdict") == "PASS",
          ([x["judge"].get("verdict") for x in arms], rec.get("verdict")))
    check("the short arm is recorded beside them, try 1, slot 0, never judged as an arm, no latch",
          len(sh) == 1 and sh[0].get("short_try") == 1 and sh[0].get("n") == 0
          and sh[0]["judge"].get("why") == C.SHORT_WHY and sh[0].get("short_latch") == [None, None],
          [(x.get("short_try"), x.get("n"), x.get("short_latch")) for x in sh])
    check("the re-sent arm records the short try before it; the next slot none",
          arms and arms[0].get("after_short_tries") == 1 and "after_short_tries" not in arms[1],
          [x.get("after_short_tries") for x in arms])
    sys.path.insert(0, os.path.dirname(HERE))
    import suite_judges as SJ                                    # noqa: E402
    got = SJ.jam_arms(out)
    check("the suite's B6 judge reads 2 arms, both PASS, from the printed lines",
          [(n, v.split()[0]) for n, v in got] == [("0", "PASS"), ("1", "PASS")], got)
    lines = out.splitlines()
    check("the short arm prints one 'short arm 0 try 1' line with its delivery, ending re-sent",
          sum(1 for ln in lines if ln.startswith("short arm 0 try 1 (replay 100.0/s): SHORT 9 of 10 pulses delivered")
              and ln.endswith("| re-sent")) == 1, [ln for ln in lines if "short" in ln])
    check("arm 0's line says it was re-sent after 1 short; arm 1's says nothing of it",
          any(ln.startswith("arm 0 ") and ln.endswith(" | re-sent after 1 short") for ln in lines)
          and not any(ln.startswith("arm 1 ") and "re-sent" in ln for ln in lines), lines)
    check("the call prints its count of re-sent short arms", "short arms re-sent in this call: 1" in lines, lines[-2:])
    check("the record keeps the re-send limit", rec.get("resend_short") == 2, rec.get("resend_short"))

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2),
                                            [short, short, short, full])) or ({}, "", [])
    arms, sh = rec.get("arms") or [], rec.get("short_arms") or []
    check("short three times with --resend-short 2: 3 tries, then the last is the judged arm, INCONCLUSIVE",
          tries == [0, 0, 0] and len(arms) == 1 and arms[0]["judge"].get("verdict") == "INCONCLUSIVE"
          and arms[0].get("after_short_tries") == 2 and rec.get("verdict") == "INCONCLUSIVE",
          (tries, [x["judge"].get("verdict") for x in arms], rec.get("verdict")))
    check("its 2 short tries are recorded, try 1 and try 2",
          [x.get("short_try") for x in sh] == [1, 2], [x.get("short_try") for x in sh])
    check("the suite reads it as one INCONCLUSIVE arm",
          [(n, v.split()[0]) for n, v in SJ.jam_arms(out)] == [("0", "INCONCLUSIVE")], SJ.jam_arms(out))

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1),
                                            [short, full])) or ({}, "", [])
    check("without --resend-short a short arm is judged as before: INCONCLUSIVE, one try, no short arms",
          tries == [0] and [x["judge"].get("verdict") for x in rec.get("arms") or []] == ["INCONCLUSIVE"]
          and rec.get("short_arms") == [] and "short arms re-sent" not in out, (tries, rec.get("short_arms")))

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2),
                                            [wit_errs(10, per={3: 2}), full])) or ({}, "", [])
    check("an over-delivered arm (2 frames on pulse 3) is not re-sent: INCONCLUSIVE, one try",
          tries == [0] and [x["judge"].get("verdict") for x in rec.get("arms") or []] == ["INCONCLUSIVE"]
          and rec.get("short_arms") == [], (tries, rec.get("short_arms")))

    early_latch_checks(C, short, full)
    rec, out, tries = tried(lambda: run_seq(C, ns(n=9, judge_first=None, ecc=False, arms=2, interval_ms=1100,
                                                  resend_short=2),
                                            [wit_errs(9), short_errs(9, {2}), wit_errs(9)])) or ({}, "", [])
    check("a short arm 1 is re-sent in slot 1, slot 0's count does not carry over",
          tries == [0, 1, 1] and [x.get("after_short_tries") for x in rec.get("arms") or []] == [None, 1]
          and [x.get("n") for x in rec.get("short_arms") or []] == [1],
          (tries, [x.get("after_short_tries") for x in rec.get("arms") or []]))


def early_latch_checks(C, short, full):
    """A latch in a short arm is an early latch, with fewer error frames delivered than
    pulses: with --resend-short it FAILs B6 and is not re-sent (gen-inhibit reviewer,
    2026-12-11, after B6 ruling (b))."""
    sys.path.insert(0, os.path.dirname(HERE))
    import suite_judges as SJ                                    # noqa: E402
    j0 = {"verdict": "INCONCLUSIVE", "why": C.SHORT_WHY, "per_pulse": {"commanded": 10, "per_pulse": [1] * 9}}
    j = tried(lambda: C.early_latch_judge(dict(j0), (T6, 5.2))) or {}
    check("early_latch_judge: FAIL, naming 9 of 10 delivered, the latch and the short verdict kept",
          j.get("verdict") == "FAIL" and "latched on a short delivery (9 of 10 pulses delivered)" in str(j.get("why"))
          and j.get("latched_reason") == T6 and j.get("latched_seen_rel_pulses_s") == 5.2
          and j.get("short_verdict") == "INCONCLUSIVE" and j.get("short_why") == C.SHORT_WHY
          and j.get("per_pulse") == j0["per_pulse"], j)

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2),
                                            [short, full], [115.2, 119.15])) or ({}, "", [])
    arms = rec.get("arms") or []
    aj = arms[0]["judge"] if arms else {}
    check("a short arm with a latch is not re-sent: one try, no short arms",
          tries == [0] and rec.get("short_arms") == [] and "short arms re-sent in this call: 0" in out.splitlines(),
          (tries, len(rec.get("short_arms") or [])))
    check("it is the slot's judged arm, FAIL on an early latch, and the run FAILs",
          len(arms) == 1 and aj.get("verdict") == "FAIL" and "early latch" in str(aj.get("why"))
          and rec.get("verdict") == "FAIL", ([x["judge"].get("verdict") for x in arms], rec.get("verdict")))
    check("the arm records the latch (trip 6, about 5.2 s after the pulses' start) and the short verdict",
          aj.get("latched_reason") == T6 and 5.15 <= (aj.get("latched_seen_rel_pulses_s") or 0) <= 5.35
          and (arms[0].get("short_latch") or [None])[0] == T6 and aj.get("short_why") == C.SHORT_WHY
          and "after_short_tries" not in arms[0],
          (aj.get("latched_reason"), aj.get("latched_seen_rel_pulses_s"), arms[0].get("short_latch") if arms else None))
    got = SJ.jam_arms(out)
    check("the suite's B6 judge reads one FAIL arm whose line names the latch",
          [(n, v.split()[0]) for n, v in got] == [("0", "FAIL")] and "latch %s 5." % T6 in (got[0][1] if got else ""),
          got)

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=2),
                                            [short, short, full], [None, 115.2, 119.15])) or ({}, "", [])
    arms = rec.get("arms") or []
    check("a latch on the 2nd short try: the 1st is re-sent, the 2nd is the judged arm, FAIL, after 1 short",
          tries == [0, 0] and len(rec.get("short_arms") or []) == 1 and len(arms) == 1
          and arms[0]["judge"].get("verdict") == "FAIL" and arms[0].get("after_short_tries") == 1
          and any(ln.startswith("arm 0 ") and " FAIL " in ln and ln.endswith(" | re-sent after 1 short")
                  for ln in out.splitlines()),
          (tries, [x["judge"].get("verdict") for x in arms], [x.get("after_short_tries") for x in arms]))

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1, resend_short=1),
                                            [short, short], [None, 115.2])) or ({}, "", [])
    check("a latch on the last short try (--resend-short 1, no re-send left): FAIL, not INCONCLUSIVE",
          tries == [0, 0] and [x["judge"].get("verdict") for x in rec.get("arms") or []] == ["FAIL"]
          and rec.get("verdict") == "FAIL", (tries, [x["judge"].get("verdict") for x in rec.get("arms") or []]))

    rec, out, tries = tried(lambda: run_seq(C, ns(n=10, judge_first=None, ecc=False, arms=1),
                                            [short], [115.2])) or ({}, "", [])
    check("without --resend-short a short arm with a latch is judged as before: INCONCLUSIVE",
          tries == [0] and [x["judge"].get("verdict") for x in rec.get("arms") or []] == ["INCONCLUSIVE"]
          and "short_latch" not in (rec.get("arms") or [{}])[0], (tries, rec.get("arms") and rec["arms"][0]["judge"]))


def over_checks(C):
    """--stop-over-counts (reviewer, 2026-10-21): B6 session 3 stops at the end of the
    arm where the 3rd over-count lands; sessions 1-2 had 2, so session 3 passes 1."""
    p = tried(lambda: C.build_parser().parse_known_args(["threshold", "--power", "x", "--jammer", "j", "--ecc", "--reset-wican",
                                                         "--stop-over-counts", "1"])[0])
    check("the parser takes --stop-over-counts N", getattr(p, "stop_over_counts", None) == 1, p)
    p = tried(lambda: C.build_parser().parse_args(["threshold", "--power", "x", "--jammer", "j"]))
    check("--stop-over-counts defaults to off", getattr(p, "stop_over_counts", "absent") is None, p)
    r = C.threshold_refusal(ns(ecc=False, reset_wican=False, stop_over_counts=1))
    check("--stop-over-counts without --ecc is refused", r is not None and "--stop-over-counts needs --ecc" in r, r)
    r = C.threshold_refusal(ns(stop_over_counts=0))
    check("--stop-over-counts 0 is refused", r is not None and "below 1" in r, r)
    check("--stop-over-counts 1 with --ecc runs", C.threshold_refusal(ns(stop_over_counts=1)) is None)
    st = lambda arms, n: tried(lambda: C.over_count_stop(arms, n))
    a0, a15 = {"ecc": {"overcounts": []}}, {"ecc": {"overcounts": [15]}}
    check("over_count_stop: no over-count, no stop", st([a0, a0], 1) is None, st([a0, a0], 1))
    why = st([a0, a15], 1)
    check("over_count_stop: the 1st of 1 in arm 1 stops after arm 1, naming the pulse",
          "after arm 1" in str(why) and "arm 1 pulse 15" in str(why), why)
    check("over_count_stop: 1 of 2 does not stop", st([a0, a15], 2) is None, st([a0, a15], 2))
    check("over_count_stop: an unread page adds none", st([{"ecc": {"problems": ["x"]}}, {}], 1) is None)
    check("over_count_stop: two pulses in one arm reach 2", "after arm 0" in str(st([{"ecc": {"overcounts": [5, 9]}}], 2)))
    live, o15, two = TG.page(), TG.page(over={15: 11}), TG.page(over={5: 3, 9: 3})
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=3, stop_over_counts=1), wit_errs(29), 119.15,
                                            [live, o15, live])) or ({}, {}, [])
    check("an over-count in arm 1 of 3 with --stop-over-counts 1: stops after arm 1, STOPPED, by over-count",
          len(rec.get("arms", [])) == 2 and rec.get("verdict") == "STOPPED" and rec.get("stopped_by") == "over-count"
          and "after arm 1" in str(rec.get("stopped")) and "arm 1 pulse 15" in str(rec.get("stopped"))
          and rec.get("over_count_pulses") == 1 and gets == ["/gi_ecc"] * 2,
          (len(rec.get("arms", [])), rec.get("verdict"), rec.get("stopped_by"), rec.get("stopped"), rec.get("over_count_pulses")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=3, stop_over_counts=1), wit_errs(29), 119.15,
                                            [o15, live, live])) or ({}, {}, [])
    check("an over-count in arm 0: one arm", len(rec.get("arms", [])) == 1 and rec.get("stopped_by") == "over-count",
          (len(rec.get("arms", [])), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=4, stop_over_counts=2), wit_errs(29), 119.15,
                                            [o15, live, o15, live])) or ({}, {}, [])
    check("--stop-over-counts 2 with over-counts in arms 0 and 2: stops after arm 2",
          len(rec.get("arms", [])) == 3 and "after arm 2" in str(rec.get("stopped")) and rec.get("over_count_pulses") == 2,
          (len(rec.get("arms", [])), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=3, stop_over_counts=2), wit_errs(29), 119.15,
                                            [live, two, live])) or ({}, {}, [])
    check("--stop-over-counts 2 with two over-count pulses in arm 1: stops after arm 1",
          len(rec.get("arms", [])) == 2 and "after arm 1" in str(rec.get("stopped")), (len(rec.get("arms", [])), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=3, stop_over_counts=1), wit_errs(29), 119.15,
                                            [live, live, live])) or ({}, {}, [])
    check("no over-count: all 3 arms, no stop, the count recorded as 0",
          len(rec.get("arms", [])) == 3 and rec.get("stopped") is None and rec.get("over_count_pulses") == 0
          and rec.get("verdict") == "PASS", (len(rec.get("arms", [])), rec.get("stopped"), rec.get("over_count_pulses")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=3), wit_errs(29), 119.15, [live, o15, live])) or ({}, {}, [])
    check("without --stop-over-counts an over-count stops nothing and no count is recorded",
          len(rec.get("arms", [])) == 3 and rec.get("stopped") is None and "over_count_pulses" not in rec,
          (len(rec.get("arms", [])), rec.get("stopped")))
    rec, arm, gets = tried(lambda: run_case(C, ns(arms=3, ecc_gate=True, stop_over_counts=1), wit_errs(29), 119.15,
                                            [TG.seg_page([0] * 29), live, live])) or ({}, {}, [])
    check("a dead first page with both flags: stopped by the gate",
          len(rec.get("arms", [])) == 1 and rec.get("stopped_by") == "gate", (rec.get("stopped_by"), rec.get("stopped")))


MUTANTS = [
    ("judged_errs keeps pulse 11", "cut = p0 + (judge_first - 0.5) * interval_s", "cut = p0 + (judge_first + 0.6) * interval_s"),
    ("judged_errs ignores judge_first", "    if not judge_first:\n        return list(errs)\n", "    return list(errs)\n"),
    ("the case judges every pulse", "judge_threshold(judged_errs(errs, ph[\"pulses_start\"], iv, a.judge_first),",
     "judge_threshold(list(errs),"),
    ("the case judges with n_cmd = n", "        jf = a.judge_first or a.n\n", "        jf = a.n\n"),
    ("the jammer limit is not checked", "    if a.n * a.interval_ms + 100 > JAMMER_MAX_MS:\n", "    if False:\n"),
    ("the jammer limit is off by the 100 ms", "    if a.n * a.interval_ms + 100 > JAMMER_MAX_MS:\n",
     "    if a.n * a.interval_ms > JAMMER_MAX_MS:\n"),
    ("--judge-first is not range-checked", "    if a.judge_first is not None and not 1 <= a.judge_first <= a.n:\n",
     "    if False:\n"),
    ("--ecc runs without the reset", "    if a.ecc and not a.reset_wican:\n", "    if False:\n"),
    ("identity is case-sensitive", 'sha = ((p or {}).get("elf_sha256") or "").lower() or None',
     'sha = ((p or {}).get("elf_sha256") or "") or None'),
    ("identity never refuses", "    if want_sha and sha != want_sha.lower():\n", "    if False:\n"),
    ("main still asks /check_status", '"build": build, "power": a.power,', '"build": LF.build_id(), "power": a.power,'),
    ("/gi_ecc is never read", "            if a.ecc:\n                arm[\"ecc_page\"], arm[\"ecc\"]",
     "            if False:\n                arm[\"ecc_page\"], arm[\"ecc\"]"),
    ("the ecc summary is not told judge_first", 'ecc_entry(LF.dev_get, pe, iv, jf)', 'ecc_entry(LF.dev_get, pe, iv, None)'),
    ("all pulses are not recorded", '                arm["all_pulses"] = XJ.per_pulse(pe, a.n, iv, be)\n', '\n'),
    ("--no-wican-console is ignored", '    if getattr(a, "no_wican_console", False):\n        return None\n', ""),
    ("the flag is not in the parser", '    ap.add_argument("--no-wican-console", action="store_true",',
     '    ap.add_argument("--no-wican-console-x", action="store_true",'),
    ("the capture on a tty name, not the WiCAN's IDs", '    cc = factory(port_of("wican"))\n',
     '    cc = factory("/dev/ttyACM0")\n'),
    ("main makes its own capture", "    CC = start_wican_console(a, ConsoleCapture, port_of)",
     "    CC = ConsoleCapture()\n    CC.start()"),
    ("the totals read a capture that is not there", '    if cc is None:\n        return {"wican_console": "off (--no-wican-console)"}, "WiCAN console off"\n', ""),
    ("the capture is not stopped", "    cc.stop_flag.set()\n    cc.join(timeout=3.0)\n", ""),
    ("the gate is never applied", '        if getattr(a, "ecc_gate", False) and k == 0:\n', "        if False:\n"),
    ("the gate is on every arm", '        if getattr(a, "ecc_gate", False) and k == 0:\n', '        if getattr(a, "ecc_gate", False):\n'),
    ("--ecc-gate runs without --ecc", '    if getattr(a, "ecc_gate", False) and not a.ecc:\n', "    if False:\n"),
    ("a stopped run keeps its verdict", '        rec["verdict"] = "STOPPED"\n', "        pass\n"),
    ("the gate does not break", 'print("STOPPED %s" % rec["stopped"])\n                break\n', 'print("STOPPED %s" % rec["stopped"])\n'),
    ("an unread page passes the gate", '    if e.get("problems"):\n        return "/gi_ecc not usable', '    if False:\n        return "/gi_ecc not usable'),
    ("no liveness passes the gate", '    if g is None:\n        return "/gi_ecc gave no liveness counts"\n', ""),
    ("main exits 0 when stopped", 'else 3 if rec.get("stopped") else 0', "else 0"),
    ("main exits 3 on an over-count stop", 'return 4 if rec.get("stopped_by") == "over-count"',
     'return 3 if rec.get("stopped_by") == "over-count"'),
    ("the over-count stop is never applied",
     '        if getattr(a, "stop_over_counts", None) is not None:\n            why = over_count_stop',
     '        if False:\n            why = over_count_stop'),
    ("the over-count stop does not break", 'print("STOPPED %s" % why)\n                break\n', 'print("STOPPED %s" % why)\n'),
    ("the over-count stop is one early", "    if len(seen) < n:\n", "    if len(seen) < n - 1:\n"),
    ("the over-count stop is one late", "    if len(seen) < n:\n", "    if len(seen) <= n:\n"),
    ("over-count arms counted, not pulses",
     '    seen = [(k, p) for k, x in enumerate(arms) for p in ((x.get("ecc") or {}).get("overcounts") or [])]',
     '    seen = [(k, x["ecc"]["overcounts"][0]) for k, x in enumerate(arms) if (x.get("ecc") or {}).get("overcounts")]'),
    ("--stop-over-counts runs without --ecc", "    if so is not None and not a.ecc:\n", "    if False:\n"),
    ("--stop-over-counts 0 runs", "    if so is not None and so < 1:\n", "    if False:\n"),
    ("the over-count stop is not marked", '                rec["stopped_by"] = "over-count"\n', ""),
    ("the call's over-count total is not recorded",
     '        rec["over_count_pulses"] = sum(', '        rec["over_count_pulses"] = 0 * sum('),
    ("the over-count flag is not in the parser", 'ap.add_argument("--stop-over-counts", type=int',
     'ap.add_argument("--stop-over-count", type=int'),
    ("the band is never refused", "    why = band_refusal(min(a.n, a.judge_first or a.n), a.interval_ms)\n    if why:\n        return why\n", ""),
    ("the band takes n, not the judged pulses", "band_refusal(min(a.n, a.judge_first or a.n), a.interval_ms)",
     "band_refusal(a.n, a.interval_ms)"),
    ("the band includes its edge", "    if abs(span - window_s) < TRIP6_BAND_S:\n", "    if abs(span - window_s) <= TRIP6_BAND_S:\n"),
    ("199 judged pulses refused", "    if n_judged < TRIP6_N:\n        return None\n", ""),
    # spec 7's 200 (2026-12-16)
    ("trip 6 at the old 10", "TRIP6_N = 200\n", "TRIP6_N = 10\n"),
    ("the band spans N intervals, not N - 1", "    span = round((TRIP6_N - 1) * interval_ms / 1000.0, 6)\n",
     "    span = round(TRIP6_N * interval_ms / 1000.0, 6)\n"),
    ("the band is 0.1 s", "TRIP6_BAND_S = 0.25\n", "TRIP6_BAND_S = 0.1\n"),
    ("ecc_entry hides a failed read", '        return None, {"problems": ["/gi_ecc not read: %s" % txt], "caveats": []}',
     '        return None, {"problems": [], "caveats": []}'),
    # --resend-short (gen-inhibit reviewer, B6 ruling (b), 2026-12-11)
    ("a short arm is never re-sent", "        elif short_delivery(j) and tries < resend:\n", "        elif False:\n"),
    ("a short arm is re-sent once too often", "        elif short_delivery(j) and tries < resend:\n",
     "        elif short_delivery(j) and tries <= resend:\n"),
    ("a re-sent short arm is also judged", '            rec["arms"].pop()\n', ""),
    ("a re-sent short arm is not recorded", '            rec["short_arms"].append(arm)\n', ""),
    ("the short tries carry over to the next slot", "        k, tries = k + 1, 0\n    if resend:", "        k += 1\n    if resend:"),
    ("an over-delivered arm counts as short", "            and all(c == 1 for c in counts))", "            )"),
    ("any INCONCLUSIVE counts as short", '(j or {}).get("why") == SHORT_WHY', "True"),
    ("a FAIL counts as short", '(j or {}).get("verdict") == "INCONCLUSIVE" and', ""),
    ("a full delivery counts as short", 'and len(counts) < pp["commanded"]', 'and len(counts) <= pp["commanded"]'),
    ("the short line reads as an arm", '"short arm %d try %d (replay %s/s): SHORT ', '"arm %d (replay %s/s): try %d SHORT '),
    ("a re-sent short arm's latch is not recorded",
     '            arm["short_try"] = tries\n            arm["short_latch"] = list(latch)\n',
     '            arm["short_try"] = tries\n'),
    ("a short arm's latch is the first sample's",
     "and s is not None and s.get(\"abort_latched\")), None)\n    return (None, None) if lat",
     "and s is not None), None)\n    return (None, None) if lat"),
    ("the re-sent arm does not record its short tries", '            arm["after_short_tries"] = tries\n', "            pass\n"),
    ("the re-sent arm's line does not say so", '" | re-sent after %d short" % tries if tries else ""', '""'),
    ("the call does not count its short arms", '        print("short arms re-sent in this call: %d" % len(rec["short_arms"]))\n',
     "        pass\n"),
    ("the record does not keep the limit", '    rec["resend_short"] = resend\n', ""),
    ("--resend-short below 0 runs", '    if getattr(a, "resend_short", 0) < 0:\n', "    if False:\n"),
    ("--resend-short is not in the parser", 'ap.add_argument("--resend-short", type=int, default=0,',
     'ap.add_argument("--resend-shorts", type=int, default=0,'),
    ("--resend-short defaults on", 'ap.add_argument("--resend-short", type=int, default=0,',
     'ap.add_argument("--resend-short", type=int, default=2,'),
    # a latch in a short arm is an early latch: FAIL, not re-sent (gen-inhibit reviewer, 2026-12-11)
    ("a short arm with a latch is re-sent", "        if latch[1] is not None:\n", "        if False:\n"),
    ("the early latch is judged only while a re-send is left", "        if latch[1] is not None:\n",
     "        if latch[1] is not None and tries < resend:\n"),
    ("the early latch is judged without --resend-short",
     "latch = short_latch(arm) if resend and short_delivery(j) else", "latch = short_latch(arm) if short_delivery(j) else"),
    ("the early latch is judged on any arm, short or not",
     "latch = short_latch(arm) if resend and short_delivery(j) else", "latch = short_latch(arm) if resend else"),
    ("an early latch keeps the short INCONCLUSIVE", 'return dict(j, verdict="FAIL", short_verdict=',
     'return dict(j, verdict=j.get("verdict"), short_verdict='),
    ("the early latch's verdict is printed but not recorded", "            arm[\"judge\"] = j = early_latch_judge(j, latch)\n",
     "            j = early_latch_judge(j, latch)\n"),
    ("the early latch's reason and time are not recorded", "                latched_reason=reason, latched_seen_rel_pulses_s=at,\n",
     ""),
    ("the short verdict is not kept", 'short_verdict=j.get("verdict"), short_why=j.get("why"),', ""),
    ("the early latch's arm does not record its latch",
     '            arm["short_latch"] = list(latch)\n            arm["judge"] = j = early_latch_judge',
     '            arm["judge"] = j = early_latch_judge'),
    ("the early latch's why counts the pulses, not the delivery",
     '                    len(pp.get("per_pulse") or []), pp.get("commanded")))',
     '                    pp.get("commanded") or 0, pp.get("commanded")))'),
    # 2026-12-17: --second-witness (gen-inhibit reviewer, after bench run 1fe2)
    ("--second-witness not read: the Kvaser alone", '        elif getattr(a, "second_witness", False):\n',
     "        elif False:\n"),
    ("--second-witness: the PCAN record not passed", '                                     arm.get("pcan_witness_raw"), arm["samples"]',
     '                                     None, arm["samples"]'),
    ("--second-witness: the witnesses' line not printed", '        if j.get("two_witness"):\n            tw = j["two_witness"]\n',
     '        if False:\n            tw = j["two_witness"]\n'),
    ("--second-witness: the record does not name it", '                             if getattr(a, "second_witness", False) else None)',
     "                             if False else None)"),
    # 2026-12-31: at least one arm must have had to trip (gen-inhibit reviewer, after bench run dc15)
    ("must trip: no arm is added", '                rec["arms_added"] += 1\n', "                pass\n"),
    ("must trip: arms added without an end", '            if rec["arms_added"] < resend:\n', '            if rec["arms_added"] < resend + 1:\n'),
    ("must trip: the last arm stays PASS", '            elif j["verdict"] == "PASS":\n                arm["judge"] = j = dict(',
     '            elif False:\n                arm["judge"] = j = dict('),
    ("must trip: the last arm's verdict is not recorded", '                arm["judge"] = j = dict(j, verdict="INCONCLUSIVE", why="%s: %s %s"',
     '                j = dict(j, verdict="INCONCLUSIVE", why="%s: %s %s"'),
    ("must trip: an arm is always added", 'rec["arms_added"] and lacks_must_trip(rec["arms"]):', 'rec["arms_added"]:'),
    ("must trip: asked after the first arm", '        if k + 1 == a.arms + rec["arms_added"] and lacks', "        if lacks"),
    ("must trip: the added arms not printed", '    if rec["arms_added"]:\n', "    if False:\n"),
    ("the bounds not printed", '            b = j.get("count_bounds")\n', "            b = None\n"),
    ("the arm's wire not passed", ', cut=cut, wire=arm["wire"])', ", cut=cut)"),
]


def main():
    if "--mutants" not in sys.argv[1:]:
        checks(load(os.path.join(HERE, "x2_jam_cases.py")))
        print("%d FAIL" % len(FAILS) if FAILS else "all ok")
        return 1 if FAILS else 0
    killed = 0
    src = open(os.path.join(HERE, "x2_jam_cases.py"), encoding="utf-8", newline="").read()
    crlf = "\r\n" in src
    for i, (name, old, new) in enumerate(MUTANTS, 1):
        if crlf:
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        if src.count(old) != 1:
            print("ERROR    m%d %s: the substitution matches %d times" % (i, name, src.count(old)))
            continue
        with tempfile.TemporaryDirectory(prefix="gi-jam-b6ecc-m%d-" % i, dir=gi_paths.scratch("tmp", run=False)) as tmp:
            mp = os.path.join(tmp, "x2_jam_cases.py")
            open(mp, "w", encoding="utf-8", newline="").write(src.replace(old, new))
            env = dict(os.environ, PYTHONPATH=HERE + os.pathsep + os.environ.get("PYTHONPATH", ""))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--module", mp],
                               capture_output=True, text=True, timeout=300, env=env)
        fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        crashed = r.returncode not in (0, 1) or "Traceback" in r.stderr
        if fails and not crashed:
            killed += 1
            print("KILLED   m%d %s  (%d FAIL; %s)" % (i, name, len(fails), fails[0][6:90]))
        else:
            print("%s m%d %s  (rc %d)%s" % ("CRASHED " if crashed else "SURVIVED", i, name, r.returncode,
                                            ("  " + r.stderr.strip().splitlines()[-1]) if crashed and r.stderr.strip() else ""))
    print("%d of %d killed by a check" % (killed, len(MUTANTS)))
    return 0 if killed == len(MUTANTS) else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--module"]:
        checks(load(sys.argv[2]))
        print("%d FAIL" % len(FAILS) if FAILS else "all ok")
        sys.exit(1 if FAILS else 0)
    sys.exit(main())
