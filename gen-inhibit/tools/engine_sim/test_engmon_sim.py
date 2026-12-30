#!/usr/bin/env python3
"""The can-fail of engmon_check.py: does it notice a fault of the engine monitor module?

    python3.13 -B gen-inhibit/tools/engine_sim/test_engmon_sim.py [--only NAME,...] [--jobs 6]

Gen-inhibit tester, 2026-12-29. Run it in build.slice.

First the module as it is, with the same parts: they must pass (the control). Then one fault at
a time in a copy of gi_engmon.c or gi_engmon.h under scratch/. engmon_check.py must then give a
NOT-AS-SPECIFIED line that has the text named beside the fault, so a fault is caught by the case
that is there for it. A copy that does not compile is an error, not a catch.

Last, the judge of an answer (Watch) on answers made by hand: one good one, and one for each rule.
"""
import argparse
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import engmon_sim as S                                      # noqa: E402
import gi_paths                                             # noqa: E402

C, H = "gi_engmon.c", "gi_engmon.h"
HOLD = ["--part", "hold", "--minutes", "1", "--seeds", "2"]
CAP = ["--part", "cap", "--seeds", "1"]
NOCAP = ["--part", "nocap", "--seeds", "1"]


def cases(names):
    return ["--part", "cases", "--cases", names]


def figure(name, was, new):
    """A #define of the header: its value is followed by a space or the line's end"""
    return H, name, was, new


NO_OVERSPEED = (C, "return m->over_n >= EM_OVERSPEED_FRAMES;", "return false;")
NO_BAND = (C, "        if (out_of_band(m, now))", "        if (out_of_band(m, now) && false)")

