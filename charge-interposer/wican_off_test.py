#!/usr/bin/env python3
"""Test of wican_off.py: the WiCAN's mode in an interposer bench run (usb,
off or hold) and the start and release steps of off and hold mode. No
hardware: a made-up sysfs USB device tree in the test's scratch folder, a
stand-in PCAN (FakeBus) that gives the frames it is handed and records its
shutdown, and a stand-in esptool runner (FakeEsptool) for hold mode.

    python3.13 -B charge-interposer/wican_off_test.py [--can-fail]

Each case names what it checks:
  1. mode         no wican_mode is off (default); "usb", "off" and "hold"
                  are taken (settings); any other value (USB, none, "",
                  None, on, HOLD, held) raises
  2. state-text   off mode records STATE_TEXT whatever wican_state says;
                  hold mode HOLD_STATE_TEXT; usb mode the settings'
                  wican_state, or "not recorded"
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
                  ok, naming the mode and its source, the supply's read,
                  USB absent, the frames heard and none from the WiCAN, and
                  what the two checks prove; its log in logdir. Not ok,
                  each naming why: the WiCAN on USB (the listen still
                  runs), the WiCAN heard, the PCAN not opening, sysfs not
                  listable, no USB IDs in the settings, off Linux, the
                  supply read on (USB and the listen still checked)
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
 10. has-supply   a "supply" in the settings is seen, even a malformed one
                  (supply_socket refuses it); none is not
 11. hold-options HOLD_ENTER resets into the ROM loader and stays there
                  with no stub; HOLD_CHECK neither resets nor loads the
                  stub; SUPPLY_ON is 12 V, 0.2 A
 12. hold-step    with no supply: the start runs HOLD_ENTER then HOLD_CHECK
                  under tag hold_start, reads no supply, and names the
                  mode, NO_SUPPLY_TEXT, the chip, the port, both calls, the
                  frames heard and PROVES_HOLD, with its log; the release
                  runs HOLD_CHECK alone. Not ok, naming why, with the listen
                  still run: the check failing at the release, the enter or
                  the check failing at the start, no port for the runner,
                  the WiCAN heard, the PCAN not opening. With a supply: ok
                  only when the read is on at 12 V and 0.2 A; off, another
                  setpoint or another limit fails, and the chip and listen
                  still run
 13. hold-hooks   in hold mode, on the X2, on_start runs the hold's start
                  and on_end its release; on any other board neither runs
                  esptool nor opens the PCAN; off mode runs no esptool
 14. hold-runner  with no stand-in, the runner is bench_wican._Esptool with
                  wican_pin.load(), the settings, the log folder and the tag
--can-fail runs the cases on the unedited wican_off.py first (the control,
which must pass), then on edited copies, one edit each; every edit must
make a case fail.

Charge-interposer tester, 2026-11-29 (the charge-interposer reviewer's
WiCAN-optional job: a self-test and a can-fail for the new paths); hold
mode 2026-12-04 (spec 9, "The WiCAN during interposer bench runs"; the
charge-interposer reviewer's item W).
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
    s = {"wican_esptool_device": dict(WICAN, interface=0),
         "supply": {"socket": SOCKET}}
    s.update(kw)
    return s


class FakeEsptool:
    """A stand-in for bench_wican's esptool runner: each chip_check recorded
    in calls as (tag, opts); raises where fail names the call ("enter" or
    "check"), as the runner does when esptool fails or the chip is not the
    WiCAN."""
    def __init__(self, calls, tag, fail=None):
        self.calls, self.tag, self.fail = calls, tag, fail
        self.port = "/dev/ttyACM-wican-stub"

    def chip_check(self, before=()):
        what = "enter" if "default_reset" in before else "check"
        self.calls.append((self.tag, tuple(before)))
        if self.fail == what:
            raise RuntimeError("esptool chip_id %s stub failed" % what)
        return "ESP32-C3", WICAN["serial"].lower()


def fake_esptool(calls, fail=None, made=None):
    """An ESPTOOL factory; each (settings, logdir, tag) recorded in made."""
    def factory(settings, logdir, tag):
        if made is not None:
            made.append((settings, logdir, tag))
        if fail == "port":
            raise RuntimeError("no device with the WiCAN's IDs stub")
        return FakeEsptool(calls, tag, fail)
    return factory


def hold_settings(**kw):
    s = settings(wican_mode="hold", wican_mac=WICAN["serial"].lower())
    del s["supply"]
    s.update(kw)
    return s


def case_mode(M, work):
    must(M.mode({}) == ("off", "default"), "no wican_mode: %r" % (M.mode({}),))
    must(M.mode({"wican_mode": "usb"}) == ("usb", "settings"), "usb")
    must(M.mode({"wican_mode": "off"}) == ("off", "settings"), "off")
    must(M.mode({"wican_mode": "hold"}) == ("hold", "settings"), "hold")
    for bad in ("USB", "none", "", None, "on", "HOLD", "held"):
        must(raises(M.WicanModeError, M.mode, {"wican_mode": bad}),
             "wican_mode %r taken" % (bad,))


def case_state_text(M, work):
    must(M.state_text({"wican_state": "mode 0, 12 V only"}) == M.STATE_TEXT,
         "off by default must record STATE_TEXT")
    must(M.state_text({"wican_mode": "off", "wican_state": "x"}) == M.STATE_TEXT,
         "off must record STATE_TEXT")
    must(M.state_text({"wican_mode": "usb", "wican_state": "mode 0, 12 V only"})
         == "mode 0, 12 V only", "usb: the settings' text")
    must(M.state_text({"wican_mode": "usb"}) == "not recorded", "usb, none")
    must("off" in M.STATE_TEXT and "unplugged" in M.STATE_TEXT, M.STATE_TEXT)
    must(M.state_text({"wican_mode": "hold", "wican_state": "x"}) ==
         M.HOLD_STATE_TEXT, "hold must record HOLD_STATE_TEXT")
    must("download mode" in M.HOLD_STATE_TEXT and "hold" in M.HOLD_STATE_TEXT,
         M.HOLD_STATE_TEXT)


def case_has_supply(M, work):
    must(M.has_supply(settings()) is True, "a supply in the settings not seen")
    must(M.has_supply(hold_settings()) is False, "no supply seen as one")
    must(M.has_supply(settings(supply={})) is True,
         "a malformed supply taken as none (supply_socket must refuse it)")


def case_hold_options(M, work):
    must(M.HOLD_ENTER == ("--before", "default_reset", "--after", "no_reset",
                          "--no-stub"), M.HOLD_ENTER)
    must(M.HOLD_CHECK == ("--before", "no_reset", "--after", "no_reset",
                          "--no-stub"), M.HOLD_CHECK)
    must(M.SUPPLY_ON == (12.0, 0.2), M.SUPPLY_ON)


def case_hold_step(M, work):
    calls, made = [], []
    d = os.path.join(work, "start")
    os.makedirs(d)
    buses = setup(M, d, msgs=[Msg(0x7F4)])
    M.ESPTOOL = fake_esptool(calls, made=made)
    out = M.hold_step("start", hold_settings(), d, "settings")
    t = out["detail"]
    must(out["ok"] is True, out)
    must(calls == [("hold_start", M.HOLD_ENTER), ("hold_start", M.HOLD_CHECK)], calls)
    must(len(made) == 1 and made[0][1] == d and made[0][2] == "hold_start", made)
    for want in ("WiCAN mode hold (settings)", M.NO_SUPPLY_TEXT,
                 "download mode: the chip (ESP32-C3) answered the ROM loader "
                 "on /dev/ttyACM-wican-stub", "enter: esptool --before "
                 "default_reset", "check: esptool --before no_reset",
                 "1 frame(s)", "none from the WiCAN's identifiers", M.PROVES_HOLD):
        must(want in t, "%r not in %r" % (want, t))
    must(M.SUPPLY_CALLS == [], "a supply read with no supply: %r" % M.SUPPLY_CALLS)
    must(len(buses) == 1 and out["found"]["port"] == "/dev/ttyACM-wican-stub" and
         [c["call"] for c in out["found"]["chip"]] == ["enter", "check"] and
         out["found"]["supply"] == "not under the service", out["found"])
    must(len(_logs(d, "start")) == 1, os.listdir(d))

    calls[:] = []
    d = os.path.join(work, "release")
    os.makedirs(d)
    setup(M, d)
    M.ESPTOOL = fake_esptool(calls)
    out = M.hold_step("release", hold_settings(), d, "settings")
    must(out["ok"] is True and calls == [("hold_release", M.HOLD_CHECK)], (out, calls))
    must(len(_logs(d, "release")) == 1, os.listdir(d))

    for name, fail in (("release", "check"), ("start", "enter"),
                       ("start", "check"), ("start", "port")):
        calls[:] = []
        d = os.path.join(work, "%s-%s" % (name, fail))
        os.makedirs(d)
        buses = setup(M, d)
        M.ESPTOOL = fake_esptool(calls, fail=fail)
        out = M.hold_step(name, hold_settings(), d, "settings")
        must(out["ok"] is False and "DOWNLOAD MODE NOT CONFIRMED" in out["detail"]
             and "stub" in out["detail"], (name, fail, out))
        must(len(buses) == 1, "the listen did not run (%s, %s)" % (name, fail))
    must(calls == [], "the check ran after a runner that could not start: %r" % calls)

    d = os.path.join(work, "heard")
    os.makedirs(d)
    setup(M, d, msgs=[Msg(0x7F9)])
    M.ESPTOOL = fake_esptool([])
    out = M.hold_step("release", hold_settings(), d, "settings")
    must(out["ok"] is False and "WICAN HEARD" in out["detail"] and
         "0x7F9 x1" in out["detail"], out)

    d = os.path.join(work, "noopen")
    os.makedirs(d)
    setup(M, d, opener_fail=True)
    M.ESPTOOL = fake_esptool([])
    out = M.hold_step("start", hold_settings(), d, "settings")
    must(out["ok"] is False and "LISTEN FAILED" in out["detail"], out)

    # with a supply in the settings: on at SUPPLY_ON, read by the step
    on = dict(READ_OFF, on=True, volts_set=12.0, amps_set=0.2)
    for reply, ok in ((on, True), (READ_OFF, False), (dict(on, volts_set=13.0), False),
                      (dict(on, amps_set=0.3), False)):
        d = os.path.join(work, "supply-%d" % len(os.listdir(work)))
        os.makedirs(d)
        setup(M, d, supply=reply)
        M.ESPTOOL = fake_esptool([])
        out = M.hold_step("start", hold_settings(supply={"socket": SOCKET}),
                          d, "settings")
        must(out["ok"] is ok and M.SUPPLY_CALLS == [("client", SOCKET), ("live_read",)],
             (reply, out, M.SUPPLY_CALLS))
        must(("supply: on at 12 V, 0.2 A" if ok else "SUPPLY NOT AT 12 V, 0.2 A")
             in out["detail"], out["detail"])
        must("download mode: the chip" in out["detail"] and
             "vehicle segment:" in out["detail"], "a failed supply read stopped the "
             "other checks: %r" % out["detail"])


def case_hold_hooks(M, work):
    calls = []
    buses = setup(M, work)
    M.ESPTOOL = fake_esptool(calls)
    on_start, on_end = M.hooks(hold_settings(), "settings", platform="linux")
    out = on_start("x2", None, None, work)
    must(out["ok"] is True and "WiCAN mode hold" in out["detail"] and
         calls == [("hold_start", M.HOLD_ENTER), ("hold_start", M.HOLD_CHECK)] and
         len(buses) == 1, (out, calls))
    out = on_end("x2", None, None, work)
    must(out["ok"] is True and calls[2:] == [("hold_release", M.HOLD_CHECK)] and
         len(buses) == 2, (out, calls))
    for hook in (on_start, on_end):
        out = hook("wican", None, None, work)
        must(out["ok"] is True and len(calls) == 3 and len(buses) == 2,
             (out, calls))
    # off mode never reaches the WiCAN's port
    calls[:] = []
    on_start, on_end = M.hooks(settings(), "default", platform="linux")
    on_start("x2", None, None, work)
    on_end("x2", None, None, work)
    must(calls == [], "off mode ran esptool: %r" % calls)


def case_hold_runner(M, work):
    """With no stand-in, the runner is bench_wican._Esptool with the WiCAN's
    pin (wican_pin.load()), the settings, the log folder and the tag."""
    made = []
    fake_bw = types.ModuleType("bench_wican")
    fake_pin = types.ModuleType("wican_pin")
    fake_pin.load = lambda: {"pin": "stub"}

    def _Esptool(pin, settings_, logdir, tag):
        made.append((pin, settings_, logdir, tag))
        return FakeEsptool([], tag)
    fake_bw._Esptool = _Esptool
    keep = {k: sys.modules.get(k) for k in ("bench_wican", "wican_pin")}
    sys.modules["bench_wican"], sys.modules["wican_pin"] = fake_bw, fake_pin
    try:
        M.ESPTOOL = None
        s = hold_settings()
        M._esptool(s, work, "hold_start")
    finally:
        for k, v in keep.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v
    must(made == [({"pin": "stub"}, s, work, "hold_start")], made)


def case_usb_ids(M, work):
    must(raises(M.WicanModeError, M.usb_ids, {}), "no device taken")
    for k in ("vid", "pid", "serial"):
        d = dict(WICAN)
        d[k] = ""
        must(raises(M.WicanModeError, M.usb_ids, {"wican_esptool_device": d}),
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
    out = M.step("start", settings(), d, "default", platform="linux")
    t = out["detail"]
    must(out["ok"] is True, out)
    for want in ("WiCAN mode off (default)",
                 "supply: off, read by this step through the supply service "
                 "(on False", "USB: absent", "2 frame(s)",
                 "none from the WiCAN's identifiers", M.PROVES):
        must(want in t, "%r not in %r" % (want, t))
    must(out["found"]["usb"] == [] and out["found"]["supply"]["on"] is False, out)
    must(M.SUPPLY_CALLS == [("client", SOCKET), ("live_read",)], M.SUPPLY_CALLS)
    must(len(_logs(d, "start")) == 1, os.listdir(d))

    d = os.path.join(work, "supplyon")
    os.makedirs(d)
    buses = setup(M, d, supply=READ_ON)
    out = M.step("release", settings(), d, "default", platform="linux")
    must(out["ok"] is False and "SUPPLY NOT OFF" in out["detail"] and
         "USB: absent" in out["detail"] and len(buses) == 1, out)

    d = os.path.join(work, "onusb")
    os.makedirs(d)
    buses = setup(M, d, wican_usb=True)
    out = M.step("start", settings(), d, "settings", platform="linux")
    must(out["ok"] is False and "WICAN ON USB at 1-3.1" in out["detail"], out)
    must(len(buses) == 1 and "listen" in out["found"], "the listen did not run")

    d = os.path.join(work, "heard")
    os.makedirs(d)
    setup(M, d, msgs=[Msg(0x7F4), Msg(0x7F8), Msg(0x051)])
    out = M.step("release", settings(), d, "default", platform="linux")
    must(out["ok"] is False and "WICAN HEARD" in out["detail"] and
         "0x7F8 x1" in out["detail"] and "0x051 x1" in out["detail"], out)

    d = os.path.join(work, "noopen")
    os.makedirs(d)
    setup(M, d, opener_fail=True)
    out = M.step("start", settings(), d, "default", platform="linux")
    must(out["ok"] is False and "LISTEN FAILED" in out["detail"] and
         "PCAN did not open stub" in out["detail"], out)

    d = os.path.join(work, "nosys")
    os.makedirs(d)
    setup(M, d)
    M.SYSFS = os.path.join(d, "nowhere")
    out = M.step("start", settings(), d, "default", platform="linux")
    must(out["ok"] is False and "USB NOT CHECKED" in out["detail"], out)

    d = os.path.join(work, "noids")
    os.makedirs(d)
    setup(M, d)
    out = M.step("start", {}, d, "default", platform="linux")
    must(out["ok"] is False and "USB NOT CHECKED" in out["detail"] and
         "wican_esptool_device" in out["detail"], out)

    d = os.path.join(work, "win")
    os.makedirs(d)
    setup(M, d)
    out = M.step("start", settings(), d, "default", platform="win32")
    must(out["ok"] is False and "USB NOT CHECKED" in out["detail"], out)


def case_hooks(M, work):
    buses = setup(M, work)
    on_start, on_end = M.hooks(settings(), "default", platform="linux")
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


CASES = [case_mode, case_state_text, case_usb_ids, case_usb_present,
         case_listen, case_step, case_hooks, case_opener, case_supply,
         case_has_supply, case_hold_options, case_hold_step, case_hold_hooks,
         case_hold_runner]

MUTANTS = [
    ("the default is usb", 'DEFAULT = "off"', 'DEFAULT = "usb"'),
    ("any wican_mode taken", "    if m not in MODES:\n        raise",
     "    if False:\n        raise"),
    ("off mode records the settings' wican_state",
     '    if m == "off":\n        return STATE_TEXT',
     '    if False:\n        return STATE_TEXT'),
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
     "        except (OSError, WicanModeError) as e:\n            ok = False",
     "        except (OSError, WicanModeError) as e:\n            ok = True"),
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
    ("the supply not named", '    parts = ["WiCAN mode off (%s)" % source, stext]',
     '    parts = ["WiCAN mode off (%s)" % source]'),
    ("the source not named", '    parts = ["WiCAN mode off (%s)" % source, stext]',
     '    parts = ["WiCAN mode off", stext]'),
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
    # hold mode (spec 9, "The WiCAN during interposer bench runs";
    # the charge-interposer reviewer, 2026-12-04)
    ("hold not a mode", 'MODES = ("usb", "off", "hold")', 'MODES = ("usb", "off")'),
    ("hold records the settings' wican_state",
     '    if m == "hold":\n        return HOLD_STATE_TEXT', '    if False:\n        return HOLD_STATE_TEXT'),
    ("the enter resets the chip after (it runs its application)",
     'HOLD_ENTER = ("--before", "default_reset", "--after", "no_reset"',
     'HOLD_ENTER = ("--before", "default_reset", "--after", "hard_reset"'),
    ("the enter does not reset into the loader",
     'HOLD_ENTER = ("--before", "default_reset",', 'HOLD_ENTER = ("--before", "no_reset",'),
    ("the enter loads the stub",
     '"--after", "no_reset", "--no-stub")\nHOLD_CHECK',
     '"--after", "no_reset")\nHOLD_CHECK'),
    ("the check resets the chip into the loader (always answers)",
     'HOLD_CHECK = ("--before", "no_reset",', 'HOLD_CHECK = ("--before", "default_reset",'),
    ("the check loads the stub",
     'HOLD_CHECK = ("--before", "no_reset", "--after", "no_reset", "--no-stub")',
     'HOLD_CHECK = ("--before", "no_reset", "--after", "no_reset")'),
    ("the release resets into the loader again",
     '    calls = ([("enter", HOLD_ENTER)] if name == "start" else []) + \\',
     '    calls = ([("enter", HOLD_ENTER)] if True else []) + \\'),
    ("the start never confirms the hold",
     '        [("check", HOLD_CHECK)]\n', '        []\n'),
    ("a chip that does not answer taken as ok",
     '        ok = False\n        parts.append("DOWNLOAD MODE NOT CONFIRMED',
     '        ok = True\n        parts.append("DOWNLOAD MODE NOT CONFIRMED'),
    ("hold mode: the listen not judged",
     "    ok = _listen_part(parts, found) and ok\n    parts.append(PROVES_HOLD)",
     "    _listen_part(parts, found)\n    parts.append(PROVES_HOLD)"),
    ("hold mode: what the checks prove not recorded", "    parts.append(PROVES_HOLD)\n", ""),
    ("hold mode: the supply never read", "    if has_supply(settings):\n",
     "    if False:\n"),
    ("hold mode: the supply read always", "    if has_supply(settings):\n",
     "    if True:\n"),
    ("hold mode: the supply's result ignored", "        ok = sok\n", "        ok = True\n"),
    ("hold mode: the supply read as off mode's", "supply_read(settings, SUPPLY_ON)",
     "supply_read(settings)"),
    ("a malformed supply taken as none", '    return "supply" in settings',
     '    return bool(settings.get("supply"))'),
    ("the setpoint not compared", '        if r.get("on") is not True or r.get("volts_set") != on[0] \\',
     '        if r.get("on") is not True or False \\'),
    ("the current limit not compared", '                or r.get("amps_set") != on[1]:',
     '                or False:'),
    ("on not compared", '        if r.get("on") is not True or r.get("volts_set")',
     '        if False or r.get("volts_set")'),
    ("hooks run off mode's step in hold mode", "            if held:\n",
     "            if False:\n"),
    ("hooks run the hold in off mode", '    held = mode(settings)[0] == "hold"',
     '    held = True'),
    ("hold mode: no log written",
     '    _log(logdir, name, out["detail"])\n    return out\n\n\ndef hooks',
     '    return out\n\n\ndef hooks'),
    ("the runner not given the WiCAN's pin",
     "    return bench_wican._Esptool(wican_pin.load(), settings, logdir, tag)",
     "    return bench_wican._Esptool({}, settings, logdir, tag)"),
    ("the runner given another tag",
     '        et = _esptool(settings, logdir, "hold_%s" % name)',
     '        et = _esptool(settings, logdir, "hold")'),
    ("the port not recorded", '        found["port"] = et.port\n', ''),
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
