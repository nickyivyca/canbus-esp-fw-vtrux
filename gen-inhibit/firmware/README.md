# `firmware/`

The generator inhibitor's firmware: the upstream MeatPi WiCAN tree, laid out
as upstream lays it out, with the inhibitor in its `main/` component. The
stock WiCAN code itself is not here any more: it is the shared component
`vtrux/wican` (below). This folder is the ESP-IDF build root (`CMakeLists.txt`, `sdkconfig`,
`dependencies.lock`), so bench and dev builds run here,
e.g. `ninja -C gen-inhibit/firmware/build -j 1` from the repo root (AGENTS.md
"Builds during wall-clock tests"). Upstream's own README is the repo root's
`README.md`; the project's file map is `../README.md`.

**ESP-IDF v5.4.2** (spec 15, port step 1d), named exactly in
`main/idf_component.yml` (shared/tools R33). Every build runs in a shell
exported for it, with `IDF_TOOLS_PATH` set to its tools folder before the
export (`local-paths.md`). The bench and dev builds here are `idf.py` /
`ninja` builds, not the tooling's `build` command, so each is preceded, in
the same shell, by `py -3.14 -B gen-inhibit/vtrux_tools.py check-env` from
the repo root (shared/tools R32); a release build runs that check itself.
A configure in a shell exported for another IDF rewrites
`dependencies.lock`'s `idf` version: a release build refuses that (R8),
but a bench or dev build does not, so `git status` after a configure shows
it. The bootloader moves with the IDF version, and OTA cannot replace it,
so a WiCAN moved to v5.4.2 gets its bootloader flashed by USB (spec 15).

**The board is a dependency** (shared/boards SPEC B1 and B2, port step 1a):
`vtrux/wican_v3`, the board component on `shared/main`, taken from git at the
tag `main/idf_component.yml` names, into `managed_components/vtrux__wican_v3/`.
Every build takes it there, dev builds included; never through
`override_path`. It brings the pins (`board_pins.h`), the board calls and the
per-model values (`board.h`, which the stock code's `hw_config.h` includes),
the hardware name, and the partition table, which `sdkconfig` names by its
path in `managed_components/`. Stock WiCAN's `HARDWARE_VER` is gone. Only the
files on the project's R30 list include `board_pins.h` (shared/tools SPEC
R30). Since port step 1c no file in `main/` does: the restart test, which
did, is `vtrux/restart_guard`'s now. The stock start-up, which drives the
LEDs and reads the Bluetooth-enable input by pin, is on the stock
component's own list, its `pins.json`.

