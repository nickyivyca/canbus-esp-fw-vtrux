/* The web_ota unit tests' stub (README.md): every ESP-IDF call the
 * component makes returns what the case set and is recorded, in order, in
 * S.log as one line each. It models no server, driver or scheduler beyond
 * that: the handler table's size limit, the event group's bits, the receive
 * script and the OTA session's open/closed flag. */
#ifndef WEB_OTA_UNIT_STUB_H
#define WEB_OTA_UNIT_STUB_H
#include <stdbool.h>
#include <stddef.h>
#include "esp_err.h"
#include "esp_http_server.h"
#include "esp_ota_ops.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"

#define STUB_MAX_URIS 64
#define STUB_MAX_TASKS 8

typedef struct
{
    char log[32768];
    size_t log_len;

    /* the server */
    int starts, stops;
    esp_err_t start_ret;
    httpd_config_t cfg;
    const httpd_uri_t *uris[STUB_MAX_URIS];
    int n_uris;
    int uris_refused;

    /* the reply */
    int err_code;               /* httpd_resp_send_err's, -1 if none */
    char body[256];
    char status[32];
    int replies;

    /* the receive script: the body, then each timeout or failure at an offset */
    const char *rx;
    size_t rx_len, rx_pos;
    int rx_timeouts;            /* timeouts before the next chunk */
    int rx_fail_at;             /* fail (HTTPD_SOCK_ERR_FAIL) once rx_pos reaches it; -1 never */

    /* OTA */
    esp_partition_t running, next;
    bool have_next;
    esp_err_t begin_ret, write_ret, end_ret, set_boot_ret;
    bool begin_fails_after_record;  /* a failing begin makes its record and gives its handle first */
    size_t begin_size;
    int begins, open, aborts, ends, set_boots;
    size_t written;
    esp_ota_img_states_t state;
    int marked_valid, rolled_back;

    /* the timer and the restart */
    int timers;
    TickType_t timer_period;
    int timer_reload;
    TimerCallbackFunction_t timer_cb;
    int timer_starts, timer_stops;
    int restarts;

    /* tasks */
    int tasks;
    bool task_create_fails;     /* xTaskCreatePinnedToCore() fails */
    const char *task_name[STUB_MAX_TASKS];
    BaseType_t task_core[STUB_MAX_TASKS];
    TaskFunction_t task_fn[STUB_MAX_TASKS];
    uint32_t task_stack[STUB_MAX_TASKS];

    /* the event group */
    int groups;
    EventBits_t bits;
    EventBits_t waited_for;

    /* Wi-Fi */
    wifi_config_t ap_cfg, sta_cfg;
    int ap_cfg_set, sta_cfg_set;
    wifi_mode_t mode;
    wifi_ps_type_t ps;
    wifi_storage_t storage;
    int storage_set;
    char hostname[64];
    const char *hostname_ptr;
    esp_netif_ip_info_t ip_info;
    char ip_str[3][32];         /* the strings given to esp_netif_str_to_ip4, in order */
    int ip_strs;
    esp_event_handler_t handler;
    int wifi_starts;
} stub_t;

extern stub_t S;

void stub_reset(void);
void stub_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
/* Whether S.log has these lines as a subsequence, in this order. */
bool stub_log_order(const char *const *lines, size_t n);
bool stub_logged(const char *line);
/* Whether `a` comes before `b` in S.log (both logged). */
bool stub_before(const char *a, const char *b);
#endif
