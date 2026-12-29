/*
 * vtrux/state_copy AS SHIPPED, with its create call passed through here, so that
 * the status page's copy (spec 11) can be made at once.
 *
 * On the device the page waits until the worker makes the copy, between two
 * frames. In this harness that would let virtual time run inside every page
 * read, up to the worker's 200 ms receive, and the cases read the page as
 * often as at every step. So by default the copy is made at the wake, on the
 * reader's thread, by the same state_copy_serve() and the firmware's own fill.
 * That is where the worker would make it: it is parked in a blocking call,
 * between two frames, whenever another thread runs here (shim_harness.c). It
 * says nothing about the worker's own call. ft_page_by_worker(true) takes the
 * device's path.
 *
 * Compile this file in state_copy.c's place, with the component's folder and
 * its include/ on the include path.
 */
#include "shim_harness.h"

#define state_copy_create real_state_copy_create
#include "state_copy.c"
#undef state_copy_create

/* One copier: gen_inhibit.c makes one. */
static state_copy_t *g_sc;
static state_copy_wake_fn g_wake;

static void page_wake_or_serve(void *ctx)
{
    if (!ft_page_is_by_worker())
    {
        (void)state_copy_serve(g_sc);
        return;
    }
    if (g_wake != NULL)
    {
        g_wake(ctx);
    }
}

esp_err_t state_copy_create(const state_copy_config_t *cfg, state_copy_t **out)
{
    state_copy_config_t c = *cfg;
    g_wake = c.wake;
    c.wake = page_wake_or_serve;
    const esp_err_t err = real_state_copy_create(&c, out);
    g_sc = (err == ESP_OK) ? *out : NULL;
    return err;
}
