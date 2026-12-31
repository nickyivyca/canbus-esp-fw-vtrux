/*
 * T23's cases, for both chips' register files: an abort in our own frame's
 * arbitration field (TWAI_PORT_ABORT_IN_ARBITRATION). Included by
 * test_twai_port.c and test_twai_port_s3.c, which give CHECK(), reset(), and
 * ARB_UP(), an install in normal mode.
 *
 * The status changes at a given read of esp_timer (arb_script()), so a case can
 * tell that the abort followed the very next read of the status.
 */
#ifndef ARB_CASES_H
#define ARB_CASES_H

static int s_arb_change_at;             /* the clock read, from 1; 0: never */
static uint32_t s_arb_change_to;
static uint32_t s_arb_abort_status;     /* the status that the last abort met */
static int s_arb_abort_reads;           /* the clock reads made before it */

static void arb_on_timer(void)
{
    if (s_arb_change_at != 0 && stub.timer_reads == s_arb_change_at)
    {
        stub_twai_dev.status = s_arb_change_to;
    }
}

static void arb_on_abort(void)
{
    s_arb_abort_status = stub_twai_dev.status;
    s_arb_abort_reads = stub.timer_reads;
}

/* The status now, and what it becomes at the `at`th clock read from here. */
static void arb_script(uint32_t now, int at, uint32_t then)
{
    stub_twai_dev.status = now;
    stub.timer_reads = 0;
    s_arb_change_at = at;
    s_arb_change_to = then;
    s_arb_abort_status = 0xFFFFFFFFu;
    s_arb_abort_reads = -1;
}

/* Up, with 1 us at each clock read, and no abort so far. */
static void arb_up(void)
{
    ARB_UP();
    memset(&s_arb, 0, sizeof(s_arb));
    stub.timer_per_read_us = 1;
    stub.on_timer = arb_on_timer;
    stub_twai_dev.on_abort = arb_on_abort;
    stub_twai_dev.abort_cmds = 0;
    arb_script(TWAI_LL_STATUS_TBS, 0, 0);
}

static void arb_send(void)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = 0x7F0;
    CHECK(twai_port_send(&m, 0) == ESP_OK);
}

static twai_port_abort_arb_t arb_counts(void)
{
    twai_port_abort_arb_t n;
    memset(&n, 0xA5, sizeof(n));
    twai_port_abort_arb_counts(&n);
    return n;
}

/* The first abort of a frame waits for TS = 1 and goes out at once; the next
 * ones are T8's; the next frame's first abort waits again. */
