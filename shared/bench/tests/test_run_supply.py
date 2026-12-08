"""Tests of the chain runner's bench supply calls (run/supply_run.py and
their places in run/engine.py), on the real protection service run in this
process on a simulated KA3005P (test_supply.py's Bench). No hardware.

    python -B shared/bench/tests/test_run_supply.py            every test
    python -B shared/bench/tests/test_run_supply.py --can-fail every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each test's mutant (the rule it guards
        switched off), which must make it FAIL
    python -B shared/bench/tests/test_run_supply.py NAME...     some tests

Written from DEVICES-SPEC K8, K8a and K9 (shared/main fd9556bb, with the K8
off run) and the K8 runner design the gen-inhibit reviewer approved on
2026-11-30, with the charge-interposer reviewer's read: the hand-release
call in bench_lock.py was cut, so it is not here. test_entry_first is from
that reviewer's send-back of the same day: a group's first check gets its
entry before the group's image identify. The test_cycles_* tests are from
K8's bullet of 2026-11-30 (shared/main c12fb630: a case may turn the output
off and on itself; the runner identifies the boards again before the next
case) and the gen-inhibit tester's runner design, accepted by the
gen-inhibit reviewer the same day with no guard for an undeclared cycle.

Each test makes a Bench (the simulated supply, its by-id link, a scratch
bench log and the service on its own socket) and runs a small suite of
python -c checks under the runner with that bench log and
supply = {"socket": ...}. The suite's role is the gen-inhibit tester's,
and the runner takes the lock under this process's pid, which is the pid
the service checks (K7). Where a test needs a board, it is a made-up one:
a file the suite's flasher writes, read by its identify hook only while
the simulated output is on (a board on the supply). Judges run in this
process and read the simulated supply directly. Linux only, like the
service.
"""

import glob
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from vtrux_bench import bench_lock as BL           # noqa: E402
from vtrux_bench.run import engine as E            # noqa: E402
from vtrux_bench.run import model as M             # noqa: E402
from vtrux_bench.run import record as R            # noqa: E402
from vtrux_bench.run import supply_run as SR       # noqa: E402
from vtrux_bench.run.model import (Check, Group, Image, Result, Suite,  # noqa: E402
                                   SuiteError, SupplyPlan, Verdict)
import _canmain_fixture                            # noqa: E402
import _scratch                                    # noqa: E402
import test_supply as TS                           # noqa: E402

PY = sys.executable
GI, CI = TS.GI, TS.CI
ME = os.getpid()
SCRATCH = _scratch.run_dir("run_supply") if TS.ENV == "linux" else None
CANMAIN = _canmain_fixture.install(SCRATCH) if SCRATCH else None
PLAN = SupplyPlan(volts=12.0, amps=0.2)
BD = {"wican": "not read: test", "x2": "not read: test"}


class Fail(Exception):
    pass


def check(cond, what):
    if not cond:
        raise Fail(what)


# ---- fixtures -----------------------------------------------------------
class Rig:
    """A Bench with its service started, a runs folder, and a made-up
    board on the supply."""

    n = 0

    def __init__(self):
        Rig.n += 1
        self.b = TS.Bench(holder=None).start()
        self.root = os.path.join(SCRATCH, "r%d" % Rig.n)
        os.makedirs(self.root)
        self.runs = os.path.join(self.root, "runs")
        self.board = os.path.join(self.root, "board.txt")
        self.flashes = []
        self.hooks = []

    @property
    def sim(self):
        return self.b.sim

    def settings(self, **kw):
        s = dict(runs_root=self.runs, hosts={"local": {"python": [PY, "-B"]}},
                 pause_poll_s=0.2, canmain_check=dict(CANMAIN),
                 wallclock_patterns=[], bench_lock_log=self.b.log,
                 supply={"socket": self.b.cfg["socket"]})
        s.update(kw)
        return s

    # the made-up board
    def flasher(self, im, params, settings, logdir):
        self.flashes.append(im.name)
        with open(self.board, "w") as f:
            f.write(im.expect)
        return {"ok": True}

    def identify(self, image, ctx, logdir):
        if not self.sim.out or not os.path.exists(self.board):
            return None
        with open(self.board) as f:
            return f.read()

    def on_start(self, board, image, ctx, logdir):
        self.hooks.append(("on_start", self.sim.out))
        return {"ok": True, "detail": "output %s" % ("on" if self.sim.out
                                                     else "off")}

    def suite(self, groups, supply=PLAN, image=False, **kw):
        if image:
            kw.update(images={"w1": Image("w1", "fake", expect="W1",
                                          board="wican")},
                      flashers={"fake": self.flasher}, identify=self.identify,
                      on_start=self.on_start)
        return Suite(name=kw.pop("name", "t"), role=GI, groups=groups,
                     supply=supply, **kw)

    def run(self, suite, settings=None, **kw):
        eng = E.Engine(suite, settings or self.settings(),
                       out=lambda *a: None, **kw)
        return eng, eng.run()

    def close(self):
        self.b.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def chk(cid, code="pass", **kw):
    return Check(cid, ["-c", code], python=True, timeout_s=60, **kw)


