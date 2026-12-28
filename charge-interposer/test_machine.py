"""Unit tests for the interposer core's decisions. No CAN, no logs, no timing.

test_signals.py proves machine.py reads the bus correctly. This proves it
decides correctly, section by section of charge-interposer-spec.md. Both run
in seconds and neither needs hardware or captures, so they are the tests to
run after every edit; regress.py and run_scenario.py are the slow,
high-fidelity backstops.

Run, from this repo's root, with the Python command local-paths.md names
(python3.13 on madhouse-debian, py -3.14 on the Windows machines):

    python3.13 charge-interposer/test_machine.py
"""

import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import machine as M
import protocol as P

FAILS = []


def ok(cond, name):
    if not cond:
        FAILS.append(name)


def f_649(evap):
    """0x649 with vcm_evap_active (B4 bit 7); the other bytes are noise the
    core must ignore."""
    d = bytearray((0x11, 0x22, 0x30, 0x44, 0x00, 0x66, 0x77, 0x88))
    if evap:
        d[4] |= 0x80
    return bytes(d)


def pilot(minutes):
    """0x18FFD8C0 with BELINV_chargePilotOnlineTime set (B5-B7, 24-bit LE)."""
    d = bytearray(8)
    d[5] = minutes & 0xFF
    d[6] = (minutes >> 8) & 0xFF
    d[7] = (minutes >> 16) & 0xFF
    return bytes(d)


class Bench(object):
    """Minimal driver: arms a core into a running charge, then pokes it."""

    def __init__(self, arm_delay_ms=0, **cfgkw):
        cfg = M.Config()
        cfg.arm_delay_ms = arm_delay_ms
        for k, v in cfgkw.items():
            setattr(cfg, k, v)
        self.core = M.InterposerCore(cfg, 0)
        self.t = 0
        self.out = []
        # Every step, in make_golden.py's trace format. These tests drive
        # machine.py only; recording what they drove lets the same sequence
        # be replayed through machine.cpp (host_diff/make_unit_traces.py), so
        # the C++ port is exercised on the paths they cover instead of only
        # on the paths some capture happens to reach.
        #
        # A Bench built with non-default config cannot be replayed -- the
        # trace carries no config and host_runner uses configDefaults() --
        # so make_unit_traces.py refuses those rather than emitting a trace
        # that would diverge for a reason that is not a port bug.
        self.trace = []
        self.cfg_overrides = dict(cfgkw)
        if arm_delay_ms != M.Config().arm_delay_ms:
            self.cfg_overrides["arm_delay_ms"] = arm_delay_ms

    def veh(self, fid, data):
        self.trace.append("V %d %X %d %s"
                          % (self.t, fid, 1 if fid > 0x7FF else 0,
                             bytes(data).hex()))
        self.out = self.core.on_vehicle_frame(fid, fid > 0x7FF, data, self.t)
        return self.out

    def chg(self, fid, data, ext=True):
        # `ext` is a parameter because spec 2.3's switch tests it: a
        # STANDARD frame on the charger segment is not the charger, and a
        # helper that could only send extended frames could not say so.
        self.trace.append("C %d %X %d %s"
                          % (self.t, fid, 1 if ext else 0,
                             bytes(data).hex()))
        self.out = self.core.on_charger_frame(fid, ext, data, self.t)
        return self.out

    def tick(self):
        self.trace.append("T %d" % self.t)
        self.out = self.core.tick(self.t)
        return self.out

    def charge_info(self, max_avail_a=16.0):
        return self.chg(0x18FFD9C0, P.encode(P.BEL, 0x18FFD9C0, {
            "BELINV_maxAvailableChargingCurrent": max_avail_a,
            "BELINV_vehicleState": 3}))

    def charger_status(self, state=12, shutdown_src=0, vehicle_connected=1,
                       evse_connected=1):
        # A real charger reports the plug as connected throughout a charge,
        # so the default says so. The handle-pull rule of spec 6 keys off
        # `shutdown_src` 11 or vehicle_connected going 1 -> 0.
        return self.chg(0x18FFD4C0, P.encode(
            P.BEL, 0x18FFD4C0, {"BELINV_state": state,
                                "BELINV_shutdownSource": shutdown_src,
                                "BELINV_vehicleConnected": vehicle_connected,
                                "BELINV_evseConnected": evse_connected},
            "BELINV_statusMultiplexer", 0))

    def charger_fault(self, **bits):
        vals = {"BELINV_inverterFault": 0, "BELINV_buckBoostFault": 0,
                "BELINV_hvBatteryOverVoltage": 0, "BELINV_overTemperature": 0}
        vals.update(bits)
        return self.chg(0x18FFD4C0, P.encode(
            P.BEL, 0x18FFD4C0, vals, "BELINV_statusMultiplexer", 3))

    def evap(self, flag=1):
        return self.veh(M.VCM_EVAP, f_649(flag))

    # The four BMS messages the core reads, one method each. Spec 6 (B-6)
    # times them separately, so a test has to be able to withhold exactly one
    # and keep the other three fresh; `bms()` sends all four, as the pack does.
    def bms_430(self, vmax=3.34, vmin=3.33, tmax=25.0):
        return self.veh(0x430, P.encode(P.EPRI, 0x430, {
            "bcm_cell_vmax": vmax, "bcm_cell_vmin": vmin,
            "bcm_cell_tmax": tmax, "bcm_cell_tmin": tmax - 2}))

    def bms_420(self, chg_max=300.0, overvolt=0, undervolt=0):
        return self.veh(0x420, P.encode(P.EPRI, 0x420, {
            "bcm_chg_max": chg_max, "bcm_dis_max": 612.0,
            "bcm_cell_overvolt": overvolt,
            "bcm_cell_undervolt": undervolt}))

    def bms_440(self, mainc=12):
        return self.veh(0x440, P.encode(P.EPRI, 0x440,
                                        {"bcm_mainc_stat": mainc}))

    def bms_410(self, soc=80.0, ibat=15.0, hvil=1, alarm=0, epo=0):
        return self.veh(0x410, P.encode(P.EPRI, 0x410, {
            "bcm_soc": soc, "bcm_ibat": ibat, "bcm_hvil_mon": hvil,
            "bcm_alarm": alarm, "bcm_epo": epo}))

    def bms(self, vmax=3.34, vmin=3.33, chg_max=300.0, soc=80.0, ibat=15.0,
            mainc=12, tmax=25.0, alarm=0, epo=0, hvil=1, overvolt=0,
            undervolt=0, skip=()):
        """All four BMS messages. `skip` withholds some by identifier."""
        if 0x430 not in skip:
            self.bms_430(vmax, vmin, tmax)
        if 0x420 not in skip:
            self.bms_420(chg_max, overvolt, undervolt)
        if 0x440 not in skip:
            self.bms_440(mainc)
        if 0x410 not in skip:
            self.bms_410(soc, ibat, hvil, alarm, epo)

    def arm(self, max_avail_a=16.0, evap=1, pilot_min=0, **kw):
        # The Bel unit sends 0x18FFD8C0 at 1 Hz alongside its 10 Hz status,
        # so a real session always has a pilot value before the charge is
        # observable for long. `pilot_min=None` omits it, for the tests that
        # are about the ordering itself.
        self.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))   # the VCU's own start
        if pilot_min is not None:
            self.chg(M.CHG_PILOT, pilot(pilot_min))
        self.charger_status(12)
        self.charge_info(max_avail_a)
        self.evap(evap)
        self.bms(**kw)
        return self.core.state

    def commanded_ilim(self, vcu_a=19.0):
        """Push a page-01 frame through and read back what we tell the charger."""
        sp = P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, int(round(vcu_a / P.UNIT)))
        out = self.veh(0x18EFC000, sp)
        data = [d for _s, f, _e, d in out if f == M.CMD_ID][0]
        return P.dec_setpoint(data)[1]

    def low_power(self):
        return self.veh(0x18EFC000, P.enc_master(1, P.MODE_LOW_POWER))

    def state(self):
        return M.STATE_NAMES[self.core.state]

    def hold_fresh(self, n, step_ms=100, resend_low_power=True, **bms):
        """Advance the clock n steps with both sides fresh, ticking each
        step; the VCU re-asserts Low Power each step unless told not to
        (the real VCU sends page 00 only on change). Returns the frames the
        core originated toward the charger from tick(): the repeat bursts of
        spec 4.1, as a list of payloads."""
        originated = []
        for _ in range(n):
            self.t += step_ms
            self.charger_status(12)
            self.bms(**bms)
            if resend_low_power:
                self.low_power()
            for o in self.tick():
                if o[0] == M.TO_CHARGER:
                    originated.append(o[3])
        return originated


def emitted_mode(out):
    for _side, fid, _ext, data in out:
        if fid == M.CMD_ID and data[0] == 0x00:
            return data[2]
    return None


# --- spec 3: arming and the override decision -------------------------------

def test_arms_on_state_12_and_contactors_not_on_current():
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))   # the Bel unit's 1 Hz pilot timer; the core will not arm before it
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "PASSTHROUGH", "command alone must not arm")
    b.charge_info(16.0)
    b.charger_status(12)
    b.bms(mainc=0, ibat=0.0)
    ok(b.state() == "PASSTHROUGH", "open contactors must not arm")
    # the 83 % start: contactors closed, charger in 12, pack DRAINING
    b.bms(mainc=12, ibat=-2.7)
    ok(b.state() == "MONITOR", "state 12 + contactors closed arms without "
                               "a net charging current")


def test_overrides_the_evap_ceiling():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, soc=80.0, evap=1)
    out = b.low_power()
    ok(b.state() == "OVERRIDE", "evap flag + soc 80 % is overridden")
    ok(emitted_mode(out) == P.MODE_CHARGER, "the Low Power reaches the charger as CHARGER")
    ok(any("LOW_POWER overridden" in e[2] for e in b.core.events), "logged as an override")


def test_evap_flag_clear_is_accepted_at_any_soc():
    for soc, vmax, chg_max, label in ((100.0, 3.594, 2.75, "genuine top"),
                                      (45.5, 3.282, 300.0, "transient at 45 %"),
                                      (85.5, 3.338, 285.5, "transient at 85 %")):
        b = Bench()
        b.arm(vmax=vmax, chg_max=chg_max, soc=soc, evap=0)
        out = b.low_power()
        ok(b.state() == "TERMINATED", "%s accepted" % label)
        ok(emitted_mode(out) == P.MODE_LOW_POWER, "%s forwarded unchanged" % label)
        ok(b.core.stats["modified"] == 0, "%s modifies nothing" % label)
        ok(any("evap flag clear" in e[2] for e in b.core.events),
           "%s: the reason is the flag" % label)


def test_no_evap_frame_ever_means_accept():
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))   # the Bel unit's 1 Hz pilot timer; the core will not arm before it
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    b.charger_status(12)
    b.charge_info(16.0)
    b.bms(soc=80.0)                    # armed, 0x649 never seen
    b.low_power()
    ok(b.state() == "TERMINATED", "without any 0x649 the flag reads 0: accept")


def test_evap_set_but_soc_below_gate_is_accepted():
    b = Bench()
    b.arm(soc=70.0, evap=1)
    b.low_power()
    ok(b.state() == "TERMINATED", "evap set at 70 % is not the ceiling")
    ok(any("below the" in e[2] for e in b.core.events), "reason names the SoC gate")


def test_soc_gate_edges():
    b = Bench()
    b.arm(soc=77.5, evap=1)
    b.low_power()
    ok(b.state() == "TERMINATED", "77.5 % is below the 78 % gate")
    b = Bench()
    b.arm(soc=78.0, evap=1)
    b.low_power()
    ok(b.state() == "OVERRIDE", "78.0 % is at the gate")
    b = Bench()
    b.arm(soc=83.0, evap=1)
    b.low_power()
    ok(b.state() == "OVERRIDE", "83.0 % (the above-ceiling start) is overridden")


def test_bms_numbers_play_no_part():
    """Spec 3: vmax and chg_max are not in the decision."""
    b = Bench()
    b.arm(vmax=3.594, chg_max=2.75, soc=100.0, evap=1)
    b.low_power()
    ok(b.state() == "OVERRIDE",
       "evap set at 100 % with the BMS tapered still overrides (release "
       "follows at once from chg_max, but the decision is the flag and SoC)")


def test_startup_transient_is_waited_out_not_touched():
    """Every observed transient: Low Power 2-3 s after CHARGER, back to
    CHARGER 63-72 s later. With the flag up and SoC above the gate it is
    indistinguishable from the ceiling, so the core waits out the 75 s delay
    and touches nothing meanwhile."""
    b = Bench(arm_delay_ms=75000)
    b.arm(vmax=3.324, chg_max=270.75, soc=83.0, evap=1)
    b.t = 3000
    out = b.low_power()
    ok(b.state() == "MONITOR", "a hold 3 s in is not decided yet")
    ok(emitted_mode(out) == P.MODE_LOW_POWER, "and passes through untouched")
    ok(any("waiting out the arm delay" in e[2] for e in b.core.events),
       "the wait is logged")
    n_before = len(b.core.events)
    for k in range(60):                     # 6 s of frames: no log spam
        b.t = 3100 + k * 100
        b.charger_status(12)
        b.bms(soc=83.0)
        b.low_power()
        b.tick()
    ok(len(b.core.events) == n_before, "the wait is logged once, not per frame")
    ok(b.core.stats["modified"] == 0, "nothing modified while waiting")
    # the transient ends: the VCU goes back to CHARGER
    b.t = 66000
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "MONITOR", "CHARGER after the transient leaves us armed")
    ok(b.core.stats["modified"] == 0, "the transient was never touched")


def test_hold_past_the_delay_is_overridden_at_the_delay():
    """The 83 % start where the VCU keeps holding: overridden at 75 s, from
    a tick if no frame happens to land there."""
    b = Bench(arm_delay_ms=75000)
    b.arm(vmax=3.324, chg_max=270.75, soc=83.0, evap=1)
    b.t = 3000
    b.low_power()
    ok(b.state() == "MONITOR", "waiting")
    for k in range(1, 800):
        b.t = 3000 + k * 100
        b.charger_status(12)
        b.bms(soc=83.0)
        if k % 3 == 1:              # never on the 75 s boundary (k = 720)
            b.low_power()
        b.tick()
        if b.core.state == M.S_OVERRIDE:
            break
    ok(b.state() == "OVERRIDE", "overridden once the delay has elapsed")
    ok(74900 <= b.t <= 75300, "at the delay (%d ms), not later" % b.t)
    # spec 4.1: decided from a tick, so the VCU's standing Low Power is
    # repeated to the charger as CHARGER, 60 frames at 50 ms, each mirrored
    sent = [o for o in b.out if o[0] == M.TO_CHARGER]
    mirrored = [o for o in b.out if o[1] == M.mirror_id(M.CMD_ID)]
    ok(len(sent) >= 1 and sent[0][3] == P.enc_master(1, P.MODE_CHARGER),
       "the repeat starts on the deciding tick, flow 1 mode CHARGER")
    ok(len(mirrored) == len(sent), "each repeated frame is mirrored")
    frames = b.hold_fresh(35, step_ms=100, resend_low_power=False, soc=83.0)
    ok(len(sent) + len(frames) == b.core.cfg.burst_frames,
       "%d frames in the burst" % b.core.cfg.burst_frames)
    ok(all(f == P.enc_master(1, P.MODE_CHARGER) for f in frames),
       "every repeated frame is the VCU's command rewritten to CHARGER")
    ok(b.core.stats["synth"] == b.core.cfg.burst_frames, "counted as synth")
    out = b.low_power()
    ok(emitted_mode(out) == P.MODE_CHARGER, "a later hold frame is rewritten")
    # "the VCU's own page 00 ends any repeat" used to be asserted here, as
    # `_burst_left == 0`. It could not fail: hold_fresh() above has already
    # drained all 60 frames, so the burst was over before the frame that is
    # supposed to end it arrived. The real test is below.


def test_a_vcu_page_00_cuts_a_repeat_burst_short():
    """Spec 4.1: a page-00 frame from the VCU during a repeat ends it.

    The VCU's frame is the truth; our repeat exists only because there was
    no frame to rewrite. The burst has to be INTERRUPTED for this to mean
    anything -- asserting it after the burst has finished on its own is the
    vacuous form this replaced (C2).
    """
    b = Bench(arm_delay_ms=75000)
    b.arm(vmax=3.324, chg_max=270.75, soc=83.0, evap=1)
    b.t = 3000
    b.low_power()
    for k in range(1, 800):
        b.t = 3000 + k * 100
        b.charger_status(12)
        b.bms(soc=83.0)
        b.tick()
        if b.core.state == M.S_OVERRIDE:
            break
    ok(b.state() == "OVERRIDE", "overridden from a tick, so a repeat started")

    # Two ticks at 100 ms, two frames each: 1 on the deciding tick + 4.
    b.hold_fresh(2, step_ms=100, resend_low_power=False, soc=83.0)
    left = b.core._burst_left
    ok(0 < left < b.core.cfg.burst_frames,
       "the burst is still running (%d of %d frames left)"
       % (left, b.core.cfg.burst_frames))
    sent_before = b.core.stats["synth"]

    b.low_power()                       # the VCU speaks for itself
    ok(b.core._burst_left == 0,
       "the VCU's own page 00 ends the repeat (%d left)" % b.core._burst_left)

    after = b.hold_fresh(10, step_ms=100, resend_low_power=False, soc=83.0)
    ok(not after, "and nothing further is originated (%d frames)" % len(after))
    ok(b.core.stats["synth"] == sent_before,
       "`synth` stops too: %d, not %d"
       % (b.core.stats["synth"], b.core.cfg.burst_frames))
    ok(sent_before < b.core.cfg.burst_frames,
       "the burst really was cut short (%d of %d)"
       % (sent_before, b.core.cfg.burst_frames))


