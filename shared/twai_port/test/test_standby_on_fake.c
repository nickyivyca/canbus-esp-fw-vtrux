/*
 * T4's "the transceiver is awake before the controller starts" (added
 * 2026-12-30, user, Q192) on the fake, through the port's interface: the
 * cases are written from SPEC.md T4 and T14 and the fake's model, not from
 * the port's code.
 *
 * The driver's install, start and uninstall and the board's standby call are
 * wrapped at link time (-Wl,--wrap). Each call is logged with the fake's
 * time, the level of the standby line and the state of the controller, and
 * then made. So a case sees the order of the calls, and the fake is as it is.
 *
 * Built on the real port with the C3's and the S3's register file, the S3's
 * with the kept-driver cases (-DPORT_ON_S3). Built with the tester's own
 * port (standby_standin.c) as the cases' can-fail: as written it must pass
 * every case, and each broken form (STANDBY_BROKEN) must fail one by a check.
 *
 *   make -C shared/twai_port/test run
 *   make -C shared/twai_port/test standby-standins
 *
 * One process per case (main's argument): the port's state is file statics.
 */
#include "twai_port.h"
#include "twai_fake.h"
#include "board.h"

#include <stdio.h>
#include <string.h>

/* The longest wake time of the supported boards' transceivers (VALIDATION.md
 * T4, from the datasheets): TJA1044 (wican_pro) 47 us, MCP2561/2 (wican_v3)
 * 40 us. T4's wait is longer than it. */
#define WAKE_MAX_US 47

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)
#define CHECK_AT(cond, line) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, line); } } while (0)

/* ----------------------------------------------------- the call log -- */

typedef enum { EV_INSTALL, EV_START, EV_UNINSTALL, EV_RELEASE, EV_STANDBY } ev_kind_t;

typedef struct {
    ev_kind_t kind;
    int64_t t;
    bool standby;               /* the line's level just before the call */
    bool running, in_reset;     /* the controller just before the call */
    twai_mode_t hw_mode;
} ev_t;

#define EVMAX 64
static ev_t g_ev[EVMAX];
static int g_n;
static bool g_standby;          /* the standby line's level */
static bool g_no_line;          /* a board with no standby line */

static void note(ev_kind_t kind)
{
    if (g_n < EVMAX)
    {
        ev_t *e = &g_ev[g_n];
        memset(e, 0, sizeof(*e));
        e->kind = kind;
        e->t = twai_fake_now();
        e->standby = g_standby;
        if (twai_fake_installed())
        {
            e->running = twai_fake_state() == TWAI_STATE_RUNNING;
            e->in_reset = twai_fake_in_reset_mode();
            e->hw_mode = twai_fake_hw_mode();
        }
    }
    g_n++;
}

esp_err_t __real_twai_driver_install(const twai_general_config_t *g, const twai_timing_config_t *t,
                                     const twai_filter_config_t *f);
esp_err_t __real_twai_start(void);
esp_err_t __real_twai_driver_uninstall(void);
esp_err_t __wrap_twai_driver_install(const twai_general_config_t *g, const twai_timing_config_t *t,
                                     const twai_filter_config_t *f);
esp_err_t __wrap_twai_start(void);
esp_err_t __wrap_twai_driver_uninstall(void);
esp_err_t __wrap_board_can_standby(int port, bool on);

esp_err_t __wrap_twai_driver_install(const twai_general_config_t *g, const twai_timing_config_t *t,
                                     const twai_filter_config_t *f)
{
    note(EV_INSTALL);
    return __real_twai_driver_install(g, t, f);
}

esp_err_t __wrap_twai_start(void)
{
    note(EV_START);
    return __real_twai_start();
}

esp_err_t __wrap_twai_driver_uninstall(void)
{
    note(EV_UNINSTALL);
    return __real_twai_driver_uninstall();
}

esp_err_t __wrap_board_can_standby(int port, bool on)
{
    if (port != 0) { return ESP_ERR_NOT_FOUND; }
    if (g_no_line) { return ESP_ERR_NOT_SUPPORTED; }
    note(on ? EV_STANDBY : EV_RELEASE);
    g_standby = on;
    return ESP_OK;
}

static int count(int from, ev_kind_t kind)
{
    int n = 0;
    for (int i = from; i < g_n && i < EVMAX; i++) { n += g_ev[i].kind == kind; }
    return n;
}

static const ev_t *first(int from, ev_kind_t kind)
{
    static const ev_t none = {.kind = EV_INSTALL, .t = -1};
    for (int i = from; i < g_n && i < EVMAX; i++)
    {
        if (g_ev[i].kind == kind) { return &g_ev[i]; }
    }
    return &none;
}

/* ----------------------------------------------------------- helpers -- */

/* A fresh fake, the transceiver in standby as the board's init leaves it. */
static void fresh(twai_port_config_t *cfg)
{
    twai_fake_reset();
#ifdef PORT_ON_S3
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
#endif
    g_n = 0;
    g_standby = true;
    g_no_line = false;
    twai_port_config_defaults(cfg);
}

