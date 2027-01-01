"""The fidelity checks (charge-interposer spec 12 "9.1").

Moved from the charge-interposer's sim_fidelity_check.py (charge-interposer/
main 2571fc55, 2026-12-28). B1 to AC and PG run scenarios of the models in
closed loop (loop.py), measure the frames with the same measures.py function
the extractor ran on the real captures, and judge the figures against bands
from the pinned references (each model's reference.json, checked against its
pin first). FH, CP and CD run the charger, the loads and the BMS alone, and judge
them against the truck's figures in the pinned records.json files (records.py).
ER, EC, DP and CE run the closed loop again, and PK the pack alone; both are in
check_events.py and judged against the same files. HV feeds the modelled truck a charger's status pages by hand, and judges it
against the same files.

    python3.13 -B check.py B1      # fid-startup-transient
    python3.13 -B check.py B2a     # fid-stale-soc
    python3.13 -B check.py B2b     # fid-bms-reset
    python3.13 -B check.py B3      # fid-hold-dither
    python3.13 -B check.py AC      # fid-above-ceiling-start
    python3.13 -B check.py FH      # fid-full-charge-holds
    python3.13 -B check.py CP      # fid-charge-permission
    python3.13 -B check.py HV      # fid-hvil-timing
    python3.13 -B check.py WK      # fid-wake-line
    python3.13 -B check.py PG      # fid-vcm-pages
    python3.13 -B check.py CD      # fid-charge-done
    python3.13 -B check.py ER      # fid-vcm-reaction
    python3.13 -B check.py EC      # fid-evap-ceiling
    python3.13 -B check.py DP      # fid-charger-dips
    python3.13 -B check.py CE      # fid-charger-endings
    python3.13 -B check.py PK      # fid-weakest-cell

    python3.13 -B check.py B1 --models none   # no model

A harness that judges a product against these models can ask for FH before it
starts: full_charge_holds() -> (ok, why).

Each scenario of B1 to AC runs the whole modelled truck: every spec 12 "9.1"
model on (loop.MODELS), so the models are judged together, as they meet in a
session. `--models` names the ones to switch on (step (2)'s
record of the simulators before the models: `--models none`, which also turns
off B2a and B2b, on by default since the user's Q1 and Q2
rulings, 2026-12-08, and B3, on by default since the charge-interposer
reviewer's call, 2026-12-08).

Exit 0 PASS, 1 FAIL, 3 VOID (the scenario did not produce the event the
check measures), 2 refused (the reference does not match its pin).

THE B2a, B2b, B3, AC, CP, HV, WK, PG, CD, ER, EC, DP, CE AND PK BANDS ARE PROVISIONAL (the charge-interposer
reviewer, 2026-12-08: step (2) may use provisional bands). B1's are spec
3's (S:339-349, written after the user's Q4 ruling, 2026-12-08), and FH's
are spec 9's (P3a; user, 2026-10-10). Each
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
      handle pull where it keeps sending; here a slow pull). At a quick pull
      it does not reset, and its last 0x410 comes as in the one such capture.
  B3  the ramp start from the Low Power: the two captures' range (the
      reviewer, 2026-12-08); the ramp's length and each step: the captures'
      min..max; the values after the ramp exactly 0.0 and 2.9 A; each
      value's median dwell inside the captures' interquartile range, every
      dwell inside their min..max.
  AC  a start at 83 % with the evap flag up, as vtrux_partstruck_chargeagain3
      (spec 9, evap-override-above-ceiling; the charge-interposer reviewer's
      ruling, 2026-12-28): the Low Power's delay from the CHARGER, the
      capture's +/- FRAME_S, one slot of the VCM's 50 ms frames; every
      setpoint from the start to the hold's end the capture's value, 0.0 A;
      the hold goes to STAND_BY, never back to CHARGER, over the capture's
      time to its handle pull. There is one capture, so the delay's band is
      not a spread. It is the VCM's behaviour at every such start, not a
      switch.
  FH  the eight settled full-charge holds (spec 9, P3a). The charger is held
      in Low Power at each hold's settled setpoint, and the loads at its
      12 V load and pack voltage. The pack current is inside the hold's own
      10th-90th percentile, +/- FH_WIDEN_A; the charger reports its setpoint;
      at a 0 A setpoint it delivers nothing, so the parts truck's pack
      drains. The VCM's own hold is not in it: B3 is.
  CP  bcm_chg_max against the SoC, for the four charges that reached 100 %:
      the ramp's slope, the step's SoC and the current it lands on, and the
      SoC where 3.0 A and 0 A are first reached, each in the captures'
      min..max. The step is only known to lie between two rows a minute
      apart, so its band is what all four captures allow. The highest cell
      makes no difference to it.
  HV  the end of a session on the bus, for each shutdownSource a charge ended
      with in the corpus (spec 6's table; the user's EPO ruling, 2026-12-28):
      bcm_hvil_mon 1 -> 0 after the VCM's flow drop, bcm_epo 0 -> 1 after HVIL,
      and bcm_mainc_stat out of 11 and 12 after EPO. In a battery-led ending,
      source 4, EPO comes first and is judged from the flow drop. Each band is
      the endings' min..max, +/- TOL_S. The charger's status pages are made by
      hand, because the charger model never stops with source 4. A start that
      fails, with source 0, is not modelled (user, 2026-12-31).
  WK  the EVSE wake line and the BMS's silence, in the whole loop: bcm_on_plug
      1 -> 0 after the flow drop, and when 0x410 stops and comes back, at a
      slow handle pull, a quick one, a charger's stop with the plug in, and one
      where the plug comes out 1 s after the flow drop. At both pulls, on the
      charger's own page: the control pilot when the wake output falls, and that
      the output comes back only if the pilot is there, as in all 13 pulls. Each
      band is the endings' min..max, +/- TOL_S. The plug's own time in the
      captures is the charger's page, up to WK_PAGE_S late.
  PG  the VCM's pages (the charge-interposer reviewer's ruling, 2026-12-28),
      in three sessions: a handle pull and a charger's stop in CHARGER mode, and
      a handle pull out of the hold. Every burst of page 00 at a new command,
      in frames: the captures' min..max over the bursts in which the charger
      came back to state 12 once. After each: one page 03.00, and the rotation
      from page 01, in the captures' time. Every page from the flow drop to the
      VCM's last frame, as in the captures of the same kind of stop, each
      page's frames in their min..max; Low Power sent again before a pull out of
      the hold; the STAND_BY's time from the drop, +/- FRAME_S. A flow drop
      out of the hold with the plug in is not judged: in the one capture of it
      the STAND_BY waited for the plug to come out.
  ER  the VCM's reaction when the charger leaves state 12, by shutdownSource: the
      flow drop after a handle pull (11, the plug out) and after an internal
      fault (3), in the captures' min..max +/- FRAME_S; and none after the dips
      with source 0 and 1. HV judges source 4. No capture shows a flow drop as a
      reaction to 11 with the plug in, so that is not judged. Source 14 is no cause:
      it comes after the STAND_BY.
  EC  the evap ceiling: with the evap flag at 1, Low Power after the BMS's fine
      SoC (0x411) reaches 80 %, in the captures' min..max +/- FRAME_S; with it at
      0, none. The VCM's page 09 is the whole part of that fine SoC. 0x649: its
      period, and a flag that stays as it is.
  DP  the charger's two dips out of state 12 that do not end a charge: at the start
      (source 0), and at each change between CHARGER and Low Power (source 1):
      when each comes and how long it lasts, by the charger's page, in the
      captures' min..max +/- PAGE_JITTER_S, and after a command +/- FRAME_S. One
      start's dip of 2.4 s is left out.
  CE  the charger's endings, by its page: at a pull both connected flags go with
      source 11, and it leaves state 15 in the captures' time; an internal fault
      keeps source 3 and the flow bit until source 14, which comes in the
      captures' time after the STAND_BY. Then the pilot timer: its first 0 after
      the STAND_BY, with the plug out and in; from 0, in steps of a minute. One
      timer's 0 of 15.7 s is left out: the plug's flags went on and off there.
  BP  the period of each of the BMS's five frames in a charge, in the captures'
      min..max +/- BP_TOL_MS; and that 0x410 and the VCM's page 01 do not keep step:
      how fast the age of the newest 0x410 at a page 01 goes down, in the captures'
      min..max +/- BP_DRIFT_TOL, and how that age is spread over the run, as in the
      median capture +/- BP_AGE_TOL_MS.
  BC  the BMS's contactors at each wake, at three plug-ins and after a slow pull. No
      0x430 with the fill value comes with them closed, and one comes in each wake.
      0x440 goes through the captures' states, in their order: the first step after
      Ready, state 12 after the first 0x410, and bcm_chgc_stat after that, each in the
      captures' min..max +/- FRAME_S; and the steps between, at the captures' medians
      +/- FRAME_S. 0x410's own bcm_mainc_stat stays 0, and bcm_chgc_stat goes back to 0
      with EPO. After the slow pull the contactors stay open. No command of the VCM with the
      flow bit on comes with them open. The first one comes after the wake's first 0x410
      in the captures' min..max +/- FRAME_S: at the plug-ins the check itself times it,
      and after the replug the VCM does. When the charger reaches state 12 is printed and
      not judged.
  PK  the charge that takes the weakest cell from 3.48 to 3.58 V, in three steps,
      with the truck's own current of two long holds, from the end of the taper:
      in the holds' min..max, +/- half a count of bcm_ibat over the step. The
      leader's voltage and the balancing are not judged: see pack.md.
B4, the charger's retry after an internal fault, has no check: every retry
in the captures is from the old charger, replaced 2026-05-03 (the user's Q3
ruling, 2026-12-08). The reference keeps its figures as recorded data.
TOL_S is one period of 0x420, and two of the BMS's other frames, which those
figures are read from.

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
FRAME_S = 0.05            # AC: the VCM's frame slot
AC_SOC = 83.0             # AC: the capture's SoC
AC_PULL_S = 48.7          # AC: the capture's handle pull, from the CHARGER
FH_WIDEN_A = 0.08         # FH: spec 9's widening of each hold's spread (the user)
FH_PARTS = "vtrux_partstruck_charge"    # FH: the parts truck's hold
FH_RUN_S = 60.0           # FH: the charger's 1.5 s ramp has long ended by then
CP_RAMP_SOC = 92.0        # CP: the ramp is fitted from here to the step
CP_STEP_A = 20.0          # CP: a smaller drop between two rows is no step
HV_STOP_S = 8.0           # HV: the charger leaves state 12
HV_RUN_S = 16.0           # HV: past the longest reaction (0.95 s) and HVIL
BATTERY_LED = "4"         # HV: the source whose EPO comes first
WK_AT_S = 10.0            # WK: the pull, or the charger's fault
WK_AFTER_S = 10.0         # WK: past the last fall, 4.7 s after the flow drop
WK_PAGE_S = 0.4           # WK: the charger's status page comes every 0.4 s
WK_ENDS = ("slow pull", "quick pull", "stop, plug in",
           "stop, then the plug out")
PG_STOPS = ("pull in CHARGER", "stop in CHARGER", "pull in LOW_POWER")
PG_STOP_S = 20.0          # PG: the fault, in a session without B1's transient
PG_AFTER_S = 5.0          # PG: how long a session goes on after its event
# CD: the truck's rises come after 61.8 to 278.3 s below 1.25 A (chg_done_current
# .txt), and the approved rule sets the flag after 62 s, so it leads the truck by
# up to 216.3 s. The records' means are 1 s long
CD_LEAD_S = (-1.0, 217.3)
CD_AFTER_S = 30.0         # CD: how long a replay goes on after the truck's rise
CD_CASE_S = 120.0         # CD: how long each case by hand lasts, twice the rule's
CD_WAKE_S = 10.0          # CD: the contactors close 6.1 s after a wake
CP_LEADERS_V = (3.364, 3.584)  # CP: the highest cell, low and high (charge_M0's
                          # at 3.0 A; the parts truck's at its Low Power)

RULES = {k: True for k in (
    "premise",            # no event to measure -> VOID, not PASS
    "b1_delay", "b1_hold", "b1_then", "b1_sequence",
    "b2a_soc0_s", "b2a_offset", "b2a_fill",
    "b2b_reset", "b2b_drop", "b2b_back", "b2b_quick",
    "b3_ramp_start", "b3_ramp_s", "b3_steps", "b3_values",
    "b3_dwell_median", "b3_dwell_range",
    "ac_delay", "ac_setpoint", "ac_hold",
    "fh_pack", "fh_report", "fh_zero", "fh_drain",
    "cp_slope", "cp_step_soc", "cp_step_a", "cp_soc_3a", "cp_soc_0a",
    "cp_full", "cp_leader", "cp_bus",
    "hv_after_drop", "hv_epo", "hv_mainc",
    "wk_fall", "wk_silence", "wk_first", "wk_back", "wk_stopped", "wk_pilot",
    "wk_lost", "wk_plug_in", "wk_late_pull",
    "pg_burst", "pg_then", "pg_restart", "pg_pages", "pg_counts", "pg_resend",
    "pg_standby",
    "cd_rises", "cd_lead", "cd_none", "cd_stays", "cd_boot", "cd_open",
    "cd_low_power", "cd_bus",
    "er_pull", "er_fault", "er_stays",
    "ec_cutoff", "ec_flag_0", "ec_fine", "ec_period", "ec_flag",
    "dp_start", "dp_start_s", "dp_change", "dp_change_s", "dp_source",
    "ce_flags", "ce_off", "ce_off_state", "ce_flow", "ce_14", "ce_last",
    "ce_timer_0", "ce_minute",
    "bp_period", "bp_drift", "bp_age",
    "bc_fill", "bc_order", "bc_pull", "bc_first", "bc_closed", "bc_flag", "bc_main2",
    "bc_steps", "bc_open", "bc_cmd",
    "pk_knee",
)}
RULED = ("b1_", "fh_")    # bands the spec states; the others are provisional


class Verdicts(object):
    def __init__(self):
        self.ok, self.fail, self.void, self.rec = [], [], [], []
        self.fail_rules = []      # the rule of each FAIL line, in order

    def band(self, rule, what, x, lo, hi, src):
        """x inside [lo, hi] -> ok, else FAIL (RULES[rule] off: never FAIL)."""
        line = "%s = %s, band %s..%s (%s%s)" % (
            what, x, _f(lo), _f(hi), src,
            "" if rule.startswith(RULED) else "; provisional")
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
    ends = [r["bms_until_s"] for r in rr if not r["reset"]]
    lo, hi = _rng(ends)
    quick = row["quick"]
    v.band("b2b_quick", "a quick pull: no reset, and the last 0x410 after the "
           "drop (s)", None if quick["reset"] else quick["bms_until_s"],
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


def judge_fh(rows, ref):
    v = Verdicts()
    holds = ref["summary"]["FH"]["holds"]
    row = rows[0] if rows else None
    if not v.premise(row is not None and set(row["holds"]) == set(holds)
                     and holds, "a hold was not run"):
        return v
    for name, h in sorted(holds.items()):
        r, sp = row["holds"][name], h["setpoint_a"]
        lo, hi = h["ibat_p10_a"], h["ibat_p90_a"]
        v.band("fh_pack", "%s, %.2f A and %d W: pack current (A)"
               % (name, sp, h["p12_w"]), round(r["pack_a"], 4),
               lo - FH_WIDEN_A, hi + FH_WIDEN_A,
               "spec 9: the hold's p10..p90 %+.3f..%+.3f +/- %s"
               % (lo, hi, FH_WIDEN_A))
        v.need("fh_report", abs(r["reported_a"] - sp) <= 1e-6
               and r["bus_a"] is not None and abs(r["bus_a"] - sp) <= 0.026,
               "%s: at a %.2f A setpoint the charger reports %.3f A, on the "
               "bus %s A" % (name, sp, r["reported_a"], r["bus_a"]))
    z = row["zero"]
    v.need("fh_zero", z["delivered_a"] <= 1e-9,
           "at a 0 A setpoint in Low Power the charger delivers %.3f A and "
           "reports %.2f A (spec 9: it delivers nothing)"
           % (z["delivered_a"], z["reported_a"]))
    v.need("fh_drain", z["pack_a"] < 0.0,
           "at a 0 A setpoint the parts truck's pack takes %+.3f A (spec 9: "
           "it drains)" % z["pack_a"])
    return v


def landmarks(rows):
    """bcm_chg_max's shape from [[SoC, A]] in rising SoC: the largest drop
    between two rows, if it is a step (CP_STEP_A); the ramp's slope before it,
    in A per %, by least squares from CP_RAMP_SOC on."""
    drop, i = max((rows[k][1] - rows[k + 1][1], k) for k in range(len(rows) - 1))
    step = drop >= CP_STEP_A
    ramp = [r for r in (rows[:i + 1] if step else rows) if r[0] >= CP_RAMP_SOC]
    slope = None
    if len(ramp) > 1:
        slope = round(-statistics.linear_regression(*zip(*ramp)).slope, 3)
    return {"slope": slope,
            "before_soc": rows[i][0] if step else None,
            "step_soc": rows[i + 1][0] if step else None,
            "step_a": round(rows[i + 1][1], 3) if step else None}


def judge_cp(rows, ref):
    v = Verdicts()
    tops = ref["summary"]["CP"]["tops"]
    row = rows[0] if rows else None
    if not v.premise(row is not None and tops, "no curve"):
        return v
    marks = [landmarks(c["rows"]) for c in tops.values()]
    src = "the %d captures' %s..%s"
    for rule, key, what in (
            ("cp_slope", "slope", "ramp before the step (A per %)"),
            ("cp_step_a", "step_a", "the step lands on (A)")):
        lo, hi = _rng([m[key] for m in marks])
        v.band(rule, what, row[key], lo, hi, src % (len(marks), lo, hi))
    lo = max(m["before_soc"] for m in marks)
    hi = min(m["step_soc"] for m in marks)
    v.band("cp_step_soc", "the step's SoC (%)", row["step_soc"], lo, hi,
           "the last row before it and the first after it, over the %d "
           "captures" % len(marks))
    for rule, key, amps in (("cp_soc_3a", "soc_at_3a", "3.0"),
                            ("cp_soc_0a", "soc_at_0a", "0")):
        lo, hi = _rng([c[key] for c in tops.values()])
        v.band(rule, "%s A first reached at SoC (%%)" % amps, row[key], lo, hi,
               src % (len(marks), lo, hi))
    v.need("cp_full", row["a_at_100"] == 0.0,
           "at 100 %% SoC: %s A" % row["a_at_100"])
    v.need("cp_leader", row["leader_diff_a"] <= 1e-9,
           "with the highest cell at %s and at %s V it differs by at most %.3f A"
           % (CP_LEADERS_V + (row["leader_diff_a"],)))
    v.need("cp_bus", row["bus_diff_a"] <= 0.1251,
           "0x420 carries it to within %.3f A (one count is 0.25 A)"
           % row["bus_diff_a"])
    v.rec.append("largest difference from a capture's row: %s (recorded only)"
                 % "; ".join("%s %+.1f A of %.1f A at %.2f %%" % (n, d, a, s)
                             for n, (d, a, s) in sorted(row["residuals"].items())))
    return v


def _less(xs, ys):
    """x - y for each pair, to 1 ms."""
    return [round(x - y, 3) for x, y in zip(xs, ys)]


def judge_hv(rows, ref):
    v = Verdicts()
    ends = ref["summary"]["HV"]["endings_s"]
    row = rows[0] if rows else None
    if not v.premise(row is not None and ends and set(row) == set(ends)
                     and all(r["drop_t"] is not None for s, r in row.items()
                             if s != BATTERY_LED),
                     "a source's session had no flow drop"):
        return v            # in a battery-led one, no flow drop is a FAIL

    def one(rule, src, what, got, xs):
        lo, hi = _rng(xs)
        v.band(rule, "shutdownSource %s: %s (s)" % (src, what), got,
               round(lo - TOL_S, 3), round(hi + TOL_S, 3), "the %d %s %s..%s +/- %s"
               % (len(xs), "endings'" if len(xs) > 1 else "ending's",
                  lo, hi, TOL_S))

    for src, xs in sorted(ends.items(), key=lambda x: int(x[0])):
        hvil, epo, mainc = zip(*xs)
        r = row[src]
        one("hv_after_drop", src, "HVIL opens after the flow drop", r["hvil_s"],
            hvil)
        if src == BATTERY_LED:
            one("hv_epo", src, "EPO after the flow drop", r["epo_s"], epo)
        else:
            one("hv_epo", src, "EPO after HVIL opens", None if None in (
                r["epo_s"], r["hvil_s"]) else round(r["epo_s"] - r["hvil_s"], 3),
                _less(epo, hvil))
        one("hv_mainc", src, "the contactors open after EPO", None if None in (
            r["epo_s"], r["mainc_s"]) else round(r["mainc_s"] - r["epo_s"], 3),
            _less(mainc, epo))
    return v


def judge_wk(rows, ref):
    v = Verdicts()
    s = ref["summary"]["WK"]
    row = rows[0] if rows else None
    if not v.premise(row is not None and set(row) == set(WK_ENDS)
                     and all(r["drop_t"] is not None for r in row.values()),
                     "an ending had no flow drop"):
        return v

    def one(rule, what, got, xs, late=0.0):
        lo, hi = _rng(xs)
        v.band(rule, what + " (s)", got, round(lo - TOL_S, 3),
               round(hi + late + TOL_S, 3), "the %d endings' %s..%s +/- %s%s"
               % (len(xs), lo, hi, TOL_S, ", and %s for the charger's page"
                  % late if late else ""))
    r, back = row["slow pull"], s["pull"]
    one("wk_fall", "a pull: on_plug falls after the flow drop", r["falls"][0]
        if r["falls"] else None, back["fall"])
    one("wk_silence", "a pull: 0x410 is silent for", r["silence_s"],
        back["silence_s"])
    one("wk_first", "a pull: 0x410 is back after the flow drop", r["first"],
        back["first"])
    v.need("wk_back", len(r["falls"]) == 2, "a pull: on_plug fell %d time(s), "
           "and the last 0x410 came %s s after the drop (the captures: twice)"
           % (len(r["falls"]), r["last"]))
    r = row["quick pull"]
    one("wk_stopped", "a quick pull: the last 0x410 after the flow drop",
        r["last"], back["stopped"])
    for end, there, seen, lost in (
            ("slow pull", 1, back["pilot_there"], back["slow_s"]),
            ("quick pull", 0, back["pilot_gone"], back["quick_s"])):
        got = row[end]["pilot"] or {"at_fall": None, "back": None, "lost_s": None}
        v.need("wk_pilot", got["at_fall"] == there and set(seen) == {got["back"]},
               "a %s: the pilot reads %s when the wake output falls, and the "
               "output comes back: %s (the captures with it at %d: back in %d of "
               "%d)" % (end, got["at_fall"], got["back"], there, sum(seen),
                        len(seen)))
        one("wk_lost", "a %s: evseConnected's loss to the pilot's" % end,
            got["lost_s"], lost)
    r = row["stop, plug in"]
    one("wk_plug_in", "a stop with the plug in: on_plug falls after the flow "
        "drop", r["falls"][0] if r["falls"] else None, s["plug_in"]["fall"])
    one("wk_plug_in", "a stop with the plug in: the last 0x410 after the flow "
        "drop", r["last"], s["plug_in"]["last"])
    r = row["stop, then the plug out"]
    one("wk_late_pull", "the plug out after the flow drop: on_plug falls after "
        "it", None if not r["falls"] else round(r["falls"][0] - r["out"], 3),
        s["late_pull"]["fall_after_out"], late=WK_PAGE_S)
    return v


def judge_pg(rows, ref):
    v = Verdicts()
    s = ref["summary"]["PG"]
    row = rows[0] if rows else None
    if not v.premise(row is not None and row["commands"]
                     and set(row["stops"]) == set(PG_STOPS),
                     "a session had no command, or not the stop it is for"):
        return v
    lo, hi = _rng(s["burst_frames"])
    got = ["%s x%d" % (c["command"], c["frames"]) for c in row["commands"]]
    v.need("pg_burst", all(lo <= c["frames"] <= hi for c in row["commands"]),
           "bursts %s, band %d..%d frames (the captures' %d bursts; provisional)"
           % (", ".join(got), lo, hi, len(s["burst_frames"])))
    whole = [c for c in row["commands"] if c["first_cyclic"] is not None]
    got = sorted({(c["then"], c["then_frames"]) for c in whole})
    v.need("pg_then", whole and all(list(x) in [list(y) for y in s["then"]]
                                    for x in got),
           "after a burst: %s (the captures: %s)"
           % (", ".join("%s x%s" % x for x in got),
              ", ".join("%s x%s" % tuple(x) for x in s["then"])))
    lo, hi = _rng(s["gap_s"])
    v.need("pg_restart", whole and all(c["first_cyclic"] in s["first_cyclic"]
                                       and lo <= c["gap_s"] <= hi for c in whole),
           "then the rotation from page %s, %s s after the last page 00 (the "
           "captures: %s, %s..%s s)"
           % (", ".join(sorted({c["first_cyclic"] for c in whole})),
              ", ".join(sorted({str(c["gap_s"]) for c in whole})),
              ", ".join(s["first_cyclic"]), lo, hi))
    for kind in PG_STOPS:
        r, k = row["stops"][kind], s["stops"][kind]
        pages = [p for p, _n in r["runs"]]
        seq = next((q for q in k["sequences"] if q["pages"] == pages), None)
        text = ", ".join("%s x%d" % tuple(x) for x in r["runs"])
        v.need("pg_pages", seq is not None, "%s: %s (the %d capture(s): %s)"
               % (kind, text[:400], k["stops"], "the same pages" if seq else
                  " or ".join(", ".join(q["pages"]) for q in k["sequences"])))
        out = [] if seq is None else [
            "%s x%d, not %d..%d" % (p, n, a, b)
            for (p, n), (a, b) in zip(r["runs"], seq["frames"]) if not a <= n <= b]
        v.need("pg_counts", not out, "%s: %s" % (kind, "; ".join(out) or (
            "no sequence to count" if seq is None
            else "every page's frames in the captures' min..max")))
        lo, hi = _rng(k["resend"])
        v.band("pg_resend", "%s: frames of the standing command right before "
               "the flow drop" % kind, r["resend"], lo, hi, "the captures' min..max")
        lo, hi = _rng(k["standby_s"])
        v.band("pg_standby", "%s: STAND_BY after the flow drop (s)" % kind,
               r["standby_s"], lo - FRAME_S, hi + FRAME_S,
               "the captures' %s..%s +/- %s" % (lo, hi, FRAME_S))
        v.rec.append("%s: no frame after the last one, for %s s (the captures: "
                     "%s..%s s)" % ((kind, r["silent_s"]) + _rng(k["silent_s"])))
    return v


def judge_cd(rows, ref):
    v = Verdicts()
    s = ref["summary"]["CD"]
    row = rows[0] if rows else None
    rose = [(r["capture"], r["rise_s"]) for r in s["runs"] if r["rise_s"] is not None]
    if not v.premise(row is not None and rose and len(row["runs"]) == len(s["runs"]),
                     "a stretch of the captures was not replayed"):
        return v
    got = list(zip(s["runs"], row["runs"]))
    lost = [r["capture"] for r, t in got if r["rise_s"] is not None and t is None]
    v.need("cd_rises", not lost, "the flag rises in %d of the %d stretches where "
           "the truck's did%s" % (len(rose) - len(lost), len(rose),
                                  "; not in " + ", ".join(lost) if lost else ""))
    lead = [round(r["rise_s"] - t, 1) for r, t in got if None not in (r["rise_s"], t)]
    lo, hi = CD_LEAD_S
    v.need("cd_lead", all(lo <= x <= hi for x in lead),
           "it rises before the truck's by %s s, band %s..%s (the approved rule's "
           "own; provisional)" % (", ".join("%s" % x for x in sorted(lead)), lo, hi))
    wrong = ["%s at %.0f s" % (r["capture"], t) for r, t in got
             if r["rise_s"] is None and t is not None]
    v.need("cd_none", not wrong, "it rises in %d of the %d stretches where the "
           "truck's did not%s" % (len(wrong), len(got) - len(rose),
                                  ": " + ", ".join(wrong) if wrong else ""))
    v.need("cd_stays", row["stays"], "it stays when the current is back: %s (the "
           "truck: %s)" % (row["stays"], "; ".join(
               "%s for %d s, up to %.1f A" % (n, x[0], x[1])
               for n, x in sorted(s["held"].items())) or "no such time"))
    v.need("cd_boot", row["boot"] == [1, 0], "before and after a loss of power it "
           "reads %s (the truck: %d falls, after a silence of %s s)"
           % (row["boot"], len(s["falls_s"]),
              "%s..%s" % _rng(s["falls_s"])))
    v.need("cd_open", not row["open"], "it rises at 0 A with the contactors open: "
           "%s (the truck: not in %.0f s)" % (row["open"], s["not_counted_s"]))
    v.need("cd_low_power", not row["low_power"], "it rises at 10 A in the VCM's Low "
           "Power: %s" % row["low_power"])
    v.need("cd_bus", row["bus"], "0x410 carries it, in every frame: %s" % row["bus"])
    v.rec.append("the captures: %d, with %d stretches below 3 A"
                 % (s["captures"], len(s["runs"])))
    return v


# --------------------------------------------------------------------------
# scenarios
# --------------------------------------------------------------------------

def _hold(h, setpoint_a, charger, loads):
    """The charger in Low Power at a constant setpoint, with the loads of hold
    h, on virtual time -> the currents after FH_RUN_S."""
    from vtrux_models import Clock, Frame, connect
    from vtrux_models import wire as P
    from vtrux_models.pack import Pack
    clock = Clock()
    ch, ld = charger(clock), loads(clock, p12_w=h["p12_w"])
    pack = Pack(clock, soc_pct=100.0)
    # the recorded voltage, not the model pack's
    ch.set_input("pack_v", h["pack_v"])
    ld.set_input("pack_v", h["pack_v"])
    connect(ch, "delivered_current_a", pack, "charger_current_a")
    connect(ld, "load_current_a", pack)

    def setpoint(amps):
        return P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, round(amps / P.UNIT))
    todo = [(0.0, P.enc_master(1, P.MODE_CHARGER)), (0.0, setpoint(19.0)),
            (5.0, P.enc_master(1, P.MODE_LOW_POWER)), (7.0, setpoint(setpoint_a))]
    port, bus = ch.ports["pt"], None
    while clock.now() < FH_RUN_S:
        t = clock.advance(0.1)
        while todo and t >= todo[0][0]:
            port.deliver(Frame(t, P.CMD_ID, todo.pop(0)[1], True))
        for m in (ch, ld, pack):
            m.step()
        ch.emit()
        for f in port.drain():
            if f.arb_id == 0x18FFD7C0:
                # negative while charging: the DBC's comment on the message
                bus = -P.decode(P.BEL, f.arb_id, f.data)["BELINV_hvBatteryCurrent"]
    return {"reported_a": ch.output("current"),
            "bus_a": None if bus is None else round(bus, 3),
            "delivered_a": ch.output("delivered_current_a"),
            "pack_a": pack.output("current_a")}


def scenario_fh(holds, charger=None, loads=None):
    """Every hold, and the parts truck's at a 0 A setpoint -> (rows, what)."""
    from vtrux_models.charger import Charger
    from vtrux_models.loads import Loads
    charger, loads = charger or Charger, loads or Loads
    row = {"holds": {n: _hold(h, h["setpoint_a"], charger, loads)
                     for n, h in holds.items()},
           "zero": _hold(holds[FH_PARTS], 0.0, charger, loads)}
    return [row], ("the charger and the loads alone, held at %d recorded "
                   "holds' setpoints for %.0f s" % (len(holds), FH_RUN_S))


