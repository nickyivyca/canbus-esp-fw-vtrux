#!/usr/bin/env python3
"""Test of disarm_page_bench.py, no bench: the real sender's frames on a made-up bus, with a model of a board that has the fault and of one
that has not. Gen-inhibit tester, 2026-12-31.

    python3.13 -B test_disarm_page_bench.py             the checks
    python3.13 -B test_disarm_page_bench.py --mutants   each planted fault in a copy must fail a check
"""
import bisect
import importlib.util
import os
import random
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths  # noqa: E402
import abort_arb_bench as AB  # noqa: E402

_spec = importlib.util.spec_from_file_location(       # by its path: the modules above put this folder first on sys.path
    "disarm_page_bench", os.path.join(os.environ.get("DISARM_PAGE_DIR") or HERE, "disarm_page_bench.py"))
D = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(D)
FAILS = []


def check(what, ok, detail=""):
    print("%-4s  %s%s" % ("ok" if ok else "FAIL", what, "" if ok else "  -- %s" % (str(detail)[:400],)))
    if not ok:
        FAILS.append(what)


def slice_():
    """A made-up slice: 48 VCM frames, 10 ms apart, and one other frame in each cycle."""
    out = []
    for k in range(48):
        out += [(k * 0.010, AB.VCM, bytes([8, 0, 0x80, 0xFF, 0x7F, k & 15])), (k * 0.010 + 0.004, 0x300, bytes([k] * 8))]
    return out


class Bus(object):
    """What the sender queues, each with the clock's time at that moment."""
    def __init__(self, clock, full=0):
        self.got, self.clock, self.full = [], clock, full

    def send(self, m, timeout=None):
        import can
        if self.full:
            self.full -= 1
            raise can.CanOperationError("the queue is full")
        self.got.append((self.clock(), m.arbitration_id, bytes(m.data)))


class Clock(object):
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        self.t += 1e-7
        return self.t

    def sleep(self, s):
        self.t += s


def drive(arms, seed=1, phase=None):
    """(the queued frames, the arms) of `arms` disarms, about 0.5 s apart, by the real sender's step() and next_event()."""
    clk, rnd = Clock(), random.Random(seed)
    bus = Bus(clk)
    s = D.Sender(bus, slice_(), clock=clk, sleep=clk.sleep)
    real, out, due = D.time.time, [], clk.t
    D.time.time = lambda: clk.t                 # the PC's clock, for the sender's log
    try:
        def on(until):
            nonlocal due
            while due < until:
                clk.t = max(clk.t, due)
                due = s.due = s.step(due)
        for k in range(arms):
            t0 = due
            on(due + 0.35 + rnd.uniform(0, 0.02))
            clk.t = max(clk.t, due - rnd.uniform(0, 0.019))
            n, at = s.next_event(0.002)
            post = at + (D.PHASE_S if phase is None else phase) + rnd.uniform(-D.JITTER_S, D.JITTER_S)
            on(at + 0.25)
            out.append({"k": k, "armed_at": t0 + 0.05, "posted": post, "event": n, "event_at": s.log[n], "live": True, "taken_back": 40, "answers": 41})
    finally:
        D.time.time = real
    return bus.got, out, s


def wire(queued, arms, fault=True, page_waits=True, stop_ms=(3.5, 8.5), seed=2):
    """The bus: the sender's queue in order, and the board. It has its answer to a VCM frame ready 300 us after it. A page that starts before that
    goes out, and is put back all the same, because the board had already taken it back for the answer: so it waits again (seen on the WiCAN OBD,
    2026-12-31). At the stop the frame that waits is given up (fault False), or it can still start for 1 ms, and is cut there if it is on the wire then."""
    rnd, out, errs, posts = random.Random(seed), [], [], [c["posted"] for c in arms]
    stops = [p + rnd.uniform(*stop_ms) / 1e3 for p in posts]
    t, i, n, page, back = queued[0][0], 0, 0, page_waits, 0.0       # back: when the page is in the controller again
    answer = None
    def off(t):
        """None while the inhibit is on, else how long ago it stopped."""
        k = bisect.bisect_right(posts, t + 0.3) - 1
        return None if k < 0 or t < stops[k] else t - stops[k]
    while i < len(queued):
        q, a, d = queued[i]
        if t < q and answer is None and not (page and back <= t):
            t = q
        o = off(t)
        if o is not None:
            answer = None                       # the board is off: it answers no more
        mine = []
        if answer is not None and answer[1] <= t and o is None:
            mine.append((AB.VCM, answer[0]))
        elif page and back <= t and (o is None or (fault and o < 0.001)):
            mine.append((AB.PAGES[n % 5], bytes([n & 255, n >> 8 & 255, 0, 0, 0, 0, 0, 0])))
        theirs = q <= t
        if mine and (not theirs or mine[0][0] < a):
            end = t + AB.air_us(*mine[0]) / 1e6
            o2 = off(end)
            if mine[0][0] != AB.VCM and fault and o2 is not None and o2 >= 0.001:
                errs.append(end)                                # the stop came at 1 ms, the page was on the wire
            else:
                out.append((end, mine[0][0], mine[0][1].hex()))
            if mine[0][0] == AB.VCM:
                answer, page, back = None, page_waits, end + 100e-6
            else:
                n, page = n + (answer is None), page_waits and answer is not None
            t = end
            continue
        if not theirs:
            t = min(q, answer[1] if answer else q)
            continue
        t += AB.air_us(a, d) / 1e6
        out.append((t, a, d.hex()))
        i += 1
        if a == AB.VCM:
            answer = (d[:5] + bytes([(d[5] + 1) & 15]), t + 300e-6)
    return out, errs


