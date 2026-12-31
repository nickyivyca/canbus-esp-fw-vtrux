/*
 * The engine monitor module in the whole firmware (engine-monitor/SPEC.md M8; gen-inhibit SPEC 1
 * goal 2, 8.1 and 9.3; user, 2026-12-30, Q188), on the mock-HAL shim: the worker, the core, the module
 * and its request handlers as shipped. Gen-inhibit tester, 2026-12-30. Built by build.sh with
 * NN_TEST=engmon_test.c, SPEC_BOARD=wican_pro and host_env.ENGMON_BUILD_ARGS. One case per process
 * (`engmon_test <case>`; no argument lists them).
 *
 * What the module decides by itself (M2 to M7) is judged by tools/engine_sim/engmon_check.py. Here:
 *   em_requests   M8.1: the two requests are there, POST only; 200 with the page, 400
 *   em_update     M8.1, SPEC 8.1: 403 while a firmware update holds the bus, nothing changed
 *   em_refused    M8.1, M8.4, M2.3: 409 with a reason, in OBSERVE and with both monitors complete
 *   em_boot_verify, em_boot_radio   SPEC 5.1 item 3, 7 condition 10: 409 until the boot's flash writes are done
 *   em_no_bus     M8.1: 409 for a bus that does not come up, or a controller off the bus
 *   em_releases   M2.5: a release of SPEC 6 latches and the run goes on; no diag page with the inhibit OFF
 *   em_late       M8.1: 500 when the worker does not take it within 1 s; never applied later
 *   em_status     M8.2: the object, in the states of a drive: waits, a run, the end, the time
 *   em_monitors   M8.2, M2.4: monitors_done and monitors_live
 *   em_trips      M8.2: a trip and its reason, one of the intercept's own too
 *   em_answer     M3.1, M3.2: one answer to each VCM frame of a run, all its bytes, on the wire in time
 *   em_intercept  M7's last row, SPEC 7 trips 6, 7 and 8: they end a run, each with its own reason
 *   em_withdrawn  SPEC 5.2 item 5: an answer that waits when its run ends never reaches the wire
 *   em_bus_lost   M8.2, SPEC 8.1 rows 5, 7 and 9: off_reason bus_lost, a run ends, and it is not a trip
 *   em_names      M8.2: every other trip's name, and the end speed_old, each from its own cause
 *   em_time       M8.2, M2.8: off_reason time_limit after 2 h of running time
 *   em_dry        M2, M2.7, M8.2: a dry run shows its torque, sends no 0x051 and leaves out two trips
 *   em_bus        M8.4: the bus comes up for the module alone, and goes when both are off
 *   em_observe    M8.4: OBSERVE is refused (400) while the module is armed; the other modes are not
 *   em_upload     M8.5: an update is refused while the module is armed, and not after a disarm
 *   em_busy       M8.6, goal 2: with the inhibit answering, no run and no trip; `intercept_busy`
 *
 *   em_diag_when  M8.3, engmon_diag_schema.md: the seven pages, every 1.2 s, while either is armed
 *   em_diag_names M8.3: a state for every value of 0x7FA's names
 *
 * THE DIAG FRAMES 0x7FA AND 0x7FB (M8.3; user, 2026-12-31, Q204) are judged by engmon_diag_check.py, with
 * cantools and the module's own DBC. For it, EM_DIAG=1 in the environment makes every case print a line for each
 * diag frame that the driver takes, with the page's object from just before and just after it. Without it nothing
 * is printed, and em_diag_when and em_diag_names judge only that they reached their states.
 *
 * Not here: 405, which the real server gives (here: that no other method is registered); the flash
 * writers of SPEC 5.1 item 3, which ask gen_inhibit_owns_bus() (em_upload reads it).
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "gi_engmon_web.h"
#include "driver/twai.h"
#include "can.h"
#include "spec_layer.h"
#include "twai_fake.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS 1000LL

static int g_pass, g_bad, g_void;

static void result(const char *cs, const char *req, const char *v, const char *detail)
{
    printf("RESULT %s %s %s %s\n", cs, req, v, detail);
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
    fflush(stdout);
}

static void judge(const char *cs, const char *req, bool ok, const char *detail)
{
    result(cs, req, ok ? "PASS" : "NOT-AS-SPECIFIED", detail);
}

/* ------------------------------------------------------------ the web server -- */

static httpd_uri_t g_uri[8];
static int         g_uris;
static struct { int status; char type[40]; char body[8192]; int answers; } g_resp;

esp_err_t httpd_register_uri_handler(httpd_handle_t server, const httpd_uri_t *u)
{
    (void)server;
    if (g_uris < 8) g_uri[g_uris++] = *u;
    return ESP_OK;
}

esp_err_t httpd_req_get_url_query_str(httpd_req_t *r, char *buf, size_t len)
{
    if (r->query == NULL) return ESP_ERR_NOT_FOUND;
    snprintf(buf, len, "%s", r->query);
    return strlen(r->query) >= len ? ESP_ERR_HTTPD_RESULT_TRUNC : ESP_OK;
}

esp_err_t httpd_query_key_value(const char *q, const char *key, char *val, size_t len)
{
    const size_t n = strlen(key);
    while (q && *q)
    {
        const char *end = strchr(q, '&');
        const size_t part = end ? (size_t)(end - q) : strlen(q);
        if (part > n && !strncmp(q, key, n) && q[n] == '=')
        {
            const size_t v = part - n - 1;
            snprintf(val, len, "%.*s", (int)v, q + n + 1);
            return v >= len ? ESP_ERR_HTTPD_RESULT_TRUNC : ESP_OK;
        }
        q = end ? end + 1 : NULL;
    }
    return ESP_ERR_NOT_FOUND;
}

esp_err_t httpd_resp_set_type(httpd_req_t *r, const char *type)
{
    (void)r;
    snprintf(g_resp.type, sizeof g_resp.type, "%s", type);
    return ESP_OK;
}

static esp_err_t answer(int status, const char *body, size_t len)
{
    g_resp.answers++;
    g_resp.status = status;
    if (len >= sizeof g_resp.body) len = sizeof g_resp.body - 1;
    memcpy(g_resp.body, body, len);
    g_resp.body[len] = 0;
    return ESP_OK;
}

esp_err_t httpd_resp_send(httpd_req_t *r, const char *buf, ssize_t len) { (void)r; return answer(200, buf, len < 0 ? strlen(buf) : (size_t)len); }

esp_err_t httpd_resp_send_err(httpd_req_t *r, httpd_err_code_t e, const char *msg)
{
    static const int CODE[] = { 500, 501, 505, 400, 401, 403, 404, 405 };
    (void)r;
    return answer(CODE[e], msg ? msg : "", msg ? strlen(msg) : 0);
}

esp_err_t httpd_resp_send_custom_err(httpd_req_t *r, const char *status, const char *msg)
{
    (void)r;
    return answer(atoi(status), msg ? msg : "", msg ? strlen(msg) : 0);
}

/* The inhibit's own request, POST /gen_inhibit_set, as shipped (build.sh takes it out of gi_wican.c). */
#include SET_HANDLER
static const httpd_uri_t SET_URI = { .uri = "/gen_inhibit_set", .method = HTTP_POST, .handler = gen_inhibit_set_handler };

/* A POST: the status, or 404 for a URI that is not registered. -1: not one answer, or a handler that
 * did not return ESP_OK (the server would then close the socket, and the answer may be lost). */
static void watch(void);
static int post(const char *uri, const char *query)
{
    watch();
    memset(&g_resp, 0, sizeof g_resp);
    for (int i = 0; i < g_uris; i++)
    {
        if (strcmp(g_uri[i].uri, uri) || g_uri[i].method != HTTP_POST) continue;
        httpd_req_t r = { .query = query };
        const esp_err_t e = g_uri[i].handler(&r);
        watch();
        return e == ESP_OK && g_resp.answers == 1 ? g_resp.status : -1;
    }
    return 404;
}

#define ARM "/engine_monitor_arm"
#define DISARM "/engine_monitor_disarm"

/* ----------------------------------------------------------------- the page -- */

static const char *page(void)
{
    static char buf[8192];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof buf);
    return buf;
}

/* A field of the object engine_monitor in `p`, as text ("" for an empty string, "?" for none). */
static const char *em_of(const char *p, const char *key)
{
    static char out[8][64];
    static int k;
    char want[48], *o = out[k++ & 7];
    snprintf(o, 64, "?");
    const char *q = strstr(p, "\"engine_monitor\":{");
    const char *end = q ? strchr(q, '}') : NULL;
    snprintf(want, sizeof want, "\"%s\":", key);
    q = q ? strstr(q, want) : NULL;
    if (!q || q > end) return o;
    q += strlen(want);
    const bool str = *q == '"';
    if (str) q++;
    int n = 0;
    while (q[n] && (str ? q[n] != '"' : q[n] != ',' && q[n] != '}') && n < 63) { o[n] = q[n]; n++; }
    o[n] = 0;
    return o;
}
static const char *em(const char *key) { return em_of(page(), key); }
static bool is(const char *key, const char *want) { return !strcmp(em(key), want); }

