#!/usr/bin/env python3
"""W18: a websocket frame longer than the receive buffer is refused (shared/wican
SPEC W18).

The implementor's self-test, not verification.

    python3.13 -B shared/wican/unit/test_w18_ws.py [--mutants]

config_server.c's ws_handler(), taken out as it is, is compiled on the host
with AddressSanitizer against stand-ins for the HTTP server, the queue, the
log and esp_timer, and run on these frames:
  1. 65 bytes, the receive buffer's whole payload (types.h): queued once,
     with its length, its bytes and the websocket channel.
  2. 66 bytes: not queued, nothing allocated, the payload not read, and the
     handler returns ESP_FAIL, so the HTTP server closes the connection (the
     unread payload is still on the socket; gen-inhibit reviewer,
     2026-12-08).
  3. 4600 bytes, about the size that reached twai_port's state in
     gen-inhibit's image (VALIDATION W18): the same. Without the check the
     copy runs past the handler's static buffer, and AddressSanitizer stops
     the run.
  4. a 10-byte frame after the drops, as on a new connection: queued.
  5. the log: drops at 1 s, 2 s and 7 s give two warning lines, at 1 s and
     7 s ("at most once in 5 s").
calloc is counted through a stand-in, and LeakSanitizer checks that nothing
the handler allocates is left behind.

--mutants is its can-fail: each edit in MUTANTS, made to a copy of
config_server.c, must fail the run on the copy, and the unmutated copy must
pass. Stock's handler, with no check, is the first mutant.

The build goes in this run's own folder, scratch/wican-unit-w18/<pid>/ at the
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
CS = os.path.join(WICAN, "config_server.c")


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


PRELUDE = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "types.h"

typedef int esp_err_t;
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_NO_MEM 0x101
#define HTTP_GET 1
#define HTTP_POST 3
typedef struct { int method; void *handle; } httpd_req_t;
typedef enum { HTTPD_WS_TYPE_TEXT = 1, HTTPD_WS_TYPE_BINARY = 2 } httpd_ws_type_t;
typedef struct { int final; int fragmented; httpd_ws_type_t type; uint8_t *payload; size_t len; } httpd_ws_frame_t;
typedef struct { void *hd; int fd; } async_resp_arg_t;
typedef void *QueueHandle_t;
typedef void *EventGroupHandle_t;
#define portMAX_DELAY 0xFFFFFFFFu
#define WS_CONNECTED_BIT 1

static int64_t g_now;
static int64_t esp_timer_get_time(void) { return g_now; }
static int g_logs;
#define ESP_LOGE(tag, fmt, ...) do { printf("LOG E " fmt "\n", ##__VA_ARGS__); } while (0)
#define ESP_LOGW(tag, fmt, ...) do { g_logs++; printf("LOG W " fmt "\n", ##__VA_ARGS__); } while (0)
#define ESP_LOGI(tag, fmt, ...) do { } while (0)
#define TAG "config_server"

static int g_allocs;
static void *counted_calloc(size_t n, size_t size) { g_allocs++; return calloc(n, size); }
#define calloc counted_calloc

static size_t g_frame_len;
static int g_payload_reads;
static esp_err_t httpd_ws_recv_frame(httpd_req_t *req, httpd_ws_frame_t *pkt, size_t max_len)
{
    (void)req;
    if (max_len == 0) { pkt->len = g_frame_len; return ESP_OK; }
    g_payload_reads++;
    for (size_t i = 0; i < pkt->len && i < max_len; i++) pkt->payload[i] = (uint8_t)(0x30 + i % 64);
    return ESP_OK;
}
static int httpd_req_to_sockfd(httpd_req_t *req) { (void)req; return 3; }
static void wican_led(uint8_t led, uint32_t level) { (void)led; (void)level; }
static void xEventGroupSetBits(EventGroupHandle_t g, int b) { (void)g; (void)b; }

static int g_queued;
static xdev_buffer g_last;
static int xQueueSend(QueueHandle_t q, const void *item, unsigned wait)
{
    (void)q; (void)wait;
    memcpy(&g_last, item, sizeof(g_last));
    g_queued++;
    return 1;
}
static QueueHandle_t g_queue;
static QueueHandle_t *xRX_Queue = &g_queue;
static uint8_t ws_led;
static EventGroupHandle_t xServerEventGroup;
static async_resp_arg_t rsp_arg;
"""

