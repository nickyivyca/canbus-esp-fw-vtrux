/*
 * THE STATUS PAGE OF THE ABORT-IN-ARBITRATION BUILD (spec 12.4; user,
 * 2026-12-30, Q199): twai_port T23's three figures in the object "twai_port".
 * When the port counts, and the wait itself, are tested in
 * shared/twai_port/unit/ and shared/twai_port/test/. Here it is only what the
 * page does with the counts.
 *
 * Included by shim_test.c in the build shim_test_abortarb only, for its
 * helpers. That build has TWAI_PORT_ABORT_IN_ARBITRATION=1, as the abortarb
 * variant has, and wraps the port's count read at link time (Makefile), so a
 * case can give the page three figures that differ.
 */

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"          /* which task reads the counts */

void __real_twai_port_abort_arb_counts(twai_port_abort_arb_t *out);
void __wrap_twai_port_abort_arb_counts(twai_port_abort_arb_t *out);

static bool                  g_arb_given;       /* false: the port's own counts */
static twai_port_abort_arb_t g_arb_counts;
static int                   g_arb_reads;
static int                   g_arb_reads_not_worker;

void __wrap_twai_port_abort_arb_counts(twai_port_abort_arb_t *out)
{
    g_arb_reads++;
    if (xTaskGetCurrentTaskHandle() != (TaskHandle_t)1)
    {
        g_arb_reads_not_worker++;
    }
    if (g_arb_given)
    {
        *out = g_arb_counts;
        return;
    }
    __real_twai_port_abort_arb_counts(out);
}

static void arb_give(uint32_t in_arbitration, uint32_t ran_out, uint32_t free_max)
{
    g_arb_given = true;
    g_arb_counts = (twai_port_abort_arb_t){ .aborts_in_arbitration = in_arbitration,
                                            .waits_ran_out = ran_out,
                                            .free_max_us = free_max };
}

/* Each figure is under its own name; before any abort the port's three are 0. */
static void case_arb_figures_by_name(void)
{
    case_begin("arb 1: the page has twai_port T23's three figures, each by its "
               "own name (spec 12.4)");
    setup();
    CHECK(json_has(",\"twai_port\":{\"aborts_in_arbitration\":0,"
                   "\"waits_ran_out\":0,\"free_max_us\":0}}"),
          "the page before any abort: %s", stats());
    arb_give(11, 22, 33);
    CHECK(json_has(",\"twai_port\":{\"aborts_in_arbitration\":11,"
                   "\"waits_ran_out\":22,\"free_max_us\":33}}"),
          "the page with 11, 22 and 33: %s", stats());
    g_arb_given = false;
    teardown();
    case_end();
}

/* They are read once for a page, by the worker, in its copy (spec 11). */
static void case_arb_figures_from_the_copy(void)
{
    case_begin("arb 2: the worker reads the figures, once for a page, in the "
               "page's copy (spec 11)");
    uint8_t ctr = 0x10;
    setup();
    go_live();
    keep_alive(100000, &ctr);
    CHECK(is_live(), "PRECONDITION: not live: %s", stats());
    arb_give(44, 55, 66);
    g_arb_reads = g_arb_reads_not_worker = 0;
    (void)page_by_worker();
    CHECK(page_has("\"worker_answered\":true")
          && page_has("\"twai_port\":{\"aborts_in_arbitration\":44,"
                      "\"waits_ran_out\":55,\"free_max_us\":66}"),
          "the live device's page: %s", g_page109);
    CHECK(g_arb_reads == 1 && g_arb_reads_not_worker == 0,
          "one page read the counts %d times, %d of them outside the worker",
          g_arb_reads, g_arb_reads_not_worker);
    g_arb_given = false;
    teardown();
    case_end();
}

int main(void)
{
    port_once();
    setvbuf(stdout, NULL, _IONBF, 0);
    printf("E1 -- shim tests, abort-in-arbitration build (spec 12.4)\n\n");
    case_arb_figures_by_name();
    case_arb_figures_from_the_copy();
    /* With the object on it, the page still fits the handlers' buffer. */
    case_status_page_fits_the_handler_buffer();
    printf("\n%s\n", g_fail ? "FAILURES" : "all abort-in-arbitration cases pass");
    return g_fail ? 1 : 0;
}
