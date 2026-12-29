/*
 * The driver is installed on the CAN core (SPEC.md T22), on the fake, through
 * the port's interface (../include/twai_port.h). The cases are written from
 * the spec and the fake's model, not from the port's code.
 *
 * Built three times on the real port: for an image with two cores
 * (-DportNUM_PROCESSORS=2) with the S3's file, where every t22_* case but the
 * last runs; and for an image with one core with the S3's file and with the
 * C3's (-DPORT_ON_C3), where only t22_one_core runs. Built again with
 * -DT22_STANDIN as the cases' can-fail: the calls go to the tester's own T22
 * (core_standin.c) in front of the real port. As written it must pass every
 * case, and each form T22_BROKEN names must fail one by a check
 * (`make t22-standins`).
 *
 * One process per case (main's argument): the port's state is file statics.
 */
#include "twai_port.h"
#include "twai_fake.h"
#include "freertos/task.h"

#include <stdio.h>
#include <string.h>

extern int host_error_checks, host_standby, host_pins_fail;

#ifdef T22_STANDIN
#include "core_standin.h"
#endif

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)

#define CAN_CORE 1
#define NET_CORE 0

static int g_pre_teardowns, g_install_hooks;

static void pre_teardown(void *ctx) { (void)ctx; g_pre_teardowns++; }
static void install_hook(void *ctx, twai_port_filter_t *f) { (void)ctx; (void)f; g_install_hooks++; }

/* A fresh fake and a port configuration with every hook, set up by nobody
 * yet. The calling task is pinned to the network core. */
static void fresh(twai_port_config_t *cfg)
{
    twai_fake_reset();
#ifndef PORT_ON_C3
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
#endif
    twai_fake_set_core(NET_CORE);
    twai_port_config_defaults(cfg);
    cfg->pre_teardown = pre_teardown;
    cfg->install_hook = install_hook;
}

#if portNUM_PROCESSORS > 1

static const uint8_t D8[8] = {1, 2, 3, 4, 5, 6, 7, 8};
static int g_discards;

static void on_discard(void *ctx, const twai_message_t *f, uint32_t tag)
{
    (void)ctx; (void)f; (void)tag;
    g_discards++;
}

static twai_message_t msg(uint32_t id)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.data_length_code = 8;
    memcpy(m.data, D8, 8);
    return m;
}

/* The callers T22 refuses with core 1 named: pinned to the other core, and
 * not pinned while running on either core. */
typedef enum { BY_NET_CORE, BY_UNPINNED_ON_NET, BY_UNPINNED_ON_CAN, N_REFUSED } caller_t;
static const char *const CALLER[N_REFUSED] = {
    "pinned to core 0", "no affinity, on core 0", "no affinity, on core 1"};

static void become(caller_t c)
{
    twai_fake_set_core(c == BY_UNPINNED_ON_CAN ? CAN_CORE : NET_CORE);
    twai_fake_set_unpinned(c != BY_NET_CORE);
}

/* Everything a refusal must leave as it was: the driver, the controller, the
 * port's records, the hooks, the board. */
typedef struct {
    bool installed, up, reset_mode;
    int installs, reset_entries, aborts, unsafe, rx_pending, tx_pending, dropped;
    int pre, hooks, discards, standby, error_checks;
    uint32_t brp, code, mask, tec, rec, alerts_on, transmits, bring_ups, wrong_state;
    twai_state_t state;
    twai_mode_t drv_mode, hw_mode;
    can_port_mode_t mode;
    twai_port_step_t step;
    twai_port_switch_report_t sw;
    esp_err_t sw_rc;
} snap_t;

