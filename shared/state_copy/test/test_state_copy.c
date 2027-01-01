/*
 * shared/state_copy against its SPEC.md, S1 to S8 and S10: the reader and the
 * owner on two threads, in every order of the two that the spec names. The
 * cases are written from the spec and the public header, not from the code.
 *
 * The test controls the order. The component's only platform calls are
 * vTaskDelay(), xTaskGetTickCount() and esp_timer_get_time(); the test defines
 * them. The project's two functions, fill and wake, are the test's too. A gate
 * at vTaskDelay, at wake, and at the start and the middle of fill can hold the
 * thread that reaches it until the test opens it.
 *
 * One tick passes at each vTaskDelay(1), and only there, so a reader that
 * does not sleep sees no time pass. After 20000 looks with no sleep, the test
 * calls it a spin and lets a tick pass.
 *
 * One process per case (main's argument). A step that does not come within
 * 20 s is a FAIL, not a hang.
 */
#include "state_copy.h"
#include "freertos/task.h"
#include "esp_timer.h"

#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

static atomic_int g_fails, g_checks;
static const char *g_case = "?";

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)

static void stuck(const char *what)
{
    printf("FAIL %s: stuck, waiting for %s\n", g_case, what);
    fflush(stdout);
    _Exit(1);
}

/* ------------------------------------------------------------- the gates -- */

typedef enum { G_DELAY, G_WAKE, G_FILL_IN, G_FILL_MID, N_GATES } gate_t;
static const char *const GATE[N_GATES] = {"the reader's sleep", "the wake", "the copy's start", "the copy's middle"};

static pthread_mutex_t g_mx = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_cv = PTHREAD_COND_INITIALIZER;
static bool g_shut[N_GATES];
static int g_at[N_GATES];       /* threads held there now */

static void cv_wait(const char *what)
{
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    t.tv_sec += 20;
    if (pthread_cond_timedwait(&g_cv, &g_mx, &t) != 0) { stuck(what); }
}

/* Called by the thread that arrives. */
static void gate(gate_t g)
{
    pthread_mutex_lock(&g_mx);
    if (g_shut[g])
    {
        g_at[g]++;
        pthread_cond_broadcast(&g_cv);
        while (g_shut[g]) { cv_wait("the test to open a gate"); }
        g_at[g]--;
        pthread_cond_broadcast(&g_cv);
    }
    pthread_mutex_unlock(&g_mx);
}

static void gate_shut(gate_t g) { pthread_mutex_lock(&g_mx); g_shut[g] = true; pthread_mutex_unlock(&g_mx); }
static void gate_open(gate_t g)
{
    pthread_mutex_lock(&g_mx);
    g_shut[g] = false;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mx);
}
static void gate_reached(gate_t g)
{
    pthread_mutex_lock(&g_mx);
    while (g_at[g] == 0) { cv_wait(GATE[g]); }
    pthread_mutex_unlock(&g_mx);
}

/* ---------------------------------------------------------- the platform -- */

static pthread_t g_owner_th;
static _Thread_local bool t_owner;

static atomic_uint g_tick;
static atomic_int g_delays, g_delay_not_1, g_owner_delays, g_spins;
static atomic_int g_tick_reads_since_sleep, g_owner_ticks, g_timer_calls;
static _Atomic int64_t g_time_us;

void vTaskDelay(TickType_t ticks)
{
    g_delays++;
    if (ticks != 1) { g_delay_not_1++; }
    if (t_owner) { g_owner_delays++; }
    gate(G_DELAY);
    g_tick_reads_since_sleep = 0;
    g_tick += ticks;
}

TickType_t xTaskGetTickCount(void)
{
    if (t_owner) { g_owner_ticks++; }
    if (++g_tick_reads_since_sleep > 20000)
    {
        g_tick_reads_since_sleep = 0;
        g_spins++;
        g_tick++;
    }
    return g_tick;
}

int64_t esp_timer_get_time(void)
{
    g_timer_calls++;
    return g_time_us;
}

/* ----------------------------------------------------------- the project -- */

