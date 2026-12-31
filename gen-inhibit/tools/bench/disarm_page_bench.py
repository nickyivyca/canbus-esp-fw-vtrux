#!/usr/bin/env python3
"""Spec 12.4 "A disarm waits for the frame on the wire" (8.1 rows 5 and 6) with a DIAG PAGE THAT WAITS IN THE CONTROLLER when the stop
begins, and a bus that becomes free within the next millisecond (the gen-inhibit reviewer, 2026-12-31). The page can then start in the
stop's own wait, and a stop that does not see it cuts it: an error frame. Gen-inhibit tester, 2026-12-31.

THE STIMULUS (the PCAN sends, the Kvaser is the witness). Until the disarm it is abort_arb_bench's "wins" with every other frame of the
slice in the held batch: each answer pushes a waiting page back, so a page waits nearly all the time. The stop comes 7 to 15 ms after the
request (measured, below). So from BURST_AT_S against the request on, for BURST_S, the bus becomes free for a page every BURST_CYCLE_S,
by priority and not by a pause, which no PC could time:
    VCM 0x051, one filler 0x7EF, one filler 0x7FE, then fillers 0x7EF to the end of the cycle
The pages (0x7F1 to 0x7F9) lose to 0x7EF and win against 0x7FE. So a page that waits starts just after the first filler, and at no other time.
The board is just then taking it back for its answer, so the page goes out and is put back: it waits again until the next cycle. A second 0x7FE
would let it out once more, and then no page waits.
Not every page is put back (measured on the WiCAN OBD, 2026-12-31: 113, 40, 10 pages in the first three cycles of 150 bursts). So the first
HOLD_CYCLES cycles give no chance, and the first chance falls where the stop is likely.
THE REQUEST goes over a connection that is already open, so that the stop comes at nearly the same time in each arm: over a new connection
it lay between 7 and 40 ms after the request, over an open one between 7 and 15 ms, median 11.4 ms (40 disarms). The page's first chance is
at about 12.5 ms, because a frame that starts 0.76 to 1 ms after the stop begins is the one that is cut. The record has each arm's stop, between the last answer and the next VCM frame ("stop_ms").

JUDGED:
  - 0 bus-error frames at any disarm: a frame of the board that is cut always gives one. FAIL on the first. 0 elsewhere too
  - an arm counts only if the stop fell into the burst: an answer in it before the stop, and WANT_AFTER VCM frames in it with none after
  - VOID with fewer than --want arms that count, or no page in the bursts, or a witness that is not on its hardware clock
RECORDED: per arm the pages that went out in the burst (the chances), the errors and their time after the last VCM frame's end.
The can-fail is an image without the fix: man of a309c337.

    python3.13 -B disarm_page_bench.py --out <folder> [--arms 300] [--want 200]
    python3.13 -B disarm_page_bench.py --judge <record.json>
GI_RUNS_DIR is the default --out. Writes disarm_page_<stamp>.json and its witness file. Exit 0 PASS, 1 FAIL, 2 VOID or refused.
Tested by test_disarm_page_bench.py (no bench).
"""
import argparse
import bisect
import gzip
import json
import os
import random
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import abort_arb_bench as AB  # noqa: E402

LOW = 0x7FE                     # a filler that every page beats
BURST_AT_S, BURST_S, BURST_CYCLE_S = -0.012, 0.088, 0.004     # the burst's start against the request, its length, its cycle
HOLD_CYCLES = 6                 # a page gets its first chance in the burst's cycle of this number (0: the first)
WANT_AFTER = 2
LIVE_TIMEOUT_S, HOLD_S, SETTLE_S = 15.0, (0.4, 1.0), 0.4
NEAR_S = 0.0025                 # the board's answer is nearer than this to its VCM frame, and the burst's VCM frames are not


