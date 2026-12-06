#!/usr/bin/env python3
"""W17: the config server's start-up log carries no password (shared/wican
SPEC W17; shared/web_ota N11 item 4).

The implementor's self-test, not verification.

    python3.13 -B shared/wican/unit/test_w17_log.py

Two checks on config_server.c beside this folder:
  1. Static: in config_server_init() and config_server_load_cfg(), the two
     functions that log config.json at start-up, no ESP_LOG call takes a
     password field (an identifier ending "_pass") or the whole file
     (device_config_file) as an argument. String literals are not
     arguments, so a line may still name the field.
  2. Runtime: config_server_init()'s lines that log the file (from the line
     after `device_config_file[filesize] = 0;` up to the call of
     config_server_load_cfg()), taken out as they are, with any static
     function of config_server.c they call, are compiled on the host
     against ESP-IDF's own cJSON and a log that keeps every line, and run
     on a config.json with a distinct value in each of the six password
     keys stock has (ap_pass, sta_pass, ble_pass, batt_alert_pass,
     batt_mqtt_pass, mqtt_pass), then on a file that is not JSON. No value
     may appear in the log; the file's other values (an SSID) must, so the
     log still carries the file.

--mutants is its can-fail: each edit in MUTANTS, made to a copy of
config_server.c, must fail the run on the copy, and the unmutated copy must
pass. The moved code at shared/web_ota/move 939f12e0, before W17's fix,
fails both checks.

cJSON is ESP-IDF v5.4.2's, from $IDF_PATH or ~/esp/esp-idf-v5.4.2. The build
goes in this run's own folder, scratch/wican-unit-w17/<pid>/ at the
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
CS = os.path.join(HERE, "..", "config_server.c")
SECRETS = {"ap_pass": "AP-SECRET-1", "sta_pass": "STA-SECRET-2", "ble_pass": "BLE-SECRET-3",
           "batt_alert_pass": "BATT-SECRET-4", "batt_mqtt_pass": "BATTMQTT-SECRET-5",
           "mqtt_pass": "MQTT-SECRET-6"}
VISIBLE = "Visible-SSID-7"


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
        raise Refused("config_server.c has no function %s()" % name)
    return src[m.start():braces(src, m.start())] + "\n"


def calls(text, name):
    """Each call text `name(...)` in text, with balanced parentheses."""
    out = []
    for m in re.finditer(r"\b%s\s*\(" % name, text):
        i, depth = m.end() - 1, 0
        while True:
            c = text[i]
            if c == '"':
                i += 1
                while text[i] != '"':
                    i += 2 if text[i] == "\\" else 1
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    out.append(text[m.start():i + 1])
                    break
            i += 1
    return out


def strip_literals(text):
    return re.sub(r'"(?:\\.|[^"\\])*"', '""', text)


def static_check(src):
    offenders = []
    for fn in ("config_server_init", "config_server_load_cfg"):
        body = func(src, fn)
        for lvl in ("ESP_LOGE", "ESP_LOGW", "ESP_LOGI", "ESP_LOGD", "ESP_LOGV"):
            for call in calls(body, lvl):
                args = strip_literals(call)
                if re.search(r"\b\w*_pass\b|\bdevice_config_file\b", args):
                    offenders.append("%s: %s" % (fn, " ".join(call.split())))
    return offenders


def idf_cjson():
    for base in (os.environ.get("IDF_PATH"), os.path.expanduser("~/esp/esp-idf-v5.4.2")):
        if base:
            d = os.path.join(base, "components", "json", "cJSON")
            if os.path.isfile(os.path.join(d, "cJSON.c")):
                return d
    raise Refused("ESP-IDF's cJSON not found ($IDF_PATH or ~/esp/esp-idf-v5.4.2)")


def runtime_program(src):
    init = func(src, "config_server_init")
    a = init.find("device_config_file[filesize] = 0;")
    b = init.find("config_server_load_cfg(device_config_file);")
    if a < 0 or b < 0 or b < a:
        raise Refused("config_server_init() has no file read and load in the order this test takes")
    block = init[init.index("\n", a) + 1:init.rfind("\n", 0, b) + 1]
    helpers = ""
    for name in sorted(set(re.findall(r"\b([A-Za-z_]\w*)\s*\(", block))):
        if re.search(r"^static [^\n;]*\b%s\s*\(" % re.escape(name), src, re.M):
            helpers += func(src, name)
    sample = "{" + ",".join('"%s":"%s"' % kv for kv in
                            [("wifi_mode", "APSTA"), ("sta_ssid", VISIBLE)] + list(SECRETS.items())) + "}"
    return r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "cJSON.h"
static char logbuf[65536];
static size_t loglen;
#define MOCK_LOG(fmt, ...) do { loglen += (size_t)snprintf(logbuf + loglen, sizeof(logbuf) - loglen, \
    fmt "\n", ##__VA_ARGS__); } while (0)
#define ESP_LOGE(tag, fmt, ...) MOCK_LOG(fmt, ##__VA_ARGS__)
#define ESP_LOGW(tag, fmt, ...) MOCK_LOG(fmt, ##__VA_ARGS__)
#define ESP_LOGI(tag, fmt, ...) MOCK_LOG(fmt, ##__VA_ARGS__)
#define TAG "config_server"
%s
static void run(const char *text)
{
    char *device_config_file = strdup(text);
    FILE *f = tmpfile();
    int filesize = (int)strlen(text);
    (void)filesize;
%s
    fclose(f);
    free(device_config_file);
}
int main(void)
{
    run(%s);
    run("not json AP-SECRET-1 STA-SECRET-2");
    fwrite(logbuf, 1, loglen, stdout);
    return 0;
}
""" % (helpers, block, '"' + sample.replace('"', '\\"') + '"')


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
    ("the whole file logged", "\t\tconfig_server_log_config(device_config_file);   /* W17: no password */\n",
     "\t\tESP_LOGI(TAG, \"config.json: %s\", device_config_file);\n"),
    ("no value replaced", "\t\tif (n >= 5 && strcmp(item->string + n - 5, \"_pass\") == 0)\n",
     "\t\tif (0)\n"),
    ("a file that does not parse logged", "\t\tESP_LOGI(TAG, \"config.json: not JSON (%u bytes), not logged\", (unsigned)strlen(json));\n",
     "\t\tESP_LOGI(TAG, \"config.json: %s\", json);\n"),
    ("the STA's password logged by field", "\tESP_LOGI(TAG, \"device_config.sta_pass: (not logged, W17)\");\n",
     "\tESP_LOGI(TAG, \"device_config.sta_pass: %s\", device_config.sta_pass);\n"),
    ("MQTT's password logged by field", "\tESP_LOGE(TAG, \"device_config.mqtt_pass: (not logged, W17)\");\n",
     "\tESP_LOGE(TAG, \"device_config.mqtt_pass: %s\", device_config.mqtt_pass);\n"),
    ("the file logged as well", "\tchar *text = cJSON_PrintUnformatted(root);\n",
     "\tESP_LOGI(TAG, \"raw: %s\", json);\n\tchar *text = cJSON_PrintUnformatted(root);\n"),
    ("nothing logged", "\tESP_LOGI(TAG, \"config.json: %s\", (text != NULL) ? text : \"(no memory to print it)\");\n",
     ""),
]


