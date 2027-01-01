# Shared WiCAN stock code: specification

**Status:** approved by the user on 2026-10-29, in the gen-inhibit
reviewer's session, and drafted that day by the gen-inhibit reviewer for
gen-inhibit's port step 1a; W7 amended 2026-10-29, for the rollback
rehearsal's fault hook, and 2026-10-30, for its symbol; W1 amended
2026-10-30, for `debug_logs`'s link cycle; W3 amended 2026-10-31, for
port step 1b's `can_port`; W7 amended and W12 to W14 added 2026-11-07,
for gen-inhibit's stage (b): the AutoPID upload endpoints and the OTA
handler's failure paths; W15 added 2026-11-21, for gen-inhibit's stage
(b): the firmware version string; W16 added 2026-11-23, for gen-inhibit's
stage (b): the upload handlers' multipart start; W1, W2, W4, W5, W7, W8,
W12 to W14 and W16 amended and W17 added 2026-12-04, for the move of the
web server, Wi-Fi and OTA into `shared/web_ota` (user, 2026-12-04; that
spec's status line gives the rulings); W2, W10 amended and W20 to W22 added
2026-12-29, for gen-inhibit's port to the WiCAN Pro (user, Q165). As
a shared component's spec this follows port plan goal 20: the reviewer whose
project needs a change drafts it, the user rules in that reviewer's session,
and the other project's reviewer reads it before it merges into
`shared/main`.

- **Why** each requirement is written as it is: `VALIDATION.md`, beside
  this file.
- **Test evidence:** `VERIFICATION.md`, the tester's, when there is code to
  test.
- **Sources:** the ESP shared-code port plan,
  `$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`
  (goal 18, and "Stock WiCAN code" under Layer 4 of "The split"), and
  `shared/boards/SPEC.md`.

Requirements are numbered W1 to W22. The numbers are stable.

- **W1. One component.** `shared/wican/` is one ESP-IDF component,
  `vtrux/wican`, which a project takes at a pinned tag through the
  Component Manager, as it takes its board (`shared/boards` B1). It holds
  the stock WiCAN code, live and dead (goal 18): `config_server`,
  `comm_server`, `slcan`, `elm327`, `mqtt`, `autopid`,
  `expression_parser`, `sleep_mode`, `wc_mdns`, `dev_status`, `wc_timer`, `wc_uart`, `hw_config`, their
  headers and the headers they share, `homepage.html`, `main.c`'s stock
  start-up (W4), and the files stock does not build (`ftp.c`, `gvret.c`,
  `realdash.c`, `led.c`, `homepage_full.html`), still not built.
  `debug_logs` is its own component, `shared/debug_logs/`
  (`vtrux/debug_logs`), unchanged but for one line of its
  `CMakeLists.txt`: it no longer requires `main`, which none of its files
  uses. That line closed a link cycle that left AutoPID's calls into it
  unresolved. The HTTP server's start, the OTA upload, the reboot
  endpoint, Wi-Fi bring-up (`wifi_network`) and the health gate
  (`ota_health`) are `vtrux/web_ota`'s (`shared/web_ota` N1, 2026-12-04):
  this component calls it, and keeps stock's pages, `config.json` and its
  file system.
- **W2. It starts as a move.** The component's files start as the files of
  `gen-inhibit/main` at the commit the move is made from, byte for byte,
  and change only as W3 to W10, W12 to W14 and W16 to W22 say, and as
  the move into `vtrux/web_ota` says (`shared/web_ota` N2). **Stock behaviour** in this spec means
  that code's behaviour, which includes gen-inhibit's changes made before
  the port: the 403 replies, the removed sleep state machine, the
  Bluetooth strip. Any other change is a change to this spec.
- **W3. The CAN functions are `can_port`'s** (port step 1b). The
  component's files call the CAN functions declared in `can.h`, and
  `vtrux/can_port` implements them on port 0 (`shared/can_port` C3). Until
  1b the project supplied them.
- **W4. Start-up is two calls.** The project's `app_main` registers its
  callbacks (W5) and URI hook (W8), then calls `wican_init()`, then its own
  start-up, then `wican_start()`.
  - `wican_init()` does stock start-up up to and including the CAN
    driver's init: device status, OTA health, NVS, netif and the event
    loop, the LEDs, `board_can_init(0)`, the queues, the device id, the
    config server, `slcan_init`, `can_init` at the configured bitrate, and
    the CAN health report.
  - `wican_start()` does the rest, in today's order: the protocol
    branches, Wi-Fi, the TCP server, the version and hardware strings,
    mDNS, the CAN receive and send tasks, sleep mode, the power LED and the
    log level.
  - The project reads the configured bitrate and CAN mode through the
    config server's getters, as today.
  - Both calls make `vtrux/web_ota`'s start calls where the moved code ran
    before (`shared/web_ota` N3), and hand it `config.json`'s Wi-Fi
    settings (N4).
- **W5. Bus-owner callbacks.** A project may register one set of
  callbacks before `wican_init()`. Without them the component behaves as
  upstream WiCAN: the bus is never owned and an OTA always proceeds.
  - `owns_bus()`: while it returns true, the HTTP handlers that write
    flash answer 403 and write nothing; the Bluetooth config writer writes
    nothing; ELM327's `ATSP` is refused; and the CAN receive task does not
    read the bus.
  - `ota_begin()`: called before the OTA handler touches the bus. "Go
    ahead" lets the upload run. "Refused" gives 403, and "no answer" gives
    500, with nothing touched in either case.
  - `ota_failed()`: called on every exit of the OTA handler that does not
    end in the restart into the new image.
  - `command_refused()`: called once for each inbound SLCAN command that
    W6 refuses.
  - The body of each refusal comes from the project, so a project's replies
    are its own.
  - Each callback runs on the task that reaches it (the HTTP server, the
    CAN tasks) and bounds its own waiting; the component adds no timeout.
  - `ota_begin()` and `ota_failed()` reach the upload through
    `vtrux/web_ota`'s gate (`shared/web_ota` N6). This component's gate
    calls the project's `ota_begin()` first and, on "go ahead",
    `can_disable()`, in today's order.
- **W6. SLCAN commands are a build switch.** `WICAN_SLCAN_COMMANDS`, a
  CMake option of the component, on by default, as upstream. Off, no call
  to the SLCAN command parser is compiled, on any channel: each inbound
  buffer that would have reached it is refused, counted through
  `command_refused()`, and logged at most once in 5 s, as today.
  Receive-only monitoring is not affected.
- **W7. Feature switches.** `WICAN_FEATURE_MQTT`, `_ELM327`, `_AUTOPID`
  and `_REALDASH` are CMake options of the component, on by default, with
  `wican_features.h`, under today's rules: off takes the feature's source
  out of the component and its call sites out of the build. A project sets
  them in its top-level `CMakeLists.txt`. The two endpoints that write
  `car_data.json`, which only AutoPID reads, `/upload/car_data.json` and
  `/store_car_data`, are registered only with `WICAN_FEATURE_AUTOPID` on,
  as AutoPID's other guarded endpoints are, and their handlers are
  compiled only then. `OTA_HEALTH_FAULT_INJECT`, the
  fault hook in `ota_health.c` that a rollback rehearsal builds with, was a
  CMake option of this component until 2026-12-04: off by default, and
  test-only. The fault hook's code is a function of its own, kept out of
  line, so the ELF of an image built with the switch on carries its symbol
  at any log level, and a refusal row judges that symbol (`shared/tools`
  R20). It moves with `ota_health` to `vtrux/web_ota`, under these rules
  (`shared/web_ota` N10).
- **W8. Project URIs.** A project may register one URI hook and the number
  of handlers it adds. The hook is called after stock's pages, at the
  first start and at a restart, with a flag saying which. The restart's
  shorter stock list stays (stage (a)). Since 2026-12-04 stock's pages and
  the project's hook register through `vtrux/web_ota` (`shared/web_ota`
  N5), which works out the handler table's size; before, it was stock's
  21 plus the project's number.
