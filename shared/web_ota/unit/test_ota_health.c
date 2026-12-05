/*
 * ota_health.c's unit tests (the implementor's; README.md): the required set
 * with and without a project's bits (SPEC N10), the gate task on its core
 * (N9), early reports held, and, built with OTA_HEALTH_FAULT_INJECT, the
 * fault hook. The file includes ota_health.c, so each case resets its
 * statics; the gate task is run by hand from the stub's record. Self-checks,
 * not verification.
 */
#include <stdio.h>
#include <string.h>
#include "stub.h"
#include "../ota_health.c"

static int checks, failures;
#define CHECK(c) do { checks++; if (!(c)) { failures++; \
    fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)

static BaseType_t s_fake_core = tskNO_AFFINITY;
BaseType_t web_ota_core(void) { return s_fake_core; }

static void reset(void)
{
    stub_reset();
    s_health_group = NULL;
    s_pending_bits = 0;
    s_required = OTA_HEALTH_ALL;
    s_fake_core = tskNO_AFFINITY;
}

/* Run the gate task once, as the scheduler would. */
static void run_gate(void)
{
    CHECK(S.tasks == 1 && strcmp(S.task_name[0], "ota_health") == 0);
    S.task_fn[0](NULL);
}

static void test_default_required_set(void)
{
    reset();
    s_fake_core = 1;
    ota_health_init();
    CHECK(S.task_core[0] == 1);         /* N9 */
    S.state = ESP_OTA_IMG_PENDING_VERIFY;
#if OTA_HEALTH_FAULT_INJECT == 0
    ota_health_report(OTA_HEALTH_WIFI_AP | OTA_HEALTH_HTTPD);
    run_gate();
    CHECK(S.waited_for == 0x3);
    CHECK(S.marked_valid == 1 && S.rolled_back == 0);
#endif
}

static void test_project_bits(void)
{
    reset();
    CHECK(ota_health_require(BIT3) == ESP_OK);
    CHECK(ota_health_require(1u << 23) == ESP_OK);
    ota_health_init();
    S.state = ESP_OTA_IMG_PENDING_VERIFY;
    S.bits = OTA_HEALTH_WIFI_AP | OTA_HEALTH_HTTPD;     /* the project's bits missing */
    run_gate();
    CHECK(S.waited_for == (0x3 | BIT3 | (1u << 23)));
    CHECK(S.marked_valid == 0 && S.rolled_back == 1);

    reset();
    ota_health_require(BIT3);
    ota_health_init();
    S.state = ESP_OTA_IMG_PENDING_VERIFY;
    S.bits = OTA_HEALTH_WIFI_AP | OTA_HEALTH_HTTPD | BIT3;
    run_gate();
    CHECK(S.marked_valid == 1 && S.rolled_back == 0);
}

static void test_require_rules(void)
{
    reset();
    CHECK(ota_health_require(0) == ESP_ERR_INVALID_ARG);
    CHECK(ota_health_require(OTA_HEALTH_WIFI_AP) == ESP_ERR_INVALID_ARG);
    CHECK(ota_health_require(OTA_HEALTH_CAN) == ESP_ERR_INVALID_ARG);
    CHECK(ota_health_require(1u << 24) == ESP_ERR_INVALID_ARG);
    CHECK(ota_health_require(BIT3 | OTA_HEALTH_HTTPD) == ESP_ERR_INVALID_ARG);
    CHECK(s_required == OTA_HEALTH_ALL);
    ota_health_init();
    CHECK(ota_health_require(BIT4) == ESP_ERR_INVALID_STATE);
    CHECK(s_required == OTA_HEALTH_ALL);
}

static void test_early_reports_held(void)
{
    reset();
#if OTA_HEALTH_FAULT_INJECT == 0
    ota_health_report(OTA_HEALTH_WIFI_AP);
    CHECK(s_pending_bits == OTA_HEALTH_WIFI_AP);
    ota_health_init();
    CHECK(stub_logged("set_bits 0x1"));
    CHECK(s_pending_bits == 0);
#endif
}

static void test_not_pending(void)
{
    /* Already valid: nothing marked, nothing rolled back. */
    reset();
    ota_health_init();
    S.state = ESP_OTA_IMG_VALID;
    run_gate();
    CHECK(S.marked_valid == 0 && S.rolled_back == 0);
}

#if OTA_HEALTH_FAULT_INJECT
static void test_fault_hook(void)
{
    reset();
    ota_health_init();
    ota_health_report(OTA_HEALTH_FAULT_INJECT);
    CHECK((S.bits & OTA_HEALTH_FAULT_INJECT) == 0);
    ota_health_report(OTA_HEALTH_ALL);
    CHECK((S.bits & OTA_HEALTH_ALL) == (OTA_HEALTH_ALL & ~(EventBits_t)OTA_HEALTH_FAULT_INJECT));
    CHECK(ota_health_fault_inject_suppress(OTA_HEALTH_ALL) == (OTA_HEALTH_ALL & ~(EventBits_t)OTA_HEALTH_FAULT_INJECT));
}
#endif

int main(void)
{
    test_default_required_set();
    test_project_bits();
    test_require_rules();
    test_early_reports_held();
    test_not_pending();
#if OTA_HEALTH_FAULT_INJECT
    test_fault_hook();
#endif
    printf("test_ota_health%s: %d checks, %d failed: %s\n",
           OTA_HEALTH_FAULT_INJECT ? " (fault hook)" : "", checks, failures,
           failures ? "FAIL" : "PASS");
    return failures ? 1 : 0;
}
