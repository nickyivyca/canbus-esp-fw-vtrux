/*
 * restart_guard_test -- TEST BUILD ONLY (SPEC.md G5). See restart_guard_test.h
 * for why it exists, why it is a separate source, and the interface. Moved at
 * port step 1c from gen-inhibit's main/gi_restart_test.c (gen-inhibit/main
 * 69d97a2); "spec" below is gen-inhibit's.
 *
 * THREE VIEWS OF ONE RESTART, so that spec 3's "both stay that way until the
 * driver is installed again" is read at both ends rather than inferred:
 *
 *   last_restart    what the guard did as the CPU went down (its record, from
 *                   RTC memory: restart_guard.c)
 *   at_app_start    the controller and CAN_STDBY as the new boot found them,
 *                   read by a constructor -- before app_main, so before
 *                   its board_can_init() writes CAN_STDBY and before any
 *                   driver install
 *   pre_install     the same, immediately before the first
 *                   twai_driver_install() of this boot (the project's call
 *                   to restart_guard_test_pre_install()), or null
 *                   if there has been none -- mode 0 never installs one
 *
 * After a restart that took the controller off the bus, at_app_start and
 * pre_install should read twai_in_reset 1 and stdby_out 1. After a power-on the
 * clock is off and the peripheral is held in reset (clk.c:237), and the
 * controller's registers are not read.
 *
 * TEST EQUIPMENT, SO IT READS THE PIN (shared/boards SPEC B6). The snapshots
 * read CAN_STDBY's output and enable bits straight from the GPIO registers,
 * which no board call offers, so this file includes the board's board_pins.h
 * and is on the component's own list of files that use pins (G5,
 * shared/tools SPEC R30). It is compiled only in the restart test build.
 */
#include <stdint.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_ota_ops.h"
#include "esp_app_desc.h"
#include "esp_http_server.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hal/twai_ll.h"
#include "soc/soc.h"
#include "soc/system_reg.h"
#include "soc/gpio_reg.h"

#include "board_pins.h"
#include "restart_guard.h"
#include "restart_guard_test.h"

/* CAN_STDBY's bit in the output and the enable registers. The first pair covers
 * GPIO0-31 (the WiCAN OBD's GPIO6), the second, on a chip that has one,
 * GPIO32 and up (the WiCAN Pro's GPIO38). */
#if CAN_STDBY_GPIO_NUM < 32
#define STDBY_OUT_REG   GPIO_OUT_REG
#define STDBY_OE_REG    GPIO_ENABLE_REG
#define STDBY_BIT       CAN_STDBY_GPIO_NUM
#else
#define STDBY_OUT_REG   GPIO_OUT1_REG
#define STDBY_OE_REG    GPIO_ENABLE1_REG
#define STDBY_BIT       (CAN_STDBY_GPIO_NUM - 32)
#endif

static const char *TAG = "gi_restart_test";

#define CRASH_MS 300

typedef struct {
    bool     taken;
    int64_t  t_us;          /* esp_timer time it was taken; 0 at app start */
    uint32_t stdby_out;
    uint32_t stdby_oe;
    uint32_t twai_clk;
    uint32_t twai_rst;
    uint32_t in_reset;
    uint32_t status;
    uint32_t tec;
} snap_t;

static restart_guard_record_t s_last;
static bool                s_last_valid;
static snap_t              s_app_start;
static snap_t              s_pre_install;

static void take_snap(snap_t *s, int64_t t_us)
{
    s->taken     = true;
    s->t_us      = t_us;
    s->stdby_out = (REG_READ(STDBY_OUT_REG) >> STDBY_BIT) & 1u;
    s->stdby_oe  = (REG_READ(STDBY_OE_REG) >> STDBY_BIT) & 1u;
    s->twai_clk  = (REG_READ(SYSTEM_PERIP_CLK_EN0_REG) & SYSTEM_TWAI_CLK_EN) ? 1u : 0u;
    s->twai_rst  = (REG_READ(SYSTEM_PERIP_RST_EN0_REG) & SYSTEM_TWAI_RST) ? 1u : 0u;
    s->in_reset  = 0;
    s->status    = 0;
    s->tec       = 0;
    if (s->twai_clk && !s->twai_rst)
    {
        twai_dev_t *hw = TWAI_LL_GET_HW(0);
        s->in_reset = twai_ll_is_in_reset_mode(hw) ? 1u : 0u;
        s->status   = twai_ll_get_status(hw);
        s->tec      = twai_ll_get_tec(hw);
    }
}

static void __attribute__((constructor)) app_start_snapshot(void)
{
    take_snap(&s_app_start, 0);

    s_last_valid = restart_guard_record_valid();
    if (s_last_valid)
    {
        restart_guard_record_get(&s_last);
    }
    else
    {
        /*
         * A power-on, or a restart from an image without the guard. Start the
         * count at 0, so the first restart after it reads entries 1. From here
         * on the record is valid, so `last_restart` is the field that says
         * whether this boot found one -- not the count.
         */
        restart_guard_record_init();
    }
}

