"""The A123 BMS: what it broadcasts about the pack, and how it closes a
session out.

Moved from the charge-interposer's vehicle_sim.py and, for its charge-current
permission, pack.py (charge-interposer/main 2571fc55, 2026-12-28). "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.

It sends 0x410, 0x411, 0x430 and 0x440 every 50.055 ms and 0x420 every 100.11 ms, from
the moment it is made, which is its wake, for as long as its charge wake gives it power.

It reads two wires from the VCM: the HVIL line and its charge wake. bms.md says
what is known of each and what is assumed. It reads no frame.
"""

import collections
import logging

from vtrux_models import wire as P
from vtrux_models.interface import Cadence, Model, Signal
from vtrux_models.table import interp

log = logging.getLogger("vtrux_models.bms")

# The median of 48 charges, 50.05-50.065 ms (bms_frame_records.json). It must not be a
# round 50 ms: the VCM's page 01 comes every 300 ms, and the age of the newest 0x410
# at it moves through the whole period, as on the truck, only while the two differ.
FRAME_PERIOD_S = 0.050055
MAX_CATCHUP = 16                 # bound on frame sets sent per pass, 0.8 s
EVERY = {0x420: 2}               # sent in every second set; the others in each
# 0x411, the same SoC as bcm_soc's in steps of 0.01 %, which the VCM goes by
# (vcm.md). Its other bytes are the same in every capture.
FINE_SOC = P.Dbc("vtrux-powertrain-experimental.dbc")
FINE_SOC_TAIL = bytes((0, 0, 0, 8, 20, 8))

# The end of a session (bms_wires_endings.txt; handle_pull_sequence.txt; the
# user's ruling, 2026-12-28): the HVIL line opens, EPO follows, then the
# contactors. The figures are the same for each shutdownSource but 4.
EPO_AFTER_HVIL_S = 0.25          # HVIL -> bcm_epo (0.246-0.302 s, 39 endings)
MAINC_AFTER_EPO_S = 0.04         # bcm_epo -> 0x440 state 14 (-0.015..0.041 s)
# A battery-led ending (source 4): the BMS's own EPO comes first, and the
# contactors 0.087 and 0.287 s after it (2 endings, both on the original pack).
MAINC_AFTER_OWN_EPO_S = 0.19
MAINC_CLOSED = (11, 12)   # 0x440 states with the main contactors closed
MAINC_SHUTDOWN = 14       # ... and once a shutdown has opened them
# The closing at a plug-in (bms_closing_records.json). The BMS wakes with the
# contactors open, state 0. The first step comes 4.89 s after its Ready (4.77-5.06 s,
# 47 plug-ins). The steps after that one, in s from it, are the captures' medians. A
# step shows on the next frame, so 4.87 s is a little less. That the BMS closes them by
# itself, whatever the VCM and the charger do, is the model's assumption. The frames
# show only that no close command comes before it on CAN (0x400's close bit is clear).
# A wire from the VCM or the charger is not excluded. The contactors close only while
# the HVIL line is closed (accepted by the user, 2026-12-31; bms.md, "The HVIL line").
CLOSE_AFTER_READY_S = 4.87
CLOSE_STEPS = ((0.0, 2), (0.15, 5), (0.25, 7), (0.65, 8), (0.70, 9), (0.80, 12))
# B2a, the BMS's first frames after it wakes (A7; the 4 reference wakes):
# the first bcm_soc lasts 1.030-1.035 s and reads 4.0-20.5 % under the next
# value; bcm_chg_max reads the fill 1023.5 A for 0.39-0.49 s and
# bcm_cell_vmax the fill 8.19 V in the first 0x430 only, the next one coming
# 0.064-0.065 s later; Ready comes up after 0.430-0.433 s. In the model each run
# ends with a frame, so it is a whole number of periods, and for bcm_chg_max of two.
WAKE_SOC_S = 1.03
WAKE_SOC_LOW_PCT = 10.0
WAKE_FILL_CHG_MAX_S = 0.43
WAKE_FILL_VMAX_S = 0.5 * FRAME_PERIOD_S    # the first frame alone
WAKE_READY_S = 0.43
FILL_CHG_MAX = 1023.5
FILL_VMAX = 8.19
# B2a is on by default (the user's Q1 ruling,
# 2026-12-08, relayed by the charge-interposer reviewer): the BMS's first
# frames carry the captures' stale SoC and fill values unless
# BMS(stale_wake=False) turns it off.
STALE_WAKE_DEFAULT = True
# B2b, the BMS's reset after a handle pull: a loss of power, which is an
# inference from the frames (bms.md). The BMS sends for HOLD_UP_S after the wake
# line falls, then nothing. BOOT_S after the line is back it sends again, from a
# boot like the one at a wake: the stale SoC and the fill values, Ready up
# BOOT_READY_S after the first frame, and bcm_chg_max then ramps up from
# RESET_RAMP_FROM_A (150.75/153.25 A in the 2 pinned captures; partstruck: to
# 229.5 A in 1.3 s, about 60 A/s).
HOLD_UP_S = 0.40                 # line low -> no power (the last frame came
                                 # after 0.33-0.45 s, 12 pulls, and the next
                                 # would have come 0.05 s later)
