/*
 * wifi_network.c's unit tests (the implementor's; README.md): the project's
 * settings reach the driver (SPEC N4) as config.json's did before the move,
 * with the driver's configuration in RAM; the connect task on its core
 * (N9); the STA's address to the project's callback; the AP's start to the
 * health gate. The file includes wifi_network.c, so each case resets its
 * statics. Self-checks, not verification.
 */
#include <stdio.h>
#include <string.h>
#include "stub.h"
#include "../wifi_network.c"

static int checks, failures;
#define CHECK(c) do { checks++; if (!(c)) { failures++; \
    fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

static BaseType_t s_fake_core = tskNO_AFFINITY;
BaseType_t web_ota_core(void) { return s_fake_core; }
void ota_health_report(EventBits_t bits) { stub_log("health 0x%x", (unsigned)bits); }

static char got_ip[32];
static int got_ip_calls;
static void on_ip(const char *ip) { got_ip_calls++; snprintf(got_ip, sizeof(got_ip), "%s", ip); }
static void wait_awake(void) { stub_log("wait_awake"); }

static void reset(void)
{
    stub_reset();
    s_wifi_event_group = NULL;
    xwifi_handle = NULL;
    ap_auto_disable = 0;
    s_retry_num = 0;
    s_sta_got_ip = NULL;
    s_wait_awake = NULL;
    memset(s_hostname, 0, sizeof(s_hostname));
    s_fake_core = tskNO_AFFINITY;
    got_ip_calls = 0;
    got_ip[0] = 0;
}

static wifi_network_settings_t ap_only(char *ssid_buf)
{
    snprintf(ssid_buf, 33, "WiCAN_0123456789ab");
    return (wifi_network_settings_t){
        .ap_ssid = ssid_buf, .ap_password = "@meatpi#", .ap_channel = 6,
        .ap_ip = "192.168.80.1", .ap_netmask = "255.255.255.0",
        .sta_enabled = false, .sta_ssid = "MeatPi", .sta_password = "TomatoSauce",
        .sta_auth_threshold = WIFI_AUTH_WPA3_PSK, .ap_auto_disable = false,
        .power_save = false, .hostname = ssid_buf,
        .sta_got_ip = on_ip, .wait_awake = wait_awake,
    };
}

static void test_ap_only(void)
{
    reset();
    char ssid[33];
    wifi_network_settings_t s = ap_only(ssid);
    wifi_network_init(&s);
    CHECK(S.storage_set == 1 && S.storage == WIFI_STORAGE_RAM);
    CHECK(stub_before("wifi_storage 1", "wifi_config ap"));
    CHECK(S.mode == WIFI_MODE_AP);
    CHECK(S.sta_cfg_set == 0);
    CHECK(S.tasks == 0);                /* no connect task without the STA */
    CHECK(S.ps == WIFI_PS_NONE);
    CHECK(S.ap_cfg_set == 1);
    CHECK(strcmp((const char *)S.ap_cfg.ap.ssid, "WiCAN_0123456789ab") == 0);
    CHECK(strcmp((const char *)S.ap_cfg.ap.password, "@meatpi#") == 0);
    CHECK(S.ap_cfg.ap.channel == 6);
    CHECK(S.ap_cfg.ap.max_connection == 4);
    CHECK(S.ap_cfg.ap.authmode == WIFI_AUTH_WPA2_WPA3_PSK);
    /* the host name is kept by the component, not the caller's buffer */
    CHECK(strcmp(S.hostname, "WiCAN_0123456789ab") == 0);
    CHECK(S.hostname_ptr != ssid);
    memset(ssid, 'x', 18);
    CHECK(strcmp(S.hostname_ptr, "WiCAN_0123456789ab") == 0);
    /* the AP's address and gateway, then its netmask */
    CHECK(S.ip_strs == 3);
    CHECK(strcmp(S.ip_str[0], "192.168.80.1") == 0);
    CHECK(strcmp(S.ip_str[1], "192.168.80.1") == 0);
    CHECK(strcmp(S.ip_str[2], "255.255.255.0") == 0);
    CHECK(S.ip_info.ip.addr == (192u | 168u << 8 | 80u << 16 | 1u << 24));
    CHECK(S.wifi_starts == 1);
    /* a second init does nothing */
    wifi_network_init(&s);
    CHECK(S.wifi_starts == 1 && S.ap_cfg_set == 1);
}

