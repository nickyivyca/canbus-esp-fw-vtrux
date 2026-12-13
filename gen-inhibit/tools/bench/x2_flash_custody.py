"""Custody of the X2's flash around the jammer: dump, flash jammer, restore.

Gen-inhibit tester, 2026-10-08. The interposer's image on the X2 cannot be
rebuilt (its spec 8.2: two clean builds give different ELFs) and no copy of
the 7f197bfd binary survives, so the board is returned by writing back a
full read-back of its flash, never from a rebuild or from .pio.

  dump           esptool read_flash of the whole chip, TWICE; the two sha256
                 must match. Then the dump's own partition table and otadata
                 are parsed, every app partition is sliced out (next to the
                 dump, deleted at once) and its ELF sha256 read with
                 build_lookup.elf_sha256_of_bin. PASS needs a slot carrying
                 --expect-elf, which is required (see below).
  flash-jammer   takes exactly one of --dump-record and --no-dump. With
                 --dump-record it refuses unless that record is PASS and the dump
                 file still has the recorded sha256. --no-dump flashes with no
                 dump: since 2026-11-13 a whole-flash dump is made only when the
                 holder chooses to put the found image back (shared/bench SPEC
                 section 8; gen-inhibit reviewer), and the record then has
                 no_dump true and dump_record None. Then it writes one jammer build,
                 named by exactly one of:
                   --build <md5>   the PlatformIO jammer: one builds/<md5>/ row of
                                   x2_jammer/builds/manifest.json; writes the
                                   X2's bootloader (X2_BOOT) at 0x0 in place of
                                   the row's, then the row's partition table,
                                   otadata and app, with the keep options, after
                                   checking the app's md5 and ELF sha256 against
                                   that row (as --row, 2026-12-13);
                   --row <16 hex> --variant <v> [--dev-builder <who>]
                                   the ESP-IDF port in shared/x2_test_images: the
                                   one row of x2_test_images/jammer/manifest.jsonl
                                   whose folder is builds/<16 hex> (see below).
  restore        write_flash 0x0 <dump>, then verify_flash 0x0 <dump>.
  check-dump     no board: re-checks a saved dump against its record (size and
                 sha256), then repeats dump's analysis on it. The dry run that
                 proves the ELF-hash path works before the board is touched.
  check-row      no board, no dump: flash-jammer --row's checks on a row
                 (--row, --variant, --dev-builder as there), nothing written;
                 PASS or REFUSED with the reason (2026-11-13).
  read-otadata   board, no dump: esptool read_flash of the otadata partition only, at the
                 offset and size the row's own partition table gives (--row, --variant,
                 --dev-builder as check-row), kept beside the record (it holds no
                 credentials); decodes both entries (ota_seq, state, crc) and the app they
                 select as ESP-IDF's bootloader does. PASS when that is the row's app
                 offset; OTHER-SLOT otherwise (gen-inhibit reviewer, 2026-11-13: T10's
                 verify_flash found the board's otadata differing from ota_data_initial.bin).
  verify-row     board, no dump: x2_test_images SPEC T10's identity for a row's build, the
                 banner's elf= not naming it (gen-inhibit reviewer, ruling (a) and its merge
                 reply, 2026-11-13). --row, --variant, --dev-builder as check-row. In order:
                   1. one esptool verify_flash of every file of the row at its offset, but at
                      0x0 the X2's bootloader in place of the row's (T10 as amended
                      2026-12-12; X2_BOOT, as flash-jammer --row; the keep options), the
                      whole output kept beside the record (x2_verify_<row>_<stamp>.log);
                      every file must have a result line, and every file but the one at the
                      row's otadata partition must verify OK. The otadata file is not judged
                      here: the app marks its slot VALID, so the board's otadata differs from
                      ota_data_initial.bin after the first boot;
                   2. read-otadata (above), which must PASS: the board boots the row's app;
                   3. esptool run, always and last: a failed verify_flash leaves the chip in
                      esptool's stub, not running its app (2026-11-13, 18:30).
                 PASS when 1 and 2 pass and run exits 0; FAIL when a judged file differs or
                 otadata selects another slot (the board holds another build); ERROR when it
                 could not tell (a file with no result line, esptool's exit not matching its
                 lines, the otadata read failed) or run failed.

BUILD_LOOKUP COMES FROM THE INTERPOSER'S CLONE (2026-10-08). The SeaDrive copy
in projects/vtrux/tools/interposer/ is retired; $INTERPOSER_CODE must point at
a clone's charge-interposer/ (tools-reference.md, "Settings the interposer
harness reads"). Unset or wrong is an error, never a fallback. Two names are
used from it: elf_sha256_of_bin and APP_DESC_MAGIC
(firmware/esp-development.md, "Cross-project dependency").

THE DUMP IS SENSITIVE. It holds the whole flash, NVS included. Nothing here
prints, hexdumps or quotes its contents: only its path, size and sha256 are
recorded. Records go to runs/x2_flash_custody_<sub>_<stamp>.json.

esptool (gen-inhibit reviewer, 2026-11-11; gi_esptool.py): the argv in GI_ESPTOOL_ARGV,
[<python>, "-m", "esptool"] from settings.esptool.argv, at the pinned version, read
before the board is touched; unset, another form or another version refuses (exit 1, a
record with verdict REFUSED, nothing run). dump, flash-jammer and restore records hold
esptool_argv and esptool_version; check-dump runs no esptool and records None for both.
Command names are the underscore ones (read_flash, write_flash, verify_flash).

The port (DEVICES-SPEC S1; gen-inhibit reviewer, 2026-11-12; gi_serial.py): the X2 is
named by its USB IDs in GI_X2_DEVICE and resolved to its /dev/serial/by-id/ path through
the core's serial_dev, after esptool's check and before the board is touched. No device,
or not exactly one, refuses like esptool (exit 1, verdict REFUSED, nothing run). dump,
flash-jammer and restore records hold the port and serial_device, what was matched (S3);
check-dump opens no port and records None for both. Linux only.

--expect-elf has no default (gen-inhibit reviewer, 2026-11-12). It was 7f197bfd, the
interposer image the X2 held when this tool was written; since images are loaded at a
run's start the X2 holds whatever the last run loaded, and shared/bench SPEC section 8
lets the android and can-tools hand-take roles run this tool on whatever image they find.
So dump and check-dump take the ELF sha256 prefix the caller read off the wire (0x7F7)
or pinned: 8 to 64 hex digits, matched in lower case. Missing, shorter, longer or not
hex refuses (exit 1, verdict REFUSED, nothing run, no esptool or port touched); the
record keeps expect_elf. flash-jammer and restore do not read it.

flash-jammer --row (gen-inhibit reviewer's jammer-idf merge reply, 2026-11-13; x2_test_images
SPEC T6, T7, T9). The ported jammer's builds are in gi_paths.x2_test_images("jammer"), written
only by shared/x2_test_images/tools/archive.py: manifest.jsonl, one JSON row per build, and
builds/<app sha256, first 16 hex digits>/. --row names that folder; --variant, required, is the
variant the caller means to flash (jammer, stop_a_only, stop_b_only). Before anything is
written, each of these must hold, or the record is REFUSED with the reason and esptool never
writes:
  - --row is 16 lower-case hex digits, and exactly one row has folder builds/<row>;
  - the row is schema 1, image "jammer", and its variant is --variant;
  - the row's app_sha256 starts with --row;
  - every file of the row is a bare name in that folder with the row's size, sha256 and md5,
    at a distinct offset, the offsets including 0x0, 0x8000 and the row's app_offset;
  - the file at app_offset has the row's app_sha256, and the ELF sha256 in its app descriptor
    (build_lookup) is the row's app_elf_sha256 and image_hash;
  - the project_name in its app descriptor is the row's project_name and holds
    NOT_FOR_VEHICLE (the variant is judged from the image, gen-inhibit reviewer, 2026-11-12);
  - a row with pinnable not true is a dev build, "for its builder's own bench work only"
    (T7): it needs --dev-builder equal to the row's builder. A pinnable row needs none.
Then every file of the row is written at its offset, in offset order, in one write_flash, but at
0x0 the X2's bootloader in place of the row's (shared/boards B8, B10; x2_test_images T11, 2026-12-13):
X2_BOOT pins it (tag 2026.12.13, its commit, size and sha256), it is read from git's objects at
that commit and must match the pin, or the record is REFUSED before esptool. The write passes
--flash_mode keep --flash_freq keep --flash_size keep, so the header is not changed. The row's own
0x0 file is still checked as above, never written; the record's jammer.bootloader names both. The
record keeps the row's folder, variant, project_name, image hash, code hash, shared commit and
tag, pinnable, builder and the --dev-builder given. --build and --row exclude each other, one
is required, and --variant and --dev-builder are refused without --row: REFUSED in main,
before esptool or the port.

After `dump` and after `restore`, identify the board from the wire with
interposer-firmware/bench_identify_board.py; this script does not, because
esptool and the CAN witness are separate steps and each is recorded.

  python3.13 gen-inhibit/tools/bench/x2_flash_custody.py dump --expect-elf <8+ hex digits>
  python3.13 ... check-dump --dump-record runs/x2_flash_custody_dump_<stamp>.json --expect-elf <same>
  python3.13 ... flash-jammer --dump-record runs/x2_flash_custody_dump_<stamp>.json --build <md5>
  python3.13 ... check-row --row <16 hex> --variant jammer [--dev-builder "<builder>"]
  python3.13 ... flash-jammer --dump-record <same> --row <16 hex> --variant jammer [--dev-builder "<builder>"]
  python3.13 ... flash-jammer --no-dump --row <16 hex> --variant jammer [--dev-builder "<builder>"]
  python3.13 ... restore --dump-record runs/x2_flash_custody_dump_<stamp>.json
  python3.13 ... read-otadata --row <16 hex> --variant jammer [--dev-builder "<builder>"]
  python3.13 ... verify-row --row <16 hex> --variant jammer [--dev-builder "<builder>"]
  python3.13 ... flash-pin --no-dump --image x2_app|x2_slcan --pin-dir <x2_pin_dir>
  python3.13 ... verify-pin --image x2_app|x2_slcan --pin-dir <x2_pin_dir>

THE PINNED X2 IMAGES ON THE X2'S BOOTLOADER (2026-12-13; the gen-inhibit reviewer's bootloader
item 4: shared/boards B8, x2_test_images T10, T11 "each image runs on it"). gen-inhibit's pinned
X2 images, x2_app and x2_slcan of gen-inhibit/tools/x2_pin.json, carry the PlatformIO build's own
bootloader at 0x0. These two subcommands put them on the X2 board's bootloader before the shared
flasher does so in every run:
  flash-pin      board, no dump (--no-dump is required: the found image is not put back,
                 shared/bench SPEC section 8). The image's files as the pinned shared/tools'
                 vtrux_pins.images.load checks them in --pin-dir (each file's size, sha256 and
                 md5, the app's image hash and code hash), and one write_flash with KEEP of the
                 X2's bootloader (X2_BOOT) at 0x0 and every pinned file at another offset. The
                 pin's 0x0 file is never written. FLASHED or FAIL; REFUSED before esptool when
                 the pin does not load or has no file at 0x0, 0x8000 or the app.
  verify-pin     board, no dump. T10's identity for the pinned image on the X2's bootloader:
                 one verify_flash with KEEP of the same files (X2_BOOT at 0x0), the whole output
                 kept beside the record as x2_verify_<image>_<stamp>.log, then esptool run,
                 always and last. Every file must have a result line, and every file but the
                 one at the pin's otadata partition must verify OK (as verify-row: that file is
                 recorded, not judged). PASS when they do and run exits 0; FAIL when a judged
                 file differs; ERROR when it could not tell or run failed.
Both records keep the pin id, the pin file's sha256, the image's name, identity, image hash and
code hash, its files, and bootloader (as flash-jammer --row's: board, tag, commit, sha256, file,
the pin's 0x0 file and row_file_used false). Neither reads the app's identity off the running
board: bench/x2_boot_check.py does that with the suite's own identify.
"""
import argparse
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import time
import zlib
import gi_paths  # noqa: E402  SeaDrive paths (goal-20 move, 2026-10-22)
import gi_esptool as GE  # noqa: E402  esptool from the settings, pinned (2026-11-11)
import gi_serial as GS  # noqa: E402  the X2's port by its USB IDs (DEVICES-SPEC S1, 2026-11-12)

