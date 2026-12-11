"""Tests of the wall-clock slots, the per-check virtual buses and their
isolation monitor (vtrux_bench/run/vbus.py and the engine's rules
wallclock_slots, slot_concurrency, bus_alloc, bus_precheck,
isolation_void). Linux only (ss, /proc). No hardware.

    python -B shared/bench/tests/test_vbus.py            every test
    python -B shared/bench/tests/test_vbus.py --can-fail  the control first
        (every test unchanged, which must pass), then each test again with
        a rule it guards switched off (MUTANTS: every rule of vbus.RULES and
        the engine's five has one); each must then fail

The checks run a fake simulator (SIM, written to this run's folder) that
opens each segment of its VTRUX_BUS_ALLOC as python-can's udp_multicast
does (bound to the port on every address, SO_REUSEADDR and SO_REUSEPORT,
joined to the group, TTL 0) and sends on it for a while, from that socket
("bound", as python-can does) or from one of its own ("own"); it writes
when it started and ended. Foreign traffic comes from separate processes
without the check's token. Every socket that sends joins the group first,
so TTL 0 keeps every datagram on this host (AGENTS.md "A virtual CAN bus is
not automatically local"). The groups and ports are this run's own: groups
239.0.<200..>.x and ports from 45000 + 10 x (pid mod 400), so no bench of
another session is touched. Scratch is this run's own folder (_scratch.py).
"""

import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import _scratch                                       # noqa: E402
from vtrux_bench.run import engine as E               # noqa: E402
from vtrux_bench.run import vbus as VB                # noqa: E402
from vtrux_bench.run.model import Check, Group, Suite  # noqa: E402

PY = sys.executable
SCRATCH = _scratch.run_dir("vbus")
PORT_BASE = 45000 + 10 * (os.getpid() % 400)
GROUP_THIRD = 200
SEGS = ["a", "b"]

SIM = os.path.join(SCRATCH, "_fake_sim.py")
with open(SIM, "w", encoding="utf-8", newline="\n") as _f:
    _f.write(r'''import json, os, socket, struct, sys, time
mode, dur, out = sys.argv[1], float(sys.argv[2]), sys.argv[3]
alloc = os.environ.get("VTRUX_BUS_ALLOC") or sys.argv[4]
segs = []
for part in alloc.split(","):
    seg, rest = part.split("=", 1)
    g, p = rest.rsplit(":", 1)
    segs.append((seg, g, int(p)))
t0 = time.time()
socks = []
for seg, g, p in segs:
    if mode in ("bound", "own", "hold"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        s.bind(("", p))
    else:                       # "foreign": a sender of its own, joined, on no allocated port
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.bind(("", 0))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                 struct.pack("4s4s", socket.inet_aton(g), socket.inet_aton("0.0.0.0")))
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 0)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    socks.append((s, g, p))
own = None
if mode == "own":
    own = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    own.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 0)
    own.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
end = time.time() + dur
n = 0
while time.time() < end:
    if mode != "hold":
        for s, g, p in socks:
            (own or s).sendto(b"frame", (g, p))
            n += 1
    time.sleep(0.02)
with open(os.path.join(out, "sim.json"), "w") as f:
    json.dump({"t0": t0, "t1": time.time(), "sent": n,
               "alloc": os.environ.get("VTRUX_BUS_ALLOC"),
               "token": bool(os.environ.get("VTRUX_CHECK_TOKEN"))}, f)
''')


def settings(env_root, slots=1, **bus):
    b = {"group_third": GROUP_THIRD, "port_base": PORT_BASE, "port_stride": 10,
         "listen_s": 0.5, "poll_s": 0.3}
    b.update(bus)
    return dict(runs_root=os.path.join(env_root, "runs"),
                bench_holder=os.path.join(env_root, "bench-holder.md"),
                hosts={"local": {"python": [PY, "-B"], "wallclock_slots": slots}},
                scratch=env_root, pause_poll_s=0.2, wallclock_poll_s=0.2, bus_alloc=b)


def root(name):
    """A fresh folder for one run of a test (each mutant runs it again)."""
    d = os.path.join(SCRATCH, "%s_%d" % (name, time.monotonic_ns()))
    os.makedirs(d)
    with open(os.path.join(d, "bench-holder.md"), "w", encoding="utf-8") as f:
        f.write("# Bench holder\n\n## Lock\n\n**Holder:** nobody\n")
    return d


def sim(cid, mode="bound", dur=2.0, **kw):
    return Check(cid, [SIM, mode, str(dur), "{outdir}", "{bus_alloc}"], python=True,
                 cls="wallclock", bus=list(SEGS), timeout_s=60, **kw)


