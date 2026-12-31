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


def drive(arms, seed=1, ask=True):
    """(the queued frames, the arms' request times) of `arms` disarms, 0.5 s apart, by the real sender's step()."""
    clk, rnd = Clock(), random.Random(seed)
    bus = Bus(clk)
    s = D.Sender(bus, slice_(), clock=clk, sleep=clk.sleep)
    posts, due = [], clk.t
    for _k in range(arms):
        hold = due + 0.35 + rnd.uniform(0, 0.02)
        while due < hold:
            clk.t = max(clk.t, due)
            due = s.due = s.step(due)
        clk.t = max(clk.t, due - rnd.uniform(0, 0.019))
        at = s.burst_next(max(D.BURST_AT_S, 0.0) + 0.005) if ask else due + 0.02
        posts.append(at - D.BURST_AT_S)
        while due < at + 0.15:
            clk.t = max(clk.t, due)
            due = s.due = s.step(due)
    return bus.got, posts, s


def wire(queued, posts, fault=True, page_waits=True, stop_ms=(7, 15), seed=2):
    """The bus: the sender's queue in order, and the board. It has its answer to a VCM frame ready 300 us after it. A page that starts before that
    goes out, and is put back all the same, because the board had already taken it back for the answer: so it waits again (seen on the WiCAN OBD,
    2026-12-31). At the stop the frame that waits is given up (fault False), or it can still start for 1 ms, and is cut there if it is on the wire then."""
    rnd, stops, out, errs = random.Random(seed), [], [], []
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


def arms_of(posts):
    return [{"k": k, "armed_at": p - 0.3, "posted": p, "live": True} for k, p in enumerate(posts)]


def the_sender():
    AB_vcm = [d for _t, a, d in slice_() if a == AB.VCM]
    f, n = D.burst(AB_vcm, 3)
    air = sum(AB.air_us(a, d) for a, d in f) / 1e6
    check("a burst: 22 cycles, the VCM's counter runs on, with room for the answers and a page a cycle",
          n == 22 and [d[5] for a, d in f if a == AB.VCM] == [(3 + k) & 15 for k in range(22)] and D.BURST_S - 0.012 < air < D.BURST_S - 0.006, (n, air))
    at = [i for i, x in enumerate(f) if x[0] == AB.VCM]
    check("in the first cycles a page has no chance", D.HOLD_CYCLES > 0 and all(x[0] != D.LOW for x in f[:at[D.HOLD_CYCLES]])
          and sum(x[0] == D.LOW for x in f) == n - D.HOLD_CYCLES and sum(x[0] == D.LOW for x in D.burst(AB_vcm, 3, 0)[0]) == n, D.HOLD_CYCLES)
    f, k = f[at[D.HOLD_CYCLES]:], at[D.HOLD_CYCLES + 1] - at[D.HOLD_CYCLES]
    check("a cycle: the VCM's frame, one filler that beats a page, one that a page beats, then the others",
          [x[0] for x in f[:3]] == [AB.VCM, AB.FILLER, D.LOW] and all(x[0] == AB.FILLER for x in f[3:k]) and k > 10, [hex(x[0]) for x in f[:k]])
    check("the pages lie between the two fillers", AB.FILLER < min(AB.PAGES) and max(AB.PAGES) < D.LOW)
    got, posts, s = drive(3)
    v = [d for _t, a, d in got if a == AB.VCM]
    check("over events and bursts the VCM's counter runs on", all((x[5] + 1) & 15 == y[5] for x, y in zip(v, v[1:])) and len(s.bursts) == 3, len(s.bursts))
    b = [t for t, a, _d in got if a == D.LOW]
    after = [min((abs(t - p - D.BURST_AT_S) for t in b), default=99.0) for p in posts]
    check("each burst starts at its time against the request", len(posts) == 3 and all(x < 0.002 for x in after), after)
    air = [sum(AB.air_us(a, d) for a, d in f0[:at[D.HOLD_CYCLES]]) / 1e6 for f0 in [D.burst(AB_vcm, 3)[0]]][0]
    check("the page's first chance is 11 to 14 ms after the request", 0.011 < D.BURST_AT_S + D.HOLD_CYCLES * D.BURST_CYCLE_S + 0.0005 < 0.014 and air < D.HOLD_CYCLES * D.BURST_CYCLE_S, air)
    was, D.BURST_S = D.BURST_S, 0.084
    try:
        D.burst(AB_vcm, 0)
        odd = False
    except ValueError:
        odd = True
    D.BURST_S = was
    check("a burst with an odd number of VCM frames is refused", odd)
    clk = Clock()
    bus = Bus(clk, full=5)
    s = D.Sender(bus, slice_(), clock=clk, sleep=clk.sleep)
    s.put(1, b"")
    check("a full queue is waited for", s.sent == 1 and s.fail == 0 and len(bus.got) == 1)
    bus.full = 10 ** 6
    s.put(1, b"")
    check("a queue that stays full is counted", s.fail == 1 and s.first_errors)


