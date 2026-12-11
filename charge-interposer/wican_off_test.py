#!/usr/bin/env python3
"""Test of wican_off.py: the WiCAN off between checks in an interposer
bench run (spec 9, "The WiCAN during interposer bench runs", 2026-12-06),
its retired settings, and the start and release steps. No hardware: a
made-up sysfs USB device tree in the test's scratch folder, and a stand-in
PCAN (FakeBus) that gives the frames it is handed and records its shutdown.

    python3.13 -B charge-interposer/wican_off_test.py [--can-fail]

Each case names what it checks:
  1. settings     settings with the WiCAN's USB IDs are taken, with or
                  without a supply (the runner refuses no supply); any
                  wican_mode or wican_state, whatever its value, is refused
                  as retired, naming the key and spec 9, and both together
                  are named together; the Pro is taken (spec 9, user,
                  2026-12-11); no USB IDs and no wican_board are refused;
                  the usb and
                  hold modes' names are gone from the module; STATE_TEXT
                  says off and not on USB, names spec 9 and not wican_mode
  2. board        wican_board (spec 9, user, 2026-12-10): "wican_v3", the
                  OBD, and "wican_pro", the Pro, are taken (the Pro takes
                  the OBD's steps, user, 2026-12-11); missing, empty,
                  another name, another case, the X2, a number or a list
                  is refused, naming the key, both boards and spec 9
  3. usb-ids      no wican_esptool_device, or one without vid, pid or
                  serial, raises; vid and pid come back lower-case
  4. usb-present  in the made-up tree: the WiCAN (upper-case vid, serial in
                  another case) is found by its name; the X2 (same vid and
                  pid, another serial), an interface folder and another
                  device are not; with the WiCAN gone nothing is found; a
                  root that cannot be listed raises OSError
  5. listen       every frame counted by identifier, error frames apart;
                  only standard frames with the WiCAN's identifiers (0x051,
                  0x7F0-0x7F3, 0x7F8, 0x7F9) count as the WiCAN, so the
                  X2's 0x7F4 and an extended 0x7F1 do not; the bus is shut
                  down, also when recv raises
  6. step         Linux, USB absent, nothing heard, the supply read off:
                  ok, naming spec 9, the supply's read, USB absent, the
                  frames heard and none from the WiCAN, and what the three
                  checks prove; its log in logdir. Not ok,
                  each naming why: the WiCAN on USB (the listen still
                  runs), the WiCAN heard, the PCAN not opening, sysfs not
                  listable, no USB IDs in the settings, off Linux, the
                  supply read on (USB and the listen still checked), and no
                  wican_board or an unknown one (USB not checked, the
                  listen still run). The Pro takes the same step: USB
                  absent ok, naming the Pro; its CH342F on USB not ok
  7. hooks        on the X2, on_start runs the step "start" and on_end the
                  step "release" (each with its own log and its own supply
                  read, at the settings' socket); on any other board
                  neither opens the PCAN nor reads the supply nor fails
  8. opener       with no stand-in, the PCAN is adapter_roles.pcanfd_report
                  at 500000 with state PASSIVE
  9. supply       supply_read through a stand-in client (FakeClient): the
                  output off is ok and names on, the setpoints and the
                  fault; on, a read that does not say, a reply that is not
                  an object, a refusal (the service's no-supply, named by
                  its kind) and an OSError (no service) each fail, naming
                  why; no supply setting, one not an object and an empty
                  socket fail with no read; the client gets the settings'
                  socket; with no stand-in it is shared/bench's
                  vtrux_bench.supply.client.Supply (a stand-in module here)
                  with SUPPLY_ROLE, this process's pid and that socket, and
                  the read is live_read, not read
--can-fail runs the cases on the unedited wican_off.py first (the control,
which must pass), then on edited copies, one edit each; every edit must
make a case fail.

Charge-interposer tester, 2026-11-29 (the charge-interposer reviewer's
WiCAN-optional job: a self-test and a can-fail for the new paths); off only
2026-12-06 (spec 9's design B: the usb and hold modes and their settings
retired).
"""

import importlib.util
import os
import sys
import types

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import scratch_dir                                      # noqa: E402

