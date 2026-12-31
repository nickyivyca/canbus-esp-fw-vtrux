#!/usr/bin/env python3
"""Tests build_output.py's row "none of the engine monitor's code" (spec 1 goal 2 and 12.3
item 3; user, 2026-12-29, Q167): an image without the module passes, and an image with any of
its code fails. A WiCAN Pro image whose name has `_em` (variant pro_engmon, 2026-12-30) is judged by
another row in its place: it must have the module. A WiCAN OBD image with that name fails.

Two parts:

  made-up symbols and compile records: each reading alone fails the row, ESP-IDF's own
      em_base_reg_lut does not, and what cannot be read is no reference, never a pass
  the real module: firmware/main/gi_engmon.c compiled by each board's own compiler, linked into
      a small ELF with the linker dropping unused code, as the firmware's link does, and an
      image header that carries that ELF's hash. The row is judged by check_no_engine_monitor()
      on those files. This part needs both ESP-IDF toolchains, and fails without them

  the inhibit's row, the same function on the other entry of MODULES; the row on what a module
      includes (spec 3.4), on made-up trees and on this tree; and the list of the image's modules
      (main/gm_image.h), whose every name must have its rows. All since 2026-12-31

    python3.13 -B test_engmon_row.py              # exit 0 = all pass
    python3.13 -B test_engmon_row.py --mutants    # each planted fault in a copy must fail a check

No whole firmware image is built here. Gen-inhibit tester, 2026-12-29.
"""
import hashlib
import importlib.util
import json
import os
import shutil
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
PROJECT = os.path.dirname(os.path.dirname(_bench_dir()))
MAIN = os.path.join(PROJECT, "firmware", "main")
SCRATCH = os.path.join(os.path.dirname(PROJECT), "scratch", "build-checks", "test_engmon_row", str(os.getpid()))
ROW = "none of the engine monitor's code"
IN_ROW = "the engine monitor module, in a WiCAN Pro image named for it"
FAILS = []

# Two lines as nm -a --defined-only prints them, that every image has: a source file and ESP-IDF's
# own em_ name.
CLEAN = "00000000 a gen_inhibit.c\n42001000 T app_main\n3ff1f518 A em_base_reg_lut\n"
DEPS = ["../../main/gen_inhibit.c", "../../main/gi_inhibit.c", "/x/esp-idf/components/log/log.c"]
MADE_UP = (
    ("a clean ELF and a clean record", CLEAN, DEPS, True),
    ("the module's file symbol alone", CLEAN + "00000000 a gi_engmon.c\n", DEPS, False),
    ("another file of the module", CLEAN + "00000000 a gi_engmon_page.c\n", DEPS, False),
    ("one of its functions alone", CLEAN + "42001234 T em_frame\n", DEPS, False),
    ("a static one", CLEAN + "42001234 t em_judge\n", DEPS, False),
    ("its data alone", CLEAN + "3fc01234 b em_state\n", DEPS, False),
    ("a name that starts as ESP-IDF's does", CLEAN + "42001234 T em_base_reg_lut_2\n", DEPS, False),
    ("a name with em_ inside it", CLEAN + "42001234 T item_free\n42001240 T mem_em_x\n", DEPS, True),
    ("compiled, and dropped by the linker", CLEAN, DEPS + ["../../main/gi_engmon.c"], False),
    ("compiled from another folder", CLEAN, DEPS + ["/tmp/x/gi_engmon.c"], False),
    ("only its header read", CLEAN, DEPS + ["../../main/gi_engmon.h"], True),
    ("no ELF symbols", None, DEPS, None),
    ("an empty symbol list", "", DEPS, None),
    ("no compile record", CLEAN, None, None),
    ("an empty compile record", CLEAN, [], None),
    ("no ELF symbols, and compiled", None, DEPS + ["../../main/gi_engmon.c"], False),
    ("no compile record, and linked", CLEAN + "42001234 T em_frame\n", None, False),
    ("its hook in a shared file alone", CLEAN + "4200c9a8 T gen_inhibit_apply_engmon\n", DEPS, False),
    ("a static hook in a shared file", CLEAN + "4200c9a8 t serve_engmon_request\n", DEPS, False),
)

