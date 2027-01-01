#!/usr/bin/env python3
"""The stimulus and the judge of engmon_diag_bench.py (engine-monitor SPEC M8.3, M6.3), with no bench.
Gen-inhibit tester, 2026-12-31.

    python3.13 -B test_engmon_diag_bench.py             the checks
    python3.13 -B test_engmon_diag_bench.py --mutants   and each broken form of the tool must fail them

The board is a small model: a state for each moment, its pages on the bus and its status page. It is the correct
one, or has one fault. The frames are decoded by the module's DBC from git, as on the bench.
"""
import os
import shutil
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("ENGMON_DIAG_DIR") or HERE)
sys.path.append(HERE)
sys.path.append(os.path.normpath(os.path.join(HERE, "..", "..", "test", "gen_inhibit_spec_shim")))
import engmon_diag_bench as B           # noqa: E402
import engmon_diag_check as EC          # noqa: E402
import gi_paths                         # noqa: E402

FAILS = []
TOOLS = EC.decoders()
T0 = 1000.0
MODES = ("off", "dry_run", "until_passed")
TRIPS = {"": 0, "overspeed": 1}
WHY = {"boot": 0, "request": 1}


def check(name, ok, detail=""):
    if not ok:
        FAILS.append(name)
    print("%-4s %s%s" % ("ok" if ok else "FAIL", name, "" if ok else ": %s" % (str(detail)[:400],)))


# ------------------------------------------------------------------ the model

def timeline():
    """[(what, t0, t1)]: the sections, 0.3 s between them, then the trip's part."""
    out, t = [], T0
    for what, _p, seconds in B.SECTIONS:
        out.append([what, t + 0.3, t + 0.3 + seconds])
        t += 0.3 + seconds
    return out, t


SECT, TRIP0 = timeline()
TRIP_AT, OFF_AT, END = TRIP0 + 2.0, TRIP0 + 5.0, TRIP0 + 7.0


def state(t, zero=2100):
    """The page's engine_monitor at t, and the inhibit's mode."""
    what, t0 = "off", T0
    for w, a, _b in SECT:
        if t >= a - 0.3:
            what, t0 = w, a - 0.3
    mode = {"dry_run_alone": "dry_run", "until_passed_alone": "until_passed", "both": "until_passed"}.get(what, "off")
    own = 4 if what in ("both", "inhibit_alone") else 0
    since = t - t0 + (16.3 if what == "both" else 0.0)
    rpm = 1800
    if what not in ("off", "off_again"):
        rpm = [r for at, r in B.SPEEDS if t - t0 - 0.3 >= at or not at][-1]
    trip = ""
    if t >= TRIP0:
        mode, since, rpm = "until_passed", t - TRIP0, 3050 if t >= TRIP_AT - 0.1 else 1800
        trip = "overspeed" if t >= TRIP_AT else ""
    if t >= OFF_AT:
        mode = "off"
    run = mode != "off" and since >= 1.0 and not trip
    ms = int(max(0.0, min(since, TRIP_AT - TRIP0 if t >= TRIP0 else since) - 1.0) * 1000) if mode != "off" else 0
    return {"mode": mode, "off_reason": ("boot" if what == "off" else "request") if mode == "off" else "", "run": run,
            "wait": "hold" if mode != "off" and not run and not trip else "", "last_end": "", "trip": trip, "trip_intercept": "",
            "engine_rpm": rpm, "torque_nm": 12.345 if run else 0.0, "cap_nm": max(-20.0, min(50.0, (zero - rpm) / 6.0)), "cap_zero_rpm": zero,
            "running_ms": ms, "monitors_done": 1, "monitors_live": True}, own


