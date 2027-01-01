#!/usr/bin/env python3
"""Test that the arms scripts exit non-zero when an arm does (reviewer, 2026-10-25).

The suite's arms cases (B2app, B2held, B3arms, B11arms, B11rawarms, B13arms) have no
judge: the runner rates them on the script's exit code alone, and the scripts exited 0
whatever their arms did. In the 6926fb0 bench run's re-run 2 every B3 respond and passive
arm and every B11raw arm exited 2 (a Wi-Fi outage) and both cases read PASS; only the desk
reads after them caught it. Now an arm that exits non-zero, or a B11raw capture, makes
the script exit 1 once the rest have run, and every arm still runs.

  baseline_b3_golive.sh off   5 arms: all 0 -> exit 0; arm 3 fails -> exit 1, 5 arms run
  baseline_b_noX2.sh B11      6 arms: the same, arm 6 failing (the last counts)
  baseline_b_noX2.sh B13      8 arms: arm 1 failing (the first counts)
  baseline_b_noX2.sh B11raw   6 arms: an arm failing -> exit 1 (its capture, and a capture's
                              failure, gone since topic (E), 2026-11-19)
  baseline_b_noX2.sh B11rawquiet  6 quiet arms (topic (E)): arm 2 failing -> exit 1
  baseline_b_noX2.sh B4       not an arm: B4's own exit is judged from its output, not counted
  baseline_b_hand.sh B2app    3 arms: all 0 -> exit 0; arm 2 fails -> exit 1
  baseline_b_hand.sh F4       9 arms (2026-11-27): all 0 -> exit 0; arm 5 fails -> exit 1
  baseline_b_hand.sh F5       no judge (2026-11-27): unacked_bench.py's exit 0, 1 or 2 is the
                              script's; GI_F5_PLAN passes --plan; with B2app, a failed arm still 1
  baseline_b_hand.sh C1r, C1  upload_cut_probe.py (2026-11-30), two runs each: C1r --kind kill at
                              0.5 twice, C1 --kind powercut at 0.25 and 0.75; _man running, _rt
                              (build/rt) uploaded, never GI_PROD_DIR's image (ruling (a),
                              2026-12-01); a run exiting 1 -> exit 1 after the other
                              runs; a refused run (2) -> exit 1 and no further run
  baseline_b_hand.sh A1-A3, B autoarm_supply_cases.py (2026-11-30; A1r 2026-12-01): no judge, so its exit 0, 1
                              or 3 is the script's, with --case, the power line and the folder;
                              with B2app, a failed arm still 1

The fakes are test_baseline_capture_stop.py's (a fake `py` first on PATH, a fake dumpcap
through GI_DUMPCAP_PRE), with the e4 fake failing on the call FAKE_E4_FAIL_AT names and
the dumpcap fake exiting FAKE_DUMPCAP_RC when stopped.

    py -3.14 -B gen-inhibit/tools/bench/test_arms_exit.py
Mutants: test_arms_exit_mutants.py (BATCH_DIR names another copy of the scripts).
About a minute. Gen-inhibit tester, 2026-10-25.
"""
import glob
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths                              # noqa: E402
import test_baseline_capture_stop as T       # noqa: E402  its fakes, env and bash runner

E4_OLD = """  e4_device_calibration.py) sleep 1; echo '{}' > "$(arg --out "$@")"
    [ -z "${FAKE_E4_ECHO:-}" ] || echo "joined $GI_WICAN_SSID"
    exit "${FAKE_E4_RC:-0}" ;;"""
