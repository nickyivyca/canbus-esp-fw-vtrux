"""Spec 12 "9.1": the reference figures the simulator fidelity checks read.

Reads the pinned real captures, measures each with sim_fidelity.py (the same
functions the m-fidelity checks run on the simulators' frames) and writes
sim_fidelity_ref.json beside this file: figures and dwell lists only, no
frames and no identifiers. The charge-interposer reviewer's acceptance of
the 9.1 design, 2026-12-08, step (1).

Each raw capture is named by its path under the old projects/vtrux/logs/
(the pins' keys) and read where paths.locate_log finds it: by its base name
in the flat CANLogs/VtruxLogs first, else at that old path (the charge-
interposer reviewer's batch 2026-12-17 (1)); the output says how many came
from each place.

Before it parses a capture, it checks each raw file's sha256 against
capture_pins.FIDELITY_PINS and refuses on a mismatch or a missing pin: the
pins are held in the repo, apart from the data (capture_pins.py's rule).
The json's own sha256 is pinned there too, and --check re-extracts and
compares figure by figure (check fid-reference).

Each capture is filtered to the charge-control ids with reverse-it's
charge_cmd_filter.sh (as regress.py does) into a scratch run folder, its
chunks in START DATE header order, and its powertrain bus is chosen by
content (replay.detect_pt_bus_why: one channel with at least 5 anchors, or
refused).

    python3.13 -B sim_fidelity_ref.py              # extract, write the json
    python3.13 -B sim_fidelity_ref.py --check      # re-extract, compare
    python3.13 -B sim_fidelity_ref.py --print-pins # raw sha256s, to pin

Run on madhouse-debian in build.slice (about 10 GB of captures).
"""

import argparse
import json
import multiprocessing as mp
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import capture_pins                                         # noqa: E402
import paths                                                # noqa: E402
import replay                                               # noqa: E402
import scratch_dir                                          # noqa: E402
import sim_fidelity as SF                                   # noqa: E402

REF_JSON = os.path.join(HERE, "sim_fidelity_ref.json")
# switched off by a mutant in sim_fidelity_test.py, which must then fail
RULES = {"pin_check": True, "find_log": True}
STARTUP_MAX_S = 10.0     # a Low Power this soon after a start is a start-up one

# name -> (raw files under logs/, behaviours it is a reference for). Sources:
# B1 evap_gate_evidence.txt (2-3 s / 63-72 s rows); B2a evap80, chargeagain3
# and chargingafterturning (soc_wake_transient_scan.json); B2b
# termination_ordering_raw.txt (partstruck, charge_M0_T59) and evap80
# (no reset in 95 s); B3 evap80 and truk1log_M0+M1 (the reviewer's Q5,
# checked 2026-12-08: truk1log_hold_dither.txt); B4 the source-3 captures
# of charger_fault_flag_timing.txt Phase 2.
CAPTURES = {
    "partstruck": (["big-logs/vtrux_partstruck_charge.log"], ("B1", "B2a", "B2b")),
    "evap80": (["vtruxchargeafterexportchargetest-80pctcv.log"], ("B2a", "B2b", "B3")),
    "truk1log": (["truk1log_M0_T0.log"] + ["truk1log_M1_T%d.log" % i
                                           for i in range(19)], ("B3",)),
    "chargeagain3": (["unidentified-bus/vtrux_partstruck_chargeagain3.log"], ("B2a",)),
    "chargingafterturning": (["chargingafterturningaroundandnotusingextension.log"],
                             ("B1", "B2a", "B4")),
    "rainychargedebug3": (["rainychargedebug3.log"], ("B1", "B4")),
    "full-charge-then-fail": (["full-charge-then-fail.log"], ("B1",)),
    "evaplogattempt2": (["vtruxchargeafterevaplogattempt2.log"], ("B1",)),
    "scottsvalley2-16a": (["vtruxchargeafterscottsvalley2-16asetpoint.log"], ("B1", "B4")),
    "megearevse2": (["vtruxchargemegearevse2.log"], ("B1",)),
    "debuglog_M3": (["debuglog_M3.log"], ("B1",)),
    "charge_M0_T59": (["after-battery-swap-charges/charge_M0_T59.log"], ("B2b",)),
    "rainychargedebug": (["rainychargedebug.log"], ("B4",)),
    "rainychargedebug4": (["rainychargedebug4.log"], ("B4",)),
    "afterucscexport": (["vtruxchargeafterafterucscexport.log"], ("B4",)),
    "afterucscexport2": (["vtruxchargeafterafterucscexport2.log"], ("B4",)),
    "overheattest-16a": (["vtruxchargeafteroverheattest-16asetpoint.log"], ("B4",)),
    "overheattest-32a": (["vtruxchargeafteroverheattest-32asetpoint.log"], ("B4",)),
    "scottsvalley": (["vtruxchargeafterscottsvalley.log"], ("B4",)),
    "ucsc": (["vtruxchargeafterucsc.log"], ("B4",)),
    "ucsc2": (["vtruxchargeafterucsc2.log"], ("B4",)),
}


