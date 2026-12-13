#!/usr/bin/env python3
"""Tests autoarm_supply_cases.py with a stand-in for autoarm_boot_to_live.py (GI_AUTOARM_TOOL)
that writes planted records in turn and prints "wrote <path>", as the tool does. No hardware.
Gen-inhibit tester, 2026-11-30.

Each case passes on good records, with the cycle count and arguments of the plan (A1 five
power-ons at 20 s; A2 three at 1 s; A3 the eight offsets, two runs each; B two cuts at 27 s
for 2 s with --expect-no-live). Each fails on one planted fault:
  every case  a supply error; no OUT1 in the journal; a replayed frame not found; no boot
  A1, A2, A3  a page read answered before the on (not unpowered)
  A1          never live; condition 9 (stale frames)
  A2          live before condition 2 held; live after the first engine request; never live;
              since 2026-12-01 on the wire: each order reversed on the wire only, and
              condition 2 or the request not placed on the wire
  A1r         (2026-12-01, the restart beside A1: five --reboot-at 20, no supply record needed)
              no POST; the boot not after the POST; no page answer before the restart
  A3          a restart verdict NOT as specified; an offset with only unresolved runs
  B           a condition 5 verdict NOT as specified; no OUT0 in the journal
An unresolved A3 run is retried and not counted. A cycle that exits 3 (the supply refused)
stops the case with exit 3; a cycle with no record fails it.
--mutants: copies of the driver with one check removed; each must fail a case.

    python3.13 -B test_autoarm_supply_cases.py [--mutants]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gi_paths     # noqa: E402  scratch folders in the worktree, never the system temp folder (AGENTS.md)
TARGET = os.environ.get("AS_TARGET") or os.path.join(HERE, "autoarm_supply_cases.py")
FAILS = []

FAKE = r'''import json, os, sys
plan = json.load(open(os.environ["FAKE_PLAN"]))
cnt = os.environ["FAKE_COUNT"]
n = int(open(cnt).read()) if os.path.exists(cnt) else 0
open(cnt, "w").write(str(n + 1))
with open(os.environ["FAKE_ARGS"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
item = plan[min(n, len(plan) - 1)]
out = sys.argv[sys.argv.index("--out-dir") + 1]
if item.get("rec") is not None:
    p = os.path.join(out, "autoarm_%03d.json" % n)
    json.dump(item["rec"], open(p, "w"))
    print("provenance x wrote %s" % p)
sys.exit(item.get("rc", 0))
'''


def check(label, ok, detail=""):
    print("%s  %s  %s" % ("ok  " if ok else "FAIL", label, str(detail)[:240]), flush=True)
    if not ok:
        FAILS.append(label)


def good(case):
    r = {"provenance": {"verdict": "as specified", "replayed_frames": 1000, "replayed_found": 1000},
         "boot_epoch": 100.0, "golive_verdict": "as specified", "live_from_first_frame_s": 21.0,
         "out1_to_boot_s": 0.3, "out1_to_live_s": 0.9, "boot_to_live_s": 0.6,
         "supply": {"mode": "power-on", "reads_before_on": 0, "out1_epoch": 99.7, "out1_from_first_frame_s": 20.0}}
    if case == "A1r":
        del r["supply"]
        r.update(mode_before=3, ota={"start": 99.0, "http": "ok"}, post_to_boot_s=1.0,
                 first_read=[101.0, 900, 3, True, "", "SW", "", 0, 0, 0])
    if case == "A2":
        r.update(live_from_first_frame_s=4.2, contactors_open_s=3.74, first_request_s=None,
                 contactors_open_wire_s=3.85, first_request_wire_s=None, live_after_contactors_wire_s=0.35)
    if case == "A3":
        r.update(restart_verdict="as specified", live_from_first_frame_s=1.5)
    if case == "B":
        r.update(verdict="as specified: armed after the restart, never live, 0 device 0x051",
                 golive_verdict="VOID: no device 0x051 after the entry (never live)", live_from_first_frame_s=None,
                 device_0x051_after_boot=0)
        r["supply"] = {"mode": "power-cut", "out0_epoch": 50.0, "out1_epoch": 52.1,
                       "out0_from_first_frame_s": 27.0, "out1_from_first_frame_s": 29.1}
    return r


def bad(case, fault):
    r = good(case)
    s = r.get("supply", {})
    if fault == "supply error":
        s["error"] = "NotSettled: not settled"
    elif fault == "no OUT1":
        s["out1_epoch"] = None
    elif fault == "no OUT0":
        s["out0_epoch"] = None
    elif fault == "frame lost":
        r["provenance"]["replayed_found"] = 999
    elif fault == "no boot":
        r["boot_epoch"] = None
    elif fault == "powered before":
        s["reads_before_on"] = 3
    elif fault == "never live":
        r["live_from_first_frame_s"] = None
    elif fault == "stale":
        r["golive_verdict"] = "NOT as specified: 2 stale device 0x051"
    elif fault == "before c2":
        r["live_from_first_frame_s"] = 3.5
    elif fault == "after request":
        r.update(first_request_s=4.0, first_request_wire_s=4.1)
    # A2 on the wire (2026-12-01): the capture's timing says one order, the wire the other
    elif fault == "before c2 on the wire":
        r["contactors_open_wire_s"] = 4.3
    elif fault == "after request on the wire":
        r.update(first_request_s=4.5, first_request_wire_s=4.15)
    elif fault == "c2 not on the wire":
        r["contactors_open_wire_s"] = None
    elif fault == "request not on the wire":
        r.update(first_request_s=9.0, first_request_wire_s=None)
    # A1r
    elif fault == "no POST":
        r["ota"] = {}
    elif fault == "boot before POST":
        r["ota"]["start"] = 100.5
    elif fault == "not answering before":
        r["mode_before"] = None
    elif fault == "restart NOT":
        r["restart_verdict"] = "NOT as specified: went live at 8.0 s, inside a gate-closed window"
    elif fault == "cond5 NOT":
        r["verdict"] = "NOT as specified"
    return r


def run(tmp, case, plan, tag):
    d = os.path.join(tmp, tag)
    os.makedirs(d)
    fake = os.path.join(tmp, "fake_tool.py")
    open(fake, "w").write(FAKE)
    pf = os.path.join(d, "plan.json")
    json.dump(plan, open(pf, "w"))
    env = dict(os.environ, GI_AUTOARM_TOOL=fake, FAKE_PLAN=pf, FAKE_COUNT=os.path.join(d, "count"),
               FAKE_ARGS=os.path.join(d, "args"))
    p = subprocess.run([sys.executable, "-B", TARGET, "--case", case, "--power", "test power", "--out-dir", d,
                        "--gap-s", "0"], env=env, capture_output=True, text=True, timeout=120)
    args = open(os.path.join(d, "args")).read().splitlines() if os.path.exists(os.path.join(d, "args")) else []
    summ = os.path.join(d, "%s_summary.json" % case)
    return p.returncode, args, (json.load(open(summ)) if os.path.exists(summ) else None), p.stdout


def suite():
    tmp = tempfile.mkdtemp(prefix="asc_", dir=os.environ.get("AS_TMP") or gi_paths.scratch("test_autoarm_supply_cases"))
    k = [0]

    def go(case, plan):
        k[0] += 1
        return run(tmp, case, plan, "c%d" % k[0])
    try:
        want = {"A1": (5, "--power-on-at 20", "runs/scottsvalley_armable_300s.log --seconds 40"),
                "A1r": (5, "--reboot-at 20", "runs/scottsvalley_armable_300s.log --seconds 40"),
                "A2": (3, "--power-on-at 1", "runs/keyon_evapdrive_lead2_40s.log --seconds 30"),
                "A3": (16, None, "runs/keyon_drivetrainoverheat_70s.log --seconds 70"),
                "B": (2, "--power-cut-at 27 --off-s 2 --expect-no-live", "runs/truck_passive2.log --seconds 70")}
        for case, (n, arg, cap) in want.items():
            rc, args, summ, out = go(case, [{"rec": good(case)}])
            check("%s: PASS on good records" % case, rc == 0 and summ and summ["verdict"] == "PASS", (rc, out[-300:]))
            check("%s: %d cycles, the capture and length of the plan" % (case, n),
                  len(args) == n and all(("--capture " + cap) in a for a in args), args[:2])
            if arg:
                check("%s: each cycle %s" % (case, arg), all(a.endswith(arg) for a in args), args[:1])
            else:
                offs = [a.split("--power-on-at ")[1].split()[0] for a in args]
                check("A3: the offsets -3, -1, 0, 1, 3, 6, 7, 9, two resolved runs each",
                      offs == [o for o in ["-3", "-1", "0", "1", "3", "6", "7", "9"] for _ in (1, 2)], offs)
        faults = {"A1": ["supply error", "no OUT1", "frame lost", "no boot", "powered before", "never live", "stale"],
                  "A1r": ["frame lost", "no boot", "never live", "stale", "no POST", "boot before POST",
                          "not answering before"],
                  "A2": ["supply error", "no OUT1", "frame lost", "no boot", "powered before", "before c2",
                         "after request", "never live", "stale", "before c2 on the wire",
                         "after request on the wire", "c2 not on the wire", "request not on the wire"],
                  "A3": ["supply error", "no OUT1", "no boot", "powered before", "restart NOT"],
                  "B": ["supply error", "no OUT1", "no OUT0", "frame lost", "no boot", "cond5 NOT"]}
        for case, fl in faults.items():
            for f in fl:
                plan = [{"rec": bad(case, f)}, {"rec": good(case)}]
                rc, args, summ, out = go(case, plan)
                check("%s: FAIL on %s" % (case, f), rc == 1 and summ and summ["verdict"] == "FAIL", (rc, out[-300:]))
        # A3: an unresolved run is retried, not counted
        unres = good("A3")
        unres["provenance"] = {"verdict": "UNRESOLVED", "replayed_frames": 1000, "replayed_found": 1000}
        rc, args, summ, out = go("A3", [{"rec": unres}] + [{"rec": good("A3")}] * 30)
        check("A3: an unresolved run retried and not counted -> PASS, 17 cycles",
              rc == 0 and len(args) == 17 and sum(1 for r in summ["rows"] if r["ok"] is None) == 1, (rc, len(args)))
        rc, args, summ, out = go("A3", [{"rec": unres}] * 4 + [{"rec": good("A3")}] * 30)
        check("A3: an offset with 4 unresolved tries -> FAIL", rc == 1 and summ["verdict"] == "FAIL"
              and any("0 resolved run(s) in 4 tries" in r["detail"] for r in summ["rows"]), (rc, out[-300:]))
        lost = good("A3")
        lost["provenance"]["replayed_found"] = 990
        rc, args, summ, out = go("A3", [{"rec": lost}] + [{"rec": good("A3")}] * 30)
        check("A3: a lost frame is an unresolved try, retried", rc == 0 and len(args) == 17, (rc, len(args)))
        rc, args, summ, out = go("A1", [{"rec": good("A1")}, {"rec": None, "rc": 3}, {"rec": good("A1")}])
        check("a cycle refused (exit 3) -> exit 3, the case stopped", rc == 3 and len(args) == 2
              and summ["verdict"].startswith("REFUSED"), (rc, len(args)))
        rc, args, summ, out = go("B", [{"rec": None, "rc": 1}, {"rec": good("B")}])
        check("a cycle with no record -> FAIL", rc == 1 and summ["verdict"] == "FAIL", (rc, out[-200:]))
    finally:
        gi_paths.remove_tree(tmp)


MUTANTS = [
    ("supply error", 'if s.get("error"):', 'if False:'),
    ("unpowered", 'if power_on and s.get("reads_before_on") != 0:', 'if False:'),
    ("OUT1", 'if s.get("out1_epoch") is None:', 'if False:'),
    ("OUT0", 'if not power_on and s.get("out0_epoch") is None:', 'if False:'),
    ("found all", 'and p.get("replayed_found") == p.get("replayed_frames"))', ')'),
    ("boot", 'if rec.get("boot_epoch") is None:', 'if False:'),
    # A4 (2026-12-09)
    ("A4 counters", '            elif d != 0:', '            elif False:'),
    ("A4 rollback", '        bad.append("after the reboot the page reads %s, not %s: rolled back"', '        (lambda *x: None)("after the reboot the page reads %s, not %s: rolled back"'),
    ("A4 image", '        bad.append("the page after reads %s, not the uploaded image %s"', '        (lambda *x: None)("the page after reads %s, not the uploaded image %s"'),
    # A4's replay window (2026-12-09, run f205)
    ("A4 abort", '        if ab:\n', '        if False:\n'),
    ("A4 window ignored", '        reads = [r for r in reads if r[0] < end]', '        reads = reads'),
    ("A4 end unknown passes", '        bad.append("the replay\'s end not known', '        (lambda *x: None)("the replay\'s end not known'),
    ("A4 end without seconds", '    return boot - rel + secs', '    return boot - rel + 1e9'),
    ("A1 live", '    if case in ("A1", "A1r"):\n        if live is None:', '    if case in ("A1", "A1r"):\n        if False:'),
    ("A1 cond 9", '        if gl != "as specified":\n            bad.append("condition 9: %s" % gl)\n        rec_txt = "OUT1->boot',
     '        rec_txt = "OUT1->boot'),
    ("A2 after c2", 'elif live <= c2:', 'elif False:'),
    ("A2 request", 'elif req is not None and live >= req:', 'elif False:'),
    # 2026-12-01: A2 on the wire, and A1r
    ("A2 c2 on the schedule", 'c2, req = rec.get("contactors_open_wire_s"), rec.get("first_request_wire_s")',
     'c2, req = rec.get("contactors_open_s"), rec.get("first_request_wire_s")'),
    ("A2 request on the schedule", 'c2, req = rec.get("contactors_open_wire_s"), rec.get("first_request_wire_s")',
     'c2, req = rec.get("contactors_open_wire_s"), rec.get("first_request_s")'),
    ("A2 c2 not placed", '        elif c2 is None:\n', '        elif False:\n'),
    ("A2 request not placed", 'elif rec.get("first_request_s") is not None and req is None:', 'elif False:'),
    ("A1r answered before", 'if rec.get("mode_before") is None:', 'if False:'),
    ("A1r POST", 'if post is None:', 'if False:'),
    ("A1r boot after POST", 'elif rec.get("boot_epoch") is not None and rec["boot_epoch"] <= post:', 'elif False:'),
    ("A1r no supply needed", 'bad = [] if restart else supply_ok(rec, power_on)', 'bad = supply_ok(rec, power_on)'),
    ("A3 verdict", 'if not rv.startswith("as specified"):', 'if False:'),
    ("A3 resolved count", 'if "offsets" in c and got < need:', 'if False:'),
    ("B verdict", 'if not v.startswith("as specified"):', 'if False:'),
    ("refusal", 'return 3 if refused else', 'return 0 if refused else'),
    # A4's arm_block_page (2026-12-13): the reads before the first live one only, at most 20
    ("arm_block_page past live", "        if r[3]:\n            break\n", "        if r[3]:\n            continue\n"),
    ("arm_block_page no limit", "    return out[:limit]", "    return out"),
    ("arm_block_page old field", '                extra["arm_block_page"] = page_blocks_before_live(rec.get("reads"))',
     '                extra["arm_block_page"] = [r[4] for r in rec.get("reads") or [] if r and not r[3]][:20]'),
    # A4's otadata read (2026-12-12, the gen-inhibit reviewer's reading of the Q73 rerun)
    ("A4 otadata any state", '    if run_.get("state_name") != "VALID":\n', '    if False:\n'),
    ("A4 otadata exit ignored", '    if rc != 0 or od.get("exit") != 0:\n', '    if False:\n'),
    ("A4 otadata not judged", "ok, detail = ok and ok2,", "ok, detail = ok,"),
    ("A4 otadata not read", "                od, odrc = otadata_read(a.out_dir, label)\n",
     "                od, odrc = {\"exit\": 0, \"otadata\": {\"running\": {\"state_name\": \"VALID\"}}}, 0\n"),
    ("A4 otadata no record passes", '        return False, "otadata: no record (exit %s)" % rc',
     '        return True, "otadata: no record (exit %s)" % rc'),
]


def a4_checks():
    """A4's judges (2026-12-09) on made-up records, through the module under test (TARGET)."""
    import importlib.util
    import gzip
    spec = importlib.util.spec_from_file_location("as_under_test", TARGET)
    M = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(M)
    sha = "ab" * 32
    rd = lambda t, live, sk=0, sw=0, mi=0, ov=0, ab="": (t, 1000, 3, live, "" if live else "x", "SW", ab, sk, sw, mi, ov)  # noqa: E731
    # the replay's first frame at 94.0 (the boot 6.0 s after it), 70 s replayed: it ends at 164.0
    good_rec = {"boot_epoch": 100.0, "live_wire": 102.0, "live_from_first_frame_s": 8.0, "boot_to_live_s": 1.9,
                "restart_from_first_frame_s": 6.0, "seconds": 70.0,
                "golive_verdict": "as specified", "build_after": {"elf_sha256": sha},
                "reads": [rd(104.0, True), rd(110.0, True), rd(130.0, True)]}
    lost = "bus lost -- no 0x051 (latched; CAN link down)"
    check("replay_end: the first frame (boot less restart_from_first_frame_s) plus seconds",
          M.replay_end(good_rec) == 164.0, M.replay_end(good_rec))
    # run f205 (2026-12-09): the OTA tool read on past the replay's end; the bus-lost trip then
    r = dict(good_rec, reads=good_rec["reads"] + [rd(164.7, False, ab=lost), rd(190.0, False, ab=lost)])
    ok, d = M.a4_ota(r, sha)
    check("A4 OTA: the bus-lost trip after the replay's end, not live at reads after it -> PASS", ok, d)
    r = dict(good_rec, reads=good_rec["reads"] + [rd(163.5, False, ab=lost)])
    check("A4 OTA: an abort before the replay's end -> FAIL", not M.a4_ota(r, sha)[0], M.a4_ota(r, sha)[1])
    r = dict(good_rec, reads=[rd(104.0, True), rd(110.0, False, ab="3 inhibit frames skipped within 1 s"),
                              rd(130.0, True)])
    check("A4 OTA: an abort on a read, live again by the last read -> FAIL on the abort itself",
          not M.a4_ota(r, sha)[0] and "abort after going live" in M.a4_ota(r, sha)[1], M.a4_ota(r, sha)[1])
    last = list(rd(160.0, True))
    last[10] = 2
    r = dict(good_rec, reads=good_rec["reads"] + [tuple(last), rd(170.0, True)])
    check("A4 OTA: rx_overrun rising before the replay's end, flat to a read after it -> FAIL",
          not M.a4_ota(r, sha)[0], M.a4_ota(r, sha)[1])
    for k in ("seconds", "restart_from_first_frame_s"):
        r = dict(good_rec, **{k: None})
        check("A4 OTA: no %s, so no replay end -> FAIL" % k, not M.a4_ota(r, sha)[0], M.a4_ota(r, sha)[1])
    ok, d = M.a4_ota(good_rec, sha)
    check("A4 OTA: live after the boot, counters flat, the uploaded image -> PASS", ok, d)
    for label, change in (("never live", {"live_wire": None, "live_from_first_frame_s": None}),
                          ("condition 9 failed", {"golive_verdict": "NOT as specified: stale"}),
                          ("another image after (the upload did not take)", {"build_after": {"elf_sha256": "cd" * 32}}),
                          ("no boot", {"boot_epoch": None})):
        r = dict(good_rec, **change)
        check("A4 OTA: %s -> FAIL" % label, not M.a4_ota(r, sha)[0], M.a4_ota(r, sha)[1])
    for i, label in ((7, "a late skip"), (8, "a withdrawn skip"), (9, "rx_missed"), (10, "rx_overrun")):
        last = list(rd(130.0, True))
        last[i] = 1
        r = dict(good_rec, reads=[rd(104.0, True), tuple(last)])
        check("A4 OTA: %s rising after live -> FAIL" % label, not M.a4_ota(r, sha)[0], M.a4_ota(r, sha)[1])
    r = dict(good_rec, reads=[rd(104.0, True), rd(110.0, False, ab="3 inhibit frames skipped within 1 s")])
    check("A4 OTA: an abort (trip 7) after live -> FAIL", not M.a4_ota(r, sha)[0], M.a4_ota(r, sha)[1])
    reb = {"boot_epoch": 210.0, "ota": {"start": 208.0}, "post_to_boot_s": 2.3, "build_after": {"elf_sha256": sha},
           "first_read": [211.0, 900, 3, False, "", "SW"]}
    check("A4 reboot: a new boot after the POST, same image -> PASS", M.a4_reboot(reb, sha)[0], M.a4_reboot(reb, sha)[1])
    check("A4 reboot: rolled back (another image) -> FAIL", not M.a4_reboot(dict(reb, build_after={"elf_sha256": "cd" * 32}), sha)[0])
    check("A4 reboot: no boot after the POST -> FAIL", not M.a4_reboot(dict(reb, boot_epoch=207.0), sha)[0])
    # the otadata read after each OTA cycle (2026-12-12): the running entry must read VALID
    od = lambda state, ex=0: {"exit": ex, "detail": "x", "otadata": {"running": {"slot": "ota_1", "ota_seq": 4,  # noqa: E731
                                                                               "state_name": state}}}
    check("A4 otadata: the running entry VALID -> PASS", M.a4_otadata(od("VALID"), 0)[0], M.a4_otadata(od("VALID"), 0))
    for label, rec_, rc in (("PENDING_VERIFY (the gate did not mark it)", od("PENDING_VERIFY"), 0),
                            ("NEW (the jammer bootloader's case)", od("NEW"), 0),
                            ("no running entry", {"exit": 1, "detail": "x", "otadata": {"running": None}}, 1),
                            ("VALID in a record whose exit is 1 (release failed)", od("VALID", 1), 1),
                            ("VALID, the process exit 1", od("VALID"), 1),
                            ("no record", None, 2)):
        check("A4 otadata: %s -> FAIL" % label, not M.a4_otadata(rec_, rc)[0], M.a4_otadata(rec_, rc))
    # arm_block_page (2026-12-13): the page's arm_block on the reads before the first live one only
    # (rerun 915f, 2026-12-11: the field took the bus-lost trip's reads after the replay's end)
    rb = lambda t, live, blk, ab="": (t, 1000, 3, live, blk, "SW", ab, 0, 0, 0, 0)  # noqa: E731
    blk_reads = [rb(100.5, False, 9), rb(100.9, False, 17), rb(104.0, True, 0), rb(130.0, True, 0),
                 rb(164.7, False, 6, lost), rb(190.0, False, 6, lost)]
    got = M.page_blocks_before_live(blk_reads)
    check("arm_block_page: the reads before the first live one, not those after it", got == [9, 17], got)
    got = M.page_blocks_before_live([rb(104.0, True, 0), rb(164.7, False, 6, lost)])
    check("arm_block_page: the first read live -> none", got == [], got)
    got = M.page_blocks_before_live([rb(100.0 + k, False, k % 3) for k in range(25)])
    check("arm_block_page: never live, 25 reads -> the first 20", got == [k % 3 for k in range(20)], got)
    for label, rs in (("no reads", None), ("an empty read list", [])):
        check("arm_block_page: %s -> none" % label, M.page_blocks_before_live(rs) == [], M.page_blocks_before_live(rs))
    blk_rec = dict(good_rec, reads=[rb(101.0, False, 9), rb(104.0, True, 0), rb(110.0, True, 0), rb(130.0, True, 0),
                                    rb(164.7, False, 6, lost)])
    ok, d = M.a4_ota(blk_rec, sha)
    check("A4 OTA: a read before live, then the bus-lost trip after the replay's end -> PASS", ok, d)
    d = gi_paths.scratch("test_autoarm_a4")
    try:
        img = os.path.join(d, "img.bin")
        with open(img, "wb") as fh:
            fh.write(bytes(0xB0) + bytes.fromhex(sha) + bytes(16))
        check("image_sha: the 32 bytes at 0xB0", M.image_sha(img) == sha, M.image_sha(img))
        check("image_sha: no file -> None", M.image_sha(os.path.join(d, "none.bin")) is None)
        # A4 through main(): the OTA cycles run the otadata read (a stand-in wican_boot.py) and
        # fail on anything but VALID; the reboot cycles do not run it
        a4_main(d, img, sha, blk_rec, reb)
    finally:
        gi_paths.remove_tree(d)


