"""Tests the HARNESS: bench_suite.py's judges and the shape of its three
suites (tester, 2026-10-18). No hardware, no runner, no ssh.

  judges   each judge on synthetic output in the format its script prints
           (taken from the 2026-10-18 trial runs), driven to every verdict
           it can give
  suites   emulated / bench / harness validate; bench requires emulated;
           no hardware or lock outside bench; no harness test (mutation,
           can-fail, self-test) in emulated or bench; no wall-clock check
           in harness; no check id in two suites; every known FAIL names a
           check of its own suite; every skip names its spec item or ruling
  pycache  no __pycache__ in charge-interposer/ or shared/bench/ makes the
           clone dirty (a dirty clone cannot be resumed)
  stage    the build-check bundle is made in a scratch_dir run folder of
           this process under runner-stage/, once per commit, and
           registered for removal at exit; a killed run's folder is
           pruned; never the system temp folder (reviewer, 2026-10-31)
  record   the bench run records the can-tools pin (repo, commit), and the
           folder and clone once the folder passes the pin's checks, or the
           refusal (a hand-edited folder, none installed, CAN_TOOLS_DIR
           unset) with the pin still named; the emulated and harness
           suites, which open no dongle, do not
  m-lanes  settings m_lanes_host: unset (the Windows settings) keeps the
           m-* groups on madhouse over ssh from the shipped copy, exactly
           as before; "local" (madhouse-debian, user 2026-11-11) puts them
           on host local from the worktree, nothing shipped and no {work}
           path left, with the same checks, argv, class and judge; any
           other value refused
  test images  an X2 found on one of shared/x2_test_images' images: the
           jammer is read as no image identify knows, slcan_spi by its
           identity (name, version, ELF hash; V and N must agree, the name
           end _NOT_FOR_VEHICLE), slcan_can1 as its protocol, none as the
           product or any bench image and none raising; the pinned core's
           Engine, with the bench suite's identify hook on a fake board,
           flashes the group's image before its first check, and runs none
           of its checks if the flash does not take (the charge-interposer
           reviewer's item 4, 2026-11-13; slcan_spi's identity, its queue
           after the slcan_can1 move, 2026-11-13)

    py -3.14 charge-interposer/bench_suite_test.py [--can-fail]      (Windows)
    python3.13 charge-interposer/bench_suite_test.py [--can-fail]    (madhouse)

--can-fail runs each test against a mutant of what it tests (a judge that
passes everything, a suite with its requires dropped, ...) and requires the
test to fail; exit 0 only if every mutant is caught.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import scratch_dir                                        # noqa: E402
import bench_suite as B                                   # noqa: E402
# bench_suite imports the bench side inside bench() (ACCEPT-SPEC A17; the
# charge-interposer reviewer, 2026-11-16); the tests reach the same module
# objects as B.<name>, which bench() then imports from sys.modules, so what
# a test sets on one is what bench() uses
import bench_identify                                     # noqa: E402
import canchg_mode                                        # noqa: E402
import canx2_slcan                                        # noqa: E402
import wican_off                                          # noqa: E402
for _m in (bench_identify, canchg_mode, canx2_slcan, wican_off):
    setattr(B, _m.__name__, _m)
from vtrux_bench.run import Result, Verdict               # noqa: E402
from vtrux_bench.run.model import CaseOn, CheckRun, validate  # noqa: E402

# this run's scratch_dir folder, made by main() and removed in its finally
# (2026-10-31: before, a fixed folder in the machine temp folder)
TMP = None

# No test here runs the real canctl or reads the real role table
# (canchg_mode.py, the bench suite's X2 hooks on Linux): its bench-role
# layer is a stand-in that refuses everything, and the tests that drive the
# hooks stub canchg_mode.start and .end (_canchg_stubs).
class _NoLayer(object):
    def __getattr__(self, name):
        def refuse(*a, **kw):
            raise RuntimeError("bench_suite_test: no bench layer (%s)" % name)
        return refuse


B.canchg_mode.LAYER = _NoLayer()
B.canchg_mode.BIND_WAIT_S = 0
# Nor canx2_slcan's (the X2's start hook detaches canx2): a canctl that
# changes nothing and exits 9, sysfs and /proc roots that do not exist, and
# the tests that drive the hooks stub canx2_slcan.start (inside
# _canchg_stubs).
B.canx2_slcan.CANCTL = [sys.executable, "-B", "-c", "import sys; sys.exit(9)"]
B.canx2_slcan.SYSFS_NET = B.canx2_slcan.PROC = os.path.join(HERE, "no-such-sysfs")
B.canx2_slcan.DETACH_WAIT_S = 0
# Nor wican_off's (the X2's start and end hooks check that the WiCAN is
# off): a supply client and a PCAN that refuse, and a sysfs root that does
# not exist; the tests that drive the hooks stub them (_off_stubs).


def _no_wican_off(*a, **kw):
    raise RuntimeError("bench_suite_test: no supply service or PCAN (wican_off)")


B.wican_off.CLIENT = B.wican_off.OPENER = _no_wican_off
B.wican_off.SYSFS = os.path.join(HERE, "no-such-sysfs")


def _canchg_stubs(calls):
    """canchg_mode.start / .end and canx2_slcan.start replaced by stubs
    recording (step, {}) in calls (canx2's as ("canx2", {})) and returning
    ok; -> the originals, to put back with _canchg_restore."""
    M = B.canchg_mode
    keep = (M.start, M.end, B.canx2_slcan.start)

    def stub(step):
        def fn(logdir, platform=None):
            calls.append((step, {}))
            return dict(ok=True, detail="canchg %s stub" % step, found={})
        return fn

    def canx2(logdir, platform=None):
        calls.append(("canx2", {}))
        return dict(ok=True, detail="canx2 stub", found={})
    M.start, M.end = stub("start"), stub("end")
    B.canx2_slcan.start = canx2
    return keep


def _canchg_restore(keep):
    B.canchg_mode.start, B.canchg_mode.end, B.canx2_slcan.start = keep


class _Chk:
    def __init__(self, cid):
        self.id = cid


def _run(log, rc=0, cid="c", files=None, ctx=None):
    """A CheckRun with `log` as its output and `files` in its outdir."""
    d = os.path.join(TMP, "run_%d" % _run.n)
    _run.n += 1
    scratch_dir.remove(d)
    os.makedirs(d)
    lp = os.path.join(d, "check.log")
    with open(lp, "w", encoding="utf-8") as f:
        f.write(log)
    for name, text in (files or {}).items():
        with open(os.path.join(d, name), "w", encoding="utf-8") as f:
            f.write(text)
    return CheckRun(check=_Chk(cid), full_id="g/" + cid, rc=rc,
                    timed_out=False, log_path=lp, outdir=d, duration_s=1.0,
                    ctx=ctx or {})


_run.n = 0


def _v(r):
    rs = r if isinstance(r, list) else [r]
    return [x.verdict for x in rs]


def _by(rs):
    return {x.sub: x.verdict for x in rs}


# ---- judges -------------------------------------------------------------
def test_script_judge():
    j = B.script_judge
    assert _v(j(_run("all ok\n", 0))) == [Verdict.PASS]
    assert _v(j(_run("FAIL  the thing\n", 1))) == [Verdict.FAIL]
    assert _v(j(_run("VOID  premise not met\n", 1))) == [Verdict.VOID]
    assert _v(j(_run("VOID  a\nFAIL  b\n", 1))) == [Verdict.FAIL], \
        "a FAIL beside a VOID is a FAIL"
    assert _v(j(_run("", None))) == [Verdict.ERROR], "killed: ERROR"
    # the reviewer, 2026-12-02: a VOID shows as VOID, and only exit code 1
    # is a FAIL, so a KnownFail entry matches only a FAIL exit
    # (bench_item3_66b97fdd: switch-loss printed FAIL lines beside its
    # VOID, exited 3, and the index showed KNOWN-FAIL)
    assert _v(j(_run("", 3))) == [Verdict.VOID], "rc 3, no lines: VOID"
    sl = ("FAIL: 7 identifier frame(s) lost, all within 5 ms of a switch\n"
          "VOID: the pcan reader lost frames (MissedFrames)\n")
    r = j(_run(sl, 3))
    assert r.verdict == Verdict.VOID, "rc 3 with FAIL lines is VOID"
    assert r.detail == ("rc=3; VOID: the pcan reader lost frames "
                        "(MissedFrames); not judged: FAIL: 7 identifier "
                        "frame(s) lost, all within 5 ms of a switch"), r.detail
    assert _v(j(_run("FAIL: 7 lost\n", 3))) == [Verdict.VOID], \
        "rc 3 with a FAIL line and no VOID line is VOID"
    assert _v(j(_run("", 1))) == [Verdict.FAIL], "rc 1, no lines: FAIL"
    assert _v(j(_run("REFUSED: --seconds 60\n", 2))) == [Verdict.ERROR], \
        "rc 2 (refused) is ERROR, not FAIL"
    assert _v(j(_run("FAIL: x\n", 2))) == [Verdict.ERROR], \
        "rc 2 with a FAIL line is ERROR, not FAIL"
    assert _v(j(_run("", -9))) == [Verdict.ERROR], "a signal is ERROR"
    assert _v(j(_run("VOID: the Innomaker did not open\n", 2))) == \
        [Verdict.VOID], "rc 2 with only a VOID line stays VOID"
    noread = ("noread_ack_01: premise NOT met\n"
              "  VOID noread_ack_01: VOID: no hole in the board's t= sequence\n"
              "  VOID noread_ack_02: VOID: no hole in the board's t= sequence\n")
    assert _v(j(_run(noread, 0))) == [Verdict.VOID], \
        "rc 0 with every verdict VOID is VOID, not PASS (a25e noread-boots)"
    assert _v(j(_run(noread, 3))) == [Verdict.VOID], \
        "bench_usb_host's rc 3 for an all-VOID case is VOID"
    assert _v(j(_run(noread + "  PASS noread_ack_03: boot window 12209 us\n",
                     0))) == [Verdict.PASS], "a VOID beside a PASS stays PASS"
    # the reviewer's sweep ruling 1 (2026-11-21): the PASS names the VOID
    # boot count, from bench_usb_host's RESULT line (the last one printed)
    r = j(_run(noread + "  PASS noread_ack_03: boot window 12209 us\n"
               "RESULT: 3 boot(s): 1 PASS, 0 FAIL, 2 VOID, 0 reader died "
               "-> exit 0\nend 2026-11-23 rc=0\n", 0))
    assert r.verdict == Verdict.PASS and r.detail == (
        "rc=0; RESULT: 3 boot(s): 1 PASS, 0 FAIL, 2 VOID, 0 reader died "
        "-> exit 0"), r.detail
    assert j(_run("all ok\n", 0)).detail == "rc=0", "no RESULT line: rc=0"
    # bench_vport's TEST FAULT rule (reviewer, 2026-10-23, c40b): a run whose
    # only bad arm faulted ends on a VOID line, and that arm's scorer lines
    # are marked "not judged", so the suite reads it VOID; a valid FAIL
    # beside the fault ends on a FAIL line and stays FAIL
    vport = ("  1M, idle: TEST FAULT: 1M idle: the witness's receive failed "
             "1249 time(s) in the window (queue overflow)\n"
             "    not judged (the window faulted): FAIL: 66 error frame(s)\n"
             "== verdicts\n"
             "  bitrate/1M/idle              VOID (TEST FAULT)\n"
             "VOID: TEST FAULT on bitrate/1M/idle, and no arm FAILs on a "
             "valid measurement\n")
    assert _v(j(_run(vport, 1))) == [Verdict.VOID], \
        "bench_vport's fault-only run is VOID"
    assert _v(j(_run(vport.replace(
        "VOID: TEST FAULT on bitrate/1M/idle, and no arm FAILs on a valid "
        "measurement", "FAIL: flood/7F4; TEST FAULT, not measured: "
        "bitrate/1M/idle"), 1))) == [Verdict.FAIL], \
        "bench_vport's fault beside a valid FAIL is FAIL"


def test_recorded_judge():
    j = B.recorded_judge
    r = j(_run("measured 12\n", 0))
    assert _v(r) == [Verdict.PASS] and "recorded" in r.detail
    assert _v(j(_run("FAIL  x\n", 1))) == [Verdict.FAIL]


def test_scenario_judge():
    j = B.scenario_judge
    assert _v(j(_run("...\n  -> PASS\n", 0))) == [Verdict.PASS]
    assert _v(j(_run("  -> PASS\n", 1))) == [Verdict.FAIL], \
        "-> PASS with a non-zero exit is not a pass"
    assert _v(j(_run("FAIL  x\n  -> FAIL\n", 1))) == [Verdict.FAIL]
    assert _v(j(_run("  -> FAIL\n  -> PASS\n", 0))) == [Verdict.PASS], \
        "the LAST verdict line counts"
    assert _v(j(_run("  -> PASS\n  -> FAIL\n", 0))) == [Verdict.FAIL]
    assert _v(j(_run("no verdict\n", 0))) == [Verdict.ERROR]
    # a forced_order premise that did not hold: NOT EXERCISED, VOID
    ne = j(_run("   [NOT EXERCISED] premise, the forced order: x\n"
                "   -> NOT EXERCISED  (premise: x; 9 s wall, logs in y)\n", 1))
    assert _v(ne) == [Verdict.VOID] and ne.detail.startswith(
        "NOT EXERCISED: premise: x"), (ne.verdict, ne.detail)
    assert _v(j(_run("   -> NOT EXERCISED  (premise: x)\n   -> PASS  (y)\n", 0))) \
        == [Verdict.PASS], "the LAST verdict line counts"


PIN_OK = (
    "unit_monitor_6h05: 525609 steps\n"
    "  FAIL  trace and golden do NOT match their pins\n"
    "unit_override_6h05: 525610 steps\n"
    "  FAIL  trace and golden do NOT match their pins\n"
    "  ok    unit_monitor_6h05 on machine.cpp: IDENTICAL\n"
    "  ok    unit_override_6h05 on machine.cpp: IDENTICAL\n\n2 FAILED\n")


def test_corrupt_pin_judge():
    j = B.corrupt_pin_judge
    assert _v(j(_run(PIN_OK, 1))) == [Verdict.PASS]
    assert _v(j(_run(PIN_OK.replace("  FAIL  trace and golden do NOT match",
                                    "  ok    trace and golden match", 1), 1))) \
        == [Verdict.FAIL], "one corrupted pin not caught"
    assert _v(j(_run(PIN_OK.replace("FAIL  trace and golden do NOT match",
                                    "ok    trace and golden match"), 0))) \
        == [Verdict.FAIL], "neither caught, exit 0"
    assert _v(j(_run(PIN_OK.replace("on machine.cpp: IDENTICAL\n\n",
                                    "on machine.cpp: IDENTICAL\n"
                                    "  FAIL  unit_override_6h05 on machine.cpp:"
                                    " DIFFERS\n\n"), 1))) == [Verdict.FAIL], \
        "a replay that differs as well"
    assert _v(j(_run(PIN_OK, None))) == [Verdict.ERROR]


C12_HEAD = ("C1-reset  CANSTAT  0x80\n\n"
            "--- against the fake (mcp2515_conformance_fake.txt): %d line(s) "
            "differ ---\n")
C12_LINES = [
    "  C4-txflags-on-request    TXB0CTRL.dirtied         fake 0x70       "
    "silicon 0x00       ASSUMED",
    "  C9-no-ack                TEC.at-2ms               fake 64         "
    "silicon (absent)   DEFERRED",
    "  C9-no-ack                wire.delivered           fake (none)     "
    "silicon (absent)   DATASHEET  <-- a DATASHEET line",
]
C12_BAD = ("  C3-loopback              wire.delivered           fake 1          "
           "silicon 0          DATASHEET  <-- a DATASHEET line")


def test_c12_judge():
    j = B.c12_judge
    ok = C12_HEAD % 3 + "\n".join(C12_LINES) + "\n"
    r = j(_run("", 1, cid="c12-all", files={"c12-all.txt": ok}))
    assert _v(r) == [Verdict.PASS], r
    assert r.figures["lines_differ"].value == 3
    assert r.figures["datasheet_differ_outside_c9"].value == 0
    bad = C12_HEAD % 4 + "\n".join(C12_LINES + [C12_BAD]) + "\n"
    r = j(_run("", 1, cid="c12-all", files={"c12-all.txt": bad}))
    assert _v(r) == [Verdict.FAIL] and "C3-loopback" in r.detail, r
    # a DATASHEET line after the block's blank line is not in the block
    tail = ok + "\nC3-x  <-- a DATASHEET line\n"
    r = j(_run("", 1, cid="c12-all", files={"c12-all.txt": tail}))
    assert _v(r) == [Verdict.PASS], r
    r = j(_run("", 1, cid="c12-all"))
    assert _v(r) == [Verdict.ERROR], "no transcript: ERROR"
    r = j(_run("FAIL  x\n", 1, cid="c12-all",
               files={"c12-all.txt": "no block here\n"}))
    assert _v(r) == [Verdict.FAIL], "no differ block: the exit code decides"


def _sp_text(noack=32, ack=0, deltas=None, result=True):
    """bench_switch_pending's out file, as run_bench and phase() write it."""
    d = {"NOACK": {"c2v": 118, "veh_tx": 85, "bridge": 57, "suppressed": 0,
                   "drained": 0, "switches": 2, "veh_err": 24600},
         "ACK": {"c2v": 120, "veh_tx": 0, "bridge": 0, "suppressed": 0,
                 "drained": 0, "switches": 2, "veh_err": 0}}
    for ph, ch in (deltas or {}).items():
        d[ph] = dict(d[ph], **ch) if ch is not None else None
    out = ["run at 2026-11-09T00:00:00; charger frames 0x18FF50C0 at 20 fps"]
    for ph in ("NOACK", "ACK"):
        out.append("phase %s: waiting for a status block (baseline)" % ph)
        out.append("phase %s: 120 charger frames sent; PCAN (passive) saw 1 of them "
                   "complete on the vehicle wire and 0 error frames" % ph)
        out.append("  board counters before {'c2v': 1}")
        out.append("  board counters after  {'c2v': 2}")
        if d[ph] is not None:
            out.append("  deltas %r" % (d[ph],))
        out.append("  UNACCOUNTED (c2v - delivered - veh tx - suppressed - drained; "
                   "bridge= is a subset of tx=): %d" % (noack if ph == "NOACK" else ack))
    if result:
        out.append("RESULT: unaccounted NOACK %d, ACK %d" % (noack, ack))
    return "\n".join(out) + "\n"


def test_switch_pending_judge():
    """switch_pending_judge (port step 2b; the charge-interposer reviewer,
    2026-11-08): PASS with ACK 0 and NOACK in 0..33, each phase's bridge=
    within its veh tx=; FAIL for each of: no RESULT line, ACK not 0, NOACK
    above 33 or below 0, bridge= above veh tx= in a phase, a phase's deltas
    missing; ERROR with no out file or no exit code. The figures carry both
    counts and each phase's four deltas."""
    j = B.switch_pending_judge

    def run(text, rc=0):
        return j(_run("", rc, cid="switch-pending",
                      files={"switch-pending.txt": text} if text is not None else None))
    for noack in (0, 32, 33):
        r = run(_sp_text(noack=noack))
        assert _v(r) == [Verdict.PASS], (noack, r.detail)
    r = run(_sp_text(noack=17))
    assert r.figures["unaccounted_noack"].value == 17
    assert r.figures["unaccounted_ack"].value == 0
    assert r.figures["noack_veh_tx"].value == 85 and r.figures["noack_bridge"].value == 57
    assert r.figures["ack_switches"].value == 2 and r.figures["noack_drained"].value == 0
    for label, text, has in (
            ("no RESULT line", _sp_text(result=False), "RESULT"),
            ("ACK not 0", _sp_text(ack=1), "ACK: 1"),
            ("NOACK above 33", _sp_text(noack=34), "outside 0..33"),
            ("NOACK below 0", _sp_text(noack=-1), "outside 0..33"),
            ("bridge above veh tx in NOACK",
             _sp_text(deltas={"NOACK": {"bridge": 86}}), "NOACK: bridge="),
            ("bridge above veh tx in ACK",
             _sp_text(deltas={"ACK": {"bridge": 1}}), "ACK: bridge="),
            ("a phase's deltas missing", _sp_text(deltas={"ACK": None}),
             "ACK: no deltas")):
        r = run(text)
        assert _v(r) == [Verdict.FAIL] and has in r.detail, (label, r.detail)
    r = run(_sp_text() + "RESULT: unaccounted NOACK 1, ACK 0\n")
    assert _v(r) == [Verdict.FAIL], "two RESULT lines: FAIL"
    # the Kvaser's link not as a phase needs (phase_link, 2026-11-13): VOID
    vline = ("VOID: kvaser link: the kvaser link reads up in sysfs, and this check "
             "needs it down; kernel USB/CAN lines none in the window 12:00:00..12:00:01")
    r = run("run at x\n%s\nphase NOACK not run: ...\n" % vline)
    assert _v(r) == [Verdict.VOID] and "reads up" in r.detail, r.detail
    assert _v(run(None)) == [Verdict.ERROR], "no out file: ERROR"
    assert _v(run(_sp_text(), rc=None)) == [Verdict.ERROR], "killed: ERROR"
    b = B.bench(_settings())
    sp = [c for g in b.groups for c in g.checks if c.id == "switch-pending"]
    assert len(sp) == 1 and sp[0].judge is B.switch_pending_judge, sp


def _sp_no_result(run):
    """A missing RESULT line taken as 0 and 0."""
    out = os.path.join(run.outdir, "%s.txt" % run.check.id)
    if os.path.exists(out) and "RESULT:" not in open(out, encoding="utf-8").read():
        with open(out, "a", encoding="utf-8") as f:
            f.write("RESULT: unaccounted NOACK 0, ACK 0\n")
    return _ORIG["switch_pending_judge"](run)


def _sp_void_as_fail(run):
    """A VOID line ignored: the judge reads on to the missing RESULT."""
    r = _ORIG["switch_pending_judge"](run)
    if r.verdict == Verdict.VOID:
        r.verdict = Verdict.FAIL
    return r


def _sp_flip(cond):
    """The judge with one FAIL condition dropped (its detail's marker)."""
    def judge(run):
        r = _ORIG["switch_pending_judge"](run)
        if r.verdict == Verdict.FAIL and all(cond in part for part in r.detail.split("; ")):
            r.verdict = Verdict.PASS
        return r
    return judge


def _hb_listline(names, n=None):
    """run.sh's test-list line for `names` (n: the count it prints)."""
    return "host_bridge tests (%d): %s" % (len(names) if n is None else n,
                                           " ".join(names))


def _hb_close(t, rc):
    """run.sh's closing line for test t, after a blank line as it prints it."""
    return "\nrun.sh: %s exit %d" % (t, rc)


def test_host_bridge_judge():
    """host_bridge_judge on run.sh's own output (follow-up (B), tester,
    2026-11-08): the tests are the list run.sh printed; each listed test
    needs its closing line; the strict reading is ERROR for a missing,
    empty, doubled or miscounted list, an unlisted result and a missing
    result."""
    j = B.host_bridge_judge
    four = ["test_canport_contract", "test_conformance", "test_event_layout",
            "test_l2_bridge"]
    l2 = ["--- l2: c%d ---\ntest_l2_bridge[c%d]: all checks OK" % (i, i)
          for i in range(33)]
    log = "\n".join([
        _hb_listline(four),
        "capture pin: l3_stimulus.txt matches its pin",
        "\ntest_canport_contract: all checks OK", _hb_close("test_canport_contract", 0),
        "\ntest_conformance: all checks OK", _hb_close("test_conformance", 0),
        "test_event_layout DID NOT BUILD"] + l2 + [
        "--- l2: bad ---",
        "  ok  setup",
        "FAIL  it clears bridge_ok (spec 8.2)",
        "1 failure(s) in bad",
        "--- l2: hung ---",
        "  ok  setup", _hb_close("test_l2_bridge", 1)]) + "\n"
    # no settings key at all, as a [[check]] judge gets it (0d0d's
    # KeyError): the list is the run's own, so none is needed
    out = j(_run(log, 1, ctx={}))
    rs = _by(out)
    tl = [x for x in out if x.sub == "test-list"]
    assert len(tl) == 1 and tl[0].verdict == Verdict.PASS, tl
    assert tl[0].detail == ("4 test(s) listed by run.sh: test_canport_contract "
                            "test_conformance test_event_layout test_l2_bridge"), tl[0].detail
    assert rs["capture-pin"] == Verdict.PASS
    assert rs["l2.c0"] == rs["l2.c32"] == Verdict.PASS
    assert rs["l2.bad"] == Verdict.FAIL
    assert rs["l2.hung"] == Verdict.ERROR, "opened, never reported: ERROR"
    assert rs["test_conformance"] == Verdict.PASS
    assert rs["test_canport_contract"] == Verdict.PASS
    assert rs["test_event_layout"] == Verdict.ERROR
    assert "test_l2_bridge" not in rs, "its cases speak for it"
    assert "l2.population" not in rs, "35 cases opened: no population FAIL"
    assert set(rs) == {"test-list", "capture-pin", "test_conformance",
                       "test_canport_contract", "test_event_layout", "l2.bad",
                       "l2.hung"} | {"l2.c%d" % i for i in range(33)}, sorted(rs)
    # a settings key naming another tree changes nothing
    assert _by(j(_run(log, 1, ctx={"interposer_code": "elsewhere"}))) == rs
    # a case with a check not judged (exit 3; the charge-interposer
    # reviewer, 2026-12-05) is VOID with its NOT JUDGED line, never PASS or
    # ERROR; a FAIL beside it still makes the case FAIL
    lognj = log.replace(_hb_close("test_l2_bridge", 1), "\n".join([
        "--- l2: nj ---",
        "  ok  setup",
        "  --  bridge_ok not judged: no status frame handed over while bus-off",
        "NOT JUDGED  spec 2 (B-7c): bridge_ok (none handed over)",
        "", "1 check(s) not judged in nj",
        "--- l2: njf ---",
        "NOT JUDGED  premise gone",
        "FAIL  it clears bridge_ok",
        "", "1 failure(s) in njf",
        _hb_close("test_l2_bridge", 1)]))
    out = j(_run(lognj, 1, ctx={}))
    rs2, det2 = _by(out), {x.sub: x.detail for x in out}
    assert rs2["l2.nj"] == Verdict.VOID, out
    assert det2["l2.nj"] == ("1 check(s) not judged: NOT JUDGED  spec 2 (B-7c): "
                             "bridge_ok (none handed over)"), det2["l2.nj"]
    assert rs2["l2.njf"] == Verdict.FAIL, out
    assert rs2["l2.hung"] == Verdict.ERROR, "still opened, never reported"
    # each listed test's closing line decides; a listed test with none is
    # ERROR (a failing test prints no line of its own name, so without the
    # closing line it cannot be told from one that never ran)
    six = ["test_l2_bridge", "test_conformance", "test_new", "test_bad",
           "test_quiet", "test_twice"]
    log2 = "\n".join([
        _hb_listline(six),
        "\ntest_conformance: all checks OK", _hb_close("test_conformance", 0),
        "\n3 failure(s)", _hb_close("test_bad", 1),
        "", _hb_close("test_quiet", 0),
        "\ntest_twice: all checks OK", _hb_close("test_twice", 0),
        _hb_close("test_twice", 0)] + l2[:5] + [_hb_close("test_l2_bridge", 1)]) + "\n"
    out = j(_run(log2, 1))
    rs, det = _by(out), {x.sub: x.detail for x in out}
    assert rs["test_new"] == Verdict.ERROR and det["test_new"].startswith("no result"), out
    assert rs["test_bad"] == Verdict.FAIL and det["test_bad"] == \
        "exit 1, no 'all checks OK' line", det["test_bad"]
    assert rs["test_quiet"] == Verdict.FAIL, "exit 0 without its OK line: FAIL"
    assert rs["test_twice"] == Verdict.ERROR and "2 closing lines" in det["test_twice"]
    assert rs["test_l2_bridge"] == Verdict.FAIL, "exit 1 with every case OK: FAIL"
    assert rs["test_conformance"] == Verdict.PASS
    assert rs["capture-pin"] == Verdict.FAIL
    assert rs["l2.population"] == Verdict.FAIL
    assert rs["test-list"] == Verdict.PASS
    # exit non-zero with its OK line: FAIL
    log2b = "\n".join([_hb_listline(["test_conformance"]),
                       "test_conformance: all checks OK",
                       _hb_close("test_conformance", 2)]) + "\n"
    out = j(_run(log2b, 1))
    assert _by(out)["test_conformance"] == Verdict.FAIL and \
        [x for x in out if x.sub == "test_conformance"][0].detail == \
        "exit 2, its 'all checks OK' line too", out
    # a test run one process per case (test_order_witness, run.sh's cased
    # list): each opened case needs its own OK line, and the exit decides;
    # its "N failure(s) in X" does not hide test_l2_bridge's exit
    wcase = lambda c: ("--- order witness: %s ---\n  ok  x\n"
                       "test_order_witness[%s]: all checks OK" % (c, c))
    wbad = "--- order witness: w2 ---\nFAIL  y\n\n1 failure(s) in w2"
    for name, body, rc, want, why in [
            ("all OK", [wcase("w0"), wcase("w1")], 0, Verdict.PASS,
             "2 case(s), each with its 'all checks OK' line"),
            ("one failed", [wcase("w0"), wbad], 1, Verdict.FAIL,
             "exit 1, 2 case(s) opened, without an 'all checks OK' line: w2"),
            ("one quiet", [wcase("w0"), "--- order witness: w3 ---"], 0,
             Verdict.FAIL, "exit 0, 2 case(s) opened, without an 'all checks "
             "OK' line: w3"),
            ("none opened", [], 0, Verdict.FAIL,
             "exit 0, 0 case(s) opened, without an 'all checks OK' line: -"),
            ("exit 1, all OK", [wcase("w0")], 1, Verdict.FAIL,
             "exit 1, 1 case(s) opened, without an 'all checks OK' line: -")]:
        logw = "\n".join([_hb_listline(["test_l2_bridge", "test_order_witness"])]
                         + l2[:3] + [_hb_close("test_l2_bridge", 1)] + body
                         + [_hb_close("test_order_witness", rc)]) + "\n"
        out = j(_run(logw, 1))
        rs, det = _by(out), {x.sub: x.detail for x in out}
        assert rs["test_order_witness"] == want and \
            det["test_order_witness"] == why, (name, out)
        assert rs["test_l2_bridge"] == Verdict.FAIL, \
            (name, "exit 1 with every l2 case OK: FAIL")
        assert "l2.w2" not in rs and "l2.w0" not in rs, (name, rs)
    assert B.HB_CASED == {"test_order_witness": "order witness"}
    with open(os.path.join(HERE, "fw_harness", "host_bridge",
                           "test_order_witness.cpp"), encoding="utf-8") as f:
        wsrc = f.read()
    assert 'std::printf("--- order witness: %s ---\\n", kCases[i].name);' in wsrc
    assert 'std::printf("test_order_witness[%s]: all checks OK\\n", kCases[i].name);' in wsrc
    # a [case] line for a cased test the list does not name: ERROR
    out = j(_run("\n".join([_hb_listline(["test_conformance"]),
                            "test_conformance: all checks OK",
                            _hb_close("test_conformance", 0), wcase("w0")]) + "\n", 0))
    assert _by(out).get("test_order_witness") == Verdict.ERROR, out
    # a result line for a test the list does not name: ERROR, each form
    log3 = "\n".join([_hb_listline(["test_conformance"]),
                      "capture pin: l3_stimulus.txt matches its pin",
                      "test_conformance: all checks OK", _hb_close("test_conformance", 0),
                      "test_gone: all checks OK", "test_older DID NOT BUILD",
                      _hb_close("test_other", 0),
                      "--- l2: c0 ---", "test_l2_bridge[c0]: all checks OK"]) + "\n"
    out = j(_run(log3, 0))
    rs = _by(out)
    for t in ("test_gone", "test_older", "test_other", "test_l2_bridge"):
        assert rs.get(t) == Verdict.ERROR, (t, rs)
        assert [x for x in out if x.sub == t][0].detail.startswith("not listed: "), t
    assert rs["test_conformance"] == Verdict.PASS and "l2.population" not in rs, rs
    # the list itself: missing, twice, empty, a name twice, miscounted, not
    # a test name -- each an ERROR, and every result then unlisted
    body = "\n".join(["test_conformance: all checks OK",
                      _hb_close("test_conformance", 0)]) + "\n"
    bad_lists = [
        ("", "no test list: "),
        (_hb_listline(["test_conformance"]) + "\n" + _hb_listline(["test_conformance"]),
         "2 test lists"),
        (_hb_listline([]), "an empty test list"),
        (_hb_listline(["test_conformance", "test_conformance"]), "listed twice: "
         "test_conformance"),
        (_hb_listline(["test_conformance"], n=2), "the list counts 2 but names 1"),
        (_hb_listline(["test_conformance", "*.cpp"]), "not a test name"),
    ]
    for head, why in bad_lists:
        out = j(_run((head + "\n" if head else "") + body, 0))
        rs = _by(out)
        tl = [x for x in out if x.sub == "test-list"][0]
        assert tl.verdict == Verdict.ERROR and tl.detail.startswith(why), (head, tl)
        assert rs["test_conformance"] == Verdict.ERROR, (head, rs)
    # run.sh's own form, as it prints it with no test: the list empty
    assert B._hb_list("host_bridge tests (0): \n")[1].startswith("an empty test list")
    # and run.sh prints the two forms this judge reads (what it prints is
    # twai_fake_option_test's test_list_and_closing, on madhouse)
    with open(os.path.join(HERE, "fw_harness", "host_bridge", "run.sh"),
              encoding="utf-8") as f:
        src = f.read()
    assert src.count('echo "host_bridge tests (${#tests[@]}): ${tests[*]+${tests[*]}}"') == 1
    assert src.count("printf '\\nrun.sh: %s exit %s\\n' \"$name\" \"$rc\"") == 1
    assert B.HB_LIST_RE.match("host_bridge tests (2): test_a test_b") and \
        B.HB_CLOSE_RE.match("run.sh: test_a exit 0")


# ---- suites -------------------------------------------------------------
IMG_SRC = "abc1234"          # the stand-in images' version (git describe)


def _app_bytes(project, sha, version=IMG_SRC, idf_ver="v5.4.2"):
    """An application image head with esp_app_desc_t where ESP-IDF puts it
    (after the 24-byte image header and 8-byte segment header)."""
    h = bytearray(24 + 8 + 256)
    a = 32
    h[a:a + 4] = (0xABCD5432).to_bytes(4, "little")
    for at, s in ((a + 16, version), (a + 48, project), (a + 112, idf_ver)):
        h[at:at + len(s)] = s.encode("ascii")
    h[a + 144:a + 176] = bytes.fromhex(sha)
    return bytes(h)


def _idf_build(images, variant, sha, project=None, version=IMG_SRC,
               idf_ver="v5.4.2", flash_files=None):
    """A stand-in of what goes in images/<src>/<variant>/: the build's
    flasher_args.json and the files it names, at their paths."""
    d = os.path.join(images, IMG_SRC, variant)
    app = "interposer_%s.bin" % variant
    ff = flash_files or {"0x0": "bootloader/bootloader.bin",
                         "0x10000": app,
                         "0x8000": "partition_table/partition-table.bin",
                         "0xe000": "ota_data_initial.bin"}
    for rel in ff.values():
        p = os.path.join(d, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(_app_bytes(project or "interposer_" + variant, sha,
                               version, idf_ver)
                    if rel == app else ("%s %s" % (variant, rel)).encode())
    with open(os.path.join(d, "flasher_args.json"), "w") as f:
        json.dump({"flash_files": ff,
                   "app": {"offset": "0x10000", "file": app}}, f)
    return d


IMG_SHA = {"bridge": "c7c98adc" + "1" * 56, "witness": "a538710a" + "2" * 56,
           "truck": "5e1f00d0" + "3" * 56, "s3probe": "53b0be19" + "4" * 56}


def _settings():
    """Enough settings to build all three suites, from this clone: stand-in
    ESP-IDF build folders for the interposer's images (their bytes are
    checked only at flash time) and stand-in ELFs for the test images."""
    d = os.path.join(TMP, "settings")
    scratch_dir.remove(d)
    for name in ("c12_bench", "vport_bench"):
        os.makedirs(os.path.join(d, "images", "idf", name))
        with open(os.path.join(d, "images", "idf", name, name + ".elf"),
                  "wb") as f:
            f.write(name.encode())
    for v, sha in IMG_SHA.items():
        _idf_build(os.path.join(d, "images"), v, sha)
    # the WiCAN off between checks (wican_off.py; spec 9, 2026-12-06): its
    # USB IDs and the supply service, wican_off_test's made-up ones
    import wican_off_test as OT
    return {"interposer_code": HERE,
            "images_dir": os.path.join(d, "images"),
            "images_src": IMG_SRC,
            "x2_mac": "02:00:00:00:00:01",
            "wican_board": "wican_v3",
            "wican_esptool_device": dict(OT.WICAN, interface=0),
            "supply": {"socket": OT.SOCKET},
            "hosts": {"local": {}, "madhouse": {}}}


def _all():
    s = _settings()
    return s, {"emulated": B.emulated(s), "bench": B.bench(s),
               "harness": B.harness(s)}


M_GROUPS = {"emulated": ("m-host", "m-sims"),
            "harness": ("m-harness", "m-mutants")}


def _check_text(c):
    return " ".join([str(c.cwd)] + [str(a) for a in c.argv]
                    + ["%s=%s" % kv for kv in sorted((c.env or {}).items())])


def test_m_lanes_host():
    s = _settings()
    s_loc = dict(s, m_lanes_host="local")
    for k, make in (("emulated", B.emulated), ("harness", B.harness)):
        win, loc = make(s), make(s_loc)
        validate(loc, s_loc, builtin_flashers=("esptool",))
        wg = {g.name: g for g in win.groups}
        lg = {g.name: g for g in loc.groups}
        assert set(wg) == set(lg), (k, sorted(wg), sorted(lg))
        for n in M_GROUPS[k]:
            w, l = wg[n], lg[n]
            # the Windows settings (no m_lanes_host): ssh and the shipped copy
            assert w.host == "madhouse", (n, w.host)
            assert w.ship and set(w.ship) == {"code", "shared"}, (n, w.ship)
            live = [c for c in w.checks if not c.skip]
            assert live, n
            for c in live:
                assert c.cwd == "{work}/code", (n, c.id, c.cwd)
                assert (c.env.get("INTERPOSER_CODE"),
                        c.env.get("TWAI_FAKE_DIR")) == (
                    "{work}/code", "{work}/shared/twai_port/test"), (n, c.id)
            # local: the worktree, nothing shipped, no {work} anywhere
            assert l.host == "local" and not l.ship, (n, l.host, l.ship)
            for c in l.checks:
                if c.skip:
                    continue
                assert "{work}" not in _check_text(c), (n, c.id, _check_text(c))
                assert c.cwd == "{interposer_code}", (n, c.id, c.cwd)
                assert c.env.get("INTERPOSER_CODE") == "{interposer_code}", (n, c.id)
                assert "TWAI_FAKE_DIR" not in c.env, (n, c.id)
                assert c.env.get("L3_STIMULUS") == "{madhouse_artifacts}/l3_stimulus.txt"
            # the same checks either way
            assert [(c.id, c.argv, c.cls, c.judge, c.skip, c.python, c.timeout_s)
                    for c in w.checks] == \
                   [(c.id, c.argv, c.cls, c.judge, c.skip, c.python, c.timeout_s)
                    for c in l.checks], n
        for n in set(wg) - set(M_GROUPS[k]):
            assert (wg[n].host, [_check_text(c) for c in wg[n].checks]) == \
                   (lg[n].host, [_check_text(c) for c in lg[n].checks]), n
    for bad in ("ssh", "", "Local", "madhouse-debian"):
        try:
            B.emulated(dict(s, m_lanes_host=bad))
        except ValueError:
            continue
        raise AssertionError("m_lanes_host %r taken" % bad)


HARNESS_MARKS = ("mutation", "--can-fail", "--self-test", "canfail",
                 "--corrupt-pin")
# A harness check that needs the board cannot run without the lock, so it
# stays in the bench suite, named here.
BENCH_HARNESS = {"b-bridge/mcp-reset-canfail"}


def _argv(c):
    return " ".join(str(a) for a in c.argv)


def test_suites():
    s, su = _all()
    for k, x in su.items():
        validate(x, s, builtin_flashers=("esptool",))
    assert su["emulated"].name == "charge-interposer-emulated"
    assert su["bench"].requires == su["emulated"].name, \
        "the bench must require the emulated suite"
    assert su["emulated"].requires is None and su["harness"].requires is None
    for k in ("emulated", "harness"):
        assert not su[k].images, "%s flashes nothing" % k
        assert not any(g.needs_lock for g in su[k].groups), \
            "%s takes no lock" % k
    for g in su["bench"].groups:
        live = [c for c in g.checks if not c.skip]
        assert g.needs_lock or not live, \
            "bench group %s runs checks without the lock" % g.name
    for k in ("emulated", "bench"):
        for g in su[k].groups:
            for c in g.checks:
                if c.skip:
                    continue
                hit = [m for m in HARNESS_MARKS if m in _argv(c)]
                assert not hit or (k == "bench" and "%s/%s" % (
                    g.name, c.id) in BENCH_HARNESS), \
                    "%s/%s/%s is a harness test (%s)" % (k, g.name, c.id, hit)
    for g in su["harness"].groups:
        for c in g.checks:
            assert c.cls != "wallclock", \
                "harness check %s/%s is wall-clock" % (g.name, c.id)
    seen = {}
    for k, x in su.items():
        for g in x.groups:
            for c in g.checks:
                key = _argv(c) if not c.skip else "skip:" + c.id
                assert key not in seen, "%s in %s and %s" % (key, seen.get(key), k)
                seen[key] = k
        ids = {"%s/%s" % (g.name, c.id) for g in x.groups for c in g.checks}
        for kf in x.known_fails:
            top = "/".join(kf.id.split("/")[:2])
            assert top in ids, "%s: known FAIL %s names no check" % (k, kf.id)
            # the reviewer's item 2, 2026-12-05: bench_switch_loss judges
            # spec 12 "2.3"'s 1 frame a switch itself, so its FAIL is real
            assert not kf.id.startswith("b-witness/switch-loss"), \
                "%s: switch-loss is a known FAIL again" % k
        for g in x.groups:
            for c in g.checks:
                if c.skip:
                    assert any(w in c.skip for w in ("spec", "reviewer",
                                                     "plan", "ruling")), \
                        "skip %s/%s names no spec item or ruling" % (g.name, c.id)
    # 171: vport-listen-wrong-rate split out of vport-listen (2026-10-21)
    # 177: st.bench-topology and the five cf.* can-fails (2026-10-22)
    # 178: cf.bench-powerup-round, its --strict-port mutants (2026-10-22)
    # 179: cf.bench-c12, its TAGS reply cap mutants (2026-10-22)
    # 183: sb.test-decode, sb.test-run-core, each plain and -canfail (2026-10-22)
    # 185: sb.test-bench-lock and its -canfail, with the bench-lock merge
    # 186: cf.bench-hold12, its fresh-board gate mutants (2026-10-23)
    # 188: bench-wican-test and its -canfail, with the WiCAN board
    # 189: script-can-fail-test, script_can_fail's baseline run (2026-10-24)
    # 191: canre-pin-test and its -canfail, with the canre pin (2026-10-26)
    # 194: can-tools-pin-test, its -canfail and the local can-tools-pin-check,
    #      with the can-tools pin (2026-10-30)
    # 194: digest-recheck-check-canfail added and cutover-verify-guard-test
    #      retired (reviewer, 2026-10-31)
    # 198: bus-gs-usb-test-canfail, paths-test-canfail,
    #      st.bench-canbench-smoke and cf.bench-canbench-smoke, with the
    #      can-tools pin move to 1cd3942 (2026-11-01)
    # 200: twai-fake-option-test and its -canfail, with host_bridge's
    #      TWAI_FAKE option (reviewer, 2026-11-02)
    # 204: scratch-dir-test, scratch-run-test and each one's -canfail, with
    #      the run folders in scratch/ (reviewer, 2026-11-02)
    # 232: the pinned shared/bench's 13 further tests (the acceptance runner
    #      and scratch helpers) and each one's -canfail, and shared-pin-test
    #      and its -canfail, with the re-pin (port step 2a)
    # 234: hw-mechanics-test and its -canfail, with hw_mechanics.py's map
    #      on the IDF project (port step 2a)
    # 236: refusal-pairs-test and its -canfail, with shared/tools R20's
    #      refusal pairs for the interposer (port step 2a)
    # 238: idf-build-shell-test and its -canfail, with the acceptance
    #      adapter's build target (port step 2a acceptance list)
    # 239: variant-diff-self-test, with 2a acceptance (h)
    # 240: no-led-self-test, with 2a acceptance (j)
    # 242: b-bridge/idf-log and b-witness/idf-log, spec 8.3 on the board
    #      (2a acceptance (j), reviewer 2026-11-04)
    # 248: the two forced-order cases at phases 130 and 270 ms on the board
    #      (4), and scenario-scope-test with its -canfail (run 2a 0d0d's
    #      item 4, reviewer 2026-11-07); since 2026-11-08 forced-order-test
    #      and its -canfail in their place (2a accepted)
    # 247: twai-mutations retired with port_twai.cpp and test_twai_port
    #      (port step 2b; the vehicle port is the shared twai_port)
    # 259: sb.* for shared/bench 2026.11.11.2's six new test files
    #      (test_canmain, test_ota_outcome/policy/preflight/wire, test_wifi),
    #      each plain and -canfail (re-pin, reviewer 2026-11-11)
    # 261: serial_open-test and its -canfail (the X2 port's no-reset open on
    #      Linux, adapter characterisation step 7; reviewer 2026-11-11)
    # 267: sb.* for shared/bench 2026.11.11.6's three new test files (pin
    #      since 2026.11.11.7, no new test file)
    #      (test_canfail_control, test_wican_http, test_serial_dev), each
    #      plain and -canfail (re-pin, reviewer 2026-11-11)
    # 269: adapter-fixes-test and its -canfail (the can-tools pin's Linux
    #      fixes before every Kvaser and gs_usb open; reviewer 2026-11-11)
    # 271: wican-pin-test and its -canfail (the WiCAN's pinned image, the
    #      madhouse rebuild of gen-inhibit 7f2d5032 _man; reviewer 2026-11-11)
    # 273: cf.bench-charger-silent and cf.bench-rx-order (the gs_usb stamp's
    #      32-bit wrap unwrapped, the reviewer's E3, 2026-11-12)
    # 275: canchg-mode-test and its -canfail (the bench run sets canchg's
    #      mode through canctl; the reviewer's canchg-mode batch, 2026-11-12)
    # 277: canx2-slcan-test and its -canfail (the bench run detaches canx2
    #      from SLCAN before the X2 is identified or flashed; the reviewer's
    #      run-start batch, 2026-11-13)
    # 281: kvaser-link-test and its -canfail, st.keepalive-probe and
    #      cf.keepalive-probe (the Kvaser on kvaser_usb: link state per
    #      check, the stall rule; the reviewer's rulings, 2026-11-13)
    # 283: st.rx-proc and cf.rx-proc (readers in their own processes, the
    #      reviewer's M6, 2026-11-13)
    # 284: cf.bench-switch-pending (its phases' Kvaser link, 2026-11-13)
    # 285: cf.bench-switch-errors (its phases' Kvaser link, 2026-11-13)
    # 287: st.klog-windows and cf.klog-windows (the kernel's USB/CAN lines
    #      over every judged check's window, the reviewer, 2026-11-13)
    # 289: bus-alloc-test and its can-fail (run_scenario's use of the core's
    #      per-check bus, shared/bench job B, 2026-11-16)
    # 293: sb.test-accept-reuse and sb.test-vbus, each plain and with
    #      --can-fail (the re-pin to shared/bench 2026.11.16)
    # 295: sb.test-accept-hold, plain and with --can-fail (the re-pin to
    #      shared/bench 2026.11.17, ACCEPT-SPEC A18)
    # 297: sb.test-readonly-copy, plain and with --can-fail (the re-pin to
    #      shared/bench 2026.11.17.3)
    # 302: boot-reset-0x15 in b-bridge, b-witness and b-truck, and
    #      st.bench-boot-reset and cf.bench-boot-reset (chip resets 0x15 with
    #      no boot panic, spec 9 core dumps; tracker I, the reviewer,
    #      2026-11-18)
    # 304: st.bench-boot-reset-fixture and cf.bench-boot-reset-fixture
    #      (boot-reset-0x15's bench can-fail, fixture cf2; tracker I, the
    #      reviewer, 2026-11-18)
    # 306: st.bench-coredump-readback and cf.bench-coredump-readback (spec 9's
    #      core dump read off over USB; the reviewer's follow-on to tracker I
    #      step 2, 2026-11-18)
    # 308: st.reset-check and cf.reset-check (its X2 port from --port, the
    #      reviewer's follow-on to the adapter roles, 2026-11-18)
    # 310: st.bench-layer-check and cf.bench-layer-check (the hand-take bench
    #      check of the harness on can-tools' bench-role layer, the reviewer's
    #      bench-layer item, 2026-11-19)
    # 314: st.reader-death, cf.reader-death, st.bench-rate-feasibility and
    #      cf.bench-rate-feasibility (a PCAN reader that dies is VOID, the
    #      reviewer's PCAN ruling 1, 2026-11-19)
    # 316: harness-names-test and harness-names-test-canfail (undefined and
    #      rebound names, after run 69d8; the reviewer, 2026-11-21)
    # 317: diag-cadence-test-canfail (a new boot starts the state changes
    #      afresh, after run e599; the reviewer, 2026-11-23)
    # 320: st.bench-rate-feasibility and cf.bench-rate-feasibility gone
    #      (retired with bench_pacer); st.bench-offer, cf.bench-offer,
    #      st.bench-charger-witness, cf.bench-charger-witness and
    #      cf.bench-innomaker-clock (the offer on can-tools' pace, ended by
    #      time; the reviewer's pace ruling, 2026-11-23)
    # 322: diag-schema-check (emulated, m-host) and diag-schema-check-canfail
    #      (harness): the DBC and the generated tables at diag schema 5
    #      (spec 8.2, user 2026-11-23)
    # 321: b-vport/vport-listen-wrong-rate gone (spec 9 leaves the wrong bit
    #      rate out of the listen-only cases; the reviewer, on the user's
    #      ruling, 2026-11-27)
    # 324: b-vport/lom-errflag-vport, st.bench-lom-errflag and
    #      cf.bench-lom-errflag (stage (b) batch 1 step 3, check (c): no
    #      dominant error flag in listen-only after a provoked error, its
    #      judge and can-fail; the reviewer, 2026-11-28)
    # 327: b-s3probe/t19-s3probe, st.bench-t19 and cf.bench-t19 (stage (b)
    #      batch 1 step 2: shared/twai_port T19 on the S3, the commands with
    #      no gen-inhibit counterpart; the reviewer, 2026-11-27/28)
    # 330: b-s3probe/t19-probe, st.bench-t19-probe and cf.bench-t19-probe
    #      (T19's txabort phases and m1-m3 through the pinned shared/twai_port
    #      probe_analysis/; the reviewer's order, 2026-11-28)
    # 332: wican-off-test and its -canfail (the WiCAN's mode, usb or off;
    #      the reviewer, 2026-11-29)
    # 336: sb.test-run-supply and sb.test-supply, each plain and with
    #      --can-fail (the re-pin to shared/bench 2026.11.30, the bench
    #      supply; the reviewer, 2026-11-30)
    # 333: busoff-, rx-hook- and conformance-mutations retired (the charger
    #      port's adoption: their subjects, test_mcp2515_busoff and this
    #      project's own MCP2515 model, are gone; tester, 2026-12-02)
    # 336: b-bridge/restart-stop and bench_restart_stop's self-test and
    #      can-fail (mcp2515_port M12, spec 2.3; the reviewer's adoption
    #      bench checks, 2026-12-02)
    # 339: b-bridge/veh-restart-stop and bench_veh_restart_stop's self-test
    #      and can-fail (spec 2.3's restart rule, the vehicle side; the
    #      reviewer's item 4, 2026-12-02)
    # 342: b-bridge/loop-pass and bench_loop_pass's self-test and can-fail
    #      (spec 2.3's watchdog time T, a VALIDATION measurement; the
    #      reviewer, 2026-12-02)
    # 358: the eight shared/bench tests the re-pin to 2026.12.05.2 brought,
    #      each plain and with --can-fail (item V; the reviewer, 2026-12-05)
    # 361: b-bridge/watchdog and bench_watchdog's self-test and can-fail
    #      (spec 9 "Bridge watchdog"; the reviewer's item B, 2026-12-05)
    # 364: b-bridge/usb-lines and bench_usb_lines's self-test and can-fail
    #      (spec 8.3 on the ESP-IDF console; the reviewer's item 3 for the
    #      Arduino removal, 2026-12-05)
    # 365: board-io-host-mutations, the can-fail of host_bridge's board_io.h
    #      stand-in (the Arduino removal, 2026-12-05)
    # 366: b-bridge/usb-first-open, bench_usb_lines --case first-open (spec
    #      8.3's drop for the lines printed before a host first opens the
    #      port; the reviewer, 2026-12-06)
    # 374: group w-jammer, the WiCAN jammer's four bench checks and their
    #      can-fails (wican_test_images SPEC W13; the reviewer's placement,
    #      2026-12-06; test_wjam_checks)
    # 378: group b-busoff, spec 9 "Vehicle-side bus-off" and its can-fail,
    #      and bench_busoff_veh's self-test and can-fail (the reviewer's
    #      check form, 2026-12-07; test_busoff_checks)
    # 382: b-witness/l3-order and group b-prerule's l3-order-prerule (spec 2's
    #      order under the L3 stimulus, M7 part (3)), and bench_l3_order's
    #      self-test and can-fail (the reviewer's design acceptance,
    #      2026-12-07; test_l3_order_checks)
    # 384: the harness suite's sim_fidelity_test.py and its can-fail (spec
    #      12 "9.1", the reviewer's design acceptance, 2026-12-08, step (1))
    # 390: group m-fidelity, spec 12 "9.1"'s five fid- checks and
    #      fid-reference (step (2); test_fidelity_checks)
    # 391: the harness suite's sim_fidelity_mutations.py, the sim mutants
    #      (step (4); test_fidelity_checks)
    # 390: fid-charger-retry gone (the user's Q3 ruling, 2026-12-08)
    # 397: spec 3's five b1- scenarios in m-sims, and the harness suite's
    #      b1_scenarios_test.py and its can-fail (the user's Q4 ruling,
    #      2026-12-08; the charge-interposer reviewer's five cases)
    # 399: b1-transient-accepted and b1-transient-overridden also on the
    #      board (the reviewer's answer 2, 2026-12-08)
    # 400: the harness suite's regress_offline_test.py can-fail (the
    #      captures' move to CANLogs; the reviewer's batch 2026-12-17 (1))
    # 392: group m-fidelity's five checks, sim_fidelity_test.py, its
    #      can-fail and sim_fidelity_mutations.py gone: the models and their
    #      checks moved to shared/models (the reviewer's batch, 2026-12-28;
    #      test_no_fidelity_checks)
    # 393: the harness suite's check-port-self-test (2026-12-28)
    # 391: canre-pin-test and its -canfail gone, with the canre pin: nothing
    #      imports canre since the captures come through the shared reader
    #      (the charge-interposer reviewer, 2026-12-29)
    # 393: hold-phases-test and its -canfail (2026-12-29)
    # 394: l-emulated/hold-phases (the charge-interposer reviewer,
    #      2026-12-29; test_hold_phases_check)
    assert len(seen) == 394, "checks across the suites: %d" % len(seen)
    b1_board = [c.id for g in su["bench"].groups for c in g.checks
                if c.id.startswith("board.b1-")]
    assert b1_board == ["board.b1-transient-accepted",
                        "board.b1-transient-overridden"], b1_board
    phased = sorted(c.id for g in su["bench"].groups for c in g.checks
                    if ".phase-" in c.id)
    assert phased == ["board.%s.phase-%dms" % (s, ms) for s in
                      ("charger-fault-stop-flow-first",
                       "fault-during-override-flow-first") for ms in (130, 270)] \
        and phased == sorted(phased), phased
    mad = 0
    for name in ("emulated", "harness"):
        for g in su[name].groups:
            if g.host == "madhouse":
                mad += 1
                # madhouse gets the pinned twai_port's checkout's shared/
                # beside the code, its fake named by TWAI_FAKE_DIR (port step 2b: host_bridge builds on
                # the shared fake, twai_port and can_port)
                sh = g.ship.get("shared")
                assert sh and os.path.normcase(sh) == os.path.normcase(
                    os.path.dirname(B.shared_pin.folder("shared/twai_port"))) and \
                    os.path.isdir(os.path.join(sh, "can_port")), \
                    "%s/%s ships no pinned shared/: %s" % (name, g.name, g.ship)
                for c in g.checks:
                    if c.skip:
                        continue        # never runs (the 2a retirements)
                    assert c.env.get("TWAI_FAKE_DIR") == "{work}/shared/twai_port/test", \
                        "%s/%s has TWAI_FAKE_DIR %r" % (g.name, c.id, c.env.get("TWAI_FAKE_DIR"))
    # m-build is no longer a madhouse group: its checks retired at 2a;
    # m-fidelity was one from 2026-12-08 to 2026-12-28 (to shared/models)
    assert mad == 4, "madhouse groups seen: %d" % mad
    # retired at port step 2a (Part B): listed with the reason, never run,
    # so a baseline comparison lists them and counts nothing (2a acceptance
    # (c)); the same ids as before, so the comparison can pair them
    mb = [g for g in su["emulated"].groups if g.name == "m-build"][0]
    assert [c.id for c in mb.checks] == [
        "build-check", "manifest-test", "manifest-offline-test"], mb.checks
    mh = [g for g in su["harness"].groups if g.name == "m-harness"][0]
    retired = [c for c in mb.checks + mh.checks if c.skip == B.RETIRED_2A]
    assert len(retired) == 11, [c.id for c in retired]
    assert all(c.id.startswith(("build-check", "manifest-", "digest-recheck"))
               for c in retired), [c.id for c in retired]
    # the product digest (user 2026-10-20): emulated and bench use the
    # component table's split; the harness suite keeps the commit
    assert su["emulated"].product_files is B.product_files
    assert su["bench"].product_files is B.product_files
    assert su["harness"].product_files is None
    repo = os.path.dirname(HERE)
    pf = set(B.product_files(repo))
    for must in ("charge-interposer/machine.py",
                 "charge-interposer/firmware/CMakeLists.txt",
                 "charge-interposer/firmware/sdkconfig",
                 "charge-interposer/firmware/dependencies.lock",
                 "charge-interposer/firmware/main/CMakeLists.txt",
                 "charge-interposer/firmware/main/idf_component.yml",
                 "charge-interposer/firmware/main/main.cpp",
                 "charge-interposer/firmware/main/machine.h",
                 "charge-interposer/firmware/main/board_ports.h",
                 # tracker I (the charge-interposer reviewer, 2026-11-18):
                 # the partition table read in ESP-IDF's core startup stage
                 "charge-interposer/firmware/main/boot_partitions.c"):
        assert must in pf, must
    for never in ("run_scenario.py", "vehicle_sim.py", "charger_sim.py",
                  "interposer_sim.py", "pack.py", "protocol.py", "bus.py",
                  "replay.py", "regress.py", "bench_suite.py"):
        assert "charge-interposer/" + never not in pf, never
    assert not [p for p in pf if "/test/" in p or p.endswith(".md")], pf
    # every file of main/ but its notes, the root's build files, machine.py
    fw = os.path.join(repo, "charge-interposer", "firmware")
    n_main = sum(1 for d, _s, fs in os.walk(os.path.join(fw, "main"))
                 for f in fs if not f.endswith(".md"))
    n_root = sum(1 for x in ("CMakeLists.txt", "sdkconfig", "dependencies.lock")
                 if os.path.exists(os.path.join(fw, x)))
    assert n_root == 3, n_root
    assert len(pf) == n_main + n_root + 1, (len(pf), n_main, n_root)
    # nothing the build makes or downloads, nor the menuconfig backup
    assert not [p for p in pf if "/build/" in p or "managed_components" in p
                or p.endswith("sdkconfig.old")], pf
    # every X2 image names the X2's chip, so a port that reaches another
    # board writes nothing (methodology, 2026-10-20)
    for n, im in su["bench"].images.items():
        assert im.board == "x2" and (im.params or {}).get("chip") == {
            "type": "ESP32-S3", "mac": s["x2_mac"]}, (n, im.params)
    # the public repo holds no MAC: none in the suite's source
    src = open(os.path.join(HERE, "bench_suite.py"), encoding="utf-8").read()
    macs = re.findall(r"\b(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}\b", src)
    assert not macs, "MAC literal(s) in bench_suite.py: %s" % macs
    e_sims = [c for g in su["emulated"].groups for c in g.checks
              if c.id.startswith("sim.")]
    # 32: spec 3's five b1- scenarios (2026-12-08)
    assert len(e_sims) == 32 and all("--time-scale 1 " in _argv(c) + " "
                                     for c in e_sims), "32 sims at 1x"
    assert [c.id for c in e_sims][-5:] == ["sim." + s for s in
                                           B.B1_SCENARIOS], e_sims[-5:]


def test_interposer_images():
    """Port step 2a: the bridge, witness and truck images are ESP-IDF
    builds, flashed as their flasher_args.json gives them -- bootloader,
    partition table, the build's own otadata and the app -- each file's md5
    pinned, and identified by the app's own descriptor: expect is its ELF
    hash's first four bytes (spec 8.2), and a folder whose app is not
    interposer_<variant> at images_src on ESP-IDF v5.4.2, or whose
    flasher_args.json is not the X2's four files, is refused when the suite
    is built."""
    import hashlib
    s, su = _all()
    for v, sha in IMG_SHA.items():
        im = su["bench"].images[v]
        d = os.path.join(s["images_dir"], IMG_SRC, v)
        # s3probe (T19's image) owns no bus at boot: identified by its
        # @HELLO, as read_hello gives it (2026-11-27)
        want = "s3probe:" + sha if v == "s3probe" else sha[:8]
        assert im.expect == want, (v, im.expect)
        if v == "s3probe":
            g = [g for g in su["bench"].groups if g.name == "b-s3probe"][0]
            argv = g.checks[0].argv
            assert g.image_list == ["s3probe"] and \
                argv[argv.index("--elf-sha256") + 1] == sha, (g.image, argv)
        files = im.params["files"]
        # shared/boards B10: the build's own bootloader is not loaded
        assert [o for o, _p in files] == ["0x8000", "0xe000", "0x10000"], files
        assert im.params["board"] == "x2", im.params
        assert dict(files)["0xe000"] == os.path.join(d, "ota_data_initial.bin")
        assert dict(files)["0x10000"] == os.path.join(
            d, "interposer_%s.bin" % v), files
        for _o, p in files:
            with open(p, "rb") as f:
                assert im.params["md5"][p] == hashlib.md5(f.read()).hexdigest()
        assert "interposer_%s" % v in im.note and "v5.4.2" in im.note, im.note
    images = os.path.join(TMP, "img-refusals")
    scratch_dir.remove(images)
    t = dict(s, images_dir=images)
    sha = IMG_SHA["bridge"]
    no_ota = {"0x0": "bootloader/bootloader.bin",
              "0x10000": "interposer_bridge.bin",
              "0x8000": "partition_table/partition-table.bin"}
    swapped = {"0x0": "interposer_bridge.bin",
               "0x10000": "bootloader/bootloader.bin",
               "0x8000": "partition_table/partition-table.bin",
               "0xe000": "ota_data_initial.bin"}
    extra = {"0x0": "bootloader/bootloader.bin",
             "0x10000": "interposer_bridge.bin",
             "0x8000": "partition_table/partition-table.bin",
             "0xe000": "ota_data_initial.bin",
             "0x9000": "nvs.bin"}
    # a build with no file at 0x0: accepted, the same three files loaded
    scratch_dir.remove(images)
    d = _idf_build(images, "bridge", sha, flash_files={
        "0x10000": "interposer_bridge.bin",
        "0x8000": "partition_table/partition-table.bin",
        "0xe000": "ota_data_initial.bin"})
    im = B._interposer_image("bridge", t)
    assert [o for o, _p in im.params["files"]] == ["0x8000", "0xe000", "0x10000"], im.params
    for why, kw in (("the witness in the bridge's folder",
                     {"project": "interposer_witness"}),
                    ("another commit's image", {"version": "def5678"}),
                    ("a dirty tree's image", {"version": IMG_SRC + "-dirty"}),
                    ("built with ESP-IDF v5.4.1", {"idf_ver": "v5.4.1"}),
                    ("no otadata", {"flash_files": no_ota}),
                    ("the app not at 0x10000", {"flash_files": swapped}),
                    ("a file at another offset", {"flash_files": extra})):
        scratch_dir.remove(images)
        _idf_build(images, "bridge", sha, **kw)
        try:
            B._interposer_image("bridge", t)
        except (ValueError, KeyError) as e:
            continue
        raise AssertionError("not refused: %s" % why)
    # an app with no descriptor at all
    scratch_dir.remove(images)
    d = _idf_build(images, "bridge", sha)
    with open(os.path.join(d, "interposer_bridge.bin"), "wb") as f:
        f.write(b"\0" * 512)
    try:
        B._interposer_image("bridge", t)
        raise AssertionError("an app with no descriptor not refused")
    except ValueError:
        pass
    scratch_dir.remove(images)


def test_x2_board_bootloader():
    """shared/boards B10 and B11 (user, 2026-12-12; the charge-interposer
    reviewer, 2026-12-13): every X2 image the bench suite loads with the
    core's esptool flasher names the board "x2" and gives no file at 0x0,
    so the pinned core writes shared/boards/x2/bootloader.bin there and
    the runner's start check (Engine.start_boot_check) reads 0x0 against
    it. Judged by the pinned core's own functions: offset_zero, and
    board_bootloader, which finds the board's file for the image's chip."""
    from vtrux_bench.run import flash as F
    s, su = _all()
    ims = {n: im for n, im in su["bench"].images.items() if im.flasher == "esptool"}
    assert {"bridge", "witness", "truck", "s3probe", "c12_bench",
            "vport_bench"} <= set(ims), sorted(ims)
    for n, im in ims.items():
        assert im.board == "x2" and im.params.get("board") == "x2", (n, im.params)
        own = [o for o, _p in im.params["files"] if F.offset_zero(o)]
        assert not own, (n, own)
        assert not [p for _o, p in im.params["files"]
                    if os.path.basename(p) == "bootloader.bin"], (n, im.params["files"])
        boot, why = F.board_bootloader(im.params, im.params["chip"])
        assert why is None, (n, why)
        assert boot["path"] == os.path.join(F.BOARDS_DIR, "x2", "bootloader.bin"), (n, boot)
    # the idf test images: partition table and app only
    for n in ("c12_bench", "vport_bench"):
        assert [o for o, _p in ims[n].params["files"]] == ["0x8000", "0x10000"], \
            (n, ims[n].params["files"])


def _keep_own_boot(variant, settings, **kw):
    """The build's own bootloader loaded at 0x0 again."""
    im = _ORIG["_interposer_image"](variant, settings, **kw)
    d = os.path.dirname(im.params["files"][0][1])
    im.params["files"] = [["0x0", os.path.join(d, "bootloader", "bootloader.bin")]] + \
        im.params["files"]
    return im


def _idf_own_boot(name, settings):
    im = _ORIG["_idf_image"](name, settings)
    d = os.path.dirname(im.params["files"][0][1])
    im.params["files"] = [["0x0", os.path.join(d, "bootloader.bin")]] + im.params["files"]
    return im


def _x2_params_no_board(files, settings, md5=None):
    p = _ORIG["_x2_params"](files, settings, md5)
    p.pop("board")
    return p


LIST_VERSION = "v0.0-12-gabc1234"     # a list build's own version (git describe)


def _list_builds(s, root, **kw):
    """Stand-in build folders of an acceptance list's three builds, and the
    interposer_builds the adapter would hand the suite from their records:
    the record's app sha256 and ELF sha256 (kw: changes to one variant's
    pin, {variant: {key: value}}, or a folder's version, version_<v>)."""
    pins = {}
    for v, sha in IMG_SHA.items():
        d = _idf_build(os.path.join(root, "b-" + v), v, sha,
                       version=kw.get("version_" + v, LIST_VERSION))
        with open(os.path.join(d, "interposer_%s.bin" % v), "rb") as f:
            app_sha = hashlib.sha256(f.read()).hexdigest()
        pins[v] = {"dir": d, "build": "build-" + v, "elf_sha256": sha,
                   "app_sha256": app_sha}
        pins[v].update((kw.get("pins") or {}).get(v) or {})
    # images_src names no folder: the interposer images must not come from
    # images_dir (the two test images still do, from images_dir/idf/)
    return dict(s, interposer_builds=pins, images_src="no-such-src")


def test_list_build_images():
    """ACCEPT-SPEC A9 (the charge-interposer reviewer, 2026-11-04): in an
    acceptance run the bench suite flashes the list's own builds, from
    interposer_builds: each image from its build's folder, expect its ELF
    hash's first four bytes, the note and the run's code info naming the
    build and its ELF sha256, nothing read from images_dir. Refused when
    the suite is built, before the lock: a variant no listed build gives,
    an app whose bytes are not the record's, a descriptor ELF hash not the
    record's, a dirty tree's version."""
    s = _settings()
    root = os.path.join(TMP, "list-builds")
    scratch_dir.remove(root)
    t = _list_builds(s, root)
    su = B.bench(t)
    for v, sha in IMG_SHA.items():
        im = su.images[v]
        d = t["interposer_builds"][v]["dir"]
        want = "s3probe:" + sha if v == "s3probe" else sha[:8]
        assert im.expect == want, (v, im.expect)
        assert dict(im.params["files"])["0x10000"] == os.path.join(
            d, "interposer_%s.bin" % v), im.params["files"]
        assert all(p.startswith(d) for _o, p in im.params["files"]), im.params["files"]
        assert "list build build-%s, ELF sha256 %s" % (v, sha) in im.note, im.note
        assert LIST_VERSION in im.note, im.note
    info = su.code_info({})
    assert info.get("interposer_builds") == {
        v: {"build": "build-" + v, "elf_sha256": sha} for v, sha in IMG_SHA.items()} \
        and "images_src" not in info, info
    other = "f" * 64
    for why, kw in (
            ("no build of the truck", {"drop": "truck"}),
            ("the app's bytes not the record's", {"pins": {"bridge": {"app_sha256": other}}}),
            ("the descriptor's ELF hash not the record's",
             {"pins": {"witness": {"elf_sha256": other}}}),
            ("a dirty tree's version", {"version_truck": LIST_VERSION + "-dirty"})):
        scratch_dir.remove(root)
        u = _list_builds(s, root, **kw)
        if kw.get("drop"):
            del u["interposer_builds"][kw["drop"]]
        try:
            B.bench(u)
        except (ValueError, KeyError) as e:
            if kw.get("drop"):
                assert "truck" in str(e) and "acceptance list" in str(e), e
            continue
        raise AssertionError("not refused: %s" % why)
    scratch_dir.remove(root)


def _image_folder_pins(variant, settings):
    """The pins recomputed from the build folders (what the reviewer ruled
    out): the record's sha256 never reaches the check."""
    import build_lookup
    s = dict(settings)
    if s.get("interposer_builds"):
        pins = {}
        for v, p in s["interposer_builds"].items():
            app = os.path.join(p["dir"], "interposer_%s.bin" % v)
            with open(app, "rb") as f:
                app_sha = hashlib.sha256(f.read()).hexdigest()
            pins[v] = dict(p, app_sha256=app_sha,
                           elf_sha256=build_lookup.app_desc_of_bin(app)["elf_sha256"])
        s["interposer_builds"] = pins
    return _ORIG["_interposer_image"](variant, s)


def _image_any_build(variant, settings):
    """A variant no listed build gives taken from another build's folder."""
    b = settings.get("interposer_builds")
    if b and variant not in b:
        settings = dict(settings, interposer_builds=dict(b, **{variant: next(iter(b.values()))}))
    try:
        return _ORIG["_interposer_image"](variant, settings)
    except ValueError:
        return B.Image(variant, "esptool", board="x2", expect="00000000",
                       params={"files": [], "md5": {}, "chip": B._x2_chip(settings)},
                       note="list build ?")


def _image_images_dir(variant, settings):
    """interposer_builds ignored: the images from images_dir as before."""
    s = dict(settings)
    s.pop("interposer_builds", None)
    return _ORIG["_interposer_image"](variant, s)


def test_idf_log_checks():
    """Spec 8.3 from port step 2a (the charge-interposer reviewer,
    2026-11-04, 2a acceptance (j)): b-bridge and b-witness each run
    bench_flight_silence.py --idf-log on their image (no --pcan: the image's
    own lines pass, only framework log forms fail); b-truck keeps the
    stronger flight-silence, no application byte at all, without --idf-log."""
    _s, su = _all()
    g = {x.name: x for x in su["bench"].groups}

    def argv(group, cid):
        cs = [c for c in g[group].checks if c.id == cid]
        assert len(cs) == 1 and not cs[0].skip, (group, cid, [c.id for c in g[group].checks])
        return [str(a) for a in cs[0].argv]
    for group in ("b-bridge", "b-witness"):
        a = argv(group, "idf-log")
        assert a[0].endswith("bench_drivers/bench_flight_silence.py") and "--idf-log" in a \
            and a[a.index("--port") + 1] == "{serial_port}" and "--pcan" not in a \
            and a[a.index("--out") + 1].startswith("{outdir}"), (group, a)
    t = argv("b-truck", "flight-silence")
    assert "--idf-log" not in t and "--pcan" in t, t


def test_restart_stop_check():
    """mcp2515_port M12 / spec 2.3 (the reviewer's adoption bench checks,
    2026-12-02): with the setting restart_stop_images, b-bridge runs
    bench_restart_stop.py on those images and restores the group's own
    bridge folder (_interposer_dir: the acceptance build's dir, else
    images_dir/images_src/bridge); without it, the check is a skip naming
    the spec item."""
    s = _settings()
    g = {x.name: x for x in B.bench(s).groups}
    cs = [c for c in g["b-bridge"].checks if c.id == "restart-stop"]
    assert len(cs) == 1 and cs[0].skip and "M12" in cs[0].skip, cs
    s2 = dict(s, restart_stop_images="/fixtures")
    g2 = {x.name: x for x in B.bench(s2).groups}
    cs = [c for c in g2["b-bridge"].checks if c.id == "restart-stop"]
    assert len(cs) == 1 and not cs[0].skip, cs
    a = [str(x) for x in cs[0].argv]
    assert a[0].endswith("bench_drivers/bench_restart_stop.py") and a[1] == "run" \
        and a[a.index("--images") + 1] == "{restart_stop_images}" \
        and a[a.index("--port") + 1] == "{serial_port}" \
        and a[a.index("--out") + 1].startswith("{outdir}"), a
    assert a[a.index("--restore") + 1] == B._interposer_dir("bridge", s2), a
    pin = (s2.get("interposer_builds") or {}).get("bridge")
    want = pin["dir"] if pin else os.path.join(s2["images_dir"], s2["images_src"], "bridge")
    assert B._interposer_dir("bridge", s2) == want, (B._interposer_dir("bridge", s2), want)
    assert B._interposer_dir("bridge", {"interposer_builds": {"bridge": {"dir": "/b"}},
                                        "images_dir": "/i", "images_src": "x"}) == "/b"
    assert B._interposer_dir("bridge", {"images_dir": "/i", "images_src": "x"}) == \
        os.path.join("/i", "x", "bridge")
    assert B._interposer_dir("bridge", {}) is None
    # veh-restart-stop (spec 2.3's restart rule, the vehicle side; the
    # reviewer's item 4, 2026-12-02): the same setting and restore, its own
    # driver and folder
    cs = [c for c in g["b-bridge"].checks if c.id == "veh-restart-stop"]
    assert len(cs) == 1 and cs[0].skip and "2.3 (restart" in cs[0].skip, cs
    cs = [c for c in g2["b-bridge"].checks if c.id == "veh-restart-stop"]
    assert len(cs) == 1 and not cs[0].skip, cs
    v = [str(x) for x in cs[0].argv]
    assert v[0].endswith("bench_drivers/bench_veh_restart_stop.py") and v[1] == "run" \
        and v[v.index("--images") + 1] == "{restart_stop_images}" \
        and v[v.index("--port") + 1] == "{serial_port}" \
        and v[v.index("--out") + 1] == "{outdir}/veh_restart_stop" \
        and v[v.index("--restore") + 1] == B._interposer_dir("bridge", s2), v
    ids = [c.id for c in g2["b-bridge"].checks]
    assert ids.index("veh-restart-stop") == ids.index("restart-stop") + 1, ids


def test_loop_pass_check():
    """Spec 2.3's watchdog time T (the reviewer, 2026-12-02; spec 12 "2.3
    (watchdog)"): with the setting looptime_image, b-bridge runs
    bench_loop_pass.py on that folder, restores the group's own bridge
    folder and is judged as a recording (a VALIDATION measurement: rc 0
    recorded, 3 VOID); without it, the check is a skip naming the spec
    item."""
    s = _settings()
    g = {x.name: x for x in B.bench(s).groups}
    cs = [c for c in g["b-bridge"].checks if c.id == "loop-pass"]
    assert len(cs) == 1 and cs[0].skip and "watchdog T" in cs[0].skip, cs
    s2 = dict(s, looptime_image="/looptime")
    g2 = {x.name: x for x in B.bench(s2).groups}
    cs = [c for c in g2["b-bridge"].checks if c.id == "loop-pass"]
    assert len(cs) == 1 and not cs[0].skip, cs
    a = [str(x) for x in cs[0].argv]
    assert a[0].endswith("bench_drivers/bench_loop_pass.py") and a[1] == "run" \
        and a[a.index("--image") + 1] == "{looptime_image}" \
        and a[a.index("--restore") + 1] == B._interposer_dir("bridge", s2) \
        and a[a.index("--port") + 1] == "{serial_port}" \
        and a[a.index("--out") + 1] == "{outdir}/loop_pass" \
        and "--no-flash" not in a, a
    assert cs[0].judge is B.recorded_judge, cs[0].judge


def test_watchdog_check():
    """Spec 9 "Bridge watchdog" (the reviewer's item B, check form
    2026-12-05): with the setting looptime_image, b-bridge runs
    bench_watchdog.py on that folder right after loop-pass, restores the
    group's own bridge folder and is judged as a pass/fail check (rc 0
    PASS, 1 FAIL, 3 VOID); without it, the check is a skip naming the spec
    item."""
    s = _settings()
    g = {x.name: x for x in B.bench(s).groups}
    cs = [c for c in g["b-bridge"].checks if c.id == "watchdog"]
    assert len(cs) == 1 and cs[0].skip and "Bridge watchdog" in cs[0].skip, cs
    s2 = dict(s, looptime_image="/looptime")
    g2 = {x.name: x for x in B.bench(s2).groups}
    cs = [c for c in g2["b-bridge"].checks if c.id == "watchdog"]
    assert len(cs) == 1 and not cs[0].skip, cs
    a = [str(x) for x in cs[0].argv]
    assert a[0].endswith("bench_drivers/bench_watchdog.py") and a[1] == "run" \
        and a[a.index("--image") + 1] == "{looptime_image}" \
        and a[a.index("--restore") + 1] == B._interposer_dir("bridge", s2) \
        and a[a.index("--port") + 1] == "{serial_port}" \
        and a[a.index("--out") + 1] == "{outdir}/watchdog" \
        and "--cycles" not in a, a
    assert cs[0].judge is B.script_judge, cs[0].judge
    ids = [c.id for c in g2["b-bridge"].checks]
    assert ids.index("watchdog") == ids.index("loop-pass") + 1, ids


def test_boot_reset_checks():
    """Spec 9, core dumps (tracker I, the reviewer, 2026-11-18): each image
    the suite loads from the product, bridge, witness and truck, runs
    bench_boot_reset.py's chip resets 0x15 on its own port, BOOT_RESETS of
    them; the bridge and witness must print spec 8.3's banner after each,
    the truck (no line of its own, spec 8.3) is given none."""
    _s, su = _all()
    g = {x.name: x for x in su["bench"].groups}
    assert B.BOOT_RESETS >= 50, B.BOOT_RESETS
    for group in ("b-bridge", "b-witness", "b-truck"):
        cs = [c for c in g[group].checks if c.id == "boot-reset-0x15"]
        assert len(cs) == 1 and not cs[0].skip, (group, [c.id for c in g[group].checks])
        a = [str(x) for x in cs[0].argv]
        assert a[0].endswith("bench_drivers/bench_boot_reset.py"), a
        assert a[a.index("--port") + 1] == "{serial_port}", a
        assert a[a.index("--resets") + 1] == str(B.BOOT_RESETS), a
        assert a[a.index("--out") + 1].startswith("{outdir}"), a
        if group == "b-truck":
            assert "--app-line" not in a, a
        else:
            assert a[a.index("--app-line") + 1] == "Vtrux charge interposer", a
        assert cs[0].judge is B.script_judge, (group, cs[0].judge)
    others = [(x.name, c.id) for x in su["bench"].groups for c in x.checks
              if c.id == "boot-reset-0x15" and x.name not in ("b-bridge", "b-witness", "b-truck")]
    assert not others, others


def _drop_truck_boot_reset(s):
    for g in s.groups:
        if g.name == "b-truck":
            g.checks = [c for c in g.checks if c.id != "boot-reset-0x15"]


def _boot_reset_no_app_line(s):
    for g in s.groups:
        for c in g.checks:
            if g.name == "b-bridge" and c.id == "boot-reset-0x15":
                a = list(c.argv)
                i = a.index("--app-line")
                c.argv = a[:i] + a[i + 2:]


def _boot_reset_truck_app_line(s):
    for g in s.groups:
        for c in g.checks:
            if g.name == "b-truck" and c.id == "boot-reset-0x15":
                c.argv = list(c.argv) + ["--app-line", "Vtrux charge interposer"]


def _boot_reset_recorded(s):
    for g in s.groups:
        for c in g.checks:
            if c.id == "boot-reset-0x15":
                c.judge = B.recorded_judge


def _drop_witness_idf_log(s):
    for g in s.groups:
        if g.name == "b-witness":
            g.checks = [c for c in g.checks if c.id != "idf-log"]


def _idf_log_flag_dropped(s):
    for g in s.groups:
        for c in g.checks:
            if c.id == "idf-log":
                c.argv = [a for a in c.argv if a != "--idf-log"]


def _truck_idf_log(s):
    for g in s.groups:
        for c in g.checks:
            if g.name == "b-truck" and c.id == "flight-silence":
                c.argv = list(c.argv) + ["--idf-log"]


def _image_never_refuses(variant, settings):
    try:
        return _ORIG["_interposer_image"](variant, settings)
    except (ValueError, KeyError):
        return B.Image(variant, "esptool", board="x2", expect="00000000",
                       params={"files": [], "md5": {},
                               "chip": B._x2_chip(settings)})


def _image_name_expect(variant, settings):
    """expect taken from the file name, not the bytes."""
    im = _ORIG["_interposer_image"](variant, settings)
    im.expect = variant[:8]
    return im


def _branch_shared_bench(s):
    """The shared/bench tests pointed at a copy beside this clone's
    charge-interposer/ (the pre-2a layout), not the pinned checkout."""
    for g in s.groups:
        for c in g.checks:
            a = [str(x) for x in c.argv]
            if a and "/shared/bench/tests/" in a[0].replace("\\", "/"):
                c.argv = ["{interposer_code}/../shared/bench/tests/" +
                          os.path.basename(a[0])] + a[1:]


def _unretire_build_check(s):
    """build-check given back an argv after its 2a retirement."""
    for g in s.groups:
        for c in g.checks:
            if c.id == "build-check":
                c.skip = None
                c.argv = ["firmware/test/build_check.py"]


def test_canchg_mode_hooks():
    """The bench suite's hooks set canchg's mode (canchg_mode.py; tester,
    2026-11-12, the reviewer's canchg-mode batch): on the X2, on_start runs
    canchg_mode.start and on_end canchg_mode.end, once each (canchg by its
    role, nothing from the settings: SPEC section 8, 2026-11-18); on any
    other board, such as the WiCAN, neither runs. The emulated and harness
    suites have no hooks. canchg_mode_test.py tests the steps themselves,
    and the end step running whatever the wrapped hook returned or raised.
    The X2's WiCAN-off steps run on stand-ins (_off_stubs)."""
    s = _settings()
    want = {}
    b = B.bench(s)
    d = os.path.join(TMP, "canchg_hooks")
    scratch_dir.remove(d)
    os.makedirs(d)
    calls = []
    keep = _canchg_stubs(calls)
    okeep = _off_stubs([], d)
    try:
        out = b.on_start("x2", b.images["bridge"], None, d)
        chg = [c for c in calls if c[0] != "canx2"]     # canx2's: test_canx2_slcan_hooks
        assert out["ok"] is True and chg == [("start", want)], (out, calls)
        out = b.on_end("x2", b.images["bridge"], None, d)
        chg = [c for c in calls if c[0] != "canx2"]
        assert out["ok"] is True and chg == [("start", want), ("end", want)], (out, calls)
        for hook in (b.on_start, b.on_end):
            hook("wican", None, None, d)
        assert len([c for c in calls if c[0] != "canx2"]) == 2, calls
    finally:
        _off_restore(okeep)
        _canchg_restore(keep)
    for su in (B.emulated(s), B.harness(s)):
        assert su.on_start is None and su.on_end is None, (su.name, su.on_start, su.on_end)


def test_canx2_slcan_hooks():
    """The bench suite's X2 start hook detaches canx2 from the kernel's
    SLCAN first (canx2_slcan.py; tester, 2026-11-13, the reviewer's
    run-start batch): on the X2, on_start runs canx2_slcan.start once,
    before canchg's start step (and so before the WiCAN-off steps given and
    before the runner identifies or flashes the X2); its failure makes the
    X2's start hook fail at once, with nothing more of it run (no canchg
    step), which stops the bench; on_end runs no canx2 step
    (nothing put back); on any other board, such as the WiCAN, neither
    hook runs it. canx2_slcan_test.py tests the step itself."""
    s = _settings()
    b = B.bench(s)
    d = os.path.join(TMP, "canx2_hooks")
    scratch_dir.remove(d)
    os.makedirs(d)
    calls = []
    keep = _canchg_stubs(calls)
    okeep = _off_stubs([], d)
    try:
        out = b.on_start("x2", b.images["bridge"], None, d)
        steps = [c[0] for c in calls]
        assert out["ok"] is True and steps == ["canx2", "start"], (out, steps)
        assert "canx2 stub" in out["detail"], out
        b.on_end("x2", b.images["bridge"], None, d)
        assert [c[0] for c in calls] == ["canx2", "start", "end"], calls
        for hook in (b.on_start, b.on_end):
            hook("wican", None, None, d)
        assert [c[0] for c in calls].count("canx2") == 1, calls

        def failed(logdir, platform=None):
            calls.append(("canx2", {}))
            return dict(ok=False, detail="canx2 failed stub", found={})
        B.canx2_slcan.start = failed
        n = len(calls)
        out = b.on_start("x2", b.images["bridge"], None, d)
        assert out["ok"] is False and "canx2 failed stub" in out["detail"] and \
            "was not run" in out["detail"], out
        # nothing more of the X2's start hook runs (the reviewer, 2026-11-13)
        assert [c[0] for c in calls[n:]] == ["canx2"], calls[n:]
    finally:
        _off_restore(okeep)
        _canchg_restore(keep)


class _OffBus:
    """wican_off's stand-in PCAN: gives msgs, records its open in calls."""
    def __init__(self, msgs):
        self.msgs = list(msgs)

    def recv(self, timeout=None):
        return self.msgs.pop(0) if self.msgs else None

    def shutdown(self):
        pass


def _off_stubs(calls, root, wican_usb=False, msgs=(), supply=None):
    """wican_off's sysfs and PCAN pointed at a made-up tree under root (the
    WiCAN's USB device in it if wican_usb) and a stand-in PCAN giving msgs;
    each PCAN open recorded in calls as ("listen", {}). -> what to put
    back with _off_restore."""
    import wican_off_test as OT
    W = B.wican_off
    keep = (W.SYSFS, W.OPENER, W.LISTEN_S, W.CLIENT)
    W.SYSFS = OT.tree(os.path.join(root, "sys"), wican=wican_usb)
    W.LISTEN_S = 0.02

    def opener():
        calls.append(("listen", {}))
        return _OffBus([OT.Msg(i) for i in msgs])
    W.OPENER = opener
    # the supply read through a stand-in client (wican_off_test.FakeClient)
    W.CLIENT = OT.fake_client(supply or OT.READ_OFF, calls)
    return keep


def _off_restore(keep):
    (B.wican_off.SYSFS, B.wican_off.OPENER, B.wican_off.LISTEN_S,
     B.wican_off.CLIENT) = keep


def test_wican_off_run():
    """The WiCAN off between checks (wican_off.py; spec 9, "The WiCAN during
    interposer bench runs", user 2026-12-04, changed 2026-12-06): every
    bench group that holds the lock carries the X2 alone, the images and
    idle-safe images are the X2's alone and there is no flasher of the
    suite's own, every --wican-state is wican_off.STATE_TEXT, and the
    record's code names no WiCAN mode and no supply. The X2's start hook
    runs canx2's and canchg's steps and then the WiCAN-off checks (one
    supply read at the settings' socket, one listen), and is ok with the
    WiCAN off USB and silent and the supply off; the end hook runs the
    checks before canchg's end step. The WiCAN heard on the vehicle
    segment, or the supply read on, fails the start hook (the runner then
    stops the bench), and the WiCAN on USB fails the end hook (RELEASE NOT
    CONFIRMED). Settings that name wican_mode or wican_state, whatever the
    value, or have no USB IDs for the WiCAN, refuse the suite.
    wican_off_test.py tests the checks themselves."""
    W = B.wican_off
    s = _settings()
    b = B.bench(s)
    locked = [g for g in b.groups if g.needs_lock]
    assert [g.name for g in locked] == ["b-bridge", "b-witness", "b-prerule", "b-truck",
                                        "b-c12", "b-vport", "b-s3probe", "w-jammer",
                                        "b-busoff"], \
        [g.name for g in locked]
    for g in locked:
        assert [b.images[x].board for x in g.image_list] == ["x2"], \
            (g.name, g.image_list)
    assert {im.board for im in b.images.values()} == {"x2"}, \
        sorted((n, im.board) for n, im in b.images.items())
    assert set(b.idle_safe_images) == {"x2"}, b.idle_safe_images
    assert not b.flashers, sorted(b.flashers)
    states = [c.argv[c.argv.index("--wican-state") + 1]
              for g in b.groups for c in g.checks if "--wican-state" in c.argv]
    assert len(states) >= 10 and set(states) == {W.STATE_TEXT}, set(states)
    assert not any("{wican_state}" in str(a) for g in b.groups for c in g.checks
                   for a in c.argv), "a {wican_state} left in the suite"
    info = b.code_info(None)
    assert "wican_mode" not in info and "supply" not in info, info
    # a fresh folder each time: the can-fail runs this test once per mutant
    # in one TMP, and a made-up sysfs tree left from the last run must not
    # be what fails it
    d = os.path.join(TMP, "wican_off_hooks")
    scratch_dir.remove(d)
    os.makedirs(d)
    import wican_off_test as OT
    calls = []
    keep = _canchg_stubs(calls)
    okeep = _off_stubs(calls, os.path.join(d, "quiet"), msgs=[0x7F4])
    try:
        out = b.on_start("x2", b.images["bridge"], None, d)
        assert [c[0] for c in calls] == \
            ["canx2", "start", "client", "live_read", "listen"], (out, calls)
        assert out["ok"] is True and calls[2] == ("client", OT.SOCKET), (out, calls)
        assert "WiCAN off between checks (spec 9" in out["detail"] and \
            W.PROVES in out["detail"] and "supply: off, read by this step " \
            "through the supply service" in out["detail"], out
        out = b.on_end("x2", b.images["bridge"], None, d)
        assert out["ok"] is True and [c[0] for c in calls][5:] == \
            ["client", "live_read", "listen", "end"], (out, calls)
        # the image the w-jammer checks left on the WiCAN (test_wjam_checks)
        assert "WiCAN image: no w-jammer check loaded" in out["detail"], out
        _off_restore(okeep)
        okeep = _off_stubs(calls, os.path.join(d, "heard"), msgs=[0x7F4, 0x7F1])
        out = b.on_start("x2", b.images["bridge"], None, d)
        assert out["ok"] is False and "WICAN HEARD" in out["detail"], out
        _off_restore(okeep)
        okeep = _off_stubs(calls, os.path.join(d, "onusb"), wican_usb=True)
        out = b.on_end("x2", b.images["bridge"], None, d)
        assert out["ok"] is False and "WICAN ON USB" in out["detail"], out
        _off_restore(okeep)
        okeep = _off_stubs(calls, os.path.join(d, "supplyon"), supply=OT.READ_ON)
        out = b.on_start("x2", b.images["bridge"], None, d)
        assert out["ok"] is False and "SUPPLY NOT OFF" in out["detail"], out
    finally:
        _off_restore(okeep)
        _canchg_restore(keep)
    for bad in ({"wican_mode": "off"}, {"wican_mode": "usb"},
                {"wican_mode": "hold"}, {"wican_state": "mode 0, 12 V only"}):
        try:
            B.bench(dict(s, **bad))
        except W.WicanSettingsError as e:
            assert list(bad)[0] in str(e) and "retired" in str(e), str(e)
            continue
        raise AssertionError("suite built with %r" % (bad,))
    try:
        B.bench({k: v for k, v in s.items() if k != "wican_esptool_device"})
    except W.WicanSettingsError:
        pass
    else:
        raise AssertionError("suite built with no USB IDs for the WiCAN")
    # the WiCAN the bench carries (spec 9, user, 2026-12-10): none, or an
    # unknown one, refuses the suite; the Pro builds it (it takes the OBD's
    # steps, user, 2026-12-11)
    B.bench(dict(s, wican_board="wican_pro"))
    for tag, bad in (("noboard", {k: v for k, v in s.items() if k != "wican_board"}),
                     ("unknown", dict(s, wican_board="wican_v4"))):
        try:
            B.bench(bad)
        except W.WicanSettingsError as e:
            assert "wican_board" in str(e), (tag, str(e))
            continue
        raise AssertionError("suite built with %s" % tag)


def test_supply_plan():
    """The bench supply (shared/bench supply_run.py, DEVICES-SPEC K8; spec
    9, "The WiCAN during interposer bench runs", 2026-12-06): the bench
    suite's Suite.supply is supply_plan, a callable of the settings, which
    gives SupplyPlan(off=True) and refuses settings that name wican_mode or
    wican_state. WICAN_SUPPLY, the Check.supply of a check that needs the
    WiCAN powered, is CaseOn(12.0, 0.2), spec 9's 12 V and 0.2 A, with no
    problem of its own on a check of a group that holds the lock. Without
    the w-jammer settings no check of any suite is a CaseOn check (the
    w-jammer checks are, test_wjam_checks), and none cycles the supply
    (every Check.supply is "keep"); the emulated and harness suites name no
    supply. Through the pinned core's supply_run.resolve: settings naming
    the service give the off plan; a bench check given WICAN_SUPPLY still
    resolves, and one given "cycle" is refused (an off run); a plan with no
    service named is refused before the take, and so is a retired key."""
    from vtrux_bench.run import supply_run as SR
    from vtrux_bench.run.model import (CaseOn, SupplyPlan, SuiteError,
                                       check_supply_problems)
    s = _settings()
    assert B.supply_plan(s) == SupplyPlan(off=True), B.supply_plan(s)
    for bad in ({"wican_mode": "off"}, {"wican_state": "x"}):
        try:
            B.supply_plan(dict(s, **bad))
        except B.wican_off.WicanSettingsError:
            continue
        raise AssertionError("supply_plan took %r" % (bad,))
    assert B.WICAN_SUPPLY == CaseOn(12.0, 0.2), B.WICAN_SUPPLY
    assert check_supply_problems(B.WICAN_SUPPLY, True) == [], \
        check_supply_problems(B.WICAN_SUPPLY, True)
    su = {"bench": B.bench(s), "emulated": B.emulated(s),
          "harness": B.harness(s)}
    assert su["bench"].supply is B.supply_plan, su["bench"].supply
    assert su["emulated"].supply is None and su["harness"].supply is None
    for name, suite in su.items():
        for g in suite.groups:
            for c in g.checks:
                assert c.supply == "keep", (name, g.name, c.id, c.supply)
    st = dict(s, supply={"socket": "/run/x/supply.sock"})
    cfg, plan = SR.resolve(B.bench(st), st)
    assert cfg == {"socket": "/run/x/supply.sock"} and \
        plan == SupplyPlan(off=True), (cfg, plan)
    for value, ok in ((B.WICAN_SUPPLY, True), ("cycle", False)):
        b = B.bench(st)
        g = next(x for x in b.groups if x.needs_lock)
        g.checks[0].supply = value
        try:
            SR.resolve(b, st)
        except SuiteError as e:
            assert not ok and "in an off run" in str(e), (value, str(e))
            continue
        assert ok, "a bench check with supply %r resolved in an off run" % (value,)
    try:
        SR.resolve(su["bench"], {k: v for k, v in s.items() if k != "supply"})
    except SuiteError as e:
        assert "the settings name no bench supply" in str(e), str(e)
    else:
        raise AssertionError("a supply plan with no service named was taken")
    try:
        SR.resolve(su["bench"], dict(st, wican_mode="off"))
    except B.wican_off.WicanSettingsError:
        pass
    else:
        raise AssertionError("resolve took settings with wican_mode")


# a made-up Innomaker serial (24 hex digits, the real ones' shape)
CHG_DEV = {"vid": "1D50", "pid": "606f", "serial": "00CC00DD5555666677778888"}
# what names an adapter by its identity rather than its role (shared/bench
# SPEC section 8, 2026-11-18): a PCAN channel, a settings key that held one,
# canchg's serial and the variable it was passed in until then
_IDENTITY = re.compile(r"PCAN_USBBUS|pcan_channel|--pcan-channel|canchg_device|"
                       r"VTRUX_CANCHG_DEVICE|" + CHG_DEV["serial"], re.I)


def test_adapters_by_role():
    """Every bench adapter by its canctl role (shared/bench SPEC section 8,
    2026-11-18; adapter_roles.py): with the old pcan_channel and
    canchg_device still in the settings, as madhouse's file has them, no
    check of any suite names a PCAN channel, a settings key or variable
    that carried an adapter's identity, or canchg's serial, in its argv,
    env or cwd; the scenario checks that drive the board name the
    charger's Innomaker as role canchg (--charger-channel canchg) and the
    diag witness as role pcanfd; keepalive-probe passes no PCAN channel."""
    s = _settings()
    s["canchg_device"] = dict(CHG_DEV)
    s["pcan_channel"] = "PCAN_USBBUS1"
    for name, f in (("bench", B.bench), ("emulated", B.emulated), ("harness", B.harness)):
        su = f(s)
        checks = [c for g in su.groups for c in g.checks]
        bad = [(c.id, x) for c in checks
               for x in list(c.argv) + ["%s=%s" % kv for kv in (c.env or {}).items()]
               + [c.cwd or ""] if _IDENTITY.search(str(x))]
        assert not bad, (name, bad)
    checks = [c for g in B.bench(s).groups for c in g.checks]
    board = [c for c in checks if "--external-interposer" in c.argv]
    assert len(board) >= 5, [c.id for c in board]
    for c in board:
        a = c.argv
        assert a[a.index("--charger-transport") + 1] == "gs_usb" and \
            a[a.index("--charger-channel") + 1] == "canchg", (c.id, a)
        assert a[a.index("--vehicle-channel") + 1] == "kvaser", (c.id, a)
        assert a[a.index("--diag-witness") + 1] == "pcanfd", (c.id, a)
    ka = [c for c in checks if c.id == "keepalive-probe"]
    assert len(ka) == 1 and ka[0].argv[-2:] == ["--port", "{serial_port}"], \
        [c.argv for c in ka]


# case-sensitive: powerup-round-com3's "--mode com3" names a mode, not a port
_HARD_PORT = re.compile(r"^(COM\d+|/dev/(tty|serial/)\S*)$")


def test_x2_port_from_settings():
    """The X2's port is the settings' serial_port for every bench check (the
    charge-interposer reviewer's follow-on to the adapter roles,
    2026-11-18: reset_check.py had COM3 in its code): reset-check passes
    --port {serial_port}, every --port a check passes is {serial_port}, and
    no check's argv names a port itself (COMn, /dev/tty*, /dev/serial/*)."""
    s, su = _all()
    checks = [c for g in su["bench"].groups for c in g.checks if not c.skip]
    rc = [c for c in checks if c.id == "reset-check"]
    assert len(rc) == 1, [c.id for c in checks]
    a = [str(x) for x in rc[0].argv]
    assert a[0].endswith("bench_drivers/reset_check.py"), a
    assert "--port" in a and a[a.index("--port") + 1] == "{serial_port}", a
    assert a[a.index("--serial-log") + 1].startswith("{outdir}"), a
    for c in checks:
        a = [str(x) for x in c.argv]
        ports = [a[i + 1] for i, x in enumerate(a[:-1]) if x == "--port"]
        assert all(p == "{serial_port}" for p in ports), (c.id, ports)
        hard = [x for x in a if _HARD_PORT.match(x)]
        assert not hard, (c.id, hard)


def test_reset_check_verdict():
    """reset-check FAILs when the reset is not proven (a harness defect, the
    charge-interposer reviewer, 2026-11-19: reset_check.py exited 0 on
    RESET PROVEN: NO, so script_judge read it PASS): it is judged by its
    exit code, script_judge, and reset_check.py's NO output with rc 1 reads
    FAIL, its YES output with rc 0 PASS."""
    _s, su = _all()
    rc = [c for g in su["bench"].groups for c in g.checks if c.id == "reset-check"]
    assert len(rc) == 1 and not rc[0].skip, [c.id for c in rc]
    assert rc[0].judge is B.script_judge, rc[0].judge
    no = ("RESET PROVEN: NO (boot line yes; uptime 1 -> 0; serial never lost)\n"
          "FAIL  the reset not proven (RESET PROVEN: NO)\n")
    yes = "RESET PROVEN: YES (boot line yes; uptime 2 -> 0; serial never lost)\n"
    assert _v(rc[0].judge(_run(no, 1, "reset-check"))) == [Verdict.FAIL]
    assert _v(rc[0].judge(_run(yes, 0, "reset-check"))) == [Verdict.PASS]


def test_esptool_env():
    """bench_mcp_reset's esptool is the core flasher's (tester, 2026-11-12;
    the reviewer, 2026-11-11): the settings' esptool.argv reaches every
    bench check as VTRUX_ESPTOOL_ARGV, the JSON of the list, which survives
    the runner's formatting and the driver reads back as the same list;
    without it no check carries it; a malformed argv is refused."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "bench_mcp_reset", os.path.join(HERE, "bench_drivers", "bench_mcp_reset.py"))
    mr = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mr)
    argv = ["/opt/idf/python_env/bin/python", "-m", "esptool"]
    s = _settings()
    s["esptool"] = {"argv": list(argv), "baud": 921600}
    b = B.bench(s)
    vals = {c.env.get(B.ESPTOOL_ENV) for g in b.groups for c in g.checks}
    assert len(vals) == 1, vals
    from vtrux_bench.run.engine import fmt
    v = fmt(vals.pop(), {})
    assert mr.esptool_argv({mr.ESPTOOL_ENV: v}, "posix") == argv, v
    assert B.ESPTOOL_ENV == mr.ESPTOOL_ENV
    s2 = _settings()
    assert not [c.id for g in B.bench(s2).groups for c in g.checks
                if B.ESPTOOL_ENV in c.env]
    for bad in ("python -m esptool", [], ["python", ""], ["python", 3], ["{x}/python"]):
        s2["esptool"] = {"argv": bad}
        try:
            B.esptool_env(s2)
        except ValueError:
            continue
        raise AssertionError("esptool.argv %r not refused" % (bad,))


def test_idle_safe():
    """shared/bench 2026.11.11.2 (user, 2026-11-11: no end restore): the
    bench suite names no standing image; exactly witness, c12_bench and
    vport_bench are marked not safe to leave idle (X2_IDLE_UNSAFE), the
    bridge and truck images are idle-safe, and the X2's idle-safe
    image is the bridge (spec 2.3; X2_IDLE_SAFE). The emulated and harness
    suites have no images to mark."""
    s, su = _all()
    b = su["bench"]
    assert b.standing_image is None and b.standing_images is None, \
        (b.standing_image, b.standing_images)
    unsafe = {n for n, im in b.images.items() if not im.idle_safe}
    assert unsafe == {"witness", "c12_bench", "vport_bench", "s3probe"} \
        == set(B.X2_IDLE_UNSAFE), unsafe
    assert b.idle_safe_images == {"x2": "bridge"}, b.idle_safe_images
    for n in ("bridge", "truck"):
        assert b.images[n].idle_safe, n
    validate(b, s, builtin_flashers=("esptool",))
    for k in ("emulated", "harness"):
        assert not su[k].images and not su[k].idle_safe_images, k


def test_mutant_wiring():
    """The corrupt-pin check uses its judge; every other mutant script
    the exit-code judge."""
    s, su = _all()
    mut = {c.id: c for g in su["harness"].groups if g.name == "m-mutants"
           for c in g.checks}
    assert mut["monitor-6h-diff-corrupt-pin"].judge is B.corrupt_pin_judge
    assert all(c.judge is B.script_judge for k, c in mut.items()
               if k != "monitor-6h-diff-corrupt-pin")


# The two HELLO? replies the bridge image gave in the 00:30 trial
# (runs/charge-interposer_20261018T003009_7077/_bench/b-bridge/).
REPLY_DIAG = ("=0 ovf=0 txf=0 silent=0 fw=9 schema=4\ndiag st=PASSTHROUGH "
              "trip=0 flags=0xc0 ilim=- vmax=0 chgmax=0 soc=0.0 evap=0 chg=0 "
              "mod=0 synth=0 ovf=0 txf=0 silent=0 fw=9 schema=4\n")
# The same reply from a schema 5 image (spec 8.3, user 2026-11-23): the
# diag line's tail is build=<8 hex> schema=5
REPLY_DIAG5 = REPLY_DIAG.replace("fw=9 schema=4", "build=7f197bfd schema=5")
# Its tail alone, the start of a reply cut mid-line
TAIL_DIAG5 = "=0 ovf=0 txf=0 silent=0 build=7f197bfd schema=5\n"
REPLY_LOSS = (" boot=61522us switch=300/300us(last/max) drained=0\n  LOSS "
              "veh(rx=0 tx=0 err=184 off=0 peak=0) chg(rx=0 tx=0 err=0 off=0 "
              "ring=0/0) bridge=0 emit=0\n       bridged frames that missed "
              "the vehicle: 0 (clears bridge_ok for that interval)\n")


def serial_build_cases(I):
    """bench_identify.serial_build_check (spec 8.3, schema 5): the boot's
    serial build= is its 0x7F7 build id."""
    line5 = REPLY_DIAG5.splitlines()[1] + "\n"
    line4 = REPLY_DIAG.splitlines()[1] + "\n"
    good = "7f197bfd"
    for label, ids, schemas, serial, mismatch in (
            ("schema 5, build= the 0x7F7 id", [good], [5], line5 * 3, False),
            ("schema 5, one build= not the 0x7F7 id", [good], [5],
             line5 + line5.replace(good, "deadbeef"), True),
            ("schema 5 frames, serial diag lines without build=", [good], [5],
             line4 * 2, True),
            ("schema 4 frames and serial (an older image)", [good], [4],
             line4 * 2, False),
            ("no serial diag line (the truck image)", [good], [5], "", False),
            ("a diag line cut before its end is not read", [good], [5],
             line5 + line5.replace(good, "deadbeef")[:-5] + "\n", False),
            ("a diag line spliced onto another line is not read", [good], [5],
             line5 + "       charger tx: abandon" + line5.replace(good, "deadbeef"),
             False)):
        sids, why = I.serial_build_check(ids, schemas, serial)
        assert why.startswith("MISMATCH") == mismatch, (label, sids, why)


def test_identify():
    """bench_identify: the product's serial lines are recognised on any
    line, and a product image is never sent the SLCAN probe."""
    I = B.bench_identify
    for name, text in (("diag reply", REPLY_DIAG), ("loss reply", REPLY_LOSS),
                       ("diag line not first", "x\ndiag st=MONITOR trip=0\n"),
                       ("schema 5 diag reply", REPLY_DIAG5),
                       ("schema 5 diag tail alone", TAIL_DIAG5)):
        assert I.PRODUCT_RE.search(text), "%s not seen as product" % name
    for text in ("@HELLO c12_bench version=1 elf_sha256=" + "a" * 64 + "\n",
                 "V0101\rNF001\r", "JAMMER ERR unknown_command\n",
                 "INFO mcp2515 ready\n", "x build=7f19 schema=5\n"):
        assert not I.PRODUCT_RE.search(text), "%r seen as product" % text
    serial_build_cases(I)
    calls = []

    def fake(r7, rh, rs):
        def f7(settings, logdir, tag):
            calls.append("7f7")
            if isinstance(r7, Exception):
                raise r7
            return r7

        def fh(settings, logdir, tag):
            calls.append("hello")
            return rh if rh is not None else (None, False)

        def fs(settings, logdir, tag):
            calls.append("slcan")
            return rs
        return f7, fh, fs

    saved = (I.read_7f7, I.read_hello, I.read_slcan)
    try:
        cases = [
            (("756d6714", False), None, None, "756d6714", ["7f7"]),
            ((None, True), None, None, "product-without-0x7F7", ["7f7"]),
            ((None, False), (None, True), None, "product-without-0x7F7",
             ["7f7", "hello"]),
            ((None, False), ("c12_bench:x", False), None, "c12_bench:x",
             ["7f7", "hello"]),
            ((None, False), (None, False), "slcan:V0101:NF001",
             "slcan:V0101:NF001", ["7f7", "hello", "slcan"]),
        ]
        img = B.Image("x", "esptool")
        for r7, rh, rs, want, seq in cases:
            del calls[:]
            I.read_7f7, I.read_hello, I.read_slcan = fake(r7, rh, rs)
            got = I.identify(img, {}, TMP, {})
            assert got == want and calls == seq, (r7, rh, got, calls)
        del calls[:]
        I.read_7f7, I.read_hello, I.read_slcan = fake(
            I.IdentifyError("no capture"), None, None)
        try:
            I.identify(img, {}, TMP, {})
        except I.IdentifyError:
            pass
        else:
            raise AssertionError("a failed boot capture did not raise")
        assert calls == ["7f7"], calls
        # interposer_dbc is retired (2026-10-24): refused before any read
        del calls[:]
        I.read_7f7, I.read_hello, I.read_slcan = fake(
            ("756d6714", False), None, None)
        try:
            I.identify(img, {}, TMP, {"interposer_dbc": "x.dbc"})
        except I.IdentifyError as e:
            assert "retired" in str(e), e
        else:
            raise AssertionError("settings with interposer_dbc not refused")
        assert calls == [], calls
    finally:
        I.read_7f7, I.read_hello, I.read_slcan = saved


# ---- the X2's test images (tester, 2026-11-13, the charge-interposer
# reviewer's item 4) ---------------------------------------------------------
# Hand takes and the Android session leave the X2 on one of
# shared/x2_test_images' images (the jammer, the SLCANs), and under the bench
# lock as a mutex nothing puts it back (shared/bench SPEC section 8). The
# bench suite must never take such a board for one of its own images:
# identify reads it as no image of the suite, without raising (a raise
# stops the bench, test_identify), and the runner flashes the suite's image
# before the group's first check. What each image answers is its README's,
# at shared/main tag 2026.11.13.2: jammer/README.md ("Commands": lines end
# at LF, CR dropped, anything malformed answered "JAMMER ERR <reason>"; the
# five-line banner at boot), slcan_spi/README.md ("The protocol": lines end
# at CR, V / N answer "V0100 <identity>" / "N<identity>", anything else BEL;
# "Console lines": the one boot line) and slcan_can1's, the interposer's
# slcan variant until the move (V0101 / NF001, bench_identify's docstring).
X2_JAMMER_BANNER = [
    "JAMMER vtrux_jammer_x2_NOT_FOR_VEHICLE -- TEST EQUIPMENT, NEVER ON THE TRUCK",
    "JAMMER build version=2026.11.13 elf=" + "4" * 64 + " idf=v5.4.2",
    "JAMMER tx=GPIO7(CAN1/TWAI) twai=never_started stops=a+b reset_reason=21 "
    "uptime_us=300120",
    "JAMMER mcp2515 canstat=0x80 canctrl=0x87 config_mode=yes",
    "JAMMER limits w_us=12..50 p_us>=4w..20000 ms<=30000 n<=1000 interval_ms=1..10000"]
X2_SLCAN_SPI_ID = "slcan_spi_NOT_FOR_VEHICLE 2026.11.13 elf=" + "5" * 64
# what identify reads off each test image: the jammer, no image at all; for
# slcan_can1 the protocol (bench_identify's docstring: SLCAN reports no
# build id); slcan_spi by its identity, which names its build (SPEC T12):
# "<name>:<version>:<elf sha256>" (tester, 2026-11-13, the charge-interposer
# reviewer's queue after the slcan_can1 move)
X2_TEST_READS = {"jammer": None,
                 "slcan_spi": "slcan_spi_NOT_FOR_VEHICLE:2026.11.13:" + "5" * 64,
                 "slcan_can1": "slcan:V0101:NF001"}


class _FakeX2:
    """The X2 as bench_identify's three reads see it, on one image: the
    ACKed boot (bench_powerup_round, run as a subprocess: its log, with the
    board's serial lines as "serial>" lines, and its witness file) and the
    USB serial port (HELLO?, then CR, V and N). image: "jammer",
    "slcan_spi", "slcan_can1", ("app", build id) for an interposer image
    (0x7F7 and the product's serial lines) or ("hello", name, ELF sha256)
    for a bench test image. jam_end and jam_err shape the jammer's replies,
    which its README does not pin down beyond "JAMMER ERR <reason>".
    spi_v and spi_n are the identities slcan_spi answers V and N with."""

    def __init__(self, image, jam_end=b"\n", jam_err=b"unknown_command",
                 spi_v=X2_SLCAN_SPI_ID, spi_n=X2_SLCAN_SPI_ID):
        self.image, self.jam_end, self.jam_err = image, jam_end, jam_err
        self.spi_v, self.spi_n = spi_v, spi_n
        self.boots = self.opens = 0
        self.inbuf, self.out = b"", b""

    def boot_lines(self):
        im = self.image
        if im == "jammer":
            return list(X2_JAMMER_BANNER)
        if im == "slcan_spi":
            return ["# NOT FOR VEHICLE slcan_spi"]
        if im[0] == "app":
            return REPLY_DIAG.strip().splitlines()
        return []

    def run(self, cmd, stdout=None, **kw):
        """bench_powerup_round --mode ack --boots 1 --out OUT."""
        self.boots += 1
        out = cmd[cmd.index("--out") + 1]
        os.makedirs(out, exist_ok=True)
        rows = []
        if self.image[0] == "app":
            data = int(self.image[1], 16).to_bytes(4, "little") + bytes(4)
            rows.append("0.100000 0.100000 7F7 0 %s" % data.hex())
        with open(os.path.join(out, "witness_ack_01.txt"), "w") as f:
            f.write("# t_device t_host id err data -- fake\n")
            f.write("".join(r + "\n" for r in rows))
        stdout.write("boot ack_01: fake; segment: fake; WiCAN fake; 0 frame(s)\n")
        for ln in self.boot_lines():
            stdout.write("  serial> %s\n" % ln)
        stdout.write("\n== verdicts\n  ack                 1  PASS\n")
        return types.SimpleNamespace(returncode=0)

    def open_quiet(self, port, baud, timeout):
        self.opens += 1
        self.inbuf = self.out = b""
        return _FakeX2Port(self)

    def feed(self, data):
        im = self.image
        for b in data:
            ch = bytes([b])
            if im == "jammer":
                if ch == b"\r":
                    continue
                if ch == b"\n":
                    self.out += b"JAMMER ERR " + self.jam_err + self.jam_end
                    self.inbuf = b""
                    continue
            elif im in ("slcan_spi", "slcan_can1"):
                if ch == b"\r":
                    line, self.inbuf = self.inbuf.strip(b"\n"), b""
                    if im == "slcan_spi" and line == b"V":
                        self.out += b"V0100 " + self.spi_v.encode() + b"\r"
                    elif im == "slcan_spi" and line == b"N":
                        self.out += b"N" + self.spi_n.encode() + b"\r"
                    elif im == "slcan_can1" and line in (b"V", b"N"):
                        self.out += b"V0101\r" if line == b"V" else b"NF001\r"
                    else:
                        self.out += b"\x07"
                    continue
            elif im[0] == "hello":
                if ch == b"\n" and self.inbuf.strip() == b"HELLO?":
                    self.out += ("@HELLO %s version=1 elf_sha256=%s\n"
                                 % (im[1], im[2])).encode()
                if ch == b"\n":
                    self.inbuf = b""
                    continue
            self.inbuf += ch


class _FakeX2Port:
    def __init__(self, board):
        self.board = board

    def write(self, data):
        self.board.feed(data)

    def read(self, n):
        got, self.board.out = self.board.out[:n], self.board.out[n:]
        return got

    def flush(self):
        pass

    def reset_input_buffer(self):
        self.board.out = b""

    def close(self):
        pass


class _FakeClock:
    """bench_identify's time: no real waits (HELLO? waits 5 s for nothing on
    a test image)."""
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        self.t += 0.25
        return self.t

    def sleep(self, s):
        self.t += s


def _on_board(board):
    """bench_identify's subprocess, serial port and clock pointed at board;
    returns what to hand to _off_board."""
    I = B.bench_identify
    import serial_open
    keep = (I.subprocess, I.time, serial_open.open_quiet)
    I.subprocess = types.SimpleNamespace(run=board.run, STDOUT=subprocess.STDOUT)
    clock = _FakeClock()
    I.time = types.SimpleNamespace(monotonic=clock.monotonic, sleep=clock.sleep)
    serial_open.open_quiet = board.open_quiet
    return keep


def _off_board(keep):
    I = B.bench_identify
    import serial_open
    I.subprocess, I.time, serial_open.open_quiet = keep


def _x2_test_boards():
    """[(label, board, what identify must read)]: the jammer with its
    replies ended LF or CRLF, a bare reason or one that echoes the line,
    and the two SLCANs."""
    out = []
    for end in (b"\n", b"\r\n"):
        for err in (b"unknown_command", b"unknown_command HELLO?"):
            out.append(("jammer %r %r" % (end, err),
                        _FakeX2("jammer", end, err), X2_TEST_READS["jammer"]))
    for im in ("slcan_spi", "slcan_can1"):
        out.append((im, _FakeX2(im), X2_TEST_READS[im]))
    return out


def test_x2_test_images_identify():
    """(a) identify on a board left on an X2 test image: the jammer, silent
    on CAN and answering no read with an identity, is read as None (no
    image identify knows); slcan_spi by its identity (name, version, ELF
    hash); slcan_can1 as its protocol,
    slcan:V0101:NF001. None of them raises, none is read as the product
    (product-without-0x7F7) and none as any image of the bench suite; the
    boot capture runs once and the port is opened for HELLO? and SLCAN.
    Controls on the same fakes: an interposer image is read by its 0x7F7
    build id with the port never opened, a bench test image by its @HELLO."""
    I = B.bench_identify
    s, su = _all()
    expects = {im.expect for im in su["bench"].images.values()}
    img = B.Image("bridge", "esptool")
    st = {"serial_port": "fake-x2"}
    for label, board, want in _x2_test_boards():
        keep = _on_board(board)
        try:
            got = I.identify(img, {}, TMP, st)
        finally:
            _off_board(keep)
        assert got == want, "%s: read %r, not %r" % (label, got, want)
        assert got not in expects, "%s read as a bench image: %r" % (label, got)
        assert got != "product-without-0x7F7", "%s read as the product" % label
        assert (board.boots, board.opens) == (1, 2), \
            "%s: %d boot(s), port opened %d time(s)" % (label, board.boots,
                                                        board.opens)
    for board, want, opens in (
            (_FakeX2(("app", "c7c98adc")), "c7c98adc", 0),
            (_FakeX2(("hello", "c12_bench", "6" * 64)),
             "c12_bench:" + "6" * 64, 1)):
        keep = _on_board(board)
        try:
            got = I.identify(img, {}, TMP, st)
        finally:
            _off_board(keep)
        assert got == want and board.opens == opens, (board.image, got,
                                                      board.opens)


def test_slcan_spi_identity():
    """(c) slcan_spi's identity (slcan_spi/README.md, "The protocol" and
    "Variants", at shared/main tag 2026.11.13.3): identify names the build
    it reads, "<name>:<version>:<elf sha256>", for the dev image and both
    test variants, so the run record and the release note name the board's
    image. Read as no image identify knows: V and N giving different
    identities, a name not ending _NOT_FOR_VEHICLE, an ELF hash not 64
    digits, an identity not the whole answer. None is read as the product
    or as an image of the bench suite, and none raises."""
    I = B.bench_identify
    s, su = _all()
    expects = {im.expect for im in su["bench"].images.values()}
    img = B.Image("bridge", "esptool")
    st = {"serial_port": "fake-x2"}
    elf, other = "a" * 64, "b" * 64
    cases = []
    for name in ("slcan_spi_NOT_FOR_VEHICLE", "slcan_spi_a_NOT_FOR_VEHICLE",
                 "slcan_spi_b_NOT_FOR_VEHICLE"):
        for ver in ("2026.11.13.3", "2026.11.13.3-2-g4dc0bd00-dirty"):
            ident = "%s %s elf=%s" % (name, ver, elf)
            cases.append(("%s %s" % (name, ver), ident, ident,
                          "%s:%s:%s" % (name, ver, elf)))
    good = "slcan_spi_NOT_FOR_VEHICLE 2026.11.13.3 elf=" + elf
    cases += [
        ("V and N elf differ", good,
         "slcan_spi_NOT_FOR_VEHICLE 2026.11.13.3 elf=" + other, None),
        ("V and N version differ", good,
         "slcan_spi_NOT_FOR_VEHICLE 2026.11.13.2 elf=" + elf, None),
        ("V and N name differ", good,
         "slcan_spi_a_NOT_FOR_VEHICLE 2026.11.13.3 elf=" + elf, None),
        ("no NOT_FOR_VEHICLE", "slcan_spi 2026.11.13.3 elf=" + elf,
         "slcan_spi 2026.11.13.3 elf=" + elf, None),
        ("elf 63 digits", good[:-1], good[:-1], None),
        ("elf 65 digits", good + "a", good + "a", None),
        ("an identity inside a longer answer", "x " + good, "x " + good, None)]
    for label, v, n, want in cases:
        board = _FakeX2("slcan_spi", spi_v=v, spi_n=n)
        keep = _on_board(board)
        try:
            got = I.identify(img, {}, TMP, st)
        finally:
            _off_board(keep)
        assert got == want, "%s: read %r, not %r" % (label, got, want)
        assert got not in expects, "%s read as a bench image: %r" % (label, got)
        assert got != "product-without-0x7F7", "%s read as the product" % label


def test_x2_test_image_flash_first():
    """(b) a bench group whose X2 is found on a test image: the runner
    (the pinned core's Engine, with the bench suite's own identify hook and
    bench_identify reading the fake board) flashes the group's image first
    and runs its checks only once identify reads that image back, for every
    X2 image of the bench suite and each test image; a flash that leaves
    the board on the test image runs none of the group's checks, all
    NOT-RUN. The flasher is a fake that puts the image on the fake board;
    the checks and their placement are recorded, never run."""
    from vtrux_bench.run.engine import Engine
    from vtrux_bench.run.record import Recorder
    s, su = _all()
    s["serial_port"] = "fake-x2"
    b = B.bench(s)
    x2_images = sorted(n for n, im in b.images.items() if im.board == "x2")
    assert len(x2_images) == 6, x2_images                  # s3probe, 2026-11-27
    # this call's own run folders (--can-fail runs the test once per mutant)
    runs = os.path.join(TMP, "flash-first")
    scratch_dir.remove(runs)

    def engine(tag, board, take=True):
        eng = Engine(b, s, runs_root=runs)
        eng.run_id = tag
        eng.run_dir = os.path.join(runs, tag)
        os.makedirs(eng.run_dir)
        eng.rec = Recorder(eng.run_dir, tag)
        seq = []

        def flasher(image, params, settings, logdir):
            seq.append(("flash", image.name, board.image))
            if take:
                e = image.expect
                board.image = ("hello",) + tuple(e.split(":", 1)) \
                    if ":" in e else ("app", e)
            return dict(ok=True, phase="done", detail="fake flash")

        def run_check(g, c, carried):
            seq.append(("check", c.id, board.image))
            return True
        eng.flashers["esptool"] = flasher
        eng.run_check = run_check
        eng.place_group = lambda g, items: None
        eng.case_gate = lambda: None
        return eng, seq

    n = 0
    for label, board, read in _x2_test_boards():
        start = board.image
        for name in x2_images:
            n += 1
            board.image = start
            eng, seq = engine("t%03d" % n, board)
            logdir = os.path.join(eng.run_dir, "_bench")
            os.makedirs(logdir)
            keep = _on_board(board)
            try:
                ok, why = eng.ensure_image(name, logdir)
            finally:
                _off_board(keep)
                eng.rec.close()
            assert ok and why.startswith("flashed x2 to %s" % name), \
                (label, name, ok, why)
            assert [x[:2] for x in seq] == [("flash", name)], (label, name, seq)
            fs = [e for e in eng.rec.events if e["kind"] == "flash-start"]
            assert len(fs) == 1 and fs[0]["read_before"] == read, \
                (label, name, fs)
    # at the group level: flash first, then the checks, on the right image;
    # a flash that does not take runs none of them
    g = next(x for x in b.groups if x.name == "b-bridge")
    want = ("app", b.images["bridge"].expect)
    runnable = [c.id for c in g.checks if not c.skip]
    assert runnable, g.checks
    for label, board, read in _x2_test_boards():
        start = board.image
        for take in (True, False):
            n += 1
            board.image = start
            eng, seq = engine("g%03d" % n, board, take=take)
            keep = _on_board(board)
            try:
                eng.run_group(g, list(g.checks), {})
            finally:
                _off_board(keep)
                eng.rec.close()
            flashes = [x for x in seq if x[0] == "flash"]
            assert [x[:2] for x in flashes] == [("flash", "bridge")] and \
                seq[0] == flashes[0], (label, take, seq)
            checks = [x for x in seq if x[0] == "check"]
            res = [r for r in eng.rec.results if r["group"] == g.name]
            if take:
                assert [x[1] for x in checks] == runnable and \
                    all(x[2] == want for x in checks), (label, seq)
                continue
            assert not checks, (label, seq)
            assert len(res) == len(g.checks) and all(
                r["verdict"] == Verdict.NOT_RUN and
                "flashed bridge but identify read" in r["detail"]
                for r in res), (label, res)


# The trees a run imports Python from. Bytecode written there must not make
# the clone dirty, or --resume refuses it (2026-10-20: 20d3's first resume,
# refused for shared/bench/vtrux_bench/__pycache__). From port step 2a
# shared/bench is the pinned checkout ../shared-<tag>/, not this clone's, and
# bytecode there changes its R7 digest (which counts every file but .md and
# .gitignore), so shared_pin refuses the checkout; only this clone's own
# tree is checked here.
PYCACHE_TREES = ("charge-interposer",)
_PYCACHE_DROP = ()      # .gitignore files the check leaves out (mutant hook)


def _pycache_unignored():
    """(paths git would report, folders checked): one __pycache__/*.pyc per
    folder holding a .py file in PYCACHE_TREES, asked of a scratch repo
    holding only this repo's .gitignore files on those paths."""
    repo = os.path.dirname(HERE)
    probe = os.path.join(TMP, "pyc")     # short: Windows' path limit (scratch_dir)
    scratch_dir.remove(probe)
    os.makedirs(probe)
    subprocess.run(["git", "init", "-q", probe], check=True)
    ignores, paths = {".gitignore"}, []
    for tree in PYCACHE_TREES:
        parts = tree.split("/")
        for i in range(1, len(parts)):
            ignores.add("/".join(parts[:i] + [".gitignore"]))
        for d, dirs, files in os.walk(os.path.join(repo, *parts)):
            dirs[:] = [x for x in dirs
                       if x not in (".pio", "__pycache__", ".git")]
            rel = os.path.relpath(d, repo).replace(os.sep, "/")
            if ".gitignore" in files:
                ignores.add(rel + "/.gitignore")
            if any(f.endswith(".py") for f in files):
                paths.append(rel + "/__pycache__/m.cpython-314.pyc")
    for g in sorted(ignores):
        src = os.path.join(repo, *g.split("/"))
        if g in _PYCACHE_DROP or not os.path.isfile(src):
            continue
        dst = os.path.join(probe, *g.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
    # NUL-separated: in text mode Windows would turn "\n" into "\r\n" and
    # no path would match.
    r = subprocess.run(["git", "-C", probe, "check-ignore", "--stdin", "-z"],
                       input="\0".join(paths) + "\0", capture_output=True,
                       text=True)
    if r.returncode not in (0, 1):
        raise AssertionError("git check-ignore failed: %s" % r.stderr)
    ignored = set(x for x in r.stdout.split("\0") if x)
    scratch_dir.remove(probe)
    return [p for p in paths if p not in ignored], len(paths)


def test_pycache_ignored():
    missing, n = _pycache_unignored()
    assert n >= 5, "only %d Python folders found: the walk is wrong" % n
    assert not missing, "bytecode git would report: %s" % missing[:4]


# Runs a script up to its argument parsing and no further: parse_args is
# replaced by one that parses, prints ARGV-OK and exits; a bad line exits 2
# with argparse's error. Serial, CAN and USB opens raise, so no line of the
# script can reach the bench even if it does work before parsing.
_ARGV_PROBE = r"""
import argparse, runpy, sys
def _forbidden(*a, **k):
    raise SystemExit("ARGV-PROBE: hardware opened before parse_args")
for mod, names in (("serial", ("Serial", "serial_for_url")),
                   ("can", ("Bus",)), ("can.interface", ("Bus",)),
                   ("usb.core", ("find",))):
    try:
        m = __import__(mod, fromlist=["x"])
    except Exception:
        continue
    for n in names:
        setattr(m, n, _forbidden)
_orig = argparse.ArgumentParser.parse_args
_orig_known = argparse.ArgumentParser.parse_known_args
def _done(r):
    print("ARGV-OK")
    sys.stdout.flush()
    raise SystemExit(0)
_inside = []
def _pa(self, args=None, namespace=None):
    _inside.append(1)
    _done(_orig(self, args, namespace))
def _pk(self, args=None, namespace=None):
    if _inside:
        return _orig_known(self, args, namespace)
    _done(_orig_known(self, args, namespace))
argparse.ArgumentParser.parse_args = _pa
argparse.ArgumentParser.parse_known_args = _pk
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
# Scripts the probe cannot check, because they take no arguments through
# argparse (it would run them whole): each is run with no arguments by its
# check, which test_bench_argv also asserts, and every name here must be
# one the walk met without argparse (no stale entries). reset_check.py
# took argparse with its --serial-log in the move into git (2026-10-26).
NO_ARGPARSE = set()     # keepalive_probe.py has argparse since 2026-11-13


def _drivers():
    """bench_drivers/ in this tree: the bench scripts since port step 0
    (2026-10-26); reverse-it's interposer-firmware/ folder before."""
    d = os.path.join(HERE, "bench_drivers")
    assert os.path.isfile(os.path.join(d, "bench_flight_silence.py")), d
    return d


def _fill(a, s, outdir):
    vals = dict(s, serial_port="COM99", pcan_channel="PCAN_USBBUS1",
                outdir=outdir, wican_state="argv probe")
    return re.sub(r"\{(\w+)\}", lambda m: str(vals.get(m.group(1), "X")), a)


def _bench_argv_problems():
    """[(check id, problem)] for every python check of the bench suite whose
    argument line its own script's parser refuses, the number probed, and
    the script names met without argparse."""
    s = _settings()
    outdir = os.path.join(TMP, "argv-out")
    os.makedirs(outdir, exist_ok=True)
    bad, n, plain = [], 0, set()
    for g in B.bench(s).groups:
        for c in g.checks:
            if c.skip or not c.python or not c.argv:
                continue
            argv = [_fill(str(a), s, outdir) for a in c.argv]
            script = argv[0]
            name = os.path.basename(script)
            if not os.path.isfile(script):
                bad.append((c.id, "no script %s" % script))
                continue
            with open(script, encoding="utf-8", errors="replace") as f:
                src = f.read()
            if "parse_args" not in src and "parse_known_args" not in src:
                plain.add(name)
                if name not in NO_ARGPARSE:
                    bad.append((c.id, "%s has no argparse and is not listed"
                                % name))
                elif len(argv) > 1:
                    bad.append((c.id, "%s takes no arguments, given %s"
                                % (name, argv[1:])))
                continue
            n += 1
            err = _probe(argv)
            if err:
                bad.append((c.id, err))
    return bad, n, plain


def _probe(argv):
    """None if argv[0]'s parser accepts argv[1:], else the error line."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    r = subprocess.run([sys.executable, "-B", "-c", _ARGV_PROBE] + argv,
                       capture_output=True, text=True, timeout=120, env=env,
                       cwd=os.path.dirname(argv[0]))
    if r.returncode == 0 and "ARGV-OK" in r.stdout:
        return None
    lines = (r.stderr + r.stdout).strip().splitlines() or ["rc %d" % r.returncode]
    return lines[-1][:160]


def _probe_controls():
    """The probe must refuse the a25e flight-silence line, accept the fixed
    one, and stop a script that opens a serial port before parsing."""
    fs = os.path.join(_drivers(), "bench_flight_silence.py")
    bad = _probe([fs, "--port", "COM99", "--pcan", "PCAN_USBBUS1"])
    assert bad and "unrecognized arguments" in bad, \
        "the probe accepted the a25e line: %s" % bad
    good = _probe([fs, "--port", "COM99", "--pcan", "--out", "x.txt"])
    assert good is None, "the probe refused the fixed line: %s" % good
    d = os.path.join(TMP, "argv-control")
    os.makedirs(d, exist_ok=True)
    early = os.path.join(d, "opens_first.py")
    with open(early, "w") as f:
        f.write("import argparse, serial\nserial.Serial('COM99')\n"
                "argparse.ArgumentParser().parse_args()\n")
    hw = _probe([early])
    assert hw and "hardware opened before parse_args" in hw, \
        "the probe let a serial open through: %s" % hw


USB_BASELINE = {"noread-boots": "baseline-boots", "close-boots": "baseline-boots",
                "bridge": "bridge"}


def _opt(argv, name):
    argv = [str(a) for a in argv]
    return argv[argv.index(name) + 1] if name in argv else None


def test_usb_baselines():
    """Every bench_usb_host case that scores against a baseline names, by
    --baseline-dir, the folder of an EARLIER check of its group that writes
    that baseline: baseline-boots with the same --ack / --noack for the
    boot cases, bridge --com3 absent for cycles (a25e: none did)."""
    s, su = _all()
    n = 0
    for g in su["bench"].groups:
        seen = {}
        for c in g.checks:
            argv = [str(a) for a in c.argv]
            if not argv or not argv[0].endswith("bench_usb_host.py"):
                continue
            case = _opt(argv, "--case")
            mode = "--ack" if "--ack" in argv else "--noack" \
                if "--noack" in argv else _opt(argv, "--com3")
            seen[c.id] = (case, mode)
            needs = case in ("noread-boots", "close-boots") or \
                (case == "bridge" and mode == "cycles")
            bdir = _opt(argv, "--baseline-dir")
            if not needs:
                assert bdir is None, "%s needs no baseline dir" % c.id
                continue
            n += 1
            assert bdir, "%s has no --baseline-dir" % c.id
            m = re.match(r"^\{outdir\}/\.\./([\w.-]+)$", bdir)
            assert m, "%s: --baseline-dir %s is not {outdir}/../<check>" \
                % (c.id, bdir)
            src = m.group(1)
            assert src in seen, "%s reads %s, not an earlier check of %s" \
                % (c.id, src, g.name)
            want = ("baseline-boots", mode) if case != "bridge" \
                else ("bridge", "absent")
            assert seen[src] == want, "%s reads %s, which is %s, not %s" \
                % (c.id, src, seen[src], want)
    assert n == 4, "%d dependent usb-host cases found, 4 expected" % n


# The stop each bench_usb_host case passes. Bridge cycles 600 s, as in the
# 2026-10-14 runs that met the premise (reverse-it interposer-firmware
# runs/bench_usbhost_control_20261014T0528/CODE.txt). Not-reading boots
# 720 s (reviewer ruling 2026-10-22): the host side's capacity is not
# stable (12.6 kB on 2026-10-14, 98.6 kB in 700f), the premise check makes
# a longer stop safe, and 700f's noread-ack was VOID at 480 s with ~539 s
# needed at its rate (runs/noread_rate_compare_20261022.txt). Only these
# cases stop reading.
USB_STOPS = {("noread-boots", "--ack"): "720", ("noread-boots", "--noack"): "720",
             ("bridge", "cycles"): "600"}


def test_usb_stops():
    """Each bench_usb_host case that stops reading passes its ruled stop
    (4cdb: both noread cases VOID at the script's 240 s floor; 700f:
    noread-ack VOID at 480 s), and no other case passes one."""
    s, su = _all()
    found = set()
    for g in su["bench"].groups:
        for c in g.checks:
            argv = [str(a) for a in c.argv]
            if not argv or not argv[0].endswith("bench_usb_host.py"):
                continue
            case = _opt(argv, "--case")
            mode = "--ack" if "--ack" in argv else "--noack" \
                if "--noack" in argv else _opt(argv, "--com3")
            want = USB_STOPS.get((case, mode))
            got = _opt(argv, "--stop-s")
            assert got == want, "%s: --stop-s %s, want %s" % (c.id, got, want)
            if want:
                found.add((case, mode))
    assert found == set(USB_STOPS), "stop cases missing: %s" % sorted(
        set(USB_STOPS) - found)


def test_script_coverage():
    """Every bench driver in bench_drivers/ with a --self-test is in
    SELF_TESTS, every script whose --can-fail runs script_can_fail is in
    CAN_FAILS, and the harness suite runs each (4cdb: bench_topology's
    self-test and all five can-fails were run by hand only)."""
    art = _drivers()
    st, cf = set(), set()
    for n in sorted(os.listdir(art)):
        if not n.endswith(".py"):
            continue
        src = open(os.path.join(art, n), encoding="utf-8",
                   errors="replace").read()
        # keepalive_probe and rx_proc have one since 2026-11-13 (kvaser_link)
        # reset_check since 2026-11-18 (its X2 port from --port), reader_death
        # since 2026-11-19 (the reviewer's PCAN ruling 1)
        if (n.startswith("bench_") or n in ("keepalive_probe.py", "rx_proc.py",
                                            "klog_windows.py", "reset_check.py",
                                            "reader_death.py")) \
                and '"--self-test"' in src:
            st.add(n[:-3])
        if "script_can_fail.run(" in src and n != "script_can_fail.py":
            cf.add(n[:-3])
    assert st == set(B.SELF_TESTS), "self-tests: found %s, listed %s" % (
        sorted(st ^ set(B.SELF_TESTS)), "SELF_TESTS")
    assert cf == set(B.CAN_FAILS), "can-fails: found %s, listed %s" % (
        sorted(cf ^ set(B.CAN_FAILS)), "CAN_FAILS")
    s, su = _all()
    runs = set()
    for g in su["harness"].groups:
        for c in g.checks:
            argv = [str(a) for a in c.argv]
            if c.skip or not argv or not argv[0].endswith(".py"):
                continue
            name = os.path.basename(argv[0])[:-3]
            runs |= {(name, m) for m in ("--self-test", "--can-fail")
                     if m in argv[1:]}
    for n in st:
        assert (n, "--self-test") in runs, "harness never runs %s --self-test" % n
    for n in cf:
        assert (n, "--can-fail") in runs, "harness never runs %s --can-fail" % n


def test_shared_bench_tests():
    """Every shared/bench/tests/test_*.py of the pinned shared/bench is in
    SHARED_BENCH_TESTS, and the harness suite runs each one plain and with
    --can-fail, from the pinned checkout (reviewer, 2026-10-22: until then
    no suite ran them; port step 2a: the pin, not a copy on this branch)."""
    import shared_pin
    pinned = shared_pin.folder("shared/bench")
    assert B.SHARED_BENCH == pinned, (B.SHARED_BENCH, pinned)
    tests = os.path.join(pinned, "tests")
    found = {n for n in os.listdir(tests)
             if n.startswith("test_") and n.endswith(".py")}
    both = set(B.SHARED_BENCH_TESTS) & set(B.SHARED_BENCH_NOT_RUN)
    assert not both, "listed as run and as not run: %s" % sorted(both)
    assert found == set(B.SHARED_BENCH_TESTS) | set(B.SHARED_BENCH_NOT_RUN), \
        "shared/bench tests: found %s, listed %s, not run %s" % (
            sorted(found), sorted(B.SHARED_BENCH_TESTS), sorted(B.SHARED_BENCH_NOT_RUN))
    found -= set(B.SHARED_BENCH_NOT_RUN)
    s, su = _all()
    runs = set()
    for g in su["harness"].groups:
        for c in g.checks:
            argv = [str(a) for a in c.argv]
            if c.skip or not argv or "/shared/bench/tests/" not in \
                    argv[0].replace("\\", "/"):
                continue
            assert os.path.normcase(os.path.dirname(argv[0])) == \
                os.path.normcase(tests.replace(os.sep, "/")), \
                "%s runs from %s, not the pinned %s" % (c.id, argv[0], tests)
            runs.add((os.path.basename(argv[0]), tuple(argv[1:])))
    for n in found:
        for extra in ((), ("--can-fail",)):
            assert (n, extra) in runs, "harness never runs %s %s" % (
                n, " ".join(extra))


def test_harness_py_canfails():
    """Every test in HARNESS_PY_TESTS that takes --can-fail is in
    HARNESS_PY_CANFAILS, every one listed there takes it, and the harness
    suite runs each with it (reviewer, 2026-11-02: scratch_dir_test and
    scratch_run_test had can-fails no suite ran)."""
    takes = set()
    for t in B.HARNESS_PY_TESTS:
        src = open(os.path.join(HERE, t), encoding="utf-8").read()
        if '"--can-fail"' in src:
            takes.add(t)
    assert takes == set(B.HARNESS_PY_CANFAILS), \
        "can-fails: found %s, listed %s" % (
            sorted(takes ^ set(B.HARNESS_PY_CANFAILS)), "HARNESS_PY_CANFAILS")
    s, su = _all()
    runs = {tuple(str(a) for a in c.argv) for g in su["harness"].groups
            for c in g.checks if not c.skip}
    for t in takes:
        assert (t, "--can-fail") in runs, "harness never runs %s --can-fail" % t


def test_reopen_skip():
    """innomaker-rate-runs-reopen stays listed with its argument line, and is
    a skip naming the 2026-10-14 harness defect, so it shows NOT-RUN with
    that reference (reviewer, 2026-10-22; a25e and 4cdb crashed on it)."""
    s, su = _all()
    c = next(c for g in su["bench"].groups for c in g.checks
             if c.id == "innomaker-rate-runs-reopen")
    argv = [str(a) for a in c.argv]
    assert argv[0].endswith("bench_innomaker_clock.py") and \
        _opt(argv, "--between") == "reopen", "the reopen line is gone"
    assert c.skip and "Step 4 no-hands sheet item 1" in c.skip and \
        "Access denied" in c.skip, "not a skip naming the defect: %r" % c.skip


def test_strict_port_on():
    """The no-ACKer power-up check, and no other suite line, passes
    bench_powerup_round's --strict-port, the ported image's no-ACKer rule:
    u must be 0, t <= 1 (tracker item (f), user 2026-10-22; shared/twai_port
    T18; the reviewer, 2026-12-02, on the bridge's T14 adoption). Until
    2026-12-02 no suite line passed it: the Arduino baseline was judged by
    the default, u <= 1 and t <= 1 independently. bench_usb_host's no-ACKer
    boots score through bench_powerup_round with its own options and have
    no such switch."""
    art = _drivers()
    src = open(os.path.join(art, "bench_powerup_round.py"),
               encoding="utf-8").read()
    assert 'add_argument("--strict-port"' in src, \
        "bench_powerup_round has no --strict-port: this test pins nothing"
    usb = open(os.path.join(art, "bench_usb_host.py"),
               encoding="utf-8").read()
    assert "strict" not in usb, "bench_usb_host can set the strict mode"
    s, su = _all()
    noack, strict = [], []
    for name, suite in su.items():
        for g in suite.groups:
            for c in g.checks:
                argv = [str(a) for a in c.argv]
                if any("strict-port" in a for a in argv):
                    strict.append(c.id)
                    assert argv.count("--strict-port") == 1, \
                        "%s/%s: --strict-port not a plain flag" % (name, c.id)
                if argv and argv[0].endswith("bench_powerup_round.py") and \
                        _opt(argv, "--mode") == "noack":
                    noack.append(c.id)
    assert noack == ["powerup-round-noack"], \
        "the no-ACKer power-up check: %s" % noack
    assert strict == ["powerup-round-noack"], \
        "the lines passing --strict-port: %s" % strict


def _add_arg(cid, arg):
    def fn(s):
        _check(s, cid).argv.append(arg)
    return fn


def _drop_arg(cid, arg):
    def fn(s):
        _check(s, cid).argv.remove(arg)
    return fn


def _set_mode(cid, mode):
    def fn(s):
        c = _check(s, cid)
        c.argv[c.argv.index("--mode") + 1] = mode
    return fn


def test_vport_listen():
    """vport-listen is the one check of bench_vport's listen step, it runs
    every listen arm, and no listen-only window is at a wrong bit rate:
    vport-listen-wrong-rate and its KNOWN FAIL are gone (the reviewer,
    2026-11-27, on the user's ruling: spec 9 leaves the wrong bit rate out
    of the listen-only cases). Until then the wrong-rate arms ran as their
    own KNOWN-FAIL check (reviewer, 2026-10-21)."""
    sys.path.insert(0, _drivers())
    import bench_vport as V
    s, su = _all()
    checks = [(g.name, c) for g in su["bench"].groups for c in g.checks]
    listen = ["%s/%s" % (g, c.id) for g, c in checks
              if _opt(c.argv, "--steps") == "listen"]
    assert listen == ["b-vport/vport-listen"], \
        "checks of bench_vport's listen step: %s" % listen
    c = next(c for g, c in checks if c.id == "vport-listen")
    arms = V.listen_arm_keys(_opt(c.argv, "--listen-arms") or "all")
    assert arms == list(V.LISTEN_ARMS), \
        "vport-listen runs %s of %s" % (arms, list(V.LISTEN_ARMS))
    for name, cmds in V.listen_subs(arms):
        assert cmds is None or cmds[0] == "BITRATE 500k", \
            "listen window %s not at the bus rate: %s" % (name, cmds)
    kf = [k.id for k in su["bench"].known_fails if k.id.startswith("b-vport/")]
    assert not kf, "a b-vport known fail: %s" % kf


def test_bench_argv():
    _probe_controls()
    bad, n, plain = _bench_argv_problems()
    assert n >= 40, "only %d checks probed: the walk is wrong" % n
    assert plain == NO_ARGPARSE, "scripts without argparse: met %s, listed %s" \
        % (sorted(plain), sorted(NO_ARGPARSE))
    assert not bad, "argument lines their scripts refuse: %s" % bad[:4]


# What a check may not name since the scripts moved into git (port step 0,
# 2026-10-26): the reverse-it folder they ran from, and its staged copy.
OUT_OF_TREE = ("{interposer_artifacts}", "{reverse_it}", "{work}/art",
               "interposer-firmware")


def _script_of(c):
    """The script a check runs, or None (a bare command, a skip)."""
    argv = [str(a) for a in c.argv]
    if c.skip or not argv or argv == ["-"]:
        return None
    if argv[0] == "bash":
        return argv[1]
    if c.python or argv[0].endswith((".py", ".sh")):
        return argv[0]
    return None


def test_scripts_in_tree():
    """Every script a check of any suite runs is a file in this tree: local
    checks by {interposer_code}/..., madhouse checks relative to the shipped
    code ({work}/code); none names reverse-it's interposer-firmware/ folder,
    in its argv or its cwd, and no group ships the old "art" staging."""
    s, su = _all()
    n = 0
    for name, suite in su.items():
        for g in suite.groups:
            assert "art" not in (g.ship or {}), "%s/%s ships art" % (name, g.name)
            for c in g.checks:
                text = " ".join(str(a) for a in c.argv) + " " + str(c.cwd or "")
                hit = [m for m in OUT_OF_TREE if m in text]
                assert not hit, "%s/%s names %s: %s" % (name, c.id, hit, text[:120])
                script = _script_of(c)
                if script is None:
                    continue
                if script.startswith("{interposer_code}/"):
                    path = os.path.join(HERE, script[len("{interposer_code}/"):])
                elif g.host == "madhouse" and not script.startswith("{"):
                    assert c.cwd == "{work}/code", "%s/%s cwd %s" % (
                        name, c.id, c.cwd)
                    path = os.path.join(HERE, script)
                elif g.host != "madhouse" and os.path.normcase(
                        os.path.dirname(os.path.normpath(script))) == \
                        os.path.normcase(os.path.join(B.SHARED_BENCH, "tests")):
                    # the pinned shared/bench's own tests (port step 2a),
                    # from its checkout, checked through git by the pin
                    # (shared/tools R23)
                    path = script
                else:
                    raise AssertionError("%s/%s runs %s, not from this tree"
                                         % (name, c.id, script))
                assert os.path.isfile(path), "%s/%s: no %s" % (name, c.id, path)
                n += 1
    # the walk saw the moved scripts, not only the ones already in git
    assert n >= 150, "only %d scripts checked: the walk is wrong" % n


def test_can_tools_record():
    """canbench is the pinned can-tools commit's (can_tools_pin.py; user
    ruling 2026-10-30, via the reviewer), so the bench run names the pin,
    the folder it was written to and the clone, and records a refusal
    with the pin still named (a stand-in clone,
    can_tools_pin_test.fixture)."""
    import can_tools_pin_test as CT
    base = os.path.join(TMP, "ctp")      # short: Windows' path limit (scratch_dir)
    scratch_dir.remove(base)
    try:
        fix = CT.fixture(base)
        with CT.pointed(fix) as ctp:
            ctp.install()
            s, su = _all()
            ct = su["bench"].code_info(None).get("can_tools")
            assert ct == {"repo": CT.REPO, "commit": fix["commit"],
                          "folder": fix["folder"],
                          "clone": os.path.normpath(fix["clone"])}, ct
            with open(os.path.join(fix["folder"], "canbench",
                                   "__init__.py"), "a") as fh:
                fh.write("# by hand\n")
            ct = su["bench"].code_info(None).get("can_tools") or {}
            assert ct.get("commit") == fix["commit"] and "folder" not in ct \
                and "is not can-tools" in ct.get("error", ""), ct
            scratch_dir.remove(fix["folder"])
            ct = su["bench"].code_info(None).get("can_tools") or {}
            assert ct.get("commit") == fix["commit"] \
                and "not installed" in ct.get("error", ""), ct
            for k in ("emulated", "harness"):
                assert "can_tools" not in su[k].code_info(None), k
            os.environ.pop("CAN_TOOLS_DIR")
            ct = su["bench"].code_info(None).get("can_tools") or {}
            assert "CAN_TOOLS_DIR is not set" in ct.get("error", "") \
                and ct.get("commit") == fix["commit"] \
                and "folder" not in ct, ct
    finally:
        scratch_dir.remove(base)


def _under(path, top):
    a, b = (os.path.normcase(os.path.realpath(x)) for x in (path, top))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:
        return False


def test_runner_stage():
    td = scratch_dir.tool_dir("runner-stage")
    os.makedirs(td, exist_ok=True)
    # a run killed before its exit handler: this pid with another start
    killed = tempfile.mkdtemp(prefix="runner-stage-killed-", dir=td)
    with open(os.path.join(killed, scratch_dir.OWNER), "w",
              encoding="utf-8") as f:
        json.dump(dict(scratch_dir.owner_record(), start=-1), f)
    assert scratch_dir.state(killed) == "finished", killed
    head = subprocess.run(["git", "-C", os.path.dirname(HERE), "rev-parse",
                           "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    B._STAGED.pop(head, None)
    exits = []
    keep = B.atexit
    B.atexit = types.SimpleNamespace(
        register=lambda fn, *a: exits.append((fn, a)))
    run = None
    try:
        d, commit = B._stage_git_bundle(HERE)
        d2, _c = B._stage_git_bundle(HERE)
        run = os.path.dirname(d)
        assert commit == head, (commit, head)
        assert not _under(d, tempfile.gettempdir()), \
            "the bundle is in the system temp folder: %s" % d
        assert os.path.basename(d) == "gitb" and _under(run, td) \
            and os.path.dirname(os.path.realpath(run)) == os.path.realpath(td), \
            "the bundle is not in gitb/ of a runner-stage run folder: %s" % d
        o = scratch_dir.owner(run) or {}
        assert scratch_dir.state(run) == "live" and o.get("pid") == os.getpid(), \
            "the run folder is not this process's: %s %s" % (run, o)
        r = subprocess.run(["git", "-C", os.path.dirname(HERE), "bundle",
                            "list-heads", os.path.join(d, "repo.bundle")],
                           capture_output=True, text=True)
        assert r.returncode == 0 and head in r.stdout, (r.stdout, r.stderr)
        assert d2 == d, "a second bundle for the same commit: %s, %s" % (d, d2)
        assert not os.path.isdir(killed), \
            "a killed run's folder was not pruned: %s" % killed
        assert exits == [(scratch_dir.remove, (run,))], \
            "removal at exit not registered once for %s: %s" % (run, exits)
        exits[0][0](*exits[0][1])
        assert not os.path.isdir(run), "the exit handler left %s" % run
    finally:
        B.atexit = keep
        B._STAGED.pop(head, None)
        for x in [killed, run] + [a[0] for _f, a in exits]:
            if x and os.path.isdir(x):
                scratch_dir.remove(x)


def test_can_fail_timeouts():
    """The harness suite gives cf.bench-vport 7200 s and every other
    bench-driver can-fail 3600 s: bench_vport's ran past 3600 s in run 69d8
    after 83 of its 149 mutants (the reviewer, 2026-11-21)."""
    _s, su = _all()
    tos = {c.id: c.timeout_s for g in su["harness"].groups for c in g.checks
           if c.id.startswith("cf.")}
    want = {"cf." + s.replace("_", "-"): 3600 for s in B.CAN_FAILS}
    want["cf.bench-vport"] = 7200
    assert tos == want, sorted(set(tos.items()) ^ set(want.items()))


def test_mcp_reset_build():
    """mcp-reset is given the bridge image's build id as --build, the
    build each boot's 0x7F7 must read (it was fixed in the driver at
    0x756D6714, so every reset was a TEST FAULT on the build), and its run
    output with faulted boots, VOID lines and exit 3, reads VOID through
    script_judge, not PASS (40e6 and 69d8 printed TEST FAULT 8 and exited
    0: PASS; the charge-interposer reviewer, 2026-11-21)."""
    s, su = _all()
    mr = [c for g in su["bench"].groups for c in g.checks if c.id == "mcp-reset"]
    assert len(mr) == 1, [c.id for c in mr]
    argv = [str(a) for a in mr[0].argv]
    want = B._interposer_image("bridge", s).expect
    assert argv.count("--build") == 1 and argv[argv.index("--build") + 1] == want, \
        (argv, want)
    assert mr[0].judge is B.script_judge, mr[0].judge
    out = ("hold 1: TEST FAULT [esptool hold rc 0, release rc 0]\n"
           "RESULT: TEST FAULT 1; ...\n"
           "VOID  hold 1: bridging stopped +0.3 s from the request and never "
           "resumed: the board did not come back\n")
    assert _v(mr[0].judge(_run(out, 3, "mcp-reset"))) == [Verdict.VOID]
    ok = "hold 1: ACKED WITH THE ESP DOWN\nRESULT: ACKED WITH THE ESP DOWN 1\n"
    assert _v(mr[0].judge(_run(ok, 0, "mcp-reset"))) == [Verdict.PASS]


def test_mutants_restorable():
    """Every attribute a mutant replaces has its original saved in _ORIG,
    and the saved value is the one in place, so the can-fail puts each one
    back: test_can_fail_timeouts' two had none, and the can-fail stopped
    with a KeyError at its first mutant, leaving every mutant after it
    unrun (bench-suite-test-canfail, harness run harness_432ea45e)."""
    missing = sorted({a for ms in MUTANTS.values() for a, _r, _w in ms
                      if a not in _ORIG})
    assert not missing, missing
    stale = []
    for ms in MUTANTS.values():
        for a, _r, _w in ms:
            mod, name = _target(a)
            if getattr(mod, name) is not _ORIG[a]:
                stale.append(a)
    assert not stale, sorted(set(stale))


WJAM_ORDER = ["jam-stop-a", "jam-stop-a-canfail", "jam-stop-b", "jam-stop-b-canfail",
              "jam-cap", "jam-cap-canfail", "jam-boot-silence",
              "jam-boot-silence-canfail"]
WJAM_BUILDS = {"jammer": "35006dc065444929", "stop_a_only": "8fa5245b3de1a19d",
               "stop_b_only": "ae2c5176db0ac2d8"}
# the Pro's rows (tag 2026.12.13.4)
WJAM_PRO_BUILDS = {"pro_jammer": "2a85d691d1e417ab", "pro_stop_a_only": "c6a905c5dc96729a",
                   "pro_stop_b_only": "278e81f873b79e9c"}


def _wjam_settings(d, **kw):
    """_settings() with the w-jammer's: a stand-in shared/ folder holding
    the script's path (trial), the three builds and a settings path."""
    sh = os.path.join(d, "shared")
    p = os.path.join(sh, *B.WJAM_SCRIPT)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w") as f:
        f.write("# stand-in\n")
    s = dict(_settings(), wican_jammer_trial_shared=sh,
             wican_jammer_builds=dict(WJAM_BUILDS),
             wican_jammer_settings=os.path.join(d, "local.json"))
    s.update(kw)
    return {k: v for k, v in s.items() if v is not None}


def _wjam_group(s):
    return next(g for g in B.bench(s).groups if g.name == "w-jammer")


def _wjam_run(verdict, rc, problems=(), records=None, log=None):
    rec = {"verdict": verdict, "problems": list(problems),
           "detail": {"records": records or {}}}
    return _run(log if log is not None else "say lines\nRESULT: %s\n" % verdict,
                rc=rc, files={B.WJAM_RESULT: json.dumps(rec)})


def _wjam_result(d, name, detail):
    p = os.path.join(d, "w-jammer", name)
    os.makedirs(p, exist_ok=True)
    with open(os.path.join(p, B.WJAM_RESULT), "w") as f:
        json.dump({"verdict": "PASS", "detail": detail}, f)


def test_wjam_checks():
    """The WiCAN jammer's bench checks, group w-jammer (wican_test_images
    SPEC W13; the charge-interposer reviewer's placement, 2026-12-06; the
    gen-inhibit tester's W4 review, 2026-12-06).

    The group holds the lock with the X2 on the bridge, after b-s3probe.
    Its checks, in this order, each followed by its can-fail: jam-stop on
    stop_a_only, jam-stop on stop_b_only, jam-cap and jam-boot-silence on
    jammer (review item 5: the WiCAN is never left on stop_b_only). Each is
    a wall-clock CaseOn check, WICAN_SUPPLY, running the pinned
    wican_jammer_bench.py with --check, --build (the variant's row from
    settings), --settings, --role (the suite's), --out {outdir}; --dev on
    stop_a_only and stop_b_only (never pinnable) and, in a trial, on
    jammer too; --can-fail on the can-fails only. The suite with them
    validates, and the pinned core's supply_run resolves it as an off run.
    Without the pins, a build or the settings path, each check is skipped
    with the reason. Pinned: the three pins at shared/bench's tag give
    the checkout's shared/; one at another tag skips the checks.

    The judge: RESULT and result.json must agree; PASS rc 0 is PASS, FAIL
    rc 1 is FAIL, VOID or NOT-RUN is VOID, rc 2 (refused) and anything
    else is ERROR; the records are figures. A can-fail's FAIL rc 0 is PASS
    and its PASS rc 1 is FAIL. A trial's PASS is VOID. The X2's end hook
    names the WiCAN's image by the last banner's elf= of the last check
    that loaded a build (review item 5), UNKNOWN when that check read no
    banner after its load, and nothing loaded when no check did."""
    from vtrux_bench.run import supply_run as SR
    from vtrux_bench.run.model import SupplyPlan
    d = os.path.join(TMP, "wjam")
    scratch_dir.remove(d)
    os.makedirs(d)
    # unconfigured: every check listed and skipped; with no jammer pins (a
    # stand-in read that has none), the pins named
    P = B.shared_pin
    keep = (P.read, P.folder)

    def unpinned(name, path=None):
        if name in B.WJAM_PINS:
            raise P.SharedPinError("%r: not pinned (stand-in)" % name)
        return keep[0](name, path)
    P.read = unpinned
    try:
        g = _wjam_group(_settings())
    finally:
        P.read = keep[0]
    assert [c.id for c in g.checks] == WJAM_ORDER, [c.id for c in g.checks]
    assert all(c.skip and "not pinned" in c.skip for c in g.checks), \
        [c.skip for c in g.checks]
    # the real pins (from 2026-12-07) and no builds: the builds named where
    # the pins pass on this host, else the pins' refusal
    sh, _trial, why = B.wjam_shared(_settings())
    want = "wican_jammer_builds." if sh else why
    g = _wjam_group(_settings())
    assert want and all(c.skip and want in c.skip for c in g.checks), \
        (want, [c.skip for c in g.checks])
    b = B.bench(_settings())
    names = [x.name for x in b.groups]
    assert names.index("w-jammer") == names.index("b-s3probe") + 1, names
    # a trial
    s = _wjam_settings(d)
    b = B.bench(s)
    g = next(x for x in b.groups if x.name == "w-jammer")
    assert g.needs_lock and g.image == "bridge", (g.needs_lock, g.image)
    assert [c.id for c in g.checks] == WJAM_ORDER, [c.id for c in g.checks]
    script = os.path.join(s["wican_jammer_trial_shared"], *B.WJAM_SCRIPT)
    want_v = {"jam-stop-a": ("jam-stop", "stop_a_only"),
              "jam-stop-b": ("jam-stop", "stop_b_only"),
              "jam-cap": ("jam-cap", "jammer"),
              "jam-boot-silence": ("jam-boot-silence", "jammer")}
    for c in g.checks:
        cf = c.id.endswith("-canfail")
        chk, variant = want_v[c.id[:-len("-canfail")] if cf else c.id]
        assert not c.skip, (c.id, c.skip)
        assert c.supply == CaseOn(12.0, 0.2) and c.supply == B.WICAN_SUPPLY, \
            (c.id, c.supply)
        assert c.python and c.cls == "wallclock" and c.timeout_s >= 600, c.id
        want = [script, "--check", chk, "--build", WJAM_BUILDS[variant],
                "--settings", s["wican_jammer_settings"], "--role", B.ROLE,
                "--out", "{outdir}", "--dev"] + (["--can-fail"] if cf else [])
        assert c.argv == want, (c.id, c.argv, want)
    validate(b, s, builtin_flashers=("esptool",))
    st = dict(s, supply={"socket": "/run/x/supply.sock"})
    cfg, plan = SR.resolve(B.bench(st), st)
    assert plan == SupplyPlan(off=True), plan
    # skipped with the reason
    g = _wjam_group(_wjam_settings(d, wican_jammer_builds={"jammer": "x"}))
    for c in g.checks:
        v = {"jam-stop-a": "stop_a_only", "jam-stop-b": "stop_b_only"}.get(
            c.id.replace("-canfail", ""))
        assert (bool(c.skip) == bool(v)) and (not v or (
            "wican_jammer_builds." + v) in c.skip), (c.id, c.skip)
    g = _wjam_group(_wjam_settings(d, wican_jammer_settings=None))
    assert all(c.skip and "wican_jammer_settings" in c.skip for c in g.checks), \
        [c.skip for c in g.checks]
    # the Pro (wican_board wican_pro; the charge-interposer reviewer's batch
    # of 2026-12-13 (3)): the same checks on the Pro's variants, pro_ first
    sp = _wjam_settings(d, wican_board="wican_pro",
                        wican_jammer_builds=dict(WJAM_BUILDS, **WJAM_PRO_BUILDS))
    g = _wjam_group(sp)
    assert [c.id for c in g.checks] == WJAM_ORDER, [c.id for c in g.checks]
    for c in g.checks:
        cf = c.id.endswith("-canfail")
        chk, variant = want_v[c.id[:-len("-canfail")] if cf else c.id]
        want = [script, "--check", chk, "--build", WJAM_PRO_BUILDS["pro_" + variant],
                "--settings", sp["wican_jammer_settings"], "--role", B.ROLE,
                "--out", "{outdir}", "--dev"] + (["--can-fail"] if cf else [])
        assert not c.skip and c.argv == want, (c.id, c.skip, c.argv, want)
    # the Pro with the OBD's rows only: each skipped, naming the Pro's row
    g = _wjam_group(_wjam_settings(d, wican_board="wican_pro"))
    for c in g.checks:
        _chk, variant = want_v[c.id.replace("-canfail", "")]
        assert c.skip and ("wican_jammer_builds.pro_" + variant) in c.skip, (c.id, c.skip)
    try:
        _wjam_group(_wjam_settings(d, wican_jammer_trial_shared=d))
    except ValueError as e:
        assert "wican_jammer_trial_shared" in str(e), str(e)
    else:
        raise AssertionError("a trial folder without the script taken")
    # pinned, through stand-in pins
    co =os.path.join(d, "shared-9.9")
    tags = {"shared/bench": "9.9", "shared/wican_test_images": "9.9",
            "shared/test_image_tools": "9.9", "shared/x2_test_images": "9.9"}

    def read(name, path=None):
        if name not in tags:
            return keep[0](name, path)
        return {"tag": tags[name], "commit": "0" * 40, "digest": "0" * 64}

    def folder(name, path=None, start=None):
        if name not in B.WJAM_PINS:
            return keep[1](name, path, start)
        return os.path.join(co, *name.split("/"))
    P.read, P.folder = read, folder
    try:
        s = _wjam_settings(d, wican_jammer_trial_shared=None)
        g = _wjam_group(s)
        pin_script = os.path.join(co, "shared", *B.WJAM_SCRIPT)
        for c in g.checks:
            assert not c.skip and c.argv[0] == pin_script, (c.id, c.argv)
        jam =[c for c in g.checks if c.id.startswith(("jam-cap", "jam-boot"))]
        assert jam and not any("--dev" in c.argv for c in jam), [c.argv for c in jam]
        assert all("--dev" in c.argv for c in g.checks if c.id.startswith("jam-stop")), \
            [c.argv for c in g.checks]
        # the Pro, pinned: pro_jammer without --dev, its stop rows with it
        sp = _wjam_settings(d, wican_jammer_trial_shared=None, wican_board="wican_pro",
                            wican_jammer_builds=dict(WJAM_PRO_BUILDS))
        g = _wjam_group(sp)
        jam = [c for c in g.checks if c.id.startswith(("jam-cap", "jam-boot"))]
        assert jam and all(c.argv[c.argv.index("--build") + 1] ==
                           WJAM_PRO_BUILDS["pro_jammer"] and "--dev" not in c.argv
                           for c in jam), [c.argv for c in jam]
        stop = [c for c in g.checks if c.id.startswith("jam-stop")]
        assert stop and all(not c.skip and "--dev" in c.argv for c in stop), \
            [c.argv for c in stop]
        tags["shared/x2_test_images"] = "9.8"
        g = _wjam_group(s)
        assert all(c.skip and "shared/bench's tag" in c.skip for c in g.checks), \
            [c.skip for c in g.checks]
    finally:
        P.read, P.folder = keep
    # the judge
    J = B.wjam_judge
    cases = [  # (verdict, rc, can_fail, trial) -> want
        (("PASS", 0, False, False), Verdict.PASS),
        (("FAIL", 1, False, False), Verdict.FAIL),
        (("VOID", 1, False, False), Verdict.VOID),
        (("NOT-RUN", 1, False, False), Verdict.VOID),
        (("PASS", 1, False, False), Verdict.ERROR),
        (("FAIL", 0, False, False), Verdict.ERROR),
        (("FAIL", 0, True, False), Verdict.PASS),
        (("PASS", 1, True, False), Verdict.FAIL),
        (("FAIL", 1, True, False), Verdict.ERROR),
        (("VOID", 1, True, False), Verdict.VOID),
        (("PASS", 0, False, True), Verdict.VOID),
        (("FAIL", 0, True, True), Verdict.VOID),
        (("FAIL", 1, False, True), Verdict.FAIL)]
    for (v, rc, cf, tr), want in cases:
        # DONE's fields are its line's text (trial_wjam_32923be1)
        r = J(cf, tr)(_wjam_run(v, rc, problems=["p1"], records={
            "elapsed_us": "3000123", "over_deadline_us": "-465",
            "ack_latency_s": 0.0494, "x": "y", "flag": True}))
        assert r.verdict == want, ((v, rc, cf, tr), r.verdict, r.detail)
        if want in (Verdict.PASS, Verdict.FAIL):
            f = {k: x.value for k, x in r.figures.items()}
            assert f == {"elapsed_us": 3000123, "over_deadline_us": -465,
                         "ack_latency_s": 0.0494}, f
    r = J(False, False)(_run("RESULT: PASS\n", rc=0, files={B.WJAM_RESULT: json.dumps(
        {"verdict": "PASS", "problems": [],
         "detail": {"records": {}, "last_offset_s": -0.0039}})}))
    assert r.verdict == Verdict.PASS and \
        r.figures["last_offset_s"].value == -0.0039, (r.verdict, r.figures)
    r = J(False, False)(_wjam_run("PASS", 0, log="RESULT: FAIL\n"))
    assert r.verdict == Verdict.ERROR, (r.verdict, r.detail)
    r = J(False, False)(_run("REFUSED: lock\nRESULT: NOT-RUN\n", rc=2))
    assert r.verdict == Verdict.ERROR and "refused" in r.detail, r.detail
    r = J(False, False)(_run("RESULT: PASS\n", rc=0))
    assert r.verdict == Verdict.ERROR, (r.verdict, "a PASS with no result.json")
    run = _wjam_run("PASS", 0)
    run.rc = None
    assert J(False, False)(run).verdict == Verdict.ERROR
    # the WiCAN's image at the release
    rd = os.path.join(d, "run")
    assert "no w-jammer check loaded" in B.wjam_image(rd), B.wjam_image(rd)
    ban = lambda e: {"project": "wican_jammer_NOT_FOR_VEHICLE", "elf": e}
    _wjam_result(rd, "jam-stop-a", {"flash": {"rc": 0},
                                    "identity": {"banner": ban("a" * 64)}})
    assert "elf=" + "a" * 64 in B.wjam_image(rd), B.wjam_image(rd)
    _wjam_result(rd, "jam-boot-silence", {
        "flash": {"rc": 0}, "identity": {"banner": ban("b" * 64)},
        "boots": [{"banner": ban("b" * 64)}, {"banner": ban("c" * 64)}]})
    _wjam_result(rd, "jam-cap", {"flash": {"rc": 0},
                                 "identity": {"banner": ban("d" * 64)}})
    _wjam_result(rd, "jam-cap-canfail", {"supply_entry": {}})
    t = B.wjam_image(rd)
    assert "elf=" + "c" * 64 in t and "jam-boot-silence" in t, t
    _wjam_result(rd, "jam-boot-silence-canfail", {"flash": {"rc": 1}})
    t = B.wjam_image(rd)
    assert "UNKNOWN" in t and "jam-boot-silence-canfail" in t, t
    end = B.wjam_end(lambda b, i, c, l: {"ok": True, "detail": "x2 step"}, "x2")
    out = end("x2", None, {"run_dir": rd}, d)
    assert out["ok"] is True and out["detail"].startswith("x2 step; WiCAN image: "), out
    assert end("wican", None, {"run_dir": rd}, d)["detail"] == "x2 step"
    assert "no w-jammer check" in end("x2", None, None, d)["detail"]


def _busoff_group(s):
    return next(g for g in B.bench(s).groups if g.name == "b-busoff")


PRERULE_SHA = "d5fdd8eb" + "5" * 56


def test_l3_order_checks():
    """M7 part (3) (the charge-interposer reviewer's design acceptance,
    2026-12-07): b-witness/l3-order right after hold12, running
    bench_drivers/bench_l3_order.py run with the X2's port, the pinned L3
    stimulus ({madhouse_artifacts}/l3_stimulus.txt), 3 replays and its
    output file, script_judge. Group b-prerule right after b-witness,
    holding the lock: with no settings prerule_builds its check
    l3-order-prerule is skipped (the reason names the setting) and the
    group names the witness; with prerule_builds the group's image is
    witness_prerule, from that build's folder, its expect the build's ELF
    hash, not idle-safe, its note naming it the pre-rule build, and the
    check the same argv with --record-only, recorded_judge. A pre-rule
    build whose app bytes are not its entry's is refused."""
    s = _settings()
    b = B.bench(s)
    names = [g.name for g in b.groups]
    assert names.index("b-prerule") == names.index("b-witness") + 1, names
    w = next(g for g in b.groups if g.name == "b-witness")
    ids = [c.id for c in w.checks]
    assert ids.index("l3-order") == ids.index("hold12") + 1, ids
    c = w.checks[ids.index("l3-order")]
    want = ["{interposer_code}/bench_drivers/bench_l3_order.py", "run", "--port",
            "{serial_port}", "--stimulus", "{madhouse_artifacts}/l3_stimulus.txt",
            "--replays", "3", "--out", "{outdir}/l3-order.txt"]
    assert c.argv == want and c.judge is B.script_judge and c.python \
        and c.cls == "wallclock" and not c.skip, (c.argv, c.judge)
    g = next(x for x in b.groups if x.name == "b-prerule")
    assert g.needs_lock and g.image == "witness" and len(g.checks) == 1 \
        and g.checks[0].id == "l3-order-prerule" and g.checks[0].skip \
        and "prerule_builds" in g.checks[0].skip, (g.image, g.checks[0].skip)
    assert B.PRERULE_IMAGE not in b.images, sorted(b.images)
    root = os.path.join(TMP, "prerule")
    scratch_dir.remove(root)
    try:
        d = _idf_build(os.path.join(root, "pre"), "witness", PRERULE_SHA,
                       version="v0.0-1-g92906743")
        with open(os.path.join(d, "interposer_witness.bin"), "rb") as f:
            app_sha = hashlib.sha256(f.read()).hexdigest()
        pin = {"dir": d, "build": "witness-92906743", "elf_sha256": PRERULE_SHA,
               "app_sha256": app_sha}
        t = dict(s, prerule_builds={"witness": pin})
        b = B.bench(t)
        g = next(x for x in b.groups if x.name == "b-prerule")
        im = b.images[B.PRERULE_IMAGE]
        assert g.image == B.PRERULE_IMAGE and im.expect == PRERULE_SHA[:8] \
            and im.idle_safe is False and im.note.startswith("pre-rule build: ") \
            and all(p.startswith(d) for _o, p in im.params["files"]), \
            (g.image, im.expect, im.idle_safe, im.note)
        assert b.images["witness"].expect != im.expect
        c = g.checks[0]
        assert not c.skip and c.judge is B.recorded_judge \
            and c.argv == want[:-2] + ["--record-only", "--out",
                                       "{outdir}/l3-order-prerule.txt"], (c.argv, c.judge)
        validate(b, t, builtin_flashers=("esptool",))
        bad = dict(t, prerule_builds={"witness": dict(pin, app_sha256="f" * 64)})
        try:
            B.bench(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("a pre-rule build with other app bytes not refused")
    finally:
        scratch_dir.remove(root)


def test_no_fidelity_checks():
    """Spec 12 "9.1"'s simulator fidelity checks moved to shared/models with
    the models (the charge-interposer reviewer's batch, 2026-12-28): no group
    m-fidelity, and no check in the three suites runs a removed sim_fidelity
    file or pack.py; no KNOWN-FAIL names m-fidelity. (From 2026-12-08 to
    2026-12-28 group m-fidelity ran the four fid- checks and fid-reference,
    and the harness suite sim_fidelity_test.py and sim_fidelity_mutations.py.)"""
    s = _settings()
    suites = {"emulated": B.emulated(s), "bench": B.bench(s), "harness": B.harness(s)}
    names = [g.name for g in suites["emulated"].groups]
    assert "m-fidelity" not in names, names
    gone = ("sim_fidelity", "pack.py")
    left = [(n, c.id) for n, su in suites.items() for g in su.groups
            for c in g.checks
            if any(x in a for a in c.argv for x in gone)]
    assert not left, left
    kf = [k.id for su in suites.values() for k in su.known_fails
          if k.id.startswith("m-fidelity/")]
    assert not kf, kf


def test_hold_phases_check():
    """Spec 9's hold over the phases of the load's return (the
    charge-interposer reviewer, 2026-12-29): one check of the emulated suite,
    with no link delay, in a group of build checks alone, so the runner puts
    it in build.slice, judged by script_judge."""
    s = _settings()
    got = [(g, c) for g in B.emulated(s).groups for c in g.checks
           if any("hold_phases" in a for a in c.argv)]
    assert len(got) == 1, got
    g, c = got[0]
    assert (g.name, c.id) == ("l-emulated", "hold-phases"), (g.name, c.id)
    assert c.argv == ["{interposer_code}/hold_phases.py", "--link-ms", "0"], c.argv
    assert g.host == "local" and not g.needs_lock, (g.host, g.needs_lock)
    assert all(x.cls == "build" for x in g.checks), [x.cls for x in g.checks]
    assert c.judge is B.script_judge and not c.skip, c


def _phases_edit(**kw):
    def f(s):
        for g in s.groups:
            for c in g.checks:
                if c.id == "hold-phases":
                    for k, v in kw.items():
                        setattr(c, k, v)
    return f


def _phases_gone(s):
    for g in s.groups:
        g.checks[:] = [c for c in g.checks if c.id != "hold-phases"]


def _fid_back(s):
    g = next(x for x in s.groups if x.name == "m-host")
    s.groups.insert(s.groups.index(g) + 1, B.Group(
        "m-fidelity", host=g.host, ship=g.ship, checks=[
            B.Check("fid-hold-dither", ["sim_fidelity_check.py", "B3"],
                    python=True)]))


def test_busoff_checks():
    """Spec 9 "Vehicle-side bus-off", group b-busoff (the charge-interposer
    reviewer's check form, 2026-12-07): after w-jammer, holding the lock,
    the X2 on the bridge. busoff-veh then busoff-veh-canfail, each a
    wall-clock CaseOn check (WICAN_SUPPLY) running
    bench_drivers/bench_busoff_veh.py run with the X2's port, the pinned
    checkout, the wican_test_images pin's tag, the jammer row from
    settings, the WiCAN settings, the suite's role and {outdir}/busoff_veh;
    --control on the can-fail only; script_judge. Skipped with the reason
    with no pins, a pin off shared/bench's tag, no jammer row, no settings
    path, or a trial folder (only the pinned row is loaded). The release
    names the WiCAN's image from b-busoff's result after w-jammer's."""
    d = os.path.join(TMP, "busoff")
    scratch_dir.remove(d)
    os.makedirs(d)
    b = B.bench(_settings())
    names = [x.name for x in b.groups]
    assert names.index("b-busoff") == names.index("w-jammer") + 1, names
    assert [c.id for c in _busoff_group(_settings()).checks] == \
        ["busoff-veh", "busoff-veh-canfail"]
    # a trial folder: skipped, never run on a trial's script
    g = _busoff_group(_wjam_settings(d))
    assert all(c.skip and "trial" in c.skip for c in g.checks), [c.skip for c in g.checks]
    P = B.shared_pin
    keep = (P.read, P.folder)
    co = os.path.join(d, "shared-9.9")
    tags = {"shared/bench": "9.9", "shared/wican_test_images": "9.9",
            "shared/test_image_tools": "9.9", "shared/x2_test_images": "9.9"}

    def read(name, path=None):
        if name not in tags:
            return keep[0](name, path)
        return {"tag": tags[name], "commit": "0" * 40, "digest": "0" * 64}

    def folder(name, path=None, start=None):
        if name not in B.WJAM_PINS:
            return keep[1](name, path, start)
        return os.path.join(co, *name.split("/"))
    P.read, P.folder = read, folder
    try:
        s = _wjam_settings(d, wican_jammer_trial_shared=None)
        b = B.bench(s)
        g = next(x for x in b.groups if x.name == "b-busoff")
        assert g.needs_lock and g.image == "bridge", (g.needs_lock, g.image)
        for c in g.checks:
            cf = c.id.endswith("-canfail")
            assert not c.skip, (c.id, c.skip)
            assert c.supply == B.WICAN_SUPPLY and c.python and c.cls == "wallclock" \
                and c.timeout_s >= 600 and c.judge is B.script_judge, c.id
            want = ["{interposer_code}/bench_drivers/bench_busoff_veh.py", "run",
                    "--port", "{serial_port}", "--shared", os.path.join(co, "shared"),
                    "--pin-tag", "9.9", "--jammer-build", WJAM_BUILDS["jammer"],
                    "--wican-settings", s["wican_jammer_settings"],
                    "--wican-board", "wican_v3", "--role", B.ROLE,
                    "--out", "{outdir}/busoff_veh"] + (["--control"] if cf else [])
            assert c.argv == want, (c.id, c.argv, want)
        # the settings' wican_board, for the driver's B11 check, and the
        # Pro's pinned jammer row, pro_jammer (the charge-interposer
        # reviewer's batch of 2026-12-13 (3))
        gp = _busoff_group(dict(s, wican_board="wican_pro", wican_jammer_builds=dict(
            WJAM_BUILDS, **WJAM_PRO_BUILDS)))
        for c in gp.checks:
            assert not c.skip and \
                c.argv[c.argv.index("--wican-board") + 1] == "wican_pro" and \
                c.argv[c.argv.index("--jammer-build") + 1] == \
                WJAM_PRO_BUILDS["pro_jammer"], (c.skip, c.argv)
        # the Pro with the OBD's rows only: skipped, naming the Pro's row
        gp = _busoff_group(dict(s, wican_board="wican_pro"))
        assert all(c.skip and "wican_jammer_builds.pro_jammer" in c.skip
                   for c in gp.checks), [c.skip for c in gp.checks]
        validate(b, s, builtin_flashers=("esptool",))
        for bad, why in ((dict(wican_jammer_builds={"stop_a_only": "x"}),
                          "wican_jammer_builds.jammer"),
                         (dict(wican_jammer_settings=None), "wican_jammer_settings")):
            g = _busoff_group(_wjam_settings(d, wican_jammer_trial_shared=None, **bad))
            assert all(c.skip and why in c.skip for c in g.checks), \
                (why, [c.skip for c in g.checks])
        tags["shared/wican_test_images"] = "9.8"
        g = _busoff_group(s)
        assert all(c.skip and "shared/bench's tag" in c.skip for c in g.checks), \
            [c.skip for c in g.checks]
    finally:
        P.read, P.folder = keep
    # the release: b-busoff's banner after w-jammer's
    rd = os.path.join(d, "run")
    ban = lambda e: {"project": "wican_jammer_NOT_FOR_VEHICLE", "elf": e}
    _wjam_result(rd, "jam-boot-silence", {"flash": {"rc": 0},
                                          "identity": {"banner": ban("a" * 64)}})
    p = os.path.join(rd, "b-busoff", "busoff-veh-canfail", "busoff_veh")
    os.makedirs(p)
    with open(os.path.join(p, "result.json"), "w") as f:
        json.dump({"verdict": "PASS", "detail": {"flash": {"rc": 0, "line": "FLASHED x"},
                                                 "identity": {"banner": ban("e" * 64)}}}, f)
    t = B.wjam_image(rd)
    assert "elf=" + "e" * 64 in t and "b-busoff/busoff-veh-canfail" in t, t


TESTS = [test_script_judge, test_recorded_judge, test_scenario_judge,
         test_corrupt_pin_judge, test_c12_judge, test_switch_pending_judge,
         test_host_bridge_judge,
         test_suites, test_interposer_images, test_x2_board_bootloader,
         test_list_build_images, test_idf_log_checks,
         test_boot_reset_checks, test_restart_stop_check, test_loop_pass_check,
         test_watchdog_check,
         test_mutant_wiring,
         test_identify, test_pycache_ignored,
         test_usb_baselines, test_usb_stops, test_reopen_skip,
         test_script_coverage, test_shared_bench_tests,
         test_harness_py_canfails, test_strict_port_on,
         test_vport_listen, test_bench_argv,
         test_scripts_in_tree, test_can_tools_record, test_runner_stage,
         test_m_lanes_host, test_idle_safe, test_adapters_by_role,
         test_x2_port_from_settings, test_reset_check_verdict, test_esptool_env,
         test_canchg_mode_hooks, test_canx2_slcan_hooks, test_wican_off_run,
         test_supply_plan, test_x2_test_images_identify, test_slcan_spi_identity,
         test_x2_test_image_flash_first, test_can_fail_timeouts,
         test_mcp_reset_build, test_wjam_checks, test_busoff_checks,
         test_l3_order_checks, test_no_fidelity_checks, test_hold_phases_check,
         test_mutants_restorable]


# ---- can-fail -----------------------------------------------------------
def _pass_all(run):
    return Result(Verdict.PASS, detail="mutant")


def _hb_unreported_pass(run):
    out = _ORIG["host_bridge_judge"](run)
    return [Result(Verdict.PASS, x.sub, detail=x.detail)
            if x.verdict == Verdict.ERROR else x for x in out]


def _hb_list_taken(run):
    """Any test-list ERROR taken as a list."""
    return [Result(Verdict.PASS, x.sub, detail=x.detail) if x.sub == "test-list" else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_unlisted_ignored(run):
    return [x for x in _ORIG["host_bridge_judge"](run)
            if not x.detail.startswith("not listed: ")]


def _hb_missing_as_fail(run):
    """The reading before (B): a listed test with no result line is FAIL."""
    return [Result(Verdict.FAIL, x.sub, detail=x.detail)
            if x.detail.startswith("no result") else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_exit_ignored(run):
    """The closing line's exit ignored: the OK line alone passes."""
    return [Result(Verdict.PASS, x.sub, detail=x.detail)
            if x.detail.endswith("its 'all checks OK' line too") else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_cased_whole_line(run):
    """The reading before the fix: a cased test needs a whole-test OK line."""
    saved = B.HB_CASED
    B.HB_CASED = {}
    try:
        return _ORIG["host_bridge_judge"](run)
    finally:
        B.HB_CASED = saved


def _hb_cased_quiet_ok(run):
    """A cased test's case with no OK line passes on exit 0."""
    return [Result(Verdict.PASS, x.sub, detail=x.detail)
            if x.sub in B.HB_CASED and x.detail.startswith("exit 0,") else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_unjudged_pass(run):
    """An L2 case with a check not judged passes."""
    return [Result(Verdict.PASS, x.sub, detail=x.detail)
            if x.sub.startswith("l2.") and x.verdict == Verdict.VOID else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_unjudged_unread(run):
    """The reading before 2026-12-05: the not-judged line unread, so the case
    is 'opened but never reported' (ERROR)."""
    return [Result(Verdict.ERROR, x.sub, detail="case opened but never reported")
            if x.sub.startswith("l2.") and x.verdict == Verdict.VOID else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_unjudged_hides_fail(run):
    """A NOT JUDGED line wins over a FAIL in the same case."""
    text = run.log_text()
    nj = set(re.findall(r"^--- l2: (\S+) ---\n(?:.*\n)*?NOT JUDGED", text, re.M))
    return [Result(Verdict.VOID, x.sub, detail=x.detail)
            if x.verdict == Verdict.FAIL and x.sub[3:] in nj else x
            for x in _ORIG["host_bridge_judge"](run)]


def _hb_any_failure_hides_l2(run):
    """Any 'N failure(s) in X' line, of any test, hides test_l2_bridge's exit."""
    text = run.log_text()
    out = _ORIG["host_bridge_judge"](run)
    if re.search(r"^\d+ failure\(s\) in ", text, re.M):
        out = [x for x in out if x.sub != "test_l2_bridge"]
    return out


def _hb_list_from_results(text):
    """No list printed: the tests taken from the result lines (a list that
    can only agree with the run)."""
    names, why = _ORIG["_hb_list"](text)
    if why and why.startswith("no test list"):
        return sorted(set(re.findall(r"^(test_\w+): all checks OK", text, re.M))), None
    return names, why


def _hb_list_deduped(text):
    found = B.HB_LIST_RE.findall(text)
    if len(found) == 1:
        names = list(dict.fromkeys(found[0][1].split()))
        if names and len(names) != len(found[0][1].split()):
            return names, None
    return _ORIG["_hb_list"](text)


def _hb_list_first(text):
    """Two lists: the first taken."""
    found = B.HB_LIST_RE.findall(text)
    if len(found) > 1:
        return _ORIG["_hb_list"](text.split("\n", 1)[0] + "\n")
    return _ORIG["_hb_list"](text)


def _hb_list_count_ignored(text):
    found = B.HB_LIST_RE.findall(text)
    if len(found) == 1 and found[0][1].split():
        return _ORIG["_hb_list"]("host_bridge tests (%d): %s\n" % (
            len(found[0][1].split()), found[0][1]))
    return _ORIG["_hb_list"](text)


def _scen_not_exercised_fail(run):
    r = _ORIG["scenario_judge"](run)
    return Result(Verdict.FAIL, detail=r.detail) if r.verdict == Verdict.VOID else r


def _scen_ignores_rc(run):
    r = _ORIG["scenario_judge"](run)
    if r.verdict == Verdict.FAIL and "-> PASS" in r.detail:
        r.verdict = Verdict.PASS
    return r


def _c12_counts_c9(run):
    import re
    out = os.path.join(run.outdir, "%s.txt" % run.check.id)
    if not os.path.exists(out):
        return Result(Verdict.ERROR)
    text = open(out, encoding="utf-8").read()
    if re.search(r"<-- a DATASHEET line", text):
        return Result(Verdict.FAIL, detail="any DATASHEET line")
    return Result(Verdict.PASS)


def _wrap_suite(name, fn):
    def factory(settings):
        s = _ORIG[name](settings)
        fn(s)
        return s
    return factory


def _drop_requires(s):
    s.requires = None


def _no_shared_ship(s):
    for g in s.groups:
        if g.ship:
            g.ship = {k: v for k, v in g.ship.items() if k != "shared"}


def _no_fake_dir(s):
    for g in s.groups:
        for c in g.checks:
            if c.id == "host-bridge":
                c.env = {k: v for k, v in c.env.items() if k != "TWAI_FAKE_DIR"}


def _harness_files(root):
    return B.product_files(root) + ["charge-interposer/run_scenario.py"]


def _no_machine(root):
    return [p for p in B.product_files(root) if not p.endswith("machine.py")]


def _product_in_harness(s):
    s.product_files = B.product_files


def _no_chip(s):
    for im in s.images.values():
        im.params.pop("chip", None)


def _sim_into_harness(s):
    s.groups[0].checks.append(B.Check("sim.extra", ["run_scenario.py", "x"],
                                      python=True, cls="wallclock"))


def _mutant_into_emulated(s):
    s.groups[0].checks.append(B.Check("x-mutations", ["bash", "x_mutations.sh"]))


def _bare_skip(s):
    s.groups[-1].checks.append(B.Check("later", ["-"], skip="later"))


def _plain_judges(s):
    for g in s.groups:
        for c in g.checks:
            if c.judge is _ORIG["corrupt_pin_judge"]:
                c.judge = B.script_judge


def _identify_ignores_product(image, ctx, logdir, settings):
    I = B.bench_identify
    got, _p = I.read_7f7(settings, logdir, "t")
    if got is not None:
        return got
    got, _p = I.read_hello(settings, logdir, "t")
    if got is not None:
        return got
    return I.read_slcan(settings, logdir, "t")


# mutants of the X2 test-image tests (item 4)
def _slcan_raises(settings, logdir, tag):
    got = _ORIG["bench_identify.read_slcan"](settings, logdir, tag)
    if got is None:
        raise B.bench_identify.IdentifyError("nothing answered V or N")
    return got


def _slcan_unanchored(settings, logdir, tag):
    """read_slcan with V and N matched anywhere in the reply, not as the
    whole answer before its CR."""
    I = B.bench_identify
    s = I._serial(settings)
    got = {}
    try:
        s.write(b"\r")
        s.flush()
        I.time.sleep(0.3)
        s.read(4096)
        for cmd in (b"V", b"N"):
            s.write(cmd + b"\r")
            s.flush()
            I.time.sleep(0.4)
            got[cmd] = s.read(4096)
    finally:
        s.close()
    v = re.search(rb"V(\d{4})", got[b"V"])
    n = re.search(rb"N(\w{4})", got[b"N"])
    if v and n:
        return "slcan:V%s:N%s" % (v.group(1).decode(), n.group(1).decode())
    return None


# mutants of slcan_spi's identity read (test_slcan_spi_identity)
def _spi_read(v_re, n_re, compare=True, form=lambda g: b":".join(g)):
    """read_slcan with slcan_spi's identity parsed by v_re and n_re,
    compared or not, and formed by form; the V0101 read unchanged."""
    def read(settings, logdir, tag):
        I = B.bench_identify
        s = I._serial(settings)
        got = {}
        try:
            s.write(b"\r")
            s.flush()
            I.time.sleep(0.3)
            s.read(4096)
            for cmd in (b"V", b"N"):
                s.write(cmd + b"\r")
                s.flush()
                I.time.sleep(0.4)
                got[cmd] = s.read(4096)
        finally:
            s.close()
        v = re.search(v_re, got[b"V"])
        n = re.search(n_re, got[b"N"])
        if v and n and (not compare or v.groups() == n.groups()):
            return form(v.groups()).decode()
        v = re.search(rb"V(\d{4})\r", got[b"V"])
        n = re.search(rb"N(\w{4})\r", got[b"N"])
        if v and n:
            return "slcan:V%s:N%s" % (v.group(1).decode(), n.group(1).decode())
        return None
    return read


_SPI_OK = rb"(slcan_spi\w*_NOT_FOR_VEHICLE) (\S+) elf=([0-9a-f]{64})\r"
_SPI_A = rb"(?:^|[\r\n\x07])"
_SPI_V_OK, _SPI_N_OK = _SPI_A + rb"V0100 " + _SPI_OK, _SPI_A + rb"N" + _SPI_OK
_spi_v_only = _spi_read(_SPI_V_OK, _SPI_N_OK, compare=False)
_spi_any_name = _spi_read(
    _SPI_A + rb"V0100 (slcan_spi\w*) (\S+) elf=([0-9a-f]{64})\r",
    _SPI_A + rb"N(slcan_spi\w*) (\S+) elf=([0-9a-f]{64})\r")
_spi_any_elf = _spi_read(
    _SPI_A + rb"V0100 (slcan_spi\w*_NOT_FOR_VEHICLE) (\S+) elf=([0-9a-f]+)\r",
    _SPI_A + rb"N(slcan_spi\w*_NOT_FOR_VEHICLE) (\S+) elf=([0-9a-f]+)\r")
_spi_unanchored = _spi_read(_SPI_OK, _SPI_OK)
_spi_name_only = _spi_read(_SPI_V_OK, _SPI_N_OK, form=lambda g: g[0])


def _identify_unplaced_expected(image, ctx, logdir, settings):
    got = _ORIG["bench_identify.identify"](image, ctx, logdir, settings)
    return image.expect if got is None else got


def _identify_unplaced_raises(image, ctx, logdir, settings):
    got = _ORIG["bench_identify.identify"](image, ctx, logdir, settings)
    if got is None:
        raise B.bench_identify.IdentifyError("no image identify knows")
    return got


def _x2_trusts_expect(s):
    hook = s.identify

    def identify(image, ctx, logdir):
        if image.board == "x2":
            return image.expect
        return hook(image, ctx, logdir)
    s.identify = identify


def _x2_trusts_flash(s):
    """The X2 read off the board once; every later identify takes the
    image it is asked about as read (a flash taken as read back)."""
    hook, seen = s.identify, set()

    def identify(image, ctx, logdir):
        if image.board == "x2" and ctx.get("run_id") in seen:
            return image.expect
        seen.add(ctx.get("run_id"))
        return hook(image, ctx, logdir)
    s.identify = identify


import re as _re                                          # noqa: E402
_OLD_PRODUCT_RE = _re.compile(r"serial>.*\b(MODE|spec 2\.3)|^diag st=|"
                              r"\bfw=\d+ schema=\d+")
# schema 5 (spec 8.3): the tail read as schema 4's only, and as build= of
# any length
_FW_ONLY_PRODUCT_RE = _re.compile(r"serial>.*\b(MODE|spec 2\.3)|^diag st="
                                  r"|\bfw=\d+ schema=\d+|\bLOSS veh\("
                                  r"|bridged frames that missed the vehicle",
                                  _re.M)
_ANY_BUILD_PRODUCT_RE = _re.compile(r"serial>.*\b(MODE|spec 2\.3)|^diag st="
                                    r"|\b(?:build=[0-9a-f]+|fw=\d+) schema=\d+"
                                    r"|\bLOSS veh\("
                                    r"|bridged frames that missed the vehicle",
                                    _re.M)
_ORIG_SBC = B.bench_identify.serial_build_check


def _sbc_never(ids, schemas, serial):
    """serial_build_check that compares nothing"""
    return [], "not compared"


def _sbc_no_presence(ids, schemas, serial):
    """serial_build_check without the schema 5 rule that diag lines carry
    build="""
    sids, why = _ORIG_SBC(ids, schemas, serial)
    return sids, ("no build=" if why.startswith("MISMATCH") and not sids
                  else why)


_ORIG_SCRIPT = B.script_judge
def _target(attr):
    """(module, name) for a mutant attribute, "mod.name" or a name in
    bench_suite."""
    if "." in attr:
        mod, name = attr.split(".", 1)
        if mod == "self":
            return sys.modules[__name__], name
        return getattr(B, mod), name
    return B, attr


_ORIG = {n: getattr(B, n) for n in ("script_judge", "recorded_judge",
                                    "scenario_judge", "c12_judge",
                                    "switch_pending_judge", "corrupt_pin_judge",
                                    "host_bridge_judge", "emulated", "bench",
                                    "harness", "product_files")}
_ORIG["_hb_list"] = B._hb_list
_ORIG["_Build.mgroup"] = B._Build.mgroup
_ORIG["_Build.mpy"] = B._Build.mpy
_ORIG["M_LANES_HOSTS"] = B.M_LANES_HOSTS
_ORIG["esptool_env"] = B.esptool_env
_ORIG["canchg_mode.hooks"] = B.canchg_mode.hooks
_ORIG["canx2_slcan.hooks"] = B.canx2_slcan.hooks


def _x2_unwired(on_start, on_end, **kw):
    return on_start, on_end


def _x2_after_hook(on_start, on_end, **kw):
    X = B.canx2_slcan

    def s(b, img, ctx, logdir):
        if b != X.X2_BOARD:
            return on_start(b, img, ctx, logdir)
        theirs = X._call(on_start, b, img, ctx, logdir)
        return X._both(X.start(logdir), theirs)
    return s, on_end


def _x2_on_wican(on_start, on_end, **kw):
    return _ORIG["canx2_slcan.hooks"](on_start, on_end, board="wican", **kw)


def _x2_also_at_end(on_start, on_end, **kw):
    s, _e = _ORIG["canx2_slcan.hooks"](on_start, on_end, **kw)
    return s, _ORIG["canx2_slcan.hooks"](on_end, on_end, **kw)[0]


def _x2_failure_ignored(on_start, on_end, **kw):
    s, e = _ORIG["canx2_slcan.hooks"](on_start, on_end, **kw)

    def s2(b, img, ctx, logdir):
        out = s(b, img, ctx, logdir)
        out["ok"] = True
        return out
    return s2, e


def _x2_on_start_anyway(on_start, on_end, **kw):
    """The hook given run after a failed detach too (before the reviewer's
    fix of e284dd75)."""
    X = B.canx2_slcan

    def s(b, img, ctx, logdir):
        if b != X.X2_BOARD:
            return on_start(b, img, ctx, logdir)
        mine = X.start(logdir)
        return X._both(mine, X._call(on_start, b, img, ctx, logdir))
    return s, on_end


def _hooks_start_only(on_start, on_end, **kw):
    return _ORIG["canchg_mode.hooks"](on_start, on_end, **kw)[0], on_end


def _hooks_end_only(on_start, on_end, **kw):
    return on_start, _ORIG["canchg_mode.hooks"](on_start, on_end, **kw)[1]


def _hooks_on_wican(on_start, on_end, **kw):
    return _ORIG["canchg_mode.hooks"](on_start, on_end, board="wican", **kw)


def _esptool_unchecked(settings):
    argv = (settings.get("esptool") or {}).get("argv")
    return {} if argv is None else {B.ESPTOOL_ENV: json.dumps(argv)}


def _esptool_space_joined(settings):
    out = _ORIG["esptool_env"](settings)
    return out and {B.ESPTOOL_ENV: " ".join(settings["esptool"]["argv"])}


def _env_dropped_from(group, key):
    def fn(s):
        for g in s.groups:
            if g.name == group:
                for c in g.checks:
                    c.env.pop(key, None)
    return fn


# test_mcp_reset_build's mutants
def _mcp_build_dropped(s):
    c = _check(s, "mcp-reset")
    i = c.argv.index("--build")
    del c.argv[i:i + 2]


def _mcp_build_fixed(s):
    c = _check(s, "mcp-reset")
    c.argv[c.argv.index("--build") + 1] = "756d6714"


def _mcp_recorded(s):
    _check(s, "mcp-reset").judge = B.recorded_judge


# test_adapters_by_role's mutants: an adapter named by its identity again
def _keepalive_pcan_channel(s):
    _check(s, "keepalive-probe").argv += ["--pcan-channel", "{pcan_channel}"]


def _canchg_serial_env(s):
    _check(s, "rx-order").env["VTRUX_CANCHG_DEVICE"] = "{canchg_device}"


def _witness_by_channel(s):
    for g in s.groups:
        for c in g.checks:
            if "--diag-witness" in c.argv:
                c.argv[c.argv.index("--diag-witness") + 1] = "PCAN_USBBUS1"


def _charger_no_role(s):
    for g in s.groups:
        for c in g.checks:
            if "--charger-channel" in c.argv:
                i = c.argv.index("--charger-channel")
                del c.argv[i:i + 2]


# test_x2_port_from_settings's mutants: a port not the settings' again
def _reset_check_no_port(s):
    c = _check(s, "reset-check")
    i = c.argv.index("--port")
    c.argv = c.argv[:i] + c.argv[i + 2:]


def _reset_check_com3(s):
    c = _check(s, "reset-check")
    c.argv[c.argv.index("--port") + 1] = "COM3"


def _reset_check_recorded(s):
    _check(s, "reset-check").judge = B.recorded_judge


def _reset_check_skipped(s):
    _check(s, "reset-check").skip = "mutant"


def _other_port_hard(s):
    c = _check(s, "charger-silent")
    c.argv[c.argv.index("--port") + 1] = "/dev/ttyACM0"


def _restore_witness(s):
    c = _check(s, "restart-stop")
    if not c.skip:
        c.argv[c.argv.index("--restore") + 1] = "/images/witness"


def _restart_stop_always_skip(s):
    _check(s, "restart-stop").skip = "spec 2.3: mutant"


def _veh_restore_witness(s):
    c = _check(s, "veh-restart-stop")
    if not c.skip:
        c.argv[c.argv.index("--restore") + 1] = "/images/witness"


def _veh_always_skip(s):
    _check(s, "veh-restart-stop").skip = "spec 2.3 (restart: mutant"


def _veh_runs_charger_driver(s):
    c = _check(s, "veh-restart-stop")
    if not c.skip:
        c.argv[0] = c.argv[0].replace("bench_veh_restart_stop.py", "bench_restart_stop.py")


def _loop_restore_witness(s):
    c = _check(s, "loop-pass")
    if not c.skip:
        c.argv[c.argv.index("--restore") + 1] = "/images/witness"


def _loop_always_skip(s):
    _check(s, "loop-pass").skip = "spec 2.3 (watchdog T: mutant"


def _loop_bridge_image(s):
    c = _check(s, "loop-pass")
    if not c.skip:
        c.argv[c.argv.index("--image") + 1] = c.argv[c.argv.index("--restore") + 1]


def _loop_probe_only(s):
    c = _check(s, "loop-pass")
    if not c.skip:
        c.argv.append("--no-flash")


def _loop_script_judge(s):
    _check(s, "loop-pass").judge = B.script_judge


def _wd_restore_witness(s):
    c = _check(s, "watchdog")
    if not c.skip:
        c.argv[c.argv.index("--restore") + 1] = "/images/witness"


def _wd_always_skip(s):
    _check(s, "watchdog").skip = "spec 9 \"Bridge watchdog\": mutant"


def _wd_bridge_image(s):
    c = _check(s, "watchdog")
    if not c.skip:
        c.argv[c.argv.index("--image") + 1] = c.argv[c.argv.index("--restore") + 1]


def _wd_too_few_cycles(s):
    c = _check(s, "watchdog")
    if not c.skip:
        c.argv += ["--cycles", "2"]


def _wd_recorded_judge(s):
    _check(s, "watchdog").judge = B.recorded_judge


def _interposer_dir_images_first(variant, settings):
    if settings.get("images_dir") and settings.get("images_src"):
        return os.path.join(settings["images_dir"], settings["images_src"], variant)
    return _ORIG["_interposer_dir"](variant, settings)


def _port_positional(s):
    _check(s, "keepalive-probe").argv.append("/dev/serial/by-id/x2")


def _mgroup_always_madhouse(self, name, checks):
    return B.Group(name, host="madhouse", ship=self.ship, checks=checks)


def _mgroup_always_local(self, name, checks):
    return B.Group(name, host="local", ship=None, checks=checks)


def _mgroup_ships_locally(self, name, checks):
    return B.Group(name, host=self.m_host, ship=self.ship, checks=checks)


def _mpy_work_cwd(self, cid, argv, **kw):
    kw.setdefault("cwd", "{work}/code")
    return _ORIG["_Build.mpy"](self, cid, argv, **kw)
_ORIG["bench_identify.PRODUCT_RE"] = B.bench_identify.PRODUCT_RE
_ORIG["bench_identify.identify"] = B.bench_identify.identify
_ORIG["bench_identify.read_slcan"] = B.bench_identify.read_slcan
_ORIG["bench_identify.SPI_V_RE"] = B.bench_identify.SPI_V_RE
_ORIG["bench_identify.serial_build_check"] = _ORIG_SBC
_ORIG["bench_identify.SERIAL_BUILD_RE"] = B.bench_identify.SERIAL_BUILD_RE
_ORIG["self._PYCACHE_DROP"] = _PYCACHE_DROP
_ORIG["self.NO_ARGPARSE"] = NO_ARGPARSE
_ORIG["self._ARGV_PROBE"] = _ARGV_PROBE
_ORIG["_interposer_dir"] = B._interposer_dir
_ORIG["SELF_TESTS"] = B.SELF_TESTS
_ORIG["CAN_FAILS"] = B.CAN_FAILS
_ORIG["SHARED_BENCH_TESTS"] = B.SHARED_BENCH_TESTS
_ORIG["SHARED_BENCH_NOT_RUN"] = B.SHARED_BENCH_NOT_RUN
_ORIG["SHARED_BENCH"] = B.SHARED_BENCH
_ORIG["HARNESS_PY_CANFAILS"] = B.HARNESS_PY_CANFAILS
_ORIG["can_tools_info"] = B.can_tools_info
_ORIG["_stage_git_bundle"] = B._stage_git_bundle
_ORIG["_remove_at_exit"] = B._remove_at_exit
_ORIG["_STAGED"] = B._STAGED
_ORIG["scratch_dir.make"] = scratch_dir.make
_ORIG["_interposer_image"] = B._interposer_image
_ORIG["_idf_image"] = B._idf_image
_ORIG["_x2_params"] = B._x2_params
_ORIG["X2_BOARD"] = B.X2_BOARD
_ORIG["X2_LOAD_OFFS"] = B.X2_LOAD_OFFS
_ORIG["INTERPOSER_IDF"] = B.INTERPOSER_IDF
_ORIG["BOOT_RESETS"] = B.BOOT_RESETS
_ORIG["_md5"] = B._md5
_ORIG["_sha256"] = B._sha256
_ORIG["CAN_FAIL_TIMEOUTS"] = B.CAN_FAIL_TIMEOUTS
_ORIG["CAN_FAIL_TIMEOUT_S"] = B.CAN_FAIL_TIMEOUT_S


def _ct_unchecked():
    """The pin's folder recorded without the pin's checks."""
    p = B.can_tools_pin.pin()
    return {"repo": p["repo"], "commit": p["commit"],
            "folder": B.can_tools_pin.folder(p),
            "clone": os.path.normpath(os.environ.get("CAN_TOOLS_DIR", ""))}


def _ct_no_pin():
    r = _ORIG["can_tools_info"]()
    r.pop("commit", None)
    return r


def _ct_no_refusal():
    r = _ORIG["can_tools_info"]()
    r.pop("error", None)
    return r


def _bench_without_can_tools(s):
    info = s.code_info

    def no_ct(ctx):
        out = info(ctx)
        out.pop("can_tools", None)
        return out
    s.code_info = no_ct


def _drop_harness_check(cid):
    def fn(s):
        for g in s.groups:
            g.checks = [c for c in g.checks if c.id != cid]
    return fn


def _rc0_pass(run):
    """The pre-a25e judge: exit code 0 is PASS whatever was printed."""
    if run.rc == 0:
        return Result(Verdict.PASS, detail="rc=0")
    return _ORIG["script_judge"](run)


def _no_result_detail(run):
    """A PASS's detail without the script's RESULT line (before the
    reviewer's sweep ruling 1, 2026-11-21)."""
    r = _ORIG["script_judge"](run)
    if r.verdict == Verdict.PASS:
        r.detail = "rc=0"
    return r


def _any_fail_text(run):
    """A FAIL anywhere in the log beats a VOID line, as if a faulted arm's
    scorer lines were read (bench_vport before its "not judged" marking)."""
    if run.rc not in (0, None) and "FAIL" in run.log_text():
        return Result(Verdict.FAIL, detail="FAIL text")
    return _ORIG["script_judge"](run)


def _rc3_fail_beats_void(run):
    """The judge before 2026-12-02: on exit code 3, a FAIL line beside a
    VOID line is FAIL (bench_item3_66b97fdd's switch-loss, KNOWN-FAIL)."""
    if run.rc == 3 and re.search(r"^\s*FAIL\b", run.log_text(), re.M):
        return Result(Verdict.FAIL, detail="rc=3 FAIL line")
    return _ORIG["script_judge"](run)


def _rc3_no_lines_fail(run):
    """Exit code 3 with no verdict line is FAIL (the judge before
    2026-12-02)."""
    if run.rc == 3 and not run.log_text().strip():
        return Result(Verdict.FAIL, detail="rc=3")
    return _ORIG["script_judge"](run)


def _any_rc_is_fail(run):
    """Every exit code but 0 and 3 is FAIL, so a refused run (2) or a
    signal can match a KnownFail entry."""
    r = _ORIG["script_judge"](run)
    if r.verdict == Verdict.ERROR and run.rc is not None:
        r.verdict = Verdict.FAIL
    return r


def _rc3_detail_drops_fails(run):
    """A VOID on exit code 3 without its FAIL lines in the detail."""
    r = _ORIG["script_judge"](run)
    if run.rc == 3:
        r.detail = r.detail.split("; not judged")[0]
    return r


def _check(s, cid):
    return next(c for g in s.groups for c in g.checks if c.id == cid)


def _drop_baseline_dir(cid):
    def fn(s):
        c = _check(s, cid)
        i = c.argv.index("--baseline-dir")
        del c.argv[i:i + 2]
    return fn


def _baseline_from(cid, src):
    def fn(s):
        c = _check(s, cid)
        c.argv[c.argv.index("--baseline-dir") + 1] = "{outdir}/../" + src
    return fn


def _set_stop(cid, value):
    """value None drops --stop-s; otherwise sets it (adding it if absent)."""
    def fn(s):
        c = _check(s, cid)
        if "--stop-s" in c.argv:
            i = c.argv.index("--stop-s")
            del c.argv[i:i + 2]
        if value is not None:
            c.argv[1:1] = ["--stop-s", value]
    return fn


def _unskip(cid):
    def fn(s):
        _check(s, cid).skip = None
    return fn


def _skip_reason(cid, reason):
    def fn(s):
        _check(s, cid).skip = reason
    return fn


def _wrong_rate_check_back(s):
    """vport-listen-wrong-rate back as a second listen-step check (its argv
    without the arms that are gone, so the walk itself does not refuse)."""
    import copy
    g = next(g for g in s.groups if g.name == "b-vport")
    c = copy.deepcopy(_check(s, "vport-listen"))
    c.id = "vport-listen-wrong-rate"
    c.argv[c.argv.index("--listen-arms") + 1] = "idle"
    g.checks.append(c)


def _arm_lost(s):
    c = _check(s, "vport-listen")
    c.argv[c.argv.index("--listen-arms") + 1] = "no-ack,idle,flood-7F4,flood-649"


def _known_fail_back(s):
    s.known_fails = list(s.known_fails) + [B.KnownFail(
        "b-vport/vport-listen", "the wrong-rate KNOWN FAIL back")]


def _switch_loss_known_fail_back(s):
    s.known_fails = list(s.known_fails) + [B.KnownFail(
        "b-witness/switch-loss", "the switch-loss KNOWN FAIL back")]


def _flight_silence_a25e(s):
    """The a25e line: a value after the --pcan flag."""
    for g in s.groups:
        for c in g.checks:
            if c.id == "flight-silence":
                i = c.argv.index("--pcan")
                c.argv.insert(i + 1, "{pcan_channel}")

def _artifacts_script(s):
    """A bench check run from reverse-it's folder again (before port step 0)."""
    _check(s, "hold12").argv[0] = "{interposer_artifacts}/bench_hold12.py"


def _reverse_it_cwd(s):
    _check(s, "st.bench-vport").cwd = "{reverse_it}"


def _staged_art(s):
    for g in s.groups:
        if g.name == "m-mutants":
            g.ship = dict(g.ship, art="art")


def _missing_script(s):
    _check(s, "l2-mutations").argv[1] = "harness_checks/no_such_mutations.sh"


def _stage_kept(code):
    """The bundle as before 2026-10-31: a plain folder per commit, kept,
    no owner (here under TMP, not the system temp folder)."""
    repo = os.path.dirname(code)
    commit = subprocess.run(["git", "-C", repo, "rev-parse", "HEAD"],
                            capture_output=True, text=True,
                            check=True).stdout.strip()
    d = os.path.join(TMP, "runner-stage", "gitb-" + commit[:12])
    os.makedirs(d, exist_ok=True)
    subprocess.run(["git", "-C", repo, "bundle", "create",
                    os.path.join(d, "repo.bundle"), "HEAD"],
                   capture_output=True, check=True)
    return d, commit


class _NoStore(dict):
    def __setitem__(self, k, v):
        pass


def _make_no_prune(tool, start=None):
    d = scratch_dir.tool_dir(tool, start)
    os.makedirs(d, exist_ok=True)
    p = tempfile.mkdtemp(prefix="%d-" % os.getpid(), dir=d)
    with open(os.path.join(p, scratch_dir.OWNER), "w", encoding="utf-8") as f:
        json.dump(scratch_dir.owner_record(), f)
    return p


# test -> [(module attribute, replacement, what the mutant does)]
def _vport_left_safe(s):
    s.images["vport_bench"].idle_safe = True


def _bridge_marked_unsafe(s):
    s.images["bridge"].idle_safe = False


def _no_idle_safe_x2(s):
    s.idle_safe_images = {}


def _witness_idle_safe_image(s):
    s.idle_safe_images = {"x2": "witness"}


def _standing_back(s):
    s.standing_images = {"x2": "bridge"}


def _no_release_hook(s):
    s.on_end = None


# the WiCAN off between checks (spec 9, 2026-12-06)
def _off_wican_back(s):
    if "wican_man" not in s.images:
        s.images["wican_man"] = B.Image("wican_man", "esptool", {}, "x" * 64,
                                        board="wican")
    g = [x for x in s.groups if x.name == "b-bridge"][0]
    g.image = [g.image_list[0], "wican_man"]


def _off_checks_dropped(s):
    on_start, on_end = s.on_start, s.on_end

    def ok(hook):
        def fn(board, img, ctx, logdir):
            out = hook(board, img, ctx, logdir)
            return dict(out, ok=True)
        return fn
    s.on_start, s.on_end = ok(on_start), ok(on_end)


def _off_end_checks_dropped(s):
    on_end = s.on_end
    s.on_end = lambda board, img, ctx, logdir: dict(
        on_end(board, img, ctx, logdir), ok=True)


def _off_flasher_back(s):
    s.flashers["wican_usb"] = lambda *a, **k: dict(
        ok=False, phase="refused", recoverable=False, detail="stand-in")


def _off_state_placeholder(s):
    for g in s.groups:
        for c in g.checks:
            if "--wican-state" in c.argv:
                c.argv[c.argv.index("--wican-state") + 1] = "{wican_state}"


def _off_mode_recorded(s):
    info = s.code_info

    def fn(ctx):
        return dict(info(ctx), wican_mode="off (default)")
    s.code_info = fn


# the bench supply (the re-pin to shared/bench 2026.11.30; off only from
# 2026-12-06)
_ORIG["supply_plan"] = B.supply_plan
_ORIG["WICAN_SUPPLY"] = B.WICAN_SUPPLY
_ORIG["wican_off.supply_read"] = B.wican_off.supply_read
_ORIG["wican_off.check_settings"] = B.wican_off.check_settings
_ORIG["wican_off.RETIRED"] = B.wican_off.RETIRED


def _supply_none(s):
    s.supply = None


def _supply_cycle(s):
    s.groups[0].checks[0].supply = "cycle"


def _supply_case_on(s):
    g = next(x for x in s.groups if x.needs_lock)
    g.checks[0].supply = B.WICAN_SUPPLY


def _supply_fixed_off(s):
    from vtrux_bench.run.model import SupplyPlan
    s.supply = SupplyPlan(off=True)


def _plan_usb_always(settings):
    from vtrux_bench.run.model import SupplyPlan
    return SupplyPlan(volts=12.0, amps=0.2)


def _plan_unchecked(settings):
    from vtrux_bench.run.model import SupplyPlan
    return SupplyPlan(off=True)


MUTANTS = {
    "test_supply_plan": [
        ("supply_plan", _plan_usb_always, "the run powers the WiCAN"),
        ("supply_plan", _plan_unchecked, "the plan takes a retired setting"),
        ("WICAN_SUPPLY", CaseOn(12.0, 0.3), "the WiCAN's limit 0.3 A"),
        ("WICAN_SUPPLY", CaseOn(13.0, 0.2), "the WiCAN at 13 V"),
        ("WICAN_SUPPLY", "keep", "WICAN_SUPPLY not a CaseOn"),
        ("bench", _wrap_suite("bench", _supply_none), "the bench suite names no supply"),
        ("bench", _wrap_suite("bench", _supply_fixed_off),
         "a fixed off plan, not the callable of the settings"),
        ("bench", _wrap_suite("bench", _supply_cycle), "a bench check cycles the supply"),
        ("bench", _wrap_suite("bench", _supply_case_on),
         "a bench check is a CaseOn check already")],
    "test_wican_off_run": [
        ("wican_off.supply_read",
         lambda settings: (True, "supply: off, read by this step through the "
                           "supply service (stand-in)", {}),
         "the supply's read not made or not judged"),
        ("wican_off.check_settings", lambda settings: None,
         "a retired setting, or no USB IDs, taken"),
        ("wican_off.RETIRED", ("wican_mode",), "wican_state not retired"),
        ("bench", _wrap_suite("bench", _off_wican_back),
         "a group still carries the WiCAN"),
        ("bench", _wrap_suite("bench", _off_checks_dropped),
         "the WiCAN heard or on USB taken as ok"),
        ("bench", _wrap_suite("bench", _off_end_checks_dropped),
         "the end hook's checks ignored"),
        ("bench", _wrap_suite("bench", _no_release_hook),
         "no release hook (the WiCAN unchecked at the end)"),
        ("bench", _wrap_suite("bench", _off_flasher_back),
         "a WiCAN flasher kept"),
        ("bench", _wrap_suite("bench", _off_state_placeholder),
         "the drivers record the settings' wican_state"),
        ("bench", _wrap_suite("bench", _off_mode_recorded),
         "the record still names a WiCAN mode")],
    "test_mcp_reset_build": [
        ("bench", _wrap_suite("bench", _mcp_build_dropped),
         "mcp-reset given no --build"),
        ("bench", _wrap_suite("bench", _mcp_build_fixed),
         "mcp-reset's --build fixed at 756d6714 again"),
        ("bench", _wrap_suite("bench", _mcp_recorded),
         "mcp-reset judged as a recording (its VOID read PASS)")],
    "test_can_fail_timeouts": [
        ("CAN_FAIL_TIMEOUTS", {}, "cf.bench-vport back on 3600 s (run 69d8)"),
        ("CAN_FAIL_TIMEOUTS", {"bench_vport": 7200, "bench_c12": 7200},
         "another can-fail moved to 7200 s too"),
        ("CAN_FAIL_TIMEOUT_S", 1800, "every other can-fail on 1800 s")],
    "test_esptool_env": [
        ("esptool_env", lambda settings: {}, "esptool.argv never passed on"),
        ("esptool_env", _esptool_unchecked, "a malformed esptool.argv passed on"),
        ("esptool_env", _esptool_space_joined,
         "the argv passed space-joined, not as JSON"),
        ("bench", _wrap_suite("bench", _env_dropped_from("b-c12", B.ESPTOOL_ENV)),
         "one bench group's checks without it")],
    "test_adapters_by_role": [
        ("bench", _wrap_suite("bench", _keepalive_pcan_channel),
         "keepalive-probe passed the PCAN's channel again"),
        ("bench", _wrap_suite("bench", _canchg_serial_env),
         "a check given canchg's serial again"),
        ("bench", _wrap_suite("bench", _witness_by_channel),
         "the diag witness named by its PCAN channel"),
        ("bench", _wrap_suite("bench", _charger_no_role),
         "the charger's Innomaker with no role named")],
    "test_x2_port_from_settings": [
        ("bench", _wrap_suite("bench", _reset_check_no_port),
         "reset-check passes no --port (its COM3 again)"),
        ("bench", _wrap_suite("bench", _reset_check_com3),
         "reset-check given COM3"),
        ("bench", _wrap_suite("bench", _other_port_hard),
         "another check's --port a tty of its own"),
        ("bench", _wrap_suite("bench", _port_positional),
         "a by-id link written into a check's argv")],
    "test_reset_check_verdict": [
        ("bench", _wrap_suite("bench", _reset_check_recorded),
         "reset-check judged as a recording"),
        ("bench", _wrap_suite("bench", _reset_check_skipped),
         "reset-check skipped")],
    "test_idle_safe": [
        ("bench", _wrap_suite("bench", _vport_left_safe),
         "vport_bench left idle-safe"),
        ("bench", _wrap_suite("bench", _bridge_marked_unsafe),
         "the bridge marked not idle-safe"),
        ("bench", _wrap_suite("bench", _no_idle_safe_x2),
         "no idle-safe image for the X2"),
        ("bench", _wrap_suite("bench", _witness_idle_safe_image),
         "the witness named the X2's idle-safe image"),
        ("bench", _wrap_suite("bench", _standing_back),
         "a standing image named again")],
    "test_m_lanes_host": [
        ("_Build.mgroup", _mgroup_always_madhouse,
         "m_lanes_host local ignored: the m-lanes still over ssh"),
        ("_Build.mgroup", _mgroup_always_local,
         "the Windows settings' m-lanes moved off the ssh route"),
        ("_Build.mgroup", _mgroup_ships_locally,
         "a local m-lane still ships the copy"),
        ("_Build.mpy", _mpy_work_cwd,
         "a local m-check left in {work}/code"),
        ("M_LANES_HOSTS", ("madhouse", "local", "ssh", "", "Local", "madhouse-debian"),
         "any m_lanes_host taken")],
    "test_canchg_mode_hooks": [
        ("canchg_mode.hooks", _hooks_start_only,
         "the canchg end step left out of the bench suite's end hook"),
        ("canchg_mode.hooks", _hooks_end_only,
         "the canchg start step left out of the bench suite's start hook"),
        ("canchg_mode.hooks", _hooks_on_wican,
         "the canchg step on the WiCAN, not the X2")],
    "test_canx2_slcan_hooks": [
        ("canx2_slcan.hooks", _x2_unwired,
         "the canx2 detach left out of the bench suite's start hook"),
        ("canx2_slcan.hooks", _x2_after_hook,
         "the canx2 detach after canchg's step and the WiCAN's hook"),
        ("canx2_slcan.hooks", _x2_on_wican,
         "the canx2 detach on the WiCAN, not the X2"),
        ("canx2_slcan.hooks", _x2_also_at_end,
         "a canx2 step in the end hook too (nothing is put back)"),
        ("canx2_slcan.hooks", _x2_failure_ignored,
         "a failed canx2 detach not failing the X2's start hook"),
        ("canx2_slcan.hooks", _x2_on_start_anyway,
         "the rest of the X2's start hook run after a failed canx2 detach")],
    "test_script_judge": [
        ("script_judge", _pass_all, "passes everything"),
        ("script_judge", _rc0_pass,
         "rc 0 is PASS whatever it printed (a25e noread-boots)"),
        ("script_judge", _any_fail_text,
         "any FAIL text beats a VOID line (bench_vport's TEST FAULT, c40b)"),
        ("script_judge", _no_result_detail,
         "a PASS's detail without the RESULT line (usb-host's VOID boot "
         "count, sweep ruling 1)"),
        ("script_judge", _rc3_fail_beats_void,
         "rc 3: a FAIL line beside a VOID is FAIL (switch-loss KNOWN-FAIL, "
         "bench_item3_66b97fdd)"),
        ("script_judge", _rc3_no_lines_fail, "rc 3 with no lines is FAIL"),
        ("script_judge", _any_rc_is_fail,
         "rc 2 or a signal is FAIL, so a KnownFail can match it"),
        ("script_judge", _rc3_detail_drops_fails,
         "rc 3's detail drops the not-judged FAIL lines")],
    "test_usb_baselines": [
        ("bench", _wrap_suite("bench", _drop_baseline_dir("usb-host-close-ack")),
         "close-ack without --baseline-dir (a25e)"),
        ("bench", _wrap_suite("bench",
                              _drop_baseline_dir("usb-host-bridge-cycles")),
         "bridge-cycles without --baseline-dir (a25e)"),
        ("bench", _wrap_suite("bench", _baseline_from(
            "usb-host-noread-noack", "usb-host-baseline-ack")),
         "noread-noack reads the ACKed baseline"),
        ("bench", _wrap_suite("bench", _baseline_from(
            "usb-host-noread-ack", "usb-host-close-ack")),
         "noread-ack reads a later check's folder")],
    "test_usb_stops": [
        ("bench", _wrap_suite("bench", _set_stop("usb-host-noread-ack", None)),
         "noread-ack at the script's 240 s floor (4cdb)"),
        ("bench", _wrap_suite("bench",
                              _set_stop("usb-host-noread-noack", "240")),
         "noread-noack stops 240 s"),
        ("bench", _wrap_suite("bench",
                              _set_stop("usb-host-noread-ack", "480")),
         "noread-ack stops 480 s (700f VOID)"),
        ("bench", _wrap_suite("bench",
                              _set_stop("usb-host-noread-noack", "480")),
         "noread-noack stops 480 s"),
        ("bench", _wrap_suite("bench",
                              _set_stop("usb-host-bridge-cycles", "480")),
         "bridge-cycles stops 480 s"),
        ("bench", _wrap_suite("bench",
                              _set_stop("usb-host-close-ack", "480")),
         "a stop on a case that never stops reading")],
    "test_script_coverage": [
        ("SELF_TESTS", [n for n in B.SELF_TESTS if n != "bench_topology"],
         "bench_topology's self-test unlisted (4cdb)"),
        ("CAN_FAILS", [n for n in B.CAN_FAILS if n != "bench_switch_loss"],
         "bench_switch_loss's can-fail unlisted"),
        # a driver with no can-fail: bench_switch_errors, named here before,
        # has one since 30e24327 (2026-11-13), so the mutant only repeated a
        # listed name and survived (run e79d, 2026-11-14)
        ("CAN_FAILS", B.CAN_FAILS + ["bench_flight_silence"],
         "a listed can-fail the script does not have"),
        ("harness", _wrap_suite("harness", _drop_harness_check(
            "cf.bench-usb-host")), "listed, but the harness never runs it")],
    "test_shared_bench_tests": [
        ("SHARED_BENCH_TESTS", ["test_decode.py"], "test_run_core unlisted"),
        ("SHARED_BENCH_NOT_RUN", {}, "test_checkout_unchanged neither run nor ruled out"),
        ("SHARED_BENCH_NOT_RUN", dict(B.SHARED_BENCH_NOT_RUN, **{"test_run_core.py": "x"}),
         "a test both run and ruled out"),
        ("harness", _wrap_suite("harness", _drop_harness_check(
            "sb.test-decode-canfail")),
         "the harness drops test_decode --can-fail"),
        ("harness", _wrap_suite("harness", _drop_harness_check(
            "sb.test-run-core")), "the harness drops test_run_core"),
        ("harness", _wrap_suite("harness", _branch_shared_bench),
         "the shared/bench tests run from this clone's copy, not the pin"),
        ("SHARED_BENCH", os.path.join(os.path.dirname(HERE), "shared",
                                      "bench"),
         "the suite's shared/bench is this clone's copy, not the pin")],
    "test_harness_py_canfails": [
        ("HARNESS_PY_CANFAILS",
         [t for t in B.HARNESS_PY_CANFAILS if t != "scratch_run_test.py"],
         "scratch_run_test's can-fail unlisted"),
        ("HARNESS_PY_CANFAILS", B.HARNESS_PY_CANFAILS + ["sims_test.py"],
         "a listed can-fail the test does not have"),
        ("harness", _wrap_suite("harness", _drop_harness_check(
            "scratch-dir-test-canfail")),
         "listed, but the harness never runs it")],
    "test_reopen_skip": [
        ("bench", _wrap_suite("bench", _unskip("innomaker-rate-runs-reopen")),
         "the reopen case runs again (a25e, 4cdb)"),
        ("bench", _wrap_suite("bench", _skip_reason(
            "innomaker-rate-runs-reopen", "reviewer: later")),
         "a skip that does not name the 2026-10-14 defect")],
    "test_strict_port_on": [
        ("bench", _wrap_suite("bench", _drop_arg("powerup-round-noack",
                                                 "--strict-port")),
         "the no-ACKer power-up check judged by the Arduino baseline's rule "
         "(u <= 1), not T18's strict form"),
        ("bench", _wrap_suite("bench", _add_arg("powerup-round-noack",
                                                "--strict-port")),
         "--strict-port passed twice"),
        ("bench", _wrap_suite("bench", _add_arg("usb-host-baseline-noack",
                                                "--strict-port")),
         "a bench_usb_host line passes --strict-port"),
        ("bench", _wrap_suite("bench", _set_mode("powerup-round-noack",
                                                 "ack")),
         "no no-ACKer power-up check left to pin")],
    "test_vport_listen": [
        ("bench", _wrap_suite("bench", _wrong_rate_check_back),
         "a second listen-step check (vport-listen-wrong-rate) back"),
        ("bench", _wrap_suite("bench", _arm_lost),
         "vport-listen loses its stall arm"),
        ("bench", _wrap_suite("bench", _known_fail_back),
         "a b-vport known fail back")],
    "test_recorded_judge": [("recorded_judge", _pass_all, "passes everything")],
    "test_scenario_judge": [
        ("scenario_judge", _pass_all, "passes everything"),
        ("scenario_judge", _scen_ignores_rc, "ignores the exit code"),
        ("scenario_judge", _scen_not_exercised_fail, "NOT EXERCISED judged FAIL")],
    "test_corrupt_pin_judge": [
        ("corrupt_pin_judge", _pass_all, "passes everything"),
        ("corrupt_pin_judge", _ORIG_SCRIPT, "reads exit 1 as FAIL")],
    "test_mutant_wiring": [
        ("harness", _wrap_suite("harness", _plain_judges),
         "every mutant on the exit-code judge"),
        ],
    "test_identify": [
        ("bench_identify.PRODUCT_RE", _OLD_PRODUCT_RE,
         "PRODUCT_RE without re.M (the 00:30 form)"),
        ("bench_identify.PRODUCT_RE", _FW_ONLY_PRODUCT_RE,
         "the diag tail read as schema 4's fw= only (schema 5's build= not "
         "read)"),
        ("bench_identify.PRODUCT_RE", _ANY_BUILD_PRODUCT_RE,
         "build= taken with any number of hex digits, not 8"),
        ("bench_identify.serial_build_check", _sbc_never,
         "the serial build= not compared with the 0x7F7 build id"),
        ("bench_identify.serial_build_check", _sbc_no_presence,
         "schema 5 serial diag lines without build= taken"),
        ("bench_identify.SERIAL_BUILD_RE",
         _re.compile(r"\bbuild=([0-9a-f]{8}) schema=(\d+)"),
         "build= read from a diag line spliced onto another line"),
        ("bench_identify.identify", _identify_ignores_product,
         "identify goes on to SLCAN after a product reply")],
    "test_x2_test_images_identify": [
        ("bench_identify.read_slcan", _slcan_raises,
         "a board that answers no SLCAN read raises (the bench stops)"),
        ("bench_identify.read_slcan", _slcan_unanchored,
         "V and N matched anywhere in the reply (slcan_spi read as an SLCAN)"),
        ("bench_identify.PRODUCT_RE", _re.compile(r"serial> \S"),
         "any boot serial line taken as the product's (the jammer's banner)"),
        ("bench_identify.SPI_V_RE", _re.compile(rb"(?!)"),
         "slcan_spi's identity not read (the read before this change)")],
    "test_slcan_spi_identity": [
        ("bench_identify.SPI_V_RE", _re.compile(rb"(?!)"),
         "slcan_spi's identity not read"),
        ("bench_identify.read_slcan", _spi_v_only,
         "the identity taken from V alone, N not compared"),
        ("bench_identify.read_slcan", _spi_any_name,
         "a name without _NOT_FOR_VEHICLE taken"),
        ("bench_identify.read_slcan", _spi_any_elf,
         "an ELF hash of any length taken"),
        ("bench_identify.read_slcan", _spi_unanchored,
         "the identity matched anywhere in the answer"),
        ("bench_identify.read_slcan", _spi_name_only,
         "the image named without its version and ELF hash")],
    "test_x2_test_image_flash_first": [
        ("bench_identify.identify", _identify_unplaced_expected,
         "a board identify cannot place taken as the expected image"),
        ("bench_identify.identify", _identify_unplaced_raises,
         "a board identify cannot place stops the bench, not flashed"),
        ("bench", _wrap_suite("bench", _x2_trusts_expect),
         "the X2 taken to be on the group's image, not read"),
        ("bench", _wrap_suite("bench", _x2_trusts_flash),
         "a flash taken as read back (checks run on a flash that did not take)")],
    "test_c12_judge": [
        ("c12_judge", _pass_all, "passes everything"),
        ("c12_judge", _c12_counts_c9, "fails on C9's DATASHEET line")],
    "test_switch_pending_judge": [
        ("switch_pending_judge", _pass_all, "passes everything"),
        ("switch_pending_judge", _sp_no_result, "a missing RESULT line read as 0 and 0"),
        ("switch_pending_judge", _sp_flip("unaccounted, not 0"),
         "ACK's unaccounted count not judged"),
        ("switch_pending_judge", _sp_flip("outside 0.."), "NOACK's range not judged"),
        ("switch_pending_judge", _sp_flip("bridge= rose"),
         "bridge= above veh tx= not judged"),
        ("switch_pending_judge", _sp_flip("no deltas line"),
         "a phase's missing deltas not judged"),
        ("switch_pending_judge", _sp_void_as_fail, "a phase's Kvaser link VOID read as a FAIL")],
    "test_host_bridge_judge": [
        ("host_bridge_judge", _hb_unreported_pass,
         "an unreported L2 case passes"),
        ("host_bridge_judge", _hb_list_taken, "a bad test list taken"),
        ("host_bridge_judge", _hb_unlisted_ignored,
         "a result line for an unlisted test ignored"),
        ("host_bridge_judge", _hb_missing_as_fail,
         "a listed test with no result FAIL, not ERROR"),
        ("host_bridge_judge", _hb_exit_ignored,
         "a closing exit 2 ignored when the OK line is there"),
        ("host_bridge_judge", _hb_cased_whole_line,
         "a cased test needs a whole-test OK line"),
        ("host_bridge_judge", _hb_cased_quiet_ok,
         "a cased test's quiet case passes on exit 0"),
        ("host_bridge_judge", _hb_any_failure_hides_l2,
         "another test's failure line hides test_l2_bridge's exit"),
        ("host_bridge_judge", _hb_unjudged_pass,
         "an L2 case with a check not judged passes"),
        ("host_bridge_judge", _hb_unjudged_unread,
         "an L2 case's not-judged line unread (ERROR)"),
        ("host_bridge_judge", _hb_unjudged_hides_fail,
         "a NOT JUDGED line hides a FAIL in the same case"),
        ("_hb_list", _hb_list_from_results,
         "no list: the tests taken from the result lines"),
        ("_hb_list", _hb_list_deduped, "a name listed twice taken once"),
        ("_hb_list", _hb_list_first, "two lists: the first taken"),
        ("_hb_list", _hb_list_count_ignored, "a miscounted list taken")],
    "test_suites": [
        ("bench", _wrap_suite("bench", _drop_requires), "bench drops requires"),
        ("bench", _wrap_suite("bench", _switch_loss_known_fail_back),
         "the switch-loss known FAIL back (item 2, 2026-12-05)"),
        ("harness", _wrap_suite("harness", _sim_into_harness),
         "a wall-clock sim in harness"),
        ("emulated", _wrap_suite("emulated", _mutant_into_emulated),
         "a mutation script in emulated"),
        ("bench", _wrap_suite("bench", _bare_skip),
         "a skip with no spec item or ruling"),
        ("emulated", _wrap_suite("emulated", _unretire_build_check),
         "build-check run again after its 2a retirement"),
        ("bench", _wrap_suite("bench", _no_chip),
         "X2 images name no chip"),
        ("product_files", _harness_files, "run_scenario.py counted as product"),
        ("product_files", _no_machine, "machine.py left out of the product"),
        ("harness", _wrap_suite("harness", _product_in_harness),
         "the harness suite gated on the product digest"),
        ("emulated", _wrap_suite("emulated", _no_shared_ship),
         "madhouse gets no shared/ (port step 2b)"),
        ("emulated", _wrap_suite("emulated", _no_fake_dir),
         "host-bridge without TWAI_FAKE_DIR (port step 2b)")],
    "test_idf_log_checks": [
        ("bench", _wrap_suite("bench", _drop_witness_idf_log), "no idf-log on the witness"),
        ("bench", _wrap_suite("bench", _idf_log_flag_dropped),
         "idf-log run without --idf-log (total silence on a printing image)"),
        ("bench", _wrap_suite("bench", _truck_idf_log),
         "the truck's flight-silence weakened to --idf-log")],
    "test_restart_stop_check": [
        ("bench", _wrap_suite("bench", _restore_witness),
         "restart-stop restores another image than the group's bridge"),
        ("bench", _wrap_suite("bench", _restart_stop_always_skip),
         "restart-stop skipped with its setting there"),
        ("_interposer_dir", _interposer_dir_images_first,
         "the acceptance build's folder passed over for images_dir"),
        ("bench", _wrap_suite("bench", _veh_restore_witness),
         "veh-restart-stop restores another image than the group's bridge"),
        ("bench", _wrap_suite("bench", _veh_always_skip),
         "veh-restart-stop skipped with its setting there"),
        ("bench", _wrap_suite("bench", _veh_runs_charger_driver),
         "veh-restart-stop runs the charger side's driver"),
    ],
    "test_loop_pass_check": [
        ("bench", _wrap_suite("bench", _loop_restore_witness),
         "loop-pass restores another image than the group's bridge"),
        ("bench", _wrap_suite("bench", _loop_always_skip),
         "loop-pass skipped with its setting there"),
        ("bench", _wrap_suite("bench", _loop_bridge_image),
         "loop-pass measures the bridge image, not the looptime one"),
        ("bench", _wrap_suite("bench", _loop_probe_only),
         "loop-pass run as a probe (no flash, no build check)"),
        ("bench", _wrap_suite("bench", _loop_script_judge),
         "loop-pass judged as a pass/fail check, not a recording"),
    ],
    "test_watchdog_check": [
        ("bench", _wrap_suite("bench", _wd_restore_witness),
         "watchdog restores another image than the group's bridge"),
        ("bench", _wrap_suite("bench", _wd_always_skip),
         "watchdog skipped with its setting there"),
        ("bench", _wrap_suite("bench", _wd_bridge_image),
         "watchdog stalls the bridge image, not the looptime one"),
        ("bench", _wrap_suite("bench", _wd_too_few_cycles),
         "watchdog run with fewer cycles than the default"),
        ("bench", _wrap_suite("bench", _wd_recorded_judge),
         "watchdog judged as a recording, not pass/fail"),
    ],
    "test_boot_reset_checks": [
        ("bench", _wrap_suite("bench", _drop_truck_boot_reset), "no boot-reset-0x15 on the truck"),
        ("bench", _wrap_suite("bench", _boot_reset_no_app_line),
         "the bridge's boot-reset-0x15 without its banner line"),
        ("bench", _wrap_suite("bench", _boot_reset_truck_app_line),
         "the truck asked for a banner it never prints"),
        ("bench", _wrap_suite("bench", _boot_reset_recorded),
         "boot-reset-0x15 judged as a recording, never FAIL"),
        ("BOOT_RESETS", 5, "5 resets per image")],
    "test_list_build_images": [
        ("_interposer_image", _image_folder_pins,
         "the pins recomputed from the build folders, not the records'"),
        ("_interposer_image", _image_any_build,
         "a variant no listed build gives taken from another"),
        ("_interposer_image", _image_images_dir,
         "interposer_builds ignored, images from images_dir"),
        ("_sha256", lambda p: "0" * 64, "the app's sha256 not of its bytes")],
    "test_interposer_images": [
        ("_interposer_image", _image_never_refuses,
         "a folder that does not name its image is flashed anyway"),
        ("_interposer_image", _image_name_expect,
         "expect from the name, not the app's ELF hash"),
        ("INTERPOSER_IDF", "v5.4.1",
         "the interposer's images expected on ESP-IDF v5.4.1"),
        ("_md5", lambda p: "0" * 32, "md5 not of the file"),
        # shared/boards B10 (the charge-interposer reviewer, 2026-12-13)
        ("_interposer_image", _keep_own_boot,
         "the build's own bootloader loaded at 0x0"),
        ("X2_LOAD_OFFS", ("0x0", "0x8000", "0xe000", "0x10000"),
         "a build's 0x0 file required and loaded")],
    "test_x2_board_bootloader": [
        ("_interposer_image", _keep_own_boot,
         "the interposer build's own bootloader loaded at 0x0"),
        ("_idf_image", _idf_own_boot, "the idf test image's own bootloader loaded at 0x0"),
        ("_x2_params", _x2_params_no_board, "no board named (the core refuses the load)"),
        ("X2_BOARD", "wican_v3", "the WiCAN OBD's bootloader for the X2")],
    "test_pycache_ignored": [
        ("self._PYCACHE_DROP", ("charge-interposer/.gitignore",),
         "charge-interposer without its .gitignore")],
    "test_can_tools_record": [
        ("can_tools_info", lambda: {}, "nothing recorded"),
        ("can_tools_info", _ct_no_pin, "the pin's commit not recorded"),
        ("can_tools_info", _ct_unchecked,
         "the folder recorded without the pin's checks"),
        ("can_tools_info", _ct_no_refusal,
         "a refusal not recorded"),
        ("bench", _wrap_suite("bench", _bench_without_can_tools),
         "the bench record without the pin")],
    "test_scripts_in_tree": [
        ("bench", _wrap_suite("bench", _artifacts_script),
         "a bench driver run from {interposer_artifacts}"),
        ("harness", _wrap_suite("harness", _reverse_it_cwd),
         "a self-test with cwd {reverse_it}"),
        ("harness", _wrap_suite("harness", _staged_art),
         "the madhouse mutants shipping an art staging"),
        ("harness", _wrap_suite("harness", _missing_script),
         "a madhouse mutant naming a script the tree lacks")],
    "test_runner_stage": [
        ("_stage_git_bundle", _stage_kept,
         "the bundle in a kept per-commit folder outside runner-stage"),
        ("_remove_at_exit", lambda path: None,
         "the run folder never removed at exit"),
        ("_STAGED", _NoStore(),
         "a new bundle at every call for the same commit"),
        ("scratch_dir.make", _make_no_prune,
         "a killed run's folder never pruned")],
    "test_bench_argv": [
        ("bench", _wrap_suite("bench", _flight_silence_a25e),
         "flight-silence gives --pcan a value (the a25e line)"),
        ("self.NO_ARGPARSE", {"keepalive_probe.py", "bench_topology.py"},
         "a stale NO_ARGPARSE entry"),
        # was set() with keepalive_probe.py listed; it has argparse since
        # 2026-11-13, so the empty set is the real list now
        ("self.NO_ARGPARSE", {"keepalive_probe.py"},
         "keepalive_probe.py still listed without argparse"),
        ("self._ARGV_PROBE", _ARGV_PROBE.replace(
            "_done(_orig(self, args, namespace))", "_done(None)"),
         "the probe never parses"),
        ("self._ARGV_PROBE", _ARGV_PROBE.replace(
            "        setattr(m, n, _forbidden)", "        pass"),
         "the probe leaves serial, CAN and USB open"),
        ("self._ARGV_PROBE", _ARGV_PROBE.replace(
            "    if _inside:\n        return _orig_known(self, args, namespace)\n",
            ""),
         "parse_args's inner parse_known_args ends the probe (extras unchecked)")],
}


# the WiCAN jammer's bench checks (group w-jammer)
for _n in ("WJAM_CHECKS", "WJAM_PINNABLE", "wjam_judge", "_wjam_verdict",
           "wjam_shared", "wjam_image", "wjam_end", "_wjam_num",
           "WJAM_VARIANT_PREFIX", "wjam_variant"):
    _ORIG[_n] = getattr(B, _n)


def _wjam_exit_only(run, can_fail):
    return Result(Verdict.PASS if run.rc == 0 else Verdict.FAIL, detail="mutant")


def _wjam_shared_any_tag(settings):
    if settings.get(B.WJAM_TRIAL) is not None:
        return _ORIG["wjam_shared"](settings)
    try:
        dirs = [B.shared_pin.folder(n) for n in B.WJAM_PINS]
    except B.shared_pin.SharedPinError as e:
        return None, False, str(e)
    return os.path.dirname(dirs[0]), False, None


def _wjam_supply_keep(s):
    for c in next(g for g in s.groups if g.name == "w-jammer").checks:
        c.supply = "keep"


def _wjam_no_image(s):
    next(g for g in s.groups if g.name == "w-jammer").image = None


def _wjam_dropped(s):
    s.groups = [g for g in s.groups if g.name != "w-jammer"]


MUTANTS["test_wjam_checks"] = [
    ("WJAM_CHECKS", tuple(reversed(B.WJAM_CHECKS)),
     "the checks in reverse (the WiCAN left on stop_b_only)"),
    ("WJAM_CHECKS", (B.WJAM_CHECKS[1], B.WJAM_CHECKS[0]) + B.WJAM_CHECKS[2:],
     "stop_b_only first"),
    ("WJAM_PINNABLE", ("jammer", "stop_a_only"), "stop_a_only loaded without --dev"),
    ("WJAM_PINNABLE", (), "the pinned jammer loaded with --dev"),
    # the Pro, the charge-interposer reviewer's batch of 2026-12-13 (3)
    ("WJAM_PINNABLE", ("jammer",), "the Pro's pinned jammer loaded with --dev"),
    ("WJAM_PINNABLE", ("jammer", "pro_jammer", "pro_stop_a_only"),
     "the Pro's stop_a_only loaded without --dev"),
    ("WJAM_VARIANT_PREFIX", {"wican_v3": "", "wican_pro": ""},
     "the Pro given the OBD's rows"),
    ("wjam_variant", lambda settings, variant: "pro_" + variant,
     "the OBD given the Pro's rows"),
    ("wjam_judge", lambda can_fail, trial: (
        lambda run: _ORIG["_wjam_verdict"](run, can_fail)),
     "a trial's PASS kept as PASS"),
    ("_wjam_verdict", lambda run, can_fail: _ORIG["_wjam_verdict"](run, False),
     "a can-fail judged as a plain check"),
    ("_wjam_verdict", _wjam_exit_only, "the exit code alone, RESULT unread"),
    ("_wjam_num", lambda v: v if isinstance(v, (int, float)) else None,
     "DONE's text fields not figures, a flag taken as one"),
    ("_wjam_verdict", lambda run, can_fail: (lambda r: (
        r.figures.pop("last_offset_s", None), r)[1])(
            _ORIG["_wjam_verdict"](run, can_fail)),
     "the last error frame's offset not a figure"),
    ("wjam_shared", _wjam_shared_any_tag, "a pin at another tag than shared/bench's"),
    ("wjam_image", lambda run_dir: "WiCAN image: unknown",
     "the release names no elf="),
    ("bench", _wrap_suite("bench", _wjam_supply_keep),
     "the jammer checks not CaseOn checks"),
    ("bench", _wrap_suite("bench", _wjam_no_image), "w-jammer with no X2 image"),
    ("bench", _wrap_suite("bench", _wjam_dropped), "no w-jammer group")]
MUTANTS["test_wican_off_run"].append(
    ("wjam_end", lambda end, x2_board: end, "the release names no WiCAN image"))


# M7 part (3): b-witness/l3-order and group b-prerule
for _n in ("L3_ORDER_ARGS", "prerule_checks", "prerule_image"):
    _ORIG[_n] = getattr(B, _n)


def _l3_order_dropped(s):
    w = next(g for g in s.groups if g.name == "b-witness")
    w.checks = [c for c in w.checks if c.id != "l3-order"]


def _prerule_after_truck(s):
    g = next(x for x in s.groups if x.name == "b-prerule")
    s.groups.remove(g)
    s.groups.insert([x.name for x in s.groups].index("b-truck") + 1, g)


def _prerule_judged(settings, bpy):
    out = _ORIG["prerule_checks"](settings, bpy)
    for c in out:
        c.judge = B.script_judge
    return out


def _prerule_idle_safe(s):
    # on the built suite: prerule_image and bench()'s loop both mark it
    if B.PRERULE_IMAGE in s.images:
        s.images[B.PRERULE_IMAGE].idle_safe = True


MUTANTS["test_l3_order_checks"] = [
    ("L3_ORDER_ARGS", [x if x != "3" else "1" for x in B.L3_ORDER_ARGS],
     "one replay, not 3"),
    ("L3_ORDER_ARGS", [x for x in B.L3_ORDER_ARGS
                       if x not in ("--stimulus", "{madhouse_artifacts}/l3_stimulus.txt")],
     "the stimulus left to the driver's default"),
    ("prerule_checks", lambda settings, bpy: [
        bpy("l3-order-prerule", "bench_l3_order.py", B.L3_ORDER_ARGS,
            judge=B.recorded_judge)], "the pre-rule check without --record-only"),
    ("prerule_checks", _prerule_judged, "the pre-rule check judged by script_judge"),
    ("bench", _wrap_suite("bench", _prerule_idle_safe),
     "the pre-rule image marked idle-safe"),
    ("prerule_image", lambda settings: None, "the pre-rule build never read"),
    ("bench", _wrap_suite("bench", _l3_order_dropped), "no b-witness/l3-order"),
    ("bench", _wrap_suite("bench", _prerule_after_truck), "b-prerule after b-truck")]


# spec 12 "9.1": the fidelity checks moved to shared/models (2026-12-28)
for _n in ("EMULATED_KNOWN_FAILS", "HARNESS_PY_TESTS"):
    _ORIG.setdefault(_n, getattr(B, _n))
MUTANTS["test_no_fidelity_checks"] = [
    ("emulated", _wrap_suite("emulated", _fid_back), "an m-fidelity group back"),
    ("HARNESS_PY_TESTS", B.HARNESS_PY_TESTS + ["sim_fidelity_test.py"],
     "sim_fidelity_test.py back in the harness suite"),
    ("EMULATED_KNOWN_FAILS",
     [B.KnownFail("m-fidelity/fid-stale-soc", "spec 12 9.1 step (3)")],
     "an m-fidelity known fail back")]


# spec 9's hold over the phases of the load's return (2026-12-29)
MUTANTS["test_hold_phases_check"] = [
    ("emulated", _wrap_suite("emulated", _phases_gone),
     "hold-phases not in the emulated suite"),
    ("emulated", _wrap_suite("emulated", _phases_edit(cls="wallclock")),
     "hold-phases a wall-clock check, in bench.slice"),
    ("emulated", _wrap_suite("emulated", _phases_edit(
        argv=["{interposer_code}/hold_phases.py", "--link-ms", "20"])),
     "hold-phases on the simulators' link")]


# spec 9 "Vehicle-side bus-off" (group b-busoff)
for _n in ("BUSOFF_CHECKS", "busoff_checks", "wican_results"):
    _ORIG[_n] = getattr(B, _n)


def _busoff_supply_keep(s):
    for c in next(g for g in s.groups if g.name == "b-busoff").checks:
        c.supply = "keep"


def _busoff_no_image(s):
    next(g for g in s.groups if g.name == "b-busoff").image = None


def _busoff_dropped(s):
    s.groups = [g for g in s.groups if g.name != "b-busoff"]


def _busoff_board_fixed(settings):
    return _ORIG["busoff_checks"](dict(settings, wican_board="wican_v3"))


def _busoff_first(s):
    g = next(x for x in s.groups if x.name == "b-busoff")
    s.groups.remove(g)
    s.groups.insert(0, g)


MUTANTS["test_busoff_checks"] = [
    ("BUSOFF_CHECKS", (("busoff-veh", False), ("busoff-veh-canfail", False)),
     "the can-fail run without --control"),
    ("BUSOFF_CHECKS", (("busoff-veh", True), ("busoff-veh-canfail", True)),
     "the check run with --control"),
    ("busoff_checks", lambda settings: _ORIG["busoff_checks"](
        dict(settings, wican_jammer_trial_shared=None)),
     "a trial folder's settings run, not skipped"),
    ("wican_results", lambda: (x for x in _ORIG["wican_results"]()
                               if x[0].startswith("w-jammer")),
     "the release ignores b-busoff's banner"),
    ("bench", _wrap_suite("bench", _busoff_supply_keep), "the bus-off checks not CaseOn"),
    ("bench", _wrap_suite("bench", _busoff_no_image), "b-busoff with no X2 image"),
    ("bench", _wrap_suite("bench", _busoff_first), "b-busoff before w-jammer"),
    ("bench", _wrap_suite("bench", _busoff_dropped), "no b-busoff group"),
    ("busoff_checks", _busoff_board_fixed, "--wican-board fixed, not the settings'"),
    # the Pro, the charge-interposer reviewer's batch of 2026-12-13 (3)
    ("wjam_variant", lambda settings, variant: variant,
     "b-busoff loads the OBD's jammer row on the Pro")]
_ORIG["self.MUTANTS"] = MUTANTS
_ORIG["self._ORIG"] = _ORIG
MUTANTS["test_mutants_restorable"] = [
    ("self.MUTANTS", {"test_x": [("NOT_SAVED", None, "x")]},
     "a mutant whose attribute has no saved original"),
    ("self._ORIG", {k: v for k, v in _ORIG.items()
                    if k != "CAN_FAIL_TIMEOUTS"},
     "CAN_FAIL_TIMEOUTS not saved (the 1ce954e9 can-fail KeyError)"),
    ("self._ORIG", dict(_ORIG, CAN_FAIL_TIMEOUTS={}),
     "a saved original that is not the value in place")]


def main():
    global TMP
    # depth: its deepest git repo, ctp\ct (7 below the run folder), + 12
    # for .git\config (measured 2026-11-05 as can-tools-pin\can-tools, then
    # shortened with pycache-probe to pyc; scratch_dir)
    TMP = scratch_dir.make("bench-suite-test", depth=19)
    try:
        _main()
    finally:
        scratch_dir.remove(TMP)


def _main():
    can_fail = "--can-fail" in sys.argv[1:]
    bad = 0
    for t in TESTS:
        if not can_fail:
            try:
                t()
                print("ok    %s" % t.__name__)
            except Exception:
                bad += 1
                print("FAIL  %s\n%s" % (t.__name__, traceback.format_exc()[-800:]))
            continue
        for attr, repl, what in MUTANTS[t.__name__]:
            mod, name = _target(attr)
            setattr(mod, name, repl)
            try:
                t()
                bad += 1
                print("FAIL  %s survived: %s" % (t.__name__, what))
            except Exception as e:
                print("ok    %s caught: %s (%s: %s)" % (
                    t.__name__, what, type(e).__name__, str(e)[:80]))
            finally:
                setattr(mod, name, _ORIG[attr])
    n = sum(len(v) for v in MUTANTS.values()) if can_fail else len(TESTS)
    print("\n%d of %d %s" % (n - bad, n, "mutants caught" if can_fail
                              else "passed"))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
