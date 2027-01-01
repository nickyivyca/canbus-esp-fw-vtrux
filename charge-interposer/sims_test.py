"""Tests the simulators against spec 9's behaviour (tester, 2026-10-08).

Driven directly -- no bus, no processes -- so each behaviour is checked in
isolation and against the spec's MEASURED RANGE, not the sim's own constant.

From 2026-12-28 the models are the modeler's, from the pinned shared/models
(the charge-interposer reviewer's batch: vehicle_sim.py and charger_sim.py
keep only the processes, their bus I/O and command lines). The behaviour
checks below drive the pinned models through their interface (MODELS.md)
and change nothing in them; their can-fails set a model's module constant
or subclass a model in this process only. The BMS's permission curve and the
loads' steps are no longer tested here: the modeler's fid-charge-permission
and test_model_load_steps hold them. The process parts are tested here: the
command line reaching the models (make_truck, make_charger), the
--stale-wake-soc-s refusal, --aux-step's parse and the AUX_STEP match with
the loads' log lines, SilenceStop and the repeat's wall stamp. So are the
models' log lines that run_scenario's patterns read (log_line_problems) and
the ids on the vehicle segment (2026-12-29, with shared/models 2026.12.28.15).
VCU, in the older text below, is the VCM.

vehicle_sim (the VCU's reaction to the charger leaving state 12, by
shutdownSource; user, 2026-10-07 / 2026-10-08):
  - 11 with vehicleConnected dropped: flow 0 after 0.8-1.1 s;
  - 3: 0.2-0.7 s; 4: ~0.15 s (the BMS's EPO leads);
  - 11 with the plug still in: flow kept on for 84 s, then flow 0 and
    STAND_BY of its own; and if the plug comes out first, the handle-pull
    reaction runs from that edge;
  - 0 and 1 are ridden through; 14 is never the cause of an ending (user,
    2026-12-31), so it is not reacted to; any other source is a simulator
    error, not reacted to;
  - STAND_BY follows the flow drop out of the hold by ~250 ms.
charger_sim (BELINV_chargePilotOnlineTime; user, 2026-10-08):
  - the timer holds at the handle pull and returns to 0 after the VCM's
    STAND_BY, on the bus within the corpus's 1.3 s; with no STAND_BY it
    holds; a replug restarts it at 0;
  - --stop11-at: 15 with shutdownSource 11 and vehicleConnected still 1,
    delivering nothing.

Each problems function takes an override that builds a wrong sim, and
test_*_can_fail requires it to report a problem.

Run:  python charge-interposer/sims_test.py
"""

import contextlib
import logging
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import protocol as P               # noqa: E402
import vehicle_sim as VS           # noqa: E402  (puts the pinned models on sys.path)
import charger_sim as CS           # noqa: E402

from vtrux_models import Clock                          # noqa: E402
from vtrux_models.charger import Charger                # noqa: E402
from vtrux_models.charger import charger as CHGM        # noqa: E402
from vtrux_models.loads import loads as LOADSM          # noqa: E402
from vtrux_models.pack import Pack                      # noqa: E402
from vtrux_models.vcm import VCM, ChargeControl         # noqa: E402
from vtrux_models.vcm import charge_control as CCM      # noqa: E402

logging.disable(logging.CRITICAL)
failures = 0

STEP = 0.01                         # 10 ms of sim time per update


def check(cond, what):
    global failures
    print(("  ok  " if cond else "FAIL  ") + what)
    if not cond:
        failures += 1


# --- vehicle_sim -------------------------------------------------------------

def charge_control(cls=None, evap=False, **kw):
    """The VCM's charge control on its own: a VCM made around it, which
    gives it the clock and the evap flag. `cls` replaces ChargeControl."""
    return VCM(Clock(), evap=evap,
               charge_control=(cls or ChargeControl)(**kw)).charge_control


def vcu_reaction(src, veh_conn, unplug_after=None, horizon=120.0):
    """A VCM in its mode-3 hold sees the charger leave 12 at t=10 s with
    `src`, or the BMS's EPO when `src` is "EPO"; -> (flow-drop delay or
    None, STAND_BY gap or None)."""
    v = charge_control()
    v.start(0.0)
    v.on_charger(0.5, P.CHG_STATE_CHARGING, 0, 1)
    v._complete(1.0)                        # into the hold
    t0 = 10.0
    t = t0
    conn = veh_conn
    while t < t0 + horizon:
        if unplug_after is not None and t >= t0 + unplug_after:
            conn = 0
        if src != "EPO":
            v.on_charger(t, P.CHG_STATE_FAULT, src, conn)
        elif t == t0:
            v.on_epo(t)
        v.update(t, STEP, 80.0, 100.0)
        if v.standby_t is not None:
            break
        t += STEP
    drop = None if v.flow_off_t is None else v.flow_off_t - t0
    gap = (None if v.standby_t is None or v.flow_off_t is None
           else v.standby_t - v.flow_off_t)
    return drop, gap


def vcu_problems(table=None, plug_in_s=None):
    saved = (dict(CCM.REACT_BY_SOURCE), CCM.SOURCE11_PLUG_IN_S)
    if table is not None:
        CCM.REACT_BY_SOURCE.clear()
        CCM.REACT_BY_SOURCE.update(table)
    if plug_in_s is not None:
        CCM.SOURCE11_PLUG_IN_S = plug_in_s
    probs = []
    try:
        tol = STEP * 1.5
        # source 4: the VCM follows the BMS's EPO, before the charger stops
        # (spec 9, user 2026-12-28)
        for src, lo, hi in ((11, 0.8, 1.1), (3, 0.2, 0.7),
                            ("EPO", 0.1, 0.2)):
            drop, gap = vcu_reaction(src, 0)
            if drop is None or not lo - tol <= drop <= hi + tol:
                probs.append("source %s: flow 0 after %s s, spec %.2f-%.2f s"
                             % (src, drop, lo, hi))
            if gap is None or abs(gap - 0.25) > 0.02:
                probs.append("source %s: STAND_BY %s s after the flow drop "
                             "out of the hold, spec ~0.25 s" % (src, gap))
        drop, gap = vcu_reaction(11, 1, horizon=120.0)
        if drop is None or abs(drop - 84.0) > tol:
            probs.append("source 11, plug in: flow 0 after %s s, spec 84 s"
                         % drop)
        if gap is None:
            probs.append("source 11, plug in: no STAND_BY of its own")
        drop, _gap = vcu_reaction(11, 1, unplug_after=30.0)
        if drop is None or not 30.8 - tol <= drop <= 31.1 + tol:
            probs.append("source 11, plug in, then the plug out at +30 s: "
                         "flow 0 after %s s, spec 30.8-31.1 s" % drop)
        # 14 with the plug out too: the charger shows it after a pull
        for src, conn in ((0, 1), (1, 1), (14, 1), (14, 0), (7, 1), (None, 1)):
            drop, _gap = vcu_reaction(src, conn, horizon=20.0)
            if drop is not None:
                probs.append("source %r, plug %s: flow dropped after %.2f s; "
                             "spec 9 rides 0 and 1 through, 14 ends no "
                             "session, and any other source is a simulator "
                             "error" % (src, "in" if conn else "out", drop))
    finally:
        CCM.REACT_BY_SOURCE.clear()
        CCM.REACT_BY_SOURCE.update(saved[0])
        CCM.SOURCE11_PLUG_IN_S = saved[1]
    return probs


# --- charger_sim -------------------------------------------------------------

def pilot_min(c):
    return P.decode(P.BEL, 0x18FFD8C0,
                    c.slow_frames()[0x18FFD8C0])["BELINV_chargePilotOnlineTime"]


def charger_run(standby_at=None, replug_at=None, until=130.0, delay=None):
    """30 min into a session, the handle pulled at 100 s -> [(t, minutes)]."""
    c = Charger(Clock())
    if delay is not None:
        c.pilot_reset_after_standby_s = delay
    c.on_command(P.enc_master(1, P.MODE_LOW_POWER), 0.0)
    c.pilot_online_s = 1800.0
    t = 99.0
    seen = []
    while t < until:
        if abs(t - 100.0) < STEP / 2:
            c.unplug(t)
        if standby_at is not None and abs(t - standby_at) < STEP / 2:
            c.on_command(P.enc_master(0, P.MODE_STANDBY), t)
        if replug_at is not None and abs(t - replug_at) < STEP / 2:
            c.replug(t)
        c.update(STEP, t)
        seen.append((round(t, 3), pilot_min(c)))
        t += STEP
    return seen


def first_zero(seen):
    for t, m in seen:
        if m == 0:
            return t
    return None


