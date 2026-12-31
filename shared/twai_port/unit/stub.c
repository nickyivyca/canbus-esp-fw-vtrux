/* The scripted stub; see stub.h. */
#include "stub.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "soc/soc.h"
#include "soc/system_reg.h"
#include "soc/rtc_cntl_reg.h"
#include "esp_cpu.h"

static void call(const char *name);
static void driver_reset(void);

#include <stdio.h>
#include <string.h>

stub_t stub;
twai_dev_t stub_twai_dev;
int stub_delays;
int stub_log_e, stub_log_w;

/* The restart stop's register reads and its 2 us wait (T12). */
uint32_t stub_reg_read(uint32_t reg)
{
    if (reg == SYSTEM_PERIP_CLK_EN0_REG) { return stub.clk_en0; }
    if (reg == SYSTEM_PERIP_RST_EN0_REG) { return stub.rst_en0; }
    if (reg == RTC_CNTL_OPTIONS0_REG) { return stub.rtc_options0; }
    if (reg == RTC_CNTL_SW_CPU_STALL_REG) { return stub.rtc_sw_stall; }
    return 0;
}

/* The S3 restart stop's stall of the other core (T12). */
int esp_cpu_get_core_id(void)
{
    return stub.core_id;
}

void esp_cpu_stall(int core_id)
{
    call("cpu_stall");
    stub.stalled_core = core_id;
    stub.stalls++;
}

/* A reset of a core, which the S3 restart stop must not make (T12, the
 * user, 2026-12-01): recorded so a case can check there is none. */
void esp_rom_software_reset_cpu(int cpu_no)
{
    call("cpu_reset");
    stub.reset_core = cpu_no;
    stub.cpu_resets++;
}

void esp_rom_delay_us(uint32_t us)
{
    stub_delays++;
    stub.delay_us_total += us;
    if (stub.status_change_at != 0 && stub_delays == stub.status_change_at)
    {
        stub_twai_dev.status = stub.status_after;
    }
}

int64_t esp_timer_get_time(void)
{
    stub.timer_reads++;
    stub.timer_extra_us += stub.timer_per_read_us;
    if (stub.on_timer != NULL)
    {
        stub.on_timer();
    }
    return (int64_t)stub.delay_us_total + stub.timer_extra_us;
}

static void call(const char *name)
{
    if (stub.n_calls < STUB_MAX_CALLS)
    {
        stub.calls[stub.n_calls++] = name;
    }
}

void stub_reset(void)
{
    memset(&stub, 0, sizeof(stub));
    memset(&stub_twai_dev, 0, sizeof(stub_twai_dev));
    stub_delays = 0;
    stub_log_e = stub_log_w = 0;
    stub.pins.tx = 5;
    stub.pins.rx = 4;
    stub.status[0].state = TWAI_STATE_RUNNING;
    stub.n_status = 1;
}

void stub_status(int n, const twai_status_info_t *seq)
{
    for (int i = 0; i < n && i < STUB_MAX_STATUS; i++)
    {
        stub.status[i] = seq[i];
        stub.status_ret[i] = ESP_OK;
    }
    stub.n_status = n;
    stub.status_i = 0;
}

const char *stub_calls(void)
{
    static char buf[1024];
    size_t n = 0;
    buf[0] = '\0';
    for (int i = 0; i < stub.n_calls && n < sizeof(buf); i++)
    {
        n += (size_t)snprintf(buf + n, sizeof(buf) - n, "%s%s",
                              i ? " " : "", stub.calls[i]);
    }
    return buf;
}

int stub_count(const char *name)
{
    int c = 0;
    for (int i = 0; i < stub.n_calls; i++)
    {
        c += strcmp(stub.calls[i], name) == 0;
    }
    return c;
}

const char *esp_err_to_name(esp_err_t e)
{
    (void)e;
    return "err";
}

void stub_error_check_failed(esp_err_t e)
{
    call("ABORT");
    stub.abort_err = e;
    if (stub.abort_to != NULL)
    {
        longjmp(*stub.abort_to, 1);
    }
}

TickType_t xTaskGetTickCount(void)
{
    return stub.tick;
}

