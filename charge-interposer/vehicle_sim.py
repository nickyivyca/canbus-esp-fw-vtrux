"""Vehicle-side simulator: the truck's side of a charge on the vehicle segment.

The models are the modeler's, from the pinned shared/models (firmware/
shared_pins.json, checked by shared_pin.use_models(); the charge-interposer
reviewer, 2026-12-28): the pack, the loads, the A123 BMS and the VCM with its
charge control and evap flag, wired as vtrux_models.truck.Truck. Each
model's doc is shared/models/<model>/<model>.md, and the interface they share
is shared/models/MODELS.md. This file is the process around them, and the
tester's: the buses, the pass, the command line, the stimuli and the lines
run_scenario.py reads. VCU, in this file's older text, is the VCM.

On the vehicle segment the models send:

  0x18EFC000   VCM -> charger command (6-page rotation at 20 Hz plus bursts)
  0x649        the VCM's evap flag
  0x410-0x440  the BMS's broadcasts, with its fine SoC on 0x411, which the
               VCM goes by (from shared/models 2026.12.28.14)

and the VCM reads the charger's status page 0x18FFD4C0 from it.

Two modes:

  --mode model    closed loop: the models above, on a clock that follows the
                  host's at --time-scale. The pack takes the current the
                  charger DELIVERS over the PHYSICS LINK (bus.py), standing in
                  for the HV cable the interposer does not sit in, and this
                  process sends the pack voltage back on it. Reading the
                  current out of the charger's CAN telemetry instead would let
                  the interposer charge the battery by rewriting a status
                  message. The charger's wake output, a wire to the VCM, comes
                  on the same link (from shared/models 2026.12.28.10). The
                  BMS sends from the start, and the VCM's session starts
                  SESSION_START_S after the BMS's first frame.
  --mode replay  replays the VCU and BMS frames out of a real capture. Nothing
                  is modelled; the bytes are the truck's own. See replay.py for
                  the offline (no-CAN) equivalent.

The VCU never ends a session by itself (spec 7). It reacts to the charger
leaving state 12; the endings come from charger_sim (--unplug-at,
--fault-at). The interposer never stops the charger itself: its release is
the VCU's own Low Power at the leader cell's cut, then its hold (spec 5.1,
5.2).
"""

import argparse
import gc
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import can

import bus as busmod
import capture_pins
import protocol as P
import shared_pin

shared_pin.use_models()

from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.bms import bms as BMSM                    # noqa: E402
from vtrux_models.loads import loads as LOADSM              # noqa: E402
from vtrux_models.truck import Truck                        # noqa: E402
from vtrux_models.vcm import charge_control as CCM          # noqa: E402

log = logging.getLogger("veh")

PHYS_PERIOD = 0.020              # physics-link update interval, simulated s

# Logged once, when bcm_soc first reads 100 on the bus (spec 9's high-cell
# scenarios release before it; run_scenario.SOC100 reads it). Its time, like
# the load step's, is logged to the ms (user, 2026-10-23): the hold judge
# places each load step from the two, and at %.1f the placement was off by
# up to 100 ms (c40b's evap-override-imbalanced-hold).
SOC100_FMT = "BMS: bcm_soc reads 100 %% on the bus at t=%.3fs"


# When the VCM's session starts (the charge-interposer reviewer, 2026-12-29).
# The VCM model starts at the CHARGER command with the flow bit on
# (shared/models, vcm.md, "A session's start"). At a plug-in the truck's BMS
# closes its contactors 5.96 to 6.25 s after its first frame, and that command
# comes after it. Until 2026-12-29 the session started with the simulator, so
# the charger's first state 12 could meet the BMS's fill values.
SESSION_START_S = 9.1


