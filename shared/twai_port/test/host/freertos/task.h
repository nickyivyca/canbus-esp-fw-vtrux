#ifndef TWAI_FAKE_HOST_FREERTOS_TASK_H
#define TWAI_FAKE_HOST_FREERTOS_TASK_H

#include "freertos/FreeRTOS.h"

typedef void *TaskHandle_t;
#define tskNO_AFFINITY          ((BaseType_t)0x7FFFFFFF)

#ifdef __cplusplus
extern "C" {
#endif
/* host_platform.c: the fake's clock, in ticks. */
TickType_t xTaskGetTickCount(void);
/* twai_fake.c, weak: the core the calling task is pinned to, or
 * tskNO_AFFINITY (twai_fake.h, twai_fake_set_core(), _set_unpinned()). */
BaseType_t xTaskGetCoreID(TaskHandle_t task);
#ifdef __cplusplus
}
#endif

#endif
