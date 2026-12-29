#!/usr/bin/env python3
"""Truck night 1 (2026-12-10) on the spec shim, with the bus errors through the device's
own interrupt path, judged against the SPEC, not a golden.

Gen-inhibit tester, 2026-12-13: the reviewer's job g57 (2026-12-12; spec 12.3 "What only
the truck shows", user Q69) and its answers of 2026-12-13:
  1. the error cases run on the spec shim: "it drives the device's own interrupt path,
     with no second copy of the grouping";
  2. two spreads of each page step's interrupts: TIGHT (k interrupts within 50 us: one
     event at W 200 us) and WIDE (k interrupts 270 us apart: k events, the measured
     250-270 us error-frame spacing that W was set for, spec 7, Q65);
  3. cold wake 3 before the first frame, and after it in both spreads.
The night-1 record cannot tell which spread, or which side of the first frame, was real:
the night-1 build counted interrupts, the Ixxat on the bus was listen-only for the
wakes (it logged no error frames), and the page gives only the step and the newest
error's age. So each case runs every reading, and the spec decides each one.

THE CASES. Each plays a window of a night-1 witness capture (from_capture.py, the gate's
frames, as night1_spec_check.py emits them) into the shim's device (night1_test.c), with
the arm, the error interrupts and the page reads at their times. A page step of k
interrupts (drv.bus_error between two reads) is put in as k interrupts that END at the
step's newest error: the read's time minus err_age_ms, or, where err_age_ms reads null
(nothing recorded since the key-on), 1 ms before the key-on frame.
  w3-pre-tight, w3-pre-wide    session 2, cold wake 3, from the device's boot (the page:
  w3-post-tight, w3-post-wide  22:57:24.046 at uptime 11.832 s) for 25 s. The page's
                               bus_error 10 with err_age_ms 11428: 10 interrupts ending
                               at uptime 0.404 s. Armed at uptime 0.390 s (ARM_W3_S, a
                               time before the errors; night 1 does not record it).
                               PRE: no frame between the arm and 0.405 s, so the errors
                               come before the first frame; POST: the capture's frames
                               from the arm, so they come after it.
  eng-tight, eng-wide          session 2 from 22:59:27.2 for 147 s: wake 3's key cycle
                               (off 22:59:37, on 22:59:48), the M-mode start (23:00:28)
                               and the engine running, with the page's steps to 23:01:42
                               (+12 at 23:01:38) and its reads to 23:01:52.
  norm-tight, norm-wide        the NORMAL-mode witness 23:09:57 (the Ixxat acked, and
                               logged each error frame), from 1 s before the PASSIVE arm
                               of 23:11:08.595 (setmode record) to the capture's end: each
                               witness error record at its time, with the k of the page
                               step it matches (newest error within MATCH_S of it).
Every case runs armed in PASSIVE (mode 4, the mode night 1 ran in) and in INHIBIT.

WHAT IS JUDGED, per spec 7 trip 6 and spec 11, from the interrupt times the case put in:
  events     an event starts at an interrupt; every interrupt within W (200 us,
             inclusive) of that start joins it (7, Q64, Q65); interrupts before the
             first frame received after the arm are not recorded (7, Q58); a key-on
             clears the history (7, 7.1)
  err_n      events in the 10 s before the read, at most 200 (11; 16 until 2026-12-13,
             Q95)
  err_age_ms null with no event since the key-on, else the newest event's age: the
             device records an event at the next worker pass, so the page may read up
             to EDGE_MS less, and 1 ms more (rounding) (7, 11)
  err_burst  200 events within 10 s whose newest is at most 10 s old, over the
             history (7, 11; 10 until 2026-12-13, Q95)
  bus_error  every interrupt since the arm: drv.bus_error is the raw count (11)
A read within EDGE_MS of any 10 s edge in those tests, or within EDGE_MS after an
interrupt, is not judged (spec 7: a recorded time trails the bus by up to one pass);
the count of such reads is printed.
  w3         with no trip 6 due in the model: live (would-be live in PASSIVE), no
             trip 6. With one due: never live, trip 6 latched at the go-live check,
             within GO_LIVE_TOL_US of the time POST-TIGHT went live in the same mode,
             on the same frames (7: "Each time the arm gate passes, trip 6 is checked
             first"). PRE and POST-TIGHT never have one due (an ERROR if the model
             says so). POST-WIDE had one due at 10 (its 10 events); at 200 (Q95) it
             has none, so it now wants live, no trip 6.
  eng, norm  never live after the M-mode latch (6.1: only a key-on clears it); no
             trip 6 while live unless the model has one due (7)
Setup checks (VOID, never a pass): the driver running at the first error; the first
error on the side of the first frame the case meant (night1_test.c's ERR1 line);
the M-mode latch reached in eng and norm.

    python3.13 -B night1_shim_check.py [--project-dir DIR] [--scn-dir DIR] [--out DIR]
    python3.13 -B night1_shim_check.py --selftest     # the model and the judge, no shim
    python3.13 -B night1_shim_check.py --mutants [--scn-dir DIR] [--only X21,E2]
--mutants: a mutant is caught by a case that PASSes on the unmutated control and FAILs
on the mutant; a case that does not PASS on the control catches nothing and is listed.
--scn-dir keeps the emitted scenarios there and reuses them. --out writes each run's
output and the summary there. Linux only (build.sh, madhouse-debian's gcc). Exit 0 only
when every case PASSes in both modes.
"""
import datetime
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.normpath(os.path.join(HERE, "..", ".."))
HOST = os.path.join(PROJECT, "test", "gen_inhibit_host")
sys.path.insert(0, HERE)
sys.path.insert(1, HOST)
import host_env  # noqa: E402
import night1_spec_check as NC  # noqa: E402  emit(): the same scenarios as the host cases

