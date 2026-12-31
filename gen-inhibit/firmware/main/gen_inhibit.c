/*
 * gen_inhibit -- driver shim around gen_inhibit_core.
 *
 * SPLIT (2026-09-19). The decision logic moved to gen_inhibit_core.c, which
 * has no platform dependency and is compiled by a host test harness. What is
 * left here is everything that talks to the ESP32: the worker task, the TWAI
 * driver, the bus enable/disable dance, logging, and the JSON view.
 *
 * The rule for future edits: if a change is about WHAT to decide, it belongs
 * in the core and gains host test coverage for free. If it is about HOW to
 * receive, transmit, or wait, it belongs here and is only ever proved on
 * hardware. When in doubt, put it in the core -- the core is the part that
 * three real bugs were found in by hand on the day this split was written.
 */
#include "gen_inhibit.h"
#include "gen_inhibit_core.h"
#include "gi_sched.h"
/*
 * PORT 0 IS vtrux/twai_port's, behind vtrux/can_port (spec 3.3, port step 1b,
 * user 2026-10-31). Every TWAI driver call this file used to make goes through
 * the port: the one twai_transmit (twai_port T6), the alert read (T5), the
 * status (T7), and the private abort command, which is twai_port's
 * abort-if-awaiting (T8; spec 5.2 items 4 and 9, 12.4's confinement row).
 */
#include "twai_port.h"
#include "can_port.h"
#include "board.h"           /* BOARD_CORE_CAN (shared/boards B12) */
#include "state_copy.h"      /* the status page's copy, spec 11 */
#include "esp_attr.h"
#if RESTART_GUARD_TEST
/* Restart test build only, spec 12.4: vtrux/restart_guard's test app (G5). */
#include "restart_guard_test.h"
#endif
#if GI_INSTRUMENT_BENCH
/* Measurement build only: the WiCAN Pro's bench plan. */
#include "gi_bench_probe.h"
#endif

#include <string.h>
#include <stddef.h>          /* offsetof(): the page's copy, spec 11 */
#include <stdio.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "esp_rom_sys.h"     /* esp_rom_delay_us(): the re-read's wait, spec 5.2 item 5 */
#include "esp_system.h"      /* esp_reset_reason(), spec 11 */
#include "esp_app_desc.h"    /* the image hash, spec 11 */
#include "esp_ota_ops.h"     /* the running image's state, spec 7 condition 10 */
#include "bootloader_common.h" /* the bootloader's length and hash, spec 11 */
#include "diag_build_id.h"   /* shared/diag D2: 0x7F3's build id, spec 10 */
#include "driver/twai.h"

#include "can.h"

static const char *TAG = "gen_inhibit";

/*
 * The public mode enum and the core's must agree numerically -- the shim
 * casts between them rather than translating. Asserted, not commented.
 */
_Static_assert((int)GEN_INHIBIT_OFF     == (int)GI_OFF,     "mode enum drift");
_Static_assert((int)GEN_INHIBIT_OBSERVE == (int)GI_OBSERVE, "mode enum drift");
_Static_assert((int)GEN_INHIBIT_RESPOND == (int)GI_RESPOND, "mode enum drift");
_Static_assert((int)GEN_INHIBIT_INHIBIT == (int)GI_INHIBIT, "mode enum drift");
_Static_assert((int)GEN_INHIBIT_PASSIVE == (int)GI_PASSIVE, "mode enum drift");
_Static_assert(GEN_INHIBIT_VCM_ID   == GI_VCM_ID,   "id drift");
_Static_assert(GEN_INHIBIT_PROBE_ID == GI_PROBE_ID, "id drift");

/*
 * Priority. wican-fw's can_rx_task and can_tx_task run at 5; the WiFi driver
 * task is 23. We sit above the wican tasks so their queue work cannot delay a
 * response, and below WiFi so we do not starve the stack we depend on for
 * recovery.
 */
#define GEN_INHIBIT_TASK_PRIO   18
#define GEN_INHIBIT_STACK       (1024 * 4)

/*
 * Auto-arm on boot (build-time).
 *
 *   GEN_INHIBIT_OFF     boot idle; arm manually via POST /gen_inhibit_set.
 *                       THE DEFAULT -- used for bench and truck bring-up, so the
 *                       device transmits nothing until a human arms it.
 *   GEN_INHIBIT_INHIBIT arm INHIBIT as soon as the worker starts: relay power ->
 *                       boot -> inhibiting, no human in the loop. The deployed
 *                       configuration. The Via harness powers the dongle at
 *                       truck-wake, well before any crank, so this arms in time.
 *   GEN_INHIBIT_OBSERVE / _RESPOND / _PASSIVE also valid (measurement builds).
 *
 * Safe at any setting: reactive trail transmits only in response to a received
 * 0x051, so an armed-but-idle bus produces no traffic. Override at build time
 * with -DGEN_INHIBIT_AUTOARM_MODE=... via target_compile_definitions (a plain
 * idf.py -D sets a CMake cache var, not a macro).
 */
#ifndef GEN_INHIBIT_AUTOARM_MODE
#define GEN_INHIBIT_AUTOARM_MODE        GEN_INHIBIT_OFF
#endif
#ifndef GEN_INHIBIT_AUTOARM_OFFSET_US
#define GEN_INHIBIT_AUTOARM_OFFSET_US   500
#endif

/*
 * DIAG_FW_VERSION, the hand-bumped behaviour revision that 0x7F1 B1 and 0x7F3
 * B4-B5 carried, is retired at diag schema 9 (stage (b) of the shared-code
 * port, user 2026-11-23); those bytes are reserved and sent as 0. Revs 1 to 7
 * and what each changed are in the rev table of
 * gen-inhibit/diag/wican_diag_schema.md.
 */
/*
 * THE COMMIT ENTERS THE IMAGE ONCE, in esp_app_desc.version (spec 12.3 item 3,
 * shared/tools R4): ESP-IDF's default, the `git describe` it runs at configure.
 * It is a label (shared/tools R6); 0x7F3 names the binary by its image hash.
 * These two settings would put something else in the version field.
 */
#if defined(CONFIG_APP_EXCLUDE_PROJECT_VER_VAR) && CONFIG_APP_EXCLUDE_PROJECT_VER_VAR
#error "CONFIG_APP_EXCLUDE_PROJECT_VER_VAR empties esp_app_desc.version, where the commit enters the image (shared/tools R4)"
#endif
#if defined(CONFIG_APP_PROJECT_VER_FROM_CONFIG) && CONFIG_APP_PROJECT_VER_FROM_CONFIG
#error "CONFIG_APP_PROJECT_VER_FROM_CONFIG replaces ESP-IDF's git describe in esp_app_desc.version (shared/tools R4)"
#endif

/* Receive timeout: 200 ms rather than a full second only so a disarm is
 * acted on promptly; a timeout costs nothing but a loop iteration. */
#define GEN_INHIBIT_RX_TIMEOUT_MS   200

/*
 * SPEC 5.1 ITEM 1: the software RX queue holds at least 64 frames whenever the
 * driver is installed (amended 2026-09-26 from 32, user). Port 0's setting
 * since port step 1b (gen_inhibit_port_register()); can.c's CAN_RX_QUEUE_LEN
 * until then, whose comment carried the reasoning below.
 *
 * TWAI_GENERAL_CONFIG_DEFAULT gives 5, which is ~2.2 ms of traffic at the
 * truck's measured ~2250 frames/s -- against a worst measured WiFi preemption
 * of 2.39 ms. 64 is ~27 ms at 2364 frames/s. THIS IS THE REMEDY THAT MAKES THE
 * MARGIN POSITIVE rather than smaller: WiFi/lwIP preemption blocks the WORKER
 * TASK, not the TWAI interrupt, so the ISR keeps moving frames into this queue
 * while the task is off-CPU, and the queue depth is the buffer that has to
 * cover preemption x frame rate. A deeper queue turns loss into lateness, and
 * lateness past the VCM's next 0x051 is caught by section 7 trip 7.
 *
 * WHAT IT DOES NOT FIX, and the reason spec 5.1 item 3 exists: while the flash
 * cache is disabled for a write, the ISR cannot run at all (the ISR is not in
 * IRAM, section 5), so nothing reaches this queue and only the controller's
 * hardware FIFO buffers.
 */
#define GEN_INHIBIT_RX_QUEUE_LEN    64

/* ------------------------------------------------------------------------- */

/*
 * The decision state. WRITTEN BY THE WORKER ONLY (spec 3, "The worker makes
 * every mode change", 2026-10-16): a mode change is posted to the worker and
 * applied at the top of its loop, see the mailbox below. Other tasks read it
 * for reporting, through the snapshot the status page takes. There is no
 * exception (spec 3 and 8.1, user 2026-10-16): a teardown by another caller and
 * an OTA upload are requests the worker takes like a mode change.
 */
static gi_state_t s_core;

static volatile bool s_we_enabled_bus;  /* we brought the bus up, so we may take
                                         * it down; read by gen_inhibit_owns_bus()
                                         * on other tasks */
static volatile bool s_release_bus; /* disarm asked us to hand the bus back */

static TaskHandle_t  s_worker;      /* the worker task: self-call detection, and the wake */

/* The status page's copier (spec 11): the worker serves it at the top of its
 * loop, and the page reads it (page_copy_t). NULL: it could not be made. */
static state_copy_t *s_page_copy;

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

static volatile gi_worker_state_t s_wstate;
static uint32_t     s_violations;   /* rows 9 and 13: teardowns by another caller */
static TaskHandle_t s_ota_task;     /* the task row 4 handed the bus to */

static const char *worker_state_name(gi_worker_state_t s)
{
    switch (s)
    {
    case GI_WORKER_IDLE:     return "idle";
    case GI_WORKER_ARMED:    return "armed";
    case GI_WORKER_UPDATING: return "updating";
    }
    return "?";
}

/*
 * SPEC 3, "A mode change takes effect at once" (user, 2026-10-10).
 *
 * The worker used to poll for a mode change every 50 ms in its OFF branch and
 * every 100 ms on its receive-error path. Both sleeps happen with the driver
 * already installed and already receiving into the queue, so the queue filled
 * for the rest of the sleep and the device went live answering commands the
 * VCM had already passed: about 120 frames on every re-arm from OBSERVE, and
 * 1 boot in 3 on the auto-arm path (review tracker, re-arm stale frames).
 *
 * A task notification rather than a flag or a semaphore, for one property: it
 * LATCHES. gen_inhibit_set_mode() can run before the worker ever reaches a
 * sleep -- it does on an auto-arm boot -- and the notification then sits in
 * the TCB and makes the first ulTaskNotifyTake() return at once. A condition
 * variable or a flag checked at the top of the sleep has a window where the
 * wake is lost; this has none, which is the half of the spec paragraph that
 * says the wake must survive arriving early.
 *
 * Index 0 is shared with anything else that notifies this task. Nothing does:
 * the TWAI driver hands frames over a queue, which does not touch the
 * notification value, and nothing else holds the handle. A spurious
 * notification from a future caller would shorten one sleep, which is why
 * every sleep below is still bounded and the loop still re-reads the mode.
 *
 * NOT a cure for twai_receive() blocking up to GEN_INHIBIT_RX_TIMEOUT_MS in
 * the old mode: a notification cannot interrupt that call. It does not have
 * to. The driver is up and this worker is draining it in that case, so the
 * queue is not growing, and spec 7 condition 9 holds back the go-live if it
 * is.
 */
static void worker_sleep(uint32_t ms)
{
    (void)ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(ms));
}

static void worker_wake(void)
{
    /*
     * NULL before gen_inhibit_init() runs, and that window is real:
     * config_server_start() is six lines ahead of gen_inhibit_init() in
     * app_main(), so a POST can reach gen_inhibit_set_mode() before the
     * worker exists. There is nothing to wake then -- the worker reads the
     * mode in its first iteration anyway.
     */
    if (s_worker != NULL)
    {
        xTaskNotifyGive(s_worker);
    }
}

/*
 * SPEC 3, "THE WORKER MAKES EVERY MODE CHANGE" (user, 2026-10-16).
 *
 * A mode change is a REQUEST in this one-slot mailbox. The HTTP setter and the
 * boot auto-arm post it and wake the worker; the worker takes it at the top of
 * its loop -- outside twai_receive(), between frames -- applies it
 * (apply_mode(): driver teardown and install, gs_rearm(), gi_set_mode()) and
 * leaves the result here for the poster. No other task writes the worker's
 * state.
 *
 * Why: on c6fdab5 gen_inhibit_set_mode() ran all of that in the httpd task. The
 * worker, at priority 18, wakes on the next frame, so it could run part-way
 * through gs_rearm()'s memset-and-restore or gi_set_mode()'s resets.
 *
 * THE 1 s BOUND RUNS FROM THE SETTER'S CALL. Spec 3: "The setter waits at most
 * 1 s". gen_inhibit_post_mode() fixes the deadline, call + 1 s, before it waits
 * for the slot, and the request carries it, so the wait for a free slot and the
 * wait for the worker's take share the one second (until 2026-10-16 each had
 * its own, about 2 s in all). A request posted late in the second is withdrawn
 * at the same deadline.
 *
 * THE RACE. A request still POSTED at its deadline is WITHDRAWN by its poster
 * and refused (ESP_ERR_TIMEOUT). Withdrawing and taking are each one
 * test-and-set of `state` inside s_req_lock, so exactly one of them happens to
 * any request:
 *   - the worker takes it first (POSTED -> TAKEN): the poster may no longer
 *     withdraw it and waits for DONE, however long past the second that is.
 *     apply_mode() does not block beyond can_block()'s 1 ms delay, and the
 *     worker is the highest-priority task that touches this;
 *   - the poster withdraws it first (POSTED -> IDLE): the worker finds nothing
 *     to take, now or later, so a withdrawn request is never applied.
 * And the worker never takes a request whose deadline has passed: its poster,
 * at a lower priority, may not yet have run to withdraw it, and a change not
 * taken within the second is refused, not applied late.
 *
 * ONE SLOT, AND A POSTER WAITS FOR IT TO BE FREE within its second. Two posters
 * can meet: config_server starts before gen_inhibit_init(), so a POST can
 * coincide with the boot auto-arm. A slot is freed only by its own poster
 * (reading the result, or withdrawing), so one poster's result is never
 * overwritten by the next. A poster that finds the slot busy for its whole
 * second posts nothing and is refused with ESP_ERR_NOT_FINISHED: another change
 * had not finished.
 */
typedef enum
{
    REQ_IDLE = 0,   /* free */
    REQ_POSTED,     /* waiting for the worker; its poster may still withdraw it */
    REQ_TAKEN,      /* the worker is applying it; it will finish */
    REQ_DONE,       /* applied; `result` waits for its poster */
} req_state_t;

/*
 * WHAT THE SLOT HOLDS: a mode change, the OTA handler asking for the bus (8.1
 * rows 4 and 8), force-inhibit on (`mode` 1) or off (0), forceinh build only
 * (6.5), or the hold on (`mode` 1) or off (0), every build (6.7). Each wants a
 * reply within the same 1 s; the server runs one at a time.
 */
typedef enum
{
    REQ_KIND_MODE = 0,
    REQ_KIND_OTA_BEGIN,
    REQ_KIND_FORCE,
    REQ_KIND_HOLD,
    REQ_KIND_ENGMON,    /* the engine monitor module: `mode` is its em_mode_t */
} req_kind_t;

static portMUX_TYPE s_req_lock = portMUX_INITIALIZER_UNLOCKED;
static struct
{
    req_state_t        state;
    req_kind_t         kind;
    TaskHandle_t       poster;      /* who posted it: row 4 hands the bus to it */
    uint32_t           ticket;
    gen_inhibit_mode_t mode;
    uint32_t           offset_us;
    int64_t            deadline_us; /* the poster's call + 1 s */
    esp_err_t          result;
} s_req;
static uint32_t s_req_tickets;

/*
 * THE TWO REQUESTS THAT ARE FLAGS, NOT SLOTS (spec 8.1), under s_req_lock.
 *
 * A TEARDOWN BY ANOTHER CALLER (rows 9 and 13, the backstop). Its caller tears
 * the driver down whatever it is told, so it may neither wait behind the slot
 * nor be refused for it: gen_inhibit_quiesce() bumps s_td_posted and waits for
 * the worker to serve it. `candidates` counts those posted while the bus was
 * up, which is what row 13 counts in IDLE or UPDATING; in ARMED every one
 * counts. Never withdrawn: the caller goes on regardless, so the worker must go
 * OFF whenever it gets there.
 *
 * AN OTA THAT FAILED (row 11). Every error exit of the upload handler bumps
 * s_ota_end_posted; the worker returns to IDLE. Nothing waits for it.
 *
 * The *_served counts are the worker's; posters read them under the lock.
 */
static uint32_t s_td_posted, s_td_candidates;
static uint32_t s_td_served, s_td_cand_served;
static uint32_t s_ota_end_posted, s_ota_end_served;

#define GEN_INHIBIT_MODE_WAIT_US    1000000

/* One tick between polls; never 0, which would spin a lower-priority poster. */
static void req_poll_delay(void)
{
    const TickType_t t = pdMS_TO_TICKS(1);
    vTaskDelay(t > 0 ? t : 1);
}

static esp_err_t post_request(req_kind_t kind, gen_inhibit_mode_t mode,
                              uint32_t offset_us, uint32_t *ticket);

esp_err_t gen_inhibit_post_mode(gen_inhibit_mode_t mode, uint32_t offset_us,
                                uint32_t *ticket)
{
    if (mode > GEN_INHIBIT_PASSIVE)
    {
        return ESP_ERR_INVALID_ARG;
    }
    /*
     * A probe later than the VCM's next 0x051 makes the measurement
     * meaningless. The 4000 us cap is above the shortest gap, 3.97 ms (spec 5),
     * but only 1 of 1,319,697 gaps is under 4.0 ms (spec 3, user Q111c).
     */
    if (offset_us > 4000)
    {
        return ESP_ERR_INVALID_ARG;
    }
    /* The worker would wait for itself. gen_inhibit_set_mode() handles it. */
    if (s_worker != NULL && xTaskGetCurrentTaskHandle() == s_worker)
    {
        return ESP_ERR_INVALID_STATE;
    }
    return post_request(REQ_KIND_MODE, mode, offset_us, ticket);
}

static esp_err_t post_request(req_kind_t kind, gen_inhibit_mode_t mode,
                              uint32_t offset_us, uint32_t *ticket)
{
    const int64_t deadline_us = esp_timer_get_time() + GEN_INHIBIT_MODE_WAIT_US;
    for (;;)
    {
        bool posted = false;
        bool expired = false;
        taskENTER_CRITICAL(&s_req_lock);
        if (esp_timer_get_time() >= deadline_us)
        {
            expired = true;
        }
        else if (s_req.state == REQ_IDLE)
        {
            s_req.ticket      = ++s_req_tickets;
            s_req.kind        = kind;
            s_req.poster      = xTaskGetCurrentTaskHandle();
            s_req.mode        = mode;
            s_req.offset_us   = offset_us;
            s_req.deadline_us = deadline_us;
            s_req.result      = ESP_FAIL;
            s_req.state     = REQ_POSTED;
            *ticket = s_req.ticket;
            posted = true;
        }
        taskEXIT_CRITICAL(&s_req_lock);
        if (posted)
        {
            /* SPEC 3, "A MODE CHANGE TAKES EFFECT AT ONCE": the wake. */
            worker_wake();
            return ESP_OK;
        }
        if (expired)
        {
            return ESP_ERR_NOT_FINISHED;    /* another change held the slot */
        }
        req_poll_delay();
    }
}

