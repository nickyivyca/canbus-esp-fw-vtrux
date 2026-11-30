#!/usr/bin/env python3
"""The WiCAN's mode in an interposer bench run: usb or off.

Charge-interposer tester, 2026-11-29 (the charge-interposer reviewer's job
the same day, from the user's ruling: "the tester should figure out how to
make this optional (which would just be to turn off the supply)"). With its
12 V off, the WiCAN's USB connects and drops about once a second, and that
disturbs the top hub that carries canmain, the Kvaser and the X2. So a run
can go ahead with the WiCAN unpowered and its USB unplugged.

The run setting `wican_mode` chooses:

  usb   the WiCAN is a board of every bench group (bench_wican.py): the
        runner identifies it over USB with esptool, loads its pinned image
        if needed, and gives it a USB hard reset at the start and at each
        release
  off   (the default: no check needs the WiCAN running; the reviewer,
        2026-11-29) the WiCAN is a board of no group, and nothing reaches
        it over USB. The bench suite puts these steps in the X2's start and
        end hooks (the runner calls hooks only for the boards of the run's
        groups):
          supply  "supply not read: no supply client in the pinned
                  shared/bench (2026.11.20)". The supply off and its
                  read-back come as their own change, after the Korad
                  bring-up and a pin move the reviewer orders
          usb     the WiCAN's USB IDs (settings.wican_esptool_device: vid,
                  pid and serial) are not in the kernel's USB device list
                  (/sys/bus/usb/devices/*/idVendor, idProduct, serial).
                  This lists devices and never opens one. The X2 has the
                  same vid and pid, so the serial must match too. Found, or
                  a list that cannot be read, fails the step
          listen  LISTEN_S on the vehicle segment through the PCAN (role
                  pcanfd) opened PASSIVE: no frame from the WiCAN's
                  identifiers (WICAN_IDS). A frame heard, or a PCAN that
                  does not open, fails the step
        A failed start step stops the bench, so every group that needs the
        lock is NOT-RUN with the reason. A failed end step opens the
        record with "RELEASE NOT CONFIRMED" (the reviewer, 2026-11-29:
        enough, with no shared/bench change). Each step's result names the
        mode and what the two checks prove together (PROVES).

The runner's release reads each board only through that board's identify
or end hook, so an off-mode release records the WiCAN as "not read: run has
no image or end hook for the wican", and the bench state shows BOARD STATE
UNKNOWN (the reviewer, 2026-11-29: accepted as an honest record).

Off Linux the usb check cannot run, so off mode's steps fail there.

    mode(settings)          -> (mode, source): "usb" or "off", and
                               "settings" or "default"; any other value
                               raises WicanModeError
    usb_ids(settings)       -> {vid, pid, serial} from wican_esptool_device;
                               raises WicanModeError if one is missing
    usb_present(ids, root)  -> the sysfs names of the USB devices with those
                               IDs; raises OSError if root cannot be listed
    listen(seconds)         -> {"frames": {id: n}, "errors": n, "wican":
                               {id: n}} from the PCAN PASSIVE
    step(name, settings, logdir, source, platform=None)
                            -> hook result {ok, detail, found}
    hooks(settings, source) -> (on_start, on_end): on the X2 the step
                               "start" or "release"; on any other board a
                               no-op result
    state_text(settings)    -> the --wican-state text the drivers record:
                               STATE_TEXT in off mode, the settings'
                               wican_state in usb mode

OPENER and SYSFS are module globals, read at each call, so the tests
(wican_off_test.py, bench_suite_test.py) point them at stand-ins.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

SETTING = "wican_mode"
MODES = ("usb", "off")
DEFAULT = "off"
X2_BOARD = "x2"
SYSFS = "/sys/bus/usb/devices"
OPENER = None               # () -> bus; None: adapter_roles.pcanfd_report PASSIVE
BITRATE = 500000            # the vehicle segment
LISTEN_S = 3.0
# The WiCAN's identifiers (gen-inhibit/SPEC.md at gen-inhibit/main 00e56ada):
# 0x051 the inhibit frame (INHIBIT), 0x7F0 the RESPOND probe, 0x7F1-0x7F3,
# 0x7F8 and 0x7F9 its diag pages
WICAN_IDS = (0x051, 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9)
SUPPLY_NOT_READ = ("supply not read: no supply client in the pinned "
                   "shared/bench (2026.11.20)")
STATE_TEXT = "off: not powered, USB unplugged (wican_mode off, wican_off.py)"
PROVES = ("the two checks prove together: the WiCAN is not on USB, and it "
          "sends nothing on the vehicle segment; a powered mode-0 WiCAN with "
          "its USB unplugged passes both (it neither sends nor acknowledges), "
          "which meets the premise of switch-errors, switch-pending, "
          "powerup-round and vport step 0 (the charge-interposer reviewer, "
          "2026-11-29)")


class WicanModeError(ValueError):
    """The WiCAN's mode or its settings cannot be resolved."""


def linux(platform=None):
    return (platform or sys.platform).startswith("linux")


def mode(settings):
    """-> (mode, source). source is "settings" when the run's settings name
    it, "default" otherwise."""
    if SETTING not in settings:
        return DEFAULT, "default"
    m = settings[SETTING]
    if m not in MODES:
        raise WicanModeError("settings %s is %r: it must be one of %s"
                             % (SETTING, m, ", ".join(MODES)))
    return m, "settings"


