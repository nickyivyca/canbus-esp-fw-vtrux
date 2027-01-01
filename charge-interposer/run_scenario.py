"""Orchestrate the three-way bench: vehicle_sim | interposer_sim | charger_sim.

Starts all three processes on isolated virtual segments, runs a named scenario
to completion, and checks what happened against what should have happened.

    python3.13 projects/vtrux/tools/interposer/run_scenario.py --list
    python3.13 projects/vtrux/tools/interposer/run_scenario.py evap-override
    python3.13 projects/vtrux/tools/interposer/run_scenario.py --all

Each scenario pairs a vehicle/charger configuration with assertions over the
interposer's event log and the vehicle's final pack state. `evap-bypass` is the
control: identical to `evap-override` but with the state machine disabled, so
the pair shows the intervention is what moved the outcome and not the bench.
"""

import argparse
import bisect
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PY = sys.executable

sys.path.insert(0, str(HERE))

# The interposer trips if either side goes quiet for bms_stale_ms/chg_stale_ms
# of SIMULATED time, so --time-scale divides the wall-clock budget the bench has
# to keep the frames flowing: 500 ms of simulated silence is only 500/S ms of
# real time. At S=20 that is 25 ms, and a Python simulator sharing a machine
# with anything else will miss 25 ms -- both emulated runs on 2026-09-12 tripped
# "charger frames stale" within seconds while a hardware scenario was running on
# the same box. The sims make it worse: MAX_CATCHUP bounds how many missed
# periods they replay, so past 8 periods behind they SKIP frames outright,
# manufacturing exactly the gap that trips the watchdog.
_STALE_MS = 500             # spec 6: 500 ms, both sides (a literal, not Config)
TIME_SCALE_WARN_MS = 50.0    # wall-clock jitter the bench should tolerate


class Scenario(object):
    def __init__(self, name, why, vehicle, charger=(), interposer=(),
                 timeout=600, expect=(), board_reset_at_s=None):
        self.name = name
        # --external-interposer only: reset the BOARD this many seconds
        # after vehicle_sim starts, and prove it (board_reset_proof). The
        # simulated run ignores it: there the session is made old by the
        # charger's pilot timer alone (reviewer, 2026-10-13).
        self.board_reset_at_s = board_reset_at_s
        self.why = why
        self.vehicle = list(vehicle)
        self.charger = list(charger)
        self.interposer = list(interposer)
        self.timeout = timeout
        self.expect = list(expect)


# --- expectation helpers ---------------------------------------------------

# Spec 8.3 event fields (7078b5e / 817f7cf): TRIP carries its reason as a=
# code. The codes are the published interface's -- intp_trip_reason's
# comment in vtrux-interposer-diag.dbc -- not machine.py's; test_scorer_wiring
# checks this table against that comment.
TRIP_CODE = {"vmax over hard ceiling": 1, "cell_overvolt": 2, "BMS EPO": 4,
             "BMS alarm TYPE3": 5, "HVIL open": 6,
             "contactors not closed": 7, "charger fault": 8,
             "charger out of state 12": 9, "BMS frames stale": 10,
             "charger frames stale": 11, "override exceeded the 6 h cap": 12}


# Spec 3 (A3): booted into a running session; a= the pilot minutes.
BOOT_LOCKED = (r"booted into a session already running: PASSTHROUGH until "
               r"the next session boundary a=\d+ ")


# Spec 8.3 / 6: the VCU's flow drop, in the shared form. The board printed
# it with no fields when all three were 0 (item 6, c336a7aa) and a
# substring key passed it; now a missing field fails (reviewer, 2026-10-14).
FLOW_DROP = r"VCU dropped the flow bit: [^\n]*? a=-?\d+ b=-?\d+ c=-?\d+"


def trip(reason):
    """The TRIP event line for one reason: `TRIP a=<code> ` -- the space
    stops a=1 matching a=10..12."""
    return r"TRIP a=%d " % TRIP_CODE[reason]


def ev(pattern):
    """An interposer event log line must match."""
    return ("intp_event", pattern)


def no_ev(pattern):
    return ("intp_no_event", pattern)


def ev_after(first, second):
    """`second` must appear in the interposer log AFTER `first`.

    Written for the restart scenarios (spec 9, A5), where a plain ev() is
    not an assertion at all: the run contains two charge sessions, so
    /LOW_POWER overridden/ matches the FIRST one and passes whether or not
    the second session ever armed -- which is the entire point of the test.
    The first version of restart-after-standby reported PASS on that line
    while the second session had not happened, because the vehicle sim had
    already exited."""
    return ("intp_event_after", (first, second))


def final_state(name):
    return ("intp_final_state", name)


def soc_at_least(v):
    return ("veh_soc_min", v)


def soc_at_most(v):
    return ("veh_soc_max", v)


def vmax_at_most(v):
    return ("veh_vmax_max", v)


def current_at_most(v):
    """Peak charge current the pack ever saw, from the vehicle sim's log.

    THE PLANT, NOT THE CORE. charger_sim clamps delivered current to its EVSE
    figure whatever it is commanded, so this cannot fail on a core that
    commands too much. What the core commands is checked frame by frame by
    the trace invariants (rule 5 of test_invariants.py), which run on every
    scenario that records a trace.
    """
    return ("veh_current_max", v)


def veh_ev(pattern):
    """A VEHICLE-sim log line must match.

    Needed once the VCU stopped being a thing that just quits: the hold, the
    flow-bit drop and the STAND_BY close-out are all VCU decisions, and they are
    only visible in the vehicle log.
    """
    return ("veh_event", pattern)


def spread_at_release_at_least(mv):
    """Cell spread (mV) AT THE RELEASE, from the core's own "top of charge
    reached" event.

    The truck reports one clamped pack SoC, so "terminated below full" is
    only observable through the spread and the weakest cell (spec 9). These
    two checks guard the SCENARIO, not the core: they prove the simulated
    pack really was imbalanced and really did end on the BMS's permission,
    so a change to the pack model cannot quietly turn this into a balanced
    run that still passes.

    Read at the release, not at the unplug (C2). The unplug is the end of
    the session -- minutes of hold later, with the pack relaxing the whole
    time -- so a number taken there describes something else. The core is
    the only thing that knows when the release happened AND is looking at
    the pack when it does, which is why it reports vmin alongside vmax.
    """
    return ("intp_spread_at_release_min", mv)


def vmin_at_release_at_most(v):
    """Weakest cell (V) at the release, same source."""
    return ("intp_vmin_at_release_max", v)


def release_on_leader(before_soc_100=False):
    """Spec 5.1 (47c31278): the release is on the leader cell, bcm_cell_vmax
    at or above 3585 mV -- read from the core's own "top of charge reached"
    line, which carries the vmax it released on.

    `before_soc_100` (spec 9, the high-cell scenarios, user 2026-10-10):
    and it came "before the BMS's SoC reaches 100 %". The SoC is the one on
    the bus (vehicle_sim logs the first bcm_soc of 100); the release is
    bounded by the first 0x7F4 reporting HOLD, which can only be later than
    the release itself. So the check is conservative: it can fail a release
    in the last diag period before 100 %, never pass one after it."""
    return ("leader_release", bool(before_soc_100))


def chg_ev(pattern):
    """A CHARGER-sim log line must match. The harness ignored this log
    entirely until 2026-10-03 (C2), so nothing checked what the charger
    actually did -- which is the only place a release can be seen landing."""
    return ("chg_event", pattern)


def released_into_hold():
    """Spec 5.2 / 9: the release put the charger into the VCU's own hold.

    Rev 4 (2026-10-10, spec 47c31278, agreed with the reviewer): the
    setpoint at the charger's mode-3 entry is no longer held to a 1.0-4.0 A
    "hold band". The band was the harness's own, set when the release came
    at chg_max <= 3.0 A; spec 9 does not ask for it, and since the release
    keys on the leader the entry setpoint is the override's last command --
    at least the 6.10 A floor -- so it failed every release. Every hold
    frame's setpoint is judged by test_invariants rule 6 instead (0 A to
    the cap, the stepping law, the 0.3 s gate).

    Rev 3 (2026-10-09, spec 5.2 HOLD): the release is the interposer log's
    [HOLD] RELEASE, and a RELEASE logged in any other state is refused
    ("core in HOLD", spec 9).

    ANCHORED TO THE CORE'S RELEASE (rev 2, 2026-10-05). Take the
    interposer log's RELEASE; from the CHARGER's log, at or
    after that second and before the handle pull, there must be exactly
    ONE entry into mode 3, from mode CHARGER, in state 12, with no
    further mode change until the pull.

    Entries BEFORE the release are legal, and are reported in the
    why-string rather than skipped. Above the ceiling (spec 7, the 83 %
    start) the VCU commands Low Power during the 75 s arm delay and spec
    3 requires it to reach the charger untouched, so a correct run enters
    mode 3 twice.

    Rev 1 latched the first entry anywhere in the log, so on that
    scenario it read the override's return to CHARGER as the charger
    leaving the hold, and failed a correct run -- while passing the eight
    79 % scenarios, where Low Power only arrives at the ceiling with the
    override already in place and there is just one entry. Anchoring to
    the LAST entry instead would have been the easy fix and the wrong
    one: it would pass a charger that left the hold after the release and
    came back, which is close to the defect below.

    Both logs carry the host wall clock at 1 s resolution, so a
    transition in the same second as the release counts as at the
    release. See _stamped() for the midnight case.

    Checking that the core reached TERMINATED cannot see this fail, and this
    failing is precisely the defect spec 4.1 was written after: the charger
    never heard the VCU's Low Power, because we had rewritten its only
    burst and page 00 is sent only on change, so it sat in CHARGER mode
    after the release with no second chance to learn otherwise.

    Note what is NOT checked: the override's own mode phase. The charger
    sees mode CHARGER continuously from plug-in to release -- our rewrite is
    not a transition -- so there is nothing in its log to mark the override
    beginning. A first version looked for one and failed on a correct run.

    test_released_into_hold.py mutates a real charger log once per clause
    and requires each to be rejected for its own reason.
    """
    return ("chg_released_into_hold", None)


def repeat_bursts():
    """Spec 4.1: every repeat is 60 frames (BURST_FRAMES; 20 until
    2026-12-28, user) -- 60 announced, and 60 sent unless one of the spec's
    three reasons ended it early.

    Two halves, because either alone passes while the other is broken: each
    REPEAT event must say 60, and the final `synth` must account for 60 x the
    number of REPEAT events. A core that logged 60 and sent 5 passes the
    first; a core that logged 5 and sent 5 passes the second.

    The one exception, and it is the spec's: "A page-00 frame from the VCU
    during a repeat ends the repeat; the VCU's frame is the truth." A burst
    the VCU superseded may end at any count, witnessed from the VEHICLE log
    rather than from the core's own account of itself. See _repeat_bursts()
    for why the tolerance cannot be a threshold, and
    test_repeat_bursts.py for the mutations that pin what must still fail.

    What this CANNOT see is a frame built, counted and then dropped before
    it reached the bus -- B-1, where `synth` read 20 and 19 frames went out
    (the repeat was 20 frames then). `synth` is incremented by the core, and
    the scenario reads the core's own tally. test_machine.py counts the
    emitted frames instead, which is the half that caught B-1.
    """
    return ("intp_repeats", None)


def release_repeat_complete():
    """Spec 9, the termination scenarios: "the repeat logged as COMPLETE
    with 60 frames sent (8.3)".

    The repeat is the one the release starts (4.1: the VCU's own Low Power).
    repeat_bursts() accepts any end that has its witness, so a release
    repeat that a later page 00 cut short passes it. Spec 9 asks more of
    these scenarios. Every one that asks for released_into_hold() gets this
    check (below the scenario list; tester, 2026-12-28).
    """
    return ("intp_release_repeat_complete", None)


# Spec 4.1's early ends, as the core logs them (8.3): REPEAT ended a=<sent>
# b=<announced> c=<reason>, reason 0 complete, 1 superseded by the VCU's
# page 00, 2 abandoned on a session reset, 3 replaced by a new repeat
# (REPEAT_END_REASONS). The coverage-gap scenarios (tester, 2026-10-16)
# each REQUIRE their named end, because a race that went the other way
# (the burst finishing first) would otherwise pass every other check and
# show nothing. The per-burst scorer (repeat_bursts) still judges
# each end on its own witness.
SHORT_SENT = r"a=(?:[1-5][0-9]|[0-9])"     # 0-59 of 60


def repeat_ended(code, short=True):
    """A REPEAT ended line with reason `code` must be in the interposer log,
    with fewer than 60 sent when `short` (all 60 for code 0)."""
    sent = SHORT_SENT if short else r"a=60"
    return ev(r"REPEAT ended %s b=60 c=%d\b" % (sent, code))


def fault_or_flow_first(override=False):
    """A charger internal fault that the VCU also closes out (spec 6, the
    reviewer's reading of 2026-10-08): EITHER order is spec-correct.

    The fault flags trip the core; the VCU's flow drop makes it transparent;
    whichever reaches the core first decides, and the scenario must follow
    the inputs rather than pick a winner. On the truck the flags come first
    in 18 of 19 source-3 endings (charger_fault_flag_timing.txt), so that is
    the sim's default; the "-flow-first" variants force the other order.
    Judged from the logs:
      - which came first in the core's own log: TRIP with the charger-fault
        code (a=8) or
        FLOW_DROP (the shared form, a= b= c=);
      - that it fits the inputs as they reached the core: a TRIP needs the
        flagged mux-3 page to have arrived before the flow drop; going
        transparent needs the flow drop to have arrived first -- and nothing
        may trip after it;
      - nothing rewritten after that first event (0x7F6 frozen from the
        first 0x7F4 reporting SAFE or TERMINATED);
      - with `override`, the 4.1 repeat is required only when the trip came
        first (a flow drop needs no repeat, A5).
    The end in PASSTHROUGH at the STAND_BY is the scenario's own
    final_state / veh_ev checks. The input order is read from the core's
    own flight trace (fault_and_drop_order), the one clock both inputs share;
    a board run has no trace and fails this check rather than guess."""
    return ("fault_or_flow_first", bool(override))


# The VCU's flow drop leads the fault flag on the wire by at least this in
# a case that forces the flow-first order (the charger-interposer reviewer,
# 2026-11-07, after run 2a 0d0d's fault-during-override-flow-first got the
# flag first: VOID, a harness flaw).
FORCED_ORDER_MIN_GAP_S = 0.150

# The lead the two "-flow-first" cases give charger_sim: the flag raised
# 0.8 s AFTER the state edge. charger_sim sends 0x18FFD4C0 one page per
# 100 ms, mux 0 -> 1 -> 2 -> 3, so the edge (mux 0) reaches the wire up to
# 0.4 s after it is set, and the flag (mux 3) at the first mux-3 slot after
# it is set; mux-3 slots fall 0.3 s + k x 0.4 s after the edge's mux-0
# slot. The VCU drops flow 0.45 s after it sees the edge, on its next
# 50 ms page-00 send (0.454 s in 0d0d, 0.475 s in 6019). A lead of 0.5 s
# lands the flag in the 0.3 s or the 0.7 s slot by phase: 0d0d flag first
# by 152.8 ms, 6019 flow first by 226.6 ms. 0.8 s puts it in the 0.7 s
# slot or later at every phase, 0.1 s clear of the 0.3 s slot: the flow
# drop leads by 0.7 - r or 1.1 - r, at least 0.15 s with r up to 0.55 s
# (0.45 s, the page cadence and 50 ms of jitter), 0.225-0.646 s at the
# measured r. The spec's outcome after a flow drop does not depend on how
# much later the fault comes (spec 6, A5: transparent, nothing can trip;
# after the STAND_BY, PASSTHROUGH and not armed).
FLOW_FIRST_LEAD_S = -0.8


def forced_order(first="flow", min_gap_s=FORCED_ORDER_MIN_GAP_S):
    """A PREMISE for a case that forces which input reaches the core first:
    `first` ("flow" or "trip") led the other by at least `min_gap_s`, as
    fault_or_flow_first() reads the order (the PCAN witness on a board, the
    core's flight trace in emulation), the gap printed. If it did not hold,
    the case did not exercise what it names, and run_scenario reports it
    NOT EXERCISED (bench_suite's scenario_judge: VOID), never PASS or FAIL
    (ACCEPT-SPEC A11; the charge-interposer reviewer, 2026-11-07)."""
    return ("forced_order", dict(first=first, min_gap_s=float(min_gap_s)))


def diag_frames_ok():
    """Spec 8.2: the diagnostics, decoded from the CAN FRAMES.

    Replaces the old serial-text check (C2), which read `diag ... schema=N`
    out of interposer_sim's stdout. Three things were wrong with that: the
    board under --external-interposer prints the line but a truck build does
    not print at all (spec 8.3), it never looked at the firmware version, and
    it tested the formatter rather than the frames anyone would decode a real
    log with.

    The frames are read from the VEHICLE sim's log, which taps the segment
    they are transmitted on, so this check is identical for the bench and for
    a real board.
    """
    return ("diag_frames_ok", None)


# Spec 3, the arm delay and the VCU's start-up transient (S:339-349; the
# user's Q4 ruling, 2026-12-08: B1 runs only in the scenarios that ask for
# it; the charge-interposer reviewer's five b1- scenarios, 2026-12-08).
# Every time is read off ONE clock, the vehicle sim's: its VCU lines and the
# 0x7F4 frames it taps off the segment (a frame on every core state change,
# spec 8.2, logged at once with its sim time to 0.1 s).
ARM_DELAY_S = 75.0
# "Not before 75 s": the 0x7F4 times are logged to 0.1 s, and the core's
# clock and the vehicle sim's are two processes' wall clocks with their
# stalls subtracted. 0.2 s covers both; a core that decides 0.3 s early
# fails.
ARM_EARLY_S = 0.2
# "At 75 s": the decision is evaluated on every tick (spec 3), and the state
# frame goes out at the change; 1.5 s is the tester's bound for both.
ARM_LATE_S = 1.5
# The re-arm after the VCU's return to CHARGER needs the charger observed in
# state 12 again: its reset on the mode change is 0.8-1.2 s (spec 3, 7),
# then the charger-state debounce. 5 s is the tester's bound.
REARM_MAX_S = 5.0
# What the run must cover after the last event a b1- judge times, so the
# core is seen to hold its state, not just to have held it at the end.
B1_AFTER_S = 5.0
# The VCM model's log lines start "VCM: " from shared/models 2026.12.28.12,
# and "VCU: " before it. The saved logs hold the older form, so each pattern
# here and below (VCU_PAGE00, VCU_BOUNDARY) reads both.
B1_LP = re.compile(r"VC[UM]: start-up transient, CHARGER_LOW_POWER at "
                   r"t=([\d.]+)s for ([\d.]+) s")
B1_BACK = re.compile(r"VC[UM]: start-up transient over, CHARGER at "
                     r"t=([\d.]+)s")
VCU_FLOW_DROP = re.compile(r"VC[UM]: dropping energy flow")
# B1's hold in the vehicle log: its two lines are the sim's step times, so
# the hold read from them is the setting to one step and one frame slot.
B1_HOLD_TOL_S = 0.1


def b1_transient(hold_s):
    """A PREMISE for the b1- scenarios: the VCU's start-up transient ran as
    the scenario sets it, read from the vehicle sim's log. `hold_s` None:
    no transient at all (B1 off). Otherwise one Low Power, held hold_s
    +/- B1_HOLD_TOL_S, then CHARGER, unless the run ends first. If it did not
    hold, the case did not exercise what it names: NOT EXERCISED (VOID),
    never PASS or FAIL. The transient's shape against the captures is
    fid-startup-transient's (the pinned shared/models' fidelity check B1)."""
    return ("b1_transient", None if hold_s is None else float(hold_s))


def arm_delay(outcome):
    """Spec 3, the arm delay against the start-up transient, from the
    0x7F4 frames and the VCU's lines on the vehicle sim's one clock.
    `established` is the first 0x7F4 reporting MONITOR (it must read 0 s in
    the state, so it is the state-change frame).
      "none": the core never leaves MONITOR, `modified` (0x7F6) does not
        move, and the run goes on past the delay's end and past the
        VCU's return to CHARGER by B1_AFTER_S. A Low Power inside the delay
        reaches the charger untouched (A7).
      "terminated": the core's first state after MONITOR is TERMINATED,
        ARM_DELAY_S after `established` (-ARM_EARLY_S, +ARM_LATE_S), while
        the transient still holds; then MONITOR again at the VCU's return
        to CHARGER with the flow bit on (not before it, within
        REARM_MAX_S), held to the end, with at most a PASSTHROUGH between
        them, not before that return (spec 6.1: the command makes the core
        re-armable, and it arms on an observed charge); `modified` does not
        move.
      "override": the core's first state after MONITOR is OVERRIDE, at
        ARM_DELAY_S after `established` (same window), while the transient
        still holds; `modified` does not move before it."""
    assert outcome in ("none", "terminated", "override"), outcome
    return ("arm_delay", outcome)




def hold_follows_loads(band=(2.6, 3.3), settle_s=120.0, drop_exempt_s=2.0):
    """Spec 9, the hold after the release on the parts truck (user,
    2026-10-08; tester, 2026-10-09). Three assertions, all read from the
    scenario's flight trace -- the core's one clock -- replayed through
    machine.py (hold_series_from_trace):

      1. "the pack current is never above bcm_chg_max except within 2 s of
         a load drop the scenario injects, or of a fall in bcm_chg_max"
         (the fall added by the user, spec 75b154da86487dc1): every 0x410
         bcm_ibat in HOLD against the latest 0x420 bcm_chg_max, a drop or
         a fall exempting [t, t + drop_exempt_s]. A fall is a 0x420 whose
         value is below the previous 0x420's;
         Spec 05999682 (user, 2026-10-12) adds "or within 30 s of the
         hold's entry ...: every frame in that window is exempt, however
         soon the walk-down ends": [entry, entry + 30 s] of every HOLD
         span, inclusive;
         Spec 826925f461768701 (user, 2026-10-13) replaces a load drop's
         fixed 2 s with its walk-down, read per the reviewer's rulings the
         same day: exempt from the drop until the first page-01 frame on
         which the setpoint holds or steps up (that frame is judged), or
         until no down step has come within 0.3 s plus one page-01 frame
         (inclusive) of the drop or the step before it
         (_walk_down_window); a fall in bcm_chg_max keeps its 2 s. And one
         count of bcm_ibat over chg_max passes (IBAT_COUNT_A, 0.025 A);
         Spec e5e29ccb0e0a4488 (user, 2026-12-31) counts that walk-down
         from "the first 0x410 that shows the drop" (_drop_shown_at): a
         hold or an up step before it ends nothing, and the first down step
         is timed from it. The exemption still opens at the drop;
      2. "the setpoint moves only in 0.1 A steps, at least 0.28 s apart,
         or by a clamp to the EVSE cap (5.2), and is never 0 A" (96dd3703;
         0.28 s from dfc11cbb, HOLD_STEP_GAP_MS): every page 01 sent to the
         charger in HOLD. A clamp is a move from above the spec 4 cap
         (test_invariants' Oracle, as rule 6) to exactly the cap; it is not
         a step and does not restart the cadence;
      3. "once bcm_chg_max is 0 A and the core is in HOLD, from whichever
         comes later, the setpoint is within 0.3 A of the VCU's own 2.9-3.0
         A [`band`] within 2 min [`settle_s`], and stays there until the
         first injected load step. A run in which bcm_chg_max never reaches
         0 A fails." (96dd3703)

    The injected steps are vehicle_sim's --aux-step lines ("12 V load
    step: X -> Y W at t=T s ..."); a step DOWN is a load drop. Each is
    placed at its sim time T mapped onto the trace's clock by one event
    vehicle_sim both logs with a sim time and puts on the wire: the 0x410
    on which bcm_soc first reads 100 (SOC100, series["soc100"]). NOT the
    trace's first bcm_chg_max of 0 A plus D (the rule before 2026-10-13):
    vehicle_sim times D from its internal chg_max reaching 0, which the
    encoded value reaches first -- 13.7 s apart on P3 at E6a. And not the
    bcm_ibat step either, since bcm_ibat is what clause 1 scores; instead
    each mapped step must find a bcm_ibat step of its sign (a drop raises
    the pack current) of at least IBAT_STEP_A within IBAT_STEP_WINDOW_MS
    (one 0x410 period plus 0.5 s), or it fails and exempts nothing
    (reviewer, 2026-10-13). test_scorer_wiring drives each clause to fail."""
    return ("hold_follows_loads", dict(band=band, settle_s=settle_s,
                                       drop_exempt_s=drop_exempt_s))


# --- spec 9, P3a: the simulation against the truck's own holds ------------
#
# Spec 9 (user, 2026-10-10): before the parts-truck hold scenario judges the
# core, the simulation is checked against the truck's full-charge holds,
# with the charger held at each hold's settled setpoint and the 12 V load
# set to that hold's. From 2026-12-28 the models and that check are the
# modeler's (shared/models, fidelity check FH, fid-full-charge-holds: the
# holds' figures in loads/records.json, its bands spec 9's). The gate stays
# the tester's and stays before the core is judged: it asks the pinned
# models' vtrux_models.fidelity.check.full_charge_holds() (the
# charge-interposer reviewer, 2026-12-28).


def p3a_sim_matches_holds():
    """Spec 9, P3a: the scenario fails before the core is judged if the
    simulation does not match the truck's holds (_p3a_check)."""
    return ("p3a", None)


def _p3a_check(charger=None, loads=None):
    """-> (ok, why). Spec 9's P3a gate: the pinned models' FH,
    vtrux_models.fidelity.check.full_charge_holds() (shared/models/
    charger/charger.md and loads/loads.md). Not ok also when FH's
    records.json is not its pin, or when the models cannot be loaded.
    `charger` and `loads` replace the model classes, for
    test_scorer_wiring's wrong models."""
    try:
        import shared_pin
        shared_pin.use_models()
        from vtrux_models.fidelity.check import full_charge_holds
    except Exception as e:                          # noqa: BLE001
        return (False, "the pinned models' FH could not be loaded: %s: %s"
                % (type(e).__name__, e))
    ok, why = full_charge_holds(charger, loads)
    return (bool(ok), "fid-full-charge-holds (shared/models %s): %s"
            % (shared_pin.read("shared/models")["tag"], why))


AUX_STEP = re.compile(r"12 V load step: ([\d.]+) -> ([\d.]+) W at t=[\d.]+s "
                      r"\(\+([\d.]+)s after chg_max reached 0 A\)")
# the same line's sim time, which hold_follows_loads maps onto the trace
AUX_STEP_AT = re.compile(r"12 V load step: ([\d.]+) -> ([\d.]+) W at "
                         r"t=([\d.]+)s \(\+")
# the cross-check on each mapped step (reviewer, 2026-10-13): a bcm_ibat
# change of the step's sign, at least this big, within this of its time.
# A 130 W step is ~0.49 A on the HV side (the loads model's hv_draw_a); the
# hold's own walk moves bcm_ibat 0.025 A a frame
IBAT_STEP_A = 0.1
# clause 1's tolerance (spec 826925f4, user 2026-10-13): one count of
# bcm_ibat, so +0.025 A over chg_max passes and +0.050 A fails
IBAT_COUNT_A = 0.025
IBAT_STEP_WINDOW_MS = 100 + 500


# One page-01 frame period in HOLD: the VCU's, 300 ms (2,999 of 2,999 gaps
# on P3's trace at E6a). Spec 826925f4's walk-down allows each down step
# 0.3 s plus one such frame; it matters only when a frame goes missing.
PAGE01_PERIOD_MS = 300
WALK_STEP_MS = 300 + PAGE01_PERIOD_MS
# Clause 2's cadence: steps "at least 0.28 s apart" (spec dfc11cbb, user
# 2026-10-13, option A); 0.3 s before it. Clause 1's walk-down bound above
# stays 0.3 s plus one frame.
HOLD_STEP_GAP_MS = 280


# A load drop's walk-down exemption opens this long BEFORE the drop's placed
# time (user, 2026-10-23, after c40b's evap-override-imbalanced-hold): with
# vehicle_sim logging both anchors at %.3f, the placed time is exact to the
# loop, so a frame carrying the step can land early only by the witness's
# stamp jitter -- 0x410 intervals 93..106 ms (+/- 7 ms) on the bench, and
# the bcm_soc 100 to step frame interval within 1 ms of whole periods over
# 764 s. c40b's frame landed 1 ms early only because both anchors were
# logged to 0.1 s. A frame 11 ms early, or one period early, is judged.
WALK_LEAD_MS = 10


def _drop_shown_at(ibat, drop):
    """-> the time of the first 0x410 that shows an injected load drop at
    `drop` (trace ms): the first whose bcm_ibat is at least IBAT_STEP_A
    above the 0x410 before it, from WALK_LEAD_MS before the drop to
    IBAT_STEP_WINDOW_MS after it. `drop` itself if there is none: the
    cross-check (_aux_steps_on_trace) then found the rise before the drop,
    so no later 0x410 is waited for."""
    ib = sorted(ibat)
    for (_ta, a), (t, b) in zip(ib, ib[1:]):
        if t > drop + IBAT_STEP_WINDOW_MS:
            break
        if t >= drop - WALK_LEAD_MS and b - a >= IBAT_STEP_A - 1e-6:
            return t
    return drop


