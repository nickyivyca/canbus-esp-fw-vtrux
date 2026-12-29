#!/usr/bin/env python3
"""Judge host_runner replays of truck night 1 (2026-12-10) against the SPEC, not a golden.

Gen-inhibit tester, 2026-12-13: the reviewer's job g57 (2026-12-12; spec 12.3 "What only
the truck shows", user Q69 "yes": the truck's records of each night become emulation
cases). The reviewer's ruling of 2026-12-13: the cases whose verdict does not depend on
how an error's interrupts were spread run here, on host_runner; the cases where it does
run on the spec shim, through the device's own interrupt path.

THE CASES. Each is a window of a night-1 witness capture (the Ixxat on the powertrain
bus, listen-only, so it logged no error frames), turned into a scenario by
from_capture.py, with the bus errors the device's status page showed added at their
times. A page read gives drv.bus_error (interrupts) and err_age_ms (the age of the
newest recorded error); each step of drv.bus_error between two reads goes in as that
many errors, at the read's time minus err_age_ms, or, where err_age_ms reads null
(nothing recorded since the key-on), 1 ms before the key-on frame. host_runner's
"bus" count is a count of error EVENTS (gen_inhibit_core.h), so each interrupt is put
in as its own event: the wide reading of spec 7's grouping. No window holds 10 events
within 10 s while live (and so none holds 200, spec 7's threshold from 2026-12-13, Q95),
so the trip 6 verdict is the same for any grouping (spec 7: W 200 us, Q65), and for
either side of the first frame.

  n1-wake1          session 2, cold wake 1: from the device's boot (22:46:32.585, from
                    the page's uptime_ms) for 240 s, through the key-off at 22:50:15
  n1-wake2          session 2, cold wake 2: from the boot (22:53:18.514) for 150 s,
                    through the key-off at 22:55:43
  n1-keycycle-mstart  session 2, wake 3's boot, from 22:59:27.2 for 78 s: a key cycle
                    (off 22:59:37, on 22:59:48), then the M-mode start (shift_lever_pos
                    4 at 23:00:27.734 for one frame, held 4 from 23:00:29.3) and the
                    engine turning from 23:00:36.7
  n1-s1-keycycles   session 1 (constant power), from 21:43:30.0 for 452 s: four key
                    cycles (off 8.0 to 11.6 s) and a fifth key-off at 21:50:39

The windows that start mid-drive (n1-keycycle-mstart, n1-s1-keycycles) arm at their
first frame, as a boot there would: the device goes live 1.5 s after the BMS's first
0x411 (spec 6.2's wake guard), where on night 1 it was already live or latched.

WHAT IS JUDGED. Each case carries its expectation worked out by hand from the
scenario's frames, per the spec, as a list of (kind, time) in order:
  live    the gate passes (spec 7, all ten conditions): the frame that releases it,
          here the first 0x411 that counts after spec 6.2's wake guard (the BMS wakes
          at the first 0x411 after boot or after 0x411 was not fresh; a reading counts
          from 1.5 s after the wake), with 0x440 reading closed before it
  trip3   "inverter lost" (spec 7 trip 3, evidence rule): the first 0x051 after 0x471's
          freshness window (0.5 s) expired; the key must read off first (12.4 row
          "the end-of-drive ordering (key reads 0 before the stale trip)", 7.1)
  clear   a key-off -> key-on clears the latch (7.1): the 0x592 frame reading on
  m_mode  shift_lever_pos == 4 latches the M-mode release (6.1, 6.4): the first 0x639
          reading 4; no debounce
The trace's transitions (from its STATE lines) must be the same kinds in the same
order, each at the hand's frame or by the next received frame (one worker pass).
Trip 6 is judged by spec_expect_check.due(), the one model of spec 7 "How the window
moves": over each live interval it must give the hand's answer (here: none due), or
the case is an ERROR (the model or the hand is wrong), never a pass. Each hand time
must be a frame time in the scenario, or the case is an ERROR.

Each case runs twice: armed in INHIBIT (mode 3) and in PASSIVE (mode 4), the mode
night 1 ran in. Spec 3.1: PASSIVE runs the INHIBIT decision, so the hand is the same.

    make && python3.13 -B night1_spec_check.py [--project-dir DIR] [--scn-dir DIR]
    python3.13 -B night1_spec_check.py --selftest   # the judge, no runner, no captures
    python3.13 -B night1_spec_check.py --mutants [--scn-dir DIR]
--scn-dir keeps the emitted scenarios there and reuses them (a capture of 345 MB takes
minutes to parse); without it they go in a folder under scratch/ that is removed at
the end. Exit 0 only when every case PASSes in both modes.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import spec_expect_check as SE  # noqa: E402  the trip 6 model, in one place

RUNNER = os.path.join(HERE, "host_runner")
TRUCK = os.path.join("projects", "vtrux", "notes", "artifacts", "gen-inhibit-truck", "runs")
S2 = "witness_20261210T224521.asc"
S1 = "witness_20261210T213651.asc"
S = 1000000
MODES = ((3, "INHIBIT"), (4, "PASSIVE"))

CASES = [
    dict(name="n1-wake1", cap=S2, at=0.376, dur=240.0, chan=1,
         # page 22:47:23.477: uptime_ms 50892, drv.bus_error 1, err_age_ms 50496 -> uptime 0.396 s
         errs=[(0.396, 1)],
         hand=[("live", 1.554676),     # BMS wake 0.008818 + 1.5 s; 0x440 closed 1.090750
               ("trip3", 223.555047)],  # key off 222.784827; 0x471 last 223.054124 + 0.5 s
         why="cold wake 1"),
    dict(name="n1-wake2", cap=S2, at=406.311, dur=150.0, chan=1,
         # page 22:53:20.817: uptime_ms 2303, drv.bus_error 1, err_n 1, err_age_ms 1826 -> 0.477 s
         errs=[(0.477, 1)],
         hand=[("live", 1.576445),     # BMS wake 0.036049 + 1.5 s; 0x440 closed 1.163368
               ("trip3", 146.086125)],  # key off 145.268012; 0x471 last 145.582572 + 0.5 s
         why="cold wake 2"),
    dict(name="n1-keycycle-mstart", cap=S2, at=775.0, dur=78.0, chan=1,
         errs=[(20.904, 5),   # page 22:59:48.149: +5, err_age_ms null: before the key-on frame
               (21.466, 1),   # page 22:59:49.151: +1, err_age_ms 491
               (60.589, 2),   # page 23:00:28.198: +2, err_age_ms 415
               (61.254, 1),   # page 23:00:29.189: +1, err_age_ms 741
               (72.769, 1),   # page 23:00:40.206: +1, err_age_ms 243
               (73.579, 1),   # page 23:00:41.216: +1, err_age_ms 443
               (76.708, 1)],  # page 23:00:44.207: +1, err_age_ms 306
         hand=[("live", 1.528465),     # BMS wake 0.026893 + 1.5 s; 0x440 closed 0.010271
               ("trip3", 10.448309),   # key off 9.703440; 0x471 last 9.939832 + 0.5 s
               ("clear", 20.905133),   # 0x592 reads on
               ("live", 22.495930),    # BMS wake 20.959031 + 1.5 s; 0x440 closed 22.129114
               ("m_mode", 60.540499)],  # 0x639 reads 4 (for one frame; held 4 from 62.131824)
         why="key cycle, then the M-mode start"),
    dict(name="n1-s1-keycycles", cap=S1, at=398.0, dur=452.0, chan=1,
         errs=[(50.393, 5),   # page 21:44:20.446: +5, err_age_ms 68
               (237.581, 4),  # page 21:47:27.614: +4, err_age_ms 51
               (238.155, 1),  # page 21:47:28.618: +1, err_age_ms 481
               (278.533, 4),  # page 21:48:08.679: +4, err_age_ms 165
               (312.506, 4),  # page 21:48:42.736: +4, err_age_ms null: before the key-on frame
               (313.088, 2)],  # page 21:48:43.751: +2, err_age_ms 684
         hand=[("live", 1.532792),     # BMS wake 0.031479 + 1.5 s; 0x440 closed 0.014853
               ("trip3", 42.664439),   # key off 41.806940; 0x471 last 42.162818 + 0.5 s
               ("clear", 49.807696),
               ("live", 51.445760),    # BMS wake 49.908404 + 1.5 s; 0x440 closed 51.078276
               ("trip3", 229.397186),  # key off 228.665483; 0x471 last 228.883978 + 0.5 s
               ("clear", 237.565610),
               ("live", 239.218079),   # BMS wake 237.681059 + 1.5 s; 0x440 closed 238.851289
               ("trip3", 267.794729),  # key off 266.935978; 0x471 last 267.287277 + 0.5 s
               ("clear", 278.150256),
               ("live", 279.712015),   # BMS wake 278.175245 + 1.5 s; 0x440 closed 279.345280
               ("trip3", 302.235761),  # key off 301.498967; 0x471 last 301.725511 + 0.5 s
               ("clear", 312.507414),
               ("live", 314.111281),   # BMS wake 312.574400 + 1.5 s; 0x440 closed 313.744499
               ("trip3", 430.419373)],  # key off 429.693178; 0x471 last 429.911992 + 0.5 s
         why="session 1 key cycles"),
]

STATE_RE = re.compile(r"^(\d+) STATE mode=(\d+) live=(\d) block=(.*?) abort=(.*?) latched=(\d) "
                      r"disabled=(\d) dcode=(\S*) .*?\bkey=(\d)")
FRAME_RE = re.compile(r"^f (\d+) ")


def trip_name(abort):
    if "inverter lost" in abort:
        return "trip3"
    if SE.TRIP6 in abort:
        return "trip6"
    return "other:" + abort


# ----------------------------------------------------------------- the scenario

def with_errors(base, errs, mode):
    """The emitted scenario with its mode line set and the error events added as
    cumulative "bus" counts, in time order (a bus line before a frame at the same time)."""
    out, adds, n = [], [], 0
    for t, k in sorted(errs):
        n += k
        adds.append((int(round(t * S)), "bus %d 1 1 1 %d" % (int(round(t * S)), n)))
    for ln in base.splitlines():
        m = re.match(r"^mode 0 3 (\d+)$", ln)
        if m:
            out.append("mode 0 %d %s" % (mode, m.group(1)))
            continue
        fm = FRAME_RE.match(ln) or re.match(r"^end (\d+)", ln)
        if fm:
            t = int(fm.group(1))
            while adds and adds[0][0] <= t:
                out.append(adds.pop(0)[1])
        out.append(ln)
    if adds:
        raise ValueError("errors after the scenario's end: %s" % adds)
    if not any(ln.startswith("mode 0 %d " % mode) for ln in out):
        raise ValueError("no 'mode 0 3 <offset>' line to set")
    return "\n".join(out) + "\n"


def emit(case, scn_dir, project_dir):
    """The base scenario (from_capture.py, INHIBIT armed at 0), reused if the file in
    scn_dir names the same window and channel."""
    path = os.path.join(scn_dir, case["name"] + ".base.scn")
    want = ["# replay of %s" % case["cap"],
            "# window [%.3f, %.3f) s of the capture, rebased to 0" % (case["at"], case["at"] + case["dur"]),
            "# channel: %d" % case["chan"]]
    if os.path.isfile(path):
        head = open(path, encoding="utf-8").read().splitlines()[:3]
        if head == want:
            return path
    import from_capture as FC
    import project_dir as PD
    parse = FC.load_parser(project_dir)
    log = os.path.join(PD.resolve(project_dir), TRUCK, case["cap"])
    rc = FC.do_emit(parse, log, case["at"], case["dur"], path, FC.RELEVANT, 0.0, 3, case["chan"],
                    "night 1 (2026-12-10), %s: night1_spec_check.py case %s" % (case["why"], case["name"]))
    if rc:
        raise SystemExit("from_capture: no frames for %s" % case["name"])
    return path


# ------------------------------------------------------------------ the trace

def transitions(trace):
    """[(kind, t_us)] from the STATE lines: live, a latch (trip3 / trip6 / other:<reason>),
    a section 6 release (its dcode, e.g. m_mode), clear (every latch gone)."""
    out, prev = [], None
    for ln in trace.splitlines():
        m = STATE_RE.match(ln)
        if not m:
            continue
        s = dict(t=int(m.group(1)), live=m.group(3) == "1", abort=m.group(5),
                 latched=m.group(6) == "1", disabled=m.group(7) == "1", dcode=m.group(8))
        if prev is not None:
            if s["live"] and not prev["live"]:
                out.append(("live", s["t"]))
            if s["latched"] and not prev["latched"]:
                out.append((trip_name(s["abort"]), s["t"]))
            if s["disabled"] and not prev["disabled"]:
                out.append((s["dcode"] or "disabled", s["t"]))
            if (prev["latched"] or prev["disabled"]) and not (s["latched"] or s["disabled"]):
                out.append(("clear", s["t"]))
        prev = s
    return out


def live_intervals(trs, end):
    out, start = [], None
    for k, t in trs:
        if k == "live" and start is None:
            start = t
        elif k != "live" and k != "clear" and start is not None:
            out.append((start, t))
            start = None
    if start is not None:
        out.append((start, end))
    return out


# ------------------------------------------------------------------ the judge

def judge(case, scn, trace):
    """(verdict, [detail lines]): PASS, FAIL or ERROR."""
    st = SE.Stimulus(scn)
    frames = sorted({int(m.group(1)) for m in map(FRAME_RE.match, scn.splitlines()) if m})
    fset = set(frames)
    hand = [(k, int(round(t * S))) for k, t in case["hand"]]
    bad = [(k, t) for k, t in hand if t not in fset]
    if bad:
        return "ERROR", ["hand time(s) not a frame of the scenario: %s" % bad]

    def next_frame(t):
        import bisect
        i = bisect.bisect_right(frames, t)
        return frames[i] if i < len(frames) else t

    trs = transitions(trace)
    lines, verdict = [], "PASS"
    # trip 6: the model must agree with the hand over every live interval of the trace
    hand6 = [t for k, t in hand if k == "trip6"]
    for a, b in live_intervals(trs, st.end):
        d = SE.due(st, a, b)
        want = next((t for t in hand6 if a <= t <= b), None)
        if d != want:
            return "ERROR", ["trip 6 over live %d..%d us: the model says due %s, the hand %s: one is wrong"
                             % (a, b, d, want)]
    if [k for k, _t in trs] != [k for k, _t in hand]:
        return "FAIL", ["transitions %s" % [("%s" % k, t) for k, t in trs],
                        "the hand     %s" % hand]
    for (k, t), (_hk, h) in zip(trs, hand):
        hi = next_frame(h)
        if not h <= t <= hi:
            verdict = "FAIL"
            lines.append("%s at %d us, the hand %d us (by the next frame, %d us)" % (k, t, h, hi))
        else:
            lines.append("%s at %d us (hand %d)" % (k, t, h))
        if k in ("trip3",):
            keys = [on for tk, on in st.keys if tk <= t]
            if not keys or keys[-1]:
                verdict = "FAIL"
                lines.append("  %s latched at %d us with the key reading on: spec 7.1 wants the key "
                             "read 0 first" % (k, t))
    return verdict, lines


def run_case(runner, case, base_path, mode, cfg=()):
    scn = with_errors(open(base_path, encoding="utf-8").read(), case["errs"], mode)
    if cfg:
        scn = "".join("cfg %s %s\n" % kv for kv in cfg) + scn
    r = subprocess.run([runner], input=scn, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        return "ERROR", ["host_runner rc %d: %s" % (r.returncode, r.stderr.strip()[:300])]
    return judge(case, scn, r.stdout)


# ------------------------------------------------------------------- selftest

def selftest():
    """The judge against hand-made scenarios and traces: the right observation passes,
    each wrong one fails or errors."""
    scn = "\n".join(["mode 0 3 500",
                     "f 100000 592 8 1000000000000000",
                     "f 1000000 411 8 4E20000000000000",
                     "f 1010000 051 6 0800807FFF00",
                     "f 2000000 592 8 0000000000000000",
                     "f 2600000 051 6 0800807FFF01",
                     "f 2610000 051 6 0800807FFF02",
                     "end 4000000"]) + "\n"
    case = dict(name="t", hand=[("live", 1.0), ("trip3", 2.6)], errs=[])

    def st_line(t, live, latched=0, abort="", disabled=0, dcode="", key=1):
        return ("%d STATE mode=3 live=%d block=x abort=%s latched=%d disabled=%d dcode=%s susp=0 "
                "fb_ever=1 key=%d socv=1 socsince=1" % (t, live, abort, latched, disabled, dcode, key))
    INV = "0x471 stopped while 0x051 still live -- inverter lost"
    good = [st_line(0, 0, key=0), st_line(1000000, 1), st_line(2600000, 0, 1, INV, key=0)]
    checks = []

    def expect(what, trace, want, c=case, s=scn):
        got, det = judge(c, s, "\n".join(trace))
        checks.append((got == want, what, got, want, det))

    expect("right observation", good, "PASS")
    expect("live 1 us before the hand", [good[0], st_line(999999, 1), good[2]], "FAIL")
    expect("live after the next frame", [good[0], st_line(1010001, 1), good[2]], "FAIL")
    expect("live by the next frame", [good[0], st_line(1010000, 1), good[2]], "PASS")
    expect("trip3 missing", good[:2], "FAIL")
    expect("wrong reason", [good[0], good[1], st_line(2600000, 0, 1, "VCM fault active", key=0)], "FAIL")
    expect("trip 6 latched", [good[0], good[1], st_line(2600000, 0, 1, SE.TRIP6, key=0)], "FAIL")
    expect("m_mode for trip3", [good[0], good[1], st_line(2600000, 0, 0, "", 1, "m_mode", key=0)], "FAIL")
    keyon = scn.replace("f 2000000 592 8 0000000000000000", "f 2000000 592 8 1000000000000000")
    expect("trip3 with the key on", good, "FAIL", s=keyon)
    expect("extra live after the trip", good + [st_line(2610000, 1, key=0)], "FAIL")
    # 10 steps of 20 errors 1 ms apart: 200, trip 6 at 200 (spec 7, Q95; 10 of 1 until 2026-12-13)
    tenerr = "".join("bus %d 1 1 1 %d\n" % (1100000 + 1000 * i, (i + 1) * SE.ERR_STEP) for i in range(10))
    expect("200 errors while live: the model disagrees with the hand", good, "ERROR",
           s=scn.replace("f 2000000", tenerr + "f 2000000"))
    expect("hand time not a frame", good, "ERROR",
           c=dict(case, hand=[("live", 1.0005), ("trip3", 2.6)]))
    c6 = dict(case, hand=[("live", 1.0), ("trip6", 1.109)])
    s6 = scn.replace("f 2000000", tenerr.replace("bus 1109000", "f 1109000 051 6 0800807FFF03\nbus 1109000")
                     + "f 2000000")
    expect("trip 6 due and latched", [good[0], good[1], st_line(1109000, 0, 1, SE.TRIP6)], "PASS", c=c6, s=s6)
    expect("trip 6 due, latched by the next frame", [good[0], good[1], st_line(2000000, 0, 1, SE.TRIP6)],
           "PASS", c=c6, s=s6)
    expect("trip 6 due, latched after the next frame", [good[0], good[1], st_line(2600000, 0, 1, SE.TRIP6)],
           "FAIL", c=c6, s=s6)
    # transitions
    tr = transitions("\n".join([good[0], good[1], st_line(5, 0, 1, INV), st_line(6, 0, 0),
                                st_line(7, 0, 0, "", 1, "m_mode"), st_line(8, 0, 0)]))
    checks.append((tr == [("live", 1000000), ("trip3", 5), ("clear", 6), ("m_mode", 7), ("clear", 8)],
                   "transitions", tr, "", []))
    # errors into the scenario
    w = with_errors("mode 0 3 500\nf 10 051 6 00\nf 30 051 6 00\nend 40\n", [(0.00003, 2), (0.00001, 1)], 4)
    checks.append((w == "mode 0 4 500\nbus 10 1 1 1 1\nf 10 051 6 00\nbus 30 1 1 1 3\nf 30 051 6 00\nend 40\n",
                   "with_errors", repr(w), "", []))
    try:
        with_errors("mode 0 3 500\nf 10 051 6 00\nend 40\n", [(0.0001, 1)], 3)
        checks.append((False, "error after the end refused", "accepted", "", []))
    except ValueError:
        checks.append((True, "error after the end refused", "", "", []))
    nok = 0
    for ok, what, got, want, det in checks:
        print("%s %-55s %s%s" % ("ok  " if ok else "BAD ", what, got, "" if ok else " (want %s) %s" % (want, det)))
        nok += not ok
    print("\n%d of %d selftest checks ok" % (len(checks) - nok, len(checks)))
    return 1 if nok else 0


# -------------------------------------------------------------------- mutants

# Each must make at least one case not PASS. cfg mutants go to host_runner's cfg
# directives; core mutants edit a copy of the core, (file, edits) as product_mutants.py's.
CFG_MUTANTS = {
    "C1_fresh_600ms": [("fresh_us", 600000)],       # trip 3 100 ms late
    "C2_trip6_at_1": [("err_min_trip", 1)],         # the first error event trips
    "C3_trip6_at_5": [("err_min_trip", 5)],         # 5 events in 10 s trip
}
CORE_MUTANTS = {
    "K1_wake_guard_1s": ("firmware/main/gen_inhibit_core.c", [(
        "c->soc_wake_guard_us = 1500000;", "c->soc_wake_guard_us = 1000000;")]),
    "K2_keyon_keeps_abort": ("firmware/main/gi_inhibit.c", [(
        "    inh->abort_latched = false;\n    inh->abort_reason  = GI_ABORT_NONE;\n    inh->disabled      = false;",
        "    inh->abort_reason  = GI_ABORT_NONE;\n    inh->disabled      = false;")]),
    "K3_no_m_mode": ("firmware/main/gi_inhibit.c", [(
        "        if (pos == GI_MMODE_VALUE)\n#endif", "        if (pos == GI_MMODE_VALUE + 9)\n#endif")]),
}


def _rm(path):
    def onerr(func, p, _exc):
        os.chmod(p, 0o700)
        func(p)
    try:
        shutil.rmtree(path, onerror=onerr)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def build_runner(coredir, out):
    import importlib.util
    p = os.path.join(os.path.dirname(HERE), "diag_host", "diag_host.py")
    spec = importlib.util.spec_from_file_location("gi_diag_host", p)
    dh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dh)
    cmd = [os.environ.get("CC", "gcc"), "-std=c11", "-O2", "-o", out, os.path.join(HERE, "host_runner.c")]
    cmd += dh.core_args(coredir)
    cmd += dh.args(wrap=True, table_c=os.path.join(coredir, "gi_diag_table.c"))
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stdout.write(r.stderr)
        raise SystemExit("mutant build failed: %s" % out)
    return out


def all_cases(runner, bases, cfg=()):
    return [(c["name"], name, run_case(runner, c, bases[c["name"]], m, cfg)[0])
            for c in CASES for m, name in MODES]


def mutants(bases, tmp):
    core = os.path.normpath(os.path.join(HERE, "..", "..", "firmware", "main"))
    ctl = build_runner(core, os.path.join(tmp, "host_runner_ctl"))
    got = all_cases(ctl, bases)
    ok = all(v == "PASS" for *_x, v in got)
    print("%s control: %d of %d PASS" % ("ok      " if ok else "ERROR   ",
                                         sum(v == "PASS" for *_x, v in got), len(got)))
    if not ok:
        return 1
    caught, total = 0, 0
    for name, cfg in sorted(CFG_MUTANTS.items()):
        total += 1
        hits = ["%s/%s %s" % (c, m, v) for c, m, v in all_cases(ctl, bases, cfg) if v != "PASS"]
        caught += bool(hits)
        print("%s %s  (%s)" % ("CAUGHT  " if hits else "SURVIVED", name, ", ".join(hits) or "every case PASS"))
    for name, (f, edits) in sorted(CORE_MUTANTS.items()):
        total += 1
        d = os.path.join(tmp, name)
        shutil.copytree(core, d)
        p = os.path.join(d, os.path.basename(f))
        src = open(p, encoding="utf-8", newline="").read()
        if any(src.count(old) != 1 for old, _n in edits):
            print("ERROR    %s: an edit does not match exactly once" % name)
            return 1
        for old, new in edits:
            src = src.replace(old, new)
        open(p, "w", encoding="utf-8", newline="").write(src)
        hits = ["%s/%s %s" % (c, m, v)
                for c, m, v in all_cases(build_runner(d, os.path.join(d, "host_runner")), bases)
                if v != "PASS"]
        caught += bool(hits)
        print("%s %s  (%s)" % ("CAUGHT  " if hits else "SURVIVED", name, ", ".join(hits) or "every case PASS"))
    print("\n%d of %d mutants caught" % (caught, total))
    return 0 if caught == total else 1


# ----------------------------------------------------------------------- main

def main():
    if "--selftest" in sys.argv:
        return selftest()
    args = sys.argv[1:]

    def opt(k):
        return args[args.index(k) + 1] if k in args else None
    project_dir, scn_dir = opt("--project-dir"), opt("--scn-dir")
    top = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], capture_output=True,
                         text=True).stdout.strip()
    root = os.path.join(top, "scratch", "gen-inhibit-tests")
    os.makedirs(root, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="night1_spec_check-", dir=root)
    try:
        if scn_dir:
            os.makedirs(scn_dir, exist_ok=True)
        bases = {c["name"]: emit(c, scn_dir or tmp, project_dir) for c in CASES}
        if "--mutants" in args:
            return mutants(bases, tmp)
        if not os.path.isfile(RUNNER):
            raise SystemExit("no %s: run make first" % RUNNER)
        worst = 0
        for c in CASES:
            for m, mname in MODES:
                v, lines = run_case(RUNNER, c, bases[c["name"]], m)
                print("[%-5s] %-20s %-7s %s" % (v, c["name"], mname, c["why"]))
                for ln in lines:
                    print("          " + ln)
                worst |= v != "PASS"
        return 1 if worst else 0
    finally:
        _rm(tmp)


if __name__ == "__main__":
    sys.exit(main())
