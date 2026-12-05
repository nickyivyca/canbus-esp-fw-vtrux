# wican_ota_host: the OTA upload handler on the host

Gen-inhibit spec 9.2 items 4-6, which are `shared/wican` W12, W13 and W14. Owned
by the gen-inhibit tester. Written 2026-11-23 for stage (b) batch 1.

`run_ota_host.py` takes the OTA handler out of vtrux/wican's `config_server.c` as it
is. The handler is the one function that calls `esp_ota_begin()`, and the script
takes with it the file-scope items it needs: the `#define`s, the struct, and since
2026-11-23 (W16's `multipart_start_read()`) the helper functions, enums and typedefs
it uses, each followed through what it uses in turn (`closure()`). A function the
fake's headers declare is the fake's, not taken. The helpers get prototypes, so one
defined after the handler builds. It compiles them on the host against a fake of the
ESP-IDF calls the handler makes, under ASan and UBSan. Then it runs the handler
through a complete upload and through each kind of failed one, and judges each case's
record against the spec's words.

Since 2026-11-23 the fake also poisons the handler's receive buffer (the struct's
`scratch`) past the bytes each receive delivered, so a read of a byte not received
stops the case. Such a crash is named "read past the received bytes", with its frames;
here it is VOID, never a pass. `../wican_upload_host/` (W16) uses the same fake, with
its other bodies and its split receives.

By default it reads the checkout of the tag `firmware/main/idf_component.yml`
pins (`../gen_inhibit_shim/wican_ref.py`); `--wican DIR` reads another. The
handler's text and the ESP-IDF names in it are read only to build the fake. The
cases come from the spec.

| File | What |
|---|---|
| `run_ota_host.py` | Extracts, builds in `scratch/wican-ota-host/<pid>/` (removed afterwards), runs each case in its own process, and judges. See the rows below. Exit 0 pass, 1 fail or VOID, 2 refused. `--json` writes the records and rows. |
| `fake_idf.h` | The ESP-IDF names, types and constants the handler uses. The constants are v5.4.2's own: `OTA_SIZE_UNKNOWN`, `OTA_WITH_SEQUENTIAL_WRITES`, and the `HTTPD_SOCK_ERR_*` returns. |
| `fake_engine.h`, `fake_idf.c` | The fake's behaviour and each case's record. The client is a `curl -F ota_file=@...` multipart body, sent in chunks of at most 1436 bytes. At set body offsets it can inject receive timeouts (a count, or forever), a reset, an invalid socket or a close. A failed `esp_ota_begin`, `_write`, `_end` or `_set_boot_partition` can be injected too. For `../wican_upload_host/`: other bodies (`fake_body_t`: no line break, no `Content-Type`, no blank line, a start longer than the buffer, a body that ends in the start), a receive split at an offset (`INJ_SPLIT`) or limited to a few bytes (`trickle`), and the buffer's poisoning (`fake_set_scratch`). A write of more than the whole image (a negative length) is refused and never copied. The record covers each `esp_ota_begin` size, the sessions begun, ended and still open at return, the timeouts (in a row and in all), the restart timer, the reply, and whether the written image equals the image sent. |
| `ota_cases.c` | The 17 cases. |
| `test_run_ota_host.py` | The harness's own test. See below. |

## The rows

- **W14:** every `esp_ota_begin()` is given `OTA_WITH_SEQUENTIAL_WRITES`.
- **W12:** after any failed exit (12 kinds, the client's and the device's), no
  session is open when the handler returns. The handler may leave one open
  only if it started the restart. A failed `esp_ota_begin` leaves none.
- **W13:** a stall mid-body, or before the first byte, is dropped on exactly
  the 4th timeout in a row. Ending the session is W12's row for the same case.
  These do not drop the upload, which completes byte for byte:
  - 3 timeouts in a row;
  - 3 timeouts four times, with chunks between;
  - 2 timeouts twice, with chunks between.
- **Recorded, not judged:** the W13 row for a stall at the trailing boundary,
  with the timeouts taken and the reply. This follows the gen-inhibit
  reviewer's ruling of 2026-11-23: W13 bounds how long a stalled upload holds
  the server, and a read that gives up sooner keeps that bound.
- **The control:** the complete upload must restart into an image written
  byte for byte. Otherwise the run is VOID.