def test_decision_reached_when_low_power_precedes_the_observation():
    """Low Power arrives before the charger is in 12; arming comes after,
    and the standing command must still be decided (no edge to catch)."""
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))   # the Bel unit's 1 Hz pilot timer; the core will not arm before it
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    b.charge_info(16.0)
    b.evap(1)
    b.bms(soc=83.0, mainc=12, ibat=-2.0)   # contactors closed, charger not yet 12
    b.low_power()
    ok(b.state() == "PASSTHROUGH", "not armed yet")
    b.charger_status(12)
    b.bms(soc=83.0, mainc=12, ibat=-2.0)
    ok(b.state() == "MONITOR", "armed after the command")
    out = b.tick()
    ok(b.state() == "OVERRIDE", "the standing Low Power is decided from a tick")
    ok(any(o[0] == M.TO_CHARGER and o[3] == P.enc_master(1, P.MODE_CHARGER)
           for o in out), "and the charger is told by a repeat (spec 4.1)")


def test_no_evse_limit_waits_then_overrides():
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))   # the Bel unit's 1 Hz pilot timer; the core will not arm before it
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    b.charger_status(12)
    b.evap(1)
    b.bms(soc=80.0)                       # armed, charge_info never seen
    b.low_power()
    ok(b.state() == "MONITOR", "no EVSE limit -> not driving, still armed")
    ok(any("no EVSE current limit" in e[2] for e in b.core.events), "and says why")
    b.charge_info(16.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "the cap arriving completes the decision")


# --- spec 4: during the override --------------------------------------------

def test_command_is_the_bms_permission_capped_by_the_evse():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 5000
    b.charger_status(12)
    ok(abs(b.commanded_ilim() - 16.0) < 0.06,
       "with the BMS at 300 A we command the 16 A EVSE cap")
    b.bms(vmax=3.560, chg_max=5.0)
    ok(abs(b.commanded_ilim() - 5.0) < 0.06,
       "with the BMS at 5 A we command 5 A -- no taper of our own")
    b.bms(vmax=3.578, chg_max=3.3)
    ok(abs(b.commanded_ilim() - 3.3) < 0.06,
       "the 2026-09-17 stall point: 3.3 A permitted, 3.3 A commanded")
    b.bms(vmax=3.560, chg_max=2.0)
    ok(abs(b.commanded_ilim() - 2.0) < 0.06,
       "2.0 A permitted, 2.0 A commanded -- at SoC 80 % the floor of spec 4 "
       "does not apply, so the permission is still obeyed in full")


def test_the_command_floor_applies_from_98_percent_soc():
    """Spec 4 (user, 2026-10-10): min(EVSE cap, max(bcm_chg_max, floor)),
    the floor 6.10 A from `bcm_soc` 98 % up and 0 below it -- the lowest
    floor the main truck held (6.10 A on vtrux_20260503_192242), so it is at
    or below the VCU's own setpoint at every leader voltage.

    Why it exists: near the top the BMS walks `chg_max` down on its own SoC,
    to 3.0 A at 99.46-99.64 % and 0 A at 100 %, with the leader still at
    3.36-3.49 V. Following that alone STALLS -- at about 3 A the charger
    delivers no more than the parts truck's loads take, so the SoC stops
    moving and the leader never reaches the release. The truck's own VCU
    holds 6.10-6.15 A against the leader instead.

    THE 97.5 % CASE IS THE POINT OF THE GATE, not a boundary nicety: below
    it the permission is obeyed in full, which is what a cold or hot pack's
    low permission depends on.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 5000
    b.charger_status(12)
    b.bms(vmax=3.560, chg_max=3.0, soc=97.5)
    ok(b.core.soc_half == 195, "SoC 97.5 %% is 195 half-percent counts (%d)"
       % b.core.soc_half)
    ok(abs(b.commanded_ilim() - 3.0) < 0.06,
       "at 97.5 %% a 3.0 A permission is obeyed in full (%.2f A)"
       % b.commanded_ilim())
    b.bms(vmax=3.560, chg_max=3.0, soc=98.0)
    ok(b.core.soc_half == 196, "SoC 98.0 %% is 196 (%d)" % b.core.soc_half)
    ok(abs(b.commanded_ilim() - 6.10) < 0.06,
       "at 98.0 %% the same 3.0 A permission is floored to 6.10 A (%.2f A)"
       % b.commanded_ilim())
    b.bms(vmax=3.560, chg_max=9.0, soc=99.0)
    ok(abs(b.commanded_ilim() - 9.0) < 0.06,
       "a permission ABOVE the floor still governs (%.2f A)"
       % b.commanded_ilim())
    b.bms(vmax=3.560, chg_max=0.0, soc=100.0)
    ok(abs(b.commanded_ilim() - 6.10) < 0.06,
       "and at SoC 100 %% with the permission at 0 A we still command the "
       "floor -- which is the stall this exists to break (%.2f A)"
       % b.commanded_ilim())


def test_the_evse_cap_binds_over_the_command_floor():
    """Spec 4: the floor sits inside the cap -- min(EVSE cap, max(chg_max,
    floor)) -- so a small EVSE still binds. J1772 compliance is not
    something the floor may override, which is why the cap is applied last
    rather than the floor."""
    b = Bench()
    b.arm(max_avail_a=4.0, vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 5000
    b.charger_status(12)
    b.bms(vmax=3.560, chg_max=0.0, soc=100.0)
    ok(abs(b.commanded_ilim() - 4.0) < 0.06,
       "a 4 A EVSE caps the 6.10 A floor to 4 A (%.2f A)"
       % b.commanded_ilim())


def test_zero_setpoint_start_is_capped_by_the_pilot_alone():
    """The 83 % start: the VCU's setpoint is 0 A from the first frame, so
    there is no learned CC command; the pilot cap applies on its own."""
    b = Bench()
    b.arm(max_avail_a=16.0, soc=83.0)
    b.commanded_ilim(0.0)                 # the VCU's 0 A setpoint, in MONITOR
    b.low_power()
    ok(b.state() == "OVERRIDE", "overridden")
    i = b.commanded_ilim(0.0)
    ok(abs(i - 16.0) < 0.06, "commands the 16 A pilot cap, not 0 A (%.2f)" % i)


def test_hold_setpoints_are_not_learned_as_the_cc_command():
    """Spec 4: a 0.25 A (dithered hold) setpoint seen in MONITOR must not
    become the cap -- it capped an override at 0.2 A on the bench."""
    b = Bench()
    b.arm(max_avail_a=16.0, soc=83.0)
    b.commanded_ilim(0.25)
    b.commanded_ilim(2.9)
    b.low_power()
    i = b.commanded_ilim(0.25)
    ok(abs(i - 16.0) < 0.06, "hold-sized setpoints ignored: commands %.2f A" % i)
    b = Bench()
    b.arm(max_avail_a=16.0)
    b.commanded_ilim(9.7)
    b.low_power()
    i = b.commanded_ilim(9.7)
    ok(abs(i - 9.7) < 0.06, "a real 9.7 A CC command is learned (%.2f A)" % i)


def test_respects_j1772_limit_16a_evse():
    """Measured: a 26 % pilot (16 A EVSE) gives maxAvail 8 A and the VCU asks
    for 9.7 A. Our override must never command past the EVSE's ceiling."""
    b = Bench()
    b.arm(max_avail_a=8.0)
    b.commanded_ilim(9.7)
    b.low_power()
    ok(b.state() == "OVERRIDE", "override engaged on the 16 A EVSE")
    i = b.commanded_ilim(9.7)
    ok(i <= 8.0 + 1e-6, "commanded %.2f A must not exceed maxAvail 8.00 A" % i)
    ok(i > 5.0, "but still commands usefully more than the 2.4 A hold (%.2f A)" % i)


def test_respects_j1772_limit_32a_evse():
    b = Bench()
    b.arm(max_avail_a=16.0)
    b.commanded_ilim(18.8)
    b.low_power()
    i = b.commanded_ilim(18.8)
    ok(i <= 16.0 + 1e-6, "commanded %.2f A must not exceed maxAvail 16.00 A" % i)
    ok(i > 12.0, "uses most of the 32 A EVSE (%.2f A)" % i)


def test_follows_evse_load_management_down():
    b = Bench()
    b.arm(max_avail_a=16.0)
    b.commanded_ilim(18.8)
    b.low_power()
    hi = b.commanded_ilim(18.8)
    b.charge_info(6.0)                    # EVSE derates mid-charge
    lo = b.commanded_ilim(18.8)
    ok(hi > 12.0, "was commanding the full rate (%.2f A)" % hi)
    ok(lo <= 6.0 + 1e-6, "follows the derate down to %.2f A" % lo)


def test_ilim_rewrite_preserves_vlim():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.commanded_ilim(19.0)
    b.low_power()
    out = b.veh(0x18EFC000, P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, 48))
    data = [d for _s, f, _e, d in out if f == M.CMD_ID][0]
    v, i = P.dec_setpoint(data)
    ok(abs(v - 429.20) < 0.01, "Vlim is forwarded verbatim (%.2f)" % v)
    ok(i > 2.4, "Ilim is raised above the VCU's hold value (%.2f A)" % i)


# --- spec 5: release ---------------------------------------------------------

def test_release_hands_page_00_back_and_takes_the_setpoint():
    """Spec 5.2 (changed 2026-10-08): the release stops rewriting page 00 and
    repeats the VCU's standing Low Power once, so the charger drops into Low
    Power -- and the core enters HOLD, where the page-01 setpoint is OURS.

    It used to enter TERMINATED and hand the whole command back. That is the
    behaviour this test asserted until 2026-10-08, and it is what 5.2
    replaced: the VCU holds at setpoints of 0/2.9 A, which on the parts truck
    drains the pack (setpoints, not currents -- user, 2026-10-10).
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "override engaged")
    originated = b.hold_fresh(45, vmax=3.593, chg_max=2.75, ibat=0.3,
                              resend_low_power=False)
    ok(b.state() == "HOLD",
       "chg_max 2.75 A with vmax pinned at 3593 mV releases into HOLD")
    # spec 4.1 / 5.2: the only frames originated are the repeat of the
    # VCU's standing Low Power command, so the charger enters the hold
    ok(len(originated) == b.core.cfg.burst_frames,
       "the release repeats the VCU's command %d times (%d)"
       % (b.core.cfg.burst_frames, len(originated)))
    ok(all(f == P.enc_master(1, P.MODE_LOW_POWER) for f in originated),
       "every repeated frame is the VCU's own 00 01 03")
    ok(b.core.stats["synth"] == b.core.cfg.burst_frames, "counted as synth")
    ok(any("RELEASE" in e[2] for e in b.core.events), "the release is logged")
    # And its field, in the board's unit: machine.cpp:1081 is a=hold_ca_,
    # centiamps. A substring check on "RELEASE" cannot see this, which is
    # how the amps-versus-centiamps mutation first passed the suite.
    rel = [e for e in b.core.events if e[2].startswith("RELEASE:")][0]
    ok(rel.a == b.core.hold_ca and isinstance(rel.a, int),
       "the release carries the hold setpoint in a=, as centiamps and as an "
       "integer (a=%r, hold_ca=%r)" % (rel.a, b.core.hold_ca))
    ok(rel.a > 100,
       "a three-figure centiamp value, so the amps form (about 2.75) fails "
       "here rather than reading as plausible (a=%r)" % (rel.a,))
    ok(any("top of charge reached" in e[2] for e in b.core.events),
       "the top of charge is logged")
    # Reviewer's ruling (ii), 2026-10-13: the event line carries the BOARD's
    # fields, in the board's order and units -- machine.cpp:1061 is
    # a=vmax_ b=chg_max_ c=vmin_, with chg_max in CENTIAMPS. The model's old
    # prose was vmax, vmin, chg_max with chg_max in amps, so the two cores
    # already disagreed on both order and units and nothing caught it.
    toc = [e for e in b.core.events if e[2] == "top of charge reached"][0]
    ok(toc.fields() == (b.core.vmax, b.core.chg_max, b.core.vmin),
       "top of charge carries a=vmax b=chg_max c=vmin, the board's order")
    ok(toc.b == 275 and toc.a == 3593,
       "and the board's units: chg_max in centiamps (275), vmax in mV")
    ok(toc.b != 2 and toc.b != 3,
       "b is not the amps figure the model used to print -- a unit "
       "regression here must fail, not round to something plausible")
    # spec 5.2: page 00 -- and with it Low Power mode -- is the VCU's again
    out = b.low_power()
    ok(emitted_mode(out) == P.MODE_LOW_POWER,
       "after the release the VCU's 00 01 03 reaches the charger as-is")
    ok(b.out[0][3] == P.enc_master(1, P.MODE_LOW_POWER),
       "byte-exact, not merely the same mode")
    # spec 5.2: the page-01 setpoint is not
    n_mod = b.core.stats["modified"]
    i = b.commanded_ilim(19.0)
    ok(b.core.stats["modified"] == n_mod + 1,
       "every page-01 setpoint IS rewritten -- the hold is ours")
    ok(abs(i - b.core.hold_ca / 100.0) < 1e-6,
       "and what the charger is told is our hold setpoint, not the VCU's "
       "19 A (%.2f A)" % i)
    # spec 6: the VCU's own STAND_BY is obeyed and ends everything
    out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH" and emitted_mode(out) == P.MODE_STANDBY,
       "the VCU's STAND_BY drops us to PASSTHROUGH, forwarded untouched")
    ok(b.core.hold_ca is None,
       "and the boundary forgets the hold setpoint (6.1)")


def test_a_high_leader_releases_with_the_permission_still_high():
    """Spec 5.1 (user, 2026-10-10): the release is the leader cell reaching
    the truck's own cut, and `chg_max` takes no part.

    THIS CASE WAS THE EXACT OPPOSITE UNTIL 2026-10-10. It read "vmax 3599 mV
    with the BMS still granting 20 A does NOT release", which was the old
    rule's defining property -- the release keyed on the permission, and a
    pack whose leader was high while the BMS still permitted current carried
    on charging. The captures since show the truck ending on the leader with
    `chg_max` anywhere from 0 to 2.71 A, so that is now the defect and this
    is the case that would catch a revert.

    It also drives the second half of the ruling: once in the hold with
    `chg_max` still at 20 A, the pack-current rule alone would step the
    setpoint UP and charge the leader into the 3610 mV trip. The cell rule
    has to pull it down instead.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overridden first (%s)" % b.state())
    b.hold_fresh(30, vmax=3.601, chg_max=20.0, ibat=5.0,
                 resend_low_power=False)
    ok(b.state() == "HOLD",
       "the leader at 3601 mV releases though the BMS still grants 20 A (%s)"
       % b.state())
    sp0 = b.core.hold_ca
    ok(sp0 is not None and sp0 > 0, "with a setpoint of %s cA" % sp0)
    i0 = _hold_frame(b, 20.0, 5.0, vmax=3.601)
    ok(b.core.hold_ca == sp0 - M.Config().hold_step_ca,
       "and the hold steps DOWN on the leader alone, with ibat 5 A a long "
       "way under the 20 A permission (%s -> %s cA)" % (sp0, b.core.hold_ca))
    for _ in range(5):
        _hold_frame(b, 20.0, 5.0, vmax=3.601)
    ok(b.core.hold_ca == sp0 - 6 * M.Config().hold_step_ca,
       "and keeps stepping down while the leader stays there (%s cA)"
       % b.core.hold_ca)
    ok(b.core.trip_reason is None,
       "without tripping: %s" % b.core.trip_reason)
    i1 = _hold_frame(b, 20.0, 5.0, vmax=3.601)
    ok(i1 < i0, "so what the charger is told keeps falling (%.2f -> %.2f A)"
       % (i0, i1))


def test_release_needs_the_debounce():
    """Spec 5.1: `bcm_cell_vmax` at or above 3585 mV "continuously for 1 s"."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.hold_fresh(5, vmax=3.590, chg_max=20.0)
    ok(b.state() == "OVERRIDE", "500 ms over the threshold is not enough")
    b.hold_fresh(3, vmax=3.580, chg_max=20.0)    # the leader falls back
    b.hold_fresh(8, vmax=3.590, chg_max=20.0)
    ok(b.state() == "OVERRIDE",
       "the debounce restarts when the leader drops under it")
    b.hold_fresh(5, vmax=3.590, chg_max=20.0)
    ok(b.state() == "HOLD", "1 s continuously at or over 3585 mV releases")


def test_the_old_release_trigger_is_retired():
    """Spec 5.1 (user, 2026-10-10): `chg_max` is not the trigger.

    Driven at the old trigger's extreme -- `chg_max` 0 A, which is the most
    collapsed the permission can be and was a release the moment it was seen
    for a second -- with the leader one millivolt under the new threshold.
    The core must stay in OVERRIDE however long that is held. A core that
    still read `chg_max` would release almost at once, and nothing else in
    the suite would notice, because every other release case now has a
    leader above 3585 mV.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.hold_fresh(60, vmax=3.584, chg_max=0.0, ibat=0.1)
    ok(b.state() == "OVERRIDE",
       "6 s at chg_max 0 A with the leader at 3584 mV does not release (%s)"
       % b.state())
    ok(b.core.trip_reason is None, "and does not trip: %s" % b.core.trip_reason)
    b.hold_fresh(15, vmax=3.585, chg_max=0.0, ibat=0.1)
    ok(b.state() == "HOLD",
       "one more millivolt, held a second, does (%s)" % b.state())