def sees(rig, on=True, vset=None, then=None):
    """A judge: PASS if the simulated output is as given while the check
    ends; `then` runs after, as the front panel or a fault would act."""
    def judge(run):
        good = rig.sim.out == on and (vset is None or
                                      abs(rig.sim.vset - vset) < 1e-6)
        detail = "out %s vset %s" % (rig.sim.out, rig.sim.vset)
        if then is not None:
            then()
        return Result(Verdict.PASS if good else Verdict.FAIL, detail=detail)
    return judge


def verdicts(rec):
    return {r["id"]: r["verdict"] for r in rec["results"]}


def detail(rec, rid):
    return [r for r in rec["results"] if r["id"] == rid][0].get("detail", "")


def journal(eng):
    p = os.path.join(eng.run_dir, "supply", "journal.jsonl")
    check(os.path.exists(p), "no supply/journal.jsonl in the run folder")
    return TS.entries(p)


def commands(entries):
    return [e["command"] for e in entries if e.get("kind") == "command"]


def first_lines(eng, name, n=3):
    with open(os.path.join(eng.run_dir, name)) as f:
        return [f.readline().rstrip("\n") for _ in range(n)]


def refused_start(rig, s, settings=None):
    """The run refused before its take: SuiteError, and no take in the log."""
    before = len(TS.entries(rig.b.log))
    try:
        rig.run(s, settings)
    except SuiteError as e:
        check(len(TS.entries(rig.b.log)) == before, "the log grew: %s"
              % TS.entries(rig.b.log)[before:])
        return str(e)
    raise Fail("the run was not refused")


# ---- the tests ----------------------------------------------------------
def test_need_plan():
    """A3: the settings name a supply and the suite has no Suite.supply:
    refused before the take, naming the key."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)], supply=None)
        e = refused_start(rig, s)
        check("Suite.supply" in e and "supply" in e, e)


def test_need_setting():
    """A3: a suite with Suite.supply and settings without the key: refused
    before the take."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)])
        st = rig.settings()
        del st["supply"]
        e = refused_start(rig, s, st)
        check("settings name no bench supply" in e, e)


def test_settings_keys():
    """A3: the supply setting is {"socket": path} and nothing else."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)])
        st = rig.settings(supply={"socket": rig.b.cfg["socket"], "volts": 12})
        e = refused_start(rig, s, st)
        check("unknown keys volts" in e, e)


def test_validate_supply():
    """A2: Check.supply is keep, cycle, cycles or an own setpoint; anything but keep
    only on a check of a group that holds the lock (never one that runs side
    by side in slots), and never in an off run."""
    with Rig() as rig:
        bad = [
            rig.suite([Group("g", [chk("a", supply="cycle")])]),
            rig.suite([Group("g", [chk("a", supply="cycles")])]),
            rig.suite([Group("g", [chk("a", supply="cycles")], needs_lock=True)],
                      supply=SupplyPlan(off=True)),
            rig.suite([Group("g", [chk("a", supply=SupplyPlan(11.0, 0.2))])]),
            rig.suite([Group("g", [chk("a", supply="cycle")], needs_lock=True)],
                      supply=SupplyPlan(off=True)),
            rig.suite([Group("g", [chk("a", supply="sometimes")],
                             needs_lock=True)]),
            rig.suite([Group("g", [chk("a", supply=SupplyPlan(-1, 0.2))],
                             needs_lock=True)]),
        ]
        for s in bad:
            try:
                M.validate(s, rig.settings())
                if isinstance(s.supply, SupplyPlan):
                    errs = M.plan_problems(s, s.supply)
                    check(errs, "not refused: %r" % [c.supply for g in s.groups
                                                      for c in g.checks])
                    continue
            except SuiteError:
                continue
            raise Fail("not refused: %r" % [c.supply for g in s.groups
                                             for c in g.checks])
        # a callable plan is checked at the start, before the take
        s = rig.suite([Group("g", [chk("a", supply="cycle")], needs_lock=True)],
                      supply=lambda settings: SupplyPlan(off=True))
        e = refused_start(rig, s)
        check("off run" in e, e)


def test_start():
    """B1: at the run's start, after the take, the K8 sequence (off, the
    setpoint, the limit, on, each read back, settled) before the start
    hooks, the identify and the first check."""
    with Rig() as rig:
        rig.sim.vset, rig.sim.iset = 5.0, 1.0
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS"}, verdicts(rec))
        check(rig.hooks == [("on_start", True)], "start hook saw %s" % rig.hooks)
        cmds = commands(journal(eng))
        check(cmds[:3] == ["OUT0", "VSET1:12.00", "ISET1:0.200"] and
              "OUT1" in cmds, cmds)
        check(rec["supply"]["calls"][1]["what"].startswith("power_up"),
              rec["supply"]["calls"][:2])


def test_start_off():
    """K8 off run: at its start the output off, read back, with no setpoint,
    no on and no settle."""
    with Rig() as rig:
        rig.sim.out = True              # left on at the front panel
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, False))],
                             needs_lock=True)], supply=SupplyPlan(off=True))
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS"}, verdicts(rec))
        cmds = commands(journal(eng))
        check(cmds and cmds[0] == "OUT0", cmds)
        check(not [c for c in cmds if c.startswith(("VSET", "ISET", "OUT1"))],
              cmds)


def test_start_stops():
    """C4: a refusal at the start (here K8b: protection off) stops the bench
    before the start hooks; every bench check NOT-RUN with the service's
    text."""
    with Rig() as rig:
        rig.sim.ovp = False
        rig.sim.protection_ignored = {"OVP"}
        s = rig.suite([Group("g", [chk("a"), chk("b")], needs_lock=True,
                             image="w1"),
                       Group("h", [chk("c")], needs_lock=True)], image=True)
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(set(v.values()) == {"NOT-RUN"}, v)
        check("protection" in detail(rec, "g/a"), detail(rec, "g/a"))
        check(rig.hooks == [], "start hooks ran: %s" % rig.hooks)
        check(rig.flashes == [], "flashed: %s" % rig.flashes)


def test_entry_mismatch():
    """C1: a keep entry that finds the output not in force (the setpoint
    changed at the front panel): that check NOT-RUN with the reading, the
    output cycled to the run's setpoint, the boards identified again, and
    the next check runs."""
    with Rig() as rig:
        def panel():
            rig.sim.vset = 11.0
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, then=panel)),
                                   chk("b"),
                                   chk("c", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v == {"g/a": "PASS", "g/b": "NOT-RUN", "g/c": "PASS"}, v)
        check("not in force at entry" in detail(rec, "g/b"), detail(rec, "g/b"))
        ids = [e for e in rec["events"] if e.get("kind") == "supply-identify"]
        check(ids and ids[0]["ok"], "boards not identified again: %s" % ids)


def test_entry_cycle():
    """B2: a check with supply "cycle": off, the run's setpoint and limit,
    on, settled, at its entry, then the boards identified again."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a"), chk("b", supply="cycle",
                                                 judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"}, verdicts(rec))
        cmds = commands(journal(eng))
        check(cmds.count("OUT1") == 2, cmds)
        ids = [e for e in rec["events"] if e.get("kind") == "supply-identify"]
        check(len(ids) == 1 and ids[0]["ok"], ids)


def test_entry_own():
    """B2: a check with its own setpoint is cycled to it at its entry."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", supply=SupplyPlan(11.0, 0.15),
                                       judge=sees(rig, True, 11.0))],
                             needs_lock=True)])
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS"}, (verdicts(rec), detail(rec, "g/a")))
        check("VSET1:11.00" in commands(journal(eng)), commands(journal(eng)))


def test_restore():
    """B2 (reading accepted 2026-11-30): after a check with its own
    setpoint, the next keep check cycles back to the run's setpoint,
    recorded as "restored", not as a mismatch."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", supply=SupplyPlan(11.0, 0.2)),
                                   chk("b", judge=sees(rig, True, 12.0))],
                             needs_lock=True)])
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"},
              (verdicts(rec), detail(rec, "g/b")))
        whats = [c["what"] for c in rec["supply"]["calls"]]
        check(whats.count("power_up 12.00 V, 0.200 A") == 2, whats)


