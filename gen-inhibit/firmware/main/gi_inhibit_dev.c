/*
 * gi_inhibit_dev -- the inhibit's requests, from a client's call to the worker:
 * its mode, the hold and force-inhibit (spec 3, 6.5, 6.7, 8.1). Also the log's
 * text for the core's events, which are the inhibit's. Its pieces are from
 * gen_inhibit.c (2026-12-31), as they were.
 */
#include "esp_log.h"
#include "esp_timer.h"
#include "can.h"             /* the stock CAN calls on port 0 */

#include "gm_worker.h"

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
 * THE INHIBIT'S REQUESTS (`what`): a mode change (`value` the mode, `arg` the
 * probe's offset), force-inhibit on (`value` 1) or off (0), forceinh build only
 * (6.5), or the hold on (1) or off (0), every build (6.7).
 */
typedef enum
{
    REQ_INH_MODE = 0,
    REQ_INH_FORCE,
    REQ_INH_HOLD,
} req_inhibit_t;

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
    return post_request(GM_INHIBIT, REQ_INH_MODE, mode, offset_us, ticket);
}

/*
 * Render the core's event list to the log. The core cannot log -- it has no
 * printf -- so this is where an event becomes a line. Keeping the rendering
 * here rather than in the core is what lets the host harness assert on the
 * event CODES instead of on formatted text.
 */
void report_events(const gi_events_t *ev)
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

    if (mode != GEN_INHIBIT_OFF)
    {
        const esp_err_t up = port_to(mode == GEN_INHIBIT_OBSERVE ? GM_PORT_LISTEN_ONLY
                                                                 : GM_PORT_NORMAL,
                                     (int)mode);
        if (up != ESP_OK)
        {
            return up;
        }
    }

    /*
     * RESPOND times its probe; every other mode times its inhibit frame (spec
     * 11, user 2026-10-12). Passed per arm because the mode is what decides
     * it -- see gs_t's timed_class for why this is not a setter.
     */
    new_sender((mode == GEN_INHIBIT_RESPOND) ? GS_CLASS_PROBE
                                             : GS_CLASS_INHIBIT);
    gi_events_t ev = { 0 };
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
    /* What the other modules want of the port: OFF in an image without any. */
    const gm_port_mode_t others = gm_others_wish(&s_core, GM_INHIBIT);
    if (mode == GEN_INHIBIT_OBSERVE && others == GM_PORT_NORMAL)
    {
        return ESP_ERR_NOT_SUPPORTED;                   /* engine monitor M8.4 */
    }
    if ((s_wstate == GI_WORKER_IDLE || (others != GM_PORT_OFF && s_core.mode == GI_OFF))
        && mode == GEN_INHIBIT_OFF)
    {
        return ESP_OK;                                  /* row 3 */
    }
    const esp_err_t r = apply_mode(mode, offset_us);   /* rows 1, 2, 5, 6 */
    /* A reinstall that failed took the bus from an armed module too. */
    if (others != GM_PORT_OFF && !can_is_enabled())
    {
        gm_bus_lost(&s_core, GM_INHIBIT, GI_SELF_OFF_NONE);
    }
    /*
     * A refused arm from IDLE (row 2), and a refused re-arm after its teardown
     * (row 5, gen_inhibit_quiesce()'s worker branch), leave the core OFF. That
     * is IDLE.
     */
    settle_bus();
    return r;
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

/* A request for the inhibit, by what it asks. */
esp_err_t inh_apply(uint8_t what, uint32_t value, uint32_t arg)
{
#if GI_FORCE_INHIBIT
    if (what == REQ_INH_FORCE)
    {
        return gi_set_force_inhibit(&s_core, value);
    }
#endif
    if (what == REQ_INH_HOLD)
    {
        return apply_hold(value != 0);
    }
    return apply_mode_request((gen_inhibit_mode_t)value, arg);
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

/* ---------------------------------------------------------------- hold -- */

/*
 * SPEC 6.7, THE HOLD (user, 2026-12-16, Q99 to Q104), every build.
 *
 * Posted to the worker through the mode change's one slot, REQ_INH_HOLD, and
 * awaited the same way, as force-inhibit is below: the worker applies it at its update point, between
 * frames (spec 3), so it has the slot's 1 s and its results. Only POST
 * /gen_inhibit_hold calls it: nothing sets the hold automatically.
 */
esp_err_t gen_inhibit_set_hold(bool on)
{
    return gm_request(GM_INHIBIT, REQ_INH_HOLD, on ? 1 : 0, 0);
}

#if GI_FORCE_INHIBIT
/* ------------------------------------------------------- force-inhibit -- */

/*
 * SPEC 6.5, FORCE-INHIBIT (user, 2026-12-13, Q87 to Q91), forceinh build only.
 *
 * Posted to the worker through the mode change's one slot, REQ_INH_FORCE, and
 * awaited the same way:
 * the worker applies it at its update point, between frames (spec 3). So it
 * has the slot's 1 s and its results.
 */
esp_err_t gen_inhibit_set_force(bool on)
{
    return gm_request(GM_INHIBIT, REQ_INH_FORCE, on ? 1 : 0, 0);
}
#endif
