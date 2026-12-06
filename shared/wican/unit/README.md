# shared/wican/unit/

The component's unit tests (the implementor's, `../README.md`). Self-checks,
not verification.

| File | What |
|---|---|
| `test_w17_log.py` | W17 (`shared/web_ota` N11 item 4): the config server's start-up log carries no password. Static: no log call in `config_server_init()` or `config_server_load_cfg()` takes a password field or the whole of `config.json` as an argument. Runtime: `config_server_init()`'s lines that log the file, taken out as they are, compiled on the host against ESP-IDF v5.4.2's cJSON and run on a `config.json` with a distinct value in each of stock's six password keys, then on a file that is not JSON: no value in the log, and the file's other values still in it. `--mutants` is its can-fail, 7 edits of a copy of `config_server.c`, each of which must fail. `python3.13 -B shared/wican/unit/test_w17_log.py [--mutants]` from the repo root; its build goes in `scratch/wican-unit-w17/<pid>/`, removed when it ends. |
