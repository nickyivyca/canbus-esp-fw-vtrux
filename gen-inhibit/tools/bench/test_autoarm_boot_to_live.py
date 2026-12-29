"""Harness test for autoarm_boot_to_live: boot instant, clock offset, first live frame; since
2026-11-30 condition 2 (Contactors) in the gate windows and the supply's journal times
(power_times).

    py -3.14 gen-inhibit/tools/bench/test_autoarm_boot_to_live.py   (from the repo root)
    python3.13 -B test_autoarm_boot_to_live.py --mutants   copies of the tool with one of the
        2026-11-30 or 2026-12-01 rules removed; each must fail a check

Since 2026-12-01 also the replay's wait (wait_until) and the witness count: a busy wait in
the replay loop starved the witness thread in bench run gen-inhibit-bench_20261201T153353_0f8f.
Since 2026-12-01 (gen-inhibit reviewer) also condition 2 and the first request on the wire
(on_wire, wire_gate), the replay's lateness (replay_lag) and the capture's load (frame_bits,
capture_load): bench run gen-inhibit-bench_20261201T165545_225e's A2 replay ran late.
Since 2026-12-02 (gen-inhibit reviewer, batch item 3) also restart_verdict on the wire
(wire_restart).
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
TARGET = os.environ.get("AB_TARGET") or os.path.join(HERE, "autoarm_boot_to_live.py")
_spec = importlib.util.spec_from_file_location("autoarm_boot_to_live_t", TARGET)
A = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(A)
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)


KEEP_RATE, KEEP_S = 2300, 1.5    # the auto-arm captures' frame rate, about 2,300 frames/s

FEEDER = r"""
import socket, sys, time
port, rate, n = int(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
t0 = time.perf_counter()
for k in range(n):
    due = t0 + k / rate
    while time.perf_counter() < due:
        time.sleep(0.0002)
    s.sendto(b"0123456789abcdef", ("127.0.0.1", port))
"""


def keep_up(wait):
    """The replay's shape off the bench: a feeder process sends KEEP_RATE datagrams/s on
    loopback, a reader thread reads them with select + recv (as python-can's socketcan
    recv does), and this thread paces a loop at the same rate with `wait`. Returns
    (sent, read)."""
    import select
    import socket
    import threading
    r = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    r.bind(("127.0.0.1", 0))
    got = [0]
    stop = threading.Event()

    def rd():
        while not stop.is_set():
            if select.select([r], [], [], 0.1)[0]:
                r.recv(64)
                got[0] += 1
    t = threading.Thread(target=rd, daemon=True)
    t.start()
    n = int(KEEP_RATE * KEEP_S)
    p = subprocess.Popen([sys.executable, "-B", "-c", FEEDER, str(r.getsockname()[1]), str(KEEP_RATE), str(n)])
    base = time.perf_counter()
    k = 0
    while p.poll() is None:
        wait(base + k / KEEP_RATE)
        k += 1
    time.sleep(0.3)
    stop.set()
    t.join(1)
    r.close()
    return n, got[0]


def main():
    # the first read's response was slow (it trails its own uptime by 0.2 s): the
    # median must not follow it
    reads = [(1000.50, 300), (1000.52, 510), (1000.71, 720), (1001.0, None)]
    checks = [
        ("boot instant = median(read time - uptime); a read without uptime is ignored",
         abs(A.boot_instant(reads) - 1000.01) < 1e-6),
        ("no reads -> None, never 0", A.boot_instant([]) is None),
        ("clock offset: the minimum (an idle-queue frame) is the estimate, median/max kept",
         A.clock_offset([(10.0, 10.002), (11.0, 11.010), (12.0, 12.003)]) == (
             (10.002 - 10.0), (12.003 - 12.0), (11.010 - 11.0))),
        ("first device frame at or after the boot", A.first_after([5.0, 1.0, 7.0], 4.0) == 5.0),
        ("no device frame after the boot -> None", A.first_after([1.0, 2.0], 4.0) is None),
        # a restart 80 s after the last one: the reads before the reset have uptime < 120 s too
        ("reads after the reset only, even when the pre-reset uptime is short",
         A.after_last_reboot([(1.0, 80000), (1.2, 80200), (3.5, 300), (3.7, 500)]) == [(3.5, 300), (3.7, 500)]),
        ("no reset seen -> no post-boot reads", A.after_last_reboot([(1.0, 80000), (1.2, 80200)]) == []),
        ("reads without uptime are skipped, not taken as a reset",
         A.after_last_reboot([(1.0, 80000), (1.1, None), (3.5, 300)]) == [(3.5, 300)]),
        ("a read without uptime between two pre-reset reads is no reset",
         A.after_last_reboot([(1.0, 80000), (1.1, None), (1.2, 80200)]) == []),
        ("two resets in one run (e.g. a rollback): the reads after the LAST one",
         A.after_last_reboot([(1, 80000), (2, 300), (3, 500), (4, 200), (5, 400)]) == [(4, 200), (5, 400)]),
        ("restart plan: a reset 3 s BEFORE the edge -> POST 5 s before, bus silent >= 5 s",
         A.reboot_plan(-3.0, delay=2.0, margin=1.0) == (6.0, -5.0)),
        ("restart plan: a reset 4 s AFTER the edge -> POST 2 s after, only the margin of silence",
         A.reboot_plan(4.0, delay=2.0, margin=1.0) == (1.0, 2.0)),
        ("restart plan: the documented 2.0 s reboot timer", A.REBOOT_DELAY_S == 2.0),
    ]
    import cantools
    pt = cantools.database.load_file(gi_paths.vehicle_dbc("vtrux-powertrain-experimental.dbc"), strict=False)
    ep = cantools.database.load_file(gi_paths.vehicle_dbc("epri-pt-bus.dbc"), strict=False)

    import vcm_ask
    OFF = vcm_ask.NOT_ASKING_RAW       # the speed reference while the VCM does not ask, raw

    def c051(t, ref_raw, torque):
        return (t, 0x051, vcm_ask.encode(pt, ref_raw, torque), False)
    zero054 = {s.name: 0 for s in ep.get_message_by_frame_id(0x054).signals}

    def c054(t, rpm):
        return (t, 0x054, ep.encode_message(0x054, dict(zero054, GENE_RotSpd=rpm), strict=False), False)
    fr = [c051(0.0, OFF, 0), c051(1.0, OFF, 0), c051(2.0, OFF, 328), c054(2.5, 500), c051(3.0, OFF, 0),
          c054(3.5, 100), c051(4.0, OFF, 0), c051(5.0, 0x8000 + 1500, 0)]
    win, q = A.gate_closed_windows(fr, pt, ep, contactors=False)
    edge, eq = A.gate_closed_windows([c051(0.0, OFF, 0), c051(1.0, 0x8000, 0), c051(2.0, OFF, 0)], pt, ep,
                                     contactors=False)
    vcm = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]

    # condition 2 (2026-11-30): 0x440 bcm_mainc_stat fresh (0.5 s) and 11 or 12, and a 0x411 since the
    # SoC-valid marker was set (spec 6.2: set on a closed 0x440, cleared when 0x411 or 0x440 goes stale)
    zero440 = {s.name: 0 for s in ep.get_message_by_frame_id(0x440).signals}

    def c440(t, stat):
        return (t, 0x440, ep.encode_message(0x440, dict(zero440, bcm_mainc_stat=stat), strict=False), False)

    def c411(t):
        return (t, 0x411, bytes(8), False)
    seq = [c051(0.0, OFF, 0), c440(0.05, 6), c411(0.07), c051(0.1, OFF, 0), c440(0.15, 11), c051(0.2, OFF, 0),
           c411(0.25), c051(0.3, OFF, 0), c440(0.35, 11), c411(0.4), c051(0.5, OFF, 0)]
    cw, _q = A.gate_closed_windows(seq, pt, ep)
    stale = [c440(0.0, 11), c411(0.05), c051(0.1, OFF, 0), c411(0.3), c411(0.6), c051(0.7, OFF, 0), c411(0.9),
             c440(1.0, 11), c051(1.05, OFF, 0), c411(1.1), c051(1.2, OFF, 0)]
    sw, _q = A.gate_closed_windows(stale, pt, ep)
    reopen = [c440(0.0, 12), c411(0.05), c051(0.1, OFF, 0), c440(0.2, 6), c051(0.25, OFF, 0), c411(0.3),
              c440(0.4, 12), c051(0.45, OFF, 0)]
    rw, _q = A.gate_closed_windows(reopen, pt, ep)
    checks += [
        ("condition 2 first holds at the first 0x411 after the first closed 0x440 (not the 0x411 before it)",
         A.contactors_open_at(seq, ep) == 0.25),
        ("condition 2: closed from the replay's start until then, open after",
         cw == [(0.0, 0.2)]),
        ("condition 2: 0x440 0.6 s old -> the marker clears, closed until a closed 0x440 and a 0x411 after it",
         sw == [(0.0, 0.0), (0.6, 1.05)]),
        ("condition 2: the contactors open (0x440 reads 6) -> closed; closed again -> open at once, the marker kept",
         rw == [(0.0, 0.0), (0.2, 0.3)]),
        ("condition 2: never closed -> never holds", A.contactors_open_at(
            [c440(0.0, 6), c411(0.05), c440(0.1, 6), c411(0.15)], ep) is None),
    ]
    # the supply's journal times (2026-11-30): the first OUT1 / OUT0 at or after each call less 0.5 s
    sup = {"on": {"epoch_sent": 100.0}, "cut": {"epoch_sent": 90.0}}
    A.power_times(sup, {"OUT1": [50.0, 99.8, 100.2], "OUT0": [10.0, 90.1, 91.0]}, 80.0)
    sup2 = {"on": {"epoch_sent": 100.0}}
    A.power_times(sup2, {"OUT1": [50.0], "OUT0": []}, 80.0)
    checks += [
        ("power_times: OUT1 the first at or after the on less 0.5 s, not an earlier one",
         sup["out1_epoch"] == 99.8 and sup["out1_from_first_frame_s"] == 19.8),
        ("power_times: OUT0 the first at or after the cut less 0.5 s",
         sup["out0_epoch"] == 90.1 and sup["out0_from_first_frame_s"] == 10.1),
        ("power_times: no OUT1 since the on -> None; no cut -> no OUT0",
         sup2["out1_epoch"] is None and sup2["out0_epoch"] is None),
    ]
    W = [(2.0, 3.5), (5.0, 60.0)]
    checks += [
        ("gate closed while torque != 0 OR GENE >= 300 rpm, open between, closed again on the speed reference",
         win == [(2.0, 3.0), (5.0, 5.0)]),
        ("the speed reference asks from raw 0x8000, not at raw 0x7FFF (spec 7 condition 6, Q129)",
         edge == [(1.0, 1.0)] and eq == 1),
        ("the first request is the third 0x051 (index 2)", q == 2),
        ("live inside a closed window", A.live_in_closed(2.5, W) and not A.live_in_closed(4.0, W)),
        ("never live -> not inside a window", not A.live_in_closed(None, W)),
        ("live exactly at the request frame is inside (inclusive edge)", A.live_in_closed(2.0, W)),
        ("held the request: a device frame between commands 1 and 2", A.held_first_request(vcm, [1.4], 2) is True),
        ("not held: the device's first frame after the request", A.held_first_request(vcm, [2.4], 2) is False),
        ("no request -> held is None", A.held_first_request(vcm, [1.4], None) is None),
        ("open spans between closed windows", A.open_spans(W, 0.0, 70.0) == [(0.0, 2.0), (3.5, 5.0), (60.0, 70.0)]),
        ("restart: live before the request and held -> as specified",
         A.restart_verdict("as specified", 1.5, W, True, 2.0, 0.9, 70.0) == "as specified"),
        ("restart: live before the request but not held -> NOT",
         A.restart_verdict("as specified", 1.5, W, False, 2.0, 0.9, 70.0).startswith("NOT")),
        ("restart: live inside a closed window -> NOT",
         A.restart_verdict("as specified", 2.5, W, None, 2.0, 1.9, 70.0).startswith("NOT")),
        ("restart: live after the request, in an open span -> as specified",
         A.restart_verdict("as specified", 4.0, W, None, 2.0, 3.6, 70.0) == "as specified"),
        ("restart: stale frames after the boot -> NOT, whatever the timing",
         A.restart_verdict("NOT as specified: 2 stale", 1.5, W, True, 2.0, 0.9, 70.0).startswith("NOT")),
        ("restart: never live although a 9.5 s open span follows the boot -> NOT",
         A.restart_verdict("VOID: never live", None, [(2.0, 50.0)], None, 2.0, 50.0, 60.0).startswith("NOT")),
        ("restart: never live, gate closed from the boot to the end -> as specified",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, 9.0, 70.0).startswith("as specified")),
        ("restart: never live, booted with only 0.7 s open before the request -> as specified",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, 7.0, 70.0).startswith("as specified")),
        ("restart: never live, booted 3 s before key-on, 7.7 s open -> NOT",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, -3.0, 70.0).startswith("NOT")),
        # spec 6.2's wake guard (2026-12-09): the gate can pass no earlier than the first 0x411 after
        # the boot + 1.5 s, so an open span shorter than that from the wake is no fail
        ("restart: never live, 2.0 s open after the boot but the wake at 6.0 s leaves 0.2 s -> as specified",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, 5.741, 70.0, 6.0)
         .startswith("as specified")),
        ("restart: never live, the wake at the boot leaves 2.0 - 1.5 = 0.5 s -> as specified",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, 5.741, 70.0, 5.741)
         .startswith("as specified")),
        ("restart: never live, the wake guard ends 3 s before the window -> NOT",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, 3.0, 70.0, 3.2)
         .startswith("NOT")),
        ("restart: no wake given -> the boot as before (2.0 s open -> NOT)",
         A.restart_verdict("VOID: never live", None, [(7.741, 70.0)], None, 7.741, 5.741, 70.0)
         .startswith("NOT")),
    ]
    checks += [
        ("send_summary: none failed", A.send_summary([]) == {"send_failures": 0, "first_send_failure_s": None}),
        ("send_summary: count and the earliest offset, whatever the order",
         A.send_summary([20.4, 20.35, 21.0]) == {"send_failures": 3, "first_send_failure_s": 20.35}),
        ("error_summary: errors near the boot counted within +/-1 s, first relative to the boot",
         A.error_summary([99.2, 100.4, 101.0, 105.0], 100.0)
         == {"witness_error_frames": 4, "near_boot": 3, "first_rel_boot_s": -0.8}),
        ("error_summary: no boot -> near_boot None, count kept",
         A.error_summary([1.0], None) == {"witness_error_frames": 1, "near_boot": None, "first_rel_boot_s": None}),
        ("sent_frames: only the frames whose send succeeded, in order, whole tuples",
         A.sent_frames([(0.0, 1, b"a", False), (0.1, 2, b"b", False), (0.2, 3, b"c", True)], [0, 2])
         == [(0.0, 1, b"a", False), (0.2, 3, b"c", True)]),
        ("sent_frames: nothing sent -> nothing", A.sent_frames([(0.0, 1, b"a", False)], []) == []),
        ("error_summary: no errors -> 0 near the boot, no first",
         A.error_summary([], 100.0) == {"witness_error_frames": 0, "near_boot": 0, "first_rel_boot_s": None}),
    ]
    # the replay's wait and the witness count (2026-12-01, bench run ..._0f8f: a busy wait starved
    # the witness thread to ~240 of ~2,300 frames/s)
    t0 = time.perf_counter()
    late = []
    for k in range(200):
        due = t0 + 0.001 * k
        A.wait_until(due)
        late.append(time.perf_counter() - due)
    sent, read = keep_up(A.wait_until)
    checks += [
        ("wait_until: never returns before its time", min(late) >= 0.0),
        ("wait_until: returns within 5 ms of its time (median within 1 ms)",
         max(late) < 0.005 and sorted(late)[len(late) // 2] < 0.001),
        ("wait_until: a reader thread beside the paced loop keeps up (read %d of %d)" % (read, sent),
         read >= 0.98 * sent),
        ("witness_count: logged fewer than sent -> not kept up",
         A.witness_count(94324, 15718) == {"sent": 94324, "logged": 15718, "kept_up": False}),
        ("witness_count: logged the sent frames and the device's -> kept up",
         A.witness_count(100, 103)["kept_up"] is True and A.witness_count(100, 100)["kept_up"] is True),
    ]
    # on the wire (2026-12-01, gen-inhibit reviewer): bench run ..._225e's A2 replay ran ~0.11 s late
    # at condition 2, so the capture's timing put live 0.118 s after it and the wire 6.1 ms
    req_seq = seq + [c051(0.6, 0x8000 + 1500, 0), c051(0.7, OFF, 0)]
    late_w = [t + (0.3 if t >= 0.25 else 0.0) for t, _i, _d, _x in req_seq]   # late from condition 2's 0x411 on
    sw_ = A.on_wire(req_seq, late_w)
    _w, q2 = A.gate_closed_windows(req_seq, pt, ep)
    g = A.wire_gate(sw_, ep, q2, 0.0, 0.5)
    g_sched = A.wire_gate(A.on_wire(req_seq, [t for t, _i, _d, _x in req_seq]), ep, q2, 0.0, 0.5)
    g_off = A.wire_gate(A.on_wire(req_seq, [t + 10.0 for t, _i, _d, _x in req_seq]), ep, q2, 10.0, 10.5)
    checks += [
        ("on_wire: each sent frame with its wire time, ids and data kept",
         A.on_wire([(0.0, 1, b"a", False), (0.1, 2, b"b", True)], [5.0, 5.2])
         == [(5.0, 1, b"a", False), (5.2, 2, b"b", True)]),
        ("on_wire: the witness placed fewer frames than were sent -> None",
         A.on_wire([(0.0, 1, b"a", False), (0.1, 2, b"b", False)], [5.0]) is None),
        ("on_wire: a frame without a wire time -> None", A.on_wire([(0.0, 1, b"a", False)], [None]) is None),
        ("wire_gate: condition 2 where its 0x411 reached the wire (0.55 s), not the capture's 0.25 s",
         g["contactors_open_wire_s"] == 0.55 and g_sched["contactors_open_wire_s"] == 0.25),
        ("wire_gate: live at 0.5 s is BEFORE condition 2 on the wire (-0.05 s), after it on the schedule",
         g["live_after_contactors_wire_s"] == -0.05 and g_sched["live_after_contactors_wire_s"] == 0.25),
        ("wire_gate: the first request (index %s) on the wire at 0.9 s" % q2, q2 == 5 and g["first_request_wire_s"] == 0.9),
        ("wire_gate: relative to the replay's first frame on the wire",
         g_off["contactors_open_wire_s"] == 0.25 and g_off["first_request_wire_s"] == 0.6),
        ("wire_gate: no frames on the wire -> all None",
         A.wire_gate(None, ep, q2, 0.0, 0.5) == {"contactors_open_wire_s": None, "first_request_wire_s": None,
                                                  "live_after_contactors_wire_s": None}),
        ("wire_gate: no request -> first_request_wire_s None",
         A.wire_gate(sw_, ep, None, 0.0, 0.5)["first_request_wire_s"] is None),
    ]
    # restart_verdict on the wire (2026-12-02, gen-inhibit reviewer, batch item 3): the replay late by
    # 0.3 s from 0.15 s on, so the gate stays closed on the wire until 0.5 s (capture: 0.2 s), and the
    # request reaches the wire at 0.9 s (capture: 0.6 s). Live at 0.4 s, holding the request.
    cap_w, cap_q = A.gate_closed_windows(req_seq, pt, ep)
    late2 = [t + (0.3 if t >= 0.15 else 0.0) for t, _i, _d, _x in req_seq]
    wr = A.wire_restart(A.on_wire(req_seq, late2), pt, ep, 0.0, "as specified", 0.4, True, 0.1)
    wr_sched = A.wire_restart(A.on_wire(req_seq, [t for t, _i, _d, _x in req_seq]), pt, ep, 0.0,
                              "as specified", 0.4, True, 0.1)
    wr_off = A.wire_restart(A.on_wire(req_seq, [t + 10.0 for t in late2]), pt, ep, 10.0,
                            "as specified", 0.4, True, 0.1)
    wr_none = A.wire_restart(None, pt, ep, 0.0, "as specified", 0.4, True, 0.1)
    checks += [
        ("wire_restart: on the capture's timing live at 0.4 s is in an open span -> as specified",
         cap_w == [(0.0, 0.2), (0.6, 0.6)] and cap_q == 5
         and A.restart_verdict("as specified", 0.4, cap_w, True, 0.6, 0.1, 0.7) == "as specified"),
        ("wire_restart: the windows where the witness saw the frames: closed to 0.5 s, the request at 0.9 s",
         wr["gate_closed_windows_wire_s"] == [(0.0, 0.5), (0.9, 0.9)]),
        ("wire_restart: live at 0.4 s inside the closed window on the wire -> NOT as specified",
         wr["restart_verdict"].startswith("NOT") and "inside a gate-closed window" in wr["restart_verdict"]),
        ("wire_restart: the first request and the replay's end on the wire (0.9 s, 1.0 s), not the capture's",
         wr["first_request_wire_rel_s"] == 0.9 and wr["end_wire_s"] == 1.0),
        ("wire_restart: a replay on time gives the capture's windows and verdict",
         wr_sched["gate_closed_windows_wire_s"] == cap_w and wr_sched["restart_verdict"] == "as specified"
         and wr_sched["first_request_wire_rel_s"] == 0.6 and wr_sched["end_wire_s"] == 0.7),
        ("wire_restart: relative to the replay's first frame on the wire",
         wr_off["gate_closed_windows_wire_s"] == wr["gate_closed_windows_wire_s"]
         and wr_off["first_request_wire_rel_s"] == 0.9 and wr_off["end_wire_s"] == 1.0),
        ("wire_restart: not every frame on the wire -> VOID, no windows",
         wr_none["restart_verdict"].startswith("VOID") and wr_none["gate_closed_windows_wire_s"] is None),
        ("wire_restart: stale frames after the boot -> NOT, whatever the windows",
         A.wire_restart(A.on_wire(req_seq, late2), pt, ep, 0.0, "NOT as specified: 1 stale", 0.6, True,
                        0.1)["restart_verdict"].startswith("NOT as specified: 1 stale")),
    ]
    # replay_lag: due epochs 100.0.., wire = due + clock offset 0.002 + lateness
    sched = [100.0, 100.1, 100.2, 100.3, 100.4]
    wire = [100.002, 100.102, 100.262, 100.382, 100.402]
    lg = A.replay_lag(sched, wire, 0.002, 100.0)
    checks += [
        ("replay_lag: max 0.08 s at 0.3 s, the clock offset taken out",
         lg["max_s"] == 0.08 and lg["max_at_s"] == 0.3),
        ("replay_lag: median, and the frames over the 0.05 s mark from 0.2 s to 0.3 s",
         lg["median_s"] == 0.0 and lg["over_mark"] == 2 and lg["over_mark_from_s"] == 0.2
         and lg["over_mark_to_s"] == 0.3),
        ("replay_lag: counts differ or no offset -> None",
         A.replay_lag(sched, wire[:4], 0.002, 100.0) is None and A.replay_lag(sched, wire, None, 100.0) is None),
    ]
    # capture_load: 11-bit, 8 bytes = 44 + 3 + 64 = 111 bits; 29-bit, 0 bytes = 67
    one = [(0.0, 1, bytes(8), False)]
    busy = [(k * 0.0002, 1, bytes(8), False) for k in range(500)]          # 0.1 s of frames 0.2 ms apart
    calm = [(0.1 + k * 0.001, 1, bytes(8), False) for k in range(100)]     # then 1 per ms
    cl = A.capture_load(busy + calm)
    checks += [
        ("frame_bits: 11-bit 8 bytes 111, 29-bit 0 bytes 67",
         A.frame_bits(False, 8) == 111 and A.frame_bits(True, 0) == 67),
        ("capture_load: 500 x 111 bits in 0.1 s = 1.11 of 500 kbit/s, over full; 100 per 0.1 s = 0.222",
         cl["peak"] == 1.11 and cl["peak_at_s"] == 0.0 and cl["over_full_s"] == [0.0]),
        ("capture_load: one frame, nothing over full", A.capture_load(one)["over_full_s"] == []
         and A.capture_load(one)["peak"] == round(111 / 50000.0, 3)),
        ("capture_load: no frames -> None", A.capture_load([]) is None),
    ]
    # 2026-12-10 (gen-inhibit reviewer, E2): the page read keeps trip 6's counters (spec 11:
    # drv.bus_error, drv.rec, drv.tec, drv.state; err_n, err_age_ms, err_burst at the top);
    # every value distinct, so a field read from the wrong key or the wrong level shows
    page = {"uptime_ms": 4321, "mode": 4, "inhibit_live": False, "arm_block": 9, "reset_reason": "POWERON",
            "abort_reason": "", "skips_late": 0, "skips_withdrawn": 0, "err_n": 7, "err_age_ms": 3900,
            "err_burst": True, "bus_error": 999, "rec": 998,
            "drv": {"rx_missed": 1, "rx_overrun": 2, "bus_error": 12, "rec": 5, "tec": 6, "state": "running",
                    "err_n": 997}}
    row = A.read_row(100.0, page)
    fre = A.first_read_errors([row, A.read_row(100.2, dict(page, uptime_ms=4521, err_n=8))])
    nodrv = A.read_row(100.0, dict(page, drv=None))
    try:                            # a raise is this check failing, not the test crashing
        old = A.first_read_errors([(100.0, 4321, 4, False, 9, "POWERON", "", 0, 0, 1, 2)])
    except Exception:               # noqa: BLE001
        old = None
    checks += [
        ("read_row: indices 0-10 keep their meaning",
         row[:11] == (100.0, 4321, 4, False, 9, "POWERON", "", 0, 0, 1, 2)),
        ("read_row: 11 drv.bus_error, 12 err_n, 13 err_age_ms, 14 drv.rec, 15 err_burst, 16 drv.tec, 17 drv.state",
         row[11:] == (12, 7, 3900, 5, True, 6, "running")),
        ("read_row: drv null (no driver) -> its fields None, the page's own kept",
         nodrv[9:12] == (None, None, None) and nodrv[14] is None and nodrv[16:] == (None, None)
         and nodrv[12] == 7 and nodrv[15] is True),
        ("first_read_errors: the earliest read, by name",
         fre == {"uptime_ms": 4321, "abort_reason": "", "bus_error": 12, "err_n": 7, "err_age_ms": 3900,
                 "rec": 5, "err_burst": True, "tec": 6, "state": "running"}),
        ("first_read_errors: no read -> None", A.first_read_errors([]) is None),
        ("first_read_errors: a row from before 2026-12-10 -> the counters None",
         old is not None and old["uptime_ms"] == 4321
         and all(old[k] is None for k in ("bus_error", "err_n", "err_age_ms", "rec", "err_burst", "tec", "state"))),
    ]
    # 2026-12-10 (trip 6's W measurement): --get PATH@S, a GET at S s from the replay's first frame
    def bad_get(t):
        try:
            A.parse_get(t)
        except ValueError:
            return True
        return False

    class Clock:
        def __init__(self):
            self.t = 0.0

        def perf(self):
            return self.t

        def sleep(self, s):
            self.t += s

    ck = Clock()
    calls = []

    def flaky(path):
        calls.append((path, ck.t))
        if len(calls) < 3:
            raise OSError("unreachable")
        return 200, '{"probe":"gi_errtime","isr":[]}'
    g = A.get_at(5.0, "/gi_errtime", flaky, perf=ck.perf, sleep=ck.sleep)
    ck2 = Clock()
    never = A.get_at(1.0, "/x", lambda p: (_ for _ in ()).throw(OSError("down")), perf=ck2.perf, sleep=ck2.sleep,
                     deadline_s=3.0)
    ck3 = Clock()
    text = A.get_at(0.0, "/x", lambda p: (200, "not json"), perf=ck3.perf, sleep=ck3.sleep)
    d = tempfile.mkdtemp(prefix="ab_get_", dir=gi_paths.scratch("test_autoarm_boot_to_live"))
    try:
        summ = A.gets_summary([("/gi_errtime", 38.0), ("/gi_errtime", 70.0)],
                              [dict(g, at_s=38.0), None], d, "STAMP")
        files = sorted(os.listdir(d))
        kp = os.path.join(d, "autoarm_STAMP_get0.json")
        kept = json.load(open(kp)) if os.path.exists(kp) else {}
    finally:
        gi_paths.remove_tree(d)
    checks += [
        ("parse_get: PATH@S", A.parse_get("/gi_errtime@38") == ("/gi_errtime", 38.0)
         and A.parse_get("/a@b@-1.5") == ("/a@b", -1.5)),
        ("parse_get: no @, no leading /, or no number refused",
         bad_get("/gi_errtime") and bad_get("gi_errtime@3") and bad_get("/x@soon")),
        ("get_at: not before its time; retried on an error until it answers",
         calls[0][1] >= 5.0 and len(calls) == 3 and g["attempts"] == 3 and g["http_status"] == 200
         and g["error"] is None and g["answer"] == {"probe": "gi_errtime", "isr": []}),
        ("get_at: never answering gives up past the deadline with the error kept",
         never["http_status"] is None and never["error"].startswith("OSError") and 3.0 <= ck2.t - 1.0 < 4.0),
        ("get_at: a body that is not JSON kept as text", text["answer"] is None and text["body"] == "not json"),
        ("gets_summary: an answered get written beside the record; an unanswered one has no file",
         files == ["autoarm_STAMP_get0.json"] and kept["answer"] == g["answer"]
         and summ[0]["file"] == "autoarm_STAMP_get0.json" and summ[0]["http_status"] == 200
         and summ[1]["file"] is None and summ[1]["error"] == "not answered before the replay closed"),
    ]
    # 2026-12-11 (E3): --x2-pulses AT:N:INTERVAL_MS[:W]
    def bad_pulses(t):
        try:
            A.parse_pulses(t)
        except ValueError:
            return True
        return False

    class FakeCon:
        def __init__(self, clock, ack=True, done=True):
            self.clock, self.sent, self.ack, self.done = clock, [], ack, done
            self.waits = []

        def send(self, line):
            self.sent.append((line, self.clock.t))

        def wait(self, pred, timeout, since):
            self.waits.append(timeout)
            for p in ({"kind": "ACK", "raw": "JAMMER ACK PULSES"}, {"kind": "DONE", "raw": "JAMMER DONE n=12"}):
                if pred(p) and (self.ack if p["kind"] == "ACK" else self.done):
                    return since + 0.01, p
            return None
    pc = Clock()
    con = FakeCon(pc)
    spec = A.parse_pulses("-5.3:12:30")
    pr = A.pulses_at(2.0, spec, con, perf=pc.perf, sleep=pc.sleep)
    con2 = FakeCon(Clock(), ack=False, done=False)
    pr2 = A.pulses_at(0.0, A.parse_pulses("1:3:100:40"), con2, perf=con2.clock.perf, sleep=con2.clock.sleep)
    pt = A.pulse_times({"t_sent": 106.5, "t_done": 107.0, "n": 12}, 100.0, 105.8, 106.2)
    checks += [
        ("parse_pulses: AT:N:INTERVAL_MS, W defaults to B6's 20; a fourth field is W",
         spec == {"at_s": -5.3, "n": 12, "interval_ms": 30, "w": 20}
         and A.parse_pulses("1:3:100:40")["w"] == 40),
        ("parse_pulses: wrong field count, non-numbers and zeros refused",
         bad_pulses("1:2") and bad_pulses("1:2:3:4:5") and bad_pulses("x:2:3") and bad_pulses("1:0:3")
         and bad_pulses("1:2:0")),
        ("pulses_at: one PULSES W N INTERVAL, sent not before its time",
         con.sent == [("PULSES 20 12 30", con.sent[0][1])] and con.sent[0][1] >= 2.0),
        ("pulses_at: ACK and DONE kept; DONE waited for the pulses' span + 5 s",
         pr["ack"] == "JAMMER ACK PULSES" and pr["done"] == "JAMMER DONE n=12" and con.waits == [3.0, 12 * 0.03 + 5.0]),
        ("pulses_at: no ACK or DONE -> None kept, not invented", pr2["ack"] is None and pr2["done"] is None
         and con2.sent[0][0] == "PULSES 40 3 100"),
        ("pulse_times: from the first frame, the on and the boot",
         pt["sent_from_first_frame_s"] == 6.5 and pt["sent_from_on_s"] == 0.7 and pt["sent_from_boot_s"] == 0.3
         and pt["done_from_on_s"] == 1.2),
        ("pulse_times: an unknown reference gives None", A.pulse_times({"t_sent": 1.0}, 0.0, None, None)
         ["sent_from_on_s"] is None),
    ]
    fails = []
    for label, ok in checks:
        print("  %-4s %s" % ("ok" if ok else "FAIL", label))
        if not ok:
            fails.append(label)
    print("PASS" if not fails else "FAIL: %d" % len(fails))
    return 1 if fails else 0


MUTANTS = [
    # 2026-12-28 (Q129): the speed reference by its raw value
    ("condition 6: the speed reference not read", "vcm_ask.asks_by_speed(vcm_ask.rpm_ref_raw(pt_db, d)) or ", ""),
    # 2026-12-11 (E3): --x2-pulses
    ("pulses_at: no wait for its time", "    while perf() < due:\n        sleep(0.0005)\n    t = time.time()",
     "    t = time.time()"),
    ("pulses_at: N and W swapped", 'con.send("PULSES %d %d %d" % (spec["w"], spec["n"], spec["interval_ms"]))',
     'con.send("PULSES %d %d %d" % (spec["n"], spec["w"], spec["interval_ms"]))'),
    ("pulses_at: DONE waited 3 s", 'spec["n"] * spec["interval_ms"] / 1000.0 + 5.0, t)', '3.0, t)'),
    ("parse_pulses: W default 10", "w = int(parts[3]) if len(parts) == 4 else 20", "w = int(parts[3]) if len(parts) == 4 else 10"),
    ("parse_pulses: zero N accepted", "if n < 1 or iv < 1 or w < 1:", "if iv < 1 or w < 1:"),
    ("pulse_times: from the boot is from the on", '(("first_frame", epoch_base), ("on", on_epoch), ("boot", boot_epoch))',
     '(("first_frame", epoch_base), ("on", on_epoch), ("boot", on_epoch))'),
    # 2026-12-10 (W): --get
    ("get_at: no wait for its time", "    while perf() < due:\n        sleep(0.001)\n    out = {",
     "    out = {"),
    ("get_at: no retry", "            if perf() - due >= deadline_s:\n                return out",
     "            if True:\n                return out"),
    ("get_at: retries forever", "            if perf() - due >= deadline_s:\n                return out",
     "            if perf() - due >= deadline_s * 1000:\n                return out"),
    ("gets_summary: no file written", "            with open(os.path.join(runs, name), \"w\", encoding=\"utf-8\") as fh:\n                json.dump(g, fh, indent=1)",
     "            pass"),
    ("parse_get: a path without / accepted", 'if not sep or not path.startswith("/"):', "if not sep:"),
    # 2026-12-10 (E2): trip 6's counters in the page read
    ("read_row: bus_error from the page's top", 'drv.get("rx_overrun"), drv.get("bus_error"), p.get("err_n")',
     'drv.get("rx_overrun"), p.get("bus_error"), p.get("err_n")'),
    ("read_row: err_n from drv", 'drv.get("bus_error"), p.get("err_n"), p.get("err_age_ms")',
     'drv.get("bus_error"), drv.get("err_n"), p.get("err_age_ms")'),
    ("read_row: rec from the page's top", 'drv.get("rec"), p.get("err_burst")', 'p.get("rec"), p.get("err_burst")'),
    ("read_row: err_burst dropped", 'drv.get("rec"), p.get("err_burst")', 'drv.get("rec"), None'),
    ("first_read_errors: the last read", "    r = reads_after[0]\n", "    r = reads_after[-1]\n"),
    ("first_read_errors: an old row raises", "out[name] = r[i] if len(r) > i else None", "out[name] = r[i]"),
    ("no 0x411 since the marker", "return self.marker and self.since and self.closed",
     "return self.marker and self.closed"),
    ("the marker never clears", "if self.marker and ((self.t440 is not None and t - self.t440 > FRESH_S)",
     "if False and ((self.t440 is not None and t - self.t440 > FRESH_S)"),
    ("state 6 counts as closed", "self.t440, self.closed = t, s in (11, 12)", "self.t440, self.closed = t, s in (6, 11, 12)"),
    ("the marker set again on every closed 0x440", "if self.closed and not self.marker:", "if self.closed:"),
    ("condition 2 left out of the windows", 'or (contactors and not c2.ok(t))))', '))'),
    ("any OUT1 in the journal", "if sent is not None and t >= sent - 0.5]", "if sent is not None]"),
    # 2026-12-01: the replay's wait and the witness count
    ("the replay's wait busy-waits", "time.sleep(left - SPIN_S if left > SPIN_S else 0)", "pass"),
    ("the wait sleeps past its time", "time.sleep(left - SPIN_S if left > SPIN_S else 0)",
     "time.sleep(left + 0.006)"),
    ("witness_count: kept up on any count", '"kept_up": n_logged >= n_sent}', '"kept_up": True}'),
    ("witness_count: device frames not allowed for", '"kept_up": n_logged >= n_sent}',
     '"kept_up": n_logged == n_sent}'),
    # 2026-12-01 (gen-inhibit reviewer): on the wire, the replay's lateness, the capture's load
    ("on_wire: a short witness list accepted", "if not sent or len(wire_times) != len(sent) or any(w is None for w in wire_times):",
     "if not sent:"),
    ("on_wire: the capture's times kept", "return [(w, i, d, x) for w, (_t, i, d, x) in zip(wire_times, sent)]",
     "return [(_t, i, d, x) for w, (_t, i, d, x) in zip(wire_times, sent)]"),
    ("wire_gate: not relative to the first frame on the wire",
     'out["contactors_open_wire_s"] = round(c2 - keyon_wire, 4)', 'out["contactors_open_wire_s"] = round(c2, 4)'),
    ("wire_gate: the wrong request", "req = cmds[q] if (q is not None and q < len(cmds)) else None",
     "req = cmds[0] if (q is not None and q < len(cmds)) else None"),
    ("replay_lag: the clock offset left in", "lag = [(w - off - s, s - t0)", "lag = [(w - s, s - t0)"),
    ("replay_lag: the mark not applied", "over = [r for v, r in lag if v > LAG_MARK_S]", "over = [r for v, r in lag]"),
    ("frame_bits: no interframe space", "return (64 if ext else 44) + 3 + 8 * dlc", "return (64 if ext else 44) + 8 * dlc"),
    ("capture_load: a window at full counted as over", "if bins[b] > cap]", "if bins[b] >= cap * 0.2]"),
    # 2026-12-02 (gen-inhibit reviewer, batch item 3): restart_verdict on the wire
    ("wire_restart: windows not relative to the first frame on the wire",
     "win = [(round(a - keyon_wire, 4), round(b - keyon_wire, 4)) for a, b in win]",
     "win = [(round(a, 4), round(b, 4)) for a, b in win]"),
    ("wire_restart: the verdict without the windows",
     "restart_verdict(golive, live_rel, win, held, req, boot_rel, end, wake)",
     "restart_verdict(golive, live_rel, [], held, req, boot_rel, end, wake)"),
    ("wire_restart: the wrong request", "req = round(cmds[q] - keyon_wire, 4) if q is not None else None",
     "req = round(cmds[0] - keyon_wire, 4) if q is not None else None"),
    ("wire_restart: the end at the first frame", "end = round(sent_wire[-1][0] - keyon_wire, 4)",
     "end = round(sent_wire[0][0] - keyon_wire, 4)"),
    ("wire_restart: no frames on the wire not VOID", '"restart_verdict": "VOID: the gate windows not placed',
     '"restart_verdict": "as specified: the gate windows not placed'),
]


def mutants():
    src = open(TARGET).read()
    d = tempfile.mkdtemp(prefix="ab_mut_", dir=os.environ.get("AB_TMP") or gi_paths.scratch("test_autoarm_boot_to_live"))
    caught = 0
    try:
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("NOT APPLIED  %s (%d matches)" % (name, src.count(old)))
                continue
            p = os.path.join(d, "autoarm_boot_to_live.py")
            open(p, "w").write(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=dict(os.environ, AB_TARGET=p),
                               capture_output=True, text=True, timeout=600)
            ok = r.returncode == 1 and "FAIL" in r.stdout and "Traceback" not in r.stderr
            caught += ok
            print("%s  mutant %-44s %s" % ("ok  " if ok else "FAIL", name, "caught" if ok else
                                          "NOT CAUGHT (exit %d)" % r.returncode), flush=True)
    finally:
        gi_paths.remove_tree(d)
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    if "--mutants" in sys.argv:
        sys.exit(mutants())
    sys.exit(main())