def charger_problems(delay=None):
    probs = []
    seen = charger_run(standby_at=101.0, delay=delay)
    at_pull = [m for t, m in seen if 100.0 <= t < 101.0]
    if not at_pull or min(at_pull) != 30:
        probs.append("the timer did not hold at 30 min between the pull and "
                     "the STAND_BY (%s)" % sorted(set(at_pull)))
    # `seen` is the timer itself. Its frame comes every SLOW_PERIOD_S, so the
    # first 0 on the bus is up to that much later: after the STAND_BY (spec
    # 9), and at most 1.3 s after it, the corpus's longest but one.
    z = first_zero(seen)
    if z is None or not (101.0 + STEP < z
                         and z + CHGM.SLOW_PERIOD_S <= 102.3 + STEP):
        probs.append("the timer goes to 0 at %s s, on the bus up to %.1f s "
                     "later; want it after the STAND_BY at 101.0 s, and on "
                     "the bus by 102.3 s" % (z, CHGM.SLOW_PERIOD_S))
    seen = charger_run(standby_at=None, until=140.0, delay=delay)
    if first_zero(seen) is not None:
        probs.append("with no STAND_BY the timer still went to 0 at %s s"
                     % first_zero(seen))
    seen = charger_run(standby_at=None, replug_at=120.0, delay=delay)
    z = first_zero(seen)
    if z is None or abs(z - 120.0) > 2 * STEP:
        probs.append("a replug at 120 s did not restart the timer at 0 "
                     "(first 0 at %s)" % z)
    return probs


def stop11_problems():
    c = Charger(Clock())
    c.on_command(P.enc_master(1, P.MODE_CHARGER), 0.0)
    c.set_input("pack_v", 400.0)
    t = 0.0
    while t < 5.0:
        c.update(STEP, t)
        t += STEP
    c.stop11_t = t
    while t < 8.0:
        c.update(STEP, t)
        t += STEP
    probs = []
    if (c.state, c.shutdown_source) != (P.CHG_STATE_FAULT, 11):
        probs.append("--stop11-at: state %d source %d, spec 15 / 11"
                     % (c.state, c.shutdown_source))
    if c.vehicle_connected != 1 or c.evse_connected != 1:
        probs.append("--stop11-at: connected flags dropped (%d/%d); the plug "
                     "is still in" % (c.vehicle_connected, c.evse_connected))
    if abs(c.current) > 0.05:
        probs.append("--stop11-at: still delivering %.2f A" % c.current)
    return probs


# --- charger_sim: the Bel's status-page cadence and fault-flag timing -------------

def cadence_problems(n=12):
    """0x18FFD4C0 goes out one page per 100 ms frame, rotating mux 0-3, so
    each page every 0.4 s with mux 3 just before mux 0 (measured on the Bel,
    charger_fault_flag_timing.txt); none of it in the slow frames."""
    c = Charger(Clock())
    seq = []
    for _ in range(n):
        d = c.frames().get(0x18FFD4C0)
        seq.append(None if d is None else
                   P.decode(P.BEL, 0x18FFD4C0, d)["BELINV_statusMultiplexer"])
    probs = []
    if seq != [i % 4 for i in range(n)]:
        probs.append("0x18FFD4C0 pages %s, not 0,1,2,3 repeating" % seq)
    if 0x18FFD4C0 in c.slow_frames():
        probs.append("0x18FFD4C0 still in the slow frames")
    return probs


def fault_timing(lead):
    """-> (t flag raised, t state left 12) for a fault injected at 10 s."""
    c = Charger(Clock())
    c.fault_flag_lead_s = lead
    c.on_command(P.enc_master(1, P.MODE_CHARGER), 0.0)
    c.set_input("pack_v", 400.0)
    t = 0.0
    t_flag = t_edge = None
    injected = False
    while t < 13.0:
        if not injected and t >= 10.0:
            c.inject_fault("inverter", t)
            injected = True
        c.update(STEP, t)
        if t_flag is None and c.fault_flags["inverter"]:
            t_flag = t
        if (t_edge is None and injected and c.state == P.CHG_STATE_FAULT
                and c.shutdown_source == 3):
            t_edge = t
        t += STEP
    return t_flag, t_edge


def fault_source_holds(repeat_low_power=True):
    """-> the shutdownSource values reported after the fault's state edge.
    The board trips on the flag (it leads the edge by 0.30 s) and repeats
    the VCU's standing Low Power to the charger; that mode change inside the
    flag's lead started charger_sim's benign mode-change dip (source 1),
    which then overwrote the fault's source 3 for good -- the VCU never
    reacted and fault-during-override ran to its limit (item 6, 2026-10-14).
    """
    c = Charger(Clock())
    c.fault_flag_lead_s = 0.3
    c.on_command(P.enc_master(1, P.MODE_CHARGER), 0.0)
    c.set_input("pack_v", 400.0)
    t, injected, repeated, edge, out = 0.0, False, False, False, []
    while t < 14.0:
        if not injected and t >= 10.0:
            c.inject_fault("inverter", t)
            injected = True
        if (repeat_low_power and injected and not repeated
                and c.fault_flags["inverter"]):
            c.on_command(P.enc_master(1, P.MODE_LOW_POWER), t)
            repeated = True
        c.update(STEP, t)
        if c.fault_t is not None:       # the fault's own state edge
            edge = True
        if edge:
            out.append(c.shutdown_source)
        t += STEP
    return out


def fault_flag_problems(lead=None, want_lo=0.1, want_hi=0.5):
    """Default: the flag leads the state edge by 0.1-0.5 s (16 of 19 source-3
    endings). want_lo/hi negative express the minority (flag after edge)."""
    t_flag, t_edge = fault_timing(0.3 if lead is None else lead)
    if t_flag is None or t_edge is None:
        return ["flag at %s, edge at %s" % (t_flag, t_edge)]
    d = t_edge - t_flag
    if not want_lo - STEP <= d <= want_hi + STEP:
        return ["flag leads the edge by %.2f s, wanted %.2f-%.2f s"
                % (d, want_lo, want_hi)]
    return []


# --- bus.py's multicast guard ----------------------------------------------------

def guard_problems():
    """bus._confine_to_host must FAIL CLOSED (2026-10-08): no reachable
    socket, or a TTL it cannot get to 0, is a SystemExit, never a silent
    return. A real UDP socket (never sent on) must pass and read TTL 0."""
    import socket
    import types
    import bus as B
    probs = []

    def refuses(b, fragment):
        try:
            B._confine_to_host(b)
        except SystemExit as e:
            return fragment in str(e), str(e)
        return False, "returned without raising"

    ns = types.SimpleNamespace
    for label, b in (("no _multicast", ns()),
                     ("_multicast without _socket", ns(_multicast=ns()))):
        okk, why = refuses(b, "cannot reach the multicast socket")
        if not okk:
            probs.append("a bus with %s: %s" % (label, why))

    class StuckTTL(object):
        def setsockopt(self, *a):
            pass

        def getsockopt(self, *a):
            return 1
    okk, why = refuses(ns(_multicast=ns(_socket=StuckTTL())),
                       "firmware/esp-development.md")
    if not okk or "TTL is 1" not in why:
        probs.append("a socket stuck at TTL 1: %s" % why)

    real = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        try:
            B._confine_to_host(ns(_multicast=ns(_socket=real)))
        except SystemExit as e:
            probs.append("a real UDP socket was refused: %s" % e)
        if real.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL) != 0:
            probs.append("a real UDP socket did not end at TTL 0")
    finally:
        real.close()
    return probs


# --- tests ---------------------------------------------------------------------

def measured():
    """The observed values the checks below judge, printed so a run file
    shows observed against the spec and not only ok."""
    out = []
    for src, lo, hi in ((11, 0.8, 1.1), (3, 0.2, 0.7), ("EPO", 0.1, 0.2)):
        drop, gap = vcu_reaction(src, 0)
        out.append("vehicle_sim source %s, plug out: flow 0 after %s s (spec "
                   "%.2f-%.2f s), STAND_BY %s s after it"
                   % (src, _f(drop), lo, hi, _f(gap)))
    drop, gap = vcu_reaction(11, 1, horizon=120.0)
    out.append("vehicle_sim source 11, plug in: flow 0 after %s s (spec 84 s), "
               "then its own STAND_BY %s s after it" % (_f(drop), _f(gap)))
    seen = charger_run(standby_at=101.0)
    held = sorted(set(m for t, m in seen if 100.0 <= t < 101.0))
    z = first_zero(seen)
    out.append("charger_sim pilot timer: %s min between the pull (100.0 s) "
               "and the STAND_BY (101.0 s); 0 at %s s, %s s after the "
               "STAND_BY, and on the bus up to %.1f s later (0.2-1.3 s in "
               "the corpus)"
               % (held, _f(z), _f(None if z is None else z - 101.0),
                  CHGM.SLOW_PERIOD_S))
    return out


def _f(x):
    return "-" if x is None else "%.2f" % x


