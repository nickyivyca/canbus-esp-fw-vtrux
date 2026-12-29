/*
 * gi_bench_probe -- MEASUREMENT BUILD ONLY (gi_bench_probe.h).
 *
 * GET /gi_bench answers:
 *   elf_sha256      as on /gen_inhibit
 *   cores           the image's: 2, or 1
 *   uptime_ms
 *   supply          pin_mv: the mean of stock's last 8 calibrated samples, at
 *                   the chip's pin. mv: that by the board's ratio, not rounded.
 *                   stock_mv: stock's reading, which it rounds to 0.1 V and
 *                   then adds 0.2 V to. null before the first samples.
 *   tasks           each task's name, base priority and core, null for a task
 *                   with no affinity; tasks_total is FreeRTOS's own count
 *   twai_isr_core   the core that the TWAI interrupt last ran on; null until
 *                   it has run since the last install
 *   erase           null, or the last erase since boot (below)
 *
 * POST /gi_bench_erase erases one sector and answers with its object:
 *   seq, state (running, done, failed), err, slot (the partition's label),
 *   offset (the sector's address in the flash chip), size, mode (when it
 *   started), erase_us (the erase call alone) and worker_gap_us (the worker's
 *   longest time between two passes, from its last pass before the erase to
 *   its first pass after it).
 *
 * IT WORKS WHILE ARMED, on purpose: that is what it measures. It is the one
 * flash write that does not ask the bus owner, and it is in no other build.
 * The refusals of spec 9.3 and shared/wican W5 are as they are everywhere.
 *
 * THE SECTOR IS THE LAST ONE OF THE SLOT THAT IS NOT RUNNING, which no image
 * of this project reaches, so an image in that slot stays whole and a
 * rollback to it still works. The sector is written with zeros first, so that
 * the erase works on a sector with data. That is a stall of its own, before
 * the measured one: the worker makes a pass in between.
 */
#include "gi_bench_probe.h"

#include <inttypes.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "board.h"
#include "esp_adc/adc_cali.h"
#include "esp_app_desc.h"
#include "esp_log.h"
#include "esp_ota_ops.h"
#include "esp_partition.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "gen_inhibit.h"
#include "sdkconfig.h"
#include "sleep_mode.h"

#if !CONFIG_FREERTOS_USE_TRACE_FACILITY
#error "the task list needs CONFIG_FREERTOS_USE_TRACE_FACILITY: sdkconfig.bench, which CMakeLists.txt layers for this build"
#endif

static const char *TAG = "gi_bench";

#define PAGE_CAP        4096
#define SECTOR          4096
#define PASS_WAIT_MS    2000    /* the longest wait for a pass of the worker */
#define PASS_NONE       (-1)

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

/* ------------------------------------------------ the supply's samples -- */

/*
 * Stock's sampler (shared/wican sleep_mode.c) reads the pin 8 times once a
 * second and keeps only its rounded result. The link wraps its conversion
 * call, so each sample's mV is seen here too, and stock is unchanged.
 */
#define NSAMPLES 8
static int      s_mv[NSAMPLES];
static uint32_t s_mv_n;

esp_err_t __real_adc_cali_raw_to_voltage(adc_cali_handle_t handle, int raw, int *voltage);
esp_err_t __wrap_adc_cali_raw_to_voltage(adc_cali_handle_t handle, int raw, int *voltage);

esp_err_t __wrap_adc_cali_raw_to_voltage(adc_cali_handle_t handle, int raw, int *voltage)
{
    const esp_err_t err = __real_adc_cali_raw_to_voltage(handle, raw, voltage);
    if (err == ESP_OK)
    {
        taskENTER_CRITICAL(&s_mux);
        s_mv[s_mv_n++ % NSAMPLES] = *voltage;
        taskEXIT_CRITICAL(&s_mux);
    }
    return err;
}

/* ------------------------------------------------ the interrupt's core -- */

