"""Tests of the bench supply's protection service and client library
(vtrux_bench.supply) against a simulated KA3005P (fake_ka3005p.py). No
hardware.

    python -B shared/bench/tests/test_supply.py            every test
    python -B shared/bench/tests/test_supply.py --can-fail every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_supply.py NAME...     some tests

Written from DEVICES-SPEC S1-S3 and K1-K9 as the user ruled on 2026-11-28
and simplified on 2026-11-29 (shared/bench/VALIDATION.md gives each
ruling): one tier of limits (K3), no measured-output check (K5), no off
retry (K6), the service with no supply or a lost one (K6a). The library
calls are tested here; K8's runner wiring and K9's copy into run records
are tested in test_run_supply.py. K10's items are run later on the real supply; the ones a
simulation can show are here. K8b is as the user ruled on 2026-11-29: the
user sets the trip points by hand, and the service turns both protections
on, never off, and reads them back before each output on. The step 5
review (user, 2026-11-29) added: K6a's failed answer at the find as no
supply (the STATUS? after the find's OVP1 and OCP1 included, reviewer
2026-11-29), a port seen gone, and any error while looking as no supply; K8a's
holder-gone rule and its reading only the bench-log lines it needs; K9's
reads logged only on a change, and others' reads and the supply's finds
and losses in the service's log only; K3's values below 0 and a set's two
values checked first; the configuration without journals and socket_mode;
and the client without a second read-back check.

Each test runs the service in this process on its own made-up bench: the
simulated supply on a pseudo-terminal, found through a made-up
/dev/serial/by-id/ (_serial_fixture.py) whose link leads to the pty, and a
scratch bench lock log (bench_lock), with the service's socket, log and
journals in the test's folder. Linux only, like the service: elsewhere
every test prints "NOT RUN (other env)". Run it as a user other than root:
test_k9_unwritable makes files read-only.

A mutant is a text edit of service.py, client.py or ka3005p.py, executed
into the module; an edit whose text is not found exactly once is NOT
APPLIED and counts as a failure. Files go to this run's own folder
(_scratch.py), which is also the process's working directory. The services'
sockets go to SOCK_DIR, a short absolute folder in the system temp folder
(2026-11-30), so they stay under AF_UNIX's 108 bytes and do not depend on the
working directory of a test that imports Bench.
"""

import json
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

from vtrux_bench import bench_lock as BL           # noqa: E402
from vtrux_bench import serial_dev as SD           # noqa: E402
from vtrux_bench.supply import PROTOCOL            # noqa: E402
from vtrux_bench.supply import client as CL        # noqa: E402
from vtrux_bench.supply import install as INS      # noqa: E402
from vtrux_bench.supply import ka3005p as KA       # noqa: E402
from vtrux_bench.supply import service as SVC      # noqa: E402
from _serial_fixture import FakeSerial             # noqa: E402
from fake_ka3005p import FakeKA3005P               # noqa: E402
import _scratch                                    # noqa: E402

ENV = BL.detect_env()
SCRATCH = _scratch.run_dir("supply") if ENV == "linux" else None


def _socket_dir():
    """The folder for the services' sockets: a short absolute path in the system temp
    folder (AF_UNIX takes at most 108 bytes, which a scratch path under a deep worktree can
    pass), made here and removed when this process exits. Absolute, so a test that imports
    Bench without this file's chdir (test_run_supply.py) does not bind in its working
    directory: run from a read-only pinned checkout, it was refused there (the
    charge-interposer tester, 2026-11-30)."""
    import atexit
    import tempfile
    d = tempfile.mkdtemp(prefix="vbsock")
    atexit.register(_scratch.remove_tree, d)
    return d


SOCK_DIR = _socket_dir() if ENV == "linux" else None
GI, CI = "tester (gen-inhibit)", "tester (charge-interposer)"
ME = os.getpid()
SUPPLY_IDS = {"vid": "0416", "pid": "5011", "serial": "TESTSUPPLY01"}
FAST = {"gap_s": 0.003, "read_gap_s": 0.01, "timeout_s": 0.15}
BOARDS = {"wican": "not read: supply test", "x2": "not read: supply test"}
SRCS = {m: m.__file__ for m in (SVC, CL, KA, INS)}
FIND_S = 0.1          # the service's look for a missing supply, sped up


class Fail(Exception):
    pass


def check(cond, what):
    if not cond:
        raise Fail(what)


