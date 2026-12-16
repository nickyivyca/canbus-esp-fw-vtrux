#!/usr/bin/env python3
"""Judge the gate review fix batch's host rows against the SPEC, not a golden.

Gen-inhibit tester, 2026-12-09 (the gen-inhibit reviewer's go of 2026-12-09, user
Q44). Three spec 12.4 rows added 2026-12-08 (user), host half:

  F2   "A key-on resets the once-heard rules" (7 trips 3, 5; 7.1): armed and not
       live, 0x471 and 0x054 heard and then silent, a key-off -> key-on with
       nothing latched, the contactors close with 0x471 still silent: the device
       goes live, and trips 3 and 5 do not fire until 0x471 or 0x054 has been
       heard again and gone quiet.
  F7   "A low SoC holds the gate" (6.2; 7 condition 2): the contactors close
       with counting 0x411 readings below 21.00 %: the device never goes live,
       arm_block reads 16, and the low-SoC release latches at the 5th reading; a
       reading at 21.00 % or more lets it go live.
  Q41  "The BMS wake guard" (6.2): wrong low readings that go on past the
       contactor close, within 1.5 s of the BMS wake, count toward nothing and
       do not let the device go live; the first reading 1.5 s or more after the
       wake counts.

Each row is a scenario built here (not in scenarios/, so run_tests.py gives it
no golden) and replayed through host_runner on main/gen_inhibit_core.c. The
expected times come from the scenario's construction and the spec's rules, worked
by hand in each scenario's EXPECT text: the arm comes before any 0x411, so the BMS
wakes at the first 0x411 (spec 6.2); the SoC-valid marker is set at the first
0x440 that reads closed; a reading counts when the marker is set and it arrived
1.5 s or more after the wake ("less than 1.5 s after" is ignored).

What is read from the trace: `live=` and `disabled=` on the STATE lines, the
abort code of each `EV ABORT` (the core's gi_abort_t, which is diag_abort_reason:
4 inverter_lost, 11 stale_rpm), and diag_arm_block from every 0x7F8, decoded by
name through gi_diag on the schema the trace's own schema pages state (16 soc_low).

Verdicts: PASS, FAIL (observed against the spec), INCONCLUSIVE (the case could
not show the rule: a judged 0x7F8 missing from a window it needs, or no trace).

    make && python3 gate_fix_check.py
    python3 gate_fix_check.py --selftest
    python3 gate_fix_check.py --control <firmware/main of a core before the fix batch>
The control builds host_runner against that core and requires every row to FAIL
(the can-fail on product code: gen-inhibit/main 25e10584's core has none of the
three fixes). Exit 0 only if every row PASSes (with --control, every row FAILs).
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "tools", "bench")))
import make_scenarios as M  # noqa: E402  the frame helpers only; nothing is written
import gi_diag  # noqa: E402  the diag DBCs, by schema byte

RUNNER = os.path.join(HERE, "host_runner")
S, MS = M.S, M.MS
ABORT_INVERTER_LOST = 4      # diag_abort_reason (DBC VAL_ 2040)
ABORT_STALE_RPM = 11
ARM_BLOCK_SOC_LOW = 16       # diag_arm_block, schema 10 on
SOC_LOW_RAW = 2099           # 20.99 %, 0x411 scale 0.01 %
SOC_21_RAW = 2100            # 21.00 %
SOC_OK_RAW = 5000
GUARD = 1500 * MS            # spec 6.2
TRIP_SLACK = 150 * MS        # test tolerance: a trip lands at the first check after
                             # the 0.5 s window ends; frames arrive every 20 ms

STATE_RE = re.compile(r"^(\d+) STATE mode=(\d+) live=(\d) block=(.*?) abort=(.*?) latched=(\d) "
                      r"disabled=(\d) dcode=(\S*)")
EV_RE = re.compile(r"^(\d+) EV (\w+) a=(-?\d+)")


# ------------------------------------------------------------- scenarios --

def _bg(t0, t1, contactor_close, soc_fn, soc_period, soc_t0=None, extra=()):
    """The interlock set over [t0, t1): 0x051 50 Hz, key on 10 Hz, 0x617 4 Hz,
    0x639 20 Hz, 0x5A0 10 Hz (count 0; spec 7 condition 11, Q96), 0x440 open
    until contactor_close and closed (11) from it, and 0x411 every soc_period
    from soc_t0 with the raw value soc_fn(t)."""
    L = ["mode 0 3 500"]                                   # armed before any frame
    L += M.cmd_train(t0, t1, 20 * MS)
    L += M.failcount_train(t0, t1)
    L += M.periodic(t0, t1, 250 * MS, lambda t: M.fault(t, 0xC8))
    L += M.periodic(t0, t1, 50 * MS, lambda t: M.shift(t, 2))
    L += M.periodic(t0, t1, 50 * MS, lambda t: M.contactor(t, 11 if t >= contactor_close else 0))
    L += M.periodic(soc_t0 if soc_t0 is not None else t0, t1, soc_period, lambda t: M.soc(t, soc_fn(t)))
    L += list(extra)
    return L


def _key(segments):
    """0x592 at 10 Hz: [(t0, t1, on)]."""
    out = []
    for t0, t1, on in segments:
        out += M.key_train(t0, t1, on)
    return out


def scn_soc_low_holds():
    """F7. 0x411 every 400 ms from 1.0 s, all 20.99 %; contactors closed from 1.0 s.
    Wake at 1.0 s; counting readings from 2.6 s (the first at or after 2.5 s): 2.6,
    3.0, 3.4, 3.8, 4.2 s. EXPECT: never live; arm_block 16 on a 0x7F8 between the
    first counting reading and the 5th; the release latches at 4.2 s (the 5th),
    not before."""
    L = _bg(1 * S, 7 * S, 1 * S, lambda t: SOC_LOW_RAW, 400 * MS) + _key([(1 * S, 7 * S, True)])
    L += ["end %d" % (7 * S)]
    counting = [t for t in _soc_times(L) if t >= 1 * S + GUARD]
    return M.sorted_directives(L), {"first": counting[0], "fifth": counting[4]}


def scn_soc_21_lets_live():
    """F7. As soc-low-holds-gate, but the 5th counting reading (4.2 s) reads 21.00 %
    and every reading after it too. EXPECT: not live before 4.2 s; live at 4.2 s;
    arm_block 16 on a 0x7F8 between 2.6 and 4.2 s; no release (4 low readings)."""
    t21 = 4200 * MS
    L = _bg(1 * S, 7 * S, 1 * S, lambda t: SOC_21_RAW if t >= t21 else SOC_LOW_RAW, 400 * MS)
    L += _key([(1 * S, 7 * S, True)]) + ["end %d" % (7 * S)]
    counting = [t for t in _soc_times(L) if t >= 1 * S + GUARD]
    assert counting[4] == t21
    return M.sorted_directives(L), {"first": counting[0], "t21": t21}


def scn_wake_guard():
    """Q41. 0x411 every 100 ms from 1.0 s (the wake): 15.00 % up to 2.4 s, 50.00 %
    from 2.5 s. Contactors closed from 1.5 s, so 10 low readings (1.5-2.4 s) come
    after the close, all within 1.5 s of the wake. EXPECT: no release, ever; not
    live before 2.5 s; live at 2.5 s, the first reading 1.5 s after the wake."""
    L = _bg(1 * S, 5 * S, 1500 * MS, lambda t: 1500 if t < 2500 * MS else SOC_OK_RAW, 100 * MS)
    L += _key([(1 * S, 5 * S, True)]) + ["end %d" % (5 * S)]
    return M.sorted_directives(L), {"wake": 1 * S, "live": 2500 * MS}


def scn_wake_guard_edge():
    """Q41, the edge. As soc-wake-guard, but the 0x411 train runs 1 ms early from
    2.4 s on: 15.00 % up to 2.399 s, 50.00 % from 2.499 s (1.499 s after the wake,
    inside the guard) and 2.599 s. EXPECT: not live at 2.499 s; live at 2.599 s."""
    times = [1 * S + k * 100 * MS for k in range(14)] + [2399 * MS + k * 100 * MS for k in range(27)]
    L = _bg(1 * S, 5 * S, 1500 * MS, lambda t: 0, 10 * S, soc_t0=99 * S)      # no train from _bg
    L += [M.soc(t, 1500 if t < 2499 * MS else SOC_OK_RAW) for t in times if t < 5 * S]
    L += _key([(1 * S, 5 * S, True)]) + ["end %d" % (5 * S)]
    return M.sorted_directives(L), {"wake": 1 * S, "live": 2599 * MS, "early": 2499 * MS}


def scn_wake_guard_low_counts():
    """Q41, the release side. 0x411 every 100 ms from 1.0 s, all 15.00 %; contactors
    closed from 1.5 s. The readings at 1.5-2.4 s are within the guard and count for
    nothing; the reading at 2.5 s is the first that counts (exactly 1.5 s after the
    wake). EXPECT: never live; the release latches at 2.9 s (the 5th counting
    reading: 2.5, 2.6, 2.7, 2.8, 2.9 s), not before and not later."""
    L = _bg(1 * S, 5 * S, 1500 * MS, lambda t: 1500, 100 * MS)
    L += _key([(1 * S, 5 * S, True)]) + ["end %d" % (5 * S)]
    return M.sorted_directives(L), {"fifth": 2900 * MS}


def scn_keyon_once_heard(which):
    """F2. Armed at 0, contactors open until 5.0 s, so not live before it. The GENE
    frames ("both": 0x471 and 0x054; "rpm": 0x054 alone) at 100 Hz over 1.0-2.0 s,
    then silent; the key off over 3.0-4.0 s and on again, with nothing latched; the
    contactors close at 5.0 s with the GENE frames still silent; they come back over
    8.0-9.0 s and stop. EXPECT: live from the close (by 5.2 s) and no abort before
    9.0 s; then trip 3 (both: inverter lost, 4) or trip 5 (rpm: stale rpm, 11), first
    and within 9.5 s +0/+150 ms (the 0.5 s window from the last frame at 8.99 s)."""
    gene = []
    for a, b in ((1 * S, 2 * S), (8 * S, 9 * S)):
        gene += M.periodic(a, b, 10 * MS, lambda t: M.gene(t, 0))
        if which == "both":
            gene += M.periodic(a, b, 10 * MS, M.fb)
    L = _bg(1 * S, 12 * S, 5 * S, lambda t: SOC_OK_RAW, 50 * MS, extra=gene)
    L += _key([(1 * S, 3 * S, True), (3 * S, 4 * S, False), (4 * S, 12 * S, True)])
    L += ["end %d" % (12 * S)]
    last = max(int(ln.split()[1]) for ln in gene)
    return M.sorted_directives(L), {
        "close": 5 * S, "back": 8 * S, "trip_at": last + 500 * MS,
        "code": ABORT_INVERTER_LOST if which == "both" else ABORT_STALE_RPM}


def _soc_times(lines):
    return sorted(int(p[1]) for p in (ln.split() for ln in lines) if p[0] == "f" and p[2] == "411")


# ------------------------------------------------------------ the trace --

def parse(trace_lines, schemas=None):
    """(states, aborts, arm_blocks): [(t, live, disabled)], [(t, code)], [(t, value)]."""
    states, aborts = [], []
    for ln in trace_lines:
        m = STATE_RE.match(ln)
        if m:
            states.append((int(m.group(1)), m.group(3) == "1", m.group(7) == "1"))
            continue
        m = EV_RE.match(ln)
        if m and m.group(2) == "ABORT":
            aborts.append((int(m.group(1)), int(m.group(3))))
    frames = [(int(m.group("t")), int(m.group("id"), 16), m.group("data"))
              for m in (gi_diag.TRACE_RE.match(ln) for ln in trace_lines) if m]
    pages, _dec = gi_diag.decode_pages(frames, schemas, decode_choices=False)
    blocks = [(t, int(pg["diag_arm_block"])) for t, i, pg in pages if i == 0x7F8 and pg]
    return states, aborts, blocks


def first(states, idx):
    return next((s[0] for s in states if s[idx]), None)


def _ms(t):
    return "none" if t is None else "%.3f s" % (t / 1e6)


# ------------------------------------------------------------- the judges --

def judge_soc_low_holds(parsed, exp):
    states, _ab, blocks = parsed
    bad = []
    tl, td = first(states, 1), first(states, 2)
    if tl is not None:
        bad.append("live at %s (want never: every counting reading is below 21.00 %%)" % _ms(tl))
    if td != exp["fifth"]:
        bad.append("release latched at %s (want %s, the 5th counting reading)" % (_ms(td), _ms(exp["fifth"])))
    win = [v for t, v in blocks if exp["first"] <= t < exp["fifth"]]
    if bad:
        return "FAIL", "; ".join(bad)
    if not win:
        return "INCONCLUSIVE", "no 0x7F8 between the first counting reading and the 5th"
    if any(v != ARM_BLOCK_SOC_LOW for v in win):
        return "FAIL", "diag_arm_block %s between %s and %s (want 16 soc_low)" % (
            sorted(set(win)), _ms(exp["first"]), _ms(exp["fifth"]))
    return "PASS", "never live; arm_block 16 on %d 0x7F8; release at %s, the 5th counting reading" % (
        len(win), _ms(td))


def judge_soc_21_lets_live(parsed, exp):
    states, _ab, blocks = parsed
    tl, td = first(states, 1), first(states, 2)
    bad = []
    if tl != exp["t21"]:
        bad.append("live at %s (want %s, the first reading at 21.00 %%)" % (_ms(tl), _ms(exp["t21"])))
    if td is not None:
        bad.append("release latched at %s (want none: 4 low readings)" % _ms(td))
    win = [v for t, v in blocks if exp["first"] <= t < exp["t21"]]
    if bad:
        return "FAIL", "; ".join(bad)
    if not win:
        return "INCONCLUSIVE", "no 0x7F8 between the first counting reading and the 21.00 % one"
    if any(v != ARM_BLOCK_SOC_LOW for v in win):
        return "FAIL", "diag_arm_block %s before the 21.00 %% reading (want 16)" % sorted(set(win))
    return "PASS", "arm_block 16 on %d 0x7F8 while 20.99 %%; live at %s, the 21.00 %% reading" % (
        len(win), _ms(tl))


def judge_wake_guard(parsed, exp):
    states, _ab, blocks = parsed
    tl, td = first(states, 1), first(states, 2)
    bad = []
    if td is not None:
        bad.append("release latched at %s (want none: every low reading is within 1.5 s of the wake)" % _ms(td))
    if tl != exp["live"]:
        bad.append("live at %s (want %s, the first reading 1.5 s or more after the wake)"
                   % (_ms(tl), _ms(exp["live"])))
    if bad:
        return "FAIL", "; ".join(bad)
    rec = sorted(set(v for t, v in blocks if exp["wake"] <= t < exp["live"]))
    return "PASS", "no release; live at %s%s (recorded: diag_arm_block %s in the guard)" % (
        _ms(tl), " not %s" % _ms(exp["early"]) if "early" in exp else "", rec)


def judge_low_counts(parsed, exp):
    states, _ab, _bl = parsed
    tl, td = first(states, 1), first(states, 2)
    bad = []
    if tl is not None:
        bad.append("live at %s (want never)" % _ms(tl))
    if td != exp["fifth"]:
        bad.append("release latched at %s (want %s: the 5th reading from 1.5 s after the wake)"
                   % (_ms(td), _ms(exp["fifth"])))
    return ("FAIL", "; ".join(bad)) if bad else ("PASS", "never live; release at %s" % _ms(td))


def judge_once_heard(parsed, exp):
    states, aborts, _bl = parsed
    bad = []
    tl = first(states, 1)
    if tl is None or not exp["close"] <= tl <= exp["close"] + 200 * MS:
        bad.append("live at %s (want from the close, %s, within 0.2 s)" % (_ms(tl), _ms(exp["close"])))
    early = [(t, a) for t, a in aborts if t < exp["back"] + 1000 * MS]
    if early:
        bad.append("abort %d at %s, before the GENE frames came back and went quiet" % (early[0][1], _ms(early[0][0])))
    late = [(t, a) for t, a in aborts if t >= exp["back"] + 1000 * MS]
    if not late:
        bad.append("no abort after the GENE frames stopped (want %d near %s)" % (exp["code"], _ms(exp["trip_at"])))
    elif late[0][1] != exp["code"] or not exp["trip_at"] <= late[0][0] <= exp["trip_at"] + TRIP_SLACK:
        bad.append("first abort %d at %s (want %d within %s +0/+%d ms)" % (
            late[0][1], _ms(late[0][0]), exp["code"], _ms(exp["trip_at"]), TRIP_SLACK // MS))
    if bad:
        return "FAIL", "; ".join(bad)
    return "PASS", "live at %s; no abort while the GENE frames were silent; abort %d at %s" % (
        _ms(tl), late[0][1], _ms(late[0][0]))


ROWS = (
    ("soc-low-holds-gate", "F7", scn_soc_low_holds, judge_soc_low_holds),
    ("soc-21-lets-live", "F7", scn_soc_21_lets_live, judge_soc_21_lets_live),
    ("soc-wake-guard", "Q41", scn_wake_guard, judge_wake_guard),
    ("soc-wake-guard-edge", "Q41", scn_wake_guard_edge, judge_wake_guard),
    ("soc-wake-guard-low-counts", "Q41", scn_wake_guard_low_counts, judge_low_counts),
    ("keyon-resets-once-heard", "F2", lambda: scn_keyon_once_heard("both"), judge_once_heard),
    ("keyon-resets-once-heard-rpm", "F2", lambda: scn_keyon_once_heard("rpm"), judge_once_heard),
)


# -------------------------------------------------------------- selftest --

def selftest():
    """Each judge on made-up observations: the right one passes, each wrong one
    fails (or is INCONCLUSIVE where the case could not show the rule)."""
    fails = 0

    def chk(name, got, want):
        nonlocal fails
        ok = got[0] == want
        fails += not ok
        print("%s %-60s %s (%s)" % ("ok  " if ok else "FAIL", name, got[0], got[1][:90]))

    st = lambda *xs: [(t, l, d) for t, l, d in xs]  # noqa: E731
    e = {"first": 2600 * MS, "fifth": 4200 * MS}
    good = (st((0, False, False), (4200 * MS, False, True)), [], [(3000 * MS, 16)])
    chk("low holds: right", judge_soc_low_holds(good, e), "PASS")
    chk("low holds: live once", judge_soc_low_holds(
        (st((0, False, False), (2600 * MS, True, False), (4200 * MS, False, True)), [], [(3000 * MS, 16)]), e), "FAIL")
    chk("low holds: release at the 4th", judge_soc_low_holds(
        (st((3800 * MS, False, True)), [], [(3000 * MS, 16)]), e), "FAIL")
    chk("low holds: release late", judge_soc_low_holds(
        (st((4600 * MS, False, True)), [], [(3000 * MS, 16)]), e), "FAIL")
    chk("low holds: arm_block 9 not 16", judge_soc_low_holds(
        (good[0], [], [(3000 * MS, 9)]), e), "FAIL")
    chk("low holds: no 0x7F8 in the window", judge_soc_low_holds((good[0], [], [(5000 * MS, 16)]), e), "INCONCLUSIVE")

    e = {"first": 2600 * MS, "t21": 4200 * MS}
    good = (st((0, False, False), (4200 * MS, True, False)), [], [(3000 * MS, 16)])
    chk("21 lets live: right", judge_soc_21_lets_live(good, e), "PASS")
    chk("21 lets live: live early", judge_soc_21_lets_live(
        (st((3000 * MS, True, False)), [], [(2700 * MS, 16)]), e), "FAIL")
    chk("21 lets live: never live", judge_soc_21_lets_live((st((0, False, False)), [], [(3000 * MS, 16)]), e), "FAIL")
    chk("21 lets live: a release", judge_soc_21_lets_live(
        (st((4000 * MS, False, True), (4200 * MS, True, True)), [], [(3000 * MS, 16)]), e), "FAIL")
    chk("21 lets live: arm_block 10", judge_soc_21_lets_live((good[0], [], [(3000 * MS, 10)]), e), "FAIL")

    e = {"wake": 1 * S, "live": 2500 * MS}
    chk("wake guard: right", judge_wake_guard((st((0, False, False), (2500 * MS, True, False)), [], []), e), "PASS")
    chk("wake guard: live at the close", judge_wake_guard((st((1500 * MS, True, False)), [], []), e), "FAIL")
    chk("wake guard: a release", judge_wake_guard((st((1700 * MS, False, True)), [], []), e), "FAIL")
    chk("wake guard: live a reading late", judge_wake_guard((st((2600 * MS, True, False)), [], []), e), "FAIL")
    e = {"wake": 1 * S, "live": 2599 * MS, "early": 2499 * MS}
    chk("wake edge: live at 1.499 s", judge_wake_guard((st((2499 * MS, True, False)), [], []), e), "FAIL")
    chk("wake edge: right", judge_wake_guard((st((2599 * MS, True, False)), [], []), e), "PASS")

    e = {"fifth": 2900 * MS}
    chk("low counts: right", judge_low_counts((st((2900 * MS, False, True)), [], []), e), "PASS")
    chk("low counts: no guard (1.9 s)", judge_low_counts((st((1900 * MS, False, True)), [], []), e), "FAIL")
    chk("low counts: guard inclusive (3.0 s)", judge_low_counts((st((3000 * MS, False, True)), [], []), e), "FAIL")
    chk("low counts: live", judge_low_counts((st((2500 * MS, True, False), (2900 * MS, False, True)), [], []), e), "FAIL")

    e = {"close": 5 * S, "back": 8 * S, "trip_at": 9490 * MS, "code": 4}
    good = (st((5000 * MS, True, False)), [(9520 * MS, 4)], [])
    chk("once heard: right", judge_once_heard(good, e), "PASS")
    chk("once heard: trip at go-live (old rule)", judge_once_heard(
        (st((5000 * MS, True, False)), [(5000 * MS, 4)], []), e), "FAIL")
    chk("once heard: never trips", judge_once_heard((good[0], [], []), e), "FAIL")
    chk("once heard: trip 5 not 3", judge_once_heard((good[0], [(9520 * MS, 11)], []), e), "FAIL")
    chk("once heard: trip late", judge_once_heard((good[0], [(9800 * MS, 4)], []), e), "FAIL")
    chk("once heard: not live", judge_once_heard((st((0, False, False)), [(9520 * MS, 4)], []), e), "FAIL")
    chk("once heard: trip while the frames run again", judge_once_heard(
        (good[0], [(8500 * MS, 4)], []), e), "FAIL")

    # The scenarios themselves: the expectations the judges take come from them.
    _l, ex = scn_soc_low_holds()
    chk("scenario: low holds counts from 2.6 s", ("PASS" if ex == {"first": 2600 * MS, "fifth": 4200 * MS}
                                                   else "FAIL", str(ex)), "PASS")
    lines, ex = scn_wake_guard_edge()
    soc = [(int(p[1]), p[4]) for p in (ln.split() for ln in lines) if p[0] == "f" and p[2] == "411"]
    ok = (2499 * MS, M.soc(0, SOC_OK_RAW).split()[4]) in soc and not any(2400 * MS <= t < 2499 * MS for t, _ in soc)
    chk("scenario: edge has 50 % at 2.499 s, nothing 2.400-2.498 s", ("PASS" if ok else "FAIL", ""), "PASS")
    lines, ex = scn_keyon_once_heard("rpm")
    ok = not any(p[2] == "471" for p in (ln.split() for ln in lines) if p[0] == "f") and ex["code"] == 11
    chk("scenario: rpm variant sends no 0x471", ("PASS" if ok else "FAIL", ""), "PASS")
    print("selftest: %s" % ("FAIL, %d" % fails if fails else "PASS"))
    return 1 if fails else 0


# --------------------------------------------------------------- running --

def _diag_host():
    import importlib.util
    p = os.path.join(os.path.dirname(HERE), "diag_host", "diag_host.py")
    spec = importlib.util.spec_from_file_location("gi_diag_host", p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def build_control(coredir):
    """host_runner against another core's firmware/main (with its own gi_diag_table.c,
    as the Makefile builds it). Returns its path."""
    dh = _diag_host()
    table = os.path.join(coredir, "gi_diag_table.c")
    if not os.path.isfile(table):
        raise SystemExit("no gi_diag_table.c in %s: the control needs a core that packs through shared/diag" % coredir)
    out = os.path.join(HERE, "host_runner_gatefix_ctl")
    cmd = [os.environ.get("CC", "gcc"), "-std=c11", "-O2", "-I" + coredir, "-o", out,
           os.path.join(HERE, "host_runner.c"), os.path.join(coredir, "gen_inhibit_core.c")]
    cmd += dh.args(wrap=True, table_c=table)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.stdout.write(r.stderr)
        raise SystemExit("control build failed")
    return out


def run_row(runner, build, judge):
    lines, exp = build()
    r = subprocess.run([runner], input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        return "ERROR", "host_runner rc %d: %s" % (r.returncode, r.stderr.strip()[:200])
    try:
        return judge(parse(r.stdout.splitlines()), exp)
    except gi_diag.DiagError as e:
        return "ERROR", "diag decode: %s" % e


CORE_MUTANTS = ("G1_", "G2_", "G3_", "G4_", "G5_")


def impl_mutants():
    """The implementor's G1-G5 (F2, F7, Q41 in gen_inhibit_core.c) from its
    ../gen_inhibit_shim/mutate.py MUT table, read with ast, never imported."""
    import ast
    path = os.path.join(os.path.dirname(HERE), "gen_inhibit_shim", "mutate.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    table = next(n.value for n in tree.body if isinstance(n, ast.Assign)
                 and any(getattr(t, "id", None) == "MUT" for t in n.targets))
    out = {}
    for k, v in zip(table.keys, table.values):
        name = ast.literal_eval(k)
        if name.startswith(CORE_MUTANTS):
            out[name] = ast.literal_eval(v)
    return out


def mutants():
    """--mutants: each of the implementor's G1-G5 applied to a copy of firmware/main in
    the worktree's scratch/, host_runner built against it (build_control), every row
    run: CAUGHT when a row does not PASS. The unmutated copy runs first and must give
    seven PASS. Exit 0 only when the control passes and every mutant is caught."""
    import shutil
    import tempfile
    top = subprocess.run(["git", "-C", HERE, "rev-parse", "--show-toplevel"], capture_output=True,
                         text=True).stdout.strip()
    root = os.path.join(top, "scratch", "gen-inhibit-tests")
    os.makedirs(root, exist_ok=True)
    base = tempfile.mkdtemp(prefix="gate_fix_mutants-", dir=root)
    core = os.path.normpath(os.path.join(HERE, "..", "..", "firmware", "main"))
    muts = impl_mutants()
    rc = 0
    try:
        def rows_of(coredir):
            runner = build_control(coredir)
            try:
                return [(n, run_row(runner, b, j)[0]) for n, _r, b, j in ROWS]
            finally:
                os.remove(runner)
        ctl = os.path.join(base, "control")
        shutil.copytree(core, ctl)
        got = rows_of(ctl)
        ok = all(v == "PASS" for _n, v in got)
        print("%s control: %s" % ("ok      " if ok else "ERROR   ", ", ".join("%s %s" % x for x in got)))
        if not ok:
            return 1
        caught = 0
        for name in sorted(muts):
            f, edits = muts[name]
            d = os.path.join(base, name)
            shutil.copytree(core, d)
            p = os.path.join(d, os.path.basename(f))
            src = open(p, encoding="utf-8", newline="").read()
            bad = [old for old, _new in edits if src.count(old) != 1]
            if bad:
                print("ERROR    %s: an edit matched %d times" % (name, src.count(bad[0])))
                rc = 1
                continue
            for old, new in edits:
                src = src.replace(old, new)
            open(p, "w", encoding="utf-8", newline="").write(src)
            got = rows_of(d)
            hits = [n for n, v in got if v != "PASS"]
            caught += bool(hits)
            print("%s %s  (%s)" % ("CAUGHT  " if hits else "SURVIVED", name,
                                   "not PASS: " + ", ".join(hits) if hits else "every row PASS"))
        print("\n%d of %d caught by a row" % (caught, len(muts)))
        if caught != len(muts) or len(muts) != len(CORE_MUTANTS):
            rc = 1
    finally:
        shutil.rmtree(base)
    return rc


def main():
    if "--selftest" in sys.argv:
        return selftest()
    if "--mutants" in sys.argv:
        return mutants()
    runner, want = RUNNER, "PASS"
    if "--control" in sys.argv:
        runner, want = build_control(sys.argv[sys.argv.index("--control") + 1]), "FAIL"
        print("# control: %s, every row must FAIL" % runner)
    worst = 0
    try:
        for name, row, build, judge in ROWS:
            verdict, detail = run_row(runner, build, judge)
            print("[%-12s] %-4s %-28s %s" % (verdict, row, name, detail))
            worst |= verdict != want
    finally:
        if runner != RUNNER and os.path.exists(runner):
            os.remove(runner)
    return 1 if worst else 0


if __name__ == "__main__":
    sys.exit(main())