- **The 5 s:** each timeout's 5 s is the server's, and the bench measures it
  (`tools/bench/ota_failpaths_bench.py`).

## The harness's test

`test_run_ota_host.py` checks that:
- the pinned component passes;
- shared/main tag `2026.11.04`, from before W12-W14, fails all three:
  - W12 on a reset, a close and an invalid socket mid-body;
  - W13 on a stall, which took 21 timeouts;
  - W14 on every case;
- eight planted one-line defects in the pinned handler each fail their own
  requirement and no other. One of them puts the write pointer off the receive
  target (spec 9.2 item 2's kind of defect), which is VOID by the control or by its
  read past the received bytes. Until 2026-11-23 that mutant dropped the loop's
  `buf = scratch;`; since W16 (`2026.11.23.2`) `buf` never moves, so that was
  equivalent there, and it now sets `buf = scratch + 1;`;
- five mutants of the judge each change a verdict;
- the extraction is not misled by braces or by the word `esp_ota_begin` in
  comments, strings, chars or `#define`s;
- a helper defined after the handler, the enum it returns and the helper it calls
  are taken, and the result builds; a function the fake declares, or one nothing
  calls, is not;
- no handler, or two, is refused.

Run against both the pinned tag and `2026.11.23.2` (2026-11-23): PASS each.

## Since the web_ota move (2026-12-04)

The gen-inhibit reviewer's request. The OTA upload left `vtrux/wican`'s
`config_server.c` for `vtrux/web_ota`'s `web_ota.c` (shared/web_ota SPEC N7, which
carries W12, W13, W14 and W16). The function that calls `esp_ota_begin()` is still the
upload's body, `upload_post_body()`. The gate around it (N6, `web_ota_register_gate()`)
is in the handler that calls it, not in it. The multipart start reader's enum is in
`web_ota.h`. So in the moved layout the text read is `web_ota.h`'s file-scope items, its
`#ifdef __cplusplus` blocks taken out, then `web_ota.c` (`source_text()`).

Where the folders come from:
- by default, the pinned checkout: `vtrux/wican` from `wican_ref.py`, and `vtrux/web_ota`
  from `gi_core_pin`'s check of the `"shared/web_ota"` pin, which must be the `web_ota`
  folder beside it. Until `firmware/shared_pins.json` has that entry, the default run is
  refused;
- `--web-ota DIR` names the folder;
- `--wican DIR` alone reads the `web_ota` beside it if it has `web_ota.c`, else that
  folder's `config_server.c`, the layout before the move (the can-fail tag
  `2026.11.04`'s).

From shared/web_ota N15 (the restart gates, `shared/web_ota/restart-gates-code`
`718d2f48`), the upload reads file-scope state: the restart gate (`s_rgate`) and the
pending restart (`s_pending`, `s_pending_image`). So the extraction also takes the
file-scope `static` objects the handler uses, with no braces and one declarator each
(`file_objects()`). It does not take one the fake declares `extern`, such as
`xrestartTimer`. Each case runs in its own process, so each static starts at its initial
value, as on the device after boot: no restart gate registered, the path W12-W14 judge.

Checked from scratch, 2026-12-04: the records (17) and rows (36) of the pin
`2026.12.04.4` (before the move), of `shared/web_ota/fixes` `5cdc6328` (the move and
N11's fixes, since re-made) and of `restart-gates-code` `718d2f48` are equal.

`test_run_ota_host.py` adds: the pinned run reads the moved layout, so its planted
defects are made in `web_ota.c`; a header's `__cplusplus` blocks are taken out, and its
enum is taken for the handler only then; the static objects the handler uses are taken
and build, and an unused one, a prototype or one the fake declares are not; and the
folder rules above, with a stand-in
`gi_core_pin` for the default's refusal and its folder in another checkout.

```
PYTHONDONTWRITEBYTECODE=1 python3.13 -B run_ota_host.py [--wican DIR] [--web-ota DIR] [--json OUT]
PYTHONDONTWRITEBYTECODE=1 python3.13 -B test_run_ota_host.py [--wican DIR] [--web-ota DIR] [--prefix DIR]
```

Run both in `build.slice` on madhouse (`systemd-run --user --scope
--slice=build.slice -q ...`). They need `cc` with ASan and UBSan.
