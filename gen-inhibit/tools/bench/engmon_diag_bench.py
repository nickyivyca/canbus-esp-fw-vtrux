#!/usr/bin/env python3
"""The engine monitor's diag frames, 0x7FA and 0x7FB, on a real bus (engine-monitor SPEC M8.3 and
diag/engmon_diag_schema.md; user, 2026-12-31, Q204), and the cap's zero point of the image (M6.3).
The bench half of test/gen_inhibit_spec_shim/engmon_diag_check.py. Gen-inhibit tester, 2026-12-31.

THE STIMULUS. The PCAN sends the frames that the module reads (M3.4) every 10 ms, and 0x617, 0x592, 0x63A and
0x63C every 100 ms, with the values of M4.1: the VCM idles the engine, 1800 rpm, 55 mph, no fault. The layouts
are those of the host test, engmon_test.c. 0x471 follows the last 0x051 on the bus, the board's answer too. The
engine does not react to the torque, so this is not M9.3. The Kvaser is the witness.

THE SECTIONS: both off; the module alone in Dry run; the module alone in Until passed; with the inhibit in
PASSIVE; the inhibit alone; both off again; then Until passed once more, to an overspeed trip. In an armed
section the engine speed is 1800, then 1700, then 1951 rpm.

JUDGED:
  same        each signal of each frame agrees with the status page just before or just after it. A number that
              moves lies between the two, to its step
  off_reason  em_off_reason is the last reason that the page gave
  frame       standard ID, DLC 8, schema 1, the bits that are not used 0
  rotation    while anything is armed: the seven pages in one order, each again after 1.2 s (0.1 s to either
              side), and 0x7F1's mode is the inhibit's. While both are off: none
  zero        0x7FB and the page say the image's zero point, --zero, all the time
  silent      no 0x051 of the board in Dry run, nor with the module off (M2, M3.1). In Until passed there are some
VOID: a run or the trip did not come, the sender lost a frame, the page was read too seldom, or the witness is not
on its hardware clock. A FAIL outranks a VOID.

    GI_WICAN_SSID=... python3.13 -B engmon_diag_bench.py --image <the flashed .bin> --zero 2100 --out <folder>
    python3.13 -B engmon_diag_bench.py --judge <record.json>        (a saved run; no bench)
Exit 0 PASS, 1 FAIL, 2 refused or VOID. Writes engmon_diag_<stamp>.json and its witness file. The board ends in
mode 0 with the module off. Tested by test_engmon_diag_bench.py (no bench).
"""
import argparse
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SHIM = os.path.normpath(os.path.join(HERE, "..", "..", "test", "gen_inhibit_spec_shim"))
sys.path.insert(0, HERE)
sys.path.append(SHIM)
import engmon_diag_check as EC          # noqa: E402

VCM = 0x051
OWN = (0x7FA, 0x7FB)
MARGIN_S = 0.05             # the witness's clock against the PC's, and a page's way through the board's queue
LOOK_S = 0.9                # two looks at the page are nearer than this, or the running time cannot be judged
ARMED_S, OFF_S = 16.0, 4.0
SPEEDS = ((0.0, 1800), (8.0, 1700), (12.0, 1951))
ARM, DISARM, INHIBIT = "/engine_monitor_arm?mode=%s", "/engine_monitor_disarm", "/gen_inhibit_set?mode=%d"
SECTIONS = (("off", None, OFF_S), ("dry_run_alone", ARM % "dry_run", ARMED_S), ("until_passed_alone", ARM % "until_passed", ARMED_S),
            ("both", INHIBIT % 4, ARMED_S), ("inhibit_alone", DISARM, ARMED_S), ("off_again", INHIBIT % 0, OFF_S))
RUNS = ("dry_run_alone", "until_passed_alone")                          # a run must be on in these
SILENT = ("off", "dry_run_alone", "inhibit_alone", "off_again")         # no 0x051 of the board in these
TRIP = "overspeed"


# ------------------------------------------------------------------ the stimulus

def le(v):
    return bytes([v & 0xFF, v >> 8 & 0xFF])


def torque_of(data):
    return ((data[1] | data[2] << 8) - 32768) / 8.0


def idle_nm(rpm):
    """M4: the VCM's idle line."""
    return -35.3 - 5.24 * (rpm - 1000) / 1000.0


