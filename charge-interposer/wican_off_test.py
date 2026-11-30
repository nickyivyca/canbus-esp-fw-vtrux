#!/usr/bin/env python3
"""Test of wican_off.py: the WiCAN's mode in an interposer bench run (usb or
off) and off mode's start and release steps. No hardware: a made-up sysfs
USB device tree in the test's scratch folder, and a stand-in PCAN
(FakeBus) that gives the frames it is handed and records its shutdown.

    python3.13 -B charge-interposer/wican_off_test.py [--can-fail]

Each case names what it checks:
  1. mode         no wican_mode is off (default); "usb" and "off" are taken
                  (settings); any other value (USB, none, "", None) raises
  2. state-text   off mode records STATE_TEXT whatever wican_state says;
                  usb mode the settings' wican_state, or "not recorded"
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
  6. step         Linux, USB absent, nothing heard: ok, naming the mode and
                  its source, the supply not read, USB absent, the frames
                  heard and none from the WiCAN, and what the two checks
                  prove; its log in logdir. Not ok, each naming why: the
                  WiCAN on USB (the listen still runs), the WiCAN heard,
                  the PCAN not opening, sysfs not listable, no USB IDs in
                  the settings, off Linux
  7. hooks        on the X2, on_start runs the step "start" and on_end the
                  step "release" (each with its own log); on any other
                  board neither opens the PCAN nor fails
  8. opener       with no stand-in, the PCAN is adapter_roles.pcanfd_report
                  at 500000 with state PASSIVE
--can-fail runs the cases on the unedited wican_off.py first (the control,
which must pass), then on edited copies, one edit each; every edit must
make a case fail.

Charge-interposer tester, 2026-11-29 (the charge-interposer reviewer's
WiCAN-optional job: a self-test and a can-fail for the new paths).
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


def setup(M, work, wican_usb=False, msgs=(), opener_fail=False):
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
    return buses


def settings(**kw):
    s = {"wican_esptool_device": dict(WICAN, interface=0)}
    s.update(kw)
    return s


def case_mode(M, work):
    must(M.mode({}) == ("off", "default"), "no wican_mode: %r" % (M.mode({}),))
    must(M.mode({"wican_mode": "usb"}) == ("usb", "settings"), "usb")
    must(M.mode({"wican_mode": "off"}) == ("off", "settings"), "off")
    for bad in ("USB", "none", "", None, "on"):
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
    for want in ("WiCAN mode off (default)", M.SUPPLY_NOT_READ, "USB: absent",
                 "2 frame(s)", "none from the WiCAN's identifiers", M.PROVES):
        must(want in t, "%r not in %r" % (want, t))
    must(out["found"]["usb"] == [] and out["found"]["supply"] == "not read", out)
    must(len(_logs(d, "start")) == 1, os.listdir(d))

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
    for hook in (on_start, on_end):
        out = hook("wican", None, None, work)
        must(out["ok"] is True and len(buses) == 2, (out, len(buses)))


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
         case_listen, case_step, case_hooks, case_opener]

MUTANTS = [
    ("the default is usb", 'DEFAULT = "off"', 'DEFAULT = "usb"'),
    ("any wican_mode taken", "    if m not in MODES:\n        raise",
     "    if False:\n        raise"),
    ("off mode records the settings' wican_state",
     '    if mode(settings)[0] == "off":\n        return STATE_TEXT',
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
    ("the supply not named", '    parts = ["WiCAN mode off (%s)" % source, SUPPLY_NOT_READ]',
     '    parts = ["WiCAN mode off (%s)" % source]'),
    ("the source not named", '    parts = ["WiCAN mode off (%s)" % source, SUPPLY_NOT_READ]',
     '    parts = ["WiCAN mode off", SUPPLY_NOT_READ]'),
    ("the PCAN not PASSIVE",
     "    return adapter_roles.pcanfd_report(BITRATE, state=can.BusState.PASSIVE)",
     "    return adapter_roles.pcanfd_report(BITRATE)"),
    ("no log written",
     "        with open(os.path.join(logdir, \"wican_off_%s_%s.txt\" % (",
     "        with open(os.devnull + (\"\" if 1 else \"wican_off_%s_%s.txt\" % ("),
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
