/*
 * This file is part of the WiCAN project.
 *
 * Copyright (C) 2022  Meatpi Electronics.
 * Written by Ali Slim <ali@meatpi.com>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

/*
 * vtrux/twai_port: the TWAI driver behind can_port (SPEC.md T1 to T9).
 *
 * Made at port step 1b from gen-inhibit's main/can.c and the TWAI driver
 * calls in its gen_inhibit.c (gen-inhibit/main 4020bc8, both last changed at
 * c48e05b): the install and teardown, the board's pins and standby line, the
 * one twai_transmit, the alert read. The register-level abort and buffer state
 * are in the chip's file, twai_port_ll_<chip>.c (T8). The kept-driver switch
 * (T14 to T18) is below, with its register steps in the same file per chip
 * (twai_port_ll.h).
 *
 * WHO CALLS WHAT, AND WHEN. Install, teardown, set_mode and configure change
 * the driver's installation and are not reentrant: the project calls them
 * from one task at a time (gen-inhibit: its worker, or another task once its
 * pre-teardown hook has parked the worker). Receive, send, the alert poll,
 * service and the status read may run from any task while it is installed.
 *
 * THE COUNTERS (T7) are the driver's per-install totals, folded in as deltas.
 * The driver's own counts restart at 0 with each install, so a total taken
 * from them directly would go backwards at every reinstall; the port keeps a
 * running total and the driver's value at its last fold. A fold is applied
 * only for the install it was read from (s_gen), so a status read that raced
 * a reinstall adds nothing, and within one install only a rise is taken, so a
 * stale read that lost the race to a newer one adds nothing either.
 *
 * THE PORT'S LOCK is a spinlock held for a few assignments, never across a
 * driver call: twai_get_status_info() takes the driver's own spinlock, and
 * nesting the two would give the port a lock ordering it otherwise does not
 * have. It waits on no task (T9).
 */
#include "twai_port.h"
#include "twai_port_ll.h"

#include <string.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "board.h"

static const char *TAG = "twai_port";

/*
 * The alerts every install enables (T5): the events the poll passes up. The
 * counts come from the status read, never from these (T5: an alert is a bit,
 * and one may cover several occurrences).
 */
#define TWAI_PORT_ALERTS    (TWAI_ALERT_TX_SUCCESS | TWAI_ALERT_TX_FAILED      \
                             | TWAI_ALERT_BUS_ERROR | TWAI_ALERT_BUS_OFF       \
                             | TWAI_ALERT_RX_QUEUE_FULL)

static portMUX_TYPE s_lock = portMUX_INITIALIZER_UNLOCKED;

static twai_port_config_t s_cfg;
static bool s_setup;

/* The settings in effect: the next install's, and the current one's. */
static twai_timing_config_t s_timing;
static can_port_mode_t s_mode;
static twai_port_filter_t s_filter;

static volatile bool s_installed;
static twai_port_step_t s_last_step;

/* Changes at every install and every teardown; see THE COUNTERS above. */
static uint32_t s_gen;

/* The driver's per-install values at the last fold. */
static struct {
    uint32_t rx_missed;
    uint32_t rx_overrun;
    uint32_t tx_failed;
    uint32_t bus_error;
    uint32_t arb_lost;
} s_raw;

/* The running counts, and the bus-off level. */
static can_port_status_t s_count;

static bool s_tx_failed_held;

/*
 * THE KEPT-DRIVER SWITCH (T14 to T18), when the project chose it.
 *
 * s_tx_block: the port's own flag that refuses every send in listen-only
 * (T14). The driver was installed in normal mode, so it would take them.
 *
 * THE RECORD OF FRAMES SENT (T17). The driver's TX queue cannot be read, so
 * the port keeps the frames it queued, with their tags, in a ring of
 * TWAI_PORT_SWITCH_HELD_MAX. The driver sends in queue order, and its status
 * gives how many it still holds (msgs_to_tx, the one in the buffer
 * included), so the frames held at a switch are the newest msgs_to_tx in the
 * ring. That holds while sends come from one task, so the ring's order is
 * the driver's (twai_port.h). s_ring_n counts the frames recorded since the
 * install; a ring slot is reused only after tx_queue_len + 1 newer sends, by
 * which time the driver no longer holds it.
 *
 * s_tx_failed_skip: transmit failures the driver will count for frames the
 * switch aborted, which T17 counts in tx_discarded_switch instead, so each
 * is counted once.
 *
 * s_ev_pending: events raised by the switch's own alert polls (T18), kept
 * for the project's next twai_port_poll_alerts().
 */
static volatile bool s_tx_block;
static struct {
    twai_message_t frame;
    uint32_t tag;
} s_ring[TWAI_PORT_SWITCH_HELD_MAX];
static uint32_t s_ring_n;
static uint32_t s_tx_failed_skip;
static uint32_t s_ev_pending;
static twai_port_switch_report_t s_switch;

/* The bound on the wait for the driver to let an aborted frame go (T9). */
#define SWITCH_ABORT_WAIT_MAX_US    1000u
#define SWITCH_ABORT_WAIT_STEP_US   10u

/*
 * T4: the wait between the transceiver's release from standby and the
 * controller's start (twai_port_install()). It is longer than the longest time
 * a supported board's transceiver takes from standby to normal mode, by its
 * datasheet:
 *   - TJA1044 (wican_pro): td(stb-norm), 7 us min, 25 us typical, 47 us max
 *     (NXP TJA1044, Rev. 7, 16 January 2023, and Rev. 5, 23 May 2016);
 *   - MCP2561/2 (wican_v3): tWAKE, 5 us min, 25 us typical, 40 us max
 *     (Microchip DS20005167C, AC characteristics, parameter 10).
 * The x2 has no standby line, so it gets no wait. A new board with a slower
 * transceiver raises both values.
 */
#define TRANSCEIVER_WAKE_MAX_US     47u
#define TRANSCEIVER_WAKE_WAIT_US    100u
_Static_assert(TRANSCEIVER_WAKE_WAIT_US > TRANSCEIVER_WAKE_MAX_US,
               "the wait must outlast the slowest transceiver's wake time");

/* ----------------------------------------------------------- helpers -- */

static bool mode_to_twai(can_port_mode_t mode, twai_mode_t *out)
{
    switch (mode)
    {
    case CAN_PORT_MODE_NORMAL:           *out = TWAI_MODE_NORMAL;      return true;
    case CAN_PORT_MODE_LISTEN_ONLY:      *out = TWAI_MODE_LISTEN_ONLY; return true;
    case CAN_PORT_MODE_NO_ACK_SELF_TEST: *out = TWAI_MODE_NO_ACK;      return true;
    }
    return false;
}

static can_port_state_t state_from_twai(twai_state_t s)
{
    switch (s)
    {
    case TWAI_STATE_STOPPED:    return CAN_PORT_STATE_STOPPED;
    case TWAI_STATE_RUNNING:    return CAN_PORT_STATE_RUNNING;
    case TWAI_STATE_BUS_OFF:    return CAN_PORT_STATE_BUS_OFF;
    case TWAI_STATE_RECOVERING: return CAN_PORT_STATE_RECOVERING;
    default:                    return CAN_PORT_STATE_DOWN;
    }
}

/* Add the rise of a driver count to a running count. Lock held. */
static void take_rise(uint32_t raw, uint32_t *base, uint32_t *total)
{
    if (raw > *base)
    {
        *total += raw - *base;
        *base = raw;
    }
}