BaseType_t xTaskGetCoreID(void *task)
{
    (void)task;
    stub.task_core_reads++;
    return stub.task_core;
}

esp_err_t board_twai_pins(int port, board_twai_pins_t *out)
{
    call("pins");
    stub.board_port = port;
    *out = stub.pins;
    return stub.pins_ret;
}

esp_err_t board_can_standby(int port, bool on)
{
    (void)port;
    call(on ? "standby_on" : "standby_off");
    if (stub.n_standby < STUB_MAX_CALLS)
    {
        stub.standby[stub.n_standby++] = on;
    }
    if (!on)
    {
        stub.standby_off_us = stub.delay_us_total;
        stub.mode_at_release = stub_twai_dev.mode;
    }
    return stub.standby_ret;
}

esp_err_t twai_driver_install(const twai_general_config_t *g,
                              const twai_timing_config_t *t,
                              const twai_filter_config_t *f)
{
    call("install");
    stub.g = *g;
    stub.t = *t;
    stub.f = *f;
    driver_reset();
    return stub.install_ret;
}

esp_err_t twai_driver_uninstall(void)
{
    call("uninstall");
    return stub.uninstall_ret;
}

esp_err_t twai_start(void)
{
    call("start");
    stub.start_awake_us = stub.delay_us_total - stub.standby_off_us;
    stub.delays_at_start = stub_delays;
    stub.standby_at_start = (stub.n_standby == 0) ? -1
                                                  : stub.standby[stub.n_standby - 1];
    driver_reset();
    return stub.start_ret;
}

esp_err_t twai_stop(void)
{
    call("stop");
    driver_reset();
    return stub.stop_ret;
}

esp_err_t twai_transmit(const twai_message_t *message, TickType_t ticks_to_wait)
{
    call("transmit");
    stub.tx = *message;
    stub.tx_wait = ticks_to_wait;
    if (stub.on_transmit != NULL && stub.transmit_ret == ESP_OK)
    {
        stub.on_transmit();
    }
    return stub.transmit_ret;
}

esp_err_t twai_receive(twai_message_t *message, TickType_t ticks_to_wait)
{
    call("receive");
    if (stub.rx_i < STUB_MAX_RX)
    {
        stub.rx_waits[stub.rx_i] = ticks_to_wait;
    }
    stub.tick += stub.rx_tick_step;
    if (stub.rx_i >= stub.n_rx)
    {
        return ESP_ERR_TIMEOUT;
    }
    const int i = stub.rx_i++;
    *message = stub.rx[i];
    return stub.rx_ret[i];
}

esp_err_t twai_read_alerts(uint32_t *alerts, TickType_t ticks_to_wait)
{
    (void)ticks_to_wait;
    call("read_alerts");
    *alerts = stub.alerts;
    stub.alerts = stub.alerts_then;
    stub.alerts_then = 0;
    return stub.read_alerts_ret;
}

esp_err_t twai_reconfigure_alerts(uint32_t alerts_enabled, uint32_t *current_alerts)
{
    (void)current_alerts;
    call("alerts");
    stub.alerts_enabled = alerts_enabled;
    return stub.alerts_ret;
}

esp_err_t twai_initiate_recovery(void)
{
    call("recovery");
    return stub.recovery_ret;
}

esp_err_t twai_get_status_info(twai_status_info_t *status_info)
{
    call("status");
    if (stub.on_status != NULL && stub.on_status(status_info))
    {
        return ESP_OK;
    }
    const int i = (stub.status_i < stub.n_status) ? stub.status_i++
                                                  : stub.n_status - 1;
    *status_info = stub.status[i];
    return stub.status_ret[i];
}

esp_err_t twai_clear_receive_queue(void)
{
    call("clear_rx");
    return stub.clear_rx_ret;
}

esp_err_t twai_clear_transmit_queue(void)
{
    call("clear_tx");
    if (stub.on_clear_tx != NULL)
    {
        stub.on_clear_tx();
    }
    return ESP_OK;
}

static void driver_reset(void)
{
    if (stub.on_driver_reset != NULL)
    {
        stub.on_driver_reset();
    }
}
