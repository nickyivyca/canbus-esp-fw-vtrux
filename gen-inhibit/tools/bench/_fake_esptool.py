"""A stand-in esptool package, for the harness tests of gi_esptool, x2_hold and
x2_flash_custody. No hardware, no port. Gen-inhibit tester, 2026-11-11.

make(root) writes root/esptool/ (a package, run as `<python> -m esptool` with root on
PYTHONPATH) and returns the environment to run it with. It stands in for esptool 4.13.0
as the ESP-IDF v5.4.2 python env has it: only the underscore command names (a dashed
one is refused as argparse refuses it, on stderr, exit 2), `version` printing a banner
then the bare version, and the Python API x2_hold_inputs.py uses (esptool.__version__,
esptool.cmds.detect_chip). chip_id prints the RFC 7042 documentation MAC
00:00:5e:00:53:01, the only kind of made-up MAC test_publish_scan allows (2026-11-12;
it was a locally administered one, which the scan flags). Set by environment variable,
per call:

  FAKE_ESPTOOL_VERSION  the version it reports (default 4.13.0)
  FAKE_ESPTOOL_LOG      a file each call appends one line to: "cli <argv>" or "api <call>"
  FAKE_ESPTOOL_REGS     JSON {"0x60004020": value, ...}: what read_mem and read_reg read
                        (0 for an address not named). From 2026-12-30 read_mem prints the
                        line of its --after (FAKE_ESPTOOL_WDT "noline": not the watchdog's)
  FAKE_ESPTOOL_FLASH    a file read_flash copies to its output path
  FAKE_ESPTOOL_FAIL     a command name that fails (exit 2, "A fatal error occurred")
  FAKE_ESPTOOL_CHIP_FLASH  a whole-flash image (2026-11-13, x2_flash_custody verify-row):
                        when set, read_flash <off> <size> <out> writes that slice of it
                        (ALL: the whole), and verify_flash compares each file with it at
                        its offset, printing 4.13.0's lines for each, "Verifying 0x<n> (<n>)
                        bytes @ 0x<off, 8 digits> in flash against <file>..." then "-- verify
                        OK (digest matched)" or "-- verify FAILED (digest mismatch)", and
                        "A fatal error occurred: Verify failed." with exit 2 if any differs.
                        Unset, verify_flash prints OK for every file, as before
  FAKE_ESPTOOL_RC       "<command>=<exit>": that command exits so after its output
  FAKE_ESPTOOL_BLOCK    "<command>=hang" (2026-11-30, x2_hold's call limit): that command
                        prints "Connecting..." (not flushed) and then sleeps 120 s, as esptool
                        did on an X2 whose port took no input; "detect_chip=hang": the API's
                        detect_chip sleeps 120 s; "<command>=writetimeout": it prints
                        4.13.0's lines for that case, read on the X2 on 2026-11-30 ("A serial
                        exception error occurred: Write timeout"), and exits 1
  FAKE_ESPTOOL_STATE    a file holding "rom" or "app" (2026-12-05, wican_rom.py): chip_id
                        answers only in "rom", printing FAKE_ESPTOOL_CHIP's chip line
                        (default "ESP32-C3 (QFN32) (revision v0.4)"); in "app" it gives the
                        writetimeout lines and exit 1, as a running app does. In "rom",
                        --after watchdog_reset prints 4.13.0's watchdog line and writes "app"
                        (unless FAKE_ESPTOOL_WDT is "stays"; "noline": it does not print the
                        line either, 2026-12-29); --after hard_reset prints the RTS line and
                        leaves "rom", as both WiCANs did after --before no_reset (the OBD on
                        2026-12-05, the Pro on 2026-12-29); no_reset prints "Staying in
                        bootloader." Unset, chip_id is as above. From 2026-12-12 (wican_boot.py),
                        with it set, read_flash, write_flash and verify_flash print the chip
                        and MAC lines and write "rom" under --before default_reset (the
                        default); under no_reset in "app" they get no answer (exit 1); and
                        write_flash, with FAKE_ESPTOOL_CHIP_FLASH set, writes each file into
                        that image at its offset (--options and their values skipped)
  FAKE_ESPTOOL_WRITE_LOST  (2026-12-12) with FAKE_ESPTOOL_STATE: write_flash prints its lines
                        but leaves the chip's flash as it was
`run` prints esptool's reset line and exits 0. From 2026-12-13 write_flash and verify_flash
skip every --option and its value in all forms (x2_flash_custody's keep options).
"""
import os

