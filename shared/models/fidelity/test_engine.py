"""Tests of engine/, with no capture: the shape of what the model does.

    python3.13 -B shared/models/fidelity/test_engine.py [--can-fail]

--can-fail breaks one rule at a time; the named test must then fail. Exit 0
pass, 1 fail. engine_check.py compares the model with the truck.
"""

import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import Clock, InterfaceError              # noqa: E402
from vtrux_models.engine import Engine                      # noqa: E402
from vtrux_models.engine import engine as EN                # noqa: E402
from vtrux_models.fidelity import fuel_state as FS          # noqa: E402


def go(e, seconds, gen=None, dt=0.01, **inputs):
    """Run on; [(t from here, rpm, torque)] of each pass"""
    if gen is not None:
        e.set_input("gen_torque_nm", float(gen))
    for k, v in inputs.items():
        e.set_input(k, v)
    out, t0 = [], e.clock.now()
    for _ in range(int(round(seconds / dt))):
        e.clock.advance(dt)
        e.step()
        out.append((e.clock.now() - t0, e.rpm, e.torque_nm))
    return out


def running(rpm=750.0, idle=750.0, gen=-33.0, extra=False):
    e = Engine(Clock(), idle_rpm=idle, rpm=rpm)
    e.set_input("gen_torque_nm", gen)
    e.set_input("extra_fuel", extra)
    return e


def at_rest():
    e = Engine(Clock(), idle_rpm=750.0)
    e.set_input("extra_fuel", False)
    return e


def t_undriven():
    """The generator's torque and the state must be driven: neither has a default."""
    def refused(**inputs):
        e = Engine(Clock(), rpm=1700.0)
        for k, v in inputs.items():
            e.set_input(k, v)
        e.clock.advance(0.01)
        try:
            e.step()
        except InterfaceError:
            return sorted(e.undriven())
        return None
    return (refused() == ["extra_fuel", "gen_torque_nm"] and refused(gen_torque_nm=0.0) == ["extra_fuel"]
            and refused(extra_fuel=False) == ["gen_torque_nm"] and refused(gen_torque_nm=0.0, extra_fuel=True) is None)


def t_newton():
    """What the shaft gains is what the two torques give it, over the inertia."""
    e = running(2000.0, gen=30.0)
    n0, r = e.rpm, go(e, 1.0, dt=0.002)
    area = sum(t + 30.0 for _t, _n, t in r) * 0.002
    return abs((e.rpm - n0) * EN.RPM * 0.26 - area) < 0.02


def t_rest():
    """The first crank stage, 41 Nm, does not turn it; no torque makes it turn
    backwards."""
    e = at_rest()
    a = go(e, 1.0, 41.0)
    b = go(e, 1.0, -200.0)
    return all(n == 0 for _t, n, _q in a + b) and not e.running


def crank(e):
    """The VCM's request, by speed as on the truck: a peak to 200 rpm, a dip, and
    a peak to 500 rpm, then little to 900. (time of the first peak, lowest speed in
    the dip, time of the second)"""
    def until(rpm, gen):
        n = 0
        while e.rpm < rpm and n < 60:
            go(e, 0.01, gen)
            n += 1
        return n / 100
    a = until(200, 210.0)
    dip = min(n for _t, n, _q in go(e, 0.13, 30.0))
    b = until(500, 200.0)
    until(900, 30.0)
    return a, dip, b


def t_start():
    """The VCM's crank torque turns it past 200 rpm in 0.05 to 0.15 s, it fires,
    overshoots and settles at its idle speed."""
    e = at_rest()
    first, dip, second = crank(e)
    b = go(e, 1.0, 0.0)
    c = go(e, 10.0, -33.0)
    return (0.03 < first < 0.15 and dip < 150 and second < 0.5 and e.running
            and 1000 < max(n for _t, n, _q in b) < 1400
            and all(abs(n - 750) < 25 for t, n, _q in c if t > 6))


def t_idle_load():
    """At reading 0 it makes what the generator takes, at its own idle speed."""
    for idle in (546.0, 750.0, 1060.0):
        for gen in (-36.0, -25.0, -10.0):
            e = running(idle, idle, gen)
            r = go(e, 12.0)[-100:]
            if not all(abs(n - idle) < 15 and abs(q + gen) < 1.5 for _t, n, q in r):
                return False
    return True


