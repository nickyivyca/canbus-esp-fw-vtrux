"""Hold the X2 in its ROM download mode (off the CAN bus) and read its CAN1 pins.

Gen-inhibit tester, 2026-10-10. Approved by the reviewer the same day for the
OBSERVE ACK-error case and the interposer-presence arms, as a way to take the
X2 off the WiCAN's segment with no cable move and no reflash. Conditions: the
X2 is identified on the wire before and after, its silence is shown on the wire
before anything relies on it, it is back in its app at the end, and the TX
pin's state while held is recorded. The X2 is shared with the charge-interposer
sessions, so a hold is noted in firmware/bench-holder.md.

In download mode the app is not running, so its TWAI controller is not either:
the X2 cannot ACK, cannot send and cannot bridge. What then decides the wire is
its CAN1 transceiver's TXD input, on GPIO7 (RXD is GPIO6;
charge-interposer firmware `CAN1_TX_GPIO = 7`). The hold reads, by esptool
read_mem in the ROM (ESP32-S3 addresses from ESP-IDF v5.4.1
components/soc/esp32s3/register/soc/{reg_base,gpio_reg,io_mux_reg}.h):

  GPIO_ENABLE_REG   0x60004020  bit 7: GPIO7 output driver enabled
  GPIO_IN_REG       0x6000403C  bits 7 / 6: GPIO7 / GPIO6 input levels
  GPIO_FUNC7_OUT_SEL_CFG_REG 0x60004570  what drives GPIO7's output, if enabled
  IO_MUX_GPIO7_REG  0x60009020  FUN_PD bit 7, FUN_PU bit 8, FUN_IE bit 9,
                                MCU_SEL bits 12-14
  IO_MUX_GPIO6_REG  0x6000901C  (the same fields, for RXD)

A TXD that is NOT driven and reads 1 is recessive. A TXD driven, or reading 0,
is not, and `decode` says so. GPIO6 reads the bus as the transceiver sees it
(1 = recessive), a spot sample only.

    py -3.14 x2_hold.py hold      # reset into download mode, read the pins
    py -3.14 x2_hold.py pins      # read the pins again, no reset
    py -3.14 x2_hold.py release   # watchdog reset into the app
Each writes runs/x2_hold_<cmd>_<stamp>.json. Identify the app afterwards with
interposer-firmware/bench_identify_board.py --require-witness.

esptool (gen-inhibit reviewer, 2026-11-11; gi_esptool.py): the argv in GI_ESPTOOL_ARGV,
[<python>, "-m", "esptool"] from settings.esptool.argv, at the pinned version, read
before anything else; unset, another form or another version refuses (exit 2, no
record, nothing run on the board). Every record holds esptool_argv and
esptool_version. Command names are the underscore ones (read_mem). enable-inputs uses
esptool's Python API, so it runs x2_hold_inputs.py under that argv's python.

The port (DEVICES-SPEC S1; gen-inhibit reviewer, 2026-11-12; gi_serial.py): the X2 is
named by its USB IDs in GI_X2_DEVICE, resolved to its /dev/serial/by-id/ path through the
core's serial_dev before anything runs. No device, or not exactly one, refuses like
esptool (exit 2, no record). Every record holds the port and serial_device, what was
matched (S3). Linux only.

Each esptool call has its own time limit, CALL_TIMEOUT_S (gen-inhibit reviewer,
2026-11-30). On 2026-11-30 the X2 ran an image that read nothing from its USB serial
port: esptool's first write blocked until pySerial's "Write timeout" (10 s), and closing
the port took 32 s more. So five reads outlasted the suite's 120 s and left no output. A
call that runs past the limit is killed, and its text is what it printed so far. A call
killed so, or one that printed "Write timeout", ends the reads: the rest are skipped,
since each would block the same way. The record's "blocked" names that call and why
(null when no call blocked), and "call_timeout_s" the limit used. GI_X2_HOLD_CALL_TIMEOUT_S
sets another limit, for the harness test only.

`release` uses --after watchdog_reset (2026-12-30). After --before no_reset, --after
hard_reset left the X2 in its ROM loader: a no-reset read still got an answer, and the app
gave no banner. The watchdog reset took it out, 2 of 2. release exits 0 only if esptool
printed its line for that reset ("reset_line" in the record). That line does not show that
the app runs: identify it afterwards, as above.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)
import gi_esptool as GE  # noqa: E402  esptool from the settings, pinned (2026-11-11)
import gi_serial as GS  # noqa: E402  the X2's port by its USB IDs (DEVICES-SPEC S1, 2026-11-12)

HERE = os.path.dirname(os.path.abspath(__file__))
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
INPUTS = os.path.join(HERE, "x2_hold_inputs.py")
# A held ROM answers a read in under a second; a running image that reads its port fails
# "No serial data received" in about 5 s (2026-11-27 runs).
CALL_TIMEOUT_S = float(os.environ.get("GI_X2_HOLD_CALL_TIMEOUT_S") or 15)
BLOCKED_RX = re.compile(r"Write timeout", re.I)
RELEASE_LINE = "Hard resetting with a watchdog"     # 4.13.0's line for --after watchdog_reset
_ET = {}    # {"argv", "version"} once checked in this process (esptool_info)


def esptool_info():
    """esptool's argv and version, checked once per process (gi_esptool.checked)."""
    if not _ET:
        _ET.update(GE.checked())
    return _ET