def test_off_entry():
    """C2: in an off run each entry reads the output back off; found on,
    that check is NOT-RUN with the reading and the output goes off, read
    back, before the next check."""
    with Rig() as rig, panel_after_end(rig, "g/a"):
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, False)),
                                   chk("b"),
                                   chk("c", judge=sees(rig, False))],
                             needs_lock=True)], supply=SupplyPlan(off=True))
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v == {"g/a": "PASS", "g/b": "NOT-RUN", "g/c": "PASS"}, v)
        check("on at entry in an off run" in detail(rec, "g/b"), detail(rec, "g/b"))


class panel_after_end:
    """The front panel turns the output on just after check fid's end read
    (since 2026-12-06 every off-run check's end reads the output), so the
    next check's entry is the first read to find it on."""

    def __init__(self, rig, fid):
        self.rig, self.fid = rig, fid

    def __enter__(self):
        self.orig = SR.RunSupply.end_read
        rig, fid, orig = self.rig, self.fid, self.orig

        def end_read(sup, check, name):
            out = orig(sup, check, name)
            if name == fid:
                rig.sim.out = True
            return out
        SR.RunSupply.end_read = end_read
        return self

    def __exit__(self, *exc):
        SR.RunSupply.end_read = self.orig


def test_entry_stops():
    """C3: a recovery that fails (the cycle after a mismatch refused, K8b)
    stops the bench: the rest of the bench checks NOT-RUN with the text."""
    with Rig() as rig:
        def panel():
            rig.sim.out = False
            rig.sim.ovp = False
            rig.sim.protection_ignored = {"OVP"}
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, then=panel)),
                                   chk("b"), chk("c")], needs_lock=True),
                       Group("h", [chk("d")], needs_lock=True)])
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v == {"g/a": "PASS", "g/b": "NOT-RUN", "g/c": "NOT-RUN",
                    "h/d": "NOT-RUN"}, v)
        check("protection" in detail(rec, "g/b"), detail(rec, "g/b"))
        check("bench stopped" in detail(rec, "h/d"), detail(rec, "h/d"))