# --- spec 5.2: the hold after the release ------------------------------------

def _released(ibat=0.3, chg_max=2.75, max_avail_a=16.0):
    """A core in HOLD, entered the way 5.1 says: the leader cell at or above
    3585 mV for the full debounce.

    REWRITTEN 2026-10-10, and the helper's behaviour changed under it without
    the bench noticing, which is worth recording. It used to say "the BMS's
    permission at or below 3 A for the full debounce, with the leader cell
    pinned at 3593 mV so the old vmax trigger would never have fired" -- the
    3593 mV was chosen precisely to show the release did NOT key on vmax. Now
    it is the only thing that releases: 3593 >= 3585, and the `chg_max`
    argument has no part in reaching HOLD at all. Every hold case built on
    this helper therefore passed before and after the change, for opposite
    reasons. `chg_max` still matters once inside the hold, which is what it
    is passed for."""
    b = Bench()
    b.arm(max_avail_a=max_avail_a, vmax=3.340, chg_max=300.0)
    b.low_power()
    b.hold_fresh(45, vmax=3.593, chg_max=chg_max, ibat=ibat,
                 resend_low_power=False)
    # Long enough for the release's own repeat burst (4.1) to finish: 60
    # frames at 50 ms, started ~1.1 s in. A test that read `synth` with the
    # burst still in flight was reading the release and calling it the trip.
    assert b.core._burst_left == 0, "the release burst is still in flight"
    assert b.core.state == M.S_HOLD, "the bench did not reach HOLD"
    return b


def _hold_frame(b, chg_max, ibat, dt_ms=400, vcu_a=19.0, vmax=3.593):
    """One page-01 frame dt_ms later, with the BMS refreshed first. Returns
    what the charger is told, in amps.

    The default leader of 3593 mV is inside spec 5.2's 5 mV band, below the
    3595 mV up limit and the 3600 mV down limit, so every case that does not
    pass `vmax` is exercising the pack-current rule alone.
    """
    b.t += dt_ms
    b.bms(vmax=vmax, chg_max=chg_max, ibat=ibat)
    return b.commanded_ilim(vcu_a)


def test_the_hold_starts_from_our_own_last_setpoint():
    """Spec 5.2: "It starts from our last override setpoint, which is what
    the charger already has" -- so the entry into HOLD is not a step."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    before = b.commanded_ilim(19.0)
    b.hold_fresh(34, vmax=3.593, chg_max=2.75, ibat=0.3,
                 resend_low_power=False)
    ok(b.core.chg_max == 275,
       "the BMS field cannot express 2.80 A; 275 cA is what it sends (%d)"
       % b.core.chg_max)
    ok(b.state() == "HOLD", "released into HOLD")
    ok(before > 15.0,
       "we were commanding the full 16 A EVSE rate (%.2f A)" % before)
    ok(abs(b.core.hold_ca / 100.0 - 2.75) < 1e-6,
       "and the hold starts at the permission we were last commanding, "
       "2.75 A, not at that 16 A (%.2f A)" % (b.core.hold_ca / 100.0))


def test_the_hold_steps_down_above_the_permission():
    """Spec 5.2: 0.1 A down while bcm_ibat is above bcm_chg_max. ibat is the
    PACK current, which nets out the other loads, so this is the pack being
    pushed harder than the BMS permits."""
    b = _released(ibat=0.3, chg_max=2.75)
    start = b.core.hold_ca
    seen = [_hold_frame(b, 2.75, 5.0) for _ in range(6)]
    ok(abs(seen[0] - (start - 10) / 100.0) < 1e-6,
       "the first frame steps down 0.1 A (%.2f A)" % seen[0])
    ok(abs(seen[-1] - (start - 60) / 100.0) < 1e-6,
       "six frames, six steps, no faster and no larger (%.2f A)" % seen[-1])


def test_the_hold_steps_up_toward_the_permission():
    """Spec 5.2: 0.1 A up while bcm_ibat is more than 0.25 A below it AND the
    leader is below the up limit. The setpoint can end up ABOVE the
    permission and that is the point -- the parts truck's loads take a
    setpoint of ~2.9-3.0 A before any of it reaches the pack (setpoints, not
    currents -- user, 2026-10-10). The leader sits at 3593 mV here, in the
    5 mV band where neither cell rule speaks."""
    b = _released(ibat=0.3, chg_max=2.75)
    start = b.core.hold_ca
    for _ in range(4):
        i = _hold_frame(b, 2.75, 0.3)
    ok(abs(i - (start + 40) / 100.0) < 1e-6,
       "0.3 A of pack current against a 2.75 A permission steps up (%.2f A)"
       % i)
    ok(b.core.hold_ca > 275,
       "past the permission itself, which is where the loads live")


def test_the_hold_will_not_step_up_with_the_leader_at_the_up_limit():
    """Spec 5.2 (user, 2026-10-10): up only while ibat is more than 0.25 A
    below the permission AND the leader is below 3595 mV.

    The asymmetry is deliberate and this is the half that is easy to lose:
    the cell rule must be able to veto a step up without being able to cause
    one. Driven with the pack DRAINING at 0.3 A against a 2.75 A permission,
    which is the clearest "step up" the pack-current rule has, and with the
    leader at exactly the limit.
    """
    b = _released(ibat=0.3, chg_max=2.75)
    start = b.core.hold_ca
    for _ in range(4):
        _hold_frame(b, 2.75, 0.3, vmax=3.595)
    ok(b.core.hold_ca == start,
       "at 3595 mV the setpoint does not move, though ibat is 2.45 A under "
       "the permission (%s -> %s cA)" % (start, b.core.hold_ca))
    for _ in range(2):
        _hold_frame(b, 2.75, 0.3, vmax=3.594)
    ok(b.core.hold_ca > start,
       "one millivolt lower and it steps up again (%s cA)" % b.core.hold_ca)


def test_the_hold_rests_inside_the_band():
    """Spec 5.2: inside the 0.25 A band below the permission it holds.

    THIS IS WHAT STOPS IT OSCILLATING: ibat is never exactly chg_max, so a
    loop that stepped down above and up below with nothing between would
    step on every frame for the whole hold.
    """
    b = _released(ibat=0.3, chg_max=2.75)
    b.core.hold_ca = 275
    for _ in range(5):
        _hold_frame(b, 2.75, 2.7)
    ok(b.core.hold_ca == 275,
       "2.70 A of pack current against a 2.75 A permission does not step "
       "(%d cA)" % b.core.hold_ca)
    _hold_frame(b, 2.75, 2.5)
    ok(b.core.hold_ca == 275,
       "nor does exactly 0.25 A below it -- the band edge is inclusive "
       "(%d cA)" % b.core.hold_ca)
    _hold_frame(b, 2.75, 2.4)
    ok(b.core.hold_ca == 285,
       "0.35 A below it, past the edge, does (%d cA)" % b.core.hold_ca)


def test_the_hold_steps_no_faster_than_the_truck():
    """Spec 5.2: at most one step per 0.28 s. The boundary is asserted
    exactly, because the figure is the whole of the 2026-10-13 change: at
    0.3 s the gate skipped every page-01 frame that arrived early.

    Frames 0.1 s apart are faster than any the VCU sends; they are here to
    show the gate is load-bearing rather than decorative.
    """
    b = _released(ibat=5.0, chg_max=2.75)
    _hold_frame(b, 2.75, 5.0)
    first = b.core.hold_ca
    for _ in range(2):
        _hold_frame(b, 2.75, 5.0, dt_ms=100)
    ok(b.core.hold_ca == first,
       "two more frames 0.1 s apart make no further step (%d cA)"
       % b.core.hold_ca)
    _hold_frame(b, 2.75, 5.0, dt_ms=70)
    ok(b.core.hold_ca == first,
       "nor does one at 0.27 s, a tick short of the gate (%d cA)"
       % b.core.hold_ca)
    _hold_frame(b, 2.75, 5.0, dt_ms=10)
    ok(b.core.hold_ca == first - 10,
       "and the step lands at exactly 0.28 s, not at 0.3 s (%d cA)"
       % b.core.hold_ca)


def test_a_page_01_stream_at_298_ms_steps_on_every_frame():
    """Spec 5.2 (user, 2026-10-13): the 0.28 s gate is there so that a step
    lands on EACH of the VCU's page-01 frames. On the truck their median gap
    is 0.300 s and 1.2 % of 963,253 gaps are shorter than 0.28 s
    (artifacts/vcu_page01_gaps.txt), so a stream running a little early is
    the normal case rather than an edge one.

    A gate of a full 0.3 s turns this into a step on every SECOND frame,
    0.6 s apart: ten frames move the setpoint 0.5 A instead of 1.0 A. That
    is what P3 clause 1 caught at 1x -- 24 frames above the permission, up
    to 0.425 A over -- and this is the unit-level form of it.
    """
    b = _released(ibat=5.0, chg_max=2.75)
    _hold_frame(b, 2.75, 5.0)
    start = b.core.hold_ca
    seen = []
    for _ in range(10):
        _hold_frame(b, 2.75, 5.0, dt_ms=298)
        seen.append(b.core.hold_ca)
    want = [start - 10 * (n + 1) for n in range(10)]
    ok(seen == want,
       "every frame of a 0.298 s stream takes its own step; the setpoint "
       "walks %s A below where it started" % [(start - s) / 100.0
                                              for s in seen])
    ok(b.core.hold_ca == start - 100,
       "so ten frames move it a full 1.0 A, not the 0.5 A a 0.3 s gate "
       "allows (%d cA)" % b.core.hold_ca)


def test_a_gap_shorter_than_the_gate_is_still_skipped():
    """The gate was lowered on 2026-10-13, not removed. A genuinely short
    gap -- 1.2 % of the truck's page-01 gaps are under 0.28 s -- is still
    skipped, and the pair catches up on the next frame, which on the truck
    brings 78 % of them back to a 0.6 s pair.
    """
    b = _released(ibat=5.0, chg_max=2.75)
    _hold_frame(b, 2.75, 5.0)
    first = b.core.hold_ca
    _hold_frame(b, 2.75, 5.0, dt_ms=260)
    ok(b.core.hold_ca == first,
       "a 0.26 s gap is under the gate and takes no step (%d cA)"
       % b.core.hold_ca)
    _hold_frame(b, 2.75, 5.0, dt_ms=340)
    ok(b.core.hold_ca == first - 10,
       "and the next frame, 0.6 s after the last step, takes it (%d cA)"
       % b.core.hold_ca)


def _released_at_entry(vmax=3.590, chg_max=0.0, ibat=0.1, soc=80.0,
                       max_avail_a=16.0):
    """A core that has JUST entered HOLD, stopped on the releasing frame.

    `_released()` runs on past the release, which leaves the cadence timer
    old enough that a step is already due -- fine for the step cases, fatal
    for any case about what happens INSIDE the 0.28 s gate, because the
    under test then takes a step as well as whatever is being measured. This
    stops at the release, so `t_hold_step` is `b.t` and the next frame 100 ms
    later is genuinely gated.
    """
    b = Bench()
    b.arm(max_avail_a=max_avail_a, vmax=3.340, chg_max=300.0, soc=soc)
    b.low_power()
    assert b.core.state == M.S_OVERRIDE, "the bench did not override"
    for _ in range(40):
        b.hold_fresh(1, vmax=vmax, chg_max=chg_max, ibat=ibat, soc=soc,
                     resend_low_power=False)
        if b.core.state == M.S_HOLD:
            break
    assert b.core.state == M.S_HOLD, "the bench did not reach HOLD"
    assert b.core.t_hold_step == b.t, "the entry did not set the cadence timer"
    return b


def test_the_hold_clamps_to_a_cap_that_falls_under_it():
    """Spec 5.2 (user, 2026-10-10): "Whenever the cap is below the hold
    setpoint, at entry or later, the setpoint moves to the cap at once." A
    clamp, not a 0.1 A step, and it does not wait for the 0.28 s gate.

    This is the defect the tester's smoke run found. In Low Power the charger
    reports maxAvailableChargingCurrent as 6.00 A -- the same in all six
    captures checked -- while E6 enters the hold at the section 4 floor of
    6.10 A or higher, up to 16 A with a far-high cell. The clamp used to sit
    AFTER the cadence gate, so for the first 0.28 s of every hold, and for
    0.28 s after every step, the cap was not applied at all.

    Both cases drive the frame 100 ms after the entry, with the gate live, so
    the move cannot be a step: a 0.1 A step would read 6.00 A only after a
    second or more of frames, and these assert the value exactly.
    """
    # 1. entry at the 6.10 A floor, the charger then in Low Power at 6.00 A
    b = _released_at_entry(soc=98.0)
    ok(b.core.hold_ca == 610,
       "entered at the 6.10 A floor, the EVSE cap being 16 A (%s cA)"
       % b.core.hold_ca)
    b.charge_info(6.0)          # the charger is in Low Power now
    i = _hold_frame(b, 0.0, 0.1, dt_ms=100, vmax=3.590)
    ok(b.core.hold_ca == 600,
       "and goes straight to the 6.00 A cap on the next page-01 frame, "
       "100 ms in and inside the 0.28 s gate (%s cA)" % b.core.hold_ca)
    ok(abs(i - 6.00) < 0.03,
       "which is what the charger is told (%.2f A)" % i)
    ok(b.core.t_hold_step == b.t - 100,
       "and the clamp did not touch the cadence timer, so the next 0.1 A "
       "step is still due 0.28 s after the release")

    # 2. the far-high-cell entry at the full 16 A cap, which then falls
    b = _released_at_entry(vmax=3.601, chg_max=300.0, ibat=5.0)
    ok(b.core.hold_ca == 1600,
       "entered at the 16 A cap with chg_max still 300 A (%s cA)"
       % b.core.hold_ca)
    _hold_frame(b, 300.0, 5.0, dt_ms=100, vmax=3.601)
    ok(b.core.hold_ca == 1600,
       "the cap has not moved, so neither does the setpoint -- and the gate "
       "blocks the cell rule's step (%s cA)" % b.core.hold_ca)
    b.charge_info(6.0)
    i = _hold_frame(b, 300.0, 5.0, dt_ms=100, vmax=3.601)
    ok(b.core.hold_ca == 600,
       "then the cap falls to 6.00 A and the setpoint goes there in ONE "
       "move, not in 100 steps of 0.1 A (%s cA)" % b.core.hold_ca)
    ok(abs(i - 6.00) < 0.03,
       "and that is what the charger is told (%.2f A)" % i)


def test_a_cap_above_the_hold_setpoint_does_not_move_it():
    """Spec 5.2: the clamp is one-directional. The cap is a ceiling, so a cap
    above the setpoint says nothing -- only the pack-current and cell rules
    may raise it, and only in 0.1 A steps."""
    b = _released_at_entry(soc=98.0)
    start = b.core.hold_ca
    ok(start == 610, "the setpoint starts at 6.10 A (%s cA)" % start)
    b.charge_info(16.0)
    _hold_frame(b, 0.0, 0.1, dt_ms=100, vmax=3.590)
    ok(b.core.hold_ca == start,
       "a cap well above it does not pull it up (%s cA)" % b.core.hold_ca)


def _above_the_cap_with_a_step_due(max_avail_a=16.0):
    """A core in HOLD whose setpoint is ABOVE the cap with the cadence
    expired, so the next frame both clamps and takes a step.

    THE PRECONDITION IS THE WHOLE DIFFICULTY. The cadence has to expire while
    the setpoint is still above the cap, and the obvious warm-up -- a few
    frames after the entry -- takes a down step on the way and leaves the
    setpoint EQUAL to the cap, where the clamp has nothing to do. The first
    measurement of this clause did exactly that and reported three cases that
    were all "setpoint already at the cap"; the wire reads 6.00 A either way,
    so nothing in the result said so.

    Entering at the 16 A cap with `chg_max` 300 A gives a warm-up for free:
    an up step is due on every frame, wants 16.1 A, is clamped back to the
    cap, equals the setpoint, so no step is recorded and `t_hold_step` keeps
    the entry's value while the clock runs on.
    """
    b = _released_at_entry(vmax=3.590, chg_max=300.0, ibat=5.0,
                           max_avail_a=max_avail_a)
    assert b.core.hold_ca == 1600, "the entry was not at the cap"
    t_entry = b.core.t_hold_step
    _hold_frame(b, 300.0, 5.0, dt_ms=400, vmax=3.590)
    assert b.core.hold_ca == 1600, "the warm-up moved the setpoint"
    assert b.core.t_hold_step == t_entry, "the warm-up recorded a step"
    assert b.t - b.core.t_hold_step >= M.Config().hold_step_min_ms,         "the cadence has not expired, so no step is due on the next frame"
    return b


def test_a_down_step_due_on_the_clamping_frame_steps_from_the_cap():
    """Spec 5.2 (user, 2026-10-13, spec 1d1fae8d2aad1a38): "When a step is
    due on the frame that clamps, the step is taken from the cap: a down step
    sends the cap less 0.1 A and is the step from which the 0.28 s cadence
    timed."

    The 1x run found the frame where the clamp and a due down step fall
    together. The step is taken FROM THE CAP, not from the old setpoint: from
    16 A with a 6.00 A cap the frame is 5.90 A, not 15.90 A, and not 6.00 A
    either -- the clamp does not consume the step.
    """
    b = _above_the_cap_with_a_step_due()
    b.charge_info(6.0)
    cap = b.core._evse_cap_ca()
    ok(b.core.hold_ca > cap,
       "the setpoint is above the cap before the frame (%s cA over %s cA)"
       % (b.core.hold_ca, cap))
    i = _hold_frame(b, 0.0, 5.0, dt_ms=400, vmax=3.590)
    ok(b.core.hold_ca == cap - 10,
       "the frame clamps to the cap AND takes the step from it, so 5.90 A "
       "(%s cA)" % b.core.hold_ca)
    ok(abs(i - 5.90) < 0.03,
       "which is what the charger is told (%.2f A)" % i)
    ok(b.core.t_hold_step == b.t,
       "and the cadence is timed from this frame, because a step was taken "
       "on it")


def test_an_up_step_due_on_the_clamping_frame_stops_at_the_cap():
    """Spec 5.2 (user, 2026-10-13): "an up step is never taken past the cap."

    It is SUPPRESSED, not taken at the cap, and the difference is the cadence
    timer: the clamp makes the setpoint the cap, the up branch wants the cap
    plus 0.1 A, the second clamp returns it to the cap, and the setpoint has
    then not moved, so nothing is recorded. A core that instead recorded a
    step here would send the same byte and sit a full 0.28 s behind the cap
    the way back up -- which is why this asserts the timer and not only the
    value.
    """
    b = _above_the_cap_with_a_step_due()
    t_before = b.core.t_hold_step
    b.charge_info(6.0)
    cap = b.core._evse_cap_ca()
    ok(b.core.hold_ca > cap,
       "the setpoint is above the cap before the frame (%s cA over %s cA)"
       % (b.core.hold_ca, cap))
    i = _hold_frame(b, 300.0, 5.0, dt_ms=400, vmax=3.590)
    ok(b.core.hold_ca == cap,
       "an up step due on the clamping frame stops AT the cap, never past it "
       "(%s cA)" % b.core.hold_ca)
    ok(abs(i - 6.00) < 0.03,
       "and that is the byte on the wire (%.2f A)" % i)
    ok(b.core.t_hold_step == t_before,
       "the suppressed step did not restart the cadence, so the hold can "
       "follow the cap up on the very next frame")


def test_the_hold_stays_inside_the_evse_cap():
    """Spec 5.2: "It stays between 0 A and the EVSE cap of section 4", and
    the cap is instantaneous -- an EVSE with load management genuinely
    reduces the pilot mid-session."""
    b = _released(ibat=0.3, chg_max=2.75, max_avail_a=16.0)
    for _ in range(160):
        i = _hold_frame(b, 300.0, 0.3)
    ok(abs(i - 16.0) < 1e-6,
       "the hold climbs no further than maxAvail 16 A (%.2f A)" % i)
    b.t += 400
    b.charge_info(6.0)                    # the EVSE derates mid-hold
    i = _hold_frame(b, 300.0, 0.3)
    ok(abs(i - 6.0) < 1e-6,
       "and a derate brings the hold straight down with it, not one step "
       "per 0.28 s (%.2f A)" % i)


def test_the_hold_follows_the_permission_to_zero():
    """Spec 5.2: between 0 A and the cap -- "following it down to 0 A if it
    has not reached 0 A by the release"."""
    b = _released(ibat=5.0, chg_max=2.75)
    for _ in range(60):
        i = _hold_frame(b, 0.0, 5.0)
    ok(abs(i) < 1e-6, "the hold reaches 0 A (%.2f A)" % i)
    ok(b.core.hold_ca == 0,
       "and stops there rather than going negative (%d cA)" % b.core.hold_ca)