/* The owner's state: every word has the same value, so a copy that mixes two
 * states shows. Only the owner thread touches it. */
#define WORDS 256
typedef struct { uint32_t w[WORDS]; } state_t;
static state_t g_state;
static atomic_int g_fills, g_wakes, g_fill_not_owner, g_fill_bad_size;
static atomic_int g_fill_us;    /* how long the next copies take */
static size_t g_size = sizeof(state_t);
static int g_ctx_token;
static atomic_int g_ctx_bad;

static void state_set(uint32_t v) { for (int i = 0; i < WORDS; i++) { g_state.w[i] = v; } }

static void fill(void *ctx, void *dst, size_t size)
{
    const size_t half = size / 2;
    g_fills++;
    if (ctx != &g_ctx_token) { g_ctx_bad++; }
    if (!t_owner) { g_fill_not_owner++; }
    if (size != g_size) { g_fill_bad_size++; }
    gate(G_FILL_IN);
    memcpy(dst, &g_state, half);
    gate(G_FILL_MID);
    memcpy((char *)dst + half, (const char *)&g_state + half, size - half);
    g_time_us += g_fill_us;
}

static void wake(void *ctx)
{
    if (ctx != &g_ctx_token) { g_ctx_bad++; }
    g_wakes++;
    gate(G_WAKE);
}

/* ----------------------------------------------- the reader's own buffer -- */

#define CANARY 0xA5u
typedef struct { uint8_t before[16]; state_t s; uint8_t after[16]; } out_t;

static void out_init(out_t *o) { memset(o, CANARY, sizeof(*o)); }
static bool all_canary(const uint8_t *p, size_t n)
{
    for (size_t i = 0; i < n; i++) { if (p[i] != CANARY) { return false; } }
    return true;
}
static bool out_untouched(const out_t *o) { return all_canary((const uint8_t *)o, sizeof(*o)); }
/* A whole copy of the state `v`, and nothing written round it. */
static bool out_is(const out_t *o, uint32_t v)
{
    for (int i = 0; i < WORDS; i++) { if (o->s.w[i] != v) { return false; } }
    return all_canary(o->before, 16) && all_canary(o->after, 16);
}

/* ----------------------------------------------------------- the threads -- */

static state_copy_t *g_sc;

/* The owner: does what the test posts, one thing at a time. */
typedef enum { O_IDLE, O_SERVE, O_SET, O_QUIT } owner_do_t;
static owner_do_t g_o_do;
static uint32_t g_o_arg;
static bool g_o_served;

static void *owner_main(void *arg)
{
    (void)arg;
    t_owner = true;
    for (;;)
    {
        owner_do_t d;
        bool served = false;
        pthread_mutex_lock(&g_mx);
        while (g_o_do == O_IDLE) { pthread_cond_wait(&g_cv, &g_mx); }
        d = g_o_do;
        pthread_mutex_unlock(&g_mx);
        if (d == O_QUIT) { return NULL; }
        if (d == O_SERVE) { served = state_copy_serve(g_sc); }
        if (d == O_SET) { state_set(g_o_arg); }
        pthread_mutex_lock(&g_mx);
        g_o_served = served;
        g_o_do = O_IDLE;
        pthread_cond_broadcast(&g_cv);
        pthread_mutex_unlock(&g_mx);
    }
}

static void owner_post(owner_do_t d, uint32_t arg)
{
    pthread_mutex_lock(&g_mx);
    while (g_o_do != O_IDLE) { cv_wait("the owner"); }
    g_o_arg = arg;
    g_o_do = d;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mx);
}
static bool owner_result(void)
{
    bool r;
    pthread_mutex_lock(&g_mx);
    while (g_o_do != O_IDLE) { cv_wait("the owner's call to return"); }
    r = g_o_served;
    pthread_mutex_unlock(&g_mx);
    return r;
}
static bool serve(void) { owner_post(O_SERVE, 0); return owner_result(); }
static void set_state(uint32_t v) { owner_post(O_SET, v); (void)owner_result(); }

/* A reader on a thread of its own. */
typedef struct {
    pthread_t th;
    out_t out;
    TickType_t wait;
    state_copy_result_t rc;
    atomic_bool done;
} reader_t;

