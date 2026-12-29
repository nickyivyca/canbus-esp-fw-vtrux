"""Rebuild the capture-derived differential traces and check them against
their pins (spec 9.1; tester, 2026-10-16, coverage gap 6).

`above83` and `charging45` had no recorded source window, so nothing showed
they could be rebuilt from their captures (evidence 9.1). Found 2026-10-16 by
frame content (each trace's first frames searched for in the captures, with a
control pattern that must match): each is the WHOLE capture, on the
powertrain bus, rebased to its first frame by replay.iter_pt. `evap80` is a
window of its capture, by the recipe it was made with (firmware/README.md);
it is rebuilt here from 2026-12-28.

    trace       capture (capture_pins.CAPTURES)   bus  window
    above83     chargeagain3                      2    whole
    charging45  charging45                        3    whole
    evap80      evap_80pct                        3    7000-7600 s, the
                                                       charge-control ids

make_golden.py reads each capture through shared/models' reader, by its pin
(replay.open_capture), so a capture that is not its pin stops the rebuild.
The two whole traces and evap80 were pinned again on 2026-12-28, when that
reader came in: the same frames, but its times are exact, and the old ones
were 1 ms early on about 3 % of the frames (replay.py, "TIME").

Each trace is rebuilt with make_golden.py, the bus passed explicitly, into
a scratch_dir run folder removed in a finally (regenerable output stays
out of SeaDrive; 2026-10-31, before, a temp folder never removed), and its
sha256 compared with capture_pins.TRACE_PINS -- the pin, never the fixture
file. --can-fail rebuilds each with the window ending 1 s early and with the
wrong bus, and requires every one of those to MISS its pin.

Run from anywhere, with REVERSE_IT_DIR and CANARCHIVE_LOCAL or
CANARCHIVE_SSH set (the captures); the code is the tree this file is in
(moved into git from reverse-it's interposer-firmware/ folder, port step 0,
2026-10-26):
  python3.13 -B charge-interposer/rebuild_capture_traces.py [--can-fail]
"""

import hashlib
import os
import subprocess
import sys

# this file is in charge-interposer/ itself; paths.code_dir() refuses an
# INTERPOSER_CODE naming another tree (port step 0, 2026-10-26)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths                       # noqa: E402
import scratch_dir                 # noqa: E402
CODE = paths.code_dir()
import capture_pins as CP           # noqa: E402

MAKE_GOLDEN = os.path.join(CODE, "fw_harness", "host_diff",
                           "make_golden.py")
OUT = None             # this run's scratch_dir folder, made by main()

# name -> (capture, bus, start_s, end_s or None for the capture's end,
#          the last frame's time in the pinned trace, ms, make_golden options)
RECIPES = {
    "above83": ("chargeagain3", 2, 0.0, None, 62221, []),
    "charging45": ("charging45", 3, 0.0, None, 467155, []),
    "evap80": ("evap_80pct", 3, 7000.0, 7600.0, 7599995,
               ["--charge-control"]),
}
WRONG_BUS = {"above83": 3, "charging45": 2, "evap80": 2}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def rebuild(name, capture, bus, start_s, end_s, opts, tag):
    base = "%s_%s" % (name, tag)
    cmd = [sys.executable, "-B", MAKE_GOLDEN, capture,
           "--name", base, "--bus", str(bus), "--start", "%.3f" % start_s,
           "--outdir", OUT] + opts
    if end_s is not None:
        cmd += ["--end", "%.3f" % end_s]
    r = subprocess.run(cmd, capture_output=True, text=True)
    path = os.path.join(OUT, base + ".trace")
    if r.returncode != 0 or not os.path.isfile(path):
        print("    make_golden rc=%d: %s" % (r.returncode,
                                             (r.stderr or r.stdout)[-400:]))
        return None, 0
    with open(path, "rb") as f:
        lines = sum(1 for _ in f)
    return sha256(path), lines


def main():
    global OUT
    OUT = scratch_dir.make("rebuild-capture-traces")
    try:
        return _main()
    finally:
        scratch_dir.remove(OUT)


def _main():
    can_fail = "--can-fail" in sys.argv[1:]
    bad = 0
    for name, (capture, bus, start_s, end_s, last_ms, opts) in RECIPES.items():
        pin = CP.TRACE_PINS[name + ".trace"]
        print("%s: %s, bus %d, from %.3f s %s; pin %s" % (
            name, capture, bus, start_s, "to the end" if end_s is None
            else "to %.3f s" % end_s, pin[:16]))
        if not can_fail:
            got, n = rebuild(name, capture, bus, start_s, end_s, opts,
                             "rebuild")
            ok = got == pin
            print("  %s  rebuilt %s (%d lines) %s the pin" % (
                "ok  " if ok else "FAIL", (got or "nothing")[:16], n,
                "MATCHES" if ok else "does NOT match"))
            bad += 0 if ok else 1
            continue
        for tag, b, e in (("short1s", bus, last_ms / 1000.0 - 1.0),
                          ("wrongbus", WRONG_BUS[name], end_s)):
            got, n = rebuild(name, capture, b, start_s, e, opts, tag)
            # a rebuild that could not run shows nothing
            missed = got is not None and got != pin
            print("  %s  %s: rebuilt %s (%d lines) %s the pin" % (
                "ok  " if missed else "FAIL", tag, (got or "nothing")[:16], n,
                "misses" if missed else "gives nothing to compare with"
                if got is None else "MATCHES"))
            bad += 0 if missed else 1
    if bad:
        print("\n%d FAILED" % bad)
        return 1
    print("\nrebuild_capture_traces%s: all OK" % (
        " --can-fail" if can_fail else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