class SessionStart(object):
    """Starts the VCM's charge control `after_s` after the BMS's first frame
    (None: SESSION_START_S). The harness gives it each frame that the truck
    sends, seen(), and calls run() before the models' step. Only the first
    session: a restart after a replug is the VCM model's own."""

    def __init__(self, truck, after_s=None):
        self.cc = truck.vcm.charge_control
        self.after_s = SESSION_START_S if after_s is None else after_s
        self.first = None               # the BMS's first frame
        self.at = None                  # when the session started

    def seen(self, frame):
        if self.first is None and frame.arb_id == 0x410:
            self.first = frame.t

    @property
    def due(self):
        """When the session starts, or None: started, or no BMS frame yet."""
        if self.first is None or self.at is not None:
            return None
        return self.first + self.after_s

    def run(self, t):
        """-> True on the pass that starts the session."""
        # 1 us: the times are sums of steps
        if self.due is None or t < self.due - 1e-6:
            return False
        self.at = t
        self.cc.start(t)
        return True


class SilenceStop(object):
    """--stop-after-charger-silence-s (tester, 2026-10-23; the reviewer's go
    of 2026-10-20 for charger-silence-after-trip): end the run once no
    charger frame (spec 2.3's identifier test) has reached the vehicle
    segment for `after_s` simulated seconds, counted from the last one seen,
    and only once one has been seen. That scenario silences the charger on
    purpose; everything it judges (the staleness trip at 500 ms, the
    silence boundary at 20 s, the SAFE latch) comes well inside the window,
    and without it the run idled to --max-sim-s (5,382 s of quiet in 20d3).
    `after_s` None disables it."""

    def __init__(self, after_s):
        self.after_s = after_s
        self.last = None

    def seen(self, t):
        self.last = t

    def due(self, t):
        return (self.after_s is not None and self.last is not None
                and t - self.last >= self.after_s)


def parse_aux_step(s):
    """'DELAY:WATTS' -> (delay_s, watts), both floats, both >= 0."""
    d, a = s.split(":")
    d, a = float(d), float(a)
    if d < 0 or a < 0:
        raise ValueError("--aux-step %r: delay and watts must be >= 0" % s)
    return d, a


# A sender that stalls for longer than the interposer's staleness window
# (500 ms of SIMULATED time, i.e. 500/--time-scale ms of wall clock) trips the
# bench with "frames stale" through no fault of the state machine. Log every
# wall-clock stall over this threshold, with the GC collection counters, so a
# spurious trip can be traced to its cause instead of being blamed on load.
STALL_WARN_S = 0.040


def _gc_collections():
    return tuple(s["collections"] for s in gc.get_stats())


def report_stall(dt_wall, t_sim, prev_gc, phases=None):
    """Call once per loop with the wall dt; returns the current GC counters.

    `phases` is the previous iteration's per-phase wall time, so a stall can be
    attributed to the drain, the model, the sends or the sleep rather than
    just reported.
    """
    cur = _gc_collections()
    if dt_wall > STALL_WARN_S:
        delta = tuple(c - p for c, p in zip(cur, prev_gc))
        where = ""
        if phases:
            where = "  phases(ms): " + " ".join(
                "%s=%.1f" % (k, v * 1000.0) if isinstance(v, float) else "%s=%d" % (k, v)
                for k, v in phases.items())
        # host= is time.perf_counter() at the end of the stall, the clock
        # run_scenario's witness stamps its frames with: the vehicle
        # stimulus premise lays the BMS frames' gaps against it (reviewer,
        # 2026-10-15, after step 4 item 6 #17)
        log.warning("STALL %.0f ms wall at sim t=%.0fs host=%.6f  gc "
                    "collections during it gen0/1/2=%s%s", dt_wall * 1000.0,
                    t_sim, time.perf_counter(), delta, where)
    return cur


# The run's true maxima, reported once at the end. Module-level so main()'s
# `finally` can report it on every exit path, including the CTRL_BREAK the
# scenario harness sends (which bus.install_break_handler turns into a
# KeyboardInterrupt).
PEAK = {"i": None, "vmax": None, "soc": None, "n": 0, "done": False}


