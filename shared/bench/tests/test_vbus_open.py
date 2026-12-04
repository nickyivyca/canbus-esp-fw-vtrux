"""Tests of the host-confined virtual CAN bus (vtrux_bench.run.vbus_open), on
real python-can udp_multicast buses. No hardware.

    python -B shared/bench/tests/test_vbus_open.py            every test
    python -B shared/bench/tests/test_vbus_open.py --can-fail  every test
        unmutated first (the control, which must pass, or no mutant is
        counted), then again under each of its mutants (a broken copy of
        the rule it guards), each of which must make it FAIL
    python -B shared/bench/tests/test_vbus_open.py NAME...     some tests

Taken from gen-inhibit's test_gi_vbus.py parts 1 and 2 (the refusals on real
buses broken on purpose, and the clean open) and from the charge-interposer's
bus.py (the echo tracker, drop_echoes, the break handler and the segment
check). gen-inhibit's bench runs against the LAN counters stay in
gen-inhibit: they run its benches.

  test_clean_open     a real open, asked for with hop_limit=0 (python-can's
                      default is 1): the TTL read from the socket is 0, say()
                      gets the "TTL read back 0" line, the receive buffer is
                      enlarged and logged
  test_delivery       a frame sent on one confined bus reaches a second one on
                      the same group and port (IP_MULTICAST_IF not pinned to
                      loopback: python-can joins with INADDR_ANY, so a pinned
                      interface would deliver nothing)
  test_ttl_not_zero   a bus opened with python-can's hop_limit=1 whose set is
                      ignored reads TTL 1 back: refused, and the bus shut down
  test_no_socket      a bus with no reachable _multicast._socket: refused
                      (fails closed), and the bus shut down
  test_set_fails      a setsockopt that raises: refused
  test_needs_group    no group or no port: refused, no bus opened
  test_rx_buffer      enlarge_rx_buffer returns the size read back; None with
                      no socket or a failing set, never a refusal
  test_echoes         EchoSuppressor drops one read-back per frame sent, keyed
                      on id, extended flag and data, and clears over
                      max_pending
  test_drop_echoes    echoes (is_rx False) dropped, a received frame
                      returned, keep=True passes echoes, and past the
                      deadline at most ECHOES_PAST_DEADLINE more are read
  test_break_handler  with SIGBREAK, a break goes to SIGINT's handler of the
                      moment, or raises KeyboardInterrupt for a default one;
                      without SIGBREAK nothing is installed
  test_segments       segments on their own ports pass; two on one port are
                      refused, naming both

Each bus here is on a group in 239.0.198.0/24, on ports from
44000 + 10 x (pid mod 400). Only buses opened with hop_limit=0 and confined
send; the broken buses send nothing.

A mutant is a text edit of vbus_open.py's source, executed into the module;
an edit whose text is not found exactly once is NOT APPLIED and counts as a
failure.
"""

import logging
import os
import socket
import sys
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from vtrux_bench.run import vbus_open as VO          # noqa: E402

try:
    import can
except ImportError:                                  # pragma: no cover
    can = None

SRC = VO.__file__
PORT0 = 44000 + 10 * (os.getpid() % 400)
_next = [0]


def seg():
    """A group and port no other test here uses."""
    _next[0] += 1
    return "239.0.198.%d" % _next[0], PORT0 + _next[0]


def check(ok, what):
    if not ok:
        raise AssertionError(what)


class Log(logging.Handler):
    def __init__(self):
        super().__init__(logging.DEBUG)
        self.lines = []
        self.log = logging.getLogger("test_vbus_open.%d" % id(self))
        self.log.setLevel(logging.DEBUG)
        self.log.propagate = False
        self.log.addHandler(self)

    def emit(self, record):
        self.lines.append(record.getMessage())


# ---- broken buses -------------------------------------------------------

class SetIsNoop:
    """A real socket whose setsockopt does nothing, so its TTL stays as opened."""

    def __init__(self, sock):
        self._s = sock

    def setsockopt(self, *a):
        pass

    def __getattr__(self, k):
        return getattr(self._s, k)


class SetFails(SetIsNoop):
    def setsockopt(self, *a):
        raise OSError("injected")


