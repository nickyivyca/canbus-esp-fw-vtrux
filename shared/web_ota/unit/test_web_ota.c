/*
 * web_ota.c's unit tests (the implementor's; README.md): the server's start,
 * the hooks and the worked-out handler table (SPEC N5), the upload gate
 * (N6), the restart timer (N7, N8), the core (N9), the upload's own
 * rules (W12, W13, W14, W16) on a few bodies, and the restart gate (N15). The file includes web_ota.c, so
 * each case resets its statics. ota_health_report() is this file's, and logs.
 * Self-checks, not verification.
 */
#include <stdio.h>
#include <string.h>
#include "stub.h"
#include "../web_ota.c"

static int checks, failures;
#define CHECK(c) do { checks++; if (!(c)) { failures++; \
    fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

void ota_health_report(EventBits_t bits)
{
    stub_log("health 0x%x", (unsigned)bits);
}

static void reset(void)
{
    stub_reset();
    server = NULL;
    xrestartTimer = NULL;
    config = (httpd_config_t)HTTPD_DEFAULT_CONFIG();
    s_core = tskNO_AFFINITY;
    memset(s_hooks, 0, sizeof(s_hooks));
    s_hook_n = 0;
    s_started = false;
    memset(&s_gate, 0, sizeof(s_gate));
    memset(&s_rgate, 0, sizeof(s_rgate));
    s_pending = PENDING_NONE;
    s_pending_image = NULL;
}

/* ---- two hooks that log their calls and register their handlers ---- */
static esp_err_t dummy_handler(httpd_req_t *r) { (void)r; return ESP_OK; }
static const httpd_uri_t a1 = { .uri = "/a1", .method = HTTP_GET, .handler = dummy_handler };
static const httpd_uri_t a2 = { .uri = "/a2", .method = HTTP_POST, .handler = dummy_handler };
static const httpd_uri_t a3 = { .uri = "/a3", .method = HTTP_GET, .handler = dummy_handler };
static const httpd_uri_t b1 = { .uri = "/b1", .method = HTTP_GET, .handler = dummy_handler };
static const httpd_uri_t b2 = { .uri = "/b2", .method = HTTP_POST, .handler = dummy_handler };

static void hook_a(httpd_handle_t hd, bool restart)
{
    stub_log("hook_a restart=%d", (int)restart);
    httpd_register_uri_handler(hd, &a1);
    httpd_register_uri_handler(hd, &a2);
    if (!restart)
    {
        httpd_register_uri_handler(hd, &a3);    /* the first start only */
    }
}

static void hook_b(httpd_handle_t hd, bool restart)
{
    stub_log("hook_b restart=%d", (int)restart);
    httpd_register_uri_handler(hd, &b1);
    httpd_register_uri_handler(hd, &b2);
}

static void hook_nothing(httpd_handle_t hd, bool restart) { (void)hd; (void)restart; }

static void test_start_and_table(void)
{
    reset();
    CHECK(web_ota_register_uris(hook_a, 3) == ESP_OK);
    CHECK(web_ota_register_uris(hook_b, 2) == ESP_OK);
    CHECK(web_ota_server_start() != NULL);
    CHECK(S.starts == 1);
    /* the table: the component's 2 plus 3 plus 2 (N5), no spare */
    CHECK(S.cfg.max_uri_handlers == WEB_OTA_OWN_HANDLERS + 5);
    CHECK(S.cfg.stack_size == 5120);
    CHECK(S.cfg.lru_purge_enable);
    CHECK(S.cfg.core_id == tskNO_AFFINITY);
    CHECK(S.uris_refused == 0);
    CHECK(S.n_uris == 7);
    /* the 2 s restart timer, auto-reload as stock's, made before the start */
    CHECK(S.timers == 1 && S.timer_period == 2000 && S.timer_reload == pdTRUE);
    CHECK(stub_before("timer_create 2000", "httpd_start handlers=7 core=2147483647 stack=5120 lru=1"));
    /* the component's own two, then each hook in order, then the health bit */
    static const char *const order[] = {
        "httpd_start handlers=7 core=2147483647 stack=5120 lru=1",
        "register /upload/ota.bin 3", "register /system_reboot 3",
        "hook_a restart=0", "register /a1 1", "register /a2 3", "register /a3 1",
        "hook_b restart=0", "register /b1 1", "register /b2 3",
        "health 0x2",
    };
    CHECK(stub_log_order(order, sizeof(order) / sizeof(order[0])));
    CHECK(web_ota_server() != NULL);
    /* a second start call starts nothing */
    CHECK(web_ota_server_start() == web_ota_server());
    CHECK(S.starts == 1);
}

