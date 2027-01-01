/*
 * board.h -- the board layer's interface (shared/boards/SPEC.md B5), as
 * wican_pro gives it: MeatPi WiCAN Pro (section 4).
 *
 * Project code asks the board for a port, never for a pin. The pins are in
 * board_pins.h, which project code does not include (B6, shared/tools R30).
 * The per-model values stock code uses at compile time are macros here.
 *
 * Start-up: the board layer drives the USB 5 V output switch's enable
 * (GPIO10) low before app_main, by itself, in every image that links this
 * component (section 4). The project calls nothing for it.
 *
 * Return values: ESP_OK; ESP_ERR_INVALID_ARG for a port the board does not
 * have, a NULL out or a value out of range; ESP_ERR_NOT_SUPPORTED for a
 * port that has no such thing (a TWAI port's SPI controller).
 */
#ifndef BOARD_H
#define BOARD_H

#include <stdbool.h>
#include <stdint.h>
#include "sdkconfig.h"
#include "esp_err.h"
#include "hal/gpio_types.h"
#include "hal/spi_types.h"

#ifdef __cplusplus
extern "C" {
#endif

/* The number of CAN ports, numbered from 0. wican_pro: 1. */
int board_can_ports(void);

/* A CAN port's kind (B5): which driver takes it off the bus. */
typedef enum {
    BOARD_CAN_NONE = 0,     /* a port the board does not have */
    BOARD_CAN_TWAI,         /* the ESP's own TWAI controller */
    BOARD_CAN_SPI,          /* a CAN controller on SPI */
} board_can_kind_t;

/* The port's kind. wican_pro: port 0 is TWAI; any other port is NONE. */
board_can_kind_t board_can_kind(int port);

/* board_can_ports() and board_can_kind() are safe to call from the restart
 * path, with interrupts off and the cache disabled: in IRAM, no locks, no
 * allocation, no logging, constants only (B5). The attribute is on the
 * definitions only: IRAM_ATTR names a fresh section at each use, and a
 * second one on the declaration conflicts. */

/* The ESP's own TWAI controller's pins, for a TWAI port. wican_pro: port 0,
 * TX GPIO2, RX GPIO1. */
typedef struct {
    gpio_num_t tx;
    gpio_num_t rx;
} board_twai_pins_t;

esp_err_t board_twai_pins(int port, board_twai_pins_t *out);

/* The controller, SPI host, pins and crystal, for an SPI CAN port.
 * wican_pro has none. */
typedef enum {
    BOARD_SPI_CAN_MCP2515,
} board_spi_can_controller_t;

typedef struct {
    board_spi_can_controller_t controller;
    spi_host_device_t          host;
    gpio_num_t                 cs;
    gpio_num_t                 sck;
    gpio_num_t                 miso;
    gpio_num_t                 mosi;
    gpio_num_t                 irq;         /* active low */
    uint32_t                   crystal_hz;
} board_spi_can_t;

esp_err_t board_spi_can(int port, board_spi_can_t *out);

/* Sets up the port's standby line as an output and puts the transceiver in
 * standby. Call it once at start-up, before board_can_standby(), and not
 * from the restart path. wican_pro: GPIO38, driven high. */
esp_err_t board_can_init(int port);

/* Puts the port's transceiver into standby (on) or normal operation (off).
 * Safe to call from the restart path, with interrupts off and the cache
 * disabled: in IRAM, no locks, no allocation, no logging, one register
 * write. wican_pro: GPIO38, high is standby. */
esp_err_t board_can_standby(int port, bool on);

/* Offered (B3.3): the OBD co-processor's reset (GPIO41, its NRST). true
 * holds the co-processor in reset (the pin low); false lets it run (the pin
 * high). Sets the pin up as an output on first use. BOARD_HAS_OBD_RESET is 1:
 * a WiCAN with no co-processor has 0, and no board_obd_reset(). */
esp_err_t board_obd_reset(bool hold);
#define BOARD_HAS_OBD_RESET         1

/* Offered (B3.3): the USB switch's select line (ESP_USB_EN, GPIO11): which
 * chip the USB-C connector reaches. The board's pull-down selects the
 * CH342F while nothing drives the line. Sets the pin up as an output on
 * first use. */
typedef enum {
    BOARD_USB_CH342F,       /* UART0 through the CH342F: the line low */
    BOARD_USB_S3,           /* the S3's USB-Serial/JTAG: the line high */
} board_usb_t;

esp_err_t board_usb_select(board_usb_t to);

/* Offered: the supply voltage input. GPIO4, ADC1 channel 3 (hal/adc_types.h's
 * names), through 620 k and 62 k, so the pin has 1/11 of the supply: supply =
 * pin * NUM / DEN. The ratio is from the schematic, not measured. The user of
 * the ADC sets the channel up. */
#define BOARD_SUPPLY_ADC_UNIT       ADC_UNIT_1
#define BOARD_SUPPLY_ADC_CHANNEL    ADC_CHANNEL_3
#define BOARD_SUPPLY_RATIO_NUM      11
#define BOARD_SUPPLY_RATIO_DEN      1

/* 0: the board has none of the WiCAN OBD's three LEDs, so there is no
 * board_led(). Its colour LED is not offered yet (section 4). */
#define BOARD_HAS_WICAN_LEDS        0

/* The hardware name, which a status page shows: "WiCAN Pro". */
const char *board_hw_name(void);

/* The network core and the CAN core (B12): 0 and 1, or both 0 in an image
 * built for one core (CONFIG_FREERTOS_UNICORE). */
#define BOARD_CORE_NET              0
#if CONFIG_FREERTOS_UNICORE
#define BOARD_CORE_CAN              0
#else
#define BOARD_CORE_CAN              1
#endif

/* Per-model values (B5, section 4), which upstream code sets per WiCAN model
 * and uses at compile time. FS_MOUNT_POINT is upstream's name; the others
 * have none upstream. The hotspot's are the WiCAN OBD's, as dotted strings
 * for esp_netif_str_to_ip4(). */
#define FS_MOUNT_POINT              "/fatfs"            /* the storage partition */
#define BOARD_FS_FAT                1                   /* it is FAT, not SPIFFS */
#define BOARD_AP_IP_ADDR            "192.168.80.1"      /* also the gateway */
#define BOARD_AP_NETMASK            "255.255.255.0"

#ifdef __cplusplus
}
#endif

#endif
