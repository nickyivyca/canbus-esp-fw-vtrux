/*
 * Spec 11 "A status reading is one snapshot" on the mock-HAL shim: the host half of its
 * spec 12.4 row (changed 2026-12-29, user, Q165), the reader and the worker on two threads.
 * Built by build.sh with NN_TEST=page_test.c and host_env.PAGE_BUILD_ARGS, one case per
 * process (`page_test <case>`; no argument lists the cases). Every case takes the device's
 * path: the page asks the worker (ft_page_by_worker(true)).
 *
 * What correct looks like comes from the spec, not the product:
 *   11: "The CAN worker makes the copy itself, between two frames, when the page asks for
 *   it (shared/state_copy). The page is built from that copy, never from the live counters.
 *   The worker never waits for the page." "The page shows the time of the last one and the
 *   longest one."
 *   11: "If the worker does not answer within 1 s, or a late copy is still being written,
 *   the page still answers. It says worker_answered false, and it leaves out every value
 *   that would come from the copy."
 *   12.4: "With a worker that does not answer, the page answers within 1.5 s with
 *   worker_answered false, and a late copy does not show on the next page"; "every reading
 *   balances" (5.2 item 6: queued + carried_in = sent + dropped + withdrawn + depth + held).
 *   11: uptime_ms is part of the page's one snapshot, so it is the copy's time. Without an
 *   answer, "that page still shows uptime_ms and reset_reason. They are the chip's own values
 *   and do not depend on the worker. uptime_ms is then the time at which the page is built"
 *   (added 2026-12-29, user, Q177).
 *
 * The names snapshot_us and snapshot_us_max, and the seven keys that a page without an answer
 * has, are the implementor's interface (2026-12-29): worker_answered, snapshot_us,
 * snapshot_us_max, uptime_ms, reset_reason, elf_sha256, boot_sha256.
 *
 * HOW A CASE SEES THE COPY. The product gives shared/state_copy a function that fills the
 * copy. The wrap of state_copy_create() puts this file's function around it: it records
 * when, and on which thread, each copy was made. It can make a copy take longer
 * (g_extra_us), or stop the worker inside it (g_stall_ms), as a task that is preempted
 * there. The product's own fill always runs, unchanged.
 *
 * THE TRAFFIC comes from the harness's step hook, one frame of the interlock set each
 * millisecond, so it goes on while the page waits for the worker.
 *
 * The cases:
 *   pg_modes       in each of the five modes, a page on a quiet bus: worker_answered true,
 *                  the mode, one copy, made by the worker's thread, not inside a receive.
 *   pg_live        live in INHIBIT, 2 s of pages read one after another while frames arrive:
 *                  every page answered and balanced, one copy each, uptime_ms the copy's.
 *   pg_not_live    after each copy is made and before the page takes it, 60 ms of traffic, a
 *                  refused can_send() (3.2) and a bus error: the page shows the copy's
 *                  uptime_ms and no later count, those of other tasks too.
 *   pg_no_wait     live, every VCM 0x051 is answered before the next one, no later with
 *                  pages than without them, and no skip.
 *   pg_held        live, the worker held through three pages: each comes 1 to 1.5 s after its
 *                  request, with worker_answered false and the seven keys and no other; its
 *                  uptime_ms is the time at which it is built, so it rises from page to page.
 *   pg_withdrawn   the worker runs again after such a page: the next page is answered, and
 *                  its uptime_ms is of its own request.
 *   pg_writing     the worker stops inside the copy for 2.6 s: the page that asked for it and
 *                  the next one both come within 1.5 s without an answer; when the copy has
 *                  ended, the page after it shows its own time, not that copy's.
 *   pg_times       copies that take 30, 400 and 30 us: snapshot_us is the last one's, and
 *                  snapshot_us_max the longest, also on a page without an answer.
 *
 * Not here: a copy's limit, 100 us on the WiCAN OBD and 200 us on the WiCAN Pro (its time on
 * the chip: the bench, tools/bench/snapshot_time.py).
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS. Gen-inhibit tester, 2026-12-29.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "can.h"
#include "spec_layer.h"
#include "twai_fake.h"
#include "state_copy.h"
#include "freertos/task.h"

#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS           1000LL
#define GO_LIVE_US   (2500 * MS)   /* spec 6.2's 1.5 s wake guard, and 1 s more */
#define ANSWER_US    (1000 * MS)   /* spec 11: the worker has 1 s */
#define PAGE_US      (1500 * MS)   /* spec 12.4: the page answers within 1.5 s */
#define RESET        "BROWNOUT"    /* the boot's reset reason, staged: not what a page would show by default */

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