def scenario_cp(tops):
    """The BMS alone, its SoC driven by hand -> (rows, what)."""
    from vtrux_models import Clock
    from vtrux_models import wire as P
    from vtrux_models.bms import BMS
    clock = Clock()
    bms = BMS(clock)
    for name, x in (("soc_pct", 50.0), ("vmax", 3.4), ("vmin", 3.35),
                    ("pack_v", 395.0), ("current_a", 10.0),
                    ("balancing_cnt", 0), ("temp_c", 22.0), ("hvil_line", 1),
                    ("bms_wake", 1)):
        bms.set_input(name, x)

    def amps(soc, vmax=CP_LEADERS_V[0]):
        bms.set_input("soc_pct", soc)
        bms.set_input("vmax", vmax)
        return bms.output("chg_max")
    curve = [[k / 100.0, amps(k / 100.0)] for k in range(9000, 10001)]
    row = landmarks(curve)
    row["a_at_100"] = curve[-1][1]
    for key, a in (("soc_at_3a", 3.0), ("soc_at_0a", 0.0)):
        row[key] = next((s for s, x in curve if x <= a), None)
    row["leader_diff_a"] = max(abs(x - amps(s, CP_LEADERS_V[1])) for s, x in curve)
    row["residuals"] = {
        n: max(((amps(s) - a, a, s) for s, a in c["rows"]), key=lambda r: abs(r[0]))
        for n, c in tops.items()}
    diffs = []
    for k in range(61):                 # 2 s past its wake, then 90..100 %
        clock.advance(0.1)
        want = amps(90.0 if k < 20 else 90.0 + (k - 20) * 0.25)
        bms.step()
        bms.emit()
        got = [P.decode(P.EPRI, 0x420, f.data)["bcm_chg_max"]
               for f in bms.ports["pt"].drain() if f.arb_id == 0x420]
        if k >= 20:
            diffs += [abs(x - want) for x in got]
    row["bus_diff_a"] = max(diffs) if len(diffs) >= 40 else float("inf")
    return [row], "the BMS alone, 90 to 100 % SoC"