static long own(const char *key)
{
    char want[48];
    snprintf(want, sizeof want, "\"%s\":", key);
    const char *q = strstr(page(), want);
    if (!q) return -1;
    q += strlen(want);
    return !strncmp(q, "true", 4) ? 1 : !strncmp(q, "false", 5) ? 0 : strtol(q, NULL, 10);
}

/* ---------------------------------------------------------------- the truck -- */

/* Coasting at 65 mph, the VCM idling the engine: M4.1's conditions. */
static struct { int rpm, road, b0, ref; double off; int fault, key, scan, b5, b7; bool monitors, slow, hold, traffic; int vcm_dlc; uint32_t lost; double gen_off; } T;
static uint8_t g_ctr;
static long    g_vcm;      /* the VCM's 0x051 frames */
static uint8_t g_vcm_last[8];

static void truck(void)
{
    memset(&T, 0, sizeof T);
    T.rpm = 1800; T.road = 6000; T.b0 = 0x0B; T.ref = 1000; T.fault = 0xC8; T.key = 1;
}

static double idle_nm(int rpm) { return -35.3 - 5.24 * (rpm - 1000) / 1000.0; }     /* M4 */
static void le(uint8_t *d, long v) { d[0] = (uint8_t)v; d[1] = (uint8_t)(v >> 8); }
static long near(double v) { return (long)(v < 0 ? v - 0.5 : v + 0.5); }
static double off(double v) { return v < 0 ? -v : v; }
static double nm_of(const uint8_t *d) { return ((d[1] | d[2] << 8) - 32768) / 8.0; }

/* The torque that the inverter was told last: the device's answer, if one came after the VCM's. */
static double g_told;

/* EM_DIAG: the page's object now, and what engmon_diag_check.py judges the diag frames by (see the header). */
static int  g_watch = -1, g_seen;
static char g_was[900], g_last_off[32] = "boot";

static void watch(void)
{
    if (g_watch < 0) g_watch = getenv("EM_DIAG") != NULL;
    if (!g_watch) return;
    const char *p = page(), *q = strstr(p, "\"engine_monitor\":{"), *end = q ? strchr(q, '}') : NULL;
    char now[900] = "none";
    if (end) snprintf(now, sizeof now, "%.*s", (int)(end + 1 - q - (int)strlen("\"engine_monitor\":")), q + strlen("\"engine_monitor\":"));
    const char *why = em_of(p, "off_reason");
    for (; g_seen < twai_fake_sent_count(); g_seen++)
    {
        const twai_fake_frame_t *f = twai_fake_sent(g_seen);
        if (f->id < 0x7F0 || f->id > 0x7FF) continue;
        printf("DIAG %lld %03X %d%d%d ", (long long)f->t_queued, (unsigned)f->id, f->dlc, f->extd, f->rtr);
        for (int i = 0; i < f->dlc && i < 8; i++) printf("%02x", f->data[i]);
        printf(" %ld %s %s %s %s\n", own("mode"), g_last_off, why[0] && why[0] != '?' ? why : "-", g_was[0] ? g_was : now, now);
    }
    if (why[0] && why[0] != '?') snprintf(g_last_off, sizeof g_last_off, "%s", why);
    snprintf(g_was, sizeof g_was, "%s", now);
}
/* A mode change waits for the worker, on a quiet bus: look right after it. */
static esp_err_t set_mode(gen_inhibit_mode_t m, uint32_t us) { watch(); const esp_err_t e = gen_inhibit_set_mode(m, us); watch(); return e; }
#define gen_inhibit_set_mode set_mode
static void mark(const char *what) { watch(); if (g_watch > 0) printf("MARK %lld %s\n", (long long)ft_now(), what); }

/* A frame of the truck; none of the ID that a case takes away (T.lost). */
static void put(uint32_t id, const uint8_t *d, uint8_t dlc) { if (id != T.lost) ft_deliver(id, d, dlc); ft_run(300); watch(); }

/* 10 ms of the bus; 80 ms on a slow one (T.slow), where every message comes once in that time, still
 * under each limit of M4 and M7 for a lost signal. */
static void ten_ms(void)
{
    uint8_t d[8];
    const int64_t t0 = ft_now();
    static int k;
    memset(d, 0, 8); le(d, 0x7FFF + T.rpm); put(0x054, d, 5);
    memset(d, 0, 8); le(d, 32768 + near((g_told + T.gen_off) * 8)); put(0x471, d, 7);
    memset(d, 0, 8); le(d + 2, 0x7FFF + T.road); put(0x5A2, d, 8);
    if (T.slow || k % 10 == 0)
    {
        memset(d, 0, 8); d[7] = (uint8_t)T.fault; put(0x617, d, 8);
        memset(d, 0, 8); d[0] = T.key ? 0x10 : 0; put(0x592, d, 8);
        if (T.monitors)
        {
            memset(d, 0, 8); d[6] = T.scan ? 0x20 : 0; put(0x63A, d, 8);
            memset(d, 0, 8); d[5] = T.b5 ? 0x40 : 0; d[7] = T.b7 ? 0x08 : 0; put(0x63C, d, 8);
        }
    }
    k++;
    memset(d, 0, 8);
    d[0] = (uint8_t)T.b0; le(d + 1, 32768 + near((idle_nm(T.rpm) + T.off) * 8)); le(d + 3, 0x7FFF + T.ref); d[5] = g_ctr;
    g_ctr = (g_ctr + 1) & 15;
    g_told = nm_of(d);
    const int sent = twai_fake_sent_count();
    g_vcm++;
    memcpy(g_vcm_last, d, 8);
    put(0x051, d, T.vcm_dlc ? (uint8_t)T.vcm_dlc : 6);
    for (int i = sent; i < twai_fake_sent_count(); i++)
        if (twai_fake_sent(i)->id == 0x051) g_told = nm_of(twai_fake_sent(i)->data);
    watch();
    if (T.hold) return;
    if (T.slow) ft_run(t0 + 80 * MS - ft_now());
    /* the truck's other traffic, if a case asks for it: the worker sees a completion when a frame wakes it */
    while (ft_now() < t0 + 10 * MS) { if (T.traffic) { memset(d, 0, 8); put(0x120, d, 8); } ft_run(T.traffic ? 200 : 500); }
    watch();
}

static void drive(double s) { for (int i = 0; i < (int)(s * 100 + 0.5); i++) ten_ms(); }

/* Until `key` reads `want`, at most `s`; the seconds, or -1. */
static double drive_until(const char *key, const char *want, double s)
{
    for (int i = 0; i < (int)(s * 100); i++) { ten_ms(); if (is(key, want)) return (i + 1) / 100.0; }
    return -1;
}

/* A boot: with Wi-Fi started, or not yet (SPEC 7 condition 10). */
static void boot(bool radio)
{
    ft_reset();
    sl_reset(NULL);
    truck();
    gen_inhibit_port_register();
    gen_inhibit_init();
    if (radio) gen_inhibit_radio_started();
    em_web_register(NULL);
    ft_start_worker();
    ft_run(1000);
}
static void setup(void) { boot(true); }
static bool to_run(const char *cs, const char *mode);

static bool down(void) { return !twai_fake_installed() && !can_is_enabled() && !gen_inhibit_owns_bus(); }
static bool up(void) { return twai_fake_installed() && twai_fake_mode() == TWAI_MODE_NORMAL && gen_inhibit_owns_bus(); }
static void settle(void) { for (int i = 0; i < 200; i++) { ft_run(100); watch(); } }

/* -------------------------------------------------------------------- cases -- */

static char D[600];
#define SAY(...) snprintf(D, sizeof D, __VA_ARGS__)

static void em_requests(void)
{
    const char *cs = "em_requests";
    setup();
    int arm = 0, dis = 0, other = 0;
    for (int i = 0; i < g_uris; i++)
    {
        arm += !strcmp(g_uri[i].uri, ARM) && g_uri[i].method == HTTP_POST;
        dis += !strcmp(g_uri[i].uri, DISARM) && g_uri[i].method == HTTP_POST;
        other += g_uri[i].method != HTTP_POST;
    }
    SAY("registered: arm %d, disarm %d, not a POST %d of %d", arm, dis, other, g_uris);
    judge(cs, "post_only", arm == 1 && dis == 1 && !other && g_uris == EM_URI_COUNT, D);

    static const char *BAD[] = { NULL, "", "mode", "mode=", "mode=on", "mode=off", "mode=dry_runs", "mode=dry", "mode=DRY_RUN", "mode=2",
                                 "mode=until_passed_and_more_than_that", "x=dry_run", "mode=observe" };
    int wrong = 0;
    char first[80] = "";
    for (unsigned i = 0; i < sizeof BAD / sizeof BAD[0]; i++)
    {
        const int s = post(ARM, BAD[i]);
        if (s != 400 || !is("mode", "off") || !down())
        {
            if (!wrong++) snprintf(first, sizeof first, "?%s gave %d, mode %s", BAD[i] ? BAD[i] : "(none)", s, em("mode"));
        }
    }
    SAY("no mode or an unknown one, %d kinds: %d wrong (want 400, Off, the bus down) %s", (int)(sizeof BAD / sizeof BAD[0]), wrong, first);
    judge(cs, "400", wrong == 0, D);

    static const struct { const char *uri, *q, *mode, *req; } OK[] = {
        { ARM, "mode=dry_run", "dry_run", "arm_dry_run" }, { ARM, "mode=until_passed", "until_passed", "arm_until_passed" },
        { DISARM, NULL, "off", "disarm" }, { DISARM, NULL, "off", "disarm_in_off" }, { ARM, "a=1&mode=dry_run", "dry_run", "arm_other_key_too" } };
    for (unsigned i = 0; i < sizeof OK / sizeof OK[0]; i++)
    {
        const int s = post(OK[i].uri, OK[i].q);
        const char *m = em_of(g_resp.body, "mode");
        SAY("%s?%s: %d %s, the body's mode '%s' (want 200, the status page, '%s')", OK[i].uri, OK[i].q ? OK[i].q : "", s, g_resp.type, m, OK[i].mode);
        judge(cs, OK[i].req, s == 200 && !strcmp(g_resp.type, "application/json") && !strcmp(m, OK[i].mode)
              && g_resp.body[0] == '{' && strstr(g_resp.body, "\"uptime_ms\":") != NULL, D);
    }
}

