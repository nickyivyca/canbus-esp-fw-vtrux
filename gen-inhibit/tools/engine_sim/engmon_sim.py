#!/usr/bin/env python3
"""The engine monitor module's real code against the models, on virtual time
(gen-inhibit/engine-monitor/SPEC.md M9.1). engmon_check.py has the cases and the verdicts.

Gen-inhibit tester, 2026-12-29.

    the VCM --- 0x051 ---+---------------> the inverter --- the engine
                         |                    ^    |
                         v                    |    | 0x054, 0x471
                    the module --- its 0x051 -+    |
                         ^-------------------------+

The module does not sit between two buses. It hears the VCM's 0x051 and answers it, and the
inverter gets both frames. The inverter's model takes only a frame whose counter is one up from
the last one it took (gene.md, `counter`). So it takes the VCM's frame, then each answer, and
no more of the VCM's frames until the answers stop.

Module   gi_engmon.c with engmon_host.c, compiled for the host into scratch/, with the
         simulation's switches (-D) if asked.
Sim      the models, the module, and the frames that no model sends: 0x5A2 (the truck's speed),
         0x592 (the key), 0x63A and 0x63C (the monitors). One pass is 10 ms.
Watch    the rules of M3, M5.3 and M6 that hold for every answer, judged at every pass of
         every run. The figures are the spec's, written out here and not taken from the
         module's header.

THREE WAYS TO DISTURB A RUN:
  block   a set of IDs that the module does not hear. The VCM's 0x051 is then gone from the
          bus, for the inverter too.
  every   {ID: n}: the module hears it n passes after the last one, and not before
  force   {name: value}: a value in place of the real one, in the frames that the module
          hears. The names are FORCE's. A value may be a function of the Sim. b0, ref and
          torque change the VCM's own frame, for the inverter too.

With models=False there is no engine: the frames carry the values of STILL, and force changes
them. That is for the limits of a start and for the 2 hours.
"""
import ctypes
import hashlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
GI = os.path.dirname(TOOLS)
for _p in (os.path.join(TOOLS, "bench"), TOOLS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import gi_core_pin                                          # noqa: E402
import gi_vbus                                              # noqa: E402
gi_vbus.vbus_open()             # first: it takes the pinned shared/bench, before the models take theirs
try:
    gi_core_pin.use_models()
except gi_core_pin.Refused as e:
    raise SystemExit("engmon_sim: %s" % e)
from vtrux_models import Clock, Frame                       # noqa: E402
from vtrux_models.fidelity import genset_check as GC        # noqa: E402

MAIN = os.path.join(GI, "firmware", "main")
SCRATCH = os.path.join(os.path.dirname(GI), "scratch", "engmon")
PASS_S = 0.01
CMD, SPEED, TORQUE, ROAD, FAULT, KEY, SCAN, MONITORS = 0x051, 0x054, 0x471, 0x5A2, 0x617, 0x592, 0x63A, 0x63C
OFF, DRY, UNTIL = 0, 1, 2                                   # em_mode_t
ENDS = ("none", "speed old", "VCM", "road speed")           # em_end_t
OFFS = ("boot", "request", "key", "passed", "time")         # em_off_t
TRIPS = ("none", "overspeed", "band", "follow", "VCM fault", "lost 0x051", "lost 0x054", "lost 0x471", "lost 0x5A2",
         "lost 0x617", "intercept")                         # em_trip_t
ARMED, REFUSED_PASSED = 0, 1                                # em_arm_t
STUCK, NO_CAP = "EM_SIM_STUCK_AT_CAP=1", "EM_SIM_NO_CAP=1"
FORCE = ("b0", "ref", "torque", "rpm", "gen", "road", "fault", "key", "b5", "b7", "scan")
# a truck in M4.1's conditions: the values of a run with no engine
STILL = dict(b0=0x0B, ref=1000, rpm=1800.0, road=4500, fault=0xC8, key=1, b5=0, b7=0, scan=0)


class SimError(Exception):
    """The simulation could not run. It is not a result."""


# ---- the spec's figures ------------------------------------------------------

def idle_line(rpm):
    """M4: Nm"""
    return -35.3 - 5.24 * (rpm - 1000) / 1000.0


def cap(rpm, zero=2100):
    """M6.1: Nm"""
    return max(-20.0, min(50.0, (zero - rpm) / 6.0))


BRAKE, UP, DOWN = 40.0, 5.0, 10.0                           # M6.2, M5.3: Nm
COUNT = 0.125                                               # Nm on the wire


# ---- the module --------------------------------------------------------------

class _View(ctypes.Structure):
    _fields_ = [("running_us", ctypes.c_int64)] + [(n, ctypes.c_int32) for n in (
        "mode", "off_why", "trip", "ic_reason", "run_on", "wait", "last_end", "torque_mnm", "frozen", "complete")]


def build(defines=(), main=MAIN):
    """The library's path. `main` is the folder of gi_engmon.c: another one for a planted fault"""
    files = [os.path.join(HERE, "engmon_host.c")] + [os.path.join(main, n) for n in ("gi_engmon.c", "gi_engmon.h")]
    key = hashlib.sha256(repr(sorted(defines)).encode())
    for p in files:
        with open(p, "rb") as f:
            key.update(f.read())
    out = os.path.join(SCRATCH, "engmon_%s.so" % key.hexdigest()[:16])
    if not os.path.isfile(out):
        os.makedirs(SCRATCH, exist_ok=True)
        part = "%s.%d" % (out, os.getpid())
        r = subprocess.run(["gcc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-I", main, "-o", part]
                           + ["-D" + d for d in defines] + files[:2], capture_output=True, text=True)
        if r.returncode:
            raise SimError("the module does not compile: %s" % r.stderr[-800:])
        os.replace(part, out)
    return out


class Module(object):
    def __init__(self, defines=(), main=MAIN):
        self.defines = tuple(defines)
        self.lib = lib = ctypes.CDLL(build(defines, main))
        lib.eh_size.restype = ctypes.c_size_t
        lib.eh_arm.argtypes = [ctypes.c_void_p, ctypes.c_int32, ctypes.c_int64]
        lib.eh_frame.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint8, ctypes.c_char_p, ctypes.c_int64, ctypes.c_char_p]
        lib.eh_tick.argtypes = [ctypes.c_void_p, ctypes.c_int64]
        lib.eh_intercept_trip.argtypes = [ctypes.c_void_p, ctypes.c_uint8]
        for f in (lib.eh_init, lib.eh_disarm, lib.eh_look):
            f.argtypes = [ctypes.c_void_p] + ([ctypes.c_void_p] if f is lib.eh_look else [])
        # em_t holds int64: the memory is aligned for it
        self._mem = (ctypes.c_int64 * (lib.eh_size() // 8 + 1))()
        self.at, self._out = ctypes.addressof(self._mem), ctypes.create_string_buffer(6)
        lib.eh_init(self.at)

    def arm(self, mode, us):
        return self.lib.eh_arm(self.at, mode, us)

    def disarm(self):
        self.lib.eh_disarm(self.at)

    def frame(self, can_id, data, us):
        """The answer, or None"""
        return self._out.raw if self.lib.eh_frame(self.at, can_id, len(data), bytes(data), us, self._out) else None

    def tick(self, us):
        self.lib.eh_tick(self.at, us)

    def intercept_trip(self, reason):
        self.lib.eh_intercept_trip(self.at, reason)

    def look(self):
        """-> the view, as it is now"""
        v = _View()
        self.lib.eh_look(self.at, ctypes.addressof(v))
        return v


# ---- frames ------------------------------------------------------------------

def raw16(d, i):
    return d[i] | d[i + 1] << 8


def nm_of(data):
    """0x051's torque"""
    return (raw16(data, 1) - 32768) * COUNT


def le(v):
    return int(v).to_bytes(2, "little")


def cmd_frame(b0, ref, nm, counter):
    return bytes([b0]) + le(32768 + round(nm / COUNT)) + le(0x7FFF + ref) + bytes([counter])


def speed_frame(rpm):
    return le(0x7FFF + round(rpm)) + bytes(3)               # 5 bytes, as the truck sends


def gen_frame(nm):
    return le(32768 + round(nm / COUNT)) + bytes(5)


def road_frame(rpm):
    return bytes(2) + le(0x7FFF + round(rpm)) + bytes(4)    # trac_rpm: B2-B3, zero at 32767 (Q185)


def fault_frame(b7):
    return bytes(7) + bytes([b7])


# ---- the rules for every answer ------------------------------------------------

class Watch(object):
    """bad: [(s, text)] of the answers that break a rule"""

    def __init__(self, zero=2100, limits=True, steps=True):
        # limits False: the build has no cap. steps False: its controller asks for all at once
        self.zero, self.limits, self.steps = zero, limits, steps
        self.bad, self.answers, self.last = [], 0, None

    def answer(self, t, rx, tx, rpm, allowed):
        """rx: the VCM's frame; tx: the answer; rpm: the last speed that the module heard"""
        self.answers += 1
        nm, vcm = nm_of(tx), nm_of(rx)
        was, self.last = self.last, nm
        if not allowed:
            self._say(t, "M2, M7: an answer with no run that may send")
        if len(tx) != 6 or tx[0] != rx[0] or tx[3:5] != rx[3:5] or tx[5] & 15 != (rx[5] + 1) & 15:
            self._say(t, "M3.2: the answer %s to %s" % (tx.hex(), rx.hex()))
        top = cap(rpm, self.zero) if self.limits else 50.0
        if nm > top + 1e-9:
            self._say(t, "M6.1: %.3f Nm at %.0f rpm, over the cap of %.3f" % (nm, rpm, top))
        if nm < -BRAKE - 1e-9:
            self._say(t, "M6.2: %.3f Nm" % nm)
        start = vcm if was is None else was
        most, least = start + UP + COUNT, start - DOWN - COUNT
        # a limit of M6 wins over the step (M5.6): down to the cap, up to the most braking
        if self.steps and (nm > max(most, -BRAKE) + 1e-9 or nm < min(least, top - COUNT) - 1e-9):
            self._say(t, "M5.3: %.3f Nm after %.3f" % (nm, start))

    def none(self):
        """a VCM frame with no answer: the next answer starts again from the VCM's torque"""
        self.last = None

    def _say(self, t, text):
        if len(self.bad) < 20:
            self.bad.append((round(t, 2), text))


# ---- the simulation ------------------------------------------------------------

class _Force(dict):
    """{name: value, or a function of the Sim that gives it}"""

    def __init__(self, sim):
        super().__init__()
        self.sim = sim

    def __setitem__(self, name, value):
        if name not in FORCE:
            raise SimError("nothing to force: %r" % name)
        super().__setitem__(name, value)

    def __getitem__(self, name):
        v = super().__getitem__(name)
        return v(self.sim) if callable(v) else v

    def get(self, name, default=None):
        return self[name] if name in self else default


class Sim(object):
    """rpm, idle: the engine's speed at the start, and the one it idles at.
    mode: None leaves the module off. module: a Module, or None for no module at all.
    between: in place of the module, something else on the bus (the old script).
    ramp_s: after a run's end the harness brings the torque back to the VCM's in this time
    (M10.2). It stands for a module that does so; this one ends suddenly."""

    def __init__(self, module=None, mode=UNTIL, rpm=750.0, idle=750.0, models=True, between=None, ramp_s=0.0, zero=2100):
        self.m, self.mode, self.other, self.ramp_s = module, mode, between, ramp_s
        built = module.defines if module is not None else ()
        self.block, self.every, self.force, self.road = set(), {}, _Force(self), 4500
        self.watch = Watch(zero, NO_CAP not in built, STUCK not in built)
        self.gs = GC.running(rpm, 0.0, between=self._between, idle=idle) if models else None
        if self.gs is not None:
            self.gs.engine.set_input("extra_fuel", False)
        self.clock = self.gs.clock if models else Clock()
        self.heard_rpm, self.sent_nm, self.vcm_nm = rpm, None, 0.0
        self.k, self._ctr, self._ramp, self._last = 0, 0, None, {}
        self.answered = 0                                   # in the last pass
        self.apart = 0.0                                    # 0x471 less the last answer, Nm
        self.log = []                                       # (s, rpm, sent Nm or nan, run on, apart) of each pass
        self.keep = True
        if module is not None and mode is not None:
            self.armed = module.arm(mode, 0)

    @property
    def t(self):
        return self.k * PASS_S

    @property
    def us(self):
        return self.k * 10000

    @property
    def rpm(self):
        return self.gs.engine.rpm if self.gs is not None else float(self.force.get("rpm", STILL["rpm"]))

    # -- what the module hears

    def _hear(self, can_id, data):
        if self.m is None or can_id in self.block or self.k - self._last.get(can_id, -10**9) < self.every.get(can_id, 0):
            return None
        self._last[can_id] = self.k
        if can_id == SPEED:
            self.heard_rpm = raw16(data, 0) - 0x7FFF
        return self.m.frame(can_id, data, self.us)

    def _command(self, data):
        """The VCM's 0x051 -> what the inverter gets"""
        f = self.force
        if "b0" in f or "ref" in f or "torque" in f:
            data = cmd_frame(f.get("b0", data[0]), f.get("ref", raw16(data, 3) - 0x7FFF), f.get("torque", nm_of(data)), data[5])
        if CMD in self.block:
            return []
        self.vcm_nm = nm_of(data)
        tx = self._hear(CMD, data)
        if tx is None:
            self.watch.none()
            back = self._ramped(data)
            self.sent_nm = None if back is None else nm_of(back)
            return [data] if back is None else [data, back]
        v = self.m.look()
        self.watch.answer(self.t, data, tx, self.heard_rpm, v.run_on and v.mode == UNTIL and v.trip == 0)
        self.answered += 1
        self.sent_nm, self._ramp = nm_of(tx), (self.t, nm_of(tx))
        return [data, tx]

    def _ramped(self, rx):
        if not self.ramp_s or self._ramp is None:
            return None
        t0, was = self._ramp
        left = 1 - (self.t - t0) / self.ramp_s
        if left <= 0:
            self._ramp = None
            return None
        return bytes([rx[0]]) + le(32768 + round((nm_of(rx) + (was - nm_of(rx)) * left) / COUNT)) + rx[3:5] + bytes([(rx[5] + 1) & 15])

    def _between(self, frame, to):
        i, f = frame.arb_id, self.force
        if self.other is not None:
            return self.other(frame, to)
        if i == CMD:
            return [frame._replace(data=d) for d in self._command(frame.data)]
        data = bytes(frame.data)
        if i == SPEED:
            data = speed_frame(f["rpm"]) if "rpm" in f else data[:5]
        elif i == TORQUE:
            if "gen" in f:
                data = gen_frame(f["gen"])
            self.apart = (raw16(data, 0) - 32768) * COUNT - self.sent_nm if self.sent_nm is not None else 0.0
        elif i == FAULT and "fault" in f:
            data = data[:7] + bytes([f["fault"]])
        self._hear(i, data)
        return [frame]                                      # the models see the real one

    def _own_frames(self):
        f = self.force
        if f.get("road", self.road) is not None:
            self._hear(ROAD, road_frame(f.get("road", self.road)))
        if self.k % 10 == 0:
            self._hear(KEY, bytes([0x10 if f.get("key", 1) else 0]) + bytes(7))
            self._hear(SCAN, bytes(6) + bytes([0x20 if f.get("scan", 0) else 0, 0]))
            self._hear(MONITORS, bytes(5) + bytes([0x40 if f.get("b5", 0) else 0, 0, 0x08 if f.get("b7", 0) else 0]))

    # -- a pass

    def step(self, inputs=None):
        """One pass of 10 ms. -> the module's view, or None"""
        for name, value in (inputs or {}).items():
            (self.gs.vcm if name.startswith("load_") else self.gs.engine).set_input(name, value)
        self.k += 1
        self.clock.advance(PASS_S)
        self.answered = 0
        if self.other is None:
            self._own_frames()
        if self.gs is not None:
            self.gs.run_pass()
        else:
            self._still_pass()
        if self.m is not None:
            self.m.tick(self.us)
        v = self.m.look() if self.m is not None else None
        if self.answered > 1:
            self.watch._say(self.t, "M3.1: %d answers in one pass" % self.answered)
        if self.keep:
            self.log.append((self.t, self.rpm, self.sent_nm if self.sent_nm is not None else float("nan"), bool(v is not None and v.run_on), self.apart))
        return v

    def _still_pass(self):
        """No engine: STILL's values, and a generator that makes what it was told"""
        rpm = float(self.force.get("rpm", STILL["rpm"]))
        self._ctr = (self._ctr + 1) & 15
        got = self._command(cmd_frame(STILL["b0"], STILL["ref"], idle_line(rpm), self._ctr))
        makes = nm_of(got[-1]) if got else self.vcm_nm
        self._hear(TORQUE, gen_frame(self.force.get("gen", makes)))
        self._hear(SPEED, speed_frame(rpm))
        if FAULT in self.every or self.k % 25 == 0:         # 4 Hz, as the truck
            self._hear(FAULT, fault_frame(self.force.get("fault", STILL["fault"])))

    def run(self, seconds, drive=None, until=None):
        """drive: at(t, sim) gives the inputs. until(v) ends it. -> the last view"""
        t0, v = self.t, None
        while self.t - t0 < seconds - 1e-9:
            v = self.step(drive.at(self.t - t0, self) if drive else None)
            if until is not None and until(v):
                break
        return v


def old_script(edge, cap_raw):
    """The user's old script, on virtual time (G5 of the models' genset_check.py), armed"""
    import json
    with open(GC.PINS, encoding="utf-8") as f:
        s = GC.Script(GC.script_source(json.load(f)["script"]), edge, cap_raw)
    s.ns["armed"] = True
    return s


__all__ = ["Frame", "Sim", "Module", "Watch", "SimError"]