def _ending(src):
    """The modelled truck in a charge at 50 % SoC, and a session that ends with
    shutdownSource src: at HV_STOP_S the charger leaves state 12 with it, or for
    a battery-led ending the BMS raises EPO -> when the flow bit dropped, and
    HVIL, EPO and the contactors after it, as the frames on the bus show them."""
    from vtrux_models import Clock, Frame
    from vtrux_models import wire as P
    from vtrux_models.fidelity import loop as _quiet  # noqa: F401  its log level
    from vtrux_models.truck import Truck
    clock, led = Clock(), str(src) == BATTERY_LED
    truck = Truck(clock, bms=dict(fault_at=HV_STOP_S, fault_kind="epo") if led
                  else None)
    truck.pack.set_input("charger_current_a", 0.0)
    truck.vcm.set_input("evse_wake", 1)
    status_t, started, drop_t = 0.0, False, None
    was, first = {}, {}

    def see(name, t, value, new):
        """The first time a value changes to one that new() accepts."""
        if was.get(name, value) != value and new(value):
            first.setdefault(name, t)
        was[name] = value
    while clock.now() < HV_RUN_S:
        t = clock.advance(0.01)
        if not started and t >= 1.0:
            started = True
            truck.vcm.charge_control.start()
        if t >= status_t:               # the Bel's mux-0 page, every 0.4 s
            status_t += 0.4
            # in a battery-led ending the charger follows the flow drop
            stopped = (t >= HV_STOP_S if not led else
                       drop_t is not None and t >= drop_t + 0.28)
            # the handle pull takes the plug out in the same frame
            plug = 0 if stopped and src == 11 else 1
            truck.deliver(Frame(t, 0x18FFD4C0, P.encode(P.BEL, 0x18FFD4C0, {
                "BELINV_state": P.CHG_STATE_FAULT if stopped
                else P.CHG_STATE_CHARGING,
                "BELINV_shutdownSource": src if stopped else 0,
                "BELINV_vehicleConnected": plug, "BELINV_evseConnected": plug,
            }, "BELINV_statusMultiplexer", 0), True))
        truck.step()
        truck.emit()
        for f in truck.drain():
            if f.arb_id == P.CMD_ID and P.page_key(f.data) == P.PAGE_MASTER:
                see("drop", f.t, P.dec_master(f.data)[0], lambda x: x == 0)
            elif f.arb_id == 0x410:
                d = P.decode(P.EPRI, 0x410, f.data)
                see("hvil", f.t, d["bcm_hvil_mon"], lambda x: x == 0)
                see("epo", f.t, d["bcm_epo"], lambda x: x == 1)
            elif f.arb_id == 0x440:
                # from closed to not: the steps of the closing are not an opening
                see("mainc", f.t, P.decode(P.EPRI, 0x440, f.data)
                    ["bcm_mainc_stat"] in (11, 12), lambda x: not x)
        drop_t = first.get("drop")
    return dict({"drop_t": drop_t}, **{
        k + "_s": None if None in (drop_t, first.get(k))
        else round(first[k] - drop_t, 3) for k in ("hvil", "epo", "mainc")})


