"""Charger-side simulator: the Bel Fuse charger/inverter on the charger segment.

The charger model is the modeler's, from the pinned shared/models
(vtrux_models.charger.Charger; firmware/shared_pins.json, checked by
shared_pin.use_models(); the charge-interposer reviewer, 2026-12-28). Its doc,
shared/models/charger/charger.md, says what it models: the command, CHARGER
and Low Power, what it reports against what it delivers (spec 9, P3a), the
dips, the endings and the pilot timer. This file is the process around it,
and the tester's: the buses, the pass, the command line, the stimuli and the
lines run_scenario.py reads.

It reads the VCU command frame `0x18EFC000` and sends the charger's own
`0x18FFD?C0` family. The pack voltage and the delivered current travel over
the PHYSICS LINK (bus.py), not over CAN. That link stands in for the HV
cable: the charger and the pack are connected by copper the interposer does
not sit in. If the pack were charged by a CAN telemetry frame instead, the
interposer could "charge the battery" by rewriting the charger's reported
current, and --stealth (which zeroes exactly that telemetry) would appear to
stop the charge dead.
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
import protocol as P
import shared_pin

shared_pin.use_models()

from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.charger import Charger                    # noqa: E402
from vtrux_models.charger import charger as CHGM            # noqa: E402

log = logging.getLogger("chg")

PHYS_PERIOD = 0.020              # physics-link update interval, simulated s

# --pull: the time from the handle's button to the control pilot's loss
PULLS = {"slow": CHGM.PILOT_LOST_S, "quick": CHGM.PILOT_LOST_QUICK_S}


def phys_out(c):
    """[(id, data)]: what the charger puts on the physics link, the current
    it delivers and its wake output. vehicle_sim.phys_in reads them."""
    return [(busmod.PHYS_CURRENT_ID, busmod.encode_phys(c.delivered_current_a)),
            (busmod.PHYS_WAKE_ID, busmod.encode_phys(c.output("evse_wake")))]

# A sender that stalls for longer than the interposer's staleness window
# (500 ms of SIMULATED time, i.e. 500/--time-scale ms of wall clock) trips the
# bench with "frames stale" through no fault of the state machine. Log every
# wall-clock stall over this threshold, with the GC collection counters, so a
# spurious trip can be traced to its cause instead of being blamed on load.
STALL_WARN_S = 0.040


def _gc_collections():
    return tuple(s["collections"] for s in gc.get_stats())


def report_stall(dt_wall, t_sim, prev_gc):
    """Call once per loop with the wall dt; returns the current GC counters."""
    cur = _gc_collections()
    if dt_wall > STALL_WARN_S:
        delta = tuple(c - p for c, p in zip(cur, prev_gc))
        # host= is time.perf_counter() at the end of the stall: the clock
        # run_scenario's witness stamps its frames with, so a gap in the
        # forwarded status frames can be laid against the sim's own stalls
        # (the charger stimulus premise, reviewer 2026-10-14)
        log.warning("STALL %.0f ms wall at sim t=%.0fs host=%.6f  gc "
                    "collections during it gen0/1/2=%s", dt_wall * 1000.0,
                    t_sim, time.perf_counter(), delta)
    return cur


def sp_record(fh, data, host):
    """--sp-log: one 'host<TAB>amps<TAB>hex' line for a page 01 received,
    nothing for any other page. host is perf_counter at recv, the witness's
    clock (run_scenario.hold_series_from_wire)."""
    if P.page_key(data) != P.PAGE_SETPOINT:
        return False
    fh.write("%.6f\t%.3f\t%s\n" % (host, P.dec_setpoint(data)[1], data.hex()))
    fh.flush()
    return True


class RepeatWall(object):
    """The wall time the charger model first stamped the override's repeat.
    The model stamps it on its own clock (Charger.repeat_seen_t, from the
    move into shared/models); the 4.1 stimuli count WALL seconds from it,
    because the interposer's repeat is 60 frames at 50 ms of its own clock
    at any --time-scale. seen() is called once a pass, after the frames are
    delivered, so the stamp is the pass's wall time."""

    def __init__(self):
        self.wall = None

    def seen(self, repeat_seen_t, now):
        if self.wall is None and repeat_seen_t is not None:
            self.wall = now
        return self.wall

    def since(self, now):
        return None if self.wall is None else now - self.wall


