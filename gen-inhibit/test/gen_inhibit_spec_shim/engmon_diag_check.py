#!/usr/bin/env python3
"""The engine monitor's diag frames, 0x7FA and 0x7FB, as the whole firmware sends them on the host
(engine-monitor SPEC M8.3 and diag/engmon_diag_schema.md; user, 2026-12-31, Q204). Gen-inhibit tester,
2026-12-31.

    python3.13 -B engmon_diag_check.py <engmon_test binary> [--case em_dry ...]
    python3.13 -B engmon_diag_check.py --selftest          the judge on made-up frames; no binary

It runs engmon_test's cases with EM_DIAG=1. Each case then prints a line for each diag frame that the driver
takes: the frame, and the page's object `engine_monitor` from just before and just after it. The frames are
decoded with cantools through gi_diag.engmon_schemas(), that is by the module's DBC from git, never by the
firmware's table. The status page is judged by engmon_test.c itself against M8.2; here the frame must say what
the page says ("The names are those of the status page").

  same        each decoded signal agrees with the page of one of the two moments. A name by the DBC's value table;
              the torque to its step of 0.125 Nm; the cap rounded down to 0.5 Nm; the running time in whole seconds
              begun; engine speed below 0 as 0; em_trip_intercept by the numbers of diag_abort_reason in the
              inhibit's schema doc, and 0 when em_trip is not `intercept`
  off_reason  em_off_reason is "why the module last went to Off". The page gives a reason only while the module is
              Off, so while it is armed the frame must have the last one that the page gave
  frame       standard 11-bit, DLC 8, schema byte 1, the bits that are not used 0
  names       over all the cases, 0x7FA has had every value of every name in the DBC
  rotation    em_diag_when: while the module, the inhibit or both are armed, the same seven IDs in the same order,
              each again after 1.2 s (0.1 s to either side); 0x7F1 says mode 0 while only the module is armed;
              nothing while both are off. On a silent bus the time is reported, not judged

One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>. Exit 0 only if every line is PASS.
"""
import argparse
import collections
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(PROJECT, "tools", "bench"))

PERIOD_S, SLACK_S = 1.2, 0.1
SEVEN = [0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9, 0x7FA, 0x7FB]
MONITORS = {None: "not_received", 0: "none", 1: "one", 2: "both"}
ARMED = {"dry_run_alone": 0, "until_passed_alone": 0, "both": 4, "inhibit_alone": 4}      # 0x7F1's diag_mode
QUIET = ("off", "off_again")

Frame = collections.namedtuple("Frame", "t id dlc ext rtr data mode last_off why_now was now")


def trip_numbers(doc):
    """[(the first words of a diag_abort_reason value, its number)] from the inhibit's schema doc."""
    part = doc[doc.index("### `diag_abort_reason` values"):]
    part = part[:part.index("\n#", 10)]
    rows = re.findall(r"^\| (\d+) \| (.*?) \|\s*$", part, re.M)
    return [(t.replace("`", "").replace("**", ""), int(n)) for n, t in rows if int(n)]


def trip_number(text, table):
    """The number of the page's trip text: the row of the doc that starts with the same words."""
    hit = [n for t, n in table if t[:14] == text[:14]]
    return hit[0] if len(hit) == 1 else None


def parse(out):
    """(frames, marks) of one case's output."""
    frames, marks = [], []
    for ln in out.splitlines():
        if ln.startswith("DIAG "):
            _d, t, i, dx, data, mode, last, why, pages = ln.split(" ", 8)
            was, end = json.JSONDecoder().raw_decode(pages)
            frames.append(Frame(int(t), int(i, 16), int(dx[0]), dx[1] == "1", dx[2] == "1", data, int(mode), last, why, was, json.loads(pages[end:])))
        elif ln.startswith("MARK "):
            _m, t, what = ln.split(" ", 2)
            marks.append((int(t), what))
    return frames, marks


