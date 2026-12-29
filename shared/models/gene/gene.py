"""The GENE MCU, the generator inverter, as far as the bus can see.

Moved from gen-inhibit's tools/bench_vehicle.py (gen-inhibit/main 17ad4a56,
2026-12-28), where main() built this class's frames. gene.md says what it
models and what it leaves out. Torque is in counts, with 0x8000 as 0.
"""

from vtrux_models.interface import Cadence, Model, Signal

CMD_ID, FB_ID, RPM_ID = 0x051, 0x471, 0x054
SPEED_ZERO = 0x7FFF              # 0x054 B0-B1 with the shaft still (C6)
SYS_ID = 0x053
PERIOD_S = 0.010                 # one control tick, and 0x471 and 0x054
SLOW_EVERY = 10                  # 0x053: every 10th tick
MAX_CATCHUP = 8                  # bound on frames sent per pass
STATE_ON = 0x0B                  # 0x051 B0: the VCM wants torque
MODE_ON, MODE_OFF = 0x34, 0x04   # 0x053 B0 with it, and with any other B0
TORQUE_LAG_S = 0.02
NM = 0.125                       # in one count of torque

# With the engine running (gene.md, "The answer with the engine running"). Counts
RUNNING_RPM = 450
OVER_DRIVE, OVER_BRAKE = 18, 4   # it makes this much over a command above, below 0
WAIT_AT, WAIT_FOR = -80, 32      # torque that rises waits here until the command is over that
SLOW_TO, SLOW_LAG_S = 320, 0.10  # and from there it rises to here with this lag


def le16(v):
    v = (v + 32768) & 0xFFFF
    return bytes((v & 0xFF, v >> 8))


def limited(aim, brake_limit_nm):
    """The torque it aims at, no more against the engine than its limit"""
    return max(aim, -brake_limit_nm / NM)


class Gene(Model):
    """Reads 0x051 and answers with torque.

    receiver      "counter" takes only a rolling counter one up from the last
                  frame taken; "last" takes every frame. Both act on the
                  newest frame they took, at the control tick. "per_frame"
                  acts on every frame from the moment it comes
    latch_on_dup  a what-if: a repeated counter latches a fault, and 0x471
                  stops for good
    """

    NAME = "gene"
    PORTS = ("pt",)
    INPUTS = {
        "shaft_rpm": Signal("rpm", "the shaft: its speed, from engine/"),
        "brake_limit_nm": Signal("Nm", "the most torque it makes against the engine; a hot generator's falls", float("inf")),
    }
    OUTPUTS = {
        "torque": Signal("counts", "the torque the inverter makes"),
        "torque_nm": Signal("Nm", "the same on the shaft, above 0 when it drives the engine"),
        "rpm": Signal("rpm", "the shaft's speed at its last control tick"),
    }

    def __init__(self, clock, receiver="counter", latch_on_dup=False):
        super().__init__(clock)
        if receiver not in ("counter", "last", "per_frame"):
            raise ValueError("receiver %r" % (receiver,))
        self.receiver = receiver
        self.latch_on_dup = latch_on_dup
        self.last_counter = None         # of the last frame taken
        self.seen_counter = None         # of the last frame on the bus
        self.accepted = 0
        self.mailbox = 0
        self.b0 = None                   # of the last frame taken
        self.torque = 0
        self.rpm = 0
        self.latched = False
        self._slots = Cadence(PERIOD_S, MAX_CATCHUP, start=clock.now())
        self._lag_t = clock.now()    # the torque is worked out up to here
        self._due = 0            # ticks whose frames are not sent yet
        self._k = 0

    def on_frame(self, port, frame):
        d = frame.data
        if frame.arb_id != CMD_ID or len(d) < 6 or self.latched:
            return
        c = d[5] & 0x0F
        tq = ((d[2] << 8) | d[1]) - 32768
        repeat, self.seen_counter = c == self.seen_counter, c
        if repeat and self.latch_on_dup:
            self.latched = True
            self.torque = 0
            self.b0 = None
            return
        if (self.receiver == "counter" and self.last_counter is not None
                and (c - self.last_counter) % 16 != 1):
            return
        self.last_counter = c
        self.accepted += 1
        if self.receiver == "per_frame":
            self._lag(frame.t)       # the last command, up to this frame
        self.mailbox = tq
        self.b0 = d[0]

    def _lag(self, t):
        """First-order lag toward the command it acts on, up to t, no further
        than its limit."""
        dt = max(0.0, t - self._lag_t)
        self._lag_t = max(t, self._lag_t)
        aim, lag, now = self.mailbox, TORQUE_LAG_S, self.torque
        runs = self.inputs.shaft_rpm > RUNNING_RPM
        if runs:
            aim += OVER_DRIVE if aim > 0 else OVER_BRAKE
            if aim > now and WAIT_AT <= now < SLOW_TO:
                lag = SLOW_LAG_S
        aim = limited(aim, self.inputs.brake_limit_nm)
        new = now + (aim - now) * min(1.0, dt / lag)
        if runs and now <= WAIT_AT < new and self.mailbox < WAIT_FOR:
            new = max(now, WAIT_AT)
        self.torque = new

    @property
    def torque_nm(self):
        return self.torque * NM

    def _on_step(self, t, dt):
        n = len(list(self._slots.due(t)))
        if n:
            self._due += n
            self.rpm = self.inputs.shaft_rpm
            if not self.latched:
                self._lag(t)

    def mode(self):
        """0x053 B0: its bits 4 to 6 follow the B0 of the command in force."""
        return MODE_ON if self.b0 == STATE_ON else MODE_OFF

    def _on_emit(self, t):
        while self._due:
            self._due -= 1
            if not self.latched:
                self.send("pt", FB_ID, le16(int(round(self.torque))) + bytes(5))
            self.send("pt", RPM_ID, max(0, min(0xFFFF, SPEED_ZERO + int(round(self.rpm)))).to_bytes(2, "little") + bytes(6))
            if self._k % SLOW_EVERY == 0:
                self.send("pt", SYS_ID, bytes((self.mode(), 0)))
            self._k += 1

    def next_due(self):
        return self._slots.next_t
