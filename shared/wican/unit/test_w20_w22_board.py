#!/usr/bin/env python3
"""W20 to W22: what the component takes from its board (shared/wican SPEC W10,
W20 to W22).

The implementor's self-test, not verification.

    python3.13 -B shared/wican/unit/test_w20_w22_board.py [--mutants]

  1. W20, read from every source file that CMakeLists.txt builds: each task is
     made with xTaskCreatePinnedToCore() on BOARD_CORE_NET, and none with a
     call that names no core.
  2. W10: no file of the component includes the board's board_pins.h or names
     an LED's or the Bluetooth-enable input's pin, and pins.json's list is
     empty.
  3. W22, the LEDs: wican.c's process_led() and the LED lines of wican_init()
     and wican_start(), taken out as they are, compiled with wican_board.h
     against a stand-in board that has the WiCAN OBD's LEDs and one that has
     none (and no board_led()). With them, the levels are stock's, in stock's
     order, the power LED low until the start-up ends. Without them it
     compiles, and does nothing.
  4. W22, the supply voltage: sleep_mode.c's read_ss_adc_voltage(), taken out
     as it is, run on the WiCAN OBD's values and on the WiCAN Pro's. On the
     OBD's, every reading from 0 to 3300 mV gives the bits that stock's own
     formula gives. The channel read is the board's.
  5. W21: config_server.c's mount, taken out as it is, compiled for a board
     with SPIFFS and for one with FAT: each mounts its own, at the board's
     mount point, with formatting on a failed mount, and FAT the partition
     named storage. A FAT board's build without long file names stops.

--mutants is its can-fail: each edit in MUTANTS, made to a copy of the
component, must fail the run on the copy, and the unmutated copy must pass.

The build goes in this run's own folder, scratch/wican-unit-w20/<pid>/ at the
worktree's root, removed when the run ends. Exit 0 pass, 1 fail, 2 refused.
"""
import json
import os
import re
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
WICAN = os.path.normpath(os.path.join(HERE, ".."))


class Refused(Exception):
    pass


def braces(src, start):
    i = src.index("{", start)
    depth = 0
    while True:
        c = src[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1


def func(src, name, f):
    m = re.search(r"^[A-Za-z_][^\n;{}()]*\b%s\s*\([^;{}]*\)\s*\{" % re.escape(name), src, re.M)
    if not m:
        raise Refused("%s has no function %s()" % (f, name))
    return src[m.start():braces(src, m.start())] + "\n"


def between(src, first, last, f):
    a = src.find(first)
    b = src.find(last, a)
    if a < 0 or b < 0:
        raise Refused("%s has no text from %r to %r" % (f, first, last))
    return src[a:b]


def no_comments(src):
    """The source with its comments blanked, line numbers kept."""
    return re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), src, flags=re.S)


# Stand-in boards: the WiCAN OBD's values, and the WiCAN Pro's.
BOARD_OBD = r"""
#include <stdbool.h>
typedef int esp_err_t;
typedef enum { BOARD_LED_CONNECTED, BOARD_LED_ACTIVE, BOARD_LED_POWER } board_led_t;
esp_err_t board_led(board_led_t led, bool on);
#define BOARD_HAS_WICAN_LEDS 1
#define BOARD_CORE_NET 0
#define BOARD_FS_FAT 0
#define FS_MOUNT_POINT "/spiffs"
#define BOARD_SUPPLY_ADC_UNIT ADC_UNIT_1
#define BOARD_SUPPLY_ADC_CHANNEL ADC_CHANNEL_4
#define BOARD_SUPPLY_RATIO_NUM 116
#define BOARD_SUPPLY_RATIO_DEN 16
"""
BOARD_PRO = r"""
#include <stdbool.h>
typedef int esp_err_t;
#define BOARD_HAS_WICAN_LEDS 0
#define BOARD_CORE_NET 0
#define BOARD_FS_FAT 1
#define FS_MOUNT_POINT "/fatfs"
#define BOARD_SUPPLY_ADC_UNIT ADC_UNIT_1
#define BOARD_SUPPLY_ADC_CHANNEL ADC_CHANNEL_3
#define BOARD_SUPPLY_RATIO_NUM 11
#define BOARD_SUPPLY_RATIO_DEN 1
"""

