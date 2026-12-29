"""
A simulated truck to rehearse `vehicle_runner.py` against before the truck.

Puts a realistic slice of the powertrain bus on a virtual segment -- enough
that the runner's content-based bus identification passes, its monitor has
every signal it looks for, and its verdict logic can be exercised against all
three outcomes we care about telling apart:

  --receiver counter | last | per_frame
        how the modelled GENE MCU consumes 0x051. `counter` validates the
        rolling counter (the inhibit wins outright); `last` obeys the newest
        frame; `per_frame` acts on all of them.

  --latch-on-dup
        the pessimistic case. The modelled inverter notices a repeated
        counter, decides the bus is misbehaving, latches a fault, stops
        transmitting 0x471 and never comes back. This is what "generator
        inverter latched a bad CAN state" would look like, and it exists so
        you can confirm the runner reports LATCHED rather than success before
        you find out on the vehicle.

  --no-start
        the VCM never tries to start the engine, so the runner should report
        NOT TESTED rather than claiming a win it did not earn.

  --fault-at SEC [--fault-until SEC]
        from SEC after launch the VCM reports a fault, 0x617 B7 = 0xCA, until
        --fault-until (default: for good). The runner must disarm on it. The
        flag changes that one byte only: the model's VCM goes on asking for the
        engine, and the truck's does not (vcm.md, "The fault flag").

  --status-until SEC
        0x617 is not sent from SEC after launch on (0: never sent). The runner
        must not arm without a fresh one, and must disarm when it goes stale.
        This file leaves the model's frame out; the model still makes it.

  --status-gap SEC LEN
        one gap in 0x617: the last one before SEC after launch, and then none
        until LEN seconds after that one. The model's period is 0.1 s, so LEN
        is met to the nearest 0.1 s. Left out in the same way.

  --silent SEC LEN
        the whole bus is silent for LEN seconds from SEC after launch: this
        file sends nothing. The models go on, so the truck is as it was when
        the bus comes back.

  --command-until SEC
        0x051 is not sent from SEC after launch on, and all else is. Left out
        in the same way as 0x617: the modelled inverter still gets the VCM's.

Run this in one terminal and vehicle_runner.py in another:

    python3.13 .../bench_vehicle.py --receiver counter
    python3.13 .../vehicle_runner.py --interface udp_multicast \\
        --channel 239.0.2.4 --port 43217 --live

THE MODELS ARE THE SHARED ONES (the gen-inhibit reviewer's batch of 2026-12-28,
item 2c; file map "Modeler", user 2026-12-28), at the "shared/models" pin, loaded
by bench/gi_core_pin.py's use_models(), which refuses a wrong or changed
checkout. From tag 2026.12.28.11 they are vtrux_models.genset's GenSet: the VCM
with its GenCommand (0x051, 0x644, 0x617, 0x5A0), the GENE MCU (Gene) and the
engine (Engine), wired by the shaft and the throttle wire (shared/models/
MODELS.md, "The generator set"). This file is only the bus part, the tester's: it
opens the segment, runs GenSet's passes on the host's clock, sends what the models
make, and gives the Gene what others put on the segment.

From tag 2026.12.28.6 (the gen-inhibit reviewer, 2026-12-28) the VCM asks as the
truck's does: crank stages with a peak of 1736 counts, a failed start tried
again about 10 s later, and the count of failed starts on 0x5A0, which the
model sends. --stop-at replaced --gen-seconds, as in the model.

From tag 2026.12.28.11 the shaft turns by the engine's own model, and the VCM
finds the load's torque with its speed loop. The load is what the truck's driving
asks for, two inputs of the VCM (LOAD_PCT, LOAD_RPM). It counts from 5 s after a
start. The model used to ask for a fixed -1200 counts there, at 1500 rpm.

From tag 2026.12.29.2 the engine's state at a closed throttle has no default. Here it
is the normal one (EXTRA_FUEL).

What changed from the old Gene class and VCM schedule here, by the modeler's
fixes (gene.md "Defects of the old code, fixed since the move"):
  D1  --receiver per_frame acts on every frame; it used to act only on the
      newest one, at the tick, as `last` does.
  D3  0x644 and 0x617 are the VCM's. 0x644 B6 says whether the VCM commands
      cranking torque, not the inverter's state. With --latch-on-dup, 0x617
      B7 stays 0xC8 (no fault); it used to go to 0xCA. Only 0x471 stops, so
      vehicle_runner.py's LATCHED verdict now rests on the silent 0x471. Its
      disarm on 0xCA is rehearsed with --fault-at (bench/test_rehearsal.py).
  D4  the latch fires only on a counter equal to the one of the frame before
      it on the bus; it used to fire also when a strict receiver's count came
      round to the last frame it took.
The 0x18EFC000 frame every 100 ms, which only makes the runner's "extended
frames present" check pass, stays here.
"""
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))
sys.path.append(str(_HERE / "bench"))

