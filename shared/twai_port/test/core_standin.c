/*
 * The T22 cases' can-fail (test_core_on_fake.c): the tester's own T22,
 * written from SPEC.md, in front of the real twai_port, which is set up with
 * no core named, so its own check never acts. As written it must pass every
 * T22 case; each form T22_BROKEN names breaks one rule, and `make
 * t22-standins` passes only if each is caught by a check.
 */
#define T22_STANDIN_IMPL
#include "core_standin.h"
#include "esp_cpu.h"
#include "freertos/task.h"

#include <stdlib.h>
#include <string.h>

void host_error_check_failed(esp_err_t e, const char *expr);

static bool broken(const char *name)
{
    const char *b = getenv("T22_BROKEN");
    return b != NULL && strcmp(b, name) == 0;
}

static twai_port_config_t s_cfg;        /* as the project gave it; the settings recorded */
static int s_core = TWAI_PORT_CORE_ANY;
static bool s_refused_step, s_refused_switch, s_refused_mode, s_sends_off;
static can_port_mode_t s_mode_shown;

static bool wrong_core(void)
{
    const BaseType_t core = broken("the running core read") ? (BaseType_t)esp_cpu_get_core_id()
                                                            : xTaskGetCoreID(NULL);
    if (portNUM_PROCESSORS < 2 && !broken("checked on one core")) { return false; }
    if (broken("no check")) { return false; }
    if (s_core == TWAI_PORT_CORE_ANY) { return broken("checked with no core named") && core != 0; }
    if (broken("core 0 taken as none") && s_core == 0) { return false; }
    if (broken("no affinity allowed") && core == tskNO_AFFINITY) { return false; }
    return core != s_core;
}

static esp_err_t refuse(void)
{
    if (broken("aborts on a refusal") && s_cfg.on_install_fail == TWAI_PORT_INSTALL_FAIL_ABORT)
    {
        host_error_check_failed(TWAI_PORT_ERR_WRONG_CORE, "twai_port_install()");
    }
    if (broken("the step recorded")) { s_refused_step = true; }
    if (broken("another error")) { return ESP_ERR_INVALID_STATE; }
    return TWAI_PORT_ERR_WRONG_CORE;
}

esp_err_t t22_setup(const twai_port_config_t *cfg)
{
    twai_port_config_t c = *cfg;
    s_core = cfg->install_core;
    s_cfg = *cfg;
    if (broken("the setup checked") && wrong_core()) { return TWAI_PORT_ERR_WRONG_CORE; }
    c.install_core = TWAI_PORT_CORE_ANY;
    return twai_port_setup(&c);
}

esp_err_t t22_install(void)
{
    if (twai_port_is_installed() && !broken("an install while up checked")) { return ESP_OK; }
    if (!broken("the install not checked") && wrong_core())
    {
        twai_port_filter_t f = s_cfg.filter;
        if (broken("the install hook run first") && s_cfg.install_hook) { s_cfg.install_hook(s_cfg.hook_ctx, &f); }
        return refuse();
    }
    return twai_port_install();
}

esp_err_t t22_teardown(void)
{
    if (broken("the teardown checked") && wrong_core()) { return refuse(); }
    return twai_port_teardown();
}

/* A change while up from a task T22 refuses. */
static esp_err_t refuse_change(void)
{
    if (broken("the pre-teardown hook run first") && s_cfg.pre_teardown) { s_cfg.pre_teardown(s_cfg.hook_ctx); }
    if (broken("checked after the teardown")) { (void)twai_port_teardown(); }
    return refuse();
}

esp_err_t t22_set_mode(can_port_mode_t mode)
{
    const bool kept = s_cfg.kept_driver_switch && mode != CAN_PORT_MODE_NO_ACK_SELF_TEST
                      && twai_port_mode() != CAN_PORT_MODE_NO_ACK_SELF_TEST;
    can_port_status_t st;
    if (mode == twai_port_mode() && !broken("the same mode checked")) { return ESP_OK; }
    if (!twai_port_is_installed() && !broken("a mode change while down checked"))
    {
        return twai_port_set_mode(mode);
    }
    if (broken("bus-off refused first") && kept && twai_port_status(&st) == ESP_OK
        && st.state == CAN_PORT_STATE_BUS_OFF)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (wrong_core() && !broken(kept ? "the kept-driver switch not checked" : "the mode change not checked")
        && !(broken("the switch to normal not checked") && kept && mode == CAN_PORT_MODE_NORMAL))
    {
        if (broken("the new mode recorded")) { s_refused_mode = true; s_mode_shown = mode; }
        if (broken("the switch report written")) { s_refused_switch = true; }
        if (broken("sends refused after it") && kept) { s_sends_off = true; }
        return refuse_change();
    }
    return twai_port_set_mode(mode);
}

esp_err_t t22_configure(const twai_timing_config_t *timing, can_port_mode_t mode,
                        const twai_port_filter_t *filter)
{
    const bool same = memcmp(timing, &s_cfg.timing, sizeof(*timing)) == 0 && mode == twai_port_mode()
                      && filter->acceptance_code == s_cfg.filter.acceptance_code
                      && filter->acceptance_mask == s_cfg.filter.acceptance_mask
                      && filter->single_filter == s_cfg.filter.single_filter;
    const bool only_filter = memcmp(timing, &s_cfg.timing, sizeof(*timing)) == 0 && mode == twai_port_mode();
    esp_err_t e;
    if (same && !broken("the same settings checked")) { return ESP_OK; }
    if ((twai_port_is_installed() || broken("settings while down checked")) && wrong_core()
        && !broken("the settings not checked") && !(broken("a filter change not checked") && only_filter))
    {
        if (broken("the new settings recorded"))
        {
            /* into the port's record, with the driver left as it is */
            s_refused_mode = true;
            s_mode_shown = mode;
        }
        return refuse_change();
    }
    e = twai_port_configure(timing, mode, filter);
    if (e == ESP_OK)
    {
        s_cfg.timing = *timing;
        s_cfg.filter = *filter;
    }
    return e;
}

can_port_mode_t t22_mode(void) { return s_refused_mode ? s_mode_shown : twai_port_mode(); }

twai_port_step_t t22_last_step(void)
{
    return s_refused_step ? TWAI_PORT_STEP_INSTALL : twai_port_last_step();
}

esp_err_t t22_last_switch(twai_port_switch_report_t *out)
{
    const esp_err_t e = twai_port_last_switch(out);
    if (e == ESP_OK && s_refused_switch) { out->seq++; out->result = TWAI_PORT_ERR_WRONG_CORE; }
    return e;
}

esp_err_t t22_send(const twai_message_t *m, TickType_t wait)
{
    return s_sends_off ? ESP_ERR_INVALID_STATE : twai_port_send(m, wait);
}
