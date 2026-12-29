"""The reference figures the fidelity checks read, from the pinned captures.

Moved from the charge-interposer's sim_fidelity_ref.py (charge-interposer/
main 2571fc55, 2026-12-28). Each model now holds its own pins and figures:

  <model>/pins.json        its captures, each with its pin and the behaviours
                           it is a reference for; and the sha256 of its
                           reference.json
  <model>/reference.json   the figures measured in them: no frames, no
                           identifiers

  vcm/charge: B1, B3, AC and PG.  bms: B2a and B2b.  charger: B4, recorded only.

"vcm/charge" is the VCM's charge control: vcm/charge_pins.json and
vcm/charge_reference.json. gene_check.py reads "vcm", the pins.json there.

captures.py reads each capture, from the CAN log archive or from a raw file
that the archive does not hold, and refuses one that is not its pin. The pins
are held in the repo, apart from the data, and each reference.json is pinned
apart from itself. The powertrain bus is chosen by content.

    python3.13 -B reference.py --check       # re-extract, compare (fid-reference)
    python3.13 -B reference.py --write       # re-extract, write every json
    python3.13 -B reference.py --only NAME   # measure one capture, print it
    python3.13 -B reference.py --write --only NAME
                             # measure one capture and write it into the jsons;
                             # the others keep the figures of the pinned jsons

A json written with --only holds until --check has read every capture.

It needs a Python with numpy, cantools and pyarrow. Run it in build.slice on
madhouse-debian.
Exit 0 the same (or written), 1 a figure differs, 2 refused.
"""

import argparse
import hashlib
import json
import multiprocessing as mp
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import wire                               # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity import measures as SF            # noqa: E402

MODELS_DIR = os.path.dirname(HERE)
# switched off by a mutant in test_fidelity.py, which must then fail
RULES = {"one_return": True}
STARTUP_MAX_S = 10.0     # a Low Power this soon after a start is a start-up one

BEHAVIOURS = {"vcm/charge": ("B1", "B3", "AC", "PG"), "bms": ("B2a", "B2b"),
              "charger": ("B4",)}
MEASURE = {"B1": "startup_transients", "B2a": "wakes", "B2b": "bms_resets",
           "B3": "hold_dither", "B4": "charger_retries",
           "AC": "ceiling_starts", "PG": "page_runs"}


class Refused(Exception):
    pass


def data_file(model, name):
    """The pins.json or reference.json of a model, or of a part of one
    ("vcm/charge" has vcm/charge_pins.json), from shared/models/ on."""
    folder, _, part = model.partition("/")
    return "%s/%s%s" % (folder, part + "_" if part else "", name)


def ref_path(model):
    return os.path.join(MODELS_DIR, *data_file(model, "reference.json").split("/"))


def load_pins(model):
    with open(os.path.join(MODELS_DIR, *data_file(model, "pins.json").split("/")),
              encoding="utf-8") as f:
        return json.load(f)


def all_captures(models=tuple(BEHAVIOURS)):
    """{capture: its pin and "for": [behaviour]} over the given models' pins.
    Two models that name one capture must pin it the same."""
    out = {}
    for m in models:
        for name, c in load_pins(m)["captures"].items():
            stray = set(c["for"]) - set(BEHAVIOURS[m])
            if stray:
                raise Refused("%s: %s is for %s, not the %s's"
                              % (data_file(m, "pins.json"), name, sorted(stray), m))
            have = out.setdefault(name, dict(c, **{"for": []}))
            if dict(have, **{"for": c["for"]}) != c:
                raise Refused("%s is pinned differently by two models" % name)
            have["for"] = sorted(have["for"] + c["for"])
    return out


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def frames_of(name, cap):
    """The capture's powertrain frames (t, arb, data) and the bus line.
    Refused when the capture is not its pin or its bus is not found."""
    try:
        c = captures.read(name, cap)
        bus, why = c.pt_bus()
    except (captures.CaptureError, captures.BusUnresolved) as e:
        raise Refused(str(e) if name in str(e) else "%s: %s" % (name, e))
    return c.on_bus(bus, SF.IDS, SF.ALSO_IDS), why


def extract_one(args):
    name, cap = args
    frames, why = frames_of(name, cap)
    m = SF.measure_all(frames)
    out = {MEASURE[b]: m[MEASURE[b]] for b in cap["for"]}
    out["bus"] = why
    out["files"] = captures.sources_of(cap)
    out["for"] = list(cap["for"])
    return name, out