static void *reader_main(void *arg)
{
    reader_t *r = arg;
    r->rc = state_copy_read(g_sc, &r->out.s, r->wait);
    pthread_mutex_lock(&g_mx);
    r->done = true;
    pthread_cond_broadcast(&g_cv);
    pthread_mutex_unlock(&g_mx);
    return NULL;
}
static void reader_start(reader_t *r, TickType_t wait)
{
    out_init(&r->out);
    r->wait = wait;
    r->done = false;
    if (pthread_create(&r->th, NULL, reader_main, r) != 0) { stuck("a thread"); }
}
static state_copy_result_t reader_join(reader_t *r)
{
    pthread_mutex_lock(&g_mx);
    while (!r->done) { cv_wait("the reader's call to return"); }
    pthread_mutex_unlock(&g_mx);
    pthread_join(r->th, NULL);
    return r->rc;
}

static void start(bool with_wake)
{
    state_copy_config_t cfg;
    memset(&cfg, 0, sizeof(cfg));
    cfg.size = g_size;
    cfg.fill = fill;
    cfg.wake = with_wake ? wake : NULL;
    cfg.ctx = &g_ctx_token;
    CHECK(state_copy_create(&cfg, &g_sc) == ESP_OK && g_sc != NULL);
    if (pthread_create(&g_owner_th, NULL, owner_main, NULL) != 0) { stuck("a thread"); }
}

/* Every case ends here: what holds in all of them. */
static void finish(void)
{
    owner_post(O_QUIT, 0);
    pthread_join(g_owner_th, NULL);
    g_o_do = O_IDLE;                        /* for a case that starts another */
    CHECK(g_fill_not_owner == 0);          /* S1: the owner makes the copy */
    CHECK(g_fill_bad_size == 0 && g_ctx_bad == 0);
    CHECK(g_owner_delays == 0);             /* S4: the owner's call never waits */
    CHECK(g_owner_ticks == 0);
    CHECK(g_delay_not_1 == 0);              /* S3: looks once per tick */
    CHECK(g_spins == 0);                    /* S3: sleeps while it waits */
}

/* ------------------------------------------------------------- the cases -- */

/* One request answered while the reader sleeps, with the state `v`. */
static void one_copy(uint32_t v)
{
    reader_t r;
    set_state(v);
    gate_shut(G_DELAY);
    reader_start(&r, 1000);
    gate_reached(G_DELAY);
    CHECK(serve());
    gate_open(G_DELAY);
    CHECK(reader_join(&r) == STATE_COPY_OK);
    CHECK(out_is(&r.out, v));
}

static void case_copy(void)
{
    reader_t a, b;
    g_case = "S1/S3: the reader gets a whole copy of the owner's state, in its own buffer";
    start(true);
    one_copy(7);
    CHECK(g_fills == 1);

    g_case = "S3: the copy in the reader's buffer does not change with a later one";
    set_state(8);
    gate_shut(G_DELAY);
    reader_start(&a, 1000);
    gate_reached(G_DELAY);
    CHECK(serve());
    gate_open(G_DELAY);
    CHECK(reader_join(&a) == STATE_COPY_OK && out_is(&a.out, 8));
    set_state(9);
    gate_shut(G_DELAY);
    reader_start(&b, 1000);
    gate_reached(G_DELAY);
    CHECK(serve());
    gate_open(G_DELAY);
    CHECK(reader_join(&b) == STATE_COPY_OK && out_is(&b.out, 9));
    CHECK(out_is(&a.out, 8));
    finish();
}

