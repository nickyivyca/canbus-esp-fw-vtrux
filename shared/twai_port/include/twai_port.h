/*
 * vtrux/twai_port: the driver for the chip's built-in CAN controller (TWAI),
 * behind vtrux/can_port (SPEC.md T1). One port: the chip's TWAI controller 0,
 * on the board CAN port the project names.
 *
 * A project fills a twai_port_config_t (T2), calls twai_port_setup() once at
 * start-up, and registers twai_port_ops with can_port for that port index.
 * It may also call the twai_port_* functions below directly; they are the
 * same port.
 *
 * Every TWAI driver call in a project goes through here: this is the only
 * caller of twai_transmit (T6), twai_read_alerts and twai_reconfigure_alerts
 * (T5), and of the abort command (T8).
 */
#ifndef TWAI_PORT_H
#define TWAI_PORT_H

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "driver/twai.h"
#include "can_port.h"

#ifdef __cplusplus
extern "C" {
#endif

/* Bus-off recovery (T2). */
typedef enum {
    TWAI_PORT_RECOVERY_NEVER = 0,   /* bus-off lasts until a teardown */
    TWAI_PORT_RECOVERY_AUTO,        /* recover, then start again */
} twai_port_recovery_t;

/* What a failed bring-up does (T2, T4). */
typedef enum {
    TWAI_PORT_INSTALL_FAIL_ABORT = 0,   /* restart, as ESP_ERROR_CHECK does */
    TWAI_PORT_INSTALL_FAIL_REPORT,      /* return the error; stay uninstalled */
} twai_port_install_fail_t;

/* The step of a bring-up that failed (T4). */
typedef enum {
    TWAI_PORT_STEP_NONE = 0,
    TWAI_PORT_STEP_PINS,        /* the board would not give the port's pins */
    TWAI_PORT_STEP_INSTALL,
    TWAI_PORT_STEP_START,
    TWAI_PORT_STEP_ALERTS,
} twai_port_step_t;

/*
 * T17: one frame the kept-driver switch removed on its way into listen-only,
 * passed to the project's switch_discard hook (below): the frame as the
 * project sent it, and the tag it gave at twai_port_send_tagged() (0 for
 * twai_port_send()).
 */
typedef void (*twai_port_discard_fn)(void *ctx, const twai_message_t *frame,
                                     uint32_t tag);

/* The acceptance filter of one install. */
typedef struct {
    uint32_t acceptance_code;
    uint32_t acceptance_mask;
    bool single_filter;
} twai_port_filter_t;

/*
 * What a project chooses (T2). The timing, the mode and the filter are the
 * starting settings; can_port's stock calls replace them for port 0 at each
 * can_enable() (can_port C3), and twai_port_set_mode() changes the mode.
 */
typedef struct {
    int board_port;                     /* the board's CAN port (shared/boards B5) */
    twai_timing_config_t timing;
    can_port_mode_t mode;
    twai_port_filter_t filter;
    bool single_shot;                   /* every send is one attempt */
    uint32_t rx_queue_len;
    uint32_t tx_queue_len;
    twai_port_recovery_t recovery;
    bool drop_rtr;                      /* remote frames are not handed up */
    twai_port_install_fail_t on_install_fail;
    /*
     * Run before every teardown, before the controller's state is read (T3).
     * It may block; it must not call back into the port.
     */
    void (*pre_teardown)(void *ctx);
    /*
     * Run before every install, with the filter that install will use, which
     * it may replace for that install (T2). It must not call back into the
     * port except twai_port_status().
     */
    void (*install_hook)(void *ctx, twai_port_filter_t *filter);
    void *hook_ctx;
    /*
     * T14, THE KEPT-DRIVER SWITCH. False (the default): every mode change is
     * T4's teardown and install. True: the driver is installed in normal mode
     * (no-ACK self-test stays T4's), and twai_port_set_mode() between normal
     * and listen-only keeps it installed and switches the controller through
     * its registers (T14, T15, T17, T18); a `mode` of listen-only above is
     * reached that way after the install. twai_port_setup() refuses it with
     * ESP_ERR_NOT_SUPPORTED on a chip whose register file is not measured
     * for it (on the host only, the define TWAI_PORT_HOST_SWITCH makes the
     * S3 file report it supported, for the tests on the T10 fake; an
     * ESP-IDF build that sets it stops: twai_port_ll.h, CMakeLists.txt),
     * and with ESP_ERR_INVALID_ARG when tx_queue_len + 1 is above
     * TWAI_PORT_SWITCH_HELD_MAX. With it chosen, sends come from one task at
     * a time, so the port's record of the frames sent is in the driver's
     * order.
     */
    bool kept_driver_switch;
    /*
     * T17: called once for each frame the switch to listen-only removes, the
     * frame in the transmit buffer first and then the queue in order, from
     * the task that called twai_port_set_mode(), with no lock of the port
     * held. NULL: the frames are still removed and counted
     * (tx_discarded_switch). It must not call back into the port except
     * twai_port_status(). Used only with kept_driver_switch.
     */
    twai_port_discard_fn switch_discard;
    /*
     * T22: the core on which the driver may be installed, as the project's
     * board names it (BOARD_CORE_CAN, shared/boards B12), or
     * TWAI_PORT_CORE_ANY (the default) for no check. The controller's
     * interrupt runs on the core that installs the driver. With a core
     * named, twai_port_install(), and twai_port_set_mode() and
     * twai_port_configure() while the driver is up, refuse a caller that is
     * not pinned to that core, with TWAI_PORT_ERR_WRONG_CORE. An image with
     * one core has no check.
     */
    int install_core;
} twai_port_config_t;

/* T22: no core named. */
#define TWAI_PORT_CORE_ANY          (-1)

/* T22: the calling task is not pinned to install_core. Nothing was touched:
 * the driver, the controller, the recorded mode and settings,
 * twai_port_last_step() and twai_port_last_switch() are as they were, and no
 * hook ran. Returned even with abort chosen. No ESP-IDF call returns this
 * value. */
#define TWAI_PORT_ERR_WRONG_CORE    ((esp_err_t)0x54570001)

/* T17: the most frames a kept-driver switch can hold (tx_queue_len + 1, the
 * one in the transmit buffer included). */
#define TWAI_PORT_SWITCH_HELD_MAX   64u

/* Events the alert poll passes up (T5): bits, never counts. */
#define TWAI_PORT_EV_TX_FAILED      (1u << 0)   /* held until taken */
#define TWAI_PORT_EV_TX_SUCCESS     (1u << 1)
#define TWAI_PORT_EV_BUS_ERROR      (1u << 2)
#define TWAI_PORT_EV_BUS_OFF        (1u << 3)   /* entry into bus-off */
#define TWAI_PORT_EV_RX_QUEUE_FULL  (1u << 4)

/* The transmit buffer's state (T8). */
typedef enum {
    TWAI_PORT_BUF_EMPTY = 0,        /* TBS = 1 with TS = 0: a frame can be loaded */
    TWAI_PORT_BUF_TRANSMITTING,     /* TS = 1: arbitration field or data phase, with
                                     * TBS = 1 too (a frame aborted as it started) */
    TWAI_PORT_BUF_AWAITING,         /* holds a frame waiting for arbitration */
    TWAI_PORT_BUF_UNSUPPORTED,      /* no measured register file for this chip */
} twai_port_buf_t;

/* Fill `cfg` with the defaults: board port 0, 500 kbit/s, normal mode,
 * accept-all, queues of 64 and 32, never recover, keep remote frames, abort
 * on an install failure, no hooks, no core named. */
void twai_port_config_defaults(twai_port_config_t *cfg);

/*
 * Take the project's choices, once, before anything else calls the port.
 * ESP_ERR_INVALID_STATE if the port is up; ESP_ERR_INVALID_ARG for a zero
 * queue depth or an unknown mode. Any task may call it: neither the caller's
 * core nor install_core is checked here (T22).
 */
esp_err_t twai_port_setup(const twai_port_config_t *cfg);

/*
 * Bring up (T4): run the install hook, install, enable the alerts (T5), take
 * the transceiver out of standby, wait for it to wake (no wait on a board with
 * no standby line), start. A kept-driver port whose recorded mode is listen-only
 * starts with the transceiver in standby and releases it last, after the
 * switch (T14). ESP_OK if already up. A failed step leaves the transceiver in
 * standby; with abort chosen it does not return; with report it returns the
 * error, leaves the driver uninstalled and records the step
 * (twai_port_last_step()).
 * TWAI_PORT_ERR_WRONG_CORE before any of it, from a task that is not pinned
 * to install_core (T22).
 */
esp_err_t twai_port_install(void);

/*
 * Tear down (T3): run the pre-teardown hook, then read the controller's
 * state. While it is recovering from bus-off: refused, ESP_ERR_INVALID_STATE,
 * still installed. Otherwise the transceiver to standby, the queues counted
 * (T4), stop if running, uninstall. ESP_OK if it was already down, after the
 * hook. The port reports itself down only once the uninstall has succeeded.
 * Any core may call it (T22).
 */
esp_err_t twai_port_teardown(void);

bool twai_port_is_installed(void);

/* The step the last failed bring-up failed at, or NONE. */
twai_port_step_t twai_port_last_step(void);

/*
 * A mode change (T4): nothing if it is the mode in effect; recorded for the
 * next install if down; otherwise a teardown, then the mode recorded, then an
 * install. A refused teardown returns its error with the record and the
 * controller left in the old mode. While the driver is up, a change from a
 * task that is not pinned to install_core is refused before all of it, with
 * TWAI_PORT_ERR_WRONG_CORE, the kept-driver switch included, because its
 * fallback installs (T22).
 *
 * With kept_driver_switch, a change between normal and listen-only while
 * installed is the kept-driver switch instead (T14): the driver stays
 * installed and no queue is discarded by the switch. To listen-only:
 *   1. sends are refused from here, as tx_refused (T14);
 *   2. still in normal mode, the frames the driver holds are removed (T17;
 *      the user's ruling, 2026-11-28): its transmit queue is cleared, and
 *      the frame in the transmit buffer is aborted, in any state, and waited
 *      for, at most 1 ms, until the driver holds no frame and the buffer
 *      reads empty. If that frame completes in the wait, it counts as sent.
 *      If the wait runs out: T4's teardown, then an install in normal mode,
 *      which switches to listen-only again with nothing held;
 *   3. THE PLACE FOR T16 (held, user 2026-11-27): no wait for the
 *      inter-frame gap; the controller goes straight to reset mode, and
 *      the report gives the status register as it went in;
 *   4. one more alert poll (T18);
 *   5. listen-only, REC written 128, read back (T15); out of reset mode;
 *   6. each frame removed is passed to switch_discard and counted once in
 *      tx_discarded_switch, never also as tx_failed or as a teardown
 *      discard (T17).
 * To normal: reset mode, normal, REC written 0, read back, out of reset mode.
 * ESP_ERR_INVALID_STATE, with the record and the controller left in the old
 * mode, when the driver is not running (bus-off or recovering). With
 * recovery never (T21), also when step 2's last status read finds it not
 * running, whether the buffer emptied or the wait ran out: no fallback,
 * since its teardown and install would recover the controller; only the
 * queue's frames are removed, as for a refused fallback. If the
 * fallback's teardown is refused, its error, with the controller left in
 * normal mode and only the queue's frames removed. Each switch is reported
 * by twai_port_last_switch().
 */
esp_err_t twai_port_set_mode(can_port_mode_t mode);
can_port_mode_t twai_port_mode(void);

/* What the last kept-driver switch did (T14 to T18). */
typedef struct {
    uint32_t seq;               /* switches so far; 0: none yet */
    can_port_mode_t to_mode;    /* normal or listen-only */
    esp_err_t result;           /* what twai_port_set_mode() returned */
    /* T16's place: the status register as reset mode was entered (TS, RS,
     * TBS as the chip gives them), with no wait for the gap before it. */
    uint32_t status_at_reset;
    twai_port_buf_t buf_at_reset;   /* the transmit buffer then */
    /* T17 */
    uint32_t held;              /* frames removed and counted */
    bool head_aborted;          /* the frame in the transmit buffer left
                                 * unsent: the abort removed it, or its
                                 * last attempt failed or lost arbitration */
    bool head_sent;             /* it completed: sent, not held. Known from
                                 * the buffer's state the abort met, the
                                 * driver's failure count, its bus-error
                                 * count, its lost-arbitration count and
                                 * TEC, since the driver reports an aborted frame
                                 * as a success (twai_port.c) */
    uint32_t abort_wait_us;     /* until the driver had let that frame go:
                                 * elapsed time from esp_timer, from just
                                 * after the abort to the status read that
                                 * saw it gone, or to the last one */
    bool abort_timed_out;       /* it had not within the bound */
    bool driver_tx_stuck;       /* then the buffer read empty while the
                                 * driver still counted a frame to transmit */
    bool reinstalled;           /* the fallback ran: T4's teardown and an
                                 * install, then the switch again */
    bool refused_bus_off;       /* refused, ESP_ERR_INVALID_STATE, because
                                 * the driver was not running (bus-off or
                                 * recovering): at the switch's start, or,
                                 * with recovery never, when step 2 ended,
                                 * with no fallback (T21) */
    /* T15 */
    uint32_t rec_written;       /* 128 into listen-only, 0 out of it */
    uint32_t rec_read_back;     /* the register read after the write */
    uint32_t tec_read_back;
} twai_port_switch_report_t;

/* The last kept-driver switch. ESP_ERR_INVALID_ARG for a NULL `out`;
 * ESP_ERR_NOT_SUPPORTED, `out` untouched, if the port did not choose it. */
esp_err_t twai_port_last_switch(twai_port_switch_report_t *out);

#if defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK
/*
 * T20, TEST ONLY: THE FORCED FALLBACK, declared only in a build with
 * TWAI_PORT_FORCE_FALLBACK (CMakeLists.txt; never in a release image,
 * shared/tools R20). twai_port_force_fallback(n) arms the next n kept-driver
 * switches to listen-only that reach step 2 above (0 disarms): in each, the
 * abort and the wait run as always, but the wait does not end when the frame
 * is gone, so it runs to its 1 ms bound and the real fallback follows. With
 * nothing held, the fallback follows without the wait. An install's own
 * switch is never forced. twai_port_force_left() gives the armings left;
 * twai_port_forced_fallbacks() the forced fallbacks so far, which
 * switch_fallbacks (T7) does not count.
 */
void twai_port_force_fallback(uint32_t n);
uint32_t twai_port_force_left(void);
uint32_t twai_port_forced_fallbacks(void);
extern const char twai_port_force_fallback_build[];
#endif

/*
 * New timing, mode and filter, applied as a mode change is: nothing if they
 * are the settings in effect, a teardown and an install if up and different
 * (then refused with TWAI_PORT_ERR_WRONG_CORE as a mode change is, T22).
 */
esp_err_t twai_port_configure(const twai_timing_config_t *timing,
                              can_port_mode_t mode,
                              const twai_port_filter_t *filter);

/* Take one frame, waiting at most `wait` (T9). */
esp_err_t twai_port_receive(twai_message_t *out, TickType_t wait);

/*
 * The only twai_transmit (T6). Waits at most `wait` for queue space (0:
 * enqueue or fail). A refusal with the queue full counts tx_dropped, any
 * other tx_refused.
 */
esp_err_t twai_port_send(const twai_message_t *m, TickType_t wait);

/* twai_port_send() with a tag the project chooses, which a kept-driver
 * switch hands back with the frame if it removes it (T17). */
esp_err_t twai_port_send_tagged(const twai_message_t *m, TickType_t wait,
                                uint32_t tag);

/*
 * The one alert reader (T5): read and fold the alerts, return the events
 * they raised. Non-blocking; callable before the project's loop starts. With
 * automatic recovery, a bus-off entry counts the TX queue and starts the
 * recovery here.
 */
uint32_t twai_port_poll_alerts(void);

/* True, once, if a transmit-failed event is held; clears it. */
bool twai_port_take_tx_failed(void);

/* The alert poll, then, with automatic recovery, a restart once recovered.
 * Non-blocking. */
void twai_port_service(void);

/* One status read (T7). Not installed is not an error: the levels read down
 * and the counts are as they stand. With kept_driver_switch, tec and rec are
 * read from the controller's registers in every mode (T15). */
esp_err_t twai_port_status(can_port_status_t *out);

/* Discard the frames received and not yet taken. */
void twai_port_flush_rx(void);

/*
 * T8, register level, in the chip's file. Neither touches the interrupt
 * register. twai_port_abort_if_awaiting() reads the buffer's state and, only
 * if AWAITING, issues the abort command, in one critical section; it is in
 * IRAM and safe from a panic handler. Both return UNSUPPORTED on a chip with
 * no measured file, and then do nothing.
 */
twai_port_buf_t twai_port_buf_state(void);
/* In IRAM: the attribute is on the definition only, because IRAM_ATTR names a
 * fresh section at each use and a second one on the declaration conflicts. */
twai_port_buf_t twai_port_abort_if_awaiting(void);

#if defined(TWAI_PORT_ABORT_IN_ARBITRATION) && TWAI_PORT_ABORT_IN_ARBITRATION
/*
 * T23, TEST ONLY: AN ABORT IN THE ARBITRATION FIELD, declared only in a build
 * with TWAI_PORT_ABORT_IN_ARBITRATION (CMakeLists.txt; never in a release
 * image, shared/tools R20). For each frame that the driver takes, the first
 * twai_port_abort_if_awaiting() that reads AWAITING waits for TS = 1, at most
 * 1 ms, and issues the abort there. Interrupts are off during the wait.
 *   - It returns AWAITING if it issued the abort, at TS = 1 too.
 *   - It returns EMPTY, with no abort, if the buffer comes free in the wait.
 *   - If the wait runs out it does what T8 does, on a new read.
 * The counts are totals since the boot. free_max_us is the longest time from
 * a frame's first abort to a free buffer. It ends at the next call that reads
 * EMPTY, or at the next frame that the driver takes, so it can be too long. A
 * teardown drops a time that is still open.
 */
typedef struct {
    uint32_t aborts_in_arbitration; /* issued at TS = 1 */
    uint32_t waits_ran_out;         /* 1 ms with no TS = 1 */
    uint32_t free_max_us;
} twai_port_abort_arb_t;

void twai_port_abort_arb_counts(twai_port_abort_arb_t *out);
extern const char twai_port_abort_arb_build[];
#endif

/*
 * T12, THE RESTART STOP, register level, in the chip's file: for the restart
 * path only (can_port C7, shared/restart_guard G3), with interrupts already
 * off. If the TWAI clock is on and the peripheral is not held in reset, it
 * waits, at most 1 ms in steps of 2 us, for the controller to be neither
 * transmitting nor receiving, running the abort-if-awaiting above on every
 * poll, then puts the controller into reset mode, even if the wait ran out.
 * Otherwise it touches nothing. It reads the registers, not the port's
 * state, so it acts whether or not the port was set up in this boot. ESP_OK
 * with `out` filled; ESP_ERR_INVALID_ARG for a NULL `out`;
 * ESP_ERR_NOT_SUPPORTED, touching nothing, on a chip with no measured file.
 * In IRAM: no lock, no allocation, no logging. Like the abort, the
 * attribute is on the definition only.
 */
esp_err_t twai_port_restart_stop(can_port_restart_report_t *out);

/* The port as a can_port backend (can_port C1); its context is NULL. */
extern const can_port_ops_t twai_port_ops;

#ifdef __cplusplus
}
#endif

#endif