esp_err_t gen_inhibit_await_mode(uint32_t ticket)
{
    for (;;)
    {
        esp_err_t r = ESP_OK;
        bool finished = false;
        taskENTER_CRITICAL(&s_req_lock);
        if (s_req.ticket != ticket || s_req.state == REQ_IDLE)
        {
            r = ESP_ERR_INVALID_ARG;    /* not a request this caller holds */
            finished = true;
        }
        else if (s_req.state == REQ_DONE)
        {
            r = s_req.result;
            s_req.state = REQ_IDLE;
            finished = true;
        }
        else if (s_req.state == REQ_POSTED
                 && esp_timer_get_time() >= s_req.deadline_us)
        {
            /* WITHDRAWN: never taken, so never applied. See above. */
            s_req.state = REQ_IDLE;
            r = ESP_ERR_TIMEOUT;
            finished = true;
        }
        /* REQ_TAKEN: the worker is applying it, and it will finish. */
        taskEXIT_CRITICAL(&s_req_lock);
        if (finished)
        {
            return r;
        }
        req_poll_delay();
    }
}

/*
 * Spec 7 trip 7's "controller reported failed" form: the transmit-failed event
 * is HELD BY THE PORT until taken (twai_port T5), which is what this file's own
 * latch did until port step 1b. Carried between polls because the alert can
 * arrive before the frame leaves the controller; taken by the next inhibit
 * completion, and cleared when the next inhibit is queued.
 */

/*
 * THE COUNTERS AT THIS PROJECT'S OWN INSTALL (twai_port T7). The port's counts
 * are monotonic across reinstalls; spec 11's `drv` figures and the bus-error
 * count spec 7 trip 6 reads are per install, so they are the port's counts
 * minus these. Taken in the install hook, which runs before every install of
 * port 0 whichever path makes it (port_install_hook()).
 */
static can_port_status_t s_at_install;

/*
 * SPEC 7 TRIP 6'S ERROR EVENTS (user, 2026-12-10, Q58, Q61 and Q64). The
 * grouping and the first-good-frame gate are the core's (gi_errev_t); this
 * holds the one instance, fed from the TWAI interrupt by
 * gen_inhibit_err_irq() (gi_err_isr.c, or the errtime probe's copy of the
 * HAL's event read), and closed at each install by port_install_hook().
 * bus_snapshot() hands the core the events since that install.
 *
 * BOTH SIDES TAKE THE LOCK (spec 7 trip 6, user, 2026-12-29, Q165): the
 * interrupt and the worker exclude each other on one core and on two. On the
 * WiCAN Pro the driver is installed on the worker's core (twai_port T22), so
 * the task side's masked interrupts would be enough there too, but this does
 * not rest on where the interrupt runs. On one core the interrupt's side is a
 * nested mask, which changes nothing.
 */
static portMUX_TYPE s_errev_lock = portMUX_INITIALIZER_UNLOCKED;
static gi_errev_t   s_errev;
static uint32_t     s_errev_at_install;

void gen_inhibit_err_irq(bool rx_frame, bool bus_error, int64_t t_us)
{
    taskENTER_CRITICAL_ISR(&s_errev_lock);
    gi_errev_irq(&s_errev, rx_frame, bus_error, t_us, GI_ERR_EVENT_W_US);
    taskEXIT_CRITICAL_ISR(&s_errev_lock);
}

static uint32_t errev_since_install(void)
{
    taskENTER_CRITICAL(&s_errev_lock);
    const uint32_t n = s_errev.events - s_errev_at_install;
    taskEXIT_CRITICAL(&s_errev_lock);
    return n;
}

/*
 * SPEC 3.2, THE BUS SETTINGS ARE FIXED (user, 2026-12-08, Q39): 500 kbit/s,
 * normal mode, or listen-only in OBSERVE (spec 3, 13 item 1). Through the
 * stock setters, which only take effect while the port is off the bus, so
 * this is called with the driver down: at init and before every install in
 * apply_mode(). Nothing here reads the stored can_datarate or can_mode. Until
 * 2026-12-08 leaving OBSERVE restored a saved stored can_mode; now it
 * restores normal mode.
 */
static void gi_fixed_bus_settings(bool listen_only)
{
    can_set_bitrate(CAN_500K);
    can_set_silent(listen_only ? 1 : 0);
}

/*
 * The driver's own loss and error counters, read once per status page.
 *
 * ctr_bad tells you a frame went missing; these tell you where. rx_missed is a
 * full SOFTWARE queue (the preempt case, which queue depth fixes); rx_overrun is
 * a HARDWARE FIFO overrun, meaning the ISR did not run (the cache-stall case,
 * which queue depth does not fix). Keeping them apart is the whole point of
 * load_margin.py's two columns, and until now nothing on the device could tell
 * them apart at all.
 *
 * Once per status request, not per frame: a per-dequeue read of this same
 * structure measurably perturbed TX completion observation in the measurement
 * build.
 */
/*
 * The controller's state as a word, not the raw enum. A log read months later
 * should not need the IDF header to say whether 2 meant bus-off.
 */
/* Non-static: declared in gen_inhibit.h so shim case 26 can ask it for its
 * longest value rather than keeping a second copy of this table. */
const char *drv_state_name(can_port_state_t s)
{
    switch (s)
    {
        case CAN_PORT_STATE_STOPPED:    return "stopped";
        case CAN_PORT_STATE_RUNNING:    return "running";
        case CAN_PORT_STATE_BUS_OFF:    return "bus_off";
        case CAN_PORT_STATE_RECOVERING: return "recovering";
        default:                        return "unknown";
    }
}

/*
 * `at` is s_at_install as the page copied it: the cumulative fields are this
 * install's, the port's counts minus their values at it (twai_port T7), as the
 * driver reported them before port step 1b.
 */
static int drv_json(const can_port_status_t *info, const can_port_status_t *at,
                    bool ok, char *buf, int buflen)
{
    if (!ok)
    {
        /* Not installed is a normal state when disarmed, and is not an error. */
        return snprintf(buf, buflen, ",\"drv\":null");
    }
    /*
     * `state`, `tec` and `rec` are INSTANTANEOUS, unlike every other field in
     * this object, which is cumulative since the driver was installed. Do not
     * difference them across a run (spec 11, 2026-10-06).
     *
     * They are here because nothing else on the page can stand in for them.
     * `bus_on` now reports the controller's state as well, but only as one
     * bool, so it cannot separate bus-off from stopped or recovering -- and
     * `bus_error` counts error EVENTS without saying whether any of them moved
     * the controller towards bus-off. Bus-off keys on TEC, which rises only on
     * transmit errors, so a device merely receiving a corrupted bus and a
     * device being driven to bus-off look identical in `bus_error`.
     *
     * The conclusive run is the 2026-10-06 TEC sweep
     * (artifacts/gen-inhibit/runs/tec_busoff_sweep.json), which reached bus-off
     * and read the state directly. The 2026-10-05 tx_failed probe before it
     * read 1,012,036 bus errors in 40 s and could not say which of the two it
     * had produced.
     */
    return snprintf(buf, buflen,
                    ",\"drv\":{\"state\":\"%s\",\"tec\":%lu,\"rec\":%lu,"
                    "\"rx_missed\":%lu,\"rx_overrun\":%lu,"
                    "\"arb_lost\":%lu,\"bus_error\":%lu,\"tx_failed\":%lu,"
                    "\"msgs_to_rx\":%lu,\"msgs_to_tx\":%lu}",
                    drv_state_name(info->state),
                    (unsigned long)info->tec,
                    (unsigned long)info->rec,
                    (unsigned long)(info->rx_lost_queue_full - at->rx_lost_queue_full),
                    (unsigned long)(info->rx_lost_overrun - at->rx_lost_overrun),
                    (unsigned long)(info->arb_lost - at->arb_lost),
                    (unsigned long)(info->bus_errors - at->bus_errors),
                    (unsigned long)(info->tx_failed - at->tx_failed),
                    (unsigned long)info->rx_waiting,
                    (unsigned long)info->tx_pending);
}

/* ------------------------------------------- RX backlog instrument (opt) -- */
/*
 * MEASUREMENT-ONLY. NEVER FLASH A GI_INSTRUMENT_RXQ BUILD TO THE TRUCK.
 *
 * WHAT IT MEASURES AND WHY NOTHING ELSE HERE DOES. `response` and RESPOND's
 * probe both take their timestamp from esp_timer_get_time() AFTER
 * twai_receive() returns, in the worker. Time a frame spent waiting in the
 * driver's software queue is therefore already gone before either clock starts
 * -- and that wait is exactly what the receive queue's depth buffers, and
 * exactly what load_margin.py's WORST_PREEMPT_US is supposed to bound. On
 * 2026-09-26 that gap let a 6796 us RX-to-completion reading be attributed to
 * bus arbitration, which a 0x051 on this bus cannot suffer for more than about
 * 590 us; the reviewer caught it.
 *
 * The driver already counts what is wanted. twai_get_status_info() reports
 * msgs_to_rx, the frames still queued; read at a dequeue, the backlog that
 * moment is msgs_to_rx + 1 for the frame just taken. Divided by the arrival
 * rate it IS the worker's off-CPU time, measured rather than inferred:
 * ~423 us per slot at the 2364 frames/s truck replay.
 *
 * DEPTH IS LEFT AT THE SHIPPING 32, against the suggestion to widen it to 128
 * for headroom. Censoring is not yet in play: the 2026-09-26 arms lost nothing
 * at all (every replayed 0x051 answered, ctr_bad 0), which already bounds the
 * backlog they reached below 32 -- and the observed stall is ~16 slots' worth.
 * Measuring at the shipping depth means this build differs from the shipping
 * image in one respect only, which is worth more than headroom nothing has
 * reached. If the high-water comes back at or near the depth it IS censored,
 * frames were lost, and the 128-deep variant becomes the next run.
 *
 * COUNTS AS WELL AS THE MAXIMUM, because one extreme sample and a recurring
 * tail read identically through a maximum alone -- and the maxima from the last
 * run are already known to be unpinned.
 */
#if GI_INSTRUMENT_RXQ

static const uint32_t s_rxq_edges[] = { 2, 4, 8, 16, 32, 64 };
#define RXQ_NEDGES ((int)(sizeof(s_rxq_edges) / sizeof(s_rxq_edges[0])))

static uint32_t s_rxq_samples;
static uint32_t s_rxq_max;
static uint32_t s_rxq_ge[RXQ_NEDGES];

/*
 * Takes the backlog rather than reading it: spec 7 condition 9 needs the same
 * figure unconditionally, so the status call moved to rx_backlog_sample()
 * below and this is now only the histogram. `backlog` counts the frame just
 * dequeued, as it always did.
 */
static void rxq_note(uint32_t backlog)
{
    s_rxq_samples++;
    if (backlog > s_rxq_max)
    {
        s_rxq_max = backlog;
    }
    for (int i = 0; i < RXQ_NEDGES; i++)
    {
        if (backlog >= s_rxq_edges[i])
        {
            s_rxq_ge[i]++;
        }
    }
}

/* Reset with the other per-arm statistics, so an arm's figure is that arm's. */
static void rxq_reset(void)
{
    s_rxq_samples = 0;
    s_rxq_max = 0;
    for (int i = 0; i < RXQ_NEDGES; i++)
    {
        s_rxq_ge[i] = 0;
    }
}

/*
 * Section 11's one-snapshot rule reaches here too: these come from the worker's
 * copy, not from the live instrument counters, or a histogram could show more
 * samples than its own maximum was drawn from.
 */
static int rxq_json(uint32_t depth, uint32_t samples, uint32_t maxv,
                    const uint32_t *ge, char *buf, int buflen)
{
    int n = snprintf(buf, buflen,
                     ",\"rxq\":{\"depth\":%d,\"samples\":%lu,\"max\":%lu,\"ge\":[",
                     (int)depth,
                     (unsigned long)samples, (unsigned long)maxv);
    for (int i = 0; i < RXQ_NEDGES && n < buflen; i++)
    {
        n += snprintf(buf + n, buflen - n, "%s%lu", (i ? "," : ""),
                      (unsigned long)ge[i]);
    }
    if (n < buflen) n += snprintf(buf + n, buflen - n, "],\"ge_edges\":[");
    for (int i = 0; i < RXQ_NEDGES && n < buflen; i++)
    {
        n += snprintf(buf + n, buflen - n, "%s%lu", (i ? "," : ""),
                      (unsigned long)s_rxq_edges[i]);
    }
    if (n < buflen) n += snprintf(buf + n, buflen - n, "]}");
    return n;
}

#else
#define rxq_note(backlog)       do { (void)(backlog); } while (0)
#define rxq_reset()             do { } while (0)
#define RXQ_NEDGES              1
#define rxq_json(depth, samples, maxv, ge, buf, buflen)    (0)
#endif

/*
 * SPEC 7 CONDITION 9 (user, 2026-10-10): how many frames were STILL WAITING
 * when this worker last took one. Zero means the frame in hand was the last
 * one waiting, which is the condition for going live.
 *
 * PRODUCT STATE, NOT INSTRUMENTATION. It lives outside GI_INSTRUMENT_RXQ
 * because a build without the instrument must gate identically -- those are
 * the builds that go to the truck.
 *
 * STARTS AT 1, AND THAT IS THE WHOLE ARM-ENTRY QUESTION. Until this worker
 * has actually taken a frame in this arm there is no "frame just taken", so
 * the condition is not satisfied and the honest reading is not-drained.
 * Reporting drained instead would leave the window the condition exists to
 * close wide open: gi_set_mode() deliberately does NOT clear signal
 * freshness, so a 0x051 seen 100 ms before a re-arm is still fresh and the
 * gate could otherwise pass on the first tick after arming -- before the
 * worker had looked at the queue even once. On a live bus the cost is the one
 * frame it takes to find out, a couple of milliseconds; on a bus that has
 * gone silent the device does not go live, which is correct for other reasons
 * as well.
 */
static uint32_t s_rx_waiting = 1;

/*
 * FIRST THING AFTER THE DEQUEUE, and that is the point of it. Anything between
 * the receive and this read lets the queue drain further and understates the
 * backlog -- and reading it at the top of the loop instead, where the gate
 * runs, asks a different question entirely ("is anything waiting now"), which
 * on a 400 frame/s bus is routinely yes and stops the device ever going live.
 * Measured: 31 checks across 18 shim cases, every one of them because nothing
 * went live.
 */
static void rx_backlog_sample(void)
{
    /*
     * ONLY WHILE ARMED AND NOT YET LIVE, because that is the only state in
     * which anything reads the answer: condition 9 is checked for going live
     * and the gate is not re-run afterwards.
     *
     * THE READ IS NOT FREE, and this is measured rather than supposed. It is
     * the same twai_get_status_info() the RXQ instrument made per dequeue,
     * and that instrument is recorded as perturbing the device: tx_queued_behind
     * read 1 in both instrumented runs and 0 in every shipping run (evidence
     * doc, "The instrument perturbs the device"). On the truck the filter is
     * accept-all, so a per-dequeue read is ~2,400 of them a second on top of
     * the per-command can_msgs_to_rx() and the per-tick snapshot. Going live
     * costs a few frames' worth; staying live costs nothing.
     */
    const bool needed = gi_mode_decides(s_core.mode) && !s_core.inh.inhibit_live;

#if GI_INSTRUMENT_RXQ
    /*
     * The instrumented build still reads on every dequeue, so its histogram
     * keeps covering the whole arm rather than only the frames before going
     * live. That build is not a shipping build and is already known to
     * perturb; what matters is that it GATES identically, which is why the
     * figure below is still forced to not-drained when the shipping build
     * would not have looked.
     */
    const bool read_it = true;
#else
    const bool read_it = needed;
#endif

    can_port_status_t info;
    if (!read_it || twai_port_status(&info) != ESP_OK
        || info.state == CAN_PORT_STATE_DOWN)
    {
        /*
         * FAILS CLOSED, in both cases. An arm that has not measured has not
         * satisfied condition 9 -- the spec's words are "the frame the worker
         * has just taken was the last one waiting" -- so not-drained is the
         * honest reading, and reporting drained here would be the permissive
         * direction in the one place the device is deciding to go live.
         *
         * It also matters on the way OUT of live: this leaves 1 behind while
         * live, so if a trip or a key-on puts the device back in front of the
         * gate, it blocks until a dequeue has actually measured rather than
         * passing on a reading taken before it went live.
         */
        s_rx_waiting = 1;
        return;
    }
    rxq_note(info.rx_waiting + 1);
    s_rx_waiting = needed ? info.rx_waiting : 1u;
}

static void bus_snapshot(gi_bus_t *b)
{
    can_port_status_t st;
    memset(b, 0, sizeof(*b));
    b->bus_ours = s_we_enabled_bus;
    /*
     * can_enabled carries the CONTROLLER's state, the same meaning spec 11
     * gives `bus_on` -- this field is the 0x02 bit on 0x7F1, and the spec says
     * the bit and the status-page field mean the same thing. It is taken from
     * the status read this function already makes for the section 7 error-rate
     * trip, so the new meaning costs no additional driver call. The memset
     * above leaves it false when that read fails, which is what the driver not
     * being installed looks like from here.
     *
     * The field keeps its old name: renaming it reaches into the host runner,
     * whose owner is not settled. The name is now a misnomer -- asked.
     */
    if (twai_port_status(&st) == ESP_OK && st.state != CAN_PORT_STATE_DOWN)
    {
        b->can_enabled     = (st.state == CAN_PORT_STATE_RUNNING);
        b->err_valid       = true;
        /*
         * Trip 6's error EVENTS since this install (spec 7, Q58 and Q61), not
         * the raw count st.bus_errors, which stays the page's drv.bus_error.
         */
        b->bus_error_count = errev_since_install();    }
    /*
     * Spec 7 condition 9 (user, 2026-10-10). NOT st.msgs_to_rx from the read
     * above: that is the queue as it stands at the top of the worker loop,
     * and the condition is about the moment the last frame was taken. See
     * rx_backlog_sample(). Set outside the ESP_OK branch because it is our
     * own record either way.
     */
    b->rx_waiting = s_rx_waiting;
}

/*
 * Render the core's event list to the log. The core cannot log -- it has no
 * printf -- so this is where an event becomes a line. Keeping the rendering
 * here rather than in the core is what lets the host harness assert on the
 * event CODES instead of on formatted text.
 */