/* The receive losses' total, from its parts (T7). Lock held. */
static void sum_rx_lost(void)
{
    s_count.rx_lost = s_count.rx_lost_queue_full + s_count.rx_lost_overrun
                      + s_count.rx_lost_restart;
}

/* Count a bus-off entry once per episode. Lock held. */
static void note_bus_off(void)
{
    if (!s_count.bus_off)
    {
        s_count.bus_off_entries++;
        s_count.bus_off = true;
    }
}

/*
 * Fold one status read into the counts, for the install it was read from.
 * Lock not held; takes it.
 */
static void fold(const twai_status_info_t *st, uint32_t gen)
{
    taskENTER_CRITICAL(&s_lock);
    if (gen == s_gen && s_installed)
    {
        take_rise(st->rx_missed_count, &s_raw.rx_missed,
                  &s_count.rx_lost_queue_full);
        take_rise(st->rx_overrun_count, &s_raw.rx_overrun,
                  &s_count.rx_lost_overrun);
        const uint32_t failed_before = s_count.tx_failed;
        take_rise(st->tx_failed_count, &s_raw.tx_failed, &s_count.tx_failed);
        /* A frame the switch aborted is counted once, at the switch (T17). */
        const uint32_t rise = s_count.tx_failed - failed_before;
        const uint32_t skip = rise < s_tx_failed_skip ? rise : s_tx_failed_skip;
        s_count.tx_failed -= skip;
        s_tx_failed_skip -= skip;
        take_rise(st->bus_error_count, &s_raw.bus_error, &s_count.bus_errors);
        take_rise(st->arb_lost_count, &s_raw.arb_lost, &s_count.arb_lost);
        sum_rx_lost();
        if (st->msgs_to_rx > s_count.rx_high_water)
        {
            s_count.rx_high_water = st->msgs_to_rx;
        }
        if (st->state == TWAI_STATE_BUS_OFF
            || st->state == TWAI_STATE_RECOVERING)
        {
            note_bus_off();
        }
        else if (st->state == TWAI_STATE_RUNNING)
        {
            s_count.bus_off = false;
        }
    }
    taskEXIT_CRITICAL(&s_lock);
}

/* A status read, folded in. Returns the driver's result. */
static esp_err_t read_status(twai_status_info_t *st)
{
    taskENTER_CRITICAL(&s_lock);
    const uint32_t gen = s_gen;
    taskEXIT_CRITICAL(&s_lock);
    const esp_err_t err = twai_get_status_info(st);
    if (err == ESP_OK)
    {
        fold(st, gen);
    }
    return err;
}

static void count_add(uint32_t *field, uint32_t n)
{
    taskENTER_CRITICAL(&s_lock);
    *field += n;
    taskEXIT_CRITICAL(&s_lock);
}

/* ------------------------------------------------------------- setup -- */

void twai_port_config_defaults(twai_port_config_t *cfg)
{
    const twai_timing_config_t t500 = TWAI_TIMING_CONFIG_500KBITS();
    memset(cfg, 0, sizeof(*cfg));
    cfg->board_port = 0;
    cfg->timing = t500;
    cfg->mode = CAN_PORT_MODE_NORMAL;
    cfg->filter.acceptance_code = 0;
    cfg->filter.acceptance_mask = 0xFFFFFFFF;
    cfg->filter.single_filter = true;
    cfg->single_shot = false;
    cfg->rx_queue_len = 64;
    cfg->tx_queue_len = 32;
    cfg->recovery = TWAI_PORT_RECOVERY_NEVER;
    cfg->drop_rtr = false;
    cfg->on_install_fail = TWAI_PORT_INSTALL_FAIL_ABORT;
    cfg->install_core = TWAI_PORT_CORE_ANY;
}

esp_err_t twai_port_setup(const twai_port_config_t *cfg)
{
    twai_mode_t m;
    twai_port_ll_build_marks();     /* R20: keep the test-only switches' marks */
#if defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK
    /* R20: keep the forced fallback's mark (below) in an image that calls
     * none of its three functions, as twai_port_ll_build_marks() keeps the
     * register files' marks: the address goes into an empty asm. */
    __asm__ volatile("" : : "r"(twai_port_force_fallback_build) : "memory");
#endif
    if (cfg == NULL || cfg->rx_queue_len == 0 || !mode_to_twai(cfg->mode, &m))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (s_installed)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (cfg->kept_driver_switch)
    {
        /* T14: only on a chip whose register file is measured for it. */
        if (!twai_port_ll_switch_supported())
        {
            return ESP_ERR_NOT_SUPPORTED;
        }
        /* T17: every frame the driver can hold must fit the record. */
        if (cfg->tx_queue_len + 1u > TWAI_PORT_SWITCH_HELD_MAX)
        {
            return ESP_ERR_INVALID_ARG;
        }
    }
    s_cfg = *cfg;
    s_timing = cfg->timing;
    s_mode = cfg->mode;
    s_filter = cfg->filter;
    s_setup = true;
    return ESP_OK;
}

/* ------------------------------------------------ the CAN core, T22 --- */

#ifndef portNUM_PROCESSORS
#error "portNUM_PROCESSORS is not defined, so T22's core check would be left out"
#endif

/*
 * T22: true if the calling task must not install the driver, because it is
 * not pinned to the core the project named. Pinned, not "running on": a task
 * with no affinity could move between this check and the interrupt's
 * allocation in twai_driver_install(). Called before anything is touched, so
 * a refused call leaves the hooks, the driver, the controller and every
 * record of the port as they were; its caller may be running beside the
 * port's owner. An image with one core has no check.
 */
static bool wrong_core(void)
{
#if portNUM_PROCESSORS > 1
    if (s_cfg.install_core != TWAI_PORT_CORE_ANY
        && xTaskGetCoreID(NULL) != s_cfg.install_core)
    {
        ESP_LOGE(TAG, "refused: the calling task is not pinned to core %d",
                 s_cfg.install_core);
        return true;
    }
#endif
    return false;
}

/* ----------------------------------------------------- install, T4 ---- */

static esp_err_t kept_switch(can_port_mode_t to, bool may_reinstall);

/* T14: the port reaches listen-only through the registers, from a driver
 * installed in normal mode. */
static bool kept_lom(can_port_mode_t mode)
{
    return s_cfg.kept_driver_switch && mode == CAN_PORT_MODE_LISTEN_ONLY;
}

/* A failed step: abort if the project chose that, otherwise report it. */
static esp_err_t install_failed(twai_port_step_t step, esp_err_t err)
{
    s_last_step = step;
    ESP_LOGE(TAG, "bring-up failed at %s: %s",
             step == TWAI_PORT_STEP_PINS    ? "pins"
             : step == TWAI_PORT_STEP_INSTALL ? "install"
             : step == TWAI_PORT_STEP_START   ? "start"
                                              : "alerts",
             esp_err_to_name(err));
    if (s_cfg.on_install_fail == TWAI_PORT_INSTALL_FAIL_ABORT)
    {
        /* As can.c's ESP_ERROR_CHECK did: the message, then a restart. */
        ESP_ERROR_CHECK(err);
    }
    return err;
}

