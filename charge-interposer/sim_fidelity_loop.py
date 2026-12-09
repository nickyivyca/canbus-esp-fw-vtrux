"""Spec 12 "9.1": the simulators' truck and charger models, stepped in one
process on a virtual clock, in closed loop, for the m-fidelity checks.

The checks measure the models, not the core (the charge-interposer
reviewer's acceptance of the 9.1 design, 2026-12-08, design point 3): the
core is bypassed. Each VCU frame goes straight to the charger's
on_command, and each charger status page straight to the VCU's on_charger,
at the instant it is made. The pack is charged by the charger's delivered
current (charger_sim.delivered_a of the reported one), as the physics link
does between the sim processes. The spec 12 "9.1" models switched on are
the ones the loop is given (`models`, from MODELS); without `models`, the
sims' defaults (SIM_DEFAULTS: B2a and B2b, the user's Q1 and Q2 rulings,
2026-12-08, and B3, the charge-interposer reviewer's call, 2026-12-08).

The objects and the encoders are the ones vehicle_sim.py and charger_sim.py
run (VCU, BMS, Pack, Charger), with the cadences of their main loops:
  - the VCU's page rotation every ROTATION_PERIOD (50 ms), with its 0x649;
  - the BMS's 0x410-0x440 every 100 ms;
  - the charger's 100 ms frames (one 0x18FFD4C0 page each, rotating) and
    its 0.9 s slow frames (0x18FFD8C0, the pilot timer).
No bus, no wall clock, no other process: the run is the same on every host
and at any load.

    loop = Loop(soc=50.0, models=MODELS)
    loop.at(60.0, lambda lp: lp.charger.unplug(lp.t))
    frames = loop.run(90.0)          # [(t, arb_id, data)]

Frames are kept only for the ids sim_fidelity reads (sim_fidelity.IDS).
"""

import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import charger_sim as CS                                    # noqa: E402
import pack as packmod                                      # noqa: E402
import protocol as P                                        # noqa: E402
import sim_fidelity as SF                                   # noqa: E402
import vehicle_sim as VS                                    # noqa: E402

logging.getLogger("veh").setLevel(logging.ERROR)     # vehicle_sim's log
logging.getLogger("chg").setLevel(logging.ERROR)     # charger_sim's log

# switched off by a mutant in sim_fidelity_test.py, which must then fail
RULES = {"vcu_to_charger": True,      # each VCU frame reaches the charger
         "charger_to_vcu": True,      # each status page reaches the VCU
         "delivered": True}           # the pack takes delivered_a(report)

# The spec 12 "9.1" models, by behaviour: B1 the VCU's start-up transient,
# B2a the BMS's stale wake SoC and fill values, B2b the BMS's reset after a
# handle pull, B3 the VCU's hold ramp and dither. Each is a switch in
# vehicle_sim. B4, the charger's retry after an internal fault, is not
# modelled: every retry in the captures is from the old charger, replaced
# 2026-05-03 (the user's Q3 ruling, 2026-12-08: no retry support for the
# faulty pre-swap charger).
MODELS = ("B1", "B2a", "B2b", "B3")
# The models the sims switch on by default: B2a (vehicle_sim
# STALE_WAKE_DEFAULT, the user's Q1 ruling, 2026-12-08) and B2b
# (RESET_ON_PULL_DEFAULT, the user's Q2 ruling, 2026-12-08) and B3
# (HOLD_DITHER_DEFAULT, the charge-interposer reviewer, 2026-12-08). B1 is
# off by default and runs only in the scenarios that ask for it (the user's
# Q4 ruling, 2026-12-08).
SIM_DEFAULTS = ("B2a", "B2b", "B3")

DT = 0.01                 # 10 ms of virtual time per step
BMS_PERIOD = 0.100        # vehicle_sim run_model
CHG_FAST = 0.100          # charger_sim main
CHG_SLOW = 0.900          # charger_sim main