static void em_update(void)
{
    const char *cs = "em_update";
    setup();
    const esp_err_t b = gen_inhibit_ota_begin();
    if (b != ESP_OK) { SAY("the update did not begin: 0x%x", (unsigned)b); result(cs, "setup", "VOID", D); return; }
    const int s = post(ARM, "mode=until_passed"), s2 = post(ARM, "mode=dry_run");
    const bool still = twai_fake_installed();
    SAY("armed during an update: %d and %d (want 403); driver installed %d (want 0)", s, s2, still);
    judge(cs, "403", s == 403 && s2 == 403 && !still, D);
    gen_inhibit_ota_failed();
    settle();
    drive(0.2);
    SAY("after the update failed: mode %s, driver installed %d (want off, 0: never applied)", em("mode"), twai_fake_installed());
    judge(cs, "not_applied_later", is("mode", "off") && down(), D);
    const int s3 = post(ARM, "mode=until_passed");
    SAY("then: %d, mode %s (want 200, until_passed)", s3, em("mode"));
    judge(cs, "arms_after", s3 == 200 && is("mode", "until_passed"), D);
}

static void em_refused(void)
{
    const char *cs = "em_refused";
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    for (int i = 0; i < 2; i++)
    {
        const int s = post(ARM, i ? "mode=dry_run" : "mode=until_passed");
        SAY("in OBSERVE: %d '%.100s'; mode %s, the inhibit's %ld, listen-only %d (want 409 with a reason, off, %d, 1)", s, g_resp.body, em("mode"),
            own("mode"), twai_fake_mode() == TWAI_MODE_LISTEN_ONLY, (int)GEN_INHIBIT_OBSERVE);
        judge(cs, i ? "observe_dry_run" : "observe", s == 409 && strstr(g_resp.body, "OBSERVE") && is("mode", "off")
              && own("mode") == GEN_INHIBIT_OBSERVE && twai_fake_mode() == TWAI_MODE_LISTEN_ONLY, D);
    }
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);      /* a mode in which the device hears 0x63C */
    T.monitors = true; T.b5 = T.b7 = 1;
    drive(0.3);
    const int s = post(ARM, "mode=until_passed");
    SAY("both monitors complete: %d '%.100s', mode %s (want 409 with a reason, off)", s, g_resp.body, em("mode"));
    judge(cs, "passed", s == 409 && strstr(g_resp.body, "monitor") && is("mode", "off"), D);
    T.b7 = 0;
    drive(0.3);
    const int s2 = post(ARM, "mode=until_passed");
    SAY("one of them complete: %d, mode %s (want 200, until_passed)", s2, em("mode"));
    judge(cs, "one_is_not_both", s2 == 200 && is("mode", "until_passed"), D);
}

/* SPEC 5.1 item 3 and 7 condition 10 (the reviewer, 2026-12-30): no arm while the boot's flash writes are
 * not done: the image pending verify, or Wi-Fi not started. 409 with a reason, and it arms after them. */
static void boot_writes(const char *cs, bool pending)
{
    if (pending) ft_set_image_state(ESP_OTA_IMG_PENDING_VERIFY);
    boot(pending);
    for (int i = 0; i < 2; i++)
    {
        const int s = post(ARM, i ? "mode=dry_run" : "mode=until_passed");
        settle();
        SAY("%s: %d '%.100s', mode %s, driver installed %d (want 409 with a reason, off, 0)", pending ? "the image pending verify" : "Wi-Fi not started",
            s, g_resp.body, em("mode"), twai_fake_installed());
        judge(cs, i ? "refused_dry_run" : "refused", s == 409 && (strstr(g_resp.body, "boot") || strstr(g_resp.body, "flash")) && is("mode", "off") && down(), D);
    }
    const int d = post(DISARM, NULL);
    SAY("a disarm then: %d, mode %s (want 200, off)", d, em("mode"));
    judge(cs, "disarm", d == 200 && is("mode", "off"), D);
    if (pending) ft_set_image_state(ESP_OTA_IMG_VALID); else gen_inhibit_radio_started();
    drive(1.5);
    SAY("the writes done, 1.5 s later: mode %s, driver installed %d (want off, 0: never applied)", em("mode"), twai_fake_installed());
    judge(cs, "not_applied_later", is("mode", "off") && down(), D);
    const int s = post(ARM, "mode=until_passed");
    SAY("then an arm: %d, mode %s (want 200, until_passed)", s, em("mode"));
    judge(cs, "arms_after", s == 200 && is("mode", "until_passed"), D);
}
static void em_boot_verify(void) { boot_writes("em_boot_verify", true); }
static void em_boot_radio(void) { boot_writes("em_boot_radio", false); }

/* 409 for a bus that does not come up, and for a controller off the bus while the inhibit is armed. */
static void em_no_bus(void)
{
    const char *cs = "em_no_bus";
    setup();
    for (int i = 0; i < 2; i++)
    {
        if (i) twai_fake_fail_start_next(ESP_FAIL); else twai_fake_fail_install_next(ESP_ERR_NO_MEM);
        const int s = post(ARM, "mode=until_passed");
        settle();
        SAY("the %s fails: %d '%.100s', mode %s, driver installed %d, owned %d (want 409 with a reason, off, 0, 0)", i ? "start" : "install", s, g_resp.body,
            em("mode"), twai_fake_installed(), gen_inhibit_owns_bus());
        judge(cs, i ? "start_fails" : "install_fails", s == 409 && strlen(g_resp.body) > 8 && is("mode", "off") && down(), D);
        const int s2 = post(ARM, "mode=until_passed");
        SAY("the next arm: %d, mode %s (want 200, until_passed)", s2, em("mode"));
        judge(cs, i ? "arms_after_start" : "arms_after_install", s2 == 200 && is("mode", "until_passed") && up(), D);
        post(DISARM, NULL);
        settle();
    }
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    drive(0.2);
    twai_fake_bus_off();
    const int s = post(ARM, "mode=until_passed");
    SAY("bus-off with the inhibit in PASSIVE: %d '%.100s', mode %s (want 409 with a reason, off)", s, g_resp.body, em("mode"));
    judge(cs, "controller_off_the_bus", s == 409 && strlen(g_resp.body) > 8 && is("mode", "off"), D);
}

/* M2.5, and the reviewer's reading of 2026-12-30: with the inhibit OFF and the module armed, a release of
 * section 6 latches as in OBSERVE, the run goes on, and nothing but 0x051 goes out. */
static void em_releases(void)
{
    const char *cs = "em_releases";
    static const uint8_t M[8] = { 0, 0, 0, 0, 0, 0, 4 << 4 };
    if (!to_run(cs, "until_passed")) return;
    const long d0 = own("disabled");
    for (int i = 0; i < 100; i++) { put(0x639, M, 8); ten_ms(); }
    const char *r = strstr(page(), "\"disable_reason\":\"");
    char why[32] = "";
    if (r) sscanf(r + strlen("\"disable_reason\":\""), "%31[^\"]", why);
    SAY("M mode for 1 s: disabled %ld then %ld, disable_reason '%s'; the module: run %s, trip '%s' (want 0, 1, m_mode, true, none)", d0, own("disabled"), why,
        em("run"), em("trip"));
    judge(cs, "latches", d0 == 0 && own("disabled") == 1 && !strcmp(why, "m_mode"), D);
    judge(cs, "run_goes_on", is("run", "true") && is("trip", ""), D);
    drive(5.0);
    int other = 0, answers = 0, diag = 0;
    for (int i = 0; i < twai_fake_sent_count(); i++)
    {
        const uint32_t id = twai_fake_sent(i)->id;
        if (id == 0x051) answers++; else if ((id >= 0x7F1 && id <= 0x7F3) || (id >= 0x7F8 && id <= 0x7FB)) diag++; else other++;
    }
    /* until 2026-12-31 no page went out here; since M8.3's frames all seven do, with the module alone armed too */
    SAY("the whole case, over 6 s: %d answers, %d diag pages, %d frames of another ID (want more than 500, more than 30, 0)", answers, diag, other);
    judge(cs, "only_answers_and_pages", answers > 500 && diag > 30 && other == 0, D);

    /* Recorded, not judged: SPEC 5.1 item 4 names the inhibit's answers, not the module's. With the inhibit
     * in PASSIVE the diag pages go out during a run: how long after the last answer was complete. */
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    T.traffic = true;
    drive_until("run", "true", 3.0);
    const int from = twai_fake_wire_count();
    drive(5.0);
    int pages = 0;
    int64_t done = -1, most = 0;
    for (int i = from; i < twai_fake_wire_count(); i++)
    {
        const twai_fake_frame_t *f = twai_fake_wire(i);
        if (f->id == 0x051) done = f->t_done;
        else if (done >= 0) { pages++; if (f->t_queued - done > most) most = f->t_queued - done; }
    }
    printf("REPORT em_releases diag pages in a run of 5 s, PASSIVE: %d, queued at most %lld us after an answer was complete\n", pages, (long long)most);
}