static void report_events(const gi_events_t *ev)
{
    for (int i = 0; i < ev->n; i++)
    {
        const gi_event_t *e = &ev->e[i];
        switch ((gi_event_kind_t)e->kind)
        {
        case GI_EV_MODE:
            ESP_LOGW(TAG, "mode -> %d, probe offset %lu us",
                     (int)e->a, (unsigned long)e->b);
            if (e->a == (int32_t)GI_INHIBIT)
            {
                ESP_LOGW(TAG, "INHIBIT ARMED -- transmitting real 0x%03X "
                              "(zero torque) on this bus", GI_VCM_ID);
            }
            break;
        case GI_EV_DISABLED:
            if (e->a == (int32_t)GI_DISABLE_LOW_SOC)
            {
                ESP_LOGW(TAG, "INHIBIT DISABLED (latched): SoC %ld.%02ld%% "
                              "below %lu%%",
                         (long)(e->b / 100), (long)(e->b % 100),
                         (unsigned long)(s_core.cfg.soc_min_raw / 100));
            }
            else if (e->a == (int32_t)GI_DISABLE_FAIL_COUNT)
            {
                ESP_LOGW(TAG, "INHIBIT DISABLED (latched): failed-start count "
                              "%ld, at or above %lu (0x5A0 B5)",
                         (long)e->b,
                         (unsigned long)s_core.cfg.fail_count_release);
            }
            else
            {
                ESP_LOGW(TAG, "INHIBIT DISABLED (latched): M mode engaged");
            }
            break;
        case GI_EV_SHUTDOWN_SUPPRESS:
            ESP_LOGW(TAG, "shutdown suppression %s (0x051 B0 = 0x%02X)",
                     e->a ? "ON" : "OFF", (unsigned)e->b);
            break;
        case GI_EV_INHIBIT_LIVE:
            ESP_LOGW(TAG, "INHIBIT LIVE -- interlocks passed");
            break;
        case GI_EV_ABORT:
            ESP_LOGE(TAG, "INHIBIT ABORT (latched): %s",
                     gi_abort_name((gi_abort_t)e->a));
            break;
        case GI_EV_KEY:
            ESP_LOGW(TAG, "key %s (0x%03X B0 bit4)",
                     e->a ? "ON -- transmission permitted"
                          : "OFF -- transmission gated", GI_KEY_ID);
            break;
        case GI_EV_SOC_VALID:
            if (e->a)
            {
                ESP_LOGW(TAG, "SoC valid -- contactors closed "
                              "(0x%03X bcm_mainc_stat = %ld)",
                         GI_CONTACTOR_ID, (long)e->b);
            }
            else
            {
                ESP_LOGW(TAG, "SoC no longer valid -- 0x%03lX went stale; "
                              "readings ignored until the contactors close "
                              "again", (unsigned long)e->b);
            }
            break;
        case GI_EV_KEY_CLEAR:
            ESP_LOGW(TAG, "key-on cleared latches: abort '%s', disable '%s'"
                          " -- re-entering the arm gate",
                     gi_abort_name((gi_abort_t)e->a),
                     gi_disable_name((gi_disable_t)e->b));
            break;
        case GI_EV_TX_FAIL:
            /* Counted in the core; only the inhibit case is worth a line. */
            if (e->a == (int32_t)GI_TX_INHIBIT)
            {
                ESP_LOGE(TAG, "inhibit transmit failed");
            }
            break;
        case GI_EV_RX_ERROR_DISARM:
            ESP_LOGE(TAG, "disarming after %ld receive errors", (long)e->a);
            break;
        /*
         * D9. THIS CASE WAS MISSING, and the `default` below swallowed it, so
         * -Wswitch never said a word. The kind is the whole point of
         * gi_skip_kind_t: "withdrawn" means the frame never reached the wire,
         * "may have gone out late" means it may have reached it after the VCM's
         * next command. Without a line here the device cannot tell those apart,
         * or tell either from nothing having happened -- and the reviewer's
         * mutation I9, which corrupts exactly this kind, survived because the
         * output it corrupts did not exist.
         *
         * A skip is tolerated (three within 1 s is what trips, spec 7 trip 7 as
         * amended), so it is a warning and not an error. The trip itself arrives
         * separately as GI_EV_ABORT with GI_ABORT_SKIPS.
         */
        case GI_EV_SKIP:
            ESP_LOGW(TAG, "inhibit frame skipped: %s",
                     gi_skip_name((gi_skip_kind_t)e->a));
            break;
        case GI_EV_NONE:
        default:
            break;
        }
    }
    if (ev->dropped)
    {
        ESP_LOGE(TAG, "event list overflow (%u dropped) -- GI_EVENT_MAX too small",
                 (unsigned)ev->dropped);
    }
}

/*
 * Put the core's emitted frames on the wire and feed the outcome back.
 *
 * The busy-wait for a probe's due time lives here, not in the core: spinning
 * is a platform behaviour, and a host harness replaying a capture must not do
 * it. vTaskDelay cannot express it either -- the tick is 1 ms and we are
 * aiming at sub-millisecond placement.
 */
/* ------------------------------------------------ the scheduler's device HAL -- */

/*
 * The four operations spec 5.2 item 8 names, and nothing else. Everything that
 * decides WHAT goes next and WHEN is in gi_sched.c, compiled unchanged on the host.
 */
static gs_t       s_sched;
static portMUX_TYPE s_abort_lock = portMUX_INITIALIZER_UNLOCKED;

/* Counter watermarks, so the scheduler's totals become the core's events. */
static uint32_t s_seen_inh_sent;
static uint32_t s_seen_inh_refused;
static uint32_t s_seen_probe_handed;
static uint32_t s_seen_probe_lost;
static uint32_t s_seen_skip_withdrawn;
static uint32_t s_seen_skip_late;
static uint32_t s_seen_standdown;
static bool     s_was_live;
static gi_frame_t s_last_inhibit;
static bool     s_have_last_inhibit;
static gi_frame_t s_last_probe;
static bool     s_have_last_probe;
/*
 * The instant the probe actually reached the driver, set in dev_submit().
 * Spec 12.1 defines RESPOND's figure as RX to handover, and this is the only
 * site that knows when handover happened -- see the note in sched_advance().
 */
static int64_t  s_probe_submit_us;

static bool dev_submit(void *ctx, const gi_frame_t *f)
{
    twai_message_t tx = { 0 };
    (void)ctx;
    tx.identifier = f->id;
    tx.data_length_code = f->dlc;
    memcpy(tx.data, f->data, 8);
    /*
     * THE SCHEDULER'S ONLY SEND (spec 5.2 item 1): through the port's send, the
     * one twai_transmit in the firmware (twai_port T6, 12.4's confinement row).
     * Zero timeout: the scheduler hands over only when the controller is free,
     * so a wait here would mean its own bookkeeping was wrong and blocking would
     * hide that.
     */
    const bool ok = (twai_port_send(&tx, 0) == ESP_OK);

    /*
     * THE HANDOVER INSTANT, for the probe only (spec 12.1). Read immediately
     * after the call that performs the handover, because everything between
     * sched_advance()'s single clock reading and this line -- the alert read,
     * can_msgs_to_rx(), gs_tick's buf_state round trips -- used to be omitted
     * from the reported figure. Filtered on the kind because dev_submit runs
     * for every class and an unfiltered stamp would sometimes describe an
     * inhibit or a diag page instead.
     */
    if (ok && f->kind == GI_TX_PROBE)
    {
        s_probe_submit_us = esp_timer_get_time();
    }
    return ok;
}

/*
 * The port's buffer state as the scheduler's (spec 5.2 item 8). The register
 * read, the TBS/TS decoding and the abort's critical section are twai_port's
 * T8, in its chip's file, moved there from here at port step 1b.
 *
 * UNSUPPORTED reads as TRANSMITTING, the direction in which the scheduler
 * waits and issues no abort. It is unreachable on the C3 and the S3, the two
 * chips this project builds for: twai_port has a register file for each.
 *
 * Ifs, not a switch: a switch can compile to a jump table in flash. Until port
 * step 1c this was on the restart step's path, which may run with the cache
 * off; it stays in IRAM, so the scheduler's abort runs as it did.
 */
static IRAM_ATTR gs_buf_t buf_from_port(twai_port_buf_t b)
{
    if (b == TWAI_PORT_BUF_EMPTY)    { return GS_BUF_EMPTY; }
    if (b == TWAI_PORT_BUF_AWAITING) { return GS_BUF_AWAITING; }
    return GS_BUF_TRANSMITTING;
}

static gs_buf_t dev_buf_state(void *ctx)
{
    (void)ctx;
    return buf_from_port(twai_port_buf_state());
}

/*
 * Read the state and, if AWAITING, issue the abort -- indivisibly, in one
 * critical section, in twai_port's abort-if-awaiting (T8). Why one section, and
 * why the interrupt register is never touched, is written there.
 *
 * IN IRAM, as it was while the restart step called it (spec 3, 2026-10-13), so
 * the scheduler's abort runs as it did. Since port step 1c the restart stop
 * calls the port's abort-if-awaiting itself (twai_port T12, through
 * vtrux/restart_guard), which keeps the private abort command at its one site
 * (spec 12.4's confinement row).
 */
static IRAM_ATTR gs_buf_t dev_abort_if_awaiting(void *ctx)
{
    (void)ctx;
    return buf_from_port(twai_port_abort_if_awaiting());
}

static bool dev_outstanding(void *ctx)
{
    can_port_status_t info;
    (void)ctx;
    if (twai_port_status(&info) != ESP_OK || info.state == CAN_PORT_STATE_DOWN)
    {
        /*
         * UNKNOWN MEANS YES, and so does a port that is not installed, as it did
         * when this read the driver directly and the read failed. If we cannot
         * tell, saying "outstanding" stops the scheduler handing over another
         * frame, which is the safe direction: two frames of ours in the
         * controller is the one state under which trip 7's completion test
         * means nothing.
         */
        return true;
    }
    return info.tx_pending != 0;
}

/*
 * The receive queue's count, read by gi_sched right after dev_outstanding()
 * says the inhibit has left (spec 7 trip 7, user 2026-11-23: the count is
 * taken after the completion is seen). One status read per inhibit
 * completion. 0 when the port will not say, as can_msgs_to_rx() returns: the
 * frame is then on time, as it was when the caller's count read 0.
 */
static uint32_t dev_rx_waiting(void *ctx)
{
    (void)ctx;
    return can_msgs_to_rx();
}

/*
 * The re-read past the bound's clock and busy-wait (spec 5.2 item 5, user
 * 2026-11-27; gi_sched.c reread_past_bound()). The wait is the ROM's busy
 * loop, so the worker keeps the CPU for the whole re-read, at most 1 ms a
 * pass, and only while a withdrawn inhibit is held past the bound. On the
 * host, twai_port's fake times both on its clock (twai_fake.h, "Busy waits").
 */
static int64_t dev_now_us(void *ctx)
{
    (void)ctx;
    return esp_timer_get_time();
}

static void dev_spin_us(void *ctx, uint32_t us)
{
    (void)ctx;
    esp_rom_delay_us(us);
}

static const gs_hal_t DEV_HAL = {
    .submit = dev_submit,
    .abort_if_awaiting = dev_abort_if_awaiting,
    .buf_state = dev_buf_state,
    .outstanding = dev_outstanding,
    .rx_waiting = dev_rx_waiting,
    .now_us = dev_now_us,
    .spin_us = dev_spin_us,
    .ctx = NULL,
};

/*
 * D7: THE MOMENT THE CORE STOPS BEING LIVE, EVERY INHIBIT GOES, queued or in
 * the controller (spec 5.2 item 5).
 *
 * Without this a refused inhibit stays queued for a retry, the core latches off
 * on the refusal, and the retry on the next tick succeeds -- putting an inhibit
 * frame on the wire AFTER the trip that was supposed to stop us transmitting.
 * The same shape applies to any trip landing while an inhibit sits behind an
 * abort loop. Found by the reviewing session, 2026-09-27; verified in the source
 * before fixing: a refused submit returns with the frame still in its queue.
 *
 * On the falling edge only, so a device that is simply not live does not re-run
 * the purge every tick and pile up skips it never had.
 *
 * AT THE LATCH, ON THE LATCH'S OWN PASS (spec 5.2 item 5: a release or trip
 * "that lands while an answer is queued or still in the controller withdraws
 * it"; reviewer ruling, 2026-11-27). Three callers: the end of
 * sched_advance(), for a trip the scheduler's own events make, and the worker
 * loop right after dispatch_emits() on the gi_tick() and the gi_on_frame()
 * paths. Until 2026-11-27 only the first existed, so a latch inside gi_tick()
 * was withdrawn by the next pass's sched_advance(): on a quiet bus 200 ms
 * later, after the receive timeout. The withdrawal's first read
 * (gs_withdraw_inhibits(), begin_abort()) came on that pass, and the first
 * dense re-read past the 1 ms bound 200 ms after it (the tester's W5 and W6,
 * 2026-11-27).
 *
 * Returns true once, on the falling edge, and the caller withdraws. The
 * worker's two callers read the clock only then, so a pass with no edge costs
 * no clock read.
 */
static bool live_fell(void)
{
    const bool live_now = gi_answering(&s_core);
    const bool fell = s_was_live && !live_now;
    s_was_live = live_now;
    return fell;
}

/*
 * Turn the scheduler's monotonic counters into the core's events.
 *
 * WHY COUNTERS AND NOT A CALLBACK: gi_sched is platform-free and hands out no
 * function pointers, and deltas cannot lose an event to a callback nobody
 * registered. They can lag by one tick, and a tick is every worker iteration.
 */
static void sched_advance(int64_t now, gi_events_t *ev)
{
    /*
     * Called sched_pump() until 2026-09-27 (user: the name "reads like we are
     * working with the pumps on the truck"). It is not a pump of anything -- it
     * advances the transmit scheduler one iteration and turns the counter deltas
     * that iteration produced into core events.
     *
     * `now` IS READ BY THE CALLER, ONCE, and it is the time base for gs_tick()
     * and for every event reported below EXCEPT the probe's own figure.
     *
     * THE PROBE IS THE EXCEPTION, because spec 12.1 defines its figure as RX to
     * handing the probe to the driver, and this function does real work between
     * that single clock reading and the handover: the alert read, then
     * can_msgs_to_rx() (until 2026-11-23), and gs_tick's buf_state round trips. Using `now` therefore
     * UNDER-reported the figure -- measured at ~9 us on the 2026-09-27 bench,
     * where the Kvaser's wire idle mean sat +9 us above three pre-scheduler runs
     * whose own idle means span 2.6 us, while the device's figure moved -1 us. The
     * device could not see its own pre-submit cost, which is exactly the interval
     * `now` omitted. dev_submit() now records the handover instant and the probe
     * is reported against that (user: "just do it", 2026-09-28).
     *
     * A QUEUE WAIT WAS NEVER LOST THIS WAY, before or after: a probe deferred to a
     * later iteration is reported against that later iteration, so waiting behind
     * a telemetry frame has always shown in the figure. Only the within-iteration
     * cost was missing.
     */
    /*
     * POLL THE PORT'S ALERTS FIRST, which holds a transmit failure until it is
     * taken (twai_port T5; port step 1b). Before 1b this read the driver's alerts
     * itself and kept its own latch.
     *
     * This is spec 7 trip 7's second form -- "a frame the controller reports as
     * failed still trips at once" -- and this file's ONLY route to it.
     * poll_tx_completion() used to do it; deleting that function without moving
     * this would have made the form unreachable, and nothing would have
     * complained for a long time, because IDF documents TX_FAILED as raised for
     * single-shot transmission and these frames go out with ss = 0.
     *
     * The event is taken HERE and not in the scheduler's HAL on purpose: alerts are
     * latched bits shared by every frame, which is exactly what gi_sched must not
     * have to reason about, and the shim already knows which frame it handed over.
     */
    (void)twai_port_poll_alerts();

    /*
     * NO RECEIVE COUNT HERE since 2026-11-23. This read, every iteration, was
     * taken before gs_tick() saw a completion, which is the wrong order for
     * spec 7 trip 7. gi_sched now reads the count itself, through
     * dev_rx_waiting(), right after it sees a timed frame complete.
     */
    gs_tick(&s_sched, now);

    const gs_stats_t *st = gs_stats(&s_sched);

    /*
     * SKIPS, ONE CORE CALL PER SKIP, with its kind. Derived from the counters for
     * the same reason every other event here is: the worker used to call
     * gi_on_inhibit_skip() once per DEADLINE, so the D1 purge withdrawing two
     * queued frames counted two skips in the scheduler and reported one to the
     * core, and the two numbers disagreed with nothing saying why.
     *
     * The trip verdict is read fresh on each call, so the third skip inside a
     * second is the one that carries `trip` -- which is what spec 7 trip 7 as
     * amended requires.
     */
    while (s_seen_skip_withdrawn < st->skipped_withdrawn)
    {
        s_seen_skip_withdrawn++;
        gi_on_inhibit_skip(&s_core, GI_SKIP_WITHDRAWN,
                           gs_skip_trip(&s_sched), now, ev);
    }
    while (s_seen_skip_late < st->skipped_late)
    {
        s_seen_skip_late++;
        gi_on_inhibit_skip(&s_core, GI_SKIP_MAYBE_LATE,
                           gs_skip_trip(&s_sched), now, ev);
    }

    /*
     * STAND-DOWNS, ONE CORE CALL EACH (spec 5.2 items 5 and 6, user 2026-10-16).
     * Each ends the core's wait for a frame whose completion will never be
     * reported, so diag pages keep their cadence after a release or a trip.
     *
     * Read HERE, on the next pass, and not straight after gs_withdraw_inhibits()
     * (on live_fell(), at the bottom of this function and after
     * the worker's dispatch_emits()): when a refusal trips, dispatch_emits()
     * reports the frame as queued AFTER this function returns, and that sets the
     * wait again. Reporting on the next pass ends it after that, and it still
     * comes before any new inhibit, because the core queues one only through
     * dispatch_emits(), which runs this first.
     */
    while (s_seen_standdown < st->standdown)
    {
        s_seen_standdown++;
        gi_on_inhibit_standdown(&s_core);
    }

    while (s_seen_inh_sent < st->cls[GS_CLASS_INHIBIT].sent)
    {
        s_seen_inh_sent++;
        /*
         * ok = false makes this trip 7's TX_FAILED form. The held event is taken
         * here so one failure reports once rather than condemning every later
         * frame -- the defect the shared-alert-bit comment in the old
         * poll_tx_completion() recorded.
         */
        gi_on_tx_done(&s_core, !twai_port_take_tx_failed(), now, ev);
    }
    while (s_seen_inh_refused < st->cls[GS_CLASS_INHIBIT].refused)
    {
        s_seen_inh_refused++;
        if (s_have_last_inhibit)
        {
            /* Spec 7 trip 7: the driver refused it. Trips at once. */
            gi_on_tx_result(&s_core, &s_last_inhibit, false, false, now, ev);
        }
    }

    /*
     * THE PROBE IS COUNTED WHEN IT REACHES THE DRIVER, not when it is queued.
     *
     * Spec 12.1 says the probe is counted at queueing -- and when that was written,
     * queueing WAS twai_transmit. Putting a queue in the path made those two
     * different instants, and the probe's whole purpose is to measure the delay
     * between a received 0x051 and our frame reaching the controller. Counting at
     * handover is what keeps the figure comparable with the 626 us / 1611 us record;
     * counting at queueing would have reported a latency the old numbers never
     * included and made every RESPOND sweep incomparable without saying so.
     *
     * It also leaves the tx_ok step invariant untouched -- tx_ok <= inhibit
     * completions + probes handed to the driver -- where bounding by probes
     * ACCEPTED would let tx_ok credit one that was queued and then dropped.
     */
    while (s_seen_probe_handed < st->cls[GS_CLASS_PROBE].handed)
    {
        s_seen_probe_handed++;
        if (s_have_last_probe)
        {
            /*
             * THE HANDOVER INSTANT, NOT THIS ITERATION'S ENTRY. dev_submit()
             * set it during the gs_tick() above, so it is fresh: `handed`
             * advancing is precisely the evidence that a submit happened.
             * Falls back to `now` only if no probe has ever been submitted,
             * which cannot coexist with `handed` advancing and is here so the
             * figure can never be computed against a zero clock.
             */
            const int64_t t_handover =
                (s_probe_submit_us != 0) ? s_probe_submit_us : now;
            gi_on_tx_result(&s_core, &s_last_probe, true, false,
                            t_handover, ev);
        }
    }
    /*
     * A probe the scheduler dropped or the driver refused is a lost measurement, and
     * tx_fail counted it before the switchover. It does not abort -- spec 7 is
     * explicit that a dropped probe costs a data point and not a safety property.
     */
    const uint32_t probe_lost = st->cls[GS_CLASS_PROBE].dropped
                              + st->cls[GS_CLASS_PROBE].refused;
    while (s_seen_probe_lost < probe_lost)
    {
        s_seen_probe_lost++;
        if (s_have_last_probe)
        {
            gi_on_tx_result(&s_core, &s_last_probe, false, false, now, ev);
        }
    }

    /* D7: a trip from a refusal or a failed transmit, reported above. */
    if (live_fell())
    {
        gs_withdraw_inhibits(&s_sched, now);
    }
}

