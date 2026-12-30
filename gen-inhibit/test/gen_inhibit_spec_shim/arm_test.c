/*
 * Who owns the bus while an arm brings it up, on the mock-HAL shim (gen-inhibit tester,
 * 2026-12-29). Built by build.sh with NN_TEST=arm_test.c and host_env.ARM_BUILD_ARGS, one
 * case per process (`arm_test <case>`; no argument lists the cases).
 *
 * What correct looks like comes from the spec, not the product:
 *   3:     "Any non-OFF mode owns the bus. Arming brings the bus up itself."
 *   3.2:   "While gen_inhibit owns the bus (any non-OFF mode), no path other than gen_inhibit
 *          may transmit -- can_send() refuses"; "A refused attempt is counted, never silently
 *          dropped" (refused_can_send).
 *   3.3, 5.1 item 2: accept-all, forced by the install hook while gen_inhibit owns the bus.
 *   3.3, 8.1 rows 2 and 5: when a step of the bring-up fails (install, start or alerts), the
 *          request is refused, the worker is IDLE and "the bus stays down until the next
 *          enable". IDLE: "mode OFF, the driver is not gen_inhibit's".
 * On two cores a stock task can run at any moment of the bring-up. So the bus must be owned at
 * each of its moments, and not only when the setter replies (reviewer, 2026-12-29).
 *
 * HOW A CASE LOOKS INSIDE A BRING-UP. Link-time wraps of the shared code's calls put a stock
 * task's look at these points, on the worker's thread, in the middle of the call:
 *   up_enter, up_return    can_port_up(): the driver is not there yet; it is up
 *   start_enter, start_return   twai_start(): installed, not started; started
 *   let_through            the start of the timer that lets the stock tasks into the bus. The
 *                          case ends that timer at once, the earliest that a stock task's
 *                          send can reach the driver (on the device 10 ms later)
 *   down_enter, down_return   can_port_down(), at a change that reinstalls the driver
 * Each look asks gen_inhibit_owns_bus(), as the stock receive task does, and calls can_send()
 * with a frame of its own, 0x7E0. The wraps pass every call through.
 *
 * The cases:
 *   ar_observe, ar_respond, ar_inhibit, ar_passive
 *                  the first arm since boot, OFF, and an arm again. Before each arm the stock
 *                  filter is set to one ID only. At OFF the bus is owned until the driver goes,
 *                  and not after it. The reply to OFF comes first and the release after it, in
 *                  the same worker pass: before the worker receives or sleeps again (spec 3 and 8.1 row 6;
 *                  2026-12-30, user, Q191).
 *   ar_change      PASSIVE to OBSERVE to INHIBIT: two reinstalls. Owned at each look, those at
 *                  the teardown too.
 *   ar_fail_install, ar_fail_start, ar_fail_alerts
 *                  the step fails at the first arm, at an arm after a disarm, and at a change
 *                  from PASSIVE to OBSERVE. Each time: refused; IDLE; not owned; no driver; the
 *                  next can_send() not counted as refused; no violation. Owned at each look
 *                  before the failure. The next arm works and owns the bus.
 *   ar_not_running the bring-up succeeds and the controller is then bus-off (8.1 row 1: "check
 *                  the controller is running"), at a first arm and at a change: refused; owned
 *                  until that driver goes, and not after it.
 * The auto-arm build (host_env.AUTOARM_ARGS too) has these cases:
 *   ar_boot        the boot's own arm.
 *   ar_boot_fail   the boot's own arm with a failed install: not owned, mode OFF.
 *
 * Not here: two cores that really run at the same time (the harness runs one thread at a time).
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "esp_log.h"
#include "can.h"
#include "can_port.h"
#include "spec_layer.h"
#include "twai_fake.h"
#include "freertos/timers.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define STOCK_ID 0x7E0

static int g_pass, g_bad, g_void;

static void result(const char *cs, const char *req, const char *v, const char *detail)
{
    printf("RESULT %s %s %s %s\n", cs, req, v, detail);
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
    fflush(stdout);
}

static void judge(const char *cs, const char *req, bool ok, const char *detail)
{
    result(cs, req, ok ? "PASS" : "NOT-AS-SPECIFIED", detail);
}

/* ------------------------------------------------- the stock task's looks -- */