def scenario_hv(ends):
    """One session for each shutdownSource -> (rows, what)."""
    return [{src: _ending(int(src)) for src in ends}], (
        "the modelled truck, and a session that ends at %.0f s with each of %d "
        "shutdownSources" % (HV_STOP_S, len(ends)))


def _pilot(pages, drop_t):
    """The charger's mux-0 pages [(t, {signal: value})] -> the pilot when the
    wake output had fallen after the flow drop, whether the output came back, and
    evseConnected's loss to the pilot's; None where the output did not fall with
    evseConnected lost."""
    def first(name, value, a=0.0):
        return next((t for t, d in pages if t > a and d[name] == value), None)
    out, fall = first("evse", 0), first("wake", 0, drop_t)
    if out is None or fall is None:
        return None
    lost = first("pilot", 0)
    return {"at_fall": dict(pages)[fall]["pilot"],
            "back": first("wake", 1, fall) is not None,
            "lost_s": None if lost is None else round(lost - out, 3)}


def _wake(event, out_after_s=None):
    """The whole loop at 50 % SoC, `event` at WK_AT_S, and with out_after_s the
    plug out that long after the flow drop -> on_plug's falls and 0x410's
    silence, last and first frame, from the flow drop on the bus, and the
    charger's pilot (_pilot)."""
    from vtrux_models import wire as P
    from vtrux_models.fidelity import loop as L
    lp = L.Loop(soc=50.0)
    lp.at(WK_AT_S, event)
    drop_t = out_t = None
    while lp.t < WK_AT_S + WK_AFTER_S:
        lp.step()
        if (out_after_s is not None and out_t is None
                and lp.charge_control.flow_off_t is not None
                and lp.t >= lp.charge_control.flow_off_t + out_after_s):
            out_t = lp.t
            lp.charger.unplug(out_t, 0.0)
    flow, bms, pages = None, [], []
    for t, i, data in lp.frames:
        if i == P.CMD_ID and P.page_key(data) == P.PAGE_MASTER:
            was, flow = flow, P.dec_master(data)[0]
            if was == 1 and flow == 0 and drop_t is None:
                drop_t = t
        elif i == 0x410:
            bms.append((t, P.decode(P.EPRI, 0x410, data)["bcm_on_plug"]))
        elif i == 0x18FFD4C0 and data[0] == 0:
            d = P.decode(P.BEL, i, data)
            pages.append((t, {"evse": d["BELINV_evseConnected"],
                              "pilot": d["BELINV_pilotControlSignal"],
                              "wake": d["BELINV_wakeOutput"]}))
    if drop_t is None:
        return {"drop_t": None}
    pairs = [(a, b) for a, b in zip(bms, bms[1:]) if b[0] > drop_t]
    gap = next(((a[0], b[0]) for a, b in pairs if b[0] - a[0] >= 0.3), None)
    last = bms[-1][0]
    return {"drop_t": drop_t,
            "falls": [round(b[0] - drop_t, 3) for a, b in pairs
                      if a[1] == 1 and b[1] == 0],
            "pilot": _pilot(pages, drop_t),
            "out": None if out_t is None else round(out_t - drop_t, 3),
            "silence_s": None if gap is None else round(gap[1] - gap[0], 3),
            "first": None if gap is None else round(gap[1] - drop_t, 3),
            "last": None if last > lp.t - 1.0 else round(last - drop_t, 3)}


