# shared/wican/

The stock WiCAN code, as one ESP-IDF component, `vtrux/wican`, which a
project takes at a pinned tag (port plan goal 18, `SPEC.md` W1). It came from
gen-inhibit's tree at port step 1a, byte for byte from `gen-inhibit/main`
`0b03841`, and changes only as `SPEC.md` W3 to W10, W12 to W14 and W16 to
W22 say, and as the move into `vtrux/web_ota` says (W2). Stock behaviour here
includes gen-inhibit's changes made before the port: the 403 replies, the
removed sleep state machine, the Bluetooth strip.

Since 2026-12-04 the HTTP server's start, the OTA upload, the reboot
endpoint, Wi-Fi bring-up (`wifi_network`) and the health gate (`ota_health`)
are `vtrux/web_ota`'s (`shared/web_ota/`, W1). This component requires it,
makes its start calls and hands it `config.json`'s Wi-Fi settings; it keeps
stock's pages, `config.json` and its file system, SPIFFS or FAT by the board
(W21).

The spec and `VALIDATION.md` belong to the reviewers: a change is drafted by
the reviewer of the project that needs it and ruled by the user in that
reviewer's session. `VERIFICATION.md` is the tester's, written when there is
code to test.

## Who owns which file (SPEC W11)

The component's files are product code, owned by the implementor of the
project that needs the change. gen-inhibit's implementor moved them in;
writing a file first does not make a project its owner.

| File | What | Owner |
|---|---|---|
| `SPEC.md`, `VALIDATION.md` | the component's spec, W1 to W22, and why each requirement is written as it is | the reviewers, as above |
| `wican.c`, `wican.h` | stock `main.c`'s start-up as `wican_init()` and `wican_start()` (W4), with `vtrux/web_ota`'s start calls where the moved code ran: the health gate first, then (in the config server) the HTTP server, then Wi-Fi, handed `config.json`'s values (`wican_wifi_start()`: the AP's channel, password and stock's `WiCAN_<softap MAC>` SSID, also the host name; APSTA mode, only with `WICAN_FEATURE_STATION` on (W19); the STA's SSID, password and security; auto-disable; power saving; the board's hotspot address and netmask; the STA's address to the config server; each connect attempt waits for the awake bit) (`shared/web_ota` N3, N4); the CAN receive and send tasks, the bus-owner callbacks (W5), the SLCAN command switch (W6), the URI hook (W8); mDNS's firmware entry is the app descriptor's version string as it is (W15) | the implementor of the project that needs the change |
| `config_server.c`/`.h` | stock's pages on `vtrux/web_ota`'s server: configuration, status, the websocket, `config.json` on the board's `storage` partition, mounted as SPIFFS or as FAT by the board and formatted if it does not mount (W21); stock's pages are a `web_ota` hook, listed once for the first start and once for a restart, with the table's count taken from the first list, and the project's URI hook follows them (W8; `shared/web_ota` N5); the upload gate is `web_ota`'s, and this file's asks the bus owner, then calls `can_disable()` on "go ahead" (W5; N6); the flash-write gate calls the bus owner (W5); the two endpoints that write AutoPID's `car_data.json`, `/upload/car_data.json` and `/store_car_data`, only with AutoPID on (W7); the status page's `fw_version` is the app descriptor's version string as it is (W15); `/upload/car_data.json` reads the multipart start within what was received, with `web_ota_multipart_start_read()`, and refuses a malformed one with 400, nothing written (W16); the start-up log carries no password: `config.json` is logged with each `_pass` value left out (`config_server_log_config()`), a file that does not parse is not logged, and the per-field lines name the password fields without their values (W17); the `/ws` handler copies a frame only if it fits the receive buffer's payload; a longer one is dropped before anything is allocated, the drop is logged at most once in 5 s, and the connection is closed (W18). The OTA upload, the reboot endpoint, the restart timer and the server's start moved to `vtrux/web_ota` on 2026-12-04 (W12 to W14 and W16's OTA half there, as `shared/web_ota` N7) | the same |
| `comm_server.c`/`.h` | the TCP/UDP port | the same |
| `slcan.c`/`.h` | SLCAN framing, and the command parser W6 switches | the same |
| `elm327.c`/`.h`, `autopid.c`/`.h`, `mqtt.c`/`.h` | three stock features, each with its switch (W7); ELM327's `ATSP` is refused while the bus is owned (W5) | the same |
| `expression_parser.c`/`.h`, `std_pid.h`, `obd2_standard_pids.h` | AutoPID's parser and PID tables | the same |
| `sleep_mode.c`/`.h` | the battery voltage sampler (the sleep state machine is removed), on the board's supply voltage input, by its channel and ratio (W22) | the same |
| `wc_mdns.c`/`.h` | mDNS | the same |
| `dev_status.c`/`.h`, `wc_timer.c`/`.h`, `wc_uart.c`/`.h` | device status bits, timers, the UART channel | the same |
| `hw_config.c`/`.h` | stock's model numbers and the device id; includes the board's `board.h` | the same |
| `wican_board.h` | private: what the component takes from its board: the core of its tasks (W20), and the LEDs, which do nothing on a board that has none (W22) | the same |
| `types.h`, `ver.h` | shared types and stock's version header | the same |
| `wican_features.h` | refuses a build that left a switch undefined (W6, W7, W19) | the same |
| `homepage.html` | the web UI, embedded in the image | the same |
| `ftp.c`/`.h`, `gvret.c`/`.h`, `realdash.c`/`.h`, `led.c`/`.h`, `homepage_full.html` | files stock does not build; kept, still not built (W1) | the same |
| `CMakeLists.txt`, `idf_component.yml`, `README.md` | the component itself: its sources, its switches as CMake options, finding the project's board (W9) | the same |
| `unit/` | the unit tests: W17's start-up log check, W18's websocket length check, W19's station switch check and W20 to W22's check of what comes from the board, each with its mutants (`unit/README.md`) | the same |
| `pins.json` | the component's list of files that include the board's `board_pins.h` (W10), which `shared/tools` R30 checks: none since W22 | the same |
| `vtrux_checks.json` | the component's build-switch table (`shared/tools` R20) | the tester of the project that needs the change (W11) |

