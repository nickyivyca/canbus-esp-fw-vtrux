/*
 * vtrux/twai_port, T23, TEST ONLY: an abort in our own frame's arbitration
 * field (SPEC.md T23; user, 2026-12-30, Q199). Private to the component.
 *
 * Included by the two chips' register files, twai_port_ll_esp32c3.c and
 * twai_port_ll_esp32s3.c, after their s_abort_lock and buf_from_status().
 * With the build switch TWAI_PORT_ABORT_IN_ARBITRATION off, each ARB_ macro
 * is empty, so the register file compiles to what it was.
 *
 * WHAT IT DOES. twai_port_send_tagged() arms the wait when the driver takes a
 * frame (twai_port_ll_arb_taken()). The next abort-if-awaiting of the
 * project that reads AWAITING then waits for TS = 1, inside T8's critical
 * section, and T8's own command follows. The command is not written here: it
 * stays at its one site in each chip's file (gen-inhibit spec 12.4, "the
 * private TWAI abort is confined"), so ARB_WAIT() only changes the state on
 * which that site decides.
 *
 * T12, THE RESTART STOP, DOES NOT CHANGE. It aborts through the same site, so
 * it first calls ARB_OFF(), which disarms the wait and drops the open time.
 * Nothing can arm it again: interrupts are off, on the S3 the other core is
 * stalled, and a restart follows. Each abort is then T8's, with no wait and
 * no clock read. ARB_OFF() takes no lock, because the stalled core may hold
 * it. T17's aborts have sites of their own and never come here.
 *
 * THE CLOCK is esp_timer_get_time(), checked against ESP-IDF v5.4.2
 * (esp_timer_impl_systimer.c, IRAM_ATTR; systimer_hal.c, noflash by
 * hal/linker.lf): it reads a free-running hardware counter and takes no lock,
 * so it runs from IRAM and counts with interrupts off. FreeRTOS's tick does
 * not.
 *
 * THE COST. Interrupts are off on this core for the whole wait, so this
 * build's reply times and receive losses are not the product's.
 */
#ifndef TWAI_PORT_LL_ARB_H
#define TWAI_PORT_LL_ARB_H

#if defined(TWAI_PORT_ABORT_IN_ARBITRATION) && TWAI_PORT_ABORT_IN_ARBITRATION
#include "esp_timer.h"

#define ARB_WAIT_MAX_US 1000
#define ARB_WAIT_STEP_US 1

/* Under s_abort_lock, except in ARB_OFF(). */
static struct {
    bool armed;             /* the driver took a frame, and it has had no abort */
    bool open;              /* first_us runs: aborted, no free buffer seen yet */
    int64_t first_us;       /* the first abort of the frame */
    twai_port_abort_arb_t n;
} s_arb;

/* A free buffer was seen, TBS = 1 with TS = 0: the open time ends here. */
static IRAM_ATTR void arb_free(void)
{
    if (!s_arb.open)
    {
        return;
    }
    s_arb.open = false;
    const int64_t took = esp_timer_get_time() - s_arb.first_us;
    if (took > (int64_t)s_arb.n.free_max_us)
    {
        s_arb.n.free_max_us = (took > (int64_t)UINT32_MAX) ? UINT32_MAX : (uint32_t)took;
    }
}

/*
 * The wait, between T8's read (`seen`) and its command. Returns the state on
 * which T8 then acts: AWAITING issues the command.
 *
 * The clock is read before the status in each turn, so nothing comes between
 * the read that says TS = 1 and the command, and the time to a free buffer
 * starts a little early, never late. The 1 us step is for the host fake
 * (T10), whose clock moves at a step and not at a read, as T12's and T17's
 * steps are: a wait with no step would never end there. The arbitration field
 * takes more than 20 us at 500 kbit/s.
 */
static IRAM_ATTR twai_port_buf_t arb_wait(twai_dev_t *hw, twai_port_buf_t seen)
{
    if (seen == TWAI_PORT_BUF_EMPTY)
    {
        arb_free();
        return seen;
    }
    if (seen != TWAI_PORT_BUF_AWAITING || !s_arb.armed)
    {
        return seen;
    }
    const int64_t t0 = esp_timer_get_time();
    int64_t now = t0;
    for (;;)
    {
        seen = buf_from_status(twai_ll_get_status(hw));
        if (seen == TWAI_PORT_BUF_EMPTY)
        {
            return seen;            /* the frame is gone: nothing to abort */
        }
        if (seen == TWAI_PORT_BUF_TRANSMITTING)
        {
            s_arb.n.aborts_in_arbitration++;
            seen = TWAI_PORT_BUF_AWAITING;      /* the command follows */
            break;
        }
        if (now - t0 >= ARB_WAIT_MAX_US)
        {
            /* T8 from here: a new read, and the command only if awaiting. */
            s_arb.n.waits_ran_out++;
            seen = buf_from_status(twai_ll_get_status(hw));
            if (seen != TWAI_PORT_BUF_AWAITING)
            {
                return seen;        /* no abort yet, so it stays armed */
            }
            break;
        }
        esp_rom_delay_us(ARB_WAIT_STEP_US);
        now = esp_timer_get_time();
    }
    s_arb.armed = false;
    s_arb.open = true;
    s_arb.first_us = now;
    return seen;
}

void twai_port_ll_arb_taken(void)
{
    taskENTER_CRITICAL(&s_abort_lock);
    arb_free();
    s_arb.armed = true;
    taskEXIT_CRITICAL(&s_abort_lock);
}

void twai_port_ll_arb_gone(void)
{
    taskENTER_CRITICAL(&s_abort_lock);
    s_arb.armed = false;
    s_arb.open = false;
    taskEXIT_CRITICAL(&s_abort_lock);
}

void twai_port_abort_arb_counts(twai_port_abort_arb_t *out)
{
    taskENTER_CRITICAL(&s_abort_lock);
    *out = s_arb.n;
    taskEXIT_CRITICAL(&s_abort_lock);
}

/* R20's mark, kept by twai_port_ll_build_marks(). */
const char twai_port_abort_arb_build[] =
    "vtrux/twai_port: abort in arbitration build (TWAI_PORT_ABORT_IN_ARBITRATION)";

#define ARB_WAIT(hw, seen)  ((seen) = arb_wait((hw), (seen)))
#define ARB_STATE_READ(seen)                                                \
    do {                                                                    \
        if ((seen) == TWAI_PORT_BUF_EMPTY)                                  \
        {                                                                   \
            taskENTER_CRITICAL(&s_abort_lock);                              \
            arb_free();                                                     \
            taskEXIT_CRITICAL(&s_abort_lock);                               \
        }                                                                   \
    } while (0)
#define ARB_OFF()           do { s_arb.armed = false; s_arb.open = false; } while (0)
#define ARB_MARK()                                                          \
    __asm__ volatile("" : : "r"(twai_port_abort_arb_build) : "memory")
#else
#define ARB_WAIT(hw, seen)    do { } while (0)
#define ARB_STATE_READ(seen)  do { } while (0)
#define ARB_OFF()             do { } while (0)
#define ARB_MARK()            do { } while (0)
#endif

#endif
