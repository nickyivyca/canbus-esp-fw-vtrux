# gen-inhibit/

The Vtrux generator inhibitor: firmware for the MeatPi WiCAN OBD (ESP32-C3),
built with ESP-IDF on the WiCAN codebase, on branch `gen-inhibit/main`. This
folder is the project's own (port step 0d, 2026-10-26, AGENTS.md "Project
layout"): its firmware build root `firmware/`, its host-side tools `tools/`,
its tests `test/`, its diag interface `diag/` and the release launcher
`vtrux_tools.py`; and its spec's three documents, `SPEC.md`, `VALIDATION.md`
and `VERIFICATION.md`, moved here from reverse-it on 2026-11-07 (review
tracker C6-C6c).

This file is the project's file map: who owns each file. It belongs to the
gen-inhibit reviewer, who decides ownership when it is unclear and records it
here (`AGENTS.md`, "Who owns what"). Paths are from the repo root. Paths
starting `$REVERSE_IT_DIR` are in reverse-it and not yet moved.

## Reviewer

- The spec: `gen-inhibit/SPEC.md`, and why each requirement is written as it
  is: `gen-inhibit/VALIDATION.md`. Moved 2026-11-07 from
  `$REVERSE_IT_DIR/projects/vtrux/notes/gen-inhibit-wican-spec.md`, which
  now only points here.
- The engine monitor module's spec, `gen-inhibit/engine-monitor/SPEC.md`, and
  why each of its requirements is written as it is,
  `gen-inhibit/engine-monitor/VALIDATION.md` (user, 2026-12-29, Q184, Q186).
  Its diag frames, a published interface: `gen-inhibit/engine-monitor/diag/`,
  the schema doc and the DBC (user, 2026-12-31, Q204).
- Published interfaces, which are spec: the diag schema
  `gen-inhibit/diag/wican_diag_schema.md` and its DBC
  `gen-inhibit/diag/vtrux-wican-diag.dbc` (moved from reverse-it 2026-10-24,
  schema 7). The tester's tools decode through
  `gen-inhibit/tools/bench/gi_diag.py`, which reads the DBC from git at a
  commit, never from a working tree (decode rework, merged 2026-10-25); the
  reverse-it copies stay at schema 7 and are no longer read.
- The review tracker:
  `$REVERSE_IT_DIR/projects/vtrux/notes/gen-inhibit-review-2026-09-22.md`.
- The working log: `$REVERSE_IT_DIR/projects/vtrux/notes/gen-inhibit-wican-firmware.md`.
  **Status: record** (the gen-inhibit reviewer session, 2026-10-10). Closed
  to new material, because the spec cites it as the record of how its early
  results were obtained. **May change:** only dated corrections beside a
  passage found to be wrong, written by the owner (user, 2026-10-30). **New
  material goes to:** `gen-inhibit/VERIFICATION.md` (gen-inhibit tester).
  **Reopening it:** the user's call.
- This file.

## Implementor: product code

- The WiCAN tree, `gen-inhibit/firmware/`, except the tester's
  `vtrux_checks.json` there. `gen-inhibit/firmware/README.md` describes it.
  Since port step 1a the stock WiCAN code is not in it: it is the shared
  component `vtrux/wican` (`shared/wican/` on `shared/main`, owned per file
  in its `README.md`), which this project pins. `firmware/main/` holds
  gen-inhibit's own code, its hooks into the stock code among it
  (`gi_wican.c`/`.h`, spec 3.3). The core is split into layers, one file per
  layer (user, 2026-12-28):
  - `gen_inhibit_core.c`/`.h`: the public functions, which call the layers in
    order; the diag pages, the config and the names.
  - `gi_types.h`: what every layer of the core shares.
  - `gi_signals.c`/`.h`: the truck's signals and their freshness, with the
    extractors.
  - `gi_intercept.c`/`.h`: the `0x051` intercept: our answer, and spec 7's
    trips 2, 6, 7 and 8.
  - `gi_inhibit.c`/`.h`: the inhibit module: the arm gate, trips 1, 3, 4 and
    5, section 6, the hold, force and the key rules.
- The shared part and the modules (`gen-inhibit/SPEC.md` 3.4; user,
  2026-12-31, Q205), also in `firmware/main/`:
  - `gm_module.h`: what a module is to the shared part, and the order of the
    calls. `gm_image.h` and `gm_list.h`: the image's one list of modules.
  - `gen_inhibit.c`: the worker: the CAN port, the requests, the sending and
    updates. `gi_page.c`: the status page. `gm_host.h`: what a module's request
    may use of them; `gm_worker.h`: what these files share.
  - One adapter for each module: `gi_inhibit_module.c`/`.h` and
    `gi_engmon_module.c`/`.h`; and the device side of its requests,
    `gi_inhibit_dev.c` and `gi_engmon_dev.c`/`.h`.
