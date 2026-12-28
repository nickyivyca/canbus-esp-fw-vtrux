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

# The engine, a placeholder until it has a model of its own (engine/). The
# truck's first crank stage, 328 counts at most, never turned the shaft; its
# next one, 1600 or more, brought it to 200 rpm in 0.08 s (median). What lies
# between is not known, so any torque above 328 turns it here.
CRANK_TORQUE = 328               # counts: above this the engine is cranked
CRANK_S = 0.08                   # and after this long it runs


def le16(v):
    v = (v + 32768) & 0xFFFF
    return bytes((v & 0xFF, v >> 8))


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
    OUTPUTS = {"torque": Signal("counts", "the torque the inverter makes"),
               "rpm": Signal("rpm", "the shaft's speed; 0 with the engine off")}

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
        self.cranking_since = None
        self._slots = Cadence(PERIOD_S, MAX_CATCHUP, start=clock.now())
        self._last_tick = clock.now()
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
        """First-order lag toward the command it acts on, up to t."""
        dt = max(0.0, t - self._lag_t)
        self.torque += (self.mailbox - self.torque) * min(1.0, dt / TORQUE_LAG_S)
        self._lag_t = max(t, self._lag_t)

    def _on_step(self, t, dt):
        n = len(list(self._slots.due(t)))
        if n:
            self._due += n
            self._tick(t, t - self._last_tick)
            self._last_tick = t

    def _tick(self, t, dt):
        if self.latched:
            self.torque = 0
            self.rpm = 0
            return
        self._lag(t)
        if self.torque > CRANK_TORQUE:
            if self.cranking_since is None:
                self.cranking_since = t
        else:
            self.cranking_since = None
        self._engine(t, dt)

    def _engine(self, t, dt):
        """The placeholder: enough torque for long enough starts the engine,
        and it runs from then on."""
        if self.rpm > 0:
            self.rpm = min(1400, self.rpm + 400 * dt)
        elif self.cranking_since is not None and t - self.cranking_since > CRANK_S:
            self.rpm = 800

    def mode(self):
        """0x053 B0: its bits 4 to 6 follow the B0 of the command in force."""
        return MODE_ON if self.b0 == STATE_ON else MODE_OFF

    def _on_emit(self, t):
        while self._due:
            self._due -= 1
            if not self.latched:
                self.send("pt", FB_ID, le16(int(round(self.torque))) + bytes(5))
            self.send("pt", RPM_ID, (SPEED_ZERO + int(round(self.rpm))).to_bytes(2, "little") + bytes(6))
            if self._k % SLOW_EVERY == 0:
                self.send("pt", SYS_ID, bytes((self.mode(), 0)))
            self._k += 1

    def next_due(self):
        return self._slots.next_t
