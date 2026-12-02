/* hal/spi_types.h for host builds on the MCP2515 fake: spi_host_device_t,
 * ESP-IDF v5.4.2's values (components/hal/include/hal/spi_types.h). */
#ifndef MCP_FAKE_HAL_SPI_TYPES_H
#define MCP_FAKE_HAL_SPI_TYPES_H

typedef enum {
    SPI1_HOST = 0,
    SPI2_HOST = 1,
    SPI3_HOST = 2,
    SPI_HOST_MAX,
} spi_host_device_t;

typedef int spi_clock_source_t;
typedef int spi_sampling_point_t;
#define SPI_CLK_SRC_DEFAULT 0

#endif