def t_small_reading():
    """Up to 6 counts of throttle reading, the ECM does as at 0, also over its
    idle speed."""
    a, b = running(1700.0), running(1700.0)
    return go(a, 5.0) == go(b, 5.0, throttle_pct=6 / 2.55)


def t_push_fueled():
    """45 Nm at reading 0 with extra fuel speeds it up past 2500 rpm; the same
    with the fuel off does not."""
    a, b = running(1400.0, extra=True), running(1400.0)
    fueled, cut = go(a, 4.0, 45.0), go(b, 4.0, 45.0, fueling=0.0)
    return fueled[-1][1] > 2500 and max(n for _t, n, _q in cut) < 1700


def t_runaway():
    """43 Nm at reading 0 with extra fuel carries it from 1800 rpm over 4500: no
    speed on the way holds it. With the fuel off it slows down from there. In the
    normal state the same torque takes it to 3174 rpm in 3 s, and with extra fuel to 4596."""
    e = running(1800.0, extra=True)
    top = go(e, 6.0, 43.0)[-1][1]
    if go(running(1800.0), 3.0, 43.0)[-1][1] > 3500 or go(running(1800.0, extra=True), 3.0, 43.0)[-1][1] < 4300:
        return False
    return top > 4500 and go(e, 1.0, 43.0, fueling=0.0)[-1][1] < top - 500


def t_fueling():
    """Between its ends the torque goes in proportion to the fueling."""
    q = []
    for f in (0.0, 0.25, 0.5, 1.0):
        e = running(2000.0, gen=30.0)
        go(e, 0.5, fueling=f)
        e.rpm, e.air_nm = 2000.0, EN.floor_torque(2000.0)
        e.clock.advance(0.001)
        e.step()
        q.append(e.torque_nm)
    d = q[3] - q[0]
    return d > 15 and abs(q[1] - q[0] - 0.25 * d) < 0.5 and abs(q[2] - q[0] - 0.5 * d) < 0.5


def t_four_cylinders():
    """Four of the six cylinders: less drag with the fuel off, a higher floor, and
    less torque with the throttle open. All six is the default."""
    def torque(four, fueling, pct):
        e = running(1700.0, gen=40.0 if pct == 0 else -90.0)
        e.governor_nm = -100.0
        for _ in range(100):
            go(e, 0.01, fueling=fueling, throttle_pct=pct, **({} if four is None else {"four_cylinders": four}))
            e.rpm = 1700.0
        return e.torque_nm
    d = [torque(True, *a) - torque(False, *a) for a in ((0.0, 0.0), (1.0, 0.0), (1.0, 18.0))]
    return (abs(d[0] - EN.FOUR_CUT_NM) < 0.3 and abs(d[1] - EN.FOUR_FLOOR_NM) < 0.3 and abs(d[2] - EN.FOUR_MAP_NM) < 0.3
            and d[0] > 5 and d[1] > 2 and d[2] < -10 and torque(None, 0.0, 0.0) == torque(False, 0.0, 0.0))


def t_extra_fuel():
    """Extra fuel lifts the floor, from 1500 rpm on by 5 Nm or more. It changes nothing
    with the throttle open, at an idle that carries a load, or with the fuel off."""
    def torque(rpm, extra, pct=0.0, **more):
        e = running(rpm, gen=40.0 if pct == 0 else -90.0, extra=extra)
        e.governor_nm = -100.0
        for _ in range(100):
            go(e, 0.01, throttle_pct=pct, **more)
            e.rpm = rpm
        return e.torque_nm
    for rpm in (1500.0, 1700.0, 2100.0, 2500.0, 3000.0, 4000.0, 4800.0):
        d = torque(rpm, True) - torque(rpm, False)
        if d < 5 or abs(d - EN.floor_torque(rpm, extra=True) + EN.floor_torque(rpm)) > 0.3:
            return False
    idle = [go(running(extra=x), 5.0)[-1] for x in (False, True)]
    same = all(abs(torque(1700.0, True, *a, **k) - torque(1700.0, False, *a, **k)) < 0.01 for a, k in (((18.0,), {}), ((5.0,), {}), ((), dict(fueling=0.0))))
    return same and idle[0] == idle[1]


