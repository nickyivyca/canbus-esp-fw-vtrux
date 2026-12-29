/*
 * vtrux/state_copy: gives one task (the reader, such as a status page) a
 * consistent copy of another task's state (the owner, such as a CAN worker),
 * on one core or two, with no lock (SPEC.md S1 to S10).
 *
 * The owner makes the copy, between two passes of its loop, where its state
 * is consistent. The project gives a function that copies the state into a
 * buffer. The component owns that buffer.
 *
 *     reader                              owner
 *     state_copy_read(sc, &mine, wait)    for (;;) {
 *       posts a request, calls wake           one pass of the loop;
 *       looks once per tick                   state_copy_serve(sc);
 *       copies the buffer into `mine`     }
 *
 * This header builds in C and in C++, so it has no C11 atomic type in it.
 */
#ifndef STATE_COPY_H
#define STATE_COPY_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "esp_err.h"
#include "freertos/FreeRTOS.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct state_copy state_copy_t;

/*
 * Copies the project's state into `dst`, which has room for `size` bytes, the
 * size given at state_copy_create(). Called only by state_copy_serve(), so on
 * the owner's task. State that an interrupt writes is the project's to protect
 * in here (S9).
 */
typedef void (*state_copy_fill_fn)(void *ctx, void *dst, size_t size);

/*
 * Wakes the owner, if it can sleep between two calls of state_copy_serve()
 * (S8). Called only by state_copy_read(), on the reader's task, just after it
 * has posted its request. It must not wait for the owner.
 */
typedef void (*state_copy_wake_fn)(void *ctx);

typedef struct {
    size_t size;                /* the copy's size in bytes; not 0 */
    state_copy_fill_fn fill;
    state_copy_wake_fn wake;    /* or NULL: the owner needs no wake */
    void *ctx;                  /* handed to fill and to wake */
} state_copy_config_t;

typedef enum {
    STATE_COPY_OK = 0,
    /* Another read is running, or the owner has not finished the copy that an
     * earlier read gave up on (S6, S7). */
    STATE_COPY_BUSY,
    /* The owner made no copy within the reader's time (S3). */
    STATE_COPY_NO_ANSWER,
} state_copy_result_t;

/*
 * Makes one copier, once, before either side runs. The buffer is allocated
 * here, and nothing is allocated later. ESP_ERR_INVALID_ARG for a NULL `cfg`,
 * `fill` or `out`, or a size of 0; ESP_ERR_NO_MEM.
 */
esp_err_t state_copy_create(const state_copy_config_t *cfg, state_copy_t **out);

/*
 * THE READER (S3). Asks the owner for a copy and waits for it, at most `wait`
 * ticks, then copies it into `out`, which must have room for the size given at
 * state_copy_create(). `out` is written only with STATE_COPY_OK. While it
 * waits it sleeps, and looks once per tick; with a `wait` of 0 it looks once
 * and does not sleep. Any task but the owner may call it, not an interrupt.
 */
state_copy_result_t state_copy_read(state_copy_t *sc, void *out, TickType_t wait);

/*
 * THE OWNER (S4, S5). Call it between two passes of the loop, always from the
 * same task. It serves a waiting request, and never waits. With no request it
 * reads one flag and returns. It makes at most one copy, and returns true if
 * it made one. It takes no lock, wakes no task and masks no interrupt.
 */
bool state_copy_serve(state_copy_t *sc);

/*
 * The time of the last copy and of the longest one, in microseconds (S10): the
 * time in `fill`. 0 before the first copy. Either pointer may be NULL.
 *
 * The times are elapsed time, not processor time: an interrupt or a task that
 * runs during `fill` counts in them.
 */
void state_copy_times(const state_copy_t *sc, uint32_t *last_us, uint32_t *longest_us);

#ifdef __cplusplus
}
#endif

#endif
