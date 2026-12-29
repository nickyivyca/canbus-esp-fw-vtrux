"""The truck's engine and its ECM, as one model. engine.md says what it models and
what it leaves out.

The shaft turns by J dw/dt = the engine's torque + the generator's. Fueling is an
input, anywhere from fueled to cut off: the model does not predict when the ECM
cuts the fuel. Torque is in Nm at the shaft, speed in rpm.
"""

import math

from vtrux_models.interface import Model, Signal

RPM = 2 * math.pi / 60           # rad/s in one rpm
INERTIA = 0.26                   # kg m2, engine and generator together
STEP_S = 0.002                   # the longest step of the shaft

# Fuel cut off: the engine's torque, by speed
CUT_RPM = (1300, 1700, 2100, 2500)
CUT_NM = (-42.6, -44.6, -49.0, -41.1)
STOP_NM = -38.0                  # and below 1000 rpm, as it runs down to rest
# The first turns of a start, until it fires: compression. It also holds the shaft
# at rest against the VCM's first crank stage, 41 Nm at most, as on the truck
TURN_NM, TURN_RPM = -90.0, 450.0

# Fuel on, throttle closed: the idle governor aims at idle_rpm. It adds up to
# GOV_MAX, and the engine's torque never goes below the floor
FLOOR_NM, FLOOR_PER_RPM = 5.1, -0.01176
GOV_P, GOV_I = 0.070, 0.050      # Nm per rpm, and per rpm and second
GOV_NM, GOV_MAX = 33.0, 80.0     # at the start: about what the VCM's idle load takes

# Fuel on, a throttle reading above IDLE_PCT: torque by speed and reading (%)
IDLE_PCT = 2.4                   # up to here (6 counts) the ECM idles
MAP_RPM = (800, 1100, 1400, 1700, 2000, 2300, 2700, 3200, 3800)
MAP_PCT = (9.8, 14.9, 19.6, 25.1, 30.2, 35.3, 40.4, 50.2, 62.7, 100.0)
MAP_NM = (
    (32, 68, 100, 126, 168, 209, 227, 232, 229, 227),
    (32, 72, 126, 152, 194, 226, 236, 237, 240, 241),
    (32, 77, 146, 177, 216, 241, 243, 242, 251, 255),
    (33, 72, 134, 181, 216, 250, 252, 246, 262, 272),
    (33, 70, 121, 175, 209, 245, 264, 261, 280, 291),
    (31, 68, 112, 164, 200, 235, 263, 287, 304, 311),
    (30, 66, 102, 147, 183, 218, 253, 300, 337, 332),
    (29, 61, 90, 126, 158, 192, 229, 290, 347, 349),
    (28, 54, 76, 100, 124, 156, 201, 281, 339, 363),
)

# How fast the torque follows
THROTTLE_DELAY_S = 0.05          # from the throttle wire to the first change
AIR_LAG_S = 0.07
FUEL_LAG_S = 0.01                # from the fueling input to the torque

# Running
FIRE_RPM, FIRE_S = 450.0, 0.10   # it fires after this long above this speed
FLARE_NM, FLARE_S = 25.0, 0.30   # and then overshoots
STALL_RPM = 240.0                # the truck's came back by itself from 246


def interp(x, xs, ys):
    """ys over xs at x, held at the ends"""
    if x <= xs[0]:
        return ys[0]
    for i in range(1, len(xs)):
        if x < xs[i]:
            f = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            return ys[i - 1] + f * (ys[i] - ys[i - 1])
    return ys[-1]


def cut_torque(rpm):
    """The torque with the fuel cut off, at a turning shaft."""
    if rpm < CUT_RPM[0]:
        return interp(rpm, (1000, CUT_RPM[0]), (STOP_NM, CUT_NM[0]))
    return interp(rpm, CUT_RPM, CUT_NM)


def floor_torque(rpm):
    """The least torque with the fuel on, throttle closed."""
    return FLOOR_NM + FLOOR_PER_RPM * rpm


def map_torque(rpm, pct):
    """The torque with the fuel on, at a throttle reading above IDLE_PCT. Below
    the map's first column it runs down to the floor."""
    if pct < MAP_PCT[0]:
        f = max(0.0, pct - IDLE_PCT) / (MAP_PCT[0] - IDLE_PCT)
        return (1 - f) * floor_torque(rpm) + f * interp(rpm, MAP_RPM, [r[0] for r in MAP_NM])
    j = next((k for k in range(1, len(MAP_PCT)) if pct < MAP_PCT[k]), len(MAP_PCT) - 1)
    f = min(1.0, (pct - MAP_PCT[j - 1]) / (MAP_PCT[j] - MAP_PCT[j - 1]))
    return interp(rpm, MAP_RPM, [(1 - f) * r[j - 1] + f * r[j] for r in MAP_NM])