def wait_for(cond, what, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise Fail("timed out waiting: %s" % what)


def refused(fn, *a, kind=None, **k):
    try:
        fn(*a, **k)
    except CL.Refused as e:
        if kind is not None and e.kind != kind:
            raise Fail("%s refused as %r, not %r: %s" % (fn.__name__, e.kind, kind, e))
        return str(e)
    raise Fail("%s was not refused" % getattr(fn, "__name__", fn))


def entries(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="ascii") as f:
        return [json.loads(ln) for ln in f]


class Bench:
    """A made-up bench: the simulated supply, its by-id link, a bench log and
    the service's configuration. start() runs a service on it."""

    n = 0

    def __init__(self, sim=None, holder=(GI, ME, None), plugged=True, **cfg_kw):
        Bench.n += 1
        self.name = "b%d" % Bench.n
        self.dir = os.path.join(SCRATCH, self.name)
        os.makedirs(self.dir)
        self.fs = FakeSerial(os.path.join(self.dir, "dev"))
        self.fs.install(SD)
        self.sim = self.link = None
        self.spare = sim or FakeKA3005P()
        if plugged:
            self.plug()
        self.log = os.path.join(self.dir, "bench-log.jsonl")
        BL.init(self.log, GI)
        if holder:
            BL.take(self.log, holder[0], holder[1], run=holder[2])
        self.cfg = {
            "device": dict(SUPPLY_IDS, interface=0),
            "idn_prefix": "KORAD KA3005P",
            "absolute": {"volts": 14.5, "amps": 0.2},
            "socket": os.path.join(SOCK_DIR, "%s.sock" % self.name),
            "log": os.path.join(self.dir, "service.jsonl"),
            "bench_log": self.log,
            "lock_poll_s": 0.05,
            "settle_tolerance_v": 0.2,
        }
        self.cfg.update(cfg_kw)
        self.svc = self.srv = None

    def plug(self, sim=None):
        """The supply plugged in: a simulated supply on a new pty, and a
        by-id link to it with the supply's USB IDs."""
        self.sim = (sim or self.spare or FakeKA3005P()).start()
        self.spare = None
        tty = os.path.basename(self.sim.port)
        old = os.path.join(self.fs.root, "class", "tty", tty)
        if os.path.isdir(old):      # a pty number used again after an unplug
            shutil.rmtree(old)
        self.link = self.fs.add(tty, SUPPLY_IDS["vid"], SUPPLY_IDS["pid"],
                                serial=SUPPLY_IDS["serial"], interface=0,
                                interfaces=1)
        os.remove(self.link)
        os.symlink(self.sim.port, self.link)
        return self.sim

    def unplug(self):
        """The supply unplugged: its by-id link gone, and its pty's master
        closed, so the service's port fails (EIO)."""
        os.remove(self.link)
        self.sim.stop()
        self.link = None

    def start(self):
        self.svc = SVC.Service(dict(self.cfg), driver_kw=FAST, find_s=FIND_S)
        self.srv = SVC.serve(self.svc)
        return self

    def restart(self):
        self.stop_service()
        return self.start()

    def client(self, role=GI, pid=ME):
        return CL.Supply(role, pid, socket_path=self.cfg["socket"],
                         timeout_s=10, settle_poll_s=0.05)

    def stop_service(self):
        if self.srv is not None:
            SVC.stop(self.svc, self.srv)
            self.srv = None

    def close(self):
        try:
            self.stop_service()
        finally:
            self.fs.uninstall()
            if self.sim is not None:
                self.sim.stop()

    def log_entries(self):
        return entries(self.cfg["log"])

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def only_linux(t):
    t.env = "linux"
    return t


def sleeper():
    """A process that is not this one's ancestor or descendant's holder."""
    return subprocess.Popen(["sleep", "60"])


CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from vtrux_bench.supply import client as CL
s = CL.Supply(sys.argv[2], int(sys.argv[3]), socket_path=sys.argv[4])
try:
    r = s.set(volts=float(sys.argv[5]))
    print(json.dumps({"ok": True, "read_back": r["read_back"]}))
except CL.Refused as e:
    print(json.dumps({"ok": False, "kind": e.kind, "error": str(e)}))
"""


def child_set(b, role, pid, volts):
    """client.set(volts) from a child process of this one."""
    out = subprocess.run([sys.executable, "-B", "-c", CHILD, ROOT, role, str(pid),
                          b.cfg["socket"], str(volts)], capture_output=True,
                         text=True, timeout=30,
                         env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    if out.returncode:
        raise Fail("the child client failed: %s" % out.stderr[-400:])
    return json.loads(out.stdout)


def _tripped(b, reason="readback"):
    check(b.svc.fault is not None and b.svc.fault["reason"] == reason,
          "fault %s, not %s" % (b.svc.fault, reason))
    check(not b.sim.out, "the output is still on after the fault")


# ---- the tests ----------------------------------------------------------

@only_linux
def test_driver():
    """The driver's commands are the KA3005P's, and a garbled or missing
    answer is a SupplyError, never a value. The driver turns each protection
    on (OVP1, OCP1) and reads it in STATUS? bit 7 (OVP) and bit 5 (OCP); it
    has no command to turn either off (K8b)."""
    sim = FakeKA3005P().start()
    try:
        sup = KA.KA3005P(KA.open_port(sim.port), **FAST)
        sup.set_voltage(12)
        sup.set_current(0.2)
        sup.output(True)
        check(sup.voltage_set() == 12.0 and sup.current_set() == 0.2, "set values")
        check(sim.sent("VSET1:") == ["VSET1:12.00"], "VSET1 form: %s" % sim.sent("VSET1:"))
        check(sim.sent("ISET1:") == ["ISET1:0.200"], "ISET1 form: %s" % sim.sent("ISET1:"))
        check(sup.output_on() and sup.voltage_out() == 12.0, "output on")
        check(sup.protection() == {"ovp": False, "ocp": False},
              "the protection after a power-up: %s" % sup.protection())
        sup.ovp_on()
        check(sup.protection() == {"ovp": True, "ocp": False},
              "after OVP1: %s" % sup.protection())
        sup.ocp_on()
        check(sup.protection() == {"ovp": True, "ocp": True},
              "after OCP1: %s" % sup.protection())
        check(sim.sent("OVP") == ["OVP1"] and sim.sent("OCP") == ["OCP1"],
              "the protection commands: %s" % sim.sent("O"))
        check(not [n for n in dir(sup) if "off" in n.lower()],
              "the driver has an off call for the protection")
        for knob, q, fn in (("garble", "VSET1?", sup.voltage_set),
                            ("garble_ascii", "VOUT1?", sup.voltage_out),
                            ("mute", "IOUT1?", sup.current_out),
                            ("garble", "STATUS?", sup.status),
                            ("garble", "*IDN?", sup.idn)):
            getattr(sim, knob).add(q)
            try:
                v = fn()
            except KA.SupplyError:
                pass
            else:
                raise Fail("%s %s gave %r, not a SupplyError" % (knob, q, v))
            getattr(sim, knob).discard(q)
        sup.close()
    finally:
        sim.stop()


@only_linux
def test_k2_exclusive():
    """K2 (K10's third item): while the service holds the supply's port, a
    second process cannot open it."""
    with Bench() as b:
        b.start()
        code = ("import os, sys\n"
                "try:\n    os.open(sys.argv[1], os.O_RDWR | os.O_NOCTTY)\n"
                "    print('opened')\n"
                "except OSError as e:\n    print('refused', e.errno)\n")
        out = subprocess.run([sys.executable, "-B", "-c", code, b.sim.port],
                             capture_output=True, text=True, timeout=30)
        check(out.stdout.startswith("refused 16"),
              "a second process opening the port: %r" % out.stdout.strip())
        # once the service stops, the port is free again, so a restart (K6)
        # can open it
        b.stop_service()
        out = subprocess.run([sys.executable, "-B", "-c", code, b.sim.port],
                             capture_output=True, text=True, timeout=30)
        check(out.stdout.startswith("opened"),
              "the port after the service stopped: %r" % out.stdout.strip())


@only_linux
def test_k2_found_and_confirmed():
    """K2 with S1-S3: the supply is found by its USB IDs and confirmed by
    *IDN?. Another identity, or no device matching, is no supply (K6a): the
    service runs, logs it once, latches no fault, and sends no write. The
    find is logged with the port and identity. The output left on is turned
    off when the supply is found, read back."""
    for kw, why in (({"sim": FakeKA3005P(idn="ACME PSU 1.0")}, "not the supply"),
                    ({"device": dict(SUPPLY_IDS, serial="OTHERSERIAL", interface=0)},
                     "no device matches")):
        with Bench(**kw) as b:
            b.start()
            time.sleep(4 * FIND_S)
            miss = [e for e in b.log_entries() if e["kind"] == "supply-missing"]
            check(len(miss) == 1 and why in miss[0]["why"],
                  "the missing supply logged: %s" % miss)
            check(b.svc.supply is None and b.svc.fault is None,
                  "%s: supply %s, fault %s" % (why, b.svc.supply, b.svc.fault))
            check(not [x for x in b.sim.sent() if not x.endswith("?")],
                  "a write reached a device that is not the supply: %s" % b.sim.commands)
    sim = FakeKA3005P()
    sim.out = True
    with Bench(sim) as b:
        b.start()
        found = [e for e in b.log_entries() if e["kind"] == "supply-found"]
        check(len(found) == 1 and found[0]["port"]["serial"] == "TESTSUPPLY01"
              and found[0]["idn"].startswith("KORAD KA3005P"), "found record %s" % found)
        check(not sim.out, "the output left on is still on")
        check(any(e["kind"] == "off" for e in b.log_entries()), "no off record")


@only_linux
def test_k1_protocol():
    """K1: a request of another protocol version is refused and logged."""
    import socket as S
    with Bench() as b:
        b.start()
        for v in (PROTOCOL + 1, None):
            s = S.socket(S.AF_UNIX, S.SOCK_STREAM)
            s.connect(b.cfg["socket"])
            req = {"op": "hello", "role": GI, "pid": ME}
            if v is not None:
                req["v"] = v
            s.sendall((json.dumps(req) + "\n").encode())
            reply = json.loads(s.makefile().readline())
            s.close()
            check(not reply["ok"] and reply["refused"] == "protocol",
                  "protocol %r: %s" % (v, reply))
        check(any(e.get("rule") == "K1" for e in b.log_entries()), "not logged")
        check(b.client().hello()["protocol"] == PROTOCOL, "this protocol refused")


@only_linux
def test_k3_absolute():
    """K3, one tier (K10's first item): 20 V against 14.5 V, and 0.3 A
    against 0.2 A, are refused and logged, and nothing reaches the supply.
    A setpoint above the limit left on the supply (its front panel) stops
    the output being turned on. At the limit is accepted, and any value
    within it needs no change to the configuration. Any value below 0 is
    refused, however small (step 5 review B7). A set with both values,
    one within the limit and one above, sends neither (B4)."""
    with Bench() as b:
        b.start()
        c = b.client()
        refused(c.set, volts=20.0, kind="limit")
        refused(c.set, amps=0.3, kind="limit")
        refused(c.set, volts=-1.0, kind="limit")
        refused(c.set, volts=-1e-6, kind="limit")
        refused(c.set, amps=-1e-6, kind="limit")
        refused(c.set, volts=12.0, amps=0.3, kind="limit")
        refused(c.set, volts=20.0, amps=0.1, kind="limit")
        check(b.sim.sent("VSET1:") == [] and b.sim.sent("ISET1:") == [],
              "a refused setpoint reached the supply: %s" % b.sim.commands)
        k3 = [e for e in b.log_entries() if e.get("rule") == "K3"]
        check(len(k3) == 7, "%d K3 refusals logged, not 7" % len(k3))
        check(all("the limit" in e["why"] for e in k3[:2]), "the limit named: %s" % k3)
        b.sim.vset = 20.0
        refused(c.output, True, kind="limit")
        check(b.sim.sent("OUT1") == [] and not b.sim.out, "OUT1 reached the supply")
        c.set(volts=14.5, amps=0.2)
        check(b.sim.vset == 14.5 and b.sim.iset == 0.2, "the limit itself refused")


@only_linux
def test_gate_unwritable():
    """The gate (user, 2026-11-29): a journal write that fails inside the
    read of the setpoints before OUT1 turns the output off (K9), and the
    request then sends nothing more: OUT1 never goes out, the request is
    refused, and no holder is named as having turned the output on. Run
    as a user other than root."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.set(volts=12.0, amps=0.1)
        sup = b.svc.supply
        real = sup.voltage_set

        def vset():
            os.chmod(b.cfg["log"], 0o444)
            return real()
        sup.voltage_set = vset
        try:
            refused(c.output, True, kind="log")
        finally:
            sup.voltage_set = real
            os.chmod(b.cfg["log"], 0o644)
        time.sleep(0.1)     # the simulator logs a command after 10 ms of quiet
        check(b.sim.sent("OUT1") == [] and not b.sim.out,
              "OUT1 went out after the log could not be written: %s"
              % b.sim.commands[-6:])
        check(b.svc.on_by is None and b.svc.fault is None,
              "on_by %s, fault %s" % (b.svc.on_by, b.svc.fault))


@only_linux
def test_gate_fault():
    """The gate: a fault that latches inside the request's own bench-log
    check (K7's read of the lock, where K8a turns the output off and the
    off does not read back) stops that same request: the setpoint is never
    sent. The first fault is kept: a later one is logged as "fault-again"
    and does not replace it. The watch is slowed here, so the request's own
    check is the one that sees the new line."""
    with Bench(lock_poll_s=60) as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        b.sim.off_fails = 10 ** 6
        b.svc.keeps = lambda ev: False
        BL.write(b.log, {"event": "request", "who": CI, "note": "supply test"})
        n = len(b.sim.sent("VSET1:"))
        refused(c.set, volts=11.0, kind="fault")
        del b.svc.keeps
        time.sleep(0.1)     # the simulator logs a command after 10 ms of quiet
        check(len(b.sim.sent("VSET1:")) == n,
              "VSET1 went out after a fault latched in the holder check: %s"
              % b.sim.commands[-6:])
        f = b.svc.fault
        check(f is not None and f["reason"] == "readback"
              and f["detail"]["what"] == "OUT0" and f["off_read_back"] is False,
              "the fault from the holder check: %s" % f)
        with b.svc.mu:
            b.svc.trip("watch", error="a later fault made up by the test")
        check(b.svc.fault is f and f["reason"] == "readback",
              "the first fault was replaced: %s" % b.svc.fault)
        check(any(e["kind"] == "fault-again" for e in b.log_entries()),
              "the later fault not logged")


def _send_fails(b, prefix):
    """The driver's next send of a command starting with prefix raises
    SupplyError, as KA3005P.send does when the port's write fails. Later
    sends go through."""
    sup = b.svc.supply
    real = sup.send

    def send(text):
        if text.startswith(prefix):
            sup.send = real
            raise KA.SupplyError("writing %r to the supply failed: [Errno 5] "
                                 "Input/output error (made up by the test)" % text)
        return real(text)
    sup.send = send


@only_linux
def test_k4_send_failed():
    """K4: a setpoint, current-limit or output write that cannot be sent
    trips as a missing answer does: the output's state after it is unknown,
    so the output goes off, read back, and a fault naming the write
    latches. VSET1, ISET1 and OUT0 with the output on; OUT1 with it off."""
    for prefix, on, call in (("VSET1:", True, lambda c: c.set(volts=11.0)),
                             ("ISET1:", True, lambda c: c.set(amps=0.12)),
                             ("OUT0", True, lambda c: c.output(False)),
                             ("OUT1", False, lambda c: c.output(True))):
        with Bench() as b:
            b.start()
            c = b.client()
            if on:
                c.run_start(12.0, 0.1)
            else:
                c.set(volts=12.0, amps=0.1)
            n = len(b.sim.sent("OUT0"))
            _send_fails(b, prefix)
            refused(call, c, kind="fault")
            _tripped(b, "send")
            check(b.svc.fault["detail"]["what"].startswith(prefix)
                  and b.svc.fault["off_read_back"] is True,
                  "the fault for %s: %s" % (prefix, b.svc.fault))
            check(len(b.sim.sent("OUT0")) - n == 1,
                  "%d OUT0 after the failed %s, not 1"
                  % (len(b.sim.sent("OUT0")) - n, prefix))
            refused(c.set, volts=5.0, kind="fault")


@only_linux
def test_k4_readback():
    """K4 (K10's fourth item): a read-back off by more than the resolution,
    a garbled answer, a missing answer, or an output that reads back wrong
    each turn the output off, read back, and latch a fault. Off by the
    resolution itself is accepted."""
    with Bench() as b:
        b.start()
        c = b.client()
        b.sim.vset_offset = 0.01
        c.set(volts=12.0)
        check(b.svc.fault is None, "a read-back within 10 mV tripped")
        b.sim.vset_offset = 0.0
        c.run_start(12.0, 0.1)
        b.sim.vset_offset = 0.05
        refused(c.set, volts=11.0, kind="fault")
        _tripped(b)
        check(b.sim.sent("OUT0")[-1:] == ["OUT0"], "no OUT0 after the mismatch")
    for knob, q, call in (("garble", "ISET1?", lambda c: c.set(amps=0.1)),
                          ("mute", "STATUS?", lambda c: c.output(True)),
                          ("stuck", None, lambda c: c.output(True))):
        with Bench() as b:
            b.start()
            c = b.client()
            c.set(volts=12.0, amps=0.1)
            if knob == "stuck":
                b.sim.out_stuck = False
            else:
                getattr(b.sim, knob).add(q)
            refused(call, c, kind="fault")
            _tripped(b)


@only_linux
def test_k4_output_on():
    """K4, the output's state after each write: an output that reads on
    when no write by the holder turned it on (here turned on behind the
    service, as a garbled write could) turns it off, read back, and latches
    a fault, at a setpoint write and at a current-limit write. An output
    the holder turned on is not a fault."""
    for call in (lambda c: c.set(volts=11.0), lambda c: c.set(amps=0.1)):
        with Bench() as b:
            b.start()
            c = b.client()
            c.set(volts=12.0)
            b.sim.out = True
            b.sim.on_at = time.monotonic()
            refused(call, c, kind="fault")
            _tripped(b, "output-on")
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        c.set(volts=11.9)
        c.set(amps=0.12)
        check(b.svc.fault is None and b.sim.out, "the holder's own output: %s"
              % b.svc.fault)


@only_linux
def test_k5_not_checked():
    """K5 (user, 2026-11-29): the measured output is not checked. The
    service does not read the supply between requests (0.5 s with the
    output on and no request: nothing sent), sends no VOUT1? at a write,
    and a measured voltage far from the setpoint (3 V over) at a write is
    no fault. A read still measures the output, logged with its time."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(10.0, 0.1)
        n = len(b.sim.commands)
        time.sleep(0.5)
        polled = [x for _, x in b.sim.commands[n:]]
        check(polled == [], "the service read the supply between requests: %s" % polled)
        b.sim.vout_extra = 3.0
        c.set(amps=0.12)
        c.set(volts=11.0)
        check(b.svc.fault is None and b.sim.out,
              "a measured voltage tripped: %s" % b.svc.fault)
        sent = [x for _, x in b.sim.commands[n:]]
        check("VOUT1?" not in sent, "VOUT1? sent at a write: %s" % sent)
        check(c.read()["volts_out"] == 14.0, "the read's measurement")
        m = [e for e in b.log_entries() if e["kind"] == "measure"]
        check(m and all("ts" in e and "." in e["ts"] for e in m), "measurements")


@only_linux
def test_k6_latched():
    """K6: after a fault every write is refused, reads still answer and name
    the fault, and only a restart clears it. The fault is in the service's
    log and the holder's journal."""
    with Bench() as b:
        b.start()
        c = b.client()
        b.sim.vset_offset = 0.5
        refused(c.set, volts=12.0, kind="fault")
        b.sim.vset_offset = 0.0
        n = len(b.sim.commands)
        refused(c.set, volts=5.0, kind="fault")
        refused(c.output, True, kind="fault")
        check(not [x for _, x in b.sim.commands[n:] if not x.endswith("?")],
              "a write reached the supply under a fault")
        r = c.read()
        check(r["fault"] and r["fault"]["reason"] == "readback", "read: %s" % r["fault"])
        faults = [e for e in b.log_entries() if e["kind"] == "fault"]
        check(len(faults) == 1, "%d faults logged" % len(faults))
        jn = entries(r["journal"])
        check(any(e["kind"] == "fault" for e in jn), "no fault in the journal")
        b.restart()
        check(b.client().read()["fault"] is None, "the restart kept the fault")
        b.client().set(volts=5.0)
        check(b.sim.vset == 5.0, "a write after the restart")


@only_linux
def test_k6_no_retry():
    """K6 (user, 2026-11-29): when a fault latches and the output does not
    read back off, the fault records it (off_read_back false), and the off
    is not retried: one OUT0, and none in the next 0.5 s."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        b.sim.off_fails = 10 ** 6
        b.sim.vset_offset = 0.5
        n = len(b.sim.sent("OUT0"))
        refused(c.set, volts=11.0, kind="fault")
        check(b.svc.fault["off_read_back"] is False,
              "an off that did not take recorded as off: %s" % b.svc.fault)
        time.sleep(0.5)
        check(len(b.sim.sent("OUT0")) - n == 1, "OUT0 sent %d times, not once"
              % (len(b.sim.sent("OUT0")) - n))


@only_linux
def test_k6_stop():
    """K6 at a stop (user, 2026-11-28): the service always sends the off
    command once more and reads it back, and logs the result: with the
    output on, with a fault latched and the output already off, and with a
    fault whose off did not take."""
    with Bench() as b:
        b.start()
        b.client().run_start(12.0, 0.1)
        n = len(b.sim.sent("OUT0"))
        b.stop_service()
        so = [e for e in b.log_entries() if e["kind"] == "stop-off"]
        check(not b.sim.out and len(b.sim.sent("OUT0")) - n == 1,
              "the stop did not turn the output off once: %s" % b.sim.commands[-4:])
        check(len(so) == 1 and so[0]["off"] is True and so[0]["fault"] is False,
              "the stop's off logged: %s" % so)
    with Bench() as b:
        b.start()
        c = b.client()
        b.sim.vset_offset = 0.5
        refused(c.set, volts=11.0, kind="fault")
        n = len(b.sim.sent("OUT0"))
        b.stop_service()
        so = [e for e in b.log_entries() if e["kind"] == "stop-off"]
        check(len(b.sim.sent("OUT0")) - n == 1,
              "no off at a stop under a fault: %d OUT0" % (len(b.sim.sent("OUT0")) - n))
        check(len(so) == 1 and so[0]["off"] is True and so[0]["fault"] is True,
              "the stop's off under a fault logged: %s" % so)
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        b.sim.off_fails = 10 ** 6
        b.sim.vset_offset = 0.5
        refused(c.set, volts=11.0, kind="fault")
        n = len(b.sim.sent("OUT0"))
        b.stop_service()
        so = [e for e in b.log_entries() if e["kind"] == "stop-off"]
        check(len(b.sim.sent("OUT0")) - n == 1 and len(so) == 1
              and so[0]["off"] is False and so[0]["fault"] is True,
              "the stop's off after an off that did not take: %s" % so)


@only_linux
def test_k8a_watch_error():
    """K8a (user, 2026-11-28; moved from K5 on 2026-11-29): an error in the
    service's own bench-log check that is not one of K8a's cases, while the
    output is on, turns it
    off, read back, and latches a fault ("watch"). Here the check of a new
    line (another role's request) raises. With the output off, an error in
    the check (here the whole check replaced) is logged and nothing
    latches."""
    def boom(*a):
        raise RuntimeError("an unexpected error made up by the test")
    with Bench() as b:
        b.start()
        b.client().run_start(12.0, 0.1)
        b.svc.keeps = boom
        BL.write(b.log, {"event": "request", "who": CI, "note": "supply test"})
        # the fault is latched before its off is sent; wait for the off too
        wait_for(lambda: b.svc.fault is not None
                 and b.svc.fault["off_read_back"] is not None, "the watch's trip", 2)
        del b.svc.keeps
        _tripped(b, "watch")
        check(b.svc.fault["off_read_back"] is True, "the watch's off: %s" % b.svc.fault)
        check(any(e["kind"] == "watch-error" for e in b.log_entries()),
              "the watch's error not logged")
    with Bench() as b:
        b.start()
        b.svc.check_lock = boom
        # two entries: the first pass has ended, so a trip in it is done
        wait_for(lambda: len([e for e in b.log_entries()
                              if e["kind"] == "watch-error"]) >= 2,
                 "the watch's error", 2)
        del b.svc.check_lock
        check(b.svc.fault is None, "an error with the output off latched: %s" % b.svc.fault)


@only_linux
def test_k6a_no_supply():
    """K6a (K10's second item): the service starts with the supply
    unplugged, with no fault and no exit. Reads and hello say there is no
    supply; writes are refused; the absence is logged once however often it
    looks. When the supply is plugged in, it is found within a few looks,
    confirmed by *IDN?, and its output, left on, is turned off and read
    back. Writes then work."""
    with Bench(plugged=False) as b:
        b.start()
        c = b.client()
        r = c.read()
        check(r["supply"] is False and r["fault"] is None, "the read: %s" % r)
        check(c.hello()["supply"] is False, "hello says a supply")
        refused(c.set, volts=5.0, kind="no-supply")
        refused(c.output, True, kind="no-supply")
        refused(c.run_start, 12.0, 0.1, kind="no-supply")
        time.sleep(5 * FIND_S)
        miss = [e for e in b.log_entries() if e["kind"] == "supply-missing"]
        check(len(miss) == 1, "%d supply-missing entries, not 1" % len(miss))
        sim = FakeKA3005P()
        sim.out = True
        b.plug(sim)
        wait_for(lambda: b.svc.supply is not None, "the supply found", 3)
        wait_for(lambda: not sim.out, "the output turned off when found", 2)
        check(sim.sent()[:1] == ["*IDN?"], "the first command: %s" % sim.sent()[:3])
        check(b.svc.fault is None, "a fault at the find: %s" % b.svc.fault)
        c.set(volts=5.0)
        check(sim.vset == 5.0, "a write after the find")


@only_linux
def test_k6a_lost():
    """K6a (K10's third item): the supply lost while the service runs (its
    port fails). With the output off: the port is closed, the loss logged
    once, no fault, writes refused; the supply plugged back in is found
    again and writes work. With the output turned on by the holder: a fault
    latches ("lost", off not read back), and stays after the supply is
    found again, whose output is turned off."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.set(volts=5.0, amps=0.1)
        b.unplug()
        refused(c.set, volts=6.0, kind="no-supply")
        refused(c.set, volts=6.0, kind="no-supply")
        lost = [e for e in b.log_entries() if e["kind"] == "supply-lost"]
        check(len(lost) == 1 and b.svc.fault is None and b.svc.supply is None,
              "lost %s, fault %s" % (lost, b.svc.fault))
        check(c.read()["supply"] is False, "a read says a supply")
        sim = b.plug()
        wait_for(lambda: b.svc.supply is not None, "the supply found again", 3)
        c.set(volts=6.0)
        check(sim.vset == 6.0 and b.svc.fault is None, "a write after the find")
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        b.unplug()
        refused(c.set, volts=11.0, kind="no-supply")
        f = b.svc.fault
        check(f is not None and f["reason"] == "lost" and f["off_read_back"] is False,
              "the fault for a supply lost with the output on: %s" % f)
        check(b.svc.on_by is None, "on_by kept: %s" % b.svc.on_by)
        sim = FakeKA3005P()
        sim.out = True
        b.plug(sim)
        wait_for(lambda: b.svc.supply is not None, "the supply found again", 3)
        wait_for(lambda: not sim.out, "the output turned off when found", 2)
        refused(c.set, volts=5.0, kind="fault")
        check(b.svc.fault is f, "the fault replaced: %s" % b.svc.fault)
    # The port fails just after OUT1, before its read-back: the output may be
    # on with nothing to turn it off, so the holder's OUT1 counts as turning
    # it on, and a fault latches.
    with Bench() as b:
        b.start()
        c = b.client()
        c.set(volts=12.0, amps=0.1)
        b.sim.vanish_on = "OUT1"
        refused(c.output, True, kind="no-supply")
        f = b.svc.fault
        check(f is not None and f["reason"] == "lost",
              "the fault for a port lost just after OUT1: %s" % f)


@only_linux
def test_k6a_find_answers():
    """K6a (step 5 review B1): a garbled or missing answer to STATUS?,
    VSET1? or ISET1? while the service confirms the supply is no supply
    found: the port is closed, the absence logged after the find, no fault
    latches and no protection command goes out; once the answers are good,
    the supply is found. If STATUS? read the output on, the OUT0 is still
    sent. Then (B6): after OVP1 and OCP1 at the find, STATUS? is read back.
    A garbled or missing answer there is no supply found too, with no fault,
    the OUT0 sent if the first STATUS? read the output on (reviewer
    2026-11-29). An output on there that no holder turned on trips
    ("output-on")."""
    for knob, query in (("garble", "STATUS?"), ("mute", "VSET1?"),
                        ("garble_ascii", "ISET1?")):
        for out in (False, True):
            sim = FakeKA3005P()
            sim.out = out
            getattr(sim, knob).add(query)
            with Bench(sim) as b:
                b.start()
                what = "%s %s, output %s" % (knob, query, "on" if out else "off")
                kinds = [e["kind"] for e in b.log_entries()]
                check("supply-found" in kinds
                      and "supply-missing" in kinds[kinds.index("supply-found"):],
                      "%s: the absence not logged after the find: %s" % (what, kinds))
                check(b.svc.supply is None and b.svc.fault is None,
                      "%s: supply %s, fault %s" % (what, b.svc.supply, b.svc.fault))
                check(b.sim.sent("OVP") == [] and b.sim.sent("OCP") == [],
                      "%s: a protection command sent: %s" % (what, b.sim.sent("O")))
                if out and query != "STATUS?":
                    check(b.sim.sent("OUT0") and not b.sim.out,
                          "%s: the output read on not turned off" % what)
                getattr(b.sim, knob).discard(query)
                wait_for(lambda: b.svc.supply is not None, "%s: found once the "
                         "answers are good" % what, 3)
                check(b.svc.fault is None, "%s: a fault: %s" % (what, b.svc.fault))
    with Bench() as b:
        b.start()
        wait_for(lambda: b.sim.ovp and b.sim.ocp, "the find's protection on")
        time.sleep(0.1)     # the simulator logs a command after 10 ms of quiet
        seq = b.sim.sent()
        i = seq.index("OCP1")
        check(seq[i + 1:i + 2] == ["STATUS?"], "OCP1 at the find read back by %s"
              % seq[i + 1:i + 2])
        check(b.svc.fault is None, "a fault at a good find: %s" % b.svc.fault)
    for knob in ("garble", "mute"):
        for out in (False, True):
            sim = FakeKA3005P()
            sim.out = out
            sim.fail_after = ("OCP1", knob, "STATUS?")
            with Bench(sim) as b:
                b.start()
                what = "%s STATUS? after the find's OCP1, output %s" % (
                    knob, "on" if out else "off")
                wait_for(lambda: b.sim.sent("OCP1"), "%s: OCP1 sent" % what)
                wait_for(lambda: b.svc.supply is None, "%s: no supply" % what)
                kinds = [e["kind"] for e in b.log_entries()]
                check("supply-found" in kinds
                      and "supply-missing" in kinds[kinds.index("supply-found"):],
                      "%s: the absence not logged after the find: %s" % (what, kinds))
                check(b.svc.fault is None, "%s: a fault: %s" % (what, b.svc.fault))
                if out:
                    check(b.sim.sent("OUT0") and not b.sim.out,
                          "%s: the output read on not turned off" % what)
                b.sim.fail_after = None
                getattr(b.sim, knob).discard("STATUS?")
                wait_for(lambda: b.svc.supply is not None, "%s: found once the "
                         "answers are good" % what, 5)
                check(b.svc.fault is None, "%s: a fault: %s" % (what, b.svc.fault))
    sim = FakeKA3005P()
    sim.on_after = "OCP1"
    with Bench(sim) as b:
        b.start()
        wait_for(lambda: b.svc.fault is not None, "the trip after the find's OCP1")
        _tripped(b, "output-on")


@only_linux
def test_k6a_port_gone():
    """K6a (the step 5 review's known gap): the watch sees the supply's port
    gone without a word to the supply, when its device node goes, or its
    tty's device in sysfs. Either is a loss as a failed port is: logged
    once, the supply closed, no command sent after it went; and with the
    output turned on by the holder, a fault ("lost")."""
    for how in ("node", "sysfs"):
        for on in (False, True):
            with Bench() as b:
                b.start()
                c = b.client()
                if on:
                    c.run_start(12.0, 0.1)
                else:
                    c.set(volts=5.0)
                time.sleep(0.1)
                n = len(b.sim.commands)
                if how == "node":
                    os.remove(b.link)
                    b.link = None
                else:
                    dev = os.path.join(b.fs.root, "class", "tty",
                                       os.path.basename(b.sim.port), "device")
                    if os.path.islink(dev):
                        os.remove(dev)
                    else:
                        shutil.rmtree(dev)
                what = "%s gone, output %s" % (how, "on" if on else "off")
                wait_for(lambda: b.svc.supply is None, "%s: the loss seen" % what)
                time.sleep(0.1)
                check(b.sim.commands[n:] == [], "%s: a command after the port "
                      "went: %s" % (what, b.sim.commands[n:]))
                lost = [e for e in b.log_entries() if e["kind"] == "supply-lost"]
                check(len(lost) == 1 and "gone" in lost[0]["error"],
                      "%s: the loss logged: %s" % (what, [e.get("error") for e in lost]))
                f = b.svc.fault
                if on:
                    check(f is not None and f["reason"] == "lost",
                          "%s: the fault: %s" % (what, f))
                else:
                    check(f is None, "%s: a fault: %s" % (what, f))


@only_linux
def test_k6a_find_error():
    """K6a (step 5 review C3): any error while the service looks for the
    supply, at its start or in the watch, is no supply found: no exit, the
    absence logged with the error, no fault; the supply is found once the
    error is gone."""
    real = SD.resolve

    def boom(*a, **k):
        raise RuntimeError("an unexpected error made up by the test")
    SD.resolve = boom
    try:
        with Bench() as b:
            b.start()
            check(b.svc.supply is None and b.svc.fault is None,
                  "supply %s, fault %s" % (b.svc.supply, b.svc.fault))
            miss = [e for e in b.log_entries() if e["kind"] == "supply-missing"]
            check(len(miss) == 1 and "RuntimeError" in miss[0]["why"],
                  "the error not logged as no supply: %s" % [e.get("why") for e in miss])
            check(b.client().hello()["supply"] is False, "the service does not answer")
            time.sleep(4 * FIND_S)      # the watch looks again, and fails again
            check(b.svc.watcher.is_alive(), "the watch ended")
            SD.resolve = real
            wait_for(lambda: b.svc.supply is not None, "the supply found", 3)
    finally:
        SD.resolve = real
    with Bench() as b:
        b.start()
        b.unplug()
        wait_for(lambda: b.svc.supply is None, "the loss seen")
        SD.resolve = boom
        try:
            b.plug()
            time.sleep(4 * FIND_S)
            check(b.svc.supply is None and b.svc.watcher.is_alive()
                  and b.svc.fault is None, "an error in the watch's look: supply %s, "
                  "fault %s" % (b.svc.supply, b.svc.fault))
            check(not [e for e in b.log_entries() if e["kind"] == "watch-error"],
                  "an error in the watch's look not taken as no supply")
        finally:
            SD.resolve = real
        wait_for(lambda: b.svc.supply is not None, "the supply found", 3)


@only_linux
def test_k7_holder():
    """K7 (K10's fifth item): no write while the lock is free, held by
    another role, or held by this role under another pid; each refusal is
    logged and nothing reaches the supply. Reads are open to all."""
    p = sleeper()
    try:
        for holder in (None, (CI, ME, None), (GI, p.pid, None)):
            with Bench(holder=holder) as b:
                b.start()
                c = b.client()
                refused(c.set, volts=5.0, kind="holder")
                refused(c.output, True, kind="holder")
                check(b.sim.sent("VSET1:") == [] and b.sim.sent("OUT") == [],
                      "a non-holder's write reached the supply")
                check(len([e for e in b.log_entries() if e.get("rule") == "K7"]) == 2,
                      "refusals not logged")
                check(c.read()["volts_set"] == 5.0, "a read refused")
                check(b.client(CI, ME).read()["on"] is False, "another role's read")
    finally:
        p.kill()
        p.wait()


@only_linux
def test_k7_claim():
    """K7: a client claiming the holder's pid from outside its process tree
    is refused and logged; a child of the holder's process may write."""
    p = sleeper()
    try:
        with Bench(holder=(GI, p.pid, None)) as b:
            b.start()
            refused(b.client(GI, p.pid).set, volts=5.0, kind="claim")
            check(b.sim.sent("VSET1:") == [], "the claim's write reached the supply")
            check(any(e.get("rule") == "K7-claim" for e in b.log_entries()),
                  "the claim not logged")
    finally:
        p.kill()
        p.wait()
    with Bench(holder=(GI, ME, None)) as b:
        b.start()
        r = child_set(b, GI, ME, 6.0)
        check(r["ok"] and r["read_back"]["volts"] == 6.0, "a child of the holder: %s" % r)


@only_linux
def test_k8_sequence():
    """K8 (the library's calls): a run's start turns the output off first,
    even when it was on, then sets the setpoint and the limit, then turns it
    on, each read back, and waits for it to settle; a case entry passes only
    on at the setpoint in force; a step moves the setpoint with the output
    on; a case's cycle goes off and on again; the run's end turns it off."""
    with Bench() as b:
        b.start()
        b.svc.on_by = None
        b.sim.out = True             # on when the run starts (not by this run)
        c = b.client()
        wait_for(lambda: len(b.sim.sent("OCP1")) == 1, "the find's protection on")
        n = len(b.sim.commands)
        r = c.run_start(12.0, 0.15)
        check(abs(r["volts_out"] - 12.0) <= 0.2, "not settled: %s" % r)
        seq = [x for _, x in b.sim.commands[n:]]
        writes = [x for x in seq if not x.endswith("?")]
        check(writes == ["OUT0", "VSET1:12.00", "ISET1:0.150", "OVP1", "OCP1", "OUT1"],
              "run start writes: %s" % writes)
        for w, q in (("OUT0", "STATUS?"), ("VSET1:12.00", "VSET1?"),
                     ("ISET1:0.150", "ISET1?"), ("OUT1", "STATUS?")):
            i = seq.index(w)
            check(seq[i + 1] == q, "%s read back by %s, not %s" % (w, seq[i + 1], q))
        c.case_entry(12.0, 0.15)
        try:
            c.case_entry(13.0, 0.15)
        except CL.NotInForce:
            pass
        else:
            raise Fail("a case entry at another setpoint passed")
        c.step(11.5)
        check(b.sim.vset == 11.5 and b.sim.out, "the step")
        n = len(b.sim.commands)
        c.case_cycle(13.0, 0.15)
        writes = [x for _, x in b.sim.commands[n:] if not x.endswith("?")]
        check(writes == ["OUT0", "VSET1:13.00", "ISET1:0.150", "OVP1", "OCP1", "OUT1"],
              "case cycle writes: %s" % writes)
        c.run_end()
        check(not b.sim.out, "the run's end left the output on")
        try:
            c.case_entry(13.0, 0.15)
        except CL.NotInForce:
            pass
        else:
            raise Fail("a case entry with the output off passed")


@only_linux
def test_k8_not_settled():
    """K8: the settle timeout is 3 s. A voltage not settled 3 s after the
    output turns on turns the output off, read back, and raises NotSettled,
    with no latched fault. A rise of 2 s settles. The configuration holds
    the tolerance and no timeout (test_config)."""
    sim = FakeKA3005P()
    sim.rise_s = 100.0
    with Bench(sim) as b:
        b.start()
        t0 = time.monotonic()
        try:
            b.client().run_start(12.0, 0.1)
        except CL.NotSettled:
            pass
        else:
            raise Fail("a voltage that never settled passed")
        took = time.monotonic() - t0
        check(2.9 <= took <= 4.5, "NotSettled after %.1f s, not about 3 s" % took)
        check(not b.sim.out, "the output is on after not settling")
        check(b.svc.fault is None, "not settling latched a fault: %s" % b.svc.fault)
    sim = FakeKA3005P()
    sim.rise_s = 2.0
    with Bench(sim) as b:
        b.start()
        t0 = time.monotonic()
        b.client().run_start(12.0, 0.1)
        check(time.monotonic() - t0 >= 1.8 and b.sim.out, "the 2 s rise")


def _on_then(b, c, event, *a, **k):
    c.run_start(12.0, 0.1)
    event(b.log, *a, **k)
    wait_for(lambda: not b.sim.out, "the output off after %s" % event.__name__)
    wait_for(lambda: any(e["kind"] == "off" and "bench log" in e["cause"]
                         for e in b.log_entries()), "the off record")


HOLDER_CHILD = r"""
import os, sys, time
sys.path.insert(0, sys.argv[1])
from vtrux_bench.supply import client as CL
go = sys.argv[3] + ".go"
while not os.path.exists(go):
    time.sleep(0.02)
CL.Supply(sys.argv[2], os.getpid(), socket_path=sys.argv[4]).run_start(12.0, 0.1)
open(sys.argv[3] + ".on", "w").close()
time.sleep(60)
"""


@only_linux
def test_k8a_off():
    """K8a (K10's sixth item): the output goes off, read back, when the
    holder that turned it on releases, releases and takes again
    (--keep-lock), or is cleared after it died. At its run's pause it stays
    on; another role's take during the pause turns it off; and at the
    resume the runner's check cycles it, while one that finds it as left
    keeps it."""
    with Bench() as b:
        b.start()
        _on_then(b, b.client(), BL.release, GI, BOARDS)
    with Bench() as b:
        b.start()
        _on_then(b, b.client(), BL.release_and_take, GI, BOARDS, ME)
    with Bench(holder=None) as b:
        b.start()
        flag = os.path.join(b.dir, "holder")
        p = subprocess.Popen([sys.executable, "-B", "-c", HOLDER_CHILD, ROOT, GI,
                              flag, b.cfg["socket"]],
                             env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        try:
            BL.take(b.log, GI, p.pid)
            open(flag + ".go", "w").close()
            wait_for(lambda: os.path.exists(flag + ".on"), "the child's run start", 10)
            check(b.sim.out, "the child did not turn the output on")
            # the clear alone: the holder-gone rule (test_k8a_holder_gone)
            # would turn it off first
            b.svc.check_on_by_alive = lambda: None
        finally:
            p.kill()
            p.wait()
        time.sleep(0.2)
        check(b.sim.out, "the output off before the clear")
        BL.write(b.log, {"event": "clear", "who": CI, "reason": "supply test"})
        wait_for(lambda: not b.sim.out, "the output off after a clear")
        wait_for(lambda: any(e["kind"] == "off" and "clear" in e["cause"]
                             for e in b.log_entries()), "the off caused by the clear")
        del b.svc.check_on_by_alive
    with Bench(holder=(GI, ME, "r1")) as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        BL.free_paused(b.log, GI, "r1", BOARDS)
        time.sleep(0.3)
        check(b.sim.out, "the run's pause turned the output off")
        BL.take(b.log, GI, ME, run="r1")
        time.sleep(0.3)
        check(b.sim.out, "the run's resume turned the output off")
        how, _ = c.resume_check(12.0, 0.1)
        check(how == "kept", "a resume finding it as left: %s" % how)
        BL.free_paused(b.log, GI, "r1", BOARDS)
        BL.take(b.log, CI, ME)
        wait_for(lambda: not b.sim.out, "the output off after a take in the pause")
        BL.release(b.log, CI, BOARDS)
        BL.take(b.log, GI, ME, run="r1")
        how, r = c.resume_check(12.0, 0.1)
        check(how == "cycled" and b.sim.out, "the resume after another's take: %s" % how)
    p = sleeper()
    try:
        with Bench(holder=(GI, ME, "r1")) as b:
            b.start()
            b.client().run_start(12.0, 0.1)
            BL.free_paused(b.log, GI, "r1", BOARDS)
            BL.take(b.log, GI, p.pid, run="r1")   # the run's id, another pid
            wait_for(lambda: not b.sim.out, "the output off after a take of the "
                     "paused run under another pid")
    finally:
        p.kill()
        p.wait()


@only_linux
def _recreate(b):
    os.remove(b.log)
    BL.init(b.log, GI)
    BL.take(b.log, GI, ME)


def _bad_line(b, line):
    with open(b.log, "a") as f:
        f.write(line + "\n")


K8A_CASES = (
    # name, how the error is made, what the logged cause names, the repair
    ("the file missing", lambda b: os.rename(b.log, b.log + ".away"),
     "FileNotFoundError", lambda b: os.rename(b.log + ".away", b.log)),
    ("reading it fails", lambda b: os.chmod(b.log, 0),
     "PermissionError", lambda b: os.chmod(b.log, 0o644)),
    ("a line that does not parse", lambda b: _bad_line(b, "not json"),
     "not JSON", _recreate),
    ("a line that is JSON but not an object", lambda b: _bad_line(b, "[1, 2]"),
     "not a JSON object", _recreate),
    ("a take that does not replay (no pid the service can read)",
     lambda b: _bad_line(b, json.dumps({"event": "take", "who": CI, "pid": "x",
                                        "ts": "2026-11-28T00:00:00.000-08:00"})),
     "positive integer pid", _recreate),
    ("a release with no role",
     lambda b: _bad_line(b, json.dumps({"event": "release", "boards": BOARDS,
                                        "ts": "2026-11-28T00:00:00.000-08:00"})),
     "without a role", _recreate),
)


@only_linux
def test_k8a_unreadable():
    """K8a's cases (user, 2026-11-28), one at a time, with the output on:
    the file missing, reading it fails, a line that does not parse (not
    JSON, or not an object), and a needed line that does not replay (a take
    with no pid the service can read, a release with no role). Each turns
    the output off, read back, with no latched fault and the cause logged;
    writes are refused until the log replays again."""
    for name, make, cause, repair in K8A_CASES:
        with Bench() as b:
            b.start()
            c = b.client()
            c.run_start(12.0, 0.1)
            make(b)
            try:
                wait_for(lambda: not b.sim.out, "the output off: %s" % name)
                check(b.svc.fault is None, "%s latched: %s" % (name, b.svc.fault))
                bad = [e for e in b.log_entries() if e["kind"] == "lock-unreadable"]
                check(bad and cause in bad[0]["cause"],
                      "the cause of %s: %s" % (name, bad))
                refused(c.set, volts=5.0, kind="holder")
            finally:
                repair(b)
            c.set(volts=5.0)
            check(b.sim.vset == 5.0, "a write once the log replays: %s" % name)


def _raw(b, **ev):
    """A line bench_lock would not write (an event or field it does not
    know), appended as is."""
    ev.setdefault("ts", "2026-11-29T00:00:00.000-08:00")
    _bad_line(b, json.dumps(ev))


@only_linux
def test_k8a_reads_only_what_it_needs():
    """K8a (step 5 review C1): the service reads from the bench log only the
    holder and the take, release, free_paused, clear and lost lines, and
    ignores events and fields it does not know. An unknown event, and an
    unknown field on a line it does not need, leave the output on and
    writes accepted, with no unreadable log. A release with an unknown
    field is still a release: the output goes off and writes are refused.
    A take bench_lock would refuse (the lock held) is still read as the
    new holder."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        _raw(b, event="handover", who=CI, extra={"a": 1})
        _raw(b, event="request", who=CI, note="x", priority=9)
        time.sleep(0.3)
        check(b.sim.out, "an event the service does not need turned the output off")
        c.set(volts=11.0)
        check(b.sim.vset == 11.0, "a write after an unknown event")
        check(not [e for e in b.log_entries() if e["kind"] == "lock-unreadable"],
              "an unknown event or field made the log unreadable")
        _raw(b, event="release", who=GI, boards=BOARDS, reason="new field")
        wait_for(lambda: not b.sim.out, "the output off after a release with a new field")
        check(not [e for e in b.log_entries() if e["kind"] == "lock-unreadable"],
              "an unknown field on a release made the log unreadable")
        refused(c.set, volts=10.0, kind="holder")
        _raw(b, event="take", who=GI, pid=ME, flavour="new")
        c.set(volts=10.0)
        check(b.sim.vset == 10.0, "a take with an unknown field not read as the holder")
        _raw(b, event="take", who=CI, pid=ME)      # the lock held: bench_lock refuses it
        refused(c.set, volts=9.0, kind="holder")


@only_linux
def test_k8a_holder_gone():
    """K8a (step 5 review B2): when the process that turned the output on
    has ended, the service turns the output off and reads it back, with no
    latched fault and no bench-log line needed; during the holder's run's
    pause too. A process that exists but is another user's (EPERM, pid 1)
    counts as alive: the output stays on."""
    for paused in (False, True):
        with Bench(holder=None) as b:
            b.start()
            flag = os.path.join(b.dir, "holder")
            p = subprocess.Popen([sys.executable, "-B", "-c", HOLDER_CHILD, ROOT, GI,
                                  flag, b.cfg["socket"]],
                                 env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
            try:
                BL.take(b.log, GI, p.pid, run="r1")
                open(flag + ".go", "w").close()
                wait_for(lambda: os.path.exists(flag + ".on"), "the child's run start", 10)
                check(b.sim.out, "the child did not turn the output on")
                if paused:
                    BL.free_paused(b.log, GI, "r1", BOARDS)
                    time.sleep(0.3)
                    check(b.sim.out, "the pause turned the output off")
            finally:
                p.kill()
                p.wait()
            wait_for(lambda: not b.sim.out, "the output off after the holder's "
                     "process ended (paused %s)" % paused)
            wait_for(lambda: any(e["kind"] == "off" and "has ended" in e["cause"]
                                 for e in b.log_entries()),
                     "the off, read back, caused by the holder's end (paused %s)" % paused)
            check(b.svc.fault is None and b.svc.on_by is None,
                  "fault %s, on_by %s" % (b.svc.fault, b.svc.on_by))
    with Bench() as b:
        b.start()
        b.client().run_start(12.0, 0.1)
        with b.svc.mu:
            b.svc.on_by = dict(b.svc.on_by, pid=1)
        time.sleep(0.3)
        check(b.sim.out, "an EPERM pid (1) counted as ended")


@only_linux
def test_k8b_protection():
    """K8b (user, 2026-11-29; K10's two protection items, simulated): the
    supply comes up with both protections off. The service turns both on
    when it finds the supply, and again before each output on, so one the
    front panel turned off is on again before OUT1. A supply that ignores
    OVP1, OCP1 or both has an output on refused as "protection", naming
    each one off and only those, logged, with no OUT1 sent and no latched
    fault: once both read on, the output turns on. Through a whole session
    (the find with the output on, a run's start, a step, a case's cycle, a
    run's end, a fault and the stop) no command turns either off. The
    client has no protection call, and a protection request is refused."""
    with Bench() as b:
        b.sim.out = True
        b.sim.on_at = time.monotonic()
        b.start()
        wait_for(lambda: b.sim.ovp and b.sim.ocp, "both protections on at the find")
        check(not b.sim.out, "the output left on at the find")
        c = b.client()
        b.sim.ovp = False             # the front panel
        c.run_start(12.0, 0.1)
        check(b.sim.ovp and b.sim.out, "OVP not turned on before the run's start")
        c.step(11.0)
        b.sim.ocp = False
        c.case_cycle(12.0, 0.1)
        check(b.sim.ocp and b.sim.out, "OCP not turned on before the case's cycle")
        c.run_end()
        refused(c.call, "protection", which="ovp", on=False, kind="request")
        check(not hasattr(c, "protection"), "the client has a protection call")
        b.sim.vset_offset = 0.5
        refused(c.set, volts=11.0, kind="fault")
        b.stop_service()
        check(b.sim.sent("OVP0") == [] and b.sim.sent("OCP0") == [],
              "a protection was turned off: %s" % b.sim.sent("O"))
        check(len(b.sim.sent("OVP1")) >= 3 and len(b.sim.sent("OCP1")) >= 3,
              "OVP1 / OCP1 at the find and before each output on: %s"
              % b.sim.sent("O"))
    names = {"OVP": "over-voltage", "OCP": "over-current"}
    for ignored in ({"OVP"}, {"OCP"}, {"OVP", "OCP"}):
        with Bench() as b:
            b.sim.protection_ignored = set(ignored)
            b.start()
            c = b.client()
            c.set(volts=12.0, amps=0.1)
            text = refused(c.output, True, kind="protection")
            for p, word in names.items():
                check((word in text) == (p in ignored),
                      "%s ignored: the refusal says %r" % (sorted(ignored), text))
            check(b.sim.sent("OUT1") == [] and not b.sim.out,
                  "%s ignored: OUT1 sent" % sorted(ignored))
            check(b.svc.fault is None and b.svc.on_by is None,
                  "%s ignored: fault %s, on_by %s"
                  % (sorted(ignored), b.svc.fault, b.svc.on_by))
            check([e for e in b.log_entries() if e.get("rule") == "K8b"],
                  "%s ignored: the refusal not logged" % sorted(ignored))
            refused(c.run_start, 12.0, 0.1, kind="protection")
            b.sim.protection_ignored = set()
            c.run_start(12.0, 0.1)
            check(b.sim.out and b.svc.fault is None,
                  "%s ignored, then honoured: the output on" % sorted(ignored))


@only_linux
def test_k9_journal():
    """K9: every command, read-back and measurement is in the service's log
    and the holder's journal, with the time it was read; the client copies
    the journal into a run's record, each copy taking only what is new; a
    hand release names the journal."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        path = c.journal_path()
        check(os.path.dirname(path) == b.dir
              and os.path.basename(path) == "tester-gen-inhibit_pid%d_hand.jsonl" % ME,
              "journal path %s" % path)
        jn = entries(path)
        kinds = {e["kind"] for e in jn}
        check({"command", "readback", "measure"} <= kinds, "journal kinds %s" % kinds)
        check(all(e["holder"] == {"who": GI, "pid": ME, "run": None} for e in jn),
              "an entry of another holder")
        cmds = [e["command"] for e in jn if e["kind"] == "command"]
        want = ["OVP1", "OCP1",                       # the find (K8b)
                "OUT0", "VSET1:12.00", "ISET1:0.100", "OVP1", "OCP1", "OUT1"]
        check(cmds[:8] == want, cmds)
        log_cmds = [e["command"] for e in b.log_entries() if e["kind"] == "command"]
        check(log_cmds[:8] == cmds[:8], "the log's commands %s" % log_cmds[:8])
        rec = os.path.join(b.dir, "record-supply.jsonl")
        off = c.copy_journal(rec)
        n1 = len(entries(rec))
        check(n1 >= len(jn), "copied %d of %d" % (n1, len(jn)))
        line = c.hand_release()
        check(path in line, "the hand release line: %s" % line)
        c.copy_journal(rec, off)
        copied = entries(rec)
        check(len(copied) == len(entries(path)) and copied[-1] == entries(path)[-1],
              "the second copy is not the rest of the journal")


def _vals(entries_, query, kind="readback"):
    return [e["value"] for e in entries_ if e["kind"] == kind and e.get("query") == query]


@only_linux
def test_k9_reads():
    """K9 (step 5 review B3, C5): answers to read requests, and
    measurements, are logged only when a value changes. A read by the
    holder goes to the service's log and the holder's journal, each only
    where the value changed. A read by a client that does not hold the
    bench goes to the service's log only. The find's own reads, and the
    supply's finds and losses, go to the service's log only; the find's
    commands, and the read-back after them, go to the journal too."""
    with Bench() as b:
        b.start()
        c = b.client()
        # the simulator's VSET1? starts at 5.0: the find reads it (the log
        # only), and journal_path's read (the journal, the log unchanged)
        path = c.journal_path()
        c.set(volts=8.0, amps=0.1)
        for _ in range(3):
            c.read()
        jn, lg = entries(path), b.log_entries()
        check(_vals(jn, "VOUT1?", "measure") == [0.0]
              and _vals(lg, "VOUT1?", "measure") == [0.0],
              "an unchanged measurement logged again: journal %s, log %s"
              % (_vals(jn, "VOUT1?", "measure"), _vals(lg, "VOUT1?", "measure")))
        check(_vals(jn, "VSET1?") == [5.0, 8.0] and _vals(lg, "VSET1?") == [5.0, 8.0],
              "unchanged reads, or the write's read-back: journal %s, log %s"
              % (_vals(jn, "VSET1?"), _vals(lg, "VSET1?")))
        b.sim.vset = 6.0                # the front panel
        c.read()
        c.read()
        check(_vals(entries(path), "VSET1?") == [5.0, 8.0, 6.0]
              and _vals(b.log_entries(), "VSET1?") == [5.0, 8.0, 6.0],
              "a changed read: journal %s, log %s"
              % (_vals(entries(path), "VSET1?"), _vals(b.log_entries(), "VSET1?")))
        other = b.client(role=CI)
        b.sim.vset = 7.0
        other.read()
        check(_vals(b.log_entries(), "VSET1?").count(7.0) == 1
              and 7.0 not in _vals(entries(path), "VSET1?"),
              "a non-holder's read: journal %s, log %s"
              % (_vals(entries(path), "VSET1?"), _vals(b.log_entries(), "VSET1?")))
        c.read()
        check(_vals(entries(path), "VSET1?").count(7.0) == 1
              and _vals(b.log_entries(), "VSET1?").count(7.0) == 1,
              "the holder's read after a non-holder's: journal %s, log %s"
              % (_vals(entries(path), "VSET1?"), _vals(b.log_entries(), "VSET1?")))
        b.unplug()
        wait_for(lambda: b.svc.supply is None, "the loss")
        b.plug()
        wait_for(lambda: b.svc.supply is not None, "the find")
        wait_for(lambda: len(b.sim.sent("STATUS?")) >= 2, "the find's read-back")
        time.sleep(0.1)
        jn, lg = entries(path), b.log_entries()
        sup = {"supply-found", "supply-lost", "supply-missing"}
        check(not [e for e in jn if e["kind"] in sup]
              and {e["kind"] for e in lg} >= {"supply-found", "supply-lost"},
              "finds and losses: journal %s" % [e["kind"] for e in jn if e["kind"] in sup])
        found = max(i for i, e in enumerate(lg) if e["kind"] == "supply-found")
        after = lg[found + 1:]
        first_cmd = next(i for i, e in enumerate(after) if e["kind"] == "command")
        reads = [e for e in after[:first_cmd] if e["kind"] == "readback"]
        check([e["query"] for e in reads] == ["STATUS?", "VSET1?", "ISET1?"],
              "the find's own reads in the log: %s" % [e["query"] for e in reads])
        ts = {e["ts"] for e in reads}
        check(not [e for e in jn if e["kind"] == "readback" and e["ts"] in ts],
              "the find's own reads in the journal")
        cmds = [e["command"] for e in jn if e["kind"] == "command"]
        check(cmds[-2:] == ["OVP1", "OCP1"] and jn[-1]["kind"] == "readback"
              and jn[-1]["query"] == "STATUS?",
              "the find's commands and read-back not in the journal: %s"
              % [(e["kind"], e.get("command") or e.get("query")) for e in jn[-3:]])


@only_linux
def test_client_one_check():
    """The client (step 5 review C6): the service checks each write's
    read-back (K4); the client does not check it again. A stand-in service
    whose reply carries a read-back unlike the request gets no refusal
    from the client: the reply is returned as it came."""
    import socket as S
    import threading
    path = os.path.join(SOCK_DIR, "stub%d.sock" % os.getpid())
    srv = S.socket(S.AF_UNIX, S.SOCK_STREAM)
    srv.bind(path)
    srv.listen(4)
    replies = [{"ok": True, "read_back": {"volts": 9.0, "amps": 0.5}},
               {"ok": True, "read_back": {"on": False}}]

    def serve():
        for rep in replies:
            conn, _ = srv.accept()
            conn.makefile().readline()
            conn.sendall((json.dumps(rep) + "\n").encode())
            conn.close()
    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        c = CL.Supply(GI, ME, socket_path=path, timeout_s=5)
        r = c.set(volts=5.0, amps=0.1)
        check(r["read_back"] == replies[0]["read_back"], "set's reply: %s" % r)
        r = c.output(True)
        check(r["read_back"] == {"on": False}, "output's reply: %s" % r)
    finally:
        t.join(5)
        srv.close()
        os.remove(path)


@only_linux
def test_k9_unwritable():
    """K9: when the holder's journal, or the service's log, cannot be
    written, the output goes off, read back, and every write is refused,
    with no latched fault; reads still answer. Once it can be written again,
    writes are accepted and the log says so."""
    for which in ("journal", "log"):
        with Bench() as b:
            b.start()
            c = b.client()
            c.run_start(12.0, 0.1)
            path = c.journal_path() if which == "journal" else b.cfg["log"]
            os.chmod(path, 0o444)
            n = len(b.sim.commands)
            refused(c.set, volts=11.0, kind="log")
            seq = [x for _, x in b.sim.commands[n:]]
            check(not b.sim.out and "OUT0" in seq
                  and seq[seq.index("OUT0") + 1:seq.index("OUT0") + 2] == ["STATUS?"],
                  "%s unwritable: the output not off and read back: %s" % (which, seq))
            check("VSET1:11.00" not in seq, "the write reached the supply")
            check(b.svc.fault is None, "an unwritable %s latched: %s" % (which, b.svc.fault))
            r = c.read()
            check(r["unwritable"], "a read: %s" % r.get("unwritable"))
            refused(c.output, True, kind="log")
            check(not b.sim.out, "the output turned on while unwritable")
            os.chmod(path, 0o644)
            c.set(volts=11.0)
            check(b.sim.vset == 11.0, "a write once %s can be written" % which)
            check(any(e["kind"] == "log-writable" for e in b.log_entries()),
                  "the log does not say it is writable again")


@only_linux
def test_config():
    """The configuration holding the limits (K3) must be owned by root and
    writable by nobody else; a malformed one refuses, and so do the keys
    removed on 2026-11-28 (poll_s, settle_timeout_s, protection,
    protection_bits) and on 2026-11-29 (suites, K3's second tier;
    over_tolerance_v, K5's check). journals and socket_mode are refused too
    (step 5 review C2): the holders' files always go in the log's own
    folder (K9), and the socket is always open to every local user (K2,
    mode 0666)."""
    d = os.path.join(SCRATCH, "config")
    os.makedirs(d, exist_ok=True)
    good = {"device": dict(SUPPLY_IDS, interface=0), "idn_prefix": "KORAD",
            "absolute": {"volts": 14.5, "amps": 0.2},
            "socket": "s", "log": "/var/log/vtrux-supply/service.jsonl",
            "bench_log": "b", "lock_poll_s": 1, "settle_tolerance_v": 0.2}
    p = os.path.join(d, "config.json")
    with open(p, "w") as f:
        json.dump(good, f)
    os.chmod(p, 0o644)
    try:
        SVC.load_config(p)
    except SVC.ConfigError as e:
        check("owned by root" in str(e), str(e))
    else:
        if os.getuid() != 0:
            raise Fail("a configuration owned by uid %d was accepted" % os.getuid())
    cfg = SVC.load_config(p, require_root=False)
    check("journals" not in cfg and "socket_mode" not in cfg,
          "keys added to the configuration: %s" % sorted(cfg))
    for bad in ({"absolute": {"volts": 14.5}}, {"absolute": {"volts": 31, "amps": 0.2}},
                {"lock_poll_s": 0}, {"extra": 1},
                {"poll_s": 0.5}, {"settle_timeout_s": 3},
                {"protection": {"ovp": False, "ocp": False}},
                {"protection_bits": {"ovp": None, "ocp": None}},
                {"suites": {"gi": {"volts": 12.0, "amps": 0.1}}},
                {"over_tolerance_v": 0.5}, {"socket_mode": 666},
                {"socket_mode": "0666"}, {"journals": "/var/log/vtrux-supply"},
                {"settle_tolerance_v": None}):
        cfg = dict(good, **bad)
        for k in [k for k, v in bad.items() if v is None]:
            cfg.pop(k)
        with open(p, "w") as f:
            json.dump(cfg, f)
        try:
            SVC.load_config(p, require_root=False)
        except SVC.ConfigError:
            continue
        raise Fail("a malformed configuration was accepted: %s" % bad)
    # C2: the journals in the log's folder, the socket 0666, both fixed
    with Bench() as b:
        b.start()
        mode = os.stat(b.cfg["socket"]).st_mode & 0o777
        check(mode == 0o666, "the socket's mode %o, not 666" % mode)
        check(b.svc.journals == b.dir and b.client().hello()["journals"] == b.dir,
              "the journals in %s, not the log's folder %s" % (b.svc.journals, b.dir))


@only_linux
def test_install_helper():
    """The install helper (SUPPLY-INSTALL.md) finds the supply by its USB
    manufacturer string, reading sysfs only: no supply, or two, refuses.
    The udev rule and the configuration it writes carry the USB IDs it
    read; the rule keeps ModemManager off the port; the configuration
    loads, with no journals key (C2); a file that exists already is
    not replaced."""
    Bench.n += 1
    d = os.path.join(SCRATCH, "install%d" % Bench.n)
    os.makedirs(d)
    fs = FakeSerial(os.path.join(d, "dev"))
    fs.install(SD)

    def add(tty, serial, maker, usb):
        fs.add(tty, "0416", "5011", serial=serial, usb=usb)
        with open(os.path.join(fs.root, "devices", "usb1", usb, "manufacturer"),
                  "w") as f:
            f.write(maker + "\n")
    try:
        add("ttyACM5", "BOARDSERIAL", "Espressif", "1-5")
        try:
            INS.find()
        except INS.Refused:
            pass
        else:
            raise Fail("a board was taken for the supply")
        add("ttyACM6", "SUPPLYSERIAL", "Korad Usb", "1-6")
        check(INS.find()["serial"] == "SUPPLYSERIAL", "the supply not found")
        rule = os.path.join(d, "90-vtrux-supply.rules")
        check(INS.main(["udev-rule", "--out", rule]) == 0, "the rule refused")
        with open(rule) as f:
            text = f.read()
        for part in ('ATTRS{idVendor}=="0416"', 'ATTRS{serial}=="SUPPLYSERIAL"',
                     'OWNER="vtrux-supply"', 'MODE="0600"',
                     'ENV{ID_MM_DEVICE_IGNORE}="1"'):
            check(part in text, "the rule lacks %s: %s" % (part, text))
        check(INS.main(["udev-rule", "--out", rule]) == 2, "an existing rule replaced")
        conf = os.path.join(d, "config.json")
        check(INS.main(["config", "--bench-log", "/b/bench-log.jsonl",
                        "--out", conf]) == 0, "the configuration refused")
        cfg = SVC.load_config(conf, require_root=False)
        check(cfg["device"]["serial"] == "SUPPLYSERIAL"
              and cfg["bench_log"] == "/b/bench-log.jsonl"
              and "journals" not in cfg
              and os.stat(conf).st_mode & 0o777 == 0o644,
              "the configuration written: %s" % cfg)
        add("ttyACM7", "SECONDSERIAL", "Korad Usb", "1-7")
        try:
            INS.find()
        except INS.Refused:
            pass
        else:
            raise Fail("two supplies accepted")
    finally:
        fs.uninstall()


TESTS = [test_driver, test_k2_exclusive, test_k2_found_and_confirmed,
         test_k1_protocol, test_k3_absolute, test_gate_unwritable, test_gate_fault,
         test_k4_send_failed, test_k4_readback, test_k4_output_on,
         test_k5_not_checked, test_k6_latched, test_k6_no_retry, test_k6_stop,
         test_k6a_no_supply, test_k6a_lost, test_k6a_find_answers,
         test_k6a_port_gone, test_k6a_find_error, test_k8a_watch_error, test_k7_holder,
         test_k7_claim, test_k8_sequence, test_k8_not_settled, test_k8a_off,
         test_k8a_unreadable, test_k8a_reads_only_what_it_needs, test_k8a_holder_gone,
         test_k8b_protection, test_k9_journal, test_k9_reads, test_client_one_check,
         test_k9_unwritable, test_config, test_install_helper]


# ---- the mutants ----------------------------------------------------------

ORIGINAL = {}
for _m, _p in SRCS.items():
    with open(_p, encoding="utf-8") as _f:
        ORIGINAL[_m] = _f.read()


def _load(mod, text):
    exec(compile(text, SRCS[mod], "exec"), mod.__dict__)


def _edit(mod, old, new):
    def on():
        n = ORIGINAL[mod].count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(mod, ORIGINAL[mod].replace(old, new))

    def off():
        _load(mod, ORIGINAL[mod])
    return on, off


MUTANTS = {
    "test_driver": [
        ("VSET1 with one decimal",
         _edit(KA, 'self.send("VSET1:%05.2f" % volts)', 'self.send("VSET1:%.1f" % volts)')),
        ("any answer a number",
         _edit(KA, 'NUMBER = re.compile(r"\\d{1,2}\\.\\d{2,3}\\Z")',
               'NUMBER = re.compile(r"(?s).*")')),
        ("STATUS? of any length",
         _edit(KA, "if len(raw) != 1:", "if not raw:")),
        ("OVP1 sent as OVP0",
         _edit(KA, 'self.send("OVP1")', 'self.send("OVP0")')),
        ("the OVP and OCP bits swapped",
         _edit(KA, "OVP_BIT = 7 ", "OVP_BIT = 5 ")),
        ("an off call for the protection in the driver",
         _edit(KA, "    def ocp_on(self):",
               "    def ovp_off(self):\n        self.send(\"OVP0\")\n\n"
               "    def ocp_on(self):")),
    ],
    "test_k2_exclusive": [
        ("no TIOCEXCL",
         _edit(KA, "fcntl.ioctl(fd, termios.TIOCEXCL)", "pass")),
        ("the hold kept at close",
         _edit(KA, "fcntl.ioctl(self.fd, termios.TIOCNXCL)", "pass")),
    ],
    "test_k2_found_and_confirmed": [
        ("any *IDN? answer",
         _edit(SVC, "if not idn.startswith(self.cfg[\"idn_prefix\"]):", "if False:")),
        ("the output left on when found",
         _edit(SVC, 'self.turn_off("the output was on when the service found the supply")',
               "pass")),
        ("a missing supply logged at each look",
         _edit(SVC, '        if self.missing is None:\n            self.record("supply-missing"',
               '        if True:\n            self.record("supply-missing"')),
    ],
    "test_k1_protocol": [
        ("any protocol",
         _edit(SVC, 'if req.get("v") != PROTOCOL:', "if False:")),
    ],
    "test_k3_absolute": [
        ("the limit ignored",
         _edit(SVC, "if value is not None and not 0 <= value <= a[key] + EPS:",
               "if value is not None and value < 0:")),
        ("a negative setpoint accepted",
         _edit(SVC, "if value is not None and not 0 <= value <= a[key] + EPS:",
               "if value is not None and not value <= a[key] + EPS:")),
        ("a value just below 0 accepted (B7)",
         _edit(SVC, "if value is not None and not 0 <= value <= a[key] + EPS:",
               "if value is not None and not -EPS <= value <= a[key] + EPS:")),
        ("a set's values checked one at a time (B4)",
         _edit(SVC, '                self._check_limits(req.get("volts"), req.get("amps"), holder=h)\n',
               "")),
        ("output on without the setpoint check",
         _edit(SVC, '            self._check_limits(volts, amps, holder=h,\n'
               '                               what="output on at the setpoints read back")',
               "            pass")),
        ("a refusal not logged",
         _edit(SVC, 'self.record("refused", holder=holder, rule="K3", what=what,',
               'False and self.record("refused", holder=holder, rule="K3", what=what,')),
    ],
    "test_gate_unwritable": [
        ("the gate ignores an unwritable log",
         _edit(SVC, '        if self.unwritable is not None:\n'
               '            raise Refused("log", "the service cannot write',
               '        if False:\n'
               '            raise Refused("log", "the service cannot write')),
    ],
    "test_gate_fault": [
        ("a write not through the gate",
         _edit(SVC, "            self.send(what, name, *args, gated=True)",
               "            self.send(what, name, *args, gated=False)")),
        ("a later fault replaces the first",
         _edit(SVC, "        if first:\n            self.fault = f\n",
               "        self.fault = f\n")),
    ],
    "test_k4_send_failed": [
        ("a failed send not tripped",
         _edit(SVC, '            self.trip("send", what=what, error=str(e))\n'
               '            raise Refused("fault", "%s could not be sent: %s" % (what, e))',
               "            raise")),
        ("VSET1 sent unguarded",
         _edit(SVC, 'self.write("VSET1:%05.2f" % volts, "set_voltage", volts)',
               'self.send("VSET1:%05.2f" % volts, "set_voltage", volts)')),
        ("ISET1 sent unguarded",
         _edit(SVC, 'self.write("ISET1:%.3f" % amps, "set_current", amps)',
               'self.send("ISET1:%.3f" % amps, "set_current", amps)')),
        ("the output write sent unguarded",
         _edit(SVC, '        self.write("OUT1" if on else "OUT0", "output", on,\n'
               '                   holder=holder_key(h) if on else None)',
               '        self.send("OUT1" if on else "OUT0", "output", on)')),
    ],
    "test_k4_readback": [
        ("the read-back tolerance 1 V",
         _edit(SVC, "V_RES = 0.010 ", "V_RES = 1.000 ")),
        ("the output not read back",
         _edit(SVC, "if self.supply.output_on(st) != on:", "if False:")),
        ("a garbled read-back accepted",
         _edit(SVC, '            self.trip("readback", what=query, want=want, error=str(e))\n'
               '            raise Refused("fault", "%s read-back failed: %s" % (query, e))',
               "            got = want")),
        ("a trip leaves the output on",
         _edit(SVC, '            self.send("OUT0", "output", False)\n'
               '            return not', '            return not')),
    ],
    "test_k4_output_on": [
        ("the output's state not checked",
         _edit(SVC, "if self.supply.output_on(st) and self.on_by != holder_key(h):",
               "if False:")),
    ],
    "test_k5_not_checked": [
        ("the watch reads the output",
         _edit(SVC, "                    self.check_on_by_alive()\n            except Lost:",
               "                    self.check_on_by_alive()\n"
               "                    if self.supply is not None:\n"
               "                        self.ask(\"VOUT1?\", \"voltage_out\", kind=\"measure\")\n"
               "            except Lost:")),
        ("a measured-voltage check at a write",
         _edit(SVC, '            raise Refused("fault", "the output reads on after %s, and no write "\n'
               '                          "by the holder turned it on" % what)\n',
               '            raise Refused("fault", "the output reads on after %s, and no write "\n'
               '                          "by the holder turned it on" % what)\n'
               '        vo = self.ask("VOUT1?", "voltage_out", kind="measure")\n'
               '        if vo > (self.commanded["volts"] or 0.0) + 0.5:\n'
               '            self.trip("over-voltage", what=what, measured=vo)\n'
               '            raise Refused("fault", "over-voltage")\n')),
    ],
    "test_k6_latched": [
        ("the gate ignores a fault",
         _edit(SVC, '        if self.fault is not None:\n'
               '            self.record("refused", rule="K6", what=what)',
               '        if False:\n'
               '            self.record("refused", rule="K6", what=what)')),
        ("a fault not recorded",
         _edit(SVC, 'self.record("fault" if first else "fault-again", holder=holder, fault=f)',
               "pass")),
    ],
    "test_k6_no_retry": [
        ("the off retried",
         _edit(SVC, '        f["off_read_back"] = self._off_once(detail)\n',
               '        f["off_read_back"] = self._off_once(detail)\n'
               '        for _ in range(3):\n'
               '            if f["off_read_back"]:\n'
               '                break\n'
               '            f["off_read_back"] = self._off_once(detail)\n')),
        ("an off that did not take recorded as off",
         _edit(SVC, '        f["off_read_back"] = self._off_once(detail)\n',
               '        self._off_once(detail)\n'
               '        f["off_read_back"] = True\n')),
    ],
    "test_k6_stop": [
        ("no off at a stop under a fault",
         _edit(SVC, "                    off = self._off_once(detail)\n"
               "                except Exception as e:      # the port",
               "                    off = self._off_once(detail) if self.fault is None "
               "else True\n                except Exception as e:      # the port")),
        ("no off at a stop",
         _edit(SVC, "                    off = self._off_once(detail)\n"
               "                except Exception as e:      # the port",
               "                    off = True\n"
               "                except Exception as e:      # the port")),
        ("the stop's off not logged",
         _edit(SVC, '                self.record("stop-off", holder=self.on_by, off=off,',
               '                False and self.record("stop-off", holder=self.on_by, off=off,')),
    ],
    "test_k6a_no_supply": [
        ("no supply stops the start",
         _edit(SVC, "        service.find()          # never raises: any error is no supply (K6a)\n",
               "        service.find()\n"
               "        if service.supply is None:\n"
               "            raise Refused(\"idn\", \"no supply\")\n")),
        ("no look after the start",
         _edit(SVC, "                    if self.supply is None and time.monotonic() >= self.next_find:\n",
               "                    if False:\n")),
        ("a read with no supply refused",
         _edit(SVC, '        if self.supply is None:\n            out["missing"] = self.missing\n'
               '            return out\n', "")),
    ],
    "test_k6a_lost": [
        ("on_by set only after OUT1's read-back",
         _edit(SVC, '            self.gate("OUT1")\n            self.on_by = holder_key(h)\n',
               '            self.gate("OUT1")\n')),
        ("a lost port taken as K4's",
         _edit(SVC, "        except KA.PortError as e:\n            self.lost(e)\n",
               "        except KeyError as e:\n            self.lost(e)\n")),
        ("a lost port with the output off latches",
         _edit(SVC, '        if holder is not None and self.fault is None:\n'
               '            self.fault = {"ts": stamp(), "reason": "lost",',
               '        if self.fault is None:\n'
               '            self.fault = {"ts": stamp(), "reason": "lost",')),
        ("a lost port with the output on does not latch",
         _edit(SVC, '        if holder is not None and self.fault is None:\n'
               '            self.fault = {"ts": stamp(), "reason": "lost",',
               '        if False:\n'
               '            self.fault = {"ts": stamp(), "reason": "lost",')),
        ("the driver's end of file not a port failure",
         _edit(KA, '                    raise PortError("the supply\'s port gives an end of file: "',
               '                    raise SupplyError("the supply\'s port gives an end of file: "')),
    ],
    "test_k6a_find_answers": [
        ("a garbled answer at the find trips (K4)",
         _edit(SVC, '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s answer while',
               '            if self.supply is not None:\n'
               '                self.trip("readback", what="the find")\n'
               '                return\n'
               '                self._unfind("the supply\'s answer while')),
        ("a garbled answer at the find keeps the supply",
         _edit(SVC, '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s answer while',
               '            if False:\n'
               '                self._unfind("the supply\'s answer while')),
        ("no OUT0 when STATUS? read on",
         _edit(SVC, "            if on:\n                self._off_once({})\n", "")),
        ("the absence not logged at an unfind",
         _edit(SVC, "        self._missing(why)          # missing is None since the find: logged\n",
               "")),
        ("no STATUS? after the find's OVP1 and OCP1 (B6)",
         _edit(SVC, '            st = self.ask("STATUS?", "status")\n'
               '        except KA.SupplyError as e:\n'
               '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s STATUS? answer after',
               '            st = 0\n'
               '        except KA.SupplyError as e:\n'
               '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s STATUS? answer after')),
        ("a garbled STATUS? after the find's OVP1 and OCP1 trips (K4)",
         _edit(SVC, '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s STATUS? answer after',
               '            if self.supply is not None:\n'
               '                self.trip("readback", what="STATUS? after %s" % what)\n'
               '                return\n'
               '                self._unfind("the supply\'s STATUS? answer after')),
        ("a garbled STATUS? after the find's OVP1 and OCP1 keeps the supply",
         _edit(SVC, '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s STATUS? answer after',
               '            if False:\n'
               '                self._unfind("the supply\'s STATUS? answer after')),
        ("the output bit after the find's writes not checked (B6)",
         _edit(SVC, '            self.trip("output-on", what=what, on_by=None)',
               "            pass")),
    ],
    "test_k6a_port_gone": [
        ("the watch does not look at the port",
         _edit(SVC, "                    gone = self.port_gone()\n",
               "                    gone = None\n")),
        ("the device node not looked at",
         _edit(SVC, '        if not os.path.exists(p["port"]):\n',
               '        if False:\n')),
        ("the sysfs device not looked at",
         _edit(SVC, '        if p.get("tty") and not os.path.exists(\n',
               '        if False and not os.path.exists(\n')),
        ("a port gone asks the supply",
         _edit(SVC, "                    if gone is not None:\n"
               "                        self.lost(gone)\n",
               "                    if gone is not None:\n"
               "                        self.supply.status()\n"
               "                        self.lost(gone)\n")),
    ],
    "test_k6a_find_error": [
        ("an error at the find not caught",
         _edit(SVC, "        except Lost:\n            pass                        # K6a: lost() has logged it\n"
               "        except Exception as e:\n",
               "        except Lost:\n            pass                        # K6a: lost() has logged it\n"
               "        except KeyError as e:\n")),
        ("an error at the find not logged",
         _edit(SVC, "                        pass\n                self._missing(why)\n",
               "                        pass\n")),
    ],
    "test_k8a_watch_error": [
        ("a watch error with the output on ignored",
         _edit(SVC, "                    if self.on_by is not None and self.fault is None:\n",
               "                    if False:\n")),
        ("a watch error with the output off latches",
         _edit(SVC, "                    if self.on_by is not None and self.fault is None:\n",
               "                    if self.fault is None:\n")),
        ("a watch error not logged",
         _edit(SVC, '                    self.record("watch-error", error=',
               '                    False and self.record("watch-error", error=')),
        ("another error taken as K8a's (off, no latch)",
         _edit(SVC, '                        self.trip("watch", error="%s: %s" '
               '% (type(e).__name__, e))',
               '                        self.turn_off("%s: %s" % (type(e).__name__, e))')),
    ],
    "test_k7_holder": [
        ("any pid of the role",
         _edit(SVC, 'if h is None or h["who"] != role or h["pid"] != pid:',
               'if h is None or h["who"] != role:')),
        ("any holder",
         _edit(SVC, 'if h is None or h["who"] != role or h["pid"] != pid:',
               "if h is None:")),
        ("no lock check",
         _edit(SVC, "        h = self.require_holder(req, peer)\n",
               "        h = {\"who\": role, \"pid\": pid, \"run\": None}\n")),
    ],
    "test_k7_claim": [
        ("no peer check",
         _edit(SVC, "        if pid not in anc:\n", "        if False:\n")),
    ],
    "test_k8_sequence": [
        ("the run start not off first",
         _edit(CL, "        self.output(False)\n        self.set(volts=volts)\n",
               "        self.set(volts=volts)\n")),
        ("the case entry not compared",
         _edit(CL, "        if not self._in_force(r, volts, amps):\n            raise NotInForce",
               "        if False:\n            raise NotInForce")),
        ("the run end leaves it on",
         _edit(CL, '        r = self.output(False)\n        return r.get("journal")',
               '        return self.read().get("journal")')),
    ],
    "test_k8_not_settled": [
        ("not settled left on",
         _edit(CL, "        self.output(False)\n        raise NotSettled",
               "        raise NotSettled")),
        ("the timeout 1 s",
         _edit(CL, "SETTLE_TIMEOUT_S = 3.0 ", "SETTLE_TIMEOUT_S = 1.0 ")),
        ("the timeout 10 s",
         _edit(CL, "SETTLE_TIMEOUT_S = 3.0 ", "SETTLE_TIMEOUT_S = 10.0 ")),
    ],
    "test_k8a_off": [
        ("a release keeps it on",
         _edit(SVC, '        if kind not in LOCK_EVENTS:\n            return True',
               '        if kind not in LOCK_EVENTS or kind == "release":\n            return True')),
        ("a clear keeps it on",
         _edit(SVC, '        if kind not in LOCK_EVENTS:\n            return True',
               '        if kind not in LOCK_EVENTS or kind == "clear":\n            return True')),
        ("a pause turns it off",
         _edit(SVC, '        if kind == "free_paused":\n            return True',
               '        if kind == "free_paused":\n            return False')),
        ("any take in the pause keeps it",
         _edit(SVC, 'return kind == "take" and ev.get("pid") == ob["pid"]',
               'return kind == "take"')),
        ("another role's take keeps it",
         _edit(SVC, 'if not ob["run"] or ev.get("who") != ob["who"] or ev.get("run") != ob["run"]:',
               'if not ob["run"] and kind != "take":')),
        ("the resume never cycles",
         _edit(CL, "        if self._in_force(r, volts, amps):\n            return \"kept\", r",
               "        if True:\n            return \"kept\", r")),
        ("no bench-log watch",
         _edit(SVC, "        while not self.stopping.wait(self.cfg[\"lock_poll_s\"]):",
               "        while not self.stopping.wait(3600):")),
    ],
    "test_k8a_unreadable": [
        ("an unreadable log keeps it on",
         _edit(SVC, '            if self.on_by is not None:\n'
               '                self.turn_off("the bench log cannot be read',
               '            if False:\n                self.turn_off("the bench log cannot be read')),
    ] + [("%s latches" % name,
          _edit(SVC, '            why = "%s: %s" % (type(e).__name__, e)\n'
                '            self.holder = None\n',
                '            if %s:\n                raise\n'
                '            why = "%%s: %%s" %% (type(e).__name__, e)\n'
                '            self.holder = None\n' % test))
         for name, test in (
             ("the file missing", "isinstance(e, FileNotFoundError)"),
             ("a failed read", "isinstance(e, PermissionError)"),
             ("a line that does not parse", '"not JSON" in str(e)'),
             ("a line not an object", '"not a JSON object" in str(e)'),
             ("a take with no pid", '"positive integer pid" in str(e)'),
             ("a needed line with no role", '"without a role" in str(e)'))],
    "test_k8a_reads_only_what_it_needs": [
        ("the whole log replayed (C1)",
         _edit(SVC, "            holder, evs = lock_events(lines)\n",
               "            holder, evs = lock_events(lines)\n"
               "            BL.replay(lines)\n")),
        ("an unknown event turns it off",
         _edit(SVC, '        if kind not in LOCK_EVENTS:\n            return True',
               '        if kind in ("request", "withdraw"):\n            return True')),
        ("an unknown field refuses the line",
         _edit(SVC, '        who, run, pid = ev.get("who"), ev.get("run"), ev.get("pid")\n',
               '        who, run, pid = ev.get("who"), ev.get("run"), ev.get("pid")\n'
               '        if set(ev) - set(BL.COMMON) - set(BL.FIELDS[kind]):\n'
               '            raise LockUnreadable("unknown field")\n')),
        ("a take does not set the holder",
         _edit(SVC, '            holder = {"who": who, "pid": pid, "run": run, "ts": ev.get("ts")}\n',
               '            pass\n')),
        ("a release does not free the holder",
         _edit(SVC, '        elif kind in ("release", "free_paused", "clear"):\n            holder = None\n',
               '        elif kind in ("free_paused", "clear"):\n            holder = None\n')),
    ],
    "test_k8a_holder_gone": [
        ("no holder-gone check (B2)",
         _edit(SVC, "                    self.check_on_by_alive()\n", "")),
        ("the check skipped during a pause",
         _edit(SVC, "        if ob is not None and not BL.env_impl(BL.this_env()).pid_alive(ob[\"pid\"]):",
               "        if ob is not None and self.holder is not None and "
               "not BL.env_impl(BL.this_env()).pid_alive(ob[\"pid\"]):")),
        ("EPERM counted as ended",
         _edit(SVC, "        if ob is not None and not BL.env_impl(BL.this_env()).pid_alive(ob[\"pid\"]):",
               "        if ob is not None and not os.access(\"/proc/%d/fd\" % ob[\"pid\"], os.R_OK):")),
        ("a holder gone latches",
         _edit(SVC, '            self.turn_off("the holder\'s process %d has ended',
               '            self.trip("gone", pid=ob["pid"]); ("the holder\'s process %d has ended')),
    ],
    "test_k8b_protection": [
        ("no OVP1 at the find",
         _edit(SVC, '            self.send("OVP1", "ovp_on")\n', "")),
        ("no protection at the find",
         _edit(SVC, "        self.protect()\n        # K4: the output's state after",
               "        # K4: the output's state after")),
        ("no OVP1 before an output on",
         _edit(SVC, '            self.write("OVP1", "ovp_on")\n', "")),
        ("no OCP1 before an output on",
         _edit(SVC, '            self.write("OCP1", "ocp_on")\n', "")),
        ("no protection check before OUT1",
         _edit(SVC, '        off = [n for n in ("ovp", "ocp") if not prot[n]]',
               "        off = []")),
        ("the OVP check only",
         _edit(SVC, '        off = [n for n in ("ovp", "ocp") if not prot[n]]',
               '        off = [n for n in ("ovp",) if not prot[n]]')),
        ("the refusal names both always",
         _edit(SVC, '            text = " and ".join(names[n] for n in off)',
               '            text = " and ".join(names.values())')),
        ("the refusal latches",
         _edit(SVC, '            self.record("refused", holder=h, rule="K8b", off=off, status=st)',
               '            self.trip("protection", off=off)')),
        ("the refusal not logged",
         _edit(SVC, '            self.record("refused", holder=h, rule="K8b", off=off, status=st)',
               "            pass")),
        ("OVP0 at an output off",
         _edit(SVC, "        self.on_by = holder_key(h) if on else None\n",
               "        if not on:\n            self.supply.send(\"OVP0\")\n"
               "        self.on_by = holder_key(h) if on else None\n")),
        ("OCP0 at a fault and at the stop",
         _edit(SVC, '        try:\n            self.send("OUT0", "output", False)\n'
               '            return not',
               '        try:\n            self.supply.send("OCP0")\n'
               '            self.send("OUT0", "output", False)\n            return not')),
        ("a protection call in the client",
         _edit(CL, "    # ---- K8", "    def protection(self, which, on):\n"
               "        return self.call(\"protection\", which=which, on=on)\n\n    # ---- K8")),
    ],
    "test_k9_journal": [
        ("no journal",
         _edit(SVC, "            if key and journal:\n                path = os.path.join(self.journals",
               "            if False:\n                path = os.path.join(self.journals")),
        ("the copy restarts at 0",
         _edit(CL, "            src.seek(offset)\n", "            src.seek(0)\n")),
    ],
    "test_k9_reads": [
        ("every read logged (B3)",
         _edit(SVC, '        log = self.last.get(("log", query), UNSET) != value\n',
               '        log = True\n')),
        ("every holder read journalled",
         _edit(SVC, '        jn = where is not None and self.last.get((where, query), UNSET) != value\n',
               '        jn = where is not None\n')),
        ("a non-holder's read journalled (C5)",
         _edit(SVC, '            self._log_read(kind, query, out[field], h if mine else None)\n',
               '            self._log_read(kind, query, out[field], h)\n')),
        ("a write's read-back not counted as logged",
         _edit(SVC, '        self.last[("log", what)] = v\n', '')),
        ("finds and losses journalled",
         _edit(SVC, '        self.record("supply-found", port=found, idn=idn, journal=False)',
               '        self.record("supply-found", port=found, idn=idn)')),
        ("the find's own reads journalled",
         _edit(SVC, '            st = self.ask("STATUS?", "status", journal=False)\n',
               '            st = self.ask("STATUS?", "status")\n')),
        ("the find's read-back not journalled",
         _edit(SVC, '            st = self.ask("STATUS?", "status")\n'
               '        except KA.SupplyError as e:\n'
               '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s STATUS? answer after',
               '            st = self.ask("STATUS?", "status", journal=False)\n'
               '        except KA.SupplyError as e:\n'
               '            if self.supply is not None:\n'
               '                self._unfind("the supply\'s STATUS? answer after')),
    ],
    "test_client_one_check": [
        ("the client checks the read-back again",
         _edit(CL, '        return self.call("set", volts=volts, amps=amps)\n',
               '        r = self.call("set", volts=volts, amps=amps)\n'
               '        if volts is not None and abs(r["read_back"]["volts"] - volts) > V_RES:\n'
               '            raise Refused("readback", "VSET1?")\n'
               '        return r\n')),
        ("the client checks the output again",
         _edit(CL, '        return self.call("output", on=on)\n',
               '        r = self.call("output", on=on)\n'
               '        if r["read_back"]["on"] is not on:\n'
               '            raise Refused("readback", "the output")\n'
               '        return r\n')),
    ],
    "test_k9_unwritable": [
        ("an unwritable log ignored",
         _edit(SVC, '            self._off_unwritable("%s: %s" % (kind, e))\n            return ev',
               "            return ev")),
        ("writes not refused while unwritable",
         _edit(SVC, '        if self.unwritable is not None:\n            raise Refused("log"',
               '        if False:\n            raise Refused("log"')),
        ("never writable again",
         _edit(SVC, "        if self.unwritable is not None:\n"
               "            why, self.unwritable = self.unwritable, None",
               "        if False:\n            why, self.unwritable = self.unwritable, None")),
        ("an unwritable log latches",
         _edit(SVC, "        if off:\n            self.on_by = None\n"
               "        elif self.fault is None and self.supply is not None:",
               "        if False:\n            self.on_by = None\n"
               "        elif self.fault is None and self.supply is not None:")),
        ("the output not turned off",
         _edit(SVC, '            self._io("output", False)\n'
               '            off = not self.supply.output_on(self._io("status"))',
               '            off = not self.supply.output_on(self._io("status"))')),
    ],
    "test_config": [
        ("not root-owned accepted",
         _edit(SVC, "if require_root and (st.st_uid != 0 or st.st_mode & 0o022):",
               "if False:")),
        ("unknown keys accepted",
         _edit(SVC, "    if missing or extra:\n", "    if missing:\n")),
        ("an absolute limit above the supply's accepted",
         _edit(SVC, '_number(a, "volts", 0, 30, "absolute.")',
               '_number(a, "volts", 0, 60, "absolute.")')),
        ("the removed keys accepted",
         _edit(SVC, '    extra = [k for k in cfg if k not in REQUIRED and not k.startswith("_")]',
               '    extra = [k for k in cfg if k not in REQUIRED + ("suites", '
               '"over_tolerance_v", "protection", "protection_bits") '
               'and not k.startswith("_")]')),
        ("journals and socket_mode accepted (C2)",
         _edit(SVC, '    extra = [k for k in cfg if k not in REQUIRED and not k.startswith("_")]',
               '    extra = [k for k in cfg if k not in REQUIRED + ("journals", '
               '"socket_mode") and not k.startswith("_")]')),
        ("the journals elsewhere",
         _edit(SVC, '        self.journals = os.path.dirname(os.path.abspath(cfg["log"]))',
               '        self.journals = os.path.join(os.path.dirname(os.path.abspath('
               'cfg["log"])), "journals")')),
        ("the socket closed to other users",
         _edit(SVC, "SOCKET_MODE = 0o666 ", "SOCKET_MODE = 0o660 ")),
    ],
    "test_install_helper": [
        ("any manufacturer taken",
         _edit(INS, 'if (manufacturer(e, root) or "").startswith(MANUFACTURER)]',
               "if True]")),
        ("two supplies accepted",
         _edit(INS, "    if len(found) != 1:\n", "    if not found:\n")),
        ("the rule without ModemManager's ignore",
         _edit(INS, "'MODE=\"0600\", ENV{ID_MM_DEVICE_IGNORE}=\"1\"\\n')",
               "'MODE=\"0600\"\\n')")),
        ("the configuration without the bench log",
         _edit(INS, '    cfg["bench_log"] = bench_log\n', "")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    print("environment: %s" % ENV)
    if SCRATCH:
        os.chdir(SCRATCH)
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = other = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            if getattr(t, "env", ENV) != ENV:
                continue
            outcome = _run(t)
            print("%s  %-28s %s" % ("ok  " if outcome is None else "FAIL",
                                    t.__name__, outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if getattr(t, "env", ENV) != ENV:
            print("NOT RUN (other env)  %-28s %s only" % (t.__name__, t.env))
            other += 1
            continue
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-28s %s" % ("ok  " if outcome is None else "FAIL",
                                    t.__name__, outcome or ""), flush=True)
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-28s %-36s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-28s %-36s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:70] + ")") if ok else
                "STILL PASSES -- the test checks nothing"), flush=True)
            bad += not ok
    print("\n%d of %d %s; %d NOT RUN (other env)%s"
          % (total - bad, total, "mutants caught" if can_fail else "passed",
             other, "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