static snap_t snap(void)
{
    snap_t s;
    can_port_status_t st;
    memset(&s, 0, sizeof(s));       /* padding too: the snaps are compared whole */
    memset(&st, 0, sizeof(st));
    s.installed = twai_fake_installed();
    s.up = twai_port_is_installed();
    s.reset_mode = twai_fake_in_reset_mode();
    s.installs = twai_fake_install_count();
    s.reset_entries = twai_fake_ll_reset_entries();
    s.aborts = twai_fake_ll_aborts();
    s.unsafe = twai_fake_unsafe_teardowns();
    s.rx_pending = twai_fake_rx_pending();
    s.tx_pending = twai_fake_tx_pending();
    s.dropped = twai_fake_dropped_at_stop_count();
    s.pre = g_pre_teardowns;
    s.hooks = g_install_hooks;
    s.discards = g_discards;
    s.standby = host_standby;
    s.error_checks = host_error_checks;
    s.brp = twai_fake_installed_brp();
    s.code = twai_fake_installed_filter()->acceptance_code;
    s.mask = twai_fake_installed_filter()->acceptance_mask;
    s.tec = twai_fake_tec();
    s.rec = twai_fake_rec();
    s.alerts_on = twai_fake_alerts_enabled();
    s.transmits = twai_fake_transmit_calls();
    CHECK(twai_port_status(&st) == ESP_OK);
    s.bring_ups = st.bring_ups;
    s.wrong_state = twai_fake_wrong_state_calls();
    s.state = twai_fake_state();
    s.drv_mode = twai_fake_mode();
    s.hw_mode = twai_fake_hw_mode();
    s.mode = twai_port_mode();
    s.step = twai_port_last_step();
    s.sw_rc = twai_port_last_switch(&s.sw);
    return s;
}

static bool same(const snap_t *a, const snap_t *b)
{
#define SAME(f) if (memcmp(&a->f, &b->f, sizeof(a->f)) != 0) { printf("    changed: %s\n", #f); ok = false; }
    bool ok = true;
    SAME(installed) SAME(up) SAME(reset_mode) SAME(installs) SAME(reset_entries) SAME(aborts)
    SAME(unsafe) SAME(rx_pending) SAME(tx_pending) SAME(dropped) SAME(pre) SAME(hooks) SAME(discards)
    SAME(standby) SAME(error_checks) SAME(brp) SAME(code) SAME(mask) SAME(tec) SAME(rec)
    SAME(alerts_on) SAME(transmits) SAME(bring_ups) SAME(wrong_state) SAME(state) SAME(drv_mode)
    SAME(hw_mode) SAME(mode) SAME(step) SAME(sw_rc) SAME(sw)
#undef SAME
    return ok;
}

/* `call` from each caller T22 refuses: the port's own error, and nothing
 * changed. The task is back on the CAN core after it. */
#define REFUSED(call) do { \
    for (int c_ = 0; c_ < N_REFUSED; c_++) { \
        const snap_t before_ = snap(); \
        esp_err_t e_; \
        become((caller_t)c_); \
        e_ = (call); \
        const snap_t after_ = snap(); \
        g_checks += 2; \
        if (e_ != TWAI_PORT_ERR_WRONG_CORE) { g_fails++; \
            printf("FAIL %s: %s from a task %s gave 0x%x (line %d)\n", g_case, #call, CALLER[c_], (unsigned)e_, __LINE__); } \
        if (!same(&before_, &after_)) { g_fails++; \
            printf("FAIL %s: %s from a task %s changed something (line %d)\n", g_case, #call, CALLER[c_], __LINE__); } \
    } \
    twai_fake_set_core(CAN_CORE); \
} while (0)

/* Set up from core 0, as app_main does, and brought up from core 1. */
static void up(twai_port_config_t *cfg)
{
    CHECK(twai_port_setup(cfg) == ESP_OK);
    twai_fake_set_core(CAN_CORE);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_fake_isr_core() == CAN_CORE);
}

/* ------------------------------------------------------------- cases -- */

static void case_install(void)
{
    twai_port_config_t cfg;
    g_case = "T22: an install, abort chosen: refused from the other core and with no affinity, nothing touched, no abort";
    fresh(&cfg);
    CHECK(cfg.on_install_fail == TWAI_PORT_INSTALL_FAIL_ABORT);
    cfg.install_core = CAN_CORE;
    CHECK(twai_port_setup(&cfg) == ESP_OK);         /* the setup is not checked */
    REFUSED(twai_port_install());
    CHECK(twai_fake_install_count() == 0 && host_error_checks == 0);
    CHECK(twai_port_last_step() == TWAI_PORT_STEP_NONE);

    g_case = "T22: the refusal is the port's own error";
    CHECK(TWAI_PORT_ERR_WRONG_CORE != ESP_OK && TWAI_PORT_ERR_WRONG_CORE != ESP_FAIL);
    CHECK(TWAI_PORT_ERR_WRONG_CORE < ESP_ERR_NO_MEM || TWAI_PORT_ERR_WRONG_CORE > 0xFFFF);  /* no ESP-IDF code */

    g_case = "T22: the task pinned to the named core installs, and the interrupt is there";
    twai_fake_set_core(CAN_CORE);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_fake_isr_core() == CAN_CORE && twai_fake_install_count() == 1);
    CHECK(g_install_hooks == 1 && twai_fake_unpinned_installs() == 0);
}

static void case_install_core_0(void)
{
    twai_port_config_t cfg;
    g_case = "T22: core 0 may be the named one: the task on core 1 is refused, the one on core 0 installs";
    fresh(&cfg);
    cfg.install_core = 0;
    cfg.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_set_core(1);
    CHECK(twai_port_install() == TWAI_PORT_ERR_WRONG_CORE);
    twai_fake_set_core(0);
    twai_fake_set_unpinned(true);
    CHECK(twai_port_install() == TWAI_PORT_ERR_WRONG_CORE);
    CHECK(twai_fake_install_count() == 0);
    twai_fake_set_unpinned(false);
    CHECK(twai_port_install() == ESP_OK && twai_fake_isr_core() == 0);
}

static void case_reinstall(void)
{
    twai_port_config_t cfg;
    g_case = "T22: a reinstall is checked like the first install";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    up(&cfg);
    CHECK(twai_port_teardown() == ESP_OK);
    REFUSED(twai_port_install());
    CHECK(!twai_port_is_installed() && host_standby == 1);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_fake_install_count() == 2);
}