S = 1000000
W_US = 200                 # spec 7, W (Q65)
WINDOW_US = 10 * S         # spec 7, 10 s, inclusive
THRESHOLD = 200            # spec 7 (user, 2026-12-13, Q95; was 10)
RING = 200                 # spec 11: err_n counts at most 200, the history's depth (Q95; was 16)
EDGE_MS = 50               # test margin, not spec: a recorded time trails by one pass
EDGE_US = EDGE_MS * 1000
GO_LIVE_TOL_US = 2000      # test margin: the go-live check, within two 1 ms polls
SPREADS = (("tight", 4), ("wide", 270))   # us between a step's interrupts (Q65 answer)
MODES = ("PASSIVE", "INHIBIT")
ARM_W3_S = 0.390           # wake 3's arm, before its errors (night 1 does not record it)
MATCH_S = 0.100            # a witness error record and a page step's newest error
TRIP6 = "error-frame rate exceeded"
S2_PAGE = "page_20261210T224521.jsonl"
NORM_CAP = "witness_20261210T230957.asc"
NORM_SETMODE = "setmode_20261210T231108_to4.jsonl"
TZ = datetime.timezone(datetime.timedelta(hours=-8))


def wall(hms):
    h, m, s = hms.split(":")
    return datetime.datetime(2026, 12, 10, int(h), int(m), 0, tzinfo=TZ).timestamp() + float(s)


# ------------------------------------------------------------------- the record

class Record:
    """The night-1 files a case needs, read-only, from the truck runs folder."""

    def __init__(self, project_dir):
        import project_dir as PD
        self.runs = os.path.join(PD.resolve(project_dir), NC.TRUCK)

    def anchors(self, cap):
        d = json.load(open(os.path.join(self.runs, cap[:-4] + ".json"), encoding="utf-8"))
        a = d["wall_anchors"]
        return [(f - a[0][0], e) for f, e in a]

    def to_asc(self, cap, epoch):
        anc = self.anchors(cap)
        k = max([x for x in anc if x[1] <= epoch] or [anc[0]], key=lambda x: x[1])
        return k[0] + (epoch - k[1])

    def span(self, cap):
        return json.load(open(os.path.join(self.runs, cap[:-4] + ".json"), encoding="utf-8"))["span_s"]

    def pages(self):
        """[(epoch, page)] of every read that returned a page."""
        out = []
        for ln in open(os.path.join(self.runs, S2_PAGE), encoding="utf-8"):
            r = json.loads(ln)
            if r.get("page") is not None:
                out.append((datetime.datetime.fromisoformat(r["t_laptop"]).timestamp(), r["page"]))
        return out

    def norm_arm(self):
        for ln in open(os.path.join(self.runs, NORM_SETMODE), encoding="utf-8"):
            r = json.loads(ln)
            if r.get("step") == "post":
                return datetime.datetime.fromisoformat(r["t_laptop"]).timestamp()
        raise SystemExit("no post step in %s" % NORM_SETMODE)

    def witness_errors(self):
        """Epochs of the NORMAL-mode witness's error-frame records (not its flag lines
        or its own receive overruns)."""
        out = []
        for ln in open(os.path.join(self.runs, NORM_CAP[:-4] + "_errors.jsonl"), encoding="utf-8"):
            r = json.loads(ln)
            m = r["msg"]
            if m.startswith("CAN ") and m.endswith(" error") and "flags" not in m:
                out.append(r["t_epoch"])
        return out


def page_steps(pages, lo, hi):
    """(epoch of the newest error or None for null age, k, read epoch) per drv.bus_error
    step between consecutive reads of one boot, read in [lo, hi]."""
    out, prev = [], None
    for t, p in pages:
        up, be = p["uptime_ms"], p["drv"]["bus_error"]
        if prev is not None and up > prev[0] and lo <= t <= hi:
            k = be - prev[1] if be >= prev[1] else be
            if k > 0:
                age = p.get("err_age_ms")
                out.append((None if age is None else t - age / 1000.0, k, t))
        prev = (up, be)
    return out


# -------------------------------------------------------------- the scenarios

def frames_of(base):
    """[(t_us, line)] of the base scenario's frames."""
    out = []
    for ln in open(base, encoding="utf-8"):
        if ln.startswith("f "):
            out.append((int(ln.split()[1]), ln.rstrip("\n")))
    return out


def key_ons(frames):
    """Spec 7.1's key-off -> key-on transitions: the 0x592 that reads on (B0 bit 4) after
    one that read off. The first reading after boot is no transition."""
    out, prev = [], None
    for t, ln in frames:
        p = ln.split()
        if p[2].upper() == "592":
            on = bool(int(p[4][:2], 16) & 0x10)
            if on and prev is False:
                out.append(t)
            prev = on
    return out


def spread(ends, gap_us):
    """k interrupts ending at each step's end, gap_us apart."""
    out = []
    for t_end, k in ends:
        out += [t_end - (k - 1 - i) * gap_us for i in range(k)]
    return sorted(out)


