/*
 * gi_wican -- gen-inhibit's hooks into the shared stock code (spec 3.3,
 * shared/wican W5 and W8; port step 1a).
 *
 * The stock WiCAN code is the shared component vtrux/wican. It owns nothing of
 * the inhibitor's: everything the inhibitor needs from it goes through the
 * callbacks and the URI hook registered here, before wican_init().
 *
 * BUS-OWNER CALLBACKS (spec 3.3):
 *   - owns_bus() is gen_inhibit_refuses_write(): true in every non-OFF mode, and
 *     while a module of the image refuses a flash write (spec 3.4);
 *   - ota_begin() is the worker's update request (8.1 rows 4 and 8, 9.3): go
 *     ahead from IDLE, refused while armed, no answer within 1 s;
 *   - ota_failed() returns the worker to IDLE (8.1 row 11);
 *   - command_refused() counts refused_slcan (3.2, section 11);
 *   - the refusal bodies are this project's, byte for byte as they were in
 *     config_server.c before the move.
 *
 * PROJECT URIS (spec 3.3): /gen_inhibit and /gen_inhibit_set at every server
 * start; the abort probe in its instrument build, with gen_inhibit_owns_bus()
 * as its check and this project's refusal body; the restart-test URIs in the
 * restart-test build, at the first start only. Both are the shared
 * components' test apps since port step 1c (twai_port T13, restart_guard G5).
 * /gi_errtime in the error-timing build (gi_errtime_probe.h).
 * /gi_bench and /gi_bench_erase in the bench measurement build
 * (gi_bench_probe.h).
 * /gen_inhibit_force in the force-inhibit build (spec 6.5), at every server
 * start like the two above. /gen_inhibit_hold in every build, prod included,
 * at every server start (spec 3.3, 6.7).
 * The requests of the image's other modules (gm_image.h), at every server start,
 * such as the engine monitor's (gi_engmon_web.h). Every handler is counted in
 * GI_URI_COUNT (below).
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>

#include "esp_err.h"
#include "esp_http_server.h"

#include "wican.h"
#include "gen_inhibit.h"
#include "gi_wican.h"
#if TWAI_PORT_TXABORT_PROBE
/* Measurement build only, spec 5.2 item 9: vtrux/twai_port's test app (T13).
 * Its source is not in that component unless the switch is set, so this
 * include and the registration below are the whole of its footprint in
 * shipping code. */
#include "twai_port_txabort_probe.h"
#endif
#if RESTART_GUARD_TEST
/* Restart test build only, spec 12.4: vtrux/restart_guard's test app (G5). */
#include "restart_guard_test.h"
#endif
#if GI_INSTRUMENT_ERRTIME
/* Measurement build only, spec 7 trip 6's W (Q58): the error-timing probe. */
#include "gi_errtime_probe.h"
#endif
#if GI_INSTRUMENT_BENCH
/* Measurement build only: the WiCAN Pro's bench plan. */
#include "gi_bench_probe.h"
#endif
/* The modules' web halves. Only those in the image's list are used (GM_MODULES). */
#include "gm_image.h"
#include "gi_engmon_web.h"

/*
 * THE HANDLERS gi_register_uris() ADDS, every one counted (shared/web_ota N5,
 * shared/wican W8). vtrux/web_ota sizes the server's handler table from the
 * registered counts, with no spare. Until the move the table was stock's 21
 * plus this count, and this file asked for 0, or the restart test's 2, and
 * fitted in the slots stock's switched-off pages left free.
 */
#define GI_OWN_URI_COUNT 3              /* /gen_inhibit, /gen_inhibit_set,
                                           /gen_inhibit_hold (spec 6.7) */
