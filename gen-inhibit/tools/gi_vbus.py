"""Virtual CAN bus for the gen-inhibit rehearsal benches, confined to this host.

Gen-inhibit tester, 2026-10-08. Its callers are bench_vehicle.py,
live_bench.py and vehicle_runner.py's --interface udp_multicast, and nothing
here opens a real adapter (those are opened with python-can directly).

WHY IT EXISTS. python-can's udp_multicast transport defaults to hop_limit=1,
and the OS routes 239.0.0.0/8 out the default interface, so every simulated
frame goes on the real LAN. On 2026-09-01 a bench did exactly that at 66,450
packets/s and took the house network down. hop_limit=0 keeps the datagrams on
this host; the open sets the TTL to 0 again and reads it back.

THE OPEN IS SHARED. From 2026-12-04 (the gen-inhibit reviewer's batch of
2026-12-03, group (b) item 1) the bus is opened by shared/bench's
vtrux_bench.run.vbus_open.open_virtual, at gen-inhibit's "shared/bench" pin,
taken through bench/gi_core_pin.py's use_bench(). It holds the checks this file
held until then: TTL 0 set and read back, FAILING CLOSED when python-can's
socket cannot be reached, and a large receive buffer. Its refusals are
vbus_open.Refused, a SystemExit. This file keeps gen-inhibit's own parts:
  - the call shape open_bus(args, prefix=..., default_channel=...), with
    <prefix>transport/channel/port read from args;
  - the refusal of any transport other than 'virtual';
  - the stderr line on every open,
    "gi_vbus: <group>:<port> multicast TTL read back 0 -- confined to this host",
    which test_gi_vbus.py part 3 counts in each bench run.

Proof by running: test_gi_vbus.py here, and shared/bench's
tests/test_vbus_open.py for the open's refusals.
"""

import importlib.util
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
CORE_PIN = os.path.join(HERE, "bench", "gi_core_pin.py")
CORE_NAME = "_gi_vbus_gi_core_pin"   # its own name, so no other gi_core_pin is taken


_LOAD_LOCK = threading.RLock()     # _core_pin(): one load at a time (test_load_race.py)


def _core_pin():
    """bench/gi_core_pin.py beside this file, loaded by file as CORE_NAME. It goes into
    sys.modules only once it has run, under _LOAD_LOCK, so no thread gets it half loaded
    (test_load_race.py)."""
    with _LOAD_LOCK:
        mod = sys.modules.get(CORE_NAME)
        if mod is not None:
            return mod
        spec = importlib.util.spec_from_file_location(CORE_NAME, CORE_PIN)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return sys.modules.setdefault(CORE_NAME, mod)


_LOCK = threading.Lock()
_VO = []            # the vbus_open module, once taken


def vbus_open():
    """shared/bench's vtrux_bench.run.vbus_open, at the checked pin, taken once per
    process. Refused (SystemExit) if the pin check fails. Under a lock: live_bench.py
    opens its three buses from three threads at once, and a module loaded by file is
    in sys.modules before its code has run."""
    with _LOCK:
        if _VO:
            return _VO[0]
        cp = _core_pin()
        try:
            cp.use_bench()
        except cp.Refused as e:
            raise SystemExit("gi_vbus: the pinned shared/bench cannot be taken: %s" % e)
        from vtrux_bench.run import vbus_open as vo
        _VO.append(vo)
        return vo


def _say(text):
    # Printed on every open, so each run's output carries its own proof. One write with
    # its newline: print() writes the end apart, and two buses opened at once from two
    # threads (live_bench.py) then ran two lines into one.
    sys.stderr.write("gi_vbus: " + text + "\n")
    sys.stderr.flush()


def open_bus(args, *, prefix="", default_channel=None,
             receive_own_messages=False, logger=None):
    """Open a host-confined udp_multicast bus.

    Same call shape as the interposer's bus.open_bus: `args` carries
    <prefix>transport/channel/port (and bitrate, ignored here). Any transport
    other than 'virtual' is refused rather than guessed at.
    """
    d = prefix.replace("-", "_")
    transport = getattr(args, d + "transport")
    channel = getattr(args, d + "channel") or default_channel
    port = getattr(args, d + "port")
    if transport != "virtual":
        raise SystemExit("gi_vbus opens only the virtual transport, not %r. "
                         "Open a real adapter with python-can directly."
                         % transport)
    return vbus_open().open_virtual(channel, port,
                                    receive_own_messages=receive_own_messages,
                                    logger=logger, say=_say)