typedef enum { UP_ENTER, START_ENTER, START_RETURN, UP_RETURN, LET_THROUGH, DOWN_ENTER, DOWN_RETURN, N_POINTS } point_t;
static const char *const POINT[N_POINTS] = { "up_enter", "start_enter", "start_return", "up_return", "let_through",
                                             "down_enter", "down_return" };
typedef struct { point_t at; bool owned; bool refused; } look_t;
#define MAX_LOOKS 64
static look_t g_look[MAX_LOOKS];
static int    g_looks;
static bool   g_watch;

static void look(point_t at)
{
    if (!g_watch || g_looks >= MAX_LOOKS) return;
    twai_message_t m = { .identifier = STOCK_ID, .data_length_code = 8 };
    look_t *l = &g_look[g_looks++];
    l->at = at;
    l->owned = gen_inhibit_owns_bus();
    l->refused = can_send(&m, 0) != ESP_OK;
}

static bool                    g_to_off;       /* the driver goes for good: OFF, or a refused arm */
static int64_t                 g_down_at = -1; /* the first release since g_to_off: its time, and the receives before it */
static int                     g_down_rx, g_down_sleeps, g_sleeps;    /* a sleep ends a worker pass in OFF */
static bool                    g_not_running;  /* the next bring-up ends with the controller bus-off */
static bool                    g_up_ok;        /* can_port_up() succeeded; the timer comes next */
static TimerCallbackFunction_t g_timer_cb;
static TimerHandle_t           g_timer;

esp_err_t __real_can_port_up(int port);
esp_err_t __wrap_can_port_up(int port)
{
    look(UP_ENTER);
    const esp_err_t r = __real_can_port_up(port);
    g_up_ok = r == ESP_OK;
    if (g_up_ok && g_not_running) { ft_bus_off(); g_not_running = false; }
    if (g_up_ok) look(UP_RETURN);              /* after a failure the owner may be either */
    return r;
}

uint32_t __real_ulTaskNotifyTake(BaseType_t clear, TickType_t ticks);
uint32_t __wrap_ulTaskNotifyTake(BaseType_t clear, TickType_t ticks)
{
    g_sleeps++;
    return __real_ulTaskNotifyTake(clear, ticks);
}

esp_err_t __real_can_port_down(int port);
esp_err_t __wrap_can_port_down(int port)
{
    look(DOWN_ENTER);
    if (g_to_off && g_down_at < 0) { g_down_at = ft_now(); g_down_rx = sl_rx_count(); g_down_sleeps = g_sleeps; }
    const esp_err_t r = __real_can_port_down(port);
    if (!g_to_off) look(DOWN_RETURN);          /* at a disarm the driver is gone: either */
    return r;
}

esp_err_t __real_twai_start(void);
esp_err_t __wrap_twai_start(void)
{
    look(START_ENTER);
    const esp_err_t r = __real_twai_start();
    if (r == ESP_OK) look(START_RETURN);
    return r;
}

TimerHandle_t __real_xTimerCreate(const char *name, TickType_t period, int reload, void *id, TimerCallbackFunction_t cb);
TimerHandle_t __wrap_xTimerCreate(const char *name, TickType_t period, int reload, void *id, TimerCallbackFunction_t cb)
{
    const TimerHandle_t t = __real_xTimerCreate(name, period, reload, id, cb);
    if (name && !strcmp(name, "CANTimer")) { g_timer_cb = cb; g_timer = t; }
    return t;
}

/* Only the start after a bring-up lets the stock tasks through: a teardown restarts the
 * timer too, and stops it at once. */
