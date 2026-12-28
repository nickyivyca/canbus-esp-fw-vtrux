"""Tests of gene/ and of the VCM's generator command.

    python3.13 -B shared/models/fidelity/test_gene.py [--can-fail]

--can-fail breaks one rule at a time; the named test must then fail. Exit 0
pass, 1 fail.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.gene import Gene                          # noqa: E402
from vtrux_models.gene import gene as G                     # noqa: E402
from vtrux_models.vcm import GenCommand, VCM                # noqa: E402
from vtrux_models.vcm import gen_command as GC              # noqa: E402

TRUCK_GAP_S = 0.00397           # held here, apart from the model's figure


def cmd(torque, counter, b0=0x0B):
    return bytes((b0,)) + GC.le16(torque) + GC.le16(-1) + bytes((counter & 15,))


def sent(model, clock, steps):
    out = []
    for dt in steps:
        clock.advance(dt)
        model.step()
        model.emit()
        out += model.ports["pt"].drain()
    return out


def t_default_off():
    """With no switch set, the VCM sends the evap flag and nothing else."""
    c = Clock()
    ids = {f.arb_id for f in sent(VCM(c), c, [0.01] * 3000)}
    return ids == {0x649}


def t_grid():
    """Passes up to 6 ms late keep the 10 ms grid; the counter runs on."""
    c = Clock()
    f = [x for x in sent(VCM(c, gen_command=GenCommand()), c, [0.006] * 5000)
         if x.arb_id == 0x051]
    return (abs(len(f) - 3000) <= 1 and all(
        b.data[5] == (a.data[5] + 1) & 15 for a, b in zip(f, f[1:])))


def t_no_burst():
    """After a late pass: one frame, and no gap under the truck's shortest."""
    c = Clock()
    v = VCM(c, gen_command=GenCommand())
    steps = ([0.001] * 57 + [0.0095] + [0.0001] * 200 + [0.055]) * 20
    t = [x.t for x in sent(v, c, steps) if x.arb_id == 0x051]
    return len(t) > 100 and min(b - a for a, b in zip(t, t[1:])) >= TRUCK_GAP_S


def t_next_due():
    """A harness that sleeps until next_due() sends every 0x051 on time."""
    c = Clock()
    v = VCM(c, gen_command=GenCommand())
    t = []
    for _ in range(200):
        c.advance(max(0.0, v.next_due() - c.now()) + 1e-6)
        v.step()
        v.emit()
        t += [f.t for f in v.ports["pt"].drain() if f.arb_id == 0x051]
    return len(t) > 100 and max(b - a for a, b in zip(t, t[1:])) < 0.0101


def t_receiver_name():
    """An unknown receiver is refused."""
    try:
        Gene(Clock(), receiver="newest")
    except ValueError:
        return True
    return False


def t_other_frames():
    """Another id, or a short 0x051, does not reach the inverter."""
    c = Clock()
    g = Gene(c, "last")
    g.ports["pt"].deliver(Frame(0.0, 0x052, cmd(500, 1)))
    g.ports["pt"].deliver(Frame(0.0, 0x051, cmd(500, 1)[:5]))
    return g.accepted == 0


def _attr(obj, name, value):
    def do():
        was = getattr(obj, name)
        setattr(obj, name, value)
        return lambda: setattr(obj, name, was)
    return do


def _always_on(self, clock, evap=False, gen_command=None, _init=VCM.__init__):
    _init(self, clock, evap, gen_command or GenCommand())


def _burst(self, t):
    if t < self.next_t:
        return None
    self.next_t += GC.PERIOD_S
    self.counter = (self.counter + 1) & 15
    return cmd(0, self.counter)


def _any(self, port, frame):
    self.accepted += 1


MUTANTS = [
    ("the generator command on by default", _attr(VCM, "__init__", _always_on), "t_default_off"),
    ("the period", _attr(GC, "PERIOD_S", 0.0101), "t_grid"),
    ("no shortest gap", _attr(GC, "MIN_GAP_S", 1e-9), "t_no_burst"),
    ("a burst after a late pass", _attr(GenCommand, "due", _burst), "t_no_burst"),
    ("next_due without the command", _attr(VCM, "next_due", lambda self: self._slots.next_t), "t_next_due"),
    ("every frame taken", _attr(Gene, "on_frame", _any), "t_other_frames"),
]


def main():
    tests = {k: v for k, v in globals().items() if k.startswith("t_")}
    bad = 0
    for name, fn in tests.items():
        ok = fn()
        bad += not ok
        print("%s  %s: %s" % ("ok  " if ok else "FAIL", name, (fn.__doc__ or "").split("\n")[0]))
    caught = 0
    if "--can-fail" in sys.argv[1:]:
        for what, change, name in MUTANTS:
            undo = change()
            try:
                hit = not tests[name]()
            finally:
                undo()
            caught += hit
            print("%s  %s: %s %s" % ("ok  " if hit else "FAIL", what, name,
                                     "fails" if hit else "still passes"))
        bad += len(MUTANTS) - caught
        print("can-fail: %d of %d mutants caught" % (caught, len(MUTANTS)))
    print("RESULT: gene tests: %s, %d tests" % ("FAIL" if bad else "PASS", len(tests)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
