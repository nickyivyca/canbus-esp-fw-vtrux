#!/usr/bin/env python3
"""Run the spec 12.4 shim cases as evidence: the product source they were built
from, the stimulus checked against the DBCs, the judge's own tests, then every
case, each in its own process. Since port step 0c (2026-10-25) also
build_id_test, the rows "0x7F3 carries the build id" (host half) and "the page
names the binary", into build_id.txt; its RESULT lines join the summary. Since
2026-11-23 also probe_judge_test (probe_judge_test.txt) and probe_test (probe.txt):
spec 7 trip 7, "What the device can see of lateness", and spec 11's probe on the same
path; their RESULT lines join the summary too. Since 2026-12-09 also fixbatch_test
(fixbatch.txt): the gate review fix batch's F5, F3 and F4 rows (its header), and the
same file as the auto-arm build (fixbatch_autoarm.txt, AUTOARM_ARGS): the worker state
machine row's clause changed 2026-12-08, case f3_autoarm. Since 2026-12-11 also
trip6ev_test (trip6ev.txt): spec 7 trip 6's error events, spec 11's err_n, drv.bus_error
and ctr_bad after a stale 0x051 (its header). Since 2026-12-12 also decide_test
(decide.txt), built with host_env.DECIDE_BUILD_ARGS: spec 11's decide histogram, its
spec 12.4 row's host half (its header). Since 2026-12-13 also force_test as the forceinh
build (force.txt, host_env.FORCE_BUILD_ARGS) and without the switch (force_plain.txt):
spec 6.5 force-inhibit, its spec 12.4 row's host half (its header). Since 2026-12-13
also boot_sha_test (boot_sha.txt): spec 11's boot_sha256 null rule (user, Q85; its header).
Since 2026-12-28 also gaps_sched_test (gaps_sched.txt, gi_sched.c on the implementor's
fake_buf.c, now in the identity's md5 list) and gaps_test (gaps.txt, host_env.GAPS_BUILD_ARGS):
spec 12.4's row "The shortest truck gaps" (user, Q111d, Q114 and Q123; their headers). Their
REPORT lines are recorded in those files and not judged: the row's unrealistic cases, and in
the realistic cases with the 2.39 ms preemption, whether an answer reached the wire late (Q123).
Since 2026-12-29 also page_test (page.txt, host_env.PAGE_BUILD_ARGS): spec 11 "A status reading
is one snapshot", its spec 12.4 row's host half (user, Q165; its header). And arm_test
(arm.txt, host_env.ARM_BUILD_ARGS; arm_autoarm.txt, with AUTOARM_ARGS too): spec 3, 3.2 and
8.1 rows 1, 2 and 5, who owns the bus while an arm brings it up (its header).
Since 2026-12-30 also abort_test (abort.txt): spec 5.2 items 4 and 9, the abort on each chip; and, with
--board wican_pro, engmon_test (engmon.txt, host_env.ENGMON_BUILD_ARGS): engine-monitor SPEC M8.

    python3 -B run_spec_shim.py --local --out <run folder> --dbc-dir <reverse-it>/projects/vtrux
        [--base e3d9437] [--board wican_pro]   (on madhouse-debian: the run that counts)
    py -3.14 -B run_spec_shim.py --out ... --dbc-dir ...   (from Windows, builds in WSL)

Only a run built on madhouse-debian with its gcc 14.2 counts for VERIFICATION.md;
a WSL build on NICKY-XPS is a self-check (user, 2026-10-24, through the reviewer).
Writes into --out (which must not exist): identity.json, payloads.txt,
judge_test.txt, cases.txt, build_id.txt and summary.txt. identity.json and the summary record
the host and compiler the build shell reported (host_env.py), and since port step
1b (2026-10-31) the shared checkout build.sh compiled can_port, twai_port and
twai_port's host fake from. Exit 0 only when both were recorded, main/ is the
--base commit's tree, nothing it builds is modified, the shared checkout and
every file it builds are there and the checkout is unmodified, every payload
decodes as the cases say, the judge's tests all pass and every RESULT line is
PASS. The binaries go in this run's own folder in the
worktree's scratch/. Gen-inhibit tester, 2026-10-20; host, compiler, --local and
the scratch folder 2026-10-24.
"""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import host_env  # noqa: E402
REPO = os.path.normpath(os.path.join(HERE, "..", ".."))   # the project folder, gen-inhibit/ since port step 0d
MAIN = "firmware/main"                                     # the WiCAN sources, relative to it
sys.path.insert(0, os.path.join(REPO, "test", "diag_host"))
import diag_host  # noqa: E402  the core's sources, as build.sh takes them
BUILT = [MAIN + "/" + f for f in ("gen_inhibit.c", "gi_page.c", "gi_inhibit_dev.c")] + [MAIN + "/" + f for f in diag_host.CORE_C] + [
         MAIN + "/gi_sched.c",
         MAIN + "/gi_diag_table.c", "test/diag_host/misfit_wrap.c",   # stage (b) batch 2
         "test/gen_inhibit_shim/shim_harness.c", "test/gen_inhibit_shim/fake_can.c",
         "test/gen_inhibit_shim/fake_port.c",
         "test/gen_inhibit_shim/page_copy.c",                     # the page's copy, 2026-12-29
         "test/gen_inhibit_shim/deliver_at_count.c",             # probe_test, 2026-11-23
         "test/gen_inhibit_sched/fake_buf.c"]                     # gaps_sched_test, 2026-12-28
