/* Minimal host task.h for state_copy's tests: the two calls that the
 * component may make (../../README.md). The tests define them. */
#ifndef STATE_COPY_HOST_FREERTOS_TASK_H
#define STATE_COPY_HOST_FREERTOS_TASK_H

#include "freertos/FreeRTOS.h"

#ifdef __cplusplus
extern "C" {
#endif
void vTaskDelay(TickType_t ticks);
TickType_t xTaskGetTickCount(void);
#ifdef __cplusplus
}
#endif

#endif
