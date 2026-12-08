# shared/mcp2515_port: verification evidence

Test evidence that the code in `shared/mcp2515_port/` meets each requirement
in `SPEC.md`, and the evidence its build-switch table (`vtrux_checks.json`,
shared/tools R20) rests on. Why each requirement is written as it is:
`VALIDATION.md`. The tester's file (`README.md`).

Each entry names the requirements it covers, the commit of the code it
tested, the checks and the commit they ran from, and its run files under
`$REVERSE_IT_DIR`, with each file's hash. A pass verifies the code it ran
on. Entries arrive as commits on a tester's `shared/mcp2515_port/<topic>`
branch, and the reviewer of the project that needs them merges and pushes.

## The port on the host fake, M2 to M13 and can_port C7 (charge-interposer tester, 2026-12-02 PST)

**What it is evidence for:** M2 to M13 as far as a host build on the fake
(M14's `test/`) can show them, and can_port C7 for an SPI port. Not shown
here, and left to the bench once the interposer adopts the port: M1 (the
component in an ESP-IDF build), M12's IRAM placement and its time on
silicon, M11's gap on silicon, and the chip's own behaviour, which the fake
models from the datasheet (`test/mcp2515_fake.c`'s assumptions table).
**Code tested:** `mcp2515_port.c`, `mcp2515_port_restart.c`,
`mcp2515_port_priv.h` and `include/mcp2515_port.h` at shared/main
`56ec7d88` (the implementor's `65657eea`), with `shared/can_port`'s
`can_port.c`, `can_port_restart.c` and `include/can_port.h` at the same
commit (the implementor's `a6420ee9`), built with no TWAI driver. **Checks:**
`shared/mcp2515_port/test/` at `5ab5a4e0` on `shared/mcp2515_port/fake`,
whose port and can_port files are byte for byte `56ec7d88`'s, clean tracked
tree: `make run`, `port`, `standins`, `mutants` and `switch-rows`. **Host:**
madhouse-debian, gcc 14.2.0 under ASan and UBSan, Python 3.13.5, in
`build.slice`. **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_mcp2515_port_host_5ab5a4e0/`
(`SHA256SUMS` hashes the five files; the folder's `README.md` lists them).

The can-fail of every case is `test/port_standin.c`, the tester's own port
written from this spec: it passes every case, and each of its 50 broken
rules is caught by a check (`standins.txt` names the first check for each).

| Requirement | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| M2 | PASS | Setup refuses a NULL config, a zero ring, a zero or 10 MHz + 1 SPI clock and an unknown mode (invalid argument), 100 and 800 kbit/s, an 8 MHz crystal and the TWAI port (not supported), keeping nothing; a failed allocation or SPI device keeps nothing and frees the bus; a bus already taken is refused; a second setup is refused. SPI2, the board's pins, mode 0 and the chosen 4 MHz clock; 125, 250 and 500 kbit/s and 1 Mbit/s read back from CNF and a frame sent at each; normal, listen-only and internal loopback (received whole, nothing on the wire); remote frames dropped with `drop_rtr` and kept without it | `port.txt` (`d2fb02bc...d11218`) |
| M3 | PASS | One SPI reset per bring-up and none at setup; no SPI byte in a 2 ms oscillator start-up; CANINTE 0x03; BUKT set; identifiers 0, 0x7FF, 1 (extended) and 0x1FFFFFFF received; a 1 ms late mode taken; a mode never taken fails at step MODE inside 1 s with the port down and sends refused, and a chip that never answers fails at step RESET; up reported only after the read-back | `port.txt` |
| M4 | PASS | A teardown leaves the chip in configuration mode, not acknowledging and not transmitting, and counts the frames each ring held (3 and 3); a mode change to the mode in effect makes no SPI transaction; a change is a reset and a bring-up in the new mode; one made while down is used at the next bring-up | `port.txt` |
| M5 | PASS | A send makes no SPI transaction and takes no time; ring full: timeout, `tx_dropped`; down, NULL, a length of 9, an 0x800 standard or an 0x20000000 extended identifier: `tx_refused`; the stamp is the last pass's (a send 150 ms after it is aged at the next pass) | `port.txt` |
| M6 | PASS | No `esp_rom_delay_us()` or `vTaskDelay()` in any pass, through receives, retries, abandons and their resolve; a pass under 1 ms; an INT held low by a flag the port did not enable ends the pass in under 64 transactions; nothing while down; a pass with three frames waiting in the chip costs no more transactions than an idle one | `port.txt` |
| M7 | PASS | Under each tie-break (highest, lowest, oldest, newest buffer): TXP equal in every buffer and no choice among unequal TXP; nine frames of one identifier leave in send order, never two in the chip at once; nothing loaded behind a held frame; the hold kept through an abandon (no second frame of the identifier in the chip while the first's outcome waits); free buffers loaded from the head in order. `hold_passes` counted; `hold_frames` checked only after the held frame left (one reading open, below) | `port.txt` |
| M8 | PASS | Two frames aged at the head and three failed in their buffers, each counted once; the head aged in the pass in which all three buffers were abandoned and still in their resolve wait (the charge-interposer reviewer's reading, 2026-12-02); the bound counted from the stamp, not the load; with the fake's abort at the latest the bound allows, a frame on the wire at the abort counted late, not failed; a frame never acknowledged counted failed and no attempt after; an unexplained buffer counted unexplained and failed; retries after missing acknowledgements and bus errors continue inside the bound, one-shot off | `port.txt` |
| M9 | PASS | Every count 0 before setup; frames lost with the receive ring full counted one each, the ring's high-water mark; overruns counted once or twice per pass for three frames lost, not again without a new flag, one for a flag with no frame lost, and never as bus errors; REC 96 seen in `rec` and EFLG, and counted as a bus error; TEC as the chip's; every count monotonic across a teardown, a bring-up and a mode change; the flush counted | `port.txt` |
| M10 | PASS | Bus-off reported while TXBO is set, counted once per episode over many passes, cleared after the chip's own recovery, and a second episode counted again | `port.txt` |
| M11 | PASS | Two frames in arrival order; a frame arriving during the buffer 0 read, 500 ns after it with buffer 1 holding an older frame, and at the instant buffer 0 frees, each delivered in arrival order; a 4 s soak of frames and passes at random times delivered in order, with the gaps equal to the frames the chip lost and those counted as overruns | `port.txt` |
| M12 | PASS | S3 and C3 builds: not set up, the chip untouched; set up and not up, the abort made; another port, the chip untouched; idle: ABAT read back set, TXREQ 0, the mode and acknowledgement kept, no reset, under 1 ms and `elapsed_us` within 2 us of it, no allocation, log or task delay, no floating pad, MISO read with its input on, the report's TWAI fields 0; three buffers requested: TXREQ 0x7 reported and nothing sent after; one: its bit; the other core's partial WRITE cut by CS high and discarded; at 1 MHz SPI, under 1 ms. S3 only: the other core stalled before any pad or register write, not stalled again when already stalled, core 0 stalled from core 1, the other core's transactions stopped. A two-core chip the stop does not know: not supported, nothing touched | `port.txt` |
| M13 | PASS | No allocation after setup, through bring-ups, mode changes, sends, receives and passes; a bring-up with no mode taken and a teardown with configuration mode refused each return inside 1 s, the latter with timeout and the port down; INT configured as an input with its interrupt off | `port.txt` |
| can_port C7 | PASS | `can_port_restart_stop()` for the SPI port runs the port's stop (ABAT set, the report's SPI fields filled, its TWAI fields 0); for the TWAI port in a build without twai_port, not supported; for no port or a NULL report, invalid argument | `port.txt` |
| The can_port backend | PASS | `mcp2515_port_ops` registered on port 1: up, send, receive and service through can_port; no-ACK self-test refused; listen-only taken; `rx_lost_is_bound` set (M9, can_port C2); down puts the chip in configuration mode | `port.txt` |
| The can-fail | PASS | `port_standin.c` passes every case on the three chips; each of 50 broken rules fails a case by a check | `standins.txt` (`1df3923e...3e3c2b`) |
| The fake (M14) | PASS | The fake's own tests and the conformance sequence on it; its 111 mutants all killed | `run.txt` (`e190e60e...24a274`), `mutants.txt` (`1e1a71b1...b296f4`) |
| `vtrux_checks.json` (R20) | PASS | The names R20's scanner finds in the component's release files are the table's; the two test-only rows' symbols are defined with their switch and absent without, in the port's object built on the host. Not yet shown on an image (a bench build once the interposer adopts the port). The same check holds can_port's table | `switch-rows.txt` (`00cab839...ae29fd`) |

**One reading open:** whether `hold_frames` (M7, M9) counts a held frame
while it still waits. At `56ec7d88` it stays 0 while the frame waits after
two passes in which the hold stopped it, and counts it once the frame has
left. The case checks it only after that. A question to the
charge-interposer reviewer, 2026-12-02.

**Correction, 2026-12-02:** the reviewer ruled the reading the same day: a
frame is counted on the first pass the hold stops it, whether it is later
loaded or aged. So the M7 and M9 rows' PASS does not cover `hold_frames`.
At `56ec7d88` the checks added for it fail: `hold_stops_behind` (0 while
the held frame waits, 1 after it left) and `hold_then_ages` (0 while it
waits, 0 after it aged). A new entry follows for the fixed port.

## The port on the host fake at shared/main 7b989149: hold_frames and mcp2515_port_can_status() (charge-interposer tester, 2026-12-02 PST)

**What it is evidence for:** the same scope as the entry above, M2 to M13
and can_port C7, for the port as changed by the implementor's `33fa9734`
(`hold_frames`) and `c69b2656` (`mcp2515_port_can_status()`). The port's
code changed, so the entry above carries no weight for it, and every case
ran again. Not shown here: the same items as in the entry above.
**Code tested:** `mcp2515_port.c`, `mcp2515_port_restart.c`,
`mcp2515_port_priv.h` and `include/mcp2515_port.h` at shared/main
`7b989149`, with `shared/can_port`'s `can_port.c`, `can_port_restart.c` and
`include/can_port.h` at the same commit (the implementor's `a6420ee9`),
built with no TWAI driver. **Checks:** `shared/mcp2515_port/test/` at
`10c83898` on `shared/mcp2515_port/fake`, whose port and can_port files are
byte for byte `7b989149`'s, clean tracked tree: `make run`, `port`,
`standins`, `mutants` and `switch-rows`. **Host:** madhouse-debian, gcc
14.2.0 under ASan and UBSan, Python 3.13.5, in `build.slice`. **Run
files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_mcp2515_port_host_10c83898/`
(`SHA256SUMS` hashes the five files; the folder's `README.md` lists them).

The can-fail of every case is `test/port_standin.c`: it passes every case,
and each of its 55 broken rules is caught by a check (`standins.txt` names
the first check for each).

| Requirement | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| M2 to M6, M8, M10 to M13, can_port C7 | PASS | The cases of the entry above, unchanged, on the S3, C3 and unknown-chip builds | `port.txt` (`69e69dde...0739f2`) |
| M7 | PASS | The cases of the entry above, and `hold_frames` by the reviewer's rulings of 2026-12-02: 1 after the first pass the hold stopped the frame, while it waits; still 1 after a second pass; still 1 after it left; a frame waiting behind the held one not counted; a held frame that then aged at the head counted once | `port.txt` |
| M9 | PASS | The cases of the entry above, with `hold_frames` as in the M7 row | `port.txt` |
| `mcp2515_port_can_status()` (the header; can_port C2) | PASS | With frames waiting to send and frames lost with the receive ring full: no SPI transaction; every field of `can_port_status_t` equal to `can_port_status()` for port 1; `rx_queue_len` the ring of 5 set up; from the status handed in (a changed copy gives its state, `tx_dropped` and `rx_taken` back), not a new read; invalid argument for a NULL status or a NULL output | `port.txt` |
| The can_port backend | PASS | As in the entry above | `port.txt` |
| The can-fail | PASS | `port_standin.c` passes every case on the three chips; each of 55 broken rules fails a case by a check | `standins.txt` (`da4db515...168846`) |
| The fake (M14) | PASS | As in the entry above; 111 mutants all killed | `run.txt` (`8f8f4727...8b7187`), `mutants.txt` (`d27d0928...8c9ee6`) |
| `vtrux_checks.json` (R20) | PASS | As in the entry above | `switch-rows.txt` (`765902b0...948d1d`) |

## The port on the host fake at 89c61e8b: M7's load rule (charge-interposer tester, 2026-12-07 PST)

**What it is evidence for:** the same scope as the first entry, M2 to M13
and can_port C7, for the port as changed by the implementor's `89c61e8b`
on `shared/mcp2515_port/m7-load-rule`: SPEC M7's load rule for errata
DS80000179H item 1, and M7 and M9 without the same-identifier hold and its
counters (changed 2026-12-05, user). The port's code changed, so the
entries above carry no weight for it, and every case ran again. Not shown
here: the items the first entry names, and M7's throughput, which waits on
the bench (`VALIDATION.md` M7: basis pending). **Code tested:**
`mcp2515_port.c`, `mcp2515_port_restart.c`, `mcp2515_port_priv.h` and
`include/mcp2515_port.h` at `89c61e8b`, with `shared/can_port`'s
`can_port.c`, `can_port_restart.c` and `include/can_port.h` at the same
commit, built with no TWAI driver. **Checks:** `shared/mcp2515_port/test/`
at `d17638fc` on `shared/mcp2515_port/m7-tests`, whose port and can_port
files are byte for byte `89c61e8b`'s, clean tracked tree: `make run`,
`port`, `standins`, `mutants` and `switch-rows`. **Host:** madhouse-debian,
gcc 14.2.0 under ASan and UBSan, Python 3.13.5, in `build.slice`. **Run
files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_mcp2515_port_host_d17638fc/`
(`SHA256SUMS` hashes the six files; the folder's `README.md` lists them).

The can-fail of every case is `test/port_standin.c`, which follows the load
rule: it passes every case, and each of its 60 broken rules is caught by a
check (`standins.txt` names the first check for each). The new M7 cases
also fail on the port before the rule: with the same test files, the port
at `3588366d` fails `load_order_kept`, `loads_from_top`, `loads_together`,
`none_above_waiting`, `abandoned_not_free`, `tx_order_soak` and
`bound_from_stamp` on the three chips (`canfail_port_3588366d.txt`).

| Requirement | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| M2 to M6, M9 to M13, can_port C7 | PASS | The cases of the first entry, and M4's teardown cases (the abort before the mode request, a frame on the wire that is sent not counted as discarded, the wait over a frame that ends 183 bit times after the abort), on the S3, C3 and unknown-chip builds: 70, 70 and 59 cases | `port.txt` (`2dc36f02...db5a72`) |
| M7 | PASS | Under each tie-break (highest, lowest, oldest, newest buffer): TXP equal and no choice among unequal TXP; no request above a buffer not free, its TXREQ set or its frame on the wire (`mcp_fake_requests_above_pending()` 0). At the highest-buffer choice (p15 s3.2): 30 frames, identifiers mixed and repeated, leave in send order. One frame at a time to TXB2, then TXB1 and TXB0 below it; four frames with every buffer free to TXB2, TXB1 and TXB0 in one pass, the fourth kept in the ring. Once TXB2's frame has gone, TXB2 stays empty for 3 ms while TXB1 and TXB0 retry; then all five leave in send order, and the next frame goes to TXB2. TXB0 abandoned on the wire with the abort's worst case and TXB1 and TXB2 free: the next frame starts only after that attempt has ended, in TXB2, and TXB0 is counted late or failed once. A 2 s soak with the acknowledgement coming and going, another node's frames and a 30 ms bound: more than 1,000 frames sent, each at most once and in send order, and every frame sent, aged, failed, dropped or refused | `port.txt` |
| M8 | PASS | The cases of the first entry; the bound counted from the stamp: the fourth frame, loaded at 40 ms once every buffer is free (M7), abandoned 6 ms past its stamp's bound and counted failed | `port.txt` |
| The can_port backend | PASS | As in the first entry | `port.txt` |
| The can-fail | PASS | `port_standin.c` passes every case on the three chips; each of 60 broken rules fails a case by a check, the M7 rules among them; the port at `3588366d` fails the seven cases named above (a buffer requested above one that waits; an abandoned buffer free before its outcome is read; the ring loaded from its tail; the lowest buffer, not the highest; loaded from TXB0 up with one RTS; requested from TXB0 up) | `standins.txt` (`0c12e4b4...5c17e1`), `canfail_port_3588366d.txt` (`a766034b...e16f18`) |
| The fake (M14) | PASS | The fake's own tests (208 checks), the ESP-IDF side's (72) and the conformance sequence on it (182); 131 mutants all killed, five of them for the errata count | `run.txt` (`e72aaa19...db352c`), `mutants.txt` (`bd96cbf5...8f5d9f`) |
| `vtrux_checks.json` (R20) | PASS | As in the first entry | `switch-rows.txt` (`e4213768...d0273b`) |
