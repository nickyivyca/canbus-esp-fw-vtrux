# Shared web server, Wi-Fi and OTA: specification

**Status:** drafted 2026-12-04 by the gen-inhibit reviewer, from the user's
rulings of 2026-12-04 in the charge-interposer reviewer's session (OTA is
shared code for every ESP project, the jammer included; gen-inhibit owns
the move, with no change in behaviour) and in the gen-inhibit reviewer's
session (Q21, Q23, Q24, Q25). Per Q25 the user reviews it later; text
outside those rulings goes back to the user. Read by the charge-interposer
reviewer before merge (AGENTS.md "Shared code"). Port plan goal 20: the
reviewer whose project needs a change drafts it.

- **Why** each requirement is written as it is: `VALIDATION.md`, beside
  this file.
- **Test evidence:** `VERIFICATION.md`, the tester's, once there is code.
- **Sources:** `shared/wican/SPEC.md` (W4, W5, W7, W8, W12 to W16, where
  this code comes from), and the ESP shared-code port plan,
  `$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`.

Requirements are numbered N1 to N15. The numbers are stable.

## 1. What the component is

- **N1. One component.** `shared/web_ota/` is one ESP-IDF component,
  `vtrux/web_ota`, in C on ESP-IDF APIs only, which a project takes at a
  pinned tag. It holds:
  - the HTTP server's start and configuration;
  - the OTA upload endpoint (N7);
  - the reboot endpoint and its restart timer (N8);
  - Wi-Fi bring-up, AP only or AP and STA (N4);
  - `ota_health`, the boot health gate that keeps a new image or rolls it
    back (N10).

  It holds no protocol code (ELM327, SLCAN, AutoPID, MQTT, RealDash), no
  CAN call and no board. It builds for the ESP32-C3 and the ESP32-S3.
- **N2. It starts as a move.** Its code starts as the matching code of
  `vtrux/wican` at the `shared/main` commit the move is made from, and
  changes only as N3 to N11 say. `vtrux/wican` then calls it, so that a
  project built on `vtrux/wican` behaves as before (N13).
- **N3. Start-up.** The component's start calls are made at the points of
  `shared/wican` W4 where the moved code ran before: the health gate first,
  before NVS and the network stack; the HTTP server where the config
  server started; Wi-Fi where `wican_start()` brought it up. A project that
  does not use `vtrux/wican` makes the same calls in the same order.

## 2. What the project supplies

- **N4. The project supplies the Wi-Fi settings.** The component reads no
  storage: no NVS, no file system, no file. At start the project hands it
  every Wi-Fi setting:
  - the AP's SSID, password, channel, address and netmask;
  - AP only, or AP and STA;
  - the STA's SSID, password and security;
  - whether the AP turns off while the STA is connected;
  - power saving, and the host name.

  A project may hand it fixed defaults, as stock WiCAN's are. The Wi-Fi
  driver keeps its configuration in RAM (`WIFI_STORAGE_RAM`), as today, so
  the driver writes none of it to NVS. `vtrux/wican` hands it the values of
  `config.json`, as stock reads them today (user, Q23, 2026-12-04).
- **N5. Project pages.** A project registers its HTTP handlers through one
  call per hook, before the server starts. Each registration gives a hook
  and the number of handlers it adds.
  - The server's handler table holds the component's own handlers plus
    every registered count, worked out at start. No fixed count is kept.
  - Each hook is called at the first start and at a restart, with a flag
    saying which, in the order the hooks were registered, after the OTA
    endpoint.
  - The HTTP health bit (N10) is reported once every handler is registered.
  - `vtrux/wican` registers stock's pages this way, and the project's own
    hook (`shared/wican` W8) follows them.
- **N6. The upload gate is the project's.** A project may register one set
  of OTA callbacks before the server starts. Without them an upload always
  proceeds.
  - `ota_begin()`: called before the upload touches flash. "Go ahead" lets
    the upload run. "Refused" gives 403, with the project's body, and "no
    answer" gives 500. Nothing is touched in either case.
  - `ota_failed()`: called on every exit of the upload that does not end in
    the restart into the new image.
  - The component calls no CAN function. Taking a bus down before an
    upload is the project's, in its `ota_begin()`. `vtrux/wican`'s callback
    calls the project's `ota_begin()` first and, on "go ahead", stock's
    `can_disable()`, in today's order.
  - Each callback runs on the HTTP server's task and bounds its own
    waiting. The component adds no timeout.

## 3. The endpoints

