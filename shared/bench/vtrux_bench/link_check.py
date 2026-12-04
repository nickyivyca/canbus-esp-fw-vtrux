"""A directional link check between two open CAN buses: frames sent on one
must all arrive on the other, whole (toolkit item 5, devices; the gen-inhibit
reviewer's batch of 2026-12-03, group (b) item 9, ruling (b) of 2026-12-04:
only the link check is shared; gen-inhibit tester, 2026-12-04).

Moved from gen-inhibit's bench_link_check.directional_test, which printed
its verdict. This returns what it saw and prints nothing; the caller judges
and reports. Opening the buses by their canctl roles, the topology
classifiers of each project, the clock fits and the VOID rules stay the
projects'.

  link_check(tx_bus, rx_bus, count=50, base_id=0x100, gap_s=0.002,
             wait_s=1.0, drain_s=0.3, send_timeout=0.5, clock=time.perf_counter,
             sleep=time.sleep, can_mod=None)
        1. reads rx_bus for drain_s and throws away what it read (what was
           there before the check);
        2. sends `count` standard frames on tx_bus, gap_s apart: frame i has
           id base_id + (i % 8) and 8 bytes
           [i & 0xFF, i >> 8 & 0xFF, 0xAA, 0x55, i & 0x0F, 0xDE, 0xAD, 0xBE];
           a send that raises stops the sending;
        3. reads rx_bus until every sent frame has arrived or wait_s of clock()
           have passed since the last send. Error frames are counted apart.
        Returns
            {"ok": every frame sent arrived, once, and nothing else did,
             "sent": n, "received": n (not error frames), "missing": n,
             "unmatched": [(id, hex), ...] frames not sent, or more copies
                          of one than were sent,
             "error_frames": n, "drained": n, "send_error": None or
             "frame <i>: <type>: <text>", "count": count}
        Neither bus is shut down: they are the caller's.

Proof by running: tests/test_link_check.py.
"""

import time


def frame_bytes(i):
    return bytes([i & 0xFF, (i >> 8) & 0xFF, 0xAA, 0x55, i & 0x0F, 0xDE, 0xAD, 0xBE])


def link_check(tx_bus, rx_bus, count=50, base_id=0x100, gap_s=0.002, wait_s=1.0,
               drain_s=0.3, send_timeout=0.5, clock=time.perf_counter, sleep=time.sleep,
               can_mod=None):
    if can_mod is None:
        import can as can_mod
    drained = 0
    end = clock() + drain_s
    while clock() < end:
        if rx_bus.recv(timeout=0.01) is not None:
            drained += 1
    sent = {}
    n_sent = 0
    send_error = None
    for i in range(count):
        arb = base_id + (i % 8)
        data = frame_bytes(i)
        msg = can_mod.Message(arbitration_id=arb, data=data, is_extended_id=False)
        try:
            tx_bus.send(msg, timeout=send_timeout)
        except Exception as e:      # noqa: BLE001  any send failure stops the check
            send_error = "frame %d: %s: %s" % (i, type(e).__name__, e)
            break
        sent[(arb, data)] = sent.get((arb, data), 0) + 1
        n_sent += 1
        sleep(gap_s)
    got = {}
    errs = 0
    n_got = 0
    deadline = clock() + wait_s
    while clock() < deadline and n_got < n_sent:
        m = rx_bus.recv(timeout=0.2)
        if m is None:
            continue
        if m.is_error_frame:
            errs += 1
            continue
        key = (m.arbitration_id, bytes(m.data))
        got[key] = got.get(key, 0) + 1
        n_got += 1
    unmatched = []
    for key, n in sorted(got.items()):
        extra = n - sent.get(key, 0)
        unmatched += [(key[0], key[1].hex())] * max(0, extra)
    matched = sum(min(n, sent.get(key, 0)) for key, n in got.items())
    missing = n_sent - matched
    # Reading stops when as many frames as were sent have arrived, so a frame
    # unmatched always leaves one missing: missing == 0 means none unmatched.
    return {"ok": send_error is None and missing == 0,
            "count": count, "sent": n_sent, "received": n_got, "missing": missing,
            "unmatched": unmatched, "error_frames": errs, "drained": drained,
            "send_error": send_error}
