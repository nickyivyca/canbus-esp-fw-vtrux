"""The can-fail of the fidelity checks: the model mutants (the
charge-interposer reviewer's design acceptance, 2026-12-08, design point 5).

Moved from the charge-interposer's sim_fidelity_mutations.py (charge-interposer/
main 2571fc55, 2026-12-28).

Each mutant changes one behaviour, in this process: a figure of the VCM, the
BMS, the charger or the loads, or one of their functions. It then runs its
behaviour's check scenario (check.scenario, every model on) and judge, against
the pinned reference.

A mutant is CAUGHT when its judge FAILs a band that the unmutated control
run passes (RULES new_band_only). A mutant that leaves every band as the
control's SURVIVES, and so does one whose run is VOID (no event measured:
RULES void_survives) or raises. Each behaviour's control must PASS.

    python3.13 -B mutations.py              # every behaviour
    python3.13 -B mutations.py B1 B2a       # only these

Exit 0: every control PASS and every mutant caught; 1: a control did not
pass or a mutant survived; 2: refused (usage, or the reference does not
match its pin).

The runs go side by side (parallel.py). The B3 scenario is the long one, about
900 s of virtual time.
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models.bms import bms as BMS                    # noqa: E402
from vtrux_models.charger import charger as CH             # noqa: E402
from vtrux_models.fidelity import check as CK              # noqa: E402
from vtrux_models.fidelity.parallel import JOBS, pmap      # noqa: E402
from vtrux_models.loads import loads as LD                 # noqa: E402
from vtrux_models.pack import pack as PK                   # noqa: E402
from vtrux_models.vcm import charge_control as CC          # noqa: E402
from vtrux_models.vcm import vcm as VM                     # noqa: E402

# switched off by a mutant in test_fidelity.py, which must then fail
RULES = {"new_band_only": True,   # caught only on a band the control passes
         "void_survives": True}   # a VOID run is not a catch


def setattrs(obj, **values):
    """Set attributes -> the function that puts them back."""
    old = {k: getattr(obj, k) for k in values}
    for k, v in values.items():
        setattr(obj, k, v)
    return lambda: [setattr(obj, k, v) for k, v in old.items()]


def both(*undos):
    """One undo for changes made together."""
    return lambda: [undo() for undo in undos]


def wrap(cls, name, make):
    """Replace cls.name with make(original) -> the function that puts it
    back."""
    orig = getattr(cls, name)
    setattr(cls, name, make(orig))
    return lambda: setattr(cls, name, orig)


def _closed_at_once(_orig):
    """The BMS until 2026-12-29: the contactors closed from its first frame."""
    def f(self, _t):
        if self.hvil and not self.epo and self.mainc_stat != BMS.MAINC_SHUTDOWN:
            self.mainc_stat = 11
    return f


def _close_once_only(orig):
    return lambda self, t: None if self.booted else orig(self, t)


def _bits_410(mask, value, when=lambda self: True):
    """0x410's first byte with these bits at that value, while when(self)."""
    def make(orig):
        def f(self):
            out = orig(self)
            if when(self):
                d = out[0x410]
                out[0x410] = bytes((d[0] & ~mask | value,)) + d[1:]
            return out
        return f
    return make


_chgc_on = _bits_410(0xC0, 0x40)
_chgc_after_epo = _bits_410(0xC0, 0x40, lambda self: self.epo)


def _values_0_5(orig):
    def f(self):
        v = orig(self)
        return 5.0 if v == 2.9 and self._hold["phase"] == "dither" else v
    return f


def _charger_after_30_s(orig):
    def f(self, t):
        orig(self, t)
        if (self.above_ceiling_start and self.mode == CC.P.MODE_LOW_POWER
                and self.flow == 1 and t - self.complete_t >= 30.0):
            self.recommand_charger(t)
    return f


def _bus_report_0_1_high(orig):
    def f(self, ac_i):
        real, self.current = self.current, self.current + 0.1
        try:
            return orig(self, ac_i)
        finally:
            self.current = real
    return f


def _bus_half(orig):
    def f(self, t):
        soc, chg_max, vmax, ready = orig(self, t)
        return soc, chg_max / 2.0, vmax, ready
    return f


def _always_slow(orig):
    def f(self, t, pilot_s=None):
        orig(self, t)
    return f


