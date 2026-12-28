"""The move check of gene/ and of the VCM's generator command: they behave as
gen-inhibit's bench_vehicle.py and models.py did at gen-inhibit/main 17ad4a56.

The old side is the old main() itself, read from git and run on virtual time:
its bus, its clock and its sleep are stand-ins here. The new side is VCM and
Gene on one Clock. Both get the same pass times and the same injected frames.
After every pass the frames sent must be the same, in order, byte for byte. At
the end the counts of accepted frames and the latch must be the same.

Then every receive rule of the old models.py and of receivers.py gets the same
random frames, and must give the same timeline and counts.

    python3.13 -B shared/models/fidelity/gene_move_check.py [--can-fail]

Exit 0 the same, 1 a difference (or a change not caught), 2 refused.

Not compared, because they are meant to differ:
  - 0x18EFC000, a filler frame of the rig, stays with the harness; and 0x649,
    which the VCM model always sends;
  - passes over 6 ms late: the old loop caught up in a burst, and the model
    drops the slots (MODELS.md). Every pass here is 0.5 to 5.5 ms after the
    last.
"""

import argparse
import contextlib
import importlib
import io
import os
import random
import re
import subprocess
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402
from vtrux_models.gene import Gene, receivers               # noqa: E402
from vtrux_models.vcm import GenCommand, VCM                # noqa: E402

OLD_COMMIT = "17ad4a56"             # gen-inhibit/main, 2026-12-28
OLD = "gen-inhibit/tools/"
CMD, FILLER, EVAP = 0x051, 0x18EFC000, 0x649


class Refused(Exception):
    pass


def old_source(name):
    r = subprocess.run(["git", "-C", HERE, "show",
                        "%s:%s%s" % (OLD_COMMIT, OLD, name)],
                       capture_output=True)
    if r.returncode:
        raise Refused(r.stderr.decode("utf-8", "replace").strip())
    return r.stdout.decode("utf-8")


# --------------------------------------------------------------------------
# what both sides are given
# --------------------------------------------------------------------------

class Injector(object):
    """Frames another node puts on the bus, made from the VCM's last 0x051.
    Each side has its own, with the same seed."""

    def __init__(self, kind, seed):
        self.kind = kind
        self.rng = random.Random(seed)

    def frames(self, sent):
        r, out = self.rng, []
        if self.kind == "none":
            return out
        if self.kind == "noise" and r.random() < 0.1:
            out += [(CMD, bytes(r.randrange(256) for _ in range(r.randrange(0, 6)))),
                    (0x123, bytes(8))]
        for arb, d in sent:
            if arb != CMD:
                continue
            if self.kind == "answer" or (self.kind == "gaps" and r.random() < 0.7):
                out.append((CMD, bytes((0x08, 0x00, 0x80, d[3], d[4], (d[5] + 1) & 15))))
            elif self.kind == "noise" and r.random() < 0.3:
                out.append((CMD, bytes((d[0], r.randrange(256), r.randrange(120, 136),
                                        d[3], d[4], r.randrange(16)))))
        return out


def pass_times(seed, until):
    rng, clock, out = random.Random(seed), Clock(), []
    while clock.now() < until:
        dt = rng.uniform(0.0005, 0.0055)
        clock.advance(dt)
        out.append((dt, clock.now()))
    return out


# --------------------------------------------------------------------------
# the two sides: -> ([frames of each pass], (accepted, latched))
# --------------------------------------------------------------------------

