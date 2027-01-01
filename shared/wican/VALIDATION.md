# Shared WiCAN stock code: validation evidence

Why each requirement in `SPEC.md` is written as it is. Test evidence, that
the component meets them, is in `VERIFICATION.md`, when there is code to
test. Each entry has a **Basis**, and a **Status**: *validated*, or *basis
pending*, saying what is missing.

**Where things are.** The port plan is
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`.
gen-inhibit's spec is
`gen-inhibit/SPEC.md` on `gen-inhibit/main` (moved from reverse-it 2026-11-07). The
readings of gen-inhibit's code below are of `gen-inhibit/main` at `0b03841`,
`gen-inhibit/firmware/main/`.

### W1. One component
- **Basis:** port plan goal 18 (user, 2026-10-17): all stock WiCAN code,
  live and dead, goes into `shared/` during the port; the list is the
  plan's "Stock WiCAN code" (Layer 4 of "The split"). One component rather
  than several: user, 2026-10-29, in the gen-inhibit reviewer's session.
  The stock files call each other throughout (the config server calls
  autopid, sleep mode and Wi-Fi; the start-up's CAN tasks feed slcan,
  ELM327 and MQTT), so a split would not be a move. `debug_logs` is already
  an IDF component of its own in gen-inhibit's tree
  (`firmware/components/debug_logs/`), so it stays one.
- **Reading:** `ftp.c`, `gvret.c`, `realdash.c`, `led.c` and
  `homepage_full.html` are not in the build of `main/CMakeLists.txt`;
  RealDash's live code is its boot branch in `main.c`.
- **`debug_logs`'s one changed line** (user, 2026-10-30, in the gen-inhibit
  reviewer's session, from gen-inhibit's port step 1a2): a build with
  AutoPID on, and MQTT and ELM327 with it, failed to link, with every
  undefined reference from `autopid.c` to `debug_logs_get_level` and
  `debug_logs_log` (the gen-inhibit tester's builds, at `c48e05b` and at
  `abf755b`). The cause (the gen-inhibit implementor's reading of the
  build's link line, 2026-10-30): `debug_logs` required `main`, `main`
  takes `vtrux/wican` and `vtrux/debug_logs`, and `vtrux/wican` requires
  `main` privately (W3), so the three are one cycle, which CMake lists
  twice; `app_main` pulls `wican.c`, and so `autopid.c`, from the second
  copy of `vtrux/wican`, after the last copy of `debug_logs`. In stock,
  `autopid.c` was in `main`, so the order did not matter. `debug_logs.c`
  includes nothing of `main`'s, its config header is its own, so the
  requirement was unused and was dropped. The other option was a
  link-order workaround in `vtrux/wican`'s `CMakeLists.txt`, leaving the
  cycle.
- **Status:** validated.

### W2. It starts as a move
- **Basis:** port plan "Stock WiCAN code": stage (a) keeps stock behaviour
  as it is; port plan step 1, each step accepted by the full suite giving
  the baseline's results, which holds only if the moved code is the code
  the baseline ran. gen-inhibit's earlier changes to stock files are part
  of that code. User, 2026-10-29, in the gen-inhibit reviewer's session,
  approving the draft, which named the consequence: the charge interposer
  inherits them when it takes this component in its stage (b).
- **Status:** validated.

### W3. The CAN functions are `can_port`'s
- **Since port step 1b** (user, 2026-10-31, in the gen-inhibit reviewer's
  session): `vtrux/can_port` implements the stock calls on port 0
  (`shared/can_port` C3), with today's behaviour; the project no longer
  supplies them.
- **Until then, the basis was:** user, 2026-10-29, in the gen-inhibit
  reviewer's session.
  Port step 1b replaces `can.c` with `twai_port` and `can_port`; moving it
  at 1a would move it twice and add hooks 1b removes.
- **Reading:** stock files that call `can.c`: `slcan.c`, `elm327.c`,
  `mqtt.c`, `config_server.c` (`can_disable`, `can_get_bitrate`),
  `sleep_mode.c` (`can_disable`).
- **Status:** validated.

### W4. Start-up is two calls
- **Basis:** user, 2026-10-29, in the gen-inhibit reviewer's session: the
  order stays visible in the project's own file. gen-inhibit's spec 3.2
  ("the boot-time configuration stays, and arming comes after it", user,
  2026-10-16) puts `gen_inhibit_init()` after `can_init` and before the
  protocol branches, which is where the split falls.
- **Status:** validated.

### W5. Bus-owner callbacks
- **Basis:** port plan "Stock WiCAN code": gen-inhibit's calls into the
  config server become bus-owner callbacks (`owns_bus`, `ota_begin`,
  `ota_failed`). User, 2026-10-29, in the gen-inhibit reviewer's session,
  approving the draft, which adds `command_refused()` and the project's
  refusal texts.
- **Reading:** gen-inhibit's calls in stock files: `config_server.c`,
  `gen_inhibit_owns_bus()` in the flash-write gate and the Bluetooth
  config writer, `gen_inhibit_ota_begin()` and `gen_inhibit_ota_failed()`
  in the OTA handler; `elm327.c`, `gen_inhibit_owns_bus()` refusing `ATSP`;
  `main.c`, `gen_inhibit_owns_bus()` in the CAN receive task and
  `gen_inhibit_note_refused_slcan()` in the send task. The plan's "five
  calls" in the config server counted differently; the code has the four
  above, besides the two endpoints' handlers, which move out whole (W8).
  The refusal bodies name gen-inhibit's endpoint.
- **Context, a known limit** (the charge-interposer reviewer's read,
  2026-10-29): `owns_bus()` does two jobs, keeping stock code off the bus
  and refusing flash writes. The interposer needs the first always and the
  second only by its own gate, so its stage (b) takes the flash-write
  decision away from `owns_bus()` (the plan's "flash write still
  permitted" callback), defaulting so gen-inhibit is unchanged. Until then
  `owns_bus()` covers both.
- **Status:** validated.

### W6. SLCAN commands are a build switch
- **Basis:** gen-inhibit spec 3.2 (review A3) and section 1 goal 2: a
  non-zero torque command is structurally impossible, which a switch that
  leaves no call compiled keeps and a run-time callback would not. User,
  2026-10-29, in the gen-inhibit reviewer's session, approving the draft.
  The build switches of a shared component are CMake options with the code
  they switch (user, 2026-10-25).
- **Status:** validated.

### W7. Feature switches
- **Basis:** gen-inhibit spec 3.2 and 12.3 item 3 (user, 2026-10-16), the
  four switches, on in the shared code and off in gen-inhibit's build;
  switches located with the code they own (user, 2026-10-25).
- **The fault hook** (user, 2026-10-29, in the gen-inhibit reviewer's
  session, raised by the gen-inhibit implementor): `OTA_HEALTH_FAULT_INJECT`
  gates code in `ota_health.c`, which is now the component's, so under
  `shared/tools` R20 the switch is the component's and its table lists it.
  The other option was gen-inhibit's top-level CMake file setting the
  define for every component; the component's source would still test the
  symbol, so its table would list it either way.
- **The fault hook's symbol** (user, 2026-10-30, in the gen-inhibit
  reviewer's session, from gen-inhibit's port step 1a2): at the release
  log levels of `shared/tools` R28 (none), the switch left nothing in the
  image or the ELF that a refusal row could judge. Its only string was
  the `ESP_LOGW` format, compiled out at none, and the rest was a few
  instructions inside `ota_health_report()`, which exists either way
  (the gen-inhibit implementor's reading of `2026.10.29`, 2026-10-30).
  R20's row judges the image and the ELF, never the flag, so the hook's
  code became a function of its own, out of line, whose symbol is
  present only with the switch on. The other option was to record the
  component's row as not catching the switch at log level none, leaving
  each project its own guard (gen-inhibit's `_flt` image name).
- **The AutoPID upload endpoints** (user, 2026-11-07, in the gen-inhibit
  reviewer's session, for gen-inhibit's stage (b)). Reading of
  `shared/main` `2ab5be6d`, `config_server.c`: `upload_car_data_handler`
  (line 1373) retries a receive timeout forever (1439-1443), the defect
  gen-inhibit spec 9.2 item 3 fixed in the OTA handler, so a client that
  vanishes mid-upload holds the single HTTP task until a power cycle.
  It and `/store_car_data` are registered at the first start (2428,
  2433) outside the AutoPID guard that covers `/autopid_data`,
  `/load_car_config` and `/scan_available_pids`. `car_data.json` is
  read only by `autopid.c` (1467, 1749) and by the read endpoint
  `/load_auto_pid_car_data` (`config_server.c:591`). gen-inhibit builds
  with AutoPID off, so it used neither endpoint. The other option was to
  keep them registered and bound their timeouts as W13 does.
- **Context, a known limit** (the gen-inhibit reviewer's reading,
  2026-10-29, raised by the gen-inhibit tester): under `shared/tools` R20
  the component's switches are classified in its own table, which applies
  in every release build that takes it. The feature switches and
  `WICAN_SLCAN_COMMANDS` are classed there as stock features off, with
  refusal rows, as gen-inhibit's table had them. A project that turns one
  on, such as the charge interposer in its stage (b), needs R20 to give
  that class per project first.
- **Status:** validated.

### W8. Project URIs
- **Basis:** port plan "Stock WiCAN code": the project's endpoints move to
  its own layer through a "project URIs" hook, which also carries the test
  and probe registrations; stage (a) keeps `config_server_restart`
  registering fewer handlers than `config_server_init`. User, 2026-10-29,
  in the gen-inhibit reviewer's session, approving the draft.
- **Reading:** today the restart-test URIs are registered last, after the
  stock list, and the table is sized 21 plus their count. Under W8 they are
  registered at the hook's place, so a restart-test build's order changes;
  the table is sized for them, so no handler is displaced. Flagged to the
  user with the draft.
- **Status:** validated.

### W9. It names no board
- **Basis:** `shared/boards` B2 (user, 2026-10-26): a project names its
  board by its dependency and nowhere else, so a shared component naming
  one would be a second record.
- **Context, a known limit** (the charge-interposer reviewer's read,
  2026-10-29): the component builds for the WiCAN family today, whose
  boards share pin names (`shared/boards` B6). A board of another family,
  such as `x2`, which offers only `led1`, needs W10's pin users moved to
  board calls first, in the interposer's stage (b).
- **Status:** validated.

### W10. Pins
- **Basis:** user, 2026-10-29, in the gen-inhibit reviewer's session:
  listed and checked, as the project's own list is (`shared/boards`
  VALIDATION B6). Listed only was the other option.
- **Reading:** the pin users are `main.c`'s LEDs and Bluetooth-enable
  input; the config server, MQTT and the TCP server take the LED pin as a
  parameter.
- **Status:** validated.

### W11. Ownership
- **Basis:** AGENTS.md "Who owns what" and "Shared code", as
  `shared/boards` B7.
- **Status:** validated.

The readings for W12 to W14 are of `shared/main` `2ab5be6d`,
`shared/wican/config_server.c`, the OTA handler's body
`upload_post_body()`.

### W12. A failed OTA cancels its update
- **Basis:** user, 2026-10-16, in the gen-inhibit reviewer's session: fix
  it, after the port (gen-inhibit's held list), on the gen-inhibit
  implementor's code read of `887c000`/`e3d9437` (`config_server.c`
  1268-1271 there). Wording approved by the user, 2026-11-07, for
  gen-inhibit's stage (b).
- **Reading:** the exit for a receive failure other than a timeout, a
  reset or close in the middle of the body (lines 1255-1258), replies 500
  and returns without `esp_ota_abort()`, so each such upload leaks the
  update session. The other exits after `esp_ota_begin()` abort (1247,
  1307, 1334); a failed `esp_ota_end()` (1340) has already freed it. A
  failed `esp_ota_begin()` (1206) has no session to end.
- **Status:** validated.

### W13. A stalled upload is dropped in about 20 s
- **Basis:** user, 2026-10-16, in the gen-inhibit reviewer's session:
  tighten it, after the port, to about 20 s (gen-inhibit's held list), on
  the gen-inhibit implementor's code read and the gen-inhibit tester's
  observation of 2026-10-16 20:58, about 98 s with no answer from the
  device after a dropped link. Wording approved by the user, 2026-11-07.
- **Reading:** `OTA_RECV_MAX_TIMEOUTS` is 20 (line 124) and the check is
  `++timeouts > OTA_RECV_MAX_TIMEOUTS` (1244), so the 21st timeout in a
  row drops the upload; the server's receive and send timeouts are
  `HTTPD_DEFAULT_CONFIG()`'s 5 s each (2259). With the 408 reply's send,
  that is up to about 110 s in which the single HTTP task, the device's
  recovery channel, answers nothing. The count is reset on every chunk
  received (1261), which W13 keeps.
- **Context:** complete uploads take 13-16 s (gen-inhibit's held list,
  2026-10-16), so 20 s with no byte received is well clear of
  a slow but live upload.
- **Status:** validated.

### W14. The slot is erased as it is written
- **Basis:** user, 2026-10-17, in the gen-inhibit reviewer's session: keep
  the push upload (`curl -F`, gen-inhibit spec 9.2) and change to ESP-IDF's
  sequential-write mode, after the port (gen-inhibit's held list). On the
  gen-inhibit tester's capture of 2026-10-17 00:21: every good upload (9
  of 9) paused about 6 s with the receive window closed, and the failed
  uploads stalled at that pause, though the link was not shown to be the
  cause. Wording approved by the user, 2026-11-07.
- **Reading:** the update starts with
  `esp_ota_begin(update_partition, OTA_SIZE_UNKNOWN, ...)` (line 1206),
  which erases the whole OTA slot before the handler reads the first byte
  of the body.
- **Status:** validated.

### W15. The firmware version shown is the build's commit
- **Basis:** user, 2026-11-21, in the gen-inhibit reviewer's session
  (option 1 of three: the commit, a hand-kept number, or leave it): show
  the commit, with no hand-kept number, in line with the user's ruling of
  2026-10-25 to drop the hand-kept diag revision. Held since 2026-10-17 on
  gen-inhibit's list. Wording approved by the user, 2026-11-21.
- **Reading** (`shared/main` `9ad1f514`): the status page and the mDNS
  record parse the app descriptor's version with
  `sscanf(running_app_info.version, "v%ld.%ld", ...)`
  (`config_server.c:891`, `wican.c:717`). Under shared/tools R4 that
  string is the commit, so the parse fails: the page prints the unset
  numbers as `0.00` (`"%ld.%02ld"`), and mDNS gets the empty
  `firmware_version` (`wican.c:97`, passed to `wc_mdns_init` at `:753`).
  `firmware_version` is 10 bytes, shorter than a full commit.
- **Status:** validated.

### W16. An upload's multipart start is read within what was received
- **Basis:** user, 2026-11-23, in the gen-inhibit reviewer's session: fix
  it in gen-inhibit's stage (b) batch 2 (held since 2026-11-07, when the
  user ruled it could wait because our own clients, `curl -F` and the web
  UI form, send well-formed bodies). Wording approved by the user,
  2026-11-23, and revised the same day on the charge-interposer reviewer's
  read: `httpd_req_recv()` returns whatever the socket holds, so a first
  read can be short of the whole start, and refusing then would turn a good
  upload into a failed one. The handler reads on until the start is found,
  its buffer is full or the body ends (revision approved by the user,
  2026-11-23).
- **Reading** (`shared/main` `8e16cd74`): on the first chunk, both handlers
  find the end of the boundary line with `memchr(boundary_start, '\n', 200)`
  and use the result with no NULL check (`config_server.c:1292` in the OTA
  handler, `:1467` in `/upload/car_data.json`'s), then scan forward for
  `Type:` byte by byte with no bound, then call `memchr(ret, '\n', 200)`
  again unchecked (`:1305`, `:1480`). A body with a malformed start reads
  past the bytes received, and probably panics: a reboot, not stranding
  (reviewer's read of `2ab5be6d`, 2026-11-07).
- **Status:** validated.

### The move into `shared/web_ota` (W1, W2, W4, W5, W7, W8, W12 to W14, W16), 2026-12-04
- **Basis:** user ruling, 2026-12-04, in the charge-interposer reviewer's
  session: the web server, Wi-Fi bring-up and OTA become generic shared
  code, owned by gen-inhibit, with no change in behaviour. The rows here
  say where each part went; `shared/web_ota/VALIDATION.md` holds the
  reasons for the moved rules.
- **Status:** validated.

### W17. The start-up log carries no password
- **Basis:** user, Q24, 2026-12-04, in the gen-inhibit reviewer's session:
  "all are fix", for the four defects the move survey found
  (`shared/web_ota` N11).
- **Reading** (`shared/main` `0c3f215d`): `config_server_init` logs the
  whole `config.json` at INFO, passwords included (`config_server.c:2487`),
  before `wican_start()` sets the log level to none (`wican.c:785`).
  Test-only builds keep INFO, so their boot console prints the passwords.
  This was the reason for the WiCAN console rule, lifted 2026-12-04 after
  the WiCAN's factory reset.
- **Status:** validated.

### W18. A websocket frame longer than the receive buffer is refused
- **Basis:** user, Q42, 2026-12-08, in the gen-inhibit reviewer's session,
  from gen-inhibit's gate review (finding F1).
- **Reading** (tag `2026.12.06`): the `/ws` handler does
  `memcpy(rx_buffer.ucElement, ws_pkt.payload, ws_pkt.len)` with no length
  check (`config_server.c:1028-1029`), into a 65-byte payload (`types.h`).
  The client sets the length. In gen-inhibit's `_man` image a frame over
  about 148 bytes overwrites `device_config`, and one of about 4.6 KB
  reaches `twai_port`'s bit timing and hook pointers. It needs a client
  that holds the hotspot password. The line is stock code.
- **Status:** validated.

### W19. Station mode is a build switch
- **Basis:** user, Q39, 2026-12-08, in the gen-inhibit reviewer's session:
  gen-inhibit's `wifi_mode` stays AP whatever is stored (gen-inhibit spec
  8), from its gate review (finding F6).
- **Reading:** `wican_wifi_start()` sets `sta_enabled` from the stored
  `wifi_mode` (`wican.c:584`), and no project hook reaches it: the
  bus-owner callbacks (W5) carry no Wi-Fi setting, and `device_config` is
  static in `config_server.c` (the gen-inhibit implementor, 2026-12-08).
  With "APStation" and its auto-disable, the hotspot goes away when the
  station joins. A build switch in W7's form keeps every other project's
  behaviour, the interposer's included.
- **Status:** validated.

### W20 to W22. The port to the WiCAN Pro
- **Basis:** user, Q165, 2026-12-29, in the gen-inhibit reviewer's session,
  with `shared/boards` B12 and its values for `wican_pro`.
- **Reading** (`shared/main` `b7b384bb`):
  - W20: the component creates every task with `xTaskCreate()`, which gives
    no core. On a chip with two cores such a task can run on the CAN core;
  - W21: `config_server.c` mounts SPIFFS only
    (`esp_vfs_spiffs_register()`). The Pro's `storage` partition is FAT, so
    the mount would find no partition, and the config file could not be
    opened. The long file names (user, Q175, 2026-12-29): ESP-IDF's default
    is `CONFIG_FATFS_LFN_NONE`, where a name has at most 8 and 3 characters,
    and `config.json` has an extension of 4;
  - W22: `wican.c` drives the WiCAN OBD's LED pins and reads its
    Bluetooth-enable pin, and the Pro has none of them. It takes every
    project name without "usb" or "hv210" for the OBD model, and
    `sleep_mode.c` computes the supply voltage from that.
- **Status:** validated.