def build_parser():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    busmod.add_bus_args(ap, default_channel=busmod.CHARGER_SEGMENT,
                        help_role="the charger segment")
    busmod.add_bus_args(ap, default_channel=busmod.PHYSICS_SEGMENT,
                        prefix="phys-", help_role="the HV cable (physics link)")
    ap.add_argument("--pilot-duty", type=float, default=52.0,
                    help="J1772 control-pilot duty cycle %%. J1772 AC amps = "
                         "duty x 0.6, and the charger's DC ceiling works out at "
                         "duty x 8/26 (measured: 26 %% -> 8 A, 52 %% -> 16 A). "
                         "Sets --evse-a unless that is given explicitly.")
    ap.add_argument("--evse-a", type=float, default=None,
                    help="override the DC ceiling directly instead of deriving "
                         "it from --pilot-duty")
    ap.add_argument("--hold-a", type=float, default=6.0,
                    help="maxAvailableChargingCurrent in the complete/hold state")
    ap.add_argument("--time-scale", type=float, default=20.0)
    ap.add_argument("--fault-at", type=float, default=0.0,
                    help="inject an inverterFault this many simulated seconds "
                         "after charging starts (0 = never)")
    ap.add_argument("--fault-kind", default="inverter",
                    choices=("inverter", "buckboost", "hv_over", "over_temp"))
    ap.add_argument("--unplug-at", type=float, default=0.0,
                    help="pull the handle this many simulated seconds after "
                         "charging starts (0 = never): state 15 with "
                         "shutdownSource 11 and both connected flags cleared, "
                         "the way every captured hold actually ended")
    ap.add_argument("--pull", choices=sorted(PULLS), default="slow",
                    help="how fast every handle pull of the run is: the time "
                         "from the handle's button to the control pilot's "
                         "loss, %g s slow or %g s quick (shared/models, "
                         "charger.md). After a slow pull the charger wakes "
                         "again and the BMS starts again, the default (the "
                         "user, 2026-12-28); after a quick one the BMS stays "
                         "silent. It replaces vehicle_sim's "
                         "--bms-reset-on-pull"
                         % (PULLS["slow"], PULLS["quick"]))
    ap.add_argument("--replug-at", type=float, default=0.0,
                    help="spec 9 (A5): sim time to put the handle back in "
                         "after an unplug. A NEW session on the same run: the "
                         "pilot timer restarts from 0, which is the session "
                         "boundary the core sees when no VCU STAND_BY was "
                         "observed.")
    ap.add_argument("--pilot-start-min", type=int, default=0,
                    help="spec 9 (A3): start BELINV_chargePilotOnlineTime at "
                         "this many minutes, so the bench can produce 'the "
                         "board booted into a session already running' "
                         "without waiting out the real minutes. 2 or more "
                         "must keep the core in PASSTHROUGH.")
    ap.add_argument("--silent-at", type=float, default=0.0,
                    help="spec 9 (6.1): stop transmitting CAN frames at this "
                         "sim time. Past 20 s of silence the core takes a "
                         "session boundary that resets its working state but "
                         "must NOT clear SAFE.")
    ap.add_argument("--unplug-after-hold-s", type=float, default=0.0,
                    help="pull the handle this many simulated seconds after "
                         "the charger last entered mode 3 (0 = never). The "
                         "charger sees mode 3 only when nothing is rewriting "
                         "it, so in an override scenario this is 'N s after "
                         "the interposer released' -- the truck's own ending "
                         "of the hold the release leaves behind (spec 5, 9).")
    ap.add_argument("--fault-flag-lead-s", type=float, default=0.3,
                    help="how long the reported fault flag (mux 3) leads the "
                         "12 -> 15 edge on --fault-at; negative = it follows "
                         "the edge. Measured 2026-10-08: the flag rose 0.1-0.5 "
                         "s BEFORE the edge in 16 of 19 source-3 endings and "
                         "first showed on the page 0.3 s after it in 3")
    ap.add_argument("--pilot-reset-after-standby-s", type=float,
                    default=CHGM.PILOT_ZERO_AFTER_STANDBY_S,
                    help="spec 9 (2026-10-08): at a session's end the pilot "
                         "timer holds, then returns to 0 this long after the "
                         "VCM's STAND_BY (default %(default)s s, the charger "
                         "model's). Its frame comes every 1.0 s, so the 0 is "
                         "on the bus up to 1.0 s after that (spec 9: 0.2-1.3 "
                         "s in 29 of 30 corpus pulls, 15.7 s in one)")
    ap.add_argument("--stop11-at", type=float, default=0.0,
                    help="spec 9 (2026-10-08): stop this many simulated seconds "
                         "after charging starts with shutdownSource 11 and the "
                         "plug still IN (vehicleConnected stays 1), the "
                         "original Bel unit's behaviour (0 = never)")
    ap.add_argument("--fault-after-repeat-s", type=float, default=None,
                    help="spec 4.1 test stimulus (tester, 2026-10-16): inject "
                         "--fault-kind this many WALL seconds after the "
                         "override's repeat reaches the charger (its first "
                         "CHARGER page 00 after LOW_POWER). Inside the "
                         "repeat's 1 s, the trip's own repeat replaces it.")
    ap.add_argument("--pilot-reset-after-repeat-s", type=float, default=None,
                    help="spec 4.1 / 6.1 test stimulus (tester, 2026-10-16): "
                         "this many WALL seconds after the override's repeat "
                         "reaches the charger, the pilot timer steps back to "
                         "0, a session boundary (6.1), with the plug still in "
                         "and nothing else changed. The timer must be above "
                         "0 min by then, or it is no step (logged as such); "
                         "a session charging long enough to override always "
                         "is.")
    ap.add_argument("--unplug-after-repeat-s", type=float, default=None,
                    help="pull the handle this many WALL seconds after the "
                         "override's repeat reaches the charger (tester, "
                         "2026-10-16): ends a scenario soon after its "
                         "repeat.")
    ap.add_argument("--sp-log", default=None,
                    help="write every page 01 RECEIVED to this file, as "
                         "'host<TAB>amps<TAB>hex' (host = perf_counter at "
                         "recv): spec 9's hold on a board run is judged on "
                         "what reached the charger (run_scenario, "
                         "hold_series_from_wire; reviewer, 2026-10-15)")
    ap.add_argument("--debug", action="store_true")
    return ap