MAIN = r'''
import json, os, shutil, sys
import esptool

COMMANDS = ("version", "chip_id", "read_mem", "read_flash", "write_flash", "verify_flash", "run")
argv = sys.argv[1:]
log = os.environ.get("FAKE_ESPTOOL_LOG")
if log:
    with open(log, "a") as f:
        f.write("cli " + " ".join(argv) + "\n")
cmd, k = None, None
for i, a in enumerate(argv):
    if a in COMMANDS:
        cmd, k = a, i
        break
    if "-" in a and not a.startswith("-") and a.replace("-", "_") in COMMANDS:
        sys.stderr.write("esptool.py: error: argument operation: invalid choice: '%s'\n" % a)
        sys.exit(2)
if cmd is None:
    sys.stderr.write("esptool.py: error: no operation in %r\n" % argv)
    sys.exit(2)
print("esptool.py v%s" % esptool.__version__)
if cmd == "version":
    print(esptool.__version__)
    sys.exit(0)
if os.environ.get("FAKE_ESPTOOL_FAIL") == cmd:
    print("A fatal error occurred: %s failed" % cmd)
    sys.exit(2)
block = dict(s.partition("=")[::2] for s in (os.environ.get("FAKE_ESPTOOL_BLOCK") or "").split(",") if s)
if block.get(cmd) == "hang":
    import time
    print("Connecting...")      # not flushed: under a pipe only PYTHONUNBUFFERED shows it
    time.sleep(120)
    sys.exit(0)
if block.get(cmd) == "writetimeout":
    print("Connecting...")
    print("")
    print("A serial exception error occurred: Write timeout")
    print("Note: This error originates from pySerial. It is likely not a problem with esptool, "
          "but with the hardware connection or drivers.")
    sys.exit(1)
rest = argv[k + 1:]
if cmd in ("write_flash", "verify_flash"):
    # (2026-12-13) the header options and their values are skipped in every form, as
    # x2_flash_custody passes --flash_mode/--flash_freq/--flash_size keep (shared/boards B10)
    i, kept = 0, []
    while i < len(rest):
        if rest[i].startswith("--"):
            i += 2
            continue
        kept.append(rest[i])
        i += 1
    rest = kept
state_file = os.environ.get("FAKE_ESPTOOL_STATE")
if state_file and cmd == "chip_id":
    state = open(state_file).read().strip()
    after = argv[argv.index("--after") + 1] if "--after" in argv else "hard_reset"
    if state != "rom":          # the app runs: it takes no input on the port
        print("Connecting...")
        print("")
        print("A serial exception error occurred: Write timeout")
        print("Note: This error originates from pySerial. It is likely not a problem with esptool, "
              "but with the hardware connection or drivers.")
        sys.exit(1)
    print("Chip is %s" % os.environ.get("FAKE_ESPTOOL_CHIP", "ESP32-C3 (QFN32) (revision v0.4)"))
    print("MAC: 00:00:5e:00:53:01")
    if after == "watchdog_reset":
        wdt = os.environ.get("FAKE_ESPTOOL_WDT")
        if wdt != "noline":
            print("Hard resetting with a watchdog...")
        if wdt not in ("stays", "noline"):
            with open(state_file, "w") as f:
                f.write("app")
    elif after == "hard_reset":
        print("Hard resetting via RTS pin...")   # still in the ROM loader after it (both WiCANs, FAKE_ESPTOOL_STATE)
    else:
        print("Staying in bootloader.")
    sys.exit(0)
if state_file and cmd in ("read_flash", "write_flash", "verify_flash"):
    # the WiCAN over USB (2026-12-12, wican_boot.py): default_reset takes it into its ROM loader,
    # and the call connects; no_reset on a running app gets no answer
    before = argv[argv.index("--before") + 1] if "--before" in argv else "default_reset"
    if before == "default_reset":
        with open(state_file, "w") as f:
            f.write("rom")
    elif open(state_file).read().strip() != "rom":
        print("Connecting...")
        print("")
        print("A serial exception error occurred: Write timeout")
        sys.exit(1)
    print("Chip is %s" % os.environ.get("FAKE_ESPTOOL_CHIP", "ESP32-C3 (QFN32) (revision v0.4)"))
    print("MAC: 00:00:5e:00:53:01")
regs ={int(a, 16): v for a, v in json.loads(os.environ.get("FAKE_ESPTOOL_REGS") or "{}").items()}
chip = open(os.environ["FAKE_ESPTOOL_CHIP_FLASH"], "rb").read() if os.environ.get("FAKE_ESPTOOL_CHIP_FLASH") else None
if state_file and cmd == "write_flash" and chip is not None:
    # with FAKE_ESPTOOL_STATE set, a write changes the chip's flash (unless FAKE_ESPTOOL_WRITE_LOST)
    i, pairs = 0, []
    while i < len(rest):
        if rest[i].startswith("--"):
            i += 2
            continue
        pairs.append((int(rest[i], 0), rest[i + 1]))
        i += 2
    img = bytearray(chip)
    for off, p in pairs:
        data = open(p, "rb").read()
        if not os.environ.get("FAKE_ESPTOOL_WRITE_LOST"):
            img[off:off + len(data)] = data
        print("Wrote %d bytes at 0x%08x" % (len(data), off))
        print("Hash of data verified.")
    with open(os.environ["FAKE_ESPTOOL_CHIP_FLASH"], "wb") as f:
        f.write(bytes(img))
    for spec in (os.environ.get("FAKE_ESPTOOL_RC") or "").split(","):
        if spec.partition("=")[0] == cmd:
            sys.exit(int(spec.partition("=")[2]))
    sys.exit(0)
if cmd == "chip_id":
    print("Chip is ESP32-S3 (QFN56) (revision v0.2)")
    print("MAC: 00:00:5e:00:53:01")
elif cmd == "read_mem":
    a = int(rest[0], 16)
    print("0x%08x = 0x%08x" % (a, regs.get(a, 0)))
    after = argv[argv.index("--after") + 1] if "--after" in argv else "hard_reset"
    if after == "watchdog_reset":
        if os.environ.get("FAKE_ESPTOOL_WDT") != "noline":
            print("Hard resetting with a watchdog...")
    elif after == "hard_reset":
        print("Hard resetting via RTS pin...")
    else:
        print("Staying in bootloader.")
elif cmd == "read_flash" and chip is not None:
    off = int(rest[0], 0)
    data = chip[off:] if rest[1] == "ALL" else chip[off:off + int(rest[1], 0)]
    with open(rest[2], "wb") as f:
        f.write(data)
    print("Read %d bytes" % len(data))
elif cmd == "read_flash":
    shutil.copyfile(os.environ["FAKE_ESPTOOL_FLASH"], rest[2])
    print("Read %d bytes" % os.path.getsize(rest[2]))
elif cmd == "write_flash":
    for p in rest[1::2]:
        print("Wrote %s" % p)
        print("Hash of data verified.")
elif cmd == "verify_flash" and chip is not None:
    differ = False
    for off, p in zip(rest[0::2], rest[1::2]):
        data = open(p, "rb").read()
        off = int(off, 0)
        print("Verifying 0x%x (%d) bytes @ 0x%08x in flash against %s..." % (len(data), len(data), off, p))
        same = chip[off:off + len(data)] == data
        differ = differ or not same
        print("-- verify OK (digest matched)" if same else "-- verify FAILED (digest mismatch)")
    if differ:
        print("")
        print("A fatal error occurred: Verify failed.")
        sys.exit(2)
elif cmd == "verify_flash":
    for p in rest[1::2]:
        print("Verifying %s" % p)
        print("-- verify OK (digest matched)")
elif cmd == "run":
    print("Hard resetting via RTS pin...")
for spec in (os.environ.get("FAKE_ESPTOOL_RC") or "").split(","):
    if spec.partition("=")[0] == cmd:
        sys.exit(int(spec.partition("=")[2]))
'''