REGS = {
    "GPIO_ENABLE": 0x60004020,
    "GPIO_IN": 0x6000403C,
    "GPIO7_OUT_SEL": 0x60004570,
    "IO_MUX_GPIO7": 0x60009020,
    "IO_MUX_GPIO6": 0x6000901C,
}
TX, RX = 7, 6


def parse_read_mem(text, addr):
    """The value esptool printed for addr ('0x60004020 = 0x00000000'), or None."""
    m = re.search(r"0x%08x\s*=\s*0x([0-9a-fA-F]{1,8})" % addr, text, re.I)
    return int(m.group(1), 16) if m else None


def _mux(v):
    return {"pulldown": bool(v >> 7 & 1), "pullup": bool(v >> 8 & 1),
            "input_enabled": bool(v >> 9 & 1), "mcu_sel": v >> 12 & 7}


def decode(regs):
    """TX/RX pin state from the register values. Missing values -> 'unknown'."""
    if any(regs.get(k) is None for k in REGS):
        return {"verdict": "unknown", "why": "a register was not read",
                "missing": [k for k in REGS if regs.get(k) is None]}
    tx_driven = bool(regs["GPIO_ENABLE"] >> TX & 1)
    tx_level = regs["GPIO_IN"] >> TX & 1
    rx_level = regs["GPIO_IN"] >> RX & 1
    out = {"tx_gpio": TX, "tx_driven": tx_driven, "tx_level": tx_level,
           "tx_out_sel": regs["GPIO7_OUT_SEL"] & 0x1FF,
           "tx_iomux": _mux(regs["IO_MUX_GPIO7"]),
           "rx_gpio": RX, "rx_level": rx_level, "rx_iomux": _mux(regs["IO_MUX_GPIO6"])}
    # GPIO_IN reads 0 for a pin whose input is disabled, whatever the pin's real level:
    # the ROM leaves GPIO6/7 with FUN_IE clear (read 2026-10-10), and the first version
    # called that "dominant". `enable-inputs` sets FUN_IE so the levels can be read.
    if not out["rx_iomux"]["input_enabled"]:
        out["rx_level"] = None
    if not out["tx_iomux"]["input_enabled"]:
        out["tx_level"] = None
        out["verdict"] = "driven" if tx_driven else "not driven, level unreadable"
        out["why"] = ("GPIO7 input disabled (FUN_IE 0), so GPIO_IN says nothing about its level"
                      + ("; its output driver is enabled" if tx_driven else ""))
    elif not tx_driven and tx_level == 1:
        out["verdict"] = "recessive"
        out["why"] = "GPIO7 output not enabled and it reads 1: TXD idles recessive"
    elif tx_driven:
        out["verdict"] = "driven"
        out["why"] = "GPIO7's output driver is enabled (out_sel %d)" % out["tx_out_sel"]
    else:
        out["verdict"] = "dominant"
        out["why"] = "GPIO7 is not driven but reads 0"
    return out