def test_entry_first():
    """K8, the gen-inhibit reviewer's send-back of 2026-11-30: the output
    found off at a group's start (here the front panel, between groups).
    The group's first check gets its entry before the group's image
    identify: that check NOT-RUN with the service's reading, the output
    cycled, the boards identified again, and the group's next check runs.
    The identify does not fail first, and nothing is flashed."""
    with Rig() as rig:
        def panel():
            rig.sim.out = False
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, then=panel))],
                             needs_lock=True),
                       Group("h", [chk("b"),
                                   chk("c", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v == {"g/a": "PASS", "h/b": "NOT-RUN", "h/c": "PASS"},
              (v, detail(rec, "h/b")))
        check("not in force at entry" in detail(rec, "h/b") and
              "output off" in detail(rec, "h/b"), detail(rec, "h/b"))
        check(rig.flashes == ["w1"], "flashes: %s" % rig.flashes)
        kinds = [e.get("kind") for e in rec["events"]
                 if e.get("group") == "h" or e.get("kind") == "supply-identify"]
        check("supply-identify" in kinds and "image" in kinds and
              kinds.index("supply-identify") < kinds.index("image"), kinds)


def _pause_run(rig, s, during):
    """Runs s, whose first check writes PAUSE; once free_paused is in the
    log, `during` runs and PAUSE is removed, so the run takes the lock back
    and resumes."""
    stop = threading.Event()

    def unpause():
        while not stop.is_set():
            evs = TS.entries(rig.b.log)
            if any(e.get("event") == "free_paused" for e in evs):
                during()
                for p in glob.glob(os.path.join(rig.runs, "*", "PAUSE")):
                    os.remove(p)
                return
            time.sleep(0.05)
    t = threading.Thread(target=unpause, daemon=True)
    t.start()
    try:
        return rig.run(s)
    finally:
        stop.set()
        t.join(5)


PAUSE_CODE = "open(r'{run_dir}/PAUSE', 'w').write('test')"


def test_resume():
    """B4: at the resume the output is read back; not as the paused run
    left it (here off), it is cycled, and the boards identified again
    before the next check."""
    with Rig() as rig:
        def off():
            rig.sim.out = False
        s = rig.suite([Group("g", [chk("a", PAUSE_CODE),
                                   chk("b", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = _pause_run(rig, s, off)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"},
              (verdicts(rec), detail(rec, "g/b")))
        res = [c for c in rec["supply"]["calls"] if c["at"] == "resume"]
        check(res and res[0]["ok"] and res[0]["reading"][0] == "cycled", res)


def test_resume_stops():
    """C5: a refusal at the resume (the cycle refused, K8b) stops the run:
    STOPPED opens the record, and the rest is NOT-RUN."""
    with Rig() as rig:
        def broken():
            rig.sim.out = False
            rig.sim.ovp = False
            rig.sim.protection_ignored = {"OVP"}
        s = rig.suite([Group("g", [chk("a", PAUSE_CODE), chk("b")],
                             needs_lock=True)])
        eng, rec = _pause_run(rig, s, broken)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "NOT-RUN"}, verdicts(rec))
        check(rec["lock_lines"] and rec["lock_lines"][0].startswith(
            "STOPPED: supply at the resume"), rec["lock_lines"])


def test_end_off():
    """B5: at the run's end, after the end hooks and before the release,
    the output off, read back, by the run (not left to K8a)."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)])
        eng, rec = rig.run(s)
        ends = [c for c in rec["supply"]["calls"] if c["at"] == "end"]
        check(ends and ends[0]["ok"] and ends[0]["what"] == "output off", ends)
        reqs = [e for e in journal(eng) if e.get("kind") == "request"]
        check(reqs and reqs[-1].get("op") == "output" and
              reqs[-1].get("args", {}).get("on") is False, reqs[-1:])
        check(not rig.sim.out, "the output is on after the run")


def test_end_line():
    """C6: the end off refused: the verdicts stand, and record.json,
    index.txt and board_state.txt open with "SUPPLY NOT OFF: <text>"."""
    with Rig() as rig:
        def fault():
            rig.b.svc.fault = {"reason": "test", "t": "now"}
        s = rig.suite([Group("g", [chk("a", judge=sees(rig, then=fault))],
                             needs_lock=True)])
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS"}, verdicts(rec))
        check(any(ln.startswith("SUPPLY NOT OFF: ") for ln in rec["lock_lines"]),
              rec["lock_lines"])
        for name in ("index.txt", "board_state.txt"):
            check(first_lines(eng, name, 1)[0].startswith("SUPPLY NOT OFF: "),
                  (name, first_lines(eng, name, 1)))


def test_lost_skip():
    """B6: a lost lock: no supply call at the end (K8a acts), and the
    journal is still copied."""
    with Rig() as rig:
        code = ("import sys; sys.path.insert(0, %r); from vtrux_bench import "
                "bench_lock as B; B.release(%r, %r, %r); B.take(%r, %r, %d)"
                % (ROOT, rig.b.log, GI, BD, rig.b.log, CI, ME))
        code = code.replace("{", "{{").replace("}", "}}")
        s = rig.suite([Group("g", [chk("steal", code), chk("n")],
                             needs_lock=True)])
        eng, rec = rig.run(s)
        check(rec["lock"]["lost"], rec["lock"])
        check(not [c for c in rec["supply"]["calls"] if c["at"] == "end"],
              [c for c in rec["supply"]["calls"] if c["at"] == "end"])
        check(not any(ln.startswith("SUPPLY NOT OFF") for ln in rec["lock_lines"]),
              rec["lock_lines"])
        check(rec["supply"]["journal"] and "copy" in rec["supply"]["journal"],
              rec["supply"]["journal"])


def test_journal():
    """D3 (K9): at the end the holder's journal is copied into
    <run>/supply/journal.jsonl, with the run's commands in it."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)])
        eng, rec = rig.run(s)
        cmds = commands(journal(eng))
        check("OUT1" in cmds and cmds[-1] == "OUT0", cmds)
        check(rec["supply"]["journal"]["copy"] == "supply/journal.jsonl",
              rec["supply"]["journal"])


STEP = ("import sys; sys.path.insert(0, %r); from vtrux_bench.run import "
        "supply_run as S; c, i = S.from_env(); c.step(%s); print('stepped')")


def test_check_env():
    """A4: a bench check gets VTRUX_SUPPLY, and its own setpoint step goes
    through client.step(), accepted as the runner's child (K7)."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", STEP % (ROOT, "11.5"),
                                       judge=sees(rig, True, 11.5))],
                             needs_lock=True)])
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS"}, (verdicts(rec), detail(rec, "g/a")))


REFUSE = ("import sys; sys.path.insert(0, %r)\n"
          "from vtrux_bench.run import supply_run as S\n"
          "c, i = S.from_env()\n"
          "try:\n    c.step(20.0)\n"
          "except Exception as e:\n    S.report_refusal(e); sys.exit(1)\n")


def test_check_refusal():
    """C7: a refusal of a check's own step (K3: above the limit) is
    reported by the check, and the runner records it NOT-RUN with the
    service's text, never a FAIL."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", REFUSE % ROOT)], needs_lock=True)])
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "NOT-RUN"}, verdicts(rec))
        check("supply refused in the check" in detail(rec, "g/a"),
              detail(rec, "g/a"))


CUT = ("import sys, time; sys.path.insert(0, %r)\n"
       "from vtrux_bench.run import supply_run as S\n"
       "c, i = S.from_env()\n"
       "c.output(False); time.sleep(0.2)\n"
       "%s\n")
ON_AGAIN = "p = i['plan']; c.power_up(p['volts'], p['amps']); print('on again')"
LEFT_OFF = "print('left off')"     # as a check killed during its cut


def _identified(rec, fid):
    return [e for e in rec["events"] if e.get("kind") == "supply-identify"
            and e.get("check") == fid]


def test_cycles_entry():
    """K8 (2026-11-30): a "cycles" check turns the output off and on itself,
    as the runner's child (K7). Before the next check the runner cycles at
    the run's setpoint and identifies the boards again. Can-fail: with no
    cycle at that entry, the next check starts with no identify."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", CUT % (ROOT, ON_AGAIN),
                                       supply="cycles"),
                                   chk("b", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"},
              (verdicts(rec), detail(rec, "g/a"), detail(rec, "g/b")))
        ids = _identified(rec, "g/b")
        check(ids and all(e["ok"] for e in ids),
              "g/b started with no identify: %s" % ids)
        whats = [c["what"] for c in rec["supply"]["calls"]
                 if c["at"] == "entry g/b"]
        check(whats == ["power_up 12.00 V, 0.200 A"], whats)
        # the check's own off and on are in the holder's journal (K9)
        cmds = commands(journal(eng))
        check(cmds.count("OUT1") == 3 and cmds.count("OUT0") >= 4, cmds)


def test_cycles_killed():
    """K8 (2026-11-30): a "cycles" check that ends with the output off (as
    one killed during its cut) still gets the cycle and the identify at the
    next entry, which runs; not a mismatch NOT-RUN."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", CUT % (ROOT, LEFT_OFF),
                                       supply="cycles"),
                                   chk("b", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"},
              (verdicts(rec), detail(rec, "g/b")))
        check(_identified(rec, "g/b"), "no identify before g/b")
        dirty = [e for e in rec["events"] if e.get("kind") == "supply-dirty"]
        check([e.get("check") for e in dirty] == ["g/a"], dirty)


def test_cycles_group():
    """K8 (2026-11-30): a "cycles" check that is a group's last and leaves
    the output off: before the group's identify after its checks the output
    is read back and cycled, so the identify reads the board and the
    group's results are not VOID. The next group's entry still cycles and
    identifies."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", CUT % (ROOT, LEFT_OFF),
                                       supply="cycles")],
                             needs_lock=True, image="w1"),
                       Group("h", [chk("b", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "h/b": "PASS"},
              (verdicts(rec), detail(rec, "g/a")))
        check(not [e for e in rec["events"] if e.get("kind") == "void-group"],
              "a group VOID")
        grp = [c for c in rec["supply"]["calls"] if c["at"] == "group g"]
        check([c["what"] for c in grp][-1:] == ["power_up 12.00 V, 0.200 A"],
              grp)
        check(_identified(rec, "h/b"), "no identify before h/b")


def test_cycles_pause():
    """K8, K8a: a pause after a "cycles" check. The resume reads the output
    back as now, and the next entry still cycles and identifies."""
    with Rig() as rig:
        code = CUT % (ROOT, ON_AGAIN + "\n" + PAUSE_CODE)
        s = rig.suite([Group("g", [chk("a", code, supply="cycles"),
                                   chk("b", judge=sees(rig, True, 12.0))],
                             needs_lock=True, image="w1")], image=True)
        eng, rec = _pause_run(rig, s, lambda: None)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"},
              (verdicts(rec), detail(rec, "g/a"), detail(rec, "g/b")))
        res = [c for c in rec["supply"]["calls"] if c["at"] == "resume"]
        check(res and res[0]["ok"] and res[0]["reading"][0] == "kept", res)
        check(_identified(rec, "g/b"), "no identify before g/b")


# ---- an off run's checks: the end read and CaseOn (2026-12-06) ----------
CASE_ON = ("import sys; sys.path.insert(0, %r)\n"
           "from vtrux_bench.run import supply_run as S\n"
           "c, i = S.from_env(); p = i['plan']\n"
           "assert p.get('case_on') is True and not p['off'], p\n"
           "c.power_up(p['volts'], p['amps']); print('on at', p['volts'])\n"
           "%s\n")
CUT_END = ("r = c.output(False)\n"       # no braces: the runner formats argv
           "assert (r.get('read_back') or dict()).get('on') is False, r\n"
           "print('off')")
LEFT_ON = "print('left on')"
OFF = SupplyPlan(off=True)
ON12 = M.CaseOn(12.0, 0.2)


def off_board_suite(rig, groups):
    """An off run with a made-up board that does not hang on the supply
    (as the X2 on its own USB): its identify reads it with the output off,
    and every identify is counted."""
    s = rig.suite(groups, supply=OFF, image=True)
    rig.idents = []

    def ident(image, ctx, logdir):
        rig.idents.append(image.name)
        if not os.path.exists(rig.board):
            return None
        with open(rig.board) as f:
            return f.read()
    s.identify = ident
    return s


def test_case_on_validate():
    """K8 (2026-12-05): a CaseOn only in an off run, on a check of a group
    that holds the lock, with a setpoint above 0; "cycles" still refused in
    an off run. Can-fail: a CaseOn in a run that keeps the output on is
    accepted."""
    with Rig() as rig:
        def suite(supply, plan):
            return rig.suite([Group("g", [chk("a", supply=supply)],
                                    needs_lock=True)], supply=plan)
        errs = M.plan_problems(suite(ON12, PLAN), PLAN)
        check(errs and "a CaseOn is an off run's" in errs[0], errs)
        check(M.plan_problems(suite(ON12, OFF), OFF) == [],
              M.plan_problems(suite(ON12, OFF), OFF))
        errs = M.plan_problems(suite("cycles", OFF), OFF)
        check(errs and "in an off run" in errs[0], errs)
        check(M.check_supply_problems(ON12, True) == [],
              M.check_supply_problems(ON12, True))
        check(M.check_supply_problems(ON12, False), "CaseOn off the lock")
        check(M.check_supply_problems(M.CaseOn(-1.0, 0.2), True),
              "CaseOn below 0")


def test_case_on_env():
    """K8 (2026-12-05): a CaseOn check gets its own setpoint in
    VTRUX_SUPPLY with "case_on": true, turns the output on itself as the
    runner's child (K7), and off again before it ends. Can-fail: the off
    run's plan given ({"off": true}, no setpoint)."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a", CASE_ON % (ROOT, CUT_END),
                                       supply=ON12),
                                   chk("b", judge=sees(rig, False))],
                             needs_lock=True)], supply=OFF)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS"},
              (verdicts(rec), detail(rec, "g/a")))
        cmds = commands(journal(eng))
        check("OUT1" in cmds and "VSET1:12.00" in cmds and cmds[-1] == "OUT0",
              cmds)