static void case_last_step(void)
{
    twai_port_config_t cfg;
    g_case = "T22: a refusal does not write the record of the last failed step";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    cfg.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_set_core(CAN_CORE);
    twai_fake_fail_start_next(ESP_FAIL);
    CHECK(twai_port_install() != ESP_OK);
    CHECK(twai_port_last_step() == TWAI_PORT_STEP_START);
    REFUSED(twai_port_install());
    CHECK(twai_port_last_step() == TWAI_PORT_STEP_START);
}

static void case_mode_change(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    g_case = "T22: a mode change while up: refused before the pre-teardown hook, the frames in both queues kept";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    up(&cfg);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    twai_fake_deliver_std(0x30, D8, 8);
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY));
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST));
    CHECK(twai_fake_tx_pending() == 2 && twai_fake_rx_pending() == 1);
    CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL && g_pre_teardowns == 0);

    g_case = "T22: the mode change from the named core is done";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_mode() == TWAI_MODE_LISTEN_ONLY && twai_fake_isr_core() == CAN_CORE);
    CHECK(twai_fake_unpinned_installs() == 0);
}

static void case_settings(void)
{
    twai_port_config_t cfg;
    const twai_timing_config_t t250 = TWAI_TIMING_CONFIG_250KBITS();
    twai_port_filter_t f2;
    uint32_t brp500;
    g_case = "T22: new settings while up: timing, mode and filter each refused, and none recorded";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    up(&cfg);
    brp500 = twai_fake_installed_brp();
    f2.acceptance_code = 0x123u << 21;
    f2.acceptance_mask = ~(0x7FFu << 21);
    f2.single_filter = true;
    REFUSED(twai_port_configure(&t250, cfg.mode, &cfg.filter));
    REFUSED(twai_port_configure(&cfg.timing, CAN_PORT_MODE_LISTEN_ONLY, &cfg.filter));
    REFUSED(twai_port_configure(&cfg.timing, cfg.mode, &f2));
    /* The next install shows what is recorded. */
    CHECK(twai_port_teardown() == ESP_OK && twai_port_install() == ESP_OK);
    CHECK(twai_fake_installed_brp() == brp500);
    CHECK(twai_fake_mode() == TWAI_MODE_NORMAL);
    CHECK(twai_fake_installed_filter()->acceptance_mask == cfg.filter.acceptance_mask);

    g_case = "T22: the new settings from the named core are applied";
    CHECK(twai_port_configure(&t250, CAN_PORT_MODE_LISTEN_ONLY, &f2) == ESP_OK);
    CHECK(twai_fake_installed_brp() != brp500 && twai_fake_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_installed_filter()->acceptance_code == f2.acceptance_code);
}

