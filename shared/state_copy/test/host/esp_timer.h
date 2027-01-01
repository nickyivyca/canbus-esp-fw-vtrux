/* Minimal host esp_timer.h for state_copy's tests, which define the call. */
#ifndef STATE_COPY_HOST_ESP_TIMER_H
#define STATE_COPY_HOST_ESP_TIMER_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
int64_t esp_timer_get_time(void);
#ifdef __cplusplus
}
#endif

#endif