esp_err_t twai_port_install(void)
{
    if (!s_setup)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (s_installed)
    {
        return ESP_OK;
    }
    if (wrong_core())
    {
        return TWAI_PORT_ERR_WRONG_CORE;
    }
    s_last_step = TWAI_PORT_STEP_NONE;

    /*
     * The install hook first, with this install's filter (T2): gen-inhibit
     * forces accept-all here while it owns the bus (its spec 5.1 item 2),
     * which can.c did inline.
     */
    twai_port_filter_t filter = s_filter;
    if (s_cfg.install_hook != NULL)
    {
        s_cfg.install_hook(s_cfg.hook_ctx, &filter);
    }

    twai_mode_t mode;
    if (!mode_to_twai(s_mode, &mode))
    {
        return install_failed(TWAI_PORT_STEP_INSTALL, ESP_ERR_INVALID_ARG);
    }
    if (kept_lom(s_mode))
    {
        /* T14: the driver's mode is fixed at install and gates every send. */
        mode = TWAI_MODE_NORMAL;
    }

    /* The board's pins for its port, just before the install (B5). */
    board_twai_pins_t pins;
    esp_err_t err = board_twai_pins(s_cfg.board_port, &pins);
    if (err != ESP_OK)
    {
        return install_failed(TWAI_PORT_STEP_PINS, err);
    }

    twai_general_config_t g = TWAI_GENERAL_CONFIG_DEFAULT(pins.tx, pins.rx, mode);
    g.rx_queue_len = s_cfg.rx_queue_len;
    g.tx_queue_len = s_cfg.tx_queue_len;
    const twai_filter_config_t f = {
        .acceptance_code = filter.acceptance_code,
        .acceptance_mask = filter.acceptance_mask,
        .single_filter = filter.single_filter,
    };

    err = twai_driver_install(&g, &s_timing, &f);
    if (err != ESP_OK)
    {
        return install_failed(TWAI_PORT_STEP_INSTALL, err);
    }

    /*
     * T5: from every install, whoever is using the port, so the bus-off and
     * loss events are there for the stock path too. Before 1b can.c installed
     * with none and gen-inhibit enabled TX success and failure when it armed.
     *
     * Before the start: the driver records an alert only if it is enabled when
     * it occurs, and this call clears those already recorded (IDF v5.4.2
     * twai_alert_handler(), twai_reconfigure_alerts_v2()). The controller is
     * on the bus from its start, so enabled after it, an alert raised between
     * the two would be lost. None can be raised before the start: the
     * controller is in reset mode.
     */
    err = twai_reconfigure_alerts(TWAI_PORT_ALERTS, NULL);
    if (err != ESP_OK)
    {
        (void)twai_driver_uninstall();
        return install_failed(TWAI_PORT_STEP_ALERTS, err);
    }

    /*
     * T4: the transceiver is awake before the start, so the controller looks
     * for an idle bus with the transceiver in normal mode (VALIDATION.md T4
     * has the measurement).
     *
     * The transmitter is on from here to the start. The controller is in
     * reset mode until twai_start() (IDF v5.4.2 twai_driver_install_v2()),
     * where it transmits nothing, error signals included ("Reset Mode" in the
     * TWAI chapters of the ESP32-C3 TRM v1.4 and the ESP32-S3 TRM v1.8); the
     * peripheral's reset and the TX pin's routing are inside the install, with
     * the transceiver still in standby.
     *
     * Not for a kept-driver port whose recorded mode is listen-only: its driver
     * starts in normal mode, so the transceiver stays in standby until the switch
     * below (T14). "Not supported" is a board with no standby line: no wait.
     */
    const bool released = !kept_lom(s_mode);
    if (released && board_can_standby(s_cfg.board_port, false) == ESP_OK)
    {
        esp_rom_delay_us(TRANSCEIVER_WAKE_WAIT_US);
    }
    err = twai_start();
    if (err != ESP_OK)
    {
        if (released)
        {
            (void)board_can_standby(s_cfg.board_port, true);
        }
        (void)twai_driver_uninstall();
        return install_failed(TWAI_PORT_STEP_START, err);
    }

    taskENTER_CRITICAL(&s_lock);
    s_gen++;
    memset(&s_raw, 0, sizeof(s_raw));
    s_count.bus_off = false;
    s_count.bring_ups++;
    s_tx_failed_held = false;
    s_ring_n = 0;
    s_tx_failed_skip = 0;
    s_tx_block = kept_lom(s_mode);
    s_installed = true;
    taskEXIT_CRITICAL(&s_lock);

    /*
     * A kept-driver port whose recorded mode is listen-only is switched there
     * now, with the transceiver still in standby, so the controller is never on
     * the bus in normal mode. Nothing has been sent, so nothing is held.
     */
    if (kept_lom(s_mode))
    {
        err = kept_switch(CAN_PORT_MODE_LISTEN_ONLY, false);
        if (err != ESP_OK)
        {
            ESP_LOGE(TAG, "bring-up: the switch to listen-only failed: %s",
                     esp_err_to_name(err));
            return err;
        }
        /* Normal operation. "Not supported" is a board with no standby line. */
        (void)board_can_standby(s_cfg.board_port, false);
    }
    return ESP_OK;
}

/* ---------------------------------------------------- teardown, T3 ---- */

/*
 * The teardown. count_tx false: the frames the driver holds are not counted
 * as tx_discarded_teardown, because the kept-driver switch's fallback has
 * already counted them as frames discarded at a switch (T17: each frame
 * once). Every other caller counts them.
 */
static esp_err_t teardown(bool count_tx)
{
    /*
     * The pre-teardown hook first, every time (T3, can_port C5): gen-inhibit's
     * worker quiesce, which can.c's can_disable() called inline. Even with the
     * port down, because the stock disable runs it whatever the bus state.
     */
    if (s_cfg.pre_teardown != NULL)
    {
        s_cfg.pre_teardown(s_cfg.hook_ctx);
    }
    if (!s_installed)
    {
        return ESP_OK;
    }

    twai_status_info_t st;
    esp_err_t err = read_status(&st);
    if (err != ESP_OK)
    {
        ESP_LOGE(TAG, "teardown: the controller's state will not read: %s",
                 esp_err_to_name(err));
        return err;
    }
    if (st.state == TWAI_STATE_RECOVERING)
    {
        /*
         * Neither stop nor uninstall is allowed while recovering, and the 128
         * bus-free occurrences cannot be hurried. Refused, still installed and
         * saying so: can.c marked the bus off here with the driver still
         * installed, and the next install then failed on it.
         */
        ESP_LOGW(TAG, "teardown refused: the controller is recovering from bus-off");
        return ESP_ERR_INVALID_STATE;
    }

    (void)board_can_standby(s_cfg.board_port, true);

    /*
     * THE QUEUES A TEARDOWN DISCARDS (T4), counted just before they go.
     * twai_stop() empties the TX queue and twai_driver_uninstall() the RX
     * queue (IDF v5.4.1 and v5.4.2 twai.c, twai_stop_v2() and the driver
     * object's free), so TX is read before the stop and RX after it, when
     * the stopped controller can receive no more. Booked only once the
     * uninstall has succeeded.
     */
    const uint32_t tx_gone = count_tx ? st.msgs_to_tx : 0u;
    uint32_t rx_gone = st.msgs_to_rx;
    if (st.state == TWAI_STATE_RUNNING)
    {
        err = twai_stop();
        if (err != ESP_OK)
        {
            ESP_LOGE(TAG, "teardown: stop refused: %s", esp_err_to_name(err));
            (void)board_can_standby(s_cfg.board_port, false);
            return err;
        }
        if (read_status(&st) == ESP_OK)
        {
            rx_gone = st.msgs_to_rx;
        }
    }

    err = twai_driver_uninstall();
    if (err != ESP_OK)
    {
        ESP_LOGE(TAG, "teardown: uninstall refused: %s", esp_err_to_name(err));
        /* Still installed, so the transceiver comes back out of standby, as
         * when the stop is refused. */
        (void)board_can_standby(s_cfg.board_port, false);
        return err;
    }
#if defined(TWAI_PORT_ABORT_IN_ARBITRATION) && TWAI_PORT_ABORT_IN_ARBITRATION
    twai_port_ll_arb_gone();            /* T23, test only: its frame went with the driver */
#endif

    taskENTER_CRITICAL(&s_lock);
    s_count.tx_discarded_teardown += tx_gone;
    s_count.rx_discarded_teardown += rx_gone;
    s_count.bus_off = false;
    s_installed = false;
    s_gen++;
    taskEXIT_CRITICAL(&s_lock);
    return ESP_OK;
}