static void case_bus_off(void)
{
    twai_port_config_t cfg;
    g_case = "T22: the check comes first: while bus-off too, the refusal is this one, and the controller stays bus-off";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    cfg.kept_driver_switch = true;
    up(&cfg);
    twai_fake_bus_off();
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY));
    CHECK(twai_fake_state() == TWAI_STATE_BUS_OFF);
}

static void case_recovering(void)
{
    twai_port_config_t cfg;
    g_case = "T22: while recovering, where a teardown is refused, the refusal is still this one, with no hook run";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    cfg.recovery = TWAI_PORT_RECOVERY_AUTO;
    up(&cfg);
    twai_fake_set_auto_recovery(false);
    twai_fake_bus_off();
    twai_port_service();
    CHECK(twai_fake_state() == TWAI_STATE_RECOVERING);
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY));
    CHECK(g_pre_teardowns == 0);
}

static void case_kept_switch(void)
{
    twai_port_config_t cfg;
    twai_message_t m = msg(0x100);
    twai_port_switch_report_t r;
    g_case = "T22: a kept-driver switch to listen-only: refused, the held frames, the sends and the report as they were";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    cfg.kept_driver_switch = true;
    cfg.switch_discard = on_discard;
    up(&cfg);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_last_switch(&r) == ESP_OK && r.seq == 2 && r.to_mode == CAN_PORT_MODE_NORMAL);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY));
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST));
    CHECK(twai_fake_tx_pending() == 2 && g_discards == 0);
    CHECK(twai_port_send(&m, 0) == ESP_OK);         /* sends are not refused after it */
    CHECK(twai_fake_tx_pending() == 3);

    g_case = "T22: from the named core the switch is done with the driver kept";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_install_count() == 1 && g_discards == 3);
    CHECK(twai_port_last_switch(&r) == ESP_OK && r.seq == 3);

    g_case = "T22: a kept-driver switch back to normal: refused too, the controller left in listen-only";
    REFUSED(twai_port_set_mode(CAN_PORT_MODE_NORMAL));
    CHECK(twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_port_send(&m, 0) != ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
}

static void case_down_recorded(void)
{
    twai_port_config_t cfg;
    const twai_timing_config_t t250 = TWAI_TIMING_CONFIG_250KBITS();
    twai_port_filter_t f2;
    uint32_t brp500;
    g_case = "T22: while down, a mode or settings change from any task is recorded, for the next install";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    for (int c = 0; c < N_REFUSED; c++)
    {
        become((caller_t)c);
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
        CHECK(twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY);
        CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
        CHECK(twai_port_mode() == CAN_PORT_MODE_NORMAL);
    }
    twai_fake_set_core(CAN_CORE);
    CHECK(twai_port_install() == ESP_OK);
    brp500 = twai_fake_installed_brp();
    CHECK(twai_port_teardown() == ESP_OK);
    f2.acceptance_code = 0x123u << 21;
    f2.acceptance_mask = ~(0x7FFu << 21);
    f2.single_filter = true;
    for (int c = 0; c < N_REFUSED; c++)
    {
        become((caller_t)c);
        CHECK(twai_port_configure(&cfg.timing, CAN_PORT_MODE_NORMAL, &cfg.filter) == ESP_OK);
        CHECK(twai_port_configure(&t250, CAN_PORT_MODE_LISTEN_ONLY, &f2) == ESP_OK);
    }
    CHECK(twai_fake_install_count() == 1);
    twai_fake_set_core(CAN_CORE);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_fake_installed_brp() != brp500 && twai_fake_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_installed_filter()->acceptance_code == f2.acceptance_code);
}

static void case_no_change(void)
{
    twai_port_config_t cfg;
    g_case = "T22: a call that changes nothing is not checked: the same mode, the same settings, an install while up";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    up(&cfg);
    for (int c = 0; c < N_REFUSED; c++)
    {
        become((caller_t)c);
        CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
        CHECK(twai_port_configure(&cfg.timing, cfg.mode, &cfg.filter) == ESP_OK);
        CHECK(twai_port_install() == ESP_OK);
    }
    CHECK(twai_fake_install_count() == 1 && g_pre_teardowns == 0);
}

