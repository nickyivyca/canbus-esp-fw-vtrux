# jammer/ -- dominant pulses on the WiCAN's CAN port

**TEST EQUIPMENT. NOT FOR VEHICLE.** Never flash it to anything that goes on
the truck. Its project name and boot banner say so (wican_test_images SPEC
W3).

The charge-interposer tester's (SPEC W4). It puts short dominant pulses on
the CAN port of the MeatPi WiCAN OBD (`shared/boards` `wican_v3`, ESP32-C3),
so a bench can drive another node on that segment into bus-off: the
interposer spec's bench item "Vehicle-side bus-off" (its section 9).

It never sends a CAN frame. The TWAI driver is not in the image, so the
controller is never started; the image tools check the ELF for it
(`wican_image.json`).

New code (SPEC W13): the X2 jammer's passes do not carry to it. No result
may rest on it until it has passed its own bench checks (below).

## What it takes from x2_test_images

From the same shared tag, unchanged, by path:

- the pulse engine `jam_pulse`
  (`../../x2_test_images/jammer/components/jam_pulse`, SPEC W11), through
  `EXTRA_COMPONENT_DIRS`, as `slcan_spi` takes it;
- the X2 jammer's USB console, `../../x2_test_images/jammer/main/console_usj.c`
  and its header, built from `main/CMakeLists.txt` (the charge-interposer
  reviewer, 2026-12-05). Every line it writes starts `JAMMER `.

A change either needs is made by its owner, the gen-inhibit tester, on a
`shared/x2_test_images/<topic>` branch (SPEC W4).

### jam_pulse on the ESP32-C3 (SPEC W11)

Checked against ESP-IDF v5.4.2 on 2026-12-05:

| Limit | ESP32-S3 | ESP32-C3 | Holds |
|---|---|---|---|
| RMT TX channels | 4 | 2 (`SOC_RMT_TX_CANDIDATES_PER_GROUP`) | yes: the engine opens one |
| symbols per block | 48 | 48 (`SOC_RMT_MEM_WORDS_PER_CHANNEL`) | yes: `mem_block_symbols = 48` |
| loop count | supported, 1023 per batch | supported (`SOC_RMT_SUPPORT_TX_LOOP_COUNT`), 1023 per batch (`RMT_LL_MAX_LOOP_COUNT_PER_BATCH`) | yes: `JAM_LOOPS_MAX` is 1000 |
| 1 MHz resolution | APB 80 MHz / 80 | APB 80 MHz / 80 (`RMT_CLK_SRC_DEFAULT`) | yes |
| loop auto-stop | yes (`SOC_RMT_SUPPORT_TX_LOOP_AUTO_STOP`) | **no** | see below |

The C3 has no loop auto-stop. The driver stops a loop transmission from its
loop-end interrupt instead, and its own comment says that "some rmt symbols
have sneaked out" first (`esp_driver_rmt/src/rmt_tx.c` lines 1000-1006).
So on the C3 a TRAIN chunk can put pulses on the wire after its loop count,
for as long as that interrupt is late. This bears on stop (b), which sizes
chunks not to cross the deadline. It is not a limit `jam_pulse` states, so
no change is asked for now; the bench check of stop (b) alone on
`stop_b_only` measures it from the witness.

## Variants

Build variants are CMake options (shared/tools R20), listed in
`vtrux_build.json`. Each has its own project name, which is the image's
name, its `.bin`'s name and its app descriptor's `project_name`, and which
no X2 image uses. The image tools judge the variant from that name.

| Variant | `WJAM_TEST_STOP` | Project name | Pinnable |
|---|---|---|---|
| `jammer` | `none` | `wican_jammer_NOT_FOR_VEHICLE` | yes, from a tag |
| `stop_a_only` | `a_only` | `wican_jam_a_NOT_FOR_VEHICLE` | never |
| `stop_b_only` | `b_only` | `wican_jam_b_NOT_FOR_VEHICLE` | never |

`stop_a_only` moves stop (b) to the deadline plus 2 s, so only stop (a), the
deadline timer, can end a train at the deadline; `stop_b_only` has no
deadline timer.

## Safety design (SPEC W12)

- **TXD recessive first.** `app_main` drives GPIO0 (the board layer's TWAI
  TX, `board_twai_pins(0)`) high, level first and then output, before
  anything else.
- **Then the standby line, in standby.** `board_can_init(0)` makes GPIO6 an
  output, high (standby). Before that the transceiver's pull-up holds it in
  standby.
- **Then the console, the engine and the line task,** all on core 0: the C3
  has one core.
- **Only then out of standby.** `board_can_standby(0, false)` drives GPIO6
  low, with TXD recessive, so the image boots silent.
- **Pulses only, each command capped at 30 s, two stops at the deadline:**
  `jam_pulse`'s, unchanged (`../../x2_test_images/jammer/README.md`, "Safety
  design").