HERE = os.path.dirname(os.path.abspath(__file__))
# GI_RUNS_DIR: the chain runner points a check's records at its own folder (2026-10-18).
RUNS = os.environ.get("GI_RUNS_DIR") or gi_paths.runs()
BACKUPS = gi_paths.data_dir("board-backups")
JAMMER = gi_paths.data_dir("x2_jammer")
X2IMG = gi_paths.x2_test_images("jammer")   # the ESP-IDF port's builds (--row, 2026-11-13)
ESPTOOL_SUBS = ("dump", "flash-jammer", "restore", "read-otadata", "verify-row",
                "flash-pin", "verify-pin")   # the subcommands that run esptool
PIN_SUBS = ("flash-pin", "verify-pin")       # the pinned X2 images (--image, --pin-dir)
X2_PIN_FILE = os.path.join(os.path.dirname(HERE), "x2_pin.json")   # the committed pin; never a setting
PIN_IMAGES = ("x2_app", "x2_slcan")
_ET = {}    # {"argv", "version"}, checked in main before a board subcommand runs


def _load_build_lookup():
    code = os.environ.get("INTERPOSER_CODE", "").strip()
    if not code:
        raise SystemExit("INTERPOSER_CODE is not set: point it at a clone's "
                         "charge-interposer/ (tools-reference.md)")
    path = os.path.join(code, "build_lookup.py")
    if not os.path.isfile(path):
        raise SystemExit("INTERPOSER_CODE=%r has no build_lookup.py" % code)
    import importlib.util
    spec = importlib.util.spec_from_file_location("build_lookup", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for name in ("elf_sha256_of_bin", "APP_DESC_MAGIC"):
        if not hasattr(mod, name):
            raise SystemExit("%s has no %s" % (path, name))
    return mod, os.path.abspath(path)


bl, BUILD_LOOKUP = _load_build_lookup()

PT_AT = 0x8000


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def esptool(port, *args, log=None):
    """Run esptool; returns (rc, tail of its output). Never given dump bytes. log: a file the
    whole output is written to, after a line naming the version (verify-row's per-file lines,
    more than the tail keeps)."""
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if not _ET.get("argv"):
        raise GE.Refused("esptool was not checked before this call (main checks it)")
    cmd = _ET["argv"] + ["--chip", GE.CHIP, "--port", port, "--baud", "921600"] + list(args)
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=env)
    # esptool's progress bar is non-ASCII; printing it on cp1252 crashed the
    # 2026-10-08 00:49 flash-jammer run after a successful write.
    out = [x.encode("ascii", "replace").decode("ascii") for x in (p.stdout + p.stderr).splitlines()]
    if log:
        with open(log, "w", encoding="ascii", newline="\n") as fh:
            fh.write("esptool version: %s (pinned %s), exit %d\n" % (_ET.get("version"), GE.PINNED, p.returncode))
            fh.write("\n".join(out) + "\n")
    keep = [x for x in out if not x.startswith("Warning: DEPRECATED")][-12:]
    return p.returncode, keep