def test_the_hold_touches_only_the_page_01_setpoint():
    """Spec 5.2: it "changes nothing else: page 00 -- and with it Low Power
    mode -- and every other frame reach the charger as the VCU sends them".

    The 03.02 / 03.07 reverts of section 4 are part of the override and stop
    at the release with everything else.
    """
    b = _released()
    for data in (P.enc_master(1, P.MODE_LOW_POWER),
                 bytes((0x03, 0x02, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66)),
                 bytes((0x03, 0x07, 0x11, 0x22, 0x33, 0x44, 0x55, 0x66)),
                 bytes((0x02, 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06))):
        out = b.veh(0x18EFC000, data)
        sent = [d for s, f, _e, d in out
                if s == M.TO_CHARGER and f == M.CMD_ID]
        ok(sent == [data],
           "page %02X %02X reaches the charger byte-exact in HOLD"
           % (data[0], data[1]))
    ok(b.core.hold_ca is not None, "and the hold is still ours throughout")


def test_the_hold_rewrites_the_setpoint_and_mirrors_it():
    """Spec 5.2: "The interposer's mirror traffic (section 8) continues for
    the hold's page-01 frames and ends when the core is transparent"."""
    b = _released()
    asked = P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, 380)
    out = b.veh(0x18EFC000, asked)
    mirrored = [d for _s, f, _e, d in out if f == M.mirror_id(M.CMD_ID)]
    sent = [d for s, f, _e, d in out
            if s == M.TO_CHARGER and f == M.CMD_ID]
    ok(len(mirrored) == 1 and mirrored == sent,
       "the page-01 frame is mirrored as the charger received it")
    ok(abs(P.dec_setpoint(sent[0])[0] - P.dec_setpoint(asked)[0]) < 1e-6,
       "and Vlim is forwarded verbatim -- only Ilim is ours")


def test_the_hold_ends_at_a_flow_drop():
    """Spec 6: the flow-drop row names HOLD. From TERMINATED the core is a
    wire and the handle-pull signals that follow cannot trip anything."""
    b = _released()
    out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_LOW_POWER))
    ok(b.state() == "TERMINATED", "the flow drop ends the hold")
    ok(out[0][3] == P.enc_master(0, P.MODE_LOW_POWER),
       "and that frame itself reaches the charger unmodified (A5)")
    n_mod = b.core.stats["modified"]
    b.commanded_ilim(2.9)
    ok(b.core.stats["modified"] == n_mod,
       "the page-01 rewrite has stopped: the core is transparent")


def test_the_hold_ends_at_the_chargers_plug_out_report():
    """Spec 6: `vehicleConnected` 1 -> 0 while holding does what a flow drop
    does. The handle is out; the VCU's own flow drop follows ~1.4 s later."""
    b = _released()
    b.charger_status(12, vehicle_connected=0)
    ok(b.state() == "TERMINATED", "the plug-out report ends the hold")
    n_mod = b.core.stats["modified"]
    b.commanded_ilim(2.9)
    ok(b.core.stats["modified"] == n_mod,
       "and the setpoint is the VCU's again")


def test_a_trip_in_the_hold_latches_safe_and_repeats_nothing():
    """Spec 6: "the page-01 rewrite stopped at once if we were holding (5.2;
    page 00 is already the VCU's, so nothing is repeated)"."""
    b = _released()
    synth_before = b.core.stats["synth"]
    out = b.charger_fault(BELINV_inverterFault=1)
    ok(b.state() == "SAFE", "a charger fault in HOLD trips to SAFE")
    ok("inv=1" in (b.core.trip_reason or ""), "the reason is recorded")
    ok([o for o in out if o[0] == M.TO_CHARGER] == [],
       "and NOTHING is repeated toward the charger")
    b.hold_fresh(25, vmax=3.593, chg_max=2.75, ibat=0.3,
                 resend_low_power=False)
    ok(b.core.stats["synth"] == synth_before,
       "not on the following ticks either (%d frames)"
       % (b.core.stats["synth"] - synth_before))
    n_mod = b.core.stats["modified"]
    b.commanded_ilim(2.9)
    ok(b.core.stats["modified"] == n_mod, "the rewrite stopped at the trip")


def test_the_hold_still_watches_for_stale_bms_frames():
    """Spec 5.2: "The trips of section 6 apply throughout, including 0x410
    staleness, since the hold reads bcm_ibat from it."

    0x410 is the message that carries ibat, so this is the hold reading a
    number that has stopped arriving -- the case 5.2 calls out by name. The
    trips are raised on the clock, in tick(), which until 2026-10-08 returned
    early for every state but MONITOR and OVERRIDE.
    """
    b = _released()
    for _ in range(4):
        b.t += 100
        b.charger_status(12)
        b.bms(vmax=3.593, chg_max=2.75, ibat=0.3, skip=(0x410,))
        b.tick()
    ok(b.state() == "HOLD", "400 ms without 0x410 is inside the threshold")
    b.t += 200
    b.charger_status(12)
    b.bms(vmax=3.593, chg_max=2.75, ibat=0.3, skip=(0x410,))
    b.tick()
    ok(b.state() == "SAFE", "past 500 ms it trips")
    ok("0x410" in (b.core.trip_reason or ""),
       "naming the message that went stale (%s)" % b.core.trip_reason)


def test_the_hold_still_watches_the_hard_ceiling():
    """Spec 6: the 3610 mV backstop has no debounce and no state condition.
    It is the last defence while we are the one commanding current."""
    b = _released()
    b.t += 100
    b.bms_430(vmax=3.611)
    ok(b.state() == "SAFE", "3611 mV in HOLD trips at once")
    ok("hard ceiling" in (b.core.trip_reason or ""),
       "with the ceiling named (%s)" % b.core.trip_reason)


def test_the_hold_reports_its_own_setpoint_in_the_diagnostics():
    """Spec 8.2: the status frame carries OUR COMMANDED CURRENT. In HOLD that
    is the hold setpoint, not the BMS permission capped by the EVSE -- the
    two differ by up to a step, and by much more just after the entry."""
    b = _released()
    b.core.hold_ca = 150
    status = dict(b.core.diag_frames(b.t, 0, 0))[M.DIAG_STATUS_ID]
    ok(status[2] == M.S_HOLD and M.STATE_NAMES[status[2]] == "HOLD",
       "the status frame reports state %d, HOLD" % status[2])
    ok(status[5] == 15,
       "and 1.50 A as 15 in the 0.1 A field (%d)" % status[5])
    # The schema is a literal because 5 IS the published wire layout, and a
    # case that read it from the module could not break on a layout change.
    # HOLD and this field's meaning were published at schema 4; schema 5
    # (user, 2026-11-23) retired the firmware version, so byte 1 is
    # reserved and 0, and a swap of the two bytes still fails here.
    ok((status[0], status[1]) == (5, 0),
       "under diag schema 5, with byte 1 reserved and 0 (%d/%d)"
       % (status[0], status[1]))
    line = b.core.diag_line(b.t, 0, 0)
    ok("HOLD" in line, "the human diag line says HOLD too")
    ok("1.5" in line, "and carries the same setpoint (%s)" % line)


def test_the_hold_has_no_time_limit():
    """Spec 6 (user, 2026-10-09): "override longer than 6 hours (OVERRIDE
    only; the hold has no time limit, 5.2)".

    The cap is counted from t_enter, which _goto resets, so entering HOLD
    restarts that clock -- this has to be checked past the cap measured from
    the HOLD entry, not from the start of the session, or it passes on the
    reset rather than on the rule. Config'd down to 2 s, as
    test_session_cap_trips does, so the case runs in milliseconds.
    """
    b = Bench(override_max_ms=2000)
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.hold_fresh(34, vmax=3.593, chg_max=2.75, ibat=0.3,
                 resend_low_power=False)
    ok(b.state() == "HOLD", "released into HOLD")
    t_entered = b.t
    for _ in range(40):
        _hold_frame(b, 2.75, 2.7)
    ok(b.t - t_entered > 2000 * 3,
       "the bench is now %d ms into the hold, past three times the cap"
       % (b.t - t_entered))
    ok(b.state() == "HOLD", "and the hold has not tripped")
    ok(b.core.trip_reason is None, "with no trip reason recorded")


def test_charge_during_the_hold_ends_it_into_passthrough():
    """Spec 6 (user, 2026-10-09): a CHARGER command with the flow bit on
    during the hold ends it at once -- page 01 forwarded untouched, the core
    straight to PASSTHROUGH, re-armable as after a TERMINATED.

    STRAIGHT to PASSTHROUGH, not via TERMINATED: the VCU sends a page-00
    change as a burst of frames, so a route through TERMINATED would hit the
    "CHARGE again" branch on frame 2 and land in PASSTHROUGH ~50 ms later
    anyway -- latched in appearance only. This checks the FIRST frame.
    """
    b = _released()
    out = b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "PASSTHROUGH",
       "the first CHARGER frame takes the hold to PASSTHROUGH, not "
       "TERMINATED (%s)" % b.state())
    ok(out[0][3] == P.enc_master(1, P.MODE_CHARGER),
       "and that frame itself reaches the charger unmodified")
    ok(b.core.hold_ca is None, "the hold setpoint is forgotten")
    n_mod = b.core.stats["modified"]
    i = b.commanded_ilim(19.0)
    ok(b.core.stats["modified"] == n_mod,
       "page 01 is forwarded untouched from here on")
    ok(abs(i - 19.0) < 0.06,
       "the VCU's own 19 A reaches the charger (%.2f A)" % i)
    ok(any("hold ended" in e[2] for e in b.core.events),
       "and the end of the hold is logged")


def test_charge_with_the_flow_bit_off_in_the_hold_is_a_handle_pull():
    """Spec 6: with the flow bit off it is the first frame of a handle pull
    (00 00 01) -- about three in four pulls still read mode CHARGER -- and
    the flow-drop row covers it, to TERMINATED.

    This is the case the new branch must NOT catch. It cannot, twice over:
    the flow-drop check runs before the page-00 chain and has already left
    HOLD, and the branch tests the flow bit anyway.

    WHAT THIS CASE CANNOT SEE, measured rather than assumed: deleting the
    branch's `and self.vcu_flow` leaves the whole suite green, because the
    upstream flow-drop check has already taken the core out of HOLD by the
    time the chain runs. So this case pins the OUTCOME, not either guard.
    The flow test stays anyway -- it makes the branch correct on its own
    terms instead of correct because of a check eighty lines earlier, and
    that is the kind of coupling the A5 teardown defect was made of.
    """
    b = _released()
    out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_CHARGER))
    ok(b.state() == "TERMINATED",
       "a CHARGER frame with the flow bit off ends the hold as a handle "
       "pull, in TERMINATED (%s)" % b.state())
    ok(out[0][3] == P.enc_master(0, P.MODE_CHARGER),
       "forwarded unmodified, no repeat (A5)")
    b.t += 100
    b.bms(vmax=3.593, chg_max=2.75, ibat=0.3)
    b.tick()
    ok(b.state() == "TERMINATED",
       "and it stays there: the teardown that follows re-arms nothing")


def test_the_hold_sets_the_override_active_flag():
    """Spec 8.2 / schema 4 (user, 2026-10-09): 0x7F4 B4 bit 5 is 1 "while
    the core is rewriting the VCU's commands: OVERRIDE, pages 00/01/03, and
    HOLD, page 01". It read 0 in HOLD until this ruling."""
    def bit5(bench):
        return (dict(bench.core.diag_frames(bench.t, 0, 0))[M.DIAG_STATUS_ID][4]
                >> 5) & 1

    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    ok(bit5(b) == 0, "clear in MONITOR, where nothing is rewritten")
    b.low_power()
    ok(b.state() == "OVERRIDE" and bit5(b) == 1, "set in OVERRIDE")
    b.hold_fresh(34, vmax=3.593, chg_max=2.75, ibat=0.3,
                 resend_low_power=False)
    ok(b.state() == "HOLD" and bit5(b) == 1,
       "and still set in HOLD, where page 01 is ours")
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH" and bit5(b) == 0,
       "clear again once the core is transparent")


# --- spec 6: trips and the vehicle's commands --------------------------------

def test_trip_during_override_goes_transparent_and_latches_safe():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 5000
    b.charger_status(12)
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_fault(BELINV_inverterFault=1)
    ok(b.state() == "SAFE", "a trip during override goes straight to SAFE")
    ok("inv=1" in (b.core.trip_reason or ""), "trip reason records the fault")
    first = [o for o in b.out if o[0] == M.TO_CHARGER]
    ok(len(first) == 1 and first[0][3] == P.enc_master(1, P.MODE_LOW_POWER),
       "the trip repeats the VCU's standing Low Power at once")
    originated = b.hold_fresh(35, vmax=3.340, chg_max=300.0,
                              resend_low_power=False)
    ok(len(first) + len(originated) == b.core.cfg.burst_frames
       and all(f == P.enc_master(1, P.MODE_LOW_POWER) for f in originated),
       "spec 6: a trip during an override repeats like a release")
    out = b.low_power()
    ok(emitted_mode(out) == P.MODE_LOW_POWER, "the VCU's hold passes through in SAFE")
    ok(b.state() == "SAFE", "SAFE is latched")
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "SAFE", "SAFE is not re-armable on CHARGER")
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH", "only the VCU's own STAND_BY clears SAFE")


