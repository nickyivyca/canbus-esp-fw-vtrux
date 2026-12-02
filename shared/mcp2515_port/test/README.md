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

    make -C shared/mcp2515_port/test run      # the fake's own tests
    make -C shared/mcp2515_port/test mutants  # every mutant of the fake must fail its tests
    make -C shared/mcp2515_port/test cxx      # the fake compiled as C++11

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
| `test_mcp2515_fake.c` | the fake's own tests: 31 cases, 167 checks, each a datasheet behaviour, a measured one, or a knob, through the chip's SPI byte stream |
| `mutate.py` | 69 mutants of `mcp2515_fake.c`, one behaviour each; the run passes only if the unmutated build passes and every mutant fails `test_mcp2515_fake.c` |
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
| `mcp_fake_set_tiebreak()` | M7 | among pending buffers of equal TXP: HIGHEST buffer number (p15 s3.2), LOWEST, OLDEST request, NEWEST request. `mcp_fake_same_id_coresident()` counts a TXREQ set while another buffer holds the same identifier (its TXREQ set, or its frame on the wire after its abort); `mcp_fake_txp_unequal_choices()` counts a choice among unequal TXP |
| `mcp_fake_set_abort_worst_case()` | M8 | off: a frame on the wire at its abort ends with its own bits; on: it ends at the latest M8's bound allows, 183 bit times after the clear, less 1 ns |
| `mcp_fake_inject_unexplained()` | M8 | the next successful attempt of a buffer ends with TXREQ clear and TXnIF clear, not sent (p15 s3.3 says this cannot happen) |
| `mcp_fake_set_reload_while_sending()` | M8 | a buffer reloaded while its aborted frame is still on the wire: IGNORED (the wire carries the frame at SOF) or CORRUPTS. Counted in `mcp_fake_reloads_while_sending()`; any write to a buffer with TXREQ set in `mcp_fake_tx_writes_while_pending()` |
| `mcp_fake_set_rx_overflow()` | M9 | both buffers full with BUKT: KEEP_NEWEST (RX0OVR, the frame kept and written into the first buffer freed, a later one replacing it; silicon for one frame), KEEP_OLDEST, LOSE (RX1OVR, the frame lost: Figure 4-3 as first read). `mcp_fake_rx_overflow_events()` counts the frames that met two full buffers, `mcp_fake_rx_lost()` the frames never stored |
| `mcp_fake_deliver_when_freed()`, `mcp_fake_deliver_during_read()`, `mcp_fake_deliver_after_rxb0_read()` | M11 | a frame placed when a buffer is freed; after the first data byte of a READ RX of a full buffer; or a given time after the CS high ending a READ RX of RXB0, inside the gap before the status read. Each frame stored gets an arrival sequence number; `mcp_fake_rx_taken_seq()` gives, in order, the frame each buffer take freed |
| `mcp_fake_set_reset_busy_ns()`, `mcp_fake_set_mode_delay_ns()`, `mcp_fake_set_refuse_modes()` | M3, M4 | the oscillator wait after RESET (bytes in it do nothing, counted in `mcp_fake_spi_while_resetting()`); a mode request taking effect late; modes that never take effect |
| `mcp_fake_set_segment_bitrate()` | M2 | the segment's bit rate. The chip's own comes from CNF1-3 at 16 MHz (`mcp_fake_cnf_bitrate()`); at another rate it sends nothing acknowledged and receives nothing (`mcp_fake_rate_mismatches()`) |
| `mcp_fake_set_acknowledged()`, `mcp_fake_set_bus_errors()`, `mcp_fake_set_foreign_traffic()`, `mcp_fake_inject_receive_errors()` | M8, M10 | nobody acknowledging (TEC stops at 128, never bus-off); form, bit or stuff errors (bus-off when TEC passes 255, recovery after 128 x 11 bits by itself); another node's frames holding the wire; error frames while receiving |

**ABAT (M12).** CANCTRL ABAT 0 -> 1 clears every TXREQ whose frame is not on
the wire and sets its ABTF; a frame on the wire completes, sent or failed.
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

## Not yet

The ESP-IDF calls the port makes (`spi_master`, `gpio`, the GPIO and IO MUX
registers of M12's stop, the cores, the clock) and the port's cases on this
fake, with their can-fails, come next.
