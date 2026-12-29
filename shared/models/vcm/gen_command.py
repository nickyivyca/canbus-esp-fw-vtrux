"""The VCM's generator command, 0x051 VCM_GenControl_0051: it cranks the
engine through the generator inverter, sees on 0x054 whether the engine
caught, and loads the generator (speed_loop.py) or tries again. And the status
frames that go with it: 0x644, 0x617, and 0x5A0 with the count of the starts that
failed.

One request, as the truck sends it (vcm.md, "The request"):

    s1 -> p1 -> d1 -> p2 -> d2 -> run        the shaft came to 900 rpm
                              `-> held -> back -> idle, and again
    run -> cut -> dropped -> idle            a VCM fault came up ("The fault flag")
    run -> stalled -> back -> idle, and again    the engine stalled ("A stall")

Torque is in counts, with 0x8000 as 0. The speed references are in rpm, with
0x7FFF as 0, like the speed on 0x054 (vcm.md, C7).
"""

from bisect import bisect_right

from vtrux_models.vcm import speed_loop

GEN_CMD_ID, STATUS_ID, FAULT_ID, SPEED_ID = 0x051, 0x644, 0x617, 0x054
COUNT_ID = 0x5A0
SPEED_ZERO = 0x7FFF              # of 0x054 and of 0x051 B3-B4
PERIOD_S = 0.010
MIN_GAP_S = 0.00397              # the truck's shortest gap (gen-inhibit spec 5)

# The torque levels and two of the stages' lengths move together, slowly, with
# something the captures do not name. The peak tells which row is in force;
# between two rows the model interpolates. Measured by C3 in the captures of
# pins.json: peak: s1, d1, d2 counts, and s1, d1 seconds
LEVELS = (
    (1600, 280, 64, 144, 0.65, 0.10),
    (1635, 292, 76, 156, 0.65, 0.10),
    (1666, 300, 104, 172, 0.67, 0.10),
    (1715, 318, 137, 193, 0.68, 0.10),
    (1733, 328, 144, 200, 0.69, 0.10),
    (1759, 328, 151, 223, 0.70, 0.12),
    (1780, 328, 156, 246, 0.71, 0.13),
    (1811, 328, 159, 330, 0.73, 0.15),
    (1826, 328, 163, 367, 0.74, 0.15),
    (1842, 328, 177, 395, 0.87, 0.17),
)
PEAK_S = 0.50                    # p1 and p2 at most, and d2 in a failed start
P1_RPM, P2_RPM, CAUGHT_RPM = 200, 500, 900      # these end p1, p2 and d2
BACK_CMD, BACK_S = -200, 0.03    # after a failed start, with B0 0x08
WAIT_S = 5.01                    # from B0 0x08 to the next request
GIVE_UP = 101                    # failed starts in one wake; then no more

RAMP_AFTER_S, RAMP = 0.10, -970  # after the catch: counts a second, down to the loop's
LOAD_AFTER_S = 5.0               # no load before this
STALL_RPM = 200                  # a running engine under this has stalled
NM = 8                           # counts in 1 Nm
STOP_CMD, STOP_S = -240, 0.50    # a running engine is stopped
CUT_S = 0.05                     # a fault: from B0 0x08 to 0x90 on 0x644

STATE_OFF, STATE_ON = 0x08, 0x0B
CRANKING, NOT_CRANKING = 0x90, 0xF0     # 0x644 B6
NO_FAULT, FAULT = 0xC8, 0xCA             # 0x617 B7
FAULT_EVERY = 10                        # 0x617: with every 10th 0x051
COUNT_EVERY = 10                        # and 0x5A0

# stage: (B0, speed reference, 0x644 B6)
STAGES = {
    "idle": (STATE_OFF, 0, NOT_CRANKING),
    "s1": (STATE_ON, 800, CRANKING),
    "p1": (STATE_ON, 800, CRANKING),
    "d1": (STATE_ON, 800, CRANKING),
    "p2": (STATE_ON, 800, CRANKING),
    "d2": (STATE_ON, 1200, CRANKING),
    "held": (STATE_ON, 100, CRANKING),
    "back": (STATE_OFF, 0, NOT_CRANKING),
    "run": (STATE_ON, 1000, NOT_CRANKING),
    "stop": (STATE_ON, 100, NOT_CRANKING),
    "cut": (STATE_OFF, None, NOT_CRANKING),     # None: the reference stays
    "dropped": (STATE_OFF, 100, CRANKING),
    "stalled": (STATE_ON, 100, CRANKING),
}