static void let_through(void)
{
    if (!g_up_ok) return;
    g_up_ok = false;
    if (g_timer_cb) g_timer_cb(g_timer);
    look(LET_THROUGH);
}

int __real_xTimerStart(TimerHandle_t t, TickType_t wait);
int __wrap_xTimerStart(TimerHandle_t t, TickType_t wait)
{
    const int r = __real_xTimerStart(t, wait);
    let_through();
    return r;
}

int __real_xTimerReset(TimerHandle_t t, TickType_t wait);
int __wrap_xTimerReset(TimerHandle_t t, TickType_t wait)
{
    const int r = __real_xTimerReset(t, wait);
    let_through();
    return r;
}

/* ------------------------------------------------------- the status page -- */

static long page_num(const char *key)
{
    static char buf[16384];
    char k[64];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof buf);
    snprintf(k, sizeof k, "\"%s\":", key);
    const char *q = strstr(buf, k);
    if (!q) return -1;
    q += strlen(k);
    if (!strncmp(q, "true", 4)) return 1;
    if (!strncmp(q, "false", 5)) return 0;
    return (*q >= '0' && *q <= '9') ? strtol(q, NULL, 10) : -1;
}

/* ------------------------------------------------------------- the judges -- */

static long g_ref0;

static void watch(void)
{
    g_ref0 = page_num("refused_can_send");
    g_looks = 0;
    g_watch = true;
}

/* The looks since watch(): the bus owned and the send refused at each, each counted, no
 * stock frame at the driver, and a look at every point of `want` (bits), else VOID. */
static void judge_looks(const char *cs, const char *req, unsigned want)
{
    char d[400], un[200] = "", miss[200] = "";
    unsigned seen = 0;
    int unowned = 0, sent = 0;
    g_watch = false;
    for (int i = 0; i < g_looks; i++)
    {
        const look_t *l = &g_look[i];
        seen |= 1u << l->at;
        if (!l->owned)
        {
            unowned++;
            snprintf(un + strlen(un), sizeof un - strlen(un), " %s", POINT[l->at]);
        }
        sent += !l->refused;
    }
    for (int p = 0; p < N_POINTS; p++)
        if ((want & ~seen) & (1u << p)) snprintf(miss + strlen(miss), sizeof miss - strlen(miss), " %s", POINT[p]);
    if (miss[0])
    {
        snprintf(d, sizeof d, "no look at:%s", miss);
        result(cs, req, "VOID", d);
        return;
    }
    const long counted = page_num("refused_can_send") - g_ref0;
    const int out = ft_sent_count_id(STOCK_ID);
    snprintf(d, sizeof d, "%d looks inside the bring-up: not owned at %d (want 0)%s%s; can_send accepted at %d (want 0), "
             "counted as refused %ld (want %d); stock frames at the driver %d (want 0)", g_looks, unowned,
             un[0] ? ":" : "", un, sent, counted, g_looks, out);
    judge(cs, req, g_ref0 >= 0 && !unowned && !sent && counted == g_looks && !out, d);
}

#define UP_POINTS   (1u << UP_ENTER | 1u << START_ENTER | 1u << START_RETURN | 1u << UP_RETURN | 1u << LET_THROUGH)
#define DOWN_POINTS (1u << DOWN_ENTER | 1u << DOWN_RETURN)

static void judge_armed(const char *cs, const char *req, esp_err_t r, int mode)
{
    char d[300];
    const long pm = page_num("mode"), ours = page_num("bus_ours");
    snprintf(d, sizeof d, "reply 0x%x (want ESP_OK), page mode %ld (want %d), bus_ours %ld, owns_bus %d (want 1, 1); "
             "installed %d with code 0x%x, mask 0x%x (want 0, 0xffffffff)", (unsigned)r, pm, mode, ours,
             gen_inhibit_owns_bus(), twai_fake_installed(), (unsigned)ft_installed_acc_code(),
             (unsigned)ft_installed_acc_mask());
    judge(cs, req, r == ESP_OK && pm == mode && ours == 1 && gen_inhibit_owns_bus() && twai_fake_installed() &&
          ft_installed_acc_code() == 0 && ft_installed_acc_mask() == 0xFFFFFFFFu, d);
}