def can_fail():
    with open(CS, encoding="utf-8", newline="") as fh:
        src = fh.read()
    base = os.path.join(ROOT, "scratch", "wican-unit-w17-mutants", str(os.getpid()))
    bad = 0
    try:
        for n, (name, old, new) in enumerate([("control", None, None)] + MUTANTS):
            if old is not None and src.count(old) != 1:
                print("ERROR    m%d %s: its text occurs %d times" % (n, name, src.count(old)))
                bad += 1
                continue
            os.makedirs(base, exist_ok=True)
            copy = os.path.join(base, "config_server.c")
            with open(copy, "w", encoding="utf-8", newline="") as fh:
                fh.write(src if old is None else src.replace(old, new))
            p = subprocess.run([sys.executable, "-B", os.path.abspath(__file__), "--cs", copy],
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


def main(cs=CS):
    work = os.path.join(ROOT, "scratch", "wican-unit-w17", str(os.getpid()))
    try:
        with open(cs, encoding="utf-8") as fh:
            src = fh.read()
        ok = True
        offenders = static_check(src)
        print("%s static: %d log call(s) with a password or the whole file as an argument"
              % ("ok  " if not offenders else "FAIL", len(offenders)))
        for o in offenders:
            print("       %s" % o)
        ok = ok and not offenders

        cj = idf_cjson()
        os.makedirs(work)
        c = os.path.join(work, "w17.c")
        with open(c, "w", encoding="utf-8") as fh:
            fh.write(runtime_program(src))
        exe = os.path.join(work, "w17")
        p = subprocess.run(["gcc", "-std=gnu11", "-O0", "-w", "-I" + cj, "-o", exe, c,
                            os.path.join(cj, "cJSON.c"), "-lm"], capture_output=True, text=True)
        if p.returncode:
            raise Refused("the runtime check did not build:\n%s" % p.stderr[-3000:])
        p = subprocess.run([exe], capture_output=True, text=True)
        if p.returncode:
            raise Refused("the runtime check exited %d: %s" % (p.returncode, p.stderr[-1000:]))
        log = p.stdout
        leaked = sorted(k for k, v in SECRETS.items() if v in log)
        print("%s runtime: passwords in the start-up log: %s" % (
            "ok  " if not leaked else "FAIL", ", ".join(leaked) or "none"))
        shown = VISIBLE in log
        print("%s runtime: the file's other values still logged (the SSID)" % ("ok  " if shown else "FAIL"))
        ok = ok and not leaked and shown
        print("RESULT: %s" % ("PASS" if ok else "FAIL"))
        return 0 if ok else 1
    except Refused as e:
        print("REFUSED: %s" % e)
        return 2
    finally:
        remove_tree(work)


if __name__ == "__main__":
    if sys.argv[1:] == ["--mutants"]:
        sys.exit(can_fail())
    if len(sys.argv) == 3 and sys.argv[1] == "--cs":
        sys.exit(main(sys.argv[2]))
    if sys.argv[1:]:
        print("usage: test_w17_log.py [--mutants]")
        sys.exit(2)
    sys.exit(main())