def anchor_precision_problems(soc_fmt=None, sched=None):
    """The two lines the hold judge places a load step from (user,
    2026-10-23): vehicle_sim's SOC100 line and its 12 V load step line carry
    their sim time to the ms, and run_scenario's own regexes read it back to
    the ms; old logs (one decimal) still parse. `soc_fmt` / `sched` replace
    the format and the schedule class, for the can-fail."""
    import vehicle_sim as VS
    import run_scenario as RS
    fmt = soc_fmt or VS.SOC100_FMT
    cls = sched or LOADSM.AuxSchedule      # the loads model logs the step line
    probs = []
    m = RS.SOC100.search(fmt % 650.1234)
    if not m or abs(float(m.group(1)) - 650.123) > 0.0006:
        probs.append("the SOC100 line does not carry its time to the ms: %r"
                     % (fmt % 650.1234))
    s = cls(266.0, [(60.0, 136.0)])
    s.update(1000.0, 0.0)
    _a, lines = s.update(1060.0456, 0.0)
    got = [RS.AUX_STEP_AT.search(x) for x in lines]
    got = [float(g.group(3)) for g in got if g]
    if len(got) != 1 or abs(got[0] - 1060.046) > 0.0006:
        probs.append("the load step line does not carry its time to the ms: "
                     "%r" % lines)
    old = ("BMS: bcm_soc reads 100 % on the bus at t=650.0s\n"
           "12 V load step: 266.0 -> 136.0 W at t=900.0s (+200.0s after "
           "chg_max reached 0 A)")
    m = RS.SOC100.search(old)
    s2 = RS.AUX_STEP_AT.findall(old)
    if not m or float(m.group(1)) != 650.0 or s2 != [("266.0", "136.0",
                                                      "900.0")]:
        probs.append("an old (one-decimal) log no longer parses")
    return probs


def silence_problems(cls=None, scenarios=None):
    """vehicle_sim.SilenceStop (--stop-after-charger-silence-s, 2026-10-23):
    due only once a charger frame has been seen, and only after_s after the
    LAST one; a later frame restarts the count; None never stops. And the
    one scenario that silences the charger passes it, with a window that
    holds its 20 s silence boundary. `cls` / `scenarios` replace the class
    and run_scenario's table, for the can-fail."""
    import vehicle_sim as VS
    cls = cls or VS.SilenceStop
    probs = []
    s = cls(120.0)
    if s.due(5000.0):
        probs.append("due before any charger frame was seen")
    s.seen(10.0)
    if s.due(129.9):
        probs.append("due 119.9 s after the last frame (early)")
    if not s.due(130.0):
        probs.append("not due 120 s after the last frame")
    s.seen(200.0)
    if s.due(319.9):
        probs.append("a later frame did not restart the count")
    if not s.due(320.0):
        probs.append("not due 120 s after the later frame")
    n = cls(None)
    n.seen(0.0)
    if n.due(1e9):
        probs.append("None stops the run")
    if scenarios is None:
        import run_scenario as RS
        scenarios = RS.BY_NAME
    sc = scenarios.get("charger-silence-after-trip")
    v = list(sc.vehicle) if sc else []
    if "--stop-after-charger-silence-s" not in v:
        probs.append("charger-silence-after-trip does not pass "
                     "--stop-after-charger-silence-s")
    else:
        w = float(v[v.index("--stop-after-charger-silence-s") + 1])
        if w < 60.0:
            probs.append("charger-silence-after-trip's window %.0f s is "
                         "under 60 s (its silence boundary is at 20 s)" % w)
    others = [k for k, x in scenarios.items()
              if k != "charger-silence-after-trip"
              and "--stop-after-charger-silence-s" in x.vehicle]
    if others:
        probs.append("other scenarios pass it: %s" % others)
    return probs


class _Lines(logging.Handler):
    def __init__(self):
        logging.Handler.__init__(self)
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@contextlib.contextmanager
def model_lines(name):
    """The log lines of the pinned models' logger `name` while it is open
    -> [line], as vehicle_sim's and charger_sim's logs hold them."""
    h = _Lines()
    lg = logging.getLogger(name)
    lg.addHandler(h)
    was, level = logging.root.manager.disable, lg.level
    logging.disable(logging.NOTSET)
    lg.setLevel(logging.INFO)
    try:
        yield h.lines
    finally:
        logging.disable(was)
        lg.setLevel(level)
        lg.removeHandler(h)


def loads_lines(steps=((10.0, 136.0),), until=30.0):
    """The log lines of the pinned models' load schedule, run on virtual
    time with bcm_chg_max at 0 A from t=5 s -> [line]. This is what
    vehicle_sim's log holds, and what run_scenario reads."""
    clock = Clock()
    schedule = LOADSM.AuxSchedule(266.0, list(steps))
    with model_lines("vtrux_models.loads") as lines:
        while clock.now() < until:
            t = clock.advance(0.1)
            schedule.run(t, 0.0 if t >= 5.0 else 50.0)
    return lines


def aux_step_problems(rx=None, parse=None):
    """vehicle_sim --aux-step (spec 9's injected load steps): parse_aux_step
    takes DELAY:WATTS, both >= 0. And run_scenario.AUX_STEP and AUX_STEP_AT
    read the step line the pinned loads model logs, and the lines loads.md
    states, with the right values. `rx` (for AUX_STEP) and `parse` replace
    the harness's, for the can-fail."""
    import run_scenario as RS
    rx = rx or RS.AUX_STEP
    parse = parse or VS.parse_aux_step
    probs = []
    for bad in ("10:-1", "-1:10"):
        try:
            parse(bad)
            probs.append("parse_aux_step accepted %r" % bad)
        except ValueError:
            pass
    if parse("90:136") != (90.0, 136.0):
        probs.append("parse_aux_step('90:136') != (90.0, 136.0)")
    lines = loads_lines()
    steps = [ln for ln in lines if ln.startswith("12 V load step:")]
    if len(steps) != 1:
        probs.append("the loads model logged %d step lines, not 1: %r"
                     % (len(steps), lines))
    else:
        m = rx.search(steps[0])
        if m is None or m.groups() != ("266.0", "136.0", "10.0"):
            probs.append("AUX_STEP reads %r from the loads model's line %r"
                         % (m and m.groups(), steps[0]))
        at = RS.AUX_STEP_AT.findall(steps[0])
        zero = [float(ln.rsplit("t=", 1)[1].rstrip("s")) for ln in lines
                if ln.startswith("BMS: chg_max reached 0 A at t=")]
        if (len(at) != 1 or len(zero) != 1
                or abs(float(at[0][2]) - (zero[0] + 10.0)) > 0.11):
            probs.append("AUX_STEP_AT reads %r from %r, with chg_max at 0 A "
                         "from %r (the step 10 s after it)" % (at, steps[0], zero))
    if not any(ln.startswith("BMS: chg_max reached 0 A at t=") for ln in lines):
        probs.append("the loads model logged no 'chg_max reached 0 A' line: %r"
                     % lines)
    doc = os.path.join(os.path.dirname(LOADSM.__file__), "loads.md")
    with open(doc, encoding="utf-8") as f:
        stated = [ln.strip() for ln in f if ln.strip().startswith("12 V load step:")]
    if not stated:
        probs.append("loads.md states no step line")
    for ln in stated:
        if rx.search(ln) is None:
            probs.append("AUX_STEP does not read loads.md's line %r" % ln)
    return probs


def cli_problems(help_text=None):
    """Each model's switch is on vehicle_sim's command line, and B4's
    switch is not on charger_sim's (it went with its check, the user's Q3
    ruling). Moved here from sim_fidelity_test.test_model_cli (the
    charge-interposer reviewer, 2026-12-28). `help_text` {script: text}
    replaces the real --help, for the can-fail."""
    import subprocess
    probs = []
    for script, flags, gone in (
            ("vehicle_sim.py", ("--startup-transient", "--transient-hold-s",
                                "--stale-wake-soc", "--no-stale-wake-soc",
                                "--stale-wake-soc-s",
                                "--hold-dither", "--no-hold-dither",
                                "--restart-on-replug", "--aux-step",
                                "--capture"),
             ("--bms-reset-on-pull", "--log ")),
            ("charger_sim.py", ("--pilot-duty", "--evse-a", "--silent-at",
                                "--pull {quick,slow}",
                                "--fault-after-repeat-s"), ("--fault-retry",))):
        text = (help_text or {}).get(script)
        if text is None:
            p = subprocess.run([sys.executable, "-B", os.path.join(HERE, script),
                                "--help"], capture_output=True, text=True,
                               timeout=60)
            if p.returncode != 0:
                probs.append("%s --help exited %d" % (script, p.returncode))
            text = p.stdout
        missing = [f for f in flags if f not in text]
        if missing:
            probs.append("%s --help lacks %s" % (script, missing))
        still = [f for f in gone if f in text]
        if still:
            probs.append("%s --help still has %s" % (script, still))
    return probs


def refusal_problems(parse=None):
    """vehicle_sim refuses --stale-wake-soc-s with --no-stale-wake-soc, or at
    0 (exit 2, the reason named), and takes it with the stale SoC on. Moved
    here from sim_fidelity_test.test_model_b2a_extended (the
    charge-interposer reviewer, 2026-12-28). `parse` replaces
    vehicle_sim.parse_args, for the can-fail."""
    import io
    parse = parse or VS.parse_args
    probs = []
    for argv in (["--no-stale-wake-soc", "--stale-wake-soc-s", "60"],
                 ["--stale-wake-soc-s", "0"],
                 ["--stale-wake-soc", "--stale-wake-soc-s", "0"]):
        err = io.StringIO()
        code = None
        with contextlib.redirect_stderr(err):
            try:
                parse(argv)
            except SystemExit as e:
                code = e.code
        if code != 2 or "--stale-wake-soc-s needs" not in err.getvalue():
            probs.append("%s: exit %r, %r" % (" ".join(argv), code,
                                              err.getvalue()[-120:]))
    try:
        a = parse(["--stale-wake-soc-s", "60"])
        if a.stale_wake_soc_s != 60.0:
            probs.append("--stale-wake-soc-s 60 read as %r" % a.stale_wake_soc_s)
    except SystemExit as e:
        probs.append("--stale-wake-soc-s 60 with the stale SoC on refused (%r)"
                     % e.code)
    return probs