- The inhibit on the ESP32-CAN-X2, `gen-inhibit/firmware_x2/`: a bench image,
  never for the truck, with an ESP-IDF build root of its own. Its
  `vtrux_checks.json` is the tester's.
- The engine monitor module, `gen-inhibit/firmware/main/gi_engmon.c`/`.h`, its
  status page `gi_engmon_page.c`, its requests `gi_engmon_web.c`/`.h` and its
  diag frames `gi_engmon_diag.c`, with the table `gi_engmon_diag_table.c`/`.h`
  generated from its DBC
  (`gen-inhibit/engine-monitor/SPEC.md`), for WiCAN Pro images with the module
  only. Its unit tests are `gen-inhibit/test/engine_monitor/`.
- The diag frame table, generated from `gen-inhibit/diag/vtrux-wican-diag.dbc`
  by shared/diag's generator and committed (shared/diag D3, D4; spec 10):
  `gen-inhibit/firmware/main/gi_diag_table.c`/`.h` for the firmware and
  `gen-inhibit/tools/gi_diag_table.py` for Python. The tester's DBC check
  regenerates both and compares (reviewer, 2026-11-23).
- Unit tests: `gen-inhibit/test/gen_inhibit_sched/`,
  `gen-inhibit/test/gen_inhibit_shim/` (its `wican_ref.py` gives the stock
  code's folder in the pinned `../shared-<tag>/` checkout once
  `tools/bench/gi_core_pin.py` has checked the `shared/wican`,
  `shared/twai_port` and `shared/diag` pins, and `shared/can_port` when
  `gi_core_pin` lists it, from `13d9022b`; with `test_wican_ref.py`, the
  implementor's self-test, not evidence).
- `gen-inhibit/test/web_ota_uris/`: the image's URIs and methods at a
  first start and at a restart, before and after the web server's move into
  `vtrux/web_ota` (`shared/web_ota` N13's first item), with its can-fail.
  The implementor's self-test, not evidence (gen-inhibit reviewer,
  2026-12-05).
- The Python reference in `gen-inhibit/tools/`: `sync.py`, `inhibit.py`,
  `test_core.py`, `vehicle_runner.py`,
  `test_vehicle_runner_root.py` (the implementor's self-test of where
  `vehicle_runner.py` takes canbench from; not evidence), gen-inhibit's
  can-tools pin `can_tools_pin.json` and its tool `can_tools_pin.py`, a
  wrapper over the pinned shared/tools' `vtrux_pins.cantools` (R35; from
  `c830c183`, reached through `bench/gi_core_pin.py`'s shared/tools check),
  which writes the pinned commit's canbench to `scratch/can-tools/<commit>/`;
  so `vehicle_runner.py`'s canbench opens need the pinned `../shared-<tag>/`
  checkout too (AGENTS.md "can-tools"; the pin is the implementor's, reviewer,
  2026-10-30, and stays so now that the tester's Kvaser opener in the bench
  harness also loads canbench from it for `canbench.live.linux_fixes`,
  reviewer, 2026-11-11; the tester asks for a move through me), with
  `test_can_tools_pin.py` (self-test, not evidence), `HANDOFF.md`,
  `requirements.txt`, and the folder's `README.md`, which the tester's rows
  in it are sent to the implementor to change.
- `gen-inhibit/vtrux_tools.py`: **starts the shared build tooling**
  (`shared/tools`, on `shared/main`) at the version this project pins in
  `gen-inhibit/firmware/shared_pins.json`, from its checkout
  `../shared-<tag>/` beside the worktree's root (shared/tools SPEC R23):
  `release` (a release build and its record, that spec's section 3);
  `build` (a dev build of a variant, R31, in `gen-inhibit/firmware/build/<variant>`;
  the variants are `vtrux_build.json`'s, since port stage (b), 2026-11-28);
  `check-env` (the IDF
  environment check, R32, run before each `idf.py` / `ninja` bench or dev
  build); `image` and `digest`. Run from the repo root as
  `py -3.14 -B gen-inhibit/vtrux_tools.py ...`, in a shell exported for
  ESP-IDF v5.4.2 (since port step 1d); `release` and `build` are given
  `--project gen-inhibit/firmware` unless they name one (an abbreviation
  counts). A prod build is a `release` at the pinned version (spec 12.3 item
  3); none is made during the shared-code port. It reads only the pin's tag,
  and if the checkout is missing it refuses and prints the command that
  creates it; every check of the pin is the pinned tooling's own, through
  git (shared/tools R23) since the pin moved to 2026.12.02.2 (2026-12-02). It
  keeps bytecode out of the checkout. Before any command it refuses if any of the five paired pins
  (`shared/twai_port`, `shared/can_port`, `shared/boards/wican_v3`,
  `shared/wican`, `shared/diag`) has a tag that differs from its dependency's version in
  `firmware/main/idf_component.yml`, or either side is missing (since
  2026-12-03, `shared/can_port` from `13d9022b`; before, `shared/twai_port`
  only).
  `tools/prod_build.py` and its tests retired at port step 0 (spec 12.3 item
  3, user, 2026-10-25).
- `gen-inhibit/test_vtrux_tools.py`: the implementor's self-test of
  `vtrux_tools.py`, on a copy of it in a scratch worktree laid out as this
  repo is: no pin, a pin with no tag, a pin anywhere but
  `gen-inhibit/firmware/` (not read), a missing checkout (the refusal names
  the command, with no chmod), and a stand-in checkout whose command line gets the
  arguments and keeps no `__pycache__`; `release` and `build` get
  `--project` with `gen-inhibit/firmware/` unless they name one, and
  nothing is added to the other commands (`check-env`, `image`, `digest`).
  The paired pin cases, for each of the five entries: the pin moved alone,
  the dependency moved alone, no pin and no dependency are each refused
  before the checkout's code runs, on a manifest stand-in with the real
  layout; `RealPairedPins` runs the check on the real files.
  `RealVariants` runs the pinned tooling's own dev build on the real
  `vtrux_build.json`, with `idf.py` and ninja replaced by recorders: the
  variant list is exactly the bench set, each variant reaches `idf.py` with
  its own options and then ninja in `build/<variant>`, and an unlisted name
  is refused, naming the list.
  Its scratch is the run's own folder under `scratch/`, removed at the end.
  Not evidence.
- `gen-inhibit/firmware/vtrux_build.json`, the project's build data for the
  tooling (`project`, `shared_components`, and since port stage (b),
  2026-11-28, `variants`: the bench images for `vtrux_tools.py build`).
- `gen-inhibit/firmware/shared_pins.json`, the project's pins of shared
  tooling, owned per entry (reviewer, 2026-10-25): the `shared/tools` entry
  is the implementor's, and from `687a0764` the harness also reads it, to
  load the X2's pin through `vtrux_pins` (R23 check in `gi_core_pin.py`),
  so a move of it is also a re-test of the harness; the `shared/bench` entry is the tester's, checked
  by `gen-inhibit/tools/bench/gi_core_pin.py` (port step 4 item 1,
  2026-11-25), and so is
  the `shared/models` entry (2026-12-28). The `shared/twai_port` entry (2026-12-02) is the
  implementor's, because it must name the firmware's own `vtrux/twai_port`
  version; the harness reads it to check the checkout it loads
  `probe_analysis/` from (R23). The `shared/boards/wican_v3`, `shared/wican`
  and `shared/diag` entries (2026-12-03) are the implementor's, for the same
  reason; the tester's pin checks read them (port step 4 item 6). The
  `shared/can_port` entry (`13d9022b`, 2026-12-04) is the implementor's too,
  paired with `vtrux/can_port`, because `gi_host_run.sh` and the shim compile
  `shared/can_port` from the checkout. A pin moves only on a batch from the
  reviewer, since moving it is also the decision to re-test (port plan goal
  12).

## Tester: harness and verification

- Verification: `gen-inhibit/VERIFICATION.md`, with its generated hash
  manifest of the SeaDrive files it cites, `gen-inhibit/VERIFICATION-manifest.txt`
  (port plan goal 20 item 2; user, 2026-11-07). Moved 2026-11-07 from
  `$REVERSE_IT_DIR/projects/vtrux/notes/gen-inhibit-test-evidence.md`, which
  now only points here. The engine monitor module has its own:
  `gen-inhibit/engine-monitor/VERIFICATION.md` and
  `gen-inhibit/engine-monitor/VERIFICATION-manifest.txt` (2026-12-30).
  Some of the entries are also measurements that a requirement's validation
  cites as its basis (for example section 13's cross-host build comparison,
  cited by `shared/tools/VALIDATION.md` R2).
- In `gen-inhibit/tools/`: `bench_vehicle.py` (the bus part around the shared
  models, since 2026-12-28), `inhibit_score.py`, which judges how well a run
  inhibited the generator, with `test_inhibit_score.py` and
  `test_inhibit_score_mutants.py`, `live_bench.py`, `gi_vbus.py`,
  `test_gi_vbus.py`, `test_publish_scan.py`, `replay_inhibit.py`,
  `bench_flash_guard.py`, `bench_ota_guard.py` (reviewer, 2026-10-08);
  `test_bench_guards_page.py` with its `_mutants` file, and
  `test_publish_scan_mutants.py`. The OTA flasher and its tests moved to
  shared/bench's `ota.py` and `ota_wire.py` (port step 4 item 2,
  2026-11-27); the chain suite
  `suite_gen_inhibit.py`, `suite_gen_inhibit.settings.example.json`,
  `suite_judges.py`, `bench_compare.py` and their `test_suite_*` and
  `test_bench_compare*` files (reviewer, 2026-10-23); the evidence doc's
  move checker `verification_move.py` with `verification_move_subs.json`,
  and the manifest tool `verification_manifest.py`, with their `test_` and
  `_mutants` files (reviewer, 2026-11-07); the X2's pinned images,
  `x2_pin.json`, with `test_x2_pin.py`: a tool of the harness, not product
  code (user ruling 2026-11-10; reviewer, 2026-11-10). Since `687a0764` the
  pin is in shared/tools R36's form and the pinned shared/tools'
  `vtrux_pins.images` reads it, through `bench/gi_core_pin.py`'s
  `use_tools()`; `x2_pin.py` and `test_x2_pin_mutants.py` are removed.
- `gen-inhibit/tools/bench/`: the bench harnesses, judges, runners and bench
  scripts with their tests and mutant runners, moved in from reverse-it by
  `ad0cab3` (port plan goal 20; reviewer, 2026-10-22). This includes the X2
  flash custody check, `x2_flash_custody.py`, with
  `test_x2_flash_custody.py` and `test_x2_flash_custody_mutants.py`.
  It also holds port stage (b)'s code-hash check,
  `variant_codehash_check.py`, with `test_variant_codehash_check.py`
  (reviewer, 2026-11-28).
- `gen-inhibit/tools/engine_sim/`: the shared models of the VCM, the inverter and
  the engine in real time, on two virtual segments with a bridge between them,
  the user's old smog script (user, 2026-12-28, Q141); and on virtual time, with
  the engine monitor module's real code (`gen-inhibit/engine-monitor/SPEC.md`
  M9.1, M9.2).
- `gen-inhibit/tools/x2_jammer/`: the X2 error-frame jammer, test equipment
  and never product code (since 2026-10-08; moved in by `ad0cab3`).
- The host suite `gen-inhibit/test/gen_inhibit_host/` (runner, scenarios,
  golden traces; `core_diff.py` with its `core_diff*` C files and
  `core_state.h`, which compare the inhibit core with the last commit that
  changed its behaviour on purpose, 2026-12-28; `first_trip_check.py`, the core
  half of the spec 12.4 row "the first trip's reason") and the build checks
  `gen-inhibit/test/build_checks/` (user, 2026-10-07; with
  `test_core_rows.py`, 2026-12-29).
- `gen-inhibit/firmware/vtrux_checks.json`: gen-inhibit's data for the shared
  build checks (`shared/tools/vtrux_checks/`), owned by the tester. Its keys:
  `release_profile`, the options for shared/tools R18, each value citing its
  spec line; `build_switches`, the switch table for shared/tools R20, also
  read by `gen-inhibit/test/build_checks/build_switches.py` and
  `build_output.py`; `stock_files_using_pins`, the project's list for
  shared/tools R30; and `inert_triggers`,
  the triggers the spec 12.4 inert row's bench rigs send (reviewer,
  2026-10-24). The implementor's `vtrux_build.json` holds only `project`,
  `shared_components` and `variants`. The board's data is the board component's own
  (`shared/boards` B4), which `gen-inhibit/test/build_checks/test_board_data.py`
  checks against the spec; the stock code's switch table is `vtrux/wican`'s
  own (shared/tools R20).
