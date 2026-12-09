#!/usr/bin/env python3
"""W19: station mode is a build switch (shared/wican SPEC W19).

The implementor's self-test, not verification.

    python3.13 -B shared/wican/unit/test_w19_station.py [--mutants]

Three checks on the component beside this folder:
  1. Runtime: wican.c's wican_wifi_start(), taken out as it is, is compiled on
     the host against stand-ins for the config server's getters and for
     vtrux/web_ota's wifi_network_init(), which records the settings it is
     handed. Built with WICAN_FEATURE_STATION=1 and with =0, each run with
     the stored wifi_mode at "AP" and at "APStation":
       on:  "APStation" enables the station, "AP" does not (upstream);
       off: neither enables the station, so the access point stays up
            whatever wifi_mode says.
  2. CMakeLists.txt: WICAN_FEATURE_STATION defaults to ON when the project
     sets nothing, and is among the switches forwarded to the C code as 1 or
     0.
  3. wican_features.h: a file that includes it with the four feature switches
     and WICAN_SLCAN_COMMANDS defined, but not WICAN_FEATURE_STATION, does
     not compile; with it defined, it does.

--mutants is its can-fail: each edit in MUTANTS, made to a copy of the
component's three files, must fail the run on the copy, and the unmutated
copy must pass.

The build goes in this run's own folder, scratch/wican-unit-w19/<pid>/ at the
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
WICAN = os.path.normpath(os.path.join(HERE, ".."))
FILES = ("wican.c", "CMakeLists.txt", "wican_features.h")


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


def func(src, name):
    m = re.search(r"^[A-Za-z_][^\n;{}()]*\b%s\s*\([^;{}]*\)\s*\{" % re.escape(name), src, re.M)
    if not m:
        raise Refused("wican.c has no function %s()" % name)
    return src[m.start():braces(src, m.start())] + "\n"


PRELUDE = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef int esp_err_t;
#define ESP_OK 0
#define ESP_ERROR_CHECK(x) (void)(x)
#define ESP_MAC_WIFI_SOFTAP 1
typedef enum { WIFI_AUTH_WPA2_PSK = 3, WIFI_AUTH_WPA3_PSK = 6 } wifi_auth_mode_t;
#define WIFI_WPA3_PSK 1
#define AP_MODE 0
#define APSTA_MODE 1
#define BOARD_AP_IP_ADDR "192.168.80.1"
#define BOARD_AP_NETMASK "255.255.255.0"
#define portMAX_DELAY 0xFFFFFFFFu
#define DEV_AWAKE_BIT 1
typedef struct
{
    const char *ap_ssid; const char *ap_password; uint8_t ap_channel;
    const char *ap_ip; const char *ap_netmask; bool sta_enabled;
    const char *sta_ssid; const char *sta_password; wifi_auth_mode_t sta_auth_threshold;
    bool ap_auto_disable; bool power_save; const char *hostname;
    void (*sta_got_ip)(const char *ip); void (*wait_awake)(void);
} wifi_network_settings_t;

static int g_stored_mode;
static int g_inits;
static bool g_sta_enabled;
static esp_err_t esp_read_mac(uint8_t *mac, int type) { (void)type; memset(mac, 0x11, 6); return ESP_OK; }
static int8_t config_server_get_ap_ch(void) { return -1; }
static char *config_server_get_ap_pass(void) { return "ap"; }
static int8_t config_server_get_wifi_mode(void) { return (int8_t)g_stored_mode; }
static char *config_server_get_sta_ssid(void) { return "sta"; }
static char *config_server_get_sta_pass(void) { return "sta"; }
static int8_t config_server_get_sta_security(void) { return 0; }
static int8_t config_server_get_ap_auto_disable(void) { return 1; }
static int8_t config_server_get_ble_config(void) { return 0; }
static void wican_wifi_sta_got_ip(const char *ip) { (void)ip; }
static void wican_wifi_wait_awake(void) { }
static void wifi_network_init(const wifi_network_settings_t *s) { g_inits++; g_sta_enabled = s->sta_enabled; }
"""

MAIN = r"""
int main(void)
{
    g_stored_mode = AP_MODE;
    wican_wifi_start();
    const int ap = g_sta_enabled ? 1 : 0;
    g_stored_mode = APSTA_MODE;
    wican_wifi_start();
    const int apsta = g_sta_enabled ? 1 : 0;
    printf("inits=%d ap=%d apsta=%d\n", g_inits, ap, apsta);
    return 0;
}
"""


def runtime(src, station, work):
    c = os.path.join(work, "w19_%d.c" % station)
    with open(c, "w", encoding="utf-8") as fh:
        fh.write(PRELUDE + func(src, "wican_wifi_start") + MAIN)
    exe = os.path.join(work, "w19_%d" % station)
    p = subprocess.run(["gcc", "-std=gnu11", "-O0", "-w", "-DWICAN_FEATURE_STATION=%d" % station,
                        "-o", exe, c], capture_output=True, text=True)
    if p.returncode:
        raise Refused("the runtime check did not build:\n%s" % p.stderr[-3000:])
    p = subprocess.run([exe], capture_output=True, text=True)
    m = re.search(r"inits=(\d+) ap=(\d) apsta=(\d)", p.stdout)
    if p.returncode or not m:
        raise Refused("the runtime check exited %d: %s" % (p.returncode, p.stdout + p.stderr))
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def cmake_checks(text):
    """(defaults on, forwarded) from CMakeLists.txt, read as text."""
    on = re.search(r"if\(NOT DEFINED WICAN_FEATURE_STATION\)\s*\n\s*set\(WICAN_FEATURE_STATION ON\)\s*\n\s*endif\(\)",
                   text) is not None
    m = re.search(r"foreach\(sw ([^)]*)\)", text)
    fwd = m is not None and "WICAN_FEATURE_STATION" in m.group(1).split()
    return on, fwd