def test_off_end():
    """K8 (2026-11-30: "at each case's entry and at its end it reads the
    output back as off"; 2026-12-05: a case that leaves it on cannot
    PASS): a CaseOn check that leaves the output on is ERROR, with an ERROR
    "supply-end"; the output is turned off, read back, and the next check
    runs after an identify. Can-fail: no end read, so the check PASSES and
    the next one finds the output on at its entry."""
    with Rig() as rig:
        s = off_board_suite(rig, [Group("g", [
            chk("a", CASE_ON % (ROOT, LEFT_ON), supply=ON12),
            chk("b", judge=sees(rig, False))], needs_lock=True, image="w1")])
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v == {"g/a": "ERROR", "g/a/supply-end": "ERROR", "g/b": "PASS"},
              (v, detail(rec, "g/b")))
        check("on at the check's end in an off run" in
              detail(rec, "g/a/supply-end"), detail(rec, "g/a/supply-end"))
        check("judge said PASS" in detail(rec, "g/a"), detail(rec, "g/a"))
        ids = _identified(rec, "g/b")
        check(ids and all(e["ok"] for e in ids), "no identify before g/b: %s"
              % ids)


def test_end_fail_stays():
    """A check that FAILS and leaves the output on stays FAIL, and gets the
    ERROR "supply-end" beside it. Can-fail: the end read's finding not put
    into the results."""
    with Rig() as rig:
        s = rig.suite([Group("g", [
            chk("a", CASE_ON % (ROOT, LEFT_ON + "; sys.exit(1)"),
                supply=ON12)], needs_lock=True)], supply=OFF)
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v == {"g/a": "FAIL", "g/a/supply-end": "ERROR"}, v)


