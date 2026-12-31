/*
 * vtrux/twai_port, TRIAL, NEVER MERGED (gen-inhibit reviewer, 2026-12-30):
 * branch shared/twai_port/trial-empty-after-ts, from tag 2026.12.30.3.
 *
 * WHY. T8 says EMPTY on TBS = 1 alone. After an abort in our own frame's
 * arbitration field (T23), on the S3, TBS can read 1 while TS still reads 1:
 * the buffer is free and the old frame is still going out. The project then
 * loads its next frame into the buffer. This trial shows whether that load
 * makes the error frames and the frames with another frame's data.
 *
 * WHAT. When T8's state read or its abort-if-awaiting is about to say EMPTY
 * and the controller reads TBS = 1 and TS = 1, it first waits for TS = 0, at
 * most 400 us, and then says EMPTY, also when the wait ran out.
 *
 * The wait is after T8's critical section, so interrupts stay on. T12, the
 * restart stop, does not wait here: on the S3 it does not call the two public
 * functions; on the C3 it does, so there it sets s_trial_ts_off first.
 *
 * T23's three figures do not contain this wait: its time to a free buffer
 * still ends when TBS reads 1.
 *
 * Included by both chips' register files, after buf_from_status().
 */
#ifndef TWAI_PORT_LL_TRIAL_TS_H
#define TWAI_PORT_LL_TRIAL_TS_H

#include "esp_timer.h"

#define TRIAL_TS_WAIT_MAX_US  400
#define TRIAL_TS_WAIT_STEP_US 1
#define TRIAL_TS_BOTH         (TWAI_LL_STATUS_TBS | TWAI_LL_STATUS_TS)

static IRAM_ATTR void trial_wait_ts(twai_dev_t *hw)
{
    if ((twai_ll_get_status(hw) & TRIAL_TS_BOTH) != TRIAL_TS_BOTH)
    {
        return;
    }
    const int64_t t0 = esp_timer_get_time();
    do
    {
        esp_rom_delay_us(TRIAL_TS_WAIT_STEP_US);
    } while ((twai_ll_get_status(hw) & TRIAL_TS_BOTH) == TRIAL_TS_BOTH
             && esp_timer_get_time() - t0 < TRIAL_TS_WAIT_MAX_US);
}

#endif
