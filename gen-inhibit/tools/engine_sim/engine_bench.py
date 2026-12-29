#!/usr/bin/env python3
"""The generator set on two virtual segments, in real time, with a bridge between them:

    the VCM  <-- segment "vcm" -->  the bridge  <-- segment "gene" -->  the inverter, the engine
        \\_____________________ the throttle wire _____________________________/

    python3.13 -B gen-inhibit/tools/engine_sim/engine_bench.py --drive random --seconds 60

Gen-inhibit tester, 2026-12-28 (user, 2026-12-28, Q141). The models are shared/models' at
gen-inhibit's pin (MODELS.md, "The generator set"). They run in this process, on the host's
time. The bridge is a process of its own and reaches them through the two segments only.
The throttle wire is no CAN signal, so it does not go through the bridge. The segments are
opened through gi_vbus: TTL 0, and read back.

TWO PARTS ARE EXCHANGEABLE:

Bridge   what sits between the two segments. Wire forwards every frame; OldScript is the
         user's old script. Another one gives args(), the command line of its process after
         the two addresses. arm() and disarm() write a line to its stdin.
Drive    what the ECM and the driver do: at(t, bench) gives the inputs to set at t seconds.
         fueling, extra_fuel, four_cylinders and ecm_shift_nm are the engine's,
         load_throttle_pct and load_ref_rpm the VCM's.
           Measured   columns of a log
           Steps      a list of sudden changes
           Random     random changes, from a seed
           Worst      always against a controller that holds a speed: the most torque while
                      the engine is over it, and the least while it is under it

THE FUEL. At a closed throttle the ECM has two states, normal and extra fuel (engine.md, "The
extra fuel"), and the engine brakes less in the second. The state has no default: GenSet, Worst
and the command line each ask for it. A run for a worst case is two runs, one in each state.
Random draws the state with the rest.

THE SHIFT. shift_range() has the ranges of ecm_shift_nm that engine.md gives for a harness that
knows the state. They hold only while the generator drives the engine at a throttle reading of
0. Between fueled and cut off the lower end goes in proportion.

TIME. One pass moves the models by the host's time since the last pass, MAX_GAP_S at most. Time
over that is lost to the models, and Bench.lost_s counts it: a run that lost time was not
scheduled, and its result does not count. Bench.delays holds how long each 0x051 took
through the bridge.
"""
import argparse
import os
import random
import select
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
for _p in (os.path.join(TOOLS, "bench"), TOOLS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import can                                                  # noqa: E402
import gi_core_pin                                          # noqa: E402
import gi_vbus                                              # noqa: E402
from bridge_proc import address, virtual_port               # noqa: E402
VO = gi_vbus.vbus_open()                                    # first: it takes the pinned shared/bench
try:
    gi_core_pin.use_models()
except gi_core_pin.Refused as e:
    raise SystemExit("engine_bench: %s" % e)
from vtrux_bench.run import vbus                            # noqa: E402
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.genset import GenSet                      # noqa: E402

BRIDGE = os.path.join(HERE, "bridge_proc.py")
VCM_AT, GENE_AT = ("239.0.2.20", 43230), ("239.0.2.21", 43231)
CMD = 0x051
PROBE = 0x7E5                   # no model and no script reads it
MAX_GAP_S = 0.050
MAX_WAIT_S = 0.002              # the longest wait between two passes
QUIET_S = 0.3
READY_S = 20.0
# engine.md, "Signals": ecm_shift_nm with the fuel on, by extra_fuel, and with it cut off
SHIFT_NM, CUT_SHIFT_NM = {False: (-10.0, 10.0), True: (-17.0, 16.0)}, -3.0
ENGINE_INPUTS = ("fueling", "extra_fuel", "four_cylinders", "ecm_shift_nm")
VCM_INPUTS = ("load_throttle_pct", "load_ref_rpm")


class BenchError(Exception):
    """The bench could not run. It is not a result."""


# ---- the bridges -----------------------------------------------------------

class Bridge(object):
    """What sits between the two segments, as its own process."""

    def __init__(self):
        self.proc, self.log, self.armed = None, None, False

    def args(self):
        raise NotImplementedError

    def start(self, vcm, gene):
        self.log = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            [sys.executable, "-B", "-u", BRIDGE, "--vcm", "%s:%d" % vcm, "--gene", "%s:%d" % gene] + self.args(),
            stdin=subprocess.PIPE, stdout=self.log, stderr=subprocess.STDOUT)

    def _enter(self):
        self.proc.stdin.write(b"\n")
        self.proc.stdin.flush()

    def arm(self):
        if not self.armed:
            self._enter()
        self.armed = True

    def disarm(self):
        if self.armed:
            self._enter()
        self.armed = False

    def said(self, last=2000):
        """The end of what the process printed."""
        size = os.fstat(self.log.fileno()).st_size
        return os.pread(self.log.fileno(), last, max(0, size - last)).decode("utf-8", "replace")

    def stop(self):
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.log.close()