def test_end_stops():
    """An end read that fails (the supply unplugged while the check ran)
    stops the bench at that check's end: the check cannot PASS and the
    later checks are NOT-RUN with the end's text. Can-fail: the bench not
    stopped there, so the next entry is the first to stop it."""
    with Rig() as rig:
        s = rig.suite([Group("g", [
            chk("a", judge=sees(rig, False, then=rig.b.unplug)),
            chk("b")], needs_lock=True)], supply=OFF)
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v.get("g/a") == "ERROR" and v.get("g/a/supply-end") == "ERROR"
              and v.get("g/b") == "NOT-RUN", v)
        check("end g/a" in detail(rec, "g/b"), detail(rec, "g/b"))


def test_off_identify():
    """K8 (2026-12-05): after a CaseOn check that turned the output on and
    off again, the next check's entry identifies the boards again; the one
    after it does not. Can-fail: no identify after the CaseOn check."""
    with Rig() as rig:
        s = off_board_suite(rig, [Group("g", [
            chk("a", CASE_ON % (ROOT, CUT_END), supply=ON12),
            chk("b"), chk("c")], needs_lock=True, image="w1")])
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS", "g/b": "PASS", "g/c": "PASS"},
              verdicts(rec))
        ids = _identified(rec, "g/b")
        check(ids and all(e["ok"] for e in ids), "no identify before g/b: %s"
              % ids)
        check(not _identified(rec, "g/c"), _identified(rec, "g/c"))


