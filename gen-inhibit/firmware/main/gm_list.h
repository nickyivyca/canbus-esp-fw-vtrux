/*
 * gm_list -- the core's table of this image's modules (spec 3.4). Which modules
 * there are, and in what order, is in gm_image.h.
 */
#ifndef GM_LIST_H
#define GM_LIST_H

#include "gm_image.h"
#include "gm_module.h"
#include "gi_inhibit_module.h"
#if GI_ENGINE_MONITOR
#include "gi_engmon_module.h"
#endif

/* The modules' own state in gi_state_t. The inhibit's has its place there. */
#define GM_STATE_OF(name) GM_##name##_STATE

/*
 * A constant in every file that uses it, on purpose: with one module the
 * compiler then puts direct calls in place of the loop and drops the table.
 */
#define GM_LIST_ENTRY(name) GM_##name##_MODULE,
static const gm_module_t GM_LIST[] = { GM_MODULES(GM_LIST_ENTRY) };

#endif /* GM_LIST_H */