# (name, (file, old, new) or figure() or a list of them, what to run, a text of the line that must fail)
FAULTS = [
    # M3.7, M4: a start
    ("a run after 0.9 s", figure("EM_START_HOLD_US", "1000000", "900000"), cases("starts"), "a run 1 s later"),
    ("a run after 1.1 s", figure("EM_START_HOLD_US", "1000000", "1100000"), cases("starts"), "a run 1 s later"),
    ("the 1 s goes on after a break", (C, "        run->holding = false;\n        return false;", "        return false;"), cases("starts"), "the 1 s starts again"),
    ("a signal is fresh for 0.6 s", figure("EM_FRESH_US", "500000", "600000"), cases("starts"), "0x471 each 0.5 s"),
    ("a signal is fresh for 0.4 s", figure("EM_FRESH_US", "500000", "400000"), cases("trips"), "0x5A2 each 0.5 s"),
    ("0x617 is fresh for 1.2 s", figure("EM_FRESH_FAULT_US", "1000000", "1200000"), cases("starts"), "0x617 each 1.0 s"),
    ("0x617 is fresh for 0.5 s", figure("EM_FRESH_FAULT_US", "1000000", "500000"), cases("trips"), "0x617 each 1.0 s"),
    ("a speed of 0.12 s starts a run", figure("EM_SPEED_FRESH_US", "100000", "120000"), cases("starts"), "0x054 each 0.1 s"),
    ("10.5 Nm from the idle line", figure("EM_IDLE_TOL_MNM", "10000", "10500"), cases("starts"), "the idle line"),
    ("a flat idle line", figure("EM_IDLE_MNM_PER_KRPM", "(-5240)", "0"), cases("starts"), "the idle line"),
    ("any reference is idle", (C, " && cmd->ref_rpm == EM_IDLE_REF_RPM", ""), cases("starts"), "reference 1001 rpm"),
    ("any B0 is idle", (C, "cmd->b0 == EM_IDLE_B0 && ", ""), cases("starts"), "B0 0x08"),
    ("a run at 599 rpm", figure("EM_START_RPM_MIN", "600", "599"), cases("starts"), "engine 599 rpm"),
    ("a run at 2301 rpm", figure("EM_START_RPM_MAX", "2300", "2301"), cases("starts"), "engine 2301 rpm"),
    ("a run at 4139 rpm of the truck", figure("EM_START_ROAD_RPM", "4140", "4139"), cases("starts"), "truck 4139 rpm"),
    ("0x5A2's zero at 32768", (C, "le16(&data[2]) - ZERO_7FFF", "le16(&data[2]) - ZERO_8000"), cases("starts"), "truck 4139 rpm"),
    ("a run needs the monitors' frames", (C, ".signals_ok = gone == EM_TRIP_NONE && !fault,", ".signals_ok = gone == EM_TRIP_NONE && !fault && s->monitors_seen.have,"),
     cases("starts"), "without the monitors"),
    # M4.2: an end
    ("a run goes on at 3829 rpm", figure("EM_END_ROAD_RPM", "3830", "3829"), cases("ends"), "3829 rpm"),
    ("a run ends at 3830 rpm", figure("EM_END_ROAD_RPM", "3830", "3831"), cases("ends"), "3830 rpm holds"),
    ("an old speed does not end a run", (C, "    if (v->speed_old)\n    {\n        return EM_END_SPEED_OLD;\n    }\n", ""), cases("ends"), "0x054 over 0.1 s old"),
    ("the VCM's command does not end a run", (C, "    if (!em_vcm_idles(&v->cmd, v->engine_rpm))\n    {\n        return EM_END_VCM;\n    }\n", ""), cases("ends"), "B0 0x08 ends the run"),
    # M2, M3.6: to Off
    ("one bit ends it", (C, "return sig->bit_b5 && sig->bit_b7;", "return sig->bit_b5 || sig->bit_b7;"), cases("off"), "one monitor bit alone"),
    ("the bits do not end it", (C, "if (sends && got == GOT_MONITORS", "if (false && got == GOT_MONITORS"), cases("off"), "both monitor bits end it"),
    ("the bits do not refuse an arm", (C, "return EM_REFUSED_PASSED;", "return EM_ARMED;"), cases("off"), "the request is refused"),
    ("a key-off is not seen", (C, "(data[0] & 0x10) == 0", "false"), cases("off"), "a received key-off"),
    ("a key-off leaves a dry run on", (C, "    if (got == GOT_KEY_OFF)\n", "    if (sends && got == GOT_KEY_OFF)\n"), cases("off"), "M3.6 dry run"),
    ("a scan tool is not seen", (C, "(data[6] & 0x20) != 0", "false"), cases("off"), "M2.4"),
    ("a disarm does nothing", (C, "        go_off(m, EM_OFF_REQUEST);\n", ""), cases("off"), "a disarm"),
    ("2 h and 10 s", figure("EM_RUNNING_MAX_US", "(2LL * 3600 * 1000000)", "(7210LL * 1000000)"), cases("two_hours"), "ends after 2 h"),
    ("the 2 h start new with each run", (C, "    m->run_since = now;\n", "    m->run_since = now;\n    m->running_us = 0;\n"), cases("two_hours"), "ends after 2 h"),
    # M3.2, M5, M6: the answer
    ("the counter two up", (C, "((rx[5] & 0x0F) + 1)", "((rx[5] & 0x0F) + 2)"), cases("limits"), "M3.2: the answer"),
    ("its own reference", (C, "    out[3] = rx[3];\n", "    out[3] = 0;\n"), cases("limits"), "every answer of a run"),
    ("6 Nm a frame towards driving", figure("EM_STEP_DRIVE_MNM", "5000", "6000"), cases("limits"), "every answer of a run"),
    ("12 Nm a frame towards braking", figure("EM_STEP_BRAKE_MNM", "10000", "12000"), cases("limits"), "a speed that jumps"),
    ("a run starts from no torque", (C, "em_ctl_start(&m->ctl, m->sig.cmd.torque_mnm);", "em_ctl_start(&m->ctl, 0);"), cases("limits"), "every answer of a run"),
    ("the step wins over the limits", (C, "    m->torque_mnm = em_limit_mnm(em_ctl_want(&m->ctl, m->sig.engine_rpm),\n                                 m->sig.engine_rpm);\n",
                                       "    m->torque_mnm = clamp(em_limit_mnm(em_ctl_want(&m->ctl, m->sig.engine_rpm), m->sig.engine_rpm),\n"
                                       "                          m->ctl.last_mnm - EM_STEP_BRAKE_MNM, m->ctl.last_mnm + EM_STEP_DRIVE_MNM);\n"), cases("limits"), "M5.6"),
    ("a flatter cap", figure("EM_CAP_RPM_PER_NM", "6", "7"), cases("limits"), "within the cap"),
    ("a cap that stops at -10 Nm", figure("EM_CAP_MIN_MNM", "(-20000)", "(-10000)"), cases("limits"), "within the cap"),
    ("45 Nm of braking", figure("EM_BRAKE_MAX_MNM", "40000", "45000"), cases("limits"), "the first answer is -40"),
    # M7: the trips
    ("overspeed at 3001 rpm", figure("EM_OVERSPEED_RPM", "3000", "3001"), cases("trips"), "2 frames in a row"),
    ("overspeed at 2999 rpm", figure("EM_OVERSPEED_RPM", "3000", "2999"), cases("trips"), "2999 rpm on 3"),
    ("overspeed on 1 frame", figure("EM_OVERSPEED_FRAMES", "2", "1"), cases("trips"), "3000 rpm on 1 frame"),
    ("overspeed on 3 frames", figure("EM_OVERSPEED_FRAMES", "2", "3"), cases("trips"), "2 frames in a row"),
    ("the band judged from 4 s on", figure("EM_BAND_GRACE_US", "5000000", "4000000"), cases("trips"), "from a run's start"),
    ("3.2 s out of the band", figure("EM_BAND_OUT_US", "3000000", "3200000"), cases("trips"), "out of the band after 3 s"),
    ("a window of 25 s", figure("EM_BAND_WINDOW_US", "20000000", "25000000"), cases("trips"), "never 3 s within any 20 s"),
    ("a window of 5 s", figure("EM_BAND_WINDOW_US", "20000000", "5000000"), cases("trips"), "at 3 s in total"),
    ("a band of 305 rpm", figure("EM_BAND_RPM", "300", "305"), cases("trips"), "2101 rpm"),
    ("the 5 s only at the first run", (C, "    m->run_since = now;\n", "    if (m->run_since == 0) m->run_since = now;\n"), cases("trips"), "start new with each run"),
    ("does not follow at 16 Nm", figure("EM_FOLLOW_TOL_MNM", "15000", "16000"), cases("trips"), "+15.5 Nm"),
    ("does not follow at 14 Nm", figure("EM_FOLLOW_TOL_MNM", "15000", "14000"), cases("trips"), "+14.5 Nm"),
    ("does not follow after 0.25 s", figure("EM_FOLLOW_US", "300000", "250000"), cases("trips"), "five times"),
    ("a VCM fault at 0xC9", figure("EM_FAULT_ACTIVE", "0xCA", "0xC9"), cases("trips"), "0xC9: no trip"),
    ("a lost signal trips with no run on", (C, "    if (m->run.on && gone != EM_TRIP_NONE)", "    if (gone != EM_TRIP_NONE)"), cases("trips"), "trip lost 0x051"),  # at the arm, so no case finds a run
    ("a lost speed never trips", (C, "m->speed_lost = m->run.last_end == EM_END_SPEED_OLD;", "m->speed_lost = false;"), cases("trips"), "0x054 lost"),
    ("a trip does not stay", (C, "    if (m->trip != EM_TRIP_NONE)\n    {\n        return false;\n    }\n", ""), cases("trips"), "overspeed"),
    ("the intercept trips with no run on", (C, "    if (m->run.on)\n    {\n        trip(m, EM_TRIP_INTERCEPT);", "    if (true)\n    {\n        trip(m, EM_TRIP_INTERCEPT);"), cases("trips"), "with no run on, the intercept"),
    # M2.7: a dry run
    ("a dry run sends", (C, "const bool sends = m->mode == EM_UNTIL_PASSED;", "const bool sends = m->mode != EM_OFF;"), cases("dry"), "sends no 0x051"),
    ("a dry run judges the band", (C, "    if (sends)\n    {\n        if (out_of_band(m, now))", "    if (true)\n    {\n        if (out_of_band(m, now))"), cases("dry"), "out of the band"),
    ("a dry run judges the generator", (C, "if (m->run.on && sends && got == GOT_GEN", "if (m->run.on && got == GOT_GEN"), cases("dry"), "0x471 at 100 Nm"),
    # M9.1
    ("a firmware may have the switches", (H, "#if (EM_SIM_STUCK_AT_CAP || EM_SIM_NO_CAP) && defined(ESP_PLATFORM)", "#if 0"), cases("switches"), "a firmware compile with"),
    ("another target", figure("EM_TARGET_RPM", "1800", "1750"), HOLD, "the target of M5.1"),
    ("no integral", figure("EM_KI_MNM_PER_RPM_FRAME", "2", "0"), HOLD, "the target of M5.1"),
    ("a restless integral", figure("EM_KI_MNM_PER_RPM_FRAME", "2", "150"), HOLD, "no limit cycle"),
    ("a fallback cap 250 rpm too high", (C, "(EM_CAP_ZERO_RPM - rpm) * 1000", "(EM_CAP_ZERO_RPM + 250 - rpm) * 1000"), CAP, "cap2300, steady: stuck at the cap, the speed stays below"),
    ("a cap 450 rpm too high", (C, "(EM_CAP_ZERO_RPM - rpm) * 1000", "(EM_CAP_ZERO_RPM + 450 - rpm) * 1000"), CAP, "cap2100, steady: stuck at the cap, the speed stays below"),
    ("no overspeed trip and no band trip", [NO_OVERSPEED, NO_BAND], NOCAP, "nocap, steady: a trip of the module's own ends every run"),
    ("no band trip where 50 Nm does not reach 3000 rpm", NO_BAND, NOCAP, "nocap, worst: a trip of the module's own ends every run"),
]


