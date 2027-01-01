"""The VCM's charge control: what it commands the charger, when it calls
the cutoff, and how it reacts when the charger stops.

Moved from the charge-interposer's vehicle_sim.py (charge-interposer/main
2571fc55, 2026-12-28). "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.

It sends 0x18EFC000 (vtrux_models.wire has the page map), one frame in each
50 ms slot: a 6-page rotation, which stops for a burst of page 00 on each new
command, and the pages of a session's end, after which it sends nothing.

The cutoff reproduces both observed behaviours:

  evap=True     stop at SoC == 80 (vtruxchargeafterexportchargetest-80pctcv:
                the stop landed 1.2 s after the SoC byte reached 0x50, with
                bcm_chg_max still at 300 A)
  evap=False    stop when bcm_chg_max collapses (vtrux_charge_M1 at 2.75 A,
                vtrux_partstruck_charge at 0 A)

...and what happens AFTER that cutoff. Commanding mode 3 does not end the
session: the charger stays in state 12 at ~2.4 A while the pack balances. The
VCM never ends the session on its own (spec 7, charge-termination-behaviour.md
4b): every captured hold ended at a handle pull and every direct stop was a
charger fault. What the VCM does is REACT to the charger leaving state 12 --
flow bit 0 after a delay set by the reason, STAND_BY after a gap (REACT_*,
STANDBY_GAP_*).

The start-up transient (B1) is off by default, and the hold's ramp and dither
(B3) is on (the user's Q4 ruling and the charge-interposer reviewer,
2026-12-08). Their figures are the pinned captures' (charge_reference.json here,
made by vtrux_models.fidelity.reference).
"""

import json
import logging
import os
import random

from vtrux_models import wire as P
from vtrux_models.interface import Cadence

log = logging.getLogger("vtrux_models.vcm")

# The VCM goes by the BMS's fine SoC, 0x411, not by bcm_soc, which is rounded to
# 0.5 %: page 09 is its whole part in all but one of the captures' 1033735 pages,
# and the cutoff follows it (charge_events_records.json).
FINE_SOC = P.Dbc("vtrux-powertrain-experimental.dbc")
CELL_FILL_V = 8.0                # 0x430 at a wake: 8.19 V is a fill, no voltage
ROTATION_PERIOD = 0.050          # 20 Hz aggregate -> each of 6 pages at 3.3 Hz
# A new command with the flow bit on: page 00 in every slot, then page 03.00
# once, and the rotation starts again at page 01. In the pinned captures
# (charge_reference.json, PG) the burst was 61 or 62 frames at each session's start
# and 55 to 64 at the later commands. Two others were 33 and 103. The truck's
# burst ended 1.2 to 2.0 s after the charger was back in state 12; the model's
# is a count.
BURST_FRAMES = 62
# A session's end, from the flow drop on. In CHARGER mode: flow 0, 03.00 x9,
# 03.05, 03.06, 03.07, STAND_BY x1. Out of the hold: flow 0, 03.00, 03.05,
# 03.06, 03.07, STAND_BY x5. Then 03.01 x20, and no frame until the next
# session. The STAND_BY's slot is 0.65 s and 0.25 s after the drop's
# (STANDBY_GAP_*), as the captures' 0.65-0.70 s and 0.25 s.
STOP_0300_FRAMES = {P.MODE_CHARGER: 9, P.MODE_LOW_POWER: 1}
STANDBY_FRAMES = {P.MODE_CHARGER: 1, P.MODE_LOW_POWER: 5}
# 03.01 B2 and its frames: at a handle pull, and at a stop with the plug in,
# where it read 1 x3-5, 3 x10, 1 x5-7
END_PULL = ((1, 20),)
END_PLUG_IN = ((1, 4), (3, 10), (1, 6))
# At a handle pull out of the hold the VCM sends the standing Low Power again
# until it drops the flow: 14 or 18 frames, the longer from the slot after the
# charger's page. 0.9 s is 18 slots.
HOLD_RESEND_S = 0.9