def build_cases(rec, scn_dir, project_dir):
    """Each case: dict(name, base, arm, irqs_by_spread, reads, drop, end, kind)."""
    pages = rec.pages()
    cases = []
    # cold wake 3: the first read after its boot
    r0 = [(t, p) for t, p in pages if wall("22:57:20") <= t <= wall("22:57:30")][0]
    boot_asc = rec.to_asc(NC.S2, r0[0] - r0[1]["uptime_ms"] / 1000.0)
    w3 = dict(name="n1-w3-boot", cap=NC.S2, at=round(boot_asc, 3), dur=25.0, chan=1, why="cold wake 3 from its boot")
    base = NC.emit(w3, scn_dir, project_dir)
    newest_us = (r0[1]["uptime_ms"] - r0[1]["err_age_ms"]) * 1000
    k = r0[1]["drv"]["bus_error"]
    arm = int(ARM_W3_S * S)
    reads = [(int(u * S), "x%.1f" % u) for u in (1.0, 2.0, 3.0, 5.0, 9.0)]
    reads += [(int((rec.to_asc(NC.S2, t) - w3["at"]) * S), "n1_" + _hms(t)) for t, _p in pages
              if w3["at"] <= rec.to_asc(NC.S2, t) < w3["at"] + w3["dur"]]
    for side in ("pre", "post"):
        for sp, gap in SPREADS:
            cases.append(dict(name="w3-%s-%s" % (side, sp), kind="w3", side=side, spread=sp, base=base, arm=arm,
                              irqs=spread([(newest_us, k)], gap), reads=sorted(reads),
                              drop=(arm, newest_us + 1000) if side == "pre" else None,
                              end=int(w3["dur"] * S)))
    # the engine-running stretch
    eng = dict(name="n1-eng", cap=NC.S2, at=775.0, dur=147.0, chan=1,
               why="wake 3's key cycle, the M-mode start, the engine running")
    base = NC.emit(eng, scn_dir, project_dir)
    fr = frames_of(base)
    ons = key_ons(fr)
    lo = rec.anchors(NC.S2)[0][1]

    def eng_us(epoch):
        return int(round((rec.to_asc(NC.S2, epoch) - eng["at"]) * S))
    w_lo, w_hi = eng["at"], eng["at"] + eng["dur"]
    ends = []
    for newest, kk, t_read in page_steps(pages, lo, wall("23:06:00")):
        tr = rec.to_asc(NC.S2, t_read)
        if not w_lo <= tr < w_hi:
            continue
        if newest is None:
            prior = [o for o in ons if o <= eng_us(t_read)]
            if not prior:
                raise SystemExit("eng: a null err_age step with no key-on before it")
            ends.append((prior[-1] - 1000, kk))
        else:
            ends.append((eng_us(newest), kk))
    reads = [(eng_us(t), "n1_" + _hms(t)) for t, _p in pages if w_lo <= rec.to_asc(NC.S2, t) < w_hi]
    for sp, gap in SPREADS:
        cases.append(dict(name="eng-%s" % sp, kind="eng", spread=sp, base=base, arm=2000, irqs=spread(ends, gap),
                          reads=sorted(reads), drop=None, end=int(eng["dur"] * S)))
    # the NORMAL-mode witness, from the PASSIVE arm
    arm_ep = rec.norm_arm()
    at = round(rec.to_asc(NORM_CAP, arm_ep) - 1.0, 3)
    norm = dict(name="n1-norm", cap=NORM_CAP, at=at, dur=round(rec.span(NORM_CAP) - at - 0.1, 3), chan=1,
                why="the NORMAL-mode witness from the PASSIVE arm")
    base = NC.emit(norm, scn_dir, project_dir)

    def norm_us(epoch):
        return int(round((rec.to_asc(NORM_CAP, epoch) - at) * S))
    end_ep = arm_ep + norm["dur"] - 1.0
    steps = [s for s in page_steps(pages, arm_ep, end_ep + 2.0) if s[0] is not None and arm_ep < s[0] <= end_ep]
    werr = [t for t in rec.witness_errors() if arm_ep < t <= end_ep]
    ends = []
    for t in werr:
        m = [s for s in steps if abs(s[0] - t) <= MATCH_S]
        if len(m) != 1:
            raise SystemExit("norm: witness error at %s matches %d page steps" % (_hms(t), len(m)))
        ends.append((norm_us(t), m[0][1]))
    if len(ends) != len(steps):
        raise SystemExit("norm: %d witness errors for %d page steps" % (len(ends), len(steps)))
    reads = [(norm_us(t), "n1_" + _hms(t)) for t, _p in pages if arm_ep < t <= end_ep]
    for sp, gap in SPREADS:
        cases.append(dict(name="norm-%s" % sp, kind="norm", spread=sp, base=base, arm=norm_us(arm_ep),
                          irqs=spread(ends, gap), reads=sorted(reads), drop=None, end=int(norm["dur"] * S)))
    return cases


def _hms(epoch):
    return datetime.datetime.fromtimestamp(epoch, TZ).strftime("%H%M%S.%f")[:-3]


def script(case, mode):
    """The player's script text (night1_test.c), in time order: at one time, the arm,
    then errors, then frames, then reads."""
    ev = [(case["arm"], 0, "arm %d %s" % (case["arm"], mode))]
    ev += [(t, 1, "e %d" % t) for t in case["irqs"]]
    d = case["drop"]
    ev += [(t, 2, ln) for t, ln in frames_of(case["base"]) if not (d and d[0] <= t < d[1])]
    ev += [(t, 3, "r %d %s" % (t, lab)) for t, lab in case["reads"]]
    ev.sort(key=lambda x: (x[0], x[1]))
    return "\n".join(x[2] for x in ev) + "\nend %d\n" % case["end"]


def first_rx(case):
    """The first frame the case delivers after its arm (the arm's driver start is taken
    on the next worker turn, so a frame at the arm's own time is not counted)."""
    d = case["drop"]
    for t, _ln in frames_of(case["base"]):
        if t > case["arm"] and not (d and d[0] <= t < d[1]):
            return t
    return None


# --------------------------------------------------------------- the model

def events(irqs):
    """Spec 7: an event starts at an interrupt; every interrupt within W (inclusive) of
    that start joins it. [(start, last interrupt)]."""
    out = []
    for t in sorted(irqs):
        if out and t - out[-1][0] <= W_US:
            out[-1] = (out[-1][0], t)
        else:
            out.append((t, t))
    return out