/* ------------------------------------------------ the copy, as it is made -- */

esp_err_t __real_state_copy_create(const state_copy_config_t *cfg, state_copy_t **out);

static pthread_t g_reader;                 /* the thread that reads the pages */
static state_copy_fill_fn g_fill;
static int     g_copies;                   /* ended */
static int     g_begun;
static int     g_off_worker, g_in_receive; /* copies made elsewhere than spec 11 allows */
static int64_t g_copy_t0, g_copy_t1;       /* the last one begun: from, and to */
static int     g_copy_tx;                  /* device 0x051s completed when it was made */
static int     g_copy_vcm;                 /* VCM 0x051s delivered when it was made */
static int64_t g_extra_us;
static int     g_stall_ms;

static int g_vcm_n;
static int g_other_n;                      /* refused can_send()s, and bus errors: as many of each */
static int g_copy_other;                   /* that number when the copy was made */

static void fill(void *ctx, void *dst, size_t size)
{
    g_begun++;
    g_copy_t0 = ft_now();
    if (pthread_equal(pthread_self(), g_reader)) g_off_worker++;
    if (ft_in_receive()) g_in_receive++;
    g_copy_tx = ft_wire_count_id(0x051);
    g_copy_vcm = g_vcm_n;
    g_copy_other = g_other_n;
    g_fill(ctx, dst, size);
    /* the harness's clock moves 1 us at each read of it */
    for (int64_t i = 0; i < g_extra_us; i++) (void)esp_timer_get_time();
    while (g_stall_ms > 0)
    {
        g_stall_ms--;
        vTaskDelay(1);
    }
    g_copy_t1 = ft_now();
    g_copies++;
}

esp_err_t __wrap_state_copy_create(const state_copy_config_t *cfg, state_copy_t **out)
{
    state_copy_config_t c = *cfg;
    g_fill = c.fill;
    c.fill = fill;
    return __real_state_copy_create(&c, out);
}

/* --------------------------------------------------------------- the page -- */

typedef struct
{
    char    text[16384];
    int64_t t_req, t_ret;
    int     copies;          /* ended between the two */
} page_t;

/* One page, as the web server's task reads it. */
static void get(page_t *p)
{
    const int c0 = g_copies;
    memset(p->text, 0, sizeof p->text);
    p->t_req = ft_now();
    gen_inhibit_get_stats_json(p->text, sizeof p->text);
    p->t_ret = ft_now();
    p->copies = g_copies - c0;
}

static bool answered(const page_t *p) { return strstr(p->text, "\"worker_answered\":true") != NULL; }
static bool unanswered(const page_t *p) { return strstr(p->text, "\"worker_answered\":false") != NULL; }

static long long num_from(const char *s, const char *key)
{
    char k[64];
    snprintf(k, sizeof k, "\"%s\":", key);
    const char *q = s ? strstr(s, k) : NULL;
    if (!q) return -1;
    q += strlen(k);
    return (*q >= '0' && *q <= '9') ? strtoll(q, NULL, 10) : -1;
}

static long long num(const page_t *p, const char *key) { return num_from(p->text, key); }

/* A number in one class of "sched"."cls". */
static long long cls_num(const page_t *p, const char *cls, const char *key)
{
    char c[64], one[1024];
    snprintf(c, sizeof c, "\"%s\":{", cls);
    const char *s = strstr(p->text, "\"cls\":");
    s = s ? strstr(s, c) : NULL;
    const char *e = s ? strchr(s, '}') : NULL;
    if (!e || (size_t)(e - s) >= sizeof one) return -1;
    memcpy(one, s, (size_t)(e - s));
    one[e - s] = 0;
    return num_from(one, key);
}

