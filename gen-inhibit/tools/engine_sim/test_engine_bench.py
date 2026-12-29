#!/usr/bin/env python3
"""Tests of engine_bench.py and bridge_proc.py: the bench itself, not the models.

    python3.13 -B gen-inhibit/tools/engine_sim/test_engine_bench.py [--only NAME,...]
    python3.13 -B gen-inhibit/tools/engine_sim/test_engine_bench.py --mutants [--only 1,2]

Gen-inhibit tester, 2026-12-28. Run it in bench.slice: most cases run on the host's time, on
two virtual segments of their own (AT). The old script is read from reverse-it
(REVERSE_IT_DIR), and its sha256 is the one that shared/models pins.

--mutants: one edit at a time in a copy of the folder under scratch/, and the case that must
see it must fail by a check.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time

os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

AT = (("239.0.2.28", 43238), ("239.0.2.29", 43239))
CMD, IDLE_RAW = 0x051, 32768 - 280      # -35 Nm: in the script's band
LOW, HIGH, CAP = 32420, 32768, 33110    # the script's own figures


# (name, file, the case that must see it, old text, new text)
MUTANTS = [
    ("the port hears its own frames", "bridge_proc.py", "echo", "            if not mine:\n", "            if True:\n"),
    ("a wire that forwards one way", "bridge_proc.py", "wire", "[can.Notifier(vcm, [gene.send]), can.Notifier(gene, [vcm.send])]",
     "[can.Notifier(vcm, [gene.send]), can.Notifier(gene, [lambda m: m.arbitration_id == 0x7E5 and vcm.send(m)])]"),
    ("the script's channels swapped", "bridge_proc.py", "script", "{VCM_CHANNEL: a.vcm, GENE_CHANNEL: a.gene}", "{VCM_CHANNEL: a.gene, GENE_CHANNEL: a.vcm}"),
    ("the edge not set", "bridge_proc.py", "limits", "((EDGE_NAME, edge), (CAP_NAME, cap))", "((CAP_NAME, cap),)"),
    ("the cap not set", "bridge_proc.py", "limits", "((EDGE_NAME, edge), (CAP_NAME, cap))", "((EDGE_NAME, edge),)"),
    ("any script is run", "bridge_proc.py", "refusals", "    if hashlib.sha256(source).hexdigest() != sha256:\n", "    if False:\n"),
    ("the bridge goes on when stdin closes", "bridge_proc.py", "orphan", "    except EOFError:                            # input(): stdin closed\n        pass\n",
     "    except EOFError:\n        time.sleep(60)\n"),
    ("arm() writes each time", "engine_bench.py", "script", "        if not self.armed:\n", "        if True:\n"),
    ("the models run past a silent host", "engine_bench.py", "lost", "gs.clock.advance(min(gap, MAX_GAP_S))", "gs.clock.advance(gap)"),
    ("lost time is not counted", "engine_bench.py", "lost", "        self.lost_s += max(0.0, gap - MAX_GAP_S)\n", ""),
    ("a taken port is not seen", "engine_bench.py", "refusals", "        if taken:\n", "        if False:\n"),
    ("a noisy segment is not seen", "engine_bench.py", "refusals", "any(self._read(n) for n in self.bus)", "not [self._read(n) for n in self.bus]"),
    ("a dead bridge is not seen", "engine_bench.py", "orphan", "        if self.bridge.proc.poll() is not None:\n            raise BenchError(\"the bridge ended",
     "        if False:\n            raise BenchError(\"the bridge ended"),
    ("the models are joined past the bridge", "engine_bench.py", "cut", "            self._send(name, f)\n",
     "            self._send(name, f)\n            (self.gs.gene if name == \"vcm\" else self.gs.vcm).ports[\"pt\"].deliver(f)\n"),
    ("the engine's inputs go nowhere", "engine_bench.py", "inputs", "(gs.engine if name in ENGINE_INPUTS else gs.vcm).set_input(name, value)",
     "name in ENGINE_INPUTS or gs.vcm.set_input(name, value)"),
    ("the VCM's inputs go nowhere", "engine_bench.py", "inputs", "(gs.engine if name in ENGINE_INPUTS else gs.vcm).set_input(name, value)",
     "name in VCM_INPUTS or gs.engine.set_input(name, value)"),
    ("a log read one row late", "engine_bench.py", "drives", "int(t / self.every + 1e-6)", "int(t / self.every + 1e-6) - 1"),
    ("a random drive with no seed", "engine_bench.py", "drives", "random.Random(seed)", "random.Random()"),
    ("cut off, the shift of a fueled engine", "engine_bench.py", "drives", "fueling * least + (1 - fueling) * CUT_SHIFT_NM", "least"),
    ("the shift of the other state", "engine_bench.py", "drives", "SHIFT_NM[extra_fuel]", "SHIFT_NM[not extra_fuel]"),
    ("random never gives extra fuel", "engine_bench.py", "drives", "r.choice((0.0, 1.0, r.random())), r.random() < 0.5\n", "r.choice((0.0, 1.0, r.random())), False\n"),
    ("the worst case in the normal state only", "engine_bench.py", "drives", "bool(extra_fuel)", "False"),
    ("the command line takes a state for granted", "engine_bench.py", "fuel", "    if (a.fuel is None) != (a.drive == \"random\"):\n", "    if False:\n"),
    ("the worst case the wrong way round", "engine_bench.py", "drives", "bench.gs.engine.rpm >= self.rpm", "bench.gs.engine.rpm < self.rpm"),
]

FAILS = []


def check(ok, what, detail=""):
    print("  %-4s %s%s" % ("ok" if ok else "FAIL", what, "" if ok else "  -- %s" % (detail,)), flush=True)
    if not ok:
        FAILS.append(what)


def command(raw, counter, b0=0x0B):
    return bytes((b0, raw & 0xFF, raw >> 8, 0xE7, 0x83, counter & 15))


def the_script():
    import engine_bench as EB
    models = os.path.dirname(os.path.dirname(os.path.abspath(EB.gi_core_pin.use_models())))
    with open(os.path.join(models, "models", "vcm", "loop_pins.json"), encoding="utf-8") as f:
        pin = json.load(f)["script"]
    return os.path.join(os.environ["REVERSE_IT_DIR"], pin["path"]), pin["sha256"]


class Ends(object):
    """A bridge with this test at both ends, and no models"""

    def __init__(self, bridge):
        import engine_bench as EB
        self.bench = EB.Bench(None, bridge, *AT)

    def __enter__(self):
        self.bench.__enter__()
        return self

    def __exit__(self, *_e):
        self.bench.__exit__()

    def send(self, name, arb_id, data):
        import can
        self.bench.bus[name].send(can.Message(arbitration_id=arb_id, is_extended_id=False, data=data))

    def hear(self, name, seconds=0.1):
        time.sleep(seconds)
        return [(m.arbitration_id, bytes(m.data)) for m in self.bench._read(name)]

    def commands(self, raws, b0=0x0B, start=0):
        """The torque that comes out for each that goes in, one at a time"""
        out = []
        for k, raw in enumerate(raws):
            self.send("vcm", CMD, command(raw, start + k, b0))
            end = time.monotonic() + 1.0
            while time.monotonic() < end:
                m = self.bench.bus["gene"].recv(timeout=0.1)
                if m is not None and m.arbitration_id == CMD:
                    out.append((m.data[1] | m.data[2] << 8) if m.data[5] == (start + k) & 15 and m.data[0] == b0 else None)
                    break
            else:
                out.append(None)
        return out


def case_echo():
    import engine_bench as EB
    a, b = EB.virtual_port(*AT[0]), EB.virtual_port(*AT[0])
    import can
    try:
        for k in range(20):
            a.send(can.Message(arbitration_id=0x100 + k, data=[k], is_extended_id=False))
        time.sleep(0.05)
        theirs = [m.arbitration_id for m in iter(lambda: b.recv(timeout=0.0), None)]
        mine = [m.arbitration_id for m in iter(lambda: a.recv(timeout=0.0), None)]
        check(theirs == [0x100 + k for k in range(20)], "echo: another port hears each frame once, in order", theirs)
        check(mine == [], "echo: a port does not hear its own", mine)
        a.send(can.Message(arbitration_id=0x200, data=[1], is_extended_id=False))
        b.send(can.Message(arbitration_id=0x200, data=[1], is_extended_id=False))
        time.sleep(0.05)
        got = [m.arbitration_id for m in iter(lambda: a.recv(timeout=0.0), None)]
        check(got == [0x200], "echo: the same frame from another is heard, once", got)
    finally:
        a.shutdown()
        b.shutdown()


def case_wire():
    import engine_bench as EB
    with Ends(EB.Wire()) as e:
        for k in range(10):
            e.send("vcm", 0x300 + k, bytes((k, 1)))
            e.send("gene", 0x400 + k, bytes((k, 2)))
        gene, vcm = e.hear("gene"), e.hear("vcm")
        check(gene == [(0x300 + k, bytes((k, 1))) for k in range(10)], "wire: the VCM's frames reach the inverter's side once", gene)
        check(vcm == [(0x400 + k, bytes((k, 2))) for k in range(10)], "wire: and the inverter's the VCM's", vcm)
        check(e.hear("gene", 0.3) == [] and e.hear("vcm") == [], "wire: nothing goes round")


def case_script():
    """What engine-monitor-scoping.md, "What the old runner did", says of it"""
    import engine_bench as EB
    with Ends(EB.OldScript(*the_script(), LOW, CAP)) as e:
        check(e.commands([IDLE_RAW] * 5) == [IDLE_RAW] * 5, "script: not armed, the command goes through")
        for i in (0x200, 0x288, 0x644):
            e.send("vcm", i, b"\x01")
            e.send("gene", i, b"\x02")
        gene, vcm = e.hear("gene"), e.hear("vcm")
        check(gene == [(0x644, b"\x01")], "script: 0x200 and 0x288 of the VCM's side stay there", gene)
        check(sorted(vcm) == [(0x200, b"\x02"), (0x288, b"\x02"), (0x644, b"\x02")], "script: every frame of the inverter's side goes through", vcm)
        e.bench.bridge.arm()
        e.bench.bridge.arm()
        time.sleep(0.1)
        got = e.commands([IDLE_RAW] * 150)
        want = [min(CAP, LOW + 5 * k) for k in range(150)]
        check(got == want, "script: armed, a ramp of 5 a frame from %d to the cap" % LOW, [x for x in zip(got, want) if x[0] != x[1]][:3])
        out = [LOW, LOW - 200, HIGH, HIGH + 300]
        check(e.commands(out) == out, "script: outside the band the command goes through")
        check(e.commands([IDLE_RAW] * 2, b0=0x08) == [IDLE_RAW] * 2, "script: and with B0 0x08")
        check(e.commands([IDLE_RAW] * 2) == [LOW, LOW + 5], "script: then the ramp starts again")
        e.bench.bridge.disarm()
        time.sleep(0.1)
        e.commands([LOW])
        check(e.commands([IDLE_RAW] * 3) == [IDLE_RAW] * 3, "script: disarmed, the command goes through")


def case_limits():
    import engine_bench as EB
    with Ends(EB.OldScript(*the_script(), LOW - 100, LOW + 20)) as e:
        e.bench.bridge.arm()
        time.sleep(0.1)
        got = e.commands([LOW - 50] * 8)
        check(got == [min(LOW + 20, LOW + 5 * k) for k in range(8)], "limits: the edge and the cap are the run's", got)


def refused(make):
    import engine_bench as EB
    try:
        with make():
            return None
    except (EB.BenchError, SystemExit) as e:
        return str(e)


def case_refusals():
    import engine_bench as EB
    path, sha = the_script()
    why = refused(lambda: Ends(EB.OldScript(path, "0" * 64, LOW, CAP)))
    check(why and "not the one that was asked for" in why, "refusals: a script with another sha256", why)
    why = refused(lambda: EB.Bench(None, EB.Wire(), AT[0], (AT[1][0], AT[0][1])))
    check(why and "both on UDP port" in why, "refusals: one port for both segments", why)
    other = EB.virtual_port(*AT[0])
    try:
        why = refused(lambda: Ends(EB.Wire()))
        check(why and "another process has a port" in why, "refusals: a port that is taken", why)
    finally:
        other.shutdown()
    talk = subprocess.Popen([sys.executable, "-B", "-c", TALKER, TOOLS, "%s" % AT[0][0], "%d" % AT[0][1]], stderr=subprocess.DEVNULL, stdout=subprocess.PIPE)
    was = EB.vbus.bound
    try:
        talk.stdout.readline()
        EB.vbus.bound = lambda ports: []
        why = refused(lambda: Ends(EB.Wire()))
        check(why and "not quiet" in why, "refusals: a segment that is not quiet", why)
    finally:
        EB.vbus.bound = was
        talk.kill()
        talk.wait()


TALKER = """
import argparse, sys, time
sys.path.insert(0, sys.argv[1])
import can, gi_vbus
b = gi_vbus.open_bus(argparse.Namespace(transport="virtual", channel=sys.argv[2], port=int(sys.argv[3]), bitrate=500000))
print("up", flush=True)
end = time.monotonic() + 20
while time.monotonic() < end:
    b.send(can.Message(arbitration_id=0x123, data=[1], is_extended_id=False)); time.sleep(0.02)
