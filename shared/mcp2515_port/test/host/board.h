/* board.h for host builds on the MCP2515 fake: shared/boards B5's calls for
 * an SPI CAN port, with the x2 board's types (shared/boards/x2/include/
 * board.h). mcp_fake_idf.c answers them from mcp_fake_idf_set_board(); its
 * default is the x2's port 1 after the move to SPI2 (shared/boards x2,
 * mcp2515_port M1): an MCP2515 on SPI2 at CS 10, SCK 12, MISO 13, MOSI 11,
 * INT 3, 16 MHz. Port 0 is a TWAI port. */
#ifndef MCP_FAKE_HOST_BOARD_H
#define MCP_FAKE_HOST_BOARD_H

#include <stdbool.h>
#include <stdint.h>

#include "driver/gpio.h"
#include "esp_err.h"
#include "hal/spi_types.h"

typedef enum {
    BOARD_CAN_NONE = 0,
    BOARD_CAN_TWAI,
    BOARD_CAN_SPI,
} board_can_kind_t;

typedef enum {
    BOARD_SPI_CAN_MCP2515,
} board_spi_can_controller_t;

typedef struct {
    board_spi_can_controller_t controller;
    spi_host_device_t host;
    gpio_num_t cs;
    gpio_num_t sck;
    gpio_num_t miso;
    gpio_num_t mosi;
    gpio_num_t irq;
    uint32_t crystal_hz;
} board_spi_can_t;

#ifdef __cplusplus
extern "C" {
#endif
int board_can_ports(void);
board_can_kind_t board_can_kind(int port);
esp_err_t board_spi_can(int port, board_spi_can_t *out);
#ifdef __cplusplus
}
#endif

#endif
