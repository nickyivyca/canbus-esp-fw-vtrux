"""The captures the models were fitted on, each held to its pin.

  <model>/fits.json     what the model was fitted on, part by part: the names
                        of the captures, and the sha256 of each extract in
                        reverse-it that the fit read or wrote
  fit_captures.json     one pin for each of those captures, by name. Models
                        that were fitted on one capture share its pin

These captures are apart from the ones in <model>/pins.json, which the
fidelity checks measure. A capture that is in both has a pin in each: a fit's
pin covers the DC-DC converter's frame too.

    python3.13 -B fits.py --check              # fid-fit-captures
    python3.13 -B fits.py --check --only NAME  # one capture

--check refuses a fits.json or a pin that is not complete, and an extract or a
capture that is not its pin. It then shows that the pinned logs are the ones
that the fits read: many fits read the truck's logged data (InfluxDB), as 60 s
means in hold_load_fit_windows.json. It makes the means of WINDOWS_FIELDS again
from the pinned frames and compares every one with the extract. A logger that
was plugged in again numbers its channels anew, so more than one channel of a
session can carry the powertrain bus. Each channel with the signals is compared,
and the one nearest to the extract is judged, as a whole: that its every mean is
the extract's is what shows that it is the right one.

It needs a Python with numpy, cantools and pyarrow. Run it in build.slice on
madhouse-debian. Exit 0 all are their pins, 1 a mean differs, 2 refused.
"""

import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models import wire                               # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402

MODELS = ("pack", "loads", "charger", "bms")
PINS = os.path.join(HERE, "fit_captures.json")
WINDOWS = "projects/vtrux/notes/artifacts/hold_load_fit_windows.json"
WINDOW_S = 60
# the extract's column: (frame, DBC, signal, sign). The DBC's sign of the
# charger's current is the wrong way round
WINDOWS_FIELDS = {
    "ibat": (0x410, wire.EPRI, "bcm_ibat", 1),
    "soc": (0x410, wire.EPRI, "bcm_soc", 1),
    "idc": (0x18FFD7C0, wire.BEL, "BELINV_hvBatteryCurrent", -1),
    "vdc": (0x18FFD7C0, wire.BEL, "BELINV_hvBatteryVoltage", 1),
    "i12": (0x18FFD6B3, wire.EPRI, "DCDC_LV_Curr", 1),
}
# switched off by a mutant in test_fits.py, which must then fail
RULES = {"extract_pin": True, "named": True, "used": True, "windows": True}


def load(models=MODELS, folder=REF.MODELS_DIR, pins=PINS):
    """({model: its parts}, {capture: its pin}). Refused when a part names a
    capture that has no pin, a pin is not complete, or no part names it."""
    fits = {}
    for m in models:
        with open(os.path.join(folder, m, "fits.json"), encoding="utf-8") as f:
            fits[m] = json.load(f)["parts"]
    with open(pins, encoding="utf-8") as f:
        caps = json.load(f)["captures"]
    named = set()
    for m, parts in fits.items():
        for part, p in parts.items():
            if not p["captures"]:
                raise REF.Refused("%s: %s names no capture" % (m, part))
            lost = sorted(set(p["captures"]) - set(caps))
            if lost and RULES["named"]:
                raise REF.Refused("%s: %s: no pin for %s"
                                  % (m, part, ", ".join(lost)))
            named |= set(p["captures"])
    idle = sorted(set(caps) - named)
    if idle and RULES["used"]:
        raise REF.Refused("pinned, but no fit names it: " + ", ".join(idle))
    for name, cap in caps.items():
        captures.check_pin(name, cap)
    return fits, caps


def check_extracts(fits, root):
    """The number of extracts, each file's bytes checked against its pins."""
    seen = {}
    for m, parts in fits.items():
        for p in parts.values():
            for rel, want in p["extracts"].items():
                path = os.path.join(root, *rel.split("/"))
                if rel not in seen:
                    if not os.path.isfile(path):
                        raise REF.Refused("%s is missing" % rel)
                    seen[rel] = REF.sha256_file(path)
                if seen[rel] != want and RULES["extract_pin"]:
                    raise REF.Refused("%s is not its pin (%s/fits.json)" % (rel, m))
    return len(seen)


