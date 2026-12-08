/* The web_ota unit tests' stub; see stub.h. */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "stub.h"
#include "esp_system.h"
#include "freertos/task.h"
#include "freertos/timers.h"
#include "freertos/event_groups.h"

stub_t S;
esp_event_base_t const WIFI_EVENT = "WIFI_EVENT";
esp_event_base_t const IP_EVENT = "IP_EVENT";
static int s_timer_obj, s_group_obj, s_server_obj;
static struct esp_netif_obj { int dummy; } s_ap_netif, s_sta_netif;

void stub_reset(void)
{
    memset(&S, 0, sizeof(S));
    S.err_code = -1;
    S.rx_fail_at = -1;
    S.running = (esp_partition_t){ .type = 0, .subtype = 0x10, .address = 0x10000, .label = "ota_0" };
    S.next = (esp_partition_t){ .type = 0, .subtype = 0x11, .address = 0x1c0000, .label = "ota_1" };
    S.have_next = true;
    S.state = ESP_OTA_IMG_VALID;
}

void stub_log(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    const size_t room = sizeof(S.log) - S.log_len;
    int n = vsnprintf(S.log + S.log_len, room, fmt, ap);
    va_end(ap);
    if (n < 0 || (size_t)n + 1 >= room)
    {
        fprintf(stderr, "stub log full\n");
        abort();
    }
    S.log_len += (size_t)n;
    S.log[S.log_len++] = '\n';
    S.log[S.log_len] = 0;
}

static const char *find_line(const char *from, const char *line)
{
    const size_t n = strlen(line);
    for (const char *p = from; (p = strstr(p, line)) != NULL; p++)
    {
        if ((p == S.log || p[-1] == '\n') && p[n] == '\n')
        {
            return p;
        }
    }
    return NULL;
}

bool stub_logged(const char *line)
{
    return find_line(S.log, line) != NULL;
}

bool stub_log_order(const char *const *lines, size_t n)
{
    const char *p = S.log;
    for (size_t i = 0; i < n; i++)
    {
        p = find_line(p, lines[i]);
        if (p == NULL)
        {
            return false;
        }
        p += strlen(lines[i]);
    }
    return true;
}

bool stub_before(const char *a, const char *b)
{
    const char *pa = find_line(S.log, a), *pb = find_line(S.log, b);
    return pa != NULL && pb != NULL && pa < pb;
}

const char *esp_err_to_name(esp_err_t e)
{
    static char buf[16];
    snprintf(buf, sizeof(buf), "err %d", e);
    return buf;
}

void esp_restart(void)
{
    S.restarts++;
    stub_log("esp_restart");
}

/* ---- the server ---- */
esp_err_t httpd_start(httpd_handle_t *handle, const httpd_config_t *config)
{
    S.starts++;
    S.cfg = *config;
    stub_log("httpd_start handlers=%u core=%d stack=%u lru=%d", (unsigned)config->max_uri_handlers,
             (int)config->core_id, (unsigned)config->stack_size, (int)config->lru_purge_enable);
    if (S.start_ret != ESP_OK)
    {
        return S.start_ret;
    }
    S.n_uris = 0;
    S.uris_refused = 0;         /* each start's own table */
    *handle = &s_server_obj;
    return ESP_OK;
}

esp_err_t httpd_stop(httpd_handle_t handle)
{
    (void)handle;
    S.stops++;
    stub_log("httpd_stop");
    return ESP_OK;
}

esp_err_t httpd_register_uri_handler(httpd_handle_t handle, const httpd_uri_t *uri)
{
    if (handle != &s_server_obj)
    {
        stub_log("register on no server %s", uri->uri);
        return ESP_ERR_INVALID_ARG;
    }
    if (S.n_uris >= S.cfg.max_uri_handlers || S.n_uris >= STUB_MAX_URIS)
    {
        S.uris_refused++;
        stub_log("register %s %d refused: table full", uri->uri, (int)uri->method);
        return ESP_ERR_HTTPD_HANDLERS_FULL;
    }
    S.uris[S.n_uris++] = uri;
    stub_log("register %s %d", uri->uri, (int)uri->method);
    return ESP_OK;
}