static void em_late(void)
{
    const char *cs = "em_late";
    setup();
    ft_hold_worker(true);
    const int64_t t0 = ft_now();
    const int s = post(ARM, "mode=until_passed");
    const double took = (ft_now() - t0) / 1e6;
    ft_hold_worker(false);
    settle();
    drive(1.5);
    SAY("the worker held: %d after %.3f s (want 500 after 1 s); later: mode %s, driver installed %d (want off, 0)", s, took, em("mode"), twai_fake_installed());
    judge(cs, "500", s == 500 && took >= 0.99 && took <= 1.05, D);
    judge(cs, "never_applied", is("mode", "off") && down(), D);
    const int s2 = post(ARM, "mode=until_passed");
    ft_hold_worker(true);
    const int s3 = post(DISARM, NULL);
    ft_hold_worker(false);
    settle();
    SAY("armed: %d; a disarm that the worker did not take: %d, and later the mode is %s (want 200, 500, until_passed)", s2, s3, em("mode"));
    judge(cs, "disarm_withdrawn", s2 == 200 && s3 == 500 && is("mode", "until_passed"), D);
}

static void em_status(void)
{
    const char *cs = "em_status";
    setup();
    SAY("at boot: mode %s, off_reason %s, run %s, trip '%s', cap_zero_rpm %s, running_ms %s", em("mode"), em("off_reason"), em("run"), em("trip"),
        em("cap_zero_rpm"), em("running_ms"));
    judge(cs, "boot", is("mode", "off") && is("off_reason", "boot") && is("run", "false") && is("trip", "") && is("cap_zero_rpm", "2100")
          && is("running_ms", "0"), D);

    /* what a start waits for, one condition at a time */
    if (post(ARM, "mode=until_passed") != 200) { result(cs, "setup", "VOID", "not armed"); return; }
    SAY("armed, nothing heard: wait %s (want signals)", em("wait"));
    judge(cs, "wait_signals", is("wait", "signals"), D);
    static const struct { const char *req; int b0, rpm, road; const char *want; } W[] = {
        { "wait_vcm_idle", 0x08, 1800, 6000, "vcm_idle" }, { "wait_engine_speed", 0x0B, 2400, 6000, "engine_speed" },
        { "wait_road_speed", 0x0B, 1800, 4000, "road_speed" } };
    for (unsigned i = 0; i < sizeof W / sizeof W[0]; i++)
    {
        T.b0 = W[i].b0; T.rpm = W[i].rpm; T.road = W[i].road;
        drive(1.5);
        SAY("wait %s, run %s (want %s, false)", em("wait"), em("run"), W[i].want);
        judge(cs, W[i].req, is("wait", W[i].want) && is("run", "false"), D);
    }
    truck();
    drive(0.5);
    SAY("all of it for 0.5 s: wait %s, run %s (want hold, false)", em("wait"), em("run"));
    judge(cs, "wait_hold", is("wait", "hold") && is("run", "false"), D);
    const double on = drive_until("run", "true", 2.0);
    SAY("a run %.2f s later (want about 0.5)", on);
    judge(cs, "run", on > 0.4 && on < 0.6, D);

    /* the run: each VCM frame gets one answer, and the page shows its torque, the cap and the time */
    const int64_t t_run = ft_now();
    T.rpm = 1700;                               /* under the target, so the torque is not 0 */
    drive(1.0);
    const int sent0 = twai_fake_sent_count();
    const long vcm0 = g_vcm;
    drive(2.0);
    int answers = 0, bad = 0;
    double last = 0;
    for (int i = sent0; i < twai_fake_sent_count(); i++)
    {
        const twai_fake_frame_t *f = twai_fake_sent(i);
        if (f->id != 0x051) continue;
        answers++;
        last = nm_of(f->data);
        bad += f->data[0] != 0x0B || last > 50.0 || last < -40.0;
    }
    SAY("%d answers to %ld VCM frames in 2 s, %d outside M6 or with another B0", answers, g_vcm - vcm0, bad);
    judge(cs, "one_answer", answers == g_vcm - vcm0 && !bad, D);
    SAY("engine_rpm %s, torque_nm %s (the last answer %.3f), cap_nm %s (want 1700, that and not 0, 50), wait '%s'", em("engine_rpm"), em("torque_nm"), last, em("cap_nm"), em("wait"));
    judge(cs, "values", is("engine_rpm", "1700") && off(last) > 1.0 && off(atof(em("torque_nm")) - last) < 0.126 && off(atof(em("cap_nm")) - 50.0) < 0.001, D);
    const long r1 = atol(em("running_ms")), w1 = (long)((ft_now() - t_run) / 1000);
    drive(1.0);
    const long r2 = atol(em("running_ms")), w2 = (long)((ft_now() - t_run) / 1000);
    SAY("running_ms %ld and %ld, %ld and %ld ms after the run's start was seen (want the same within 20)", r1, r2, w1, w2);
    judge(cs, "running_ms", labs(r1 - w1) <= 20 && labs(r2 - w2) <= 20, D);

    T.rpm = 1950;
    drive(0.5);
    SAY("at 1950 rpm: cap_nm %s (want 25)", em("cap_nm"));
    judge(cs, "cap", off(atof(em("cap_nm")) - 25.0) < 0.001, D);
    T.rpm = 1800;

    static const struct { const char *req; int b0, road; const char *want; } E[] = {
        { "end_vcm", 0x08, 6000, "vcm" }, { "end_road_speed", 0x0B, 3800, "road_speed" } };
    for (int i = 0; i < 2; i++)
    {
        T.b0 = E[i].b0; T.road = E[i].road;
        drive(0.1);
        SAY("run %s, last_end %s, trip '%s', mode %s (want false, %s, none, until_passed)", em("run"), em("last_end"), em("trip"), em("mode"), E[i].want);
        judge(cs, E[i].req, is("run", "false") && is("last_end", E[i].want) && is("trip", "") && is("mode", "until_passed"), D);
        truck();
        drive_until("run", "true", 2.0);
    }
    const long r3 = atol(em("running_ms"));
    post(DISARM, NULL);
    SAY("disarmed: mode %s, off_reason %s, run %s (want off, request, false)", em("mode"), em("off_reason"), em("run"));
    judge(cs, "off_request", is("mode", "off") && is("off_reason", "request") && is("run", "false"), D);
    post(ARM, "mode=until_passed");
    SAY("running_ms %ld at the disarm, and %s after a new arm (want 0)", r3, em("running_ms"));
    judge(cs, "new_arm_at_zero", r3 > 4000 && is("running_ms", "0"), D);
    drive(0.3);
    T.key = 0;
    drive(0.3);
    SAY("a key-off: mode %s, off_reason %s (want off, key_off)", em("mode"), em("off_reason"));
    judge(cs, "off_key", is("mode", "off") && is("off_reason", "key_off"), D);
}

static void em_monitors(void)
{
    const char *cs = "em_monitors";
    setup();
    post(ARM, "mode=until_passed");
    drive(0.3);
    SAY("0x63C not received: monitors_done %s (want null)", em("monitors_done"));
    judge(cs, "not_received", is("monitors_done", "null"), D);
    static const struct { int b5, b7; const char *want; } M[] = { { 0, 0, "0" }, { 1, 0, "1" }, { 0, 1, "1" } };
    T.monitors = true;
    for (int i = 0; i < 3; i++)
    {
        T.b5 = M[i].b5; T.b7 = M[i].b7;
        drive(0.3);
        SAY("B5 bit 6 %d, B7 bit 3 %d: monitors_done %s, live %s, mode %s (want %s, true, until_passed)", T.b5, T.b7, em("monitors_done"),
            em("monitors_live"), em("mode"), M[i].want);
        judge(cs, i == 0 ? "none" : i == 1 ? "one_b5" : "one_b7", is("monitors_done", M[i].want) && is("monitors_live", "true") && is("mode", "until_passed"), D);
    }
    T.scan = 1;
    drive(0.3);
    SAY("a scan tool connected: monitors_live %s, mode %s (want false, until_passed)", em("monitors_live"), em("mode"));
    judge(cs, "not_live", is("monitors_live", "false") && is("mode", "until_passed"), D);
    /* null only if 0x63C was never received since the boot: not after a silence, nor at a new arm */
    T.scan = 0; T.monitors = false;
    drive(3.0);
    const char *old = em("monitors_done");
    const bool old_live = !is("monitors_live", "false");
    post(DISARM, NULL);
    post(ARM, "mode=until_passed");
    SAY("0x63C gone for 3 s: monitors_done %s, live %d; after a new arm %s (want 1, 0, 1)", old, old_live, em("monitors_done"));
    judge(cs, "kept_since_the_boot", !strcmp(old, "1") && !old_live && is("monitors_done", "1"), D);
    T.monitors = true; T.b5 = T.b7 = 1;
    drive(0.3);
    SAY("both: monitors_done %s, mode %s, off_reason %s (want 2, off, passed)", em("monitors_done"), em("mode"), em("off_reason"));
    judge(cs, "both", is("monitors_done", "2") && is("mode", "off") && is("off_reason", "passed"), D);
}