def stop_kind(row):
    """"pull" (the plug was out at the flow drop) or "stop", and the mode."""
    return "%s in %s" % ("stop" if row["plug_in"] else "pull", row["mode"])


def summarise_pages(runs):
    """PG's figures from {capture: its page_runs}. The bursts are those in
    which the charger came back to state 12 once, as at every ordinary command
    (RULES one_return); the others are listed apart. The stops are grouped by
    stop_kind and by the pages they sent: the lowest and the highest number of
    frames of each run."""
    cmds = [(n, r) for n, m in sorted(runs.items()) for r in m["commands"]]
    once = [r for _n, r in cmds
            if r["charger_returns"] == 1 or not RULES["one_return"]]
    whole = [r for _n, r in cmds if r["first_cyclic"] is not None]
    stops = {}
    for n, m in sorted(runs.items()):
        for r in m["stops"]:
            k = stops.setdefault(stop_kind(r), {
                "stops": 0, "resend": [], "standby_s": [], "silent_s": [],
                "sequences": []})
            k["stops"] += 1
            for x in ("resend", "standby_s", "silent_s"):
                k[x] = sorted(k[x] + [r[x]])
            pages = [p for p, _n in r["runs"]]
            seq = next((q for q in k["sequences"] if q["pages"] == pages), None)
            if seq is None:
                k["sequences"].append({"pages": pages, "captures": [n],
                                       "frames": [[c, c] for _p, c in r["runs"]]})
                continue
            seq["captures"].append(n)
            seq["frames"] = [[min(lo, c), max(hi, c)] for (lo, hi), (_p, c)
                             in zip(seq["frames"], r["runs"])]
    return {"commands": len(cmds),
            "burst_frames": sorted(r["frames"] for r in once),
            "other_bursts": [[n, r["command"], r["frames"], r["charger_returns"]]
                             for n, r in cmds if r["charger_returns"] != 1],
            "after_12_s": sorted(r["after_12_s"] for r in whole
                                 if r["after_12_s"] is not None),
            "then": sorted({(r["then"], r["then_frames"]) for r in whole}),
            "first_cyclic": sorted({r["first_cyclic"] for r in whole}),
            "gap_s": sorted(r["gap_s"] for r in whole),
            "stops": stops}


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
    ac = [r for _n, r in rows("AC", "ceiling_starts")]
    s["AC"] = {"starts": len(ac),
               "soc": sorted(r["soc"] for r in ac),
               "delays_s": sorted(r["delay_s"] for r in ac
                                  if r["delay_s"] is not None),
               "holds_s": sorted(r["hold_s"] for r in ac
                                 if r["hold_s"] is not None),
               "then": sorted({r["then"] for r in ac if r["then"]}),
               "setpoint_frames": sum(r["setpoint_frames"] for r in ac),
               "setpoints": sorted({v for r in ac for v in
                                    (r["setpoint_min"], r["setpoint_max"])
                                    if v is not None})}
    s["PG"] = summarise_pages({n: c["page_runs"] for n, c in caps.items()
                               if "PG" in c["for"]})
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


def for_model(model, caps):
    """The model's part of the measured captures, in its reference.json's
    shape."""
    behs = BEHAVIOURS[model]
    mine = {}
    for name, c in sorted(caps.items()):
        its = [b for b in c["for"] if b in behs]
        if its:
            mine[name] = dict({MEASURE[b]: c[MEASURE[b]] for b in its},
                              bus=c["bus"], files=c["files"])
            mine[name]["for"] = its
    s = summarise(mine)
    return {"what": "the %s model's reference figures "
                    "(vtrux_models.fidelity.reference)" % model,
            "dbc_sha256": dbc_hashes(),
            "summary": {b: s[b] for b in behs},
            "captures": mine}


def dbc_hashes():
    return {f: sha256_file(os.path.join(wire.dbc_dir(), f))
            for f in SF.DBC_FILES}


def extract(caps, jobs):
    """{capture: its measures}. Refused, before any is read, if one has no
    whole pin, and when it is read, if it is not its pin."""
    try:
        for n, c in sorted(caps.items()):
            captures.check_pin(n, c)
        captures.use_canbench()
    except captures.CaptureError as e:
        raise Refused(str(e))
    # the longest first, so that none is left to run alone at the end
    args = sorted(caps.items(), reverse=True,
                  key=lambda x: x[1].get("frames", {}).get("count", 0))
    if jobs > 1:
        with mp.get_context("fork").Pool(jobs) as pool:
            return dict(pool.imap_unordered(extract_one, args, chunksize=1))
    return dict(map(extract_one, args))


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


