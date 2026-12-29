"""Spec 9.1 "pinned stimulus": every capture-derived input is pinned by a hash.

The pins are HELD HERE, in the repo, and never read from the input they
cover. A hash stored inside its own file (l3_stimulus.txt's header, which
l3_replay.cpp checks) catches a hand edit but not a regeneration: a changed
parser regenerates the file AND its header hash, and the self-check passes.
A pin held apart from the data does not move when the data does.

What is capture-derived, and how each is pinned:

  - The three real-capture differential traces (make_golden.py output):
    sha256 of the .trace file. Every other .trace must belong to a
    synthetic family (SYNTHETIC_PREFIXES); a trace that is neither fails, so
    a new capture-derived trace cannot join the suite unpinned.
  - The two host-bridge L3 stimulus files: sha256 of the whole file.
  - The captures themselves (CAPTURES), which regress.py, replay.py and
    rebuild_capture_traces.py read through shared/models' reader
    (shared_pin.use_captures). A log of the CAN log archive has a frames
    pin: the sha256 of the frame records as read. The one log the archive
    does not hold has a file pin: the sha256 of the raw file. The reader
    refuses a capture that is not its pin.
  - regress.py's frame streams: the sha256 of the stream the core was fed
    (replay.replay_offline's stimulus_sha256), with its frame count. The
    capture's pin says the capture is the same; the stream's says the choice
    of bus and ids still turns it into the same input.

Pinned 2026-10-08 (tester) from the files as tested: the trace and L3 files
are dated 2026-09-19 / 2026-09-30, before every run in the evidence doc,
so every result there was produced on exactly these bytes. Changing a pin
is a harness change: say why in the commit, and re-run what used the input.
Pinned again 2026-12-28, when shared/models' reader came in: the three
traces and the four streams have the same frames, at exact times (replay.py,
"TIME"). Until then a capture's pin was the sha256 of its raw file.

    python capture_pins.py            # check traces + L3 in REVERSE_IT_DIR
    python capture_pins.py --file F   # check one input (host_bridge)
    python capture_pins.py --print    # print current hashes (to re-pin)
"""

import argparse
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths                                                # noqa: E402

TRACE_PINS = {
    "above83.trace":
        "e391913c3b239f2c7f421e73678499309f1ab3d605f426d9860e5ef710ea2ff4",
    "charging45.trace":
        "fb0b358bb0f94a1f5e5775c1984f08941565bb683b922eda93b0ba6c392a51d9",
    "evap80.trace":
        "907b94d2d40f9d35a7ae55fae5e72b03238c3e31e6cbaf8d8b8777b49eaf7873",
}

# make_synthetic.py (syn_) and make_unit_traces.py (unit_): built from
# code, not from captures
SYNTHETIC_PREFIXES = ("syn_", "unit_")

L3_PINS = {
    "l3_stimulus.txt":
        "2951083e56692cb3f220dca25f0d7ab1816844c14a1bb00ed0d3465126856ee0",
    "l3_stimulus_real.txt":
        "249b4c4a0ac79821eb99706b132df9f31f44a00194d6c8044b24e4034a671abe",
}

# The ids a frames pin covers: every id the core is fed (replay.VEHICLE_IDS and
# CHARGER_IDS) and 0x051, the eighth of the ids that name the powertrain bus.
CAPTURE_IDS = ("050 051 410 411 412 420 430 440 596 600 644 649 18EFC000 "
               "18FFD4C0 18FFD5C0 18FFD6C0 18FFD7C0 18FFD8C0 18FFD9C0 "
               "18FFDAC0 18FFDBC0")

