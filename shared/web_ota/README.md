# web_ota/

The shared HTTP server, OTA upload, reboot endpoint, Wi-Fi bring-up and
boot health gate, as one ESP-IDF component, `vtrux/web_ota`, to `SPEC.md`
(N1-N15). It holds no protocol code and no CAN call, names no board and
reads no storage. `vtrux/wican` uses it for the WiCAN; any ESP project may
use it directly.

Its code moved in from `shared/wican` on 2026-12-04, on the gen-inhibit
implementor's topic branch (N2): `wifi_network.c`/`.h` and `ota_health.c`/`.h`
whole, and from `config_server.c` the server's start and configuration, the
OTA upload (`upload_post_handler()`, `upload_post_body()`,
`multipart_start_read()`), the reboot endpoint and the 2 s restart timer,
now `web_ota.c`. The changes are the spec's: N4 (the Wi-Fi settings from
the project), N5 (hooks with counts, the worked-out handler table, the HTTP
health bit after every handler), N6 (the upload gate is the project's, and
the component calls no CAN function), N9 (the core) and N10 (project health
bits). N11's four fixes are later commits of their own, and so is N15's
restart gate.

## Who owns which file (SPEC N12)

| File | What | Owner |
|---|---|---|
| `SPEC.md`, `VALIDATION.md` | the component's spec, N1 to N15, and why each requirement is written as it is | the reviewers: the reviewer whose project needs a change drafts it, the user rules, the other reviewer reads it before merge |
| `README.md` | this file | the reviewers for the ownership rows, the implementors for the rest |
| `web_ota.h`, `web_ota.c` | the server's start, restart and stop (`web_ota_server_start()`, `_restart()`, `_stop()`); the project's hooks, one call per hook with its count, and the handler table as the component's 2 handlers plus every count (N5); the upload gate (`web_ota_register_gate()`, N6); the OTA upload, `POST /upload/ota.bin`, with W12, W13, W14 and W16 (N7); the reboot endpoint, `POST /system_reboot` (N8); the 2 s restart timer both use, `web_ota_restart_later()`, where the restart gate is asked (`web_ota_register_restart_gate()`, N15); the core for the server and the other two tasks, `web_ota_set_core()` (N9); the multipart start reader, exported for a project's own upload (`web_ota_multipart_start_read()`) | the implementor of the project that needs the change |
| `wifi_network.h`, `wifi_network.c` | Wi-Fi bring-up, AP only or AP and STA, from the project's `wifi_network_settings_t` (N4), with the driver's configuration in RAM (`WIFI_STORAGE_RAM`); the AP's start is reported to the health gate | the same |
| `ota_health.h`, `ota_health.c` | the boot health gate: a pending image is marked valid once the AP's and the HTTP server's bits, and any project bits (`ota_health_require()`), are in within 60 s, else rolled back (N10); its fault hook for a rollback rehearsal, `OTA_HEALTH_FAULT_INJECT`, test-only and off by default, with `ota_health_fault_inject_suppress()`, out of line, in the ELF only when the switch is on (shared/wican W7's rules) | the same |
| `CMakeLists.txt`, `idf_component.yml` | the component itself: its sources and requirements, and the fault hook's switch forwarded as a compile definition | the same |
| `unit/` | the unit tests and their mutants (`unit/README.md`) | the same |

The component's build-switch table for `shared/tools` R20, with the fault
hook's refusal row, moved from `shared/wican`'s `vtrux_checks.json`, is the
tester's, as there.

## Taking it into a project

A project on `vtrux/wican` takes this component beside it, at the same
tag, and `vtrux/wican` makes every call below:

    dependencies:
      vtrux/web_ota:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/web_ota
        version: <tag>

A project that uses it directly, before the server starts (N3):

1. `web_ota_set_core()`, if the project names a core (N9).
2. `ota_health_require()`, for any health bits of its own (N10).
3. `ota_health_init()`, first, before NVS and the network stack.
4. `web_ota_register_uris()` for each hook, with the number of handlers it
   adds, `web_ota_register_gate()` if the project gates uploads, and
   `web_ota_register_restart_gate()` if it gates the restarts after an
   upload and on a reboot request (N5, N6, N15).
5. `web_ota_server_start()`.
6. `wifi_network_init()`, with every Wi-Fi setting (N4).

`OTA_HEALTH_FAULT_INJECT` is given on the command line of a rollback
rehearsal's build only, `idf.py -DOTA_HEALTH_FAULT_INJECT=<mask>`; a
project that marks fault builds in the image name reads the same cache
variable.
