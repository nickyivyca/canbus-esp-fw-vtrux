"""The truck's HV-side loads: what the HV bus feeds besides the pack.

Moved from the charge-interposer's vehicle_sim.py (charge-interposer/main
2571fc55, 2026-12-28). "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.
"""

import logging

from vtrux_models.interface import Model, Signal

log = logging.getLogger("vtrux_models.loads")

# The truck's HV-side draw (spec 9, P3a; user 2026-10-10). Calibrated on
# pack current at the nine full-charge holds, with the charger's delivered
# current from vtrux_models.charger's delivered_a() (artifacts/interposer-firmware/
# p3a_calibration.py, phase fit3; runs/p3a_calibration_20261010T1130/):
#   HV draw = HV_FIXED_A + P12_GAIN * P12 / Vpack
# HV_FIXED_A is what is not on the 12 V side; P12_GAIN is HV W per 12 V W.
# All eight holds' model pack current falls inside their settled p10-p90
# widened by 0.08 A. The default 12 V load is the main truck's median at
# the holds (44-72 W); the parts truck's is 266 W (pump at full speed).
HV_FIXED_A = 0.559
P12_GAIN = 1.512
P12_MAIN_W = 54.0
P12_PARTS_W = 266.0


def hv_draw_a(p12_w, pack_v):
    """The truck's HV-side draw (A) with the 12 V side at p12_w (W)."""
    return HV_FIXED_A + P12_GAIN * p12_w / max(1.0, pack_v)


class AuxSchedule(object):
    """The 12 V side's load (W) over the run, with load steps (spec 9, the
    hold after the release: "a load drop the scenario injects"). It is a test
    stimulus, not a part of Loads: the truck's loads know nothing of the BMS.
    Truck runs it, on the bcm_chg_max of the bus, and drives Loads with it.

    Steps are timed from the moment bcm_chg_max FIRST reaches 0 A --
    the anchor spec 9's hold assertions use ("once bcm_chg_max is 0 A ...
    until the first injected load step") -- so a scenario can place a step
    in the settled hold without knowing in advance when the release comes.
    `steps` is [(delay_s, watts)]; each applies once, in delay order.
    update() returns the 12 V load now and the log lines for anything that
    happened on this call (tester, 2026-10-09; watts since P3a, 2026-10-10)."""

    def __init__(self, base_w, steps=()):
        self.p12_w = base_w
        self.steps = sorted(steps)
        self.t_chg0 = None

    def update(self, t, chg_max):
        lines = []
        if self.t_chg0 is None and chg_max is not None and chg_max <= 0.0:
            self.t_chg0 = t
            lines.append("BMS: chg_max reached 0 A at t=%.1fs" % t)
        while (self.steps and self.t_chg0 is not None
               and t >= self.t_chg0 + self.steps[0][0]):
            delay, watts = self.steps.pop(0)
            lines.append("12 V load step: %.1f -> %.1f W at t=%.3fs (+%.1fs "
                         "after chg_max reached 0 A)"
                         % (self.p12_w, watts, t, delay))
            self.p12_w = watts
        return self.p12_w, lines

    def run(self, t, chg_max):
        """update(), with its lines logged -> the 12 V load now."""
        p12_w, lines = self.update(t, chg_max)
        for line in lines:
            log.info(line)
        return p12_w


class Loads(Model):
    """The HV loads as one draw: a fixed part and the 12 V side's load
    through its converter. p12_w is the 12 V load until the input of that name
    is driven."""

    NAME = "loads"
    INPUTS = {
        "pack_v": Signal("V", "the HV bus voltage"),
        "p12_w": Signal("W", "the 12 V side's load now; the default is the "
                        "load it was made with", None),
    }
    OUTPUTS = {
        "load_current_a": Signal("A", "the current drawn from the HV bus"),
        "p12_w": Signal("W", "the 12 V side's load"),
    }

    def __init__(self, clock, p12_w=P12_MAIN_W):
        super().__init__(clock)
        self.p12_w = p12_w
        self.load_current_a = 0.0

    def _on_step(self, t, dt):
        if self.inputs.p12_w is not None:
            self.p12_w = self.inputs.p12_w
        self.load_current_a = hv_draw_a(self.p12_w, self.inputs.pack_v)
