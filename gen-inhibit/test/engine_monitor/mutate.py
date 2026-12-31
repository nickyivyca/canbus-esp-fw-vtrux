#!/usr/bin/env python3
"""Change one thing at a time in a COPY of gi_engmon.c/.h and check that the
unit tests notice.

    python3 mutate.py [WORD]        only the mutants with WORD in their text

Exit 0: every mutant was caught by the case named for it. 1: one survived, was
caught by another case only, did not build, or its text was not found exactly
once. 2: the unchanged code does not pass, so nothing else means anything.
"""

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.normpath(os.path.join(HERE, "..", "..", "firmware", "main"))
sys.path.insert(0, os.path.normpath(os.path.join(HERE, "..", "..", "tools", "bench")))
import gi_paths  # noqa: E402

C, H, P = "gi_engmon.c", "gi_engmon.h", "gi_engmon_page.c"
JOBS = 8
# No warnings: a mutant may leave a parameter unused
CFLAGS = "-std=c11 -O1 -w"

# (what it breaks, file, old, new, the case that must fail)
MUTATIONS = [
    # The VCM's command, and the answer
    ("the reference read with the torque's zero", C, "le16(&data[3]) - ZERO_7FFF", "le16(&data[3]) - ZERO_8000", "command"),
    ("the road speed read with the torque's zero", C, "s->road_rpm = le16(&data[2]) - ZERO_7FFF", "s->road_rpm = le16(&data[2]) - ZERO_8000", "road"),
    ("a frame of 5 bytes read", C, "dlc < 6", "dlc < 5", "command"),
    ("the line turned the other way", H, "(-5240)", "(5240)", "idle"),
    ("the line flat below 1000 rpm", C, "* (rpm - EM_IDLE_REF_RPM) / 1000", "* (rpm > EM_IDLE_REF_RPM ? rpm - EM_IDLE_REF_RPM : 0) / 1000", "idle"),
    ("B0 not looked at", C, "cmd->b0 == EM_IDLE_B0 && ", "", "idle"),
    ("any reference from 1000 up", C, "cmd->ref_rpm == EM_IDLE_REF_RPM", "cmd->ref_rpm >= EM_IDLE_REF_RPM", "idle"),
    ("no lower side of the 10 Nm", C, "off >= -EM_IDLE_TOL_MNM && ", "", "idle"),
    ("no upper side of the 10 Nm", C, " && off <= EM_IDLE_TOL_MNM", "", "idle"),
    ("the answer has the VCM's own counter", C, "((rx[5] & 0x0F) + 1) & 0x0F", "rx[5] & 0x0F", "answer"),
    ("the answer's counter runs over 15", C, "(((rx[5] & 0x0F) + 1) & 0x0F)", "((rx[5] & 0x0F) + 1)", "answer"),
    ("the answer has another reference", C, "out[4] = rx[4];", "out[4] = 0x80;", "answer"),
    ("the answer has the inhibit's B0", C, "out[0] = rx[0];", "out[0] = 0x08;", "answer"),
    # The limits
    ("the cap's zero point 200 rpm higher", H, "#define EM_CAP_ZERO_RPM         2100", "#define EM_CAP_ZERO_RPM         2300", "cap"),
    ("rounded towards 0", C, "((x < 0 && x % by != 0) ? 1 : 0)", "0", "cap"),
    ("the cap stops at 0", H, "#define EM_CAP_MIN_MNM          (-20000)", "#define EM_CAP_MIN_MNM          0", "cap"),
    ("no most braking", C, "clamp(want_mnm, -EM_BRAKE_MAX_MNM, em_cap_mnm(rpm))", "clamp(want_mnm, -900000, em_cap_mnm(rpm))", "limit"),
    ("the step wins over the limits", C, "    m->torque_mnm = em_limit_mnm(em_ctl_want(&m->ctl, m->sig.engine_rpm),\n                                 m->sig.engine_rpm);",
     "    m->torque_mnm = clamp(em_limit_mnm(em_ctl_want(&m->ctl, m->sig.engine_rpm), m->sig.engine_rpm), m->ctl.last_mnm - 10000, m->ctl.last_mnm + 5000);", "answer"),
    # The controller
    ("a run starts from 0 Nm", C, "ctl->last_mnm  = vcm_mnm;", "ctl->last_mnm  = 0;", "step"),
    ("the two steps swapped", C, "ctl->last_mnm - EM_STEP_BRAKE_MNM,\n                 ctl->last_mnm + EM_STEP_DRIVE_MNM", "ctl->last_mnm - EM_STEP_DRIVE_MNM,\n                 ctl->last_mnm + EM_STEP_BRAKE_MNM", "step"),
    ("the step counts from what was asked", C, "    ctl->last_mnm = sent_mnm;", "    ctl->last_mnm = em_ctl_want(ctl, rpm);", "step"),
    ("the integral kept from the last run", C, "    ctl->integ_mnm = 0;\n", "", "controller"),
    ("the target 50 rpm lower", H, "#define EM_TARGET_RPM           1800", "#define EM_TARGET_RPM           1750", "controller"),
    ("no upper limit on the integral", C, "EM_INTEG_MIN_MNM, EM_INTEG_MAX_MNM);", "EM_INTEG_MIN_MNM, 90000);", "controller"),
    ("no lower limit on the integral", C, "EM_INTEG_MIN_MNM, EM_INTEG_MAX_MNM);", "-90000, EM_INTEG_MAX_MNM);", "controller"),
    ("the rounding taken as a limit", C, "want - sent_mnm >= EM_COUNT_MNM", "want > sent_mnm", "controller"),
    ("the integral runs on at the cap", C, "(want - sent_mnm >= EM_COUNT_MNM && err > 0)", "(want - sent_mnm >= EM_COUNT_MNM && 0)", "windup"),
    ("the integral runs on at the brake limit", C, "(sent_mnm - want >= EM_COUNT_MNM && err < 0)", "(sent_mnm - want >= EM_COUNT_MNM && 0)", "windup"),
    ("any limit stops the integral", C, "EM_COUNT_MNM && err > 0)", "EM_COUNT_MNM)", "windup"),
    # A run's start and end
    ("the start does not look at the signals", C, "if (!v->signals_ok || v->speed_old)", "if (v->speed_old)", "start"),
    ("the start does not look at the speed's age", C, "if (!v->signals_ok || v->speed_old)", "if (!v->signals_ok)", "start"),
    ("the start does not look at the VCM", C, "        return EM_WAIT_VCM_IDLE;", "        ;", "start"),
    ("599 rpm is enough", H, "#define EM_START_RPM_MIN        600", "#define EM_START_RPM_MIN        599", "start"),
    ("2301 rpm is allowed", H, "#define EM_START_RPM_MAX        2300", "#define EM_START_RPM_MAX        2301", "start"),
    ("a start at 37 mph", C, "v->road_rpm < EM_START_ROAD_RPM", "v->road_rpm < EM_END_ROAD_RPM", "start"),
    ("a start driving backwards", C, "v->road_rpm < EM_START_ROAD_RPM", "(v->road_rpm < 0 ? -v->road_rpm : v->road_rpm) < EM_START_ROAD_RPM", "start"),
    ("a start after 0.9 s", H, "#define EM_START_HOLD_US        1000000", "#define EM_START_HOLD_US        900000", "start"),
    ("a gap does not start the 1 s again", C, "    if (run->wait != EM_WAIT_HOLD)\n    {\n        run->holding = false;", "    if (run->wait != EM_WAIT_HOLD)\n    {", "start"),
    ("any frame starts a run", C, "!at_cmd || ", "", "start"),
    ("the run does not end with the VCM's idle", C, "        return EM_END_VCM;", "        ;", "end"),
    ("the run ends at 40 mph", C, "v->road_rpm < EM_END_ROAD_RPM", "v->road_rpm < EM_START_ROAD_RPM", "end"),
    ("37 mph itself ends it", C, "v->road_rpm < EM_END_ROAD_RPM", "v->road_rpm <= EM_END_ROAD_RPM", "end"),
    ("the reason of the end not kept", C, "        run->last_end = why;", "", "end"),
    # The modes
    ("a dry run sends", C, "    const bool sends = m->mode == EM_UNTIL_PASSED;", "    const bool sends = true;", "modes"),
    ("one monitor is enough", C, "sig->bit_b5 && sig->bit_b7", "sig->bit_b5 || sig->bit_b7", "modes"),
    ("the wrong bit of B5", C, "data[5] & 0x40", "data[5] & 0x20", "modes"),
    ("the wrong bit of B7", C, "data[7] & 0x08", "data[7] & 0x04", "modes"),
    ("the wrong bit of 0x63A", C, "data[6] & 0x20", "data[6] & 0x40", "modes"),
    ("a dry run refused with both bits", C, "mode == EM_UNTIL_PASSED && em_monitors_complete(&sig)", "em_monitors_complete(&sig)", "modes"),
    ("old bits refuse", C, "        && fresh(&sig.monitors_seen, now, EM_FRESH_US))", "        )", "modes"),
    ("the monitors do not end it", C, "        go_off(m, EM_OFF_PASSED);\n        return false;", "        ;", "modes"),
    ("an arm forgets the last Off's reason", C, "    m->off_why = off_why;\n", "", "modes"),
    ("Off can be armed", C, "        return EM_REFUSED_MODE;", "        ;", "modes"),
    ("a key-off does nothing", C, "        go_off(m, EM_OFF_KEY);\n        return false;", "        ;", "key"),
    ("the wrong bit of 0x592", C, "data[0] & 0x10", "data[0] & 0x20", "key"),
    ("the time of a dry run counts", C, "    if (sends)\n    {\n        if (out_of_band", "    if (1)\n    {\n        if (sends && out_of_band", "modes"),
    ("the time between runs counts", C, "    m->sent_at   = now;\n    m->band_i", "    m->band_i", "two_hours"),
    ("the time starts at zero with each run", C, "    m->run_since = now;", "    m->run_since = now;\n    m->running_us = 0;", "two_hours"),
    ("1 hour", H, "2LL * 3600", "1LL * 3600", "two_hours"),
    # The trips
    ("one frame is an overspeed", H, "#define EM_OVERSPEED_FRAMES     2", "#define EM_OVERSPEED_FRAMES     1", "overspeed"),
    ("two frames that are not in a row", C, "(uint8_t)(m->over_n + 1) : 0;", "(uint8_t)(m->over_n + 1) : m->over_n;", "overspeed"),
    ("3000 rpm itself is not over", C, "m->sig.engine_rpm >= EM_OVERSPEED_RPM", "m->sig.engine_rpm > EM_OVERSPEED_RPM", "overspeed"),
    ("an overspeed with no run on", C, "m->run.on && got == GOT_SPEED && overspeed(m)", "got == GOT_SPEED && overspeed(m)", "overspeed"),
    ("no overspeed in a dry run", C, "m->run.on && got == GOT_SPEED && overspeed(m)", "m->run.on && sends && got == GOT_SPEED && overspeed(m)", "overspeed"),
    ("a trip does not latch", C, "    if (m->trip != EM_TRIP_NONE)\n    {\n        return false;\n    }", "", "overspeed"),
    ("the first 5 s count", C, "now - m->run_since <= EM_BAND_GRACE_US", "0", "band"),
    ("the lower edge is outside", C, "m->sig.engine_rpm < EM_TARGET_RPM - EM_BAND_RPM", "m->sig.engine_rpm <= EM_TARGET_RPM - EM_BAND_RPM", "band"),
    ("the upper edge is outside", C, "m->sig.engine_rpm > EM_TARGET_RPM + EM_BAND_RPM", "m->sig.engine_rpm >= EM_TARGET_RPM + EM_BAND_RPM", "band"),
    ("nothing leaves the 20 s window", C, "- ((*b & bit) ? 1 : 0) + (out", "+ (out", "band"),
    ("the window kept from the last run", C, "    m->band_out  = 0;\n    memset(m->band, 0, sizeof m->band);", "", "band"),
    ("the band judged in a dry run", C, "        if (out_of_band(m, now))", "        if (0)", "band"),
    ("15 Nm itself is over", C, "off <= EM_FOLLOW_TOL_MNM && off >= -EM_FOLLOW_TOL_MNM", "off < EM_FOLLOW_TOL_MNM && off > -EM_FOLLOW_TOL_MNM", "follow"),
    ("only too much torque is judged", C, "off <= EM_FOLLOW_TOL_MNM && off >= -EM_FOLLOW_TOL_MNM", "off <= EM_FOLLOW_TOL_MNM", "follow"),
    ("the 0.3 s do not start again", C, "        m->astray = false;\n        return false;", "        return false;", "follow"),
    ("follow judged in a dry run", C, "m->run.on && sends && got == GOT_GEN", "m->run.on && got == GOT_GEN", "follow"),
    ("0.5 s itself is too old", C, "now - s->at <= most_us", "now - s->at < most_us", "lost"),
    ("0x617 has 0.5 s", H, "#define EM_FRESH_FAULT_US       1000000", "#define EM_FRESH_FAULT_US       500000", "lost"),
    ("0x471 not looked at", C, "!fresh(&s->gen_seen, now, EM_FRESH_US) ", "0 ", "lost"),
    ("0x5A2 not looked at", C, "!fresh(&s->road_seen, now, EM_FRESH_US) ", "0 ", "lost"),
    ("0x051 not looked at", C, "!fresh(&s->cmd_seen, now, EM_FRESH_US) ", "0 ", "lost"),
    ("an old speed does not end the run", C, "        return EM_END_SPEED_OLD;", "        ;", "lost"),
    ("a speed that stays lost does not trip", C, "            trip(m, EM_TRIP_LOST_SPEED);\n            return;", "            ;", "lost"),
    ("a speed that came back trips", C, "            m->speed_lost = false;\n        }", "            ;\n        }", "lost"),
    ("a VCM fault does not trip", C, "m->run.on && fault", "0", "lost"),
    ("a VCM fault does not keep it from starting", C, "gone == EM_TRIP_NONE && !fault", "gone == EM_TRIP_NONE", "lost"),
    ("a lost signal trips with no run on", C, "m->run.on && gone != EM_TRIP_NONE", "gone != EM_TRIP_NONE", "lost"),
    ("a short 0x054 counts", C, "        if (dlc >= 2)\n        {\n            s->engine_rpm", "        if (dlc >= 1)\n        {\n            s->engine_rpm", "lost"),
    ("the intercept's trip with no run on", C, "    if (m->run.on)\n    {\n        trip(m, EM_TRIP_INTERCEPT);", "    if (1)\n    {\n        trip(m, EM_TRIP_INTERCEPT);", "intercept"),
    # The inhibit's hold on the intercept, and the bus
    ("a run starts while the inhibit has the intercept", C, "        return EM_WAIT_BUSY;", "        ;", "busy"),
    ("an arm forgets that it is busy", C, "    m->busy = busy;\n    m->mode = mode;", "    m->mode = mode;", "busy"),
    ("a run goes on beside the inhibit", C, "    if (busy && m->run.on)", "    if (0)", "busy"),
    ("a dry run is taken for one that sends", C, "m->run.on && m->mode == EM_UNTIL_PASSED", "m->run.on", "busy"),
    ("a lost bus leaves it armed", C, "        go_off(m, EM_OFF_BUS);", "        ;", "bus"),
    ("a lost bus changes an old reason", C, "void em_bus_lost(em_t *m)\n{\n    if (m->mode != EM_OFF)", "void em_bus_lost(em_t *m)\n{\n    if (1)", "bus"),
    # The page
    ("a wait beside a trip", P, "m->trip == EM_TRIP_NONE && !m->run.on", "!m->run.on", "page"),
    ("old monitors read as live", P, "now - sig->monitors_seen.at <= EM_FRESH_US", "1", "page"),
    ("a frozen status reads as live", P, "!sig->status_frozen && ", "", "page"),
    ("no 0x63C reads as 0", P, "        return EM_MONITORS_NOT_RECEIVED;\n", "        return 0;\n", "page"),
    ("one complete reads as two", P, "(sig->bit_b5 ? 1 : 0) + (sig->bit_b7 ? 1 : 0)", "(sig->bit_b5 || sig->bit_b7) ? 2 : 0", "page"),
    ("a small negative torque loses its sign", P, "((mnm) < 0 ? \"-\" : \"\")", "((mnm) <= -1000 ? \"-\" : \"\")", "page"),
    ("the time in us", P, "m->running_us / 1000", "m->running_us", "page"),
    ("an off_reason while armed", P, "m->mode == EM_OFF ? off_name(m->off_why) : \"\"", "off_name(m->off_why)", "page"),
    ("the intercept's name beside another trip", P, "m->trip == EM_TRIP_INTERCEPT ? ic_trip : \"\"", "ic_trip", "page"),
    ("two names swapped", P, "return \"lost_471\"", "return \"lost_5a2\"", "names"),
]


