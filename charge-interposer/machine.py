"""The interposer state machine. PURE -- no I/O, no floats, stdlib only.

This module is the thing that eventually runs on the micro on the interposer
board. Everything else in this folder exists to exercise it. Keep it that way:

  * no imports beyond the standard library, with one exception: the status
    frames (spec 8.2, schema 5) are packed by shared/diag's Python twin from
    intp_diag_table.py, the table generated from the DBC. Both are pure
    stdlib code; the twin comes from the pinned shared checkout, loaded on
    the first diag_frames() call through diag_table.packer(), which checks
    the checkout against the pin (git) once
  * integer arithmetic only, in fixed units (mV, centi-amps, ms)
  * no allocation in the steady-state path beyond the small output list
  * no wall-clock reads -- time arrives as a parameter

Board topology
--------------
    A123 BMS ---+                                    +--- Bel charger
    VCU/HCU ----+--[ vehicle port ]== CORE ==[ charger port ]

The core sees every frame on both ports and returns the frames to forward. In
the normal case that is the input frame, unmodified, sent to the other side.

What it does
------------
Specified in projects/vtrux/notes/charge-interposer-spec.md, the source of
truth. In one line: when the VCU commands Low Power with the evap flag up and
the pack at or above the ceiling SoC, the core keeps the charge going under
the BMS's own permission, and goes transparent again once that permission
collapses -- the VCU's hold then reaches the charger exactly as it does at a
normal top of charge; every VCU stop and every BMS or charger fault is obeyed.
Section numbers in comments below refer to that spec. The core never
originates a frame on the charger side.
"""

# ---------------------------------------------------------------------------
# constants
# ---------------------------------------------------------------------------

CMD_ID = 0x18EFC000

BMS_STATUS = 0x410      # soc, ibat, epo, alarm, hvil, chg_done, mainc_stat
BMS_LIMITS = 0x420      # chg_max, dis_max, cell over/under-volt
BMS_DATA1 = 0x430       # cell vmax / vmin / tmax / tmin
BMS_DATA2 = 0x440       # mainc_stat (4-bit), balancing

# The BMS messages the core reads, in the order tick() tests them for
# staleness (spec 6, B-6). Both cores must walk them in this order so that a
# tick where several are stale at once picks the same one to report.
BMS_IDS = (BMS_STATUS, BMS_LIMITS, BMS_DATA1, BMS_DATA2)
VCM_EVAP = 0x649        # VCM evap-purge control: vcm_evap_active (spec 3)
CHG_STATUS = 0x18FFD4C0     # BINV_status, multiplexed
CHG_HV_STATUS = 0x18FFD7C0  # BELINV_hvBatteryAndCharger: pack V/I, AC V/I
CHG_INFO = 0x18FFD9C0       # BELINV_chargeInfo: maxAvailableChargingCurrent
CHG_PILOT = 0x18FFD8C0      # BELINV_chargePilotOnlineTime (spec 3, A3)
# The Bel unit's J1939 source address, which is the low byte of every frame
# it sends. Spec 2.3 tests the SOURCE ADDRESS and not a list of known ids,
# so a frame of the charger's that this core does not read still counts as
# the charger being there.
CHG_SA = 0xC0

TO_VEHICLE = 0
TO_CHARGER = 1

# Diagnostics (spec 8; layout in notes/artifacts/interposer-firmware/
# interposer_diag_schema.md, decode DBC vtrux-interposer-diag.dbc). All of it
# goes to the VEHICLE side only.
DIAG_SA = 0xE1                 # J1939 source address for mirror frames; unused
                               # on this truck (in use: 00 20 40 47 B3 C0 FE)
DIAG_STATUS_ID = 0x7F4
DIAG_OBSERVED_ID = 0x7F5
DIAG_COUNTERS_ID = 0x7F6
DIAG_BUILD_ID = 0x7F7
# On-wire schema (spec 8.2). The decoder's guard: a DBC built for another
# version flags the mismatch rather than trusting the fields.
#   2  0x7F5 B7 = the VCU's mode in the low nibble, the evap flag in bit 7
#   3  0x7F5 B7 bit 6 = "charger silent while expected" (spec 2.2), and
#      0x7F6 B7 counts transmit failures toward the charger ONLY while the
#      VCU's flow bit is 1. The byte is in the same place and means a
#      different quantity, which is exactly what this guard is for.
#   4  state 6 = HOLD (spec 5.2), and 0x7F4 B5 carries our commanded
#      current in it, the hold setpoint.
#   5  the hand-kept firmware version retired (spec 8.2, user 2026-11-23):
#      0x7F4 B1 and 0x7F7 B4-B5 are reserved and sent 0, and the four
#      frames are packed by shared/diag's twin from intp_diag_table.py,
#      generated from the DBC. diag_frames() refuses a table whose
#      DiagSchemaVersion is not this value.
DIAG_SCHEMA_VER = 5
# THE 0x7F6 B7 COUNTER IS NOT MODELLED HERE. `diag_frames(tx_fail=...)`
# takes it from whatever moves the frames. On the board that is main.cpp,
# which sums the charger port's three disjoint tallies -- queue full,
# controller failure, and a frame discarded by the 100 ms age-out without
# ever being loaded -- while the flow bit is 1, the age-out included (spec
# 2.2, user 2026-10-13). This core has no transmit queue, so
# interposer_sim.py passes 0 and the byte reads 0 in every simulated run; a
# host that grows a queue owes the same sum.
# The hand-kept firmware version (DIAG_FW_VER, last value 9) is retired at
# schema 5 (spec 8.2, user 2026-11-23): the schema version is what a tool
# gates on, and the build id names the binary. Its history is the schema
# doc's version table, closed at 9.


def mirror_id(arb_id):
    """The 29-bit id with its source-address byte replaced by DIAG_SA."""
    return (arb_id & 0x1FFFFF00) | DIAG_SA

# states. 3 is reserved: it was RELEASING, the synthesised charger stop
# removed on 2026-09-19 (spec 5.2); the on-wire codes of the others are kept.
# 6 is HOLD, added 2026-10-08 with diag schema 4. It did NOT reuse 3: the
# code is on the wire, old captures and old DBCs carry it, and a reader that
# saw 3 mean two different things across two schema versions would decode
# the earlier ones as the later behaviour without any sign of it.
S_PASSTHROUGH = 0   # not charging (or not yet armed)
S_MONITOR = 1       # charging, watching for the VCU's Low Power command
S_OVERRIDE = 2      # VCU holds at the evap ceiling; we are driving the charge
S_TERMINATED = 4    # the VCU's hold reaches the charger; latched for the session
S_SAFE = 5          # a trip fired; transparent forwarding, latched
S_HOLD = 6          # spec 5.2: released, and the page-01 setpoint is ours

STATE_NAMES = {0: "PASSTHROUGH", 1: "MONITOR", 2: "OVERRIDE",
               4: "TERMINATED", 5: "SAFE", 6: "HOLD"}

# Why a spec 4.1 repeat stopped, reported as the event's `c`. These mirror
# machine.cpp's RepeatEnd (machine.h), values included: the code goes in the
# event line, so the two cores must agree on the numbers and not merely on
# the order. APPENDED, NEVER INSERTED, for the reason machine.h gives --
# captured logs carry these codes, so renumbering silently re-reads every
# saved trace. The table is published in firmware/README.md, which is what
# makes a bare number satisfy spec 8.3's "the reason" (reviewer, 2026-10-13).
REPEAT_COMPLETE = 0     # all announced frames went out
REPEAT_SUPERSEDED = 1   # spec 4.1: the VCU's own page 00 ended it
REPEAT_RESET = 2        # the session was torn down mid-burst
REPEAT_REPLACED = 3     # a newer repeat took over mid-burst

# page 00 cmd_Mode. CONFIRMED by two independent methods -- the EPRI app binary's
# literal pool and log correlation on this vehicle. Mode 3 is a LOW POWER mode,
# NOT a completion state: the charger caps itself at ~6 A in it and then
# follows the VCU's setpoint down to a ~2.4 A hold that lasts until the handle
# is pulled; 3 -> 1 restarts it at full current (spec 4, 7).
MODE_EXPORT = 0
MODE_CHARGER = 1
MODE_STANDBY = 2
MODE_LOW_POWER = 3
MODE_INVALID = 4

CHG_STATE_CHARGING = 12

# bcm_mainc_stat (0x440, 4-bit) values that mean the main contactors are closed
# and power is flowing. MEASURED, not assumed: across the whole of
# vtrux_charge_M1 and vtruxchargeafterexportchargetest-80pctcv the steady value
# while charging is 12 (8681 and 9180 points respectively), reached through the
# documented precharge ladder 0 -> 2 -> 5 -> 7 -> 8 -> 9 and leaving via 14 at
# shutdown. projects/vtrux/README.md documents 11 as "normal running", which is the DRIVING
# steady state; charging sits at 12. Both are accepted here so the same check
# works either way.
MAINC_CLOSED = (11, 12)


