"""The built-in "esptool" flasher: a verified write over USB, recoverable
over USB alone.

Ported from the charge-interposer tester's flash_custody*.sh (2026-10-14 to
2026-10-17). In order, and stopping at the first failure:
  1. every file exists, and matches its expected md5 where one is given
     (the runner flashes only bins already matched to their manifest row);
  2. the auto-reset check: `esptool chip_id` on the port must return 0.
     If it does not, nothing is written -- a board whose auto-reset does
     not work may not come back without hands. The image (or
     settings.esptool) must name its chip, type and MAC, or nothing is
     written; the chip type and MAC that check reads must match it, and a
     mismatch means the port reached another board, so nothing is written
     and no further flash is allowed on that board (methodology,
     2026-10-20: the X2's image must never reach the WiCAN, and a check an
     image can skip by naming nothing is no check);
  3. `write_flash` of the board's bootloader at 0x0 and then every
     (offset, file), and esptool must report "Hash of data verified" once
     per file, the bootloader's included;
  4. the auto-reset check again, first thing after the write.
No step is retried. Every step's output is kept in the log folder.

The bootloader (shared/boards SPEC B10, user 2026-12-12): a USB load writes
the board's bootloader at 0x0, never the image's own build's. The board is
`params["board"]`, a shared/boards board name (not the bench label
Image.board), and is required. Its bootloader is this checkout's
`shared/boards/<board>/bootloader.bin` (BOARDS_DIR, found from this file's
own folder), so the flasher writes the bootloader of the shared tag it runs
from. Before anything is run, the flasher refuses an image with no board, a
board with no bootloader.bin, a board whose board.json target is not the
image's chip type, and an image that gives a file of its own at offset 0.
The write passes `--flash_mode keep --flash_freq keep --flash_size keep`,
so esptool does not change the flash settings in the bootloader's header
(B10: the bytes in flash are the file's bytes; esptool v4 otherwise takes
them from ESPTOOL_FM, ESPTOOL_FF and ESPTOOL_FS). A write whose output says
esptool set the flash params ("Flash params set to") fails. The result's
`bootloader` is {board, path, size, sha256}, for the run record.

One log folder can take several flashes: a start that loads both boards
writes both into its `start` folder, and run_local appends. So each file
keeps every flash's output, in order (`serial_device.txt` and
`flash_md5.txt` appended too, each flash's block opened by its image's
name), and
steps 2 and 3 judge only the output of their own esptool call, read from
where the file ended before it (`_run_read`). Reading the whole file judged
the first board's chip_id as the second's, and summed the "Hash of data
verified" lines of both writes: a WiCAN flashed after the X2 was refused as
"the port reached another board" (the charge-interposer tester, run 8b8e's
parts vp1-vp3, 2026-11-17).

esptool's command names (COMMANDS) are the underscore ones, `chip_id` and
`write_flash` (gen-inhibit reviewer, 2026-11-11). esptool v4, the one in
ESP-IDF v5.4.x's python env, takes only those, and refuses `chip-id` as an
invalid choice. esptool v5 takes both, and for the underscore names prints
deprecation warnings on stdout ahead of its output (v5.0.2, help only,
checked on NICKY-XPS by the gen-inhibit tester there, 2026-11-11), so the
output is read line by line wherever it is, never from its first line.

The port (DEVICES-SPEC S1-S3, `device_port`, the one place the systems
differ): on Linux the board is named by its USB IDs, `device`, and the port
is found when the flash starts, before any esptool call, by
`vtrux_bench.serial_dev` (its /dev/serial/by-id/ path). A `port` there is
refused, as is a device that matches no device or several, with nothing
run. On Windows the flasher keeps its `port`, a COM port name, as existing
tooling (user, 2026-11-11: the serial-device lookup needs no Windows
support; existing tooling keeps its Windows support). The result's `port`
and `device` (the IDs matched; None on Windows) go into the run record, and
into `serial_device.txt` in the log folder.

Image.params:
    board     a shared/boards board name ("wican_v3", "x2", "wican_pro"),
              REQUIRED: its bootloader.bin is written at 0x0 (B10)
    files     [[offset, path], ...]  e.g. [["0x8000", ".../partition-table.bin"],
              ["0x10000", ".../app.bin"]]; nothing at offset 0
    md5       {path: md5}            optional expected digests
    device    {"vid", "pid", "serial", "interface"} (serial_dev.config),
              Linux; default settings["esptool"]["device"]. From local
              settings: a serial number is a bench identifier
    port      a COM port name, Windows only; default
              settings["esptool"]["port"]
    baud      default settings["esptool"]["baud"] or 921600
    chip      {"type": "ESP32-S3", "mac": "<the board's MAC>"}, both
              REQUIRED; default settings["esptool"]["chip"]. The repo is
              public: a suite reads the MAC from its local, unpublished
              settings at run time, never from a literal in a file
Settings:
    esptool   {"argv": [...esptool.py], "device": {...} (Linux) or
               "port": <COM port> (Windows), "baud": 921600}
"""