class Refused(Exception):
    pass


def sha256_file(path):
    return capture_pins.sha256_file(path)


def default_places():
    """(CANLogs folder, old logs/ folder), as paths.locate_log takes them."""
    return (paths.canlogs(), paths.logs())


def raw_path(rel, places):
    """(path, place) of a raw capture named by its path under the old logs/:
    paths.locate_log, CANLogs by base name first (the charge-interposer
    reviewer's batch 2026-12-17 (1)). PathsError if in neither place."""
    if RULES["find_log"]:
        return paths.locate_log(rel, places)
    p = os.path.join(places[1] or "", rel)      # the old way: old folder only
    if not os.path.isfile(p):
        raise paths.PathsError("capture %s is in neither place: %s" % (rel, p))
    return p, paths.LOG_OLD


def places_of(names, places):
    """The place of each raw file of the named captures, for the output."""
    out = []
    for name in names:
        for rel in CAPTURES[name][0]:
            try:
                out.append(raw_path(rel, places)[1])
            except paths.PathsError:
                pass
    return out


def check_pins(names, places, pins):
    """Each raw file of each named capture against its pin -> problems.
    `places`: (CANLogs folder, old logs/ folder), either None."""
    probs = []
    for name in names:
        for rel in CAPTURES[name][0]:
            want = pins.get(rel)
            if want is None:
                probs.append("%s: %s has no pin in capture_pins.FIDELITY_PINS "
                             "(spec 9.1)" % (name, rel))
                continue
            try:
                p = raw_path(rel, places)[0]
            except paths.PathsError as e:
                probs.append("%s: %s is missing (%s)" % (name, rel, e))
            else:
                got = sha256_file(p)
                if got != want:
                    probs.append("%s: %s sha256 %s, pinned %s -- a capture "
                                 "changed (spec 9.1)" % (name, rel, got[:16],
                                                         want[:16]))
    return probs


def _header_key(p):
    with open(p, errors="replace") as f:
        for line in f:
            if line.startswith("***START DATE"):
                m = re.search(r"TIME (\d+):(\d+):(\d+) (\d+):(\d+):(\d+)", line)
                if m:
                    d, mo, y, H, Mi, S = map(int, m.groups())
                    return (y, mo, d, H, Mi, S)
            if not line.startswith("***"):
                break
    return (9999,)


def frames_of(name, places, work):
    """The capture's powertrain frames (t, arb, data) and the bus line."""
    files = sorted((raw_path(r, places)[0] for r in CAPTURES[name][0]),
                   key=_header_key)
    filt = os.path.join(work, "filt_%s.log" % name)
    sh = os.path.join(paths.artifacts(), "charge_cmd_filter.sh")
    subprocess.run(["bash", sh, filt] + files, check=True,
                   stdout=subprocess.DEVNULL)
    try:
        bus, why = replay.detect_pt_bus_why(filt)
    except replay.BusUnresolved as e:
        raise Refused("%s: %s" % (name, e))
    return ((t, a, d) for t, a, _e, d in replay.iter_pt(filt, bus, SF.IDS)), why


def extract_one(args):
    name, logs, work = args
    frames, why = frames_of(name, logs, work)
    out = SF.measure_all(frames)
    out["bus"] = why
    out["files"] = list(CAPTURES[name][0])
    out["for"] = list(CAPTURES[name][1])
    return name, out