# (what, the image's text, project_name, board, symbols, compiles, the row, the verdict)
EM_NM = CLEAN + "00000000 a gi_engmon.c\n00000000 a gi_engmon_page.c\n42001234 T em_frame\n4200c9a8 T gen_inhibit_apply_engmon\n"
EM_DEPS = DEPS + ["../../main/gi_engmon.c", "../../main/gi_engmon_page.c"]
PRO, OBD = "wican_pro", "wican_v3"
NAMED = (
    ("the Pro's image with the module, named for it", b"engine_monitor", "wican-fw_pro_man_em", PRO, EM_NM, EM_DEPS, IN_ROW, True),
    ("the token before other suffixes", b"engine_monitor", "wican-fw_pro_auto_em_uni_rt", PRO, EM_NM, EM_DEPS, IN_ROW, True),
    ("a WiCAN OBD image with the module, named for it", b"engine_monitor", "wican-fw_obd_man_em", OBD, EM_NM, EM_DEPS, IN_ROW, False),
    ("a WiCAN OBD image named for it, with none of it", b"", "wican-fw_obd_man_em", OBD, CLEAN, DEPS, IN_ROW, False),
    ("no board known", b"", "wican-fw_pro_man_em", None, EM_NM, EM_DEPS, IN_ROW, False),
    ("the Pro's image with the module, not named for it", b"engine_monitor", "wican-fw_pro_man", PRO, EM_NM, EM_DEPS, ROW, False),
    ("a name that only contains the letters", b"engine_monitor", "wican-fw_pro_demo", PRO, EM_NM, EM_DEPS, ROW, False),
    ("named for it, with none of it", b"", "wican-fw_pro_man_em", PRO, CLEAN, DEPS, IN_ROW, False),
    ("named for it, compiled and not linked", b"", "wican-fw_pro_man_em", PRO, CLEAN, EM_DEPS, IN_ROW, False),
    ("named for it, with its page alone", b"", "wican-fw_pro_man_em", PRO, CLEAN + "00000000 a gi_engmon_page.c\n", EM_DEPS, IN_ROW, False),
    ("named for it, no ELF symbols", b"", "wican-fw_pro_man_em", PRO, None, EM_DEPS, IN_ROW, None),
    ("named for it, no compile record", b"", "wican-fw_pro_man_em", PRO, EM_NM, None, IN_ROW, None),
    ("a clean image", b"gen_inhibit", "wican-fw_pro_man", PRO, CLEAN, DEPS, ROW, True),
    ("its text alone in the image", b"..engine_monitor_arm..", "wican-fw_pro_man", PRO, CLEAN, DEPS, ROW, False),
    ("an image that cannot be read", None, None, None, CLEAN, DEPS, ROW, None),
    ("the module with the other zero point, named for it", b"engine_monitor", "wican-fw_pro_man_em_z23", PRO, EM_NM, EM_DEPS, IN_ROW, True),
)

# The zero point of the cap (engine-monitor SPEC M6.3): (what, project_name, zero_defines(), the verdict)
Z21 = {"gi_engmon.c": ["2100"], "gi_engmon_diag.c": ["2100"]}
Z23 = {"gi_engmon.c": ["2300"], "gi_engmon_diag.c": ["2300"]}
ZEROS = (
    ("the default, with no mark", "wican-fw_pro_man_em", Z21, True),
    ("2300 rpm, named z23", "wican-fw_pro_man_em_z23", Z23, True),
    ("2300 rpm with no mark", "wican-fw_pro_man_em", Z23, False),
    ("named z23, with the default", "wican-fw_pro_man_em_z23", Z21, False),
    ("one file with another value", "wican-fw_pro_man_em_z23", dict(Z23, **{"gi_engmon_diag.c": ["2100"]}), False),
    ("two values on one compile", "wican-fw_pro_man_em_z23", dict(Z23, **{"gi_engmon.c": ["2100", "2300"]}), False),
    ("a mark that the spec does not have", "wican-fw_pro_man_em_z25", {"gi_engmon.c": ["2500"]}, False),
    ("two marks", "wican-fw_pro_man_em_z23_z23", Z23, False),
    ("the mark away from the module's", "wican-fw_pro_man_em_uni_z23", Z23, False),
    ("the mark on an image without the module", "wican-fw_pro_man_z23", {}, False),
    ("an image without the module", "wican-fw_obd_man", {}, True),
    ("no compile record", "wican-fw_pro_man_em_z23", {}, None),
)
COMMANDS = [{"file": "/x/main/gi_engmon.c", "command": "cc -DEM_CAP_ZERO_RPM=2300 -c gi_engmon.c"},
            {"file": "/x/main/gi_engmon_diag.c", "arguments": ["cc", "-c", "gi_engmon_diag.c"]},
            {"file": "/x/main/gi_engmon.h", "command": "cc"}, {"file": "/x/main/main.c", "command": "cc -DEM_CAP_ZERO_RPM=2300"}]