def scenario_wk():
    """The four endings of WK_ENDS -> (rows, what)."""
    from vtrux_models.fidelity.parallel import pmap

    from vtrux_models.charger import PILOT_LOST_QUICK_S

    def pull(x):
        x.charger.unplug(x.t)

    def quick(x):
        x.charger.unplug(x.t, PILOT_LOST_QUICK_S)

    def stop(x):
        x.charger.inject_fault("inverter", x.t)
    todo = ((pull,), (quick,), (stop,), (stop, 1.0))
    got = pmap(lambda i: _wake(*todo[i]), len(todo))
    return [dict(zip(WK_ENDS, got))], (
        "four sessions at 50 %% SoC that end at %.0f s: %s"
        % (WK_AT_S, "; ".join(WK_ENDS)))


def scenario_pg(models):
    """The three sessions of PG_STOPS -> (rows, what)."""
    from vtrux_models.fidelity import loop as L
    from vtrux_models.fidelity.reference import stop_kind
    no_b1 = tuple(m for m in models if m != "B1")
    todo = ((dict(soc=50.0, models=models), EVENT_S,
             lambda x: x.charger.unplug(x.t)),
            (dict(soc=50.0, models=no_b1), PG_STOP_S,
             lambda x: x.charger.inject_fault("inverter", x.t)),
            (dict(soc=AC_SOC, evap=True, models=models), 1.0 + AC_PULL_S,
             lambda x: x.charger.unplug(x.t)))
    row = {"commands": [], "stops": {}}
    for kw, at, event in todo:
        lp = L.Loop(**kw)
        lp.at(at, event)
        m = SF.measure_all(lp.run(at + PG_AFTER_S))["page_runs"]
        row["commands"] += m["commands"]
        row["stops"].update({stop_kind(r): r for r in m["stops"]})
    return [row], ("a handle pull at %.0f s and a charger fault at %.0f s, both "
                   "in CHARGER mode at 50 %% SoC, and a handle pull out of the "
                   "hold of a start at %.0f %%" % (EVENT_S, PG_STOP_S, AC_SOC))


