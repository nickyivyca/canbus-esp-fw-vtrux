"""The truck's models and the charger's, stepped in one process on a virtual
clock, in closed loop, for the fidelity checks.

Moved from the charge-interposer's sim_fidelity_loop.py (charge-interposer/
main 2571fc55, 2026-12-28), onto the models' common interface.

The checks measure the models, so no product is in the loop (the
charge-interposer reviewer's acceptance of the 9.1 design, 2026-12-08, design
point 3). Each VCM frame goes straight to the charger, and each charger
frame straight to the truck, at the instant it is made. The pack is charged
by the charger's delivered current. The behaviours switched on are the ones
the loop is given (`models`, from MODELS); without `models`, the models' own
defaults (SIM_DEFAULTS).

No bus, no wall clock, no other process: the run is the same on every host
and at any load.

    loop = Loop(soc=50.0, models=MODELS)
    loop.at(60.0, lambda lp: lp.charger.unplug(lp.t))
    frames = loop.run(90.0)          # [(t, arb_id, data)]

Frames are kept only for the ids the measures read (measures.IDS and
ALSO_IDS).
"""

import logging

from vtrux_models import Clock, connect
from vtrux_models.charger import (Charger, PILOT_LOST_QUICK_S,
                                  PILOT_LOST_S)
from vtrux_models.fidelity import measures as SF
from vtrux_models.loads import P12_MAIN_W
from vtrux_models.truck import Truck

logging.getLogger("vtrux_models").setLevel(logging.ERROR)    # a check's own output

# switched off by a mutant in test_fidelity.py, which must then fail
RULES = {"vcm_to_charger": True,      # each VCM frame reaches the charger
         "charger_to_vcm": True,      # each charger frame reaches the VCM
         "delivered": True}           # the pack takes the delivered current

# The spec 12 "9.1" behaviours: B1 the VCM's start-up transient, B2a the
# BMS's stale wake SoC and fill values, B2b the BMS's reset after a handle
# pull (a slow pull, at which the charger's wake output comes back; off: every
# pull is a quick one), B3 the VCM's hold ramp and dither.
# B4, the charger's retry after an internal fault, is not modelled: every
# retry in the captures is from the old charger, replaced 2026-05-03 (the
# user's Q3 ruling, 2026-12-08: no retry support for the faulty pre-swap
# charger).
MODELS = ("B1", "B2a", "B2b", "B3")
# The ones on by default: B2a (bms.STALE_WAKE_DEFAULT, the user's Q1 ruling,
# 2026-12-08), B2b (the charger's pilot_lost_s, the user's Q2 ruling,
# 2026-12-08) and B3 (charge_control.HOLD_DITHER_DEFAULT, the charge-interposer
# reviewer, 2026-12-08). B1 is off by default (the user's Q4 ruling,
# 2026-12-08).
SIM_DEFAULTS = ("B2a", "B2b", "B3")

DT = 0.01                 # 10 ms of virtual time per step


class Loop(object):
    """One truck and one charger, in closed loop."""

    def __init__(self, soc=50.0, evap=False, seed=1, vcm_start_s=1.0,
                 cutoff_ilim_delay=155.0, p12_w=P12_MAIN_W, models=None,
                 dwells=None):
        """models: the behaviours to switch on, any of MODELS (all of them:
        MODELS; none: ()); None: SIM_DEFAULTS.

        vcm_start_s: when the VCM commands CHARGER with the flow bit on. On the
        truck that is 9.1 s after the BMS's first frame, 3 s after the contactors
        have closed. The default keeps the sessions short: the charger is then in
        state 12 before they close, which only fid-bms-closing looks at."""
        models = SIM_DEFAULTS if models is None else models
        bad = set(models) - set(MODELS)
        if bad:
            raise ValueError("unknown model(s): %s" % sorted(bad))
        self.models = frozenset(models)
        self.clock = Clock()
        self.truck = Truck(
            self.clock, evap=evap,
            pack=dict(soc_pct=soc, imbalance_pct=0.4, seed=seed),
            loads=dict(p12_w=p12_w),
            bms=dict(stale_wake="B2a" in self.models),
            charge_control=dict(cutoff_ilim_delay=cutoff_ilim_delay,
                                startup_transient="B1" in self.models,
                                hold_dither="B3" in self.models,
                                dwells=dwells))
        self.charger = Charger(self.clock)
        self.charger.pilot_lost_s = (PILOT_LOST_S if "B2b" in self.models
                                     else PILOT_LOST_QUICK_S)
        connect(self.charger, "evse_wake", self.truck.vcm)
        connect(self.truck.pack, "pack_v", self.charger)
        connect(self.charger,
                "delivered_current_a" if RULES["delivered"] else "current",
                self.truck.pack, "charger_current_a")
        self.vcm_start_s = vcm_start_s
        self.frames = []
        self._events = []
        self._started = False

    pack = property(lambda self: self.truck.pack)
    bms = property(lambda self: self.truck.bms)
    charge_control = property(lambda self: self.truck.vcm.charge_control)
    loads = property(lambda self: self.truck.loads)
    t = property(lambda self: self.clock.now())

    def at(self, t, fn):
        """Call fn(loop) once, at the first step at or after virtual time t."""
        self._events.append((t, fn))
        self._events.sort(key=lambda x: x[0])
        return self

    def _keep(self, f):
        if f.arb_id in SF.IDS or f.arb_id in SF.ALSO_IDS:
            self.frames.append((round(f.t, 4), f.arb_id, f.data))

    def step(self, dt=DT):
        t = self.clock.advance(dt)
        while self._events and t >= self._events[0][0]:
            _te, fn = self._events.pop(0)
            fn(self)
        if not self._started and t >= self.vcm_start_s:
            self._started = True
            self.charge_control.start()
        self.truck.step()
        self.truck.emit()
        for f in self.truck.drain():
            self._keep(f)
            if RULES["vcm_to_charger"]:
                self.charger.ports["pt"].deliver(f)
        self.charger.step()
        self.charger.emit()
        for f in self.charger.ports["pt"].drain():
            self._keep(f)
            if RULES["charger_to_vcm"]:
                self.truck.deliver(f)

    def run_by_frames(self, until_s):
        """As run(), but each step goes to the time of the next frame, so a frame's time
        is its own and not that of a 10 ms step."""
        while self.t < until_s:
            due = min(self.truck.next_due(), self.charger.next_due())
            self.step(max(0.0, due - self.t) + 1e-7)    # past the time's rounding
        return self.frames

    def run(self, until_s):
        """Step to virtual time until_s; -> the kept frames."""
        while self.t < until_s:
            self.step()
        return self.frames