# A stand-in for the firmware: a source of its own, and with -DWITH_MODULE a call into the module.
APP = """
#include <stdint.h>
#include <stddef.h>
void *memset(void *p, int c, size_t n) { volatile char *q = p; while (n--) *q++ = (char)c; return p; }
void *memcpy(void *d, const void *s, size_t n) { volatile char *q = d; const char *r = s; while (n--) *q++ = *r++; return d; }
#ifdef WITH_MODULE
#include "gi_engmon.h"
static em_t s_m;
void app_main(void) { em_init(&s_m); em_tick(&s_m, 1); }
#else
volatile int s_x;
void app_main(void) { s_x = 1; }
#endif
"""
BOARDS = (("the WiCAN OBD's compiler", 5, 243, "riscv32-esp-elf-nm"), ("the WiCAN Pro's compiler", 9, 94, "xtensa-esp32s3-elf-nm"))


def check(label, ok, detail=""):
    print("%s  %s%s" % ("ok  " if ok else "FAIL", label, "" if ok else "  -- %s" % (str(detail)[:300],)))
    if not ok:
        FAILS.append(label)


def judge(BO, path, deps, rc=0, names=(ROW, IN_ROW)):
    """The row that check_no_engine_monitor() writes for the image, with `deps` as the paths that
    the build's record names. Everything but ninja really runs."""
    def run(argv, **kw):
        if list(argv[1:]) == ["-t", "deps"]:
            text = "x.obj: #deps %d, deps mtime 1 (VALID)\n%s\n" % (len(deps), "".join("    %s\n" % p for p in deps))
            return subprocess.CompletedProcess(argv, rc, text, "")
        return subprocess.run(argv, **kw)
    BO.rows.clear()
    BO.check_no_engine_monitor(path, run)
    got = [r for r in BO.rows if r[0] in names]
    BO.rows.clear()
    return got


def image(path, chip, elf, project=b"test"):
    """An app image's header, its descriptor's magic, and the ELF's hash where ESP-IDF puts it."""
    b = bytearray(0x200)
    b[0] = 0xE9
    struct.pack_into("<H", b, 12, chip)
    struct.pack_into("<I", b, 0x20, 0xABCD5432)
    b[0x30:0x34] = b"test"
    b[0x50:0x50 + len(project)] = project
    with open(elf, "rb") as fh:
        b[0xB0:0xD0] = hashlib.sha256(fh.read()).digest()
    with open(path, "wb") as fh:
        fh.write(b)