static bool balances(const page_t *p)
{
    static const char *const CLS[] = { "inhibit", "probe", "telemetry" };
    static const char *const RIGHT[] = { "sent", "dropped", "withdrawn", "depth", "held" };
    for (int i = 0; i < 3; i++)
    {
        const long long q = cls_num(p, CLS[i], "queued"), c = cls_num(p, CLS[i], "carried_in");
        long long r = 0;
        for (int k = 0; k < 5; k++)
        {
            const long long v = cls_num(p, CLS[i], RIGHT[k]);
            if (v < 0) return false;
            r += v;
        }
        if (q < 0 || c < 0 || q + c != r) return false;
    }
    return true;
}

/* A page without an answer has no key but these seven. Gives the first other key. */
static bool only_own_keys(const page_t *p, char *other, size_t n)
{
    static const char *const OWN[] = { "worker_answered", "snapshot_us", "snapshot_us_max", "uptime_ms",
                                       "reset_reason", "elf_sha256", "boot_sha256" };
    other[0] = 0;
    for (const char *q = p->text; (q = strstr(q, "\":")) != NULL; q += 2)
    {
        const char *b = q;
        while (b > p->text && b[-1] != '"') b--;
        bool own = false;
        for (size_t i = 0; i < sizeof OWN / sizeof OWN[0]; i++)
            if (strlen(OWN[i]) == (size_t)(q - b) && !strncmp(OWN[i], b, (size_t)(q - b))) own = true;
        if (!own)
        {
            snprintf(other, n, "%.*s", (int)(q - b), b);
            return false;
        }
    }
    return true;
}

static bool names_and_times(const page_t *p)
{
    return strstr(p->text, "\"elf_sha256\":\"") && strstr(p->text, "\"boot_sha256\":") &&
           num(p, "snapshot_us") >= 0 && num(p, "snapshot_us_max") >= 0;
}

/* uptime_ms is of the time from a to b (us). */
static bool uptime_in(const page_t *p, int64_t a, int64_t b)
{
    const long long u = num(p, "uptime_ms");
    return u >= a / 1000 && u <= b / 1000;
}

/* The whole judgement of a page without an answer: two verdicts, the second (`<req>_chip`) on
 * the two values that are the chip's own. */
static void judge_unanswered(const char *cs, const char *req, const page_t *p, int64_t at_least)
{
    char d[400], other[64], chip[64];
    const int64_t took = p->t_ret - p->t_req;
    const bool own = only_own_keys(p, other, sizeof other);
    const size_t n = strcspn(p->text, "\n");
    const bool whole = p->text[0] == '{' && n > 1 && p->text[n - 1] == '}';
    snprintf(d, sizeof d, "after %lld us (want %lld to %lld); worker_answered %s (want false); a key of the copy: %s "
             "(want none); one whole object %d; the names and the copy times there %d", (long long)took,
             (long long)at_least, PAGE_US, unanswered(p) ? "false" : answered(p) ? "true" : "absent",
             own ? "none" : other, whole, names_and_times(p));
    judge(cs, req, unanswered(p) && !answered(p) && took >= at_least && took <= PAGE_US && own && whole &&
          names_and_times(p), d);
    const bool reason = strstr(p->text, "\"reset_reason\":\"" RESET "\"") != NULL;
    snprintf(chip, sizeof chip, "%s_chip", req);
    snprintf(d, sizeof d, "uptime_ms %lld (want the time the page is built: %lld to %lld); reset_reason " RESET " %d "
             "(want 1)", num(p, "uptime_ms"), (long long)((p->t_req + at_least) / 1000), (long long)(p->t_ret / 1000),
             reason);
    judge(cs, chip, uptime_in(p, p->t_req + at_least, p->t_ret) && reason, d);
}