void restart_guard_test_pre_install(void)
{
    if (!s_pre_install.taken)
    {
        take_snap(&s_pre_install, esp_timer_get_time());
    }
}

static const char *reset_name(esp_reset_reason_t r)
{
    switch (r)
    {
    case ESP_RST_POWERON:   return "POWERON";
    case ESP_RST_EXT:       return "EXT";
    case ESP_RST_SW:        return "SW";
    case ESP_RST_PANIC:     return "PANIC";
    case ESP_RST_INT_WDT:   return "INT_WDT";
    case ESP_RST_TASK_WDT:  return "TASK_WDT";
    case ESP_RST_WDT:       return "WDT";
    case ESP_RST_DEEPSLEEP: return "DEEPSLEEP";
    case ESP_RST_BROWNOUT:  return "BROWNOUT";
    case ESP_RST_USB:       return "USB";
    case ESP_RST_JTAG:      return "JTAG";
    default:                return "OTHER";
    }
}

static const char *part_label(const esp_partition_t *p)
{
    return p != NULL ? p->label : "?";
}

static int snap_json(const snap_t *s, char *b, size_t cap)
{
    if (!s->taken)
    {
        return snprintf(b, cap, "null");
    }
    return snprintf(b, cap,
        "{\"t_ms\":%lld,\"stdby_out\":%lu,\"stdby_oe\":%lu,"
        "\"twai_clk\":%lu,\"twai_rst\":%lu,\"twai_in_reset\":%lu,"
        "\"twai_status\":\"0x%03lx\",\"tec\":%lu}",
        (long long)(s->t_us / 1000),
        (unsigned long)s->stdby_out, (unsigned long)s->stdby_oe,
        (unsigned long)s->twai_clk, (unsigned long)s->twai_rst,
        (unsigned long)s->in_reset, (unsigned long)s->status,
        (unsigned long)s->tec);
}

/*
 * Safe as a static: one httpd instance serves one request at a time, the
 * reason gen-inhibit's /gen_inhibit handlers' buffers are statics too.
 */
static char s_out[1536];

#define ADD(...)                                                        \
    do {                                                                \
        if (n < 0 || (size_t)n >= cap) { return -1; }                   \
        n += snprintf(b + n, cap - (size_t)n, __VA_ARGS__);             \
    } while (0)

static int page_json(char *b, size_t cap)
{
    const esp_partition_t *run  = esp_ota_get_running_partition();
    const esp_partition_t *boot = esp_ota_get_boot_partition();
    const esp_reset_reason_t why = esp_reset_reason();
    const restart_guard_record_t *l = &s_last;
    int n = 0;

    ADD("{\"build\":\"restart-test\",\"git_version\":\"%s\","
        "\"app_version\":\"%s\",\"ota_running\":\"%s\","
        "\"ota_running_addr\":\"0x%06lx\",\"ota_boot\":\"%s\","
        "\"reset_reason\":\"%s\",\"reset_reason_n\":%d,",
        esp_app_get_description()->version,
        esp_app_get_description()->version, part_label(run),
        run != NULL ? (unsigned long)run->address : 0ul, part_label(boot),
        reset_name(why), (int)why);

    if (s_last_valid)
    {
        ADD("\"last_restart\":{\"entries\":%lu,"
            "\"twai_clk\":%lu,\"twai_rst\":%lu,\"in_reset_at_entry\":%lu,"
            "\"status_at_entry\":\"0x%03lx\",\"tec\":%lu,\"rec\":%lu,"
            "\"did_twai\":%s,\"status_at_reset\":\"0x%03lx\","
            "\"wait_us\":%lu,\"timed_out\":%s,\"did_stdby\":%s,"
            "\"aborts\":%lu},",
            (unsigned long)l->entries,
            (unsigned long)l->twai_clk, (unsigned long)l->twai_rst,
            (unsigned long)l->in_reset, (unsigned long)l->st_entry,
            (unsigned long)l->tec, (unsigned long)l->rec,
            l->did_twai ? "true" : "false", (unsigned long)l->st_reset,
            (unsigned long)l->wait_us, l->timed_out ? "true" : "false",
            l->did_stdby ? "true" : "false", (unsigned long)l->aborts);
    }
    else
    {
        ADD("\"last_restart\":null,");
    }

    ADD("\"at_app_start\":");
    if (n < 0 || (size_t)n >= cap) { return -1; }
    n += snap_json(&s_app_start, b + n, cap - (size_t)n);
    ADD(",\"pre_install\":");
    if (n < 0 || (size_t)n >= cap) { return -1; }
    n += snap_json(&s_pre_install, b + n, cap - (size_t)n);
    ADD("}\n");
    if ((size_t)n >= cap) { return -1; }
    return n;
}

static esp_err_t get_handler(httpd_req_t *req)
{
    const int n = page_json(s_out, sizeof(s_out));
    if (n < 0)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "gi_quiesce page did not fit its buffer");
        return ESP_FAIL;
    }
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_send(req, s_out, n);
}

