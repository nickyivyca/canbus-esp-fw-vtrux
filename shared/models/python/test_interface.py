"""Tests of vtrux_models.interface and the truck's wiring.

    python3.13 -B shared/models/python/test_interface.py [--can-fail]

--can-fail breaks one part of the interface at a time; a named test must then
fail. Exit 0 pass, 1 fail.
"""

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vtrux_models import interface as I                     # noqa: E402
from vtrux_models.charger import Charger                    # noqa: E402
from vtrux_models.loads import loads as L                   # noqa: E402
from vtrux_models.truck import Truck                        # noqa: E402
from vtrux_models.vcm import vcm as V                       # noqa: E402
from vtrux_models.vcm import ChargeControl, GenCommand      # noqa: E402


class Source(I.Model):
    NAME = "source"
    PORTS = ("a",)
    OUTPUTS = {"level": I.Signal("V", "a level")}

    def __init__(self, clock):
        super().__init__(clock)
        self.level = 1.0
        self.dts = []
        self.slots = I.Cadence(0.1, 3, start=clock.now())

    def _on_step(self, t, dt):
        self.dts.append(dt)

    def _on_emit(self, t):
        for _slot in self.slots.due(t):
            self.send("a", 0x10, b"\x01")


class Sink(I.Model):
    NAME = "sink"
    PORTS = ("a",)
    INPUTS = {"level": I.Signal("V", "a level"),
              "spare": I.Signal("A", "not needed", 7.0)}

    def __init__(self, clock):
        super().__init__(clock)
        self.got = []

    def on_frame(self, port, frame):
        self.got.append((port, frame))


def refused(fn):
    try:
        fn()
    except I.InterfaceError:
        return True
    return False


def t_steps():
    """dt is the harness's own, exactly, and models share one time."""
    c = I.Clock()
    s = Source(c)
    for _ in range(5000):
        c.advance(0.01)
        s.step()
    s.step()                                # twice in one pass: no time passes
    late = Source(c)
    c.advance(0.5)
    c.advance(0.25)
    late.step()
    return (set(s.dts[:-1]) == {0.01} and s.dts[-1] == 0.0
            and abs(late.dts[0] - 0.75) < 1e-9
            and refused(lambda: c.advance(-1.0)))


def t_signals():
    """An input reads its source now; undriven, unknown and double-driven
    ones are refused."""
    c = I.Clock()
    s, k = Source(c), Sink(c)
    ok = k.undriven() == ["level"] and refused(lambda: k.inputs.level)
    ok = ok and k.inputs.spare == 7.0
    I.connect(s, "level", k)
    s.level = 2.5
    ok = ok and k.inputs.level == 2.5 and k.undriven() == []
    ok = ok and refused(lambda: k.set_input("level", 1.0))
    ok = ok and refused(lambda: I.connect(s, "level", k))
    ok = ok and refused(lambda: I.connect(s, "nothing", k, "spare"))
    ok = ok and refused(lambda: k.set_input("nothing", 1.0))
    ok = ok and refused(lambda: setattr(k.inputs, "spare", 1.0))
    k.set_input("spare", 3.0)
    return ok and k.inputs.spare == 3.0


def t_ports():
    """A frame reaches the model at once; a sent one is drained once, with
    the clock's time and its sender."""
    c = I.Clock()
    s, k = Source(c), Sink(c)
    c.advance(0.05)
    s.emit()
    out = s.ports["a"].drain()
    for f in out:
        k.ports["a"].deliver(f)
    return (out == [I.Frame(0.05, 0x10, b"\x01", False, "source")]
            and s.ports["a"].drain() == [] and k.got == [("a", out[0])])


def t_cadence():
    """One frame a slot, a late pass capped, and no backlog after it."""
    c = I.Cadence(0.1, 3)
    n = [len(list(c.due(t))) for t in (0.0, 0.05, 0.1, 0.31, 2.0, 2.05, 2.1)]
    return n == [1, 0, 1, 2, 3, 0, 1] and list(I.Cadence(1, 1, None).due(9)) == []


