/*
 * gen-inhibit's app_main (spec 3.3, shared/wican W4; port step 1a).
 *
 * The stock WiCAN start-up is the shared component vtrux/wican's, as two
 * calls, so the order stays visible here: the hooks, then stock start-up up to
 * the CAN driver's init, then the inhibitor, then the rest of stock start-up.
 *
 * One source for the WiCAN OBD and the WiCAN Pro (spec 2). What differs comes
 * from the board's board.h.
 */
#include "board.h"
#include "esp_err.h"
#include "web_ota.h"
#include "wican.h"
#include "gen_inhibit.h"
#include "gi_wican.h"

void app_main(void)
{
#if BOARD_HAS_OBD_RESET
	/*
	 * SPEC 2 AND 3.2: nothing else on the board may transmit. The WiCAN Pro
	 * has a second OBD chip. It is held in reset from here on, and nothing
	 * releases it: this is the project's only call of board_obd_reset().
	 */
	ESP_ERROR_CHECK(board_obd_reset(true));
#endif

	/*
	 * THE CORES (shared/boards B12): the web server and the health gate on the
	 * network core, before anything starts them (shared/web_ota N9). The
	 * worker takes the CAN core, in gen_inhibit_init(). On a board with one
	 * core both are core 0.
	 */
	web_ota_set_core(BOARD_CORE_NET);

	/* The bus-owner callbacks and the URI hook, before wican_init(). */
	gi_wican_register();

	wican_init();

	/*
	 * SPEC 3.2, "THE BUS SETTINGS ARE FIXED, NOT CONFIGURED" (user,
	 * 2026-12-08, Q39). gen_inhibit_init() stores 500 kbit/s and normal mode
	 * itself, then starts the worker and arms, so arming still comes after
	 * the bus settings are stored. The stored can_datarate and can_mode are
	 * not read: until 2026-12-08 this passed them in, and the config page can
	 * change them in mode 0.
	 */
	gen_inhibit_init();

	wican_start();

	/*
	 * SPEC 7 CONDITION 10 (user, 2026-12-08, Q43): Wi-Fi has started inside
	 * wican_start() (vtrux/web_ota's wifi_network_init(), esp_wifi_start()),
	 * and with it the boot's one radio calibration and its store, if any. The
	 * device goes live only after this, and after the health gate has
	 * settled a new image.
	 */
	gen_inhibit_radio_started();
}
