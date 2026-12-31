/*
 * core_diff_side.c -- one core's side of the old-against-new differential.
 *
 * Compiled twice by core_diff.py: into the old core's shared object, where only cd_side()
 * is visible, and into the program that holds the new core. See core_diff.h.
 * Gen-inhibit tester, 2026-12-28.
 */
#include "core_diff.h"

/* core_diff.py passes over what a header has only for these (its OFF): they must be 0 here. */
#if (defined(GI_ENGINE_MONITOR) && GI_ENGINE_MONITOR) || (defined(GM_SEVERAL) && GM_SEVERAL) \
    || (defined(GM_ANSWERS_BYTES) && GM_ANSWERS_BYTES)
#error "core_diff compares images without the engine monitor module"
#endif

static int snap(const gi_state_t *st, int64_t *v)
{
    int n = 0;
#define CFG(f)  v[n++] = (int64_t)st->cfg.f;
#define TOP(f)  v[n++] = (int64_t)st->f;
#define S(f)    v[n++] = (int64_t)SIG(st).f;
#define C(f)    v[n++] = (int64_t)IC(st).f;
#define H(f)    v[n++] = (int64_t)INH(st).f;
#define HI(f)   v[n++] = (int64_t)IC(st).f.count;  v[n++] = (int64_t)IC(st).f.min_us;  \
                v[n++] = (int64_t)IC(st).f.max_us; v[n++] = (int64_t)IC(st).f.sum_us;  \
                for (int i = 0; i < GI_NBUCKETS; i++) v[n++] = (int64_t)IC(st).f.buckets[i];
#define RING(f) for (int i = 0; i < GI_ERR_RING; i++) v[n++] = IC(st).f[i];
    CD_FIELDS(CFG, TOP, S, C, H, HI, RING)
    return n;
}

static int layout(int64_t *v)
{
    int n = 0;
#define SZ(t)     v[n++] = (int64_t)sizeof(t);
#define OF(t, f)  v[n++] = (int64_t)offsetof(t, f); v[n++] = (int64_t)sizeof(((t *)0)->f);
    SZ(gi_frame_t) OF(gi_frame_t, id) OF(gi_frame_t, dlc) OF(gi_frame_t, data) OF(gi_frame_t, kind)
    OF(gi_frame_t, have_due) OF(gi_frame_t, due_us) OF(gi_frame_t, have_t_rx) OF(gi_frame_t, t_rx)
    SZ(gi_emit_t) OF(gi_emit_t, f) OF(gi_emit_t, n) OF(gi_emit_t, dropped)
    SZ(gi_event_t) OF(gi_event_t, t_us) OF(gi_event_t, kind) OF(gi_event_t, a) OF(gi_event_t, b)
    OF(gi_event_t, c)
    SZ(gi_events_t) OF(gi_events_t, e) OF(gi_events_t, n) OF(gi_events_t, dropped)
    SZ(gi_bus_t) OF(gi_bus_t, can_enabled) OF(gi_bus_t, bus_ours) OF(gi_bus_t, err_valid)
    OF(gi_bus_t, bus_error_count) OF(gi_bus_t, rx_waiting)
    SZ(gi_config_t) OF(gi_config_t, soc_min_raw) OF(gi_config_t, soc_debounce)
    OF(gi_config_t, soc_wake_guard_us) OF(gi_config_t, fail_count_release)
    OF(gi_config_t, start_abort_rpm) OF(gi_config_t, rpm_debounce_us) OF(gi_config_t, fresh_us)
    OF(gi_config_t, fault_fresh_us) OF(gi_config_t, failcount_fresh_us) OF(gi_config_t, err_window_us)
    OF(gi_config_t, err_min_trip) OF(gi_config_t, diag_period_ms) OF(gi_config_t, max_rx_errors)
    OF(gi_config_t, build_id) OF(gi_config_t, autoarm_configured)
    SZ(gi_err_view_t) OF(gi_err_view_t, n) OF(gi_err_view_t, have_newest) OF(gi_err_view_t, newest_us)
    OF(gi_err_view_t, burst)
    SZ(gi_errev_t) OF(gi_errev_t, gate_open) OF(gi_errev_t, in_event) OF(gi_errev_t, ev_start_us)
    OF(gi_errev_t, events) OF(gi_errev_t, dropped)
    SZ(gi_hist_t) OF(gi_hist_t, count) OF(gi_hist_t, min_us) OF(gi_hist_t, max_us)
    OF(gi_hist_t, sum_us) OF(gi_hist_t, buckets)
#define K(c)      v[n++] = (int64_t)(c);
    CD_CONSTS(K)
    return n;
}

static void shim_write(gi_state_t *st, int which, int value)
{
    switch (which)
    {
    case CD_BOOT_WRITES: st->boot_writes_pending = value != 0; break;
    case CD_MODE_OFF:    st->mode = GI_OFF; break;
    case CD_SELF_OFF:    st->self_off = (gi_self_off_t)value; break;
    default: break;
    }
}

__attribute__((visibility("default"))) const cd_api_t *cd_side(void)
{
    static cd_api_t a;
#define X(f) a.f = f;
    CD_FUNCS(X)
#undef X
    a.bucket_us = gi_bucket_us;
    a.state_size = sizeof(gi_state_t);
    a.snap = snap;
    a.layout = layout;
    a.shim_write = shim_write;
    return &a;
}
