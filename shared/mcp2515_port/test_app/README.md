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
(ESP-IDF v5.4.2, 2026-12-02). On the board it has run C17
(2026-12-05, `bench_c17.txt` of `6ea50fc0`), and C17, C15 and C16
(2026-12-07, `runs/c17_passive_7235e291` of `7235e291`), then C16 and C17
again (2026-12-07, `runs/c16_witness_cc07f908` of `cc07f908`). The sequence is
the interposer's `conformance.cpp`, step for step, with the same keys and
line format, so a transcript diffs against the interposer's earlier silicon
records. `../test/test_conformance.c` runs the same sequence on the host
fake; that transcript is the one the board's is diffed against.

## Files

| File | What |
|---|---|
| `main/conformance.h`, `main/conformance.c` | the sequence, C1 to C17, and its recorder; run on any subject that gives the target calls |
| `main/mcp2515_regs.h` | the instructions, registers and bits the sequence uses, from the datasheet, apart from the host fake's |
| `main/test_app_main.c` | the board's target (CS as a GPIO, 1 MHz SPI, the esp_timer clock, the wire and the injector by request to the host) and the console protocol: `HELLO?`, `RUN <C1..C17\|all>`, and the board's `@REQ` lines |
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
  frame never reaches the wire. The 5 ms reach TEC 128, so the witness
  hears the retries from then on (as in C9): a `wire.while-withheld` line
  records them. Then the wire is cleared, so `wire.when-acked-again` holds
  only what came after acknowledgement returned. Until 2026-12-07 it was
  not cleared, and the X2's line held six retries
  (`runs/c17_passive_7235e291/bench_c16.txt`). With the clear, the X2 gave
  six retries while withheld and `(none)` once acknowledgement returned
  (`runs/c16_witness_cc07f908/bench_c16.txt`).
- **C17, the teardown** (M4, M14's teardown measurement; the
  charge-interposer reviewer's item 3b, 2026-12-05): three standard
  frames of DLC 8 (222 us each at 500 kbit/s before stuffing) loaded and
  requested together, then, after a delay swept over 0, 40, 80, 120, 160,
  200, 240, 280, 320 and 400 us, a teardown: ABAT set or not, then a
  request for configuration mode and CANSTAT polled, with a 5 us pause
  between reads, for up to 5 ms. On the board each SPI byte is its own
  1 MHz transaction of about 30.5 us, so the ABAT and the mode request land
  some tens of microseconds after the delay, and one CANSTAT read (three
  bytes) makes the poll period about 100 us, not 5 us. With
  acknowledgement on the wire and, where the subject can
  withhold it, without. One line per case: the tags on the wire
  (run-length), the three TXBnCTRL after the teardown, and whether
  configuration mode was reached; a second line, the time it took. The
  time runs from the start of the mode request's own BIT MODIFY (about
  122 us on the board) to the start of the CANSTAT read that showed
  configuration mode, not to the moment the chip sampled CANSTAT (61 to
  92 us later). So 122 means configuration mode at the first read, and
  every board value so far is 121-133, 221-231 or 321-324. The bench's
  listen-only witness delivers whole valid frames only. An unacknowledged
  attempt is whole only if the chip is error-passive (TEC 128 or more):
  an error-active chip's error flag destroys it. The sweep's cases without
  acknowledgement end long before TEC 128, so all 40 of their board lines
  are `wire (none)` (`bench_c17.txt` and the run before it). A
  request never taken is then aborted, so the next case starts from a chip
  that is not retrying. Then, where the subject can withhold
  acknowledgement, run A (the charge-interposer reviewer's queue,
  2026-12-05): the teardown in the error-passive state. The three are
  requested with nothing acknowledging, TEC and EFLG are read 10 ms later
  (TEC 128 from 10 ms on, C9), then the teardown, without and with ABAT:
  a `passive.noack.<abat|noabat>.state` line, then the line and the time as
  above. The X2 gave TEC 128 EFLG 15, configuration mode within one
  attempt, `TXB 08 08 18` without the abort and `40 40 10` with it, and
  the wire `2x26`: the retries made error-passive (2026-12-07,
  `runs/c17_passive_7235e291`). 86 lines;
  the whole sequence fits the recorder's 256 (177 on the fake). The no-abort lines, the sweep's and run A's, are MEASURED: the first run on
  the X2 (2026-12-05, `bench_c17.txt` of `6ea50fc0`) showed configuration
  mode reached once the attempt on the wire ends, acknowledged or not,
  with the buffers not sent keeping TXREQ, not s10.0's literal reading.
  The abort lines stay UNKNOWN: which frame was on the wire is the chip's.

## Build

In a shell exported for ESP-IDF v5.4.2 (`local-paths.md`), with the build
folder and the sdkconfig under the worktree's `scratch/`:

    idf.py -B <worktree>/scratch/mcp2515_test_app/build \
        -DSDKCONFIG=<worktree>/scratch/mcp2515_test_app/sdkconfig set-target esp32s3 build

Flashing it replaces the X2's image. That is a bench action, with the bench
taken, as for any other image the bench loads.
