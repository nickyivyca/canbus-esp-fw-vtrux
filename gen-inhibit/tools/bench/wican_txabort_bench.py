#!/usr/bin/env python3
"""What does the C3's TWAI abort command actually DO? Spec 5.2 item 9.

    python3.13 -B gen-inhibit/tools/bench/wican_txabort_bench.py

THE ANALYSIS IS SHARED (the gen-inhibit reviewer's batch of 2026-12-02, item 1). The alert
words, the echo check (verify_echo, ECHO_KEYS), the arguments (probe_args) and the answer record
(answer_record), the witness's four reading methods (WitnessRows), each trial's outcome
(classify), the join by trial number (join_phase) and the phase's summary with its stop
conditions (summarise) are shared/twai_port's probe_analysis/txabort_analysis.py, moved there
unchanged from this file at gen-inhibit/main 74555175 by the charge-interposer tester, 2026-11-28.
They are loaded from the checkout of the tag the "shared/twai_port" entry of
firmware/shared_pins.json pins, checked through git (gi_core_pin.use_probe_analysis); a refused
pin refuses the run (exit 2) before anything is opened. What stays here is the transport and the
bench: the HTTP calls and the status page, the witness's capture thread, the flood, the adapters'
open order and the record's file, which names the probe_analysis folder. Tested by
test_wican_txabort_bench.py (the transport) and by txabort_analysis's own test (56 checks, 39
mutants).

Needs the TWAI_PORT_TXABORT_PROBE measurement build on the device (build-txabort;
GI_INSTRUMENT_TXABORT until port step 1c moved the probe to vtrux/twai_port, T13).
The shipping image has no /gi_txabort endpoint and E3 refuses any image that does.

WHY IT EXISTS. Spec 5.2 specifies a transmit scheduler that preempts a telemetry
frame by aborting it, and item 9 requires the hardware's behaviour to be measured
BEFORE the scheduler is built on it and before the emulator models it. Four
questions, in the spec's words: does an abort remove a frame awaiting
arbitration; is an abort during transmission a no-op with the frame completing;
what does the driver then report (alerts, `msgs_to_tx`, its internal count); and
how long does the buffer take to become free.

TWO PREDICTIONS, RECORDED BEFORE THE RUN so the measurement can refute them
rather than be read as confirming whatever it shows. Both come from
`twai_ll_set_cmd_abort_tx()` in ESP-IDF v5.4.1, which is documented as aborting
frames awaiting TX, leaving a frame already being transmitted alone, setting the
Transmission Complete Status bit AUTOMATICALLY, and not retrying on error:

  1. The driver's ISR decides TX_SUCCESS versus TX_FAILED from exactly that TCS
     bit, so an abort should be reported as a SUCCESSFUL transmission of a frame
     that never reached the wire. If that holds, the scheduler can never take a
     completion at face value -- which is what spec 5.2 item 5 exists for.
  2. "Will not automatically retry" means an abort latched while the frame is in
     its ARBITRATION field, where the frame then loses, should drop it with no
     retry. So "the controller was transmitting" and "the frame never reached the
     wire" can both be true at once. That is a legitimate fourth outcome, not the
     instrument disagreeing with the witness, and `fake_twai` will have to model
     it. Raised by the reviewing session, 2026-09-27.

THE DEVICE CANNOT BE ITS OWN WITNESS HERE. Whether a frame reached the wire is
precisely what is in question, and the device's own report is the thing under
test. So every trial frame carries its trial number in the payload (bytes 0-1,
little-endian, with the tag AB 7E in bytes 2-3; the follow-up transmit carries
AB 7F) and an independent adapter decides whether that number appeared. A trial
is joined to its witness row by that number and never by timing or order.

    PCAN     the arbitration flood, and an ACKing node
    Kvaser   the witness, hardware timestamps
    IXXAT    a second witness, optional (--no-ixxat to skip)

WHY THE PCAN FLOODS AND NOT THE IXXAT. `e4_rig_calibration` has the IXXAT
delivering 47,012 / 0 / 4,860 of 70,936 frames in three sustained arms, while the
PCAN sustained 2364.6 fps for 30 s with 0 refused. The IXXAT stays a witness.

AND WHY THE FLOOD IS NOT THE MECHANISM. Saturating 500 kbit/s with DLC-8 frames
takes roughly 3700-4300 frames a second, and nothing measured on this bench
establishes that the PCAN reaches it. The 2364.6 fps figure is the rate of a
*paced replay at a capture's recorded timing*, not the adapter's ceiling, so it
bounds neither direction -- which is precisely why bus load cannot be the thing
the case rests on. The `held` phase uses the firmware's RS gate instead: submit on
the RS 0 -> 1 edge, the START of another node's frame, so ours cannot begin before
that frame's EOF and the intermission. "Still awaiting at the abort" then follows
from CAN framing rather than from hitting a window, and the flood only has to be
dense enough for edges to come along. The reviewing session caught both errors,
2026-09-27: an earlier version of this script would have read "was pending" off
`arb_lost` after the fact, and the first gate tested the RS *level*, which passes
at the tail of a frame and would have mislabelled those trials as gated.

AT LEAST ONE NODE MUST ACK. With no acknowledging node the controller treats
every frame as a failed transmission and retransmits it, and then `free_us`,
`mtx0_us` and the alert word all describe retransmission rather than abort. The
adapters are opened in normal mode for that reason, and phase `quiet` records
what is actually on the segment before anything else runs.

PCAN IS OPENED FIRST, always. A bus already open while another is still opening
buffers traffic throughout and then delivers the backlog in a burst, which two
sessions independently mistook for the Kvaser duplicating frames (see
`diag_duplicate_crosscheck.py`). Open order, then a 2 s settle and drain.

THE RUN

    quiet    Nothing transmits. Every ID on the segment, so "the bus was idle" is
             a measurement rather than an assumption.
    control  phase=control. Abort an empty buffer.
    noabort  phase=noabort on an idle bus. A genuine completion's signature.
    idle     phase=abort, gate=off, sweep 0..400 us on an idle bus. The
             during-transmission case and the abort-versus-completion race.
    held     phase=abort, gate=rs, short fixed delay, PCAN flooding. Guaranteed
             awaiting arbitration.
    contend  phase=abort, gate=off, short sweep, PCAN flooding. Submits land at
             random phases relative to the flood, which is what produces the
             arbitration-loss outcome of prediction 2.

Rows are classified by the ACHIEVED abort delay the device reports, never by the
requested one: a trial that was preempted landed at a different delay and is
still a valid point there, whereas filing it under the request would put it in a
bin it never occupied.
"""

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

