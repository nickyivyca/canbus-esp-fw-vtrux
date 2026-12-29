"""The VCM: its evap flag, 0x649 VCM_EvapControl, and its generator command,
0x051 (gen_command.py, and speed_loop.py while the engine runs).

The evap flag moved from the charge-interposer's vehicle_sim.py (charge-interposer/main
2571fc55, 2026-12-28), where the VCU's class sent it. "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.
"""

from vtrux_models.interface import Cadence, Model, Signal
from vtrux_models.vcm.gen_command import SPEED_ID
from vtrux_models.vcm.speed_loop import IDLE_REF

EVAP_ID = 0x649
EVAP_PERIOD_S = 0.050            # ~20 Hz
MAX_CATCHUP = 8                  # bound on frames sent per pass


class VCM(Model):
    """0x649 as the truck broadcasts it (~20 Hz): B4 bit 7 is
    vcm_evap_active, up for the whole session when a purge is pending (spec
    3, 7). The other bytes are not modelled (the DBC says their roles are
    unresolved in charge mode); the counter stays 0. It sends from the
    moment it is made.

    gen_command: a GenCommand, which sends 0x051, 0x644, 0x617 and 0x5A0 and
    reads the generator's speed, 0x054, or None (the default)."""

    NAME = "vcm"
    PORTS = ("pt",)
    INPUTS = {
        "load_throttle_pct": Signal("%", "the throttle that the truck's driving asks for; a harness gives it", 0.0),
        "load_ref_rpm": Signal("rpm", "and the speed reference that goes with it", float(IDLE_REF)),
    }
    OUTPUTS = {
        "failed_starts": Signal("", "the engine starts that failed in this wake; 0 without gen_command"),
        "throttle_pct": Signal("%", "the throttle wire to the ECM; 0 without gen_command"),
    }

    def __init__(self, clock, evap=False, gen_command=None):
        super().__init__(clock)
        self.evap = evap
        self._slots = Cadence(EVAP_PERIOD_S, MAX_CATCHUP, start=clock.now())
        self.gen_command = gen_command
        if gen_command is not None:
            gen_command.begin(clock.now())

    def evap_frame(self):
        return bytes((0, 0, 0, 0, 0x80 if self.evap else 0, 0, 0, 0))

    @property
    def failed_starts(self):
        return self.gen_command.failed_starts if self.gen_command else 0

    @property
    def throttle_pct(self):
        return self.gen_command.throttle_pct if self.gen_command else 0.0

    def on_frame(self, port, frame):
        if self.gen_command is not None and frame.arb_id == SPEED_ID:
            self.gen_command.hear(frame.data)

    def _on_emit(self, t):
        if self.gen_command is not None:
            self.gen_command.ask(self.inputs.load_throttle_pct, self.inputs.load_ref_rpm)
            for arb_id, data in self.gen_command.due(t):
                self.send("pt", arb_id, data)
        for _slot in self._slots.due(t):
            self.send("pt", EVAP_ID, self.evap_frame())

    def next_due(self):
        if self.gen_command is None:
            return self._slots.next_t
        return min(self._slots.next_t, self.gen_command.next_t)
