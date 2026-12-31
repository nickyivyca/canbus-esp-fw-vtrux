/*
 * wican_x2 -- gi_wican.c's registrations, handed to vtrux/web_ota: see wican.h.
 */
#include "esp_check.h"
#include "web_ota.h"

#include "wican.h"

static wican_bus_owner_t s_owner;

static web_ota_answer_t gate_begin(void)
{
    switch (s_owner.ota_begin())
    {
    case WICAN_OTA_GO:      return WEB_OTA_GO;
    case WICAN_OTA_REFUSED: return WEB_OTA_REFUSED;
    default:                return WEB_OTA_NO_ANSWER;
    }
}

static void gate_failed(void)
{
    s_owner.ota_failed();
}

void wican_register_bus_owner(const wican_bus_owner_t *owner)
{
    s_owner = *owner;
    const web_ota_gate_t gate = {
        .ota_begin      = gate_begin,
        .ota_failed     = gate_failed,
        .refused_body   = s_owner.ota_refused_body,
        .no_answer_body = s_owner.ota_no_answer_body,
    };
    ESP_ERROR_CHECK(web_ota_register_gate(&gate));
}

void wican_register_uris(wican_uri_hook_t hook, size_t slots)
{
    ESP_ERROR_CHECK(web_ota_register_uris(hook, slots));
}
