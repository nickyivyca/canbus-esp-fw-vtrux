/*
 * The scripted stub of the TWAI driver API, the board calls and the tick
 * (SPEC.md T11; README.md's unit/ row). Each case sets what every call returns
 * and reads back the calls the port made, in order. The stub has no states,
 * raises no alerts and does no arbitration of its own: a status read returns
 * the next scripted status, whatever was called before it, unless the case
 * hooks it (below).
 */
#ifndef STUB_H
#define STUB_H

#include <setjmp.h>
#include "driver/twai.h"
#include "board.h"
#include "hal/twai_ll.h"

#define STUB_MAX_CALLS   64
#define STUB_MAX_STATUS  8
#define STUB_MAX_RX      8

typedef struct {
    /* Returns. */
    esp_err_t install_ret, uninstall_ret, start_ret, stop_ret;
    esp_err_t alerts_ret, recovery_ret, clear_rx_ret;
    esp_err_t transmit_ret;
    esp_err_t pins_ret;
    board_twai_pins_t pins;
    esp_err_t read_alerts_ret;
    uint32_t alerts;                /* returned once, then alerts_then */
    uint32_t alerts_then;           /* returned by the next read, then 0 */
    /* Status reads: each returns the next, and the last repeats. */
    twai_status_info_t status[STUB_MAX_STATUS];
    esp_err_t status_ret[STUB_MAX_STATUS];
    int n_status, status_i;
    /* Receives: each returns the next; past the end, ESP_ERR_TIMEOUT. */
    twai_message_t rx[STUB_MAX_RX];
    esp_err_t rx_ret[STUB_MAX_RX];
    int n_rx, rx_i;
    TickType_t tick;                /* xTaskGetTickCount(); rx_tick_step added per receive */
    TickType_t rx_tick_step;

    /* What the port called. */
    const char *calls[STUB_MAX_CALLS];
    int n_calls;
    twai_general_config_t g;
    twai_timing_config_t t;
    twai_filter_config_t f;
    uint32_t alerts_enabled;
    twai_message_t tx;
    TickType_t tx_wait;
    TickType_t rx_waits[STUB_MAX_RX];
    bool standby[STUB_MAX_CALLS];   /* each standby call's `on` */
    int n_standby;
    esp_err_t standby_ret;          /* ESP_ERR_NOT_SUPPORTED: a board with no standby line */
    uint32_t standby_off_us;        /* delay_us_total at the last release from standby */
    uint32_t start_awake_us;        /* at twai_start(): the waits made since that release */
    int delays_at_start;            /* at twai_start(): every wait made so far */
    /* At twai_start(): the last recorded standby call's `on` (1 or 0), or -1
     * with none in `standby`. For a case whose waits fill the call log. */
    int standby_at_start;
    int mode_at_release;            /* at the last release from standby: stub_twai_dev.mode */
    int board_port;
    /* The abort path: ESP_ERROR_CHECK on a failure jumps here. */
    jmp_buf *abort_to;
    esp_err_t abort_err;

    /* The restart stop (T12). The two system registers REG_READ returns. */
    uint32_t clk_en0, rst_en0;
    /* The S3's stall of the other core: this core's id, the two registers
     * holding the stall code, each esp_cpu_stall() made, and each
     * esp_rom_software_reset_cpu() made, which T12 forbids (the user,
     * 2026-12-01), so a case can check there is none. */
    int core_id;
    uint32_t rtc_options0, rtc_sw_stall;
    int reset_core, cpu_resets;
    int stalled_core, stalls;
    /* At the status_change_at'th wait (1 for the first; 0 for never) the
     * status becomes status_after. */
    int status_change_at;
    uint32_t status_after;
    uint32_t delay_us_total;
    /* esp_timer_get_time(): delay_us_total plus timer_extra_us, which grows
     * by timer_per_read_us at every read: time spent outside the waits, such
     * as an interrupt or another task between steps. */
    uint32_t timer_per_read_us;
    int64_t timer_extra_us;
    int timer_reads;

    /* T22: the core the calling task is pinned to (or tskNO_AFFINITY), and
     * how many times the port asked. */
    int task_core;
    int task_core_reads;

    /*
     * A case's own hooks, each NULL unless the case sets it, as
     * stub_twai_dev's on_enter_reset and on_abort are. The stub keeps no
     * state for them: a case that needs the driver's state keeps it itself
     * (test_twai_port_s3.c, the driver model). on_transmit runs after a send
     * the stub accepts; on_status fills a status read and returns true to
     * take the script's place; on_driver_reset runs at an install, a start
     * and a stop; on_timer runs at each read of esp_timer, after its time has
     * passed, so a case can change the status in a wait that has no steps
     * (T23).
     */
    void (*on_transmit)(void);
    void (*on_clear_tx)(void);
    bool (*on_status)(twai_status_info_t *out);
    void (*on_driver_reset)(void);
    void (*on_timer)(void);
} stub_t;

extern stub_t stub;

/* Reset the stub: every call succeeds; one RUNNING status with no counts. */
void stub_reset(void);
/* Script the status reads, in order. */
void stub_status(int n, const twai_status_info_t *seq);
/* The calls made, joined with ' ', for comparing in a case. */
const char *stub_calls(void);
/* How many times `name` was called. */
int stub_count(const char *name);
#endif