static void judge_not_owned(const char *cs, const char *req, bool ok_reply, esp_err_t r)
{
    char d[400];
    twai_message_t m = { .identifier = STOCK_ID, .data_length_code = 8 };
    const long pm = page_num("mode"), ours = page_num("bus_ours"), viol = page_num("bus_violations");
    const long ref = page_num("refused_can_send");
    const bool owns = gen_inhibit_owns_bus();
    (void)can_send(&m, 0);
    const long counted = page_num("refused_can_send") - ref;
    snprintf(d, sizeof d, "reply 0x%x (want %sESP_OK); page mode %ld, bus_ours %ld, owns_bus %d, a can_send counted as "
             "refused %ld (want 0, 0, 0, 0); driver installed %d, enabled %d (want 0, 0); violations %ld (want 0)",
             (unsigned)r, ok_reply ? "" : "not ", pm, ours, owns, counted, twai_fake_installed(), can_is_enabled(), viol);
    judge(cs, req, (r == ESP_OK) == ok_reply && pm == 0 && ours == 0 && !owns && counted == 0 &&
          !twai_fake_installed() && !can_is_enabled() && viol == 0, d);
}

/* --------------------------------------------------------------- driving -- */

static void setup(void)
{
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();          /* port 0, as app_main sets it up (spec 3.3) */
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
}

static void teardown(void)
{
    g_watch = false;
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_run(1000);
    ft_stop_worker();
}

/* What a stock path would have left: a filter for one ID. */
static void narrow(void)
{
    can_set_filter((uint32_t)STOCK_ID << 21);
    can_set_mask(0x001FFFFFu);
}

static void arm_watched(const char *cs, const char *what, gen_inhibit_mode_t mode, unsigned points)
{
    char req[48];
    watch();
    const esp_err_t r = gen_inhibit_set_mode(mode, 500);
    snprintf(req, sizeof req, "%s_owned", what);
    judge_looks(cs, req, points);
    judge_armed(cs, what, r, (int)mode);
}

#ifndef GEN_INHIBIT_AUTOARM_MODE

/* OFF: owned until the driver goes, then not owned. The setter replies first, and the worker
 * releases the bus just after, in the same pass (about 1 ms later, 8.1 row 6). */
#define RELEASE_US 2000   /* 8.1 row 6: about 1 ms, the wait for a frame on the wire; and a tick of tolerance */
static void disarm(const char *cs)
{
    char d[256];
    watch();
    g_to_off = true;
    g_down_at = -1;
    const int sleeps0 = g_sleeps;       /* armed, the worker receives and does not sleep: a sleep ends the pass of OFF */
    const esp_err_t r = gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    const int64_t t_reply = ft_now();
    const int rx_reply = sl_rx_count();
    const bool up = twai_fake_installed(), ours = gen_inhibit_owns_bus();
    const long pm = page_num("mode");
    snprintf(d, sizeof d, "at the reply 0x%x: page mode %ld, driver installed %d, owns_bus %d, released %d (want ESP_OK, 0, 1, 1, 0)",
             (unsigned)r, pm, up, ours, g_down_at >= 0);
    judge(cs, "off_reply_first", r == ESP_OK && pm == 0 && up && ours && g_down_at < 0, d);
    for (int i = 0; i < 1000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1000);
    g_to_off = false;
    snprintf(d, sizeof d, "released %lld us after the reply (want at most %d), with %d receives between them and %d sleeps of the worker since the request (want 0, 0)",
             (long long)(g_down_at < 0 ? -1 : g_down_at - t_reply), RELEASE_US, g_down_rx - rx_reply, g_down_sleeps - sleeps0);
    judge(cs, "off_same_pass", g_down_at >= 0 && g_down_at - t_reply <= RELEASE_US && g_down_rx == rx_reply && g_down_sleeps == sleeps0, d);
    judge_looks(cs, "off_owned", 1u << DOWN_ENTER);
    judge_not_owned(cs, "off", true, r);
}

