#!/usr/bin/env python3
"""The compile-time values of each board's board.h (shared/boards SPEC B5, B12).

The implementor's self-test, not verification.

    python3.13 -B shared/boards/unit/test_board_h.py [--mutants]

Each board's real include/board.h is compiled on the host, in C and in C++,
against stand-ins for ESP-IDF's headers, as an image with one core and as one
with two, and its macros are printed and compared with the spec:
  - the network core and the CAN core (B12): 0 and 1 on x2 and wican_pro, 0
    and 0 in an image with one core, and always 0 and 0 on wican_v3;
  - the supply voltage input's unit, channel and ratio on the two WiCANs, and
    none on x2 (sections 2 to 4). On wican_pro the channel must be GPIO4's, by
    ESP-IDF's own pin table, if an ESP-IDF v5.4.2 is there (IDF_PATH, or
    ~/esp/esp-idf-v5.4.2);
  - the WiCANs' per-model values: the mount point, the file system, the
    hotspot's address and netmask, and whether the board has the WiCAN OBD's
    LEDs and the Pro's OBD co-processor.

--mutants is its can-fail: each edit in MUTANTS, made to a copy of the
headers, must fail the run on the copy, and the unmutated copy must pass.

The build goes in this run's own folder, scratch/boards-unit/<pid>/ at the
worktree's root, removed when the run ends. Exit 0 pass, 1 fail, 2 refused.
"""
import os
import re
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
BOARDS = os.path.normpath(os.path.join(HERE, ".."))
NAMES = ("wican_v3", "x2", "wican_pro")

STANDINS = {
    "esp_err.h": "typedef int esp_err_t;\n",
    "hal/gpio_types.h": "typedef int gpio_num_t;\n",
    "hal/spi_types.h": "typedef int spi_host_device_t;\n",
}

# Each macro, and how to print it; one the board does not define prints none.
INTS = ("BOARD_CORE_NET", "BOARD_CORE_CAN", "BOARD_SUPPLY_ADC_UNIT", "BOARD_SUPPLY_ADC_CHANNEL",
        "BOARD_SUPPLY_RATIO_NUM", "BOARD_SUPPLY_RATIO_DEN", "BOARD_HAS_WICAN_LEDS",
        "BOARD_HAS_OBD_RESET", "BOARD_FS_FAT")
STRS = ("FS_MOUNT_POINT", "BOARD_AP_IP_ADDR", "BOARD_AP_NETMASK")

# hal/adc_types.h's enums, as values that no other macro here has.
ADC = {"ADC_UNIT_1": 1001, "ADC_UNIT_2": 1002}
ADC.update({"ADC_CHANNEL_%d" % n: 2000 + n for n in range(10)})

WICAN_AP = {"BOARD_AP_IP_ADDR": "192.168.80.1", "BOARD_AP_NETMASK": "255.255.255.0"}
WANT = {
    "wican_v3": dict(WICAN_AP, BOARD_SUPPLY_ADC_UNIT=1001, BOARD_SUPPLY_ADC_CHANNEL=2004,
                     BOARD_SUPPLY_RATIO_NUM=116, BOARD_SUPPLY_RATIO_DEN=16,
                     BOARD_HAS_WICAN_LEDS=1, BOARD_HAS_OBD_RESET=0, BOARD_FS_FAT=0,
                     FS_MOUNT_POINT="/spiffs"),
    "x2": {},
    "wican_pro": dict(WICAN_AP, BOARD_SUPPLY_ADC_UNIT=1001, BOARD_SUPPLY_ADC_CHANNEL=2003,
                      BOARD_SUPPLY_RATIO_NUM=11, BOARD_SUPPLY_RATIO_DEN=1,
                      BOARD_HAS_WICAN_LEDS=0, BOARD_HAS_OBD_RESET=1, BOARD_FS_FAT=1,
                      FS_MOUNT_POINT="/fatfs"),
}


class Refused(Exception):
    pass


def cores(board, unicore):
    """(BOARD_CORE_NET, BOARD_CORE_CAN), by B12."""
    return (0, 0) if unicore or board == "wican_v3" else (0, 1)


