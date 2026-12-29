/*
 * gi_err_isr -- spec 7 trip 6's error events, from the TWAI interrupt (user,
 * 2026-12-10, Q58, Q61 and Q64; gen-inhibit main/ for now, gen-inhibit
 * reviewer, 2026-12-10).
 *
 * Trip 6 counts error events, and the grouping uses the interrupt times, so
 * each bus-error interrupt's time has to be taken in the interrupt. The IDF
 * driver counts a bus error once per interrupt invocation whose decoded
 * events carry TWAI_HAL_EVENT_BUS_ERR (driver/twai/twai.c,
 * twai_intr_handler_main), and it decodes them with one call to
 * twai_hal_get_events(). The link wraps that call (-Wl,--wrap, main's
 * CMakeLists.txt): this calls the real function, unchanged, and hands its
 * events and the time to gen_inhibit_err_irq(). The driver's own count, and
 * so drv.bus_error on the page, is untouched.
 *
 * In the errtime builds the probe wraps the same call with its pinned copy
 * of the function, which feeds gen_inhibit_err_irq() itself, so this file's
 * wrap is left out there.
 */
#include "gen_inhibit.h"

#if !GI_INSTRUMENT_ERRTIME

#include <stdint.h>
#include "esp_timer.h"
#include "hal/twai_hal.h"
#include "sdkconfig.h"
#if GI_INSTRUMENT_BENCH
#include "gi_bench_probe.h"     /* measurement build only: the interrupt's core */
#endif

/*
 * The TWAI interrupt runs from flash in this build. Were it placed in IRAM,
 * this wrap and gen_inhibit_err_irq() would have to be too, and they are not.
 */
#if CONFIG_TWAI_ISR_IN_IRAM
#error "gi_err_isr.c runs in the TWAI interrupt from flash; CONFIG_TWAI_ISR_IN_IRAM needs it and gen_inhibit_err_irq() in IRAM"
#endif

uint32_t __real_twai_hal_get_events(twai_hal_context_t *hal_ctx);
uint32_t __wrap_twai_hal_get_events(twai_hal_context_t *hal_ctx);

uint32_t __wrap_twai_hal_get_events(twai_hal_context_t *hal_ctx)
{
    const uint32_t events = __real_twai_hal_get_events(hal_ctx);
#if GI_INSTRUMENT_BENCH
    gi_bench_twai_isr();
#endif
    if (events & (TWAI_HAL_EVENT_BUS_ERR | TWAI_HAL_EVENT_RX_BUFF_FRAME))
    {
        gen_inhibit_err_irq((events & TWAI_HAL_EVENT_RX_BUFF_FRAME) != 0,
                            (events & TWAI_HAL_EVENT_BUS_ERR) != 0,
                            esp_timer_get_time());
    }
    return events;
}

#endif /* !GI_INSTRUMENT_ERRTIME */