/* ------------------------------------------------------------ the traffic -- */
/* The interlock set of force_test.c, in Drive: key on, contactors closed, SoC 50.00 %, no
 * VCM fault, shift 3, failed-start count 0, and the VCM's 0x051 with no torque asked. */
typedef struct { uint32_t id; uint8_t dlc; uint8_t d[8]; } frame_t;
static const frame_t SET[] = {
    { 0x592, 8, { 0x10 } },
    { 0x440, 8, { 11 << 2 } },
    { 0x411, 8, { (5000 >> 6) & 0xFF, (5000 & 0x3F) << 2 } },
    { 0x617, 8, { 0, 0, 0, 0, 0, 0, 0, 0xC8 } },
    { 0x639, 8, { 0, 0, 0, 0, 0, 0, 3 << 4 } },
    { 0x5A0, 8, { 0, 0, 0, 0x03, 0, 0, 0, 0 } },
    { 0x7A5, 8, { 0 } },           /* a frame the device has no use for */
    { 0x051, 6, { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 } },
};
#define N_SET ((int)(sizeof SET / sizeof SET[0]))
#define VCM_MAX 4096

static bool    g_traffic;
static int     g_next;
static uint8_t g_ctr;
static int64_t g_vcm_t[VCM_MAX];

static int     g_after_copy_ms;            /* traffic between a copy and the page's look */
static int     g_seen_copies;
static int     g_ran_after;
static int     g_depth;

static void send_next(void)
{
    const frame_t *f = &SET[g_next];
    uint8_t d[8];
    memcpy(d, f->d, 8);
    if (f->id == 0x051)
    {
        d[5] = (uint8_t)(g_ctr++ & 0x0F);
        if (g_vcm_n < VCM_MAX) g_vcm_t[g_vcm_n] = ft_now();
        g_vcm_n++;
    }
    ft_deliver(f->id, d, f->dlc);
    g_next = (g_next + 1) % N_SET;
}

/* After every step of the harness. Only the steps on the reader's thread count: the worker
 * is then parked in a blocking call. */
static void on_step(void)
{
    static int64_t t_last = -1;
    if (!pthread_equal(pthread_self(), g_reader)) return;
    if (g_traffic && ft_now() - t_last >= 1 * MS)
    {
        t_last = ft_now();
        send_next();
    }
    if (g_depth || g_after_copy_ms == 0 || g_copies == g_seen_copies) return;
    g_seen_copies = g_copies;
    g_ran_after++;
    g_depth++;
    /* what other tasks and the interrupt count: one refused transmit (3.2), one bus error */
    twai_message_t m;
    memset(&m, 0, sizeof m);
    m.identifier = 0x123;
    m.data_length_code = 8;
    if (can_send(&m, 0) != ESP_OK) g_other_n++;
    ft_set_bus_errors((uint32_t)g_other_n);
    for (int i = 0; i < g_after_copy_ms; i++) ft_run(1 * MS);
    g_depth--;
}

static void run_ms(int n) { for (int i = 0; i < n; i++) ft_run(1 * MS); }

static void setup(void)
{
    ft_reset();
    sl_reset(on_step);
    ft_page_by_worker(true);
    ft_set_reset_reason(ESP_RST_BROWNOUT);
    gen_inhibit_port_register();
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1 * MS);
}

static void teardown(void)
{
    g_traffic = false;
    g_after_copy_ms = 0;
    ft_hold_worker(false);
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    for (int i = 0; i < 3000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1 * MS);
    ft_stop_worker();
}

/* Arm INHIBIT and run the traffic until live, then 100 ms more. The page read here is a
 * page as any other. */
static bool go_live(const char *cs)
{
    static page_t p;
    const esp_err_t e = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    g_traffic = true;
    const int64_t end = ft_now() + GO_LIVE_US;
    while (e == ESP_OK && ft_now() < end)
    {
        run_ms(20);
        get(&p);
        if (strstr(p.text, "\"inhibit_live\":true"))
        {
            run_ms(100);
            return true;
        }
    }
    result(cs, "setup", "VOID", "never went live on the interlock set in Drive");
    return false;
}