def differs(sig, f, table):
    """The signals of one decoded frame that agree with neither page: [text]."""
    bad = []

    def one(name, got, want):
        if not any(want(p) for p in (f.was, f.now)):
            bad.append("%s %s, the page %s then %s" % (name, got, {k: f.was.get(k) for k in PAGE[name]}, {k: f.now.get(k) for k in PAGE[name]}))

    def named(field):
        return lambda p: str(sig["em_" + field]) == (p[field] or "none")
    if f.id == 0x7FA:
        one("em_mode", sig["em_mode"], named("mode"))
        one("em_run", sig["em_run"], lambda p: bool(sig["em_run"]) == p["run"])
        one("em_wait", sig["em_wait"], named("wait"))
        one("em_last_end", sig["em_last_end"], named("last_end"))
        one("em_trip", sig["em_trip"], named("trip"))
        one("em_monitors_done", sig["em_monitors_done"], lambda p: str(sig["em_monitors_done"]) == MONITORS[p["monitors_done"]])
        one("em_monitors_live", sig["em_monitors_live"], lambda p: bool(sig["em_monitors_live"]) == p["monitors_live"])
        one("em_trip_intercept", sig["em_trip_intercept"],
            lambda p: int(sig["em_trip_intercept"]) == (trip_number(p["trip_intercept"], table) if p["trip"] == "intercept" else 0))
    else:
        one("em_engine_rpm", sig["em_engine_rpm"], lambda p: sig["em_engine_rpm"] == max(0, p["engine_rpm"]))
        one("em_torque", sig["em_torque"], lambda p: abs(sig["em_torque"] - p["torque_nm"]) <= 0.125 + 1e-6)
        one("em_cap", sig["em_cap"], lambda p: -1e-6 <= p["cap_nm"] - sig["em_cap"] < 0.5)
        one("em_cap_zero_rpm", sig["em_cap_zero_rpm"], lambda p: sig["em_cap_zero_rpm"] == p["cap_zero_rpm"])
        one("em_running", sig["em_running"], lambda p: 0 <= p["running_ms"] / 1000.0 - sig["em_running"] < 1.0)
    return bad


PAGE = {"em_mode": ("mode",), "em_run": ("run",), "em_wait": ("wait",), "em_last_end": ("last_end",), "em_trip": ("trip",),
        "em_monitors_done": ("monitors_done",), "em_monitors_live": ("monitors_live",), "em_trip_intercept": ("trip", "trip_intercept"),
        "em_engine_rpm": ("engine_rpm",), "em_torque": ("torque_nm",), "em_cap": ("cap_nm",), "em_cap_zero_rpm": ("cap_zero_rpm",),
        "em_running": ("running_ms",)}


def unused_bits(data):
    """0x7FA B2 bits 4 to 7: not used, sent 0."""
    return bytes.fromhex(data)[2] & 0xF0


def judge_frames(case, frames, decode, table):
    """(RESULT tuples, the values that 0x7FA has had {signal: set})."""
    own = [f for f in frames if f.id in (0x7FA, 0x7FB)]
    seen = collections.defaultdict(set)
    if not own:
        return [], seen
    try:
        pages = decode([(f.t / 1e6, f.id, f.data) for f in own])
    except Exception as e:      # noqa: BLE001  gi_diag refuses a schema byte that no DBC of the module states
        return [(case, "diag_same", False, "not decodable: %s; the first 0x7FA is %s" % (
            type(e).__name__, next((f.data for f in own if f.id == 0x7FA), "missing")))], seen
    bad, form, why = [], [], []
    for f, sig in zip(own, pages):
        if f.dlc != 8 or f.ext or f.rtr or (f.id == 0x7FA and (unused_bits(f.data) or f.data[:2] != "01")):
            form.append("%.3f s 0x%03X dlc %d ext %d %s" % (f.t / 1e6, f.id, f.dlc, f.ext, f.data))
        if not sig:
            if f.id == 0x7FA or any(g.id == 0x7FA and g.t < f.t for g in own):
                bad.append("%.3f s 0x%03X %s: not decodable: %r" % (f.t / 1e6, f.id, f.data, sig))
            continue
        bad += ["%.3f s 0x%03X: %s" % (f.t / 1e6, f.id, x) for x in differs(sig, f, table)]
        if f.id == 0x7FA:
            if str(sig["em_off_reason"]) not in (f.last_off, f.why_now):
                why.append("%.3f s mode %s: %s, the last reason on the page %s" % (f.t / 1e6, sig["em_mode"], sig["em_off_reason"], f.last_off))
            for k in ("em_mode", "em_run", "em_monitors_live", "em_monitors_done", "em_wait", "em_off_reason", "em_last_end", "em_trip"):
                seen[k].add(str(sig[k]))
    n = "%d frames 0x7FA, %d frames 0x7FB" % tuple(sum(f.id == i for f in own) for i in (0x7FA, 0x7FB))
    return [(case, "diag_same", not bad, "%s; not as the page: %d %s" % (n, len(bad), "; ".join(bad[:3]))),
            (case, "diag_off_reason", not why, "%d frames 0x7FA; another reason: %d %s" % (sum(f.id == 0x7FA for f in own), len(why), "; ".join(why[:2]))),
            (case, "diag_frame", not form, "%s; another form: %d %s" % (n, len(form), "; ".join(form[:3])))], seen