def test_source_11_with_the_plug_in_does_not_end_the_override():
    """Spec 6 (decided 2026-10-03): shutdownSource 11 is NOT a trigger.

    It is a latched "last stop" reason, not a live report. On the original
    Bel unit (replaced 2026-05-03) it stayed at 11 with the plug still in
    for 84-162 s, three times in the corpus. `charging45` has 209 such
    frames over 83 s, every one with vehicleConnected = 1, and triggering
    on them left the core transparent for the rest of the session and
    swallowed the charger fault that followed at t=178138.

    So: source 11 with the flag up changes nothing, and a charger fault
    after it must still trip."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    b.t = 5000
    b.charger_status(state=12, shutdown_src=11, vehicle_connected=1)
    ok(b.state() == "OVERRIDE", "source 11 with the plug in is not a plug-out")
    b.t = 6000
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_status(state=12, shutdown_src=11, vehicle_connected=1)
    ok(b.state() == "OVERRIDE", "still overriding while it stays latched")
    # the charger fault that charging45 lost
    b.t = 7000
    b.charger_fault(BELINV_inverterFault=1)
    ok(b.state() == "SAFE", "and a charger fault after it still trips")
    ok(b.core.trip_reason is not None and "fault" in b.core.trip_reason,
       "the trip names the charger fault")


def test_charger_handle_pull_vehicle_connected_ends_the_override():
    """Spec 6: vehicleConnected going 1 -> 0 alone ends it, with the source
    still reading 0. In 12 of the 13 corpus pulls both flags drop in the
    same frame as the source-11 report, but either is sufficient."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    b.t = 5000
    b.charger_status(state=12, shutdown_src=0, vehicle_connected=0)
    ok(b.state() == "TERMINATED",
       "vehicleConnected 1 -> 0 ends the override at once, on the flag alone")
    ok(b.core.trip_reason is None, "and it is not a trip")
    ok(b.core.stats["synth"] == 0, "no repeat burst")


def test_hvil_before_the_flow_drop_does_not_trip():
    """Spec 6: the whole point of the rule.

    HVIL opens AT the flow drop, and in 5 of the 13 source-11 pulls up to
    20 ms BEFORE it. That used to trip "HVIL open" mid-override. With the
    charger's report ending the override ~1 s earlier, the HVIL arrives in
    TERMINATED, where nothing can trip."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    b.t = 5000
    b.charger_status(state=15, shutdown_src=11, vehicle_connected=0)
    ok(b.state() == "TERMINATED",
       "the flag dropping ended it (source 11 rides along, as on a real pull)")
    # HVIL opens 20 ms BEFORE the VCU's flow drop, ~1 s after the report
    b.t = 5980
    b.bms(vmax=3.340, chg_max=300.0, hvil=0)
    ok(b.core.trip_reason is None, "HVIL before the flow drop does not trip")
    b.t = 6000
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_LOW_POWER))
    b.t = 6250
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH" and b.core.trip_reason is None,
       "and the session closes out clean, with no fault in the log")


def test_charger_stop_source_3_is_not_a_handle_pull():
    """Spec 6: only source 11. Source 3 is the charger stopping itself, 24
    endings in the corpus, with the connected flags staying up. It must
    reach the normal trip path -- the 5 s state debounce -- not be mistaken
    for an unplug."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 1000
    b.charger_status(state=15, shutdown_src=3, vehicle_connected=1)
    ok(b.state() == "OVERRIDE",
       "source 3 does not end the override as a handle pull")
    b.t = 3000
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_status(state=15, shutdown_src=3, vehicle_connected=1)
    b.tick()
    ok(b.core.trip_reason is None, "still inside the 5 s debounce")
    b.t = 6500
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_status(state=15, shutdown_src=3, vehicle_connected=1)
    b.tick()
    ok(b.core.trip_reason is not None and "state 12" in b.core.trip_reason,
       "and trips on the state debounce, as a charger-first stop should")


def test_battery_led_stop_source_4_still_trips():
    """Spec 6: source 4 is battery-led -- the BMS's EPO comes about 0.15 s
    first -- and it is a real stop that must TRIP, not a handle pull."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    b.t = 1000
    # the BMS's EPO leads the charger's report
    b.bms(vmax=3.340, chg_max=300.0, epo=1)
    ok(b.state() == "SAFE", "the EPO trips")
    ok(b.core.trip_reason is not None and "EPO" in b.core.trip_reason.upper(),
       "and the trip names the EPO")
    b.t = 1150
    b.charger_status(state=15, shutdown_src=4, vehicle_connected=1)
    ok(b.state() == "SAFE",
       "the charger's source-4 report does not undo the latch")


def test_every_charger_frame_reaches_the_vehicle():
    """Spec 2: every frame is forwarded, in every state.

    The general form of the bug review probe Q4 found: the plug-out trigger
    did `return out` before the forwarding code, so the one frame carrying
    `vehicleConnected` = 0 was swallowed and the VCU learned of the plug-out
    only from the next mux-0 frame, about 0.4 s later. The differential
    could not see it -- both cores had the same early return -- and no test
    asserted that a triggering frame is still forwarded.

    So this asserts the invariant rather than the instance: drive the core
    through every state it has, and for each charger frame in, require
    exactly one vehicle-side copy out carrying that id."""
    b = Bench()

    def one_copy(label, fid, data):
        out = b.chg(fid, data)
        copies = [d for s, f, _e, d in out if s == M.TO_VEHICLE and f == fid]
        ok(len(copies) == 1,
           "%s in %s: exactly one vehicle-side copy (got %d)"
           % (label, b.state(), len(copies)))
        ok(not copies or copies[0] == data,
           "%s in %s: forwarded unmodified" % (label, b.state()))

    # PASSTHROUGH, before anything is known
    one_copy("status", 0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_state": 8, "BELINV_vehicleConnected": 1},
        "BELINV_statusMultiplexer", 0))
    b.chg(M.CHG_PILOT, pilot(0))
    one_copy("pilot", M.CHG_PILOT, pilot(0))

    # MONITOR
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    ok(b.state() == "MONITOR", "armed")
    one_copy("status", 0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_state": 12, "BELINV_vehicleConnected": 1},
        "BELINV_statusMultiplexer", 0))

    # OVERRIDE
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    one_copy("info", 0x18FFD9C0, P.encode(P.BEL, 0x18FFD9C0, {
        "BELINV_maxAvailableChargingCurrent": 16.0, "BELINV_vehicleState": 3}))

    # the plug-out frame itself -- the instance that started this
    b.t = 5000
    one_copy("plug-out", 0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_state": 15, "BELINV_vehicleConnected": 0},
        "BELINV_statusMultiplexer", 0))
    ok(b.state() == "TERMINATED", "and it still ended the override")

    # TERMINATED
    one_copy("status", 0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_state": 15, "BELINV_vehicleConnected": 0},
        "BELINV_statusMultiplexer", 0))

    # SAFE
    b2 = Bench()
    b2.arm(vmax=3.340, chg_max=300.0)
    b2.low_power()
    b2.bms(vmax=3.700, chg_max=300.0)
    ok(b2.state() == "SAFE", "tripped")
    b = b2
    one_copy("status", 0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_state": 12, "BELINV_vehicleConnected": 1},
        "BELINV_statusMultiplexer", 0))
    one_copy("fault", 0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_inverterFault": 1, "BELINV_buckBoostFault": 0,
                            "BELINV_hvBatteryOverVoltage": 0,
                            "BELINV_overTemperature": 0},
        "BELINV_statusMultiplexer", 3))


def test_flow_drop_ends_the_override():
    """Spec 6 (changed 2026-09-30): a flow drop ends the override and the core
    goes transparent (TERMINATED). There is no teardown window: the
    handle-pull signals that follow arrive in a state where nothing can trip,
    so nothing has to be suppressed. Measured: flow 0, HVIL open +30 ms,
    STAND_BY +250 ms, EPO."""
    for start_override in (False, True):
        b = Bench()
        b.arm(vmax=3.340, chg_max=300.0)
        if start_override:
            b.low_power()
            ok(b.state() == "OVERRIDE", "overriding")
        b.t = 5000
        out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_LOW_POWER if start_override
                                             else P.MODE_CHARGER))
        ok(b.state() == "TERMINATED",
           "the flow drop ends the override (override=%s)" % start_override)
        ok(emitted_mode(out) == (P.MODE_LOW_POWER if start_override
                                 else P.MODE_CHARGER),
           "the flow-drop frame reaches the charger unmodified")
        b.t = 5030
        b.charger_status(15)
        b.bms(vmax=3.340, chg_max=300.0, hvil=0)
        ok(b.core.trip_reason is None, "HVIL open after the flow drop is not a trip")
        b.t = 5280
        out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
        ok(b.state() == "PASSTHROUGH" and emitted_mode(out) == P.MODE_STANDBY,
           "STAND_BY ends the session, forwarded untouched")
        b.bms(vmax=3.340, chg_max=300.0, hvil=0, epo=1, mainc=14)
        ok(b.core.trip_reason is None and b.state() == "PASSTHROUGH",
           "EPO and the contactors after STAND_BY are not trips either")
        ok(b.core.stats["synth"] == 0,
           "no repeat on a flow drop (override=%s)" % start_override)


def test_no_longer_rewriting_after_a_flow_drop():
    """The teardown window this replaced suppressed EVERY trip, including the
    3610 mV ceiling and staleness, and left the core in OVERRIDE still
    rewriting 60 of 60 page-01 frames (review P2). The override now ends at
    the flow drop, so the point is that the rewriting stops."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    b.t = 5000
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_LOW_POWER))
    b.t = 5100
    out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_LOW_POWER))
    ok(emitted_mode(out) == P.MODE_LOW_POWER,
       "no longer rewriting the mode after the flow drop")
    b.bms(vmax=3.700, chg_max=300.0)
    ok(b.state() == "TERMINATED",
       "transparent, and 3700 mV arms nothing from here")


def test_arm_delay_latches_nothing():
    """Spec 3 (A7): inside the arm delay the core waits. It must not accept,
    which the old order did -- the evap and SoC accept branches ran BEFORE
    the delay check, so a Low Power inside the delay latched TERMINATED for
    the whole session on an SoC the BMS can report 10-20 % off for ~60 s
    after it starts."""
    for evap_flag, soc in ((0, 80.0), (1, 60.0)):
        b = Bench(arm_delay_ms=75000)
        b.arm(vmax=3.340, chg_max=300.0, soc=soc, evap=evap_flag)
        b.t = 10000
        out = b.low_power()
        ok(b.state() == "MONITOR",
           "still MONITOR inside the delay (evap=%d soc=%.0f)" % (evap_flag, soc))
        ok(emitted_mode(out) == P.MODE_LOW_POWER,
           "the Low Power reaches the charger untouched inside the delay")
        ok(b.core.stats["modified"] == 0, "nothing rewritten inside the delay")


def test_arm_delay_then_decides_on_the_standing_command():
    """Spec 3: when the delay ends the core decides on the VCU's standing
    command from the tick path, and repeats it (4.1) because there is no
    frame to rewrite."""
    b = Bench(arm_delay_ms=75000)
    b.arm(vmax=3.340, chg_max=300.0)
    b.t = 10000
    b.low_power()
    ok(b.state() == "MONITOR", "waiting out the delay")
    bursts = b.hold_fresh(800, step_ms=100, resend_low_power=False)
    ok(b.state() == "OVERRIDE", "overrides once the delay has elapsed")
    ok(len(bursts) > 0, "and repeats the standing command to the charger")


def test_frame_path_requires_the_flow_bit():
    """Spec 3 (A5, review P7): a first Low Power arriving with flow 0 was
    overridden on the frame path, entering OVERRIDE during a teardown. The
    tick path always checked the flow bit; the frame path did not."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    out = b.veh(0x18EFC000, P.enc_master(0, P.MODE_LOW_POWER))
    ok(b.state() != "OVERRIDE", "a Low Power with flow 0 does not override")
    ok(emitted_mode(out) == P.MODE_LOW_POWER, "and is forwarded untouched")


def test_boot_into_a_running_session_stays_out():
    """Spec 3 (A3): the first pilot-timer value after power-up decides. 2 or
    more minutes means the session is already running, and a core that never
    heard the VCU standing page 00 must not join it."""
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(5))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    ok(b.state() == "PASSTHROUGH", "does not arm into a session already running")
    b.low_power()
    ok(b.state() == "PASSTHROUGH", "and does not override in it")


def test_boot_lock_holds_when_the_charge_is_observed_first():
    """Spec 3 (A3): the boot fallback must not depend on frame ORDER.

    This is the case the first version of these tests hid by sending the
    pilot frame before arming. On the truck the order is usually the other
    way round: 0x18FFD4C0 is 10 Hz and 0x18FFD8C0 is 1 Hz (measured 10:1 in
    every session -- 3000/300, 1648/165, 482/48, 517/52), so the charge is
    routinely observable before the first pilot value arrives.

    With `boot_locked` as the only guard the core armed first, the later
    pilot value of 5 set the flag but changed nothing, and the next Low
    Power was overridden -- the exact defect the fallback exists to prevent.
    Found by the review session's batch1_probes.py Q1."""
    b = Bench()
    # the charge is fully observable, but no pilot value has been read yet
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    b.charger_status(12)
    b.charge_info(16.0)
    b.evap(1)
    b.bms(vmax=3.340, chg_max=300.0, soc=83.0)
    ok(b.state() == "PASSTHROUGH",
       "does not arm before the first pilot value has been read")
    # only now does the Bel unit's 1 Hz frame arrive, and it says 5 minutes
    b.chg(M.CHG_PILOT, pilot(5))
    ok(b.state() == "PASSTHROUGH", "a late value of 5 still keeps us out")
    b.bms(vmax=3.340, chg_max=300.0, soc=83.0)
    ok(b.state() == "PASSTHROUGH", "and the charge does not arm it afterwards")
    b.low_power()
    ok(b.state() == "PASSTHROUGH", "so the Low Power is never overridden")
    ok(b.core.stats["modified"] == 0, "nothing rewritten")