COMMON = r"""
#include <stdint.h>
#include <stdio.h>
#include <inttypes.h>
#include <string.h>
#include <math.h>
#include "wican_board.h"
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_INVALID_ARG 0x102
#define ESP_ERR_INVALID_STATE 0x103
#define ESP_ERR_NOT_FOUND 0x105
#define ESP_ERROR_CHECK(x) (void)(x)
#define TAG "t"
#define ESP_LOGI(tag, ...) do { if (0) printf(__VA_ARGS__); } while (0)
#define ESP_LOGE(tag, ...) do { if (0) printf(__VA_ARGS__); } while (0)
static const char *esp_err_to_name(esp_err_t e) { (void)e; return "err"; }
"""

LED_MAIN = r"""
static int64_t g_now = 1000000;
static int64_t esp_timer_get_time(void) { return g_now; }
static bool g_enabled = true;
static bool can_is_enabled(void) { return g_enabled; }
#if BOARD_HAS_WICAN_LEDS
esp_err_t board_led(board_led_t led, bool on)
{
    printf("%c%d ", led == BOARD_LED_CONNECTED ? 'c' : led == BOARD_LED_ACTIVE ? 'a' : 'p', on);
    return ESP_OK;
}
#endif
@PROCESS_LED@
int main(void)
{
    @INIT@
    printf("| ");
    @START@
    printf("| ");
    process_led(true); g_now += 5000;       /* lit; within 20 ms, held */
    process_led(false); g_now += 30000;
    process_led(false); g_now += 30000;     /* then out */
    g_enabled = false;
    process_led(true);                      /* the bus down: out */
    printf("\n");
    return 0;
}
"""
LEDS_OBD = "p0 c1 a1 | p1 | a0 a1 a1 "
LEDS_NONE = "| | "

ADC_MAIN = r"""
typedef enum { ADC_CHANNEL_3 = 3, ADC_CHANNEL_4 = 4 } adc_channel_t;
#define pdMS_TO_TICKS(x) (x)
static void vTaskDelay(int t) { (void)t; }
static bool calibrated = true;
static void *adc_handle, *adc1_cali_chan0_handle;
static int g_mv, g_chan = -1;
static esp_err_t adc_oneshot_read(void *h, adc_channel_t c, int *raw) { (void)h; g_chan = c; *raw = 1; return ESP_OK; }
static esp_err_t adc_cali_raw_to_voltage(void *h, int raw, int *mv) { (void)h; (void)raw; *mv = g_mv; return ESP_OK; }
@CHANNEL@
@READ@
int main(void)
{
    int differ = 0;
    for (g_mv = 0; g_mv <= 3300; g_mv++)
    {
        float got = -1;
        if (read_ss_adc_voltage(&got) != ESP_OK) { return 1; }
        /* stock's, for WICAN_V300 */
        float want = 0;
        want = (g_mv*116)/(16*1000.0f);
        want = roundf(want * 10.0f) / 10.0f;
        if (memcmp(&got, &want, sizeof(got)) != 0) { differ++; }
    }
    float at;
    g_mv = 1273;
    read_ss_adc_voltage(&at);
    printf("channel=%d differ=%d at1273=%.1f\n", g_chan, differ, (double)at);
    return 0;
}
"""

