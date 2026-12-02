"""Can the switch-discard cases FAIL? (tester, 2026-12-02; first written
2026-10-16 at the reviewer's request as a PASS witness)

test_l2_bridge's `bridge-ok-switch-discard` was a known FAIL from src
36edf3e55552 (2026-10-16) until the bridge's T14 adoption (charge-interposer
implementor item 3, 843558ae..7c63019a, 2026-12-02): bridged frames discarded
at the switch to listen-only were not counted, so bridge_ok stayed set (spec
2.3 / 8.2, spec 12's 2.3 entry). Until then this script built a PASS WITNESS,
a copy of main.cpp that booked those frames, to show the case could pass.

With the kept-driver switch (twai_port T14) the switch holds the frames still
queued toward the vehicle and hands each one, with the tag it was sent with,
to the bridge's hook (T17), and the bridge books each bridged one as a
bridged frame that failed to reach the vehicle; the board's own frames are
not booked (spec 2.4, stage (b), user 2026-11-28). Both cases now pass on the
real main.cpp, so this script shows that each can FAIL. Two copies of
main.cpp, in a scratch_dir run folder (removed in a finally) and never in
src, each with one edit to the bridge's held-frame hook:

  unbooked:    no held frame is booked;
  all-booked:  every held frame is booked, the board's own included.

Expected:
  pristine src:  both cases PASS;
  unbooked:      bridge-ok-switch-discard FAILS, on its spec check only;
                 bridge-ok-switch-discard-diag-only PASSES;
  all-booked:    bridge-ok-switch-discard PASSES;
                 bridge-ok-switch-discard-diag-only FAILS, on its spec
                 check only.

Run on a machine with g++ (madhouse-debian), with INTERPOSER_CODE (the
clone's charge-interposer/) and L3_STIMULUS set:
  python3 -B charge-interposer/harness_checks/switch_discard_witness.py
"""

import os
import shutil
import subprocess
import sys

# charge-interposer/, found from this file (port step 0, 2026-10-26):
# paths.code_dir() refuses an INTERPOSER_CODE naming another tree.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import paths                                           # noqa: E402
import scratch_dir                                     # noqa: E402
CODE = paths.code_dir()
HB = os.path.join(CODE, "fw_harness", "host_bridge")
SRC = os.path.join(CODE, "firmware", "main")
WORK = None            # this run's scratch_dir folder, made by main()
CASES = ("bridge-ok-switch-discard", "bridge-ok-switch-discard-diag-only")
SPEC_CHECK = {
    CASES[0]: "bridged frames discarded at the switch to listen-only are "
              "counted",
    CASES[1]: "the board's own frames discarded at the switch do NOT clear "
              "bridge_ok",
}

# The bridge's hook for the frames a switch to listen-only held (main.cpp's
# onVehicleHeld(), twai_port T17, item 3): one line, edited per copy.
HOOK = "  if (held_frames.held(tag)) veh_bridge_fail++;\n"
COPIES = {
    "unbooked": "  (void)tag;   // CAN-FAIL COPY (tester): nothing booked\n",
    "all-booked": "  (void)tag; veh_bridge_fail++;   // CAN-FAIL COPY "
                  "(tester): own frames booked too\n",
}

# test_l2_bridge as host_bridge/run.sh builds it, by its l2_build.sh (port
# step 2b: on the shared vehicle port and TWAI driver fake, which it finds
# from TWAI_FAKE_DIR or the pinned checkout).
L2_BUILD = os.path.join(HB, "l2_build.sh")


def build(src_dir, out):
    if os.path.exists(out):
        os.remove(out)
    r = subprocess.run(["bash", L2_BUILD, out, HB, src_dir],
                       capture_output=True, text=True)
    if r.returncode == 2:
        print("refused, nothing built: %s" % (r.stdout + r.stderr).strip())
        raise SystemExit(2)
    if r.returncode != 0 or not os.path.exists(out):
        raise SystemExit("build from %s failed:\n%s" % (
            src_dir, (r.stdout + r.stderr)[-2000:]))


def run(binary, case):
    r = subprocess.run([binary, case], capture_output=True, text=True)
    fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
    info = [ln for ln in r.stdout.splitlines() if ln.startswith("  --  ")]
    return r.returncode, fails, info


def main():
    global WORK
    WORK = scratch_dir.make("switch-discard-witness")
    try:
        return _main()
    finally:
        scratch_dir.remove(WORK)


def make_copy(label, line):
    wsrc = os.path.join(WORK, "src_" + label)
    shutil.copytree(SRC, wsrc)
    mp = os.path.join(wsrc, "main.cpp")
    with open(mp, encoding="utf-8") as f:
        s = f.read()
    if s.count(HOOK) != 1:
        raise SystemExit("CAN-FAIL EDIT DID NOT APPLY (the hook line found "
                         "%d times) -- meaningless" % s.count(HOOK))
    s = s.replace(HOOK, line)
    with open(mp, "w", encoding="utf-8", newline="") as f:
        f.write(s)
    return wsrc


def _main():
    binaries = [("pristine", os.path.join(WORK, "l2_pristine"))]
    build(SRC, binaries[0][1])
    for label, line in COPIES.items():
        out = os.path.join(WORK, "l2_" + label)
        build(make_copy(label, line), out)
        binaries.append((label, out))

    bad = 0
    want = {
        ("pristine", CASES[0]): "pass",
        ("pristine", CASES[1]): "pass",
        ("unbooked", CASES[0]): "fail-on-spec",
        ("unbooked", CASES[1]): "pass",
        ("all-booked", CASES[0]): "pass",
        ("all-booked", CASES[1]): "fail-on-spec",
    }
    for label, binary in binaries:
        for case in CASES:
            rc, fails, info = run(binary, case)
            exp = want[(label, case)]
            if exp == "pass":
                ok = rc == 0 and not fails
            else:
                ok = (rc != 0 and len(fails) == 1
                      and SPEC_CHECK[case] in fails[0])
            print("%s  %-10s %-36s rc=%d, %d FAIL line(s); expected %s" % (
                "ok  " if ok else "FAIL", label, case, rc, len(fails), exp))
            for ln in info:
                print("        " + ln.strip())
            for ln in fails:
                print("        " + ln[:150])
            bad += 0 if ok else 1
    if bad:
        print("\n%d FAILED" % bad)
        return 1
    print("\nswitch_discard_witness: all OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
