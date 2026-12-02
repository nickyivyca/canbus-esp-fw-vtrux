/* Host stand-in for soc/soc_caps.h: the cores and GPIO pins of the target
 * sdkconfig.h names (ESP-IDF v5.4.2's values). */
#ifndef MOCK_SOC_SOC_CAPS_H
#define MOCK_SOC_SOC_CAPS_H
#include "sdkconfig.h"
#if CONFIG_IDF_TARGET_ESP32S3
#define SOC_CPU_CORES_NUM   2
#define SOC_GPIO_PIN_COUNT  49
#elif CONFIG_IDF_TARGET_ESP32C3
#define SOC_CPU_CORES_NUM   1
#define SOC_GPIO_PIN_COUNT  22
#else
#define SOC_CPU_CORES_NUM   2
#define SOC_GPIO_PIN_COUNT  40
#endif
#endif
