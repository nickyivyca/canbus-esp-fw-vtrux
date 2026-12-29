"""Replay real captures into the bench, at accelerated rates.

Three ways to use a log, cheapest first:

  offline   `replay_offline()` drives machine.py directly with no CAN at all.
            Deterministic, as fast as the file reads, and the right tool for
            regression: it can assert that every forwarded byte is identical to
            what the truck actually sent.

  half      `vehicle_sim.py --mode replay` puts the captured VCU + BMS frames on
            the vehicle segment. The interposer and charger_sim run live and
            react to genuine truck traffic. Use `--speed` to accelerate.

  tap       `replay_to_bus()` with BOTH id sets pushes both sides onto one
            segment so a listener sees the whole original conversation.

The captures are read by shared/models' reader, fidelity/captures.py
(shared_pin.use_captures; 2026-12-28), each named in capture_pins.CAPTURES:
from the CAN log archive as canarchive://vtrux/<log name>, or as a raw file
for the one log the archive does not hold. A capture that is not its pin is
refused before a frame of it is used. Reading the archive needs
CANARCHIVE_LOCAL or CANARCHIVE_SSH in the environment (can-tools'
canbench/archive/remote.py describes them), numpy and pyarrow.

Bus selection is by CONTENT, never by channel number -- channel numbers vary
per capture with dongle insertion order. The powertrain bus is identified by
its anchor IDs (0x051, the BMS 0x4xx cluster and the J1939 charger family),
by the reader's choose_pt_bus: exactly one channel may carry them, and at
least 5 of the 8.

TIME is whole microseconds, as the archive holds it; the core's millisecond
clock is those microseconds // 1000. Until 2026-12-28 the times were decimal
fractions multiplied by 1000 and cut, so about 3 % of the frames, those on an
exact millisecond, were fed 1 ms early.
"""

import hashlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import can

import capture_pins
import machine as M

CMD_ID = 0x18EFC000

VEHICLE_IDS = {CMD_ID, 0x410, 0x411, 0x412, 0x420, 0x430, 0x440,
               0x050, 0x596, 0x600, 0x644, 0x649}
CHARGER_IDS = {0x18FFD4C0, 0x18FFD5C0, 0x18FFD6C0, 0x18FFD7C0,
               0x18FFD8C0, 0x18FFD9C0, 0x18FFDAC0, 0x18FFDBC0}
# The charge-control ids: what regress.py's cases and the evap80 trace feed
# the core. Every known id but four of the charger's, which the core forwards
# and reads nothing from. The filter that cut the big captures down until
# 2026-12-28 kept these.
CHARGE_CONTROL_IDS = VEHICLE_IDS | {0x18FFD4C0, 0x18FFD7C0, 0x18FFD8C0,
                                    0x18FFD9C0}


def open_capture(name):
    """The capture `name` of capture_pins.CAPTURES, read and checked against
    its pin by the shared reader -> its Capture. The reader's CaptureError
    when there is no such pin, or the capture is not it."""
    import shared_pin
    reader = shared_pin.use_captures()
    pin = capture_pins.CAPTURES.get(name)
    if pin is None:
        raise reader.CaptureError("%s: no pin in capture_pins.CAPTURES (spec "
                                  "9.1)" % name)
    return reader.read(name, pin)


CHUNK = 1 << 16          # records turned into frames at a time


def iter_pt(cap, bus, ids):
    """(t_us, arb_id, is_extended, data) of a Capture's frames on channel
    `bus` with an id in `ids`, in the log's order. t_us is whole
    microseconds from the first of them."""
    import numpy as np
    r = cap.recs
    want = np.array(sorted(ids), "<u4")
    t0 = None
    for i in range(0, len(r), CHUNK):
        part = r[i:i + CHUNK]
        part = part[(part["bus"] == bus) & np.isin(part["id"], want)]
        if not len(part):
            continue
        if t0 is None:
            t0 = int(part["t"][0])
        for t, arb, flags, size, data in zip(
                part["t"].tolist(), part["id"].tolist(),
                part["flags"].tolist(), part["size"].tolist(),
                part["data"].tolist()):
            yield t - t0, arb, bool(flags & 1), bytes(data)[:size & 15]


