#!/usr/bin/env python3
"""Test of the drivers paced by canbench's replay.pace (port step 4, the gen-inhibit reviewer's batch
of 2026-12-02, item 4): interlock_bench.play and skip_method_bench.Player. No bench.

  - the call: each driver hands pace its schedule with the wait it had (hybrid, spin_s 0.002), play
    from t0p, the Player looped (replay.looped) with its stop_flag;
  - play records every send as before, (time, id, hex, 1) or (time, id, hex, 0) for a refused one,
    in order, and pace_record keeps pace's figures;
  - the Player's event logic in the send: a due event on a VCM frame sends the marker, the VCM frame,
    the next VCM frame and the filler, and that next VCM frame's own slot is skipped; the next pass
    sends every frame; an event with no later VCM frame in the pass waits; no stimulus, no run;
  - with the pinned canbench's real pace: play keeps the schedule's order and timing (no frame
    before its time), and the Player stops on stop_flag.

    python3.13 -B test_pace_drivers.py [--mutants]
Gen-inhibit tester, 2026-12-02.
"""
import os
import subprocess
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.environ.get("PACE_DRIVERS_DIR") or HERE
sys.path.insert(0, SRC)
sys.path.insert(1, HERE)


def load(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, os.path.join(SRC, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[-300:]))


class FakePacer(object):
    """Records pace's arguments and calls send for each item, ignoring time (up to `limit` items)."""

    def __init__(self, limit=1000):
        self.limit, self.calls = limit, []

    @staticmethod
    def looped(frames, span_s):
        def gen():
            base = 0.0
            while True:
                for off, item in frames:
                    yield base + off, item
                base += span_s
        return gen()

    def pace(self, schedule, send, **kw):
        self.calls.append(kw)
        n = 0
        for off, item in schedule:
            if n >= self.limit or (kw.get("stop") is not None and kw["stop"].is_set()):
                break
            send(item)
            n += 1
        return types.SimpleNamespace(sent=n, failed=0, start_lag_s=0.0, max_lag_s=0.001, max_send_s=0.0,
                                     catchup=0, elapsed_s=0.5, ended="end")


class Sink(object):
    def __init__(self, refuse=()):
        self.sent, self.refuse = [], set(refuse)

    def send(self, msg, timeout=None):
        if msg.arbitration_id in self.refuse:
            raise RuntimeError("refused")
        self.sent.append((msg.arbitration_id, bytes(msg.data).hex()))


def main():
    import can
    IB = load("interlock_bench")
    SM = load("skip_method_bench")

    # 1. interlock_bench.play
    parsed = {"frames": [(0, 0x051, "01"), (5000, 0x054, "02"), (10000, 0x051, "03")]}
    fp = FakePacer()
    sent = []
    res = IB.play(can, Sink(refuse={0x054}), parsed, 123.0, sent, pacer=fp)
    check("play: pace from t0p with the wait it had (hybrid, spin_s 0.002)",
          fp.calls == [{"t0": 123.0, "wait": "hybrid", "spin_s": 0.002}], fp.calls)
    check("play: every send recorded in order, a refused one with 0",
          [(i, h, ok) for _t, i, h, ok in sent] == [(0x051, "01", 1), (0x054, "02", 0), (0x051, "03", 1)], sent)
    pr = IB.pace_record(res)
    check("pace_record: pace's figures kept", pr["sent"] == 3 and pr["max_lag_s"] == 0.001 and pr["ended"] == "end"
          and set(pr) == {"sent", "failed", "start_lag_s", "max_lag_s", "max_send_s", "catchup", "elapsed_s", "ended"}, pr)

    # 2. skip_method_bench.Player's event logic, on a fake pacer
    V, M, F = SM.VCM_ID, SM.MARKER_ID, SM.FILLER_ID
    stim = [(0.0, V, b"\x01"), (0.01, 0x123, b"\xaa"), (0.02, V, b"\x02"), (0.03, V, b"\x03"), (0.04, V, b"\x04")]
    bus = Sink()
    fp = FakePacer(limit=len(stim) * 2)
    pl = SM.Player(bus, stim, pacer=fp)
    pl.request(0.0, True, "e1")          # due at once: on the first VCM frame
    pl.run()
    want = [(M, "00000001" + "5a5a5a5a"), (V, "01"), (V, "02")] + [(F, "a5" * 8)] * SM.FILLER_FRAMES + \
           [(0x123, "aa"), (V, "03"), (V, "04"),            # 0x02's own slot skipped; 0x03 and 0x04 sent
            (V, "01"), (0x123, "aa"), (V, "02"), (V, "03"), (V, "04")]   # the next pass: nothing skipped
    check("Player: pace looped with the wait it had and its stop_flag",
          len(fp.calls) == 1 and fp.calls[0].get("wait") == "hybrid" and fp.calls[0].get("spin_s") == 0.002
          and fp.calls[0].get("stop") is pl.stop_flag and "t0" not in fp.calls[0], fp.calls)
    check("Player: a due event sends the marker, the VCM frame, the next one and the filler; the next VCM slot "
          "is skipped; the next pass sends every frame", bus.sent == want, bus.sent)
    check("Player: the event recorded", len(pl.done) == 1 and pl.done[0]["tag"] == "e1" and pl.done[0]["n"] == "01"
          and pl.done[0]["n1"] == "02" and pl.done[0]["filler"] is True, pl.done)
    bus2 = Sink()
    pl2 = SM.Player(bus2, [(0.0, 0x123, b"\x00"), (0.01, V, b"\x09")], pacer=FakePacer(limit=2))
    pl2.request(0.0, False, "late")
    pl2.run()
    check("Player: an event with no later VCM frame in the pass waits (sent plain, kept pending)",
          bus2.sent == [(0x123, "00"), (V, "09")] and [p[2] for p in pl2.pending] == ["late"], (bus2.sent, pl2.pending))
    fp3 = FakePacer()
    pl3 = SM.Player(Sink(), [], pacer=fp3)
    pl3.run()
    check("Player: no stimulus, no run", fp3.calls == [] and pl3.pace_result is None, fp3.calls)

    # 3. with the pinned canbench's real pace
    import kvaser_bus as KB
    R = KB.replay()
    sent = []
    parsed = {"frames": [(k * 4000, 0x100 + k, "%02x" % k) for k in range(10)]}
    t0p = time.perf_counter() + 0.02
    res = IB.play(can, Sink(), parsed, t0p, sent, pacer=R)
    rel = [t for t, _i, _h, _ok in sent]
    check("real pace: play sends all ten in order, none before its time, the last within 30 ms of it",
          [i for _t, i, _h, _ok in sent] == [0x100 + k for k in range(10)] and res.sent == 10
          and res.start_lag_s >= 0 and res.max_lag_s < 0.03, (res, len(rel)))
    bus4 = Sink()
    pl4 = SM.Player(bus4, [(0.0, 0x123, b"\x00"), (0.005, 0x124, b"\x01")], pacer=R)
    pl4.start()
    time.sleep(0.05)
    pl4.stop_flag.set()
    pl4.join(1.0)
    check("real pace: the Player loops until stop_flag, then ends on it",
          not pl4.is_alive() and pl4.pace_result is not None and pl4.pace_result.ended == "stop"
          and len(bus4.sent) >= 6, (pl4.pace_result, len(bus4.sent)))
    print("\n%d ok, %d FAIL" % (oks, len(fails)))
    return 1 if fails else 0


