"""Opening a virtual CAN bus that stays on this host (the gen-inhibit
reviewer's batch of 2026-12-03, group (b) item 1, read by the
charge-interposer reviewer; gen-inhibit tester, 2026-12-04).

Moved from the charge-interposer's bus.py (its virtual half) and
gen-inhibit's gi_vbus.py, which was a trimmed copy of it. The real-adapter
half, the segment constants, the physics codec and the argument parsing stay
in each project.

WHY IT EXISTS. python-can's udp_multicast transport defaults to hop_limit=1,
and the kernel routes 239.0.0.0/8 out the default interface, so every
simulated frame goes on the real LAN. On 2026-09-01 a bench did that at
66,450 packets/s (13.6 MB/s) and took the house network down. TTL 0
(hop_limit=0) loops each datagram back to this host's sockets and sends it on
no interface. AGENTS.md, "A virtual CAN bus is not automatically local", has
the rules.

  open_virtual(group, port, *, receive_own_messages=False, logger=None,
               say=None, can_mod=None)
        a python-can udp_multicast bus with hop_limit=0, confined
        (confine_to_host) and with a large receive buffer
        (enlarge_rx_buffer). A refusal shuts the bus first and then raises
        Refused. say(text), when given, gets the line
        "<group>:<port> multicast TTL read back 0 -- confined to this host",
        so a run's own output carries its proof. can_mod stands in for
        python-can in tests.
  confine_to_host(bus) -> 0
        sets IP_MULTICAST_TTL to 0 on the bus's socket and reads it back.
        Each of these refuses (Refused): the socket cannot be reached
        (python-can's private _multicast._socket; FAILS CLOSED, the
        gen-inhibit reviewer's finding of 2026-10-08: the interposer's copy
        returned silently before then, so a python-can that renamed the
        attribute would have switched the guard off), the set fails, or the
        TTL read back is not 0. It does NOT pin IP_MULTICAST_IF to loopback:
        python-can joins the group with INADDR_ANY, so receivers would see
        nothing. It does not check the route either (the gen-inhibit
        reviewer, 2026-12-03: no route check).
  enlarge_rx_buffer(bus, logger=None, want=16 MiB) -> bytes or None
        asks for a large SO_RCVBUF (the kernel caps it at
        net.core.rmem_max); an accelerated run otherwise drops frames in
        bursts without a word. Logs "rx buffer: %d bytes" at debug level.
        Not a refusal: None when the socket cannot be reached or the set
        fails.
  EchoSuppressor(max_pending=4096)
        sent(msg) and is_echo(msg): udp_multicast does not honour
        receive_own_messages (a socket sees what it sent), so a node that
        forwards everything drops the first byte-identical frame read back
        for each one it sent.
  drop_echoes(bus, keep=False) -> bus
        for a device that returns an echo (is_rx False) for every frame it
        sends, whatever receive_own_messages says (python-can's gs_usb,
        4.6.1): the echoes are read and dropped (keep False) or passed
        through (keep True). One read goes on past every queued echo, even
        after its deadline, up to ECHOES_PAST_DEADLINE of them.
  install_break_handler()
        on Windows, CTRL_BREAK_EVENT goes to whatever handler SIGINT has
        when the break comes. No-op elsewhere.
  assert_segments_isolated(segments)
        segments is {name: (group, port)}. Two udp_multicast buses on one
        UDP port see each other's frames whatever their groups (python-can
        on Linux, measured by the charge-interposer), so two segments on
        one port refuse (Refused), naming both.

python-can is imported inside open_virtual only, so shared/bench keeps no
dependency for callers that do not open a bus.

Each refusal is proven by tests/test_vbus_open.py on real python-can buses,
with a mutant per rule under --can-fail.
"""

import socket
import struct
import time

GUIDE = ('See AGENTS.md, "A virtual CAN bus is not automatically local".')

# drop_echoes: echoes read and dropped after a recv's deadline, at most, in
# one call (the charge-interposer reviewer, 2026-11-19)
ECHOES_PAST_DEADLINE = 256

RX_BUFFER = 16 * 1024 * 1024


class Refused(SystemExit):
    """A virtual bus that could reach the LAN, or segments that are not
    isolated. A SystemExit, so a simulator that does not catch it stops."""


def socket_of(bus):
    """The bus's UDP socket, or None (python-can's private attributes)."""
    return getattr(getattr(bus, "_multicast", None), "_socket", None)


def open_virtual(group, port, *, receive_own_messages=False, logger=None,
                 say=None, can_mod=None):
    """-> an open udp_multicast bus on group:port, confined to this host."""
    if not group or port is None:
        raise Refused("refusing to start: a virtual bus needs a multicast group and "
                      "a port (got %r, %r)" % (group, port))
    can = can_mod
    if can is None:
        import can
    if logger:
        logger.info("Opening virtual bus (udp_multicast %s:%d)", group, port)
    # hop_limit=0 is not optional: python-can's default of 1 puts every frame
    # on the wire.
    bus = can.interface.Bus(interface="udp_multicast", channel=group, port=port,
                            hop_limit=0, receive_own_messages=receive_own_messages)
    try:
        ttl = confine_to_host(bus, can_version=getattr(can, "__version__", "?"))
    except BaseException:
        try:
            bus.shutdown()
        except Exception:
            pass                # the refusal, not a clean-up error, is the news
        raise
    enlarge_rx_buffer(bus, logger)
    if say:
        say("%s:%d multicast TTL read back %d -- confined to this host"
            % (group, port, ttl))
    if logger:
        logger.debug("multicast TTL=0 verified on %s:%d -- traffic confined to "
                     "this host", group, port)
    return bus