class Config(object):
    """Thresholds. Units: mV, centi-amps (cA = 0.01 A), ms, half-percent."""

    __slots__ = ("vmax_full_mv", "soc_arm_half", "vmax_hard_mv",
                 "ilim_floor_ca", "ilim_floor_soc_half",
                 "learned_ilim_min_ca", "burst_frames", "burst_period_ms",
                 "arm_delay_ms", "full_debounce_ms", "chg_state_debounce_ms",
                 "bms_stale_ms", "chg_stale_ms", "chg_silence_ms",
                 "listen_only_ms", "override_max_ms",
                 "hold_step_ca", "hold_band_ca", "hold_step_min_ms",
                 "hold_vmax_down_mv", "hold_vmax_up_mv",
                 "revert_aux_pages", "mask_charger_telemetry", "diag_mirror")

    def __init__(self):
        # --- where WE release, when we are the one driving the charge -------
        # Spec 5.1 (user, 2026-10-10): the LEADER CELL reaching the truck's
        # own cut, held for full_debounce_ms. At all five tops of charge in
        # the corpus the VCU cut its setpoint with the leader at
        # 3584-3589 mV and commanded Low Power 60-82 s later.
        #
        # THIS REPLACED `chgmax_full_ca`, which was the release input from
        # 2026-09-19 to 2026-10-10, and the field is gone rather than left
        # unused: `hard-ceiling-failsafe` disables the release with
        # `--chgmax-full-a -1`, and a retired field still accepting that
        # value would have left the scenario disabling nothing while still
        # passing. The release was keyed on chg_max because the two captures
        # then in hand showed it at 2.75 A and 0 A at the cut; with five it
        # is clear that chg_max follows the BMS's SoC, reaching 0 A at SoC
        # 100 % with the leader anywhere in 3.37-3.49 V, and the leader is
        # what the truck ends on (artifacts/vcu_top_of_charge_summary.txt,
        # artifacts/partstruck_top_of_charge_p2.txt).
        #
        # The old comment here said "vmax is NOT a release trigger: under
        # real imbalance the BMS pins the leaders at 3593 mV while still
        # permitting 2.8 A, and a vmax threshold never fires". The
        # observation stands and is now an argument FOR this trigger: a
        # threshold at 3585 mV fires there, where one keyed on the
        # permission waits for a collapse the BMS is in no hurry to make.
        # The bench case it came from, evap-override-imbalanced, is the one
        # that stalled.
        self.vmax_full_mv = 3585

        # --- the override gate (spec 3) --------------------------------------
        # A Low Power command is the evap ceiling only with the VCM's evap
        # flag set AND the BMS SoC at or above this (78 %, in bcm_soc's
        # half-percent counts). Observed ceilings: SoC 80.0, 80.0, 83.0 %.
        # Nothing about cell voltage or the BMS's permission takes part.
        self.soc_arm_half = 156

        # --- hard safety ---------------------------------------------------
        self.vmax_hard_mv = 3610             # no debounce, trips immediately

        # --- the override command's floor (spec 4, user 2026-10-10) ---------
        # Near the top the BMS walks chg_max down on its own SoC, not on the
        # leader: to 3.0 A at SoC 99.46-99.64 % and 0 A at SoC 100 %, with
        # the leader at 3.36-3.49 V. Following it alone STALLS -- at about
        # 3 A the charger delivers no more than the parts truck's loads take,
        # so SoC, and with it chg_max, stops moving short of any release
        # (P3 smoke, 2026-10-10). The truck's own VCU does not follow it
        # either: it tapers with the leader to a floor of 6.10-6.15 A at
        # 3.495 V and holds that until its cut at 3.585 V, with chg_max
        # already at 0 A.
        #
        # OURS IS THE LOWEST THE MAIN TRUCK HELD, 6.10 A on
        # vtrux_20260503_192242 (user, 2026-10-10), not the middle of that
        # range: at 6.10 A the floor is at or below the VCU's own setpoint
        # at every leader voltage, so goal 2 -- never trip a protection --
        # holds exactly rather than within 0.05 A. The parts truck's own
        # floor is higher still, 6.65 A.
        #
        # It applies ONLY from 98 % SoC up. Below that the BMS's permission
        # is still obeyed in full -- a cold or hot pack's especially, which
        # is the case the gate exists for. There is no taper and no
        # controller of ours.
        self.ilim_floor_ca = 610             # 6.10 A
        self.ilim_floor_soc_half = 196       # 98.0 %

        # --- the VCU's learned CC command (spec 4) --------------------------
        # A page-01 setpoint counts as the VCU's CC command only from here
        # up: its real CC commands are 9.7-19.8 A, its hold setpoints are
        # 0-2.9 A (the 0/2.9 A dither, or 0 A at an above-ceiling start).
        # Without this, a 0.25 A hold setpoint was learned as "the CC
        # command" and capped the override at 0.2 A (bench, 2026-09-19).
        self.learned_ilim_min_ca = 500       # 5.00 A

        # --- repeating the VCU's standing page-00 command (spec 4.1) --------
        # The VCU sends page 00 only on change. Its bursts at a new command
        # with the flow bit on are 55 to 64 frames at 50 ms
        # (page00_burst_cadence.txt). When the core changes its rewriting
        # state between bursts it repeats the VCU's standing command in the
        # same shape: 60 frames (20 until 2026-12-28, user).
        self.burst_frames = 60
        self.burst_period_ms = 50

        # The VCU's startup transient: in every session that had one, Low
        # Power arrived 2-3 s after the first CHARGER command and lasted
        # 63-72 s before the VCU went back to CHARGER by itself
        # (evap_gate_evidence.txt). Never override before the charge has been
        # established this long, so the transient is never touched; a hold
        # that is still there afterwards is decided then (spec 3).
        self.arm_delay_ms = 75000

        self.full_debounce_ms = 1000

        # --- the hold after the release (spec 5.2, user 2026-10-08) --------
        # The setpoint follows the vehicle's loads the way the truck's own
        # full-charge hold does (vcu_hold_character.txt, nine holds at
        # 100 %): 0.1 A steps, no faster than one per 0.28 s, which puts
        # a step on each of the VCU's page-01 frames -- the truck's own
        # fastest step cadence.
        #
        # THE GATE IS 0.28 s AND THE FRAMES COME AT 0.300 s, and the 20 ms
        # of margin is the whole point of the figure. Page 01's median gap
        # on the truck is 0.300 s and 98.8 % of 963,253 gaps are 0.28 s or
        # more (artifacts/vcu_page01_gaps.txt), so a gate of a full 0.3 s
        # skips every frame that arrives a little early and steps on every
        # SECOND frame instead, 0.6 s apart. That is what P3 clause 1 caught
        # at 1x: 24 frames above the permission, up to 0.425 A over (spec
        # 5.2, user, 2026-10-13).
        #
        # THE BAND IS WHAT STOPS IT OSCILLATING. Stepping down above the
        # permission and up below it, with nothing in between, would step on
        # every frame forever: ibat is never exactly chg_max. Holding while
        # ibat is within 0.25 A below the permission gives the loop somewhere
        # to rest, and 0.25 A is 2.5 steps, so a step cannot cross the band
        # and reverse.
        self.hold_step_ca = 10               # 0.1 A per step
        self.hold_band_ca = 25               # hold while within 0.25 A below
        self.hold_step_min_ms = 280          # at most one step per 0.28 s

        # Spec 5.2 (user, 2026-10-10): the hold's own cell limits, for a
        # release by a high cell with chg_max still above 0 A, where the
        # pack-current rule alone would charge the leader into the 3610 mV
        # trip. The truck's own holds sit at 3593-3598 mV with chg_max at
        # 0 A, where the pack-current rule governs -- so the up limit is
        # deliberately ABOVE those holds and the down limit above the up,
        # leaving a 5 mV band in which neither cell rule speaks and ibat
        # decides, exactly as it did before this was added.
        self.hold_vmax_down_mv = 3600
        self.hold_vmax_up_mv = 3595

        # The charger dips out of state 12 for a single frame during normal
        # operation -- measured on vtruxchargeafterexportchargetest-80pctcv,
        # where BELINV_state shows 12 -> 15 -> 12 blips of 0.00 s duration, one
        # of them at the 80 % cutover itself, inside two runs of state 12
        # lasting 7336 s and 1868 s. A real fault latches in 15; these do not.
        # Trip only once the charger has been out of state 12 this long.
        # Raised 2000 -> 5000 on 2026-09-30 (spec 6, A8a): across 71 sessions
        # the charger left 12 and came back 61 times with the charge going
        # on, never for longer than 1.2 s, while every departure over 2 s was
        # a session ending or a restart minutes later.
        self.chg_state_debounce_ms = 5000

        self.bms_stale_ms = 500
        self.chg_stale_ms = 500

        # Spec 6.1: no charger status frame for this long is a session
        # boundary -- the Bel unit has gone offline. It resets everything
        # EXCEPT SAFE, because the 500 ms staleness row above has already
        # tripped on the same silence and the latch silence set must not be
        # undone by that silence continuing.
        #
        # 20 s rests on an asymmetry, not on a measured maximum: a larger
        # value only delays recognising a session that has already ended,
        # while a smaller one risks resetting inside a live one. In fully
        # captured charges the 100 ms status frame never went quiet for 2 s
        # (artifacts/interposer-firmware/charger_silence_gaps.txt).
        self.chg_silence_ms = 20000

        # Spec 2.3 (user, 2026-10-13): no charger frame for this long and
        # the vehicle port goes back to listen-only.
        #
        # THREE CHARGER TIMERS NOW SIT TOGETHER AND THEY ARE NOT THE SAME
        # THING. 500 ms without a status frame trips the core
        # (chg_stale_ms); 20 s ends the session (chg_silence_ms); this one
        # takes the vehicle port off the segment. It is deliberately
        # between them, so a session that ends always ends through section
        # 6 first and this fallback is never what reports a charger
        # failure.
        #
        # It also cannot fire inside a live charge, which the measurement
        # recorded for chg_silence_ms above already settles: the 100 ms
        # status frame never went quiet for 2 s in any fully captured
        # charge (artifacts/interposer-firmware/charger_silence_gaps.txt),
        # and that frame is one of the frames this timer watches.
        self.listen_only_ms = 2000
        self.override_max_ms = 6 * 3600 * 1000   # spec 6: 6 hours

        # Spec 4: hold pages 03.02 / 03.07 at their charging-time values
        # while overriding, so the charger sees a self-consistent picture.
        #
        # Decided, not assumed (review A6, 2026-09-30). 03.00 is forwarded
        # untouched -- it goes to 1 about 3 s after a session's first Low
        # Power and stays there until the handle pull, and the truck itself
        # has run mode CHARGER at full current with 03.00 = 1 twice: after
        # the startup transient of `charging45`, and through the whole
        # 6,582 s charge of `vtrux_partstruck_charge`. Holding 03.02 / 03.07
        # while forwarding 03.00 therefore hands the charger a picture it has
        # already seen in real charges at full current.
        #
        # One difference remains and is accepted: at a real top of charge
        # 03.02 / 03.07 flip to their "complete" values minutes to hours
        # after the Low Power (+256 s on `vtrux_charge_M1`, +5,705 s on
        # `vtrux_partstruck_charge`, +3 s at the evap ceiling), whereas at
        # our release the charger receives them together with it. The trigger
        # for the flip is not identified, so the delay is not reproduced.
        # Whether the charger reads these pages at all is still unknown
        # (spec 10); the point is that what it gets is a state the truck
        # itself produces.
        self.revert_aux_pages = True
        # STEALTH: additionally rewrite charger->vehicle current/state so the
        # VCU believes the charge stopped. Off by default -- only enable if the
        # bench shows the VCU misbehaves when it sees current after its cutoff.
        self.mask_charger_telemetry = False
        # Spec 8.1: rebroadcast every frame we modify on the vehicle side
        # under DIAG_SA, so a log shows what the charger got.
        self.diag_mirror = True


# ---------------------------------------------------------------------------
# frame field extraction -- hand-rolled to match the DBC bit layouts exactly.
# Cross-checked against cantools over random payloads by test_signals.py; that
# test is the reason it is safe to hand-roll here instead of decoding.
# ---------------------------------------------------------------------------

def vmax_mv(d):
    """0x430 bcm_cell_vmax: 4|13@0+, 1 mV/count."""
    return ((d[0] & 0x1F) << 8) | d[1]


def vmin_mv(d):
    """0x430 bcm_cell_vmin: 20|13@0+, 1 mV/count."""
    return ((d[2] & 0x1F) << 8) | d[3]


def tmax_ddegc(d):
    """0x430 bcm_cell_tmax: 32|8@1+, 0.5 degC/count, offset -40."""
    return d[4] * 5 - 400


def tmin_ddegc(d):
    """0x430 bcm_cell_tmin: 40|8@1+, 0.5 degC/count, offset -40."""
    return d[5] * 5 - 400


def chg_max_ca(d):
    """0x420 bcm_chg_max: 11|12@0+, 0.25 A/count -> centi-amps."""
    return (((d[1] & 0x0F) << 8) | d[2]) * 25


def cell_overvolt(d):
    """0x420 bcm_cell_overvolt: bit 55."""
    return (d[6] >> 7) & 1


def cell_undervolt(d):
    """0x420 bcm_cell_undervolt: bit 54."""
    return (d[6] >> 6) & 1


def soc_half_pct(d):
    """0x410 bcm_soc: 24|8@1+, 0.5 %/count. Returned in half-percent counts."""
    return d[3]


def ibat_ca(d):
    """0x410 bcm_ibat: 39|16@0+, 0.025 A/count, offset -1000 -> centi-amps.

    Positive while charging.
    """
    return ((d[4] << 8) | d[5]) * 25 // 10 - 100000


def bms_epo(d):
    return (d[0] >> 1) & 1


def bms_hvil_mon(d):
    return (d[0] >> 3) & 1


def bms_alarm(d):
    """0x410 bcm_alarm: 14|2@1+ -> 0 NONE, 1 TYPE1, 2 TYPE2, 3 TYPE3."""
    return (d[1] >> 6) & 3


def bms_chg_done(d):
    return (d[6] >> 4) & 1


def mainc_stat_4(d):
    """0x440 bcm_mainc_stat: 2|4@1+. 11 = normal running."""
    return (d[0] >> 2) & 0x0F


def evap_active(d):
    """0x649 vcm_evap_active: 39|1@1+ (B4 bit 7). 1 = purge pending or purging.

    Broadcast and set for the whole of every 80 % ceiling charge, 0 in every
    other charge session (evap_gate_evidence.txt, 19 Low Power commands).
    """
    return (d[4] >> 7) & 1


