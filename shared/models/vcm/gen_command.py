"""The VCM's generator command, 0x051 VCM_GenControl_0051: one request to
start the engine, then the generator under load. And the two status frames
that go with it, 0x644 and 0x617.

Moved from gen-inhibit's tools/bench_vehicle.py, main() (gen-inhibit/main
17ad4a56, 2026-12-28). vcm.md says what it models and what it leaves out.
"""

GEN_CMD_ID, STATUS_ID, FAULT_ID = 0x051, 0x644, 0x617
PERIOD_S = 0.010
MIN_GAP_S = 0.00397              # the truck's shortest gap (gen-inhibit spec 5)
CRANK_CMD, CRANK_S = 328, 1.0    # counts, 0x8000 as 0
LOAD_CMD, LOAD_RPM = -1200, 800
STATE_OFF, STATE_ON = 0x08, 0x0B
CRANKING, NOT_CRANKING = 0x90, 0xF0     # 0x644 B6
NO_FAULT = 0xC8                         # 0x617 B7
FAULT_EVERY = 10                        # 0x617: with every 10th 0x051


def le16(v):
    v = (v + 32768) & 0xFFFF
    return bytes((v & 0xFF, v >> 8))


class GenCommand(object):
    """start        False: the VCM never asks for the engine
    start_at     s after the VCM is made: the request
    gen_seconds  s from the request to the end of the generator's load

    One frame each 10 ms, on a fixed grid. A pass sends one frame at most. A
    pass that came late takes the next slot that is MIN_GAP_S away or more, so
    no two frames come closer than the truck's do."""

    def __init__(self, start_at=12.0, gen_seconds=8.0, start=True):
        self.start = start
        self.start_at = start_at
        self.gen_seconds = gen_seconds
        self.counter = 0
        self._k = 0
        self.t0 = None
        self.next_t = None

    def begin(self, t):
        self.t0 = self.next_t = t

    def command(self, el):
        """(torque, rpm reference, B0) at `el` s."""
        if not self.start or el < self.start_at:
            return 0, -1, STATE_OFF
        if el < self.start_at + CRANK_S:
            return CRANK_CMD, -1, STATE_ON
        if el < self.start_at + self.gen_seconds:
            return LOAD_CMD, LOAD_RPM, STATE_ON
        return 0, -1, STATE_OFF

    def due(self, t):
        """[(id, data)] to send: nothing while no slot is due."""
        if t < self.next_t:
            return []
        self.next_t += PERIOD_S
        while self.next_t - t < MIN_GAP_S:
            self.next_t += PERIOD_S
        torque, rpm, b0 = self.command(t - self.t0)
        data = bytes((b0,)) + le16(torque) + le16(rpm) + bytes((self.counter,))
        self.counter = (self.counter + 1) & 0x0F
        status = CRANKING if torque > 0 else NOT_CRANKING
        out = [(GEN_CMD_ID, data), (STATUS_ID, bytes(6) + bytes((status, 0)))]
        if self._k % FAULT_EVERY == 0:
            out.append((FAULT_ID, bytes(6) + bytes((0x50, NO_FAULT))))
        self._k += 1
        return out
