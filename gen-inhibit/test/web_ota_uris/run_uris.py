#!/usr/bin/env python3
"""The image registers the same URIs and methods at a first start and at a
restart as before the web server's move into vtrux/web_ota (shared/web_ota
SPEC N13's first item; the gen-inhibit reviewer's batch of 2026-12-04).

The gen-inhibit implementor's self-test, not evidence.

    python3.13 -B gen-inhibit/test/web_ota_uris/run_uris.py [--after-shared DIR] [--after-gi FILE]

BEFORE the move is shared/main tag 2026.12.04.4 (its read-only checkout
../shared-2026.12.04.4/) with gen-inhibit's gi_wican.c at gen-inhibit/main
70241c6b, the last commit on that pin. AFTER is the shared tree the firmware
pins now (the checkout of main/idf_component.yml's vtrux/wican tag), or
--after-shared, with this worktree's gi_wican.c, or --after-gi.

Each side's registration code is taken out of its sources as it is and run
on the host against web_ota's unit stub server (shared/web_ota/unit/ in the
AFTER tree), which keeps a handler table of the configured size and refuses
a handler past it, as ESP-IDF's server does:
  - BEFORE: config_server_init()'s server start and registrations (from
    "// Start the httpd server" to its end), config_server_restart() and
    config_server_stop(), the URI structs, and wican.c's URI hook calls;
  - AFTER: web_ota.c itself, and from config_server.c stock's page lists,
    stock_pages(), project_pages(), wican_gate_begin(), the registrations
    at the end of config_server_init(), config_server_restart() and
    config_server_stop();
  - both: gi_wican.c's URI structs, gi_register_uris() and the
    wican_register_uris() call of gi_wican_register(), with its count.
The probes' own registrations (twai_port_txabort_register(),
restart_guard_test_register()) are stand-ins that register as many handlers
as the pinned functions do, counted in their sources. Handlers are stubs.

For each image, man (no switch), txabort (TWAI_PORT_TXABORT_PROBE) and rt
(RESTART_GUARD_TEST), with stock's features off as gen-inhibit builds them,
the run passes when, at the first start and at a restart, AFTER registers the
same set of (URI, method) as BEFORE, plus each one in SINCE, and no handler is
refused. SINCE holds the URIs the spec added after the move:
POST /gen_inhibit_hold, in every build at every server start (spec 3.3, 6.7;
user, 2026-12-16). Its can-fail
runs AFTER with BEFORE's gi_wican.c, which declared 0 handlers (2 with the
restart test) and fitted in stock's spare slots; it must fail.

The build goes in this run's own folder, scratch/web-ota-uris/<pid>/, removed
when the run ends, pass or fail. Exit 0 pass, 1 fail, 2 refused.
"""
import argparse
import os
import re
import shutil
import stat
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
FW = os.path.join(ROOT, "gen-inhibit", "firmware")
BEFORE_TAG = "2026.12.04.4"
BEFORE_GI_REV = "70241c6b"
GI_PATH = "gen-inhibit/firmware/main/gi_wican.c"
IMAGES = (("man", {}), ("txabort", {"TWAI_PORT_TXABORT_PROBE": 1}),
          ("rt", {"RESTART_GUARD_TEST": 1}))
# (URI, method) added by the spec after the move, in every image and at both
# starts; 3 is the stub's HTTP_POST (web_ota/unit/mock/esp_http_server.h).
SINCE = {("/gen_inhibit_hold", 3)}


class Refused(Exception):
    pass


def read(p):
    with open(p, encoding="utf-8") as fh:
        return fh.read()


def checkout(tag):
    return os.path.normpath(os.path.join(ROOT, os.pardir, "shared-" + tag, "shared"))


def pinned_tag():
    m = re.search(r"vtrux/wican:\s*\n(?:\s+\w+:.*\n)*?\s+version:\s*\"?([\w.]+)\"?",
                  read(os.path.join(FW, "main", "idf_component.yml")))
    if not m:
        raise Refused("main/idf_component.yml has no vtrux/wican version")
    return m.group(1)


