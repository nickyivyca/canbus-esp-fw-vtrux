/*
 * state_copy's scripted cases (SPEC.md S1 to S10): state_copy.c on one thread,
 * with the owner's call made from the reader's own sleep, from the wake or
 * from inside a fill, as each case scripts it. Self-checks for the
 * implementor, not verification. The orders of the two sides are in
 * test_orders.c and test_threads.c.
 *
 * state_copy.c is included, not linked, so a case can look at the numbers.
 */
#include "../state_copy.c"

#include <stdio.h>

/* A size that cannot be allocated returns NULL, as on the chip, and does not
 * stop the AddressSanitizer build (the create case). */
const char *__asan_default_options(void);
const char *__asan_default_options(void) { return "allocator_may_return_null=1"; }

static int s_fail, s_checks;
static const char *s_case;

#define CHECK(cond) do { s_checks++; if (!(cond)) { s_fail++; \
    printf("FAIL %s:%d [%s] %s\n", __FILE__, __LINE__, s_case, #cond); } } while (0)

/* --------------------------------------------------------- the scripts -- */

typedef struct { uint32_t a[5]; uint8_t tail; } state_t;

static state_copy_t *s_sc;
static state_t s_state;
static TickType_t s_tick;
static int64_t s_us;
static uint32_t s_fill_us;
static int s_delays, s_ticks_read, s_timer_reads, s_fills, s_wakes, s_served;
static size_t s_fill_size;
static uint32_t s_request_at_wake;
static int s_serve_at_delay;        /* the owner serves in this sleep; 0: never */
static bool s_serve_in_wake;
static void (*s_in_fill)(void);
static void (*s_in_delay)(void);

void vTaskDelay(TickType_t ticks)
{
    CHECK(ticks == 1);              /* one look per tick (S3) */
    s_delays++;
    s_tick += ticks;
    if (s_in_delay != NULL)
    {
        s_in_delay();
    }
    if (s_serve_at_delay == s_delays && state_copy_serve(s_sc))
    {
        s_served++;
    }
}

TickType_t xTaskGetTickCount(void)
{
    s_ticks_read++;
    return s_tick;
}

int64_t esp_timer_get_time(void)
{
    s_timer_reads++;
    return s_us;
}

static void fill(void *ctx, void *dst, size_t size)
{
    CHECK(ctx == &s_state);
    s_fills++;
    s_fill_size = size;
    memcpy(dst, &s_state, size);
    s_us += s_fill_us;
    if (s_in_fill != NULL)
    {
        s_in_fill();
    }
}

static void wake(void *ctx)
{
    CHECK(ctx == &s_state);
    s_wakes++;
    s_request_at_wake = atomic_load(&s_sc->request);
    if (s_serve_in_wake && state_copy_serve(s_sc))
    {
        s_served++;
    }
}

static void set_state(uint32_t v)
{
    for (int i = 0; i < 5; i++)
    {
        s_state.a[i] = v;
    }
    s_state.tail = (uint8_t)v;
}

static void reset(void)
{
    if (s_sc != NULL)
    {
        free(s_sc->buf);
        free(s_sc);
        s_sc = NULL;
    }
    s_tick = 0xfffffffeu;           /* the tick count wraps in the waits */
    s_us = 1000000;
    s_fill_us = 0;
    s_delays = s_ticks_read = s_timer_reads = 0;
    s_fills = s_wakes = s_served = 0;
    s_fill_size = 0;
    s_request_at_wake = 0;
    s_serve_at_delay = 0;
    s_serve_in_wake = false;
    s_in_fill = s_in_delay = NULL;
    set_state(7);
    const state_copy_config_t cfg = {
        .size = sizeof(state_t), .fill = fill, .wake = wake, .ctx = &s_state,
    };
    CHECK(state_copy_create(&cfg, &s_sc) == ESP_OK && s_sc != NULL);
}

static bool same(const state_t *s, uint32_t v)
{
    for (int i = 0; i < 5; i++)
    {
        if (s->a[i] != v)
        {
            return false;
        }
    }
    return s->tail == (uint8_t)v;
}

/* A read whose answer must not touch the reader's buffer. */
static state_copy_result_t read_untouched(TickType_t wait)
{
    state_t mine;
    memset(&mine, 0xA5, sizeof(mine));
    state_t before = mine;
    const state_copy_result_t r = state_copy_read(s_sc, &mine, wait);
    CHECK(r != STATE_COPY_OK && memcmp(&mine, &before, sizeof(mine)) == 0);
    return r;
}

/* ------------------------------------------------------------- cases -- */

static void case_create(void)
{
    state_copy_t *sc = (state_copy_t *)&s_state;
    state_copy_config_t c = { .size = 4, .fill = fill };
    CHECK(state_copy_create(NULL, &sc) == ESP_ERR_INVALID_ARG);
    CHECK(state_copy_create(&c, NULL) == ESP_ERR_INVALID_ARG);
    c.size = 0;
    CHECK(state_copy_create(&c, &sc) == ESP_ERR_INVALID_ARG);
    c.size = 4;
    c.fill = NULL;
    CHECK(state_copy_create(&c, &sc) == ESP_ERR_INVALID_ARG);
    c.fill = fill;
    c.size = SIZE_MAX / 2;
    CHECK(state_copy_create(&c, &sc) == ESP_ERR_NO_MEM);
    CHECK(sc == (state_copy_t *)&s_state);      /* a failure leaves `out` */

    uint32_t last = 9, longest = 9;
    state_copy_times(s_sc, &last, &longest);
    CHECK(last == 0 && longest == 0);
}

/* S4: with no request the owner reads one flag, and calls nothing. */
static void case_serve_idle(void)
{
    for (int i = 0; i < 3; i++)
    {
        CHECK(!state_copy_serve(s_sc));
    }
    CHECK(s_fills == 0 && s_timer_reads == 0 && s_ticks_read == 0 && s_delays == 0);
    CHECK(atomic_load(&s_sc->begun) == 0 && atomic_load(&s_sc->done) == 0);
}

/* S3: the copy, once the owner has served, and one look per tick until then. */
static void case_read(void)
{
    state_t mine;
    s_serve_at_delay = 3;
    CHECK(state_copy_read(s_sc, &mine, 10) == STATE_COPY_OK);
    CHECK(same(&mine, 7) && s_fills == 1 && s_served == 1 && s_delays == 3);
    CHECK(s_fill_size == sizeof(state_t));
    CHECK(s_wakes == 1);

    /* The reader's own buffer: a later copy does not reach it. */
    set_state(8);
    state_t second;
    s_serve_at_delay = 4;
    CHECK(state_copy_read(s_sc, &second, 10) == STATE_COPY_OK);
    CHECK(same(&mine, 7) && same(&second, 8));

    /* Served once each: the finished request is not served again. */
    CHECK(!state_copy_serve(s_sc) && s_fills == 2);
}

/* S8: the wake comes after the request is posted, so the owner it wakes finds
 * it; and the first look comes before the first sleep. */
static void case_wake(void)
{
    state_t mine;
    s_serve_in_wake = true;
    CHECK(state_copy_read(s_sc, &mine, 0) == STATE_COPY_OK);
    CHECK(same(&mine, 7) && s_wakes == 1 && s_request_at_wake != 0 && s_delays == 0);
}

static void case_no_wake(void)
{
    s_sc->cfg.wake = NULL;
    state_t mine;
    s_serve_at_delay = 1;
    CHECK(state_copy_read(s_sc, &mine, 5) == STATE_COPY_OK && same(&mine, 7));
}

/* S3, S7: an owner that never comes. The read ends at its time, the request
 * is withdrawn, the owner makes no copy for it, and the next one is free. */
static void case_no_answer(void)
{
    CHECK(read_untouched(5) == STATE_COPY_NO_ANSWER);
    CHECK(s_delays == 5);
    CHECK(!state_copy_serve(s_sc) && s_fills == 0);
    s_delays = 0;
    CHECK(read_untouched(0) == STATE_COPY_NO_ANSWER && s_delays == 0);
    state_t mine;
    s_serve_at_delay = 1;
    CHECK(state_copy_read(s_sc, &mine, 5) == STATE_COPY_OK && same(&mine, 7));
}

/* The last look comes after the last sleep, so an answer in it counts. */
static void case_answer_in_last_tick(void)
{
    state_t mine;
    s_serve_at_delay = 5;
    CHECK(state_copy_read(s_sc, &mine, 5) == STATE_COPY_OK && same(&mine, 7));
}

/* S6: a second reader, while the first one waits. */
static int s_second;
static void second_reader(void)
{
    if (s_delays == 1)
    {
        const int ticks = s_ticks_read, wakes = s_wakes;
        s_second = read_untouched(100);
        CHECK(s_delays == 1 && s_ticks_read == ticks && s_wakes == wakes);  /* at once */
    }
}

static void case_second_reader(void)
{
    state_t mine;
    s_second = -1;
    s_in_delay = second_reader;
    s_serve_at_delay = 2;
    CHECK(state_copy_read(s_sc, &mine, 10) == STATE_COPY_OK && same(&mine, 7));
    CHECK(s_second == STATE_COPY_BUSY && s_fills == 1);
}

/* S7: the owner has begun when the reader gives up. That copy is finished and
 * never returned; until it is, a read gets "busy", with no wait. The owner's
 * side is run from the first read's sleep, and the later reads from its fill,
 * where the copy is not finished. `reading` is put back by hand for them, as
 * the first read's return does it. */
static int s_late[2];
static uint32_t s_n_late;
static void reads_while_begun(void)
{
    s_in_fill = NULL;
    s_n_late = atomic_load(&s_sc->begun);
    CHECK(s_n_late == s_sc->number && atomic_load(&s_sc->done) != s_n_late);
    /* What the reader does at its timeout, here in the middle of the fill. */
    atomic_store(&s_sc->request, 0);
    s_sc->owed = s_n_late;
    atomic_store(&s_sc->reading, 0);
    const int delays = s_delays, wakes = s_wakes;
    s_late[0] = read_untouched(100);
    s_late[1] = read_untouched(0);
    CHECK(s_delays == delays && s_wakes == wakes && s_fills == 1);
    CHECK(atomic_load(&s_sc->request) == 0);
}

static void case_late_copy(void)
{
    s_sc->number = 41;
    atomic_store(&s_sc->request, ++s_sc->number);
    s_in_fill = reads_while_begun;
    CHECK(state_copy_serve(s_sc));      /* finished */
    CHECK(s_late[0] == STATE_COPY_BUSY && s_late[1] == STATE_COPY_BUSY);
    CHECK(atomic_load(&s_sc->done) == 42);

    /* Then the next read has a copy of its own, not the late one. */
    set_state(9);
    state_t mine;
    s_serve_at_delay = s_delays + 1;
    CHECK(state_copy_read(s_sc, &mine, 5) == STATE_COPY_OK && same(&mine, 9));
    CHECK(s_fills == 2 && s_sc->owed == 0);
}

/* The numbers wrap, and 0 stays "no request". */
static void case_numbers_wrap(void)
{
    s_sc->number = 0xfffffffeu;
    for (uint32_t i = 0; i < 4; i++)
    {
        set_state(100 + i);
        state_t mine;
        s_serve_in_wake = true;
        CHECK(state_copy_read(s_sc, &mine, 0) == STATE_COPY_OK && same(&mine, 100 + i));
        CHECK(s_request_at_wake != 0);
    }
    CHECK(s_sc->number == 3);
}

/* S10: the time in fill, of the last copy and of the longest. */
static void case_times(void)
{
    static const uint32_t us[] = { 20, 55, 30 };
    uint32_t last, longest;
    for (int i = 0; i < 3; i++)
    {
        state_t mine;
        s_fill_us = us[i];
        s_serve_in_wake = true;
        CHECK(state_copy_read(s_sc, &mine, 0) == STATE_COPY_OK);
    }
    state_copy_times(s_sc, &last, &longest);
    CHECK(last == 30 && longest == 55);
    CHECK(s_timer_reads == 6);
    last = 0;
    state_copy_times(s_sc, &last, NULL);
    state_copy_times(s_sc, NULL, &longest);
    state_copy_times(s_sc, NULL, NULL);
    CHECK(last == 30 && longest == 55);
}

int main(void)
{
    static const struct { const char *name; void (*fn)(void); } cases[] = {
        { "create", case_create },
        { "serve_idle", case_serve_idle },
        { "read", case_read },
        { "wake", case_wake },
        { "no_wake", case_no_wake },
        { "no_answer", case_no_answer },
        { "answer_in_last_tick", case_answer_in_last_tick },
        { "second_reader", case_second_reader },
        { "late_copy", case_late_copy },
        { "numbers_wrap", case_numbers_wrap },
        { "times", case_times },
    };
    for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++)
    {
        s_case = cases[i].name;
        reset();
        cases[i].fn();
    }
    printf("%s: %d checks, %d failed, %u cases\n", s_fail ? "FAIL" : "PASS",
           s_checks, s_fail, (unsigned)(sizeof(cases) / sizeof(cases[0])));
    return s_fail ? 1 : 0;
}