def judge_names(seen, choices):
    """Every value of every name in the DBC, over all the cases."""
    gone = ["%s %s" % (k, v) for k, vs in sorted(choices.items()) for v in vs if str(v) not in seen.get(k, ())]
    return [("em_diag_names", "every_name", not gone, "%d values of %d signals; never sent: %s" % (
        sum(len(v) for v in choices.values()), len(choices), ", ".join(gone) or "none"))]


def judge_rotation(frames, marks, mode_of):
    """em_diag_when's sections. mode_of(frame): 0x7F1's diag_mode."""
    out = []
    ends = [t for t, _w in marks[1:]]
    for (t0, what), t1 in zip(marks, ends):
        fr = [f for f in frames if t0 <= f.t < t1]
        if what in QUIET:
            # a page that the driver already had may still go in the first moments after the disarm
            late = [f for f in fr if f.t > t0 + 20000]
            out.append(("em_diag_when", what, not late, "%d diag pages in %.1f s with both off (want 0)" % (len(late), (t1 - t0) / 1e6)))
            continue
        ids = [f.id for f in fr]
        gaps = collections.defaultdict(list)
        last = {}
        for f in fr:
            if f.id in last:
                gaps[f.id].append((f.t - last[f.id]) / 1e6)
            last[f.id] = f.t
        g = [x for v in gaps.values() for x in v]
        order = all(len(set(ids[i:i + 7])) == 7 for i in range(0, max(0, len(ids) - 6)))
        text = "%d pages, IDs %s, each again after %.3f to %.3f s, in one order %d" % (
            len(fr), " ".join("%03X" % i for i in sorted(set(ids))), min(g, default=0), max(g, default=0), order)
        if what == "silent_bus":
            print("REPORT em_diag_when silent_bus %s" % text)
            continue
        # the first round after a change of what is armed starts at once, so its first gap may be short
        steady = [x for v in gaps.values() for x in v[1:]]
        ok = sorted(set(ids)) == SEVEN and order and len(steady) >= 40 and all(abs(x - PERIOD_S) <= SLACK_S for x in steady)
        out.append(("em_diag_when", what, ok, text + " (want the seven, 1.2)"))
        modes = {mode_of(f) for f in fr[7:] if f.id == 0x7F1}
        out.append(("em_diag_when", what + "_mode", modes == {ARMED[what]}, "0x7F1 diag_mode %s (want %d)" % (sorted(modes, key=str), ARMED[what])))
    return out


def decoders():
    import gi_diag
    em = gi_diag.engmon_schemas()
    own = gi_diag.schemas_for()
    db = gi_diag.core().load(text=gi_diag.git(gi_diag.repo_root(), "show", "HEAD:" + gi_diag.ENGMON_DBC_PATH).decode("utf-8"))
    choices = {s.name: list(s.choices.values()) for m in db.messages for s in m.signals if s.choices and m.frame_id == 0x7FA}
    doc = gi_diag.git(gi_diag.repo_root(), "show", "HEAD:" + gi_diag.DOC_PATH).decode("utf-8")

    def decode(frames):
        return [p for _t, _i, p in gi_diag.decode_pages(frames, em)[0]]

    def mode_of(f):
        got = gi_diag.decode_pages([(0.0, f.id, f.data)], own)[0][0][2]
        return int(getattr(got["diag_mode"], "value", got["diag_mode"])) if got else None
    return decode, mode_of, choices, trip_numbers(doc)