def braces(src, start):
    """The index just past the brace block that opens at or after start."""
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


def func(src, name, what):
    m = re.search(r"^[A-Za-z_][^\n;{}()]*\b%s\s*\([^;{}]*\)\s*\{" % re.escape(name), src, re.M)
    if not m:
        raise Refused("%s has no function %s()" % (what, name))
    return src[m.start():braces(src, m.start())] + "\n"


def uri_structs(src):
    out = []
    for m in re.finditer(r"^static const httpd_uri_t\s+(\w+)\s*=\s*\{", src, re.M):
        end = braces(src, m.start())
        out.append(src[m.start():src.index(";", end) + 1])
    return "\n".join(out) + "\n"


def array(src, name, what):
    m = re.search(r"^static const httpd_uri_t \*const %s\[\]\s*=\s*\{" % re.escape(name), src, re.M)
    if not m:
        raise Refused("%s has no list %s" % (what, name))
    end = braces(src, m.start())
    return src[m.start():src.index(";", end) + 1] + "\n"


def between(src, first, last, what):
    """From the line holding `first` to the end of the line holding `last`,
    and on through the lines a trailing backslash continues: GI_URI_COUNT
    takes two lines since the force-inhibit count (2026-12-13)."""
    a = src.find(first)
    if a < 0:
        raise Refused("%s has no %r" % (what, first))
    a = src.rfind("\n", 0, a) + 1
    b = src.find(last, a)
    if b < 0:
        raise Refused("%s has no %r after %r" % (what, last, first))
    e = src.index("\n", b)
    while src[:e].rstrip(" \t").endswith("\\"):
        e = src.index("\n", e + 1)
    return src[a:e + 1]


def handlers(text):
    return sorted(set(re.findall(r"\.handler\s*=\s*(\w+)", text)))


def registrations_in(src, fn, what):
    return func(src, fn, what).count("httpd_register_uri_handler(")


PRELUDE = r"""
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "stub.h"
#include "esp_http_server.h"
#include "esp_log.h"
#define TAG "uris"
#define WICAN_FEATURE_AUTOPID 0
#define WICAN_FEATURE_MQTT 0
#define WICAN_FEATURE_ELM327 0
#define TWAI_PORT_TXABORT_PROBE %(txabort)d
#define RESTART_GUARD_TEST %(rt)d
#define RESTART_GUARD_TEST_URI_COUNT %(rgt_count)d
#define OTA_HEALTH_HTTPD 0x2
typedef enum { WICAN_OTA_GO, WICAN_OTA_REFUSED, WICAN_OTA_NO_ANSWER } wican_ota_answer_t;
typedef void (*wican_uri_hook_t)(httpd_handle_t server, bool restart);
static wican_uri_hook_t s_uri_hook;
static size_t s_uri_slots;
wican_ota_answer_t wican_ota_begin(void) { return WICAN_OTA_GO; }
void wican_ota_failed(void) { }
const char *wican_ota_refused_body(void) { return "refused"; }
const char *wican_ota_no_answer_body(void) { return "no answer"; }
void can_disable(void) { }
void ota_health_report(uint32_t bits) { stub_log("health 0x%%x", (unsigned)bits); }
bool gen_inhibit_owns_bus(void) { return false; }
static esp_err_t stand_in(httpd_req_t *r) { (void)r; return ESP_OK; }
static int server_data;
esp_err_t twai_port_txabort_register(httpd_handle_t s, bool (*owns)(void), const char *body)
{
    static httpd_uri_t u[%(txabort_count)d];
    esp_err_t e = ESP_OK;
    (void)owns; (void)body;
    for (int i = 0; i < %(txabort_count)d && e == ESP_OK; i++) {
        static char name[%(txabort_count)d][48];
        snprintf(name[i], sizeof(name[i]), "(twai_port_txabort_register %%d)", i);
        u[i] = (httpd_uri_t){ .uri = name[i], .method = HTTP_POST, .handler = stand_in };
        e = httpd_register_uri_handler(s, &u[i]);
    }
    return e;
}
esp_err_t restart_guard_test_register(httpd_handle_t s)
{
    static httpd_uri_t u[%(rgt_regs)d];
    esp_err_t e = ESP_OK;
    for (int i = 0; i < %(rgt_regs)d && e == ESP_OK; i++) {
        static char name[%(rgt_regs)d][48];
        snprintf(name[i], sizeof(name[i]), "(restart_guard_test_register %%d)", i);
        u[i] = (httpd_uri_t){ .uri = name[i], .method = HTTP_GET, .handler = stand_in };
        e = httpd_register_uri_handler(s, &u[i]);
    }
    return e;
}
static void dump(const char *when)
{
    for (int i = 0; i < S.n_uris; i++)
        printf("URI %%s %%d %%s\n", when, (int)S.uris[i]->method, S.uris[i]->uri);
    printf("REFUSED %%s %%d\n", when, S.uris_refused);
    printf("TABLE %%s %%u\n", when, (unsigned)S.cfg.max_uri_handlers);
}
"""


