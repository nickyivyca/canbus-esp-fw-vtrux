/*
 * gi_engmon_dev -- the engine monitor's requests, from a client's call to the
 * worker (engine monitor spec M8.1; SPEC 3.4, 8.1).
 *
 * This header has no code, so gen_inhibit.c includes it in every image. Only the
 * images that contain the module compile gi_engmon_dev.c.
 */
#ifndef GI_ENGMON_DEV_H
#define GI_ENGMON_DEV_H

#include <stdint.h>
#include "esp_err.h"

#ifdef __cplusplus
extern "C" {
#endif

/*
 * `mode` is an em_mode_t (gi_engmon.h): 0 disarms. Posted and awaited as a mode
 * change of the inhibit is, with the same 1 s bound. The results:
 *   ESP_OK                 applied;
 *   ESP_ERR_NOT_ALLOWED    a firmware update holds the bus;
 *   ESP_ERR_TIMEOUT / ESP_ERR_NOT_FINISHED  not taken within 1 s;
 *   ESP_ERR_INVALID_ARG    not a mode;
 *   GEN_INHIBIT_ERR_EM_*   refused, for the reason that it names.
 */
#define GEN_INHIBIT_ERR_EM_OBSERVE      0x7E01  /* the inhibit is in OBSERVE */
#define GEN_INHIBIT_ERR_EM_PASSED       0x7E02  /* both monitors are complete */
#define GEN_INHIBIT_ERR_EM_BUS          0x7E03  /* the bus would not come up */
#define GEN_INHIBIT_ERR_EM_CONTROLLER   0x7E04  /* off the bus, the inhibit armed */
#define GEN_INHIBIT_ERR_EM_BOOT_WRITES  0x7E05  /* the boot's flash writes are not done */
esp_err_t gen_inhibit_set_engmon(int mode);

/* The worker's half: the module's entry in gen_inhibit.c's GM_APPLY. `value` is
 * the em_mode_t; it has one request, so `what` and `arg` say nothing. */
#define GM_ENGMON_APPLY gm_em_apply
esp_err_t gm_em_apply(uint8_t what, uint32_t value, uint32_t arg);

#ifdef __cplusplus
}
#endif

#endif /* GI_ENGMON_DEV_H */
