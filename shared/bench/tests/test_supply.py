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
(shared/bench/VALIDATION.md gives each ruling). K8's runner wiring and K9's
copy into run records are later topics; the library calls are tested here.
K10's items are run later on the real supply; the ones a simulation can
show are here. K8b is as the user ruled on 2026-11-28 (option (a)): the
protection is set by hand and not read back.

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
(_scratch.py), which is also the process's working directory, so the
sockets' paths stay short.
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
from vtrux_bench.supply import ka3005p as KA       # noqa: E402
from vtrux_bench.supply import service as SVC      # noqa: E402
from _serial_fixture import FakeSerial             # noqa: E402
from fake_ka3005p import FakeKA3005P               # noqa: E402
import _scratch                                    # noqa: E402

ENV = BL.detect_env()
SCRATCH = _scratch.run_dir("supply") if ENV == "linux" else None
GI, CI = "tester (gen-inhibit)", "tester (charge-interposer)"
ME = os.getpid()
SUPPLY_IDS = {"vid": "0416", "pid": "5011", "serial": "TESTSUPPLY01"}
FAST = {"gap_s": 0.003, "read_gap_s": 0.01, "timeout_s": 0.15}
BOARDS = {"wican": "not read: supply test", "x2": "not read: supply test"}
SRCS = {m: m.__file__ for m in (SVC, CL, KA)}
SUITES = {"full": {"volts": 14.5, "amps": 0.2}, "gi": {"volts": 13.0, "amps": 0.15}}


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

    def __init__(self, sim=None, holder=(GI, ME, None), **cfg_kw):
        Bench.n += 1
        self.name = "b%d" % Bench.n
        self.dir = os.path.join(SCRATCH, self.name)
        os.makedirs(self.dir)
        self.sim = (sim or FakeKA3005P()).start()
        self.fs = FakeSerial(os.path.join(self.dir, "dev"))
        tty = os.path.basename(self.sim.port)
        link = self.fs.add(tty, SUPPLY_IDS["vid"], SUPPLY_IDS["pid"],
                           serial=SUPPLY_IDS["serial"], interface=0, interfaces=1)
        os.remove(link)
        os.symlink(self.sim.port, link)
        self.fs.install(SD)
        self.log = os.path.join(self.dir, "bench-log.jsonl")
        BL.init(self.log, GI)
        if holder:
            BL.take(self.log, holder[0], holder[1], run=holder[2])
        self.cfg = {
            "device": dict(SUPPLY_IDS, interface=0),
            "idn_prefix": "KORAD KA3005P",
            "absolute": {"volts": 14.5, "amps": 0.2},
            "suites": dict(SUITES),
            "socket": "%s.sock" % self.name,
            "log": os.path.join(self.dir, "service.jsonl"),
            "journals": os.path.join(self.dir, "supply-log"),
            "bench_log": self.log,
            "lock_poll_s": 0.05, "over_tolerance_v": 0.5,
            "settle_tolerance_v": 0.2,
            "socket_mode": "0660",
        }
        self.cfg.update(cfg_kw)
        self.svc = self.srv = None

    def start(self):
        self.svc = SVC.Service(dict(self.cfg), driver_kw=FAST)
        self.srv = SVC.serve(self.svc)
        return self

    def restart(self):
        self.stop_service()
        return self.start()

    def client(self, role=GI, pid=ME, suite="full"):
        return CL.Supply(role, pid, suite, socket_path=self.cfg["socket"],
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
s = CL.Supply(sys.argv[2], int(sys.argv[3]), "full", socket_path=sys.argv[4])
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
    answer is a SupplyError, never a value. The driver has no protection
    write (K8b)."""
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
        check(not hasattr(sup, "protection"), "the driver can write the protection")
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
    *IDN?; another identity, or no device matching, refuses; the start is
    logged with the port and identity. The output left on is turned off at
    the start, read back."""
    with Bench(FakeKA3005P(idn="ACME PSU 1.0")) as b:
        try:
            b.start()
        except SVC.Refused as e:
            check(e.kind == "idn", "refused as %s" % e.kind)
        else:
            raise Fail("a supply answering ACME PSU was accepted")
    with Bench(device=dict(SUPPLY_IDS, serial="OTHERSERIAL", interface=0)) as b:
        try:
            b.start()
        except SD.Refused as e:
            check("no device matches" in str(e), str(e))
        else:
            raise Fail("a device with another serial was accepted")
    sim = FakeKA3005P()
    sim.out = True
    with Bench(sim) as b:
        b.start()
        start = [e for e in b.log_entries() if e["kind"] == "start"]
        check(len(start) == 1 and start[0]["port"]["serial"] == "TESTSUPPLY01"
              and start[0]["idn"].startswith("KORAD KA3005P"), "start record %s" % start)
        check(not sim.out, "the output left on at start is still on")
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
    """K3's absolute tier (K10's first item): 20 V against 14.5 V, and
    0.3 A against 0.2 A, are refused and logged, and nothing reaches the
    supply, even for a suite whose own limits are above them (made here
    without load_config, which refuses such a suite). A setpoint above the
    limit left on the supply (its front panel) stops the output being turned
    on. At the limit is accepted."""
    with Bench(suites=dict(SUITES, over={"volts": 20.0, "amps": 0.3})) as b:
        b.start()
        c = b.client(suite="over")
        refused(c.set, volts=20.0, kind="limit")
        refused(c.set, amps=0.3, kind="limit")
        refused(c.set, volts=-1.0, kind="limit")
        check(b.sim.sent("VSET1:") == [] and b.sim.sent("ISET1:") == [],
              "a refused setpoint reached the supply: %s" % b.sim.commands)
        k3 = [e for e in b.log_entries() if e.get("rule") == "K3"]
        check(len(k3) == 3, "%d K3 refusals logged, not 3" % len(k3))
        check(all("absolute" in e["why"] for e in k3[:2]), "the tier named: %s" % k3)
        b.sim.vset = 20.0
        refused(c.output, True, kind="limit")
        check(b.sim.sent("OUT1") == [] and not b.sim.out, "OUT1 reached the supply")
        c.set(volts=14.5, amps=0.2)
        check(b.sim.vset == 14.5 and b.sim.iset == 0.2, "the limit itself refused")


@only_linux
def test_k3_suite():
    """K3's suite tier (K10's second item): a suite's own limits, below the
    absolute ones, refuse a request above them, logged, with nothing sent.
    A set or an output on naming no suite, or a suite the configuration
    does not hold, is refused and logged. A front-panel setpoint above the suite's limit
    stops OUT1. Reads need no suite."""
    with Bench() as b:
        b.start()
        c = b.client(suite="gi")
        refused(c.set, volts=13.5, kind="limit")
        refused(c.set, amps=0.18, kind="limit")
        check(b.sim.sent("VSET1:") == [] and b.sim.sent("ISET1:") == [],
              "a refused setpoint reached the supply: %s" % b.sim.commands)
        k3 = [e for e in b.log_entries() if e.get("rule") == "K3"]
        check(len(k3) == 2 and all("suite gi" in e["why"] for e in k3),
              "the suite refusals logged: %s" % k3)
        for suite in ("nosuch", None):
            refused(b.client(suite=suite).set, volts=5.0, kind="suite")
        refused(b.client(suite="nosuch").output, True, kind="suite")
        check(len([e for e in b.log_entries() if e.get("rule") == "K3-suite"]) == 3,
              "the unknown suites not logged")
        check(b.sim.sent("VSET1:") == [] and b.sim.sent("OUT") == [],
              "an unknown suite's write reached the supply")
        b.sim.vset = 13.5
        refused(c.output, True, kind="limit")
        check(b.sim.sent("OUT1") == [] and not b.sim.out, "OUT1 reached the supply")
        c.set(volts=13.0, amps=0.15)
        check(b.sim.vset == 13.0 and b.sim.iset == 0.15, "the suite's limit refused")
        check(b.client(suite=None).read()["volts_set"] == 13.0, "a read refused")


@only_linux
def test_k3_off_no_suite():
    """K3 needs a suite only where a limit is checked. An output off naming
    no suite, or a suite the configuration does not hold, turns the output
    off, read back, with no fault and no K3 refusal. An output off is still
    refused for a non-holder (K7) and under a fault (K6), with nothing
    sent."""
    for suite in (None, "nosuch"):
        with Bench() as b:
            b.start()
            b.client(suite="gi").run_start(12.0, 0.1)
            r = b.client(suite=suite).output(False)
            check(r["read_back"]["on"] is False and not b.sim.out,
                  "an off naming suite %r left the output on" % (suite,))
            check(b.svc.fault is None, "an off with suite %r latched: %s"
                  % (suite, b.svc.fault))
            check(not [e for e in b.log_entries() if e.get("rule") == "K3-suite"],
                  "an off refused for its suite")
    with Bench() as b:
        b.start()
        b.client().run_start(12.0, 0.1)
        n = len(b.sim.sent("OUT0"))
        refused(b.client(CI, ME, suite=None).output, False, kind="holder")
        check(len(b.sim.sent("OUT0")) == n and b.sim.out,
              "a non-holder's off reached the supply")
        b.sim.vset_offset = 0.5
        refused(b.client().set, volts=11.0, kind="fault")
        b.sim.vset_offset = 0.0
        n = len(b.sim.commands)
        refused(b.client(suite=None).output, False, kind="fault")
        check(not [x for _, x in b.sim.commands[n:] if not x.endswith("?")],
              "an off under a fault reached the supply")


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
def test_k5_no_poll():
    """K5: the service does not read the supply between requests. With the
    output on and no request for 0.5 s, nothing is sent; an over-voltage
    that appears then is found at the next write, not before."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(10.0, 0.1)
        n = len(b.sim.commands)
        time.sleep(0.5)
        polled = [x for _, x in b.sim.commands[n:]]
        check(polled == [], "the service read the supply between requests: %s" % polled)
        b.sim.vout_extra = 3.0
        time.sleep(0.3)
        check(b.svc.fault is None and b.sim.out, "a trip with no write: %s" % b.svc.fault)
        refused(c.set, amps=0.1, kind="fault")
        _tripped(b, "over-voltage")


@only_linux
def test_k5_check():
    """K5 at each write: a measured voltage above the commanded one plus the
    tolerance trips, and so does one above the absolute limit though within
    the tolerance; one within both does not. Measurements are logged with
    their time."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(10.0, 0.1)
        b.sim.vout_extra = 0.3
        c.set(amps=0.1)
        check(b.svc.fault is None, "within tolerance tripped: %s" % b.svc.fault)
        b.sim.vout_extra = 3.0
        refused(c.set, amps=0.1, kind="fault")
        _tripped(b, "over-voltage")
        check(b.svc.fault["detail"]["measured"] == 13.0, b.svc.fault)
        m = [e for e in b.log_entries() if e["kind"] == "measure"]
        check(m and all("ts" in e and "." in e["ts"] for e in m), "measurements")
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(14.4, 0.1)
        b.sim.vout_extra = 0.3
        refused(c.set, amps=0.1, kind="fault")
        _tripped(b, "over-voltage")


@only_linux
def test_k5_step_down():
    """K5 at a step down: the output falls over 1 s, so just after a step
    from 12 V to 10 V it still measures near 12 V. The check uses the higher
    of the setpoints before and after the write, so this is not a fault;
    the next write, once it has fallen, checks against 10 V. A step up to
    12 V is checked against 12 V."""
    sim = FakeKA3005P()
    sim.fall_s = 1.0
    with Bench(sim) as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        c.set(volts=10.0)
        check(b.svc.fault is None, "the fall after a step down tripped: %s" % b.svc.fault)
        time.sleep(1.1)
        c.set(amps=0.1)
        check(b.svc.fault is None and b.sim.out, "after the fall: %s" % b.svc.fault)
        c.set(volts=12.0)
        check(b.svc.fault is None and b.sim.out, "a step up to 12 V tripped: %s"
              % b.svc.fault)
        c.set(volts=10.0)
        time.sleep(1.1)
        b.sim.vout_extra = 0.8
        refused(c.set, amps=0.1, kind="fault")
        _tripped(b, "over-voltage")


@only_linux
def test_k5_unreadable():
    """K5: a garbled or missing measurement at a write trips as K4 does."""
    for knob in ("garble", "garble_ascii", "mute"):
        with Bench() as b:
            b.start()
            c = b.client()
            c.run_start(12.0, 0.1)
            getattr(b.sim, knob).add("VOUT1?")
            refused(c.set, amps=0.1, kind="fault")
            _tripped(b, "measure")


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
def test_k6_off_retry():
    """K6: when a fault latches and the output does not read back off, the
    off command is sent again and read back, each attempt logged, until it
    reads off. Here the supply ignores the first three OUT0s."""
    with Bench() as b:
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        SVC.OFF_RETRY_S = 0.05
        b.sim.off_fails = 3
        b.sim.vset_offset = 0.5
        n = len(b.sim.sent("OUT0"))
        refused(c.set, volts=11.0, kind="fault")
        check(b.svc.fault["off_read_back"] is False, "the first off read back off")
        wait_for(lambda: not b.sim.out, "the output off after the retries", 5)
        wait_for(lambda: b.svc.fault["off_read_back"] is True, "the fault's off", 2)
        tries = [e for e in b.log_entries() if e["kind"] == "off-retry"]
        check([e["off"] for e in tries] == [False, False, True]
              and [e["attempt"] for e in tries] == [1, 2, 3],
              "the attempts logged: %s" % tries)
        check(len(b.sim.sent("OUT0")) - n == 4, "OUT0 sent %d times, not 4"
              % (len(b.sim.sent("OUT0")) - n))
        check(b.sim.sent("OUT1").count("OUT1") == 1, "OUT1 sent again")


@only_linux
def test_k6_stop():
    """K6 at a stop (user, 2026-11-28): the service always sends the off
    command once more and reads it back, and logs the result: with the
    output on, with a fault latched and the output already off, and while
    the off retry runs. The retry ends at the stop, logged, before that
    last off."""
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
        SVC.OFF_RETRY_S = 0.05
        b.sim.off_fails = 10 ** 6
        b.sim.vset_offset = 0.5
        refused(c.set, volts=11.0, kind="fault")
        wait_for(lambda: any(e["kind"] == "off-retry" for e in b.log_entries()),
                 "the off retry", 2)
        b.stop_service()
        kinds = [e["kind"] for e in b.log_entries()]
        check("off-retry-stopped" in kinds and "stop-off" in kinds
              and kinds.index("off-retry-stopped") < kinds.index("stop-off"),
              "the retry's end and the stop's off: %s" % kinds[-6:])
        so = [e for e in b.log_entries() if e["kind"] == "stop-off"]
        check(so[0]["off"] is False, "an off that did not take logged as off: %s" % so)
        n = len(b.sim.sent("OUT0"))
        time.sleep(0.3)
        check(len(b.sim.sent("OUT0")) == n, "OUT0 still sent after the stop")


@only_linux
def test_k5_watch_error():
    """K5 (user, 2026-11-28): an error in the service's own bench-log check
    (K8a) that is not one of K8a's cases, while the output is on, turns it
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
        wait_for(lambda: b.svc.fault is not None, "the watch's trip", 2)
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
        n = len(b.sim.commands)
        r = c.run_start(12.0, 0.15)
        check(abs(r["volts_out"] - 12.0) <= 0.2, "not settled: %s" % r)
        seq = [x for _, x in b.sim.commands[n:]]
        writes = [x for x in seq if not x.endswith("?")]
        check(writes == ["OUT0", "VSET1:12.00", "ISET1:0.150", "OUT1"],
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
        check(writes == ["OUT0", "VSET1:13.00", "ISET1:0.150", "OUT1"],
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
CL.Supply(sys.argv[2], os.getpid(), "full", socket_path=sys.argv[4]).run_start(12.0, 0.1)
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
        finally:
            p.kill()
            p.wait()
        BL.write(b.log, {"event": "clear", "who": CI, "reason": "supply test"})
        wait_for(lambda: not b.sim.out, "the output off after a clear")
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
    ("a line that does not replay",
     lambda b: _bad_line(b, json.dumps({"event": "bogus", "who": CI,
                                        "ts": "2026-11-28T00:00:00.000-08:00"})),
     "breaks the rules", _recreate),
)


@only_linux
def test_k8a_unreadable():
    """K8a's cases (user, 2026-11-28), one at a time, with the output on:
    the file missing, reading it fails, a line that does not parse, and a
    line that does not replay. Each turns the output off, read back, with
    no latched fault and the cause logged; writes are refused until the log
    replays again."""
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


@only_linux
def test_k8b_protection():
    """K8b (user, 2026-11-28, option (a)): the user sets the supply's own
    protection by hand, and the service never sets it. Through a whole
    session (the start, a run's start, a step, a case's cycle, a fault, the
    stop, and a start that finds the output on), no OVP or OCP command
    reaches the supply. The client has no call for it, and a protection
    request is refused."""
    with Bench() as b:
        b.sim.out = True
        b.sim.on_at = time.monotonic()
        b.start()
        c = b.client()
        c.run_start(12.0, 0.1)
        c.step(11.0)
        c.case_cycle(12.0, 0.1)
        refused(c.call, "protection", which="ovp", on=True, kind="request")
        check(not hasattr(c, "protection"), "the client has a protection call")
        b.sim.vset_offset = 0.5
        refused(c.set, volts=11.0, kind="fault")
        b.stop_service()
        check(b.sim.sent("OVP") == [] and b.sim.sent("OCP") == [],
              "a protection command was sent: %s" % b.sim.commands)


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
        check(os.path.dirname(path) == b.cfg["journals"]
              and os.path.basename(path) == "tester-gen-inhibit_pid%d_hand.jsonl" % ME,
              "journal path %s" % path)
        jn = entries(path)
        kinds = {e["kind"] for e in jn}
        check({"command", "readback", "measure"} <= kinds, "journal kinds %s" % kinds)
        check(all(e["holder"] == {"who": GI, "pid": ME, "run": None} for e in jn),
              "an entry of another holder")
        cmds = [e["command"] for e in jn if e["kind"] == "command"]
        check(cmds[:4] == ["OUT0", "VSET1:12.00", "ISET1:0.100", "OUT1"], cmds)
        log_cmds = [e["command"] for e in b.log_entries() if e["kind"] == "command"]
        check(log_cmds[:4] == cmds[:4], "the log's commands %s" % log_cmds[:4])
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
    """The configuration holding both tiers of limits (K3) must be owned by
    root and writable by nobody else; a malformed one refuses: a suite
    above the absolute limits, a missing suites, and the keys removed on
    2026-11-28 (poll_s, K5's poll; settle_timeout_s, K8's timeout, now
    fixed; protection and protection_bits, K8b's read-back, gone)."""
    d = os.path.join(SCRATCH, "config")
    os.makedirs(d, exist_ok=True)
    good = {"device": dict(SUPPLY_IDS, interface=0), "idn_prefix": "KORAD",
            "absolute": {"volts": 14.5, "amps": 0.2}, "suites": dict(SUITES),
            "socket": "s", "log": "l", "journals": "j", "bench_log": "b",
            "lock_poll_s": 1, "over_tolerance_v": 0.5, "settle_tolerance_v": 0.2}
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
    SVC.load_config(p, require_root=False)
    for bad in ({"absolute": {"volts": 14.5}}, {"lock_poll_s": 0}, {"extra": 1},
                {"poll_s": 0.5}, {"settle_timeout_s": 3},
                {"protection": {"ovp": False, "ocp": False}},
                {"protection_bits": {"ovp": None, "ocp": None}},
                {"suites": {"gi": {"volts": 20.0, "amps": 0.1}}},
                {"suites": {"gi": {"volts": 12.0, "amps": 0.3}}},
                {"suites": None}):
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


TESTS = [test_driver, test_k2_exclusive, test_k2_found_and_confirmed,
         test_k1_protocol, test_k3_absolute, test_k3_suite, test_k3_off_no_suite,
         test_k4_send_failed, test_k4_readback, test_k4_output_on, test_k5_no_poll, test_k5_check, test_k5_step_down,
         test_k5_unreadable, test_k6_latched, test_k6_off_retry, test_k6_stop,
         test_k5_watch_error, test_k7_holder,
         test_k7_claim, test_k8_sequence, test_k8_not_settled, test_k8a_off,
         test_k8a_unreadable, test_k8b_protection, test_k9_journal,
         test_k9_unwritable, test_config]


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
        ("a protection write in the driver",
         _edit(KA, "    def output_on(self, status=None):",
               "    def protection(self, which, on):\n"
               "        self.send(\"%s%d\" % (which.upper(), int(on)))\n\n"
               "    def output_on(self, status=None):")),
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
        ("the output left on at start",
         _edit(SVC, 'self.turn_off("the output was on when the service started")', "pass")),
    ],
    "test_k1_protocol": [
        ("any protocol",
         _edit(SVC, 'if req.get("v") != PROTOCOL:', "if False:")),
    ],
    "test_k3_absolute": [
        ("the suite's limit over the absolute",
         _edit(SVC, "lim = min(a[key], s[key])", "lim = s[key]")),
        ("a negative setpoint accepted",
         _edit(SVC, "if not -EPS <= value <= lim + EPS:", "if not value <= lim + EPS:")),
        ("output on without the setpoint check",
         _edit(SVC, 'self._check_limits(volts, amps, holder=h, suite=suite,\n'
               '                               what="output on at the setpoints read back")',
               "pass")),
        ("a refusal not logged",
         _edit(SVC, 'self.record("refused", holder=holder, rule="K3", what=what, suite=suite,',
               'False and self.record("refused", holder=holder, rule="K3", what=what, suite=suite,')),
    ],
    "test_k3_suite": [
        ("the suite tier ignored",
         _edit(SVC, "lim = min(a[key], s[key])", "lim = a[key]")),
        ("an unknown suite given the absolute limits",
         _edit(SVC, 'lim = self.cfg["suites"].get(suite) if isinstance(suite, str) else None',
               'lim = self.cfg["suites"].get(suite, self.cfg["absolute"]) '
               'if isinstance(suite, str) else self.cfg["absolute"]')),
        ("an unknown suite not logged",
         _edit(SVC, 'self.record("refused", holder=h, rule="K3-suite", suite=suite,',
               'False and self.record("refused", holder=h, rule="K3-suite", suite=suite,')),
        ("the client sends no suite",
         _edit(CL, '            req["suite"] = self.suite\n', '            pass\n')),
    ],
    "test_k3_off_no_suite": [
        ("an off needs a suite",
         _edit(SVC, "            h = self.require_holder(req, peer)\n",
               "            h = self.require_holder(req, peer)\n"
               "            self.suite_limits(suite, h)\n")),
        ("a non-holder's off accepted",
         _edit(SVC, "            h = self.require_holder(req, peer)\n",
               "            h = self.require_holder(req, peer) if req.get(\"on\") "
               "is not False else {\"who\": role, \"pid\": pid, \"run\": None}\n")),
        ("an off under a fault accepted",
         _edit(SVC, "            if self.fault is not None:\n"
               "                self.record(\"refused\", rule=\"K6\"",
               "            if self.fault is not None and req.get(\"on\") is not False:\n"
               "                self.record(\"refused\", rule=\"K6\"")),
    ],
    "test_k4_send_failed": [
        ("a failed send not tripped",
         _edit(SVC, '            self.trip("send", what=what, error=str(e))\n'
               '            raise Refused("fault", "%s could not be sent: %s" % (what, e))',
               "            raise")),
        ("VSET1 sent unguarded",
         _edit(SVC, 'self.write("VSET1:%05.2f" % volts, sup.set_voltage, volts)',
               'self.send("VSET1:%05.2f" % volts, sup.set_voltage, volts)')),
        ("ISET1 sent unguarded",
         _edit(SVC, 'self.write("ISET1:%.3f" % amps, sup.set_current, amps)',
               'self.send("ISET1:%.3f" % amps, sup.set_current, amps)')),
        ("the output write sent unguarded",
         _edit(SVC, '        self.write("OUT1" if on else "OUT0", sup.output, on,\n'
               '                   holder=holder_key(h) if on else None)',
               '        self.send("OUT1" if on else "OUT0", sup.output, on)')),
    ],
    "test_k4_readback": [
        ("the read-back tolerance 1 V",
         _edit(SVC, "V_RES = 0.010 ", "V_RES = 1.000 ")),
        ("the output not read back",
         _edit(SVC, "if sup.output_on(st) != on:", "if False:")),
        ("a garbled ISET1? accepted",
         _edit(SVC, '            self.trip("readback", what="ISET1?", want=amps, error=str(e))\n'
               '            raise Refused("fault", "ISET1? read-back failed: %s" % e)',
               "            got = amps")),
        ("a trip leaves the output on",
         _edit(SVC, '            self.send("OUT0", self.supply.output, False)\n'
               '            return not', '            return not')),
    ],
    "test_k4_output_on": [
        ("the output's state not checked",
         _edit(SVC, "if sup.output_on(st) and self.on_by != holder_key(h):", "if False:")),
        ("any holder's output accepted",
         _edit(SVC, "if sup.output_on(st) and self.on_by != holder_key(h):",
               "if sup.output_on(st) and self.on_by is None and False:")),
    ],
    "test_k5_no_poll": [
        ("the watch reads the output",
         _edit(SVC, "                with self.mu:\n                    self.check_lock()\n",
               "                with self.mu:\n                    self.check_lock()\n"
               "                    self.ask(\"VOUT1?\", self.supply.voltage_out, "
               "kind=\"measure\")\n")),
        ("no measurement at a write",
         _edit(SVC, '            vo = self.ask("VOUT1?", sup.voltage_out, kind="measure")',
               "            vo = 0.0")),
    ],
    "test_k5_check": [
        ("no commanded-voltage check",
         _edit(SVC, "if vo > over + EPS or vo > a + EPS:", "if vo > a + EPS:")),
        ("no absolute check",
         _edit(SVC, "if vo > over + EPS or vo > a + EPS:", "if vo > over + EPS:")),
    ],
    "test_k5_step_down": [
        ("the new setpoint alone",
         _edit(SVC, 'set_v = [v for v in (volts_before, self.commanded["volts"]) '
               'if v is not None]', 'set_v = [self.commanded["volts"]]')),
        ("the old setpoint alone",
         _edit(SVC, 'set_v = [v for v in (volts_before, self.commanded["volts"]) '
               'if v is not None]', 'set_v = [volts_before or 0.0]')),
    ],
    "test_k5_unreadable": [
        ("a failed measurement ignored",
         _edit(SVC, '            self.trip("measure", what="VOUT1? after %s" % what, '
               'error=str(e))\n            raise Refused("fault", "VOUT1? after %s could '
               'not be read: %s" % (what, e))', "            vo = 0.0")),
    ],
    "test_k6_latched": [
        ("a fault not checked on writes",
         _edit(SVC, "            if self.fault is not None:\n"
               "                self.record(\"refused\", rule=\"K6\"",
               "            if False:\n                self.record(\"refused\", rule=\"K6\"")),
        ("a fault not recorded",
         _edit(SVC, 'self.record("fault", holder=holder, fault=self.fault)', "pass")),
    ],
    "test_k6_off_retry": [
        ("no off retry",
         _edit(SVC, "        if not off:\n            self._start_off_retry()",
               "        if False:\n            self._start_off_retry()")),
        ("the retry gives up after one attempt",
         _edit(SVC, '                self.record("off-retry", attempt=n, off=off, **detail)\n',
               '                self.record("off-retry", attempt=n, off=off, **detail)\n'
               '                return\n')),
        ("the attempts not logged",
         _edit(SVC, 'self.record("off-retry", attempt=n, off=off, **detail)', "pass")),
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
        ("the retry runs on after a stop",
         _edit(SVC, "        while not self.stopping.wait(OFF_RETRY_S):",
               "        while not threading.Event().wait(OFF_RETRY_S):")),
    ],
    "test_k5_watch_error": [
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
         _edit(SVC, 'if kind in ("request", "withdraw"):',
               'if kind in ("request", "withdraw", "release"):')),
        ("a clear keeps it on",
         _edit(SVC, 'if kind in ("request", "withdraw"):',
               'if kind in ("request", "withdraw", "clear"):')),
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
             ("a line that does not replay", '"breaks the rules" in str(e)'))],
    "test_k8b_protection": [
        ("an OVP command at the start",
         _edit(SVC, "        self.supply, self.port, self.idn = sup, found, idn\n",
               "        self.supply, self.port, self.idn = sup, found, idn\n"
               "        sup.send(\"OVP0\")\n")),
        ("an OCP command before OUT1",
         _edit(SVC, '            self.commanded = {"volts": volts, "amps": amps}\n',
               '            self.commanded = {"volts": volts, "amps": amps}\n'
               '            sup.send("OCP1")\n')),
        ("an OVP command at a fault",
         _edit(SVC, '        off = self._off_once(detail)\n        self.fault = {',
               '        self.supply.send("OVP1")\n'
               '        off = self._off_once(detail)\n        self.fault = {')),
        ("a protection call in the client",
         _edit(CL, "    # ---- K8", "    def protection(self, which, on):\n"
               "        return self.call(\"protection\", which=which, on=on)\n\n    # ---- K8")),
    ],
    "test_k9_journal": [
        ("no journal",
         _edit(SVC, "            if key:\n                path = os.path.join(self.cfg[\"journals\"]",
               "            if False:\n                path = os.path.join(self.cfg[\"journals\"]")),
        ("the copy restarts at 0",
         _edit(CL, "            src.seek(offset)\n", "            src.seek(0)\n")),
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
         _edit(SVC, "        if off:\n            self.on_by = None\n        elif self.fault is None:",
               "        if False:\n            self.on_by = None\n        elif self.fault is None:")),
        ("the output not turned off",
         _edit(SVC, "            self.supply.output(False)\n"
               "            off = not self.supply.output_on(self.supply.status())",
               "            off = not self.supply.output_on(self.supply.status())")),
    ],
    "test_config": [
        ("not root-owned accepted",
         _edit(SVC, "if require_root and (st.st_uid != 0 or st.st_mode & 0o022):",
               "if False:")),
        ("unknown keys accepted",
         _edit(SVC, "    if missing or extra:\n", "    if missing:\n")),
        ("a suite above the absolute accepted",
         _edit(SVC, '_limits(lim, "suites[%s]" % name, a["volts"], a["amps"])',
               '_limits(lim, "suites[%s]" % name, 30, 5)')),
        ("the protection keys accepted",
         _edit(SVC, 'OPTIONAL = ("socket_mode",)',
               'OPTIONAL = ("socket_mode", "protection", "protection_bits")')),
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
