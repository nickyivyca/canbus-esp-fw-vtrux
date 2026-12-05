# Shared web server, Wi-Fi and OTA: validation

Why each requirement of `SPEC.md` is worded as it is. Owner: the
reviewers, as the spec.

### N1, N2, N3, N12. One component, a move, the same start-up
- **Basis:** user ruling, 2026-12-04, in the charge-interposer reviewer's
  session: OTA is shared spec and code with the WiCAN where possible, and
  shared code even where not, so every ESP project uses one mechanism, the
  WiCAN jammer included (`shared/wican_test_images` W14). Gen-inhibit owns
  the move: it makes the web server, Wi-Fi bring-up and OTA generic, with
  no change in behaviour. The charge-interposer reviewer listed what the S3
  needs (2026-12-04): one generic piece outside `shared/wican` with no
  protocol code, the core a parameter, erasing as it writes, the upload
  gate a project callback, and the health gate moving with it.
- **Reading** (`shared/main` `0c3f215d`, a read-only survey for the
  gen-inhibit reviewer, 2026-12-04): the moved code is `config_server.c`'s
  server start (`config_server_init`, `HTTPD_DEFAULT_CONFIG` with
  `lru_purge_enable`, a 5120-byte stack and `21 + slots` handlers), the
  upload handler (`upload_post_handler`, `upload_post_body`,
  `multipart_start_read`), `/system_reboot` and the 2 s restart timer,
  `wifi_network.c` and `ota_health.c`. `wifi_network.c` holds no protocol
  code. `config_server.c` mixes the server with the stock pages and the
  `config.json` schema, so the stock pages stay in `vtrux/wican`.
- **Status:** validated.

### N4. The project supplies the Wi-Fi settings
- **Basis:** user, Q23, 2026-12-04, in the gen-inhibit reviewer's session:
  "why do we need to read the settings? either way, we can just create our
  own defaults similar to the wican, and we can set up the oneplus phone to
  connect to either option." The charge-interposer reviewer had asked for
  settings read from NVS. With the project supplying them, the component
  needs no storage. Gen-inhibit keeps `config.json`, because the move must
  not change its behaviour. A project with fixed defaults writes no NVS,
  which keeps `shared/wican_test_images` W10.
- **Reading:** `wifi_network.c` takes every setting from `config.json`
  through `config_server_get_*`, and sets `WIFI_STORAGE_RAM` (line 292).
- **Status:** validated.

### N5. Project pages
- **Basis:** `shared/wican` W8 (user, 2026-10-29), generalised for more
  than one hook, so stock's pages and a project's register the same way.
  The handler count is worked out, because a fixed "21 plus slots" holds
  only for one set of feature switches: gen-inhibit asks for 0 slots and
  fits only because AutoPID off leaves 8 of stock's 21 free (survey,
  2026-12-04).
- **The one order change:** before the move, `/system_reboot` and the two
  CAN-filter pages were registered after the HTTP health report. Reporting
  the bit once every handler is registered changes only when, within
  start-up, the bit is set.
- **Status:** validated.

### N6. The upload gate is the project's
- **Basis:** `shared/wican` W5 (user, 2026-10-29), with the CAN call moved
  to the project's side, as the charge-interposer reviewer asked
  (2026-12-04): its gate adds "charger silent and in Park", and gen-inhibit
  keeps mode 0 only.
- **Reading:** today the handler calls `wican_ota_begin()`, then
  `can_disable()` (`config_server.c:1095`, `:1118`). After a failed exit
  nothing enables CAN again without a bus owner; gen-inhibit's
  `ota_failed()` hands the bus back to its worker.
- **Status:** validated.

### N7, N8. The endpoints
- **Basis:** `shared/wican` W12 to W14 (user, 2026-11-07) and W16 (user,
  2026-11-23), moved unchanged. The first part with no field name checked
  is stock's (`multipart_start_read`), and `shared/bench`'s OTA flasher
  relies on it. `/system_reboot` is kept in release builds (user,
  2026-10-10).
- **Status:** validated.

### N9. The task core is a parameter
- **Basis:** the charge-interposer reviewer, 2026-12-04: on the S3 the
  bridge has a core of its own, and the task watchdog watches the other
  core's idle task (interposer spec 2.3, T = 2 s). Every moved task is
  created today with no affinity (survey, 2026-12-04).
- **Status:** validated.

### N10. The health gate
- **Basis:** `ota_health` as stock and `shared/wican` W7 (user,
  2026-10-29 and 2026-10-30). Project bits are allowed so the interposer
  can require its own; gen-inhibit adds none, so its gate is unchanged.
- **Status:** validated.

### N11. Four fixes, each its own step
- **Basis:** user, 2026-12-04, Q21: fix the failed-start leak as part of
  the move; Q24: "all are fix". Each lands after N13, so the no-change
  proof is not mixed with a change.
- **Reading:**
  1. The leak: ESP-IDF v5.4.2's `esp_ota_begin()` can fail after it has
     made its update record, and the handler replies 500 without
     `esp_ota_abort()` (open since port step 1d, gen-inhibit implementor,
     held for stage (b)'s OTA work). `shared/wican` W12 already ends the
     session on every exit after a successful start.
  2. `esp_ota_get_next_update_partition()` is checked with an `assert`
     (`config_server.c:1290`).
  3. `MAX_FILE_SIZE` is `2000*1024`, and its comment and error text say
     "200KB" (`config_server.c:130-131`, `:1248`).
  4. `config_server_init` logs the whole `config.json` at INFO, passwords
     included (`config_server.c:2487`), before `wican_start()` sets the
     log level to none. Test-only builds keep INFO, so their boot console
     prints the passwords. This was the reason for the WiCAN console rule,
     lifted 2026-12-04 after the factory reset.
- **Status:** validated.

### N13. No change in behaviour
- **Basis:** the user's ruling of 2026-12-04 (no change in behaviour,
  shown by gen-inhibit's existing OTA checks), and Q20 (the port ends for
  gen-inhibit when this move and B27 pass). Code identity carries results
  only on an equal code hash (`shared/tools` R2, R3), so the full suite
  runs.
- **Status:** validated.

### N15. Restart gates
- **Basis:** user ruling, 2026-12-04, on the charge-interposer reviewer's
  draft, asked for by the gen-inhibit reviewer so that the move builds it in
  with the default. The interposer's held stage (b) text (user, 2026-10-19
  and 2026-10-20): the board never restarts while its vehicle port is in
  normal mode, and restarts into a new image only if the charger is silent
  and the gear is Park at that moment. The 2 s between the request and the
  restart is why the callback is asked again at the restart.
- **No change for gen-inhibit:** it registers no callback, so N7 and N8
  behave as before.
- **Status:** validated.