def _bms(amps, hvil=1):
    """The BMS alone, in a charge at `amps`, from the moment that its contactors have
    closed; or, with the HVIL line low, from CD_WAKE_S after its wake."""
    from vtrux_models import Clock
    from vtrux_models.bms import BMS
    from vtrux_models.fidelity import loop as _quiet  # noqa: F401  its log level
    bms = BMS(Clock())
    for name, x in (("soc_pct", 90.0), ("vmax", 3.4), ("vmin", 3.35),
                    ("pack_v", 395.0), ("current_a", amps),
                    ("balancing_cnt", 0), ("temp_c", 22.0), ("hvil_line", hvil),
                    ("bms_wake", 1)):
        bms.set_input(name, x)
    while not bms.contactors_closed and bms.clock.now() < CD_WAKE_S:
        _run(bms, 0.1, [])
    return bms


def _run(bms, s, frames=None):
    """The BMS on for s seconds; its frames go to `frames`."""
    for _ in range(round(s / 0.1)):
        bms.clock.advance(0.1)
        bms.step()
        if frames is not None:
            bms.emit()
            frames += bms.ports["pt"].drain()


def _replay(run):
    """The truck's current of one stretch, a second at a time, to a new BMS -> the
    time from the stretch's start at which its flag rose, or None. After the
    truck's rise the last current stays for CD_AFTER_S."""
    amps = [float(x) for x in run["a"].split()]
    if run["rise_s"] is not None:
        amps += amps[-1:] * round(CD_AFTER_S)
    bms = _bms(amps[0])
    t0 = bms.clock.now()
    for a in amps:
        bms.set_input("current_a", a)
        for _ in range(10):
            bms.clock.advance(0.1)
            bms.step()
            if bms.chg_done:
                return round(bms.clock.now() - t0, 1)
    return None


