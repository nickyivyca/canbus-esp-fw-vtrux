#!/usr/bin/env python3
"""The WiCAN's mode in an interposer bench run: usb, off or hold.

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
          supply  the step's own read of the bench supply through
                  shared/bench's client (vtrux_bench.supply.client,
                  live_read; reads are open to every client, DEVICES-SPEC
                  K7), at the socket the settings' "supply" names. The
                  runner keeps the output off and reads it back itself at
                  the start, each bench check's entry, a resume and the end
                  (the suite's off plan, bench_suite.supply_plan;
                  supply_run.py, K8), and its record keeps those calls.
                  The step does not read the runner's record, whose event
                  fields no spec publishes (the charge-interposer
                  reviewer, 2026-11-30). No socket in the settings, a read
                  that fails (a service with no supply included) or an
                  output that is not off fails the step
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
  hold  (spec 9, "The WiCAN during interposer bench runs": the bench with
        the WiCAN's USB; user, 2026-12-04, from the charge-interposer
        reviewer the same day) the WiCAN is a board of no group, as in off
        mode, and the X2's start and end hooks run these steps instead:
          chip    on the WiCAN's own port, resolved from its USB IDs by
                  bench_wican's esptool runner (settings.wican_esptool_device;
                  wican_esptool_port on Windows), with the chip and
                  settings.wican_mac checked each time:
                    start    `esptool --before default_reset --after
                             no_reset --no-stub chip_id` resets the chip
                             into its ROM download mode and leaves it
                             there (HOLD_ENTER), then HOLD_CHECK confirms
                             it still answers after esptool let go
                    release  HOLD_CHECK alone: `--before no_reset --after
                             no_reset --no-stub chip_id`. Nothing resets
                             the chip and no stub loads, so it answers only
                             if it is still in its ROM loader
                  A call that fails, or a chip that is not the WiCAN, fails
                  the step: DOWNLOAD MODE NOT CONFIRMED
          listen  as in off mode
        The supply is keyed to the settings, not to the mode (the
        reviewer, 2026-12-04): with "supply" in the settings the run powers
        the WiCAN at SUPPLY_USB as usb mode does (bench_suite.supply_plan);
        without it the suite has no supply plan, and the step records that
        the supply is not under the service, with no read (NO_SUPPLY_TEXT).
        No check of the bench suite needs the supply today; one that does
        is NOT-RUN with that reason. Off mode still needs the supply: with
        no "supply" in the settings the runner refuses the run before its
        take.

The runner's release reads each board only through that board's identify
or end hook, so an off-mode or hold-mode release records the WiCAN as "not
read: run has no image or end hook for the wican", and the bench state
shows BOARD STATE UNKNOWN (the reviewer, 2026-11-29: accepted as an honest
record).

Off Linux the usb check cannot run, so off mode's steps fail there.

    mode(settings)          -> (mode, source): "usb", "off" or "hold", and
                               "settings" or "default"; any other value
                               raises WicanModeError
    has_supply(settings)    -> True when the settings name a supply
    usb_ids(settings)       -> {vid, pid, serial} from wican_esptool_device;
                               raises WicanModeError if one is missing
    usb_present(ids, root)  -> the sysfs names of the USB devices with those
                               IDs; raises OSError if root cannot be listed
    listen(seconds)         -> {"frames": {id: n}, "errors": n, "wican":
                               {id: n}} from the PCAN PASSIVE
    supply_socket(settings) -> settings supply.socket; raises WicanModeError
    supply_read(settings)   -> (ok, text, found): the step's own read of
                               the supply through the shared client
    step(name, settings, logdir, source, platform=None)
                            -> hook result {ok, detail, found}
    hold_step(name, settings, logdir, source)
                            -> hook result {ok, detail, found}: hold mode
    hooks(settings, source) -> (on_start, on_end): on the X2 the mode's step
                               "start" or "release"; on any other board a
                               no-op result
    state_text(settings)    -> the --wican-state text the drivers record:
                               STATE_TEXT in off mode, HOLD_STATE_TEXT in
                               hold mode, the settings' wican_state in usb
                               mode

OPENER, SYSFS, CLIENT and ESPTOOL are module globals, read at each call, so
the tests (wican_off_test.py, bench_suite_test.py) point them at stand-ins.
"""