def gi_part(gi_src):
    """gi_wican.c: its count macros (if any), URI structs, hook and the
    wican_register_uris() call of gi_wican_register()."""
    out = []
    if "#define GI_OWN_URI_COUNT" in gi_src:
        out.append(between(gi_src, "#define GI_OWN_URI_COUNT", "#define GI_URI_COUNT", "gi_wican.c"))
    structs = uri_structs(gi_src)
    out.append(structs)
    out.append(func(gi_src, "gi_register_uris", "gi_wican.c"))
    body = func(gi_src, "gi_wican_register", "gi_wican.c")
    keep = [ln for ln in body.splitlines()[1:]
            if "gen_inhibit_port_register" not in ln and "wican_register_bus_owner" not in ln]
    out.append("static void gi_register(void)\n" + "\n".join(keep) + "\n")
    return "".join(out), handlers(structs)


def wican_part(wican_src):
    return "".join(func(wican_src, n, "wican.c")
                   for n in ("wican_register_uris", "wican_uri_hook_call", "wican_uri_slots"))


def before_program(cs_src, wican_src, gi_src):
    structs = uri_structs(cs_src)
    gi, gi_handlers = gi_part(gi_src)
    start = between(cs_src, "// Start the httpd server", "return NULL;", "config_server.c (before)")
    stubs = "".join("static esp_err_t %s(httpd_req_t *r) { (void)r; return ESP_OK; }\n" % h
                    for h in handlers(structs) + gi_handlers)
    return (stubs + structs +
            "httpd_handle_t server = NULL;\nstatic httpd_config_t config = HTTPD_DEFAULT_CONFIG();\n" +
            wican_part(wican_src) + gi +
            "static httpd_handle_t start_first(void)\n{\n    config.lru_purge_enable = true;\n" +
            start + "}\n" +
            func(cs_src, "config_server_restart", "config_server.c (before)") +
            func(cs_src, "config_server_stop", "config_server.c (before)") +
            "int main(void)\n{\n    stub_reset();\n    gi_register();\n    start_first();\n"
            "    dump(\"first\");\n    config_server_stop();\n    config_server_restart();\n"
            "    dump(\"restart\");\n    return 0;\n}\n")


