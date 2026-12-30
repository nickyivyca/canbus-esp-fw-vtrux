#!/usr/bin/env python3
"""Tests build_output.py's rows that differ by board (spec 2 and 12.3 item 3; user, 2026-12-29,
Q155, Q165, Q166): each of the two boards' sound images passes, and each planted fault fails
its own row.

  "the image is for its board"    the chip in the header, the board in the name, the build's target
  "image fits the OTA slot"       1740 K on the WiCAN OBD, 5048 K on the WiCAN Pro
  "console"                       USB-Serial/JTAG on the OBD, UART0 on the Pro, no secondary
  "FreeRTOS tick 1000 Hz"         both
  "the core options and PSRAM ..." the Pro only: shared/boards B12's four options, CONFIG_SPIRAM unset

and elf_checks.find_nm()'s choice of toolchain by the ELF's machine.

    python3 test_board_rows.py              # exit 0 = all pass
    python3 test_board_rows.py --mutants    # each planted fault in a copy must fail a check

The boards' facts are spelled here from the spec, not taken from board_ref.BOARDS. Gen-inhibit
tester, 2026-12-29.
"""
import importlib.util
import json
import os
import struct
import subprocess
import sys


def _bench_dir():
    """gen-inhibit/tools/bench in this file's worktree, found by walking up to its .git (a
    copy in scratch/ finds the same one); in a copy with no git, two folders up."""
    d = here = os.path.dirname(os.path.abspath(__file__))
    while not os.path.exists(os.path.join(d, ".git")):
        if os.path.dirname(d) == d:
            return os.path.normpath(os.path.join(here, "..", "..", "tools", "bench"))
        d = os.path.dirname(d)
    return os.path.join(d, "gen-inhibit", "tools", "bench")


sys.path.append(_bench_dir())
import gi_paths  # noqa: E402  remove_tree (AGENTS.md "Removing scratch")

HERE = os.path.dirname(os.path.abspath(__file__))
WORKTREE = os.path.dirname(os.path.dirname(os.path.dirname(_bench_dir())))
SCRATCH = os.path.join(WORKTREE, "scratch", "build-checks", "test_board_rows", str(os.getpid()))
BOARD, SLOT, CONSOLE = "the image is for its board", "image fits the OTA slot", "console"
TICK, CORES = "FreeRTOS tick 1000 Hz", "the core options and PSRAM are the board's"
# spec 2, and the chip ids of ESP-IDF's esp_chip_id_t
OBD = {"chip": 5, "target": "esp32c3", "name": "wican-fw_obd_man", "slot": 1740 * 1024}
PRO = {"chip": 9, "target": "esp32s3", "name": "wican-fw_pro_man", "slot": 5048 * 1024}
OBD_CFG = {"ESP_CONSOLE_USB_SERIAL_JTAG": True, "ESP_CONSOLE_UART_DEFAULT": False, "ESP_CONSOLE_UART_NUM": -1,
           "ESP_CONSOLE_SECONDARY_NONE": True, "FREERTOS_HZ": 1000, "FREERTOS_UNICORE": True}
PRO_CFG = {"ESP_CONSOLE_UART_DEFAULT": True, "ESP_CONSOLE_UART_NUM": 0, "ESP_CONSOLE_USB_SERIAL_JTAG": False,
           "ESP_CONSOLE_SECONDARY_NONE": True, "FREERTOS_HZ": 1000, "FREERTOS_UNICORE": False,
           "ESP_WIFI_TASK_PINNED_TO_CORE_0": True, "LWIP_TCPIP_TASK_AFFINITY_CPU0": True,
           "FREERTOS_TIMER_TASK_AFFINITY_CPU0": True, "SPIRAM": False}
FAILS = []