/* ---------------------------------------------------------------- the cases -- */

static void pg_modes(const char *cs)
{
    static const struct { gen_inhibit_mode_t m; const char *name; } M[] = {
        { GEN_INHIBIT_OFF, "off" }, { GEN_INHIBIT_OBSERVE, "observe" }, { GEN_INHIBIT_RESPOND, "respond" },
        { GEN_INHIBIT_INHIBIT, "inhibit" }, { GEN_INHIBIT_PASSIVE, "passive" } };
    static page_t p;
    char d[300];
    setup();
    for (int i = 0; i < 5; i++)
    {
        if (M[i].m != GEN_INHIBIT_OFF && gen_inhibit_set_mode(M[i].m, 500) != ESP_OK)
        {
            result(cs, M[i].name, "VOID", "the mode change was refused");
            continue;
        }
        run_ms(5);
        g_off_worker = g_in_receive = 0;
        get(&p);
        snprintf(d, sizeof d, "worker_answered %s, mode %lld (want true, %d), after %lld us (want at most %lld); copies "
                 "%d (want 1), not by the worker %d, inside a receive %d (want 0, 0); uptime_ms %lld, the copy at "
                 "%lld us", answered(&p) ? "true" : "not true", num(&p, "mode"), (int)M[i].m,
                 (long long)(p.t_ret - p.t_req), ANSWER_US, p.copies, g_off_worker, g_in_receive,
                 num(&p, "uptime_ms"), (long long)g_copy_t0);
        judge(cs, M[i].name, answered(&p) && num(&p, "mode") == (int)M[i].m && p.t_ret - p.t_req <= ANSWER_US &&
              p.copies == 1 && !g_off_worker && !g_in_receive && uptime_in(&p, g_copy_t0, g_copy_t1), d);
    }
    teardown();
}

static void pg_live(const char *cs)
{
    static page_t p;
    char d[300];
    setup();
    if (go_live(cs))
    {
        int reads = 0, ans = 0, bal = 0, one = 0, up = 0, live = 0;
        g_off_worker = g_in_receive = 0;
        const int tx0 = ft_wire_count_id(0x051);
        const int64_t end = ft_now() + 2000 * MS;
        while (ft_now() < end)
        {
            get(&p);
            reads++;
            ans += answered(&p);
            bal += balances(&p);
            one += p.copies == 1;
            up += uptime_in(&p, g_copy_t0, g_copy_t1);
            live += strstr(p.text, "\"inhibit_live\":true") != NULL;
        }
        const int tx = ft_wire_count_id(0x051) - tx0;
        snprintf(d, sizeof d, "%d pages in 2 s, live on %d, %d device 0x051 meanwhile", reads, live, tx);
        if (reads < 100 || live != reads || tx < 100) result(cs, "setup", "VOID", d);
        else judge(cs, "setup", true, d);
        snprintf(d, sizeof d, "worker_answered true on %d of %d", ans, reads);
        judge(cs, "answered", ans == reads, d);
        snprintf(d, sizeof d, "queued + carried_in = sent + dropped + withdrawn + depth + held in every class on %d of "
                 "%d", bal, reads);
        judge(cs, "balances", bal == reads, d);
        snprintf(d, sizeof d, "one copy on %d of %d; not by the worker %d, inside a receive %d (want 0, 0); uptime_ms "
                 "the copy's on %d", one, reads, g_off_worker, g_in_receive, up);
        judge(cs, "worker_copies", one == reads && !g_off_worker && !g_in_receive && up == reads, d);
    }
    teardown();
}