static bool to_run(const char *cs, const char *mode)
{
    setup();
    char q[32];
    snprintf(q, sizeof q, "mode=%s", mode);
    if (post(ARM, q) == 200 && drive_until("run", "true", 3.0) > 0) return true;
    result(cs, "setup", "VOID", "no run");
    return false;
}

static void em_trips(void)
{
    const char *cs = "em_trips";
    if (!to_run(cs, "until_passed")) return;
    T.fault = 0xCA;
    drive(0.3);
    const int sent = twai_fake_sent_count();
    drive(1.5);
    int after = 0;
    for (int i = sent; i < twai_fake_sent_count(); i++) after += twai_fake_sent(i)->id == 0x051;
    SAY("a VCM fault: trip %s, run %s, trip_intercept '%s', 0x051 after it %d (want vcm_fault, false, none, 0)", em("trip"), em("run"), em("trip_intercept"), after);
    judge(cs, "vcm_fault", is("trip", "vcm_fault") && is("run", "false") && is("trip_intercept", "") && !after, D);
    truck();
    drive(2.0);
    SAY("the fault gone for 2 s: trip %s, run %s (want it to stay, false)", em("trip"), em("run"));
    judge(cs, "stays", is("trip", "vcm_fault") && is("run", "false"), D);
    post(ARM, "mode=until_passed");
    const double on = drive_until("run", "true", 3.0);
    SAY("armed again: trip '%s', a run after %.2f s (want none, a run)", em("trip"), on);
    judge(cs, "armed_again", is("trip", "") && on > 0, D);

    /* one of the intercept's own: an answer that fails on the wire */
    ft_fail_id(0x051, 1);
    drive(0.3);
    SAY("an answer failed on the wire: trip %s, trip_intercept '%s', run %s (want intercept, its reason, false)", em("trip"), em("trip_intercept"), em("run"));
    judge(cs, "intercept", is("trip", "intercept") && strlen(em("trip_intercept")) > 3 && is("run", "false"), D);
}

/* M3.1 and M3.2: every VCM frame of a run gets one answer, on the wire before the next one: DLC 6, the
 * VCM's B0 and speed reference, the next counter, and the torque that the page shows. */
static void em_answer(void)
{
    const char *cs = "em_answer";
    if (!to_run(cs, "until_passed")) return;
    int none = 0, many = 0, wrong = 0, page_off = 0, n = 0;
    char first[160] = "";
    for (int i = 0; i < 400; i++)
    {
        if (i == 100) T.rpm = 1700;
        if (i == 200) T.rpm = 1950;
        const int w0 = twai_fake_wire_count();
        ten_ms();
        const twai_fake_frame_t *f = NULL;
        int got = 0;
        for (int k = w0; k < twai_fake_wire_count(); k++)
            if (twai_fake_wire(k)->id == 0x051) { f = twai_fake_wire(k); got++; }
        n++;
        none += got == 0;
        many += got > 1;
        if (!f) continue;
        const bool ok = f->dlc == 6 && f->data[0] == g_vcm_last[0] && f->data[3] == g_vcm_last[3] && f->data[4] == g_vcm_last[4]
                        && f->data[5] == ((g_vcm_last[5] + 1) & 15);
        if (!ok && !wrong++)
            snprintf(first, sizeof first, "first: dlc %d, %02x .. %02x %02x %02x to %02x .. %02x %02x %02x", f->dlc, f->data[0], f->data[3], f->data[4],
                     f->data[5], g_vcm_last[0], g_vcm_last[3], g_vcm_last[4], g_vcm_last[5]);
        page_off += off(atof(em("torque_nm")) - nm_of(f->data)) > 0.126;
    }
    SAY("%d VCM frames in a run: %d with no answer before the next, %d with more than one (want 0, 0)", n, none, many);
    judge(cs, "one_each", none == 0 && many == 0, D);
    SAY("%d answers with another DLC, B0, speed reference or counter (want 0) %s", wrong, first);
    judge(cs, "bytes", wrong == 0, D);
    SAY("%d answers whose torque is not the page's (want 0)", page_off);
    judge(cs, "torque_is_the_pages", page_off == 0, D);
    T.b0 = 0x08;
    const int w1 = twai_fake_wire_count_id(0x051);
    drive(0.5);
    SAY("the VCM no longer idles the engine: %d answers in 0.5 s, from its first frame on (want 0)", twai_fake_wire_count_id(0x051) - w1);
    judge(cs, "none_after_the_end", twai_fake_wire_count_id(0x051) == w1, D);
}

/* M7's last row: the intercept's trips end a run, and the page names the intercept's reason. Trip 6 is
 * 200 error events in 10 s, trip 7 is 3 skipped answers in 1 s (or one refused), trip 8 a short 0x051
 * (SPEC 7). Below each limit nothing trips, and neither does a short frame with no run on. */
static void em_intercept(void)
{
    const char *cs = "em_intercept";
    if (!to_run(cs, "until_passed")) return;
    char why[4][64];
    for (int i = 0; i < 190; i++) { ft_err_irq_at(ft_now()); ten_ms(); }
    SAY("190 error events in 2 s: trip '%s', run %s (want none, true)", em("trip"), em("run"));
    judge(cs, "errors_below", is("trip", "") && is("run", "true"), D);
    for (int i = 0; i < 20; i++) { ft_err_irq_at(ft_now()); ten_ms(); }
    snprintf(why[0], 64, "%s", em("trip_intercept"));
    SAY("210: trip %s, trip_intercept '%s', run %s (want intercept, its reason, false)", em("trip"), why[0], em("run"));
    judge(cs, "errors", is("trip", "intercept") && strlen(why[0]) > 3 && is("run", "false"), D);
    drive(11.0);                                /* the 10 s of trip 6 are over */

    post(ARM, "mode=until_passed");
    if (drive_until("run", "true", 3.0) < 0) { result(cs, "skips", "VOID", "no run"); return; }
    drive(0.5);
    twai_fake_stall_id(0x051, 2);
    drive(0.5);
    SAY("2 answers that miss their deadline: trip '%s', run %s (want none, true)", em("trip"), em("run"));
    judge(cs, "skips_below", is("trip", "") && is("run", "true"), D);
    drive(1.5);
    twai_fake_stall_id(0x051, 3);
    drive(0.5);
    snprintf(why[1], 64, "%s", em("trip_intercept"));
    SAY("3 of them within 1 s: trip %s, trip_intercept '%s', run %s (want intercept, its reason, false)", em("trip"), why[1], em("run"));
    judge(cs, "skips", is("trip", "intercept") && strlen(why[1]) > 3 && is("run", "false"), D);

    truck();
    post(ARM, "mode=until_passed");
    if (drive_until("run", "true", 3.0) < 0) { result(cs, "refused", "VOID", "no run"); return; }
    twai_fake_refuse(0x051, 1, ESP_FAIL);
    drive(0.2);
    SAY("an answer that the driver refuses: trip %s, trip_intercept '%s', run %s (want intercept, its reason, false)", em("trip"), em("trip_intercept"), em("run"));
    judge(cs, "refused", is("trip", "intercept") && strlen(em("trip_intercept")) > 3 && is("run", "false"), D);

    truck();
    post(ARM, "mode=until_passed");
    T.b0 = 0x08;
    drive(0.5);
    T.vcm_dlc = 5;
    ten_ms();
    T.vcm_dlc = 0;
    drive(0.2);
    SAY("a VCM frame of 5 bytes with no run on: trip '%s' (want none)", em("trip"));
    judge(cs, "short_no_run", is("trip", ""), D);
    T.b0 = 0x0B;
    if (drive_until("run", "true", 3.0) < 0) { result(cs, "short", "VOID", "no run"); return; }
    T.vcm_dlc = 5;
    const int w0 = twai_fake_wire_count_id(0x051);
    ten_ms();
    T.vcm_dlc = 0;
    const int w1 = twai_fake_wire_count_id(0x051);
    drive(0.2);
    snprintf(why[2], 64, "%s", em("trip_intercept"));
    SAY("in a run: trip %s, trip_intercept '%s', run %s, answers to it %d (want intercept, its reason, false, 0)", em("trip"), why[2], em("run"), w1 - w0);
    judge(cs, "short", is("trip", "intercept") && strlen(why[2]) > 3 && is("run", "false") && w1 == w0, D);
    SAY("the reasons: '%s', '%s', '%s' (want three)", why[0], why[1], why[2]);
    judge(cs, "reasons_differ", strcmp(why[0], why[1]) && strcmp(why[1], why[2]) && strcmp(why[0], why[2]), D);
}

