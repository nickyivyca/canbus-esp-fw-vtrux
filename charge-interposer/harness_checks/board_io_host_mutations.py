"""Can test_board_io_host FAIL? The can-fail of the host definitions of
firmware/main/board_io.h (tester, 2026-12-05, the Arduino removal: spec 9,
"The interposer builds on ESP-IDF v5.4.2 with no Arduino component").

fw_harness/host_bridge/board_io_host.cpp defines board_io.h's time and
console calls on the host's virtual clock, with the console captured as
board_io.h gives it on the board (spec 8.3). test_board_io_host checks it.
This script builds that test from copies of host_bridge/, each with one
mutant of board_io_host.cpp, as host_bridge/run.sh builds it (l2_build.sh's
hb_shared, hb_c_objs and hb_test_inputs), and requires:

  the unmutated copy:  builds and PASSES (exit 0);
  every mutant:        builds and FAILS (a non-zero exit). A mutant that
                       does not build is a broken mutant, not a kill.

Each mutant's text must match exactly once. The copies are in a scratch_dir
run folder, removed in a finally.

Run on madhouse-debian in build.slice:
  systemd-run --user --scope --slice=build.slice \\
    python3.13 -B charge-interposer/harness_checks/board_io_host_mutations.py
Exit 0: the original passes and every mutant fails. 1 otherwise. 2 refused
(no shared folders, see l2_build.sh's hb_shared).
"""

import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CODE = os.path.dirname(HERE)
if CODE not in sys.path:
    sys.path.insert(0, CODE)

import scratch_dir                                    # noqa: E402

HB = os.path.join(CODE, "fw_harness", "host_bridge")
FW = os.path.join(CODE, "firmware", "main")
L2_BUILD = os.path.join(HB, "l2_build.sh")
TARGET = "board_io_host.cpp"
TEST = "test_board_io_host"
TIMEOUT_S = 300

# (name, the behaviour it breaks, old text, new text)
MUTANTS = [
    ("delay-ms-in-us", "delay_ms() advances ms microseconds",
     "hostclock::advance((uint64_t)ms * 1000u);", "hostclock::advance(ms);"),
    ("delay-us-none", "delay_us() advances nothing",
     "void delay_us(uint32_t us) { hostclock::advance(us); }",
     "void delay_us(uint32_t us) { (void)us; }"),
    ("now-ms-1024", "now_ms() divides by 1024",
     "(uint32_t)(hostclock::micros() / 1000u)",
     "(uint32_t)(hostclock::micros() / 1024u)"),
    ("now-ms-cut-first", "now_ms() cuts to 32 bits before dividing",
     "(uint32_t)(hostclock::micros() / 1000u)",
     "((uint32_t)hostclock::micros() / 1000u)"),
    ("now-us-ms", "now_us() is the milliseconds",
     "uint32_t now_us() { return (uint32_t)hostclock::micros(); }",
     "uint32_t now_us() { return (uint32_t)(hostclock::micros() / 1000u); }"),
    ("println-lf", "con_println() ends with \\n only",
     '  keep("\\r\\n", 2);', '  keep("\\n", 1);'),
    ("not-kept", "output is taken at once, not kept to its line end",
     "    if (s[i] != '\\n') continue;\n", "\n"),
    ("before-begin", "calls before con_begin() act",
     "  if (!c.begun) return;\n  for", "  for"),
    ("refused-begin", "a refused con_begin() still begins",
     "  c.begun = c.begin_ok;\n  return c.begun;",
     "  c.begun = true;\n  return c.begin_ok;"),
    ("ring-lost", "con_begin() does not record the ring's size",
     "  c.ring_bytes = tx_ring_bytes;\n", "  (void)tx_ring_bytes;\n"),
    ("drop-taken", "a line the host does not take is taken",
     "    if (c.host_takes) {", "    if (true) {"),
    ("drop-kept", "a dropped line stays kept and is taken with the next",
     "      c.last_dropped = true;\n    }\n    c.pending.clear();",
     "      c.last_dropped = true;\n      continue;\n    }\n    c.pending.clear();"),
    ("ready-ignores-drop", "con_ready() ignores a dropped line",
     "return c.begun && c.plugged && !c.last_dropped;",
     "return c.begun && c.plugged;"),
    ("ready-ignores-plug", "con_ready() ignores the plug",
     "return c.begun && c.plugged && !c.last_dropped;",
     "return c.begun && !c.last_dropped;"),
    ("taken-keeps-drop", "a taken line does not clear the dropped state",
     "      c.lines_taken++;\n      c.last_dropped = false;",
     "      c.lines_taken++;"),
    ("printf-short", "con_printf() cuts its text at 64 characters",
     "    keep(buf.data(), (size_t)n);",
     "    keep(buf.data(), n > 64 ? (size_t)64 : (size_t)n);"),
    ("read-signed", "con_read_byte() gives 0xff as -1",
     "  const unsigned char b = (unsigned char)c.in[0];",
     "  const signed char b = (signed char)c.in[0];"),
    ("read-none", "con_read_byte() never gives a byte",
     "  if (!c.begun || c.in.empty()) return -1;", "  return -1;"),
    ("read-before-begin", "con_read_byte() reads before con_begin()",
     "  if (!c.begun || c.in.empty()) return -1;",
     "  if (c.in.empty()) return -1;"),
]

