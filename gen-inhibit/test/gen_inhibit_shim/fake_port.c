/*
 * The tick count, from the harness's virtual clock, 1 ms a tick as the mock's
 * pdMS_TO_TICKS has it. vtrux/state_copy's reader measures its wait with it
 * (the status page, spec 11). vtrux/twai_port reads it only to shorten a wait
 * after a dropped remote frame, and port 0 keeps those (spec 3.3). The
 * driver's calls, twai_initiate_recovery()
 * among them, are the shared fake's (shared/twai_port/test/), and behaviour
 * belongs there or in shim_harness.c, not here (fake_can.c's rule).
 */
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "shim_harness.h"

TickType_t xTaskGetTickCount(void)
{
    return (TickType_t)(ft_now() / 1000);
}