def summarise(caps):
    """The figures per behaviour, from the captures named for it, and the
    counts the reviewer asked for (start-up transients, wakes)."""
    def rows(beh, measure):
        return [(n, r) for n, c in sorted(caps.items()) if beh in c["for"]
                for r in c[measure]]
    s = {}
    b1 = [(n, r) for n, r in rows("B1", "startup_transients")
          if r["delay_s"] is not None and r["delay_s"] <= STARTUP_MAX_S]
    s["B1"] = {"startup_max_s": STARTUP_MAX_S,
               "transients": len(b1),
               "returned_to_charger": sum(1 for _n, r in b1 if r["then"] == "CHARGER"),
               "delays_s": sorted(r["delay_s"] for _n, r in b1),
               "holds_s": sorted(r["hold_s"] for _n, r in b1
                                 if r["hold_s"] is not None and r["then"] == "CHARGER"),
               "ended_in_hold": sum(1 for _n, r in b1 if r["ended_in_hold"]),
               # the reviewer's figure, 2026-12-08: the return to CHARGER
               # timed from "charge established", and its margin to 75 s
               "est_from_start_s": sorted(r["est_from_start_s"] for _n, r in b1
                                          if r["est_from_start_s"] is not None),
               "return_from_est_s": [[n, r["return_from_est_s"]] for n, r in b1],
               "smallest_arm_margin_s": min(
                   (r["arm_margin_s"] for _n, r in b1
                    if r["arm_margin_s"] is not None), default=None),
               "other_low_power": sum(1 for _n, r in rows("B1", "startup_transients")
                                      if r["delay_s"] is not None
                                      and r["delay_s"] > STARTUP_MAX_S),
               "starts_without_low_power": sum(
                   1 for _n, r in rows("B1", "startup_transients")
                   if r["delay_s"] is None)}
    w = rows("B2a", "wakes")
    tw = [r for _n, r in w if r["trusted"]]
    s["B2a"] = {"wakes": len(w), "trusted": len(tw),
                "trusted_changed_in_window": sum(1 for r in tw if r["soc1"] is not None),
                "soc0_s": sorted(r["soc0_s"] for r in tw if r["soc0_s"] is not None),
                "soc_offsets": sorted(r["soc_offset"] for r in tw
                                      if r["soc_offset"] is not None),
                "hires0_s": sorted(r["hires0_s"] for r in tw if r["hires0_s"] is not None),
                "hires_offsets": sorted(r["hires_offset"] for r in tw
                                        if r["hires_offset"] is not None),
                "chg_max_fill_at_wake": sum(1 for r in tw if r["chg_max_fill_s"] is not None),
                "vmax_fill_at_wake": sum(1 for r in tw if r["vmax_fill_s"] is not None)}
    d = rows("B2b", "bms_resets")
    s["B2b"] = {"flow_drops": len(d), "resets": sum(1 for _n, r in d if r["reset"]),
                "ready_drop_s": sorted(r["ready_drop"]["s"] for _n, r in d if r["reset"]),
                "ready_back_s": sorted(r["ready_back_s"] for _n, r in d
                                       if r["ready_back_s"] is not None)}
    h = [r for _n, r in rows("B3", "hold_dither") if r["first_zero_s"] is not None]
    dw = {}
    for r in h:
        for v, xs in r["dwells"].items():
            dw.setdefault(v, []).extend(xs)
    s["B3"] = {"holds": len(h),
               "ramp_start_s": sorted(r["ramp_start_s"] for r in h
                                      if r["ramp_start_s"] is not None),
               "ramp_s": sorted(r["ramp_s"] for r in h if r["ramp_s"] is not None),
               "ramp_values": [r["ramp_values"] for r in h],
               "ramp_steps": [r["ramp_steps"] for r in h],
               "values": sorted({v for r in h for v in r["values"]}),
               "dwell_summary": {v: SF.dwell_summary(xs) for v, xs in sorted(dw.items())}}
    r4 = rows("B4", "charger_retries")
    s["B4"] = {"source3_edges": len(r4),
               "retries": sum(1 for _n, r in r4 if r["retry"]),
               "retry_then_source14": sum(1 for _n, r in r4 if r["next_src"] == 14),
               "drop_from_edge_s": sorted(r["drop_from_edge_s"] for _n, r in r4
                                          if r["drop_from_edge_s"] is not None),
               "no_retry_drop_from_edge_s": sorted(
                   r["drop_from_edge_s"] for _n, r in r4
                   if not r["retry"] and r["drop_from_edge_s"] is not None),
               "retry_from_drop_s": sorted(r["retry_from_drop_s"] for _n, r in r4
                                           if r["retry_from_drop_s"] is not None),
               "next_edge_from_drop_s": sorted(r["next_edge_from_drop_s"] for _n, r in r4
                                               if r["next_edge_from_drop_s"] is not None),
               "retry_s": sorted(r["retry_s"] for _n, r in r4 if r["retry_s"] is not None)}
    return s


def dbc_hashes():
    return {f: sha256_file(os.path.join(paths.dbc_dir(), f)) for f in SF.DBC_FILES}


