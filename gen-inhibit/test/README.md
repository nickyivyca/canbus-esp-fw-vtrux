# gen-inhibit/test/

gen-inhibit's tests that compile and run C on the host, and the build checks.
Each folder has its own `README.md` with what it tests and how to run it. The
owners are as the project's file map, `../README.md`, gives them.

| Folder | What | Owner |
|---|---|---|
| `gen_inhibit_sched/` | unit tests of the transmit scheduler (spec 5.2 item 10's catalogue, its emulation half) | implementor |
| `gen_inhibit_shim/` | unit tests of the shim against a fake TWAI driver; its `wican_ref.py` gives the stock code's folder in the pinned `../shared-<tag>/` checkout, after `gi_core_pin` checks the pins | implementor |
| `engine_monitor/` | unit tests of the engine monitor module, `main/gi_engmon.c` and `main/gi_engmon_page.c` (`../engine-monitor/SPEC.md` M2 to M7, M8.2), with their mutants; its hook, bus and requests are tested in `gen_inhibit_shim/` | implementor |
| `gen_inhibit_host/` | the host suite: the core (`main/gen_inhibit_core.c` and its layers' files) run on a PC, with its scenarios and golden traces | tester |
| `gen_inhibit_spec_shim/` | the spec 12.4 requirement tests on the mock-HAL shim, built against `gen_inhibit_shim/`'s fakes | tester |
| `build_checks/` | the build-output checks, run on the image that will be flashed (spec 12.3 item 3, 12.4 row 22) | tester |
| `wican_ota_host/` | the OTA upload handler on the host, compiled from the pinned `vtrux/web_ota`'s `web_ota.c` and `web_ota.h` (until the web_ota move, 2026-12-04, `vtrux/wican`'s `config_server.c`) against a fake ESP-IDF (W12-W14) | tester |
| `wican_upload_host/` | the two multipart upload handlers on the host, the OTA upload from `web_ota.c` and car_data.json from `config_server.c`, with `wican_ota_host/`'s extraction and fake (W16, and W12 for the OTA's refusal) | tester |
| `diag_host/` | what every host build of the core needs since it packs through shared/diag (the generated table, the pinned packer), the packer's misfit report taken at the packer (spec 12.3 item 2), and spec 10's width-check can-fail | tester |
| `wican_status_host/` | `shared/wican`'s status page handler on the host, the same way (W15's page half) | tester |
| `web_ota_uris/` | the image's URIs and methods at a first start and at a restart, before and after the web server's move into `vtrux/web_ota` (`shared/web_ota` N13's first item), with its can-fail | implementor (self-test) |