def wiring_problems(make_truck=None, make_charger=None):
    """The command line reaches the pinned models: vehicle_sim.make_truck
    and charger_sim.make_charger. The defaults are the rulings' (B1 off;
    B2a, B2b (a slow pull), B3 on); each switch sets its model; with no --evse-a the
    charger takes its limit from --pilot-duty (Charger(evse_a=None), from
    the move). The functions are replaced for the can-fail."""
    make_truck = make_truck or VS.make_truck
    make_charger = make_charger or CS.make_charger
    probs = []

    def truck(*argv):
        return make_truck(VS.parse_args(list(argv)), Clock())
    t = truck()
    cc = t.vcm.charge_control
    got = (cc.startup_transient, t.bms.stale_wake,
           cc.hold_dither, cc.evap, cc.no_standby,
           cc.restart_on_replug, cc.hvil_early)
    if got != (False, True, True, False, False, False, False):
        probs.append("defaults (B1, B2a, B3, evap, no_standby, "
                     "restart_on_replug, hvil_early) are %r" % (got,))
    t = truck("--startup-transient", "--transient-hold-s", "71.6",
              "--no-stale-wake-soc", "--no-hold-dither", "--evap", "--soc", "83",
              "--no-standby-on-unplug", "--restart-on-replug",
              "--hvil-before-flow-drop", "--bms-stuck-chg-max", "12.5",
              "--p12-w", "266", "--aux-step", "60:136", "--aux-step", "120:60",
              "--outlier-cell", "7", "--outlier-pct", "-2.5")
    want = dict(startup_transient=True, transient_hold_s=71.6, stale_wake=False,
                hold_dither=False, evap=True,
                above_ceiling_start=True, no_standby=True,
                restart_on_replug=True, hvil_early=True, stuck_chg_max=12.5,
                p12_w=266.0, steps=[(60.0, 136.0), (120.0, 60.0)],
                vcm_evap=True, soc=83.0)
    cc = t.vcm.charge_control
    got = dict(startup_transient=cc.startup_transient,
               transient_hold_s=cc.transient_hold_s,
               stale_wake=t.bms.stale_wake,
               hold_dither=cc.hold_dither, evap=cc.evap,
               above_ceiling_start=cc.above_ceiling_start,
               no_standby=cc.no_standby,
               restart_on_replug=cc.restart_on_replug,
               hvil_early=cc.hvil_early, stuck_chg_max=t.bms.stuck_chg_max,
               p12_w=t.loads.p12_w, steps=list(t.schedule.steps),
               vcm_evap=t.vcm.evap, soc=round(t.pack.soc_pct, 1))
    for k in want:
        if got[k] != want[k]:
            probs.append("make_truck: %s is %r, the command line says %r"
                         % (k, got[k], want[k]))
    t = truck("--stale-wake-soc-s", "60", "--bms-fault-at", "30",
              "--bms-fault-kind", "epo")
    if (t.bms.wake_soc_s, t.bms.fault_at, t.bms.fault_kind) != (60.0, 30.0, "epo"):
        probs.append("make_truck: the BMS's wake_soc_s/fault_at/fault_kind are "
                     "%r" % ((t.bms.wake_soc_s, t.bms.fault_at, t.bms.fault_kind),))
    ap = CS.build_parser()
    for argv, evse in (([], 16.0), (["--pilot-duty", "26"], 8.0),
                       (["--pilot-duty", "26", "--evse-a", "6.5"], 6.5)):
        c = make_charger(ap.parse_args(argv), Clock())
        if abs(c.evse_a - evse) > 1e-9:
            probs.append("make_charger %s: evse_a %r, want %r" % (argv, c.evse_a, evse))
    c = make_charger(ap.parse_args([]), Clock())
    if c.pilot_reset_after_standby_s != Charger(Clock()).pilot_reset_after_standby_s:
        probs.append("make_charger: with no --pilot-reset-after-standby-s it is "
                     "%r s, not the model's own" % c.pilot_reset_after_standby_s)
    for argv, want_s in (([], 2.4), (["--pull", "slow"], 2.4),
                         (["--pull", "quick"], 0.4)):
        c = make_charger(ap.parse_args(argv), Clock())
        if c.pilot_lost_s != want_s:
            probs.append("make_charger %s: the pilot is lost %r s after the "
                         "pull, want %r" % (argv, c.pilot_lost_s, want_s))
    c = make_charger(ap.parse_args(["--hold-a", "5", "--pilot-start-min", "3",
                                    "--pilot-reset-after-standby-s", "1.1",
                                    "--fault-flag-lead-s", "-0.2"]), Clock())
    got = (c.hold_a, c.pilot_start_min, c.pilot_reset_after_standby_s,
           c.fault_flag_lead_s)
    if got != (5.0, 3, 1.1, -0.2):
        probs.append("make_charger: hold_a, pilot_start_min, "
                     "pilot_reset_after_standby_s, fault_flag_lead_s are %r" % (got,))
    return probs


def repeat_wall_problems(cls=None):
    """charger_sim.RepeatWall: the 4.1 stimuli count WALL seconds from the
    first pass that sees the model's repeat stamp (Charger.repeat_seen_t,
    on the model's clock from the move), and a later stamp does not move
    it. `cls` replaces it, for the can-fail."""
    w = (cls or CS.RepeatWall)()
    probs = []
    if w.seen(None, 10.0) is not None or w.since(11.0) is not None:
        probs.append("stamped before the model saw the repeat")
    if w.seen(3.25, 12.0) != 12.0:
        probs.append("not stamped at the first pass with the model's stamp")
    w.seen(3.25, 13.0)
    w.seen(9.0, 14.0)
    if w.since(15.5) != 3.5:
        probs.append("since() is %r 3.5 s after the first stamp" % w.since(15.5))
    return probs


import run_scenario as _RS                                  # noqa: E402


def high_cell_problems(fmt=None, outlier_pct=-5.0):
    """Spec 9's high-cell scenarios (2026-10-10): a negative --outlier-pct
    makes that cell the pack's leader, and vehicle_sim's bus-SoC-100 line is
    the one run_scenario.SOC100 reads. The line is logged when bcm_soc on the
    bus first reads 100, which is from a pack mean of 99.75 % (0.5 % LSB)."""
    probs = []
    pk = Pack(Clock(), soc_pct=95.0, imbalance_pct=0.4, outlier_cell=7,
              outlier_pct=outlier_pct)
    v = pk.cell_voltages()
    if max(range(len(v)), key=lambda i: v[i]) != 7:
        probs.append("--outlier-pct %.1f: cell 7 is not the leader (%.3f V "
                     "vs vmax %.3f V)" % (outlier_pct, v[7], max(v)))
    line = (fmt or VS.SOC100_FMT) % 1234.5
    m = _RS.SOC100.search(line)
    if m is None or float(m.group(1)) != 1234.5:
        probs.append("vehicle_sim's SoC-100 line %r is not what "
                     "run_scenario.SOC100 reads" % line)
    for soc, want in ((99.74, False), (99.76, True)):
        got = P.decode(P.EPRI, 0x410, P.encode(P.EPRI, 0x410, {
            "bcm_soc": soc}))["bcm_soc"] >= 100.0
        if got != want:
            probs.append("bcm_soc %.2f reads %s100 on the bus"
                         % (soc, "" if got else "below "))
    return probs


def vport_problems(port_cls=None, src=None):
    """interposer_sim's PORT side of spec 2.3 (d9f49ea6 / d8c9e87d, user
    2026-10-13). The mode is the core's (`listen_only`); the sim applies
    it: not normal before anything is applied; apply() reports a switch
    only when the core's mode differs from the port's. And in
    interposer_sim's loop, read from its source in order: the power-up
    round goes out BEFORE the first drain and is followed by the first
    apply; each core call is applied before its frames are emitted; and a
    frame toward the vehicle is dropped unless the port is normal (bar the
    power-up round)."""
    import interposer_sim as IS
    probs = []
    pm = (port_cls or IS.PortMode)()

    class Core(object):
        listen_only = True
    c = Core()
    if pm.normal:
        probs.append("the port is normal before anything is applied")
    if pm.apply(c) is not None:
        probs.append("apply() reported a switch with the core listen-only")
    c.listen_only = False
    if pm.apply(c) != "normal" or not pm.normal:
        probs.append("apply() did not switch to normal with the core normal")
    if pm.apply(c) is not None:
        probs.append("apply() reported a second switch with no change")
    c.listen_only = True
    if pm.apply(c) != "listen-only" or pm.normal:
        probs.append("apply() did not fall back with the core listen-only")
    if src is None:
        src = open(os.path.join(HERE, "interposer_sim.py"),
                   encoding="utf-8").read()
    loop = src[src.index("while running[0]:"):]
    # the frame handlers drain_ports calls (2026-11-19: the drain moved out
    # of the loop into drain_ports, its handlers defined before the loop)
    handlers = src[src.index("    def on_charger("):src.index("while running[0]:")]

    def order(*needles, within=None):
        """each needle found AFTER the previous one, the first anywhere;
        the next occurrence of the first needle must not come before the
        last one (so the three belong to one call site)"""
        loop_ = loop if within is None else within
        at = loop_.find(needles[0])
        if at < 0:
            return False
        for n in needles[1:]:
            nxt = loop_.find(n, at + 1)
            if nxt < 0:
                return False
            at = nxt
        again = loop_.find(needles[0], loop_.find(needles[0]) + 1)
        return again < 0 or again > at
    if not order('core.diag_frames(now_ms, 0, 0, now_ms, True',
                 'apply_mode("power-up round")', "drain_ports(veh, chg"):
        probs.append("the power-up round and its first apply do not come "
                     "before the first drain")
    if not order("core.on_charger_frame(", 'apply_mode("charger frame',
                 "for out in outs:", within=handlers):
        probs.append("a charger frame's call is not applied before its "
                     "frames are emitted")
    if not order("core.tick(now_ms)", 'apply_mode("tick")', "for out in outs:"):
        probs.append("a tick is not applied before its frames are emitted")
    if "if not (args.bypass or port.normal or sending_boot[0]):" not in src:
        probs.append("emit() no longer drops frames toward the vehicle in "
                     "listen-only")
    return probs