# Since port step 1b (2026-10-31) main/can.c is gone: build.sh compiles the shared CAN
# port and twai_port's host fake from the pinned shared checkout (WICANDIR/.., found by
# the implementor's wican_ref.py), relative to its shared/ folder.
SHARED_BUILT = ["can_port/can_port.c", "can_port/can_stock.c", "twai_port/twai_port.c",
                "twai_port/test/twai_fake.c", "state_copy/state_copy.c"]
# engmon_test's (2026-12-30), in the WiCAN Pro's configuration only
ENGMON_BUILT = [MAIN + "/gi_engmon.c", MAIN + "/gi_engmon_page.c", MAIN + "/gi_engmon_web.c",
                MAIN + "/gi_engmon_module.c", MAIN + "/gi_engmon_dev.c",     # its adapter and its requests, spec 3.4
                MAIN + "/gi_engmon_diag.c", MAIN + "/gi_engmon_diag_table.c"]    # its diag frames, M8.3
# build.sh's SPEC_BOARD, and the register file it compiles for it (2026-12-29)
BOARDS = {"wican_v3": "twai_port/twai_port_ll_esp32c3.c", "wican_pro": "twai_port/twai_port_ll_esp32s3.c"}
WICAN_REF = os.path.join(REPO, "test", "gen_inhibit_shim", "wican_ref.py")


def git(*a, cwd=REPO):
    return subprocess.run(["git", "-C", cwd] + list(a), capture_output=True, text=True).stdout.strip()


def shared_identity(board):
    """The shared checkout build.sh compiles from, as build.sh finds it: WICANDIR, else
    wican_ref.py. Its folder, the tag the project pins (wican_ref.pinned_tag), its git
    HEAD and changes where it is a git checkout, and each built file's md5 (None when
    missing). A record of what was built, not a check of the pin's digest."""
    sys.path.insert(0, os.path.dirname(WICAN_REF))
    try:
        import wican_ref
    finally:
        sys.path.pop(0)
    try:
        tag = wican_ref.pinned_tag(open(wican_ref.MANIFEST, encoding="utf-8").read()) or ""
    except OSError:
        tag = ""
    w = os.environ.get("WICANDIR", "")
    if not w:
        r = subprocess.run([sys.executable, WICAN_REF], capture_output=True, text=True)
        w = r.stdout.strip() if r.returncode == 0 else ""
    shared = os.path.normpath(os.path.join(w, "..")) if w else ""
    md5 = {}
    for f in SHARED_BUILT + [BOARDS[board]]:
        p = os.path.join(shared, f)
        md5["shared/" + f] = hashlib.md5(open(p, "rb").read()).hexdigest() if shared and os.path.isfile(p) else None
    is_git = bool(shared) and bool(git("rev-parse", "--git-dir", cwd=shared))
    return {"shared_dir": shared, "shared_tag": tag,
            "shared_head": git("rev-parse", "HEAD", cwd=shared) if is_git else "",
            "shared_modified": git("status", "--porcelain", "--", ".", cwd=shared) if is_git else "",
            "shared_md5": md5}