def broken_can(breaker, made):
    """A stand-in python-can whose Bus is a real one opened with python-can's
    default hop_limit=1, then broken by breaker. Its shutdowns are counted."""
    def bus_factory(**kw):
        kw["hop_limit"] = 1
        b = can.interface.Bus(**kw)
        b.shut = 0
        real_shutdown = b.shutdown

        def shutdown():
            b.shut += 1
            real_shutdown()
        b.shutdown = shutdown
        made.append(b)
        breaker(b)
        return b
    return types.SimpleNamespace(interface=types.SimpleNamespace(Bus=bus_factory),
                                 __version__=can.__version__)


def wrap(cls):
    def f(b):
        b._multicast._socket = cls(b._multicast._socket)
    return f


def open_broken(breaker):
    """-> (refusal or None, each bus's shutdown count when open_virtual
    returned). Every socket is closed after, so the counts are taken first."""
    made, dropped = [], []

    def drop(b):
        dropped.append(b._multicast)
        b._multicast = None
    g, p = seg()
    try:
        try:
            b = VO.open_virtual(g, p, can_mod=broken_can(drop if breaker is None else breaker,
                                                         made))
        except VO.Refused as e:
            return e, [m.shut for m in made]
        shuts = [m.shut for m in made]
        b.shutdown()
        return None, shuts
    finally:
        for b in made:
            if not b.shut:
                try:
                    b.shutdown()
                except Exception:
                    pass
        for m in dropped:
            try:
                m._socket.close()
            except Exception:
                pass


def refused(e, what):
    check(e is not None, "%s: not refused" % what)
    check(isinstance(e, SystemExit), "%s: the refusal is not a SystemExit" % what)
    check(VO.GUIDE in str(e.code), "%s: the refusal does not point to the rules: %s"
          % (what, str(e.code).splitlines()[0]))


# ---- tests --------------------------------------------------------------

def recording_can(asked):
    """A stand-in python-can that records the Bus arguments and opens the real
    bus with them unchanged."""
    def bus_factory(**kw):
        asked.append(dict(kw))
        return can.interface.Bus(**kw)
    return types.SimpleNamespace(interface=types.SimpleNamespace(Bus=bus_factory),
                                 __version__=can.__version__)


def test_clean_open():
    said, log, asked = [], Log(), []
    g, p = seg()
    b = VO.open_virtual(g, p, logger=log.log, say=said.append, can_mod=recording_can(asked))
    try:
        check(len(asked) == 1 and asked[0].get("hop_limit") == 0
              and asked[0].get("interface") == "udp_multicast",
              "not opened as udp_multicast with hop_limit=0: %r" % asked)
        ttl = b._multicast._socket.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL)
        check(ttl == 0, "TTL read back from the socket is %d, not 0" % ttl)
        check(said == ["%s:%d multicast TTL read back 0 -- confined to this host" % (g, p)],
              "say() got %r" % said)
        rcv = b._multicast._socket.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        check(("rx buffer: %d bytes" % rcv) in log.lines,
              "no 'rx buffer' line with the size read back (%d): %r" % (rcv, log.lines))
    finally:
        b.shutdown()


def test_delivery():
    g, p = seg()
    rx = VO.open_virtual(g, p)
    tx = VO.open_virtual(g, p)
    try:
        sent = can.Message(arbitration_id=0x123, data=b"\x01\x02\x03", is_extended_id=False)
        tx.send(sent)
        got = None
        end = time.monotonic() + 2.0
        while time.monotonic() < end:
            m = rx.recv(0.2)
            if m is not None and m.arbitration_id == 0x123:
                got = m
                break
        check(got is not None, "a frame sent on one confined bus did not reach another "
              "on the same group and port")
        check(bytes(got.data) == b"\x01\x02\x03", "data changed: %r" % bytes(got.data))
    finally:
        tx.shutdown()
        rx.shutdown()


def test_ttl_not_zero():
    e, shuts = open_broken(wrap(SetIsNoop))
    refused(e, "TTL 1 left after the set")
    check("not 0" in str(e.code), "the refusal does not say the TTL is not 0: %s"
          % str(e.code).splitlines()[0])
    check(shuts == [1], "the refused bus was not shut down once: %r" % shuts)


