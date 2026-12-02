/* Host stand-in for the build's sdkconfig.h: the target, from the Makefile's
 * -DMOCK_TARGET (0: esp32s3, 1: esp32c3, 2: a two-core chip the restart
 * stop does not know). */
#ifndef MOCK_SDKCONFIG_H
#define MOCK_SDKCONFIG_H
#ifndef MOCK_TARGET
#define MOCK_TARGET 0
#endif
#if MOCK_TARGET == 0
#define CONFIG_IDF_TARGET_ESP32S3 1
#elif MOCK_TARGET == 1
#define CONFIG_IDF_TARGET_ESP32C3 1
#else
#define CONFIG_IDF_TARGET_ESP32 1
#endif
#endif