# Spec 2.3 (d9f49ea6, user 2026-10-13) seen from the vehicle segment: the
# status frames classified by the port's mode as the wire shows it --
# normal within 2 s of a charger frame forwarded onto the segment, the one
# power-up round, or outside (diag_cadence.ModeWindows, the bench witness's
# own rule). Module-level so main()'s `finally` reports it on every exit.
import diag_cadence as _dc                                # noqa: E402
VPORT = _dc.ModeWindows()


def report_vport():
    """One line: status frames in normal mode / power-up round / outside."""
    c = VPORT.counts
    first = ("; first outside 0x%03X at t=%.1f" % (VPORT.first_outside[1],
                                                    VPORT.first_outside[0])
             if VPORT.first_outside else "")
    log.info("vport witness: %d status frame(s) in normal mode, %d in the "
             "power-up round, %d outside (spec 2.3)%s",
             c["normal"], c["boot"], c["outside"], first)


def report_peaks():
    """One line, once, with the true maxima over the whole run."""
    if PEAK["n"] == 0 or PEAK["done"]:
        return
    PEAK["done"] = True
    log.info("peaks over %d model steps: I=%.2fA vmax=%.3fV soc=%.1f%%",
             PEAK["n"], PEAK["i"], PEAK["vmax"], PEAK["soc"])


def drain_for(args):
    """open_bus's drain for the vehicle bus (the charge-interposer reviewer,
    2026-11-19): --mode replay only sends (replay.replay_to_bus reads nothing
    back), so on a gs_usb bus (canchg, libusb), whose TX stops after 257
    unread echoes, the layer's drain thread reads it. --mode model reads the
    bus (run_model), and the other transports have no echoes to stall on."""
    return args.mode == "replay" and args.transport == "gs_usb"


def make_truck(args, clock):
    """The pinned models, set from the command line."""
    truck = Truck(
        clock, evap=args.evap,
        pack=dict(soc_pct=args.soc, imbalance_pct=args.imbalance,
                  outlier_cell=args.outlier_cell, outlier_pct=args.outlier_pct,
                  balance_model=args.balance_model, seed=args.seed),
        loads=dict(p12_w=args.p12_w,
                   steps=[parse_aux_step(s) for s in (args.aux_step or [])]),
        bms=dict(stuck_chg_max=args.bms_stuck_chg_max,
                 fault_at=args.bms_fault_at, fault_kind=args.bms_fault_kind,
                 stale_wake=args.stale_wake_soc,         # None: the default (on)
                 wake_soc_s=args.stale_wake_soc_s),      # None: the default
        charge_control=dict(
            cutoff_ilim_delay=args.cutoff_ilim_delay,
            hold_max_s=args.hold_max_s,
            hvil_early=args.hvil_before_flow_drop,
            startup_transient=args.startup_transient,
            transient_hold_s=args.transient_hold_s,  # None: the default
            hold_dither=args.hold_dither))            # None: the default (on)
    truck.vcm.charge_control.no_standby = args.no_standby_on_unplug
    truck.vcm.charge_control.restart_on_replug = args.restart_on_replug
    # What charger_sim carries on the physics link, until its first frame. The
    # run begins at a plug-in, so the charger is awake: its own model starts
    # with the wake output high.
    truck.pack.set_input("charger_current_a", 0.0)
    truck.vcm.set_input("evse_wake", 1)
    return truck


def phys_in(truck, fid, data):
    """One frame of the physics link from the charger (charger_sim.phys_out)
    into the models: the current it delivers into the pack, and its wake
    output, which the VCM reads."""
    v = busmod.decode_phys(data)
    if fid == busmod.PHYS_CURRENT_ID:
        truck.pack.set_input("charger_current_a", v)
    elif fid == busmod.PHYS_WAKE_ID:
        truck.vcm.set_input("evse_wake", int(v))