static void mode_case(const char *cs, gen_inhibit_mode_t mode)
{
    setup();
    judge_not_owned(cs, "boot", true, ESP_OK);
    narrow();
    arm_watched(cs, "first", mode, UP_POINTS);
    disarm(cs);
    narrow();
    arm_watched(cs, "again", mode, UP_POINTS);
    teardown();
}

static void change_case(const char *cs)
{
    setup();
    arm_watched(cs, "passive", GEN_INHIBIT_PASSIVE, UP_POINTS);
    arm_watched(cs, "to_observe", GEN_INHIBIT_OBSERVE, UP_POINTS | DOWN_POINTS);
    arm_watched(cs, "to_inhibit", GEN_INHIBIT_INHIBIT, UP_POINTS | DOWN_POINTS);
    teardown();
}

typedef enum { INSTALL, START, ALERTS } step_t;

static void fail_once(const char *cs, const char *what, step_t s, gen_inhibit_mode_t mode, unsigned points)
{
    char req[48], d[160];
    if (s == INSTALL) ft_fail_install_next();
    if (s == START) ft_fail_start_next();
    if (s == ALERTS) ft_fail_alerts_config(true);
    const int n0 = ft_install_count();
    points |= 1u << UP_ENTER;
    /* the alerts are enabled before the start (twai_port, tag 2026.12.30), so a failed one never reaches it */
    if (s == START) points |= 1u << START_ENTER;
    watch();
    const esp_err_t r = gen_inhibit_set_mode(mode, 500);
    ft_fail_alerts_config(false);
    /* read before the page, and before the worker's next pass */
    snprintf(req, sizeof req, "%s_owned", what);
    judge_looks(cs, req, points);
    judge_not_owned(cs, what, false, r);
    if (!(points & DOWN_POINTS))
    {
        /* 8.1 row 2 has no exit action: the driver never came up, so nothing takes it down */
        int downs = 0;
        for (int i = 0; i < g_looks; i++) downs += g_look[i].at == DOWN_ENTER;
        snprintf(req, sizeof req, "%s_row2", what);
        snprintf(d, sizeof d, "teardowns by the worker after the failed bring-up: %d (want 0)", downs);
        judge(cs, req, downs == 0, d);
    }
    ft_run(500000);
    snprintf(req, sizeof req, "%s_later", what);
    snprintf(d, sizeof d, "500 ms later: owns_bus %d, driver installed %d, enabled %d (want 0, 0, 0); installs %d (want "
             "at most 1)", gen_inhibit_owns_bus(), twai_fake_installed(), can_is_enabled(), ft_install_count() - n0);
    judge(cs, req, !gen_inhibit_owns_bus() && !twai_fake_installed() && !can_is_enabled() &&
          ft_install_count() - n0 <= 1, d);
}

/* 8.1 row 1 checks that the controller is running. It is not, so the arm is refused with the
 * driver up: owned until that driver goes, and not after it. */
static void not_running_case(const char *cs)
{
    static const struct { gen_inhibit_mode_t from, to; const char *req, *owned; } A[] = {
        { GEN_INHIBIT_OFF, GEN_INHIBIT_INHIBIT, "first", "first_owned" },
        { GEN_INHIBIT_PASSIVE, GEN_INHIBIT_OBSERVE, "change", "change_owned" } };
    setup();
    for (int i = 0; i < 2; i++)
    {
        if (A[i].from != GEN_INHIBIT_OFF) arm_watched(cs, "passive", A[i].from, UP_POINTS);
        watch();
        g_not_running = true;
        /* a change takes the old driver down first; then the only teardown is the last one */
        g_to_off = A[i].from == GEN_INHIBIT_OFF;
        const esp_err_t r = gen_inhibit_set_mode(A[i].to, 500);
        g_watch = g_watch && A[i].from == GEN_INHIBIT_OFF;
        for (int k = 0; k < 1000 && can_is_enabled(); k++) ft_run(10);
        ft_run(1000);
        g_to_off = false;
        judge_looks(cs, A[i].owned, UP_POINTS | 1u << DOWN_ENTER);
        judge_not_owned(cs, A[i].req, false, r);
    }
    arm_watched(cs, "last", GEN_INHIBIT_INHIBIT, UP_POINTS);
    teardown();
}

