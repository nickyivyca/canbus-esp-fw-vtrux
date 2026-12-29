/*
 * board_pins.h -- wican_pro's pins (shared/boards/SPEC.md B6 and section 4):
 * MeatPi WiCAN Pro.
 *
 * The CAN and reset names are upstream WiCAN's, from main/hw_config.h's
 * WICAN_PRO block, kept the same so that stock code builds for any WiCAN.
 * The USB names are the schematic's nets (sch/wican_obd_pro_sch_v151.pdf);
 * upstream has none.
 *
 * board.c includes this file, and so may test equipment. A project file may
 * include it only if it is on that project's list of stock files that still
 * use pins (shared/tools SPEC R30). Everything else asks board.h for a port.
 */
#ifndef BOARD_PINS_H
#define BOARD_PINS_H

/* CAN port 0: the S3's TWAI, and its TJA1044's STB (high is standby). */
#define TX_GPIO_NUM                 2
#define RX_GPIO_NUM                 1
#define CAN_STDBY_GPIO_NUM          38

/* Offered: the OBD co-processor's NRST, through R271 (low is reset). */
#define OBD_RESET_PIN               41

/* Offered: the USB switch's select line, ESP_USB_EN. Low, which R85 holds
 * while nothing drives it, is the CH342F; high is the S3's USB. */
#define ESP_USB_EN_GPIO_NUM         11

/* The USB 5 V output switch's enable, USB_5V_OUT_EN, through R268. The
 * board layer drives it low at start-up (section 4). */
#define USB_5V_OUT_EN_GPIO_NUM      10

/* Not here: GPIO4, the supply voltage input, which board.h names as an ADC
 * channel; and GPIO9, POWER_DOWN, which no image drives (section 4). */

#endif