def max_avail_ca(d):
    """0x18FFD9C0 BELINV_maxAvailableChargingCurrent: 0|16@1-, 0.05 A/count.

    The charger's own pilot-derived DC current ceiling. The charger owns the
    J1772 inlet and measures the pilot itself (it broadcasts pilotDuty on
    0x18FFD8C0), so this is the authoritative EVSE limit on the bus.
    """
    v = (d[1] << 8) | d[0]
    if v & 0x8000:
        v -= 1 << 16
    return v * 5


def pilot_online_min(d):
    """0x18FFD8C0 BELINV_chargePilotOnlineTime: 40|24@1+, MINUTES (spec 3).

    Reads 0 when the Bel unit's frames begin, counts minutes of pilot, and
    returns to 0 at every handle pull. Layout is single-source
    (`BelInverter-v2.dbc`); the 72-session behavioural evidence was decoded
    through that layout, so it is consistent with it rather than an
    independent confirmation of it.
    """
    return d[5] | (d[6] << 8) | (d[7] << 16)


def chg_mux(d):
    return d[0]


def chg_state(d):
    """0x18FFD4C0 mux 0: BELINV_state at 40|8@1+."""
    return d[5]


def chg_vehicle_connected(d):
    """0x18FFD4C0 mux 0: BELINV_vehicleConnected at 12|1@1+ -> d[1] bit 4."""
    return (d[1] >> 4) & 1


def chg_fault_bits(d):
    """0x18FFD4C0 mux 3 -> (inverterFault, buckBoostFault, hvOverVolt, overTemp)."""
    return (d[2] & 1, (d[2] >> 1) & 1, (d[1] >> 4) & 1, (d[1] >> 6) & 1)


# --- 0x18EFC000 pages ------------------------------------------------------

def page_key(d):
    return (0x03, d[1]) if d[0] == 0x03 else (d[0],)


def master_mode(d):
    return d[2]


def master_flow(d):
    return d[1]


def enc_master(flow, mode):
    return bytes((0x00, flow & 0xFF, mode & 0xFF, 0, 0, 0, 0, 0))


def setpoint_ilim_counts(d):
    return (d[4] << 8) | d[3]


def enc_setpoint_ilim(d, ilim_counts):
    """Rewrite page 01's Ilim, leaving Vlim exactly as the VCU sent it."""
    i = ilim_counts
    if i < 0:
        i = 0
    elif i > 0xFFFF:
        i = 0xFFFF
    return bytes((d[0], d[1], d[2], i & 0xFF, (i >> 8) & 0xFF, d[5], d[6], d[7]))


CONST_03_02_CHARGING = bytes((0x03, 0x02, 0x00, 0x00, 0, 0, 0, 0))
CONST_03_07_CHARGING = bytes((0x03, 0x07, 0x02, 0x64, 0x04, 0x32, 0, 0))


# ---------------------------------------------------------------------------
# the core
# ---------------------------------------------------------------------------

class Event(tuple):
    """One bench event line: `(t_ms, state, text)` plus the board's a/b/c.

    WHY A TUPLE SUBCLASS AND NOT A FOURTH ELEMENT (reviewer's ruling (ii),
    2026-10-13). The board's event line is spec 8.3's `[t] STATE event a= b=
    c=`, with the values in the fields and the name fixed text, and the model
    now carries the same structure so the two cores can be compared field by
    field. Every existing reader of `core.events` unpacks or indexes three
    elements -- `interposer_sim.py` does `t_ms, state, text = ev` -- so this
    stays a THREE-element tuple and carries the fields as attributes. A
    6-tuple would have broken those readers; two parallel lists would have
    been free to drift, which is the defect this change exists to close.

    `a`/`b`/`c` default to 0, as they do on the board, so an event with
    nothing to report reads the same on both sides.
    """

    # No __slots__ here: a tuple subclass cannot have a non-empty one
    # ("nonempty __slots__ not supported for subtype of 'tuple'"), because
    # the instance layout is fixed by the tuple. The attributes live in a
    # per-instance dict, which costs memory the model can afford and the
    # board does not share -- machine.cpp's event is three int32 fields.

    def __new__(cls, t_ms, state, text, a=0, b=0, c=0):
        ev = tuple.__new__(cls, (t_ms, state, text))
        ev.a = a
        ev.b = b
        ev.c = c
        return ev

    def fields(self):
        """The three field values, for a core-against-core comparison."""
        return (self.a, self.b, self.c)