E4_NEW = """  e4_device_calibration.py) n=$(( $(cat "$FAKE_E4_COUNT" 2>/dev/null || echo 0) + 1 )); echo $n > "$FAKE_E4_COUNT"
    [ -z "${FAKE_E4_ARGS:-}" ] || echo "$*" >> "$FAKE_E4_ARGS"
    echo '{}' > "$(arg --out "$@")"; [ "$n" = "${FAKE_E4_FAIL_AT:-0}" ] && exit 2; exit 0 ;;
  skip_method_bench.py) exit "${FAKE_B4_RC:-0}" ;;
  unacked_bench.py) [ -z "${FAKE_F5_ARGS:-}" ] || echo "$*" > "$FAKE_F5_ARGS"; exit "${FAKE_F5_RC:-0}" ;;
  upload_cut_probe.py) n=$(( $(cat "$FAKE_UC_COUNT" 2>/dev/null || echo 0) + 1 )); echo $n > "$FAKE_UC_COUNT"
    echo "$*" >> "$FAKE_UC_ARGS"; echo '{}' > "$(arg --out "$@")"
    [ "$n" = "${FAKE_UC_FAIL_AT:-0}" ] && exit "${FAKE_UC_RC:-1}"; exit 0 ;;
  autoarm_supply_cases.py) echo "$*" >> "$FAKE_AS_ARGS"; exit "${FAKE_AS_RC:-0}" ;;
  decide_ceiling.py) [ -z "${FAKE_DC_ARGS:-}" ] || echo "$*" > "$FAKE_DC_ARGS"; exit "${FAKE_DC_RC:-0}" ;;"""
assert T.FAKE_PY.count(E4_OLD) == 1
FAKE_PY = T.FAKE_PY.replace(E4_OLD, E4_NEW)
DC_OLD = "    sys.exit(0)\n"
assert T.FAKE_DUMPCAP.count(DC_OLD) == 1
FAKE_DUMPCAP = T.FAKE_DUMPCAP.replace(DC_OLD, '    sys.exit(int(os.environ.get("FAKE_DUMPCAP_RC", "0")))\n')

fails = []
oks = 0


def check(name, cond, detail=""):
    global oks
    if cond:
        oks += 1
        print("ok   %s" % name)
    else:
        fails.append(name)
        print("FAIL %s  -- %s" % (name, str(detail)[-300:]))
    sys.stdout.flush()


def case(tmp, label, script, args, arms, fail_at=0, **extra):
    """Runs the script under the fakes; returns (rc, e4 calls, output)."""
    k = len(glob.glob(os.path.join(tmp, "run*")))
    runs, out = os.path.join(tmp, "run%d" % k, "runs"), os.path.join(tmp, "run%d" % k, "out")
    os.makedirs(runs)
    count = os.path.join(tmp, "run%d" % k, "e4_count")
    env = T.env_for(tmp, runs, out, FAKE_E4_COUNT=T.fw(count), FAKE_E4_FAIL_AT=str(fail_at),
                    GI_PW_IMAGE="image test", **extra)
    rc, text = T.bash(script, args, env)
    n = int(open(count).read()) if os.path.exists(count) else 0
    return rc, n, text


