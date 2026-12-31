/*
 * gi_engmon_module -- the engine monitor as a module of the shared part
 * (spec 3.4; engine-monitor/SPEC.md).
 *
 * The adapter between gm_module.h's struct and the module (gi_engmon.h). Only
 * the images that contain the module compile it (GI_ENGINE_MONITOR).
 */
#ifndef GI_ENGMON_MODULE_H
#define GI_ENGMON_MODULE_H

#include "gm_module.h"
#include "gi_engmon.h"

#ifdef __cplusplus
extern "C" {
#endif

void gm_em_init(gi_state_t *st);
void gm_em_decide(gi_state_t *st, const gm_rx_t *rx, gi_emit_t *out,
                  gi_events_t *ev);
void gm_em_tick(gi_state_t *st, int64_t now);
void gm_em_sent(gi_state_t *st, const gm_sent_t *r, int64_t now,
                gi_events_t *ev);
void gm_em_bus_lost(gi_state_t *st, gi_self_off_t why);
gm_port_mode_t gm_em_port_mode(const gi_state_t *st, uint8_t port);
bool gm_em_answering(const gi_state_t *st);
bool gm_em_sending(const gi_state_t *st, int64_t now);
bool gm_em_records_errors(const gi_state_t *st);

bool gm_em_refuses(const gi_state_t *st, gm_act_t act);
int gm_em_status_json(const gi_state_t *st, int64_t now, char *buf,
                      size_t buflen);

/* gi_engmon_diag.c: ENGMON_Status, ENGMON_Values, 0x7FA and 0x7FB (M8.3). */
#define GM_EM_DIAG_PAGES 2
void gm_em_diag_page(const gi_state_t *st, const gi_bus_t *bus, int64_t now,
                     uint8_t n, gi_frame_t *f);

#define GM_ENGMON_STATE em_t em;

/* The module's entry in gm_list.h. It reads a frame and answers it in one call. */
#define GM_ENGMON_MODULE                                                       \
    {                                                                          \
        .init = gm_em_init,                                                    \
        .decide = gm_em_decide,                                               \
        .tick = gm_em_tick,                                                    \
        .sent = gm_em_sent,                                                    \
        .bus_lost = gm_em_bus_lost,                                            \
        .port_mode = gm_em_port_mode,                                          \
        .answering = gm_em_answering,                                          \
        .sending = gm_em_sending,                                              \
        .records_errors = gm_em_records_errors,                                \
        .refuses = gm_em_refuses,                                              \
        .status_json = gm_em_status_json,                                      \
        .diag_pages = GM_EM_DIAG_PAGES,                                        \
        .diag_page = gm_em_diag_page,                                          \
    }

/*
 * Arm the module (engine monitor spec M8.1). `new_bus`: the driver was installed
 * for it, so the link's counts start from zero, as at an arm of the inhibit.
 * What the inhibit remembers is left alone. A refusal changes nothing.
 * em_disarm() needs nothing of the core's.
 */
em_arm_t gi_engmon_arm(gi_state_t *st, em_mode_t mode, bool new_bus,
                       int64_t now);

#ifdef __cplusplus
}
#endif

#endif /* GI_ENGMON_MODULE_H */