static void test_restart(void)
{
    reset();
    web_ota_register_uris(hook_a, 3);
    web_ota_register_uris(hook_b, 2);
    web_ota_server_start();
    web_ota_server_stop();
    CHECK(S.stops == 1);
    CHECK(web_ota_server() == NULL);
    S.log_len = 0;
    S.log[0] = 0;
    CHECK(web_ota_server_restart() == ESP_OK);
    CHECK(S.starts == 2);
    CHECK(S.cfg.max_uri_handlers == 7);     /* the same configuration */
    static const char *const order[] = {
        "register /upload/ota.bin 3", "register /system_reboot 3",
        "hook_a restart=1", "register /a1 1", "register /a2 3",
        "hook_b restart=1", "register /b1 1", "register /b2 3",
        "health 0x2",
    };
    CHECK(stub_log_order(order, sizeof(order) / sizeof(order[0])));
    CHECK(!stub_logged("register /a3 1"));
    CHECK(S.n_uris == 6);
    CHECK(S.uris_refused == 0);
    CHECK(S.timers == 1);                   /* no second timer */
    /* a failed start reports nothing */
    web_ota_server_stop();
    S.log_len = 0;
    S.log[0] = 0;
    S.start_ret = ESP_FAIL;
    CHECK(web_ota_server_restart() == ESP_FAIL);
    CHECK(!stub_logged("health 0x2"));
    CHECK(!stub_logged("hook_a restart=1"));
}

static void test_failed_start(void)
{
    reset();
    web_ota_register_uris(hook_a, 3);
    S.start_ret = ESP_FAIL;
    CHECK(web_ota_server_start() == NULL);
    CHECK(!stub_logged("health 0x2"));
    CHECK(!stub_logged("hook_a restart=0"));
}

static void test_registration_rules(void)
{
    reset();
    CHECK(web_ota_register_uris(NULL, 1) == ESP_ERR_INVALID_ARG);
    for (int i = 0; i < WEB_OTA_MAX_HOOKS; i++)
    {
        CHECK(web_ota_register_uris(hook_nothing, 0) == ESP_OK);
    }
    CHECK(web_ota_register_uris(hook_nothing, 0) == ESP_ERR_NO_MEM);
    CHECK(s_hook_n == WEB_OTA_MAX_HOOKS);
    web_ota_server_start();
    CHECK(S.cfg.max_uri_handlers == WEB_OTA_OWN_HANDLERS);
    reset();
    web_ota_server_start();
    CHECK(web_ota_register_uris(hook_a, 3) == ESP_ERR_INVALID_STATE);
    const web_ota_gate_t g = { 0 };
    CHECK(web_ota_register_gate(&g) == ESP_ERR_INVALID_STATE);
    CHECK(s_hook_n == 0);
}

static void test_hook_over_its_count(void)
{
    /* No spare: a hook that adds more than its count loses the rest. */
    reset();
    web_ota_register_uris(hook_a, 2);
    web_ota_server_start();
    CHECK(S.cfg.max_uri_handlers == 4);
    CHECK(S.uris_refused == 1);
    CHECK(stub_logged("register /a3 1 refused: table full"));
}

static void test_core(void)
{
    reset();
    CHECK(web_ota_core() == tskNO_AFFINITY);
    web_ota_set_core(1);
    CHECK(web_ota_core() == 1);
    web_ota_server_start();
    CHECK(S.cfg.core_id == 1);
}