BOOT_FAKE = r'''import json, os, sys
with open(os.environ["FAKE_BOOT_ARGS"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
out = sys.argv[sys.argv.index("--out") + 1]
st = os.environ["FAKE_OTA_STATE"]
json.dump({"exit": 0, "detail": "stand-in", "otadata": {"running": {"slot": "ota_1", "ota_seq": 4, "state_name": st}}},
          open(out, "w"))
'''


def a4_main(d, img, sha, ota_rec, reb_rec):
    fake = os.path.join(d, "fake_tool.py")
    open(fake, "w").write(FAKE)
    bfake = os.path.join(d, "fake_boot.py")
    open(bfake, "w").write(BOOT_FAKE)
    for state, want_rc in (("VALID", 0), ("PENDING_VERIFY", 1)):
        w = os.path.join(d, "a4_" + state)
        os.makedirs(w)
        pf = os.path.join(w, "plan.json")
        json.dump([{"rec": ota_rec}, {"rec": reb_rec}] * 2, open(pf, "w"))
        bargs = os.path.join(w, "boot_args")
        env = dict(os.environ, GI_AUTOARM_TOOL=fake, FAKE_PLAN=pf, FAKE_COUNT=os.path.join(w, "count"),
                   FAKE_ARGS=os.path.join(w, "args"), GI_WICAN_BOOT_TOOL=bfake, FAKE_BOOT_ARGS=bargs,
                   FAKE_OTA_STATE=state)
        p = subprocess.run([sys.executable, "-B", TARGET, "--case", "A4", "--power", "test power", "--out-dir", w,
                            "--gap-s", "0", "--bin", img], env=env, capture_output=True, text=True, timeout=120)
        calls = open(bargs).read().splitlines() if os.path.exists(bargs) else []
        summ = json.load(open(os.path.join(w, "A4_summary.json"))) if os.path.exists(os.path.join(w, "A4_summary.json")) else {}
        rows = summ.get("rows") or []
        ota_rows = [r for r in rows if "(OTA" in r["name"]]
        check("A4 main, otadata %s: exit %d, an otadata read after each of the 2 OTA cycles only, recorded" % (state, want_rc),
              p.returncode == want_rc and len(calls) == 2 and all(c.startswith("otadata --out ") for c in calls)
              and len(ota_rows) == 2 and all((r.get("otadata") or {}).get("running", {}).get("state_name") == state
                                              for r in ota_rows),
              (p.returncode, calls, rows, p.stdout[-300:]))
        # the record's reads: 9 before live, 6 after the replay's end (2026-12-13)
        check("A4 main, otadata %s: arm_block_page in the summary holds the read before live only" % state,
              len(ota_rows) == 2 and all(r.get("arm_block_page") == [9] for r in ota_rows),
              [r.get("arm_block_page") for r in ota_rows])


def mutants():
    src = open(TARGET).read()
    d = tempfile.mkdtemp(prefix="asc_mut_", dir=os.environ.get("AS_TMP") or gi_paths.scratch("test_autoarm_supply_cases"))
    caught = 0
    try:
        for name, old, new in MUTANTS:
            if src.count(old) != 1:
                print("NOT APPLIED  %s (%d matches)" % (name, src.count(old)))
                continue
            p = os.path.join(d, "autoarm_supply_cases.py")
            open(p, "w").write(src.replace(old, new, 1))
            r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__)], env=dict(os.environ, AS_TARGET=p),
                               capture_output=True, text=True, timeout=1800)
            ok = r.returncode != 0
            caught += ok
            print("%s  mutant %-18s %s" % ("ok  " if ok else "FAIL", name, "caught" if ok else "NOT CAUGHT"), flush=True)
    finally:
        gi_paths.remove_tree(d)
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    if "--mutants" in sys.argv:
        sys.exit(mutants())
    suite()
    a4_checks()
    print("\n%s" % ("all ok" if not FAILS else "%d FAILED: %s" % (len(FAILS), ", ".join(FAILS))))
    sys.exit(1 if FAILS else 0)