class Wire(Bridge):
    def args(self):
        return ["--wire"]


class OldScript(Bridge):
    """edge, cap: the script's band edge and its cap, raw, as they were on the truck"""

    def __init__(self, path, sha256, edge, cap):
        super().__init__()
        self._args = ["--old-script", path, "--sha256", sha256, "--edge", str(edge), "--cap", str(cap)]

    def args(self):
        return self._args


# ---- the drives ------------------------------------------------------------

def shift_range(fueling, extra_fuel):
    """(least, most) ecm_shift_nm. With the fuel cut off, one above 0 does nothing"""
    least, most = SHIFT_NM[extra_fuel]
    return fueling * least + (1 - fueling) * CUT_SHIFT_NM, most


class Measured(object):
    """columns: {input: values}, one value each `every` seconds. The last ones stay."""

    def __init__(self, columns, every=0.01):
        self.columns, self.every = columns, every
        self.rows = min(len(v) for v in columns.values())

    def row(self, t):
        return max(0, min(self.rows - 1, int(t / self.every + 1e-6)))

    def at(self, t, _bench):
        i = self.row(t)
        return {k: v[i] for k, v in self.columns.items()}


class Steps(object):
    """steps: [(t, {input: value})], in order of time"""

    def __init__(self, steps):
        self.steps = list(steps)

    def at(self, t, _bench):
        out = {}
        while self.steps and self.steps[0][0] <= t:
            out.update(self.steps.pop(0)[1])
        return out


class Random(object):
    """Every `dwell` seconds, a time between the two, the ECM does something else: fueled, cut
    off or between, with extra fuel or not, on six or four cylinders, with any shift of its own"""

    def __init__(self, seed, dwell=(0.1, 3.0)):
        self.random, self.dwell, self.next_t = random.Random(seed), dwell, 0.0

    def at(self, t, _bench):
        if t < self.next_t:
            return {}
        r = self.random
        self.next_t = t + r.uniform(*self.dwell)
        fueling, extra = r.choice((0.0, 1.0, r.random())), r.random() < 0.5
        return dict(fueling=fueling, extra_fuel=extra, four_cylinders=r.random() < 0.5, ecm_shift_nm=r.uniform(*shift_range(fueling, extra)))


class Worst(object):
    """Against a controller that holds `rpm`, with the ECM in one state all the time"""

    def __init__(self, rpm, extra_fuel):
        self.rpm, self.extra = rpm, bool(extra_fuel)

    def at(self, _t, bench):
        if bench.gs.engine.rpm >= self.rpm:
            return dict(fueling=1.0, extra_fuel=self.extra, four_cylinders=True, ecm_shift_nm=shift_range(1.0, self.extra)[1])
        return dict(fueling=0.0, extra_fuel=self.extra, four_cylinders=False, ecm_shift_nm=shift_range(0.0, self.extra)[0])


# ---- the bench -------------------------------------------------------------

def raw_torque(data):
    return data[1] | data[2] << 8


