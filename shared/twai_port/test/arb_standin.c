/*
 * The T23 cases' can-fail (test_arb_on_fake.c): the tester's own T23, written
 * from SPEC.md and the fake's register calls, in front of the real twai_port
 * built without the switch. As written it must pass every T23 case; each form
 * T23_BROKEN names breaks one rule, and `make t23-standins` passes only if
 * each is caught by a check.
 */
#define T23_STANDIN_IMPL
#include "arb_standin.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "hal/twai_ll.h"
#include "twai_fake.h"

#include <stdlib.h>
#include <string.h>

const char t23_build[] = "the tester's T23";

static bool broken(const char *name)
{
    const char *b = getenv("T23_BROKEN");
    return b != NULL && strcmp(b, name) == 0;
}

static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static twai_port_abort_arb_t s_counts;
static bool s_armed;            /* the next abort is a frame's first */
static bool s_frames;           /* a frame was taken before */
static bool s_open;             /* a time to a free buffer runs */
static int64_t s_from;

static twai_port_buf_t state(void)
{
    const uint32_t st = twai_ll_get_status(TWAI_LL_GET_HW(0));
    /* T8's "empty" needs TS = 0 too (Q201, 2026-12-31). */
    if ((st & TWAI_LL_STATUS_TBS) && broken("empty at TBS 1")) { return TWAI_PORT_BUF_EMPTY; }
    if (st & TWAI_LL_STATUS_TS) { return TWAI_PORT_BUF_TRANSMITTING; }
    return (st & TWAI_LL_STATUS_TBS) ? TWAI_PORT_BUF_EMPTY : TWAI_PORT_BUF_AWAITING;
}

static void end_time(void)
{
    uint32_t us;
    if (!s_open) { return; }
    us = (uint32_t)(esp_timer_get_time() - s_from);
    if (us > s_counts.free_max_us || broken("the last time kept")) { s_counts.free_max_us = us; }
    s_open = false;
}

/* The abort command. `first`: a frame's first one, from which the time runs. */
static void command(bool first, int64_t called_at)
{
    if (broken("no abort")) { return; }
    twai_ll_set_cmd_abort_tx(TWAI_LL_GET_HW(0));
    if (first || broken("the time from the last abort"))
    {
        s_open = true;
        s_from = broken("the time from the call") ? called_at : esp_timer_get_time();
    }
}

static twai_port_buf_t abort_first(void)
{
    const int64_t t0 = esp_timer_get_time();
    const int64_t bound = broken("no bound") ? 5000 : broken("half the bound") ? 500 : 1000;
    twai_port_buf_t s;
    for (;;)
    {
        esp_rom_delay_us(1);
        if (esp_timer_get_time() - t0 >= bound) { break; }
        s = state();
        if (s == TWAI_PORT_BUF_EMPTY)
        {
            if (broken("an abort into a free buffer")) { command(false, t0); }
            return broken("a free buffer reported awaiting") ? TWAI_PORT_BUF_AWAITING : s;
        }
        if (s == TWAI_PORT_BUF_TRANSMITTING)
        {
            if (broken("a late abort")) { esp_rom_delay_us(10); }
            command(true, t0);
            if (!broken("TS 1 not counted")) { s_counts.aborts_in_arbitration++; }
            return broken("TS 1 reported transmitting") ? s : TWAI_PORT_BUF_AWAITING;
        }
    }
    if (broken("the ran-out wait counted as TS 1")) { s_counts.aborts_in_arbitration++; }
    else if (!broken("the ran-out wait not counted")) { s_counts.waits_ran_out++; }
    s = state();
    if (broken("no abort at the end")) { return s; }
    if (s == TWAI_PORT_BUF_AWAITING || broken("an abort at the end whatever the state")) { command(true, t0); }
    return s;
}

twai_port_buf_t t23_abort_if_awaiting(void)
{
    twai_port_buf_t s;
    taskENTER_CRITICAL(&s_mux);
    s = state();
    if (s == TWAI_PORT_BUF_AWAITING)
    {
        const bool first = s_armed;
        if (!broken("every abort waits")) { s_armed = false; }
        if (first && !broken("no wait"))
        {
            if (broken("two critical sections"))
            {
                taskEXIT_CRITICAL(&s_mux);
                taskENTER_CRITICAL(&s_mux);
            }
            s = abort_first();
        }
        else { command(first, esp_timer_get_time()); }
    }
    else
    {
        if (s == TWAI_PORT_BUF_TRANSMITTING && broken("used up at TS 1")) { s_armed = false; }
        if (s == TWAI_PORT_BUF_EMPTY && !broken("the time ends at a state read only")) { end_time(); }
    }
    taskEXIT_CRITICAL(&s_mux);
    return s;
}

twai_port_buf_t t23_buf_state(void)
{
    const twai_port_buf_t s = state();
    if ((s == TWAI_PORT_BUF_EMPTY && !broken("the time ends at an abort only")) || broken("the time ends at any read"))
    {
        end_time();
    }
    return s;
}

static esp_err_t taken(esp_err_t e, bool was_empty)
{
    if (e == ESP_OK && !broken("the time runs past the next frame")) { end_time(); }
    if ((e == ESP_OK || broken("a refused frame counts")) && !(s_frames && broken("the first frame only"))
        && (was_empty || !broken("a queued frame does not count")))
    {
        s_armed = s_frames = true;
    }
    return e;
}

esp_err_t t23_send(const twai_message_t *m, TickType_t wait)
{
    const bool was_empty = twai_port_buf_state() == TWAI_PORT_BUF_EMPTY;
    return taken(twai_port_send(m, wait), was_empty);
}

esp_err_t t23_send_tagged(const twai_message_t *m, TickType_t wait, uint32_t tag)
{
    const bool was_empty = twai_port_buf_state() == TWAI_PORT_BUF_EMPTY;
    return taken(twai_port_send_tagged(m, wait, tag), was_empty);
}

esp_err_t t23_install(void)
{
    if (broken("the counts cleared at an install")) { memset(&s_counts, 0, sizeof(s_counts)); }
    return twai_port_install();
}

static void drop_time(void)
{
    if (!broken("an open time kept at a teardown")) { s_open = false; }
    if (broken("an open time ended at a teardown")) { s_open = true; end_time(); }
}

esp_err_t t23_teardown(void)
{
    if (s_open) { drop_time(); }
    return twai_port_teardown();
}

esp_err_t t23_restart_stop(can_port_restart_report_t *out)
{
    if (broken("the restart stop waits")) { (void)t23_abort_if_awaiting(); }
    return twai_port_restart_stop(out);
}

esp_err_t t23_set_mode(can_port_mode_t mode)
{
    const int installs = twai_fake_install_count();
    esp_err_t e;
    if (broken("the kept-driver switch waits")) { (void)t23_abort_if_awaiting(); }
    e = twai_port_set_mode(mode);
    if (s_open && twai_fake_install_count() != installs && !broken("an open time kept at a mode change")) { drop_time(); }
    return e;
}

void t23_counts(twai_port_abort_arb_t *out) { *out = s_counts; }
