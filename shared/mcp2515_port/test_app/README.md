# shared/mcp2515_port/test_app/

The MCP2515's conformance measurement on the board (`../SPEC.md` M14), the
testers': a standalone ESP-IDF image for the X2 (ESP32-S3) that runs the
conformance sequence on its real chip over `spi_master`, with no port or
project code. It judges the chip against its datasheet, so the same image
serves before and after the port's adoption.

It is the charge-interposer's `c12_bench` (`fw_harness/c12_bench`,
`charge-interposer/main` `843558ae`) moved to C, with its console protocol
unchanged, so the interposer's host driver
(`charge-interposer/bench_drivers/bench_c12.py`) can drive it. It builds
(ESP-IDF v5.4.2, 2026-12-02); it has not run on the board yet. The sequence is
the interposer's `conformance.cpp`, step for step, with the same keys and
line format, so a transcript diffs against the interposer's earlier silicon
records. `../test/test_conformance.c` runs the same sequence on the host
fake; that transcript is the one the board's is diffed against.

## Files

| File | What |
|---|---|
| `main/conformance.h`, `main/conformance.c` | the sequence, C1 to C16, and its recorder; run on any subject that gives the target calls |
| `main/mcp2515_regs.h` | the instructions, registers and bits the sequence uses, from the datasheet, apart from the host fake's |
| `main/test_app_main.c` | the board's target (CS as a GPIO, 1 MHz SPI, the esp_timer clock, the wire and the injector by request to the host) and the console protocol: `HELLO?`, `RUN <C1..C16\|all>`, and the board's `@REQ` lines |
| `main/CMakeLists.txt`, `CMakeLists.txt`, `sdkconfig.defaults` | the project: esp32s3, 8 MB flash, console on USB Serial/JTAG, 1 kHz tick, logs at WARN, task watchdog off; the x2 board component from this checkout's `shared/boards/x2`, for `board_spi_can()` only |
| `.gitignore` | the build's own files |

## The steps

C1 to C13 are the interposer's: reset values, BIT MODIFY, the READ STATUS
map, the transmit flags, the three transmit orders, same identifier with
varying DLC, no acknowledgement, abort of a waiting frame, the overrun
flags, receive rollover, and the frames held on an overflow read back whole.
New:

- **C14, internal loopback** (M2's loopback mode, M14's loopback check):
  the mode reads back; with nothing acknowledging where the subject can
  arrange it, a frame sent is received whole in RXB0, TX0IF and RX0IF are
  set, and nothing reaches the wire.
- **C15, ABAT** (M12): three frames requested, then ABAT set: the frame on
  the wire completes, the two waiting are aborted with ABTF, the mode is
  unchanged and ABAT reads back set; a request while ABAT stays set (the
  fake aborts it at once; the chip decides); transmission after ABAT is
  cleared.
- **C16, ABAT with nothing acknowledging** (M12's restart case): a frame
  retrying for 5 ms, then ABAT: TXREQ clears once the attempt on the wire
  fails, the mode stays normal, and once acknowledgement returns the aborted
  frame never reaches the wire.

## Build

In a shell exported for ESP-IDF v5.4.2 (`local-paths.md`), with the build
folder and the sdkconfig under the worktree's `scratch/`:

    idf.py -B <worktree>/scratch/mcp2515_test_app/build \
        -DSDKCONFIG=<worktree>/scratch/mcp2515_test_app/sdkconfig set-target esp32s3 build

Flashing it replaces the X2's image. That is a bench action, with the bench
taken, as for any other image the bench loads.