def burst(vcm, first, hold=None):
    """The burst's frames [(id, data)], its VCM frames from the slice's index `first` on, and how many there are. In its first
    `hold` cycles a page has no chance: a 0x7EF is in the 0x7FE's place."""
    hold = HOLD_CYCLES if hold is None else hold
    out, n = [], int(round(BURST_S / BURST_CYCLE_S))
    if n % 2:
        raise ValueError("a burst of %d VCM frames: it must be even, because an event starts at an even one" % n)
    for k in range(n):
        d = vcm[(first + k) % len(vcm)]
        fill = [(AB.FILLER, AB.filler(k, 0, AB.ROLE_TAIL)), (LOW if k >= hold else AB.FILLER, AB.filler(k, 1, 0))]
        used = AB.air_us(AB.VCM, d) + sum(AB.air_us(a, x) for a, x in fill) + AB.air_us(AB.VCM, d) + AB.air_us(0x7F1, bytes(8))
        one = AB.air_us(AB.FILLER, AB.filler(k, 2, AB.ROLE_FILL))
        more = max(0, int(round((BURST_CYCLE_S * 1e6 - used) / one)))
        out += [(AB.VCM, d)] + fill + [(AB.FILLER, AB.filler(k, 2 + i, AB.ROLE_FILL)) for i in range(more)]
    return out, n