def repeat_seen_problems(charger_cls=None):
    """charger_sim's trigger for the 4.1 early-end stimuli (tester,
    2026-10-16): the override's repeat is the first page 00 commanding
    CHARGER with flow 1 after one commanding LOW_POWER. Not the session's
    opening CHARGER, not a flow-0 CHARGER, and only the first."""
    cls = charger_cls or Charger
    probs = []
    c = cls(Clock())
    c.on_command(P.enc_master(1, P.MODE_CHARGER), 0.0)
    if c.repeat_seen_t is not None:
        probs.append("the session's opening CHARGER was taken for the repeat")
    c.on_command(P.enc_master(1, P.MODE_LOW_POWER), 1.0)
    c.on_command(P.enc_master(0, P.MODE_CHARGER), 1.1)
    if c.repeat_seen_t is not None:
        probs.append("a flow-0 CHARGER after LOW_POWER was taken for the "
                     "repeat")
    c.on_command(P.enc_master(1, P.MODE_LOW_POWER), 1.2)
    c.on_command(P.enc_master(1, P.MODE_CHARGER), 2.0)
    first = c.repeat_seen_t
    if first != 2.0:
        probs.append("CHARGER with flow 1 after LOW_POWER at 2.0 s stamped %r"
                     % first)
    c.on_command(P.enc_master(1, P.MODE_LOW_POWER), 3.0)
    c.on_command(P.enc_master(1, P.MODE_CHARGER), 4.0)
    if c.repeat_seen_t != first:
        probs.append("a later CHARGER after LOW_POWER moved the stamp")
    return probs


# closed_loop()'s times are the clock's: the VCM's session starts
# VS.SESSION_START_S after the BMS's first frame (2026-12-29)
PULL_AT = VS.SESSION_START_S + 20.0
LOOP_END = VS.SESSION_START_S + 32.0


def closed_loop(vehicle, charger=(), pull_at=PULL_AT, end=LOOP_END,
                phys_in=None, start_s=None, rows=None):
    """A closed loop of the two sims' models, joined by the CAN frames and by
    the physics link's own frames (charger_sim.phys_out, vehicle_sim.phys_in),
    with one handle pull at `pull_at` -> (the truck, [(t, id)] of the
    truck's frames). `vehicle` and `charger` are the sims' arguments.
    `start_s` replaces the session's start, for a can-fail; `rows` takes every
    frame as (side, ms, id, data), as run_scenario's trace has them."""
    phys_in = phys_in or VS.phys_in
    clock = Clock()
    truck = VS.make_truck(VS.parse_args(list(vehicle)), clock)
    c = CS.make_charger(CS.build_parser().parse_args(list(charger)), clock)
    port = c.ports["pt"]
    session = VS.SessionStart(truck, start_s)
    rows = [] if rows is None else rows
    seen = []
    while clock.now() < end:
        t = clock.advance(STEP)
        for fid, data in CS.phys_out(c):
            phys_in(truck, fid, data)
        c.set_input("pack_v", truck.pack.pack_v)
        session.run(t)
        truck.step()
        c.step()
        if t >= pull_at and c.unplugged_t is None:
            c.unplug(t)
        truck.emit()
        c.emit()
        for f in truck.drain():
            session.seen(f)
            port.deliver(f)
            seen.append((t, f.arb_id))
            rows.append(("V", int(t * 1000.0), f.arb_id, bytes(f.data)))
        for f in port.drain():
            truck.deliver(f)
            rows.append(("C", int(t * 1000.0), f.arb_id, bytes(f.data)))
    return truck, seen


def session_start_problems(start_s=None):
    """The VCM's session starts about 9.1 s after the BMS's first frame (the
    charge-interposer reviewer, 2026-12-29): until then the VCM sends no
    0x18EFC000, its first one is CHARGER with the flow bit on, the BMS's
    contactors are closed by then, and the charger reaches state 12 after the
    BMS's last fill frame. `start_s` replaces the start, for the can-fail."""
    rows = []
    closed_loop(["--soc", "60"], end=VS.SESSION_START_S + 4.0,
                start_s=start_s, rows=rows)
    first = next(ms for _s, ms, i, _d in rows if i == 0x410)
    cmd = next(((ms, d) for _s, ms, i, d in rows if i == 0x18EFC000), None)
    if cmd is None:
        return ["the VCM sent no 0x18EFC000"]
    probs = []
    if not 9000 <= cmd[0] - first <= 9200:
        probs.append("the VCM's first command comes %d ms after the BMS's "
                     "first frame, not about 9.1 s" % (cmd[0] - first))
    if cmd[1] != bytes(P.enc_master(1, P.MODE_CHARGER)):
        probs.append("the VCM's first command is %s, not CHARGER with the "
                     "flow bit on" % cmd[1].hex())
    main = [P.decode(P.EPRI, 0x440, d)["bcm_mainc_stat"]
            for _s, ms, i, d in rows if i == 0x440 and ms <= cmd[0]]
    if not main or main[-1] not in (11, 12):
        probs.append("bcm_mainc_stat is %s at the VCM's first command, not 11 "
                     "or 12" % (main[-1] if main else "unseen"))
    n12 = sum(1 for _s, _ms, i, d in rows
              if i == 0x18FFD4C0 and d[0] == 0 and P.decode(
                  P.BEL, i, d)["BELINV_state"] == P.CHG_STATE_CHARGING)
    if not n12:
        probs.append("the charger never reached state 12")
    ok, why = _RS.fill_overlap(rows)
    if not ok:
        probs.append(why)
    return probs


def segment_id_problems(ids=None):
    """What vehicle_sim puts on the vehicle segment (it sends each frame the
    models drain): the VCM's 0x18EFC000 and 0x649, and the BMS's 0x410 to
    0x440 with 0x411, its fine SoC. The VCM goes by 0x411 (shared/models from
    2026.12.28.14), so without it no cutoff at the ceiling comes. `ids`
    replaces what was sent, for the can-fail."""
    want = {0x18EFC000, 0x649, 0x410, 0x411, 0x420, 0x430, 0x440}
    if ids is None:
        ids = set(i for _t, i in closed_loop(
            ["--soc", "60"], end=VS.SESSION_START_S + 2.0)[1])
    if ids != want:
        return ["the truck sends %s, not %s" % (sorted(hex(i) for i in ids),
                                                sorted(hex(i) for i in want))]
    return []


def log_line_problems(patterns=None):
    """run_scenario's patterns read the pinned models' own log lines, from
    two closed loops: a start-up transient of 8 s and a handle pull, and a
    start above the ceiling. A model that rewords a line would otherwise
    leave a judge without its witness. `patterns` {name: regex} replaces
    run_scenario's, for the can-fail."""
    veh, chg = [], []
    for argv in (["--soc", "50", "--startup-transient",
                  "--transient-hold-s", "8"], ["--evap", "--soc", "83"]):
        with model_lines("vtrux_models") as lines:
            closed_loop(argv)
        for ln in lines:
            (chg if ln.startswith("charger: ") else veh).append(ln)
    stamped = {"veh": "".join("12:00:00 veh %s\n" % ln for ln in veh),
               "chg": "".join("12:00:00 chg %s\n" % ln for ln in chg)}
    rx = {k: getattr(_RS, k) for k in (
        "B1_LP", "B1_BACK", "VCU_FLOW_DROP", "VCU_PAGE00", "VCU_BOUNDARY",
        "CHG_PILOT_BACK")}
    # what the scenarios' veh_ev and chg_ev checks look for
    rx.update({p: re.compile(p) for p in (
        r"commanding CHARGER_LOW_POWER", r"commanding STAND_BY",
        r"charger left state 12", r"contactors opening",
        r"dropping energy flow, mode left at CHARGER", r"HANDLE PULLED",
        r"mode CHARGER -> CHARGER_LOW_POWER",
        r"mode CHARGER_LOW_POWER -> CHARGER")})
    rx.update(patterns or {})
    probs = []
    for name in sorted(rx):
        side = ("chg" if name.startswith(("CHG_", "HANDLE", "mode "))
                else "veh")
        if not rx[name].search(stamped[side]):
            probs.append("%s reads no line of the pinned models' %s log"
                         % (name, side))
    return probs


