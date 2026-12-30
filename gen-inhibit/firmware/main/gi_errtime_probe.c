/*
 * gi_errtime_probe.c -- MEASUREMENT BUILD ONLY (GI_INSTRUMENT_ERRTIME). See
 * gi_errtime_probe.h for why it exists, where a bus error is counted, and how
 * the error code capture is read without changing the count.
 */
#include "gi_errtime_probe.h"
#include "gen_inhibit.h"     /* gen_inhibit_err_irq(), trip 6's events */

#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "driver/twai.h"
#include "esp_idf_version.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "hal/twai_hal.h"
#include "hal/twai_ll.h"
#include "sdkconfig.h"

static const char *TAG = "gi_errtime";

typedef struct
{
    int64_t  t_us;      /* esp_timer_get_time() in the interrupt */
    uint32_t seq;       /* this probe's count of bus-error interrupts since boot */
    uint16_t status;    /* status register, as the decode read it */
    uint16_t events;    /* the TWAI_HAL_EVENT_* bits of this interrupt */
    uint8_t  ecc;       /* error code capture, as the HAL's own read saw it */
    uint8_t  tec;       /* TEC and REC, as the decode read them */
    uint8_t  rec;
} isr_row_t;

typedef struct
{
    int64_t  t_start_us;    /* esp_timer_get_time() after twai_start() returned */
    int64_t  t_rx_us;       /* the first receive interrupt after it; 0 = none yet */
    uint32_t seq_start;     /* s_isr_total when the start was recorded */
    uint32_t seq_rx;        /* s_isr_total at that receive interrupt */
    int32_t  err;           /* twai_start()'s return value */
} start_row_t;

typedef struct
{
    int64_t  t_us;      /* esp_timer_get_time() after the read returned */
    uint32_t count;     /* the driver's bus_error_count it read */
    uint32_t isr_seq;   /* s_isr_total at that time */
} read_row_t;

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;

static isr_row_t   s_isr[GI_ERRTIME_ISR_RING];
static uint32_t    s_isr_total;         /* rows ever written == seq of the last */
static start_row_t s_start[GI_ERRTIME_START_RING];
static uint32_t    s_start_total;
static bool        s_await_rx;          /* the newest start has no receive yet */
static read_row_t  s_read[GI_ERRTIME_READ_RING];
static uint32_t    s_read_total;
static bool        s_read_have;         /* s_read_last means something */
static uint32_t    s_read_last;         /* the worker's last read count */

/* ------------------------------------------------------------ interrupt -- */

/*
 * A COPY OF twai_hal_get_events() FROM ESP-IDF v5.4.2 (hal/twai_hal_iram.c,
 * with its static helper twai_hal_decode_interrupt), for this chip's
 * configuration, differing in one place: the HAL's read of the error code
 * capture register, twai_ll_clear_err_code_cap(), discards the value, and this
 * copy keeps it (gi_errtime_probe.h says why only that read sees it). The
 * copy makes the same register reads, in the same order, as the function it
 * replaces, and no others. TEC, REC and status are the decode's own reads.
 *
 * Pinned, because a copy can drift from the function it stands in for: a
 * different IDF, or an errata option whose branch this copy leaves out,
 * refuses to build. sdkconfig sets none of those for the ESP32-C3; it sets
 * CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM, which this function does not read.
 */
_Static_assert(ESP_IDF_VERSION == ESP_IDF_VERSION_VAL(5, 4, 2),
               "gi_errtime_probe.c copies twai_hal_get_events() from ESP-IDF v5.4.2; re-check the copy against this IDF");
#if defined(CONFIG_TWAI_ERRATA_FIX_BUS_OFF_REC) || defined(CONFIG_TWAI_ERRATA_FIX_TX_INTR_LOST) || \
    defined(CONFIG_TWAI_ERRATA_FIX_RX_FRAME_INVALID) || defined(CONFIG_TWAI_ERRATA_FIX_RX_FIFO_CORRUPT)
#error "gi_errtime_probe.c's copy of twai_hal_get_events() leaves out this errata option's branch"
#endif

