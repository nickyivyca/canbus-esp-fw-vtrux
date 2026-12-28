"""The move check: the models of shared/models/ behave as the charge-interposer's
simulators did before the move (charge-interposer reviewer's batch,
2026-12-28: "the move keeps behaviour unchanged").

It takes the old simulators from git, at OLD_COMMIT, into a scratch folder,
and runs them beside the new models: a truck and a charger in closed loop,
each side on its own frames. Both sides get the same steps, which are
irregular and include gaps long enough to reach the catch-up limits. The old
side's passes are the ones of vehicle_sim.run_model and charger_sim.main, with
the buses taken out.

After every pass it compares, between the two sides:
  - the frames sent, by CAN id, byte for byte and in order;
  - the pack voltage, the pack current, the charger's delivered current and
    the VCU's setpoint, as exact floats;
  - the log lines, word for word (the harness reads them).

    PYTHONPATH=shared/models/python python3.13 -B \\
        shared/models/fidelity/move_check.py [--can-fail] [--only NAME]

--can-fail changes one figure or rule of the new models at a time and must
find a difference each time. Exit 0 the same, 1 a difference (or a change not
caught), 2 refused.

The models were changed on purpose after the move, so no session here enters
what changed:
  - a start at 80 % or more with evap pending (AC, the charge-interposer
    reviewer's ruling, 2026-12-28). "ceiling" and "recommand" started at 83 %
    and 80.2 % until then, and now reach the ceiling from just below it;
  - HVIL after a charger's stop (the BMS's delay by shutdownSource, the
    charge-interposer reviewer's ruling, 2026-12-28). The two "charger-fault"
    sessions ran to 40 s until then, and now end before the VCU's flow drop.

The order of 0x649 against 0x18EFC000 inside one late pass is not compared:
the old loop sent them in pairs, and the VCM is a model of its own now.
"""

import argparse
import importlib
import io
import logging
import os
import random
import subprocess
import sys
import tarfile

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(SHARED, "models", "python"),
           os.path.join(SHARED, "bench")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from vtrux_bench import scratch                             # noqa: E402
from vtrux_models import Clock                              # noqa: E402
from vtrux_models import wire as P                          # noqa: E402
from vtrux_models.charger import Charger                    # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402
from vtrux_models.truck import Truck                        # noqa: E402

OLD_COMMIT = "2571fc555539"         # charge-interposer/main, 2026-12-28
OLD_FOLDER = "charge-interposer"
PHYS_PERIOD = 0.020


class Refused(Exception):
    pass


# --------------------------------------------------------------------------
# the old simulators
# --------------------------------------------------------------------------

