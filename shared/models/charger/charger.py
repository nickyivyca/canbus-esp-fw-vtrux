"""The Bel Fuse bidirectional charger/inverter, charging.

Moved from the charge-interposer's charger_sim.py (charge-interposer/main
2571fc55, 2026-12-28). "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.

Consumes the VCM command frame `0x18EFC000` and broadcasts the charger's own
`0x18FFD?C0` family. Reproduces the behaviour the captures show:

  * page 00 is what actually starts and stops the current -- NOT page 01's
    setpoint. In vtruxchargeafterexportchargetest-80pctcv the delivered current
    collapsed from -15 A to -0.7 A within 3.1 s of `00 01 03`, while page 01's
    Ilim was still commanding 19.5 A and stayed there for another 155 s.
  * page 00 carries TWO fields and they do different jobs. The mode selects the
    regime; the ENERGY-FLOW bit is what ends the session. Mode 3
    CHARGER_LOW_POWER does not stop the charger at all -- it stays in state 12
    for 7.7 h on the parts truck. Delivery stops when flow goes to 0, which 39
    of 49 surveyed sessions contain and 38 of which then end on STAND_BY.
    See notes/charge-termination-behaviour.md.
  * mode 3 is TWO steps (spec 4, 7; raw 80 % capture, 2026-09-19): the mode
    command alone caps the charger at ~6 A DC at once (15 -> 6 A with the
    setpoint untouched at 19.5 A, via a reset 12 -> 15 -> 12); below that cap
    it follows the setpoint, which the VCM ramps to 0 and then dithers 0/2.9 A
    for the ~2.4 A hold. With the setpoint held at 0 A (the 83 % start) it
    reports ~1.4 A: LOW_POWER_FLOOR_A.
  * what it REPORTS is not what it DELIVERS (spec 9, P3a; user 2026-10-10).
    It reports about its setpoint; it delivers delivered_a(reported) =
    max(0, (reported - 1.51) / 0.891), the line fitted on the 60 s windows
    of nine main-truck charges (artifacts/charger_dc_error_fit.txt). So
    below ~1.5 A it reports 1.4 A and delivers nothing. The report goes out on CAN; the delivered current
    goes to the pack over the physics link.
  * mode 3 -> 1 restarts it. vtrux_partstruck_charge sent `00 01 03` at t=31 s
    (a startup transient) and `00 01 01` at t=94 s, and the current went
    straight back to -15 A.
  * the REPORTED current is min(page-01 Ilim, maxAvailableChargingCurrent,
    CV loop), and the delivered current follows from it (delivered_a).
    During CC the VCM commanded ~19 A, maxAvail read 16 A and the pack
    took 14.8-15.5 A -- so maxAvail, not Ilim, was binding. (The "delivered"
    figures quoted here from captures are the charger's own reports.)
  * maxAvailableChargingCurrent is the charger's own pilot-derived DC ceiling,
    and it is what actually binds during CC. Measured on the same truck at two
    EVSE settings:

        pilot 26 % (16 A EVSE): maxAvail  8 A, VCM asks  9.70 A, delivered 5.85 A
        pilot 52 % (32 A EVSE): maxAvail 16 A, VCM asks 18.80 A, delivered 14.7 A

    so maxAvail_DC ~= pilotDuty% x 0.31, and the VCM's page-01 request sits
    ~1.2x above it (both ends are pilot-aware; the charger is the binding one).
    It drops to ~6 A in the complete/hold state.

Pack voltage and delivered current are signals, not CAN: they stand for the
HV cable. If the pack were charged by a CAN telemetry frame instead, a product
between the charger and the vehicle could "charge the battery" by rewriting
the charger's reported current.
"""

import logging

from vtrux_models import wire as P
from vtrux_models.interface import Cadence, Model, Signal

log = logging.getLogger("vtrux_models.charger")

FAST_PERIOD_S = 0.100
SLOW_PERIOD_S = 1.000
FAST_CATCHUP = 8                 # bound on frame sets sent per pass
SLOW_CATCHUP = 2
# The DC ceiling per unit of pilot duty, from the two measured points: 26 %
# gives maxAvail 8 A and 52 % gives 16 A.
EVSE_A_PER_DUTY = 8.0 / 26.0

R_PACK = 116 * 0.0006            # series resistance seen by the CV loop