esp_err_t twai_port_teardown(void)
{
    return teardown(true);
}

bool twai_port_is_installed(void)
{
    return s_installed;
}

twai_port_step_t twai_port_last_step(void)
{
    return s_last_step;
}

/* --------------------------------------- the kept-driver switch, T14 -- */

/* Take the alerts, keeping the events for the project's next poll (T18). */
static uint32_t switch_poll(void)
{
    const uint32_t ev = twai_port_poll_alerts();
    taskENTER_CRITICAL(&s_lock);
    s_ev_pending |= ev;
    taskEXIT_CRITICAL(&s_lock);
    return ev;
}

#if defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK
/*
 * T20, TEST ONLY: THE FORCED FALLBACK (TWAI_PORT_FORCE_FALLBACK, never in
 * a release image, shared/tools R20). The bench cannot make T17's wait run
 * out, so a project's measurement build arms the next n switches to
 * listen-only that reach step 2 with twai_port_force_fallback(n). In an
 * armed switch only the trigger is forced: switch_empty_buffer() runs its
 * count, its clear, its abort and its wait as always, but does not end the
 * wait when the frame is gone, so the wait runs its full bound and reports
 * it ran out. With nothing held there is no abort and no wait. The
 * fallback that follows is the real one, switch_reinstall(). A head frame
 * that completed in a forced wait is counted as held, as a real wait that
 * ran out would count it. An install's own switch (may_reinstall false) is
 * never forced and takes no arming. Each forced fallback is counted in
 * s_forced and not in switch_fallbacks, so it is never read as a real one
 * (T20, T7).
 */
static uint32_t s_force_left;   /* switches still to force */
static uint32_t s_forced;       /* forced fallbacks so far */
static bool s_force_now;        /* the switch running is forced */

/* The mark R20's row for this switch names; twai_port_setup() keeps it. */
const char twai_port_force_fallback_build[] =
    "vtrux/twai_port: forced fallback build (TWAI_PORT_FORCE_FALLBACK)";

void twai_port_force_fallback(uint32_t n)
{
    taskENTER_CRITICAL(&s_lock);
    s_force_left = n;
    taskEXIT_CRITICAL(&s_lock);
}

uint32_t twai_port_force_left(void)
{
    taskENTER_CRITICAL(&s_lock);
    const uint32_t n = s_force_left;
    taskEXIT_CRITICAL(&s_lock);
    return n;
}

uint32_t twai_port_forced_fallbacks(void)
{
    taskENTER_CRITICAL(&s_lock);
    const uint32_t n = s_forced;
    taskEXIT_CRITICAL(&s_lock);
    return n;
}

/* Take one arming for the switch about to run step 2. */
static void force_take(bool may_reinstall)
{
    taskENTER_CRITICAL(&s_lock);
    s_force_now = may_reinstall && s_force_left > 0;
    if (s_force_now)
    {
        s_force_left--;
    }
    taskEXIT_CRITICAL(&s_lock);
}

/* A forced switch falls back: counted apart, and the next switch is not
 * forced unless armed. */
static void force_done(void)
{
    taskENTER_CRITICAL(&s_lock);
    s_force_now = false;
    s_forced++;
    taskEXIT_CRITICAL(&s_lock);
}
#define FORCED_NOW() (s_force_now)
#else
#define FORCED_NOW() (false)
#endif

/*
 * T17 WITH NOTHING HELD (Q201, a draft until the user's yes). An abort of the
 * project's can have freed the buffer with its frame still going out: the
 * driver then holds nothing, and reset mode would cut that frame. So the
 * step waits, in the same bound, while the buffer reads "transmitting". There
 * is no abort command, and nothing is counted: no frame of ours is left.
 * Not called when no frame was sent since the install: TS = 1 then means that
 * the controller waits for an idle bus, and there is no frame to cut.
 * The bus state for T21 is from a read after the buffer read that ends the
 * wait, so a frame that ends in bus-off just before that read is seen.
 * Returns false if the wait ran out, for the fallback.
 */
static bool switch_wait_wire(twai_port_switch_report_t *rep, bool *ended_bus_off)
{
    twai_status_info_t st;
    const int64_t t0 = esp_timer_get_time();
    while (twai_port_ll_buf_state() == TWAI_PORT_BUF_TRANSMITTING)
    {
        const int64_t waited = esp_timer_get_time() - t0;
        *ended_bus_off = read_status(&st) == ESP_OK && st.state != TWAI_STATE_RUNNING;
        rep->abort_wait_us = (waited <= 0) ? 0u
                           : (waited >= (int64_t)UINT32_MAX) ? UINT32_MAX
                           : (uint32_t)waited;
        if (waited >= SWITCH_ABORT_WAIT_MAX_US)
        {
            rep->abort_timed_out = true;
            return false;
        }
        esp_rom_delay_us(SWITCH_ABORT_WAIT_STEP_US);
    }
    *ended_bus_off = read_status(&st) == ESP_OK && st.state != TWAI_STATE_RUNNING;
    return true;
}