def check(label, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %s" % (str(detail)[:300],)))
    if not ok:
        FAILS.append(label)


def write_image(chip, name, size=4096, target=None, magic=0xE9):
    """An app image of `size` bytes with the chip in its header and `name` in its descriptor,
    in a build folder whose record names `target` (None: no record). Returns its path."""
    gi_paths.remove_tree(SCRATCH)
    os.makedirs(SCRATCH)
    img = bytearray(size)
    img[0] = magic
    struct.pack_into("<H", img, 12, chip)
    struct.pack_into("<I", img, 0x20, 0xABCD5432)
    img[0x50:0x50 + len(name)] = name.encode("ascii")
    path = os.path.join(SCRATCH, "image.bin")
    with open(path, "wb") as fh:
        fh.write(img)
    if target is not None:
        with open(os.path.join(SCRATCH, "project_description.json"), "w", encoding="ascii") as fh:
            json.dump({"target": target}, fh)
    return path


def rows(B, fn, *a):
    del B.rows[:]
    fn(*a)
    out = {n: ("NO REF" if ok is None or ref else ("ok" if ok else "FAIL"), d) for n, ok, d, ref in B.rows}
    del B.rows[:]
    return out


def cases(B):
    # the board row
    for what, chip, name, target, trusted, want in (
            ("the OBD's own image", 5, OBD["name"], "esp32c3", True, "ok"),
            ("the Pro's own image", 9, PRO["name"], "esp32s3", True, "ok"),
            ("the Pro's one-core image, more suffixes", 9, "wican-fw_pro_man_uni", "esp32s3", True, "ok"),
            ("a Pro image with the OBD's name", 9, OBD["name"], "esp32s3", True, "FAIL"),
            ("an OBD image with the Pro's name", 5, PRO["name"], "esp32c3", True, "FAIL"),
            ("a name with no board", 5, "wican-fw_man", "esp32c3", True, "FAIL"),
            ("a name with both boards", 9, "wican-fw_pro_obd", "esp32s3", True, "FAIL"),
            ("the board only as part of a longer word", 9, "wican-fw_prod_man", "esp32s3", True, "FAIL"),
            ("a build record of the other chip", 9, PRO["name"], "esp32c3", True, "FAIL"),
            ("no build record, the config trusted", 9, PRO["name"], None, True, "FAIL"),
            ("a downloaded image: no build record, the config not trusted", 9, PRO["name"], None, False, "ok"),
            ("a downloaded image with the other board's name", 9, OBD["name"], None, False, "FAIL"),
            ("a chip that no WiCAN board has (ESP32)", 0, OBD["name"], "esp32c3", True, "FAIL")):
        r = rows(B, B.check_board, write_image(chip, name, target=target), trusted)
        check("board row, %s: %s" % (what, want), list(r) == [BOARD] and r[BOARD][0] == want, r)
    r = rows(B, B.check_board, write_image(5, OBD["name"], target="esp32c3", magic=0), True)
    check("board row, no app image header: FAIL", r[BOARD][0] == "FAIL", r)

    # the slot
    for f, what in ((OBD, "OBD"), (PRO, "Pro")):
        for size, want in ((f["slot"], "ok"), (f["slot"] + 1, "FAIL")):
            r = rows(B, B.check_image, write_image(f["chip"], f["name"], size=size))
            check("slot, the %s, %d bytes: %s" % (what, size, want), r[SLOT][0] == want and str(f["slot"]) in r[SLOT][1], r[SLOT])
    r = rows(B, B.check_image, write_image(0, OBD["name"]))
    check("slot, no WiCAN board's chip: NO REF", r[SLOT][0] == "NO REF", r[SLOT])

    # the configuration
    def cfg(board, base, **change):
        return rows(B, B.check_config, dict(base, **change), True, "", board)

    r = cfg("wican_v3", OBD_CFG)
    check("config, the OBD's own: console and tick pass", (r[CONSOLE][0], r[TICK][0]) == ("ok", "ok"), r)
    check("config, the OBD has no row for the core options", CORES not in r, r)
    r = cfg("wican_pro", PRO_CFG)
    check("config, the Pro's own: console, tick and core options pass",
          [r[n][0] for n in (CONSOLE, TICK, CORES)] == ["ok"] * 3, r)
    left_out = {k: v for k, v in PRO_CFG.items() if k not in ("FREERTOS_UNICORE", "SPIRAM")}
    check("config, the Pro's, the two that are unset left out of the file: pass",
          cfg("wican_pro", left_out)[CORES][0] == "ok")
    check("config, the Pro's console on the OBD: FAIL", cfg("wican_v3", PRO_CFG)[CONSOLE][0] == "FAIL")
    check("config, the OBD's console on the Pro: FAIL", cfg("wican_pro", OBD_CFG)[CONSOLE][0] == "FAIL")
    check("config, the Pro's console on UART1: FAIL", cfg("wican_pro", PRO_CFG, ESP_CONSOLE_UART_NUM=1)[CONSOLE][0] == "FAIL")
    for board, base in (("wican_v3", OBD_CFG), ("wican_pro", PRO_CFG)):
        r = cfg(board, base, ESP_CONSOLE_SECONDARY_NONE=False, ESP_CONSOLE_SECONDARY_USB_SERIAL_JTAG=True)
        check("config, %s, a secondary console: FAIL" % board, r[CONSOLE][0] == "FAIL" and "secondary" in r[CONSOLE][1], r)
        for hz in (100, None):
            check("config, %s, a tick of %s: FAIL" % (board, hz), cfg(board, base, FREERTOS_HZ=hz)[TICK][0] == "FAIL")
    for k in ("FREERTOS_UNICORE", "ESP_WIFI_TASK_PINNED_TO_CORE_0", "LWIP_TCPIP_TASK_AFFINITY_CPU0",
              "FREERTOS_TIMER_TASK_AFFINITY_CPU0", "SPIRAM"):
        r = cfg("wican_pro", PRO_CFG, **{k: not PRO_CFG[k]})
        check("config, the Pro, %s the other way: the core row FAILs, naming it alone" % k,
              r[CORES][0] == "FAIL" and "CONFIG_" + k in r[CORES][1] and ";" not in r[CORES][1]
              and (r[CONSOLE][0], r[TICK][0]) == ("ok", "ok"), r[CORES])
    r = rows(B, B.check_config, PRO_CFG, False, "planted: another build's config", "wican_pro")
    check("config not of this image: the three rows are NO REF", [r[n][0] for n in (CONSOLE, TICK, CORES)] == ["NO REF"] * 3, r)
    r = rows(B, B.check_config, PRO_CFG, True, "")
    check("config, the board not known: console and core options are NO REF, never a pass",
          (r[CONSOLE][0], r[CORES][0]) == ("NO REF", "NO REF"), r)

    # the toolchain by the ELF's machine
    import elf_checks as E
    os.makedirs(SCRATCH, exist_ok=True)
    folder = os.path.join(SCRATCH, "idf")
    for family, tool in (("riscv32-esp-elf", "riscv32-esp-elf-nm"), ("xtensa-esp-elf", "xtensa-esp32s3-elf-nm")):
        d = os.path.join(folder, "tools", family, "esp-1", family, "bin")
        os.makedirs(d)
        with open(os.path.join(d, tool), "w", encoding="ascii") as fh:
            fh.write("#!/bin/sh\nexit 0\n")
        os.chmod(os.path.join(d, tool), 0o755)
    saved, path = E.TOOLS_FOLDERS, os.environ["PATH"]
    E.TOOLS_FOLDERS, os.environ["PATH"] = (folder,), "/usr/bin:/bin"
    try:
        for what, head, want in (("a RISC-V ELF", (b"\x7fELF", 243), "riscv32-esp-elf-nm"),
                                 ("an Xtensa ELF", (b"\x7fELF", 94), "xtensa-esp32s3-elf-nm"),
                                 ("an ELF of another machine", (b"\x7fELF", 62), None),
                                 ("a file that is no ELF", (b"none", 243), None)):
            elf = os.path.join(SCRATCH, "x.elf")
            with open(elf, "wb") as fh:
                fh.write(head[0] + bytes(14) + struct.pack("<H", head[1]))
            got = E.find_nm(elf)
            check("find_nm, %s: %s" % (what, want), (got and os.path.basename(got)) == want, got)
        check("find_nm, no file: None", E.find_nm(os.path.join(SCRATCH, "absent.elf")) is None)
    finally:
        E.TOOLS_FOLDERS, os.environ["PATH"] = saved, path


MUTANTS = [
    ("build_output.py", "the name's board not judged", '    if tokens != [f["token"]]:', "    if False:"),
    ("build_output.py", "a second board in the name allowed", '    if tokens != [f["token"]]:', '    if f["token"] not in tokens:'),
    ("build_output.py", "the build record not judged", '    if target != f["target"]:', "    if False:"),
    ("build_output.py", "an unknown chip passes the board row", "        row(BOARD_ROW, False, \"the chip", "        row(BOARD_ROW, True, \"the chip"),
    ("build_output.py", "the image header's magic not read", "and h[0] == 0xE9 else None", "else None"),
    ("build_output.py", "the chip read one byte later", "CHIP_ID_OFF = 12", "CHIP_ID_OFF = 13"),
    ("build_output.py", "the slot is the OBD's for both", '        slot = board_ref.BOARDS[board]["slot"]', '        slot = board_ref.BOARDS["wican_v3"]["slot"]'),
    ("build_output.py", "one byte over the slot passes", "size <= slot,", "size <= slot + 1,"),
    ("build_output.py", "the UART's number not judged", '    uart = f["uart"] is None or cfg.get("ESP_CONSOLE_UART_NUM") == f["uart"]', "    uart = True"),
    ("build_output.py", "a secondary console passes", ' and uart and on("ESP_CONSOLE_SECONDARY_NONE"),', " and uart,"),
    ("build_output.py", "the console itself not judged", '    crow("console", on(f["console"]) and uart', '    crow("console", uart'),
    ("build_output.py", "any tick passes", 'cfg.get("FREERTOS_HZ") == 1000', "True"),
    ("build_output.py", "the core options not judged", "        crow(CORES_ROW, not bad,", "        crow(CORES_ROW, True,"),
    ("build_output.py", "an unknown board passes the config rows",
     '            row(n, None, "the image\'s board is not known", ref_missing=True)', '            row(n, True, "")'),
    ("board_ref.py", "the Pro may have one core", '"options": {"FREERTOS_UNICORE": False, ', '"options": {'),
    ("board_ref.py", "the Pro may have PSRAM", '"FREERTOS_TIMER_TASK_AFFINITY_CPU0": True, "SPIRAM": False}', '"FREERTOS_TIMER_TASK_AFFINITY_CPU0": True}'),
    ("board_ref.py", "the Pro's Wi-Fi task on any core", '"ESP_WIFI_TASK_PINNED_TO_CORE_0": True,', ""),
    ("board_ref.py", "the Pro's TCP/IP task on any core", '"LWIP_TCPIP_TASK_AFFINITY_CPU0": True,', ""),
    ("elf_checks.py", "the RISC-V nm for every ELF", "NM.get(elf_machine(elf), (None, None))", "NM[243]"),
    ("elf_checks.py", "a file that is no ELF has a machine", 'and h[:4] == b"\\x7fELF" else None', "else None"),
]


def load(folder):
    """build_output.py from `folder`, with that folder's board_ref.py and elf_checks.py."""
    for m in ("board_ref", "elf_checks"):
        sys.modules.pop(m, None)
    sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location("build_output_under_test", os.path.join(folder, "build_output.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def mutants():
    base = os.path.join(SCRATCH, "m")
    files = ("build_output.py", "board_ref.py", "elf_checks.py", "build_switches.py")
    text = {}
    for f in files:
        with open(os.path.join(HERE, f), encoding="utf-8", newline="") as fh:
            text[f] = fh.read()
    killed = 0
    for n, (f, label, old, new) in enumerate([(None, "the control: the unmutated copy", "", "")] + MUTANTS):
        if f and text[f].count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, label, text[f].count(old)))
            continue
        d = os.path.join(base, "m%d" % n)
        os.makedirs(d)
        for g in files:
            with open(os.path.join(d, g), "w", encoding="utf-8", newline="") as fh:
                fh.write(text[g].replace(old, new) if g == f else text[g])
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--target", d], capture_output=True, text=True)
        fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL  ")]
        if f is None:
            if r.returncode != 0:
                print("the control does not pass, so no fault is judged:\n%s%s" % (r.stdout[-800:], r.stderr[-800:]))
                return 1
            print("PASS     m0 %s" % label)
            continue
        dead = r.returncode == 1 and fails and "Traceback" not in r.stderr      # a crash is not a kill
        killed += bool(dead)
        print("%s m%d %s  (%s)" % ("KILLED  " if dead else "SURVIVED", n, label, fails[0][6:110] if fails else r.stderr[-120:]))
    print("%d of %d killed by a check" % (killed, len(MUTANTS)))
    return 0 if killed == len(MUTANTS) else 1


def main():
    try:
        if "--mutants" in sys.argv[1:]:
            return mutants()
        cases(load(sys.argv[sys.argv.index("--target") + 1] if "--target" in sys.argv[1:] else HERE))
    finally:
        gi_paths.remove_tree(SCRATCH)
    print("%s: %d failed" % ("PASS" if not FAILS else "FAIL", len(FAILS)))
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
