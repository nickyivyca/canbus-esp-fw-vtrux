"""Offline regression: drive machine.py straight from real captures.

No CAN, no simulators, no timing -- just the truck's own bytes fed into the
state machine as fast as the file reads. This is the ground-truth half of the
bench: the live three-way sim shows what the interposer does to a MODEL, this
shows what it does to the vehicle.

The three captures cover the three terminations:

  vtrux_charge_M1                            balanced pack, genuine 100 % stop
  vtruxchargeafterexportchargetest-80pctcv   the evap 80 % ceiling
  vtrux_partstruck_charge                    badly imbalanced, genuine stop
                                             after a 6 h CV balancing tail
                                             (also contains a low-power-mode
                                             transient 31 s into the session)

The strongest assertion here is byte-exactness: on both genuine-stop captures
the interposer must forward every single frame unchanged. Any modification at
all is a failure, because the truck was already doing the right thing.

    python3.13 -B charge-interposer/regress.py --list
    python3.13 -B charge-interposer/regress.py --all

Each case's capture is read by shared/models' reader through its pin in
capture_pins.py (replay.open_capture; 2026-12-28): from the CAN log archive,
or as a raw file for the one log the archive does not hold. A capture that is
not its pin, or that cannot be read, refuses the case. The archive needs
CANARCHIVE_LOCAL or CANARCHIVE_SSH in the environment. The core is fed the
charge-control ids (replay.CHARGE_CONTROL_IDS). partstruck is 16 million
frames and needs about 2 GB of memory.
"""

import argparse
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import capture_pins
import machine as M
import replay


class Case(object):
    """One capture and what the core must do on it. The capture is the one
    capture_pins.REGRESS_PINS names for the case."""

    def __init__(self, name, why, expect):
        self.name = name
        self.why = why
        self.expect = expect


CASES = [
    Case("charge_M1",
         "Balanced pack, genuine top-of-charge stop (vmax 3594 mV, chg_max "
         "2.75 A). Must not be touched. Since 2026-09-30 this is also the "
         "real-capture case for the spec 3 boot fallback: the capture opens "
         "99 minutes into the session (the first "
         "BELINV_chargePilotOnlineTime the core reads is 99), so the core "
         "must stay in PASSTHROUGH for the whole of it and never reach the "
         "accept. Before the fallback existed it armed and logged "
         "'LOW_POWER accepted' at the genuine stop, which is what this "
         "expectation used to assert.",
         dict(modified=0, synthesized=0,
              must_event=r"booted into a session already running: "
                         r"PASSTHROUGH until the next session boundary a=\d+ ",
              must_not_event=r"LOW_POWER (?:overridden|accepted)",
              final_state=("PASSTHROUGH",))),

    Case("evap_80pct",
         "The evap 80 % ceiling: the VCU stopped at SoC 80 with bcm_chg_max "
         "still at 300 A. This is the one that must be overridden.",
         # Note the limit of replay: once the interposer overrides the stop,
         # the captured charger still shuts down, because in reality it was
         # never told to keep going. Replay proves the DECISION is right; only
         # the closed-loop bench (run_scenario.py evap-override) can show what
         # happens after it.
         dict(min_modified=1, must_event=r"LOW_POWER overridden",
              must_not_event=r"LOW_POWER accepted: ")),

    Case("partstruck",
         "Badly imbalanced pack: a low-power-mode transient 31 s in (must be "
         "ignored as a startup blip) and a genuine stop at vmax 3590 mV "
         "followed by a 6 h balancing tail (must pass through).",
         # Partstruck test set P1 (user-approved via the reviewer,
         # 2026-10-09; spec 26f2940b). The times come from an independent
         # cantools decode of this pinned stream on the same time base
         # (interposer-firmware/capture_timeline.py; the run folder's
         # timeline_partstruck.txt), never from the core:
         #   27.870 s    charge established (Bel state 12, 0x440 mainc 12)
         #   31.102 s    Low Power, evap 0, inside the arm delay (ends
         #               102.870 s); back to CHARGER at 94.324 s
         #   6582.624 s  Low Power, evap 0, chg_max 0.0 A, soc 100 -> accepted
         #   34215.969 s handle pull (plug flags drop, shutdown source 11)
         #   34217.348 s STAND_BY
         # P1a: the transient changes nothing (MONITOR from establishment
         # until the accept). P1b: the accept, TERMINATED. P1c: the VCU's
         # 7.7 h hold passes byte-identical in TERMINATED, no trip (spec 3:
         # every Low Power after the arm delay with the flag clear is
         # accepted and forwarded untouched). P1d: the handle pull leaves
         # it TERMINATED with no trip, PASSTHROUGH on the STAND_BY (6.1).
         # Windows +/- 0.5 s, as on above_ceiling_start.
         dict(modified=0, synthesized=0,
              must_event=r"LOW_POWER accepted",
              must_not_event=r"LOW_POWER overridden",
              state_events=[("MONITOR", r"charge established", 27.4, 28.4),
                            ("TERMINATED", r"LOW_POWER accepted",
                             6582.1, 6583.1),
                            ("PASSTHROUGH", r"session over",
                             34216.8, 34217.9)],
              state_path=[("PASSTHROUGH", None, None),
                          ("MONITOR", 27.4, 28.4),
                          ("TERMINATED", 6582.1, 6583.1),
                          ("PASSTHROUGH", 34216.8, 34217.9)],
              final_state=("PASSTHROUGH",))),

    Case("above_ceiling_start",
         "Plugged in at 83 % with the evap flag up (spec 7): CHARGER with a "
         "0 A setpoint, Low Power 3 s after it, the pack draining through the "
         "hold, handle pulled at 58 s. The core must arm without a net "
         "charging current, see the hold with the gate satisfied, wait out "
         "the 75 s arm delay (which the handle pull cuts short), go "
         "transparent on the charger's plug-out report at 57.9 s and to "
         "PASSTHROUGH on the real STAND_BY at 59 s -- nothing modified "
         "(spec 9, user 2026-10-08).",
         dict(modified=0, synthesized=0,
              must_event=r"waiting out the arm delay",
              must_not_event=r"LOW_POWER (?:overridden|accepted)",
              # spec 9 (2026-10-08): the two transitions, in order, each
              # within +/- 0.5 s of the spec's time (capture time)
              state_events=[("TERMINATED", r"plug out", 57.4, 58.4),
                            ("PASSTHROUGH", r"session over", 58.5, 59.5)],
              # 2026-10-09: the same, read from core.state; established
              # at 9.101 s by capture_timeline.py
              state_path=[("PASSTHROUGH", None, None),
                          ("MONITOR", 8.6, 9.6),
                          ("TERMINATED", 57.4, 58.4),
                          ("PASSTHROUGH", 58.5, 59.5)],
              final_state=("PASSTHROUGH",))),
]

