#!/usr/bin/env python3
"""The port cases' can-fail: each broken stand-in port must fail a case by a check.

    python3.13 -B shared/mcp2515_port/test/standins.py [--cc gcc] [--jobs N] [--only n,...]

test_port_on_fake.c is built against port_standin.c, the tester's own port
written from the spec, in place of the port: unbroken on the three chips, where
every case must pass, and once per rule broken (STANDIN_BROKEN=<n>, BROKEN
below) on the S3, where the run must end with exit 1 and a check's FAIL line.
A broken rule caught only by a sanitizer, a signal or the 60 s alarm is not
caught. The run passes only if all of that holds.

The builds go to a folder of this run's own under the worktree's scratch/,
removed when it ends, pass or fail.
"""
import argparse
import concurrent.futures
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SHARED = os.path.dirname(os.path.dirname(HERE))
ROOT = os.path.dirname(SHARED)
RUNS = os.path.join(ROOT, "scratch", "mcp2515_standins")

# n: the rule broken (the spec item it breaks).
BROKEN = {
    1: "no SPI reset at bring-up (M3)",
    2: "no oscillator wait after the reset (M3)",
    3: "every interrupt enabled, not the receive ones only (M3)",
    4: "no rollover of buffer 0 into buffer 1 (M3, M11)",
    5: "up reported without the mode read back (M3)",
    6: "the mode read-back waits 2 s (M13)",
    7: "the teardown does not count the rings (M4)",
    8: "a mode change to the same mode tears down and brings up (M4)",
    9: "a send loads a buffer over SPI (M5)",
    10: "a send stamped with its own time, not the last pass's (M5)",
    11: "the abort's resolve time waited inside the pass (M6, M8)",
    12: "TXP left unequal (M7)",
    13: "a buffer requested above one that waits (M7, errata DS80000179H item 1)",
    14: "an abandoned buffer free before its outcome is read (M7)",
    15: "the ring loaded from its tail (M7)",
    16: "the bound counted from the load (M8)",
    17: "TXnIF read as soon as the abort is placed (M8)",
    18: "the head aged only when a buffer is free (M8)",
    19: "one-shot transmission (M8)",
    20: "an unexplained buffer not counted failed (M8, M9)",
    21: "an overrun counted twice per buffer per pass (M9)",
    22: "the overrun flags counted as bus errors (M9)",
    23: "bus-off counted on every pass (M10)",
    24: "buffer 1 not read next after buffer 0 (M11)",
    25: "remote frames handed up with drop_rtr set (M2)",
    26: "counts cleared at bring-up (M9)",
    27: "no stall of the other core (M12)",
    28: "the other core stalled after the pins (M12)",
    29: "a core stalled already stalled again (M12)",
    30: "CS moved to GPIO before it is driven high (M12)",
    31: "a software reset in the stop (M12)",
    32: "the stop talks to a chip not set up (M12)",
    33: "the stop talks to the chip for another port (M12)",
    34: "the TXREQ bits reported in the wrong order (M12)",
    35: "the stop's time not reported (M12)",
    36: "an allocation at bring-up (M13)",
    37: "INT set up with an interrupt (M13)",
    38: "a failed setup keeps an allocation (M2)",
    39: "the SPI clock not the project's (M2)",
    40: "125 kbit/s set as 62.5 kbit/s (M2)",
    41: "an extended identifier decoded wrong (M3, M11)",
    42: "frames lost with the receive ring full not counted (M9)",
    43: "no high-water marks (M9)",
    44: "the flush not counted (M9)",
    46: "loopback set as normal mode (M2)",
    47: "listen-only set as normal mode (M2)",
    48: "can_port's no-ACK self-test taken (the backend)",
    49: "the receive losses not reported as a bound (M9, can_port C2)",
    51: "the stop's bit-bang at 10 us a half bit, over 1 ms (M12)",
    52: "a send refused with the ring full counted as refused (M5, M9)",
    53: "the lowest buffer whose lower buffers are free requested, not the highest (M7)",
    54: "every buffer free: loaded from TXB0 up, then one RTS for all (M7)",
    55: "every buffer free: loaded from TXB2 down, then requested from TXB0 up (M7, errata DS80000179H item 1)",
    56: "mcp2515_port_can_status() reads the status again, not the one handed in (the header)",
    57: "mcp2515_port_can_status() gives rx_queue_len 0 (the header, can_port C2)",
    58: "no abort before the teardown's mode change (M4)",
    59: "the teardown does not count the transmit buffers' frames (M4, M9)",
    60: "the teardown counts a buffer's frame that completed (M4, M9)",
    61: "the teardown reads the mode once, no bounded wait (M4)",
    62: "the teardown asks for configuration mode before the abort (M4)",
}