def t_fuel_state():
    """fuel_state.py tells the state and the share from a made-up fuel flow: normal,
    then extra fuel, then cylinders cut from it one after another, off, and extra again.
    A third cut away does not pass for the normal state, and a real change to it does."""
    def told(per, rpm=2000.0, four=0.0, app=0.0):
        n = len(per)
        cut = (np.array(per) == 0).astype(float)
        s, x = FS.fuel_state(np.full(n, rpm), np.full(n, app), cut, np.full(n, four), np.array(per, float) * rpm / 1000)
        return s[FS.LATE:], x[FS.LATE:]
    s, x = told([320] * 50 + [425] * 50 + [283] * 10 + [142] * 10 + [0] * 50 + [425] * 53)
    if not (x[:50].max() == 0 and x[50:170].min() == 1 and s[:100].min() == 1 and abs(s[100:110] - 2 / 3).max() < 0.01
            and abs(s[110:120] - 1 / 3).max() < 0.01 and s[120:170].max() == 0 and s[170:].min() == 1 and x[170:].min() == 1):
        return False
    s, x = told([425] * 50 + [320] * 60 + [160] * 10 + [0] * 23)
    if not (x[:50].min() == 1 and x[50:].max() == 0 and s[:110].min() == 1 and abs(s[110:120] - 0.5).max() < 0.01):
        return False
    s, x = told([290] * 53, four=1.0)
    fast = told([425 * 1.33] * 53, rpm=4500.0)[1].min() == 1 and told([320 * 1.33] * 53, rpm=4500.0)[1].max() == 0
    open_ = told([425] * 30 + [0] * 23, app=20.0)
    gap = told([320] * 20 + [np.nan] * 5 + [320] * 28)
    return (x.min() == 1 and s.min() == 1 and fast and open_[1].max() == 0 and open_[0][:30].min() == 1 and open_[0][30:].max() == 0
            and np.isnan(gap[0][20:25]).all() and np.isfinite(gap[0][:20]).all())


def t_shift():
    """ecm_shift_nm adds to the fueled torque in full, both ways. With the fuel
    off the ECM can only take."""
    def torque(shift, fueling):
        e = running(2000.0, gen=30.0)
        go(e, 0.2, fueling=fueling, ecm_shift_nm=shift)
        e.rpm, e.air_nm = 2000.0, EN.floor_torque(2000.0)
        e.clock.advance(0.0001)
        e.step()
        return e.torque_nm
    on, off = torque(0.0, 1.0), torque(0.0, 0.0)
    return (abs(torque(20.0, 1.0) - on - 20) < 0.2 and abs(torque(-15.0, 1.0) - on + 15) < 0.2
            and abs(torque(20.0, 0.0) - off) < 0.2 and abs(torque(-15.0, 0.0) - off + 15) < 0.2)


def t_throttle_lag():
    """After a step of the throttle wire: nothing for 0.05 s, 63 % of the change
    0.07 s later."""
    e = running(1700.0, gen=-120.0)
    go(e, 0.5, throttle_pct=20.0)
    q0, r = None, []
    e.set_input("throttle_pct", 35.0)
    for _ in range(300):
        e.rpm = 1700.0
        e.clock.advance(0.002)
        e.step()
        q0 = e.torque_nm if q0 is None else q0
        r.append(e.torque_nm)
    end = r[-1]
    first = next(i for i, q in enumerate(r) if q > q0 + 0.5) * 0.002
    most = next(i for i, q in enumerate(r) if q > q0 + 0.632 * (end - q0)) * 0.002
    return end - q0 > 60 and 0.045 < first < 0.055 and 0.110 < most < 0.130


def follow(e, rpm, seconds=1.5):
    """The torque each 2 ms, the shaft held at a speed; s until 63 % of the way"""
    r = []
    for _ in range(int(seconds / 0.002)):
        e.rpm = rpm
        e.clock.advance(0.002)
        e.step()
        r.append(e.torque_nm)
    return next((i for i, q in enumerate(r) if abs(q - r[0]) > 0.632 * abs(r[-1] - r[0])), 0) * 0.002


def t_closing_lag():
    """As the throttle shuts, the torque falls with 0.28 s. It falls with 0.07 s as the
    throttle closes to a reading that is still over 17 %, and at a shut throttle
    with no closing before."""
    def closing(to):
        e = running(1700.0, gen=-120.0)
        e.governor_nm = -100.0
        e.set_input("throttle_pct", 35.0)
        follow(e, 1700.0, 0.8)
        e.set_input("throttle_pct", to)
        return follow(e, 1700.0)
    e = running(1300.0, gen=40.0)
    e.governor_nm = -100.0
    follow(e, 1300.0)
    return 0.32 < closing(0.0) < 0.34 and 0.11 < closing(20.0) < 0.13 and 0.06 < follow(e, 2100.0) < 0.08