def tick(n, rpm, told):
    """The frames of the 10 ms number n: [(id, data)]. told: the torque of the last 0x051 on the bus."""
    out = [(0x054, le(0x7FFF + rpm) + bytes(3)), (0x471, le(32768 + round(told * 8)) + bytes(5)),
           (0x5A2, bytes(2) + le(0x7FFF + 5700) + bytes(4))]
    if n % 10 == 0:
        out += [(0x617, bytes(8)), (0x592, bytes([0x10]) + bytes(7)), (0x63A, bytes(8)), (0x63C, bytes([0, 0, 0, 0, 0, 0x40, 0, 0]))]
    return out + [(VCM, bytes([0x0B]) + le(32768 + round(idle_nm(rpm) * 8)) + le(0x7FFF + 1000) + bytes([n & 15]))]


class Sender(threading.Thread):
    """tick() each 10 ms on one bus, which also hears the board's 0x051."""

    def __init__(self, bus):
        super().__init__(daemon=True)
        self.bus, self.rpm, self.told = bus, 1800, idle_nm(1800)
        self.stop_flag = threading.Event()
        self.vcm, self.fail, self.first_errors = [], 0, []

    def once(self, n):
        import can
        while True:
            m = self.bus.recv(timeout=0)
            if m is None:
                break
            if m.arbitration_id == VCM and not m.is_error_frame and len(m.data) >= 3:
                self.told = torque_of(m.data)
        for a, d in tick(n, self.rpm, self.told):
            try:
                self.bus.send(can.Message(arbitration_id=a, data=d, is_extended_id=False), timeout=0.01)
            except Exception as e:      # noqa: BLE001  counted: a lost frame makes the run VOID
                self.fail += 1
                self.first_errors = (self.first_errors + ["%s: %s" % (type(e).__name__, e)])[:5]
                continue
            if a == VCM:
                self.told = torque_of(d)
                self.vcm.append(round(time.time(), 4))

    def run(self):
        t0, n = time.perf_counter(), 0
        while not self.stop_flag.is_set():
            self.once(n)
            n += 1
            time.sleep(max(0.0, t0 + n * 0.01 - time.perf_counter()))

    def close(self):
        self.stop_flag.set()
        self.join(timeout=5.0)
        return {"fail": self.fail, "first_errors": self.first_errors, "vcm": self.vcm}


class Looker(threading.Thread):
    """The status page, read all the time: [the read's start, its end, the page's engine_monitor]."""

    def __init__(self, read, gap_s=0.1):
        super().__init__(daemon=True)
        self.read, self.gap_s, self.looks, self.unread = read, gap_s, [], 0
        self.stop_flag = threading.Event()

    def once(self):
        t0 = time.time()
        p = self.read()
        if p is None:
            self.unread += 1
        else:
            self.looks.append([round(t0, 4), round(time.time(), 4), p.get("engine_monitor")])

    def run(self):
        while not self.stop_flag.is_set():
            self.once()
            time.sleep(self.gap_s)

    def until(self, want, limit_s):
        """A look that want() accepts, within limit_s: True or False."""
        end, seen = time.time() + limit_s, len(self.looks)
        while time.time() < end:
            new, seen = self.looks[seen:], len(self.looks)
            if any(p and want(p) for _a, _b, p in new):
                return True
            time.sleep(0.05)
        return False


# ------------------------------------------------------------------ the judge

def framed(frames, looks):
    """([EC.Frame], [the frames' times with no look near enough]). frames: [(t, id, dlc, ext, rtr, hex)]. `was` is the last page
    whose read ended before the frame, `now` the first one whose read began after it."""
    out, bare = [], []
    lo = hi = 0
    last = "boot"
    for t, a, dlc, ext, rtr, h in sorted(frames):
        while lo < len(looks) and looks[lo][1] < t - MARGIN_S:
            last = looks[lo][2].get("off_reason") or last
            lo += 1
        while hi < len(looks) and looks[hi][0] <= t + MARGIN_S:
            hi += 1
        if not lo or hi >= len(looks) or looks[hi][0] - looks[lo - 1][1] > LOOK_S:
            if a in OWN:
                bare.append(round(t, 3))
            continue
        was, now = looks[lo - 1][2], looks[hi][2]
        why = next((p["off_reason"] for _a, _b, p in looks[lo:hi + 1] if p.get("off_reason")), "-")
        out.append(EC.Frame(int(t * 1e6), a, dlc, ext, rtr, h, 0, last, why, was, now))
    return out, bare


