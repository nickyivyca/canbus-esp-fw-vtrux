/*
 * gi_bench_probe -- MEASUREMENT BUILD ONLY (GI_INSTRUMENT_BENCH; gen-inhibit
 * reviewer, 2026-12-29), for the WiCAN Pro's bench plan. Never for the truck:
 * the build checks refuse a release image with it (shared/tools R20).
 *
 *   vtrux_tools.py build pro_meas        two cores
 *   vtrux_tools.py build pro_uni_meas    one core
 *
 * GET /gi_bench          the supply voltage input, each task's core, the core
 *                        the TWAI interrupt runs on, and the last erase
 * POST /gi_bench_erase   erases one flash sector and measures it
 *
 * The JSON's fields are agreed with the gen-inhibit tester (2026-12-29) and
 * are described in gi_bench_probe.c. This source is in the component only with
 * the switch (CMakeLists.txt), and so are the calls below.
 */
#ifndef GI_BENCH_PROBE_H
#define GI_BENCH_PROBE_H

#if !GI_INSTRUMENT_BENCH
#error "gi_bench_probe.h is for the GI_INSTRUMENT_BENCH build only"
#endif
#if GI_INSTRUMENT_ERRTIME
#error "GI_INSTRUMENT_BENCH and GI_INSTRUMENT_ERRTIME both wrap the TWAI interrupt's event read"
#endif

#include "esp_http_server.h"

#define GI_BENCH_URI_COUNT 2            /* /gi_bench, /gi_bench_erase */

/* Register the two URIs, at every server start (gi_wican.c). */
void gi_bench_register(httpd_handle_t server);

/* The worker, at the top of every pass of its loop (gen_inhibit_task()). */
void gi_bench_worker_pass(void);

/* The TWAI interrupt, at each event read (gi_err_isr.c). */
void gi_bench_twai_isr(void);

/* Port 0 is about to be installed (gen_inhibit.c's install hook). */
void gi_bench_pre_install(void);

#endif
