/* sdkconfig.h for host builds on the MCP2515 fake: the target only, from
 * -DMCP_FAKE_TARGET (0, the default: esp32s3; 1: esp32c3; 2: a two-core
 * chip M12's stop does not know, ESP32's name). The port's restart stop
 * reads it; nothing else here does. */
#ifndef MCP_FAKE_HOST_SDKCONFIG_H
#define MCP_FAKE_HOST_SDKCONFIG_H

#ifndef MCP_FAKE_TARGET
#define MCP_FAKE_TARGET 0
#endif
#if MCP_FAKE_TARGET == 0
#define CONFIG_IDF_TARGET_ESP32S3 1
#elif MCP_FAKE_TARGET == 1
#define CONFIG_IDF_TARGET_ESP32C3 1
#else
#define CONFIG_IDF_TARGET_ESP32 1
#endif
#define CONFIG_FREERTOS_HZ 1000

#endif
