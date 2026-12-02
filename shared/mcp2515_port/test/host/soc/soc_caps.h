/* soc/soc_caps.h for host builds on the MCP2515 fake: the cores and GPIO
 * pins of the target sdkconfig.h names, ESP-IDF v5.4.2's values
 * (components/soc/<target>/include/soc/soc_caps.h). */
#ifndef MCP_FAKE_HOST_SOC_CAPS_H
#define MCP_FAKE_HOST_SOC_CAPS_H

#include "sdkconfig.h"

#if CONFIG_IDF_TARGET_ESP32S3
#define SOC_CPU_CORES_NUM 2
#define SOC_GPIO_PIN_COUNT 49
#elif CONFIG_IDF_TARGET_ESP32C3
#define SOC_CPU_CORES_NUM 1
#define SOC_GPIO_PIN_COUNT 22
#else
#define SOC_CPU_CORES_NUM 2
#define SOC_GPIO_PIN_COUNT 40
#endif

#endif
