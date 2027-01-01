#!/usr/bin/env python3
"""Spec 12.4 "A disarm waits for the frame on the wire" (8.1 rows 5 and 6) with a DIAG PAGE THAT WAITS IN THE CONTROLLER when the stop
begins, and a bus that becomes free within the next millisecond (the gen-inhibit reviewer, 2026-12-31). The page can then start in the
stop's own wait, and a stop that does not see it cuts it: an error frame. Gen-inhibit tester, 2026-12-31.

THE STIMULUS (the PCAN sends, the Kvaser is the witness) is abort_arb_bench's "wins" with every other frame of the slice in the held batch. An
event is 20 ms: a VCM 0x051, 10 ms full of frames that beat a page, the next VCM 0x051, one filler, and then a FREE BUS. A page of the board that
waits can start there, just after that filler. One waits nearly always: the board takes it back for each answer and offers it again.
The request goes out PHASE_S into an event, over a connection that is open already. So the stop comes where the bus becomes free within the next
millisecond more often than by chance. The moment is measured on man of a309c337: 300 disarms with the request at any moment from 0 to 10 ms gave
5 errors, all of them for a request between 3.4 and 4.6 ms, in about 70 disarms there. At that moment: 18 errors in 300 disarms.

JUDGED:
  - 0 bus-error frames at any disarm: a frame of the board that is cut always gives one. FAIL on the first. 0 elsewhere too
  - an arm counts if the stop fell between the two VCM frames of its event: the first has an answer, the second and the next WANT_AFTER have none
  - VOID with fewer than --want arms that count; if a page waited at fewer than WAITED of the answers, by the board's own page just before the
    request (the pages that it took back for an answer, over its answers); if frames of the stimulus were not sent; or if the witness is not on its
    hardware clock
RECORDED: how often a page went out before the answer at that place (4 % of the events on a309c337); per arm the request's moment in the event, and the stop, between the last answer and the next VCM frame. Both by the bus itself: each
event's fillers carry its number. The witness's clock against the PC's is off by up to 25 ms in a run of 17 minutes, so no frame is held against
the PC's time beyond its own event.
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

PHASE_S, JITTER_S = 0.0040, 0.0006      # the request's moment in its event
WANT_AFTER, WAITED = 3, 0.25
LIVE_TIMEOUT_S, HOLD_S, SETTLE_S = 15.0, (0.4, 1.0), 0.4
NEAR_S = 0.0045                 # the board's answer is nearer than this to its VCM frame
EVENT_S = 2 * AB.CYCLE_S


class Sender(threading.Thread):
    """The "wins" events, one every EVENT_S. `log` has the time that each was queued at, by its number."""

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
        self.stop_flag, self.due = threading.Event(), clock()
        self.sent = self.fail = self.event = 0
        self.first_errors, self.late_s, self.log = [], 0.0, {}

    def put(self, a, d):
        import can
        m = can.Message(arbitration_id=a, data=d, is_extended_id=False)
        for _try in range(200):                 # the adapter's queue can be full: wait for room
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

    def next_event(self, lead):
        """(number, time by the clock) of the first event that starts `lead` or more ahead."""
        n, t = self.event, self.due
        while t < self.clock() + lead:
            n, t = n + 1, t + EVENT_S
        return n, t

    def step(self, due):
        """One event. The time of the next."""
        self.log[self.event] = time.time()
        for a, d, idx, role in self.events[self.event % len(self.events)]:
            self.put(a, AB.filler(self.event, idx, role) if d is None else d)
        self.event += 1
        return due + EVENT_S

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
                    due = self.due = self.clock()
            due = self.due = self.step(due)

    def close(self):
        self.stop_flag.set()
        self.join(timeout=5.0)
        return {"sent": self.sent, "fail": self.fail, "first_errors": self.first_errors, "longest_late_ms": round(self.late_s * 1e3, 2),
                "events": self.event, "alive_after_stop": self.is_alive()}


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


def events_seen(frames):
    """{an event's number, 16 bits: [(its first VCM frame's time, its second's, whether a page came straight after the filler behind that)]}
    `frames` is in the order of its times. Each event looks back only as far as its own first VCM frame."""
    out, at = {}, [k for k, f in enumerate(frames) if f[1] == AB.VCM]
    for k, f in enumerate(frames):
        r = AB.role_of(f)
        if not r or r[0] != "tail" or not k:
            continue
        m = bisect.bisect_left(at, k)           # the VCM frames before the tail: the event's second, and the one a cycle before it
        if m < 2 or f[0] - frames[at[m - 1]][0] > 0.004:
            continue
        second = frames[at[m - 1]][0]
        first = prev = None
        for x in range(m - 2, -1, -1):
            t = frames[at[x]][0]
            if first is None:
                first = t if second - t > 0.0055 else None
            elif first - t >= NEAR_S:
                break
            elif t < first:         # the VCM's own first frame, not the board's answer to it: go back over a pair
                prev = t
                break
        page = k + 1 < len(frames) and frames[k + 1][1] in AB.PAGES
        if first is not None:
            out.setdefault(r[1], []).append((prev if prev is not None else first, second, page))
    return out


def analyse(frames, errs, arms):
    """Per arm what the wire says of its event, and the share of the events in which a page waited."""
    frames = sorted(frames, key=lambda f: f[0])         # the witness's order is that of its reads
    seen, rows, on, waited = events_seen(frames), [], 0, 0
    for n, c in enumerate(arms):
        nxt = arms[n + 1]["armed_at"] if n + 1 < len(arms) else c["posted"] + 5.0
        r = {"k": c["k"], "live": bool(c.get("live")), "counts": False,
             "errors": [round(e, 6) for e in errs if c["posted"] - 0.1 <= e < min(nxt, c["posted"] + 1.5)]}
        ev = next((x for x in seen.get((c.get("event") or 0) & 0xFFFF, ()) if abs(x[0] - c["posted"]) < 0.2), None) if c.get("event") is not None else None
        if ev:
            r["phase_ms"] = round((c["posted"] - c["event_at"]) * 1e3, 2)
            p = pairs(frames, ev[0] - 0.105, ev[0] + 0.205)
            last = max((i for i, (_v, a) in enumerate(p) if a), default=None)
            if last is not None and last + WANT_AFTER < len(p):
                r["stop_ms"] = [round((x - ev[0]) * 1e3 - r["phase_ms"], 2) for x in (p[last][1], p[last + 1][0])]
                r["counts"] = r["live"] and abs(p[last][0] - ev[0]) < 1e-9
            for m in range(1, 5):               # the four events before it: the inhibit is on, and a page waited or not
                for x in seen.get((c["event"] - m) & 0xFFFF, ()):
                    if abs(x[0] - ev[0]) < 0.12 and r["live"]:
                        on, waited = on + 1, waited + bool(x[2])
        rows.append(r)
    near = {e for r in rows for e in r["errors"]}
    took, gave = (sum(c.get(k) or 0 for c in arms if c.get("live")) for k in ("taken_back", "answers"))
    return {"taken_back": took, "answers": gave, "arms": rows, "elsewhere": [round(e, 6) for e in errs if round(e, 6) not in near], "events_on": on, "events_waited": waited}


def judge(an, want, sender=None, void=None):
    """(verdict, [why]). A FAIL outranks a VOID."""
    rows = an["arms"]
    hit, n = [r["k"] for r in rows if r["errors"]], sum(r["counts"] for r in rows)
    fails, voids = [], []
    share = an["taken_back"] / an["answers"] if an["answers"] else 0.0
    if hit:
        fails.append("%d of %d disarms with an error frame: arms %s" % (len(hit), len(rows), hit[:20]))
    if an["elsewhere"]:
        fails.append("%d error frames away from a disarm" % len(an["elsewhere"]))
    if void:
        voids.append("the witness: %s" % void)
    if n < want:
        voids.append("the stop fell between the two VCM frames of its event in %d arms, %d are needed" % (n, want))
    if share < WAITED:
        voids.append("a page waited at %.0f %% of the answers, %.0f %% are needed" % (100 * share, 100 * WAITED))
    if (sender or {}).get("fail"):
        voids.append("%d frames of the stimulus were not sent" % sender["fail"])
    return ("FAIL", fails + voids) if fails else ("VOID", voids) if voids else (
        "PASS", ["%d disarms, %d of them with the stop between the two VCM frames of its event, a page waited at %.0f %% of the answers, 0 error frames" % (
            len(rows), n, 100 * share)])


def finish(rec, frames, errs):
    an = analyse([tuple(f) for f in frames], errs, rec["arms"])
    v, why = judge(an, rec["want"], rec.get("sender"), rec.get("witness_void"))
    rec.update(analysis=an, verdict=v, why=why)
    for r in an["arms"]:
        if r["errors"]:
            print("  arm %d: %d error frame(s); the request %s ms into the event, the stop between %s ms after it" % (r["k"], len(r["errors"]), r.get("phase_ms"), r.get("stop_ms")))
    stops = sorted(sum(r["stop_ms"]) / 2 for r in an["arms"] if r.get("stop_ms"))
    if stops:
        print("  the stop, ms after the request: 5 %% %.1f, 50 %% %.1f, 95 %% %.1f; %d of %d arms count; a page was taken back for %d of %d answers, and went out before the answer in %d of %d events" % (
            stops[int(0.05 * (len(stops) - 1))], stops[len(stops) // 2], stops[int(0.95 * (len(stops) - 1))], sum(r["counts"] for r in an["arms"]), len(an["arms"]),
            an["taken_back"], an["answers"], an["events_waited"], an["events_on"]))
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
    rec = {"when": stamp, "tool": "disarm_page_bench.py", "args": vars(a), "want": a.want, "elf_sha256": page.get("elf_sha256"), "arms": []}
    wit = AB.witness()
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
            q = LF.page() or {}
            c["taken_back"], c["answers"] = AB.class_sum(q, "aborted"), q.get("tx_ok")
            try:
                req = Request("/gen_inhibit_set?mode=0", LF.HOST)
            except OSError as e:
                c["reply"], c["posted"] = "no connection: %s" % e, time.time()
                LF.dev_post("/gen_inhibit_set?mode=0")
                rec["arms"].append(dict(c, live=False, after={}))
                continue
            time.sleep(0.05)
            c["event"], at = snd.next_event(0.002)
            at += a.phase / 1e3 + rnd.uniform(-JITTER_S, JITTER_S)
            time.sleep(max(0.0, at - snd.clock()))
            c["posted"] = time.time()
            try:
                req.send()
                c["reply"] = req.reply()
            except Exception as e:              # noqa: BLE001  recorded; the page read below says the mode
                c["reply"] = "%s: %s" % (type(e).__name__, e)
            c["replied"] = time.time()
            c["event_at"] = snd.log.get(c["event"], c["posted"])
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
    ap.add_argument("--phase", type=float, default=PHASE_S * 1e3, help="the request's moment in its event, ms")
    a = ap.parse_args(argv)
    if a.judge:
        return judge_saved(a.judge)
    if not a.out:
        ap.error("--out, or GI_RUNS_DIR")
    return run(a)


if __name__ == "__main__":
    sys.exit(main())