"""


def the_set(**command):
    from vtrux_models import Clock
    from vtrux_models.genset import GenSet
    return GenSet(Clock(), gen_command=dict(dict(start_at=0.3), **command), extra_fuel=False)


def case_cut():
    """The two sides meet only through the bridge"""
    import engine_bench as EB
    gs = the_set()
    with EB.Bench(gs, EB.Wire(), *AT) as b:
        b.run(3.0, EB.Steps([]))
        check(gs.vcm.gen_command.stage == "run" and gs.engine.running, "cut: through the wire the VCM starts the engine", gs.vcm.gen_command.stage)
        check(len(b.delays) > 250 and b.heard is not None, "cut: each 0x051 is timed through the bridge", len(b.delays))
        check(b.lost_s == 0.0, "cut: no time is lost (else the host was short of CPU: run it again)", b.lost_s)
    gs = the_set()
    script = EB.OldScript(*the_script(), LOW, CAP)
    with EB.Bench(gs, script, *AT) as b:
        real = b.bus["gene"].recv
        b.bus["gene"].recv = lambda timeout=None: next((m for m in iter(lambda: real(timeout), None) if m.arbitration_id != CMD), None)
        b.run(3.0, EB.Steps([]))
        check(gs.engine.rpm == 0 and gs.gene.accepted == 0, "cut: with no 0x051 out of the bridge the inverter gets none", (gs.engine.rpm, gs.gene.accepted))


def case_inputs():
    import engine_bench as EB
    gs = the_set()
    with EB.Bench(gs, EB.Wire(), *AT) as b:
        b.run(0.2, EB.Steps([(0.0, dict(fueling=0.25, extra_fuel=True, four_cylinders=True, ecm_shift_nm=7.0)), (0.05, dict(load_throttle_pct=12.0, load_ref_rpm=1500.0))]))
        i, v = gs.engine.inputs, gs.vcm.inputs
        check((i.fueling, i.extra_fuel, i.four_cylinders, i.ecm_shift_nm) == (0.25, True, True, 7.0), "inputs: a drive reaches the engine")
        check((v.load_throttle_pct, v.load_ref_rpm) == (12.0, 1500.0), "inputs: and the VCM")
        try:
            b.run(0.1, EB.Steps([(0.0, dict(gen_torque_nm=1.0))]))
            check(False, "inputs: a drive may not set another input")
        except EB.BenchError:
            check(True, "inputs: a drive may not set another input")


def case_lost():
    import engine_bench as EB
    gs = the_set()
    with EB.Bench(gs, EB.Wire(), *AT) as b:
        b.run(0.1, EB.Steps([]))
        t, lost = gs.clock.now(), b.lost_s
        time.sleep(0.4)
        b.one_pass(EB.Steps([]))
        check(abs(gs.clock.now() - t - EB.MAX_GAP_S) < 1e-9, "lost: one pass moves the models %.2f s at most" % EB.MAX_GAP_S, gs.clock.now() - t)
        check(0.3 < b.lost_s - lost < 0.5, "lost: the rest is counted", b.lost_s - lost)


def case_orphan():
    """The bridge ends with the harness, and the harness sees a bridge that ended"""
    import engine_bench as EB
    gs = the_set()
    with EB.Bench(gs, EB.OldScript(*the_script(), LOW, CAP), *AT) as b:
        b.run(0.1, EB.Steps([]))
        b.bridge.proc.stdin.close()
        try:
            rc = b.bridge.proc.wait(5)
        except subprocess.TimeoutExpired:
            rc = "still running"
        check(rc == 0, "orphan: the script's process ends when its stdin closes", rc)
        b.bridge.proc.stdin = open(os.devnull, "wb")
        if rc != 0:
            b.bridge.proc.kill()
            b.bridge.proc.wait()
        try:
            b.one_pass(EB.Steps([]))
            check(False, "orphan: a bridge that ended stops the run")
        except EB.BenchError:
            check(True, "orphan: a bridge that ended stops the run")


def case_drives():
    import engine_bench as EB

    class Fake(object):
        class gs(object):
            class engine(object):
                rpm = 0.0
    m = EB.Measured({"fueling": [0.0, 0.5, 1.0]}, every=0.01)
    check([m.at(t, None)["fueling"] for t in (0.0, 0.009, 0.01, 0.02, 9.0)] == [0.0, 0.0, 0.5, 1.0, 1.0], "drives: a log's row at its time, the last one stays")
    s = EB.Steps([(1.0, dict(fueling=0.0)), (1.0, dict(four_cylinders=True)), (2.0, dict(fueling=1.0))])
    check([s.at(t, None) for t in (0.5, 1.0, 1.5, 2.5)] == [{}, dict(fueling=0.0, four_cylinders=True), {}, dict(fueling=1.0)], "drives: each step once, at its time")

    def walk(seed):
        r = EB.Random(seed)
        return [x for x in (r.at(k / 100, None) for k in range(60000)) if x]
    a = walk(5)
    check(a == walk(5) and a != walk(6), "drives: a seed gives the same run again")
    check(200 < len(a) < 800 and {0.0, 1.0} < {x["fueling"] for x in a} and all(0 <= x["fueling"] <= 1 for x in a)
          and {(x["extra_fuel"], x["four_cylinders"]) for x in a} == {(p, q) for p in (True, False) for q in (True, False)},
          "drives: random gives every fueling, both states of the fuel and both cylinder modes")
    # engine.md, "Signals", its table: (extra fuel, fueling): least, most
    table = {(False, 1.0): (-10, 10), (True, 1.0): (-17, 16), (False, 0.0): (-3, 10), (True, 0.0): (-3, 16)}
    for (extra, fuel), (least, most) in table.items():
        got = [x["ecm_shift_nm"] for x in a if (x["extra_fuel"], x["fueling"]) == (extra, fuel)]
        near = 0.15 * (most - least)
        check(got and least <= min(got) < least + near and most - near < max(got) <= most,
              "drives: random's shift covers %d to %d Nm and stays in it, extra fuel %s, fueling %d" % (least, most, extra, fuel), (len(got), got and (min(got), max(got))))
    check(EB.shift_range(0.5, True) == (-10.0, 16.0), "drives: half cut off, the shift's lower end is half way", EB.shift_range(0.5, True))
    for extra, most in ((False, 10.0), (True, 16.0)):
        w = EB.Worst(1800, extra)
        Fake.gs.engine.rpm = 1900.0
        over = w.at(0, Fake)
        Fake.gs.engine.rpm = 1700.0
        under = w.at(0, Fake)
        want = (dict(fueling=1.0, extra_fuel=extra, four_cylinders=True, ecm_shift_nm=most), dict(fueling=0.0, extra_fuel=extra, four_cylinders=False, ecm_shift_nm=-3.0))
        check((over, under) == want, "drives: the worst case pushes away from the speed, extra fuel %s" % extra, (over, under))


def case_fuel():
    """No run starts without the fuel's state"""
    import engine_bench as EB
    from vtrux_models import Clock
    for what, make in (("the set", lambda: EB.GenSet(Clock())), ("the worst case", lambda: EB.Worst(1800))):
        try:
            make()
            check(False, "fuel: %s is not made without the state" % what)
        except TypeError as e:
            check("extra_fuel" in str(e), "fuel: %s is not made without the state" % what, e)
    for args in (["--drive", "none"], ["--drive", "worst"], ["--drive", "random", "--fuel", "extra"]):
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "engine_bench.py"), "--seconds", "0.1", "--vcm", "%s:%d" % AT[0], "--gene", "%s:%d" % AT[1]] + args,
                           capture_output=True, text=True, timeout=60)
        check(r.returncode == 2 and "fuel" in r.stderr.splitlines()[-1], "fuel: the command line refuses %s" % " ".join(args), (r.returncode, r.stderr[-200:]))