def frame_of(i, p, own, last, **wrong):
    """The bytes of one diag page. wrong: {a signal: its wrong value}."""
    if i == 0x7FA:
        d = [1, MODES.index(p["mode"]), p["run"] | p["monitors_live"] << 1 | p["monitors_done"] << 2, 5 if p["wait"] == "hold" else 0,
             WHY[p["off_reason"] or last], 0, TRIPS[p["trip"]], 0]
        for k, v in wrong.items():
            if k.startswith("b"):
                d[int(k[1:])] = v
        return bytes(d)
    if i == 0x7FB:
        tq, cap = int((wrong.get("torque", p["torque_nm"]) + 1000) / 0.125), int((wrong.get("cap", p["cap_nm"]) + 40) / 0.5)
        return B.le(wrong.get("rpm", p["engine_rpm"])) + B.le(tq) + bytes([cap, wrong.get("zero", p["cap_zero_rpm"]) // 10]) + B.le(
            wrong.get("running", p["running_ms"] // 1000))
    if i == 0x7F1:
        return STATUS[wrong.get("inhibit", own)]
    return bytes(8)


def status_bytes():
    """0x7F1 of each inhibit mode used here, each read back through the DBC: (mode, bytes)."""
    for mode in (0, 4):
        d = bytes([9, 0, mode, 0, 0, 0, 0, 0])
        if TOOLS[1](EC.Frame(0, 0x7F1, 8, False, False, d.hex(), 0, "", "", {}, {})) == mode:
            yield mode, d


STATUS = dict(status_bytes())
ORDER = (0x7F1, 0x7FA, 0x7F2, 0x7FB, 0x7F3, 0x7F8, 0x7F9)


def board(zero=2100, step=1.2 / 7, wrong=None, at=lambda t: True, order=ORDER, stray=(), answers=("until_passed",), gap=0.15, form=(8, False, False),
          skip_trip=False, no_run=()):
    """(the record, the witness's frames). wrong: {id: {signal: value}}, in the frames that at() takes."""
    frames, looks, vcm = [], [], []
    def st(t):                          # noqa: E306
        p, own = state(t, zero)
        if skip_trip and p["trip"]:
            p.update(trip="", run=True)
        if p["mode"] in no_run:
            p.update(run=False, wait="hold", torque_nm=0.0)
        return p, own
    t, k, last = T0, 0, "boot"
    while t < END:
        p, own = st(t)
        last = p["off_reason"] or last
        if p["mode"] != "off" or own:
            i = order[k % len(order)]
            k += 1
            w = (wrong or {}).get(i, {}) if at(t) else {}
            frames.append((t, i, *(form if i == 0x7FB else (8, False, False)), frame_of(i, p, own, last, **w).hex()))
        t += step
    frames += [(x, 0x7F1, 8, False, False, STATUS[0].hex()) for x in stray]
    t = T0 - 0.5
    while t < END + 1:
        a, b = t, t + 0.03
        looks.append([a, b, dict(st(max(T0, t + 0.015))[0])])
        t = b + gap
    n = 0
    while T0 + n * 0.01 < END:
        t = T0 + n * 0.01
        vcm.append(t)
        frames.append((t, 0x051, 6, False, False, "0b0080ff7f00"))
        p = st(t)[0]
        if p["run"] and p["mode"] in answers:
            frames.append((t + 0.001, 0x051, 6, False, False, "0b6080ff7f01"))
        n += 1
    rec = {"zero": 2100, "sections": [list(s) for s in SECT], "looks": looks, "sender": {"fail": 0, "first_errors": [], "vcm": vcm}}
    return rec, sorted(frames)


def judged(rec, frames):
    return B.judge(rec, frames, TOOLS)


def failed(res):
    return sorted(r[0] for r in res if r[1] is False)


def voided(res):
    return sorted(r[0] for r in res if r[1] is None)


# ------------------------------------------------------------------ the checks

def the_judge():
    check("the model has 0x7F1 of both modes", sorted(STATUS) == [0, 4], STATUS)
    res = judged(*board())
    check("the correct board passes", B.verdict(res) == "PASS", [r for r in res if r[1] is not True])
    names = {r[0] for r in res}
    want = {"same", "off_reason", "frame", "values", "values_frame", "zero", "trip", "off_rotation", "off_again_rotation", "off_silent", "off_again_silent",
            "dry_run_alone_silent", "inhibit_alone_silent", "until_passed_alone_answers"} | {
            w + x for w in ("dry_run_alone", "until_passed_alone", "both", "inhibit_alone") for x in ("_rotation", "_mode")}
    check("every line is there", names == want, names ^ want)
    dry = lambda t: SECT[1][1] + 3 < t < SECT[1][2]         # noqa: E731
    for what, i, wrong, line in (
            ("the mode", 0x7FA, {"b1": 2}, "same"), ("the run bit", 0x7FA, {"b2": 0b0110}, "same"), ("the wait", 0x7FA, {"b3": 2}, "same"),
            ("the trip", 0x7FA, {"b6": 4}, "same"), ("the reason for Off", 0x7FA, {"b4": 2}, "off_reason"),
            ("a bit that is not used", 0x7FA, {"b2": 0b10111}, "frame"), ("the engine speed", 0x7FB, {"rpm": 1799}, "values"),
            ("the torque", 0x7FB, {"torque": 11.0}, "values"), ("the cap", 0x7FB, {"cap": 10.0}, "values"),
            ("the running time", 0x7FB, {"running": 40}, "values"), ("the running time, at 0", 0x7FB, {"running": 0}, "values")):
        res = judged(*board(wrong={i: wrong}, at=dry))
        check("%s wrong fails its line, and only that" % what, failed(res) == [line], failed(res))
    res = judged(*board(wrong={0x7FB: {"running": 5}}, at=lambda t: SECT[1][1] + 8 < t < SECT[1][1] + 9.5))
    check("a running time 2 s behind fails", failed(res) == ["values"], failed(res))
    res = judged(*board(wrong={0x7FB: {"zero": 2300}}, at=dry))
    check("another zero point on the bus fails", failed(res) == ["values", "zero"], failed(res))
    res = judged(*board(zero=2300))
    check("an image with the other zero point fails", failed(res) == ["zero"], failed(res))
    res = judged(*board(form=(7, False, False)))
    check("0x7FB with another DLC fails", "values_frame" in failed(res), failed(res))
    res = judged(*board(form=(8, True, False)))
    check("0x7FB with an extended ID fails", "values_frame" in failed(res), failed(res))
    armed = ["both_rotation", "dry_run_alone_rotation", "inhibit_alone_rotation", "until_passed_alone_rotation"]
    res = judged(*board(step=0.24))
    check("the step of five pages fails each armed section", failed(res) == armed, failed(res))
    res = judged(*board(order=ORDER[:1] + ORDER[2:3] + ORDER[4:], step=0.24))
    check("a board with no page of the module fails", {"same", "values", "zero"} | set(armed) <= set(failed(res)), failed(res))
    res = judged(*board(order=ORDER + ORDER[:3] + ORDER[4:5] + ORDER[3:4] + ORDER[5:]))
    check("another order now and then fails", set(armed) <= set(failed(res)), failed(res))
    res = judged(*board(wrong={0x7F1: {"inhibit": 4}}, at=dry))
    check("the inhibit's mode wrong on 0x7F1 fails", failed(res) == ["dry_run_alone_mode"], failed(res))
    res = judged(*board(stray=(SECT[0][1] + 2.0,)))
    check("a page while both are off fails", failed(res) == ["off_rotation"], failed(res))
    res = judged(*board(answers=("until_passed", "dry_run")))
    check("an answer in Dry run fails", failed(res) == ["dry_run_alone_silent"], failed(res))
    res = judged(*board(answers=()))
    check("no answer in Until passed fails", failed(res) == ["until_passed_alone_answers"], failed(res))
    rec, fr = board()
    rec["looks"][40][2] = None
    check("a page without the module fails", failed(judged(rec, fr)) == ["module"])
    for what, kw, line in (("no trip", {"skip_trip": True}, "trip"), ("no run in Dry run", {"no_run": ("dry_run",)}, "dry_run_alone_run"),
                           ("too few looks", {"gap": 1.1}, "looks")):
        res = judged(*board(**kw))
        check("%s is VOID" % what, line in voided(res) and B.verdict(res) == "VOID", [r for r in res if r[1] is not True])
    for what, change, line in (("a lost frame of the sender", lambda r: r["sender"].update(fail=1, first_errors=["x"]), "sender"),
                               ("the witness's word", lambda r: r.update(witness_void="no hardware clock"), "witness"),
                               ("a section that did not run", lambda r: r["sections"].pop(3), "sections")):
        rec, fr = board()
        change(rec)
        res = judged(rec, fr)
        check("%s is VOID" % what, voided(res) == [line] and B.verdict(res) == "VOID", voided(res))
    check("a FAIL outranks a VOID", B.verdict([("a", None, ""), ("b", False, "")]) == "FAIL")
    check("nothing judged is VOID", B.verdict([]) == "VOID")
    rec, fr = board()
    check("finish() gives 0, and 1 for a FAIL", B.finish(rec, fr, TOOLS) == 0 and B.finish(dict(rec, zero=2300), fr, TOOLS) == 1)
    frames, bare = B.framed([(10.0, 0x7FA, 8, False, False, "01")], [[9.0, 9.1, {"n": 1}], [9.5, 9.6, {"n": 2}], [9.9, 9.97, {"n": 3}], [10.02, 10.1, {"n": 4}],
                                                                     [10.2, 10.3, {"n": 5}]])
    check("a page within the clocks' margin is not taken for before or after", not bare and frames[0].was == {"n": 2} and frames[0].now == {"n": 5},
          (frames, bare))


class Bus:
    def __init__(self, heard=(), lose=0):
        self.heard, self.sent, self.lose = list(heard), [], lose

    def recv(self, timeout=None):
        return self.heard.pop(0) if self.heard else None

    def send(self, m, timeout=None):
        if self.lose:
            self.lose -= 1
            raise OSError("full")
        self.sent.append((m.arbitration_id, bytes(m.data), m.is_extended_id))


def heard(a, d, err=False):
    return types.SimpleNamespace(arbitration_id=a, data=d, is_error_frame=err)


def the_sender():
    b = Bus()
    s = B.Sender(b)
    for n in range(20):
        s.once(n)
    ids = [a for a, _d, _x in b.sent]
    check("the fast frames go each time, the slow ones each tenth", all(ids.count(a) == 20 for a in (0x051, 0x054, 0x471, 0x5A2))
          and all(ids.count(a) == 2 for a in (0x617, 0x592, 0x63A, 0x63C)), ids)
    check("standard IDs", not any(x for _a, _d, x in b.sent))
    vcm = [d for a, d, _x in b.sent if a == 0x051]
    check("the VCM idles the engine (M4): B0 0x0B, -39.5 Nm at 1800 rpm, 1000 rpm, a counter that runs on",
          all(d[0] == 0x0B and len(d) == 6 and abs(B.torque_of(d) + 39.492) < 0.07 and d[3] | d[4] << 8 == 0x7FFF + 1000 for d in vcm)
          and [d[5] for d in vcm] == [n & 15 for n in range(20)], vcm[:3])
    last = lambda a: [d for i, d, _x in b.sent if i == a][-1]       # noqa: E731
    u = lambda d, i: d[i] | d[i + 1] << 8                           # noqa: E731
    check("1800 rpm, over 40 mph, no VCM fault, the key on", u(last(0x054), 0) == 0x7FFF + 1800 and u(last(0x5A2), 2) - 0x7FFF > 4140
          and last(0x617)[7] != 0xCA and last(0x592)[0] & 0x10)
    check("the generator follows the VCM's torque with no answer", abs((u(last(0x471), 0) - 32768) / 8 + 39.5) < 0.07, last(0x471))
    b.heard = [heard(0x7FA, b"\1" * 8), heard(0x051, bytes([0x0B]) + B.le(32768 + 160) + bytes(3)), heard(0x051, bytes(8), err=True)]
    s.once(20)
    check("... and the board's, when it answers", u(last(0x471), 0) == 32768 + 160, last(0x471))
    s.rpm = 1700
    s.once(21)
    check("the speed is the tool's", u(last(0x054), 0) == 0x7FFF + 1700)
    b = Bus(lose=3)
    s = B.Sender(b)
    s.once(1)
    check("a lost frame is counted, and a VCM frame only when it went", s.fail == 3 and len(s.vcm) == 1 and len(s.first_errors) == 3, (s.fail, s.vcm))
    s = B.Sender(Bus(lose=4))
    s.once(1)
    check("... not when it did not", s.fail == 4 and s.vcm == [])


def the_looker():
    pages = [{"engine_monitor": {"run": False}}, None, {"engine_monitor": {"run": True}}, {"mode": 0}]
    k = B.Looker(lambda: pages.pop(0) if pages else None)
    for _ in range(4):
        k.once()
    check("each page read is kept, one that was not read is counted", [x[2] for x in k.looks] == [{"run": False}, {"run": True}, None] and k.unread == 1,
          k.looks)
    check("the read's times are in order", all(a <= b for a, b, _p in k.looks))
    check("until() does not take a look from before", k.until(lambda p: p["run"], 0.1) is False)


def the_drive():
    asked, snd = [], types.SimpleNamespace(rpm=0)
    at = {"t": 50.0}
    speeds = []
    real = B.time
    B.time = types.SimpleNamespace(time=lambda: at["t"], sleep=lambda s: (at.update(t=at["t"] + s), speeds.append((round(at["t"], 1), snd.rpm))))
    try:
        rec = {"sections": []}
        B.sections(lambda p: asked.append(p), snd, types.SimpleNamespace(until=lambda want, s: True), rec)
    finally:
        B.time = real
    check("the requests, in order", asked == ["/engine_monitor_arm?mode=dry_run", "/engine_monitor_arm?mode=until_passed", "/gen_inhibit_set?mode=4",
                                              "/engine_monitor_disarm", "/gen_inhibit_set?mode=0", "/engine_monitor_arm?mode=until_passed",
                                              "/engine_monitor_disarm"], asked)
    check("each section has its length", [(s[0], round(s[2] - s[1], 1)) for s in rec["sections"]] == [(w, s) for w, _p, s in B.SECTIONS], rec)
    check("all speeds are driven, and one over the trip's 3000 rpm", {1800, 1700, 1951} < {r for _t, r in speeds} and max(r for _t, r in speeds) > 3000)
    rows = B.unpack([(0, 1.5, 0x7FB, "800" + "ab" * 8), (1, 1.6, 0x7FA, "710" + "cd" * 7)])
    check("the witness's rows carry the form", rows == [(1.5, 0x7FB, 8, False, False, "ab" * 8), (1.6, 0x7FA, 7, True, False, "cd" * 7)], rows)


MUTANTS = (
    ("the module's frames are not compared", "    bad = []\n    moving", "    return []\n    moving"),
    ("the engine speed is not judged", '("em_engine_rpm", "engine_rpm", 0, 0), ', ""),
    ("the torque is not judged", '("em_torque", "torque_nm", 0.126, 0.126), ', ""),
    ("the torque is never judged as it moves", 'if name == "em_torque" and moving:', 'if name == "em_torque":'),
    ("the cap is not judged", ', ("em_cap", "cap_nm", 0.5, 0.001)', ""),
    ("any running time up to now passes", 'if not f.was["running_ms"] / 1000.0 - 1.0 < sig["em_running"] <= ', 'if not sig["em_running"] <= '),
    ("the zero point of the page only", "zeros == paged == {rec[\"zero\"]}", "paged == {rec[\"zero\"]}"),
    ("any zero point that agrees", "zeros == paged == {rec[\"zero\"]}", "zeros == paged"),
    ("0x7FB's form is not judged", "        if f.dlc != 8 or f.ext or f.rtr:\n", "        if False:\n"),
    ("an extended ID passes", "f.dlc != 8 or f.ext or f.rtr", "f.dlc != 8 or f.rtr"),
    ("too few looks pass", "    if bare:\n", "    if False:\n"),
    ("a late look counts", "LOOK_S = 0.9", "LOOK_S = 9.0"),
    ("the clocks' margin is 0", "MARGIN_S = 0.05", "MARGIN_S = 0.0"),
    ("an answer in Dry run passes", 'SILENT = ("off", "dry_run_alone", ', 'SILENT = ("off", '),
    ("no answer passes", "got > sent / 2", "got >= 0"),
    ("a run need not come", "        if what in RUNS and not any(", "        if what in RUNS and False and not any("),
    ("the trip need not come", '    if not any(p["trip"] == TRIP for _a, _b, p in looks):', '    if False:'),
    ("a section may be missing", "    if missing:\n", "    if False:\n"),
    ("the sender's losses pass", '    if rec["sender"]["fail"]:\n', "    if False:\n"),
    ("the witness's word is not heard", '    if rec.get("witness_void"):\n', "    if False:\n"),
    ("a page without the module passes", '    if len(looks) < len(rec["looks"]) or not looks:', "    if not looks:"),
    ("a VOID outranks a FAIL", 'return "FAIL" if any(r[1] is False for r in res) else "VOID" if not res or any(r[1] is None for r in res) else "PASS"',
     'return "VOID" if not res or any(r[1] is None for r in res) else "FAIL" if any(r[1] is False for r in res) else "PASS"'),
    ("nothing judged passes", '"VOID" if not res or any(', '"VOID" if any('),
    ("the generator does not follow the board", "                self.told = torque_of(m.data)\n", "                pass\n"),
    ("an error frame is taken for an answer", " and not m.is_error_frame", ""),
    ("a lost frame is not counted", "                self.fail += 1\n", ""),
    ("the slow frames go each time", "    if n % 10 == 0:\n", "    if True:\n"),
    ("the counter stands still", "bytes([n & 15])", "bytes([0])"),
    ("the key is off", "bytes([0x10]) + bytes(7)", "bytes(8)"),
    ("under 40 mph", "0x7FFF + 5700", "0x7FFF + 3900"),
    ("a page that was not read is kept", "            self.unread += 1\n", "            self.looks.append([t0, t0, None])\n"),
    ("until() takes an old look", "time.time() + limit_s, len(self.looks)", "time.time() + limit_s, 0"),
    ("the board is left armed after the trip", "        time.sleep(3.0)             # the trip on two rounds of the pages\n    post(DISARM)\n",
     "        time.sleep(3.0)             # the trip on two rounds of the pages\n"),
    ("the speed does not change", "            snd.rpm = rpm\n", ""),
    ("the DLC is lost", "int(h[0]), h[1]", "8, h[1]"),
)


def mutants():
    base, left = gi_paths.scratch("mutants-engmon_diag"), 0
    src = open(os.path.join(HERE, "engmon_diag_bench.py"), encoding="utf-8").read()
    for n, (what, old, new) in enumerate((("the control", "", ""),) + MUTANTS):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        if n and src.count(old) != 1:
            print("ERROR     %s: %d matches" % (what, src.count(old)))
            left += 1
            continue
        text = (src.replace(old, new) if n else src).replace("HERE = os.path.dirname(os.path.abspath(__file__))", "HERE = %r" % HERE)
        open(os.path.join(d, "engmon_diag_bench.py"), "w", encoding="utf-8").write(text)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True, env=dict(os.environ, ENGMON_DIAG_DIR=d))
        hit = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        good = bool(hit) if n else r.returncode == 0
        left += not good
        print("%s %s  %s" % (("KILLED   " if n else "PASS     ") if good else "SURVIVED ", what, (hit[0][5:130] if hit else r.stderr[-160:]) if n or not good else ""))
        shutil.rmtree(d)
    gi_paths.remove_tree(base)
    print("%d of %d planted faults caught" % (len(MUTANTS) - left, len(MUTANTS)))
    return 1 if left else 0


if __name__ == "__main__":
    if "--mutants" in sys.argv[1:]:
        sys.exit(mutants())
    the_judge()
    the_sender()
    the_looker()
    the_drive()
    print("%d FAIL" % len(FAILS) if FAILS else "all checks pass")
    sys.exit(1 if FAILS else 0)
