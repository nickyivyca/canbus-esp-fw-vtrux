/*
 * vtrux/web_ota: the HTTP server, the OTA upload, the reboot endpoint, Wi-Fi
 * bring-up and the boot health gate (shared/web_ota SPEC.md N1). Moved from
 * vtrux/wican's config_server.c, wifi_network.c and ota_health.c (N2).
 *
 * A project, before the server starts:
 *   - may name the core for the component's tasks (web_ota_set_core(), N9);
 *   - registers its HTTP handlers, one hook per call with the number of
 *     handlers it adds (web_ota_register_uris(), N5);
 *   - may register the upload gate (web_ota_register_gate(), N6);
 *   - may register the restart gate (web_ota_register_restart_gate(), N15).
 * Then it makes the start calls in this order (N3): ota_health_init()
 * (ota_health.h) first, before NVS and the network stack; then
 * web_ota_server_start(); then wifi_network_init() (wifi_network.h) with
 * its Wi-Fi settings (N4). vtrux/wican makes these calls for a project built
 * on it.
 *
 * The component reads no storage and calls no CAN function.
 */
#ifndef WEB_OTA_H
#define WEB_OTA_H

#include <stdbool.h>
#include <stddef.h>
#include "esp_err.h"
#include "esp_http_server.h"
#include "freertos/FreeRTOS.h"