**The stock WiCAN code is a dependency too** (shared/wican SPEC W1, spec
3.3, port step 1a): `vtrux/wican`, with `vtrux/debug_logs`, from git at the
`shared/main` tag `main/idf_component.yml` names, beside the board. So is
`vtrux/web_ota`, at the same tag since 2026-12-04 (tag 2026.12.04.5): the
HTTP server, the OTA upload, the reboot endpoint, Wi-Fi bring-up and the
boot health gate moved out of the stock code into it (shared/web_ota N1),
and the stock code makes its calls. So is the CAN port since port step 1b: the stock code's CAN calls are `vtrux/can_port`'s
on port 0 (W3), backed by `vtrux/twai_port`, at the same tag; `can.c`
retired. `main/` holds only gen-inhibit's own code: `app_main` in `main.c`
(the hooks, then `wican_init()`, `gen_inhibit_init()`, `wican_start()`), the
inhibitor, with port 0's setup in `gen_inhibit.c` (spec 3.3), and its hooks
into the stock code (`gi_wican.c`: port 0's registration, the bus-owner
callbacks, the two endpoints, the probe and restart-test registrations), and
`gi_err_isr.c`, a link-time wrap of the TWAI HAL's event read that gives
each interrupt's events and time to trip 6's error-event grouping (spec 7,
from 2026-12-10). Since
port step 1c every software restart takes port 0 off the bus first through
`vtrux/restart_guard`, at the same tag, which sets its own link-time wrap of
`esp_restart_noos()`; the TX-abort probe and the restart test are the test
apps of `vtrux/twai_port` (T13) and `vtrux/restart_guard` (G5), built in by
their switches, `-DTWAI_PORT_TXABORT_PROBE=1` and `-DRESTART_GUARD_TEST=1`
(the latter's image name ends `_rt`). The stock code's switches are set off in the
top-level `CMakeLists.txt`: `WICAN_SLCAN_COMMANDS` and the four feature
switches (spec 3.2). The rollback rehearsal's fault hook,
`OTA_HEALTH_FAULT_INJECT`, is `vtrux/web_ota`'s switch since the move
(shared/web_ota N10, under W7's rules), given on the command line; the top-level file only puts `_flt` in such an image's
name. `main/Kconfig.projbuild` is upstream's and unused; it stays so
`sdkconfig` does not change.

**`dependencies.lock` is committed as LF.** On Windows the Component Manager
writes it with CRLF line endings whenever a reconfigure updates it, so
convert it to LF before committing it (AGENTS.md "Files and folders"). A
reconfigure that changes `sdkconfig` writes it as CRLF too.

**Log levels** (spec 12.3 item 3, shared/tools R28; port step 1a2). The
committed `sdkconfig` has the release levels: ESP-IDF default and maximum
none, bootloader error. Release and bench builds take it as it is, so a
bench `_man` or `_auto` image prints only the ROM's reset banner and panic
output. Test-only builds keep info: with one of the project table's test-only
switches on (`vtrux_checks.json`), the top-level `CMakeLists.txt` builds from
an sdkconfig of its own in the build directory, layered from `sdkconfig` and
then `sdkconfig.log_info`, and made afresh at every configure. Every switch
that file tests is a build option of the project (shared/tools R20). So
`vtrux/twai_port`'s `TWAI_PORT_S3_PROBE` and `TWAI_PORT_FORCE_FALLBACK` are not
tested there: their images, `s3probe` and `forcefb`, take the release levels.
A dev build that wants info layers the same files on the command line, from
this folder:

    idf.py -B build-dev -DSDKCONFIG=build-dev/sdkconfig "-DSDKCONFIG_DEFAULTS=sdkconfig;sdkconfig.log_info" build

Its `build-dev/sdkconfig` is made once; delete it to take a later change to
the committed `sdkconfig`.

**To move a git dependency to another tag, delete `dependencies.lock` and its
`managed_components/` folders first.** With the lock in place, a changed
`version:` in `main/idf_component.yml` can be solved to the commit the lock
already holds, and the reconfigure keeps the old code without a word.
Reconfigure, then check the lock's `version:` for each `vtrux/*`
dependency:
- for a lightweight tag, it must be the tag's commit;
- for an annotated tag, it is the tag object, not the commit. shared/tools
  R17 follows it to the commit. Tag 2026.12.03 is annotated, so its lock
  entries named its tag object; tag 2026.12.06 is lightweight, so its lock
  entries named its commit. The pinned tag 2026.12.08.2 is annotated, so
  its lock entries name its tag object.

Not from upstream:

- `shared_pins.json`: the project's pins of shared code. It is read by:
  - the release launcher `../vtrux_tools.py` and the pinned tooling, for
    the `shared/tools` entry, checked through git (shared/tools R23) since
    the pin moved to 2026.12.02.2;
  - `../tools/bench/gi_core_pin.py`, for the `shared/bench` entry, from
    port step 4 item 1;
  - the harness, for the `shared/twai_port` entry (2026-12-02), which it
    loads `probe_analysis/` from, and for the `shared/boards/wican_v3`,
    `shared/wican` and `shared/diag` entries (2026-12-03), which its pin
    checks on shared checkouts read through the pinned tooling's
    `vtrux_build/pin.py` `check_component` (port step 4 item 6), and for
    the `shared/can_port` entry (batch 2026-12-03, group (b) item 6), since
    the host run and the shim compile shared/can_port from the checkout,
    and for the `shared/web_ota` entry (2026-12-04), which its web_ota host
    tests read.
    The shim's `../test/gen_inhibit_shim/wican_ref.py` checks the
    `shared/wican`, `shared/twai_port` and `shared/diag` entries through
    `gi_core_pin.py` before it gives the checkout's folder. Each of these
    six entries' tag must be the version of its dependency in
    `main/idf_component.yml` (`vtrux/twai_port`, `vtrux/can_port`,
    `vtrux/wican_v3`, `vtrux/wican`, `vtrux/diag`, `vtrux/web_ota`):
    `../vtrux_tools.py` refuses every command while one pair differs.

  Every entry's `commit` and `digest` come from the pinned tooling's `pin
  entry <tag> <component>`, run against the checkout `../shared-<tag>/`.
- `vtrux_build.json`: the project's build data for the release tooling
  (`project`, `shared_components`: the board, `vtrux/wican_v3`; the
  stock code, `vtrux/wican` and `vtrux/debug_logs`; the web server and OTA,
  `vtrux/web_ota`, since 2026-12-04; the CAN port,
  `vtrux/can_port` and `vtrux/twai_port`, since port step 1b; and the
  restart guard, `vtrux/restart_guard`, since port step 1c), and since port
  stage (b) (2026-11-28) its `variants`: the bench images, which
  `../vtrux_tools.py build <variant>` builds in `build/<variant>` (shared/tools
  R31). Each variant names the `-D` options its image was built with before:
  `man` and `man2` none; `rt` `RESTART_GUARD_TEST=1`; `rxq`
  `GI_INSTRUMENT_RXQ=1`; `txabort` `TWAI_PORT_TXABORT_PROBE=1`; `abortwin`
  `GI_INSTRUMENT_ABORTWIN=1`; `errtime` `GI_INSTRUMENT_ERRTIME=1`, a
  measurement image that records each bus-error interrupt's time and error
  code on `GET /gi_errtime`, for trip 6's W (spec 7; Q58, from 2026-12-10);
  `flt` `OTA_HEALTH_FAULT_INJECT=1`; `autoarm`
  `GEN_INHIBIT_AUTOARM=GEN_INHIBIT_INHIBIT`; `autopassive`
  `GEN_INHIBIT_AUTOARM=GEN_INHIBIT_PASSIVE`, a measurement image that boots
  armed in PASSIVE, for the parked truck steps (Q53, from 2026-12-10);
  `errtimeap` `GI_INSTRUMENT_ERRTIME=1` and
  `GEN_INHIBIT_AUTOARM=GEN_INHIBIT_PASSIVE`, the `errtime` image booting
  armed in PASSIVE, so the driver runs from a cold power-on (from
  2026-12-10); `forceinh` `GI_FORCE_INHIBIT=1`, the force-inhibit test
  image (spec 6.5; Q87 to Q91, from 2026-12-13): `POST
  /gen_inhibit_force?on=1|0`, and while it is on, M mode does not release;
  armed by hand; and the stock-feature images
  for the build checks' refusal pairs, `fmqtt`, `felm`, `fmqttelm`,
  `fautopid`, `frealdash`, `fall` and `fslcan`, with their `WICAN_*`
  switches `ON`; `fstation`, `WICAN_FEATURE_STATION=ON`, the ON image for
  the can-fail of shared/wican W19's row (spec 8, from 2026-12-09); and the
  C3 images for the refusal proof of
  `vtrux/twai_port`'s two other test-only switches (spec 12.3, from
  2026-12-04), `s3probe` `TWAI_PORT_S3_PROBE=1` and `forcefb`
  `TWAI_PORT_FORCE_FALLBACK=1`. The release build, `wican_prod`, is not a
  variant.
- `vtrux_checks.json`: the project's data for the shared build checks, the
  tester's.
- `sdkconfig.log_info`: info-level logging, layered over `sdkconfig` for
  test-only and dev builds (above).

`tools/wican-log-viewer/` is upstream's Rust log viewer, not part of the
generator inhibitor and not maintained here. `docs/`, `sch/`,
`vehicle_profiles*`, `.vehicle_profiles/` and `minify.bat` are upstream's too.
