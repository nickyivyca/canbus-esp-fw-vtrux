/*
 * wjam_board_wican_pro.c -- the WiCAN Pro's build (wjam_board.h). TEST
 * EQUIPMENT, NOT FOR VEHICLE (wican_test_images SPEC W3).
 *
 * SPEC W12 for the Pro:
 *  - the OBD co-processor held in reset (GPIO41) from boot: here, just
 *    after TXD is driven recessive, through the board layer's offered call;
 *  - the USB 5 V output switch off (GPIO10 low) from boot: the board layer
 *    does it itself, before app_main (shared/boards section 4), so nothing
 *    here;
 *  - the USB switch never set to the S3: board_usb_select() is not called
 *    anywhere in the image, and its pull-down keeps it on the CH342F.
 */
#include "board.h"
#include "wjam_board.h"

const char wjam_board_key[] = "wican_pro";

esp_err_t wjam_board_start(void)
{
    return board_obd_reset(true);
}