def t_host_clock():
    """tick() follows the host by scale, a gap capped; now() holds still."""
    host = [100.0]
    c = I.HostClock(scale=2.0, max_gap_s=0.5, source=lambda: host[0])
    host[0] += 0.1
    ok = c.now() == 0.0 and abs(c.tick() - 0.2) < 1e-9
    host[0] += 9.0
    return (ok and abs(c.tick() - 1.2) < 1e-9 and abs(c.now() - 1.2) < 1e-9
            and refused(lambda: I.HostClock(scale=0)))


def t_truck():
    """The assembled truck needs only the charger's current and its wake
    output, and charges from a connected charger. No signal carries what only another
    model knows (MODELS.md, "Signals"). The VCM reads the BMS's frames: it has the
    BMS's SoC and permission. The BMS does not follow the VCM's Low Power."""
    c = I.Clock()
    truck, chg = Truck(c), Charger(c)
    ok = all(m.undriven() == [] for m in truck.models + (chg,)
             if m is not truck.vcm) and truck.vcm.undriven() == ["evse_wake"]
    ok = ok and refused(truck.step)
    ok = ok and {"hvil_line", "bms_wake"} <= set(truck.vcm.OUTPUTS)
    # each input is a wire, or the load that a harness injects
    ok = ok and set(truck.vcm.INPUTS) == {"evse_wake", "load_throttle_pct",
                                          "load_ref_rpm"}
    ok = ok and set(truck.loads.INPUTS) == {"pack_v", "p12_w"}
    I.connect(chg, "evse_wake", truck.vcm)
    cc = truck.vcm.charge_control
    I.connect(truck.pack, "pack_v", chg)
    I.connect(chg, "delivered_current_a", truck.pack, "charger_current_a")
    cc.start()
    for _ in range(1500):
        c.advance(0.01)
        truck.step()
        truck.emit()
        for f in truck.drain():
            chg.ports["pt"].deliver(f)
        chg.step()
        chg.emit()
        for f in chg.ports["pt"].drain():
            truck.deliver(f)
    ok = ok and truck.pack.current_a > 10.0 and cc.chg_seen_12
    # the BMS's fine SoC, 0x411: bcm_soc still reads 50.0
    ok = ok and 0.02 < cc.bms_soc - 50.0 < 0.2 and cc.bms_chg_max == 300.0
    ok = ok and abs(cc.bms_soc - truck.pack.soc_pct) < 0.02
    ok = ok and truck.bms.chg_done == 0
    cc.mode = 3
    cc._burst(bytes((0, 1, 3, 0, 0, 0, 0, 0)))
    for _ in range(6):
        c.advance(0.01)
        truck.step()
        truck.emit()
    return ok and truck.bms.chg_done == 0 and len(truck.drain()) > 0


def vcm_ids(**kw):
    """The ids that a VCM sends in 1 s, with nothing driven but the wake."""
    c = I.Clock()
    vcm = V.VCM(c, **kw)
    if vcm.charge_control is not None:
        vcm.set_input("evse_wake", 1)
        vcm.charge_control.start()
    ids = set()
    for _ in range(100):
        c.advance(0.01)
        vcm.step()
        vcm.emit()
        ids |= {f.arb_id for f in vcm.ports["pt"].drain()}
    return ids


