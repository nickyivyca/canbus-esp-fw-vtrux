/* driver/spi_master.h for host builds on the MCP2515 fake: the device
 * configuration, the transaction and the two calls the port makes,
 * spi_bus_add_device() and spi_device_polling_transmit(), with ESP-IDF
 * v5.4.2's field order and flag values
 * (components/esp_driver_spi/include/driver/spi_master.h). The other calls
 * are left out, so a call the fake does not implement fails to link. */
#ifndef MCP_FAKE_DRIVER_SPI_MASTER_H
#define MCP_FAKE_DRIVER_SPI_MASTER_H

#include <stddef.h>
#include <stdint.h>

#include "driver/spi_common.h"

#ifdef __cplusplus
extern "C" {
#endif

#define SPI_DEVICE_TXBIT_LSBFIRST (1 << 0)
#define SPI_DEVICE_RXBIT_LSBFIRST (1 << 1)
#define SPI_DEVICE_BIT_LSBFIRST (SPI_DEVICE_TXBIT_LSBFIRST | SPI_DEVICE_RXBIT_LSBFIRST)
#define SPI_DEVICE_3WIRE (1 << 2)
#define SPI_DEVICE_POSITIVE_CS (1 << 3)
#define SPI_DEVICE_HALFDUPLEX (1 << 4)
#define SPI_DEVICE_CLK_AS_CS (1 << 5)
#define SPI_DEVICE_NO_DUMMY (1 << 6)
#define SPI_DEVICE_DDRCLK (1 << 7)
#define SPI_DEVICE_NO_RETURN_RESULT (1 << 8)

typedef struct spi_transaction_t spi_transaction_t;
typedef void (*transaction_cb_t)(spi_transaction_t *trans);

typedef struct {
    uint8_t command_bits;
    uint8_t address_bits;
    uint8_t dummy_bits;
    uint8_t mode;
    spi_clock_source_t clock_source;
    uint16_t duty_cycle_pos;
    uint16_t cs_ena_pretrans;
    uint8_t cs_ena_posttrans;
    int clock_speed_hz;
    int input_delay_ns;
    spi_sampling_point_t sample_point;
    int spics_io_num;
    uint32_t flags;
    int queue_size;
    transaction_cb_t pre_cb;
    transaction_cb_t post_cb;
} spi_device_interface_config_t;

#define SPI_TRANS_MODE_DIO (1 << 0)
#define SPI_TRANS_MODE_QIO (1 << 1)
#define SPI_TRANS_USE_RXDATA (1 << 2)
#define SPI_TRANS_USE_TXDATA (1 << 3)
#define SPI_TRANS_MODE_DIOQIO_ADDR (1 << 4)
#define SPI_TRANS_VARIABLE_CMD (1 << 5)
#define SPI_TRANS_VARIABLE_ADDR (1 << 6)
#define SPI_TRANS_VARIABLE_DUMMY (1 << 7)
#define SPI_TRANS_CS_KEEP_ACTIVE (1 << 8)
#define SPI_TRANS_MULTILINE_CMD (1 << 9)
#define SPI_TRANS_MODE_OCT (1 << 10)
#define SPI_TRANS_MULTILINE_ADDR SPI_TRANS_MODE_DIOQIO_ADDR
#define SPI_TRANS_DMA_BUFFER_ALIGN_MANUAL (1 << 11)

struct spi_transaction_t {
    uint32_t flags;
    uint16_t cmd;
    uint64_t addr;
    size_t length;
    size_t rxlength;
    void *user;
    union {
        const void *tx_buffer;
        uint8_t tx_data[4];
    };
    union {
        void *rx_buffer;
        uint8_t rx_data[4];
    };
};

typedef struct spi_device_t *spi_device_handle_t;

esp_err_t spi_bus_add_device(spi_host_device_t host_id, const spi_device_interface_config_t *dev_config,
                             spi_device_handle_t *handle);
esp_err_t spi_device_polling_transmit(spi_device_handle_t handle, spi_transaction_t *trans_desc);

#ifdef __cplusplus
}
#endif

#endif