uint32_t __wrap_twai_hal_get_events(twai_hal_context_t *hal_ctx);
esp_err_t __real_twai_start(void);
esp_err_t __wrap_twai_start(void);
esp_err_t __real_twai_get_status_info(twai_status_info_t *status_info);
esp_err_t __wrap_twai_get_status_info(twai_status_info_t *status_info);

/* twai_hal_decode_interrupt(), unchanged but for handing status/TEC/REC back. */
static inline uint32_t errtime_decode_interrupt(twai_hal_context_t *hal_ctx,
                                                uint32_t *status_out,
                                                uint32_t *tec_out, uint32_t *rec_out)
{
    uint32_t events = 0;
    uint32_t interrupts = twai_ll_get_and_clear_intrs(hal_ctx->dev);
    uint32_t status = twai_ll_get_status(hal_ctx->dev);
    uint32_t tec = twai_ll_get_tec(hal_ctx->dev);
    uint32_t rec = twai_ll_get_rec(hal_ctx->dev);
    uint32_t state_flags = hal_ctx->state_flags;

    if (interrupts & TWAI_LL_INTR_EI) {
        if (status & TWAI_LL_STATUS_BS) {
            if (status & TWAI_LL_STATUS_ES) {
                TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_BUS_OFF);
                TWAI_HAL_SET_BITS(state_flags, TWAI_HAL_STATE_FLAG_BUS_OFF);
                TWAI_HAL_CLEAR_BITS(state_flags, TWAI_HAL_STATE_FLAG_RUNNING | TWAI_HAL_STATE_FLAG_TX_BUFF_OCCUPIED);
            } else {
                TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_BUS_RECOV_PROGRESS);
            }
        } else {
            if (status & TWAI_LL_STATUS_ES) {
                TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_ABOVE_EWL);
                TWAI_HAL_SET_BITS(state_flags, TWAI_HAL_STATE_FLAG_ERR_WARN);
            } else if (hal_ctx->state_flags & TWAI_HAL_STATE_FLAG_RECOVERING) {
                TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_BUS_RECOV_CPLT);
                TWAI_HAL_CLEAR_BITS(state_flags, TWAI_HAL_STATE_FLAG_RECOVERING | TWAI_HAL_STATE_FLAG_BUS_OFF);
            } else {
                TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_BELOW_EWL);
                TWAI_HAL_CLEAR_BITS(state_flags, TWAI_HAL_STATE_FLAG_ERR_WARN);
            }
        }
    }
    if (interrupts & TWAI_LL_INTR_RI) {
        TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_RX_BUFF_FRAME);
    }
    if (interrupts & TWAI_LL_INTR_TI) {
        TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_TX_BUFF_FREE);
        TWAI_HAL_CLEAR_BITS(state_flags, TWAI_HAL_STATE_FLAG_TX_BUFF_OCCUPIED);
    }
    if (interrupts & TWAI_LL_INTR_EPI) {
        if (tec >= TWAI_ERR_PASS_THRESH || rec >= TWAI_ERR_PASS_THRESH) {
            TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_ERROR_PASSIVE);
            TWAI_HAL_SET_BITS(state_flags, TWAI_HAL_STATE_FLAG_ERR_PASSIVE);
        } else {
            TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_ERROR_ACTIVE);
            TWAI_HAL_CLEAR_BITS(state_flags, TWAI_HAL_STATE_FLAG_ERR_PASSIVE);
        }
    }
    if (interrupts & TWAI_LL_INTR_BEI) {
        TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_BUS_ERR);
    }
    if (interrupts & TWAI_LL_INTR_ALI) {
        TWAI_HAL_SET_BITS(events, TWAI_HAL_EVENT_ARB_LOST);
    }
    hal_ctx->state_flags = state_flags;
    *status_out = status;
    *tec_out = tec;
    *rec_out = rec;
    return events;
}

/*
 * Runs in the TWAI interrupt, inside the driver's critical section, in place
 * of the one call twai.c makes to twai_hal_get_events(). The rows are written
 * after the last register access, so they add time but no access.
 */
