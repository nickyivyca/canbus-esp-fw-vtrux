"""A stand-in for esptool.py, for the runner's own tests. No hardware.

Every call is appended to $FAKE_ESPTOOL_LOG as one line of argv. The board
is the file $FAKE_BOARD: a successful write_flash copies the LAST file
written at an offset other than 0 into it, so an identify hook that reads
$FAKE_BOARD sees the image just flashed; a write of the bootloader alone
(0x0) leaves it as it was, as the app in flash is. Each file written is also kept, as the flash holds it, in
$FAKE_BOARD.flash/<offset in hex>.bin ("0.bin" for 0x0).

read_flash <offset> <size> <file> writes <size> bytes of that flash image
from <offset> into <file>: the bytes $FAKE_BOARD.flash/<offset>.bin holds,
then 0xff where it holds none (erased flash), and prints "Read <size> bytes
at 0x...", as esptool v4 does. It takes no options.

write_flash takes --flash_mode, --flash_freq and --flash_size, each
defaulting to $ESPTOOL_FM, $ESPTOOL_FF and $ESPTOOL_FS or "keep", as esptool
v4 does. Unless all three are "keep", it changes the header of the file at
offset 0 (its byte 2, made up; esptool sets bytes 2 and 3) and prints
"Flash params set to 0x....", as esptool v4 does. Any other option is
refused, exit 2.

$FAKE_ESPTOOL_FORM, the esptool it stands in for:
  v4 (default) esptool v4, ESP-IDF v5.4.x's: only the underscore command
               names (chip_id, write_flash); a dashed one (chip-id,
               write-flash) is refused as argparse refuses it, on stderr,
               exit 2. chip_id prints "Chip is ..." after a preamble.
  v5           esptool v5: both names. An underscore name first prints
               deprecation warnings on STDOUT, as v5.0.2 does (the
               gen-inhibit tester on NICKY-XPS, 2026-11-11, help only; the
               wording here is made up, the place is not), then the
               output; chip_id prints "Chip type: ...".
$FAKE_ESPTOOL_MODE:
  ok           everything succeeds
  chipid-fail  every chip_id fails (auto-reset broken)
  write-fail   write_flash fails without "Hash of data verified"
  after-fail   chip_id fails once any write_flash has happened
  params-ignored  write_flash changes the offset-0 header even when all
               three header options are "keep"
  read-fail    every read_flash fails
  boot-stuck   write_flash at offset 0 reports "Hash of data verified" but
               leaves the flash at offset 0 as it was (a write that does
               not take)
$FAKE_ESPTOOL_CHIP / $FAKE_ESPTOOL_MAC: what chip_id reports (default
ESP32-S3, 02:00:00:00:00:01).
"""

import os
import sys

argv = sys.argv[1:]
form = os.environ.get("FAKE_ESPTOOL_FORM", "v4")
mode = os.environ.get("FAKE_ESPTOOL_MODE", "ok")
log = os.environ["FAKE_ESPTOOL_LOG"]
board = os.environ["FAKE_BOARD"]
with open(log, "a") as f:
    f.write(" ".join(argv) + "\n")
wrote = os.path.exists(board + ".written")
chip = os.environ.get("FAKE_ESPTOOL_CHIP", "ESP32-S3")
mac = os.environ.get("FAKE_ESPTOOL_MAC", "02:00:00:00:00:01")

COMMANDS = ("chip_id", "write_flash", "read_flash")
if form not in ("v4", "v5"):
    print("fake esptool: unknown FAKE_ESPTOOL_FORM %r" % form)
    sys.exit(1)
cmd = None
for a in argv:
    if a in COMMANDS:
        cmd = a
        break
    if a.replace("-", "_") in COMMANDS and "-" in a:
        if form == "v4":
            sys.stderr.write(
                "usage: esptool [-h] ...\nesptool: error: argument operation: "
                "invalid choice: '%s' (choose from 'chip_id', 'write_flash', "
                "'read_flash', "
                "...)\n" % a)
            sys.exit(2)
        cmd = a.replace("-", "_")
        break
if cmd is None:
    print("fake esptool: unknown command %r" % argv)
    sys.exit(1)
if form == "v5" and cmd in argv:
    print("Warning: Deprecated: esptool.py is deprecated (made-up wording)")
    print("Warning: Deprecated: Command '%s' is deprecated. Use '%s' instead."
          % (cmd, cmd.replace("_", "-")))