def _no_0300(orig):
    def f(self, payload):
        orig(self, payload)
        self.pending.pop()
    return f


def _no_restart(orig):
    def f(self, payload):
        orig(self, payload)
        self._after_burst = False
    return f


def _old_stop(orig):
    def f(self, *a):
        orig(self, *a)
        self.pending = [CC.P.enc_master(0, self.mode)] * 20
        self.ended = False
    return f


def _never_ends(orig):
    def f(self, soc_pct):
        if not self.pending:
            self.ended = False
        return orig(self, soc_pct)
    return f


def _hvil(change):
    """Some sources' delay changed, the others kept."""
    return setattrs(CC, HVIL_AFTER_DROP_BY_SOURCE={
        **CC.HVIL_AFTER_DROP_BY_SOURCE, **change})


def _epo_after_standby(orig):
    """The BMS as it was until 2026-12-28: EPO 0.48 s after the STAND_BY that
    comes 0.65 s after the flow drop, whatever the HVIL line did."""
    def f(self, t):
        was = self.hvil
        orig(self, t)
        if was and not self.hvil and self.epo_due is not None:
            self.epo_due += 0.85
            self.mainc_due += 0.85
    return f


def _done_by_low_power(orig):
    """The BMS as it was until 2026-12-28: the VCM's Low Power sets the flag."""
    def f(self, port, frame):
        if (self.on and frame.arb_id == CC.P.CMD_ID
                and CC.P.page_key(frame.data) == CC.P.PAGE_MASTER
                and CC.P.dec_master(frame.data)[1] == CC.P.MODE_LOW_POWER):
            self.chg_done = 1
    return f


def _done_follows_current(orig):
    def f(self, t):
        orig(self, t)
        if self.chg_done and self.inputs.current_a >= BMS.CHG_DONE_A:
            self.chg_done = 0
    return f


def _done_over_a_boot(orig):
    def f(self, t):
        was = self.chg_done
        orig(self, t)
        self.chg_done = was
    return f


def _done_not_sent(orig):
    def f(self):
        real, self.chg_done = self.chg_done, 0
        try:
            return orig(self)
        finally:
            self.chg_done = real
    return f


def _react(change):
    """Some sources' reaction changed, the others kept."""
    return setattrs(CC, REACT_BY_SOURCE={**CC.REACT_BY_SOURCE, **change})


def _dips_as_faults(orig):
    def f(self, t, state, src=None, conn=None):
        orig(self, t, state, 3 if src in (0, 1) else src, conn)
    return f


def _by_coarse_soc(orig):
    """The VCM as it was until 2026-12-28: it goes by bcm_soc."""
    def f(self, frame):
        was = self.bms_soc
        orig(self, frame)
        if frame.arb_id == 0x411:
            self.bms_soc = was
        elif frame.arb_id == 0x410:
            self.bms_soc = CC.P.decode(CC.P.EPRI, 0x410, frame.data)["bcm_soc"]
    return f


def _flag_blinks(orig):
    def f(self):
        d = bytearray(orig(self))
        if 30.0 <= self.clock.now() < 31.0:
            d[4] ^= 0x80
        return bytes(d)
    return f


def _no_start_dip(orig):
    def f(self, dt, t=0.0):
        self.startup_dip_done = True
        orig(self, dt, t)
    return f


def _start_dip(after_s, length_s):
    """The start's dip at another time, or of another length."""
    def make(orig):
        def f(self, dt, t=0.0):
            was, self.startup_dip_done = self.startup_dip_done, True
            orig(self, dt, t)
            self.startup_dip_done = was
            if (self.first_charging_t is not None and not was
                    and t - self.first_charging_t >= after_s):
                self.startup_dip_done = True
                self.dip_source, self.dip_from = 0, t
                self.dip_until = t + length_s
        return f
    return make


def _change_source_0(orig):
    def f(self, dt, t=0.0):
        orig(self, dt, t)
        if self.dip_source == 1:
            self.dip_source = 0
    return f


def _timer_only_at_a_pull(orig):
    """The charger as it was until 2026-12-28."""
    def f(self, data, t=0.0):
        orig(self, data, t)
        if self.unplugged_t is None:
            self.pilot_reset_at = None
    return f


