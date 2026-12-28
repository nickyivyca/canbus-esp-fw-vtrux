"""
A truck-shaped rig to rehearse `vehicle_runner.py` against before the truck.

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

Run this in one terminal and vehicle_runner.py in another:

    python3.13 .../bench_vehicle.py --receiver counter
    python3.13 .../vehicle_runner.py --interface udp_multicast \\
        --channel 239.0.2.4 --port 43217 --live

THE MODELS ARE THE SHARED ONES (the gen-inhibit reviewer's batch of 2026-12-28,
item 2c; file map "Modeler", user 2026-12-28). The GENE MCU is
vtrux_models.gene's Gene, and the VCM's 0x051, 0x644 and 0x617 are
vtrux_models.vcm's VCM with a GenCommand, at the "shared/models" pin, loaded by
bench/gi_core_pin.py's use_models(), which refuses a wrong or changed checkout.
This file is now only the bus part, the tester's: it opens the segment, runs the
passes of the models' interface (shared/models/MODELS.md, "A pass") on the
host's clock, sends what the models make, and gives the Gene what others put on
the segment. Each pass steps and emits the VCM first and gives its frames to the
Gene, then steps and emits the Gene (gene.md: the inverter gets the VCM's frame
in the pass that made it).

What changed from the old Gene class and VCM schedule here, by the modeler's
fixes (gene.md "Defects of the old code, fixed since the move"):
  D1  --receiver per_frame acts on every frame; it used to act only on the
      newest one, at the tick, as `last` does.
  D3  0x644 and 0x617 are the VCM's. 0x644 B6 says whether the VCM commands
      cranking torque, not the inverter's state. With --latch-on-dup, 0x617
      B7 stays 0xC8 (no fault); it used to go to 0xCA. Only 0x471 stops, so
      vehicle_runner.py's LATCHED verdict now rests on the silent 0x471.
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
from vtrux_models.gene import Gene
from vtrux_models.vcm import GenCommand, VCM

# -- clock ------------------------------------------------------------------
# The models' HostClock reads time.perf_counter(): QueryPerformanceCounter() on
# Windows and clock_gettime(MONOTONIC) on Linux, monotonic and sub-microsecond on
# both. time.monotonic() is GetTickCount64() on Windows, 15.625 ms resolution,
# coarser than the 10 ms slot this tool has to hit (measured on the Windows
# laptop, 2026-09-06).

SEGMENT = "239.0.2.4"
PORT = 43217
CMD = 0x051
PT_EXT = 0x18EFC000          # so the "extended frames present" check passes
PT_EXT_PERIOD_S = 0.100
MAX_SLEEP_S = 0.002          # the longest sleep between passes
MINE_KEEP_S = 0.5            # how long a sent 0x051 is kept to know its loopback


def to_msg(f):
    return can.Message(arbitration_id=f.arb_id, is_extended_id=f.ext,
                       data=f.data, dlc=len(f.data))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--receiver", default="counter",
                    choices=("counter", "last", "per_frame"))
    ap.add_argument("--latch-on-dup", action="store_true")
    ap.add_argument("--no-start", action="store_true")
    ap.add_argument("--start-at", type=float, default=12.0,
                    help="s after launch that the VCM tries to start the engine")
    ap.add_argument("--gen-seconds", type=float, default=8.0,
                    help="how long the VCM keeps the generator loaded")
    ap.add_argument("--duration", type=float, default=90.0)
    ap.add_argument("--channel", default=SEGMENT)
    ap.add_argument("--port", type=int, default=PORT)
    a = ap.parse_args()

    b = busmod.open_bus(argparse.Namespace(transport="virtual",
                                           channel=a.channel, port=a.port,
                                           bitrate=500000),
                        receive_own_messages=False)
    clock = HostClock()
    cmd = GenCommand(start_at=a.start_at, gen_seconds=a.gen_seconds,
                     start=not a.no_start)
    vcm = VCM(clock, gen_command=cmd)
    gene = Gene(clock, receiver=a.receiver, latch_on_dup=a.latch_on_dup)
    print("bench vehicle on %s:%d  receiver=%s latch_on_dup=%s start_at=%s"
          % (a.channel, a.port, a.receiver,
             a.latch_on_dup, "never" if a.no_start else a.start_at))

    # This transport loops our own frames back to us, so every frame we send
    # would otherwise reach the modelled inverter twice -- which looks exactly
    # like a duplicate rolling counter and made --latch-on-dup fire before the
    # runner had even connected.
    mine = {}
    next_ext = 0.0
    next_print = 2.0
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
            vcm.step()                                     # 3-5. the VCM first
            vcm.emit()
            for f in vcm.ports["pt"].drain():
                b.send(to_msg(f))
                if f.arb_id == CMD:
                    mine[f.data] = t
                    gene.ports["pt"].deliver(f)            # the real VCM frame reaches it too
            if len(mine) > 64:
                mine = {k: v for k, v in mine.items() if t - v < MINE_KEEP_S}
            gene.step()                                    # then the inverter
            gene.emit()
            for f in gene.ports["pt"].drain():
                b.send(to_msg(f))
            if t >= next_ext:
                b.send(can.Message(arbitration_id=PT_EXT, is_extended_id=True,
                                   data=bytes(8), dlc=8))
                next_ext += PT_EXT_PERIOD_S
                while next_ext <= t:
                    next_ext += PT_EXT_PERIOD_S
            if t >= next_print:
                next_print += 2.0
                print("\r  t=%6.1f  vcm_cmd=%6d  gene_tq=%6d  rpm=%5d  "
                      "accepted=%d %s" % (t, cmd.command(t - cmd.t0)[0],
                                          int(round(gene.torque)), int(round(gene.rpm)),
                                          gene.accepted, "LATCHED" if gene.latched else ""),
                      end="", flush=True)
            due = min(x for x in (vcm.next_due(), gene.next_due(), next_ext) if x is not None)
            wait = due - t
            if wait > 0:
                time.sleep(min(MAX_SLEEP_S, wait))
    except KeyboardInterrupt:
        pass
    finally:
        print("\nbench vehicle stopping. accepted=%d latched=%s"
              % (gene.accepted, gene.latched))
        b.shutdown()


if __name__ == "__main__":
    main()
