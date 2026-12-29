#!/usr/bin/env python3
"""The rehearsal of vehicle_runner.py against bench_vehicle.py, scenario by scenario, with
the verdict each one must give.

    python3.13 -B gen-inhibit/tools/bench/test_rehearsal.py [--only a,b] [--out DIR]
    python3.13 -B gen-inhibit/tools/bench/test_rehearsal.py --mutants [--only 1,2] [--out DIR]

Gen-inhibit tester, 2026-12-28 (the gen-inhibit reviewer's job: the runner's disarm on
0x617 B7 = 0xCA). Each scenario runs both programs as their own processes on a virtual
segment of its own (GROUP, PORT), opened through gi_vbus, about 35 s of wall clock. Run
it in bench.slice. The models are the pinned shared/models'.

On the bench's clock the runner is armed from about 10 s to about 26 s, then watches the
recovery for 6 s:
  counter     the VCM asks at 12 s. The strict receiver obeys the inhibit: HELD
  nostart     the VCM never asks: NOT TESTED
  lastwins    the newest frame is obeyed, and at the inverter's tick that is the VCM's:
              FAILED, the engine starts
  perframe    every frame is obeyed: the inhibit does not hold
  latched     the inverter latches on a repeated counter: 0x471 stops, and the runner
              disarms on that: LATCHED / DEAD
  fault       0xCA from 14 s, for good. The runner disarms on it: LATCHED FAULT
  faultclear  0xCA from 14 s to 18 s, and the VCM asks at 22 s. The runner disarms and
              stays off, so the engine starts and is loaded: GOOD
In the next three 0x617 goes missing while the runner is armed. More than 1.0 s without it
ends the inhibit (spec 7, trip 5 and "Freshness"):
  stalestop   it stops at 16 s, for good. The runner disarms
  gap12       one gap of 1.2 s, from 16 s. The runner disarms, and stays off
  gap09       one gap of 0.9 s, from 16 s, and the VCM asks at 12 s as in counter. The
              runner stays armed: HELD
In the next three 0x051 goes missing while the runner is armed. More than 0.5 s without it is
link loss (spec 7, trip 2 and "Freshness"), also when 0x617 goes missing with it:
  silent      the whole bus is silent from 16 s for 1.5 s. The runner disarms on link loss
              before 0x617 is old, and stays off when the bus comes back
  cmdstop     0x051 alone stops at 16 s, for good. The runner disarms on link loss
  silent04    the whole bus is silent from 16 s for 0.4 s, and the VCM asks at 12 s as in
              counter. The runner stays armed: HELD
In the last three it must not arm (spec 7, arm gate condition 3: 0x617 fresh, and B7 not
0xCA). It tries for ARM_WINDOW_S, then gives up, and it never sends:
  faultfirst  0xCA from 5 s, before the runner would arm
  nostatus    0x617 is never sent
  oldstatus   0x617 stops at 5 s, its last B7 0xC8

What is judged:
- the runner's own words: its events and its verdict, from its .meta.json. A refusal must
  give its reason, which must name 0x617, and 0xCA in faultfirst only. The verdict must have
  the NOTE of a disarm on an old 0x617, or on link loss, where that happened and nowhere else;
- the segment, by a listener of this test's. The model sends one 0x644 with each 0x051,
  so the 0x051 less the 0x644 are the runner's frames. In fault and faultclear there must
  be some before the first 0xCA and none later than LATE_S after it. In stalestop and gap12
  they must go on until 0x617 is nearly 1.0 s old, and there must be none later than LATE_S
  after that. The runner's disarm must be in the same window: its events are on this test's
  clock (perf_counter). In silent and cmdstop the runner has nothing to answer, so the disarm's
  time counts, from the last 0x051 on the segment, and that no frame of the runner's comes
  later. In gap09 they must go on through the gap and after it, and in silent04 after it. In
  the last three there must be none at all. The runner's own counts are not used for that;
- the bench's last line: what the VCM asked and what the shaft did.
A run whose segment is not quiet beforehand is refused. Two runs at once, such as one in
another worktree, need a group and port each: --channel and --port.

--mutants: the runner or the bench with one edit, run on the scenario that must see it,
which must fail BY A CHECK. The edit is made in memory (--exec), so no file is changed and
each program still finds the files beside it. An edit that does not apply exactly once, or
a program that dies, is an error and not a kill. The control is the same start with no
edit. There is no mutant for 0x617's age checked only when a frame comes: with no frames,
link loss comes first, so no scenario can show it.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
RUNNER = os.path.join(TOOLS, "vehicle_runner.py")
BENCH = os.path.join(TOOLS, "bench_vehicle.py")

GROUP, PORT = "239.0.2.6", 43219        # used by no bench; --channel and --port change them
CMD, STATUS, FAULT = 0x051, 0x644, 0x617
LATE_S = 0.050                          # the runner acts on the next 0x051, 10 ms on
QUIET_S = 1.0
RUN_ARGS = ["--interface", "udp_multicast", "--live", "--strategy", "trail",
            "--auto-arm-after", "2", "--auto-disarm-after", "16", "--recovery", "6"]
ON_CA = "0x617 B7 = 0xCA (fault active) -- disarming"
ON_471 = "0x471 stopped"
WAITING, REFUSED = "waiting to arm: ", "ARM REFUSED: "
FAULT_SCN = ("fault", "faultclear")
ON_LINK = "link loss: "
NOTE_617 = "NOTE         - we disarmed in this run because the last 0x617 was older than 1.0 s"
NOTE_LINK = "NOTE         - we disarmed in this run on link loss: the last 0x051 was older than 0.5 s"
STALE_SCN = ("stalestop", "gap12")
LINK_SCN = ("silent", "cmdstop")
GAPS = {"gap12": 1.2, "gap09": 0.9}                     # how long 0x617 is missing, s
CMD_GAPS = {"silent": 1.5, "silent04": 0.4}             # how long 0x051 is missing, s
NO_ARM_SCN = ("faultfirst", "nostatus", "oldstatus")
FRESH_S = 1.0                           # 0x617's freshness window (spec 7)
CMD_FRESH_S = 0.5                       # and 0x051's
NEAR_S = 0.05                           # how far from FRESH_S a frame count may stop short
ARM_WINDOW_S = 8                        # the runner's default, 60 s, outlasts the bench
OLD_S = 5.0                             # 0x617 this old at the end is not fresh
RUNS_RPM = 500                          # the engine model idles at 750 rpm and stalls below 240
SCENARIOS = {
    "counter": ["--receiver", "counter"],
    "nostart": ["--receiver", "counter", "--no-start"],
    "lastwins": ["--receiver", "last"],
    "perframe": ["--receiver", "per_frame"],
    "latched": ["--receiver", "counter", "--latch-on-dup"],
    "fault": ["--receiver", "counter", "--no-start", "--fault-at", "14"],
    "faultclear": ["--receiver", "counter", "--fault-at", "14", "--fault-until", "18",
                   "--start-at", "22", "--stop-at", "never"],
    "stalestop": ["--receiver", "counter", "--no-start", "--status-until", "16"],
    "gap12": ["--receiver", "counter", "--no-start", "--status-gap", "16", "1.2"],
    "gap09": ["--receiver", "counter", "--status-gap", "16", "0.9"],
    "silent": ["--receiver", "counter", "--no-start", "--silent", "16", "1.5"],
    "cmdstop": ["--receiver", "counter", "--no-start", "--command-until", "16"],
    "silent04": ["--receiver", "counter", "--silent", "16", "0.4"],
    "faultfirst": ["--receiver", "counter", "--no-start", "--fault-at", "5"],
    "nostatus": ["--receiver", "counter", "--no-start", "--status-until", "0"],
    "oldstatus": ["--receiver", "counter", "--no-start", "--status-until", "5"],
}

# (name, the program, the scenario that must see it, old text, new text)
MUTANTS = [
    ("runner: no disarm on 0xCA", RUNNER, "fault",
     "        if m.fault == 0xCA and inh.armed:\n", "        if False:\n"),
    ("runner: disarms on 0xC9 in place of 0xCA", RUNNER, "fault",
     "        if m.fault == 0xCA and inh.armed:\n", "        if m.fault == 0xC9 and inh.armed:\n"),
    ("runner: says it disarms on 0xCA and does not", RUNNER, "fault",
     '-- disarming")\n            inh.abort()\n', '-- disarming")\n'),
    ("runner: arms while 0x617 B7 reads 0xCA", RUNNER, "faultfirst",
     "        if self.mon.fault == 0xCA:\n", "        if False:\n"),
    ("runner: arms with no 0x617 seen", RUNNER, "nostatus",
     '            return False, "no 0x617 seen yet', '            return True, "no 0x617 seen yet'),
    ("runner: arms on an old 0x617", RUNNER, "oldstatus",
     "        if now - self.mon.last[FAULT] > FAULT_MAX_AGE:\n", "        if False:\n"),
    ("runner: no disarm on an old 0x617", RUNNER, "stalestop",
     "                self.check_fault_age(now)\n", "                pass\n"),
    ("runner: says it disarms on an old 0x617 and does not", RUNNER, "stalestop",
     'is not current. Disarming." % FAULT_MAX_AGE)\n                self.inh.abort()\n',
     'is not current. Disarming." % FAULT_MAX_AGE)\n'),
    ("runner: 0x617 may be 1.3 s old", RUNNER, "gap12", "FAULT_MAX_AGE = 1.0 ", "FAULT_MAX_AGE = 1.3 "),
    ("runner: 0x617 may be 0.8 s old", RUNNER, "gap09", "FAULT_MAX_AGE = 1.0 ", "FAULT_MAX_AGE = 0.8 "),
    ("runner: no NOTE of a disarm on an old 0x617", RUNNER, "stalestop",
     "        if self.fault_went_old:\n", "        if False:\n"),
    ("runner: no disarm on link loss", RUNNER, "silent",
     "                self.check_link(now)  ", "                pass  "),
    ("runner: 0x051's age checked only when a frame comes", RUNNER, "silent",
     "                self.check_link(now)  ",
     "                if m is not None:\n                    self.check_link(now)  "),
    ("runner: 0x051's age checked only when no frame comes", RUNNER, "cmdstop",
     "                self.check_link(now)  ",
     "                if m is None:\n                    self.check_link(now)  "),
    ("runner: says it disarms on link loss and does not", RUNNER, "silent",
     '"Disarming." % CMD_MAX_AGE)\n                self.inh.abort()\n', '"Disarming." % CMD_MAX_AGE)\n'),
    ("runner: 0x051 may be 0.8 s old", RUNNER, "silent", "CMD_MAX_AGE = 0.5 ", "CMD_MAX_AGE = 0.8 "),
    ("runner: 0x051 may be 0.3 s old", RUNNER, "silent04", "CMD_MAX_AGE = 0.5 ", "CMD_MAX_AGE = 0.3 "),
    ("runner: no NOTE of a disarm on link loss", RUNNER, "silent",
     "        if self.link_lost:\n", "        if False:\n"),
    ("bench: --status-gap not applied", BENCH, "gap12", "if gap and t >= gap[0]", "if False and t >= gap[0]"),
    ("bench: --silent not applied", BENCH, "silent", "if a.silent is None or not", "if True or not"),
    ("bench: --command-until not applied", BENCH, "cmdstop",
     "a.command_until is not None and t >= a.command_until", "False"),
    ("runner: no disarm on a silent 0x471", RUNNER, "latched",
     "        if inh.armed and not self.args.no_inverter and not m.gene_alive(now):\n", "        if False:\n"),
    ("bench: --fault-at not given to the model", BENCH, "fault",
     "fault_at=a.fault_at,", "fault_at=None,"),
    ("bench: --fault-until not given to the model", BENCH, "faultclear",
     "fault_until=a.fault_until)\n", "fault_until=None)\n"),
    ("bench: --status-until not applied", BENCH, "nostatus",
     "a.status_until is not None and t >= a.status_until", "False"),
    ("bench: the VCM does not hear 0x054", BENCH, "faultclear",
     "gs = GenSet(clock, ", 'gs = GenSet(clock, between=lambda f, to: [f] if to == "gene" else [], '),
    ("bench: the inverter does not hear the runner", BENCH, "counter",
     '                    gene.ports["pt"].deliver(Frame(', '                    (lambda f: None)(Frame('),
]


def exec_edited(argv):
    """--exec PROGRAM INDEX [args]: run PROGRAM as __main__ with mutant INDEX's edit
    (-1: none), at its own path."""
    path, index, args = argv[0], int(argv[1]), argv[2:]
    with open(path, encoding="utf-8") as f:
        src = f.read()
    if index >= 0:
        old, new = MUTANTS[index][3:5]
        if src.count(old) != 1:
            raise SystemExit("EDIT DOES NOT APPLY: %d places" % src.count(old))
        src = src.replace(old, new)
    sys.argv = [path] + args
    sys.path[0] = os.path.dirname(path)
    exec(compile(src, path, "exec"), {"__name__": "__main__", "__file__": path})


class Listener(threading.Thread):
    """What was on the segment: (time, id, data) of each 0x051, 0x644 and 0x617."""

    def __init__(self, bus):
        super().__init__(daemon=True)
        self.bus, self.seen, self.stop = bus, [], threading.Event()

    def run(self):
        while not self.stop.is_set():
            m = self.bus.recv(timeout=0.1)
            if m is not None and m.arbitration_id in (CMD, STATUS, FAULT):
                self.seen.append((time.perf_counter(), m.arbitration_id, bytes(m.data)))


def runner_frames(seen):
    """How many 0x051 in seen are the runner's: the model sends one 0x644 with each of its."""
    return sum(1 for x in seen if x[1] == CMD) - sum(1 for x in seen if x[1] == STATUS)