def per_second(cap, bus, field, first_s, n):
    """The field's value in force at the end of each of n seconds from first_s
    (UTC), None before its first frame, as the fits' 1 s grid had it."""
    arb, dbc, signal, sign = WINDOWS_FIELDS[field]
    r = cap.recs[(cap.recs["bus"] == bus) & (cap.recs["id"] == arb)]
    r = r[np.argsort(r["t"], kind="stable")]
    last = np.searchsorted(r["t"], (first_s + 1 + np.arange(n)) * 1000000) - 1
    out, known = [], {}
    for i in last:
        if i < 0:
            out.append(None)
            continue
        size = int(r["size"][i]) & 15
        data = r["data"][i].tobytes()[:size]
        if data not in known:
            v = wire.decode(dbc, arb, data).get(signal)
            known[data] = None if v is None else sign * v
        out.append(known[data])
    return out


def windows_off(cap, rows):
    """{field: [(window's epoch s, the extract's mean, the frames' mean)]} of
    the windows whose mean differs, and the largest difference by field, on the
    channel where the fewest differ. Refused when no channel has the signals."""
    need = {f[0] for f in WINDOWS_FIELDS.values()}
    got = [channel_off(cap, int(bus), rows) for bus in np.unique(cap.recs["bus"])
           if need <= set(cap.recs["id"][cap.recs["bus"] == bus].tolist())]
    if not got:
        raise captures.CaptureError("%s: no channel has every signal of the "
                                    "windows" % cap.name)
    return min(got, key=lambda x: sum(len(w) for w in x[0].values()))


def channel_off(cap, bus, rows):
    """windows_off() on one channel."""
    t0 = min(x["t"] for x in rows)
    n = max(x["t"] for x in rows) + WINDOW_S - t0
    off, most = {}, {}
    for field in WINDOWS_FIELDS:
        vals = per_second(cap, bus, field, t0, n)
        for x in rows:
            w = vals[x["t"] - t0:x["t"] - t0 + WINDOW_S]
            mean = None if None in w else sum(w) / WINDOW_S
            d = float("inf") if mean is None else abs(mean - x[field])
            most[field] = max(most.get(field, 0.0), d)
            if d > 1e-6 and RULES["windows"]:
                off.setdefault(field, []).append((x["t"], x[field], mean))
    return off, most


def check_one(name, cap, rows):
    """One capture against its pin and, with rows, against the extract's
    windows -> (frames, off, most, seconds)."""
    t = time.monotonic()
    c = captures.read(name, cap)
    off, most = windows_off(c, rows) if rows else ({}, {})
    return len(c), off, most, time.monotonic() - t


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--only", metavar="CAPTURE")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    try:
        root = os.environ.get("REVERSE_IT_DIR", "").strip()
        if not root:
            raise REF.Refused("REVERSE_IT_DIR is not set")
        fits, caps = load()
        if a.only and a.only not in caps:
            raise REF.Refused("no pinned capture %s" % a.only)
        for m, parts in fits.items():
            print("%-8s %d parts, %d captures" % (m, len(parts), len(
                {c for p in parts.values() for c in p["captures"]})))
        print("extracts: %d, each its pin" % check_extracts(fits, root))
        with open(os.path.join(root, *WINDOWS.split("/")), encoding="utf-8") as f:
            rows = json.load(f)
        captures.use_canbench()
    except (REF.Refused, captures.CaptureError) as e:
        print("REFUSED -- %s" % e)
        return 2

    # the longest first, so that none is left to run alone at the end
    names = [a.only] if a.only else sorted(
        caps, reverse=True, key=lambda n: caps[n].get("frames", {}).get("count", 0))

    def one(i):
        n = names[i]
        try:
            return check_one(n, caps[n], rows.get(n))
        except captures.CaptureError as e:
            return str(e)

    refused = frames = compared = bad = 0
    for n, got in sorted(zip(names, pmap(one, len(names), a.jobs))):
        if isinstance(got, str):
            refused += 1
            print("REFUSED  %s" % (got if n in got else "%s: %s" % (n, got)))
            continue
        count, off, most, s = got
        frames += count
        said = ""
        if most:
            compared += len(rows[n])
            bad += sum(len(x) for x in off.values())
            said = "; %d windows, largest difference: %s" % (len(rows[n]), ", ".join(
                "%s %.2g" % x for x in sorted(most.items())))
        print("%-8s %s: %d frames, %.0f s%s"
              % ("FAIL" if off else "ok", n, count, s, said))
        for field, xs in sorted(off.items()):
            print("           %s: %d windows differ, first %r" % (field, len(xs), xs[0]))
    print("RESULT: fid-fit-captures %s: %d captures, %d frames; %d refused; %d "
          "windows compared, %d means differ"
          % ("FAIL" if refused or bad else "PASS", len(names), frames, refused,
             compared, bad))
    return 2 if refused else 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
