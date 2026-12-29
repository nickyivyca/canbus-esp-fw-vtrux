"""The witnesses' move onto canbench.reader_guard (the gen-inhibit reviewer's batch of 2026-12-03,
item 4): the same frames through each tool's witness as it was at gen-inhibit/main dd0302d4 and as
it is now give the same rows and the same verdicts. No hardware; the old code is read from git.

    python3.13 -B gen-inhibit/tools/bench/test_reader_guard_move.py             every test
    python3.13 -B gen-inhibit/tools/bench/test_reader_guard_move.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is counted), then again
        under each of its mutants, each of which must make it FAIL
    python3.13 -B gen-inhibit/tools/bench/test_reader_guard_move.py NAME...     some tests

Each stream is read by a stand-in bus whose bench_role says socketcan (so bench_layer sorts its
error frames by class, as on the Kvaser's netdev) on
the old and the new witness, each in the form the tool runs it (a thread, or a forked child):
  frames   data frames (the tools' kept ids and others), a bus error (PROT), controller-state
           frames (warning, passive, back to active), a bus-off, a RESTARTED and an rx overflow
           (the last three are missed-frames frames to canbench), then quiet;
  oserror  ten frames, then a read that raises OSError: the witness dies, VOID;
  sysexit  ten frames, then a read that raises SystemExit (a BaseException): VOID as before.
For each tool and stream: every list and value the tool keeps, its load count (a thread witness),
its witness verdict (proc_witness.void_line; e4's arm rule on info), and a judge of the tool's own
over the rows (interlock and x2_jam recorded(), skip_method clocked(), trip6 the PCAN clock fit,
wrong_bitrate judged_errors(), restart clumps(), e4 bus_errors()) must be equal, old and new.
skip_method's witness reads in a forked child since 2026-12-28 and in a thread before, so its verdict
is compared with "the witness thread" of the old one read as "the witness child" (IN_A_CHILD_NOW).
Two more checks on the new code alone: the reader's record says on_state "row", notes the first
missed-frames reason ("bus-off") and keeps reading; and on the sysexit stream canbench's record
caught the SystemExit itself (catch=BaseException).

suite_judges.py reads the tools' printed lines only: it has no witness, and the lines it reads are
made from these rows and verdicts.
"""

import multiprocessing
import os
import subprocess
import sys
import threading
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import can                                        # noqa: E402
import proc_witness as PW                         # noqa: E402
import kvaser_bus as KB                           # noqa: E402

OLD = "dd0302d4"            # gen-inhibit/main before the move (on origin)
REL = "gen-inhibit/tools/bench/"
FORK = multiprocessing.get_context("fork")
RG = PW.reader_guard()
E = __import__("canbench.errors", fromlist=["errors"])


# ---- the old code, from git ---------------------------------------------------------------

def git_show(name):
    return subprocess.check_output(["git", "-C", HERE, "show", "%s:%s%s" % (OLD, REL, name)]).decode("utf-8")


_OLD = {}


def old(name):
    """The module `name` as it was at OLD, with the old proc_witness as its proc_witness."""
    if name in _OLD:
        return _OLD[name]
    if "proc_witness" not in _OLD:
        pw = types.ModuleType("proc_witness_old")
        pw.__file__ = os.path.join(HERE, "proc_witness.py")
        exec(compile(git_show("proc_witness.py"), "%s:proc_witness.py" % OLD, "exec"), pw.__dict__)
        _OLD["proc_witness"] = pw
    if name == "proc_witness":
        return _OLD[name]
    saved = sys.modules.get("proc_witness")
    sys.modules["proc_witness"] = _OLD["proc_witness"]
    try:
        mod = types.ModuleType(name + "_old")
        mod.__file__ = os.path.join(HERE, name + ".py")
        exec(compile(git_show(name + ".py"), "%s:%s.py" % (OLD, name), "exec"), mod.__dict__)
    finally:
        sys.modules["proc_witness"] = saved
    _OLD[name] = mod
    return mod


def new(name):
    return __import__(name)


# ---- the stand-in bus and the streams -------------------------------------------------------

class Msg(can.Message):
    """A can.Message that takes the stamps the Kvaser's netdev messages carry (hw_timestamp,
    host_timestamp)."""