- **W9. It names no board.** The component builds against the project's
  one board dependency (`shared/boards` B2, `shared/tools` R21) for
  `board.h`, `board_hw_name()` and pins, and names no board itself.
- **W10. Pins.** The component's files that include `board_pins.h` are
  listed in the component (the start-up file, for the LEDs and the
  Bluetooth-enable input), and `shared/tools` R30 checks the list. A file
  leaves the list when W22 moves it to board calls.
- **W11. Ownership** is recorded per file in the component's `README.md`:
  its files are product code, owned by the implementor of the project that
  needs the change; a check's data, if any, by that project's tester.
- **W12. A failed OTA cancels its update.** Moved with the OTA upload to
  `shared/web_ota` N7 (2026-12-04); kept here as written. After `esp_ota_begin()`
  succeeds, every exit of the OTA handler but the restart into the new
  image ends the update session: with `esp_ota_abort()`, or with
  `esp_ota_end()`, which frees the session whether it passes or fails.
- **W13. A stalled upload is dropped in about 20 s.** Moved to
  `shared/web_ota` N7 (2026-12-04); kept here as written. The OTA handler
  drops an upload after 4 receive timeouts in a row, of the server's 5 s
  each, and the count restarts whenever a chunk arrives. Dropping it is a
  failed exit under W12.