def old_side(source, sc, times):
    passes, inj = [], Injector(sc["inject"], sc["name"])

    class Bus(object):
        rx = []

        def recv(self, timeout=None):
            return self.rx.pop(0) if self.rx else None

        def send(self, m):
            passes[-1].append((m.arbitration_id, bytes(m.data)))

        def shutdown(self):
            pass
    bus = Bus()
    it = iter([0.0] + [t for _dt, t in times])

    def now():
        t = next(it, None)
        if t is None:
            raise KeyboardInterrupt        # main() ends its run on it
        if t:
            sent = passes[-1] if passes else []
            # the virtual bus gives a sender its own frames back
            back = sent + inj.frames(sent)
            bus.rx[:] = [Msg(a, d) for a, d in back]
            passes.append([])
        return t

    class Msg(object):
        def __init__(self, arbitration_id, data, is_extended_id=False, dlc=None):
            self.arbitration_id, self.data = arbitration_id, data

    stand_in = {"can": types.SimpleNamespace(Message=Msg),
                "gi_vbus": types.SimpleNamespace(open_bus=lambda *a, **k: bus)}
    was = {k: sys.modules.get(k) for k in stand_in}
    argv, path = sys.argv, list(sys.path)
    ns = {"__name__": "old_bench_vehicle", "__file__": os.path.join(HERE, "x.py")}
    out = io.StringIO()
    try:
        sys.modules.update(stand_in)
        exec(compile(source, "bench_vehicle.py", "exec"), ns)
        ns["_now"] = now
        ns["time"] = types.SimpleNamespace(sleep=lambda s: None)
        sys.argv = ["bench_vehicle.py", "--receiver", sc["receiver"],
                    "--start-at", str(sc["start_at"]), "--duration", "1e9",
                    "--gen-seconds", str(sc["gen_seconds"])]
        sys.argv += ["--latch-on-dup"] if sc["latch"] else []
        sys.argv += [] if sc["start"] else ["--no-start"]
        with contextlib.redirect_stdout(out):
            ns["main"]()
    finally:
        sys.argv, sys.path[:] = argv, path
        for k, v in was.items():
            sys.modules.pop(k, None) if v is None else sys.modules.update({k: v})
    a, latched = re.search(r"stopping\. accepted=(\d+) latched=(\w+)",
                           out.getvalue()).groups()
    return passes, (int(a), latched == "True")


def new_side(sc, times):
    clock = Clock()
    vcm = VCM(clock, gen_command=GenCommand(sc["start_at"], sc["gen_seconds"],
                                            sc["start"]))
    gene = Gene(clock, sc["receiver"], sc["latch"])
    inj, passes, sent = Injector(sc["inject"], sc["name"]), [], []
    for dt, _t in times:
        clock.advance(dt)
        for a, d in inj.frames(sent):
            gene.ports["pt"].deliver(Frame(clock.now(), a, d))
        vcm.step()
        vcm.emit()
        out = vcm.ports["pt"].drain()
        for f in out:
            gene.ports["pt"].deliver(f)
        gene.step()
        gene.emit()
        out += gene.ports["pt"].drain()
        sent = [(f.arb_id, f.data) for f in out]
        passes.append(sent)
    return passes, (gene.accepted, gene.latched)


SCENARIOS = [dict(name="%s-%s%s%s" % (rec, inj, "-latch" if latch else "",
                                      "" if start else "-nostart"),
                  receiver=rec, inject=inj, latch=latch, start=start,
                  start_at=1.5, gen_seconds=4.0, until=9.0)
             for rec in ("counter", "last", "per_frame")
             for inj, latch, start in (("none", False, True), ("answer", False, True),
                                       ("answer", True, True), ("gaps", False, True),
                                       ("noise", False, True), ("none", False, False))]


def run_rig(source, sc):
    """-> (the first difference or None, passes, frames compared)."""
    times = pass_times(sc["name"], sc["until"])
    (old, eo), (new, en) = old_side(source, sc, times), new_side(sc, times)
    if len(old) != len(new):
        return "%d passes against %d" % (len(old), len(new)), 0, 0
    n = 0
    for k, (a, b) in enumerate(zip(old, new)):
        a = [x for x in a if x[0] != FILLER]
        b = [x for x in b if x[0] != EVAP]
        if a != b:
            return "t=%.4f s: old %s, new %s" % (times[k][1], *(
                ["%03X#%s" % (i, d.hex()) for i, d in s] for s in (a, b))), k, n
        n += len(a)
    if eo != en:
        return "accepted, latched: old %s, new %s" % (eo, en), len(old), n
    return None, len(old), n


def run_rules(source):
    """The receive rules: old models.py against receivers.py."""
    M = types.ModuleType("old_models")
    exec(compile(source, "models.py", "exec"), M.__dict__)
    rng, n = random.Random(1), 0
    for tick in (0.010, 0.002):
        for i in range(60):
            t, c, stream = 0.0, 0, []
            for _ in range(400):
                t += rng.uniform(0.0003, 0.012)
                c = (c + rng.choice((1, 1, 1, 1, 0, 2, 9))) & 15
                stream.append((t, bytes((11, rng.randrange(256), rng.randrange(120, 136),
                                         255, 127, c)), rng.random() < 0.5))
            olds, news = M.all_models(tick), receivers.all_models(tick)
            if [m.name for m in olds] != [m.name for m in news]:
                return "all_models() gives other rules", i, n
            for a, b in zip(olds, news):
                for m in (a, b):
                    for f in stream:
                        m.deliver(*f)
                    m.finish(t + 0.05)
                da, db = vars(a), vars(b)
                if da != db:
                    return "stream %d, %s: %s differ" % (i, a.name, [
                        k for k in da if da[k] != db.get(k)]), i, n
                n += len(stream)
    return None, 120, n


