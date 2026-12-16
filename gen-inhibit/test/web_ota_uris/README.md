# web_ota_uris/

The image registers the same URIs and methods at a first start and at a
restart as before the web server's move into `vtrux/web_ota`
(`shared/web_ota` SPEC N13's first item; the gen-inhibit reviewer's batch of
2026-12-04). The implementor's self-test, not evidence.

    python3.13 -B gen-inhibit/test/web_ota_uris/run_uris.py [--after-shared DIR] [--after-gi FILE]

| File | What |
|---|---|
| `run_uris.py` | BEFORE is `shared/main` tag 2026.12.04.4, from its checkout `../shared-2026.12.04.4/`, with `gi_wican.c` at gen-inhibit/main `70241c6b`. AFTER is the shared tree the firmware pins (the checkout of `main/idf_component.yml`'s `vtrux/wican` tag), or `--after-shared`, with this worktree's `gi_wican.c`, or `--after-gi`. Each side's registration code is taken out of its sources as it is and run on the host against `shared/web_ota/unit/`'s stub server, which keeps a handler table of the configured size and refuses a handler past it: BEFORE, `config_server_init()`'s server start and registrations, `config_server_restart()` and `config_server_stop()`; AFTER, `web_ota.c` itself with stock's page lists and hooks, the registrations at the end of `config_server_init()`, `config_server_restart()` and `config_server_stop()`; both, `gi_wican.c`'s URI hook and its count. The probes' registrations are stand-ins with as many handlers as the pinned functions register. For the man, txabort and rt images, with stock's features off, it passes when AFTER registers the same set of (URI, method) as BEFORE, plus the URIs the spec added after the move (`SINCE`: POST `/gen_inhibit_hold`, spec 3.3 and 6.7, 2026-12-16), at both starts and refuses none. Its can-fail runs AFTER with BEFORE's `gi_wican.c`, which declared 0 handlers (2 with the restart test) and fitted in stock's spare slots; it must fail. The build goes in `scratch/web-ota-uris/<pid>/`, removed when the run ends. Exit 0 pass, 1 fail, 2 refused. |
