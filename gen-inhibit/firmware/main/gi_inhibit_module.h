/*
 * gi_inhibit_module -- the inhibit as a module of the shared part (spec 3.4).
 *
 * The adapter between gm_module.h's struct and the inhibit (gi_inhibit.h). Its
 * code is in gen_inhibit_core.c.
 */
#ifndef GI_INHIBIT_MODULE_H
#define GI_INHIBIT_MODULE_H

#include "gm_module.h"
#include "gi_inhibit.h"

#ifdef __cplusplus
extern "C" {
#endif

/* STATUS, COUNTERS, BUILD, STATUS2, SKIPS: 0x7F1 to 0x7F3, 0x7F8 and 0x7F9. */
#define GM_INH_DIAG_PAGES 5

void gm_inh_init(gi_state_t *st);
void gm_inh_take(gi_state_t *st, const gm_rx_t *rx, gi_events_t *ev);
void gm_inh_decide(gi_state_t *st, const gm_rx_t *rx, gi_emit_t *out,
                   gi_events_t *ev);
void gm_inh_check(gi_state_t *st, int64_t now, const gi_bus_t *bus,
                  gi_events_t *ev);
void gm_inh_sent(gi_state_t *st, const gm_sent_t *r, int64_t now,
                 gi_events_t *ev);
void gm_inh_bus_lost(gi_state_t *st, gi_self_off_t why);
gm_port_mode_t gm_inh_port_mode(const gi_state_t *st, uint8_t port);
bool gm_inh_answering(const gi_state_t *st);
bool gm_inh_sending(const gi_state_t *st, int64_t now);
bool gm_inh_records_errors(const gi_state_t *st);
bool gm_inh_refuses(const gi_state_t *st, gm_act_t act);
void gm_inh_diag_page(const gi_state_t *st, const gi_bus_t *bus, int64_t now,
                      uint8_t n, gi_frame_t *f);

#define GM_INHIBIT_STATE            /* gi_state_t has a place for it: `inh` */

/* The inhibit's entry in gm_list.h. Only time can end nothing of it: no tick(). */
#define GM_INHIBIT_MODULE                                                    \
    {                                                                          \
        .init = gm_inh_init,                                                   \
        .take = gm_inh_take,                                                  \
        .decide = gm_inh_decide,                                               \
        .check = gm_inh_check,                                                 \
        .sent = gm_inh_sent,                                                   \
        .bus_lost = gm_inh_bus_lost,                                           \
        .port_mode = gm_inh_port_mode,                                         \
        .answering = gm_inh_answering,                                         \
        .sending = gm_inh_sending,                                             \
        .records_errors = gm_inh_records_errors,                               \
        .refuses = gm_inh_refuses,                                             \
        .diag_pages = GM_INH_DIAG_PAGES,                                       \
        .diag_page = gm_inh_diag_page,                                         \
    }

#ifdef __cplusplus
}
#endif

#endif /* GI_INHIBIT_MODULE_H */
