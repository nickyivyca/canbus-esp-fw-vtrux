"""Tests for capture_filter.py (spec 9.1; tester, 2026-12-18, the
charge-interposer reviewer's tracker row "Capture read errors through the
filter"). No hardware, no real capture; needs REVERSE_IT_DIR for
charge_cmd_filter.sh, which the identity cases run beside the filter.

    python3.13 -B test_capture_filter.py [--can-fail]

  1. identity    on made-up captures, the output is byte-identical to
                 charge_cmd_filter.sh's: header lines, matching and
                 near-miss lines, CRLF, no newline at the end, fewer than
                 20 lines, a '***' header longer than 20 lines, an empty
                 file, several files, and a 64-byte read size so lines
                 cross the reads
  2. order       order_by_header puts the files in START DATE order (one
                 with no header last), the output identical to the script
                 run on that order; without it, the order given is kept
  3. one-read    each capture is opened once, and its sha256 is the hash
                 of its bytes
  4. pin         a capture that is not its pin is refused, and the output
                 removed; with no pins nothing is checked
  5. read-error  an I/O error (EIO) in the first read and in a later one is
                 refused as a read error, and the output removed
  6. short-read  a capture that ends early, and one that grows while read,
                 are refused as a short read
  7. grep-error  grep exiting 2 (a bad pattern) is refused
  8. binary      a capture with a NUL byte, and one with bytes that are not
                 UTF-8, are refused (grep's "binary file matches" on
                 stderr; the script's output would be cut short silently)

--can-fail switches off each of capture_filter.RULES in turn and runs the
test that guards it, which must then fail; a control run must pass first.
"""

import errno
import hashlib
import os
import subprocess
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "python"))
from vtrux_models.fidelity import capture_filter as CF      # noqa: E402
from vtrux_models.fidelity import captures                  # noqa: E402

HDR = ("***BUSMASTER Ver 3.2.2***\n"
       "***PROTOCOL CAN***\n"
       "***NOTE: PLEASE DO NOT EDIT THIS DOCUMENT***\n"
       "***[START LOGGING SESSION]***\n"
       "***START DATE AND TIME %s***\n"
       "***HEADER END***\n"
       "***<Time><Tx/Rx><Channel><CAN ID><Type><DLC><DataBytes>***\n")

BODY = ("10:00:00:0001 Rx 3 0x18EFC000 x 8 01 02 03 04 05 06 07 08\n"
        "10:00:00:0002 Rx 3 0x18EFC001 x 8 01 02 03 04 05 06 07 08\n"
        "10:00:00:0003 Rx 2 0x410 s 8 00 00 00 00 00 00 00 00\n"
        "10:00:00:0004 Rx 2 0x4100 s 8 00 00 00 00 00 00 00 00\n"
        "10:00:00:0005 Rx 2 0x50 s 8 aa bb cc dd ee ff 00 11\n"
        "10:00:00:0006 Rx 2 0x051 s 8 aa bb cc dd ee ff 00 11\n"
        "10:00:00:0007 Rx 2 0x596 s 2 01 02\n"
        "10:00:00:0008 Rx 2 0x18FFD8C0 x 8 63 00 00 00 00 00 00 00\n"
        "10:00:00:0009 Rx 2 0x123 s 1 ff\n")


def put(d, name, text):
    p = os.path.join(d, name)
    with open(p, "wb") as f:
        f.write(text.encode() if isinstance(text, str) else text)
    return p


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def run_script(out, files):
    """reverse-it's charge_cmd_filter.sh."""
    subprocess.run(["bash", os.path.join(
        os.environ["REVERSE_IT_DIR"], "projects", "vtrux", "notes",
        "artifacts", "charge_cmd_filter.sh"), out] + list(files),
        check=True, stdout=subprocess.DEVNULL)


def same_as_script(d, files, order_by_header=False, tag="x"):
    mine, theirs = os.path.join(d, tag + ".mine"), os.path.join(d, tag + ".sh")
    order, hashes = CF.filter_captures(mine, files, None, order_by_header)
    run_script(theirs, order)
    with open(mine, "rb") as a, open(theirs, "rb") as b:
        x, y = a.read(), b.read()
    assert x == y, "%s: differs from the script (%d vs %d bytes)" % (
        tag, len(x), len(y))
    assert x, "%s: empty output" % tag
    return order, hashes, x


