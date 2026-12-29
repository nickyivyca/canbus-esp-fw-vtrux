/*
 * The tests' can-fail (README.md): the tester's own state copy, written from
 * SPEC.md and the public header, not from the component's code. As written it
 * must pass every case and the stress run. COPY_BROKEN names a form that
 * breaks one rule, and `make standins` passes only if each is caught.
 *
 * How it works. `post` holds the number of the request, or 0. The owner writes
 * the number it begins into `begun`, reads `post` again, copies, and writes the
 * number into `done`. A reader that times out writes 0 into `post` and then
 * reads `begun`: of the two, at least one sees the other's write. `begun` other
 * than `done` means that a copy is being written.
 */
#include "state_copy.h"
#include "esp_timer.h"
#include "freertos/task.h"

#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

struct state_copy {
    state_copy_config_t cfg;
    void *buf;
    atomic_uint taken;          /* a reader is in */
    atomic_uint post, begun, done;
    unsigned seq;               /* the reader's that is in */
    atomic_uint last_us, longest_us;
};

static char s_broken[64];       /* written once, before main and its threads */

__attribute__((constructor)) static void read_broken(void)
{
    const char *e = getenv("COPY_BROKEN");
    strncpy(s_broken, e ? e : "", sizeof(s_broken) - 1);
}

static bool broken(const char *name) { return strcmp(s_broken, name) == 0; }

esp_err_t state_copy_create(const state_copy_config_t *cfg, state_copy_t **out)
{
    state_copy_t *sc;
    if (!broken("create checks nothing")
        && (cfg == NULL || out == NULL || cfg->fill == NULL || cfg->size == 0)) { return ESP_ERR_INVALID_ARG; }
    if (cfg == NULL || out == NULL) { return ESP_OK; }
    {
        static state_copy_t *one;
        if (broken("one instance") && one != NULL) { *out = one; return ESP_OK; }
        sc = calloc(1, sizeof(*sc));
        if (sc == NULL) { return ESP_ERR_NO_MEM; }
        one = sc;
    }
    sc->cfg = *cfg;
    sc->buf = malloc(cfg->size + 8);
    if (sc->buf == NULL) { free(sc); return ESP_ERR_NO_MEM; }
    *out = sc;
    return ESP_OK;
}

static state_copy_result_t leave(state_copy_t *sc, state_copy_result_t rc)
{
    atomic_store(&sc->taken, 0);
    return rc;
}

state_copy_result_t state_copy_read(state_copy_t *sc, void *out, TickType_t wait)
{
    const TickType_t t0 = xTaskGetTickCount();
    const size_t n_out = sc->cfg.size + (broken("one byte too many") ? 1 : 0);
    unsigned n, done0;
    while (atomic_exchange(&sc->taken, 1) != 0)
    {
        if (broken("busy writes the buffer")) { memset(out, 0, sc->cfg.size); }
        if (!broken("busy waits its turn")) { return STATE_COPY_BUSY; }
        vTaskDelay(1);
    }
    done0 = atomic_load(&sc->done);
    if (atomic_load(&sc->begun) != done0 && !broken("a late copy does not make it busy")
        && !broken("a late copy taken"))
    {
        return leave(sc, STATE_COPY_BUSY);
    }
    n = ++sc->seq;
    if (broken("the wake before the request") && sc->cfg.wake) { sc->cfg.wake(sc->cfg.ctx); }
    atomic_store(&sc->post, n);
    if (sc->cfg.wake && !broken("no wake") && !broken("the wake before the request")) { sc->cfg.wake(sc->cfg.ctx); }
    for (;;)
    {
        const TickType_t now = xTaskGetTickCount();
        const unsigned done = atomic_load_explicit(&sc->done, broken("done not ordered") ? memory_order_relaxed
                                                                                         : memory_order_acquire);
        if (done == n || (broken("a late copy taken") && done != done0)
            || (broken("a copy taken half written") && atomic_load(&sc->begun) == n))
        {
            memcpy(out, sc->buf, n_out);
            atomic_store(&sc->post, 0);
            return leave(sc, STATE_COPY_OK);
        }
        if (broken("the tick count's wrap") ? now >= t0 + wait : now - t0 >= (broken("half the time") ? wait / 2 : wait))
        {
            break;
        }
        if (broken("does not sleep")) { continue; }
        vTaskDelay(broken("looks every ten ticks") ? 10 : 1);
        if (broken("a wake at each look") && sc->cfg.wake) { sc->cfg.wake(sc->cfg.ctx); }
    }
    if (broken("no withdrawal")) { return STATE_COPY_NO_ANSWER; }       /* and it stays taken */
    if (broken("the request left posted")) { return leave(sc, STATE_COPY_NO_ANSWER); }
    atomic_store(&sc->post, 0);
    if (broken("no answer writes the buffer")) { memcpy(out, sc->buf, sc->cfg.size); }
    return leave(sc, broken("busy at the timeout") ? STATE_COPY_BUSY : STATE_COPY_NO_ANSWER);
}

bool state_copy_serve(state_copy_t *sc)
{
    const unsigned n = atomic_load(&sc->post);
    const unsigned done = atomic_load(&sc->done);
    int64_t t0;
    uint32_t us;
    if (broken("the clock read with no request")) { (void)esp_timer_get_time(); }
    if (broken("the owner's call waits") && n == 0) { vTaskDelay(1); }
    if (n == 0 || n == done)
    {
        if (!(broken("a copy with no request") && n == 0) && !(broken("the same request served again") && n != 0))
        {
            return false;
        }
    }
    atomic_store(&sc->begun, n);
    if (atomic_load(&sc->post) != n)
    {
        atomic_store(&sc->begun, done);
        return false;
    }
    t0 = esp_timer_get_time();
    if (broken("done before the copy")) { atomic_store(&sc->done, n); }
    sc->cfg.fill(sc->cfg.ctx, sc->buf, sc->cfg.size);
    if (broken("two copies for one request")) { sc->cfg.fill(sc->cfg.ctx, sc->buf, sc->cfg.size); }
    us = (uint32_t)(esp_timer_get_time() - t0);
    atomic_store(&sc->last_us, us);
    if (us > atomic_load(&sc->longest_us) || broken("the longest is the last")) { atomic_store(&sc->longest_us, us); }
    if (broken("the last is the longest")) { atomic_store(&sc->last_us, atomic_load(&sc->longest_us)); }
    atomic_store_explicit(&sc->done, n, broken("done not ordered") ? memory_order_relaxed : memory_order_seq_cst);
    return !broken("serve says no copy");
}

void state_copy_times(const state_copy_t *sc, uint32_t *last_us, uint32_t *longest_us)
{
    if (last_us) { *last_us = atomic_load(&((state_copy_t *)sc)->last_us); }
    if (longest_us) { *longest_us = atomic_load(&((state_copy_t *)sc)->longest_us); }
}
