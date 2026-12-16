#!/usr/bin/env python3
"""Turn a real CAN capture into a host_runner scenario.

This is the half of the harness that is worth more than the synthetics. The
synthetic scenarios test the states I thought of; a real capture replays the
frame orderings the truck actually produces, including the ones nobody would
invent -- and arrival order is precisely where the bugs in this component
have lived.

  --scan          list key-on candidates in a capture (a silence, then 0x051)
  --at T --for D  emit a scenario covering [T, T+D) with INHIBIT armed at T

TIMEBASE. canre yields seconds; the runner wants integer microseconds, and
scenario time is rebased so the window starts at 0. That rebase is exactly
why the core must not use timestamp 0 as a "never seen" sentinel -- see the
note at the top of gen_inhibit_core.h.

  BUSMASTER data-line timestamps are 10 kHz ticks, not milliseconds. canre's
  parser already handles that; this script must not re-scale.

WHAT A REPLAY PROVES, AND WHAT IT DOES NOT. It proves the decision sequence
is stable against real traffic. It cannot prove latency -- every transmit
here is instantaneous, and the response histogram is meaningless. It also
cannot see anything the capture did not contain, which for most captures
means no generator activity at all.
"""

import argparse
import os
import sys

# The captures live in the project folder, a SEPARATE tree from this firmware
# repo: --project-dir, else $REVERSE_IT_DIR, with no default (project_dir.py).
import project_dir

# canre, the parser, does not come from the project folder any more: it is the
# public repo's, at the commit tools/bench/pins.json pins, and canre_pin.py refuses
# any other (the canre-pin step, 2026-10-26).
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "tools", "bench")))
import canre_pin  # noqa: E402

CMD = 0x051
RPM = 0x054
FB = 0x471
SOC = 0x411
SHIFT = 0x639
FAULT = 0x617
# Spec 7.1 (2026-09-20). 0x592 carries IgnitionKeyState in B0 bit 4 and gates
# transmission. A replay built without it transmits nothing, because
# never-seen reads key-off -- so it is not optional, and every scenario file
# generated before this date needs regenerating rather than reusing.
KEY = 0x592
# Review A1 (2026-09-24). 0x440 bcm_mainc_stat gates spec 6.2's SoC-valid
# marker and arm-gate condition 2, so a replay built without it never goes live
# at all -- the same trap 0x592 presented above, for the same reason, and every
# scenario file generated before this date needs regenerating rather than
# reusing.
CONTACTOR = 0x440
# Spec 6.6 (Q96, user, 2026-12-15). 0x5A0 B5 is the VCM's failed-start count;
# gate condition 11 needs it fresh and trip 5 ends a live inhibit when it stops,
# so a replay built without it never goes live. The truck's powertrain bus
# carries it at 10 Hz. Every replay generated before this date needs
# regenerating.
FAILCOUNT = 0x5A0
RELEVANT = (CMD, RPM, FB, SOC, SHIFT, FAULT, KEY, CONTACTOR, FAILCOUNT)


def load_parser(given):
    #
    # REFUSE A MISSING PROJECT FOLDER, BY NAME (2026-10-04; from 2026-10-20
    # --project-dir / $REVERSE_IT_DIR with no default, project_dir.py). Left to
    # the bare import below, a wrong path surfaces as `No module named 'canre'`,
    # which reads as a missing Python package rather than a setting.
    #
    # Since the canre-pin step (2026-10-26) canre is the pinned one (canre_pin.use)
    # and not the project folder's; the folder is still checked, as the captures'.
    #
    try:
        project_dir.resolve(given)
    except project_dir.ProjectDirError as e:
        sys.exit(str(e))
    try:
        canre_pin.use()
    except canre_pin.CanrePinError as e:
        sys.exit("from_capture: %s" % e)
    from canre.parsers import parse_file
    return parse_file


def frames(parse_file, path, ids=None, t0=None, t1=None, chan=None):
    """Yield (t_seconds, id, dlc, bytes), skipping untimestamped frames.

    `chan` pins the CAN channel number. It is not a nicety: an Android .log
    can hold several disjoint recording windows, and the same physical wire
    comes back under a DIFFERENT channel number after each reconnect --
    vtrux_20260802_123318_T0 moves the powertrain bus from channel 2 to
    channel 7 mid-file. Taking every channel then splices two buses into one
    stream. Run bus_epochs.py to find the right (window, channel) pair and
    pass both; never identify a bus by its channel number without doing that,
    because the number is an artifact of dongle insertion order.
    """
    for fr in parse_file(path):
        if fr.timestamp is None:
            continue
        if t0 is not None and fr.timestamp < t0:
            continue
        if t1 is not None and fr.timestamp >= t1:
            break
        if chan is not None and fr.bus != chan:
            continue
        ident = fr.arbitration_id          # NOT .can_id -- that attribute
                                           # does not exist and a broad except
                                           # once turned the AttributeError
                                           # into "0 logs scanned".
        if ids and ident not in ids:
            continue
        data = bytes(fr.data or b"")
        yield fr.timestamp, ident, len(data), data