import hashlib
import json
import os
import re
import subprocess

from .. import bench_lock as BL
from .. import serial_dev as SD
from .procs import run_local

RULES = {"chip_match": True, "chip_required": True, "port_refused": True,
         "resolve_first": True, "windows_port": True, "per_call_log": True,
         "board_bootloader": True, "board_required": True,
         "board_chip": True, "own_boot_refused": True,
         "keep_params": True, "params_unchanged": True}
# esptool's command names: underscore, which v4 and v5 both take
COMMANDS = {"chip_id": "chip_id", "write_flash": "write_flash"}
# write_flash's options that keep the bootloader header's flash settings (B10)
KEEP = ["--flash_mode", "keep", "--flash_freq", "keep", "--flash_size", "keep"]
# shared/boards in this checkout: .../shared/bench/vtrux_bench/run -> .../shared/boards
BOARDS_DIR = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", "..", "boards"))
BOARD_NAME = re.compile(r"^[a-z0-9_]+$")
this_env = BL.this_env      # tests set the environment here


def device_port(params, et, env=None):
    """(port, device): the port to give esptool and the IDs it was found by
    (None on Windows). The one place the two systems differ. Raises
    serial_dev.Refused when the port cannot be had: on Linux a `port`
    setting, no `device`, or a device that is not exactly one; on Windows
    no `port`."""
    env = env or this_env()
    dev = params.get("device") or et.get("device")
    port = params.get("port") or et.get("port")
    if env == "windows" and RULES["windows_port"]:
        if port:
            return port, None
        if dev is None:
            raise SD.Refused("esptool: no port (on windows the flasher keeps "
                             "its COM port setting)")
    if port and RULES["port_refused"]:
        raise SD.Refused("esptool: a port setting (%s) is refused on %s: name "
                         "the board by its USB IDs, device {vid, pid, serial, "
                         "interface} (DEVICES-SPEC S1)" % (port, env))
    if dev is None:
        if port:
            return port, None
        raise SD.Refused("esptool: no device setting {vid, pid, serial, "
                         "interface} (DEVICES-SPEC S1)")
    d = SD.resolve(dev, what="esptool device", env=env)
    return d["port"], d


def chip_read(text):
    """(chip type, MAC) as `esptool chip_id` printed them, or None each:
    v4's "Chip is" or v5's "Chip type:", on any line of the output."""
    typ = re.search(r"^(?:Chip type:\s*|Chip is\s+)(ESP32[-\w]*)", text, re.M)
    mac = re.search(r"^MAC:\s*([0-9a-fA-F:]{17})", text, re.M)
    return (typ.group(1) if typ else None,
            mac.group(1).lower() if mac else None)


def chip_unnamed(want):
    """A reason string if the image names no chip type or MAC, else None."""
    if not RULES["chip_required"]:
        return None
    miss = [k for k in ("type", "mac") if not (want or {}).get(k)]
    return ("names no chip %s" % " or ".join(miss)) if miss else None


def chip_mismatch(text, want):
    """A reason string if the chip_id output does not match `want`, else
    None. A key `want` does not give is not checked (chip_unnamed refuses
    such an image before this is reached)."""
    if not want or not RULES["chip_match"]:
        return None
    typ, mac = chip_read(text)
    bad = []
    if want.get("type") and typ != want["type"]:
        bad.append("type %s, expected %s" % (typ, want["type"]))
    if want.get("mac") and mac != want["mac"].lower():
        bad.append("MAC %s, expected %s" % (mac, want["mac"].lower()))
    return "; ".join(bad) or None


def offset_zero(off):
    """True if a files entry's offset is 0 ("0x0", "0", 0, "0x00000")."""
    try:
        return int(str(off).strip(), 0) == 0
    except ValueError:
        return False