def split_at_fault(seen):
    """(first 0xCA's time or None, what came before it, what came later than LATE_S after it).
    The later part must not cut a pair of the model's, or one 0x051 is left over: it starts
    after a 0x644, which the model sends right behind its 0x051, and ends with one (the bench
    can be stopped between the two)."""
    t = next((x[0] for x in seen if x[1] == FAULT and len(x[2]) > 7 and x[2][7] == 0xCA), None)
    if t is None:
        return None, [], []
    before = [x for x in seen if x[0] < t]
    late = [i for i, x in enumerate(seen) if x[0] > t + LATE_S and x[1] == STATUS]
    return t, before, seen[late[0] + 1:late[-1] + 1] if late else []


def whole_pairs(seen):
    """seen from just after its first 0x644 to its last one: whole pairs of the model's, with
    whatever the runner sent between them."""
    i = [k for k, x in enumerate(seen) if x[1] == STATUS]
    return seen[i[0] + 1:i[-1] + 1] if i else []


def between(seen, a, b):
    """The whole pairs of seen from a to b, with whatever the runner sent between them."""
    return whole_pairs([x for x in seen if a <= x[0] <= b])


def longest_gap(seen, what=FAULT):
    """(when the 0x617, or what, before the longest time without one came, how long that was).
    The time from the last one to the last 0x644 counts too. None if there was none."""
    t = [x[0] for x in seen if x[1] == what]
    if not t:
        return None
    t.append(max(x[0] for x in seen if x[1] == STATUS))
    return max(((a, b - a) for a, b in zip(t, t[1:])), key=lambda g: g[1])