uint32_t __wrap_twai_hal_get_events(twai_hal_context_t *hal_ctx)
{
    uint32_t status, tec, rec;
    uint32_t events = errtime_decode_interrupt(hal_ctx, &status, &tec, &rec);
    uint32_t ecc = 0;

    if (events & TWAI_HAL_EVENT_BUS_OFF) {
        twai_ll_set_mode(hal_ctx->dev, TWAI_MODE_LISTEN_ONLY);
    }
    if (events & TWAI_HAL_EVENT_BUS_RECOV_CPLT) {
        twai_ll_enter_reset_mode(hal_ctx->dev);
    }
    if (events & TWAI_HAL_EVENT_BUS_ERR) {
        /* twai_ll_clear_err_code_cap(), keeping what it reads. */
        ecc = hal_ctx->dev->error_code_capture_reg.val;
    }
    if (events & TWAI_HAL_EVENT_ARB_LOST) {
        twai_ll_clear_arb_lost_cap(hal_ctx->dev);
    }

    if (events & (TWAI_HAL_EVENT_BUS_ERR | TWAI_HAL_EVENT_RX_BUFF_FRAME))
    {
        const int64_t now = esp_timer_get_time();
        portENTER_CRITICAL_ISR(&s_mux);
        if (events & TWAI_HAL_EVENT_BUS_ERR)
        {
            isr_row_t *e = &s_isr[s_isr_total % GI_ERRTIME_ISR_RING];
            e->t_us   = now;
            e->ecc    = (uint8_t)(ecc & 0xFF);
            e->tec    = (uint8_t)tec;
            e->rec    = (uint8_t)rec;
            e->status = (uint16_t)status;
            e->events = (uint16_t)events;
            e->seq    = ++s_isr_total;
        }
        if ((events & TWAI_HAL_EVENT_RX_BUFF_FRAME) && s_await_rx)
        {
            start_row_t *s = &s_start[(s_start_total - 1) % GI_ERRTIME_START_RING];
            s->t_rx_us = now;
            s->seq_rx  = s_isr_total;
            s_await_rx = false;
        }
        portEXIT_CRITICAL_ISR(&s_mux);
        /* Trip 6's error events, as gi_err_isr.c feeds them in a shipping
         * build (spec 7); that file's wrap is not built with this one. */
        gen_inhibit_err_irq((events & TWAI_HAL_EVENT_RX_BUFF_FRAME) != 0,
                            (events & TWAI_HAL_EVENT_BUS_ERR) != 0, now);
    }
    return events;
}

/* ---------------------------------------------------------------- start -- */

/*
 * Every twai_start() twai_port makes, on every path. twai_start() resets the
 * controller's error counters and clears the receive queue; the row is opened
 * after it returns, so an interrupt that lands between the controller
 * starting and the row is in the old start's span, which the page's
 * seq_start shows.
 */
esp_err_t __wrap_twai_start(void)
{
    const esp_err_t err = __real_twai_start();
    const int64_t now = esp_timer_get_time();
    portENTER_CRITICAL(&s_mux);
    start_row_t *s = &s_start[s_start_total % GI_ERRTIME_START_RING];
    s->t_start_us = now;
    s->t_rx_us    = 0;
    s->seq_start  = s_isr_total;
    s->seq_rx     = 0;
    s->err        = (int32_t)err;
    s_start_total++;
    s_await_rx = (err == ESP_OK);
    portEXIT_CRITICAL(&s_mux);
    return err;
}

/* ---------------------------------------------------------------- reads -- */

/*
 * Every twai_get_status_info() call, from twai_port_status() and the rest.
 * Trip 6 takes its count from the gen_inhibit worker's status read, once per
 * worker pass (spec 7, 8.1). A row is written for each read by that task
 * whose bus_error_count differs from that task's previous read: the pass at
 * which new interrupts became visible to trip 6. Reads by other tasks (the
 * status page's) write no row and do not move s_read_last.
 */