def run(suite_groups, s):
    eng = E.Engine(Suite(name="t", role="tester (test-suite)", groups=suite_groups), s,
                   out=lambda *a: None)
    rec = eng.run()
    return eng, rec


def results(rec):
    return {r["id"]: r for r in rec["results"]}


def events(eng, kind):
    out = []
    with open(os.path.join(eng.run_dir, "progress.jsonl"), encoding="utf-8") as f:
        for ln in f:
            e = json.loads(ln)
            if e.get("type") == "event" and e.get("kind") == kind:
                out.append(e)
    return out


def sim_out(eng, group, cid):
    p = os.path.join(eng.run_dir, group, cid, "sim.json")
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def foreign(mode, alloc, dur):
    """A process without the check's token: a sender of its own ("foreign")
    or a holder of the allocated ports ("hold")."""
    env = {k: v for k, v in os.environ.items() if k not in (VB.TOKEN_ENV, VB.ALLOC_ENV)}
    out = os.path.join(SCRATCH, "_foreign_%s_%d" % (mode, time.monotonic_ns()))
    os.makedirs(out)
    return subprocess.Popen([PY, "-B", SIM, mode, str(dur), out, VB.format_alloc(alloc)],
                            env=env)


def slot0():
    return VB.allocation(settings(SCRATCH), 0, SEGS)


def overlap(a, b):
    return min(a["t1"], b["t1"]) - max(a["t0"], b["t0"])


# ---- the tests --------------------------------------------------------------
def test_slots_side_by_side():
    """With two slots, a group's three slotted checks run two at a time, each
    on its own slot's bus (its own groups and ports, given as {bus_alloc}
    and VTRUX_BUS_ALLOC, with a token), never three at once; each sends from
    the socket it receives on, as python-can does, and its monitor counts
    its segments and finds nothing foreign: all PASS, no VOID."""
    s = settings(root("side"), slots=2)
    eng, rec = run([Group("m", [sim("s1"), sim("s2"), sim("s3")])], s)
    r = results(rec)
    assert all(r["m/%s" % c]["verdict"] == "PASS" for c in ("s1", "s2", "s3")), \
        {k: (v["verdict"], v.get("detail")) for k, v in r.items()}
    o = {c: sim_out(eng, "m", c) for c in ("s1", "s2", "s3")}
    assert all(x["token"] for x in o.values()), o
    allocs = [x["alloc"] for x in o.values()]
    assert o["s1"]["alloc"] != o["s2"]["alloc"], allocs
    assert overlap(o["s1"], o["s2"]) > 1.0, "s1 and s2 did not run side by side"
    assert overlap(o["s1"], o["s3"]) <= 0 or overlap(o["s2"], o["s3"]) <= 0, \
        "three ran at once on two slots"
    iso = {e["check"]: e for e in events(eng, "isolation")}
    assert set(iso) == {"m/s1", "m/s2", "m/s3"}, iso
    for e in iso.values():
        assert e["void"] is None and e["foreign_datagrams"] == 0, e
        assert all(e["counts"][g] > 20 for g in SEGS) and all(e["fps"][g] > 5 for g in SEGS), e


def test_alloc_given():
    """Slot 0's bus is the settings' first: groups 239.0.<group_third>.1 and
    .2, ports port_base and port_base + 1, as {bus_alloc} and in the
    environment (rule bus_alloc)."""
    s = settings(root("alloc"), slots=1)
    eng, rec = run([Group("m", [sim("one", dur=0.5)])], s)
    o = sim_out(eng, "m", "one")
    want = "a=239.0.%d.1:%d,b=239.0.%d.2:%d" % (GROUP_THIRD, PORT_BASE, GROUP_THIRD,
                                                 PORT_BASE + 1)
    assert o["alloc"] == want and o["token"], o
    assert results(rec)["m/one"]["verdict"] == "PASS", rec["results"]


def test_bound_refused():
    """A socket already bound to a port of the check's bus: the check is
    NOT-RUN "refused" before it starts (AGENTS.md "One simulator bench per
    set of ports")."""
    s = settings(root("bound"), slots=1)
    g, p = slot0()["a"]
    blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
    blocker.bind(("", p))
    try:
        eng, rec = run([Group("m", [sim("one", dur=0.5)])], s)
    finally:
        blocker.close()
    r = results(rec)["m/one"]
    assert r["verdict"] == "NOT-RUN" and "already bound" in r["detail"], r
    assert not os.path.exists(os.path.join(eng.run_dir, "m", "one", "sim.json"))


def test_listen_refused():
    """A datagram heard on the check's segments before it starts (here a
    sender of its own, holding none of its ports): NOT-RUN "refused"."""
    s = settings(root("listen"), slots=1, listen_s=1.0)
    noise = foreign("foreign", slot0(), 8.0)
    try:
        time.sleep(0.5)
        eng, rec = run([Group("m", [sim("one", dur=0.5)])], s)
    finally:
        noise.kill()
        noise.wait()
    r = results(rec)["m/one"]
    assert r["verdict"] == "NOT-RUN" and "heard on its bus" in r["detail"], r