FS_MAIN = r"""
typedef int wl_handle_t;
#define WL_INVALID_HANDLE -1
typedef struct { bool format_if_mount_failed; int max_files; size_t allocation_unit_size;
                 bool disk_status_check_enable; bool use_one_fat; } esp_vfs_fat_mount_config_t;
typedef struct { const char *base_path; const char *partition_label; size_t max_files;
                 bool format_if_mount_failed; } esp_vfs_spiffs_conf_t;
__attribute__((unused)) static esp_err_t esp_vfs_fat_spiflash_mount_rw_wl(const char *base,
    const char *label, const esp_vfs_fat_mount_config_t *c, wl_handle_t *wl)
{
    *wl = 0;
    printf("fat %s %s files=%d format=%d\n", base, label, c->max_files, c->format_if_mount_failed);
    return ESP_OK;
}
__attribute__((unused)) static esp_err_t esp_vfs_fat_info(const char *base, uint64_t *total, uint64_t *left)
{ (void)base; *total = 2; *left = 1; return ESP_OK; }
__attribute__((unused)) static esp_err_t esp_vfs_spiffs_register(const esp_vfs_spiffs_conf_t *c)
{
    printf("spiffs %s %s files=%d format=%d\n", c->base_path, c->partition_label ? c->partition_label : "any",
           (int)c->max_files, c->format_if_mount_failed);
    return ESP_OK;
}
__attribute__((unused)) static esp_err_t esp_spiffs_info(const char *l, size_t *total, size_t *used)
{ (void)l; *total = 2; *used = 1; return ESP_OK; }
@FAT@
static uint8_t esp_spiffs_flag = 0;
int main(void)
{
    @MOUNT@
    }
    return 0;
}
"""


def build(work, name, board, text, extra=()):
    """(compiled, the program's output or the compiler's)."""
    d = os.path.join(work, name)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "board.h"), "w", encoding="utf-8") as fh:
        fh.write("#pragma once\n" + board)
    c = os.path.join(d, "t.c")
    with open(c, "w", encoding="utf-8") as fh:
        fh.write(text)
    exe = os.path.join(d, "t")
    p = subprocess.run(["gcc", "-std=gnu11", "-O1", "-Wall", "-Werror", "-Wno-unused-function",
                        "-Wno-format",      # a 32-bit chip's formats, on a 64-bit host
                        "-I" + d, "-I" + work, *extra, "-o", exe, c, "-lm"],
                       capture_output=True, text=True)
    if p.returncode:
        return False, p.stderr
    p = subprocess.run([exe], capture_output=True, text=True)
    return True, p.stdout if p.returncode == 0 else "exit %d %s" % (p.returncode, p.stdout)