I_CC_CMD = 19.0                  # the VCM's own CC current command (observed 18-19.5 A)
I_FLOOR = 2.4                    # it never commands below this (observed hold 2.2-2.9 A)
MAX_CATCHUP = 8                  # bound on frames sent per pass
# Termination, per notes/charge-termination-behaviour.md section 4b (raw
# captures, 0.1 ms): the VCM never initiates one. Mode 3 CHARGER_LOW_POWER is a
# HOLD with no exit of its own -- every captured hold ended when the handle was
# pulled. What the VCM does is REACT to the charger leaving state 12, with these
# measured delays (artifacts/interposer-firmware/termination_ordering_raw.txt):
REACT_HOLD_S = 1.0        # charger out of 12 -> flow 0, from a mode-3 hold (1.02-1.13 s)
REACT_DIRECT_S = 0.5      # same, in CHARGER mode (charger faults: 0.23-0.58 s)
# Spec 9 (user, 2026-10-07): the reaction depends on the charger's
# shutdownSource, from section 6's handle-pull table -- not on the VCM's
# mode, which is what REACT_HOLD_S / REACT_DIRECT_S keyed on until
# 2026-10-08 (they are kept only for the comments that cite them). Each
# delay is a point inside the measured range. Source 14 is not a cause: the
# charger shows it only after the VCM's STAND_BY. A start that fails, with source 0,
# is not modelled (user, 2026-12-31; vcm.md, "Known gaps").
REACT_BY_SOURCE = {
    11: 0.95,   # handle pull, once vehicleConnected has dropped (0.8-1.1 s)
    3: 0.45,    # charger stops first (0.2-0.7 s)
}
# A battery-led ending (source 4) starts with the BMS's EPO: the VCM drops the
# flow 0.142 and 0.185 s after bcm_epo, and the charger leaves state 12, with
# source 4, only 0.28-0.30 s after that drop (2 endings, both on the original
# pack; bms_wires_endings.txt). 0.14 s from the frame, then the next slot.
SOURCE_BATTERY = 4
REACT_EPO_S = 0.14
# The HVIL line, which the VCM drives to the pack: low this long after the
# flow drop, by the shutdownSource it reacted to (spec 6's table; the session
# endings of handle_pull_sequence.txt; the charge-interposer reviewer's ruling,
# 2026-12-28; bms.md). Each delay is a point inside the measured range.
HVIL_AFTER_FLOW_DROP = 0.03      # no source (the hold cap): as a handle pull
HVIL_AFTER_DROP_BY_SOURCE = {
    11: HVIL_AFTER_FLOW_DROP,    # handle pull (-0.02..0.04 s, 13 endings)
    3: 0.88,                     # the charger stops first (0.83..1.03 s, 24)
    SOURCE_BATTERY: 0.96,        # battery-led (0.92 and 1.01 s, 2)
}
# The BMS's charge wake, which the VCM drives (the user, 2026-12-28; bms.md,
# "The wires"; bms_wake_chain.txt). While the VCM is awake it follows the
# charger's wake output at once: no delay between them can be seen. After its last
# command the VCM goes silent, and then this line falls, whatever the charger's
# does.
SLEEP_S = 2.30              # its last command -> its last 0x592 (2.26-2.36 s,
                            # 24 stops with the plug in)
BMS_WAKE_OFF_S = 0.49       # its last 0x592 -> bcm_on_plug (0.39-0.76 s, 26)
# Spec 9, the variant hvil_early: in 5 of the 13 handle pulls the BMS reported
# HVIL open up to 20 ms BEFORE the VCM's flow drop was on the bus.
HVIL_BEFORE_FLOW_DROP = 0.02
# Spec 9 (user, 2026-10-08): source 11 with the plug still IN
# (vehicleConnected 1) -- the original Bel unit -- the VCM keeps flow on, as
# it did for 84 s in `chargingafterturningaroundandnotusingextension`, then
# ends the session itself with flow 0 and STAND_BY.
SOURCE11_PLUG_IN_S = 84.0
# Spec 9 (A5): the NEXT session, after the handle is back in. The VCM asks for
# the charge this long after the first 0x410 of the BMS's new wake. The figure is
# from plug-in starts: 8.64 to 10.67 s, median 9.08 s (44, bms_closing_records.json),
# always after the contactors had closed. No capture shows a replug in one
# recording. Until 2026-12-29 it was 2.0 s after the handle, a number for the bench.
RESTART_AFTER_WAKE_S = 9.1
BMS_SILENT_S = 0.5               # no 0x410 for this long: the BMS is off
NO_WAKE_LOG_S = 3.0              # after a replug: past the BMS's boot, 0.8 s
STANDBY_GAP_HOLD = 0.25   # flow 0 -> STAND_BY out of the hold (0.248-0.261 s)
STANDBY_GAP_DIRECT = 0.65 # flow 0 -> STAND_BY in CHARGER mode (0.65-0.70 s)
# B1, the VCM's start-up transient (spec 3): Low Power 3.09-3.15 s after the
# first CHARGER in the 8 captures, held 63.20-63.65 s (6) or 71.59-71.71 s
# (2), then CHARGER again. The page-00 burst goes out on the next 50 ms
# frame slot, so 3.08 s lands on the 3.10 s slot.
TRANSIENT_DELAY_S = 3.08
TRANSIENT_HOLD_S = 63.4
# B3, the hold after the cutoff (spec 4): the setpoint held, then a ramp to
# 0 A in fixed values, then 0 / 2.9 A. Both captures (evap80, truk1log) ramp
# through the same values. The ramp starts 155.44 s and 161.83 s after the
# Low Power; HOLD_RAMP_START_S is the middle of the two. The level before it
# was 19.55 A and 19.20 A; HOLD_LEVEL_A is the middle. The ramp took 21.0 s
# and 21.9 s for its 6 steps after the first: one step every 12 setpoint
# pages (3.6 s, 21.6 s in all). The setpoint page goes out every 6th frame
# of the 50 ms rotation (0.3 s), so the model changes the value only on that
# page, and each dither dwell is a whole number of pages: round(d / 0.3) for
# a dwell d drawn (seeded) from the captures' dwell list of that value.
HOLD_RAMP_START_S = 158.6
HOLD_LEVEL_A = 19.4
HOLD_RAMP_A = (17.85, 14.9, 12.0, 9.05, 5.85, 2.9, 0.0)
HOLD_RAMP_PAGES = 12
SETPOINT_PAGE_S = ROTATION_PERIOD * len(P.CYCLIC_ROTATION)    # 0.3 s
DITHER_A = (0.0, 2.9)
# A start above the 80 % ceiling with evap pending (spec 7, the 83 % start;
# spec 9, evap-override-above-ceiling). In the one capture of it,
# vtrux_partstruck_chargeagain3, every setpoint page read 0.0 A, from the
# first to the last, and Low Power came 3.152 s after the CHARGER with the
# flow bit on. The burst goes out on the next 50 ms frame slot, so 3.13 s
# lands on the 3.15 s slot. The capture's hold ended at a handle pull 45.5 s
# after the Low Power. What the truck commands later in such a hold is not
# known (spec 10 q4): the model stays at 0 A, an assumption.
CEILING_SOC_PCT = 80
ABOVE_CEILING_LP_DELAY_S = 3.13
ABOVE_CEILING_SETPOINT_A = 0.0
REFERENCE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "charge_reference.json")
# B3 is on by default (the charge-interposer reviewer, 2026-12-08: it rests
# on no spec reading, and the captures show the dither in every measured
# hold); ChargeControl(hold_dither=False) turns it off, and the hold then walks
# to I_FLOOR after cutoff_ilim_delay. B1 is off by
# default (the user's Q4 ruling, 2026-12-08).
HOLD_DITHER_DEFAULT = True