def source():
    s = '#include "board.h"\n#include <stdio.h>\nenum { %s };\nint main(void)\n{\n' % (
        ", ".join("%s = %d" % kv for kv in ADC.items()))
    for names, fmt, cast in ((INTS, "%d", "(int)"), (STRS, "%s", "")):
        for n in names:
            s += '#ifdef %s\n    printf("%s=%s\\n", %s(%s));\n#endif\n' % (n, n, fmt, cast, n)
    return s + "    return 0;\n}\n"


def values(folder, board, unicore, cxx, work):
    """The board's macros, read from a program built with its header."""
    inc = os.path.join(work, "one" if unicore else "two")
    for name, text in dict(STANDINS, **{
            "sdkconfig.h": "#define CONFIG_FREERTOS_UNICORE 1\n" if unicore else "\n"}).items():
        os.makedirs(os.path.dirname(os.path.join(inc, name)), exist_ok=True)
        with open(os.path.join(inc, name), "w", encoding="utf-8") as fh:
            fh.write("#pragma once\n" + text)
    src = os.path.join(work, "t.cpp" if cxx else "t.c")
    with open(src, "w", encoding="utf-8") as fh:
        fh.write(source())
    exe = os.path.join(work, "t")
    cc = ["g++", "-std=gnu++17"] if cxx else ["gcc", "-std=gnu11"]
    p = subprocess.run(cc + ["-Wall", "-Wextra", "-Werror", "-I" + inc,
                             "-I" + os.path.join(folder, board, "include"), "-o", exe, src],
                       capture_output=True, text=True)
    if p.returncode:
        raise Refused("%s's board.h did not build:\n%s" % (board, p.stderr[-3000:]))
    out = subprocess.run([exe], capture_output=True, text=True).stdout
    got = dict(line.split("=", 1) for line in out.splitlines())
    return {k: int(v) if k in INTS else v for k, v in got.items()}


def gpio_of_adc1(chip, channel):
    """The GPIO of an ADC1 channel, by ESP-IDF v5.4.2's table; None without one."""
    idf = os.environ.get("IDF_PATH") or os.path.expanduser("~/esp/esp-idf-v5.4.2")
    p = os.path.join(idf, "components", "soc", chip, "include", "soc", "adc_channel.h")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as fh:
        m = re.search(r"#define ADC1_CHANNEL_%d_GPIO_NUM\s+(\d+)" % channel, fh.read())
    return int(m.group(1)) if m else -1