def real_module(BO):
    import elf_checks as EC
    env = dict(os.environ, TMPDIR=SCRATCH)
    app = os.path.join(SCRATCH, "app.c")
    with open(app, "w", encoding="utf-8") as fh:
        fh.write(APP)
    for what, chip, machine, nm_name in BOARDS:
        fake = os.path.join(SCRATCH, "machine_%d.elf" % machine)       # find_nm reads the header only
        with open(fake, "wb") as fh:
            fh.write(b"\x7fELF" + bytes(12) + struct.pack("<HH", 2, machine))
        nm = EC.find_nm(fake)
        if nm is None or os.path.basename(nm) != nm_name:
            check("%s is installed" % what, False, nm)
            continue
        gcc = nm[:-len("nm")] + "gcc"

        def build(name, sources, *flags):
            """(the image, None) or (None, why)."""
            elf = os.path.join(SCRATCH, "%s_%d.elf" % (name, machine))
            r = subprocess.run([gcc, "-Os", "-ffunction-sections", "-fdata-sections", "-ffreestanding", "-nostdlib",
                                "-Wl,--gc-sections", "-Wl,-e,app_main", "-I", MAIN, *flags, "-o", elf, *sources, "-lgcc"],
                               capture_output=True, text=True, env=env)
            if r.returncode:
                return None, r.stderr[-300:]
            image(elf[:-4] + ".bin", chip, elf)
            return elf[:-4] + ".bin", None

        module = os.path.join(MAIN, "gi_engmon.c")
        clean, why = build("clean", [app])
        on, why2 = build("on", [app, module], "-DWITH_MODULE=1")
        unused, why3 = build("unused", [app, module])
        if None in (clean, on, unused):
            check("%s builds the three files" % what, False, why or why2 or why3)
            continue
        got = judge(BO, clean, DEPS)
        check("%s: an image without the module passes" % what, [(r[0], r[1], r[3]) for r in got] == [(ROW, True, False)], got)
        got = judge(BO, on, DEPS + [module])
        check("%s: an image with the module fails" % what, [r[:2] for r in got] == [(ROW, False)], got)
        got = judge(BO, on, DEPS)
        check("%s: it fails by the ELF alone, which names the file and the functions" % what,
              [r[:2] for r in got] == [(ROW, False)] and "gi_engmon.c" in got[0][2] and "em_init" in got[0][2], got)
        # the same image, named for the module: the Pro's passes, the OBD's fails
        em = os.path.join(SCRATCH, "em_%d" % machine)
        shutil.copy(on[:-4] + ".elf", em + ".elf")
        image(em + ".bin", chip, em + ".elf", b"wican-fw_x_man_em")
        got = judge(BO, em + ".bin", DEPS + [module])
        check("%s: with the module and named for it: %s" % (what, "passes" if chip == 9 else "fails"),
              [r[:2] for r in got] == [(IN_ROW, chip == 9)], got)
        # the zero point, by the build folder's compile_commands.json
        cc = os.path.join(SCRATCH, "compile_commands.json")
        for value, want in (("2300", True), ("2100", False), (None, None)):
            if value:
                with open(cc, "w", encoding="utf-8") as fh:
                    json.dump([{"file": module, "command": "cc -DEM_CAP_ZERO_RPM=%s -c x" % value}], fh)
            image(em + ".bin", chip, em + ".elf", b"wican-fw_x_man_em_z23")
            got = judge(BO, em + ".bin", DEPS + [module], names=(BO.ZERO_ROW,))
            check("%s: named z23, compiled with %s: %s" % (what, value, want), [(r[1], r[3]) for r in got] == [(want, want is None)], got)
            if value:
                os.remove(cc)
        got = judge(BO, unused, DEPS + [module])
        check("%s: compiled in and called by nothing fails" % what, [r[:2] for r in got] == [(ROW, False)], got)
        got = judge(BO, clean, DEPS, rc=1)
        check("%s: ninja's record not readable is no reference" % what, [(r[1], r[3]) for r in got] == [(None, True)], got)
        with open(clean[:-4] + ".elf", "ab") as fh:
            fh.write(b"\x00")
        got = judge(BO, clean, DEPS)
        check("%s: another ELF beside the image is no reference" % what,
              [(r[1], r[3]) for r in got] == [(None, True)] and "not its ELF" in got[0][2], got)
        os.remove(clean[:-4] + ".elf")
        got = judge(BO, clean, DEPS)
        check("%s: no ELF beside the image is no reference" % what, [(r[1], r[3]) for r in got] == [(None, True)], got)


def main_calls_it(BO):
    """main() judges the row on an image, and says NO REF with none."""
    with open(os.path.join(BO.HERE, "build_output.py"), encoding="utf-8") as fh:
        text = fh.read()
    body = text[text.index("\ndef main():"):]
    check("main() judges the row on the image", body.count("\n        check_no_engine_monitor(b)\n") == 1)
    check("main() with no image gives the row no reference",
          body.count('row(ENGMON_ROW, None, "no image to inspect", ref_missing=True)') == 1)


# The inhibit is in every image, so it is judged by the row for an image with the module, whatever the name
INH_NM = CLEAN + "00000000 a gi_inhibit.c\n42001300 T gi_inh_arm\n"
INH = (
    ("a WiCAN OBD image with it", "wican-fw_obd_man", OBD, INH_NM, DEPS, True),
    ("a WiCAN Pro image with it and the engine monitor", "wican-fw_pro_man_em", PRO, INH_NM, DEPS, True),
    ("an image with none of it", "wican-fw_obd_man", OBD, CLEAN, ["../../main/gen_inhibit.c"], False),
    ("compiled and not linked", "wican-fw_obd_man", OBD, CLEAN, DEPS, False),
    ("its hooks alone", "wican-fw_obd_man", OBD, CLEAN + "00000000 a gi_inhibit_module.c\n", DEPS, False),
    ("no ELF symbols", "wican-fw_obd_man", OBD, None, DEPS, None),
)

