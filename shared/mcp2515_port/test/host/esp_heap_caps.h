/* esp_heap_caps.h for host builds on the MCP2515 fake: heap_caps_calloc()
 * and heap_caps_free(), ESP-IDF v5.4.2's signatures and the two capability
 * bits the port asks for (components/heap/include/esp_heap_caps.h). Every
 * allocation is counted (mcp_fake_idf_allocs()), so a case can check that
 * nothing is allocated after setup (M13), and
 * mcp_fake_idf_fail_allocs_after() makes one fail. */
#ifndef MCP_FAKE_ESP_HEAP_CAPS_H
#define MCP_FAKE_ESP_HEAP_CAPS_H

#include <stddef.h>
#include <stdint.h>

#define MALLOC_CAP_8BIT (1 << 2)
#define MALLOC_CAP_INTERNAL (1 << 11)

#ifdef __cplusplus
extern "C" {
#endif
void *heap_caps_calloc(size_t n, size_t size, uint32_t caps);
void heap_caps_free(void *ptr);
#ifdef __cplusplus
}
#endif

#endif