def free_bus():
    import argparse as ap
    sys.path.insert(0, TOOLS)
    import gi_vbus
    return gi_vbus.open_bus(ap.Namespace(transport="virtual", channel=GROUP, port=PORT, bitrate=500000))


def run_one(name, out, tag, index=None):
    """Run a scenario. index: a mutant's, or -1 for the control through --exec; None: the
    files as they are. Returns what was seen."""
    def start(path):
        if index is None:
            return [sys.executable, "-B", "-u", path]
        edited = index if index >= 0 and MUTANTS[index][1] == path else -1
        return [sys.executable, "-B", "-u", os.path.abspath(__file__), "--exec", path, str(edited)]

    bus = free_bus()
    try:
        t_end = time.perf_counter() + QUIET_S
        while time.perf_counter() < t_end:
            if bus.recv(timeout=0.1) is not None:
                raise SystemExit("test_rehearsal: %s:%d is not quiet; another bench is on it" % (GROUP, PORT))
        ear = Listener(bus)
        ear.start()
        base = os.path.join(out, tag)
        segment = ["--channel", GROUP, "--port", str(PORT)]
        with open(base + ".bench.txt", "w") as bout:
            bench = subprocess.Popen(start(BENCH) + SCENARIOS[name] + ["--duration", "70"] + segment,
                                     stdout=bout, stderr=subprocess.STDOUT)
            try:
                time.sleep(1.0)
                window = ["--arm-window", str(ARM_WINDOW_S)] if name in NO_ARM_SCN else []
                r = subprocess.run(start(RUNNER) + RUN_ARGS + segment + window + ["--csv", base + ".csv"],
                                   capture_output=True, text=True, timeout=180)
            finally:
                early = bench.poll()
                if early is None:
                    bench.send_signal(signal.SIGINT)
                    try:
                        bench.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        bench.kill()
                        bench.wait()
        ear.stop.set()
        ear.join(timeout=2.0)
    finally:
        bus.shutdown()
    with open(base + ".segment.csv", "w") as f:
        f.writelines("%.6f,%03X,%s\n" % (x[0], x[1], x[2].hex()) for x in ear.seen)
    with open(base + ".runner.txt", "w") as f:
        f.write(r.stdout + "\n--- stderr ---\n" + r.stderr + "\n--- rc %d ---\n" % r.returncode)
    with open(base + ".bench.txt") as f:
        btext = f.read()
    meta = {}
    if os.path.exists(base + ".meta.json"):
        with open(base + ".meta.json") as f:
            meta = json.load(f)
    last = re.search(r"stopping\. accepted=(\d+) latched=(\w+) requests=(\d+) failed_starts=(\d+) rpm=(-?\d+)", btext)
    died = []
    if r.returncode != 0 or not meta:
        died.append("the runner: rc %d %s" % (r.returncode, r.stderr.strip()[-300:]))
    if early is not None or last is None:
        died.append("the bench: rc %s %s" % (early, btext.strip()[-300:]))
    if any("CAN thread died" in e[1] for e in meta.get("events", [])):
        died.append("the runner's CAN thread")
    return {"events": [e[1] for e in meta.get("events", [])], "times": meta.get("events", []), "verdict": meta.get("verdict") or [],
            "seen": ear.seen, "died": died,
            "bench": dict(zip(("accepted", "latched", "requests", "failed_starts", "rpm"), last.groups()))
            if last else {}}