def extract(names, places, jobs):
    """The json for the named captures; Refused, before any is parsed, if a
    raw file does not match its pin (RULES pin_check)."""
    if RULES["pin_check"]:
        probs = check_pins(names, places, capture_pins.FIDELITY_PINS["raw"])
        if probs:
            raise Refused("; ".join(probs))
    with scratch_dir.run("sim-fidelity-ref") as work:
        args = [(n, places, work) for n in names]
        if jobs > 1:
            with mp.get_context("fork").Pool(jobs) as pool:
                caps = dict(pool.imap_unordered(extract_one, args))
        else:
            caps = dict(map(extract_one, args))
    return {"what": "spec 12 9.1 simulator fidelity reference (sim_fidelity_ref.py)",
            "dbc_sha256": dbc_hashes(),
            "summary": summarise(caps),
            "captures": {n: caps[n] for n in sorted(caps)}}


def dumps(ref):
    return json.dumps(ref, indent=1, sort_keys=True) + "\n"


def diff(a, b, path=""):
    """Every place where two json values differ -> ["path: a != b"]."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += diff(a.get(k), b.get(k), "%s/%s" % (path, k))
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += diff(x, y, "%s[%d]" % (path, i))
        return out
    return [] if a == b else ["%s: %r != %r" % (path or "/", a, b)]


def check_json(path):
    """The committed json against its pin -> problems."""
    want = capture_pins.FIDELITY_PINS.get("ref_json")
    if not os.path.isfile(path):
        return ["%s is missing" % path]
    got = sha256_file(path)
    if want != got:
        return ["%s sha256 %s, pinned %s (capture_pins.FIDELITY_PINS)"
                % (os.path.basename(path), got[:16], (want or "-")[:16])]
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true",
                    help="re-extract and compare with the committed json")
    ap.add_argument("--print-pins", action="store_true")
    ap.add_argument("--only", action="append", choices=sorted(CAPTURES),
                    help="one capture (repeatable); writes nothing, prints")
    ap.add_argument("--logs", default=None,
                    help="the old logs/ folder (default: paths.logs())")
    ap.add_argument("--canlogs", default=None,
                    help="the flat CANLogs folder (default: paths.canlogs())")
    ap.add_argument("--out", default=REF_JSON)
    ap.add_argument("--jobs", type=int, default=4,
                    help="captures measured at once (each holds its series)")
    a = ap.parse_args()
    places = (a.canlogs or paths.canlogs(), a.logs or paths.logs())
    names = a.only or sorted(CAPTURES)
    if a.print_pins:
        for n in names:
            for rel in CAPTURES[n][0]:
                try:
                    h = sha256_file(raw_path(rel, places)[0])
                except paths.PathsError:
                    h = "MISSING"
                print('    "%s":\n        "%s",' % (rel, h))
        return 0
    print("captures: %s" % paths.log_places_text(places_of(names, places)))
    try:
        if a.check:
            probs = check_json(a.out)
            if probs:
                print("FAIL -- " + "; ".join(probs))
                return 1
            with open(a.out, encoding="utf-8") as f:
                old = json.load(f)
            new = json.loads(dumps(extract(names, places, a.jobs)))
            d = diff(old, new)
            if d:
                print("FAIL -- %d figure(s) differ from %s:" % (len(d), a.out))
                for x in d[:40]:
                    print("  " + x)
                return 1
            print("fid-reference: %d capture(s) re-extracted; every figure "
                  "matches %s (pinned)" % (len(names), os.path.basename(a.out)))
            return 0
        ref = extract(names, places, a.jobs)
    except Refused as e:
        print("REFUSED -- %s" % e)
        return 2
    if a.only:
        print(dumps(ref))
        return 0
    with open(a.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(dumps(ref))
    print("wrote %s (sha256 %s); pin it in capture_pins.FIDELITY_PINS"
          % (a.out, sha256_file(a.out)))
    s = ref["summary"]
    print("counts: start-up transients %d (returned to CHARGER %d); wakes %d "
          "(trusted %d); flow drops %d (resets %d); holds with dither %d; "
          "source-3 edges %d (retries %d)"
          % (s["B1"]["transients"], s["B1"]["returned_to_charger"],
             s["B2a"]["wakes"], s["B2a"]["trusted"], s["B2b"]["flow_drops"],
             s["B2b"]["resets"], s["B3"]["holds"], s["B4"]["source3_edges"],
             s["B4"]["retries"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