INIT = r'''
import os
__version__ = os.environ.get("FAKE_ESPTOOL_VERSION", "4.13.0")
'''

CMDS = r'''
import json, os


def _log(s):
    log = os.environ.get("FAKE_ESPTOOL_LOG")
    if log:
        with open(log, "a") as f:
            f.write("api " + s + "\n")


class _Port:
    def close(self):
        _log("close")


class _Esp:
    def __init__(self):
        self.regs = {int(a, 16): v for a, v in
                     json.loads(os.environ.get("FAKE_ESPTOOL_REGS") or "{}").items()}
        self._port = _Port()

    def run_stub(self):
        _log("run_stub")
        return self

    def read_reg(self, addr):
        return self.regs.get(addr, 0)

    def write_reg(self, addr, value, mask=0xFFFFFFFF):
        _log("write_reg 0x%08x 0x%x 0x%x" % (addr, value, mask))
        self.regs[addr] = (self.regs.get(addr, 0) & ~mask) | (value & mask)


def detect_chip(port, baud, before):
    import sys
    _log("detect_chip %s %s %s python=%s" % (port, baud, before, sys.executable))
    if "detect_chip=hang" in (os.environ.get("FAKE_ESPTOOL_BLOCK") or "").split(","):
        import time
        time.sleep(120)
    return _Esp()
'''


def make(root):
    """Writes root/esptool/ and returns {"PYTHONPATH": root, then this process's
    PYTHONPATH}, to add to a run's environment (with any FAKE_ESPTOOL_* settings). root
    comes first, so this esptool is the one found; what follows keeps the pinned core's
    shared/bench importable for gi_serial (2026-11-12)."""
    pkg = os.path.join(root, "esptool")
    os.makedirs(pkg, exist_ok=True)
    for name, text in (("__init__.py", INIT), ("__main__.py", MAIN), ("cmds.py", CMDS)):
        with open(os.path.join(pkg, name), "w", encoding="utf-8", newline="\n") as f:
            f.write(text.lstrip("\n"))
    rest = os.environ.get("PYTHONPATH")
    return {"PYTHONPATH": root + (os.pathsep + rest if rest else "")}