def make_charger(args, clock):
    """The pinned charger model, set from the command line. --evse-a None
    lets the model take the limit from --pilot-duty."""
    c = Charger(clock, evse_a=args.evse_a, hold_a=args.hold_a,
                pilot_duty=args.pilot_duty)
    c.pilot_start_min = args.pilot_start_min
    c.pilot_reset_after_standby_s = args.pilot_reset_after_standby_s
    c.fault_flag_lead_s = args.fault_flag_lead_s
    c.pilot_lost_s = PULLS[args.pull]
    return c


def main():
    busmod.install_break_handler()
    args = build_parser().parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s chg %(message)s", datefmt="%H:%M:%S")

    b = busmod.open_bus(args, default_channel=busmod.CHARGER_SEGMENT, logger=log)
    phys = busmod.open_bus(args, prefix="phys-",
                           default_channel=busmod.PHYSICS_SEGMENT, logger=log)
    clock = Clock()
    c = make_charger(args, clock)
    port = c.ports["pt"]

    t = 0.0
    charging_since = None
    next_phys = 0.0
    last_wall = time.time()
    gc_prev = _gc_collections()
    log.info("charger sim up (pilot %.0f%% -> %.1f A DC, hold=%.1f A, "
             "time-scale=%g)", args.pilot_duty, c.evse_a, args.hold_a,
             args.time_scale)
    fired = {"fault": False, "unplug": False}
    rep = RepeatWall()
    status_sent = [0]
    sp_fh = open(args.sp_log, "w") if args.sp_log else None
    try:
        while True:
            now = time.time()
            gc_prev = report_stall(now - last_wall, t, gc_prev)
            # a pass (shared/models/MODELS.md): the clock, the frames read,
            # the model's step, the stimuli, the frames due, the sends
            t = clock.advance(busmod.unfreeze(now - last_wall) * args.time_scale)
            last_wall = now

            while True:
                msg = b.recv(timeout=0.0)
                if msg is None:
                    break
                if busmod.is_error_frame(msg):  # the sims skip error frames (PCAN item 2)
                    continue
                if msg.arbitration_id == P.CMD_ID and len(msg.data) >= 8:
                    if sp_fh is not None:
                        sp_record(sp_fh, bytes(msg.data), time.perf_counter())
                port.deliver(Frame(t, msg.arbitration_id, bytes(msg.data),
                                   bool(msg.is_extended_id), "bus"))
            while True:
                msg = phys.recv(timeout=0.0)
                if msg is None:
                    break
                if msg.arbitration_id == busmod.PHYS_VOLTAGE_ID:
                    c.set_input("pack_v", busmod.decode_phys(bytes(msg.data)))

            c.step()

            if c.state == P.CHG_STATE_CHARGING and charging_since is None:
                charging_since = t
            # ONE-SHOT, per run and not per session. Both triggers are
            # keyed off `charging_since`, which --replug-at resets, so
            # without the latch the second session repeats the first
            # session's fault and unplug at the same offset -- which is
            # exactly the opposite of the A5 case (a charge that fails at
            # one handle and succeeds at another).
            if (args.fault_at and charging_since is not None
                    and not fired["fault"]
                    and t - charging_since >= args.fault_at
                    and not c.faults[args.fault_kind]):
                fired["fault"] = True
                c.inject_fault(args.fault_kind, t)
                log.warning("charger: INJECTED FAULT %s at t=%.0fs (flag "
                            "leads the state edge by %.2f s)",
                            args.fault_kind, t, c.fault_flag_lead_s)
            if (args.unplug_at and charging_since is not None
                    and not fired["unplug"]
                    and t - charging_since >= args.unplug_at):
                fired["unplug"] = True
                c.unplug(t)
            if (args.stop11_at and charging_since is not None
                    and not fired.get("stop11")
                    and t - charging_since >= args.stop11_at):
                fired["stop11"] = True
                c.stop11_t = t
                log.warning("charger: STOPPED with shutdownSource 11, plug "
                            "still in, at t=%.0fs", t)
            mono = time.monotonic()
            rep.seen(c.repeat_seen_t, mono)
            since_rep = rep.since(mono)
            if (args.fault_after_repeat_s is not None and since_rep is not None
                    and not fired.get("fault_rep")
                    and since_rep >= args.fault_after_repeat_s):
                fired["fault_rep"] = True
                c.inject_fault(args.fault_kind, t)
                log.warning("charger: INJECTED FAULT %s %.2f s (wall) after "
                            "the override's repeat began, at t=%.1fs (flag "
                            "leads the state edge by %.2f s)",
                            args.fault_kind, since_rep, t,
                            c.fault_flag_lead_s)
            if (args.pilot_reset_after_repeat_s is not None
                    and since_rep is not None
                    and not fired.get("pilot_rep")
                    and since_rep >= args.pilot_reset_after_repeat_s):
                fired["pilot_rep"] = True
                was = c.pilot_start_min + int(c.pilot_online_s // 60)
                c.pilot_online_s = 0.0
                c.pilot_start_min = 0
                # Worded to start as the post-STAND_BY reset's line does:
                # run_scenario's CHG_PILOT_BACK witness reads that prefix.
                log.warning("charger: PILOT TIMER BACK TO 0 (stepped back "
                            "from %d min) %.2f s (wall) after the override's "
                            "repeat began, plug still in, at t=%.1fs%s", was,
                            since_rep, t,
                            "" if was > 0 else " -- NOT A STEP: it was "
                            "already 0")
            if (args.unplug_after_repeat_s is not None
                    and since_rep is not None
                    and not fired.get("unplug_rep")
                    and since_rep >= args.unplug_after_repeat_s):
                fired["unplug_rep"] = True
                c.unplug(t)
            if (args.unplug_after_hold_s and c.low_power_since is not None
                    and t - c.low_power_since >= args.unplug_after_hold_s):
                c.unplug(t)
            if (args.replug_at and c.unplugged_t is not None
                    and t >= args.replug_at):
                c.replug(t)
                charging_since = None

            if t >= next_phys:
                for fid, data in phys_out(c):
                    phys.send(can.Message(arbitration_id=fid, data=data,
                                          is_extended_id=False))
                next_phys = t + PHYS_PERIOD

            # Spec 9 (6.1): --silent-at stops the charger transmitting
            # altogether, which is how the 20 s charger-silence boundary is
            # exercised. The model's `silent` keeps it running, so the
            # physics link and the vehicle side carry on; only the CAN
            # frames stop.
            if args.silent_at and t >= args.silent_at and not c.silent:
                c.silent = True
                log.warning("charger: GOING SILENT at t=%.0fs -- no further "
                            "CAN frames", t)

            c.emit()
            for f in port.drain():
                b.send(can.Message(arbitration_id=f.arb_id, is_extended_id=f.ext,
                                   data=f.data))
                if f.arb_id == 0x18FFD4C0:
                    status_sent[0] += 1

            time.sleep(0.0005)
    except KeyboardInterrupt:
        log.info("interrupted")
    finally:
        # every 0x18FFD4C0 handed to the bus, for the stimulus premise: a
        # gap the board did not cause loses no frame (run_scenario)
        log.info("status frames sent: %d (0x18FFD4C0)", status_sent[0])
        if sp_fh is not None:
            sp_fh.close()
        b.shutdown()
        phys.shutdown()


if __name__ == "__main__":
    main()