static long sched(const char *key)
{
    char want[48];
    const char *q = strstr(page(), "\"sched\":{");
    snprintf(want, sizeof want, "\"%s\":", key);
    q = q ? strstr(q, want) : NULL;
    return q ? strtol(q + strlen(want), NULL, 10) : -1;
}

/* SPEC 5.2 item 5: an answer that waits when its run ends is withdrawn: never on the wire, a stand-down
 * and not a skip. The run ends between two VCM frames: by a disarm, with the inhibit in PASSIVE so that
 * the bus stays up, and by a VCM fault. */
static void em_withdrawn(void)
{
    const char *cs = "em_withdrawn";
    for (int i = 0; i < 2; i++)
    {
        const char *req = i ? "at_a_trip" : "at_a_disarm";
        if (!i)
        {
            if (!to_run(cs, "until_passed")) return;
        }
        else
        {
            truck();
            if (post(ARM, "mode=until_passed") != 200 || drive_until("run", "true", 3.0) < 0) { result(cs, req, "VOID", "no run"); return; }
        }
        gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
        if (drive_until("run", "true", 3.0) < 0) { result(cs, req, "VOID", "no run in PASSIVE"); return; }
        drive(0.5);
        const long sd = sched("standdown"), sk = sched("skipped");
        T.hold = true;                          /* the cycle ends just after its VCM frame */
        twai_fake_stall_id(0x051, 1);
        const int w0 = twai_fake_wire_count_id(0x051);
        ten_ms();
        const int waits = twai_fake_tx_pending();
        if (!i) post(DISARM, NULL);
        else { const uint8_t bad[8] = { 0, 0, 0, 0, 0, 0, 0, 0xCA }; put(0x617, bad, 8); }
        settle();
        T.hold = false;
        T.b0 = 0x08;                            /* no new run */
        const int left = twai_fake_tx_pending();
        drive(0.3);
        const long sd1 = sched("standdown"), sk1 = sched("skipped");
        SAY("%d answer waited; the run ended (run %s, trip '%s'): %d in the controller, %d on the wire after, stand-downs +%ld, skips +%ld (want 1; 0, 0, +1, +0)",
            waits, em("run"), em("trip"), left, twai_fake_wire_count_id(0x051) - w0, sd1 - sd, sk1 - sk);
        if (waits != 1 || sd < 0 || sk < 0) { result(cs, req, "VOID", D); continue; }
        judge(cs, req, is("run", "false") && left == 0 && twai_fake_wire_count_id(0x051) == w0 && sd1 - sd == 1 && sk1 == sk, D);
        gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
        post(DISARM, NULL);
        settle();
    }
}

/* M8.2's bus_lost (user, 2026-12-30, Q196): the device loses the bus while the module is armed. SPEC 8.1
 * row 7 (20 receive errors in a row), row 9 (another caller takes the bus down) and row 5 (a mode request
 * of the inhibit finds the controller off the bus, and the reinstall fails: the install, or the start).
 * Each time the module goes to Off, a run ends, and it is not a trip. In row 7 the device waits after each
 * error and hears nothing for about 2 s. With a run on, M7's own trip for a lost signal comes first, once
 * the signal is 0.5 s old (M7 item 4); so "not a trip" is judged for that row with no run on. */
static void lose(int how)
{
    if (how == 0) ft_rx_error_next(20);
    else if (how == 1) { ft_as_task(3); can_disable(); ft_as_task(0); }
    else
    {
        twai_fake_bus_off();
        if (how == 2) twai_fake_fail_install_next(ESP_ERR_NO_MEM); else twai_fake_fail_start_next(ESP_FAIL);
        gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    }
}

static void em_bus_lost(void)
{
    const char *cs = "em_bus_lost";
    static const char *const HOW[] = { "receive_errors", "another_caller", "reinstall_fails", "restart_fails" };
    if (!to_run(cs, "until_passed")) return;
    ft_rx_error_next(19);
    drive(3.0);
    SAY("19 receive errors in a row: mode %s, installed %d (want until_passed, 1)", em("mode"), twai_fake_installed());
    judge(cs, "19_errors_keep_it", is("mode", "until_passed") && up(), D);
    for (int i = 0; i < 9; i++)
    {
        const int how = i % 4;
        const bool run = i < 8;                 /* the last one: receive errors with no run on */
        const char *mode = i < 4 ? "until_passed" : run ? "dry_run" : "no_run";
        char q[32], req[64];
        snprintf(q, sizeof q, "mode=%s", run ? mode : "until_passed");
        snprintf(req, sizeof req, "%s_%s", HOW[how], mode);
        truck();
        gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
        post(DISARM, NULL);
        settle();
        if (!run) T.b0 = 0x08;
        const int s = post(ARM, q);
        if (s != 200 || (run ? drive_until("run", "true", 3.0) < 0 : (drive(1.5), !is("run", "false"))))
        {
            SAY("the arm gave %d, run %s, trip '%s'", s, em("run"), em("trip"));
            result(cs, req, "VOID", D);
            continue;
        }
        const int64_t t0 = ft_now();
        double at = -1, trip_at = -1;           /* the Off, and a trip while the module was still armed */
        lose(how);
        for (int k = 0; k < 5000 && at < 0; k++)
        {
            static const uint8_t OTHER[8];
            if (is("mode", "off")) at = (ft_now() - t0) / 1e6;
            else if (trip_at < 0 && !is("trip", "")) trip_at = (ft_now() - t0) / 1e6;
            put(0x120, OTHER, 8);
            ft_run(700);
        }
        settle();
        const int w = twai_fake_wire_count_id(0x051);
        drive(0.5);
        const bool no_trip = is("trip", "") || (!how && run && trip_at > 0.45 && !strncmp(em("trip"), "lost_", 5));
        SAY("mode %s (after %.2f s), off_reason %s, run %s, trip '%s' (%.2f s), trip_intercept '%s'; owned %d, installed %d, answers after it %d "
            "(want off, bus_lost, false, %s, none, 0, 0, 0)", em("mode"), at, em("off_reason"), em("run"), em("trip"), trip_at, em("trip_intercept"),
            gen_inhibit_owns_bus(), twai_fake_installed(), twai_fake_wire_count_id(0x051) - w, !how && run ? "none or M7's lost signal first" : "none");
        judge(cs, req, at >= 0 && is("off_reason", "bus_lost") && is("run", "false") && no_trip && is("trip_intercept", "")
              && down() && twai_fake_wire_count_id(0x051) == w, D);
    }
    truck();
    const int s = post(ARM, "mode=until_passed");
    const double on = drive_until("run", "true", 3.0);
    SAY("a new arm: %d, a run after %.2f s, off_reason '%s' (want 200, a run, none)", s, on, em("off_reason"));
    judge(cs, "arms_again", s == 200 && on > 0 && is("off_reason", ""), D);

    /* the module Off already: a lost bus is not why, so the reason stays */
    post(DISARM, NULL);
    settle();
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    drive(0.2);
    lose(1);
    drive(0.2);
    SAY("the module off by a request, the inhibit in PASSIVE, and the bus taken down: off_reason %s, the inhibit's mode %ld (want request, 0)",
        em("off_reason"), own("mode"));
    judge(cs, "off_before_the_loss", is("off_reason", "request") && own("mode") == 0, D);
}

/* M8.2's names, each from its own cause: the trips that em_trips does not have, and the end speed_old. */
static void em_names(void)
{
    const char *cs = "em_names";
    static const struct { const char *trip; uint32_t lost; int rpm; double gen_off, s; } N[] = {
        { "lost_051", 0x051, 1800, 0, 1 }, { "lost_054", 0x054, 1800, 0, 1 }, { "lost_471", 0x471, 1800, 0, 1 }, { "lost_5a2", 0x5A2, 1800, 0, 1 },
        { "lost_617", 0x617, 1800, 0, 4 }, { "overspeed", 0, 3000, 0, 1 }, { "not_following", 0, 1800, 40, 3 }, { "out_of_band", 0, 1450, 0, 15 } };
    for (unsigned i = 0; i < sizeof N / sizeof N[0]; i++)
    {
        if (i == 0) { if (!to_run(cs, "until_passed")) return; }
        else
        {
            truck();
            if (post(ARM, "mode=until_passed") != 200 || drive_until("run", "true", 3.0) < 0) { result(cs, N[i].trip, "VOID", "no run"); continue; }
        }
        T.lost = N[i].lost; T.rpm = N[i].rpm; T.gen_off = N[i].gen_off;
        const double at = drive_until("trip", N[i].trip, N[i].s);
        SAY("trip %s after %.2f s, run %s, last_end '%s', trip_intercept '%s' (want %s, false, no intercept's)", em("trip"), at, em("run"), em("last_end"),
            em("trip_intercept"), N[i].trip);
        judge(cs, N[i].trip, at > 0 && is("run", "false") && is("trip_intercept", ""), D);
    }
    truck();
    post(ARM, "mode=until_passed");
    drive_until("run", "true", 3.0);
    T.lost = 0x054;
    drive(0.3);
    SAY("0x054 gone for 0.3 s: run %s, last_end %s, trip '%s' (want false, speed_old, none)", em("run"), em("last_end"), em("trip"));
    judge(cs, "speed_old", is("run", "false") && is("last_end", "speed_old") && is("trip", ""), D);
}