#if TWAI_PORT_TXABORT_PROBE
#define GI_TXABORT_URI_COUNT 1          /* "Register the URI" (twai_port_txabort_probe.h) */
#else
#define GI_TXABORT_URI_COUNT 0
#endif
#if RESTART_GUARD_TEST
#define GI_RESTART_TEST_URI_COUNT RESTART_GUARD_TEST_URI_COUNT  /* the first start only */
#else
#define GI_RESTART_TEST_URI_COUNT 0
#endif
#if GI_INSTRUMENT_ERRTIME
#define GI_ERRTIME_COUNT GI_ERRTIME_URI_COUNT   /* /gi_errtime */
#else
#define GI_ERRTIME_COUNT 0
#endif
#if GI_FORCE_INHIBIT
#define GI_FORCE_URI_COUNT 1            /* /gen_inhibit_force (spec 3.3, 6.5) */
#else
#define GI_FORCE_URI_COUNT 0
#endif
#if GI_INSTRUMENT_BENCH
#define GI_BENCH_COUNT GI_BENCH_URI_COUNT       /* /gi_bench, /gi_bench_erase */
#else
#define GI_BENCH_COUNT 0
#endif
/* The image's modules (gm_image.h): the inhibit's are GI_OWN_URI_COUNT's. */
#define GM_INHIBIT_URIS 0
#define GM_INHIBIT_REGISTER(server) ((void)0)
#define GM_ADD_URIS(name) + GM_##name##_URIS
#define GM_REGISTER(name) GM_##name##_REGISTER(server);
#define GI_URI_COUNT (GI_OWN_URI_COUNT + GI_TXABORT_URI_COUNT + GI_RESTART_TEST_URI_COUNT \
                      + GI_ERRTIME_COUNT + GI_FORCE_URI_COUNT + GI_BENCH_COUNT \
                      GM_MODULES(GM_ADD_URIS))

/* ---- gen_inhibit control --------------------------------------------------
 * GET  /gen_inhibit                       -> state and statistics as JSON
 * POST /gen_inhibit_set?mode=N&offset=N   -> 0 off, 1 observe, 2 respond,
 *                                            3 inhibit, 4 passive
 *
 * The setter is POST so that a browser prefetch or a stray GET cannot start
 * the device transmitting. `offset` applies to RESPOND only, which emits
 * GEN_INHIBIT_PROBE_ID (0x7F0) and never 0x051. Mode 3 transmits the real
 * command ID -- see gen_inhibit.h.
 */
/*
 * D10: the size comes from gen_inhibit.h, which records why it is not 1400.
 */
static esp_err_t gen_inhibit_get_handler(httpd_req_t *req)
{
    static char out[GI_STATUS_PAGE_CAP];
    int n = gen_inhibit_get_stats_json(out, sizeof(out));
    httpd_resp_set_type(req, "application/json");
    httpd_resp_send(req, out, n);
    return ESP_OK;
}

static esp_err_t gen_inhibit_set_handler(httpd_req_t *req)
{
    char query[128];
    char val[16];
    int mode = -1;
    uint32_t offset_us = 500;

    /*
     * EVERY ERROR EXIT HERE RETURNS ESP_OK after its 400, for the reason
     * flash_write_refused() gives: ESP_FAIL closes the socket with any request
     * body unread, and lwIP's RST can then take the reply with it.
     */
    if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK)
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "expected ?mode=0|1|2|3|4[&offset=us]");
        return ESP_OK;
    }
    if (httpd_query_key_value(query, "mode", val, sizeof(val)) == ESP_OK)
    {
        mode = atoi(val);
    }
    if (httpd_query_key_value(query, "offset", val, sizeof(val)) == ESP_OK)
    {
        offset_us = (uint32_t)atoi(val);
    }
    if (mode < 0 || mode > 4)
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                            "mode must be 0..4 (3=INHIBIT, 4=PASSIVE)");
        return ESP_OK;
    }
    /*
     * Name the actual cause. This used to report "bad offset" for every
     * failure, including the one that matters most on the bench -- the bus
     * refusing to come up, which is how an arm attempt fails on an idle
     * device -- so a real arm failure read as a typo in the query string.
     */
    const esp_err_t serr = gen_inhibit_set_mode((gen_inhibit_mode_t)mode,
                                                offset_us);
    /*
     * The worker makes the change (spec 3, 2026-10-16). One it did not take
     * within 1 s was withdrawn and is never applied, so say that rather than
     * "cannot arm": the bus was never tried.
     */
    if (serr == ESP_ERR_TIMEOUT)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "mode change not taken by the gen_inhibit worker "
                            "within 1 s; withdrawn, not applied");
        return ESP_OK;
    }
    /* Spec 8.1 row 12: an OTA upload holds the bus. */
    if (serr == ESP_ERR_NOT_ALLOWED)
    {
        httpd_resp_send_err(req, HTTPD_403_FORBIDDEN,
                            "bus is down for a firmware update");
        return ESP_OK;
    }
    /* Another module needs the bus in normal mode (engine monitor spec M8.4). */
    if (GM_SEVERAL && serr == ESP_ERR_NOT_SUPPORTED)
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, GM_LISTEN_REFUSED);
        return ESP_OK;
    }
    /* Another change held the one slot for the whole second. */
    if (serr == ESP_ERR_NOT_FINISHED)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "another mode change was still in progress for 1 s; "
                            "this one was not posted, not applied");
        return ESP_OK;
    }
    if (serr != ESP_OK)
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                            serr == ESP_ERR_INVALID_ARG
                                ? "bad offset (max 4000 us)"
                                : "cannot arm: bus would not come up, or "
                                  "OBSERVE could not be made listen-only");
        return ESP_OK;
    }

    static char out[GI_STATUS_PAGE_CAP];    /* D10, as above */
    int n = gen_inhibit_get_stats_json(out, sizeof(out));
    httpd_resp_set_type(req, "application/json");
    httpd_resp_send(req, out, n);
    return ESP_OK;
}

