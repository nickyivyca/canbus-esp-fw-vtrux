/*
 * wjam_board.h -- what differs between the jammer's two builds, one per
 * board (wican_test_images SPEC W1). TEST EQUIPMENT, NOT FOR VEHICLE
 * (SPEC W3).
 *
 * Each board's build compiles one file that defines these
 * (main/CMakeLists.txt, by the build's target): wjam_board_wican_v3.c for
 * the WiCAN OBD, wjam_board_wican_pro.c for the WiCAN Pro. The console is
 * the same interface (console_usj.h) on both boards, from a different file:
 * the OBD's USB Serial/JTAG port (the X2 jammer's console_usj.c), the Pro's
 * UART0 through its CH342F (console_uart.c).
 */
#ifndef WJAM_BOARD_H
#define WJAM_BOARD_H

#include "esp_err.h"

/* The board's shared/boards key, as the banner names it. */
extern const char wjam_board_key[];

/* The board's own start-up step, called once, just after TXD is driven
 * recessive and before anything else (SPEC W12). The OBD: none. The Pro:
 * the OBD co-processor held in reset (GPIO41). */
esp_err_t wjam_board_start(void);

#endif