def run(exe, only=None):
    decode, mode_of, choices, table = decoders()
    cases = [c for c in subprocess.run([exe], capture_output=True, text=True).stdout.split() if not only or c in only]
    res, seen = [], collections.defaultdict(set)
    for c in cases:
        try:
            r = subprocess.run([exe, c], capture_output=True, text=True, timeout=600, env=dict(os.environ, EM_DIAG="1"))
        except subprocess.TimeoutExpired:
            res.append((c, "diag_same", None, "the case did not end"))
            continue
        frames, marks = parse(r.stdout)
        got, s = judge_frames(c, frames, decode, table)
        res += got
        for k, v in s.items():
            seen[k] |= v
        if c == "em_diag_when":
            res += judge_rotation(frames, marks, mode_of) if len(marks) > 6 else [(c, "sections", None, "%d marks" % len(marks))]
    if not only:
        res += judge_names(seen, choices)
    return res


def show(res):
    for c, req, ok, detail in res:
        print("RESULT %s %s %s %s" % (c, req, "PASS" if ok else "VOID" if ok is None else "NOT-AS-SPECIFIED", detail[:700]))
    return 0 if res and all(r[2] for r in res) else 1


# --------------------------------------------------------------------- the selftest

def selftest():
    """The judge must pass right frames and fail each wrong one."""
    decode, _mode, choices, table = decoders()
    page = {"mode": "until_passed", "off_reason": "", "run": True, "wait": "", "last_end": "vcm", "trip": "", "trip_intercept": "",
            "engine_rpm": 1700, "torque_nm": -12.345, "cap_nm": 37.7, "cap_zero_rpm": 2100, "running_ms": 61999, "monitors_done": 1, "monitors_live": True}
    status, values = bytes([1, 2, 0b0111, 0, 1, 2, 0, 0]), lambda rpm=1700, tq=round((1000 - 12.345) / 0.125), cap=155, zero=210, s=61: (
        rpm.to_bytes(2, "little") + tq.to_bytes(2, "little") + bytes([cap, zero]) + s.to_bytes(2, "little"))
    fails = [0]

    def chk(name, ok, detail=""):
        fails[0] += not ok
        print("%s %s%s" % ("ok  " if ok else "FAIL", name, "" if ok else ": %s" % (detail,)))

    def verdicts(st, va, was=page, now=None, last="request", why="-", dlc=8, ext=False):
        fr = [Frame(1000, 0x7FA, dlc, ext, False, st.hex(), 0, last, why, was, now or was), Frame(2000, 0x7FB, 8, False, False, va.hex(), 0, last, why, was, now or was)]
        return [ok for _c, _r, ok, _d in judge_frames("x", fr, decode, table)[0]]
    b = lambda i, v: bytes(status[:i] + bytes([v]) + status[i + 1:])      # noqa: E731
    OK3 = [True, True, True]
    chk("the right frames pass", verdicts(status, values()) == OK3, verdicts(status, values()))
    for what, st, va in (("the mode", b(1, 1), values()), ("the run bit", b(2, 0b0110), values()), ("the live bit", b(2, 0b0101), values()),
                         ("the monitors' count", b(2, 0b1011), values()), ("the wait", b(3, 2), values()),
                         ("the last end", b(5, 3), values()), ("the trip", b(6, 4), values()), ("the intercept's trip", b(7, 6), values()),
                         ("the engine speed", status, values(rpm=1701)), ("the torque", status, values(tq=7905)), ("the cap", status, values(cap=156)),
                         ("the cap's zero", status, values(zero=230)), ("the running time", status, values(s=62)), ("big-endian speed", status, values(rpm=0xA406))):
        got = verdicts(st, va)
        chk("%s wrong fails" % what, got == [False, True, True], got)
    chk("the off reason wrong fails, by its own line", verdicts(b(4, 2), values()) == [True, False, True], verdicts(b(4, 2), values()))
    chk("the off reason that the page gives now passes", verdicts(b(4, 2), values(), why="key_off") == OK3)
    chk("a schema byte 2 fails", verdicts(b(0, 2), values()) == [False], verdicts(b(0, 2), values()))
    chk("a bit that is not used set fails", verdicts(b(2, 0b10111), values())[2] is False)
    chk("another DLC fails", verdicts(status, values(), dlc=7)[2] is False)
    chk("an extended ID fails", verdicts(status, values(), ext=True)[2] is False)
    after = dict(page, run=False, wait="hold")
    chk("the page of just after counts too", verdicts(bytes([1, 2, 0b0110, 5, 1, 2, 0, 0]), values(), now=after) == OK3)
    trip = dict(page, run=False, trip="intercept", trip_intercept="error-frame rate exceeded")
    chk("the intercept's trip has its number", verdicts(bytes([1, 2, 0b0110, 0, 1, 2, 10, 6]), values(), was=trip) == OK3)
    chk("... and with another number fails", verdicts(bytes([1, 2, 0b0110, 0, 1, 2, 10, 7]), values(), was=trip)[0] is False)
    slow = dict(page, engine_rpm=-3)
    chk("an engine speed below 0 is sent as 0", verdicts(status, values(rpm=0), was=slow) == OK3)
    full = {k: {str(v) for v in vs} for k, vs in choices.items()}
    chk("every name seen passes", judge_names(full, choices)[0][2])
    chk("one name never sent fails, and is named", judge_names(dict(full, em_trip=full["em_trip"] - {"lost_5a2"}), choices)[0][2:] [0] is False
        and "em_trip lost_5a2" in judge_names(dict(full, em_trip=full["em_trip"] - {"lost_5a2"}), choices)[0][3])
    chk("the DBC has the names of M8.2", {k: len(v) for k, v in choices.items()} == {
        "em_mode": 3, "em_monitors_done": 4, "em_wait": 7, "em_off_reason": 6, "em_last_end": 4, "em_trip": 11}, {k: len(v) for k, v in choices.items()})
    chk("the intercept's texts are one row each", all(trip_number(t, table) == n for t, n in table if n != 14), table)

    def rounds(ids, step, t0=0, n=12):
        return [Frame(int(t0 + (k * len(ids) + i) * step * 1e6), x, 8, False, False, "00" * 8, 0, "-", "-", {}, {}) for k in range(n) for i, x in enumerate(ids)]
    marks = [(0, "both"), (15000000, "off_again"), (18000000, "end")]
    m = lambda f: 4             # noqa: E731
    ok = lambda fr, mode=m: [r[2] for r in judge_rotation(fr, marks, mode)]        # noqa: E731
    seven = [0x7F1, 0x7FA, 0x7F2, 0x7FB, 0x7F3, 0x7F8, 0x7F9]
    chk("seven pages in 1.2 s pass", ok(rounds(seven, 1.2 / 7)) == [True, True, True], ok(rounds(seven, 1.2 / 7)))
    chk("seven pages in 1.68 s, the step of five, fail", ok(rounds(seven, 0.24))[0] is False)
    chk("five pages fail", ok(rounds(seven[:1] + seven[2:3] + seven[4:], 0.24))[0] is False)
    chk("two in another order now and then fail", ok([f if k != 30 else f._replace(id=rounds(seven, 1.2 / 7)[31].id) for k, f in enumerate(rounds(seven, 1.2 / 7))])[0] is False)
    chk("another mode on 0x7F1 fails", ok(rounds(seven, 1.2 / 7), lambda f: 0)[1] is False)
    chk("a page while both are off fails", ok(rounds(seven, 1.2 / 7) + rounds(seven, 1.2 / 7, 15500000, 1))[2] is False)
    print("%d failed" % fails[0])
    return 1 if fails[0] else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("exe", nargs="?")
    ap.add_argument("--case", action="append")
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    if not a.exe:
        ap.error("the engmon_test binary, or --selftest")
    return show(run(os.path.abspath(a.exe), a.case))


if __name__ == "__main__":
    sys.exit(main())
