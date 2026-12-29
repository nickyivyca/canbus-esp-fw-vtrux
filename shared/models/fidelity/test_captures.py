"""Tests of captures.py, the reader of the real captures. No real capture: the
tests write small logs of their own, make an archive of them in scratch/ with
canbench's converter, and read it through canbench's own server.

    python -B test_captures.py [--can-fail]

It needs CAN_TOOLS_DIR and a Python with numpy, cantools and pyarrow, and
canbench installed (captures.py --install).

  record        one frame's 24 bytes, written out here by hand
  whole_us      a time finer than a microsecond is refused
  archive       a log read from the archive gives the frames written, each
                time exact to the microsecond, in UTC
  frames_pin    one changed byte, one time later by a tick, one frame less and
                two frames changed over are each refused
  cover         a pin's ids and its channel say what is read; an id outside
                them is refused; a filter keeps only its ids
  log_order     two logs are joined in time; the wrong way round is refused
  file_pin      a BUSMASTER, a candump and a Vector ASC file are read under
                their sha256; a changed byte is refused before the parse
  raw_paths     a path out of the reverse-it folder and a top-level log of
                CANLogs are refused
  pin_shape     no pin, two pins, no sha256, no log, no cover are refused
  hide_server   a server that does not start is refused, without its command
  no_pyarrow    a Python that cannot read the archive is told so
  empty         a pin, a file and a filter that leave no frame are refused
  ids_seen      a new pin names each of its ids that has no frame
  cut           a last line without its end is left out, and a new pin names
                the log
  canbench      canbench from the clone, not the pinned commit, is refused
  pt_bus        the powertrain bus by content, and each way it is refused
  on_bus        the time's zero is the first frame of the ids asked for
  extractor     reference.py refuses a capture that is not its pin

--can-fail switches off each rule in turn. The test that guards it must then
fail. The unchanged tests must pass first.
"""

import os
import struct
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models.fidelity import captures as C             # noqa: E402
from vtrux_models.fidelity import reference as REF          # noqa: E402
from vtrux_models.fidelity.parallel import pmap             # noqa: E402

HEAD = ("***BUSMASTER Ver 3.2.2***\n***PROTOCOL CAN***\n"
        "***NOTE: PLEASE DO NOT EDIT THIS DOCUMENT***\n"
        "***[START LOGGING SESSION]***\n"
        "***START DATE AND TIME 1:3:2026 10:00:00:000***\n***HEX***\n"
        "***SYSTEM MODE***\n***START CHANNEL BAUD RATE***\n"
        "***CHANNEL 1 - Kvaser - 500000 bps***\n***END CHANNEL BAUD RATE***\n"
        "***START DATABASE FILES***\n***END DATABASE FILES***\n"
        "***<Time><Tx/Rx><Channel><CAN ID><Type><DLC><DataBytes>***\n")
START_US = 1772388000123456
# (tick of 0.1 ms, channel, id, data). The log starts at
# 10:00:00. None crosses midnight: the archive takes no such log.
LOG = [(0, 2, 0x410, "0102030405060708"), (13, 2, 0x18FFD4C0, "0c00000000000000"),
       (13, 1, 0x410, "ffff"), (20, 2, 0x051, "0011223344556677"),
       (10007, 2, 0x7DF, ""), (10011, 2, 0x410, "0102030405060709"),
       (20001, 2, 0x410, "01")]