def partitions(img):
    """Partition table entries from a flash image: (type, subtype, off, size, label)."""
    out = []
    for k in range(0, 0xC00, 32):
        e = img[PT_AT + k:PT_AT + k + 32]
        if e[:2] != b"\xaa\x50":
            break
        typ, sub, off, size = struct.unpack_from("<BBII", e, 2)
        label = e[12:28].split(b"\0")[0].decode("ascii", "replace")
        out.append((typ, sub, off, size, label))
    return out


OTA_STATES = {0: "NEW", 1: "PENDING_VERIFY", 2: "VALID", 3: "INVALID", 4: "ABORTED",
              0xFFFFFFFF: "UNDEFINED"}   # esp_ota_img_states_t


def otadata_entries(blob):
    """Both entries of an otadata partition's bytes (esp_ota_select_entry_t at 0 and 0x1000:
    uint32 ota_seq, uint8 seq_label[20], uint32 ota_state, uint32 crc over ota_seq). An entry is
    valid when ota_seq is not 0xFFFFFFFF and its crc matches."""
    out = []
    for k in range(2):
        e = blob[k * 0x1000:k * 0x1000 + 32]
        if len(e) < 32:
            out.append({"entry": k, "valid": False, "why": "short: %d bytes" % len(e)})
            continue
        seq, state, crc = (struct.unpack_from("<I", e, at)[0] for at in (0, 24, 28))
        crc_ok = zlib.crc32(e[0:4], 0xFFFFFFFF) == crc
        out.append({"entry": k, "ota_seq": seq, "ota_state": state,
                    "state_name": OTA_STATES.get(state, "unknown"), "crc": "0x%08x" % crc,
                    "crc_ok": crc_ok, "valid": seq != 0xFFFFFFFF and crc_ok,
                    "seq_label_hex": e[4:24].hex()})
    return out


def boot_slot(img, parts):
    """Which OTA slot otadata selects, or a reason it cannot be told."""
    ota = [p for p in parts if p[0] == 1 and p[1] == 0]
    slots = sorted((p for p in parts if p[0] == 0 and 0x10 <= p[1] <= 0x1F),
                   key=lambda p: p[1])
    if not ota or not slots:
        return None, "no otadata or no OTA slots"
    base = ota[0][2]
    seqs = [e["ota_seq"] for e in otadata_entries(img[base:base + 0x2000]) if e["valid"]]
    if not seqs:
        return None, "otadata empty or no valid entry (boots factory or ota_0)"
    return slots[(max(seqs) - 1) % len(slots)][4], "otadata seq %d" % max(seqs)


def otadata_select(blob, parts):
    """The app partition an otadata partition's bytes select under parts (the row's table), as
    ESP-IDF's bootloader picks it: the valid entry with the highest ota_seq selects OTA slot
    (ota_seq - 1) mod the number of OTA slots; with no valid entry, the factory app if the table
    has one, else the first OTA slot. -> {entries, selected {label, offset}, selected_offset,
    by, selecting_state}. The bootloader's rollback skip (INVALID, ABORTED) is not modelled:
    the selecting entry's state is returned for the caller to judge."""
    ents = otadata_entries(blob)
    slots = sorted((p for p in parts if p[0] == 0 and 0x10 <= p[1] <= 0x1F), key=lambda p: p[1])
    factory = [p for p in parts if p[0] == 0 and p[1] == 0]
    valid = [e for e in ents if e["valid"]]
    state = None
    if valid and slots:
        top = max(valid, key=lambda e: e["ota_seq"])
        p = slots[(top["ota_seq"] - 1) % len(slots)]
        state = top["ota_state"]
        by = "entry %d, ota_seq %d (state %s): OTA slot %d of %d" % (
            top["entry"], top["ota_seq"], top["state_name"], (top["ota_seq"] - 1) % len(slots), len(slots))
    elif factory:
        p, by = factory[0], "no valid entry: the factory app"
    elif slots:
        p, by = slots[0], "no valid entry and no factory app: the first OTA slot"
    else:
        return {"entries": ents, "selected": None, "selected_offset": None, "by": "no app partition",
                "selecting_state": None}
    return {"entries": ents, "selected": {"label": p[4], "offset": "0x%x" % p[2]}, "selected_offset": p[2],
            "by": by, "selecting_state": state}


def app_hashes(img, parts, workdir):
    """ELF sha256 of every app partition in a flash image, by label.

    Each slice is written to workdir, hashed with build_lookup's reader, and
    deleted at once; nothing of the image is kept or printed.
    """
    apps = {}
    for t, _s, o, z, l in parts:
        if t != 0:
            continue
        sp = os.path.join(workdir, ".slice_tmp_%s.bin" % l)
        with open(sp, "wb") as fh:
            fh.write(img[o:o + z])
        try:
            apps[l] = bl.elf_sha256_of_bin(sp)
        finally:
            os.remove(sp)
    return apps


def write_rec(sub, rec):
    """runs/x2_flash_custody_<sub>_<when>.json, or with _2, _3, ... before .json when a record
    of that second exists (2026-11-13: two check-row calls in one second crashed on the second
    record, its check already done). Never overwrites."""
    os.makedirs(RUNS, exist_ok=True)
    base = os.path.join(RUNS, "x2_flash_custody_%s_%s" % (sub, rec["when"]))
    n = 1
    while True:
        path = base + (".json" if n == 1 else "_%d.json" % n)
        try:
            with open(path, "x", encoding="ascii", errors="replace") as fh:
                json.dump(rec, fh, indent=1)
            break
        except FileExistsError:
            n += 1
    print("wrote", path)
    return path


def sub_dump(a, rec):
    stamp = rec["when"]
    paths = [os.path.join(BACKUPS, "canx2_s3_full_%s_%s.bin" % (stamp, s))
             for s in ("a", "b")]
    rec["reads"] = []
    for p in paths:
        if os.path.exists(p):
            raise SystemExit("refusing to overwrite %s" % p)
        rc, tail = esptool(a.port, "read_flash", "0", "ALL", p)
        size = os.path.getsize(p) if os.path.exists(p) else None
        # relative to the data folder, which is what dump_path() reads it against
        # (2026-10-23: relative to HERE, the repo's bench/, it no longer resolved)
        rec["reads"].append({"path": os.path.relpath(p, gi_paths.data_dir()).replace("\\", "/"),
                             "rc": rc, "size": size,
                             "sha256": sha256_file(p) if size else None,
                             "esptool_tail": tail})
        print("read %s rc %d size %s" % (os.path.basename(p), rc, size))
        if rc != 0:
            rec["verdict"] = "FAIL"
            rec["why"] = "read_flash failed"
            return
    r0, r1 = rec["reads"]
    rec["reads_match"] = r0["sha256"] == r1["sha256"] and r0["size"] == r1["size"]
    if not rec["reads_match"]:
        rec["verdict"] = "FAIL"
        rec["why"] = "the two reads differ"
        return
    os.remove(paths[1])  # identical; keep one copy
    rec["reads"][1]["deleted_identical_copy"] = True
    rec["dump"] = r0["path"]
    rec["dump_sha256"] = r0["sha256"]
    rec["dump_size"] = r0["size"]
    analyse(paths[0], a.expect_elf, rec)