# Until 2026-09-19 mode 3 was modelled as a float loop (2 mV/cell of headroom
# above the pack voltage at entry) so the hold current decayed the way the
# parts truck's balancing tail did. The raw 80 % capture shows the real
# charger does no such thing: it follows the VCM's setpoint under a ~6 A cap,
# and the ~2.4 A hold is the VCM commanding it (spec 4). What keeps the pack
# from running away in the hold is that the hold current mostly feeds the
# truck's HV-side load (vtrux_models.loads) and the BMS bleeds the leaders.
N_CELLS = 116
# What mode 3 REPORTS with a 0 A setpoint: 1.4-1.45 A DC, dead steady, in
# vtrux_partstruck_chargeagain3 (above_ceiling_start_timeline.txt). It
# delivers nothing there (delivered_a; spec 9, P3a).
LOW_POWER_FLOOR_A = 1.4
# reported = ERR_GAIN * delivered + ERR_OFF (charger_dc_error_fit.txt, main
# truck, RMSE 0.23 A); spec 9 (user, 2026-10-10)
ERR_GAIN = 0.891
ERR_OFF = 1.51


# Its wake output, in s (charger.md, "The wake output"). It falls at the flow
# drop only if evseConnected is already lost, as at a handle pull. It comes back
# if the control pilot is still there, and falls for good. With the plug in it
# falls about 1.3 s after the charger's last frame.
WAKE_FALL_PULL_S = 0.14      # flow drop -> low (0.127-0.174 s, 13 pulls)
WAKE_BACK_S = 0.75           # flow drop -> high again (0.43-0.92 s, 8 pulls)
WAKE_LAST_S = 2.70           # flow drop -> low for good (2.63-2.87 s, 6 of 7)
WAKE_SLEEP_S = 4.05          # flow drop -> low, plug in (3.68-4.10 s, the 3
                             # endings where the VCM stayed on to report it)
WAKE_UNPLUG_S = 1.08         # pilot lost after the flow drop -> low (2 endings)
# A handle pull: the button clears evseConnected, and the pilot is lost when the
# plug leaves the socket. Slow: 2.4-2.8 s, the wake output came back (5 pulls);
# quick: 0.4 s (4) and 1.2 s (1), it did not. Both by the 0.4 s status page.
PILOT_LOST_S = 2.4
PILOT_LOST_QUICK_S = 0.4


# The end of a session on its status page (charger.md, "The endings";
# charge_events_records.json). After a pull it stays in state 15 for PULL_OFF_S and
# then goes to 10 by itself: at three pulls that was up to 0.05 s before the VCM's
# flow drop. In every ending source 14 comes SOURCE_14_AFTER_STANDBY_S after the
# VCM's STAND_BY, and the pilot timer goes to 0 PILOT_ZERO_AFTER_STANDBY_S after it.
PULL_OFF_S = 1.0
# A change between Low Power and CHARGER: it leaves state 12 this long after the
# command (0.13-0.47 s on its 0.4 s page, 30 changes), and is back CHANGE_DIP_S later
CHANGE_AFTER_S = 0.1
CHANGE_DIP_S = 1.0
SOURCE_14_AFTER_STANDBY_S = 0.32
PILOT_ZERO_AFTER_STANDBY_S = 0.16


def delivered_a(reported_a):
    """The DC current the charger delivers when it reports reported_a
    (spec 9, P3a): (reported - 1.51) / 0.891, floored at 0, per sample."""
    return max(0.0, (reported_a - ERR_OFF) / ERR_GAIN)


def mode3_report_a(setpoint_a, cap_a=6.0, cv_a=1e9):
    """What mode 3 reports for a setpoint: the setpoint under the ~6 A cap,
    never below the 1.4 A floor -- the target Charger.update() uses."""
    return max(LOW_POWER_FLOOR_A, min(setpoint_a, cap_a, cv_a))


