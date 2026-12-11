/*
 * wjam_board_wican_v3.c -- the WiCAN OBD's build (wjam_board.h). TEST
 * EQUIPMENT, NOT FOR VEHICLE (wican_test_images SPEC W3).
 */
#include "wjam_board.h"

const char wjam_board_key[] = "wican_v3";

/* The OBD has no start-up step of its own. */
esp_err_t wjam_board_start(void)
{
    return ESP_OK;
}
