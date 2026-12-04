"""What an open CAN bus carries, read off the wire for a set time (toolkit
item 3, identify; the gen-inhibit reviewer's batch of 2026-12-03, group (b)
item 7, read by the charge-interposer reviewer; gen-inhibit tester,
2026-12-04).

Moved from gen-inhibit's bench_census.census, whose ID count it was.
Opening a bus by its canctl role stays canbench's, and what a project makes
of the frames (decoding its diag pages, its id tables and labels, its
record) stays the project's.

  census(bus, seconds, clock=time.perf_counter, on_frame=None, recv_s=0.1)
        reads bus for `seconds` of clock() and sends nothing. Error frames
        are counted apart and go nowhere else. Every other frame is
        counted by arbitration id, its payload kept as the last of its id,
        its timestamp taken as the first or the last, and then passed to
        on_frame(msg), in the order received. The bus is not shut down: it
        is the caller's. Returns
            {"seconds": seconds, "frames": n, "error_frames": e,
             "ids": {id: count}, "last": {id: bytes},
             "first_t": msg.timestamp or None, "last_t": ...}

Proof by running: tests/test_census.py.
"""

import time


def census(bus, seconds, clock=time.perf_counter, on_frame=None, recv_s=0.1):
    ids = {}
    last = {}
    errs = 0
    first_t = last_t = None
    t_end = clock() + seconds
    while clock() < t_end:
        m = bus.recv(timeout=recv_s)
        if m is None:
            continue
        if m.is_error_frame:
            errs += 1
            continue
        i = m.arbitration_id
        ids[i] = ids.get(i, 0) + 1
        last[i] = bytes(m.data)
        if first_t is None:
            first_t = m.timestamp
        last_t = m.timestamp
        if on_frame is not None:
            on_frame(m)
    return {"seconds": seconds, "frames": sum(ids.values()), "error_frames": errs,
            "ids": dict(sorted(ids.items())), "last": last, "first_t": first_t,
            "last_t": last_t}