class StandInBus(object):
    """Gives the stream's frames one per recv, then None (quiet). fail: (index, exception) raised at
    that read. idle is set at the first quiet read after the last frame (every frame taken).
    bench_role.interface "socketcan": bench_layer reads its error frames in the Linux layout."""

    def __init__(self, msgs, fail=None):
        self.msgs, self.fail, self.i = list(msgs), fail, 0
        self.idle = FORK.Event()
        self.vtrux_backend = None
        self.bench_role = types.SimpleNamespace(interface="socketcan")

    def recv(self, timeout=None):
        if self.fail is not None and self.i == self.fail[0]:
            self.i += 1
            raise self.fail[1]
        if self.i < len(self.msgs):
            m = self.msgs[self.i]
            self.i += 1
            return m
        self.idle.set()
        time.sleep(min(timeout or 0.0, 0.005))
        return None

    def stamp_stats(self):
        """The frames this bus object gave: in a forked reader, the child's copy's count, not the
        parent's (0)."""
        return {"stand-in": True, "taken": self.i}

    def shutdown(self):
        pass


def err(cls, d1=0, d2=0, d3=0):
    return (cls, bytes([0, d1, d2, d3, 0, 0, 96, 0]))


ERRORS = [err(E.CAN_ERR_PROT | E.CAN_ERR_BUSERROR, 0, E.CAN_ERR_PROT_STUFF, 0x08),
          err(E.CAN_ERR_CRTL, E.CAN_ERR_CRTL_RX_WARNING),
          err(E.CAN_ERR_CRTL, E.CAN_ERR_CRTL_RX_PASSIVE),
          err(E.CAN_ERR_BUSOFF),
          err(E.CAN_ERR_RESTARTED),
          err(E.CAN_ERR_CRTL, E.CAN_ERR_CRTL_RX_OVERFLOW),
          err(E.CAN_ERR_CRTL, E.CAN_ERR_CRTL_ACTIVE),
          err(E.CAN_ERR_PROT | E.CAN_ERR_BUSERROR, 0, E.CAN_ERR_PROT_FORM, 0x08)]
IDS = [0x050, 0x051, 0x05A, 0x123, 0x3C1, 0x7F1, 0x7F2, 0x7F3, 0x7F7, 0x7F8, 0x7F9]


def stream():
    """Data frames with the error frames between them, each with its own stamps."""
    out, k = [], 0
    for i in range(36):
        if i % 4 == 3 and k < len(ERRORS):
            aid, data = ERRORS[k]
            k += 1
            m = Msg(arbitration_id=aid, data=data, is_error_frame=True, is_extended_id=True)
        else:
            m = Msg(arbitration_id=IDS[i % len(IDS)], data=bytes([i, i ^ 0x5A, 3, 4]), is_extended_id=False)
        m.timestamp = 1000.0 + i * 0.002
        m.hw_timestamp = m.timestamp
        m.host_timestamp = 1.7e9 + i * 0.002 + 0.0005
        out.append(m)
    return out


STREAMS = {
    "frames": lambda: StandInBus(stream()),
    "oserror": lambda: StandInBus(stream()[:10], (10, OSError(100, "Network is down"))),
    "sysexit": lambda: StandInBus(stream()[:10], (10, SystemExit("stand-in exit"))),
}


class FakeTime(object):
    """A module's `time` for the witness: perf_counter and time count up by one step per call."""

    def __init__(self):
        self.p, self.e = 100.0, 1.7e9

    def perf_counter(self):
        self.p += 0.001
        return round(self.p, 6)

    def time(self):
        self.e += 0.001
        return round(self.e, 6)

    def sleep(self, s):
        time.sleep(s)


def wait_taken(bus, alive, limit=10.0):
    t_end = time.monotonic() + limit
    while time.monotonic() < t_end:
        if bus.idle.is_set() or not alive():
            return True
        time.sleep(0.005)
    return False


# ---- the tools ----------------------------------------------------------------------------

def _opened(mod, make, bus):
    """make() with kvaser_bus.kvaser_bus giving the stand-in (the witnesses that open their own)."""
    real = KB.kvaser_bus
    KB.kvaser_bus = lambda **k: bus
    try:
        return make()
    finally:
        KB.kvaser_bus = real