# stage: 0x5A0 B0, B1, B2, as the truck sends them. What they mean is not
# settled. B5 is the count of failed starts
COUNT_BYTES = {
    "idle": (0x02, 0, 0),
    "s1": (0x02, 0, 1),
    "p1": (0x02, 0, 1),
    "d1": (0x02, 0, 1),
    "p2": (0x02, 0, 1),
    "d2": (0x06, 0, 2),
    "held": (0x02, 1, 4),
    "back": (0x02, 0, 0),
    "run": (0x06, 0, 3),
    "stop": (0x00, 0, 4),
    "cut": (0x02, 2, 4),
    "dropped": (0x02, 2, 4),
    "stalled": (0x02, 2, 4),
}
LOADED = 5                              # B2 in `run`, from LOAD_AFTER_S


def le16(v):
    v = (v + 32768) & 0xFFFF
    return bytes((v & 0xFF, v >> 8))


def speed(rpm):
    return (SPEED_ZERO + rpm).to_bytes(2, "little")


def levels(peak):
    """(s1, d1, d2 counts, s1, d1 seconds) at this peak."""
    if not LEVELS[0][0] <= peak <= LEVELS[-1][0]:
        raise ValueError("peak %r is outside the truck's %d to %d counts"
                         % (peak, LEVELS[0][0], LEVELS[-1][0]))
    i = min(bisect_right([r[0] for r in LEVELS], peak), len(LEVELS) - 1)
    a, b = LEVELS[i - 1], LEVELS[i]
    f = (peak - a[0]) / (b[0] - a[0])
    v = [x + f * (y - x) for x, y in zip(a[1:], b[1:])]
    return [int(round(x)) for x in v[:3]] + v[3:]