def run(folder, work):
    ok = True
    os.makedirs(work)

    def check(cond, text):
        nonlocal ok
        print("%s %s" % ("ok  " if cond else "FAIL", text))
        ok = ok and cond

    for board in NAMES:
        for unicore in (False, True):
            net, can = cores(board, unicore)
            want = dict(WANT[board], BOARD_CORE_NET=net, BOARD_CORE_CAN=can)
            for cxx in (False, True):
                got = values(folder, board, unicore, cxx, work)
                diff = ["%s is %r, not %r" % (k, got.get(k), want.get(k))
                        for k in INTS + STRS if got.get(k) != want.get(k)]
                check(not diff, "%s, %s, %s: %s" % (
                    board, "one core" if unicore else "two cores", "C++" if cxx else "C",
                    "; ".join(diff) or "the spec's values, cores %d and %d" % (net, can)))
        # The Pro's channel, by its pin (section 4: GPIO4).
        if board == "wican_pro":
            ch = got.get("BOARD_SUPPLY_ADC_CHANNEL", 2000) - 2000
            gpio = gpio_of_adc1("esp32s3", ch)
            if gpio is None:
                print("skip wican_pro: no ESP-IDF v5.4.2 to look its channel's pin up in")
            else:
                check(gpio == 4, "wican_pro: ADC1 channel %d is GPIO%d" % (ch, gpio))
    print("RESULT: %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 1


def remove_tree(p):
    def retry(fn, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            fn(path)
        except OSError as e:
            print("could not remove %s: %s" % (path, e))
    if os.path.lexists(p):
        shutil.rmtree(p, onexc=retry)
    if os.path.lexists(p):
        print("LEFT BEHIND: %s" % p)


ONE_OR_TWO = "#if CONFIG_FREERTOS_UNICORE\n#define BOARD_CORE_CAN              0\n#else\n"
MUTANTS = [
    ("x2: the CAN core is 1 in a one-core image", "x2",
     ONE_OR_TWO, ONE_OR_TWO.replace("CAN              0", "CAN              1")),
    ("wican_pro: the CAN core is 1 in a one-core image", "wican_pro",
     ONE_OR_TWO, ONE_OR_TWO.replace("CAN              0", "CAN              1")),
    ("wican_pro: sdkconfig.h is not included", "wican_pro", '#include "sdkconfig.h"\n', ""),
    ("x2: both on core 0", "x2",
     "#define BOARD_CORE_CAN              1\n", "#define BOARD_CORE_CAN              0\n"),
    ("wican_v3: the CAN core is 1", "wican_v3",
     "#define BOARD_CORE_CAN              0\n", "#define BOARD_CORE_CAN              1\n"),
    ("wican_pro: the OBD's channel", "wican_pro", "ADC_CHANNEL_3\n", "ADC_CHANNEL_4\n"),
    ("wican_pro: the OBD's ratio", "wican_pro",
     "#define BOARD_SUPPLY_RATIO_NUM      11\n#define BOARD_SUPPLY_RATIO_DEN      1\n",
     "#define BOARD_SUPPLY_RATIO_NUM      116\n#define BOARD_SUPPLY_RATIO_DEN      16\n"),
    ("wican_v3: the ratio upside down", "wican_v3",
     "#define BOARD_SUPPLY_RATIO_NUM      116\n#define BOARD_SUPPLY_RATIO_DEN      16\n",
     "#define BOARD_SUPPLY_RATIO_NUM      16\n#define BOARD_SUPPLY_RATIO_DEN      116\n"),
    ("wican_pro: SPIFFS", "wican_pro",
     "#define BOARD_FS_FAT                1", "#define BOARD_FS_FAT                0"),
    ("wican_pro: the OBD's LEDs", "wican_pro",
     "#define BOARD_HAS_WICAN_LEDS        0", "#define BOARD_HAS_WICAN_LEDS        1"),
    ("wican_pro: no co-processor reset", "wican_pro",
     "#define BOARD_HAS_OBD_RESET         1", "#define BOARD_HAS_OBD_RESET         0"),
]


def can_fail():
    base = os.path.join(ROOT, "scratch", "boards-unit-mutants", str(os.getpid()))
    bad = 0
    try:
        for n, (name, board, old, new) in enumerate([("control", None, None, None)] + MUTANTS):
            remove_tree(base)
            for b in NAMES:
                shutil.copytree(os.path.join(BOARDS, b, "include"), os.path.join(base, b, "include"))
            if old is not None:
                p = os.path.join(base, board, "include", "board.h")
                with open(p, encoding="utf-8", newline="") as fh:
                    text = fh.read()
                if text.count(old) != 1:
                    print("ERROR    m%d %s: its text occurs %d times" % (n, name, text.count(old)))
                    bad += 1
                    continue
                with open(p, "w", encoding="utf-8", newline="") as fh:
                    fh.write(text.replace(old, new))
            p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--dir", base],
                               capture_output=True, text=True)
            want = 0 if old is None else 1
            print("%s m%d %s (exit %d)" % ("ok      " if p.returncode == want else "WRONG   ",
                                            n, name, p.returncode))
            if p.returncode != want:
                bad += 1
                print(p.stdout[-1500:])
        print("can-fail: %d mutants; %s" % (len(MUTANTS), "FAIL" if bad else "PASS, each one killed"))
        return 1 if bad else 0
    finally:
        remove_tree(base)


def main(folder=BOARDS):
    work = os.path.join(ROOT, "scratch", "boards-unit", str(os.getpid()))
    try:
        return run(folder, work)
    except Refused as e:
        print("REFUSED: %s" % e)
        return 2
    finally:
        remove_tree(work)


if __name__ == "__main__":
    if sys.argv[1:] == ["--mutants"]:
        sys.exit(can_fail())
    if len(sys.argv) == 3 and sys.argv[1] == "--dir":
        sys.exit(main(sys.argv[2]))
    if sys.argv[1:]:
        print("usage: test_board_h.py [--mutants]")
        sys.exit(2)
    sys.exit(main())
