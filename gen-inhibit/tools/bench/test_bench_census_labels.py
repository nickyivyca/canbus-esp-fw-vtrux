"""Harness test for bench_census: an adapter's label must say what it does, and a census
counts through the pinned shared/bench census().

1. Labels (2026-10-09): the Kvaser Leaf Light v2 has no silent mode, so a census row
   that labels it "silent" describes a node that ACKs. This opens each adapter against
   a fake can.Bus that records the arguments, and requires the Kvaser to be opened in
   normal mode and labelled ACKING, and the PCAN listen-only. A label claiming silence
   for the Kvaser, or a Kvaser opened with driver_mode=False, fails.
2. The census (from 2026-12-04, the gen-inhibit reviewer's batch of 2026-12-03, group
   (b) item 7): shared_census() is vtrux_bench.census.census from the folder
   gi_core_pin checks; census() on a stand-in adapter counts its frames by id and its
   error frames apart, keeps the X2 ids' last payloads raw, hands each WiCAN diag page
   to the decoder (a stand-in gi_diag here) in the order received and keeps the last
   decode per id, clears them all when the decoder refuses a page, and shuts the bus
   down. --can-fail runs part 2 on mutants of bench_census.py and passes only if the
   unchanged copy passes and every mutant fails.

  python3.13 -B gen-inhibit/tools/bench/test_bench_census_labels.py [--can-fail]
"""
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import bench_census as BC                                       # noqa: E402
import gi_core_pin                                              # noqa: E402


class FakeBus:
    calls = []

    def __init__(self, **kw):
        FakeBus.calls.append(kw)


def part_labels():
    real = BC.can.Bus
    BC.can.Bus = FakeBus
    # The Kvaser opens through kvaser_bus (2026-11-12), whose bench guard refuses without the
    # lock: a fake kvaser_bus stands in, on the same FakeBus.
    fake_kb = types.ModuleType("kvaser_bus")
    fake_kb.kvaser_bus = lambda **kw: FakeBus(interface="kvaser", **kw)
    # the PCAN by its canctl role (2026-11-18): kvaser_bus.pcan_bus, faked the same way
    fake_kb.pcan_bus = lambda **kw: FakeBus(interface="pcan", via="pcan_bus", **kw)
    saved_kb = sys.modules.get("kvaser_bus")
    sys.modules["kvaser_bus"] = fake_kb
    fails = []
    try:
        _, label = BC.open_adapter("kvaser")
        kw = FakeBus.calls[-1]
        ok = kw.get("driver_mode") is True and "ACKING" in label and "silent (" not in label
        print("  %-4s kvaser: normal mode, labelled ACKING   %s %r" % ("ok" if ok else "FAIL", kw, label))
        if not ok:
            fails.append("kvaser")
        _, label = BC.open_adapter("pcan")
        kw = FakeBus.calls[-1]
        ok = (kw.get("state") == BC.can.BusState.PASSIVE and "listen-only" in label
              and kw.get("via") == "pcan_bus" and "channel" not in kw)
        print("  %-4s pcan: listen-only, by role (pcan_bus, no channel)  %r %r" % ("ok" if ok else "FAIL", kw, label))
        if not ok:
            fails.append("pcan")
    finally:
        BC.can.Bus = real
        if saved_kb is None:
            sys.modules.pop("kvaser_bus", None)
        else:
            sys.modules["kvaser_bus"] = saved_kb
    return fails


# ------------------------------------------------------------ 2

class Msg:
    def __init__(self, arb, data, t, err=False):
        self.arbitration_id, self.data, self.timestamp, self.is_error_frame = arb, bytes(data), t, err


class RecvBus:
    """Hands out its frames, one per recv, then nothing."""
    def __init__(self, frames):
        self.frames = list(frames)
        self.shut = False

    def recv(self, timeout=None):
        return self.frames.pop(0) if self.frames else None

    def shutdown(self):
        self.shut = True


FRAMES = [Msg(0x7F1, b"\x01", 1.0), Msg(0x7F4, b"\xaa", 1.1), Msg(0x123, b"", 1.2, err=True),
          Msg(0x7F1, b"\x02", 1.3), Msg(0x7F4, b"\xbb\xcc", 1.4), Msg(0x7F3, b"\x03", 1.5),
          Msg(0x100, b"\x00", 1.6)]


def fake_diag(refuse_at=None):
    """A stand-in gi_diag: Decoder.feed decodes a page to {"page": first byte} and records
    the order; with refuse_at, the feed of that page raises DiagError."""
    g = types.SimpleNamespace()

    class DiagError(Exception):
        pass

    class Undecodable:
        reason = "x"

    class Decoder:
        def __init__(self, schemas, ident):
            self.fed = []
            g.dec = self

        def feed(self, arb, data, t=None, decode_choices=True):
            self.fed.append((arb, data[0], t, decode_choices))
            if refuse_at is not None and data[0] == refuse_at:
                raise DiagError("schema 99 unknown")
            return {"page": data[0]}

        def summary(self):
            return {"pages": len(self.fed)}
    g.DiagError, g.Undecodable, g.Decoder = DiagError, Undecodable, Decoder
    return g