def t_vcm():
    """Each behaviour of the VCM has its own switch. Without the charge control
    the VCM needs nothing driven, sees no charger, and needs no cantools. With
    it, the charger's wake output must be driven."""
    evap, gen, charge = {0x649}, {0x051, 0x644, 0x617, 0x5A0}, {0x18EFC000}
    ok = vcm_ids() == evap and vcm_ids(gen_command=GenCommand()) == evap | gen
    ok = ok and vcm_ids(charge_control=ChargeControl()) == evap | charge
    ok = ok and vcm_ids(charge_control=ChargeControl(),
                        gen_command=GenCommand()) == evap | gen | charge
    bare = V.VCM(I.Clock(), gen_command=GenCommand())
    ok = ok and bare.undriven() == [] and bare.inputs.evse_wake == 0
    ok = ok and (bare.output("hvil_line"), bare.output("bms_wake")) == (1, 0)
    vcm = V.VCM(I.Clock(), charge_control=ChargeControl())
    ok = ok and vcm.undriven() == ["evse_wake"] and refused(vcm.step)
    return ok and subprocess.run([sys.executable, "-B", "-c", (
        "import sys; sys.path.insert(0, %r); sys.modules['cantools'] = None\n"
        "from vtrux_models import Clock\n"
        "from vtrux_models.vcm import GenCommand, VCM\n"
        "VCM(Clock(), gen_command=GenCommand()).step()")
        % os.path.dirname(os.path.abspath(__file__))]).returncode == 0


TESTS = [t_steps, t_signals, t_ports, t_cadence, t_host_clock, t_truck, t_vcm]


def _swap(obj, name, value):
    was = getattr(obj, name)
    setattr(obj, name, value)
    return lambda: setattr(obj, name, was)


def _late_catchup(self, t):
    while self.next_t is not None and t >= self.next_t:
        self.next_t += self.period
        yield 0


MUTANTS = [
    ("dt with rounding", "t_steps",
     lambda: _swap(I.Clock, "since", lambda self, t: self._t - t)),
    ("an undriven input reads None", "t_signals",
     lambda: _swap(I.Inputs, "__getattr__", lambda self, n: (
         self._read[n]() if n in self._read else self._spec[n].default))),
    ("a connected input can be set", "t_signals",
     lambda: _swap(I.Inputs, "_set", lambda self, n, v:
                   self._read.__setitem__(n, lambda: v))),
    ("drain keeps the frames", "t_ports",
     lambda: _swap(I.CanPort, "drain", lambda self: list(self._tx))),
    ("no catch-up limit", "t_cadence",
     lambda: _swap(I.Cadence, "due", _late_catchup)),
    ("a host gap is not capped", "t_host_clock",
     lambda: _swap(I.HostClock, "tick", lambda self: self.advance(
         (self._source() - self._last) * self.scale))),
    ("frames do not reach a model", "t_truck",
     lambda: _swap(I.CanPort, "deliver", lambda self, f: None)),
    ("the loads read the BMS's permission", "t_truck",
     lambda: _swap(L.Loads, "INPUTS", dict(
         L.Loads.INPUTS, chg_max=I.Signal("A", "", None)))),
    ("the charge control runs with no wake output driven", "t_vcm",
     lambda: _swap(V, "CHARGE_INPUTS", {})),
    ("the wake output has no default", "t_vcm",
     lambda: _swap(V.VCM, "INPUTS", dict(V.VCM.INPUTS, **V.CHARGE_INPUTS))),
]


def passes(test):
    try:
        return bool(test())
    except Exception as e:                  # a mutant may raise anything
        print("      %s raised %s: %s" % (test.__name__, type(e).__name__, e))
        return False


def main(argv):
    bad = 0
    if argv == ["--can-fail"]:
        by_name = {t.__name__: t for t in TESTS}
        for what, name, change in MUTANTS:
            undo = change()
            try:
                caught = not passes(by_name[name])
            finally:
                undo()
            print("%s  %s: %s" % ("ok  " if caught else "FAIL", what, name))
            bad += not caught
        print("RESULT: interface can-fail: %d of %d mutants caught"
              % (len(MUTANTS) - bad, len(MUTANTS)))
        return 1 if bad else 0
    if argv:
        print(__doc__)
        return 2
    for t in TESTS:
        ok = passes(t)
        print("%s  %s: %s" % ("ok  " if ok else "FAIL", t.__name__,
                              " ".join(t.__doc__.split())))
        bad += not ok
    print("RESULT: interface tests: %d of %d pass" % (len(TESTS) - bad, len(TESTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