def edited(fault, folder):
    """A copy of the module with the fault in `folder`"""
    os.makedirs(folder)
    for n in (C, H):
        shutil.copy(os.path.join(S.MAIN, n), folder)
    for f in fault if isinstance(fault, list) else [fault]:
        edit(f, folder)


def edit(fault, folder):
    if len(fault) == 4:
        name, figure_, was, new = fault
        lines = open(os.path.join(folder, name), encoding="utf-8").read().split("\n")
        at = [i for i, x in enumerate(lines) if x.split()[:2] == ["#define", figure_] and x.split(None, 2)[2].startswith(was) and x.split(None, 2)[2][len(was):len(was) + 1] in ("", " ")]
        if len(at) != 1:
            raise S.SimError("%s %s is in %s %d times" % (figure_, was, name, len(at)))
        lines[at[0]] = "#define %s %s" % (figure_, new)
        text = "\n".join(lines)
    else:
        name, was, new = fault
        text = open(os.path.join(folder, name), encoding="utf-8").read()
        if text.count(was) != 1:
            raise S.SimError("the text to change is in %s %d times" % (name, text.count(was)))
        text = text.replace(was, new)
    with open(os.path.join(folder, name), "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def check(args, main=S.MAIN):
    """-> (exit, the lines that failed, the output)"""
    r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "engmon_check.py"), "--no-measured", "--jobs", "3", "--main", main] + args,
                       capture_output=True, text=True, timeout=1800)
    bad = [x for x in r.stdout.split("\n") if x.startswith("RESULT NOT-AS-SPECIFIED")]
    return r.returncode, bad, r.stdout + r.stderr


