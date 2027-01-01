"""The truck's figures that the checks FH, CP, HV, WK, CD, BP, BC, ER, EC, DP, CE and
PK read: the top of a charge, the end of a session, when the BMS calls a charge done,
how often it sends, how it closes the contactors, and what the VCM, the charger and the
cells did at the events of a charge.

They come from extracts of the truck's logged data that are in reverse-it (made
from InfluxDB; those of WK, CD, BP, BC, ER, EC, DP, CE and PK from the log archive), so
they are apart from reference.py's:

  loads/records.json   FH: the settled part of each full-charge hold: the
                       setpoint, the 12 V load, the pack voltage and the pack
                       current's 10th and 90th percentile
  bms/records.json     CP: bcm_chg_max against the SoC in each of the four
                       charges that reached 100 % SoC
                       HV: when HVIL opened, EPO came and the contactors left
                       their closed state after the VCM's flow drop, in each
                       session ending, by the charger's shutdownSource
                       WK: when the wake line fell and came back in those
                       endings, and when the BMS was silent
                       CD: the pack current around the BMS's charge-done flag,
                       in every stretch of a charge with little current
                       BP: events.bms_figures() of every pinned charge
                       BC: events.closing_figures() of every wake at a plug-in and
                       after a handle pull in the archive
  vcm/charge_records.json  VCM: events.vcm_figures() of every pinned charge (ER
                       and EC)
  charger/records.json CHG: events.charger_figures() of them (DP and CE)
  pack/records.json    PK: the current and the weakest cell of two long holds

<model>/pins.json holds, under "records", the sha256 of the model's
records.json and of each extract it is made from. An extract that is missing
or is not its pin is refused.

The holds' figures are made as reverse-it's p3a_calibration.py made them for
the fit (phases holds and fit3, 2026-10-10): the 60 s windows from SETTLE_S
after the Low Power on, with chg_max at 0 A, less than 5 A and a SoC of 99.5 %
or more; and the median of the 5-minute rows' median setpoint from SETTLE_S on.

    python3.13 -B records.py --check     # make them again, compare (fid-records)
    python3.13 -B records.py --write     # make them, write every file

Exit 0 the same (or written), 1 a figure differs, 2 refused.
"""

import argparse
import calendar
import json
import os
import re
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models.fidelity import events as EV              # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402

ARTIFACTS = "projects/vtrux/notes/artifacts/"
WINDOWS = ARTIFACTS + "hold_load_fit_windows.json"
SETPOINTS = ARTIFACTS + "interposer-review-2026-09-22/vcu_hold_character.txt"
TOPS = ARTIFACTS + "partstruck_top_of_charge_p2.txt"
ENDINGS = ARTIFACTS + "interposer-review-2026-09-22/handle_pull_sequence.txt"
WAKES = ARTIFACTS + "interposer-firmware/bms_wake_records.json"
DONE = ARTIFACTS + "interposer-firmware/chg_done_records.json"
CLOSING = ARTIFACTS + "interposer-firmware/bms_closing_records.json"
TIMING = ARTIFACTS + "interposer-firmware/bms_frame_records.json"
EVENTS = ARTIFACTS + "interposer-firmware/charge_events_records.json"
CELLS = ARTIFACTS + "interposer-firmware/hold_cells_records.json"
SOURCES = {"loads": (WINDOWS, SETPOINTS), "bms": (TOPS, ENDINGS, WAKES, DONE, TIMING,
                                     CLOSING),
           "vcm/charge": (EVENTS,), "charger": (EVENTS,), "pack": (CELLS,)}

SETTLE_S = 20 * 60
KNEE_V = (3.48, 3.52, 3.56, 3.58)   # PK: the steps of the weakest cell's voltage
KNEE_FROM_V = 3.52       # PK: a hold counts if its cell was below this ...
TAPERED_A = 1.0          # PK: ... once the current was below this
BOOT_MAX_S = 5.0         # CD: a boot follows a silence of 0.8 to 1.0 s
AFTER_STANDBY = "14"     # HV: the shutdownSource after the VCM's STAND_BY, no cause
# switched off by a mutant in test_fidelity.py, which must then fail
RULES = {"source_pin": True, "settled": True, "precharge": True,
         "once": True, "charges_only": True, "boots": True,
         "tapered": True, "cause": True}


def path_of(model):
    return os.path.join(REF.MODELS_DIR, *REF.data_file(model, "records.json").split("/"))


def read_sources(model, root, pins):
    """{source: its text}, each file's bytes checked against its pin."""
    out = {}
    for rel in SOURCES[model]:
        p = os.path.join(root, *rel.split("/"))
        if not os.path.isfile(p):
            raise REF.Refused("%s is missing" % rel)
        if RULES["source_pin"] and REF.sha256_file(p) != pins.get(rel):
            raise REF.Refused("%s is not its pin (%s)"
                              % (rel, REF.data_file(model, "pins.json")))
        with open(p, encoding="utf-8") as f:
            out[rel] = f.read()
    return out


