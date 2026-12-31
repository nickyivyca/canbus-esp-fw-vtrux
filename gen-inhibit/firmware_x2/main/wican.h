/*
 * wican.h -- what gi_wican.c uses of the stock WiCAN code, for the image that has
 * none of it (../README.md). The names and the types are shared/wican's; the code
 * behind them is wican_x2.c, on vtrux/web_ota. So gi_wican.c, with the inhibit's
 * requests and their answers, is the same file on every board.
 */
#ifndef WICAN_H
#define WICAN_H

#include <stdbool.h>
#include <stddef.h>
#include "esp_http_server.h"

typedef enum
{
    WICAN_OTA_GO,
    WICAN_OTA_REFUSED,
    WICAN_OTA_NO_ANSWER,
} wican_ota_answer_t;

typedef struct
{
    bool (*owns_bus)(void);                 /* not used: this image has no stock handler */
    wican_ota_answer_t (*ota_begin)(void);
    void (*ota_failed)(void);
    void (*command_refused)(void);          /* not used: it has no SLCAN */
    const char *flash_write_refused_body;   /* not used, as owns_bus */
    const char *ota_refused_body;
    const char *ota_no_answer_body;
} wican_bus_owner_t;

typedef void (*wican_uri_hook_t)(httpd_handle_t server, bool restart);

void wican_register_bus_owner(const wican_bus_owner_t *owner);
void wican_register_uris(wican_uri_hook_t hook, size_t slots);

#endif /* WICAN_H */