def t_run_down():
    """After a closing the governor keeps what it has learned until the speed is
    within 100 rpm of idle. If the speed stays further up, it learns again."""
    def shut(gen):
        e = running(1700.0, gen=-110.0)
        for _ in range(100):
            go(e, 0.01, throttle_pct=20.0)
            e.rpm = 1700.0
        go(e, 0.01, gen, throttle_pct=0.0)
        return e
    a, b = shut(-36.0), shut(-5.0)
    kept = a.governor_nm
    while a.rpm > 870:
        go(a, 0.01)
    same = a.governor_nm == kept
    return same and abs(go(a, 10.0)[-1][1] - 750) < 25 and abs(go(b, 25.0)[-1][1] - 750) < 25


def t_stall():
    """Pulled under 240 rpm it stops for good; let go above that, it comes back."""
    a, b = running(), running()
    while a.rpm > 200:
        go(a, 0.01, -300.0)
    while b.rpm > 300:
        go(b, 0.01, -150.0)
    go(a, 3.0, 0.0)
    go(b, 5.0, -25.0)
    return a.rpm == 0 and not a.running and b.running and b.rpm > 600


def t_run_input():
    """run False: it runs down to rest and does not fire again, also cranked."""
    e = running()
    go(e, 3.0, 0.0, run=False)
    still = e.rpm == 0 and not e.running
    go(e, 0.6, 200.0)
    return still and not e.running


def t_step_size():
    """A harness that passes every 2 ms and one that passes every 20 ms see the
    same engine."""
    a, b = running(1500.0), running(1500.0)
    x = go(a, 2.0, 40.0, dt=0.002)[-1][1]
    y = go(b, 2.0, 40.0, dt=0.020)[-1][1]
    return abs(x - y) < 2.0


TESTS = [v for k, v in sorted(globals().items()) if k.startswith("t_")]


def _set(name, value):
    return EN, name, value


def _turns_back(self, t, h, gen, fueling, shift, run, _was=Engine._shaft):
    _was(self, t, h, gen, fueling, shift, run)
    if not self.running and self.rpm == 0 and gen < -100:
        self.rpm = -1.0


def _no_shift(self, t, h, gen, fueling, shift, run, _was=Engine._shaft):
    _was(self, t, h, gen, fueling, 0.0, run)


def _all_or_nothing(self, t, h, gen, fueling, shift, run, _was=Engine._shaft):
    _was(self, t, h, gen, 1.0 if fueling > 0 else 0.0, shift, run)


def _fires_anyway(self, h, run, _was=Engine._ignite):
    _was(self, h, True)


def _all_cylinders(self, t, dt, _was=Engine._on_step):
    self.set_input("four_cylinders", False)
    _was(self, t, dt)


def _never_extra(self, t, dt, _was=Engine._on_step):
    self.set_input("extra_fuel", False)
    _was(self, t, dt)


def _floor_everywhere(self, pct, _was=Engine._demand):
    return _was(self, pct) + (5.0 if self.extra else 0.0)


def _one_step(self, t, dt, _was=Engine._on_step):
    was, EN.STEP_S = EN.STEP_S, 1.0
    try:
        _was(self, t, dt)
    finally:
        EN.STEP_S = was


def _always_closing(self, t, h, gen, fueling, shift, run, _was=Engine._shaft):
    self._closing_s = 1.0
    _was(self, t, h, gen, fueling, shift, run)


def _rests_for_good(self, h, slowing, _was=Engine._learn):
    _was(self, h, True)


