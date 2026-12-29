"""The VCM's speed loop: the generator torque it asks for on 0x051 while the
engine runs, by the shaft's speed, the speed reference and the throttle reading.
vcm.md, "The speed loop", says what it rests on.

  idle    reference 1000 rpm and a reading of 0 to 6 counts: a fixed line by
          speed. The VCM does not hold 1000 rpm there
  load    minus the torque it expects of the engine at this throttle, less Kp and
          Ki on the speed's error; never past the limits for this throttle and
          for this speed, and not weaker than LEAST_NM when the engine is slow

Torque is in Nm, below 0 when the generator brakes the engine. Speed is in rpm.
"""

PERIOD_S = 0.010                 # one 0x051
COUNTS = 2.55                    # of the throttle reading, for 1 %
IDLE_REF, IDLE_COUNTS = 1000, 6

IDLE_RPM = (500, 530, 550, 570, 590, 610, 630, 650, 670, 690, 710, 750, 1000, 5000)
IDLE_NM = (-25.0, -25.5, -25.6, -26.0, -27.6, -28.9, -30.2, -31.5, -33.1, -33.6, -33.8, -34.0, -35.3, -56.26)

KP, KI = 0.0111, 0.022           # Nm per rpm, and per rpm and second
DELAY, LAG_S = 15, 0.21          # frames from the throttle to the torque; then a lag
# by throttle reading in counts: the torque it expects, the most it asks for, the least
FF_AT = (0, 22, 35, 50, 65, 80, 100, 120, 150, 255)
FF_NM = (-20, -2, -21, -105, -149, -188, -229, -274, -329, -329)
MOST_AT = (0, 6, 22, 30, 40, 50, 58, 69, 75, 80, 90, 100, 112, 122, 130, 140, 152)
MOST_NM = (-43, -43, -75, -98, -138, -180, -224, -231, -237, -252, -258, -266, -280, -292, -304, -325, -350)
SLOW_RPM = (500, 600, 680, 760, 850, 950, 1075, 1225, 1400)     # and the most by speed
SLOW_NM = (-25, -38, -53, -80, -110, -178, -264, -300, -350)
LEAST_AT = (0, 7, 24, 30, 40, 50, 60, 70, 80, 100, 130, 200)
LEAST_NM = (0, -11, -13, -44, -64, -104, -132, -170, -214, -258, -270, -330)


def interp(x, xs, ys):
    """ys over xs at x, held at the ends"""
    if x <= xs[0]:
        return ys[0]
    for i in range(1, len(xs)):
        if x < xs[i]:
            f = (x - xs[i - 1]) / (xs[i] - xs[i - 1])
            return ys[i - 1] + f * (ys[i] - ys[i - 1])
    return ys[-1]


def idle_nm(rpm):
    """The idle line: the torque at reference 1000 with the throttle closed."""
    return interp(rpm, IDLE_RPM, IDLE_NM)


def is_idle(ref, pct):
    return ref == IDLE_REF and pct * COUNTS <= IDLE_COUNTS + 0.01


class SpeedLoop(object):
    """step() once for each 0x051 gives the torque it asks for."""

    def __init__(self):
        self.reset()

    def reset(self):
        self._pct = [0.0] * (DELAY + 1)
        self._ff = FF_NM[0]
        self._err = 0.0
        self._sum = 0.0          # Nm: the integral

    def step(self, rpm, ref, pct):
        now = max(0.0, min(100.0, pct)) * COUNTS
        self._pct = self._pct[1:] + [now]
        a, err = PERIOD_S / LAG_S, rpm - ref
        self._ff += a * (interp(self._pct[0], FF_AT, FF_NM) - self._ff)
        self._err += a * (err - self._err)
        if is_idle(ref, pct):
            self._sum = 0.0
            return idle_nm(rpm)
        most = max(interp(now, MOST_AT, MOST_NM), interp(rpm, SLOW_RPM, SLOW_NM))
        least = interp(now, LEAST_AT, LEAST_NM)
        nm = self._ff - KP * self._err - self._sum
        # the integral rests while a limit holds the torque
        if not ((nm < most and err > 0) or (nm > least and err < 0)):
            self._sum += KI * err * PERIOD_S
        return max(most, min(max(least, most), nm))