class Model:
    def __init__(self, irqs, arm, rx0, keyons):
        self.arm, self.rx0 = arm, rx0
        self.irqs = sorted(t for t in irqs if t >= arm)
        rec = [t for t in self.irqs if rx0 is not None and t >= rx0]
        self.ev = events(rec)
        self.keyons = sorted(keyons)

    def hist(self, t):
        """Events recorded by t, after the last key-on at or before t. Spec 7's burst test
        takes any THRESHOLD "wherever they fall in time", so it is not limited to the RING
        that err_n can count (spec 11); err_n caps its own count."""
        ons = [k for k in self.keyons if k <= t]
        since = ons[-1] if ons else None
        return [e for e in self.ev if e[0] <= t and (since is None or e[0] >= since)]

    def ambiguous(self, t):
        """True when t lies within EDGE_US of an edge of the tests below."""
        if any(0 <= t - i <= EDGE_US for i in self.irqs):
            return True
        h = self.hist(t)
        if any(abs(t - s - WINDOW_US) <= EDGE_US for s, _l in h):
            return True
        for i in range(len(h) - THRESHOLD + 1):
            j = i + THRESHOLD - 1
            if abs(h[j][0] - h[i][0] - WINDOW_US) <= EDGE_US:
                return True
        return False

    def err_n(self, t):
        return min(RING, sum(1 for s, _l in self.hist(t) if t - s <= WINDOW_US))

    def err_age_ms(self, t):
        h = self.hist(t)
        return None if not h else (t - h[-1][0]) / 1000.0

    def burst(self, t):
        h = self.hist(t)
        for i in range(len(h) - THRESHOLD + 1):
            j = i + THRESHOLD - 1
            if h[j][0] - h[i][0] <= WINDOW_US and t - h[j][0] <= WINDOW_US:
                return True
        return False

    def bus_error(self, t):
        return sum(1 for i in self.irqs if i <= t)

    def due_in(self, a, b):
        """Spec 7: is trip 6 due at a live check in [a, b]: at a (the gate) or at a
        newly recorded event."""
        return any(self.burst(c) for c in [a] + [s for s, _l in self.ev if a <= s <= b])


# ---------------------------------------------------------------- the judge

def parse(out):
    pages, sts, err1, done = [], [], None, None
    for ln in out.splitlines():
        p = ln.split(" ")
        if p[0] == "PAGE":
            kv = dict(x.split("=", 1) for x in p[3:] if "=" in x)
            kv["abort"] = ln.split(" abort=", 1)[1]
            pages.append((p[1], int(p[2]), kv))
        elif p[0] == "ST":
            kv = dict(x.split("=", 1) for x in p[2:] if "=" in x)
            kv["abort"] = ln.split(" abort=", 1)[1]
            sts.append((int(p[1]), kv))
        elif p[0] == "ERR1":
            kv = dict(x.split("=", 1) for x in p[2:])
            err1 = (int(p[1]), int(kv["last_rx"]), kv["enabled"] == "1")
        elif p[0] == "DONE":
            done = ln
    return pages, sts, err1, done


def live_intervals(sts, end):
    out, start = [], None
    for t, kv in sts:
        if kv["live"] == "1" and start is None:
            start = t
        elif kv["live"] != "1" and start is not None:
            out.append((start, t))
            start = None
    if start is not None:
        out.append((start, end))
    return out


def judge_reads(model, pages):
    """[(verdict, detail)] for the page reads; and the count not judged."""
    bad, skipped, n = [], 0, 0
    for lab, t, kv in pages:
        if model.ambiguous(t):
            skipped += 1
            continue
        n += 1
        want_n, want_age = model.err_n(t), model.err_age_ms(t)
        want_b, want_be = model.burst(t), model.bus_error(t)
        got_age = kv.get("err_age_ms")
        if want_age is None:
            age_ok = got_age == "null"
        else:
            try:
                age_ok = want_age - EDGE_MS <= float(got_age) <= want_age + 1
            except ValueError:
                age_ok = False
        errs = []
        if kv.get("err_n") != str(want_n):
            errs.append("err_n %s (want %d)" % (kv.get("err_n"), want_n))
        if not age_ok:
            errs.append("err_age_ms %s (want %s)" % (got_age, "null" if want_age is None else "%.0f" % want_age))
        if kv.get("err_burst") != ("1" if want_b else "0"):
            errs.append("err_burst %s (want %d)" % (kv.get("err_burst"), want_b))
        if kv.get("bus_error") != str(want_be):
            errs.append("bus_error %s (want %d)" % (kv.get("bus_error"), want_be))
        if errs:
            bad.append("read %s at %.6f s: %s" % (lab, t / S, "; ".join(errs)))
    return bad, n, skipped


def judge(case, mode, out, tight_live=None):
    """(verdict, [detail lines], live time or None)."""
    pages, sts, err1, done = parse(out)
    lines = []
    if done is None:
        return "ERROR", ["the player did not finish: %s" % out[-300:]], None
    rx0 = first_rx(case)
    model = Model(case["irqs"], case["arm"], rx0, key_ons(frames_of(case["base"])))
    # setup: the driver running at the first error, and the first error on the side meant
    if err1 is None or not err1[2]:
        return "VOID", ["the driver was not running at the first error: %s" % (err1,)], None
    after = err1[1] >= case["arm"]
    meant_after = case.get("side", "post") == "post"
    if after != meant_after or (rx0 is not None and (err1[0] >= rx0) != meant_after):
        return "VOID", ["the first error at %.6f s, the last frame before it at %.6f s, the arm at %.6f s: "
                        "not %s the first frame" % (err1[0] / S, err1[1] / S, case["arm"] / S,
                                                    "after" if meant_after else "before")], None
    bad, n, skipped = judge_reads(model, pages)
    lines += bad
    lines.append("reads: %d judged, %d within %d ms of an edge, not judged; %d events from %d interrupts"
                 % (n, skipped, EDGE_MS, len(model.ev), len(model.irqs)))
    ivs = live_intervals(sts, case["end"])
    live_at = ivs[0][0] if ivs else None
    trip6 = [t for t, kv in sts if TRIP6 in kv["abort"]]
    verdict = "PASS" if not bad else "FAIL"
    if case["kind"] == "w3":
        due = model.due_in(case["arm"], case["end"])
        if due and (case["side"] == "pre" or case["spread"] == "tight"):
            return "ERROR", lines + ["the model has a trip 6 due for a PRE or POST-TIGHT case: the model or the "
                                     "case is wrong"], live_at
        if not due:
            ok = live_at is not None and not trip6
            lines.append("%s: %s, trip 6 %s (want live, no trip 6)"
                         % ("ok" if ok else "BAD", "live at %.6f s" % (live_at / S) if live_at else "never live",
                            "at %.6f s" % (trip6[0] / S) if trip6 else "none"))
        else:
            ok = live_at is None and bool(trip6)
            lines.append("%s: %s, trip 6 %s (want never live, trip 6 at the go-live check)"
                         % ("ok" if ok else "BAD", "live at %.6f s" % (live_at / S) if live_at else "never live",
                            "at %.6f s" % (trip6[0] / S) if trip6 else "none"))
            if ok:
                if tight_live is None:
                    lines.append("VOID: w3-post-tight did not go live in %s, so no go-live time to compare" % mode)
                    return "VOID", lines, live_at
                ok = abs(trip6[0] - tight_live) <= GO_LIVE_TOL_US
                lines.append("%s: trip 6 at %.6f s, w3-post-tight live at %.6f s on the same frames (want within %d us)"
                             % ("ok" if ok else "BAD", trip6[0] / S, tight_live / S, GO_LIVE_TOL_US))
        if not ok:
            verdict = "FAIL"
    else:
        dis = [t for t, kv in sts if kv["disabled"] == "1"]
        if not dis:
            return "VOID", lines + ["the M-mode latch never came (disabled never read 1)"], live_at
        late = [a for a, _b in ivs if a > dis[0]]
        again = [t for t, kv in sts if t > dis[0] and kv["disabled"] != "1"]
        ok = not late and not again
        lines.append("%s: M-mode latch at %.6f s; %s after it (want never live, disabled throughout)"
                     % ("ok" if ok else "BAD", dis[0] / S,
                        "live at %.6f s" % (late[0] / S) if late else
                        "disabled cleared at %.6f s" % (again[0] / S) if again else "never live, disabled"))
        if not ok:
            verdict = "FAIL"
        for a, b in ivs:
            due = model.due_in(a, b)
            got = [t for t in trip6 if a <= t <= b + GO_LIVE_TOL_US]
            if bool(got) != due:
                verdict = "FAIL"
                lines.append("BAD: live %.6f-%.6f s: trip 6 %s (the model: %s)"
                             % (a / S, b / S, "latched" if got else "none", "due" if due else "none due"))
        if trip6 and not any(a <= trip6[0] <= b + GO_LIVE_TOL_US for a, b in ivs):
            lines.append("NOTE: trip 6 latched at %.6f s while not live (recorded, not judged)" % (trip6[0] / S))
    return verdict, lines, live_at