def test_same_allocation_void():
    """The monitor's can-fail (job B): two checks given the same bus (the
    slots' groups and ports made equal) run at once, with the pre-check off
    so the second is not refused: each sees the other's datagrams and
    sockets on its ports, and both come out VOID with the count."""
    VB.RULES["distinct_slots"] = False
    saved = E.RULES["bus_precheck"]
    E.RULES["bus_precheck"] = False
    try:
        s = settings(root("same"), slots=2)
        eng, rec = run([Group("m", [sim("x1", dur=3.0), sim("x2", dur=3.0)])], s)
    finally:
        VB.RULES["distinct_slots"] = True
        E.RULES["bus_precheck"] = saved
    r = results(rec)
    for c in ("m/x1", "m/x2"):
        assert r[c]["verdict"] == "VOID" and "isolation:" in r[c]["detail"], r[c]
        assert r[c].get("judged") == "PASS", r[c]
    iso = {e["check"]: e for e in events(eng, "isolation")}
    assert all(iso[c]["foreign_datagrams"] > 0 for c in ("m/x1", "m/x2")), iso


def test_foreign_sender_void():
    """A process without the check's token sends into its bus from a port of
    its own while the check runs, holding none of the check's ports: the
    check is VOID, the sender's port and count named."""
    s = settings(root("fsend"), slots=1)
    holder = {}

    def start_noise():
        time.sleep(1.2)                      # after the listen, while it runs
        holder["p"] = foreign("foreign", slot0(), 1.5)
    t = threading.Thread(target=start_noise)
    t.start()
    try:
        eng, rec = run([Group("m", [sim("one", mode="own", dur=4.0)])], s)
    finally:
        t.join()
        holder["p"].wait()
    r = results(rec)["m/one"]
    assert r["verdict"] == "VOID" and "not this check's" in r["detail"], r
    e = events(eng, "isolation")[0]
    assert e["foreign"] and not e["foreign_holders"], e


def test_foreign_holder_void():
    """A process without the check's token holds a socket on a port of the
    check's bus while it runs, sending nothing (the check sends from ports
    of its own, so no datagram is foreign): VOID, the holder named."""
    s = settings(root("fhold"), slots=1)
    holder = {}

    def start_hold():
        time.sleep(1.2)
        holder["p"] = foreign("hold", slot0(), 2.0)
    t = threading.Thread(target=start_hold)
    t.start()
    try:
        eng, rec = run([Group("m", [sim("one", mode="own", dur=4.0)])], s)
    finally:
        t.join()
        holder["p"].wait()
    r = results(rec)["m/one"]
    assert r["verdict"] == "VOID" and "held an allocated port" in r["detail"], r
    e = events(eng, "isolation")[0]
    assert e["foreign_holders"] and not e["foreign"], e


def test_unattributed_void():
    """A sender no process could be found for (gone before the monitor
    looked; here an ss that lists nothing): its datagrams count as foreign,
    and the monitor's report says VOID, naming them unattributed."""
    fake_ss = os.path.join(SCRATCH, "_fake_ss.py")
    with open(fake_ss, "w", encoding="utf-8", newline="\n") as f:
        f.write("pass\n")
    a = slot0()
    m = VB.Monitor(a, "no-such-token", poll_s=0.2, ss=(PY, "-B", fake_ss)).open()
    m.start()
    p = foreign("foreign", a, 0.6)
    p.wait()
    rep = m.stop()
    assert sum(rep["counts"].values()) > 5, rep
    assert rep["unattributed"] and rep["void"] and "unattributed" in rep["void"], rep


def test_parse_alloc():
    """format_alloc and parse_alloc are inverse; a bad string is refused;
    slots past the ports or groups the settings give are refused."""
    a = VB.allocation(settings(SCRATCH), 3, ["v", "c", "p"])
    assert a == {"v": ("239.0.%d.1" % (GROUP_THIRD + 3), PORT_BASE + 30),
                 "c": ("239.0.%d.2" % (GROUP_THIRD + 3), PORT_BASE + 31),
                 "p": ("239.0.%d.3" % (GROUP_THIRD + 3), PORT_BASE + 32)}, a
    assert VB.parse_alloc(VB.format_alloc(a)) == a
    for bad in ("nonsense", "v=1.2.3.4"):
        try:
            VB.parse_alloc(bad)
        except VB.BusError:
            continue
        raise AssertionError("parsed %r" % bad)
    try:
        VB.allocation(settings(SCRATCH), 60, ["v"])
    except VB.BusError:
        pass
    else:
        raise AssertionError("a slot past the groups was given")