MAIN = r"""
static int g_fail;
#define CHECK(c, ...) do { if (!(c)) { g_fail = 1; printf("FAIL: " __VA_ARGS__); printf("\n"); } \
    else { printf("ok    " __VA_ARGS__); printf("\n"); } } while (0)

static esp_err_t send_frame(size_t len)
{
    httpd_req_t req = { HTTP_POST, NULL };
    g_frame_len = len;
    return ws_handler(&req);
}

int main(void)
{
    esp_err_t r;
    g_now = 500000;
    r = send_frame(65);
    CHECK(r == ESP_OK && g_queued == 1, "a 65-byte frame is queued once (r=%d, queued=%d)", r, g_queued);
    int same = 1;
    for (int i = 0; i < 65; i++) if (g_last.ucElement[i] != (uint8_t)(0x30 + i % 64)) same = 0;
    CHECK(g_last.usLen == 65 && same && g_last.dev_channel == DEV_WIFI_WS,
          "it carries its length, its bytes and the websocket channel (len=%d)", g_last.usLen);

    int allocs = g_allocs, reads = g_payload_reads;
    g_now = 1000000;
    r = send_frame(66);
    CHECK(r == ESP_FAIL && g_queued == 1,
          "a 66-byte frame is not queued and closes the connection (r=%d, queued=%d)", r, g_queued);
    CHECK(g_allocs == allocs && g_payload_reads == reads,
          "nothing is allocated and the payload is not read for it (allocs +%d, reads +%d)",
          g_allocs - allocs, g_payload_reads - reads);
    CHECK(g_logs == 1, "the drop is logged (logs=%d)", g_logs);

    g_now = 2000000;
    r = send_frame(4600);
    CHECK(r == ESP_FAIL && g_queued == 1,
          "a 4600-byte frame is not queued and closes the connection (r=%d, queued=%d)", r, g_queued);
    CHECK(g_allocs == allocs && g_payload_reads == reads,
          "nothing is allocated and the payload is not read for it (allocs +%d, reads +%d)",
          g_allocs - allocs, g_payload_reads - reads);
    CHECK(g_logs == 1, "a second drop 1 s later is not logged (logs=%d)", g_logs);

    g_now = 2500000;
    r = send_frame(10);
    CHECK(r == ESP_OK && g_queued == 2 && g_last.usLen == 10,
          "a 10-byte frame after the drops is queued (queued=%d, len=%d)", g_queued, g_last.usLen);

    g_now = 7000001;
    r = send_frame(100);
    CHECK(r == ESP_FAIL && g_queued == 2, "a 100-byte frame at 7 s is not queued (queued=%d)", g_queued);
    CHECK(g_logs == 2, "a drop more than 5 s after the last logged one is logged (logs=%d)", g_logs);

    printf("RESULT: %s\n", g_fail ? "FAIL" : "PASS");
    return g_fail;
}
"""


def program(src):
    return PRELUDE + func(src, "ws_handler") + MAIN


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


CHECK_LINE = "    if (ws_pkt.len > sizeof(rx_buffer.ucElement))\n"
MUTANTS = [
    ("no check, as stock", CHECK_LINE, "    if (0)\n"),
    ("a frame that fits is dropped", CHECK_LINE, "    if (ws_pkt.len >= sizeof(rx_buffer.ucElement))\n"),
    ("one byte too many is allowed", CHECK_LINE, "    if (ws_pkt.len > sizeof(rx_buffer.ucElement) + 1)\n"),
    ("every drop logged", "        if (now_us - s_last_ws_drop_log > 5000000 || s_last_ws_drop_log == 0)\n",
     "        if (1)\n"),
    ("a drop never logged", "            s_last_ws_drop_log = now_us;\n            ESP_LOGW(",
     "            s_last_ws_drop_log = now_us;\n            if (0) ESP_LOGW("),
    ("the connection kept open", "        return ESP_FAIL;\n    }\n\n    if (ws_pkt.len)\n",
     "        return ESP_OK;\n    }\n\n    if (ws_pkt.len)\n"),
    ("the frame allocated before it is dropped", "        return ESP_FAIL;\n    }\n\n    if (ws_pkt.len)\n",
     "        buf = calloc(1, ws_pkt.len + 1);\n        free(buf);\n        return ESP_FAIL;\n    }\n\n    if (ws_pkt.len)\n"),
]


def run(cs, work):
    with open(cs, encoding="utf-8") as fh:
        src = fh.read()
    os.makedirs(work)
    c = os.path.join(work, "w18.c")
    with open(c, "w", encoding="utf-8") as fh:
        fh.write(program(src))
    exe = os.path.join(work, "w18")
    p = subprocess.run(["gcc", "-std=gnu11", "-O0", "-g", "-w", "-fsanitize=address",
                        "-fno-omit-frame-pointer", "-I" + WICAN, "-o", exe, c],
                       capture_output=True, text=True)
    if p.returncode:
        raise Refused("the check did not build:\n%s" % p.stderr[-3000:])
    env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:abort_on_error=0")
    p = subprocess.run([exe], capture_output=True, text=True, env=env)
    out = p.stdout + p.stderr
    print("\n".join(ln for ln in p.stdout.splitlines() if not ln.startswith("LOG ")))
    if "AddressSanitizer" in out or "LeakSanitizer" in out:
        m = re.search(r"ERROR: (\w+Sanitizer: [^\n]*)", out)
        print("FAIL: %s" % (m.group(1) if m else "a sanitizer stopped the run"))
        return 1
    return 0 if p.returncode == 0 else 1


def can_fail():
    with open(CS, encoding="utf-8", newline="") as fh:
        src = fh.read()
    base = os.path.join(ROOT, "scratch", "wican-unit-w18-mutants", str(os.getpid()))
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
    work = os.path.join(ROOT, "scratch", "wican-unit-w18", str(os.getpid()))
    try:
        return run(cs, work)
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
        print("usage: test_w18_ws.py [--mutants]")
        sys.exit(2)
    sys.exit(main())
