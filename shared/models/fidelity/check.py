"""The fidelity checks (charge-interposer spec 12 "9.1").

Moved from the charge-interposer's sim_fidelity_check.py (charge-interposer/
main 2571fc55, 2026-12-28). Each runs one scenario of the models in closed
loop (loop.py), measures the frames with the same measures.py function the
extractor ran on the real captures, and judges the figures against bands from
the pinned references (each model's reference.json, checked against its pin
first).

    python3.13 -B check.py B1      # fid-startup-transient
    python3.13 -B check.py B2a     # fid-stale-soc
    python3.13 -B check.py B2b     # fid-bms-reset
    python3.13 -B check.py B3      # fid-hold-dither
    python3.13 -B check.py AC      # fid-above-ceiling-start

    python3.13 -B check.py B1 --models none   # no model

Each scenario runs the whole modelled truck: every spec 12 "9.1" model on
(loop.MODELS), so the models are judged together, as they
meet in a session. `--models` names the ones to switch on (step (2)'s
record of the simulators before the models: `--models none`, which also turns
off B2a and B2b, on by default since the user's Q1 and Q2
rulings, 2026-12-08, and B3, on by default since the charge-interposer
reviewer's call, 2026-12-08).

Exit 0 PASS, 1 FAIL, 3 VOID (the scenario did not produce the event the
check measures), 2 refused (the reference does not match its pin).

THE B2a, B2b AND B3 BANDS ARE PROVISIONAL (the charge-interposer
reviewer, 2026-12-08: step (2) may use provisional bands). B1's are spec
3's (S:339-349, written after the user's Q4 ruling, 2026-12-08). Each
band line says where it comes from:
  B1  delay from the first CHARGER to Low Power: spec 3's 3.09-3.15 s; the
      hold: spec 3's 63-72 s, widened to the captures' min..max; then
      CHARGER; the page-00 sequence CHARGER/1, LOW_POWER/1, CHARGER/1. The
      setpoint in the hold and the return timed from "charge established"
      are recorded only (no ruling judges the setpoint; the reviewer's
      figure is a capture figure). B1 is off by default (the user's Q4
      ruling); this check turns it on.
  B2a the first 0x410 bcm_soc's run and the offset to the next value: the
      captures' min..max, +/- TOL_S; the offset positive; bcm_chg_max
      1023.5 and bcm_cell_vmax 8.19 at the wake. The check judges the
      model's default run (the user's Q1 ruling, 2026-12-08: nominally the
      captures' delay); BMS(wake_soc_s=) extends it to test
      the spec, which is not a fidelity check.
  B2b after a flow drop: Ready 1 -> 0 and back to 1, the captures' min..max
      +/- TOL_S (the user's Q2 ruling, 2026-12-08: the BMS resets at every
      handle pull where it keeps sending; here the scenario's one pull).
  B3  the ramp start from the Low Power: the two captures' range (the
      reviewer, 2026-12-08); the ramp's length and each step: the captures'
      min..max; the values after the ramp exactly 0.0 and 2.9 A; each
      value's median dwell inside the captures' interquartile range, every
      dwell inside their min..max.
  AC  a start at 83 % with the evap flag up, as vtrux_partstruck_chargeagain3
      (spec 9, evap-override-above-ceiling; the charge-interposer reviewer's
      ruling, 2026-12-28): the Low Power's delay from the CHARGER, the
      capture's +/- FRAME_S, one slot of the VCU's 50 ms frames; every
      setpoint from the start to the hold's end the capture's value, 0.0 A;
      the hold goes to STAND_BY, never back to CHARGER, over the capture's
      time to its handle pull. There is one capture, so the delay's band is
      not a spread. It is the VCU's behaviour at every such start, not a
      switch.
B4, the charger's retry after an internal fault, has no check: every retry
in the captures is from the old charger, replaced 2026-05-03 (the user's Q3
ruling, 2026-12-08). The reference keeps its figures as recorded data.
TOL_S is one period of the 100 ms frames those figures are read from (the
BMS pages).

RULES: each is switched off by a mutant in test_fidelity.py, which must
then fail.
"""