def remove_tree(path):
    def again(func, p, exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    try:
        shutil.rmtree(path, onerror=again)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def build(cc, out, target, broken):
    exe = os.path.join(out, "standin_t%d_b%d" % (target, broken))
    cmd = [cc, "-std=c11", "-O1", "-g", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
           "-fno-sanitize-recover=all", "-DMCP_FAKE_TARGET=%d" % target, "-DSTANDIN_BROKEN=%d" % broken,
           "-DCAN_PORT_HAVE_TWAI_PORT=0", "-DCAN_PORT_HAVE_MCP2515_PORT=1"]
    for i in ("host", ".", "../../twai_port/test/include", "../include", "..", "../../can_port/include",
              "../../can_port"):
        cmd.append("-I" + os.path.join(HERE, i))
    cmd += ["-o", exe] + [os.path.join(HERE, f) for f in (
        "test_port_on_fake.c", "port_standin.c", "../../can_port/can_port.c", "../../can_port/can_port_restart.c",
        "mcp_fake_idf.c", "mcp2515_fake.c")]
    r = subprocess.run(cmd, capture_output=True, text=True)
    return exe if r.returncode == 0 else None, r.stderr


def run_one(cc, out, target, broken):
    exe, err = build(cc, out, target, broken)
    if exe is None:
        return target, broken, "did not build", err.strip().splitlines()[:3]
    r = subprocess.run([exe], capture_output=True, text=True)
    fails = [ln.strip() for ln in r.stdout.splitlines() if ln.startswith("  FAIL ")]
    if broken == 0:
        verdict = "pass" if r.returncode == 0 else "FAIL"
        return target, broken, verdict, [ln for ln in r.stdout.splitlines() if "FAIL" in ln][:5]
    verdict = "caught" if r.returncode == 1 and fails else "NOT CAUGHT"
    return target, broken, verdict, fails[:2] or r.stdout.splitlines()[-2:]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--only", help="broken rules to run, comma separated (the unbroken builds always run)")
    a = ap.parse_args(argv)
    want = sorted(BROKEN) if not a.only else [int(x) for x in a.only.split(",")]
    out = os.path.join(RUNS, "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(out)
    jobs = [(t, 0) for t in (0, 1, 2)] + [(0, n) for n in want]
    ok = True
    try:
        with concurrent.futures.ThreadPoolExecutor(a.jobs) as ex:
            results = list(ex.map(lambda j: run_one(a.cc, out, j[0], j[1]), jobs))
        for target, broken, verdict, lines in results:
            name = "unbroken, target %d" % target if broken == 0 else "%2d %s" % (broken, BROKEN[broken])
            good = verdict in ("pass", "caught")
            ok = ok and good
            print("%-72s %s" % (name, verdict))
            if broken and good and lines:
                print("      by: %s" % lines[0])
            if not good:
                for ln in lines:
                    print("      " + ln)
        print("standins: %d broken rules, %s" % (len(want), "every one caught, unbroken passes"
                                                  if ok else "NOT ALL CAUGHT OR UNBROKEN FAILS"))
        return 0 if ok else 1
    finally:
        remove_tree(out)


if __name__ == "__main__":
    sys.exit(main())