class Chunk(object):
    def __init__(self, n):
        self.n, self.old = n, CF.CHUNK

    def __enter__(self):
        CF.CHUNK = self.n

    def __exit__(self, *a):
        CF.CHUNK = self.old


class Faulty(object):
    """A capture's file object that fails: EIO once `fail_at` bytes are
    asked past, EOF after `stop_at` bytes, or the file grown by `grow`
    bytes after the first read."""
    def __init__(self, path, fail_at=None, stop_at=None, grow=None):
        self.path, self.f = path, open(path, "rb")
        self.n, self.fail_at, self.stop_at, self.grow = 0, fail_at, stop_at, grow
        self.reads = 0

    def fileno(self):
        return self.f.fileno()

    def read(self, k):
        self.reads += 1
        if self.fail_at is not None and self.n + k > self.fail_at:
            raise OSError(errno.EIO, "Input/output error")
        if self.stop_at is not None:
            k = max(0, min(k, self.stop_at - self.n))
        b = self.f.read(k) if k else b""
        self.n += len(b)
        if self.grow and self.reads == 1:
            with open(self.path, "ab") as g:
                g.write(b"x" * self.grow)
        return b

    def close(self):
        self.f.close()


class Opener(object):
    def __init__(self, **kw):
        self.kw, self.opened, self.real = kw, [], CF.open_capture

    def __enter__(self):
        CF.open_capture = self
        return self

    def __call__(self, path):
        self.opened.append(path)
        return Faulty(path, **self.kw) if self.kw else self.real(path)

    def __exit__(self, *a):
        CF.open_capture = self.real


def refused(fn, *words):
    try:
        fn()
    except CF.CaptureRefused as e:
        for w in words:
            assert w in str(e), "refused, but %r is not in: %s" % (w, e)
        return str(e)
    raise AssertionError("not refused (want: %s)" % ", ".join(words))


def big(d, name="big.log", n=200):
    return put(d, name, HDR % "1:3:2026 10:00:00:000" + BODY * n)


# ---- the tests -------------------------------------------------------------
def test_identity():
    with captures.scratch_run("models-filter-test") as d:
        h = HDR % "1:3:2026 10:00:00:000"
        cases = {
            "plain": h + BODY * 3,
            "crlf": (h + BODY).replace("\n", "\r\n"),
            "no-final-newline": h + BODY.rstrip("\n"),
            "short": "***START DATE AND TIME 1:3:2026 10:00:00:000***\n" + BODY[:120],
            "long-header": "".join("***line %d***\n" % i for i in range(30)) + BODY,
            "match-no-newline": h + "10:00:00:0001 Rx 3 0x410 s 1 00 ",
        }
        for tag, text in sorted(cases.items()):
            same_as_script(d, [put(d, tag + ".log", text)], tag=tag)
        empty = put(d, "empty.log", "")
        a = put(d, "a.log", h + BODY)
        b = put(d, "b.log", BODY * 2)
        same_as_script(d, [a, empty, b], tag="several")
        same_as_script(d, [empty, a], tag="empty-first-file")
        with Chunk(64):
            same_as_script(d, [big(d), a], tag="small-reads")


def test_order():
    with captures.scratch_run("models-filter-test") as d:
        late = put(d, "t1.log", HDR % "2:3:2026 09:00:00:000" + BODY)
        none = put(d, "t2.log", BODY)
        early = put(d, "t3.log", (HDR % "1:3:2026 23:59:59:000") + BODY[:200])
        order, _h, out = same_as_script(d, [late, none, early], True, "by-header")
        assert order == [early, late, none], [os.path.basename(p) for p in order]
        assert out.startswith(b"***BUSMASTER"), out[:40]
        order, _h, _o = same_as_script(d, [late, none, early], False, "as-given")
        assert order == [late, none, early], order


def test_one_read():
    with captures.scratch_run("models-filter-test") as d:
        a, b = big(d, "a.log"), put(d, "b.log", HDR % "1:3:2026 10:00:00:000")
        with Opener() as op, Chunk(256):
            _o, hashes = CF.filter_captures(os.path.join(d, "out"), [b, a],
                                            None, True)
        assert sorted(op.opened) == sorted([a, b]), op.opened
        assert hashes == {a: sha(a), b: sha(b)}, hashes


