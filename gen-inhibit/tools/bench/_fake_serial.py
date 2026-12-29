"""A made-up bench of serial devices for the harness's tests: the X2 and the WiCAN, each an
Espressif USB-Serial-JTAG (303a:1001, three interfaces, the serial port on interface 0),
with made-up serials, in a made-up sysfs and /dev/serial/by-id/ folder. No hardware.

The tree is the pinned core's own test fixture (shared/bench tests/_serial_fixture.py,
FakeSerial), loaded by file from beside the pinned checkout's vtrux_bench (gi_core_pin), so it
is laid out as
the core's lookup expects (seen on madhouse-debian, 2026-11-11).

    env, ports = fake_bench(folder)
    subprocess.run([... "x2_hold.py", "pins"], env=dict(os.environ, **env))
    # the tool resolves GI_X2_DEVICE through gi_serial to ports["x2"], a by-id link

env sets GI_X2_DEVICE and GI_WICAN_DEVICE, and gi_serial's test-only GI_SERIAL_SYS_ROOT and
GI_SERIAL_BY_ID. Gen-inhibit tester, 2026-11-12.

From 2026-12-29 the WiCAN is the board asked for (board=, "wican_v3" unless given), and env names
it in GI_WICAN_BOARD (gi_board). "wican_pro" is a WiCAN Pro: a CH342F (1a86:55d2) with two serial
ports, on interfaces 0 and 2, of which interface 0 is the console.
"""
import importlib.util
import json
import os

X2_SERIAL, WICAN_SERIAL = "MADEUPX2SERIAL01", "MADEUPWICAN01"
ESP = ("303a", "1001")
CH342F = ("1a86", "55d2")
WICAN_IDS = {"wican_v3": ESP, "wican_pro": CH342F}


def fixture():
    """The core's FakeSerial class, from tests/ beside the pinned checkout's vtrux_bench."""
    import gi_serial
    gi_serial.core_pin().use_bench()
    import vtrux_bench
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(vtrux_bench.__file__))),
                        "tests", "_serial_fixture.py")
    spec = importlib.util.spec_from_file_location("_core_serial_fixture", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.FakeSerial


def device(serial, ids=ESP):
    return {"vid": ids[0], "pid": ids[1], "serial": serial, "interface": 0}


def fake_bench(folder, x2=True, wican=True, board="wican_v3"):
    """(env, ports): a made-up bench in folder with the boards asked for plugged in, the WiCAN
    being board."""
    fs = fixture()(folder)
    ids = WICAN_IDS[board]
    ports = {}
    if x2:
        ports["x2"] = fs.add("ttyACM1", *ESP, serial=X2_SERIAL, interface=0, interfaces=3)
    if wican and board == "wican_pro":
        ports["wican"] = fs.add("ttyACM2", *ids, serial=WICAN_SERIAL, interface=0, interfaces=4, usb="1-8")
        fs.add("ttyACM3", *ids, serial=WICAN_SERIAL, interface=2, interfaces=4, usb="1-8")
    elif wican:
        ports["wican"] = fs.add("ttyACM2", *ids, serial=WICAN_SERIAL, interface=0, interfaces=3)
    env = {"GI_X2_DEVICE": json.dumps(device(X2_SERIAL)),
           "GI_WICAN_DEVICE": json.dumps(device(WICAN_SERIAL, ids)), "GI_WICAN_BOARD": board,
           "GI_SERIAL_SYS_ROOT": fs.root, "GI_SERIAL_BY_ID": fs.by_id}
    return env, ports
