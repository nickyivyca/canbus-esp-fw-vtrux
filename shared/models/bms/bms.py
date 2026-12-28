"""The A123 BMS: what it broadcasts about the pack, and how it closes a
session out.

Moved from the charge-interposer's vehicle_sim.py and, for its charge-current
permission, pack.py (charge-interposer/main 2571fc55, 2026-12-28). "Spec" in this
file is the charge-interposer spec, and the artifacts it names are in reverse-it.

It sends 0x410, 0x420, 0x430 and 0x440 every 100 ms from the moment it is
made, which is its wake.
"""

import logging

from vtrux_models import wire as P
from vtrux_models.interface import Cadence, Model, Signal
from vtrux_models.table import interp

log = logging.getLogger("vtrux_models.bms")

FRAME_PERIOD_S = 0.100
MAX_CATCHUP = 8                  # bound on frame sets sent per pass

EPO_AFTER_STANDBY_HOLD = 0.03    # STAND_BY -> bcm_epo (0.01-0.04 s)
EPO_AFTER_STANDBY_DIRECT = 0.48  # (0.43-0.48 s)
MAINC_AFTER_EPO = 0.04           # bcm_epo -> 0x440 contactor state 14 (-0.01..0.04 s)
# VCU flow 0 -> bcm_hvil_mon 0, by the charger's shutdownSource that the VCU
# reacted to (spec 6's table; the 42 session endings of
# handle_pull_sequence.txt; the charge-interposer reviewer's ruling,
# 2026-12-28). Each delay is a point inside the measured range. Until then
# every ending had the handle pull's.
HVIL_AFTER_FLOW_DROP = 0.03      # no source (the VCU's hold cap): as a handle pull
HVIL_AFTER_DROP_BY_SOURCE = {
    11: HVIL_AFTER_FLOW_DROP,    # handle pull (-0.02..0.04 s, 13 endings)
    3: 0.88,                     # the charger stops first (0.83..1.03 s, 24)
    14: 0.5,                     # charger fault (0.51 s, 1)
    4: 0.96,                     # battery-led (0.92 and 1.01 s, 2)
}
# Spec 9: the variant. In 5 of the 13 source-11 handle pulls in the corpus
# HVIL opened up to 20 ms BEFORE the VCU's flow drop, not after it
# (handle_pull_sequence.txt). Under the old teardown window that tripped
# "HVIL open" mid-override; under spec 6 the charger's plug-out report has
# already made the core transparent about a second earlier, so it must not
# trip. This is the case that proves the plug-out rule earns its keep.
HVIL_BEFORE_FLOW_DROP = 0.02
MAINC_CLOSED = (11, 12)   # 0x440 states with the main contactors closed
# B2a, the BMS's first frames after it wakes (A7; the 4 reference wakes):
# the first bcm_soc lasts 1.030-1.035 s and reads 4.0-20.5 % under the next
# value; bcm_chg_max reads the fill 1023.5 A for 0.39-0.49 s and
# bcm_cell_vmax the fill 8.19 V for 0.064-0.065 s; Ready comes up after
# 0.430-0.433 s. The BMS sends every 100 ms, so each run is a whole number
# of frames.
WAKE_SOC_S = 1.03
WAKE_SOC_LOW_PCT = 10.0
WAKE_FILL_CHG_MAX_S = 0.43
WAKE_FILL_VMAX_S = 0.064
WAKE_READY_S = 0.43
FILL_CHG_MAX = 1023.5
FILL_VMAX = 8.19
# B2a is on by default (the user's Q1 ruling,
# 2026-12-08, relayed by the charge-interposer reviewer): the BMS's first
# frames carry the captures' stale SoC and fill values unless
# BMS(stale_wake=False) turns it off.
STALE_WAKE_DEFAULT = True
# B2b is on by default too (the user's Q2 ruling, 2026-12-08, relayed by the
# charge-interposer reviewer: the BMS resets at every handle pull where it
# keeps sending); BMS(reset_on_pull=False) turns it off.
RESET_ON_PULL_DEFAULT = True
# B2b, the BMS's reset after a handle pull (spec 7; the 2 captures where the
# BMS kept sending, termination_ordering_raw.txt): from the VCU's flow drop,
# Ready, chg_done and EPO drop and bcm_chg_max reads the fill at
# +1.497/+1.592 s, the contactor state goes to 0 about 15 ms later, Ready
# comes back at +2.074/+2.171 s, and bcm_chg_max then ramps from
# 150.75/153.25 A (partstruck: to 229.5 A in 1.3 s, about 60 A/s).
RESET_AFTER_DROP_S = 1.55
RESET_MAINC0_S = 0.015
RESET_READY_BACK_S = 2.12
RESET_RAMP_FROM_A = 150.75
RESET_RAMP_A_PER_S = 60.0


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
    """The A123 BMS: its broadcasts, derived from the pack and from where the
    VCU is in the session.

    The vcu_* inputs are the VCU model's own state, not what the VCU puts on
    CAN: the BMS's delays were measured from the VCU's commands, and the
    model times them from the moment the VCU decided."""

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
        "vcu_mode": Signal("enum", "cmd_Mode (wire.MODE_*)", None),
        "vcu_flow": Signal("bool", "the energy-flow bit", None),
        "vcu_complete_t": Signal("s", "when the VCU called the cutoff", None),
        "vcu_closeout_due": Signal("s", "when it will drop the flow", None),
        "vcu_flow_off_t": Signal("s", "when it dropped the flow", None),
        "vcu_flow_off_mode": Signal("enum", "the mode it dropped it in", None),
        "vcu_flow_off_src": Signal("enum", "the shutdownSource it reacted to",
                                   None),
        "vcu_standby_t": Signal("s", "when it commanded STAND_BY", None),
        "vcu_restarts": Signal("count", "the sessions started by a replug; a "
                               "change clears the close-out", 0),
    }
    OUTPUTS = {
        "contactors_closed": Signal("bool", "the main contactors are closed"),
        "chg_max": Signal("A", "the charge-current permission"),
    }

    def __init__(self, clock, stuck_chg_max=None,
                 fault_at=0.0, fault_kind=None, hvil_early=False,
                 stale_wake=None, reset_on_pull=None,
                 wake_soc_low_pct=WAKE_SOC_LOW_PCT, wake_soc_s=None):
        super().__init__(clock)
        # Spec 12 "9.1" models (see WAKE_SOC_S and RESET_AFTER_DROP_S).
        # B2a: the stale first SoC and the fill values at the wake; None:
        # STALE_WAKE_DEFAULT (on). B2b: the reset after a handle pull; None:
        # RESET_ON_PULL_DEFAULT (on).
        self.stale_wake = (STALE_WAKE_DEFAULT if stale_wake is None
                           else stale_wake)
        self.wake_soc_low_pct = wake_soc_low_pct
        # B2a's stale SoC run (s); None: WAKE_SOC_S, the captures' figure,
        # read at the wake. A longer run tests the spec (S:333, "up to
        # ~60 s"), not the simulator's fidelity (the user's Q1 ruling,
        # 2026-12-08).
        self.wake_soc_s = wake_soc_s
        self.reset_on_pull = (RESET_ON_PULL_DEFAULT if reset_on_pull is None
                              else reset_on_pull)
        self.ready = 1
        self.t = 0.0                 # the time of the last update()
        self.wake_t = None           # the time of the first frames()
        self.reset_t = None          # B2b: when the reset comes
        self.ready_back_t = None
        self.ramp_t0 = None          # B2b: the first frame of the ramp
        self.stuck_chg_max = stuck_chg_max
        self.chg_done = 0
        self.mainc_stat = 11
        self.epo = 0
        self.alarm = 0
        self.hvil = 1
        self.overvolt = 0
        # fault injection (spec 9): one BMS fault class at a chosen sim time
        self.fault_at = fault_at
        self.fault_kind = fault_kind
        self.fault_done = False
        # spec 9: open HVIL 20 ms BEFORE the VCU's flow drop instead of after
        # it (HVIL_BEFORE_FLOW_DROP)
        self.hvil_early = hvil_early
        # the close-out after the VCU's STAND_BY (termination note 4b)
        self.epo_due = None
        self.mainc_due = None
        self._restarts = 0
        self._slots = Cadence(FRAME_PERIOD_S, MAX_CATCHUP, start=clock.now())

    # ---- the interface -----------------------------------------------------
    def _on_step(self, t, dt):
        self._follow_restart()
        self.update(t)

    def _on_emit(self, t):
        self._follow_restart()       # a session the VCU began in this pass
        for _slot in self._slots.due(t):
            for arb_id, data in self.frames().items():
                self.send("pt", arb_id, data)

    def next_due(self):
        return self._slots.next_t

    def _follow_restart(self):
        n = self.inputs.vcu_restarts
        if n != self._restarts:
            self._restarts = n
            self.restart()

    # ---- the BMS -----------------------------------------------------------
    def restart(self):
        """Spec 9 (A5): the close-out undone for a new session.

        The teardown latches -- EPO, the open contactors, the HVIL read --
        all belong to the session that ended. Leaving any of them set would
        carry a fault of the ended session into the next one."""
        self.chg_done = 0
        self.mainc_stat = 11
        self.epo = 0
        self.hvil = 1
        self.epo_due = None
        self.mainc_due = None
        self.ready = 1
        self.reset_t = None
        self.ready_back_t = None
        self.ramp_t0 = None
        log.info("BMS: contactors re-closed, EPO and HVIL cleared "
                 "(new session)")

    @property
    def contactors_closed(self):
        return self.mainc_stat in MAINC_CLOSED

    def _reset_step(self, t):
        """B2b (spec 12 "9.1"): RESET_AFTER_DROP_S after the VCU's flow
        drop for a handle pull (shutdownSource 11), Ready, chg_done and EPO
        drop and bcm_chg_max reads the fill; the contactor state goes to 0;
        Ready comes back at RESET_READY_BACK_S. -> True once it has come
        (the close-out latches below then stay off)."""
        vcu = self.inputs
        if (self.reset_on_pull and self.reset_t is None
                and vcu.vcu_flow_off_t is not None and vcu.vcu_flow_off_src == 11):
            self.reset_t = vcu.vcu_flow_off_t + RESET_AFTER_DROP_S
            self.ready_back_t = vcu.vcu_flow_off_t + RESET_READY_BACK_S
        if self.reset_t is None or t < self.reset_t:
            return False
        if self.ready_back_t is not None and t >= self.ready_back_t:
            if not self.ready:
                log.info("BMS: Ready back after the reset at t=%.2fs", t)
            self.ready = 1
        elif self.ready:
            self.ready = 0
            log.info("BMS: reset after the handle pull at t=%.2fs (Ready, "
                     "chg_done and EPO drop, chg_max fill)", t)
        self.chg_done = 0
        self.epo = 0
        if t >= self.reset_t + RESET_MAINC0_S:
            self.mainc_stat = 0
        return True

    def update(self, t):
        self.t = t
        vcu = self.inputs
        if self._reset_step(t):
            return
        # chg_done follows the VCU's command, not the pack: it latched at
        # 80.5 % SoC with 300 A still granted in the evap capture (spec 7).
        if vcu.vcu_mode == P.MODE_LOW_POWER or (vcu.vcu_flow == 0 and vcu.vcu_complete_t):
            self.chg_done = 1

        # Teardown (spec 6, 7): HVIL reads open after the VCU's flow drop, by
        # the source it reacted to: ~30 ms at a handle pull, before its
        # STAND_BY, and later at a charger's stop. EPO and the contactors
        # come after the STAND_BY.
        if (vcu.vcu_flow_off_t is not None and self.hvil
                and t >= vcu.vcu_flow_off_t + HVIL_AFTER_DROP_BY_SOURCE.get(
                    vcu.vcu_flow_off_src, HVIL_AFTER_FLOW_DROP)):
            self.hvil = 0
            log.info("BMS: HVIL monitor open (teardown)")
        # The variant: HVIL leads the flow drop. The VCU has already
        # scheduled the drop in `closeout_due`, so the BMS can be made to
        # open just before it -- which is the ordering the corpus shows in
        # 5 of 13 handle pulls.
        elif (self.hvil_early and self.hvil and vcu.vcu_closeout_due is not None
              and vcu.vcu_flow_off_t is None
              and t >= vcu.vcu_closeout_due - HVIL_BEFORE_FLOW_DROP):
            self.hvil = 0
            log.info("BMS: HVIL monitor open %.0f ms BEFORE the flow drop "
                     "(spec 9 variant)", HVIL_BEFORE_FLOW_DROP * 1000)
        # Close-out: EPO then the contactors, the measured delays after the
        # VCU's STAND_BY (hold path ~30 ms, direct path ~480 ms; then ~40 ms).
        if vcu.vcu_standby_t is not None and self.epo_due is None:
            hold = vcu.vcu_flow_off_mode == P.MODE_LOW_POWER
            self.epo_due = vcu.vcu_standby_t + (EPO_AFTER_STANDBY_HOLD if hold
                                            else EPO_AFTER_STANDBY_DIRECT)
            self.mainc_due = self.epo_due + MAINC_AFTER_EPO
        if self.epo_due is not None and t >= self.epo_due and not self.epo:
            self.epo = 1
            log.info("BMS: EPO asserted (session close-out)")
        if (self.mainc_due is not None and t >= self.mainc_due
                and self.contactors_closed):
            self.mainc_stat = 14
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
            elif self.fault_kind == "contactor":
                self.mainc_stat = 14
            elif self.fault_kind == "hvil":
                self.hvil = 0
            log.warning("BMS: INJECTED FAULT %s at t=%.0fs", self.fault_kind, t)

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
        sent at t carry them: the model's values, except in B2a's first
        frames after the wake and after B2b's reset (spec 12 "9.1")."""
        pk = self.inputs
        soc = min(100.0, pk.soc_pct)
        chg_max = min(1023.0, self.chg_max)
        vmax = min(3.799, pk.vmax)
        ready = self.ready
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
        if self.reset_t is not None and t >= self.reset_t:
            if self.ready_back_t is None or t < self.ready_back_t:
                chg_max = FILL_CHG_MAX
            else:
                # timed from the first frame after Ready is back, which
                # carries RESET_RAMP_FROM_A (partstruck: 150.75 A, 12 ms
                # after Ready)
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
            "bcm_ready": ready, "bcm_epo": self.epo, "bcm_on_plug": 1,
            "bcm_hvil_mon": self.hvil, "bcm_alarm": self.alarm,
            "bcm_mainc_stat": min(3, self.mainc_stat),
            "bcm_chgc_stat": 1, "bcm_cpwr_cmd": 1,
            "bcm_soc": soc, "bcm_ibat": pk.current_a,
            "bcm_vbat": min(1023.0, pk.pack_v), "bcm_chg_done": self.chg_done,
            "bcm_gfd": 1000.0})
        out[0x420] = P.encode(P.EPRI, 0x420, {
            "bcm_chg_max": chg_max, "bcm_dis_max": 612.0,
            "bcm_cell_overvolt": 1 if (pk.vmax > 3.75 or self.overvolt) else 0,
            "bcm_cell_undervolt": 1 if pk.vmin < 2.0 else 0})
        out[0x430] = P.encode(P.EPRI, 0x430, {
            "bcm_chga_ena": 1, "bcm_mod_ena": 1, "bcm_veh_mon": 1,
            "bcm_chga_mon": 1,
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