static void test_restart_timer_and_reboot(void)
{
    reset();
    web_ota_server_start();
    web_ota_restart_later();
    CHECK(S.timer_starts == 1);
    CHECK(S.restarts == 0);
    S.timer_cb(NULL);
    CHECK(S.restarts == 1);
    CHECK(S.timer_stops == 0 && S.tasks == 0);  /* no restart gate: as before (N15) */
    /* the reboot endpoint: its reply, then the timer */
    S.log_len = 0;
    S.log[0] = 0;
    httpd_req_t r = { .uri = "/system_reboot", .content_len = 0 };
    CHECK(system_reboot.handler(&r) == ESP_OK);
    CHECK(strcmp(S.body, "Reboot scheduled (2 s); no configuration was saved.") == 0);
    CHECK(S.timer_starts == 2);
    CHECK(stub_before("resp_send", "timer_start"));
    CHECK(strcmp(system_reboot.uri, "/system_reboot") == 0 && system_reboot.method == HTTP_POST);
}

/* ---- the upload ---- */
#define BOUNDARY "------------------------abcdef0123456789"
static char body[16384];
static size_t body_len;
static unsigned char image[9000];

static void make_upload(size_t image_len)
{
    for (size_t i = 0; i < image_len; i++)
    {
        image[i] = (unsigned char)(i * 7 + 3);
    }
    int n = snprintf(body, sizeof(body),
                     "--" BOUNDARY "\r\n"
                     "Content-Disposition: form-data; name=\"ota_file\"; filename=\"x.bin\"\r\n"
                     "Content-Type: application/octet-stream\r\n\r\n");
    memcpy(body + n, image, image_len);
    n += (int)image_len;
    n += snprintf(body + n, sizeof(body) - (size_t)n, "\r\n--" BOUNDARY "--\r\n");
    body_len = (size_t)n;
    S.rx = body;
    S.rx_len = body_len;
    S.rx_pos = 0;
}

static esp_err_t upload(void)
{
    httpd_req_t r = { .uri = "/upload/ota.bin", .content_len = body_len,
                      .user_ctx = file_upload.user_ctx };
    return file_upload.handler(&r);
}

static int gate_calls, failed_calls;
static web_ota_answer_t gate_answer;
static web_ota_answer_t gate_begin_fake(void) { gate_calls++; stub_log("gate begin"); return gate_answer; }
static void gate_failed_fake(void) { failed_calls++; stub_log("gate failed"); }

static void gate_with(web_ota_answer_t a, bool bodies)
{
    gate_calls = failed_calls = 0;
    gate_answer = a;
    const web_ota_gate_t g = {
        .ota_begin = gate_begin_fake, .ota_failed = gate_failed_fake,
        .refused_body = bodies ? "project refusal" : NULL,
        .no_answer_body = bodies ? "project no answer" : NULL,
    };
    CHECK(web_ota_register_gate(&g) == ESP_OK);
}

static void test_upload_complete(void)
{
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(9000);
    CHECK(upload() == ESP_OK);
    CHECK(gate_calls == 1 && failed_calls == 0);
    CHECK(stub_before("gate begin", "esp_ota_begin 0xfffffffe"));
    CHECK(S.begin_size == OTA_WITH_SEQUENTIAL_WRITES);     /* W14 */
    CHECK(S.written == 9000);
    CHECK(S.ends == 1 && S.aborts == 0 && S.open == 0);
    CHECK(S.set_boots == 1);
    CHECK(S.timer_starts == 1);
    CHECK(strcmp(S.status, "303 See Other") == 0);
    CHECK(stub_logged("resp_hdr Location: /"));
    CHECK(stub_before("esp_ota_set_boot_partition", "timer_start"));
    /* no restart gate: the timer restarts, with nothing asked (N15) */
    S.timer_cb(NULL);
    CHECK(S.restarts == 1 && S.set_boots == 1 && S.timer_stops == 0 && S.tasks == 0);
    CHECK(failed_calls == 0);
}

static void test_upload_without_gate(void)
{
    reset();
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(S.written == 3000 && S.timer_starts == 1);
}

