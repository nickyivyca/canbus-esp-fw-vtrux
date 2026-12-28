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


def t_status():
    """0x644 reads cranking while torque is commanded, and only then; 0x617
    never reads a fault. The inverter sends neither, even latched."""
    c = Clock()
    f = sent(VCM(c, gen_command=GenCommand(start_at=1.0)), c, [0.01] * 1200)
    pairs = [(a.data, b.data[6]) for a, b in zip(f, f[1:]) if a.arb_id == 0x051]
    ok = len(pairs) > 1000 and all(
        (s == 0x90) == ((d[1] | d[2] << 8) > 0x8000) for d, s in pairs)
    b7 = [x.data[7] for x in f if x.arb_id == 0x617]
    c = Clock()
    g = Gene(c, "last", latch_on_dup=True)
    for _ in range(2):
        g.ports["pt"].deliver(Frame(0.0, 0x051, cmd(0, 1)))
    ids = {x.arb_id for x in sent(g, c, [0.01] * 50)}
    return (ok and any(s == 0x90 for _d, s in pairs) and len(b7) > 100
            and set(b7) == {0xC8} and g.latched and ids == {0x054, 0x053})


def latches(counters, receiver="counter"):
    c = Clock()
    g = Gene(c, receiver, latch_on_dup=True)
    for k in counters:
        g.ports["pt"].deliver(Frame(c.now(), 0x051, cmd(0, k)))
    return g.latched


def t_latch():
    """A repeated counter latches; a skipped one does not, with any
    receiver."""
    skip = [k for k in range(200) if k != 50]
    return all(latches([1, 2, 3, 3], r) and not latches(skip, r)
               for r in ("counter", "last", "per_frame"))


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


def torque_of(receiver, answered, seconds=2.0):
    """The inverter's mean torque when each command of 1000 counts is
    answered with zero 1 ms later. Its tick falls just after the answer."""
    c = Clock()
    g = Gene(c, receiver)
    k, total = 0, 0.0
    for _ in range(int(seconds * 100)):
        g.ports["pt"].deliver(Frame(c.now(), 0x051, cmd(1000, k)))
        if answered:
            g.ports["pt"].deliver(Frame(c.now() + 0.001, 0x051, cmd(0, k + 1, 0x08)))
        c.advance(0.010)
        g.step()
        total += g.torque
        k += 1
    return total / (seconds * 100)


def t_receivers():
    """Answered commands: `per_frame` still makes a little torque, `last` and
    `counter` none. Unanswered: all of them follow."""
    a = {r: torque_of(r, True) for r in ("counter", "last", "per_frame")}
    f = [torque_of(r, False) for r in a]
    return (a["last"] == 0 and a["counter"] < 10 and 20 < a["per_frame"] < 200
            and min(f) > 900)


def mode_of(receiver, vcm_b0, answer_b0=None):
    """The modes on 0x053 while the VCM commands torque with vcm_b0, answered
    1 ms later or not. The engine is off all the time."""
    c = Clock()
    g = Gene(c, receiver)
    out = set()
    for k in range(200):
        g.ports["pt"].deliver(Frame(c.now(), 0x051, cmd(100, k, vcm_b0)))
        if answer_b0 is not None:
            g.ports["pt"].deliver(Frame(c.now() + 0.001, 0x051, cmd(0, k + 1, answer_b0)))
        c.advance(0.010)
        g.step()
        g.emit()
        out |= {f.data[0] >> 4 & 7 for f in g.ports["pt"].drain() if f.arb_id == 0x053 and k > 20}
    return out, g.rpm


def t_mode():
    """0x053 follows the B0 of the frame that was taken, not the engine: the
    VCM's with no answers, the answer's with them, for each receiver."""
    return all(mode_of(r, 0x0B) == ({3}, -1) and mode_of(r, 0x08) == ({0}, -1)
               and mode_of(r, 0x0B, 0x08) == ({0}, -1)
               and mode_of(r, 0x0B, 0x0B) == ({3}, -1)
               for r in ("counter", "last", "per_frame"))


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
        return []
    self.next_t += GC.PERIOD_S
    self.counter = (self.counter + 1) & 15
    return [(0x051, cmd(0, self.counter))]


def _old_latch(self, port, frame, _on=Gene.on_frame):
    self.seen_counter = self.last_counter
    _on(self, port, frame)


def _lag_at_tick(self, t, _lag=Gene._lag):
    if t == self.clock.now():
        _lag(self, t)


def _any(self, port, frame):
    self.accepted += 1


def _mode_of_engine(self):
    return G.MODE_ON if self.rpm >= 0 else G.MODE_OFF


MUTANTS = [
    ("0x053 follows the engine", _attr(Gene, "mode", _mode_of_engine), "t_mode"),
    ("0x053 of an unknown state", _attr(G, "STATE_ON", 0x08), "t_mode"),
    ("the generator command on by default", _attr(VCM, "__init__", _always_on), "t_default_off"),
    ("the period", _attr(GC, "PERIOD_S", 0.0101), "t_grid"),
    ("no shortest gap", _attr(GC, "MIN_GAP_S", 1e-9), "t_no_burst"),
    ("a burst after a late pass", _attr(GenCommand, "due", _burst), "t_no_burst"),
    ("next_due without the command", _attr(VCM, "next_due", lambda self: self._slots.next_t), "t_next_due"),
    ("0x644 without the crank state", _attr(GC, "CRANKING", 0xF0), "t_status"),
    ("a VCM fault", _attr(GC, "NO_FAULT", 0xCA), "t_status"),
    ("the latch against the last frame taken", _attr(Gene, "on_frame", _old_latch), "t_latch"),
    ("per_frame acts at the tick only", _attr(G.Gene, "_lag", _lag_at_tick), "t_receivers"),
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