def replay_to_bus(cap, bus, ids, speed=1.0, bus_filter=None, logger=None,
                  start_s=0.0, end_s=None):
    """Push a Capture's frames onto a live bus, preserving relative timing.

    speed = 1.0 real time, 60.0 sixty-times faster, 0 = as fast as possible.
    """
    if bus_filter is None:
        bus_filter, why = cap.pt_bus()
        if logger:
            logger.info("replay: powertrain bus: %s", why)
    wall0 = time.time()
    sent = 0
    for t_us, arb, ext, data in iter_pt(cap, bus_filter, ids):
        t = t_us / 1e6
        if t < start_s:
            continue
        if end_s is not None and t > end_s:
            break
        if speed:
            due = wall0 + (t - start_s) / speed
            lag = due - time.time()
            if lag > 0:
                time.sleep(lag)
        bus.send(can.Message(arbitration_id=arb, is_extended_id=ext, data=data))
        sent += 1
        if logger and sent % 200000 == 0:
            logger.info("replay: %d frames, t=%.0fs", sent, t)
    if logger:
        logger.info("replay complete: %d frames, %.0f s of capture in %.1f s wall",
                    sent, t if sent else 0.0, time.time() - wall0)
    return sent


def replay_offline(cap, core, bus_filter=None, progress=None,
                   start_s=0.0, end_s=None, ids=None):
    """Drive an InterposerCore straight from a Capture. No CAN, no timing.
    `ids`: the ids fed to it, every known one by default.

    Returns a dict with the forwarded-stream comparison, which is what the
    regression scenarios assert on:

        frames_in        frames fed to the core
        to_charger       frames the core emitted toward the charger
        to_vehicle       frames the core emitted toward the vehicle
        modified         forwarded frames whose bytes differ from the input
        synthesized      frames the core originated (the release burst)
        first_modified   (t_s, hex_in, hex_out) of the first modification
        events           the core's own event log
        bus_why          how the powertrain bus was chosen (the reader's
                         choose_pt_bus)
        stimulus_sha256  sha256 over every frame fed to the core, as fed
                         (ms time, id, extended flag, data) -- the spec 9.1
                         pin of the input (capture_pins.py)
        states           [(t_ms, state name)]: the core's state when the
                         first frame is fed, then every change, sampled
                         after each frame and each tick. Read from
                         core.state, not from the event log, so a state
                         change the core does not log is still seen.
    """
    bus_why = "channel %s, given by the caller" % bus_filter
    if bus_filter is None:
        bus_filter, bus_why = cap.pt_bus()
    if ids is None:
        ids = VEHICLE_IDS | CHARGER_IDS
    res = dict(frames_in=0, to_charger=0, to_vehicle=0, modified=0,
               synthesized=0, first_modified=None, events=None,
               bus=bus_filter, bus_why=bus_why, stimulus_sha256=None,
               states=[])
    stim = hashlib.sha256()
    last_tick_ms = -1
    last_state = None

    def sample(t_ms):
        nonlocal last_state
        if core.state != last_state:
            last_state = core.state
            res["states"].append((t_ms, M.STATE_NAMES[core.state]))

    for t_us, arb, ext, data in iter_pt(cap, bus_filter, ids):
        t = t_us / 1e6
        if t < start_s:
            continue
        if end_s is not None and t > end_s:
            break
        t_ms = t_us // 1000
        if last_state is None:
            sample(t_ms)                 # the state the capture starts in
        res["frames_in"] += 1
        stim.update(b"%d %x %d %s\n" % (t_ms, arb, 1 if ext else 0,
                                         bytes(data).hex().encode()))
        if arb in CHARGER_IDS:
            out = core.on_charger_frame(arb, ext, data, t_ms)
        else:
            out = core.on_vehicle_frame(arb, ext, data, t_ms)
        for side, oid, oext, odata in out:
            if side == M.TO_CHARGER:
                res["to_charger"] += 1
            else:
                res["to_vehicle"] += 1
            if oid == arb and odata != data:
                res["modified"] += 1
                if res["first_modified"] is None:
                    res["first_modified"] = (t, data.hex(" "), odata.hex(" "))
        sample(t_ms)
        # tick at most once per simulated 10 ms
        if t_ms - last_tick_ms >= 10:
            last_tick_ms = t_ms
            for side, oid, oext, odata in core.tick(t_ms):
                res["synthesized"] += 1
            sample(t_ms)
        if progress and res["frames_in"] % progress == 0:
            print("  ...%d frames, t=%.0fs, state=%s"
                  % (res["frames_in"], t, M.STATE_NAMES[core.state]))
    res["events"] = list(core.events)
    res["stimulus_sha256"] = stim.hexdigest()
    return res