def between(sig, f):
    """0x7FB's signals that are not between the pages before and after the frame, to their steps: [text]. The pages in the
    frame's own time are not kept. The torque is not judged while the speed or the run changes."""
    bad = []
    moving = f.was["engine_rpm"] != f.now["engine_rpm"] or f.was["run"] != f.now["run"]      # the torque can overshoot there
    for name, key, below, above in (("em_engine_rpm", "engine_rpm", 0, 0), ("em_torque", "torque_nm", 0.126, 0.126), ("em_cap", "cap_nm", 0.5, 0.001)):
        if name == "em_torque" and moving:
            continue
        lo, hi = sorted((f.was[key], f.now[key]))
        if not lo - below <= sig[name] <= hi + above:
            bad.append("%s %s, the page %s then %s" % (name, sig[name], f.was[key], f.now[key]))
    if not f.was["running_ms"] / 1000.0 - 1.0 < sig["em_running"] <= max(f.was["running_ms"], f.now["running_ms"]) / 1000.0 + 0.001 and \
            not 0 <= f.now["running_ms"] / 1000.0 - sig["em_running"] < 1.0:
        bad.append("em_running %s, the page %s then %s ms" % (sig["em_running"], f.was["running_ms"], f.now["running_ms"]))
    if sig["em_cap_zero_rpm"] not in (f.was["cap_zero_rpm"], f.now["cap_zero_rpm"]):
        bad.append("em_cap_zero_rpm %s, the page %s" % (sig["em_cap_zero_rpm"], f.now["cap_zero_rpm"]))
    return bad


def judge(rec, frames, tools=None):
    """[(what, True, False or None for VOID, detail)]. frames: [(t, id, dlc, ext, rtr, hex)] of the witness."""
    decode, mode_of, _choices, table = tools or EC.decoders()
    looks = [x for x in rec["looks"] if x[2]]
    res = []
    if len(looks) < len(rec["looks"]) or not looks:
        return [("module", False, "%d of %d pages have no engine_monitor" % (len(rec["looks"]) - len(looks), len(rec["looks"])))]
    fr, bare = framed(frames, looks)
    own = [f for f in fr if f.id in OWN]
    status = [f for f in own if f.id == 0x7FA]
    none = None if bare else False      # frames that could not be judged for want of pages are no fault of the board
    res += [(r[1][5:], r[2], r[3]) for r in EC.judge_frames("bench", status, decode, table)[0]] or [("same", none, "no 0x7FA to judge")]
    bad, zeros, form = [], set(), []
    for f, sig in zip(own, decode([(f.t / 1e6, f.id, f.data) for f in own]) if status else []):
        if f.id != 0x7FB:
            continue
        if f.dlc != 8 or f.ext or f.rtr:
            form.append("%.3f s dlc %d ext %d" % (f.t / 1e6, f.dlc, f.ext))
        elif not sig:
            if f.t > status[0].t:       # before the first 0x7FA the decoder has no schema version
                bad.append("%.3f s %s: not decodable" % (f.t / 1e6, f.data))
        else:
            zeros.add(int(sig["em_cap_zero_rpm"]))
            bad += ["%.3f s: %s" % (f.t / 1e6, x) for x in between(sig, f)]
    values = sum(f.id == 0x7FB for f in own)
    res += [("values", not bad if values else none, "%d frames 0x7FB; not as the page: %d %s" % (values, len(bad), "; ".join(bad[:3]))),
            ("values_frame", not form, "another form: %d %s" % (len(form), "; ".join(form[:3])))]
    paged = {p["cap_zero_rpm"] for _a, _b, p in looks}
    res.append(("zero", none if not zeros and paged == {rec["zero"]} else zeros == paged == {rec["zero"]}, "on 0x7FB %s, on the page %s (want %d)" % (sorted(zeros), sorted(paged), rec["zero"])))
    if bare:
        res.append(("looks", None, "%d frames with no page near enough, the first at %s" % (len(bare), bare[0])))
    diag = [EC.Frame(int(t * 1e6), a, dlc, ext, rtr, h, 0, "", "", {}, {}) for t, a, dlc, ext, rtr, h in sorted(frames) if a in EC.SEVEN]
    for what, t0, t1 in rec["sections"]:
        marks = [(int(t0 * 1e6), what), (int(t1 * 1e6), "end")]
        res += [(r[1] + "_rotation" * (not r[1].endswith("_mode")), r[2], r[3]) for r in EC.judge_rotation(diag, marks, mode_of)]
        sent = sum(t0 <= t < t1 for t in rec["sender"]["vcm"])
        got = sum(1 for f in frames if f[1] == VCM and t0 <= f[0] < t1) - sent
        if what in SILENT:
            res.append((what + "_silent", got <= 2, "%d 0x051 more than the %d sent (want none; 2 for the ends)" % (got, sent)))
        if what in RUNS and not any(p["run"] for a, b, p in looks if t0 <= a and b < t1):
            res.append((what + "_run", None, "no run came"))
        elif what == "until_passed_alone":
            res.append((what + "_answers", got > sent / 2, "%d answers to %d VCM frames (want more than half)" % (got, sent)))
    missing = [s[0] for s in SECTIONS if s[0] not in [x[0] for x in rec["sections"]]]
    if missing:
        res.append(("sections", None, "not run: %s" % ", ".join(missing)))
    trips = {str(sig["em_trip"]) for sig in decode([(f.t / 1e6, f.id, f.data) for f in status]) if sig} if status else set()
    if not any(p["trip"] == TRIP for _a, _b, p in looks):
        res.append(("trip", None, "no %s trip came" % TRIP))
    else:
        res.append(("trip", TRIP in trips or none, "0x7FA said %s (want %s too)" % (sorted(trips), TRIP)))
    if rec["sender"]["fail"]:
        res.append(("sender", None, "%d frames not sent: %s" % (rec["sender"]["fail"], rec["sender"]["first_errors"][:1])))
    if rec.get("witness_void"):
        res.append(("witness", None, rec["witness_void"]))
    return res


