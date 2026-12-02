/* Host stand-in for soc/gpio_sig_map.h: the plain GPIO output signal. The
 * stub accepts the S3's (256) and the C3's (128) value for the target. */
#ifndef MOCK_SOC_GPIO_SIG_MAP_H
#define MOCK_SOC_GPIO_SIG_MAP_H
#include "sdkconfig.h"
#if CONFIG_IDF_TARGET_ESP32C3
#define SIG_GPIO_OUT_IDX    128
#else
#define SIG_GPIO_OUT_IDX    256
#endif
#endif
