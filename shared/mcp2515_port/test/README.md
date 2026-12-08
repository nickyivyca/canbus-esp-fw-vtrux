# shared/mcp2515_port/test/

The one host fake of the MCP2515 (`../SPEC.md` M14), the testers'. The
port's tests and a project's host builds use it.

It is the charge-interposer's host_bridge model
(`charge-interposer/fw_harness/host_bridge/mcp2515_fake_chip.cpp` and
`mcp2515_fake.cpp`, `charge-interposer/main` `843558ae`), moved to C, in the
common subset of C11 and C++11, with knobs for M7, M8, M9, M11 and M12 (the
charge-interposer reviewer's batch, 2026-12-02). That model was written from
Microchip's datasheet DS20001801J, not from any driver, and so is this one.
Page numbers `p<n>` are the PDF's own, as in that model.

    make -C shared/mcp2515_port/test run      # the fake's own tests, chip and ESP-IDF side
    make -C shared/mcp2515_port/test mutants  # every mutant of the fake must fail its tests
    make -C shared/mcp2515_port/test cxx      # the fake compiled as C++11
    make -C shared/mcp2515_port/test port     # the port's cases on the fake, on three chips
    make -C shared/mcp2515_port/test switch-rows  # the build-switch tables, with their can-fails
    make -C shared/mcp2515_port/test standins # the port cases' can-fail: each broken stand-in caught

gcc and g++; `run` builds under ASan and UBSan. The binaries go to
`scratch/mcp2515_port-test/` and the mutants to
`scratch/mcp2515_fake-mutants/<time>_<pid>/`, at the worktree's root.
`mutate.py` makes its folder, refuses one that already exists (`--out` names
another), and removes it when it ends, pass or fail (AGENTS.md, "Removing
scratch").

## Files

| File | What |
|---|---|
| `mcp2515_fake.h`, `mcp2515_fake.c` | the chip: its register file, the SPI instructions byte by byte and edge by edge, the transmit engine, the receive buffers, the error counters and bus-off, the clock, the knobs below, and `mcp_fake_assumptions()`, what each behaviour rests on |
| `mcp_fake_idf.h`, `mcp_fake_idf.c` | the ESP-IDF calls the port makes, answered on the chip ("The ESP-IDF calls" below) |
| `host/` | the ESP-IDF headers those calls need, for a host build; `host/README.md` |
| `test_mcp2515_fake.c` | the chip's own tests: 34 cases, 208 checks, each a datasheet behaviour, a measured one, or a knob, through the chip's SPI byte stream |
| `test_mcp_fake_idf.c` | the ESP-IDF side's own tests: 11 cases, 72 checks |
| `port_standin.c` | the port cases' can-fail: the tester's own port, the whole of `../include/mcp2515_port.h` but the bench diagnostics, written from the spec and the datasheet on the fake's calls, not from the port's code. Unbroken it passes every case on the three chips; `STANDIN_BROKEN=<n>` breaks one rule (60 of them, named in `standins.py`) |
| `standins.py` | builds the cases against `port_standin.c`: unbroken on the three chips, every case must pass; each broken rule on the S3 must end in a check's FAIL line (exit 1), not a sanitizer, a signal or the 60 s alarm. Its folder under `scratch/mcp2515_standins/` is removed when it ends |
| `test_port_on_fake.c` | the port's cases ("The port's cases" below), each in its own process: 70 on the S3 and the C3 builds, 59 on the build for a two-core chip M12's stop does not know |
| `test_switch_rows.py` | the build-switch tables, `../vtrux_checks.json` and `../../can_port/vtrux_checks.json` (shared/tools R20): the names R20's scanner finds are the tables' names; each test-only row's symbols defined with its switch and absent without, in the port's object built on the host; `--can-fail` refuses five broken tables |
| `test_conformance.c` | the board's conformance sequence (`../test_app/main/conformance.c`, C1 to C17) on the fake: prints the fake's transcript, the one the board's is diffed against, and makes 182 checks of its lines and the sequence's own behaviour. Its witness (`f_tags`) receives what the bench's listen-only adapter does: every acknowledged frame, and every unacknowledged attempt that failed while the chip was error-passive; a can-fail shows that a witness of acknowledged frames only fails the C9 and run A lines. Its fake runs at the board's SPI cost per byte (`BOARD_SPI_BYTE_HZ`, about 30.5 us a byte, from C17 on the X2), so C17's lines match the X2's `bench_c17.txt` case by case: its d320 ack-with-abort line, at a frame boundary, may be either value the X2 gave. C17's expects can fail: on the fake's ALL_SENT reading, the no-abort lines differ (2026-12-05). C17's run A lines (the teardown in the error-passive state) are the X2's of 2026-12-07, TEC 128 and EFLG 15 before it, with C17's rule after; their wire count is the subject's timing, so only its form is checked (`2x26` on the X2, `2x29` here); on ALL_SENT the one without the abort never reaches configuration. C16's `wire.when-acked-again` holds only what came after acknowledgement returned; a can-fail with the wire never cleared gives the retries, as the X2's line did before the clear (2026-12-07). C1 to C13 give the same lines as the interposer's C++ fake at `843558ae`, but C4's `TXB0CTRL.dirtied`: 0x00 here, as on silicon (ABTF, MLOA and TXERR are read-only), 0x70 there |
| `mutate.py` | 131 mutants, one behaviour each: 92 of `mcp2515_fake.c`, which `test_mcp2515_fake.c` must fail, and 39 of `mcp_fake_idf.c`, which `test_mcp_fake_idf.c` must fail; the run passes only if both unmutated builds pass and every mutant fails. A test run that does not end in 60 s (`RUN_TIMEOUT_S`; an unmutated run takes about 0.5 s) is killed and counts as a fail, "killed (timed out)"; an unmutated run that times out fails the run |
| `Makefile` | the builds above |
| `README.md` | this |

## The clock

Time is kept in nanoseconds and moves only when a test grants it
(`mcp_fake_advance_ns()`, `mcp_fake_advance_us()`) or an SPI byte spends it
(8 bits at the SPI clock, `mcp_fake_power_on()`'s `spi_hz`). Each event, such
as a frame's end, a bus-off recovery or a delayed mode change, is booked at
its own time inside a grant. A project whose host clock must agree with the
chip reads `mcp_fake_now_us()`.

## The SPI byte stream

`mcp_fake_cs_low()`, `mcp_fake_transfer()` and `mcp_fake_cs_high()` frame
one instruction. `mcp_fake_sck_rise()`, `mcp_fake_sck_fall()` and
`mcp_fake_miso()` drive the same chip edge by edge (mode 0), for a driver
that bit-bangs the pins, as M12's stop does. `mcp_fake_transfer_bits()`
clocks part of a byte, so a CS high after it cuts the instruction. A cut is
counted in `mcp_fake_cut_instructions()`: a partial byte does nothing, and the
complete bytes before it keep their effect (p65 s12.5). A WRITE and a LOAD
TX write each byte as it completes.

## The knobs

Each behaviour the datasheet does not settle, or that a port must cope with
on every value, is a knob, so a port can be tested on every choice.

| Knob | For | Choices (default first) |
|---|---|---|
| `mcp_fake_set_tiebreak()` | M7 | among pending buffers of equal TXP: HIGHEST buffer number (p15 s3.2), LOWEST, OLDEST request, NEWEST request. `mcp_fake_requests_above_pending()` counts a TXREQ set while a lower-numbered buffer is not free, its TXREQ set or its frame on the wire after its abort (errata DS80000179H item 1; counted, the corruption not modelled; buffers one RTS requests together do not count against each other, the errata's own workaround); `mcp_fake_same_id_coresident()` counts a TXREQ set while another buffer holds the same identifier (its TXREQ set, or its frame on the wire after its abort); `mcp_fake_txp_unequal_choices()` counts a choice among unequal TXP |
| `mcp_fake_set_abort_worst_case()` | M8 | off: a frame on the wire at its abort ends with its own bits; on: it ends at the latest M8's bound allows, 183 bit times after the clear, less 1 ns |
| `mcp_fake_inject_unexplained()` | M8 | the next successful attempt of a buffer ends with TXREQ clear and TXnIF clear, not sent (p15 s3.3 says this cannot happen) |
| `mcp_fake_set_reload_while_sending()` | M8 | a buffer reloaded while its aborted frame is still on the wire: IGNORED (the wire carries the frame at SOF) or CORRUPTS. Counted in `mcp_fake_reloads_while_sending()`; any write to a buffer with TXREQ set in `mcp_fake_tx_writes_while_pending()` |
| `mcp_fake_set_rx_overflow()` | M9 | both buffers full with BUKT: KEEP_NEWEST (RX0OVR, the frame kept and written into the first buffer freed, a later one replacing it; silicon for one frame), KEEP_OLDEST, LOSE (RX1OVR, the frame lost: Figure 4-3 as first read). `mcp_fake_rx_overflow_events()` counts the frames that met two full buffers, `mcp_fake_rx_lost()` the frames never stored |
| `mcp_fake_deliver_when_freed()`, `mcp_fake_deliver_during_read()`, `mcp_fake_deliver_after_rxb0_read()` | M11 | a frame placed when a buffer is freed; after the first data byte of a READ RX of a full buffer; or a given time after the CS high ending a READ RX of RXB0, inside the gap before the status read. Each frame stored gets an arrival sequence number; `mcp_fake_rx_taken_seq()` gives, in order, the frame each buffer take freed |
| `mcp_fake_set_reset_busy_ns()`, `mcp_fake_set_mode_delay_ns()`, `mcp_fake_set_refuse_modes()` | M3, M4 | the oscillator wait after RESET (bytes in it do nothing, counted in `mcp_fake_spi_while_resetting()`); a mode request taking effect late; modes that never take effect |
| `mcp_fake_set_mode_wait()` | M4 | what a mode request waits for. ATTEMPT: the attempt on the wire, acknowledged or not; the buffers not yet sent keep TXREQ (MEASURED: C17 on the X2, 2026-12-05, `bench_c17.txt` of `6ea50fc0`). ALL_SENT: also every TXREQ set (s10.0's literal reading, which C17 contradicts; kept so C17's expects can fail). NONE: at once, a frame on the wire completes, the pending TXREQs kept. `mcp_fake_mode_waits()` counts the requests that had to wait; `mcp_fake_mode_request_ns()` (the last change of REQOP), `mcp_fake_mode_change_ns()` and `mcp_fake_abat_set_ns()` give the times |

**Not modelled: normal or loopback mode with a TXREQ left set.** C17
measured configuration mode entered with TXREQ still set, but not what such
a buffer does when the chip goes back to a mode that transmits. M3 starts
every bring-up with the SPI reset, so no port path reaches it. If a test
reaches it, the fake prints `  FAIL mcp2515 fake: unmodelled: ...` and
exits 1: the test fails, and the fake does not guess.
| `mcp_fake_set_segment_bitrate()` | M2 | the segment's bit rate. The chip's own comes from CNF1-3 at 16 MHz (`mcp_fake_cnf_bitrate()`); at another rate it sends nothing acknowledged and receives nothing (`mcp_fake_rate_mismatches()`) |
| `mcp_fake_set_acknowledged()`, `mcp_fake_set_bus_errors()`, `mcp_fake_set_foreign_traffic()`, `mcp_fake_inject_receive_errors()` | M8, M10 | nobody acknowledging (TEC stops at 128, never bus-off; each failed attempt's wire record says whether the chip was error-passive when it failed, TEC 128 or more before it: that flag leaves the frame whole, so a node that does not acknowledge receives it, as the X2's C9 and C17 run A showed); form, bit or stuff errors (bus-off when TEC passes 255, recovery after 128 x 11 bits by itself); another node's frames holding the wire; error frames while receiving |

**ABAT (M12).** CANCTRL ABAT 0 -> 1 clears every TXREQ whose frame is not on
the wire and sets its ABTF; a frame on the wire completes, or fails and is
not retried (`../SPEC.md` M12).
While ABAT stays set, a TXREQ set is aborted at once. RESET clears it. The
mode does not change, so in normal mode the chip still acknowledges
(`mcp_fake_acknowledging()`). `mcp_fake_abat_sets()` and
`mcp_fake_abat_aborts()` count it. `mcp_fake_attempts_since()` counts the
attempts on the wire that started at or after a time, so a case can show
that the retries ended at the stop.

## What it rests on

`mcp_fake_assumptions()` lists each behaviour with its basis: the datasheet
(page cited), the interposer's bench (step 4 item 8, C9, C10 and C12,
2026-10-15), the ISO rules the datasheet defers to, believed datasheet
behaviour not yet checked against the page here (RECALLED: RX STATUS, ABAT,
ERRIF and MERRF, EFLG's writable bits, the CNF bit timing, the modes), and the
choices made with no evidence (ASSUMED). `test_mcp2515_fake` prints every
entry that is not DATASHEET or MEASURED. Not modelled: bitwise arbitration,
acceptance filters, the RXnBF and TXnRTS pins, sleep and wake-up, one-shot
mode, REC beyond `mcp_fake_inject_receive_errors()`, CLKOUT.

## What changed from the interposer's model

- C, not C++; one chip per process, as the TWAI fake.
- The transmit buffers live in the register file, and the frame sent is
  decoded from TXBn's registers at SOF. The interposer's model kept a frame
  apart and set it only on a LOAD TX of 5 bytes or more.
- SPI at bit level: the response byte is fixed at the byte's start, and a
  byte acts when its eighth bit is sampled.
- New: ABAT; the bit rate from CNF; listen-only and loopback; the
  oscillator wait; delayed and refused modes per mode; the tie-break, abort
  worst case, unexplained and overflow knobs; the after-read delivery; the
  arrival sequence; RX STATUS; EFLG's writable bits; ERRIF on every EFLG
  change and MERRF on a failed attempt.
- Foreign frames are timed events: one requested at a frame's end waits for
  it and wins over ours.
- Its assumptions table matches the code: the interposer's still read
  "ABTF is not set by clearing TXREQ" and "RX1OVR" after silicon changed both.

## The ESP-IDF calls

The calls the port makes, as its implementor listed them (2026-12-02), each
answered on the chip:

- **SPI:** `spi_bus_initialize()` and `spi_bus_add_device()` record the
  host, pins, DMA, mode, clock, CS and queue size (`mcp_fake_idf_spi()`); a
  second initialisation of a host, or a device on a bus not initialised, is
  refused. `spi_bus_free()`, which a failed setup calls, frees a bus with
  no device on it and refuses any other; `mcp_fake_idf_fail_add_device()`
  makes `spi_bus_add_device()` fail with `ESP_ERR_NO_MEM`.
  `spi_device_polling_transmit()` drives CS low, then each bit at
  the device's clock (MOSI set, SCK up, MISO sampled, SCK down), then CS
  high, through the pads, so the chip sees every edge. A transaction made
  with a `SPI_TRANS_*` flag, in part bytes, or while a pad is not the
  peripheral's is counted.
- **gpio:** `gpio_config()` records each pin's mode, pulls and interrupt
  type; `gpio_get_level()` of INT is the chip's INT (`mcp_fake_int_level()`),
  and a read of a pin not configured as an input is counted.
- **The pads (M12):** CS, SCK and MOSI are driven by the SPI peripheral
  after the bus and device are set up. On the host's own IO MUX pins (the
  default, as the x2's SPI2 pins are) a pad moves to the GPIO registers when
  `esp_rom_gpio_pad_select_gpio()`, or an IO MUX write with MCU_SEL 1, puts
  it on the GPIO matrix, where its output signal is `SIG_GPIO_OUT_IDX`; on
  matrix pins, when `esp_rom_gpio_connect_out_signal()` gives it
  `SIG_GPIO_OUT_IDX`. Its level is then its `GPIO_OUT` bit while its
  `GPIO_ENABLE` bit is set. A pad moved with its output off floats: it keeps
  its level (ASSUMED) and is counted. `GPIO_IN` gives INT, and MISO while
  MISO's IO MUX `FUN_IE` is set (the bus sets it); a read with it clear is
  counted. Each pad change reaches the chip as an edge, CS rising first and
  CS falling last.
- **Two cores:** the code under test runs on core 0 of two
  (`mcp_fake_idf_set_core()`, `mcp_fake_idf_set_two_cores()`).
  `esp_cpu_stall()` of the other core stalls it, and the stall fields read
  back from `RTC_CNTL_OPTIONS0_REG` and `RTC_CNTL_SW_CPU_STALL_REG` as in
  `shared/twai_port/test`; a stall of the calling core, or on one core, is
  counted and does nothing; a stall of a core stalled already is counted
  (`mcp_fake_idf_restalls()`). `mcp_fake_idf_writes_at_first_stall()` gives
  the register writes and ROM pad calls made before the first stall.
- **The other core's SPI:** `mcp_fake_idf_other_core_in_transaction()` puts
  the other core inside a transaction, part clocked. The SPI peripheral
  clocks the rest as time passes, whether or not the core is stalled, until
  the pads are taken from it. `mcp_fake_idf_set_other_core_activity()` makes
  the other core start a transaction every given period while it runs.
- **Time:** `esp_rom_delay_us()`, `vTaskDelay()` (1000 Hz) and
  `mcp_fake_idf_advance_us()` move the chip's clock, the other core's SPI
  included; `esp_timer_get_time()` (weak, so a build may keep its own) and
  `esp_cpu_get_cycle_count()` (240 MHz) read it.
- **The rest:** `heap_caps_calloc()` (only the allocations made),
  `heap_caps_free()` and `ESP_LOGx` are counted, and
  `mcp_fake_idf_fail_alloc_from(n)` makes the n-th call from then on, and
  every one after, fail. `board.h`'s
  `board_can_ports()`, `board_can_kind()` and `board_spi_can()` answer from
  `mcp_fake_idf_set_board()`, by default the x2's port 1 on SPI2;
  `board_spi_can()` of a TWAI port answers "not supported" and of no port
  "invalid argument", as the x2's `board.c` does. `host/sdkconfig.h` and
  `host/soc/soc_caps.h` give the target from `-DMCP_FAKE_TARGET`.

**One build with the TWAI fake.** `mcp_fake_idf.c` defines
`esp_rom_delay_us()`, `esp_cpu_stall()`, `esp_cpu_unstall()`,
`esp_cpu_get_core_id()`, `esp_timer_get_time()` and, through `soc/soc.h`,
`REG_READ()`, as `shared/twai_port/test/twai_fake.c` does. A host build
with both fakes, such as the charge-interposer's host_bridge once the port
is adopted, needs one of them to give way. That is not settled yet.

## The port's cases

`test_port_on_fake.c`, written from `../SPEC.md` and `../include/mcp2515_port.h`,
not from the port's code. Each case runs in a process of its own, because
the port is set up once per program. Built against the port, can_port's
`can_port.c` and its restart stop (C7), with no TWAI driver, three times:
`MCP_FAKE_TARGET` 0 (the S3), 1 (the C3, one core) and 2 (a two-core chip
the stop does not know, where only its refusal is a case).

- **M2:** setup's refusals, each keeping nothing; the SPI bus, device and
  INT pin from the board; a failed allocation or device keeping nothing, the
  bus freed; a bus already taken; each of the four bit rates read from CNF
  and sent.
- **M3, M4:** the reset and the oscillator wait, the receive interrupts
  only, rollover, every identifier; a reset at every bring-up; a late mode;
  the failed step (mode, reset) with the port down, inside 1 s; listen-only;
  internal loopback, nothing on the wire; the teardown's counts and silence;
  mode changes, none for the same mode, recorded while down. The teardown
  (M4, changed 2026-12-03): with nobody acknowledging, configuration mode
  reached only through the abort, the abort before the request; the
  discarded count is the rings' frames and each transmit buffer's frame
  that did not complete, so a frame on the wire that is sent is not
  counted; at 125 kbit/s the wait covers a frame on the wire that ends 183
  bit times after the abort. The port at `5f2a9b0d` fails `teardown`,
  `teardown_abort_first`, `teardown_completed_not_counted` and
  `counters_monotonic`; at `d6795a25` it passes.
- **M5, M6:** a send takes no SPI and no time, the ring-full and other
  refusals counted apart; the stamp is the last pass's; no delay call in any
  pass; a stuck INT ends the pass; nothing while down; frames waiting cost a
  pass no more transactions than an idle one.
- **M7** (the load rule, 2026-12-05; the same-identifier hold and its
  cases deleted): TXP equal under each of the four tie-breaks; frames leave
  in send order at the chip's highest-buffer choice (p15 s3.2), identifiers
  mixed and repeated, and under every tie-break no request is made above a
  buffer that is not free (`mcp_fake_requests_above_pending()`, errata
  DS80000179H item 1); one frame at a time goes to TXB2, then TXB1 and TXB0
  below it, and four frames with every buffer free go to TXB2, TXB1 and
  TXB0 in one pass, TXB2 requested first; once TXB2's frame has gone, TXB2
  stays empty while TXB1 and TXB0 retry, then the next frame goes to TXB2;
  a buffer whose frame is abandoned on the wire is not free until that
  attempt has ended, so the next frame starts after it, in TXB2; a 2 s soak
  with the acknowledgement coming and going, another node's frames and a
  30 ms bound, every frame sent at most once and in send order, and each
  one sent, aged, failed or refused. The port at `3588366d` (before the
  rule) fails `load_order_kept`, `loads_from_top`, `loads_together`,
  `none_above_waiting`, `abandoned_not_free` and `tx_order_soak`, and M8's
  `bound_from_stamp`, whose fourth frame now goes to TXB2 once every
  buffer is free; at `89c61e8b` it passes.
- **M8:** aged at the head and failed in a buffer, each counted once; the
  head aged in a pass with no buffer free (the charge-interposer reviewer's
  reading, 2026-12-02; the port at `a6420ee9` fails it, at `65657eea`
  passes); the bound from the stamp, not the load; late with the abort's worst case (so a
  read of TXnIF before the bound counts it failed); failed; unexplained;
  retries inside the bound, no one-shot.
- **M9, M10:** the status before setup; the receive ring full; the overruns
  at most once per buffer per pass, apart from the bus errors; the error
  flags, TEC and REC; every count monotonic across a teardown, bring-up and
  mode change; the flush; bus-off counted once per episode.
- **M11:** both buffers; a frame arriving during the buffer 0 read, in the
  gap after it, and when buffer 0 frees; a 4 s soak of frames and passes at
  random times, delivered in order, the gaps equal to the chip's losses;
  remote frames dropped or kept.
- **M12, C7:** not set up, set up and not up, another port; idle (ABAT read
  back, mode and acknowledgement kept, no reset, 1 ms, the stall first, the
  report's other fields 0); pending buffers' TXREQ reported and nothing sent
  after; the other core's transaction cut and its partial write discarded;
  the other core silent after the stall; already stalled; from core 1; at
  1 MHz SPI; through `can_port_restart_stop()`; refused on the unknown chip.
- **M13 and can_port:** no allocation after setup; the waits inside 1 s with
  modes refused; the port as a can_port backend; `mcp2515_port_can_status()`
  equal to `can_port_status()` field by field, from the status handed in,
  with no SPI transaction.

**The can-fail** is `port_standin.c`, as `shared/twai_port/test` does for T12
and the switch: the tester's own port from the spec, with one rule broken at
a time (`make standins`). Each of the 60 broken rules is caught by a check;
`standins.py` prints the first check that caught each.
