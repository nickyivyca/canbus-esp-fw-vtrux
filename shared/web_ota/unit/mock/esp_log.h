/* Host stand-in for ESP-IDF's esp_log.h: the arguments are evaluated and
 * nothing is printed. The format is not checked: the target's uint32_t is
 * unsigned long, the host's unsigned int, so a format right on the target
 * fails on the host. */
#ifndef MOCK_ESP_LOG_H
#define MOCK_ESP_LOG_H
static inline void mock_log_sink(const char *tag, const char *fmt, ...) { (void)tag; (void)fmt; }
#define ESP_LOGE(tag, fmt, ...) mock_log_sink(tag, fmt, ##__VA_ARGS__)
#define ESP_LOGW(tag, fmt, ...) mock_log_sink(tag, fmt, ##__VA_ARGS__)
#define ESP_LOGI(tag, fmt, ...) mock_log_sink(tag, fmt, ##__VA_ARGS__)
#define ESP_LOGD(tag, fmt, ...) mock_log_sink(tag, fmt, ##__VA_ARGS__)
#endif