static void dispatch_emits(const gi_emit_t *em, gi_events_t *ev)
{
    for (int i = 0; i < em->n; i++)
    {
        const gi_frame_t *f = &em->f[i];

        /*
         * THE PROBE'S DUE TIME IS STILL HONOURED HERE, not in the scheduler. The
         * core's contract says spinning is a platform behaviour and the host
         * harness must not do it, and gi_sched is compiled by that harness. The
         * scheduler additionally refuses to hand over a not-yet-due frame, so the
         * offset holds even if this spin is ever removed.
         */
        if (f->have_due)
        {
            /* At priority 18 this spins for at most `offset_us`. */
            while (esp_timer_get_time() < f->due_us)
            {
                /* spin */
            }
        }

        /*
         * QUEUE IT. Nothing here transmits any more: the scheduler is the one
         * transmit owner (item 1), it hands over at most one frame at a time
         * (item 3), and priority is inhibit > probe > telemetry (item 2).
         *
         * `behind` IS NOW STRUCTURALLY ZERO and is passed as false. Spec 5's
         * hazard was an inhibit queued behind something of ours still in the
         * controller; the scheduler cannot do that, which is the point of item 3.
         * tx_queued_behind staying 0 is therefore an assertion about the
         * scheduler rather than a measurement of the bus, and item 10's
         * full-replay case checks exactly that.
         */
        const gs_class_t cls = (f->kind == GI_TX_INHIBIT) ? GS_CLASS_INHIBIT
                             : (f->kind == GI_TX_PROBE)   ? GS_CLASS_PROBE
                                                          : GS_CLASS_TELEMETRY;
        const int64_t t_now = esp_timer_get_time();
        const bool queued = gs_queue_frame(&s_sched, cls, f, t_now);

        if (f->kind == GI_TX_INHIBIT)
        {
            s_last_inhibit = *f;
            s_have_last_inhibit = true;
            /*
             * Clear a stale TX_FAILED, as the old path did: poll, then drop the
             * held event. Completion is decided by msgs_to_tx and no leftover
             * alert can affect it, but the event is read for trip 7's
             * "controller reported failed" form.
             */
            (void)twai_port_poll_alerts();
            (void)twai_port_take_tx_failed();
        }

        if (f->kind == GI_TX_PROBE)
        {
            /*
             * Remembered, not reported. sched_advance() reports it when it reaches the
             * driver, so its tx_ok and its response histogram measure RX-to-driver
             * exactly as they did before the scheduler existed.
             */
            s_last_probe = *f;
            s_have_last_probe = true;
        }

        /*
         * TICK IMMEDIATELY. The scheduler is reactive, not polled: with an empty
         * buffer this hands the frame over in the same few microseconds the old
         * direct twai_transmit took. Without it the frame waited for the next worker
         * iteration, which for the RESPOND probe is the measurement itself.
         *
         * For every class, not only the probe -- giving one class its own path is how
         * a second transmit owner comes back, and item 1 allows exactly one.
         */
        sched_advance(esp_timer_get_time(), ev);

        if (f->kind == GI_TX_DIAG || f->kind == GI_TX_PROBE)
        {
            continue;   /* diag is best-effort; the probe is reported at handover */
        }
        gi_on_tx_result(&s_core, f, queued, false, t_now, ev);
    }
    if (em->dropped)
    {
        ESP_LOGE(TAG, "emit list overflow (%u dropped) -- GI_EMIT_MAX too small",
                 (unsigned)em->dropped);
    }
}

/*
 * poll_tx_completion() LIVED HERE and is gone with the switchover (spec 5.2).
 *
 * It decided completion from msgs_to_tx == 0 and carried the reasoning for why
 * that, and not TWAI_ALERT_TX_SUCCESS, is the attributable signal: alerts are
 * latched bits shared by every frame, so a diag page completing could credit an
 * inhibit that had not been sent. That reasoning did not go away -- it moved into
 * gi_sched, where `outstanding` is msgs_to_tx != 0 and the scheduler's own record
 * of what it handed over is what attributes the completion. The 2026-09-27
 * measurement then showed the same thing from the hardware side: an ABORTED frame
 * is reported identically to a transmitted one, 169 times out of 169.
 *
 * Its TWAI_ALERT_TX_FAILED read moved into sched_advance(), which is now trip 7's
 * only route to the "controller reported failed" form.
 */

/* ------------------------------------------------------------ public API -- */

void gen_inhibit_reset_stats(void)
{
    gi_reset_stats(&s_core);
}

/*
 * SPEC 3.2: A REFUSED ATTEMPT IS COUNTED, NEVER SILENTLY DROPPED (user,
 * 2026-10-12, replacing "logged"). The counters live here rather than at the
 * refusal sites because this is the file that reports them, and because the
 * sites are in upstream code that should carry as little of ours as possible.
 *
 * INSIDE THE CRITICAL SECTION, which for a counter looks like overkill and is
 * not. `x++` is read-modify-write, the refusing paths are ordinary tasks that
 * preempt each other or run on two cores, and a lost increment is exactly the
 * silently-dropped refusal the spec change exists to stop. The cost is a few
 * microseconds on a path that is already refusing an attempt.
 */
static uint32_t s_refused_slcan;
static uint32_t s_refused_can_send;

void gen_inhibit_note_refused_slcan(void)
{
    taskENTER_CRITICAL(&s_abort_lock);
    s_refused_slcan++;
    taskEXIT_CRITICAL(&s_abort_lock);
}

void gen_inhibit_note_refused_can_send(void)
{
    taskENTER_CRITICAL(&s_abort_lock);
    s_refused_can_send++;
    taskEXIT_CRITICAL(&s_abort_lock);
}

bool gen_inhibit_owns_bus(void)
{
    /*
     * The core's mode, as before, OR the worker's state (spec 8.1): ARMED for
     * the one pass after the core switches itself off with the driver still
     * ours (row 7), and UPDATING while an OTA holds the bus.
     *
     * AND THE DRIVER WE BROUGHT UP, until it is down again. The state goes IDLE
     * just before the worker takes the driver down. On one core nothing else
     * runs in between. On two, a stock task on the network core could enter the
     * driver there while the worker uninstalls it on the CAN core.
     */
    return gi_bus_wanted(&s_core) || s_wstate != GI_WORKER_IDLE || s_we_enabled_bus;
}

/*
 * Is the controller on the bus? The port's reading of the driver's state, not
 * the stock layer's bus_state: that records ON_BUS when it brings the port up
 * and nothing changes it at a bus-off, so can_is_enabled() stays true for a
 * controller that has left the bus. Unknown (the port will not say) counts as
 * not running, the direction that reinstalls rather than arms onto a dead
 * controller.
 *
 * RECOVERING is unreachable here: port 0 never recovers from bus-off (spec 7;
 * spec 3.3's settings). If it were reached, the arm's can_disable() would be
 * refused by the port (twai_port T3), which keeps the driver installed and
 * says so, and the stock layer then keeps the bus on (can_port C5); the
 * reinstall below would not run, and the arm would be refused by the
 * controller_running() check after it.
 */
static bool controller_running(void)
{
    can_port_status_t st;
    return twai_port_status(&st) == ESP_OK
           && st.state == CAN_PORT_STATE_RUNNING;
}

/*
 * SPEC 8.1 ROWS 5 AND 6, THE WAIT BEFORE A TEARDOWN (added 2026-12-08, user,
 * F5): wait up to GI_TEARDOWN_WAIT_US for a frame already on the wire to
 * complete, then tear down whether or not it did.
 *
 * Why: the teardown puts the transceiver in standby and stops the controller
 * with no wait (twai_port, tag 2026.12.06), so a disarm on the pass after an
 * 0x051 could cut the answer already on the wire, and the other nodes then
 * send an error frame (gate review F5; about 1 disarm in 25). The restart
 * path already waits up to 1 ms (twai_port T12). Here, in the worker, not in
 * shared/twai_port: the interposer does not need it there (VALIDATION 8).
 *
 * Only a frame on the wire (TS = 1) is waited for. Answers not yet started
 * were withdrawn just before, by withdraw_pending(), and anything still
 * waiting for arbitration is discarded by the teardown, as before. The read
 * changes nothing in the controller, so the scheduler's accounting is
 * untouched. UNSUPPORTED reads as transmitting (buf_from_port()), the
 * direction that waits; it is unreachable here (buf_from_port()). Polled in steps of
 * 2 us, as T12 does, against esp_timer, so a pass that loses the CPU still
 * ends at the bound.
 */
#define GI_TEARDOWN_WAIT_US  1000
#define GI_TEARDOWN_STEP_US  2

static void wait_frame_on_wire(void)
{
    if (!can_is_enabled())
    {
        return;                 /* no controller up, nothing on the wire */
    }
    const int64_t t0 = esp_timer_get_time();
    while (buf_from_port(twai_port_buf_state()) == GS_BUF_TRANSMITTING
           && esp_timer_get_time() - t0 < GI_TEARDOWN_WAIT_US)
    {
        esp_rom_delay_us(GI_TEARDOWN_STEP_US);
    }
}

/*
 * THE WORKER'S TEARDOWN: the wait above, then the ordinary can_disable(). Every
 * place the worker takes port 0 down calls this (8.1 rows 5, 6 and 7, and the
 * re-arm reinstalls), never can_disable() alone.
 *
 * Always inlined, so the ELF's can_disable call sites stay in apply_mode() and
 * gen_inhibit_task(), the callers spec 3.2's bus-state row names
 * (test/build_checks/build_output.py BUS_STATE_CALLERS). A call through a
 * helper of its own would add a caller the row does not list.
 */
static inline __attribute__((always_inline)) void worker_teardown(void)
{
    wait_frame_on_wire();
    can_disable();
}

/*
 * WITHDRAW THE PENDING ANSWERS (spec 8.1 rows 5, 6, 7 and 9, the exit action of
 * ARMED; 5.2 item 5): every inhibit still queued or in the controller is given
 * up as a stand-down. The item 4 loop finishes removing one already in the
 * controller on later passes, or the next arm counts it (5.2 item 6).
 */
static void withdraw_pending(void)
{
    const int64_t now = esp_timer_get_time();
    gi_events_t ev = { 0 };
    gs_withdraw_inhibits(&s_sched, now);
    sched_advance(now, &ev);
    report_events(&ev);
}

/*
 * APPLY A MODE CHANGE. THE WORKER'S OWN CODE (spec 3, "The worker makes every
 * mode change"): reached only from take_request() at the update point (spec
 * 8.1), or from gen_inhibit_set_mode() when the worker itself calls it. The
 * arguments were validated when the request was posted. Until 2026-10-16 this
 * was the body of gen_inhibit_set_mode() and ran in the caller's task.
 *
 * In order: the driver teardown and install, the scheduler re-arm, the core's
 * mode. can_disable() from here quiesces nothing: gen_inhibit_quiesce() sees
 * the worker calling and returns at once, and the worker is outside the driver.
 */
static esp_err_t apply_mode(gen_inhibit_mode_t mode, uint32_t offset_us)
{
    /*
     * COLLECT WHAT THE OLD ARM HAS ALREADY FINISHED, before anything is torn
     * down or re-armed. This runs at the top of the worker loop, where the
     * scheduler has not yet looked at the controller since the last frame or
     * timeout, so a frame that completed in the meantime is still `held`.
     * gs_rearm() would carry it into the new arm as carried_in and time it there
     * as an on-time completion with no tx_ok behind it. E1 case 33 read
     * ontime 29978 against tx_ok 29977 that way, the extra one being the
     * previous case's last frame.
     */
    {
        gi_events_t ev = { 0 };
        sched_advance(esp_timer_get_time(), &ev);
        report_events(&ev);
    }
    /*
     * SPEC 8.1 ROWS 5 AND 6, THE EXIT ACTION: an armed worker leaving its mode
     * withdraws the answers it still has pending, as stand-downs (5.2 item 5).
     */
    if (s_wstate == GI_WORKER_ARMED)
    {
        withdraw_pending();
    }

    /*
     * Bring the bus up ourselves. can_init() only records the bitrate -- it is
     * can_enable() that installs the TWAI driver, calls twai_start() and drops
     * the transceiver's STBY line. In the stock firmware that happens when a
     * client opens the SLCAN socket, so on an idle WiCAN the driver is *not*
     * installed and twai_receive() returns ESP_ERR_INVALID_STATE immediately.
     *
     * Arming without this wedged the device: the worker spun on that error at
     * priority 18, starving httpd (5) and can_tx_task (5). The AP stayed up
     * and TCP still accepted, because lwIP also runs at 18 and round-robins
     * with us -- so the device looked alive and answered nothing. Recovery
     * needed a power cycle, on a board with no serial console.
     */
    if (mode != GEN_INHIBIT_OFF)
    {
        /*
         * SPEC 7, "A BUS-OFF ENDS THE DEVICE'S PART UNTIL A RE-ARM OR A
         * REBOOT" (user, 2026-10-14): the re-arm half. A controller that is
         * installed but not running -- bus-off, recovering or stopped -- is
         * taken down here, and the block below installs it again, so every arm
         * puts the controller back on the bus.
         *
         * Before 2026-10-14 an arm into INHIBIT, RESPOND or PASSIVE skipped
         * the install whenever can_is_enabled() was true, which it stays
         * through a bus-off, so the arm replied 200 with the controller still
         * off the bus and the gate waiting for 0x051 indefinitely. Only a move
         * into or out of OBSERVE, or mode 0 first, reinstalled it.
         *
         * The check is HERE and not in can_is_enabled(), whose callers read it
         * as "the stock layer brought port 0 up"; and folding it in would not
         * reinstall anyway, because the enable returns at once while bus_state is
         * ON_BUS. The teardown is the ordinary can_disable(), which quiesces
         * the worker first. In BUS_OFF its twai_stop() is refused
         * (INVALID_STATE) and ignored, and twai_driver_uninstall() is allowed.
         *
         * Not recovery: nothing here calls twai_initiate_recovery(), and nothing
         * happens without an arm. A bus-off still ends the device's part until
         * someone arms it or it reboots.
         */
        if (can_is_enabled() && !controller_running())
        {
            ESP_LOGW(TAG, "arming mode %d: controller not running, "
                          "reinstalling the driver (spec 7)", (int)mode);
            worker_teardown();
        }

        /*
         * Spec 3 and 13 item 1: OBSERVE must perturb nothing, and that is a
         * property of the CONTROLLER, not of the application. In
         * TWAI_MODE_NORMAL the peripheral ACKs every frame it receives and can
         * emit error frames, so an "application-silent" OBSERVE is still an
         * active node on a live VCM-to-GENE bus. Force TWAI_MODE_LISTEN_ONLY
         * instead of relying on can_mode being configured to silent.
         *
         * can_set_silent() only takes effect while OFF_BUS, so a controller
         * already up in the wrong mode has to be torn down first. can_disable()
         * quiesces this worker itself, so that is safe from here.
         *
         * The diag frames of section 10 cannot go out in OBSERVE --
         * twai_transmit fails in listen-only -- which is the documented cost
         * of a genuinely passive tap.
         *
         * Leaving OBSERVE restores NORMAL mode (spec 3, 3.2; user,
         * 2026-12-08, Q39). Until then it restored the stored can_mode, so a
         * stored "silent" made every other mode a listen-only device; the
         * bus settings are fixed now, so any listen-only driver is torn down
         * for a mode other than OBSERVE.
         */
        const bool want_listen_only = (mode == GEN_INHIBIT_OBSERVE);

        if (want_listen_only && can_is_enabled() && !can_is_silent())
        {
            ESP_LOGW(TAG, "OBSERVE: re-opening bus listen-only");
            worker_teardown();
        }
        else if (!want_listen_only && can_is_silent() && can_is_enabled())
        {
            /* Leaving OBSERVE for a mode that must transmit. */
            ESP_LOGW(TAG, "leaving listen-only for mode %d", (int)mode);
            worker_teardown();
        }

        /*
         * SPEC 5.1 ITEM 2: the controller keeps accept-all while we own the bus,
         * and this is where that is made true.
         *
         * The install forces accept-all when gen_inhibit_owns_bus() (port 0's
         * install hook), and since 2026-12-29 that is true at every install
         * below. It is not enough: an already-up driver is not reinstalled by
         * the block below at all, so a narrowed filter would simply survive
         * arming. (Until 2026-12-29 the hook did nothing on a first arm
         * either, because the bus was ours only after the install. Found by
         * review 2026-09-26.)
         *
         * Clearing it at the source covers both. The acceptance filter is a
         * property of the install, so a live driver has to come down for the
         * change to reach the hardware -- and can_set_filter()/can_set_mask()
         * refuse while ON_BUS, which is why the teardown comes first. Neither
         * writes flash; they touch can_cfg in RAM only, so this is not a spec
         * 5.1 item 3 concern.
         *
         * Latent today -- slcan.c holds the only callers and its dispatch is
         * not linked in this build -- so this is about the guarantee not
         * resting on that, which is exactly what item 2 asks for.
         */
        if (can_filter_narrowed())
        {
            ESP_LOGW(TAG, "clearing narrowed acceptance filter before arming "
                          "mode %d (spec 5.1 item 2)", (int)mode);
            if (can_is_enabled())
            {
                worker_teardown();
            }
            can_set_filter(0);
            can_set_mask(0xFFFFFFFF);
        }

        if (!can_is_enabled())
        {
            /*
             * Spec 3.2: every install is at the fixed settings, set again here
             * with the driver down, so nothing stored since boot, and no stock
             * setter, decides the timing or the mode of this install.
             */
            gi_fixed_bus_settings(want_listen_only);
            /*
             * SPEC 3.3, AN INSTALL FAILURE REFUSES (user, 2026-10-31): the
             * reporting form of the stock enable, not can_enable(), which
             * restarts on a failure (can_port C3). Any failed step -- the pins,
             * the install, the start or the alerts -- refuses the arm or the
             * mode change with the reason (8.1 rows 2 and 5) and leaves the bus
             * down until the next enable. Until 1b the install and the start
             * restarted the device through can.c's ESP_ERROR_CHECK, and only
             * the alerts refused.
             *
             * ESP_ERR_INVALID_STATE whatever the port returned, as the alerts
             * refusal was: the handler words every other code as the bus not
             * coming up, but reads INVALID_ARG, which the install can return,
             * as a bad offset.
             *
             * OURS FROM BEFORE THE CALL, not from after it: the call itself
             * lets the stock tasks through (can_stock.c's can_unblock(), whose
             * timer wakes them 10 ms later), and on two cores they run beside
             * this one. The mode and the worker's state say "owned" only
             * further down. A bring-up that failed left no driver, so then the
             * bus is not ours.
             */
            s_we_enabled_bus = true;
            const esp_err_t up = can_port_stock_enable();
            if (up != ESP_OK)
            {
                s_we_enabled_bus = false;
                ESP_LOGE(TAG, "cannot arm: port 0 would not come up, step %d: "
                              "%s (spec 3.3)",
                         (int)twai_port_last_step(), esp_err_to_name(up));
                return ESP_ERR_INVALID_STATE;
            }
        }
        /*
         * Belt and braces, and it must hold whatever happened above: if the
         * filter is still narrowed the bus is not ours to use, because every
         * gate and trip in section 7 reads IDs the filter may have dropped and
         * a dropped ID fails silently -- a device that never goes live, or one
         * that trips stale.
         */
        if (can_filter_narrowed())
        {
            ESP_LOGE(TAG, "cannot arm: acceptance filter still narrowed");
            return ESP_ERR_INVALID_STATE;
        }
        if (!can_is_enabled())
        {
            ESP_LOGE(TAG, "cannot arm: CAN bus would not come up");
            return ESP_ERR_INVALID_STATE;
        }
        /*
         * And the controller itself, which can_is_enabled() does not report:
         * an arm that could not bring it back onto the bus replies with an
         * error, never 200 (spec 7, user, 2026-10-14).
         */
        if (!controller_running())
        {
            ESP_LOGE(TAG, "cannot arm: controller not running after install");
            return ESP_ERR_INVALID_STATE;
        }
        /* Spec 7 trip 7 (review C1) needs the TX alerts on: the port enables them
         * at every install (twai_port T4, T5), or the install fails (3.3). */
        /*
         * Refuse to arm OBSERVE unless the flag that selects g_config_silent
         * is actually set. Note what this does and does not prove: the TWAI
         * API exposes no read-back of the controller's mode, so this confirms
         * the input to twai_driver_install() rather than interrogating the
         * peripheral. What makes it sound is that the driver is (re)installed
         * above, in this function, immediately after the flag is written --
         * so the flag and the installed config cannot disagree. A stale
         * already-up driver, which is exactly the case item 1 is about, is
         * torn down rather than trusted.
         */
        if (want_listen_only && !can_is_silent())
        {
            ESP_LOGE(TAG, "cannot arm OBSERVE: not in listen-only");
            return ESP_ERR_INVALID_STATE;
        }
    }

    gi_events_t ev = { 0 };
    rxq_reset();
    /*
     * Back to not-drained for the new arm: this arm has taken no frames, and
     * last arm's reading says nothing about this one. See s_rx_waiting.
     */
    s_rx_waiting = 1;
    /*
     * A fresh scheduler for every mode change. Its counters are per-arm like every
     * other figure on the status page, and a stale `held` flag from a previous arm
     * would stop the first frame of this one going out.
     *
     * D8: gs_rearm(), NOT gs_init(). The counters and the queues are per-arm; what
     * the CONTROLLER is holding is not, and a diag page may still be awaiting
     * arbitration in it. A scheduler that forgot that would hand over the next frame
     * and twai_transmit would queue it behind the old one in the driver's FIFO --
     * the priority inversion item 3 exists to prevent, with the old frame's
     * departure credited to the new one.
     */
    /*
     * RESPOND times its probe; every other mode times its inhibit frame (spec
     * 11, user 2026-10-12). Passed per arm because the mode is what decides
     * it -- see gs_t's timed_class for why this is not a setter.
     */
    gs_rearm(&s_sched, &DEV_HAL,
             (mode == GEN_INHIBIT_RESPOND) ? GS_CLASS_PROBE
                                           : GS_CLASS_INHIBIT);
    s_seen_inh_sent = 0;
    s_seen_inh_refused = 0;
    s_seen_probe_handed = 0;
    s_seen_probe_lost = 0;
    s_seen_skip_withdrawn = 0;
    s_seen_skip_late = 0;
    /*
     * PAST ANY STAND-DOWN THE RE-ARM ITSELF BOOKED (spec 5.2 item 6, "A re-arm
     * while a withdrawal is still running"). That answer belonged to the old
     * arm, and gi_set_mode() below ends the core's wait for it anyway, so
     * reporting it would only end a wait the new arm has not started.
     */
    s_seen_standdown = gs_stats(&s_sched)->standdown;
    s_was_live = false;
    s_have_last_inhibit = false;
    s_have_last_probe = false;
    gi_set_mode(&s_core, (gi_mode_t)mode, offset_us, esp_timer_get_time(), &ev);
    report_events(&ev);

    /*
     * Releasing the bus is done in the worker's OFF branch, from a point where
     * it is provably not inside the driver -- the next thing the worker does
     * after this returns.
     */
    if (mode == GEN_INHIBIT_OFF && s_we_enabled_bus)
    {
        s_release_bus = true;
    }
    return ESP_OK;
}