static void pg_not_live(const char *cs)
{
    static page_t p;
    char d[400];
    setup();
    if (go_live(cs))
    {
        int reads = 0, up = 0, tx_ok = 0, ctr = 0, sent = 0, bal = 0, moved = 0, ref = 0, bus = 0, errn = 0;
        g_seen_copies = g_copies;
        g_after_copy_ms = 60;
        for (int i = 0; i < 20; i++)
        {
            g_ran_after = 0;
            get(&p);
            reads++;
            /* the live values went on, by several 0x051s: else the case shows nothing */
            moved += g_ran_after == 1 && p.t_ret - g_copy_t1 >= 50 * MS &&
                     ft_wire_count_id(0x051) >= g_copy_tx + 3 && g_vcm_n >= g_copy_vcm + 3 &&
                     g_other_n == g_copy_other + 1;
            sent += cls_num(&p, "inhibit", "sent") >= 1 && cls_num(&p, "inhibit", "sent") <= g_copy_tx;
            ref += num(&p, "refused_can_send") == g_copy_other;
            bus += num(&p, "bus_error") == g_copy_other;
            errn += num(&p, "err_n") == g_copy_other;
            up += uptime_in(&p, g_copy_t0, g_copy_t1);
            tx_ok += num(&p, "tx_ok") >= 1 && num(&p, "tx_ok") <= g_copy_tx;
            ctr += num(&p, "ctr_ok") >= 1 && num(&p, "ctr_ok") <= g_copy_vcm;
            bal += balances(&p);
        }
        g_after_copy_ms = 0;
        snprintf(d, sizeof d, "60 ms of traffic between the copy and the page on %d of %d pages", moved, reads);
        if (moved != reads) result(cs, "setup", "VOID", d);
        else judge(cs, "setup", true, d);
        snprintf(d, sizeof d, "uptime_ms is the copy's on %d of %d; the last: %lld ms, the copy at %lld us, the page at "
                 "%lld us", up, reads, num(&p, "uptime_ms"), (long long)g_copy_t0, (long long)p.t_ret);
        judge(cs, "uptime", up == reads, d);
        snprintf(d, sizeof d, "tx_ok no more than the 0x051s completed at the copy on %d, ctr_ok no more than the VCM "
                 "0x051s sent by then on %d, balanced on %d, of %d; the last: tx_ok %lld of %d, ctr_ok %lld of %d",
                 tx_ok, ctr, bal, reads, num(&p, "tx_ok"), g_copy_tx, num(&p, "ctr_ok"), g_copy_vcm);
        judge(cs, "counters", tx_ok == reads && ctr == reads && bal == reads, d);
        snprintf(d, sizeof d, "cls.inhibit.sent no more than the 0x051s completed at the copy on %d of %d; the last: "
                 "%lld of %d", sent, reads, cls_num(&p, "inhibit", "sent"), g_copy_tx);
        judge(cs, "sched", sent == reads, d);
        snprintf(d, sizeof d, "one refused can_send and one bus error after each copy; the copy's own number on the page: "
                 "refused_can_send on %d, drv.bus_error on %d, err_n on %d, of %d; the last: %lld, %lld, %lld (want %d)",
                 ref, bus, errn, reads, num(&p, "refused_can_send"), num(&p, "bus_error"), num(&p, "err_n"),
                 g_copy_other);
        judge(cs, "other_tasks", ref == reads && bus == reads && errn == reads, d);
    }
    teardown();
}

/* The VCM 0x051s from number a to b: how many had a device 0x051 queued before the next
 * one, and the longest time to it. */
static int answers(int a, int b, int64_t *longest)
{
    int n = 0, s = 0;
    *longest = 0;
    for (int i = a; i < b; i++)
    {
        while (s < ft_sent_count() && (ft_sent(s)->id != 0x051 || ft_sent(s)->foreign ||
                                       ft_sent(s)->t_queued < g_vcm_t[i])) s++;
        if (s < ft_sent_count() && ft_sent(s)->t_queued < g_vcm_t[i + 1])
        {
            const int64_t dt = ft_sent(s)->t_queued - g_vcm_t[i];
            if (dt > *longest) *longest = dt;
            n++;
        }
    }
    return n;
}