def test_slots_need_alloc():
    """More than one slot without settings.bus_alloc is refused (each slot
    needs a bus of its own)."""
    s = settings(root("noalloc"), slots=2)
    del s["bus_alloc"]
    try:
        run([Group("m", [sim("one", dur=0.2)])], s)
    except E.SuiteError as e:
        assert "bus_alloc" in str(e), e
        return
    raise AssertionError("two slots without bus_alloc were taken")


def wait_for(pred, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def fork_child(after_signal):
    """Fork this process (the monitor's, which stands in for the runner:
    Monitor's runner_pids default to this PID). The child holds every
    socket this process holds, as a runner's child does between fork and
    exec, and waits for a byte on a pipe; then it calls after_signal() and
    exits. -> (pid, the pipe's write end)."""
    import warnings
    r, w = os.pipe()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)   # fork with threads alive
        pid = os.fork()
    if pid == 0:
        try:
            os.close(w)
            os.read(r, 1)
            after_signal()
        finally:
            os._exit(0)
    os.close(r)
    return pid, w


def end_child(pid, w):
    if w is not None:
        try:
            os.write(w, b"x")
            os.close(w)
        except OSError:
            pass
    try:
        os.kill(pid, 9)
    except OSError:
        pass
    os.waitpid(pid, 0)


def test_fork_copy_not_foreign():
    """Item V (the charge-interposer reviewer, 2026-12-04 and 2026-12-05;
    run emulated_sc_03fb825b's 11 VOIDs): a child the monitor's own process
    forks, holding the monitor's sockets and not exec'd (the runner's child
    between fork and exec, with the runner's environment and no token).
    ss lists it on an allocated port, and it is not foreign: no foreign
    holder, no VOID, and the report counts it as a fork copy."""
    a = slot0()
    port = a["a"][1]
    m = VB.Monitor(a, "no-such-token").open()
    pid, w = fork_child(lambda: None)
    try:
        assert wait_for(lambda: pid in VB.holders(port, VB.ss_lines()), 5), \
            "ss never listed the forked child on port %d" % port
        m.attribute()
        rep = m.report()
    finally:
        end_child(pid, w)
        m.close()
    assert not rep["foreign_holders"] and rep["void"] is None, rep
    assert pid in m.fork_copies and rep["fork_copies"] >= 1, rep


def test_fork_copy_then_exec():
    """Item V, the reviewer's note (2026-12-05): a child forked by the
    monitor's process is seen once as a fork copy before its exec (not
    foreign), then execs a program without the token that binds an
    allocated port and keeps it (the fake simulator's "hold"). The next
    scan judges it by the token, so it is foreign and the monitor says
    VOID: the fork-copy verdict is not cached, and a child of the runner
    that has exec'd is not the runner."""
    a = slot0()
    port = a["a"][1]
    out = os.path.join(SCRATCH, "_exec_%d" % time.monotonic_ns())
    os.makedirs(out)
    env = {k: v for k, v in os.environ.items() if k not in (VB.TOKEN_ENV, VB.ALLOC_ENV)}
    argv = [PY, "-B", SIM, "hold", "8.0", out, VB.format_alloc(a)]
    m = VB.Monitor(a, "no-such-token").open()
    pid, w = fork_child(lambda: os.execve(PY, argv, env))
    try:
        assert wait_for(lambda: pid in VB.holders(port, VB.ss_lines()), 5), \
            "ss never listed the forked child on port %d" % port
        m.attribute()
        first = m.report()
        seen_copy = pid in m.fork_copies
        os.write(w, b"x")
        os.close(w)
        w = None
        me = VB.cmdline(os.getpid())
        assert wait_for(lambda: VB.cmdline(pid) not in (None, me)
                        and pid in VB.holders(port, VB.ss_lines()), 10), \
            "the child did not exec and bind port %d" % port
        m.attribute()
        rep = m.report()
    finally:
        end_child(pid, w)
        m.close()
    assert seen_copy and not first["foreign_holders"] and first["void"] is None, first
    assert str(pid) in rep["foreign_holders"] and "held an allocated port" in rep["void"], rep