- **W14. The slot is erased as it is written.** Moved to
  `shared/web_ota` N7 (2026-12-04); kept here as written. The update starts in
  ESP-IDF's sequential-write mode (`OTA_WITH_SEQUENTIAL_WRITES`), which
  erases each block as the write reaches it, not with `OTA_SIZE_UNKNOWN`,
  which erases the whole slot before the first byte of the body is read.
- **W15. The firmware version shown is the build's commit.** The status
  page's `fw_version` and the mDNS firmware-version entry (stock TXT key
  `fimrware`, spelt as stock and kept) show the app
  descriptor's version string as it is: the commit that shared/tools R4
  puts there. Nothing is parsed out of it. The stock `v<major>.<minor>`
  parse is removed, so the page no longer shows `0.00`, nor mDNS an empty
  version.
- **W16. An upload's multipart start is read within what was received.**
  Both multipart upload handlers, the OTA upload and
  `/upload/car_data.json`, look for the first boundary line, the part's
  `Content-Type` header and the blank line after it only within the bytes
  received so far. The handler keeps reading into its buffer until it finds
  them, the buffer is full or the body ends, and only then refuses a body
  whose start lacks any of them, with 400; nothing is written. For the OTA
  upload that is a failed exit under W12. From 2026-12-04 the OTA upload's
  half is `shared/web_ota` N7, and this row covers
  `/upload/car_data.json`.
- **W17. The start-up log carries no password.** Where the config server
  logs `config.json` at start-up, it leaves out every password: the AP's,
  the STA's, MQTT's and the battery alert's. A build that keeps INFO
  logging then prints none of them (`shared/web_ota` N11 item 4).
- **W18. A websocket frame longer than the receive buffer is refused**
  (*added 2026-12-08, user, Q42, in the gen-inhibit reviewer's session*).
  The `/ws` handler copies a frame only if it fits the receive buffer's
  payload. A longer frame is dropped, nothing past the buffer is written,
  and the drop is logged at most once in 5 s.
- **W19. Station mode is a build switch** (*added 2026-12-08, user, Q39,
  in the gen-inhibit reviewer's session*). `WICAN_FEATURE_STATION`, a CMake
  option of the component in W7's form, on by default, as upstream. Off,
  the Wi-Fi start brings up the access point only, whatever the stored
  `wifi_mode` says, and the station is never enabled.
- **W20. The tasks run on the network core** (*added 2026-12-29, user,
  Q165*). Every task that this component starts (the CAN receive and send
  tasks, the TCP and UDP server, the websocket, the voltage sampler, and
  those of the features of W7) is pinned to `BOARD_CORE_NET`
  (`shared/boards` B12). On a chip with one core this changes nothing. The
  stock CAN tasks go there too: they stand down while the project owns the
  bus (W5).
- **W21. The settings' filesystem is the board's** (*added 2026-12-29, user,
  Q165*). `config.json` is on the `storage` partition, mounted as the board
  says: SPIFFS on `wican_v3`, FAT on `wican_pro`. A partition that does not
  mount is formatted, as today, and the defaults are written. On a board
  with FAT, the project's build must turn on long file names
  (`CONFIG_FATFS_LFN_HEAP` or `CONFIG_FATFS_LFN_STACK`), and the build stops
  without them (*added 2026-12-29, user, Q175*). Without them, FAT cannot
  hold the name `config.json`, and no setting is saved.
- **W22. LEDs, inputs and the supply voltage come from the board** (*added
  2026-12-29, user, Q165*). The component uses an LED or an input only if the
  board has it. It reads the supply voltage with the board's ADC channel and
  ratio (`shared/boards` B5), not by stock's model number.
