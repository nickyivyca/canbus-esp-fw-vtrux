"""The VCM: its charge control, 0x18EFC000 (charge_control.py), its evap flag,
0x649 VCM_EvapControl, and its generator command, 0x051 (gen_command.py, and
speed_loop.py while the engine runs).

The evap flag moved from the charge-interposer's vehicle_sim.py (charge-interposer/main
2571fc55, 2026-12-28), where the VCU's class sent it. "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.
"""

from vtrux_models import wire as P
from vtrux_models.interface import Cadence, Model, Signal
from vtrux_models.vcm.gen_command import SPEED_ID
from vtrux_models.vcm.speed_loop import IDLE_REF

EVAP_ID = 0x649
EVAP_PERIOD_S = 0.010            # 100 Hz in every capture
MAX_CATCHUP = 40                 # bound on frames sent per pass, 0.4 s
# with charge_control, the inputs that a harness must drive
CHARGE_INPUTS = {
    "evse_wake": Signal("level", "the charger's wake output: 1 high, 0 low")}


class VCM(Model):
    """0x649 as the truck broadcasts it (100 Hz): B4 bit 7 is
    vcm_evap_active, up for the whole session when a purge is pending (spec
    3, 7). The other bytes are not modelled (the DBC says their roles are
    unresolved in charge mode); the counter stays 0. It sends from the
    moment it is made.

    evap also moves the cutoff of charge_control, a ChargeControl, which sends
    0x18EFC000 from its start() on and drives the HVIL line and the BMS's
    charge wake, or None (the default).

    gen_command: a GenCommand, which sends 0x051, 0x644, 0x617 and 0x5A0 and
    reads the generator's speed, 0x054, or None (the default)."""

    NAME = "vcm"
    PORTS = ("pt",)
    INPUTS = {
        "evse_wake": Signal("level", "the charger's wake output: 1 high, 0 low; "
                                     "the default is no charger", 0),
        "spread_mv": Signal("mV", "the cell spread, for the log only", None),
        "vmin": Signal("V", "the lowest cell, for the log only", None),
        "load_throttle_pct": Signal("%", "the throttle that the truck's driving asks for; a harness gives it", 0.0),
        "load_ref_rpm": Signal("rpm", "and the speed reference that goes with it", float(IDLE_REF)),
    }
    OUTPUTS = {
        "hvil_line": Signal("level", "the HVIL line it drives to the pack: 1 high "
                                     "(closed), 0 low (open); 1 without charge_control"),
        "bms_wake": Signal("level", "the charge wake it drives to the BMS: 1 high, "
                                    "0 low; 0 without charge_control"),
        "failed_starts": Signal("", "the engine starts that failed in this wake; 0 without gen_command"),
        "throttle_pct": Signal("%", "the throttle wire to the ECM; 0 without gen_command"),
    }

    def __init__(self, clock, evap=False, gen_command=None,
                 charge_control=None):
        if charge_control is not None:
            self.INPUTS = dict(self.INPUTS, **CHARGE_INPUTS)
        super().__init__(clock)
        self.evap = evap
        self._slots = Cadence(EVAP_PERIOD_S, MAX_CATCHUP, start=clock.now())
        self.gen_command = gen_command
        if gen_command is not None:
            gen_command.begin(clock.now())
        self.charge_control = charge_control
        if charge_control is not None:
            charge_control.begin(clock, evap)

    def evap_frame(self):
        return bytes((0, 0, 0, 0, 0x80 if self.evap else 0, 0, 0, 0))

    @property
    def failed_starts(self):
        return self.gen_command.failed_starts if self.gen_command else 0

    @property
    def hvil_line(self):
        return self.charge_control.hvil_line if self.charge_control else 1

    @property
    def bms_wake(self):
        return self.charge_control.bms_wake if self.charge_control else 0

    @property
    def throttle_pct(self):
        return self.gen_command.throttle_pct if self.gen_command else 0.0

    def on_frame(self, port, frame):
        if self.charge_control is not None:
            self.charge_control.hear(frame)
        if self.gen_command is not None and frame.arb_id == SPEED_ID:
            self.gen_command.hear(frame.data)

    def _on_step(self, t, dt):
        if self.charge_control is not None:
            i = self.inputs
            self.charge_control.step(t, dt, i.evse_wake, i.spread_mv, i.vmin)

    def _on_emit(self, t):
        if self.charge_control is not None:
            for data in self.charge_control.due(t):
                self.send("pt", P.CMD_ID, data, ext=True)
        if self.gen_command is not None:
            self.gen_command.ask(self.inputs.load_throttle_pct, self.inputs.load_ref_rpm)
            for arb_id, data in self.gen_command.due(t):
                self.send("pt", arb_id, data)
        for _slot in self._slots.due(t):
            self.send("pt", EVAP_ID, self.evap_frame())

    def next_due(self):
        parts = [self._slots, self.charge_control, self.gen_command]
        return min(p.next_t for p in parts
                   if p is not None and p.next_t is not None)