/* 2 h of running time (M2.8), on the slow bus. The page is read in every cycle: after the end the bus is
 * released, and a cycle then takes much longer than 80 ms. */
static void em_time(void)
{
    const char *cs = "em_time";
    if (!to_run(cs, "until_passed")) return;
    const int64_t t0 = ft_now();
    T.slow = true;
    drive_until("mode", "off", 95000 / 100.0);
    const double s = (ft_now() - t0) / 1e6;
    SAY("after %.2f s: mode %s, off_reason %s, running_ms %s, trip '%s' (want off after 7200 s, within 1 s, time_limit)", s, em("mode"),
        em("off_reason"), em("running_ms"), em("trip"));
    judge(cs, "time_limit", is("mode", "off") && is("off_reason", "time_limit") && s >= 7199.0 && s <= 7201.0 && is("trip", ""), D);
    T.slow = false;                             /* for the diag frames: they go out while the inhibit is armed */
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    drive(1.5);
}

static void em_dry(void)
{
    const char *cs = "em_dry";
    if (!to_run(cs, "dry_run")) return;
    T.rpm = 1700;
    drive(3.0);
    SAY("a dry run of 3 s: %d frames 0x051 sent, run %s, torque_nm %s, running_ms %s (want 0, true, not 0, 0)", ft_sent_count_id(0x051), em("run"),
        em("torque_nm"), em("running_ms"));
    judge(cs, "sends_nothing", ft_sent_count_id(0x051) == 0 && is("run", "true") && off(atof(em("torque_nm"))) > 1.0 && is("running_ms", "0"), D);
    /* M2.7: two trips of M7 are not judged in a dry run, and the others are */
    T.gen_off = 40;
    drive(2.0);
    SAY("0x471 40 Nm away for 2 s: trip '%s', run %s (want none, true)", em("trip"), em("run"));
    judge(cs, "not_following_not_judged", is("trip", "") && is("run", "true"), D);
    T.gen_off = 0; T.rpm = 1450;
    drive(15.0);
    SAY("1450 rpm for 15 s: trip '%s', run %s (want none, true)", em("trip"), em("run"));
    judge(cs, "band_not_judged", is("trip", "") && is("run", "true"), D);
    T.rpm = 3000;
    drive(0.3);
    SAY("3000 rpm: trip %s, run %s (want overspeed, false)", em("trip"), em("run"));
    judge(cs, "overspeed", is("trip", "overspeed") && is("run", "false"), D);
    truck();
    post(ARM, "mode=dry_run");
    if (drive_until("run", "true", 3.0) < 0) { result(cs, "short_frame", "VOID", "no run"); return; }
    T.vcm_dlc = 5;
    ten_ms();
    T.vcm_dlc = 0;
    drive(0.1);
    SAY("a VCM frame of 5 bytes: trip %s, run %s; 0x051 sent in the whole case %d (want intercept, false, 0)", em("trip"), em("run"), ft_sent_count_id(0x051));
    judge(cs, "short_frame", is("trip", "intercept") && is("run", "false") && ft_sent_count_id(0x051) == 0, D);
}

static void em_bus(void)
{
    const char *cs = "em_bus";
    setup();
    SAY("before: driver installed %d", twai_fake_installed());
    judge(cs, "down_at_boot", down(), D);
    const int n0 = twai_fake_install_count();
    post(ARM, "mode=until_passed");
    SAY("the module armed, the inhibit's mode %ld: installed %d, mode %d, owned %d, bus_on %ld (want 0, 1, normal, 1, 1)", own("mode"), twai_fake_installed(),
        (int)twai_fake_mode(), gen_inhibit_owns_bus(), own("bus_on"));
    judge(cs, "up_for_the_module", up() && own("mode") == 0 && own("bus_on") == 1 && twai_fake_install_count() == n0 + 1, D);
    post(DISARM, NULL);
    settle();
    SAY("disarmed: installed %d, owned %d (want 0, 0)", twai_fake_installed(), gen_inhibit_owns_bus());
    judge(cs, "down_after", down(), D);

    /* both, and each order of going */
    for (int order = 0; order < 2; order++)
    {
        post(ARM, "mode=until_passed");
        gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
        drive(0.1);
        const bool both = up() && own("mode") == GEN_INHIBIT_PASSIVE && is("mode", "until_passed");
        if (order) post(DISARM, NULL); else gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
        settle();
        drive(0.1);
        const bool one = up() && (order ? own("mode") == GEN_INHIBIT_PASSIVE && is("mode", "off") : own("mode") == 0 && is("mode", "until_passed"));
        if (order) gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500); else post(DISARM, NULL);
        settle();
        SAY("both armed: up %d; the %s off: up %d; both off: down %d (want 1, 1, 1)", both, order ? "module" : "inhibit", one, down());
        judge(cs, order ? "module_off_first" : "inhibit_off_first", both && one && down(), D);
    }
}

static void em_observe(void)
{
    const char *cs = "em_observe";
    if (!to_run(cs, "until_passed")) return;
    const esp_err_t r = gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    drive(1.5);         /* the bus was quiet while the setter waited, so a run that ended has started again */
    SAY("OBSERVE with the module armed: 0x%x, the inhibit's mode %ld, the module's %s, run %s, normal mode %d (want refused, 0, until_passed, true, 1)",
        (unsigned)r, own("mode"), em("mode"), em("run"), twai_fake_mode() == TWAI_MODE_NORMAL);
    judge(cs, "refused", r != ESP_OK && own("mode") == 0 && is("mode", "until_passed") && is("run", "true") && up(), D);
    if (g_uris < 8) g_uri[g_uris++] = SET_URI;
    const int s = post("/gen_inhibit_set", "mode=1");
    SAY("POST /gen_inhibit_set?mode=1: %d '%.100s', the inhibit's mode %ld, the module's %s (want 400 that names the module, 0, until_passed)", s, g_resp.body,
        own("mode"), em("mode"));
    judge(cs, "400", s == 400 && strstr(g_resp.body, "engine monitor") && own("mode") == 0 && is("mode", "until_passed"), D);
    static const gen_inhibit_mode_t M[] = { GEN_INHIBIT_RESPOND, GEN_INHIBIT_PASSIVE, GEN_INHIBIT_INHIBIT };
    int wrong = 0;
    for (int i = 0; i < 3; i++)
    {
        const esp_err_t e = gen_inhibit_set_mode(M[i], 500);
        drive(0.1);
        wrong += e != ESP_OK || own("mode") != (long)M[i] || !is("mode", "until_passed");
    }
    SAY("RESPOND, PASSIVE and INHIBIT with the module armed: %d not taken (want 0)", wrong);
    judge(cs, "others_taken", wrong == 0, D);
}

static void em_upload(void)
{
    const char *cs = "em_upload";
    for (int i = 0; i < 2; i++)
    {
        if (!i) setup();
        post(ARM, i ? "mode=dry_run" : "mode=until_passed");
        drive(0.2);
        const esp_err_t r = gen_inhibit_ota_begin();
        SAY("an update with the module armed, %s: 0x%x, owned %d, installed %d, mode %s (want refused, 1, 1, unchanged)", i ? "dry run" : "until passed",
            (unsigned)r, gen_inhibit_owns_bus(), twai_fake_installed(), em("mode"));
        judge(cs, i ? "refused_dry_run" : "refused", r != ESP_OK && up() && is("mode", i ? "dry_run" : "until_passed"), D);
    }
    post(DISARM, NULL);
    settle();
    const esp_err_t r = gen_inhibit_ota_begin();
    SAY("after the disarm: 0x%x (want ESP_OK)", (unsigned)r);
    judge(cs, "taken_after", r == ESP_OK, D);
}