# ------------------------------------------------------------------ running

def build_player(project_root, out, env):
    spec = os.path.join(project_root, "test", "gen_inhibit_spec_shim")
    b = subprocess.run("NN_TEST=night1_test.c bash build.sh %s" % out, shell=True, cwd=spec, capture_output=True,
                       text=True, env=env)
    if b.returncode or not os.path.exists(out):
        return (b.stdout + b.stderr)[-600:]
    return None


def play(player, script_path):
    r = subprocess.run([player, script_path], capture_output=True, text=True, timeout=1800)
    return r.stdout + (("\nSTDERR " + r.stderr) if r.returncode else "")


def run_all(player, cases, scripts, out_dir=None):
    """[(case, mode, verdict, lines)]."""
    res = []
    for mode in MODES:
        tight_live = None
        for c in cases:
            out = play(player, scripts[(c["name"], mode)])
            if out_dir:
                open(os.path.join(out_dir, "%s_%s.txt" % (c["name"], mode)), "w", encoding="utf-8").write(out)
            v, lines, live = judge(c, mode, out, tight_live)
            if c["name"] == "w3-post-tight":
                tight_live = live
            res.append((c["name"], mode, v, lines))
    return res


def env_for_build():
    py = sys.executable
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHON=py)
    for var, cmd in (("WICANDIR", [py, "-B", os.path.join(PROJECT, "test", "gen_inhibit_shim", "wican_ref.py")]),
                     ("DIAGDIR", [py, "-B", os.path.join(PROJECT, "test", "diag_host", "diag_host.py"), "dir"])):
        if not env.get(var):
            env[var] = subprocess.run(cmd, capture_output=True, text=True, env=env).stdout.strip()
        if not env[var]:
            raise SystemExit("no %s" % var)
    return env


# --------------------------------------------------------------- can-fail

# The implementor's trip 6 mutants that these cases reach, by name (../gen_inhibit_shim/
# mutate.py, read by product_mutants.t_mutants with ast), and product_mutants.py's X7
# and X8 (W 100 ms, W 1 ms). E1 (W from the previous interrupt), E3 (the first-frame gate
# kept across a driver start), E4 (an interrupt carrying a frame and an error), E5 (W
# strict) and E7 (ctr_bad) are not reached: no case puts interrupts 200 us apart, starts
# the driver twice or raises such an interrupt, and none reads ctr_bad; trip6ev_test.c
# catches them. From the implementor's trip 6 window fix (229986e8, 2026-12-13), E25 (the
# verdict on the newest 10 only: norm-wide's finding); E26 (a ring scan) and E27 (the burst
# kept at a key-on) are not reached: no case has a burst leave the newest 16 while it is
# recent, or a burst before a key-on; trip6ev_test.c and the implementor's shim cases
# catch them.
# At 200 (user, 2026-12-13, Q95; gen-inhibit/main d78cb81e) night 1 has no trip 6 due in any
# case, so E25 (a verdict on bursts) is no longer reached here; trip6ev_test.c's anyten and ring
# cases catch it. E28 (the threshold back to 10) makes night 1's POST-WIDE trip; E30 (err_n one
# short) changes the page's err_n. E29 (the ring back to 16) is not reached: no night-1 read has
# more than 16 events in its 10 s (it survived, 8 of 9, on 6c0490b0); trip6ev_test.c's ev_cap
# and ev_burst catch it.
NIGHT1_IMPL = ("E2_no_first_frame_gate", "E6_raw_count_to_core", "E28_trip6_threshold_10",
               "E30_err_n_search_one_short")