def test_no_pilot_frame_means_no_override():
    """The cost of the ordering fix, stated as a test: a charger that never
    sends 0x18FFD8C0 is never overridden.

    That errs toward the truck's own charging, which is the right direction,
    and no session in the corpus has charger status frames without pilot
    frames. If that ever changes this test is where it will show."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, soc=83.0, evap=1, pilot_min=None)
    ok(b.state() == "PASSTHROUGH", "never arms without a pilot frame")
    b.low_power()
    ok(b.state() == "PASSTHROUGH", "and never overrides")


def test_boot_early_in_a_session_joins_it():
    """Spec 3 (A3): 0 or 1 minutes means we may join. The 1-minute resolution
    makes that window unavoidable."""
    for mins in (0, 1):
        b = Bench()
        b.chg(M.CHG_PILOT, pilot(mins))
        b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
        ok(b.state() == "MONITOR", "joins a session %d min old" % mins)


def test_pilot_timer_stepping_back_is_a_session_boundary():
    """Spec 6.1: the timer returns to 0 at every handle pull, so a backwards
    step is a new plug-in. It clears SAFE -- the case that matters is a
    charge that failed at one handle and was moved to another."""
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    b.low_power()
    b.bms(vmax=3.700, chg_max=300.0)
    ok(b.state() == "SAFE", "tripped and latched")
    b.chg(M.CHG_PILOT, pilot(7))
    ok(b.state() == "SAFE", "still latched while the timer runs forward")
    b.chg(M.CHG_PILOT, pilot(0))
    ok(b.state() == "PASSTHROUGH", "the backwards step clears SAFE")
    ok(b.core.trip_reason is None, "and clears the trip reason")
    ok(not b.core.chg_seen_charging,
       "and the charger-reached-12 observation")
    # That flag no longer gates arming (spec 3, 2026-10-09) -- the latest
    # charger status does -- so clearing it here is no longer what stops the
    # next session arming on this one's charger. It still matters: the
    # departure debounce counts only a departure FROM charging, and STATUS
    # B4 bit 1 publishes it. The arming protection is now that the status
    # has to be a current 12, which
    # test_a_state_12_the_charger_has_stopped_refreshing_does_not_arm pins.


def test_a_boundary_that_changes_no_state_is_still_logged():
    """Spec 6.1: the boundary must be visible even when it moves nothing.

    `_session_boundary` used to log only through `_goto`, so a clear_safe
    boundary arriving while the core was already in PASSTHROUGH reset
    chg_seen_charging, boot_locked, max_avail and learned_ilim in silence.
    That is the ORDINARY case for the pilot timer: the charger reports the
    handle out, which ends the session, and only then does the timer return
    to 0 -- so in a real plug-out the one boundary spec 6.1 cares most about
    left no record at all. Found when restart-after-standby failed on an
    event the core had in fact performed."""
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    b.chg(M.CHG_PILOT, pilot(4))
    ok(b.core.chg_seen_charging, "the charger was seen delivering")

    # the plug-out ends the session first, exactly as the charger reports it
    b.t += 1000
    b.chg(0x18FFD4C0, P.encode(
        P.BEL, 0x18FFD4C0, {"BELINV_state": 15, "BELINV_vehicleConnected": 0},
        "BELINV_statusMultiplexer", 0))
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH", "session over before the timer resets")

    n_before = len(b.core.events)
    b.t += 1000
    b.chg(M.CHG_PILOT, pilot(0))
    ok(not b.core.chg_seen_charging,
       "the boundary cleared the charger-reached-12 observation")
    ok(len(b.core.events) > n_before,
       "and SAID so -- a boundary that resets the session must be in the log "
       "whether or not it also changes state")
    ok(any("pilot timer stepped back" in e[2]
           for e in b.core.events[n_before:]),
       "named as the pilot timer stepping back")


def test_a_session_end_burst_logs_once_but_resets_every_frame():
    """Spec 6.1: one boundary, one line -- and the reset still level-triggered.

    The VCU sends its STAND_BY as a 20-frame burst, so once the
    boundary started logging in PASSTHROUGH a single session end read as
    twenty identical lines. The event ring is bounded, so that is not merely
    untidy: it evicts real history.

    The reset behind the log deliberately stays per-frame. `_maybe_arm` does
    not look at the VCU's mode, so it is the repeated clearing of
    chg_seen_charging that stops the core arming while the VCU is commanding
    STAND_BY -- making the whole boundary edge-triggered would change
    behaviour, not just output."""
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    ok(b.state() == "MONITOR", "armed")

    b.t += 1000
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH", "the first frame of the burst ends it")
    n_after_first = len(b.core.events)

    for i in range(19):
        b.t += 10
        b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))

    ok(len(b.core.events) == n_after_first,
       "the other 19 frames add no further lines (got %d extra)"
       % (len(b.core.events) - n_after_first))

    # ...and the reset behind the collapsed log is still per-frame. Set the
    # observation the boundary exists to clear, then send one more frame of
    # the same burst: it must be cleared again, silently.
    b.core.chg_seen_charging = True
    n_before = len(b.core.events)
    b.t += 10
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(not b.core.chg_seen_charging,
       "a later frame of the burst still clears chg_seen_charging -- the "
       "reset is level-triggered, only the log is an edge")
    ok(len(b.core.events) == n_before, "and still logs nothing")


def test_charger_silence_boundary_does_not_clear_safe():
    """Spec 6.1: 20 s of charger silence resets the session but NOT SAFE.
    Silence trips the core at 500 ms, and the same silence continuing must
    not undo the latch it set."""
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding")
    b.t = 1000
    b.tick()
    ok(b.state() == "SAFE" and "stale" in (b.core.trip_reason or ""),
       "500 ms of silence trips")
    b.t = 30000
    b.tick()
    ok(b.state() == "SAFE", "20 s of continuing silence does NOT clear SAFE")
    ok(not b.core.chg_seen_charging,
       "but it does reset the rest of the session state")


def test_charger_silence_forgets_the_pilot_timer():
    """Spec 6.1: "The charger-silence boundary also forgets the last
    pilot-timer reading. The first reading after the silence is not compared
    with the last one before it, so a timer that comes back lower is not a
    step-back and does not clear SAFE."

    A Bel unit that restarts with the handle still in resumes its timer from
    a lower minute count, which on the wire is indistinguishable from a
    replug. Without the forgetting, that reading would clear the very latch
    the unit's own silence had set.
    """
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    b.chg(M.CHG_PILOT, pilot(9))
    b.low_power()
    ok(b.state() == "OVERRIDE", "overriding, pilot timer at 9 min")
    ok(b.core.pilot_min == 9, "the core is holding 9 as the last reading")

    b.t = 1000
    b.tick()
    ok(b.state() == "SAFE", "500 ms of silence trips")
    b.t = 30000
    b.tick()
    ok(b.state() == "SAFE", "20 s of silence does not clear SAFE")
    ok(b.core.pilot_min is None,
       "and the boundary forgot the last pilot reading")

    b.chg(M.CHG_PILOT, pilot(1))
    ok(b.state() == "SAFE",
       "1 min after a 9 min reading is NOT a step-back across the silence")
    ok(b.core.trip_reason is not None, "so the latch is still intact")

    # The forgetting is scoped to the first reading after the silence. Without
    # this the test would also pass if step-back detection had been deleted
    # outright, which is the same shape of mistake as a check that cannot
    # fail: 1 -> 0 is a genuine step-back and must still end the session.
    b.chg(M.CHG_PILOT, pilot(0))
    ok(b.state() == "PASSTHROUGH",
       "but a step back from the POST-silence reading still clears SAFE")


def test_charger_state_debounce_is_five_seconds():
    """Spec 6 (A8a): raised from 2 s. Measured non-terminal dips out of state
    12 reach 1.2 s, and a Low Power / CHARGER change -- which the core own
    override causes -- resets the charger for 0.8-1.2 s."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 1000
    b.charger_status(15)
    b.t = 3000
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_status(15)
    b.tick()
    ok(b.core.trip_reason is None, "a 2 s dip out of 12 does not trip")
    b.t = 6500
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_status(15)
    b.tick()
    ok(b.core.trip_reason is not None and "state 12" in b.core.trip_reason,
       "but a dip past 5 s does")


def test_hard_ceiling_trips_immediately():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.bms(vmax=3.615, chg_max=300.0)
    ok(b.core.trip_reason is not None, "vmax over the hard ceiling trips")
    ok("hard ceiling" in b.core.trip_reason, "trip names the hard ceiling")
    ok(b.state() == "SAFE", "and latches SAFE")


def test_cell_temperature_is_not_a_trip():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.bms(vmax=3.340, chg_max=300.0, tmax=52.0)
    ok(b.state() == "OVERRIDE" and b.core.trip_reason is None,
       "52 C does not trip: the BMS's own response is what we obey")
    b.bms(vmax=3.340, chg_max=300.0, tmax=-5.0)
    ok(b.state() == "OVERRIDE", "-5 C does not trip either")
    b.bms(vmax=3.340, chg_max=0.0, tmax=52.0)
    ok(abs(b.commanded_ilim() - 0.0) < 0.06,
       "...through the permission we command (BMS says 0 A -> 0 A)")


def test_type2_alarm_does_not_trip():
    """TYPE2 is a latched state this truck charges under. TYPE3 is a fault."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, alarm=2)
    b.low_power()
    ok(b.state() == "OVERRIDE", "TYPE2 must not disarm us")
    b.bms(vmax=3.340, chg_max=300.0, alarm=3)
    ok(b.core.trip_reason is not None, "TYPE3 trips")


def test_staleness_trips():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 5000                      # no frames for 5 s of vehicle time
    b.tick()
    ok(b.core.trip_reason is not None, "stale BMS/charger frames trip")


def test_session_cap_trips():
    b = Bench(override_max_ms=2000)
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.hold_fresh(25, vmax=3.400, chg_max=300.0)
    ok("session cap" in (b.core.trip_reason or ""), "the override cap trips")


def test_charger_command_during_override_ends_it():
    """Spec 6: defined, not expected."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "override engaged")
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "MONITOR", "CHARGER during the override ends it, still armed")
    n_mod = b.core.stats["modified"]
    b.commanded_ilim(19.0)
    ok(b.core.stats["modified"] == n_mod, "the VCU's own setpoint passes untouched")
    b.t = 200000
    b.low_power()
    ok(b.state() == "OVERRIDE", "a later Low Power is decided afresh")


def test_accepted_stop_is_not_rewritten():
    b = Bench()
    b.arm(vmax=3.594, chg_max=2.75, soc=100.0, evap=0)
    out = b.low_power()
    ok(b.state() == "TERMINATED" and emitted_mode(out) == P.MODE_LOW_POWER,
       "genuine stop accepted and forwarded")
    out = b.low_power()
    ok(emitted_mode(out) == P.MODE_LOW_POWER,
       "the VCU's hold keeps passing through after an accepted stop")
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "PASSTHROUGH", "CHARGER after TERMINATED is re-armable")


def test_rearm_after_a_terminated_waits_for_the_chargers_own_state_12():
    """Spec 3 (user, 2026-10-09): "Observed means the charger's latest status
    is state 12 and the contactors are closed now, not that it reached 12
    earlier in the session; this applies equally to re-arming after a
    TERMINATED or a hold ended by the VCU."

    The defect this pins: arming read `chg_seen_charging`, which is latched
    for the session, so the core re-armed the instant CHARGER-with-flow
    returned it to PASSTHROUGH -- even with the charger mid-restart. If the
    restart then outlasted the 5 s state-12 debounce the core tripped itself
    into SAFE over a charger that was coming back. The 83 % start of spec 7
    took 9.1 s, so the wait here is driven past that.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, soc=80.0, evap=0)
    b.low_power()
    ok(b.state() == "TERMINATED", "the evap flag was clear, so the stop was "
                                  "accepted (%s)" % b.state())
    b.t += 100
    b.charger_status(15)
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "PASSTHROUGH", "CHARGER after TERMINATED is re-armable")
    ok(b.core.chg_seen_charging,
       "and the session-latched observation is still set -- it is what used "
       "to arm the core here")
    for _ in range(100):
        b.t += 100
        b.charger_status(15)
        b.bms()
        b.tick()
    ok(b.state() == "PASSTHROUGH",
       "10 s of charger restart does not arm the core (%s)" % b.state())
    ok(b.core.trip_reason is None,
       "and nothing trips while it waits: %s" % b.core.trip_reason)
    b.t += 100
    b.charger_status(12)
    ok(b.state() == "PASSTHROUGH",
       "the charger's own 12 is not itself an arming trigger: arming is "
       "evaluated on 0x410 and 0x440, as it always was (%s)" % b.state())
    b.bms()
    ok(b.state() == "MONITOR",
       "and the next BMS frame arms it (%s)" % b.state())


def test_rearm_after_a_vcu_ended_hold_waits_for_the_chargers_own_state_12():
    """Spec 3 (user, 2026-10-09), the other half of the same sentence: a hold
    the VCU ended with CHARGER and the flow bit on re-arms on the same terms
    as a TERMINATED, so it must wait for a current state 12 too.

    Driven separately rather than parameterised with the TERMINATED case
    because the two reach PASSTHROUGH by different arms of the page-00 chain
    (5.2's hold-ended branch and 6.1's CHARGE-again branch), and the point is
    that the wait is in `_maybe_arm` and so covers both.
    """
    b = _released()
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    ok(b.state() == "PASSTHROUGH", "the VCU's CHARGER ended the hold (%s)"
       % b.state())
    ok(b.core.chg_seen_charging, "with the observation still latched")
    for _ in range(100):
        b.t += 100
        b.charger_status(15)
        b.bms(vmax=3.593, chg_max=2.75, ibat=0.3)
        b.tick()
    ok(b.state() == "PASSTHROUGH",
       "10 s of charger restart does not arm the core (%s)" % b.state())
    ok(b.core.trip_reason is None,
       "and nothing trips while it waits: %s" % b.core.trip_reason)
    b.t += 100
    b.charger_status(12)
    b.bms(vmax=3.593, chg_max=2.75, ibat=0.3)
    ok(b.state() == "MONITOR",
       "and the charger's own 12 arms it (%s)" % b.state())


def test_a_teardown_does_not_rearm_the_core_on_the_ended_sessions_12():
    """Spec 6.1 and spec 3 together: a boundary must keep the core out, and
    after the 2026-10-09 ruling the thing the boundary clears is only half
    of the arming condition.

    `_session_boundary` clears `chg_seen_charging` on every frame of the
    VCU's burst, and that is what keeps the core out while the VCU commands
    STAND_BY -- `_maybe_arm` does not look at the VCU's mode. Nothing clears
    `chg_state`, and nothing may: 0x7F5 B5 is documented as the last
    BELINV_state. So a latest-status term on its own stays satisfied right
    through a teardown, on the 12 the charger sent before it, and the core
    arms with section 6 live in exactly the traffic A5 says must not trip
    anything.

    This case exists because the differential found that and the unit suite
    did not: dropping `chg_seen_charging` from the condition left all 81
    other tests green and made three goldens stale
    (syn_above_ceiling_start at t=100100, syn_balance_hold, charging45).
    """
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    ok(b.state() == "MONITOR", "armed (%s)" % b.state())
    b.t += 100
    b.veh(0x18EFC000, P.enc_master(0, P.MODE_STANDBY))
    ok(b.state() == "PASSTHROUGH", "STAND_BY ends the session (%s)"
       % b.state())
    b.t += 100
    b.bms(vmax=3.340, chg_max=300.0)
    ok(b.core.chg_state == M.CHG_STATE_CHARGING,
       "the charger's last word is still 12 (%d)" % b.core.chg_state)
    ok(b.core._chg_reading_fresh(b.t),
       "and it is only %d ms old, so the latest-status term alone would be "
       "satisfied" % (b.t - b.core.t_chg))
    ok(b.state() == "PASSTHROUGH",
       "yet the core does not re-arm on the ended session's 12 (%s)"
       % b.state())
    b.charger_status(12)
    b.bms(vmax=3.340, chg_max=300.0)
    ok(b.state() == "MONITOR",
       "a 12 sent after the boundary arms it again (%s)" % b.state())


def test_a_state_12_the_charger_has_stopped_refreshing_does_not_arm():
    """Spec 3: the latest status, which a level nothing clears is not.

    `chg_state` is set from every mux-0 frame and reset by nothing -- not
    even a session boundary, which must leave it alone because 0x7F5 B5 is
    documented as the last BELINV_state. So reading it without a freshness
    gate would let a charger that reported 12 and went quiet arm the core
    minutes later, which is the defect the boundary was written to stop
    `chg_seen_charging` causing. This is the case that would catch the fix
    for one defect reintroducing the other.
    """
    b = Bench()
    b.chg(M.CHG_PILOT, pilot(0))
    b.veh(0x18EFC000, P.enc_master(1, P.MODE_CHARGER))
    b.charge_info(16.0)
    b.charger_status(12)
    b.bms(mainc=0, ibat=0.0)
    ok(b.state() == "PASSTHROUGH", "open contactors do not arm")
    b.t += M.Config().chg_stale_ms + 100
    b.bms(mainc=12, ibat=0.0)
    ok(b.state() == "PASSTHROUGH",
       "and a state 12 the charger stopped refreshing %d ms ago is not its "
       "status now (%s)"
       % (M.Config().chg_stale_ms + 100, b.state()))
    b.charger_status(12)
    b.bms(mainc=12, ibat=0.0)
    ok(b.state() == "MONITOR",
       "a current 12, with the contactors already closed, arms it (%s)"
       % b.state())


def test_the_first_hold_step_waits_a_full_cadence_after_the_release():
    """Spec 5.2 (user, 2026-10-09): "Entering the hold counts as a step, so
    the first step comes no sooner than 0.28 s after the release."

    This cannot use `_released()`, which runs on past the release and leaves
    the cadence timer old enough that a step is already due -- the whole
    quantity under test. It stops on the frame that released instead, and
    pins that the entry set the timer before measuring anything.
    """
    b = Bench()
    b.arm(max_avail_a=16.0, vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "overridden first (%s)" % b.state())
    for _ in range(40):
        b.hold_fresh(1, vmax=3.593, chg_max=2.75, ibat=5.0,
                     resend_low_power=False)
        if b.core.state == M.S_HOLD:
            break
    ok(b.state() == "HOLD", "released into HOLD (%s)" % b.state())
    ok(b.core.t_hold_step == b.t,
       "and the entry counted as a step, at the release itself")
    sp0 = b.core.hold_ca
    ok(sp0 is not None and sp0 > 0, "with a setpoint of %s" % sp0)
    _hold_frame(b, 2.75, 5.0, dt_ms=100)
    ok(b.core.hold_ca == sp0,
       "0.1 s later the setpoint has not moved, though ibat is 2.25 A over "
       "the permission and a step is otherwise due (%s)" % b.core.hold_ca)
    _hold_frame(b, 2.75, 5.0, dt_ms=180)
    ok(b.core.hold_ca == sp0 - M.Config().hold_step_ca,
       "and the first step lands at exactly 0.28 s after the release, not "
       "at 0.3 s (%s -> %s)" % (sp0, b.core.hold_ca))


def test_passthrough_is_byte_exact_when_idle():
    b = Bench()
    frames = [(0x410, P.encode(P.EPRI, 0x410, {"bcm_soc": 50.0})),
              (0x18EFC000, P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, 380)),
              (0x18EFC000, P.CONST_03_06),
              (M.VCM_EVAP, f_649(1))]
    for fid, data in frames:
        for _s, f, _e, d in b.veh(fid, data):
            ok(f == fid and d == data, "idle forwarding is byte-exact")


# --- spec 8: diagnostics -----------------------------------------------------

def test_mirror_frames_only_for_modified_frames():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    out = b.low_power()
    ids = [f for _s, f, _e, _d in out]
    ok(M.mirror_id(M.CMD_ID) in ids, "a rewritten page 00 is mirrored")
    mirror = [d for _s, f, _e, d in out if f == M.mirror_id(M.CMD_ID)][0]
    sent = [d for _s, f, _e, d in out if f == M.CMD_ID][0]
    ok(mirror == sent, "the mirror is the frame as sent to the charger")
    out = b.veh(0x410, P.encode(P.EPRI, 0x410, {"bcm_soc": 80.0}))
    ok(all(f != M.mirror_id(0x410) for _s, f, _e, _d in out),
       "an unmodified frame is not mirrored")


def test_diag_frames_carry_state_and_evap():
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, soc=80.0)
    frames = dict(b.core.diag_frames(1000))
    st = frames[M.DIAG_STATUS_ID]
    ok(st[0] == M.DIAG_SCHEMA_VER and st[1] == 0,
       "schema on the wire, byte 1 reserved (schema 5)")
    ok(st[2] == M.S_MONITOR, "state on the wire")
    obs = frames[M.DIAG_OBSERVED_ID]
    ok(obs[4] == 160, "soc half-percent on the wire")
    ok(obs[7] & 0x80, "evap flag on the wire (schema 2)")
    ok((obs[7] & 0x0F) == b.core.vcu_mode, "VCU mode in the low nibble")
    b.evap(0)
    obs = dict(b.core.diag_frames(1000))[M.DIAG_OBSERVED_ID]
    ok(not (obs[7] & 0x80), "evap clear on the wire")
    line = b.core.diag_line(1000)
    ok("evap=0" in line and "schema=%d" % M.DIAG_SCHEMA_VER in line,
       "serial diag line carries the flag and the schema")
    cnt = frames[M.DIAG_COUNTERS_ID]
    ok(cnt[4] == 0 and cnt[5] == 0, "synth counter reads 0 before any repeat")


def test_diag_schema_5_retires_the_firmware_version():
    """Spec 8.2 and 8.3, schema 5 (user, 2026-11-23): 0x7F4 B1 and 0x7F7
    B4-B5 are reserved and sent 0, the schema byte is 5 at 0x7F4 B0 and
    0x7F7 B6, the build id goes out little-endian with the hash's first byte
    most significant (a hash starting 7f197bfd sends fd 7b 19 7f), and the
    serial line's fw=<n> is build=<8 hex>, the hash's first bytes in order."""
    ok(not hasattr(M, "DIAG_FW_VER"), "DIAG_FW_VER is gone from machine.py")
    ok(M.DIAG_SCHEMA_VER == 5, "schema 5 (%d)" % M.DIAG_SCHEMA_VER)
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, soc=80.0)
    frames = b.core.diag_frames(1000, build_id=0x7F197BFD, uptime_ms=3 * 60000)
    ok([f for f, _d in frames] == [M.DIAG_STATUS_ID, M.DIAG_OBSERVED_ID,
                                   M.DIAG_COUNTERS_ID, M.DIAG_BUILD_ID],
       "the four frames in their order")
    ok(all(len(d) == 8 for _f, d in frames), "eight bytes each")
    fr = dict(frames)
    st, bd = fr[M.DIAG_STATUS_ID], fr[M.DIAG_BUILD_ID]
    ok(st[0] == 5 and st[1] == 0, "0x7F4: B0 schema 5, B1 reserved 0 (%r)" % st[:2])
    ok(bytes(bd[:4]) == b"\xfd\x7b\x19\x7f",
       "0x7F7 B0-B3 carry the build id little-endian (%s)" % bytes(bd[:4]).hex())
    ok(bd[4] == 0 and bd[5] == 0, "0x7F7 B4-B5 reserved 0 (%r)" % bd[4:6])
    ok(bd[6] == 5 and bd[7] == 3, "0x7F7 B6 schema 5, B7 uptime 3 min (%r)" % bd[6:])
    line = b.core.diag_line(1000, build_id=0x7F197BFD)
    ok(line.endswith(" build=7f197bfd schema=5"),
       "the serial line ends build=7f197bfd schema=5 (%s)" % line)
    ok(" fw=" not in line, "and has no fw= field")
    ok(b.core.diag_line(1000).endswith(" build=00000000 schema=5"),
       "a core given no build id prints build=00000000")
    ok(b.core.diag_misfits == 0, "no misfit (%d)" % b.core.diag_misfits)


def test_diag_values_are_bounded_at_their_source():
    """Spec 8.2, schema 5: no diag value may overflow its signal -- each is
    capped where it is taken, so the packer's misfit count stays 0 and a
    field saturates rather than going to 0. Every input here is past its
    signal's range."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0, soc=80.0)
    c = b.core
    c.vmax = 10 ** 9
    c.chg_max = -5
    c.soc_half = 999
    c.chg_state = 300
    c.vcu_mode = 0x1F
    c.stats["modified"] = 2 ** 40
    c.stats["synth"] = 10 ** 7
    fr = dict(c.diag_frames(c.t_enter + 10 ** 9, rx_overflow=1000, tx_fail=-3,
                            uptime_ms=10 ** 12, build_id=2 ** 33))
    obs, cnt, bd = fr[M.DIAG_OBSERVED_ID], fr[M.DIAG_COUNTERS_ID], fr[M.DIAG_BUILD_ID]
    st = fr[M.DIAG_STATUS_ID]
    ok(c.diag_misfits == 0, "no misfit (%d)" % c.diag_misfits)
    ok(st[6:8] == b"\xff\xff", "seconds in state saturate at 65535")
    ok(obs[0:2] == b"\xff\xff" and obs[2:4] == b"\x00\x00",
       "vmax saturates at 65535, a negative chg_max reads 0")
    ok(obs[4] == 255 and obs[5] == 255, "SoC and charger state saturate at 255")
    ok(obs[7] & 0x0F == 0x0F and not (obs[7] & 0x30),
       "the VCU mode is its low nibble; bits 4-5 stay 0")
    ok(cnt[0:4] == b"\xff\xff\xff\xff" and cnt[4:6] == b"\xff\xff",
       "modified and synth saturate")
    ok(cnt[6] == 255 and cnt[7] == 0, "rx overflow saturates, tx_fail floors at 0")
    ok(bd[0:4] == b"\xff\xff\xff\xff" and bd[7] == 255,
       "the build id caps at 32 bits, uptime at 255 min")