def state_text(settings):
    """The text the drivers record as --wican-state."""
    if mode(settings)[0] == "off":
        return STATE_TEXT
    return settings.get("wican_state", "not recorded")


def usb_ids(settings):
    """{vid, pid, serial} of the WiCAN's USB device, lower-case vid and pid,
    from settings.wican_esptool_device."""
    dev = settings.get("wican_esptool_device")
    if not isinstance(dev, dict):
        raise WicanModeError("wican_mode off needs settings wican_esptool_device "
                             "(the WiCAN's USB vid, pid and serial) to check "
                             "that it is not on USB")
    missing = [k for k in ("vid", "pid", "serial") if not dev.get(k)]
    if missing:
        raise WicanModeError("settings wican_esptool_device has no %s"
                             % ", ".join(missing))
    return {"vid": str(dev["vid"]).lower(), "pid": str(dev["pid"]).lower(),
            "serial": str(dev["serial"])}


def _read(path):
    try:
        with open(path, encoding="ascii", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def usb_present(ids, root=None):
    """The names of the sysfs USB devices (such as 1-3.1) whose idVendor,
    idProduct and serial are ids'. Reads attribute files only; never opens
    a device. Raises OSError if root cannot be listed."""
    root = root or SYSFS
    found = []
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        vid = _read(os.path.join(d, "idVendor"))
        pid = _read(os.path.join(d, "idProduct"))
        if vid is None or pid is None:
            continue                    # an interface or a root hub's port
        if vid.lower() != ids["vid"] or pid.lower() != ids["pid"]:
            continue
        ser = _read(os.path.join(d, "serial"))
        if ser is not None and ser.lower() == ids["serial"].lower():
            found.append(name)
    return found


def _open():
    if OPENER is not None:
        return OPENER()
    import can
    import adapter_roles
    return adapter_roles.pcanfd_report(BITRATE, state=can.BusState.PASSIVE)


def listen(seconds):
    """Every frame the PCAN PASSIVE receives for `seconds`."""
    bus = _open()
    frames, wican, errors = {}, {}, 0
    try:
        end = time.monotonic() + seconds
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            msg = bus.recv(timeout=left)
            if msg is None:
                continue
            if getattr(msg, "is_error_frame", False):
                errors += 1
                continue
            i = msg.arbitration_id
            frames[i] = frames.get(i, 0) + 1
            if not getattr(msg, "is_extended_id", False) and i in WICAN_IDS:
                wican[i] = wican.get(i, 0) + 1
    finally:
        bus.shutdown()
    return {"frames": frames, "errors": errors, "wican": wican}


def _ids(d):
    return ", ".join("0x%03X x%d" % (i, n) for i, n in sorted(d.items())) or "none"


def _log(logdir, name, text):
    try:
        with open(os.path.join(logdir, "wican_off_%s_%s.txt" % (
                name, time.strftime("%Y%m%dT%H%M%S"))), "w", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass


def step(name, settings, logdir, source, platform=None):
    """Off mode's checks at the start or the release. -> hook result."""
    ok = True
    parts = ["WiCAN mode off (%s)" % source, SUPPLY_NOT_READ]
    found = {"wican_mode": "off", "source": source, "supply": "not read"}
    if not linux(platform):
        ok = False
        parts.append("USB NOT CHECKED: off mode needs Linux's sysfs")
        found["usb"] = "not checked"
    else:
        try:
            present = usb_present(usb_ids(settings))
        except (OSError, WicanModeError) as e:
            ok = False
            parts.append("USB NOT CHECKED: %s: %s" % (type(e).__name__, e))
            found["usb"] = "not checked"
        else:
            found["usb"] = present
            if present:
                ok = False
                parts.append("WICAN ON USB at %s: off mode needs its USB "
                             "unplugged" % ", ".join(present))
            else:
                parts.append("USB: absent (no device with the WiCAN's vid, "
                             "pid and serial in %s)" % SYSFS)
    try:
        heard = listen(LISTEN_S)
    except Exception as e:                              # noqa: BLE001
        ok = False
        parts.append("LISTEN FAILED: the PCAN PASSIVE: %s: %s" % (type(e).__name__, e))
        found["listen"] = {"error": str(e)}
    else:
        found["listen"] = heard
        n = sum(heard["frames"].values())
        if heard["wican"]:
            ok = False
            parts.append("WICAN HEARD on the vehicle segment: %s in %g s on the "
                         "PCAN PASSIVE" % (_ids(heard["wican"]), LISTEN_S))
        else:
            parts.append("vehicle segment: %d frame(s) and %d error frame(s) in "
                         "%g s on the PCAN PASSIVE, none from the WiCAN's "
                         "identifiers (ids heard: %s)"
                         % (n, heard["errors"], LISTEN_S, _ids(heard["frames"])))
    parts.append(PROVES)
    out = dict(ok=ok, detail="; ".join(parts), found=found)
    _log(logdir, name, out["detail"])
    return out


def hooks(settings, source, platform=None):
    """(on_start, on_end) for off mode: on the X2 the step; on any other
    board nothing."""
    def make(name):
        def hook(board, img, ctx, logdir):
            if board != X2_BOARD:
                return dict(ok=True, detail="no WiCAN-off step for the %s" % board)
            return step(name, settings, logdir, source, platform)
        return hook
    return make("start"), make("release")