BY_NAME = {c.name: c for c in CASES}


def read_case(case, verbose=True):
    """The case's capture through its pin -> (Capture, None), or (None, why
    refused)."""
    pin = capture_pins.REGRESS_PINS.get(case.name)
    if pin is None:
        return None, "no pin in capture_pins.REGRESS_PINS (spec 9.1)"
    t0 = time.time()
    try:
        cap = replay.open_capture(pin["capture"])
    except Exception as e:
        # the reader's own refusal, by name: its module is loaded by the
        # call above. Anything else is a fault of the harness.
        if type(e).__name__ != "CaptureError":
            raise
        return None, "capture refused (spec 9.1): %s" % e
    if verbose:
        print("   capture %s: %d frames read, its pin, %.0f s"
              % (pin["capture"], len(cap), time.time() - t0))
    return cap, None


def check_state_events(events, want):
    """-> (ok, why). `events` is the replay's [(t_ms, state, text)]; `want`
    a list of (state, regex, t_lo_s, t_hi_s) that must occur IN ORDER: for
    each, the first event after the previous match whose state is `state`
    and whose text matches must fall inside [t_lo_s, t_hi_s]."""
    i = 0
    got = []
    for st, rx, lo, hi in want:
        while i < len(events) and not (events[i][1] == st
                                       and re.search(rx, events[i][2])):
            i += 1
        if i >= len(events):
            return (False, "no %s event matching /%s/ after %s"
                    % (st, rx, "; ".join(got) or "the start"))
        t = events[i][0] / 1000.0
        if not lo <= t <= hi:
            return (False, "%s /%s/ at %.1f s, outside %.1f-%.1f s"
                    % (st, rx, t, lo, hi))
        got.append("%s at %.1f s" % (st, t))
        i += 1
    return (True, "in order: " + "; ".join(got))


def check_state_path(states, want):
    """-> (ok, why). `states` is the replay's [(t_ms, state)] -- the state
    the capture starts in, then every change, read from core.state.
    `want` is the WHOLE path: [(state, t_lo_s, t_hi_s)], the first entry
    being the starting state (its window ignored, give None). The path must
    match exactly -- no state added, none missing -- and each entry after
    the first must begin inside its window. Unlike check_state_events this
    does not read the core's own log, so a transition the core makes
    without logging it (a stray SAFE, a brief OVERRIDE) fails the path."""
    got = " -> ".join("%s@%.1f" % (s, t / 1000.0) for t, s in states)
    if [s for _, s in states] != [w[0] for w in want]:
        return (False, "path %s, want %s"
                % (got or "(empty)", " -> ".join(w[0] for w in want)))
    for (t, s), (ws, lo, hi) in list(zip(states, want))[1:]:
        if not lo <= t / 1000.0 <= hi:
            return (False, "%s began at %.3f s, outside %.1f-%.1f s (path %s)"
                    % (s, t / 1000.0, lo, hi, got))
    return (True, "path " + got)