static void pg_no_wait(const char *cs)
{
    static page_t p;
    char d[300];
    setup();
    if (go_live(cs))
    {
        int64_t without, with;
        const int a = g_vcm_n;
        run_ms(1000);
        const int b = g_vcm_n;
        int reads = 0;
        const int64_t end = ft_now() + 2000 * MS;
        while (ft_now() < end) { get(&p); reads++; }
        const int c = g_vcm_n - 1;      /* the last one has no next one yet */
        const int n1 = answers(a, b, &without), n2 = answers(b, c, &with);
        const long long skips = num(&p, "skips_withdrawn") + num(&p, "skips_late");
        snprintf(d, sizeof d, "no page read: %d of %d VCM 0x051 answered, the longest after %lld us", n1, b - a,
                 (long long)without);
        if (b - a < 100 || n1 != b - a || reads < 100 || g_vcm_n >= VCM_MAX) result(cs, "setup", "VOID", d);
        else judge(cs, "setup", true, d);
        /* the clock's own cost of a copy is a few us; a wait for the page is a tick or more */
        snprintf(d, sizeof d, "%d pages: %d of %d VCM 0x051 answered before the next, the longest after %lld us (want at "
                 "most %lld), skips %lld (want 0)", reads, n2, c - b, (long long)with, (long long)without + 100, skips);
        judge(cs, "answers", n2 == c - b && with <= without + 100 && skips == 0, d);
    }
    teardown();
}

static void pg_held(const char *cs)
{
    static page_t p;
    setup();
    if (go_live(cs))
    {
        g_traffic = false;
        ft_hold_worker(true);
        for (int i = 0; i < 3; i++)
        {
            static const char *const REQ[] = { "held", "held_2nd", "held_3rd" };
            get(&p);
            judge_unanswered(cs, REQ[i], &p, ANSWER_US);
        }
        ft_hold_worker(false);
    }
    teardown();
}

static void pg_withdrawn(const char *cs)
{
    static page_t p;
    char d[300];
    setup();
    if (gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500) != ESP_OK)
        result(cs, "setup", "VOID", "OBSERVE was refused");
    else
    {
        g_traffic = true;
        run_ms(100);
        ft_hold_worker(true);
        get(&p);
        ft_hold_worker(false);
        judge_unanswered(cs, "held", &p, ANSWER_US);
        const int64_t t_free = ft_now();
        run_ms(500);
        get(&p);
        snprintf(d, sizeof d, "worker held until %lld us; the next page, asked at %lld us: worker_answered %s, "
                 "uptime_ms %lld (want true, from %lld to %lld)", (long long)t_free, (long long)p.t_req,
                 answered(&p) ? "true" : "not true", num(&p, "uptime_ms"), (long long)(p.t_req / 1000),
                 (long long)(p.t_ret / 1000));
        judge(cs, "next_page", answered(&p) && uptime_in(&p, p.t_req, p.t_ret), d);
        /* and with no turn of the worker between the two pages */
        ft_hold_worker(true);
        get(&p);
        ft_hold_worker(false);
        judge_unanswered(cs, "held_again", &p, ANSWER_US);
        get(&p);
        snprintf(d, sizeof d, "asked at once when the worker is let go, at %lld us: worker_answered %s, uptime_ms %lld "
                 "(want true, from %lld to %lld)", (long long)p.t_req, answered(&p) ? "true" : "not true",
                 num(&p, "uptime_ms"), (long long)(p.t_req / 1000), (long long)(p.t_ret / 1000));
        judge(cs, "page_at_once", answered(&p) && uptime_in(&p, p.t_req, p.t_ret), d);
    }
    teardown();
}

