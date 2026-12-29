/*
 * Every order of state_copy's two sides (SPEC.md S7): the real state_copy.c,
 * with a stop before each load or store of the three numbers and in the middle
 * of each fill and of the reader's copy. The reader and the owner are two
 * coroutines on one thread, and the search runs every way to take their steps
 * in turn, so each order is run once, and a failing one is printed. It is one
 * memory for both sides, so it covers the logic and not the fences:
 * test_threads.c is for those.
 *
 * In each order:
 *   - a copy returned is whole, never half written;
 *   - it is not older than the read's own request;
 *   - after a refusal the reader's buffer is untouched;
 *   - after a read that gave up, either the owner makes no copy for its
 *     request, or the reader has noted that one may be under way (S7);
 *   - the owner's call returns true just when it made a copy;
 *   - at the end, with the owner still serving, a read is answered: the
 *     component is never "busy" for good.
 * Self-checks for the implementor, not verification.
 */
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <ucontext.h>

static void step(void);
static void *copy_in_steps(void *dst, const void *src, size_t n);

/* The product's atomics, each with a stop before it. */
static uint32_t load_step(const _Atomic uint32_t *p)
{
    step();
    return atomic_load(p);
}
static void store_step(_Atomic uint32_t *p, uint32_t v)
{
    step();
    atomic_store(p, v);
}
#undef atomic_load
#undef atomic_store
#undef atomic_load_explicit
#undef atomic_store_explicit
#define atomic_load(p)                  load_step(p)
#define atomic_store(p, v)              store_step((p), (v))
#define atomic_load_explicit(p, o)      load_step(p)
#define atomic_store_explicit(p, v, o)  store_step((p), (v))
#define memcpy(d, s, n)                 copy_in_steps((d), (s), (n))
#include "../state_copy.c"
#undef memcpy

/* ------------------------------------------------- the two coroutines -- */

enum { READER, OWNER, SIDES };
static ucontext_t s_main, s_side[SIDES];
static char s_stack[SIDES][64 * 1024];
static bool s_ended[SIDES];
static int s_now = -1;              /* the side that runs, or -1: no search */

static void step(void)
{
    if (s_now >= 0)
    {
        const int me = s_now;
        swapcontext(&s_side[me], &s_main);
        s_now = me;
    }
}

/* ------------------------------------------------------- the scenario -- */

#define WORDS 2
static state_copy_t *s_sc;
static uint32_t s_state;            /* the owner's state: rises at each pass */
static int s_reads, s_serves;
static TickType_t s_wait;
static TickType_t s_tick;
static int s_ok, s_busy, s_no_answer;
static const char *s_wrong;
/* The requests given up on as not begun, by number; and the one whose copy is
 * being made, or 0. */
#define NUMBERS 8
static bool s_not_begun[NUMBERS];
static uint32_t s_filling;
static int s_fills;

void vTaskDelay(TickType_t ticks)
{
    s_tick += ticks;
    step();
}
TickType_t xTaskGetTickCount(void) { return s_tick; }
int64_t esp_timer_get_time(void) { return 0; }

static void *copy_in_steps(void *dst, const void *src, size_t n)
{
    ((uint32_t *)dst)[0] = ((const uint32_t *)src)[0];
    step();
    ((uint32_t *)dst)[1] = ((const uint32_t *)src)[1];
    (void)n;
    return dst;
}

static void fill(void *ctx, void *dst, size_t size)
{
    (void)ctx;
    (void)size;
    const uint32_t v = s_state;
    s_fills++;
    s_filling = __atomic_load_n(&s_sc->begun, __ATOMIC_RELAXED);    /* no stop */
    if (s_not_begun[s_filling % NUMBERS])
    {
        s_wrong = "a copy for a request given up on as not begun";
    }
    ((uint32_t *)dst)[0] = v;
    step();
    ((uint32_t *)dst)[1] = v;
    s_filling = 0;
}

static state_copy_result_t one_read(void)
{
    uint32_t mine[WORDS] = { 0xdeadbeef, 0xdeadbeef };
    const uint32_t asked_at = s_state;
    const state_copy_result_t r = state_copy_read(s_sc, mine, s_wait);
    if (r != STATE_COPY_OK)
    {
        if (mine[0] != 0xdeadbeef || mine[1] != 0xdeadbeef) { s_wrong = "a refusal wrote the reader's buffer"; }
        const uint32_t n = s_sc->number;
        if (r == STATE_COPY_NO_ANSWER && s_sc->owed != n)
        {
            s_not_begun[n % NUMBERS] = true;
            if (s_filling == n) { s_wrong = "a copy under way given up on as not begun"; }
        }
    }
    else if (mine[0] != mine[1]) { s_wrong = "a copy half written"; }
    else if (mine[0] < asked_at) { s_wrong = "a copy older than its request"; }
    return r;
}