def test_no_socket():
    e, shuts = open_broken(None)
    refused(e, "no reachable _multicast._socket")
    check("cannot reach" in str(e.code), "the refusal does not say the socket cannot be "
          "reached: %s" % str(e.code).splitlines()[0])
    check(shuts == [1], "the refused bus was not shut down once: %r" % shuts)


def test_set_fails():
    e, _ = open_broken(wrap(SetFails))
    refused(e, "a setsockopt that raises")
    check("could not set" in str(e.code), "the refusal does not say the set failed: %s"
          % str(e.code).splitlines()[0])


def test_needs_group():
    for g, p in ((None, PORT0), ("239.0.198.250", None)):
        made = []
        try:
            VO.open_virtual(g, p, can_mod=broken_can(lambda b: None, made))
        except VO.Refused:
            pass
        else:
            raise AssertionError("group %r port %r not refused" % (g, p))
        check(not made, "a bus was opened for group %r port %r" % (g, p))


def test_rx_buffer():
    g, p = seg()
    b = VO.open_virtual(g, p)
    try:
        got = VO.enlarge_rx_buffer(b, want=1 << 20)
        rcv = b._multicast._socket.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
        check(got == rcv, "returned %r, the socket reads %d" % (got, rcv))
        real = b._multicast._socket
        b._multicast._socket = SetFails(real)
        check(VO.enlarge_rx_buffer(b) is None, "a failing set did not give None")
        b._multicast._socket = real
        m = b._multicast
        b._multicast = None
        check(VO.enlarge_rx_buffer(b) is None, "no socket did not give None")
        b._multicast = m
    finally:
        b.shutdown()


def _msg(i, data, ext=False, is_rx=True):
    return types.SimpleNamespace(arbitration_id=i, data=data, is_extended_id=ext,
                                 is_rx=is_rx)


def test_echoes():
    s = VO.EchoSuppressor()
    a = _msg(0x10, b"\x01")
    s.sent(a)
    s.sent(a)
    check(not s.is_echo(_msg(0x10, b"\x02")), "other data taken as an echo")
    check(not s.is_echo(_msg(0x10, b"\x01", ext=True)), "an extended id taken as an echo")
    check(not s.is_echo(_msg(0x11, b"\x01")), "another id taken as an echo")
    check(s.is_echo(a) and s.is_echo(a), "two frames sent, not two echoes dropped")
    check(not s.is_echo(a), "a third read-back dropped for two frames sent")
    small = VO.EchoSuppressor(max_pending=3)
    for i in range(4):
        small.sent(_msg(i, b""))
    check(not small.is_echo(_msg(0, b"")), "the record not cleared over max_pending")


class EchoBus:
    def __init__(self, queue):
        self.q = list(queue)
        self.reads = 0

    def _recv_internal(self, timeout):
        self.reads += 1
        if not self.q:
            return None, False
        return self.q.pop(0), False


def test_drop_echoes():
    b = VO.drop_echoes(EchoBus([_msg(1, b"", is_rx=False), _msg(2, b"", is_rx=False),
                                _msg(3, b"")]))
    m, _ = b._recv_internal(1.0)
    check(m is not None and m.arbitration_id == 3, "echoes not dropped before a frame")
    k = VO.drop_echoes(EchoBus([_msg(1, b"", is_rx=False)]), keep=True)
    m, _ = k._recv_internal(1.0)
    check(m is not None and m.arbitration_id == 1, "keep=True did not pass the echo")
    n = VO.ECHOES_PAST_DEADLINE
    q = [_msg(1, b"", is_rx=False)] * (n + 5) + [_msg(9, b"")]
    late = VO.drop_echoes(EchoBus(q))
    m, _ = late._recv_internal(0)
    check(m is None, "a frame behind more than ECHOES_PAST_DEADLINE echoes returned")
    check(late.reads == n + 1, "read %d echoes past the deadline, not %d"
          % (late.reads, n + 1))
    fits = VO.drop_echoes(EchoBus([_msg(1, b"", is_rx=False)] * 10 + [_msg(9, b"")]))
    m, _ = fits._recv_internal(0)
    check(m is not None and m.arbitration_id == 9,
          "recv(0) did not read past queued echoes to the frame behind them")