MODULE = os.path.join(HERE, "wican_off.py")
WICAN = {"vid": "303A", "pid": "1001", "serial": "AA:BB:CC:00:11:22"}
X2_SERIAL = "DD:EE:FF:33:44:55"


def load(path):
    spec = importlib.util.spec_from_file_location("wican_off_under_test", path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def must(cond, what):
    if not cond:
        raise AssertionError(what)


def raises(exc, fn, *a):
    try:
        fn(*a)
    except exc:
        return True
    return False


class Msg:
    def __init__(self, i, ext=False, err=False):
        self.arbitration_id = i
        self.is_extended_id = ext
        self.is_error_frame = err


class FakeBus:
    def __init__(self, msgs, fail=False):
        self.msgs = list(msgs)
        self.fail = fail
        self.shut = 0

    def recv(self, timeout=None):
        if self.fail:
            raise RuntimeError("recv failed stub")
        return self.msgs.pop(0) if self.msgs else None

    def shutdown(self):
        self.shut += 1


def tree(root, wican=True):
    """A made-up /sys/bus/usb/devices: the X2, the WiCAN (if wican), an
    interface folder and another device."""
    devs = {"1-3.4": ("303a", "1001", X2_SERIAL),
            "1-3.2": ("0bfd", "0120", "12345")}
    if wican:
        devs["1-3.1"] = ("303A", "1001", WICAN["serial"].lower())
    for name, (v, p, s) in devs.items():
        d = os.path.join(root, name)
        os.makedirs(d)
        for k, val in (("idVendor", v), ("idProduct", p), ("serial", s)):
            with open(os.path.join(d, k), "w", encoding="ascii") as f:
                f.write(val + "\n")
    os.makedirs(os.path.join(root, "1-3.1:1.0"))
    with open(os.path.join(root, "1-3.1:1.0", "bInterfaceNumber"), "w") as f:
        f.write("00\n")
    return root


# the supply service's reads, in shared/bench 2026.11.30's form (service.py
# read: supply, on, the setpoints, fault, ...)
SOCKET = "/run/test-supply/supply.sock"
READ_OFF = {"ok": True, "supply": True, "on": False, "volts_set": 12.0,
            "amps_set": 0.2, "fault": None}
READ_ON = dict(READ_OFF, on=True)


class Refused(Exception):
    """As vtrux_bench.supply.client.Refused: a kind and a text."""
    def __init__(self, kind, text):
        Exception.__init__(self, text)
        self.kind = kind


class FakeClient:
    """A stand-in for the shared client: live_read gives reply, or raises
    it if it is an exception; read() is never the step's call."""
    def __init__(self, reply, calls, socket_path):
        self.reply, self.calls = reply, calls
        calls.append(("client", socket_path))

    def live_read(self):
        self.calls.append(("live_read",))
        if isinstance(self.reply, BaseException):
            raise self.reply
        return self.reply

    def read(self):
        raise AssertionError("read() used, not live_read()")


def fake_client(reply, calls):
    """A CLIENT factory giving FakeClient(reply), each recorded in calls."""
    return lambda socket_path: FakeClient(reply, calls, socket_path)


def setup(M, work, wican_usb=False, msgs=(), opener_fail=False, supply=None):
    M.SYSFS = tree(os.path.join(work, "sys"), wican=wican_usb)
    M.LISTEN_S = 0.05
    buses = []

    def opener():
        if opener_fail:
            raise RuntimeError("PCAN did not open stub")
        b = FakeBus(msgs)
        buses.append(b)
        return b
    M.OPENER = opener
    M.SUPPLY_CALLS = []
    M.CLIENT = fake_client(READ_OFF if supply is None else supply, M.SUPPLY_CALLS)
    return buses


def settings(**kw):
    s = {"wican_board": "wican_v3",
         "wican_esptool_device": dict(WICAN, interface=0),
         "supply": {"socket": SOCKET}}
    s.update(kw)
    return s


def case_settings(M, work):
    must(M.check_settings(settings()) is None, "good settings refused")
    must(M.check_settings({"wican_board": "wican_v3",
                           "wican_esptool_device": dict(WICAN)}) is None,
         "settings with no supply refused here (the runner refuses them)")
    for kw in ({"wican_mode": "off"}, {"wican_mode": "usb"},
               {"wican_mode": "hold"}, {"wican_mode": None},
               {"wican_state": "mode 0, 12 V only"}, {"wican_state": ""}):
        try:
            M.check_settings(settings(**kw))
        except M.WicanSettingsError as e:
            t = str(e)
            must(list(kw)[0] in t and "retired" in t and
                 "The WiCAN during interposer bench runs" in t, t)
            continue
        raise AssertionError("settings with %r taken" % (kw,))
    try:
        M.check_settings(settings(wican_mode="off", wican_state="x"))
    except M.WicanSettingsError as e:
        must("wican_mode, wican_state" in str(e) and "remove them" in str(e), str(e))
    else:
        raise AssertionError("settings with both retired keys taken")
    must(raises(M.WicanSettingsError, M.check_settings,
                {"wican_board": "wican_v3", "supply": {"socket": SOCKET}}),
         "no USB IDs taken")
    s = settings()
    del s["wican_board"]
    must(raises(M.WicanSettingsError, M.check_settings, s), "no board taken")
    M.check_settings(settings(wican_board="wican_pro"))
    must(M.RETIRED == ("wican_mode", "wican_state"), M.RETIRED)
    for gone in ("mode", "state_text", "has_supply", "hold_step", "HOLD_ENTER",
                 "SUPPLY_ON", "MODES", "DEFAULT"):
        must(not hasattr(M, gone), "%s is still in wican_off" % gone)
    must("off" in M.STATE_TEXT and "not on USB" in M.STATE_TEXT and
         "spec 9" in M.STATE_TEXT and "wican_mode" not in M.STATE_TEXT,
         M.STATE_TEXT)


def case_board(M, work):
    must(M.board(settings()) == "wican_v3", "the OBD not taken")
    must(M.BOARD_KEY == "wican_board", M.BOARD_KEY)
    must(set(M.BOARDS) == {"wican_v3", "wican_pro"}, M.BOARDS)
    for bad in (None, "", "obd", "WICAN_V3", "wican_v4", "x2", 3, ["wican_v3"]):
        s = settings(wican_board=bad)
        if bad is None:
            del s["wican_board"]
        try:
            M.board(s)
        except M.WicanSettingsError as e:
            t = str(e)
            must("wican_board" in t and "wican_v3 (the WiCAN OBD)" in t and
                 "wican_pro (the WiCAN Pro)" in t and
                 "The WiCAN during interposer bench runs" in t, t)
            continue
        raise AssertionError("board %r taken" % (bad,))
    must(M.board(settings(wican_board="wican_pro")) == "wican_pro",
         "the Pro not taken")


def case_usb_ids(M, work):
    must(raises(M.WicanSettingsError, M.usb_ids, {}), "no device taken")
    for k in ("vid", "pid", "serial"):
        d = dict(WICAN)
        d[k] = ""
        must(raises(M.WicanSettingsError, M.usb_ids, {"wican_esptool_device": d}),
             "no %s taken" % k)
    ids = M.usb_ids(settings())
    must(ids == {"vid": "303a", "pid": "1001", "serial": WICAN["serial"]}, ids)


def case_usb_present(M, work):
    ids = M.usb_ids(settings())
    root = tree(os.path.join(work, "with"), wican=True)
    got = M.usb_present(ids, root)
    must(got == ["1-3.1"], "the WiCAN not found alone: %r" % got)
    root2 = tree(os.path.join(work, "without"), wican=False)
    got = M.usb_present(ids, root2)
    must(got == [], "found with the WiCAN gone: %r" % got)
    must(M.usb_present(dict(ids, serial=X2_SERIAL), root2) == ["1-3.4"],
         "the X2 by its own serial")
    must(raises(OSError, M.usb_present, ids, os.path.join(work, "nowhere")),
         "an unlistable root taken as empty")
    M.SYSFS = root
    must(M.usb_present(ids) == ["1-3.1"], "the default root is not SYSFS")


def case_listen(M, work):
    msgs = [Msg(0x7F4), Msg(0x7F4), Msg(0x7F1, ext=True), Msg(0, err=True),
            Msg(0x123)]
    buses = setup(M, work, msgs=msgs)
    h = M.listen(0.05)
    must(h["frames"] == {0x7F4: 2, 0x7F1: 1, 0x123: 1}, h)
    must(h["errors"] == 1 and h["wican"] == {}, h)
    must(buses[-1].shut == 1, "not shut down")
    for i in M.WICAN_IDS:
        setup(M, os.path.join(work, "id%x" % i), msgs=[Msg(i)])
        must(M.listen(0.05)["wican"] == {i: 1}, "0x%03X not counted" % i)
    must(set(M.WICAN_IDS) == {0x051, 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9},
         M.WICAN_IDS)
    b = FakeBus([], fail=True)
    M.OPENER = lambda: b
    must(raises(RuntimeError, M.listen, 0.05) and b.shut == 1,
         "not shut down when recv raises")


def _logs(d, name):
    return [f for f in os.listdir(d) if f.startswith("wican_off_%s_" % name)]


def case_step(M, work):
    d = os.path.join(work, "ok")
    os.makedirs(d)
    setup(M, d, msgs=[Msg(0x7F4), Msg(0x7F5)])
    out = M.step("start", settings(), d, platform="linux")
    t = out["detail"]
    must(out["ok"] is True, out)
    for want in ("WiCAN off between checks (spec 9, \"The WiCAN during "
                 "interposer bench runs\")",
                 "supply: off, read by this step through the supply service "
                 "(on False", "USB: absent", "2 frame(s)",
                 "serial of the WiCAN OBD (wican_v3)",
                 "none from the WiCAN's identifiers", M.PROVES):
        must(want in t, "%r not in %r" % (want, t))
    must(out["found"]["usb"] == [] and out["found"]["supply"]["on"] is False, out)
    must(M.SUPPLY_CALLS == [("client", SOCKET), ("live_read",)], M.SUPPLY_CALLS)
    must(len(_logs(d, "start")) == 1, os.listdir(d))

    d = os.path.join(work, "supplyon")
    os.makedirs(d)
    buses = setup(M, d, supply=READ_ON)
    out = M.step("release", settings(), d, platform="linux")
    must(out["ok"] is False and "SUPPLY NOT OFF" in out["detail"] and
         "USB: absent" in out["detail"] and len(buses) == 1, out)

    d = os.path.join(work, "onusb")
    os.makedirs(d)
    buses = setup(M, d, wican_usb=True)
    out = M.step("start", settings(), d, platform="linux")
    must(out["ok"] is False and "WICAN ON USB at 1-3.1: it must be off USB "
         "between checks" in out["detail"], out)
    must(len(buses) == 1 and "listen" in out["found"], "the listen did not run")

    d = os.path.join(work, "heard")
    os.makedirs(d)
    setup(M, d, msgs=[Msg(0x7F4), Msg(0x7F8), Msg(0x051)])
    out = M.step("release", settings(), d, platform="linux")
    must(out["ok"] is False and "WICAN HEARD" in out["detail"] and
         "0x7F8 x1" in out["detail"] and "0x051 x1" in out["detail"], out)

    d = os.path.join(work, "noopen")
    os.makedirs(d)
    setup(M, d, opener_fail=True)
    out = M.step("start", settings(), d, platform="linux")
    must(out["ok"] is False and "LISTEN FAILED" in out["detail"] and
         "PCAN did not open stub" in out["detail"], out)

    d = os.path.join(work, "nosys")
    os.makedirs(d)
    setup(M, d)
    M.SYSFS = os.path.join(d, "nowhere")
    out = M.step("start", settings(), d, platform="linux")
    must(out["ok"] is False and "USB NOT CHECKED" in out["detail"], out)

    d = os.path.join(work, "noids")
    os.makedirs(d)
    setup(M, d)
    s = settings()
    del s["wican_esptool_device"]
    out = M.step("start", s, d, platform="linux")
    must(out["ok"] is False and "USB NOT CHECKED" in out["detail"] and
         "wican_esptool_device" in out["detail"], out)

    # the board the settings name (spec 9, 2026-12-10): none or an unknown
    # one fails the step, the WiCAN's USB IDs absent from the tree all the
    # same, and the listen still runs
    for tag, s in (("noboard", {k: v for k, v in settings().items()
                                if k != "wican_board"}),
                   ("unknown", settings(wican_board="wican_v4"))):
        d = os.path.join(work, tag)
        os.makedirs(d)
        buses = setup(M, d)
        out = M.step("start", s, d, platform="linux")
        must(out["ok"] is False and "USB NOT CHECKED" in out["detail"] and
             "wican_board" in out["detail"] and len(buses) == 1, (tag, out))

    # the Pro takes the OBD's step (spec 9, user, 2026-12-11), by the USB
    # IDs the settings give, which for the Pro are its CH342F's
    d = os.path.join(work, "pro")
    os.makedirs(d)
    buses = setup(M, d, msgs=[Msg(0x7F4)])
    out = M.step("start", settings(wican_board="wican_pro"), d, platform="linux")
    must(out["ok"] is True and "USB: absent" in out["detail"] and
         "serial of the WiCAN Pro (wican_pro)" in out["detail"] and
         len(buses) == 1, out)
    d = os.path.join(work, "pro_onusb")
    os.makedirs(d)
    buses = setup(M, d, wican_usb=True)
    out = M.step("release", settings(wican_board="wican_pro"), d, platform="linux")
    must(out["ok"] is False and "WICAN ON USB at 1-3.1" in out["detail"] and
         len(buses) == 1, out)

    d = os.path.join(work, "win")
    os.makedirs(d)
    setup(M, d)
    out = M.step("start", settings(), d, platform="win32")
    must(out["ok"] is False and "USB NOT CHECKED" in out["detail"], out)


def case_hooks(M, work):
    buses = setup(M, work)
    on_start, on_end = M.hooks(settings(), platform="linux")
    out = on_start("x2", None, None, work)
    must(out["ok"] is True and len(buses) == 1 and len(_logs(work, "start")) == 1, out)
    out = on_end("x2", None, None, work)
    must(out["ok"] is True and len(buses) == 2 and len(_logs(work, "release")) == 1, out)
    must(M.SUPPLY_CALLS == [("client", SOCKET), ("live_read",)] * 2, M.SUPPLY_CALLS)
    for hook in (on_start, on_end):
        out = hook("wican", None, None, work)
        must(out["ok"] is True and len(buses) == 2 and len(M.SUPPLY_CALLS) == 4,
             (out, len(buses), M.SUPPLY_CALLS))


def case_supply(M, work):
    def rd(reply, s=None):
        calls = []
        M.CLIENT = fake_client(reply, calls)
        return M.supply_read(settings() if s is None else s) + (calls,)
    ok, t, f, calls = rd(dict(READ_OFF, fault="k4 mismatch stub"))
    must(ok and "on False" in t and "volts_set 12.0" in t and "amps_set 0.2" in t
         and "fault k4 mismatch stub" in t, (ok, t))
    must(f == {"on": False, "volts_set": 12.0, "amps_set": 0.2,
               "fault": "k4 mismatch stub"}, f)
    must(calls == [("client", SOCKET), ("live_read",)], calls)
    ok, t, f, _c = rd(READ_ON)
    must(not ok and "SUPPLY NOT OFF" in t and "on True" in t and f["on"] is True, t)
    ok, t, _f, _c = rd({"ok": True, "supply": True})
    must(not ok and "SUPPLY NOT OFF" in t and "on None" in t, t)
    ok, t, _f, _c = rd(["not", "an", "object"])
    must(not ok and "SUPPLY NOT OFF" in t, t)
    ok, t, f, _c = rd(Refused("no-supply", "the service has no supply stub"))
    must(not ok and "SUPPLY NOT READ: no-supply: the service has no supply stub"
         in t and "no-supply" in f["error"], (t, f))
    ok, t, _f, _c = rd(FileNotFoundError(2, "No such file stub"))
    must(not ok and "SUPPLY NOT READ: FileNotFoundError" in t, t)
    for bad in ({}, {"supply": "/run/x.sock"}, {"supply": {"socket": ""}},
                {"supply": {}}):
        ok, t, _f, calls = rd(READ_OFF, dict(settings(), **bad) if bad else
                              {k: v for k, v in settings().items() if k != "supply"})
        must(not ok and "settings supply.socket" in t and calls == [], (bad, t, calls))
    ok, t, _f, calls = rd(READ_OFF, settings(supply={"socket": "/run/other.sock"}))
    must(ok and calls[0] == ("client", "/run/other.sock"), calls)
    # no stand-in: the shared client, from a stand-in vtrux_bench.supply
    made = []

    class Supply:
        def __init__(self, role, pid, socket_path=None):
            made.append((role, pid, socket_path))

        def live_read(self):
            return READ_OFF

        def read(self):
            raise AssertionError("read() used, not live_read()")
    pkgs = {n: types.ModuleType(n) for n in
            ("vtrux_bench", "vtrux_bench.supply", "vtrux_bench.supply.client")}
    pkgs["vtrux_bench.supply.client"].Supply = Supply
    pkgs["vtrux_bench"].supply = pkgs["vtrux_bench.supply"]
    pkgs["vtrux_bench.supply"].client = pkgs["vtrux_bench.supply.client"]
    keep = {k: sys.modules.get(k) for k in pkgs}
    sys.modules.update(pkgs)
    try:
        M.CLIENT = None
        ok, t, _f = M.supply_read(settings())
    finally:
        for k, v in keep.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    must(ok and made == [(M.SUPPLY_ROLE, os.getpid(), SOCKET)], (ok, t, made))
    must(M.SUPPLY_ROLE == "tester (charge-interposer)", M.SUPPLY_ROLE)


def case_opener(M, work):
    calls = []
    fake_roles = types.ModuleType("adapter_roles")

    def pcanfd_report(bitrate, **kw):
        calls.append((bitrate, kw))
        return FakeBus([])
    fake_roles.pcanfd_report = pcanfd_report
    fake_can = types.ModuleType("can")
    fake_can.BusState = types.SimpleNamespace(PASSIVE="PASSIVE-STATE", ACTIVE="A")
    keep = {k: sys.modules.get(k) for k in ("adapter_roles", "can")}
    sys.modules["adapter_roles"], sys.modules["can"] = fake_roles, fake_can
    try:
        M.OPENER = None
        M.listen(0.01)
    finally:
        for k, v in keep.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    must(calls == [(500000, {"state": "PASSIVE-STATE"})], calls)


CASES = [case_settings, case_board, case_usb_ids, case_usb_present,
         case_listen, case_step, case_hooks, case_opener, case_supply]

MUTANTS = [
    # the retired settings (spec 9, 2026-12-06)
    ("a retired setting taken", "    if named:\n        raise",
     "    if False:\n        raise"),
    ("wican_state not retired", 'RETIRED = ("wican_mode", "wican_state")',
     'RETIRED = ("wican_mode",)'),
    ("wican_mode not retired", 'RETIRED = ("wican_mode", "wican_state")',
     'RETIRED = ("wican_state",)'),
    ("a retired setting refused without the spec named",
     '"settings %s: retired with the WiCAN\'s usb and hold modes (%s, "',
     '"settings %s: retired with the WiCAN\'s usb and hold modes (%.0s, "'),
    ("check_settings not checking the USB IDs", "            % (\", \".join(named), SPEC, \"them\" if len(named) > 1 else \"it\"))\n    board(settings)\n    usb_ids(settings)\n",
     "            % (\", \".join(named), SPEC, \"them\" if len(named) > 1 else \"it\"))\n    board(settings)\n"),
    ("no USB IDs taken as none", '    if not isinstance(dev, dict):\n        raise',
     '    if not isinstance(dev, dict):\n        return {"vid": "", "pid": "", "serial": ""}\n        raise'),
    ("the serial not compared", "        if ser is not None and ser.lower() == ids[\"serial\"].lower():",
     "        if True:"),
    ("the serial compared case by case",
     "        if ser is not None and ser.lower() == ids[\"serial\"].lower():",
     "        if ser is not None and ser == ids[\"serial\"]:"),
    ("vid and pid compared case by case",
     "        if vid.lower() != ids[\"vid\"] or pid.lower() != ids[\"pid\"]:",
     "        if vid != ids[\"vid\"] or pid != ids[\"pid\"]:"),
    ("an unlistable root taken as empty", "    for name in sorted(os.listdir(root)):",
     "    for name in (sorted(os.listdir(root)) if os.path.isdir(root) else []):"),
    ("the WiCAN on USB taken as ok",
     "            if present:\n                ok = False",
     "            if present:\n                ok = True"),
    ("a USB list that cannot be read taken as ok",
     "        except (OSError, WicanSettingsError) as e:\n            ok = False",
     "        except (OSError, WicanSettingsError) as e:\n            ok = True"),
    ("off Linux taken as ok", "    if not linux(platform):\n        ok = False",
     "    if not linux(platform):\n        ok = True"),
    ("the WiCAN heard taken as ok", "        if heard[\"wican\"]:\n            ok = False",
     "        if heard[\"wican\"]:\n            ok = True"),
    ("a PCAN that does not open taken as ok",
     "    except Exception as e:                              # noqa: BLE001\n        ok = False",
     "    except Exception as e:                              # noqa: BLE001\n        ok = True"),
    ("extended frames counted as the WiCAN",
     "            if not getattr(msg, \"is_extended_id\", False) and i in WICAN_IDS:",
     "            if i in WICAN_IDS:"),
    ("the inhibit frame 0x051 not a WiCAN identifier",
     "WICAN_IDS = (0x051, 0x7F0,", "WICAN_IDS = (0x7F0,"),
    ("the diag pages 0x7F8 and 0x7F9 not WiCAN identifiers",
     "0x7F3, 0x7F8, 0x7F9)", "0x7F3)"),
    ("error frames counted as frames", "                errors += 1\n                continue",
     "                errors += 1"),
    ("the bus not shut down", "    finally:\n        bus.shutdown()",
     "    finally:\n        pass"),
    ("the step on every board", "            if board != X2_BOARD:",
     "            if False:"),
    ("the release runs the start step", '    return make("start"), make("release")',
     '    return make("start"), make("start")'),
    ("what the checks prove not recorded", "    parts.append(PROVES)\n", ""),
    ("the supply not named", '    parts = ["WiCAN off between checks (%s)" % SPEC, stext]',
     '    parts = ["WiCAN off between checks (%s)" % SPEC]'),
    ("the spec not named", '    parts = ["WiCAN off between checks (%s)" % SPEC, stext]',
     '    parts = ["WiCAN off between checks", stext]'),
    # the runner's supply read-back (the pin move to shared/bench
    # 2026.11.30; the charge-interposer reviewer, 2026-11-30)
    ("the supply's result not in the step's",
     "    ok, stext, sfound = supply_read(settings)\n",
     "    _ok, stext, sfound = supply_read(settings)\n    ok = True\n"),
    ("an output that says nothing taken as off",
     '    if r.get("on") is not False:\n', '    if r.get("on") is True:\n'),
    ("a reply that is not an object raises",
     "    r = r if isinstance(r, dict) else {}\n", ""),
    ("a failed read taken as ok", '        return False, "SUPPLY NOT READ: %s" % why',
     '        return True, "SUPPLY NOT READ: %s" % why'),
    ("no socket taken as ok", '        return False, "SUPPLY NOT READ: %s" % e,',
     '        return True, "SUPPLY NOT READ: %s" % e,'),
    ("an empty socket taken", '            or not s["socket"]:\n',
     '            or False:\n'),
    ("the socket not the settings'", '    return s["socket"]\n',
     '    return "/run/vtrux-supply/supply.sock"\n'),
    ("read, not live_read (a service with no supply passes)",
     "        r = _client(sock).live_read()\n", "        r = _client(sock).read()\n"),
    ("the shared client not given the socket",
     "    return SC.Supply(SUPPLY_ROLE, os.getpid(), socket_path=socket_path)",
     "    return SC.Supply(SUPPLY_ROLE, os.getpid())"),
    ("the fault not reported", 'SUPPLY_KEPT = ("on", "volts_set", "amps_set", "fault")',
     'SUPPLY_KEPT = ("on", "volts_set", "amps_set")'),
    ("the supply read on every board", "            if board != X2_BOARD:\n"
     "                return dict(ok=True, detail=\"no WiCAN-off step for the %s\" % board)\n",
     "            if board != X2_BOARD:\n                supply_read(settings)\n"
     "                return dict(ok=True, detail=\"no WiCAN-off step for the %s\" % board)\n"),
    ("the PCAN not PASSIVE",
     "    return adapter_roles.pcanfd_report(BITRATE, state=can.BusState.PASSIVE)",
     "    return adapter_roles.pcanfd_report(BITRATE)"),
    ("no log written",
     "        with open(os.path.join(logdir, \"wican_off_%s_%s.txt\" % (",
     "        with open(os.devnull + (\"\" if 1 else \"wican_off_%s_%s.txt\" % ("),
    ("the listen not judged",
     "    ok = _listen_part(parts, found) and ok\n",
     "    _listen_part(parts, found)\n"),
    # the board the settings name (spec 9, user, 2026-12-10)
    ("check_settings not checking the board",
     "    board(settings)\n    usb_ids(settings)\n", "    usb_ids(settings)\n"),
    ("no board taken as the OBD",
     "    b = settings.get(BOARD_KEY)\n",
     "    b = settings.get(BOARD_KEY, \"wican_v3\")\n"),
    ("any string taken as a board",
     "    if not isinstance(b, str) or b not in BOARDS:\n",
     "    if not isinstance(b, str):\n"),
    ("the board compared without its case",
     "    if not isinstance(b, str) or b not in BOARDS:\n",
     "    if not isinstance(b, str) or b.lower() not in BOARDS:\n"),
    ("the Pro refused (spec 9, user, 2026-12-11: it takes the OBD's steps)",
     "    if not isinstance(b, str) or b not in BOARDS:\n",
     "    if not isinstance(b, str) or b not in BOARDS or b == \"wican_pro\":\n"),
    ("the Pro's USB result naming the OBD",
     "                             % (BOARDS[b], b, SYSFS))",
     "                             % (BOARDS[\"wican_v3\"], \"wican_v3\", SYSFS))"),
    ("the step not checking the board",
     "            b = board(settings)\n",
     "            b = settings.get(BOARD_KEY) or \"wican_v3\"\n"),
    ("a bad board refused without the boards named",
     '                "%s (%s)" % kv for kv in sorted(BOARDS.items())), SPEC))',
     '                "%s" % kv[0] for kv in sorted(BOARDS.items())), SPEC))'),
    ("the board not named in the USB result",
     "                             % (BOARDS[b], b, SYSFS))",
     "                             % (\"the WiCAN\", \"\", SYSFS))"),
]


def run_cases(path, base):
    bad = []
    for c in CASES:
        work = os.path.join(base, c.__name__)
        os.makedirs(work)
        M = load(path)
        try:
            c(M, work)
            print("ok    %s" % c.__name__, flush=True)
        except Exception as e:                          # noqa: BLE001
            print("FAIL  %s  %s: %s" % (c.__name__, type(e).__name__, str(e)[:300]),
                  flush=True)
            bad.append(c.__name__)
    return bad


def main(argv):
    with scratch_dir.run("wican-off-test") as base:
        if "--can-fail" not in argv:
            bad = run_cases(MODULE, os.path.join(base, "t"))
            print("\nwican_off_test: %s" % ("all checks OK" if not bad
                                           else "%d FAILED" % len(bad)))
            return 1 if bad else 0
        print("-- control: the unedited wican_off.py", flush=True)
        if run_cases(MODULE, os.path.join(base, "control")):
            print("\nREFUSED: the control fails")
            return 1
        with open(MODULE, encoding="utf-8") as f:
            src = f.read()
        caught = 0
        for n, (name, old, new) in enumerate(MUTANTS, 1):
            if src.count(old) != 1:
                print("FAIL  m%d %s: NOT APPLIED (the edit matched %d times)"
                      % (n, name, src.count(old)), flush=True)
                continue
            d = os.path.join(base, "m%d" % n)
            os.makedirs(d)
            p = os.path.join(d, "wican_off.py")
            with open(p, "w", encoding="utf-8", newline="\n") as f:
                f.write(src.replace(old, new))
            print("-- m%d %s" % (n, name), flush=True)
            bad = run_cases(p, os.path.join(d, "t"))
            caught += bool(bad)
            print("%s  m%d %s: %s" % ("ok  " if bad else "FAIL", n, name,
                                      ("fails " + ", ".join(bad)) if bad
                                      else "STILL PASSES -- nothing checks it"), flush=True)
        print("\n%d of %d mutants caught" % (caught, len(MUTANTS)))
        return 0 if caught == len(MUTANTS) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