/* The inhibit live and answering: the engine stopped, and its own conditions met (6 and 7). */
static void em_busy(void)
{
    const char *cs = "em_busy";
    static const uint8_t CONT[8] = { 11 << 2 }, SOC[8] = { 0x4E, 0x20 }, SHF[8] = { 0, 0, 0, 0, 0, 0, 2 << 4 }, FCN[8] = { 0, 0, 0, 0x03 };
    setup();
    post(ARM, "mode=until_passed");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    T.b0 = 0x08; T.ref = 0; T.rpm = 0;
    T.off = -idle_nm(0);                        /* the VCM asks for nothing */
    for (int i = 0; i < 400 && own("inhibit_live") != 1; i++)
    {
        put(0x440, CONT, 8); put(0x411, SOC, 8); put(0x639, SHF, 8); put(0x5A0, FCN, 8);
        ten_ms();
    }
    if (own("inhibit_live") != 1) { SAY("the inhibit did not go live: arm_block %ld", own("diag_arm_block")); result(cs, "setup", "VOID", D); return; }
    int answers = 0, torque = 0, runs = 0, other = 0;
    const int sent = twai_fake_sent_count();
    const long vcm = g_vcm;
    for (int i = 0; i < 300; i++)
    {
        put(0x440, CONT, 8); put(0x411, SOC, 8); put(0x639, SHF, 8); put(0x5A0, FCN, 8);
        if (i == 100) truck();                  /* now also all that a run of the module waits for */
        if (own("inhibit_live") == 1) { runs += !is("run", "false"); other += !is("wait", "intercept_busy"); }
        ten_ms();
    }
    for (int i = sent; i < twai_fake_sent_count(); i++)
        if (twai_fake_sent(i)->id == 0x051) { answers++; torque += nm_of(twai_fake_sent(i)->data) != 0.0; }
    SAY("while the inhibit was live: a run in %d looks, another wait than intercept_busy in %d (want 0, 0); trip '%s'", runs, other, em("trip"));
    judge(cs, "waits", runs == 0 && other == 0 && is("trip", ""), D);
    SAY("%d answers to %ld VCM frames, never more than one each (want at most as many)", answers, g_vcm - vcm);
    judge(cs, "one_user", answers > 90 && answers <= g_vcm - vcm, D);
    printf("REPORT em_busy after: inhibit_live %ld, run %s, wait '%s', answers with a torque %d\n", own("inhibit_live"), em("run"), em("wait"), torque);
}

/* When the pages go out (engmon_diag_schema.md, "When they are sent"). Judged by engmon_diag_check.py. */
static void em_diag_when(void)
{
    const char *cs = "em_diag_when";
    setup();
    mark("off");
    drive(3.0);
    mark("dry_run_alone");
    const int a = post(ARM, "mode=dry_run");
    drive(12.0);
    const bool dry = is("run", "true") && own("mode") == 0;
    mark("until_passed_alone");
    const int b = post(ARM, "mode=until_passed");
    drive(12.0);
    const bool run = is("run", "true") && own("mode") == 0;
    mark("both");
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    drive(12.0);
    const bool both = own("mode") == GEN_INHIBIT_PASSIVE && is("mode", "until_passed");
    mark("inhibit_alone");
    post(DISARM, NULL);
    drive(12.0);
    const bool inh = own("mode") == GEN_INHIBIT_PASSIVE && is("mode", "off");
    mark("off_again");
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    drive(3.0);
    mark("silent_bus");
    const int c = post(ARM, "mode=dry_run");
    for (int i = 0; i < 1200; i++) { ft_run(10 * MS); watch(); }
    mark("end");
    SAY("armed %d %d %d; dry run alone %d, a run alone %d, both %d, the inhibit alone %d (want 200 200 200, 1 1 1 1)", a, b, c, dry, run, both, inh);
    judge(cs, "states", a == 200 && b == 200 && c == 200 && dry && run && both && inh, D);
}

/* A state for each value of 0x7FA's names, each for longer than the frame's 1.2 s. The inhibit is in PASSIVE, so the
 * frames go out with the module Off too. time_limit is em_time's, intercept_busy em_busy's. */
static void em_diag_names(void)
{
    const char *cs = "em_diag_names";
    const double S = 1.5;
    int bad = 0;
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    drive(S);                                                                   /* off, boot */
    T.lost = 0x054;
    drive(1.0);
    post(ARM, "mode=until_passed");
    drive(S); bad += !is("wait", "signals");
    truck(); T.b0 = 0x08;   drive(S); bad += !is("wait", "vcm_idle");
    truck(); T.rpm = 2400;  drive(S); bad += !is("wait", "engine_speed");
    truck(); T.road = 4000; drive(S); bad += !is("wait", "road_speed");
    for (int i = 0; i < 8; i++) { truck(); T.b0 = 0x08; drive(0.3); truck(); drive(0.9); }      /* hold */
    bad += !is("wait", "hold");
    truck(); bad += drive_until("run", "true", 3.0) < 0; drive(S);
    T.b0 = 0x08; drive(S); bad += !is("last_end", "vcm");
    truck(); bad += drive_until("run", "true", 3.0) < 0;
    T.road = 3800; drive(S); bad += !is("last_end", "road_speed");
    truck(); bad += drive_until("run", "true", 3.0) < 0;
    T.lost = 0x054; drive(0.3); truck(); T.b0 = 0x08; drive(S); bad += !is("last_end", "speed_old");
    truck(); T.b0 = 0x08; T.monitors = true; drive(S); bad += !is("monitors_done", "0");
    T.b5 = 1; drive(S); bad += !is("monitors_done", "1");
    T.scan = 1; drive(S); bad += !is("monitors_live", "false");
    T.scan = 0; T.b7 = 1; drive(S); bad += !is("off_reason", "passed");
    truck(); T.monitors = true; drive(0.3);                                     /* the bits back to 0 */
    static const char *const MODE[] = { "mode=dry_run", "mode=until_passed" };
    for (int i = 0; i < 2; i++) { post(ARM, MODE[i]); bad += drive_until("run", "true", 3.0) < 0; T.rpm = 1700; drive(S); T.rpm = 1951; drive(S); T.rpm = 1800; }
    post(DISARM, NULL); drive(S); bad += !is("off_reason", "request");
    post(ARM, MODE[1]); drive(0.2); T.key = 0; drive(S); bad += !is("off_reason", "key_off");
    T.key = 1; drive(0.2);
    post(ARM, MODE[1]); drive(0.2); lose(1); drive(0.2);
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500); drive(S); bad += !is("off_reason", "bus_lost");
    static const struct { const char *trip; uint32_t lost; int rpm; double gen_off, s; } N[] = {
        { "lost_051", 0x051, 1800, 0, 1 }, { "lost_054", 0x054, 1800, 0, 1 }, { "lost_471", 0x471, 1800, 0, 1 }, { "lost_5a2", 0x5A2, 1800, 0, 1 },
        { "lost_617", 0x617, 1800, 0, 4 }, { "overspeed", 0, 3000, 0, 1 }, { "not_following", 0, 1800, 40, 3 }, { "out_of_band", 0, 1450, 0, 15 } };
    for (unsigned i = 0; i < sizeof N / sizeof N[0]; i++)
    {
        truck();
        post(ARM, MODE[1]);
        bad += drive_until("run", "true", 3.0) < 0;
        T.lost = N[i].lost; T.rpm = N[i].rpm; T.gen_off = N[i].gen_off;
        bad += drive_until("trip", N[i].trip, N[i].s) < 0;
        drive(S);
    }
    for (int i = 0; i < 3; i++)                                                 /* the VCM's fault; two of the intercept's trips */
    {
        truck();
        post(ARM, MODE[1]);
        bad += drive_until("run", "true", 3.0) < 0;
        if (i == 0) T.fault = 0xCA; else if (i == 1) ft_fail_id(0x051, 1); else T.vcm_dlc = 5;
        bad += drive_until("trip", i ? "intercept" : "vcm_fault", 1.0) < 0;
        T.vcm_dlc = 0;
        drive(S);
    }
    post(DISARM, NULL); drive(S); bad += !is("trip", "intercept");              /* off, with its trip still on the page */
    T.rpm = 2152; drive(S);                                                     /* a cap of -8.667 Nm; 1951 rpm above gives 24.833 */
    T.rpm = -3; drive(S); bad += !is("engine_rpm", "-3");                       /* 0x054 can say it; the frame says 0 */
    SAY("%d states not reached (want 0)", bad);
    judge(cs, "states", bad == 0, D);
}

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    { "em_requests", em_requests }, { "em_update", em_update }, { "em_refused", em_refused }, { "em_boot_verify", em_boot_verify },
    { "em_boot_radio", em_boot_radio }, { "em_no_bus", em_no_bus }, { "em_releases", em_releases },{ "em_late", em_late },
    { "em_status", em_status }, { "em_monitors", em_monitors }, { "em_trips", em_trips }, { "em_answer", em_answer },
    { "em_intercept", em_intercept }, { "em_withdrawn", em_withdrawn }, { "em_bus_lost", em_bus_lost }, { "em_names", em_names },
    { "em_time", em_time }, { "em_dry", em_dry },
    { "em_bus", em_bus }, { "em_observe", em_observe }, { "em_upload", em_upload }, { "em_busy", em_busy },
    { "em_diag_when", em_diag_when }, { "em_diag_names", em_diag_names },
};

int main(int argc, char **argv)
{
    const int n = (int)(sizeof CASES / sizeof CASES[0]);
    if (argc < 2) { for (int i = 0; i < n; i++) printf("%s\n", CASES[i].name); return 0; }
    for (int i = 0; i < n; i++)
    {
        if (strcmp(argv[1], CASES[i].name)) continue;
        CASES[i].fn();
        ft_stop_worker();
        printf("%s: %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", argv[1], g_pass, g_bad, g_void);
        return g_bad || g_void || !g_pass ? 1 : 0;
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