class FakeSignal:
    SIGINT = 2

    def __init__(self, with_break=True):
        if with_break:
            self.SIGBREAK = 21
        self.handlers = {2: "default"}

    def getsignal(self, n):
        return self.handlers.get(n)

    def signal(self, n, h):
        self.handlers[n] = h


def test_break_handler():
    s = FakeSignal()
    VO.install_break_handler(s)
    brk = s.handlers.get(21)
    check(callable(brk), "no SIGBREAK handler installed")
    calls = []
    s.handlers[2] = lambda n, f: calls.append(n)       # installed after: still used
    brk(21, None)
    check(calls == [2], "the break did not go to SIGINT's handler of the moment: %r" % calls)
    s.handlers[2] = "default"
    try:
        brk(21, None)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("a default SIGINT handler did not give KeyboardInterrupt")
    n = FakeSignal(with_break=False)
    VO.install_break_handler(n)
    check(n.handlers == {2: "default"}, "something installed without SIGBREAK: %r"
          % n.handlers)


def test_segments():
    VO.assert_segments_isolated({"vehicle": ("239.0.2.1", 43213),
                                 "charger": ("239.0.2.2", 43214)})
    try:
        VO.assert_segments_isolated({"vehicle": ("239.0.2.1", 43213),
                                     "charger": ("239.0.2.2", 43213)})
    except VO.Refused as e:
        text = str(e.code)
        check("vehicle" in text and "charger" in text and "43213" in text,
              "the refusal does not name both segments and the port: %s" % text)
    else:
        raise AssertionError("two segments on one port not refused")


TESTS = [test_clean_open, test_delivery, test_ttl_not_zero, test_no_socket, test_set_fails,
         test_needs_group, test_rx_buffer, test_echoes, test_drop_echoes,
         test_break_handler, test_segments]


# ---- mutants ------------------------------------------------------------

with open(SRC, encoding="utf-8") as _f:
    ORIGINAL = _f.read()


def _load(text):
    exec(compile(text, SRC, "exec"), VO.__dict__)


def _edit(old, new):
    def on():
        n = ORIGINAL.count(old)
        if n != 1:
            raise RuntimeError("mutant text found %d times: %r" % (n, old[:60]))
        _load(ORIGINAL.replace(old, new))

    def off():
        _load(ORIGINAL)
    return on, off