static volatile int s_isr_core = -1;

void gi_bench_twai_isr(void)    { s_isr_core = xPortGetCoreID(); }
void gi_bench_pre_install(void) { s_isr_core = -1; }

/* --------------------------------------------------- the worker's gaps -- */

static uint32_t s_passes;
static int64_t  s_last_pass;
static bool     s_watching;     /* gaps count towards s_gap */
static bool     s_ending;       /* the erase is over: the next pass is the last */
static int64_t  s_gap;

void gi_bench_worker_pass(void)
{
    const int64_t now = esp_timer_get_time();
    taskENTER_CRITICAL(&s_mux);
    if (s_watching)
    {
        if (now - s_last_pass > s_gap)
        {
            s_gap = now - s_last_pass;
        }
        if (s_ending)
        {
            s_watching = false;
        }
    }
    s_last_pass = now;
    s_passes++;
    taskEXIT_CRITICAL(&s_mux);
}

static uint32_t passes(void)
{
    taskENTER_CRITICAL(&s_mux);
    const uint32_t n = s_passes;
    taskEXIT_CRITICAL(&s_mux);
    return n;
}

/* Wait for `n` more passes. False after PASS_WAIT_MS. */
static bool wait_passes(uint32_t n)
{
    const uint32_t from = passes();
    for (int ms = 0; ms < PASS_WAIT_MS; ms++)
    {
        if (passes() - from >= n)
        {
            return true;
        }
        vTaskDelay(pdMS_TO_TICKS(1));
    }
    return false;
}

/* ------------------------------------------------------------ the erase -- */

/*
 * Written and read in the web server's task only, which runs one request at a
 * time (as gen_inhibit.c's page relies on), so "running" is never seen by a
 * GET today; it is kept for a server that is not so.
 */
typedef enum { ERASE_RUNNING, ERASE_DONE, ERASE_FAILED } erase_state_t;
static struct
{
    uint32_t      seq;          /* 0: none since boot */
    erase_state_t state;
    esp_err_t     err;
    char          slot[17];
    uint32_t      offset;       /* the sector's address in the flash chip */
    int           mode;
    int64_t       erase_us;
    int64_t       gap_us;       /* or PASS_NONE */
} s_erase;

static esp_err_t erase_measured(const esp_partition_t *p)
{
    static const uint8_t zeros[256];        /* in flash: copied below */
    uint8_t ram[sizeof(zeros)];
    memcpy(ram, zeros, sizeof(ram));

    const uint32_t last = p->size - SECTOR;     /* in the slot */
    s_erase.offset = p->address + last;
    for (uint32_t at = 0; at < SECTOR; at += sizeof(ram))
    {
        const esp_err_t err = esp_partition_write(p, last + at, ram, sizeof(ram));
        if (err != ESP_OK)
        {
            return err;
        }
    }
    /* Two passes: one that the writes may have held up, and one after it. */
    if (!wait_passes(2))
    {
        return ESP_ERR_TIMEOUT;
    }

    taskENTER_CRITICAL(&s_mux);
    s_gap = 0;
    s_ending = false;
    s_watching = true;
    taskEXIT_CRITICAL(&s_mux);

    const int64_t t0 = esp_timer_get_time();
    const esp_err_t err = esp_partition_erase_range(p, last, SECTOR);
    s_erase.erase_us = esp_timer_get_time() - t0;

    taskENTER_CRITICAL(&s_mux);
    s_ending = true;
    taskEXIT_CRITICAL(&s_mux);
    const bool passed = wait_passes(1);

    taskENTER_CRITICAL(&s_mux);
    s_watching = false;
    const int64_t gap = s_gap;
    taskEXIT_CRITICAL(&s_mux);
    if (err != ESP_OK)
    {
        return err;
    }
    if (!passed)
    {
        return ESP_ERR_TIMEOUT;
    }
    s_erase.gap_us = gap;
    return ESP_OK;
}