static void case_arb_first_abort(void)
{
    arb_up();
    arb_send();
    arb_script(0, 5, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(stub_twai_dev.abort_cmds == 1);
    CHECK(s_arb_abort_status == TWAI_LL_STATUS_TS);
    CHECK(s_arb_abort_reads == 5);      /* nothing between the read and it */
    CHECK(arb_counts().aborts_in_arbitration == 1 && arb_counts().waits_ran_out == 0);

    /* The same frame: in transmission, no abort; awaiting again, T8's abort. */
    arb_script(TWAI_LL_STATUS_TS, 0, 0);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(stub_twai_dev.abort_cmds == 1);
    arb_script(0, 1, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(stub_twai_dev.abort_cmds == 2 && s_arb_abort_status == 0);
    CHECK(stub.timer_reads == 0);
    CHECK(arb_counts().aborts_in_arbitration == 1);

    /* The next frame. */
    arb_script(TWAI_LL_STATUS_TBS, 0, 0);
    arb_send();
    arb_script(0, 3, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(stub_twai_dev.abort_cmds == 3 && s_arb_abort_status == TWAI_LL_STATUS_TS);
    CHECK(arb_counts().aborts_in_arbitration == 2);
}

/* A call that finds the frame in transmission issues nothing and does not use
 * up the frame's first abort. */
static void case_arb_transmitting_first(void)
{
    arb_up();
    arb_send();
    arb_script(TWAI_LL_STATUS_TS, 0, 0);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(stub_twai_dev.abort_cmds == 0 && arb_counts().aborts_in_arbitration == 0);
    arb_script(0, 2, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(s_arb_abort_status == TWAI_LL_STATUS_TS);
    CHECK(arb_counts().aborts_in_arbitration == 1);
}

/* Only a frame that the driver takes arms the wait. */
static void case_arb_refused_send(void)
{
    arb_up();
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    static const esp_err_t refusals[] = { ESP_ERR_TIMEOUT, ESP_FAIL, ESP_ERR_INVALID_STATE };
    for (unsigned i = 0; i < sizeof(refusals) / sizeof(refusals[0]); i++)
    {
        stub.transmit_ret = refusals[i];
        CHECK(twai_port_send(&m, 0) == refusals[i]);
        arb_script(0, 1, TWAI_LL_STATUS_TS);
        CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
        CHECK(stub_twai_dev.abort_cmds == (int)i + 1 && s_arb_abort_status == 0);
        CHECK(stub.timer_reads == 0);
    }
    CHECK(arb_counts().aborts_in_arbitration == 0 && arb_counts().waits_ran_out == 0);
}

/* The buffer comes free in the wait: no abort, and EMPTY. */
static void case_arb_free_in_wait(void)
{
    arb_up();
    arb_send();
    arb_script(0, 4, TWAI_LL_STATUS_TBS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_EMPTY);
    CHECK(stub_twai_dev.abort_cmds == 0);
    const twai_port_abort_arb_t n = arb_counts();
    CHECK(n.aborts_in_arbitration == 0 && n.waits_ran_out == 0 && n.free_max_us == 0);
}

/* TS never reads 1: T8's abort after 1 ms, counted apart. */
static void case_arb_wait_runs_out(void)
{
    arb_up();
    arb_send();
    stub.timer_per_read_us = 0;         /* only the 1 us steps pass */
    stub_delays = 0;
    arb_script(0, 0, 0);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(stub_twai_dev.abort_cmds == 1 && s_arb_abort_status == 0);
    CHECK(s_arb_abort_reads == 1001 && stub_delays == 1000);
    CHECK(arb_counts().waits_ran_out == 1 && arb_counts().aborts_in_arbitration == 0);
    /* That was the frame's first abort. */
    arb_script(0, 1, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(stub_twai_dev.abort_cmds == 2 && stub.timer_reads == 0);
    /* And its time to a free buffer runs from it. */
    stub.timer_per_read_us = 7;
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 7);
}

/*
 * The state changes between the wait's last read and the new one: the stub
 * changes it at the new read.
 */
static void case_arb_new_read_after_wait(void)
{
    static const struct { uint32_t status; twai_port_buf_t ret; } c[] = {
        { TWAI_LL_STATUS_TBS, TWAI_PORT_BUF_EMPTY },
        { TWAI_LL_STATUS_TS, TWAI_PORT_BUF_TRANSMITTING },
    };
    for (unsigned i = 0; i < sizeof(c) / sizeof(c[0]); i++)
    {
        reset();
        arb_up();
        arb_send();
        stub.timer_per_read_us = 1000;
        arb_script(0, 0, 0);
        /* The reads: T8's, the wait's at 0 us, the wait's at 1000 us, the new. */
        stub_twai_dev.status_reads = 0;
        stub_twai_dev.change_at_read = 4;
        stub_twai_dev.change_to = c[i].status;
        CHECK(twai_port_abort_if_awaiting() == c[i].ret);
        CHECK(stub_twai_dev.status_reads == 4);
        CHECK(stub_twai_dev.abort_cmds == 0);
        CHECK(arb_counts().waits_ran_out == 1 && arb_counts().aborts_in_arbitration == 0);
    }
    /* In transmission: the frame has had no abort yet, so its first one still
     * waits for TS = 1. */
    stub.timer_per_read_us = 1;
    arb_script(0, 2, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(s_arb_abort_status == TWAI_LL_STATUS_TS);
}

/* The first abort, at TS = 1, at a clock reading of its own. */
static void arb_abort_now(void)
{
    stub.timer_per_read_us = 0;
    arb_script(0, 1, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
}

/* The longest time from a frame's first abort to a free buffer. */
static void case_arb_free_time(void)
{
    arb_up();

    /* It ends at the state read. A later abort does not start it again, and a
     * read that is not EMPTY does not end it. */
    arb_send();
    arb_abort_now();
    stub.timer_extra_us += 100;
    stub_twai_dev.status = TWAI_LL_STATUS_TS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_TRANSMITTING);
    stub_twai_dev.status = 0;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_AWAITING);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(arb_counts().free_max_us == 0);
    /* The buffer free with the frame still going out: not yet. */
    stub_twai_dev.status = TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_TS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_TRANSMITTING);
    CHECK(arb_counts().free_max_us == 0);
    stub.timer_extra_us += 50;
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 150);
    /* Once: a free buffer seen again later adds nothing. */
    stub.timer_extra_us += 500;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 150);

    /* At the abort-if-awaiting, and a longer one. */
    arb_send();
    arb_abort_now();
    stub.timer_extra_us += 300;
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 300);

    /* At the next frame that the driver takes, not at one that it refuses. */
    arb_send();
    arb_abort_now();
    stub.timer_extra_us += 400;
    stub.transmit_ret = ESP_ERR_TIMEOUT;
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    CHECK(twai_port_send(&m, 0) == ESP_ERR_TIMEOUT);
    CHECK(arb_counts().free_max_us == 300);
    stub.transmit_ret = ESP_OK;
    stub.timer_extra_us += 1;
    arb_send();
    CHECK(arb_counts().free_max_us == 401);

    /* A shorter one leaves the longest. */
    arb_abort_now();
    stub.timer_extra_us += 20;
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 401);

    /* A time past 32 bits stays at the field's top. */
    arb_send();
    arb_abort_now();
    stub.timer_extra_us += 0x100000005LL;
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == UINT32_MAX);
}