import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models.fidelity import measures as SF            # noqa: E402

TOL_S = 0.1
HOLD_RUN_S = 900.0        # B3: how long after the Low Power the run goes on
EVENT_S = 90.0            # B2b: the pull, after B1's transient
LP_WAIT_S = 3600.0        # B3: the evap cutoff must come by then
SPEC_B1_DELAY = (3.09, 3.15)  # spec 3 (S:339-349; the user's Q4 ruling)
SPEC_B1_HOLD = (63.0, 72.0)   # spec 3
FRAME_S = 0.05            # AC: the VCU's frame slot
AC_SOC = 83.0             # AC: the capture's SoC
AC_PULL_S = 48.7          # AC: the capture's handle pull, from the CHARGER

RULES = {k: True for k in (
    "premise",            # no event to measure -> VOID, not PASS
    "b1_delay", "b1_hold", "b1_then", "b1_sequence",
    "b2a_soc0_s", "b2a_offset", "b2a_fill",
    "b2b_reset", "b2b_drop", "b2b_back",
    "b3_ramp_start", "b3_ramp_s", "b3_steps", "b3_values",
    "b3_dwell_median", "b3_dwell_range",
    "ac_delay", "ac_setpoint", "ac_hold",
)}


class Verdicts(object):
    def __init__(self):
        self.ok, self.fail, self.void, self.rec = [], [], [], []
        self.fail_rules = []      # the rule of each FAIL line, in order

    def band(self, rule, what, x, lo, hi, src):
        """x inside [lo, hi] -> ok, else FAIL (RULES[rule] off: never FAIL)."""
        # B1's bands are spec 3's (the user's Q4 ruling); the rest provisional
        line = "%s = %s, band %s..%s (%s%s)" % (
            what, x, _f(lo), _f(hi), src,
            "" if rule.startswith("b1_") else "; provisional")
        if x is not None and lo - 1e-9 <= x <= hi + 1e-9:
            self.ok.append(line)
        elif RULES[rule]:
            self.fail.append(line)
            self.fail_rules.append(rule)
        else:
            self.ok.append(line)

    def need(self, rule, cond, line):
        if cond or not RULES[rule]:
            self.ok.append(line)
        else:
            self.fail.append(line)
            self.fail_rules.append(rule)

    def premise(self, cond, line):
        if not cond and RULES["premise"]:
            self.void.append(line)
            return False
        return True


def _f(x):
    return "%.3f" % x if isinstance(x, float) else str(x)


def _rng(xs):
    xs = [x for x in xs if x is not None]
    return (min(xs), max(xs)) if xs else (None, None)


# --------------------------------------------------------------------------
# judges: measured rows + the reference -> Verdicts
# --------------------------------------------------------------------------

def judge_b1(rows, ref):
    v = Verdicts()
    s = ref["summary"]["B1"]
    row = rows[0] if rows else None
    if not v.premise(row is not None, "no session start in the run"):
        return v
    lo, hi = SPEC_B1_DELAY
    v.band("b1_delay", "CHARGER -> Low Power delay (s)", row["delay_s"], lo, hi,
           "spec 3 %s-%s s (the %d captures' %s..%s)"
           % (lo, hi, len(s["delays_s"]), min(s["delays_s"]),
              max(s["delays_s"])))
    lo = min(SPEC_B1_HOLD[0], min(s["holds_s"]))
    hi = max(SPEC_B1_HOLD[1], max(s["holds_s"]))
    v.band("b1_hold", "Low Power hold (s)", row["hold_s"], lo, hi,
           "spec 3 63-72 s, widened to the captures' %s..%s"
           % (min(s["holds_s"]), max(s["holds_s"])))
    v.need("b1_then", row["then"] == "CHARGER",
           "after the hold: %s (the captures: CHARGER in %d of %d)"
           % (row["then"], s["returned_to_charger"], s["transients"]))
    seq = []
    for x in row["sequence"]:
        if not seq or seq[-1] != x:
            seq.append(x)
    v.need("b1_sequence", seq[:3] == ["CHARGER/1", "LOW_POWER/1", "CHARGER/1"],
           "page-00 sequence %s (the captures: CHARGER/1, LOW_POWER/1, "
           "CHARGER/1)" % ", ".join(seq[:4]))
    v.rec.append("setpoint in the hold %s..%s A; established at +%s s, the "
                 "return %s s after it (recorded only)"
                 % (row["ilim_min"], row["ilim_max"], row["est_from_start_s"],
                    row["return_from_est_s"]))
    return v