class Charger(Model):
    """The charger's state machine, its current and its broadcasts.

    evse_a None takes the DC ceiling from pilot_duty (EVSE_A_PER_DUTY). While
    `silent` is set it sends no CAN frames and all else goes on."""

    NAME = "charger"
    PORTS = ("pt",)
    INPUTS = {
        "pack_v": Signal("V", "the HV bus voltage at the charger; 0 is no "
                         "pack, and it delivers nothing", 0.0),
    }
    OUTPUTS = {
        "delivered_current_a": Signal("A", "the DC current it delivers, + "
                                      "into the HV bus"),
        "current": Signal("A", "the DC current it reports, + into the HV bus"),
        "state": Signal("enum", "BELINV_state (wire.CHG_STATE_*)"),
        "evse_wake": Signal("level", "its wake output, to the VCM: 1 high, "
                            "0 low"),
    }

    def __init__(self, clock, evse_a=None, hold_a=6.0, ac_v=240.0, ramp_s=1.5,
                 pilot_duty=52.0):
        super().__init__(clock)
        if evse_a is None:
            evse_a = round(pilot_duty * EVSE_A_PER_DUTY, 2)
        self.state = P.CHG_STATE_OFF
        self.veh_state = P.VEH_STATE_B
        self.mode = P.MODE_EXPORT
        self.flow = 0
        self.vlim = P.VLIM_DEFAULT_COUNTS * P.UNIT
        self.ilim = 0.0
        self.evse_a = evse_a
        self.hold_a = hold_a
        self.ac_v = ac_v
        self.pilot_duty = pilot_duty
        self.ramp_s = ramp_s
        self.current = 0.0           # + = charging into the pack
        self.faults = dict(inverter=0, buckboost=0, hv_over=0, over_temp=0)
        self.temp_c = 24.0
        # What the real charger reports about its own shutdowns (termination
        # note 4b): shutdownSource 11 = handle pull, 3 = internal fault (then
        # 14 once the vehicle has closed out), with stateBeforeLastShutdown.
        self.shutdown_source = 0
        self.state_before = 0
        self.evse_connected = 1
        self.vehicle_connected = 1
        self.unplugged_t = None
        self.fault_t = None
        self.low_power_since = None  # sim time mode 3 was last entered

        # Spec 9 (A8a): the two dips out of state 12 that the real charger
        # makes, so the 5 s debounce is exercised rather than assumed.
        #
        #  - the START-UP dip: ~0.4 s after first reaching 12, state 15 with
        #    shutdownSource 0, for ~1.2 s. Every session in the corpus has
        #    one (71 sessions, charger_startup_dips.txt).
        #  - the MODE-CHANGE reset: a Low Power <-> CHARGER change resets the
        #    charger for 0.8-1.2 s with shutdownSource 1. The core's own
        #    override causes exactly this, so the bench must produce it or
        #    the debounce is never tested against the thing it exists for.
        #
        # Both are shorter than the 5 s debounce and must NOT trip the core.
        self.first_charging_t = None   # when state 12 was first reached
        self.dip_from = 0.0            # sim time the current dip begins
        self.dip_until = None          # ... and ends
        self.dip_source = 0
        self.startup_dip_done = False
        self.prev_mode = None

        # Spec 3/6.1 (A3): BELINV_chargePilotOnlineTime, in MINUTES. Counts
        # from 0 while the plug is in and returns to 0 at the handle pull.
        # The core will not arm until it has read one of these, so a bench
        # without it never arms at all.
        self.pilot_online_s = 0.0
        # Spec 9 (A3): start the pilot timer part-way in, so the bench can
        # produce "the board booted into a session already running" without
        # waiting out the real minutes.
        self.pilot_start_min = 0
        # Spec 9 (6.1): send no CAN frames while set, so that the
        # charger-silence boundary can be exercised.
        self.silent = False
        # Spec 9 (user, 2026-10-08): the pilot timer's first 0 arrives AFTER the
        # VCM's STAND_BY, at a handle pull and at a stop with the plug in alike.
        # Its frame comes every 1.0 s, so the 0 is seen up to 1.0 s after this.
        # Until then the timer holds its value (it counts only while
        # vehicleConnected is 1).
        self.pilot_reset_after_standby_s = PILOT_ZERO_AFTER_STANDBY_S
        self.pilot_reset_at = None
        self.pilot_stopped = False     # after a session, until the next command
        self.standby_at = None         # when the VCM's STAND_BY came
        # Spec 4.1's early ends, as test stimuli (tester, 2026-10-16): when
        # the first page 00 commanding CHARGER with the flow bit on arrived
        # after one commanding LOW_POWER. The VCM itself never goes back from
        # Low Power to CHARGER in the scenarios that use it, so that frame is
        # the interposer's override repeat (4.1). It is the model's clock
        # (wall time until the move, 2026-12-28): a harness that needs wall
        # time notes its own when this stops being None.
        self.repeat_seen_t = None
        # Spec 9 (user, 2026-10-08): the original Bel unit's stop with
        # shutdownSource 11 and the plug still IN (vehicleConnected 1); the
        # VCM kept flow on for 84 s in the one clean capture
        # (chargingafterturningaroundandnotusingextension). Set by
        # the harness; None = never.
        self.stop11_t = None
        # A handle pull: the time from the button to the pilot's loss, for an
        # unplug() that does not give its own.
        self.pilot_lost_s = PILOT_LOST_S
        self.pilot_lost_t = None
        self.flow_off_t = None         # when the flow bit last went 1 -> 0
        # The Bel's 0x18FFD4C0 status pages, measured 2026-10-08 on 12 raw
        # captures (artifacts/interposer-firmware/charger_fault_flag_timing.txt):
        # ONE frame every 100 ms rotating statusMultiplexer 0 -> 1 -> 2 -> 3,
        # so each page repeats every 0.400 s and mux 3 (the fault flags)
        # lands 0.1 s before mux 0. Until 2026-10-08 the sim sent mux 0
        # every 100 ms and mux 3 in its 0.9 s slow frames.
        self._status_rot = 0
        # What mux 3 REPORTS, kept apart from `faults` (what drives the
        # state machine), because on the Bel the flag and the state edge do
        # not change together: in 16 of 19 source-3 endings inverterFault
        # was already up on the mux-3 page before the 12 -> 15 edge (it rose
        # 0.1-0.5 s before it); in 3 it first showed on the page after it.
        self.fault_flags = dict(inverter=0, buckboost=0, hv_over=0,
                                over_temp=0)
        # Seconds the flag leads the state edge (negative = it follows it).
        # Default inside the measured majority.
        self.fault_flag_lead_s = 0.3
        self._fault_plan = []          # [(t, "flag" | "state", kind)]
        self._fast = Cadence(FAST_PERIOD_S, FAST_CATCHUP, start=clock.now())
        self._slow = Cadence(SLOW_PERIOD_S, SLOW_CATCHUP, start=clock.now())

    # ---- the interface -----------------------------------------------------
    def on_frame(self, port, frame):
        if frame.arb_id == P.CMD_ID and len(frame.data) >= 8:
            self.on_command(bytes(frame.data), frame.t)

    def _on_step(self, t, dt):
        self.update(dt, t)

    def _on_emit(self, t):
        for cadence, make in ((self._fast, self.frames),
                              (self._slow, self.slow_frames)):
            for _slot in cadence.due(t):
                if not self.silent:
                    for arb_id, data in make().items():
                        self.send("pt", arb_id, data, ext=True)

    def next_due(self):
        return min(self._fast.next_t, self._slow.next_t)

    @property
    def delivered_current_a(self):
        return delivered_a(self.current)

    @property
    def evse_wake(self):
        """The wake output's level now."""
        if self.flow_off_t is None:
            return 1
        t = self.clock.now()
        after = t - self.flow_off_t + 1e-6      # the times are sums of steps
        lost = float("inf") if self.pilot_lost_t is None else self.pilot_lost_t
        if self.unplugged_t is None or self.unplugged_t > self.flow_off_t:
            return int(after < WAKE_SLEEP_S and t - lost + 1e-6 < WAKE_UNPLUG_S)
        back = lost > self.flow_off_t + WAKE_BACK_S
        return int(after < WAKE_FALL_PULL_S
                   or (back and WAKE_BACK_S <= after < WAKE_LAST_S))

    @property
    def pilot(self):
        """pilotControlSignal: 1 while the control pilot is there."""
        return int(self.pilot_lost_t is None
                   or self.clock.now() + 1e-6 < self.pilot_lost_t)

    # ---- the charger -------------------------------------------------------
    def unplug(self, t, pilot_s=None):
        """The handle is pulled: state 15 with source 11, both connected flags
        cleared in the same frame, delivery stops at once. The control pilot is
        lost pilot_s later (None: pilot_lost_s). PILOT_LOST_S is a slow pull, at
        which the wake output comes back and the BMS starts again, and
        PILOT_LOST_QUICK_S a quick one, at which neither happens."""
        if self.unplugged_t is not None:
            return
        self.unplugged_t = t
        self.pilot_lost_t = t + (self.pilot_lost_s if pilot_s is None
                                 else pilot_s)
        self.state_before = self.state
        self.shutdown_source = 11
        self.evse_connected = 0
        self.vehicle_connected = 0
        # The pilot timer is NOT reset here (spec 9, user 2026-10-08): it
        # holds its value, and its first 0 arrives after the VCM's STAND_BY
        # (see pilot_reset_after_standby_s), so the core's transparency on
        # the STAND_BY itself is what gets exercised, not a step-back that
        # had already come first. Until 2026-10-08 it was zeroed right here.
        log.warning("charger: HANDLE PULLED at t=%.0fs (shutdownSource 11)", t)

    def replug(self, t):
        """The handle goes back in: a NEW session on the same bench run.

        Spec 9 (A5): the realistic case is a charge that fails at one handle
        and is moved to another. The pilot timer restarts from 0, which is
        the backwards step the core treats as a session boundary (6.1) even
        when no VCM STAND_BY was seen."""
        if self.unplugged_t is None:
            return
        self.unplugged_t = None
        self.pilot_lost_t = None
        self.fault_t = None
        self.faults = dict(inverter=0, buckboost=0, hv_over=0, over_temp=0)
        self.fault_flags = dict(inverter=0, buckboost=0, hv_over=0,
                                over_temp=0)
        self._fault_plan = []
        self.shutdown_source = 0
        self.evse_connected = 1
        self.vehicle_connected = 1
        self.flow_off_t = None
        self.pilot_online_s = 0.0
        self.pilot_start_min = 0
        self.pilot_reset_at = self.standby_at = None
        self.pilot_stopped = False
        self.stop11_t = None
        self.first_charging_t = None
        self.startup_dip_done = False
        self.dip_until = None
        self.state = P.CHG_STATE_READY
        self.veh_state = P.VEH_STATE_B
        log.warning("charger: HANDLE REPLUGGED at t=%.0fs, pilot timer back "
                    "to 0 (new session)", t)

    def inject_fault(self, kind, t):
        """An internal fault: the reported flag (mux 3) and the state edge
        (12 -> 15, source 3) are scheduled fault_flag_lead_s apart, flag
        first by default, as the Bel shows it."""
        lead = self.fault_flag_lead_s
        if lead >= 0:
            self._fault_plan += [(t, "flag", kind), (t + lead, "state", kind)]
        else:
            self._fault_plan += [(t, "state", kind), (t - lead, "flag", kind)]

    def _closed_out(self, t):
        """The session is over for it: SOURCE_14_AFTER_STANDBY_S after the VCM's
        STAND_BY. 1 us: the times are sums of steps."""
        return (self.standby_at is not None
                and t >= self.standby_at + SOURCE_14_AFTER_STANDBY_S - 1e-6)

    @property
    def flow_enabled(self):
        """chargerEnergyFlowEnable: the flow bit, but after an internal fault it
        stays up until source 14, and after a pull it falls with state 15."""
        if self.unplugged_t is not None:
            return int(self.state == P.CHG_STATE_FAULT)
        if any(self.faults.values()):
            return int(self.shutdown_source != 14)
        return int(self.flow)

    @property
    def max_avail(self):
        return self.hold_a if self.mode == P.MODE_LOW_POWER else self.evse_a

    def on_command(self, data, t=0.0):
        key = P.page_key(data)
        if key == P.PAGE_MASTER:
            flow, mode = P.dec_master(data)
            if (self.repeat_seen_t is None and flow == 1
                    and mode == P.MODE_CHARGER
                    and self.mode == P.MODE_LOW_POWER):
                self.repeat_seen_t = t
                log.info("charger: first CHARGER page 00 after LOW_POWER "
                         "(the override's repeat) at t=%.1f", t)
            if mode != self.mode:
                log.info("charger: mode %s -> %s (setpoint %.2f A)",
                         P.MODE_NAMES.get(self.mode),
                         P.MODE_NAMES.get(mode, mode), self.ilim)
                if mode == P.MODE_LOW_POWER:
                    self.low_power_since = t
                else:
                    self.low_power_since = None
            if (mode == P.MODE_STANDBY and self.pilot_reset_at is None
                    and (self.pilot_online_s > 0 or self.pilot_start_min)):
                self.pilot_reset_at = t + self.pilot_reset_after_standby_s
            if mode != P.MODE_STANDBY:
                self.standby_at = None
            elif self.standby_at is None:
                self.standby_at = t
            if flow:
                self.flow_off_t = None
                self.pilot_stopped = False
            elif self.flow:
                self.flow_off_t = t
            self.flow, self.mode = flow, mode
        elif key == P.PAGE_SETPOINT:
            self.vlim, self.ilim = P.dec_setpoint(data)

    def update(self, dt, t=0.0):
        prev_state = self.state
        if self._fault_plan:
            due = [x for x in self._fault_plan if t >= x[0]]
            for x in due:
                _t, what, kind = x
                if what == "flag":
                    self.fault_flags[kind] = 1
                    log.warning("charger: fault flag %s raised at t=%.2fs",
                                kind, t)
                else:
                    self.faults[kind] = 1
            self._fault_plan = [x for x in self._fault_plan if x not in due]

        # The pilot timer runs whenever the plug is in, counted in seconds
        # here and reported in whole minutes.
        if self.vehicle_connected and not self.pilot_stopped:
            self.pilot_online_s += dt
        if self.pilot_reset_at is not None and t >= self.pilot_reset_at:
            # pilot_start_min goes too: that offset only places the BOOT
            # part-way into a session, and this session is over.
            self.pilot_online_s = 0.0
            self.pilot_start_min = 0
            self.pilot_stopped = True
            log.warning("charger: PILOT TIMER BACK TO 0 at t=%.1fs, %.1f s "
                        "after the VCM's STAND_BY", t,
                        self.pilot_reset_after_standby_s)
            self.pilot_reset_at = None

        # A mode change between Low Power and CHARGER resets the charger for
        # ~1 s with shutdownSource 1 (spec 7). Detected here rather than in
        # on_command so it fires for the core's rewrite as well as the VCM's
        # own command -- from the charger's side they are the same frame.
        if (self.prev_mode is not None and self.mode != self.prev_mode
                and {self.mode, self.prev_mode} ==
                {P.MODE_LOW_POWER, P.MODE_CHARGER}
                and self.unplugged_t is None and not any(self.faults.values())):
            self.dip_from = t + CHANGE_AFTER_S
            self.dip_until = self.dip_from + CHANGE_DIP_S
            self.dip_source = 1
            log.info("charger: mode change %s -> %s, resetting for %.1f s "
                     "(shutdownSource 1)",
                     P.MODE_NAMES.get(self.prev_mode, self.prev_mode),
                     P.MODE_NAMES.get(self.mode, self.mode), CHANGE_DIP_S)
        self.prev_mode = self.mode
        if self.unplugged_t is not None:
            if self._closed_out(t):
                self.state = P.CHG_STATE_TERMINATED
                self.shutdown_source = 14
            elif t - self.unplugged_t < PULL_OFF_S - 1e-6:
                self.state = P.CHG_STATE_FAULT
            else:
                self.state = P.CHG_STATE_OFF
            self.veh_state = P.VEH_STATE_A
        elif self.mode == P.MODE_CHARGER and self.flow:
            self.state = P.CHG_STATE_CHARGING
            self.veh_state = P.VEH_STATE_C
        elif self.mode == P.MODE_LOW_POWER and self.flow:
            self.state = P.CHG_STATE_CHARGING     # stays in 12 through the hold
            self.veh_state = P.VEH_STATE_C
        elif self.mode == P.MODE_STANDBY:
            self.state = P.CHG_STATE_FAULT
            self.veh_state = P.VEH_STATE_A
        elif self.mode == P.MODE_EXPORT:
            self.state = P.CHG_STATE_READY
            self.veh_state = P.VEH_STATE_B
        elif not self.flow:
            # The flow bit is the terminator, in whatever mode it is dropped.
            # Previously flow was consulted only in MODE_CHARGER, so a flow -> 0
            # during the mode-3 hold left the charger delivering -- the one
            # thing the survey says it must not do. STAND_BY and EXPORT keep
            # their own mappings above; this catches the flow -> 0 that arrives
            # BEFORE the mode changes, which is the ordering 27 of 49 sessions
            # show.
            self.state = P.CHG_STATE_READY
            self.veh_state = P.VEH_STATE_B

        # The start-up dip: ~0.4 s after the charger first reaches 12 it
        # drops to 15 for ~1.2 s with shutdownSource 0.
        if (self.state == P.CHG_STATE_CHARGING and self.unplugged_t is None
                and not any(self.faults.values())):
            if self.first_charging_t is None:
                self.first_charging_t = t
            if (not self.startup_dip_done
                    and t - self.first_charging_t >= 0.4):
                self.startup_dip_done = True
                self.dip_from, self.dip_until = t, t + 1.2
                self.dip_source = 0
                log.info("charger: start-up dip at t=%.1fs, 1.2 s out of 12 "
                         "(shutdownSource 0)", t)

        if self.dip_until is not None:
            if t < self.dip_until and self.unplugged_t is None:
                if t >= self.dip_from - 1e-6:
                    self.state = P.CHG_STATE_FAULT      # 15
                    self.shutdown_source = self.dip_source
            else:
                self.dip_until = None

        if (self.stop11_t is not None and self.unplugged_t is None
                and not any(self.faults.values())
                and self.mode != P.MODE_STANDBY):
            self.state = P.CHG_STATE_FAULT          # 15, plug still in
            self.shutdown_source = 11

        if any(self.faults.values()):
            # Internal fault: 15 with shutdownSource 3, then 14 once the
            # vehicle has closed the session out (the truck's own sequence).
            # Held EVERY pass, and any dip cancelled: a mode-change dip begun
            # in the flag's lead (the board repeating the VCM's Low Power on
            # the flag) used to write its source 1 over the fault's 3 on every
            # pass after the first, and the VCM never reacted (step 4 item 6,
            # fault-during-override, 2026-10-14).
            # A MODELLING CHOICE, NOT A MEASURED BEHAVIOUR: no capture shows a
            # faulted Bel receiving a CHARGER <-> LOW_POWER change
            # (fault_mode_change_sweep.txt, 557 captures with the charger on
            # the powertrain bus: the only mode changes while faulted are
            # STAND_BY / CHARGER -> EXPORT after the close-out, source 14 ->
            # 0). The board's repeat of the VCM's Low Power on a trip is new
            # with this design, so the truck has not shown it. Simulator
            # fidelity, P4.
            if self.fault_t is None:
                self.fault_t = t
                self.state_before = prev_state
            self.dip_until = None
            if self._closed_out(t) or self.shutdown_source == 14:
                self.shutdown_source = 14
            else:
                self.shutdown_source = 3
            self.state = P.CHG_STATE_FAULT
            target = 0.0
        elif self.unplugged_t is not None or self.stop11_t is not None:
            target = 0.0
        elif self.state != P.CHG_STATE_CHARGING or self.inputs.pack_v <= 0:
            target = 0.0   # covers the dips: out of 12 means not delivering
        elif self.mode == P.MODE_LOW_POWER:
            # Two-step hold (spec 4): capped at hold_a by the mode alone,
            # following the setpoint below that, never under the floor the
            # real charger REPORTS at a 0 A setpoint. The CV limit against
            # the commanded Vlim still applies, as in CHARGER mode.
            cv = max(0.0, (self.vlim - self.inputs.pack_v) / R_PACK)
            target = mode3_report_a(self.ilim, self.max_avail, cv)
        else:
            # CC, with a CV limit against the commanded Vlim (429.2 V -- never
            # actually reached on this pack, but modelled so the loop is real)
            cv = max(0.0, (self.vlim - self.inputs.pack_v) / R_PACK)
            target = max(0.0, min(self.ilim, self.max_avail, cv))

        if self.state != prev_state:
            log.info("charger: state %d -> %d (mode=%s flow=%d faults=%s)",
                     prev_state, self.state,
                     P.MODE_NAMES.get(self.mode, self.mode), self.flow,
                     {k: v for k, v in self.faults.items() if v} or "none")

        k = min(1.0, dt / self.ramp_s) if self.ramp_s > 0 else 1.0
        self.current += (target - self.current) * k

    def frames(self):
        """The 100 ms frames. 0x18FFD4C0 carries ONE status page per call,
        rotating mux 0 -> 1 -> 2 -> 3 (the Bel's own cadence, see
        _status_rot). Mux 1 and 2 (buck-boost and inverter state) are not
        modelled: they go out with their fields at 0."""
        ac_i = abs(self.current) * self.inputs.pack_v / max(1.0, self.ac_v) / 0.92
        out = {}
        mux = self._status_rot % 4
        self._status_rot += 1
        if mux == 3:
            out[0x18FFD4C0] = self.fault_page()
        elif mux in (1, 2):
            out[0x18FFD4C0] = P.encode(P.BEL, 0x18FFD4C0, {},
                                       "BELINV_statusMultiplexer", mux)
        else:
            out[0x18FFD4C0] = self.status_page()
        out.update(self._fast_rest(ac_i))
        return out

    def fault_page(self):
        """0x18FFD4C0 mux 3: the fault register, as REPORTED (fault_flags)."""
        return P.encode(P.BEL, 0x18FFD4C0, {
            "BELINV_acOk": 1,
            "BELINV_inverterFault": self.fault_flags["inverter"],
            "BELINV_buckBoostFault": self.fault_flags["buckboost"],
            "BELINV_hvBatteryOverVoltage": self.fault_flags["hv_over"],
            "BELINV_overTemperature": self.fault_flags["over_temp"],
        }, "BELINV_statusMultiplexer", 3)

    def status_page(self):
        """0x18FFD4C0 mux 0: state, shutdown source, connected flags."""
        return P.encode(P.BEL, 0x18FFD4C0, {
            "BELINV_keySwitch": 1, "BELINV_pilotControlSignal": self.pilot,
            # 1 on every page of the corpus's endings, the pulls included
            "BELINV_proxEnabled": 1,
            "BELINV_evseConnected": self.evse_connected,
            "BELINV_vehicleConnected": self.vehicle_connected,
            "BELINV_auxPowerSupply": 1,
            "BELINV_chargerEnergyFlowEnable": self.flow_enabled,
            "BELINV_s2Switch": 1,
            "BELINV_chargingInProgress": 1 if self.state == 12 else 0,
            "BELINV_inverterAlive": 1, "BELINV_inverterReady": 1,
            "BELINV_buckBoostAlive": 1, "BELINV_buckBoostReady": 1,
            "BELINV_gridTied": 1, "BELINV_unitReady": 1,
            "BELINV_wakeOutput": self.evse_wake,
            "BELINV_state": self.state,
            "BELINV_shutdownSource": self.shutdown_source,
            "BELINV_stateBeforeLastShutdown": self.state_before,
        }, "BELINV_statusMultiplexer", 0)

    def _fast_rest(self, ac_i):
        out = {}
        out[0x18FFD7C0] = P.encode(P.BEL, 0x18FFD7C0, {
            "BELINV_hvBatteryVoltage": max(0.0, self.inputs.pack_v),
            # NEGATIVE while charging -- see the DBC comment on this message
            "BELINV_hvBatteryCurrent": -self.current,
            "BELINV_chargerInputVoltage": self.ac_v if self.state == 12 else 0.0,
            "BELINV_chargerInputCurrent": ac_i if self.state == 12 else 0.0})
        out[0x18FFD9C0] = P.encode(P.BEL, 0x18FFD9C0, {
            "BELINV_maxAvailableChargingCurrent": self.max_avail,
            "BELINV_vehicleState": self.veh_state})
        return out

    def slow_frames(self):
        out = {}
        out[0x18FFD5C0] = P.encode(P.BEL, 0x18FFD5C0, {
            "BELINV_overAllInverterTemperature": self.temp_c,
            "BELINV_buckBoostTemperature": self.temp_c,
            "BELINV_ambientTemperature": self.temp_c - 2,
            "BELINV_overallTemperaturePercent": 0})
        out[0x18FFD8C0] = P.encode(P.BEL, 0x18FFD8C0, {
            "BELINV_system12vBatteryVoltage": 13.4,
            "BELINV_pilotDuty": int(round(self.pilot_duty)),
            "BELINV_pilotFrequency": 1000,
            # spec 3 (A3): whole minutes, from 0, back to 0 at the handle pull
            "BELINV_chargePilotOnlineTime":
                self.pilot_start_min + int(self.pilot_online_s // 60)})
        # mux 3 (the fault register) is no longer here: it rotates with the
        # other status pages in frames(), every 0.4 s, as on the Bel.
        return out