def test_fork_copy_rule():
    """fork_copy on a made-up /proc: a child of a runner PID with that
    runner's command line is a fork copy; a child with another command
    line (it has exec'd) is not, nor a process with the runner's command
    line whose parent is no runner PID (the same command started
    elsewhere), nor one with an empty command line; a process whose
    status or command line cannot be read, or that is gone, gives None.
    The Monitor reads each runner PID's command line from the same /proc."""
    proc = os.path.join(SCRATCH, "_proc_%d" % time.monotonic_ns())
    run_cmd = b"python3.13\0-m\0vtrux_bench.run\0run\0"

    def mk(pid, ppid=None, cmd=None):
        d = os.path.join(proc, str(pid))
        os.makedirs(d)
        if ppid is not None:
            with open(os.path.join(d, "status"), "w", encoding="ascii") as f:
                f.write("Name:\tpython3.13\nState:\tS (sleeping)\nPid:\t%d\nPPid:\t%d\n"
                        % (pid, ppid))
        if cmd is not None:
            with open(os.path.join(d, "cmdline"), "wb") as f:
                f.write(cmd)
    mk(100, 1, run_cmd)                    # the runner
    mk(101, 100, run_cmd)                  # its fork copy
    mk(102, 100, b"ss\0-H\0-uanp\0")       # its child after exec
    mk(103, 555, run_cmd)                  # the same command, another parent
    mk(104, 100, b"")                      # empty command line
    mk(105, 100)                           # no cmdline readable
    mk(106, None, run_cmd)                 # no status readable
    rc = {100: run_cmd}
    got = {p: VB.fork_copy(p, rc, proc) for p in (101, 102, 103, 104, 105, 106, 107)}
    want = {101: True, 102: False, 103: False, 104: False, 105: None, 106: None, 107: None}
    assert got == want, got
    m = VB.Monitor({}, "t", runner_pids={100}, proc=proc)
    assert m.runner_cmdlines == rc, m.runner_cmdlines
    assert m._is_runner(101) and not m._is_runner(103), m.fork_copies


FAKE_SS = os.path.join(SCRATCH, "_fake_ss_lines.py")    # not test_unattributed_void's
with open(FAKE_SS, "w", encoding="utf-8", newline="\n") as _f:
    _f.write("import sys\n"
             "assert sys.argv[2:] == ['-H', '-uanpe'], sys.argv\n"
             "sys.stdout.write(open(sys.argv[1]).read())\n")

RUN_CMD = b"python3.13\0-m\0vtrux_bench.run\0run\0"


class FakeHost:
    """A made-up /proc and an ss that prints the lines given (the re-check,
    2026-12-08). The runner is PID 100. A holder is a made-up process with
    its parent, command line, environment, stat and socket fds; the ss line
    names it on a port with an inode. sleep() stands for the re-check's
    wait: it runs what was asked to happen in the meantime (the holder
    lets go of its fds)."""

    def __init__(self):
        self.proc = os.path.join(SCRATCH, "_proc_%d" % time.monotonic_ns())
        os.makedirs(self.proc)
        self.lines_file = self.proc + ".ss"
        self.lines = []
        self.meanwhile = []
        self.slept = []
        self.mk(100, 1, RUN_CMD)

    def mk(self, pid, ppid, cmd, env=(), fds=(), start=123456):
        d = os.path.join(self.proc, str(pid))
        os.makedirs(os.path.join(d, "fd"))
        with open(os.path.join(d, "status"), "w", encoding="ascii") as f:
            f.write("Name:\tx\nPid:\t%d\nPPid:\t%d\n" % (pid, ppid))
        with open(os.path.join(d, "cmdline"), "wb") as f:
            f.write(cmd)
        with open(os.path.join(d, "environ"), "wb") as f:
            f.write(b"".join(e.encode() + b"\0" for e in ("HOME=/h",) + tuple(env)))
        with open(os.path.join(d, "stat"), "w", encoding="ascii") as f:
            # a comm holding ") " (split after the last ')'), then field 22
            f.write("%d (x) y) S %d %s %d 0 0\n" % (pid, ppid, " ".join(["0"] * 17), start))
        for i, ino in enumerate(fds):
            os.symlink("socket:[%d]" % ino, os.path.join(d, "fd", str(3 + i)))

    def hold(self, pid, port, ino, name="x"):
        """ino None: an ss line with no "ino:" field. name: the process
        name ss gives."""
        self.lines.append(
            'UNCONN 0 0 0.0.0.0:%d 0.0.0.0:* users:(("%s",pid=%d,fd=3)) '
            'uid:1000 %ssk:1 <->'
            % (port, name, pid, "" if ino is None else "ino:%d " % ino))

    def let_go(self, pid):
        """In the re-check's wait, pid closes every fd (it exec'd)."""
        def go():
            d = os.path.join(self.proc, str(pid), "fd")
            for n in os.listdir(d):
                os.unlink(os.path.join(d, n))
        self.meanwhile.append(go)

    def sleep(self, s):
        self.slept.append(s)
        for fn in self.meanwhile:
            fn()

    def monitor(self, alloc, token="tok-mine"):
        with open(self.lines_file, "w") as f:
            f.write("".join(ln + "\n" for ln in self.lines))
        return VB.Monitor(alloc, token, ss=(PY, "-B", FAKE_SS, self.lines_file),
                          runner_pids={100}, proc=self.proc, sleep=self.sleep)