# --------------------------------------------------------------------------
# FH: the settled holds
# --------------------------------------------------------------------------

def quantile(xs, f):
    """The value at rank f, by the nearest rank, as p3a_calibration.py."""
    xs = sorted(xs)
    return xs[min(len(xs) - 1, max(0, int(round(f * (len(xs) - 1)))))]


def hold_rows(text):
    """vcu_hold_character.txt -> {capture: (Low Power's epoch s, [(minute,
    median setpoint)])}."""
    out, name = {}, None
    for line in text.splitlines():
        m = re.match(r"== (\S+)", line)
        if m:
            name = m.group(1)
            out[name] = [None, []]
            continue
        m = re.match(r"\s+LOW POWER stretch from (\S+ \S+) UTC", line)
        if m and name:
            out[name][0] = calendar.timegm(
                time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        m = re.match(r"\s+(\d+) \|\s+([\d.]+)/", line)
        if m and name:
            out[name][1].append((int(m.group(1)), float(m.group(2))))
    return out


def settled_holds(windows, setpoints):
    """-> {capture: the settled hold's figures}, and the captures with no
    settled part."""
    settle = SETTLE_S if RULES["settled"] else 0
    holds, without = {}, []
    for name, (t0, rows) in sorted(hold_rows(setpoints).items()):
        w = [x for x in windows.get(name, [])
             if t0 is not None and x["t"] >= t0 + settle
             and x.get("chgmax") == 0 and x["idc"] < 5 and x["soc"] >= 99.5]
        sps = [a for minute, a in rows if minute * 60 >= settle]
        if not w or not sps:
            without.append(name)
            continue
        ib = [x["ibat"] for x in w]
        holds[name] = {
            "windows": len(w),
            "setpoint_a": round(statistics.median(sps), 2),
            "p12_w": round(statistics.median(x["p12"] for x in w)),
            "pack_v": round(statistics.median(x["vdc"] for x in w), 1),
            "ibat_p10_a": round(quantile(ib, 0.1), 3),
            "ibat_p90_a": round(quantile(ib, 0.9), 3)}
    return holds, without


# --------------------------------------------------------------------------
# CP: the four tops of charge
# --------------------------------------------------------------------------

def tops_of_charge(text):
    """partstruck_top_of_charge_p2.txt -> {capture: {"rows": [[SoC %,
    chg_max A]] a minute apart to the first 3.0 A, "soc_at_3a", "soc_at_0a"}}.
    The rows from before the contactors closed read 0 A and are left out."""
    out, one = {}, None
    for line in text.splitlines():
        m = re.match(r"(\S+)\s+\(\d+ s stored\)", line)
        if m:
            one = out[m.group(1)] = {"rows": []}
            continue
        m = re.search(r"chgmax=\s*([\d.]+) soc=\s*([\d.]+)", line)
        if not m or one is None:
            continue
        amps, soc = float(m.group(1)), float(m.group(2))
        tag = line.split()[0]
        if tag == "<=3.0":
            one["soc_at_3a"] = soc
        elif tag == "=0":
            one["soc_at_0a"] = soc
        elif tag == "t=" and (amps > 0 or not RULES["precharge"]):
            one["rows"].append([soc, amps])
    return out


# --------------------------------------------------------------------------
# HV: the session endings
# --------------------------------------------------------------------------

def session_endings(text):
    """handle_pull_sequence.txt -> {shutdownSource: [[HVIL 1->0, EPO 0->1, the
    contactors out of 11 and 12], ...]}, in s after the flow drop, sorted, the
    source as a string. A row that is there twice is
    one ending, read from a capture and from its own chunk. The ends of an
    export are left out, and so is the row with source 14. The charger shows 14 only
    after the VCM's STAND_BY, so it is not the cause: that row is a start that failed,
    with source 0, which is not modelled (user, 2026-12-31)."""
    out, seen = {}, set()
    for line in text.splitlines():
        m = re.match(r"\S+\s+([A-Z_]+)\s+[\d.]+ \|[^|]+\|([^|]+)\|\s*(\d+)\s*$",
                     line)
        if not m or (line in seen and RULES["once"]):
            continue
        seen.add(line)
        if m.group(1).startswith("EXPOR") and RULES["charges_only"]:
            continue
        if m.group(3) == AFTER_STANDBY and RULES["cause"]:
            continue
        three = m.group(2).split()
        if "-" not in three:
            # + 0.0: the text's -0.00 is 0.0
            out.setdefault(m.group(3), []).append([float(x) + 0.0 for x in three])
    return {src: sorted(xs) for src, xs in out.items()}


# --------------------------------------------------------------------------
# WK: the wake line at the session endings
# --------------------------------------------------------------------------

def wake_endings(endings):
    """bms_wake_records.json -> the figures of the three kinds of ending, in s:

      pull       the plug out, then the flow drop: `fall` the line low, `back`
                 it reported high again, `silence_s` how long the BMS sent
                 nothing, `first` its first frame after that, `stopped` its last
                 frame where the line did not come back. `pilot_there` and
                 `pilot_gone`, by the control pilot when the charger's wake
                 output fell: for each pull whether that output came back.
                 `slow_s` and `quick_s`: evseConnected's loss to the pilot's, in
                 the pulls where it did and where it did not
      plug_in    the plug left in: `fall`, and `last` the BMS's last frame
      late_pull  the plug out after the flow drop: `fall_after_out`

    A pull's figures count from the flow drop. The one bounce of the line that
    was shorter than the BMS's hold-up (debuglog_M6) is apart, as `bounce`."""
    kinds = {"pull": {k: [] for k in ("fall", "back", "silence_s", "first",
                                      "stopped", "pilot_there", "pilot_gone",
                                      "slow_s", "quick_s")},
             "plug_in": {"fall": [], "last": []},
             "late_pull": {"fall_after_out": []}, "bounce": []}
    seen = []
    for e in endings:
        if e in seen and RULES["once"]:
            continue
        seen.append(e)
        falls = [t for t, v in e["on_plug"] if v == 0]
        backs = [t for t, v in e["on_plug"] if v == 1]
        if not falls:
            continue
        if e["source"] == 11:
            pull = kinds["pull"]
            pull["fall"].append(falls[0])
            p = e["pilot"]
            pull["pilot_there" if p["at_fall"] else "pilot_gone"].append(p["back"])
            if p["lost_s"] is not None:
                pull["slow_s" if p["back"] else "quick_s"].append(p["lost_s"])
            if e["silences"]:
                t, n = e["silences"][0]
                pull["back"].append(backs[0])
                pull["silence_s"].append(n)
                pull["first"].append(round(t + n, 3))
            elif backs:
                kinds["bounce"].append(round(backs[0] - falls[0], 3))
            else:
                pull["stopped"].append(e["last"])
        elif e["plug_out"] is not None:
            kinds["late_pull"]["fall_after_out"].append(
                round(falls[0] - e["plug_out"], 3))
        else:
            kinds["plug_in"]["fall"].append(falls[0])
            kinds["plug_in"]["last"].append(e["last"])
    return {k: sorted(v) if isinstance(v, list) else
            {n: sorted(xs) for n, xs in v.items()} for k, v in kinds.items()}


# --------------------------------------------------------------------------
# CD: the charge-done flag against the pack current
# --------------------------------------------------------------------------

def charge_done(rows):
    """chg_done_records.json -> the figures of every capture together:

      runs   each stretch of a charge with the flag at 0 and little current: its
             capture, `rise_s` when the flag rose, in s from its start, or null,
             and `a`, the mean current of each second, in A, as one text. One that
             is listed twice counts once (debuglog_M3.log holds its data twice)
      held   {capture: [s, A]}: how long the flag stayed at 1 with the 5 s mean
             of the current at 1.25 A or more, and the highest mean
      falls_s  each 1 -> 0 of the flag with Ready off in its first frame: the BMS's
             silence right before it, in s. One of BOOT_MAX_S or more is a pause of
             the log, which does not show the BMS's own, and is left out
      not_counted_s  the longest time below 1.25 A with the flag at 0 and the
             contactors not closed for charging"""
    runs = []
    for r in rows:
        for x in r.get("runs", ()):
            one = {"capture": r["capture"], "rise_s": x["rise_s"],
                   "a": " ".join("%.2f" % a for a in x["a"])}
            if one not in runs or not RULES["once"]:
                runs.append(one)
    return {"captures": len(rows),
            "runs": runs,
            "held": {r["capture"]: r["held"] for r in rows if r.get("held")},
            "falls_s": sorted(s for r in rows for s, ready in r.get("falls", ())
                              if not ready and (s < BOOT_MAX_S or not RULES["boots"])),
            "not_counted_s": max(r.get("not_counted", 0.0) for r in rows)}


# --------------------------------------------------------------------------
# PK: the weakest cell in a long hold
# --------------------------------------------------------------------------

def weakest_cell(rows):
    """hold_cells_records.json -> {capture: {"vmax0", "a", "vmin"}}: the minutes of
    a hold from the one after the taper (the current below TAPERED_A and the weakest
    cell past its lowest) to the one where that cell is at the last of KNEE_V. A hold
    whose cell was at KNEE_FROM_V or above by then is left out: it was full already.
    The current in A and the voltage in V, as one text each."""
    out = {}
    for r in rows:
        v, a = r["vmin"], r["a"]
        low = v.index(min(v))
        i = next((k for k in range(low, len(v))
                  if (a[k] < TAPERED_A or not RULES["tapered"])
                  and v[k] >= KNEE_V[0] - 0.005), None)
        j = next((k for k in range(low, len(v)) if v[k] >= KNEE_V[-1]), None)
        if None in (i, j) or v[i] >= KNEE_FROM_V or j <= i:
            continue
        out[r["capture"]] = {"vmax0": round(r["vmax"][i], 4),
                             "a": " ".join("%.3f" % x for x in a[i:j + 2]),
                             "vmin": " ".join("%.4f" % x for x in v[i:j + 2])}
    return out


# --------------------------------------------------------------------------

def make(model, texts):
    """The model's records.json, from its sources' text."""
    if model == "loads":
        holds, without = settled_holds(json.loads(texts[WINDOWS]),
                                       texts[SETPOINTS])
        body = {"FH": {"settle_s": SETTLE_S, "holds": holds,
                       "not_settled": without}}
    elif model == "vcm/charge":
        rows = json.loads(texts[EVENTS])
        body = {"VCM": dict(EV.vcm_figures(rows), captures=len(rows))}
    elif model == "charger":
        rows = json.loads(texts[EVENTS])
        body = {"CHG": dict(EV.charger_figures(rows), captures=len(rows))}
    elif model == "pack":
        body = {"PK": {"holds": weakest_cell(json.loads(texts[CELLS]))}}
    else:
        rows = json.loads(texts[CLOSING])
        body = {"BC": dict(
                    EV.closing_figures([r["wake"] for r in rows if "wake" in r]),
                    chgc_off_s=sorted(r["chgc_off_s"] for r in rows
                                      if r["kind"] == "ending")),
                "CP": {"tops": tops_of_charge(texts[TOPS])},
                "HV": {"endings_s": session_endings(texts[ENDINGS])},
                "WK": wake_endings(json.loads(texts[WAKES])),
                "CD": charge_done(json.loads(texts[DONE])),
                "BP": dict(EV.bms_figures(json.loads(texts[TIMING])),
                           captures=len(json.loads(texts[TIMING])))}
    return {"what": "the truck's figures for the %s check%s "
                    "(vtrux_models.fidelity.records)"
                    % (" and ".join(sorted(body)), "s" if len(body) > 1 else ""),
            "summary": body}


def check_json(model, path=None):
    """The committed records.json against its pin -> problems."""
    path = path or path_of(model)
    want = REF.load_pins(model).get("records", {}).get("sha256")
    if not os.path.isfile(path):
        return ["%s is missing" % path]
    got = REF.sha256_file(path)
    if got != want:
        return ["%s's records.json sha256 %s, pinned %s (%s)"
                % (model, got[:16], (want or "-")[:16],
                   REF.data_file(model, "pins.json"))]
    return []


def load():
    """Both files' figures by behaviour, each checked against its pin first
    -> ({behaviour: figures}, problems)."""
    out, probs = {}, []
    for model in SOURCES:
        p = check_json(model)
        probs += p
        if not p:
            with open(path_of(model), encoding="utf-8") as f:
                out.update(json.load(f)["summary"])
    return out, probs


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    act = ap.add_mutually_exclusive_group(required=True)
    act.add_argument("--check", action="store_true",
                     help="make them again and compare with every records.json")
    act.add_argument("--write", action="store_true",
                     help="make them and write every records.json")
    a = ap.parse_args()
    root = os.environ.get("REVERSE_IT_DIR", "").strip()
    bad = 0
    try:
        if not root:
            raise REF.Refused("REVERSE_IT_DIR is not set")
        for model in SOURCES:
            pins = REF.load_pins(model).get("records", {}).get("sources", {})
            new = json.loads(REF.dumps(make(model, read_sources(model, root,
                                                                pins))))
            if a.write:
                with open(path_of(model), "w", encoding="utf-8",
                          newline="\n") as f:
                    f.write(REF.dumps(new))
                print("wrote %s (sha256 %s); pin it in %s"
                      % (path_of(model), REF.sha256_file(path_of(model)),
                         REF.data_file(model, "pins.json")))
                continue
            d = check_json(model)
            if not d:
                with open(path_of(model), encoding="utf-8") as f:
                    d = REF.diff(json.load(f), new)
            print("%s  %s: %d source(s), %d figure(s) differ"
                  % ("FAIL" if d else "ok  ", model, len(SOURCES[model]), len(d)))
            for x in d[:40]:
                print("        " + x)
            bad += len(d)
    except REF.Refused as e:
        print("REFUSED -- %s" % e)
        return 2
    if a.check:
        print("RESULT: fid-records %s: %d figure(s) differ from the pinned "
              "records" % ("FAIL" if bad else "PASS", bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