def analyse(dump_path, expect_elf, rec):
    """Partition table, boot slot and app ELF hashes of a dump; sets verdict."""
    with open(dump_path, "rb") as fh:
        img = fh.read()
    parts = partitions(img)
    rec["partitions"] = [{"type": t, "subtype": s, "offset": hex(o),
                          "size": hex(z), "label": l} for t, s, o, z, l in parts]
    slot, why = boot_slot(img, parts)
    rec["boot_slot"], rec["boot_slot_why"] = slot, why
    # slices go next to the dump (board-backups/ for a real one), deleted at once
    apps = app_hashes(img, parts, os.path.dirname(os.path.abspath(dump_path)))
    del img
    rec["app_elf_sha256"] = apps
    carriers = [l for l, h in apps.items() if h and h.startswith(expect_elf)]
    rec["slots_carrying_expected"] = carriers
    rec["verdict"] = "PASS" if carriers else "FAIL"
    if not carriers:
        rec["why"] = "no app slot carries ELF %s" % expect_elf
    print("partitions %s" % [(p["label"], p["offset"]) for p in rec["partitions"]])
    print("app ELF sha256 %s; boot slot %s (%s); carrying %s: %s -> %s"
          % ({k: (v[:8] if v else None) for k, v in apps.items()}, slot, why,
             expect_elf, carriers, rec["verdict"]))


def sub_check_dump(a, rec):
    """Board-free: the saved dump still matches its record, and still carries
    the expected app. Nothing of the dump is printed."""
    if not a.dump_record:
        raise SystemExit("check-dump needs --dump-record")
    with open(a.dump_record, encoding="ascii") as fh:
        dr = json.load(fh)
    rec["dump_record"] = a.dump_record.replace("\\", "/")
    path = dump_path(a.dump_record, dr["dump"])
    rec["dump"] = dr["dump"]
    size = os.path.getsize(path) if os.path.exists(path) else None
    got = sha256_file(path) if size else None
    rec["dump_size"], rec["dump_sha256"] = size, got
    rec["matches_record"] = size == dr["dump_size"] and got == dr["dump_sha256"]
    print("dump %s size %s sha256 %s matches record: %s"
          % (dr["dump"], size, got and got[:16], rec["matches_record"]))
    if not rec["matches_record"]:
        rec["verdict"] = "FAIL"
        rec["why"] = "the dump no longer matches its record"
        return
    analyse(path, a.expect_elf, rec)


def dump_path(record_path, rel):
    """A dump record's "dump" field, resolved against the data folder. Refuses an
    absolute path or one with a ".." part rather than resolving it: a record written
    by a24de99 (relative to the repo's bench/) then stops here, naming the record."""
    parts = rel.replace("\\", "/").split("/")
    if os.path.isabs(rel) or rel.startswith(("/", "\\")) or ".." in parts:
        raise SystemExit("refusing dump record %s: its dump path %r is not relative to the "
                         "data folder (absolute, or has a '..' part)" % (record_path, rel))
    return gi_paths.data_dir(*parts)


def _checked_dump(a):
    with open(a.dump_record, encoding="ascii") as fh:
        d = json.load(fh)
    if d.get("verdict") != "PASS":
        raise SystemExit("dump record is not PASS: %s" % d.get("verdict"))
    p = dump_path(a.dump_record, d["dump"])
    now = sha256_file(p)
    if now != d["dump_sha256"]:
        raise SystemExit("dump file sha256 changed: %s != %s" % (now, d["dump_sha256"]))
    return d, p


APP_DESC_AT = 32                            # esp_app_desc_t after the image and segment headers
PROJECT_NAME_AT = APP_DESC_AT + 4 + 4 + 8 + 32   # magic, secure_version, reserv1, version[32]
ROW_RE = re.compile(r"[0-9a-f]{16}")
ROW_OFFSETS = (0x0, 0x8000)                 # a bootloader and a partition table, besides the app


class RowRefused(Exception):
    """A manifest.jsonl row that may not be flashed; nothing has been written."""


# The X2's bootloader (shared/boards SPEC B8, B10; x2_test_images SPEC T10, T11; the gen-inhibit
# reviewer's bootloader item 2, 2026-12-13): every load writes it at 0x0 in place of the row's own
# bootloader, and verify-row checks it there. Pinned to the shared tag whose B9 entry shows it is
# the build of the board's settings (shared/boards VERIFICATION.md, "B9 on tag 2026.12.13"), and
# read from git's objects at that commit, never from a working tree.
X2_BOOT = {"board": "x2", "tag": "2026.12.13", "commit": "4f29394a3513bbf449e6189386da87795d2b915e",
           "path": "shared/boards/x2/bootloader.bin", "size": 19808,
           "sha256": "4240e70ccd5e3aaa0a301298379488fe0796c306cd0b44149fb30439f5fe57bb"}
# write_flash and verify_flash keep the bootloader header's flash settings (B10: the bytes in flash
# are the file's), whatever ESPTOOL_FM, ESPTOOL_FF or ESPTOOL_FS say
KEEP = ("--flash_mode", "keep", "--flash_freq", "keep", "--flash_size", "keep")


def _git(*args):
    p = subprocess.run(["git", "-C", HERE] + list(args), capture_output=True, timeout=60)
    if p.returncode != 0:
        raise RowRefused("git %s: exit %d: %s" % (" ".join(args), p.returncode,
                                                  p.stderr.decode("utf-8", "replace").strip()[:200]))
    return p.stdout


def x2_bootloader():
    """Path of the X2 board's bootloader.bin as X2_BOOT pins it: the tag must name the commit, and
    the blob at the commit must have the pinned size and sha256. Written beside the records as
    x2_bootloader_<sha256, 16 digits>.bin (it holds no credentials). RowRefused otherwise, before
    any esptool call."""
    try:
        tagged = _git("rev-parse", "%s^{commit}" % X2_BOOT["tag"]).decode("ascii").strip()
        if tagged != X2_BOOT["commit"]:
            raise RowRefused("tag %s names %s, not the pinned %s" % (X2_BOOT["tag"], tagged[:8], X2_BOOT["commit"][:8]))
        blob = _git("cat-file", "blob", "%s:%s" % (X2_BOOT["commit"], X2_BOOT["path"]))
    except (OSError, subprocess.SubprocessError) as e:
        raise RowRefused("the X2's bootloader cannot be read from git: %s: %s" % (type(e).__name__, e))
    if len(blob) != X2_BOOT["size"] or hashlib.sha256(blob).hexdigest() != X2_BOOT["sha256"]:
        raise RowRefused("%s at %s is %d bytes, sha256 %s: not the pinned %d bytes, %s"
                         % (X2_BOOT["path"], X2_BOOT["commit"][:8], len(blob), hashlib.sha256(blob).hexdigest()[:16],
                            X2_BOOT["size"], X2_BOOT["sha256"][:16]))
    os.makedirs(RUNS, exist_ok=True)
    p = os.path.join(RUNS, "x2_bootloader_%s.bin" % X2_BOOT["sha256"][:16])
    if not os.path.isfile(p) or sha256_file(p) != X2_BOOT["sha256"]:
        with open(p, "wb") as fh:
            fh.write(blob)
    return p


def board_files(files, boot):
    """The row's [(offset, path)] with the X2's bootloader at 0x0 in place of the row's (B10)."""
    return [(0x0, boot)] + [(o, p) for o, p in files if o != 0x0]


def boot_record(files, boot):
    """What a record keeps of the bootloader at 0x0: the board's, and the row's not written."""
    return dict({k: X2_BOOT[k] for k in ("board", "tag", "commit", "sha256")}, file=os.path.basename(boot),
                row_file=os.path.basename(dict(files).get(0x0, "")) or None, row_file_used=False)