def esptool(port, before, after, *args):
    """(rc, text). rc is None when the call ran past CALL_TIMEOUT_S and was killed; its text
    is then what it printed so far (unbuffered), and a TIMED OUT line."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    cmd = esptool_info()["argv"] + ["--chip", GE.CHIP, "--port", port,
                                    "--before", before, "--after", after] + list(args)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=env, timeout=CALL_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        part = "".join(x.decode("utf-8", "replace") if isinstance(x, bytes) else x
                       for x in (e.stdout, e.stderr) if x)
        return None, part + "\nTIMED OUT after %g s (killed)\n" % CALL_TIMEOUT_S
    return p.returncode, (p.stdout + p.stderr)


def blocked_why(rc, txt):
    """Why a call shows the port takes no input, or None."""
    if rc is None:
        return "timed out after %g s" % CALL_TIMEOUT_S
    if BLOCKED_RX.search(txt):
        return "could not write to the port (Write timeout)"
    return None


def read_regs(port, first_before):
    """(regs, raw, blocked): blocked is "<register>: <why>" for the call that ended the
    reads, or None."""
    regs, raw, blocked = {}, [], None
    before = first_before
    for name, addr in REGS.items():
        if blocked:
            regs[name] = None
            raw.append([name, None, ["skipped: %s" % blocked]])
            continue
        rc, txt = esptool(port, before, "no_reset", "read_mem", "0x%08x" % addr)
        regs[name] = parse_read_mem(txt, addr) if rc == 0 else None
        why = blocked_why(rc, txt)
        if why:
            blocked = "%s %s" % (name, why)
            lines = [ln for ln in txt.splitlines() if ln.strip()][-4:]
        else:
            lines = [ln for ln in txt.splitlines() if "0x%08x" % addr in ln.lower()
                     or "error" in ln.lower()][-2:]
        raw.append([name, rc, lines])
        before = "no_reset"
    return regs, raw, blocked


def read_with_inputs(port):
    """Set FUN_IE (bit 9) on GPIO7 and GPIO6 and read every register, in ONE esptool
    session. Input enable changes no output; the reset at release clears it.

    One session, because a separate `esptool write_mem` reported success and the next
    connection read the bit clear again (2026-10-10): something in each new connection
    resets it. So this uses esptool's Python API, in x2_hold_inputs.py run under the
    settings' esptool python (argv[0]), which checks the pinned version itself. Raises
    GE.Refused when that run refuses, fails, or prints no result."""
    info = esptool_info()
    cmd = [info["argv"][0], "-B", INPUTS, "--port", port, "--regs", json.dumps(REGS),
           "--enable", "IO_MUX_GPIO7,IO_MUX_GPIO6", "--pin", GE.PINNED]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=dict(os.environ, PYTHONIOENCODING="utf-8"),
                           timeout=CALL_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise GE.Refused("enable-inputs under %s: timed out after %g s (killed)"
                         % (info["argv"][0], CALL_TIMEOUT_S))
    lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
    try:
        res = json.loads(lines[-1]) if lines else {}
    except ValueError:
        res = {}
    if p.returncode != 0 or "regs" not in res:
        why = res.get("refused") or (p.stderr.strip().splitlines() or ["no output"])[-1]
        raise GE.Refused("enable-inputs under %s: rc %s, %s" % (info["argv"][0], p.returncode, why))
    return {k: int(v) for k, v in res["regs"].items()}, res["writes"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["hold", "pins", "enable-inputs", "release"])
    a = ap.parse_args()
    stamp = time.strftime("%Y%m%dT%H%M%S")
    try:
        info = esptool_info()
        dev = GS.resolve("x2")
    except (GE.Refused, GS.Refused) as e:
        print("REFUSED: %s (nothing run, no record)" % e)
        return 2
    a.port = dev["port"]
    rec = {"when": stamp, "cmd": a.cmd, "port": a.port, "serial_device": dev,
           "esptool_argv": info["argv"], "esptool_version": info["version"],
           "call_timeout_s": CALL_TIMEOUT_S, "blocked": None}
    if a.cmd == "enable-inputs":
        try:
            regs, rec["writes"] = read_with_inputs(a.port)
        except GE.Refused as e:
            regs, rec["writes"], rec["refused"] = {}, [], str(e)
        rec.update({"regs": {k: (None if v is None else "0x%08x" % v) for k, v in regs.items()},
                    "pins": decode(regs)})
        print("%s: TX (GPIO%d) %s -- %s; RX (GPIO%d) level %s"
              % (a.cmd, TX, rec["pins"]["verdict"], rec["pins"].get("why"), RX,
                 rec["pins"].get("rx_level")))
    elif a.cmd in ("hold", "pins"):
        regs, raw, rec["blocked"] = read_regs(a.port, "default_reset" if a.cmd == "hold" else "no_reset")
        rec.update({"regs": {k: (None if v is None else "0x%08x" % v) for k, v in regs.items()},
                    "esptool": raw, "pins": decode(regs)})
        if rec["blocked"]:
            print("%s: esptool BLOCKED: %s; the X2's port takes no input, the other reads skipped"
                  % (a.cmd, rec["blocked"]))
        print("%s: TX (GPIO%d) %s -- %s; RX (GPIO%d) level %s"
              % (a.cmd, TX, rec["pins"]["verdict"], rec["pins"].get("why"), RX,
                 rec["pins"].get("rx_level")))
    else:
        rc, txt = esptool(a.port, "no_reset", "watchdog_reset", "read_mem", "0x%08x" % REGS["GPIO_IN"])
        why = blocked_why(rc, txt)
        rec.update({"rc": rc, "blocked": why and "GPIO_IN %s" % why, "reset_line": RELEASE_LINE in txt,
                    "tail": [ln for ln in txt.splitlines()
                             if "reset" in ln.lower() or "error" in ln.lower()
                             or "timed out" in ln.lower()][-4:]})
        print("release: esptool rc %s, %s" % (rc, rec["tail"]))
    path = os.path.join(RUNS, "x2_hold_%s_%s.json" % (a.cmd, stamp))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    print("wrote", path)
    return 0 if (a.cmd == "release" and rec["rc"] == 0 and rec["reset_line"]) or \
        (a.cmd != "release" and rec["pins"]["verdict"] != "unknown") else 1


if __name__ == "__main__":
    sys.exit(main())
