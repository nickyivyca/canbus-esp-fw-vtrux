"""Tests of fits.py, the check of the captures the models were fitted on. No
real capture: a small archive that the test makes itself (test_captures.py).

    python -B test_fits.py [--can-fail]

  committed     the committed fits.json files and fit_captures.json are
                complete, and name each other's captures
  named         a fit that names a capture with no pin is refused, and one
                that names none
  used          a pin that no fit names is refused
  extract_pin   an extract with one changed byte is refused, and one not there
  capture_pin   a capture with one changed frame, one frame less, or a log
                that is not in the archive is refused
  per_second    a second has the last value up to its end, by time and not by
                the order of the log; none before the first
  windows       the means of the frames' values are the extract's; a changed
                frame, another capture and a value sent late are each found, and
                a signal that no channel has is refused. Of two channels the one
                that matches is taken, and two halves make no match

--can-fail switches off each rule in turn. The test that guards it must then
fail. The unchanged tests must pass first.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import wire                               # noqa: E402
from vtrux_models.fidelity import captures as C             # noqa: E402
from vtrux_models.fidelity import fits as FIT               # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402
from vtrux_models.fidelity import test_captures as TC       # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402

START_US = 1772388000000000             # TC.text() starts at 10:00:00 UTC
T0 = START_US // 1000000
SENT = {"ibat": 0x410, "soc": 0x410, "idc": 0x18FFD7C0, "vdc": 0x18FFD7C0,
        "i12": 0x18FFD6B3}


def frame(arb, a=0.0, b=0.0):
    """One frame of the three ids: (pack current, SoC), (the charger's current
    as the DBC has it, voltage) or (the converter's current)."""
    if arb == 0x410:
        return wire.encode(wire.EPRI, arb, {"bcm_ibat": a, "bcm_soc": b}).hex()
    if arb == 0x18FFD7C0:
        return wire.encode(wire.BEL, arb, {"BELINV_hvBatteryCurrent": a,
                                           "BELINV_hvBatteryVoltage": b}).hex()
    return wire.encode(wire.EPRI, arb, {"DCDC_LV_Curr": a}).hex()


def charge(amps=10.0, late=70):
    """A log of 130 s with every anchor on channel 2: the pack current goes
    from amps to amps + 1 at `late` s, the rest is constant. Each is sent once
    and then at its change, as the logged data has it."""
    log = [(0, 2, i, "00" * 8) for i in sorted(C.PT_ANCHORS - {0x410, 0x18FFD7C0})]
    log += [(1, 2, 0x410, frame(0x410, amps, 50.0)),
            (2, 2, 0x18FFD7C0, frame(0x18FFD7C0, -12.0, 390.0)),
            (3, 2, 0x18FFD6B3, frame(0x18FFD6B3, 5.0)),
            (late * 10000, 2, 0x410, frame(0x410, amps + 1, 50.0)),
            (1300000, 2, 0x410, frame(0x410, amps + 1, 50.0))]
    return log


def row(t, ibat):
    return {"t": T0 + t, "ibat": ibat, "soc": 50.0, "idc": 12.0,
            "vdc": 390.0, "i12": 5.0}


ROWS = [row(0, 10.0), row(60, 10.0 + 50 / 60)]


def capture(log):
    return C.Capture("a", TC.recs_of(log, START_US))


class Folder:
    """A models folder with one model's fits.json, and a pins file."""

    def __init__(self, parts, caps):
        self.parts, self.caps = parts, caps

    def __enter__(self):
        self.run = C.scratch_run("models-fits-test")
        d = self.run.__enter__()
        os.makedirs(os.path.join(d, "pack"))
        with open(os.path.join(d, "pack", "fits.json"), "w") as f:
            json.dump({"parts": self.parts}, f)
        with open(os.path.join(d, "caps.json"), "w") as f:
            json.dump({"captures": self.caps}, f)
        return d, lambda: FIT.load(("pack",), d, os.path.join(d, "caps.json"))

    def __exit__(self, *exc):
        return self.run.__exit__(*exc)


PIN = {"frames": {"logs": ["canarchive://vtrux/a.log"], "bus": "all",
                  "ids": "410", "count": 1, "sha256": "0" * 64}}


def part(*names, **extracts):
    return {"captures": list(names), "extracts": extracts}


# --------------------------------------------------------------------------

def test_committed():
    fits, caps = FIT.load()
    assert set(fits) == {"pack", "loads", "charger", "bms"}
    for m, parts in fits.items():
        assert parts, m
        for p in parts.values():
            assert all(len(x) == 64 for x in p["extracts"].values()), m
    for n, c in caps.items():
        if "frames" in c:
            ids, bus = C.cover_of(c["frames"])
            assert bus is None and ids >= C.PT_ANCHORS | set(SENT.values()), n
            assert c["frames"]["count"] > 0, n


def test_named():
    with Folder({"x": part("a", "b")}, {"a": PIN}) as (_d, load):
        TC.refused(load, "pack", "no pin for b", by=REF.Refused)
    with Folder({"x": part()}, {}) as (_d, load):
        TC.refused(load, "names no capture", by=REF.Refused)
    with Folder({"x": part("a")}, {"a": {"frames": dict(PIN["frames"],
                                                       sha256="")}}) as (_d, load):
        TC.refused(load, "no sha256")


def test_used():
    with Folder({"x": part("a")}, {"a": PIN, "b": PIN}) as (_d, load):
        TC.refused(load, "no fit names it: b", by=REF.Refused)
    with Folder({"x": part("a")}, {"a": PIN}) as (_d, load):
        assert load() == ({"pack": {"x": part("a")}}, {"a": PIN})


def test_extract_pin():
    with C.scratch_run("models-fits-test") as d:
        p = os.path.join(d, "e.txt")
        with open(p, "w", newline="\n") as f:
            f.write("1.51\n")
        good = {"pack": {"x": part("a", **{"e.txt": REF.sha256_file(p)})}}
        assert FIT.check_extracts(good, d) == 1
        with open(p, "w", newline="\n") as f:
            f.write("1.52\n")
        TC.refused(lambda: FIT.check_extracts(good, d), "e.txt is not its pin",
                   by=REF.Refused)
        os.remove(p)
        TC.refused(lambda: FIT.check_extracts(good, d), "e.txt is missing",
                   by=REF.Refused)


def test_capture_pin():
    log = charge()
    good = TC.pin(TC.recs_of(log, START_US), "a")
    with TC.Archive(a=(log, START_US)):
        n, off, most, _s = FIT.check_one("a", good, ROWS)
        assert (n, off) == (len(log), {}) and max(most.values()) < 1e-9, (off, most)
        for bad in (charge(amps=10.025), log[:-1]):
            TC.refused(lambda: FIT.check_one("a", TC.pin(
                TC.recs_of(bad, START_US), "a"), None), "a: ", "not the pinned")
        TC.refused(lambda: FIT.check_one("b", TC.pin(b"", "b"), None), "b.log")


def test_per_second():
    log = [(9999, 2, 0x410, frame(0x410, 3.0)), (20000, 2, 0x410, frame(0x410, 5.0)),
           (15000, 2, 0x410, frame(0x410, 4.0)), (5000, 1, 0x410, frame(0x410, 9.0))]
    c = capture(log)
    assert FIT.per_second(c, 2, "ibat", T0 - 1, 5) == [None, 3.0, 4.0, 5.0, 5.0]


def test_windows():
    assert FIT.windows_off(capture(charge()), ROWS)[0] == {}
    off, most = FIT.windows_off(capture(charge(late=71)), ROWS)
    assert list(off) == ["ibat"] and off["ibat"][0][0] == T0 + 60, off
    assert abs(most["ibat"] - 1 / 60) < 1e-9, most
    off, _most = FIT.windows_off(capture(charge(amps=11.0)), ROWS)
    assert len(off["ibat"]) == 2 and list(off) == ["ibat"], off
    for field, arb in SENT.items():
        off, _m = FIT.windows_off(capture(charge()), [dict(
            ROWS[0], **{field: ROWS[0][field] + 0.1})])
        assert list(off) == [field], (field, off)
    gone = [x for x in charge() if x[2] != 0x18FFD6B3]
    TC.refused(lambda: FIT.windows_off(capture(gone), ROWS), "no channel has")
    late = [(1200000,) + x[1:] if x[2] == 0x18FFD6B3 else x for x in charge()]
    assert list(FIT.windows_off(capture(late), ROWS)[0]) == ["i12"]
    # the logger plugged in again: channel 2 for a while, then channel 5
    other = [(k, 5, i, d) for k, _b, i, d in charge()]
    both = sorted(charge(amps=11.0) + other)
    assert FIT.windows_off(capture(both), ROWS)[0] == {}
    split = [x for x in both if (x[0] < 600000) == (x[1] == 2)]
    assert FIT.windows_off(capture(split + [(1300001,) + x[1:] for x in other[-4:]]),
                           ROWS)[0]


TESTS = [test_committed, test_named, test_used, test_extract_pin,
         test_capture_pin, test_per_second, test_windows]


def _rule(rules, name):
    return (lambda: rules.__setitem__(name, False),
            lambda: rules.__setitem__(name, True), name)


def _field(name, value):
    old = FIT.WINDOWS_FIELDS[name]
    return (lambda: FIT.WINDOWS_FIELDS.__setitem__(name, value),
            lambda: FIT.WINDOWS_FIELDS.__setitem__(name, old),
            "%s from another signal" % name)


MUTANTS = [
    (_rule(FIT.RULES, "named"), test_named),
    (_rule(FIT.RULES, "used"), test_used),
    (_rule(FIT.RULES, "extract_pin"), test_extract_pin),
    (_rule(C.RULES, "frames_pin"), test_capture_pin),
    (_rule(FIT.RULES, "windows"), test_windows),
    (_field("idc", (0x18FFD7C0, wire.BEL, "BELINV_hvBatteryCurrent", 1)),
     test_windows),
    (_field("soc", (0x410, wire.EPRI, "bcm_ibat", 1)), test_windows),
]


def main():
    def one(i):
        return TC.outcome(TESTS[i])

    def mutant(i):
        (on, off, _name), t = MUTANTS[i]
        on()
        try:
            return TC.outcome(t)
        finally:
            off()

    failed = 0
    for t, o in zip(TESTS, pmap(one, len(TESTS))):
        print("%-5s %-20s %s" % ("ok" if o is None else "FAIL", t.__name__, o or ""))
        failed += o is not None
    if failed or "--can-fail" not in sys.argv[1:]:
        print("\n%d of %d passed" % (len(TESTS) - failed, len(TESTS)))
        return 1 if failed else 0
    caught = 0
    for ((_on, _off, name), _t), o in zip(MUTANTS, pmap(mutant, len(MUTANTS))):
        print("%-9s %-28s %s" % ("caught" if o else "SURVIVED", name,
                                 (o or "")[:110]))
        caught += o is not None
    print("\nRESULT: %d tests pass; %d of %d mutants caught"
          % (len(TESTS), caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main())
