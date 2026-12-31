/*
 * main_x2 -- app_main of the inhibit's bench image on the ESP32-CAN-X2: the
 * order of ../../firmware/main/main.c and of the stock code's start, without the
 * stock code. Never for the truck (../README.md).
 *
 * The inhibit has the first CAN port. The second, an MCP2515, stays off the bus.
 */
#include <stdio.h>

#include "esp_log.h"

#include "board.h"
#include "esp_err.h"
#include "esp_event.h"
#include "esp_mac.h"
#include "esp_netif.h"
#include "nvs_flash.h"

#include "can_port.h"
#include "mcp2515_port.h"
#include "ota_health.h"
#include "web_ota.h"
#include "wifi_network.h"

#include "gen_inhibit.h"
#include "gi_wican.h"
#include "gi_x2_ap.h"       /* GI_X2_AP_PASSWORD, made at configure; never printed */

#if !defined(GI_X2_BENCH) || !GI_X2_BENCH
#error "this file is for the ESP32-CAN-X2's bench image only (GI_X2_BENCH, main/CMakeLists.txt)"
#endif
/* The image's mark: vtrux_checks.json refuses it in a release. */
const char gi_x2_bench_build[] = "gen-inhibit: ESP32-CAN-X2 bench image, never for the truck";

/*
 * CAN2 OFF THE BUS. The MCP2515 keeps running through a reset of the ESP, so an
 * image before this one can have left it acknowledging frames. A bring-up resets
 * it (mcp2515_port M3), here into listen-only, which sends and acknowledges
 * nothing. The teardown leaves it in configuration mode (M4).
 */
static void can2_off(void)
{
    mcp2515_port_config_t c;
    mcp2515_port_config_defaults(&c);
    c.board_port = 1;
    c.mode = MCP2515_PORT_MODE_LISTEN_ONLY;
    ESP_ERROR_CHECK(can_port_register(1, &mcp2515_port_ops, NULL));
    ESP_ERROR_CHECK(mcp2515_port_setup(&c));
    ESP_ERROR_CHECK(mcp2515_port_up());
    ESP_ERROR_CHECK(mcp2515_port_down());
}

static void hotspot_start(void)
{
    static char ssid[33];
    uint8_t mac[6] = {0};
    ESP_ERROR_CHECK(esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP));
    snprintf(ssid, sizeof(ssid), "GI_X2_BENCH_%02x%02x%02x", mac[3], mac[4], mac[5]);
    /* The stock firmware's channel and addresses, which the bench tools expect. */
    const wifi_network_settings_t settings = {
        .ap_ssid     = ssid,
        .ap_password = GI_X2_AP_PASSWORD,
        .ap_channel  = 6,
        .ap_ip       = "192.168.80.1",
        .ap_netmask  = "255.255.255.0",
        .hostname    = "gi-x2-bench",   /* not the hotspot's name: web_ota logs it */
    };
    wifi_network_init(&settings);
}

void app_main(void)
{
    ESP_LOGW("gi_x2", "%s", gi_x2_bench_build);
    web_ota_set_core(BOARD_CORE_NET);
    ota_health_init();                  /* before NVS and the network (web_ota N10) */
    can2_off();
    gi_wican_register();                /* port 0, the update gate, the requests */

    ESP_ERROR_CHECK(nvs_flash_init());
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());

    gen_inhibit_init();
    ESP_ERROR_CHECK(web_ota_server_start() != NULL ? ESP_OK : ESP_FAIL);
    hotspot_start();
    gen_inhibit_radio_started();        /* spec 7 condition 10 */
}