def build_and_run(folder):
    """(return code of the tests, output); None as the code if they did not build"""
    r = subprocess.run(["make", "-s", "-C", folder, "CFLAGS=" + CFLAGS], capture_output=True, text=True)
    if r.returncode:
        return None, (r.stdout + r.stderr)[-600:]
    r = subprocess.run([os.path.join(folder, "engmon_test")], capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout


def copy(to):
    """This folder and the module's three files, laid out as in the repo"""
    folder, main = os.path.join(to, "test", "engine_monitor"), os.path.join(to, "firmware", "main")
    shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("engmon_test", "__pycache__"))
    os.makedirs(main)
    for f in (C, H, P):
        shutil.copy(os.path.join(MAIN, f), main)
    return folder, main


def try_one(k, run, mutation):
    """What to print, and True if the case named for it caught it"""
    what, name, old, new, case = mutation
    top = os.path.join(run, "m%02d" % k)
    try:
        folder, main = copy(top)
        path = os.path.join(main, name)
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if text.count(old) != 1:
            return "SKIPPED   %s: its text is there %d times" % (what, text.count(old)), False
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text.replace(old, new))
        rc, out = build_and_run(folder)
        if rc is None:
            return "NOT BUILT %s\n%s" % (what, out), False
        if rc == 0:
            return "SURVIVED  %s" % what, False
        if "FAIL %s\n" % case not in out:
            return "CAUGHT, but not by %s: %s" % (case, what), False
        return "caught    %s" % what, True
    except subprocess.TimeoutExpired:
        return "TIMED OUT %s" % what, False
    finally:
        gi_paths.remove_tree(top)


def main():
    todo = [m for m in MUTATIONS if len(sys.argv) < 2 or sys.argv[1] in m[0]]
    run = gi_paths.scratch("engine-monitor-mutants")
    folder, _main = copy(os.path.join(run, "base"))
    rc, out = build_and_run(folder)
    if rc != 0:
        print("the unchanged code does not pass:\n%s" % out)
        return 2
    bad = 0
    with ThreadPoolExecutor(JOBS) as pool:
        for text, ok in pool.map(lambda km: try_one(km[0], run, km[1]), enumerate(todo)):
            print(text, flush=True)
            bad += not ok
    print("%d of %d caught" % (len(todo) - bad, len(todo)))
    return 1 if bad or not todo else 0


if __name__ == "__main__":
    sys.exit(main())
