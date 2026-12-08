#ifndef MOCK_FREERTOS_TIMERS_H
#define MOCK_FREERTOS_TIMERS_H
#include "freertos/FreeRTOS.h"
TimerHandle_t xTimerCreate(const char *name, TickType_t period, UBaseType_t reload,
                           void *id, TimerCallbackFunction_t cb);
BaseType_t xTimerStart(TimerHandle_t t, TickType_t wait);
BaseType_t xTimerStop(TimerHandle_t t, TickType_t wait);
#endif