static void reply(int code, const char *body)
{
    S.replies++;
    S.err_code = code;
    snprintf(S.body, sizeof(S.body), "%s", body ? body : "");
}

esp_err_t httpd_resp_send(httpd_req_t *r, const char *buf, ssize_t len)
{
    (void)r; (void)len;
    reply(-1, buf);
    stub_log("resp_send");
    return ESP_OK;
}

esp_err_t httpd_resp_send_err(httpd_req_t *r, httpd_err_code_t error, const char *msg)
{
    (void)r;
    reply((int)error, msg);
    stub_log("resp_send_err %d", (int)error);
    return ESP_OK;
}

esp_err_t httpd_resp_set_status(httpd_req_t *r, const char *status)
{
    (void)r;
    snprintf(S.status, sizeof(S.status), "%s", status);
    return ESP_OK;
}

esp_err_t httpd_resp_set_hdr(httpd_req_t *r, const char *field, const char *value)
{
    (void)r;
    stub_log("resp_hdr %s: %s", field, value);
    return ESP_OK;
}

esp_err_t httpd_resp_sendstr(httpd_req_t *r, const char *str)
{
    (void)r;
    reply(-1, str);
    stub_log("resp_sendstr");
    return ESP_OK;
}

int httpd_req_recv(httpd_req_t *r, char *buf, size_t len)
{
    (void)r;
    if (S.rx_timeouts > 0)
    {
        S.rx_timeouts--;
        stub_log("recv timeout");
        return HTTPD_SOCK_ERR_TIMEOUT;
    }
    if (S.rx_fail_at >= 0 && S.rx_pos >= (size_t)S.rx_fail_at)
    {
        stub_log("recv fail");
        return HTTPD_SOCK_ERR_FAIL;
    }
    size_t n = S.rx_len - S.rx_pos;
    if (n > len)
    {
        n = len;
    }
    if (n > 1436)
    {
        n = 1436;
    }
    if (n == 0)
    {
        stub_log("recv closed");
        return 0;
    }
    memcpy(buf, S.rx + S.rx_pos, n);
    S.rx_pos += n;
    return (int)n;
}

/* ---- OTA ---- */
const esp_partition_t *esp_ota_get_boot_partition(void) { return &S.running; }
const esp_partition_t *esp_ota_get_running_partition(void) { return &S.running; }

const esp_partition_t *esp_ota_get_next_update_partition(const esp_partition_t *start)
{
    (void)start;
    return S.have_next ? &S.next : NULL;
}

esp_err_t esp_ota_begin(const esp_partition_t *p, size_t size, esp_ota_handle_t *out)
{
    (void)p;
    S.begins++;
    S.begin_size = size;
    stub_log("esp_ota_begin 0x%zx", size);
    if (S.begin_ret != ESP_OK)
    {
        if (S.begin_fails_after_record)
        {
            /* as ESP-IDF v5.4.2's esp_ota_begin() when its erase fails */
            S.open = 1;
            *out = 7;
        }
        return S.begin_ret;
    }
    S.open = 1;
    *out = 7;
    return ESP_OK;
}

esp_err_t esp_ota_write(esp_ota_handle_t h, const void *data, size_t size)
{
    (void)h; (void)data;
    if (S.write_ret != ESP_OK)
    {
        return S.write_ret;
    }
    S.written += size;
    return ESP_OK;
}

esp_err_t esp_ota_end(esp_ota_handle_t h)
{
    (void)h;
    S.ends++;
    S.open = 0;
    stub_log("esp_ota_end");
    return S.end_ret;
}

esp_err_t esp_ota_abort(esp_ota_handle_t h)
{
    (void)h;
    S.aborts++;
    S.open = 0;
    stub_log("esp_ota_abort");
    return ESP_OK;
}