static void fail_case(const char *cs, step_t s)
{
    setup();
    fail_once(cs, "first", s, GEN_INHIBIT_INHIBIT, 0);
    arm_watched(cs, "next", GEN_INHIBIT_INHIBIT, UP_POINTS);
    disarm(cs);
    fail_once(cs, "again", s, GEN_INHIBIT_PASSIVE, 0);
    arm_watched(cs, "passive", GEN_INHIBIT_PASSIVE, UP_POINTS);
    fail_once(cs, "change", s, GEN_INHIBIT_OBSERVE, DOWN_POINTS);
    arm_watched(cs, "last", GEN_INHIBIT_INHIBIT, UP_POINTS);
    teardown();
}

#else

static void boot_case(const char *cs, bool fail)
{
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();
    narrow();
    ft_autostart_worker(true);            /* the worker starts when it is created */
    if (fail) ft_fail_install_next();
    g_ref0 = 0;                           /* since boot; no page before the init */
    g_looks = 0;
    g_watch = true;
    gen_inhibit_init();                   /* the auto-arm build arms here (spec 3.2) */
    ft_run(5000);
    judge_looks(cs, "owned", fail ? 1u << UP_ENTER : UP_POINTS);
    if (fail) judge_not_owned(cs, "refused", false, ESP_FAIL);   /* the boot has no caller to reply to */
    else judge_armed(cs, "armed", ESP_OK, GEN_INHIBIT_AUTOARM_MODE);
    teardown();
}

#endif

/* --------------------------------------------------------------- the main -- */

#ifdef GEN_INHIBIT_AUTOARM_MODE
static const char *const CASES[] = { "ar_boot", "ar_boot_fail" };
#else
static const char *const CASES[] = { "ar_observe", "ar_respond", "ar_inhibit", "ar_passive", "ar_change",
                                     "ar_fail_install", "ar_fail_start", "ar_fail_alerts", "ar_not_running" };
#endif

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (unsigned i = 0; i < sizeof CASES / sizeof CASES[0]; i++) printf("%s\n", CASES[i]);
        return 0;
    }
    const char *c = argv[1];
#ifdef GEN_INHIBIT_AUTOARM_MODE
    if      (!strcmp(c, "ar_boot"))         boot_case(c, false);
    else if (!strcmp(c, "ar_boot_fail"))    boot_case(c, true);
#else
    if      (!strcmp(c, "ar_observe"))      mode_case(c, GEN_INHIBIT_OBSERVE);
    else if (!strcmp(c, "ar_respond"))      mode_case(c, GEN_INHIBIT_RESPOND);
    else if (!strcmp(c, "ar_inhibit"))      mode_case(c, GEN_INHIBIT_INHIBIT);
    else if (!strcmp(c, "ar_passive"))      mode_case(c, GEN_INHIBIT_PASSIVE);
    else if (!strcmp(c, "ar_change"))       change_case(c);
    else if (!strcmp(c, "ar_fail_install")) fail_case(c, INSTALL);
    else if (!strcmp(c, "ar_fail_start"))   fail_case(c, START);
    else if (!strcmp(c, "ar_fail_alerts"))  fail_case(c, ALERTS);
    else if (!strcmp(c, "ar_not_running"))  not_running_case(c);
#endif
    else { fprintf(stderr, "no case %s\n", c); return 2; }
    printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", c, g_pass, g_bad, g_void);
    return (g_bad || g_void) ? 1 : 0;
}
