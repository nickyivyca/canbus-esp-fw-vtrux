/* freertos/FreeRTOS.h for host builds on the MCP2515 fake: the tick type
 * and pdMS_TO_TICKS() at the charge-interposer's CONFIG_FREERTOS_HZ, 1000
 * (charge-interposer/firmware/sdkconfig at 843558ae). */
#ifndef MCP_FAKE_FREERTOS_H
#define MCP_FAKE_FREERTOS_H

#include <stdint.h>

typedef uint32_t TickType_t;
#ifndef configTICK_RATE_HZ
#define configTICK_RATE_HZ 1000
#endif
#define portMAX_DELAY ((TickType_t)0xffffffffUL)
#define pdMS_TO_TICKS(xTimeInMs) \
    ((TickType_t)(((TickType_t)(xTimeInMs) * (TickType_t)configTICK_RATE_HZ) / (TickType_t)1000U))
#define portTICK_PERIOD_MS ((TickType_t)1000 / configTICK_RATE_HZ)

#endif