/* T4: one install from log entry `from`. The driver is installed with the
 * transceiver in standby, then the release, then the wait, then the start. */
static void awake_first(int from, int line)
{
    const ev_t *in = first(from, EV_INSTALL), *rel = first(from, EV_RELEASE), *go = first(from, EV_START);
    CHECK_AT(g_n <= EVMAX, line);
    CHECK_AT(count(from, EV_INSTALL) == 1 && count(from, EV_START) == 1, line);
    CHECK_AT(count(from, EV_RELEASE) == 1, line);
    CHECK_AT(in->standby, line);
    CHECK_AT(in < rel && rel < go, line);
    CHECK_AT(!go->standby, line);
    CHECK_AT(go->t - rel->t > WAKE_MAX_US, line);
    CHECK_AT(!g_standby && twai_port_is_installed(), line);
    CHECK_AT(twai_fake_state() == TWAI_STATE_RUNNING, line);
}

/* A failed install: the driver uninstalled, the transceiver in standby. */
static void left_down(twai_port_step_t step, int line)
{
    CHECK_AT(twai_port_last_step() == step, line);
    CHECK_AT(!twai_port_is_installed() && !twai_fake_installed(), line);
    CHECK_AT(g_standby, line);
}

/* ------------------------------------------------------------- cases -- */

static void case_order(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4: install in standby, release, the wake time, start; at the first install and the next";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(g_standby && count(0, EV_RELEASE) == 0);
    CHECK(twai_port_install() == ESP_OK);
    awake_first(0, __LINE__);
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(g_standby);
    from = g_n;
    CHECK(twai_port_install() == ESP_OK);
    awake_first(from, __LINE__);
}

static void case_modes(void)
{
    static const can_port_mode_t TO[] = {CAN_PORT_MODE_LISTEN_ONLY, CAN_PORT_MODE_NO_ACK_SELF_TEST,
                                         CAN_PORT_MODE_NORMAL};
    twai_port_config_t cfg;
    g_case = "T4: a mode change's install, every mode, no kept driver";
    fresh(&cfg);
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    for (int i = 0; i < 3; i++)
    {
        int from = g_n;
        CHECK(twai_port_set_mode(TO[i]) == ESP_OK);
        awake_first(from, __LINE__);
    }
}

static void case_listen_only_setup(void)
{
    twai_port_config_t cfg;
    g_case = "T4: a port set up in listen-only with no kept driver has the same order";
    fresh(&cfg);
    cfg.mode = CAN_PORT_MODE_LISTEN_ONLY;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    awake_first(0, __LINE__);
    CHECK(twai_fake_mode() == TWAI_MODE_LISTEN_ONLY);
}

static void case_install_fails(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4: the driver's install fails: the transceiver never leaves standby";
    fresh(&cfg);
    cfg.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_fail_install_next(ESP_ERR_NO_MEM);
    CHECK(twai_port_install() != ESP_OK);
    left_down(TWAI_PORT_STEP_INSTALL, __LINE__);
    CHECK(count(0, EV_RELEASE) == 0);
    from = g_n;
    CHECK(twai_port_install() == ESP_OK);
    awake_first(from, __LINE__);
}

static void case_start_fails(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4: the start fails after the release: back in standby, the driver uninstalled";
    fresh(&cfg);
    cfg.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_fail_start_next(ESP_ERR_INVALID_STATE);
    CHECK(twai_port_install() != ESP_OK);
    left_down(TWAI_PORT_STEP_START, __LINE__);
    from = g_n;
    CHECK(twai_port_install() == ESP_OK);
    awake_first(from, __LINE__);
}

static void case_alerts_fail(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4: the alerts fail: in standby, the driver uninstalled";
    fresh(&cfg);
    cfg.on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    twai_fake_fail_reconfigure_alerts(true);
    CHECK(twai_port_install() != ESP_OK);
    left_down(TWAI_PORT_STEP_ALERTS, __LINE__);
    twai_fake_fail_reconfigure_alerts(false);
    from = g_n;
    CHECK(twai_port_install() == ESP_OK);
    awake_first(from, __LINE__);
}

static void case_no_line(void)
{
    twai_port_config_t cfg;
    g_case = "T4: a board with no standby line: no wait, and the port comes up";
    fresh(&cfg);
    g_no_line = true;
    CHECK(twai_port_setup(&cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_is_installed() && twai_fake_state() == TWAI_STATE_RUNNING);
    CHECK(twai_fake_delay_calls() == 0 && twai_fake_now() == 0);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_fake_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_delay_calls() == 0 && twai_fake_now() == 0);
}

#ifdef PORT_ON_S3
/* T4's exception: one install from log entry `from` of a kept-driver port
 * whose recorded mode is listen-only. In standby until the controller is in
 * listen-only and out of reset mode. */