def bms_silences(pull, phys_in=None):
    """closed_loop() with one handle pull at PULL_AT -> [(from, to)] in
    seconds from the flow drop: each time over 0.45 s with no 0x410, the last
    one to the end of the run."""
    end = LOOP_END
    truck, sent = closed_loop(["--soc", "60"], ["--pull", pull], end=end,
                              phys_in=phys_in)
    seen = [t for t, i in sent if i == 0x410]
    t0 = truck.vcm.charge_control.flow_off_t
    if t0 is None:
        return None
    return [(a - t0, b - t0) for a, b in zip(seen, seen[1:] + [end])
            if b - a > 0.45]


def wake_problems(phys_in=None):
    """The charger's wake output reaches the VCM over the physics link, and
    --pull decides what the BMS does after a handle pull (shared/models
    bms.md, "The wires"; spec 7): after a slow one it is silent, sends again,
    and falls silent for good; after a quick one it is silent for good."""
    probs = []
    for pull, n in (("slow", 2), ("quick", 1)):
        got = bms_silences(pull, phys_in)
        txt = ("no flow drop" if got is None else
               ", ".join("%.2f to %.2f s" % g for g in got) or "none")
        if got is None or len(got) != n or got[0][0] < 0:
            probs.append("a %s pull: the BMS's silences after the flow drop "
                         "are %s; want %d" % (pull, txt, n))
    return probs


def recommand_problems(vcu_cls=None):
    """vehicle_sim's spec 6 stimulus: recommand_charger() sends one CHARGER
    burst with flow 1, of the truck's length (spec 4.1: 55 to 64 frames; the
    model's from tag 2026.12.28.7), and no other page 00. The VCM then does
    not cut off again, so the scenario ends from the charger side."""
    probs = []
    v = charge_control(vcu_cls, evap=True, start_soc=79.8)
    v.start(0.0)
    v.on_charger(0.5, P.CHG_STATE_CHARGING, 0, 1)
    t = 1.0
    while v.mode != P.MODE_LOW_POWER and t < 10.0:
        v.update(t, STEP, 80.2, 300.0)
        t += STEP
    if v.mode != P.MODE_LOW_POWER:
        return ["setup: the evap VCU never cut off at 80 %"]
    v.pending = []
    v.recommand_charger(t)
    want = P.enc_master(1, P.MODE_CHARGER)
    n = 0
    while n < len(v.pending) and v.pending[n] == want:
        n += 1
    if not 55 <= n <= 64 or any(P.page_key(f) == P.PAGE_MASTER
                                for f in v.pending[n:]):
        probs.append("the re-command is not one CHARGER flow-1 burst of 55 "
                     "to 64 frames: %d of them, then %s"
                     % (n, [bytes(f).hex() for f in v.pending[n:n + 3]]))
    for _ in range(int(30.0 / STEP)):
        t += STEP
        v.update(t, STEP, 80.2, 300.0)
    if v.mode != P.MODE_CHARGER:
        probs.append("30 s after the re-command the VCU is in mode %s, not "
                     "CHARGER: it cut off again" % v.mode)
    return probs


def help_problems():
    """Each sim's argument parser builds: `--help` exits 0. A broken help
    string (argparse formats it lazily) otherwise only shows when a
    scenario starts the sim, as a crash in its log (2026-10-10)."""
    import subprocess
    probs = []
    for sim in ("vehicle_sim.py", "charger_sim.py", "interposer_sim.py"):
        r = subprocess.run([sys.executable, os.path.join(HERE, sim),
                            "--help"], capture_output=True, text=True)
        if r.returncode != 0:
            probs.append("%s --help exited %d: %s"
                         % (sim, r.returncode, r.stderr.strip()[-200:]))
    return probs


def chg_read_problems(chg_every=None, drain=None):
    """interposer_sim's drain on a gs_usb charger bus (the charge-interposer
    reviewer, 2026-11-19): with 600 vehicle frames queued (DRAIN_LIMIT 512
    of them retired in one pass), each forwarded as one frame to chg, chg's
    unread TX echoes never go over 128 between two reads, a read retiring
    every echo queued (bus.drop_echoes). `chg_every`: the cadence under test
    (interposer_sim's, for a gs_usb run, when None); `drain`: drain_ports or
    a wrong one, for the can-fail."""
    import types
    import interposer_sim as IS
    out = []
    gs = types.SimpleNamespace(charger_transport="gs_usb")
    if IS.chg_read_every(gs) != 128:
        out.append("chg_every on gs_usb is %r, not 128" % (IS.chg_read_every(gs),))
    every = IS.chg_read_every(gs) if chg_every is None else chg_every
    for t in ("virtual", "pcan", "kvaser"):
        e = IS.chg_read_every(types.SimpleNamespace(charger_transport=t))
        if e is not None:
            out.append("chg_every on %s is %r: chg read more than once per pass "
                       "where no echo stalls" % (t, e))

    class Veh(object):
        def __init__(self, n):
            self.q = [i for i in range(n)]

        def recv(self, timeout=None):
            return self.q.pop(0) if self.q else None

    class Chg(object):
        unread, worst, reads = 0, 0, 0

        def send(self):
            self.unread += 1
            self.worst = max(self.worst, self.unread)

        def recv(self, timeout=None):
            if self.unread:
                self.reads += 1
            self.unread = 0
            return None

    veh, chg, sent = Veh(600), Chg(), [0]

    def on_vehicle(msg):
        chg.send()
        sent[0] += 1
    n_v, n_c, hit = (drain or IS.drain_ports)(veh, chg, on_vehicle, lambda m: None, sent,
                                             every)
    if IS.DRAIN_LIMIT != 512 or n_v != 512 or not hit:
        out.append("one pass: %d vehicle frames, hit %s (DRAIN_LIMIT %d; want 512, True)"
                   % (n_v, hit, IS.DRAIN_LIMIT))
    if chg.worst > 128:
        out.append("chg's unread echoes reached %d between two reads (over 128)" % chg.worst)
    if chg.unread:
        out.append("%d echoes left unread at the end of the pass" % chg.unread)
    # the other transports: chg read once per pass, after the vehicle port
    veh, chg, sent = Veh(600), Chg(), [0]
    calls = []
    chg.recv = lambda timeout=None: calls.append(len(veh.q)) or None
    (drain or IS.drain_ports)(veh, chg, on_vehicle, lambda m: None, sent, None)
    if len(calls) != 1 or calls[0] != 600 - 513:
        out.append("chg_every None: chg read at %s vehicle frames left, not once after the "
                   "vehicle port" % calls)
    return out


SKIP_LINE = "busmod.is_error_frame(msg)"


def error_skip_problems(is_err=None, srcs=None):
    """The sims skip error frames (the charge-interposer reviewer's PCAN item
    2, 2026-11-20: a PCAN opened with bus_states="report" hands up bus
    states and overruns as error frames). bus.is_error_frame tells them;
    interposer_sim's drain_ports hands neither port's error frames on (run
    here); vehicle_sim's and charger_sim's CAN read loops skip them before
    anything reads the frame's id (their source, read here: the loops are
    inside main). `is_err`: a wrong is_error_frame (set as
    bus.is_error_frame while drain_ports runs); `srcs`: {file: text}, wrong
    sources; both for the can-fail."""
    import can
    import bus as busmod
    import interposer_sim as IS
    out = []
    err = can.Message(arbitration_id=0x004, is_error_frame=True, data=bytes(8))
    fr = can.Message(arbitration_id=0x7F4, data=bytes(8), is_extended_id=False)
    for m, want in ((err, True), (fr, False), (None, False), (7, False)):
        if busmod.is_error_frame(m) is not want:
            out.append("bus.is_error_frame(%r) is not %r" % (m, want))

    class Port(object):
        def __init__(self, q):
            self.q = list(q)

        def recv(self, timeout=None):
            return self.q.pop(0) if self.q else None
    veh, chg, got_v, got_c = Port([fr, err, fr]), Port([err, fr]), [], []
    real = busmod.is_error_frame
    if is_err is not None:
        busmod.is_error_frame = is_err
    try:
        n_v, n_c, _hit = IS.drain_ports(veh, chg, got_v.append, got_c.append, [0])
    finally:
        busmod.is_error_frame = real
    if got_v != [fr, fr] or got_c != [fr]:
        out.append("drain_ports handed on %d vehicle and %d charger frame(s), %d error "
                   "frame(s) among them (want 2 and 1, none)"
                   % (len(got_v), len(got_c), sum(m is err for m in got_v + got_c)))
    if (n_v, n_c) != (3, 2):
        out.append("drain_ports counted %d and %d reads, not 3 and 2" % (n_v, n_c))
    for name, start, end in (("vehicle_sim.py", "msg = b.recv(timeout=0.0)", "msg.arbitration_id"),
                             ("charger_sim.py", "msg = b.recv(timeout=0.0)", "msg.arbitration_id")):
        src = (srcs or {}).get(name)
        if src is None:
            with open(os.path.join(HERE, name), encoding="utf-8") as f:
                src = f.read()
        if src.count(start) != 1:
            out.append("%s: %d CAN read loops found, not 1" % (name, src.count(start)))
            continue
        body = src[src.index(start):]
        body = body[:body.find(end)]
        if not re.search(r"if %s:\s*(#[^\n]*)?\n\s*continue\b" % re.escape(SKIP_LINE), body):
            out.append("%s: its CAN read loop does not skip an error frame before reading "
                       "its id" % name)
    return out