def test_recheck_let_go():
    """The re-check, case (i) (the charge-interposer reviewer's Q2 ruling
    (b), 2026-12-08): a holder without the token on an allocated port,
    child of the runner, that has exec'd (another command line) and holds
    none of the inodes ss gave for it at the re-check, about 0.05 s later.
    It is recorded (recheck "gone", parent_is "runner") and does not make
    the check VOID. Can-fail: no re-check, so it is VOID as before."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(201, 100, b"ss\0-H\0-uanpe\0", fds=[5001])
    h.hold(201, port, 5001)
    h.let_go(201)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("201", {})
    assert rep["void"] is None and not rep["foreign_holders"], rep
    assert d.get("recheck") == "gone" and d.get("parent_is") == "runner" \
        and d.get("void") is False and rep["excused_holders"] == 1, rep
    assert h.slept == [VB.RECHECK_S], h.slept


def test_recheck_check_parent():
    """The re-check, case (i) with the parent a process of the same check
    (it carries the check's token): let go at the re-check, so recorded
    (parent_is "check") and not VOID. Can-fail: only a runner PID counts as
    the parent, so it is VOID."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(300, 100, b"sim\0", env=["%s=tok-mine" % VB.TOKEN_ENV])
    h.mk(202, 300, b"date\0", fds=[5002])
    h.hold(202, port, 5002)
    h.let_go(202)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("202", {})
    assert rep["void"] is None and d.get("parent_is") == "check" \
        and d.get("recheck") == "gone", rep


def test_recheck_still_held():
    """The re-check, case (ii): a real holder, child of the runner, that
    still holds the inode at the re-check: VOID, as before. Every field is
    recorded: port, inodes, PPid, parent_is, command line, start time,
    another check's token (none here; test_recheck_other_check has one),
    the re-check's result. Can-fail: the inode not
    looked at (only the parent), so it is not VOID; and with the fields
    off, they are missing."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(203, 100, b"other-sim\0--x\0", fds=[7, 5003], start=987654)
    h.hold(203, port, 5003)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("203", {})
    assert rep["foreign_holders"] == {"203": port} and \
        "held an allocated port" in (rep["void"] or ""), rep
    want = {"port": port, "ports": [port], "inodes": [5003], "ppid": 100,
            "parent_is": "runner", "env_read": True, "cmdline": "other-sim --x",
            "start_time": 987654, "other_token": None, "recheck": "held",
            "void": True,
            "seen": {"ss_name": "x", "cmdline": "other-sim --x", "ppid": 100}}
    assert d == want, d


def test_recheck_foreign_parent():
    """The re-check, case (iii): a holder that lets go of the inode by the
    re-check but whose parent is neither a runner PID nor a process of the
    check: VOID. Can-fail: the parent not looked at (only the inode), so it
    is not VOID."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(555, 1, b"someone-else\0")
    h.mk(204, 555, b"tool\0", fds=[5004])
    h.hold(204, port, 5004)
    h.let_go(204)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("204", {})
    assert rep["foreign_holders"] == {"204": port} and d.get("recheck") == "gone" \
        and d.get("parent_is") == "other" and d.get("void") is True, rep


def test_recheck_other_check():
    """The re-check, condition (3) (the tester's addition, 2026-12-08):
    another check's process is a runner child too. One that carries
    another check's token and lets go of the inode by the re-check (it
    ended) is VOID. Can-fail: the other token not looked at, so it is not
    VOID (test_same_allocation_void then passes or fails by timing)."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(208, 100, b"other-check-sim\0", env=["%s=tok-other" % VB.TOKEN_ENV],
         fds=[5008])
    h.hold(208, port, 5008)
    h.let_go(208)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("208", {})
    assert rep["foreign_holders"] == {"208": port} and d.get("recheck") == "gone" \
        and d.get("other_token") == ["tok-other"] and d.get("void") is True, rep


def test_recheck_gone_process():
    """A holder whose process is gone by the re-check holds nothing
    (recheck "gone"); with the runner as its parent it is not VOID. A
    holder whose fds cannot be read (recheck "not read") is VOID. And
    fd_inodes, start_time and tokens on the made-up /proc."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(205, 100, b"x\0", fds=[5005])
    h.hold(205, port, 5005)
    h.meanwhile.append(lambda: _remove(os.path.join(h.proc, "205")))
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    assert rep["void"] is None and rep["holders"]["205"]["recheck"] == "gone", rep
    assert VB.fd_inodes(205, h.proc) == set() and VB.fd_inodes(100, h.proc) == set()
    h.mk(206, 100, b"x\0", fds=[11, 12], start=42)
    assert VB.fd_inodes(206, h.proc) == {11, 12}, VB.fd_inodes(206, h.proc)
    assert VB.start_time(206, h.proc) == 42 and VB.start_time(999, h.proc) is None
    assert VB.tokens(206, h.proc) == [] and VB.tokens(999, h.proc) is None
    h2 = FakeHost()
    h2.mk(207, 100, b"x\0", fds=[5007])
    h2.hold(207, port, 5007)
    os.chmod(os.path.join(h2.proc, "207", "fd"), 0)
    try:
        m2 = h2.monitor(a)
        m2.attribute()
        rep2 = m2.report()
    finally:
        os.chmod(os.path.join(h2.proc, "207", "fd"), 0o755)
    assert rep2["holders"]["207"]["recheck"] == "not read" and \
        rep2["foreign_holders"] == {"207": port}, rep2


def test_recheck_no_inode():
    """The re-check fails closed (the gen-inhibit reviewer's objection to
    20d18d9b, upheld by the charge-interposer reviewer, 2026-12-08): an ss
    line with no "ino:" gives no inode to look for. A runner child with no
    other token on that line, that still holds a socket, is recorded
    (recheck "no inode") and makes the check VOID. Can-fail: the empty
    inode set read as "gone", so it is excused."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(209, 100, b"x\0", fds=[5009])
    h.hold(209, port, None)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("209", {})
    assert rep["foreign_holders"] == {"209": port} and d.get("inodes") == [] \
        and d.get("recheck") == "no inode" and d.get("void") is True, rep


def test_recheck_pid_reused():
    """The re-check: the holder ends in the wait and another process gets
    its PID (another start time, no fds). What was recorded is not of the
    process found now: recheck "pid reused", VOID. Can-fail: the start
    time not compared, so it reads "gone" and is excused."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(210, 100, b"x\0", fds=[5010], start=1000)
    h.hold(210, port, 5010)

    def reuse():
        _remove(os.path.join(h.proc, "210"))
        h.mk(210, 100, b"y\0", start=2000)
    h.meanwhile.append(reuse)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("210", {})
    assert rep["foreign_holders"] == {"210": port} and d.get("start_time") == 1000 \
        and d.get("recheck") == "pid reused" and d.get("void") is True, rep


def _void_ports(void_text):
    """{pid: [ports]} as the VOID text names the holders."""
    import re
    return {int(p): [int(x) for x in ports.split("+")]
            for p, ports in re.findall(r"pid (\d+) on ([\d+]+)", void_text or "")}


def test_holder_two_ports():
    """One record per holder (the charge-interposer reviewer's batch of
    2026-12-10, user approved): a holder found on two allocated ports in one
    scan gets one record, with the first port as "port", both as "ports"
    and the inodes of both, and the VOID text names the same ports as the
    record. In run emulated_sc_ab733c20 the VOID text said "pid 2272868 on
    31351" and the record 31352. Can-fail: a record per port, so the VOID
    index keeps the first port and the record the last."""
    a = slot0()
    pa, pb = a["a"][1], a["b"][1]
    h = FakeHost()
    h.mk(211, 100, b"sim\0--two\0", fds=[5011, 5012])
    h.hold(211, pa, 5011)
    h.hold(211, pb, 5012)
    m = h.monitor(a)
    m.attribute()
    rep = m.report()
    d = rep["holders"].get("211", {})
    assert rep["foreign_holders"] == {"211": pa}, rep
    assert d.get("port") == pa and d.get("ports") == [pa, pb] \
        and d.get("inodes") == [5011, 5012] and d.get("void") is True, d
    named = _void_ports(rep["void"])
    assert named == {211: [pa, pb]}, (named, rep["void"])
    for pid, port in rep["foreign_holders"].items():
        rd = rep["holders"][pid]
        assert rd["port"] == port and named[int(pid)] == rd["ports"], (pid, rd, named)


def test_holder_seen():
    """What is seen of a holder right after the scan (the charge-interposer
    reviewer's batch of 2026-12-10): a holder that ends after its
    environment is read and before it is described has no parent or
    command line in its record (as in run emulated_sc_ab733c20), but its
    "seen" holds the process name ss gave, its command line and its parent
    as read right after the scan. It is still VOID: "seen" is recorded
    only. Can-fail: nothing seen is recorded."""
    a = slot0()
    port = a["a"][1]
    h = FakeHost()
    h.mk(212, 100, b"sim-ending\0--y\0", fds=[5013])
    h.hold(212, port, 5013, name="python3.13")
    real = VB.has_token

    def has_token_then_end(pid, token, proc="/proc"):
        out = real(pid, token, proc)
        if pid == 212:
            _remove(os.path.join(h.proc, "212"))      # it ends just after
        return out
    VB.has_token = has_token_then_end
    try:
        m = h.monitor(a)
        m.attribute()
        rep = m.report()
    finally:
        VB.has_token = real
    d = rep["holders"].get("212", {})
    assert d.get("cmdline") is None and d.get("ppid") is None, d
    assert d.get("seen") == {"ss_name": "python3.13", "cmdline": "sim-ending --y",
                             "ppid": 100}, d
    assert rep["foreign_holders"] == {"212": port} and d.get("void") is True, rep
    assert VB.holder_names(port, h.lines) == {212: "python3.13"}


def _remove(path):
    for root_, dirs, files in os.walk(path, topdown=False):
        for n in files + dirs:
            p = os.path.join(root_, n)
            if os.path.islink(p) or os.path.isfile(p):
                os.unlink(p)
            else:
                os.rmdir(p)
    os.rmdir(path)


TESTS = [test_slots_side_by_side, test_alloc_given, test_bound_refused, test_listen_refused,
         test_same_allocation_void, test_foreign_sender_void, test_foreign_holder_void,
         test_unattributed_void, test_parse_alloc, test_slots_need_alloc,
         test_fork_copy_not_foreign, test_fork_copy_then_exec, test_fork_copy_rule,
         test_recheck_let_go, test_recheck_check_parent, test_recheck_still_held,
         test_recheck_foreign_parent, test_recheck_other_check, test_recheck_gone_process,
         test_recheck_no_inode, test_recheck_pid_reused, test_holder_two_ports,
         test_holder_seen]


def _vb(name):
    return (lambda: VB.RULES.__setitem__(name, False),
            lambda: VB.RULES.__setitem__(name, True), name)


def _e(name):
    return (lambda: E.RULES.__setitem__(name, False),
            lambda: E.RULES.__setitem__(name, True), "engine " + name)


MUTANTS = [
    (_e("wallclock_slots"), test_slots_side_by_side),
    (_e("slot_concurrency"), test_slots_side_by_side),
    (_e("bus_alloc"), test_alloc_given),
    (_e("bus_precheck"), test_listen_refused),
    (_e("isolation_void"), test_same_allocation_void),
    (_vb("distinct_slots"), test_slots_side_by_side),
    (_vb("bound_check"), test_bound_refused),
    (_vb("listen_first"), test_listen_refused),
    (_vb("foreign_sender"), test_foreign_sender_void),
    (_vb("foreign_holder"), test_foreign_holder_void),
    (_vb("unattributed_foreign"), test_unattributed_void),
    (_vb("token_owner"), test_foreign_holder_void),
    (_vb("runner_excluded"), test_slots_side_by_side),
    (_vb("fork_copy"), test_fork_copy_not_foreign),
    (_vb("fork_copy_rescan"), test_fork_copy_then_exec),
    (_vb("fork_copy_cmdline"), test_fork_copy_then_exec),
    (_vb("fork_copy_parent"), test_fork_copy_rule),
    (_vb("holder_recheck"), test_recheck_let_go),
    (_vb("recheck_parent_check"), test_recheck_check_parent),
    (_vb("recheck_inode"), test_recheck_still_held),
    (_vb("holder_fields"), test_recheck_still_held),
    (_vb("recheck_parent"), test_recheck_foreign_parent),
    (_vb("recheck_other_token"), test_recheck_other_check),
    (_vb("recheck_no_inode"), test_recheck_no_inode),
    (_vb("recheck_pid_reused"), test_recheck_pid_reused),
    (_vb("holder_one_record"), test_holder_two_ports),
    (_vb("holder_seen"), test_holder_seen),
]


def outcome_of(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    if not sys.platform.startswith("linux"):
        print("REFUSED: these tests need Linux (ss, /proc)")
        return 2
    can_fail = "--can-fail" in argv
    bad = []
    for t in TESTS:
        o = outcome_of(t)
        print("%s  %-26s %s" % ("ok  " if o is None else "FAIL", t.__name__, o or ""),
              flush=True)
        if o:
            bad.append(t.__name__)
    if not can_fail:
        print("\n%d of %d passed" % (len(TESTS) - len(bad), len(TESTS)))
        return 1 if bad else 0
    if bad:
        print("\nREFUSED: the control fails (%s); no mutant is counted" % ", ".join(bad))
        return 1
    caught = 0
    for (on, off, name), t in MUTANTS:
        on()
        try:
            o = outcome_of(t)
        finally:
            off()
        caught += o is not None
        print("%s  %-24s off: %-26s %s" % ("ok  " if o else "FAIL", name, t.__name__,
                                           ("fails (%s)" % o[:100]) if o else
                                           "STILL PASSES -- nothing checks it"), flush=True)
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