class Sender(threading.Thread):
    """The "wins" events every 20 ms, and a burst on request. The VCM's counter runs on over both."""

    def __init__(self, bus, stim, clock=time.perf_counter, sleep=time.sleep):
        super().__init__(daemon=True)
        self.bus, self.clock, self.sleep = bus, clock, sleep
        self.vcm, _others, self.span = AB.on_grid(stim)
        was, AB.QUIET_S = AB.QUIET_S, AB.CYCLE_S + 1e-6     # every other frame of the slice in the held batch
        try:
            sched, _span = AB.batches(stim, "wins")
        finally:
            AB.QUIET_S = was
        self.events = [b for _t, b in sched]
        if len(self.events) * 2 != len(self.vcm):
            raise ValueError("%d events for %d VCM frames: every frame of the slice must be in a held batch" % (len(self.events), len(self.vcm)))
        self.stop_flag, self.want, self.due = threading.Event(), None, clock()
        self.i = self.sent = self.fail = self.event = 0
        self.first_errors, self.late_s, self.bursts = [], 0.0, []

    def put(self, a, d):
        import can
        m = can.Message(arbitration_id=a, data=d, is_extended_id=False)
        for _try in range(200):                 # the adapter's queue can be full in a burst: wait for room
            try:
                self.bus.send(m, timeout=0.01)
                self.sent += 1
                return
            except can.CanOperationError as e:
                err = e
                self.sleep(0.0005)
        self.fail += 1
        if len(self.first_errors) < 10:
            self.first_errors.append("%s: %s" % (type(err).__name__, err))

    def burst_next(self, lead):
        """Asks for a burst in place of the first event that is `lead` or more ahead, and gives that event's time by the clock."""
        t = self.due
        while t < self.clock() + lead:
            t += 2 * AB.CYCLE_S
        self.want = t - AB.CYCLE_S / 2
        return t

    def step(self, due):
        """One event, or the burst that is asked for. The time of the next."""
        if self.want is not None and due >= self.want:
            self.want = None
            frames, n = burst(self.vcm, self.i)
            self.bursts.append([time.time(), n])
            for a, d in frames:
                self.put(a, d)
            self.i = (self.i + n) % len(self.vcm)
            return due + n * BURST_CYCLE_S
        for a, d, idx, role in self.events[self.i // 2]:
            self.put(a, AB.filler(self.event, idx, role) if d is None else d)
        self.event += 1
        self.i = (self.i + 2) % len(self.vcm)
        return due + 2 * AB.CYCLE_S

    def run(self):
        due = self.due = self.clock()
        while not self.stop_flag.is_set():
            wait = due - self.clock()
            if wait > 0:
                self.sleep(max(0.0, wait - 0.001))
                while self.clock() < due:
                    pass
            else:
                self.late_s = max(self.late_s, -wait)
                if wait < -0.05:                # after a stall do not send the past at once
                    due = self.clock()
            due = self.due = self.step(due)

    def close(self):
        self.stop_flag.set()
        self.join(timeout=5.0)
        return {"sent": self.sent, "fail": self.fail, "first_errors": self.first_errors, "longest_late_ms": round(self.late_s * 1e3, 2),
                "bursts": len(self.bursts), "alive_after_stop": self.is_alive()}


# ------------------------------------------------------------------ the analysis (no bench)

def part(frames, t0, t1):
    """The frames with t0 <= time < t1. They are in the order of their times."""
    return frames[bisect.bisect_left(frames, t0, key=lambda f: f[0]):bisect.bisect_left(frames, t1, key=lambda f: f[0])]


class Request(object):
    """A POST over a connection that is open before: send() puts it on the wire at once, reply() reads the status."""

    def __init__(self, path, host, port=80, timeout=5.0):
        import socket
        self.s = socket.create_connection((host, port), timeout=timeout)
        self.s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.text = ("POST %s HTTP/1.1\r\nHost: %s\r\nContent-Length: 0\r\nConnection: close\r\n\r\n" % (path, host)).encode("ascii")

    def send(self):
        self.s.sendall(self.text)

    def reply(self):
        """The status, such as 200, or None."""
        got = b""
        try:
            while b"\r\n" not in got:
                x = self.s.recv(4096)
                if not x:
                    break
                got += x
        finally:
            self.s.close()
        w = got.split(b" ", 2)
        return int(w[1]) if len(w) > 1 and w[1].isdigit() else None


def pairs(frames, t0, t1):
    """[(a VCM frame's time, its answer's or None)] in [t0, t1). The answer has the next counter and comes within NEAR_S."""
    s, out, i = [f for f in part(frames, t0, t1) if f[1] == AB.VCM], [], 0
    while i < len(s):
        nxt = s[i + 1] if i + 1 < len(s) else None
        if nxt and nxt[0] - s[i][0] < NEAR_S and (int(nxt[2][-1], 16) - int(s[i][2][-1], 16)) & 15 == 1:
            out.append((s[i][0], nxt[0]))
            i += 2
        else:
            out.append((s[i][0], None))
            i += 1
    return out


def bursts_seen(frames, hold=0):
    """[(start, end)] of each burst on the wire: from `hold` cycles before its first LOW filler to its last."""
    out = []
    for t, a, _h in frames:
        if a == LOW:
            if out and t - out[-1][1] < 4 * BURST_CYCLE_S:
                out[-1][1] = t
            else:
                out.append([t, t])
    return [(a - 0.002 - hold * BURST_CYCLE_S, b + 0.002) for a, b in out]


def analyse(frames, errs, arms, hold=0):
    """Per arm (its times by the PC's clock) what the wire says of its burst."""
    frames = sorted(frames, key=lambda f: f[0])         # the witness's order is that of its reads
    seen, rows = bursts_seen(frames, hold), []
    for n, c in enumerate(arms):
        nxt = arms[n + 1]["armed_at"] if n + 1 < len(arms) else c["posted"] + 5.0
        w = next(((a, b) for a, b in seen if c["posted"] - 0.05 <= a < c["posted"] + 0.5), None)
        r = {"k": c["k"], "live": bool(c.get("live")), "burst": w is not None, "counts": False, "pages": 0,
             "errors": [round(e, 6) for e in errs if c["posted"] - 0.1 <= e < min(nxt, c["posted"] + 1.5)], "after_vcm_ms": []}
        if w:
            p = pairs(frames, *w)
            r["answered"], r["not_answered"] = sum(1 for _v, a in p if a), 0
            last = max((i for i, (_v, a) in enumerate(p) if a), default=None)
            if last is not None:
                r["not_answered"] = len(p) - 1 - last
                if r["not_answered"]:
                    r["stop_ms"] = [round((x - c["posted"]) * 1e3, 1) for x in (p[last][1], p[last + 1][0])]
                r["counts"] = r["live"] and r["not_answered"] >= WANT_AFTER
            r["pages"] = sum(1 for _t, a, _h in part(frames, *w) if a in AB.PAGES)
        for e in r["errors"]:
            v = [t for t, a, _h in part(frames, e - 1.0, e + 1e-9) if a == AB.VCM]
            r["after_vcm_ms"].append(round((e - v[-1]) * 1e3, 3) if v else None)
        rows.append(r)
    near = {e for r in rows for e in r["errors"]}
    return {"arms": rows, "elsewhere": [round(e, 6) for e in errs if round(e, 6) not in near]}


def judge(an, want, sender=None, void=None):
    """(verdict, [why]). A FAIL outranks a VOID."""
    rows = an["arms"]
    hit, n = [r["k"] for r in rows if r["errors"]], sum(r["counts"] for r in rows)
    pages, fails, voids = sum(r["pages"] for r in rows), [], []
    if hit:
        fails.append("%d of %d disarms with an error frame: arms %s" % (len(hit), len(rows), hit[:20]))
    if an["elsewhere"]:
        fails.append("%d error frames away from a disarm" % len(an["elsewhere"]))
    if void:
        voids.append("the witness: %s" % void)
    if n < want:
        voids.append("the stop fell into the burst in %d arms, %d are needed" % (n, want))
    if not pages:
        voids.append("no page went out in any burst: no page waited")
    if (sender or {}).get("fail"):
        voids.append("%d frames of the stimulus were not sent" % sender["fail"])
    return ("FAIL", fails + voids) if fails else ("VOID", voids) if voids else (
        "PASS", ["%d disarms, %d with the stop in the burst, %d pages went out in the bursts, 0 error frames" % (len(rows), n, pages)])


def finish(rec, frames, errs):
    an = analyse([tuple(f) for f in frames], errs, rec["arms"], rec.get("hold", 0))
    v, why = judge(an, rec["want"], rec.get("sender"), rec.get("witness_void"))
    rec.update(analysis=an, verdict=v, why=why)
    for r in an["arms"]:
        if r["errors"]:
            print("  arm %d: error %s ms after the end of the last VCM frame; answered %s then %s not, pages in the burst %d" % (
                r["k"], r["after_vcm_ms"], r.get("answered"), r.get("not_answered"), r["pages"]))
    stops = sorted(sum(r["stop_ms"]) / 2 for r in an["arms"] if r.get("stop_ms"))
    if stops:
        print("  the stop, ms after the request: 5 %% %.1f, 50 %% %.1f, 95 %% %.1f; pages in the bursts %d, hold %s cycles" % (
            stops[int(0.05 * (len(stops) - 1))], stops[len(stops) // 2], stops[int(0.95 * (len(stops) - 1))], sum(r["pages"] for r in an["arms"]), rec.get("hold")))
    print("VERDICT %s: %s" % (v, "; ".join(why)))
    return {"PASS": 0, "FAIL": 1}.get(v, 2)


def judge_saved(path):
    with open(path, encoding="ascii") as fh:
        rec = json.load(fh)
    with gzip.open(os.path.join(os.path.dirname(os.path.abspath(path)), rec["witness_file"]), "rt", encoding="ascii") as fh:
        w = json.load(fh)
    return finish(rec, w["frames"], w["errs"])


# ------------------------------------------------------------------ the bench

def run(a):
    import kvaser_bus as KB
    import lowid_flood_skip_bench as LF
    import proc_witness as PW
    import x2_jam_cases as XJ
    page = LF.page()
    if not page or page.get("mode") != 0:
        print("REFUSED: the WiCAN must answer in mode 0; read mode %s (nothing sent)" % (page or {}).get("mode"))
        return 2
    rnd, stamp = random.Random(a.seed), time.strftime("%Y%m%dT%H%M%S")
    os.makedirs(a.out, exist_ok=True)
    path = os.path.join(a.out, "disarm_page_%s.json" % stamp)
    rec = {"when": stamp, "tool": "disarm_page_bench.py", "args": vars(a), "want": a.want, "hold": HOLD_CYCLES, "elf_sha256": page.get("elf_sha256"), "arms": []}
    wit = AB.witness((LOW,))
    wit.start()
    bus = snd = None
    try:
        bus = KB.pcan_bus(bitrate=500000)
        time.sleep(1.0)
        snd = Sender(bus, LF.build_stimulus())
        snd.start()
        time.sleep(2.0)
        for k in range(a.arms):
            c = {"k": k, "armed_at": time.time()}
            LF.dev_post("/gen_inhibit_set?mode=3")
            end = time.time() + LIVE_TIMEOUT_S
            while time.time() < end and not c.get("live"):
                c["live"] = bool((LF.page() or {}).get("inhibit_live"))
                if not c["live"]:
                    time.sleep(0.1)
            time.sleep(rnd.uniform(*HOLD_S))
            try:
                req = Request("/gen_inhibit_set?mode=0", LF.HOST)
            except OSError as e:
                c["reply"], c["posted"] = "no connection: %s" % e, time.time()
                LF.dev_post("/gen_inhibit_set?mode=0")
                rec["arms"].append(dict(c, live=False, after={}))
                continue
            time.sleep(0.05)
            lead = BURST_AT_S + rnd.uniform(-0.002, 0.002)      # the stop's place in the 4 ms cycle must not always be the same
            at = snd.burst_next(max(lead, 0.0) + 0.005)
            time.sleep(max(0.0, at - snd.clock() - lead))
            c["posted"] = time.time()
            try:
                req.send()
                c["reply"] = req.reply()
            except Exception as e:              # noqa: BLE001  recorded; the page read below says the mode
                c["reply"] = "%s: %s" % (type(e).__name__, e)
            c["replied"] = time.time()
            time.sleep(0.2)
            q = LF.page() or {}
            c["after"] = {x: q.get(x) for x in ("mode", "abort_latched", "abort_reason")}
            if q.get("mode") != 0:
                LF.dev_post("/gen_inhibit_set?mode=0")
            rec["arms"].append(c)
            print("arm %d: live %s, reply after %.0f ms, then mode %s" % (k, c["live"], (c["replied"] - c["posted"]) * 1e3, q.get("mode")), flush=True)
            time.sleep(SETTLE_S)
    finally:
        try:
            LF.dev_post("/gen_inhibit_set?mode=0")
        except Exception as e:                  # noqa: BLE001  recorded; the caller reads the page
            rec["mode0"] = "%s: %s" % (type(e).__name__, e)
        if snd is not None:
            rec["sender"] = snd.close()
        time.sleep(0.5)
        if bus is not None:
            bus.shutdown()
        why = PW.void_reason(wit)
        wit.stop_flag.set()
        wit.join(timeout=10.0)
        why = why or PW.void_reason(wit, running=False)
    rows, errs, clock = wit.clocked(0, 0)
    wit.bus.shutdown()
    frames = [(t, i, h) for _seq, t, i, h in rows]
    rec["witness_void"], rec["witness_clock"] = why, clock
    wpath = path[:-5] + "_witness.json.gz"
    XJ.save_witness(wpath, frames, errs, clock)
    rec["witness_file"] = os.path.basename(wpath)
    rc = finish(rec, frames, errs)
    with open(path, "x", encoding="ascii", errors="replace") as fh:
        json.dump(rec, fh, indent=1)
    print("wrote", path)
    return rc


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.environ.get("GI_RUNS_DIR"))
    ap.add_argument("--arms", type=int, default=300)
    ap.add_argument("--want", type=int, default=200)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--judge", metavar="RECORD")
    ap.add_argument("--hold", type=int, default=HOLD_CYCLES, help="the burst's first cycles that give a page no chance")
    a = ap.parse_args(argv)
    globals()["HOLD_CYCLES"] = a.hold
    if a.judge:
        return judge_saved(a.judge)
    if not a.out:
        ap.error("--out, or GI_RUNS_DIR")
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