static void crash_task(void *arg)
{
    const bool use_abort = (arg != NULL);
    vTaskDelay(pdMS_TO_TICKS(CRASH_MS));
    ESP_LOGW(TAG, "test-only crash now (%s), core %d",
             use_abort ? "abort" : "illegal", (int)xPortGetCoreID());
    if (use_abort)
    {
        abort();
    }
    /*
     * An illegal instruction: `unimp` is a write to a read-only CSR, which the
     * C3 traps; `ill` is the S3's own. If it ever returned there would be no
     * restart, which the bench run sees as a cycle with no boot -- a failure
     * that cannot read as a pass.
     */
#if __XTENSA__
    __asm__ volatile ("ill");
#else
    __asm__ volatile ("unimp");
#endif
    ESP_LOGE(TAG, "the illegal instruction did not trap");
    vTaskDelete(NULL);
}

/*
 * WHICH CORE THE PANIC STARTS ON. On two cores the guard's stop first stalls
 * the other core (twai_port T12), so a panic on one core is not the same case
 * as on the other. So the crash task is always pinned, and the answer names its
 * core. Without core= in the request it is the core that the scheduler gives a
 * task with no affinity, as it was before: landing_task() finds it. The crash
 * task itself could not say: with no affinity it can come back from its delay
 * on the other core.
 */
#define LANDING_MS 100
static volatile int s_landing;

static void landing_task(void *arg)
{
    (void)arg;
    s_landing = (int)xPortGetCoreID();
    vTaskDelete(NULL);
}

/* 0 or 1, or -1: no memory for the task, or it did not run in LANDING_MS. */
static int landing_core(void)
{
    if (portNUM_PROCESSORS == 1)
    {
        return 0;
    }
    s_landing = -1;
    if (xTaskCreate(landing_task, "gi_landing", 2048, NULL, 5, NULL) != pdPASS)
    {
        return -1;
    }
    for (int ms = 0; ms < LANDING_MS && s_landing < 0; ms++)
    {
        vTaskDelay(pdMS_TO_TICKS(1));
    }
    return s_landing;
}

static esp_err_t post_handler(httpd_req_t *req)
{
    char query[64];
    char val[16];
    int core;

    if (httpd_req_get_url_query_str(req, query, sizeof(query)) != ESP_OK ||
        httpd_query_key_value(query, "crash", val, sizeof(val)) != ESP_OK)
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                            "expected ?crash=illegal|abort");
        return ESP_FAIL;
    }
    const bool use_abort = (strcmp(val, "abort") == 0);
    if (!use_abort && strcmp(val, "illegal") != 0)
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                            "crash must be illegal or abort");
        return ESP_FAIL;
    }
    const esp_err_t given = httpd_query_key_value(query, "core", val, sizeof(val));
    if (given == ESP_ERR_NOT_FOUND)
    {
        core = landing_core();
    }
    else if (given == ESP_OK && strcmp(val, "0") == 0)
    {
        core = 0;
    }
    else if (given == ESP_OK && strcmp(val, "1") == 0 && portNUM_PROCESSORS > 1)
    {
        core = 1;
    }
    else
    {
        httpd_resp_send_err(req, HTTPD_400_BAD_REQUEST,
                            portNUM_PROCESSORS > 1
                                ? "core must be 0 or 1"
                                : "core must be 0: this image has one core");
        return ESP_FAIL;
    }
    /*
     * Answer first, then crash from a task of its own: the bench run gets its
     * 200 and the time it asked, and the fault happens in an ordinary task
     * while the device carries on as it was -- live, if it was armed.
     */
    if (core < 0
        || xTaskCreatePinnedToCore(crash_task, "gi_crash", 2048,
                                   use_abort ? (void *)1 : NULL, 5, NULL,
                                   core) != pdPASS)
    {
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "could not start the crash task");
        return ESP_FAIL;
    }
    char out[64];
    const int n = snprintf(out, sizeof(out),
                           "{\"crash\":\"%s\",\"in_ms\":%d,\"core\":%d}\n",
                           use_abort ? "abort" : "illegal", CRASH_MS, core);
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_send(req, out, n);
}

static const httpd_uri_t get_uri = {
    .uri = "/gi_quiesce", .method = HTTP_GET,
    .handler = get_handler, .user_ctx = NULL
};
static const httpd_uri_t post_uri = {
    .uri = "/gi_quiesce", .method = HTTP_POST,
    .handler = post_handler, .user_ctx = NULL
};

esp_err_t restart_guard_test_register(httpd_handle_t server)
{
    ESP_LOGW(TAG, "TEST BUILD: /gi_quiesce is registered, with a crash "
                  "trigger. This image must never be flashed to the truck.");
    esp_err_t e = httpd_register_uri_handler(server, &get_uri);
    if (e == ESP_OK)
    {
        e = httpd_register_uri_handler(server, &post_uri);
    }
    if (e != ESP_OK)
    {
        ESP_LOGE(TAG, "/gi_quiesce registration failed: %s", esp_err_to_name(e));
    }
    return e;
}