def scenario_cd(runs):
    """Every stretch of the captures, and five cases by hand -> (rows, what)."""
    from vtrux_models import Frame
    from vtrux_models import wire as P
    row = {"runs": [_replay(r) for r in runs]}
    # the charge current stops, comes back, and then the BMS loses its power
    bms, frames = _bms(0.0), []
    _run(bms, CD_CASE_S, frames)
    set_ = bms.chg_done
    bms.set_input("current_a", 15.0)
    _run(bms, CD_CASE_S, frames)
    row["stays"] = bool(set_ and bms.chg_done)
    said = [P.decode(P.EPRI, 0x410, f.data)["bcm_chg_done"]
            for f in frames if f.arb_id == 0x410]
    # 0 at first, then 1 and nothing else
    row["bus"] = sorted(said) == said and set(said) == {0, 1}
    before = bms.chg_done
    for level, s in ((0, 2.0), (1, 3.0)):
        bms.set_input("bms_wake", level)
        _run(bms, s)
    row["boot"] = [before, bms.chg_done]
    bms = _bms(0.0, hvil=0)
    _run(bms, CD_CASE_S)
    row["open"] = bool(bms.chg_done)
    bms = _bms(10.0)
    for _ in range(20):
        bms.ports["pt"].deliver(Frame(0.0, P.CMD_ID, P.enc_master(
            1, P.MODE_LOW_POWER), True))
    _run(bms, CD_CASE_S)
    row["low_power"] = bool(bms.chg_done)
    return [row], ("the BMS alone, with the truck's current in %d stretches of a "
                   "charge, and by hand" % len(runs))