def judge_b2a(rows, ref):
    v = Verdicts()
    s = ref["summary"]["B2a"]
    row = rows[0] if rows else None
    if not v.premise(row is not None, "no BMS wake in the run"):
        return v
    # every reference wake, trusted or not: the 3 not trusted (a logger that
    # may have started late) show the same 1.03 s first run as the trusted
    # one, and one offset alone is no band (provisional, Q1)
    wk = [r for c in ref["captures"].values() if "B2a" in c["for"]
          for r in c["wakes"]]
    lo, hi = _rng([r["soc0_s"] for r in wk])
    v.band("b2a_soc0_s", "first 0x410 bcm_soc lasts (s)", row["soc0_s"],
           lo - TOL_S, hi + TOL_S, "the %d reference wakes' (%d trusted) "
           "%s..%s +/- %s" % (len(wk), s["trusted"], lo, hi, TOL_S))
    lo, hi = _rng([r["soc_offset"] for r in wk])
    off = row["soc_offset"]
    v.band("b2a_offset", "offset to the next bcm_soc (%)", off, lo, hi,
           "the reference wakes' %s..%s, all positive" % (lo, hi))
    v.need("b2a_fill", row["chg_max0"] == SF.FILL_CHG_MAX
           and row["vmax0"] == SF.FILL_VMAX,
           "at the wake bcm_chg_max %s, bcm_cell_vmax %s (the captures: %s "
           "and %s at every wake)" % (row["chg_max0"], row["vmax0"],
                                      SF.FILL_CHG_MAX, SF.FILL_VMAX))
    return v


def judge_b2b(rows, ref):
    v = Verdicts()
    s = ref["summary"]["B2b"]
    row = rows[0] if rows else None
    if not v.premise(row is not None, "no flow drop in the run"):
        return v
    lo, hi = _rng(s["ready_drop_s"])
    # a flow drop where the BMS kept sending: its last 0x410 in the window
    # comes after the earliest reset of the captures (evap80's BMS stops
    # 0.51 s after its drop, so no reset can show there)
    rr = [r for c in ref["captures"].values() if "B2b" in c["for"]
          for r in c["bms_resets"]]
    kept = [r for r in rr if r["bms_until_s"] is not None
            and lo is not None and r["bms_until_s"] >= lo]
    v.need("b2b_reset", row["reset"],
           "Ready 1 -> 0 after the flow drop: %s (the captures: %d of %d "
           "flow drops, %d of %d where the BMS kept sending)"
           % ("yes" if row["reset"] else "no", s["resets"], s["flow_drops"],
              sum(1 for r in kept if r["reset"]), len(kept)))
    rd = row["ready_drop"]["s"] if row["ready_drop"] else None
    v.band("b2b_drop", "Ready 1 -> 0 after the drop (s)", rd,
           lo - TOL_S, hi + TOL_S, "the captures' %s..%s +/- %s" % (lo, hi, TOL_S))
    lo, hi = _rng(s["ready_back_s"])
    v.band("b2b_back", "Ready back to 1 after the drop (s)", row["ready_back_s"],
           lo - TOL_S, hi + TOL_S, "the captures' %s..%s +/- %s" % (lo, hi, TOL_S))
    return v


def ref_dwells(ref):
    """{value: [dwells]} over every B3 capture's holds."""
    out = {}
    for c in ref["captures"].values():
        if "B3" not in c["for"]:
            continue
        for r in c["hold_dither"]:
            for val, xs in r["dwells"].items():
                out.setdefault(val, []).extend(xs)
    return out


def _iqr(xs):
    q = statistics.quantiles(sorted(xs), n=4, method="inclusive")
    return q[0], q[2]