## Taking it into a project

A project takes this component, `vtrux/web_ota`, `vtrux/debug_logs` and
`vtrux/can_port` from git, at a tag of `shared/main` it pins, beside its
board and the backend it registers for port 0 (`vtrux/twai_port` for the
TWAI):

    dependencies:
      vtrux/wican:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/wican
        version: <tag>
      vtrux/web_ota:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/web_ota
        version: <tag>
      vtrux/debug_logs:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/debug_logs
        version: <tag>
      vtrux/can_port:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/can_port
        version: <tag>
      vtrux/twai_port:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/twai_port
        version: <tag>

The project then supplies:

- **Port 0's backend** (W3): the CAN functions this component's files call
  are `vtrux/can_port`'s stock calls on port 0 (its `can.h`), so the
  project sets up a backend and registers it for port 0
  (`can_port_register()`) before `wican_init()`. Until port step 1b the
  project supplied the functions itself.
- **`app_main`** (W4): register the bus-owner callbacks
  (`wican_register_bus_owner()`) and the URI hook (`wican_register_uris()`,
  with the number of handlers the hook adds: the handler table has no spare
  since the move, W8), if it has them, then `wican_init()`, then its own start-up, then
  `wican_start()`. It reads the configured bitrate and CAN mode through the
  config server's getters, `config_server_get_can_rate()` and
  `config_server_get_can_mode()`.
- **Its board** (W9): the component names none. It builds against the one
  component of the build that has `include/board_pins.h`, the project's
  `shared/boards` dependency, and stops the configure if there is not
  exactly one. The board is a WiCAN: its `board.h` has the supply voltage
  input and the per-model values (`shared/boards` B5).
- **Long file names, on a board with FAT** (W21): `CONFIG_FATFS_LFN_HEAP` or
  `CONFIG_FATFS_LFN_STACK` in its `sdkconfig`. ESP-IDF's default has none,
  and `config.json`'s name is a long one. The build stops without it.
- **The switches** it wants off, in its top-level `CMakeLists.txt`, before
  `project()`, as cache variables, e.g. `set(WICAN_SLCAN_COMMANDS OFF CACHE
  BOOL "...")`: `WICAN_SLCAN_COMMANDS` (W6), `WICAN_FEATURE_MQTT`,
  `_ELM327`, `_AUTOPID` and `_REALDASH` (W7), and `WICAN_FEATURE_STATION`
  (W19; off, the access point only, whatever the stored `wifi_mode` says),
  all on by default, as upstream.
  `OTA_HEALTH_FAULT_INJECT`, the rollback rehearsal's fault hook, is
  `vtrux/web_ota`'s since 2026-12-04 (`shared/web_ota` N10), under W7's
  rules: off by default and test-only; a rehearsal build passes it on the
  command line, `idf.py -DOTA_HEALTH_FAULT_INJECT=<mask>`, and a project that
  marks fault builds in the image name reads the same cache variable.

Without callbacks the component behaves as upstream WiCAN: the bus is never
owned and an OTA always proceeds. A project that registers them gives the
refusal bodies too, so its replies are its own (W5).