class Loop(object):
    """One truck (VCU, BMS, pack) and one charger, in closed loop."""

    def __init__(self, soc=50.0, evap=False, seed=1, vcu_start_s=1.0,
                 cutoff_ilim_delay=155.0, p12_w=VS.P12_MAIN_W, models=None,
                 dwells=None):
        """models: the spec 12 "9.1" models to switch on, any of MODELS
        (all of them: MODELS; none: ()); None: SIM_DEFAULTS, as in the
        sims."""
        models = SIM_DEFAULTS if models is None else models
        bad = set(models) - set(MODELS)
        if bad:
            raise ValueError("unknown model(s): %s" % sorted(bad))
        self.models = frozenset(models)
        self.pack = packmod.Pack(soc_pct=soc, imbalance_pct=0.4, seed=seed)
        self.vcu = VS.VCU(evap=evap, cutoff_ilim_delay=cutoff_ilim_delay,
                          start_soc=soc,
                          startup_transient="B1" in self.models,
                          hold_dither="B3" in self.models, dwells=dwells)
        self.bms = VS.BMS(self.pack, stale_wake="B2a" in self.models,
                          reset_on_pull="B2b" in self.models)
        self.charger = CS.Charger()
        self.p12_w = p12_w
        self.vcu_start_s = vcu_start_s
        self.t = 0.0
        self.frames = []
        self._events = []
        self._started = False
        self._next_cmd = None
        self._next_bms = 0.0
        self._next_fast = 0.0
        self._next_slow = 0.0

    def at(self, t, fn):
        """Call fn(loop) once, at the first step at or after virtual time t."""
        self._events.append((t, fn))
        self._events.sort(key=lambda x: x[0])
        return self

    def _keep(self, arb, data):
        if arb in SF.IDS:
            self.frames.append((round(self.t, 4), arb, bytes(data)))

    def _vcu_frames(self):
        while self._next_cmd is not None and self.t >= self._next_cmd:
            data = self.vcu.next_frame(self.pack.soc_pct)
            self._keep(P.CMD_ID, data)
            if len(data) >= 8 and RULES["vcu_to_charger"]:
                self.charger.on_command(data, self.t)
            self._next_cmd += VS.ROTATION_PERIOD

    def _bms_frames(self):
        while self.t >= self._next_bms:
            for fid, data in self.bms.frames().items():
                self._keep(fid, data)
            self._next_bms += BMS_PERIOD

    def _charger_frames(self):
        while self.t >= self._next_fast:
            for fid, data in self.charger.frames().items():
                self._keep(fid, data)
                if (fid == SF.BEL_STATUS and data[0] == 0
                        and RULES["charger_to_vcu"]):
                    d = P.decode(P.BEL, fid, bytes(data))
                    st = d.get("BELINV_state")
                    if st is not None:
                        src = d.get("BELINV_shutdownSource")
                        vc = d.get("BELINV_vehicleConnected")
                        self.vcu.on_charger(
                            self.t, int(st),
                            None if src is None else int(src),
                            None if vc is None else int(vc))
            self._next_fast += CHG_FAST
        while self.t >= self._next_slow:
            for fid, data in self.charger.slow_frames().items():
                self._keep(fid, data)
            self._next_slow += CHG_SLOW

    def step(self):
        self.t += DT
        while self._events and self.t >= self._events[0][0]:
            _te, fn = self._events.pop(0)
            fn(self)
        if not self._started and self.t >= self.vcu_start_s:
            self._started = True
            self.vcu.start(self.t)
            self._next_cmd = self.t
        pk, bms, vcu, chg = self.pack, self.bms, self.vcu, self.charger
        aux = VS.hv_draw_a(self.p12_w, pk.pack_v)
        # the pack takes the DELIVERED current, as charger_sim sends it on
        # the physics link (RULES delivered)
        i_chg = CS.delivered_a(chg.current) if RULES["delivered"] else chg.current
        i_pack = (i_chg - aux) if bms.contactors_closed else 0.0
        pk.step(DT, i_pack)
        bms.update(self.t, vcu)
        vcu.update(self.t, DT, pk.soc_pct, bms.chg_max, pk.spread_mv, pk.vmin)
        if vcu.consume_restart():
            bms.restart()
        self._vcu_frames()
        self._bms_frames()
        chg.pack_v = pk.pack_v
        chg.update(DT, self.t)
        self._charger_frames()

    def run(self, until_s):
        """Step to virtual time until_s; -> the kept frames."""
        while self.t < until_s:
            self.step()
        return self.frames