# Trees for the row on what a module includes: {file: text}. BASE passes
BASE = {"gi_engmon.c": '#include <string.h>\n#include "gi_engmon.h"\n', "gi_engmon.h": "#include <stdint.h>\n",
        "gi_engmon_diag.c": '#include "gen_inhibit_core.h"\n#include "gi_diag_table.h"\n',
        "gi_engmon_module.c": '#include "gen_inhibit_core.h"\n', "gen_inhibit_core.h": '#include "gi_types.h"\n',
        "gi_types.h": "#include <stdbool.h>\n", "gi_inhibit.c": '#include "gi_inhibit.h"\n', "gi_inhibit.h": '#include "gi_types.h"\n',
        "gi_inhibit_module.c": '#include "gen_inhibit_core.h"\n#include "gi_diag_table.h"\n', "gi_diag_table.h": '#include "diag_pack.h"\n',
        "gi_signals.c": '#include "gi_types.h"\n', "gi_intercept.c": '#include "gi_types.h"\n', "gi_engmon_dev.h": "#include <stdint.h>\n",
        "gi_engmon_web.h": "", "gi_inhibit_dev.c": '#include "can.h"\n#include "esp_timer.h"\n'}
TREES = (
    ("a tree as it must be", {}, True, "7 files"),
    ("the device side of a request, with nothing bad in it", {"gi_engmon_module.c": '#include "gi_engmon_dev.h"\n'}, False, "includes gi_engmon_dev.h"),
    ("a web header, one header down", {"gen_inhibit_core.h": '#include "gi_engmon_web.h"\n'}, False, "gi_engmon_web.h through gen_inhibit_core.h"),
    ("the clock in the shared signals", {"gi_signals.c": '#include "esp_timer.h"\n'}, False, "gi_signals.c includes esp_timer.h"),
    ("the CAN port in the intercept", {"gi_intercept.c": '#include "can_port.h"\n'}, False, "gi_intercept.c includes can_port.h"),
    ("a comment that names one", {"gi_inhibit.c": '/* not\n#include "esp_timer.h"\n*/\n#include "gi_inhibit.h"\n'}, True, ""),
    ("the clock in the monitor's frames", {"gi_engmon_diag.c": '#include "esp_timer.h"\n'}, False, "gi_engmon_diag.c includes esp_timer.h"),
    ("the clock", {"gi_inhibit.c": '#include "esp_timer.h"\n'}, False, "gi_inhibit.c includes esp_timer.h"),
    ("the CAN driver, two headers down", {"gi_types.h": '#include "driver/twai.h"\n'}, False, "driver/twai.h through gi_types.h"),
    ("the board", {"gi_engmon.c": '#include "board.h"\n'}, False, "gi_engmon.c includes board.h"),
    ("the web server, behind an #if", {"gi_engmon_module.c": "#if 0\n  #  include <esp_http_server.h>\n#endif\n"}, False, "esp_http_server.h"),
    ("the flash, in the packer's table", {"gi_diag_table.h": '#include "esp_partition.h"\n'}, False, "esp_partition.h through gi_diag_table.h"),
    ("the C library's time", {"gi_inhibit.h": "#include <time.h>\n"}, False, "time.h through gi_inhibit.h"),
    ("a header by a macro", {"gi_inhibit.c": "#include WHICH\n"}, False, "a macro: WHICH"),
    ("a header no one has listed", {"gi_engmon.h": '#include "new_thing.h"\n'}, False, "new_thing.h"),
    ("a module's file gone", {"gi_inhibit_module.c": None}, None, "no gi_inhibit_module.c"),
    ("one gone and one bad", {"gi_inhibit_module.c": None, "gi_engmon.c": '#include "board.h"\n'}, False, "board.h"),
)
LISTS = (
    ("one definition for each kind of image", "#define GM_MODULES(X)     X(ENGMON) X(INHIBIT)\n#define GM_MODULES(X) X(INHIBIT)\n", ["ENGMON", "INHIBIT"]),
    ("a third module", "#define GM_MODULES(X) X(INHIBIT) X(INTERPOSER)\n", ["INHIBIT", "INTERPOSER"]),
    ("another macro with an X", "#define OTHER(X) X(NOT_ONE)\nenum { GM_MODULES(GM_PLACE) GM_N };\n", []),
)