class GenCommand(object):
    """start          False: the VCM never asks for the engine
    start_at       s after the VCM is made: the first request
    stop_at        s after the VCM is made: it asks no more, and stops an
                   engine that runs. None: never
    peak           counts, 1600 to 1842: the crank stages' torque. It sets the
                   other levels and the lengths too (LEVELS)
    failed_starts  the count at the start of the wake
    fault_at       s after the VCM is made: from here 0x617 B7 reads 0xCA, VCM
                   fault active. None: never. While it is up the VCM stops a
                   running engine and asks for none; a request under way ends
                   as it would
    fault_until    s after the VCM is made: from here it reads 0xC8 again.
                   None: the fault stays

    One frame each 10 ms, on a fixed grid. A pass sends one frame at most. A
    pass that came late takes the next slot that is MIN_GAP_S away or more, so
    no two frames come closer than the truck's do.

    ask(throttle %, speed reference in rpm) is the load that the truck's driving
    asks for. It counts from LOAD_AFTER_S after a catch. Without it the engine
    idles."""

    def __init__(self, start_at=12.0, stop_at=None, start=True, peak=1736,
                 failed_starts=0, fault_at=None, fault_until=None):
        if fault_until is not None and (fault_at is None or fault_until <= fault_at):
            raise ValueError("fault_until %r needs a fault_at before it, not %r"
                             % (fault_until, fault_at))
        self.start = start
        self.start_at = start_at
        self.stop_at = stop_at
        self.peak = peak
        self.failed_starts = failed_starts
        self.fault_at = fault_at
        self.fault_until = fault_until
        (self.s1_cmd, self.d1_cmd, self.d2_cmd,
         self.s1_s, self.d1_s) = levels(peak)
        # the time from the request to its end when nothing turns; after it
        # the VCM waits as long again before it takes B0 back
        self.crank_s = self.s1_s + self.d1_s + 3 * PEAK_S
        self.rpm = 0                 # the last speed heard
        self.loop = speed_loop.SpeedLoop()
        self._asked = (0.0, speed_loop.IDLE_REF)
        self._loop_nm = 0.0
        self.stage = "idle"
        self.requests = 0
        self.counter = 0
        self._k = 0
        self.t0 = None               # when the VCM was made
        self.next_t = None
        self.stage_t = None          # when the stage began
        self.request_t = None
        self.retry_t = None
        self._ref = 0
        self._throttle = 0.0

    def begin(self, t):
        self.t0 = self.next_t = self.stage_t = t

    def hear(self, data):
        """0x054, the shaft's speed."""
        if len(data) >= 2:
            self.rpm = (data[0] | data[1] << 8) - SPEED_ZERO

    def ask(self, throttle_pct, ref_rpm):
        """The load asked for from now on."""
        self._asked = (float(throttle_pct), int(round(ref_rpm)))

    def _load(self, t):
        """(throttle in %, speed reference) in force"""
        if self.stage == "run" and t - self.stage_t >= LOAD_AFTER_S - PERIOD_S / 2:
            return self._asked
        return 0.0, speed_loop.IDLE_REF

    @property
    def throttle_pct(self):
        """The throttle wire to the ECM."""
        return self._throttle

    # -- the request ------------------------------------------------------

    def _wanted(self, t):
        el = t - self.t0
        return (self.start and el >= self.start_at - PERIOD_S / 2
                and (self.stop_at is None or el < self.stop_at))

    def _next_stage(self, t):
        """The stage that begins at this slot, or None. A length is kept to
        the nearest slot."""
        def over(s, since=None):
            return t - (self.stage_t if since is None else since) >= s - PERIOD_S / 2
        s = self.stage
        if s == "idle":
            ready = (self._wanted(t) and self.failed_starts < GIVE_UP
                     and not self.faulty(t)
                     and (self.retry_t is None or t >= self.retry_t - PERIOD_S / 2))
            return "s1" if ready else None
        if s == "s1":
            return "p1" if over(self.s1_s) else None
        if s == "p1":
            return "d1" if self.rpm >= P1_RPM or over(PEAK_S) else None
        if s == "d1":
            return "p2" if over(self.d1_s) else None
        if s == "p2":
            return "d2" if self.rpm >= P2_RPM or over(PEAK_S) else None
        if s == "d2":
            if self.rpm >= CAUGHT_RPM:
                return "run"
            return "held" if over(self.crank_s, self.request_t) else None
        if s in ("held", "stalled"):
            return "back" if over(self.crank_s) else None
        if s == "back":
            return "idle" if over(BACK_S) else None
        if s == "run":
            if self.faulty(t):
                return "cut"
            if self.rpm < STALL_RPM:
                return "stalled"
            return None if self._wanted(t) else "stop"
        if s == "cut":
            return "dropped" if over(CUT_S) else None
        if s == "dropped":
            return "idle" if over(self.crank_s) else None
        return "idle" if over(STOP_S) else None

    def _advance(self, t):
        new = self._next_stage(t)
        if new is None:
            return
        if new == "s1":
            self.request_t = t
            self.requests += 1
        elif new == "back" or self.stage == "dropped":
            self.failed_starts += 1     # a fault's stop counts as one too
            self.retry_t = t + WAIT_S
        if new == "run":
            self.loop.reset()
        self.stage, self.stage_t = new, t

    def torque(self, t):
        s, el = self.stage, t - self.stage_t
        if s == "run":
            return max(int(round(NM * self._loop_nm)), min(0, int(RAMP * (el - RAMP_AFTER_S))))
        return {"s1": self.s1_cmd, "p1": self.peak, "d1": self.d1_cmd,
                "p2": self.peak, "d2": self.d2_cmd, "back": BACK_CMD,
                "stop": STOP_CMD}.get(s, 0)

    def count_frame(self, t):
        """0x5A0 at this slot."""
        b0, b1, b2 = COUNT_BYTES[self.stage]
        if self.stage == "run" and t - self.stage_t >= LOAD_AFTER_S:
            b2 = LOADED
        if self.stage == "idle" and self.stop_at is not None and t - self.t0 >= self.stop_at:
            b0 = 0x00
        return bytes((b0, b1, b2, 0x00, 0x03, min(self.failed_starts, 255), 0, 0))

    def faulty(self, t):
        """Whether the fault flag is up at this slot."""
        el = t - self.t0 + PERIOD_S / 2
        return (self.fault_at is not None and el >= self.fault_at
                and (self.fault_until is None or el < self.fault_until))

    def due(self, t):
        """[(id, data)] to send: nothing while no slot is due."""
        if t < self.next_t:
            return []
        self.next_t += PERIOD_S
        while self.next_t - t < MIN_GAP_S:
            self.next_t += PERIOD_S
        self._advance(t)
        b0, ref, status = STAGES[self.stage]
        self._throttle, asked = self._load(t)
        if self.stage == "run":
            ref = asked
            self._loop_nm = self.loop.step(self.rpm, ref, self._throttle)
        if ref is None:
            ref = self._ref
        # a new speed reference comes one frame after its stage, as on the truck
        sent_ref, self._ref = self._ref, ref
        data = (bytes((b0,)) + le16(self.torque(t)) + speed(sent_ref)
                + bytes((self.counter,)))
        self.counter = (self.counter + 1) & 0x0F
        out = [(GEN_CMD_ID, data), (STATUS_ID, bytes(6) + bytes((status, 0)))]
        if self._k % FAULT_EVERY == 0:
            out.append((FAULT_ID, bytes(6) + bytes((0x50, FAULT if self.faulty(t) else NO_FAULT))))
        if self._k % COUNT_EVERY == 0:
            out.append((COUNT_ID, self.count_frame(t)))
        self._k += 1
        return out