static void test_gate_refused_and_no_answer(void)
{
    reset();
    gate_with(WEB_OTA_REFUSED, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);      /* ESP_OK: the server reads off the body */
    CHECK(S.err_code == HTTPD_403_FORBIDDEN);
    CHECK(strcmp(S.body, "project refusal") == 0);
    CHECK(S.begins == 0 && S.written == 0 && S.rx_pos == 0);
    CHECK(failed_calls == 0);

    reset();
    gate_with(WEB_OTA_NO_ANSWER, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(S.err_code == HTTPD_500_INTERNAL_SERVER_ERROR);
    CHECK(strcmp(S.body, "project no answer") == 0);
    CHECK(S.begins == 0 && failed_calls == 0);

    /* any answer but the two is "no answer" */
    reset();
    gate_with((web_ota_answer_t)7, false);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(S.err_code == HTTPD_500_INTERNAL_SERVER_ERROR);
    CHECK(strcmp(S.body, "the OTA gate did not answer; nothing touched") == 0);

    reset();
    gate_with(WEB_OTA_REFUSED, false);
    web_ota_server_start();
    make_upload(3000);
    upload();
    CHECK(strcmp(S.body, "OTA refused") == 0);
}

static void test_failed_exits(void)
{
    /* W12: after a start, every exit but the restart ends the session, and
     * every one tells the gate (N6). */
    struct { const char *name; int fail_at; int timeouts; esp_err_t end_ret, set_boot_ret, write_ret;
             int code; } cases[] = {
        { "reset mid-body", 4000, 0, ESP_OK, ESP_OK, ESP_OK, HTTPD_500_INTERNAL_SERVER_ERROR },
        { "stall before the first byte", -1, 4, ESP_OK, ESP_OK, ESP_OK, HTTPD_408_REQ_TIMEOUT },
        { "end fails", -1, 0, ESP_ERR_OTA_VALIDATE_FAILED, ESP_OK, ESP_OK, HTTPD_500_INTERNAL_SERVER_ERROR },
        { "set boot fails", -1, 0, ESP_OK, ESP_FAIL, ESP_OK, HTTPD_500_INTERNAL_SERVER_ERROR },
        { "write fails", -1, 0, ESP_OK, ESP_OK, ESP_FAIL, HTTPD_500_INTERNAL_SERVER_ERROR },
    };
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++)
    {
        reset();
        gate_with(WEB_OTA_GO, true);
        web_ota_server_start();
        make_upload(9000);
        S.rx_fail_at = cases[i].fail_at;
        S.rx_timeouts = cases[i].timeouts;
        S.end_ret = cases[i].end_ret;
        S.set_boot_ret = cases[i].set_boot_ret;
        S.write_ret = cases[i].write_ret;
        CHECK(upload() == ESP_FAIL);
        if (S.open != 0 || failed_calls != 1 || S.timer_starts != 0 || S.err_code != cases[i].code)
        {
            fprintf(stderr, "  case: %s (open %d, failed %d, timer %d, code %d)\n", cases[i].name,
                    S.open, failed_calls, S.timer_starts, S.err_code);
        }
        CHECK(S.open == 0);
        CHECK(failed_calls == 1);
        CHECK(S.timer_starts == 0);
        CHECK(S.err_code == cases[i].code);
    }
}

static void test_three_timeouts_do_not_drop(void)
{
    /* W13: the 4th timeout in a row drops it; 3 do not. */
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(9000);
    S.rx_timeouts = 3;
    CHECK(upload() == ESP_OK);
    CHECK(S.written == 9000 && failed_calls == 0);
}

static void test_malformed_start(void)
{
    /* W16: no blank line after the part's header: 400, nothing written. */
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    static const char bad[] = "--" BOUNDARY "\r\nContent-Type: application/octet-stream\r\nXX";
    S.rx = bad;
    S.rx_len = sizeof(bad) - 1;
    body_len = S.rx_len;
    CHECK(upload() == ESP_FAIL);
    CHECK(S.err_code == HTTPD_400_BAD_REQUEST);
    CHECK(S.written == 0 && S.open == 0 && failed_calls == 1);
}

static void test_failed_begin(void)
{
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    S.begin_ret = ESP_FAIL;
    CHECK(upload() == ESP_FAIL);
    CHECK(S.err_code == HTTPD_500_INTERNAL_SERVER_ERROR);
    CHECK(failed_calls == 1 && S.written == 0);
    CHECK(S.aborts == 0);               /* no handle given, nothing to end */
}

static void test_failed_begin_frees_its_record(void)
{
    /* N11 item 1: a begin that fails after making its update record (v5.4.2,
     * a failed erase) has that record ended too. */
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    S.begin_ret = ESP_ERR_INVALID_ARG;
    S.begin_fails_after_record = true;
    CHECK(upload() == ESP_FAIL);
    CHECK(S.err_code == HTTPD_500_INTERNAL_SERVER_ERROR);
    CHECK(S.open == 0);
    CHECK(S.aborts == 1);
    CHECK(failed_calls == 1 && S.written == 0);
}