def test_the_status_frames_come_from_the_generated_table():
    """Spec 8.2, schema 5 (shared/diag D3, D4): the Python core packs with
    intp_diag_table.py, the table generated from the DBC, through
    shared/diag's twin -- the same table the firmware compiles. The table
    is the DBC's schema, and every status frame's signal is in it."""
    import intp_diag_table as T
    ok(T.SCHEMA_VERSION == M.DIAG_SCHEMA_VER,
       "the table is schema %d" % T.SCHEMA_VERSION)
    names = {m["name"]: m for m in T.MESSAGES}
    for name, arb in (("INTP_Status", M.DIAG_STATUS_ID), ("INTP_Observed", M.DIAG_OBSERVED_ID),
                      ("INTP_Counters", M.DIAG_COUNTERS_ID), ("INTP_Build", M.DIAG_BUILD_ID)):
        ok(name in names and names[name]["id"] == arb and names[name]["dlc"] == 8,
           "%s is 0x%X, DLC 8, in the table" % (name, arb))
    sigs = [s["name"] for s in names["INTP_Status"]["signals"]]
    ok("intp_reserved_b1" in sigs and "intp_fw_ver" not in sigs,
       "0x7F4 B1 is intp_reserved_b1 in the table")
    sigs = [s["name"] for s in names["INTP_Build"]["signals"]]
    ok("intp_reserved16" in sigs and "intp_fw_ver16" not in sigs,
       "0x7F7 B4-B5 is intp_reserved16 in the table")
    import json
    import os
    with open(os.path.join(os.path.dirname(os.path.abspath(M.__file__)),
                           "firmware", "shared_pins.json")) as f:
        tag = json.load(f)["shared/diag"]["tag"]
    P, msgs = M._diag_packing()
    where = P.__file__.replace("\\", "/")
    ok(where.endswith("/shared-%s/shared/diag/python/diag_pack.py" % tag),
       "the twin is the pinned checkout's, %s (%s)" % (tag, where))
    ok(msgs["INTP_Status"] is names["INTP_Status"], "packed with the generated table")


def test_trip_codes_match_the_board_enum():
    for text, code in (("vmax 3615 mV over hard ceiling", 1),
                       ("BMS cell_overvolt", 2),
                       ("BMS EPO", 4),
                       ("charger fault inv=1 bb=0 ov=0 ot=0", 8),
                       ("override exceeded session cap", 12)):
        b = Bench()
        b.core.trip_reason = text
        ok(b.core.trip_reason_code() == code, "%r -> %d" % (text, code))


# --- spec 4.1 / 6: the repeat burst and the staleness timers (B-1, B-6, B-7a)

def test_a_tick_raised_trip_sends_all_sixty_repeat_frames():
    """Spec 4.1: every repeat is 60 frames, whichever path raised it (B-1).
    The count here is the spec's, not the core's setting. It was 20 until
    2026-12-28 (user), so the history below counts to 20.

    The trips reachable only from tick() -- BMS or charger stale, the charger
    out of state 12 past the debounce, the 6 h cap -- went through a _trip()
    whose return value tick() discarded. _trip() emits the burst's FIRST
    frame itself and decrements the counter for it, so that frame was built,
    counted in `synth`, and dropped on the floor: 19 frames on the wire
    reported as 20. machine.cpp, which passes `out` by reference into trip(),
    sent 20, and the two known-divergence pairs were this and nothing else.

    Counting `synth` here would not catch it. The count has to come off the
    emitted frames.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "override engaged")

    sent = []
    # Let the BMS go quiet with the charger still fresh: the trip comes from
    # tick(), and SAFE does not stop the burst -- _emit_repeat runs at the top
    # of tick(), above the armed-only return.
    for _ in range(50):
        b.t += 100
        b.charger_status(12)
        for side, fid, _ext, data in b.tick():
            if side == M.TO_CHARGER and fid == M.CMD_ID:
                sent.append(data)
    ok("BMS frames stale" in (b.core.trip_reason or ""),
       "the BMS went stale and tripped from tick()")
    ok(len(sent) == 60,
       "60 repeat frames reach the charger, not 59 (got %d)" % len(sent))
    ok(b.core.stats["synth"] == len(sent),
       "`synth` counts what was actually sent (synth=%d sent=%d)"
       % (b.core.stats["synth"], len(sent)))
    # spec 8.3: the end line carries the count and the reason
    end = _ev(b.core, "REPEAT ended")
    ok(end is not None and (end.a, end.b, end.c) == (60, 60, M.REPEAT_COMPLETE),
       "the repeat's end line says 60 of 60, COMPLETE (%r)" % (end,))


def test_a_repeat_lasts_60_frames_at_50_ms():
    """Spec 4.1: 60 frames at 50 ms, so the last one leaves 2,950 ms after
    the first and the repeat still runs just before it."""
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    b.t = 5000
    b.charger_status(12)
    b.bms(vmax=3.340, chg_max=300.0)
    b.charger_fault(BELINV_inverterFault=1)
    ok(b.state() == "SAFE", "tripped during the override, the repeat started")
    times = [b.t] * len([o for o in b.out if o[0] == M.TO_CHARGER])
    t0 = b.t
    while b.t < t0 + 4000:
        b.t += 10
        times += [b.t for o in b.tick()
                  if o[0] == M.TO_CHARGER and o[1] == M.CMD_ID]
    ok(times == [t0 + 50 * k for k in range(60)],
       "one frame every 50 ms from the trip, 60 in all (%d, last at +%d ms)"
       % (len(times), times[-1] - t0))


def test_each_bms_message_is_timed_on_its_own():
    """Spec 6 (B-6): a separate 500 ms staleness timer per BMS message.

    One timer refreshed by any BMS frame is the defect: with 0x420 silent the
    core kept commanding on a permission a minute old while 0x410 and 0x440
    kept the timer alive, and the 3610 mV backstop -- which reads 0x430 --
    was blind with it (review probe P5). Each message is withheld in turn
    while the other three and the charger stay fresh, so a single shared
    timer cannot trip at all here and every one of these fails against it.
    """
    for stale_id in (0x410, 0x420, 0x430, 0x440):
        b = Bench()
        b.arm(vmax=3.340, chg_max=300.0)
        b.low_power()
        ok(b.state() == "OVERRIDE", "0x%03X: override engaged" % stale_id)
        for _ in range(10):                      # 1 s, twice the threshold
            b.t += 100
            b.charger_status(12)
            b.bms(vmax=3.340, chg_max=300.0, skip=(stale_id,))
            b.tick()
        reason = b.core.trip_reason or ""
        ok("BMS frames stale" in reason,
           "0x%03X going quiet alone trips (reason %r)" % (stale_id, reason))
        # Naming the message is the half that proves the timers are separate
        # rather than one timer that happened to expire.
        ok(("0x%03X" % stale_id) in reason,
           "the trip names 0x%03X, not another message (reason %r)"
           % (stale_id, reason))
        ok(b.core.trip_reason_code() == 10,
           "0x%03X: still trip code 10 on the wire" % stale_id)


def test_the_other_three_bms_messages_hold_the_core_up():
    """The companion to the test above: it must be possible to fail.

    If `skip` did not actually withhold anything, or if any of the four
    messages were absent from the bench's `bms()`, every assertion above
    would pass for the wrong reason. All four fresh must NOT trip.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    for _ in range(10):
        b.t += 100
        b.charger_status(12)
        b.bms(vmax=3.340, chg_max=300.0)
        b.tick()
    ok(b.core.trip_reason is None,
       "all four BMS messages fresh: no staleness trip (%r)"
       % b.core.trip_reason)
    ok(b.state() == "OVERRIDE", "and the override is still running")


def test_a_low_cell_is_the_bms_s_business_not_ours():
    """Spec 6 (B-7a): bcm_cell_undervolt is not a trip.

    The core has no low-cell limit of its own. If a cell is dangerously low
    the interposer must not get in the way of the charger charging it; the
    BMS declares a pack too low to charge through its permission and its
    faults, and those are obeyed. The decoder stays -- test_signals.py and
    check_port.py check it against the DBC -- only the trip is gone.
    """
    b = Bench()
    b.arm(vmax=3.340, chg_max=300.0)
    b.low_power()
    ok(b.state() == "OVERRIDE", "override engaged")
    b.bms_420(chg_max=300.0, undervolt=1)
    ok(b.core.trip_reason is None,
       "cell_undervolt does not trip (%r)" % b.core.trip_reason)
    ok(b.state() == "OVERRIDE", "and the override carries on")
    # The overvolt bit in the same byte still does, so this is not just a
    # dead 0x420 handler.
    b.bms_420(chg_max=300.0, overvolt=1)
    ok("cell_overvolt" in (b.core.trip_reason or ""),
       "cell_overvolt in the same message still trips (%r)"
       % b.core.trip_reason)


# --- spec 2.3: which mode the vehicle port should be in ---------------------
#
# The core decides the mode and never applies it. These cases are therefore
# about the DECISION only; that the port then puts nothing on the segment is
# the tester's L2, which can see a wire.


def test_the_board_boots_in_listen_only():
    """Spec 2.3 (user, 2026-10-13): "At power-up the board sends one round of
    the status frames of 8.2 ... and then puts the port in listen-only."

    The power-up round is the caller's -- a core cannot know that a board has
    just booted -- so the core's half is the mode, and what this pins is that
    it starts in listen-only and that nothing but a charger frame moves it.
    The truck driving with no charger on the segment is the case 2.3 exists
    for, and it is exactly this: ticks and vehicle traffic, forever.
    """
    b = Bench()
    ok(b.core.listen_only, "the core starts in listen-only")
    for _ in range(50):
        b.t += 10
        b.tick()
    ok(b.core.listen_only, "and 500 ms of ticks do not change that")
    for _ in range(50):
        b.t += 10
        b.bms()
        b.evap(1)
        b.tick()
    ok(b.core.listen_only,
       "nor does half a second of vehicle traffic, BMS and VCM both")


def test_the_first_charger_frame_switches_the_mode_before_it_is_forwarded():
    """Spec 2.3: "The port switches first and then forwards that frame."

    What the core owes the caller is that ONE CALL does both: the mode is
    already normal when the call returns, and the frame comes back in the
    same call's EmitList, so a caller that applies the mode and then
    dispatches cannot put that frame out on a port still in listen-only.

    This case does NOT see the order inside the call -- both are read after
    it returns -- and it is not meant to. The ordering proper belongs to
    main.cpp, which applies vehicleListenOnly() before dispatch(), and to
    the tester's L2, which can watch a wire.
    """
    b = Bench()
    ok(b.core.listen_only, "listen-only before the charger speaks")
    out = b.charger_status(12)
    ok(not b.core.listen_only,
       "the first extended 0xC0 frame switches it to normal")
    fwd = [e for e in out if e[0] == M.TO_VEHICLE and e[1] == 0x18FFD4C0]
    ok(len(fwd) == 1,
       "and the same call hands that frame back for the vehicle side, so "
       "the switch precedes the forward (%s)"
       % ([(e[0], "%X" % e[1]) for e in out],))


def test_a_frame_that_is_not_the_charger_does_not_switch_the_mode():
    """Spec 2.3: "an extended frame with source address 0xC0 received on the
    charger port. Bus errors and anything else on that segment do not
    count."

    Both negatives are things the charger segment really carries. 0x18EFC000
    is our own forward of the VCU's command, source address 0x00, which an
    echo or a reflection would present straight back to us; a standard frame
    is not a J1939 PGN at all and nothing on that segment should send one.
    The control at the end is the point of the case: a real charger frame at
    the same moment DOES switch it, so the two above were refused rather
    than merely unnoticed.

    A BUS ERROR CANNOT BE TESTED HERE and that is not a gap in the case: an
    error never reaches a frame path in either core, so there is nothing for
    a core-level test to drive. The tester's L2 has the error-burst case,
    where there is a controller to make errors on.
    """
    b = Bench()
    b.chg(0x18EFC000, bytes(8))
    ok(b.core.listen_only,
       "0x18EFC000 carries source address 00, not C0: not the charger")
    b.chg(0x4C0, bytes(8), ext=False)
    ok(b.core.listen_only,
       "and 0x4C0, a STANDARD frame, is refused on `ext` alone -- its low "
       "byte is 0xC0, so the source-address test cannot be what refuses it")
    b.t += 5000
    b.tick()
    ok(b.core.listen_only,
       "still listen-only 5 s on -- and no revert fired, because there was "
       "no mode to revert from")
    b.charger_status(12)
    ok(not b.core.listen_only,
       "control: a real charger frame at this same point switches it, so "
       "the two above were refused and not missed")