def full_charge_holds(charger=None, loads=None):
    """FH for a harness, before it judges a product against these models
    (charge-interposer spec 9, P3a) -> (ok, why). `charger` and `loads`
    replace the model classes, so that a harness can show that a wrong model
    stops it. A records.json that is not its pin is not ok."""
    from vtrux_models.fidelity import records
    ref, probs = records.load()
    if probs:
        return False, "REFUSED -- %s" % "; ".join(probs)
    rows, _what = scenario_fh(ref["FH"]["holds"], charger, loads)
    v = judge_fh(rows, {"summary": ref})
    bad = v.void + v.fail
    return not bad, "; ".join(bad or v.ok)


def scenario(beh, models=None):
    """Run behaviour beh's scenario with the given spec 12 "9.1" models on
    (default: all of them, the whole modelled truck) -> (measured rows,
    what the run did)."""
    from vtrux_models.fidelity import check_events as CE
    if beh in ("ER", "EC", "DP", "CE", "BP", "BC"):
        return getattr(CE, "scenario_" + beh.lower())()
    if beh in ("FH", "CP", "HV", "CD", "PK"):
        from vtrux_models.fidelity import records
        ref, probs = records.load()
        if probs:
            raise RuntimeError("; ".join(probs))
        return {"FH": lambda: scenario_fh(ref["FH"]["holds"]),
                "CP": lambda: scenario_cp(ref["CP"]["tops"]),
                "HV": lambda: scenario_hv(ref["HV"]["endings_s"]),
                "CD": lambda: scenario_cd(ref["CD"]["runs"]),
                "PK": lambda: CE.scenario_pk(ref["PK"]["holds"])}[beh]()
    if beh == "WK":
        return scenario_wk()
    from vtrux_models.fidelity import loop as L
    models = L.MODELS if models is None else models
    on = "models %s" % ("+".join(models) if models else "none")
    if beh == "PG":
        return scenario_pg(models)
    if beh in ("B1", "B2a"):
        lp = L.Loop(soc=50.0, models=models)
        fr = lp.run(200.0 if beh == "B1" else 30.0)
        what = "a session start at 50 %% SoC, %.0f s, %s" % (lp.t, on)
    elif beh == "B2b":
        lp = L.Loop(soc=50.0, models=models)
        lp.at(EVENT_S, lambda x: x.charger.unplug(x.t))
        fr = lp.run(EVENT_S + 20.0)
        what = ("two sessions at 50 %% SoC, the handle pulled at %.0f s, slow "
                "and quick, %s" % (EVENT_S, on))
    elif beh == "B3":
        lp = L.Loop(soc=79.9, evap=True, models=models)
        while lp.charge_control.complete_t is None and lp.t < LP_WAIT_S:
            lp.step()
        end = (lp.charge_control.complete_t or lp.t) + HOLD_RUN_S
        fr = lp.run(end)
        what = ("an evap session from 79.9 %% SoC, the cutoff's Low Power at "
                "%s, run to %.0f s, %s"
                % ("%.1f s" % lp.charge_control.complete_t if lp.charge_control.complete_t
                   else "never", end, on))
    elif beh == "AC":
        lp = L.Loop(soc=AC_SOC, evap=True, models=models)
        pull = lp.vcm_start_s + AC_PULL_S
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
    if beh == "B2b" and rows:
        from vtrux_models.charger import PILOT_LOST_QUICK_S
        lp = L.Loop(soc=50.0, models=models)
        lp.at(EVENT_S, lambda x: x.charger.unplug(x.t, PILOT_LOST_QUICK_S))
        quick = SF.measure_all(lp.run(EVENT_S + 20.0))[key]
        rows = [dict(rows[0], quick=quick[0])] + rows[1:]
    if beh == "B3" and lp.charge_control.complete_t is not None:
        # the cutoff's hold, not B1's start-up transient (also a Low Power)
        rows = [r for r in rows if r["lp_t"] >= lp.charge_control.complete_t - 0.1]
    return rows, what


def _event_judge(name):
    """check_events.py's judge. It reads this module, so it is not imported before
    it is asked for."""
    def f(rows, ref):
        from vtrux_models.fidelity import check_events
        return getattr(check_events, name)(rows, ref)
    return f


EVENT_CHECKS = ("ER", "EC", "DP", "CE", "BP", "BC", "PK")
JUDGES = {"B1": judge_b1, "B2a": judge_b2a, "B2b": judge_b2b,
          "B3": judge_b3, "AC": judge_ac, "FH": judge_fh, "CP": judge_cp,
          "HV": judge_hv, "WK": judge_wk, "PG": judge_pg, "CD": judge_cd,
          **{b: _event_judge("judge_" + b.lower()) for b in EVENT_CHECKS}}
NAMES = {"B1": "fid-startup-transient", "B2a": "fid-stale-soc",
         "B2b": "fid-bms-reset", "B3": "fid-hold-dither",
         "AC": "fid-above-ceiling-start", "FH": "fid-full-charge-holds",
         "CP": "fid-charge-permission", "HV": "fid-hvil-timing",
         "WK": "fid-wake-line", "PG": "fid-vcm-pages",
         "CD": "fid-charge-done", "ER": "fid-vcm-reaction",
         "EC": "fid-evap-ceiling", "DP": "fid-charger-dips",
         "CE": "fid-charger-endings", "BP": "fid-bms-periods",
         "BC": "fid-bms-closing",
         "PK": "fid-weakest-cell"}
SPEC = {"FH": "spec 9 P3a", "CP": "P3, 2026-10-10", "HV": "spec 6", "WK": "spec 6, 7",
        "PG": "spec 7", "CD": "spec 7", "ER": "spec 9", "EC": "spec 9", "DP": "spec 9",
        "CE": "spec 9", "BP": "spec 6", "BC": "spec 3",
        "PK": "spec 9"}    # the rest: spec 12 9.1
KIND = {"B1": "spec 3 bands", "FH": "spec 9 bands"}


def load_ref():
    """Every model's reference and records, each checked against its pin ->
    (reference, problems)."""
    from vtrux_models.fidelity import records, reference
    ref, probs = reference.load_reference()
    recs, more = records.load()
    if probs or more:
        return None, probs + more
    ref["summary"].update(recs)
    return ref, []


def report(beh, v, what):
    """Print the verdict lines -> exit code."""
    name = NAMES[beh]
    print("%s (%s, %s): %s" % (name, SPEC.get(beh, "spec 12 9.1"), beh, what))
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
    kind = KIND.get(beh, "provisional bands")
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
    if models is not None and beh in ("FH", "CP", "HV", "WK", "CD") + EVENT_CHECKS:
        print("usage: %s has no --models" % beh)
        return 2
    rows, what = scenario(beh, models)
    return report(beh, JUDGES[beh](rows, ref), what)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
