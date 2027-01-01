#ifndef MOCK_FREERTOS_TASK_H
#define MOCK_FREERTOS_TASK_H
#include "freertos/FreeRTOS.h"
TickType_t xTaskGetTickCount(void);
/* ESP-IDF v5.4.2's value: a task that is not pinned to a core. */
#define tskNO_AFFINITY ((BaseType_t)0x7FFFFFFF)
/* The core the task is pinned to, or tskNO_AFFINITY (T22). NULL: the calling
 * task, the only one asked for here. */
BaseType_t xTaskGetCoreID(void *task);
#endif