BOOT_S = 0.80                    # line high -> the first frame (0.36-0.85 s, 7)
BOOT_READY_S = 0.57              # the first frame -> Ready (0.43-0.64 s, 7)
SHORT_OFF_S = 5.0                # off for longer: Ready as at a wake (0.43-0.46 s
                                 # after all but one of the silences of 7.6 s or
                                 # more). The pulls' were 0.78-1.01 s, and no
                                 # other silence is in between
RESET_RAMP_FROM_A = 150.75
RESET_RAMP_A_PER_S = 60.0
# bcm_chg_done: the BMS sets it by itself when the charge current has stopped,
# whatever the VCM commands (user, 2026-12-28, by the charge-interposer
# reviewer): the mean of the pack current over CHG_DONE_MEAN_S below CHG_DONE_A
# for CHG_DONE_S, with the contactors closed for charging. It stays set when the
# current comes back, and a loss of power clears it. Fitted on 36 of the archived
# sessions, with 8 of the rises known so far (reverse-it,
# interposer-firmware/chg_done_current.txt): each came
# after 61.8 s or more below 1.25 A, and the longest time below it without a
# rise is 52.5 s. The BMS's own limit and time are not known.
CHG_DONE_A = 1.25
CHG_DONE_S = 62.0
CHG_DONE_MEAN_S = 5.0
CURRENT_SAMPLE_S = 0.1


# --- fitted BMS charge-current permission: max cell volts -> amps ------------
# Fitted to the observed (vmax, bcm_chg_max) pairs:
#   vtrux_charge_M1         (3.422, 88.5) (3.439, 12) (3.508, 5.75)
#                           (3.594, 2.75) (3.598, 0)
#   vtrux_partstruck_charge (3.400, 271) (3.410, 247) (3.426, 140) (3.435, 86)
#                           (3.443, 58) (3.446, 7) (3.469, 1.0) (3.590, 0)
# The two sessions genuinely disagree through 3.44-3.47 -- different packs and
# temperatures -- so no single curve matches both. This follows charge_M1 in the
# tail because that is the balanced/typical case, and because a tail that
# collapses too early ends the modelled charge at vmax ~3.47 instead of the
# ~3.59 the truck actually reaches.
_CHGMAX_V = [3.000, 3.350, 3.390, 3.410, 3.420, 3.430, 3.440, 3.450,
             3.470, 3.510, 3.560, 3.594, 3.600, 3.700]
_CHGMAX_A = [300.0, 300.0, 280.0, 240.0, 130.0, 90.0, 40.0, 20.0,
             12.0, 6.0, 4.0, 2.75, 0.0, 0.0]


