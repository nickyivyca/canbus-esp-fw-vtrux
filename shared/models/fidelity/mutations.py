"""The can-fail of the fidelity checks: the model mutants (the
charge-interposer reviewer's design acceptance, 2026-12-08, design point 5).

Moved from the charge-interposer's sim_fidelity_mutations.py (charge-interposer/
main 2571fc55, 2026-12-28).

Each mutant changes one behaviour, in this process: a figure of the VCU, the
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
from vtrux_models.vcu import vcu as VCU                    # noqa: E402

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


def _values_0_5(orig):
    def f(self):
        v = orig(self)
        return 5.0 if v == 2.9 and self._hold["phase"] == "dither" else v
    return f


def _charger_after_30_s(orig):
    def f(self, t):
        orig(self, t)
        if (self.above_ceiling_start and self.mode == VCU.P.MODE_LOW_POWER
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
        self.pending = [VCU.P.enc_master(0, self.mode)] * 20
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
    return setattrs(BMS, HVIL_AFTER_DROP_BY_SOURCE={
        **BMS.HVIL_AFTER_DROP_BY_SOURCE, **change})


_DELIVERED, _REPORT, _RULE = CH.delivered_a, CH.mode3_report_a, BMS.bms_chg_max_soc

# (behaviour, name, apply -> undo). The design's list (point 5): B1 no
# transient / hold 60 s / no return to CHARGER / delay 5 s; B2 no stale SoC
# / stale SoC held 60 s / no reset / reset at +3 s; B3 flat 2.4 A / dither
# period 20 s / values 0 and 5 A / no ramp. One more: B2a no fill values.
# B4's mutants went with its check (the user's Q3 ruling, 2026-12-08).
MUTANTS = [
    ("B1", "no transient",
     lambda: wrap(VCU.VCU, "_transient_step", lambda o: lambda self, t: None)),
    ("B1", "hold 60 s", lambda: setattrs(VCU, TRANSIENT_HOLD_S=60.0)),
    ("B1", "no return to CHARGER", lambda: setattrs(VCU, TRANSIENT_HOLD_S=1e9)),
    ("B1", "delay 5 s", lambda: setattrs(VCU, TRANSIENT_DELAY_S=5.0)),
    ("B2a", "no stale SoC", lambda: setattrs(BMS, WAKE_SOC_S=0.0)),
    ("B2a", "stale SoC held 60 s", lambda: setattrs(BMS, WAKE_SOC_S=60.0)),
    ("B2a", "no fill values",
     lambda: setattrs(BMS, WAKE_FILL_CHG_MAX_S=0.0, WAKE_FILL_VMAX_S=0.0)),
    ("B2b", "no reset", lambda: setattrs(BMS, RESET_AFTER_DROP_S=1e9)),
    ("B2b", "reset at +3 s",
     lambda: setattrs(BMS, RESET_AFTER_DROP_S=3.0, RESET_READY_BACK_S=3.57)),
    ("B3", "flat 2.4 A",
     lambda: wrap(VCU.VCU, "_hold_setpoint", lambda o: lambda self: 2.4)),
    ("B3", "dither period 20 s",
     lambda: wrap(VCU.VCU, "_draw_pages", lambda o: lambda self, val: 33)),
    ("B3", "values 0 and 5 A", lambda: wrap(VCU.VCU, "_hold_setpoint", _values_0_5)),
    ("B3", "no ramp", lambda: setattrs(VCU, HOLD_RAMP_A=(0.0, 0.0))),
    # AC: the VCU as it was until 2026-12-28 (Low Power 1.2 s in, then B3's
    # hold at 19.4 A), and each figure alone
    ("AC", "the 80 % cutoff and hold",
     lambda: wrap(VCU.VCU, "_above_ceiling", lambda o: lambda self, soc: False)),
    ("AC", "Low Power 1.2 s in", lambda: setattrs(VCU, ABOVE_CEILING_LP_DELAY_S=1.18)),
    ("AC", "setpoint 19.4 A", lambda: setattrs(VCU, ABOVE_CEILING_SETPOINT_A=19.4)),
    ("AC", "setpoint 0.05 A, one count",
     lambda: setattrs(VCU, ABOVE_CEILING_SETPOINT_A=0.05)),
    ("AC", "back to CHARGER after 30 s",
     lambda: wrap(VCU.VCU, "_transient_step", _charger_after_30_s)),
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
    # HV: the BMS as it was until 2026-12-28, and each source's figure alone
    ("HV", "every ending as a handle pull",
     lambda: setattrs(BMS, HVIL_AFTER_DROP_BY_SOURCE={})),
    ("HV", "a handle pull as a charger's stop", lambda: _hvil({11: 0.88})),
    ("HV", "source 3 as source 14", lambda: _hvil({3: 0.5})),
    ("HV", "source 14 as source 3", lambda: _hvil({14: 0.88})),
    ("HV", "source 4 as a handle pull", lambda: _hvil({4: 0.03})),
    ("HV", "HVIL never opens", lambda: _hvil({3: 1e9})),
    # PG: the VCU as it was until 2026-12-28, and each part alone
    ("PG", "bursts of 20 frames", lambda: setattrs(VCU, BURST_FRAMES=20)),
    ("PG", "bursts of 65 frames", lambda: setattrs(VCU, BURST_FRAMES=65)),
    ("PG", "no page 03.00 after a burst",
     lambda: wrap(VCU.VCU, "_burst", _no_0300)),
    ("PG", "the rotation goes on where it stopped",
     lambda: wrap(VCU.VCU, "_burst", _no_restart)),
    ("PG", "the old stop: page 00 x20, then the rotation",
     lambda: both(wrap(VCU.VCU, "_drop_flow", _old_stop),
                  wrap(VCU.VCU, "_standby", _old_stop))),
    ("PG", "the rotation goes on after the last page",
     lambda: wrap(VCU.VCU, "next_frame", _never_ends)),
    ("PG", "03.01 without its 3", lambda: setattrs(VCU, END_PLUG_IN=((1, 20),))),
    ("PG", "03.01 x10", lambda: setattrs(VCU, END_PULL=((1, 10),))),
    ("PG", "one STAND_BY out of the hold",
     lambda: setattrs(VCU, STANDBY_FRAMES={1: 1, 3: 1})),
    ("PG", "the plug always in",
     lambda: wrap(VCU.VCU, "_plug", lambda o: lambda self: 1)),
    ("PG", "no Low Power again before a pull",
     lambda: setattrs(VCU, HOLD_RESEND_S=-1.0)),
    ("PG", "STAND_BY 0.65 s after a drop in the hold",
     lambda: setattrs(VCU, STANDBY_GAP_HOLD=0.65)),
]
BEHAVIOURS = ("B1", "B2a", "B2b", "B3", "AC", "FH", "CP", "HV", "PG")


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