def do_scan(parse_file, path, gap, chan=None):
    """Find points where 0x051 resumes after a silence -- i.e. key-on."""
    prev = None
    first = None
    hits = []
    n = 0
    for t, ident, _dlc, _d in frames(parse_file, path, ids=(CMD,),
                                     chan=chan):
        n += 1
        if first is None:
            first = t
        if prev is not None and (t - prev) > gap:
            hits.append((prev, t, t - prev))
        prev = t

    print("%s" % os.path.basename(path))
    print("  0x051 frames: %d" % n)
    if first is None:
        print("  no 0x051 at all -- not a powertrain-bus capture")
        return
    print("  first 0x051 at t=%.3f s, last at t=%.3f s" % (first, prev))
    if not hits:
        print("  no gap longer than %.1f s -- continuous; use --at %.3f"
              % (gap, first))
        return
    print("  %d wake events (gap > %.1f s):" % (len(hits), gap))
    for a, b, d in hits[:20]:
        print("    silence %8.3f -> %8.3f  (%6.1f s)   try --at %.3f"
              % (a, b, d, b - 0.5))


def do_emit(parse_file, path, at, dur, out, ids, arm_at, mode, chan=None,
            note=None):
    t0, t1 = at, at + dur
    lines = []
    kept = 0
    counts = {}
    for t, ident, dlc, data in frames(parse_file, path, ids=ids, t0=t0, t1=t1,
                                     chan=chan):
        us = int(round((t - t0) * 1e6))
        lines.append("f %d %03X %d %s" % (us, ident, dlc, data.hex().upper()))
        counts[ident] = counts.get(ident, 0) + 1
        kept += 1

    if not kept:
        print("no frames in [%.3f, %.3f) -- wrong window?" % (t0, t1))
        return 1

    arm_us = int(round(arm_at * 1e6))
    header = [
        "# replay of %s" % os.path.basename(path),
        "# window [%.3f, %.3f) s of the capture, rebased to 0" % (t0, t1),
        "# channel: %s" % ("all (UNPINNED -- check bus_epochs.py)" if chan is None
                          else str(chan)),
        "# %d frames; per-ID counts: %s" % (
            kept, ", ".join("0x%03X=%d" % (i, c)
                            for i, c in sorted(counts.items()))),
        "#",
        "# Real traffic. What this pins is the DECISION SEQUENCE against"
        " orderings",
        "# the truck actually produced. It says nothing about latency: every"
        " transmit",
        "# in the harness is instantaneous.",
        "#",
    ]
    if note:
        # A .scn is generated and gitignored, so a note in the README does not
        # travel with the file. Anyone regenerating this replay sees here that
        # it carries specific spec coverage, and does not quietly narrow the
        # window and take the coverage with it.
        header += ["# COVERAGE: " + ln for ln in note.splitlines()] + ["#"]
    header += ["mode %d %d 500" % (arm_us, mode)]
    with open(out, "w", newline="\n") as fh:
        fh.write("\n".join(header) + "\n")
        fh.write("\n".join(lines) + "\n")
        fh.write("end %d\n" % (int(round(dur * 1e6)) + 1000000))

    print("wrote %s -- %d frames" % (out, kept))
    for i, c in sorted(counts.items()):
        print("    0x%03X  %6d" % (i, c))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("log")
    ap.add_argument("--project-dir", help="the reverse-it root (default: $REVERSE_IT_DIR; no other default)")
    ap.add_argument("--scan", action="store_true")
    ap.add_argument("--gap", type=float, default=5.0,
                    help="scan: silence that counts as a wake event")
    ap.add_argument("--at", type=float, help="window start, seconds into log")
    ap.add_argument("--for", dest="dur", type=float, default=60.0)
    ap.add_argument("--arm-at", type=float, default=0.0,
                    help="seconds into the WINDOW at which to arm")
    ap.add_argument("--mode", type=int, default=3, choices=(0, 1, 2, 3))
    ap.add_argument("--channel", type=int, default=None,
                    help="keep only this CAN channel. Get it from"
                         " bus_epochs.py; see frames().")
    ap.add_argument("--all-ids", action="store_true",
                    help="keep every frame, not just the six the core reads."
                         " Slower and larger, but other_frames then means"
                         " what it means on the device.")
    ap.add_argument("--out", default=None)
    ap.add_argument("--note", default=None,
                    help="a line written into the generated header. Use it when "
                         "a replay carries a specific piece of spec coverage, so "
                         "the file says so where someone regenerating it will "
                         "see it -- a .scn is generated and gitignored, so a "
                         "note in the README alone does not travel with it.")
    args = ap.parse_args()

    parse_file = load_parser(args.project_dir)

    if args.scan:
        do_scan(parse_file, args.log, args.gap, args.channel)
        return 0

    if args.at is None:
        print("need --at (use --scan to find a key-on)")
        return 2

    out = args.out or os.path.join(
        "scenarios",
        "replay-%s-%.0f.scn" % (
            os.path.splitext(os.path.basename(args.log))[0][:40], args.at))
    ids = None if args.all_ids else RELEVANT
    return do_emit(parse_file, args.log, args.at, args.dur, out, ids,
                   args.arm_at, args.mode, args.channel, note=args.note)


if __name__ == "__main__":
    sys.exit(main())