- **N7. The OTA upload.** `POST /upload/ota.bin` takes the first part of a
  multipart body, with no form field name checked, as stock does, so that
  `shared/bench`'s OTA flasher loads every image that carries this
  component unchanged. It keeps these rules of `shared/wican`:
  - W12: after `esp_ota_begin()` succeeds, every exit but the restart into
    the new image ends the update session;
  - W13: an upload is dropped after 4 receive timeouts in a row, of the
    server's 5 s each, and the count restarts whenever a chunk arrives;
  - W14: the update starts in sequential-write mode
    (`OTA_WITH_SEQUENTIAL_WRITES`), which erases each block as the write
    reaches it, never the whole slot at once;
  - W16: the multipart start is looked for only within the bytes received,
    and a body without one gets 400, with nothing written.

  A complete upload sets the boot partition, answers 303 to `/`, and
  restarts the chip 2 s later.
- **N8. The reboot endpoint.** `POST /system_reboot` restarts the chip 2 s
  later, through the same timer as N7. It is in every build, release
  builds included.

## 4. Tasks and the health gate

- **N9. The task core is a parameter.** The project names the core for the
  HTTP server, the Wi-Fi connect task and the health task. The default is
  no affinity, as today. On the ESP32-C3 it has no effect. On the ESP32-S3
  a project names the core its time-critical work does not use.
- **N10. The health gate.** `ota_health` moves unchanged:
  - On a boot into an image that is pending verification, it waits up to
    60 s for its required bits. With all of them in, it marks the image
    valid. Without them, it marks it invalid and rolls back.
  - The required bits are the AP's start and the HTTP server's (N5). A
    project may add bits of its own to the required set. Gen-inhibit adds
    none.
  - Reports made before the gate starts are held and counted.
  - `OTA_HEALTH_FAULT_INJECT`, the test-only fault hook a rollback
    rehearsal builds with, moves with it under `shared/wican` W7's rules:
    a CMake option, off by default, a function of its own kept out of
    line, and a refusal row that judges its symbol (`shared/tools` R20).

## 5. Fixes after the move

- **N11. Four fixes, each its own step** (user, Q21 and Q24, 2026-12-04).
  Each lands after N13 has shown that the move changed nothing. Each has a
  test that fails on the moved code and passes on the fix.
  1. A failed `esp_ota_begin()` frees the update record ESP-IDF made for
     it, so a refused start leaks nothing.
  2. With no update partition, the upload answers 500 and writes nothing.
     It does not stop the chip on an `assert`.
  3. The upload's size limit is stated as the code applies it, in its
     comment and in its error reply. Today both say "200KB" for a limit of
     2,000 KiB.
  4. `vtrux/wican`'s start-up log leaves the passwords out of
     `config.json` (`shared/wican` W17).

## 6. Ownership and proof

- **N12. Ownership.** The component's files are product code, owned by the
  implementor of the project that needs the change. Its README records
  this per file.
- **N13. No change in behaviour, shown on gen-inhibit's image.** The move
  is accepted when gen-inhibit's image built on it passes:
  - the same set of URIs and methods at a first start and at a restart as
    before the move;
  - the host tests of W12, W13, W14 and W16;
  - `shared/bench`'s OTA flasher in the bench suite, and spec 12.4's OTA
    rows;
  - B27, the rollback rehearsal on the WiCAN itself.

  The one change allowed is N5's: the HTTP health bit is reported once
  every handler is registered, where before some handlers were registered
  after it. The image's code hash changes, so gen-inhibit's full suite
  runs again (its spec 12.3).
- **N14. Later projects.** What the interposer's ESP32-S3 needs beyond
  this (its stage (b)) is added as new requirements here, drafted by the
  charge-interposer reviewer and read by the gen-inhibit reviewer.
- **N15. Restart gates** (the interposer's stage (b); user, 2026-12-04, in
  the charge-interposer reviewer's session). A project may register one
  restart callback before the server starts. Without it, N7 and N8 restart
  as they say, unchanged.
  - The component calls it with the cause, the new image (N7) or the
    reboot request (N8), twice: when the restart is requested, and again at
    the moment of the restart, 2 s later. It answers "go ahead" or
    "refused", runs on the task that reaches it, and bounds its own
    waiting.
  - Refused when requested: N8 answers 403 with the project's body. N7
    answers 403 with the project's body, ends the update without setting
    the boot partition, and calls `ota_failed()`. Nothing restarts.
  - Refused at the moment of the restart: nothing restarts. With the
    callback registered, N7 sets the boot partition only after "go ahead"
    at that moment, so the running image stays the boot image, and
    `ota_failed()` is called.
