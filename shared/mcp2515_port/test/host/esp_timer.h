/* esp_timer.h for host builds on the MCP2515 fake: esp_timer_get_time(),
 * the fake's clock in microseconds. */
#ifndef MCP_FAKE_ESP_TIMER_H
#define MCP_FAKE_ESP_TIMER_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
int64_t esp_timer_get_time(void);
#ifdef __cplusplus
}
#endif

#endif