/* A mode request, by state (spec 8.1 rows 1-3, 5, 6 and 12). */
static esp_err_t apply_mode_request(gen_inhibit_mode_t mode, uint32_t offset_us)
{
    if (s_wstate == GI_WORKER_UPDATING)
    {
        return ESP_ERR_NOT_ALLOWED;                     /* row 12 */
    }
    if (mode == GEN_INHIBIT_OBSERVE && gi_module_armed(&s_core))
    {
        return ESP_ERR_NOT_SUPPORTED;                   /* engine monitor M8.4 */
    }
    if ((s_wstate == GI_WORKER_IDLE || (gi_module_armed(&s_core) && s_core.mode == GI_OFF))
        && mode == GEN_INHIBIT_OFF)
    {
        return ESP_OK;                                  /* row 3 */
    }
    const esp_err_t r = apply_mode(mode, offset_us);   /* rows 1, 2, 5, 6 */
    /* A reinstall that failed took the bus from an armed module too. */
    if (gi_module_armed(&s_core) && !can_is_enabled())
    {
        gi_module_bus_lost(&s_core);
    }
    /*
     * Where that left us. A refused arm from IDLE (row 2), and a refused re-arm
     * after its teardown (row 5, gen_inhibit_quiesce()'s worker branch), leave
     * the core OFF. That is IDLE, where the driver is not ours: one the refused
     * arm brought up is given back by the OFF branch.
     */
    s_wstate = gi_bus_wanted(&s_core) ? GI_WORKER_ARMED : GI_WORKER_IDLE;
    if (s_wstate == GI_WORKER_IDLE && s_we_enabled_bus)
    {
        s_release_bus = true;
    }
    return r;
}

/*
 * The OTA handler asks for the bus (spec 8.1 rows 4 and 8, 9.3). Taken at the
 * update point, so in IDLE the worker is outside the driver by construction
 * and the handler may tear it down once this returns.
 */
static esp_err_t apply_ota_begin(TaskHandle_t poster)
{
    if (s_wstate != GI_WORKER_IDLE)
    {
        return ESP_ERR_INVALID_STATE;   /* row 8: armed, refused, nothing touched */
    }
    s_ota_task = poster;
    s_wstate = GI_WORKER_UPDATING;      /* row 4 */
    ESP_LOGW(TAG, "firmware update: the bus is the OTA handler's (spec 8.1 row 4)");
    return ESP_OK;
}

/*
 * SPEC 6.7, THE HOLD, in the worker at its update point (spec 3). RAM only: no
 * flash write. Logged, because the hold changes what the device does for the
 * rest of the key cycle and nothing on the wire but 0x7F8 shows it.
 */
static esp_err_t apply_hold(bool on)
{
    (void)gi_set_hold(&s_core, on);
    ESP_LOGW(TAG, "hold %s (spec 6.7): 0x5A0 B5 at %lu or more %s",
             on ? "ON" : "OFF", (unsigned long)s_core.cfg.fail_count_release,
             on ? "does not release" : "releases again");
    return ESP_OK;
}

/*
 * The worker's half of the slot: take a posted request and apply it. Called
 * from the update point only, where the worker is outside the driver and
 * between frames (spec 3, 8.1).
 */
static void take_request(void)
{
    req_kind_t kind = REQ_KIND_MODE;
    TaskHandle_t poster = NULL;
    gen_inhibit_mode_t mode = GEN_INHIBIT_OFF;
    uint32_t offset_us = 0;
    bool took = false;

    taskENTER_CRITICAL(&s_req_lock);
    /* Past its deadline it is its poster's to withdraw, never ours to apply. */
    if (s_req.state == REQ_POSTED && esp_timer_get_time() < s_req.deadline_us)
    {
        s_req.state = REQ_TAKEN;
        kind = s_req.kind;
        poster = s_req.poster;
        mode = s_req.mode;
        offset_us = s_req.offset_us;
        took = true;
    }
    taskEXIT_CRITICAL(&s_req_lock);
    if (!took)
    {
        return;
    }

    const esp_err_t r = (GI_FORCE_INHIBIT && kind == REQ_KIND_FORCE) ? gi_set_force_inhibit(&s_core, mode)
                      : (GI_ENGINE_MONITOR && kind == REQ_KIND_ENGMON) ? gen_inhibit_apply_engmon((int)mode)
                      : (kind == REQ_KIND_HOLD) ? apply_hold(mode != GEN_INHIBIT_OFF)
                      : (kind == REQ_KIND_OTA_BEGIN) ? apply_ota_begin(poster)
                      : apply_mode_request(mode, offset_us);

    taskENTER_CRITICAL(&s_req_lock);
    s_req.result = r;
    s_req.state = REQ_DONE;
    taskEXIT_CRITICAL(&s_req_lock);
}

/*
 * A TEARDOWN BY ANOTHER CALLER (spec 8.1 rows 9 and 13, the backstop). Every
 * one posted so far is served at once.
 */
static void serve_teardown(void)
{
    taskENTER_CRITICAL(&s_req_lock);
    const uint32_t posted = s_td_posted;
    const uint32_t cand = s_td_candidates;
    taskEXIT_CRITICAL(&s_req_lock);
    const uint32_t n = posted - s_td_served;
    const uint32_t c = cand - s_td_cand_served;
    if (n == 0)
    {
        return;
    }

    if (s_wstate == GI_WORKER_ARMED)
    {
        /*
         * Row 9. Spec 8 and 11: a mode OFF nobody asked for. Record it and log
         * it, because in OFF the device goes silent on the wire and looks
         * identical to one that was disarmed on purpose.
         */
        withdraw_pending();
        ESP_LOGW(TAG, "forced quiesce: another task is tearing the bus down "
                      "(spec 8.1 row 9)");
        s_core.self_off = GI_SELF_OFF_QUIESCE;
        s_core.mode = GI_OFF;
        gi_module_bus_lost(&s_core);
        s_we_enabled_bus = false;   /* the caller owns the teardown now, not us */
        s_release_bus = false;
        s_violations += n;
        s_wstate = GI_WORKER_IDLE;
    }
    else if (c > 0)
    {
        /* Row 13: nothing is forced; the bus was up and not the OTA handler's. */
        ESP_LOGW(TAG, "bus torn down by a caller spec 3.2 disables "
                      "(spec 8.1 row 13)");
        s_violations += c;
    }

    taskENTER_CRITICAL(&s_req_lock);
    s_td_served = posted;
    s_td_cand_served = cand;
    taskEXIT_CRITICAL(&s_req_lock);
}

/* AN OTA THAT FAILED (spec 8.1 row 11). */
static void serve_ota_end(void)
{
    taskENTER_CRITICAL(&s_req_lock);
    const uint32_t posted = s_ota_end_posted;
    taskEXIT_CRITICAL(&s_req_lock);
    if (posted == s_ota_end_served)
    {
        return;
    }
    s_ota_end_served = posted;
    if (s_wstate == GI_WORKER_UPDATING)
    {
        s_wstate = GI_WORKER_IDLE;
        s_ota_task = NULL;
        ESP_LOGW(TAG, "firmware update failed: back to IDLE (spec 8.1 row 11)");
    }
}

/* THE CORE SWITCHED ITSELF OFF (spec 8.1 row 7: receive errors, section 7). */
static void serve_self_off(void)
{
    if (s_wstate != GI_WORKER_ARMED || gi_bus_wanted(&s_core))
    {
        return;
    }
    withdraw_pending();
    ESP_LOGW(TAG, "switched itself off: %s (spec 8.1 row 7)",
             gi_self_off_name(s_core.self_off));
    if (s_we_enabled_bus)
    {
        s_release_bus = true;   /* the OFF branch, next */
    }
    s_wstate = GI_WORKER_IDLE;
}

/*
 * THE UPDATE POINT (spec 8.1): the top of each worker pass, and nowhere else.
 * Pending events are taken in the spec's order -- a teardown by another
 * caller, an OTA starting or ending, a mode request, the core switching itself
 * off -- each seeing the state the one before it left. The OTA start shares the
 * slot with a mode request, so at most one of those two is pending.
 */
/*
 * SPEC 7 CONDITION 10, THE BOOT'S FLASH WRITES ARE DONE (user, 2026-12-08,
 * Q43; 5.1 item 3). Two writes may come at boot after an arm, before the
 * device goes live, and the gate waits for both:
 *
 *  - THE HEALTH GATE'S MARK-VALID OR ROLLBACK (9.1). Done once the running
 *    image is not pending verify. Read with esp_ota_get_state_partition(),
 *    every GI_IMAGE_POLL_US until it is settled, which it then stays for the
 *    rest of the boot. A read that fails, or an image with no OTA state (one
 *    loaded over USB), counts as settled: only PENDING_VERIFY waits.
 *
 *  - THE RADIO CALIBRATION STORE. ESP-IDF v5.4.2 (esp_phy, phy_init.c,
 *    esp_phy_load_cal_and_init()) stores it to NVS at the first PHY enable of
 *    a boot, inside esp_wifi_start(), and only when NVS holds no valid
 *    calibration for this chip's MAC and the PHY library's format, or the
 *    partial calibration fails its check (CONFIG_ESP_PHY_CALIBRATION_AND_
 *    DATA_STORAGE=y). Later enables in the same boot do not calibrate again.
 *    esp_wifi_start() runs in wifi_network_init(), from vtrux/wican's
 *    wican_start(), after gen_inhibit_init(); main.c calls
 *    gen_inhibit_radio_started() once wican_start() has returned, and from
 *    then on no store is still to come.
 *
 * Worked out here, at the update point, in the worker, which is the only
 * writer of s_core; s_radio_started is the one value another task sets.
 */
#define GI_IMAGE_POLL_US  50000

static volatile bool s_radio_started;
static bool          s_image_settled;       /* worker only */
static bool          s_image_polled;        /* worker only */
static int64_t       s_image_polled_at;     /* worker only */

void gen_inhibit_radio_started(void)
{
    s_radio_started = true;
}

static void track_boot_writes(void)
{
    if (!s_image_settled)
    {
        const int64_t now = esp_timer_get_time();
        if (!s_image_polled || now - s_image_polled_at >= GI_IMAGE_POLL_US)
        {
            s_image_polled = true;
            s_image_polled_at = now;
            esp_ota_img_states_t state = ESP_OTA_IMG_UNDEFINED;
            const esp_partition_t *running = esp_ota_get_running_partition();
            if (running == NULL
                || esp_ota_get_state_partition(running, &state) != ESP_OK
                || state != ESP_OTA_IMG_PENDING_VERIFY)
            {
                s_image_settled = true;
            }
        }
    }
    s_core.boot_writes_pending = !(s_image_settled && s_radio_started);
}

static void update_point(void)
{
    track_boot_writes();
    serve_teardown();
    serve_ota_end();
    take_request();
    serve_self_off();
}

esp_err_t gen_inhibit_ota_begin(void)
{
    if (s_worker == NULL)
    {
        return ESP_OK;      /* nothing to hand over */
    }
    if (xTaskGetCurrentTaskHandle() == s_worker)
    {
        return ESP_ERR_INVALID_STATE;
    }
    uint32_t ticket = 0;
    const esp_err_t perr = post_request(REQ_KIND_OTA_BEGIN, GEN_INHIBIT_OFF, 0,
                                        &ticket);
    if (perr != ESP_OK)
    {
        return perr;
    }
    return gen_inhibit_await_mode(ticket);
}

void gen_inhibit_ota_failed(void)
{
    if (s_worker == NULL)
    {
        return;
    }
    taskENTER_CRITICAL(&s_req_lock);
    s_ota_end_posted++;
    taskEXIT_CRITICAL(&s_req_lock);
    worker_wake();
}

esp_err_t gen_inhibit_set_mode(gen_inhibit_mode_t mode, uint32_t offset_us)
{
    /*
     * The worker itself applies directly: posting would have it wait for its
     * own loop. Nothing in the worker calls this today; the guard keeps a
     * future caller from deadlocking it.
     */
    if (s_worker != NULL && xTaskGetCurrentTaskHandle() == s_worker)
    {
        if (mode > GEN_INHIBIT_PASSIVE || offset_us > 4000)
        {
            return ESP_ERR_INVALID_ARG;
        }
        return apply_mode(mode, offset_us);
    }
    uint32_t ticket = 0;
    const esp_err_t perr = gen_inhibit_post_mode(mode, offset_us, &ticket);
    if (perr != ESP_OK)
    {
        return perr;
    }
    return gen_inhibit_await_mode(ticket);
}

void gen_inhibit_quiesce(void)
{
    /*
     * Two cases:
     *
     *   - Called from the worker itself (its own release path calls
     *     can_disable): it is already at its safe top-of-loop point, so just
     *     make sure it will not re-enter the driver, and return. Blocking here
     *     would deadlock -- the worker is the thing that serves the quiesce.
     *
     *   - Called from any other task: post a teardown (see s_td_posted) and
     *     block until the worker has served it at its update point, which is
     *     outside twai_receive() by construction (spec 8.1 rows 9 and 13).
     *     Bounded by the receive timeout; 1 s from the call.
     */
    if (s_worker == NULL)
    {
        return;
    }
    const TaskHandle_t me = xTaskGetCurrentTaskHandle();
    if (me == s_worker)
    {
        s_core.mode = GI_OFF;
        return;
    }
    /*
     * THE OTA HANDLER'S OWN TEARDOWN, which row 4 handed it: the worker is in
     * UPDATING and outside the driver, and nothing is counted (row 13). Only
     * that task, and only while UPDATING -- which only that task can end.
     */
    if (s_wstate == GI_WORKER_UPDATING && me == s_ota_task)
    {
        return;
    }

    /*
     * "The bus was up" (row 13): can.c's own state. A bus never enabled since
     * boot reads END_BUS, which is not up (spec 8.1 row 13, finding F3).
     */
    const bool bus_up = can_is_enabled();
    const int64_t deadline_us = esp_timer_get_time() + GEN_INHIBIT_MODE_WAIT_US;
    taskENTER_CRITICAL(&s_req_lock);
    const uint32_t mine = ++s_td_posted;
    if (bus_up)
    {
        s_td_candidates++;
    }
    taskEXIT_CRITICAL(&s_req_lock);
    worker_wake();

    for (;;)
    {
        taskENTER_CRITICAL(&s_req_lock);
        const bool served = (int32_t)(s_td_served - mine) >= 0;
        taskEXIT_CRITICAL(&s_req_lock);
        if (served)
        {
            return;
        }
        if (esp_timer_get_time() >= deadline_us)
        {
            /* Left posted: the worker goes OFF when it reaches the top. */
            ESP_LOGE(TAG, "quiesce timed out; worker did not confirm parked");
            return;
        }
        req_poll_delay();
    }
}

/* -------------------------------------------------------------- port 0 -- */

/*
 * THE PRE-TEARDOWN HOOK (spec 8, the quiesce backstop; twai_port T2 and T3,
 * can_port C5): every teardown of port 0, the stock can_disable()'s included,
 * runs gen_inhibit_quiesce() first, which can.c's can_disable() called inline
 * until port step 1b.
 */
static void port_pre_teardown(void *ctx)
{
    (void)ctx;
    gen_inhibit_quiesce();
}

/*
 * THE INSTALL HOOK (twai_port T2), run before every install of port 0, with
 * the filter that install will use.
 *
 * SPEC 5.1 ITEM 2: accept-all while the inhibitor owns the bus, forced here,
 * which can.c did inline. It is not the primary guarantee: apply_mode() clears
 * a narrowed filter before the bus comes up and refuses to arm if it is still
 * narrowed. This covers the same installs a second time: the bus is ours from
 * before each of them, a first arm's too (2026-12-29).
 *
 * THE COUNTERS AT THIS INSTALL (s_at_install), for the per-install figures.
 *
 * And, in the restart test build, the far end of spec 3's "until the driver is
 * installed again".
 */
static void port_install_hook(void *ctx, twai_port_filter_t *f)
{
    (void)ctx;
    if (gen_inhibit_owns_bus()
        && (f->acceptance_code != 0 || f->acceptance_mask != 0xFFFFFFFF))
    {
        ESP_LOGE(TAG, "acceptance filter is narrowed (code 0x%08lX mask 0x%08lX) "
                      "while the inhibitor owns the bus -- forcing accept-all "
                      "per spec 5.1 item 2",
                 (unsigned long)f->acceptance_code,
                 (unsigned long)f->acceptance_mask);
        f->acceptance_code = 0;
        f->acceptance_mask = 0xFFFFFFFF;
    }

    can_port_status_t now;
    if (twai_port_status(&now) == ESP_OK)
    {
        taskENTER_CRITICAL(&s_abort_lock);
        s_at_install = now;
        taskEXIT_CRITICAL(&s_abort_lock);
    }

    /*
     * SPEC 7 TRIP 6, "after each driver start" (Q58, Q61): the start that
     * follows this install closes the first-good-frame gate. Here, before the
     * install, because port 0 has no other start: its recovery is
     * TWAI_PORT_RECOVERY_NEVER (gen_inhibit_port_register()), so twai_port
     * never restarts the driver without a new install. No interrupt can come
     * between this and the start: the driver is not installed yet.
     */
    taskENTER_CRITICAL(&s_errev_lock);
    gi_errev_start(&s_errev);
    s_errev_at_install = s_errev.events;
    taskEXIT_CRITICAL(&s_errev_lock);

#if RESTART_GUARD_TEST
    restart_guard_test_pre_install();
#endif
#if GI_INSTRUMENT_BENCH
    gi_bench_pre_install();
#endif
}

