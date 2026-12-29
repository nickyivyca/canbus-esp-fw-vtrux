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
    return bytes((b0,)) + GC.le16(torque) + GC.speed(0) + bytes((counter & 15,))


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


def drive(seconds, answer=False, speed=None, gene=True, **kw):
    """The VCM and the inverter in closed loop, or the VCM on a fixed `speed`
    (rpm, DBC): ([(t, 0x051 data)] of the VCM, [(t, 0x644 B6)], the VCM)."""
    c = Clock()
    v = VCM(c, gen_command=GenCommand(**dict(dict(start_at=1.0), **kw)))
    g, out, status = Gene(c), [], []
    while c.now() < seconds:
        c.advance(0.01)
        v.step()
        v.emit()
        for f in v.ports["pt"].drain():
            if f.arb_id == 0x644:
                status.append((f.t, f.data[6]))
            if f.arb_id != 0x051:
                continue
            out.append((f.t, f.data))
            g.ports["pt"].deliver(f)
            if answer:
                g.ports["pt"].deliver(Frame(f.t + 0.0004, 0x051, cmd(0, f.data[5] + 1, 0x08)))
        g.step()
        g.emit()
        for f in g.ports["pt"].drain():
            if gene and speed is None:
                v.ports["pt"].deliver(f)
        if speed is not None:
            v.ports["pt"].deliver(Frame(c.now(), 0x054, (0x7FFF + speed).to_bytes(2, "little")))
    return out, status, v


def torque(d):
    return (d[1] | d[2] << 8) - 32768


def begins(frames, b0=0x0B):
    """when B0 comes to `b0`"""
    return [b[0] for a, b in zip(frames, frames[1:]) if b[1][0] == b0 != a[1][0]]


def t_status():
    """0x644 reads cranking from the request to the catch, or to B0 0x08 after
    a failed start; 0x617 never reads a fault. The inverter sends neither, even
    latched."""
    ok = True
    for answer in (False, True):
        f, st, v = drive(9.0, answer)
        on = [t for t, s in st if s == 0x90]
        end = (next(t for t, d in f if t > 1.1 and torque(d) == 0) if not answer
               else begins(f, 0x08)[0])
        ok = ok and len(on) > 50 and abs(on[0] - 1.0) < 0.02 and abs(on[-1] - end) < 0.02
    c = Clock()
    b7 = [x.data[7] for x in sent(VCM(c, gen_command=GenCommand(start_at=1.0)), c, [0.01] * 1200)
          if x.arb_id == 0x617]
    c = Clock()
    g = Gene(c, "last", latch_on_dup=True)
    for _ in range(2):
        g.ports["pt"].deliver(Frame(0.0, 0x051, cmd(0, 1)))
    ids = {x.arb_id for x in sent(g, c, [0.01] * 50)}
    return ok and len(b7) > 100 and set(b7) == {0xC8} and g.latched and ids == {0x054, 0x053}


def fault_run(answer, seconds=30.0, **kw):
    """[(t, id, data)] of the VCM in closed loop with the inverter, and the VCM"""
    c = Clock()
    v = VCM(c, gen_command=GenCommand(start_at=1.0, **kw))
    g, out = Gene(c), []
    while c.now() < seconds:
        c.advance(0.01)
        v.step()
        v.emit()
        for f in v.ports["pt"].drain():
            out.append((f.t, f.arb_id, bytes(f.data)))
            g.ports["pt"].deliver(f)
            if answer and f.arb_id == 0x051:
                g.ports["pt"].deliver(Frame(f.t + 0.0004, 0x051, cmd(0, f.data[5] + 1, 0x08)))
        g.step()
        g.emit()
        for f in g.ports["pt"].drain():
            v.ports["pt"].deliver(f)
    return out, v


def flag(frames):
    return [t for t, i, d in frames if i == 0x617 and d[7] == 0xCA]


def t_fault_flag():
    """0x617 B7 reads 0xCA from fault_at to fault_until, or for good. Until
    fault_at, and through a request that it falls in, no other byte changes."""
    ok = True
    plain, _v = fault_run(True, 12.0)
    for at, until, same in ((1.5, 5.0, 12.0), (2.0, None, 9.0), (7.0, 9.0, 12.0)):
        f, _v = fault_run(True, 12.0, fault_at=at, fault_until=until)
        want = [t for t, i, d in plain if i == 0x617 and at - 0.006 <= t < (until or 99) - 0.006]
        back = [(t, i, d[:7] + b"\xC8" if i == 0x617 else d) for t, i, d in f if t < same]
        ok = ok and len(want) > 15 and flag(f) == want and back == [x for x in plain if x[0] < same]
    return ok