def _timer_at_the_pull(orig):
    def f(self, t, pilot_s=None):
        orig(self, t, pilot_s)
        self.pilot_online_s, self.pilot_start_min = 0.0, 0
    return f


def _evse_stays(orig):
    def f(self, t, pilot_s=None):
        orig(self, t, pilot_s)
        self.evse_connected = 1
    return f


def _short_minutes(orig):
    def f(self, dt, t=0.0):
        was = self.pilot_online_s
        orig(self, dt, t)
        self.pilot_online_s += 0.1 * max(0.0, self.pilot_online_s - was)
    return f


def _knee_stretched(factor):
    """The knee above 1.00 with that many times the charge."""
    return setattrs(PK, _OCV_X=[1.0 + (x - 1.0) * factor if x > 1.0 else x
                                for x in PK._OCV_X])


_DELIVERED, _REPORT, _RULE = CH.delivered_a, CH.mode3_report_a, BMS.bms_chg_max_soc

# (behaviour, name, apply -> undo). The design's list (point 5): B1 no
# transient / hold 60 s / no return to CHARGER / delay 5 s; B2 no stale SoC
# / stale SoC held 60 s / no reset / reset at +3 s; B3 flat 2.4 A / dither
# period 20 s / values 0 and 5 A / no ramp. One more: B2a no fill values.
# B4's mutants went with its check (the user's Q3 ruling, 2026-12-08).
MUTANTS = [
    ("B1", "no transient",
     lambda: wrap(CC.ChargeControl, "_transient_step", lambda o: lambda self, t: None)),
    ("B1", "hold 60 s", lambda: setattrs(CC, TRANSIENT_HOLD_S=60.0)),
    ("B1", "no return to CHARGER", lambda: setattrs(CC, TRANSIENT_HOLD_S=1e9)),
    ("B1", "delay 5 s", lambda: setattrs(CC, TRANSIENT_DELAY_S=5.0)),
    ("B2a", "no stale SoC", lambda: setattrs(BMS, WAKE_SOC_S=0.0)),
    ("B2a", "stale SoC held 60 s", lambda: setattrs(BMS, WAKE_SOC_S=60.0)),
    ("B2a", "no fill values",
     lambda: setattrs(BMS, WAKE_FILL_CHG_MAX_S=0.0, WAKE_FILL_VMAX_S=0.0)),
    ("B2b", "no reset", lambda: setattrs(CH, WAKE_BACK_S=1e9)),
    ("B2b", "reset at +3 s", lambda: setattrs(BMS, BOOT_S=2.25)),
    ("B2b", "Ready 1 s after the boot", lambda: setattrs(BMS, BOOT_READY_S=1.0)),
    ("B2b", "a reset at every pull", lambda: wrap(CH.Charger, "unplug",
                                                  _always_slow)),
    ("B3", "flat 2.4 A",
     lambda: wrap(CC.ChargeControl, "_hold_setpoint", lambda o: lambda self: 2.4)),
    ("B3", "dither period 20 s",
     lambda: wrap(CC.ChargeControl, "_draw_pages", lambda o: lambda self, val: 33)),
    ("B3", "values 0 and 5 A", lambda: wrap(CC.ChargeControl, "_hold_setpoint", _values_0_5)),
    ("B3", "no ramp", lambda: setattrs(CC, HOLD_RAMP_A=(0.0, 0.0))),
    # AC: the VCM as it was until 2026-12-28 (Low Power 1.2 s in, then B3's
    # hold at 19.4 A), and each figure alone
    ("AC", "the 80 % cutoff and hold",
     lambda: wrap(CC.ChargeControl, "_above_ceiling", lambda o: lambda self, soc: False)),
    ("AC", "Low Power 1.2 s in", lambda: setattrs(CC, ABOVE_CEILING_LP_DELAY_S=1.18)),
    ("AC", "setpoint 19.4 A", lambda: setattrs(CC, ABOVE_CEILING_SETPOINT_A=19.4)),
    ("AC", "setpoint 0.05 A, one count",
     lambda: setattrs(CC, ABOVE_CEILING_SETPOINT_A=0.05)),
    ("AC", "back to CHARGER after 30 s",
     lambda: wrap(CC.ChargeControl, "_transient_step", _charger_after_30_s)),
    # FH: the wrong simulations of the charge-interposer's P3a tests
    # (test_scorer_wiring.py, 2026-10-10), and two more
    ("FH", "before P3a: delivers its report, 2.4 A draw",
     lambda: both(setattrs(CH, delivered_a=lambda r: r),
                  setattrs(LD, hv_draw_a=lambda p12, v: 2.4))),
    ("FH", "the charger reports what it delivers",
     lambda: setattrs(CH, mode3_report_a=lambda *a: _DELIVERED(_REPORT(*a)))),
    ("FH", "HV draw 0.2 A too high", lambda: setattrs(LD, HV_FIXED_A=0.759)),
    ("FH", "delivers 0.3 A at a 0 A setpoint",
     lambda: setattrs(CH, delivered_a=lambda r: max(_DELIVERED(r), 0.3))),
    ("FH", "no HV draw", lambda: setattrs(LD, hv_draw_a=lambda p12, v: 0.0)),
    ("FH", "the 12 V load draws nothing", lambda: setattrs(LD, P12_GAIN=0.0)),
    ("FH", "0.1 A more on the bus",
     lambda: wrap(CH.Charger, "_fast_rest", _bus_report_0_1_high)),
    # CP: the wrong rules of the charge-interposer's sims_test.py
    # (2026-10-10), and two more
    ("CP", "by the highest cell",
     lambda: wrap(BMS.BMS, "chg_max", lambda o: property(
         lambda self: BMS.bms_chg_max(self.inputs.vmax)))),
    ("CP", "6 x (100 - SoC) throughout",
     lambda: setattrs(BMS, CHGMAX_RAMP_A_PER_PCT=6.0)),
    ("CP", "0 A from 99.5 %",
     lambda: setattrs(BMS, bms_chg_max_soc=lambda s: 0.0 if s >= 99.5
                      else _RULE(s))),
    ("CP", "a tail of 8 x (100 - SoC)",
     lambda: setattrs(BMS, CHGMAX_TAIL_A_PER_PCT=8.0)),
    ("CP", "the step at 98.5 %", lambda: setattrs(BMS, CHGMAX_STEP_SOC=98.5)),
    ("CP", "half of it on the bus",
     lambda: wrap(BMS.BMS, "wire_values", _bus_half)),
    # HV: the models as they were until 2026-12-28, and each figure alone
    ("HV", "every ending as a handle pull",
     lambda: setattrs(CC, HVIL_AFTER_DROP_BY_SOURCE={})),
    ("HV", "a handle pull as a charger's stop", lambda: _hvil({11: 0.88})),
    ("HV", "source 3 after 0.5 s", lambda: _hvil({3: 0.5})),
    ("HV", "source 4 as a handle pull", lambda: _hvil({4: 0.03})),
    ("HV", "HVIL never opens", lambda: _hvil({3: 1e9})),
    ("HV", "EPO after the STAND_BY", lambda: wrap(BMS.BMS, "update",
                                                 _epo_after_standby)),
    ("HV", "EPO with HVIL", lambda: setattrs(BMS, EPO_AFTER_HVIL_S=0.0)),
    ("HV", "EPO 0.5 s after HVIL", lambda: setattrs(BMS, EPO_AFTER_HVIL_S=0.5)),
    ("HV", "the contactors 0.3 s after EPO",
     lambda: setattrs(BMS, MAINC_AFTER_EPO_S=0.3)),
    ("HV", "the contactors before EPO",
     lambda: setattrs(BMS, MAINC_AFTER_EPO_S=-0.2)),
    ("HV", "the VCM does not follow the battery's EPO",
     lambda: wrap(CC.ChargeControl, "on_epo", lambda o: lambda self, t: None)),
    ("HV", "the VCM follows it 0.5 s later", lambda: setattrs(CC, REACT_EPO_S=0.5)),
    ("HV", "the contactors 0.6 s after the battery's EPO",
     lambda: setattrs(BMS, MAINC_AFTER_OWN_EPO_S=0.6)),
    # WK: the BMS as it was until 2026-12-28, which sent through, and each
    # figure alone
    ("WK", "the line never falls", lambda: wrap(
        CH.Charger, "evse_wake", lambda o: property(lambda self: 1))),
    ("WK", "a pull: it falls 0.5 s after the drop",
     lambda: setattrs(CH, WAKE_FALL_PULL_S=0.5)),
    # either the charger or the VCM's sleep lowers it: each alone is an ending
    # that the truck shows too, so these take both away
    ("WK", "a pull: it does not fall again", lambda: both(
        setattrs(CH, WAKE_LAST_S=1e9), setattrs(CC, SLEEP_S=1e9))),
    ("WK", "a pull: back 0.4 s later", lambda: setattrs(CH, WAKE_BACK_S=1.15)),
    ("WK", "every pull is a slow one", lambda: wrap(CH.Charger, "unplug",
                                                    _always_slow)),
    ("WK", "it comes back though the pilot is gone", lambda: wrap(
        CH.Charger, "pilot", lambda o: property(lambda self: int(
            self.clock.now() < (self.pilot_lost_t or 1e9) - 2.0)))),
    ("WK", "the page shows a pilot after a pull", lambda: wrap(
        CH.Charger, "pilot", lambda o: property(lambda self: 1))),
    ("WK", "plug in: the charger's falls as at a pull",
     lambda: setattrs(CH, WAKE_SLEEP_S=0.14)),
    ("WK", "plug in: both fall 1 s later", lambda: both(
        setattrs(CH, WAKE_SLEEP_S=5.05), setattrs(CC, SLEEP_S=3.3))),
    ("WK", "the VCM holds the BMS's wake 1 s longer",
     lambda: setattrs(CC, BMS_WAKE_OFF_S=1.49)),
    ("WK", "the VCM does not pass the charger's on", lambda: wrap(
        CC.ChargeControl, "drive_bms_wake", lambda o: lambda self, t, line: o(self, t, 1))),
    ("WK", "the plug out later: it does not matter",
     lambda: setattrs(CH, WAKE_UNPLUG_S=1e9)),
    ("WK", "the BMS sends on without the line",
     lambda: setattrs(BMS, HOLD_UP_S=1e9)),
    ("WK", "the BMS stops with the line", lambda: setattrs(BMS, HOLD_UP_S=0.0)),
    ("WK", "the BMS boots at once", lambda: setattrs(BMS, BOOT_S=0.0)),
    # PG: the VCM as it was until 2026-12-28, and each part alone
    ("PG", "bursts of 20 frames", lambda: setattrs(CC, BURST_FRAMES=20)),
    ("PG", "bursts of 65 frames", lambda: setattrs(CC, BURST_FRAMES=65)),
    ("PG", "no page 03.00 after a burst",
     lambda: wrap(CC.ChargeControl, "_burst", _no_0300)),
    ("PG", "the rotation goes on where it stopped",
     lambda: wrap(CC.ChargeControl, "_burst", _no_restart)),
    ("PG", "the old stop: page 00 x20, then the rotation",
     lambda: both(wrap(CC.ChargeControl, "_drop_flow", _old_stop),
                  wrap(CC.ChargeControl, "_standby", _old_stop))),
    ("PG", "the rotation goes on after the last page",
     lambda: wrap(CC.ChargeControl, "next_frame", _never_ends)),
    ("PG", "03.01 without its 3", lambda: setattrs(CC, END_PLUG_IN=((1, 20),))),
    ("PG", "03.01 x10", lambda: setattrs(CC, END_PULL=((1, 10),))),
    ("PG", "one STAND_BY out of the hold",
     lambda: setattrs(CC, STANDBY_FRAMES={1: 1, 3: 1})),
    ("PG", "the plug always in",
     lambda: wrap(CC.ChargeControl, "_plug", lambda o: lambda self: 1)),
    ("PG", "no Low Power again before a pull",
     lambda: setattrs(CC, HOLD_RESEND_S=-1.0)),
    ("PG", "STAND_BY 0.65 s after a drop in the hold",
     lambda: setattrs(CC, STANDBY_GAP_HOLD=0.65)),
    # CD: the BMS as it was until 2026-12-28, and each part of the rule alone
    ("CD", "the VCM's Low Power sets it",
     lambda: wrap(BMS.BMS, "on_frame", _done_by_low_power)),
    ("CD", "it never rises",
     lambda: wrap(BMS.BMS, "_charge_done", lambda o: lambda self, t: None)),
    ("CD", "below 0.8 A", lambda: setattrs(BMS, CHG_DONE_A=0.8)),
    ("CD", "below 3 A", lambda: setattrs(BMS, CHG_DONE_A=2.99)),
    ("CD", "after 50 s", lambda: setattrs(BMS, CHG_DONE_S=50.0)),
    ("CD", "after 90 s", lambda: setattrs(BMS, CHG_DONE_S=90.0)),
    ("CD", "no mean", lambda: setattrs(BMS, CHG_DONE_MEAN_S=0.1)),
    ("CD", "it goes when the current is back",
     lambda: wrap(BMS.BMS, "_charge_done", _done_follows_current)),
    ("CD", "a loss of power does not clear it",
     lambda: wrap(BMS.BMS, "_power", _done_over_a_boot)),
    ("CD", "with the contactors open",
     lambda: wrap(BMS.BMS, "closed_for_charge",
                  lambda o: property(lambda self: True))),
    ("CD", "not on the bus", lambda: wrap(BMS.BMS, "frames", _done_not_sent)),
    # ER: the VCM's reaction
    ("ER", "a pull: 2 s", lambda: _react({11: 2.0})),
    ("ER", "a pull: 0.3 s", lambda: _react({11: 0.3})),
    ("ER", "no reaction to a pull", lambda: _react({11: 1e9})),
    ("ER", "source 3: 2.9 s", lambda: _react({3: 2.9})),
    ("ER", "source 3 at once", lambda: _react({3: 0.0})),
    ("ER", "the dips end the charge",
     lambda: wrap(CC.ChargeControl, "on_charger", _dips_as_faults)),
    # EC: the VCM as it was until 2026-12-28, and each part alone
    ("EC", "by bcm_soc", lambda: wrap(CC.ChargeControl, "hear", _by_coarse_soc)),
    ("EC", "the ceiling at 80.5 %",
     lambda: wrap(CC.ChargeControl, "update", lambda o: lambda self, t, dt, soc, *a: o(
         self, t, dt, soc - 0.5, *a))),
    ("EC", "no ceiling", lambda: setattrs(CC, CEILING_SOC_PCT=200)),
    ("EC", "the ceiling without the flag",
     lambda: wrap(CC.ChargeControl, "begin", lambda o: lambda self, clock, evap: o(
         self, clock, True))),
    ("EC", "0x649 every 50 ms", lambda: setattrs(VM, EVAP_PERIOD_S=0.050)),
    ("EC", "the flag never up",
     lambda: wrap(VM.VCM, "evap_frame", lambda o: lambda self: bytes(8))),
    ("EC", "the flag changes for 1 s", lambda: wrap(VM.VCM, "evap_frame", _flag_blinks)),
    # DP: the charger's dips
    ("DP", "no dip at a start", lambda: wrap(CH.Charger, "update", _no_start_dip)),
    ("DP", "a start's dip after 2 s",
     lambda: wrap(CH.Charger, "update", _start_dip(0.9, 1.2))),
    ("DP", "a start's dip of 2.4 s",
     lambda: wrap(CH.Charger, "update", _start_dip(0.4, 2.4))),
    ("DP", "no dip at a change", lambda: setattrs(CH, CHANGE_DIP_S=0.0)),
    ("DP", "a change's dip of 2 s", lambda: setattrs(CH, CHANGE_DIP_S=2.0)),
    ("DP", "a change's dip after 1 s", lambda: setattrs(CH, CHANGE_AFTER_S=0.9)),
    ("DP", "a change's dip with source 0",
     lambda: wrap(CH.Charger, "update", _change_source_0)),
    # CE: the charger as it was until 2026-12-28, and each part alone
    ("CE", "a pull: state 10 after 0.1 s", lambda: setattrs(CH, PULL_OFF_S=0.1)),
    ("CE", "a pull: state 10 after 2 s", lambda: setattrs(CH, PULL_OFF_S=2.0)),
    ("CE", "source 14 with the STAND_BY",
     lambda: setattrs(CH, SOURCE_14_AFTER_STANDBY_S=0.0)),
    ("CE", "source 14 after 1.5 s",
     lambda: setattrs(CH, SOURCE_14_AFTER_STANDBY_S=1.5)),
    ("CE", "a fault: the flow bit follows the command",
     lambda: wrap(CH.Charger, "flow_enabled",
                  lambda o: property(lambda self: int(self.flow)))),
    ("CE", "a pull: evseConnected stays", lambda: wrap(CH.Charger, "unplug",
                                                       _evse_stays)),
    ("CE", "the timer goes to 0 only at a pull",
     lambda: wrap(CH.Charger, "on_command", _timer_only_at_a_pull)),
    ("CE", "the timer goes to 0 with the plug",
     lambda: wrap(CH.Charger, "unplug", _timer_at_the_pull)),
    ("CE", "the timer goes to 0 after 2 s",
     lambda: setattrs(CH, PILOT_ZERO_AFTER_STANDBY_S=2.0)),
    ("CE", "a minute of 54 s", lambda: wrap(CH.Charger, "update", _short_minutes)),
    # BP: the BMS as it was until 2026-12-29, and a wrong period of each kind
    ("BP", "every 100 ms", lambda: setattrs(BMS, FRAME_PERIOD_S=0.100, EVERY={})),
    ("BP", "every 50.000 ms", lambda: setattrs(BMS, FRAME_PERIOD_S=0.050)),
    ("BP", "every 50.100 ms", lambda: setattrs(BMS, FRAME_PERIOD_S=0.0501)),
    ("BP", "every 48 ms", lambda: setattrs(BMS, FRAME_PERIOD_S=0.048)),
    ("BP", "0x420 every 50 ms", lambda: setattrs(BMS, EVERY={})),
    ("BP", "0x411 every 100 ms",
     lambda: setattrs(BMS, EVERY={0x411: 2, 0x420: 2})),
    ("BP", "the VCM's frames in step with it",
     lambda: setattrs(CC, ROTATION_PERIOD=0.050055)),
    ("BP", "no 0x440", lambda: wrap(BMS.BMS, "frames", lambda o: lambda self: {
        k: x for k, x in o(self).items() if k != 0x440})),
    # BC: the BMS as it was until 2026-12-29, and a wrong closing of each kind
    ("BC", "closed from the wake, two frames with the fill value",
     lambda: both(wrap(BMS.BMS, "_close", _closed_at_once),
                  setattrs(BMS, WAKE_FILL_VMAX_S=0.064))),
    ("BC", "closed by the HVIL line alone", lambda: setattrs(BMS, CLOSE_AFTER_READY_S=-9.0)),
    ("BC", "as at a key-on, 1.17 s after the wake",
     lambda: setattrs(BMS, CLOSE_AFTER_READY_S=-0.06)),
    ("BC", "0.3 s late", lambda: setattrs(BMS, CLOSE_AFTER_READY_S=5.17)),
    ("BC", "0.2 s early", lambda: setattrs(BMS, CLOSE_AFTER_READY_S=4.67)),
    ("BC", "0x410's bcm_mainc_stat at 3, as until 2026-12-29",
     lambda: wrap(BMS.BMS, "frames", _bits_410(0x30, 0x30))),
    ("BC", "bcm_chgc_stat at 1 after EPO",
     lambda: wrap(BMS.BMS, "frames", _chgc_after_epo)),
    ("BC", "state 11", lambda: setattrs(BMS, CLOSE_STEPS=BMS.CLOSE_STEPS[:-1] + (
        (0.80, 11),))),
    ("BC", "no steps", lambda: setattrs(BMS, CLOSE_STEPS=((0.0, 12),))),
    ("BC", "a precharge of 0.2 s", lambda: setattrs(BMS, CLOSE_STEPS=(
        (0.0, 2), (0.15, 5), (0.25, 7), (0.45, 8), (0.60, 9), (0.80, 12)))),
    ("BC", "closing as it should, two frames with the fill value",
     lambda: setattrs(BMS, WAKE_FILL_VMAX_S=0.064)),
    ("BC", "bcm_chgc_stat at 1 from the wake", lambda: wrap(BMS.BMS, "frames", _chgc_on)),
    ("BC", "no closing after a boot", lambda: wrap(BMS.BMS, "_close", _close_once_only)),
    ("BC", "a session 2 s after the replug, as until 2026-12-29",
     lambda: setattrs(CC, RESTART_AFTER_WAKE_S=1.2)),
    ("BC", "a session 5.9 s after the wake", lambda: setattrs(CC, RESTART_AFTER_WAKE_S=5.9)),
    ("BC", "a session 11 s after the wake", lambda: setattrs(CC, RESTART_AFTER_WAKE_S=11.0)),
    ("BC", "no session after the replug", lambda: setattrs(CC, RESTART_AFTER_WAKE_S=1e9)),
    # PK: the pack
    ("PK", "the knee needs 1.3 times the charge", lambda: _knee_stretched(1.3)),
    ("PK", "the knee needs 0.7 times the charge", lambda: _knee_stretched(0.7)),
    ("PK", "a pack of 80 Ah",
     lambda: wrap(PK.Pack, "__init__", lambda o: lambda self, *a, **k: o(
         self, *a, **dict(k, q100_ah=80.0)))),
    ("PK", "every cell bleeds",
     lambda: wrap(PK.Pack, "__init__", lambda o: lambda self, *a, **k: o(
         self, *a, **dict(k, balance_model="absolute")))),
]
BEHAVIOURS = ("B1", "B2a", "B2b", "B3", "AC", "FH", "CP", "HV", "WK", "PG",
              "CD", "ER", "EC", "DP", "CE", "BP", "BC", "PK")