def bms_chg_max(vmax):
    """The leader-voltage permission the sims used until 2026-10-10.

    No longer what the BMS broadcasts (see bms_chg_max_soc). Kept so a check
    can show the difference: under P3a's charger and loads it holds
    the parts truck at chg_max 3.00-3.25 A with the leader pinned at 3.584 V,
    a state no capture shows (runs/p3_smoke_20261010T2123/)."""
    return interp(_CHGMAX_V, _CHGMAX_A, vmax)


# --- fitted BMS charge-current permission: BMS SoC -> amps (P3, 2026-10-10) --
# On all four genuine tops of charge (charge_M0, full-charge-then-fail,
# vtrux_20260503_192242, vtrux_partstruck_charge) bcm_chg_max follows the
# BMS's SoC, not the leader cell: about 30 A per % of SoC, a step to 10-11 A
# at SoC 98.2-98.4 %, then about 6 x (100 - SoC), reaching 3.0 A at
# 99.46-99.64 % and 0 A at 99.95-100.00 %. The leader at chg_max 3.0 A was
# 3.364-3.473 V across the four. FITTED by the reviewer on those four
# captures (artifacts/partstruck_top_of_charge_p2.txt; user approved,
# 2026-10-10); residuals per row in
# artifacts/interposer-firmware/bms_soc_chgmax_fit.py.
CHGMAX_CAP_A = 300.0
CHGMAX_RAMP_A_PER_PCT = 30.0
CHGMAX_STEP_SOC = 98.2
CHGMAX_TAIL_A_PER_PCT = 6.0


def bms_chg_max_soc(soc_pct):
    """The BMS charge-current permission the real pack broadcasts on 0x420,
    from the SoC it reports (clamped at 100, so 0 A from there on)."""
    head = 100.0 - soc_pct
    if head <= 0.0:
        return 0.0
    if soc_pct >= CHGMAX_STEP_SOC:
        return CHGMAX_TAIL_A_PER_PCT * head
    return min(CHGMAX_CAP_A, CHGMAX_RAMP_A_PER_PCT * head)