## The WiCAN's settings survive (SPEC W10)

The image uses the board's partition table (`managed_components/vtrux__wican_v3/partitions.csv`,
byte-identical to stock WiCAN v4.13). It has no file system, no NVS, no
OTA writes and no core dump. `wican_image.json` forbids the symbols that
would mount `storage`, open NVS or write or erase flash, and the image tools
check the ELF for them. Flashing it writes the bootloader, the partition
table, `ota_data_initial.bin` at `otadata` (so `ota_0` boots) and the app
at `ota_0`, and never `nvs` or `storage` (the image tools, SPEC W9).

## Commands (the WiCAN's USB Serial/JTAG port, one per line)

Lines end at LF; CR is dropped; a line over 63 characters is cut. The
commands and replies are `jam_pulse`'s (`TRAIN`, `PULSES`, `STOP`,
`STATUS`), each reply line with the `JAMMER ` prefix, as on the X2 jammer
(`../../x2_test_images/jammer/README.md`, "Commands"). `ID` prints the
banner; any other word gets `JAMMER ERR unknown_command`.

The banner, at boot after 300 ms and on `ID`, four lines:

    JAMMER <project name> -- TEST EQUIPMENT, NOT FOR VEHICLE
    JAMMER build version=<git describe> elf=<the ELF SHA-256, 64 hex> idf=<IDF version>
    JAMMER board=wican_v3/OBD tx=GPIO0(CAN port 0) twai=never_started transceiver=<normal|standby_failed> stops=<a+b|a_only(b at deadline+2000ms)|b_only> reset_reason=<n> uptime_us=<n>
    JAMMER limits w_us=12..50 p_us>=4w..20000 ms<=30000 n<=1000 interval_ms=1..10000

`elf=` is the whole hash (`CONFIG_APP_RETRIEVE_LEN_ELF_SHA=64`), so the
banner names the build (SPEC W8). ESP-IDF's console is off and its log level
is none, so nothing else from the image reaches the port. The C3's ROM
prints its own boot lines on the port before any image runs.

## Files

| File | What |
|---|---|
| `CMakeLists.txt` | the ESP-IDF project: `jam_pulse` by path, the variant option and its project name |
| `vtrux_build.json` | the shared tooling's project data (shared/tools R22, R31): the three variants |
| `wican_image.json` | what the image tools check in a build: the board, each variant's project name and whether it may be pinned, the banner strings, the forbidden symbols (TWAI, NVS, file systems, flash writes), the required symbols and config values |
| `sdkconfig.defaults`, `sdkconfig` | the options, and the full configuration generated from them (regenerate with `idf.py -B build/jammer reconfigure` after deleting `sdkconfig`) |
| `dependencies.lock` | the Component Manager's lock: the board at its tag |
| `main/` | the app; see `main/README.md` |
| `test/` | the host test on fakes and its mutants; see `test/README.md` |
| `bench/` | the bench checks (SPEC W13) and their test; see `bench/README.md` |
| `VERIFICATION.md` | test evidence that a build meets SPEC W12 and W13: the bench checks' results, by build |
| `.gitignore` | the build's own files |

## Building

Through the shared tooling (SPEC W6), from a shell exported for ESP-IDF
v5.4.2 (`local-paths.md`), in `build.slice` on `madhouse-debian`. A dev
build, for the builder's own bench work (SPEC W7):

    PYTHONPATH=<worktrees>/shared-<tag>/shared/tools \
      systemd-run --user --scope --slice=build.slice \
      python3.13 -B -m vtrux_build build <variant>

The image is `build/<variant>/<project name>.bin`. Archiving, pinning and
flashing use the shared image tools in `../../test_image_tools/` (their
`README.md`; image `wican_test_images/jammer`).

## Host test

`make -C test` and `python3.13 -B test/mutate.py`: see `test/README.md`.

## Bench checks before a result rests on it (SPEC W13)

All four PASS on the builds of tag `2026.12.07.2`, each with its can-fail
(run `wjam_1dbd390b`, 2026-12-07; `VERIFICATION.md`). The script is
`bench/wican_jammer_bench.py` (its docstring has
every judge and bound; the gen-inhibit tester reviewed them before the
code, SPEC W4, 2026-12-06). Each is judged from an independent witness on
the WiCAN's CAN segment (the Kvaser), never from what was commanded:

- `jam-boot-silence` on `jammer`: no frame and no error frame from each of
  three boots (one at power-on, two esptool resets) to 5 s after the image
  is shown running;
- `jam-stop` on `stop_a_only` and on `stop_b_only`: the last error frame
  within 0.5 s of the deadline and none after, to deadline + 3 s; the DONE
  line names the variant's stop (on the C3, stop (b)'s overshoot recorded,
  above);
- `jam-cap` on `jammer`: a 60 s command capped at 30 s, the last error frame
  within 0.5 s of 30 s, DONE naming a deadline stop.