def judge(name, got):
    """[(ok, what, detail)] for a scenario's run."""
    ev, vd, b = got["events"], got["verdict"], got["bench"]
    says = lambda text: any(v.startswith(text) for v in vd)     # noqa: E731
    on_ca = sum(1 for e in ev if e == ON_CA)
    on_471 = sum(1 for e in ev if e.startswith(ON_471))
    off_617 = [e for e in ev if "0x617" in e and "disarming" in e.lower() and "0xCA" not in e]
    short = [re.split(r"\. | - ", v)[0].strip() + ": " + v[:110] for v in vd]
    c = []

    def check(ok, what, detail=""):
        c.append((bool(ok), what, detail))

    if name not in FAULT_SCN + NO_ARM_SCN:
        check(says("TRANSMIT OK"), "the runner got its frames on the segment", short)
        check(on_ca == 0 and not says("NOTE         - 0x617"), "no 0xCA is reported", ev)
    if name != "latched":
        check(on_471 == 0, "0x471 is not reported silent", ev)
    off_link = [e for e in ev if e.startswith(ON_LINK)]
    check(says(NOTE_617) == (name in STALE_SCN) and says(NOTE_LINK) == (name in LINK_SCN),
          "the verdict notes %s" % ("the disarm on an old 0x617" if name in STALE_SCN else
                                    "the disarm on link loss" if name in LINK_SCN else "no disarm on a frame's age"), vd)
    check(len(off_link) == (name in LINK_SCN),
          "it disarms on link loss, once" if name in LINK_SCN else "no link loss is reported", ev)
    if name in STALE_SCN + ("gap09",):
        t, gap = longest_gap(got["seen"]) or (0.0, 0.0)
        check(gap >= OLD_S if name == "stalestop" else abs(gap - GAPS[name]) <= 0.05,
              "0x617 was missing for %s" % ("good" if name == "stalestop" else "%.1f s" % GAPS[name]), "%.3f s" % gap)
        mine = lambda a, b: runner_frames(between(got["seen"], t + a, t + b))      # noqa: E731
    if name in LINK_SCN + ("silent04",):
        t, gap = longest_gap(got["seen"], CMD) or (0.0, 0.0)
        check(gap >= OLD_S if name == "cmdstop" else abs(gap - CMD_GAPS[name]) <= 0.05,
              "0x051 was missing for %s" % ("good" if name == "cmdstop" else "%.1f s" % CMD_GAPS[name]), "%.3f s" % gap)
        meanwhile = [x for x in got["seen"] if t + 0.01 < x[0] < t + gap - 0.01]
        flags = [x[0] for x in meanwhile if x[1] == FAULT]
        if name == "cmdstop":
            check(flags and max(b - a for a, b in zip([t] + flags, flags)) < 0.5, "0x617 went on", "%d frames" % len(flags))
        else:
            check(not meanwhile, "nothing was on the segment meanwhile", "%d frames" % len(meanwhile))
    if name in LINK_SCN:
        when = [x - t for x, e in got["times"] if e in off_link]
        check(when and CMD_FRESH_S - 0.01 <= when[0] <= CMD_FRESH_S + LATE_S,
              "it disarms when 0x051 is 0.5 s old", ["%.3f s" % x for x in when])
        check(not off_617, "it does not disarm on 0x617", ev)
        check(not says("INHIBIT"), "nothing is said of an inhibit", short)
    if name == "silent":
        late = between(got["seen"], t + gap, float("inf"))
        vcm, n = sum(1 for x in late if x[1] == STATUS), runner_frames(late)
        check(vcm >= 500 and n == 0, "when the bus is back it sends nothing", "%d; the VCM sent %d" % (n, vcm))
    if name == "silent04":
        n = runner_frames(between(got["seen"], t + gap + 0.1, t + gap + 2.6))
        check(n >= 240, "the runner goes on after it", "%d frames in 2.5 s" % n)
        check(not off_617, "it does not disarm on 0x617", ev)
    if name in STALE_SCN:
        n = mine(0.5, FRESH_S - NEAR_S)
        check(n >= 40, "the runner went on until 0x617 was %.2f s old" % (FRESH_S - NEAR_S), "%d frames" % n)
        when = [x - t for x, e in got["times"] if e in off_617]
        check(when and FRESH_S - NEAR_S <= when[0] <= FRESH_S + LATE_S,
              "it disarms when 0x617 is 1.0 s old", ["%.3f s" % x for x in when])
        late = between(got["seen"], t + FRESH_S + LATE_S, float("inf"))
        vcm, n = sum(1 for x in late if x[1] == STATUS), runner_frames(late)
        check(vcm >= 500 and n == 0, "later than %.0f ms after %.1f s without 0x617 it sent nothing"
              % (LATE_S * 1e3, FRESH_S), "%d; the VCM sent %d" % (n, vcm))
        check(len(off_617) == 1, "it disarms on the missing 0x617, once", ev)
        check(not says("INHIBIT"), "nothing is said of an inhibit", short)
    if name == "gap09":
        n = mine(0.5, 3.0)
        check(n >= 240, "the runner went on through the gap and after it", "%d frames in 2.5 s" % n)
        check(not off_617, "it does not disarm on 0x617", ev)
    if name in ("counter", "gap09", "silent04"):
        check(says("INHIBIT HELD"), "INHIBIT HELD", short)
        check(b.get("requests") == "1" and b.get("failed_starts") == "1" and b.get("rpm") == "0",
              "the VCM asked once, the start failed, the shaft did not turn", b)
    elif name == "nostart":
        check(says("NOT TESTED"), "NOT TESTED", short)
        check(b.get("requests") == "0", "the VCM did not ask", b)
    elif name == "lastwins":
        check(says("INHIBIT FAILED"), "INHIBIT FAILED: the VCM's frame is the newest at each tick", short)
        check(int(b.get("rpm", 0)) >= RUNS_RPM, "the engine started", b)
    elif name == "perframe":
        # how much torque leaks varies from run to run, so the engine may or may not start
        check(says("INHIBIT FAILED") or says("INHIBIT LEAKED"), "the inhibit is not said to hold", short)
    elif name == "latched":
        check(on_471 == 1, "it disarms on the silent 0x471, once", ev)
        check(says("RECOVERY     - LATCHED / DEAD"), "RECOVERY LATCHED / DEAD", short)
        check(b.get("latched") == "True", "the inverter latched", b)
    elif name in NO_ARM_SCN:
        seen = whole_pairs(got["seen"])
        flags = [(x[0], x[2][7]) for x in seen if x[1] == FAULT and len(x[2]) > 7]
        old = seen[-1][0] - flags[-1][0] if flags else None
        if name == "faultfirst":
            check(any(v == 0xCA for _, v in flags) and flags[-1][1] == 0xCA and old < 1.0,
                  "0x617 B7 = 0xCA was on the segment, to the end", "%d of 0x617" % len(flags))
        elif name == "nostatus":
            check(not flags, "no 0x617 was on the segment", "%d" % len(flags))
        else:
            check(flags and all(v == 0xC8 for _, v in flags) and old >= OLD_S,
                  "0x617 was on the segment with 0xC8, and its last is old", (len(flags), old))
        vcm, mine = sum(1 for x in seen if x[1] == STATUS), runner_frames(seen)
        check(vcm >= 1500 and mine == 0, "the runner sent nothing", "%d; the VCM sent %d" % (mine, vcm))
        check("ARMED" not in ev, "it did not arm", ev)
        why = [e for e in ev if e.startswith((WAITING, REFUSED))]
        check(any(e.startswith(WAITING) for e in why) and sum(1 for e in why if e.startswith(REFUSED)) == 1,
              "it waited, then gave up, once", ev)
        check(why and all("0x617" in e and ("0xCA" in e) == (name == "faultfirst") for e in why),
              "the reason names 0x617%s" % (" and 0xCA" if name == "faultfirst" else ", and no 0xCA"), why)
        check(says("RECOVERY     - not assessed"), "RECOVERY not assessed", short)
        check(not says("INHIBIT"), "nothing is said of an inhibit", short)
    elif name in FAULT_SCN:
        t, before, after = split_at_fault(got["seen"])
        n_before, n_after = runner_frames(before), runner_frames(after)
        vcm = sum(1 for x in after if x[1] == STATUS)
        check(t is not None, "0x617 B7 = 0xCA was on the segment")
        check(on_ca == 1, "it disarms on 0xCA, once", ev)
        check(n_before >= 100, "the runner was sending before it", "%d frames" % n_before)
        check(vcm >= 500 and n_after == 0, "later than %.0f ms after it the runner sent nothing"
              % (LATE_S * 1e3), "%d; the VCM sent %d" % (n_after, vcm))
        check(says("NOTE         - 0x617 B7 hit 0xCA"), "the verdict notes the 0xCA", short)
        if name == "faultclear":
            check(says("RECOVERY     - GOOD"), "RECOVERY GOOD: the inverter follows the VCM", short)
            check(b.get("failed_starts") == "0" and int(b.get("rpm", 0)) >= RUNS_RPM,
                  "the VCM's start caught, at the first request", b)
        else:
            check(says("RECOVERY     - LATCHED FAULT"), "RECOVERY LATCHED FAULT", short)
    return c


