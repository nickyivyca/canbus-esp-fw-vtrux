/* Minimal host FreeRTOS.h for builds on the twai_port fake (test/README.md,
 * "Headers"): one tick is one millisecond, as both projects configure. */
#ifndef TWAI_FAKE_HOST_FREERTOS_H
#define TWAI_FAKE_HOST_FREERTOS_H

#include <stddef.h>     /* as ESP-IDF's FreeRTOS.h includes it */
#include <stdint.h>

typedef uint32_t TickType_t;
typedef int BaseType_t;
#define portMAX_DELAY           ((TickType_t)0xffffffffUL)
#define portTICK_PERIOD_MS      1
#define configTICK_RATE_HZ      1000
#define pdMS_TO_TICKS(ms)       ((TickType_t)(ms))
#define pdTRUE                  1
#define pdFALSE                 0
/* The cores of the image: 1 unless the build gives -DportNUM_PROCESSORS=2, as
 * for an ESP32-S3 image with CONFIG_FREERTOS_UNICORE off (twai_port T22). */
#ifndef portNUM_PROCESSORS
#define portNUM_PROCESSORS      1
#endif

typedef struct { int unused; } portMUX_TYPE;
#define portMUX_INITIALIZER_UNLOCKED { 0 }
#ifdef HOST_CRITICAL_HOOKS
/* A test that checks what one critical section holds defines these two
 * (twai_port T23, test_arb_on_fake.c). */
#ifdef __cplusplus
extern "C" {
#endif
void host_enter_critical(void);
void host_exit_critical(void);
#ifdef __cplusplus
}
#endif
#define taskENTER_CRITICAL(m)   ((void)(m), host_enter_critical())
#define taskEXIT_CRITICAL(m)    ((void)(m), host_exit_critical())
#else
#define taskENTER_CRITICAL(m)   ((void)(m))
#define taskEXIT_CRITICAL(m)    ((void)(m))
#endif

#endif