# --------------------------------------------------------------------------
# can-fail
# --------------------------------------------------------------------------

def _set(module, name, value):
    m = importlib.import_module("vtrux_models." + module)
    return lambda: setattr(m, name, value)


def _method(module, cls, name, make):
    c = getattr(importlib.import_module("vtrux_models." + module), cls)
    return lambda: setattr(c, name, make(getattr(c, name)))


def _late(f):
    def on_step(self, t, dt):
        f(self, t - 0.001, dt)
    return on_step


MUTANTS = [
    ("the torque lag", "counter-none", _set("gene.gene", "TORQUE_LAG_S", 0.0201)),
    ("the crank threshold", "counter-none", _set("gene.gene", "CRANK_TORQUE", 320)),
    ("the crank time", "counter-none", _set("gene.gene", "CRANK_S", 0.32)),
    ("the slow frames' rate", "counter-none", _set("gene.gene", "SLOW_EVERY", 11)),
    ("the tick's time", "counter-none", _method("gene.gene", "Gene", "_on_step", _late)),
    ("the counter rule off", "counter-answer", _method(
        "gene.gene", "Gene", "on_frame", lambda f: lambda self, p, fr: (
            setattr(self, "receiver", "last"), f(self, p, fr))[1])),
    ("the latch off", "counter-answer-latch", _method(
        "gene.gene", "Gene", "on_frame", lambda f: lambda self, p, fr: (
            setattr(self, "latch_on_dup", False), f(self, p, fr))[1])),
    ("the crank command", "last-none", _set("vcm.gen_command", "CRANK_CMD", 329)),
    ("the crank command's length", "last-none", _set("vcm.gen_command", "CRANK_S", 1.02)),
    ("the load", "last-none", _set("vcm.gen_command", "LOAD_CMD", -1201)),
    ("the shortest gap", "last-none", _set("vcm.gen_command", "MIN_GAP_S", 0.0060)),
    ("the start switch", "counter-none-nostart", _method(
        "vcm.gen_command", "GenCommand", "command", lambda f: lambda self, el: (
            setattr(self, "start", True), f(self, el))[1])),
    ("a receive rule's counter step", None, _set("gene.receivers", "COUNTER_MOD", 15)),
    ("a receive rule's torque", None, _set(
        "gene.receivers", "torque_of", lambda p: ((p[2] << 8) | p[1]) - 32767)),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--can-fail", action="store_true")
    a = ap.parse_args(argv)
    try:
        rig, rules = old_source("bench_vehicle.py"), old_source("models.py")
    except Refused as e:
        print("REFUSED: %s" % e)
        return 2
    names = {s["name"]: s for s in SCENARIOS}

    def one(name):
        return run_rules(rules) if name is None else run_rig(rig, names[name])
    bad = 0
    if a.can_fail:
        def mutant(i):
            MUTANTS[i][2]()                 # in a child of its own
            return one(MUTANTS[i][1])[0]
        if not hasattr(os, "fork"):
            print("REFUSED: --can-fail needs fork")
            return 2
        for (what, scen, _c), diff in zip(MUTANTS, pmap(mutant, len(MUTANTS))):
            print("%s  %s changed (%s): %s" % ("ok  " if diff else "FAIL", what,
                                               scen or "the rules",
                                               diff[:150] if diff else "no difference found"))
            bad += not diff
        print("RESULT: gene move check can-fail: %d of %d changes caught"
              % (len(MUTANTS) - bad, len(MUTANTS)))
        return 1 if bad else 0
    todo = [None] + list(names)
    for name, (diff, k, n) in zip(todo, pmap(lambda i: one(todo[i]), len(todo))):
        print("%s  %s: %d %s, %d frames%s" % (
            "FAIL" if diff else "ok  ", name or "the receive rules", k,
            "passes" if name else "streams", n, " -- " + diff if diff else ", the same"))
        bad += bool(diff)
    print("RESULT: gene move check against %s: %s, %d of %d runs the same"
          % (OLD_COMMIT, "FAIL" if bad else "PASS", len(todo) - bad, len(todo)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
