/*
 * vtrux/state_copy (SPEC.md S1 to S10); the interface is in
 * include/state_copy.h.
 *
 * THE THREE NUMBERS. Each request has a number, never 0. Three atomics carry
 * it, and each has one writer:
 *
 *   request  the reader's: the request that waits, or 0 for none
 *   begun    the owner's: the last request it began to serve
 *   done     the owner's: the last request it finished with
 *
 * The owner reads `request`. If it is a number it has not served, it writes
 * `begun`, reads `request` again, and makes the copy only if the number is
 * still there. Then it writes `done`. The reader waits for its number in
 * `done`.
 *
 * WHY A COPY IS WHOLE, AND THE READER'S OWN. The owner is one task and writes
 * `done` after each copy, so a number in `done` means that its own copy is in
 * the buffer and that every earlier one is finished. The owner writes the
 * buffer again only for a new number, and the reader posts one only after it
 * has taken the last copy or given up on it.
 *
 * GIVING UP (S7). At its timeout the reader writes 0 to `request`, then reads
 * `begun`. These two and the owner's two (it writes `begun`, then reads
 * `request`) are sequentially consistent, so at least one side sees the
 * other's write, and the two agree on which case it is:
 *   - the reader does not see its number in `begun`: then the owner, when it
 *     writes it, will see the request gone, and makes no copy. The next
 *     request may go at once;
 *   - the reader sees its number: the owner may be at work on it. The reader
 *     notes the number (`owed`), and answers "busy" until `done` has it.
 *
 * THE OWNER'S SIDE HAS ONLY LOADS AND STORES, never an exchange or a
 * compare-exchange. The ESP32-C3 has no atomic instructions: on it ESP-IDF
 * (v5.4.2, newlib's stdatomic.c) does both with interrupts masked, which S5
 * does not allow in the owner's call. A load or a store of 32 bits is one
 * instruction with fences on the C3 and on the S3. The reader's side has one
 * exchange, `reading`, which keeps a second reader out (S6).
 */
#include "state_copy.h"

#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#include "esp_timer.h"
#include "freertos/task.h"

struct state_copy {
    state_copy_config_t cfg;
    void *buf;                      /* written by the owner, for `begun` */

    /* The reader's side. */
    _Atomic uint32_t request;
    _Atomic uint32_t reading;       /* 1 while a read is running (S6) */
    uint32_t number;                /* the last number given out; with `reading` */
    uint32_t owed;                  /* a request given up on after the owner
                                     * began it, or 0; with `reading` */

    /* The owner's side. */
    _Atomic uint32_t begun;
    _Atomic uint32_t done;
    uint32_t served;                /* `done`, for the owner's own reading */
    _Atomic uint32_t last_us;
    _Atomic uint32_t longest_us;
};

esp_err_t state_copy_create(const state_copy_config_t *cfg, state_copy_t **out)
{
    if (cfg == NULL || out == NULL || cfg->fill == NULL || cfg->size == 0)
    {
        return ESP_ERR_INVALID_ARG;
    }
    state_copy_t *sc = calloc(1, sizeof(*sc));
    void *buf = calloc(1, cfg->size);
    if (sc == NULL || buf == NULL)
    {
        free(sc);
        free(buf);
        return ESP_ERR_NO_MEM;
    }
    sc->cfg = *cfg;
    sc->buf = buf;
    atomic_init(&sc->request, 0);
    atomic_init(&sc->reading, 0);
    atomic_init(&sc->begun, 0);
    atomic_init(&sc->done, 0);
    atomic_init(&sc->last_us, 0);
    atomic_init(&sc->longest_us, 0);
    *out = sc;
    return ESP_OK;
}

/* ------------------------------------------------------- the reader -- */

/* The owner has finished with request `n`. With it, all that the owner wrote
 * for `n` is visible here. */
static bool is_done(const state_copy_t *sc, uint32_t n)
{
    return atomic_load_explicit(&sc->done, memory_order_acquire) == n;
}

/* Post a request, wake the owner and wait for its copy. `reading` held. */
static state_copy_result_t ask(state_copy_t *sc, void *out, TickType_t wait)
{
    if (sc->owed != 0)
    {
        if (!is_done(sc, sc->owed))
        {
            return STATE_COPY_BUSY;     /* the late copy is still being written */
        }
        sc->owed = 0;
    }

    if (++sc->number == 0)
    {
        sc->number = 1;                 /* 0 is "no request" */
    }
    const uint32_t n = sc->number;
    const TickType_t from = xTaskGetTickCount();
    atomic_store(&sc->request, n);
    if (sc->cfg.wake != NULL)
    {
        sc->cfg.wake(sc->cfg.ctx);
    }

    while (!is_done(sc, n))
    {
        if ((TickType_t)(xTaskGetTickCount() - from) < wait)
        {
            vTaskDelay(1);
            continue;
        }
        /* Withdraw it, then look whether the owner had begun it: this order,
         * by GIVING UP above. */
        atomic_store(&sc->request, 0);
        if (atomic_load(&sc->begun) == n)
        {
            sc->owed = n;
        }
        return STATE_COPY_NO_ANSWER;
    }
    memcpy(out, sc->buf, sc->cfg.size);
    return STATE_COPY_OK;
}

state_copy_result_t state_copy_read(state_copy_t *sc, void *out, TickType_t wait)
{
    if (atomic_exchange_explicit(&sc->reading, 1, memory_order_acquire) != 0)
    {
        return STATE_COPY_BUSY;         /* another reader's request (S6) */
    }
    const state_copy_result_t r = ask(sc, out, wait);
    atomic_store_explicit(&sc->reading, 0, memory_order_release);
    return r;
}

/* -------------------------------------------------------- the owner -- */

bool state_copy_serve(state_copy_t *sc)
{
    const uint32_t n = atomic_load(&sc->request);
    if (n == 0 || n == sc->served)
    {
        return false;
    }

    atomic_store(&sc->begun, n);
    const bool wanted = atomic_load(&sc->request) == n;
    if (wanted)
    {
        const int64_t t0 = esp_timer_get_time();
        sc->cfg.fill(sc->cfg.ctx, sc->buf, sc->cfg.size);
        const uint32_t us = (uint32_t)(esp_timer_get_time() - t0);
        atomic_store_explicit(&sc->last_us, us, memory_order_relaxed);
        if (us > atomic_load_explicit(&sc->longest_us, memory_order_relaxed))
        {
            atomic_store_explicit(&sc->longest_us, us, memory_order_relaxed);
        }
    }
    sc->served = n;
    atomic_store_explicit(&sc->done, n, memory_order_release);
    return wanted;
}

void state_copy_times(const state_copy_t *sc, uint32_t *last_us, uint32_t *longest_us)
{
    if (last_us != NULL)
    {
        *last_us = atomic_load_explicit(&sc->last_us, memory_order_relaxed);
    }
    if (longest_us != NULL)
    {
        *longest_us = atomic_load_explicit(&sc->longest_us, memory_order_relaxed);
    }
}