def features_check(folder, work):
    """(refuses without it, compiles with it)."""
    c = os.path.join(work, "inc.c")
    with open(c, "w", encoding="utf-8") as fh:
        fh.write('#include "wican_features.h"\nint main(void) { return 0; }\n')
    base = ["gcc", "-std=gnu11", "-fsyntax-only", "-I" + folder,
            "-DWICAN_FEATURE_MQTT=1", "-DWICAN_FEATURE_ELM327=1", "-DWICAN_FEATURE_AUTOPID=1",
            "-DWICAN_FEATURE_REALDASH=1", "-DWICAN_SLCAN_COMMANDS=1", c]
    without = subprocess.run(base, capture_output=True, text=True).returncode != 0
    with_it = subprocess.run(base + ["-DWICAN_FEATURE_STATION=0"], capture_output=True,
                             text=True).returncode == 0
    return without, with_it


def run(folder, work):
    os.makedirs(work)
    with open(os.path.join(folder, "wican.c"), encoding="utf-8") as fh:
        src = fh.read()
    with open(os.path.join(folder, "CMakeLists.txt"), encoding="utf-8") as fh:
        cmake = fh.read()
    ok = True

    def check(cond, text):
        nonlocal ok
        print("%s %s" % ("ok  " if cond else "FAIL", text))
        ok = ok and cond

    n, ap, apsta = runtime(src, 1, work)
    check(n == 2 and ap == 0 and apsta == 1,
          "switch on: AP brings up no station (%d), APStation does (%d), as upstream" % (ap, apsta))
    n, ap, apsta = runtime(src, 0, work)
    check(n == 2 and ap == 0 and apsta == 0,
          "switch off: no station with AP (%d) or with APStation (%d)" % (ap, apsta))
    on, fwd = cmake_checks(cmake)
    check(on, "CMakeLists.txt: WICAN_FEATURE_STATION defaults to ON")
    check(fwd, "CMakeLists.txt: WICAN_FEATURE_STATION is forwarded to the C code as 1 or 0")
    without, with_it = features_check(folder, work)
    check(without, "wican_features.h: a build without WICAN_FEATURE_STATION is refused")
    check(with_it, "wican_features.h: a build with it defined compiles")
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
    ("the stored wifi_mode decides, as before W19", "wican.c",
     "\t\t.sta_enabled        = WICAN_FEATURE_STATION\n\t\t                      && (config_server_get_wifi_mode() == APSTA_MODE),\n",
     "\t\t.sta_enabled        = (config_server_get_wifi_mode() == APSTA_MODE),\n"),
    ("the station never enabled, switch or not", "wican.c",
     "\t\t.sta_enabled        = WICAN_FEATURE_STATION\n",
     "\t\t.sta_enabled        = 0\n"),
    ("off by default", "CMakeLists.txt",
     "    set(WICAN_FEATURE_STATION ON)\n", "    set(WICAN_FEATURE_STATION OFF)\n"),
    ("not forwarded to the C code", "CMakeLists.txt",
     "WICAN_FEATURE_REALDASH WICAN_FEATURE_STATION)", "WICAN_FEATURE_REALDASH)"),
    ("an undefined switch not refused", "wican_features.h",
     "#if !defined(WICAN_FEATURE_STATION)\n", "#if 0\n"),
]


def can_fail():
    srcs = {}
    for f in FILES:
        with open(os.path.join(WICAN, f), encoding="utf-8", newline="") as fh:
            srcs[f] = fh.read()
    base = os.path.join(ROOT, "scratch", "wican-unit-w19-mutants", str(os.getpid()))
    bad = 0
    try:
        for n, (name, f, old, new) in enumerate([("control", None, None, None)] + MUTANTS):
            if old is not None and srcs[f].count(old) != 1:
                print("ERROR    m%d %s: its text occurs %d times in %s" % (n, name, srcs[f].count(old), f))
                bad += 1
                continue
            remove_tree(base)
            os.makedirs(base)
            for g in FILES:
                text = srcs[g] if g != f else srcs[g].replace(old, new)
                with open(os.path.join(base, g), "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
            p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--dir", base],
                               capture_output=True, text=True)
            want = 0 if old is None else 1
            print("%s m%d %s (exit %d)" % ("ok      " if p.returncode == want else "WRONG   ",
                                            n, name, p.returncode))
            if p.returncode != want:
                bad += 1
                print(p.stdout[-1500:])
        print("can-fail: %d of %d mutants killed; %s" % (
            len(MUTANTS) - max(0, bad), len(MUTANTS), "FAIL" if bad else "PASS"))
        return 1 if bad else 0
    finally:
        remove_tree(base)


def main(folder=WICAN):
    work = os.path.join(ROOT, "scratch", "wican-unit-w19", str(os.getpid()))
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
        print("usage: test_w19_station.py [--mutants]")
        sys.exit(2)
    sys.exit(main())