def the_request():
    """Request on a made-up server on this host: nothing before send(), all of it at once, and the status."""
    import socket
    import threading
    srv = socket.create_server(("127.0.0.1", 0))
    said, seen = [], threading.Event()

    def serve(answer):
        c, _a = srv.accept()
        c.settimeout(0.2)
        try:
            said.append(c.recv(4096))
        except socket.timeout:
            said.append(None)
        seen.set()
        c.settimeout(5.0)
        said.append(c.recv(4096) if said[-1] is None else said[-1])
        c.sendall(answer)
        c.close()
    for answer, want in ((b"HTTP/1.1 200 OK\r\n\r\n", 200), (b"HTTP/1.1 400 Bad Request\r\n\r\n", 400), (b"", None)):
        said.clear()
        seen.clear()
        th = threading.Thread(target=serve, args=(answer,), daemon=True)
        th.start()
        r = D.Request("/gen_inhibit_set?mode=0", "127.0.0.1", srv.getsockname()[1])
        seen.wait(2.0)
        r.send()
        got = r.reply()
        th.join(timeout=5.0)
        check("the request: %r gives %s, and nothing goes out before send()" % (answer[:12], want),
              got == want and said[0] is None and said[-1].startswith(b"POST /gen_inhibit_set?mode=0 HTTP/1.1\r\n") and said[-1].endswith(b"\r\n\r\n")
              and b"Content-Length: 0\r\n" in said[-1], (got, said))
    srv.close()


def the_sender():
    got, arms, s = drive(3)
    v = [d for _t, a, d in got if a == AB.VCM]
    check("over the events the VCM's counter runs on", len(v) > 60 and all((x[5] + 1) & 15 == y[5] for x, y in zip(v, v[1:])))
    check("each event is 20 ms after the one before, and logged", all(abs(s.log[n + 1] - s.log[n] - 0.020) < 1e-3 for n in range(s.event - 1)))
    e = arms[1]["event"]
    f = [(t, a, d) for t, a, d in got if a != AB.VCM and AB.role_of((t, a, d.hex()))[1] == e] if not any(a == 0x300 for _t, a, _d in got) else [
        (t, a, d) for t, a, d in got if a == AB.FILLER and d[0] | d[1] << 8 == e]
    check("the event that the arm names starts at the time that it names", f and abs(f[0][0] - arms[1]["event_at"]) < 1e-3 and abs(s.log[e] - arms[1]["event_at"]) < 1e-6, (f[:1], arms[1]))
    check("the request is at its moment in the event", all(abs(c["posted"] - c["event_at"] - D.PHASE_S) <= D.JITTER_S + 2e-4 for c in arms),
          [c["posted"] - c["event_at"] for c in arms])
    clk = Clock()
    bus = Bus(clk, full=5)
    s = D.Sender(bus, slice_(), clock=clk, sleep=clk.sleep)
    s.put(1, b"")
    check("a full queue is waited for", s.sent == 1 and s.fail == 0 and len(bus.got) == 1)
    bus.full = 10 ** 6
    s.put(1, b"")
    check("a queue that stays full is counted", s.fail == 1 and s.first_errors)


def drift(frames, errs):
    """The witness's clock off by up to 25 ms, slowly, as in a run of 17 minutes. Its error stamps are the PC's time."""
    import math
    t0 = frames[0][0]
    return [(t + 0.025 * math.sin((t - t0) / 40.0), a, h) for t, a, h in frames], errs