static void pg_writing(const char *cs)
{
    static page_t p;
    char d[400];
    setup();
    get(&p);
    if (!answered(&p)) result(cs, "setup", "VOID", "the first page has no answer");
    else
    {
        const int c0 = g_copies, b0 = g_begun;
        g_stall_ms = 2600;
        get(&p);
        const bool stopped = g_begun == b0 + 1 && g_copies == c0;
        const int64_t t_late = g_copy_t0;
        judge_unanswered(cs, "asked", &p, ANSWER_US);
        get(&p);
        const bool still = g_begun == b0 + 1 && g_copies == c0;
        judge_unanswered(cs, "still_written", &p, 0);
        for (int i = 0; i < 5000 && g_copies == c0; i++) ft_run(1 * MS);
        const bool ended = g_copies == c0 + 1;
        snprintf(d, sizeof d, "the copy of %lld us was being written at the first page's end %d and at the second's %d, and "
                 "ended at %lld us (%d)", (long long)t_late, stopped, still, (long long)g_copy_t1, ended);
        if (!stopped || !still || !ended) result(cs, "setup", "VOID", d);
        else judge(cs, "setup", true, d);
        run_ms(300);
        get(&p);
        snprintf(d, sizeof d, "after it ended, asked at %lld us: worker_answered %s, uptime_ms %lld (want true, from %lld "
                 "to %lld; the late copy's is %lld)", (long long)p.t_req, answered(&p) ? "true" : "not true",
                 num(&p, "uptime_ms"), (long long)(p.t_req / 1000), (long long)(p.t_ret / 1000),
                 (long long)(t_late / 1000));
        judge(cs, "next_page", answered(&p) && uptime_in(&p, p.t_req, p.t_ret), d);
    }
    teardown();
}

/* The copy's own work costs the harness's clock a few us at most. */
#define OWN_US 15

static void pg_times(const char *cs)
{
    static const struct { int us; int max; const char *name; } C[] = {
        { 30, 30, "first" }, { 400, 400, "longer" }, { 30, 400, "shorter" } };
    static page_t p;
    char d[300];
    setup();
    for (int i = 0; i < 3; i++)
    {
        g_extra_us = C[i].us;
        run_ms(5);
        get(&p);
        const long long last = num(&p, "snapshot_us"), max = num(&p, "snapshot_us_max");
        snprintf(d, sizeof d, "a copy of %d us: snapshot_us %lld, snapshot_us_max %lld (want %d and %d, to %d more)",
                 C[i].us, last, max, C[i].us, C[i].max, OWN_US);
        judge(cs, C[i].name, answered(&p) && last >= C[i].us && last <= C[i].us + OWN_US && max >= C[i].max &&
              max <= C[i].max + OWN_US, d);
    }
    ft_hold_worker(true);
    get(&p);
    ft_hold_worker(false);
    const long long last = num(&p, "snapshot_us"), max = num(&p, "snapshot_us_max");
    snprintf(d, sizeof d, "a page without an answer: snapshot_us %lld, snapshot_us_max %lld (want 30 and 400, to %d "
             "more: the last copy's and the longest)", last, max, OWN_US);
    judge(cs, "no_answer", unanswered(&p) && last >= 30 && last <= 30 + OWN_US && max >= 400 && max <= 400 + OWN_US, d);
    teardown();
}

/* --------------------------------------------------------------- the main -- */

typedef struct { const char *name; void (*fn)(const char *); } case_t;

static const case_t CASES[] = {
    { "pg_modes", pg_modes },
    { "pg_live", pg_live },
    { "pg_not_live", pg_not_live },
    { "pg_no_wait", pg_no_wait },
    { "pg_held", pg_held },
    { "pg_withdrawn", pg_withdrawn },
    { "pg_writing", pg_writing },
    { "pg_times", pg_times },
};
#define N_CASES ((int)(sizeof CASES / sizeof CASES[0]))

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (int i = 0; i < N_CASES; i++) printf("%s\n", CASES[i].name);
        return 0;
    }
    g_reader = pthread_self();
    for (int i = 0; i < N_CASES; i++)
    {
        if (strcmp(argv[1], CASES[i].name)) continue;
        CASES[i].fn(CASES[i].name);
        if (g_pass + g_bad + g_void == 0) result(argv[1], "ran", "VOID", "no verdict");
        printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", argv[1], g_pass, g_bad, g_void);
        return (g_bad || g_void) ? 1 : 0;
    }
    fprintf(stderr, "no case %s\n", argv[1]);
    return 2;
}
