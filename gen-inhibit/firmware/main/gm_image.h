/*
 * gm_image -- what this image has (spec 3.4): THE LIST OF ITS MODULES, and what
 * they need of the shared part.
 *
 * This header, gm_list.h (which includes the listed modules' headers) and the
 * source list in main/CMakeLists.txt are the only places that say which modules
 * an image has. Every other file loops over the list or tests one of the names
 * below. A module that is not in the list is not compiled, so it leaves no code
 * in the image (spec 1 goal 2, 12.3 item 3).
 *
 * THE LIST'S ORDER IS THE ORDER OF THE CALLS (the reviewer, 2026-12-31;
 * gm_module.h has the steps):
 *
 *   1. the engine monitor, in the images that have it;
 *   2. the inhibit.
 *
 * The monitor is first because RESPOND's probe has a due time. The platform
 * waits for it before it sends what comes after it, and the monitor's answer
 * cannot wait. The monitor answers only while the inhibit does not, so the order
 * never decides which of the two answers a 0x051.
 *
 * It includes nothing and has no code, so any file can include it.
 */
#ifndef GM_IMAGE_H
#define GM_IMAGE_H

/*
 * THE ENGINE MONITOR MODULE (spec 1 goal 2; engine-monitor/SPEC.md): 1 in the
 * WiCAN Pro images that contain it (main/CMakeLists.txt) and 0 in every other,
 * where none of its code is compiled: it can make a torque other than zero.
 */
#ifndef GI_ENGINE_MONITOR
#define GI_ENGINE_MONITOR 0
#endif

/*
 * GM_MODULES(X)     the list: X(name) for each module, in order. Each layer has a
 *                   table made from it, GM_<name>_<what>:
 *                     GM_LIST (gm_list.h)         the decisions, gm_module.h
 *                     GM_APPLY (gen_inhibit.c)    the requests, in the worker
 *                     gi_wican.c                  the web server's paths
 * GM_SEVERAL        more than one module, so an answer has an owner to report to;
 * GM_ANSWERS_BYTES  a module makes its own answers to 0x051, so the intercept has
 *                   a way in for them, gi_ic_answer_bytes(). In any other image
 *                   that function does not exist, and no torque but zero can be
 *                   sent (spec 1 goal 2);
 * GM_STATUS_EXTRA   bytes of the status page for the modules' own objects (engine
 *                   monitor spec M8.2: at most 420);
 * GM_ALSO_DISARM    the end of a refusal's text while a module is armed (spec 9.3,
 *                   engine monitor spec M8.5): what else must be off first;
 * GM_LISTEN_REFUSED the text of the refusal of OBSERVE while another module needs
 *                   the bus in normal mode (engine monitor spec M8.4).
 */
#if GI_ENGINE_MONITOR
#define GM_MODULES(X)     X(ENGMON) X(INHIBIT)
#define GM_SEVERAL        1
#define GM_ANSWERS_BYTES  1
#define GM_STATUS_EXTRA   512
#define GM_ALSO_DISARM    ", and /engine_monitor_disarm"
#define GM_LISTEN_REFUSED "OBSERVE is refused while the engine monitor is " \
                          "armed; POST /engine_monitor_disarm first"
#else
#define GM_MODULES(X)     X(INHIBIT)
#define GM_SEVERAL        0
#define GM_ANSWERS_BYTES  0
#define GM_STATUS_EXTRA   0
#define GM_ALSO_DISARM    ""
#define GM_LISTEN_REFUSED "refused"             /* no module can ask for it */
#endif

/*
 * THE TICK INTERVAL, a setting of the image: the longest time between two passes
 * of the shared part on a silent bus. Each received frame makes a pass too.
 */
#define GM_TICK_MS 200

/* All the image's diag pages go out once in this time (spec 10; engine monitor
 * spec M8.3), so more pages means a shorter time between two. */
#define GM_DIAG_ROTATION_MS 1200

/* Each module's place in the list, and how many there are. */
#define GM_PLACE(name) GM_##name,
enum { GM_MODULES(GM_PLACE) GM_N };

#endif /* GM_IMAGE_H */