def test_case_on_limits():
    """K3: a CaseOn above the service's absolute limits (14.5 V, 0.2 A on
    the test bench) stops the bench at the run's start, before the start
    hooks, with the limits named. Can-fail: not checked, so the check runs
    and the service refuses its own power_up."""
    with Rig() as rig:
        s = rig.suite([Group("g", [
            chk("a", CASE_ON % (ROOT, CUT_END), supply=M.CaseOn(20.0, 0.2))],
            needs_lock=True)], supply=OFF)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "NOT-RUN"}, verdicts(rec))
        check("above the service's absolute limits" in detail(rec, "g/a"),
              detail(rec, "g/a"))


def test_hello_masked():
    """D1: the record keeps the service's protocol, limits and settle
    tolerance from hello, and not the supply's identity (its serial)."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)])
        eng, rec = rig.run(s)
        h = rec["supply"]["hello"]
        check(h and h.get("protocol") and h.get("settle_tolerance_v") and
              "idn" not in h and "journals" not in h, h)


def test_index_mode():
    """D2: index.txt names the run's supply mode; an off run says "SUPPLY:
    output off for the whole run"."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)],
                      supply=SupplyPlan(off=True))
        eng, rec = rig.run(s)
        with open(os.path.join(eng.run_dir, "index.txt")) as f:
            text = f.read()
        check("SUPPLY: output off for the whole run" in text, text[:600])
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")], needs_lock=True)])
        eng, rec = rig.run(s)
        with open(os.path.join(eng.run_dir, "index.txt")) as f:
            text = f.read()
        check("supply: 12.00 V, 0.200 A" in text, text[:600])


def test_index_case_on():
    """index.txt's SUPPLY line in an off run whose CaseOn checks turned the
    output on (the charge-interposer reviewer's Q3, 2026-12-08: the line
    names them; "output off for the whole run" only when no check turned
    it on). Check g/a turns it on and off itself; g/b is a CaseOn check
    that never turns it on; g/c turns it on and leaves it on (ERROR, found
    on at its end). The record names each. Can-fail: the CaseOn checks not
    named, so the line still says off for the whole run."""
    with Rig() as rig:
        s = rig.suite([Group("g", [
            chk("a", CASE_ON % (ROOT, CUT_END), supply=ON12),
            chk("b", "print('no output on')", supply=ON12),
            chk("c", CASE_ON % (ROOT, LEFT_ON), supply=ON12),
            chk("d")], needs_lock=True)], supply=OFF)
        eng, rec = rig.run(s)
        v = verdicts(rec)
        check(v.get("g/a") == "PASS" and v.get("g/b") == "PASS" and
              v.get("g/c") == "ERROR", v)
        sup = rec["supply"]
        check(sup.get("turned_on_by") == ["g/a", "g/c"] and
              sup.get("found_on_at_end") == ["g/c"] and
              not sup.get("turned_on_unknown"), sup)
        with open(os.path.join(eng.run_dir, "index.txt")) as f:
            text = f.read()
        want = ("SUPPLY: off between checks; turned on by 2 CaseOn check(s): "
                "g/a, g/c; found on at the end of 1 check(s), turned off and "
                "read back: g/c")
        check(want in text and "off for the whole run" not in text, text[:900])
    check(R.supply_off_line({"turned_on_unknown": ["g/x"]}) ==
          "SUPPLY: off between checks; 1 CaseOn check(s) whose journal could "
          "not be read: g/x", R.supply_off_line({"turned_on_unknown": ["g/x"]}))
    check(R.supply_off_line({}) == "SUPPLY: output off for the whole run",
          R.supply_off_line({}))