/*
 * PORT 0 AS SPEC 3.3 SETS IT UP (port step 1b, user, 2026-10-31): the board's
 * port 0; 500 kbit/s, and listen-only from the install for OBSERVE or normal
 * mode otherwise, both fixed (3.2, user 2026-12-08, Q39) and set through the
 * stock calls (can_set_bitrate(), can_set_silent(); gi_fixed_bus_settings()), which
 * replace the timing and mode below at every can_enable(); accept-all, forced
 * by the install hook while owned (5.1 item 2); an RX queue of 64 (5.1 item
 * 1); the TX queue of 5 that can.c's TWAI_GENERAL_CONFIG_DEFAULT gave; no
 * bus-off recovery (7); an install failure reported, not a restart, so that
 * apply_mode() can refuse with the reason (user, 2026-10-31; the stock
 * can_enable() still restarts, can_port C3); the quiesce as the pre-teardown
 * hook (8). Remote frames are kept and sends are not single-shot,
 * as before.
 *
 * Registered as port 0's backend with can_port, and gen_inhibit_owns_bus() and
 * the refusal count as its owner hook (can_port C4), which can.c's can_send()
 * called directly.
 *
 * THE DRIVER IS INSTALLED ON THE CAN CORE ONLY (twai_port T22, shared/boards
 * B12): the worker's. On a chip with one core there is no check.
 *
 * THE STOCK RECEIVE IS REFUSED WHILE WE OWN THE BUS (spec 3: the stock
 * receive task stands down rather than racing for frames). That task asks
 * gen_inhibit_owns_bus() before it calls can_receive(), but then waits inside
 * the call for the bus to be enabled, so an arm wakes it past its own check.
 * On one core it finds the queue empty, because the worker runs first. On two
 * it runs beside the worker and could take a frame from it, a 0x051 too. So
 * the backend's receive, which only the stock code calls (the worker calls
 * twai_port_receive() itself), asks again here.
 */
static esp_err_t stock_receive(void *ctx, twai_message_t *out, TickType_t wait)
{
    if (gen_inhibit_owns_bus())
    {
        return ESP_ERR_INVALID_STATE;
    }
    return twai_port_ops.receive(ctx, out, wait);
}

void gen_inhibit_port_register(void)
{
    static can_port_ops_t ops;      /* can_port keeps the pointer */
    twai_port_config_t c;
    twai_port_config_defaults(&c);
    c.board_port      = 0;
    c.mode            = CAN_PORT_MODE_NORMAL;
    c.rx_queue_len    = GEN_INHIBIT_RX_QUEUE_LEN;
    c.tx_queue_len    = 5;
    /* NEVER is also what lets port_install_hook() close trip 6's
     * first-good-frame gate for every driver start (spec 7). A recovery that
     * restarts the driver would need a start hook of its own. */
    c.recovery        = TWAI_PORT_RECOVERY_NEVER;
    c.drop_rtr        = false;
    c.single_shot     = false;
    c.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    c.pre_teardown    = port_pre_teardown;
    c.install_hook    = port_install_hook;
    c.hook_ctx        = NULL;
    c.install_core    = BOARD_CORE_CAN;
    ESP_ERROR_CHECK(twai_port_setup(&c));
    ops = twai_port_ops;
    ops.receive = stock_receive;
    ESP_ERROR_CHECK(can_port_register(0, &ops, NULL));
    can_port_register_owner(gen_inhibit_owns_bus,
                            gen_inhibit_note_refused_can_send);
}

/* ---------------------------------------------------------------- worker -- */

static void gen_inhibit_task(void *arg)
{
    twai_message_t rx;

    /*
     * s_worker is set by gen_inhibit_init()'s create call, NOT here.
     * Spec 3's wake needs a handle that exists before this task's first
     * instruction, because gen_inhibit_init() arms an auto-arm build
     * immediately after creating it and the wake must not be lost.
     */
    ESP_LOGI(TAG, "worker started (prio %d)", GEN_INHIBIT_TASK_PRIO);

    while (1)
    {
        /*
         * SPEC 3: A POSTED MODE CHANGE IS APPLIED HERE, AND ONLY HERE -- at the
         * top of the loop, outside twai_receive() and between frames. Every
         * path through the loop comes back to this point: after a frame, after
         * a receive timeout (up to GEN_INHIBIT_RX_TIMEOUT_MS on a quiet bus,
         * which a wake cannot cut short), and out of either sleep, which the
         * poster's wake ends. Spec 8.1: this is the update point, where every
         * pending request is taken, in the table's order.
         */
#if GI_INSTRUMENT_BENCH
        gi_bench_worker_pass();
#endif
        update_point();

        /*
         * SPEC 11, THE STATUS PAGE'S COPY, if a page waits for one: here, where
         * the state is between two frames. It never waits. In every mode, so
         * before the OFF branch below, whose sleep the page's wake ends. In a
         * receive on a quiet bus the page waits for the timeout (200 ms).
         */
        if (s_page_copy != NULL)
        {
            (void)state_copy_serve(s_page_copy);
        }

        /* Not gi_bus_wanted(): in this form the Pro's images without the module
         * keep their code hash. */
        if (s_core.mode == GI_OFF && !gi_module_armed(&s_core))
        {
            gi_notify_off(&s_core);
            /*
             * Safe teardown point: we are not inside twai_receive() here, so
             * uninstalling the driver cannot pull the floor out from under a
             * blocked call.
             */
            if (s_release_bus)
            {
                s_release_bus = false;
                worker_teardown();      /* spec 8.1 rows 6 and 7 */
                s_we_enabled_bus = false;   /* after it: gen_inhibit_owns_bus() */
                /*
                 * Back to the fixed normal-mode settings now that the driver
                 * is down -- can_set_silent() is a no-op while ON_BUS, so this
                 * has to happen after can_disable() and not before it (spec
                 * 3.2; the next install sets them again anyway).
                 */
                gi_fixed_bus_settings(false);
                ESP_LOGW(TAG, "bus released");
            }
            worker_sleep(50);
            continue;
        }

        /*
         * The periodic half: diag heartbeat and the spec 7 interlocks. Runs
         * BEFORE the blocking receive so both still fire on a quiet bus --
         * which is precisely the case the bus-loss and 0x471 trips exist for.
         * A trip that only ran on frame arrival could not detect the absence
         * of frames.
         */
        {
            gi_bus_t bus;
            gi_emit_t em = { 0 };
            gi_events_t ev = { 0 };
            /*
             * Drive the scheduler FIRST, so gi_tick() sees an accurate
             * outstanding-frame flag: it withholds the diag page while one is in
             * flight, and a stale flag would withhold it for nothing. This is also
             * where a completion or a refusal becomes a core event.
             */
            sched_advance(esp_timer_get_time(), &ev);
            bus_snapshot(&bus);
            gi_tick(&s_core, esp_timer_get_time(), &bus, &em, &ev);
            dispatch_emits(&em, &ev);
            /*
             * A trip gi_tick() latched is withdrawn on this pass, not after the
             * receive below (spec 5.2 item 5; live_fell()).
             */
            if (live_fell())
            {
                gs_withdraw_inhibits(&s_sched, esp_timer_get_time());
            }
            report_events(&ev);
        }

        /*
         * Blocking receive: the TWAI ISR wakes us directly, so this costs the
         * ISR-to-task latency rather than wican-fw's 1 ms poll interval. That
         * difference is the whole reason this component exists.
         *
         * WAS THE NEXT FRAME ALREADY WAITING? (spec 7 trip 7, user 2026-11-23.)
         * Read immediately before the receive, and only while a timed frame
         * (the inhibit, or RESPOND's probe, spec 11) is in flight with its
         * completion not yet seen (gs_timed_in_flight()). That is the only
         * time the answer changes a verdict. Waiting means this receive will
         * not block: the frame it returns arrived while the worker was busy,
         * and if it is the VCM's next 0x051 a completion first seen after it
         * cannot be placed before it -- gs_rx_dequeued() below (path (ii)).
         * Zero means the receive blocks and wakes on the frame's arrival, so
         * a completion seen then preceded it, up to the ISR-to-task latency.
         *
         * Not read while the verdict waits for counted frames: the completion
         * is seen, and the counted frames decide it (path (i)).
         *
         * Not free: it is the twai_get_status_info() that rx_backlog_sample()
         * avoids per dequeue. Gated, it is about one read per answer, beside
         * gi_sched's count at the completion. Left open: a frame arriving
         * between this read and the receive call.
         */
        const uint32_t rx_waiting =
            gs_timed_in_flight(&s_sched) ? can_msgs_to_rx() : 0;
        esp_err_t rx_err = twai_port_receive(&rx, pdMS_TO_TICKS(GEN_INHIBIT_RX_TIMEOUT_MS));
        if (rx_err != ESP_OK)
        {
            /*
             * ESP_ERR_TIMEOUT is ordinary: it just means a quiet moment on the
             * bus, and the call already blocked for it. Anything else returns
             * *immediately* -- ESP_ERR_INVALID_STATE when the driver is not
             * installed -- so retrying without a delay is a busy-wait at
             * priority 18 that starves every lower-priority task, httpd
             * included. Always yield on the error path.
             */
            if (rx_err == ESP_ERR_TIMEOUT)
            {
                continue;
            }

            gi_events_t ev = { 0 };
            if (s_core.rx_errors == 0)
            {
                ESP_LOGE(TAG, "twai_receive failed: %s", esp_err_to_name(rx_err));
            }
            gi_on_rx_error(&s_core, esp_timer_get_time(), &ev);
            report_events(&ev);
            /*
             * Interruptible for spec 3, and this path is the one that
             * MEASURED worst. A re-arm from OBSERVE tears the driver down and
             * reinstalls it in normal mode from the caller's task, so this
             * worker's twai_receive() returns ESP_ERR_INVALID_STATE and lands
             * here -- then slept 100 ms while the new driver was already
             * filling the queue. That is the 120 frames the spec 3 paragraph
             * cites, and a wake that only covered the OFF branch would not
             * have touched it.
             *
             * Still a yield in every other case: the notification is
             * consumed, so at most one iteration per mode change skips the
             * delay, and the busy-wait at priority 18 that this delay exists
             * to prevent cannot come back.
             */
            worker_sleep(100);
            continue;
        }
        /*
         * FIRST THING AFTER THE DEQUEUE. Anything between the receive and this
         * read lets the queue drain further and understates the backlog.
         */
        rx_backlog_sample();
        gi_on_rx_ok(&s_core);

        {
            gi_emit_t em = { 0 };
            gi_events_t ev = { 0 };

            const int64_t t_rx = esp_timer_get_time();

            /*
             * Collect a completion before anything judges the frame. One that
             * landed while we were blocked inside twai_receive() has to be
             * credited first, or a frame that finished in good time is scored
             * against the deadline below.
             *
             * FIRST, TELL THE SCHEDULER WHICH FRAME LEFT THE QUEUE (spec 7
             * trip 7, user 2026-11-23). If an inhibit's verdict waits for the
             * frames counted at its completion, this is one of them: the
             * VCM's next 0x051 makes it a late skip, and the last other frame
             * credits it on time, with frames waiting (path (i)). If the
             * completion is not yet seen, the receive did not block and this
             * is the VCM's next 0x051, the completion may have come after it:
             * "seen only after the VCM's next 0x051 had been dequeued" is a
             * late skip (path (ii); B4's l3s at
             * gen-inhibit-bench_20261123T171226_4b15 had one late frame booked
             * on time here). In both late cases this sched_advance() and the
             * deadline's own check do not credit it; gs_command_received()
             * ends the hold.
             */
            gs_rx_dequeued(&s_sched, rx.identifier == GI_VCM_ID, rx_waiting);
            sched_advance(t_rx, &ev);

            /*
             * THE DEADLINE (spec 5.2 item 5), and it runs BEFORE gi_on_frame()
             * queues the answer to this command. That ordering is not a comment:
             * gs_command_received() sets a token which gs_queue_frame() consumes,
             * so getting it wrong increments `order_violations` instead of failing
             * silently, and E1 asserts that counter stays 0.
             *
             * No receive count is passed: gi_sched reads it itself, after a
             * timed frame's completion is seen (gs_hal_t.rx_waiting, spec 7
             * trip 7 as changed 2026-11-23).
             */
            if (rx.identifier == GI_VCM_ID)
            {
                /*
                 * The verdict is not reported here. sched_advance() derives one core
                 * call per skip from the per-kind counters, so a deadline that
                 * withdraws TWO queued frames reports two -- which reporting from
                 * this return value could not do, and did not.
                 */
                (void)gs_command_received(&s_sched, t_rx);
                sched_advance(t_rx, &ev);
            }

            /*
             * SPEC 11's `decide` (user, 2026-12-12, Q68): receipt to the end
             * of gi_on_frame()'s decision. Only the clock read sits before
             * dispatch_emits(), and only for a 0x051 in a deciding mode: the
             * histogram is updated after the answer is queued, so the
             * measurement adds as little as it can to the answer's timing
             * (12.3, layer A). gi_on_decided() decides what is recorded;
             * `timed` only spares the clock read where nothing is.
             */
            const gi_mode_t decide_mode = s_core.mode;
            gi_on_frame(&s_core, rx.identifier, rx.data_length_code, rx.data,
                        t_rx, &em, &ev);
            const bool timed = (rx.identifier == GI_VCM_ID)
                               && gi_mode_decides(decide_mode);
            const int64_t t_decided = timed ? esp_timer_get_time() : t_rx;
            dispatch_emits(&em, &ev);
            gi_on_decided(&s_core, rx.identifier, decide_mode, t_rx, t_decided);
            /* The same for a release or a trip gi_on_frame() latched. */
            if (live_fell())
            {
                gs_withdraw_inhibits(&s_sched, esp_timer_get_time());
            }
            report_events(&ev);
        }
    }
}

/* ------------------------------------------------------------------ JSON -- */

/*
 * Keep an append offset inside its buffer.
 *
 * snprintf returns the length it WOULD have written, so a truncated append
 * leaves `n` past the end. Then `buflen - n` is negative, converts to an
 * enormous size_t at the next call, and that call writes past the buffer --
 * and a caller that sends `n` bytes reads past it as well. Clamping after
 * every append makes `buf + n` a valid pointer and `buflen - n` non-negative
 * throughout, so an overlong page truncates instead of corrupting memory.
 *
 * Found by review 2026-09-26, latent: the page was ~1220 bytes of 1400, so the
 * NEXT field added would have been the one to do damage.
 */
static int gi_clamp(int n, int buflen)
{
    if (n < 0)      { return 0; }
    if (n > buflen) { return buflen; }
    return n;
}

/*
 * SPEC 11, "THE PAGE NAMES THE BINARY IT RUNS" (user, 2026-10-14): the ELF
 * SHA-256 from the running image's app descriptor, all 32 bytes as 64 lowercase
 * hex characters. esptool writes it into the descriptor when it makes the image,
 * so the image file carries the same value and the two can be compared.
 *
 * NOT esp_app_get_elf_sha256(). It copies app_elf_sha256_str, which holds only
 * CONFIG_APP_RETRIEVE_LEN_ELF_SHA characters (16 in this sdkconfig): a prefix
 * kept for the panic handler, not the hash. The spec asks for the hash.
 *
 * Read through a volatile pointer, as ESP-IDF's own conversion does
 * (esp_app_format/esp_app_desc.c, esp_app_format_init_elf_sha256()): the
 * descriptor is a const object whose initializer is a placeholder that esptool
 * overwrites in the image, so a compiler that can see the initializer may fold
 * the read to the placeholder. This file cannot see it today; the guard costs
 * 32 loads.
 *
 * Outside the page's snapshot, and it need not be in it: it is a property of
 * the image, the same at every reading, not a reading.
 */
#define GI_ELF_SHA256_HEX_LEN 64

static void elf_sha256_hex(char out[GI_ELF_SHA256_HEX_LEN + 1])
{
    static const char hex[] = "0123456789abcdef";
    const volatile uint8_t *b = esp_app_get_description()->app_elf_sha256;

    for (int i = 0; i < GI_ELF_SHA256_HEX_LEN / 2; i++)
    {
        const uint8_t v = b[i];
        out[2 * i]     = hex[v >> 4];
        out[2 * i + 1] = hex[v & 0x0F];
    }
    out[GI_ELF_SHA256_HEX_LEN] = '\0';
}

/*
 * SPEC 11, "THE PAGE NAMES THE BOOTLOADER" (user, 2026-12-12, Q74): the
 * SHA-256 of the bootloader image stored at 0x0, over the length that the
 * image's header gives, as 64 lowercase hex characters. The bench compares it
 * with the board's bootloader.bin and with the bytes read at 0x0 over USB
 * (12.4, "the page names the bootloader"). On the truck it shows which
 * bootloader runs without a USB cable (9.1).
 *
 * THE LENGTH. esp_image_get_metadata() walks the header and its segments as
 * the bootloader's loader does and gives image_len: the header, the segments,
 * the padding and checksum byte, and the 32-byte SHA-256 that esptool appends.
 * That is the file's length, so the hash is the file's hash. The walk stays
 * inside the bootloader's region, 0x0 up to the partition table
 * (ESP_BOOTLOADER_SIZE).
 *
 * ONCE, AT THE FIRST PAGE REQUEST, NOT ON THE BOOT PATH (spec 11). It reads
 * the image from flash (19,088 bytes for wican_v3's) and hashes it, in the
 * httpd task, before the page's clock reading and snapshot, so neither waits
 * on it. The bytes at 0x0 do not change while the image runs: an OTA load
 * never writes them (shared/boards B10). The outcome latches, a failure
 * included: a header that does not parse, or a read that fails, gives null on
 * every page of this boot, never a hash of some other length.
 *
 * Layer C (spec 12.3): ESP-IDF's image and flash code, in the httpd task.
 * Nothing here is on the CAN path. These statics are safe for the reason the
 * snapshot's are (one httpd instance, one request at a time; see below).
 */
#define GI_BOOT_SHA256_HEX_LEN 64

static bool s_boot_sha_read;    /* the one attempt has been made */
static bool s_boot_sha_ok;      /* and it gave s_boot_sha */
static char s_boot_sha[GI_BOOT_SHA256_HEX_LEN + 1];

static void boot_sha256_once(void)
{
    static const char hex[] = "0123456789abcdef";

    if (s_boot_sha_read)
    {
        return;
    }
    s_boot_sha_read = true;

    const esp_partition_pos_t region = {
        .offset = ESP_BOOTLOADER_OFFSET,
        .size   = ESP_BOOTLOADER_SIZE,
    };
    esp_image_metadata_t md;
    uint8_t sha[GI_BOOT_SHA256_HEX_LEN / 2];

    if (esp_image_get_metadata(&region, &md) != ESP_OK
        || md.image_len == 0 || md.image_len > region.size)
    {
        return;
    }
    /* PART_TYPE_DATA: the plain SHA-256 of [offset, offset + len). With
     * PART_TYPE_APP it would return the appended digest instead, which is a
     * hash of the image less its last 32 bytes, not the file's hash. */
    if (bootloader_common_get_sha256_of_partition(region.offset, md.image_len,
                                                  PART_TYPE_DATA, sha) != ESP_OK)
    {
        return;
    }
    for (int i = 0; i < GI_BOOT_SHA256_HEX_LEN / 2; i++)
    {
        s_boot_sha[2 * i]     = hex[sha[i] >> 4];
        s_boot_sha[2 * i + 1] = hex[sha[i] & 0x0F];
    }
    s_boot_sha[GI_BOOT_SHA256_HEX_LEN] = '\0';
    s_boot_sha_ok = true;
}