def run(folder, work):
    os.makedirs(work)
    src = {}
    for f in os.listdir(folder):
        if f.endswith((".c", ".h")) or f in ("CMakeLists.txt", "pins.json"):
            with open(os.path.join(folder, f), encoding="utf-8") as fh:
                src[f] = fh.read()
    shutil.copy(os.path.join(folder, "wican_board.h"), work)
    ok = True

    def check(cond, text):
        nonlocal ok
        print("%s %s" % ("ok  " if cond else "FAIL", text))
        ok = ok and cond

    # 1. The tasks.
    m = re.search(r'^set\(srcs ([^)]*)\)', src["CMakeLists.txt"], re.M)
    built = re.findall(r'"([^"]+\.c)"', m.group(1)) if m else []
    tasks, wrong = 0, []
    for f in built:
        code = no_comments(src[f])
        for c in re.finditer(r"\b(xTaskCreate\w*)\s*\(", code):
            args = code[c.end():code.index(";", c.end())]
            tasks += 1
            if c.group(1) != "xTaskCreatePinnedToCore" or not re.search(r",\s*BOARD_CORE_NET\s*\)\s*$", args):
                wrong.append("%s:%d" % (f, code.count("\n", 0, c.start()) + 1))
    check(len(built) == 14 and tasks == 13 and not wrong,
          "W20: %d tasks in %d built files, each pinned to BOARD_CORE_NET %s" % (tasks, len(built), wrong or ""))

    # 2. The pins.
    pins = re.compile(r'#include\s*"board_pins\.h"|\b\w*LED_GPIO_NUM\b|\bBLE_EN_PIN_NUM\b')
    using = sorted(f for f, s in src.items() if f.endswith((".c", ".h")) and pins.search(no_comments(s)))
    check(not using, "W10: no file goes by pin %s" % (using or ""))
    check(json.loads(src["pins.json"]) == {"files_using_pins": []}, "W10: pins.json's list is empty")

    # 3. The LEDs.
    w = src["wican.c"]
    leds = re.compile(r"^\s*(wican_led\(WICAN_LED_\w+, \d\);)", re.M)
    text = COMMON + LED_MAIN.replace("@PROCESS_LED@", func(w, "process_led", "wican.c")) \
        .replace("@INIT@", " ".join(leds.findall(func(w, "wican_init", "wican.c")))) \
        .replace("@START@", " ".join(leds.findall(func(w, "wican_start", "wican.c"))))
    for name, board, want in (("the OBD's LEDs", BOARD_OBD, LEDS_OBD), ("no LEDs", BOARD_PRO, LEDS_NONE)):
        built_ok, out = build(work, "led", board, text)
        check(built_ok and out.strip("\n") == want,
              "W22: a board with %s: %s" % (name, out.strip("\n")[-600:] or "(nothing)"))

    # 4. The supply voltage.
    s = src["sleep_mode.c"]
    text = COMMON + ADC_MAIN.replace("@CHANNEL@", between(s, "static adc_channel_t voltage_adc_ch", "\n", "sleep_mode.c")) \
        .replace("@READ@", func(s, "read_ss_adc_voltage", "sleep_mode.c"))
    for name, board, want in (
            ("OBD", BOARD_OBD, r"channel=4 differ=0 at1273=9\.2"),
            ("Pro", BOARD_PRO, r"channel=3 differ=\d+ at1273=14\.0")):
        built_ok, out = build(work, "adc", board, text)
        check(built_ok and re.fullmatch(want, out.strip()) is not None,
              "W22: the %s's voltage: %s" % (name, out.strip()[-600:]))

    # 5. The file system.
    c = src["config_server.c"]
    fat = func(c, "config_server_mount_fat", "config_server.c")
    text = COMMON + FS_MAIN.replace("@FAT@", "#if BOARD_FS_FAT\n" + fat + "#endif\n") \
        .replace("@MOUNT@", between(c, "if(esp_spiffs_flag == 0)", "// Use POSIX", "config_server.c"))
    for name, board, want in (("SPIFFS", BOARD_OBD, "spiffs /spiffs any files=5 format=1"),
                              ("FAT", BOARD_PRO, "fat /fatfs storage files=5 format=1")):
        built_ok, out = build(work, "fs", board, text)
        check(built_ok and out.strip() == want, "W21: a board with %s: %s" % (name, out.strip()[-600:]))
    guard = between(c, "#if BOARD_FS_FAT\n#include <inttypes.h>", "#define WIFI_CONNECTED_BIT", "config_server.c")
    open(os.path.join(work, "esp_vfs_fat.h"), "w", encoding="utf-8").close()
    text = '#include "wican_board.h"\n' + guard + "\nint main(void) { return 0; }\n"
    got = [build(work, "lfn", b, text, x)[0] for b, x in (
        (BOARD_PRO, ()), (BOARD_PRO, ("-DCONFIG_FATFS_LFN_HEAP=1",)),
        (BOARD_PRO, ("-DCONFIG_FATFS_LFN_STACK=1",)), (BOARD_OBD, ()))]
    check(got == [False, True, True, True], "W21: FAT without long file names stops the build, and only that: %s" % got)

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