class Bench(object):
    """gs: a GenSet, whose clock the bench moves. Use it in a `with` block.

    sent, heard   the last raw torque the VCM sent, and the last the inverter got"""

    def __init__(self, gs, bridge, vcm_at=VCM_AT, gene_at=GENE_AT):
        self.gs, self.bridge = gs, bridge
        self.at = {"vcm": vcm_at, "gene": gene_at}
        self.bus = {}
        self.sent = self.heard = None
        self.lost_s, self.delays, self._out = 0.0, [], {}
        self._last = None

    def __enter__(self):
        VO.assert_segments_isolated(self.at)
        taken = vbus.bound([p for _g, p in self.at.values()])
        if taken:
            raise BenchError("another process has a port of these: %s" % (self.at,))
        try:
            for name, (group, port) in self.at.items():
                self.bus[name] = virtual_port(group, port)
            end = time.monotonic() + QUIET_S
            while time.monotonic() < end:
                if self._wait(end - time.monotonic()) and any(self._read(n) for n in self.bus):
                    raise BenchError("the segments are not quiet: %s" % (self.at,))
            self.bridge.start(self.at["vcm"], self.at["gene"])
            self._ready()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_exc):
        self.bridge.stop()
        for bus in self.bus.values():
            bus.shutdown()
        self.bus = {}

    def _wait(self, seconds):
        return select.select([b.fileno() for b in self.bus.values()], [], [], max(0.0, seconds))[0]

    def _read(self, name):
        out = []
        while True:
            m = self.bus[name].recv(timeout=0.0)
            if m is None:
                return out
            out.append(m)

    def _send(self, name, frame):
        self.bus[name].send(can.Message(arbitration_id=frame.arb_id, is_extended_id=frame.ext, data=frame.data, dlc=len(frame.data)))

    def _ready(self):
        """Waits until a frame goes through the bridge in both ways"""
        probe, through, end = Frame(0.0, PROBE, bytes(1)), set(), time.monotonic() + READY_S
        while len(through) < 2:
            if self.bridge.proc.poll() is not None or time.monotonic() > end:
                raise BenchError("the bridge does not forward: %s" % self.bridge.said())
            for name in self.bus:
                self._send(name, probe)
            time.sleep(0.05)
            through |= {n for n in self.bus if any(m.arbitration_id == PROBE for m in self._read(n))}
        time.sleep(0.05)
        for name in self.bus:
            self._read(name)

    def _hear(self, name, model):
        for m in self._read(name):
            data = bytes(m.data)
            if name == "gene" and m.arbitration_id == CMD:
                self.heard = raw_torque(data)
                t = self._out.pop(data[5] & 15, None)
                if t is not None:
                    self.delays.append(time.perf_counter() - t)
            model.ports["pt"].deliver(Frame(self.gs.clock.now(), m.arbitration_id, data, m.is_extended_id, "bus"))

    def _emit(self, name, model):
        model.step()
        model.emit()
        for f in model.ports["pt"].drain():
            if name == "vcm" and f.arb_id == CMD:
                self.sent = raw_torque(f.data)
                self._out[f.data[5] & 15] = time.perf_counter()
            self._send(name, f)

    def one_pass(self, drive, t0=0.0):
        """One pass of the models, in GenSet's order, `drive` counting from t0. -> the clock's time"""
        if self.bridge.proc.poll() is not None:
            raise BenchError("the bridge ended by itself: %s" % self.bridge.said())
        gs, now = self.gs, time.perf_counter()
        gap = 0.0 if self._last is None else now - self._last
        self._last = now
        self.lost_s += max(0.0, gap - MAX_GAP_S)
        t = gs.clock.advance(min(gap, MAX_GAP_S))
        for name, value in drive.at(t - t0, self).items():
            if name not in ENGINE_INPUTS + VCM_INPUTS:
                raise BenchError("a drive has no input %r" % name)
            (gs.engine if name in ENGINE_INPUTS else gs.vcm).set_input(name, value)
        self._hear("vcm", gs.vcm)
        self._hear("gene", gs.gene)
        self._emit("vcm", gs.vcm)
        self._emit("gene", gs.gene)
        gs.engine.step()
        return t

    def rest(self):
        """Until a frame comes or the next one is due"""
        due = [x for x in (self.gs.vcm.next_due(), self.gs.gene.next_due()) if x is not None]
        self._wait(min([MAX_WAIT_S] + [x - self.gs.clock.now() for x in due]))

    def run(self, seconds, drive, each=None):
        """each(t) after every pass; a true answer ends the run. -> the time it ran"""
        t0 = t = self.gs.clock.now()
        while t - t0 < seconds:
            t = self.one_pass(drive, t0)
            if each and each(t - t0):
                break
            self.rest()
        return t - t0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--drive", choices=("none", "random", "worst"), default="none")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--rpm", type=float, default=1800, help="of --drive worst")
    ap.add_argument("--fuel", choices=("normal", "extra"), help="the ECM's state at a closed throttle; --drive random draws it, the others need it")
    ap.add_argument("--seconds", type=float, default=20)
    ap.add_argument("--vcm", type=address, default=VCM_AT, metavar="GROUP:PORT")
    ap.add_argument("--gene", type=address, default=GENE_AT, metavar="GROUP:PORT")
    a = ap.parse_args()
    if (a.fuel is None) != (a.drive == "random"):
        ap.error("--drive random draws the fuel's state" if a.fuel else "--drive %s needs --fuel normal or --fuel extra" % a.drive)
    extra = a.fuel == "extra"
    drive = {"none": lambda: Steps([]), "random": lambda: Random(a.seed), "worst": lambda: Worst(a.rpm, extra)}[a.drive]()
    gs, said = GenSet(Clock(), gen_command=dict(start_at=0.5), extra_fuel=extra), [0.0]

    def each(t):
        if t >= said[0]:
            said[0] += 0.5
            print("%6.1f s  %-4s %5.0f rpm  VCM %+5d  inverter got %+5d  fueling %.2f" % (
                t, gs.vcm.gen_command.stage, gs.engine.rpm, (b.sent or 32768) - 32768, (b.heard or 32768) - 32768, gs.engine.fuel))
    try:
        with Bench(gs, Wire(), a.vcm, a.gene) as b:
            b.run(a.seconds, drive, each)
    except BenchError as e:
        raise SystemExit("engine_bench: %s" % e)
    print("lost %.3f s; the bridge took %.2f ms (longest of %d frames)" % (b.lost_s, 1e3 * max(b.delays), len(b.delays)))


if __name__ == "__main__":
    main()