def after_program(cs_src, wican_src, gi_src):
    structs = uri_structs(cs_src)
    gi, gi_handlers = gi_part(gi_src)
    tail = between(cs_src, "const web_ota_gate_t gate = {", "return web_ota_server_start();",
                   "config_server.c (after)")
    stubs = "".join("static esp_err_t %s(httpd_req_t *r) { (void)r; return ESP_OK; }\n" % h
                    for h in handlers(structs) + gi_handlers)
    m = re.search(r"^#define STOCK_PAGES_N.*$", cs_src, re.M)
    if not m:
        raise Refused("config_server.c (after) has no STOCK_PAGES_N")
    return ("#include \"web_ota.h\"\n" + stubs + structs + "httpd_handle_t server = NULL;\n" +
            wican_part(wican_src) + gi +
            array(cs_src, "stock_pages_first", "config_server.c (after)") +
            array(cs_src, "stock_pages_restart", "config_server.c (after)") +
            m.group(0) + "\n" +
            func(cs_src, "stock_pages", "config_server.c (after)") +
            func(cs_src, "project_pages", "config_server.c (after)") +
            func(cs_src, "wican_gate_begin", "config_server.c (after)") +
            "static httpd_handle_t start_first(void)\n{\n" + tail + "}\n" +
            func(cs_src, "config_server_restart", "config_server.c (after)") +
            func(cs_src, "config_server_stop", "config_server.c (after)") +
            "int main(void)\n{\n    stub_reset();\n    gi_register();\n    server = start_first();\n"
            "    dump(\"first\");\n    config_server_stop();\n    config_server_restart();\n"
            "    dump(\"restart\");\n    return 0;\n}\n")


def build_run(work, name, prelude, program, after_shared, with_web_ota):
    src = os.path.join(work, name + ".c")
    with open(src, "w", encoding="utf-8") as fh:
        fh.write(prelude + program)
    unit = os.path.join(after_shared, "web_ota", "unit")
    cmd = ["gcc", "-std=gnu11", "-O0", "-w", "-I" + os.path.join(unit, "mock"), "-I" + unit,
           "-I" + os.path.join(after_shared, "web_ota"), "-o", os.path.join(work, name), src,
           os.path.join(unit, "stub.c")]
    if with_web_ota:
        cmd.append(os.path.join(after_shared, "web_ota", "web_ota.c"))
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode:
        raise Refused("%s did not build:\n%s" % (name, p.stderr[-3000:]))
    p = subprocess.run([os.path.join(work, name)], capture_output=True, text=True)
    if p.returncode:
        raise Refused("%s exited %d:\n%s" % (name, p.returncode, p.stderr[-2000:]))
    rec = {"first": set(), "restart": set(), "refused": {}, "table": {}}
    for ln in p.stdout.splitlines():
        kind, when, rest = ln.split(" ", 2)
        if kind == "URI":
            method, uri = rest.split(" ", 1)
            rec[when].add((uri, int(method)))
        elif kind == "REFUSED":
            rec["refused"][when] = int(rest)
        elif kind == "TABLE":
            rec["table"][when] = int(rest)
    return rec