def verdict(res):
    return "FAIL" if any(r[1] is False for r in res) else "VOID" if not res or any(r[1] is None for r in res) else "PASS"


def finish(rec, frames, tools=None):
    res = judge(rec, [tuple(f) for f in frames], tools)
    rec["results"] = [list(r) for r in res]
    rec["verdict"] = verdict(res)
    for what, ok, detail in res:
        print("RESULT %s %s %s" % (what, "PASS" if ok else "VOID" if ok is None else "NOT-AS-SPECIFIED", detail[:500]))
    print("engmon_diag_bench: %s" % rec["verdict"])
    return {"PASS": 0, "FAIL": 1}.get(rec["verdict"], 2)


# ------------------------------------------------------------------ a run

def witness():
    import kvaser_bus as KB
    import skip_method_bench as SM
    import witness_clock as WC
    keep = {VCM} | set(EC.SEVEN)

    class Witness(SM.Witness):
        def take(self, m):
            rx = WC.receipt(m)
            with self.lock:
                if m.is_error_frame:
                    if KB.bus_error(self.bus, m):
                        self.errors.append(WC.raw_stamp(m))
                        self.error_rx.append(rx)
                elif m.arbitration_id in keep:
                    self.frame_rx.append(rx)
                    form = "%d%d%d" % (m.dlc, m.is_extended_id, m.is_remote_frame)
                    self.frames.append((self.seq, WC.raw_stamp(m), m.arbitration_id, form + bytes(m.data).hex()))
                self.seq += 1

    return Witness(KB.kvaser_bus(channel=0, bitrate=500000))


def unpack(rows):
    """witness()'s rows as the judge takes them."""
    return [(t, a, int(h[0]), h[1] == "1", h[2] == "1", h[3:]) for _seq, t, a, h in rows]


def sections(post, snd, look, rec):
    """Drive SECTIONS and the trip, and put each one's times in rec["sections"]."""
    for what, path, seconds in SECTIONS:
        snd.rpm = SPEEDS[0][1]
        if path:
            post(path)
        time.sleep(0.2)             # a page that the board had queued before the request
        t0 = time.time()
        for k, (at, rpm) in enumerate(SPEEDS if seconds == ARMED_S else SPEEDS[:1]):
            snd.rpm = rpm
            end = SPEEDS[k + 1][0] if seconds == ARMED_S and k + 1 < len(SPEEDS) else seconds
            time.sleep(max(0.0, t0 + end - time.time()))
        rec["sections"].append([what, round(t0, 4), round(time.time(), 4)])
    snd.rpm = SPEEDS[0][1]
    post(ARM % "until_passed")
    if look.until(lambda p: p["run"], 6.0):
        snd.rpm = 3050
        look.until(lambda p: p["trip"] == TRIP, 3.0)
        time.sleep(3.0)             # the trip on two rounds of the pages
    post(DISARM)
    time.sleep(2.0)