# name -> its pin, in the form of shared/models' fidelity/captures.py ("THE
# TWO KINDS OF PIN"). Made on madhouse-debian 2026-12-28 from the archive's
# mirror with the reader's make_frames_pin() and make_file_pin(). More than one
# log is one capture in pieces, in the order recorded.
CAPTURES = {
    "charge_M1": {"frames": {
        "logs": [
            "canarchive://vtrux/vtrux_charge_M1_T21.log",
            "canarchive://vtrux/vtrux_charge_M1_T22.log",
            "canarchive://vtrux/vtrux_charge_M1_T23.log",
            "canarchive://vtrux/vtrux_charge_M1_T24.log",
            "canarchive://vtrux/vtrux_charge_M1_T25.log",
            "canarchive://vtrux/vtrux_charge_M1_T26.log",
            "canarchive://vtrux/vtrux_charge_M1_T27.log",
            "canarchive://vtrux/vtrux_charge_M1_T28.log",
            "canarchive://vtrux/vtrux_charge_M1_T29.log",
            "canarchive://vtrux/vtrux_charge_M1_T0.log",
            "canarchive://vtrux/vtrux_charge_M1_T1.log",
            "canarchive://vtrux/vtrux_charge_M1_T2.log",
            "canarchive://vtrux/vtrux_charge_M1_T3.log",
            "canarchive://vtrux/vtrux_charge_M1_T4.log",
            "canarchive://vtrux/vtrux_charge_M1_T5.log",
            "canarchive://vtrux/vtrux_charge_M1_T6.log",
            "canarchive://vtrux/vtrux_charge_M1_T7.log",
            "canarchive://vtrux/vtrux_charge_M1_T8.log",
            "canarchive://vtrux/vtrux_charge_M1_T9.log",
            "canarchive://vtrux/vtrux_charge_M1_T10.log",
            "canarchive://vtrux/vtrux_charge_M1_T11.log",
            "canarchive://vtrux/vtrux_charge_M1_T12.log",
            "canarchive://vtrux/vtrux_charge_M1_T13.log",
            "canarchive://vtrux/vtrux_charge_M1_T14.log",
            "canarchive://vtrux/vtrux_charge_M1_T15.log",
            "canarchive://vtrux/vtrux_charge_M1_T16.log",
            "canarchive://vtrux/vtrux_charge_M1_T17.log",
            "canarchive://vtrux/vtrux_charge_M1_T18.log",
            "canarchive://vtrux/vtrux_charge_M1_T19.log",
            "canarchive://vtrux/vtrux_M1_T20.log",
        ],
        "bus": "all", "ids": CAPTURE_IDS, "count": 5045619,
        "sha256":
            "585cc82fce62c6f09a2c998c778a0cebb72fd98f229a4dad49e88b29fa68b312"}},
    "evap_80pct": {"frames": {
        "logs": ["canarchive://vtrux/vtruxchargeafterexportchargetest-80pctcv.log"],
        "bus": "all", "ids": CAPTURE_IDS, "count": 5353741,
        "sha256":
            "6458efa16d415ff478db525efc6c580abbe5e5abea38f27c381ff37f7be6f694"}},
    "partstruck": {"frames": {
        "logs": ["canarchive://vtrux/vtrux_partstruck_charge.log"],
        "bus": "all", "ids": CAPTURE_IDS, "count": 19895313,
        "sha256":
            "6284f568b323ad3659446d3498f70a06474844c5c06631fa1823fd636ad54456"}},
    "charging45": {"frames": {
        "logs": ["canarchive://vtrux/chargingafterturningaroundandnotusingextension.log"],
        "bus": "all", "ids": CAPTURE_IDS, "count": 104378,
        "sha256":
            "7b8b608019e40d7a90e067e959318fa83e8857a9b2687185b4ad8758a32bfe3f"}},
    "chargeagain3": {"file": {
        "path": "projects/vtrux/logs/unidentified-bus/vtrux_partstruck_chargeagain3.log",
        "sha256":
            "0f9ea6e8f1265051db9a3c00275bb81351ba23deb94338ea0e0f5bbdac011199"}},
}

# regress.py case -> its capture, and the frame stream fed to the core: the
# stream's sha256 and frame count (regress.py --all, madhouse-debian
# 2026-12-28). The counts are those of 2026-10-08, but for charge_M1: its
# 79,434 frames of 0x050 are fed now. The filter used until then missed them.
REGRESS_PINS = {
    "charge_M1": dict(
        capture="charge_M1",
        stimulus="651d36be1aaa14d743b77e8b8296bd736d46c45c8c0a7f01ccb030d4f4d3ed13",
        frames_in=4145789),
    "evap_80pct": dict(
        capture="evap_80pct",
        stimulus="b4c1ad34630bf93bb1ff5831be2dbbc6ac11d30ab9ca02bb28bb72b22341f60c",
        frames_in=4399187),
    "partstruck": dict(
        capture="partstruck",
        stimulus="1428033d9bb6ee390828a008f8e22ba2253d3ccc5ea60bb7d3716542de9479b3",
        frames_in=16368900),
    "above_ceiling_start": dict(
        capture="chargeagain3",
        stimulus="848b55383da215bd11ae16f77b86867dabd6879af2b7cf1165ab38aa63601a58",
        frames_in=28668),
}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check_files(folder, pins, what):
    """Every pinned file exists in `folder` with its pinned hash ->
    (problems, n_checked)."""
    problems = []
    n = 0
    for name, want in sorted(pins.items()):
        p = os.path.join(folder, name)
        if not os.path.isfile(p):
            problems.append("%s %s is missing from %s" % (what, name, folder))
            continue
        got = sha256_file(p)
        n += 1
        if got != want:
            problems.append(
                "%s %s: sha256 %s, pinned %s -- a capture-derived input "
                "changed (spec 9.1); if deliberate, re-pin in "
                "capture_pins.py and re-run what used it"
                % (what, name, got[:16], want[:16]))
    return problems, n