CASES = {n[5:]: f for n, f in list(globals().items()) if n.startswith("case_")}


def mutants(only):
    root = os.path.join(os.path.dirname(os.path.dirname(TOOLS)), "scratch", "engine-sim-mutants")
    caught = errors = 0
    pick = [k for k in range(len(MUTANTS)) if not only or k in only]
    for k in pick:
        name, file, case, old, new = MUTANTS[k]
        folder = os.path.join(root, "gen-inhibit", "tools", "engine_sim_m%d" % k)
        shutil.rmtree(folder, onexc=show_error) if os.path.isdir(folder) else None
        shutil.copytree(HERE, folder, ignore=shutil.ignore_patterns("__pycache__"))
        try:
            with open(os.path.join(folder, file), encoding="utf-8") as f:
                text = f.read()
            if text.count(old) != 1:
                errors += 1
                print("ERROR    m%d %s: the edit applies %d times" % (k, name, text.count(old)))
                continue
            with open(os.path.join(folder, file), "w", encoding="utf-8", newline="\n") as f:
                f.write(text.replace(old, new))
            for x in ("engine_bench.py", "bridge_proc.py", "test_engine_bench.py"):
                point_home(os.path.join(folder, x))
            r = subprocess.run([sys.executable, "-B", os.path.join(folder, "test_engine_bench.py"), "--only", case], capture_output=True, text=True, timeout=300)
            fails = re.findall(r"^  FAIL (.*)$", r.stdout, re.M)
            if r.returncode == 1 and fails:
                caught += 1
                print("CAUGHT   m%d %s  (%s)" % (k, name, fails[0][:110]), flush=True)
            elif r.returncode == 0:
                print("SURVIVED m%d %s" % (k, name), flush=True)
            else:
                errors += 1
                print("ERROR    m%d %s: rc %d %s" % (k, name, r.returncode, r.stderr.strip()[-300:]), flush=True)
        finally:
            shutil.rmtree(folder, onexc=show_error)
    if os.path.isdir(root):
        shutil.rmtree(root, onexc=show_error)
    print("%d of %d mutants caught by a check, %d errors" % (caught, len(pick), errors))
    return 0 if caught == len(pick) else 1


def point_home(path):
    """A copy under scratch/ finds the real tools/ folder, not the copy's parent."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    text = text.replace("os.path.dirname(HERE)", repr(TOOLS))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def show_error(_fn, path, exc):
    print("could not remove %s: %s" % (path, exc))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", default="")
    ap.add_argument("--mutants", action="store_true")
    a = ap.parse_args()
    only = [x for x in a.only.split(",") if x]
    if a.mutants:
        return mutants([int(x) for x in only])
    for name in only or CASES:
        try:
            CASES[name]()
        except Exception as e:                              # a case that breaks is a failed check
            check(False, "%s: runs to its end" % name, "%s: %s" % (type(e).__name__, e))
    print("\n%s, %d FAIL" % ("FAIL" if FAILS else "PASS", len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
