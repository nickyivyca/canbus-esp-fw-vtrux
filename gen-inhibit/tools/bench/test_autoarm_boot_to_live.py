"""Harness test for autoarm_boot_to_live: boot instant, clock offset, first live frame; since
2026-11-30 condition 2 (Contactors) in the gate windows and the supply's journal times
(power_times).

    py -3.14 gen-inhibit/tools/bench/test_autoarm_boot_to_live.py   (from the repo root)
    python3.13 -B test_autoarm_boot_to_live.py --mutants   copies of the tool with one of the
        2026-11-30 or 2026-12-01 rules removed; each must fail a check

Since 2026-12-01 also the replay's wait (wait_until) and the witness count: a busy wait in
the replay loop starved the witness thread in bench run gen-inhibit-bench_20261201T153353_0f8f.
"""
import importlib.util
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

    def c051(t, rpm_ref, torque):
        return (t, 0x051, pt.encode_message(0x051, {"gen_rpm_ref": rpm_ref, "gen_torque_cmd": torque},
                                            strict=False), False)

    def c054(t, rpm):
        return (t, 0x054, ep.encode_message(0x054, {"GENE_RotSpd": rpm, "GENE_EmergcyStp_flg": 0},
                                            strict=False), False)
    fr = [c051(0.0, -1, 0), c051(1.0, -1, 0), c051(2.0, -1, 328), c054(2.5, 500), c051(3.0, -1, 0),
          c054(3.5, 100), c051(4.0, -1, 0), c051(5.0, 1500, 0)]
    win, q = A.gate_closed_windows(fr, pt, ep, contactors=False)
    vcm = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0]

    # condition 2 (2026-11-30): 0x440 bcm_mainc_stat fresh (0.5 s) and 11 or 12, and a 0x411 since the
    # SoC-valid marker was set (spec 6.2: set on a closed 0x440, cleared when 0x411 or 0x440 goes stale)
    zero440 = {s.name: 0 for s in ep.get_message_by_frame_id(0x440).signals}

    def c440(t, stat):
        return (t, 0x440, ep.encode_message(0x440, dict(zero440, bcm_mainc_stat=stat), strict=False), False)

    def c411(t):
        return (t, 0x411, bytes(8), False)
    seq = [c051(0.0, -1, 0), c440(0.05, 6), c411(0.07), c051(0.1, -1, 0), c440(0.15, 11), c051(0.2, -1, 0),
           c411(0.25), c051(0.3, -1, 0), c440(0.35, 11), c411(0.4), c051(0.5, -1, 0)]
    cw, _q = A.gate_closed_windows(seq, pt, ep)
    stale = [c440(0.0, 11), c411(0.05), c051(0.1, -1, 0), c411(0.3), c411(0.6), c051(0.7, -1, 0), c411(0.9),
             c440(1.0, 11), c051(1.05, -1, 0), c411(1.1), c051(1.2, -1, 0)]
    sw, _q = A.gate_closed_windows(stale, pt, ep)
    reopen = [c440(0.0, 12), c411(0.05), c051(0.1, -1, 0), c440(0.2, 6), c051(0.25, -1, 0), c411(0.3),
              c440(0.4, 12), c051(0.45, -1, 0)]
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
        ("gate closed while torque != 0 OR GENE >= 300 rpm, open between, closed again on gen_rpm_ref >= 0",
         win == [(2.0, 3.0), (5.0, 5.0)]),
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
    fails = []
    for label, ok in checks:
        print("  %-4s %s" % ("ok" if ok else "FAIL", label))
        if not ok:
            fails.append(label)
    print("PASS" if not fails else "FAIL: %d" % len(fails))
    return 1 if fails else 0


MUTANTS = [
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