/*
 * POST /gen_inhibit_hold?on=1|0 -> the hold on or off (spec 6.7), in every
 * build. POST for the setter's reason. The worker applies it
 * (gen_inhibit_set_hold()); the answer is the status page, which carries
 * `hold`. Every error exit returns ESP_OK after its error status, for the
 * reason gen_inhibit_set_handler() gives.
 *
 * THE ANSWERS (the reviewer's, 2026-12-16; the Android app is built to
 * them). 2xx only when the worker has applied the request; otherwise non-2xx
 * with a body that names the reason (spec 11):
 *   200 + the status page          applied
 *   400 "expected ?on=1|0"         no query, no `on`, or a value not 0 or 1
 *   500 "...not taken ... within 1 s; withdrawn, not applied"
 *   500 "another change held the slot for 1 s; ...not applied"
 *   405 (the server's own)         any method but POST
 * The request body is not read: the request is the query alone.
 */
static esp_err_t gen_inhibit_hold_handler(httpd_req_t *req)
{
    char query[64];
    char val[8];

    if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK
        || httpd_query_key_value(query, "on", val, sizeof(val)) != ESP_OK
        || (val[0] != '0' && val[0] != '1') || val[1] != '\0')
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "expected ?on=1|0");
        return ESP_OK;
    }
    const esp_err_t herr = gen_inhibit_set_hold(val[0] == '1');
    if (herr == ESP_ERR_TIMEOUT)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "hold change not taken by the gen_inhibit "
                            "worker within 1 s; withdrawn, not applied");
        return ESP_OK;
    }
    if (herr == ESP_ERR_NOT_FINISHED)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "another change held the slot for 1 s; "
                            "this one was not posted, not applied");
        return ESP_OK;
    }
    if (herr != ESP_OK)     /* not reached from this task; named if it is */
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "hold change refused by the gen_inhibit worker; "
                            "not applied");
        return ESP_OK;
    }

    /* 200: the worker has applied it. The body is the status page. */
    static char out[GI_STATUS_PAGE_CAP];    /* D10, as above */
    int n = gen_inhibit_get_stats_json(out, sizeof(out));
    httpd_resp_set_type(req, "application/json");
    httpd_resp_send(req, out, n);
    return ESP_OK;
}

static const httpd_uri_t gen_inhibit_hold_uri = {
    .uri = "/gen_inhibit_hold", .method = HTTP_POST,
    .handler = gen_inhibit_hold_handler, .user_ctx = NULL
};

#if GI_FORCE_INHIBIT
/*
 * POST /gen_inhibit_force?on=1|0 -> force-inhibit on or off (spec 6.5), in the
 * forceinh build only. POST for the setter's reason. The worker applies it
 * (gen_inhibit_set_force()); the answer is the status page, which carries
 * `force_inhibit`, as the setter's is. Every error exit returns ESP_OK after
 * its error status, for the reason gen_inhibit_set_handler() gives.
 */