static void case_sizes(void)
{
    static const size_t SIZES[] = {1, 3, 4, 5, 255, 1023, sizeof(state_t)};
    g_case = "S2: the copy has the size that the project gave, and no byte more";
    for (size_t i = 0; i < sizeof(SIZES) / sizeof(SIZES[0]); i++)
    {
        reader_t r;
        const size_t n = SIZES[i];
        g_size = n;
        start(true);
        set_state(0x01010101u * (uint32_t)(i + 1));
        gate_shut(G_DELAY);
        reader_start(&r, 1000);
        gate_reached(G_DELAY);
        CHECK(serve());
        gate_open(G_DELAY);
        CHECK(reader_join(&r) == STATE_COPY_OK);
        for (size_t k = 0; k < n; k++) { if (((uint8_t *)&r.out.s)[k] != i + 1) { CHECK(!"a byte is wrong"); break; } }
        CHECK(all_canary(r.out.before, 16));
        CHECK(all_canary((uint8_t *)&r.out.s + n, sizeof(out_t) - 16 - n));
        finish();
    }
}

static void case_timeout(void)
{
    reader_t r;
    unsigned t0;
    g_case = "S3: with no answer the reader's call ends after the time it gave, with \"no answer\", having slept a tick at a time";
    start(true);
    t0 = g_tick;
    reader_start(&r, 50);
    CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
    CHECK(g_tick - t0 >= 50 && g_tick - t0 <= 51);
    CHECK((unsigned)g_delays == g_tick - t0);
    CHECK(out_untouched(&r.out) && g_fills == 0);

    g_case = "S3: the same across the wrap of the tick count";
    g_tick = 0xFFFFFFF0u;
    reader_start(&r, 50);
    CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
    CHECK(g_tick >= 34 && g_tick <= 35);
    g_tick = 0xFFFFFFF0u;
    set_state(3);
    gate_shut(G_DELAY);
    reader_start(&r, 50);
    gate_reached(G_DELAY);
    CHECK(serve());
    gate_open(G_DELAY);
    CHECK(reader_join(&r) == STATE_COPY_OK && out_is(&r.out, 3));
    finish();
}

static void case_no_request(void)
{
    reader_t r;
    int timers;
    g_case = "S4: with no request the owner's call makes no copy and reads no clock";
    start(true);
    for (int i = 0; i < 100; i++) { CHECK(!serve()); }
    CHECK(g_fills == 0 && g_timer_calls == 0);

    g_case = "S4: one request, one copy, however often the owner calls";
    set_state(4);
    gate_shut(G_DELAY);
    reader_start(&r, 1000);
    gate_reached(G_DELAY);
    CHECK(serve());
    timers = g_timer_calls;
    for (int i = 0; i < 100; i++) { CHECK(!serve()); }      /* the reader has not looked yet */
    CHECK(g_fills == 1 && g_timer_calls == timers);
    set_state(5);
    gate_open(G_DELAY);
    CHECK(reader_join(&r) == STATE_COPY_OK && out_is(&r.out, 4));
    for (int i = 0; i < 100; i++) { CHECK(!serve()); }
    CHECK(g_fills == 1);
    finish();
}

static void case_busy(void)
{
    reader_t a, b;
    int delays;
    g_case = "S6: a second reader gets \"busy\" at once, and the first request is still answered";
    start(true);
    set_state(6);
    gate_shut(G_DELAY);
    reader_start(&a, 1000);
    gate_reached(G_DELAY);
    delays = g_delays;
    reader_start(&b, 1000);
    CHECK(reader_join(&b) == STATE_COPY_BUSY);
    CHECK(g_delays == delays && out_untouched(&b.out));
    CHECK(serve());
    CHECK(g_fills == 1);

    g_case = "S6: \"busy\" too while the first reader has its copy but has not looked yet";
    reader_start(&b, 1000);
    CHECK(reader_join(&b) == STATE_COPY_BUSY);
    CHECK(out_untouched(&b.out));
    gate_open(G_DELAY);
    CHECK(reader_join(&a) == STATE_COPY_OK && out_is(&a.out, 6));

    g_case = "S6: the next request is free to go";
    one_copy(61);
    finish();
}

static void case_withdrawn(void)
{
    reader_t r;
    g_case = "S7: a request that the owner has not begun is withdrawn at the timeout: no copy is made for it";
    start(true);
    set_state(10);
    reader_start(&r, 5);
    CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
    CHECK(!serve() && !serve());
    CHECK(g_fills == 0);

    g_case = "S7: after a withdrawal the next request is free to go, and gets its own copy";
    one_copy(11);
    CHECK(g_fills == 1);
    finish();
}