/*
 * T17, AT A SWITCH TO LISTEN-ONLY: the frames the driver holds are removed
 * while the controller is still in normal mode, with sends already refused,
 * so reset mode then meets an empty transmit buffer (the user's ruling,
 * 2026-11-28). Reset mode entered while the frame is in transmission
 * (TS = 1) drops it with no transmit interrupt, and ESP-IDF v5.4.2's driver
 * then counts it for good: later sends wait behind it, and each later
 * switch counts it again (T19 run bench_t19_78e019b8).
 *
 * The steps: the driver's count, the queue cleared, then the frame in the
 * buffer aborted in any state and waited for. A frame awaiting is freed at
 * once; one in transmission at the attempt's end. On the S3 an abort met
 * with TS = 1 can have no effect, and a frame that then loses arbitration
 * is resent (below). So during the wait, while the driver holds a frame,
 * the abort is issued again at each read with TS = 0, and the wait goes on
 * while TS = 1 (the user's ruling, 2026-11-29, as gen-inhibit spec 5.2
 * item 4 does). With TBS = 1 and the driver still counting a frame, the
 * abort again has nothing to remove.
 *
 * THE COUNT. msgs_to_tx, read just before the clear, is every frame the
 * driver holds, the one in the buffer included. After the clear it holds
 * only that one. The frames removed are the count, less that frame if it
 * was sent. A frame that completes between the count and the clear, a
 * window of a few microseconds, is counted as removed though it was sent:
 * the driver does not say what its clear removed.
 *
 * SENT OR REMOVED. The driver's report cannot tell: the abort sets TCS
 * (v5.4.2 hal/esp32s3 twai_ll.h:261-262), so the driver reports an aborted
 * frame as TX_SUCCESS and counts no failure (twai.c:183-187), as measured
 * on the C3 for a frame awaiting (2026-09-27, reverse-it
 * projects/vtrux/notes/artifacts/gen-inhibit/runs/txabort_full.json). So
 * the port goes by the buffer's state the abort met:
 *   - awaiting: counted as removed by the abort. The frame can start between
 *     the read and the command, and can then be sent: a known limit;
 *   - empty: it had ended before the abort: sent, unless the driver counted
 *     a failure (single-shot);
 *   - in transmission: the attempt runs to its end. Sent only if the driver
 *     counted no failure, no bus error and no lost arbitration in the wait,
 *     and TEC, read with the count and after the wait's last buffer read,
 *     fell or stayed at 0. A success lowers TEC by 1 (to no less than
 *     0); a failed attempt raises it by 8, or leaves it as it was when
 *     error-passive and nobody acknowledges (ISO 11898-1's exception). The
 *     bus error alone is not enough on the S3: in T19 run
 *     bench_t19_f5e2b589's switchloop-noack the driver counted 1 bus error
 *     over 20 switches whose head attempt nobody acknowledged, while TEC
 *     rose by 8 at each. A failed attempt that leaves TEC at 0, a stuff
 *     error in arbitration, is counted as sent: a known limit.
 *     An attempt that loses arbitration is either removed by the abort and
 *     reported as a success, or resent as if no abort had been issued (T19
 *     run bench_probe_35b59913 on the S3, phase contend, an abort with
 *     TS = 1: 3 of 78 frames lost, then aborted out; 6 of 78 still in the
 *     buffer 20 ms later). The abort again removes such a frame at the
 *     first read with TS = 0 (phase retry, which issues it so, removed 78
 *     of 78 in that run). A frame resent that wins arbitration before such
 *     a read is sent, but the port cannot tell it from one aborted out, so
 *     it counts it as removed. A bus error or a lost arbitration counted
 *     between the count and the abort is taken as the head's too, so the
 *     doubt falls on "removed". A frame that reads TS = 1 at every read of
 *     the wait leaves the wait to run out.
 * A failure the driver counts for a removed frame is not counted again
 * (s_tx_failed_skip, fold()), and neither its transmit-failed nor its
 * transmit-success event is passed up.
 *
 * THE WAIT, until the driver holds no frame and the buffer reads empty
 * (TBS = 1 with TS = 0), is elapsed time from esp_timer, not a sum of its
 * steps: it runs on a task with interrupts on, so an interrupt or another task can run
 * between steps, and the status read takes time of its own. abort_wait_us is
 * T19's evidence for T16 and T17 (the charge-interposer reviewer,
 * 2026-11-28), and the 1 ms bound is 1 ms of elapsed time. Both are read
 * just after each status read, from just after the abort.
 *
 * THE LAST STATUS READ comes after the buffer read that ends the wait. The
 * driver can hold no frame while that frame is still going out (Q201), so it
 * can fail, lose or take the controller to bus-off after the status read of
 * the same turn. The errors, TEC and the bus state are from this last read.
 *
 * `recorded` is s_ring_n with sends refused. Fills held, head_aborted,
 * head_sent, abort_wait_us, abort_timed_out and driver_tx_stuck. Returns
 * false if the wait ran out; the frame in the buffer is then still in held.
 * `ended_bus_off`: the step's last status read, the first one when no frame
 * was sent since the install, found the driver not running (bus-off or
 * recovering), for T21.
 */
static bool switch_empty_buffer(twai_port_switch_report_t *rep,
                                uint32_t recorded, bool *ended_bus_off)
{
    twai_status_info_t st;
    memset(&st, 0, sizeof(st));
    const bool first_read = read_status(&st) == ESP_OK;
    *ended_bus_off = first_read && st.state != TWAI_STATE_RUNNING;
    uint32_t held = first_read ? st.msgs_to_tx : 0u;
    const uint32_t bus_errors_before = st.bus_error_count;
    const uint32_t arb_lost_before = st.arb_lost_count;
    const uint32_t tec_before = st.tx_error_counter;
    if (held > recorded)
    {
        held = recorded;    /* cannot happen with sends from one task */
    }
    (void)twai_clear_transmit_queue();
    rep->held = held;
    if (held == 0)
    {
#if defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK
        if (s_force_now)
        {
            return false;   /* T20: the fallback, without the wait */
        }
#endif
        /* No frame since the install: nothing to wait for (above). */
        return recorded == 0 || switch_wait_wire(rep, ended_bus_off);
    }

    /* The events up to the abort, kept for the project (T18), so the head
     * frame's own events can be told from them. */
    (void)switch_poll();
    const uint32_t head_events = TWAI_PORT_EV_TX_FAILED | TWAI_PORT_EV_TX_SUCCESS;
    taskENTER_CRITICAL(&s_lock);
    const bool failed_was_held = s_tx_failed_held;
    const uint32_t events_were = s_ev_pending & head_events;
    s_tx_failed_skip++;
    const uint32_t skip_armed = s_tx_failed_skip;
    taskEXIT_CRITICAL(&s_lock);

    const twai_port_buf_t seen = twai_port_ll_abort();
    const int64_t t0 = esp_timer_get_time();
    int64_t waited = 0;
    bool gone = false;
    bool buf_empty = false;
    for (;;)
    {
        const bool read = read_status(&st) == ESP_OK;
        *ended_bus_off = read && st.state != TWAI_STATE_RUNNING;
        /* While the driver holds a frame, the abort again at each read with
         * TS = 0 (twai_port_ll_reabort()); with TS = 1, the wait. */
        buf_empty = ((read && st.msgs_to_tx > 0) ? twai_port_ll_reabort()
                                                 : twai_port_ll_buf_state())
                    == TWAI_PORT_BUF_EMPTY;
        waited = esp_timer_get_time() - t0;
        if (read && st.msgs_to_tx == 0 && buf_empty && !FORCED_NOW())
        {
            gone = true;
            (void)read_status(&st);     /* the last status read, above */
            *ended_bus_off = st.state != TWAI_STATE_RUNNING;
            break;
        }
        if (waited >= SWITCH_ABORT_WAIT_MAX_US)
        {
            break;
        }
        esp_rom_delay_us(SWITCH_ABORT_WAIT_STEP_US);
    }
    rep->abort_wait_us = (waited <= 0) ? 0u
                       : (waited >= (int64_t)UINT32_MAX) ? UINT32_MAX
                       : (uint32_t)waited;

    /* The head frame's transmit-failed or transmit-success alert: with sends
     * refused and the queue empty, only the frame in the buffer can raise
     * either. */
    (void)switch_poll();
    /* All three from the last status read. The driver's two counts only rise.
     * A success lowers TEC by 1 or leaves it at 0 (see SENT OR REMOVED above). */
    const bool bus_error = st.bus_error_count != bus_errors_before;
    const bool arb_lost = st.arb_lost_count != arb_lost_before;
    const bool tec_says_sent = st.tx_error_counter < tec_before
                               || (tec_before == 0 && st.tx_error_counter == 0);
    taskENTER_CRITICAL(&s_lock);
    const bool failed = s_tx_failed_skip < skip_armed;  /* fold() took it */
    rep->head_sent = gone && !failed
                     && (seen == TWAI_PORT_BUF_EMPTY
                         || (seen == TWAI_PORT_BUF_TRANSMITTING && !bus_error
                             && !arb_lost && tec_says_sent));
    rep->head_aborted = !rep->head_sent && (gone || failed);
    if (rep->head_aborted)
    {
        s_ev_pending = (s_ev_pending & ~head_events) | events_were;
        s_tx_failed_held = failed_was_held;
    }
    if (gone && !failed && s_tx_failed_skip > 0)
    {
        s_tx_failed_skip--;     /* no failure was counted to take off */
    }
    taskEXIT_CRITICAL(&s_lock);

    if (rep->head_sent)
    {
        rep->held--;
    }
    rep->abort_timed_out = !gone;
    rep->driver_tx_stuck = !gone && st.msgs_to_tx > 0 && buf_empty;
    return gone;
}