if form == "v4":
    print("esptool.py v4.13.0")
    print("Serial port %s" % (argv[argv.index("--port") + 1]
                              if "--port" in argv else "?"))
    print("Connecting...")

if cmd == "chip_id":
    if mode == "chipid-fail" or (mode == "after-fail" and wrote):
        print("A fatal error occurred: Failed to connect")
        sys.exit(2)
    if form == "v4":
        print("Detecting chip type... %s" % chip)
        print("Chip is %s (QFN56) (revision v0.2)" % chip)
        print("Features: WiFi, BLE")
        print("Crystal is 40MHz")
        print("MAC: %s" % mac)
    else:
        print("Chip type:          %s (QFN56) (revision v0.2)" % chip)
        print("MAC:                %s" % mac)
    sys.exit(0)

if cmd == "write_flash":
    if mode == "write-fail":
        print("A fatal error occurred: write failed")
        sys.exit(2)
    i = [n for n, a in enumerate(argv)
         if a.replace("-", "_") == "write_flash"][0] + 1
    rest = argv[i:]
    # write_flash's header options, as esptool v4 takes them: default
    # ESPTOOL_FM / ESPTOOL_FF / ESPTOOL_FS, else "keep"
    opts = {"flash_mode": os.environ.get("ESPTOOL_FM", "keep"),
            "flash_freq": os.environ.get("ESPTOOL_FF", "keep"),
            "flash_size": os.environ.get("ESPTOOL_FS", "keep")}
    pairs = []
    while rest:
        a = rest.pop(0)
        if a.startswith("--"):
            k = a[2:].replace("-", "_")
            if k not in opts or not rest:
                sys.stderr.write("esptool write_flash: error: unrecognized "
                                 "arguments: %s\n" % a)
                sys.exit(2)
            opts[k] = rest.pop(0)
        else:
            pairs.append(a)
    if len(pairs) % 2:
        sys.stderr.write("esptool write_flash: error: odd address/file list\n")
        sys.exit(2)
    flash_dir = board + ".flash"
    if not os.path.isdir(flash_dir):
        os.makedirs(flash_dir)
    for off, p in zip(pairs[0::2], pairs[1::2]):
        with open(p, "rb") as src:
            data = bytearray(src.read())
        # esptool v4 rewrites the header's flash settings of the file at the
        # bootloader's offset (0x0 on the ESP32-S3 and -C3) unless all three
        # are "keep"; mode params-ignored does so even then
        if int(off, 0) == 0 and len(data) >= 4 and (
                mode == "params-ignored" or
                set(opts.values()) != {"keep"}):
            data[2] = (data[2] + 1) & 0xFF
            print("Flash params set to 0x%02x%02x" % (data[2], data[3]))
        print("Wrote %s" % p)
        print("Hash of data verified.")
        if mode == "boot-stuck" and int(off, 0) == 0:
            continue
        with open(os.path.join(flash_dir, "%x.bin" % int(off, 0)), "wb") as f:
            f.write(bytes(data))
    apps = [p for off, p in zip(pairs[0::2], pairs[1::2]) if int(off, 0) != 0]
    if apps:
        # a write of the bootloader alone (the bootloader check's) leaves
        # the app, and so what an identify reads, as it was
        with open(apps[-1], "rb") as src, open(board, "wb") as dst:
            dst.write(src.read())
    open(board + ".written", "w").close()
    sys.exit(0)

if cmd == "read_flash":
    if mode == "read-fail":
        print("A fatal error occurred: read failed")
        sys.exit(2)
    i = argv.index(cmd) + 1
    rest = argv[i:]
    if len(rest) != 3 or any(a.startswith("-") for a in rest):
        sys.stderr.write("esptool read_flash: error: expected address size "
                         "filename, got %r\n" % rest)
        sys.exit(2)
    off, size, out = int(rest[0], 0), int(rest[1], 0), rest[2]
    held = b""
    path = os.path.join(board + ".flash", "%x.bin" % off)
    if os.path.exists(path):
        with open(path, "rb") as f:
            held = f.read()
    data = (held + b"\xff" * size)[:size]
    with open(out, "wb") as f:
        f.write(data)
    print("Read %d bytes at 0x%08x in 0.1 seconds" % (size, off))
    sys.exit(0)