esp_err_t esp_ota_set_boot_partition(const esp_partition_t *p)
{
    (void)p;
    S.set_boots++;
    stub_log("esp_ota_set_boot_partition");
    return S.set_boot_ret;
}

esp_err_t esp_ota_get_state_partition(const esp_partition_t *p, esp_ota_img_states_t *s)
{
    (void)p;
    *s = S.state;
    return ESP_OK;
}

esp_err_t esp_ota_mark_app_valid_cancel_rollback(void)
{
    S.marked_valid++;
    stub_log("mark_valid");
    return ESP_OK;
}

esp_err_t esp_ota_mark_app_invalid_rollback_and_reboot(void)
{
    S.rolled_back++;
    stub_log("rollback");
    return ESP_OK;
}

/* ---- FreeRTOS ---- */
BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack,
                                   void *arg, UBaseType_t prio, TaskHandle_t *out,
                                   BaseType_t core)
{
    (void)arg; (void)prio;
    if (S.task_create_fails)
    {
        stub_log("task %s not created", name);
        return pdFALSE;
    }
    if (S.tasks < STUB_MAX_TASKS)
    {
        S.task_name[S.tasks] = name;
        S.task_core[S.tasks] = core;
        S.task_fn[S.tasks] = fn;
        S.task_stack[S.tasks] = stack;
    }
    S.tasks++;
    stub_log("task %s core=%d", name, (int)core);
    if (out != NULL)
    {
        *out = &S.tasks;
    }
    return pdPASS;
}

void vTaskDelay(TickType_t t) { (void)t; }
void vTaskDelete(TaskHandle_t t) { (void)t; stub_log("vTaskDelete"); }

TimerHandle_t xTimerCreate(const char *name, TickType_t period, UBaseType_t reload,
                           void *id, TimerCallbackFunction_t cb)
{
    (void)name; (void)id;
    S.timers++;
    S.timer_period = period;
    S.timer_reload = (int)reload;
    S.timer_cb = cb;
    stub_log("timer_create %u", (unsigned)period);
    return &s_timer_obj;
}

BaseType_t xTimerStart(TimerHandle_t t, TickType_t wait)
{
    (void)wait;
    if (t != &s_timer_obj)
    {
        stub_log("timer_start on no timer");
        return pdFALSE;
    }
    S.timer_starts++;
    stub_log("timer_start");
    return pdPASS;
}

BaseType_t xTimerStop(TimerHandle_t t, TickType_t wait)
{
    (void)wait;
    if (t != &s_timer_obj)
    {
        stub_log("timer_stop on no timer");
        return pdFALSE;
    }
    S.timer_stops++;
    stub_log("timer_stop");
    return pdPASS;
}

EventGroupHandle_t xEventGroupCreate(void)
{
    S.groups++;
    return &s_group_obj;
}

EventBits_t xEventGroupSetBits(EventGroupHandle_t g, EventBits_t b)
{
    (void)g;
    S.bits |= b;
    stub_log("set_bits 0x%x", (unsigned)b);
    return S.bits;
}

EventBits_t xEventGroupClearBits(EventGroupHandle_t g, EventBits_t b)
{
    (void)g;
    EventBits_t before = S.bits;
    S.bits &= ~b;
    return before;
}

EventBits_t xEventGroupGetBits(EventGroupHandle_t g)
{
    (void)g;
    return S.bits;
}

EventBits_t xEventGroupWaitBits(EventGroupHandle_t g, EventBits_t b, BaseType_t clear,
                                BaseType_t all, TickType_t wait)
{
    (void)g; (void)clear; (void)all; (void)wait;
    S.waited_for = b;
    stub_log("wait_bits 0x%x", (unsigned)b);
    return S.bits;
}

/* ---- Wi-Fi ---- */
esp_err_t esp_wifi_init(const wifi_init_config_t *c) { (void)c; stub_log("wifi_init"); return ESP_OK; }
esp_err_t esp_wifi_set_ps(wifi_ps_type_t t) { S.ps = t; stub_log("wifi_ps %d", (int)t); return ESP_OK; }

