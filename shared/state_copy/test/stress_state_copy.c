/*
 * shared/state_copy under load (SPEC.md S5 to S7): one owner that changes its
 * state and calls state_copy_serve() without a pause, and two readers with
 * short timeouts, with nothing that holds the order of the threads. Built
 * under ThreadSanitizer, which reports two threads on the same bytes with
 * nothing ordering them, and under AddressSanitizer.
 *
 * What each answer must be:
 *   - "ok": every word of the copy has one value (never half written), and
 *     that value is not older than the state when the reader asked (never a
 *     late copy taken for the answer to a later request);
 *   - a refusal: the reader's buffer as it was.
 * The run counts only if each of the three results came often enough, and
 * copies were late: otherwise it did not reach what it tests. At the end,
 * with the owner gone, a request gets "no answer", not "busy".
 *
 *   stress_state_copy [reads per reader]
 */
#include "state_copy.h"
#include "freertos/task.h"
#include "esp_timer.h"

#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define WORDS 64
typedef struct { uint32_t w[WORDS]; } state_t;

static state_t g_state;                 /* the owner thread's alone */
static atomic_uint g_gen;               /* the state's value, for the readers' check */
static atomic_bool g_stop;
static atomic_int g_fills;
static state_copy_t *g_sc;
static long g_reads = 200000;

static int64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

/* A tick is 2 us here, so that timeouts and copies meet often. */
#define TICK_NS 2000
TickType_t xTaskGetTickCount(void) { return (TickType_t)(now_ns() / TICK_NS); }
int64_t esp_timer_get_time(void) { return now_ns() / 1000; }
void vTaskDelay(TickType_t ticks)
{
    const int64_t end = now_ns() + (int64_t)ticks * TICK_NS;
    while (now_ns() < end) { sched_yield(); }
}

static uint32_t rnd(uint32_t *s) { *s ^= *s << 13; *s ^= *s >> 17; *s ^= *s << 5; return *s; }

static _Thread_local uint32_t t_seed;

static void spin_ns(int64_t ns) { const int64_t end = now_ns() + ns; while (now_ns() < end) { } }

static void fill(void *ctx, void *dst, size_t size)
{
    const uint32_t r = rnd(&t_seed) % 16;
    (void)ctx;
    g_fills++;
    memcpy(dst, &g_state, size / 2);
    if (r < 4) { spin_ns(1000 * (int64_t)(1 + r * 4)); }        /* often longer than a timeout */
    memcpy((char *)dst + size / 2, (const char *)&g_state + size / 2, size - size / 2);
}

static void *owner(void *arg)
{
    uint32_t gen = 0;
    (void)arg;
    t_seed = 0x1234567;
    while (!g_stop)
    {
        gen++;
        for (int i = 0; i < WORDS; i++) { g_state.w[i] = gen; }
        atomic_store(&g_gen, gen);
        if (rnd(&t_seed) % 8 == 0) { spin_ns(rnd(&t_seed) % 12000); }
        (void)state_copy_serve(g_sc);
    }
    return NULL;
}

typedef struct { uint32_t seed; long n[3]; long torn, stale, touched, bad_rc; } tally_t;

static void *reader(void *arg)
{
    tally_t *t = arg;
    state_t out;
    t_seed = t->seed;
    for (long k = 0; k < g_reads; k++)
    {
        const uint32_t asked = atomic_load(&g_gen);
        state_copy_result_t rc;
        memset(&out, 0xA5, sizeof(out));
        rc = state_copy_read(g_sc, &out, rnd(&t_seed) % 6);
        if ((int)rc < 0 || (int)rc > 2) { t->bad_rc++; continue; }
        t->n[rc]++;
        if (rc == STATE_COPY_OK)
        {
            for (int i = 1; i < WORDS; i++) { if (out.w[i] != out.w[0]) { t->torn++; break; } }
            if ((int32_t)(out.w[0] - asked) < 0) { t->stale++; }
        }
        else
        {
            for (int i = 0; i < WORDS; i++) { if (out.w[i] != 0xA5A5A5A5u) { t->touched++; break; } }
        }
        if (rnd(&t_seed) % 4 == 0) { spin_ns(rnd(&t_seed) % 6000); }
    }
    return NULL;
}

int main(int argc, char **argv)
{
    pthread_t o, r[2];
    tally_t t[2] = {{.seed = 11}, {.seed = 22}};
    state_copy_config_t cfg;
    long ok, busy, none, bad, late;
    state_t out;
    int fails = 0;
    if (argc > 1) { g_reads = atol(argv[1]); }
    memset(&cfg, 0, sizeof(cfg));
    cfg.size = sizeof(state_t);
    cfg.fill = fill;
    if (state_copy_create(&cfg, &g_sc) != ESP_OK) { printf("FAIL create\n"); return 1; }
    pthread_create(&o, NULL, owner, NULL);
    pthread_create(&r[0], NULL, reader, &t[0]);
    pthread_create(&r[1], NULL, reader, &t[1]);
    pthread_join(r[0], NULL);
    pthread_join(r[1], NULL);
    g_stop = true;
    pthread_join(o, NULL);

    ok = t[0].n[STATE_COPY_OK] + t[1].n[STATE_COPY_OK];
    busy = t[0].n[STATE_COPY_BUSY] + t[1].n[STATE_COPY_BUSY];
    none = t[0].n[STATE_COPY_NO_ANSWER] + t[1].n[STATE_COPY_NO_ANSWER];
    bad = t[0].torn + t[1].torn;
    late = g_fills - ok;
    printf("reads %ld: ok %ld, busy %ld, no answer %ld; copies %d, late %ld\n", 2 * g_reads, ok, busy, none,
           (int)g_fills, late);
    if (bad) { printf("FAIL S7: %ld copies half written\n", bad); fails++; }
    bad = t[0].stale + t[1].stale;
    if (bad) { printf("FAIL S7: %ld copies older than their request\n", bad); fails++; }
    bad = t[0].touched + t[1].touched;
    if (bad) { printf("FAIL S3: %ld refusals wrote the reader's buffer\n", bad); fails++; }
    if (t[0].bad_rc + t[1].bad_rc) { printf("FAIL S3: a result that is none of the three\n"); fails++; }
    if (ok + busy + none != 2 * g_reads) { printf("FAIL a read is not counted\n"); fails++; }
    if (late < 0) { printf("FAIL S4: fewer copies made than returned\n"); fails++; }
    /* With the owner gone: the last state is still served to nobody. */
    for (int i = 0; i < 3; i++)
    {
        const state_copy_result_t rc = state_copy_read(g_sc, &out, 3);
        if (rc != STATE_COPY_NO_ANSWER) { printf("FAIL S7: with the owner gone, read %d gave %d\n", i, (int)rc); fails++; }
    }
    /* 1 in 1000 of the reads for each: far below what a healthy run gives. */
    if (ok < 2 * g_reads / 1000 || busy < 2 * g_reads / 1000 || none < 2 * g_reads / 1000 || late < 2 * g_reads / 1000)
    {
        printf("VOID: the run did not reach every result often enough\n");
        return fails ? 1 : 3;
    }
    printf("stress_state_copy: %s\n", fails ? "FAILED" : "pass");
    return fails ? 1 : 0;
}
