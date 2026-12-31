/*
 * gm_module -- what a module is to the shared part (spec 3.4, user 2026-12-31).
 *
 * A module only decides. It takes received frames and the time, and gives back
 * the frames to send. The shared part owns the CAN port, the sending, the web
 * server and the flash. It calls every module through the struct below and
 * names none of them: gm_image.h has the image's one list.
 *
 * PLATFORM-FREE, like the rest of the core (gen_inhibit_core.h).
 *
 * A module's own files know nothing of this struct or of gi_state_t. A thin
 * adapter for each module fills the struct: the inhibit's is in
 * gen_inhibit_core.c, the engine monitor's in gi_engmon_module.c.
 *
 * THE ORDER OF THE CALLS IS FIXED (the reviewer, 2026-12-31), by the list and by
 * the two steps of each kind of call. Each step goes through the whole list, in
 * the list's order, before the next step starts:
 *
 *   a received frame   take()    every module reads the frame
 *                      decide()  every module may answer it
 *   a pass             tick()    what only time can end
 *                      (the shared part sends a diag page here, if one is due)
 *                      check()   the arm gate and the trips
 *
 * A hook that is NULL is not called. With one module in the list, the compiler
 * calls it directly and the list takes no flash.
 */
#ifndef GM_MODULE_H
#define GM_MODULE_H

#include <stddef.h>

#include "gi_types.h"
#include "gi_signals.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef struct gi_state gi_state_t;     /* gen_inhibit_core.h */

/* The CAN port of the vehicle. The only one until a board with two is used. */
#define GM_PORT_VEHICLE 0

/* One received frame. */
typedef struct
{
    uint8_t  port;
    bool     ext;                       /* a 29-bit ID */
    uint8_t  dlc;
    uint32_t id;
    const uint8_t *data;
    int64_t  t_us;                      /* when it was received */
    const gi_sig_news_t *news;          /* what it changed in the shared signals */
} gm_rx_t;

/* The mode that a module wants a CAN port in. In rising order of need. */
typedef enum
{
    GM_PORT_OFF = 0,
    GM_PORT_LISTEN_ONLY,
    GM_PORT_NORMAL,
} gm_port_mode_t;

/*
 * What a module can refuse. The client's text for a refusal is the image's, not
 * the module's: the web server's code takes its texts once, at boot
 * (gi_wican.c; GM_ALSO_DISARM in gm_image.h is a module's part of them).
 *
 * GM_ACT_RESTART has no user yet: today a restart is never refused. The place
 * for it is web_ota_register_restart_gate().
 */
typedef enum
{
    GM_ACT_FLASH_WRITE = 0,             /* spec 5.1 item 3 */
    GM_ACT_UPDATE,                      /* a firmware update, spec 9.3 */
    GM_ACT_RESTART,
} gm_act_t;

/* What became of a frame that the module gave to send. */
typedef enum
{
    GM_SENT_QUEUED = 0,                 /* the sender took it, or refused it */
    GM_SENT_DONE,                       /* the controller sent it, or it failed */
    GM_SENT_SKIPPED,                    /* it missed its deadline (5.2 item 5) */
} gm_sent_kind_t;

typedef struct
{
    gm_sent_kind_t what;
    bool           ok;
    uint8_t        port;
    uint8_t        cls;                 /* gi_tx_kind_t: the frame's class */
    gi_abort_t     trip;                /* the intercept's trip that this is, or none */
} gm_sent_t;

typedef struct
{
    /* At boot. The state is all zero before it. */
    void (*init)(gi_state_t *st);

    /* A received frame: see THE ORDER above. */
    void (*take)(gi_state_t *st, const gm_rx_t *rx, gi_events_t *ev);
    void (*decide)(gi_state_t *st, const gm_rx_t *rx, gi_emit_t *out,
                   gi_events_t *ev);

    /* A pass of the shared part, on a silent bus too. */
    void (*tick)(gi_state_t *st, int64_t now);
    void (*check)(gi_state_t *st, int64_t now, const gi_bus_t *bus,
                  gi_events_t *ev);

    /* What became of a frame of this module's. */
    void (*sent)(gi_state_t *st, const gm_sent_t *r, int64_t now,
                 gi_events_t *ev);

    /* The device lost the bus. The module is off when this returns. */
    void (*bus_lost)(gi_state_t *st, gi_self_off_t why);

    /*
     * The mode this module wants `port` in now. The shared part combines all
     * modules' wishes, and no module takes a port down by itself.
     */
    gm_port_mode_t (*port_mode)(const gi_state_t *st, uint8_t port);

    /*
     * answering()      its answers to 0x051 are going out, or would be. When this
     *                  ends, its pending answer is withdrawn (5.2 item 5).
     * sending()        they are going on the wire, so a diag page waits for the
     *                  moment after one (5.1 item 4). Not so in a dry run.
     * records_errors() error events count for it (7 trip 6).
     */
    bool (*answering)(const gi_state_t *st);
    bool (*sending)(const gi_state_t *st, int64_t now);
    bool (*records_errors)(const gi_state_t *st);

    /* The module does not allow this now. */
    bool (*refuses)(const gi_state_t *st, gm_act_t act);

    /*
     * Its object on the status page, name and all, from the page's copy of the
     * state: what snprintf() returns. The inhibit has none: its fields are the
     * page's own, from before there were modules.
     */
    int (*status_json)(const gi_state_t *st, int64_t now, char *buf,
                       size_t buflen);

    /* Its diag pages: how many, and page `n` of them (10). */
    uint8_t diag_pages;
    void (*diag_page)(const gi_state_t *st, const gi_bus_t *bus, int64_t now,
                      uint8_t n, gi_frame_t *f);
} gm_module_t;

#ifdef __cplusplus
}
#endif

#endif /* GM_MODULE_H */