/*
 * T17: count the frames removed, once, and hand each back, oldest first:
 * the frame in the buffer, then the queue in order. They are the newest
 * `held` of the `recorded` frames sent.
 */
static void switch_hand_back(uint32_t held, uint32_t recorded)
{
    taskENTER_CRITICAL(&s_lock);
    s_count.tx_discarded_switch += held;
    taskEXIT_CRITICAL(&s_lock);
    if (s_cfg.switch_discard != NULL)
    {
        for (uint32_t i = 0; i < held; i++)
        {
            const uint32_t k = (recorded - held + i) % TWAI_PORT_SWITCH_HELD_MAX;
            s_cfg.switch_discard(s_cfg.hook_ctx, &s_ring[k].frame, s_ring[k].tag);
        }
    }
}

/*
 * The switch was not made: the controller stays in normal mode, and the
 * driver keeps the frame in the buffer and goes on counting it, so only the
 * queue's frames are counted and handed back. A failure the driver never
 * counted is not taken off a later one.
 */
static esp_err_t switch_not_made(twai_port_switch_report_t *rep,
                                 uint32_t recorded, esp_err_t err)
{
    s_tx_block = kept_lom(s_mode);
    taskENTER_CRITICAL(&s_lock);
    s_tx_failed_skip = 0;
    taskEXIT_CRITICAL(&s_lock);
    if (!rep->head_aborted && rep->held > 0)
    {
        rep->held--;
    }
    rep->result = err;
    s_switch = *rep;
    switch_hand_back(rep->held, recorded);
    return err;
}

/*
 * THE FALLBACK (the user's T17 ruling, 2026-11-28): the buffer did not
 * empty within the bound, so the switch goes T4's way: a teardown, then an
 * install in normal mode, which switches to listen-only again with nothing
 * held, before the transceiver leaves standby, as an install in listen-only
 * does. The teardown runs the pre-teardown hook, as every teardown does
 * (T3). The frames removed, the one in the buffer included, are counted
 * here as discarded at the switch, so the teardown does not count them
 * again (T17: each frame once); a failure the driver counts for that frame
 * before the teardown is skipped. The report is this switch's, with the
 * reset-mode entry and T15's read-back of the install's switch.
 */
static esp_err_t switch_reinstall(twai_port_switch_report_t *rep,
                                  uint32_t recorded)
{
    rep->reinstalled = true;
#if defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK
    if (s_force_now)
    {
        force_done();       /* T20: counted apart, never as a real one */
    }
    else
#endif
    count_add(&s_count.switch_fallbacks, 1u);      /* T7 */
    esp_err_t err = teardown(false);
    if (err != ESP_OK)
    {
        return switch_not_made(rep, recorded, err);
    }
    s_mode = CAN_PORT_MODE_LISTEN_ONLY;
    err = twai_port_install();
    if (err == ESP_OK)
    {
        rep->status_at_reset = s_switch.status_at_reset;
        rep->buf_at_reset = s_switch.buf_at_reset;
        rep->rec_written = s_switch.rec_written;
        rep->rec_read_back = s_switch.rec_read_back;
        rep->tec_read_back = s_switch.tec_read_back;
    }
    rep->result = err;
    s_switch = *rep;
    switch_hand_back(rep->held, recorded);
    return err;
}

/*
 * THE KEPT-DRIVER SWITCH (T14 to T18), between normal and listen-only, with
 * the driver installed and kept. The steps are listed at twai_port_set_mode()
 * in twai_port.h. The record changes only once the switch has run.
 * may_reinstall: the fallback is allowed (twai_port_set_mode()); an
 * install's own switch, with nothing sent, does not nest one.
 */
static esp_err_t kept_switch(can_port_mode_t to, bool may_reinstall)
{
    twai_port_switch_report_t rep;
    memset(&rep, 0, sizeof(rep));
    rep.seq = s_switch.seq + 1u;
    rep.to_mode = to;
    const bool to_lom = (to == CAN_PORT_MODE_LISTEN_ONLY);

    twai_status_info_t st;
    esp_err_t err = read_status(&st);
    if (err == ESP_OK && st.state != TWAI_STATE_RUNNING)
    {
        err = ESP_ERR_INVALID_STATE;    /* bus-off or recovering */
        rep.refused_bus_off = true;     /* T21, before the wait */
    }
    if (err != ESP_OK)
    {
        rep.result = err;
        s_switch = rep;
        return err;
    }

    uint32_t recorded = 0;
    if (to_lom)
    {
        s_tx_block = true;      /* step 1: every send refused from here */
        taskENTER_CRITICAL(&s_lock);
        recorded = s_ring_n;
        taskEXIT_CRITICAL(&s_lock);
        /* Step 2, T17: the queue cleared and the buffer emptied, still in
         * normal mode; if the buffer does not empty, the fallback. */
#if defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK
        force_take(may_reinstall);
#endif
        bool ended_bus_off = false;
        const bool emptied = switch_empty_buffer(&rep, recorded, &ended_bus_off);
        /* T21: with recovery never, a controller found bus-off when step 2
         * ends refuses the switch, whether the buffer emptied or not, and
         * nothing falls back: the fallback's teardown and install would
         * recover it. The switch is not made, as for a refused fallback. */
        if (ended_bus_off && s_cfg.recovery == TWAI_PORT_RECOVERY_NEVER)
        {
            rep.refused_bus_off = true;
            return switch_not_made(&rep, recorded, ESP_ERR_INVALID_STATE);
        }
        if (!emptied)
        {
            return may_reinstall
                   ? switch_reinstall(&rep, recorded)
                   : switch_not_made(&rep, recorded, ESP_ERR_TIMEOUT);
        }
    }

    /*
     * Step 3, THE PLACE FOR T16, the switch's placement in the inter-frame
     * gap: HELD by the user (2026-11-27) until T13's no-acknowledge
     * measurements report on the C3 and the S3. No wait for the gap here:
     * reset mode is entered at once, and the status register just before it
     * is reported (status_at_reset, buf_at_reset). On the way to
     * listen-only, step 2 has emptied the buffer by now.
     */
    twai_port_ll_entry_t entry;
    twai_port_ll_switch_enter(&entry);
    rep.status_at_reset = entry.status;
    rep.buf_at_reset = entry.buf;

    /* Step 4, T18: the controller sends no more, so this poll takes every
     * bus error up to the switch. */
    (void)switch_poll();

    /* Step 5, T15: REC 128 into listen-only, 0 out of it, read back. */
    rep.rec_written = to_lom ? 128u : 0u;
    twai_port_ll_switch_leave(to_lom, rep.rec_written,
                              &rep.rec_read_back, &rep.tec_read_back);

    s_mode = to;
    if (!to_lom)
    {
        s_tx_block = false;
    }
    rep.result = ESP_OK;
    s_switch = rep;
    /* Step 6, T17: the frames removed, handed back once the switch is made,
     * so the project's hook does not hold the controller in normal mode. */
    if (to_lom)
    {
        switch_hand_back(rep.held, recorded);
    }
    if (rep.rec_read_back != rep.rec_written)
    {
        ESP_LOGW(TAG, "switch: REC written %u, read back %u",
                 (unsigned)rep.rec_written, (unsigned)rep.rec_read_back);
    }
    return ESP_OK;
}

