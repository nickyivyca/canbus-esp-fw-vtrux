/*
 * state_copy's two sides on real threads (SPEC.md S5 to S7), built plain and
 * with ThreadSanitizer, which reports any access that the atomics do not order.
 * One owner's loop changes its state and serves; two readers ask with short
 * waits, so many of their reads give up while the owner is at work. Each copy
 * returned must be whole and not older than its request. Self-checks for the
 * implementor, not verification.
 *
 *   test_threads [reads per reader]
 */
#include "../state_copy.c"

#include <pthread.h>
#include <sched.h>
#include <stdio.h>
#include <time.h>

#define WORDS 64

static state_copy_t *s_sc;
static uint32_t s_state[WORDS];             /* the owner's own, no atomic */
static _Atomic uint32_t s_pass;             /* the owner's pass, for the age check */
static _Atomic int s_stop;
static _Atomic long s_ok, s_busy, s_no_answer, s_bad;
static long s_reads = 20000;

static int64_t now_us(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

int64_t esp_timer_get_time(void) { return now_us(); }

/* A tick of 20 us, so that a wait of a few ticks often ends in a pass. */
TickType_t xTaskGetTickCount(void) { return (TickType_t)(now_us() / 20); }
void vTaskDelay(TickType_t ticks) { (void)ticks; sched_yield(); }

/*
 * ThreadSanitizer drops a report, without a word, when the other thread has
 * done so much since that its history no longer has the access. On a loaded
 * machine the owner can run for long before a reader looks. So: the largest
 * history, and the spin leaves nothing in it.
 */
const char *__tsan_default_options(void);
const char *__tsan_default_options(void) { return "history_size=7"; }

__attribute__((no_sanitize("thread")))
static void spin(unsigned n)
{
    for (volatile unsigned i = 0; i < n; i++) { }
}

static void fill(void *ctx, void *dst, size_t size)
{
    (void)ctx;
    static unsigned s_seed = 1;             /* only the owner fills */
    s_seed = s_seed * 1103515245u + 12345u;
    memcpy(dst, s_state, size / 2);
    spin((s_seed >> 16) % 4000);            /* sometimes longer than the wait */
    memcpy((char *)dst + size / 2, (const char *)s_state + size / 2, size / 2);
}

static void *owner(void *arg)
{
    (void)arg;
    uint32_t pass = 0;
    while (!atomic_load(&s_stop))
    {
        pass++;
        for (int i = 0; i < WORDS; i++)
        {
            s_state[i] = pass;
        }
        atomic_store(&s_pass, pass);
        (void)state_copy_serve(s_sc);
        spin(pass % 300);
    }
    return NULL;
}

static void *reader(void *arg)
{
    const unsigned me = (unsigned)(uintptr_t)arg;
    for (long i = 0; i < s_reads; i++)
    {
        uint32_t mine[WORDS];
        const uint32_t asked_at = atomic_load(&s_pass);
        switch (state_copy_read(s_sc, mine, (TickType_t)((i + me) % 4)))
        {
        case STATE_COPY_OK:
            atomic_fetch_add(&s_ok, 1);
            for (int w = 0; w < WORDS; w++)
            {
                if (mine[w] != mine[0] || mine[w] < asked_at)
                {
                    atomic_fetch_add(&s_bad, 1);
                    break;
                }
            }
            break;
        case STATE_COPY_BUSY:
            atomic_fetch_add(&s_busy, 1);
            sched_yield();
            break;
        case STATE_COPY_NO_ANSWER:
            atomic_fetch_add(&s_no_answer, 1);
            break;
        }
    }
    return NULL;
}

int main(int argc, char **argv)
{
    if (argc > 1)
    {
        s_reads = atol(argv[1]);
    }
    const state_copy_config_t cfg = { .size = sizeof(s_state), .fill = fill };
    if (state_copy_create(&cfg, &s_sc) != ESP_OK)
    {
        return 2;
    }
    pthread_t o, r[2];
    pthread_create(&o, NULL, owner, NULL);
    for (uintptr_t i = 0; i < 2; i++)
    {
        pthread_create(&r[i], NULL, reader, (void *)i);
    }
    for (int i = 0; i < 2; i++)
    {
        pthread_join(r[i], NULL);
    }
    /* Never busy for good: with the owner still serving, a read is answered. */
    uint32_t mine[WORDS];
    const int64_t until = now_us() + 5000000;
    state_copy_result_t last;
    do
    {
        last = state_copy_read(s_sc, mine, 50000);
    } while (last != STATE_COPY_OK && now_us() < until);
    atomic_store(&s_stop, 1);
    pthread_join(o, NULL);

    const bool ok = s_bad == 0 && last == STATE_COPY_OK && s_ok > 0;
    printf("%s: %ld copies, %ld bad, %ld busy, %ld no answer\n", ok ? "PASS" : "FAIL",
           (long)s_ok, (long)s_bad, (long)s_busy, (long)s_no_answer);
    return ok ? 0 : 1;
}
