/*
 * The module's status, spec M8.2: em_json() against pages written out here. The
 * names are a published interface, so each is in this file as the spec has it.
 */
#include <stdio.h>
#include <string.h>

#include "engmon_test.h"

#define NOW (50000 * MS)

static char g_buf[600];

static const char *page(const em_t *m)
{
    const int n = em_json(m, "error-frame rate exceeded", NOW, g_buf, sizeof g_buf);

    ck_eq(n, (long)strlen(g_buf), "the length that it returns");
    return g_buf;
}

static void is(const em_t *m, const char *want, const char *what)
{
    const bool same = strcmp(page(m), want) == 0;

    ck(same, what);
    if (!same)
    {
        printf("    got  %s\n    want %s\n", g_buf, want);
    }
}

static void has(const em_t *m, const char *want)
{
    ck(strstr(page(m), want) != NULL, want);
}

/* Whole pages */
void case_page(void)
{
    em_t m;

    em_init(&m);
    is(&m, "\"engine_monitor\":{\"mode\":\"off\",\"off_reason\":\"boot\",\"run\":false,"
           "\"wait\":\"\",\"last_end\":\"\",\"trip\":\"\",\"trip_intercept\":\"\","
           "\"engine_rpm\":0,\"torque_nm\":0.000,\"cap_nm\":50.000,\"cap_zero_rpm\":2100,"
           "\"running_ms\":0,\"monitors_done\":null,\"monitors_live\":false}",
       "at boot");

    m.mode = EM_UNTIL_PASSED;
    m.run.on = true;
    m.run.wait = EM_WAIT_NONE;
    m.run.last_end = EM_END_VCM;
    m.sig.engine_rpm = 2050;
    m.torque_mnm = -125;
    m.running_us = 7199999999LL;
    m.sig.monitors_seen.have = true;
    m.sig.monitors_seen.at = NOW - 500 * MS;
    m.sig.bit_b7 = true;
    is(&m, "\"engine_monitor\":{\"mode\":\"until_passed\",\"off_reason\":\"\",\"run\":true,"
           "\"wait\":\"\",\"last_end\":\"vcm\",\"trip\":\"\",\"trip_intercept\":\"\","
           "\"engine_rpm\":2050,\"torque_nm\":-0.125,\"cap_nm\":8.333,\"cap_zero_rpm\":2100,"
           "\"running_ms\":7199999,\"monitors_done\":1,\"monitors_live\":true}",
       "in a run");

    m.run.on = false;
    m.trip = EM_TRIP_INTERCEPT;
    m.torque_mnm = 0;
    m.sig.engine_rpm = 3000;
    m.run.wait = EM_WAIT_HOLD;
    is(&m, "\"engine_monitor\":{\"mode\":\"until_passed\",\"off_reason\":\"\",\"run\":false,"
           "\"wait\":\"\",\"last_end\":\"vcm\",\"trip\":\"intercept\","
           "\"trip_intercept\":\"error-frame rate exceeded\","
           "\"engine_rpm\":3000,\"torque_nm\":0.000,\"cap_nm\":-20.000,\"cap_zero_rpm\":2100,"
           "\"running_ms\":7199999,\"monitors_done\":1,\"monitors_live\":true}",
       "after a trip");

    /* The monitors' status: how many, and whether it is live (M2.4) */
    m.sig.bit_b5 = true;
    has(&m, "\"monitors_done\":2,");
    m.sig.bit_b7 = false;
    has(&m, "\"monitors_done\":1,");
    m.sig.bit_b5 = false;
    has(&m, "\"monitors_done\":0,");
    m.sig.status_frozen = true;
    has(&m, "\"monitors_live\":false}");
    m.sig.status_frozen = false;
    has(&m, "\"monitors_live\":true}");
    m.sig.monitors_seen.at -= 1;
    has(&m, "\"monitors_live\":false}");
    has(&m, "\"monitors_done\":0,");

    /* A short buffer is not overrun, and the length needed is returned. */
    char small[40];
    memset(small, 'x', sizeof small);
    const long whole = (long)strlen(page(&m));
    ck_eq(em_json(&m, "error-frame rate exceeded", NOW, small, 20), whole, "the length needed");
    ck(small[19] == '\0' && small[20] == 'x', "nothing past a short buffer");
}

/* Every name of the table in M8.2 */
void case_names(void)
{
    static const char *const off[] = { "boot", "request", "key_off", "passed", "time_limit", "bus_lost" };
    static const char *const wait[] = { "", "signals", "vcm_idle", "engine_speed", "road_speed", "hold",
                                        "intercept_busy" };
    static const char *const end[] = { "", "speed_old", "vcm", "road_speed" };
    static const char *const trip[] = { "", "overspeed", "out_of_band", "not_following", "vcm_fault", "lost_051",
                                        "lost_054", "lost_471", "lost_5a2", "lost_617", "intercept" };
    char want[64];
    em_t m;

    em_init(&m);
    for (unsigned i = 0; i < sizeof off / sizeof off[0]; i++)
    {
        m.off_why = (em_off_t)i;
        snprintf(want, sizeof want, "\"off_reason\":\"%s\",", off[i]);
        has(&m, want);
    }
    m.mode = EM_DRY_RUN;
    has(&m, "\"mode\":\"dry_run\",\"off_reason\":\"\",");
    for (unsigned i = 0; i < sizeof wait / sizeof wait[0]; i++)
    {
        m.run.wait = (em_wait_t)i;
        snprintf(want, sizeof want, "\"wait\":\"%s\",", wait[i]);
        has(&m, want);
    }
    for (unsigned i = 0; i < sizeof end / sizeof end[0]; i++)
    {
        m.run.last_end = (em_end_t)i;
        snprintf(want, sizeof want, "\"last_end\":\"%s\",", end[i]);
        has(&m, want);
    }
    for (unsigned i = 0; i < sizeof trip / sizeof trip[0]; i++)
    {
        m.trip = (em_trip_t)i;
        snprintf(want, sizeof want, "\"trip\":\"%s\",", trip[i]);
        has(&m, want);
    }
}
