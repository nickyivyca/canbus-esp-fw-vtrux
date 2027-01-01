/* Host stand-in for task.h: the reader's sleep and the tick count. Each test
 * defines them. */
#ifndef MOCK_FREERTOS_TASK_H
#define MOCK_FREERTOS_TASK_H
#include "freertos/FreeRTOS.h"
void vTaskDelay(TickType_t ticks);
TickType_t xTaskGetTickCount(void);
#endif