def test_no_bench_no_supply():
    """A run that needs no bench makes no supply call and needs no plan."""
    with Rig() as rig:
        s = rig.suite([Group("g", [chk("a")])], supply=None)
        eng, rec = rig.run(s)
        check(verdicts(rec) == {"g/a": "PASS"}, verdicts(rec))
        check(rec.get("supply") is None, rec.get("supply"))


TESTS = [test_need_plan, test_need_setting, test_settings_keys,
         test_validate_supply, test_start, test_start_off, test_start_stops,
         test_entry_mismatch, test_entry_cycle, test_entry_own, test_restore,
         test_off_entry, test_entry_stops, test_entry_first, test_resume,
         test_resume_stops,
         test_end_off, test_end_line, test_lost_skip, test_journal,
         test_check_env, test_check_refusal, test_cycles_entry,
         test_cycles_killed, test_cycles_group, test_cycles_pause,
         test_case_on_validate, test_case_on_env, test_off_end,
         test_end_fail_stays, test_end_stops, test_off_identify,
         test_case_on_limits,
         test_hello_masked,
         test_index_mode, test_index_case_on, test_no_bench_no_supply]


# ---- mutants: each test's rule switched off -----------------------------
def _set(mod, name, value):
    old = []

    def on():
        old.append(getattr(mod, name))
        setattr(mod, name, value)

    def off():
        setattr(mod, name, old.pop())
    return on, off


def _rule(name):
    return _set(SR, "RULES", dict(SR.RULES, **{name: False}))


MUTANTS = {
    "test_need_plan": _rule("need_plan"),
    "test_need_setting": _rule("need_setting"),
    "test_settings_keys": _rule("settings_keys"),
    "test_validate_supply": _set(M, "RULES", dict(M.RULES, supply_check=False)),
    "test_start": _rule("start"),
    "test_start_off": _rule("start_off"),
    "test_start_stops": _rule("start_stops"),
    "test_entry_mismatch": _rule("mismatch"),
    "test_entry_cycle": _rule("entry_cycle"),
    "test_entry_own": _rule("entry_own"),
    "test_restore": _rule("restore"),
    "test_off_entry": _rule("off_entry"),
    "test_entry_stops": _rule("entry_stops"),
    "test_entry_first": _rule("entry_first"),
    "test_resume": _rule("resume"),
    "test_resume_stops": _rule("resume_stops"),
    "test_end_off": _rule("end_off"),
    "test_end_line": _rule("end_line"),
    "test_lost_skip": _rule("lost_skip"),
    "test_journal": _rule("journal"),
    "test_check_env": _rule("check_env"),
    "test_check_refusal": _rule("check_refusal"),
    "test_cycles_entry": _rule("dirty_entry"),
    "test_cycles_killed": _rule("cycles_after"),
    "test_cycles_group": _rule("dirty_group"),
    # the run never marked dirty by a "cycles" check: the pause's next
    # entry reads the output back and identifies nothing
    "test_cycles_pause": _rule("cycles_after"),
    "test_case_on_validate": _set(M, "RULES", dict(M.RULES,
                                                   case_on_off_only=False)),
    "test_case_on_env": _rule("case_on_env"),
    "test_off_end": _rule("off_end"),
    "test_end_fail_stays": _rule("end_not_pass"),
    "test_end_stops": _rule("end_stops"),
    "test_off_identify": _rule("off_identify"),
    "test_case_on_limits": _rule("case_on_limits"),
    "test_hello_masked": _rule("hello_masked"),
    "test_index_mode": _set(R, "SUPPLY_LINE", False),
    "test_index_case_on": _rule("case_on_named"),
    # the supply resolved and started for a run with no bench group
    "test_no_bench_no_supply": _set(E.Engine, "needs_bench", lambda self: True),
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    if TS.ENV != "linux":
        for t in TESTS:
            print("NOT RUN (other env)  %s" % t.__name__)
        return 0
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        failed = []
        for t in tests:
            out = _run(t)
            print("%s  %-24s %s" % ("ok  " if out is None else "FAIL",
                                    t.__name__, out or ""), flush=True)
            if out is not None:
                failed.append(t.__name__)
        if failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures "
                  "would mean nothing; no mutant is counted" % ", ".join(failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if can_fail:
            on, off = MUTANTS[t.__name__]
            on()
        try:
            out = _run(t)
        finally:
            if can_fail:
                off()
        if can_fail:
            ok = out is not None
            print("%s  %-24s with its rule removed: %s" % (
                "ok  " if ok else "FAIL", t.__name__,
                ("fails (" + out[:110] + ")") if ok else
                "STILL PASSES -- the test checks nothing"), flush=True)
        else:
            ok = out is None
            print("%s  %-24s %s" % ("ok  " if ok else "FAIL", t.__name__,
                                    "" if ok else out), flush=True)
        bad += 0 if ok else 1
    print("\n%d of %d %s" % (len(tests) - bad, len(tests),
                             "mutants caught; the control passes" if can_fail
                             else "passed"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