- `gen-inhibit/test/gen_inhibit_spec_shim/`: the spec 12.4 requirement tests
  on the mock-HAL shim. They build against the implementor's
  `gen-inhibit/test/gen_inhibit_shim/` fakes and add their own fault
  behaviour on top, never by editing those fakes (reviewer, 2026-10-20: a
  test that judges product code is not written by the implementor).
- `gen-inhibit/test/wican_ota_host/`, `gen-inhibit/test/wican_status_host/`
  and `gen-inhibit/test/wican_upload_host/`: host tests of the OTA upload
  handler (W12-W14), the status page handler (W15) and both multipart
  upload handlers' start (W16), each compiled against a fake ESP-IDF;
  tester-owned (reviewer, 2026-11-23). Since the web server's move
  (2026-12-04, tag 2026.12.04.5), the OTA upload and the multipart start
  reader are compiled from the pinned `vtrux/web_ota`'s `web_ota.c` and
  `web_ota.h`. The status page and car_data.json handlers are still
  compiled from the pinned `vtrux/wican`'s `config_server.c`.
- `gen-inhibit/test/diag_host/`: what every host build of the core needs
  since it packs through shared/diag (the pinned packer and the generated
  table), the packer wrapper that takes the misfit report spec 12.3 item 2
  reads, and spec 10's width-check can-fail; tester-owned (reviewer,
  2026-11-23).
