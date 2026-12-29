# shared/

Code shared by the two ESP32 projects in this repo, gen-inhibit and the
charge interposer.

- **Branch.** `shared/main` is the integration branch for shared code.
  Changes arrive from `shared/<component>/<topic>` branches cut from it. The
  reviewer whose project needs a change merges it, after the other project's
  reviewer has read it.
- **How projects use it.** A project takes shared code only as a pinned tag
  cut from `shared/main`. It never merges this branch, and this branch never
  merges a project branch. Tags are dated, `YYYY.MM.DD` (then `.2`, `.3` the
  same day), cut by the reviewer of a project about to pin one, and never
  moved or deleted (`tools/SPEC.md` R25). They are lightweight tags, with no
  message, since the pre-push check scans commits and a tag adds none.
- **No history before the first commit, by design** (user, 2026-10-23). Git
  then refuses a merge between `shared/main` and a project branch, which
  would otherwise apply this branch's changes to the project's tree. The
  first commit copies `shared/` unchanged from `charge-interposer/main` at
  `b9896a03afd0c8245e14a5941021fe6a9e19ae32`. The earlier history of
  `bench/` is on that branch.

| Folder | What |
|---|---|
| `bench/` | The shared bench toolkit (`vtrux_bench`). See `bench/README.md`. |
| `boards/` | The board layer: one ESP-IDF component per board, to `boards/SPEC.md`. See `boards/README.md`. |
| `can_port/` | The CAN port interface both projects use: a backend per port index, and the stock code's CAN calls on port 0, to `can_port/SPEC.md`. See `can_port/README.md`. |
| `diag/` | The diag frames' shared parts: the build-id read, a frame packer from each project's DBC, and the schema convention, to `diag/SPEC.md`. See `diag/README.md`. |
| `debug_logs/` | Stock WiCAN's UDP debug log, as its own ESP-IDF component, used by `wican/`. See `debug_logs/README.md`. |
| `mcp2515_port/` | The driver for an MCP2515 CAN controller on SPI, behind `can_port`, to `mcp2515_port/SPEC.md` (spec approved 2026-12-02). See `mcp2515_port/README.md`. |
| `models/` | Models of what the products work with (the pack, the BMS, the VCM, the generator inverter, the charger), with one common interface and their checks against real data. The modelers'. See `models/MODELS.md`. |
| `restart_guard/` | Takes the CAN ports off the bus at every software restart, through each port's driver and the board's standby, to `restart_guard/SPEC.md`. See `restart_guard/README.md`. |
| `state_copy/` | Gives one task a consistent copy of another task's state, on one core or two, with no lock, to `state_copy/SPEC.md` (spec approved 2026-12-29; no code yet). See `state_copy/README.md`. |
| `test_image_tools/` | The tools that check, archive and flash the shared test images of every board (the X2's and the WiCAN's), board data per board, to `test_image_tools/SPEC.md` (they were `x2_test_images/tools/` until 2026-12-05). See `test_image_tools/README.md`. |
| `tools/` | The shared build tooling (`vtrux_build`): the image library, the release build and its record, to `tools/SPEC.md`. See `tools/README.md`. |
| `twai_port/` | The driver for the chip's built-in CAN controller, behind `can_port`, with the one host fake of the TWAI driver, to `twai_port/SPEC.md`. See `twai_port/README.md`. |
| `x2_test_images/` | Sources of the X2's test-equipment images (the jammer and the SLCANs), tester-owned per image, to `x2_test_images/SPEC.md`. See `x2_test_images/README.md`. |
| `wican_test_images/` | Sources of the WiCAN's test-equipment images (the jammer, to drive the X2 bus-off), tester-owned per image, to `wican_test_images/SPEC.md`. See `wican_test_images/README.md`. |
| `wican/` | The stock WiCAN code, as one ESP-IDF component, to `wican/SPEC.md`. See `wican/README.md`. |
| `web_ota/` | The HTTP server, OTA upload, reboot endpoint, Wi-Fi bring-up and boot health gate, as one ESP-IDF component with no protocol or CAN code, to `web_ota/SPEC.md` (its code moved in from `wican/` on 2026-12-04). See `web_ota/README.md`. |