static void test_no_update_partition(void)
{
    /* N11 item 2: no update partition gives 500 and writes nothing; no
     * assert (on the moved code the assert stops this binary here). */
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    S.have_next = false;
    CHECK(upload() == ESP_FAIL);
    CHECK(S.err_code == HTTPD_500_INTERNAL_SERVER_ERROR);
    CHECK(strcmp(S.body, "no OTA update partition") == 0);
    CHECK(S.begins == 0 && S.written == 0 && S.open == 0);
    CHECK(failed_calls == 1);
}

static void test_too_large(void)
{
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    body_len = 2000 * 1024 + 1;
    CHECK(upload() == ESP_FAIL);
    CHECK(S.err_code == HTTPD_400_BAD_REQUEST);
    CHECK(S.begins == 0 && failed_calls == 1);
    /* N11 item 3: the reply states the limit as applied, 2,000 KiB */
    CHECK(strcmp(S.body, "File size must be less than 2000 KiB!") == 0);
    CHECK(MAX_FILE_SIZE == 2000 * 1024);
}

static void test_at_the_limit(void)
{
    /* A body of exactly 2,000 KiB is within the limit. */
    reset();
    gate_with(WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    body_len = 2000 * 1024;
    upload();
    CHECK(S.begins == 1);
    CHECK(strcmp(S.body, "File size must be less than 2000 KiB!") != 0);
}

static void test_multipart_start_for_projects(void)
{
    /* The exported reader, as a project's upload uses it (max_timeouts 0
     * retries timeouts for ever). */
    reset();
    make_upload(100);
    S.rx_timeouts = 9;
    char buf[4096];
    int timeouts = 0;
    size_t filled = 0, data_off = 0, trailer = 0;
    httpd_req_t r = { .uri = "/upload/x", .content_len = body_len };
    CHECK(web_ota_multipart_start_read(&r, buf, sizeof(buf), 0, &timeouts, &filled, &data_off,
                                       &trailer) == WEB_OTA_MP_START_OK);
    CHECK(timeouts == 0);
    CHECK(memcmp(buf + data_off, image, 100) == 0);
    CHECK(trailer == strlen("--" BOUNDARY "\r\n") + 4);
}

/* ---- the restart gate (N15) ---- */
static int rgate_calls[2][2];               /* [cause][moment] */
static web_ota_answer_t rgate_answer[2];    /* [moment] */
static web_ota_answer_t rgate_fake(web_ota_restart_cause_t c, web_ota_restart_moment_t m)
{
    rgate_calls[c][m]++;
    stub_log("restart gate cause=%d moment=%d", (int)c, (int)m);
    return rgate_answer[m];
}

static void rgate_with(web_ota_answer_t requested, web_ota_answer_t now, bool body)
{
    memset(rgate_calls, 0, sizeof(rgate_calls));
    rgate_answer[WEB_OTA_RESTART_REQUESTED] = requested;
    rgate_answer[WEB_OTA_RESTART_NOW] = now;
    const web_ota_restart_gate_t g = { .restart = rgate_fake,
                                       .refused_body = body ? "project restart refusal" : NULL };
    CHECK(web_ota_register_restart_gate(&g) == ESP_OK);
}

/* The 2 s timer fires; the task it starts, if any, runs. */
static void fire(void)
{
    const int before = S.tasks;
    S.timer_cb(NULL);
    if (S.tasks > before)
    {
        S.task_fn[S.tasks - 1](NULL);
    }
}

static esp_err_t reboot_request(void)
{
    httpd_req_t r = { .uri = "/system_reboot", .content_len = 0 };
    return system_reboot.handler(&r);
}

static void test_restart_gate_registration(void)
{
    reset();
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    CHECK(s_rgate.restart == rgate_fake);
    CHECK(web_ota_register_restart_gate(NULL) == ESP_OK);
    CHECK(s_rgate.restart == NULL);
    web_ota_server_start();
    const web_ota_restart_gate_t g = { .restart = rgate_fake };
    CHECK(web_ota_register_restart_gate(&g) == ESP_ERR_INVALID_STATE);
    CHECK(s_rgate.restart == NULL);
}

static void test_restart_gate_reboot(void)
{
    /* go ahead twice: the reply, the timer, then the task restarts */
    reset();
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    web_ota_set_core(1);
    web_ota_server_start();
    CHECK(reboot_request() == ESP_OK);
    CHECK(rgate_calls[WEB_OTA_RESTART_REBOOT][WEB_OTA_RESTART_REQUESTED] == 1);
    CHECK(strcmp(S.body, "Reboot scheduled (2 s); no configuration was saved.") == 0);
    CHECK(stub_before("restart gate cause=1 moment=0", "resp_send"));
    CHECK(S.timer_starts == 1 && S.restarts == 0);
    fire();
    CHECK(S.timer_stops == 1);
    CHECK(S.tasks == 1 && strcmp(S.task_name[0], "web_ota_rst") == 0);
    CHECK(S.task_core[0] == 1 && S.task_stack[0] == RESTART_TASK_STACK);
    CHECK(rgate_calls[WEB_OTA_RESTART_REBOOT][WEB_OTA_RESTART_NOW] == 1);
    CHECK(rgate_calls[WEB_OTA_RESTART_IMAGE][WEB_OTA_RESTART_NOW] == 0);
    CHECK(S.restarts == 1 && S.set_boots == 0);
    CHECK(stub_before("restart gate cause=1 moment=1", "esp_restart"));

    /* refused when requested: 403 with the project's body, nothing restarts */
    reset();
    rgate_with(WEB_OTA_REFUSED, WEB_OTA_GO, true);
    web_ota_server_start();
    CHECK(reboot_request() == ESP_OK);
    CHECK(S.err_code == HTTPD_403_FORBIDDEN && strcmp(S.body, "project restart refusal") == 0);
    CHECK(S.timer_starts == 0 && S.restarts == 0);

    /* a NULL body sends a generic one; any answer but go ahead refuses */
    reset();
    rgate_with(WEB_OTA_NO_ANSWER, WEB_OTA_GO, false);
    web_ota_server_start();
    CHECK(reboot_request() == ESP_OK);
    CHECK(S.err_code == HTTPD_403_FORBIDDEN
          && strcmp(S.body, "restart refused; nothing restarts") == 0);
    CHECK(S.timer_starts == 0);

    /* refused at the moment: nothing restarts, and the timer is stopped */
    reset();
    rgate_with(WEB_OTA_GO, WEB_OTA_REFUSED, true);
    web_ota_server_start();
    CHECK(reboot_request() == ESP_OK);
    fire();
    CHECK(rgate_calls[WEB_OTA_RESTART_REBOOT][WEB_OTA_RESTART_NOW] == 1);
    CHECK(S.restarts == 0 && S.timer_stops == 1 && s_pending == PENDING_NONE);

    /* the task does not start: nothing restarts */
    reset();
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    web_ota_server_start();
    CHECK(reboot_request() == ESP_OK);
    S.task_create_fails = true;
    fire();
    CHECK(S.restarts == 0 && s_pending == PENDING_NONE);
    CHECK(rgate_calls[WEB_OTA_RESTART_REBOOT][WEB_OTA_RESTART_NOW] == 0);
}

static void test_restart_gate_image(void)
{
    /* go ahead twice: 303, and the boot partition only at the moment */
    reset();
    gate_with(WEB_OTA_GO, true);
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(rgate_calls[WEB_OTA_RESTART_IMAGE][WEB_OTA_RESTART_REQUESTED] == 1);
    CHECK(stub_before("esp_ota_end", "restart gate cause=0 moment=0"));
    CHECK(S.ends == 1 && S.open == 0 && S.written == 3000);
    CHECK(S.set_boots == 0 && S.timer_starts == 1);
    CHECK(strcmp(S.status, "303 See Other") == 0);
    CHECK(failed_calls == 0);
    fire();
    CHECK(rgate_calls[WEB_OTA_RESTART_IMAGE][WEB_OTA_RESTART_NOW] == 1);
    CHECK(S.set_boots == 1 && S.restarts == 1 && failed_calls == 0);
    CHECK(stub_before("restart gate cause=0 moment=1", "esp_ota_set_boot_partition"));
    CHECK(stub_before("esp_ota_set_boot_partition", "esp_restart"));

    /* refused when requested: 403, the update ended, no boot partition,
     * ota_failed(), nothing restarts */
    reset();
    gate_with(WEB_OTA_GO, true);
    rgate_with(WEB_OTA_REFUSED, WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(S.err_code == HTTPD_403_FORBIDDEN && strcmp(S.body, "project restart refusal") == 0);
    CHECK(S.ends == 1 && S.open == 0);
    CHECK(S.set_boots == 0 && S.timer_starts == 0 && S.restarts == 0);
    CHECK(failed_calls == 1);

    /* refused at the moment: the running image stays the boot image,
     * ota_failed(), nothing restarts */
    reset();
    gate_with(WEB_OTA_GO, true);
    rgate_with(WEB_OTA_GO, WEB_OTA_REFUSED, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(failed_calls == 0);
    fire();
    CHECK(S.set_boots == 0 && S.restarts == 0 && failed_calls == 1);
    CHECK(s_pending == PENDING_NONE && s_pending_image == NULL);

    /* go ahead at the moment, but the boot partition is not set */
    reset();
    gate_with(WEB_OTA_GO, true);
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    S.set_boot_ret = ESP_FAIL;
    fire();
    CHECK(S.set_boots == 1 && S.restarts == 0 && failed_calls == 1);

    /* the task does not start */
    reset();
    gate_with(WEB_OTA_GO, true);
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    S.task_create_fails = true;
    fire();
    CHECK(S.set_boots == 0 && S.restarts == 0 && failed_calls == 1);
}

static void test_restart_gate_causes(void)
{
    /* a reboot request while a new image waits: the image is asked */
    reset();
    gate_with(WEB_OTA_GO, true);
    rgate_with(WEB_OTA_GO, WEB_OTA_GO, true);
    web_ota_server_start();
    make_upload(3000);
    CHECK(upload() == ESP_OK);
    CHECK(reboot_request() == ESP_OK);
    fire();
    CHECK(rgate_calls[WEB_OTA_RESTART_IMAGE][WEB_OTA_RESTART_NOW] == 1);
    CHECK(rgate_calls[WEB_OTA_RESTART_REBOOT][WEB_OTA_RESTART_NOW] == 0);
    CHECK(S.set_boots == 1 && S.restarts == 1);

    /* a project's own restart after a reboot request: the reboot is asked */
    reset();
    rgate_with(WEB_OTA_GO, WEB_OTA_REFUSED, true);
    web_ota_server_start();
    CHECK(reboot_request() == ESP_OK);
    web_ota_restart_later();
    fire();
    CHECK(rgate_calls[WEB_OTA_RESTART_REBOOT][WEB_OTA_RESTART_NOW] == 1);
    CHECK(S.restarts == 0);

    /* a project's own restart alone is not gated */
    reset();
    rgate_with(WEB_OTA_REFUSED, WEB_OTA_REFUSED, true);
    web_ota_server_start();
    web_ota_restart_later();
    fire();
    CHECK(S.restarts == 1 && S.tasks == 0 && S.timer_stops == 0);
    CHECK(rgate_calls[0][0] + rgate_calls[0][1] + rgate_calls[1][0] + rgate_calls[1][1] == 0);
}

int main(void)
{
    test_start_and_table();
    test_restart();
    test_failed_start();
    test_registration_rules();
    test_hook_over_its_count();
    test_core();
    test_restart_timer_and_reboot();
    test_upload_complete();
    test_upload_without_gate();
    test_gate_refused_and_no_answer();
    test_failed_exits();
    test_three_timeouts_do_not_drop();
    test_malformed_start();
    test_failed_begin();
    test_failed_begin_frees_its_record();
    test_no_update_partition();
    test_too_large();
    test_at_the_limit();
    test_multipart_start_for_projects();
    test_restart_gate_registration();
    test_restart_gate_reboot();
    test_restart_gate_image();
    test_restart_gate_causes();
    printf("test_web_ota: %d checks, %d failed: %s\n", checks, failures, failures ? "FAIL" : "PASS");
    return failures ? 1 : 0;
}