def the_modules(BO):
    out_row, in_row = BO.module_rows(BO.MODULES["INHIBIT"])
    for label, project, board, nm_text, deps, want in INH:
        got = BO.module_row(BO.MODULES["INHIBIT"], nm_text, deps, b"", project, board)
        check("the inhibit: %s: %s" % (label, want), got[0] == in_row and got[1] is want, got)
    for label, change, want, part in TREES:
        tree = {k: v for k, v in dict(BASE, **change).items() if v is not None}
        got = BO.decides_row(tree.get)
        check("what a module includes: %s: %s" % (label, want), got[0] == BO.DECIDES_ROW and got[1] is want and part in got[2], got)
    for label, text, want in LISTS:
        check("the image's list: %s" % label, BO.listed_modules(text) == want, BO.listed_modules(text))
    # this tree, and the row for a module that no one has given its entry
    real = BO.main_text
    try:
        BO.main_text = lambda n, main=None: None
        BO.rows.clear()
        BO.check_module_sources()
        check("no tree: both rows are no reference", [(r[1], r[3]) for r in BO.rows] == [(None, True)] * 2, list(BO.rows))
        BO.main_text = lambda n, main=None: real(n, MAIN)
        for label, add, want in (("this tree", "", True), ("a module with no entry here", "\n#define GM_MODULES(X) X(NEW)\n", False),
                                 ("no list in the file", None, False)):
            text = real(BO.LIST_FILE, MAIN)
            BO.main_text = lambda n, main=None, t=text, a=add: ("" if a is None else t + a) if n == BO.LIST_FILE else real(n, MAIN)
            BO.rows.clear()
            BO.check_module_sources()
            got = {r[0]: r for r in BO.rows}
            check("%s: the list's row %s" % (label, want), got[BO.LISTED_ROW][1] is want, got[BO.LISTED_ROW])
            check("%s: each module only decides" % label, got[BO.DECIDES_ROW][1] is True, got[BO.DECIDES_ROW])
    finally:
        BO.main_text = real
        BO.rows.clear()
    with open(os.path.join(BO.HERE, "build_output.py"), encoding="utf-8") as fh:
        body = fh.read()
    check("main() judges the modules' sources", body[body.index("\ndef main():"):].count("\n    check_module_sources()\n") == 1)
    check("both modules are judged on an image", "    for mod in MODULES.values():\n        n, ok, detail = module_row(mod, text," in body)


def cases(BO):
    os.makedirs(SCRATCH, exist_ok=True)
    for label, nm_text, deps, want in MADE_UP:
        got = BO.engmon_row(nm_text, deps)
        check("made up: %s: %s" % (label, want), got[0] == ROW and got[1] is want, got)
    for label, img, project, board, nm_text, deps, want_row, want in NAMED:
        got = BO.engmon_row(nm_text, deps, img, project, board)
        check("made up: %s: %s" % (label, want), got[0] == want_row and got[1] is want, got)
    for label, project, defines, want in ZEROS:
        got = BO.zero_row(project, defines)
        check("the zero point: %s: %s" % (label, want), got[0] == BO.ZERO_ROW and got[1] is want, got)
    got = BO.zero_defines(COMMANDS)
    check("the zero point: the values are read from the module's compiles alone", got == {"gi_engmon.c": ["2300"], "gi_engmon_diag.c": ["2100"]}, got)
    the_modules(BO)
    real_module(BO)
    main_calls_it(BO)