def judge_b3(rows, ref):
    v = Verdicts()
    s = ref["summary"]["B3"]
    row = rows[0] if rows else None
    if not v.premise(row is not None, "no Low Power in the run"):
        return v
    lo, hi = _rng(s["ramp_start_s"])
    v.band("b3_ramp_start", "ramp start after the Low Power (s)",
           row["ramp_start_s"], lo, hi,
           "the %d captures' range (the reviewer, 2026-12-08)" % len(s["ramp_start_s"]))
    lo, hi = _rng(s["ramp_s"])
    v.band("b3_ramp_s", "ramp length (s)", row["ramp_s"], lo, hi,
           "the captures' %s..%s" % (lo, hi))
    lo, hi = _rng([x for st in s["ramp_steps"] for x in st])
    bad = [x for x in row["ramp_steps"] if not lo - 1e-9 <= x <= hi + 1e-9]
    v.need("b3_steps", row["ramp_steps"] and not bad,
           "ramp steps %s A, each in the captures' %s..%s%s"
           % (row["ramp_steps"], lo, hi, " -- outside: %s" % bad if bad else ""))
    vals = sorted(row["values"])
    v.need("b3_values", vals == sorted(s["values"]),
           "values after the ramp %s (the captures: %s)" % (vals, s["values"]))
    rd = ref_dwells(ref)
    for val in sorted(rd):
        xs = row["dwells"].get(val) or []
        q1, q3 = _iqr(rd[val])
        lo, hi = min(rd[val]), max(rd[val])
        med = statistics.median(xs) if xs else None
        v.band("b3_dwell_median", "median %s A dwell (s, %d dwells)" % (val, len(xs)),
               med, q1, q3, "the captures' interquartile range, %d dwells"
               % len(rd[val]))
        out = [x for x in xs if not lo - 1e-9 <= x <= hi + 1e-9]
        v.need("b3_dwell_range", xs and not out,
               "every %s A dwell in the captures' %s..%s s%s"
               % (val, lo, hi, " -- outside: %s" % out[:5] if out else ""))
    return v


def judge_ac(rows, ref):
    v = Verdicts()
    s = ref["summary"]["AC"]
    row = rows[0] if rows else None
    if not v.premise(row is not None, "no start at %.0f %% SoC or more with "
                     "the evap flag up in the run" % SF.CEILING_SOC_PCT):
        return v
    lo, hi = _rng(s["delays_s"])
    v.band("ac_delay", "CHARGER -> Low Power delay (s)", row["delay_s"],
           lo - FRAME_S, hi + FRAME_S, "the %d capture's %s +/- %s"
           % (len(s["delays_s"]), lo, FRAME_S))
    got = sorted({row["setpoint_min"], row["setpoint_max"]} - {None})
    v.need("ac_setpoint", row["setpoint_frames"] and got == s["setpoints"],
           "setpoints from the CHARGER to the hold's end %s A, %d frames (the "
           "capture: %s A, %d frames)" % (got, row["setpoint_frames"],
                                          s["setpoints"], s["setpoint_frames"]))
    v.need("ac_hold", row["then"] is not None and [row["then"]] == s["then"],
           "after the hold: %s (the capture: %s)"
           % (row["then"], ", ".join(s["then"])))
    v.rec.append("SoC %s %% (the capture %s); hold %s s (the capture %s s; the "
                 "handle pull is the scenario's)"
                 % (row["soc"], s["soc"], row["hold_s"], s["holds_s"]))
    return v


# --------------------------------------------------------------------------
# scenarios
# --------------------------------------------------------------------------