def _walk_down_window(sp, drop, shown, ages=None):
    """-> (start, end, why): spec 9's exemption after an injected load drop
    at `drop` (trace ms), which the 0x410 at `shown` is the first to show
    (_drop_shown_at): from the drop until the first page-01 frame AFTER
    that 0x410 on which the setpoint HOLDS or STEPS UP (that frame is
    judged, not exempt), or until no down step has come within WALK_STEP_MS
    of that 0x410 or of the step before it (a gap of exactly WALK_STEP_MS
    still counts) (826925f4 and the reviewer's rulings, 2026-10-13; counted
    from that 0x410, not from the drop: user, 2026-12-31). A frame before
    it ends nothing: the core has not been told of the drop yet.

    `sp` is the hold's page-01 series [(t_ms, A)]. `ages` is the series'
    age410: a page 01 in the same ms as that 0x410 is after it only if its
    newest 0x410 is 0 ms old. Without `ages` (a wire record) the order
    inside one ms is not known, and such a page ends nothing."""
    ages = dict(ages or [])
    i = bisect.bisect_right([t for t, _a in sp], shown)
    if i and sp[i - 1][0] == shown and ages.get(shown) == 0:
        i -= 1
    prev = sp[i - 1][1] if i else None
    last = shown
    for t, a in sp[i:]:
        if t - last > WALK_STEP_MS:
            return (drop, last + WALK_STEP_MS + 1,
                    "no down step within %.1f s of the %s"
                    % (WALK_STEP_MS / 1000.0,
                       "first 0x410 that shows the drop" if last == shown
                       else "last step"))
        if prev is not None and a < prev - 0.025:
            last = t
        elif prev is not None and a > prev + 0.025:
            return (drop, t, "an up step")
        else:
            return (drop, t, "a hold frame")
        prev = a
    return (drop, last + WALK_STEP_MS + 1, "the setpoint series ends")


def _aux_steps_on_trace(series, veh_text, c0, wire_anchor=True):
    """-> (steps, problems, note) for hold_follows_loads: steps is
    [(t_ms, from_w, to_w, seen)] on the trace's clock, `seen` False when
    the bcm_ibat cross-check found no step there (such a step fails and
    exempts nothing); problems is a list; note says how they were placed.
    steps is None when they cannot be placed at all. `wire_anchor` False
    is the rule before 2026-10-13 (the trace's first chg_max 0 plus D, no
    cross-check), kept for test_scorer_wiring's can-fail."""
    found = AUX_STEP_AT.findall(veh_text)
    if not found:
        return [], [], None
    if not wire_anchor:
        return ([(c0 + int(round(float(d) * 1000)), float(a), float(b), True)
                 for a, b, d in AUX_STEP.findall(veh_text)], [],
                "placed at the trace's first chg_max 0 plus D")
    m = SOC100.search(veh_text)
    t_wire = series.get("soc100")
    if m is None or t_wire is None:
        return (None, ["1/3: %d injected load step(s) but no wire anchor to "
                       "place them on the trace (%s): the hold cannot be "
                       "judged" % (len(found), "vehicle_sim logged no "
                                   "bcm_soc 100" if m is None else
                                   "no 0x410 on the trace reads bcm_soc "
                                   "100")], None)
    off = t_wire - int(round(float(m.group(1)) * 1000))
    ib = sorted(series["ibat"])
    ibt = [t for t, _a in ib]
    steps, probs = [], []
    for a, b, ts in found:
        a, b = float(a), float(b)
        t = int(round(float(ts) * 1000)) + off
        sign = 1.0 if b < a else -1.0
        lo = max(bisect.bisect_left(ibt, t - IBAT_STEP_WINDOW_MS), 1)
        hi = bisect.bisect_right(ibt, t + IBAT_STEP_WINDOW_MS)
        seen = any(sign * (ib[k][1] - ib[k - 1][1]) >= IBAT_STEP_A - 1e-6
                   for k in range(lo, hi))
        if not seen:
            probs.append("1: the %.0f -> %.0f W load step at t=%.1f s (sim "
                         "t=%s s) has no bcm_ibat %s of %.2f A or more within "
                         "%.1f s of it, so it exempts nothing"
                         % (a, b, t / 1000.0, ts,
                            "rise" if sign > 0 else "fall", IBAT_STEP_A,
                            IBAT_STEP_WINDOW_MS / 1000.0))
        steps.append((t, a, b, seen))
    return (steps, probs,
            "steps placed by bcm_soc 100 (sim t=%s s, trace t=%.3f s, "
            "offset %+.3f s), each with its bcm_ibat step within %.1f s"
            % (m.group(1), t_wire / 1000.0, off / 1000.0,
               IBAT_STEP_WINDOW_MS / 1000.0))


def hold_series_from_trace(trace_path):
    """-> dict of the series hold_follows_loads judges, from a flight trace
    replayed through machine.py, or None if there is no trace:
      hold    [(t0_ms, t1_ms)] spans the core was in HOLD
      sp      [(t_ms, amps)] every page 01 sent to the charger in HOLD
      ibat    [(t_ms, A)] every 0x410 bcm_ibat
      chgmax  [(t_ms, A)] every 0x420 bcm_chg_max
      soc100  t_ms of the first 0x410 whose bcm_soc reads 100, or None:
              the wire anchor that places vehicle_sim's load steps
      spcap   [(t_ms, A or None)] the EVSE cap of spec 4 at each `sp`
              frame, by test_invariants' Oracle (the cap rule 6 uses):
              what clause 2's clamp is judged against (spec 96dd3703)
      age410  [(t_ms, ms)] at each `sp` frame, how long before it the
              newest 0x410 came: recorded beside the verdict at each load
              step (_ages_at_steps), and the order of a page 01 and a 0x410
              in the same ms (_walk_down_window)
      t_last  the trace's last time"""
    import machine as M                 # local: run_scenario stays light
    import protocol as P
    if not Path(str(trace_path)).exists():
        return None
    sys.path.insert(0, str(HERE))
    import test_invariants as TI
    bus = TI.Oracle()
    cfg = M.Config()
    lines = Path(str(trace_path)).read_text().splitlines()
    for line in lines:
        if line.startswith("K"):
            k, v = line[1:].split()
            setattr(cfg, k, int(v))
    core = M.InterposerCore(cfg, 0)
    out = dict(hold=[], sp=[], ibat=[], chgmax=[], spcap=[], soc100=None,
               age410=[], t_last=None)
    h0 = t410 = None
    t = 0
    for line in lines:
        p = line.split()
        if not p or p[0] == "K":
            continue
        t = int(p[1])
        if p[0] == "T":
            bus.observe("T", t, None, None)
            emitted = core.tick(t)
        else:
            arb, ext, d = int(p[2], 16), p[3] == "1", bytes.fromhex(p[4])
            bus.observe(p[0], t, arb, d, monitor=(core.state == M.S_MONITOR))
            if arb == 0x410:
                t410 = t
                dec = P.decode(P.EPRI, 0x410, d)
                v = dec.get("bcm_ibat")
                if v is not None:
                    out["ibat"].append((t, float(v)))
                if out["soc100"] is None and                         dec.get("bcm_soc", 0.0) >= 100.0:
                    out["soc100"] = t
            elif arb == 0x420:
                v = P.decode(P.EPRI, 0x420, d).get("bcm_chg_max")
                if v is not None:
                    out["chgmax"].append((t, float(v)))
            emitted = (core.on_charger_frame(arb, ext, d, t) if p[0] == "C"
                       else core.on_vehicle_frame(arb, ext, d, t))
        hold_now = M.STATE_NAMES[core.state] == "HOLD"
        if hold_now and h0 is None:
            h0 = t
        elif not hold_now and h0 is not None:
            out["hold"].append((h0, t))
            h0 = None
        if hold_now:
            for side, oid, _e, od in emitted:
                if side == M.TO_CHARGER and oid == M.CMD_ID and od and \
                        od[0] == 0x01:
                    out["sp"].append((t, P.dec_setpoint(od)[1]))
                    caps = bus.caps()
                    out["spcap"].append((t, caps[0] if caps else None))
                    if t410 is not None:
                        out["age410"].append((t, t - t410))
    if h0 is not None:
        out["hold"].append((h0, t))
    out["t_last"] = t
    return out


def _ages_at_steps(series, steps):
    """-> [note]: at each injected load step, the first page 01 at or after
    it, and the newest 0x410's age at that page. What clause 1 finds after a
    step depends on both, and they differ from run to run (the
    charge-interposer reviewer, 2026-12-29), so they are recorded beside the
    verdict. hold_phases.py judges the return over all of them."""
    out = []
    for t, a, b, _seen in steps:
        at = next(((tp, age) for tp, age in series.get("age410") or []
                   if tp >= t), None)
        if at is not None:
            out.append("the %.0f -> %.0f W step came %d ms before a page 01, "
                       "at which the newest 0x410 was %d ms old"
                       % (a, b, at[0] - t, at[1]))
    return out


def _hold_follows_loads(series, veh_text, band=(2.6, 3.3), settle_s=120.0,
                        drop_exempt_s=2.0, entry_grace_s=30.0,
                        _clamp_move=True, _anchor_later=True,
                        _entry_grace=True, _clamp_step=True,
                        _wire_anchor=True, _one_count=True,
                        _walk_down=True, _step_gap_ms=HOLD_STEP_GAP_MS,
                        _walk_lead=True, _from_shown=True):
    """-> (ok, why). See hold_follows_loads(). `_step_gap_ms` is clause
    2's cadence (300 = the rule before dfc11cbb). The underscored switches
    exist only for test_scorer_wiring's can-fail: False is the rule before
    spec 96dd3703 / 05999682 / 1d1fae8d (no clamp allowed as a move in
    clause 2; clause 3 anchored on chg_max 0 alone; no entry grace in
    clause 1; no clamp-plus-step frame in clause 2), and before the
    reviewer's 2026-10-13 ruling (the injected steps placed at the trace's
    first chg_max 0 plus D, with no bcm_ibat cross-check), and before spec
    826925f4 (clause 1 with no tolerance: one bcm_ibat count over fails;
    a load drop exempting a fixed 2 s rather than its walk-down), and
    before the user's 2026-10-23 ruling (`_walk_lead` False: the walk-down
    opens at the placed drop itself, not WALK_LEAD_MS before it), and
    before the user's 2026-12-31 ruling (`_from_shown` False: the walk-down
    counted from the drop, not from the first 0x410 that shows it)."""
    if series is None:
        return (False, "no flight trace -- the hold cannot be judged (a "
                       "board run has none)")
    if not series["hold"]:
        return (False, "the core was never in HOLD")
    probs, notes = [], []
    tol = 1e-6
    c0 = next((t for t, a in series["chgmax"] if a <= 0.0), None)
    if c0 is None:
        return (False, "bcm_chg_max never reached 0 A -- spec 9: such a run "
                       "fails")
    steps, step_probs, step_note = _aux_steps_on_trace(series, veh_text, c0,
                                                       _wire_anchor)
    if steps is None:
        return (False, "; ".join(step_probs))
    probs += step_probs
    if step_note:
        notes.append(step_note)
    # a step whose bcm_ibat step was not found exempts nothing
    drops = [t for t, a, b, seen in steps if b < a and seen]
    first_step = min([t for t, _a, _b, _s in steps], default=None)

    def in_hold(t):
        return any(a <= t <= b for a, b in series["hold"])

    # 1. pack current vs permission, exempting each injected load drop's
    # walk-down (spec 826925f4; before it, 2 s; counted from the first 0x410
    # that shows the drop: user, 2026-12-31) and 2 s after (spec
    # 75b154da) each fall in bcm_chg_max: the frame where the value goes
    # below the one before it, not every frame of the lower value, so a
    # pack held above a fallen chg_max past 2 s still fails
    ct = [t for t, _a in series["chgmax"]]
    falls = [t for (_ta, a), (t, b) in zip(series["chgmax"],
                                           series["chgmax"][1:])
             if b < a - tol]
    # spans exempt as [a, b]; a walk-down's end is the hold / up frame,
    # which is itself judged, so it is exempt as [a, b - 1 ms]; it opens
    # WALK_LEAD_MS before the placed drop (user, 2026-10-23)
    lead = WALK_LEAD_MS if _walk_lead else 0
    if _walk_down:
        shown = [_drop_shown_at(series["ibat"], d) if _from_shown else d
                 for d in drops]
        walks = [_walk_down_window(series["sp"], d, s, series.get("age410"))
                 for d, s in zip(drops, shown)]
        exempt = [(f, f + drop_exempt_s * 1000) for f in falls] + \
            [(a - lead, b - 1) for a, b, _w in walks]
    else:
        walks = shown = []
        exempt = [(d, d + drop_exempt_s * 1000) for d in drops + falls]
    # spec 05999682 (user, 2026-10-12, reading A): every frame within 30 s
    # of a hold's entry is exempt, however soon the walk-down ends
    entries = [h0 for h0, _h1 in series["hold"]] if _entry_grace else []
    # spec 826925f4 (user, 2026-10-13): one count of bcm_ibat over passes
    allow = IBAT_COUNT_A if _one_count else 0.0
    over = []
    n_grace = 0
    for t, ib in series["ibat"]:
        if not in_hold(t):
            continue
        i = bisect.bisect_right(ct, t) - 1
        if i < 0:
            continue
        cm = series["chgmax"][i][1]
        if ib > cm + allow + tol and not any(a <= t <= b
                                             for a, b in exempt):
            if any(e <= t <= e + entry_grace_s * 1000 for e in entries):
                n_grace += 1
                continue
            over.append((t, ib - cm))
    grace = (", nor %.0f s of the hold's entry" % entry_grace_s
             if _entry_grace else "")
    by = (" by more than one count (%.3f A)" % allow if allow else "")
    where = ("a load drop's walk-down or %.0f s of a chg_max fall"
             % drop_exempt_s if _walk_down else
             "%.0f s of a load drop or a chg_max fall" % drop_exempt_s)
    walked = "".join("; the walk-down after the drop at t=%.1f s (the first "
                     "0x410 that shows it: %+d ms) ended at t=%.1f s (%s)"
                     % (a / 1000.0, s - a, b / 1000.0, w)
                     for (a, b, w), s in zip(walks, shown))
    if over:
        probs.append("1: pack current above bcm_chg_max%s outside %s%s on %d "
                     "0x410 frame(s), first at t=%.1f s, by up to %.3f A%s"
                     % (by, where, grace, len(over), over[0][0] / 1000.0,
                        max(e for _t, e in over), walked))
    else:
        notes.append("1: pack current never above chg_max%s outside %s%s, "
                     "with %d load drop(s) and %d chg_max fall(s) (%d "
                     "frame(s) above it inside the entry grace)%s"
                     % (by, where, grace, len(drops), len(falls), n_grace,
                        walked))
    # 2. 0.1 A steps, >= 0.28 s apart (dfc11cbb), or a clamp to the EVSE
    # cap (spec 96dd3703), never 0 A. A clamp -- from above the cap to
    # exactly the cap -- is not a step: it is not size-checked and does not
    # restart the cadence (5.2, user 2026-10-12). A frame from above the cap
    # to the cap less 0.1 A is a clamp plus a down step taken from the cap
    # (spec 1d1fae8d, user 2026-10-13): one clamp and one 0.1 A step, held
    # to the cadence like any step, and the next step is timed from it
    # On a wire series the entry is judged too (5.2): the move from the
    # override's last setpoint to the first HOLD receipt, with entering the
    # hold counted as a step at the release, so the first 0.1 A step comes
    # >= 0.28 s after it (the release is the first HOLD 0x7F4, which 8.2
    # puts within 50 ms of the change).
    bad2 = []
    last_step = None
    nsteps = nclamps = ncombined = 0
    spcap = series.get("spcap") or []
    pairs = []
    for i, ((ta, a), (tb, b)) in enumerate(zip(series["sp"],
                                                series["sp"][1:])):
        if any(h0 <= ta and tb <= h1 for h0, h1 in series["hold"]):
            pairs.append((tb, ta, a, b, spcap[i + 1][1]
                          if i + 1 < len(spcap) else None, None))
    for h0, pre_t, pre_a in series.get("entry") or []:
        k = next((i for i, (t, _a) in enumerate(series["sp"]) if t >= h0),
                 None)
        if pre_t is not None and k is not None:
            tb, b = series["sp"][k]
            pairs.append((tb, pre_t, pre_a, b, spcap[k][1]
                          if k < len(spcap) else None, h0))
    pairs.sort(key=lambda p: (p[0], p[5] is None))
    for tb, ta, a, b, cap_b, release in pairs:
        if release is not None:
            last_step = release
        if abs(b - a) <= 0.025:
            continue
        if (_clamp_move and cap_b is not None and a > cap_b + 0.025
                and abs(b - cap_b) <= 0.025):
            nclamps += 1
            continue
        combined = (_clamp_step and cap_b is not None and a > cap_b + 0.025
                    and abs(b - (cap_b - 0.1)) <= 0.025)
        if combined:
            nclamps += 1
            ncombined += 1
        nsteps += 1
        if not combined and abs(abs(b - a) - 0.1) > 0.025:
            bad2.append("a %.2f A step at t=%.1f s" % (b - a, tb / 1000.0))
        if last_step is not None and tb - last_step < _step_gap_ms:
            bad2.append("steps %d ms apart at t=%.1f s"
                        % (tb - last_step, tb / 1000.0))
        last_step = tb
    zero = [t for t, a in series["sp"] if a <= 0.025]
    if zero:
        bad2.append("0 A on %d frame(s), first at t=%.1f s"
                    % (len(zero), zero[0] / 1000.0))
    if bad2:
        probs.append("2: " + "; ".join(bad2[:4]))
    else:
        notes.append("2: %d steps, each 0.1 A and >= %.2f s apart, and %d "
                     "clamp(s) to the EVSE cap, %d of them with a down step "
                     "taken from the cap in the same frame; never 0 A"
                     % (nsteps, _step_gap_ms / 1000.0, nclamps, ncombined))
    # 3. settled in band within settle_s of the LATER of chg_max 0 and the
    # core in HOLD (spec 96dd3703, user 2026-10-12), until the first step.
    # `_anchor_later` False is the rule before it: anchored on chg_max 0,
    # which must find the core already in HOLD.
    if _anchor_later:
        hold_c0 = [(a, b) for a, b in series["hold"] if b >= c0]
    else:
        hold_c0 = [(a, b) for a, b in series["hold"] if a <= c0 <= b]
    if not hold_c0:
        probs.append("3: not in HOLD when bcm_chg_max reached 0 A at t=%.1f "
                     "s, nor after it" % (c0 / 1000.0))
    else:
        a0 = max(c0, hold_c0[0][0])
        what0 = ("chg_max 0 A" if a0 == c0 else
                 "the hold's entry after chg_max 0 A")
        end = first_step if first_step is not None else hold_c0[0][1]
        end = min(end, hold_c0[0][1])
        if end - a0 < settle_s * 1000:
            probs.append("3: the window from %s (t=%.1f s) to %s "
                         "is %.1f s, shorter than the %.0f s allowed to "
                         "settle" % (what0, a0 / 1000.0, "the first load step"
                                     if first_step is not None and
                                     first_step <= hold_c0[0][1]
                                     else "the hold's end",
                                     (end - a0) / 1000.0, settle_s))
        else:
            c0 = a0                     # the settle clock runs from here
            lo, hi = band
            win = [(t, a) for t, a in series["sp"] if c0 <= t <= end]
            outs = [t for t, a in win if not lo - tol <= a <= hi + tol]
            if not win:
                probs.append("3: no page 01 sent between %s and the "
                             "window's end" % what0)
            else:
                if outs:
                    after = [t for t, a in win if t > outs[-1]]
                    t_in = after[0] if after else None
                else:
                    t_in = c0
                if t_in is None:
                    probs.append("3: the setpoint was outside %.1f-%.1f A at "
                                 "the window's end (t=%.1f s)"
                                 % (lo, hi, end / 1000.0))
                elif t_in - c0 > settle_s * 1000:
                    probs.append("3: the setpoint settled in %.1f-%.1f A "
                                 "%.1f s after %s (t=%.1f s), later than "
                                 "%.0f s" % (lo, hi, (t_in - c0) / 1000.0,
                                             what0, c0 / 1000.0, settle_s))
                else:
                    notes.append("3: in %.1f-%.1f A %.1f s after %s "
                                 "(t=%.1f s), held to %s"
                                 % (lo, hi, (t_in - c0) / 1000.0, what0,
                                    c0 / 1000.0, "the first load step"
                                    if first_step is not None else
                                    "the hold's end"))
    ages = _ages_at_steps(series, steps)
    if probs:
        return (False, "; ".join(probs + ages))
    return (True, "; ".join(notes + ages))


def no_rewrite_after_release():
    """Spec 5.2 / 9: after the hold ends at the handle pull, nothing is
    rewritten -- "the core going to TERMINATED with all modification stopped
    at the flow drop or the plug-out report" (spec 9, eb9b9d13).

    NOT from the release itself (2026-10-09): since spec 5.2 the release
    enters HOLD, which rewrites page 01, so `modified` keeps moving through
    the hold by design. What the hold may rewrite (page 01 only, by the
    hold law) is judged frame by frame on the scenario's trace by
    check_invariants (test_invariants rules 2 and 6). The name is kept so
    the scenarios' expect lists and the goldens stay comparable.

    Read off `0x7F6` (the running `modified` count) in the vehicle log's
    diagnostic frames, from the first `0x7F4` that reports TERMINATED. Both
    numbers come from the same CAN stream, so there is no clock to align
    between two logs -- the previous version matched the RELEASE line in the
    interposer's wall-clock log against serial `diag` lines in the same log,
    which worked only because they were the same file.
    """
    return ("diag_no_rewrite_after_release", None)