MUTANTS = [
    ("the file symbol not judged", "        if files:\n", "        if False:\n"),
    ("only gi_engmon.c is the module", 's[-1].startswith(mod["files"])})\n        names', 's[-1] == "gi_engmon.c"})\n        names'),
    ("the functions not judged", "        if names:\n", "        if False:\n"),
    ("only the global functions judged", 'if len(s) >= 3 and s[1] != "a" and s[-1].startswith(mod["prefixes"])}',
     'if len(s) >= 3 and s[1] == "T" and s[-1].startswith(mod["prefixes"])}'),
    ("em_ anywhere in a name", 'and s[-1].startswith(mod["prefixes"])}', 'and any(x in s[-1] for x in mod["prefixes"])}'),
    ("ESP-IDF's em_ name counted", '"not_its": ("em_base_reg_lut",),', '"not_its": (),'),
    ("every name that starts as ESP-IDF's does let through", '                       - set(mod["not_its"]))',
     '                       - {s[-1] for s in syms if s and s[-1].startswith(tuple(mod["not_its"]))})'),
    ("the compile record not judged", "        if src:\n", "        if False:\n"),
    ("a header counts as code", '                      if os.path.basename(p).startswith(mod["files"]) and not p.endswith((".h", ".hpp"))})',
     '                      if os.path.basename(p).startswith(mod["files"])})'),
    ("only main/ is looked at", 'if os.path.basename(p).startswith(mod["files"]) and', 'if "main/" + mod["files"] in p and'),
    ("in a named image too, what cannot be read passes", "        return in_row, None,", "        return in_row, True,"),
    ("what cannot be read passes", "    if missing:\n        return out_row, None,", "    if missing:\n        return out_row, True,"),
    ("only a missing reading, not an empty one", "               if not x]\n    if missing:\n        return out_row",
     "               if x is None]\n    if missing:\n        return out_row"),
    ("no reference hides a finding", "    bad = []\n    if nm_text is not None:\n        syms",
     '    bad = []\n    if nm_text is None or compiled is None:\n        return out_row, None, ""\n    if nm_text is not None:\n        syms'),
    ("the hooks in shared files not judged", "        if hooks:\n", "        if False:\n"),
    ("the text in the image not judged", '    if img and mod["text"] and mod["text"] in img:\n', "    if False:\n"),
    ("an image that cannot be read passes", '("the image", img is not None))', '("the image", True))'),
    ("a WiCAN OBD image may have it", '    if mod["board"] and board != mod["board"]:\n', '    if mod["board"] and board is None:\n'),
    ("the name is enough", "    if not linked or not built:\n", "    if False:\n"),
    ("compiled is enough", "    if not linked or not built:\n", "    if not built:\n"),
    ("any file of it is the module", 's[1] == "a" and s[-1] == mod["main"] for s in syms)', 's[1] == "a" and s[-1].startswith(mod["files"]) for s in syms)'),
    ("the letters anywhere in the name", 'mod["token"] in project.split("_"))', 'mod["token"] in project)'),
    ("only the name's last token", 'mod["token"] in project.split("_"))', 'project.split("_")[-1] == mod["token"])'),
    ("the image's name not read", "img, desc and desc[1], board_of_image(path)", "img, None, board_of_image(path)"),
    ("the image's board not read", "desc and desc[1], board_of_image(path) if img else None)", 'desc and desc[1], mod["board"])'),
    ("any ELF beside the image will do", "own = hashlib.sha256(fh.read()).hexdigest() == image_hash(path)", "own = True"),
    ("nm without the file symbols", '(tools[0], "-a", "--defined-only", elf)', '(tools[0], "--defined-only", elf)'),
    ("a failed ninja is an empty, good record", "        if d.returncode != 0:\n            return None\n        out +=",
     "        out +="),
    ("no reference not marked as one", "        row(n, ok, detail, ref_missing=ok is None)", "        row(n, ok, detail)"),
    ("the zero point: no reference not marked as one", "or []))\n    row(n, ok, detail, ref_missing=ok is None)", "or []))\n    row(n, ok, detail)"),
    # the zero point (engine-monitor SPEC M6.3)
    ("the zero point: the name is not compared", "    bad = {f: v for f, v in sorted(defines.items()) if v != want}\n", "    bad = {}\n"),
    ("the zero point: one file is enough", "for f, v in sorted(defines.items()) if v != want}", "for f, v in sorted(defines.items())[:1] if v != want}"),
    ("the zero point: any mark passes", "if any(t not in ZERO_NAMES for t in marks) or", "if"),
    ("the zero point: two marks pass", " or len(marks) > 1 or", " or"),
    ("the zero point: the mark anywhere", ' or marks and tokens[tokens.index(marks[0]) - 1] != MODULES["ENGMON"]["token"]:', ":"),
    ("the zero point: no record passes", '        return ZERO_ROW, None, "cannot read', '        return ZERO_ROW, True, "cannot read'),
    ("the zero point: a mark without the module passes", "        return ZERO_ROW, not marks,", "        return ZERO_ROW, True,"),
    ("the zero point: every file's define", 'if name.startswith(MODULES["ENGMON"]["files"]) and name.endswith(".c"):', 'if name.endswith(".c"):'),
    ("the zero point: not judged on an image", "    n, ok, detail = zero_row(desc and desc[1],", "    return\n    n, ok, detail = zero_row(desc and desc[1],"),
    # the modules (spec 3.4)
    ("the monitor's frames not read", '"gi_engmon_module.c", "gi_engmon_diag.c")', '"gi_engmon_module.c")'),
    ("the inhibit's own file not wanted", '"main": "gi_inhibit.c"', '"main": "gi_inhibit_module.c"'),
    ("only the file's own includes", "                todo.append(h)\n", ""),
    ("an include in a comment counts", '        text = re.sub(r"/\\*.*?\\*/", " ", text, flags=re.S)\n', ""),
    ("an include by a macro passes", 'h = h.group(1) if h else "a macro: %s" % m.group(1).strip()', 'h = h.group(1) if h else "stdint.h"'),
    ("time.h let through", 'C_HEADERS = {"stdint.h",', 'C_HEADERS = {"time.h", "stdint.h",'),
    ("the monitor's adapter not read", '"ENGMON": ("gi_engmon.c", "gi_engmon_module.c", "gi_engmon_diag.c")', '"ENGMON": ("gi_engmon.c", "gi_engmon_diag.c")'),
    ("a header of the device side passes when it is clean", "if h.endswith(DEVICE_SIDE) or h not in", "if h not in"),
    ("the shared signals and the intercept not read", 'dict(DECIDES, **{"": DECIDES_SHARED})', "DECIDES"),
    ("a file that has gone passes", '        return DECIDES_ROW, None, "no %s in', '        return DECIDES_ROW, True, "no %s in'),
    ("a new module goes unseen", "    unknown = [m for m in names if m not in MODULES or m not in DECIDES]\n", "    unknown = []\n"),
    ("no list passes", "    row(LISTED_ROW, bool(names) and not unknown,", "    row(LISTED_ROW, not unknown,"),
    ("a missing file of a module not marked as no reference", "row(name, ok, detail, ref_missing=ok is None)", "row(name, ok, detail)"),
    ("main() does not read the sources", "    check_module_sources()\n    check_source(", "    check_source("),
    ("main() does not judge it", "        check_no_engine_monitor(b)\n", ""),
    ("main() says nothing with no image", '        row(ENGMON_ROW, None, "no image to inspect", ref_missing=True)\n', ""),
]


