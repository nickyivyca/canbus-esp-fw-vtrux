"""
Bench link check: PCAN <-> Kvaser on a shared 120-ohm-terminated segment.

Verifies, before any WiCAN work, that the two-dongle bench is electrically and
logically sound:

  Phase 1  enumerate  - both dongles present and openable at 500 kbit/s
  Phase 2  P->K       - PCAN transmits, Kvaser receives; check IDs/payloads
  Phase 3  K->P       - reverse direction
  Phase 4  replay     - replay real 0x051 frames from a Vtrux capture across the
                        link at 100 Hz and confirm every frame arrives intact

Phases 2 and 3 run shared/bench's link_check (vtrux_bench.link_check, at the
"shared/bench" pin, from 2026-12-04) and report its result here; the roles,
the opening, phase 4 and the verdict stay here. Proof by running:
test_bench_link_check.py.

Run from the repo root:
    py -3.12 gen-inhibit/tools/bench/bench_link_check.py
"""

import sys
import time

import gi_paths  # SeaDrive paths (goal-20 move, 2026-10-22)
gi_paths.use_canre()

import can

BITRATE = 500000
PCAN = dict(interface="pcan", bitrate=BITRATE)   # kvaser_bus.bus -> pcan_bus: by its canctl role (2026-11-18)
KVASER = dict(interface="kvaser", channel=0, bitrate=BITRATE)

FAILURES = []


def report(phase, ok, detail):
    tag = "PASS" if ok else "FAIL"
    print("[%s] %s: %s" % (tag, phase, detail))
    if not ok:
        FAILURES.append(phase)


def phase1_enumerate():
    """The PCAN by its canctl role (kvaser_bus.pcan_role, through canbench's bench_roles) and
    the Kvaser by kvaser_bus.detect() (the user's ruling of 2026-11-18: an adapter by its role,
    never by detection's first found)."""
    print("\n=== Phase 1: enumerate ===")
    import kvaser_bus as KB  # noqa: E402
    found = {}
    try:
        r = KB.pcan_role()
        found["pcan"] = r
        print("  pcan     role %s, device id %s" % (r["role"], r["device_id"]))
    except KB.RoleError as e:
        print("  pcan     %s" % e)
    kv = KB.detect()
    if kv:
        found["kvaser"] = kv
        print("  kvaser   ch=%s" % kv.get("channel"))
    else:
        print("  kvaser   none (kvaser_bus.detect)")
    report("enumerate", "pcan" in found and "kvaser" in found,
           "pcan=%s kvaser=%s" % ("pcan" in found, "kvaser" in found))
    return found


def open_bus(cfg, label):
    # kvaser_bus.bus: the Kvaser through the pinned can-tools' Linux fixes (2026-11-11)
    from kvaser_bus import bus as kvaser_bus_open  # noqa: E402
    bus = kvaser_bus_open(**cfg)
    print("  opened %s" % label)
    return bus


def drain(bus, seconds=0.3):
    end = time.time() + seconds
    n = 0
    while time.time() < end:
        if bus.recv(timeout=0.01) is not None:
            n += 1
    return n


def shared_link_check():
    """shared/bench's vtrux_bench.link_check.link_check, at gen-inhibit's "shared/bench" pin
    (gi_core_pin; the gen-inhibit reviewer's batch of 2026-12-03, group (b) item 9, ruling
    (b) of 2026-12-04: only the link check is shared)."""
    import gi_core_pin
    gi_core_pin.use_bench()
    from vtrux_bench.link_check import link_check
    return link_check