def main_tree(rev):
    """rev's main/ tree id: gen-inhibit/firmware/main from port step 0d (2026-10-26), main at
    the root before. A pure move keeps the id, so a base from before the move still compares."""
    return git("rev-parse", "-q", "--verify", "%s:gen-inhibit/%s" % (rev, MAIN)) or git("rev-parse", "%s:main" % rev)


def payloads():
    """The interlock set as nonode_test.c declares it, read from the source so
    the check cannot drift from what the cases send."""
    src = open(os.path.join(HERE, "nonode_test.c"), encoding="utf-8").read()
    out = {}
    for name, body in re.findall(r"static const uint8_t (\w+)\[\d\]\s*=\s*\{([^}]*)\}", src):
        vals = []
        for tok in body.split(","):
            tok = tok.strip()
            if tok:
                vals.append(eval(tok, {"__builtins__": {}}) & 0xFF)   # literals and shifts only
        out[name] = vals
    return out


def check_payloads(dbc_dir, lines):
    import cantools
    pt = cantools.database.load_file(os.path.join(dbc_dir, "epri-pt-bus.dbc"), strict=False)
    ex = cantools.database.load_file(os.path.join(dbc_dir, "vtrux-powertrain-experimental.dbc"), strict=False)
    p = payloads()

    def dec(db, fid, name, scaling=True):
        m = db.get_message_by_frame_id(fid)
        data = (bytes(p[name]) + bytes(8))[:m.length]
        return db.decode_message(fid, data, decode_choices=False, scaling=scaling)
    checks = [
        ("KEY_ON: IgnitionKeyState 1", dec(pt, 0x592, "KEY_ON").get("IgnitionKeyState") == 1),
        ("KEY_OFF: IgnitionKeyState 0", dec(pt, 0x592, "KEY_OFF").get("IgnitionKeyState") == 0),
        ("CONT: bcm_mainc_stat 11 (closed)", dec(pt, 0x440, "CONT").get("bcm_mainc_stat") == 11),
        ("SOC: bms_soc_hires 50", dec(ex, 0x411, "SOC").get("bms_soc_hires") == 50.0),
        ("SHF: shift_lever_pos set", dec(ex, 0x639, "SHF").get("shift_lever_pos") not in (None, 0)),
        # spec 7 condition 6 names the raw value (user, Q129): the VCM does not ask below 0x8000
        ("VCM: gen_rpm_ref below raw 0x8000 (the VCM does not ask)",
         dec(ex, 0x051, "VCM", scaling=False).get("gen_rpm_ref", 0x8000) < 0x8000),
        ("VCM: gen_torque_cmd 0", dec(ex, 0x051, "VCM").get("gen_torque_cmd") == 0),
        ("FLT: 0x617 B7 not 0xCA (raw byte; no DBC signal)", len(p["FLT"]) == 8 and p["FLT"][7] != 0xCA),
        # Spec 6.6 (Q96, user, 2026-12-15): 0x5A0 B5 is the raw byte, no DBC entry. The other
        # bytes are the truck's own outside M, 00 00 00 03 00 <B5> 00 00 (the PT-bus witness
        # capture witness_20261215T223610.asc); B5 0 is far below the 90 that releases.
        ("FCN: 0x5A0 00 00 00 03 00 B5 00 00 with B5 0 < 90 (raw byte; no DBC entry)",
         p.get("FCN") == [0, 0, 0, 3, 0, 0, 0, 0]),
    ]
    for name, ok in checks:
        lines.append("%s %s" % ("ok  " if ok else "FAIL", name))
    return all(ok for _, ok in checks)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--dbc-dir", required=True)
    ap.add_argument("--base", default="e3d9437")
    ap.add_argument("--local", action="store_true", help="build in the local bash (a Linux host with gcc), not WSL")
    ap.add_argument("--board", choices=sorted(BOARDS), default="wican_v3",
                    help="the board's configuration that build.sh compiles (its SPEC_BOARD); a host row "
                    "passes for both boards only if it ran for each (spec 12.4 \"Per board\")")
    a = ap.parse_args()
    os.makedirs(a.out)
    fails = []

    def build(cmd):
        rc, out, err = host_env.sh("export SPEC_BOARD=%s; %s" % (a.board, cmd), a.local, timeout=1800)
        return rc, out + err

    ident = {"board": a.board, "head": git("rev-parse", "HEAD"), "main_tree": main_tree("HEAD"),
             "base": a.base, "base_main_tree": main_tree(a.base),
             "modified": git("status", "--porcelain", "--", MAIN, "test/gen_inhibit_shim",
                             "test/gen_inhibit_sched"),
             "spec_shim_modified": git("status", "--porcelain", "--", "test/gen_inhibit_spec_shim"),
             "md5": {f: hashlib.md5(open(os.path.join(REPO, f), "rb").read()).hexdigest()
                     for f in BUILT + (ENGMON_BUILT if a.board == "wican_pro" else [])},
             "started": time.strftime("%Y-%m-%dT%H:%M:%S")}
    ident.update(host_env.host_identity(a.local))
    if host_env.missing(ident):
        fails.append("not recorded: %s" % ", ".join(host_env.missing(ident)))
    ident.update(shared_identity(a.board))
    if not ident["shared_dir"] or None in ident["shared_md5"].values():
        fails.append("the shared checkout or a file it builds is missing")
    if ident["shared_modified"]:
        fails.append("the shared checkout is modified")
    ident["main_is_base"] = bool(ident["main_tree"]) and ident["main_tree"] == ident["base_main_tree"]
    if not ident["main_is_base"]:
        fails.append("main/ is not %s's tree" % a.base)
    if ident["modified"]:
        fails.append("main/ or the fakes are modified")

    lines = []
    if not check_payloads(a.dbc_dir, lines):
        fails.append("a payload does not decode as the cases say")
    open(os.path.join(a.out, "payloads.txt"), "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")

    here = host_env.build_path(HERE, a.local)
    work = host_env.scratch_dir("spec_shim_run")
    jt = host_env.build_path(os.path.join(work, "judge_test"), a.local)
    nn = host_env.build_path(os.path.join(work, "nonode_test"), a.local)
    rc, out = build('cd "%s" && gcc -std=c11 -Wall -Wextra -I. -o "%s" judge_test.c nonode_judge.c '
                    '&& "%s"; r=$?; rm -f "%s"; exit $r' % (here, jt, jt, jt))
    open(os.path.join(a.out, "judge_test.txt"), "w", encoding="utf-8", newline="\n").write(out)
    if rc != 0 or " 0 FAIL" not in out:
        fails.append("judge_test failed (rc %s)" % rc)

    rc, out = build('cd "%s" && bash build.sh "%s" 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, nn, nn, nn, nn))
    open(os.path.join(a.out, "cases.txt"), "w", encoding="utf-8", newline="\n").write(out)
    res = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not res:
        fails.append("no RESULT line: the build or the run failed")

    bid = host_env.build_path(os.path.join(work, "build_id_test"), a.local)
    rc, out = build('cd "%s" && NN_TEST=build_id_test.c bash build.sh "%s" 2>&1 | grep -ci error; '
                    'timeout 600 "%s" build_id; echo "=== rc $?"; rm -f "%s"' % (here, bid, bid, bid))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "build_id.txt"), "w", encoding="utf-8", newline="\n").write(out)
    bres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not bres:
        fails.append("no RESULT line from build_id_test: the build or the run failed")
    res += bres

    # Since 2026-11-23: spec 7 trip 7's decision with frames waiting and spec 11's probe
    # on the same path (probe_test.c), with its judge's own test first.
    work = host_env.scratch_dir("spec_shim_run")
    pjt = host_env.build_path(os.path.join(work, "probe_judge_test"), a.local)
    rc, out = build('cd "%s" && gcc -std=c11 -Wall -Wextra -I. -o "%s" probe_judge_test.c probe_judge.c '
                    '&& "%s"; r=$?; rm -f "%s"; exit $r' % (here, pjt, pjt, pjt))
    open(os.path.join(a.out, "probe_judge_test.txt"), "w", encoding="utf-8", newline="\n").write(out)
    if rc != 0 or " 0 FAIL" not in out:
        fails.append("probe_judge_test failed (rc %s)" % rc)
    pt = host_env.build_path(os.path.join(work, "probe_test"), a.local)
    rc, out = build('cd "%s" && NN_TEST=probe_test.c bash build.sh "%s" %s 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, pt, host_env.PROBE_BUILD_ARGS, pt, pt, pt))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "probe.txt"), "w", encoding="utf-8", newline="\n").write(out)
    pres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not pres:
        fails.append("no RESULT line from probe_test: the build or the run failed")
    res += pres

    # Since 2026-12-09: the gate review fix batch's F5, F3 and F4 rows (fixbatch_test.c).
    work = host_env.scratch_dir("spec_shim_run")
    ft = host_env.build_path(os.path.join(work, "fixbatch_test"), a.local)
    rc, out = build('cd "%s" && NN_TEST=fixbatch_test.c bash build.sh "%s" 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, ft, ft, ft, ft))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "fixbatch.txt"), "w", encoding="utf-8", newline="\n").write(out)
    fres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not fres:
        fails.append("no RESULT line from fixbatch_test: the build or the run failed")
    res += fres

    # Since 2026-12-09 (at gen-inhibit/main 35c8b565): fixbatch_test.c again as the auto-arm
    # build, the worker state machine row's clause changed 2026-12-08 (case f3_autoarm).
    work = host_env.scratch_dir("spec_shim_run")
    fa = host_env.build_path(os.path.join(work, "fixbatch_autoarm"), a.local)
    rc, out = build('cd "%s" && NN_TEST=fixbatch_test.c bash build.sh "%s" %s 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, fa, host_env.AUTOARM_ARGS, fa, fa, fa))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "fixbatch_autoarm.txt"), "w", encoding="utf-8", newline="\n").write(out)
    ares = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not ares:
        fails.append("no RESULT line from fixbatch_test's auto-arm build: the build or the run failed")
    res += ares

    # Since 2026-12-11 (at gen-inhibit/main 3638091d): trip 6's error events, err_n and
    # drv.bus_error, and ctr_bad after a stale 0x051 (trip6ev_test.c; spec 7 and 11, Q58,
    # Q61, Q62, Q64).
    work = host_env.scratch_dir("spec_shim_run")
    te = host_env.build_path(os.path.join(work, "trip6ev_test"), a.local)
    rc, out = build('cd "%s" && NN_TEST=trip6ev_test.c bash build.sh "%s" 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, te, te, te, te))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "trip6ev.txt"), "w", encoding="utf-8", newline="\n").write(out)
    tres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not tres:
        fails.append("no RESULT line from trip6ev_test: the build or the run failed")
    res += tres

    # Since 2026-12-12 (spec 11's decide histogram, its 12.4 row's host half; user, Q68):
    # decide_test.c, built with DECIDE_BUILD_ARGS (its clock model).
    work = host_env.scratch_dir("spec_shim_run")
    de = host_env.build_path(os.path.join(work, "decide_test"), a.local)
    rc, out = build('cd "%s" && NN_TEST=decide_test.c bash build.sh "%s" %s 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, de, host_env.DECIDE_BUILD_ARGS, de, de, de))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "decide.txt"), "w", encoding="utf-8", newline="\n").write(out)
    dres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not dres:
        fails.append("no RESULT line from decide_test: the build or the run failed")
    res += dres

    # Since 2026-12-13 (spec 6.5 force-inhibit, its 12.4 row's host half; user, Q91):
    # force_test.c as the forceinh build (FORCE_BUILD_ARGS), then without the switch (the
    # one case fi_absent: other builds do not carry force_inhibit, spec 11).
    # Since 2026-12-13 also boot_sha_test.c, no switch (spec 11's boot_sha256 null rule, user,
    # Q85; the reviewer's answer of 2026-12-13, Q2), into boot_sha.txt.
    # Since 2026-12-15 also failcount_test.c, no switch (spec 6.6 the VCM's failed-start count,
    # gate condition 11 and trip 5's 0x5A0; its 12.4 row's host half; user, Q96 and Q98), into
    # failcount.txt; force_test.c's fi_failcount is the row's force-inhibit clause.
    # Since 2026-12-16 also hold_test.c, no switch (spec 6.7 the hold, in every build, and gate
    # condition 11's B5 clause; the host half of its 12.4 row "hold"; user, Q99 to Q104), into
    # hold.txt.
    # Since 2026-12-28 also first_trip_test.c, no switch (spec 7 "the first trip's reason stays
    # until its latch is cleared", its 12.4 row's page and wire; user, Q148), into first_trip.txt.
    # Since 2026-12-29 also page_test.c with PAGE_BUILD_ARGS (spec 11 "A status reading is one
    # snapshot", its 12.4 row's host half; user, Q165), into page.txt.
    # Since 2026-12-29 also arm_test.c with ARM_BUILD_ARGS (spec 3, 3.2 and 8.1 rows 1, 2 and 5:
    # who owns the bus while an arm brings it up), into arm.txt, and as the auto-arm build, into
    # arm_autoarm.txt.
    # Since 2026-12-30 also abort_test.c, no switch (spec 5.2 items 4 and 9: an abort that lands as
    # our frame enters arbitration, with each chip's outcome; user, Q193), into abort.txt.
    # Since 2026-12-30, for --board wican_pro only, also engmon_test.c with ENGMON_BUILD_ARGS
    # (engine-monitor SPEC M8, SPEC 8.1 and 9.3: the engine monitor module in the whole firmware;
    # user, Q188), into engmon.txt. No WiCAN OBD image has the module.
    engmon = (("engmon", "engmon_test.c", host_env.ENGMON_BUILD_ARGS),) if a.board == "wican_pro" else ()
    # Since 2026-12-31 engmon_diag_check.py on the same binary, into engmon_diag.txt: the module's
    # frames 0x7FA and 0x7FB against the status page (engine-monitor SPEC M8.3; user, Q204).
    for label, test, args in engmon + (("force", "force_test.c", host_env.FORCE_BUILD_ARGS),
                              ("force_plain", "force_test.c", ""), ("boot_sha", "boot_sha_test.c", ""),
                              ("failcount", "failcount_test.c", ""), ("hold", "hold_test.c", ""),
                              ("first_trip", "first_trip_test.c", ""),
                              ("page", "page_test.c", host_env.PAGE_BUILD_ARGS),
                              ("arm", "arm_test.c", host_env.ARM_BUILD_ARGS),
                              ("arm_autoarm", "arm_test.c", host_env.ARM_BUILD_ARGS + " " + host_env.AUTOARM_ARGS),
                              ("abort", "abort_test.c", "")):
        work = host_env.scratch_dir("spec_shim_run")
        fo = host_env.build_path(os.path.join(work, label), a.local)
        rc, out = build('cd "%s" && NN_TEST=%s bash build.sh "%s" %s 2>&1 | grep -ci error; for c in $("%s"); '
                        'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; %s rm -f "%s"'
                        % (here, test, fo, args, fo, fo,
                           'echo "=== engmon_diag_check"; "%s" -B engmon_diag_check.py "%s" 2>&1;' % (sys.executable, fo)
                           if label == "engmon" else "", fo))
        if label == "engmon":
            out, diag = out.split("=== engmon_diag_check\n", 1) if "=== engmon_diag_check\n" in out else (out, "")
            open(os.path.join(a.out, "engmon_diag.txt"), "w", encoding="utf-8", newline="\n").write(diag)
            dres = [ln.split(" ", 4) for ln in diag.splitlines() if ln.startswith("RESULT ")]
            if not dres:
                fails.append("no RESULT line from engmon_diag_check: it did not run")
            res += dres
        try:
            os.rmdir(work)
        except OSError:
            pass
        open(os.path.join(a.out, label + ".txt"), "w", encoding="utf-8", newline="\n").write(out)
        fores = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
        if not fores:
            fails.append("no RESULT line from %s's %s build: the build or the run failed" % (test[:-2], label))
        res += fores

    # Since 2026-12-28 (spec 12.4 "The shortest truck gaps"; user, Q111d and Q114): the
    # scheduler's half, gaps_sched_test.c on the implementor's fake_buf.c (not edited), one
    # process, into gaps_sched.txt; and the worker's half, gaps_test.c built with
    # GAPS_BUILD_ARGS, one run per process, into gaps.txt. Their REPORT lines (the
    # unrealistic cases, which have no pass condition) stay in those files, not judged.
    work = host_env.scratch_dir("spec_shim_run")
    gs = host_env.build_path(os.path.join(work, "gaps_sched"), a.local)
    rc, out = build('cd "%s" && gcc -std=c11 -O1 -g -Wall -Wextra -I. -I../gen_inhibit_sched '
                    '-I../../firmware/main -o "%s" gaps_sched_test.c ../gen_inhibit_sched/fake_buf.c '
                    '../../firmware/main/gi_sched.c 2>&1 | grep -ci error; timeout 600 "%s"; '
                    'echo "=== rc $?"; rm -f "%s"' % (here, gs, gs, gs))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "gaps_sched.txt"), "w", encoding="utf-8", newline="\n").write(out)
    gres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not gres:
        fails.append("no RESULT line from gaps_sched_test: the build or the run failed")
    res += gres
    work = host_env.scratch_dir("spec_shim_run")
    ga = host_env.build_path(os.path.join(work, "gaps_test"), a.local)
    rc, out = build('cd "%s" && NN_TEST=gaps_test.c bash build.sh "%s" %s 2>&1 | grep -ci error; for c in $("%s"); '
                    'do echo "=== $c"; timeout 600 "%s" $c; echo "=== rc $?"; done; rm -f "%s"'
                    % (here, ga, host_env.GAPS_BUILD_ARGS, ga, ga, ga))
    try:
        os.rmdir(work)
    except OSError:
        pass
    open(os.path.join(a.out, "gaps.txt"), "w", encoding="utf-8", newline="\n").write(out)
    gres = [l.split(" ", 4) for l in out.splitlines() if l.startswith("RESULT ")]
    if not gres:
        fails.append("no RESULT line from gaps_test: the build or the run failed")
    res += gres
    bad =[r for r in res if len(r) < 4 or r[3] != "PASS"]
    if bad:
        fails.append("%d RESULT line(s) not PASS" % len(bad))
    cases = sorted({r[1] for r in res})

    summary = ["spec 12.4 'a bus with no other node, emulated', and '0x7F3 carries the build id' (host half) "
               "with 'the page names the binary', spec 7 trip 7 / spec 11 (probe_test), and the fix batch's F5, F3 and "
               "F4 rows (fixbatch_test), and trip 6's error events and ctr_bad (trip6ev_test), and spec 11's decide "
               "histogram (decide_test), and spec 6.5 force-inhibit (force_test), and spec 11's boot_sha256 null rule (boot_sha_test), "
               "and spec 6.6 the failed-start count (failcount_test), and spec 6.7 the hold (hold_test), "
               "and spec 7 the first trip's reason (first_trip_test), "
               "and spec 11 a status reading is one snapshot (page_test), "
               "and spec 3 and 8.1 who owns the bus during a bring-up (arm_test), "
               "and spec 5.2 items 4 and 9 the abort on each chip (abort_test), "
               "and, on the WiCAN Pro only, engine-monitor SPEC M8 (engmon_test, engmon_diag_check), "
               "and the shortest truck gaps (gaps_sched_test, gaps_test), run %s"
               % ident["started"],
               "board: %s's configuration" % a.board,
               "head %s; main/ tree %s; %s's %s; main_is_base %s; modified: %s" % (
                   ident["head"][:12], ident["main_tree"][:12], a.base, ident["base_main_tree"][:12],
                   ident["main_is_base"], ident["modified"] or "nothing"),
               "harness modified: %s" % (ident["spec_shim_modified"] or "nothing"),
               "shared: pinned %s; %s; head %s; modified: %s" % (
                   ident["shared_tag"] or "NOT FOUND", os.path.basename(os.path.dirname(ident["shared_dir"])) or "NOT FOUND",
                   ident["shared_head"][:12] or "not a git checkout", ident["shared_modified"] or "nothing"),
               host_env.describe(ident),
               "cases: %s" % ", ".join(cases), ""]
    for r in res:
        summary.append("%-12s %-6s %-17s %s" % (r[1], r[2], r[3], r[4] if len(r) > 4 else ""))
    summary += ["", "VERDICT: %s" % ("PASS" if not fails else "FAIL: " + "; ".join(fails))]
    ident["fails"] = fails
    json.dump(ident, open(os.path.join(a.out, "identity.json"), "w"), indent=1)
    open(os.path.join(a.out, "summary.txt"), "w", encoding="utf-8", newline="\n").write("\n".join(summary) + "\n")
    print("\n".join(summary))
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
