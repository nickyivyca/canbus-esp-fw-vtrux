/* Host stand-in for esp_hw_support's esp_cpu.h: the core id the case sets,
 * each stall recorded, and a cycle count that follows the stub's clock. */
#ifndef MOCK_ESP_CPU_H
#define MOCK_ESP_CPU_H
#include <stdint.h>
typedef uint32_t esp_cpu_cycle_count_t;
int esp_cpu_get_core_id(void);
void esp_cpu_stall(int core_id);
esp_cpu_cycle_count_t esp_cpu_get_cycle_count(void);
#endif
