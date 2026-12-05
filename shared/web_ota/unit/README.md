# shared/web_ota/unit/

The component's unit tests (the implementor's, `../README.md`): `web_ota.c`,
`ota_health.c` and `wifi_network.c`, compiled on the host against a scripted
stub of the ESP-IDF calls they make. `ota_health.c` is built twice, without
and with the fault hook's switch. Self-checks, not verification: the move's
proof is N13's, on gen-inhibit's image, and the upload's W12 to W16 are the
gen-inhibit tester's host tests.

    make -C shared/web_ota/unit run      # from the repo root; `asan` for the sanitiser build

The binaries go to `scratch/web_ota-unit/` at the worktree's root.

| File | What |
|---|---|
| `test_web_ota.c` | N5: the table is the component's 2 handlers plus every count, with no spare (a hook over its count loses the rest); the component's two handlers, then each hook in order, then the HTTP health bit; at a restart the same with the flag set and the same table; a failed start reports nothing; a NULL hook, a fifth hook and any registration after the start refused; a second start call starts nothing. N9: the server's core. N7 and N8: the 2 s auto-reload timer made before the server starts and restarting the chip; the reboot endpoint's reply, then the timer. N6: no gate, an upload runs; "refused" gives 403 with the project's body and touches nothing; any other answer but "go ahead" gives 500; every failed exit after "go ahead" tells `ota_failed()` once, and the complete upload does not; generic bodies without the project's. The upload: a complete one written byte for byte in sequential-write mode (W14), then the boot partition, the timer and 303 to `/`; five failed exits after the start (a reset mid-body, a stall at the start, `esp_ota_end`, `esp_ota_set_boot_partition` and a write failing) each leave no session open (W12) and start no timer; 3 timeouts do not drop it (W13); a start with no blank line gives 400 with nothing written (W16); a failed `esp_ota_begin` with no handle given ends nothing, and one that made its update record first has that record ended (N11 item 1); no update partition gives 500 with nothing written, not an assert (N11 item 2); a body over the limit; the exported multipart reader with timeouts retried. It includes `web_ota.c`, so each case resets its statics. |
| `test_ota_health.c` | N10: the required set is the AP's and the HTTP server's bits, plus a project's (`ota_health_require()`): with them all in, a pending image is marked valid, and without a project bit it is rolled back; no bits, a component bit, a bit past BIT23 and any call after `ota_health_init()` refused, with nothing added; early reports held and replayed; an image already valid left alone. N9: the gate task's core. With `OTA_HEALTH_FAULT_INJECT=2`: the HTTP server's report suppressed, the AP's kept, and `ota_health_fault_inject_suppress()` defined. |
| `test_wifi_network.c` | N4: AP only and AP and STA from the settings: the driver's configuration in RAM, set before the configuration; the AP's SSID, password, channel, auth mode and connection limit; the STA's SSID, password, security threshold, scan and PMF settings; power saving; the host name kept by the component, not the caller's buffer; the AP's address, gateway and netmask; a second init does nothing; a 32-character SSID and a 64-character password fill their fields. N9: the connect task's core, and no task without the STA. The STA's address to the project's callback, and none without one; the AP's start to the health gate. |
| `stub.c`, `stub.h` | the scripted stub: each call returns what the case set and is recorded in order, one line each. It models only a handler table's size limit, the event group's bits, the receive script and the OTA session's open flag. |
| `mock/` | host stand-ins for the ESP-IDF v5.4.2 headers the component includes, with the names, constants and field sizes it uses |
| `Makefile` | the build |
| `mutate.py` | the mutants: each breaks one behaviour of `web_ota.c`, `ota_health.c` or `wifi_network.c` in a copy, and the run passes only if the unmutated build passes and every mutant builds and fails one of the four binaries; a mutant that does not build, or whose text does not occur once, fails the run. `python3.13 -B shared/web_ota/unit/mutate.py [--only N,N...]` from the repo root; its copies go in its own folder under `scratch/web_ota-unit-mutants/`, removed when it ends. |