static int erase_json(char *b, size_t cap)
{
    static const char *const STATE[] = { "running", "done", "failed" };
    if (s_erase.seq == 0)
    {
        return snprintf(b, cap, "null");
    }
    int n = snprintf(b, cap,
                     "{\"seq\":%" PRIu32 ",\"state\":\"%s\",\"err\":%d,"
                     "\"slot\":\"%s\",\"offset\":%" PRIu32 ",\"size\":%d,"
                     "\"mode\":%d,\"erase_us\":%lld,\"worker_gap_us\":",
                     s_erase.seq, STATE[s_erase.state], (int)s_erase.err,
                     s_erase.slot, s_erase.offset, SECTOR, s_erase.mode,
                     (long long)s_erase.erase_us);
    if (n < 0 || (size_t)n >= cap)
    {
        return n;
    }
    if (s_erase.gap_us == PASS_NONE)
    {
        return n + snprintf(b + n, cap - (size_t)n, "null}");
    }
    return n + snprintf(b + n, cap - (size_t)n, "%lld}", (long long)s_erase.gap_us);
}

static esp_err_t send_json(httpd_req_t *req, const char *status, const char *b, int n)
{
    httpd_resp_set_status(req, status);
    httpd_resp_set_type(req, "application/json");
    return httpd_resp_send(req, b, n);
}

static esp_err_t erase_handler(httpd_req_t *req)
{
    char b[320];
    int mode = 0;
    bool updating = false;
    gen_inhibit_bench_state(&mode, &updating);
    const bool running = s_erase.seq != 0 && s_erase.state == ERASE_RUNNING;
    if (running || updating)
    {
        const int n = snprintf(b, sizeof(b), "{\"error\":\"%s\"}\n",
                               running ? "erase running" : "firmware update");
        return send_json(req, "409 Conflict", b, n);
    }

    const esp_partition_t *p = esp_ota_get_next_update_partition(NULL);
    s_erase.seq++;
    s_erase.state    = ERASE_RUNNING;
    s_erase.err      = ESP_OK;
    s_erase.offset   = 0;
    s_erase.mode     = mode;
    s_erase.erase_us = 0;
    s_erase.gap_us   = PASS_NONE;
    snprintf(s_erase.slot, sizeof(s_erase.slot), "%s", p != NULL ? p->label : "");
    s_erase.err      = (p == NULL || p == esp_ota_get_running_partition())
                           ? ESP_ERR_NOT_FOUND : erase_measured(p);
    s_erase.state    = (s_erase.err == ESP_OK) ? ERASE_DONE : ERASE_FAILED;
    ESP_LOGW(TAG, "erase %" PRIu32 " of %s: %s, %lld us, worker gap %lld us",
             s_erase.seq, s_erase.slot, esp_err_to_name(s_erase.err),
             (long long)s_erase.erase_us, (long long)s_erase.gap_us);
    const int n = erase_json(b, sizeof(b));
    return send_json(req, s_erase.err == ESP_OK ? "200 OK"
                                                : "500 Internal Server Error", b, n);
}

/* ------------------------------------------------------------- the page -- */

#define ADD(...)                                                        \
    do {                                                                \
        if (n < 0 || (size_t)n >= cap) { return -1; }                   \
        n += snprintf(b + n, cap - (size_t)n, __VA_ARGS__);             \
    } while (0)

static int supply_json(char *b, size_t cap)
{
    int n = 0;
    int sum = 0;
    taskENTER_CRITICAL(&s_mux);
    const bool have = s_mv_n >= NSAMPLES;
    for (int i = 0; i < NSAMPLES; i++)
    {
        sum += s_mv[i];
    }
    taskEXIT_CRITICAL(&s_mux);
    float stock = 0;
    if (!have || sleep_mode_get_voltage(&stock) != 1)
    {
        ADD("{\"pin_mv\":null,\"mv\":null,\"stock_mv\":null}");
        return n;
    }
    ADD("{\"pin_mv\":%d,\"mv\":%d,\"stock_mv\":%d}", (sum + NSAMPLES / 2) / NSAMPLES,
        (int)((int64_t)sum * BOARD_SUPPLY_RATIO_NUM / (BOARD_SUPPLY_RATIO_DEN * NSAMPLES)),
        (int)(stock * 1000.0f + 0.5f));
    return n;
}