def one(job):
    base, i, (name, fault, args, want) = job
    folder = os.path.join(base, "%02d" % i)
    try:
        edited(fault, folder)
        rc, bad, out = check(args, folder)
    except (S.SimError, subprocess.TimeoutExpired) as e:
        return "ERROR", name, str(e)
    # a case that finds no run to start from (SimError) has failed; one that breaks otherwise has not judged
    if rc == 2 or "Traceback" in out or any(" ran to its end" in x and "SimError" not in x for x in bad):
        return "ERROR", name, out[-300:]
    hit = [x for x in bad if want in x]
    if hit:
        return "CAUGHT", name, hit[0][24:200]
    return "SURVIVED", name, "; ".join(x[24:120] for x in bad[:2]) or "every line passes"


def watch_cases():
    """The judge of an answer, on answers made by hand -> [(name, ok)]"""
    rx = S.cmd_frame(0x0B, 1000, -39.5, 7)

    def said(nm, rpm=1800, tx=None, before=None, allowed=True, **kw):
        w = S.Watch(**kw)
        if before is not None:
            w.last = before
        w.answer(1.0, rx, tx or S.cmd_frame(0x0B, 1000, nm, 8), rpm, allowed)
        return [b[1].split(":")[0] for b in w.bad]
    return [
        ("a good answer", said(-34.5) == []),
        ("a good answer at the cap", said(50.0, before=46.0) == []),
        ("an answer with no run", said(-34.5, allowed=False) == ["M2, M7"]),
        ("another B0", said(0, tx=S.cmd_frame(0x08, 1000, -34.5, 8)) == ["M3.2"]),
        ("another reference", said(0, tx=S.cmd_frame(0x0B, 1001, -34.5, 8)) == ["M3.2"]),
        ("the VCM's own counter", said(0, tx=S.cmd_frame(0x0B, 1000, -34.5, 7)) == ["M3.2"]),
        ("over the cap", said(25.25, rpm=1950, before=24.0) == ["M6.1"]),
        ("over the cap, where it brakes", said(-19.0, rpm=2300, before=-18.0) == ["M6.1"]),
        ("41 Nm of braking", said(-41.0) == ["M6.2"]),
        ("6 Nm up", said(16.0, before=10.0) == ["M5.3"]),
        ("11 Nm down", said(-1.0, before=10.0) == ["M5.3"]),
        ("down to the cap at once", said(-20.0, rpm=2300, before=40.0) == []),
        ("lower than the cap asks for", said(-30.0, rpm=2300, before=40.0) == ["M5.3"]),
        ("a first answer not from the VCM's torque", said(0.0) == ["M5.3"]),
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="names, with a comma between")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    failed = 0
    for name, ok in watch_cases():
        print("  %-4s the judge of an answer: %s" % ("ok" if ok else "FAIL", name))
        failed += not ok
    todo = [f for f in FAULTS if not a.only or f[0] in a.only.split(",")]
    base = gi_paths.scratch("test_engmon_sim")
    caught = 0
    try:
        wants = []
        for _n, _f, args, _w in todo:
            if args not in wants:
                wants.append(args)
        with ThreadPoolExecutor(a.jobs) as pool:
            for args, (rc, bad, out) in zip(wants, pool.map(check, wants)):
                # the measured drive is left out here, so the long parts exit 1 for its NOT-RUN line
                ok = not bad and rc in (0, 1) and "Traceback" not in out
                print("  %-4s control: %s%s" % ("ok" if ok else "FAIL", " ".join(args), "" if ok else "  -- " + ("; ".join(bad) or out)[-300:]), flush=True)
                failed += not ok
            for word, name, detail in pool.map(one, [(base, i, f) for i, f in enumerate(todo)]):
                caught += word == "CAUGHT"
                print("%-8s %s  (%s)" % (word, name, detail), flush=True)
    finally:
        gi_paths.remove_tree(base)
    print("\n%d of %d caught; %d FAIL" % (caught, len(todo), failed))
    return 0 if caught == len(todo) and not failed else 1


if __name__ == "__main__":
    sys.exit(main())
