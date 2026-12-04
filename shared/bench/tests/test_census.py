"""Tests of the wire census (vtrux_bench.census). No hardware: a stand-in bus
that plays a script against a stand-in clock.

    python -B shared/bench/tests/test_census.py            every test
    python -B shared/bench/tests/test_census.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_census.py NAME...     some tests

  test_counts     frames counted per id, error frames apart and in no other
                  count, the last payload of each id kept, the first and
                  last timestamps of the frames that are not error frames
  test_on_frame   on_frame gets every frame that is not an error frame, in
                  the order received
  test_window     the census reads until `seconds` of clock() have passed
                  and no longer, asks recv for recv_s, sends nothing and
                  does not shut the bus down
  test_quiet      a bus with nothing on it: zeros, None times

A mutant is a text edit of census.py's source, executed into the module; an
edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench import census as CE          # noqa: E402

SRC = CE.__file__


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Bus:
    """recv plays the script, one item per call (a frame or None), each call
    moving the clock on by step; after the script, None."""

    def __init__(self, script, clock, step=1.0):
        self.script, self.clock, self.step = list(script), clock, step
        self.recvs, self.sent, self.shut = [], [], False

    def recv(self, timeout=None):
        self.recvs.append(timeout)
        self.clock.t += self.step
        return self.script.pop(0) if self.script else None

    def send(self, msg):
        self.sent.append(msg)

    def shutdown(self):
        self.shut = True


def frame(i, data, t, err=False):
    return types.SimpleNamespace(arbitration_id=i, data=bytearray(data), timestamp=t,
                                 is_error_frame=err)


def check(ok, what):
    if not ok:
        raise AssertionError(what)


SCRIPT = [frame(0x7F1, b"\x01", 1.5), None, frame(0x0, b"", 2.0, err=True),
          frame(0x7F4, b"\xaa", 2.5), frame(0x7F1, b"\x02", 3.0),
          frame(0x0, b"", 3.5, err=True)]


# ---- tests --------------------------------------------------------------

def test_counts():
    clk = Clock()
    r = CE.census(Bus(SCRIPT, clk), 20, clock=clk)
    check(r["ids"] == {0x7F1: 2, 0x7F4: 1}, "ids %r" % r["ids"])
    check(r["frames"] == 3 and r["error_frames"] == 2, "frames %r errors %r"
          % (r["frames"], r["error_frames"]))
    check(r["last"] == {0x7F1: b"\x02", 0x7F4: b"\xaa"}, "last %r" % r["last"])
    check(type(r["last"][0x7F1]) is bytes, "the payload is not bytes")
    check(r["first_t"] == 1.5 and r["last_t"] == 3.0, "times %r %r"
          % (r["first_t"], r["last_t"]))
    check(r["seconds"] == 20, "seconds %r" % r["seconds"])


def test_on_frame():
    clk = Clock()
    seen = []
    CE.census(Bus(SCRIPT, clk), 20, clock=clk, on_frame=lambda m: seen.append(
        (m.arbitration_id, bytes(m.data))))
    check(seen == [(0x7F1, b"\x01"), (0x7F4, b"\xaa"), (0x7F1, b"\x02")],
          "on_frame got %r" % seen)


def test_window():
    clk = Clock()
    bus = Bus([frame(0x100 + k, b"", float(k)) for k in range(10)], clk)
    r = CE.census(bus, 4, clock=clk, recv_s=0.25)
    check(len(bus.recvs) == 4, "%d recv calls in 4 s of 1 s each, not 4" % len(bus.recvs))
    check(r["frames"] == 4, "frames %r" % r["frames"])
    check(set(bus.recvs) == {0.25}, "recv asked for %r" % set(bus.recvs))
    check(not bus.sent and not bus.shut, "the census sent or shut the bus down")


def test_quiet():
    clk = Clock()
    r = CE.census(Bus([], clk), 3, clock=clk)
    check(r == {"seconds": 3, "frames": 0, "error_frames": 0, "ids": {}, "last": {},
                "first_t": None, "last_t": None}, "quiet bus %r" % r)


TESTS = [test_counts, test_on_frame, test_window, test_quiet]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), CE.__dict__)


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
    "test_counts": [
        ("error frames counted as frames", _edit("            errs += 1\n            continue\n",
                                                 "            errs += 1\n")),
        ("the first payload kept", _edit("        last[i] = bytes(m.data)",
                                         "        last.setdefault(i, bytes(m.data))")),
        ("payload not bytes", _edit("        last[i] = bytes(m.data)", "        last[i] = m.data")),
        ("first time is the last", _edit("        if first_t is None:\n            first_t = m.timestamp",
                                         "        if True:\n            first_t = m.timestamp")),
    ],
    "test_on_frame": [
        ("error frames passed on", _edit("        if m.is_error_frame:\n            errs += 1\n"
                                         "            continue\n",
                                         "        if m.is_error_frame:\n            errs += 1\n"
                                         "            if on_frame is not None:\n"
                                         "                on_frame(m)\n            continue\n")),
        ("no on_frame", _edit("        if on_frame is not None:\n            on_frame(m)\n", "")),
    ],
    "test_window": [
        ("one read past the window", _edit("    while clock() < t_end:", "    while clock() <= t_end:")),
        ("recv_s ignored", _edit("        m = bus.recv(timeout=recv_s)", "        m = bus.recv(timeout=0.1)")),
        ("the bus shut down", _edit("    return {\"seconds\": seconds,",
                                    "    bus.shutdown()\n    return {\"seconds\": seconds,")),
    ],
    "test_quiet": [
        ("frames start at one", _edit('"frames": sum(ids.values()),', '"frames": sum(ids.values()) or 1,')),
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