static int tasks_json(char *b, size_t cap)
{
    int n = 0;
    const UBaseType_t room = uxTaskGetNumberOfTasks() + 4;
    TaskStatus_t *t = calloc(room, sizeof(*t));
    if (t == NULL)
    {
        return -1;
    }
    const UBaseType_t got = uxTaskGetSystemState(t, room, NULL);
    ADD("\"tasks\":[");
    for (UBaseType_t i = 0; i < got && n >= 0 && (size_t)n < cap; i++)
    {
        const BaseType_t core = xTaskGetCoreID(t[i].xHandle);
        char c[12];
        snprintf(c, sizeof(c), core == tskNO_AFFINITY ? "null" : "%d", (int)core);
        n += snprintf(b + n, cap - (size_t)n, "%s{\"name\":\"%s\",\"prio\":%u,\"core\":%s}",
                      i ? "," : "", t[i].pcTaskName, (unsigned)t[i].uxBasePriority, c);
    }
    free(t);
    ADD("],\"tasks_total\":%u", (unsigned)uxTaskGetNumberOfTasks());
    return n;
}

static int page_json(char *b, size_t cap)
{
    int n = 0;
    int part;
    char sha[65];
    const uint8_t *h = esp_app_get_description()->app_elf_sha256;
    for (int i = 0; i < 32; i++)
    {
        snprintf(sha + 2 * i, 3, "%02x", h[i]);
    }
    ADD("{\"elf_sha256\":\"%s\",\"cores\":%d,\"uptime_ms\":%lld,\"supply\":", sha,
        portNUM_PROCESSORS, (long long)(esp_timer_get_time() / 1000));
    if ((part = supply_json(b + n, cap - (size_t)n)) < 0) { return -1; }
    n += part;
    ADD(",");
    if ((part = tasks_json(b + n, cap - (size_t)n)) < 0) { return -1; }
    n += part;
    const int core = s_isr_core;
    if (core < 0) { ADD(",\"twai_isr_core\":null,\"erase\":"); }
    else          { ADD(",\"twai_isr_core\":%d,\"erase\":", core); }
    if ((part = erase_json(b + n, cap - (size_t)n)) < 0) { return -1; }
    n += part;
    ADD("}\n");
    return (size_t)n < cap ? n : -1;
}

static esp_err_t page_handler(httpd_req_t *req)
{
    char *b = malloc(PAGE_CAP);
    const int n = b != NULL ? page_json(b, PAGE_CAP) : -1;
    esp_err_t r;
    if (n < 0)
    {
        r = httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                                "gi_bench: the page did not fit, or no heap for it");
    }
    else
    {
        r = send_json(req, "200 OK", b, n);
    }
    free(b);
    return r;
}

static const httpd_uri_t page_uri = {
    .uri = "/gi_bench", .method = HTTP_GET,
    .handler = page_handler, .user_ctx = NULL
};
static const httpd_uri_t erase_uri = {
    .uri = "/gi_bench_erase", .method = HTTP_POST,
    .handler = erase_handler, .user_ctx = NULL
};

void gi_bench_register(httpd_handle_t server)
{
    ESP_LOGW(TAG, "MEASUREMENT BUILD: /gi_bench and /gi_bench_erase are "
                  "registered. This image must never be flashed to the truck.");
    httpd_register_uri_handler(server, &page_uri);
    httpd_register_uri_handler(server, &erase_uri);
}