import argparse
import time

import can
import gi_vbus as busmod
import gi_core_pin
try:
    gi_core_pin.use_models()
except gi_core_pin.Refused as e:
    raise SystemExit("bench_vehicle: %s" % e)
from vtrux_models import Frame, HostClock
from vtrux_models.genset import GenSet
from vtrux_models.vcm import GenCommand

# -- clock ------------------------------------------------------------------
# The models' HostClock reads time.perf_counter(): QueryPerformanceCounter() on
# Windows and clock_gettime(MONOTONIC) on Linux, monotonic and sub-microsecond on
# both. time.monotonic() is GetTickCount64() on Windows, 15.625 ms resolution,
# coarser than the 10 ms slot this tool has to hit (measured on the Windows
# laptop, 2026-09-06).

SEGMENT = "239.0.2.4"
PORT = 43217
CMD = 0x051
STATUS = 0x617               # the VCM's fault flag, B7
STATUS_PERIOD_S = 0.100      # the model's period of it
PT_EXT = 0x18EFC000          # so the "extended frames present" check passes
PT_EXT_PERIOD_S = 0.100
# The load on an engine that runs. At this throttle, 65 counts, the VCM expects
# about 149 Nm of the engine (speed_loop.py), so it asks for about -1200 counts.
LOAD_PCT, LOAD_RPM = 25.5, 1500
EXTRA_FUEL = False           # the ECM's state at a closed throttle: the normal one
MAX_SLEEP_S = 0.002          # the longest sleep between passes
# The most host time one pass counts. After a pass more than 80 ms late (8 slots)
# the Gene starts its 10 ms slots anew from that moment, while the VCM keeps its
# grid. The two then stay out of phase for the rest of the run, and with
# --receiver last the phase decides whose frame is the newest at the Gene's tick
# (seen 2026-12-28: the same scenario gave INHIBIT FAILED and INHIBIT LEAKED).
MAX_GAP_S = 0.050
MINE_KEEP_S = 0.5            # how long a sent 0x051 is kept to know its loopback


def to_msg(f):
    return can.Message(arbitration_id=f.arb_id, is_extended_id=f.ext,
                       data=f.data, dlc=len(f.data))