def judge(beh, ref):
    """Run beh's check scenario (every model on) and judge it -> Verdicts."""
    rows, _what = CK.scenario(beh)
    return CK.JUDGES[beh](rows, ref)


def caught(control, v):
    """-> (caught, why) for a mutant's Verdicts v against the control's."""
    if v.void:
        if RULES["void_survives"]:
            return False, "VOID: %s" % v.void[0]
        return True, "VOID: %s" % v.void[0]
    new = [r for r in v.fail_rules
           if not RULES["new_band_only"] or r not in control.fail_rules]
    if new:
        return True, "FAIL %s" % ", ".join(sorted(set(new)))
    if v.fail:
        return False, "only the control's FAIL(s): %s" % ", ".join(v.fail_rules)
    return False, "every band ok"


def run(behs, ref, mutants=None, out=print, jobs=1):
    """-> (controls not passing, mutants surviving), as lists of names. Each
    control and each mutant is a run of its own, `jobs` at once."""
    todo = [(beh, None, None) for beh in behs]
    todo += [m for beh in behs for m in (mutants or MUTANTS) if m[0] == beh]

    def one(i):
        beh, _name, apply = todo[i]
        undo = apply() if apply else lambda: None
        try:
            return judge(beh, ref), None
        except Exception as e:
            return None, "raised %s: %s" % (type(e).__name__, e)
        finally:
            undo()
    got = pmap(one, len(todo), jobs)
    bad_ctrl, survived, controls = [], [], {}
    for (beh, name, _apply), (v, err) in zip(todo, got):
        if name is None:
            if v is None:
                raise RuntimeError("%s control %s" % (beh, err))
            controls[beh] = v
            ok = not v.fail and not v.void
            out("%-8s %-4s control: %s" % ("ok" if ok else "FAIL", beh,
                                          "PASS" if ok else (v.fail + v.void)[0]))
            if not ok:
                bad_ctrl.append(beh)
            continue
        hit, why = (False, err) if v is None else caught(controls[beh], v)
        out("%-8s %-4s %-44s %s" % ("caught" if hit else "SURVIVED", beh,
                                     name, why[:160]))
        if not hit:
            survived.append("%s %s" % (beh, name))
    return bad_ctrl, survived


def main(argv):
    behs = tuple(argv) or BEHAVIOURS
    if set(behs) - set(BEHAVIOURS):
        print("usage: mutations.py [%s ...]" % " ".join(BEHAVIOURS))
        return 2
    ref, probs = CK.load_ref()
    if probs:
        print("REFUSED -- %s" % "; ".join(probs))
        return 2
    try:
        bad_ctrl, survived = run(behs, ref, jobs=JOBS)
    except Exception:
        traceback.print_exc()
        return 1
    n = sum(1 for b, _n, _a in MUTANTS if b in behs)
    print("\nRESULT: %d of %d mutant(s) caught; control(s) %s"
          % (n - len(survived), n,
             "all PASS" if not bad_ctrl else "NOT PASSING: " + ", ".join(bad_ctrl)))
    return 0 if not bad_ctrl and not survived else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
