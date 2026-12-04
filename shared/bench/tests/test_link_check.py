"""Tests of the directional link check (vtrux_bench.link_check). No hardware:
two stand-in buses joined by a stand-in wire that can drop, change, copy or
delay a frame, on a stand-in clock.

    python -B shared/bench/tests/test_link_check.py            every test
    python -B shared/bench/tests/test_link_check.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_link_check.py NAME...     some tests

  test_clean      every frame arrives: ok; the frames sent are standard,
                  ids base_id + (i % 8), the 8 bytes of frame_bytes(i) (300
                  frames, so the second byte is seen), gap_s apart; neither
                  bus is shut down
  test_drain      what was on rx_bus before the check is read and thrown
                  away, counted as drained: a stale copy of frame 0 does not
                  stand in for a frame 0 the wire lost
  test_faults     a lost frame is missing; a changed frame is unmatched and
                  leaves one missing; a copied frame is unmatched; error
                  frames are counted apart and are not frames received
  test_send_error a send that raises stops the sending, is named, and the
                  frames sent before it are still read
  test_wait       reading stops wait_s after the LAST send: frames 0.95 s
                  late arrive with wait_s 1.0, frames 1.5 s late do not

A mutant is a text edit of link_check.py's source, executed into the module;
an edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench import link_check as LC      # noqa: E402

SRC = LC.__file__


class CanError(Exception):
    pass


def Message(arbitration_id, data, is_extended_id, is_error_frame=False):
    return types.SimpleNamespace(arbitration_id=arbitration_id, data=bytearray(data),
                                 is_extended_id=is_extended_id, is_error_frame=is_error_frame)


CAN = types.SimpleNamespace(Message=Message, CanError=CanError)


class Clock:
    def __init__(self):
        self.t = 100.0
        self.sleeps = []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s


class Wire:
    """Frame i sent goes to rx after `delay` s, unless i is in drop; i in change
    arrives with its last byte flipped; i in copy arrives twice; after frame i in
    errors an error frame arrives."""

    def __init__(self, clock, delay=0.0, drop=(), change=(), copy=(), errors=(), fail_at=None,
                 stale=()):
        self.clock, self.delay = clock, delay
        self.drop, self.change, self.copy, self.errors = set(drop), set(change), set(copy), set(errors)
        self.fail_at = fail_at
        self.queue = [(0.0, m) for m in stale]
        self.sent = []
        self.timeouts = []
        self.shut = []

    # tx side
    def send(self, msg, timeout=None):
        i = len(self.sent)
        if i == self.fail_at:
            raise CanError("no ACK")
        self.sent.append((self.clock(), msg, timeout))
        at = self.clock() + self.delay
        if i in self.drop:
            return
        out = Message(msg.arbitration_id, bytes(msg.data), msg.is_extended_id)
        if i in self.change:
            out.data[-1] ^= 0xFF
        self.queue.append((at, out))
        if i in self.copy:
            self.queue.append((at, Message(msg.arbitration_id, bytes(msg.data), False)))
        if i in self.errors:
            self.queue.append((at, Message(0, b"", False, is_error_frame=True)))

    # rx side
    def recv(self, timeout=None):
        """As a real recv: the first frame due by the end of the timeout, the clock
        moved on to when it is due; else None after the whole timeout."""
        due = [(max(at, self.clock.t), k) for k, (at, _m) in enumerate(self.queue)
               if at <= self.clock.t + timeout]
        if not due:
            self.clock.t += timeout
            return None
        t, k = min(due)
        m = self.queue.pop(k)[1]
        self.clock.t = t + 0.0001
        return m


class Bus:
    def __init__(self, wire, side):
        self.wire, self.side = wire, side

    def send(self, msg, timeout=None):
        if self.side != "tx":
            raise AssertionError("the check sent on rx_bus")
        return self.wire.send(msg, timeout)

    def recv(self, timeout=None):
        if self.side != "rx":
            raise AssertionError("the check read tx_bus")
        return self.wire.recv(timeout)

    def shutdown(self):
        self.wire.shut.append(self.side)


def run(wire, **kw):
    clk = wire.clock
    return LC.link_check(Bus(wire, "tx"), Bus(wire, "rx"), clock=clk, sleep=clk.sleep, can_mod=CAN, **kw)


def check(ok, what):
    if not ok:
        raise AssertionError(what)


# ---- tests --------------------------------------------------------------

def test_clean():
    w = Wire(Clock())
    r = run(w, count=300, base_id=0x200, gap_s=0.002)
    check(r["ok"] and r["sent"] == 300 and r["received"] == 300 and r["missing"] == 0
          and r["unmatched"] == [] and r["send_error"] is None and r["error_frames"] == 0
          and r["count"] == 300, "a clean link %r" % {k: v for k, v in r.items() if k != "unmatched"})
    ids = [m.arbitration_id for _t, m, _to in w.sent]
    check(ids == [0x200 + (i % 8) for i in range(300)], "ids %r" % ids[:10])
    check(all(bytes(m.data) == bytes([i & 0xFF, i >> 8, 0xAA, 0x55, i & 0x0F, 0xDE, 0xAD, 0xBE])
              for i, (_t, m, _to) in enumerate(w.sent)), "payloads, frame 299 %r"
          % bytes(w.sent[299][1].data))
    check(not any(m.is_extended_id for _t, m, _to in w.sent), "an extended id was sent")
    check({to for _t, _m, to in w.sent} == {0.5}, "send timeouts %r" % {to for _t, _m, to in w.sent})
    check(w.clock.sleeps.count(0.002) == 300, "%d gaps of 0.002 s" % w.clock.sleeps.count(0.002))
    check(w.shut == [], "the check shut down %r" % w.shut)


def test_drain():
    stale = [Message(0x100, LC.frame_bytes(0), False), Message(0x555, b"\x01", False)]
    w = Wire(Clock(), stale=stale)
    r = run(w)
    check(r["ok"] and r["drained"] == 2 and r["received"] == 50, "stale frames %r" % r)
    w = Wire(Clock(), stale=stale[:1], drop={0})
    r = run(w)
    check(not r["ok"] and r["missing"] == 1 and r["drained"] == 1,
          "a stale copy of a lost frame 0 %r" % r)


def test_faults():
    r = run(Wire(Clock(), drop={7}))
    check(not r["ok"] and r["missing"] == 1 and r["received"] == 49 and r["unmatched"] == [],
          "a lost frame %r" % r)
    r = run(Wire(Clock(), change={3}))
    bad = bytearray(LC.frame_bytes(3))
    bad[-1] ^= 0xFF
    check(not r["ok"] and r["missing"] == 1 and r["unmatched"] == [(0x103, bytes(bad).hex())],
          "a changed frame %r" % r)
    r = run(Wire(Clock(), copy={5}))
    check(not r["ok"] and r["unmatched"] == [(0x105, LC.frame_bytes(5).hex())],
          "a copied frame %r" % r)
    r = run(Wire(Clock(), errors={2, 9, 30}))
    check(r["ok"] and r["error_frames"] == 3 and r["received"] == 50,
          "error frames %r" % r)


def test_send_error():
    w = Wire(Clock(), fail_at=10)
    r = run(w)
    check(not r["ok"] and r["sent"] == 10 and r["received"] == 10 and r["missing"] == 0
          and r["send_error"] == "frame 10: CanError: no ACK", "a send that raises %r" % r)
    check(len(w.sent) == 10, "%d sends after the failure" % (len(w.sent) - 10))


def test_wait():
    w = Wire(Clock(), delay=0.95)
    r = run(w, wait_s=1.0)
    check(r["ok"] and r["received"] == 50, "frames 0.95 s late %r" % r)
    w = Wire(Clock(), delay=1.5)
    r = run(w, wait_s=1.0)
    last = w.sent[-1][0]
    check(not r["ok"] and r["missing"] == 50 and r["received"] == 0,
          "frames 1.5 s late %r" % r)
    check(w.clock.t <= last + 1.0 + 0.2 + 0.01, "read %.3f s past the last send"
          % (w.clock.t - last))


TESTS = [test_clean, test_drain, test_faults, test_send_error, test_wait]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), LC.__dict__)


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


MUTANTS = {
    "test_clean": [
        ("ids not cycled", _edit("arb = base_id + (i % 8)", "arb = base_id")),
        ("second byte lost", _edit("(i >> 8) & 0xFF, 0xAA", "0, 0xAA")),
        ("extended ids", _edit("is_extended_id=False)", "is_extended_id=True)")),
        ("no gap", _edit("        sleep(gap_s)\n", "")),
        ("send timeout ignored", _edit("tx_bus.send(msg, timeout=send_timeout)", "tx_bus.send(msg)")),
        ("the buses shut down", _edit("    return {\"ok\":", "    tx_bus.shutdown()\n    return {\"ok\":")),
    ],
    "test_drain": [
        ("no drain", _edit("    while clock() < end:", "    while False:")),
        ("drained not counted", _edit("            drained += 1\n", "            pass\n")),
    ],
    "test_faults": [
        ("missing from frames read", _edit("missing = n_sent - matched", "missing = n_sent - n_got")),
        ("copies not unmatched", _edit("[(key[0], key[1].hex())] * max(0, extra)",
                                       "[(key[0], key[1].hex())] * (0 if key in sent else extra)")),
        ("error frames received", _edit("            errs += 1\n            continue\n",
                                        "            errs += 1\n")),
        ("ok ignores missing", _edit('"ok": send_error is None and missing == 0',
                                     '"ok": send_error is None')),
    ],
    "test_send_error": [
        ("send error passed over", _edit("            send_error = \"frame %d: %s: %s\" % (i, type(e).__name__, e)\n"
                                         "            break",
                                         "            send_error = \"frame %d: %s: %s\" % (i, type(e).__name__, e)\n"
                                         "            continue")),
        ("ok ignores a send error", _edit('"ok": send_error is None and missing == 0',
                                          '"ok": missing == 0')),
        ("frames after a failure not read", _edit("    deadline = clock() + wait_s\n",
                                                  "    deadline = clock() + (wait_s if send_error is None else 0)\n")),
    ],
    "test_wait": [
        ("deadline from before the sends", _edit("    deadline = clock() + wait_s\n",
                                                 "    deadline = end + wait_s\n")),
        ("wait doubled", _edit("    deadline = clock() + wait_s\n", "    deadline = clock() + 2 * wait_s\n")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""))
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-18s %-36s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-18s %-36s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"))
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