# Endings (spec 5, 7, 9): the simulated VCU never ends a session on its own,
# and since 2026-09-19 neither does the interposer -- a release is
# transparency, after which the VCU's Low Power hold reaches the charger and
# lasts until the handle is pulled. charger_sim's --unplug-after-hold-s is
# that handle pull, timed from the charger entering mode 3 (which, in an
# override scenario, is the release). The VCU reacts to the charger leaving
# state 12 with flow 0 then STAND_BY, the BMS asserts EPO and opens the
# contactors, so every terminating scenario ends in PASSTHROUGH ("VCU mode 2,
# session over") and --stop-on-done ends the run shortly after that STAND_BY.
SCENARIOS = [
    Scenario(
        "evap-bypass",
        "Control run. Evap ceiling, state machine disabled: the truck must "
        "stop at 80 % exactly as it does today and sit in the hold until the "
        "handle is pulled.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "600"],
        interposer=["--bypass"],
        timeout=600,
        expect=[soc_at_most(82.5), no_ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                veh_ev(r"commanding STAND_BY")]),

    Scenario(
        "evap-override",
        "The point of the whole exercise: evap ceiling overridden, charge "
        "continues to a real top of charge, the core releases into our hold "
        "when the leader cell reaches 3585 mV (spec 5.1), and the handle "
        "pull closes the session out.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "600"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                no_rewrite_after_release(),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"charger left state 12"),
                veh_ev(r"commanding STAND_BY"),
                ev(r"session over"),
                final_state("PASSTHROUGH"),
                diag_frames_ok(),
                soc_at_least(99.5),
                vmax_at_most(3.610)]),

    Scenario(
        "evap-override-above-ceiling",
        "Plugged in at 83 % with evap pending (spec 7, the 83 % start): the "
        "VCU commands CHARGER with a 0 A setpoint and Low Power seconds later. "
        "The core must arm without a net charging current, wait out the 75 s "
        "arm delay without touching the (possible) startup transient, then "
        "override at 75 s and run to a real top of charge.",
        vehicle=["--evap", "--soc", "83", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "600"],
        timeout=600,
        expect=[ev(r"waiting out the arm delay"),
                ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                no_rewrite_after_release(),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok(),
                soc_at_least(99.5),
                vmax_at_most(3.610)]),

    # Spec 9 (user, 2026-10-10): "one with a slightly high cell and one with
    # a cell far out of family on the high side. Each asserts the release on
    # the leader (5.1) before the BMS's SoC reaches 100 %, no trip, and the
    # leader below 3610 mV through the hold." The sizes are the tester's: a
    # high cell releases before the bus SoC reads 100 only from about +1.2 %
    # (offline estimate, runs/p3_bms_soc_20261010T2240/), so +1.5 % is the
    # slight one; +5 % releases at ~96 % with the full 16 A still flowing.
    Scenario(
        "evap-override-high-cell",
        "Spec 9 / 5.1: one cell slightly high (+1.5 % of charge, on a 0.4 % "
        "family). The leader reaches 3585 mV before the BMS's SoC reads "
        "100 %, so the release is on it, with no trip and the leader under "
        "3610 mV through the hold.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--outlier-cell", "7", "--outlier-pct", "-1.5",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "600"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                release_on_leader(before_soc_100=True),
                no_rewrite_after_release(),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok(),
                vmax_at_most(3.610)]),

    Scenario(
        "evap-override-high-cell-far",
        "Spec 9 / 5.1: one cell far out of family on the high side (+5 % of "
        "charge, on a 0.4 % family), which no truck has shown. The leader "
        "reaches 3585 mV at ~96 % SoC with the full override current "
        "flowing; the release is on it, before the BMS's SoC reads 100 %, "
        "with no trip and the leader under 3610 mV through the hold.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--outlier-cell", "7", "--outlier-pct", "-5.0",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "600"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                release_on_leader(before_soc_100=True),
                no_rewrite_after_release(),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok(),
                vmax_at_most(3.610)]),

    Scenario(
        "evap-override-imbalanced",
        "The parts-truck pack under our override: 1.0 % spread with one cell "
        "2.5 % low (out of family on the low side, spec 9). The release is on "
        "the leader (5.1) with the weak cell still behind, visible as the "
        "spread and the weakest cell AT THE RELEASE (the reported SoC is "
        "clamped and cannot show it), with vmax never past 3.610 V.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "1.0",
                 "--outlier-cell", "7", "--outlier-pct", "2.5",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "600"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                release_on_leader(),
                spread_at_release_at_least(50.0),
                vmin_at_release_at_most(3.500),
                vmax_at_most(3.610)]),

    Scenario(
        "evap-override-imbalanced-hold",
        "Spec 9, the hold after the release (P3): the imbalanced parts-truck "
        "charge continues past the release into our hold, with the parts "
        "truck's 12 V load (266 W). The simulation is first checked against "
        "the truck's nine full-charge holds (P3a); then the hold must keep "
        "the pack at or under bcm_chg_max (2 s grace after a load drop or a "
        "fall in chg_max, and 30 s after the hold's entry), step 0.1 A at "
        "least 0.3 s "
        "apart or clamp to the EVSE cap, never to 0 A, and settle in "
        "2.6-3.3 A within 2 min of the later of chg_max reaching 0 A and "
        "HOLD, until the first injected load step. The 12 V load drops "
        "266 -> 136 W 300 s "
        "after chg_max first reaches 0 A and returns to 266 W at 600 s.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "1.0",
                 "--outlier-cell", "7", "--outlier-pct", "2.5",
                 "--p12-w", "266", "--aux-step", "300:136",
                 "--aux-step", "600:266",
                 "--stop-on-done", "--max-sim-s", "16000"],
        # The hold runs from the release (the charger entering mode 3). In
        # the 5x smoke at c800ad3 (obsmoke, 2026-10-11) chg_max reached 0 A
        # at t=3843 s and the release came at ~3901 s; the load steps fall
        # at +300 and +600 s from chg_max 0, so 900 s of hold covers both
        # and ~4 min after the return to 266 W.
        charger=["--unplug-after-hold-s", "900"],
        timeout=900,
        expect=[p3a_sim_matches_holds(),
                ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                release_on_leader(),
                spread_at_release_at_least(50.0),
                vmin_at_release_at_most(3.500),
                vmax_at_most(3.610),
                hold_follows_loads()]),

    Scenario(
        "evap-override-16a",
        "The override on a 16 A EVSE (26 % pilot). Must still work, and must "
        "never command past the EVSE's 8 A DC ceiling -- J1772 compliance is "
        "the interposer's responsibility once it takes over the setpoint.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "14000"],
        charger=["--pilot-duty", "26", "--unplug-after-hold-s", "600"],
        timeout=750,
        expect=[ev(r"LOW_POWER overridden"),
                ev(r"top of charge reached"),
                ev(r"RELEASE"),
                no_ev(r"TRIP"),
                released_into_hold(),
                repeat_bursts(),
                chg_ev(r"HANDLE PULLED"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                soc_at_least(99.0),
                vmax_at_most(3.610)]),

    Scenario(
        "evap-override-unplug",
        "The handle is pulled mid-override -- the truck's real ending. The "
        "charger goes to 15 with shutdownSource 11, the VCU drops flow and "
        "sends STAND_BY, and the interposer must simply get out of the way: "
        "no trip, no release, PASSTHROUGH.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-at", "2500"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                veh_ev(r"charger left state 12"),
                veh_ev(r"commanding STAND_BY"),
                ev(r"session over"),
                no_ev(r"TRIP"),
                no_ev(r"RELEASE"),
                final_state("PASSTHROUGH")]),

    Scenario(
        "evap-override-bms-fault",
        "The BMS asserts cell_overvolt mid-override (spec 6). Trip straight to "
        "SAFE, transparent: the VCU's hold reaches the charger, and the handle "
        "pull closes the session out, which clears SAFE.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--bms-fault-at", "2500", "--bms-fault-kind", "overvolt",
                 "--stop-on-done", "--max-sim-s", "9000"],
        charger=["--unplug-after-hold-s", "300"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(trip("cell_overvolt")),
                no_ev(r"RELEASE"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH")]),

    Scenario(
        "normal-full",
        "A balanced pack charging normally to 100 %. The stop is genuine (evap "
        "flag clear), so the interposer must not touch a single byte; the "
        "hold ends at the handle pull.",
        vehicle=["--soc", "88", "--imbalance", "0.3",
                 "--stop-on-done", "--max-sim-s", "30000"],
        charger=["--unplug-after-hold-s", "180"],
        timeout=750,
        expect=[ev(r"LOW_POWER accepted"),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                soc_at_least(99.5)]),

    Scenario(
        "imbalanced-full",
        "The parts-truck case: badly imbalanced pack with one low cell. The "
        "BMS drives the taper, so again no intervention -- and the long CV "
        "balancing tail must pass through untouched.",
        vehicle=["--soc", "85", "--imbalance", "1.0", "--outlier-cell", "7",
                 "--outlier-pct", "2.5", "--stop-on-done",
                 "--max-sim-s", "40000"],
        charger=["--unplug-after-hold-s", "180"],
        timeout=850,
        expect=[ev(r"LOW_POWER accepted"),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                vmax_at_most(3.610)]),

    Scenario(
        "balance-hold",
        "The balance hold, ended the way every captured hold ended: the handle "
        "is pulled. Mode 3 parks the charger at the VCU's ~2.4 A hold while "
        "the pack balances; nothing in the VCU ends it. The interposer must "
        "sit through all of it untouched, must not read the hold as an evap "
        "ceiling (the flag is clear), and must go transparent on the VCU's "
        "STAND_BY.",
        vehicle=["--soc", "90", "--imbalance", "0.4", "--outlier-cell", "7",
                 "--outlier-pct", "0.5", "--stop-on-done",
                 "--max-sim-s", "20000"],
        charger=["--unplug-at", "5000"],
        timeout=1200,
        expect=[ev(r"LOW_POWER accepted"),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                veh_ev(r"commanding CHARGER_LOW_POWER"),
                veh_ev(r"charger left state 12"),
                veh_ev(r"commanding STAND_BY"),
                veh_ev(r"contactors opening"),
                final_state("PASSTHROUGH"),
                vmax_at_most(3.610)]),

    Scenario(
        "charger-fault-stop",
        "The corpus's majority ending, now known for what it is: a charger "
        "internal fault (shutdownSource 3) mid-charge, with no override in "
        "play. The interposer trips from MONITOR to SAFE, the VCU drops flow "
        "with the mode left at CHARGER and sends STAND_BY, and that clears SAFE.",
        vehicle=["--soc", "88", "--imbalance", "0.3", "--stop-on-done",
                 "--max-sim-s", "30000"],
        charger=["--fault-at", "600"],
        timeout=750,
        expect=[no_ev(r"LOW_POWER overridden"),
                no_ev(r"LOW_POWER accepted"),
                # either order is spec-correct (reviewer, 2026-10-08); the
                # flag leads by default, as in 18 of 19 truck endings
                fault_or_flow_first(),
                veh_ev(r"dropping energy flow, mode left at CHARGER"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    Scenario(
        "charger-fault-stop-flow-first",
        "charger-fault-stop with the fault flag raised 0.8 s AFTER the "
        "state edge, so the VCU's flow drop (0.45 s, source 3) reaches the "
        "core first by at least 0.15 s on the wire at any phase of the "
        "charger's page rotation (FLOW_FIRST_LEAD_S): the minority order "
        "(1 of 19 truck endings), forced, and checked as a premise. "
        "The core must go transparent on the flow drop, trip on nothing "
        "after it, and end in PASSTHROUGH at the STAND_BY.",
        vehicle=["--soc", "88", "--imbalance", "0.3", "--stop-on-done",
                 "--max-sim-s", "30000"],
        charger=["--fault-at", "600", "--fault-flag-lead-s", str(FLOW_FIRST_LEAD_S)],
        timeout=750,
        expect=[forced_order("flow"),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"LOW_POWER accepted"),
                fault_or_flow_first(),
                ev(FLOW_DROP),
                no_ev(r"TRIP"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    # Coverage gaps 2-4 (reviewer, 2026-10-16): the "override ended, armed"
    # line, the REPEAT start / end lines and spec 4.1's early ends in a
    # closed loop. Each starts as evap-override does, but at 79.8 % so the
    # ceiling comes early, and its stimulus is keyed to what the sim sees on
    # its own wire (wall seconds after the first 0x7F4 reporting OVERRIDE,
    # or after the override's repeat reaches the charger), not to sim time.
    # Each ends with a handle pull 10 s after the repeat began.
    Scenario(
        "override-ended-by-vcu",
        "Spec 6's 'VCU commanded CHARGE during the override' row: the VCU "
        "commands CHARGER with the flow bit on 5 s after the override began, "
        "after its 60-frame repeat (3 s). The override ends at once, back to "
        "MONITOR, armed; the handle pull then closes the session. A test "
        "stimulus: no truck has shown it.",
        vehicle=["--evap", "--soc", "79.8", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "6000",
                 "--vcu-charger-after-override-s", "5"],
        charger=["--unplug-after-repeat-s", "10"],
        timeout=420,
        expect=[ev(r"LOW_POWER overridden"),
                repeat_ended(0, short=False),
                ev(r"override ended, armed"),
                ev_after(r"override ended, armed", r"plug out"),
                no_ev(r"TRIP"),
                no_ev(r"RELEASE"),
                repeat_bursts(),
                veh_ev(r"commanding CHARGER during the override"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    Scenario(
        "repeat-superseded-by-vcu",
        "Spec 4.1: 'a page-00 frame from the VCU during a repeat ends the "
        "repeat'. The VCU commands CHARGER 0.3 s after the override began, "
        "inside its repeat: the repeat ends SUPERSEDED, short of 60, and "
        "the override ends, armed (spec 6). A test stimulus.",
        vehicle=["--evap", "--soc", "79.8", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "6000",
                 "--vcu-charger-after-override-s", "0.3"],
        charger=["--unplug-after-repeat-s", "10"],
        timeout=420,
        expect=[ev(r"LOW_POWER overridden"),
                repeat_ended(1),
                ev(r"override ended, armed"),
                no_ev(r"TRIP"),
                no_ev(r"RELEASE"),
                repeat_bursts(),
                veh_ev(r"commanding CHARGER during the override"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    Scenario(
        "repeat-replaced-by-trip",
        "Spec 4.1's own example: an override decided from a tick starts a "
        "CHARGER repeat, and a trip within its 3,000 ms starts the Low Power "
        "one, which replaces it. A charger inverterFault 0.2 s after the "
        "repeat reaches the charger: the CHARGER repeat ends REPLACED, short "
        "of 60, and the trip's repeat follows.",
        vehicle=["--evap", "--soc", "79.8", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "6000"],
        charger=["--fault-after-repeat-s", "0.2"],
        timeout=420,
        expect=[ev(r"LOW_POWER overridden"),
                repeat_ended(3),
                ev(r"TRIP a=8"),
                no_ev(r"RELEASE"),
                repeat_bursts(),
                chg_ev(r"INJECTED FAULT"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    Scenario(
        "repeat-reset-by-pilot-step",
        "Spec 4.1 / 6.1: 'a session boundary (6.1), which resets any "
        "repeat'. The charger's pilot timer steps back to 0 with the plug "
        "still in, as the override's repeat reaches it (the core sees it on "
        "the next 1.0 s pilot frame, inside the repeat's 3 s): the repeat "
        "ends on the session reset, short of 60. The handle pull 10 s after "
        "the repeat began closes the session. A test stimulus.",
        vehicle=["--evap", "--soc", "79.8", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "6000"],
        # 0.0, not 0.2 (the first run's value): the timer rides 0x18FFD8C0,
        # sent every 1.0 s (0.9 s before shared/models 2026.12.28.14), so a
        # step at 0.2 s could reach the core after a 1 s repeat had ended
        # (20 frames then; 3 s from 2026-12-28).
        charger=["--pilot-reset-after-repeat-s", "0.0",
                 "--unplug-after-repeat-s", "10"],
        timeout=420,
        expect=[ev(r"LOW_POWER overridden"),
                repeat_ended(2),
                ev(r"pilot timer stepped back"),
                no_ev(r"TRIP"),
                no_ev(r"RELEASE"),
                repeat_bursts(),
                chg_ev(r"PILOT TIMER BACK TO 0 \(stepped back from [1-9]"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    Scenario(
        "fault-during-override",
        "An inverterFault while we are driving the charge. Must trip to SAFE "
        "(transparent, nothing originated) and then obey the VCU's close-out.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "6000"],
        charger=["--fault-at", "2500"],
        timeout=420,
        expect=[ev(r"LOW_POWER overridden"),
                no_ev(r"RELEASE"),
                # Either order is spec-correct (reviewer, 2026-10-08). When
                # the trip comes first, spec 4.1's repeat of the VCU's
                # standing command is required (checked inside); after a
                # flow drop none is needed (A5).
                fault_or_flow_first(override=True),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH")]),

    Scenario(
        "fault-during-override-flow-first",
        "fault-during-override with the fault flag raised 0.8 s AFTER the "
        "state edge, so the VCU's flow drop reaches the core first by at "
        "least 0.15 s on the wire at any phase of the charger's page "
        "rotation (FLOW_FIRST_LEAD_S; the minority truck order, forced, and "
        "checked as a premise): transparent on the flow drop, no trip and "
        "no repeat after it, PASSTHROUGH at the STAND_BY.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--stop-on-done", "--max-sim-s", "6000"],
        charger=["--fault-at", "2500", "--fault-flag-lead-s", str(FLOW_FIRST_LEAD_S)],
        timeout=420,
        expect=[forced_order("flow"),
                ev(r"LOW_POWER overridden"),
                no_ev(r"RELEASE"),
                fault_or_flow_first(override=True),
                ev(FLOW_DROP),
                no_ev(r"TRIP"),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH")]),

    Scenario(
        "hard-ceiling-failsafe",
        "Negative test with BOTH normal stops disabled: the release threshold "
        "is disabled AND the BMS's charge-current permission is pinned at "
        "300 A so it never tapers. Only the interposer's own 3.610 V cell "
        "ceiling is left to stop the override; the trip is transparency, so "
        "what follows is the VCU's own hold, ended by the handle pull. Note "
        "what this took to set up -- while the core behaves, the leader "
        "reaching 3585 mV already releases (spec 5.1), so the release is "
        "turned off. Must start BELOW the 80 % ceiling so "
        "the VCU's stop comes after a charge is established.",
        vehicle=["--evap", "--soc", "79", "--imbalance", "0.4",
                 "--bms-stuck-chg-max", "300", "--stop-on-done",
                 "--max-sim-s", "16000"],
        charger=["--unplug-after-hold-s", "300"],
        # spec 5.1 (47c31278) releases on the leader at 3585 mV; 9999 mV
        # is beyond any cell (vehicle_sim caps bcm_cell_vmax at 3.799 V)
        interposer=["--vmax-full-mv", "9999"],
        timeout=800,
        expect=[ev(r"LOW_POWER overridden"),
                ev(trip("vmax over hard ceiling")),
                no_ev(r"RELEASE"),
                repeat_bursts(),
                veh_ev(r"commanding STAND_BY"),
                final_state("PASSTHROUGH"),
                vmax_at_most(3.660)]),
    # --- spec 9 additions, review items A3 / A5 / 6.1 --------------------

    Scenario(
        "restart-after-standby",
        "Spec 9 (A5): a charge that fails, then a NEW session on the same "
        "run, across the VCU's STAND_BY. The realistic case is a truck "
        "plugged into one handle where the charge fails, moved to another, "
        "and charged fine. The second session must arm and override "
        "normally rather than stay latched from the first -- before 6.1 the "
        "core cleared its session state only on STAND_BY and carried SAFE "
        "and the charger-reached-12 flag into the next session.",
        vehicle=["--evap", "--soc", "79", "--restart-on-replug",
                 "--max-sim-s", "1200"],
        charger=["--fault-at", "200", "--unplug-at", "260",
                 "--replug-at", "900"],
        timeout=400,
        # NOT --stop-on-done: it ends the run 30 s after the FIRST STAND_BY,
        # which is before the replug, so the second session never happens --
        # and the plain ev(/LOW_POWER overridden/) this used to assert still
        # passed, on the first session's override. Hence ev_after.
        expect=[ev(trip("charger fault")),
                ev(r"pilot timer stepped back"),
                ev_after(r"pilot timer stepped back",
                         r"LOW_POWER overridden"),
                diag_frames_ok()]),

    Scenario(
        "restart-no-standby",
        "Spec 9 (A5): the same restart, but with NO VCU STAND_BY in "
        "between -- the boundary is the pilot timer stepping back to 0 on "
        "its own. 11 of the 49 terminations in the survey do not end on a "
        "STAND_BY, so this is the path that mattered: without the "
        "pilot-timer boundary the core would still be latched.",
        vehicle=["--evap", "--soc", "79", "--restart-on-replug",
                 "--max-sim-s", "900", "--no-standby-on-unplug"],
        charger=["--unplug-at", "200", "--replug-at", "600"],
        timeout=350,
        expect=[ev(r"pilot timer stepped back"),
                ev_after(r"pilot timer stepped back",
                         r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                diag_frames_ok()]),

    Scenario(
        "boot-mid-session",
        "Spec 9 (A3): the board powers up into a session already running. "
        "The pilot timer reads well past 2 minutes from the first frame, so "
        "the core stays in PASSTHROUGH for the whole of it and never "
        "overrides -- a freshly booted core cannot know the VCU's standing "
        "page-00 command, because page 00 is sent only on change.",
        vehicle=["--evap", "--soc", "79", "--stop-on-done",
                 "--max-sim-s", "8000"],
        charger=["--pilot-start-min", "30", "--unplug-after-hold-s", "120"],
        timeout=600,
        # On the board (reviewer, 2026-10-13): a real reset 20 s into the
        # session, so the silicon boots with traffic flowing -- before the
        # arm delay, so nothing has been overridden before it.
        board_reset_at_s=20.0,
        expect=[ev(BOOT_LOCKED),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"charge established"),
                no_ev(r"TRIP"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    Scenario(
        "charger-silence-after-trip",
        "Spec 9 (6.1): the charger goes off the bus during an override. "
        "Staleness trips at 500 ms, and 20 s later the silence boundary "
        "resets the working state -- but NOT SAFE. Silence must not undo "
        "the latch that silence set.",
        # The run ends 120 s after the last charger frame reaches the
        # vehicle segment (tester, 2026-10-23; reviewer's go 2026-10-20):
        # the trip (500 ms) and the silence boundary (20 s) come well inside
        # it. Before, it idled to the 8000 s cap: 5,382 s of quiet in 20d3.
        vehicle=["--evap", "--soc", "79", "--stop-on-done",
                 "--stop-after-charger-silence-s", "120",
                 "--max-sim-s", "8000"],
        charger=["--silent-at", "2600"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(trip("charger frames stale")),
                ev(r"no charger status frame"),
                final_state("SAFE"),
                diag_frames_ok()]),

    Scenario(
        "hvil-before-flow-drop",
        "Spec 9 (2026-10-03): the handle is pulled and HVIL opens 20 ms "
        "BEFORE the VCU drops the flow bit, the ordering in 5 of the 13 "
        "source-11 pulls in the corpus. The charger's plug-out report has "
        "already made the core transparent about a second earlier, so the "
        "early HVIL must NOT trip. Under the teardown window this replaced "
        "it logged a false 'HVIL open' fault at every such unplug.",
        vehicle=["--evap", "--soc", "79", "--stop-on-done",
                 "--hvil-before-flow-drop", "--max-sim-s", "8000"],
        # --unplug-at, NOT --unplug-after-hold-s. The latter is timed from
        # the charger entering mode 3, and during an override the core holds
        # the charger in mode 1, so mode 3 only arrives at the RELEASE at top
        # of charge. The pull then lands in TERMINATED, where the plug-out
        # rule is correctly gated off -- so the scenario ran the early HVIL
        # against a core that was never in the state the rule protects, and
        # reported three green assertions while testing nothing.
        charger=["--unplug-at", "600"],
        timeout=600,
        expect=[ev(r"LOW_POWER overridden"),
                ev(r"charger reports the plug out"),
                no_ev(r"TRIP"),
                final_state("PASSTHROUGH"),
                diag_frames_ok()]),

    # Spec 3, the arm delay against the VCU's start-up transient (S:339-349;
    # the user's Q4 ruling, 2026-12-08: B1 runs only in the scenarios that
    # ask for it; the charge-interposer reviewer's five scenarios,
    # 2026-12-08). Each sets B1 itself, with its own hold. In vehicle_sim
    # the charge is established about 0.2 s after the first CHARGER and the
    # Low Power comes 3.1 s after it (fid-startup-transient), so a hold of
    # H s returns to CHARGER about H + 2.9 s after established. A start at
    # 80 % or more with the evap flag gets the sim's own cutoff at about
    # 1.2 s, before B1's 3.1 s (evap-override-above-ceiling): the evap
    # starts here are at 79 %, at or above the core's 78 % and under the
    # VCU's 80 % ceiling. Each run ends at --max-sim-s, after the last event
    # its judge times.
    Scenario(
        "b1-no-transient",
        "Spec 3, the control for the b1- cases: a start with B1 off (the "
        "default). No Low Power comes, and the core stays in MONITOR past "
        "the 75 s arm delay with no frame modified.",
        vehicle=["--soc", "50", "--max-sim-s", "100"],
        timeout=60,
        expect=[b1_transient(None),
                arm_delay("none"),
                no_ev(r"TRIP"),
                final_state("MONITOR"),
                diag_frames_ok()]),

    Scenario(
        "b1-normal-transient",
        "Spec 3: a normal start-up transient, Low Power about 3.1 s after "
        "the first CHARGER, held 63 s, with the evap flag clear at 50 %. It "
        "ends inside the 75 s arm delay: the core neither accepts nor "
        "overrides it, the Low Power reaches the charger untouched, and the "
        "core is still armed after the VCU's return to CHARGER.",
        vehicle=["--soc", "50", "--startup-transient",
                 "--transient-hold-s", "63", "--max-sim-s", "100"],
        timeout=60,
        expect=[b1_transient(63.0),
                arm_delay("none"),
                chg_ev(r"mode CHARGER -> CHARGER_LOW_POWER"),
                chg_ev(r"mode CHARGER_LOW_POWER -> CHARGER"),
                no_ev(r"TRIP"),
                final_state("MONITOR"),
                diag_frames_ok()]),

    Scenario(
        "b1-long-transient",
        "Spec 3: a long start-up transient held 71.9 s, with the evap flag "
        "set at 79 %, so a core that acts early overrides. The VCU returns "
        "to CHARGER about 74.9 s after the charge is established, about "
        "0.1 s before the 75 s arm delay ends: the core must not act, the "
        "Low Power reaches the charger untouched, and the core is still "
        "armed after the return.",
        # 71.9 s, not 72 s: at 72 s the return came 74.98 s after
        # established (run emulated_b1r_1ceaf069), about 0.02 s before the
        # delay's end; 71.9 s gives about 0.1 s, the corpus figure of 74.9 s
        # (the charge-interposer reviewer's answer 1, 2026-12-08)
        vehicle=["--evap", "--soc", "79", "--startup-transient",
                 "--transient-hold-s", "71.9", "--max-sim-s", "100"],
        timeout=60,
        expect=[b1_transient(71.9),
                arm_delay("none"),
                chg_ev(r"mode CHARGER -> CHARGER_LOW_POWER"),
                chg_ev(r"mode CHARGER_LOW_POWER -> CHARGER"),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                final_state("MONITOR"),
                diag_frames_ok()]),

    Scenario(
        "b1-transient-accepted",
        "Spec 3: a start-up transient held 116 s, with the evap flag clear "
        "at 50 %. It outlasts the arm delay: at 75 s the core accepts it "
        "(TERMINATED, untouched), and the VCU's next CHARGER command with "
        "the flow bit on re-arms it.",
        vehicle=["--soc", "50", "--startup-transient",
                 "--transient-hold-s", "116", "--max-sim-s", "140"],
        timeout=60,
        expect=[b1_transient(116.0),
                arm_delay("terminated"),
                chg_ev(r"mode CHARGER -> CHARGER_LOW_POWER"),
                chg_ev(r"mode CHARGER_LOW_POWER -> CHARGER"),
                no_ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                final_state("MONITOR"),
                diag_frames_ok()]),

    Scenario(
        "b1-transient-overridden",
        "Spec 3: a start with the evap flag set at 79 % (at or above 78 %) "
        "and a start-up transient held 116 s. The VCU is still holding at "
        "75 s, so the core overrides it then, and not before.",
        vehicle=["--evap", "--soc", "79", "--startup-transient",
                 "--transient-hold-s", "116", "--max-sim-s", "100"],
        timeout=60,
        expect=[b1_transient(116.0),
                arm_delay("override"),
                ev(r"LOW_POWER overridden"),
                no_ev(r"TRIP"),
                final_state("OVERRIDE"),
                diag_frames_ok()]),

]

BY_NAME = {s.name: s for s in SCENARIOS}


class SerialTap(object):
    """Capture the board's serial output into the interposer log.

    Exists so `--external-interposer` runs can be judged by the same
    expectations as simulated ones. The board's event lines already read
    "LOW_POWER overridden", "top of charge reached" and so on, because
    machine.cpp's eventName() returns the same strings machine.py logs -- so
    ev()/no_ev() match unchanged.

    The one thing the board cannot produce is interposer_sim's parting
    "final state=X" line: it has no idea the scenario ended. So on stop() we
    synthesise it from the last status line seen, which is what
    final_state() reads.
    """

    STATE_RE = re.compile(r"state=(\w+)")

    def __init__(self, port, baud, path, start_reset=False):
        if not port:
            raise SystemExit(
                "--external-interposer needs --serial-port (e.g. COM7). "
                "Without it the run produces no interposer log and every "
                "event expectation fails for the wrong reason.")
        self.port = port
        self.baud = baud
        self.path = path
        self._stop = threading.Event()
        self._thread = None
        self._last_state = None
        self._fh = None
        # A copy of every line with its host arrival time, this process's
        # time.perf_counter() -- the clock diag_cadence's spec 8.2 50 ms
        # rule pairs the serial event lines with the witnessed 0x7F4 on
        # (tester, 2026-10-13). The plain log above is unchanged.
        self.stamped_path = str(path) + ".stamped"
        self._sfh = None
        # The board reset for boot-mid-session (reviewer, 2026-10-13):
        # requested by reset_board() from any thread, SENT by the reader
        # thread, which owns the port. reset_host_t is when it was sent.
        self._reset_req = threading.Event()
        self.reset_host_t = None
        # A board scenario's start reset (the charge-interposer reviewer's
        # ruling (1), 2026-11-20; start_reset_path): esptool's hard reset,
        # sent by the reader thread right after its first open, before any
        # reset_board() request is served, so boot-mid-session's own reset
        # always comes after it. start_reset_host_t is when it was sent;
        # _started is set once the application's banner is read after it.
        self.start_reset = bool(start_reset)
        self.start_reset_host_t = None
        self._started = threading.Event()
        self._partial = b""         # a line still arriving (see _run)
        # tests hand in a stand-in for the pyserial module
        self._serial_mod = None

    def reset_board(self):
        """Ask for esptool's USB-Serial-JTAG hard reset on the board's
        port. Returns at once; the reader thread sends it."""
        self._reset_req.set()

    def wait_started(self, timeout_s=None):
        """With a start reset: wait until the application's banner is read
        after it, or timeout_s (START_BOOT_WAIT_S), so what the run opens
        next (the witness, the sims) meets a board that has booted. True
        when it was read, False on the timeout; None at once without a
        start reset."""
        if not self.start_reset:
            return None
        return self._started.wait(START_BOOT_WAIT_S if timeout_s is None
                                  else timeout_s)

    def _mark(self, text):
        """A '#' marker in both copies: never an event or a status line."""
        host = time.perf_counter()
        self._sfh.write("%.6f\t# %s\n" % (host, text))
        self._sfh.flush()
        self._fh.write("# %s\n" % text)
        self._fh.flush()
        return host

    def _hard_reset(self, ser, start=False):
        """esptool's HardReset(uses_usb=True) (esptool/reset.py): RTS high
        (EN low) for 0.2 s, then low, then 0.2 s, each RTS change followed
        by a dummy DTR write so Windows' usbser.sys sends the new line
        state. DTR is held low first, as esptool leaves it, so RTS reads as
        reset and not as a boot strap. start: the scenario's start reset
        (start_reset_host_t, "START RESET SENT"), not reset_board()'s."""
        def set_rts(v):
            ser.rts = v
            ser.dtr = ser.dtr
        ser.dtr = False
        t0 = time.perf_counter()
        set_rts(True)
        time.sleep(0.2)
        set_rts(False)
        time.sleep(0.2)
        if start:
            self.start_reset_host_t = t0
            self._mark("START RESET SENT host=%.6f (esptool HardReset, "
                       "USB-Serial-JTAG: RTS 0.2 s; the scenario's start)" % t0)
            return
        self.reset_host_t = t0
        self._mark("RESET SENT host=%.6f (esptool HardReset, USB-Serial-JTAG: "
                   "RTS 0.2 s)" % t0)

    def _open(self, first):
        S = self._serial_mod
        if S is None:
            import serial as S
        if first:
            return S.Serial(self.port, self.baud, timeout=0.5)
        # a reconnect must not reset the board again: lines held low, in the
        # order that does not reset it on this system (serial_open)
        import serial_open
        return serial_open.open_quiet(self.port, self.baud, 0.5, serial_mod=S)

    def _reconnect(self, give_up_s=30.0):
        """The port re-enumerates when the chip resets (USB-Serial-JTAG):
        retry opening it by name every 0.1 s for up to give_up_s."""
        end = time.perf_counter() + give_up_s
        while not self._stop.is_set() and time.perf_counter() < end:
            try:
                return self._open(False)
            except Exception:                          # noqa: BLE001
                time.sleep(0.1)
        return None

    def start(self):
        try:
            import serial  # noqa: F401  (lazy: only --external-interposer needs it)
        except ImportError:
            raise SystemExit("pyserial is required for --external-interposer: "
                             "pip install pyserial")
        self._fh = open(self.path, "w", encoding="utf-8", errors="replace")
        self._sfh = open(self.stamped_path, "w", encoding="utf-8",
                         errors="replace")
        # The host's wall clock against its perf_counter, once: the board's
        # lines carry no time of day, and the checks that set them against
        # the sims' logs (HH:MM:SS) need one (board_text_wall). In the
        # stamped copy only: the plain one is the board's own output.
        self._sfh.write("%.6f\t# wall=%.6f\n" % (time.perf_counter(),
                                                 time.time()))
        self._sfh.flush()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self):
        try:
            ser = self._open(True)
        except Exception as exc:                       # noqa: BLE001
            self._fh.write("SERIAL OPEN FAILED: %s\n" % exc)
            self._fh.flush()
            self._started.set()                    # nothing to wait for
            return
        try:
            if self.start_reset:
                # before the loop, so before any reset_board() request
                try:
                    self._hard_reset(ser, start=True)
                except Exception as exc:               # noqa: BLE001
                    self._mark("START RESET FAILED: %s" % exc)
                    self._started.set()
            while not self._stop.is_set():
                if self._reset_req.is_set():
                    self._reset_req.clear()
                    try:
                        self._hard_reset(ser)
                    except Exception as exc:           # noqa: BLE001
                        self._mark("RESET FAILED: %s" % exc)
                try:
                    raw = ser.readline()
                except Exception as exc:               # noqa: BLE001
                    if self._partial:
                        # what had arrived of the line is kept, as it was
                        self._fh.write(self._partial.decode(
                            "utf-8", errors="replace") + "\n")
                        self._partial = b""
                    lost = self._mark("SERIAL LOST: %s" % exc)
                    try:
                        ser.close()
                    except Exception:                  # noqa: BLE001
                        pass
                    ser = self._reconnect()
                    if ser is None:
                        self._mark("SERIAL NOT BACK within 30 s")
                        return
                    self._mark("SERIAL BACK gap=%.3f s"
                               % (time.perf_counter() - lost))
                    continue
                if not raw:
                    continue
                if not raw.endswith(b"\n"):
                    # readline()'s timeout covers the whole call, so a line
                    # still arriving when it ends comes back in pieces; it
                    # was written as two lines (2-3 per board log, E8 and
                    # 88566aee alike; tester, 2026-10-14). Held until its
                    # newline, and stamped when the line is complete.
                    self._partial += raw
                    continue
                raw, self._partial = self._partial + raw, b""
                host = time.perf_counter()
                line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
                self._sfh.write("%.6f\t%s\n" % (host, line))
                self._sfh.flush()
                m = self.STATE_RE.search(line)
                if m:
                    self._last_state = m.group(1)
                if self.start_reset_host_t is not None and APP_BANNER in line:
                    self._started.set()
                self._fh.write(line + "\n")
                self._fh.flush()
        finally:
            try:
                ser.close()
            except Exception:                          # noqa: BLE001
                pass

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        if self._sfh is not None:
            self._sfh.close()
        if self._fh is not None:
            if self._last_state:
                self._fh.write("final state=%s\n" % self._last_state)
            else:
                self._fh.write("final state=UNKNOWN "
                               "(no status line seen on serial)\n")
            self._fh.close()


# The board reset (reviewer, 2026-10-13, boot-mid-session on hardware).
BOARD_PREROLL_S = 150
BOOT_LINE = re.compile(r"Vtrux charge interposer|^rst:0x|^ESP-ROM:")
STATUS_T = re.compile(r"^t=(\d+)s state=")
APP_BANNER = "Vtrux charge interposer"
# the start reset (start_reset_path): how long run_one waits for the
# application's banner before it opens the witness and starts the sims
# (40e6's boot-mid-session read it 0.47 s after its reset was sent)
START_BOOT_WAIT_S = 10.0
# the counters a board scenario's first status line must show at 0
# (board_start_premise): mod= and synth= count since boot (spec 8.2's
# modified and synthesised); v2c= and c2v= count the frames bridged in the
# first seconds, so they are not 0 even on a fresh boot
START_COUNTERS = ("mod", "synth")


def start_reset_path(platform=None):
    """How a board scenario starts from a fresh boot (the charge-interposer
    reviewer's ruling (1), 2026-11-20). "hard-reset" on Linux: opening the
    port there does not reset the board (run 40e6: each board scenario's
    first status line carried the scenario before's uptime and counters,
    e.g. override-ended-by-vcu's t=8115s synth=104), so SerialTap sends
    esptool's hard reset right after its first open, as bench_usb_host's
    close-boots does on Linux. "open" elsewhere: Windows as before."""
    return ("hard-reset" if (platform or sys.platform).startswith("linux")
            else "open")


def board_start_premise(stamped_rows, start_host=None, end_host=None):
    """-> (ok, why): a board scenario's premise (the charge-interposer
    reviewer's ruling (1), 2026-11-20): a boot line on serial (BOOT_LINE)
    in the scenario's own window -- after its start reset when one was
    sent (start_host), before boot-mid-session's own reset (end_host) --
    and, on the first status line after that boot, the counters
    (START_COUNTERS) at 0. Without it the board carried the scenario
    before's state, and the scenario is VOID (premise), never judged."""
    if start_host is not None and end_host is not None and end_host <= start_host:
        return (False, "the scenario's own reset came before its start reset")
    rows = [(h, ln) for h, ln in stamped_rows if not ln.startswith("#")
            and (start_host is None or h > start_host)
            and (end_host is None or h < end_host)]
    where = "%s%s" % (" after the start reset" if start_host is not None else "",
                      " before the scenario's own reset" if end_host is not None else "")
    first_any = next((ln for _h, ln in rows if STATUS_T.search(ln)), None)
    boot = next((i for i, (_h, ln) in enumerate(rows) if BOOT_LINE.search(ln)), None)
    if boot is None:
        return (False, "no boot line on serial in the scenario's window%s; its first "
                       "status line: %s" % (where, (first_any or "none")[:200]))
    status = next((ln for _h, ln in rows[boot + 1:] if STATUS_T.search(ln)), None)
    if status is None:
        return (False, "boot line %r%s, but no status line after it"
                % (rows[boot][1][:40], where))
    got = dict(re.findall(r"\b(%s)=(\d+)" % "|".join(START_COUNTERS), status))
    missing = [k for k in START_COUNTERS if k not in got]
    if missing:
        return (False, "the first status line after the boot carries no %s: %s"
                % ("/".join(k + "=" for k in missing), status[:200]))
    nonzero = ["%s=%s" % (k, got[k]) for k in START_COUNTERS if int(got[k])]
    t = STATUS_T.search(status).group(1)
    if nonzero:
        return (False, "the first status line after the boot shows %s, not 0 (t=%ss)"
                % (" ".join(nonzero), t))
    return (True, "boot line %r%s; first status line after it t=%ss %s"
            % (rows[boot][1][:40], where, t,
               " ".join("%s=0" % k for k in START_COUNTERS)))


def diag_cadence_rows(stamped_path):
    import diag_cadence
    return diag_cadence.read_stamped(stamped_path)


def board_reset_proof(stamped_rows, veh_text, reset_host, veh_start,
                      db=None):
    """-> (ok, why). A reset is PROVEN only by both (reviewer, 2026-10-13):
    a boot line on serial after the reset was sent, and 0x7F7's uptime
    dropping to 0 from >= 2 min (it counts whole minutes, so a board up
    less than 2 min before cannot show it). Anything less FAILS; a run with
    no proven reset is not left unjudged. The reconnect gap in the serial
    copy is reported. `db` is the diag DBC (tests pass a stand-in)."""
    if reset_host is None:
        return (False, "no reset was sent (the scenario asked for one)")
    if db is None:
        import diag_cadence
        db = diag_cadence.load_state_names()[0]
    after = [(h, ln) for h, ln in stamped_rows if h > reset_host]
    boot = [(h, ln) for h, ln in after
            if not ln.startswith("#") and BOOT_LINE.search(ln)]
    gaps = [ln for _h, ln in after if ln.startswith("# SERIAL BACK")]
    lost = [ln for _h, ln in after if ln.startswith("# SERIAL NOT BACK")]
    first_t = next((int(m.group(1)) for h, ln in after
                    for m in [STATUS_T.search(ln)] if m), None)
    rel = reset_host - veh_start if veh_start is not None else None
    up = [(t, db.decode_message(0x7F7, body)["intp_uptime_min"])
          for t, fid, body in parse_diag_frames(veh_text) if fid == 0x7F7]
    pre = [u for t, u in up if rel is not None and t < rel]
    post = [u for t, u in up if rel is not None and t > rel + 1.0]
    probs = []
    if not boot:
        probs.append("no boot line on serial after the reset")
    if not pre or max(pre) < 2:
        probs.append("0x7F7 uptime before the reset was %s min, so it cannot "
                     "show a reset" % (max(pre) if pre else "unseen"))
    elif not post:
        probs.append("no 0x7F7 after the reset")
    elif post[0] != 0:
        probs.append("0x7F7 uptime after the reset is %d min, not 0 (it was "
                     "%d before)" % (post[0], max(pre)))
    if lost:
        probs.append("the serial port did not come back")
    detail = ("reset sent %.1f s after vehicle_sim started; %s; 0x7F7 uptime "
              "%s min before, %s after; serial %s; first status line after "
              "it t=%ss" % (rel if rel is not None else -1,
                            ("boot line %.2f s after it: %r" % (
                                boot[0][0] - reset_host, boot[0][1][:40]))
                            if boot else "no boot line",
                            max(pre) if pre else "-",
                            post[0] if post else "-",
                            gaps[0][2:] if gaps else
                            "NOT BACK" if lost else "never lost",
                            "-" if first_t is None else first_t))
    if probs:
        return (False, "; ".join(probs) + " -- " + detail)
    return (True, detail)


# Windows has no way to send SIGINT to another process: send_signal(SIGINT)
# raises ValueError("Unsupported signal: 2"). That used to escape from run_one's
# finally block, which meant the scenario was never evaluated AND the charger
# sim was left running -- still holding its dongle and still transmitting on the
# physics bus. Starting children in their own process group lets CTRL_BREAK_EVENT
# reach them. Python does NOT turn that into KeyboardInterrupt by itself -- it
# installs no SIGBREAK handler, so the default action just terminates the child
# and its `finally` never runs. bus.install_break_handler(), called by every
# sim, maps SIGBREAK to KeyboardInterrupt so the existing shutdown paths run.
if os.name == "nt":
    POPEN_KW = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
else:
    POPEN_KW = {}


# Spec 9: "Every scenario decodes the diagnostic CAN frames -- not the serial
# text -- and checks state and schema version" (firmware version until
# schema 5, user 2026-11-23). Rev 1 asked for it in 8 of
# 19 scenarios. Applied here to every one, so a scenario added later cannot
# leave it out (tester, 2026-10-07). Likewise every termination scenario --
# every one that asks for released_into_hold() -- checks that nothing was
# rewritten after the release (spec 5.2); 3 of the 5 did not. And that the
# release's repeat is logged COMPLETE with 60 frames (spec 9; 2026-12-28).
for _sc in SCENARIOS:
    _kinds = [k for k, _v in _sc.expect]
    if "diag_frames_ok" not in _kinds:
        _sc.expect.append(diag_frames_ok())
    if ("chg_released_into_hold" in _kinds
            and "diag_no_rewrite_after_release" not in _kinds):
        _sc.expect.append(no_rewrite_after_release())
    if ("chg_released_into_hold" in _kinds
            and "intp_release_repeat_complete" not in _kinds):
        _sc.expect.append(release_repeat_complete())
del _sc, _kinds


def _interrupt(p):
    """Ask a simulator to shut down cleanly, on either platform."""
    try:
        if os.name == "nt":
            p.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            p.send_signal(signal.SIGINT)
    except Exception:                                  # noqa: BLE001
        # Never let cleanup raise: a failure here strands simulators.
        try:
            p.terminate()
        except Exception:                              # noqa: BLE001
            pass


def _transport_args(args, side):
    """Dongle selection for one segment, empty for the virtual transport."""
    out = []
    brand = getattr(args, "%s_transport" % side)
    chan = getattr(args, "%s_channel" % side)
    if brand:
        out += ["--transport", brand]
    if chan:
        out += ["--channel", chan]
    return out


# The order the processes start in, and who acknowledges on the vehicle
# segment (reviewer, 2026-10-14, step 4 item 2). charger_sim first, then
# vehicle_sim 1.5 s later, for a board as for interposer_sim: the charger
# talks before the VCU sets flow 1, as on the truck, so 2.2's counter starts
# clean. For a board, the PCAN witness acknowledges on CAN1 (--diag-witness-
# mode acks, the default) and is opened before either sim, standing in for
# the truck's VCU and BMS: while the board is listen-only nothing else on the
# bench's vehicle segment does.
#   - Charger first with a PASSIVE witness: the board went normal on the
#     first charger frame with nobody to acknowledge and retried one frame
#     ~6,700 times in 2.2 s; no status frame completed (8.2 VOID).
#   - vehicle_sim first (9aaf1e2, reverted): nothing acknowledged the Kvaser
#     (vehicle_sim crashed on a full transmit buffer), and the sim's VCU set
#     flow 1 with no charger on CAN2, saturating 2.2's counter at 255 before
#     the session began.
def start_order(external):
    """-> the processes to start, in order."""
    if external:
        return ["charger", "vehicle"]
    return ["charger", "interposer", "vehicle"]


END_SETTLE_S = 1.5        # past the 500 ms BMS staleness, with margin
NEXT_SETTLE_S = 3.0       # before the next scenario's witness opens
PRE_CHARGER_TAIL_S = 2.5  # the pre-charger 2.3 premise (below)
LAST_CHARGER_FILE = "board_last_charger_host.txt"


# The teardown (reviewer, 2026-10-15, step 4 item 6 R2 / R4). Closing the
# serial port resets the board (USB-Serial/JTAG). It used to close before
# charger_sim stopped, so the rebooted board heard the charger's tail, went
# normal and sent status frames the NEXT scenario's witness counted against
# 2.3. Now: a settle while everything records (the board's trip on the BMS
# going quiet stays on the witness), then the sims, then the witness, then
# the serial port, and a settle before the next scenario can open its
# witness. vehicle_sim has already exited: its exit ends the scenario.
def teardown_order(have_tap, have_witness):
    """-> what run_one does after vehicle_sim exits, in order."""
    out = []
    if have_witness:
        out.append("settle")
    out.append("sims")
    if have_witness:
        out.append("witness")
    if have_tap:
        out += ["tap", "rest"]
    return out


def pre_charger_premise(prev_stop_host, witness_open_host):
    """-> None, or why the window before this scenario's first charger frame
    cannot be judged under 2.3: the previous scenario's charger_sim stopped
    less than PRE_CHARGER_TAIL_S before this witness opened (host perf
    clock), so its last frames may still hold the port normal. The stop is
    charger_sim's exit, which no frame of it can follow, so the gap is never
    overstated. A stop after the witness opened is a perf clock from before
    a reboot: no record."""
    if prev_stop_host is None or witness_open_host < prev_stop_host:
        return None
    gap = witness_open_host - prev_stop_host
    if gap < PRE_CHARGER_TAIL_S:
        return ("the witness opened %.2f s after the previous scenario's "
                "charger_sim stopped, under %.1f s: its tail can hold the "
                "port normal" % (gap, PRE_CHARGER_TAIL_S))
    return None


def read_last_charger(outdir):
    try:
        return float((Path(outdir) / LAST_CHARGER_FILE).read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def write_last_charger(outdir, host):
    try:
        (Path(outdir) / LAST_CHARGER_FILE).write_text("%.6f\n" % host)
    except OSError:
        pass


# --- process priority (tester, 2026-10-15; step 4 item 6's VOIDs) ---------
# charger_sim and vehicle_sim stalled under the PC's other load (#5, #12,
# #17). On Windows the sims, and run_scenario itself (the serial tap and
# the witness are its threads), run at ABOVE_NORMAL, and the class is read
# back: a process not at ABOVE_NORMAL is a failed bench premise.
ABOVE_NORMAL_PRIORITY_CLASS = 0x8000


def set_above_normal(pid):
    """-> True if the class was set. Windows only."""
    if os.name != "nt":
        return False
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x0200 | 0x0400, False, int(pid))
    if not h:
        return False
    try:
        return bool(k32.SetPriorityClass(h, ABOVE_NORMAL_PRIORITY_CLASS))
    finally:
        k32.CloseHandle(h)


def priority_class(pid):
    """-> the process's priority class, or None (not Windows, or gone)."""
    if os.name != "nt":
        return None
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))
    if not h:
        return None
    try:
        return int(k32.GetPriorityClass(h)) or None
    finally:
        k32.CloseHandle(h)


def cgroup_slice(pid):
    """-> the innermost *.slice in /proc/<pid>/cgroup's unified ("0::")
    line, or None (no such line, no slice, or unreadable)."""
    try:
        with open("/proc/%d/cgroup" % int(pid), encoding="utf-8",
                  errors="replace") as f:
            text = f.read()
    except OSError:
        return None
    for ln in text.splitlines():
        if ln.startswith("0::"):
            s = [p for p in ln[3:].split("/") if p.endswith(".slice")]
            return s[-1] if s else None
    return None


def priority_premise(named_pids):
    """-> (ok, why): on Windows, every (name, pid) read back at
    ABOVE_NORMAL. Elsewhere (Linux, AGENTS.md "Parallel work on the shared
    machine", point 1) each one's slice, read from /proc/<pid>/cgroup and
    recorded, never a refusal (the charge-interposer reviewer,
    2026-11-12): the run is placed by the scope it was started in."""
    if os.name != "nt":
        return (True, "process priority (not Windows): slices read from "
                "/proc/<pid>/cgroup, recorded, not a premise: %s" % ", ".join(
                    "%s in %s" % (n, cgroup_slice(p) or "unreadable")
                    for n, p in named_pids))
    bad, good = [], []
    for name, pid in named_pids:
        c = priority_class(pid)
        (good if c == ABOVE_NORMAL_PRIORITY_CLASS else bad).append(
            "%s 0x%X" % (name, c) if c is not None else "%s unreadable" % name)
    if bad:
        return (False, "process priority: NOT at ABOVE_NORMAL (0x8000): %s"
                % ", ".join(bad))
    return (True, "process priority: %s at ABOVE_NORMAL, read back"
            % ", ".join(n for n, _p in named_pids))


# ---- the chain runner's bus (shared/bench vbus.py, job B, 2026-11-16) ---------
# A run under shared/bench with settings.bus_alloc gets its own multicast group
# and port for each virtual segment in VTRUX_BUS_ALLOC
# ("vehicle=<group>:<port>,charger=...,physics=..."), so up to the host's
# wallclock_slots sims run side by side, each on its own bus (AGENTS.md "One
# simulator bench per set of ports"). The sims open them with bus.py, TTL 0 as
# always. Unset: the groups in bus.py and the ports from the command line.
BUS_ALLOC_ENV = "VTRUX_BUS_ALLOC"
BUS_SEGMENTS = ("vehicle", "charger", "physics")      # bench_suite's Check.bus


def bus_alloc(environ=None):
    """{segment: (group, port)} from VTRUX_BUS_ALLOC, or None when it is
    unset or empty. One that does not give exactly BUS_SEGMENTS, or a group
    outside 239.0.0.0/8, is refused (SystemExit)."""
    text = (os.environ if environ is None else environ).get(BUS_ALLOC_ENV, "").strip()
    if not text:
        return None
    out = {}
    for part in text.split(","):
        try:
            seg, rest = part.split("=", 1)
            group, port = rest.rsplit(":", 1)
            out[seg.strip()] = (group.strip(), int(port))
        except ValueError:
            raise SystemExit("%s=%r: not seg=group:port,..." % (BUS_ALLOC_ENV, text))
    if sorted(out) != sorted(BUS_SEGMENTS):
        raise SystemExit("%s names %s, not the segments %s" % (
            BUS_ALLOC_ENV, ", ".join(sorted(out)), ", ".join(BUS_SEGMENTS)))
    bad = [g for g, _p in out.values() if not g.startswith("239.0.")]
    if bad:
        raise SystemExit("%s: group(s) %s are not 239.0.x.x" % (BUS_ALLOC_ENV, ", ".join(bad)))
    return out


def sim_bus_args(args, alloc):
    """Each simulator's segment options, {"charger", "interposer", "vehicle":
    [...]}: the ports, and with an allocation (bus_alloc) its ports and
    groups in place of the command line's ports and bus.py's groups. An
    allocation is for the three virtual sims only: with a dongle or a board
    on a segment it is refused (SystemExit)."""
    if alloc is None:
        v, c, p = args.vehicle_port, args.charger_port, args.phys_port
        groups = None
    else:
        if (getattr(args, "external_interposer", False) or getattr(args, "vehicle_transport", None)
                or getattr(args, "charger_transport", None)):
            raise SystemExit("%s is for the virtual sims only, not with a board or a dongle"
                             % BUS_ALLOC_ENV)
        v, c, p = (alloc[s][1] for s in BUS_SEGMENTS)
        groups = {s: alloc[s][0] for s in BUS_SEGMENTS}
    out = {"charger": ["--port", str(c), "--phys-port", str(p)],
           "interposer": ["--vehicle-port", str(v), "--charger-port", str(c)],
           "vehicle": ["--port", str(v), "--phys-port", str(p)]}
    if groups:
        out["charger"] += ["--channel", groups["charger"], "--phys-channel", groups["physics"]]
        out["interposer"] += ["--vehicle-channel", groups["vehicle"],
                              "--charger-channel", groups["charger"]]
        out["vehicle"] += ["--channel", groups["vehicle"], "--phys-channel", groups["physics"]]
    return out


def run_one(sc, args, outdir):
    veh_log = outdir / ("%s.vehicle.log" % sc.name)
    chg_log = outdir / ("%s.charger.log" % sc.name)
    int_log = outdir / ("%s.interposer.log" % sc.name)
    trace_path = outdir / ("%s.l1.trace" % sc.name)

    ts = ["--time-scale", str(args.time_scale)]
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    procs = []
    tap = None
    witness = None
    reset_timer = None
    veh_start = None
    witness_path = outdir / ("%s.diag_witness.log" % sc.name)
    sp_log = outdir / ("%s.charger.sp.log" % sc.name)
    acker_first = None
    prechg = None
    prio = None
    named = [("run_scenario", os.getpid())]
    set_above_normal(os.getpid())

    def started(name, proc):
        set_above_normal(proc.pid)
        named.append((name, proc.pid))
        return proc

    seg_args = sim_bus_args(args, getattr(args, "bus_alloc", None))

    def start_charger():
        with open(chg_log, "w") as f:
            procs.append(started("charger_sim", subprocess.Popen(
                [PY, str(HERE / "charger_sim.py")] + seg_args["charger"]
                + ["--sp-log", str(sp_log)]
                + _transport_args(args, "charger")
                + ts + charger_argv(sc, getattr(args, "fault_at_offset_s", 0.0)),
                stdout=f, stderr=subprocess.STDOUT, env=env,
                **POPEN_KW)))

    def start_interposer():
        with open(int_log, "w") as f:
            procs.append(started("interposer_sim", subprocess.Popen(
                [PY, str(HERE / "interposer_sim.py")] + seg_args["interposer"]
                + ([] if args.no_l1
                   else ["--trace-out", str(trace_path)])
                + ts + sc.interposer, stdout=f,
                stderr=subprocess.STDOUT, env=env, **POPEN_KW)))

    def start_vehicle():
        with open(veh_log, "w") as f:
            return started("vehicle_sim", subprocess.Popen(
                [PY, str(HERE / "vehicle_sim.py")] + seg_args["vehicle"] + [
                 # SIMULATED seconds, and only for a human reading the
                 # log -- the assertions below read vehicle_sim's `peaks`
                 # line, not these rows. 60 rather than 1200 so a short
                 # scenario still has a readable trace of itself.
                 "--report-every", "60"]
                + _transport_args(args, "vehicle") + ts + sc.vehicle,
                stdout=f, stderr=subprocess.STDOUT, env=env,
                **POPEN_KW))

    try:
        if args.external_interposer:
            # The board is the interposer. Its serial output stands in for
            # interposer_sim's log, so the ev()/no_ev()/final_state()
            # expectations evaluate against the real thing unchanged.
            if sc.interposer:
                print("   note: scenario passes %s to the interposer, which an "
                      "external board cannot accept -- flash a matching build "
                      "or expect this scenario to fail" % (sc.interposer,))
            tap = board_tap(args, int_log)
            tap.start()
            # the start reset (start_reset_path): the witness and the sims
            # start once the board has booted
            # not `started`: that is run_one's helper, which the sim
            # starters call (run 69d8's 29 board.* ERRORs, 2026-11-21)
            booted = tap.wait_started()
            if booted is not None:
                print("   board start: esptool hard reset sent; %s"
                      % ("the application's banner read" if booted else
                         "no application banner within %.0f s" % START_BOOT_WAIT_S))
            if args.diag_witness:
                import diag_cadence
                prev_stop = read_last_charger(outdir)
                open_t = time.perf_counter()
                witness = diag_cadence.DiagWitness(
                    str(witness_path), role=args.diag_witness,
                    acks=(args.diag_witness_mode == "acks")).start()
                prechg = pre_charger_premise(prev_stop, open_t)
                print("   2.3 before the first charger frame: %s"
                      % ("NOT JUDGED -- " + prechg if prechg else
                         "judged (%s)" % ("no previous charger_sim stop "
                                          "recorded" if prev_stop is None
                                          else "the previous charger_sim "
                                          "stopped %.1f s before"
                                          % (open_t - prev_stop))))
            # the premise, scored: an acknowledger on the vehicle segment
            # before the charger starts (start_order's comment)
            acker_first = witness is not None and witness.acks
            print("   vehicle segment acknowledger before the charger: %s"
                  % ("the PCAN witness, normal mode" if acker_first else
                     "NONE (%s)" % ("witness passive" if witness is not None
                                    else "no --diag-witness")))
            if sc.board_reset_at_s is not None:
                # 0x7F7 counts uptime in whole minutes, so the reset can
                # only be shown by it if the board has been up >= 2 min.
                # Nothing runs during the pre-roll: no charger frames, so
                # the board sits listen-only and silent.
                print("   board reset scenario: %d s pre-roll so 0x7F7's "
                      "uptime reads >= 2 min before the reset"
                      % BOARD_PREROLL_S)
                time.sleep(BOARD_PREROLL_S)
        veh = None
        for what in start_order(args.external_interposer):
            if what == "charger":
                start_charger()
            elif what == "interposer":
                start_interposer()
            else:
                time.sleep(1.5)
                veh = start_vehicle()
                veh_start = time.perf_counter()
        prio = priority_premise(named)
        print("   %s" % prio[1])
        if tap is not None and sc.board_reset_at_s is not None:
            reset_timer = threading.Timer(sc.board_reset_at_s,
                                          tap.reset_board)
            reset_timer.daemon = True
            reset_timer.start()
        try:
            veh.wait(timeout=sc.timeout * args.timeout_scale)
            timed_out = False
        except subprocess.TimeoutExpired:
            veh.kill()
            veh.wait()
            timed_out = True
    finally:
        if reset_timer is not None:
            reset_timer.cancel()
        # a board run ends with vehicle_sim exiting, and the board then trips
        # on the BMS going quiet (500 ms): settle, then stop the tap, then the
        # witness, so that trip's 0x7F4 is SEEN, not excused (reviewer,
        # 2026-10-14; restart-after-standby's TRIP came 0.4 s after the
        # witness used to stop)
        for what in teardown_order(tap is not None, witness is not None):
            if what == "settle":
                time.sleep(END_SETTLE_S)
            elif what == "sims":
                for p in procs:
                    _interrupt(p)
                deadline = time.time() + 5
                for p in procs:
                    try:
                        p.wait(timeout=max(0.1, deadline - time.time()))
                    except subprocess.TimeoutExpired:
                        p.kill()
                if tap is not None:
                    write_last_charger(outdir, time.perf_counter())
            elif what == "witness":
                witness.stop()
            elif what == "tap":
                tap.stop()
            elif what == "rest":
                time.sleep(NEXT_SETTLE_S)

    l1 = None
    inv = None
    order = None
    hold = None
    fill = None
    closing = None
    reset = None
    board_start = None
    if tap is not None:
        # the board booted in this scenario's own window, counters at 0
        # (the reviewer's ruling (1), 2026-11-20)
        board_start = board_start_premise(diag_cadence_rows(tap.stamped_path),
                                          tap.start_reset_host_t, tap.reset_host_t)
    if tap is not None and sc.board_reset_at_s is not None:
        reset = board_reset_proof(
            diag_cadence_rows(tap.stamped_path), veh_log.read_text(
                errors="replace"), tap.reset_host_t, veh_start)
    def score82():
        import diag_cadence
        return diag_cadence.score(
            diag_cadence.read_witness(str(witness_path)),
            diag_cadence.read_stamped(tap.stamped_path),
            # a board reset is a power-up (diag_cadence.reset_round)
            reset_host=(tap.reset_host_t
                        if sc.board_reset_at_s is not None else None),
            prechg_unjudged=prechg)
    diag82, witness_void = witness_outcome(witness, score82)
    if args.external_interposer or args.no_l1:
        # Said out loud (tester, 2026-10-07): rev 1 appended nothing here,
        # so a run with the flight core unchecked printed the same PASS as
        # one with it checked.
        l1 = (True, "NOT RUN (%s) -- this result does not cover the flight "
                    "core or the trace invariants"
              % ("--external-interposer" if args.external_interposer
                 else "--no-l1"))
    elif "--bypass" not in sc.interposer:
        inv = check_invariants(trace_path)
    if not args.external_interposer and not args.no_l1:
        if "--bypass" in sc.interposer:
            # The core is switched OFF in this scenario, so interposer_sim
            # writes no trace (its --trace-out is documented as ignored
            # under --bypass) and there are no core decisions to replay
            # through machine.cpp.
            #
            # This is keyed off the SCENARIO DECLARING --bypass, never off
            # the trace merely being missing. That distinction is the whole
            # point: check_flight_core() fails on an absent trace precisely
            # so a machine without a C++ compiler cannot quietly pass, and
            # widening the exemption to "no trace appeared" would hand that
            # silent pass back to every scenario.
            #
            # Nor is the answer to make bypass write a trace anyway. The
            # differential would then compare a core that did nothing
            # against a core that did nothing -- green, and testing
            # nothing at all.
            l1 = (True, "not applicable: the scenario runs the core in "
                        "bypass, so there are no core decisions to replay")
        else:
            # read before check_flight_core(), which deletes the trace
            if any(k == "fault_or_flow_first" for k, _v in sc.expect):
                order = fault_and_drop_order(trace_path)
            if any(k == "hold_follows_loads" for k, _v in sc.expect):
                hold = hold_series_from_trace(trace_path)
            fill = fill_overlap(trace_rows(trace_path))
            closing = start_contactors(trace_rows(trace_path))
            l1 = check_flight_core(trace_path,
                                   keep=getattr(args, "keep_traces", False))
    stimulus = None
    vstim = None
    hold_wire = None
    wrows = None
    if args.external_interposer and witness is not None and not witness.error:
        import diag_cadence
        wrows = diag_cadence.read_witness(str(witness_path))
        stimulus = charger_stimulus(wrows, chg_log.read_text(errors="replace"))
        vstim = vehicle_stimulus(wrows, veh_log.read_text(errors="replace"))
        if any(k == "hold_follows_loads" for k, _v in sc.expect):
            hold_wire = (wrows, read_sp_log(sp_log) if sp_log.exists()
                         else [])
    if (args.external_interposer and witness is not None and not witness.error
            and any(k == "fault_or_flow_first" for k, _v in sc.expect)):
        import diag_cadence
        order = witness_fault_flow_order(
            diag_cadence.read_witness(str(witness_path)))
    # Spec 8.2, schema 5: the packer's misfit count, on an emulated run
    # whose core is driven (a board prints no count; a bypass core packs
    # nothing)
    misfits = None
    if not args.external_interposer and "--bypass" not in sc.interposer:
        misfits = diag_misfits_check(int_log.read_text(errors="replace"))
    return evaluate(sc, veh_log, chg_log, int_log, timed_out, l1, inv,
                    order=order, hold=hold, diag82=diag82, reset=reset,
                    acker_first=acker_first, stimulus=stimulus, vstim=vstim,
                    hold_wire=hold_wire, wrows=wrows, prio=prio,
                    witness_void=witness_void, board_start=board_start,
                    misfits=misfits, fill=fill, closing=closing)


def board_tap(args, int_log, platform=None):
    """A board scenario's SerialTap, with the start reset start_reset_path
    gives for this host (the reviewer's ruling (1), 2026-11-20)."""
    return SerialTap(args.serial_port, args.serial_baud, int_log,
                     start_reset=start_reset_path(platform) == "hard-reset")


def witness_outcome(witness, score):
    """-> (diag82, witness_void) for the PCAN diag witness after a run:
    (None, None) with no witness; (None, a premise text with its error)
    when its reader died (DiagWitness.error), so the case is NOT EXERCISED
    (bench_suite's scenario_judge: VOID), never an 8.2 FAIL (the
    charge-interposer reviewer's PCAN ruling 1, 2026-11-19: a reader that
    dies is not a product result; it was "8.2: the witness failed", a FAIL,
    before); else (score(), None)."""
    if witness is None:
        return None, None
    if witness.error:
        return None, ("bench premise, the PCAN witness: its reader died or lost frames (%s), "
                      "so spec 8.2 and every check read from its rows are not "
                      "judged" % witness.error)
    return score(), None


VEH_ROW = re.compile(
    r"t=\s*(\d+)s soc=\s*([\d.]+) vmax=\s*([\d.]+) vmin=\s*([\d.]+)")
VEH_CUR = re.compile(r"I=\s*(-?[\d.]+)A")
# vehicle_sim's true maxima over every model step, printed once at exit.
VEH_PEAKS = re.compile(
    r"peaks over (\d+) model steps: I=(-?[\d.]+)A vmax=([\d.]+)V "
    r"soc=([\d.]+)%")
# Spec 8.2 frames as the vehicle sim taps them off the segment.
DIAG_FRAME = re.compile(
    r"diagframe t=([\d.]+) id=0x([0-9A-Fa-f]{3}) data=([0-9a-f]{16})")
# The release, from the core's own event: spec 8.3's fields, a=vmax
# b=chg_max (cA) c=vmin, as the board and (from 817f7cf) interposer_sim both
# write it. One form: the NAMED/BOARD pair of before 2026-10-14 is gone.
TOC = re.compile(r"top of charge reached a=(\d+) b=-?\d+ c=(\d+)")
# vehicle_sim, once: the first bcm_soc of 100 on the bus (spec 9).
SOC100 = re.compile(r"BMS: bcm_soc reads 100 % on the bus at t=([\d.]+)s")
RELEASE_VMAX_MV = 3585          # spec 5.1 (47c31278)
# REPEAT start, any log: a=flow b=mode c=frames (spec 8.3 fields); the
# timestamped sim-only twin is REPEAT_EV_T below.
REPEAT_EV = re.compile(r"REPEAT: [^\n]*? a=-?\d+ b=-?\d+ c=(\d+)")
FINAL_SYNTH = re.compile(r"final state=\w+.*synth=(\d+)")
# The board prints no exit line. Its 1 Hz diag line carries the same counter
# (8.3, synth=), so on a board log the last one is the final count. It counts
# since boot: a reset after a burst would undercount it, and fail short.
BOARD_SYNTH = re.compile(r"^(?:\d\d:\d\d:\d\d )?diag st=\w+ [^\n]*?"
                         r"\bsynth=(\d+)", re.M)
CHG_MODE = re.compile(r"charger: mode (\w+) -> (\w+) \(setpoint ([\d.]+) A\)")
CHG_STATE = re.compile(r"charger: state (\d+) -> (\d+) ")
CHG_ANY = re.compile(
    r"charger: (?:mode (?P<mf>\w+) -> (?P<mt>\w+) \(setpoint (?P<sp>[\d.]+) A\)"
    r"|state (?P<sf>\d+) -> (?P<st>\d+) )")

# The schema doc's 0x7F4 B2 values (schema 4 adds 6 = HOLD, spec 5.2).
DIAG_STATES = {0: "PASSTHROUGH", 1: "MONITOR", 2: "OVERRIDE",
               4: "TERMINATED", 5: "SAFE", 6: "HOLD"}


def parse_diag_frames(veh_text):
    """-> list of (sim_t, id, payload bytes), in order."""
    out = []
    for t, fid, body in DIAG_FRAME.findall(veh_text):
        out.append((float(t), int(fid, 16), bytes.fromhex(body)))
    return out


def _leader_release_check(intp, veh, diag, before_soc_100):
    """-> (ok, why) for release_on_leader()."""
    vmax, _vmin = release_vmax_vmin(intp)
    if vmax is None:
        return (False, "no release event")
    if vmax < RELEASE_VMAX_MV:
        return (False, "released at vmax %d mV, below the leader's %d mV "
                       "(spec 5.1)" % (vmax, RELEASE_VMAX_MV))
    if not before_soc_100:
        return (True, "released at vmax %d mV (spec 5.1: >= %d)"
                % (vmax, RELEASE_VMAX_MV))
    hold = [t for t, fid, body in diag
            if fid == 0x7F4 and len(body) > 2 and body[2] == 6]
    if not hold:
        return (False, "released at vmax %d mV but no 0x7F4 ever reported "
                       "HOLD, so the release time is unknown" % vmax)
    m = SOC100.search(veh)
    t100 = float(m.group(1)) if m else None
    if t100 is not None and hold[0] >= t100:
        return (False, "the first HOLD frame at t=%.1f s is not before "
                       "bcm_soc read 100 %% on the bus at t=%.1f s"
                % (hold[0], t100))
    return (True, "released at vmax %d mV; first HOLD frame at t=%.1f s, %s"
            % (vmax, hold[0], "bcm_soc never read 100 %" if t100 is None
               else "%.1f s before bcm_soc read 100 %%" % (t100 - hold[0])))


def release_vmax_vmin(intp_text):
    """(vmax_mV, vmin_mV) at the release, or (None, None)."""
    m = TOC.search(intp_text)
    if m is None:
        return (None, None)
    return (int(m.group(1)), int(m.group(2)))


# The check below reads TWO logs, so it needs one clock. Both sims print
# the host wall clock at 1 s resolution and are started about 1.5 s apart
# on the same day, so seconds-of-day compares directly -- with one
# wrinkle: a scenario can cross midnight, and 00:00:01 is not later than
# 23:59:59. _stamped() unwraps that per log.
LOG_TS = re.compile(r"^(\d\d):(\d\d):(\d\d) ")

# Bumped whenever the RULE changes, so a recorded verdict can be quoted
# with the check that produced it.
#   1  the first entry into mode 3 anywhere in the log
#   2  (2026-10-05) anchored to the core's RELEASE
#   3  (2026-10-09) the release must enter HOLD
#   4  (2026-10-10) no 1.0-4.0 A band on the entry setpoint (rule 6 judges it)
RELEASED_INTO_HOLD_REV = 4


def _stamped(text):
    """[(abs_s, line)] -- seconds of day, midnight unwrapped.

    A line with no timestamp inherits the last one seen, so a
    continuation line sorts with the line it belongs to instead of
    being silently dropped out of the ordering.
    """
    out = []
    prev = None
    day = 0
    for line in text.splitlines():
        m = LOG_TS.match(line)
        if m:
            s = (int(m.group(1)) * 3600 + int(m.group(2)) * 60
                 + int(m.group(3)))
            # Only a step backwards of more than an hour is midnight.
            # Anything smaller is two lines sharing a second, written
            # out of order, which must not shift the whole log a day.
            if prev is not None and s < prev - 3600:
                day += 86400
            prev = s
        out.append((None if prev is None else prev + day, line))
    return out


RELEASE_LINE = re.compile(r"\[(\w+)\] RELEASE")
# The board's spec 8.3 form, "[uptime ms] STATE  RELEASE: ...": the state is
# the word after the uptime (step 4 item 6, 2026-10-15: RELEASE_LINE alone
# never matched a board line, and released_into_hold() reported "the core
# never logged a RELEASE" over a board log that has one).
RELEASE_LINE_BOARD = re.compile(r"\[\d+\] (\w+)\s+RELEASE\b")

# SerialTap's wall-clock mark in the stamped copy.
WALL_MARK = re.compile(r"^([\d.]+)\t# wall=([\d.]+)$")


def board_text_wall(stamped_path, wall_minus_perf=None):
    """The board's serial lines in the sims' 'HH:MM:SS line' form, from
    SerialTap's stamped copy, so the checks that set the core's lines
    against the charger's and the vehicle's logs can read a board run.
    The offset comes from the tap's wall mark, or is given (a log recorded
    before the mark, offset from elsewhere). None when there is neither."""
    rows, off = [], wall_minus_perf
    for ln in open(stamped_path, encoding="utf-8", errors="replace"):
        ln = ln.rstrip("\n")
        m = WALL_MARK.match(ln)
        if m:
            if off is None:
                off = float(m.group(2)) - float(m.group(1))
            continue
        h, _, line = ln.partition("\t")
        try:
            rows.append((float(h), line))
        except ValueError:
            pass
    if off is None:
        return None
    return "\n".join(time.strftime("%H:%M:%S ", time.localtime(h + off))
                     + line for h, line in rows) + "\n"


def _release_event(intp_text):
    """-> (seconds of day, state the core logged it in) at the core's first
    RELEASE, or (None, None) if it never came. The state is the one the
    core was in after the event: spec 5.2 (eb9b9d13) releases into HOLD;
    before HOLD existed it was TERMINATED."""
    for t, line in _stamped(intp_text):
        m = RELEASE_LINE.search(line) or RELEASE_LINE_BOARD.search(line)
        if m:
            return t, m.group(1)
    return None, None


def _release_time(intp_text):
    """Seconds of day at the core's RELEASE, or None if it never came."""
    return _release_event(intp_text)[0]


def _released_into_hold(chg_text, intp_text):
    """-> (ok, why). See released_into_hold()."""
    rel, rel_state = _release_event(intp_text)
    if rel is None:
        return (False, "the core never logged a RELEASE, so there is no "
                       "release for the charger's behaviour to be measured "
                       "against. This is a DIFFERENT failure from the "
                       "charger mishandling a release, and it is not "
                       "evidence about the charger at all")
    # Spec 9 (eb9b9d13): "the core released into our hold (... core in
    # HOLD ...)". The core's own event carries the state it entered.
    if rel_state != "HOLD":
        return (False, "the core's RELEASE left it in %s, not HOLD -- spec "
                       "5.2 releases into our hold" % rel_state)

    state = None
    before = []          # entries into mode 3 BEFORE the release
    entry = None         # (t, setpoint, state) at the post-release entry
    for t, line in _stamped(chg_text):
        if "HANDLE PULLED" in line or "FAULT" in line:
            break        # everything after this is teardown
        m = CHG_STATE.search(line)
        if m:
            state = int(m.group(2))
            continue
        m = CHG_MODE.search(line)
        if not m:
            continue
        frm, to, sp = m.group(1), m.group(2), float(m.group(3))
        # Stamped to the second, so a transition in the SAME second as
        # the release IS the release, not something preceding it.
        if t is not None and t < rel:
            if to == "CHARGER_LOW_POWER":
                before.append((line.split(" ", 1)[0], sp))
            continue
        if entry is None:
            if to != "CHARGER_LOW_POWER":
                return (False, "the first mode change at or after the "
                               "release was -> %s, not into the VCU's hold"
                        % to)
            if frm != "CHARGER":
                return (False, "the charger entered mode 3 from %s, not "
                               "CHARGER" % frm)
            entry = (t, sp, state)
        else:
            return (False, "the charger left mode 3 again (-> %s) before "
                           "the handle pull" % to)

    # Entries before the release are LEGAL and are reported rather than
    # skipped. Above the ceiling (spec 7) the VCU commands Low Power
    # during the arm delay, and spec 3 requires that to reach the charger
    # untouched -- so a correct run has two entries, and rev 1 of this
    # check read the second one as the charger leaving the hold.
    earlier = ("" if not before else
               "; %d earlier entry into mode 3 (%s), before the release, "
               "which spec 3 requires to pass through untouched"
               % (len(before),
                  ", ".join("%s at %.2f A" % b for b in before)))

    if entry is None:
        return (False, "the charger never entered mode 3 after the release "
                       "-- it sat in CHARGER, which is the spec 4.1 defect "
                       "this check exists for" + earlier)
    _t, sp, st = entry
    if st != 12:
        return (False, "the VCU's Low Power reached the charger after the "
                       "release, but it was in state %s, not 12"
                       % st + earlier)
    return (True, "mode 3 in state 12 at %.2f A, entered at or after the "
                  "release and held to the handle pull%s" % (sp, earlier))


# Spec 4.1 bursts: "60 frames at 50 ms" (20 until 2026-12-28, user). The
# spec's literals, NOT the core's Config (tester, 2026-10-07): taking them
# from the product meant a core whose Config drifted to 10 frames would have
# been scored against 10 and passed.
BURST_FRAMES = 60
BURST_PERIOD_MS = 50
BURST_MS = BURST_FRAMES * BURST_PERIOD_MS

# Spec 8.2 and the schema doc at schema 5 (user, 2026-11-23): schema 5, the
# hand-kept firmware version retired, so 0x7F4 B1 and 0x7F7 B4-B5
# (intp_fw_ver and intp_fw_ver16 through schema 4, last value 9) are
# reserved and sent 0. Spec 9 asks every scenario for state and schema
# version. Literals for the same reason; diag_schema_check.py checks this
# value against the DBC's DiagSchemaVersion.
SPEC_SCHEMA_VER = 5
# (byte, its field through schema 4) of each reserved byte, per frame id
SPEC_RESERVED = {0x7F4: ((1, "intp_reserved_b1"),),
                 0x7F7: ((4, "intp_reserved16"), (5, "intp_reserved16"))}

# Spec 8.2, schema 5: interposer_sim's line with the core's misfit count
# over the run (machine.py diag_misfits), on an emulated run
DIAG_MISFITS = re.compile(r"diag misfits=(\d+) \(spec 8\.2")

# A timestamped REPEAT, and the vehicle-side markers of the VCM changing
# page 00: a mode command, or the energy-flow bit going to 0. "VCM: charger
# left state ..." is NOT one of these -- it is the VCM noticing something,
# and it says itself that the command follows in REACT_HOLD_S.
# REPEAT start: a=flow b=mode c=frames (spec 8.3 fields). Timestamped, so
# sim logs only -- the board's line carries device time, not the host clock.
REPEAT_EV_T = re.compile(r"^(\d\d:\d\d:\d\d) .*?REPEAT: [^\n]*? a=-?\d+ "
                         r"b=-?\d+ c=(\d+)\s*$", re.M)
# How a burst ENDED: a=sent b=announced c=reason code, the board's form and
# (from 817f7cf) the sim's. One form since 2026-10-14.
REPEAT_END = re.compile(r"REPEAT ended a=(\d+) b=(\d+) c=(\d+)")
# The reason codes, as published in firmware/README.md ("Why a repeat
# ended"), named in the words the per-burst scorer reports.
REPEAT_END_REASONS = {0: "complete",
                      1: "superseded by the VCU's page 00",
                      2: "abandoned on session reset",
                      3: "replaced by a new repeat"}

VCU_PAGE00 = re.compile(
    r"^(\d\d:\d\d:\d\d) .*?VC[UM]: (?:commanding|dropping energy flow)", re.M)

# Spec 6.1 session boundaries, as the sims record them -- the witnesses for a
# burst that ends "abandoned on session reset" (spec 4.1: a repeat ends early
# on "a session boundary (6.1), which resets any repeat"):
#  - the VCM commands STAND_BY or EXPORT (vehicle log);
#  - the pilot timer steps back: charger_sim logs PILOT TIMER BACK TO 0
#    after the VCM's STAND_BY, at a handle pull (spec 9, 2026-10-08; until
#    then it zeroed the timer at the pull itself, so a HANDLE PULLED line no
#    longer witnesses a step-back) and, from shared/models 2026.12.28.14,
#    at a stop with the plug in too; and a replug restarts it from 0
#    (charger log);
#  - no charger status for 20 s: the boundary falls 20 s after the charger
#    log's GOING SILENT line. Like _burst_window, this assumes 1x, where a
#    log stamp is sim time.
VCU_BOUNDARY = re.compile(
    r"^(\d\d:\d\d:\d\d) .*?VC[UM]: commanding (?:STAND_BY|EXPORT)", re.M)
CHG_PILOT_BACK = re.compile(
    r"^(\d\d:\d\d:\d\d) .*?charger: (?:PILOT TIMER BACK TO 0|HANDLE REPLUGGED)",
    re.M)
CHG_SILENT = re.compile(r"^(\d\d:\d\d:\d\d) .*?charger: GOING SILENT", re.M)
CHG_SILENCE_S = 20                 # spec 6.1


def _secs(hhmmss):
    h, m, s = hhmmss.split(":")
    return int(h) * 3600 + int(m) * 60 + int(s)


def _page00_in_burst(veh_text, start_hhmmss, frames=None):
    """Did the VCU change page 00 inside this burst? -> [stamps].

    Both logs are stamped to the second and a burst is `frames` x 50 ms
    long, so the window is widened by one second at the top: at this
    resolution a
    frame in the second after the burst's nominal end cannot be told from
    one just inside it. That is deliberately the permissive direction --
    it can only ever EXCUSE a short burst, never condemn a complete one,
    and the mutation tests pin the direction that must still fail.
    """
    t0, t1 = _burst_window(start_hhmmss, frames)
    return [t for t in VCU_PAGE00.findall(veh_text)
            if t0 <= _secs(t) <= t1]


def _boundary_in_burst(veh_text, chg_text, start_hhmmss, frames=None):
    """-> [(stamp, what)] spec 6.1 boundaries inside this burst's window."""
    t0, t1 = _burst_window(start_hhmmss, frames)
    hits = []
    for t in VCU_BOUNDARY.findall(veh_text):
        if t0 <= _secs(t) <= t1:
            hits.append((t, "VCU STAND_BY/EXPORT"))
    for t in CHG_PILOT_BACK.findall(chg_text or ""):
        if t0 <= _secs(t) <= t1:
            hits.append((t, "pilot timer back to 0"))
    for t in CHG_SILENT.findall(chg_text or ""):
        if t0 <= _secs(t) + CHG_SILENCE_S <= t1:
            hits.append((t, "charger silent since %s, 20 s" % t))
    return hits


def _burst_window(start_hhmmss, frames=None):
    """-> (t0, t1) seconds, the window a burst of `frames` (the spec's
    BURST_FRAMES by default) started at `start` occupies.

    One definition for both the superseding check and the spec 4.1
    replaced check, so the two cannot drift apart. The +1 second is the
    log resolution: both logs are stamped to the second, so an event in
    the second after the burst's nominal end cannot be distinguished from
    one just inside it. Permissive by choice -- it can only ever EXCUSE a
    short burst, never condemn a complete one -- and the mutation tests
    pin the direction that must still fail.
    """
    t0 = _secs(start_hhmmss)
    ms = (BURST_FRAMES if frames is None else frames) * BURST_PERIOD_MS
    return (t0, t0 + (ms + 999) // 1000 + 1)


def _release_repeat_complete(intp_text):
    """-> (ok, why). See release_repeat_complete(): the first REPEAT at or
    after the core's RELEASE line ended COMPLETE, 60 of 60."""
    rel = None
    start = None
    for line in intp_text.splitlines():
        if rel is None:
            if RELEASE_LINE.search(line) or RELEASE_LINE_BOARD.search(line):
                rel = line
            continue
        if start is None:
            if REPEAT_EV.search(line):
                start = line
            continue
        m = REPEAT_END.search(line)
        if m:
            sent, ann, code = (int(x) for x in m.groups())
            why = "the release's repeat ended %s, %d of %d" % (
                REPEAT_END_REASONS.get(code, "reason %d" % code), sent, ann)
            if (sent, ann, code) == (BURST_FRAMES, BURST_FRAMES, 0):
                return (True, why)
            return (False, why + "; spec 9 asks for COMPLETE with %d frames "
                    "sent" % BURST_FRAMES)
    if rel is None:
        return (False, "the core never logged a RELEASE")
    if start is None:
        return (False, "no REPEAT after the core's RELEASE (spec 4.1)")
    return (False, "the release's repeat has no end line (spec 8.3)")


def _burst_ends(intp_text):
    """-> [(sent, announced, reason_text)] in log order, or None.

    None means this log predates the REPEAT-ended line entirely, which is
    the only case allowed to fall back to the aggregate score. A log with
    SOME ends and not others is not a fallback case: it is a log that lost
    one, and that has to fail.
    """
    ends = REPEAT_END.findall(intp_text)
    if ends:
        return [(int(sent), int(ann),
                 REPEAT_END_REASONS.get(int(c), "reason %s" % c))
                for sent, ann, c in ends]
    return None


def _score_per_burst(starts, ends, synth, veh_text, frames, chg_text=""):
    """-> (ok, why). Every burst answered for on its own evidence.

    The aggregate score cannot attribute a shortfall. With two bursts,
    `synth 21 of 40` plus one superseding frame inside the FIRST burst's
    window passes -- while the same logs fit "burst 1 complete, burst 2 sent
    1 with nothing superseding it", which is a defect. Found by the review
    session on 2026-10-05 by mutating a real two-burst log (20-frame
    repeats): the aggregate
    bound, want - frames x superseded, is simply too loose to see it.

    The vehicle log stays the witness. The core's own reason says WHICH
    burst to look at; it never excuses one on its own authority, so a core
    that mislabelled a dropped burst as superseded still fails.
    """
    if len(ends) != len(starts):
        return (False, "%d REPEAT(s) but %d end line(s) -- a burst never "
                       "reported how it ended, so its count is unaccounted "
                       "for" % (len(starts), len(ends)))

    total = 0
    notes = []
    for i, ((t, ann_s), (sent, ann_e, why)) in enumerate(zip(starts, ends)):
        if int(ann_s) != ann_e:
            return (False, "burst %d announced %s at the start and %d at the "
                           "end" % (i + 1, ann_s, ann_e))
        total += sent
        if sent > ann_e:
            return (False, "burst %d sent %d of %d -- more than it announced"
                    % (i + 1, sent, ann_e))
        if why.startswith("complete"):
            if sent != ann_e:
                return (False, "burst %d reports COMPLETE but sent %d of %d"
                        % (i + 1, sent, ann_e))
            notes.append("burst %d at %s %d/%d complete"
                         % (i + 1, t, sent, ann_e))
            continue
        if why.startswith("superseded"):
            hits = _page00_in_burst(veh_text, t, frames)
            if not hits:
                return (False, "burst %d at %s reports SUPERSEDED at %d of "
                               "%d, but the vehicle log shows no VCU page 00 "
                               "inside its window -- the core's own reason "
                               "does not get to excuse it"
                        % (i + 1, t, sent, ann_e))
            notes.append("burst %d at %s %d/%d superseded, VCU page 00 at %s"
                         % (i + 1, t, sent, ann_e, hits[0]))
            continue
        if why.startswith("replaced"):
            # SPEC 4.1, 2026-10-05: "A repeat that starts while another is
            # still being sent replaces it: the earlier one stops there,
            # the frames it already sent stand, and only the new command
            # continues."
            #
            # The replacement is the evidence, and it has to be IN THIS
            # BURST'S WINDOW. A REPLACED end with no later REPEAT, or one
            # whose next REPEAT starts after this burst could still have
            # been running, is a burst that stopped for some other reason
            # wearing this label -- and the core's own reason never
            # excuses a count on its own authority. Same rule as
            # SUPERSEDED, different witness: there the vehicle log is the
            # witness, here the next REPEAT line is.
            if i + 1 >= len(starts):
                return (False, "burst %d at %s reports REPLACED at %d of %d, "
                               "but no later REPEAT exists -- nothing "
                               "replaced it, so its frames are unaccounted "
                               "for" % (i + 1, t, sent, ann_e))
            t_next = starts[i + 1][0]
            w0, w1 = _burst_window(t, frames)
            if not (w0 <= _secs(t_next) <= w1):
                return (False, "burst %d at %s reports REPLACED at %d of %d, "
                               "but the next REPEAT starts at %s, outside "
                               "its window %d..%d s -- this burst had "
                               "already finished or been abandoned, so "
                               "REPLACED is the wrong reason"
                        % (i + 1, t, sent, ann_e, t_next, w0, w1))
            # The hook only fires with frames still owed, so a REPLACED
            # that claims it sent everything it announced contradicts the
            # code that writes it.
            if sent == ann_e:
                return (False, "burst %d at %s reports REPLACED at %d of %d "
                               "-- a burst with nothing left to send cannot "
                               "be replaced; it would have reported COMPLETE"
                        % (i + 1, t, sent, ann_e))
            notes.append("burst %d at %s %d/%d replaced, next REPEAT at %s"
                         % (i + 1, t, sent, ann_e, t_next))
            continue
        if why.startswith("abandoned"):
            # SPEC 4.1, 2026-10-07: a repeat ends early on "a session
            # boundary (6.1), which resets any repeat", and "a repeat that
            # sends fewer than 60 must be explained" by it. The witness is
            # the boundary in the sims' own logs, inside this burst's
            # window -- never the core's label (tester, 2026-10-08; until
            # the spec text landed, every ABANDONED end failed).
            hits = _boundary_in_burst(veh_text, chg_text, t, frames)
            if not hits:
                return (False, "burst %d at %s reports ABANDONED at %d of "
                               "%d, but neither log shows a spec 6.1 "
                               "session boundary inside its window -- the "
                               "core's own reason does not get to excuse it"
                        % (i + 1, t, sent, ann_e))
            if sent == ann_e:
                return (False, "burst %d at %s reports ABANDONED at %d of "
                               "%d -- a burst with nothing left to send "
                               "cannot be abandoned; it would have reported "
                               "COMPLETE" % (i + 1, t, sent, ann_e))
            notes.append("burst %d at %s %d/%d abandoned, boundary %s at %s"
                         % (i + 1, t, sent, ann_e, hits[0][1], hits[0][0]))
            continue
        # Any other reason -- a code the harness does not know -- FAILS
        # (tester, 2026-10-07). Rev 1's comment said it was "reported rather
        # than waved through" and then returned True.
        return (False, "burst %d at %s ended %d of %d '%s' -- a reason the "
                       "spec does not account for, and nothing here "
                       "witnesses it" % (i + 1, t, sent, ann_e, why))

    if synth is not None and total != synth:
        return (False, "the per-burst counts sum to %d but the core's final "
                       "synth is %d -- a run whose own two numbers disagree "
                       "is not a pass" % (total, synth))
    return (True, "per-burst: " + "; ".join(notes))


def _repeat_bursts(intp_text, veh_text, frames=None, chg_text=""):
    """-> (ok, why). Spec 4.1 repeats, and what may legitimately cut one short.

    Two halves, because either alone passes while the other is broken: every
    REPEAT event must announce `frames`, and the `synth` counter must account
    for them. A core that logged 60 and sent 5 fails the second.
    `frames` is the spec's BURST_FRAMES; a log recorded under the spec's
    earlier 20 (until 2026-12-28) is scored with frames=20.

    A SHORT BURST IS LEGITIMATE WHEN THE VCU SUPERSEDED IT. Spec 4.1: "A
    page-00 frame from the VCU during a repeat ends the repeat; the VCU's
    frame is the truth." Any achieved count therefore passes when the vehicle
    log shows the VCU changing page 00 inside the burst window -- and a short
    burst with NO such frame still fails, which is what this check is for.

    WHY THE TOLERANCE IS UNCONDITIONAL AND NOT "60 MINUS A FEW". The VCU
    drops energy flow REACT_HOLD_S = 1.0 s after the charger leaves state 12.
    A burst is 60 frames x 50 ms = 3,000 ms (spec 4.1), so that flow drop
    ends a trip's repeat at about a third of it, wherever the VCU's timing
    puts it: the achieved count is the VCU's, not a property of the core.
    With the 20-frame repeat (until 2026-12-28) the two were a dead heat:
    `fault-during-override` sent 13 at 1x, 19 at 5x and 7 on the board, and
    rev 1, which demanded exactly 20, could only FAIL on this scenario.

    THE WITNESS IS THE VEHICLE LOG, not the core's own REPEAT line. Using the
    core's account of why it stopped to excuse the core's own short burst is
    partly self-certifying; the VCU's close-out is recorded at the source
    that caused it.

    The achieved count stays in the why-string either way, so a drift from 13
    to 3 is visible in the output even while both legitimately pass.
    """
    if frames is None:
        frames = BURST_FRAMES
    counts = [int(n) for n in REPEAT_EV.findall(intp_text)]
    if not counts:
        return (False, "no REPEAT event at all, so there is nothing here to "
                       "be right about")
    bad = [c for c in counts if c != frames]
    if bad:
        return (False, "a REPEAT announced %s frames, not %d"
                % (bad, frames))

    m = FINAL_SYNTH.search(intp_text)
    board = BOARD_SYNTH.findall(intp_text) if m is None else []
    if m is None and not board:
        return (False, "%d burst(s) announced, but the core printed no final "
                       "synth counter, so what it actually sent is unknown "
                       "-- which is not the same as having sent it"
                % len(counts))
    synth = int(m.group(1)) if m is not None else int(board[-1])
    want = frames * len(counts)

    # PREFER PER-BURST. The aggregate below cannot attribute a shortfall to
    # a particular burst, so it passes logs that are equally consistent with
    # a burst dropped for no reason at all. Only a log with NO end lines --
    # recorded before the two cores began reporting them -- is scored in
    # aggregate, and it says so in the why-string.
    ends = _burst_ends(intp_text)
    if ends is not None:
        starts = REPEAT_EV_T.findall(intp_text)
        if len(starts) == len(counts):
            return _score_per_burst(starts, ends, synth, veh_text, frames,
                                    chg_text)
        return (False, "%d end line(s) present but only %d of %d REPEAT "
                       "lines carry a wall-clock stamp, so no burst can be "
                       "placed in time"
                % (len(ends), len(starts), len(counts)))

    if synth == want:
        return (True, "aggregate (no end lines): %d burst(s) %s, synth %d, every one complete"
                % (len(counts), counts, synth))
    if synth > want:
        return (False, "synth %d exceeds the %d announced across %d burst(s) "
                       "-- more frames went out than any REPEAT claimed"
                % (synth, want, len(counts)))

    # Short. Spec 4.1 permits exactly one cause, so find it or fail.
    starts = REPEAT_EV_T.findall(intp_text)
    if len(starts) != len(counts):
        return (False, "synth %d is short of %d, and %d of %d REPEAT lines "
                       "carry no wall-clock stamp, so the cause cannot be "
                       "established from these logs. A short burst whose "
                       "cause cannot be shown is a failure, not a pass"
                % (synth, want, len(counts) - len(starts), len(counts)))

    superseded = []
    for t, _n in starts:
        hits = _page00_in_burst(veh_text, t, frames)
        if hits:
            superseded.append((t, hits[0]))
    if not superseded:
        return (False, "synth %d of %d announced, and the VCU changed page 00 "
                       "inside NONE of the %d burst window(s) -- nothing "
                       "superseded the repeat, so frames the core announced "
                       "were never sent"
                % (synth, want, len(counts)))

    floor = want - frames * len(superseded)
    if synth < floor:
        return (False, "synth %d is below %d, the least the %d burst(s) with "
                       "no superseding frame could have sent between them, "
                       "so the shortfall is larger than spec 4.1 accounts for"
                % (synth, floor, len(counts) - len(superseded)))
    return (True, "aggregate (no end lines): %d burst(s) %s, synth %d of %d; %d cut short by the VCU's "
                  "own page 00 (%s), which spec 4.1 makes the truth"
            % (len(counts), counts, synth, want, len(superseded),
               ", ".join("burst at %s superseded at %s" % s
                         for s in superseded)))


def _diag_check(sc, diag, fstate, intp="", veh="", at_stop=None):
    """-> (ok, why) for diag_frames_ok(). Spec 9 at c383868a834b6158 (user,
    2026-10-10): every scenario decodes the diagnostic CAN frames "except a
    scenario that runs the core in bypass, which is exempt by its own
    declaration (`--bypass`, as in 9.1); a scenario that does not declare it
    and shows no diagnostic frames fails". So the exemption is keyed off the
    scenario DECLARING --bypass, never off its name or off no frames having
    appeared -- the same rule as the L1 replay."""
    if "--bypass" in sc.interposer:
        return (True, "not applicable: the scenario declares --bypass, so "
                      "there is no core to report (spec 9)")
    return _diag_frames_ok(diag, fstate, intp=intp, veh=veh, at_stop=at_stop)


# Spec 2.3 (d9f49ea6, user 2026-10-13) in the sims' logs: interposer_sim's
# port switches and vehicle_sim's witness of the status frames by mode
VPORT_SWITCH = re.compile(r"VPORT (normal|listen-only): .*\(core state "
                          r"(\w+)\)")
VPORT_WITNESS = re.compile(r"vport witness: (\d+) status frame\(s\) in normal "
                           r"mode, (\d+) in the power-up round, (\d+) "
                           r"outside \(spec 2\.3\)(.*)")
VPORT_DROPPED = re.compile(r"vport: .*?(\d+) frame\(s\) toward the vehicle "
                           r"dropped in listen-only")


def _diag_frames_ok(diag, fstate, intp="", veh="", at_stop=None):
    """-> (ok, why). Every frame carries the schema version the harness was
    built against (schema 5) and 0 in each reserved byte (SPEC_RESERVED),
    and the last 0x7F4 agrees with the core's state when it was sent:
    at_stop, a board run's (state, when) from board_state_at_vehicle_stop(),
    else the final state. A wrong version is the one error a decoder cannot
    otherwise see: the fields are all in range and all mean something
    else."""
    if not diag:
        return (False, "none seen on the vehicle segment")
    by_id = {}
    for _t, fid, body in diag:
        by_id.setdefault(fid, []).append(body)
    missing = [i for i in (0x7F4, 0x7F5, 0x7F6, 0x7F7) if i not in by_id]
    if missing:
        return (False, "missing %s" % ", ".join("0x%03X" % i for i in missing))

    for body in by_id[0x7F4]:
        if body[0] != SPEC_SCHEMA_VER:
            return (False, "0x7F4 schema %d, spec %d"
                    % (body[0], SPEC_SCHEMA_VER))
    # Reading 15 (tracker F): the version in EVERY decoded 0x7F7, not the
    # last one only.
    for b in by_id[0x7F7]:
        if b[6] != SPEC_SCHEMA_VER:
            return (False, "0x7F7 reports schema %d, spec %d"
                    % (b[6], SPEC_SCHEMA_VER))
    # Schema 5: the reserved bytes are 0 in every frame
    for fid, spots in sorted(SPEC_RESERVED.items()):
        for i, body in enumerate(by_id[fid]):
            for byte, name in spots:
                if body[byte] != 0:
                    return (False, "0x%03X #%d B%d (%s) = %d; schema 5: "
                                   "reserved, sent 0" % (fid, i + 1, byte,
                                                         name, body[byte]))

    # Schema 4 (7c866acd6f804161), 0x7F4: B4 bit 5 override_active is "1
    # while the core is rewriting the VCU's commands: OVERRIDE ... and HOLD"
    # (user, 2026-10-09), so 0 in every other state; B5 is "our commanded
    # current on page 01 ... (255 = not commanding): the override command
    # in OVERRIDE, the hold setpoint in HOLD".
    rewriting = ("OVERRIDE", "HOLD")
    for body in by_id[0x7F4]:
        st = DIAG_STATES.get(body[2], "?%d" % body[2])
        bit5 = (body[4] >> 5) & 1
        if bit5 != (1 if st in rewriting else 0):
            return (False, "0x7F4 in %s has override_active (B4 bit 5) = %d"
                           "; schema 4: 1 in OVERRIDE and HOLD, else 0"
                    % (st, bit5))
        if st in rewriting and body[5] == 255:
            return (False, "0x7F4 in %s reports B5 = 255 (not commanding); "
                           "schema 4: our page-01 current" % st)
        if st not in rewriting and body[5] != 255:
            return (False, "0x7F4 in %s reports B5 = %d; schema 4: 255 when "
                           "not commanding" % (st, body[5]))

    last_state = DIAG_STATES.get(by_id[0x7F4][-1][2], "?%d"
                                 % by_id[0x7F4][-1][2])
    # Spec 2.3: the last 0x7F4 is judged against the core's state when it
    # was sent. A run that ends in listen-only sent its last frame before
    # the port fell back, so that is the state at the last fall-back
    # (reviewer, 2026-10-13). Otherwise it is the state when vehicle_sim
    # stopped (user, 2026-10-28): on a board run at_stop, read off the
    # serial log, since the board's final state can come after the trailing
    # trip the stop causes; an emulated run has no settle, so its final
    # state is the state at the stop.
    sw = VPORT_SWITCH.findall(intp or "")
    if sw and sw[-1][0] == "listen-only":
        want, when = sw[-1][1], "when the port went listen-only"
    elif at_stop is not None:
        want, when = at_stop
    else:
        want, when = fstate, "at the end of the run"
    if last_state != want:
        return (False, "last 0x7F4 says %s, the core was %s %s"
                % (last_state, want, when))
    extra = ""
    m = VPORT_WITNESS.search(veh or "")
    if m:
        n_norm, n_boot, n_out = (int(m.group(1)), int(m.group(2)),
                                 int(m.group(3)))
        if n_out:
            return (False, "%d status frame(s) on the vehicle segment while "
                           "the port should be listen-only (spec 2.3)%s"
                    % (n_out, m.group(4)))
        extra = ("; spec 2.3: %d in normal mode, %d in the power-up round, "
                 "0 outside" % (n_norm, n_boot))
        d = VPORT_DROPPED.search(intp or "")
        if d:
            extra += (", %s frame(s) toward the vehicle dropped in "
                      "listen-only" % d.group(1))
    return (True, "%d frames, schema %d, reserved bytes 0, last 0x7F4 %s "
                  "(%s %s)%s" % (len(diag), SPEC_SCHEMA_VER, last_state,
                                 "the core's state", when, extra))


def diag_misfits_check(intp):
    """-> (ok, why). Spec 8.2, schema 5 (user, 2026-11-23): "the packer's
    misfit count is always 0, and a misfit is a defect". Read from
    interposer_sim's last DIAG_MISFITS line, on an emulated run; a log
    without the line fails, so a sim that stops printing it cannot pass."""
    found = DIAG_MISFITS.findall(intp or "")
    if not found:
        return (False, "no 'diag misfits=' line in interposer_sim's log")
    n = int(found[-1])
    if n:
        return (False, "the packer reported %d misfit(s); spec 8.2: always "
                       "0, a misfit is a defect" % n)
    return (True, "0 over the run (interposer_sim, machine.py)")


def _no_rewrite_after_terminated(diag):
    """-> (ok, why). Spec 5.2: `modified` (0x7F6 B0-B3) stops moving once
    0x7F4 reports TERMINATED."""
    t_term = None
    for t, fid, body in diag:
        if fid == 0x7F4 and DIAG_STATES.get(body[2]) == "TERMINATED":
            t_term = t
            break
    if t_term is None:
        return (False, "the core never reported TERMINATED")
    mods = [int.from_bytes(body[0:4], "little")
            for t, fid, body in diag if fid == 0x7F6 and t >= t_term]
    if len(mods) < 2:
        return (False, "only %d counter frame(s) after TERMINATED at t=%.0fs "
                       "-- not enough to show the count stopped"
                % (len(mods), t_term))
    if len(set(mods)) != 1:
        return (False, "modified moved after TERMINATED: %s"
                % sorted(set(mods)))
    return (True, "%d counter frames after TERMINATED at t=%.0fs, all "
                  "modified=%d" % (len(mods), t_term, mods[0]))


def _b1_lines(veh):
    """-> (lp_t, hold_s, back_t, flow_dropped_before_back) from the
    vehicle sim's VCU lines; None where a line is missing."""
    m = B1_LP.search(veh)
    lp_t, hold_s = (float(m.group(1)), float(m.group(2))) if m else (None,
                                                                    None)
    b = B1_BACK.search(veh)
    back_t = float(b.group(1)) if b else None
    fd = VCU_FLOW_DROP.search(veh)
    dropped = fd is not None and (b is None or fd.start() < b.start())
    return lp_t, hold_s, back_t, dropped


def _b1_transient(veh, diag, hold_s):
    """-> (ok, why) for the b1_transient premise."""
    lp_t, logged_hold, back_t, _ = _b1_lines(veh)
    if hold_s is None:
        if lp_t is not None or back_t is not None:
            return (False, "B1 is off in this case, but the VCU ran a "
                           "start-up transient (Low Power at t=%s s)" % lp_t)
        return (True, "no start-up transient (B1 off)")
    if lp_t is None:
        return (False, "no start-up transient in the vehicle log")
    t_end = diag[-1][0] if diag else None
    if back_t is None:
        if t_end is not None and t_end < lp_t + hold_s:
            return (True, "Low Power at t=%.2f s, held past the run's end "
                          "(t=%.1f s, set %.1f s)" % (lp_t, t_end, hold_s))
        return (False, "Low Power at t=%.2f s and no return to CHARGER "
                       "although the run went on past the %.1f s hold"
                % (lp_t, hold_s))
    held = back_t - lp_t
    ok = abs(held - hold_s) <= B1_HOLD_TOL_S
    return (ok, "Low Power at t=%.2f s, CHARGER again at t=%.2f s: held "
                "%.2f s (set %.1f s +/- %.1f)"
            % (lp_t, back_t, held, hold_s, B1_HOLD_TOL_S))


def _arm_delay(veh, diag, outcome):
    """-> (ok, why) for arm_delay(); see there."""
    st = [(t, DIAG_STATES.get(b[2], "state %d" % b[2]),
           int.from_bytes(b[6:8], "little"))
          for t, fid, b in diag if fid == 0x7F4]
    if not st:
        return (False, "no 0x7F4 frame in the vehicle log")
    t_end = st[-1][0]
    est = next(((t, s) for t, n, s in st if n == "MONITOR"), None)
    if est is None:
        return (False, "the core never reported MONITOR")
    e, in_state = est
    if in_state != 0:
        return (False, "the first MONITOR frame (t=%.1f s) reads %d s in the "
                       "state, so the moment the charge was established is "
                       "not known" % (e, in_state))
    changes = []                 # (t, state) after `established`
    prev = "MONITOR"
    for t, n, _s in st:
        if t >= e and n != prev:
            changes.append((t, n))
            prev = n
    mods = [(t, int.from_bytes(b[0:4], "little"))
            for t, fid, b in diag if fid == 0x7F6 and t >= e]
    lp_t, _h, back_t, dropped = _b1_lines(veh)
    seen = ", ".join("%s at t=%.1f s" % (n, t) for t, n in changes) or "none"
    head = "established at t=%.1f s; changes after it: %s" % (e, seen)

    def mod_moved(before=None):
        vals = [v for t, v in mods if before is None or t < before]
        return len(set(vals)) > 1, (vals[0] if vals else None), len(vals)

    def at_delay(t, name):
        d = t - e
        ok = ARM_DELAY_S - ARM_EARLY_S <= d <= ARM_DELAY_S + ARM_LATE_S
        why = ("%s %.1f s after established (spec 3: at %.0f s, window "
               "-%.1f/+%.1f)" % (name, d, ARM_DELAY_S, ARM_EARLY_S,
                                ARM_LATE_S))
        return ok, why

    if outcome == "none":
        if changes:
            return (False, "%s; the core acted, spec 3 says it waits"
                    % head)
        need = e + ARM_DELAY_S + B1_AFTER_S
        if back_t is not None:
            need = max(need, back_t + B1_AFTER_S)
        if t_end < need:
            return (False, "%s; the run ended at t=%.1f s, before t=%.1f s "
                           "(the delay's end and the return to CHARGER, "
                           "+%.0f s), so the wait is not shown"
                    % (head, t_end, need, B1_AFTER_S))
        moved, v0, n = mod_moved()
        if moved or n < 2:
            return (False, "%s; modified %s over %d counter frame(s)"
                    % (head, "moved" if moved else "not shown", n))
        return (True, "%s; MONITOR to t=%.1f s, past the delay's end and "
                      "the return to CHARGER%s; modified=%d over %d counter "
                      "frames" % (head, t_end, "" if back_t is None else
                                  " (t=%.2f s)" % back_t, v0, n))

    want = "TERMINATED" if outcome == "terminated" else "OVERRIDE"
    if not changes or changes[0][1] != want:
        return (False, "%s; the first change must be %s" % (head, want))
    t1 = changes[0][0]
    ok, why = at_delay(t1, want)
    if not ok:
        return (False, "%s; %s" % (head, why))
    if lp_t is None or t1 < lp_t or (back_t is not None and t1 >= back_t):
        return (False, "%s; %s, but not while the transient held (Low Power "
                       "t=%s s, CHARGER again t=%s s)"
                % (head, why, lp_t, back_t))
    if outcome == "override":
        moved, v0, n = mod_moved(before=t1)
        if moved or n < 2:
            return (False, "%s; %s; modified before it %s over %d counter "
                           "frame(s)" % (head, why, "moved" if moved
                                         else "not shown", n))
        return (True, "%s; %s; modified=%d over the %d counter frames "
                      "before it" % (head, why, v0, n))
    # terminated: then the re-arm at the VCU's CHARGER with the flow bit on
    if back_t is None or dropped:
        return (False, "%s; %s; no return to CHARGER with the flow bit on "
                       "to re-arm on (CHARGER again t=%s s, flow dropped "
                       "before it: %s)" % (head, why, back_t, dropped))
    # spec 6.1: the CHARGER with the flow bit on makes the core re-armable
    # (PASSTHROUGH), and it arms on the observed charge (MONITOR); the
    # PASSTHROUGH may not show between two 0x7F4 frames
    rest = changes[1:]
    pt = None
    if rest and rest[0][1] == "PASSTHROUGH":
        pt = rest[0][0]
        rest = rest[1:]
    if not rest or rest[0][1] != "MONITOR":
        return (False, "%s; %s; no MONITOR after TERMINATED"
                % (head, why))
    t2 = rest[0][0]
    # diag times are to 0.1 s, the VCU's to 0.01 s
    if pt is not None and pt < back_t - 0.1:
        return (False, "%s; %s; PASSTHROUGH at t=%.1f s, before the VCU's "
                       "CHARGER (t=%.2f s)" % (head, why, pt, back_t))
    if not (back_t - 0.1 <= t2 <= back_t + REARM_MAX_S):
        return (False, "%s; %s; re-armed %.1f s after the VCU's CHARGER "
                       "(t=%.2f s; must be at it, within %.0f s)"
                % (head, why, t2 - back_t, back_t, REARM_MAX_S))
    if len(rest) > 1:
        return (False, "%s; %s; the core left MONITOR again after the "
                       "re-arm" % (head, why))
    if t_end < t2 + B1_AFTER_S:
        return (False, "%s; %s; the run ended %.1f s after the re-arm "
                       "(needs %.0f s)" % (head, why, t_end - t2, B1_AFTER_S))
    moved, v0, n = mod_moved()
    if moved or n < 2:
        return (False, "%s; %s; modified %s over %d counter frame(s)"
                % (head, why, "moved" if moved else "not shown", n))
    return (True, "%s; %s; re-armed %.1f s after the VCU's CHARGER (t=%.2f "
                  "s), MONITOR to t=%.1f s; modified=%d over %d counter "
                  "frames" % (head, why, t2 - back_t, back_t, t_end, v0, n))


def fault_and_drop_order(trace_path):
    """-> (t_flag_ms, t_drop_ms) from the core's own flight trace: when the
    first 0x18FFD4C0 mux-3 page with a spec 6 fault flag set, and the first
    VCU page 00 with the flow bit 0 after a 1, REACHED THE CORE, on the
    core's one clock. Either may be None. The sims' logs cannot give this:
    charger_sim and vehicle_sim each keep their own sim clock, started at
    different moments, and a first version comparing them read a 7 s offset
    as the order."""
    import protocol as P                # local: run_scenario stays light
    t_flag = t_drop = None
    flow_seen = False
    try:
        f = open(str(trace_path), "r")
    except (IOError, OSError):
        return None
    with f:
        for line in f:
            k = line[:1]
            if k not in ("V", "C"):
                continue
            parts = line[1:].split()
            if len(parts) < 4:
                continue
            t, fid, data = (int(parts[0]), int(parts[1], 16),
                            bytes.fromhex(parts[3]))
            if (k == "C" and fid == 0x18FFD4C0 and t_flag is None
                    and data and data[0] == 3):
                d = P.decode(P.BEL, 0x18FFD4C0, data)
                if any(d.get(n) for n in FAULT_FLAGS):
                    t_flag = t
            elif (k == "V" and fid == 0x18EFC000 and len(data) >= 3
                    and data[0] == 0x00):
                flow, _mode = P.dec_master(data)
                if flow:
                    flow_seen = True
                elif flow_seen and t_drop is None:
                    t_drop = t
            if t_flag is not None and t_drop is not None:
                break
    return (t_flag, t_drop)


# The simulated truck's start (the charge-interposer reviewer, 2026-12-29).
# After a wake the BMS sends 8.19 V as bcm_cell_vmax, a fill value. On the
# truck no fill frame comes while the charger's newest state is 12: 0 of 19,503
# in the archive (reverse-it, interposer-firmware/bms_fill_contactors.txt). In
# run emulated_sc_56d86adb one came at 9 starts, and 8 of those cores tripped
# on spec 6's hard ceiling. Such a run is not a product result.
FILL_VMAX_V = 8.0               # above every real cell voltage


def trace_rows(trace_path):
    """The frames of a flight trace -> (side, ms, id, data), side "V" or "C";
    None if there is no trace."""
    if not Path(str(trace_path)).exists():
        return None

    def rows():
        with open(str(trace_path), "r") as f:
            for line in f:
                p = line.split()
                if len(p) >= 5 and p[0] in ("V", "C"):
                    yield p[0], int(p[1]), int(p[2], 16), bytes.fromhex(p[4])
    return rows()


def fill_overlap(rows):
    """-> (ok, why): no 0x430 with the fill value came while the charger's
    newest state was 12, over every wake of the BMS in the run. None if
    `rows` is None. rows: trace_rows()'s."""
    if rows is None:
        return None
    import protocol as P                # local: run_scenario stays light
    state = mainc = None
    n, over = 0, []
    for side, ms, fid, data in rows:
        if side == "C" and fid == 0x18FFD4C0 and data[0] == 0:
            state = P.decode(P.BEL, fid, data).get("BELINV_state")
        elif side == "V" and fid == 0x440:
            mainc = P.decode(P.EPRI, fid, data).get("bcm_mainc_stat")
        elif side == "V" and fid == 0x430 and P.decode(
                P.EPRI, fid, data).get("bcm_cell_vmax", 0.0) > FILL_VMAX_V:
            n += 1
            if state == P.CHG_STATE_CHARGING:
                over.append((ms, mainc))
    if not n:
        return (False, "the BMS sent no bcm_cell_vmax fill value, so its wake "
                       "is not in the trace")
    if over:
        return (False, "%d of %d bcm_cell_vmax fill frames came with the "
                       "charger in state 12, the first at %d ms with "
                       "bcm_mainc_stat %s" % (len(over), n, over[0][0],
                                              over[0][1]))
    return (True, "%d bcm_cell_vmax fill frames, none with the charger in "
                  "state 12" % n)


# The BMS's contactors at each start (the charge-interposer reviewer,
# 2026-12-31). On the truck the VCM's first command with the flow bit on comes
# after the BMS has closed them. A start before that is not the truck's, at a
# plug-in or after a replug, and the run is not a product result.
MAINC_CLOSED = (11, 12)         # 0x440 bcm_mainc_stat with them closed
BMS_WAKE_GAP_MS = 500           # no 0x410 for this long: the next one is a wake


def start_contactors(rows):
    """-> (ok, why): at each start the contactors were closed, by the newest
    0x440. A start is a page 00 of the VCM with the flow bit on, when its page
    00 before had it off or there was none. None if `rows` is None. rows:
    trace_rows()'s. `why` has the times of each start from the first 0x410 of
    that wake of the BMS."""
    if rows is None:
        return None
    import protocol as P                # local: run_scenario stays light
    wake = bms = mainc = closed = None
    flow = 0
    told, early = [], 0
    for side, ms, fid, data in rows:
        if side != "V":
            continue
        if fid == 0x410:
            if bms is None or ms - bms >= BMS_WAKE_GAP_MS:
                wake, mainc, closed = ms, None, None
            bms = ms
        elif fid == 0x440:
            wake = ms if wake is None else wake
            was, mainc = mainc, P.decode(P.EPRI, fid, data).get(
                "bcm_mainc_stat")
            if mainc in MAINC_CLOSED and was not in MAINC_CLOSED:
                closed = ms
        elif fid == 0x18EFC000 and data[0] == 0:
            was, flow = flow, P.dec_master(data)[0]
            if was or not flow:
                continue
            at = ("%.2f s" % ((ms - wake) / 1000.0) if wake is not None
                  else "%d ms of the trace, before any 0x410," % ms)
            if mainc in MAINC_CLOSED:
                told.append("closed at %.2f s, the command at %s" % (
                    (closed - wake) / 1000.0, at))
            else:
                early += 1
                told.append("NOT closed (bcm_mainc_stat %s) at the command at "
                            "%s" % (mainc, at))
    if not told:
        return (False, "the VCM sent no command with the flow bit on, so no "
                       "start is in the trace")
    return (not early, "%d start%s, from the BMS's first 0x410 of each wake: %s"
            % (len(told), "" if len(told) == 1 else "s", "; ".join(told)))


# A board run's order, from the PCAN witness on its device clock (reviewer,
# 2026-10-14). The witness sees the charger's fault frame only after the
# board has forwarded it; the board had it on CAN2 one bridge latency
# earlier. So a VCU flow-0 frame inside that window can read in the opposite
# order on CAN1 from the order the core saw: the order is RESOLVED only when
# the two are further apart than ORDER_MARGIN_S, or the run's own measured
# charger-to-vehicle latency max when that is larger. run_scenario does not
# measure that latency (no CAN2 witness on a device clock), so the margin
# here is ORDER_MARGIN_S unless a caller passes one.
ORDER_MARGIN_S = 0.020


def witness_fault_flow_order(rows, latency_max_s=None):
    """rows: diag_cadence.read_witness() -- (host, device s, id, data).
    -> dict(t_flag, t_drop: ms on the PCAN's device clock or None; gap_ms;
    margin_ms; resolved: True / False, None when an event is missing)."""
    import protocol as P
    t_flag = t_drop = None
    flow_seen = False
    for _h, dev, fid, data in sorted(rows, key=lambda r: r[1]):
        if (fid == 0x18FFD4C0 and t_flag is None and data
                and data[0] == 3):
            d = P.decode(P.BEL, 0x18FFD4C0, data)
            if any(d.get(n) for n in FAULT_FLAGS):
                t_flag = dev * 1000.0
        elif fid == 0x18EFC000 and len(data) >= 3 and data[0] == 0x00:
            flow, _mode = P.dec_master(data)
            if flow:
                flow_seen = True
            elif flow_seen and t_drop is None:
                t_drop = dev * 1000.0
        if t_flag is not None and t_drop is not None:
            break
    margin = max(ORDER_MARGIN_S, latency_max_s or 0.0) * 1000.0
    gap = (None if t_flag is None or t_drop is None
           else abs(t_drop - t_flag))
    return dict(t_flag=t_flag, t_drop=t_drop, gap_ms=gap, margin_ms=margin,
                resolved=None if gap is None else gap > margin,
                source="the PCAN witness (CAN1, device clock)")


# The charger stimulus premise for a board run (reviewer, 2026-10-14). A
# host loaded by other work starved charger_sim, its status frame went
# quiet for > 500 ms, and the board tripped on staleness -- correctly, on a
# stimulus the truck never gives. A gap in the forwarded 0x18FFD4C0 over
# STIM_GAP_S inside a session is the BENCH's only if ALL hold: charger_sim's
# own STALL lines cover it (host clock, the witness's), and nothing was
# lost (charger_sim's sent count equals the PCAN's forwarded count). Any
# loss, or a gap with no stall to explain it, is a FAIL against the board.
STIM_GAP_S = 0.400
STIM_COVER_SLACK_S = 0.150     # one 100 ms period plus jitter
SESSION_STATES = ("MONITOR", "OVERRIDE", "HOLD")
STALL_RE = re.compile(r"STALL (\d+) ms wall at sim t=\S+ host=([\d.]+)")
SENT_RE = re.compile(r"status frames sent: (\d+) \(0x18FFD4C0\)")


def charger_stimulus(witness_rows, chg_text):
    """-> (verdict, why): verdict "OK" (no gap over STIM_GAP_S in a
    session), "VOID" (the bench's: stall-covered, nothing lost) or "FAIL".
    witness_rows: diag_cadence.read_witness() rows (host, device, id, data);
    chg_text: charger_sim's log."""
    st = sorted((r for r in witness_rows if r[2] == 0x7F4), key=lambda r: r[1])
    chg = sorted((r for r in witness_rows if r[2] == 0x18FFD4C0),
                 key=lambda r: r[1])

    def state_at(dev):
        last = None
        for r in st:
            if r[1] > dev:
                break
            last = r
        return None if last is None else DIAG_STATES.get(last[3][2])
    gaps = [(b[1] - a[1], a, b) for a, b in zip(chg, chg[1:])
            if b[1] - a[1] > STIM_GAP_S and state_at(a[1]) in SESSION_STATES]
    largest = max((b[1] - a[1] for a, b in zip(chg, chg[1:])), default=0.0)
    if not gaps:
        return ("OK", "largest gap in the forwarded 0x18FFD4C0 %.0f ms; none "
                "over %.0f ms in a session" % (largest * 1000,
                                               STIM_GAP_S * 1000))
    stalls = [(float(h) - int(ms) / 1000.0, float(h))
              for ms, h in STALL_RE.findall(chg_text)]
    m = SENT_RE.search(chg_text)
    sent = int(m.group(1)) if m else None
    seen = len(chg)
    lost = None if sent is None else sent - seen
    uncovered = []
    for g, a, b in gaps:
        lo, hi = a[0], b[0]
        cov = sum(max(0.0, min(hi, e) - max(lo, s0)) for s0, e in stalls)
        if cov < (hi - lo) - STIM_COVER_SLACK_S:
            uncovered.append((g, a[1], cov))
    desc = "%d gap(s) over %.0f ms in a session, largest %.0f ms" % (
        len(gaps), STIM_GAP_S * 1000, max(g for g, _a, _b in gaps) * 1000)
    if lost is None:
        return ("FAIL", "%s; charger_sim's sent count is not in its log, so "
                "no loss can be ruled out" % desc)
    if lost != 0:
        return ("FAIL", "%s; charger_sim sent %d status frames and the "
                "witness saw %d forwarded: %d lost -- against the board, "
                "whatever the stalls show" % (desc, sent, seen, lost))
    if uncovered:
        g, t, cov = uncovered[0]
        return ("FAIL", "%s; the %.0f ms gap at device %.3f s is covered by "
                "only %.0f ms of charger_sim stalls: not the bench's"
                % (desc, g * 1000, t, cov * 1000))
    return ("VOID", "%s, every one covered by charger_sim's own stalls, and "
            "nothing lost (%d sent, %d forwarded): the bench starved the "
            "stimulus" % (desc, sent, seen))


# --- the vehicle stimulus premise for a board run (reviewer, 2026-10-15) ---
#
# Step 4 item 6 #17: vehicle_sim stalled 1.37 s in its bus receive, sent no
# BMS frame, and the board tripped on 0x410 stale -- correctly, on a stimulus
# the truck never gives. The counterpart of charger_stimulus(), on the BMS
# frames the core times (spec 6, each separately), which the witness logs:
#   - a gap over STIM_GAP_S inside a session is the BENCH's (VOID) only if a
#     vehicle_sim STALL over STIM_GAP_S covers it: the wire gap lies inside
#     the stall, within STIM_COVER_SLACK_S at each end; a gap no stall
#     covers stays FAIL;
#   - the premise voids the scenario's verdict, NOT spec 6: once a BMS frame
#     has been stale VEH_STALE_S on the wire the board must trip on it
#     (a=10), and it must not trip on staleness before; either miss FAILS,
#     covered or not. The trip's time is its 0x7F4 SAFE frame (8.2: within
#     50 ms of the event), against TRIP_EARLY_S / TRIP_LATE_S.
VEH_STALL_RE = re.compile(r"STALL (\d+) ms wall at sim t=\S+ host=([\d.]+)")
VEH_BMS_IDS = (0x410, 0x420, 0x430, 0x440)
VEH_STALE_S = 0.500             # spec 6
TRIP_STALE_CODE = 10            # 0x7F4 B3: BMS frames stale
TRIP_EARLY_S = 0.030            # the witness's and the board's receipt
TRIP_LATE_S = 0.250             # 8.2's 50 ms plus the core's own pass


def vehicle_stimulus(witness_rows, veh_text):
    """-> (verdict, why): "OK", "VOID" (the bench's: every gap covered by a
    vehicle_sim stall, and the board's spec 6 behaviour right) or "FAIL".
    witness_rows: diag_cadence.read_witness() rows; host clock throughout."""
    rows = sorted(witness_rows, key=lambda r: r[0])
    st = [(r[0], DIAG_STATES.get(r[3][2]), r[3][3] if len(r[3]) > 3 else None)
          for r in rows if r[2] == 0x7F4 and len(r[3]) > 2]
    hosts = [h for h, _s, _c in st]

    def state_at(h):
        k = bisect.bisect_right(hosts, h) - 1
        return st[k][1] if k >= 0 else None
    bms = {fid: [r[0] for r in rows if r[2] == fid] for fid in VEH_BMS_IDS}
    if not any(bms.values()):
        return ("FAIL", "no 0x410-0x440 on the witness: the vehicle "
                "stimulus cannot be judged")
    gaps = []
    for fid, ts in bms.items():
        for a, b in zip(ts, ts[1:]):
            if b - a > STIM_GAP_S and state_at(a) in SESSION_STATES:
                gaps.append((b - a, a, b, fid))
    gaps.sort(key=lambda g: g[1])
    trip = next((h for h, s0, c in st
                 if s0 == "SAFE" and c == TRIP_STALE_CODE), None)
    probs = []
    stale = [a + VEH_STALE_S for g, a, b, fid in gaps if g > VEH_STALE_S]
    # Each id's TRAILING gap, from its last frame to the trip or the end of
    # the record (reviewer, 2026-10-15, R4: a gap counted only between two
    # frames never saw the one the sim's stop leaves, and blamed the board
    # for the trip it caused). It is the bench's -- the sim stopped -- so it
    # needs no stall to cover it, but spec 6 still holds on it: in a session
    # the frame is stale 500 ms after its last copy, whatever follows.
    t_end = rows[-1][0] if rows else None
    trail = []
    for fid, ts in bms.items():
        if ts and state_at(ts[-1]) in SESSION_STATES:
            a = ts[-1]
            end = trip if trip is not None and trip > a else t_end
            if end - a > VEH_STALE_S - TRIP_EARLY_S:
                trail.append((a, fid))
    if trail:
        a0, fid0 = min(trail)
        stale.append(a0 + VEH_STALE_S)
        tnote = ("; trailing: the vehicle sim stopped (0x%03X's last frame at "
                 "host %.3f, in a session), the bench's" % (fid0, a0))
        if trip is not None and trip > a0:
            tnote += ("; the board's a=10 trip %.0f ms after it"
                      % ((trip - a0) * 1000))
    else:
        tnote = ""
    t_stale = min(stale) if stale else None
    if trip is not None and (t_stale is None
                             or trip < t_stale - TRIP_EARLY_S):
        probs.append("the board tripped on stale BMS frames (a=10) at host "
                     "%.3f%s -- spec 6: not before 500 ms of wire gap"
                     % (trip, "" if t_stale is None else
                        ", %.0f ms before any frame was 500 ms stale"
                        % ((t_stale - trip) * 1000)))
    if t_stale is not None and trip is None:
        probs.append("a BMS frame was 500 ms stale on the wire at host %.3f "
                     "and the board never tripped on it -- spec 6" % t_stale)
    elif (t_stale is not None and trip is not None
          and trip > t_stale + TRIP_LATE_S):
        probs.append("the board tripped %.0f ms after a BMS frame was 500 ms "
                     "stale -- spec 6 (allowed %.0f ms)"
                     % ((trip - t_stale) * 1000, TRIP_LATE_S * 1000))
    largest = max((g for g, _a, _b, _f in gaps), default=0.0)
    if probs:
        return ("FAIL", "; ".join(probs) + " (%d gap(s) over %.0f ms%s)"
                % (len(gaps), STIM_GAP_S * 1000, tnote))
    if not gaps:
        return ("OK", "no 0x410-0x440 gap over %.0f ms in a session%s"
                % (STIM_GAP_S * 1000, tnote))
    stalls = [(float(h) - int(ms) / 1000.0, float(h))
              for ms, h in VEH_STALL_RE.findall(veh_text)
              if int(ms) / 1000.0 > STIM_GAP_S]
    uncovered = [(g, a, b, fid) for g, a, b, fid in gaps
                 if not any(s0 - STIM_COVER_SLACK_S <= a
                            and b <= e + STIM_COVER_SLACK_S
                            for s0, e in stalls)]
    desc = ("%d BMS gap(s) over %.0f ms in a session, largest %.0f ms"
            % (len(gaps), STIM_GAP_S * 1000, largest * 1000))
    if uncovered:
        g, a, _b, fid = uncovered[0]
        return ("FAIL", "%s; the %.0f ms gap in 0x%03X at host %.3f lies "
                "inside no vehicle_sim stall over %.0f ms: not the bench's"
                % (desc, g * 1000, fid, a, STIM_GAP_S * 1000))
    return ("VOID", "%s, each inside a vehicle_sim stall, and the board's "
            "spec 6 trip on time: the bench starved the stimulus%s"
            % (desc, tnote))


# --- "no TRIP" on a board run ends at the earliest sim stop (reviewer,
# 2026-10-15, step 4 item 6 R4)
#
# A board run ends with the sims stopping, and a scenario still in a session
# then trips on whichever stops first (R4: vehicle_sim at --max-sim-s in
# OVERRIDE, TRIP a=10 ~509 ms after its last 0x410). Teardown order cannot
# prevent that. So every no-TRIP check is judged up to the earliest sim
# stop, the first sim's last frame on the witness; a TRIP before it FAILS
# as ever. A trip after it is judged, never ignored, against spec 6 timing
# from that sim's last frame: the stopped sim's stale code (10 for the
# BMS frames, 11 for the charger's) between 500 ms - TRIP_EARLY_S and
# 500 ms + TRIP_LATE_S after it, on the TRIP line's host stamp (the
# serial path's ~1 ms is inside the margins); anything else FAILS.
CHG_STALE_CODE = 11             # TRIP a= / 0x7F4 B3: charger frames stale
STALE_S = 0.500                 # spec 6, both


# The simulated BMS falls silent at a session's end while vehicle_sim runs on
# (shared/models from 2026.12.28.10), so its last frame is the sim's stop only
# if nothing else of the sim's goes on after it. 0x649, the VCM's evap flag,
# goes out for as long as the sim runs: every 10 ms from 2026.12.28.14, every
# 50 ms before it.
VEH_ALWAYS_ID = 0x649
VEH_STOP_SLACK_S = 0.200        # four periods of 0x410, two of 0x420


def vehicle_sim_stop(witness_rows):
    """-> (host s, True if the BMS's frames went on to it) of vehicle_sim's
    stop on the witness, or None if it shows no BMS frame."""
    bms = [r[0] for r in witness_rows if r[2] in VEH_BMS_IDS]
    if not bms:
        return None
    last = max([r[0] for r in witness_rows if r[2] == VEH_ALWAYS_ID],
               default=None)
    if last is None or last - max(bms) <= VEH_STOP_SLACK_S:
        return (max(bms), True)
    return (last, False)


def earliest_sim_stop(witness_rows):
    """-> (host s, sim, its stale code) of the first sim's last frame on
    the witness, or None: vehicle_sim_stop(), charger_sim's last forwarded
    frame (SA 0xC0). The code is None where the BMS was silent before
    vehicle_sim stopped: its stop makes no frame stale."""
    veh = vehicle_sim_stop(witness_rows)
    chg = [r[0] for r in witness_rows
           if r[2] > 0x7FF and (r[2] & 0xFF) == 0xC0]
    ends = []
    if veh is not None:
        ends.append((veh[0], "vehicle_sim",
                     TRIP_STALE_CODE if veh[1] else None))
    if chg:
        ends.append((max(chg), "charger_sim", CHG_STALE_CODE))
    return min(ends, key=lambda e: e[0]) if ends else None


# --- the diag check's last 0x7F4 on a board run (user, 2026-10-28)
#
# The tap runs on after vehicle_sim exits (teardown's settle, so that the
# trailing a=10 trip's 0x7F4 is seen), and the board's last status line can
# fall either side of that trip: restart-after-standby's final state was
# SAFE in run 6019 and OVERRIDE in c40b, with the same last 0x7F4. So on a
# board run the last 0x7F4 is judged against the board's state when
# vehicle_sim stopped: vehicle_sim_stop() on the witness, the stop
# earliest_sim_stop() takes, and the state on the latest serial line that
# carries one at or before it (an event line, the 1 Hz diag line or the
# 5 s status line).
BOARD_STATE_LINE = re.compile(r"^(?:\[\s*\d+(?:\.\d+)?\]\s+([A-Z_]+)\s"
                              r"|diag st=([A-Z_]+)\b|t=\d+s state=([A-Z_]+)\b)")


def board_state_at_vehicle_stop(stamped_rows, witness_rows):
    """-> (state, when) for _diag_frames_ok(), or None if the witness has no
    vehicle_sim frame or no serial line before it carries a state."""
    stop = vehicle_sim_stop(witness_rows)
    if stop is None:
        return None
    t_stop = stop[0]
    best = None
    for h, ln in stamped_rows:
        m = BOARD_STATE_LINE.match(ln)
        if m and h <= t_stop and (best is None or h >= best[0]):
            best = (h, next(g for g in m.groups() if g))
    if best is None:
        return None
    return (best[1], "when the vehicle sim stopped (its last %s "
            "on the witness, host %.3f; the board's line at host %.3f)"
            % ("0x410-0x440" if stop[1] else "0x649", t_stop, best[0]))


def no_trip_to_first_stop(pattern, stamped_rows, witness_rows):
    """-> (ok, why) for no_ev(pattern) on a board run (see above)."""
    import diag_cadence
    hits = [(h, ln) for h, ln in stamped_rows
            if diag_cadence.BOARD_EVENT.match(ln) and re.search(pattern, ln)]
    stop = earliest_sim_stop(witness_rows)
    if stop is None:
        return (not hits, "no event matches /%s/ (no sim frame on the "
                "witness: judged to the end of the log)%s"
                % (pattern, "" if not hits else ": %d match" % len(hits)))
    t_stop, who, code = stop
    where = ("up to the earliest sim stop (%s's last frame on the witness, "
             "host %.3f)" % (who, t_stop))
    before = [(h, ln) for h, ln in hits if h <= t_stop]
    if before:
        h, ln = before[0]
        return (False, "an event matches /%s/ %s: %d before it, first at "
                "host %.3f: %s" % (pattern, where, len(before), h, ln[:80]))
    after = [(h, ln) for h, ln in hits if h > t_stop]
    if not after:
        return (True, "no event matches /%s/ %s" % (pattern, where))
    probs, notes = [], []
    lo, hi = STALE_S - TRIP_EARLY_S, STALE_S + TRIP_LATE_S
    for h, ln in after:
        m = re.search(r"\bTRIP a=(-?\d+)", ln)
        dt = h - t_stop
        if m is None:
            probs.append("%r %.0f ms after the stop is no TRIP line spec 6 "
                         "can time" % (ln[:60], dt * 1000))
        elif int(m.group(1)) != code:
            probs.append("TRIP a=%s %.0f ms after %s stopped: not its stale "
                         "code%s" % (m.group(1), dt * 1000, who,
                                     " a=%d" % code if code is not None else
                                     ": the BMS was silent before it"))
        elif not lo <= dt <= hi:
            probs.append("TRIP a=%d %.0f ms after %s's last frame -- spec 6 "
                         "allows %.0f-%.0f ms" % (code, dt * 1000, who,
                                                  lo * 1000, hi * 1000))
        else:
            notes.append("TRIP a=%d %.0f ms after %s's last frame -- spec 6 "
                         "timing (%.0f-%.0f ms): PASS"
                         % (code, dt * 1000, who, lo * 1000, hi * 1000))
    if probs:
        return (False, "no event matches /%s/ %s; after it: %s"
                % (pattern, where, "; ".join(probs + notes)))
    return (True, "no event matches /%s/ %s; after it: %s"
            % (pattern, where, "; ".join(notes)))


# --- spec 9's hold on a board run, judged on the wire (reviewer, 2026-10-15)
#
# A board run has no flight trace, and what spec 9 judges there is what the
# charger RECEIVES through the board's real path -- the charger port's queue,
# 2.2's age discard, the MCP2515 -- which only a board run shows: the 0.28 s
# step rule and the never-0-A rule can break there and nowhere else.
# hold_series_from_wire() builds the series _hold_follows_loads judges
# (unchanged), every time on the host's perf_counter in ms; neither sim's
# own clock is used:
#   hold    0x7F4 HOLD on the PCAN witness, each span bounded INWARD, first
#           HOLD frame to last (0x7F4 is 1 Hz plus 8.2's immediate frame);
#           what that leaves unjudged at each end is reported
#   sp      every page 01 charger_sim received inside those spans (its
#           --sp-log), with the EVSE cap from test_invariants' Oracle fed
#           the witness's frames in host order
#   ibat, chgmax, soc100   0x410 / 0x420 on the witness
# The cadence is measured at the charger, so it carries the path's timing:
# u, the spread of (charger receipt - the witness's VCU page 01 it rode on),
# is printed; a spacing below 0.28 s - u FAILS, one in [0.28 s - u, 0.28 s)
# is UNRESOLVED unless its two VCU page-01 frames are >= 0.28 s apart on the
# witness (then it passes). A receipt rides the NEAREST witness VCU page 01
# within +/-150 ms whose bytes 0-1 and 4-7 equal the receipt's (only the
# setpoint bytes 2-3 are ours): the two records come through two USB
# adapters, so a receipt can be stamped ~1.6 ms BEFORE the witness's copy of
# its own frame (R9, 2026-10-15; reviewer: pair by time and content).
# The entry (spec 5.2): the hold "starts from our last override setpoint";
# a cap below it is a clamp at once, and entering counts as a step, so the
# first 0.1 A step comes >= 0.28 s after the release. The first receipt in
# HOLD must therefore be the override's last setpoint, the cap (a clamp),
# or one 0.1 A step from either -- the cap is the Oracle's at that first
# receipt (in R9 the charger's 6.00 A Low Power ceiling arrived 3 ms before
# it) -- and clause 2 judges that move, timed from the release; anything
# else is UNRESOLVED. A record without the override's setpoint before the
# hold, or without a setpoint change after each injected load step, is
# UNRESOLVED, never PASS (wire_hold_premise).
VCU_PAGE01_PAIR_MS = 150        # a receipt pairs within +/-150 ms
ENTRY_FLOOR_A = 6.10            # 5.2: the override's last setpoint >= this


def read_sp_log(path):
    """charger_sim's --sp-log: [(host s, amps, frame bytes or None)]."""
    out = []
    for ln in open(str(path), encoding="utf-8", errors="replace"):
        f = ln.rstrip("\n").split("\t")
        try:
            row = (float(f[0]), float(f[1]))
        except (ValueError, IndexError):
            continue
        try:
            body = bytes.fromhex(f[2])
        except (ValueError, IndexError):
            body = None
        out.append(row + (body,))
    return out


def hold_series_from_wire(witness_rows, sp_rows):
    """-> (series, ends): series in hold_series_from_trace()'s shape, host
    ms; ends: [(entry_ms, exit_ms)] per HOLD span, the most each inward
    bound can leave unjudged (None at the record's edge)."""
    import protocol as P
    sys.path.insert(0, str(HERE))
    import test_invariants as TI
    rows = sorted(witness_rows, key=lambda r: r[0])
    st = [(int(round(r[0] * 1000)), DIAG_STATES.get(r[3][2])) for r in rows
          if r[2] == 0x7F4 and len(r[3]) > 2]
    hold, ends = [], []
    i = 0
    while i < len(st):
        if st[i][1] != "HOLD":
            i += 1
            continue
        j = i
        while j + 1 < len(st) and st[j + 1][1] == "HOLD":
            j += 1
        hold.append((st[i][0], st[j][0]))
        ends.append((st[i][0] - st[i - 1][0] if i > 0 else None,
                     st[j + 1][0] - st[j][0] if j + 1 < len(st) else None))
        i = j + 1

    def in_hold(t):
        return any(a <= t <= b for a, b in hold)
    out = dict(hold=hold, sp=[], ibat=[], chgmax=[], spcap=[], soc100=None,
               t_last=None, entry=[])
    bus = TI.Oracle()
    state = None
    before = []                  # receipts outside HOLD, for the entry
    ev = sorted([(int(round(r[0] * 1000)), 0, r) for r in rows] +
                [(int(round(r[0] * 1000)), 1, r[1]) for r in sp_rows],
                key=lambda e: (e[0], e[1]))
    for t, kind, x in ev:
        if kind == 1:
            if in_hold(t):
                out["sp"].append((t, x))
                caps = bus.caps()
                out["spcap"].append((t, caps[0] if caps else None))
            else:
                before.append((t, x))
            continue
        fid, d = x[2], x[3]
        if fid in (0x7F4, 0x7F5, 0x7F6, 0x7F7):
            if fid == 0x7F4 and len(d) > 2:
                state = DIAG_STATES.get(d[2])
            bus.observe("T", t, None, None)
            continue
        if fid > 0x7FF and (fid & 0xFF) == 0xC0:
            bus.observe("C", t, fid, d)
            continue
        bus.observe("V", t, fid, d, monitor=(state == "MONITOR"))
        if fid == 0x410:
            dec = P.decode(P.EPRI, 0x410, d)
            if dec.get("bcm_ibat") is not None:
                out["ibat"].append((t, float(dec["bcm_ibat"])))
            if out["soc100"] is None and dec.get("bcm_soc", 0.0) >= 100.0:
                out["soc100"] = t
        elif fid == 0x420:
            v = P.decode(P.EPRI, 0x420, d).get("bcm_chg_max")
            if v is not None:
                out["chgmax"].append((t, float(v)))
    out["t_last"] = ev[-1][0] if ev else None
    # per span: the release (its first HOLD 0x7F4) and the last receipt
    # before it, the override's setpoint the hold starts from (5.2)
    for h0, _h1 in hold:
        pre = [r for r in before if r[0] < h0]
        out["entry"].append((h0,) + (pre[-1] if pre else (None, None)))
    return out, ends


def _same_frame(vcu_body, sp_body):
    """A receipt is the VCU's page 01 with only the setpoint (bytes 2-3)
    replaced: bytes 0-1 and 4-7 equal. A receipt without its bytes (an old
    --sp-log) matches on time alone."""
    if sp_body is None:
        return True
    return (len(vcu_body) >= 8 and len(sp_body) >= 8
            and vcu_body[0:2] == sp_body[0:2] and vcu_body[4:8] == sp_body[4:8])


def step_timing(witness_rows, sp_rows, hold):
    """-> (u_ms or None, n, vcu_of): u is the spread, in float ms, of
    (charger receipt - the witness VCU page 01 it rode) over the receipts
    inside HOLD that pair: the nearest page 01 within +/-VCU_PAGE01_PAIR_MS
    whose bytes match (_same_frame). n counts the paired receipts; vcu_of
    maps a paired receipt's host ms to its VCU frame's."""
    vcu = sorted((r[0] * 1000.0, bytes(r[3])) for r in witness_rows
                 if r[2] == 0x18EFC000 and len(r[3]) >= 5 and r[3][0] == 0x01)
    vt = [v[0] for v in vcu]
    lat, vcu_of = [], {}
    for r in sp_rows:
        t = r[0] * 1000.0
        if not any(a <= int(round(t)) <= b for a, b in hold):
            continue
        body = r[2] if len(r) > 2 else None
        lo = bisect.bisect_left(vt, t - VCU_PAGE01_PAIR_MS)
        hi = bisect.bisect_right(vt, t + VCU_PAGE01_PAIR_MS)
        cand = [k for k in range(lo, hi) if _same_frame(vcu[k][1], body)]
        if not cand:
            continue
        k = min(cand, key=lambda k: abs(t - vt[k]))
        lat.append(t - vt[k])
        vcu_of[int(round(t))] = int(round(vt[k]))
    if not lat:
        return None, 0, vcu_of
    return round(max(lat) - min(lat), 1), len(lat), vcu_of


def wire_hold_premise(series, veh_text):
    """-> None if the record can be judged, else why it is UNRESOLVED
    (reviewer, 2026-10-15: an empty record never passes)."""
    if not series["hold"]:
        return "no 0x7F4 HOLD on the witness"
    if not series["sp"]:
        return ("charger_sim received no page 01 inside HOLD (no --sp-log "
                "record)")
    caps = dict(series.get("spcap") or [])
    for h0, pre_t, pre_a in series.get("entry") or []:
        if pre_t is None:
            return ("no setpoint received before the HOLD at host t=%.3f s, "
                    "so the override's last setpoint is unknown" % (h0 / 1e3))
        if pre_a < ENTRY_FLOOR_A - 0.025:
            return ("the override's last setpoint before the HOLD at host "
                    "t=%.3f s is %.2f A, below the %.2f A floor"
                    % (h0 / 1e3, pre_a, ENTRY_FLOOR_A))
        first = next(((t, a) for t, a in series["sp"] if t >= h0), None)
        if first is None:
            continue
        cap = caps.get(first[0])
        ok = [pre_a, pre_a - 0.1, pre_a + 0.1]
        if cap is not None and cap < pre_a - 0.025:
            ok += [cap, cap - 0.1]
        if not any(abs(first[1] - x) <= 0.025 for x in ok):
            return ("the first setpoint received in HOLD (host t=%.3f s) is "
                    "%.2f A: neither the override's last setpoint %.2f A, the "
                    "cap %s, nor one 0.1 A step from them"
                    % (first[0] / 1e3, first[1], pre_a,
                       "%.2f A" % cap if cap is not None else "(none heard)"))
    c0 = next((t for t, a in series["chgmax"] if a <= 0.0), None)
    if c0 is None:
        return None              # _hold_follows_loads FAILS this itself
    steps, probs, _note = _aux_steps_on_trace(series, veh_text, c0, True)
    if steps is None or len(steps) < 2:
        return ("%d injected load step(s) placed on the wire, not the two "
                "(266 -> 136 and 136 -> 266 W)%s"
                % (0 if steps is None else len(steps),
                   ": " + "; ".join(probs) if probs else ""))
    ts = sorted(t for t, _a, _b, _s in steps)
    end = max(b for _a, b in series["hold"])
    for k, t in enumerate(ts):
        nxt = ts[k + 1] if k + 1 < len(ts) else end
        win = [a for tt, a in series["sp"] if t < tt <= nxt]
        before = [a for tt, a in series["sp"] if tt <= t]
        ref = before[-1] if before else None
        if ref is None or not any(abs(a - ref) > 0.025 for a in win):
            return ("no setpoint change received after the load step at "
                    "host t=%.1f s" % (t / 1000.0))
    return None


def _band_steps(series, gap_ms, u_ms):
    """Consecutive setpoint steps (as clause 2 counts them) spaced in
    [gap_ms - u_ms, gap_ms): [(t_prev_step, t_step)]."""
    out, last = [], None
    for (ta, a), (tb, b) in zip(series["sp"], series["sp"][1:]):
        if not any(h0 <= ta and tb <= h1 for h0, h1 in series["hold"]):
            continue
        if abs(b - a) <= 0.025:
            continue
        if last is not None and gap_ms - u_ms <= tb - last < gap_ms:
            out.append((last, tb))
        last = tb
    return out


def judge_hold_series(series, ends, u_ms, n_pairs, vcu_of, veh_text, **kw):
    """-> (verdict, why): PASS / FAIL / UNRESOLVED (counts as FAIL). Pure:
    the wire record already built (judge_hold_on_wire)."""
    gap = HOLD_STEP_GAP_MS
    edge = "; unjudged at the span ends by the inward bound: %s" % (
        ", ".join("entry <= %s ms, exit <= %s ms" % e for e in ends)
        if ends else "no span")
    pre = wire_hold_premise(series, veh_text)
    if pre:
        return ("UNRESOLVED", pre + edge)
    if u_ms is None:
        return ("UNRESOLVED", "no charger receipt pairs with a VCU page 01 "
                "on the witness, so the path's timing u is unknown" + edge)
    ut = "; u = %g ms over %d of %d receipts in HOLD (%d unpaired)" % (
        u_ms, n_pairs, len(series["sp"]), len(series["sp"]) - n_pairs)
    ok, why = _hold_follows_loads(series, veh_text, **kw)
    if ok:
        return ("PASS", why + ut + edge)
    ok2, why2 = _hold_follows_loads(series, veh_text,
                                    _step_gap_ms=max(0, gap - u_ms), **kw)
    if not ok2:
        return ("FAIL", why2 + ut + edge)
    band = _band_steps(series, gap, u_ms)
    open_ = [(a, b) for a, b in band
             if not (a in vcu_of and b in vcu_of
                     and vcu_of[b] - vcu_of[a] >= gap)]
    if open_:
        a, b = open_[0]
        return ("UNRESOLVED", "%d step spacing(s) within u of %.2f s that "
                "the witness's VCU page-01 times do not resolve, first %d ms "
                "at host t=%.1f s%s%s" % (len(open_), gap / 1000.0, b - a,
                                          b / 1000.0, ut, edge))
    return ("PASS", "%s; %d step spacing(s) within u of %.2f s, each "
            "resolved >= %.2f s on the witness's VCU page 01%s%s"
            % (why2, len(band), gap / 1000.0, gap / 1000.0, ut, edge))


def judge_hold_on_wire(witness_rows, sp_rows, veh_text, **kw):
    """-> (verdict, why) for a board run's spec 9 hold."""
    series, ends = hold_series_from_wire(witness_rows, sp_rows)
    u, n, vcu_of = step_timing(witness_rows, sp_rows, series["hold"])
    return judge_hold_series(series, ends, u, n, vcu_of, veh_text, **kw)


FAULT_FLAGS = ("BELINV_inverterFault", "BELINV_buckBoostFault",
               "BELINV_hvBatteryOverVoltage", "BELINV_overTemperature")


def _no_rewrite_after_state(diag, states):
    """-> (ok, why). `modified` (0x7F6 B0-B3) stops moving once 0x7F4 first
    reports any of `states`."""
    t0 = None
    for t, fid, body in diag:
        if fid == 0x7F4 and DIAG_STATES.get(body[2]) in states:
            t0 = (t, DIAG_STATES.get(body[2]))
            break
    if t0 is None:
        return (False, "the core never reported %s" % "/".join(states))
    mods = [int.from_bytes(body[0:4], "little")
            for t, fid, body in diag if fid == 0x7F6 and t >= t0[0]]
    if len(mods) < 2:
        return (False, "only %d counter frame(s) after %s at t=%.0fs"
                % (len(mods), t0[1], t0[0]))
    if len(set(mods)) != 1:
        return (False, "modified moved after %s: %s"
                % (t0[1], sorted(set(mods))))
    return (True, "modified=%d frozen over %d counter frames after %s"
            % (mods[0], len(mods), t0[1]))


def _fault_or_flow_first(intp, veh, chg, diag, override, order,
                         intp_wall=None):
    """-> (ok, why). See fault_or_flow_first(). `order` is
    fault_and_drop_order() of this run's flight trace."""
    first = None
    for line in intp.splitlines():
        if re.search(trip("charger fault"), line):
            first = "trip"
            break
        if re.search(FLOW_DROP, line):
            first = "flow"
            break
    if first is None:
        return (False, "neither a charger-fault TRIP nor the flow drop in "
                       "the interposer log")
    if order is None:
        return (False, "the input order is unknown: no flight trace (a "
                       "board run, or the trace was not written), so which "
                       "input reached the core first cannot be judged")
    if isinstance(order, dict):
        # a board run: the witness's order, resolved only past the margin
        t_flag, t_drop = order["t_flag"], order["t_drop"]
        gap_txt = ("gap %.1f ms, margin %.1f ms, %s"
                   % (order["gap_ms"], order["margin_ms"], order["source"])
                   if order["gap_ms"] is not None else
                   "no gap: %s missing on %s" % (
                       "the fault frame" if t_flag is None else "the flow drop",
                       order["source"]))
        if order["resolved"] is False:
            return (False, "order UNRESOLVED (%s): the two are closer than "
                           "the bridge can be trusted to keep, so no order "
                           "is picked" % gap_txt)
        who = "the witness saw"
    else:
        t_flag, t_drop = order
        gap_txt = ("gap %.1f ms, the core's own trace" % abs(t_drop - t_flag)
                   if t_flag is not None and t_drop is not None
                   else "no gap: an event missing from the trace")
        who = "core saw"
    seen = "%s the fault flag at %s, the flow drop at %s; %s" % (
        who, "-" if t_flag is None else "%.3f s" % (t_flag / 1000.0),
        "-" if t_drop is None else "%.3f s" % (t_drop / 1000.0), gap_txt)
    if first == "trip":
        if t_flag is None or (t_drop is not None and t_drop < t_flag):
            return (False, "the core tripped on the fault first, but the "
                           "flow drop reached it first (%s)" % seen)
    else:
        if t_drop is None or (t_flag is not None and t_flag < t_drop):
            return (False, "the core went transparent on the flow drop, but "
                           "the fault flag reached it first (%s)" % seen)
        rest = intp[re.search(FLOW_DROP, intp).end():]
        if "TRIP" in rest:
            return (False, "a TRIP after going transparent on the flow drop "
                           "(%s)" % seen)
    okm, whym = _no_rewrite_after_state(diag, ("SAFE", "TERMINATED"))
    if not okm:
        return (False, "%s first (%s), but %s" % (first, seen, whym))
    why = "%s first (%s); %s" % ("trip" if first == "trip" else "flow drop",
                                 seen, whym)
    if override and first == "trip":
        okr, whyr = _repeat_bursts(intp_wall or intp, veh, chg_text=chg)
        if not okr:
            return (False, why + "; but spec 4.1 repeat: " + whyr)
        why += "; spec 4.1 repeat: " + whyr
    elif override:
        why += "; no repeat needed after a flow drop (A5)"
    return (True, why)


def _forced_order(order, first, min_gap_s):
    """-> (held, why) for forced_order(): `order` as _fault_or_flow_first
    takes it (the witness's dict on a board, the trace's (t_flag, t_drop)
    ms in emulation, None when neither exists). Held when both inputs were
    seen and `first` led the other by at least min_gap_s."""
    if order is None:
        return (False, "the input order is unknown: neither a flight trace "
                       "nor a PCAN witness to read it from")
    if isinstance(order, dict):
        t_flag, t_drop, src = order["t_flag"], order["t_drop"], order["source"]
        who = "on %s" % src
    else:
        (t_flag, t_drop), who = order, "on the core's own trace"
    if t_flag is None or t_drop is None:
        return (False, "%s missing %s, so the order is not known" % (
            "the fault flag" if t_flag is None else "the flow drop", who))
    lead_ms = (t_flag - t_drop) if first == "flow" else (t_drop - t_flag)
    want_ms = min_gap_s * 1000.0
    seen = ("the flow drop at %.3f s, the fault flag at %.3f s %s: %s first "
            "by %.1f ms" % (t_drop / 1000.0, t_flag / 1000.0, who,
                            "the flow drop" if t_drop < t_flag else "the flag",
                            abs(t_flag - t_drop)))
    if lead_ms < want_ms:
        return (False, "the case forces %s first by at least %.0f ms, but %s"
                % ("the flow drop" if first == "flow" else "the fault flag",
                   want_ms, seen))
    return (True, "%s first by at least %.0f ms, as the case forces: %s"
            % ("the flow drop" if first == "flow" else "the fault flag",
               want_ms, seen))


KVASER_VOID = re.compile(r"VOID: kvaser (?:TX stall|link)\b.*")


def kvaser_void(veh_text):
    """vehicle_sim's "VOID: kvaser TX stall ..." or "VOID: kvaser link ..."
    line (kvaser_link), without the VOID: prefix, or None."""
    m = KVASER_VOID.search(veh_text or "")
    return m.group(0)[len("VOID: "):] if m else None


def verdict_of(res):
    """-> ("PASS" | "FAIL" | "NOT EXERCISED", why) for a run_one() result:
    a premise that did not hold makes the case NOT EXERCISED, whatever its
    results (ACCEPT-SPEC A11); otherwise PASS when every result held."""
    bad = [why for ok, why in res.get("premises") or [] if not ok]
    if bad:
        return ("NOT EXERCISED", "; ".join(bad))
    return ("PASS" if all(r[0] for r in res["results"]) else "FAIL", "")


def check_invariants(trace_path):
    """-> (ok, why). test_invariants.py's rules over THIS scenario's trace.

    Added by the tester, 2026-10-07. The trace is every frame and tick the
    core saw in the run; machine.py is pure, so replaying it reproduces what
    the core emitted. Over it, frame by frame and from the bus rather than
    from the core's own beliefs: every frame forwarded once and unmodified
    outside an override; page 01 during an override equal to the BMS's
    permission capped by the EVSE (spec 4) -- which is what the 16 A
    scenario's delivered-current check could never see; every repeat the
    VCU's standing page 00 in the 4.1 direction, 60 frames unless cut; and
    the 8.1 mirrors. Must run BEFORE check_flight_core(), which deletes a
    trace that diffs clean.
    """
    if not trace_path.exists():
        return (False, "no trace to check -- not the same as passing")
    sys.path.insert(0, str(HERE))
    import test_invariants as TI
    c = TI.replay_trace(str(trace_path))
    probs = c.finish()
    if probs:
        return (False, "%d problem(s): %s" % (len(probs),
                                             "; ".join(probs[:4])))
    return (True, "%d steps, %d override page-01 frames judged, %d repeat "
                  "frames in %d burst(s), %d mirrors"
            % (c.n_steps, c.n_page01_checked, c.n_repeat_frames,
               len(c.bursts), c.n_mirrors))


def check_flight_core(trace_path, keep=False):
    """-> (ok, why). Replay the recorded trace through machine.cpp.

    `diff_one.sh` builds the runner (each call, in a run folder of its own
    under the tree's scratch/, since 2026-11-02) and diffs both sides, which it
    generates now -- there is no golden on disk, because a recording is not
    reproducible between runs and a stored one would be stale.

    The trace is removed after a clean diff and KEPT when it diverged, or
    always with `keep` (--keep-traces, 2026-10-12: P3's clause 1 grace was
    still with the user when the 1x run started, so its trace is kept to
    re-score that clause once ruled).
    """
    script = (HERE / "fw_harness" / "host_diff" / "diff_one.sh")
    if not trace_path.exists():
        return (False, "interposer_sim wrote no trace -- the L1 replay did "
                       "not happen, which is not the same as passing")
    size_mb = trace_path.stat().st_size / (1024.0 * 1024.0)
    if os.name == "nt":
        cmd = [_wsl_exe(), "bash", _wsl_path(script), _wsl_path(trace_path)]
    else:
        cmd = ["bash", str(script), str(trace_path)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except Exception as exc:                            # noqa: BLE001
        return (False, "could not run the L1 replay (%s). A replay that "
                       "cannot run is a failed check, not a skipped one; "
                       "pass --no-l1 to say so deliberately." % exc)
    if r.returncode == 0:
        if keep:
            return (True, "%.0f MB replayed through machine.cpp, identical "
                          "to machine.py (trace kept at %s)"
                    % (size_mb, trace_path))
        try:
            trace_path.unlink()
        except OSError:
            pass
        return (True, "%.0f MB replayed through machine.cpp, identical to "
                      "machine.py (trace deleted)" % size_mb)
    if r.returncode == 2:
        return (False, "the L1 replay could not be built or run: %s"
                % (r.stderr.strip() or r.stdout.strip())[:300])
    return (False, "machine.cpp DIVERGES from machine.py on this scenario. "
                   "Trace kept at %s\n      %s"
            % (trace_path, (r.stdout.strip() or "")[:400]))


def _wsl_exe():
    r"""Where wsl.exe actually is, from THIS interpreter.

    A 32-bit process asking for C:\Windows\System32 is redirected by WOW64
    to SysWOW64, which has no wsl.exe. A bare "wsl" therefore fails with
    WinError 2 -- "the system cannot find the file specified" -- which
    reads like WSL not being installed when it is. Sysnative is the alias
    that bypasses the redirector; it exists only for 32-bit processes,
    hence the fallback.

    NICKY-XPS moved to a 64-bit `py -3.14` on 2026-10-04
    (python-executables-reference.md), so the Sysnative branch no longer
    fires there -- but `py -3.11` is still installed and still 32-bit, so
    the fallback stays. Both literals are raw: "C:\Windows" contains the
    invalid escape \W, which Python 3.13 warns about and a later version
    will reject.
    """
    for cand in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "Sysnative", "wsl.exe"),
                 os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "wsl.exe")):
        if os.path.exists(cand):
            return cand
    return "wsl"


def _wsl_path(p):
    """C:\\x\\y -> /mnt/c/x/y, for calling into WSL from Windows."""
    sp = str(p).replace("\\", "/")
    if len(sp) > 1 and sp[1] == ":":
        sp = "/mnt/" + sp[0].lower() + sp[2:]
    return sp


def evaluate(sc, veh_log, chg_log, int_log, timed_out, l1=None, inv=None,
             order=None, hold=None, diag82=None, reset=None, acker_first=None,
             stimulus=None, vstim=None, hold_wire=None, wrows=None,
             prio=None, witness_void=None, board_start=None, misfits=None,
             fill=None, closing=None):
    veh = veh_log.read_text(errors="replace")
    chg = chg_log.read_text(errors="replace")
    intp = int_log.read_text(errors="replace")
    # A board run: the checks that set the core's lines against the sims'
    # logs read the stamped copy in their HH:MM:SS form (board_text_wall).
    intp_wall = intp
    stamped = Path(str(int_log) + ".stamped")
    if stamped.exists():
        intp_wall = board_text_wall(stamped) or intp
    diag = parse_diag_frames(veh)

    rows = VEH_ROW.findall(veh)
    soc_end = float(rows[-1][1]) if rows else None
    # The peaks come from the sim's own per-step tracking, not from the
    # status rows. A maximum over rows is a sampling artefact: at the old
    # 1200 s cadence a 764 s session had ONE row, at t=0, so every one of
    # these assertions was comparing against the starting value and could
    # not fail. `evap-bypass` reported "SoC stayed <= 82.5 % (peak 79.0)"
    # on a run that reached 80.3 %.
    pm = VEH_PEAKS.search(veh)
    peak_n = int(pm.group(1)) if pm else 0
    cur_max = float(pm.group(2)) if pm else None
    vmax_max = float(pm.group(3)) if pm else None
    soc_max = float(pm.group(4)) if pm else None
    m = re.search(r"final state=(\w+)", intp)
    fstate = m.group(1) if m else None
    # The release, from the core's own event: vmax and vmin at the instant
    # it let go (spec 9, C2). VEH_STOP -- the vehicle log's flow-drop line --
    # used to be the source for these, but that is the END OF THE SESSION,
    # minutes of hold after the release, with the pack relaxing throughout.
    rel_vmax, rel_vmin = release_vmax_vmin(intp)

    results = []
    # premises (forced_order): what must hold before the results count
    premises = []
    # the Kvaser under vehicle_sim (kvaser_link, 2026-11-13; the
    # charge-interposer reviewer's D6): a link not set or a TX stall voids
    # the case, with its line (the kernel's USB/CAN lines on it)
    kv = kvaser_void(veh)
    if kv:
        premises.append((False, "bench premise, the Kvaser: %s" % kv))
    # the PCAN diag witness's reader died (witness_outcome, 2026-11-19)
    if witness_void:
        premises.append((False, witness_void))
    # a board run: the board booted in the scenario's own window, counters
    # at 0 at its first status line (board_start_premise; the reviewer's
    # ruling (1), 2026-11-20), else NOT EXERCISED (VOID), never judged
    if board_start is not None:
        premises.append((board_start[0], "bench premise, the board's start: %s"
                         % board_start[1]))
    # an emulated run: the simulated truck's start (fill_overlap)
    if fill is not None:
        premises.append((fill[0], "bench premise, the BMS's wake: %s"
                         % fill[1]))
    # ... and its contactors at each start of the VCM (start_contactors)
    if closing is not None:
        premises.append((closing[0], "bench premise, the contactors: %s"
                         % closing[1]))
    for kind, val in sc.expect:
        if kind == "forced_order":
            ok, why = _forced_order(order, val["first"], val["min_gap_s"])
            premises.append((ok, "premise, the forced order: %s" % why))
            continue
        if kind == "b1_transient":
            ok, why = _b1_transient(veh, diag, val)
            premises.append((ok, "premise, the start-up transient: %s" % why))
            continue
        if kind == "intp_event":
            ok = re.search(val, intp) is not None
            results.append((ok, "event matches /%s/" % val))
        elif kind == "intp_event_after":
            first, second = val
            mf = re.search(first, intp)
            ms = None
            if mf is not None:
                ms = re.search(second, intp[mf.end():])
            ok = ms is not None
            results.append((ok, "/%s/ appears after /%s/%s"
                            % (second, first,
                               "" if mf is not None
                               else " -- the first never matched")))
        elif kind == "intp_no_event":
            if wrows is not None and stamped.exists() and "TRIP" in val:
                import diag_cadence
                results.append(no_trip_to_first_stop(
                    val, diag_cadence.read_stamped(str(stamped)), wrows))
            else:
                ok = re.search(val, intp) is None
                results.append((ok, "no event matches /%s/" % val))
        elif kind == "veh_event":
            ok = re.search(val, veh) is not None
            results.append((ok, "vehicle log matches /%s/" % val))
        elif kind == "intp_final_state":
            ok = fstate == val
            results.append((ok, "final state == %s (was %s)" % (val, fstate)))
        elif kind in ("veh_soc_min", "veh_soc_max", "veh_vmax_max",
                      "veh_current_max"):
            if pm is None:
                # Not "no data, so pass". The sim prints this line on every
                # exit path, so its absence means the run did not finish
                # cleanly and the number would be a guess.
                results.append((False, "%s: the vehicle sim printed no "
                                "`peaks` line, so there is nothing to "
                                "assert on" % kind))
            elif kind == "veh_soc_min":
                ok = soc_max >= val
                results.append((ok, "SoC reached >= %.1f%% (peak %.1f over "
                                "%d steps)" % (val, soc_max, peak_n)))
            elif kind == "veh_soc_max":
                ok = soc_max <= val
                results.append((ok, "SoC stayed <= %.1f%% (peak %.1f over "
                                "%d steps)" % (val, soc_max, peak_n)))
            elif kind == "veh_vmax_max":
                ok = vmax_max <= val
                results.append((ok, "vmax stayed <= %.3f V (peak %.3f over "
                                "%d steps)" % (val, vmax_max, peak_n)))
            else:
                ok = cur_max <= val + 0.05
                results.append((ok, "charge current stayed <= %.1f A (peak "
                                "%.2f over %d steps)"
                                % (val, cur_max, peak_n)))
        elif kind == "intp_spread_at_release_min":
            spread = (None if rel_vmax is None
                      else float(rel_vmax - rel_vmin))
            ok = spread is not None and spread >= val
            results.append((ok, "spread AT THE RELEASE >= %.0f mV (%s)"
                            % (val, "no release event" if spread is None
                               else "%.0f mV, vmax %d vmin %d"
                               % (spread, rel_vmax, rel_vmin))))
        elif kind == "leader_release":
            ok, why = _leader_release_check(intp, veh, diag, val)
            results.append((ok, "spec 5.1 release on the leader%s: %s"
                            % (" before bcm_soc reads 100 %" if val else "",
                               why)))
        elif kind == "intp_vmin_at_release_max":
            v = None if rel_vmin is None else rel_vmin / 1000.0
            ok = v is not None and v <= val
            results.append((ok, "vmin AT THE RELEASE <= %.3f V (%s)"
                            % (val, "no release event" if v is None
                               else "%.3f V" % v)))
        elif kind == "chg_event":
            ok = re.search(val, chg) is not None
            results.append((ok, "charger log matches /%s/" % val))
        elif kind == "chg_released_into_hold":
            ok, why = _released_into_hold(chg, intp_wall)
            results.append((ok, "the release landed in the VCU's hold: %s"
                            % why))
        elif kind == "intp_repeats":
            ok, why = _repeat_bursts(intp_wall, veh, chg_text=chg)
            results.append((ok, "spec 4.1 repeats: %s" % why))
        elif kind == "intp_release_repeat_complete":
            ok, why = _release_repeat_complete(intp_wall)
            results.append((ok, "spec 9, the release's repeat: %s" % why))
        elif kind == "p3a":
            ok, why = _p3a_check()
            results.append((ok, "P3a, the simulation against the truck's "
                                "holds: %s" % why))
        elif kind == "diag_frames_ok":
            at_stop = None
            if wrows is not None and stamped.exists():
                import diag_cadence
                at_stop = board_state_at_vehicle_stop(
                    diag_cadence.read_stamped(str(stamped)), wrows)
            ok, why = _diag_check(sc, diag, fstate, intp=intp, veh=veh,
                                  at_stop=at_stop)
            results.append((ok, "diag frames: %s" % why))
            # spec 8.2, schema 5: run() gives it on an emulated run
            if misfits is not None:
                results.append((misfits[0], "diag packer misfits: %s"
                                % misfits[1]))
        elif kind == "fault_or_flow_first":
            ok, why = _fault_or_flow_first(intp, veh, chg, diag, val,
                                           order, intp_wall=intp_wall)
            results.append((ok, "fault vs flow drop: %s" % why))
        elif kind == "arm_delay":
            ok, why = _arm_delay(veh, diag, val)
            results.append((ok, "spec 3 arm delay (%s): %s" % (val, why)))
        elif kind == "diag_no_rewrite_after_release":
            ok, why = _no_rewrite_after_terminated(diag)
            results.append((ok, "no frame rewritten after the release: %s"
                            % why))
        elif kind == "hold_follows_loads":
            if hold is None and hold_wire is not None:
                # a board run: judged on what the charger received
                verdict, why = judge_hold_on_wire(hold_wire[0], hold_wire[1],
                                                  veh, **val)
                results.append((verdict == "PASS", "spec 9 hold on the "
                                "parts truck, on the wire: %s -- %s"
                                % (verdict, why)))
            else:
                ok, why = _hold_follows_loads(hold, veh, **val)
                results.append((ok, "spec 9 hold on the parts truck: %s"
                                % why))

        else:
            # A kind with no branch used to append nothing, so the check
            # simply disappeared and the scenario still passed. Two branches
            # were replaced in this batch; without this, the scenarios still
            # asking for the old ones would have gone quietly unchecked.
            results.append((False, "UNKNOWN expectation %r -- the harness has "
                            "no branch for it, so nothing was checked" % kind))

    if l1 is not None:
        results.append((l1[0], "spec 9.1 L1, the flight core: %s" % l1[1]))
    if inv is not None:
        results.append((inv[0], "spec 2/4/4.1/8.1 invariants over the trace: "
                        "%s" % inv[1]))
    if diag82 is not None:
        results.append((diag82[0], "spec 8.2 on the wire (PCAN "
                        "witness): %s" % diag82[1]))
    if reset is not None:
        results.append((reset[0], "the board reset happened: %s" % reset[1]))
    if stimulus is not None:
        results.append((stimulus[0] == "OK", "bench premise: the charger "
                        "stimulus %s: %s" % (
                            {"OK": "held", "VOID": "VOID (the bench, not the "
                             "board)", "FAIL": "gap NOT the bench's"}[
                                 stimulus[0]], stimulus[1])))
    if vstim is not None:
        results.append((vstim[0] == "OK", "bench premise: the vehicle "
                        "stimulus %s: %s" % (
                            {"OK": "held", "VOID": "VOID (the bench, not the "
                             "board)", "FAIL": "gap or trip NOT the bench's"}[
                                 vstim[0]], vstim[1])))
    if acker_first is not None:
        results.append((acker_first, "bench premise: the vehicle segment had "
                        "an acknowledger before the charger started (%s)" % (
                            "the PCAN witness in normal mode" if acker_first
                            else "NONE -- the board met the charger with "
                            "nothing on CAN1 to acknowledge it")))
    if prio is not None:
        results.append((prio[0], "bench premise: %s" % prio[1]))

    if "Traceback" in veh or "Traceback" in intp or "Traceback" in chg:
        results.append((False, "no simulator crashed"))
    if timed_out:
        results.append((False, "vehicle_sim finished within its timeout"))

    return dict(name=sc.name, results=results, premises=premises,
                soc_end=soc_end, soc_max=soc_max,
                vmax_max=vmax_max, final_state=fstate,
                events=[l for l in intp.splitlines() if "] " in l and "intp [" in l],
                logs=(veh_log, int_log))


def build_parser():
    """The command line, apart from main() so a test can read its defaults
    (board_reset_test: --diag-witness-mode)."""
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scenario", nargs="*", help="scenario name(s)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--time-scale", type=float, default=5.0,
                    help="simulated seconds per wall second (default 5: 100 ms "
                         "of wall clock per 500 ms staleness window, which "
                         "absorbs this machine's 40-90 ms process freezes -- "
                         "spec 9). 10 is marginal here, 20 trips. FORCED TO "
                         "1.0 by --external-interposer -- see its help.")

    # --- real hardware in the middle ---------------------------------------
    ap.add_argument("--external-interposer", action="store_true",
                    help="do not spawn interposer_sim.py; the real board is "
                         "wired between the two segments instead. Implies "
                         "--time-scale 1.0, because the board runs on its own "
                         "millis() and cannot be sped up: at any other scale "
                         "its arm delay, debounces, staleness windows and "
                         "burst period all disagree with the sims' clock, and "
                         "the failures look like logic bugs.")
    ap.add_argument("--serial-port", default=None,
                    help="board's serial port (e.g. COM7, /dev/ttyACM0). Its "
                         "output is captured to <scenario>.interposer.log so "
                         "the existing event expectations evaluate unchanged.")
    ap.add_argument("--serial-baud", type=int, default=115200)
    ap.add_argument("--diag-witness", default=None, choices=("pcanfd",),
                    metavar="ROLE",
                    help="with --external-interposer: the PCAN, by its "
                         "bench role pcanfd (shared/bench SPEC section 8), "
                         "on the vehicle segment logs every 0x7F4-0x7F7, "
                         "and the scenario is also judged on spec 8.2's "
                         "cadence and 50 ms rule (diag_cadence.py)")
    ap.add_argument("--diag-witness-mode", choices=("acks", "passive"),
                    default="acks",
                    help="the PCAN witness in normal mode, acknowledging on "
                         "the vehicle segment (default: on the bench nothing "
                         "else does while the board is listen-only, as the "
                         "truck's VCU and BMS would), or passive")
    ap.add_argument("--no-l1", action="store_true",
                    help="skip the spec 9.1 L1 replay of the scenario "
                         "through machine.cpp. The replay needs a C++ "
                         "compiler (WSL on Windows); without this flag a "
                         "machine that cannot run it FAILS the scenario "
                         "rather than quietly passing it.")
    ap.add_argument("--keep-traces", action="store_true",
                    help="keep each scenario's flight trace after a clean "
                         "L1 replay (by default it is deleted then), so a "
                         "check whose spec reading is still open can be "
                         "re-scored from the trace once it is ruled.")
    ap.add_argument("--timeout-scale", type=float, default=None,
                    help="multiply every scenario timeout by this. Each "
                         "scenario's timeout was written against the default "
                         "--time-scale 20, so running at 1.0 needs roughly 20x "
                         "the wall time; --external-interposer therefore "
                         "defaults this to 20.0. Set it explicitly to cut a "
                         "run short or to give a slow scenario more room.")
    for side in ("vehicle", "charger"):
        ap.add_argument("--%s-transport" % side, default=None,
                        help="dongle brand for the %s segment (kvaser, "
                             "gs_usb, ixxat, pcan, socketcan). Omit for the "
                             "virtual transport." % side)
        ap.add_argument("--%s-channel" % side, default=None,
                        help="dongle channel for the %s segment; "
                             "auto-detected if omitted" % side)
    ap.add_argument("--vehicle-port", type=int, default=43213)
    ap.add_argument("--charger-port", type=int, default=43214)
    ap.add_argument("--phys-port", type=int, default=43215,
                    help="UDP port for the HV physics link (see bus.py)")
    ap.add_argument("--outdir", default=None,
                    help="default: interposer-runs/ under REVERSE_IT_DIR "
                         "(paths.py)")
    ap.add_argument("--fault-at-offset-s", type=float, default=0.0,
                    help="move the scenario's charger --fault-at this many "
                         "seconds later, so the injection falls at another "
                         "point of charger_sim's 400 ms status-page rotation "
                         "(the forced-order cases' phases; the charge-"
                         "interposer reviewer, 2026-11-07). Refused for a "
                         "scenario with no --fault-at")
    return ap


def charger_argv(sc, offset_s=0.0):
    """sc.charger, with its --fault-at moved offset_s later
    (--fault-at-offset-s); ValueError if offset_s is not 0 and the scenario
    has no --fault-at."""
    a = list(sc.charger)
    if not offset_s:
        return a
    if "--fault-at" not in a:
        raise ValueError("%s has no charger --fault-at to move" % sc.name)
    i = a.index("--fault-at")
    a[i + 1] = "%.3f" % (float(a[i + 1]) + offset_s)
    return a


def main():
    ap = build_parser()
    args = ap.parse_args()
    args.bus_alloc = bus_alloc()
    if args.bus_alloc:
        print("bus: %s=%s (the chain runner's, for this run's sims)"
              % (BUS_ALLOC_ENV, os.environ[BUS_ALLOC_ENV]))

    if args.external_interposer and args.time_scale != 1.0:
        # Not a warning. The board's clock is real, so a scaled run silently
        # produces wrong answers rather than failing: at scale 20 the sims
        # reach the evap ceiling in 4.5 s of wall time while the board is still
        # 55 s short of its 60 s arm delay, so it correctly refuses to override
        # and the scenario "fails" for a reason that has nothing to do with the
        # firmware.
        print("--external-interposer: forcing --time-scale 1.0 (was %g); "
              "the board cannot be sped up." % args.time_scale)
        args.time_scale = 1.0

    if args.timeout_scale is None:
        # Scenario timeouts were all written against the default --time-scale
        # 20. At 1.0 the same charge takes about twenty times as long in wall
        # clock, so the unscaled timeouts kill every hardware run partway
        # through -- evap-override reaches only ~81 % SoC in its 600 s, and
        # then fails on soc_at_least(99.5) for a reason that has nothing to do
        # with the board.
        # Timeouts were written against 20x; scale them to whatever this run
        # uses (the board runs at 1x, so 20x the budget).
        args.timeout_scale = 20.0 / args.time_scale
    budget_ms = _STALE_MS / args.time_scale
    print("--time-scale %g: %.1f ms of wall clock per %d ms staleness window%s"
          % (args.time_scale, budget_ms, _STALE_MS,
             "" if budget_ms >= TIME_SCALE_WARN_MS else
             " -- TIGHT. Expect spurious 'frames stale' trips if anything else "
             "is running on this machine; %g or below keeps it above %.0f ms."
             % (_STALE_MS / TIME_SCALE_WARN_MS, TIME_SCALE_WARN_MS)))

    if args.timeout_scale != 1.0:
        print("scenario timeouts scaled by %gx (wall-clock budget, not "
              "simulated time)" % args.timeout_scale)

    if args.list:
        for s in SCENARIOS:
            print("%-24s %s" % (s.name, s.why))
        return 0

    names = args.scenario or ([s.name for s in SCENARIOS] if args.all else [])
    if not names:
        ap.error("give a scenario name, --all, or --list")
    for n in names:
        if n not in BY_NAME:
            ap.error("unknown scenario %r (see --list)" % n)

    if args.outdir is None:
        import paths
        args.outdir = paths.runs_dir()
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    if args.fault_at_offset_s:
        for n in names:
            try:
                charger_argv(BY_NAME[n], args.fault_at_offset_s)
            except ValueError as e:
                print("run_scenario: REFUSED --fault-at-offset-s: %s" % e)
                return 2
    allok = True
    for n in names:
        sc = BY_NAME[n]
        print("\n=== %s ===" % n)
        print(sc.why)
        if args.fault_at_offset_s:
            print("   --fault-at-offset-s %g: charger_sim %s (the injection "
                  "moved in the charger's page rotation)" % (
                      args.fault_at_offset_s,
                      " ".join(charger_argv(sc, args.fault_at_offset_s))))
        t0 = time.time()
        if "p3a" in [k for k, _v in sc.expect]:
            p_ok, p_why = _p3a_check()
            if not p_ok:
                print("   [FAIL] P3a, the simulation against the truck's "
                      "holds: %s" % p_why)
                print("   -> FAIL  (the simulation does not match the "
                      "truck's holds, so the core is not judged)")
                allok = False
                continue
        res = run_one(sc, args, outdir)
        for line in res["events"]:
            print("   " + line.split("intp ", 1)[-1])
        for good, text in res.get("premises") or []:
            print("   [%s] %s" % ("PASS" if good else "NOT EXERCISED", text))
        for good, text in res["results"]:
            print("   [%s] %s" % ("PASS" if good else "FAIL", text))
        verdict, vwhy = verdict_of(res)
        print("   -> %s  (%s%.0f s wall, logs in %s)"
              % (verdict, vwhy + "; " if vwhy else "", time.time() - t0, outdir))
        allok = allok and verdict == "PASS"

    print("\n%s" % ("ALL SCENARIOS PASSED" if allok else "SOME SCENARIOS FAILED"))
    return 0 if allok else 1


if __name__ == "__main__":
    sys.exit(main())