THREAD_TOOLS = {
    # module: (class, constructor(mod, cls, bus), stop attribute, kept attributes, judge(mod, w), fake time)
    "interlock_bench": ("Witness", lambda M, C, b: _opened(M, lambda: C(None), b), "stop_flag",
                        ("frames", "errs"), lambda M, w: w.recorded(), False),
    "skip_method_bench": ("Witness", lambda M, C, b: C(b), "stop_flag",
                          ("frames", "errors", "frame_rx", "error_rx", "seq"), lambda M, w: w.clocked(0, 0), False),
    "slcan_refusal_probe": ("Witness", lambda M, C, b: C(b), "stop", ("ids", "errors"), None, False),
    "trip6_rearm_check": ("Witness", lambda M, C, b: C(b), "stop",
                          ("errors", "dev051", "dev051_ts", "error_detail", "points", "frames"),
                          lambda M, w: M.WC.device_fit(w.points), True),
    "wrong_bitrate_errors": ("PcanWitness", lambda M, C, b: C(b), "stop",
                             ("errors", "error_ts", "points", "frames"), lambda M, w: M.judged_errors(w), True),
    "x2_jam_cases": ("Witness", lambda M, C, b: _opened(M, lambda: C(), b), "stop_flag",
                     ("frames", "errs", "not_bus_errors", "status_error"), lambda M, w: w.recorded(), False),
}


IN_A_CHILD_NOW = ("skip_method_bench",)     # read in a thread at OLD, in a forked child since 2026-12-28


def run_thread_tool(mod_name, M, pw, stream_name):
    cls, make, stop, attrs, judge, fake_time = THREAD_TOOLS[mod_name]
    real_time = M.time
    if fake_time:
        M.time = FakeTime()
    try:
        bus = STREAMS[stream_name]()
        w = make(M, getattr(M, cls), bus)
        w.start()
        wait_taken(bus, w.is_alive)
        getattr(w, stop).set()
        w.join(timeout=3.0)
    finally:
        M.time = real_time
    out = {a: _copy(getattr(w, a)) for a in attrs}
    out["load reads"] = (w.proc_info.get("load") or {}).get("reads")
    out["verdict"] = pw.void_line(w)
    if judge is not None:
        out["judge"] = judge(M, w)
    return out, w


def _copy(v):
    return list(v) if isinstance(v, list) else v


def run_restart(R, pw, stream_name):
    bus = STREAMS[stream_name]()
    got, errs, not_bus = [], [], []
    stop = pw.event()
    t = R.kvaser_witness(bus, got, errs, not_bus, stop, KB.bus_error)
    t.start()
    wait_taken(bus, t.is_alive)
    stop.set()
    t.join(timeout=5.0)
    return {"got": got, "errs": errs, "not_bus": not_bus, "verdict": pw.void_line(t)[0] is not None,
            "error": t.proc_info.get("error"), "judge": R.clumps(errs)}, t


def run_e4(pw, stream_name):
    import e4_rig_calibration as R4
    bus = STREAMS[stream_name]()
    w = pw.ProcWitness("kvaser", bus)
    w.start()
    wait_taken(bus, w.is_alive)
    w.stop.set()
    w.join(timeout=5.0)
    void = bool(w.info.get("error") or w.info.get("exitcode") != 0)       # e4_device_calibration's arm rule
    return {"frames": w.frames, "raw": w.raw, "rx": w.rx, "error": w.info.get("error"), "verdict": void,
            "stamp_stats": w.bus.stamp_stats(), "judge": R4.bus_errors(w)}, w


# ---- the tests ----------------------------------------------------------------------------

def check(cond, msg):
    if not cond:
        raise AssertionError(msg)


def same(label, a, b):
    for k in sorted(set(a) | set(b)):
        check(a.get(k) == b.get(k), "%s: %s differs:\n  old %r\n  new %r" % (label, k, a.get(k), b.get(k)))


def thread_test(mod_name):
    def t():
        for s in STREAMS:
            a, _ = run_thread_tool(mod_name, old(mod_name), old("proc_witness"), s)
            b, w = run_thread_tool(mod_name, new(mod_name), PW, s)
            if mod_name in IN_A_CHILD_NOW:
                check(isinstance(w.proc_info["pid"], int), "%s: the new witness did not read in a child" % mod_name)
                a["verdict"] = tuple(v and v.replace("the witness thread ", "the witness child ") for v in a["verdict"])
            same("%s %s" % (mod_name, s), a, b)
            check(a["verdict"][0] is None if s == "frames" else a["verdict"][0] is not None,
                  "%s %s: the old witness's verdict %r is not the stream's" % (mod_name, s, a["verdict"]))
    t.__name__ = "test_" + mod_name
    return t


def test_restart_error_frames():
    for s in STREAMS:
        a, _ = run_restart(old("restart_error_frames"), old("proc_witness"), s)
        b, _ = run_restart(new("restart_error_frames"), PW, s)
        same("restart_error_frames %s" % s, a, b)
        check(a["verdict"] == (s != "frames"), "restart %s: old verdict %r" % (s, a["verdict"]))