def the_judge():
    got, posts, _s = drive(300)
    arms = arms_of(posts)
    fr, er = wire(got, posts, fault=True)
    an = D.analyse(fr, er, arms, D.HOLD_CYCLES)
    v, why = D.judge(an, 100)
    n = sum(bool(r["errors"]) for r in an["arms"])
    check("a board with the fault FAILS, on 5 arms of 300 or more", v == "FAIL" and n >= 5 and len(er) == n, (v, why, n, len(er)))
    fr, er = wire(got, posts, fault=False)
    an = D.analyse(fr, er, arms, D.HOLD_CYCLES)
    v, why = D.judge(an, 100)
    check("a board without it PASSES, and the stop is in the burst in nearly every arm", v == "PASS" and sum(r["counts"] for r in an["arms"]) >= 280, (v, why))
    s = [r["stop_ms"] for r in an["arms"]]
    check("the stop's place is recorded, to a cycle or less", all(2 < a < b < 20 and b - a < 4.6 for a, b in s), s[:3])
    check("pages went out in the bursts", sum(r["pages"] for r in an["arms"]) > 100, sum(r["pages"] for r in an["arms"]))
    check("one error frame at a disarm fails", D.judge(D.analyse(fr, [posts[7] + 0.03], arms, D.HOLD_CYCLES), 100)[0] == "FAIL")
    a1 = D.analyse(fr, [posts[7] - 0.2], arms, D.HOLD_CYCLES)
    check("one away from a disarm fails too, and is counted apart", D.judge(a1, 100)[0] == "FAIL" and len(a1["elsewhere"]) == 1, a1["elsewhere"])
    check("a witness without its clock is VOID", D.judge(an, 100, void="no clock")[0] == "VOID")
    check("a stimulus frame that was not sent is VOID", D.judge(an, 100, {"fail": 1})[0] == "VOID")
    check("too few arms are VOID", D.judge(an, 301)[0] == "VOID")
    check("an arm that never went live does not count", D.analyse(fr, [], [dict(arms[0], live=False)] + arms[1:], D.HOLD_CYCLES)["arms"][0]["counts"] is False)
    np, ne = wire(got, posts, fault=False, page_waits=False)
    v, why = D.judge(D.analyse(np, ne, arms, D.HOLD_CYCLES), 100)
    check("no page in any burst is VOID", v == "VOID" and "no page waited" in "; ".join(why), (v, why))
    late, le = wire(got, posts, fault=False, stop_ms=(150, 200))
    check("a stop after the burst does not count", sum(r["counts"] for r in D.analyse(late, le, arms, D.HOLD_CYCLES)["arms"]) == 0)
    early, ee = wire(got, posts, fault=False, stop_ms=(-60, -40))
    check("a stop before the burst does not count", sum(r["counts"] for r in D.analyse(early, ee, arms, D.HOLD_CYCLES)["arms"]) == 0)
    got2, posts2, _s = drive(5, ask=False)
    fr2, er2 = wire(got2, posts2, fault=False)
    check("no burst, no arm that counts", sum(r["counts"] for r in D.analyse(fr2, er2, arms_of(posts2), D.HOLD_CYCLES)["arms"]) == 0)
    check("a FAIL outranks a VOID", D.judge(D.analyse(fr, [posts[7] + 0.03], arms, D.HOLD_CYCLES), 301)[0] == "FAIL")


MUTANTS = (
    ("a page cannot start in the burst", "LOW = 0x7FE ", "LOW = 0x7EE "),
    ("no filler before the page's chance", "fill = [(AB.FILLER, AB.filler(k, 0, AB.ROLE_TAIL)), ", "fill = ["),
    ("two chances in a cycle", "(LOW if k >= hold else AB.FILLER, AB.filler(k, 1, 0))]", "(LOW if k >= hold else AB.FILLER, AB.filler(k, 1, 0)), (LOW, AB.filler(k, 9, 0))]"),
    ("a chance from the first cycle on", "LOW if k >= hold else AB.FILLER", "LOW"),
    ("the held cycles are not in the burst's time", " - hold * BURST_CYCLE_S", ""),
    ("the request goes out at once", "        self.text = (", "        self.s.sendall(b'P')\n        self.text = ("),
    ("any answer is a status", "if len(w) > 1 and w[1].isdigit() else None", "if len(w) > 1 and w[1].isdigit() else 200"),
    ("the page has a chance all the time", "+ [(AB.FILLER, AB.filler(k, 2 + i, AB.ROLE_FILL)) for i in range(more)]", "+ [(LOW, AB.filler(k, 2 + i, AB.ROLE_FILL)) for i in range(more)]"),
    ("the counter starts again in a burst", "vcm[(first + k) % len(vcm)]", "vcm[k % len(vcm)]"),
    ("the counter stands still over a burst", "            self.i = (self.i + n) % len(self.vcm)\n", ""),
    ("an odd burst is taken", "    if n % 2:\n", "    if False:\n"),
    ("a burst at once", "due >= self.want", "True"),
    ("a burst one event early", "self.want = t - AB.CYCLE_S / 2", "self.want = t - 3 * AB.CYCLE_S"),
    ("a full queue drops the frame", "for _try in range(200):", "for _try in range(1):"),
    ("a lost frame is not counted", "        self.fail += 1\n", ""),
    ("an error at a disarm does not fail", "    if hit:\n", "    if False:\n"),
    ("one elsewhere does not fail", '    if an["elsewhere"]:\n', "    if False:\n"),
    ("a stop after the burst counts", 'r["live"] and r["not_answered"] >= WANT_AFTER', 'r["live"]'),
    ("an arm that is not live counts", 'r["live"] and r["not_answered"]', 'r["not_answered"]'),
    ("an arm with no answer in the burst counts", "            if last is not None:\n",
     "            if last is None:\n                r[\"counts\"] = r[\"live\"]\n            else:\n"),
    ("too few arms pass", "    if n < want:\n", "    if False:\n"),
    ("no page passes", "    if not pages:\n", "    if False:\n"),
    ("the witness's word is not heard", "    if void:\n", "    if False:\n"),
    ("frames not sent pass", '    if (sender or {}).get("fail"):\n', "    if False:\n"),
    ("a VOID outranks a FAIL", '("FAIL", fails + voids) if fails else ("VOID", voids) if voids else (', '("VOID", voids) if voids else ("FAIL", fails) if fails else ('),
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
    the_judge()
    print("%d FAIL" % len(FAILS) if FAILS else "all checks pass")
    sys.exit(1 if FAILS else 0)
