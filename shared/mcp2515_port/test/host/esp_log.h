/* esp_log.h for host builds on the MCP2515 fake: every ESP_LOGx call is
 * counted (mcp_fake_idf_logs()), so a case can check that a path logs
 * nothing (M12), and printed when MCP_FAKE_LOG_PRINT is set at run time. */
#ifndef MCP_FAKE_ESP_LOG_H
#define MCP_FAKE_ESP_LOG_H

#ifdef __cplusplus
extern "C" {
#endif
void mcp_fake_idf_log(char level, const char *tag, const char *fmt, ...);
#ifdef __cplusplus
}
#endif

#define ESP_LOGE(tag, ...) mcp_fake_idf_log('E', tag, __VA_ARGS__)
#define ESP_LOGW(tag, ...) mcp_fake_idf_log('W', tag, __VA_ARGS__)
#define ESP_LOGI(tag, ...) mcp_fake_idf_log('I', tag, __VA_ARGS__)
#define ESP_LOGD(tag, ...) mcp_fake_idf_log('D', tag, __VA_ARGS__)
#define ESP_LOGV(tag, ...) mcp_fake_idf_log('V', tag, __VA_ARGS__)
#define ESP_EARLY_LOGE ESP_LOGE
#define ESP_EARLY_LOGW ESP_LOGW
#define ESP_EARLY_LOGI ESP_LOGI
#define ESP_DRAM_LOGE ESP_LOGE

#endif