def test_pin():
    with captures.scratch_run("models-filter-test") as d:
        a = big(d)
        out = os.path.join(d, "out")
        CF.filter_captures(out, [a], [sha(a)])
        assert os.path.isfile(out)
        refused(lambda: CF.filter_captures(out, [a], ["0" * 64]),
                "pinned", "changed")
        assert not os.path.exists(out), "output kept after a refusal"
        CF.filter_captures(out, [a], None)          # no pins, no check
        b = put(d, "b.log", HDR % "1:3:2026 09:00:00:000")
        refused(lambda: CF.filter_captures(out, [a, b], [sha(a), "1" * 64],
                                           True), "pinned")
        assert not os.path.exists(out)


def test_read_error():
    with captures.scratch_run("models-filter-test") as d:
        a = big(d)
        out = os.path.join(d, "out")
        for at in (10, os.path.getsize(a) // 2):
            with Opener(fail_at=at), Chunk(64):
                refused(lambda: CF.filter_captures(out, [a], [sha(a)]),
                        "read error", "Input/output error")
            assert not os.path.exists(out), "output kept after a read error"
        with Opener(fail_at=os.path.getsize(a) // 2), Chunk(64):
            refused(lambda: CF.filter_captures(out, [a], None), "read error")


def test_short_read():
    with captures.scratch_run("models-filter-test") as d:
        a = big(d)
        out = os.path.join(d, "out")
        with Opener(stop_at=os.path.getsize(a) - 100), Chunk(64):
            refused(lambda: CF.filter_captures(out, [a], None), "short read")
        assert not os.path.exists(out)
        with Opener(grow=50), Chunk(64):
            refused(lambda: CF.filter_captures(out, [a], None), "short read")


def test_grep_error():
    with captures.scratch_run("models-filter-test") as d:
        a = big(d)
        out = os.path.join(d, "out")
        old = CF.PATTERN
        CF.PATTERN = "(unclosed"
        try:
            refused(lambda: CF.filter_captures(out, [a], None), "grep exit")
        finally:
            CF.PATTERN = old
        assert not os.path.exists(out)


def test_binary():
    """A NUL byte or bytes that are not UTF-8 make grep stop printing lines
    and say "binary file matches" on stderr: the script's output would be
    cut short without an error. The filter refuses instead."""
    with captures.scratch_run("models-filter-test") as d:
        h = HDR % "1:3:2026 10:00:00:000"
        out = os.path.join(d, "out")
        for tag, text in (("nul", (h + BODY + "\x00junk\n" + BODY).encode()),
                          ("not-utf8", h.encode() + b"10:00 Rx 2 0x410 s 1 "
                           b"\xff\xfe \n" + BODY.encode())):
            p = put(d, tag + ".log", text)
            refused(lambda: CF.filter_captures(out, [p], None), "binary")
            assert not os.path.exists(out), tag


TESTS = [test_identity, test_order, test_one_read, test_pin, test_read_error,
         test_short_read, test_grep_error, test_binary]

MUTANTS = [
    ("read_error", test_read_error),
    ("short_read", test_short_read),
    ("pin", test_pin),
    ("grep_status", test_grep_error),
    ("grep_status", test_binary),
]


def outcome(t):
    try:
        t()
        return None
    except Exception as e:
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def run_all():
    failed = []
    for t in TESTS:
        o = outcome(t)
        print("%-5s %-18s %s" % ("ok" if o is None else "FAIL", t.__name__,
                                 o or ""))
        if o is not None:
            failed.append(t.__name__)
    return failed


def can_fail():
    failed = run_all()
    if failed:
        print("\nREFUSED: the control fails (%s); no mutant is counted"
              % ", ".join(failed))
        return 1
    caught = 0
    for rule, t in MUTANTS:
        CF.RULES[rule] = False
        try:
            o = outcome(t)
        finally:
            CF.RULES[rule] = True
        print("%-9s %-12s %s" % ("caught" if o else "SURVIVED", rule,
                                 (o or "")[:120]))
        caught += o is not None
    print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
    return 0 if caught == len(MUTANTS) else 1


def main():
    if "--can-fail" in sys.argv[1:]:
        return can_fail()
    try:
        failed = run_all()
    except Exception:
        traceback.print_exc()
        return 1
    print("\n%d of %d passed" % (len(TESTS) - len(failed), len(TESTS)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