def vehicle_drain_problems(drain_for=None):
    """vehicle_sim's drain choice (the charge-interposer reviewer,
    2026-11-19): open_bus(drain=True) for --mode replay on gs_usb only, and
    main() passes it to open_bus. `drain_for`: a wrong choice, for the
    can-fail (set as vehicle_sim.drain_for while main runs)."""
    import types
    out = []
    fn = drain_for or VS.drain_for
    for mode, t, want in (("replay", "gs_usb", True), ("model", "gs_usb", False),
                          ("replay", "virtual", False), ("replay", "kvaser", False),
                          ("replay", "pcan", False), ("model", "virtual", False)):
        got = fn(types.SimpleNamespace(mode=mode, transport=t))
        if got is not want:
            out.append("--mode %s on %s: drain %r, want %r" % (mode, t, got, want))

    class Opened(Exception):
        pass
    seen = []

    def fake_open(args, **kw):
        if getattr(args, "transport", None) is not None and kw.get("default_channel") \
                == VS.busmod.VEHICLE_SEGMENT:
            seen.append((args.mode, args.transport, kw.get("drain")))
        raise Opened()
    real = (VS.busmod.open_bus, VS.drain_for, sys.argv)
    VS.busmod.open_bus = fake_open
    if drain_for:
        VS.drain_for = drain_for
    try:
        for mode, t, ch, want in (("replay", "gs_usb", "canchg", True),
                                  ("model", "gs_usb", "canchg", False)):
            sys.argv = ["vehicle_sim.py", "--mode", mode, "--transport", t, "--channel", ch]
            try:
                VS.main()
            except Opened:
                pass
            if not seen or seen[-1] != (mode, t, want):
                out.append("main(): --mode %s on %s opened with %s, want drain=%r"
                           % (mode, t, seen[-1:] or "no open_bus call", want))
    finally:
        VS.busmod.open_bus, VS.drain_for, sys.argv = real
    return out