def load_dwells(path=REFERENCE):
    """{value_a: [dwell_s]}: every B3 capture's dither dwells, from the
    pinned reference json (B3's hold model draws from them)."""
    with open(path, encoding="utf-8") as f:
        ref = json.load(f)
    out = {}
    for c in ref["captures"].values():
        if "B3" not in c["for"]:
            continue
        for r in c["hold_dither"]:
            for val, xs in r["dwells"].items():
                out.setdefault(float(val), []).extend(xs)
    return out


class ChargeControl(object):
    """The VCM's charge control, a part of VCM (vcm.py), which gives it the
    frames on the bus and the wires, and sends its frames.

    Two things it does on its own: command the charge, and call the cutoff
    (the evap 80 % ceiling, or the BMS's permission collapsing). Ending the
    session is NOT one of them -- it has never been observed to (spec 7). It
    REACTS to the charger leaving state 12, for a handle pull or a charger
    fault, by dropping the flow bit and then commanding STAND_BY with the
    measured delays.

    It sends nothing until start() begins its first session.
    """

    def __init__(self, cutoff_ilim_delay=155.0, seed=7,
                 hold_max_s=0.0, start_soc=50.0, startup_transient=False,
                 transient_hold_s=None, hold_dither=None,
                 dwells=None, hvil_early=False):
        self.clock = None                # begin() gives it the VCM's
        self.evap = False                # ... and the VCM's evap flag
        # what the BMS's frames say; start_soc until the first 0x411
        self.bms_soc = start_soc
        self.bms_chg_max = float("inf")
        self.bms_cells = None            # (highest, lowest) in V, for the log
        self.hvil_early = hvil_early     # see HVIL_BEFORE_FLOW_DROP
        self.bms_wake = 1                # the charge wake it drives
        self.sent_t = None               # when it sent its last command
        # Spec 12 "9.1" models (see TRANSIENT_DELAY_S and
        # HOLD_RAMP_START_S). B1 (off by default): a Low Power transient at
        # every session start. B3 (None: HOLD_DITHER_DEFAULT, on): the ramp
        # and the 0 / 2.9 A dither in the hold after the cutoff, in place of
        # the walk to I_FLOOR.
        self.startup_transient = startup_transient
        # None: TRANSIENT_HOLD_S, read when the hold runs (a mutant changes it)
        self.transient_hold_s = transient_hold_s
        self.start_t = None          # sim time of this session's CHARGER
        self.transient = None        # None, "due", "held" or "done"
        self.transient_lp_t = None
        self.hold_dither = (HOLD_DITHER_DEFAULT if hold_dither is None
                            else hold_dither)
        self._dwells = dwells
        self._drng = random.Random(seed + 1)
        self._t = 0.0                # the time of the last update()
        self._hold = None            # the hold's page-driven state (B3)
        self.closeout_src = None     # the shutdownSource the reaction is for
        self.flow_off_src = None     # ... and the one the flow drop was for
        self.cutoff_ilim_delay = cutoff_ilim_delay
        # This session started above the ceiling with evap pending (see
        # ABOVE_CEILING_LP_DELAY_S). begin() decides it, and a restart again.
        self.above_ceiling_start = False
        self.rng = random.Random(seed)
        self.mode = P.MODE_EXPORT
        self.flow = 0
        self.complete_t = None       # sim time the low-power burst was sent
        self.hold_max_s = hold_max_s
        self.no_standby = False      # spec 9 bench variant, see _standby
        # Spec 9 (A5) bench variant: start a NEW session when the handle goes
        # back in. Off by default -- the modelled VCM otherwise ends exactly
        # once, which is what every single-session capture shows.
        self.restart_on_replug = False
        self.chg_veh_conn = None     # last vehicleConnected the charger showed
        self.resent = False          # the hold's Low Power, before a pull's drop
        self.replug_t = None         # the handle is back in, the session not begun
        self.no_wake_due = None      # when to log that no session comes of it
        self.bms_first_t = None      # the first 0x410 of the BMS's wake
        self.bms_seen_t = None       # ... and its newest
        self.restarts = 0            # the BMS clears its close-out on each
        self.flow_off_t = None       # sim time the flow bit was dropped
        self.flow_off_mode = None    # mode the flow was dropped in
        self.standby_t = None        # sim time STAND_BY was commanded
        self.chg_seen_12 = False     # charger has been seen delivering
        self.chg_out_since = None    # sim time the charger last left state 12
        self.closeout_due = None     # sim time the flow drop is due
        self.closeout_why = None
        self.aux_complete = False
        self.ilim = I_CC_CMD
        self._rot = 0
        self._soc = start_soc        # the last SoC seen
        self._soc_80_since = None
        self._chgmax_low_since = None
        self.pending = []            # event frames still to go out
        self._after_burst = False    # the rotation restarts once they are out
        self._end_plug = 1           # the plug at the flow drop
        self.ended = False           # the session's last frame is out
        self.last_view = ""          # pack summary for the close-out log line
        # Spec 6's "VCM commanded CHARGE during the override" row, as a test
        # stimulus (recommand_charger(); tester, 2026-10-16). No
        # truck has shown it. Once it fires the VCM does not cut off again:
        # the scenario ends the session from the charger side.
        self.recommanded = False
        self._slots = Cadence(ROTATION_PERIOD, MAX_CATCHUP, start=None)

    # ---- the VCM's side ----------------------------------------------------
    def begin(self, clock, evap):
        """The VCM takes it: its clock, and its evap flag."""
        self.clock = clock
        self.evap = evap
        self._decide_ceiling(self._soc)

    def hear(self, frame):
        """The charger's status page (0x18FFD4C0 mux 0), which the VCM reacts
        to (spec 5.3, 7), and the BMS's fine SoC, permission and EPO. The cell
        voltages are for the log only."""
        if frame.arb_id == 0x411 and len(frame.data) >= 8:
            self.bms_soc = P.decode(FINE_SOC, 0x411, bytes(frame.data)).get(
                "bms_soc_hires", self.bms_soc)
        elif frame.arb_id == 0x410 and len(frame.data) >= 8:
            if not self._bms_on(frame.t):
                self.bms_first_t = frame.t
            self.bms_seen_t = frame.t
            d = P.decode(P.EPRI, 0x410, bytes(frame.data))
            if d.get("bcm_epo"):
                self.on_epo(frame.t)
        elif frame.arb_id == 0x420 and len(frame.data) >= 8:
            self.bms_chg_max = P.decode(P.EPRI, 0x420, bytes(frame.data)).get(
                "bcm_chg_max", self.bms_chg_max)
        elif frame.arb_id == 0x430 and len(frame.data) >= 8:
            d = P.decode(P.EPRI, 0x430, bytes(frame.data))
            cells = d.get("bcm_cell_vmax"), d.get("bcm_cell_vmin")
            self.bms_cells = (None if None in cells or max(cells) >= CELL_FILL_V
                              else cells)
        if (frame.arb_id == 0x18FFD4C0 and len(frame.data) >= 8
                and frame.data[0] == 0):
            d = P.decode(P.BEL, 0x18FFD4C0, bytes(frame.data))
            state = d.get("BELINV_state")
            src = d.get("BELINV_shutdownSource")
            conn = d.get("BELINV_vehicleConnected")
            if state is not None:
                self.on_charger(frame.t, int(state),
                                None if src is None else int(src),
                                None if conn is None else int(conn))

    def step(self, t, dt, evse_wake):
        """Move on to t, with the charger's wake output as it is now."""
        self.drive_bms_wake(t, int(bool(evse_wake)))
        self.update(t, dt, self.bms_soc, self.bms_chg_max)

    def due(self, t):
        """The 0x18EFC000 frames to send at t."""
        for _slot in self._slots.due(t):
            data = self.next_frame(self.bms_soc)
            if data is not None:
                self.sent_t = t
                yield data

    @property
    def next_t(self):
        """The time of the next slot, or None before start()."""
        return self._slots.next_t

    @property
    def hvil_line(self):
        """The HVIL line's level now: high until its delay after the flow
        drop, and high again once the next session is on its way."""
        t = self.clock.now() + 1e-6             # the times are sums of steps
        if self.replug_t is not None:
            return 1
        if self.hvil_early:
            drop_t = (self.closeout_due if self.flow_off_t is None
                      else self.flow_off_t)
            return int(drop_t is None or t < drop_t - HVIL_BEFORE_FLOW_DROP)
        return int(self.flow_off_t is None or
                   t < self.flow_off_t + HVIL_AFTER_DROP_BY_SOURCE.get(
                       self.flow_off_src, HVIL_AFTER_FLOW_DROP))

    def drive_bms_wake(self, t, evse_wake):
        """The BMS's charge wake: the charger's wake output while the VCM is
        awake, and low once it sleeps (see SLEEP_S)."""
        slept = 0.0
        if self.ended and self.sent_t is not None and self.replug_t is None:
            slept = t - self.sent_t - SLEEP_S + 1e-6    # the times are sums
        level = (evse_wake if slept <= 0 else
                 self.bms_wake if slept < BMS_WAKE_OFF_S else 0)
        if level != self.bms_wake:
            self.bms_wake = level
            log.info("VCM: the BMS's charge wake %s at t=%.2fs",
                     "high" if level else "low", t)

    # ---- the charge --------------------------------------------------------
    def _above_ceiling(self, soc_pct):
        return bool(self.evap and int(soc_pct) >= CEILING_SOC_PCT)

    def _decide_ceiling(self, soc_pct):
        """Whether the session that starts now starts above the ceiling, and
        the setpoint it starts with."""
        self.above_ceiling_start = self._above_ceiling(soc_pct)
        self.ilim = (ABOVE_CEILING_SETPOINT_A if self.above_ceiling_start
                     else I_CC_CMD)

    def start(self, t=None):
        """Begin a session at t (the clock's time): CHARGER with flow 1. The
        first call also starts the frame stream."""
        if t is None:
            t = self.clock.now()
        if self._slots.next_t is None:
            self._slots.next_t = t
        self.flow = 1
        self.mode = P.MODE_CHARGER
        self.start_t = t
        # no B1 transient at a start above the ceiling: its Low Power is the
        # hold, and the capture shows no return to CHARGER from it
        self.transient = ("due" if self.startup_transient
                          and not self.above_ceiling_start else None)
        self.transient_lp_t = None
        self._hold = None
        self._burst(P.enc_master(1, P.MODE_CHARGER))

    def _transient_step(self, t):
        """B1 (spec 12 "9.1"): Low Power TRANSIENT_DELAY_S after the
        session's CHARGER, held transient_hold_s, then CHARGER again. It is
        not the cutoff: complete_t stays unset, and the cutoff logic waits
        until it is over. A reaction to the charger ends it."""
        if self.transient is None or self.flow_off_t is not None:
            return
        if self.transient == "due" and (self.complete_t is not None
                                        or self.mode != P.MODE_CHARGER):
            self.transient = "done"      # the cutoff (or a stimulus) came first
            return
        hold_s = (TRANSIENT_HOLD_S if self.transient_hold_s is None
                  else self.transient_hold_s)
        if self.transient == "due" and t - self.start_t >= TRANSIENT_DELAY_S:
            self.transient = "held"
            self.transient_lp_t = t
            self.mode = P.MODE_LOW_POWER
            self._burst(P.enc_master(self.flow, P.MODE_LOW_POWER))
            log.info("VCM: start-up transient, CHARGER_LOW_POWER at t=%.2fs "
                     "for %.1f s", t, hold_s)
        elif self.transient == "held" and t - self.transient_lp_t >= hold_s:
            self.transient = "done"
            self.mode = P.MODE_CHARGER
            self._burst(P.enc_master(self.flow, P.MODE_CHARGER))
            log.info("VCM: start-up transient over, CHARGER at t=%.2fs", t)

    def in_transient(self):
        return self.transient == "held"

    def _plug(self):
        """The plug, as the VCM last saw it (1 until the charger says)."""
        return 0 if self.chg_veh_conn == 0 else 1

    def _burst(self, payload):
        """A new command with the flow bit on."""
        # A new master-page announcement REPLACES whatever burst is still
        # going out: the VCM announces its current state, and an obsolete one
        # must not delay it. Queuing them (the earlier behaviour) put the
        # STAND_BY burst a full second behind the flow-0 burst, so the BMS's
        # EPO reached the bus before STAND_BY -- the opposite of the measured
        # order (flow 0, STAND_BY +250 ms, EPO +30 ms), and enough to make the
        # interposer trip on EPO during a handle pull it should simply obey.
        self.pending = [payload] * BURST_FRAMES + [P.enc_03(0, self._plug())]
        self._after_burst = True
        self.ended = False

    def on_epo(self, t):
        """bcm_epo on 0x410 during a session: the battery ends it, and the VCM
        follows (source 4)."""
        if self.flow != 1 or self.flow_off_t is not None or \
                self.closeout_src == SOURCE_BATTERY:
            return
        self.closeout_due = t + REACT_EPO_S
        self.closeout_why = "the BMS's EPO"
        self.closeout_src = SOURCE_BATTERY
        log.info("VCM: the BMS's EPO at t=%.1fs; dropping energy flow in "
                 "%.2f s", t, REACT_EPO_S)

    def on_charger(self, t, state, shutdown_src=None, veh_conn=None):
        """What the VCM sees of the charger: its status frames, forwarded by
        whatever sits in between. A departure from state 12 during a charge
        starts the reaction clock; a return to 12 before it elapses (the
        charger's own single-frame blips, or a fault retry) cancels it.
        """
        # The replug, watched before anything else: a session that has
        # already closed out is not interested in the charger's state, but it
        # is very interested in the handle going back in.
        prev_conn = self.chg_veh_conn
        if veh_conn is not None:
            self.chg_veh_conn = veh_conn
            if (self.restart_on_replug and prev_conn == 0 and veh_conn == 1
                    and self.standby_t is not None
                    and self.replug_t is None):
                self.replug_t = t
                self.no_wake_due = t + NO_WAKE_LOG_S
                log.info("VCM: handle back in at t=%.1fs, a new session %.1f s "
                         "after the BMS wakes", t, RESTART_AFTER_WAKE_S)
            elif veh_conn == 0 and self.replug_t is not None:
                self.replug_t = None
                log.info("VCM: handle out again at t=%.1fs, no new session", t)

        if self.closeout_src == SOURCE_BATTERY:
            return                       # the battery has ended this session
        if state == P.CHG_STATE_CHARGING:
            self.chg_seen_12 = True
            if self.chg_out_since is not None and self.flow_off_t is None:
                log.info("VCM: charger back in state 12 after %.2f s; "
                         "reaction cancelled", t - self.chg_out_since)
                self.closeout_due = None
            self.chg_out_since = None
            return
        if not self.chg_seen_12 or self.flow != 1 or self.flow_off_t is not None:
            return
        # The real VCM does NOT end a session on the charger's own benign
        # dips, and it cannot be modelled by the reaction delay alone.
        #
        # Every session in the corpus has a start-up dip ~0.4 s after the
        # charger first reaches 12, lasting ~1.2 s with shutdownSource 0, and
        # the charge goes on (71 sessions, charger_startup_dips.txt). A Low
        # Power / CHARGER change resets the charger for 0.8-1.2 s with
        # source 1, and the charge goes on through that too. Both are longer
        # than REACT_DIRECT_S (0.5 s, measured on charger FAULTS), so a model
        # that keys only off "left state 12" ends the session on its own
        # start-up dip -- which is exactly what happened when the dips were
        # added to the charger's model on 2026-10-03.
        #
        # What separates them is the reason: source 0 and 1 are the charger
        # restarting itself, 3 and 11 are a real ending (4 is the battery's,
        # on_epo). Raised with the
        # review session; the spec 9 text says "reacts to the charger leaving
        # state 12 exactly as measured", and these two measurements can only
        # both hold if the VCM discriminates.
        if shutdown_src in (0, 1):
            return
        if shutdown_src not in REACT_BY_SOURCE:
            # Spec 9: "a departure with no source is a simulator error, not a
            # case". Said loudly, once per departure, and not reacted to.
            if self.chg_out_since is None:
                self.chg_out_since = t
                log.error("VCM: SIMULATOR ERROR -- charger left state 12 "
                          "(now %d) with shutdownSource %r, which no spec 9 "
                          "reaction covers; not reacting", state, shutdown_src)
            return
        if shutdown_src == 11 and self.chg_veh_conn == 1:
            due = t + SOURCE11_PLUG_IN_S
            why = ("charger stopped with source 11 and the plug still in; "
                   "VCM ending the session itself")
        else:
            due = t + REACT_BY_SOURCE[shutdown_src]
            why = ("charger left state 12, now %d, shutdownSource %d"
                   % (state, shutdown_src))
        if self.chg_out_since is None:
            self.chg_out_since = t
            self.closeout_due = due
            self.closeout_why = why
            self.closeout_src = shutdown_src
            log.info("VCM: charger left state 12 (now %d, shutdownSource %d) "
                     "at t=%.1fs; dropping energy flow in %.2f s",
                     state, shutdown_src, t, due - t)
        elif self.closeout_due is not None and due < self.closeout_due:
            # e.g. source 11 with the plug in, and then the plug comes out:
            # the handle-pull reaction runs from that edge
            self.closeout_due = due
            self.closeout_why = why
            self.closeout_src = shutdown_src
            log.info("VCM: %s at t=%.1fs; dropping energy flow in %.2f s",
                     why, t, due - t)

    def update(self, t, dt, soc_pct, chg_max):
        """Run the cutoff logic, the reaction to the charger, and the Ilim
        regulator."""
        self.last_view = "soc=%.1f spread=n/a mV vmin=n/a V" % soc_pct
        if self.bms_cells is not None:
            vmax, vmin = self.bms_cells
            self.last_view = "soc=%.1f spread=%.1f mV vmin=%.3f V" % (
                soc_pct, (vmax - vmin) * 1000.0, vmin)
        self._soc = soc_pct
        if (self.mode == P.MODE_CHARGER and self.flow_off_t is None
                and not self.recommanded):
            if self.above_ceiling_start:
                if (self.start_t is not None
                        and t - self.start_t >= ABOVE_CEILING_LP_DELAY_S):
                    self._complete(t)
            elif self.evap:
                if int(soc_pct) >= CEILING_SOC_PCT:
                    if self._soc_80_since is None:
                        self._soc_80_since = t
                    elif t - self._soc_80_since >= 1.2:
                        self._complete(t)
                else:
                    self._soc_80_since = None
            else:
                if chg_max <= 3.0:
                    if self._chgmax_low_since is None:
                        self._chgmax_low_since = t
                    elif t - self._chgmax_low_since >= 2.0:
                        self._complete(t)
                else:
                    self._chgmax_low_since = None

        self._t = t
        self._transient_step(t)

        # 1 us: the times are sums of steps
        if (self.replug_t is not None and self._new_wake(t)
                and t - self.bms_first_t >= RESTART_AFTER_WAKE_S - 1e-6):
            self._restart(t)
        elif (self.replug_t is not None and self.no_wake_due is not None
                and t >= self.no_wake_due):
            self.no_wake_due = None
            if not self._new_wake(t):
                log.warning("VCM: NO new session at t=%.1fs: %s", t,
                            "the BMS did not lose its power, so its contactors stay "
                            "open until the handle has been out again"
                            if self._bms_on(t) else "the BMS has not woken")

        # the standing Low Power again, before a handle pull's flow drop
        if (self.closeout_due is not None and self.flow_off_t is None
                and self.mode == P.MODE_LOW_POWER and self.closeout_src == 11
                and not self._plug() and not self.resent
                and t >= self.closeout_due - HOLD_RESEND_S):
            self.resent = True
            self._burst(P.enc_master(1, P.MODE_LOW_POWER))
        # The reaction (spec 7, termination note 4b): flow 0 after the measured
        # delay, STAND_BY after the measured gap. Nothing else ends a session.
        if (self.closeout_due is not None and self.flow_off_t is None
                and t >= self.closeout_due):
            self._drop_flow(t, self.mode, self.closeout_why)
        if self.flow_off_t is not None and self.standby_t is None:
            gap = (STANDBY_GAP_HOLD if self.flow_off_mode == P.MODE_LOW_POWER
                   else STANDBY_GAP_DIRECT)
            # 1 us: the drop's time and this one are sums of steps
            if t - self.flow_off_t >= gap - 1e-6:
                self._standby(t)

        # A bench bound, not a model of the truck: end a hold after hold_max_s
        # so a run cannot sit in it forever. Uses the same reaction path.
        if (self.hold_max_s and self.mode == P.MODE_LOW_POWER
                and self.flow_off_t is None and self.closeout_due is None
                and self.complete_t is not None
                and t - self.complete_t >= self.hold_max_s):
            log.info("VCM: hold cap (--hold-max-s %.0f) reached -- bench "
                     "bound, not the truck", self.hold_max_s)
            self.closeout_due = t
            self.closeout_why = "hold cap"
            self.closeout_src = None

        # aux pages flip a few seconds after the master burst
        if (self.complete_t is not None and not self.aux_complete
                and t - self.complete_t >= 3.0):
            self.aux_complete = True

        # Ilim regulator. During CC it sits at ~19 A (above what the charger can
        # actually deliver, so it is not binding); once bcm_chg_max falls below
        # that it tracks it down, with a floor it never goes under.
        if self.mode == P.MODE_STANDBY:
            target = 0.0
        elif self.above_ceiling_start:
            target = ABOVE_CEILING_SETPOINT_A
        elif self.mode == P.MODE_LOW_POWER and self.complete_t is None:
            # B1's transient (or a flow drop in it): the CC command is kept
            # (the captures' setpoint in it is recorded only, by
            # vtrux_models.fidelity.check; no ruling judges it)
            target = max(I_FLOOR, min(I_CC_CMD, chg_max))
        elif self.mode == P.MODE_LOW_POWER:
            if t - self.complete_t < self.cutoff_ilim_delay:
                target = self.ilim                      # held, then walked down
            else:
                # a smooth walk to the I_FLOOR hold, NOT the truck's ramp
                # and 0 / 2.9 A dither: hold_dither models those (spec
                # 12 9.1, B3; _hold_setpoint drives the setpoint page then)
                walk = (t - self.complete_t - self.cutoff_ilim_delay) / 20.0
                target = max(I_FLOOR, min(self.ilim, I_CC_CMD * (1.0 - walk)))
        else:
            target = max(I_FLOOR, min(I_CC_CMD, chg_max))
        self.ilim += (target - self.ilim) * min(1.0, dt * 2.0)
        self.ilim = max(0.0, self.ilim)

    def recommand_charger(self, t):
        """CHARGER with the flow bit on, as a new page-00 burst, while the
        interposer is overriding. A test stimulus for spec 6's row (and, sent
        inside the override's first second, spec 4.1's "a page-00 frame from
        the VCM during a repeat ends the repeat"); never observed on a
        truck."""
        self.recommanded = True
        self.mode = P.MODE_CHARGER
        self.flow = 1
        self._burst(P.enc_master(1, P.MODE_CHARGER))
        log.info("VCM: commanding CHARGER during the override "
                 "(--vcu-charger-after-override-s: a test stimulus, never "
                 "seen on the truck)")

    def _complete(self, t):
        """The cutoff: mode 3, the hold. The charger keeps delivering ~2.4 A
        and the session does not end here (spec 7)."""
        why = "evap 80%% ceiling" if self.evap else "BMS chg_max collapsed"
        self.mode = P.MODE_LOW_POWER
        self.complete_t = t
        self._burst(P.enc_master(self.flow, P.MODE_LOW_POWER))
        log.info("VCM: commanding CHARGER_LOW_POWER (%s)", why)

    def _drop_flow(self, t, mode, why):
        """chgcmd_enable -> 0 with the mode left as it was. Always the VCM's
        first stop action, always a reaction (termination note 4b). The pack
        view is logged here because this is the instant that fixes the
        termination point for the scenario checks."""
        self.flow = 0
        self.flow_off_t = t
        self.flow_off_mode = mode
        self.flow_off_src = self.closeout_src
        self.mode = mode
        plug = self._end_plug = self._plug()
        self.pending = ([P.enc_master(0, mode)]
                        + [P.enc_03(0, plug)] * STOP_0300_FRAMES[mode]
                        + [P.enc_03(5, plug), P.enc_03_06(2 if plug else 0),
                           P.enc_03_07_stop()])
        self._after_burst = False
        log.info("VCM: dropping energy flow, mode left at %s (%s) %s",
                 P.MODE_NAMES.get(mode, mode), why, self.last_view)

    def _bms_on(self, t):
        """The BMS is sending 0x410."""
        return self.bms_seen_t is not None and t - self.bms_seen_t < BMS_SILENT_S

    def _new_wake(self, t):
        """The BMS is on, and has woken since the last session's flow drop. One that
        was never silent still has its EPO, and its contactors stay open."""
        return (self._bms_on(t) and self.flow_off_t is not None
                and self.bms_first_t > self.flow_off_t)

    def _restart(self, t):
        """A new session on the same bench run (spec 9, A5).

        Every field the first session latched goes back to where `start`
        found it. The pack does NOT reset -- the truck keeps the charge it
        took -- so the second session begins at whatever SoC the first one
        reached, which is the realistic case: a charge that failed at one
        handle and is finished at another."""
        self.replug_t = None
        self.resent = False
        self.flow_off_t = None
        self.flow_off_mode = None
        self.standby_t = None
        self.chg_seen_12 = False
        self.chg_out_since = None
        self.closeout_due = None
        self.closeout_why = None
        self.closeout_src = None
        self.flow_off_src = None
        self.complete_t = None
        self.aux_complete = False
        self._soc_80_since = None
        self._chgmax_low_since = None
        self._decide_ceiling(self._soc)
        self.restarts += 1
        log.warning("VCM: NEW SESSION at t=%.0fs (handle back in)", t)
        self.start(t)

    def _standby(self, t):
        """STAND_BY, the measured gap after the flow drop: ~250 ms out of the
        hold, ~650 ms in CHARGER mode. (An earlier reading from InfluxDB's 1 s
        timestamps had the hold ending in a single step; the raw captures show
        two.)"""
        if self.standby_t is not None:
            return
        if self.no_standby:
            # Spec 9 (A5): a bench variant, not a model of the truck. 11 of
            # the 49 terminations in the survey do not end on a STAND_BY
            # (possibly captures cut short), and the core must still start a
            # new session cleanly on the pilot timer alone. Suppressing it
            # here is the only way to exercise that boundary in isolation.
            self.standby_t = t
            log.info("VCM: STAND_BY suppressed (--no-standby-on-unplug)")
            return
        self.standby_t = t
        self.flow = 0
        self.mode = P.MODE_STANDBY
        # after what is left of the flow drop's pages: it cuts none of them
        self.pending += [P.enc_master(0, P.MODE_STANDBY)] * STANDBY_FRAMES[
            self.flow_off_mode]
        for b2, n in END_PLUG_IN if self._end_plug else END_PULL:
            self.pending += [P.enc_03(1, b2)] * n
        self.ended = True
        log.info("VCM: commanding STAND_BY (session over)")

    def _draw_pages(self, val):
        """A dither dwell for val, in setpoint pages: round(d / 0.3) for a
        dwell d drawn from the captures' list of val, at least 1."""
        if self._dwells is None:
            self._dwells = load_dwells()
        d = self._drng.choice(self._dwells[val])
        return max(1, int(round(d / SETPOINT_PAGE_S)))

    def _hold_setpoint(self):
        """B3 (spec 12 "9.1"): the setpoint on this page of the hold after
        the cutoff. HOLD_LEVEL_A until HOLD_RAMP_START_S after the Low
        Power, then HOLD_RAMP_A, one value per HOLD_RAMP_PAGES pages, then
        0 / 2.9 A for drawn dwells (_draw_pages), with no frame noise."""
        h = self._hold
        if h is None:
            h = self._hold = {"phase": "level", "val": HOLD_LEVEL_A,
                              "i": 0, "left": 0}
        if h["phase"] == "level":
            if self._t - self.complete_t >= HOLD_RAMP_START_S:
                # this page is the first of the value's HOLD_RAMP_PAGES
                h.update(phase="ramp", i=0, val=HOLD_RAMP_A[0],
                         left=HOLD_RAMP_PAGES - 1)
                log.info("VCM: hold ramp starts at t=%.2fs", self._t)
            return h["val"]
        if h["left"] <= 0:
            if h["phase"] == "ramp":
                h["i"] += 1
                h["val"] = HOLD_RAMP_A[h["i"]]
                if h["i"] == len(HOLD_RAMP_A) - 1:
                    h["phase"] = "dither"
                    h["left"] = self._draw_pages(h["val"])
                else:
                    h["left"] = HOLD_RAMP_PAGES
            else:
                h["val"] = DITHER_A[1] if h["val"] == DITHER_A[0] else DITHER_A[0]
                h["left"] = self._draw_pages(h["val"])
        h["left"] -= 1
        return h["val"]

    def next_frame(self, soc_pct):
        """One frame of the 20 Hz stream, or None once the session's last is
        out. The event frames come first."""
        if self.pending:
            return self.pending.pop(0)
        if self.ended:
            return None
        if self._after_burst:
            self._after_burst = False
            self._rot = P.CYCLIC_ROTATION.index(P.PAGE_SETPOINT)
        key = P.CYCLIC_ROTATION[self._rot % len(P.CYCLIC_ROTATION)]
        self._rot += 1
        if key == P.PAGE_SETPOINT:
            if self.above_ceiling_start:
                # every page the same value: the capture shows no noise on it
                return P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, int(round(
                    ABOVE_CEILING_SETPOINT_A / P.UNIT)))
            if (self.hold_dither and self.mode == P.MODE_LOW_POWER
                    and self.complete_t is not None):
                counts = int(round(self._hold_setpoint() / P.UNIT))
                return P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, counts)
            dither = self.rng.uniform(-0.25, 0.25)
            counts = int(round(max(0.0, self.ilim + dither) / P.UNIT))
            return P.enc_setpoint(P.VLIM_DEFAULT_COUNTS, counts)
        if key == P.PAGE_SOC:
            return P.enc_soc(int(soc_pct))
        if key == P.PAGE_03_02:
            return P.enc_03_02(self.aux_complete)
        if key == P.PAGE_03_07:
            return P.enc_03_07(self.aux_complete)
        if key == P.PAGE_03_04:
            return P.CONST_03_04
        return P.CONST_03_06