NIGHT1_FROM_TRIP6 = ("X7_w_100ms", "X8_w_1ms")
# The tester's own (2026-12-13, against a4e4d3d4's gen_inhibit_core.c; X21 against dd6ff103's):
# what the cases add.
NIGHT1_TESTER_MUT = {
    # spec 7, 7.1: a key-on does not clear the error history (eng: the 5 before the key-on);
    # matched against dd6ff103's code (the trip 6 window fix realigned these lines)
    "X21_keyon_keeps_history": ("firmware/main/gen_inhibit_core.c", [(
        "    st->ic.err_head       = 0;\n    st->ic.err_n          = 0;\n", "")]),
    # spec 7: a 5 s window, not 10 s
    "X22_window_5s": ("firmware/main/gen_inhibit_core.c", [(
        "    c->err_window_us = 10000000LL;\n", "    c->err_window_us = 5000000LL;\n")]),
    # X23 (11 events trip, not 10) is retired at 200 (Q95): night 1 has no trip 6 due, so a
    # higher threshold changes nothing here; product_mutants.py's X24 (201) is trip6ev_test.c's.
}


def mutants(cases, scripts, tmp, only=None):
    import product_mutants as PM
    impl, _skipped = PM.t_mutants(prefix="E")
    gone = [k for k in NIGHT1_IMPL if k not in impl]
    if gone:
        print("ERROR    not in the implementor's table: %s; nothing run" % ", ".join(gone))
        return 1
    muts = {k: impl[k] for k in NIGHT1_IMPL}
    muts.update({k: PM.TRIP6_TESTER_MUT[k] for k in NIGHT1_FROM_TRIP6})
    muts.update(NIGHT1_TESTER_MUT)
    if only:
        muts = {k: v for k, v in muts.items() if k.split("_")[0] in only or k in only}
    env = env_for_build()
    ctl = os.path.join(tmp, "control")
    PM.make_copy(ctl)
    err = build_player(ctl, os.path.join(ctl, "night1_test_bin"), env)
    if err:
        print("ERROR    control build: %s" % err)
        return 1
    got = run_all(os.path.join(ctl, "night1_test_bin"), cases, scripts)
    # A mutant is caught by a case that PASSes on the control and FAILs on the mutant. A case
    # that does not PASS on the control (a product finding) catches nothing; it is listed.
    passing = {(c, m) for c, m, v, _l in got if v == "PASS"}
    others = ["%s/%s %s" % (c, m, v) for c, m, v, _l in got if v != "PASS"]
    ok = bool(passing) and not any(v in ("ERROR", "VOID") for _c, _m, v, _l in got)
    print("%s control: %d of %d PASS%s" % ("ok      " if ok else "ERROR   ", len(passing), len(got),
                                           "; not PASS, so catching nothing: " + ", ".join(others) if others else ""))
    if not ok:
        return 1
    host_env.remove(ctl)
    caught = errors = 0
    for name in sorted(muts):
        f, edits = muts[name]
        d = os.path.join(tmp, name)
        PM.make_copy(d)
        e = PM.apply(d, f, edits)
        if e:
            print("ERROR    %s: %s" % (name, e))
            errors += 1
            continue
        e = build_player(d, os.path.join(d, "night1_test_bin"), env)
        if e:
            print("ERROR    %s: build: %s" % (name, e))
            errors += 1
            continue
        got = run_all(os.path.join(d, "night1_test_bin"), cases, scripts)
        hits = ["%s/%s %s" % (c, m, v) for c, m, v, _l in got if v == "FAIL" and (c, m) in passing]
        caught += bool(hits)
        print("%s %s  (%s)" % ("CAUGHT  " if hits else "SURVIVED", name, ", ".join(hits[:6]) or
                               "no case FAILs: %s" % ", ".join("%s/%s %s" % (c, m, v) for c, m, v, _l in got
                                                               if v != "PASS")[:200]))
        sys.stdout.flush()
        host_env.remove(d)
    print("\n%d of %d caught by a case, %d errors" % (caught, len(muts), errors))
    return 0 if caught == len(muts) and not errors else 1


# --------------------------------------------------------------- selftest

