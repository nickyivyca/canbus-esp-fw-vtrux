"""Spec 12 "9.1": the m-fidelity checks. Each runs one scenario of the
simulators' models in closed loop (sim_fidelity_loop.py), measures the
frames with the same sim_fidelity.py function the extractor ran on the real
captures, and judges the figures against bands from the pinned reference
(sim_fidelity_ref.json, checked against its pin first).

    python3.13 -B sim_fidelity_check.py B1      # fid-startup-transient
    python3.13 -B sim_fidelity_check.py B2a     # fid-stale-soc
    python3.13 -B sim_fidelity_check.py B2b     # fid-bms-reset
    python3.13 -B sim_fidelity_check.py B3      # fid-hold-dither
    python3.13 -B sim_fidelity_check.py B4      # fid-charger-retry

    python3.13 -B sim_fidelity_check.py B1 --models none   # today's sims

Each scenario runs the whole modelled truck: every spec 12 "9.1" model on
(sim_fidelity_loop.MODELS), so the models are judged together, as they
meet in a session. `--models` names the ones to switch on (step (2)'s
record of the sims before the models: `--models none`).

Exit 0 PASS, 1 FAIL, 3 VOID (the scenario did not produce the event the
check measures), 2 refused (the reference does not match its pin).

THE BANDS ARE PROVISIONAL (the charge-interposer reviewer, 2026-12-08:
step (2) may use provisional bands; its Q1-Q4 to the user are open). Each
band line says where it comes from:
  B1  delay from the first CHARGER to Low Power: spec 3's 2-3 s, widened to
      the captures' min..max (3.086-3.148 s raw); the hold: spec 3's
      63-72 s, widened likewise; then CHARGER; the page-00 sequence
      CHARGER/1, LOW_POWER/1, CHARGER/1. The setpoint in the hold and the
      return timed from "charge established" are recorded only (Q4; the
      reviewer's figure is a capture figure).
  B2a the first 0x410 bcm_soc's run and the offset to the next value: the
      captures' min..max (Q1 open: the scan's ~1 s against spec 3's "up to
      ~60 s"), +/- TOL_S; the offset positive; bcm_chg_max 1023.5 and
      bcm_cell_vmax 8.19 at the wake.
  B2b after a flow drop: Ready 1 -> 0 and back to 1, the captures' min..max
      +/- TOL_S (Q2 open: a reset on every pull or a chosen one; here the
      scenario's one pull).
  B3  the ramp start from the Low Power: the two captures' range (the
      reviewer, 2026-12-08); the ramp's length and each step: the captures'
      min..max; the values after the ramp exactly 0.0 and 2.9 A; each
      value's median dwell inside the captures' interquartile range, every
      dwell inside their min..max.
  B4  after a source-3 edge: a retry to 12, its time from the fault edge
      (the reviewer's Q-B4 answer (b), 2026-12-08: the retry's timing is
      the charger's; its time from the flow drop is recorded only, since
      the VCU's reaction sets it and spec 9 bands that), the next edge out
      of 12 from the drop, its source 14, the retry's length: the captures'
      min..max +/- TOL_S (Q3 open: a retry after every internal fault, or
      by the drop's timing).
TOL_S is one period of the 100 ms frames those figures are read from (the
BMS pages and the charger's status page).

RULES: each is switched off by a mutant in sim_fidelity_test.py, which must
then fail.
"""

import json
import os
import statistics
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sim_fidelity as SF                                   # noqa: E402

REF_JSON = os.path.join(HERE, "sim_fidelity_ref.json")
TOL_S = 0.1
HOLD_RUN_S = 900.0        # B3: how long after the Low Power the run goes on
EVENT_S = 90.0            # B2b, B4: the pull or the fault, after B1's transient
LP_WAIT_S = 3600.0        # B3: the evap cutoff must come by then
SPEC_B1_DELAY = (2.0, 3.0)    # spec 3 (S:336-340)
SPEC_B1_HOLD = (63.0, 72.0)   # spec 3

RULES = {k: True for k in (
    "premise",            # no event to measure -> VOID, not PASS
    "b1_delay", "b1_hold", "b1_then", "b1_sequence",
    "b2a_soc0_s", "b2a_offset", "b2a_fill",
    "b2b_reset", "b2b_drop", "b2b_back",
    "b3_ramp_start", "b3_ramp_s", "b3_steps", "b3_values",
    "b3_dwell_median", "b3_dwell_range",
    "b4_retry", "b4_retry_from_edge", "b4_next_edge", "b4_next_src",
    "b4_retry_s",
)}


class Verdicts(object):
    def __init__(self):
        self.ok, self.fail, self.void, self.rec = [], [], [], []
        self.fail_rules = []      # the rule of each FAIL line, in order

    def band(self, rule, what, x, lo, hi, src):
        """x inside [lo, hi] -> ok, else FAIL (RULES[rule] off: never FAIL)."""
        line = "%s = %s, band %s..%s (%s; provisional)" % (
            what, x, _f(lo), _f(hi), src)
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
    lo = min(SPEC_B1_DELAY[0], min(s["delays_s"]))
    hi = max(SPEC_B1_DELAY[1], max(s["delays_s"]))
    v.band("b1_delay", "CHARGER -> Low Power delay (s)", row["delay_s"], lo, hi,
           "spec 3 2-3 s, widened to the %d captures' %s..%s"
           % (len(s["delays_s"]), min(s["delays_s"]), max(s["delays_s"])))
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


