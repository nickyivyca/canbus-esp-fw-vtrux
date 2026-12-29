/* Minimal host FreeRTOS.h for state_copy's tests. It has no critical section
 * and no lock, so a component that uses one does not build here (S5). */
#ifndef STATE_COPY_HOST_FREERTOS_H
#define STATE_COPY_HOST_FREERTOS_H

#include <stddef.h>
#include <stdint.h>

typedef uint32_t TickType_t;
typedef int BaseType_t;
typedef unsigned UBaseType_t;
#define portMAX_DELAY           ((TickType_t)0xffffffffUL)
#define portTICK_PERIOD_MS      1
#define configTICK_RATE_HZ      1000
#define pdMS_TO_TICKS(ms)       ((TickType_t)(ms))
#define pdTRUE                  1
#define pdFALSE                 0

#endif