def t_fault_wait():
    """No request while the flag is up; one as it goes down."""
    f, v = fault_run(True, 30.0, fault_at=5.0, fault_until=20.0)
    t = begins([(t, d) for t, i, d in f if i == 0x051])
    return len(t) == 3 and t[0] < 1.02 and abs(t[1] - 20.0) < 0.02 and v.failed_starts == 2


def t_fault_stop():
    """A fault with the engine running: B0 0x08 and no torque at once and for
    good, 0x644 at 0x90 for T (2.29 s at this peak, less a frame), the reference
    at 100 rpm meanwhile, then one more failed start on 0x5A0."""
    ok = True
    for at in (4.0, 12.0):              # before and under the load
        f, v = fault_run(False, 30.0, fault_at=at)
        c = [(t, d) for t, i, d in f if i == 0x051 and t > at - 0.5]
        off = next((t for t, d in c if d[0] == 0x08), 99.0)
        after = [(t, d) for t, d in c if t >= off]
        s90 = [t for t, i, d in f if i == 0x644 and d[6] == 0x90 and t > at - 0.5]
        ref = [t for t, d in after if d[3] | d[4] << 8 == 0x7FFF + 100]
        n = [(t, d[5]) for t, i, d in f if i == 0x5A0 and t > at - 0.5]
        up = next((t for t, k in n if k == 1), 99.0)
        ok = (ok and s90 and ref and abs(off - at) < 0.02 and torque(c[0][1]) != 0
              and all(d[0] == 0x08 and torque(d) == 0 for _t, d in after)
              and abs(s90[0] - off - 0.05) < 0.02 and abs(s90[-1] - s90[0] - 2.28) < 0.02
              and abs(ref[0] - s90[0] - 0.01) < 0.011 and abs(ref[-1] - s90[-1] - 0.01) < 0.011
              and 0 < up - s90[-1] < 0.12 and v.failed_starts == 1 and n[-1][1] == 1)
    return bool(ok)


def t_fault_range():
    """fault_until without a fault_at before it is refused."""
    for kw in (dict(fault_until=3.0), dict(fault_at=3.0, fault_until=3.0)):
        try:
            GenCommand(**kw)
            return False
        except ValueError:
            pass
    return True


def t_catch():
    """The inverter follows the VCM: the engine starts at the crank stage, not
    before it, in one request, and the generator is then loaded."""
    f, _s, v = drive(12.0)
    peak = [t for t, d in f if torque(d) == 1736]
    return (begins(f) == begins(f)[:1] and v.failed_starts == 0
            and abs(peak[0] - 1.69) < 0.02 and 0.05 < len(peak) * 0.01 < 0.30
            and torque(f[-1][1]) == -1200)


def t_retry():
    """Every command answered with zero: a request each 9.59 s, each one
    counted as failed."""
    f, _s, v = drive(31.0, answer=True)
    t = begins(f)
    return (len(t) == 4 and all(abs(b - a - 9.59) < 0.03 for a, b in zip(t, t[1:]))
            and v.output("failed_starts") == 3)


def t_give_up():
    """At 101 failed starts the VCM asks no more."""
    f, _s, v = drive(60.0, answer=True, failed_starts=99)
    return len(begins(f)) == 2 and v.failed_starts == 101


def counts(answer, seconds, **kw):
    """[(t, 0x5A0 data)] of the VCM, and its [(t, 0x051 data)]"""
    c = Clock()
    v = VCM(c, gen_command=GenCommand(**dict(dict(start_at=1.0), **kw)))
    g, out, own = Gene(c), [], []
    while c.now() < seconds:
        c.advance(0.01)
        v.step()
        v.emit()
        for f in v.ports["pt"].drain():
            if f.arb_id == 0x5A0:
                out.append((f.t, f.data))
            if f.arb_id == 0x051:
                own.append((f.t, f.data))
                g.ports["pt"].deliver(f)
                if answer:
                    g.ports["pt"].deliver(Frame(f.t + 0.0004, 0x051, cmd(0, f.data[5] + 1, 0x08)))
        g.step()
        g.emit()
        for f in g.ports["pt"].drain():
            v.ports["pt"].deliver(f)
    return out, own