def check_json(model, path=None):
    """A model's committed reference.json against its pin -> problems."""
    path = path or ref_path(model)
    want = load_pins(model).get("reference_sha256")
    if not os.path.isfile(path):
        return ["%s is missing" % path]
    got = sha256_file(path)
    if want != got:
        return ["%s sha256 %s, pinned %s (%s)"
                % (data_file(model, "reference.json"), got[:16],
                   (want or "-")[:16], data_file(model, "pins.json"))]
    return []


def load_reference():
    """Every model's reference as one, {"summary", "captures"}, each checked
    against its pin first -> (reference, problems)."""
    ref, probs = {"summary": {}, "captures": {}}, []
    for m in BEHAVIOURS:
        p = check_json(m)
        if p:
            probs += p
            continue
        with open(ref_path(m), encoding="utf-8") as f:
            one = json.load(f)
        ref["summary"].update(one["summary"])
        for name, c in one["captures"].items():
            have = ref["captures"].setdefault(name, {"for": []})
            behs = have["for"] + c["for"]
            have.update(c)
            have["for"] = behs
    return (None if probs else ref), probs


def main():
    ap = argparse.ArgumentParser(
        description=__doc__.split("\n")[0])
    act = ap.add_mutually_exclusive_group()
    act.add_argument("--check", action="store_true",
                     help="re-extract and compare with every reference.json")
    act.add_argument("--write", action="store_true",
                     help="re-extract and write every reference.json")
    ap.add_argument("--only", metavar="CAPTURE",
                    help="measure one capture and print it, or with --write "
                         "put it into the jsons")
    ap.add_argument("--jobs", type=int, default=8,
                    help="captures measured at once (each holds its series)")
    a = ap.parse_args()
    if a.check == bool(a.write or a.only):
        ap.error("give --check, --write, --only NAME, or --write --only NAME")
    kept = {}
    try:
        caps = all_captures()
        if a.only:
            if a.only not in caps:
                raise Refused("no pinned capture %s (there are: %s)"
                              % (a.only, ", ".join(sorted(caps))))
            if a.write:
                ref, probs = load_reference()
                if probs:
                    raise Refused("; ".join(probs))
                kept = {n: c for n, c in ref["captures"].items() if n != a.only}
            caps = {a.only: caps[a.only]}
        if a.check:
            probs = [p for m in BEHAVIOURS for p in check_json(m)]
            if probs:
                print("FAIL -- " + "; ".join(probs))
                return 1
        got = extract(caps, a.jobs)
        logs = [x for c in caps.values() for x in captures.sources_of(c)]
        away = sum(x.startswith("canarchive:") for x in logs)
        print("captures: %d logs from the archive, %d raw files"
              % (away, len(logs) - away))
    except (Refused, captures.CaptureError) as e:
        print("REFUSED -- %s" % e)
        return 2
    if a.only and not a.write:
        print(dumps(got))
        return 0
    got = dict(kept, **got)
    bad = 0
    for m in BEHAVIOURS:
        new = json.loads(dumps(for_model(m, got)))
        if a.write:
            with open(ref_path(m), "w", encoding="utf-8", newline="\n") as f:
                f.write(dumps(new))
            print("wrote %s (sha256 %s); pin it in %s"
                  % (ref_path(m), sha256_file(ref_path(m)),
                     data_file(m, "pins.json")))
            continue
        with open(ref_path(m), encoding="utf-8") as f:
            d = diff(json.load(f), new)
        print("%s  %s: %d capture(s), %d figure(s) differ"
              % ("FAIL" if d else "ok  ", m, len(new["captures"]), len(d)))
        for x in d[:40]:
            print("        " + x)
        bad += len(d)
    if a.check:
        print("RESULT: fid-reference %s: %d capture(s) re-extracted, %d "
              "figure(s) differ from the pinned references"
              % ("FAIL" if bad else "PASS", len(got), bad))
    return 1 if bad else 0


if __name__ == "__main__":
    # one copy of this module, whether run as a file or imported: the pool's
    # functions are then the package's
    from vtrux_models.fidelity import reference
    sys.exit(reference.main())