import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

SETTING = "wican_mode"
MODES = ("usb", "off", "hold")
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
# the step's own supply read (shared/bench 2026.11.30 vtrux_bench.supply):
# reads need no hold (DEVICES-SPEC K7 limits writes to the holder)
SUPPLY_ROLE = "tester (charge-interposer)"
SUPPLY_KEPT = ("on", "volts_set", "amps_set", "fault")
# the WiCAN's setpoint where the run powers it (usb mode, and hold mode with
# a supply): bench_suite.SUPPLY_USB, which must be the same (the
# charge-interposer reviewer, 2026-11-30 and 2026-12-04)
SUPPLY_ON = (12.0, 0.2)
CLIENT = None   # (socket) -> client with live_read(); None: the shared Supply
STATE_TEXT = "off: not powered, USB unplugged (wican_mode off, wican_off.py)"
PROVES = ("the two checks prove together: the WiCAN is not on USB, and it "
          "sends nothing on the vehicle segment; a powered mode-0 WiCAN with "
          "its USB unplugged passes both (it neither sends nor acknowledges), "
          "which meets the premise of switch-errors, switch-pending, "
          "powerup-round and vport step 0 (the charge-interposer reviewer, "
          "2026-11-29)")
# hold mode (spec 9, "The WiCAN during interposer bench runs")
ESPTOOL = None  # (settings, logdir, tag) -> runner with chip_check(before)
                # and port; None: bench_wican._Esptool with the WiCAN's pin
HOLD_ENTER = ("--before", "default_reset", "--after", "no_reset", "--no-stub")
HOLD_CHECK = ("--before", "no_reset", "--after", "no_reset", "--no-stub")
HOLD_STATE_TEXT = ("hold: on USB, held in its ROM download mode by the run "
                   "(wican_mode hold, wican_off.py)")
NO_SUPPLY_TEXT = ("supply: not under the supply service (no \"supply\" in "
                  "the settings): fixed on by hand, not read")
PROVES_HOLD = ("the checks prove together: the WiCAN's chip answered its ROM "
               "loader on the port its USB IDs resolve to, with no reset and "
               "no stub, so its application was not running and its CAN "
               "standby pin floats, with the transceiver's pull-up keeping "
               "it in standby; and it sent nothing on the vehicle segment "
               "(spec 9, \"The WiCAN during interposer bench runs\")")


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
    m = mode(settings)[0]
    if m == "off":
        return STATE_TEXT
    if m == "hold":
        return HOLD_STATE_TEXT
    return settings.get("wican_state", "not recorded")


def has_supply(settings):
    """True when the settings name a bench supply ("supply"), whatever its
    shape: supply_socket refuses a bad one."""
    return "supply" in settings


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


def supply_socket(settings):
    """The supply service's socket from the machine settings' "supply"
    (shared/bench supply_run's setting, {"socket": path}). Raises
    WicanModeError if it is missing or not that shape."""
    s = settings.get("supply")
    if not isinstance(s, dict) or not isinstance(s.get("socket"), str) \
            or not s["socket"]:
        raise WicanModeError("settings supply.socket must name the bench "
                             "supply service's socket")
    return s["socket"]


def _client(socket_path):
    if CLIENT is not None:
        return CLIENT(socket_path)
    from vtrux_bench.supply import client as SC
    return SC.Supply(SUPPLY_ROLE, os.getpid(), socket_path=socket_path)