static void case_never_answers(void)
{
    reader_t r;
    g_case = "S7: an owner that never answers: each request ends with \"no answer\", none with \"busy\"";
    start(true);
    for (int i = 0; i < 200; i++)
    {
        reader_start(&r, (TickType_t)(1 + i % 7));
        CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
        CHECK(out_untouched(&r.out));
    }
    CHECK(g_fills == 0);

    g_case = "S7: and when it comes back, the next request is answered";
    one_copy(12);
    finish();
}

/* The owner is held in a copy, at `where`, past the reader's timeout. */
static void late_copy(gate_t where)
{
    reader_t r;
    const int fills = g_fills;
    g_case = where == G_FILL_IN ? "S7: a copy begun before the timeout and held at its start"
                                : "S7: a copy begun before the timeout and held half written";
    set_state(20);
    gate_shut(where);
    gate_shut(G_DELAY);
    reader_start(&r, 5);
    gate_reached(G_DELAY);
    owner_post(O_SERVE, 0);
    gate_reached(where);
    gate_open(G_DELAY);
    CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
    CHECK(out_untouched(&r.out));

    /* Until that copy is finished, a new request gets "busy" at once. */
    for (int i = 0; i < 20; i++)
    {
        const int delays = g_delays;
        reader_start(&r, 5);
        CHECK(reader_join(&r) == STATE_COPY_BUSY);
        CHECK(g_delays == delays && out_untouched(&r.out));
    }

    /* It is finished, and never returned: with the owner away again, the next
     * request has no answer. */
    gate_open(where);
    (void)owner_result();
    CHECK(g_fills == fills + 1);
    reader_start(&r, 5);
    CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
    CHECK(out_untouched(&r.out));
    CHECK(!serve());
    CHECK(g_fills == fills + 1);

    /* And with the owner back, the next request gets the new state. */
    one_copy(21);
    CHECK(g_fills == fills + 2);
}

static void case_late(void)
{
    start(true);
    late_copy(G_FILL_IN);
    late_copy(G_FILL_MID);
    late_copy(G_FILL_MID);
    finish();
}

static void case_late_then_waiting(void)
{
    reader_t r;
    g_case = "S7: a late copy that is finished just before the next request is not its answer";
    start(true);
    for (int i = 0; i < 5; i++)
    {
        set_state(30);
        gate_shut(G_FILL_MID);
        gate_shut(G_DELAY);
        reader_start(&r, 3);
        gate_reached(G_DELAY);
        owner_post(O_SERVE, 0);
        gate_reached(G_FILL_MID);
        gate_open(G_DELAY);
        CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER);
        gate_open(G_FILL_MID);
        (void)owner_result();
        set_state(31 + (uint32_t)i);
        gate_shut(G_DELAY);
        reader_start(&r, 1000);
        gate_reached(G_DELAY);
        CHECK(!r.done);
        CHECK(serve());
        gate_open(G_DELAY);
        CHECK(reader_join(&r) == STATE_COPY_OK && out_is(&r.out, 31 + (uint32_t)i));
    }
    finish();
}

static void case_half_written(void)
{
    reader_t r;
    int delays;
    g_case = "S7: a reader with time left does not take a copy that is half written: it waits for the whole one";
    start(true);
    set_state(40);
    gate_shut(G_FILL_MID);
    gate_shut(G_DELAY);
    reader_start(&r, 100000);
    gate_reached(G_DELAY);
    owner_post(O_SERVE, 0);
    gate_reached(G_FILL_MID);
    delays = g_delays;
    gate_open(G_DELAY);
    while (g_delays < delays + 200) { struct timespec t = {0, 100000}; nanosleep(&t, NULL); }  /* it looks many times */
    CHECK(!r.done);
    gate_open(G_FILL_MID);
    CHECK(owner_result());
    CHECK(reader_join(&r) == STATE_COPY_OK && out_is(&r.out, 40));
    finish();
}