def test_e4_device_calibration():
    for s in STREAMS:
        a, _ = run_e4(old("proc_witness"), s)
        b, w = run_e4(PW, s)
        a.pop("stamp_stats")
        st = b.pop("stamp_stats")
        same("e4 ProcWitness %s" % s, a, b)
        check(a["verdict"] == (s != "frames"), "e4 %s: old verdict %r" % (s, a["verdict"]))
        if s == "frames":
            check(st == {"stand-in": True, "taken": 36}, "e4: the child's stamp_stats not kept: %r" % (st,))
            check(w.info["reader"]["on_state"] == "row" and w.info["reader"]["missed"] == "bus-off",
                  "e4: the reader's record %r" % (w.info["reader"],))


def test_reader_modes():
    """The new code alone: every frame a row, the first missed reason noted, reading on after it;
    canbench's record caught a SystemExit itself."""
    _, w = run_thread_tool("interlock_bench", new("interlock_bench"), PW, "frames")
    r = w.proc_info.get("reader") or {}
    check(r.get("on_state") == "row", "on_state %r" % (r.get("on_state"),))
    check(r.get("missed") == "bus-off", "missed %r" % (r.get("missed"),))
    check(r.get("rows") == 36 and r.get("error") is None, "rows %r, error %r" % (r.get("rows"), r.get("error")))
    _, w = run_thread_tool("interlock_bench", new("interlock_bench"), PW, "sysexit")
    r = w.proc_info.get("reader") or {}
    check(r.get("error") == "SystemExit: stand-in exit",
          "canbench's record did not catch the SystemExit: reader %r, witness error %r"
          % (r, w.proc_info.get("error")))


TESTS = [thread_test(m) for m in THREAD_TOOLS] + [test_restart_error_frames, test_e4_device_calibration,
                                                   test_reader_modes]


# ---- mutants ------------------------------------------------------------------------------

_SRC = {}


def _src(mod):
    if mod.__name__ not in _SRC:
        with open(mod.__file__, encoding="utf-8") as f:
            _SRC[mod.__name__] = f.read()
    return _SRC[mod.__name__]


def _exec_into(mod, text):
    """text executed into mod. In proc_witness, classes defined again keep their old objects, with
    the new methods set on them, so the tools' subclasses and isinstance checks see the change (none
    of its methods uses super()). A tool's classes are simply replaced: the tests take them from
    the module when they run."""
    before = {k: v for k, v in mod.__dict__.items() if isinstance(v, type) and v.__module__ == mod.__name__}
    if mod.__name__ != "proc_witness":
        before = {}
    exec(compile(text, mod.__file__, "exec"), mod.__dict__)
    for k, orig in before.items():
        newer = mod.__dict__.get(k)
        if newer is orig or not isinstance(newer, type):
            continue
        for attr, val in list(newer.__dict__.items()):
            if attr in ("__dict__", "__weakref__"):
                continue
            try:
                setattr(orig, attr, val)
            except (AttributeError, TypeError):
                pass
        mod.__dict__[k] = orig


def _edit(mod_name, old_text, new_text):
    def on():
        mod = new(mod_name)
        src = _src(mod)
        n = src.count(old_text)
        if n != 1:
            raise RuntimeError("mutant text found %d times in %s: %r" % (n, mod_name, old_text[:60]))
        _exec_into(mod, src.replace(old_text, new_text))

    def off():
        mod = new(mod_name)
        _exec_into(mod, _src(mod))
    return on, off