import can
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)
import page_answer as PA  # noqa: E402  a page without the worker's values (spec 11, 2026-12-29)

HOST = "192.168.80.1"
BITRATE = 500000
SETTLE_S = 2.0

# The arbitration flood. Numerically far below 0x7FE, so every one of these beats
# the trial frame, and clear of every ID gen_inhibit reads (0x050, 0x051, 0x054,
# 0x411, 0x440, 0x471, 0x592, 0x617, 0x639) so nothing in the firmware reacts to
# the flood itself.
FLOOD_IDS = (0x300, 0x301, 0x302)

HERE = os.path.dirname(os.path.abspath(__file__))
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
_T = []                     # txabort_analysis, once loaded (analysis())


def analysis():
    """shared/twai_port's probe_analysis/txabort_analysis.py from the pinned checkout, checked through
    git (gi_core_pin.use_probe_analysis) before the import. gi_core_pin.Refused if the pin is refused."""
    if not _T:
        sys.path.insert(0, HERE)
        import gi_core_pin
        gi_core_pin.use_probe_analysis()
        import txabort_analysis
        _T.append(txabort_analysis)
    return _T[0]


# ------------------------------------------------------------------ device ----

def http(path, method="GET", timeout=120.0):
    req = urllib.request.Request("http://%s%s" % (HOST, path), method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def gi_status():
    _s, b = http("/gen_inhibit")
    return json.loads(b)


def device_id(page):
    """The running image for the record: /gen_inhibit's elf_sha256 (spec 11, the page names
    the binary it runs). NEVER /check_status (reviewer, 2026-10-20): it answers with the
    device's config, credentials included. Until 2026-10-25 the record's device and
    device_after held git_version and batt_voltage from it; the battery voltage is on no
    other page, so it is no longer recorded."""
    return {"elf_sha256": page.get("elf_sha256")}


def run_probe(phase, **kw):
    """One POST /gi_txabort: the arguments from txabort_analysis.probe_args, joined with "&", and the
    answer checked against them by txabort_analysis.answer_record (verify_echo raises SystemExit on
    any difference: the check that closes the silent-default class)."""
    T = analysis()
    sent, args = T.probe_args(phase, **kw)
    q = "&".join(args)
    try:
        _s, b = http("/gi_txabort?" + q, method="POST", timeout=300.0)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        raise SystemExit("probe refused phase=%s: HTTP %d %s"
                         % (phase, e.code, body))
    except urllib.error.URLError as e:
        raise SystemExit("probe unreachable for phase=%s (%s). Is the "
                         "TWAI_PORT_TXABORT_PROBE build flashed?" % (phase, e))
    try:
        rec = json.loads(b)
    except ValueError:
        raise SystemExit("probe answer for phase=%s is not JSON:\n%s"
                         % (phase, b[:400].decode("utf-8", "replace")))
    return T.answer_record(sent, rec)


# ----------------------------------------------------------------- witness ----

class Witness(object):
    """Collect frames off one adapter in a thread, with its own timestamps.

    Kept as raw rows rather than pre-filtered: the error-frame count and the
    "what else was on the bus" survey both need everything, and a filter applied
    at capture time is a filter nobody can check afterwards.
    """

    def __init__(self, bus, name):
        self.bus = bus
        self.name = name
        self.rows = []
        self._stop = threading.Event()
        self._t = None

    def start(self):
        self._stop.clear()
        self.rows = []
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        while not self._stop.is_set():
            try:
                m = self.bus.recv(timeout=0.2)
            except can.CanError:
                continue
            if m is None:
                continue
            self.rows.append((m.timestamp, m.arbitration_id,
                              bytes(m.data), bool(m.is_error_frame),
                              bool(m.is_extended_id)))

    def stop(self):
        self._stop.set()
        if self._t is not None:
            self._t.join(timeout=3.0)

    # The four reading methods are txabort_analysis.WitnessRows's (the shared probe-analysis move),
    # run over this capture's rows as they are now.
    def _rows(self):
        return analysis().WitnessRows(self.name, self.rows)

    def errors(self):
        return self._rows().errors()

    def fps(self):
        return self._rows().fps()

    def trials(self, tag):
        return self._rows().trials(tag)

    def id_census(self):
        return self._rows().id_census()


class Flood(object):
    """Hold the bus with back-to-back higher-priority frames.

    Sends as fast as the adapter accepts, with no pacing, and reports the rate it
    ACHIEVED -- which is NOT assumed to saturate the bus and is not what makes any
    phase valid. Its only job is to make RS = 1 windows frequent, so the
    firmware's gate has something to gate on, and to create contention for the
    arbitration-loss outcome.
    """

    def __init__(self, bus):
        self.bus = bus
        self._stop = threading.Event()
        self._t = None
        self.sent = 0
        self.refused = 0
        self.seconds = 0.0

    def start(self):
        self._stop.clear()
        self.sent = 0
        self.refused = 0
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self):
        msgs = [can.Message(arbitration_id=i, is_extended_id=False,
                            data=bytes([0x00] * 8))
                for i in FLOOD_IDS]
        t0 = time.perf_counter()
        k = 0
        while not self._stop.is_set():
            try:
                self.bus.send(msgs[k % len(msgs)], timeout=0.5)
                self.sent += 1
            except can.CanError:
                self.refused += 1
            k += 1
        self.seconds = time.perf_counter() - t0

    def stop(self):
        self._stop.set()
        if self._t is not None:
            self._t.join(timeout=5.0)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-ixxat", action="store_true")
    ap.add_argument("--reps", type=int, default=3,
                    help="repeats per sweep step (idle)")
    ap.add_argument("--d0", type=int, default=0)
    ap.add_argument("--d1", type=int, default=400)
    ap.add_argument("--step", type=int, default=20)
    ap.add_argument("--held-delay", type=int, default=15,
                    help="abort delay for the RS-gated phase, us")
    ap.add_argument("--held-reps", type=int, default=20)
    ap.add_argument("--contend-d1", type=int, default=60)
    ap.add_argument("--contend-step", type=int, default=5)
    ap.add_argument("--contend-reps", type=int, default=6)
    ap.add_argument("--out", default=os.path.join(RUNS, "txabort_bench.json"))
    ap.add_argument("--phases",
                    default="quiet,control,noabort,idle,held,contend,retry")
    args = ap.parse_args(argv)
    try:
        T = analysis()
    except Exception as e:      # noqa: BLE001  gi_core_pin.Refused, or the module not loading: nothing sent
        print("REFUSED: the pinned shared/twai_port probe_analysis did not load: %s: %s" % (type(e).__name__, e))
        return 2

    gi0 = gi_status()
    if not PA.worker_answered(gi0):
        raise SystemExit("REFUSED: the mode was not read: %s. Nothing sent." % PA.WHY)
    print("device elf_sha256 %s, gen_inhibit mode %d" % (gi0.get("elf_sha256"), gi0["mode"]))
    if gi0["mode"] != 0:
        raise SystemExit("gen_inhibit must be OFF (mode 0) -- it is %d. "
                         "POST /gen_inhibit_set?mode=0 first." % gi0["mode"])

    # PCAN FIRST, then the Kvaser, then the IXXAT -- the 2026-09-22 open-order
    # rule. Swapping two adjacent lines here looks harmless and is not.
    print("opening PCAN ...")
    from kvaser_bus import pcan_bus  # noqa: E402  the PCAN by its canctl role (2026-11-18)
    tx = pcan_bus(bitrate=BITRATE)
    print("opening Kvaser ...")
    from kvaser_bus import kvaser_bus  # noqa: E402  the pinned can-tools' Linux fixes (2026-11-11)
    kv = kvaser_bus(channel=0, bitrate=BITRATE)
    buses = [tx, kv]
    wits = [Witness(kv, "kvaser")]
    if not args.no_ixxat:
        try:
            print("opening IXXAT ...")
            ix = can.Bus(interface="ixxat", channel=0, bitrate=BITRATE)
            buses.append(ix)
            wits.append(Witness(ix, "ixxat"))
        except Exception as e:                                  # noqa: BLE001
            print("  IXXAT not opened (%s) -- continuing with one witness" % e)

    out = {
        "probe": "wican_txabort_bench",
        "when_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "device": device_id(gi0),
        "probe_analysis": os.path.dirname(os.path.abspath(T.__file__)),
        "witnesses": [w.name for w in wits],
        "flood_ids": ["0x%03X" % i for i in FLOOD_IDS],
        "phases": {},
    }
    order = []

    try:
        dropped = 0
        time.sleep(SETTLE_S)
        for b in buses:
            while b.recv(timeout=0.0) is not None:
                dropped += 1
        out["settle_dropped"] = dropped
        print("settled, dropped %d buffered frames" % dropped)

        want = [p.strip() for p in args.phases.split(",") if p.strip()]

        if "quiet" in want:
            print("\n== quiet: what is on the segment with nothing transmitting")
            for w in wits:
                w.start()
            time.sleep(3.0)
            for w in wits:
                w.stop()
            out["phases"]["quiet"] = {
                w.name: {"frames": len(w.rows), "errors": w.errors(),
                         "ids": w.id_census()} for w in wits}
            for w in wits:
                print("  %-7s %d frames, %d error frames, ids %s"
                      % (w.name, len(w.rows), w.errors(), w.id_census() or "{}"))

        def phase(key, flood, **kw):
            print("\n== %s" % key)
            fl = Flood(tx) if flood else None
            for w in wits:
                w.start()
            if fl is not None:
                fl.start()
            time.sleep(0.5)
            rec = run_probe(kw.pop("phase"), label=key, **kw)
            if fl is not None:
                fl.stop()
            time.sleep(0.5)
            for w in wits:
                w.stop()
            T.join_phase(rec, wits)
            rec["witness_errors"] = {w.name: w.errors() for w in wits}
            rec["rx_queue_note"] = (
                "nothing drains the RX queue in this build (gen_inhibit OFF), "
                "so rx_missed and the RX alert bits are expected under a flood "
                "and are not findings about the abort")
            if fl is not None:
                rate = fl.sent / fl.seconds if fl.seconds > 0 else 0.0
                rec["flood"] = {"sent": fl.sent, "refused": fl.refused,
                                "seconds": round(fl.seconds, 3),
                                "frames_per_s": round(rate, 1)}
                # WHAT THIS NUMBER IS NOT. `sent` counts frames the adapter
                # ACCEPTED, not frames on the wire: python-can's send returns
                # once the frame is queued in the driver, so this rate can far
                # exceed the bit rate. The witnessed rate below is the wire.
                # Measured 2026-09-27: 28,480 accepted/s against 3,973
                # witnessed/s, and 3,973 x ~250 us is essentially full
                # occupancy.
                wf = [w.fps() for w in wits if w.fps() > 0]
                rec["flood"]["witnessed_fps"] = [round(f, 1) for f in wf]
                print("  flood: %d frames ACCEPTED by the adapter in %.2f s "
                      "(%.0f/s -- a queue-acceptance rate, NOT the wire), "
                      "%d refused; witnessed on the wire: %s frames/s"
                      % (fl.sent, fl.seconds, rate, fl.refused,
                         ", ".join("%.0f" % f for f in wf) or "nothing"))
            T.summarise(rec, wits)
            out["phases"][key] = rec
            order.append(key)
            return rec

        if "control" in want:
            phase("control", False, phase="control", reps=5, settle=20)
        if "noabort" in want:
            phase("noabort", False, phase="noabort", reps=10, settle=20)
        if "idle" in want:
            phase("idle", False, phase="abort", gate="off", reps=args.reps,
                  d0=args.d0, d1=args.d1, step=args.step, settle=5)
        if "held" in want:
            phase("held", True, phase="abort", gate="rs", reps=args.held_reps,
                  d0=args.held_delay, d1=args.held_delay, settle=10)
        if "contend" in want:
            phase("contend", True, phase="abort", gate="off",
                  reps=args.contend_reps, d0=0, d1=args.contend_d1,
                  step=args.contend_step, settle=5)
        if "retry" in want:
            # THE REMEDY, MEASURED. Same stimulus as contend -- flood on, ungated,
            # same sweep -- with the abort-and-recheck loop turned on, so the two
            # phases differ in exactly one thing and the comparison is a
            # difference rather than an argument.
            phase("retry", True, phase="abort", gate="off", retry=1,
                  reps=args.contend_reps, d0=0, d1=args.contend_d1,
                  step=args.contend_step, settle=5)

        gi1 = gi_status()
        out["device_after"] = device_id(gi1)
        out["gen_inhibit_after"] = {"mode": gi1.get("mode"), "drv": gi1.get("drv"),
                                    "worker_answered": PA.worker_answered(gi1)}
        # Uptime bracket across every phase, so a reboot mid-run is legible
        # rather than showing up as a page of aborted frames.
        ups = [(k, out["phases"][k]["uptime_us"]) for k in order]
        if len(ups) >= 2:
            mono = all(b[1] > a[1] for a, b in zip(ups, ups[1:]))
            out["uptime_us_by_phase"] = dict(ups)
            out["uptime_monotonic"] = mono
            print("\ndevice uptime %.1f s -> %.1f s over %d phases, "
                  "monotonic: %s" % (ups[0][1] / 1e6, ups[-1][1] / 1e6,
                                     len(ups), mono))
            if not mono:
                print("*** THE DEVICE RESTARTED MID-RUN -- every number above "
                      "is suspect; re-run before reading any of it")

    finally:
        for w in wits:
            w.stop()
        for b in buses:
            try:
                b.shutdown()
            except Exception:                                   # noqa: BLE001
                pass

    os.makedirs(RUNS, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S", time.gmtime())
    root, ext = os.path.splitext(os.path.abspath(args.out))
    for p in ("%s_%s%s" % (root, stamp, ext), root + ext):
        with open(p, "w") as fh:
            json.dump(out, fh, indent=1)
        print("wrote %s" % p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