def remove_tree(p):
    def retry(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError as e:
            print("could not remove %s: %s" % (path, e))
    if os.path.lexists(p):
        shutil.rmtree(p, onexc=retry)
    if os.path.lexists(p):
        print("LEFT BEHIND: %s" % p)


def compare(image, before, after):
    """The rows for one image: a list of (verdict, text). AFTER is held to
    BEFORE's set plus SINCE."""
    rows = []
    for when in ("first", "restart"):
        want = before[when] | SINCE
        missing = sorted(want - after[when])
        added = sorted(after[when] - want)
        ok = not missing and not added
        rows.append((ok, "%s %s: %d URIs, same set%s" % (
            image, when, len(after[when]), "" if ok else
            " -- NO: missing %s, added %s" % (missing, added))))
        rows.append((after["refused"].get(when, -1) == 0 and before["refused"].get(when, -1) == 0,
                     "%s %s: refused before %s, after %s (table before %s, after %s)" % (
                         image, when, before["refused"].get(when), after["refused"].get(when),
                         before["table"].get(when), after["table"].get(when))))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--after-shared", help="the shared/ tree AFTER the move (default: the pinned checkout)")
    ap.add_argument("--after-gi", help="gi_wican.c AFTER the move (default: this worktree's)")
    a = ap.parse_args()
    work = os.path.join(ROOT, "scratch", "web-ota-uris", str(os.getpid()))
    try:
        before_shared = checkout(BEFORE_TAG)
        after_shared = os.path.abspath(a.after_shared) if a.after_shared else checkout(pinned_tag())
        for d in (before_shared, after_shared):
            if not os.path.isdir(os.path.join(d, "wican")):
                raise Refused("no shared tree at %s" % d)
        if not os.path.isfile(os.path.join(after_shared, "web_ota", "web_ota.c")):
            raise Refused("%s has no web_ota/web_ota.c: not a tree after the move" % after_shared)
        p = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (BEFORE_GI_REV, GI_PATH)],
                           capture_output=True, text=True)
        if p.returncode:
            raise Refused("git show %s:%s: %s" % (BEFORE_GI_REV, GI_PATH, p.stderr.strip()))
        gi_before = p.stdout
        gi_after = read(os.path.abspath(a.after_gi) if a.after_gi else os.path.join(ROOT, GI_PATH))
        rg = read(os.path.join(after_shared, "restart_guard", "test_app", "restart_guard_test.c"))
        tx = read(os.path.join(after_shared, "twai_port", "test_app", "twai_port_txabort_http.c"))
        rgh = read(os.path.join(after_shared, "restart_guard", "test_app", "include", "restart_guard_test.h"))
        m = re.search(r"#define RESTART_GUARD_TEST_URI_COUNT\s+(\d+)", rgh)
        if not m:
            raise Refused("restart_guard_test.h has no RESTART_GUARD_TEST_URI_COUNT")
        counts = {"rgt_count": int(m.group(1)),
                  "rgt_regs": registrations_in(rg, "restart_guard_test_register", "restart_guard_test.c"),
                  "txabort_count": registrations_in(tx, "twai_port_txabort_register",
                                                    "twai_port_txabort_http.c")}
        cs_b = read(os.path.join(before_shared, "wican", "config_server.c"))
        wi_b = read(os.path.join(before_shared, "wican", "wican.c"))
        cs_a = read(os.path.join(after_shared, "wican", "config_server.c"))
        wi_a = read(os.path.join(after_shared, "wican", "wican.c"))
        os.makedirs(work)
        print("before: shared %s (%s), gi_wican.c at %s" % (BEFORE_TAG, before_shared, BEFORE_GI_REV))
        print("after:  shared %s, gi_wican.c %s" % (after_shared, a.after_gi or GI_PATH))
        print("probe stand-ins: txabort %(txabort_count)d, restart test %(rgt_regs)d "
              "(declared %(rgt_count)d)" % counts)
        rows = []
        canfail = []
        for image, sw in IMAGES:
            pre = PRELUDE % dict(counts, txabort=sw.get("TWAI_PORT_TXABORT_PROBE", 0),
                                 rt=sw.get("RESTART_GUARD_TEST", 0))
            before = build_run(work, "before_" + image, pre, before_program(cs_b, wi_b, gi_before),
                               after_shared, False)
            after = build_run(work, "after_" + image, pre, after_program(cs_a, wi_a, gi_after),
                              after_shared, True)
            rows += compare(image, before, after)
            old_gi = build_run(work, "canfail_" + image, pre, after_program(cs_a, wi_a, gi_before),
                               after_shared, True)
            canfail += compare(image, before, old_gi)
        for ok, text in rows:
            print("%s %s" % ("ok  " if ok else "FAIL", text))
        passed = all(ok for ok, _ in rows)
        caught = not all(ok for ok, _ in canfail)
        print("can-fail (after, with gi_wican.c at %s): %s" % (
            BEFORE_GI_REV, "fails, as it must" if caught else "PASSES -- the check cannot fail"))
        for ok, text in canfail:
            if not ok:
                print("     %s" % text)
        print("RESULT: %s" % ("PASS" if passed and caught else "FAIL"))
        return 0 if passed and caught else 1
    except Refused as e:
        print("REFUSED: %s" % e)
        return 2
    finally:
        remove_tree(work)


if __name__ == "__main__":
    sys.exit(main())