def board_bootloader(params, chip):
    """(info, why): the board's bootloader for this image (B10), as
    {board, path, size, sha256}, or a reason it cannot be had. (None, None)
    when no bootloader is to be written (the rules switched off)."""
    if not RULES["board_bootloader"]:
        return None, None
    board = params.get("board")
    if not board:
        if not RULES["board_required"]:
            return None, None
        return None, ("names no board (params['board'], a shared/boards "
                      "board name)")
    if not isinstance(board, str) or not BOARD_NAME.match(board):
        return None, "board %r is not a shared/boards board name" % (board,)
    folder = os.path.join(BOARDS_DIR, board)
    path = os.path.join(folder, "bootloader.bin")
    if not os.path.isfile(path):
        return None, "board %s has no bootloader.bin in %s" % (board,
                                                              BOARDS_DIR)
    typ = (chip or {}).get("type")
    if typ and RULES["board_chip"]:
        try:
            with open(os.path.join(folder, "board.json"), encoding="utf-8") as f:
                target = json.load(f)["target"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            return None, "board %s: no target read from its board.json (%s)" % (
                board, type(e).__name__)
        if typ.replace("-", "").lower() != str(target).lower():
            return None, ("board %s is %s, but the image's chip is %s"
                          % (board, target, typ))
    with open(path, "rb") as f:
        data = f.read()
    return dict(board=board, path=path, size=len(data),
                sha256=hashlib.sha256(data).hexdigest()), None


def md5_of(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run_read(argv, env, timeout_s, log):
    """(rc, timed_out, text): run_local appending to `log`, and the text this
    call added to it, from where the file ended before (module docstring:
    one log folder, several flashes)."""
    start = os.path.getsize(log) if os.path.exists(log) else 0
    if not RULES["per_call_log"]:
        start = 0
    rc, to = run_local(argv, None, env, timeout_s, log)
    with open(log, "rb") as f:
        f.seek(start)
        text = f.read().decode("utf-8", errors="replace")
    return rc, to, text


def _esptool(settings):
    et = settings.get("esptool") or {}
    argv = et.get("argv")
    if not argv:
        raise ValueError("settings.esptool.argv is not set")
    return list(argv), et


def esptool_flash(image, params, settings, logdir):
    """Returns dict(ok, phase, detail, md5). Never raises for a failed
    flash; raises only for a mis-written image definition."""
    argv0, et = _esptool(settings)
    baud = str(params.get("baud") or et.get("baud") or 921600)
    files = params.get("files") or []
    if not files:
        raise ValueError("image %s: files are required" % image.name)
    env = {"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    # recoverable: may another flash be attempted in this run? False once
    # an auto-reset check has failed.
    out = dict(ok=False, phase="device", detail="", md5={}, recoverable=True,
               port=None, device=None, bootloader=None)

    # DEVICES-SPEC S1-S3: the port is found when the flash starts, before
    # anything else, and kept in the result for the record
    port = None
    if RULES["resolve_first"]:
        try:
            port, out["device"] = device_port(params, et)
        except SD.Refused as e:
            out["detail"] = "%s: nothing run" % e
            return out
    else:
        port = params.get("port") or et.get("port")
    out["port"] = port
    with open(os.path.join(logdir, "serial_device.txt"),
              "a" if RULES["per_call_log"] else "w", encoding="utf-8") as f:
        f.write("image: %s\nport: %s\n" % (image.name, port))
        for k in SD.KEYS + ("usb", "tty"):
            f.write("%s: %s\n" % (k, (out["device"] or {}).get(k)))
    out["phase"] = "files"

    for off, path in files:
        if not os.path.isfile(path):
            out["detail"] = "missing %s" % path
            return out
        out["md5"][path] = md5_of(path)
    want = params.get("md5") or {}
    for path, m in want.items():
        if out["md5"].get(path) != m:
            out["detail"] = "md5 of %s is %s, expected %s" % (
                path, out["md5"].get(path), m)
            return out

    # B10: the board's bootloader at 0x0, never the image's own build's
    out["phase"] = "bootloader"
    own = [off for off, _ in files if offset_zero(off)]
    if own and RULES["own_boot_refused"]:
        out["detail"] = ("image %s gives a file of its own at offset %s: the "
                         "board's bootloader is written at 0x0 (shared/boards "
                         "B10); nothing written" % (image.name, own[0]))
        return out
    boot, why = board_bootloader(params, params.get("chip") or et.get("chip"))
    if why:
        out["detail"] = "image %s %s: nothing written" % (image.name, why)
        return out
    writes = list(files)
    if boot:
        out["bootloader"] = boot
        out["md5"][boot["path"]] = md5_of(boot["path"])
        writes = [["0x0", boot["path"]]] + writes
    with open(os.path.join(logdir, "flash_md5.txt"),
              "a" if RULES["per_call_log"] else "w") as f:
        f.write("# image: %s\n" % image.name)
        for path, m in out["md5"].items():
            f.write("%s  %s\n" % (m, path))
    why = chip_unnamed(params.get("chip") or et.get("chip"))
    if why:
        out["phase"] = "chip-unnamed"
        out["detail"] = ("image %s %s (params['chip'] = {'type', 'mac'}, "
                         "from local settings): nothing written"
                         % (image.name, why))
        return out

    out["phase"] = "autoreset-before"
    log = os.path.join(logdir, "autoreset_before.txt")
    rc, to, text = _run_read(argv0 + ["--port", port, COMMANDS["chip_id"]],
                             env, 120, log)
    if rc != 0:
        out["detail"] = ("auto-reset check before the flash failed (rc=%s%s): "
                         "nothing written" % (rc, ", timeout" if to else ""))
        out["recoverable"] = False
        return out
    why = chip_mismatch(text, params.get("chip") or et.get("chip"))
    if why:
        out["phase"] = "chip-mismatch"
        out["detail"] = ("chip_id mismatch (%s): the port reached another "
                         "board; nothing written" % why)
        out["recoverable"] = False
        return out

    out["phase"] = "write"
    log = os.path.join(logdir, "flash.txt")
    cmd = argv0 + ["--port", port, "--baud", baud, COMMANDS["write_flash"]]
    if RULES["keep_params"]:
        cmd += KEEP
    for off, path in writes:
        cmd += [str(off), path]
    rc, to, text = _run_read(cmd, env, 600, log)
    verified = text.count("Hash of data verified")
    changed = RULES["params_unchanged"] and "Flash params set to" in text
    if rc != 0 or verified != len(writes) or changed:
        out["detail"] = ("write_flash rc=%s, %d of %d writes verified"
                         % (rc, verified, len(writes)))
        if changed:
            out["detail"] += ("; esptool set the flash params in the "
                              "bootloader's header, so the bytes in flash "
                              "are not the file's (shared/boards B10)")
        # Still run the after-check: it says whether USB recovery works.
        log2 = os.path.join(logdir, "autoreset_after.txt")
        rc2, _ = run_local(argv0 + ["--port", port, COMMANDS["chip_id"]],
                           None, env, 120, log2)
        out["detail"] += "; auto-reset check after: rc=%s" % rc2
        out["recoverable"] = rc2 == 0
        return out

    out["phase"] = "autoreset-after"
    log = os.path.join(logdir, "autoreset_after.txt")
    rc, to = run_local(argv0 + ["--port", port, COMMANDS["chip_id"]], None,
                       env, 120, log)
    if rc != 0:
        out["detail"] = ("written and verified, but the auto-reset check "
                         "after the flash failed (rc=%s): no further flash "
                         "may be attempted" % rc)
        out["recoverable"] = False
        return out
    out.update(ok=True, phase="done",
               detail="%d writes verified%s; auto-reset check rc=0 before "
                      "and after" % (verified, (
                          ", the board's bootloader (%s, sha256 %s) at 0x0 "
                          "among them" % (boot["board"], boot["sha256"][:8]))
                          if boot else ""))
    return out


def ota_flash(image, params, settings, logdir, hold=None):
    """The second built-in, "ota": an app image into a WiCAN over its hotspot
    (FLASH-SPEC, ota.py). It is also given the runner's hold of the bench (its
    takes_hold attribute; Engine.ensure_image). ota.py is imported when it is
    first called, so `python -m vtrux_bench.run.ota` runs it as the only copy."""
    from .ota import ota_flash as flasher
    return flasher(image, params, settings, logdir, hold=hold)


ota_flash.takes_hold = True

BUILTIN = {"esptool": esptool_flash, "ota": ota_flash}