def check_census(mod):
    """Part 2 on the module mod (bench_census, or a mutant of it). -> failed names."""
    fails = []

    def chk(name, ok, detail=""):
        print("  %-4s %s%s" % ("ok" if ok else "FAIL", name, (" -- %s" % (detail,)) if detail else ""))
        if not ok:
            fails.append(name)
    shared = mod.shared_census()
    folder = gi_core_pin.check()["folder"]
    src = sys.modules[shared.__module__].__file__
    chk("shared_census() is vtrux_bench.census.census of the checked pin",
        shared.__name__ == "census" and shared.__module__ == "vtrux_bench.census"
        and os.path.realpath(src).startswith(os.path.realpath(folder) + os.sep), src)
    real_open, real_diag = mod.open_adapter, mod.gi_diag
    try:
        bus = RecvBus(FRAMES)
        mod.open_adapter = lambda name: (bus, "ACKING (stand-in)")
        mod.gi_diag = fake_diag()
        r = mod.census("gs_usb", 0.3, schemas="S", ident="I")
        dec = mod.gi_diag.dec
        chk("frames counted by id, error frames apart",
            r.get("frames") == 6 and r.get("error_frames") == 1
            and r.get("ids") == {"0x100": 1, "0x7F1": 2, "0x7F3": 1, "0x7F4": 2}, r)
        chk("the X2 ids' last payloads kept raw", r.get("x2_last_raw") == {"0x7F4": "bbcc"}, r.get("x2_last_raw"))
        chk("each WiCAN page decoded in the order received, with its time, choices off",
            dec.fed == [(0x7F1, 1, 1.0, False), (0x7F1, 2, 1.3, False), (0x7F3, 3, 1.5, False)], dec.fed)
        chk("the last decode per WiCAN id kept, and the decoder's summary",
            r.get("wican_last_decoded") == {"0x7F1": {"page": 2}, "0x7F3": {"page": 3}}
            and r.get("wican_decode") == {"pages": 3, "refused": None},
            (r.get("wican_last_decoded"), r.get("wican_decode")))
        chk("the bus is shut down, the mode and the seconds recorded",
            bus.shut and r.get("mode") == "ACKING (stand-in)" and r.get("seconds") == 0.3)
        bus = RecvBus(FRAMES)
        mod.gi_diag = fake_diag(refuse_at=2)
        r = mod.census("gs_usb", 0.3, schemas="S", ident="I")
        dec = mod.gi_diag.dec
        chk("a refused page: no page decoded after it, none kept, the refusal recorded",
            [f[1] for f in dec.fed] == [1, 2] and r.get("wican_last_decoded") == {}
            and r.get("wican_decode", {}).get("refused") == "DiagError: schema 99 unknown",
            (dec.fed, r.get("wican_last_decoded"), r.get("wican_decode")))
    finally:
        mod.open_adapter, mod.gi_diag = real_open, real_diag
    return fails


MUTANTS = [   # (name, old, new): bench_census.py text edits
    ("no on_frame: no page reaches the decoder", "count(bus, seconds, on_frame=on_frame)", "count(bus, seconds)"),
    ("error frames reported as the frame count", 'out["error_frames"] = c["error_frames"]', 'out["error_frames"] = c["frames"]'),
    ("X2 ids read from the id counts", 'c["last"][f].hex() for f in X2_IDS\n                          if f in c["last"]',
     'str(c["ids"][f]) for f in X2_IDS\n                          if f in c["ids"]'),
    ("pages decoded after a refusal", "WICAN_IDS or refused[0] is not None:", "WICAN_IDS:"),
    ("a refusal leaves the decoded pages", "    if refused[0]:\n        wican = {}\n", ""),
    ("the bus left open", "        bus.shutdown()\n    out[", "        pass\n    out["),
    ("decode with choices", "t=m.timestamp, decode_choices=False)", "t=m.timestamp)"),
]


def can_fail():
    src = open(os.path.join(HERE, "bench_census.py"), encoding="utf-8").read()

    def load(text):
        m = types.ModuleType("bench_census_mut")
        m.__file__ = os.path.join(HERE, "bench_census.py")
        exec(compile(text, m.__file__, "exec"), m.__dict__)
        return m
    print("control: the unchanged bench_census.py")
    control = check_census(load(src))
    killed = errors = 0
    for name, old, new in MUTANTS:
        if src.count(old) != 1:
            print("NOT APPLIED  %s: matched %d times" % (name, src.count(old)))
            errors += 1
            continue
        print("mutant: %s" % name)
        try:
            dead = bool(check_census(load(src.replace(old, new))))
        except Exception as e:
            print("  CRASHED %r (not a kill)" % (e,))
            dead = False
        killed += dead
        print("  -> %s" % ("KILLED" if dead else "SURVIVED"))
    print("\ncontrol %s; %d of %d killed, %d not applied"
          % ("passes" if not control else "FAILS %s" % control, killed, len(MUTANTS), errors))
    return 0 if not control and killed == len(MUTANTS) and not errors else 1


def main():
    if sys.argv[1:] == ["--can-fail"]:
        return can_fail()
    if sys.argv[1:]:
        print("usage: test_bench_census_labels.py [--can-fail]", file=sys.stderr)
        return 2
    print("1. labels")
    fails = part_labels()
    print("2. the census, through the pinned shared/bench census()")
    fails += check_census(BC)
    print("%s" % ("PASS" if not fails else "FAIL: %s" % fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
