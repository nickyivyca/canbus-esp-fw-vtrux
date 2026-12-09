/*
 * gen-inhibit's app_main (spec 3.3, shared/wican W4; port step 1a).
 *
 * The stock WiCAN start-up is the shared component vtrux/wican's, as two
 * calls, so the order stays visible here: the hooks, then stock start-up up to
 * the CAN driver's init, then the inhibitor, then the rest of stock start-up.
 */
#include "wican.h"
#include "gen_inhibit.h"
#include "gi_wican.h"

void app_main(void)
{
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