static int hist_json(const gi_hist_t *h, const char *name, char *buf, int buflen)
{
    int n = snprintf(buf, buflen,
                     "\"%s\":{\"count\":%lu,\"min_us\":%lu,\"max_us\":%lu,\"mean_us\":%lu,\"buckets\":[",
                     name, (unsigned long)h->count,
                     (unsigned long)(h->count ? h->min_us : 0),
                     (unsigned long)h->max_us,
                     (unsigned long)(h->count ? (uint32_t)(h->sum_us / h->count) : 0));
    n = gi_clamp(n, buflen);
    for (int i = 0; i < GI_NBUCKETS; i++)
    {
        n = gi_clamp(n + snprintf(buf + n, buflen - n, "%s%lu",
                                  (i ? "," : ""),
                                  (unsigned long)h->buckets[i]), buflen);
    }
    n = gi_clamp(n + snprintf(buf + n, buflen - n, "]}"), buflen);
    return n;
}

/*
 * SPEC SECTION 11: THE PAGE IS BUILT FROM A COPY THAT THE WORKER MAKES
 * (2026-09-29; the worker's own copy, user, 2026-12-29, Q165).
 *
 * The page is built in the web server's task. It asks for a copy through
 * shared/state_copy, which wakes the worker. The worker makes it at the top of
 * its loop, between two frames (state_copy_serve() in gen_inhibit_task()),
 * where its state is consistent, and never waits for the page. So nothing on
 * the page is read from the live state, on one core or on two. Until
 * 2026-12-29 the page copied the state itself, in a critical section, which
 * kept the worker out only on a chip with one core.
 *
 * EVERYTHING THE PAGE SAYS ABOUT THE WORKER OR THE BUS IS IN THE COPY, the
 * driver's status too: the worker reads it in page_fill(), so it is the same
 * instant as the rest, and no other task reads the driver.
 *
 * `core` IS THE LAST MEMBER, and the copy stops at trip 6's ring, gi_state_t's
 * own last member (gen_inhibit_core.h): 200 slots, 1600 bytes the page never
 * shows. The page's trip 6 fields are `err`, a view taken in the same copy.
 * The assert keeps the ring last: a member added after it would be left out
 * of the copy without a word.
 */
typedef struct
{
    int64_t           t_now;            /* the copy's time: every age is from it */
    uint32_t          refused_slcan;    /* spec 3.2's refusals */
    uint32_t          refused_can_send;
    gi_worker_state_t wstate;           /* spec 8.1 */
    uint32_t          violations;
    bool              we_enabled_bus;
    bool              drv_ok;           /* `drv` is of an installed driver */
    can_port_status_t drv;
    can_port_status_t drv_at;           /* the counters at this install */
    gi_err_view_t     err;
    gs_t              sched;
#if GI_INSTRUMENT_RXQ
    uint32_t          rxq_samples;
    uint32_t          rxq_max;
    uint32_t          rxq_ge[RXQ_NEDGES];
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
    twai_port_abort_arb_t arb;          /* twai_port T23, the abortarb builds only */
#endif
    gi_state_t        core;             /* LAST; without its ring err_at[] */
} page_copy_t;

#define GI_PAGE_CORE_BYTES offsetof(gi_state_t, ic.err_at)
#define GI_PAGE_COPY_BYTES (offsetof(page_copy_t, core) + GI_PAGE_CORE_BYTES)
_Static_assert(offsetof(gi_state_t, ic.err_at) + sizeof(((gi_state_t *)0)->ic.err_at)
               == sizeof(gi_state_t),
               "err_at must be gi_state_t's last member: the page's copy stops there");

/* Spec 11: the page answers without the copy after this. */
#define GI_PAGE_WAIT_MS 1000

/*
 * The page's own copy, read from the worker's. File-scope and not a local: it
 * is over a kilobyte, and the httpd task's stack is not the place for it.
 *
 * SAFE AS A STATIC ONLY BECAUSE EXACTLY ONE httpd INSTANCE SERVES ONE REQUEST
 * AT A TIME (user, 2026-10-12). The callers are URI handlers, and one server
 * task runs its handlers in turn, so two pages are never built at once. That
 * is a property of how the server is started, not of this file. A second
 * server instance would let a second request overwrite this while the first
 * is still formatting from it, and its page would mix two readings. The fix
 * then is storage per request. The handlers' own `static char
 * out[GI_STATUS_PAGE_CAP]` buffers rest on the same assumption.
 */
static page_copy_t s_page;

/* The worker's part (state_copy S4): in its task, between two frames. Spec 11:
 * at most 50 us when nothing interrupts it. */
static void page_fill(void *ctx, void *dst, size_t size)
{
    page_copy_t *p = dst;
    (void)ctx;
    (void)size;

    p->t_now = esp_timer_get_time();
    memcpy(&p->core, &s_core, GI_PAGE_CORE_BYTES);
    gi_err_view(&s_core, p->t_now, &p->err);
    p->sched          = s_sched;
    p->wstate         = s_wstate;
    p->violations     = s_violations;
    p->we_enabled_bus = s_we_enabled_bus;
#if GI_INSTRUMENT_RXQ
    p->rxq_samples = s_rxq_samples;
    p->rxq_max     = s_rxq_max;
    memcpy(p->rxq_ge, s_rxq_ge, sizeof(p->rxq_ge));
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
    twai_port_abort_arb_counts(&p->arb);
#endif
    /* The two that other tasks write, each a counter by itself. */
    taskENTER_CRITICAL(&s_abort_lock);
    p->refused_slcan    = s_refused_slcan;
    p->refused_can_send = s_refused_can_send;
    p->drv_at           = s_at_install;
    taskEXIT_CRITICAL(&s_abort_lock);
    p->drv_ok = (twai_port_status(&p->drv) == ESP_OK
                 && p->drv.state != CAN_PORT_STATE_DOWN);
}

/* state_copy S8: the worker can sleep, up to 50 ms while not armed. */
static void page_wake(void *ctx)
{
    (void)ctx;
    worker_wake();
}

/*
 * Spec 11: the reset that started this boot, read ONCE at boot rather than once
 * per page. esp_reset_reason() latches its value before app_main runs, so a
 * per-page call would return the same thing -- but reading it once is what the
 * spec says, and it makes the value trivially part of the page's one snapshot:
 * an immutable cannot be torn.
 *
 * ESP_RST_UNKNOWN AS THE INITIAL VALUE IS DELIBERATE, AND IT IS NOT A SENTINEL.
 * config_server_start() runs at main.c:427, six lines BEFORE
 * gen_inhibit_init(), so there is a window in which the HTTP handler exists and
 * this has not been latched yet. Nothing can reach it today --
 * wifi_network_init() is at main.c:516, so there is no network to ask -- but
 * that is an ordering in another file, and if it ever is reached the honest
 * answer is the enum's own "cannot be determined", which the spec already
 * covers. An invented marker like "UNREAD" would put a state on the page that
 * no reader could look up.
 */
static esp_reset_reason_t s_reset_reason = ESP_RST_UNKNOWN;

/*
 * Spec 11: the enum name without its ESP_RST_ prefix, or the NUMBER when this
 * firmware does not know the value.
 *
 * THERE IS DELIBERATELY NO `default:` THAT MAPS TO A NAME. A value this switch
 * does not list is a reason ESP-IDF added since this was written, and reporting
 * it as "UNKNOWN" would file a new cause under an existing one -- the page would
 * read "the chip could not determine the reset reason" at exactly the moment the
 * chip determined it precisely. The bare number is unlovely and unambiguous, and
 * it can be looked up in esp_system.h.
 */
static void reset_reason_name(esp_reset_reason_t r, char *out, int n)
{
    const char *name = NULL;

    switch (r)
    {
        case ESP_RST_UNKNOWN:    name = "UNKNOWN";    break;
        case ESP_RST_POWERON:    name = "POWERON";    break;
        case ESP_RST_EXT:        name = "EXT";        break;
        case ESP_RST_SW:         name = "SW";         break;
        case ESP_RST_PANIC:      name = "PANIC";      break;
        case ESP_RST_INT_WDT:    name = "INT_WDT";    break;
        case ESP_RST_TASK_WDT:   name = "TASK_WDT";   break;
        case ESP_RST_WDT:        name = "WDT";        break;
        case ESP_RST_DEEPSLEEP:  name = "DEEPSLEEP";  break;
        case ESP_RST_BROWNOUT:   name = "BROWNOUT";   break;
        case ESP_RST_SDIO:       name = "SDIO";       break;
        case ESP_RST_USB:        name = "USB";        break;
        case ESP_RST_JTAG:       name = "JTAG";       break;
        case ESP_RST_EFUSE:      name = "EFUSE";      break;
        case ESP_RST_PWR_GLITCH: name = "PWR_GLITCH"; break;
        case ESP_RST_CPU_LOCKUP: name = "CPU_LOCKUP"; break;
        default:                 break;
    }

    if (name != NULL)
    {
        snprintf(out, (size_t)n, "%s", name);
    }
    else
    {
        snprintf(out, (size_t)n, "%d", (int)r);
    }
}

/*
 * The fields that do not come from the worker's copy, for both pages: the
 * times of the copies (state_copy S10), the reset reason and the two hashes;
 * and uptime_ms, at `t_now`. No comma at either end.
 *
 * uptime_ms IS THE COPY'S (spec 11, "Uptime and reset reason are reported",
 * user, 2026-10-09): `t_now` is the same clock reading that every freshness
 * field on the page is computed against, so a reader who compares uptime_ms
 * with key_fresh compares two statements about one instant. On a page without
 * the copy it is the time at which the page is built (user, 2026-12-29, Q177),
 * so it keeps rising while the worker does not answer, and a restart shows.
 *
 * 64-BIT, NOT 32. A u32 millisecond counter wraps after 49.7 days, and a wrap
 * presents as uptime going DOWN, which is exactly and only what this field
 * exists to mean.
 */
static int page_own_json(int64_t t_now, char *buf, int buflen)
{
    uint32_t last_us = 0, longest_us = 0;
    char reason[GI_RESET_REASON_LEN];
    char elf_sha[GI_ELF_SHA256_HEX_LEN + 1];

    if (s_page_copy != NULL)
    {
        state_copy_times(s_page_copy, &last_us, &longest_us);
    }
    reset_reason_name(s_reset_reason, reason, (int)sizeof(reason));
    elf_sha256_hex(elf_sha);

    int n = gi_clamp(snprintf(buf, buflen,
                              "\"snapshot_us\":%lu,\"snapshot_us_max\":%lu,"
                              "\"uptime_ms\":%llu,",
                              (unsigned long)last_us,
                              (unsigned long)longest_us,
                              (unsigned long long)(t_now / 1000)), buflen);
    return gi_clamp(n + snprintf(buf + n, buflen - n,
                                 "\"reset_reason\":\"%s\","
                                 "\"elf_sha256\":\"%s\",\"boot_sha256\":%s%s%s",
                                 reason, elf_sha,
                                 s_boot_sha_ok ? "\"" : "",
                                 s_boot_sha_ok ? s_boot_sha : "null",
                                 s_boot_sha_ok ? "\"" : ""), buflen);
}

int gen_inhibit_get_stats_json(char *buf, int buflen)
{
    /* Spec 11: the bootloader's hash, at the first page request only, and
     * before the copy is asked for, so the page's times do not include it. */
    boot_sha256_once();

    /*
     * THE COPY, or none within 1 s (spec 11). None is "no answer", or "busy":
     * the worker has not finished a copy that an earlier page gave up on. The
     * page still answers, says so, and leaves out every value that would have
     * come from the copy.
     */
    const bool answered = s_page_copy != NULL
                          && state_copy_read(s_page_copy, &s_page,
                                             pdMS_TO_TICKS(GI_PAGE_WAIT_MS))
                                 == STATE_COPY_OK;
    if (!answered)
    {
        int m = gi_clamp(snprintf(buf, buflen, "{\"worker_answered\":false,"),
                         buflen);
        m = gi_clamp(m + page_own_json(esp_timer_get_time(), buf + m, buflen - m),
                     buflen);
        m = gi_clamp(m + snprintf(buf + m, buflen - m, "}\n"), buflen);
        return (buflen > 0 && m >= buflen) ? buflen - 1 : m;
    }

    const int64_t t_now = s_page.t_now;
    const gi_state_t *st = &s_page.core;
    /*
     * bus_on is the CONTROLLER's state, not the driver's installation (spec 11,
     * changed 2026-10-06): false when the controller is stopped, bus-off or
     * recovering, and false when the status read itself fails -- which is what
     * the driver not being installed looks like from here. "Driver installed"
     * stays readable as `drv` being non-null in the JSON, so nothing is lost.
     *
     * It was can_is_enabled() until then, which read `true` for the whole 42.1 s
     * the device sat bus-off and silent on 2026-10-06. Mode switching still
     * keys on the driver being installed; only the reported value changes.
     */
    const bool bus_on = s_page.drv_ok
                        && (s_page.drv.state == CAN_PORT_STATE_RUNNING);

    /*
     * arm_block reports the abort text once a run has ended, matching the
     * pre-split behaviour where gi_inh_abort() wrote the same string into
     * both fields. Cleared together on the next arm.
     */
    const char *block = (st->inh.abort_reason != GI_ABORT_NONE)
                        ? gi_abort_name(st->inh.abort_reason)
                        : gi_block_name(st->inh.arm_block);

    int n = snprintf(buf, buflen,
                     "{\"worker_answered\":true,"
                     "\"mode\":%d,\"offset_us\":%lu,\"probe_id\":\"0x%03X\","
                     "\"tx_ok\":%lu,\"tx_fail\":%lu,\"other_frames\":%lu,"
                     "\"ctr_ok\":%lu,\"ctr_bad\":%lu,"
                     "\"bus_on\":%s,\"bus_ours\":%s,\"rx_errors\":%lu,"
                     "\"disabled\":%s,\"disable_reason\":\"%s\",\"soc_x100\":%lu,"
                     "\"hold\":%d,"
                     "\"shutdown_suppressed\":%s,"
                     "\"inhibit_live\":%s,\"arm_block\":\"%s\","
                     "\"abort_reason\":\"%s\",\"abort_latched\":%s,"
                     "\"key_on\":%s,\"key_fresh\":%s,\"gene_rpm\":%ld,"
                     "\"vcm_torque\":%ld,\"vcm_fault\":%u,"
                     "\"tx_queued_behind\":%lu,\"would_tx\":%lu,"
                     "\"emit_refused\":%lu,\"self_off\":\"%s\","
                     "\"soc_valid\":%s,\"soc_since_valid\":%s,"
                     "\"mainc_stat\":%u,\"soc_fresh\":%s,"
                     "\"contactor_fresh\":%s,\"cmd_fresh\":%s,"
                     "\"fault_fresh\":%s,\"shift_fresh\":%s,"
                     "\"failcount_fresh\":%s,\"fail_count\":%d,"
                     "\"fb_fresh\":%s,\"rpm_fresh\":%s,"
                     "\"fb_ever\":%s,\"rpm_ever\":%s,",
                     (int)st->mode, (unsigned long)st->offset_us, GI_PROBE_ID,
                     (unsigned long)st->ic.tx_ok, (unsigned long)st->ic.tx_fail,
                     (unsigned long)st->other_frames,
                     (unsigned long)st->ic.ctr_steps_ok,
                     (unsigned long)st->ic.ctr_steps_bad,
                     bus_on ? "true" : "false",
                     s_page.we_enabled_bus ? "true" : "false",
                     (unsigned long)st->rx_errors,
                     st->inh.disabled ? "true" : "false",
                     gi_disable_name(st->inh.disable_code),
                     (unsigned long)st->inh.soc_raw,
                     st->inh.hold ? 1 : 0,      /* spec 6.7 and 11, 0 or 1 */
                     st->inh.shutdown_suppressed ? "true" : "false",
                     st->inh.inhibit_live ? "true" : "false", block,
                     gi_abort_name(st->inh.abort_reason),
                     st->inh.abort_latched ? "true" : "false",
                     /*
                      * Reported apart rather than as one gi_key_on(): "the
                      * key is off" and "we have not heard 0x592" gate
                      * transmission identically and mean entirely different
                      * things, and a reader who cannot tell them apart will
                      * chase the wrong one.
                      */
                     st->sig.key_on ? "true" : "false",
                     gi_fresh(st, st->sig.have_key, st->sig.seen_key, t_now)
                         ? "true" : "false",
                     (long)st->sig.gene_rpm,
                     (long)st->sig.vcm_torque, (unsigned)st->sig.vcm_fault,
                     /*
                      * Spec 5 (review A4): inhibit frames queued behind
                      * something of ours that had not finished. The number the
                      * full-replay bench run exists to put a value on.
                      */
                     (unsigned long)st->ic.tx_queued_behind,
                     /*
                      * Spec 3.1: what PASSIVE counted where INHIBIT would have
                      * transmitted. Its own field, never folded into tx_ok --
                      * a dry run and a drive must not be able to look alike.
                      */
                     (unsigned long)st->ic.would_tx,
                     /* Tripwire; any non-zero value is a bug in the core. */
                     (unsigned long)st->ic.emit_refused,
                     /*
                      * Spec 11: an OFF the device imposed on itself names
                      * itself. Empty means OFF because someone asked, or not
                      * off at all.
                      */
                     gi_self_off_name(st->self_off),
                     /*
                      * Spec 11, spec 6.2: the SoC-valid marker, and the two
                      * freshness facts it is made of. Reported apart for the
                      * same reason key_on and key_fresh are: "the contactors
                      * have not closed" and "the BMS went quiet" both read as
                      * an invalid marker and are different problems.
                      */
                     st->inh.soc_valid ? "true" : "false",
                     st->inh.soc_since_valid ? "true" : "false",
                     (unsigned)st->sig.mainc_stat,
                     gi_fresh(st, st->sig.have_soc, st->sig.seen_soc, t_now)
                         ? "true" : "false",
                     gi_fresh(st, st->sig.have_cont, st->sig.seen_cont, t_now)
                         ? "true" : "false",
                     /*
                      * Spec 11 (review B3): the freshness of each interlock
                      * signal, because since trip 5 every one of them can end
                      * a drive on its own and "which one went away" is the
                      * first question anyone reading this will have.
                      *
                      * fb_ever and rpm_ever go with them. A GENE signal reads
                      * not-fresh both before the inverter wakes and after it
                      * dies, and those are opposite situations -- the *_ever
                      * flags are what separate them, and they are the reason
                      * neither trip fires in the first case.
                      */
                     gi_fresh(st, st->sig.have_cmd, st->sig.seen_cmd, t_now)
                         ? "true" : "false",
                     gi_fresh_w(st, st->sig.have_fault, st->sig.seen_fault, t_now,
                                (int64_t)st->cfg.fault_fresh_us)
                         ? "true" : "false",
                     gi_fresh(st, st->sig.have_shift, st->sig.seen_shift, t_now)
                         ? "true" : "false",
                     /*
                      * Spec 6.6 and gate condition 11 (Q96): 0x5A0's
                      * freshness, and its latest B5, the VCM's failed-start
                      * count; -1 until a frame long enough to carry B5.
                      */
                     gi_fresh_w(st, st->sig.have_failcount, st->sig.seen_failcount,
                                t_now, st->cfg.failcount_fresh_us)
                         ? "true" : "false",
                     st->sig.have_fail_count_val ? (int)st->sig.last_fail_count : -1,
                     gi_fresh(st, st->sig.have_fb, st->sig.seen_fb, t_now)
                         ? "true" : "false",
                     gi_fresh(st, st->sig.have_rpm, st->sig.seen_rpm, t_now)
                         ? "true" : "false",
                     st->inh.fb_ever ? "true" : "false",
                     st->inh.rpm_ever ? "true" : "false");

    /*
     * CLAMP BEFORE ANYTHING ELSE IS APPENDED. snprintf returns what it WOULD have
     * written, so on a short buffer `n` above is larger than `buflen` -- and the
     * next snprintf would then get `buf + n` past the end and a negative size
     * that converts to a huge size_t. That is a heap overflow, not a truncation,
     * and it is what case 20 of the shim suite caught when these two fields were
     * first appended here.
     */
    n = gi_clamp(n, buflen);

    /*
     * Spec 5.2 item 5 / section 10: the same skip counts the 0x7F9 page carries,
     * from the CORE. The scheduler's own `sched.skipped_withdrawn` and
     * `sched.skipped_late` are below, and the two are derived along different
     * paths -- the core's from one gi_on_inhibit_skip() per skip, the
     * scheduler's from its own counters. They must agree, and a bench check that
     * they do is worth more than either number alone.
     *
     * `snapshot_us` is the worker's time to make the copy, measured (spec 11).
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     "\"skips_withdrawn\":%lu,\"skips_late\":%lu,",
                     (unsigned long)st->ic.skips_withdrawn,
                     (unsigned long)st->ic.skips_late), buflen);
    n = gi_clamp(n + page_own_json(t_now, buf + n, buflen - n), buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
#if GI_FORCE_INHIBIT
    /* Spec 11 and 6.5: the forceinh build reports its flag, from the snapshot. */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, "\"force_inhibit\":%d,",
                              st->inh.force_inhibit ? 1 : 0), buflen);