esp_err_t twai_port_last_switch(twai_port_switch_report_t *out)
{
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (!s_cfg.kept_driver_switch)
    {
        return ESP_ERR_NOT_SUPPORTED;
    }
    *out = s_switch;
    return ESP_OK;
}

/* --------------------------------------------- mode and settings, T4 -- */

/* T14: a change the kept-driver switch makes, rather than T4. */
static bool kept_change(can_port_mode_t from, can_port_mode_t to)
{
    const bool from_kept = from == CAN_PORT_MODE_NORMAL
                           || from == CAN_PORT_MODE_LISTEN_ONLY;
    const bool to_kept = to == CAN_PORT_MODE_NORMAL
                         || to == CAN_PORT_MODE_LISTEN_ONLY;
    return s_cfg.kept_driver_switch && from_kept && to_kept;
}

esp_err_t twai_port_set_mode(can_port_mode_t mode)
{
    twai_mode_t m;
    if (!mode_to_twai(mode, &m))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (mode == s_mode)
    {
        return ESP_OK;
    }
    if (!s_installed)
    {
        s_mode = mode;
        return ESP_OK;
    }
    if (wrong_core())
    {
        return TWAI_PORT_ERR_WRONG_CORE;
    }
    if (kept_change(s_mode, mode))
    {
        return kept_switch(mode, true);
    }
    /* The new mode is recorded only once the teardown has succeeded. */
    const esp_err_t err = twai_port_teardown();
    if (err != ESP_OK)
    {
        return err;
    }
    s_mode = mode;
    return twai_port_install();
}

can_port_mode_t twai_port_mode(void)
{
    return s_mode;
}

static bool same_settings(const twai_timing_config_t *timing,
                          can_port_mode_t mode,
                          const twai_port_filter_t *filter)
{
    return timing->clk_src == s_timing.clk_src
           && timing->quanta_resolution_hz == s_timing.quanta_resolution_hz
           && timing->brp == s_timing.brp
           && timing->tseg_1 == s_timing.tseg_1
           && timing->tseg_2 == s_timing.tseg_2
           && timing->sjw == s_timing.sjw
           && timing->triple_sampling == s_timing.triple_sampling
           && mode == s_mode
           && filter->acceptance_code == s_filter.acceptance_code
           && filter->acceptance_mask == s_filter.acceptance_mask
           && filter->single_filter == s_filter.single_filter;
}

esp_err_t twai_port_configure(const twai_timing_config_t *timing,
                              can_port_mode_t mode,
                              const twai_port_filter_t *filter)
{
    twai_mode_t m;
    if (timing == NULL || filter == NULL || !mode_to_twai(mode, &m))
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (same_settings(timing, mode, filter))
    {
        return ESP_OK;
    }
    const bool was_up = s_installed;
    if (was_up)
    {
        if (wrong_core())
        {
            return TWAI_PORT_ERR_WRONG_CORE;
        }
        const esp_err_t err = twai_port_teardown();
        if (err != ESP_OK)
        {
            return err;
        }
    }
    s_timing = *timing;
    s_mode = mode;
    s_filter = *filter;
    return was_up ? twai_port_install() : ESP_OK;
}

/* -------------------------------------------------- receive and send -- */

esp_err_t twai_port_receive(twai_message_t *out, TickType_t wait)
{
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (!s_installed)
    {
        return ESP_ERR_INVALID_STATE;
    }
    /*
     * At most `wait` in all (T9), remote frames dropped included: a dropped
     * one shortens what is left of the wait rather than starting it again.
     */
    const TickType_t start = xTaskGetTickCount();
    TickType_t left = wait;
    for (;;)
    {
        const esp_err_t err = twai_receive(out, left);
        if (err != ESP_OK)
        {
            return err;
        }
        if (!(s_cfg.drop_rtr && out->rtr))
        {
            count_add(&s_count.rx_frames, 1);
            return ESP_OK;
        }
        if (wait != portMAX_DELAY)
        {
            const TickType_t spent = xTaskGetTickCount() - start;
            left = (spent >= wait) ? 0 : wait - spent;
        }
    }
}

esp_err_t twai_port_send(const twai_message_t *m, TickType_t wait)
{
    return twai_port_send_tagged(m, wait, 0);
}

esp_err_t twai_port_send_tagged(const twai_message_t *m, TickType_t wait,
                                uint32_t tag)
{
    if (m == NULL)
    {
        count_add(&s_count.tx_refused, 1);
        return ESP_ERR_INVALID_ARG;
    }
    if (!s_installed || s_tx_block)
    {
        /* Down, or in listen-only on a kept-driver port (T14). */
        count_add(&s_count.tx_refused, 1);
        return ESP_ERR_INVALID_STATE;
    }
    twai_message_t tx = *m;
    if (s_cfg.single_shot)
    {
        tx.ss = 1;
    }
    if (s_mode == CAN_PORT_MODE_NO_ACK_SELF_TEST)
    {
        tx.self = 1;    /* the chip's loopback: each frame sent is received */
    }
    /*
     * THE ONLY twai_transmit (T6). Waits at most what the caller gives, for
     * queue space only, never for the wire.
     */
    const esp_err_t err = twai_transmit(&tx, wait);
    if (err == ESP_OK)
    {
#if defined(TWAI_PORT_ABORT_IN_ARBITRATION) && TWAI_PORT_ABORT_IN_ARBITRATION
        twai_port_ll_arb_taken();       /* T23, test only: this frame's first abort */
#endif
        taskENTER_CRITICAL(&s_lock);
        s_count.tx_frames++;
        if (s_cfg.kept_driver_switch)
        {
            /* The record of frames sent (T17), in the driver's order. */
            const uint32_t k = s_ring_n % TWAI_PORT_SWITCH_HELD_MAX;
            s_ring[k].frame = *m;
            s_ring[k].tag = tag;
            s_ring_n++;
        }
        taskEXIT_CRITICAL(&s_lock);
    }
    else if (err == ESP_ERR_TIMEOUT || err == ESP_FAIL)
    {
        /* The queue full, or, with no queue, the one buffer busy. */
        count_add(&s_count.tx_dropped, 1);
    }
    else
    {
        count_add(&s_count.tx_refused, 1);
    }
    return err;
}

/*
 * The frames a flush discards are counted, read just before the clear (T7): a
 * deliberate discard, apart from the losses. can.c's can_flush_rx() cleared
 * them uncounted, and the stock enable flushes after every bring-up.
 */
