/*
 * gi_errtime_probe -- MEASUREMENT BUILD ONLY (GI_INSTRUMENT_ERRTIME, variants
 * errtime and errtimeap; errtimeap boots armed in PASSIVE, so the driver runs
 * from a cold power-on). Never flash it to the truck.
 *
 * Why (spec 7 trip 6, spec 13, VALIDATION 7; user, 2026-12-10, Q58 and Q61).
 * Trip 6 is to count error events, and an event is every error interrupt
 * within W after its first one. W is set from a bench measurement of how the
 * bus-error interrupts of one wire error are spaced. This build records that
 * timing. It changes no decision: trip logic, timing and counting are the
 * shipping build's. It is the method of the B6 probe (archive/b6-ecc,
 * a55d52c), ported to ESP-IDF v5.4.2 and to vtrux/twai_port.
 *
 * WHAT IT RECORDS, read on GET /gi_errtime (JSON, read-only, nothing on CAN):
 *   - one "isr" row per bus-error interrupt the IDF driver counts: the
 *     esp_timer time (us) in the interrupt, a sequence number, and the
 *     controller's error code capture (type, direction, segment), with TEC,
 *     REC, the status register and the decoded event bits. Ring of
 *     GI_ERRTIME_ISR_RING; the page says how many rows were overwritten;
 *   - one "starts" row per driver start (each twai_start(), from every
 *     twai_port path: arm, re-arm, restart): its time, the isr sequence number
 *     at the start, and the time of the first frame received without error
 *     after it (null until one arrives), with the isr sequence number then.
 *     Ring of GI_ERRTIME_START_RING.
 *   - one "reads" row per status read by the gen_inhibit worker whose
 *     bus_error_count moved: the worker pass at which trip 6 saw new
 *     interrupts (spec 7 reads the count once per pass), with the isr
 *     sequence number then. It shows whether one error event's interrupts
 *     span passes. Ring of GI_ERRTIME_READ_RING.
 *   - the IDF driver's own bus_error_count, so the rows can be checked
 *     against the raw count (drv.bus_error on /gen_inhibit).
 *
 * WHERE A BUS ERROR IS COUNTED (ESP-IDF v5.4.2). twai_port reads the IDF
 * driver's bus_error_count. The driver increments it once per interrupt
 * invocation whose decoded events carry TWAI_HAL_EVENT_BUS_ERR
 * (driver/twai/twai.c, twai_intr_handler_main), and the HAL raises that event
 * from the controller's bus error interrupt, BEI (hal/twai_hal_iram.c). BEI is
 * re-armed only by a read of the error code capture register (ECC), and the
 * HAL makes that read, discarding the value, inside twai_hal_get_events().
 *
 * HOW ECC IS READ WITHOUT CHANGING THE COUNT. The link wraps
 * twai_hal_get_events() (-Wl,--wrap), and the wrapper is a copy of the v5.4.2
 * function that keeps the value of the HAL's own ECC read. It also feeds
 * trip 6's error events (gen_inhibit_err_irq()), as gi_err_isr.c's wrap does
 * in every other build, so trip 6 counts as in the shipping build. The ESP32-C3 TRM's
 * TWAI chapter says the register records nothing new until a CPU read clears
 * it, and it resets to 0, so only that read sees the capture (B6 session 1,
 * 2026-10-20: a later read saw 0x00 in every row). The copy makes the same
 * register reads in the same order, and no others. It is pinned: another IDF
 * version, or an errata option whose branch it leaves out, refuses to build.
 * The link also wraps twai_start(), which calls the real one and then opens a
 * "starts" row, and twai_get_status_info(), which calls the real one and
 * writes a "reads" row.
 *
 * "FIRST FRAME RECEIVED WITHOUT ERROR" is the first interrupt after the start
 * whose events carry TWAI_HAL_EVENT_RX_BUFF_FRAME: a frame the controller
 * received whole and accepted into its FIFO. A frame the acceptance filter
 * drops raises no receive interrupt, so it does not count here.
 */
#ifndef GI_ERRTIME_PROBE_H
#define GI_ERRTIME_PROBE_H

#include "esp_err.h"
#include "esp_http_server.h"

/* One extra URI; gi_wican.c adds it to the handler count. */
#define GI_ERRTIME_URI_COUNT 1

/* Ring depths. 512 interrupt rows hold about 40 wire errors at the 10-12
 * counts each seen on the truck (spec 13): 12 KB static, and 4 KB for the
 * reads. The page copies the rings to the heap for the reply and frees them
 * after. */
#define GI_ERRTIME_ISR_RING   512
#define GI_ERRTIME_READ_RING  256
#define GI_ERRTIME_START_RING 16

esp_err_t gi_errtime_register(httpd_handle_t server);

#endif /* GI_ERRTIME_PROBE_H */