def main():
    hp = help_problems()
    for p in hp:
        check(False, p)
    check(not hp, "every sim's --help exits 0 (its argument parser builds)")

    for p in high_cell_problems():
        check(False, "vehicle_sim: " + p)
    check(not high_cell_problems(), "vehicle_sim: a negative --outlier-pct "
          "is the pack's leader, and its bus-SoC-100 line is the form "
          "run_scenario reads")
    check(bool(high_cell_problems(outlier_pct=5.0)),
          "can fail: a positive (low) outlier is not taken for the leader")
    check(bool(high_cell_problems(fmt="BMS: SoC 100 at t=%.1fs")),
          "can fail: a reworded SoC-100 line is caught")
    for p in anchor_precision_problems():
        check(False, "vehicle_sim anchors: " + p)
    check(not anchor_precision_problems(), "vehicle_sim logs the SOC100 "
          "line and the 12 V load step at %.3f, read back to the ms by "
          "run_scenario; old one-decimal logs still parse")

    class OneDecimalSteps(LOADSM.AuxSchedule):
        def update(self, t, chg_max):
            return LOADSM.AuxSchedule.update(self, round(t, 1), chg_max)
    check(bool(anchor_precision_problems(
        soc_fmt="BMS: bcm_soc reads 100 %% on the bus at t=%.1fs")),
          "can fail: the SOC100 line at %.1f (before 2026-10-23) is caught")
    check(bool(anchor_precision_problems(sched=OneDecimalSteps)),
          "can fail: a load step logged to 0.1 s is caught")
    for p in aux_step_problems():
        check(False, "vehicle_sim --aux-step: " + p)
    check(not aux_step_problems(), "vehicle_sim --aux-step: DELAY:WATTS "
          "parsed, both >= 0; run_scenario's AUX_STEP and AUX_STEP_AT read "
          "the pinned loads model's step line and the lines loads.md states")
    check(bool(aux_step_problems(rx=re.compile(
        r"12 V load step: ([\d.]+) -> ([\d.]+) W at t=[\d.]+s "
        r"\(([\d.]+)s after chg_max reached 0 A\)"))),
          "can fail: an AUX_STEP that misses the '+' before the delay is "
          "caught")

    def lax_parse(s):
        d, a = s.split(":")
        return float(d), float(a)
    check(bool(aux_step_problems(parse=lax_parse)),
          "can fail: a parse that takes a negative delay or load is caught")

    for p in cli_problems():
        check(False, "command lines: " + p)
    check(not cli_problems(), "vehicle_sim --help names each model switch; "
          "charger_sim --help has no --fault-retry")
    check(bool(cli_problems(help_text={"vehicle_sim.py": "--startup-transient",
                                       "charger_sim.py": "--fault-retry"})),
          "can fail: a help without the switches, or with --fault-retry, is "
          "caught")
    for p in refusal_problems():
        check(False, "vehicle_sim --stale-wake-soc-s: " + p)
    check(not refusal_problems(), "vehicle_sim refuses --stale-wake-soc-s "
          "with --no-stale-wake-soc or at 0, and takes it with the stale SoC on")
    check(bool(refusal_problems(
        parse=lambda argv: VS.build_parser().parse_args(argv))),
          "can fail: a parser without the refusal is caught")
    for p in wiring_problems():
        check(False, "command line to models: " + p)
    check(not wiring_problems(), "the sims' command lines reach the pinned "
          "models (B1 off, B2a, B2b, B3 on by default; each switch; the "
          "charger's limit from --pilot-duty with no --evse-a)")

    def truck_no_b2a(args, clock):
        args.stale_wake_soc = None
        return VS.make_truck(args, clock)

    def truck_no_steps(args, clock):
        args.aux_step = None
        return VS.make_truck(args, clock)

    def charger_fixed(args, clock):
        args.evse_a = 16.0 if args.evse_a is None else args.evse_a
        return CS.make_charger(args, clock)
    for p in wake_problems():
        check(False, "the wake line: " + p)
    check(not wake_problems(), "the charger's wake output reaches the VCM over "
          "the physics link: after a slow pull the BMS falls silent, sends "
          "again and falls silent for good; after a quick one it is silent for "
          "good")

    def no_wake(truck, fid, data):
        if fid != VS.busmod.PHYS_WAKE_ID:
            VS.phys_in(truck, fid, data)
    check(bool(wake_problems(phys_in=no_wake)),
          "can fail: a wake output not carried on the link is caught")
    for p in session_start_problems():
        check(False, "the session's start: " + p)
    check(not session_start_problems(), "the VCM's session starts about 9.1 s "
          "after the BMS's first frame, with CHARGER and the flow bit on, the "
          "contactors closed, and the charger in state 12 after the last fill "
          "frame")
    for s in (0.0, 6.0):
        check(bool(session_start_problems(start_s=s)), "can fail: a session "
              "started %.0f s after the BMS's first frame is caught" % s)
    for p in segment_id_problems():
        check(False, "the vehicle segment: " + p)
    check(not segment_id_problems(), "the models send 0x18EFC000, 0x649 and "
          "0x410 to 0x440 with 0x411, and no other id")
    check(bool(segment_id_problems(ids={0x18EFC000, 0x649, 0x410, 0x420,
                                        0x430, 0x440})),
          "can fail: a segment without 0x411 is caught")
    for p in log_line_problems():
        check(False, "the models' log lines: " + p)
    check(not log_line_problems(), "run_scenario's patterns read the pinned "
          "models' own log lines")
    for name in ("B1_LP", "B1_BACK", "VCU_FLOW_DROP", "VCU_PAGE00",
                 "VCU_BOUNDARY"):
        old = re.compile(getattr(_RS, name).pattern.replace("VC[UM]", "VCU"),
                         re.M)
        check(log_line_problems({name: old}) == [
            "%s reads no line of the pinned models' veh log" % name],
              "can fail: %s with the prefix of before 2026.12.28.12 alone is "
              "caught" % name)
    check(bool(wiring_problems(make_truck=truck_no_b2a)),
          "can fail: --no-stale-wake-soc not passed to the BMS is caught")
    check(bool(wiring_problems(make_truck=truck_no_steps)),
          "can fail: --aux-step not passed to the loads is caught")
    check(bool(wiring_problems(make_charger=charger_fixed)),
          "can fail: a charger limit that ignores --pilot-duty is caught")
    for p in repeat_wall_problems():
        check(False, "charger_sim RepeatWall: " + p)
    check(not repeat_wall_problems(), "charger_sim stamps the repeat's wall "
          "time at the first pass that sees the model's stamp, once")

    class Restamps(CS.RepeatWall):
        def seen(self, repeat_seen_t, now):
            if repeat_seen_t is not None:
                self.wall = now
            return self.wall
    check(bool(repeat_wall_problems(Restamps)),
          "can fail: a stamp that moves every pass is caught")

    import vehicle_sim as _VS

    for p in silence_problems():
        check(False, "vehicle_sim --stop-after-charger-silence-s: " + p)
    check(not silence_problems(), "vehicle_sim --stop-after-charger-silence-"
          "s: due only after a charger frame, S after the last one; "
          "charger-silence-after-trip passes it with S >= 60, no other "
          "scenario does")

    class FromStart0(_VS.SilenceStop):
        def __init__(self, after_s):
            _VS.SilenceStop.__init__(self, after_s)
            self.last = 0.0                 # counted from the start instead

    class FirstOnly(_VS.SilenceStop):
        def seen(self, t):
            if self.last is None:
                self.last = t               # a later frame is ignored
    import copy
    no_opt = dict(_RS.BY_NAME)
    sc = copy.copy(no_opt["charger-silence-after-trip"])
    v = list(sc.vehicle)
    i = v.index("--stop-after-charger-silence-s")
    sc.vehicle = v[:i] + v[i + 2:]
    no_opt["charger-silence-after-trip"] = sc
    check(bool(silence_problems(FromStart0)),
          "can fail: a silence counted from the start is caught")
    check(bool(silence_problems(FirstOnly)),
          "can fail: a silence counted from the first frame, not the last, "
          "is caught")
    check(bool(silence_problems(scenarios=no_opt)),
          "can fail: charger-silence-after-trip without the option is "
          "caught")

    for p in vport_problems():
        check(False, "interposer_sim: " + p)
    check(not vport_problems(), "interposer_sim: the spec 2.3 port side "
          "(apply the core's mode after each call and before its frames; "
          "the power-up round first; nothing toward the vehicle in "
          "listen-only)")
    import interposer_sim as _IS

    class StartsNormal(_IS.PortMode):
        def __init__(self):
            _IS.PortMode.__init__(self)
            self.normal = True

    class Inverted(_IS.PortMode):
        def apply(self, core):
            class Flip(object):
                listen_only = not core.listen_only
            return _IS.PortMode.apply(self, Flip())

    class Sticky(_IS.PortMode):
        def apply(self, core):
            if self.normal:
                return None
            return _IS.PortMode.apply(self, core)
    for cls, what in ((StartsNormal, "a port normal before anything is "
                                     "applied"),
                      (Inverted, "a port applying the opposite mode"),
                      (Sticky, "a port that never falls back")):
        check(bool(vport_problems(cls)), "can fail: %s is caught" % what)
    real = open(os.path.join(HERE, "interposer_sim.py"),
                encoding="utf-8").read()
    for needle, what in (('apply_mode("charger frame', "the charger call's "
                          "apply"),
                         ('apply_mode("tick")', "the tick's apply"),
                         ('apply_mode("power-up round")', "the first apply "
                          "after the power-up round")):
        check(bool(vport_problems(src=real.replace(needle, "pass  # ", 1))),
              "can fail: interposer_sim without %s is caught" % what)
    moved = real.replace("if not (args.bypass or port.normal or "
                         "sending_boot[0]):", "if False:", 1)
    check(bool(vport_problems(src=moved)),
          "can fail: interposer_sim without the listen-only drop is caught")

    for line in measured():
        print("  --  " + line)
    for p in vcu_problems():
        check(False, "vehicle_sim: " + p)
    check(not vcu_problems(), "vehicle_sim reacts per shutdownSource as spec 9 "
          "says (11, 3, 4, 11 with the plug in, 0/1 ridden through, 14 and "
          "any other source not reacted to)")
    check(bool(vcu_problems(table={11: 1.0, 3: 0.5, 14: 0.5, 4: 0.5})),
          "can fail: a VCU that reacts by mode, not by source, is caught")
    check(bool(vcu_problems(table={**CCM.REACT_BY_SOURCE, 14: 2.9})),
          "can fail: a VCU that ends a session on source 14, as the models "
          "did until 2026.12.29, is caught")
    check(bool(vcu_problems(plug_in_s=0.95)),
          "can fail: a VCU that treats source 11 with the plug in as a pull "
          "is caught")

    for p in charger_problems():
        check(False, "charger_sim: " + p)
    check(not charger_problems(), "charger_sim's pilot timer holds at the "
          "pull, returns to 0 after the STAND_BY, holds with no STAND_BY, "
          "restarts at a replug")
    check(bool(charger_problems(delay=2.0)),
          "can fail: a reset 2.0 s after the STAND_BY is caught")
    check(bool(charger_problems(delay=0.0)),
          "can fail: a reset at the STAND_BY itself is caught")

    for p in stop11_problems():
        check(False, "charger_sim: " + p)
    check(not stop11_problems(), "charger_sim --stop11-at stops with source "
          "11, plug in, delivering nothing")

    for p in cadence_problems() + fault_flag_problems():
        check(False, "charger_sim: " + p)
    check(not cadence_problems(), "charger_sim rotates 0x18FFD4C0 mux 0-3, "
          "one page per 100 ms frame, none in the slow frames")
    src = sorted(set(fault_source_holds()))
    check(src == [3], "the fault's shutdownSource holds at 3 after the edge "
          "even when the board repeats the VCU's Low Power inside the flag's "
          "lead -> %s" % src)
    check(sorted(set(fault_source_holds(repeat_low_power=False))) == [3],
          "...and with no repeat at all")
    check(not fault_flag_problems(), "charger_sim raises the fault flag 0.1-"
          "0.5 s before the state edge by default")
    check(not fault_flag_problems(lead=-0.2, want_lo=-0.25, want_hi=-0.15),
          "--fault-flag-lead-s -0.2 gives the minority order (flag after the "
          "edge)")
    check(bool(fault_flag_problems(lead=0.0)),
          "can fail: a flag raised with the state edge is caught")
    check(bool(fault_flag_problems(lead=-0.2)),
          "can fail: the minority order is not mistaken for the default")

    for p in repeat_seen_problems():
        check(False, "charger_sim: " + p)
    check(not repeat_seen_problems(), "charger_sim stamps the override's "
          "repeat at the first CHARGER flow-1 page 00 after LOW_POWER, and "
          "only there")

    class AnyCharger(Charger):
        def on_command(self, data, t=0.0):
            if (P.page_key(data) == P.PAGE_MASTER and self.repeat_seen_t
                    is None and P.dec_master(data)[1] == P.MODE_CHARGER):
                self.repeat_seen_t = t + 1e6
            Charger.on_command(self, data, t)
    check(bool(repeat_seen_problems(charger_cls=AnyCharger)),
          "can fail: a trigger on any CHARGER page 00 is caught")
    for p in recommand_problems():
        check(False, "vehicle_sim: " + p)
    check(not recommand_problems(), "vehicle_sim's recommand_charger sends "
          "one CHARGER flow-1 burst and the VCU does not cut off again")

    class ReCutVCU(ChargeControl):
        def recommand_charger(self, t):
            ChargeControl.recommand_charger(self, t)
            self.recommanded = False
    check(bool(recommand_problems(vcu_cls=ReCutVCU)),
          "can fail: a VCU that cuts off again after the re-command is "
          "caught")

    for p in chg_read_problems():
        check(False, "interposer_sim: " + p)
    check(not chg_read_problems(), "interposer_sim on a gs_usb charger bus reads chg after "
          "at most 128 frames sent to it: at DRAIN_LIMIT 512 its unread echoes never go "
          "over 128; other transports read chg once per pass")
    check(bool(chg_read_problems(chg_every=0)),
          "can fail: chg read only once per pass on gs_usb (512 unread) is caught")
    check(bool(chg_read_problems(chg_every=256)),
          "can fail: chg read every 256 frames on gs_usb is caught")
    for p in error_skip_problems():
        check(False, "error frames: " + p)
    check(not error_skip_problems(), "the sims skip error frames: interposer_sim's drain "
          "hands none on, vehicle_sim's and charger_sim's CAN loops skip them")
    check(bool(error_skip_problems(is_err=lambda m: False)),
          "can fail: drain_ports handing error frames on is caught")

    def unskipped(name):
        with open(os.path.join(HERE, name), encoding="utf-8") as f:
            src = f.read()
        return {name: re.sub(r"if %s:[^\n]*\n\s*continue\n" % re.escape(SKIP_LINE), "", src)}
    for name in ("vehicle_sim.py", "charger_sim.py"):
        check(bool(error_skip_problems(srcs=unskipped(name))),
              "can fail: %s without its skip is caught" % name)
    for p in vehicle_drain_problems():
        check(False, "vehicle_sim: " + p)
    check(not vehicle_drain_problems(), "vehicle_sim opens its bus with drain=True for "
          "--mode replay on gs_usb only, and main() passes it to open_bus")
    check(bool(vehicle_drain_problems(drain_for=lambda a: False)),
          "can fail: no drain for replay on gs_usb is caught")
    check(bool(vehicle_drain_problems(drain_for=lambda a: a.transport == "gs_usb")),
          "can fail: the drain for model mode too (a reader shares the handle) is caught")

    for p in guard_problems():
        check(False, "bus.py guard: " + p)
    check(not guard_problems(), "bus.py's multicast guard fails closed: no "
          "socket or a TTL stuck at 1 refuses to start, a real socket passes "
          "at TTL 0")

    if failures:
        print("\n%d failure(s)" % failures)
        return 1
    print("\nsims_test: all checks OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