def seconds_or_never(text):
    return None if text == "never" else float(text)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--receiver", default="counter",
                    choices=("counter", "last", "per_frame"))
    ap.add_argument("--latch-on-dup", action="store_true")
    ap.add_argument("--no-start", action="store_true")
    ap.add_argument("--start-at", type=float, default=12.0,
                    help="s after launch that the VCM tries to start the engine")
    ap.add_argument("--stop-at", type=seconds_or_never, default=20.0,
                    help="s after launch from which the VCM asks no more and "
                         "stops an engine that runs, or 'never' (default 20)")
    ap.add_argument("--fault-at", type=float, default=None,
                    help="s after launch from which 0x617 B7 reads 0xCA "
                         "(default: never)")
    ap.add_argument("--fault-until", type=float, default=None,
                    help="s after launch from which it reads 0xC8 again "
                         "(default: never); needs --fault-at")
    ap.add_argument("--status-until", type=float, default=None,
                    help="s after launch from which 0x617 is not sent, 0 for "
                         "never sent (default: always sent)")
    ap.add_argument("--status-gap", type=float, nargs=2, default=None,
                    metavar=("SEC", "LEN"),
                    help="one gap of LEN s in 0x617, from its last frame "
                         "before SEC after launch (default: none)")
    ap.add_argument("--silent", type=float, nargs=2, default=None,
                    metavar=("SEC", "LEN"),
                    help="nothing at all is sent for LEN s from SEC after "
                         "launch (default: none)")
    ap.add_argument("--command-until", type=float, default=None,
                    help="s after launch from which 0x051 is not sent "
                         "(default: always sent)")
    ap.add_argument("--duration", type=float, default=90.0)
    ap.add_argument("--channel", default=SEGMENT)
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()
    command = dict(start_at=a.start_at, stop_at=a.stop_at,
                   start=not a.no_start, fault_at=a.fault_at,
                   fault_until=a.fault_until)
    try:
        GenCommand(**command)
    except ValueError as e:                 # before the bus is opened
        ap.error(str(e))

    b = busmod.open_bus(argparse.Namespace(transport="virtual",
                                           channel=a.channel, port=a.port,
                                           bitrate=500000),
                        receive_own_messages=False)
    clock = HostClock(max_gap_s=MAX_GAP_S)
    gs = GenSet(clock, gen_command=command,
                gene=dict(receiver=a.receiver, latch_on_dup=a.latch_on_dup),
                extra_fuel=EXTRA_FUEL)
    vcm, gene, cmd = gs.vcm, gs.gene, gs.vcm.gen_command
    vcm.set_input("load_throttle_pct", LOAD_PCT)
    vcm.set_input("load_ref_rpm", LOAD_RPM)
    print("bench vehicle on %s:%d  receiver=%s latch_on_dup=%s start_at=%s "
          "stop_at=%s fault_at=%s fault_until=%s status_until=%s status_gap=%s silent=%s "
          "command_until=%s"
          % (a.channel, a.port, a.receiver,
             a.latch_on_dup, "never" if a.no_start else a.start_at,
             "never" if a.stop_at is None else a.stop_at,
             "never" if a.fault_at is None else a.fault_at,
             "never" if a.fault_until is None else a.fault_until,
             "always" if a.status_until is None else a.status_until,
             "none" if a.status_gap is None else "%g+%g" % tuple(a.status_gap),
             "never" if a.silent is None else "%g+%g" % tuple(a.silent),
             "always" if a.command_until is None else a.command_until))

    # This transport loops our own frames back to us, so every frame we send
    # would otherwise reach the modelled inverter twice -- which looks exactly
    # like a duplicate rolling counter and made --latch-on-dup fire before the
    # runner had even connected.
    mine = {}
    next_ext = 0.0
    next_print = 2.0
    gap = a.status_gap                                     # [SEC, LEN] until it is over
    last_status = None                                     # when 0x617 was last sent

    def send(msg):
        """True if it was sent."""
        if msg.arbitration_id == CMD and a.command_until is not None and t >= a.command_until:
            return False
        if a.silent is None or not 0 <= t - a.silent[0] < a.silent[1]:
            b.send(msg)
            return True
        return False

    try:
        while True:
            clock.tick()                                   # 1. the clock
            t = clock.now()
            if t > a.duration:
                break
            while True:                                    # 2. what others sent
                m = b.recv(timeout=0.0)
                if m is None:
                    break
                if m.arbitration_id == CMD and len(m.data) >= 6:
                    key = bytes(m.data)
                    if mine.pop(key, None) is not None:
                        continue
                    gene.ports["pt"].deliver(Frame(t, m.arbitration_id, key,
                                                   m.is_extended_id, "bus"))
            for f in gs.run_pass():                        # 3-5. the models
                if f.arb_id == STATUS and a.status_until is not None and t >= a.status_until:
                    continue
                if f.arb_id == STATUS:
                    if gap and t >= gap[0] and last_status is not None:
                        if t - last_status < gap[1] - STATUS_PERIOD_S / 2:
                            continue
                        gap = None
                    last_status = t
                if send(to_msg(f)) and f.arb_id == CMD:
                    mine[f.data] = t                       # the Gene has it already
            if len(mine) > 64:
                mine = {k: v for k, v in mine.items() if t - v < MINE_KEEP_S}
            if t >= next_ext:
                send(can.Message(arbitration_id=PT_EXT, is_extended_id=True,
                                 data=bytes(8), dlc=8))
                next_ext += PT_EXT_PERIOD_S
                while next_ext <= t:
                    next_ext += PT_EXT_PERIOD_S
            if t >= next_print:
                next_print += 2.0
                print("\r  t=%6.1f  vcm=%-4s cmd=%6d  gene_tq=%6d  rpm=%5d  "
                      "failed_starts=%d accepted=%d %s"
                      % (t, cmd.stage, cmd.torque(t), int(round(gene.torque)),
                         int(round(gene.rpm)), vcm.failed_starts, gene.accepted,
                         "LATCHED" if gene.latched else ""),
                      end="", flush=True)
            due = min(x for x in (vcm.next_due(), gene.next_due(), next_ext) if x is not None)
            wait = due - t
            if wait > 0:
                time.sleep(min(MAX_SLEEP_S, wait))
    except KeyboardInterrupt:
        pass
    finally:
        print("\nbench vehicle stopping. accepted=%d latched=%s requests=%d "
              "failed_starts=%d rpm=%d"
              % (gene.accepted, gene.latched, cmd.requests, vcm.failed_starts,
                 int(round(gene.rpm))))
        b.shutdown()


if __name__ == "__main__":
    main()