def text(log):
    """A log's text. A string at its end is a last line without its end."""
    out, log, tail = [], list(log), ""
    if isinstance(log[-1], str):
        tail = log.pop()
    for tick, bus, i, data in log:
        s, t = divmod(tick + 36000 * 10000, 10000)
        d = " ".join(data[k:k + 2].upper() for k in range(0, len(data), 2))
        out.append("%02d:%02d:%02d:%04d Rx %d 0x%03X %s %d %s\n" % (
            s // 3600 % 24, s // 60 % 60, s % 60, t, bus, i,
            "x" if i > 0x7FF else "s", len(data) // 2, d))
    return HEAD + "".join(out) + tail


def recs_of(log, start_us=START_US):
    """The records the module's text describes, made here on their own."""
    return b"".join(struct.pack(
        "<qIHBB8s", start_us + 100 * tick, i, bus, i > 0x7FF,
        (len(data) // 2) * 17, bytes.fromhex(data)) for tick, bus, i, data in log)


class Archive:
    """A small archive in a scratch folder, set as this process's."""

    def __init__(self, **logs):
        self.logs = logs

    def __enter__(self):
        folder = os.path.dirname(os.path.dirname(C.use_canbench().__file__))
        from canbench.archive import parquet
        self.run = C.scratch_run("models-captures-test")
        d = self.run.__enter__()
        for name, (log, start) in self.logs.items():
            src = os.path.join(d, name + ".log")
            with open(src, "w", newline="\n") as f:
                f.write(text(log))
            parquet.convert(src, os.path.join(d, "vtrux"), name, first_us=start)
        serve = os.path.join(d, "serve.py")
        with open(serve, "w") as f:
            f.write("import sys\nsys.path.insert(0, %r)\n"
                    "from canbench.archive import remote as R\n"
                    "R.serve(sys.stdin.buffer, sys.stdout.buffer, "
                    "R.DirResolver(%r))\n" % (folder, d))
        os.environ["CANARCHIVE_LOCAL"] = "%s -B %s" % (sys.executable, serve)
        return d

    def __exit__(self, *exc):
        from canbench.archive import remote
        remote.close_connection()
        os.environ.pop("CANARCHIVE_LOCAL")
        return self.run.__exit__(*exc)


def pin(recs, *logs, ids="all", bus="all"):
    return {"frames": {"logs": ["canarchive://vtrux/%s.log" % x for x in logs],
                       "ids": ids, "bus": bus, "count": len(recs) // 24,
                       "sha256": C.digest(recs)}}


def refused(fn, *words, by=C.CaptureError):
    try:
        got = fn()
    except by as e:
        for w in words:
            assert w in str(e), "%r not in %r" % (w, str(e))
        return str(e)
    raise AssertionError("not refused: %r" % (got,))


class F:
    """A frame as canbench gives it."""

    def __init__(self, t, data=b"\x01\x02", dlc=2, ext=True, tx=False):
        self.timestamp, self.arbitration_id, self.bus = t, 0x18FFD4C0, 3
        self.data, self.dlc, self.is_extended, self.is_tx = data, dlc, ext, tx


# --------------------------------------------------------------------------

def test_record():
    want = bytes.fromhex("40420f0000000000" "c0d4ff18" "0300" "01" "22"
                         "0102000000000000")
    assert C.record(F(1.0)) == want, C.record(F(1.0)).hex()
    assert C.record(F(1.0, tx=True, ext=False, dlc=15))[14:16] == b"\x02\xf2"
    refused(lambda: C.record(F(1.0, bytes(12), 9)), "classic CAN")


def test_whole_us():
    for us in (1, 100, START_US, START_US + 1, START_US + 3):
        assert struct.unpack_from("<q", C.record(F(us / 1e6)))[0] == us, us
    refused(lambda: C.record(F(1.0000005)), "whole microsecond")


def test_archive():
    with Archive(a=(LOG, START_US)):
        c = C.read("a", pin(recs_of(LOG), "a"))
        assert c.recs.tobytes() == recs_of(LOG)
        assert c.t0_us == START_US and len(c) == 7
        assert list(c.frames()) == [
            (tick / 1e4, bus, i, bytes.fromhex(d)) for tick, bus, i, d in LOG]
        made = C.make_frames_pin(["canarchive://vtrux/a.log"])
        assert made == pin(recs_of(LOG), "a"), made
        refused(lambda: C.read("b", pin(b"", "b")), "FileNotFoundError", "b.log")


def test_frames_pin():
    byte = [LOG[0][:3] + ("0102030405060709",)] + LOG[1:]
    late = LOG[:4] + [(10008,) + LOG[4][1:]] + LOG[5:]
    short = LOG[:4] + LOG[5:]
    over = [LOG[0], LOG[2], LOG[1]] + LOG[3:]
    changed = {"byte": byte, "late": late, "short": short, "over": over}
    with Archive(**{k: (v, START_US) for k, v in changed.items()}):
        for k in changed:
            refused(lambda: C.read(k, pin(recs_of(LOG), k)), "not the pinned",
                    "%d frames" % len(changed[k]), "pinned 7")


def test_cover():
    some = [x for x in LOG if x[2] in (0x410, 0x7DF)]
    on2 = [x for x in some if x[1] == 2]
    with Archive(a=(LOG, START_US)):
        p = pin(recs_of(some), "a", ids="410 7DF")
        assert C.read("a", p).recs.tobytes() == recs_of(some)
        kept = C.read("a", p, {0x7DF})
        assert [x[2] for x in kept.frames()] == [0x7DF] and kept.t0_us == \
            START_US + 1000700
        refused(lambda: C.read("a", p, {0x410, 0x051}), "does not cover 051")
        p = pin(recs_of(on2), "a", ids="410 7DF", bus=2)
        assert C.read("a", p).recs.tobytes() == recs_of(on2)
        made = C.make_frames_pin(["canarchive://vtrux/a.log"], {0x7DF, 0x410}, 2)
        assert made == p, made


def test_log_order():
    later = START_US + 95000000000
    both = recs_of(LOG) + recs_of(LOG, later)
    with Archive(a=(LOG, START_US), b=(LOG, later)):
        c = C.read("ab", pin(both, "a", "b"))
        assert c.recs.tobytes() == both
        turned = recs_of(LOG, later) + recs_of(LOG)
        refused(lambda: C.read("ba", pin(turned, "b", "a")), "starts before")


def raw(d, path, body):
    p = os.path.join(d, "NotGit", "reverse-it", *path.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", newline="\n") as f:
        f.write(body)
    os.environ["REVERSE_IT_DIR"] = os.path.join(d, "NotGit", "reverse-it")
    return path


CANDUMP = "".join("(%d.%06d) can1 %s#%s\n" % x for x in (
    (1765657339, 202219, "054", "0011"), (1765657339, 203220, "18FFD4C0", "0C"),
    (1765657340, 202218, "054", "0012")))
ASC = ("date Sat Dec 13 08:22:19 PM 2026\nbase hex  timestamps absolute\n"
       "no internal events logged\n"
       "   0.012300 1  054             Rx   d 2 00 11\n"
       "   1.012299 1  18FFD4C0        Rx   d 1 0C\n")


def test_file_pin():
    was = os.environ.get("REVERSE_IT_DIR")
    try:
        with C.scratch_run("models-captures-test") as d:
            for body, want in (
                    (text(LOG), recs_of(LOG, 0)),
                    (CANDUMP, struct.pack("<qIHBB8s", 0, 0x54, 1, 0, 0x22, b"\0\x11")
                     + struct.pack("<qIHBB8s", 1001, 0x18FFD4C0, 1, 1, 0x11, b"\x0c")
                     + struct.pack("<qIHBB8s", 999999, 0x54, 1, 0, 0x22, b"\0\x12")),
                    (ASC, struct.pack("<qIHBB8s", 0, 0x54, 1, 0, 0x22, b"\0\x11")
                     + struct.pack("<qIHBB8s", 999999, 0x18FFD4C0, 1, 1, 0x11,
                                   b"\x0c"))):
                p = C.make_file_pin(raw(d, "projects/vtrux/logs/x/a.log", body))
                assert C.read("a", p).recs.tobytes() == want, body[:40]
                few = C.read("a", p, {0x18FFD4C0})
                assert {x[2] for x in few.frames()} == {0x18FFD4C0}
                raw(d, "projects/vtrux/logs/x/a.log", body[:-3] + "7\n")
                refused(lambda: C.read("a", p), "a.log", "pinned")
            os.remove(C.raw_path(p["file"]["path"]))
            refused(lambda: C.read("a", p), "No such file")
    finally:
        os.environ.pop("REVERSE_IT_DIR")
        if was is not None:
            os.environ["REVERSE_IT_DIR"] = was


def test_raw_paths():
    was = os.environ.get("REVERSE_IT_DIR")
    try:
        with C.scratch_run("models-captures-test") as d:
            raw(d, "projects/x.log", "")
            up = os.path.realpath(d)
            assert os.path.realpath(C.raw_path("projects/x.log")) == \
                os.path.join(up, "NotGit", "reverse-it", "projects", "x.log")
            assert os.path.realpath(C.raw_path("CANLogs/VtruxLogs/debug/x.log")) \
                == os.path.join(up, "CANLogs", "VtruxLogs", "debug", "x.log")
            for bad in ("../x.log", "/x.log", "a/../../x.log", "a//x.log",
                        "C:/x.log", "a\\x.log"):
                refused(lambda: C.raw_path(bad), "not a path under")
            refused(lambda: C.raw_path("CANLogs/VtruxLogs/x.log"), "Pin its frames")
    finally:
        os.environ.pop("REVERSE_IT_DIR")
        if was is not None:
            os.environ["REVERSE_IT_DIR"] = was


def test_pin_shape():
    ok = pin(b"", "a")
    f = {"file": {"path": "a/b.log", "sha256": "0" * 64}}

    def but(**kw):
        return {"frames": dict(ok["frames"], **kw)}
    for cap, word in (({"for": ["B1"]}, "none"), (dict(ok, **f), "frames and file"),
                      (but(sha256=None), "no sha256"), (but(logs=[]), "no log"),
                      (but(ids=None), "covers"), (but(ids="x"), "covers"),
                      (but(ids=""), "covers no id"), (but(bus=None), "covers"),
                      ({"file": {"sha256": "0" * 64}}, "no path")):
        refused(lambda: C.check_pin("c", cap), word)
    refused(lambda: C.read("c", but(logs=["logs/a.log"])), "canarchive://")


def test_empty():
    log = ["canarchive://vtrux/a.log"]
    with Archive(a=(LOG, START_US)):
        for ids, bus in ((None, 9), ({0x410, 0x051}, 9), ({0x7DE}, None)):
            refused(lambda: C.make_frames_pin(log, ids, bus), "a.log: no frame",
                    "channel %s" % ("all" if bus is None else bus))
        # the pin that was made of nothing, and read back, until 2026-12-28
        refused(lambda: C.read("a", pin(b"", "a", ids="7DE")), "no frame", "7DE")
        refused(lambda: C.read("a", pin(b"", "a", ids="410", bus=9)),
                "no frame", "channel 9")
        refused(lambda: C.read("a", pin(recs_of(LOG), "a"), {0x7DE}), "no frame")
    was = os.environ.get("REVERSE_IT_DIR")
    try:
        with C.scratch_run("models-captures-test") as d:
            some = C.make_file_pin(raw(d, "projects/b.log", text(LOG)))
            refused(lambda: C.read("b", some, {0x7DE}), "no frame", "7DE")
            raw(d, "projects/a.log", HEAD)
            refused(lambda: C.make_file_pin("projects/a.log"), "no frame")
    finally:
        os.environ.pop("REVERSE_IT_DIR")
        if was is not None:
            os.environ["REVERSE_IT_DIR"] = was


def test_ids_seen():
    log = ["canarchive://vtrux/a.log"]
    with Archive(a=(LOG, START_US)):
        some = [x for x in LOG if x[2] == 0x410]
        want = pin(recs_of(some), "a", ids="410 7DE 18FFD4C1")
        want["frames"]["no_frame"] = "7DE 18FFD4C1"
        made = C.make_frames_pin(log, {0x410, 0x7DE, 0x18FFD4C1})
        assert made == want, made
        assert C.read("a", made).recs.tobytes() == recs_of(some)
        # there, but not on the channel asked for
        made = C.make_frames_pin(log, {0x410, 0x051}, 1)
        assert made["frames"]["no_frame"] == "051", made


def test_cut():
    """As vtrux_20260726_191901_T8.log ends: 8 bytes announced, 2.5 written."""
    a, b = "canarchive://vtrux/a.log", "canarchive://vtrux/b.log"
    with Archive(a=(LOG + ["10:00:02:0002 Rx 2 0x410 s 8 02 06 4"], START_US),
                 b=(LOG, START_US + 10000000)):
        assert C.read("a", pin(recs_of(LOG), "a")).recs.tobytes() == recs_of(LOG)
        got = C.read("a", pin(recs_of(LOG), "a"), {0x410})
        assert len(got) == sum(x[2] == 0x410 for x in LOG)
        made = C.make_frames_pin([a, b])["frames"]
        assert made["cut"] == [a] and made["count"] == 2 * len(LOG), made
        assert "cut" not in C.make_frames_pin([b])["frames"]


def test_hide_server():
    C.use_canbench()
    os.environ["CANARCHIVE_LOCAL"] = '"%s" -c "raise SystemExit" /a/mirror' \
        % sys.executable
    try:
        said = refused(lambda: C.read("a", pin(b"", "a")), "no hello", "a.log",
                       "$CANARCHIVE_LOCAL")
    finally:
        os.environ.pop("CANARCHIVE_LOCAL")
    assert "mirror" not in said, said


def test_no_pyarrow():
    C.use_canbench()
    sys.modules["canbench.archive.direct"] = None
    try:
        refused(lambda: C.read("a", pin(b"", "a")), "pyarrow")
    finally:
        del sys.modules["canbench.archive.direct"]


def test_canbench():
    code = ("import os, sys\nsys.path[:0] = [%r, os.environ['CAN_TOOLS_DIR']]\n"
            "%s\nfrom vtrux_models.fidelity import captures as C\n"
            "try:\n    print(C.use_canbench().__file__)\n"
            "except C.CaptureError as e:\n    print('refused', e)\n")
    here = os.path.join(os.path.dirname(HERE), "python")
    for first, word in (("import canbench", "already imported"), ("", None)):
        said = subprocess.run([sys.executable, "-B", "-c", code % (here, first)],
                              capture_output=True, text=True).stdout
        assert (word in said) if word else ("scratch" in said and
                                            "refused" not in said), said


def test_pt_bus():
    six = sorted(C.PT_ANCHORS)[:6]
    c = C.Capture("a", recs_of([(k, 2, i, "00") for k, i in enumerate(six)]
                               + [(9, 1, 0x7DF, "00")]))
    assert c.evidence() == {1: (0, set(), 1), 2: (6, set(six), 6)}, c.evidence()
    assert c.pt_bus()[0] == 2
    no = C.BusUnresolved
    two = recs_of([(k, 1 + k % 2, i, "00") for k, i in enumerate(six)])
    refused(C.Capture("a", two).pt_bus, "do not separate", by=no)
    few = recs_of([(k, 2, i, "00") for k, i in enumerate(six[:4])])
    refused(C.Capture("a", few).pt_bus, "fewer than 5", by=no)
    refused(C.Capture("a", b"").pt_bus, "no powertrain anchor", by=no)


def test_on_bus():
    log = [(0, 2, 0x649, "09"), (5, 1, 0x410, "01"), (10, 2, 0x410, "02"),
           (15, 2, 0x7DF, "05"), (20, 2, 0x649, "03"), (30, 2, 0x410, "04")]
    c = C.Capture("a", recs_of(log))
    assert list(c.on_bus(2, {0x410}, {0x649})) == [
        (0.0, 0x410, b"\2"), (0.001, 0x649, b"\3"), (0.002, 0x410, b"\4")]
    assert list(c.on_bus(3, {0x410})) == []


def test_extractor():
    with Archive(a=(LOG, START_US)):
        bad = dict(pin(recs_of(LOG[1:]), "a"), **{"for": ["B1"]})
        refused(lambda: REF.extract({"c": bad}, 1), "not the pinned", by=REF.Refused)
        none = {"files": [["a.log", "0" * 64]], "for": ["B1"]}
        refused(lambda: REF.extract({"b": bad, "c": none}, 1), "c: ", "one pin",
                by=REF.Refused)


TESTS = [test_record, test_whole_us, test_archive, test_frames_pin, test_cover,
         test_log_order, test_file_pin, test_raw_paths, test_pin_shape,
         test_empty, test_ids_seen, test_cut, test_hide_server, test_no_pyarrow,
         test_canbench, test_pt_bus,
         test_on_bus, test_extractor]


def _rule(name):
    return (lambda: C.RULES.__setitem__(name, False),
            lambda: C.RULES.__setitem__(name, True), name)


def _set(name, value):
    old = getattr(C, name)
    return (lambda: setattr(C, name, value), lambda: setattr(C, name, old),
            "%s=%r" % (name, value))


MUTANTS = [
    (_rule("whole_us"), test_whole_us),
    (_rule("frames_pin"), test_frames_pin),
    (_rule("frames_pin"), test_extractor),
    (_rule("cover"), test_cover),
    (_rule("bus"), test_cover),
    (_rule("log_order"), test_log_order),
    (_rule("file_pin"), test_file_pin),
    (_rule("archived"), test_raw_paths),
    (_rule("empty"), test_empty),
    (_rule("ids_seen"), test_ids_seen),
    (_rule("cut"), test_cut),
    (_rule("hide_server"), test_hide_server),
    (_set("EXTENDED", 0), test_archive),
    (_set("SENT", 0), test_record),
    (_set("PT_MIN_ANCHORS", 1), test_pt_bus),
]


def outcome(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def run_all():
    failed = []
    for t, o in zip(TESTS, pmap(lambda i: outcome(TESTS[i]), len(TESTS))):
        print("%-5s %-20s %s" % ("ok" if o is None else "FAIL", t.__name__, o or ""))
        if o is not None:
            failed.append(t.__name__)
    return failed


def can_fail():
    def one(i):
        (on, off, _name), t = MUTANTS[i]
        on()
        try:
            return outcome(t)
        finally:
            off()
    caught = 0
    for ((_on, _off, name), _t), o in zip(MUTANTS, pmap(one, len(MUTANTS))):
        print("%-9s %-20s %s" % ("caught" if o else "SURVIVED", name,
                                 (o or "")[:120]))
        caught += o is not None
    print("\nRESULT: %d tests pass; %d of %d mutants caught"
          % (len(TESTS), caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


def main():
    failed = run_all()
    if failed:
        print("\nFAIL -- %s" % ", ".join(failed))
        return 1
    if "--can-fail" in sys.argv[1:]:
        return can_fail()
    print("\n%d of %d passed" % (len(TESTS), len(TESTS)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
