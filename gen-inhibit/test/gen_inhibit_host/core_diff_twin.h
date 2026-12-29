/*
 * core_diff_twin.h -- what core_diff_twin.c gives core_diff_fuzz.c, which also compares
 * the core's functions that take no state. Gen-inhibit tester, 2026-12-28.
 */
#ifndef GI_CORE_DIFF_TWIN_H
#define GI_CORE_DIFF_TWIN_H

#include "core_diff.h"

/* The old core's functions; loads it on the first call. */
const cd_api_t *cd_old(void);

/* Writes a field that gen_inhibit.c writes itself, in both cores' states. */
void cd_shim_write(gi_state_t *st, int which, int value);

/* One value of both sides. A difference is printed; cd_end() then ends the program. */
void cd_same(const char *call, int64_t now, const char *what, int64_t vnew, int64_t vold);
void cd_end(void);

#endif