def test_any_extended_0xc0_frame_switches_the_mode_not_only_a_known_one():
    """Spec 2.3 tests the SOURCE ADDRESS: "an extended frame with source
    address 0xC0", not a list of identifiers. So a frame of the Bel's that
    this core never reads is still the charger being there -- which matters,
    because the corpus has Bel identifiers this core has no handler for, and
    a charger whose first frame after a plug-in happens to be one of them
    would otherwise leave the board off the segment until the next one.

    0x18FF50C0 is such an id: nothing in either core reads it.
    """
    b = Bench()
    ok(b.core.listen_only, "listen-only to begin with")
    out = b.chg(0x18FF50C0, bytes(8))
    ok(not b.core.listen_only,
       "an unread extended 0xC0 frame switches the mode")
    ok([e for e in out if e[0] == M.TO_VEHICLE and e[1] == 0x18FF50C0],
       "and it is forwarded like any other frame (spec 2), so the switch "
       "did not swallow it (%s)" % ([(e[0], "%X" % e[1]) for e in out],))


def test_it_reverts_to_listen_only_after_two_seconds_of_silence():
    """Spec 2.3: "Back to listen-only after 2 s with no charger frame."

    1.9 s and 2.1 s are the reviewer's figures (2026-10-13); the equality at
    exactly 2.0 s is the sharper claim and the one that pins >= against >.
    """
    b = Bench()
    b.charger_status(12)
    ok(not b.core.listen_only, "normal mode, from the charger frame")
    b.t += 1900
    b.tick()
    ok(not b.core.listen_only, "1.9 s of silence does not revert it")
    b.t += 100
    b.tick()
    ok(b.core.listen_only,
       "and 2.0 s exactly does: the gate is >= listen_only_ms (%d ms), not "
       "> it" % b.core.cfg.listen_only_ms)

    b = Bench()
    b.charger_status(12)
    b.t += 2100
    b.tick()
    ok(b.core.listen_only, "2.1 s reverts it from a standing start too")

    # And it is the SILENCE that does it, not the passage of time: a charger
    # talking at its own 100 ms cadence holds the port in normal mode for as
    # long as it keeps talking.
    b = Bench()
    b.charger_status(12)
    for _ in range(100):
        b.t += 100
        b.tick()
        b.charger_status(12)
    ok(not b.core.listen_only,
       "10 s of charger frames 100 ms apart keep it in normal mode")
    b.t += 2000
    b.tick()
    ok(b.core.listen_only, "and it reverts 2 s after the last one")


def test_a_session_boundary_does_not_put_the_port_back_in_listen_only():
    """The mode is about whether the charger SEGMENT is alive, not about
    whether a session is running, so no session boundary clears it
    (implementor, 2026-10-13, written beside the flag in machine.py).

    The pilot timer stepping back is the case that separates the two,
    because it is a boundary that happens WHILE the charger is talking --
    6.1's silence boundary cannot test this, since by the time it fires at
    20 s the port has been back in listen-only for 18 s. Everything else
    resets; the mode does not.
    """
    b = Bench()
    b.charger_status(12)
    ok(not b.core.listen_only, "normal mode first")
    b.chg(0x18FFD8C0, pilot(5))
    b.chg(0x18FFD8C0, pilot(0))          # a new plug-in
    ok(any("new session" in e[2] for e in b.core.events),
       "precondition: the step back really was taken as a session boundary "
       "(%s)" % ([e[2][:40] for e in b.core.events],))
    ok(not b.core.listen_only,
       "and the boundary left the port in normal mode, because the charger "
       "is still there")


def test_every_logged_event_name_is_one_the_board_can_return():
    """Every string the model logs must be a string `eventName()` can return.

    THE CHECK TO KEEP (reviewer, 2026-10-13), and the reason is that three
    narrower checks in a row missed things. An AST pass over `self._log`
    calls found six interpolated lines; comparing literals against
    `eventName()` found six more, through `_goto`; and both missed `_wait`
    and `_session_boundary`, whose text is the third argument. Each check
    hard-coded the call shapes its author had in mind, and each clean result
    read as a clean answer.

    So this one does not name the paths. It finds every method whose body
    forwards a parameter into `_log` -- directly or through another such
    method -- and reads the literal at that position in every call to it. A
    new wrapper is covered the day it is written.

    It reads `machine.cpp` as TEXT because it cannot import it. That makes
    the C++ file a required input: if it cannot be found this test FAILS
    rather than skips, since a conformance check that quietly stops checking
    is the defect it exists to prevent.
    """
    import ast

    here = os.path.dirname(os.path.abspath(__file__))
    cpp_path = os.path.join(here, "firmware", "main", "machine.cpp")
    ok(os.path.isfile(cpp_path),
       "machine.cpp is where this test expects it (%s)" % cpp_path)
    if not os.path.isfile(cpp_path):
        return
    cpp = io.open(cpp_path, encoding="utf-8").read()
    seg = cpp[cpp.index("eventName"):]
    seg = seg[:seg.index("\n}")]
    names = set()
    for m in re.finditer(r"return\s+((?:\"(?:[^\"\\]|\\.)*\"\s*)+);", seg):
        names.add("".join(re.findall(r"\"((?:[^\"\\]|\\.)*)\"", m.group(1))))
    names.discard("?")
    ok(len(names) > 15,
       "the eventName() table was parsed, not missed (%d names)" % len(names))

    src = io.open(os.path.join(here, "machine.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    defs = {}
    for cls in ast.walk(tree):
        if isinstance(cls, ast.ClassDef):
            for fn in cls.body:
                if isinstance(fn, ast.FunctionDef):
                    defs[fn.name] = fn

    sinks = {"_log": 1}
    for _ in range(6):
        grew = False
        for name, fn in defs.items():
            if name in sinks:
                continue
            args = [a.arg for a in fn.args.args]
            found = None
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)):
                    continue
                pos = sinks.get(node.func.attr)
                if pos is None or len(node.args) <= pos:
                    continue
                a = node.args[pos]
                if isinstance(a, ast.Name) and a.id in args:
                    found = args.index(a.id) - 1    # drop `self`
                    break
            if found is not None:
                sinks[name] = found
                grew = True
        if not grew:
            break
    ok("_goto" in sinks and "_wait" in sinks and "_session_boundary" in sinks,
       "the wrapper walk found the indirect paths too (%s)"
       % ", ".join(sorted(sinks)))

    bad = []
    seen = 0
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)):
            continue
        pos = sinks.get(node.func.attr)
        if pos is None or len(node.args) <= pos:
            continue
        a = node.args[pos]
        seen += 1
        if isinstance(a, ast.Constant) and isinstance(a.value, str):
            if a.value not in names:
                bad.append((node.lineno, "not a board name", a.value))
        elif isinstance(a, (ast.BinOp, ast.JoinedStr)):
            bad.append((node.lineno, "interpolates a value",
                        ast.dump(a)[:40]))
    ok(seen > 20, "and it found the event texts themselves (%d)" % seen)
    ok(not bad,
       "every logged event name is one the board can return, with no value "
       "in the text: %s" % ("; ".join("line %d %s %r" % r for r in bad[:4])
                            or "all clear"))


def test_event_lines_carry_values_in_fields_not_in_the_text():
    """Reviewer's ruling (ii), 2026-10-13: an event's NAME is fixed text and
    its values live in a/b/c, in the board's order and units.

    The reason is not tidiness. machine.cpp's eventName() returns a static
    string and cannot interpolate, so a value in the model's prose is a value
    the port can never match, and the two cores drift with nothing to catch
    it: the bench found it on `boot-mid-session`, which passed on the sim for
    months and failed on the board at the first run. These assertions are the
    model's half of the guard. The half that compares the model against
    machine.cpp field by field is the reference-vs-port differential, which
    is the tester's.
    """
    b = Bench()
    b.charger_status(12)
    sw = [e for e in b.core.events
          if e[2].startswith("vehicle port mode")]
    ok(len(sw) == 1, "the switch out of listen-only logs one event")
    ok("%" not in sw[0][2] and "->" not in sw[0][2],
       "its text is the board's fixed name, with no value and no direction "
       "word in it (%r)" % sw[0][2])
    ok(sw[0].a == 1, "a=1 is the direction: into normal mode")
    ok(sw[0].b == M.CHG_STATUS,
       "b is the charger frame that did it, not a count or a time")

    b.t += 2100
    b.tick()
    rev = [e for e in b.core.events
           if e[2].startswith("vehicle port mode")]
    ok(len(rev) == 2, "and the revert logs a second one under the same name")
    ok(rev[1].a == 0, "a=0 is the other direction")
    ok(rev[1].b >= 2000,
       "b is the silence in ms (%d), the value the old prose interpolated"
       % rev[1].b)

    b2 = Bench()
    b2.chg(M.CHG_PILOT, pilot(5))
    b2.arm(vmax=3.340, chg_max=300.0, pilot_min=None)
    locked = [e for e in b2.core.events if e[2].startswith("booted into")]
    ok(len(locked) == 1, "the boot lock logs an event")
    ok(locked[0][2].endswith("boundary") and "min old" not in locked[0][2],
       "with the board's wording, which does not name the age (%r)"
       % locked[0][2])
    ok(locked[0].a == 5,
       "the age is in a=, the field the board puts it in (a=%d)"
       % locked[0].a)


def _ev(core, name):
    """The one event with this exact name, or None."""
    hits = [e for e in core.events if e[2] == name]
    return hits[0] if len(hits) == 1 else None


def test_the_state_events_carry_the_boards_units():
    """The second batch of 2026-10-13: a/b/c in the board's units, which are
    centiamps for currents, millivolts for cells and HALF PERCENT for soc.

    Every one of these is a conversion the model used to do in the opposite
    direction, printing amps and whole percent in its prose, so a unit
    regression here reads as a plausible number rather than as an error.
    That is what the assertions are for: they pin the raw field, not a
    rounded one.
    """
    # 0x410 FIRST, deliberately. The arm completes on the contactor frame
    # (0x440), and in Bench.arm's default order that is sent BEFORE 0x410 --
    # so ibat is still 0 when the event fires, and a=0 is correct there on
    # both cores (machine.cpp:502 reads ibat_ the same way). Sending the
    # current first is what makes this a test of the UNIT rather than of the
    # ordering, which is the mistake the first version of this made.
    b = Bench()
    b.bms_410(soc=80.0, ibat=15.0)
    b.arm(skip=(0x410,))
    est = _ev(b.core, "charge established")
    ok(est is not None, "the arm logs the board's name")
    ok(est.a == 1500,
       "ibat is centiamps in a= (1500), not the 15.0 the prose printed "
       "(a=%r)" % (est.a,))

    b.low_power()
    ovr = _ev(b.core, "LOW_POWER overridden")
    ok(ovr is not None, "the override logs the board's name")
    ok(ovr.fields() == (3340, 30000, 160),
       "a=vmax mV, b=chg_max cA, c=soc half-percent -- the board's order at "
       "machine.cpp:620, which is NOT the accept event's (%r)"
       % (ovr.fields(),))

    b2 = Bench()
    b2.arm(evap=0)
    b2.low_power()
    acc = _ev(b2.core, "LOW_POWER accepted: evap flag clear")
    ok(acc is not None, "the evap-clear accept logs the board's name")
    ok(acc.fields() == (160, 3340, 30000),
       "and ITS order is a=soc half-percent, b=vmax, c=chg_max "
       "(machine.cpp:608) -- the two events differ, so a shared helper "
       "would be wrong (%r)" % (acc.fields(),))

    b3 = Bench()
    b3.arm(soc=70.0)                # 140 half-percent, below the 156 gate
    b3.low_power()
    gate = _ev(b3.core, "LOW_POWER accepted: evap flag set but soc below the "
                        "gate")
    ok(gate is not None, "the below-gate accept logs the board's name")
    ok(gate.fields() == (140, 0, 0),
       "a=soc half-percent and nothing else: the gate drops off the line "
       "because the board does not carry it (%r)" % (gate.fields(),))

    b4 = Bench()
    b4.arm()
    b4.bms_420(chg_max=300.0, overvolt=1)
    trip = _ev(b4.core, "TRIP")
    ok(trip is not None, "a trip logs the bare name")
    ok(trip.a == 2 and trip.b == 0,
       "a= is the board's trip code (2 for cell_overvolt) and b= is 0 "
       "where the board passes nothing (%r)" % (trip.fields(),))

    b5 = Bench()
    b5.arm()
    b5.t += b5.core.cfg.bms_stale_ms + 1
    b5.tick()
    stale = _ev(b5.core, "TRIP")
    ok(stale is not None, "the stale-BMS trip logs the same bare name")
    ok(stale.a == 10 and stale.b in M.BMS_IDS,
       "with a=10, the unchanged on-wire code, and the stale id in b= -- "
       "mirroring machine.cpp:1017, the only site that passes b (%r)"
       % (stale.fields(),))

    b6 = Bench()
    b6.chg(M.CHG_PILOT, pilot(5))
    b6.chg(M.CHG_PILOT, pilot(0))
    back = _ev(b6.core, "pilot timer stepped back: new session")
    ok(back is not None, "the pilot step back logs the board's name")
    ok(back.a == 5 and back.b == 0,
       "a= is the minutes it was, b= what it became, the board's order at "
       "machine.cpp:874 (%r)" % (back.fields(),))

    b7 = Bench()
    b7.arm()
    b7.veh(0x18EFC000, P.enc_master(1, P.MODE_STANDBY))
    over = _ev(b7.core, "session over")
    ok(over is not None, "the VCU's session end logs the board's name")
    ok(over.a == P.MODE_STANDBY,
       "with the VCU's mode in a= (%r)" % (over.fields(),))


def test_the_boundary_collapse_does_not_need_the_event_buffer():
    """Spec 6.1's collapse is an edge, and an edge must not live in a buffer
    somebody else empties (reviewer, 2026-10-14, found on the bench).

    THE DEFECT THIS PINS. The collapse used to ask whether the LAST RECORDED
    EVENT was the same boundary. main.cpp's reportEvents() prints the buffer
    and calls clearEvents() every pass, so on the board the buffer is empty
    whenever sessionBoundary() runs: the question answered "no" every time
    and one session end printed 20 times, ~50 ms apart, as the VCU's page-00
    burst arrived. Nothing here could see it, because the REFERENCE never
    cleared its buffer -- the two cores agreed on every whole trace, so the
    differential and the events gate both passed. The asymmetry was the bug's
    hiding place, so the test now drives the reference the way the board is
    driven, through the clear_events() mirror added for exactly this.
    """
    burst = P.enc_master(1, P.MODE_STANDBY)

    # the board's condition: a consumer empties the buffer after every pass
    b = Bench()
    b.arm()
    for _ in range(20):
        b.veh(0x18EFC000, burst)
        b.core.clear_events()
        b.t += 50
    ok(b.core.boundary_logs == 1,
       "a 20-frame STAND_BY burst logs ONE session end even though the event "
       "buffer is emptied between every frame (got %d)"
       % b.core.boundary_logs)

    # and the same burst with nobody consuming, which is the case that always
    # worked -- kept so a fix that only works when the buffer is cleared is
    # as visible as the defect that only failed when it was
    b2 = Bench()
    b2.arm()
    for _ in range(20):
        b2.veh(0x18EFC000, burst)
        b2.t += 50
    ok(b2.core.boundary_logs == 1,
       "...and one when nothing consumes it either (got %d)"
       % b2.core.boundary_logs)
    ok(_ev(b2.core, "session over") is not None,
       "...with exactly one 'session over' left in the buffer to show for it")

    # THE COUNTER IS THE POINT OF THE ACCESSOR: it is what the hosted L2 case
    # can read across clearEvents(), where the buffer shows nothing at all.
    ok(b.core.events == [],
       "premise: the buffer really is empty at the end of the cleared run, "
       "so boundary_logs is the only witness to those 20 frames")

    # the run must be CONTIGUOUS: any other event between two identical
    # boundaries starts a new run and the second one logs. Driven through
    # _log directly, because this is the mechanism and not a scenario -- a
    # scenario would also be asserting which section logs what.
    b3 = Bench()
    b3.arm()
    b3.veh(0x18EFC000, burst)
    first = b3.core.boundary_logs
    b3.t += 50
    b3.core._log(b3.t, "something else entirely")
    b3.veh(0x18EFC000, burst)
    ok(b3.core.boundary_logs == first + 1,
       "an unrelated event between two identical boundaries ends the run, so "
       "the second boundary logs (got %d, was %d)"
       % (b3.core.boundary_logs, first))


def main():
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        before = len(FAILS)
        try:
            t()
        except Exception as e:
            FAILS.append("%s raised %r" % (t.__name__, e))
        if len(FAILS) == before:
            print("  ok  %s" % t.__name__)
        else:
            print("FAIL  %s" % t.__name__)
    if FAILS:
        print("\n%d failure(s):" % len(FAILS))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("\ntest_machine: %d tests OK" % len(tests))
    return 0


if __name__ == "__main__":
    sys.exit(main())