#endif

    /*
     * SPEC 11, "TRIP 6's ERROR HISTORY IS REPORTED" (user, 2026-10-12). From
     * the snapshot copy, at the reading's time, through the trip's own test.
     *
     * The reason this exists: on 2026-10-10 a re-arm latched trip 6 with the
     * controller's bus_error reading 0, and nothing on the page showed the
     * history the trip had acted on, so every answer about it was inference.
     *
     * err_age_ms is null rather than 0 when nothing has been recorded since
     * key-on, because 0 would read as "an error frame just now", which is the
     * opposite.
     */
    {
        /* Taken with the copy, at t_now: page_fill(). */
        const gi_err_view_t ev6 = s_page.err;

        n = gi_clamp(n + snprintf(buf + n, buflen - n,
                         "\"err_n\":%lu,\"err_burst\":%s,\"err_age_ms\":",
                         (unsigned long)ev6.n,
                         ev6.burst ? "true" : "false"), buflen);
        if (ev6.have_newest)
        {
            n = gi_clamp(n + snprintf(buf + n, buflen - n, "%llu,",
                             (unsigned long long)((t_now - ev6.newest_us)
                                                  / 1000)), buflen);
        }
        else
        {
            n = gi_clamp(n + snprintf(buf + n, buflen - n, "null,"), buflen);
        }
    }

    /*
     * SPEC 3.2 + 11, "REFUSED TRANSMITS ARE COUNTED" (user, 2026-10-12). Since
     * boot, and from the snapshot like everything else. 3.2 used to say a
     * refusal was logged, which recorded nothing: every log is muted after
     * boot on a truck unit.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     "\"refused_slcan\":%lu,\"refused_can_send\":%lu,",
                     (unsigned long)s_page.refused_slcan,
                     (unsigned long)s_page.refused_can_send), buflen);
    /*
     * SPEC 8.1: who holds the bus, and the teardowns by another caller since
     * boot (rows 9 and 13). Why the worker last switched itself off is
     * `self_off`, above.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     "\"worker\":\"%s\",\"bus_violations\":%lu,",
                     worker_state_name(s_page.wstate),
                     (unsigned long)s_page.violations), buflen);
#if GI_ENGINE_MONITOR
    /* Engine monitor spec M8.2, from the same copy. */
    n = gi_clamp(n + em_json(&st->em, gi_abort_name((gi_abort_t)st->em.ic_reason),
                             t_now, buf + n, (size_t)(buflen - n)), buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
#endif

    n = gi_clamp(n + hist_json(&st->ic.rx_gap, "rx_gap", buf + n, buflen - n),
                 buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
    n = gi_clamp(n + hist_json(&st->ic.response, "response", buf + n, buflen - n),
                 buflen);
    /* Spec 11's `decide` (user, 2026-12-12, Q68): the same fields and edges. */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
    n = gi_clamp(n + hist_json(&st->ic.decide, "decide", buf + n, buflen - n),
                 buflen);
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ",\"bucket_edges_us\":["),
                 buflen);
    for (int i = 0; i < GI_NBUCKETS - 1; i++)
    {
        n = gi_clamp(n + snprintf(buf + n, buflen - n, "%s%lu", (i ? "," : ""),
                                  (unsigned long)gi_bucket_us[i]), buflen);
    }
    /*
     * THAT CLOSING BRACE IS THE STATUS OBJECT'S, not the array's -- the "]"
     * closes bucket_edges and the "}" closes the whole page. The first
     * version of this appended the rxq object AFTER it, producing a valid
     * document followed by a stray fragment. json.loads called that "Extra
     * data", which reads like a transport problem rather than a missing
     * brace. Anything added here goes BEFORE the brace.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ",\"inf\"]"), buflen);
    n = gi_clamp(n + drv_json(&s_page.drv, &s_page.drv_at, s_page.drv_ok,
                              buf + n, buflen - n), buflen);
    /*
     * The transmit scheduler's counters (spec 5.2 item 6, section 11): per class
     * queued/sent/aborted/requeued/dropped/refused and the two waits, plus the
     * skips, the aborts and how hard they were, and the two on-time counts --
     * `ontime` and `ontime_unverified`, WHICH ARE NEVER SUMMED. Since
     * 2026-11-23 (spec 7 trip 7, section 11) `ontime_unverified` is "on time,
     * with frames waiting": frames were in the receive queue at the completion,
     * and none of them was the VCM's next 0x051. The name is kept.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n, ","), buflen);
    n = gi_clamp(n + gs_json(&s_page.sched, buf + n, buflen - n), buflen);
#if GI_INSTRUMENT_RXQ
    n = gi_clamp(n + rxq_json(s_page.drv.rx_queue_len, s_page.rxq_samples,
                              s_page.rxq_max, s_page.rxq_ge, buf + n,
                              buflen - n), buflen);
#else
    n = gi_clamp(n + rxq_json(0, 0, 0, NULL, buf + n, buflen - n), buflen);
#endif
#if TWAI_PORT_ABORT_IN_ARBITRATION
    /*
     * SPEC 12.4's test build for an abort in the arbitration field (user,
     * 2026-12-30, Q199): twai_port T23's three figures, by T23's own names,
     * from the worker's copy. All are since the boot; free_max_us is a
     * maximum, so it cannot be differenced over a run. This page alone has
     * them, and only in the abortarb and pro_abortarb images.
     */
    n = gi_clamp(n + snprintf(buf + n, buflen - n,
                     ",\"twai_port\":{\"aborts_in_arbitration\":%lu,"
                     "\"waits_ran_out\":%lu,\"free_max_us\":%lu}",
                     (unsigned long)s_page.arb.aborts_in_arbitration,
                     (unsigned long)s_page.arb.waits_ran_out,
                     (unsigned long)s_page.arb.free_max_us), buflen);
#endif
    n = gi_clamp(n + snprintf(buf + n, buflen - n, "}\n"), buflen);

    /*
     * The CONTENT length, never the buffer length: a caller that hands `n` to
     * httpd_resp_send() must not be told to read the terminator or past it.
     */
    return (buflen > 0 && n >= buflen) ? buflen - 1 : n;
}

/* ------------------------------------------------------------------ init -- */

void gen_inhibit_init(void)
{
    /* Spec 11: read once at boot, not once per page. See reset_reason_name(). */
    s_reset_reason = esp_reset_reason();

    /*
     * SPEC 3.2, "THE BUS SETTINGS ARE FIXED, NOT CONFIGURED" (user,
     * 2026-12-08, Q39; was "the boot-time configuration stays", 2026-10-16).
     * 500 kbit/s and normal mode, whatever the stored can_datarate and
     * can_mode say: the config page can change those in mode 0, and a wrong
     * rate puts an active node on the powertrain bus at the wrong timing (gate
     * review F3; a stored "auto", 11, also read past the stock timing table).
     * Stored here, before the worker exists or anything can arm, so an
     * auto-arm build still arms only after they are stored. apply_mode() sets
     * them again before every install (gi_fixed_bus_settings()).
     */
    gi_fixed_bus_settings(false);

    /*
     * Spec 8.1: IDLE at boot, nothing posted, nothing counted. Reset here as
     * well as by the statics' initialisers because the host suite calls this
     * once per case.
     */
    s_wstate = GI_WORKER_IDLE;
    s_violations = 0;
    s_ota_task = NULL;
    taskENTER_CRITICAL(&s_req_lock);
    s_req.state = REQ_IDLE;
    s_td_posted = s_td_candidates = s_td_served = s_td_cand_served = 0;
    s_ota_end_posted = s_ota_end_served = 0;
    taskEXIT_CRITICAL(&s_req_lock);

    gi_config_t cfg;
    gi_config_defaults(&cfg);
    /*
     * Spec 10, "0x7F3 names the binary": shared/diag D2's build id, the
     * image hash's first four bytes, byte 0 most significant.
     */
    cfg.build_id   = diag_build_id();
    cfg.autoarm_configured = (GEN_INHIBIT_AUTOARM_MODE != GEN_INHIBIT_OFF);

    gi_init(&s_core, &cfg);

    /*
     * SPEC 7 CONDITION 10 (Q43): pending from boot until track_boot_writes()
     * sees both writes done, so nothing can go live before the worker's first
     * update point has looked. The image is read afresh and the radio is not
     * started yet: main.c reports it after wican_start(). Reset here as well
     * as by the statics' initialisers because the host suite calls this once
     * per case.
     */
    s_core.boot_writes_pending = true;
    s_radio_started   = false;
    s_image_settled   = false;
    s_image_polled    = false;
    s_image_polled_at = 0;

    /*
     * Spec 11, boot_sha256: no attempt yet. Only the flags; the hash is made
     * at the first page request (boot_sha256_once()), not here. Reset for the
     * same reason as the four above.
     */
    s_boot_sha_read = false;
    s_boot_sha_ok   = false;

    /*
     * SPEC 11, the status page's copier, once: the host suite calls this
     * function once per case. A boot without the heap for it still runs the
     * inhibitor, and its pages say that the worker did not answer.
     */
    if (s_page_copy == NULL)
    {
        const state_copy_config_t pc = {
            .size = GI_PAGE_COPY_BYTES,
            .fill = page_fill,
            .wake = page_wake,
            .ctx  = NULL,
        };
        if (state_copy_create(&pc, &s_page_copy) != ESP_OK)
        {
            s_page_copy = NULL;
            ESP_LOGE(TAG, "no status page copy: the page will not show the worker");
        }
    }

    /*
     * THE WORKER RUNS ON THE CAN CORE (shared/boards B12; spec 3): core 1 on a
     * board with two, away from the network. twai_port refuses an install
     * from a task that is not pinned there (T22). On one core it is core 0,
     * the only one.
     *
     * The handle comes out of the create call rather than out of the task
     * itself, which is what makes the wake below safe to send: FreeRTOS
     * writes *pxCreatedTask before the new task can be scheduled, so
     * s_worker is valid here even though the worker has not run a single
     * instruction, and a notification sent now is latched in its TCB and
     * ends its first sleep.
     *
     * The auto-arm boot path is exactly that race: the create call, then
     * gen_inhibit_set_mode() a few lines below. It was 1 in 3 boots going
     * live with a backlog.
     */
    xTaskCreatePinnedToCore(gen_inhibit_task, "gen_inhibit", GEN_INHIBIT_STACK,
                            NULL, GEN_INHIBIT_TASK_PRIO, &s_worker,
                            BOARD_CORE_CAN);

    if (GEN_INHIBIT_AUTOARM_MODE != GEN_INHIBIT_OFF)
    {
        ESP_LOGW(TAG, "auto-arm on boot: mode %d", (int)GEN_INHIBIT_AUTOARM_MODE);
        gen_inhibit_set_mode(GEN_INHIBIT_AUTOARM_MODE, GEN_INHIBIT_AUTOARM_OFFSET_US);
    }
}

/* ---------------------------------------------------------------- hold -- */

/*
 * SPEC 6.7, THE HOLD (user, 2026-12-16, Q99 to Q104), every build.
 *
 * Posted to the worker through the mode change's one slot, kind
 * REQ_KIND_HOLD, `mode` 1 for on and 0 for off, and awaited the same way, as
 * force-inhibit is below: the worker applies it at its update point, between
 * frames (spec 3), so it has the slot's 1 s and its results. Only POST
 * /gen_inhibit_hold calls it: nothing sets the hold automatically.
 */
esp_err_t gen_inhibit_set_hold(bool on)
{
    /* The worker would wait for itself; nothing in it calls this. */
    if (s_worker != NULL && xTaskGetCurrentTaskHandle() == s_worker)
    {
        return ESP_ERR_INVALID_STATE;
    }
    uint32_t ticket = 0;
    const esp_err_t perr = post_request(REQ_KIND_HOLD,
                                        on ? (gen_inhibit_mode_t)1 : GEN_INHIBIT_OFF,
                                        0, &ticket);
    if (perr != ESP_OK)
    {
        return perr;
    }
    return gen_inhibit_await_mode(ticket);
}

#if GI_INSTRUMENT_BENCH
void gen_inhibit_bench_state(int *mode, bool *updating)
{
    *mode = (int)s_core.mode;
    *updating = s_wstate == GI_WORKER_UPDATING;
}
#endif

#if GI_ENGINE_MONITOR
/* --------------------------------------------- the engine monitor module -- */

/*
 * At the end of the file for force-inhibit's reason, below: the __LINE__ of
 * the two ESP_ERROR_CHECKs above stays, and with it the code hash of every
 * image without the module.
 */

/*
 * Bring the bus up for the module alone, with the inhibit OFF (engine monitor
 * spec M8.4; spec 8.1): what apply_mode() does for an arm from IDLE into a
 * normal mode. A driver that is up with its controller off the bus is the
 * module's own, after a bus-off, and is installed again.
 */
static esp_err_t engmon_bus_up(void)
{
    if (can_is_enabled())
    {
        worker_teardown();
    }
    if (can_filter_narrowed())
    {
        can_set_filter(0);              /* spec 5.1 item 2 */
        can_set_mask(0xFFFFFFFF);
    }
    gi_fixed_bus_settings(false);       /* spec 3.2 */
    s_we_enabled_bus = true;            /* before the call: see apply_mode() */
    const esp_err_t up = can_port_stock_enable();
    if (up != ESP_OK)
    {
        s_we_enabled_bus = false;
        ESP_LOGE(TAG, "engine monitor: port 0 would not come up, step %d: %s",
                 (int)twai_port_last_step(), esp_err_to_name(up));
        return GEN_INHIBIT_ERR_EM_BUS;
    }
    return (controller_running() && !can_filter_narrowed())
           ? ESP_OK : GEN_INHIBIT_ERR_EM_BUS;
}

/*
 * Arm the module. With the inhibit OFF this brings the bus up. With the inhibit
 * armed the bus is up already; if its controller is off the bus, that is for
 * an arm of the inhibit to end (spec 7), so the module's is refused.
 *
 * The boot's flash writes must be done (spec 5.1 item 3; reviewer, 2026-12-30):
 * a write in a run stalls the worker, and answers are late or lost. The inhibit
 * waits for them in its gate (condition 10). The module is armed by hand only,
 * so its arm is refused and nothing waits.
 */
static esp_err_t engmon_arm(em_mode_t mode)
{
    if (s_core.mode == GI_OBSERVE)
    {
        return GEN_INHIBIT_ERR_EM_OBSERVE;
    }
    if (s_core.boot_writes_pending)
    {
        return GEN_INHIBIT_ERR_EM_BOOT_WRITES;
    }
    const bool new_bus = !controller_running();
    if (new_bus)
    {
        if (s_core.mode != GI_OFF)
        {
            return GEN_INHIBIT_ERR_EM_CONTROLLER;
        }
        const esp_err_t up = engmon_bus_up();
        if (up != ESP_OK)
        {
            gi_module_bus_lost(&s_core);
            return up;
        }
    }
    if (gi_engmon_arm(&s_core, mode, new_bus, esp_timer_get_time()) != EM_ARMED)
    {
        return GEN_INHIBIT_ERR_EM_PASSED;
    }
    if (new_bus)
    {
        /*
         * The scheduler and its watermarks from new, which is apply_mode()'s
         * work, for the mode that the inhibit has: OFF. The bus is not
         * released, because the worker's OFF branch, which does that, does not
         * run while the module is armed.
         */
        return apply_mode(GEN_INHIBIT_OFF, s_core.offset_us);
    }
    return ESP_OK;
}

/*
 * A request for the module, in the worker at its update point: `mode` is an
 * em_mode_t, EM_OFF for a disarm.
 */
esp_err_t gen_inhibit_apply_engmon(int mode)
{
    if (s_wstate == GI_WORKER_UPDATING)
    {
        return ESP_ERR_NOT_ALLOWED;                     /* spec 8.1 row 12 */
    }
    esp_err_t r = ESP_OK;
    if (mode == EM_OFF)
    {
        em_disarm(&s_core.em);
    }
    else
    {
        r = engmon_arm((em_mode_t)mode);
    }

    /* The pending answer of a run that this ended is withdrawn below, or by the
     * worker later in this pass (live_fell()). */
    if (gi_bus_wanted(&s_core))
    {
        s_wstate = GI_WORKER_ARMED;
        return r;
    }
    if (s_wstate == GI_WORKER_ARMED)
    {
        withdraw_pending();                             /* row 6 */
        s_wstate = GI_WORKER_IDLE;
    }
    if (s_we_enabled_bus)
    {
        s_release_bus = true;                           /* the OFF branch, next */
    }
    return r;
}

esp_err_t gen_inhibit_set_engmon(int mode)
{
    if (mode != EM_OFF && mode != EM_DRY_RUN && mode != EM_UNTIL_PASSED)
    {
        return ESP_ERR_INVALID_ARG;
    }
    /* The worker would wait for itself; nothing in it calls this. */
    if (s_worker != NULL && xTaskGetCurrentTaskHandle() == s_worker)
    {
        return ESP_ERR_INVALID_STATE;
    }
    uint32_t ticket = 0;
    const esp_err_t perr = post_request(REQ_KIND_ENGMON, (gen_inhibit_mode_t)mode,
                                        0, &ticket);
    if (perr != ESP_OK)
    {
        return perr;
    }
    return gen_inhibit_await_mode(ticket);
}
#endif

#if GI_FORCE_INHIBIT
/* ------------------------------------------------------- force-inhibit -- */

/*
 * SPEC 6.5, FORCE-INHIBIT (user, 2026-12-13, Q87 to Q91), forceinh build only.
 *
 * Posted to the worker through the mode change's one slot, kind
 * REQ_KIND_FORCE, `mode` 1 for on and 0 for off, and awaited the same way:
 * the worker applies it at its update point, between frames (spec 3). So it
 * has the slot's 1 s and its results.
 *
 * Here, at the end of the file, because nothing above it calls it: every line
 * of this file above gen_inhibit_port_register()'s two ESP_ERROR_CHECKs is
 * where it was, and with them the __LINE__ each puts in the image (spec 6.5,
 * the prod code hash; gen_inhibit_core.h, gi_set_force_inhibit()).
 */
esp_err_t gen_inhibit_set_force(bool on)
{
    /* The worker would wait for itself; nothing in it calls this. */
    if (s_worker != NULL && xTaskGetCurrentTaskHandle() == s_worker)
    {
        return ESP_ERR_INVALID_STATE;
    }
    uint32_t ticket = 0;
    const esp_err_t perr = post_request(REQ_KIND_FORCE,
                                        on ? (gen_inhibit_mode_t)1 : GEN_INHIBIT_OFF,
                                        0, &ticket);
    if (perr != ESP_OK)
    {
        return perr;
    }
    return gen_inhibit_await_mode(ticket);
}
#endif