MUTANTS = [
    ("interlock_bench.py", "play's wait spins only", 'wait="hybrid", spin_s=0.002)\n\n\ndef pace_record',
     'wait="spin", spin_s=0.002)\n\n\ndef pace_record'),
    ("interlock_bench.py", "play not from t0p", "                  t0=t0p, wait=", "                  wait="),
    ("interlock_bench.py", "play's refused send not recorded", "            sent.append((time.time(), ident, hexs, 0))\n", "            pass\n"),
    ("skip_method_bench.py", "the Player without its stop_flag", 'spin_s=0.002, stop=self.stop_flag)', "spin_s=0.002)"),
    ("skip_method_bench.py", "the Player's spin longer", 'wait="hybrid", spin_s=0.002, stop=self.stop_flag)',
     'wait="hybrid", spin_s=0.02, stop=self.stop_flag)'),
    ("skip_method_bench.py", "the skipped slot sent", "                st[\"skip_next_vcm\"] = False\n                return\n",
     "                st[\"skip_next_vcm\"] = False\n"),
    ("skip_method_bench.py", "no filler on a filler event", "            if ev[1]:\n                for _ in range(FILLER_FRAMES):",
     "            if False:\n                for _ in range(FILLER_FRAMES):"),
]


def mutants():
    import shutil
    import gi_paths
    if subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True).returncode != 0:
        print("ERROR    control: the unmutated tools fail this test")
        return 1
    print("PASS     control: the unmutated tools pass this test")
    base = gi_paths.scratch("mutants-pace_drivers")
    killed = errors = 0
    try:
        for n, (fname, name, old, new) in enumerate(MUTANTS, 1):
            src = open(os.path.join(HERE, fname), encoding="utf-8", newline="").read()
            if src.count(old) != 1:
                print("ERROR    m%d %s: edit matched %d times" % (n, name, src.count(old)))
                errors += 1
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d, exist_ok=True)
            for other in ("interlock_bench.py", "skip_method_bench.py"):
                shutil.copy2(os.path.join(HERE, other), d)
            with open(os.path.join(d, fname), "w", encoding="utf-8", newline="") as f:
                f.write(src.replace(old, new))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], capture_output=True, text=True,
                               env=dict(os.environ, PACE_DRIVERS_DIR=d, PYTHONDONTWRITEBYTECODE="1"))
            failed = [l for l in r.stdout.splitlines() if l.startswith("FAIL ")]
            dead = bool(failed) and "Traceback" not in r.stderr
            killed += dead
            print("%s m%d %s%s" % ("KILLED  " if dead else "SURVIVED", n, name,
                                   "  (%s)" % failed[0][:150] if failed else (r.stderr[-200:] if not dead else "")))
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d killed by a check, %d errors" % (killed, len(MUTANTS), errors))
    return 0 if killed == len(MUTANTS) and not errors else 1


if __name__ == "__main__":
    sys.exit(mutants() if sys.argv[1:] == ["--mutants"] else main())