esp_err_t esp_wifi_set_storage(wifi_storage_t s)
{
    S.storage = s;
    S.storage_set++;
    stub_log("wifi_storage %d", (int)s);
    return ESP_OK;
}

esp_err_t esp_wifi_set_mode(wifi_mode_t m) { S.mode = m; stub_log("wifi_mode %d", (int)m); return ESP_OK; }
esp_err_t esp_wifi_get_mode(wifi_mode_t *m) { *m = S.mode; return ESP_OK; }

esp_err_t esp_wifi_set_config(wifi_interface_t i, wifi_config_t *c)
{
    if (i == WIFI_IF_AP)
    {
        S.ap_cfg = *c;
        S.ap_cfg_set++;
    }
    else
    {
        S.sta_cfg = *c;
        S.sta_cfg_set++;
    }
    stub_log("wifi_config %s", i == WIFI_IF_AP ? "ap" : "sta");
    return ESP_OK;
}

esp_err_t esp_wifi_set_bandwidth(wifi_interface_t i, wifi_bandwidth_t b) { (void)i; (void)b; return ESP_OK; }
esp_err_t esp_wifi_start(void) { S.wifi_starts++; stub_log("wifi_start"); return ESP_OK; }
esp_err_t esp_wifi_stop(void) { stub_log("wifi_stop"); return ESP_OK; }
esp_err_t esp_wifi_connect(void) { stub_log("wifi_connect"); return ESP_OK; }
esp_err_t esp_wifi_disconnect(void) { stub_log("wifi_disconnect"); return ESP_OK; }

esp_err_t esp_event_handler_instance_register(esp_event_base_t base, int32_t id,
                                              esp_event_handler_t h, void *arg,
                                              esp_event_handler_instance_t *inst)
{
    (void)arg; (void)inst;
    S.handler = h;
    stub_log("event_register %s %d", base, (int)id);
    return ESP_OK;
}

esp_err_t esp_event_handler_unregister(esp_event_base_t base, int32_t id, esp_event_handler_t h)
{
    (void)h;
    stub_log("event_unregister %s %d", base, (int)id);
    return ESP_OK;
}

esp_netif_t *esp_netif_create_default_wifi_ap(void) { return &s_ap_netif; }
esp_netif_t *esp_netif_create_default_wifi_sta(void) { return &s_sta_netif; }

esp_err_t esp_netif_set_hostname(esp_netif_t *n, const char *name)
{
    if (n != &s_sta_netif)
    {
        stub_log("hostname on the wrong interface");
    }
    S.hostname_ptr = name;
    snprintf(S.hostname, sizeof(S.hostname), "%s", name);
    stub_log("hostname %s", name);
    return ESP_OK;
}

esp_err_t esp_netif_str_to_ip4(const char *s, esp_ip4_addr_t *out)
{
    unsigned a, b, c, d;
    if (S.ip_strs < 3)
    {
        snprintf(S.ip_str[S.ip_strs], sizeof(S.ip_str[0]), "%s", s);
    }
    S.ip_strs++;
    if (sscanf(s, "%u.%u.%u.%u", &a, &b, &c, &d) != 4)
    {
        return ESP_FAIL;
    }
    out->addr = a | (b << 8) | (c << 16) | (d << 24);
    return ESP_OK;
}

esp_err_t esp_netif_dhcps_stop(esp_netif_t *n) { (void)n; stub_log("dhcps_stop"); return ESP_OK; }
esp_err_t esp_netif_dhcps_start(esp_netif_t *n) { (void)n; stub_log("dhcps_start"); return ESP_OK; }

esp_err_t esp_netif_set_ip_info(esp_netif_t *n, const esp_netif_ip_info_t *info)
{
    if (n != &s_ap_netif)
    {
        stub_log("ip info on the wrong interface");
    }
    S.ip_info = *info;
    stub_log("ip_info");
    return ESP_OK;
}