def selftest():
    fails = []

    def check(what, got, want):
        if got != want:
            fails.append("%s: got %r, want %r" % (what, got, want))
            print("FAIL     %s: got %r, want %r" % (what, got, want))
        else:
            print("ok       %s" % what)

    # grouping (spec 7): inclusive W, W from the event's first interrupt
    check("W inclusive", len(events([0, W_US])), 1)
    check("W + 1 us", len(events([0, W_US + 1])), 2)
    check("W from the first", len(events([0, 150, 300])), 2)
    check("tight 10 x 4 us", len(events(spread([(10000, 10)], 4))), 1)
    check("wide 10 x 270 us", len(events(spread([(10000, 10)], 270))), 10)
    check("spread ends at the step", spread([(1000, 3)], 270), [460, 730, 1000])
    # first frame (spec 7)
    m = Model(spread([(404000, 10)], 270), 390000, 405000, [])
    check("before the first frame: no event", (len(m.ev), m.err_n(3 * S), m.err_age_ms(3 * S), m.burst(3 * S)),
          (0, 0, None, False))
    check("before the first frame: bus_error raw", m.bus_error(3 * S), 10)
    m = Model(spread([(404000, 10)], 270), 390000, 391000, [])
    check("after, wide: 10 events, no burst at 200", (m.err_n(3 * S), m.burst(3 * S)), (10, False))
    check("after, wide: 10 events, none due at 200", m.due_in(390000, 25 * S), False)
    m = Model(spread([(460000, 200)], 270), 390000, 391000, [])
    check("after, wide: 200 events, burst", (m.err_n(3 * S), m.burst(3 * S)), (200, True))
    check("after, wide: expired at 11 s", (m.err_n(11 * S), m.burst(11 * S)), (0, False))
    check("after, wide: due at a gate at 1.5 s", m.due_in(int(1.5 * S), 20 * S), True)
    m = Model(spread([(460000, 199)], 270), 390000, 391000, [])
    check("after, wide: 199 events, no burst", (m.err_n(3 * S), m.burst(3 * S)), (199, False))
    m = Model(spread([(404000, 10)], 4), 390000, 391000, [])
    check("after, tight: 1 event, no burst", (m.err_n(3 * S), m.burst(3 * S)), (1, False))
    # key-on clears (7, 7.1): only a key-off -> key-on transition; window inclusive, cap
    check("key-ons: the first reading is none", key_ons([(1, "f 1 592 8 10"), (2, "f 2 592 8 00"),
                                                         (3, "f 3 592 8 10"), (4, "f 4 592 8 10")]), [3])
    m = Model([1 * S, 2 * S], 0, 1, [int(1.5 * S)])
    check("key-on clears", (m.err_n(3 * S), m.err_age_ms(1.7 * S)), (1, None))
    m = Model([i * 10000 for i in range(1, 251)], 0, 1, [])
    check("err_n capped at 200", m.err_n(3 * S), 200)
    m = Model([S], 0, 1, [])
    check("10.0 s inclusive", (m.err_n(11 * S), m.err_n(11 * S + 1)), (1, 0))
    check("edge read ambiguous", (m.ambiguous(11 * S + 20000), m.ambiguous(11 * S + 60000)), (True, False))
    check("read just after an interrupt ambiguous", (m.ambiguous(S + 10000), m.ambiguous(S + 60000)), (True, False))
    # recency (7): a burst 15 s ago ending 5 s ago trips, most of it out of the last 10 s (spec 11's example)
    # (at 200: 200 events 50 ms apart from 0 to 9.95 s; read at 15.1 s: the 98 from 5.1 s on)
    m = Model([i * 50000 for i in range(0, 200)], 0, 0, [])
    check("old burst, recent newest", (m.burst(15 * S + 100000), m.err_n(15 * S + 100000)), (True, 98))
    check("burst expired", m.burst(20 * S + 100000), False)
    # any 200 (7, "wherever they fall in time"): a later event does not remove a recent burst
    # (norm-wide's shape at 10, scaled: 200 events in 54 ms, then 5.3, 7.85, 8.6 and 11.45 s)
    m = Model(spread([(54000, 200)], 270) + [5300000, 7850000, 8600000, 11450000], 0, 0, [])
    check("a later event keeps the burst", (m.burst(11400000), m.burst(12160000)), (True, True))
    # ... and so do 7 more after it: the burst's oldest is no longer among the newest 200
    m = Model([i * 10000 for i in range(200)] + [3 * S + i * 100000 for i in range(7)], 0, 0, [])
    check("a burst older than the newest 200 still counts", (len(m.hist(4 * S)), m.burst(4 * S)), (207, True))
    # the judge on made-up outputs
    # (a post-wide case of 200 events, so a trip 6 is due; night 1's own has 10, below)
    case = dict(name="w3-post-wide", kind="w3", side="post", spread="wide", arm=390000,
                irqs=spread([(460000, 200)], 270), drop=None, end=25 * S, base=None)

    def fake_frames(_b):
        return [(391000, "f 391000 440 8 00"), (500000, "f 500000 592 8 10")]
    real = globals()["frames_of"]
    globals()["frames_of"] = fake_frames
    try:
        good = ("ERR1 406270 last_rx=391000 enabled=1\nST 1000 live=0 latched=0 disabled=0 abort=\n"
                "ST 1600000 live=0 latched=1 disabled=0 abort=%s\n"
                "PAGE x3.0 3000000 live=0 latched=1 disabled=0 err_n=200 err_age_ms=2540 err_burst=1 bus_error=200 "
                "abort=%s\nDONE 25000000 frames=2 errors=200 dropped=0\n" % (TRIP6, TRIP6))
        check("judge: post-wide correct", judge(case, "PASSIVE", good, 1600500)[0], "PASS")
        check("judge: post-wide latched late", judge(case, "PASSIVE", good, 1500000)[0], "FAIL")
        check("judge: post-wide err_n 16", judge(case, "PASSIVE", good.replace("err_n=200", "err_n=16"),
                                                 1600500)[0], "FAIL")
        check("judge: post-wide no burst", judge(case, "PASSIVE", good.replace("err_burst=1", "err_burst=0"),
                                                 1600500)[0], "FAIL")
        check("judge: bus_error not raw", judge(case, "PASSIVE", good.replace("bus_error=200", "bus_error=1"),
                                                1600500)[0], "FAIL")
        check("judge: age null", judge(case, "PASSIVE", good.replace("err_age_ms=2540", "err_age_ms=null"),
                                       1600500)[0], "FAIL")
        # night 1's own post-wide: 10 events, no trip 6 due at 200 (Q95): live, no trip 6
        c10 = dict(case, irqs=spread([(404000, 10)], 270))
        g10 = ("ERR1 401570 last_rx=391000 enabled=1\nST 1000 live=0 latched=0 disabled=0 abort=\n"
               "ST 1600000 live=1 latched=0 disabled=0 abort=\n"
               "PAGE x3.0 3000000 live=1 latched=0 disabled=0 err_n=10 err_age_ms=2596 err_burst=0 bus_error=10 "
               "abort=\nDONE 25000000 frames=2 errors=10 dropped=0\n")
        check("judge: night-1 post-wide at 200 correct", judge(c10, "PASSIVE", g10, 1600500)[0], "PASS")
        check("judge: night-1 post-wide at 200 tripped", judge(c10, "PASSIVE", g10.replace(
            "ST 1600000 live=1 latched=0 disabled=0 abort=", "ST 1600000 live=0 latched=1 disabled=0 abort=" + TRIP6),
            1600500)[0], "FAIL")
        check("judge: night-1 post-wide at 200 burst", judge(c10, "PASSIVE", g10.replace("err_burst=0", "err_burst=1"),
                                                             1600500)[0], "FAIL")
        check("judge: tight case with a trip due", judge(dict(case, spread="tight"), "PASSIVE", good, 1600500)[0],
              "ERROR")
        check("judge: went live", judge(case, "PASSIVE", good.replace("ST 1600000 live=0 latched=1",
                                                                      "ST 1600000 live=1 latched=0"),
                                        1600500)[0], "FAIL")
        check("judge: no tight live time", judge(case, "PASSIVE", good, None)[0], "VOID")
        check("judge: errors on the wrong side", judge(case, "PASSIVE", good.replace("last_rx=391000", "last_rx=-1"),
                                                       1600500)[0], "VOID")
        check("judge: driver not running", judge(case, "PASSIVE", good.replace("enabled=1", "enabled=0"),
                                                 1600500)[0], "VOID")
        check("judge: no DONE", judge(case, "PASSIVE", good.split("DONE")[0], 1600500)[0], "ERROR")
        pre = dict(case, name="w3-pre-wide", side="pre", drop=(390000, 405000), irqs=spread([(404000, 10)], 270))
        globals()["frames_of"] = lambda _b: [(405500, "f 405500 440 8 00")]
        pgood = ("ERR1 401570 last_rx=-1 enabled=1\nST 1000 live=0 latched=0 disabled=0 abort=\n"
                 "ST 1600000 live=1 latched=0 disabled=0 abort=\n"
                 "PAGE x3.0 3000000 live=1 latched=0 disabled=0 err_n=0 err_age_ms=null err_burst=0 bus_error=10 "
                 "abort=\nDONE 25000000 frames=2 errors=10 dropped=0\n")
        check("judge: pre correct", judge(pre, "PASSIVE", pgood)[0], "PASS")
        check("judge: pre counted", judge(pre, "PASSIVE", pgood.replace("err_n=0", "err_n=10"))[0], "FAIL")
        check("judge: pre tripped", judge(pre, "PASSIVE", pgood.replace(
            "ST 1600000 live=1 latched=0 disabled=0 abort=", "ST 1600000 live=0 latched=1 disabled=0 abort=" + TRIP6))[0],
            "FAIL")
        eng = dict(name="eng-wide", kind="eng", spread="wide", arm=2000, irqs=[10 * S], drop=None, end=40 * S,
                   base=None)
        globals()["frames_of"] = lambda _b: [(3000, "f 3000 592 8 10")]
        egood = ("ERR1 10000000 last_rx=9999000 enabled=1\nST 3000 live=0 latched=0 disabled=0 abort=\n"
                 "ST 1500000 live=1 latched=0 disabled=0 abort=\nST 5000000 live=0 latched=1 disabled=1 abort=m\n"
                 "PAGE a 12000000 live=0 latched=1 disabled=1 err_n=1 err_age_ms=2000 err_burst=0 bus_error=1 "
                 "abort=m\nDONE 40000000 frames=1 errors=1 dropped=0\n")
        check("judge: eng correct", judge(eng, "PASSIVE", egood)[0], "PASS")
        check("judge: eng live after the latch", judge(eng, "PASSIVE", egood.replace(
            "PAGE a", "ST 9000000 live=1 latched=0 disabled=1 abort=\nPAGE a"))[0], "FAIL")
        check("judge: eng latch cleared", judge(eng, "PASSIVE", egood.replace(
            "PAGE a", "ST 9000000 live=0 latched=0 disabled=0 abort=\nPAGE a"))[0], "FAIL")
        check("judge: eng no latch", judge(eng, "PASSIVE", egood.replace("disabled=1", "disabled=0"))[0], "VOID")
        check("judge: eng trip 6 while live, none due", judge(eng, "PASSIVE", egood.replace(
            "ST 5000000 live=0 latched=1 disabled=1 abort=m",
            "ST 4000000 live=0 latched=1 disabled=0 abort=%s\nST 5000000 live=0 latched=1 disabled=1 abort=m"
            % TRIP6))[0], "FAIL")
        check("judge: eng age out of margin", judge(eng, "PASSIVE", egood.replace("err_age_ms=2000",
                                                                                  "err_age_ms=1900"))[0], "FAIL")
    finally:
        globals()["frames_of"] = real
    print("\n%d failed" % len(fails))
    return 1 if fails else 0


