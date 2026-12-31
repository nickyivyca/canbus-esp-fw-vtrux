/*
 * gm_host -- the shared part on the device, for the worker half of a module's
 * requests (spec 3.4, 8.1). The code is in gen_inhibit.c.
 *
 * A request comes from another task, waits in the worker's one slot, and is
 * applied by the worker between two frames (spec 3). The module that it is for
 * applies it, in its GM_APPLY entry. A module owns no part of the bus: it asks
 * the shared part to bring the port up, and the shared part releases it when no
 * module wants it any more.
 */
#ifndef GM_HOST_H
#define GM_HOST_H

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"

#include "gen_inhibit_core.h"

#ifdef __cplusplus
extern "C" {
#endif

/*
 * A module's request, in the worker: `what`, `value` and `arg` are the module's
 * own. The result goes back to who asked.
 */
typedef esp_err_t (*gm_apply_t)(uint8_t what, uint32_t value, uint32_t arg);

/*
 * From any task but the worker: post a request for the module at `module` in the
 * list and wait for its result. Beside the module's own results:
 *   ESP_ERR_INVALID_STATE  called from the worker;
 *   ESP_ERR_TIMEOUT / ESP_ERR_NOT_FINISHED  not taken within 1 s: withdrawn.
 */
esp_err_t gm_request(int module, uint8_t what, uint32_t value, uint32_t arg);

/* ------------------------------------------ in the worker, for GM_APPLY only -- */

/* The core's state, which only the worker touches. */
gi_state_t *gm_state(void);

/* A firmware update holds the bus (spec 8.1, UPDATING). */
bool gm_updating(void);

/* The vehicle port's controller is on the bus. */
bool gm_port_running(void);

/*
 * Bring the vehicle port up in normal mode, with the bus settings of spec 3.2,
 * for a module that wants it while no other does. A driver that is up with its
 * controller off the bus is installed again.
 */
esp_err_t gm_port_up(void);

/* After a bring-up: the sender starts from new, with nothing pending. */
void gm_port_new_sender(void);

/*
 * At the end of a request: hold the bus or release it, by what all the modules
 * want now. A pending answer is withdrawn before a release.
 */
void gm_port_settle(void);

#ifdef __cplusplus
}
#endif

#endif /* GM_HOST_H */