MUTANTS = [
    ("a task with no core", "sleep_mode.c",
     "xTaskCreatePinnedToCore(adc_task, \"adc_task\", 4096, (void*)AF_INET, 5, NULL, BOARD_CORE_NET);",
     "xTaskCreate(adc_task, \"adc_task\", 4096, (void*)AF_INET, 5, NULL);"),
    ("a task on the CAN core", "wican.c",
     "can_rx_task, \"can_rx_task\", 1024*3, (void*)AF_INET, 5, NULL, BOARD_CORE_NET);",
     "can_rx_task, \"can_rx_task\", 1024*3, (void*)AF_INET, 5, NULL, BOARD_CORE_CAN);"),
    ("the pins again", "wican.c", '#include "wican_board.h"\n', '#include "wican_board.h"\n#include "board_pins.h"\n'),
    ("the list not emptied", "pins.json", "[]", '["wican.c"]'),
    ("an LED lit at the wrong level", "wican.c",
     "	{\n		wican_led(WICAN_LED_ACTIVE, 0);", "	{\n		wican_led(WICAN_LED_ACTIVE, 1);"),
    ("the power LED lit at once", "wican.c",
     "	wican_led(WICAN_LED_POWER, 0);", "	wican_led(WICAN_LED_POWER, 1);"),
    ("a board without LEDs is asked for one", "wican_board.h",
     "#if BOARD_HAS_WICAN_LEDS\n    (void)board_led", "#if 1\n    (void)board_led"),
    ("no LED on any board", "wican_board.h",
     "#if BOARD_HAS_WICAN_LEDS\n    (void)board_led", "#if 0\n    (void)board_led"),
    ("the OBD's channel on every board", "sleep_mode.c",
     "voltage_adc_ch = BOARD_SUPPLY_ADC_CHANNEL;", "voltage_adc_ch = ADC_CHANNEL_4;"),
    ("the OBD's ratio on every board", "sleep_mode.c",
     "(avg_voltage*BOARD_SUPPLY_RATIO_NUM)/(BOARD_SUPPLY_RATIO_DEN*1000.0f)", "(avg_voltage*116)/(16*1000.0f)"),
    ("the ratio worked out first", "sleep_mode.c",
     "(avg_voltage*BOARD_SUPPLY_RATIO_NUM)/(BOARD_SUPPLY_RATIO_DEN*1000.0f)",
     "avg_voltage*(BOARD_SUPPLY_RATIO_NUM/BOARD_SUPPLY_RATIO_DEN)/1000.0f"),
    ("SPIFFS on every board", "config_server.c",
     "#if BOARD_FS_FAT\n		config_server_mount_fat();", "#if 0\n		config_server_mount_fat();"),
    ("FAT not formatted when it does not mount", "config_server.c",
     "		.format_if_mount_failed = true,\n		.max_files = 5,\n",
     "		.format_if_mount_failed = false,\n		.max_files = 5,\n"),
    ("another partition", "config_server.c", '(FS_MOUNT_POINT, "storage", &conf', '(FS_MOUNT_POINT, "spiffs", &conf'),
    ("FAT without long names is built", "config_server.c",
     "#if !CONFIG_FATFS_LFN_HEAP && !CONFIG_FATFS_LFN_STACK\n", "#if 0\n"),
]


def can_fail():
    base = os.path.join(ROOT, "scratch", "wican-unit-w20-mutants", str(os.getpid()))
    bad = 0
    files = [f for f in os.listdir(WICAN) if os.path.isfile(os.path.join(WICAN, f))]
    try:
        for n, (name, f, old, new) in enumerate([("control", None, None, None)] + MUTANTS):
            remove_tree(base)
            os.makedirs(base)
            for g in files:
                shutil.copy(os.path.join(WICAN, g), base)
            if old is not None:
                p = os.path.join(base, f)
                with open(p, encoding="utf-8", newline="") as fh:
                    text = fh.read()
                if text.count(old) != 1:
                    print("ERROR    m%d %s: its text occurs %d times in %s" % (n, name, text.count(old), f))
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
                print((p.stdout + p.stderr)[-1500:])
        print("can-fail: %d mutants; %s" % (len(MUTANTS), "FAIL" if bad else "PASS, each one killed"))
        return 1 if bad else 0
    finally:
        remove_tree(base)


def main(folder=WICAN):
    work = os.path.join(ROOT, "scratch", "wican-unit-w20", str(os.getpid()))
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
        print("usage: test_w20_w22_board.py [--mutants]")
        sys.exit(2)
    sys.exit(main())