def self_check():
    """The counting of the runner's frames, on made-up segments."""
    vcm = lambda t: [(t, CMD, b""), (t + 0.0001, STATUS, b"")]             # noqa: E731
    ca = lambda t, v: [(t + 0.0002, FAULT, bytes(7) + bytes((v,)))]          # noqa: E731
    mine = lambda t: [(t + 0.0015, CMD, b"")]                              # noqa: E731

    def seg(until, first_ca=100):
        s = []
        for k in range(300):
            t = k * 0.01
            s += vcm(t) + (ca(t, 0xCA if k >= first_ca else 0xC8) if k % 10 == 0 else [])
            s += mine(t) if k < until else []
        return split_at_fault(s)
    r = []
    t, b, a = seg(101)
    r.append((t is not None and runner_frames(b) == 100 and runner_frames(a) == 0,
              "made up: a runner that stops within one frame: 100 before, 0 after"))
    t, b, a = seg(300)
    r.append((runner_frames(a) > 100, "made up: a runner that goes on is seen after 0xCA"))
    t, b, a = seg(110)
    r.append((runner_frames(a) > 0, "made up: a runner that stops 0.1 s late is seen"))
    t, b, a = split_at_fault(vcm(0.0) + ca(0.0, 0xCA) + sum((vcm(k * 0.01) for k in range(1, 20)), [])
                             + vcm(0.2)[:1])
    r.append((t is not None and len(a) > 10 and runner_frames(a) == 0,
              "made up: a recording that ends between the VCM's 0x051 and its 0x644 leaves none over"))
    t, b, a = seg(101, first_ca=1000)
    r.append((t is None, "made up: 0xC8 alone is no fault"))
    quiet = sum((vcm(k * 0.01) for k in range(20)), [])
    cut = quiet[1:] + vcm(0.2)[:1]          # starts with a 0x644, ends with a 0x051
    r.append((runner_frames(whole_pairs(quiet)) == 0 and runner_frames(whole_pairs(cut)) == 0,
              "made up: a silent runner has no frame, wherever the recording is cut"))
    r.append((runner_frames(whole_pairs(quiet[:20] + mine(0.09) + quiet[20:])) == 1,
              "made up: one frame of the runner's is seen"))
    s = sum((vcm(k * 0.01) + (ca(k * 0.01, 0xC8) if k % 10 == 0 and not 50 < k < 170 else [])
             + (mine(k * 0.01) if k < 151 else []) for k in range(400)), [])
    t, gap = longest_gap(s)
    r.append((abs(t - 0.5002) < 1e-6 and abs(gap - 1.2) < 1e-6, "made up: a gap of 1.2 s is found, and where it starts"))
    r.append((runner_frames(between(s, t + 0.5, t + 0.95)) >= 40 and runner_frames(between(s, t + 1.05, 99)) == 0,
              "made up: a runner that stops 1.0 s into it: frames before that, and none after"))
    r.append((longest_gap(s[:s.index(ca(0.5, 0xC8)[0]) + 1] + vcm(3.0))[1] > 2.4 and longest_gap(quiet) is None,
              "made up: 0x617 that stops for good is a gap, and none at all is not"))
    t, gap = longest_gap(quiet + [(x[0] + 0.6, x[1], x[2]) for x in quiet], CMD)
    r.append((abs(t - 0.19) < 1e-6 and abs(gap - 0.41) < 1e-6, "made up: a gap in 0x051 is found, and where it starts"))
    return r