static void case_teardown(void)
{
    twai_port_config_t cfg;
    g_case = "T22: a teardown on its own is not checked";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    for (int c = 0; c < N_REFUSED; c++)
    {
        twai_fake_set_core(CAN_CORE);
        CHECK(twai_port_install() == ESP_OK);
        become((caller_t)c);
        CHECK(twai_port_teardown() == ESP_OK);
        CHECK(!twai_port_is_installed() && !twai_fake_installed());
        CHECK(twai_port_teardown() == ESP_OK);      /* already down */
    }
}

static void case_no_core_named(void)
{
    twai_port_config_t cfg;
    g_case = "T22: with no core named, the default, any task installs and changes the mode";
    fresh(&cfg);
    CHECK(cfg.install_core == TWAI_PORT_CORE_ANY);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    for (int c = 0; c < N_REFUSED; c++)
    {
        become((caller_t)c);
        CHECK(twai_port_install() == ESP_OK);
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
        CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
        CHECK(twai_port_teardown() == ESP_OK);
    }
    CHECK(twai_fake_install_count() == 3 * N_REFUSED);
}

#ifndef T22_STANDIN
static void case_through_can_port(void)
{
    twai_port_config_t cfg;
    g_case = "T22: through can_port's operations the same: up and set_mode refused, down not checked";
    fresh(&cfg);
    cfg.install_core = CAN_CORE;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    REFUSED(twai_port_ops.up(NULL));
    CHECK(twai_port_ops.up(NULL) == ESP_OK);
    REFUSED(twai_port_ops.set_mode(NULL, CAN_PORT_MODE_LISTEN_ONLY));
    twai_fake_set_core(NET_CORE);
    CHECK(twai_port_ops.down(NULL) == ESP_OK && !twai_fake_installed());
}
#endif

#else  /* one core */

static void case_one_core(void)
{
    twai_port_config_t cfg;
    const twai_timing_config_t t250 = TWAI_TIMING_CONFIG_250KBITS();
    g_case = "T22: an image with one core has no check, whatever core is named";
    for (int named = TWAI_PORT_CORE_ANY; named <= 1; named++)
    {
        fresh(&cfg);
        cfg.install_core = named;
        CHECK(twai_port_setup(&cfg) == ESP_OK);
        CHECK(twai_port_install() == ESP_OK);
        CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
        CHECK(twai_port_configure(&t250, CAN_PORT_MODE_NORMAL, &cfg.filter) == ESP_OK);
        CHECK(twai_fake_install_count() == 3);
        CHECK(twai_port_teardown() == ESP_OK);
    }
}

#endif

static const struct { const char *name; void (*fn)(void); } CASES[] = {
#if portNUM_PROCESSORS > 1
    {"t22_install", case_install},
    {"t22_install_core_0", case_install_core_0},
    {"t22_reinstall", case_reinstall},
    {"t22_last_step", case_last_step},
    {"t22_mode_change", case_mode_change},
    {"t22_settings", case_settings},
    {"t22_bus_off", case_bus_off},
    {"t22_recovering", case_recovering},
    {"t22_kept_switch", case_kept_switch},
    {"t22_down_recorded", case_down_recorded},
    {"t22_no_change", case_no_change},
    {"t22_teardown", case_teardown},
    {"t22_no_core_named", case_no_core_named},
#ifndef T22_STANDIN
    {"t22_through_can_port", case_through_can_port},
#endif
#else
    {"t22_one_core", case_one_core},
#endif
};
#define NCASES ((int)(sizeof(CASES) / sizeof(CASES[0])))

int main(int argc, char **argv)
{
    (void)host_pins_fail;
    if (argc < 2)
    {
        for (int i = 0; i < NCASES; i++) { printf("%s\n", CASES[i].name); }
        return 0;
    }
    for (int i = 0; i < NCASES; i++)
    {
        if (strcmp(argv[1], CASES[i].name) == 0)
        {
            CASES[i].fn();
            printf("core %s: %d checks, %d failed\n", CASES[i].name, g_checks, g_fails);
            return g_fails ? 1 : 0;
        }
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
