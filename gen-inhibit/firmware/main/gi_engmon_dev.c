/*
 * gi_engmon_dev -- the engine monitor's requests in the worker: see the header.
 * It uses the shared part through gm_host.h and touches no driver itself.
 */
#include "esp_timer.h"

#include "gm_host.h"
#include "gi_engmon_dev.h"

/*
 * Arm the module. With every other module off this brings the bus up. With one
 * armed the bus is up already; if its controller is off the bus, that is for an
 * arm of that module to end (spec 7), so this one is refused.
 *
 * The boot's flash writes must be done (spec 5.1 item 3; reviewer, 2026-12-30):
 * a write in a run stalls the worker, and answers are late or lost. The inhibit
 * waits for them in its gate (condition 10). The module is armed by hand only,
 * so its arm is refused and nothing waits.
 */
static esp_err_t arm(em_mode_t mode)
{
    gi_state_t *st = gm_state();
    const gm_port_mode_t others = gm_others_wish(st, GM_ENGMON);

    if (others == GM_PORT_LISTEN_ONLY)
    {
        return GEN_INHIBIT_ERR_EM_OBSERVE;
    }
    if (st->boot_writes_pending)
    {
        return GEN_INHIBIT_ERR_EM_BOOT_WRITES;
    }
    const bool new_bus = !gm_port_running();
    if (new_bus)
    {
        if (others != GM_PORT_OFF)
        {
            return GEN_INHIBIT_ERR_EM_CONTROLLER;
        }
        if (gm_port_up() != ESP_OK)
        {
            em_bus_lost(&st->em);
            return GEN_INHIBIT_ERR_EM_BUS;
        }
    }
    if (gi_engmon_arm(st, mode, new_bus, esp_timer_get_time()) != EM_ARMED)
    {
        return GEN_INHIBIT_ERR_EM_PASSED;
    }
    if (new_bus)
    {
        gm_port_new_sender();
    }
    return ESP_OK;
}

esp_err_t gm_em_apply(uint8_t what, uint32_t value, uint32_t arg)
{
    (void)what;
    (void)arg;
    if (gm_updating())
    {
        return ESP_ERR_NOT_ALLOWED;                     /* spec 8.1 row 12 */
    }
    esp_err_t r = ESP_OK;
    if (value == EM_OFF)
    {
        em_disarm(&gm_state()->em);
    }
    else
    {
        r = arm((em_mode_t)value);
    }
    /* The pending answer of a run that this ended is withdrawn there, or by the
     * worker later in this pass (withdraw_fallen()). */
    gm_port_settle();
    return r;
}

esp_err_t gen_inhibit_set_engmon(int mode)
{
    if (mode != EM_OFF && mode != EM_DRY_RUN && mode != EM_UNTIL_PASSED)
    {
        return ESP_ERR_INVALID_ARG;
    }
    return gm_request(GM_ENGMON, 0, (uint32_t)mode, 0);
}