CAN_FAIL = [         # what, (where, name, value), the test that must fail
    ("a default for the shaft's torque", (Engine, "INPUTS", dict(Engine.INPUTS, gen_torque_nm=EN.Signal("Nm", "", 0.0))), "t_undriven"),
    ("a default for the state", (Engine, "INPUTS", dict(Engine.INPUTS, extra_fuel=EN.Signal("bool", "", False))), "t_undriven"),
    ("another inertia", _set("INERTIA", 0.185), "t_newton"),
    ("no compression at rest", _set("TURN_NM", 0.0), "t_rest"),
    ("a shaft that turns back", (Engine, "_shaft", _turns_back), "t_rest"),
    ("it never fires", _set("FIRE_RPM", 9999.0), "t_start"),
    ("compression at the first turn only", _set("TURN_RPM", 100.0), "t_start"),
    ("an overshoot too high", _set("FLARE_NM", 120.0), "t_start"),
    ("a governor that does not learn", _set("GOV_I", 0.0), "t_idle_load"),
    ("idling at reading 0 only", _set("IDLE_PCT", 0.0), "t_small_reading"),
    ("a floor that holds 45 Nm", _set("EXTRA_NM", (-46.0,) * len(EN.EXTRA_NM)), "t_push_fueled"),
    ("a floor that runs on in a straight line", _set("EXTRA_NM", tuple(5.1 - 0.01176 * n for n in EN.FLOOR_RPM)), "t_runaway"),
    ("a normal state that runs away too", _set("FLOOR_NM", EN.EXTRA_NM), "t_runaway"),
    ("the state not looked at", (Engine, "_on_step", _never_extra), "t_extra_fuel"),
    ("extra fuel that helps everywhere", (Engine, "_demand", _floor_everywhere), "t_extra_fuel"),
    ("the state by the fuel, with no look ahead", (FS, "SOON", 0), "t_fuel_state"),
    ("the state by the fuel, one line at every speed", (FS, "BY_RPM", ((2700, 4300), (1.0, 1.0))), "t_fuel_state"),
    ("the state by the fuel, the same line on four cylinders", (FS, "EXTRA", (375, 375)), "t_fuel_state"),
    ("no drag with the fuel off", _set("CUT_NM", (0.0,) * len(EN.CUT_NM)), "t_push_fueled"),
    ("fueling all or nothing", (Engine, "_shaft", _all_or_nothing), "t_fueling"),
    ("four cylinders drag as all six do", _set("FOUR_CUT_NM", 0.0), "t_four_cylinders"),
    ("four cylinders make what all six do", _set("FOUR_MAP_NM", 0.0), "t_four_cylinders"),
    ("the mode not looked at", (Engine, "_on_step", _all_cylinders), "t_four_cylinders"),
    ("no shift", (Engine, "_shaft", _no_shift), "t_shift"),
    ("no throttle delay", _set("THROTTLE_DELAY_S", 0.0), "t_throttle_lag"),
    ("a slow manifold", _set("AIR_LAG_S", 0.2), "t_throttle_lag"),
    ("a throttle that shuts as fast as it opens", _set("SHUT_LAG_S", 0.07), "t_closing_lag"),
    ("the closing's lag at every reading", _set("SHUT_PCT", 100.0), "t_closing_lag"),
    ("the closing's lag with no closing", (Engine, "_shaft", _always_closing), "t_closing_lag"),
    ("a governor that learns in the run-down", _set("LEARN_RPM", 1e9), "t_run_down"),
    ("one that waits for the last rpm", _set("SLOWING_NM", 0.0), "t_run_down"),
    ("one that rests as long as the speed is up", (Engine, "_learn", _rests_for_good), "t_run_down"),
    ("an engine that never stalls", _set("STALL_RPM", 0.0), "t_stall"),
    ("one that stalls early", _set("STALL_RPM", 400.0), "t_stall"),
    ("run not looked at", (Engine, "_ignite", _fires_anyway), "t_run_input"),
    ("one step a pass", (Engine, "_on_step", _one_step), "t_step_size"),
]


def ok(test):
    try:
        return bool(test())
    except Exception as e:
        print("      %s: %s: %s" % (test.__name__, type(e).__name__, e))
        return False


def main():
    bad = [t.__name__ for t in TESTS if not ok(t)]
    for t in TESTS:
        print("%-5s %s" % ("FAIL" if t.__name__ in bad else "ok", t.__name__))
    if "--can-fail" in sys.argv[1:]:
        caught = 0
        for what, (where, name, value), test in CAN_FAIL:
            was = getattr(where, name)
            setattr(where, name, value)
            try:
                got = test not in bad and not ok(globals()[test])
            finally:
                setattr(where, name, was)
            caught += got
            print("%-5s %s: %s fails" % ("ok" if got else "MISS", what, test))
        print("can-fail: %d of %d mutants caught" % (caught, len(CAN_FAIL)))
        bad += ["can-fail"] * (caught < len(CAN_FAIL))
    print("RESULT: engine tests: %s, %d tests" % ("FAIL " + " ".join(bad) if bad else "PASS", len(TESTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
