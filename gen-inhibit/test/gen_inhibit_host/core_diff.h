/*
 * core_diff.h -- two gen_inhibit_cores in one process: what each side gives the other.
 *
 * Included by core_diff_side.c, which is compiled once against each core, and by
 * core_diff_twin.c. Every type here comes from the including side's own
 * gen_inhibit_core.h. cd_layout() gives the sizes and offsets of the types that cross
 * between the two, and the twin refuses to start if they are not the same.
 * See core_diff.py. Gen-inhibit tester, 2026-12-28.
 */
#ifndef GI_CORE_DIFF_H
#define GI_CORE_DIFF_H

#include <stddef.h>

#include "core_state.h"

/* Only the force-inhibit build has this one (spec 6.5), and the field below. */
#if GI_FORCE_INHIBIT
#define CD_FORCE_FUNC(X) X(gi_set_force_inhibit)
#define CD_FORCE(H) H(force_inhibit)
#else
#define CD_FORCE_FUNC(X)
#define CD_FORCE(H)
#endif

/* Every function of the core's public header. core_diff.py compares this list with the
 * header's prototypes: a function missing here is an error. */
#define CD_FUNCS(X)                                                                   \
    X(gi_config_defaults) X(gi_init) X(gi_reset_stats) X(gi_set_mode) X(gi_notify_off) \
    X(gi_tick) X(gi_on_frame) X(gi_on_decided) X(gi_on_tx_result) X(gi_on_tx_done)     \
    X(gi_on_inhibit_skip) X(gi_on_inhibit_standdown) X(gi_on_rx_error) X(gi_on_rx_ok)  \
    CD_FORCE_FUNC(X) X(gi_set_hold) X(gi_err_view) X(gi_fresh) X(gi_fresh_w)    \
    X(gi_key_on) X(gi_errev_init) X(gi_errev_start) X(gi_errev_irq)                    \
    X(gi_le16c) X(gi_soc_raw) X(gi_mainc_stat) X(gi_shift_pos) X(gi_ctr) X(gi_key_bit) \
    X(gi_hist_reset) X(gi_hist_add)                                                    \
    X(gi_block_name) X(gi_abort_name) X(gi_disable_name) X(gi_event_name)              \
    X(gi_self_off_name) X(gi_skip_name)

typedef struct
{
#define X(f) __typeof__(f) *f;
    CD_FUNCS(X)
#undef X
    const uint32_t *bucket_us;
    size_t state_size;
    int  (*snap)(const gi_state_t *st, int64_t *v);       /* every field, cd_name()'s order */
    int  (*layout)(int64_t *v);
    void (*shim_write)(gi_state_t *st, int which, int value);
} cd_api_t;

/* The fields gen_inhibit.c writes itself, for shim_write(). */
enum { CD_BOOT_WRITES, CD_MODE_OFF, CD_SELF_OFF, CD_SHIM_WRITES };

/*
 * Every field of gi_state_t. TOP: the device's; S, C, H: by layer; HI: a histogram of the
 * intercept. core_diff.py compares the names with both headers' structs: a field missing
 * here is an error.
 */
#define CD_FIELDS(CFG, TOP, S, C, H, HI, RING)                                        \
    CFG(soc_min_raw) CFG(soc_debounce) CFG(soc_wake_guard_us) CFG(fail_count_release)  \
    CFG(start_abort_rpm) CFG(rpm_debounce_us) CFG(fresh_us) CFG(fault_fresh_us)        \
    CFG(failcount_fresh_us) CFG(err_window_us) CFG(err_min_trip) CFG(diag_period_ms)   \
    CFG(max_rx_errors) CFG(build_id) CFG(autoarm_configured)                           \
    TOP(mode) TOP(offset_us) TOP(boot_writes_pending) TOP(self_off) TOP(other_frames)  \
    TOP(rx_errors) TOP(have_last_diag) TOP(last_diag) TOP(diag_after_tx) TOP(diag_page) \
    S(have_key) S(seen_key) S(key_on) S(key_seen_off) S(have_cmd) S(seen_cmd)          \
    S(have_fb) S(seen_fb) S(have_rpm) S(seen_rpm) S(have_soc) S(seen_soc)              \
    S(have_cont) S(seen_cont) S(have_fault) S(seen_fault) S(have_shift) S(seen_shift)  \
    S(have_failcount) S(seen_failcount) S(have_fail_count_val) S(last_fail_count)      \
    S(vcm_torque) S(vcm_rpm_ref) S(gene_rpm) S(vcm_fault) S(mainc_stat)                \
    H(disabled) H(disable_code) H(soc_raw) H(soc_low_count) H(last_shift_pos) H(hold)  \
    CD_FORCE(H) H(soc_valid) H(soc_since_valid) H(soc_wake_at) H(soc_gate_raw)         \
    H(shutdown_suppressed) H(inhibit_live) H(arm_block) H(abort_reason)                \
    H(abort_latched) H(fb_ever) H(rpm_ever) H(rpm_over) H(rpm_over_since)              \
    C(err_head) C(err_n) C(err_last) C(have_err_last) C(err_burst_at)                  \
    C(have_err_burst) C(tx_pending) C(tx_pending_since) C(tx_pending_t_rx)             \
    C(tx_pending_have_rx) C(tx_queued_behind) C(would_tx) C(emit_refused)              \
    C(skips_withdrawn) C(skips_late) C(tx_ok) C(tx_fail) C(ctr_steps_ok)               \
    C(ctr_steps_bad) C(have_last_ctr) C(last_ctr) C(have_prev_051) C(prev_051)         \
    C(have_tx_done) C(last_tx_done) HI(rx_gap) HI(response) HI(decide) RING(err_at)

/* Every constant of the header: gen_inhibit.c uses some that the core does not, so no call
 * would show a change. core_diff.py compares the names with both headers. */
#define CD_CONSTS(X)                                                                  \
    X(GI_VCM_ID) X(GI_PROBE_ID) X(GI_MMODE_ID) X(GI_SOC_ID) X(GI_FB_ID) X(GI_RPM_ID)   \
    X(GI_FAULT_ID) X(GI_CONTACTOR_ID) X(GI_MAINC_CLOSED_DRIVE)                         \
    X(GI_MAINC_CLOSED_CHARGE) X(GI_MAINC_NEVER_SEEN) X(GI_KEY_ID) X(GI_KEY_ON_MASK)    \
    X(GI_FAILCOUNT_ID) X(GI_FAILCOUNT_BYTE) X(GI_DIAG_ID_STATUS) X(GI_DIAG_ID_COUNTERS) \
    X(GI_DIAG_ID_BUILD) X(GI_DIAG_ID_STATUS2) X(GI_DIAG_ID_SKIPS) X(GI_DIAG_PAGES)     \
    X(GI_MMODE_VALUE) X(GI_FAULT_ACTIVE) X(GI_B0_ENGINE_OFF) X(GI_B0_SHUTDOWN)         \
    X(GI_RPM_ZERO) X(GI_CMD_ZERO) X(GI_DIAG_AFTER_TX_US) X(GI_DIAG_SCHEMA_VER)         \
    X(GI_ERR_RING) X(GI_ERR_EVENT_W_US) X(GI_EMIT_MAX) X(GI_EVENT_MAX) X(GI_NBUCKETS)  \
    X(GI_FORCE_INHIBIT)

#define CD_SNAP_MAX 1024

/* The old core's side, in its shared object. */
const cd_api_t *cd_side(void);

#endif