def t_count_failed():
    """0x5A0 is DLC 8 at 10 Hz, and its B5 goes up by one within 0.1 s after B0
    of 0x051 goes back to 0x08."""
    x, own = counts(True, 26.0, failed_starts=88)
    gaps = [b[0] - a[0] for a, b in zip(x, x[1:])]
    ups = [(b[0], b[1][5]) for a, b in zip(x, x[1:]) if b[1][5] != a[1][5]]
    back = begins(own, 0x08)
    return (all(len(d) == 8 for _t, d in x) and max(gaps) < 0.1001 and min(gaps) > 0.0999
            and x[0][1][5] == 88 and [n for _t, n in ups] == [89, 90, 91]
            and all(0 <= t - b < 0.101 for (t, _n), b in zip(ups, back)))


def t_count_caught():
    """A start that catches leaves B5 as it was, and so does the stop."""
    x, _own = counts(False, 12.0, failed_starts=7, stop_at=9.0)
    seq = []
    for _t, d in x:
        if tuple(d[:3]) not in seq[-1:]:
            seq.append(tuple(d[:3]))
    return {d[5] for _t, d in x} == {7} and seq == [
        (2, 0, 0), (2, 0, 1), (6, 0, 2), (6, 0, 3), (6, 0, 5), (0, 0, 4), (0, 0, 0)]


def t_no_speed():
    """With no 0x054 on the bus, a start fails."""
    f, _s, v = drive(8.0, gene=False)
    return v.failed_starts == 1


def t_stop():
    """stop_at stops an engine that runs, and no request follows."""
    f, _s, _v = drive(20.0, stop_at=6.0)
    tail = [(t, d) for t, d in f if t > 6.6]
    return (begins(f, 0x08) and abs(begins(f, 0x08)[0] - 6.5) < 0.03
            and all(d[0] == 0x08 and torque(d) == 0 for _t, d in tail))


def t_start_off():
    """start=False: 0x051 is sent, and no request."""
    f, _s, _v = drive(20.0, start=False)
    return len(f) > 1900 and {(d[0], torque(d)) for _t, d in f} == {(0x08, 0)}


def t_peak_range():
    """A peak the truck never commanded is refused."""
    for p in (1599, 1843):
        try:
            GenCommand(peak=p)
            return False
        except ValueError:
            pass
    return GenCommand(peak=1600).s1_cmd == 280 and GenCommand(peak=1842).d2_cmd == 395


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


