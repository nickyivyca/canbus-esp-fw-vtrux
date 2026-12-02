/* freertos/task.h for host builds on the MCP2515 fake: vTaskDelay(), which
 * moves the fake's clock by the ticks given and is counted
 * (mcp_fake_idf_task_delays()). No other task call is given, so a port that
 * starts a task fails to link (M13). */
#ifndef MCP_FAKE_FREERTOS_TASK_H
#define MCP_FAKE_FREERTOS_TASK_H

#include "freertos/FreeRTOS.h"

#ifdef __cplusplus
extern "C" {
#endif
void vTaskDelay(const TickType_t xTicksToDelay);
#ifdef __cplusplus
}
#endif

#endif