def scenario(beh, models=None):
    """Run behaviour beh's scenario with the given spec 12 "9.1" models on
    (default: all of them, the whole modelled truck) -> (measured rows,
    what the run did)."""
    from vtrux_models.fidelity import loop as L
    models = L.MODELS if models is None else models
    on = "models %s" % ("+".join(models) if models else "none")
    if beh in ("B1", "B2a"):
        lp = L.Loop(soc=50.0, models=models)
        fr = lp.run(200.0 if beh == "B1" else 30.0)
        what = "a session start at 50 %% SoC, %.0f s, %s" % (lp.t, on)
    elif beh == "B2b":
        lp = L.Loop(soc=50.0, models=models)
        lp.at(EVENT_S, lambda x: x.charger.unplug(x.t))
        fr = lp.run(EVENT_S + 20.0)
        what = ("a session at 50 %% SoC, the handle pulled at %.0f s, %s"
                % (EVENT_S, on))
    elif beh == "B3":
        lp = L.Loop(soc=79.9, evap=True, models=models)
        while lp.vcu.complete_t is None and lp.t < LP_WAIT_S:
            lp.step()
        end = (lp.vcu.complete_t or lp.t) + HOLD_RUN_S
        fr = lp.run(end)
        what = ("an evap session from 79.9 %% SoC, the cutoff's Low Power at "
                "%s, run to %.0f s, %s"
                % ("%.1f s" % lp.vcu.complete_t if lp.vcu.complete_t
                   else "never", end, on))
    elif beh == "AC":
        lp = L.Loop(soc=AC_SOC, evap=True, models=models)
        pull = lp.vcu_start_s + AC_PULL_S
        lp.at(pull, lambda x: x.charger.unplug(x.t))
        fr = lp.run(pull + 5.0)
        what = ("an evap session from %.0f %% SoC, the handle pulled %.1f s "
                "after the CHARGER, %s" % (AC_SOC, AC_PULL_S, on))
    else:
        raise ValueError(beh)
    m = SF.measure_all(fr)
    key = {"B1": "startup_transients", "B2a": "wakes", "B2b": "bms_resets",
           "B3": "hold_dither", "AC": "ceiling_starts"}[beh]
    rows = m[key]
    if beh == "B3" and lp.vcu.complete_t is not None:
        # the cutoff's hold, not B1's start-up transient (also a Low Power)
        rows = [r for r in rows if r["lp_t"] >= lp.vcu.complete_t - 0.1]
    return rows, what


JUDGES = {"B1": judge_b1, "B2a": judge_b2a, "B2b": judge_b2b,
          "B3": judge_b3, "AC": judge_ac}
NAMES = {"B1": "fid-startup-transient", "B2a": "fid-stale-soc",
         "B2b": "fid-bms-reset", "B3": "fid-hold-dither",
         "AC": "fid-above-ceiling-start"}


def load_ref():
    """Every model's reference, each checked against its pin ->
    (reference, problems)."""
    from vtrux_models.fidelity import reference
    return reference.load_reference()


def report(beh, v, what):
    """Print the verdict lines -> exit code."""
    name = NAMES[beh]
    print("%s (spec 12 9.1, %s): %s" % (name, beh, what))
    for x in v.ok:
        print("  ok    " + x)
    for x in v.rec:
        print("  --    " + x)
    for x in v.fail:
        print("FAIL  " + x)
    for x in v.void:
        print("VOID  " + x)
    if v.void:
        return 3
    kind = "spec 3 bands" if beh == "B1" else "provisional bands"
    if v.fail:
        print("RESULT: %s FAIL, %d of %d band(s) missed (%s)"
              % (name, len(v.fail), len(v.fail) + len(v.ok), kind))
        return 1
    print("PASS  %s" % name)
    print("RESULT: %s PASS, %d band(s) (%s)" % (name, len(v.ok), kind))
    return 0


def main(argv):
    from vtrux_models.fidelity import loop as L
    models = None
    if len(argv) == 3 and argv[1] == "--models":
        models = () if argv[2] == "none" else tuple(argv[2].split(","))
        argv = argv[:1]
    if (len(argv) != 1 or argv[0] not in JUDGES
            or (models is not None and set(models) - set(L.MODELS))):
        print("usage: check.py {%s} [--models none|%s]"
              % (",".join(sorted(JUDGES)), ",".join(L.MODELS)))
        return 2
    beh = argv[0]
    ref, probs = load_ref()
    if probs:
        print("REFUSED -- %s" % "; ".join(probs))
        return 2
    rows, what = scenario(beh, models)
    return report(beh, JUDGES[beh](rows, ref), what)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