BUILD = r"""
set -u
. "$1"
hb_shared || exit 2
case "$2" in
  objs) hb_c_objs "$4" "$3" "$5" || exit 1 ;;
  test)
    hb_test_inputs "$6" "$3" "$5" "$4"
    g++ -std=c++11 -O2 -Wall -Wextra -I "$3" -I "$5" "${HB_INC_SHARED[@]}" \
        ${HB_T_DEFS[@]+"${HB_T_DEFS[@]}"} -o "$7" "${HB_T_SRCS[@]}" \
        ${HB_T_OBJS[@]+"${HB_T_OBJS[@]}"} || exit 1
    ;;
esac
"""


def bash(*args):
    r = subprocess.run(["bash", "-c", BUILD, "board_io_host_mutations"]
                       + list(args), capture_output=True, text=True,
                       timeout=TIMEOUT_S)
    return r.returncode, r.stdout + r.stderr


def copy_hb(dest):
    os.makedirs(dest)
    for f in os.listdir(HB):
        if f.endswith((".cpp", ".h")):
            shutil.copy2(os.path.join(HB, f), dest)


def build_and_run(work, name, obj, text):
    hb = os.path.join(work, name, "hb")
    copy_hb(hb)
    with open(os.path.join(hb, TARGET), "w", encoding="utf-8",
              newline="") as f:
        f.write(text)
    binary = os.path.join(work, name, TEST)
    rc, out = bash(L2_BUILD, "test", hb, obj, FW, TEST, binary)
    if rc != 0:
        return None, out
    try:
        r = subprocess.run([binary], capture_output=True, text=True,
                           timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    return r.returncode, r.stdout


def main():
    with open(os.path.join(HB, TARGET), encoding="utf-8", newline="") as f:
        original = f.read()
    work = scratch_dir.make("board-io-host-mutants")
    bad = 0
    try:
        obj = os.path.join(work, "obj")
        os.makedirs(obj)
        rc, out = bash(L2_BUILD, "objs", HB, obj, FW)
        if rc == 2:
            print("REFUSED: no shared folders (l2_build.sh hb_shared)")
            print(out[-2000:])
            return 2
        if rc != 0:
            print("THE C OBJECTS DID NOT BUILD: nothing below would mean "
                  "anything")
            print(out[-2000:])
            return 1
        rc, out = build_and_run(work, "original", obj, original)
        if rc != 0:
            print("ORIGINAL %s: the test must build and pass on the "
                  "unmutated shim" % ("DID NOT BUILD" if rc is None
                                      else "FAILS"))
            print(out[-3000:])
            return 1
        print("%-20s PASS (as it must)" % "original")
        for name, what, old, new in MUTANTS:
            count = original.count(old)
            if count != 1:
                print("%-20s BROKEN MUTANT: its text matches %d times, not "
                      "once" % (name, count))
                bad += 1
                continue
            rc, out = build_and_run(work, name, obj,
                                    original.replace(old, new))
            if rc is None:
                print("%-20s BROKEN MUTANT: did not build" % name)
                print(out[-1500:])
                bad += 1
            elif rc == 0:
                print("%-20s SURVIVED: %s" % (name, what))
                bad += 1
            else:
                fails = [ln.strip() for ln in out.splitlines()
                         if ln.strip().startswith("FAIL")]
                print("%-20s killed  (%s; %d FAIL, first: %s)"
                      % (name, what, len(fails),
                         fails[0][6:] if fails else "exit %d" % rc))
    finally:
        scratch_dir.remove(work)
    print()
    if bad:
        print("%d of %d mutants survived or are broken" % (bad, len(MUTANTS)))
        return 1
    print("all %d mutants killed" % len(MUTANTS))
    return 0


if __name__ == "__main__":
    sys.exit(main())