def directional_test(tx_bus, rx_bus, label, base_id, count=50):
    """Send `count` frames with incrementing ids/payloads, verify all arrive, each once.
    The drain, the sending and the reading are shared/bench's link_check (from 2026-12-04,
    moved from here); this reports its result. Returns that result."""
    r = shared_link_check()(tx_bus, rx_bus, count=count, base_id=base_id, can_mod=can)
    if r["send_error"]:
        report(label, False, "send failed at %s (%d sent)" % (r["send_error"], r["sent"]))
        return r
    report(label, r["ok"], "sent %d, received %d, unmatched %d, missing %d, error frames %d"
           % (r["sent"], r["received"], len(r["unmatched"]), r["missing"], r["error_frames"]))
    for arb, hexdata in r["unmatched"][:3]:
        print("      unexpected: id=0x%03X data=%s" % (arb, hexdata))
    return r


def load_0x051(path, limit=600):
    """Pull real 0x051 payloads out of a BUSMASTER-format Vtrux capture."""
    from canre.parsers import parse_file
    frames = []
    for f in parse_file(path):
        if f.arbitration_id == 0x051:
            frames.append(bytes(f.data))
            if len(frames) >= limit:
                break
    return frames


def phase4_replay(tx_bus, rx_bus, frames):
    print("\n=== Phase 4: replay real 0x051 at 100 Hz ===")
    if not frames:
        report("replay", False, "no 0x051 frames loaded")
        return
    drain(rx_bus)

    received = []
    period = 0.010
    t0 = time.perf_counter()
    for i, data in enumerate(frames):
        target = t0 + i * period
        while time.perf_counter() < target:
            pass
        tx_bus.send(can.Message(arbitration_id=0x051, data=data,
                                is_extended_id=False), timeout=0.5)
        msg = rx_bus.recv(timeout=0.0)
        while msg is not None:
            if not msg.is_error_frame:
                received.append(bytes(msg.data))
            msg = rx_bus.recv(timeout=0.0)
    elapsed = time.perf_counter() - t0

    deadline = time.time() + 0.5
    while time.time() < deadline:
        msg = rx_bus.recv(timeout=0.05)
        if msg is None:
            break
        if not msg.is_error_frame:
            received.append(bytes(msg.data))

    n = min(len(frames), len(received))
    mismatches = sum(1 for i in range(n) if frames[i] != received[i])
    ok = len(received) == len(frames) and mismatches == 0
    report("replay", ok,
           "sent %d in %.2fs (%.1f Hz), received %d, payload mismatches %d"
           % (len(frames), elapsed, len(frames) / elapsed, len(received), mismatches))
    if mismatches:
        for i in range(n):
            if frames[i] != received[i]:
                print("      first mismatch @%d: sent %s got %s"
                      % (i, frames[i].hex(), received[i].hex()))
                break


def main():
    found = phase1_enumerate()
    if FAILURES:
        print("\nCannot continue: both dongles must be present.")
        return 1

    kv_cfg = dict(KVASER)
    kv_cfg["channel"] = found["kvaser"]["channel"]
    pc_cfg = dict(PCAN)

    pcan = kvaser = None
    try:
        print("\n=== opening buses at %d bit/s ===" % BITRATE)
        pcan = open_bus(pc_cfg, "PCAN")
        kvaser = open_bus(kv_cfg, "Kvaser")

        print("\n=== Phase 2: PCAN -> Kvaser ===")
        directional_test(pcan, kvaser, "pcan->kvaser", 0x100)

        print("\n=== Phase 3: Kvaser -> PCAN ===")
        directional_test(kvaser, pcan, "kvaser->pcan", 0x200)

        log = gi_paths.capture("generator-on-then-off.log")
        frames = load_0x051(log)
        print("\nloaded %d real 0x051 payloads from %s" % (len(frames), log))
        phase4_replay(pcan, kvaser, frames)

    finally:
        for b in (pcan, kvaser):
            if b is not None:
                try:
                    b.shutdown()
                except Exception:
                    pass

    print("\n" + "=" * 52)
    if FAILURES:
        print("BENCH NOT READY - failed: %s" % ", ".join(FAILURES))
        return 1
    print("BENCH OK - PCAN and Kvaser talk both ways on the terminated segment.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