static void standby_until_listen_only(int from, int line)
{
    const ev_t *in = first(from, EV_INSTALL), *rel = first(from, EV_RELEASE), *go = first(from, EV_START);
    CHECK_AT(g_n <= EVMAX, line);
    CHECK_AT(count(from, EV_INSTALL) == 1 && count(from, EV_START) == 1, line);
    CHECK_AT(count(from, EV_RELEASE) == 1, line);
    CHECK_AT(in->standby && go->standby, line);
    CHECK_AT(in < go && go < rel, line);
    CHECK_AT(rel->running && !rel->in_reset && rel->hw_mode == TWAI_MODE_LISTEN_ONLY, line);
    CHECK_AT(!g_standby && twai_port_is_installed(), line);
    CHECK_AT(twai_fake_mode() == TWAI_MODE_NORMAL && twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY, line);
}

static void kept(twai_port_config_t *cfg, can_port_mode_t mode)
{
    fresh(cfg);
    cfg->kept_driver_switch = true;
    cfg->on_install_fail = TWAI_PORT_INSTALL_FAIL_REPORT;
    cfg->mode = mode;
    CHECK(twai_port_setup(cfg) == ESP_OK);
}

static void case_kept_normal(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4: a kept-driver port in normal mode is no exception; its switch leaves the line alone";
    kept(&cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_install() == ESP_OK);
    awake_first(0, __LINE__);
    from = g_n;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(g_n == from && !g_standby);
}

static void case_kept_listen_only(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4/T14: a kept-driver port in listen-only: in standby until the switch is done";
    kept(&cfg, CAN_PORT_MODE_LISTEN_ONLY);
    CHECK(twai_port_install() == ESP_OK);
    standby_until_listen_only(0, __LINE__);

    g_case = "T4/T14: from there to no-ACK, T4's own reinstall: no exception";
    from = g_n;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_OK);
    awake_first(from, __LINE__);

    g_case = "T4/T14: from no-ACK to listen-only: the exception, by the mode recorded at the install";
    from = g_n;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    standby_until_listen_only(from, __LINE__);
}

static void case_kept_recorded_mode(void)
{
    twai_port_config_t cfg;
    int from;
    g_case = "T4: the exception is by the recorded mode, not by the mode at the set-up";
    kept(&cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_teardown() == ESP_OK);
    from = g_n;
    CHECK(twai_port_install() == ESP_OK);
    standby_until_listen_only(from, __LINE__);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_teardown() == ESP_OK);
    from = g_n;
    CHECK(twai_port_install() == ESP_OK);
    awake_first(from, __LINE__);
}

static void case_kept_fallback(void)
{
    twai_port_config_t cfg;
    twai_message_t m;
    can_port_status_t s;
    int from;
    g_case = "T4/T14: the fallback's install to listen-only: in standby until the switch is done";
    memset(&m, 0, sizeof(m));
    memset(&s, 0, sizeof(s));
    m.identifier = 0x100;
    m.data_length_code = 8;
    kept(&cfg, CAN_PORT_MODE_NORMAL);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_air_time_us(5000);                /* outlasts T17's 1 ms */
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    from = g_n;
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(twai_port_status(&s) == ESP_OK && s.switch_fallbacks == 1);
    standby_until_listen_only(from, __LINE__);
}

static void case_kept_start_fails(void)
{
    twai_port_config_t cfg;
    g_case = "T4/T14: a kept-driver port in listen-only whose start fails: never out of standby";
    kept(&cfg, CAN_PORT_MODE_LISTEN_ONLY);
    twai_fake_fail_start_next(ESP_ERR_INVALID_STATE);
    CHECK(twai_port_install() != ESP_OK);
    left_down(TWAI_PORT_STEP_START, __LINE__);
    CHECK(count(0, EV_RELEASE) == 0);
}

static void case_kept_no_line(void)
{
    twai_port_config_t cfg;
    g_case = "T4/T14: a kept-driver port in listen-only on a board with no standby line: no wait";
    kept(&cfg, CAN_PORT_MODE_LISTEN_ONLY);
    g_no_line = true;
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_is_installed() && twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY);
    CHECK(twai_fake_delay_calls() == 0 && twai_fake_now() == 0);
}
#endif

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    {"order", case_order},
    {"modes", case_modes},
    {"listen_only_setup", case_listen_only_setup},
    {"install_fails", case_install_fails},
    {"start_fails", case_start_fails},
    {"alerts_fail", case_alerts_fail},
    {"no_line", case_no_line},
#ifdef PORT_ON_S3
    {"kept_normal", case_kept_normal},
    {"kept_listen_only", case_kept_listen_only},
    {"kept_recorded_mode", case_kept_recorded_mode},
    {"kept_fallback", case_kept_fallback},
    {"kept_start_fails", case_kept_start_fails},
    {"kept_no_line", case_kept_no_line},
#endif
};
#define NCASES ((int)(sizeof(CASES) / sizeof(CASES[0])))

int main(int argc, char **argv)
{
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
            printf("standby %s: %d checks, %d failed\n", CASES[i].name, g_checks, g_fails);
            return g_fails ? 1 : 0;
        }
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
