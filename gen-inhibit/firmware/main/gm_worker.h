/*
 * gm_worker -- what the files of the shared part on the device give each other
 * (spec 3.4). Only these files include it:
 *
 *   gen_inhibit.c     the worker: the bus, the requests, the sending, updates
 *   gi_page.c         the status page
 *   gi_inhibit_dev.c  the inhibit's requests, and the log's text for its events
 *
 * A module beside the inhibit uses gm_host.h and not this header. The names with
 * s_ were static in one file until 2026-12-31. The worker alone writes them; a
 * line says who else reads one.
 */
#ifndef GM_WORKER_H
#define GM_WORKER_H

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "can_port.h"
#include "gen_inhibit.h"
#include "gen_inhibit_core.h"
#include "gi_sched.h"
#include "gm_host.h"

/*
 * SPEC 8.1, THE WORKER STATE MACHINE (user, 2026-10-16). Written by the worker
 * only, at its update point (update_point(), the top of each pass); read by
 * other tasks for gen_inhibit_owns_bus() and the status page.
 *   IDLE      mode OFF; the driver is not ours; the worker is outside it.
 *   ARMED     a non-OFF mode; the worker installed the driver and receives.
 *   UPDATING  an OTA upload holds the bus (rows 4, 10-12).
 * The core's mode says what an ARMED worker does with a frame; this says who
 * holds the bus. They differ for one pass after the core switches itself off
 * (row 7), which is the event that brings them back together.
 */
typedef enum
{
    GI_WORKER_IDLE = 0,
    GI_WORKER_ARMED,
    GI_WORKER_UPDATING,
} gi_worker_state_t;

/* ------------------------------------------------------- the worker's state -- */

extern gi_state_t s_core;                       /* the page reads a copy */
extern gs_t s_sched;                            /* the page reads a copy */
extern TaskHandle_t s_worker;                   /* any task: the self-call test, the wake */
extern volatile gi_worker_state_t s_wstate;
extern volatile bool s_we_enabled_bus;
extern volatile bool s_release_bus;
extern uint32_t s_violations;

/* Under s_abort_lock, from any task. */
extern portMUX_TYPE s_abort_lock;
extern uint32_t s_refused_slcan;
extern uint32_t s_refused_can_send;
extern can_port_status_t s_at_install;

#if GI_INSTRUMENT_RXQ
#define RXQ_NEDGES 6
extern const uint32_t s_rxq_edges[RXQ_NEDGES];
extern uint32_t s_rxq_samples;
extern uint32_t s_rxq_max;
extern uint32_t s_rxq_ge[RXQ_NEDGES];
#else
#define RXQ_NEDGES 1
#endif

/* ------------------------------------------------ gen_inhibit.c's functions -- */

void worker_wake(void);
esp_err_t post_request(int module, uint8_t what, uint32_t value, uint32_t arg,
                       uint32_t *ticket);

/* In the worker only. */
void sched_advance(int64_t now, gi_events_t *ev);
void withdraw_pending(void);
esp_err_t port_to(gm_port_mode_t want, int mode);
void new_sender(gs_class_t timed);
void settle_bus(void);

/* --------------------------------------------- gi_inhibit_dev.c's functions -- */

/* In the worker only: the inhibit's entry in GM_APPLY, and the events' log. */
esp_err_t inh_apply(uint8_t what, uint32_t value, uint32_t arg);
void report_events(const gi_events_t *ev);

/* ------------------------------------------------------- gi_page.c's functions -- */

/* At boot, before the worker starts. */
void page_init(void);

/* In the worker, at the top of its pass: make the copy that a page waits for. */
void page_serve(void);

#endif /* GM_WORKER_H */