def app_project_name(path):
    """project_name from an app image's descriptor, or None without the descriptor magic."""
    with open(path, "rb") as fh:
        head = fh.read(PROJECT_NAME_AT + 32)
    if len(head) < PROJECT_NAME_AT + 32 or struct.unpack_from("<I", head, APP_DESC_AT)[0] != bl.APP_DESC_MAGIC:
        return None
    return head[PROJECT_NAME_AT:PROJECT_NAME_AT + 32].split(b"\0")[0].decode("ascii", "replace")


def jsonl_row(a):
    """(row, folder, [(offset, path)] in offset order) for --row, checked as the module
    docstring lists, else RowRefused naming the first check that fails."""
    if not ROW_RE.fullmatch(a.row or ""):
        raise RowRefused("--row %r is not 16 lower-case hex digits (a builds/ folder name)" % a.row)
    manifest = os.path.join(X2IMG, "manifest.jsonl")
    rows = []
    with open(manifest, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                raise RowRefused("%s line %d is not JSON" % (manifest, n))
            if isinstance(r, dict) and r.get("folder") == "builds/" + a.row:
                rows.append(r)
    if len(rows) != 1:
        raise RowRefused("need exactly one manifest.jsonl row with folder builds/%s, got %d" % (a.row, len(rows)))
    row = rows[0]
    if row.get("schema") != 1 or row.get("image") != "jammer":
        raise RowRefused("row is schema %r, image %r; want schema 1, image 'jammer'"
                         % (row.get("schema"), row.get("image")))
    if row.get("variant") != a.variant:
        raise RowRefused("row is variant %r, offered as %r" % (row.get("variant"), a.variant))
    if row.get("pinnable") is not True and a.dev_builder != row.get("builder"):
        raise RowRefused("row is a dev build (pinnable %r), for its builder's own bench work only "
                         "(x2_test_images SPEC T7): builder %r, --dev-builder %r"
                         % (row.get("pinnable"), row.get("builder"), a.dev_builder))
    app_sha = row.get("app_sha256") or ""
    if not app_sha.startswith(a.row):
        raise RowRefused("row's app_sha256 %s does not start with its folder name %s" % (app_sha[:16], a.row))
    folder = os.path.join(X2IMG, "builds", a.row)
    try:
        app_off = int(row["app_offset"], 16)
        files = [(int(f["offset"], 16), f) for f in row["files"]]
    except (KeyError, TypeError, ValueError) as e:
        raise RowRefused("row's offsets cannot be read: %s: %s" % (type(e).__name__, e))
    offsets = [o for o, _ in files]
    if len(set(offsets)) != len(offsets):
        raise RowRefused("row has two files at one offset: %s" % [hex(o) for o in offsets])
    missing = [hex(o) for o in ROW_OFFSETS + (app_off,) if o not in offsets]
    if missing:
        raise RowRefused("row has no file at %s" % ", ".join(missing))
    out = []
    for off, f in sorted(files, key=lambda x: x[0]):
        name = f.get("name") or ""
        if not name or name != os.path.basename(name) or name in (".", "..") or "\\" in name:
            raise RowRefused("row's file name %r is not a bare name in its folder" % name)
        p = os.path.join(folder, name)
        if not os.path.isfile(p):
            raise RowRefused("%s is missing from builds/%s" % (name, a.row))
        got = (os.path.getsize(p), sha256_file(p), md5_file(p))
        want = (f.get("size"), f.get("sha256"), f.get("md5"))
        for what, g, w in zip(("size", "sha256", "md5"), got, want):
            if g != w:
                raise RowRefused("%s: %s %s, row %s" % (name, what, g, w))
        out.append((off, p))
    app = dict(out)[app_off]
    if sha256_file(app) != app_sha:
        raise RowRefused("the file at app_offset %s is not the row's app (app_sha256)" % hex(app_off))
    elf = bl.elf_sha256_of_bin(app)
    if not elf or elf != row.get("app_elf_sha256") or elf != row.get("image_hash"):
        raise RowRefused("app descriptor ELF sha256 %s; row app_elf_sha256 %s, image_hash %s"
                         % (elf, row.get("app_elf_sha256"), row.get("image_hash")))
    pn = app_project_name(app)
    if pn != row.get("project_name"):
        raise RowRefused("app descriptor project_name %r, row %r" % (pn, row.get("project_name")))
    if not pn or "NOT_FOR_VEHICLE" not in pn:
        raise RowRefused("app descriptor project_name %r has no NOT_FOR_VEHICLE" % pn)
    return row, folder, out


def flash_row(a, rec):
    """--row: the ESP-IDF port's build from manifest.jsonl, every file at its offset, but the X2's
    bootloader at 0x0 in place of the row's (B10)."""
    try:
        row, folder, files = jsonl_row(a)
        boot = x2_bootloader()
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s (nothing written)" % e)
        return
    rec["jammer"] = {k: row.get(k) for k in (
        "folder", "variant", "project_name", "image_hash", "app_sha256", "code_hash", "shared_commit",
        "shared_tag", "version", "pinnable", "builder")}
    rec["jammer"]["dev_builder"] = a.dev_builder
    rec["jammer"]["files"] = [{"offset": hex(o), "name": os.path.basename(p)} for o, p in files]
    rec["jammer"]["bootloader"] = boot_record(files, boot)
    args = ["write_flash"] + list(KEEP)
    for off, p in board_files(files, boot):
        args += [hex(off), p]
    rc, tail = esptool(a.port, *args)
    rec.update({"rc": rc, "esptool_tail": tail, "verdict": "FLASHED" if rc == 0 else "FAIL"})
    print("%s %s (%s): write_flash rc %d" % (row["variant"], row["folder"], row["project_name"], rc))
    print("\n".join(tail))


def sub_flash_jammer(a, rec):
    rec["no_dump"] = bool(a.no_dump)
    if a.no_dump:
        # the holder chose not to put the found image back (shared/bench SPEC section 8,
        # user 2026-11-13): no dump to check, and none recorded
        rec["dump_record"] = rec["dump_sha256"] = None
    else:
        d, _ = _checked_dump(a)
        rec["dump_record"] = a.dump_record
        rec["dump_sha256"] = d["dump_sha256"]
    if a.row is not None:
        return flash_row(a, rec)
    with open(os.path.join(JAMMER, "builds", "manifest.json"), encoding="ascii") as fh:
        rows = [r for r in json.load(fh) if r["app_md5"] == a.build]
    if len(rows) != 1:
        raise SystemExit("need exactly one manifest row for md5 %s, got %d"
                         % (a.build, len(rows)))
    row = rows[0]
    bdir = os.path.join(JAMMER, row["dir"])
    app = os.path.join(bdir, row["files"]["app"])
    if md5_file(app) != row["app_md5"]:
        raise SystemExit("app md5 does not match its manifest row")
    elf = bl.elf_sha256_of_bin(app)
    if elf != row["elf_sha256"]:
        raise SystemExit("app ELF sha256 %s != manifest %s" % (elf, row["elf_sha256"]))
    rec["jammer"] = {"progname": row["progname"], "app_md5": row["app_md5"],
                     "elf_sha256": elf}
    files = sorted((int(row["flash_offsets"][k], 16), os.path.join(bdir, row["files"][k]))
                   for k in ("bootloader", "partitions", "boot_app0", "app"))
    try:
        if 0x0 not in dict(files):
            raise RowRefused("the row's bootloader is at %s, not 0x0" % row["flash_offsets"]["bootloader"])
        boot = x2_bootloader()
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s (nothing written)" % e)
        return
    # the X2's bootloader at 0x0 in place of the row's, the header kept, as --row (shared/boards
    # B10; x2_test_images T11; gen-inhibit reviewer, 2026-12-13)
    rec["jammer"]["bootloader"] = boot_record(files, boot)
    args = ["write_flash"] + list(KEEP)
    for off, p in board_files(files, boot):
        args += [hex(off), p]
    rc, tail = esptool(a.port, *args)
    rec.update({"rc": rc, "esptool_tail": tail,
                "verdict": "FLASHED" if rc == 0 else "FAIL"})
    print("write_flash rc %d" % rc)
    print("\n".join(tail))


def sub_restore(a, rec):
    d, p = _checked_dump(a)
    rec["dump_record"] = a.dump_record
    rec["dump_sha256"] = d["dump_sha256"]
    rc, tail = esptool(a.port, "write_flash", "0x0", p)
    rec["write"] = {"rc": rc, "esptool_tail": tail}
    print("write_flash rc %d" % rc)
    if rc != 0:
        rec["verdict"] = "FAIL"
        return
    rc2, tail2 = esptool(a.port, "verify_flash", "0x0", p)
    rec["verify"] = {"rc": rc2, "esptool_tail": tail2}
    print("verify_flash rc %d" % rc2)
    print("\n".join(tail2))
    rec["verdict"] = "VERIFIED" if rc2 == 0 else "FAIL"


EXPECT_SUBS = ("dump", "check-dump")


def expect_elf_why(v):
    """None when v is an ELF sha256 prefix dump and check-dump may match against
    (8 to 64 hex digits, either case), else why not (gen-inhibit reviewer, 2026-11-12)."""
    if not v:
        return "--expect-elf is required: the ELF sha256 prefix read off the wire (0x7F7) or pinned"
    if not 8 <= len(v) <= 64 or any(c not in "0123456789abcdef" for c in v.lower()):
        return "--expect-elf %r is not 8 to 64 hex digits" % v
    return None


def sub_check_row(a, rec):
    """Board-free: flash-jammer --row's checks on a manifest.jsonl row, nothing written. The
    dry run before the board is touched, as check-dump is for a dump (2026-11-13)."""
    try:
        row, _folder, files = jsonl_row(a)
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s" % e)
        return
    rec["jammer"] = {k: row.get(k) for k in ("folder", "variant", "project_name", "image_hash", "pinnable",
                                             "builder")}
    rec["jammer"]["dev_builder"] = a.dev_builder
    rec["jammer"]["files"] = [{"offset": hex(o), "name": os.path.basename(p)} for o, p in files]
    rec["verdict"] = "PASS"
    print("%s %s (%s, image %s, pinnable %s): every check PASS, nothing written"
          % (row["variant"], row["folder"], row["project_name"], row["image_hash"][:16], row.get("pinnable")))


def sub_read_otadata(a, rec):
    """Which app the X2's otadata selects, for a row's build (gen-inhibit reviewer, 2026-11-13,
    when verify_flash found the board's otadata differing from the row's ota_data_initial.bin).
    Reads the otadata partition only, at the offset and size the row's own partition table
    gives (it holds no credentials; never a whole-flash dump), keeps it beside the record,
    decodes both entries and the slot they select (otadata_select). PASS when the selected app
    is at the row's app_offset and the selecting entry, if any, is not INVALID or ABORTED;
    OTHER-SLOT otherwise; ERROR when the read failed."""
    try:
        row, _folder, files = jsonl_row(a)
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s (nothing read)" % e)
        return
    by_off = dict(files)
    if PT_AT not in by_off:
        rec.update(verdict="REFUSED", why="the row has no partition table at 0x%x" % PT_AT)
        print("REFUSED: %s" % rec["why"])
        return
    with open(by_off[PT_AT], "rb") as fh:
        parts = partitions(b"\xff" * PT_AT + fh.read())
    ota = [p for p in parts if p[0] == 1 and p[1] == 0]
    if len(ota) != 1:
        rec.update(verdict="REFUSED", why="the row's partition table has %d otadata partitions, not 1" % len(ota))
        print("REFUSED: %s" % rec["why"])
        return
    off, size = ota[0][2], ota[0][3]
    app_off = int(row["app_offset"], 16)
    rec["row"] = {k: row.get(k) for k in ("folder", "variant", "project_name", "app_elf_sha256", "app_offset")}
    rec["partitions"] = [{"type": t, "subtype": "0x%02x" % s, "offset": "0x%x" % o, "size": "0x%x" % z, "label": l}
                         for t, s, o, z, l in parts]
    os.makedirs(RUNS, exist_ok=True)
    out = os.path.join(RUNS, "x2_otadata_%s_%s.bin" % (a.row, rec["when"]))
    rc, tail = esptool(a.port, "read_flash", "0x%x" % off, "0x%x" % size, out)
    rec["esptool"] = {"rc": rc, "tail": tail}
    if rc != 0 or not os.path.exists(out) or os.path.getsize(out) != size:
        rec.update(verdict="ERROR", why="read_flash rc %s, %s bytes, wanted %d" % (
            rc, os.path.getsize(out) if os.path.exists(out) else "no", size))
        print("ERROR: %s" % rec["why"])
        return
    with open(out, "rb") as fh:
        blob = fh.read()
    rec["otadata"] = {"offset": "0x%x" % off, "size": "0x%x" % size, "file": os.path.basename(out),
                      "sha256": hashlib.sha256(blob).hexdigest()}
    if off in by_off:
        with open(by_off[off], "rb") as fh:
            init = fh.read()
        rec["otadata"]["initial_file"] = os.path.basename(by_off[off])
        rec["otadata"]["equals_initial"] = blob[:len(init)] == init and blob[len(init):] == b"\xff" * (size - len(init))
    sel = otadata_select(blob, parts)
    rec.update(sel)
    ok = sel["selected_offset"] == app_off and sel["selecting_state"] not in (3, 4)
    rec["verdict"] = "PASS" if ok else "OTHER-SLOT"
    rec["why"] = "selects %s (%s), the row's app at 0x%x%s" % (
        (sel["selected"] or {}).get("label"), sel["by"], app_off, "" if ok else ": NOT it, or its entry is rejected")
    print("%s: %s" % (rec["verdict"], rec["why"]))


# esptool 4.13.0's verify_flash lines (its esptool/cmds.py; seen on the bench X2, 2026-11-13)
VERIFY_RE = re.compile(r"Verifying 0x[0-9a-f]+ \(\d+\) bytes @ 0x([0-9a-f]+) in flash against .*\.\.\.")
VERIFY_FAILED = "-- verify FAILED (digest mismatch)"


def verify_results(lines):
    """{offset: "OK" | "FAILED" | None} from verify_flash's output: each "Verifying ... @ 0x<off>
    in flash against <file>..." line and the line after it, the pinned version's OK line
    (GE.VERIFY_OK) or its FAILED line; None when the next line is neither."""
    out = {}
    for i, ln in enumerate(lines):
        m = VERIFY_RE.fullmatch(ln.strip())
        if m:
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            out[int(m.group(1), 16)] = "OK" if nxt == GE.VERIFY_OK else "FAILED" if nxt == VERIFY_FAILED else None
    return out


def verify_board(a, rec, files, ota_off, tag, what):
    """One verify_flash with KEEP of files [(offset, path)], the whole output kept beside the
    record as x2_verify_<tag>_<when>.log; rec["verify"] set. -> (verdict, why): every file needs a
    result line (else ERROR), every file but the one at ota_off must be OK (else FAIL), and
    esptool's exit must match its lines (else ERROR). what names the source in the why."""
    os.makedirs(RUNS, exist_ok=True)
    log = os.path.join(RUNS, "x2_verify_%s_%s.log" % (tag, rec["when"]))
    args = ["verify_flash"] + list(KEEP)
    for off, p in files:
        args += [hex(off), p]
    rc, _tail = esptool(a.port, *args, log=log)
    with open(log, encoding="ascii") as fh:
        got = verify_results(fh.read().splitlines())
    results = [got.get(o) for o, _ in files]
    judged = [(o, p) for o, p in files if o != ota_off]
    if None in results:
        vv, vwhy = "ERROR", "no verify result line for %s" % ", ".join(
            os.path.basename(p) for o, p in files if got.get(o) is None)
    elif any(got[o] == "FAILED" for o, _ in judged):
        vv, vwhy = "FAIL", "differs from %s: %s" % (what, ", ".join(
            os.path.basename(p) for o, p in judged if got[o] == "FAILED"))
    elif (rc == 0) != all(r == "OK" for r in results):
        vv, vwhy = "ERROR", "esptool exit %d does not match its lines %s" % (rc, results)
    else:
        vv, vwhy = "PASS", "every file but otadata's matches %s (otadata %s)" % (what, got.get(ota_off))
    rec["verify"] = {"rc": rc, "log": os.path.basename(log), "otadata_offset": hex(ota_off), "verdict": vv,
                     "why": vwhy, "files": [{"offset": hex(o), "name": os.path.basename(p), "result": got.get(o),
                                             "judged": o != ota_off} for o, p in files]}
    print("verify_flash: %s: %s" % (vv, vwhy))
    return vv, vwhy


def sub_verify_row(a, rec):
    """T10's identity for a row's build: verify_flash of the row's files, read-otadata, then
    esptool run (module docstring, verify-row). At 0x0 the X2's bootloader, not the row's (T10)."""
    try:
        row, _folder, row_files = jsonl_row(a)
        boot = x2_bootloader()
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s (nothing run)" % e)
        return
    files = board_files(row_files, boot)
    with open(dict(files)[PT_AT], "rb") as fh:
        ota = [p for p in partitions(b"\xff" * PT_AT + fh.read()) if p[0] == 1 and p[1] == 0]
    if len(ota) != 1:
        rec.update(verdict="REFUSED", why="the row's partition table has %d otadata partitions, not 1" % len(ota))
        print("REFUSED: %s (nothing run)" % rec["why"])
        return
    ota_off = ota[0][2]
    rec["row"] = {k: row.get(k) for k in ("folder", "variant", "project_name", "app_elf_sha256", "app_offset",
                                          "code_hash", "shared_commit", "shared_tag", "version", "pinnable", "builder")}
    rec["row"]["dev_builder"] = a.dev_builder
    rec["bootloader"] = boot_record(row_files, boot)
    vv, vwhy = verify_board(a, rec, files, ota_off, a.row, "the row")
    orec = {"when": rec["when"]}
    sub_read_otadata(a, orec)
    rec["otadata_read"] = orec
    rrc, rtail = esptool(a.port, "run")
    rec["run"] = {"rc": rrc, "esptool_tail": rtail}
    print("esptool run: exit %d" % rrc)
    ov = orec.get("verdict")
    if vv == "FAIL" or ov == "OTHER-SLOT":
        rec["verdict"] = "FAIL"
        rec["why"] = "the X2 does not hold this row's build: verify_flash %s (%s), otadata %s" % (vv, vwhy, ov)
    elif vv != "PASS" or ov != "PASS":
        rec["verdict"] = "ERROR"
        rec["why"] = "identity not read: verify_flash %s (%s), otadata %s (%s)" % (vv, vwhy, ov, orec.get("why"))
    elif rrc != 0:
        rec["verdict"] = "ERROR"
        rec["why"] = "identity matched, but esptool run exited %d: the X2 may be left in esptool's stub" % rrc
    else:
        rec["verdict"] = "PASS"
        rec["why"] = "verify_flash %s; otadata selects the row's app; esptool run exit 0" % vwhy
    print("%s: %s" % (rec["verdict"], rec["why"]))


def _load_pin(pin_dir):
    """vtrux_pins.images.load(X2_PIN_FILE, pin_dir) from the pinned shared/tools (R36), taken
    through gi_core_pin.use_tools as the suite takes it. Any refusal is RowRefused."""
    try:
        GS.core_pin().use_tools()
        from vtrux_pins import images as X2I
    except Exception as e:  # noqa: BLE001  no pinned tooling is a refusal, nothing run
        raise RowRefused("the pinned shared/tools (vtrux_pins) cannot be used: %s: %s" % (type(e).__name__, e))
    try:
        return X2I.load(X2_PIN_FILE, pin_dir)
    except (X2I.Refused, X2I.Mismatch) as e:
        raise RowRefused("the X2's pinned images: %s" % e)


def pinned_files(a):
    """(pin, image, [(offset, path)] in offset order) for --image from the X2's pin in --pin-dir,
    every file checked by the loader; RowRefused when the pin does not load, has no such image, or
    the image has no file at 0x0, at 0x8000 or for its app."""
    if a.image not in PIN_IMAGES:
        raise RowRefused("--image %r is not one of %s" % (a.image, ", ".join(PIN_IMAGES)))
    pin = _load_pin(a.pin_dir)
    im = (pin.get("images") or {}).get(a.image)
    if not im:
        raise RowRefused("the X2's pin %s has no image %s" % (pin.get("pin"), a.image))
    try:
        files = sorted((int(o, 16), p) for o, p in im["files"])
        app_off = int(im["app"][0], 16)
    except (KeyError, TypeError, ValueError) as e:
        raise RowRefused("%s's files cannot be read from the pin: %s: %s" % (a.image, type(e).__name__, e))
    missing = [hex(o) for o in ROW_OFFSETS + (app_off,) if o not in dict(files)]
    if missing:
        raise RowRefused("%s has no file at %s in the pin" % (a.image, ", ".join(missing)))
    return pin, im, files


def pin_record(a, pin, im, files, boot):
    """What a flash-pin or verify-pin record keeps of the pinned image."""
    return {"pin": pin.get("pin"), "pin_sha256": pin.get("pin_sha256"), "image": a.image,
            "identity": im.get("identity"), "image_hash": im.get("image_hash"), "code_hash": im.get("code_hash"),
            "files": [{"offset": hex(o), "name": os.path.basename(p)} for o, p in files],
            "bootloader": boot_record(files, boot)}


def sub_flash_pin(a, rec):
    """flash-pin (module docstring): the pinned image on the X2's bootloader, one write_flash."""
    rec["no_dump"] = True
    try:
        pin, im, files = pinned_files(a)
        boot = x2_bootloader()
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s (nothing written)" % e)
        return
    rec["pinned"] = pin_record(a, pin, im, files, boot)
    args = ["write_flash"] + list(KEEP)
    for off, p in board_files(files, boot):
        args += [hex(off), p]
    rc, tail = esptool(a.port, *args)
    rec.update({"rc": rc, "esptool_tail": tail, "verdict": "FLASHED" if rc == 0 else "FAIL"})
    print("%s (pin %s) on the X2's bootloader %s: write_flash rc %d"
          % (a.image, pin.get("pin"), X2_BOOT["sha256"][:8], rc))
    print("\n".join(tail))


def sub_verify_pin(a, rec):
    """verify-pin (module docstring): T10's identity for the pinned image on the X2's bootloader,
    then esptool run."""
    try:
        pin, im, pin_files = pinned_files(a)
        boot = x2_bootloader()
    except (RowRefused, OSError) as e:
        rec.update(verdict="REFUSED", why=str(e))
        print("REFUSED: %s (nothing run)" % e)
        return
    files = board_files(pin_files, boot)
    with open(dict(files)[PT_AT], "rb") as fh:
        ota = [p for p in partitions(b"\xff" * PT_AT + fh.read()) if p[0] == 1 and p[1] == 0]
    if len(ota) != 1:
        rec.update(verdict="REFUSED", why="the pin's partition table has %d otadata partitions, not 1" % len(ota))
        print("REFUSED: %s (nothing run)" % rec["why"])
        return
    rec["pinned"] = pin_record(a, pin, im, pin_files, boot)
    vv, vwhy = verify_board(a, rec, files, ota[0][2], a.image, "the pin")
    rrc, rtail = esptool(a.port, "run")
    rec["run"] = {"rc": rrc, "esptool_tail": rtail}
    print("esptool run: exit %d" % rrc)
    if vv == "FAIL":
        rec.update(verdict="FAIL", why="the X2 does not hold %s on its bootloader: %s" % (a.image, vwhy))
    elif vv != "PASS":
        rec.update(verdict="ERROR", why="identity not read: verify_flash %s (%s)" % (vv, vwhy))
    elif rrc != 0:
        rec.update(verdict="ERROR", why="identity matched, but esptool run exited %d: the X2 may be left in "
                                        "esptool's stub" % rrc)
    else:
        rec.update(verdict="PASS", why="verify_flash %s; esptool run exit 0" % vwhy)
    print("%s: %s" % (rec["verdict"], rec["why"]))


def pin_args_why(a):
    """None when --image and --pin-dir fit the subcommand: flash-pin and verify-pin need both,
    and no other subcommand takes either."""
    if a.sub in PIN_SUBS:
        if not a.image or not a.pin_dir:
            return "%s needs --image <%s> and --pin-dir <x2_pin_dir>" % (a.sub, "|".join(PIN_IMAGES))
        return None
    given = [n for n, v in (("--image", a.image), ("--pin-dir", a.pin_dir)) if v is not None]
    return "%s takes no %s" % (a.sub, ", ".join(given)) if given else None


def dump_args_why(a):
    """None when the dump arguments fit the subcommand, else why not: flash-jammer takes
    exactly one of --dump-record and --no-dump (gen-inhibit reviewer, 2026-11-13: a
    whole-flash dump only when the holder chooses to restore, shared/bench SPEC section 8);
    no other subcommand takes --no-dump. flash-pin needs --no-dump and verify-pin takes
    neither (2026-12-13: the found image is not put back)."""
    if a.sub in PIN_SUBS:
        if a.dump_record:
            return "%s takes no --dump-record: the found image is not put back" % a.sub
        if a.sub == "flash-pin" and not a.no_dump:
            return "flash-pin needs --no-dump: it reads no dump, and the found image is not put back"
        if a.sub == "verify-pin" and a.no_dump:
            return "verify-pin takes no --no-dump"
        return None
    if a.sub != "flash-jammer":
        return "%s takes no --no-dump" % a.sub if a.no_dump else None
    if bool(a.dump_record) == bool(a.no_dump):
        return ("flash-jammer needs exactly one of --dump-record <record> (to restore the found "
                "image later) and --no-dump (not to)")
    return None


def build_args_why(a):
    """None when flash-jammer's build arguments name one build, else why not: exactly one of
    --build and --row; --row needs --variant; --variant and --dev-builder only with --row.
    check-row takes --row and --variant, --dev-builder for a dev row, and no --build. Other
    subcommands take none of them (2026-11-13)."""
    given = [n for n, v in (("--build", a.build), ("--row", a.row), ("--variant", a.variant),
                            ("--dev-builder", a.dev_builder)) if v is not None]
    if a.sub in ("check-row", "read-otadata", "verify-row"):
        if a.build is not None:
            return "%s takes no --build: it reads a manifest.jsonl row (--row)" % a.sub
        if a.row is None or not a.variant:
            return "%s needs --row <16 hex> and --variant" % a.sub
        return None
    if a.sub != "flash-jammer":
        return "%s takes no %s" % (a.sub, ", ".join(given)) if given else None
    if (a.build is None) == (a.row is None):
        return "flash-jammer needs exactly one of --build <md5> and --row <16 hex>"
    if a.row is not None and not a.variant:
        return "--row needs --variant: the variant meant (jammer, stop_a_only, stop_b_only)"
    if a.build is not None and (a.variant is not None or a.dev_builder is not None):
        return "--variant and --dev-builder go only with --row"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("sub", choices=("dump", "flash-jammer", "restore", "check-dump", "check-row", "read-otadata",
                                    "verify-row", "flash-pin", "verify-pin"))
    ap.add_argument("--expect-elf", default=None,
                    help="dump, check-dump (required): the app ELF sha256 prefix, 8 to 64 hex "
                         "digits, that a slot of the dump must carry; no default since 2026-11-12")
    ap.add_argument("--dump-record")
    ap.add_argument("--no-dump", action="store_true",
                    help="flash-jammer: flash with no whole-flash dump, when the found image is not to "
                         "be put back (shared/bench SPEC section 8, 2026-11-13); excludes --dump-record")
    ap.add_argument("--build", help="flash-jammer: the PlatformIO jammer's app md5 (its x2_jammer/builds/ dir name)")
    ap.add_argument("--row", help="flash-jammer: the ESP-IDF port's build, its x2_test_images/jammer/builds/ "
                                  "folder name (16 hex digits)")
    ap.add_argument("--variant", help="flash-jammer --row (required): the variant meant; the row's must match")
    ap.add_argument("--dev-builder", help="flash-jammer --row: for a dev build (pinnable false), its builder "
                                          "as the row names it (x2_test_images SPEC T7)")
    ap.add_argument("--image", help="flash-pin, verify-pin (required): the pinned X2 image, %s"
                                    % " or ".join(PIN_IMAGES))
    ap.add_argument("--pin-dir", help="flash-pin, verify-pin (required): the folder holding the X2 pin's "
                                      "files (the settings' x2_pin_dir)")
    a = ap.parse_args()
    a.port = None
    rec = {"when": time.strftime("%Y%m%dT%H%M%S"), "sub": a.sub,
           "esptool_argv": None, "esptool_version": None, "port": None, "serial_device": None,
           "build_lookup": BUILD_LOOKUP}
    try:
        why = dump_args_why(a) or build_args_why(a) or pin_args_why(a)
        if why:
            rec.update(verdict="REFUSED", why=why)
            print("REFUSED: %s (nothing run)" % why)
            return 1
        if a.sub in EXPECT_SUBS:
            rec["expect_elf"] = a.expect_elf
            why = expect_elf_why(a.expect_elf)
            if why:
                rec.update(verdict="REFUSED", why=why)
                print("REFUSED: %s (nothing run)" % why)
                return 1
            a.expect_elf = a.expect_elf.lower()
        if a.sub in ESPTOOL_SUBS:
            _ET.clear()
            try:
                _ET.update(GE.checked())
                rec["esptool_argv"], rec["esptool_version"] = _ET["argv"], _ET["version"]
                dev = GS.resolve("x2")
            except (GE.Refused, GS.Refused) as e:
                rec.update(verdict="REFUSED", why=str(e))
                print("REFUSED: %s (nothing run)" % e)
                return 1
            a.port = rec["port"] = dev["port"]
            rec["serial_device"] = dev
        {"dump": sub_dump, "flash-jammer": sub_flash_jammer,
         "restore": sub_restore, "check-dump": sub_check_dump, "check-row": sub_check_row,
         "read-otadata": sub_read_otadata, "verify-row": sub_verify_row,
         "flash-pin": sub_flash_pin, "verify-pin": sub_verify_pin}[a.sub](a, rec)
    finally:
        write_rec(a.sub, rec)
    return 0 if rec.get("verdict") in ("PASS", "FLASHED", "VERIFIED") else 1   # check-row's PASS too


if __name__ == "__main__":
    sys.exit(main())