class Engine(Model):
    """The engine and its ECM.

    idle_rpm   the speed the ECM idles at. The truck's differs from start to
               start: 546, about 750, about 890 and about 1060 rpm are the
               common ones. It also changes while the engine runs, so a
               harness may set the attribute at any time
    rpm        the speed at the start. Above STALL_RPM the engine is running
    """

    NAME = "engine"
    INPUTS = {
        "gen_torque_nm": Signal("Nm", "the shaft: the generator's torque on it, above 0 when it drives the engine"),
        "throttle_pct": Signal("%", "the throttle wire from the VCM, as the ECM reads it", 0.0),
        "fueling": Signal("0..1", "1 fueled, 0 cut off, and anything between", 1.0),
        "ecm_shift_nm": Signal("Nm", "what the ECM adds or takes by itself, for a harness that varies it", 0.0),
        "run": Signal("bool", "the ECM may run the engine; False stops it", True),
    }
    OUTPUTS = {
        "rpm": Signal("rpm", "the shaft: its speed"),
        "torque_nm": Signal("Nm", "the engine's torque on the shaft, without what the inertia takes"),
        "running": Signal("bool", "it runs on its own fuel"),
    }

    def __init__(self, clock, idle_rpm=750.0, rpm=0.0):
        super().__init__(clock)
        self.idle_rpm = float(idle_rpm)
        self.rpm = float(rpm)
        self.running = rpm > STALL_RPM
        self.governor_nm = GOV_NM        # what the governor has learned
        self.fuel = 1.0                  # the fueling, as far as it acts
        self._wire = [(clock.now() - 1.0, 0.0)]     # the throttle wire's changes
        self._above_s = 0.0
        self._flare_s = 0.0
        self.air_nm = self._demand(0.0) if self.running else 0.0
        self.torque_nm = self.air_nm

    def _throttle(self, t):
        """The wire THROTTLE_DELAY_S before t."""
        w = self._wire
        while len(w) > 1 and w[1][0] <= t - THROTTLE_DELAY_S + 1e-9:
            w.pop(0)
        return w[0][1]

    def _demand(self, pct):
        """The torque that the ECM's air and fuel settle at."""
        n = self.rpm
        low = floor_torque(n)
        gov = max(low, min(GOV_MAX, self.governor_nm + GOV_P * (self.idle_rpm - n)))
        return max(gov, map_torque(n, pct)) if pct > IDLE_PCT else gov

    def _on_step(self, t, dt):
        pct = max(0.0, min(100.0, self.inputs.throttle_pct))
        if pct != self._wire[-1][1]:
            self._wire.append((t - dt, pct))
        gen, fueling = self.inputs.gen_torque_nm, max(0.0, min(1.0, self.inputs.fueling))
        shift, run = self.inputs.ecm_shift_nm, self.inputs.run
        n = max(1, math.ceil(dt / STEP_S - 1e-9))
        for k in range(n if dt > 0 else 0):
            h = dt / n
            self._shaft(t - dt + (k + 1) * h, h, gen, fueling, shift, run)

    def _shaft(self, t, h, gen, fueling, shift, run):
        self._ignite(h, run)
        self.fuel += (fueling - self.fuel) * min(1.0, h / FUEL_LAG_S)
        pct = self._throttle(t)
        if self.running:
            self.air_nm += (self._demand(pct) - self.air_nm) * min(1.0, h / AIR_LAG_S)
            if pct <= IDLE_PCT and self.fuel > 0.5:
                self._learn(h)
            fired = self.air_nm + shift + (FLARE_NM if self._flare_s > 0 else 0.0)
            self._flare_s = max(0.0, self._flare_s - h)
            self.torque_nm = self.fuel * fired + (1 - self.fuel) * (cut_torque(self.rpm) + min(0.0, shift))
        else:
            self.torque_nm = TURN_NM if self.rpm < TURN_RPM and gen > 0 else cut_torque(self.rpm)
            if self.rpm <= 0 and gen <= -TURN_NM:
                self.rpm, self.torque_nm = 0.0, -gen
                return
        self.rpm = max(0.0, self.rpm + (self.torque_nm + gen) / INERTIA * h / RPM)

    def _learn(self, h):
        """The governor's slow part. It rests while the floor or GOV_MAX holds
        the torque."""
        off = self.idle_rpm - self.rpm
        want = self.governor_nm + GOV_P * off
        if (off < 0 and want > floor_torque(self.rpm)) or (off > 0 and want < GOV_MAX):
            self.governor_nm += GOV_I * off * h

    def _ignite(self, h, run):
        if self.running:
            if not run or self.rpm < STALL_RPM:
                self.running, self._above_s = False, 0.0
        elif run:
            self._above_s = self._above_s + h if self.rpm > FIRE_RPM else 0.0
            if self._above_s >= FIRE_S:
                self.running, self._flare_s = True, FLARE_S
                self.governor_nm = GOV_NM
                self.air_nm = self._demand(0.0)