void twai_port_flush_rx(void)
{
    if (s_installed)
    {
        twai_status_info_t st;
        const bool have = (read_status(&st) == ESP_OK);
        if (twai_clear_receive_queue() == ESP_OK && have)
        {
            count_add(&s_count.rx_flushed, st.msgs_to_rx);
        }
    }
}

/* ---------------------------------------------------------- alerts, T5 -- */

uint32_t twai_port_poll_alerts(void)
{
    if (!s_installed)
    {
        return 0;
    }
    /* Events a kept-driver switch's own polls took (T18), passed up now. */
    taskENTER_CRITICAL(&s_lock);
    uint32_t ev = s_ev_pending;
    s_ev_pending = 0;
    taskEXIT_CRITICAL(&s_lock);

    uint32_t alerts = 0;
    if (twai_read_alerts(&alerts, 0) != ESP_OK || alerts == 0)
    {
        return ev;
    }

    if (alerts & TWAI_ALERT_TX_SUCCESS)    { ev |= TWAI_PORT_EV_TX_SUCCESS; }
    if (alerts & TWAI_ALERT_BUS_ERROR)     { ev |= TWAI_PORT_EV_BUS_ERROR; }
    if (alerts & TWAI_ALERT_RX_QUEUE_FULL) { ev |= TWAI_PORT_EV_RX_QUEUE_FULL; }
    if (alerts & TWAI_ALERT_TX_FAILED)
    {
        ev |= TWAI_PORT_EV_TX_FAILED;
        taskENTER_CRITICAL(&s_lock);
        s_tx_failed_held = true;    /* until the project takes it */
        taskEXIT_CRITICAL(&s_lock);
    }
    if (alerts & TWAI_ALERT_BUS_OFF)
    {
        ev |= TWAI_PORT_EV_BUS_OFF;
        taskENTER_CRITICAL(&s_lock);
        note_bus_off();
        taskEXIT_CRITICAL(&s_lock);
        if (s_cfg.recovery == TWAI_PORT_RECOVERY_AUTO)
        {
            /*
             * Count what recovery is about to discard, before it does (T7):
             * twai_initiate_recovery() empties the TX queue, and those frames
             * were queued, so they are in no other count.
             */
            twai_status_info_t st;
            if (read_status(&st) == ESP_OK)
            {
                count_add(&s_count.tx_discarded_bus_off, st.msgs_to_tx);
            }
            const esp_err_t err = twai_initiate_recovery();
            if (err != ESP_OK)
            {
                ESP_LOGW(TAG, "bus-off recovery would not start: %s",
                         esp_err_to_name(err));
            }
        }
    }
    return ev;
}

bool twai_port_take_tx_failed(void)
{
    taskENTER_CRITICAL(&s_lock);
    const bool held = s_tx_failed_held;
    s_tx_failed_held = false;
    taskEXIT_CRITICAL(&s_lock);
    return held;
}

void twai_port_service(void)
{
    if (!s_installed)
    {
        return;
    }
    (void)twai_port_poll_alerts();
    twai_status_info_t st;
    if (read_status(&st) != ESP_OK)
    {
        return;
    }
    /*
     * Recovery done: the controller waits STOPPED until it is started. The
     * start resets the receive queue (IDF v5.4.1 and v5.4.2 twai_start_v2()),
     * and the frames waiting in it, read just above with the controller
     * stopped, were received and never delivered: receive losses, a part of
     * their own (T7).
     */
    if (s_cfg.recovery == TWAI_PORT_RECOVERY_AUTO
        && st.state == TWAI_STATE_STOPPED)
    {
        if (twai_start() == ESP_OK)
        {
            taskENTER_CRITICAL(&s_lock);
            s_count.rx_lost_restart += st.msgs_to_rx;
            sum_rx_lost();
            s_count.bus_off = false;    /* the episode is over */
            taskEXIT_CRITICAL(&s_lock);
        }
    }
}

/* ---------------------------------------------------------- status, T7 -- */

esp_err_t twai_port_status(can_port_status_t *out)
{
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    twai_status_info_t st;
    bool have = false;
    if (s_installed)
    {
        const esp_err_t err = read_status(&st);
        if (err != ESP_OK)
        {
            return err;
        }
        have = true;
    }

    taskENTER_CRITICAL(&s_lock);
    *out = s_count;
    taskEXIT_CRITICAL(&s_lock);

    out->rx_lost_is_bound = false;  /* the driver counts per frame */
    out->rx_queue_len = s_cfg.rx_queue_len;
    if (have)
    {
        out->state = state_from_twai(st.state);
        out->tx_pending = st.msgs_to_tx;
        out->rx_waiting = st.msgs_to_rx;
        out->tec = st.tx_error_counter;
        out->rec = st.rx_error_counter;
        if (s_cfg.kept_driver_switch)
        {
            /* T15: the driver reads 0 for both in listen-only, and on a
             * kept-driver port it believes it is in normal mode anyway. */
            twai_port_ll_counters(&out->tec, &out->rec);
        }
    }
    else
    {
        out->state = CAN_PORT_STATE_DOWN;
        out->tx_pending = 0;
        out->rx_waiting = 0;
        out->tec = 0;
        out->rec = 0;
    }
    return ESP_OK;
}

/* ------------------------------------------------- the can_port backend -- */

static esp_err_t op_up(void *ctx)      { (void)ctx; return twai_port_install(); }
static esp_err_t op_down(void *ctx)    { (void)ctx; return twai_port_teardown(); }
static bool op_is_up(void *ctx)        { (void)ctx; return twai_port_is_installed(); }
static void op_service(void *ctx)      { (void)ctx; twai_port_service(); }
static void op_flush_rx(void *ctx)     { (void)ctx; twai_port_flush_rx(); }

static esp_err_t op_set_mode(void *ctx, can_port_mode_t mode)
{
    (void)ctx;
    return twai_port_set_mode(mode);
}

/* The stock settings, for the next bring-up; refused while up unless they
 * are the ones in effect (can_port.h). */
static esp_err_t op_configure(void *ctx, const can_port_settings_t *s)
{
    (void)ctx;
    if (s == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    const twai_port_filter_t f = {
        .acceptance_code = s->acceptance_code,
        .acceptance_mask = s->acceptance_mask,
        .single_filter = s->single_filter,
    };
    if (s_installed && !same_settings(&s->timing, s->mode, &f))
    {
        return ESP_ERR_INVALID_STATE;
    }
    return twai_port_configure(&s->timing, s->mode, &f);
}

static esp_err_t op_receive(void *ctx, twai_message_t *out, TickType_t wait)
{
    (void)ctx;
    return twai_port_receive(out, wait);
}

static esp_err_t op_send(void *ctx, const twai_message_t *m, TickType_t wait)
{
    (void)ctx;
    return twai_port_send(m, wait);
}

static esp_err_t op_status(void *ctx, can_port_status_t *out)
{
    (void)ctx;
    return twai_port_status(out);
}

const can_port_ops_t twai_port_ops = {
    .name = "TWAI",
    .up = op_up,
    .down = op_down,
    .is_up = op_is_up,
    .set_mode = op_set_mode,
    .configure = op_configure,
    .receive = op_receive,
    .send = op_send,
    .service = op_service,
    .status = op_status,
    .flush_rx = op_flush_rx,
};