def run_case(case, args):
    cap, err = read_case(case)
    if err:
        return [(False, err)], None
    core = M.InterposerCore(M.Config(), now_ms=0)
    t0 = time.time()
    try:
        res = replay.replay_offline(cap, core, progress=args.progress or None,
                                    ids=replay.CHARGE_CONTROL_IDS)
    except Exception as e:
        if type(e).__name__ != "BusUnresolved":
            raise
        # refused, not guessed: the powertrain bus is not identified
        return [(False, "powertrain bus: %s" % e)], None

    # spec 8.3: the name, then a= b= c=, as the board and interposer_sim
    # write it (the values left the name at 7078b5e / 817f7cf)
    evtext = "\n".join("%8.1fs [%s] %s a=%d b=%d c=%d"
                       % ((ev[0] / 1000.0, ev[1], ev[2]) + tuple(ev.fields()))
                       for ev in res["events"])
    checks = []
    # spec 9.1: the stream the core was fed must match its pin, as the
    # capture did when it was read
    probs = capture_pins.check_regress(case.name, res["stimulus_sha256"],
                                       res["frames_in"])
    checks.append((not probs, "; ".join(probs) if probs else
                   "pinned stimulus (spec 9.1): the capture and the %d-frame "
                   "stream %s match their pins"
                   % (res["frames_in"], res["stimulus_sha256"][:16])))
    e = case.expect
    if "modified" in e:
        checks.append((res["modified"] == e["modified"],
                       "forwarded stream byte-identical to the capture "
                       "(%d modified)" % res["modified"]))
    if "min_modified" in e:
        checks.append((res["modified"] >= e["min_modified"],
                       "modified at least %d frame(s) (%d)"
                       % (e["min_modified"], res["modified"])))
    if "synthesized" in e:
        checks.append((res["synthesized"] == e["synthesized"],
                       "synthesised no frames (%d)" % res["synthesized"]))
    if "must_event" in e:
        checks.append((re.search(e["must_event"], evtext) is not None,
                       "event matches /%s/" % e["must_event"]))
    if "must_not_event" in e:
        checks.append((re.search(e["must_not_event"], evtext) is None,
                       "no event matches /%s/" % e["must_not_event"]))
    if "state_events" in e:
        ok, why = check_state_events(res["events"], e["state_events"])
        checks.append((ok, "state transitions: %s" % why))
    if "state_path" in e:
        ok, why = check_state_path(res["states"], e["state_path"])
        checks.append((ok, "state path (core.state, not the log): %s"
                       % why))
    if "final_state" in e:
        want = e["final_state"]
        got = M.STATE_NAMES[core.state]
        checks.append((got in want, "final state in %s (was %s)" % (want, got)))

    return checks, dict(res=res, events=evtext, secs=time.time() - t0,
                        core=core)


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("case", nargs="*")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--progress", type=int, default=0,
                    help="print a line every N frames")
    args = ap.parse_args()

    if args.list:
        for c in CASES:
            print("%-14s %s" % (c.name, c.why))
        return 0
    names = args.case or ([c.name for c in CASES] if args.all else [])
    if not names:
        ap.error("give a case name, --all, or --list")

    allok = True
    for n in names:
        c = BY_NAME[n]
        print("\n=== %s ===" % n)
        print(c.why)
        checks, info = run_case(c, args)
        if info:
            r = info["res"]
            print("   powertrain bus: %s" % r["bus_why"])
            print("   %d frames in, %d->charger, %d->vehicle, %.0f s"
                  % (r["frames_in"], r["to_charger"], r["to_vehicle"], info["secs"]))
            for line in info["events"].splitlines():
                print("   " + line)
            if r["first_modified"]:
                t, a, b = r["first_modified"]
                print("   first modification at t=%.1fs: %s -> %s" % (t, a, b))
        ok = all(x[0] for x in checks)
        for good, text in checks:
            print("   [%s] %s" % ("PASS" if good else "FAIL", text))
        allok = allok and ok
    print("\n%s" % ("ALL REGRESSIONS PASSED" if allok else "SOME REGRESSIONS FAILED"))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