def run_model(args, b, phys):
    clock = Clock()
    truck = make_truck(args, clock)
    pk, bms, cc = truck.pack, truck.bms, truck.vcm.charge_control
    # --vcu-charger-after-override-s: wall time the first 0x7F4 reporting
    # OVERRIDE (state 2) arrived, and whether the re-command has fired.
    override_seen_wall = None
    recommand_fired = False

    soc100_t = None
    silence = SilenceStop(args.stop_after_charger_silence_s)
    t = 0.0                     # simulated seconds: clock.now() after each pass
    wall0 = time.time()
    next_phys = 0.0
    next_report = 0.0
    session = SessionStart(truck)
    log.info("model start: soc=%.1f%% imbalance=%.2f%% evap=%s time-scale=%g%s",
             pk.soc_pct, args.imbalance, args.evap, args.time_scale,
             "  [above-ceiling start: 0 A setpoint]"
             if cc.above_ceiling_start else "")

    last_wall = time.time()
    gc_prev = _gc_collections()
    ph = {}
    # Spec 8.2 diagnostics seen on the vehicle segment, for run_scenario.py to
    # decode (C2). Keyed by id: the simulated time each was last written.
    diag_last_t = {}
    diag_last_state = None
    peak = PEAK
    DIAG_IDS = (0x7F4, 0x7F5, 0x7F6, 0x7F7)
    DIAG_LOG_PERIOD_S = 5.0
    while True:
        now_wall = time.time()
        dt_wall = now_wall - last_wall
        last_wall = now_wall
        gc_prev = report_stall(dt_wall, t, gc_prev, ph)
        ph = {}
        _pt = time.perf_counter()
        # a pass (shared/models/MODELS.md): the clock, the frames read, the
        # models' steps, the stimuli, the frames due, the sends
        t = clock.advance(busmod.unfreeze(dt_wall) * args.time_scale)

        n_b = 0
        while True:
            msg = b.recv(timeout=0.0)
            if msg is None:
                break
            n_b += 1
            if busmod.is_error_frame(msg):      # the sims skip error frames (PCAN item 2)
                continue
            if msg.is_extended_id and _dc.is_charger_frame(
                    msg.arbitration_id):
                VPORT.charger(t)
                silence.seen(t)
            elif msg.arbitration_id in DIAG_IDS:
                VPORT.status(t, msg.arbitration_id)
            if msg.arbitration_id in DIAG_IDS and len(msg.data) >= 8:
                # The interposer's own telemetry (spec 8.2). The VCM ignores
                # it; we record it so the scenario can judge the diagnostics
                # from the wire rather than from the bench's serial text.
                fid = msg.arbitration_id
                body = bytes(msg.data)
                changed = (fid == 0x7F4 and body[2] != diag_last_state)
                if (fid == 0x7F4 and body[2] == 2
                        and override_seen_wall is None):
                    override_seen_wall = time.monotonic()
                    log.info("VCM: first 0x7F4 reporting OVERRIDE seen "
                             "(t=%.1f)", t)
                if changed or t - diag_last_t.get(fid, -1e9) >= DIAG_LOG_PERIOD_S:
                    diag_last_t[fid] = t
                    if fid == 0x7F4:
                        diag_last_state = body[2]
                    log.info("diagframe t=%.1f id=0x%03X data=%s",
                             t, fid, body.hex())
            # Every frame reaches the models; the VCM reacts to the charger's
            # status page (forwarded by whatever sits between, spec 5.3, 7).
            truck.deliver(Frame(t, msg.arbitration_id, bytes(msg.data),
                                bool(msg.is_extended_id), "bus"))
        n_p = 0
        while True:
            msg = phys.recv(timeout=0.0)
            if msg is None:
                break
            n_p += 1
            phys_in(truck, msg.arbitration_id, bytes(msg.data))
        ph["recv"] = time.perf_counter() - _pt
        ph["n_bus"] = n_b
        ph["n_phys"] = n_p
        _pt = time.perf_counter()

        # The pack takes the charger's DELIVERED current (charger_sim sends
        # it on the physics link); the loads' draw and the contactors are
        # the models' (Truck).
        charger_i = pk.inputs.charger_current_a
        if session.run(t):
            log.info("the VCM's session starts at t=%.2fs, %.2f s after the "
                     "BMS's first frame", t, t - session.first)
        truck.step()
        peak["n"] += 1
        for key, v in (("i", charger_i), ("vmax", pk.vmax),
                       ("soc", pk.soc_pct)):
            if peak[key] is None or v > peak[key]:
                peak[key] = v
        # the stimulus, between the models' step and their frames
        if (args.vcu_charger_after_override_s is not None
                and not recommand_fired and override_seen_wall is not None
                and time.monotonic() - override_seen_wall
                >= args.vcu_charger_after_override_s):
            recommand_fired = True
            cc.recommand_charger(t)
        ph["model"] = time.perf_counter() - _pt
        _pt = time.perf_counter()

        # Bus timing is the models' SIMULATED time, so every timing
        # relationship on the wire is kept at any --time-scale; a faster
        # scale means more frames per wall second. Each model bounds its own
        # catch-up after a late pass.
        truck.emit()
        for f in truck.drain():
            session.seen(f)
            b.send(can.Message(arbitration_id=f.arb_id, is_extended_id=f.ext,
                               data=f.data))
            # Spec 9 (user, 2026-10-10): the high-cell scenarios release
            # "before the BMS's SoC reaches 100 %" -- the SoC ON THE BUS,
            # which reads 100 from a pack mean of 99.75 % (0.5 % LSB,
            # rounded), so it is read back from the frame just sent.
            if f.arb_id == 0x410 and soc100_t is None and P.decode(
                    P.EPRI, 0x410, f.data).get("bcm_soc", 0.0) >= 100.0:
                soc100_t = t
                log.info(SOC100_FMT, t)

        if t >= next_phys:
            phys.send(can.Message(arbitration_id=busmod.PHYS_VOLTAGE_ID,
                                  is_extended_id=False,
                                  data=busmod.encode_phys(pk.pack_v)))
            next_phys = t + PHYS_PERIOD
        ph["send"] = time.perf_counter() - _pt
        _pt = time.perf_counter()

        if t >= next_report:
            log.info("t=%7.0fs soc=%5.1f vmax=%5.3f vmin=%5.3f spread=%5.1fmV "
                     "bal=%3d chg_max=%6.1fA ilim=%5.2fA I=%6.2fA V=%6.1f mode=%d",
                     t, pk.soc_pct, pk.vmax, pk.vmin, pk.spread_mv,
                     pk.balancing_cnt, bms.chg_max, cc.ilim, charger_i,
                     pk.pack_v, cc.mode)
            next_report = t + args.report_every

        if args.max_sim_s and t >= args.max_sim_s:
            log.info("reached --max-sim-s, stopping")
            return
        if silence.due(t):
            log.info("no charger frame for %.0f s (the last at t=%.1fs), "
                     "stopping (--stop-after-charger-silence-s)",
                     silence.after_s, silence.last)
            return
        if (args.stop_on_done and cc.standby_t is not None
                and t - cc.standby_t >= args.post_standby_s):
            log.info("VCM commanded STAND_BY, session over, stopping "
                     "(sim %.0f s, wall %.1f s)", t, time.time() - wall0)
            return
        ph["tail"] = time.perf_counter() - _pt
        _pt = time.perf_counter()
        time.sleep(0.0005)
        ph["sleep"] = time.perf_counter() - _pt


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    busmod.add_bus_args(ap, default_channel=busmod.VEHICLE_SEGMENT,
                        help_role="the vehicle segment")
    busmod.add_bus_args(ap, default_channel=busmod.PHYSICS_SEGMENT,
                        prefix="phys-", help_role="the HV cable (physics link)")
    ap.add_argument("--mode", choices=("model", "replay"), default="model")
    ap.add_argument("--capture", choices=sorted(capture_pins.CAPTURES),
                    help="replay mode: the capture, by its name in "
                         "capture_pins.CAPTURES")
    ap.add_argument("--evap", action="store_true",
                    help="model the evap-purge 80 %% SoC ceiling")
    ap.add_argument("--soc", type=float, default=50.0, help="starting SoC %%")
    ap.add_argument("--imbalance", type=float, default=0.4,
                    help="cell-to-cell charge spread, %% of capacity "
                         "(parts truck was ~1.0 with a 2.5 %% outlier)")
    ap.add_argument("--outlier-cell", type=int, default=None)
    ap.add_argument("--outlier-pct", type=float, default=0.0,
                    help="charge (%% of Q100) the outlier cell is BELOW the "
                         "rest; negative makes it a HIGH cell (spec 9's "
                         "high-cell scenarios, 2026-10-10)")
    ap.add_argument("--balance-model", choices=("hybrid", "absolute"),
                    default="hybrid")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--bms-stuck-chg-max", type=float, default=None,
                    metavar="AMPS",
                    help="fault injection: pin bcm_chg_max at this value "
                         "instead of scheduling it on the BMS's SoC, "
                         "simulating a BMS whose charge-current permission "
                         "fails at the top of charge")
    ap.add_argument("--bms-taper-shift-mv", type=float, default=0.0,
                    help="REMOVED 2026-10-10: it shifted the leader-voltage "
                         "chg_max curve, and chg_max now follows the BMS's "
                         "SoC. Any value but 0 is refused rather than "
                         "silently ignored.")
    ap.add_argument("--time-scale", type=float, default=20.0,
                    help="simulated seconds per wall second (default 60)")
    ap.add_argument("--speed", type=float, default=1.0,
                    help="replay mode: playback speed multiplier, 0 = as fast "
                         "as possible")
    ap.add_argument("--bus-filter", type=int, default=None,
                    help="replay mode: only replay this log bus/channel")
    ap.add_argument("--cutoff-ilim-delay", type=float, default=155.0,
                    help="seconds the VCU holds Ilim after the low-power command before "
                         "walking it down (observed 155 s). Used only with "
                         "--no-hold-dither: the hold dither (on by default) "
                         "has its own ramp")
    ap.add_argument("--hold-max-s", type=float, default=0.0,
                    help="end a mode-3 hold after at most this many simulated "
                         "seconds, through the VCU's normal reaction path. 0 "
                         "(default) means never: the truck's VCU has no hold "
                         "exit of its own (spec 7). A bench bound only. The "
                         "truck's real endings are charger_sim's --unplug-at "
                         "and --fault-at, which this VCU reacts to.")
    ap.add_argument("--bms-fault-at", type=float, default=0.0,
                    help="fault injection: assert one BMS fault class at this "
                         "simulated time (0 = never); see --bms-fault-kind")
    ap.add_argument("--bms-fault-kind", default=None,
                    choices=("overvolt", "alarm", "epo", "contactor", "hvil"),
                    help="which BMS fault --bms-fault-at asserts: "
                         "bcm_cell_overvolt, bcm_alarm TYPE3, bcm_epo, the "
                         "0x440 contactor state leaving 12, or HVIL open")
    ap.add_argument("--no-standby-on-unplug", action="store_true",
                    help="spec 9 (A5) bench variant: the VCU never sends "
                         "STAND_BY, so the only session boundary left is the "
                         "pilot timer stepping back. Exercises the 6.1 "
                         "boundary that 11 of 49 corpus terminations would "
                         "need.")
    ap.add_argument("--hvil-before-flow-drop", action="store_true",
                    help="spec 9 variant: the VCM opens the HVIL line 20 ms "
                         "BEFORE it drops the flow bit, instead of after it. "
                         "The ordering seen in 5 of the 13 source-11 handle "
                         "pulls in the corpus. Pair it with charger_sim "
                         "--unplug-at: the charger's plug-out report makes the "
                         "core transparent ~1 s earlier, so the early HVIL "
                         "must not trip.")
    ap.add_argument("--restart-on-replug", action="store_true",
                    help="spec 9 (A5) bench variant: after the session has "
                         "closed out, start a NEW one when the charger "
                         "reports the handle back in (vehicleConnected 0 -> "
                         "1). The modelled VCU otherwise ends exactly once. "
                         "Pair with charger_sim --replug-at, and do NOT pass "
                         "--stop-on-done, which ends the run at the FIRST "
                         "STAND_BY and so cuts the second session off before "
                         "it begins.")
    # spec 12 "9.1" models: B2a and B2b on by default (the user's Q1 and Q2
    # rulings, 2026-12-08), B3 on by default (the charge-interposer
    # reviewer, 2026-12-08), B1 off by default, on only in the scenarios
    # that ask for it (the user's Q4 ruling, 2026-12-08). The models and
    # their fidelity checks are shared/models'.
    ap.add_argument("--startup-transient", action="store_true",
                    help="spec 12 9.1 (B1): at every session start the VCM "
                         "commands Low Power %.2f s after CHARGER, holds it "
                         "--transient-hold-s, then commands CHARGER again"
                         % CCM.TRANSIENT_DELAY_S)
    ap.add_argument("--transient-hold-s", type=float, default=None,
                    help="B1's hold (default %.1f s; the captures "
                         "63.20-63.65 s and 71.59-71.71 s)"
                         % CCM.TRANSIENT_HOLD_S)
    ap.add_argument("--hold-dither", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="spec 12 9.1 (B3): in the hold after the cutoff, "
                         "the setpoint holds %.2f A, ramps through %s A from "
                         "%.1f s after the Low Power, then alternates 0 and "
                         "2.9 A with dwells drawn from the captures, in place "
                         "of the walk to the floor; --cutoff-ilim-delay is "
                         "then not used. ON by default (the charge-interposer "
                         "reviewer, 2026-12-08); --no-hold-dither turns it off"
                         % (CCM.HOLD_LEVEL_A,
                            "/".join("%g" % x for x in CCM.HOLD_RAMP_A),
                            CCM.HOLD_RAMP_START_S))
    ap.add_argument("--stale-wake-soc", action=argparse.BooleanOptionalAction,
                    default=None,
                    help="spec 12 9.1 (B2a): the BMS's first bcm_soc reads "
                         "%.0f %%%% low for %.2f s after its first frame, with "
                         "the fill values bcm_chg_max %.1f A and "
                         "bcm_cell_vmax %.2f V and Ready 0 at the wake. ON "
                         "by default (the user's Q1 ruling, 2026-12-08); "
                         "--no-stale-wake-soc turns it off"
                         % (BMSM.WAKE_SOC_LOW_PCT, BMSM.WAKE_SOC_S,
                            BMSM.FILL_CHG_MAX, BMSM.FILL_VMAX))
    ap.add_argument("--stale-wake-soc-s", type=float, default=None,
                    help="with the stale SoC on: how long the first bcm_soc "
                         "reads low, in s (default %.2f s, the captures' "
                         "figure). A longer run, up to the spec's ~60 s, "
                         "tests the spec, not the simulator's fidelity"
                         % BMSM.WAKE_SOC_S)
    ap.add_argument("--p12-w", type=float, default=LOADSM.P12_MAIN_W,
                    help="the 12 V side's load in W (default %%(default)s, the "
                         "main truck's median at its full-charge holds; the "
                         "parts truck's is %.0f). The truck's HV-side draw is "
                         "%.3f A + %.3f x P12 / Vpack (spec 9, P3a)."
                         % (LOADSM.P12_PARTS_W, LOADSM.HV_FIXED_A,
                            LOADSM.P12_GAIN))
    ap.add_argument("--aux-step", action="append", default=None,
                    metavar="DELAY:WATTS",
                    help="spec 9 hold scenario: set the 12 V side's load to "
                         "WATTS, DELAY simulated seconds after bcm_chg_max "
                         "first reads 0 A on the bus. Repeatable; the models "
                         "log each step ('12 V load step: ...') so the "
                         "scorer can find it. A step DOWN is the 'load drop' "
                         "of spec 9's 2 s exception.")
    ap.add_argument("--post-standby-s", type=float, default=30.0,
                    help="simulated seconds to keep broadcasting after "
                         "STAND_BY before --stop-on-done ends the run, so the "
                         "interposer sees the close-out before the frames stop")
    ap.add_argument("--report-every", type=float, default=300.0,
                    help="simulated seconds between status lines")
    ap.add_argument("--max-sim-s", type=float, default=0.0)
    ap.add_argument("--stop-after-charger-silence-s", type=float,
                    default=None, metavar="S",
                    help="end the run once no charger frame has reached the "
                         "vehicle segment for S simulated seconds (counted "
                         "from the last one, once one has been seen): for a "
                         "scenario that silences the charger on purpose. "
                         "--max-sim-s still caps the run.")
    ap.add_argument("--stop-on-done", action="store_true",
                    help="end the run --post-standby-s after the VCU commands "
                         "STAND_BY, i.e. when the session is genuinely over. "
                         "Before 2026-09-12 this fired on chg_done + mode 3, "
                         "which cut the run off at the START of the balance "
                         "hold and so never exercised the close-out at all. "
                         "NOT suitable for override scenarios: there the VCU "
                         "sits in low power for the whole override. Use "
                         "--max-sim-s there.")
    ap.add_argument("--vcu-charger-after-override-s", type=float,
                    default=None,
                    help="spec 6 / 4.1 test stimulus (tester, 2026-10-16): "
                         "this many WALL seconds after the first 0x7F4 "
                         "reporting OVERRIDE reaches the vehicle segment, the "
                         "VCU commands CHARGER with the flow bit on. Wall "
                         "time, because the interposer's repeat is 60 frames "
                         "at 50 ms of its own clock at any --time-scale. "
                         "Never seen on a truck.")
    ap.add_argument("--debug", action="store_true")
    return ap


