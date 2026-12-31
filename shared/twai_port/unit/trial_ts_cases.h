/*
 * TRIAL, NEVER MERGED: the cases of twai_port_ll_trial_ts.h, for both chips'
 * register files. Included by test_twai_port.c and test_twai_port_s3.c, which
 * give CHECK(), reset() and stub_delays (one for each esp_rom_delay_us()).
 */
#ifndef TRIAL_TS_CASES_H
#define TRIAL_TS_CASES_H

#define TRIAL_BOTH (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_TS)

/* The status now, and what it becomes at the `at`th wait (0: never). */
static void trial_script(uint32_t now, int at, uint32_t then)
{
    stub_twai_dev.status = now;
    stub_twai_dev.abort_cmds = 0;
    stub_delays = 0;
    stub.delay_us_total = 0;
    stub.timer_reads = 0;
    stub.status_change_at = at;
    stub.status_after = then;
}

/* Both calls: EMPTY only once TS reads 0, and no abort command. */
static void case_trial_waits_for_ts(void)
{
    twai_port_buf_t (*const calls[])(void) = { twai_port_buf_state,
                                               twai_port_abort_if_awaiting };
    for (unsigned i = 0; i < 2; i++)
    {
        trial_script(TRIAL_BOTH, 7, TWAI_LL_STATUS_TBS);
        CHECK(calls[i]() == TWAI_PORT_BUF_EMPTY);
        CHECK(stub_delays == 7 && stub.delay_us_total == 7);
        CHECK(stub_twai_dev.abort_cmds == 0);

        /* At most 400 us, and then EMPTY. */
        trial_script(TRIAL_BOTH, 0, 0);
        CHECK(calls[i]() == TWAI_PORT_BUF_EMPTY);
        CHECK(stub.delay_us_total == 400 && stub_twai_dev.abort_cmds == 0);

        /* No wait in any other state. */
        trial_script(TWAI_LL_STATUS_TBS, 0, 0);
        CHECK(calls[i]() == TWAI_PORT_BUF_EMPTY);
        CHECK(stub_delays == 0 && stub.timer_reads == 0);
        trial_script(TWAI_LL_STATUS_TS, 0, 0);
        CHECK(calls[i]() == TWAI_PORT_BUF_TRANSMITTING);
        CHECK(stub_delays == 0 && stub_twai_dev.abort_cmds == 0);
        trial_script(0, 0, 0);
        CHECK(calls[i]() == TWAI_PORT_BUF_AWAITING);
        CHECK(stub_delays == 0 && stub_twai_dev.abort_cmds == (int)i);
    }
}

/* T12 as it was: its own 2 us steps to its own bound, and no clock read. */
static void case_trial_restart_stop(void)
{
    can_port_restart_report_t r;
    stub.clk_en0 = SYSTEM_TWAI_CLK_EN;
    trial_script(TRIAL_BOTH, 0, 0);
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(r.wait_us == 1000 && r.timed_out && r.entered_reset);
    CHECK(stub_delays == 500 && stub.delay_us_total == 1000);
    CHECK(stub.timer_reads == 0 && r.aborts == 0);
}

#define TRIAL_TS_CASES                                                      \
        { "trial_waits_for_ts", case_trial_waits_for_ts },                  \
        { "trial_restart_stop", case_trial_restart_stop },

#endif