def judge_b4(rows, ref):
    v = Verdicts()
    s = ref["summary"]["B4"]
    row = rows[0] if rows else None
    if not v.premise(row is not None, "no charger edge out of 12 with "
                     "shutdownSource 3 in the run"):
        return v
    v.need("b4_retry", row["retry"],
           "back to 12 before the next edge (the retry): %s (the captures: %d "
           "of %d source-3 edges)" % ("yes" if row["retry"] else "no",
                                      s["retries"], s["source3_edges"]))
    # the retry timed from the fault edge: its timing is the charger's (the
    # reviewer's Q-B4 answer (b), 2026-12-08); the time from the flow drop
    # is set by the VCU's reaction, which spec 9 bands, so it is recorded
    rows4 = [r for c in ref["captures"].values() if "B4" in c["for"]
             for r in c["charger_retries"]]
    lo, hi = _rng([r["retry_from_edge_s"] for r in rows4])
    v.band("b4_retry_from_edge", "retry after the fault edge (s)",
           row["retry_from_edge_s"], lo - TOL_S, hi + TOL_S,
           "the %d retry captures' %s..%s +/- %s"
           % (s["retries"], lo, hi, TOL_S))
    for rule, what, key, ref_key in (
            ("b4_next_edge", "next edge out of 12 after the drop (s)",
             "next_edge_from_drop_s", "next_edge_from_drop_s"),
            ("b4_retry_s", "the retry's time in 12 (s)", "retry_s", "retry_s")):
        lo, hi = _rng(s[ref_key])
        v.band(rule, what, row[key], lo - TOL_S, hi + TOL_S,
               "the captures' %s..%s +/- %s" % (lo, hi, TOL_S))
    v.need("b4_next_src", row["next_src"] == 14,
           "the next edge's shutdownSource %s (the captures: 14 after every "
           "retry, %d of %d)" % (row["next_src"], s["retry_then_source14"],
                                 s["retries"]))
    lo, hi = _rng(s["retry_from_drop_s"])
    v.rec.append("flow drop %s s after the edge, the retry %s s after the drop "
                 "(the captures: %s..%s; recorded: the VCU's reaction is spec "
                 "9's)" % (row["drop_from_edge_s"], row["retry_from_drop_s"],
                           lo, hi))
    return v


# --------------------------------------------------------------------------
# scenarios
# --------------------------------------------------------------------------

def scenario(beh, models=None):
    """Run behaviour beh's scenario with the given spec 12 "9.1" models on
    (default: all of them, the whole modelled truck) -> (measured rows,
    what the run did)."""
    import sim_fidelity_loop as L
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
    elif beh == "B4":
        lp = L.Loop(soc=50.0, models=models)
        lp.at(EVENT_S, lambda x: x.charger.inject_fault("inverter", x.t))
        fr = lp.run(EVENT_S + 20.0)
        what = ("a session at 50 %% SoC, an inverter fault at %.0f s, %s"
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
    else:
        raise ValueError(beh)
    m = SF.measure_all(fr)
    key = {"B1": "startup_transients", "B2a": "wakes", "B2b": "bms_resets",
           "B3": "hold_dither", "B4": "charger_retries"}[beh]
    rows = m[key]
    if beh == "B3" and lp.vcu.complete_t is not None:
        # the cutoff's hold, not B1's start-up transient (also a Low Power)
        rows = [r for r in rows if r["lp_t"] >= lp.vcu.complete_t - 0.1]
    return rows, what


JUDGES = {"B1": judge_b1, "B2a": judge_b2a, "B2b": judge_b2b,
          "B3": judge_b3, "B4": judge_b4}
NAMES = {"B1": "fid-startup-transient", "B2a": "fid-stale-soc",
         "B2b": "fid-bms-reset", "B3": "fid-hold-dither",
         "B4": "fid-charger-retry"}


def load_ref(path=REF_JSON):
    import sim_fidelity_ref as R
    probs = R.check_json(path)
    if probs:
        return None, probs
    with open(path, encoding="utf-8") as f:
        return json.load(f), []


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
    if v.fail:
        print("RESULT: %s FAIL, %d of %d band(s) missed (provisional bands)"
              % (name, len(v.fail), len(v.fail) + len(v.ok)))
        return 1
    print("PASS  %s" % name)
    print("RESULT: %s PASS, %d band(s) (provisional bands)" % (name, len(v.ok)))
    return 0


def main(argv):
    import sim_fidelity_loop as L
    models = None
    if len(argv) == 3 and argv[1] == "--models":
        models = () if argv[2] == "none" else tuple(argv[2].split(","))
        argv = argv[:1]
    if (len(argv) != 1 or argv[0] not in JUDGES
            or (models is not None and set(models) - set(L.MODELS))):
        print("usage: sim_fidelity_check.py {%s} [--models none|%s]"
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