esp_err_t __wrap_twai_get_status_info(twai_status_info_t *status_info)
{
    const esp_err_t err = __real_twai_get_status_info(status_info);
    if (err != ESP_OK || status_info == NULL
        || strcmp(pcTaskGetName(NULL), "gen_inhibit") != 0)
    {
        return err;
    }
    const int64_t now = esp_timer_get_time();
    portENTER_CRITICAL(&s_mux);
    if (!s_read_have || status_info->bus_error_count != s_read_last)
    {
        read_row_t *r = &s_read[s_read_total % GI_ERRTIME_READ_RING];
        r->t_us    = now;
        r->count   = status_info->bus_error_count;
        r->isr_seq = s_isr_total;
        s_read_total++;
        s_read_have = true;
        s_read_last = status_info->bus_error_count;
    }
    portEXIT_CRITICAL(&s_mux);
    return err;
}

/* ----------------------------------------------------------------- page -- */

static const char *ecc_type_name(uint8_t ecc)
{
    static const char *const n[4] = { "bit", "form", "stuff", "other" };
    return n[(ecc >> 6) & 0x3];
}

static esp_err_t send_fmt(httpd_req_t *req, char *b, size_t len, int n)
{
    if (n < 0)
    {
        return ESP_FAIL;
    }
    if ((size_t)n >= len)
    {
        n = (int)len - 1;
    }
    return httpd_resp_send_chunk(req, b, n);
}

/*
 * GET /gi_errtime. Oldest row first in each array.
 *   "isr" rows: [t_us, seq, ecc, type, dir, seg, tec, rec, status, events],
 *     with dir 0 = TX, 1 = RX and seg the 5-bit segment code of the ESP32-C3
 *     TRM's table (IDF's twai_ll_err_seg_t differs from it for start of
 *     frame);
 *   "starts" rows: [t_start_us, seq_start, t_first_rx_us, seq_first_rx, err],
 *     t_first_rx_us and seq_first_rx null until a frame arrives, err
 *     twai_start()'s return value. The interrupts between a start and its
 *     first frame are the isr rows with seq_start < seq <= seq_first_rx;
 *   "reads" rows: [t_us, bus_error_count, isr_seq], one per read by the
 *     gen_inhibit worker that saw the driver's count move: the worker pass
 *     at which trip 6 saw the new interrupts. isr_seq is the isr sequence
 *     number then, so the isr rows a pass took are those with seq above the
 *     previous row's isr_seq, up to its own.
 * driver_bus_error is the IDF driver's bus_error_count, null when the driver
 * is not installed; it resets at each install, and so does the count in the
 * reads rows.
 */