#ifdef __cplusplus
extern "C" {
#endif

/*
 * THE TASK CORE (N9): for the HTTP server, the Wi-Fi connect task and the
 * health gate task. Default tskNO_AFFINITY, as before the move. Call before
 * ota_health_init(). No effect on a single-core chip such as the ESP32-C3.
 */
void web_ota_set_core(BaseType_t core);
BaseType_t web_ota_core(void);

/*
 * PROJECT PAGES (N5). One call per hook, before web_ota_server_start(); each
 * gives the number of handlers the hook adds. The server's handler table
 * holds the component's own handlers (WEB_OTA_OWN_HANDLERS: the OTA upload
 * and the reboot endpoint) plus every registered count, worked out at start.
 * Each hook is called at the first start (restart false) and at a restart
 * (restart true), in the order the hooks were registered, after the
 * component's own handlers. A hook must add no more handlers than its count;
 * at a restart it may add fewer. The HTTP health bit (OTA_HEALTH_HTTPD) is
 * reported once every hook has returned.
 *
 * ESP_ERR_INVALID_ARG for a NULL hook, ESP_ERR_INVALID_STATE once the server
 * has been started, ESP_ERR_NO_MEM beyond WEB_OTA_MAX_HOOKS. Nothing is
 * registered in any of these cases.
 */
#define WEB_OTA_OWN_HANDLERS    2
#define WEB_OTA_MAX_HOOKS       4
typedef void (*web_ota_uri_hook_t)(httpd_handle_t server, bool restart);
esp_err_t web_ota_register_uris(web_ota_uri_hook_t hook, size_t count);

/*
 * THE UPLOAD GATE (N6). One set, registered before web_ota_server_start();
 * the struct is copied. Without it an upload always proceeds.
 *   - ota_begin(): called before the upload touches flash. WEB_OTA_GO lets
 *     the upload run; WEB_OTA_REFUSED gives 403 with refused_body; anything
 *     else gives 500 with no_answer_body. Nothing is touched in either case.
 *   - ota_failed(): called on every exit of the upload, after a "go ahead",
 *     that does not end in the restart into the new image.
 * Each runs on the HTTP server's task and bounds its own waiting; the
 * component adds no timeout. A NULL member is "always go ahead" or "nothing
 * to tell"; a NULL body sends a generic one.
 */
typedef enum
{
    WEB_OTA_GO,             /* go ahead: the upload runs */
    WEB_OTA_REFUSED,        /* 403, nothing touched */
    WEB_OTA_NO_ANSWER,      /* 500, nothing touched */
} web_ota_answer_t;

typedef struct
{
    web_ota_answer_t (*ota_begin)(void);
    void (*ota_failed)(void);
    const char *refused_body;       /* the 403 for WEB_OTA_REFUSED */
    const char *no_answer_body;     /* the 500 for any other answer */
} web_ota_gate_t;

esp_err_t web_ota_register_gate(const web_ota_gate_t *gate);

/*
 * THE RESTART GATE (N15). One callback, registered before
 * web_ota_server_start(); the struct is copied. Without it, the OTA upload
 * (N7) and the reboot endpoint (N8) restart as they did, unchanged.
 *
 * restart(cause, moment) is asked twice for each restart, with the cause,
 * WEB_OTA_RESTART_IMAGE (the new image, N7) or WEB_OTA_RESTART_REBOOT (the
 * reboot request, N8):
 *   - WEB_OTA_RESTART_REQUESTED: when the restart is requested, on the HTTP
 *     server's task;
 *   - WEB_OTA_RESTART_NOW: at the moment of the restart, 2 s later, on a
 *     short task the component starts for it (the boot partition is set on
 *     that task, which the timer task's stack may not hold).
 * WEB_OTA_GO goes ahead; any other answer is "refused". The callback bounds
 * its own waiting; the component adds no timeout.
 *   - Refused when requested: 403 with refused_body (a NULL body sends a
 *     generic one). For the new image the update is ended without setting
 *     the boot partition, and the upload gate's ota_failed() is called.
 *     Nothing restarts.
 *   - Refused at the moment: nothing restarts. With the gate registered, the
 *     boot partition is set only after "go ahead" at that moment, so the
 *     running image stays the boot image, and ota_failed() is called, on
 *     that task. A failure to start the task, or to set the boot partition,
 *     counts as refused.
 * A new image waiting for its restart is the cause asked at the moment, even
 * if a reboot request comes in the 2 s; a reboot request is the cause over a
 * project's own web_ota_restart_later(). A restart only the project asked
 * for, with web_ota_restart_later(), is not gated.
 */
typedef enum
{
    WEB_OTA_RESTART_IMAGE,      /* the new image, after an upload (N7) */
    WEB_OTA_RESTART_REBOOT,     /* POST /system_reboot (N8) */
} web_ota_restart_cause_t;

typedef enum
{
    WEB_OTA_RESTART_REQUESTED,  /* when it is requested */
    WEB_OTA_RESTART_NOW,        /* at the moment of the restart, 2 s later */
} web_ota_restart_moment_t;

typedef struct
{
    web_ota_answer_t (*restart)(web_ota_restart_cause_t cause,
                                web_ota_restart_moment_t moment);
    const char *refused_body;       /* the 403 when refused when requested */
} web_ota_restart_gate_t;

esp_err_t web_ota_register_restart_gate(const web_ota_restart_gate_t *gate);

/*
 * THE SERVER. web_ota_server_start() starts it and registers the handlers
 * (restart false); it returns the handle, or NULL if the server did not
 * start. web_ota_server_restart() starts it again after a stop, with the
 * same configuration (restart true). web_ota_server_stop() stops it.
 */
httpd_handle_t web_ota_server_start(void);
esp_err_t web_ota_server_restart(void);
void web_ota_server_stop(void);
httpd_handle_t web_ota_server(void);

/*
 * THE RESTART TIMER (N7, N8): the chip restarts 2 s after this call. The OTA
 * upload and the reboot endpoint use it; a project's page may too (stock's
 * config save does). Only after web_ota_server_start(), which makes the
 * timer. A project's own call is not gated (N15 gates N7's and N8's).
 */
void web_ota_restart_later(void);

/*
 * THE MULTIPART START (shared/wican W16; N7 for the OTA upload), for a
 * project's own upload handler (stock's /upload/car_data.json). It reads
 * into buf[0, cap) until it holds the first boundary line, the part's
 * "Type:" header line and the blank line after it, the buffer is full or
 * the body ends. WEB_OTA_MP_START_OK: *filled bytes are in buf, the part's
 * data starts at buf + *data_off, and *trailer is stock's allowance for the
 * closing boundary (the boundary line's length + 4). *timeouts counts
 * receive timeouts in a row (W13); max_timeouts 0 retries timeouts for ever.
 */
typedef enum
{
    WEB_OTA_MP_START_OK = 0,
    WEB_OTA_MP_START_MALFORMED,     /* reply 400, nothing written */
    WEB_OTA_MP_START_RECV_FAILED,   /* reply 500 */
    WEB_OTA_MP_START_STALLED,       /* max_timeouts in a row (W13) */
} web_ota_mp_start_t;

web_ota_mp_start_t web_ota_multipart_start_read(httpd_req_t *req, char *buf, size_t cap,
                                                int max_timeouts, int *timeouts,
                                                size_t *filled, size_t *data_off,
                                                size_t *trailer);

#ifdef __cplusplus
}
#endif

#endif /* WEB_OTA_H */