def show(tag, checks):
    for ok, what, detail in checks:
        print("  %-4s %s: %s%s" % ("ok" if ok else "FAIL", tag, what, "" if ok else "  <- %s" % (detail,)), flush=True)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--exec":
        return exec_edited(sys.argv[2:])
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="scenario names, or with --mutants their numbers")
    ap.add_argument("--out", default=None, help="keep the runs' outputs here (default: removed)")
    ap.add_argument("--mutants", action="store_true")
    ap.add_argument("--channel", default=GROUP, help="the segment's multicast group (default %(default)s)")
    ap.add_argument("--port", type=int, default=PORT, help="and its port (default %(default)s)")
    a = ap.parse_args()
    globals().update(GROUP=a.channel, PORT=a.port)
    if a.out:
        out = os.path.abspath(a.out)
        os.makedirs(out, exist_ok=True)
    else:
        sys.path.insert(0, HERE)
        import gi_paths
        out = gi_paths.scratch("test_rehearsal")
    if not a.mutants:
        names = a.only.split(",") if a.only else list(SCENARIOS)
        checks = [(ok, what, "") for ok, what in self_check()]
        show("self", checks)
        for n in names:
            got = run_one(n, out, n)
            c = [(False, "died", d) for d in got["died"]] or judge(n, got)
            show(n, c)
            checks += c
        bad = sum(1 for c in checks if not c[0])
        print("\n%s, %d ok, %d FAIL" % ("FAIL" if bad else "PASS", len(checks) - bad, bad))
        return 1 if bad else 0
    which = [int(x) for x in a.only.split(",")] if a.only else list(range(1, len(MUTANTS) + 1))
    bad = 0
    for n in sorted({MUTANTS[i - 1][2] for i in which}):
        got = run_one(n, out, "m0_" + n, -1)
        c = got["died"] or [x for x in judge(n, got) if not x[0]]
        print("%-8s m0 the control, %s%s" % ("FAIL" if c else "PASS", n, "  <- %s" % c if c else ""), flush=True)
        bad += bool(c)
    if bad:
        print("\nthe control fails: no kill counts")
        return 1
    for i in which:
        name, _, scn = MUTANTS[i - 1][:3]
        got = run_one(scn, out, "m%d_%s" % (i, scn), i - 1)
        c = [x for x in judge(scn, got) if not x[0]]
        word = "ERROR" if got["died"] else "KILLED" if c else "SURVIVED"
        bad += word != "KILLED"
        print("%-8s m%d %s (%s)  <- %s" % (word, i, name, scn, got["died"] or [x[1] for x in c]), flush=True)
    print("\n%d of %d killed by a check; the control passes" % (len(which) - bad, len(which)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
