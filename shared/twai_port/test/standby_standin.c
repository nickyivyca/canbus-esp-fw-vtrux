/*
 * The standby cases' can-fail (test_standby_on_fake.c): the tester's own
 * port, only the part those cases call, written from SPEC.md T4 and T14 on
 * the fake's calls. As written it passes every case. STANDBY_BROKEN names one
 * rule to break, and each broken form must fail a case by a check
 * (`make standby-standins`). It is no model of the real port in anything else.
 */
#include "twai_port.h"
#include "twai_fake.h"
#include "hal/twai_ll.h"
#include "board.h"
#include "esp_rom_sys.h"

#include <stdlib.h>
#include <string.h>

static twai_port_config_t s_cfg;
static can_port_mode_t s_mode;
static bool s_up;
static twai_port_step_t s_step;
static uint32_t s_fallbacks;

static bool broken(const char *name)
{
    const char *b = getenv("STANDBY_BROKEN");
    return b != NULL && strcmp(b, name) == 0;
}

void twai_port_config_defaults(twai_port_config_t *cfg)
{
    static const twai_timing_config_t t = TWAI_TIMING_CONFIG_500KBITS();
    memset(cfg, 0, sizeof(*cfg));
    cfg->mode = CAN_PORT_MODE_NORMAL;
    cfg->timing = t;
    cfg->rx_queue_len = 64;
    cfg->tx_queue_len = 32;
}

esp_err_t twai_port_setup(const twai_port_config_t *cfg)
{
    s_cfg = *cfg;
    s_mode = cfg->mode;
    return ESP_OK;
}

/* The controller to a mode through its registers, the driver kept. */
static void ll_switch(twai_mode_t mode)
{
    twai_ll_enter_reset_mode(TWAI_LL_GET_HW(0));
    twai_ll_set_mode(TWAI_LL_GET_HW(0), mode);
    if (broken("released in reset mode") && mode == TWAI_MODE_LISTEN_ONLY)
    {
        (void)board_can_standby(0, false);
    }
    twai_ll_exit_reset_mode(TWAI_LL_GET_HW(0));
}

/* The release, and the wait for the wake; no wait on a board with no line. */
static void release_and_wait(void)
{
    esp_err_t e = board_can_standby(0, false);
    if (broken("no wait")) { return; }
    if (e == ESP_OK || broken("waits with no line"))
    {
        esp_rom_delay_us(broken("waits the longest wake time only") ? 47 : 60);
    }
}

static esp_err_t failed(twai_port_step_t step, esp_err_t e)
{
    s_step = step;
    return e;
}

static esp_err_t bring_up(bool fallback)
{
    twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(4, 5, TWAI_MODE_NORMAL);
    const twai_filter_config_t f = TWAI_FILTER_CONFIG_ACCEPT_ALL();
    const bool kept_lom = s_cfg.kept_driver_switch && s_mode == CAN_PORT_MODE_LISTEN_ONLY;
    bool except = kept_lom && !broken("no exception");
    esp_err_t e;

    if (broken("exception by the set-up's mode"))
    {
        except = s_cfg.kept_driver_switch && s_cfg.mode == CAN_PORT_MODE_LISTEN_ONLY;
    }
    if (broken("the fallback not excepted") && fallback) { except = false; }
    if (broken("every listen-only excepted")) { except = s_mode == CAN_PORT_MODE_LISTEN_ONLY; }
    if (broken("every kept driver excepted")) { except = s_cfg.kept_driver_switch; }

    if (s_mode == CAN_PORT_MODE_NO_ACK_SELF_TEST) { g.mode = TWAI_MODE_NO_ACK; }
    if (s_mode == CAN_PORT_MODE_LISTEN_ONLY && !kept_lom) { g.mode = TWAI_MODE_LISTEN_ONLY; }
    g.tx_queue_len = s_cfg.tx_queue_len;
    g.rx_queue_len = s_cfg.rx_queue_len;

    if (!except && broken("released before the install")) { release_and_wait(); }
    e = twai_driver_install(&g, &s_cfg.timing, &f);
    if (e != ESP_OK)
    {
        if (broken("released before the install")) { (void)board_can_standby(0, true); }
        if (broken("released at a failed install")) { (void)board_can_standby(0, false); }
        return failed(TWAI_PORT_STEP_INSTALL, e);
    }
    if (broken("awake after failed alerts")) { release_and_wait(); }
    e = twai_reconfigure_alerts(TWAI_ALERT_BUS_OFF, NULL);
    if (e != ESP_OK)
    {
        (void)twai_driver_uninstall();
        return failed(TWAI_PORT_STEP_ALERTS, e);
    }
    if (!except && !broken("released before the install") && !broken("started first")
        && !broken("awake after failed alerts"))
    {
        release_and_wait();
    }
    e = twai_start();
    if (e != ESP_OK)
    {
        if (!except && !broken("awake after a failed start")) { (void)board_can_standby(0, true); }
        if (!broken("installed after a failed start")) { (void)twai_driver_uninstall(); }
        return failed(TWAI_PORT_STEP_START, e);
    }
    if (broken("started first") && !except) { release_and_wait(); }
    if (except && broken("released before the switch")) { (void)board_can_standby(0, false); }
    if (kept_lom) { ll_switch(TWAI_MODE_LISTEN_ONLY); }
    if (except && !broken("released before the switch") && !broken("released in reset mode")
        && !broken("not released after the switch"))
    {
        (void)board_can_standby(0, false);
    }
    s_up = true;
    s_step = TWAI_PORT_STEP_NONE;
    return ESP_OK;
}

esp_err_t twai_port_install(void)
{
    return s_up ? ESP_OK : bring_up(false);
}

esp_err_t twai_port_teardown(void)
{
    if (!s_up) { return ESP_OK; }
    if (!broken("awake across a teardown")) { (void)board_can_standby(0, true); }
    (void)twai_stop();
    (void)twai_driver_uninstall();
    s_up = false;
    return ESP_OK;
}

esp_err_t twai_port_set_mode(can_port_mode_t mode)
{
    bool fallback = false;
    if (mode == s_mode) { return ESP_OK; }
    if (s_cfg.kept_driver_switch && mode != CAN_PORT_MODE_NO_ACK_SELF_TEST
        && s_mode != CAN_PORT_MODE_NO_ACK_SELF_TEST)
    {
        if (broken("the switch moves the line")) { (void)board_can_standby(0, true); }
        /* No wait of 1 ms here: a frame on the wire is one that outlasts it. */
        if ((twai_ll_get_status(TWAI_LL_GET_HW(0)) & TWAI_LL_STATUS_TS) == 0)
        {
            ll_switch(mode == CAN_PORT_MODE_LISTEN_ONLY ? TWAI_MODE_LISTEN_ONLY : TWAI_MODE_NORMAL);
            s_mode = mode;
            if (broken("the switch moves the line")) { (void)board_can_standby(0, false); }
            return ESP_OK;
        }
        fallback = true;
        s_fallbacks++;
    }
    (void)twai_port_teardown();
    s_mode = mode;
    return bring_up(fallback);
}

bool twai_port_is_installed(void) { return s_up; }
twai_port_step_t twai_port_last_step(void) { return s_step; }
can_port_mode_t twai_port_mode(void) { return s_mode; }

esp_err_t twai_port_send(const twai_message_t *m, TickType_t wait)
{
    return twai_transmit(m, wait);
}

esp_err_t twai_port_status(can_port_status_t *out)
{
    memset(out, 0, sizeof(*out));
    out->switch_fallbacks = s_fallbacks;
    return ESP_OK;
}