def run(a):
    import gi_wifi as GW
    import image_elf_sha as IE
    import kvaser_bus as KB
    import lowid_flood_skip_bench as LF
    import proc_witness as PW
    import witness_clock as WC
    import x2_jam_cases as XJ
    GW.core_pin().use_bench()
    try:
        GW.select(GW.from_env())
    except GW.Refused as e:
        print("REFUSED: the page is read over the hotspot through gi_wifi: %s (nothing run)" % e)
        return 2
    want = IE.read_desc(open(a.image, "rb").read())["elf_sha256"]
    p = LF.page() or {}
    if p.get("elf_sha256") != want or p.get("mode") != 0 or (p.get("engine_monitor") or {}).get("mode") != "off":
        print("REFUSED: the WiCAN must run %s in mode 0 with the module off; it reads %s, mode %s, module %s (nothing run)" % (
            want[:8], str(p.get("elf_sha256"))[:8], p.get("mode"), (p.get("engine_monitor") or {}).get("mode")))
        return 2
    os.makedirs(a.out, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%S")
    path = os.path.join(a.out, "engmon_diag_%s.json" % stamp)
    rec = {"when": stamp, "tool": "engmon_diag_bench.py", "elf_sha256": want, "zero": a.zero, "sections": []}
    wit = witness()
    wit.start()
    bus = snd = None
    look = Looker(LF.page)
    try:
        bus = KB.pcan_bus(bitrate=500000)
        snd = Sender(bus)
        snd.start()
        look.start()
        time.sleep(1.0)
        sections(LF.dev_post, snd, look, rec)
    finally:
        for req in (DISARM, INHIBIT % 0):
            try:
                LF.dev_post(req)
            except Exception as e:      # noqa: BLE001  recorded; the page read after it says the state
                rec.setdefault("off_failed", []).append("%s: %s" % (req, e))
        look.stop_flag.set()
        look.join(timeout=10.0)
        rec["looks"], rec["unread"] = look.looks, look.unread
        rec["sender"] = snd.close() if snd else {"fail": 0, "first_errors": [], "vcm": []}
        if bus is not None:
            bus.shutdown()
        time.sleep(0.5)
        why = PW.void_reason(wit)
        wit.stop_flag.set()
        wit.join(timeout=10.0)
        why = why or PW.void_reason(wit, running=False)
        end = LF.page() or {}
        rec["after"] = {"mode": end.get("mode"), "module": (end.get("engine_monitor") or {}).get("mode")}
        rows, errs, clock = wit.clocked(0, 0)
        wit.bus.shutdown()
        if not WC.judgeable(clock):
            why = why or WC.clock_void_reason(clock)
        rec.update(witness_void=why, witness_clock=clock, bus_errors=len(errs), witness_file="engmon_diag_%s_witness.json.gz" % stamp)
        frames = unpack(rows)
        XJ.save_witness(os.path.join(a.out, rec["witness_file"]), frames, errs, clock)
        try:
            code = finish(rec, frames)
        finally:
            with open(path, "x", encoding="ascii", errors="replace") as fh:
                json.dump(rec, fh, indent=1)
            print("bus errors %d (recorded); the board at the end: %s" % (len(errs), rec["after"]))
            print("wrote", path)
    return code


def judge_saved(path):
    import gzip
    with open(path, encoding="ascii") as fh:
        rec = json.load(fh)
    with gzip.open(os.path.join(os.path.dirname(os.path.abspath(path)), rec["witness_file"]), "rt", encoding="ascii") as fh:
        return finish(rec, json.load(fh)["frames"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--image", help="the .bin that was flashed")
    ap.add_argument("--zero", type=int, choices=(2100, 2300), help="the cap's zero point of that image, rpm (M6.3)")
    ap.add_argument("--judge", metavar="RECORD")
    a = ap.parse_args(argv)
    if a.judge:
        return judge_saved(a.judge)
    if not (a.out and a.image and a.zero):
        print("REFUSED: --out (or GI_RUNS_DIR), --image and --zero are needed")
        return 2
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