class InterposerCore(object):

    def __init__(self, cfg=None, now_ms=0):
        self.cfg = cfg or Config()
        self.state = S_PASSTHROUGH
        self.trip_reason = None
        self.events = []              # (t_ms, state, text) -- bench diagnostics

        # spec 6.1's boundary collapse, held OFF self.events so the port can
        # hold it off its own buffer; see _session_boundary. (why, a, b) of
        # the last boundary LOGGED, or None once anything else is logged.
        self._last_boundary = None
        # the mirror of machine.cpp's boundaryLogs(): boundary lines logged,
        # which a collapsed run adds 1 to and not 20.
        self.boundary_logs = 0

        # latest BMS / charger / VCM view
        self.vmax = 0
        self.vmin = 0
        self.tmax = 0
        self.tmin = 0
        self.chg_max = 0
        self.soc_half = 0
        self.chg_state = 0
        self.ibat = 0
        # spec 5.2: the hold setpoint in centi-amps, None unless in HOLD,
        # and the time of its last step. Both reset by a session boundary.
        self.hold_ca = None
        self.t_hold_step = None
        self.mainc_closed = False
        self.chg_bad_since = None
        self.max_avail = -1          # charger's pilot-derived cap, cA (-1 = unseen)
        self.have_bms = False
        self.chg_seen_charging = False   # charger has reached state 12 this session
        self.evap = 0                # vcm_evap_active, 0 until 0x649 is seen

        # freshness. Spec 6 (B-6): each BMS message the core reads is timed
        # SEPARATELY. A single timer refreshed by any BMS frame let the core
        # keep commanding 16 A on a permission frame 60 s old, with the
        # 3610 mV backstop blind, because 0x410 and 0x440 kept arriving
        # (review probe P5). Keyed by arbitration id; absent = never seen.
        self.t_bms = {}
        self.t_chg = None
        # Spec 2.3 (user, 2026-10-13): the vehicle port is in listen-only
        # while the charger is silent, and the core owns the decision --
        # both halves of the rule are frames and a clock, which is what
        # this class already has. The caller applies the mode to its port.
        #
        # True at power-up. The one round of 8.2 status frames the spec
        # asks for at power-up is the CALLER's, not the core's: it happens
        # once, before any frame has been seen, and the core has nothing to
        # say about when a board boots.
        #
        # NOT CLEARED BY A SESSION BOUNDARY, deliberately. The mode is
        # about whether the charger segment is alive, not about whether a
        # session is running -- and by the time 6.1's silence boundary
        # fires at 20 s this has been back in listen-only for 18 s.
        self.listen_only = True
        # Any extended frame with source address 0xC0, which is a wider
        # test than t_chg above: that one is the mux-0 status frame alone.
        self.t_chg_frame = None
        self.t_enter = now_ms
        self.t_full_since = None

        # learned from the VCU while it was charging normally
        self.learned_ilim = 0
        self.vcu_mode = MODE_EXPORT
        self.vcu_flow = 0

        # spec 3: the decision is re-evaluated on every Low Power frame while
        # armed; this remembers the last reason we were still waiting so the
        # log carries it once, not at 3 Hz.
        self._wait_reason = None

        # spec 4.1: the repeat of the VCU's standing page-00 command, emitted
        # by tick() at burst_period_ms; any page-00 frame from the VCU ends it.
        self._burst_left = 0
        self._burst_sent = 0
        self._burst_next_ms = 0
        self._burst_frame = None

        # spec 3 (A3): the Bel unit's pilot timer, in minutes. The FIRST
        # value read after power-up decides whether we may join the session
        # at all; a backwards step afterwards is a session boundary (6.1).
        self.pilot_min = None
        self.pilot_seen = False
        self.boot_locked = False

        # spec 6: BELINV_vehicleConnected, for the 1 -> 0 edge at a handle
        # pull. -1 = no mux-0 frame seen yet, so the first one cannot be an
        # edge however its byte 1 happens to read.
        self.chg_veh_conn = -1

        self.stats = {"fwd_v2c": 0, "fwd_c2v": 0, "modified": 0, "synth": 0}
        # Spec 8.2, schema 5: every diag_frames() misfit (a value that did
        # not fit its signal, sent as 0), and a frame the table could not
        # pack counted as 1. Every value is bounded where it comes from, so
        # this stays 0; anything else is a defect. main.cpp's
        # intpDiagMisfits() is the board's (reviewer, 2026-11-23).
        self.diag_misfits = 0

    # -- helpers ------------------------------------------------------------
    MAX_EVENTS = 500

    def _log(self, t_ms, text, a=0, b=0, c=0):
        # `text` is the event NAME and carries no values: machine.cpp's
        # eventName() returns a fixed string and cannot interpolate, so a
        # value in the prose here is a value the port can never match. The
        # values go in a/b/c, in the board's order and the board's units.
        #
        # Any event ends a contiguous run of boundary lines, and this happens
        # BEFORE the MAX_EVENTS guard: the edge must not depend on whether
        # the buffer had room, exactly as it must not depend on whether a
        # consumer emptied it. _session_boundary sets it back after its own
        # _log call. machine.cpp:log() does the same, in the same order.
        self._last_boundary = None
        if len(self.events) < self.MAX_EVENTS:
            self.events.append(
                Event(t_ms, STATE_NAMES[self.state], text, a, b, c))

    def clear_events(self):
        """Mirror of machine.cpp's clearEvents().

        The reference does not need it -- nothing here consumes the buffer --
        but the PORT's caller does: main.cpp's reportEvents() prints the
        buffer and empties it every pass. That asymmetry is what hid the
        boundary-collapse defect of 2026-10-14 for as long as it did, because
        the reference always had history where the board never did. Having
        the mirror means a test can put the reference in the board's
        condition instead of trusting that the two agree in it.
        """
        self.events = []

    def _goto(self, t_ms, state, why, a=0, b=0, c=0):
        if state == self.state:
            return
        self.state = state
        self.t_enter = t_ms
        self._wait_reason = None
        self._log(t_ms, why, a, b, c)

    def _remember_boundary(self, why, a, b):
        """Called wherever a boundary line is actually logged, by either
        branch of _session_boundary. machine.h's rememberBoundary() is the
        same three lines."""
        self._last_boundary = (why, a, b)
        self.boundary_logs += 1

    def _active(self):
        """Armed and answerable: the states where section 6 can trip.

        HOLD IS ACTIVE (spec 5.2, 2026-10-08): "The trips of section 6 apply
        throughout, including 0x410 staleness, since the hold reads bcm_ibat
        from it." The flow-drop and plug-out rows of the section 6 table name
        HOLD too, and both of those gate on this. TERMINATED and SAFE are not
        active -- the core is a wire in both, and half the trip conditions are
        ordinary teardown traffic.
        """
        return self.state in (S_MONITOR, S_OVERRIDE, S_HOLD)

    def _trip(self, t_ms, reason, b=0):
        """Bail to transparent forwarding and latch SAFE (spec 6).

        A trip is the same action as a release: we stop rewriting, and if we
        were overriding we repeat the VCU's standing command to the charger
        (spec 4.1) -- its Low Power hold, the truck's normal state at full.
        Out of HOLD nothing is repeated, and that is spec 6 in as many words:
        "the page-01 rewrite stopped at once if we were holding (5.2; page 00
        is already the VCU's, so nothing is repeated)". The charger is
        already in Low Power because the release put it there.

        Only meaningful while we are armed. Outside MONITOR/OVERRIDE/HOLD we
        are already a wire, and half of these conditions are NORMAL off-charge
        traffic -- EPO and the alarm bits fire during every ordinary charge
        shutdown, and HVIL is open before precharge. Tripping on those merely
        fills the log and latches SAFE before the session even starts. Callers
        must gate on _active(); this is the backstop.

        There is no teardown window (spec 6, changed 2026-09-30). A flow drop
        ends the override and leaves the core transparent, so the handle-pull
        signals that follow it are seen from TERMINATED, where _active() is
        already false and nothing can trip. Suppression is unnecessary once
        the state is right, and a suppression window that swallowed the
        3610 mV ceiling and staleness alongside the close-out signals was the
        defect this replaced (review P2).
        """
        out = []
        if not self._active():
            return out
        self.trip_reason = reason
        was_override = self.state == S_OVERRIDE
        # a= is the trip code the board reports, derived from the text the
        # model keeps as its canonical form; b= is the stale BMS identifier
        # and 0 everywhere else, which mirrors machine.cpp:1017 being the
        # only call site that passes it. The reason text itself stays in
        # self.trip_reason: it is state, and trip_reason_code() reads it.
        self._goto(t_ms, S_SAFE, "TRIP", self.trip_reason_code(), b)
        if was_override:
            self._repeat_master(t_ms, self.vcu_mode)
            self._emit_repeat(t_ms, out)
        return out

    def _session_boundary(self, t_ms, why, clear_safe, forget_pilot=False,
                          a=0, b=0, c=0):
        """Spec 6.1: reset everything this session learned.

        ONE path, used by all three boundaries, because the defect this
        replaced was the STAND_BY path clearing only some of it. The core
        cleared its session state only on STAND_BY/EXPORT, and 11 of the 49
        terminations in the survey do not end on STAND_BY -- so SAFE stayed
        latched into the next session and `chg_seen_charging` carried over,
        letting the next session arm before its own charger reached 12. The
        realistic case is a charge that fails at one handle and is moved to
        another: the second must start afresh.

        `clear_safe` is False for the charger-silence boundary alone: silence
        trips the core at 500 ms, and the same silence continuing must not
        undo the latch it set.

        `forget_pilot` is True for that same boundary and no other, and it
        is a SEPARATE flag rather than `not clear_safe` on purpose. The
        two say different things -- one is about the latch, one about the
        pilot timer -- and they coincide today only because the
        charger-silence boundary is the only one needing either. A fourth
        boundary wanting one and not the other would otherwise inherit the
        wrong behaviour silently.
        """
        if clear_safe:
            self.trip_reason = None
        # A boundary that does not move the state must still SAY so. The
        # earlier form logged only through _goto, so a clear_safe boundary
        # arriving in PASSTHROUGH -- which is the ordinary case for the pilot
        # timer, because the handle pull has already ended the session by the
        # time the timer returns to 0 -- reset chg_seen_charging, boot_locked,
        # max_avail and learned_ilim and left no trace of having done it.
        # Spec 6.1's most consequential boundary was the one you could not see.
        if self.state != S_PASSTHROUGH and (clear_safe
                                            or self.state != S_SAFE):
            self._goto(t_ms, S_PASSTHROUGH, why, a, b, c)
            self._remember_boundary(why, a, b)
        elif self._last_boundary != (why, a, b):
            # Collapse a contiguous run of the same boundary to one line.
            # The reset below stays level-triggered and fires on every frame,
            # because `_maybe_arm` does not look at the VCU's mode: it is the
            # repeated clearing of chg_seen_charging and mainc_closed that
            # stops the core arming while the VCU is commanding STAND_BY.
            # Only the LOG is an edge. The VCU sends its STAND_BY as a
            # 20-frame burst, so without this one session end reads as twenty.
            #
            # OFF THE EVENT BUFFER since 2026-10-14. This read
            # self.events[-1] and the port read its own events_[event_n_ - 1],
            # which on the board is always empty because reportEvents()
            # clears it every pass -- so the port printed all twenty. Two
            # changes, not one: the test is a member now, and it compares
            # (why, a, b) where this side compared the NAME alone. The port
            # always compared code, a and b, so a run of same-named
            # boundaries carrying different values collapsed here and did not
            # there. No trace in the corpus shows that case -- the
            # differential would have failed if one did -- so this picks the
            # port's reading, as the more discriminating of the two, and the
            # reviewer has been told it was a choice and not a given.
            self._log(t_ms, why, a, b, c)
            self._remember_boundary(why, a, b)

        self.t_full_since = None
        self.learned_ilim = 0
        # spec 6.1: a boundary resets "the HOLD or TERMINATED state" and
        # everything the session learned, so the hold setpoint goes too --
        # it is the most session-specific number the core holds, and a
        # second charge inheriting the first one's setpoint would command
        # the previous pack state.
        self.hold_ca = None
        self.t_hold_step = None
        self.chg_seen_charging = False
        self.mainc_closed = False
        self.chg_bad_since = None
        self.max_avail = -1
        self._wait_reason = None
        if self._burst_left > 0:
            self._end_repeat(t_ms, REPEAT_RESET)
        self._burst_left = 0
        self.boot_locked = False
        if forget_pilot:
            # Spec 6.1: "The charger-silence boundary also forgets the
            # last pilot-timer reading. The first reading after the
            # silence is not compared with the last one before it, so a
            # timer that comes back lower is not a step-back and does not
            # clear SAFE."
            #
            # Without this the core trips on the silence, the Bel unit
            # restarts with the handle still in, its timer resumes from a
            # lower minute count, and that reads as a replug and clears
            # the latch the silence set -- the exact outcome the 20 s row
            # above exists to prevent.
            #
            # `pilot_seen` is deliberately NOT reset. It gates arming
            # (spec 3, A3), not the comparison; clearing it would stop the
            # core re-arming until a new pilot frame arrived, which 6.1
            # does not ask for.
            self.pilot_min = None

    def _repeat_master(self, t_ms, mode):
        """Spec 4.1: repeat the VCU's standing page-00 command toward the
        charger, rewritten as the new state requires, in the VCU's own burst
        shape. tick() emits it; the flow bit is the VCU's own.

        Spec 4.1, 2026-10-05: "A repeat that starts while another is still
        being sent replaces it: the earlier one stops there, the frames it
        already sent stand, and only the new command continues." The end
        is logged BEFORE the new REPEAT line and before _burst_sent is
        cleared, so the pair reads in event order and carries the count
        that actually went. Mirrors machine.cpp's REPEAT_REPLACED.
        """
        if self._burst_left > 0:
            self._end_repeat(t_ms, REPEAT_REPLACED)
        self._burst_frame = enc_master(self.vcu_flow, mode)
        self._burst_left = self.cfg.burst_frames
        self._burst_sent = 0
        self._burst_next_ms = t_ms
        self._log(t_ms, "REPEAT: the VCU's standing page-00 command to the "
                        "charger",
                  self.vcu_flow, mode, self.cfg.burst_frames)

    def _emit_repeat(self, t_ms, out):
        cfg = self.cfg
        while self._burst_left > 0 and t_ms >= self._burst_next_ms:
            out.append((TO_CHARGER, CMD_ID, True, self._burst_frame))
            if cfg.diag_mirror:
                out.append((TO_VEHICLE, mirror_id(CMD_ID), True, self._burst_frame))
            self.stats["synth"] += 1
            self._burst_sent += 1
            self._burst_left -= 1
            self._burst_next_ms += cfg.burst_period_ms
        # Report what WENT, not what was intended. EV_REPEAT announces the
        # burst before a frame has left; this says how it actually ended.
        # _emit_repeat is only called with _burst_left > 0, so this fires
        # exactly once per completed burst. Mirrors machine.cpp's
        # EV_REPEAT_END / REPEAT_COMPLETE.
        if self._burst_left == 0:
            self._end_repeat(t_ms, REPEAT_COMPLETE)

    def _end_repeat(self, t_ms, why):
        """Spec 4.1: how the repeat ended, with the count that actually went.

        Added 2026-10-05. The REPEAT line states an INTENTION -- it is
        logged before any frame leaves -- and on `fault-during-override` it
        announced 20 while 13, 19 and 7 went out on three different runs of
        the same code. A log line that is read as an accomplishment has to
        report one.
        """
        self._log(t_ms, "REPEAT ended",
                  self._burst_sent, self.cfg.burst_frames, why)

    def _chg_reading_fresh(self, t_ms):
        """Is `chg_state` what the charger says now, or the last thing it
        said before it went quiet?

        Spec 3 asks for the latest status, and `chg_state` is a level that
        nothing clears: a charger that reported 12 and then stopped sending
        leaves it reading 12 for ever. `_session_boundary` does not reset it
        either, and must not -- the diagnostics document 0x7F5 B5 as "last
        BELINV_state", so faking it back to 0 would make that byte lie. So
        without this gate a stale 12 would arm the NEXT session, which is
        the defect the boundary was written to stop `chg_seen_charging`
        causing, reintroduced by the fix for the one above.

        Same threshold as the staleness trip and the spec 2.2 silence flag,
        so the core has one notion of a current charger reading rather than
        three.
        """
        return (self.t_chg is not None
                and t_ms - self.t_chg <= self.cfg.chg_stale_ms)

    def _maybe_arm(self, t_ms):
        """Arm on an OBSERVED charge, never on the VCU's command alone.

        Two reasons this is keyed to observation rather than to `00 01 01`:

        * The command leads reality by a long way. In
          vtruxchargeafterexportchargetest-80pctcv the VCU commands CHARGE at
          t=79.6 s while the contactors are still open (bcm_mainc_stat = 0) and
          precharge has not run. Arming there means immediately tripping on a
          contactor state that is perfectly normal for that moment.
        * The command may never be seen at all. vtrux_charge_M1's capture starts
          at 76 % SoC, already charging, and its first page-00 frame is the
          low-power command at t=3077 s. A board powered up mid-session is in the
          position.

        Observed means the charger in state 12 with the contactors closed.
        NOT pack current: a charge that starts above the ceiling never shows
        a net charging current -- the 83 % start (spec 7) drained the pack at
        about 2.9 A through its whole hold because the Low Power output did
        not cover the aux load -- and it must still arm. (2.9 A since the
        spec's figure was remeasured on 2026-10-10; it read 2.7 A before.
        A larger drain only makes the point stronger.)

        And it means NOW, not earlier in the session (spec 3, user,
        2026-10-09) -- see the condition.
        """
        # Spec 3 (A3): do not arm before the first pilot value has been read.
        #
        # `boot_locked` alone was not enough and the ordering is the whole
        # point. 0x18FFD4C0 is 10 Hz and 0x18FFD8C0 is 1 Hz (measured 10:1 in
        # every session: 3000/300, 1648/165, 482/48, 517/52), so on the truck
        # the charge is routinely observable before the first pilot frame
        # arrives. Arming first left the core in MONITOR, and a later pilot
        # value of 5 set the flag but changed nothing -- the next Low Power
        # was overridden anyway. Waiting for `pilot_seen` makes the first
        # value decide before there is anything to decide about.
        #
        # The cost is that a charger which never sends 0x18FFD8C0 is never
        # overridden. That errs toward the truck's normal charging, and no
        # session in the corpus has status frames without pilot frames.
        # Spec 3 (user, 2026-10-09): "the charger's latest status is state
        # 12 and the contactors are closed now, not that it reached 12
        # earlier in the session; this applies equally to re-arming after a
        # TERMINATED or a hold ended by the VCU".
        #
        # `chg_seen_charging` alone is latched for the session, so re-arming
        # read a fact about the past. After a TERMINATED, or after a hold the
        # VCU ended with CHARGER and the flow bit on, the core re-armed on
        # the first BMS frame even with the charger mid-restart -- and if the
        # restart then outlasted the 5 s state-12 debounce, the core tripped
        # itself into SAFE over a charger that was coming back. The 83 %
        # start of spec 7 took 9.1 s.
        #
        # THE FLAG IS STILL IN THE CONDITION, and not as a leftover. The two
        # terms say different things and the core needs both:
        #
        #   chg_state == 12, fresh : the charger is charging NOW.
        #   chg_seen_charging      : no session boundary since the frame that
        #                            said so.
        #
        # Nothing clears `chg_state` -- 0x7F5 B5 is documented as the last
        # BELINV_state, so nothing may -- while a boundary clears the flag on
        # every frame of the VCU's burst. Dropping the flag therefore let a
        # teardown re-arm the core, which the level-triggered reset in
        # _session_boundary exists to prevent, and it is MEASURED: in
        # syn_above_ceiling_start the VCU commands STAND_BY at t=100000, the
        # charger's last 12 was t=99800 and it reports 11 from t=100100, and
        # the core armed into MONITOR on the 0x440 at t=100100 -- armed, with
        # section 6 live, in the middle of a teardown whose traffic A5 says
        # must not trip anything. charging45 and syn_balance_hold did the
        # same. Within a session the conjunction reduces to the ruling: the
        # frame that makes chg_state 12 sets the flag in the same branch.
        #
        # The flag's other two jobs are unchanged: the departure debounce in
        # on_charger_frame counts only a departure FROM charging, and STATUS
        # B4 bit 1 publishes it as the session-latched fact it is.
        if (self.state == S_PASSTHROUGH and self.chg_seen_charging
                and self.chg_state == CHG_STATE_CHARGING
                and self._chg_reading_fresh(t_ms)
                and self.mainc_closed and self.pilot_seen
                and not self.boot_locked):
            self._goto(t_ms, S_MONITOR, "charge established", self.ibat)

    def _is_genuinely_full(self):
        """Are WE done charging? Spec 5.1: the LEADER CELL has reached the
        truck's own cut.

        Only vmax, and the caller debounces it for full_debounce_ms, which is
        5.1's "continuously for 1 s". `chg_max` takes no part: it follows the
        BMS's SoC and reaches 0 A at SoC 100 % with the leader anywhere from
        3.37 to 3.49 V, so a pack with a high cell would charge on past the
        truck's cut waiting for it. Keyed on the leader, a high cell releases
        at a lower pack SoC and a low cell cannot hold the release back --
        the parts truck's low cell sat about 120 mV under the leader at its
        own cut. The 3610 mV hard trip remains the backstop.
        """
        return self.vmax >= self.cfg.vmax_full_mv

    def _evse_cap_ca(self):
        """The EVSE current ceiling we must not command past, in cA.

        J1772 compliance matters here and it is not automatic. Measured across
        two captures of the same truck on different EVSE settings:

            pilot 26 % (16 A EVSE): VCU commands  9.70 A, charger maxAvail  8 A,
                                    delivered 5.85 A
            pilot 52 % (32 A EVSE): VCU commands 18.80 A, charger maxAvail 16 A,
                                    delivered 14.70 A

        So BOTH ends are pilot-aware: the VCU scales its page-01 request with
        the EVSE rating (~1.2x maxAvail), and the charger clamps to its own
        measured pilot. The charger is the binding constraint, but relying on
        that alone would mean our override was only accidentally compliant.

        We therefore cap by the charger's own broadcast, which is the
        authoritative pilot-derived number, and by whatever the VCU was itself
        commanding -- when it commanded anything: a charge that starts above
        the ceiling carries a 0 A setpoint from the first frame (spec 7), so a
        learned command of 0 is "none", not a cap. The charger's value is used
        INSTANTANEOUSLY, not latched at its maximum: EVSEs with load
        management genuinely reduce the pilot mid-session, and following it
        down is the whole point.

        Returns -1 if we have no EVSE-derived limit at all, in which case we
        must not drive the charge.
        """
        caps = []
        if self.max_avail >= 0:
            caps.append(self.max_avail)
        if self.learned_ilim:
            caps.append(self.learned_ilim)
        return min(caps) if caps else -1

    def _commanded_ilim_counts(self):
        """What we are telling the charger right now, in page-01 counts.

        Spec 8.2 says the status frame carries "our commanded current", and
        since 2026-10-08 that is the HOLD setpoint while in HOLD -- the
        number actually going out on page 01. _our_ilim_counts() is the
        OVERRIDE command, the BMS permission capped by the EVSE, and in HOLD
        it is not what the charger is being told: the hold tracks the
        permission in 0.1 A steps rather than following it exactly.
        """
        if self.state == S_HOLD and self.hold_ca is not None:
            return self.hold_ca // 5
        return self._our_ilim_counts()

    def _our_ilim_counts(self):
        """Our current command while overriding, in page-01 counts (0.05 A).

        Spec 4 (user, 2026-10-10): `min(EVSE cap, max(bcm_chg_max, floor))`,
        where the floor is ilim_floor_ca from ilim_floor_soc_half up and 0
        below it. THE COMMAND CAN THEREFORE EXCEED THE BMS'S PERMISSION, and
        only there: between 98 % SoC and the leader-cell release, which is
        where the BMS walks chg_max down on SoC while the truck's own VCU
        holds 6.1 A against the leader. Below 98 % the permission is obeyed
        in full. See the floor's config comment for why following chg_max
        alone stalls, and 5.2 for the hold that follows the release.

        There is still no taper of our own: one starved the last millivolts
        on the bench (2026-09-17). The floor is not a taper -- it is a single
        value the truck itself holds -- and it is not the 2.4 A "aux floor"
        of 2026-09-19 either, which was written as "never above what the BMS
        permits" and was consequently a no-op.

        The EVSE cap is applied LAST, so it still binds absolutely: J1772
        compliance is not something the floor may override.
        """
        c = self.cfg
        cap = self._evse_cap_ca()
        if cap < 0:
            return 0
        ca = self.chg_max
        floor = c.ilim_floor_ca if self.soc_half >= c.ilim_floor_soc_half else 0
        if ca < floor:
            ca = floor
        if cap < ca:
            ca = cap
        if ca < 0:
            ca = 0
        return ca // 5          # centi-amps -> 0.05 A counts

    # -- ingress ------------------------------------------------------------
    def on_vehicle_frame(self, arb_id, ext, data, t_ms):
        """A frame heard on the vehicle port. Returns frames to emit."""
        out = []
        d = data

        if arb_id == BMS_DATA1 and len(d) >= 6:
            self.vmax = vmax_mv(d)
            self.vmin = vmin_mv(d)
            self.tmax = tmax_ddegc(d)
            self.tmin = tmin_ddegc(d)
            self.t_bms[BMS_DATA1] = t_ms
            self.have_bms = True
            # Cell temperature is deliberately NOT a trip (spec 6): the BMS's
            # own response to a hot or cold pack -- a lower permission, or a
            # fault -- is what we obey, through the permission we command and
            # the fault rows below.
            if self._active() and self.vmax >= self.cfg.vmax_hard_mv:
                out.extend(self._trip(t_ms, "vmax %d mV over hard ceiling" % self.vmax))

        elif arb_id == BMS_LIMITS and len(d) >= 7:
            self.chg_max = chg_max_ca(d)
            self.t_bms[BMS_LIMITS] = t_ms
            if not self._active():
                pass
            elif cell_overvolt(d):
                out.extend(self._trip(t_ms, "BMS cell_overvolt"))
            # bcm_cell_undervolt is deliberately NOT a trip (spec 6, B-7a,
            # 2026-10-03). The core has no low-cell limit of its own: if a
            # cell is dangerously low the interposer must not get in the way
            # of the charger charging it. If the BMS judges the pack too low
            # to charge it says so through its permission and its faults, and
            # those are obeyed. The DECODER stays -- check_port.py and
            # test_signals.py verify it against the DBC -- only the trip goes.

        elif arb_id == BMS_STATUS and len(d) >= 7:
            self.soc_half = soc_half_pct(d)
            self.ibat = ibat_ca(d)
            self.t_bms[BMS_STATUS] = t_ms
            self._maybe_arm(t_ms)
            if not self._active():
                pass
            elif bms_epo(d):
                out.extend(self._trip(t_ms, "BMS EPO"))
            elif bms_alarm(d) >= 3:
                # TYPE3 only. TYPE2 is a persistent latched state this pack sits
                # in while charging and driving perfectly normally -- see
                # notes/specific-trucks/bcm-alarm-type2-investigation.md.
                # Tripping on TYPE2 would disable the board permanently on a
                # truck that has it latched, which is this truck.
                out.extend(self._trip(t_ms, "BMS alarm TYPE%d" % bms_alarm(d)))
            elif not bms_hvil_mon(d):
                out.extend(self._trip(t_ms, "HVIL open"))

        elif arb_id == BMS_DATA2 and len(d) >= 8:
            self.t_bms[BMS_DATA2] = t_ms
            ms = mainc_stat_4(d)
            self.mainc_closed = ms in MAINC_CLOSED
            self._maybe_arm(t_ms)
            if self._active() and not self.mainc_closed:
                out.extend(self._trip(
                    t_ms, "contactor state %d (not a closed state)" % ms))

        elif arb_id == VCM_EVAP and len(d) >= 5:
            self.evap = evap_active(d)

        elif arb_id == CMD_ID and len(d) >= 8:
            out.extend(self._on_command(d, t_ms))
            return out

        # everything that is not the command frame forwards verbatim
        out.append((TO_CHARGER, arb_id, ext, bytes(d)))
        self.stats["fwd_v2c"] += 1
        return out

    def _on_command(self, d, t_ms):
        """Handle a 0x18EFC000 frame -- the only frame we ever modify."""
        cfg = self.cfg
        key = page_key(d)
        emit = bytes(d)

        if key == (0x00,):
            prev_flow = self.vcu_flow
            self.vcu_flow = master_flow(d)
            mode = master_mode(d)
            self.vcu_mode = mode
            # spec 4.1: the VCU's own page 00 supersedes any repeat of it
            if self._burst_left > 0:
                self._end_repeat(t_ms, REPEAT_SUPERSEDED)
            self._burst_left = 0
            if prev_flow and not self.vcu_flow and self._active():
                # Spec 6 (A5, changed 2026-09-30): a flow drop ENDS the
                # override. The core is transparent from here, so the
                # handle-pull signals that follow -- HVIL, EPO, contactors,
                # the charger leaving 12 -- arrive in TERMINATED and cannot
                # trip anything. This frame itself goes to the charger
                # unmodified (it falls through every rewrite branch below,
                # none of which match TERMINATED), so no repeat is needed.
                # NOT "override ended" (reviewer, 2026-10-14): this fires
                # from any _active() state -- MONITOR, OVERRIDE, HOLD -- so
                # it claimed an override had ended from two states with
                # none to end. The prefix is preserved for the harness keys.
                self._goto(t_ms, S_TERMINATED,
                           "VCU dropped the flow bit: session ending, "
                           "transparent")

            if (mode == MODE_CHARGER and self.state == S_TERMINATED
                    and self.vcu_flow):
                # Become eligible to arm again: the VCU really does go
                # low power -> charger mode after its startup transient
                # (vtrux_partstruck_charge, t=31 s then t=94 s). Actual arming
                # still waits for an observed charge in _maybe_arm. SAFE is
                # deliberately NOT re-armable -- a trip latches for the session.
                #
                # The flow bit is required. A handle pull drops flow on a
                # frame that still reads mode CHARGER, and without this the
                # core went TERMINATED on the flow drop and straight back to
                # PASSTHROUGH on the same frame -- then re-armed on the next
                # BMS frame and tripped on the HVIL of the teardown it had
                # just been told about.
                self.t_full_since = None
                self._goto(t_ms, S_PASSTHROUGH, "VCU commanded CHARGE again")
            elif (mode == MODE_CHARGER and self.state == S_HOLD
                  and self.vcu_flow):
                # Spec 6 (user, 2026-10-09): the hold ends at once and the
                # core goes STRAIGHT to PASSTHROUGH -- re-armable as after a
                # TERMINATED, with arming still waiting for an observed
                # charge. Not via TERMINATED: the arm above would not catch
                # it on this frame (the chain tests the state as it was on
                # entry, which is HOLD), but the VCU sends a page-00 change
                # as a burst of frames, so frame 2 would hit that arm ~50 ms
                # later and go to PASSTHROUGH anyway. Routing through
                # TERMINATED would therefore look latched without being it.
                #
                # THE FLOW BIT IS REQUIRED, and with it off this branch must
                # not fire: that is the first frame of a handle pull (00 00
                # 01), which the flow-drop row covers. It cannot fire, for
                # two reasons -- the flow-drop check above runs BEFORE this
                # chain and has already taken the core to TERMINATED on that
                # frame, so `state == S_HOLD` is false here; and the
                # `self.vcu_flow` test fails independently. Either alone
                # would do; both are cheap.
                #
                # Defined, not expected: the VCU has never left its hold
                # except at a handle pull.
                self.t_full_since = None
                self.hold_ca = None
                self.t_hold_step = None
                self._goto(t_ms, S_PASSTHROUGH,
                           "VCU commanded CHARGE during the hold: hold "
                           "ended, transparent")
            elif mode == MODE_CHARGER and self.state == S_OVERRIDE:
                # Spec 6: defined, not expected -- the VCU has never left a
                # hold except at a handle pull. The override ends at once and
                # the next Low Power is decided afresh, behind the arm delay.
                self.t_full_since = None
                # "armed" and not "transparent" (reviewer, 2026-10-14):
                # MONITOR forwards unmodified but is armed -- it can trip
                # and the next Low Power can override again, where
                # "transparent" in this core names TERMINATED and
                # PASSTHROUGH.
                self._goto(t_ms, S_MONITOR,
                           "VCU commanded CHARGE during the override: "
                           "override ended, armed")
            elif mode in (MODE_STANDBY, MODE_EXPORT):
                # Spec 6.1: a session boundary, obeyed from any state. Clears
                # SAFE -- this is the VCU's own session end.
                self._session_boundary(t_ms, "session over",
                                       clear_safe=True, a=mode)
            elif mode == MODE_LOW_POWER and self.state == S_MONITOR:
                # spec 3: decided on every Low Power frame while armed
                self._evaluate_hold(t_ms, from_frame=True)
                if self.state == S_OVERRIDE:
                    emit = enc_master(self.vcu_flow, MODE_CHARGER)
                    self.stats["modified"] += 1
            elif mode == MODE_LOW_POWER and self.state == S_OVERRIDE:
                # the VCU keeps re-asserting low power; keep telling the charger otherwise
                emit = enc_master(self.vcu_flow, MODE_CHARGER)
                self.stats["modified"] += 1

        elif key == (0x01,) and self.state == S_HOLD:
            # Spec 5.2: in HOLD every page-01 setpoint from the VCU is
            # replaced with ours. Nothing else is touched -- page 00 and with
            # it Low Power mode, and every other frame, reach the charger as
            # the VCU sent them, which is why this branch sits before the
            # 03.02 / 03.07 one and that one stays gated on S_OVERRIDE.
            self._step_hold(t_ms)
            emit = enc_setpoint_ilim(d, self.hold_ca // 5)
            self.stats["modified"] += 1

        elif key == (0x01,) and self.state in (S_MONITOR, S_OVERRIDE):
            if self.state == S_MONITOR:
                # learn the VCU's own CC command while it is still charging
                # (hold-sized setpoints are not one: learned_ilim_min_ca)
                ca = setpoint_ilim_counts(d) * 5
                if ca >= cfg.learned_ilim_min_ca and ca > self.learned_ilim:
                    self.learned_ilim = ca
            else:
                emit = enc_setpoint_ilim(d, self._our_ilim_counts())
                self.stats["modified"] += 1

        elif self.state == S_OVERRIDE and cfg.revert_aux_pages:
            if key == (0x03, 0x02):
                emit = CONST_03_02_CHARGING
                self.stats["modified"] += 1
            elif key == (0x03, 0x07):
                emit = CONST_03_07_CHARGING
                self.stats["modified"] += 1

        self.stats["fwd_v2c"] += 1
        out = [(TO_CHARGER, CMD_ID, True, emit)]
        if self.cfg.diag_mirror and emit != bytes(d):
            # spec 8.1: the frame as the charger received it
            out.append((TO_VEHICLE, mirror_id(CMD_ID), True, emit))
        return out

    def _step_hold(self, t_ms):
        """Spec 5.2: move the hold setpoint one step toward the permission.

        Called on each page-01 frame from the VCU, which is what the hold
        rewrites; the cadence of the loop is therefore the VCU's own frame
        cadence, limited to one step per hold_step_min_ms.

        bcm_ibat is the PACK current, which nets out every other load on the
        bus -- that is why the loop is closed on it rather than on our own
        setpoint. The truck's own hold does not do this: with bcm_chg_max at
        0 A it puts +0.85 to +2.55 A into the pack for the first hour.

        Above the permission it steps down; more than hold_band_ca below it,
        up; inside the band it holds. The result sits at or just under the
        BMS's permission, and is above it only for the steps a sudden load
        drop takes to remove -- about 2 s for 0.7 A.

        Since 2026-10-10 the leader cell can also force a step down, and can
        veto a step up, independently of the pack current: the release now
        fires on the leader, so the hold can be entered with chg_max still
        well above 0 A, where following ibat alone would charge the leader
        into the 3610 mV trip.

        The EVSE cap is not part of that loop at all. It is a clamp applied
        before the cadence gate, so a cap that falls under the setpoint takes
        effect on the next page-01 frame rather than one 0.1 A step at a
        time.
        """
        c = self.cfg
        if self.hold_ca is None:
            return
        # Spec 5.2 (user, 2026-10-10): "Whenever the cap is below the hold
        # setpoint, at entry or later, the setpoint moves to the cap at
        # once." A CLAMP, NOT A STEP -- it is not 0.1 A and it does not wait
        # for the 0.28 s cadence.
        #
        # IT HAS TO COME BEFORE THE GATE'S EARLY RETURN, and that was the
        # defect. The clamp below used to be the only one, after the gate,
        # so for the first 0.28 s of the hold -- and for 0.28 s after every
        # step -- the cap was not applied at all. That window is exactly
        # when it matters: the hold is entered at the section 4 floor or
        # higher, up to 16 A with a far-high cell, and the charger reports
        # maxAvailableChargingCurrent as 6.00 A once it is in Low Power (6.00
        # in all six captures,
        # artifacts/interposer-firmware/lowpower_maxavail.txt), so the entry
        # setpoint sat ABOVE the cap until some later step happened to pull it
        # under. Caught by the tester's smoke run as an invariant failure; the
        # unit suite had no case where the cap fell during a hold.
        #
        # The clamp does not set t_hold_step, so it neither consumes nor
        # restarts the step cadence. That was an interim in 2026-10-10 --
        # the reviewer held the timing under a clamp as the user's to rule --
        # and it is now spec 5.2's own words: the clamp "neither waits for
        # the cadence nor restarts it", and a down step due on the clamping
        # frame is the step the cadence is timed from (user, 2026-10-13).
        cap = self._evse_cap_ca()
        if cap >= 0 and self.hold_ca > cap:
            self.hold_ca = cap
        if (self.t_hold_step is not None
                and t_ms - self.t_hold_step < c.hold_step_min_ms):
            return
        # Spec 5.2 (user, 2026-10-10): down on pack current OR a high
        # leader; up only on pack current AND a leader below the up limit.
        # The asymmetry is the point -- the cell rule must be able to pull
        # the setpoint down on its own, and must never push it up.
        want = self.hold_ca
        if self.ibat > self.chg_max or self.vmax >= c.hold_vmax_down_mv:
            want = self.hold_ca - c.hold_step_ca
        elif (self.ibat < self.chg_max - c.hold_band_ca
              and self.vmax < c.hold_vmax_up_mv):
            want = self.hold_ca + c.hold_step_ca
        # The SECOND clamp, and it is not redundant with the one above: a
        # step UP must not cross the cap either. The one above catches a cap
        # that fell under a standing setpoint; this one catches a setpoint
        # trying to rise through a standing cap.
        if cap >= 0 and want > cap:
            want = cap
        if want < 0:
            want = 0
        if want != self.hold_ca:
            self.hold_ca = want
            self.t_hold_step = t_ms

    def _wait(self, t_ms, key, text, a=0, b=0, c=0):
        """Still MONITOR; log the reason once per change of reason.

        The text is the board's event NAME and carries no values -- the time
        and the soc ride in a/b/c, as they do on the board (wait() in
        machine.cpp). The key must still not carry them: it is what makes
        "once per change of reason" mean once per REASON rather than once
        per millisecond, and a key with the time in it would log every tick.
        """
        if key != self._wait_reason:
            self._wait_reason = key
            self._log(t_ms, text, a, b, c)

    def _evaluate_hold(self, t_ms, from_frame=False):
        """The VCU is commanding Low Power and we are armed. The evap ceiling,
        or something to accept? (spec 3)

        Evaluated on every Low Power frame and on every tick while it lasts,
        never only on the edge into Low Power: the command may arrive before
        the charge is observed (the 83 % start: Low Power at 12 s), or before
        the board is powered. An override decided from a tick has no frame
        to rewrite, so the VCU's standing command is repeated as CHARGER
        (spec 4.1); one decided on a frame rewrites that frame.
        """
        c = self.cfg
        if self.state != S_MONITOR:
            return
        if not self.vcu_flow:
            # Spec 3 (A5): the decision is evaluated only while the flow bit
            # is 1, on BOTH paths. The tick path always checked this; the
            # frame path did not, so a first Low Power arriving with flow 0
            # was overridden and entered OVERRIDE mid-teardown (review P7).
            # The check lives here so the two paths cannot drift again.
            return
        if not self.have_bms:
            self._wait(t_ms, "bms", "LOW_POWER seen, no BMS data yet -- waiting")
            return
        if t_ms - self.t_enter < c.arm_delay_ms:
            # Spec 3 (A7): WAITING COMES FIRST. Nothing latches inside the
            # arm delay -- not an override, and not an accept either. This
            # check used to sit below the two accept branches, so a Low Power
            # inside the delay could latch TERMINATED for the whole session
            # on an SoC that the BMS can report 10-20 % off for ~60 s after
            # it starts. The command reaches the charger untouched; when the
            # delay ends the tick path decides on the standing command and
            # repeats it (4.1) if it overrides.
            self._wait(t_ms, "delay",
                       "LOW_POWER seen with the evap flag set -- waiting out "
                       "the arm delay",
                       self.soc_half, t_ms - self.t_enter)
            return
        if not self.evap:
            self._goto(t_ms, S_TERMINATED,
                       "LOW_POWER accepted: evap flag clear",
                       self.soc_half, self.vmax, self.chg_max)
            return
        if self.soc_half < c.soc_arm_half:
            # The gate drops off the line: the board does not carry it,
            # it is config, and it is recoverable from the config (reviewer,
            # 2026-10-13).
            self._goto(t_ms, S_TERMINATED,
                       "LOW_POWER accepted: evap flag set but soc below the "
                       "gate", self.soc_half)
            return
        if self._evse_cap_ca() < 0:
            self._wait(t_ms, "cap",
                       "LOW_POWER seen with the evap flag set -- no EVSE "
                       "current limit known yet, not driving",
                       self.soc_half)
            return
        # The board's field order here is vmax, chg_max, soc -- NOT the
        # accept event's soc, vmax, chg_max, three lines up. Same three
        # quantities, different order, and the model follows each event's own
        # order rather than imposing one (reviewer, 2026-10-13).
        self._goto(t_ms, S_OVERRIDE, "LOW_POWER overridden",
                   self.vmax, self.chg_max, self.soc_half)
        if not from_frame:
            self._repeat_master(t_ms, MODE_CHARGER)

    def on_charger_frame(self, arb_id, ext, data, t_ms):
        out = []
        d = data
        # Spec 2.3 (user, 2026-10-13): the first valid charger frame takes
        # the vehicle port out of listen-only. "An extended frame with
        # source address 0xC0" -- not a known id, so a frame of the Bel's
        # that this core never reads still counts, and bus errors, which
        # reach no frame path at all, never can.
        #
        # IT HAPPENS BEFORE ANYTHING IS EMITTED, which is the spec's
        # "switch first, then forward that frame": the caller applies the
        # mode and only then dispatches what this call returns, so the
        # frame that caused the switch goes out on a port already in
        # normal mode.
        # AN RTR FRAME CANNOT REACH THIS TEST, which is why the test does
        # not mention one (reviewer, 2026-10-13: an extended remote frame
        # with source address 0xC0 must NOT switch the mode, since the
        # frame that switches it has to be forwarded and spec 2's B-8
        # exception does not forward RTR). Both drivers drop remote frames
        # before the core sees them -- vtrux/twai_port with drop_rtr set
        # (firmware/main/vehicle_port.cpp, spec 2.4) and port_mcp2515.cpp's
        # receive() -- so the core has no rtr argument to test and
        # adding one would change the interface and the trace format for a
        # frame that cannot arrive. The tester's L2 rtr arm is where that
        # is held.
        if ext and (arb_id & 0xFF) == CHG_SA:
            self.t_chg_frame = t_ms
            if self.listen_only:
                self.listen_only = False
                self._log(t_ms,
                          "vehicle port mode "
                          "(a=1 normal, a=0 listen-only)",
                          1, arb_id)
        if arb_id == CHG_INFO and len(d) >= 8:
            self.max_avail = max_avail_ca(d)
        elif arb_id == CHG_PILOT and len(d) >= 8:
            mins = pilot_online_min(d)
            if not self.pilot_seen:
                # Spec 3 (A3): the FIRST value after power-up decides. Page
                # 00 is sent only on change, so a core that boots mid-session
                # never hears the VCU's standing command and cannot know what
                # it is. 2 or more minutes means the session is already
                # running and we stay out of it.
                self.pilot_seen = True
                if mins >= 2:
                    self.boot_locked = True
                    self._log(t_ms,
                              "booted into a session already running: "
                              "PASSTHROUGH until the next session "
                              "boundary",
                              mins)
            elif self.pilot_min is not None and mins < self.pilot_min:
                # Spec 6.1: it returns to 0 at every handle pull, so a step
                # backwards is a new plug-in. Clears SAFE.
                self._session_boundary(
                    t_ms, "pilot timer stepped back: new session",
                    clear_safe=True, a=self.pilot_min, b=mins)
            self.pilot_min = mins
        elif arb_id == CHG_STATUS and len(d) >= 8:
            self.t_chg = t_ms
            if chg_mux(d) == 0:
                self.chg_state = chg_state(d)
                # Spec 6 (A5, 2026-10-03): the charger reports a handle pull
                # ~1 s BEFORE the VCU drops the flow bit, so this is what
                # actually ends a session at the plug. Treated exactly like a
                # flow drop: transparent from this frame, no repeat.
                #
                # It matters because HVIL opens AT the flow drop, and in 5 of
                # the 13 source-11 pulls in the corpus up to 20 ms before it
                # -- which tripped "HVIL open" during an override. Ending on
                # the charger's report puts the core in TERMINATED about a
                # second earlier, so the HVIL arrives where nothing can trip.
                #
                # `vehicleConnected` is an observed 1 -> 0 EDGE, not a
                # level, matching the spec's "going to 0" and the same
                # treatment the flow bit gets. A level test fires on any
                # mux-0 frame whose byte 1 happens to be zero, which is what
                # a frame built without that signal looks like -- it took
                # out most of the unit suite the moment it was tried. An
                # edge cannot fire on a frame that never carried the signal.
                #
                # `shutdownSource` 11 is NOT a trigger (decided
                # 2026-10-03). It is a latched "last stop" reason, not a
                # live report: on the original Bel unit it stayed at 11 with
                # the plug still in for 84-162 s, three times in the corpus
                # -- 209 frames of it in `charging45`, every one with the
                # flag up. Triggering on it there left the core transparent
                # for the rest of the session and swallowed the charger
                # fault at t=178138. Source 3, 4 and 14 were never triggers
                # and still reach the normal trip paths.
                vc = chg_vehicle_connected(d)
                unplugged = self.chg_veh_conn == 1 and vc == 0
                self.chg_veh_conn = vc
                #
                # This is an `elif` chain, NOT an early return. The frame that
                # carries the plug-out must still reach the vehicle like every
                # other (spec 2); returning here swallowed it, and the VCU
                # only learned of the plug-out from the next mux-0 frame ~0.4 s
                # later. The differential could not see it because both cores
                # had the same bug -- found by review probe Q4.
                if self._active() and unplugged:
                    self._goto(t_ms, S_TERMINATED,
                               "charger reports the plug out "
                               "(vehicleConnected 1 -> 0): transparent")
                    self.chg_bad_since = None
                elif self.chg_state == CHG_STATE_CHARGING:
                    self.chg_seen_charging = True
                    self.chg_bad_since = None
                    # NOT a _maybe_arm() call site, deliberately. Arming on
                    # the frame that establishes the condition would be the
                    # obvious reading of spec 3's "now", and it moves arming
                    # up to one BMS period (100 ms on the truck) earlier than
                    # the 0x410 and 0x440 call sites do. No spec section asks
                    # for it, and it changes the arming instant on every
                    # trace in the differential corpus. Left out as a
                    # behaviour change that would have to go to the spec
                    # first; the condition is a level and the next BMS frame
                    # tests it again.
                elif self.chg_seen_charging and self._active():
                    # Only a departure FROM charging counts, and only a
                    # SUSTAINED one -- see chg_state_debounce_ms. The trip
                    # itself is raised in tick().
                    if self.chg_bad_since is None:
                        self.chg_bad_since = t_ms
                else:
                    self.chg_bad_since = None
            elif chg_mux(d) == 3:
                inv, bb, ov, ot = chg_fault_bits(d)
                if inv or bb or ov or ot:
                    out.extend(self._trip(
                        t_ms, "charger fault inv=%d bb=%d ov=%d ot=%d"
                        % (inv, bb, ov, ot)))
        emit = bytes(d)
        if (self.cfg.mask_charger_telemetry and self.state == S_OVERRIDE
                and arb_id == CHG_HV_STATUS and len(d) >= 8):
            # STEALTH. Zero the two current fields of BELINV_hvBatteryAndCharger
            # so the VCU does not see current flowing after it commanded a stop.
            # Voltages are left alone. UNVERIFIED and off by default -- we do
            # not know that the VCU objects, and lying to it is a bigger
            # intervention than the one we already make.
            emit = bytes((d[0], d[1], 0, 0, d[4], d[5], 0, 0))
            self.stats["modified"] += 1
        out.append((TO_VEHICLE, arb_id, ext, emit))
        self.stats["fwd_c2v"] += 1
        if self.cfg.diag_mirror and emit != bytes(d):
            # spec 8.1: the frame as received from the charger, since the
            # vehicle bus only sees the modified one
            out.append((TO_VEHICLE, mirror_id(arb_id), ext, bytes(d)))
        return out

    # -- periodic -----------------------------------------------------------
    def tick(self, t_ms):
        """Watchdogs, the release, the hold decision between frames, and the
        repeat burst of spec 4.1 -- the only frames the core transmits that
        the VCU did not just send.
        """
        out = []
        cfg = self.cfg

        if self._burst_left > 0:
            self._emit_repeat(t_ms, out)

        # Spec 6.1: the charger-silence boundary applies FROM ANY STATE, so
        # it is checked before the armed-only return below. It has to be:
        # the 500 ms staleness row trips the core to SAFE long before 20 s
        # elapses, and from SAFE the early return would skip this entirely.
        if (self.t_chg is not None
                and t_ms - self.t_chg >= cfg.chg_silence_ms):
            self._session_boundary(
                t_ms, "no charger status frame: Bel unit offline",
                clear_safe=False, forget_pilot=True, a=t_ms - self.t_chg)
            self.t_chg = None      # one boundary per silence, not one a tick

        # Spec 2.3: back to listen-only after listen_only_ms with no
        # charger frame. On the clock rather than on a frame path for the
        # obvious reason -- the condition is the ABSENCE of a frame -- and
        # before the armed-only return below, because a charger that has
        # gone quiet is exactly what leaves the core inactive.
        if (not self.listen_only and self.t_chg_frame is not None
                and t_ms - self.t_chg_frame >= cfg.listen_only_ms):
            self.listen_only = True
            self._log(t_ms,
                      "vehicle port mode (a=1 normal, a=0 listen-only)",
                      0, t_ms - self.t_chg_frame)

        if not self._active():
            # Spec 5.2: "The trips of section 6 apply throughout, including
            # 0x410 staleness, since the hold reads bcm_ibat from it." The
            # staleness and charger-state trips are raised HERE, on the
            # clock, so a gate naming MONITOR and OVERRIDE alone left the
            # hold with no timers at all -- the one state that reads a BMS
            # value continuously would have been the only armed state that
            # could not notice the value going stale. _active() is the same
            # set every trip caller gates on, so the two cannot drift.
            return out

        # Every _trip() below must have its output COLLECTED (B-1). _trip()
        # emits the first frame of the spec 4.1 repeat itself and decrements
        # the burst counter for it, so discarding the return value loses that
        # frame while `synth` still reads 20: a tick-raised trip during an
        # override sent 19 frames where machine.cpp, which passes `out` by
        # reference into trip(), sent 20.
        if (self.chg_bad_since is not None
                and t_ms - self.chg_bad_since >= cfg.chg_state_debounce_ms):
            out.extend(self._trip(
                t_ms, "charger out of state 12 for %d ms (now %d)"
                % (t_ms - self.chg_bad_since, self.chg_state)))
            return out
        for bid in BMS_IDS:
            last = self.t_bms.get(bid)
            if last is None or t_ms - last > cfg.bms_stale_ms:
                # The id goes in the text, not in a new trip code: "BMS
                # frames stale" stays a substring so trip_reason_code() keeps
                # reporting 10 and the on-wire enum is unchanged.
                out.extend(self._trip(
                    t_ms, "BMS frames stale: 0x%03X" % bid, bid))
                return out
        if self.t_chg is None or t_ms - self.t_chg > cfg.chg_stale_ms:
            out.extend(self._trip(t_ms, "charger frames stale"))
            return out

        if self.state == S_MONITOR:
            if self.vcu_mode == MODE_LOW_POWER and self.vcu_flow:
                self._evaluate_hold(t_ms, from_frame=False)
                if self._burst_left > 0:
                    self._emit_repeat(t_ms, out)
            return out

        if self.state == S_HOLD:
            # Spec 5.2: the hold steps on the VCU's page-01 frames, not on
            # the clock, so once the section 6 trips above have been checked
            # there is nothing periodic left to do. The release has already
            # happened and HOLD is not re-evaluated.
            #
            # THE 6 H CAP BELOW IS THE OVERRIDE'S, and the hold has no
            # time limit at all (user, 2026-10-09). Section 6's row now says
            # so in as many words -- "override longer than 6 hours (OVERRIDE
            # only; the hold has no time limit, 5.2)" -- and 5.2 repeats it.
            # Tripping the hold on a timer would hand the pack back to the
            # VCU's own hold, which is the thing 5.2 exists to replace.
            return out

        # OVERRIDE
        if t_ms - self.t_enter > cfg.override_max_ms:
            out.extend(self._trip(t_ms, "override exceeded session cap"))
            return out
        if self._is_genuinely_full():
            if self.t_full_since is None:
                self.t_full_since = t_ms
            elif t_ms - self.t_full_since >= cfg.full_debounce_ms:
                # vmin rides along so the release can be judged on the
                # pack's SPREAD at the moment it happened (spec 9, C2). The
                # truck reports one clamped SoC, so "terminated below full"
                # is only visible as the spread and the weakest cell.
                self._log(t_ms, "top of charge reached",
                          self.vmax, self.chg_max, self.vmin)
                # Spec 5.2 (user, 2026-10-08): the release stops rewriting
                # page 00 and repeats the VCU's standing Low Power command
                # once, so the charger -- which only ever heard our rewrite
                # of it -- drops into Low Power, state 12. THE HOLD AFTER IT
                # IS OURS: the VCU holds as it does at the ceiling
                # (SETPOINTS of 0/2.9 A, or 0 A after an 83 % start), and on
                # the parts truck, whose loads need a SETPOINT of ~2.9-3.0 A
                # (user, 2026-10-10), that drains the pack. Setpoints, not
                # currents: by the efficiency fit a ~2.9 A setpoint delivers
                # about 1.6 A, so read as a current the figure overstates
                # what the charger puts out. The conclusion is unchanged --
                # the VCU's dither sits below what the truck needs.
                # So the core enters HOLD and replaces the page-01 setpoint
                # from here on, changing nothing else.
                #
                # It starts from our last override setpoint, which is
                # what the charger already has, so the entry changes
                # nothing on the wire. It still COUNTS as a step (spec 5.2,
                # user 2026-10-09): t_hold_step is set here, so the first
                # real step comes no sooner than one cadence after the
                # release rather than on the next page-01 frame.
                self.hold_ca = self._our_ilim_counts() * 5
                self.t_hold_step = t_ms
                self._goto(t_ms, S_HOLD,
                           "RELEASE: the VCU's Low Power now reaches the "
                           "charger; the setpoint is ours", self.hold_ca)
                self._repeat_master(t_ms, self.vcu_mode)
                self._emit_repeat(t_ms, out)
        else:
            self.t_full_since = None
        return out

    # -- diagnostics (spec 8.2) ----------------------------------------------
    def chg_silent_while_expected(self, t_ms):
        """Spec 2.2: the VCU's flow bit is 1 and no charger status frame
        (0x18FFD4C0) has arrived for the charger-staleness threshold.

        The flow bit is what makes this mean something. It is the VCU's own
        command, set only while a charge or an export is running (all 52 flow
        drops in the corpus were session endings), so it does not depend on
        the charger being judged -- which is the whole point when the thing
        being judged is whether the charger is there at all. While driving,
        the Bel unit is silent for hours and this reads 0.

        A board that boots mid-session does not know the flow bit until the
        VCU's next page 00, and `vcu_flow` is 0 until then, so it reports
        nothing rather than guessing. Never having heard the charger counts
        as silence, the same convention the staleness trip uses.
        """
        if not self.vcu_flow:
            return False
        return (self.t_chg is None
                or t_ms - self.t_chg > self.cfg.chg_stale_ms)

    def diag_frames(self, t_ms, rx_overflow=0, tx_fail=0, uptime_ms=0,
                    bridge_ok=True, serial=False, build_id=0):
        """The four status frames, as (arb_id, data). Pure packing; the I/O
        layer supplies what only it knows (overflow, tx failures, uptime,
        bridge health, serial attached, build hash) and sends them on the
        vehicle side at ~1 Hz plus one STATUS on every state change. Layout:
        interposer_diag_schema.md.

        Schema 5 (spec 8.2, user 2026-11-23): packed by shared/diag's twin
        from intp_diag_table.py, generated from the DBC, so no byte position
        is written here. Every value is bounded first, where it is taken --
        u8/u16/u32 caps, the 255 and 254 markers, the 4-bit mode mask -- so
        none can overflow its signal, and diag_misfits stays 0."""
        P, msgs = _diag_packing()
        cap = self._evse_cap_ca()
        flags = self._diag_flags(cap, bridge_ok, serial)
        if self.state in (S_OVERRIDE, S_HOLD):
            ilim_x10 = _u8((self._commanded_ilim_counts() * 5 + 5) // 10)
            if ilim_x10 > 254:
                ilim_x10 = 254
        else:
            ilim_x10 = 255
        status = P.raw_values(
            msgs["INTP_Status"], intp_schema_ver=DIAG_SCHEMA_VER,
            intp_reserved_b1=0,                 # was fw_ver (schema 5)
            intp_state=_u8(self.state),
            intp_trip_reason=_u8(self.trip_reason_code()),
            intp_flags=flags, intp_our_ilim_x10=ilim_x10,
            intp_t_in_state_s=_u16((t_ms - self.t_enter) // 1000))

        cap_x10 = 255 if cap < 0 else min(254, _u8((cap + 5) // 10))
        # B7: low nibble = the VCU's mode, bit 7 = the evap flag (schema 2);
        # bit 6 = "charger silent while expected" (schema 3, spec 2.2).
        # Bits 4 and 5 are reserved, in no signal, and sent as 0.
        observed = P.raw_values(
            msgs["INTP_Observed"], intp_vmax_mv=_u16(self.vmax),
            intp_chg_max_ca=_u16(self.chg_max),
            intp_soc_half=_u8(self.soc_half), intp_chg_state=_u8(self.chg_state),
            intp_evse_cap_x10=cap_x10, intp_vcu_mode=int(self.vcu_mode) & 0x0F,
            intp_chg_silent_expected=(1 if self.chg_silent_while_expected(t_ms)
                                      else 0),
            intp_evap_active=1 if self.evap else 0)

        counters = P.raw_values(
            msgs["INTP_Counters"], intp_modified=_u32(self.stats["modified"]),
            intp_synth=_u16(self.stats["synth"]),
            intp_rx_overflow=_u8(rx_overflow), intp_tx_fail_expected=_u8(tx_fail))

        build = P.raw_values(
            msgs["INTP_Build"], intp_build_id=_u32(build_id),
            intp_reserved16=0,                  # was fw_ver16 (schema 5)
            intp_schema_ver_build=DIAG_SCHEMA_VER,
            intp_uptime_min=_u8(uptime_ms // 60000))

        out = []
        for name, raw in (("INTP_Status", status), ("INTP_Observed", observed),
                          ("INTP_Counters", counters), ("INTP_Build", build)):
            n, data, _bits = P.pack_message(msgs[name], raw)
            self.diag_misfits += 1 if n < 0 else n
            out.append((msgs[name]["id"], data))
        return out

    def _diag_flags(self, cap, bridge_ok, serial):
        """0x7F4 B4, intp_flags."""
        return ((1 if self.have_bms else 0)
                 | (2 if self.chg_seen_charging else 0)
                 | (4 if self.mainc_closed else 0)
                 | (8 if cap >= 0 else 0)
                 | (16 if self.vcu_flow else 0)
                 # Spec 8.2 / schema 4 (user, 2026-10-09): bit 5 is 1
                 # "while the core is rewriting the VCU's commands:
                 # OVERRIDE, pages 00/01/03, and HOLD, page 01". It read 0
                 # in HOLD, where the core is rewriting page 01, which is
                 # the one thing the bit is for. No schema bump: schema 4 is
                 # not on origin yet, so this lands inside it.
                 | (32 if self.state in (S_OVERRIDE, S_HOLD) else 0)
                 | (64 if bridge_ok else 0)
                 | (128 if serial else 0))

    def trip_reason_code(self):
        """The trip reason as the small integer the board reports (its
        TripReason enum); the Python core keeps the text, so map it."""
        r = self.trip_reason or ""
        if not r:
            return 0
        for code, key in enumerate(TRIP_KEYS, 1):
            if key in r:
                return code
        return 255

    def diag_line(self, t_ms, rx_overflow=0, tx_fail=0, build_id=0):
        """The serial `diag` line (spec 8.3), same content as the frames.
        Schema 5: `build=` is the build id it is given as 0x7F7 B0-B3
        carries it (capped to 32 bits as diag_frames() caps it), printed as
        %08x, the image hash's first four bytes in order; it replaced
        `fw=<n>` (spec 8.3, user 2026-11-23). The flags are diag_frames()'s
        with its defaults (bridge healthy, no serial host)."""
        cap = self._evse_cap_ca()
        return ("diag st=%s trip=%d flags=0x%02x ilim=%s vmax=%d chgmax=%d "
                "soc=%.1f evap=%d chg=%d mod=%d synth=%d ovf=%d txf=%d "
                "silent=%d build=%08x schema=%d"
                % (STATE_NAMES[self.state], self.trip_reason_code(),
                   self._diag_flags(cap, True, False),
                   ("%.1f" % (self._commanded_ilim_counts() * 0.05)
                    if self.state in (S_OVERRIDE, S_HOLD) else "-"),
                   self.vmax, self.chg_max, self.soc_half / 2.0, self.evap,
                   self.chg_state, self.stats["modified"], self.stats["synth"],
                   rx_overflow, tx_fail,
                   1 if self.chg_silent_while_expected(t_ms) else 0,
                   _u32(build_id), DIAG_SCHEMA_VER))


def _u8(v):
    return 0 if v < 0 else (255 if v > 255 else int(v))


def _u16(v):
    return 0 if v < 0 else (65535 if v > 65535 else int(v))


def _u32(v):
    return 0 if v < 0 else (0xFFFFFFFF if v > 0xFFFFFFFF else int(v))


# The status frames' packer and table (spec 8.2, schema 5), loaded once on
# the first diag_frames(): shared/diag's Python twin from the pinned checkout
# (diag_table.packer(), after shared_pin's R23 checks) and intp_diag_table.py
# beside this file, generated from the DBC (diag_table.py write / check).
_DIAG_FRAMES = (("INTP_Status", DIAG_STATUS_ID), ("INTP_Observed", DIAG_OBSERVED_ID),
                ("INTP_Counters", DIAG_COUNTERS_ID), ("INTP_Build", DIAG_BUILD_ID))
_diag_cache = []


def _diag_packing():
    """-> (the twin module, {message name: table entry}) for the four
    status frames. Refuses a table whose schema or ids are not this core's."""
    if not _diag_cache:
        import os
        import sys
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path:
            sys.path.insert(0, here)
        import diag_table
        import intp_diag_table
        if intp_diag_table.SCHEMA_VERSION != DIAG_SCHEMA_VER:
            raise RuntimeError("intp_diag_table.py is schema %d and this core "
                               "is schema %d: regenerate it (diag_table.py write)"
                               % (intp_diag_table.SCHEMA_VERSION, DIAG_SCHEMA_VER))
        P = diag_table.packer()
        msgs = {}
        for name, arb_id in _DIAG_FRAMES:
            m = P.message(intp_diag_table.MESSAGES, name)
            if m["id"] != arb_id or m["extended"] or m["dlc"] != 8:
                raise RuntimeError("intp_diag_table.py's %s is 0x%X dlc %d, not "
                                   "0x%X dlc 8" % (name, m["id"], m["dlc"], arb_id))
            msgs[name] = m
        _diag_cache.append((P, msgs))
    return _diag_cache[0]


# The board's TripReason enum (machine.h), in order, matched against the
# Python core's trip text so both report the same code on the wire.
# Schema 2: the cell-temperature codes were removed (spec 6).
TRIP_KEYS = ("over hard ceiling", "cell_overvolt", "cell_undervolt",
             "BMS EPO", "BMS alarm", "HVIL open", "contactor state",
             "charger fault", "charger out of state 12", "BMS frames stale",
             "charger frames stale", "override exceeded session cap")