static void case_wake(void)
{
    reader_t r;
    g_case = "S8: the wake is called once for a request, after it is posted";
    start(true);
    set_state(50);
    gate_shut(G_WAKE);
    reader_start(&r, 1000);
    gate_reached(G_WAKE);
    CHECK(serve());                         /* it finds the request */
    gate_open(G_WAKE);
    CHECK(reader_join(&r) == STATE_COPY_OK && out_is(&r.out, 50));
    CHECK(g_wakes == 1 && g_fills == 1);

    g_case = "S8: once per request, not once per look";
    reader_start(&r, 20);
    CHECK(reader_join(&r) == STATE_COPY_NO_ANSWER && g_wakes == 2);
    finish();
}

static void case_no_wake(void)
{
    g_case = "S8: a project may give no wake";
    start(false);
    one_copy(60);
    CHECK(g_wakes == 0);
    finish();
}

static void timed_copy(int us)
{
    g_fill_us = us;
    one_copy(70);
}

static void case_times(void)
{
    uint32_t last = 0, longest = 0;
    g_case = "S10: the time of the last copy and the longest one";
    start(true);
    timed_copy(37);
    state_copy_times(g_sc, &last, &longest);
    CHECK(last == 37 && longest == 37);
    timed_copy(90);
    state_copy_times(g_sc, &last, &longest);
    CHECK(last == 90 && longest == 90);
    timed_copy(12);
    state_copy_times(g_sc, &last, &longest);
    CHECK(last == 12 && longest == 90);
    CHECK(!serve());                        /* no request: no copy, the times stay */
    state_copy_times(g_sc, &last, &longest);
    CHECK(last == 12 && longest == 90);
    finish();
}

static void case_two_instances(void)
{
    state_copy_t *first;
    reader_t r;
    g_case = "S1: two copies in one project do not share a request";
    start(true);
    first = g_sc;
    {
        state_copy_config_t cfg;
        memset(&cfg, 0, sizeof(cfg));
        cfg.size = g_size;
        cfg.fill = fill;
        cfg.ctx = &g_ctx_token;
        CHECK(state_copy_create(&cfg, &g_sc) == ESP_OK && g_sc != first);
    }
    gate_shut(G_DELAY);
    reader_start(&r, 1000);                 /* on the second */
    gate_reached(G_DELAY);
    CHECK(state_copy_serve(first) == false);
    CHECK(g_fills == 0);
    set_state(80);
    CHECK(serve());
    gate_open(G_DELAY);
    CHECK(reader_join(&r) == STATE_COPY_OK && out_is(&r.out, 80));
    finish();
}

static void case_create_args(void)
{
    state_copy_config_t cfg;
    state_copy_t *sc = NULL;
    g_case = "S2: create refuses a project that gives no function, no size or nowhere to put the result";
    memset(&cfg, 0, sizeof(cfg));
    cfg.size = 4;
    CHECK(state_copy_create(&cfg, &sc) == ESP_ERR_INVALID_ARG);
    cfg.fill = fill;
    cfg.size = 0;
    CHECK(state_copy_create(&cfg, &sc) == ESP_ERR_INVALID_ARG);
    cfg.size = 4;
    CHECK(state_copy_create(NULL, &sc) == ESP_ERR_INVALID_ARG);
    CHECK(state_copy_create(&cfg, NULL) == ESP_ERR_INVALID_ARG);
    CHECK(sc == NULL);
    CHECK(state_copy_create(&cfg, &sc) == ESP_OK && sc != NULL);
}

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    {"copy", case_copy},
    {"sizes", case_sizes},
    {"timeout", case_timeout},
    {"no_request", case_no_request},
    {"busy", case_busy},
    {"withdrawn", case_withdrawn},
    {"never_answers", case_never_answers},
    {"late", case_late},
    {"late_then_waiting", case_late_then_waiting},
    {"half_written", case_half_written},
    {"wake", case_wake},
    {"no_wake", case_no_wake},
    {"times", case_times},
    {"two_instances", case_two_instances},
    {"create_args", case_create_args},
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
            printf("state_copy %s: %d checks, %d failed\n", CASES[i].name, (int)g_checks, (int)g_fails);
            return g_fails ? 1 : 0;
        }
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
