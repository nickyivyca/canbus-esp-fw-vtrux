/* driver/spi_common.h for host builds on the MCP2515 fake: the bus
 * configuration and spi_bus_initialize(), with ESP-IDF v5.4.2's field order
 * and values (components/esp_driver_spi/include/driver/spi_common.h), and
 * spi_bus_free(), which a failed setup calls. The other calls are left out,
 * so a call the fake does not implement fails to link. */
#ifndef MCP_FAKE_DRIVER_SPI_COMMON_H
#define MCP_FAKE_DRIVER_SPI_COMMON_H

#include <stdbool.h>
#include <stdint.h>

#include "esp_err.h"
#include "hal/spi_types.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef int esp_intr_cpu_affinity_t;

typedef struct {
    union { int mosi_io_num; int data0_io_num; };
    union { int miso_io_num; int data1_io_num; };
    int sclk_io_num;
    union { int quadwp_io_num; int data2_io_num; };
    union { int quadhd_io_num; int data3_io_num; };
    int data4_io_num;
    int data5_io_num;
    int data6_io_num;
    int data7_io_num;
    bool data_io_default_level;
    int max_transfer_sz;
    uint32_t flags;
    esp_intr_cpu_affinity_t isr_cpu_id;
} spi_bus_config_t;

typedef enum {
    SPI_DMA_DISABLED = 0,
    SPI_DMA_CH1 = 1,
    SPI_DMA_CH2 = 2,
    SPI_DMA_CH_AUTO = 3,
} spi_common_dma_t;
typedef spi_common_dma_t spi_dma_chan_t;

esp_err_t spi_bus_initialize(spi_host_device_t host_id, const spi_bus_config_t *bus_config,
                             spi_dma_chan_t dma_chan);
/* ESP_ERR_INVALID_STATE if the bus is not initialised or still has a
 * device, as ESP-IDF's does. */
esp_err_t spi_bus_free(spi_host_device_t host_id);

#ifdef __cplusplus
}
#endif

#endif