ALL = [t.__name__ for t in TESTS]
MUTANTS = [
    ("missed-frames frames stop the reader", ALL[:7],
     _edit("proc_witness", 'ON_MISSED = "mark"', 'ON_MISSED = "stop"')),
    ("state frames counted, not rows", ALL[:7],
     _edit("proc_witness", 'ON_STATE = "row"', 'ON_STATE = "count"')),
    ("canbench's record catches Exception only", ["test_reader_modes"],
     _edit("proc_witness", "tick=tick,\n                 catch=BaseException,", "tick=tick,\n                 catch=Exception,")),
    ("the record's text kept with ReaderEnded's name", ALL[:6],
     _edit("proc_witness", "return e.text if isinstance(e, ReaderEnded) else", "return \"ReaderEnded: \" + e.text if isinstance(e, ReaderEnded) else")),
    ("a loop that ended on an exception ends quietly", ALL[:7],
     _edit("proc_witness", "    if rec.error is not None:\n        raise ReaderEnded(rec.error)\n", "")),
    ("ProcWitness: raw and receipt swapped", ["test_e4_device_calibration"],
     _edit("proc_witness", 'return {"raw_stamp": WC.raw_stamp(m), "receipt": WC.receipt(m)}',
           'return {"raw_stamp": WC.receipt(m), "receipt": WC.raw_stamp(m)}')),
    ("ProcWitness: the record's error not kept", ["test_e4_device_calibration"],
     _edit("proc_witness", '        self.info["error"] = rec.error\n', "")),
    ("ProcWitness: the child's stamp_stats not kept", ["test_e4_device_calibration"],
     _edit("proc_witness", "        self.child_stats = self._reader.record.extra\n", "")),
    ("thread witness: rows not counted for the load guard", ALL[:6],
     _edit("proc_witness", "        def row(m):\n            self._count_read(time.perf_counter())\n",
           "        def row(m):\n")),
    ("interlock: error frames kept as frames", ["test_interlock_bench"],
     _edit("interlock_bench", "            if m.is_error_frame:\n                self.errs.append((WC.raw_stamp(m), rx))",
           "            if False:\n                self.errs.append((WC.raw_stamp(m), rx))")),
    ("skip_method: seq counts kept frames only", ["test_skip_method_bench"],
     _edit("skip_method_bench", "                                    bytes(m.data).hex()))\n            self.seq += 1",
           "                                    bytes(m.data).hex()))\n                self.seq += 1")),
    ("slcan: error frames not counted", ["test_slcan_refusal_probe"],
     _edit("slcan_refusal_probe", "            self.errors += 1\n", "            pass\n")),
    ("trip6: the epoch clock as the receipt", ["test_trip6_rearm_check"],
     _edit("trip6_rearm_check", "        t, e = time.perf_counter(), time.time()\n        self.points",
           "        e, t = time.perf_counter(), time.time()\n        self.points")),
    ("wrong_bitrate: an error frame's epoch time as its receipt", ["test_wrong_bitrate_errors"],
     _edit("wrong_bitrate_errors", "            self.errors.append(p)\n", "            self.errors.append(e)\n")),
    ("x2_jam: every error frame a bus error", ["test_x2_jam_cases"],
     _edit("x2_jam_cases", "                if self.bus_error(m):\n", "                if True:\n")),
    ("x2_jam: no status sample", ["test_x2_jam_cases"],
     _edit("x2_jam_cases", "        self._status_tick()\n        self.read_guarded(", "        self.read_guarded(")),
    ("restart: error frames read as data", ["test_restart_error_frames"],
     _edit("restart_error_frames", "        PW.read_guarded(kv, stop, lambda m: witness_take(",
           "        PW.read_guarded(kv, stop, lambda m: m.is_error_frame or witness_take(")),
]


def _run(t):
    try:
        t()
        return None
    except Exception as e:                       # noqa: BLE001
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = 0
    print("-- %s" % ("control: every test, unmutated" if can_fail else "tests"), flush=True)
    failed = []
    for t in tests:
        outcome = _run(t)
        print("%s  %-28s %s" % ("ok  " if outcome is None else "FAIL", t.__name__, outcome or ""), flush=True)
        if outcome is not None:
            failed.append(t.__name__)
    if not can_fail:
        print("\n%d of %d passed" % (len(tests) - len(failed), len(tests)))
        return 1 if failed else 0
    if failed:
        print("\nREFUSED: the control fails (%s), so a mutant's failures would mean nothing; no mutant "
              "is counted" % ", ".join(failed))
        return 1
    print("-- mutants", flush=True)
    by_name = {t.__name__: t for t in TESTS}
    for label, targets, (on, off) in MUTANTS:
        try:
            on()
        except RuntimeError as e:
            print("FAIL  %-52s NOT APPLIED: %s" % (label, e), flush=True)
            bad += 1
            continue
        try:
            outcomes = [(n, _run(by_name[n])) for n in targets]
        finally:
            off()
        killer = next(((n, o) for n, o in outcomes if o is not None), None)
        print("%s  %-52s %s" % ("ok  " if killer else "FAIL", label,
                                ("killed by %s (%s)" % (killer[0], killer[1][:70])) if killer else
                                "STILL PASSES -- no check fails"), flush=True)
        bad += killer is None
    print("\n%d of %d mutants killed; the control passes" % (len(MUTANTS) - bad, len(MUTANTS)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
