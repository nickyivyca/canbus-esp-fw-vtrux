/* Host stand-in for shared/boards' board.h: the SPI CAN port the port asks
 * for (B5), which the case sets (stub.h). */
#ifndef MOCK_BOARD_H
#define MOCK_BOARD_H
#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
typedef enum {
    BOARD_CAN_NONE = 0,
    BOARD_CAN_TWAI,
    BOARD_CAN_SPI,
} board_can_kind_t;
typedef enum {
    BOARD_SPI_CAN_MCP2515,
    BOARD_SPI_CAN_OTHER,        /* the stub's own: a controller the port does not drive */
} board_spi_can_controller_t;
typedef struct {
    board_spi_can_controller_t controller;
    spi_host_device_t          host;
    gpio_num_t                 cs;
    gpio_num_t                 sck;
    gpio_num_t                 miso;
    gpio_num_t                 mosi;
    gpio_num_t                 irq;
    uint32_t                   crystal_hz;
} board_spi_can_t;
esp_err_t board_spi_can(int port, board_spi_can_t *out);
#endif
