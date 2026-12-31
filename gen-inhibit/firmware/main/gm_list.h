/*
 * gm_list -- the modules of this image (spec 3.4). THE ONE LIST.
 *
 * This header and the source list in main/CMakeLists.txt are the only places
 * that say which modules an image has. A module that is not in the list is not
 * compiled, so it leaves no code in the image (spec 1 goal 2, 12.3 item 3).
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
 */
#ifndef GM_LIST_H
#define GM_LIST_H

#include "gm_module.h"
#include "gi_inhibit_module.h"

#if GI_ENGINE_MONITOR
#include "gi_engmon_module.h"
#define GM_OPTIONAL_STATE   em_t em;            /* the engine monitor's */
#define GM_OPTIONAL_MODULES GM_ENGMON_MODULE,
#else
#define GM_OPTIONAL_STATE
#define GM_OPTIONAL_MODULES
#endif

/*
 * A constant in every file that uses it, on purpose: with one module the
 * compiler then puts direct calls in place of the loop and drops the list.
 */
static const gm_module_t GM_LIST[] = {
    GM_OPTIONAL_MODULES
    GM_INHIBIT_MODULE,
};
#define GM_N ((int)(sizeof(GM_LIST) / sizeof(GM_LIST[0])))

#endif /* GM_LIST_H */
