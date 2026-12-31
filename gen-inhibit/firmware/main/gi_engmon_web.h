/*
 * gi_engmon_web -- the engine monitor module's two requests (engine monitor
 * spec M8.1), registered by gi_wican.c in the images that have the module. This
 * header has no code, so gi_wican.c includes it in every image.
 */
#ifndef GI_ENGMON_WEB_H
#define GI_ENGMON_WEB_H

#include "esp_http_server.h"

/* What em_web_register() adds (shared/web_ota N5 sizes the table from it). */
#define EM_URI_COUNT 2      /* /engine_monitor_arm, /engine_monitor_disarm */

/* The module's entries for gi_wican.c's list (gm_image.h). */
#define GM_ENGMON_URIS     EM_URI_COUNT
#define GM_ENGMON_REGISTER em_web_register

/* At every server start. */
void em_web_register(httpd_handle_t server);

#endif /* GI_ENGMON_WEB_H */
