/*
 * gi_engmon_web -- the engine monitor module's requests. See gi_engmon_web.h.
 *
 *   POST /engine_monitor_arm?mode=dry_run|until_passed
 *   POST /engine_monitor_disarm
 *
 * THE ANSWERS (engine monitor spec M8.1, user, 2026-12-30, Q188), a published
 * interface: 200 with the status page once the worker has applied it; 400 for
 * no mode or an unknown one; 403 while a firmware update holds the bus; 409
 * refused, with the reason; 500 when the worker did not take it within 1 s; 405
 * is the server's own, for a method that is not POST.
 *
 * Every error exit returns ESP_OK after its status, for the reason that
 * gen_inhibit_set_handler() gives (gi_wican.c).
 */
#include <string.h>

#include "gen_inhibit.h"
#include "gi_engmon.h"
#include "gi_engmon_dev.h"
#include "gi_engmon_web.h"

/* The reason of a refusal, or NULL if `err` is not one. */
static const char *refusal(esp_err_t err)
{
    switch (err)
    {
    case GEN_INHIBIT_ERR_EM_OBSERVE:
        return "refused: the inhibit is in OBSERVE, which is listen-only. POST "
               "/gen_inhibit_set?mode=0 first";
    case GEN_INHIBIT_ERR_EM_PASSED:
        return "refused: both monitors are already complete";
    case GEN_INHIBIT_ERR_EM_BUS:
        return "refused: the bus would not come up";
    case GEN_INHIBIT_ERR_EM_CONTROLLER:
        return "refused: the CAN controller is off the bus. Set the inhibit's "
               "mode again first";
    case GEN_INHIBIT_ERR_EM_BOOT_WRITES:
        return "refused: the boot's flash writes are not done yet. Try again";
    default:
        return NULL;
    }
}

/* Ask the worker for `mode`, and answer. */
static esp_err_t apply(httpd_req_t *req, em_mode_t mode)
{
    const esp_err_t err = gen_inhibit_set_engmon((int)mode);

    if (err == ESP_ERR_NOT_ALLOWED)
    {
        httpd_resp_send_err(req, HTTPD_403_FORBIDDEN,
                            "bus is down for a firmware update");
        return ESP_OK;
    }
    const char *why = refusal(err);
    if (why != NULL)
    {
        httpd_resp_send_custom_err(req, "409 Conflict", why);
        return ESP_OK;
    }
    if (err != ESP_OK)      /* ESP_ERR_TIMEOUT or ESP_ERR_NOT_FINISHED */
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "not taken by the gen_inhibit worker within 1 s; "
                            "withdrawn, not applied");
        return ESP_OK;
    }

    static char out[GI_STATUS_PAGE_CAP];
    const int n = gen_inhibit_get_stats_json(out, sizeof(out));
    httpd_resp_set_type(req, "application/json");
    httpd_resp_send(req, out, n);
    return ESP_OK;
}

static esp_err_t arm_handler(httpd_req_t *req)
{
    char query[64];
    char val[16];

    if (httpd_req_get_url_query_str(req, query, sizeof(query)) == ESP_OK
        && httpd_query_key_value(query, "mode", val, sizeof(val)) == ESP_OK)
    {
        if (strcmp(val, "dry_run") == 0)
        {
            return apply(req, EM_DRY_RUN);
        }
        if (strcmp(val, "until_passed") == 0)
        {
            return apply(req, EM_UNTIL_PASSED);
        }
    }
    httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                        "expected ?mode=dry_run|until_passed");
    return ESP_OK;
}

static esp_err_t disarm_handler(httpd_req_t *req)
{
    return apply(req, EM_OFF);
}

void em_web_register(httpd_handle_t server)
{
    static const httpd_uri_t arm = {
        .uri = "/engine_monitor_arm", .method = HTTP_POST,
        .handler = arm_handler, .user_ctx = NULL
    };
    static const httpd_uri_t disarm = {
        .uri = "/engine_monitor_disarm", .method = HTTP_POST,
        .handler = disarm_handler, .user_ctx = NULL
    };
    httpd_register_uri_handler(server, &arm);
    httpd_register_uri_handler(server, &disarm);
}