class Counted(list):
    """A list that counts the reads of its items."""
    reads = 0

    def __getitem__(self, k):
        self.reads += 1
        return list.__getitem__(self, k)


def the_cost():
    """A run of 600 arms took 20 minutes to judge, because each event looked back to the start of the run. The board here gives no answers,
    so no event finds a pair to stop at."""
    got, arms, _s = drive(40)
    fr, _er = wire(got, arms, fault=False)
    vcm, out = None, []
    for f in sorted(fr, key=lambda f: f[0]):        # the VCM's frames without their answers
        if f[1] == AB.VCM:
            if vcm is not None and f[0] - vcm < D.NEAR_S:
                continue
            vcm = f[0]
        out.append(f)
    per = []
    for n in (len(out) // 4, len(out)):
        c = Counted(out[:n])
        seen = D.events_seen(c)
        per.append(c.reads / float(n))
    check("events are seen in a run with no answers", sum(len(x) for x in seen.values()) > 100, len(seen))
    gaps = [b - a for x in seen.values() for a, b, _page in x]
    check("with no answer, an event's first VCM frame is the one a cycle before its second", all(0.0055 < g < 0.0145 for g in gaps), (min(gaps), max(gaps)))
    check("the reads for each frame do not grow with the length of the run", per[1] < 1.5 * per[0], per)


def the_judge():
    got, arms, _s = drive(120)
    fr, er = wire(got, arms, fault=True)
    an = D.analyse(fr, er, arms)
    v, why = D.judge(an, 30)
    n = sum(bool(r["errors"]) for r in an["arms"])
    check("a board with the fault FAILS, on 4 arms of 120 or more", v == "FAIL" and n >= 4 and len(er) == n, (v, why, n, len(er)))
    good, ge = wire(got, arms, fault=False)
    an = D.analyse(good, ge, arms)
    v, why = D.judge(an, 30)
    c = sum(r["counts"] for r in an["arms"])
    check("a board without it PASSES, and more than half of the arms count", v == "PASS" and c >= 60, (v, why, c))
    check("a page waited in most events", an["events_on"] > 400 and an["events_waited"] > 0.9 * an["events_on"], (an["events_waited"], an["events_on"]))
    st = [r["stop_ms"] for r in an["arms"]]
    check("the stop's place is recorded, to a cycle or less", all(-8 < a < b < 22 and b - a < 10.5 for a, b in st) and all(a < 12 and b > 4 for a, b in st), st[:3])
    a2 = D.analyse(*drift(good, ge), arms)
    check("a witness's clock that drifts by 25 ms changes no arm", [r["counts"] for r in a2["arms"]] == [r["counts"] for r in an["arms"]] and D.judge(a2, 30)[0] == "PASS"
          and max(abs(x["stop_ms"][0] - y["stop_ms"][0]) for x, y in zip(a2["arms"], an["arms"])) < 0.2, D.judge(a2, 30))
    p = arms[7]["posted"]
    check("one error frame at a disarm fails", D.judge(D.analyse(good, [p + 0.03], arms), 30)[0] == "FAIL")
    a1 = D.analyse(good, [p - 0.2], arms)
    check("one away from a disarm fails too, and is counted apart", D.judge(a1, 30)[0] == "FAIL" and len(a1["elsewhere"]) == 1, a1["elsewhere"])
    check("a witness without its clock is VOID", D.judge(an, 30, void="no clock")[0] == "VOID")
    check("a stimulus frame that was not sent is VOID", D.judge(an, 30, {"fail": 1})[0] == "VOID")
    check("too few arms that count are VOID", D.judge(an, 121)[0] == "VOID")
    q = next(r["k"] for r in an["arms"] if r["counts"])
    check("an arm that never went live does not count", D.analyse(good, [], [dict(c, live=c["k"] != q) for c in arms])["arms"][q]["counts"] is False)
    np, ne = wire(got, arms, fault=False, page_waits=False)
    v, why = D.judge(D.analyse(np, ne, arms), 30)
    check("a run in which pages never go out before the answer still passes, by the board's own count", v == "PASS", (v, why))
    none = [dict(c, taken_back=1) for c in arms]
    v, why = D.judge(D.analyse(good, ge, none), 30)
    check("no page that waits is VOID", v == "VOID" and "a page waited at 2 %" in "; ".join(why), (v, why))
    v, why = D.judge(D.analyse(good, ge, [{k: x for k, x in c.items() if k not in ("taken_back", "answers")} for c in arms]), 30)
    check("no count from the board is VOID", v == "VOID", (v, why))
    late, le = wire(got, arms, fault=False, stop_ms=(30, 40))
    check("a stop after the event does not count", sum(r["counts"] for r in D.analyse(late, le, arms)["arms"]) == 0)
    early, ee = wire(got, arms, fault=False, stop_ms=(-30, -20))
    check("a stop before the event does not count", sum(r["counts"] for r in D.analyse(early, ee, arms)["arms"]) == 0)
    check("a FAIL outranks a VOID", D.judge(D.analyse(good, [p + 0.03], arms), 121)[0] == "FAIL")


MUTANTS = (
    ("the events follow each other too fast", "        return due + EVENT_S\n", "        return due + AB.CYCLE_S\n"),
    ("an event is not logged", "        self.log[self.event] = time.time()\n", "        self.log[self.event] = 0.0\n"),
    ("the arm names the event after", "        return n, t\n", "        return n + 1, t\n"),
    ("the event's number stands still", "        self.event += 1\n", "        self.event += 1 if self.event < 5 else 0\n"),
    ("a full queue drops the frame", "for _try in range(200):", "for _try in range(1):"),
    ("a lost frame is not counted", "        self.fail += 1\n", ""),
    ("an error at a disarm does not fail", "    if hit:\n", "    if False:\n"),
    ("one elsewhere does not fail", '    if an["elsewhere"]:\n', "    if False:\n"),
    ("a stop at any time counts", 'r["live"] and abs(p[last][0] - ev[0]) < 1e-9', 'r["live"]'),
    ("an arm that is not live counts", 'r["live"] and abs(p[last][0]', 'abs(p[last][0]'),
    ("the board's count is not read", 'share = an["taken_back"] / an["answers"] if an["answers"] else 0.0', "share = 1.0"),
    ("no page need wait", "    if share < WAITED:\n", "    if False:\n"),
    ("too few arms pass", "    if n < want:\n", "    if False:\n"),
    ("the witness's word is not heard", "    if void:\n", "    if False:\n"),
    ("frames not sent pass", '    if (sender or {}).get("fail"):\n', "    if False:\n"),
    ("a VOID outranks a FAIL", '("FAIL", fails + voids) if fails else ("VOID", voids) if voids else (', '("VOID", voids) if voids else ("FAIL", fails) if fails else ('),
    ("the stop is held against the PC's clock", "round((x - ev[0]) * 1e3 - r[\"phase_ms\"], 2)", "round((x - c[\"posted\"]) * 1e3, 2)"),
    ("the answer is taken for the event's first frame", "(prev if prev is not None else first, second, page)", "(first, second, page)"),
    ("an event looks back to the start of the run", "            elif first - t >= NEAR_S:\n                break\n", "            elif first - t >= NEAR_S:\n                continue\n"),
    ("any frame before the first is taken for its pair", "            elif first - t >= NEAR_S:\n                break\n", ""),
    ("the request goes out at once", "        self.text = (", "        self.s.sendall(b'P')\n        self.text = ("),
    ("any answer is a status", "if len(w) > 1 and w[1].isdigit() else None", "if len(w) > 1 and w[1].isdigit() else 200"),
)


def mutants():
    base, left = gi_paths.scratch("mutants-disarm_page"), 0
    src = open(os.path.join(HERE, "disarm_page_bench.py"), encoding="utf-8").read()
    for n, (what, old, new) in enumerate((("the control", "", ""),) + MUTANTS):
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        if n and src.count(old) != 1:
            print("ERROR     %s: %d matches" % (what, src.count(old)))
            left += 1
            continue
        open(os.path.join(d, "disarm_page_bench.py"), "w", encoding="utf-8").write(src.replace(old, new) if n else src)
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True, env=dict(os.environ, DISARM_PAGE_DIR=d))
        hit = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
        good = bool(hit) if n else r.returncode == 0
        left += not good
        print("%s %s  %s" % (("KILLED   " if n else "PASS     ") if good else "SURVIVED ", what, (hit[0][6:130] if hit else r.stderr[-160:]) if n or not good else ""))
        shutil.rmtree(d)
    gi_paths.remove_tree(base)
    print("%d of %d planted faults caught" % (len(MUTANTS) - left, len(MUTANTS)))
    return 1 if left else 0


if __name__ == "__main__":
    if "--mutants" in sys.argv[1:]:
        sys.exit(mutants())
    the_sender()
    the_request()
    the_cost()
    the_judge()
    print("%d FAIL" % len(FAILS) if FAILS else "all checks pass")
    sys.exit(1 if FAILS else 0)
