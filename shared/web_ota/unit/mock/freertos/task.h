#ifndef MOCK_FREERTOS_TASK_H
#define MOCK_FREERTOS_TASK_H
#include "freertos/FreeRTOS.h"
BaseType_t xTaskCreatePinnedToCore(TaskFunction_t fn, const char *name, uint32_t stack,
                                   void *arg, UBaseType_t prio, TaskHandle_t *out,
                                   BaseType_t core);
void vTaskDelay(TickType_t t);
void vTaskDelete(TaskHandle_t t);
#endif