class BMS(Model):
    """The A123 BMS: its broadcasts, derived from the pack, and how it ends a
    session when the HVIL line opens."""

    NAME = "bms"
    PORTS = ("pt",)
    INPUTS = {
        "soc_pct": Signal("%", "the pack's state of charge"),
        "vmax": Signal("V", "the highest cell voltage"),
        "vmin": Signal("V", "the lowest cell voltage"),
        "pack_v": Signal("V", "the pack's terminal voltage"),
        "current_a": Signal("A", "the pack current, + into the pack"),
        "balancing_cnt": Signal("cells", "the cells balancing"),
        "temp_c": Signal("degC", "the cell temperature"),
        "hvil_line": Signal("level", "the HVIL line, from the VCM: 1 high "
                            "(closed), 0 low (open)"),
        "bms_wake": Signal("level", "its charge wake, from the VCM: 1 high, "
                           "0 low"),
    }
    OUTPUTS = {
        "contactors_closed": Signal("bool", "the main contactors are closed"),
        "chg_max": Signal("A", "the charge-current permission"),
    }

    def __init__(self, clock, stuck_chg_max=None,
                 fault_at=0.0, fault_kind=None, stale_wake=None,
                 wake_soc_low_pct=WAKE_SOC_LOW_PCT, wake_soc_s=None):
        super().__init__(clock)
        # Spec 12 "9.1", B2a (see WAKE_SOC_S): the stale first SoC and the
        # fill values at a wake; None: STALE_WAKE_DEFAULT (on).
        self.stale_wake = (STALE_WAKE_DEFAULT if stale_wake is None
                           else stale_wake)
        self.wake_soc_low_pct = wake_soc_low_pct
        # B2a's stale SoC run (s); None: WAKE_SOC_S, the captures' figure,
        # read at the wake. A longer run tests the spec (S:333, "up to
        # ~60 s"), not the simulator's fidelity (the user's Q1 ruling,
        # 2026-12-08).
        self.wake_soc_s = wake_soc_s
        self.t = 0.0                 # the time of the last update()
        self.wake_t = None           # the time of the first frames()
        self.on = True               # it has power
        self.booted = False          # B2b: this wake came after a power loss
        self.off_t = None            # when it lost its power
        self.ready_s = WAKE_READY_S  # this wake's first frame -> Ready
        self.line_t = None           # when the wake line left the level of `on`
        self.ramp_t0 = None          # B2b: the first frame of the ramp
        self.stuck_chg_max = stuck_chg_max
        self.chg_done = 0
        self._current = collections.deque()  # (t, A) of the last CHG_DONE_MEAN_S
        self.low_t = None            # since when their mean is below CHG_DONE_A
        self.mainc_stat = 0
        self.close_t = None          # the first step of the closing
        self.epo = 0
        self.alarm = 0
        self.hvil = 1
        self.overvolt = 0
        # fault injection (spec 9): one BMS fault class at a chosen sim time
        self.fault_at = fault_at
        self.fault_kind = fault_kind
        self.fault_done = False
        self.hvil_fault = False      # the injected fault: it reads open
        # the end of a session, from the HVIL opening
        self.epo_due = None
        self.mainc_due = None
        self._slots = Cadence(FRAME_PERIOD_S, MAX_CATCHUP, start=clock.now())
        self._set = 0                # the frame sets sent since the wake

    # ---- the interface -----------------------------------------------------
    def _on_step(self, t, dt):
        self.update(t)

    def _on_emit(self, t):
        for _slot in self._slots.due(t):
            if self.on:
                for arb_id, data in self.frames().items():
                    if self._set % EVERY.get(arb_id, 1) == 0:
                        self.send("pt", arb_id, data)
                self._set += 1

    def next_due(self):
        return self._slots.next_t

    # ---- the BMS -----------------------------------------------------------
    @property
    def contactors_closed(self):
        return self.mainc_stat in MAINC_CLOSED

    @property
    def closed_for_charge(self):
        """The contactors are closed, and its charge wake is high."""
        return self.contactors_closed and bool(self.inputs.bms_wake)

    def _charge_done(self, t):
        """Set chg_done when the charge current has stopped (CHG_DONE_A)."""
        if self.chg_done:
            return
        if not self.closed_for_charge:
            self._current.clear()
            self.low_t = None
            return
        seen = self._current
        # 1 us: the times are sums of steps
        if seen and t - seen[-1][0] < CURRENT_SAMPLE_S - 1e-6:
            return
        seen.append((t, self.inputs.current_a))
        while t - seen[0][0] > CHG_DONE_MEAN_S - 1e-6:
            seen.popleft()
        if sum(a for _t, a in seen) / len(seen) >= CHG_DONE_A:
            self.low_t = None
            return
        if self.low_t is None:
            self.low_t = t
        if t - self.low_t >= CHG_DONE_S - 1e-6:
            self.chg_done = 1
            log.info("BMS: charge done, the pack current below %.2f A for %.0f s "
                     "(t=%.2fs)", CHG_DONE_A, CHG_DONE_S, t)

    def _power(self, t):
        """The wake line gives it power: HOLD_UP_S after the line falls it is
        off, and BOOT_S after the line is back it boots."""
        if bool(self.inputs.bms_wake) == self.on:
            self.line_t = None
            return
        if self.line_t is None:
            self.line_t = t
        # 1 us: the times are sums of steps
        if t - self.line_t < (HOLD_UP_S if self.on else BOOT_S) - 1e-6:
            return
        self.on, self.line_t = not self.on, None
        if not self.on:
            self.mainc_stat, self.close_t, self.off_t = 0, None, t
            log.info("BMS: no power, the wake line is low (t=%.2fs)", t)
            return
        self.booted, self.wake_t, self.ramp_t0 = True, None, None
        self.ready_s = BOOT_READY_S if t - self.off_t < SHORT_OFF_S else WAKE_READY_S
        self.chg_done = self.epo = self.alarm = self.overvolt = 0
        self.hvil = 0
        self.epo_due = self.mainc_due = self.low_t = None
        self._current.clear()
        self._slots.next_t = t
        self._set = 0
        log.info("BMS: boots at t=%.2fs (Ready, chg_done and EPO off, chg_max "
                 "fill)", t)

    def _close(self, t):
        """Close the contactors after a wake, step by step (CLOSE_STEPS). An open
        HVIL line or EPO holds the steps, and a shutdown ends them."""
        if (self.contactors_closed or self.mainc_stat == MAINC_SHUTDOWN
                or self.epo or not self.hvil or self.wake_t is None):
            return
        if self.close_t is None:
            # 1 us: the times are sums of steps
            if t - self.wake_t < self.ready_s + CLOSE_AFTER_READY_S - 1e-6:
                return
            self.close_t = t
        self.mainc_stat = [state for after_s, state in CLOSE_STEPS
                           if t - self.close_t >= after_s - 1e-6][-1]
        if self.contactors_closed:
            log.info("BMS: contactors closed (0x440 state %d, t=%.2fs)",
                     self.mainc_stat, t)

    def update(self, t):
        self.t = t
        self._power(t)
        if not self.on:
            return
        closed = bool(self.inputs.hvil_line) and not self.hvil_fault
        if self.hvil and not closed:
            self.hvil = 0
            if not self.epo:
                self.epo_due = t + EPO_AFTER_HVIL_S
                self.mainc_due = self.epo_due + MAINC_AFTER_EPO_S
            log.info("BMS: HVIL monitor open")
        elif closed and not self.hvil:
            self.hvil = 1
            self.epo_due = self.mainc_due = None
            log.info("BMS: HVIL monitor closed, contactors %s",
                     "closed" if self.contactors_closed else
                     "open (EPO is set)" if self.epo else "open")
        if self.epo_due is not None and t >= self.epo_due - 1e-6 and not self.epo:
            self.epo = 1
            log.info("BMS: EPO asserted (session close-out)")
        if (self.mainc_due is not None and t >= self.mainc_due - 1e-6
                and self.mainc_stat not in (0, MAINC_SHUTDOWN)):
            self.mainc_stat = MAINC_SHUTDOWN
            log.info("BMS: contactors opening (0x440 state 14)")

        if (self.fault_at and self.fault_kind and not self.fault_done
                and t >= self.fault_at):
            self.fault_done = True
            if self.fault_kind == "overvolt":
                self.overvolt = 1
            elif self.fault_kind == "alarm":
                self.alarm = 3
            elif self.fault_kind == "epo":
                self.epo = 1
                self.mainc_due = t + MAINC_AFTER_OWN_EPO_S
            elif self.fault_kind == "contactor":
                self.mainc_stat = MAINC_SHUTDOWN
            elif self.fault_kind == "hvil":
                self.hvil_fault = True
            log.warning("BMS: INJECTED FAULT %s at t=%.0fs", self.fault_kind, t)
        self._close(t)
        self._charge_done(t)

    @property
    def chg_max(self):
        """Derived from the SoC the BMS reports (bms_chg_max_soc).

        Since 2026-10-10 (P3, user via the reviewer): on all four genuine
        tops of charge bcm_chg_max follows the BMS's SoC, not the leader
        cell. The leader-voltage curve this replaced (bms_chg_max) held
        the parts truck at 3.00-3.25 A with the leader pinned at 3.584 V
        under P3a's charger and loads, which no capture shows.

        `stuck_chg_max` pins it instead, simulating a BMS whose charge-current
        permission fails to taper at the top of charge.
        """
        if self.stuck_chg_max is not None:
            return self.stuck_chg_max
        return bms_chg_max_soc(self.inputs.soc_pct)

    def wire_values(self, t):
        """(bcm_soc, bcm_chg_max, bcm_cell_vmax, bcm_ready) as the frames
        sent at t carry them: the model's values, except in the first frames
        after a wake (B2a) and after a boot (B2b)."""
        pk = self.inputs
        soc = min(100.0, pk.soc_pct)
        chg_max = min(1023.0, self.chg_max)
        vmax = min(3.799, pk.vmax)
        ready = 1
        if self.wake_t is None:
            self.wake_t = t
        age = t - self.wake_t
        if self.stale_wake:
            soc_s = WAKE_SOC_S if self.wake_soc_s is None else self.wake_soc_s
            if age < soc_s:
                soc = max(0.0, soc - self.wake_soc_low_pct)
            if age < WAKE_FILL_CHG_MAX_S:
                chg_max = FILL_CHG_MAX
            if age < WAKE_FILL_VMAX_S:
                vmax = FILL_VMAX
            if age < WAKE_READY_S:
                ready = 0
        if self.booted:
            if age < self.ready_s - 1e-6:
                chg_max, ready = FILL_CHG_MAX, 0
            else:
                ready = 1
                # timed from the first frame with Ready back, which carries
                # RESET_RAMP_FROM_A (partstruck: 150.75 A, 12 ms after Ready)
                if self.ramp_t0 is None:
                    self.ramp_t0 = t
                chg_max = min(chg_max, RESET_RAMP_FROM_A + RESET_RAMP_A_PER_S
                              * (t - self.ramp_t0))
        return soc, chg_max, vmax, ready

    def frames(self):
        pk = self.inputs
        soc, chg_max, vmax, ready = self.wire_values(self.t)
        out = {}
        out[0x410] = P.encode(P.EPRI, 0x410, {
            "bcm_ready": ready, "bcm_epo": self.epo,
            "bcm_on_plug": int(bool(self.inputs.bms_wake)),
            "bcm_hvil_mon": self.hvil, "bcm_alarm": self.alarm,
            # in a charge the truck's 2 bits stay 0, and the charge contactor's
            # go to 1 with 0x440's state 12, and back to 0 with EPO
            "bcm_mainc_stat": 0,
            "bcm_chgc_stat": int(self.contactors_closed and not self.epo),
            "bcm_cpwr_cmd": 1,
            "bcm_soc": soc, "bcm_ibat": pk.current_a,
            "bcm_vbat": min(1023.0, pk.pack_v), "bcm_chg_done": self.chg_done,
            "bcm_gfd": 1000.0})
        out[0x411] = P.encode(FINE_SOC, 0x411, {
            "bms_soc_hires": soc})[:2] + FINE_SOC_TAIL
        out[0x420] = P.encode(P.EPRI, 0x420, {
            "bcm_chg_max": chg_max, "bcm_dis_max": 612.0,
            "bcm_cell_overvolt": 1 if (pk.vmax > 3.75 or self.overvolt) else 0,
            "bcm_cell_undervolt": 1 if pk.vmin < 2.0 else 0})
        out[0x430] = P.encode(P.EPRI, 0x430, {
            "bcm_chga_ena": 1, "bcm_mod_ena": 1, "bcm_veh_mon": 1,
            "bcm_chga_mon": int(bool(self.inputs.bms_wake)),
            "bcm_cell_vmax": vmax,
            "bcm_cell_vmin": min(3.799, pk.vmin),
            "bcm_cell_tmax": pk.temp_c, "bcm_cell_tmin": pk.temp_c - 2,
            "bcm_lvbat": 13.4})
        out[0x440] = P.encode(P.EPRI, 0x440, {
            "bcm_mainc_stat": self.mainc_stat,
            "bcm_balancing": 1 if pk.balancing_cnt else 0,
            "bcm_balancing_cnt": min(253, pk.balancing_cnt),
            "bcm_vbus_pos": min(1023.0, pk.pack_v),
            "bcm_vbus_neg": 0.0, "bcm_fgd": 0.0})
        return out