def parse_args(argv=None):
    """The command line, with the refusals the parser alone cannot make."""
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.bms_taper_shift_mv:
        ap.error("--bms-taper-shift-mv was removed 2026-10-10: chg_max now "
                 "follows the BMS's SoC, so a leader-voltage shift means "
                 "nothing")
    if args.stale_wake_soc_s is not None and (args.stale_wake_soc is False
                                              or args.stale_wake_soc_s <= 0):
        ap.error("--stale-wake-soc-s needs the stale SoC on (no "
                 "--no-stale-wake-soc) and a time above 0")
    return args


def main():
    busmod.install_break_handler()
    args = parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s veh %(message)s", datefmt="%H:%M:%S")

    # The Kvaser (kvaser_link, 2026-11-13; the charge-interposer reviewer's
    # D6): a link not set or not read back, or a TX stall (ENOBUFS, or an
    # own echo later than 100 ms), is logged as one "VOID: kvaser ..." line
    # with the kernel's USB/CAN lines, and after a stall the Kvaser is
    # recovered; run_scenario reads the line as a failed bench premise, so
    # the case is NOT EXERCISED (VOID), never PASS or FAIL.
    import kvaser_link
    t_open = time.time()
    try:
        b = busmod.open_bus(args, default_channel=busmod.VEHICLE_SEGMENT, logger=log,
                            drain=drain_for(args))
    except kvaser_link.LinkError as e:
        log.info(kvaser_link.link_void(e, t_open, time.time()))
        sys.exit(3)
    phys = busmod.open_bus(args, prefix="phys-",
                           default_channel=busmod.PHYSICS_SEGMENT, logger=log)
    closed = []
    try:
        if args.mode == "model":
            run_model(args, b, phys)
        else:
            import replay
            if not args.capture:
                build_parser().error("--mode replay needs --capture")
            replay.replay_to_bus(replay.open_capture(args.capture), b,
                                 replay.VEHICLE_IDS,
                                 speed=args.speed, bus_filter=args.bus_filter,
                                 logger=log)
    except KeyboardInterrupt:
        log.info("interrupted")
    except kvaser_link.Stall as st:
        for ln in kvaser_link.stall_lines(st, t_open, close=b.shutdown):
            log.info(ln)
        closed.append(b)
    finally:
        report_peaks()
        report_vport()
        if not closed:
            b.shutdown()
        phys.shutdown()


if __name__ == "__main__":
    main()