def t_speed():
    """0x054 reads 0x7FFF with the engine off, and 0x7FFF + 1400 at the
    placeholder's 1400 rpm."""
    c = Clock()
    g = Gene(c)
    raw = []
    for k in range(400):
        g.ports["pt"].deliver(Frame(c.now(), 0x051, cmd(1700 if k > 50 else 0, k)))
        c.advance(0.010)
        g.step()
        g.emit()
        raw += [f.data[0] | f.data[1] << 8 for f in g.ports["pt"].drain() if f.arb_id == 0x054]
    return set(raw[:50]) == {0x7FFF} and raw[-1] == 0x7FFF + 1400 and g.output("rpm") == 1400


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
    return all(mode_of(r, 0x0B) == ({3}, 0) and mode_of(r, 0x08) == ({0}, 0)
               and mode_of(r, 0x0B, 0x08) == ({0}, 0)
               and mode_of(r, 0x0B, 0x0B) == ({3}, 0)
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


def _count_low(self, t, _frame=GenCommand.count_frame):
    d = bytearray(_frame(self, t))
    d[5] = min(d[5], 89)
    return bytes(d)


def _count_all(self, t, _advance=GenCommand._advance):
    was = self.stage
    _advance(self, t)
    self.failed_starts += self.stage == "run" != was


def _fault_holds(self, t):
    return self.fault_at is not None and t >= self.fault_at


def _fault_breaks(self, t, _next=GenCommand._next_stage):
    return "idle" if self.faulty(t) and self.stage in ("s1", "p1", "d1") else _next(self, t)


def _fault_unseen(self, t, _next=GenCommand._next_stage, _faulty=GenCommand.faulty):
    GenCommand.faulty = lambda self, t: False
    try:
        return _next(self, t)
    finally:
        GenCommand.faulty = _faulty


def _no_refusal(self, fault_at=None, fault_until=None, _init=GenCommand.__init__, **kw):
    _init(self, **kw)


def _mode_of_engine(self):
    return G.MODE_ON if self.rpm > 0 else G.MODE_OFF


MUTANTS = [
    ("0x053 follows the engine", _attr(Gene, "mode", _mode_of_engine), "t_mode"),
    ("0x054 with a zero of 0x8000", _attr(G, "SPEED_ZERO", 0x8000), "t_speed"),
    ("0x053 of an unknown state", _attr(G, "STATE_ON", 0x08), "t_mode"),
    ("the generator command on by default", _attr(VCM, "__init__", _always_on), "t_default_off"),
    ("328 counts starts the engine", _attr(G, "CRANK_TORQUE", 150), "t_catch"),
    ("no catch", _attr(GenCommand, "hear", lambda self, data: None), "t_catch"),
    ("a retry at once", _attr(GC, "WAIT_S", 0.1), "t_retry"),
    ("the count not sent", _attr(GenCommand, "count_frame", lambda self, t: bytes(8)), "t_count_failed"),
    ("0x5A0 at 5 Hz", _attr(GC, "COUNT_EVERY", 20), "t_count_failed"),
    ("a count that stops at 89", _attr(GenCommand, "count_frame", _count_low), "t_count_failed"),
    ("B2 not moved by the load", _attr(GC, "LOADED", 3), "t_count_caught"),
    ("a caught start counted", _attr(GenCommand, "_advance", _count_all), "t_count_caught"),
    ("no give-up", _attr(GC, "GIVE_UP", 10 ** 6), "t_give_up"),
    ("a start is taken as caught", _attr(GC, "CAUGHT_RPM", -1), "t_no_speed"),
    ("stop_at not looked at", _attr(GenCommand, "_wanted", lambda self, t: t > 1.0), "t_stop"),
    ("start not looked at", _attr(GenCommand, "_wanted", lambda self, t: t > 1.0), "t_start_off"),
    ("no range", _attr(GC, "LEVELS", ((0,) + GC.LEVELS[0][1:], (9999,) + GC.LEVELS[-1][1:])), "t_peak_range"),
    ("the period", _attr(GC, "PERIOD_S", 0.0101), "t_grid"),
    ("no shortest gap", _attr(GC, "MIN_GAP_S", 1e-9), "t_no_burst"),
    ("a burst after a late pass", _attr(GenCommand, "due", _burst), "t_no_burst"),
    ("next_due without the command", _attr(VCM, "next_due", lambda self: self._slots.next_t), "t_next_due"),
    ("0x644 without the crank state", _attr(GC, "STAGES", {k: v[:2] + (0xF0,) for k, v in GC.STAGES.items()}), "t_status"),
    ("0x644 without the wait after a failure", _attr(GC, "STAGES", dict(GC.STAGES, held=(0x0B, 100, 0xF0))), "t_status"),
    ("a VCM fault", _attr(GC, "NO_FAULT", 0xCA), "t_status"),
    ("a fault that never shows", _attr(GC, "FAULT", 0xC8), "t_fault_flag"),
    ("a fault that never ends", _attr(GenCommand, "faulty", _fault_holds), "t_fault_flag"),
    ("a fault that breaks off a request", _attr(GenCommand, "_next_stage", _fault_breaks), "t_fault_flag"),
    ("a request while the flag is up", _attr(GenCommand, "_next_stage", _fault_unseen), "t_fault_wait"),
    ("a fault that stops nothing", _attr(GenCommand, "_next_stage", _fault_unseen), "t_fault_stop"),
    ("a fault's stop that ends late", _attr(GC, "CUT_S", 1.0), "t_fault_stop"),
    ("0x644 without the fault's stop", _attr(GC, "STAGES", dict(GC.STAGES, dropped=(0x08, 100, 0xF0))), "t_fault_stop"),
    ("the reference not at 100", _attr(GC, "STAGES", dict(GC.STAGES, dropped=(0x08, 0, 0x90))), "t_fault_stop"),
    ("B0 left on by a fault", _attr(GC, "STAGES", dict(GC.STAGES, cut=(0x0B, None, 0xF0))), "t_fault_stop"),
    ("fault_until not checked", _attr(GenCommand, "__init__", _no_refusal), "t_fault_range"),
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