static void reader(void)
{
    for (int i = 0; i < s_reads; i++)
    {
        const state_copy_result_t r = one_read();
        s_ok += r == STATE_COPY_OK;
        s_busy += r == STATE_COPY_BUSY;
        s_no_answer += r == STATE_COPY_NO_ANSWER;
    }
    s_ended[READER] = true;
    swapcontext(&s_side[READER], &s_main);
}

static void owner(void)
{
    for (int i = 0; i < s_serves; i++)
    {
        s_state++;                  /* one pass of the loop */
        const int before = s_fills;
        const bool made = state_copy_serve(s_sc);
        if (s_fills != before + made)
        {
            s_wrong = "the owner's call returned true with no copy made, or false with one";
        }
    }
    s_ended[OWNER] = true;
    swapcontext(&s_side[OWNER], &s_main);
}

static void serve_wake(void *ctx) { (void)ctx; (void)state_copy_serve(s_sc); }

/* --------------------------------------------------------- the search -- */

#define MAX_STEPS 80
static uint8_t s_order[MAX_STEPS];  /* the side taken at each step */
static int s_steps;

/* Run one order: the first `fixed` steps as s_order says, then the reader
 * first wherever both can go. */
static void run_order(int fixed)
{
    static state_copy_t clean;
    static uint32_t buf[WORDS];
    buf[0] = buf[1] = 0;
    clean = (state_copy_t){ .cfg = { .size = sizeof(buf), .fill = fill }, .buf = buf };
    s_sc = &clean;
    s_state = 0;
    s_tick = 0;
    s_filling = 0;
    memset(s_not_begun, 0, sizeof(s_not_begun));
    void (*const body[SIDES])(void) = { reader, owner };
    for (int i = 0; i < SIDES; i++)
    {
        s_ended[i] = false;
        getcontext(&s_side[i]);
        s_side[i].uc_stack.ss_sp = s_stack[i];
        s_side[i].uc_stack.ss_size = sizeof(s_stack[i]);
        s_side[i].uc_link = NULL;
        makecontext(&s_side[i], body[i], 0);
    }
    s_steps = 0;
    while (!s_ended[READER] || !s_ended[OWNER])
    {
        if (s_steps == MAX_STEPS)
        {
            s_wrong = "more steps than the search has room for";
            break;
        }
        int side = s_steps < fixed ? s_order[s_steps] : READER;
        if (s_ended[side])
        {
            side = !side;
        }
        s_order[s_steps++] = (uint8_t)side;
        s_now = side;
        swapcontext(&s_main, &s_side[side]);
        s_now = -1;
    }
    /* Never busy for good: one more pass of the owner, then a read that wakes
     * it is answered. */
    if (s_wrong == NULL)
    {
        (void)state_copy_serve(s_sc);
        s_sc->cfg.wake = serve_wake;
        if (one_read() != STATE_COPY_OK && s_wrong == NULL)
        {
            s_wrong = "no answer at the end, with the owner serving";
        }
    }
}

/* Every order of `reads` reads and `serves` owner's calls. */
static bool search(int reads, int serves, TickType_t wait)
{
    s_reads = reads;
    s_serves = serves;
    s_wait = wait;
    s_ok = s_busy = s_no_answer = 0;
    long orders = 0;
    int fixed = 0;
    for (;;)
    {
        run_order(fixed);
        orders++;
        if (s_wrong != NULL)
        {
            printf("FAIL %d reads, %d serves, wait %u: %s, in the order ", reads, serves,
                   (unsigned)wait, s_wrong);
            for (int i = 0; i < s_steps; i++)
            {
                putchar(s_order[i] == READER ? 'r' : 'o');
            }
            putchar('\n');
            return false;
        }
        /* The next order: the last step where the reader went and the owner
         * could have, taken by the owner. The owner could if it steps later. */
        int owner_later = 0, at = -1;
        for (int i = s_steps - 1; i >= 0; i--)
        {
            if (s_order[i] == OWNER)
            {
                owner_later = 1;
            }
            else if (owner_later)
            {
                at = i;
                break;
            }
        }
        if (at < 0)
        {
            break;
        }
        s_order[at] = OWNER;
        fixed = at + 1;
    }
    printf("%d reads, %d serves, wait %u: %ld orders (%d ok, %d busy, %d no answer)\n",
           reads, serves, (unsigned)wait, orders, s_ok, s_busy, s_no_answer);
    /* The search met each answer, so it can see each one go wrong. */
    return s_ok > 0 && s_no_answer > 0 && (reads < 2 || s_busy > 0);
}

int main(void)
{
    const bool ok = search(1, 2, 2) && search(2, 2, 0) && search(2, 1, 1) && search(3, 1, 0);
    printf("%s: every order\n", ok ? "PASS" : "FAIL");
    return ok ? 0 : 1;
}