static void test_ap_and_sta(void)
{
    reset();
    s_fake_core = 1;
    char ssid[33];
    wifi_network_settings_t s = ap_only(ssid);
    s.sta_enabled = true;
    s.power_save = true;
    s.ap_channel = 11;
    wifi_network_init(&s);
    CHECK(S.mode == WIFI_MODE_APSTA);
    CHECK(S.sta_cfg_set == 1);
    CHECK(strcmp((const char *)S.sta_cfg.sta.ssid, "MeatPi") == 0);
    CHECK(strcmp((const char *)S.sta_cfg.sta.password, "TomatoSauce") == 0);
    CHECK(S.sta_cfg.sta.threshold.authmode == WIFI_AUTH_WPA3_PSK);
    CHECK(S.sta_cfg.sta.scan_method == WIFI_ALL_CHANNEL_SCAN);
    CHECK(S.sta_cfg.sta.sort_method == WIFI_CONNECT_AP_BY_SIGNAL);
    CHECK(S.sta_cfg.sta.pmf_cfg.capable && !S.sta_cfg.sta.pmf_cfg.required);
    CHECK(S.sta_cfg.sta.rm_enabled == 1 && S.sta_cfg.sta.btm_enabled == 1);
    CHECK(S.ap_cfg.ap.channel == 11);
    CHECK(S.ps == WIFI_PS_MIN_MODEM);
    CHECK(S.tasks == 1 && strcmp(S.task_name[0], "wifi_conn_task") == 0);
    CHECK(S.task_core[0] == 1);         /* N9 */

    reset();
    s.sta_auth_threshold = WIFI_AUTH_WPA2_PSK;
    wifi_network_init(&s);
    CHECK(S.sta_cfg.sta.threshold.authmode == WIFI_AUTH_WPA2_PSK);
    CHECK(S.task_core[0] == tskNO_AFFINITY);
}

static void test_long_strings(void)
{
    /* A 32-character SSID and a 64-character password fill their fields and
     * write nothing past them. */
    reset();
    char ssid[33];
    wifi_network_settings_t s = ap_only(ssid);
    static const char ssid32[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345";
    static const char pass64[] = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    s.ap_ssid = ssid32;
    s.ap_password = "short";
    s.sta_enabled = true;
    s.sta_password = pass64;
    wifi_network_init(&s);
    CHECK(memcmp(S.ap_cfg.ap.ssid, ssid32, 32) == 0);
    CHECK(strcmp((const char *)S.ap_cfg.ap.password, "short") == 0);
    CHECK(memcmp(S.sta_cfg.sta.password, pass64, 64) == 0);
}

static void test_events(void)
{
    reset();
    char ssid[33];
    wifi_network_settings_t s = ap_only(ssid);
    s.sta_enabled = true;
    wifi_network_init(&s);
    CHECK(S.handler != NULL);
    /* 192.0.2.5: a documentation address (RFC 5737, TEST-NET-1). */
    ip_event_got_ip_t ev = { .ip_info = { .ip = { .addr = 192u | 0u << 8 | 2u << 16 | 5u << 24 } } };
    S.mode = WIFI_MODE_APSTA;
    S.handler(NULL, IP_EVENT, IP_EVENT_STA_GOT_IP, &ev);
    CHECK(got_ip_calls == 1 && strcmp(got_ip, "192.0.2.5") == 0);
    CHECK(wifi_network_is_connected());
    S.handler(NULL, WIFI_EVENT, WIFI_EVENT_AP_START, NULL);
    CHECK(stub_logged("health 0x1"));

    /* no callback: nothing called, nothing broken */
    reset();
    s.sta_got_ip = NULL;
    wifi_network_init(&s);
    S.mode = WIFI_MODE_APSTA;
    S.handler(NULL, IP_EVENT, IP_EVENT_STA_GOT_IP, &ev);
    CHECK(got_ip_calls == 0);
}

int main(void)
{
    test_ap_only();
    test_ap_and_sta();
    test_long_strings();
    test_events();
    printf("test_wifi_network: %d checks, %d failed: %s\n", checks, failures,
           failures ? "FAIL" : "PASS");
    return failures ? 1 : 0;
}