# ----------------------------------------------------------------------- main

def main():
    if "--selftest" in sys.argv:
        return selftest()
    if os.name != "posix":
        print("ERROR    Linux only (build.sh, madhouse-debian); nothing run")
        return 2
    args = sys.argv[1:]

    def opt(k):
        return args[args.index(k) + 1] if k in args else None
    project_dir, scn_dir, out_dir = opt("--project-dir"), opt("--scn-dir"), opt("--out")
    tmp = host_env.scratch_dir("night1-shim")
    try:
        if scn_dir:
            os.makedirs(scn_dir, exist_ok=True)
        cases = build_cases(Record(project_dir), scn_dir or tmp, project_dir)
        scripts = {}
        for c in cases:
            for m in MODES:
                p = os.path.join(tmp, "%s_%s.script" % (c["name"], m))
                open(p, "w", encoding="utf-8").write(script(c, m))
                scripts[(c["name"], m)] = p
        if "--mutants" in args:
            only = set(opt("--only").split(",")) if opt("--only") else None
            return mutants(cases, scripts, tmp, only)
        ident = host_env.host_identity(True)
        print(host_env.describe(ident))
        head = subprocess.run(["git", "-C", HERE, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", PROJECT, "status", "--porcelain", "--", "firmware/main", "test"],
                               capture_output=True, text=True).stdout.strip()
        print("HEAD %s; firmware/main and test/ %s" % (head, "MODIFIED:\n" + dirty if dirty else "unmodified"))
        env = env_for_build()
        player = os.path.join(tmp, "night1_test_bin")
        err = build_player(PROJECT, player, env)
        if err:
            print("ERROR    build: %s" % err)
            return 1
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        res = run_all(player, cases, scripts, out_dir)
        summary = [host_env.describe(ident), "HEAD %s" % head]
        worst = 0
        for name, mode, v, lines in res:
            row = "[%-5s] %-14s %-7s" % (v, name, mode)
            print(row)
            summary.append(row)
            for ln in lines:
                print("          " + ln)
                summary.append("          " + ln)
            worst |= v != "PASS"
        tail = "%d of %d PASS" % (sum(v == "PASS" for _n, _m, v, _l in res), len(res))
        print(tail)
        if out_dir:
            open(os.path.join(out_dir, "summary.txt"), "w", encoding="utf-8").write("\n".join(summary + [tail]) + "\n")
        return 1 if worst or dirty else 0
    finally:
        host_env.remove(tmp)


if __name__ == "__main__":
    sys.exit(main())