static esp_err_t errtime_handler(httpd_req_t *req)
{
    isr_row_t *isr = malloc(sizeof(s_isr));
    read_row_t *reads = malloc(sizeof(s_read));
    start_row_t starts[GI_ERRTIME_START_RING];
    if (isr == NULL || reads == NULL)
    {
        free(isr);
        free(reads);
        httpd_resp_send_err(req, HTTPD_500_INTERNAL_SERVER_ERROR,
                            "gi_errtime: no heap for the snapshot");
        return ESP_OK;
    }
    uint32_t isr_total, start_total, read_total;
    bool await_rx;
    portENTER_CRITICAL(&s_mux);
    isr_total = s_isr_total;
    start_total = s_start_total;
    read_total = s_read_total;
    await_rx = s_await_rx;
    memcpy(isr, s_isr, sizeof(s_isr));
    memcpy(starts, s_start, sizeof(s_start));
    memcpy(reads, s_read, sizeof(s_read));
    portEXIT_CRITICAL(&s_mux);

    twai_status_info_t si;
    char drv[16];
    if (twai_get_status_info(&si) == ESP_OK)
    {
        snprintf(drv, sizeof(drv), "%" PRIu32, si.bus_error_count);
    }
    else
    {
        snprintf(drv, sizeof(drv), "null");
    }

    char b[192];
    esp_err_t r = ESP_OK;
    httpd_resp_set_type(req, "application/json");
    const uint32_t isr_n = isr_total < GI_ERRTIME_ISR_RING ? isr_total : GI_ERRTIME_ISR_RING;
    const uint32_t start_n = start_total < GI_ERRTIME_START_RING ? start_total : GI_ERRTIME_START_RING;
    const uint32_t read_n = read_total < GI_ERRTIME_READ_RING ? read_total : GI_ERRTIME_READ_RING;
    int n = snprintf(b, sizeof(b),
                     "{\"probe\":\"gi_errtime\",\"now_us\":%" PRId64 ","
                     "\"isr_total\":%" PRIu32 ",\"isr_overwritten\":%" PRIu32 ","
                     "\"driver_bus_error\":%s,",
                     esp_timer_get_time(), isr_total, isr_total - isr_n, drv);
    r = send_fmt(req, b, sizeof(b), n);
    if (r == ESP_OK)
    {
        n = snprintf(b, sizeof(b),
                     "\"reads_total\":%" PRIu32 ",\"reads_overwritten\":%" PRIu32 ","
                     "\"starts_total\":%" PRIu32 ",\"awaiting_first_rx\":%s,"
                     "\"reads\":[",
                     read_total, read_total - read_n, start_total,
                     await_rx ? "true" : "false");
        r = send_fmt(req, b, sizeof(b), n);
    }
    for (uint32_t i = 0; r == ESP_OK && i < read_n; i++)
    {
        const read_row_t *w = &reads[(read_total - read_n + i) % GI_ERRTIME_READ_RING];
        n = snprintf(b, sizeof(b), "%s[%" PRId64 ",%" PRIu32 ",%" PRIu32 "]",
                     i ? "," : "", w->t_us, w->count, w->isr_seq);
        r = send_fmt(req, b, sizeof(b), n);
    }
    free(reads);
    if (r == ESP_OK)
    {
        n = snprintf(b, sizeof(b), "],\"starts\":[");
        r = send_fmt(req, b, sizeof(b), n);
    }
    for (uint32_t i = 0; r == ESP_OK && i < start_n; i++)
    {
        const start_row_t *s = &starts[(start_total - start_n + i) % GI_ERRTIME_START_RING];
        if (s->t_rx_us != 0)
        {
            n = snprintf(b, sizeof(b), "%s[%" PRId64 ",%" PRIu32 ",%" PRId64 ",%" PRIu32 ",%" PRId32 "]",
                         i ? "," : "", s->t_start_us, s->seq_start, s->t_rx_us,
                         s->seq_rx, s->err);
        }
        else
        {
            n = snprintf(b, sizeof(b), "%s[%" PRId64 ",%" PRIu32 ",null,null,%" PRId32 "]",
                         i ? "," : "", s->t_start_us, s->seq_start, s->err);
        }
        r = send_fmt(req, b, sizeof(b), n);
    }
    if (r == ESP_OK)
    {
        n = snprintf(b, sizeof(b), "],\"isr\":[");
        r = send_fmt(req, b, sizeof(b), n);
    }
    for (uint32_t i = 0; r == ESP_OK && i < isr_n; i++)
    {
        const isr_row_t *e = &isr[(isr_total - isr_n + i) % GI_ERRTIME_ISR_RING];
        n = snprintf(b, sizeof(b),
                     "%s[%" PRId64 ",%" PRIu32 ",%u,\"%s\",%u,%u,%u,%u,%u,%u]",
                     i ? "," : "", e->t_us, e->seq, (unsigned)e->ecc,
                     ecc_type_name(e->ecc), (unsigned)((e->ecc >> 5) & 0x1),
                     (unsigned)(e->ecc & 0x1F), (unsigned)e->tec, (unsigned)e->rec,
                     (unsigned)e->status, (unsigned)e->events);
        r = send_fmt(req, b, sizeof(b), n);
    }
    free(isr);
    if (r == ESP_OK)
    {
        n = snprintf(b, sizeof(b), "]}\n");
        r = send_fmt(req, b, sizeof(b), n);
    }
    if (r != ESP_OK)
    {
        return ESP_FAIL;
    }
    return httpd_resp_send_chunk(req, NULL, 0);
}

static const httpd_uri_t errtime_uri = {
    .uri = "/gi_errtime", .method = HTTP_GET,
    .handler = errtime_handler, .user_ctx = NULL
};

esp_err_t gi_errtime_register(httpd_handle_t server)
{
    ESP_LOGW(TAG, "MEASUREMENT BUILD: /gi_errtime is registered and the TWAI "
                  "interrupt's event decoder and twai_start() are wrapped. "
                  "This image must never be flashed to the truck.");
    return httpd_register_uri_handler(server, &errtime_uri);
}
