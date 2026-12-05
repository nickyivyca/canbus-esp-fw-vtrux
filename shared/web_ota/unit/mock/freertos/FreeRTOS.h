/* Host stand-in for FreeRTOS (web_ota unit tests): types, timers, event
 * groups and task creation, each recorded by stub.c. No scheduler: a task is
 * recorded, never run, and an event-group wait returns what is set. */
#ifndef MOCK_FREERTOS_H
#define MOCK_FREERTOS_H
#include <stdint.h>
#include <stddef.h>

typedef int BaseType_t;
typedef unsigned int UBaseType_t;
typedef uint32_t TickType_t;
typedef uint32_t EventBits_t;
typedef void *TaskHandle_t;
typedef void *TimerHandle_t;
typedef void *EventGroupHandle_t;
typedef void (*TaskFunction_t)(void *);
typedef void (*TimerCallbackFunction_t)(TimerHandle_t);

#define pdTRUE  1
#define pdFALSE 0
#define pdPASS  1
#define portMAX_DELAY ((TickType_t)0xffffffffu)
#define portTICK_PERIOD_MS 1
#define pdMS_TO_TICKS(ms) ((TickType_t)(ms))
#define pdTICKS_TO_MS(t) ((uint32_t)(t))
#define tskNO_AFFINITY ((BaseType_t)0x7FFFFFFF)

#define BIT0  0x00000001u
#define BIT1  0x00000002u
#define BIT2  0x00000004u
#define BIT3  0x00000008u
#define BIT4  0x00000010u

#endif
