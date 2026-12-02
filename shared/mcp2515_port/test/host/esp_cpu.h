/* esp_cpu.h for host builds on the MCP2515 fake: the core calls the port
 * makes, ESP-IDF v5.4.2's signatures
 * (components/esp_hw_support/include/esp_cpu.h, where
 * esp_cpu_get_core_id() and esp_cpu_get_cycle_count() are inlines). */
#ifndef MCP_FAKE_ESP_CPU_H
#define MCP_FAKE_ESP_CPU_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif
typedef uint32_t esp_cpu_cycle_count_t;
void esp_cpu_stall(int core_id);
void esp_cpu_unstall(int core_id);
int esp_cpu_get_core_id(void);
esp_cpu_cycle_count_t esp_cpu_get_cycle_count(void);
#ifdef __cplusplus
}
#endif

#endif