def main():
    tmp = gi_paths.scratch("arms-exit-test")
    gi_paths.remove_tree(tmp)
    os.makedirs(os.path.join(tmp, "bin"))
    T.put_fake_py(os.path.join(tmp, "bin"), FAKE_PY)   # the host's Python name (bench_host.sh)
    open(os.path.join(tmp, "fake_dumpcap.py"), "w").write(FAKE_DUMPCAP)
    try:
        for label, script, args, arms, bad in [
                ("B3 off", "baseline_b3_golive.sh", ["off"], 5, 3),
                ("B11", "baseline_b_noX2.sh", ["B11"], 6, 6),
                ("B13", "baseline_b_noX2.sh", ["B13"], 8, 1),
                ("B11raw", "baseline_b_noX2.sh", ["B11raw"], 6, 4),
                ("B11rawquiet", "baseline_b_noX2.sh", ["B11rawquiet"], 6, 2),
                ("B2app", "baseline_b_hand.sh", ["B2app"], 3, 2),
                ("F4", "baseline_b_hand.sh", ["F4"], 9, 5)]:
            rc, n, text = case(tmp, label, script, args, arms)
            check("%s: every arm exits 0 -> exit 0 (%d arms)" % (label, n), rc == 0 and n == arms, (rc, n, text))
            rc, n, text = case(tmp, label, script, args, arms, fail_at=bad)
            check("%s: arm %d exits 2 -> exit 1" % (label, bad), rc == 1, (rc, text))
            check("%s: every arm still runs after the failing one" % label, n == arms, (n, text))
            check("%s: the failure is said" % label, "exited non-zero" in text, text)
        # F4's arms as specified for the measurement (2026-11-27): RESPOND POSTed 5 s into the replay,
        # scottsvalley_armable_300s.log from 20 s for 65 s; arms 1, 2, 4, 5, 7 and 8 polled at 2 Hz, 3, 6
        # and 9 unpolled; each its own record
        argf = os.path.join(tmp, "f4_args")
        rc, n, text = case(tmp, "F4 args", "baseline_b_hand.sh", ["F4"], 9, FAKE_E4_ARGS=T.fw(argf))
        lines = open(argf).read().splitlines() if os.path.exists(argf) else []
        polled = [("--poll-hz 2" in l) for l in lines]
        common = all("--mode respond --arm-after 5" in l and "--window-start 20 --seconds 65" in l
                     and "/runs/scottsvalley_armable_300s.log" in l and "--offset-us 500" in l for l in lines)
        outs = [l.split("--out ")[-1].split()[0].rsplit("/", 1)[-1] for l in lines]
        want = ["F4_e4_respond_entry_e3d9437_%s_arm%d.json" % (v, k) for k in (1, 2, 3)
                for v in ("p2hz_a", "p2hz_b", "unpolled")]
        check("F4: nine RESPOND arms POSTed 5 s into scottsvalley 20-85 s, offset 500",
              rc == 0 and len(lines) == 9 and common, (rc, lines[:2]))
        check("F4: arms 1, 2, 4, 5, 7, 8 polled at 2 Hz; 3, 6, 9 unpolled",
              polled == [True, True, False] * 3, polled)
        check("F4: each arm its own record, named by variant and round", outs == want, outs)
        rc, n, text = case(tmp, "B4", "baseline_b_noX2.sh", ["B4"], 0, FAKE_B4_RC="1")
        check("B4: its own exit 1 is not an arm's -> exit 0", rc == 0 and "B4 exit 1" in text, (rc, text))
        # F5 (2026-11-27): unacked_bench.py has no judge, so its exit is the script's
        for f5rc in (0, 1, 2):
            rc, n, text = case(tmp, "F5", "baseline_b_hand.sh", ["F5"], 0, FAKE_F5_RC=str(f5rc))
            check("F5: unacked_bench exits %d -> the script exits %d" % (f5rc, f5rc), rc == f5rc
                  and "F5 exit %d" % f5rc in text, (rc, text))
        argf = os.path.join(tmp, "f5_args")
        rc, n, text = case(tmp, "F5 plan", "baseline_b_hand.sh", ["F5"], 0, FAKE_F5_ARGS=T.fw(argf), GI_F5_PLAN="smoke")
        args = open(argf).read() if os.path.exists(argf) else ""
        check("F5: GI_F5_PLAN=smoke passes --plan smoke", "--plan smoke" in args, args)
        if os.path.exists(argf):
            os.remove(argf)
        rc, n, text = case(tmp, "F5 default", "baseline_b_hand.sh", ["F5"], 0, FAKE_F5_ARGS=T.fw(argf))
        args = open(argf).read() if os.path.exists(argf) else "(not run)"
        check("F5: no GI_F5_PLAN, no --plan (the full plan)", args != "(not run)" and "--plan" not in args, args)
        rc, n, text = case(tmp, "B2app F5", "baseline_b_hand.sh", ["B2app", "F5"], 3, fail_at=2)
        check("B2app then F5 passing: a failed B2 arm still exits 1", rc == 1, (rc, text))
        # C1r and C1 (2026-11-30): upload_cut_probe.py, _man running, _rt uploaded (ruling (a), 2026-12-01;
        # the prod stand-in before, which was _man's ELF). GI_PROD_DIR is still set here, to show it is not read.
        man = os.path.join(tmp, "imgs", "build", "man")
        rt = os.path.join(tmp, "imgs", "build", "rt")
        prod = os.path.join(tmp, "prod")
        for d, name in ((man, "wican-fw_obd_man.bin"), (rt, "wican-fw_obd_man_rt.bin"), (prod, "wican-fw_obd_man.bin")):
            os.makedirs(d)
            open(os.path.join(d, name), "wb").write(b"\xe9")

        def uc(step, fail_at=0, uc_rc=1, **extra):
            k = len(glob.glob(os.path.join(tmp, "uc*")))
            cnt, argf = os.path.join(tmp, "uc%d_count" % k), os.path.join(tmp, "uc%d_args" % k)
            rc, n, text = case(tmp, step, "baseline_b_hand.sh", [step], 0, GI_IMAGES=T.fw(os.path.join(tmp, "imgs")),
                               GI_PROD_DIR=T.fw(prod), FAKE_UC_COUNT=T.fw(cnt), FAKE_UC_ARGS=T.fw(argf),
                               FAKE_UC_FAIL_AT=str(fail_at), FAKE_UC_RC=str(uc_rc), **extra)
            lines = open(argf).read().splitlines() if os.path.exists(argf) else []
            return rc, lines, text
        for step, kind, ats in (("C1r", "kill", ("0.5", "0.5")), ("C1", "powercut", ("0.25", "0.75"))):
            rc, lines, text = uc(step)
            want = all("--image %s" % T.fw(os.path.join(man, "wican-fw_obd_man.bin")) in l and
                       "--other %s" % T.fw(os.path.join(rt, "wican-fw_obd_man_rt.bin")) in l for l in lines)
            check("%s: two runs, every one exit 0 -> exit 0" % step, rc == 0 and len(lines) == 2, (rc, lines, text))
            check("%s: --kind %s at %s, _man running, _rt from build/rt uploaded (not GI_PROD_DIR's)"
                  % (step, kind, " and ".join(ats)),
                  want and [l.split("--kind ")[1].split()[0] for l in lines] == [kind, kind]
                  and tuple(l.split("--at ")[1].split()[0] for l in lines) == ats, lines)
            check("%s: each run its own record" % step, len(set(l.split("--out ")[1].split()[0] for l in lines)) == 2,
                  lines)
            rc, lines, text = uc(step, fail_at=1)
            check("%s: run 1 exits 1 -> exit 1, run 2 still runs" % step, rc == 1 and len(lines) == 2
                  and "exited non-zero" in text, (rc, lines, text))
            rc, lines, text = uc(step, fail_at=1, uc_rc=2)
            check("%s: run 1 refused (2) -> exit 1, no run 2" % step, rc == 1 and len(lines) == 1, (rc, lines, text))
        # the images by the board (GI_WICAN_BOARD, 2026-12-29), both boards' builds in one tree: C1r's two and
        # A4's auto-arm image, which has _auto in its name for _man
        imgs = os.path.join(tmp, "imgs", "build")
        for d, name in (("pro_engmon", "wican-fw_pro_man_em.bin"), ("pro_engmon_rt", "wican-fw_pro_man_em_rt.bin"),
                        ("pro_engmon_autoarm", "wican-fw_pro_auto_em.bin"), ("autoarm", "wican-fw_obd_auto.bin")):
            os.makedirs(os.path.join(imgs, d))
            open(os.path.join(imgs, d, name), "wb").write(b"\xe9")
        rc, lines, text = uc("C1r", GI_WICAN_BOARD="wican_pro")
        check("C1r on the Pro: pro_engmon running, pro_engmon_rt uploaded", rc == 0 and len(lines) == 2 and all(
              "--image %s " % T.fw(os.path.join(imgs, "pro_engmon", "wican-fw_pro_man_em.bin")) in l and
              "--other %s " % T.fw(os.path.join(imgs, "pro_engmon_rt", "wican-fw_pro_man_em_rt.bin")) in l for l in lines),
              (rc, lines, text))
        rc, lines, text = uc("C1r", GI_WICAN_BOARD=None)
        check("C1r with no board: exit 2, nothing uploaded, the variable named", rc == 2 and lines == []
              and "GI_WICAN_BOARD" in text, (rc, lines, text))

        def a4(board):
            argf = os.path.join(tmp, "a4_%s" % board)
            rc, n, text = case(tmp, "A4", "baseline_b_hand.sh", ["A4"], 0, GI_IMAGES=T.fw(os.path.join(tmp, "imgs")),
                               FAKE_AS_ARGS=T.fw(argf), GI_WICAN_BOARD=board)
            return rc, open(argf).read() if os.path.exists(argf) else "", text
        for board, d, name in (("wican_v3", "autoarm", "wican-fw_obd_auto.bin"),
                               ("wican_pro", "pro_engmon_autoarm", "wican-fw_pro_auto_em.bin")):
            rc, args, text = a4(board)
            check("A4 on %s: that board's auto-arm image" % board, rc == 0 and "--case A4 --bin %s " % T.fw(
                  os.path.join(imgs, d, name)) in args, (rc, args, text))
        open(os.path.join(imgs, "pro_engmon_autoarm", "wican-fw_pro_e3d9437_auto.bin"), "wb").write(b"\xe9")
        for label, board in (("two auto-arm images", "wican_pro"), ("no board", None)):
            rc, args, text = a4(board)
            check("A4 with %s: exit 2, nothing run" % label, rc == 2 and args.count("--case") == (1 if board else 0),
                  (rc, args, text))
        # A1, A2, A3 and B (2026-11-30): autoarm_supply_cases.py has no judge, so its exit is the script's;
        # A1r (2026-12-01, gen-inhibit reviewer) the same
        for step in ("A1", "A1r", "A2", "A3", "B"):
            for as_rc in (0, 1, 3):
                argf = os.path.join(tmp, "as_%s_%d" % (step, as_rc))
                rc, n, text = case(tmp, step, "baseline_b_hand.sh", [step], 0, FAKE_AS_ARGS=T.fw(argf),
                                   FAKE_AS_RC=str(as_rc))
                args = open(argf).read() if os.path.exists(argf) else ""
                check("%s: autoarm_supply_cases exits %d -> the script exits %d" % (step, as_rc, as_rc),
                      rc == as_rc and "%s exit %d" % (step, as_rc) in text, (rc, text[-200:]))
                if as_rc == 0:
                    check("%s: --case %s, the power line and the check's folder" % (step, step),
                          ("--case %s --power " % step) in args and "test-port" in args and "--out-dir " in args, args)
        argf = os.path.join(tmp, "as_two")
        rc, n, text = case(tmp, "A1 B2app", "baseline_b_hand.sh", ["B2app", "A1"], 3, fail_at=2,
                           FAKE_AS_ARGS=T.fw(argf))
        check("B2app then A1 passing: a failed B2 arm still exits 1", rc == 1, (rc, text[-200:]))
        # DECIDE (2026-12-12, spec 12.4 "The decide histogram", bench half): decide_ceiling.py measure is judged
        # on its exit, so its exit is the script's
        for dc_rc in (0, 1, 2):
            argf = os.path.join(tmp, "dc_%d" % dc_rc)
            rc, n, text = case(tmp, "DECIDE", "baseline_b_hand.sh", ["DECIDE"], 0, FAKE_DC_ARGS=T.fw(argf),
                               FAKE_DC_RC=str(dc_rc))
            args = open(argf).read() if os.path.exists(argf) else ""
            check("DECIDE: decide_ceiling exits %d -> the script exits %d" % (dc_rc, dc_rc),
                  rc == dc_rc and "DECIDE exit %d" % dc_rc in text, (rc, text[-200:]))
            if dc_rc == 0:
                check("DECIDE: measure, the check's folder, 600 s per mode",
                      args.startswith("measure --out ") and "--seconds 600" in args, args)
        rc, n, text = case(tmp, "B2app DECIDE", "baseline_b_hand.sh", ["B2app", "DECIDE"], 3, fail_at=2)
        check("B2app then DECIDE passing: a failed B2 arm still exits 1", rc == 1, (rc, text[-200:]))
    finally:
        gi_paths.remove_tree(tmp)
    print("\n%d ok, %d FAIL" % (oks, len(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