- In reverse-it, `$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/`:
  what stays out of git, as `gen-inhibit/tools/bench/README.md` lists it (run
  folders and fixtures, the jammer's builds and their `manifest.json`, the X2
  flash dumps in `board-backups/`, which never enter git, one-off checks and
  corpus investigations), and that folder's index `README.md` (reviewer,
  2026-10-10).

## Modeler: models

The modeler owns the models of what gen-inhibit works with but does not
contain, such as the GENE MCU, the VCM and the engine (AGENTS.md, "Who owns
what"). Models are shared code in `shared/models/` on `shared/main`, and
gen-inhibit takes them as a pinned tag, the `shared/models` entry of
`gen-inhibit/firmware/shared_pins.json`. The entry is the tester's, and
`gen-inhibit/tools/bench/gi_core_pin.py`'s `use_models()` checks it and loads
the models.

The modeler's worktree is `gen-inhibit-modeler/`, on
`gen-inhibit/modeler/<topic>`. It commits models on `shared/models/<topic>`
in `gen-inhibit-modeler-models/`. The gen-inhibit reviewer merges those
branches into `shared/main`.

## Upstream

`gen-inhibit/firmware/tools/wican-log-viewer/`, `docs/`, `sch/`,
`vehicle_profiles*`, `.vehicle_profiles/` and `minify.bat` in
`gen-inhibit/firmware/` are upstream WiCAN's. At the repo root, `README.md`
and `LICENSE` are upstream's and stay there, where GitHub reads them
(reviewer, 2026-10-26). Upstream's `.github/` (its CODEOWNERS, funding file
and workflows, which targeted no path left on this branch) is removed
(user, 2026-11-11, AGENTS.md "Project layout"). The root holds only the
files that list names, beside this folder.

