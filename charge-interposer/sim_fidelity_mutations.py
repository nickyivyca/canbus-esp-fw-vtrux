"""Spec 12 "9.1" step (4): the simulator mutants of the m-fidelity checks
(the charge-interposer reviewer's design acceptance, 2026-12-08, design
point 5). Each mutant changes one behaviour of one model, in this process:
a figure of vehicle_sim.py, or one of its methods. It
then runs its behaviour's check scenario (sim_fidelity_check.scenario,
every model on) and judge, against the pinned reference.

A mutant is CAUGHT when its judge FAILs a band that the unmutated control
run passes (RULES new_band_only). A mutant that leaves every band as the
control's SURVIVES, and so does one whose run is VOID (no event measured:
RULES void_survives) or raises. Each behaviour's control must PASS.

    python3.13 -B sim_fidelity_mutations.py              # every behaviour
    python3.13 -B sim_fidelity_mutations.py B1 B2a       # only these

Exit 0: every control PASS and every mutant caught; 1: a control did not
pass or a mutant survived; 2: refused (usage, or the reference does not
match its pin).

The B3 scenario runs about 900 s of virtual time (about a minute of wall
time each), so the whole set takes several minutes.
"""

import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sim_fidelity_check as CK                             # noqa: E402
import vehicle_sim as VS                                    # noqa: E402

# switched off by a mutant in sim_fidelity_test.py, which must then fail
RULES = {"new_band_only": True,   # caught only on a band the control passes
         "void_survives": True}   # a VOID run is not a catch


def setattrs(obj, **values):
    """Set attributes -> the function that puts them back."""
    old = {k: getattr(obj, k) for k in values}
    for k, v in values.items():
        setattr(obj, k, v)
    return lambda: [setattr(obj, k, v) for k, v in old.items()]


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


# (behaviour, name, apply -> undo). The design's list (point 5): B1 no
# transient / hold 60 s / no return to CHARGER / delay 5 s; B2 no stale SoC
# / stale SoC held 60 s / no reset / reset at +3 s; B3 flat 2.4 A / dither
# period 20 s / values 0 and 5 A / no ramp. One more: B2a no fill values.
# B4's mutants went with its check (the user's Q3 ruling, 2026-12-08).
MUTANTS = [
    ("B1", "no transient",
     lambda: wrap(VS.VCU, "_transient_step", lambda o: lambda self, t: None)),
    ("B1", "hold 60 s", lambda: setattrs(VS, TRANSIENT_HOLD_S=60.0)),
    ("B1", "no return to CHARGER", lambda: setattrs(VS, TRANSIENT_HOLD_S=1e9)),
    ("B1", "delay 5 s", lambda: setattrs(VS, TRANSIENT_DELAY_S=5.0)),
    ("B2a", "no stale SoC", lambda: setattrs(VS, WAKE_SOC_S=0.0)),
    ("B2a", "stale SoC held 60 s", lambda: setattrs(VS, WAKE_SOC_S=60.0)),
    ("B2a", "no fill values",
     lambda: setattrs(VS, WAKE_FILL_CHG_MAX_S=0.0, WAKE_FILL_VMAX_S=0.0)),
    ("B2b", "no reset", lambda: setattrs(VS, RESET_AFTER_DROP_S=1e9)),
    ("B2b", "reset at +3 s",
     lambda: setattrs(VS, RESET_AFTER_DROP_S=3.0, RESET_READY_BACK_S=3.57)),
    ("B3", "flat 2.4 A",
     lambda: wrap(VS.VCU, "_hold_setpoint", lambda o: lambda self: 2.4)),
    ("B3", "dither period 20 s",
     lambda: wrap(VS.VCU, "_draw_pages", lambda o: lambda self, val: 33)),
    ("B3", "values 0 and 5 A", lambda: wrap(VS.VCU, "_hold_setpoint", _values_0_5)),
    ("B3", "no ramp", lambda: setattrs(VS, HOLD_RAMP_A=(0.0, 0.0))),
]
BEHAVIOURS = ("B1", "B2a", "B2b", "B3")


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


def run(behs, ref, mutants=None, out=print):
    """-> (controls not passing, mutants surviving), as lists of names."""
    bad_ctrl, survived = [], []
    for beh in behs:
        ctl = judge(beh, ref)
        ok = not ctl.fail and not ctl.void
        out("%-8s %-4s control: %s" % ("ok" if ok else "FAIL", beh,
                                      "PASS" if ok else (ctl.fail + ctl.void)[0]))
        if not ok:
            bad_ctrl.append(beh)
        for b, name, apply in (mutants or MUTANTS):
            if b != beh:
                continue
            undo = apply()
            try:
                v = judge(beh, ref)
                hit, why = caught(ctl, v)
            except Exception as e:
                hit, why = False, "raised %s: %s" % (type(e).__name__, e)
            finally:
                undo()
            out("%-8s %-4s %-30s %s" % ("caught" if hit else "SURVIVED", beh,
                                         name, why[:160]))
            if not hit:
                survived.append("%s %s" % (beh, name))
    return bad_ctrl, survived


def main(argv):
    behs = tuple(argv) or BEHAVIOURS
    if set(behs) - set(BEHAVIOURS):
        print("usage: sim_fidelity_mutations.py [%s ...]" % " ".join(BEHAVIOURS))
        return 2
    ref, probs = CK.load_ref()
    if probs:
        print("REFUSED -- %s" % "; ".join(probs))
        return 2
    try:
        bad_ctrl, survived = run(behs, ref)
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