/* The time starts at the abort, not at the call: the wait is not in it. */
static void case_arb_free_time_after_wait(void)
{
    arb_up();
    arb_send();
    arb_script(0, 51, TWAI_LL_STATUS_TS);
    CHECK(twai_port_abort_if_awaiting() == TWAI_PORT_BUF_AWAITING);
    CHECK(s_arb_abort_reads == 51);
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 1);       /* the one clock read since */
}

/* A teardown takes the frame with it: the open time is dropped, and nothing is
 * armed. A refused one drops nothing. */
static void case_arb_teardown(void)
{
    arb_up();
    arb_send();
    arb_abort_now();
    arb_send();                         /* armed, and an abort open */
    arb_abort_now();
    stub.uninstall_ret = ESP_FAIL;
    CHECK(twai_port_teardown() == ESP_FAIL);
    CHECK(s_arb.open);
    arb_send();
    CHECK(s_arb.armed);
    arb_abort_now();
    s_arb.armed = true;
    stub.uninstall_ret = ESP_OK;
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(!s_arb.open && !s_arb.armed);
    stub.timer_extra_us += 900;
    stub_twai_dev.status = TWAI_LL_STATUS_TBS;
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(arb_counts().free_max_us == 0);
}

/* T12 does not change: a frame's first abort in the restart stop is T8's, on
 * every poll, with no wait and no clock read. */
static void case_arb_restart_stop(void)
{
    arb_up();
    arb_send();
    stub.clk_en0 = SYSTEM_TWAI_CLK_EN;
    arb_script(TWAI_LL_STATUS_RS, 1, TWAI_LL_STATUS_TS);
    stub_delays = 0;
    stub.status_change_at = 3;
    stub.status_after = TWAI_LL_STATUS_TBS;
    can_port_restart_report_t r;
    memset(&r, 0xA5, sizeof(r));        /* a stop that returns early leaves it */
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(stub_twai_dev.abort_cmds == 3 && r.aborts == 3);
    CHECK(s_arb_abort_status == TWAI_LL_STATUS_RS);
    CHECK(r.wait_us == 6 && !r.timed_out && r.entered_reset);
    CHECK(stub.timer_reads == 0);
    CHECK(arb_counts().aborts_in_arbitration == 0 && arb_counts().waits_ran_out == 0);

    /* With an abort's time still open: no clock read either. */
    reset();
    arb_up();
    arb_send();
    arb_abort_now();
    stub.clk_en0 = SYSTEM_TWAI_CLK_EN;
    arb_script(TWAI_LL_STATUS_TBS, 0, 0);
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(r.entered_reset && r.aborts == 0 && stub.timer_reads == 0);
}

static void case_arb_mark(void)
{
    CHECK(strstr(twai_port_abort_arb_build, "abort in arbitration build") != NULL);
}

#define ARB_CASES                                                           \
        { "arb_first_abort", case_arb_first_abort },                        \
        { "arb_transmitting_first", case_arb_transmitting_first },          \
        { "arb_refused_send", case_arb_refused_send },                      \
        { "arb_free_in_wait", case_arb_free_in_wait },                      \
        { "arb_wait_runs_out", case_arb_wait_runs_out },                    \
        { "arb_new_read_after_wait", case_arb_new_read_after_wait },        \
        { "arb_free_time", case_arb_free_time },                            \
        { "arb_free_time_after_wait", case_arb_free_time_after_wait },      \
        { "arb_teardown", case_arb_teardown },                              \
        { "arb_restart_stop", case_arb_restart_stop },                      \
        { "arb_mark", case_arb_mark },

#endif