## Shared code

`shared/bench/` (the chain-runner core, package `vtrux_bench`) was written by
the charge-interposer tester. The gen-inhibit tester owns gen-inhibit's suite
definition, judges and flash kinds on top of it. It takes the core from a
read-only sibling checkout, `../shared-<tag>/`, at a pinned tag, checked
against a committed pin file (port plan goal 20 item 8, user, 2026-10-23);
until it moves to that, it installs the core at a pinned commit.
**One exception:** `shared/bench/tests/layout_hash_crosscheck.py`
is owned by the gen-inhibit tester (both reviewers, 2026-10-22). It is that
tester's independent `layout_hash`, worth something only while it stays
independent of `decode.py`'s author, so only the gen-inhibit tester changes its
code; the charge-interposer tester may commit those changes on the shared
branch. This paragraph stays here until `shared/bench/README.md` records the
change rule.

## Cross-project dependency

gen-inhibit's custody check, `gen-inhibit/tools/bench/x2_flash_custody.py` and
its test `test_x2_flash_custody.py`, imports the charge-interposer tester's
`charge-interposer/build_lookup.py` through `INTERPOSER_CODE` and uses exactly
two names from it: `elf_sha256_of_bin` (a `.bin` path in, the ELF SHA-256 hex
string out) and the `APP_DESC_MAGIC` constant. It confirms the X2's interposer
image by ELF hash after the jammer is restored, and reads gen-inhibit's own
jammer manifest,
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/x2_jammer/builds/manifest.json`,
not the interposer's. A change to either name goes to the gen-inhibit reviewer
before it lands (reviewer, 2026-10-08).