def load(folder):
    """build_output.py from `folder`, with that folder's own modules beside it."""
    for m in ("board_ref", "elf_checks", "build_switches"):
        sys.modules.pop(m, None)
    sys.path.insert(0, folder)
    spec = importlib.util.spec_from_file_location("build_output_under_test", os.path.join(folder, "build_output.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def mutants():
    files = ("build_output.py", "board_ref.py", "elf_checks.py", "build_switches.py")
    text = {}
    for f in files:
        with open(os.path.join(HERE, f), encoding="utf-8", newline="") as fh:
            text[f] = fh.read()
    killed = 0
    for n, (label, old, new) in enumerate([("the control: the unmutated copy", None, None)] + MUTANTS):
        if old is not None and text["build_output.py"].count(old) != 1:
            print("ERROR    m%d %s: edit matched %d times" % (n, label, text["build_output.py"].count(old)))
            continue
        d = os.path.join(SCRATCH, "m%d" % n, "test", "build_checks")     # build_switches reads ../../firmware/
        os.makedirs(d)
        os.makedirs(os.path.join(SCRATCH, "m%d" % n, "firmware"))
        shutil.copy(os.path.join(PROJECT, "firmware", "vtrux_checks.json"), os.path.join(SCRATCH, "m%d" % n, "firmware"))
        for g in files:
            with open(os.path.join(d, g), "w", encoding="utf-8", newline="") as fh:
                fh.write(text[g].replace(old, new) if old is not None and g == "build_output.py" else text[g])
        r = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--target", d], capture_output=True, text=True)
        fails = [ln for ln in r.stdout.splitlines() if ln.startswith("FAIL  ")]
        if old is None:
            if r.returncode != 0:
                print("the control does not pass, so no fault is judged:\n%s%s" % (r.stdout[-800:], r.stderr[-800:]))
                return 1
            print("PASS     m0 %s" % label)
            continue
        dead = r.returncode == 1 and fails and "Traceback" not in r.stderr      # a crash is not a kill
        killed += bool(dead)
        print("%s m%d %s  (%s)" % ("KILLED  " if dead else "SURVIVED", n, label, fails[0][6:120] if fails else r.stderr[-120:]))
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