static esp_err_t gen_inhibit_force_handler(httpd_req_t *req)
{
    char query[64];
    char val[8];

    if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK
        || httpd_query_key_value(query, "on", val, sizeof(val)) != ESP_OK
        || (val[0] != '0' && val[0] != '1') || val[1] != '\0')
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST, "expected ?on=1|0");
        return ESP_OK;
    }
    const esp_err_t ferr = gen_inhibit_set_force(val[0] == '1');
    if (ferr == ESP_ERR_TIMEOUT)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "force-inhibit change not taken by the gen_inhibit "
                            "worker within 1 s; withdrawn, not applied");
        return ESP_OK;
    }
    if (ferr != ESP_OK)     /* ESP_ERR_NOT_FINISHED: the slot was busy */
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "another change held the slot for 1 s; "
                            "this one was not posted, not applied");
        return ESP_OK;
    }

    static char out[GI_STATUS_PAGE_CAP];    /* D10, as above */
    int n = gen_inhibit_get_stats_json(out, sizeof(out));
    httpd_resp_set_type(req, "application/json");
    httpd_resp_send(req, out, n);
    return ESP_OK;
}

static const httpd_uri_t gen_inhibit_force_uri = {
    .uri = "/gen_inhibit_force", .method = HTTP_POST,
    .handler = gen_inhibit_force_handler, .user_ctx = NULL
};
#endif

static const httpd_uri_t gen_inhibit_uri = {
    .uri = "/gen_inhibit", .method = HTTP_GET,
    .handler = gen_inhibit_get_handler, .user_ctx = NULL
};
static const httpd_uri_t gen_inhibit_set_uri = {
    .uri = "/gen_inhibit_set", .method = HTTP_POST,
    .handler = gen_inhibit_set_handler, .user_ctx = NULL
};

static void gi_register_uris(httpd_handle_t server, bool restart)
{
    httpd_register_uri_handler(server, &gen_inhibit_uri);
    httpd_register_uri_handler(server, &gen_inhibit_set_uri);
    httpd_register_uri_handler(server, &gen_inhibit_hold_uri);     /* spec 6.7 */
#if TWAI_PORT_TXABORT_PROBE
    /* The refusal body is the one the probe gave before it moved. */
    twai_port_txabort_register(server, gen_inhibit_owns_bus,
                               "gen_inhibit owns the bus; POST "
                               "/gen_inhibit_set?mode=0 first");
#endif
#if GI_INSTRUMENT_ERRTIME
    gi_errtime_register(server);
#endif
#if GI_INSTRUMENT_BENCH
    gi_bench_register(server);
#endif
#if GI_FORCE_INHIBIT
    httpd_register_uri_handler(server, &gen_inhibit_force_uri);
#endif
    GM_MODULES(GM_REGISTER)
#if RESTART_GUARD_TEST
    /* At the first start only. A full table cannot displace an existing
     * handler, and the table has slots for these (gi_wican_register()). */
    if (!restart)
    {
        restart_guard_test_register(server);
    }
#else
    (void)restart;
#endif
}

/* gen_inhibit_ota_begin()'s answer, as the OTA handler's (gen_inhibit.h). */
static wican_ota_answer_t gi_ota_begin(void)
{
    const esp_err_t ob = gen_inhibit_ota_begin();
    if (ob == ESP_OK)
    {
        return WICAN_OTA_GO;
    }
    if (ob == ESP_ERR_INVALID_STATE)
    {
        return WICAN_OTA_REFUSED;       /* armed */
    }
    return WICAN_OTA_NO_ANSWER;         /* not taken within 1 s */
}

/*
 * The refusals' texts are the image's, fixed at boot: the stock code copies them
 * when they are registered. GM_ALSO_DISARM is what the other modules add: an
 * armed one owns the bus too (spec 9.3), with the inhibit off.
 */
static const wican_bus_owner_t s_gi_bus_owner = {
    .owns_bus        = gen_inhibit_refuses_write,
    .ota_begin       = gi_ota_begin,
    .ota_failed      = gen_inhibit_ota_failed,
    .command_refused = gen_inhibit_note_refused_slcan,
    .flash_write_refused_body = "gen_inhibit is armed; a flash write would stall CAN "
                                "receive. POST /gen_inhibit_set?mode=0 first" GM_ALSO_DISARM,
    .ota_refused_body         = "gen_inhibit is armed; POST /gen_inhibit_set?mode=0 first" GM_ALSO_DISARM,
    .ota_no_answer_body       = "gen_inhibit worker did not answer within 1 s; "
                                "nothing touched",
};

void gi_wican_register(void)
{
    /* Port 0 first: the stock code's CAN calls are can_port's on it (spec 3.3). */
    gen_inhibit_port_register();
    wican_register_bus_owner(&s_gi_bus_owner);
    wican_register_uris(gi_register_uris, GI_URI_COUNT);
}
