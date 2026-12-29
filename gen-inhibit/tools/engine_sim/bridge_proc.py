#!/usr/bin/env python3
"""What sits between the VCM and the inverter, as a process of its own, on two virtual
segments. engine_bench.py starts it.

    bridge_proc.py --vcm GROUP:PORT --gene GROUP:PORT --wire
    bridge_proc.py --vcm GROUP:PORT --gene GROUP:PORT --old-script FILE --sha256 S --edge N --cap N

Gen-inhibit tester, 2026-12-28 (user, 2026-12-28, Q141).

--old-script runs generator_runner.py, the script that drove the truck on 2026-06-17. Its
source is run as it is, and its sha256 is checked first. The user's words: "the
modifications of the old script should just be virtual CAN ports and then the Enter key
input can be changed to something else." So:
- can.Bus gives it a virtual port for each of its two channels: can1, its hybrid bus, is the
  VCM's segment, and can0, its GM bus, the inverter's;
- its input() reads this process's stdin, a pipe: each line the harness writes is an Enter;
- its band's lower edge and its cap are set before its main() starts, because they were
  changed on the truck during the drive.

--wire forwards every frame both ways.

It ends when stdin closes, so it does not outlive the harness.
"""
import argparse
import hashlib
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if os.path.dirname(HERE) not in sys.path:
    sys.path.insert(0, os.path.dirname(HERE))
import gi_vbus                                              # noqa: E402

VCM_CHANNEL, GENE_CHANNEL = "can1", "can0"                  # the old script's own names
EDGE_NAME, CAP_NAME = "idle_torque_threshold_low", "coasting_torque_command"


def address(text):
    group, port = text.rsplit(":", 1)
    return group, int(port)


def virtual_port(group, port):
    """A python-can bus on a virtual segment of this host. Like a SocketCAN port, it does
    not hear its own frames: this transport gives them back, and a bridge would forward
    them for ever. Two threads may use it, one to send and one to read."""
    bus = gi_vbus.open_bus(argparse.Namespace(transport="virtual", channel=group, port=port, bitrate=500000))
    echo, lock = gi_vbus.vbus_open().EchoSuppressor(), threading.Lock()
    send, read = bus.send, bus._recv_internal

    def send_noted(msg, timeout=None):
        with lock:
            echo.sent(msg)                      # before the frame can come back
        send(msg, timeout)

    def read_others(timeout):
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            msg, filtered = read(None if end is None else max(0.0, end - time.monotonic()))
            if msg is None:
                return msg, filtered
            with lock:
                mine = echo.is_echo(msg)
            if not mine:
                return msg, filtered
    bus.send, bus._recv_internal = send_noted, read_others
    return bus


def old_script(path, sha256, edge, cap, ports):
    with open(path, "rb") as f:
        source = f.read()
    if hashlib.sha256(source).hexdigest() != sha256:
        raise SystemExit("bridge_proc: the old script is not the one that was asked for")
    import can
    can.Bus = lambda channel=None, **_kw: virtual_port(*ports[channel])
    ns = {"__name__": "generator_runner", "__file__": path}
    exec(compile(source, path, "exec"), ns)
    for name, value in ((EDGE_NAME, edge), (CAP_NAME, cap)):
        if name not in ns:
            raise SystemExit("bridge_proc: the old script has no %s" % name)
        ns[name] = value
    try:
        ns["main"]()
    except EOFError:                            # input(): stdin closed
        pass


def wire(ports):
    import can
    vcm, gene = virtual_port(*ports[VCM_CHANNEL]), virtual_port(*ports[GENE_CHANNEL])
    readers = [can.Notifier(vcm, [gene.send]), can.Notifier(gene, [vcm.send])]
    while sys.stdin.readline():
        pass
    for r in readers:
        r.stop()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--vcm", type=address, required=True)
    ap.add_argument("--gene", type=address, required=True)
    what = ap.add_mutually_exclusive_group(required=True)
    what.add_argument("--wire", action="store_true")
    what.add_argument("--old-script", metavar="FILE")
    ap.add_argument("--sha256")
    ap.add_argument("--edge", type=int)
    ap.add_argument("--cap", type=int)
    a = ap.parse_args()
    gi_vbus.vbus_open().assert_segments_isolated({"vcm": a.vcm, "gene": a.gene})
    ports = {VCM_CHANNEL: a.vcm, GENE_CHANNEL: a.gene}
    if a.wire:
        wire(ports)
    elif None in (a.sha256, a.edge, a.cap):
        ap.error("--old-script needs --sha256, --edge and --cap")
    else:
        old_script(a.old_script, a.sha256, a.edge, a.cap, ports)


if __name__ == "__main__":
    main()