def unpinned_traces(names):
    """Trace names that are neither pinned nor synthetic."""
    return sorted(n for n in names if n.endswith(".trace")
                  and n not in TRACE_PINS
                  and not n.startswith(SYNTHETIC_PREFIXES))


def check_traces(folder):
    problems, n = check_files(folder, TRACE_PINS, "trace")
    for name in unpinned_traces(os.listdir(folder)):
        problems.append("trace %s is neither pinned in capture_pins.py nor "
                        "synthetic (%s) -- a capture-derived input without "
                        "a pin (spec 9.1)"
                        % (name, ", ".join(SYNTHETIC_PREFIXES)))
    return problems, n


def check_l3(folder):
    return check_files(folder, L3_PINS, "L3 stimulus")


def check_one(path):
    """One file, pinned by its basename in TRACE_PINS or L3_PINS ->
    problems. A basename in neither is unpinned, and fails."""
    name = os.path.basename(path)
    pins = TRACE_PINS if name in TRACE_PINS else L3_PINS
    if name not in pins:
        return ["%s has no pin in capture_pins.py -- a capture-derived "
                "input without a pin (spec 9.1)" % name]
    return check_files(os.path.dirname(os.path.abspath(path)),
                       {name: pins[name]}, "input")[0]


def check_regress(case, stimulus, frames_in):
    """The stream fed to the core, against the case's pin -> problems. Its
    capture was checked when it was read (replay.open_capture). A case with
    no pin is itself a problem: every regress capture is capture-derived."""
    pin = REGRESS_PINS.get(case)
    if pin is None:
        # the full hash: this is the line someone pins from
        return ["regress case %s has no pin in capture_pins.py (spec 9.1); "
                "measured: stimulus %s, %d frames"
                % (case, stimulus or "-", frames_in)]
    if stimulus != pin["stimulus"] or frames_in != pin["frames_in"]:
        return ["regress %s: the frame stream fed to the core changed (sha256 "
                "%s, %d frames; pinned %s, %d) with the capture unchanged -- "
                "the choice of bus or ids moved"
                % (case, (stimulus or "-")[:16], frames_in,
                   pin["stimulus"][:16], pin["frames_in"])]
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dir", default=None,
                    help="fixture folder (default: paths.fixtures())")
    ap.add_argument("--file", default=None,
                    help="check this one input against its pin")
    ap.add_argument("--print", action="store_true",
                    help="print the current hashes instead of checking")
    a = ap.parse_args()
    if a.file:
        probs = check_one(a.file)
        for p in probs:
            print("FAIL -- " + p)
        if not probs:
            print("capture pin: %s matches its pin" % os.path.basename(a.file))
        return 1 if probs else 0
    folder = a.dir or paths.fixtures()
    if a.print:
        for name in sorted(TRACE_PINS) + sorted(L3_PINS):
            p = os.path.join(folder, name)
            print("%s %s" % (sha256_file(p) if os.path.isfile(p)
                             else "MISSING", name))
        return 0
    pt, nt = check_traces(folder)
    pl, nl = check_l3(folder)
    probs = pt + pl
    if probs:
        print("FAIL -- %d problem(s):" % len(probs))
        for p in probs:
            print("  - " + p)
        return 1
    print("capture pins: %d trace(s) and %d L3 file(s) match their pins; no "
          "unpinned capture-derived trace" % (nt, nl))
    return 0


if __name__ == "__main__":
    sys.exit(main())