def confine_to_host(bus, can_version="?"):
    """Set TTL 0 and read it back. -> the TTL read (0). Refused if the socket
    cannot be reached, the option cannot be set, or the read-back is not 0."""
    sock = socket_of(bus)
    if sock is None:
        raise Refused(
            "refusing to start: cannot reach the udp_multicast socket on %s "
            "(python-can %s; no _multicast._socket -- its internals changed?), so "
            "its multicast TTL cannot be verified.\nWithout that check nothing "
            "proves the simulated CAN frames stay off the real network. %s"
            % (type(bus).__name__, can_version, GUIDE))
    try:
        # TTL 0 only. Do NOT also pin IP_MULTICAST_IF to loopback: python-can
        # joins the group with INADDR_ANY, which the kernel resolves to the
        # default multicast interface, so sending through another interface
        # means the receivers never see anything. TTL 0 already keeps the
        # datagram on this host.
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL,
                        struct.pack("@I", 0))
    except OSError as e:
        raise Refused(
            "refusing to start: could not set IP_MULTICAST_TTL to 0 (%s).\n"
            "Without it every simulated CAN frame is transmitted on the real "
            "network. %s" % (e, GUIDE))
    ttl = sock.getsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL)
    if ttl != 0:
        raise Refused(
            "refusing to start: multicast TTL is %d, not 0. Every simulated CAN "
            "frame would be\nput on the real network (239.0.0.0/8 routes out the "
            "default interface). %s" % (ttl, GUIDE))
    return ttl


def enlarge_rx_buffer(bus, logger=None, want=RX_BUFFER):
    """Ask for a large receive buffer. -> the size read back, or None."""
    sock = socket_of(bus)
    if sock is None:
        return None
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, want)
        got = sock.getsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF)
    except OSError as e:
        if logger:
            logger.debug("could not enlarge rx buffer (non-fatal): %s", e)
        return None
    if logger:
        logger.debug("rx buffer: %d bytes", got)
    return got


class EchoSuppressor:
    """Drop a node's own frames when they loop back on the virtual transport.

    Records (arbitration_id, is_extended_id, data) for every frame sent onto a
    segment and drops the first byte-identical frame read back from it. Over
    max_pending distinct frames pending, the record is cleared.
    """

    __slots__ = ("_pending", "_max")

    def __init__(self, max_pending=4096):
        self._pending = {}
        self._max = max_pending

    @staticmethod
    def _key(msg):
        return (msg.arbitration_id, bool(msg.is_extended_id), bytes(msg.data))

    def sent(self, msg):
        key = self._key(msg)
        self._pending[key] = self._pending.get(key, 0) + 1
        if len(self._pending) > self._max:
            self._pending.clear()

    def is_echo(self, msg):
        key = self._key(msg)
        n = self._pending.get(key)
        if not n:
            return False
        if n == 1:
            del self._pending[key]
        else:
            self._pending[key] = n - 1
        return True


def drop_echoes(bus, keep=False):
    """Wrap the open bus's own _recv_internal on the instance so its echoes
    (is_rx False) are dropped, or passed through with keep True. -> bus.

    One call reads on past every queued echo, even after its deadline, until
    a received frame (returned), an empty read (None) or
    ECHOES_PAST_DEADLINE echoes after the deadline (None), so a recv(0)
    retires every queued echo and reaches a frame behind them. gs_usb stops
    taking sends after 257 unread echoes (gen-inhibit tester, 2026-11-19).
    """
    inner = bus._recv_internal

    def _recv_internal(timeout):
        end = None if timeout is None else time.monotonic() + timeout
        late = 0
        while True:
            left = None if end is None else max(0.0, end - time.monotonic())
            msg, filtered = inner(left)
            if msg is None or msg.is_rx or bus._keep_echoes:
                return msg, filtered
            if end is not None and time.monotonic() >= end:
                late += 1
                if late > ECHOES_PAST_DEADLINE:
                    return None, False

    bus._recv_internal = _recv_internal
    bus._keep_echoes = bool(keep)
    return bus


def install_break_handler(signal_mod=None):
    """Make CTRL_BREAK_EVENT behave like SIGINT on Windows.

    A parent cannot send SIGINT to a child on Windows, so it sends
    CTRL_BREAK_EVENT to the child's process group. Python installs no
    handler for SIGBREAK, and the C runtime's default ends the process with
    no KeyboardInterrupt and no `finally`. The handler resolves SIGINT's
    handler when the break comes, so a simulator may install its own SIGINT
    handler before or after this. No-op where there is no SIGBREAK.
    signal_mod stands in for the signal module in tests.
    """
    sig = signal_mod
    if sig is None:
        import signal as sig
    if not hasattr(sig, "SIGBREAK"):
        return

    def _as_sigint(signum, frame):
        handler = sig.getsignal(sig.SIGINT)
        if callable(handler):
            handler(sig.SIGINT, frame)
        else:
            raise KeyboardInterrupt
    sig.signal(sig.SIGBREAK, _as_sigint)


def assert_segments_isolated(segments):
    """Refused if two of segments ({name: (group, port)}) share a UDP port."""
    by_port = {}
    for name, (group, port) in segments.items():
        if port in by_port:
            other, other_group = by_port[port]
            raise Refused(
                "refusing to start: segments %s (%s) and %s (%s) are both on UDP "
                "port %d.\nOn the virtual transport, two buses sharing a UDP port "
                "receive each other's\ntraffic even on different multicast groups. "
                "Give each segment its own port."
                % (other, other_group, name, group, port))
        by_port[port] = (name, group)