MUTANTS = {
    "test_clean_open": [
        ("python-can's hop_limit=1", _edit("hop_limit=0, receive_own", "hop_limit=1, receive_own")),
        ("no say() line", _edit("    if say:\n", "    if False:\n")),
        ("no rx buffer enlarged", _edit("    enlarge_rx_buffer(bus, logger)\n", "")),
    ],
    "test_delivery": [
        ("IP_MULTICAST_IF pinned to loopback",
         _edit("    ttl = sock.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL)\n",
               "    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF,\n"
               "                    socket.inet_aton('127.0.0.1'))\n"
               "    ttl = sock.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL)\n")),
    ],
    "test_ttl_not_zero": [
        ("TTL not read back", _edit("    if ttl != 0:\n", "    if False:\n")),
        ("TTL taken as 0", _edit("    ttl = sock.getsockopt(socket.IPPROTO_IP, "
                                 "socket.IP_MULTICAST_TTL)\n", "    ttl = 0\n")),
        ("refused bus left open", _edit("            bus.shutdown()\n", "            pass\n")),
    ],
    "test_no_socket": [
        ("fails open (the interposer's copy before 2026-10-08)",
         _edit("    if sock is None:\n        raise Refused(\n            \"refusing to start: "
               "cannot reach",
               "    if sock is None:\n        return 0\n        raise Refused(\n"
               "            \"refusing to start: cannot reach")),
        ("refusal not a SystemExit", _edit("class Refused(SystemExit):", "class Refused(Exception):")),
    ],
    "test_set_fails": [
        ("set failure ignored",
         _edit("    except OSError as e:\n        raise Refused(\n            \"refusing to start: "
               "could not set",
               "    except OSError as e:\n        return 0\n        raise Refused(\n"
               "            \"refusing to start: could not set")),
    ],
    "test_needs_group": [
        ("no group check", _edit("    if not group or port is None:\n", "    if False:\n")),
    ],
    "test_rx_buffer": [
        ("returns what was asked", _edit("    return got\n", "    return want\n")),
        ("a failing set raises", _edit("    except OSError as e:\n        if logger:\n"
                                       "            logger.debug(\"could not enlarge",
                                       "    except ZeroDivisionError as e:\n        if logger:\n"
                                       "            logger.debug(\"could not enlarge")),
    ],
    "test_echoes": [
        ("extended flag not in the key",
         _edit("        return (msg.arbitration_id, bool(msg.is_extended_id), bytes(msg.data))",
               "        return (msg.arbitration_id, bytes(msg.data))")),
        ("every read-back dropped", _edit("        if n == 1:\n            del self._pending[key]\n"
                                          "        else:\n            self._pending[key] = n - 1\n",
                                          "")),
        ("never cleared", _edit("        if len(self._pending) > self._max:\n", "        if False:\n")),
    ],
    "test_drop_echoes": [
        ("echoes returned", _edit("            if msg is None or msg.is_rx or bus._keep_echoes:",
                                  "            if True:")),
        ("keep ignored", _edit("    bus._keep_echoes = bool(keep)", "    bus._keep_echoes = False")),
        ("stops at the first echo past the deadline",
         _edit("                if late > ECHOES_PAST_DEADLINE:", "                if late > 0:")),
        ("no bound past the deadline",
         _edit("                if late > ECHOES_PAST_DEADLINE:", "                if False:")),
    ],
    "test_break_handler": [
        ("SIGINT's handler taken at install",
         _edit("    def _as_sigint(signum, frame):\n        handler = sig.getsignal(sig.SIGINT)\n",
               "    handler = sig.getsignal(sig.SIGINT)\n\n    def _as_sigint(signum, frame):\n")),
        ("always KeyboardInterrupt", _edit("        if callable(handler):", "        if False:")),
    ],
    "test_segments": [
        ("ports not compared", _edit("        if port in by_port:", "        if False:")),
    ],
}


def _run(t):
    try:
        t()
        return None
    except BaseException as e:            # a Refused is a SystemExit
        return "%s: %s" % (type(e).__name__, str(e)[:300])


def main(argv):
    if can is None:
        print("NOT RUN: python-can is not installed")
        return 1
    can_fail = "--can-fail" in argv
    names = [a for a in argv if not a.startswith("--")]
    tests = [t for t in TESTS if not names or t.__name__ in names]
    bad = total = 0
    if can_fail:
        print("-- control: every test, unmutated", flush=True)
        control_failed = []
        for t in tests:
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""), flush=True)
            if outcome is not None:
                control_failed.append(t.__name__)
        if control_failed:
            print("\nREFUSED: the control fails (%s), so a mutant's failures would "
                  "mean nothing; no mutant is counted" % ", ".join(control_failed))
            return 1
        print("-- mutants", flush=True)
    for t in tests:
        if not can_fail:
            total += 1
            outcome = _run(t)
            print("%s  %-18s %s" % ("ok  " if outcome is None else "FAIL", t.__name__,
                                    outcome or ""))
            bad += outcome is not None
            continue
        for label, (on, off) in MUTANTS[t.__name__]:
            total += 1
            try:
                on()
            except RuntimeError as e:
                print("FAIL  %-18s %-48s NOT APPLIED: %s" % (t.__name__, label, e))
                bad += 1
                continue
            try:
                outcome = _run(t)
            finally:
                off()
            ok = outcome is not None
            print("%s  %-18s %-48s %s" % (
                "ok  " if ok else "FAIL", t.__name__, label,
                ("fails (" + outcome[:60] + ")") if ok else
                "STILL PASSES -- the test checks nothing"))
            bad += not ok
    print("\n%d of %d %s%s" % (total - bad, total, "mutants caught" if can_fail else "passed",
                              "; the control passes" if can_fail else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