def supply_read(settings, on=None):
    """The step's own read of the bench supply through the shared client
    (live_read: a service with no supply raises). -> (ok, text, found).
    With on None, ok only when the service reads the output off; with on
    (volts, amps), only when it reads the output on at that setpoint and
    current limit."""
    try:
        sock = supply_socket(settings)
    except WicanModeError as e:
        return False, "SUPPLY NOT READ: %s" % e, {"error": str(e)}
    try:
        r = _client(sock).live_read()
    except Exception as e:                              # noqa: BLE001
        why = "%s: %s" % (getattr(e, "kind", None) or type(e).__name__, e)
        return False, "SUPPLY NOT READ: %s" % why, {"error": why}
    r = r if isinstance(r, dict) else {}
    found = {k: r.get(k) for k in SUPPLY_KEPT}
    seen = ", ".join("%s %s" % (k, r.get(k)) for k in SUPPLY_KEPT)
    if on is not None:
        if r.get("on") is not True or r.get("volts_set") != on[0] \
                or r.get("amps_set") != on[1]:
            return False, ("SUPPLY NOT AT %g V, %g A: the supply service "
                           "reads %s" % (on[0], on[1], seen)), found
        return True, ("supply: on at %g V, %g A, read by this step through "
                      "the supply service (%s)" % (on[0], on[1], seen)), found
    if r.get("on") is not False:
        return False, "SUPPLY NOT OFF: the supply service reads %s" % seen, found
    return True, ("supply: off, read by this step through the supply "
                  "service (%s)" % seen), found


def step(name, settings, logdir, source, platform=None):
    """Off mode's checks at the start or the release. -> hook result."""
    ok, stext, sfound = supply_read(settings)
    parts = ["WiCAN mode off (%s)" % source, stext]
    found = {"wican_mode": "off", "source": source, "supply": sfound}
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
    ok = _listen_part(parts, found) and ok
    parts.append(PROVES)
    out = dict(ok=ok, detail="; ".join(parts), found=found)
    _log(logdir, name, out["detail"])
    return out


def _listen_part(parts, found):
    """Both modes' listen on the vehicle segment, its text added to parts
    and its result to found. -> ok."""
    ok = True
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
    return ok


def _esptool(settings, logdir, tag):
    if ESPTOOL is not None:
        return ESPTOOL(settings, logdir, tag)
    import bench_wican
    import wican_pin
    return bench_wican._Esptool(wican_pin.load(), settings, logdir, tag)


def hold_step(name, settings, logdir, source):
    """Hold mode's checks at the start ("start": reset into the ROM loader,
    then confirm) or the release (confirm only). -> hook result."""
    parts = ["WiCAN mode hold (%s)" % source]
    found = {"wican_mode": "hold", "source": source}
    ok = True
    if has_supply(settings):
        sok, stext, found["supply"] = supply_read(settings, SUPPLY_ON)
        ok = sok
    else:
        stext, found["supply"] = NO_SUPPLY_TEXT, "not under the service"
    parts.append(stext)
    calls = ([("enter", HOLD_ENTER)] if name == "start" else []) + \
        [("check", HOLD_CHECK)]
    found["chip"] = []
    try:
        et = _esptool(settings, logdir, "hold_%s" % name)
        found["port"] = et.port
        for what, opts in calls:
            typ, mac = et.chip_check(opts)
            found["chip"].append({"call": what, "type": typ, "mac": mac})
    except Exception as e:  # noqa: BLE001 (the runner's errors, the core's Refused)
        ok = False
        parts.append("DOWNLOAD MODE NOT CONFIRMED: %s: %s"
                     % (type(e).__name__, e))
        found["chip_error"] = str(e)
    else:
        parts.append("download mode: the chip (%s) answered the ROM loader "
                     "on %s (%s)" % (found["chip"][-1]["type"], et.port,
                                     "; ".join("%s: esptool %s chip_id"
                                               % (w, " ".join(o))
                                               for w, o in calls)))
    ok = _listen_part(parts, found) and ok
    parts.append(PROVES_HOLD)
    out = dict(ok=ok, detail="; ".join(parts), found=found)
    _log(logdir, name, out["detail"])
    return out


def hooks(settings, source, platform=None):
    """(on_start, on_end) for off or hold mode: on the X2 the mode's step;
    on any other board nothing."""
    held = mode(settings)[0] == "hold"

    def make(name):
        def hook(board, img, ctx, logdir):
            if board != X2_BOARD:
                return dict(ok=True, detail="no WiCAN-off step for the %s" % board)
            if held:
                return hold_step(name, settings, logdir, source)
            return step(name, settings, logdir, source, platform)
        return hook
    return make("start"), make("release")