def old_modules(work):
    """vehicle_sim, charger_sim and pack as they were at OLD_COMMIT."""
    r = subprocess.run(["git", "-C", os.path.dirname(SHARED), "archive",
                        OLD_COMMIT, OLD_FOLDER],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode:
        raise Refused("git archive %s: %s" % (
            OLD_COMMIT, r.stderr.decode("utf-8", "replace").strip()))
    with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
        tar.extractall(work, filter="data")
    sys.path.insert(0, os.path.join(work, OLD_FOLDER))
    mods = [importlib.import_module(n)
            for n in ("vehicle_sim", "charger_sim", "pack")]
    for m in mods:
        if not os.path.abspath(m.__file__).startswith(work + os.sep):
            raise Refused("%s came from %s, not from %s"
                          % (m.__name__, m.__file__, OLD_COMMIT))
    return mods


class Lines(logging.Handler):
    """The log lines of one side."""

    def __init__(self, *names):
        super().__init__()
        self.lines = []
        for n in names:
            lg = logging.getLogger(n)
            lg.setLevel(logging.INFO)
            lg.propagate = False
            lg.addHandler(self)

    def emit(self, record):
        self.lines.append(record.getMessage())

    def take(self):
        out, self.lines = self.lines, []
        return out


class OldSide(object):
    def __init__(self, mods, sc):
        self.VS, self.CS, packmod = mods
        VS = self.VS
        self.pk = packmod.Pack(**sc.pack)
        self.vcu = VS.VCU(evap=sc.evap, start_soc=sc.pack["soc_pct"], **sc.vcu)
        self.vcu.no_standby = sc.no_standby
        self.vcu.restart_on_replug = sc.restart_on_replug
        self.bms = VS.BMS(self.pk, **sc.bms)
        self.aux = VS.AuxSchedule(sc.p12_w, list(sc.steps))
        self.c = self.CS.Charger(**sc.charger)
        for k, v in sc.charger_attrs.items():
            setattr(self.c, k, v)
        self.t = 0.0
        self.charger_i = 0.0
        self.next_cmd = self.next_bms = self.next_fast = self.next_slow = 0.0
        self.silent = False
        self.vcu.start(0.0)

    def truck_pass(self, dt, between):
        VS, pk, vcu, bms = self.VS, self.pk, self.vcu, self.bms
        self.t += dt
        t = self.t
        p12_now, lines = self.aux.update(t, bms.chg_max)
        aux_now = VS.hv_draw_a(p12_now, pk.pack_v)
        for line in lines:
            VS.log.info(line)
        pk.step(dt, (self.charger_i - aux_now) if bms.contactors_closed else 0.0)
        bms.update(t, vcu)
        vcu.update(t, dt, pk.soc_pct, bms.chg_max, pk.spread_mv, pk.vmin)
        between(self)
        if vcu.consume_restart():
            bms.restart()
        out = []
        n = 0
        while t >= self.next_cmd and n < VS.MAX_CATCHUP:
            out.append((P.CMD_ID, bytes(vcu.next_frame(pk.soc_pct))))
            out.append((0x649, bytes(vcu.evap_frame())))
            self.next_cmd += VS.ROTATION_PERIOD
            n += 1
        if n >= VS.MAX_CATCHUP:
            self.next_cmd = t + VS.ROTATION_PERIOD
        n = 0
        while t >= self.next_bms and n < VS.MAX_CATCHUP:
            out += [(a, bytes(d)) for a, d in bms.frames().items()]
            self.next_bms += 0.100
            n += 1
        if n >= VS.MAX_CATCHUP:
            self.next_bms = t + 0.100
        return out

    def command(self, data):
        self.c.on_command(data, self.t)

    def charger_pass(self, dt, after):
        c, t = self.c, self.t
        c.pack_v = self.pk.pack_v
        c.update(dt, t)
        after(self)
        out = []
        n = 0
        while t >= self.next_fast and n < self.CS.MAX_CATCHUP:
            if not self.silent:
                out += [(a, bytes(d)) for a, d in c.frames().items()]
            self.next_fast += 0.100
            n += 1
        if n >= self.CS.MAX_CATCHUP:
            self.next_fast = t + 0.100
        n = 0
        while t >= self.next_slow and n < 2:
            if not self.silent:
                out += [(a, bytes(d)) for a, d in c.slow_frames().items()]
            self.next_slow += 0.900
            n += 1
        if n >= 2:
            self.next_slow = t + 0.900
        self.charger_i = self.CS.delivered_a(c.current)
        return out

    def status(self, data):
        d = P.decode(P.BEL, 0x18FFD4C0, data)
        if d.get("BELINV_state") is not None:
            self.vcu.on_charger(self.t, int(d["BELINV_state"]),
                                int(d["BELINV_shutdownSource"]),
                                int(d["BELINV_vehicleConnected"]))

    def view(self):
        return (self.pk.pack_v, self.pk.current_a, self.charger_i, self.vcu.ilim)


# --------------------------------------------------------------------------
# the new models
# --------------------------------------------------------------------------

class NewSide(object):
    def __init__(self, sc):
        self.clock = Clock()
        self.truck = Truck(self.clock, evap=sc.evap, pack=sc.pack, vcu=sc.vcu,
                           bms=sc.bms, loads=dict(p12_w=sc.p12_w, steps=sc.steps))
        self.vcu = self.truck.vcu
        self.vcu.no_standby = sc.no_standby
        self.vcu.restart_on_replug = sc.restart_on_replug
        self.c = Charger(self.clock, **sc.charger)
        for k, v in sc.charger_attrs.items():
            setattr(self.c, k, v)
        self.truck.pack.set_input("charger_current_a", 0.0)
        self.vcu.start()

    @property
    def t(self):
        return self.clock.now()

    @property
    def silent(self):
        return self.c.silent

    @silent.setter
    def silent(self, on):
        self.c.silent = on

    def truck_pass(self, dt, between):
        self.clock.advance(dt)
        self.truck.step()
        between(self)
        self.truck.emit()
        return [(f.arb_id, f.data) for f in self.truck.drain()]

    def command(self, data):
        from vtrux_models import Frame
        self.c.ports["pt"].deliver(Frame(self.t, P.CMD_ID, data, True))

    def charger_pass(self, dt, after):
        self.c.set_input("pack_v", self.truck.pack.pack_v)
        self.c.step()
        after(self)
        self.c.emit()
        self.truck.pack.set_input("charger_current_a", self.c.delivered_current_a)
        return [(f.arb_id, f.data) for f in self.c.ports["pt"].drain()]

    def status(self, data):
        from vtrux_models import Frame
        self.truck.deliver(Frame(self.t, 0x18FFD4C0, data, True))

    def view(self):
        return (self.truck.pack.pack_v, self.truck.pack.current_a,
                self.c.delivered_current_a, self.vcu.ilim)


# --------------------------------------------------------------------------
# scenarios
# --------------------------------------------------------------------------

class Scenario(object):
    """One session. `acts` is [(t, where, fn(side))]: where "truck" runs
    between the truck's step and its frames, "charger" between the
    charger's."""

    def __init__(self, name, until_s, pack=None, evap=False, vcu=None, bms=None,
                 charger=None, charger_attrs=None, p12_w=54.0, steps=(),
                 acts=(), no_standby=False, restart_on_replug=False,
                 step_ms=(4.0, 16.0)):
        self.name = name
        self.until_s = until_s
        self.pack = dict(pack or {})
        self.pack.setdefault("soc_pct", 50.0)
        self.evap = evap
        self.vcu = dict(vcu or {})
        self.bms = dict(bms or {})
        self.charger = dict(charger or {})
        self.charger_attrs = dict(charger_attrs or {})
        self.p12_w = p12_w
        self.steps = tuple(steps)
        self.acts = tuple(acts)
        self.no_standby = no_standby
        self.restart_on_replug = restart_on_replug
        self.step_ms = step_ms


def unplug(s):
    s.c.unplug(s.t)


def replug(s):
    s.c.replug(s.t)


def fault(kind):
    return lambda s: s.c.inject_fault(kind, s.t)


def stop11(s):
    s.c.stop11_t = s.t


def silence(s):
    s.silent = True


def recommand(s):
    s.vcu.recommand_charger(s.t)


SCENARIOS = [
    Scenario("replug", 90.0, restart_on_replug=True, acts=[
        (30.0, "charger", unplug), (45.0, "charger", replug),
        (80.0, "charger", unplug)]),
    Scenario("transient", 100.0, vcu=dict(startup_transient=True), acts=[
        (90.0, "charger", unplug)]),
    Scenario("evap-hold", 420.0, pack=dict(soc_pct=79.9), evap=True,
             acts=[(400.0, "charger", unplug)]),
    Scenario("evap-walk", 260.0, pack=dict(soc_pct=79.95, seed=3), evap=True,
             vcu=dict(hold_dither=False, cutoff_ilim_delay=60.0, hold_max_s=180.0),
             bms=dict(stale_wake=False, reset_on_pull=False)),
    Scenario("ceiling", 60.0, pack=dict(soc_pct=79.98), evap=True,
             acts=[(50.0, "charger", unplug)]),
    Scenario("recommand", 60.0, pack=dict(soc_pct=79.98), evap=True,
             acts=[(20.0, "truck", recommand)]),
    Scenario("top-of-charge", 4200.0, step_ms=(40.0, 160.0),
             pack=dict(soc_pct=98.0, imbalance_pct=0.8, outlier_cell=7,
                       outlier_pct=-1.0),
             p12_w=266.0, steps=[(120.0, 60.0), (60.0, 136.0)],
             acts=[(4100.0, "charger", unplug)]),
    Scenario("hvil-early", 40.0, bms=dict(hvil_early=True),
             acts=[(20.0, "charger", unplug)]),
    Scenario("no-standby", 60.0, no_standby=True,
             acts=[(20.0, "charger", unplug), (40.0, "charger", replug)]),
    Scenario("charger-fault", 20.7, acts=[(20.0, "charger", fault("inverter"))]),
    Scenario("charger-fault-late-flag", 20.4,
             charger_attrs=dict(fault_flag_lead_s=-0.3, pilot_start_min=3),
             acts=[(20.0, "charger", fault("over_temp"))]),
    Scenario("stop11", 120.0, acts=[(15.0, "charger", stop11)]),
    Scenario("silent", 40.0, acts=[(20.0, "charger", silence)]),
    Scenario("evse-16a", 60.0, charger=dict(pilot_duty=26.0, evse_a=8.0),
             pack=dict(balance_model="absolute")),
    Scenario("stuck-chg-max", 600.0, pack=dict(soc_pct=99.6),
             bms=dict(stuck_chg_max=300.0, wake_soc_s=20.0), step_ms=(20.0, 80.0)),
] + [Scenario("bms-" + kind, 40.0, bms=dict(fault_at=20.0, fault_kind=kind))
     for kind in ("overvolt", "alarm", "epo", "contactor", "hvil")]


def step_list(sc):
    """The scenario's steps: irregular, one in 300 a gap of 0.2 to 1.5 s."""
    rng = random.Random(sc.name)
    t, out = 0.0, []
    while t < sc.until_s:
        dt = (rng.uniform(0.2, 1.5) if rng.random() < 1 / 300.0
              else rng.uniform(*sc.step_ms) / 1000.0)
        t += dt
        out.append(dt)
    return out


def by_id(frames):
    out = {}
    for a, d in frames:
        out.setdefault(a, []).append(d)
    return out


def run(mods, sc, old_log, new_log):
    """-> (the first difference or None, passes, frames compared)."""
    old, new = OldSide(mods, sc), NewSide(sc)
    old_log.take(), new_log.take()
    acts = sorted(sc.acts, key=lambda a: a[0])
    n_fr = 0
    for k, dt in enumerate(step_list(sc)):
        due = [a for a in acts if old.t + dt >= a[0]]
        acts = acts[len(due):]
        res = []
        for s in (old, new):
            def do(where):
                return lambda side: [fn(side) for _t, w, fn in due if w == where]
            tx = s.truck_pass(dt, do("truck"))
            for a, d in tx:
                if a == P.CMD_ID:
                    s.command(d)
            cx = s.charger_pass(dt, do("charger"))
            for a, d in cx:
                if a == 0x18FFD4C0 and d[0] == 0:
                    s.status(d)
            res.append((by_id(tx + cx), s.view()))
        where = "%s, pass %d, t=%.3f s" % (sc.name, k, old.t)
        (fo, vo), (fn_, vn) = res
        for a in sorted(set(fo) | set(fn_)):
            if fo.get(a) != fn_.get(a):
                return ("%s: 0x%X old %s, new %s" % (
                    where, a, [d.hex() for d in fo.get(a, [])],
                    [d.hex() for d in fn_.get(a, [])]), k, n_fr)
        if vo != vn:
            return ("%s: (pack V, pack A, delivered A, setpoint A) old %r, "
                    "new %r" % (where, vo, vn), k, n_fr)
        lo, ln = old_log.take(), new_log.take()
        if lo != ln:
            return "%s: log old %r, new %r" % (where, lo, ln), k, n_fr
        n_fr += sum(len(v) for v in fo.values())
    return None, k + 1, n_fr


# --------------------------------------------------------------------------
# can-fail
# --------------------------------------------------------------------------

def _set(module, name, value):
    """A change of one module constant, and its undo."""
    def do():
        m = importlib.import_module("vtrux_models." + module)
        was = getattr(m, name)
        setattr(m, name, value)
        return lambda: setattr(m, name, was)
    return do


def _method(module, cls, name, make):
    def do():
        c = getattr(importlib.import_module("vtrux_models." + module), cls)
        was = getattr(c, name)
        setattr(c, name, make(was))
        return lambda: setattr(c, name, was)
    return do


MUTANTS = [
    ("the pack's cell resistance", "replug",
     _method("pack.pack", "Pack", "integrate",
             lambda f: lambda self, dt, i: f(self, dt, i * 1.0001))),
    ("the loads' gain", "replug", _set("loads.loads", "P12_GAIN", 1.513)),
    ("the BMS's EPO delay after the hold", "ceiling",
     _set("bms.bms", "EPO_AFTER_STANDBY_HOLD", 0.13)),
    ("the BMS's reset time", "replug", _set("bms.bms", "RESET_AFTER_DROP_S", 1.7)),
    ("the BMS's stale wake SoC", "replug", _set("bms.bms", "WAKE_SOC_S", 1.2)),
    ("the BMS follows no restart", "replug",
     _method("bms.bms", "BMS", "_follow_restart", lambda f: lambda self: None)),
    ("the chg_max tail", "top-of-charge",
     _set("bms.bms", "CHGMAX_TAIL_A_PER_PCT", 6.1)),
    ("the VCU's flow-drop delay", "charger-fault",
     _set("vcu.vcu", "REACT_BY_SOURCE", {11: 0.95, 3: 0.55, 14: 2.9, 4: 0.15})),
    ("the VCU's ramp start", "evap-hold", _set("vcu.vcu", "HOLD_RAMP_START_S", 159.6)),
    ("the VCU's transient delay", "transient",
     _set("vcu.vcu", "TRANSIENT_DELAY_S", 3.18)),
    ("the VCM's flag", "evap-hold",
     _method("vcm.vcm", "VCM", "evap_frame", lambda f: lambda self: bytes(8))),
    ("the charger's delivered current", "replug", _set("charger.charger", "ERR_OFF", 1.52)),
    ("the charger's slow catch-up", "replug", _method(
        "charger.charger", "Charger", "_on_emit",
        lambda f: lambda self, t: (setattr(self._slow, "max_catchup", 3), f(self, t)))),
    ("the VCU's catch-up", "replug", _method(
        "vcu.vcu", "VCU", "_on_emit",
        lambda f: lambda self, t: (setattr(self._slots, "max_catchup", 30), f(self, t)))),
    ("silence", "silent", _method(
        "charger.charger", "Charger", "_on_emit",
        lambda f: lambda self, t: (setattr(self, "silent", False), f(self, t)))),
    ("a log line", "charger-fault", _method(
        "vcu.vcu", "VCU", "_drop_flow",
        lambda f: lambda self, t, mode, why: f(self, t, mode, why + "."))),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--can-fail", action="store_true")
    ap.add_argument("--only", choices=[s.name for s in SCENARIOS])
    a = ap.parse_args(argv)
    logging.lastResort = None
    with scratch.run(scratch.scratch_root(HERE), "models-move-check") as work:
        try:
            mods = old_modules(work)
        except Refused as e:
            print("REFUSED: %s" % e)
            return 2
        logs = Lines(mods[0].log.name, mods[1].log.name), Lines("vtrux_models")
        names = {s.name: s for s in SCENARIOS}
        bad = 0
        if a.can_fail:
            def mutant(i):
                _what, scen, change = MUTANTS[i]
                undo = change()
                try:
                    return run(mods, names[scen], *logs)[0]
                finally:
                    undo()
            for (what, scen, _c), diff in zip(MUTANTS, pmap(mutant, len(MUTANTS))):
                print("%s  %s changed (%s): %s" % (
                    "ok  " if diff else "FAIL", what, scen,
                    diff[:150] if diff else "no difference found"))
                bad += not diff
            print("RESULT: move check can-fail: %d of %d changes caught"
                  % (len(MUTANTS) - bad, len(MUTANTS)))
            return 1 if bad else 0
        todo = [names[a.only]] if a.only else SCENARIOS
        for sc, (diff, k, n) in zip(todo, pmap(
                lambda i: run(mods, todo[i], *logs), len(todo))):
            print("%s  %s: %d passes, %d frames%s" % (
                "FAIL" if diff else "ok  ", sc.name, k, n,
                " -- " + diff if diff else ", the same"))
            bad += bool(diff)
        print("RESULT: move check against %s: %s, %d of %d sessions the same"
              % (OLD_COMMIT, "FAIL" if bad else "PASS", len(todo) - bad, len(todo)))
        return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
