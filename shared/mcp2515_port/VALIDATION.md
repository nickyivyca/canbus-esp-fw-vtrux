# Shared MCP2515 port: validation evidence

Why each requirement in `SPEC.md` is written as it is. Test evidence, that
the component meets them, is in `VERIFICATION.md`, when there is code to
test. Each entry has a **Basis**, and a **Status**: *validated*, or *basis
pending*, saying what is missing.

**Where things are.** The port plan is
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`. The
charge-interposer spec is
`$REVERSE_IT_DIR/projects/vtrux/notes/charge-interposer-spec.md`. The
readings of the interposer's driver are of `charge-interposer/main` at
`843558ae` (`charge-interposer/firmware/main/port_mcp2515.cpp` and `.h`).
The datasheet is DS20001801J.

**Readings are not verification.** The interposer's driver already does
most of this. That is a reading of what it does, not evidence that this
component does it: the interposer's `VERIFICATION.md` entries for that
driver do not carry over (AGENTS.md, "Spec, validation and
verification").

### M1. One component
- **Basis:** port plan goal 15 (shared components on ESP-IDF APIs only)
  and Layer 2's `mcp2515_port` (interposer stage (b), on `spi_master`).
  The spec says what the code does, not where it comes from (user,
  2026-12-02); where the implementor starts from is in the reviewer's
  batch. The SPI2 move with it:
  `shared/boards` x2 (user, 2026-11-03 and 2026-11-08), whose pins are
  SPI2's own IO MUX pins.
- **Status:** validated.

### M2. What each project chooses
- **Basis:** the interposer's settings today (charge-interposer spec 2.4
  and section 2: 500 kbit/s, normal mode, RTR frames dropped) and its
  bench uses (listen-only and internal loopback, `port_mcp2515.h`). The
  four bit rates are the driver's CNF tables for the X2's 16 MHz crystal.
  10 MHz is the chip's SPI clock limit (DS20001801J).
- **Status:** validated.

### M3. Bring-up
- **Basis:** port plan Layer 2: the chip reset over SPI in bring-up,
  because the MCP2515 keeps running through an ESP reset. The rollover
  (BUKT) and no filters: "a bridge filters in software or not at all",
  and two receive buffers instead of one (`port_mcp2515.cpp` `begin()`).
  The read-back: the datasheet has mode changes confirmed in CANSTAT.
  A failed step that leaves the port down: charge-interposer spec 2.1
  (B-7d), a controller that fails to start counts as offline.
- **Status:** validated.

### M4. Teardown and mode changes
- **Basis:** `twai_port` T4 and T7, so both backends of `can_port` count
  discarded frames the same way. Configuration mode neither transmits nor
  acknowledges (DS20001801J).
- **The abort before the mode change** (user, 2026-12-03, on the
  charge-interposer reviewer's draft; reason replaced 2026-12-05, user):
  the abort clears the transmit requests of the frames that wait. A frame
  in a transmit buffer that does not complete is discarded like the
  rings' frames, so it is counted with them (M9).
- **Withdrawn 2026-12-05 (user):** "Without the abort, a frame that no
  node acknowledges keeps the chip out of configuration mode." C17 showed
  it is false: with no node acknowledging and no abort, configuration
  mode came in 20 of 20 rows.
- **The measurement:** M14's teardown measurement in `test_app/` (C17),
  on the X2, 2026-12-05: run `c17_teardown_6ea50fc0` and one earlier run
  from a dirty build, 80 rows. The test app drives the chip over
  `spi_master` with no port code, so it measures the chip, not the port's
  teardown. The rule that fits every row: a mode request takes effect
  when the attempt on the wire ends, in success or in an error, and at
  once if no frame is on the wire. Waiting transmit requests do not hold
  the change, and they stay set in configuration mode. TXBnCTRL after the
  change: `08` for a waiting frame without the abort, `40` with it; `00`
  for a frame that completed; `18` for a failed frame without the abort,
  `10` with it (`50` in 1 row of 20).
- **Run A, error-passive** (the X2, 2026-12-07; runs
  `c17_passive_7235e291` and `c16_witness_cc07f908`): the same rule holds
  with the chip error-passive. Nothing acknowledged for 10 ms, so TEC was
  128 and EFLG `15` before the teardown. Configuration mode came within
  one attempt: 223 and 231 us without the abort, 121 us with it. TXBnCTRL
  after the change: `08 08 18` without the abort, `40 40 10` with it. Two
  more sweeps gave `50` for the failed frame with the abort in 2 more
  rows, so `50` came in 3 of 40 rows in all (user, 2026-12-07).
- **The datasheet:** DS20001801J s10.0 says the mode does not change
  "until all pending message transmissions are complete", and the same
  datasheet calls a buffer with TXREQ set pending (Register 3-1). C17
  does not confirm that literal reading. The abort makes the teardown
  correct under either reading, on a chip not measured. s3.6 note 1: a
  frame transmitting at the abort continues, and if it does not complete
  it is aborted, so it is not retried.
- **Supporting context, other devices of the same Microchip CAN design**
  (not a basis): the same s10.0 sentence is in the MCP2510 (DS21291F
  s9.0) and PIC18FXX8 (DS41159E s19.3) data sheets. The dsPIC30F manual
  (DS70070D s23.6) says the mode changes "generally during bus idle
  time", and DS70070D s23.6.5 and DS41159E s19.3.1 say configuration mode
  is not entered "while a transmission is taking place". Errata
  DS80000179H (2018) has no item on mode changes.
- **Limits:** one chip, 500 kbit/s, error-active (TEC at most 24) and
  error-passive (TEC 128, run A), and a poll of about 100 us (changed
  2026-12-07, user).
- **Status:** validated, within the limits named.

### M5. Send
- **Basis:** the reason the interposer wrote its own driver
  (`port_mcp2515.h`): the common library's send waits for the frame to
  complete on the wire, up to 2.5 ms, uses one transmit buffer, and drops
  the frame on a timeout. `can_port` C2: send only enqueues. The stamp
  from the service pass, not a second clock: it can only age a frame out
  early, never late (`port_mcp2515.cpp` `send()`).
- **Status:** validated.

### M6. Service
- **Basis:** `can_port` C2 (a non-blocking service on every loop pass).
  READ STATUS's bit layout (DS20001801J p70, Figure 12-8).
- **Status:** validated.

### M7. Transmit order
- **Basis:** the load rule (user, 2026-12-05, in the charge-interposer
  reviewer's session): errata DS80000179H item 1 (DS80179G item 4). A
  transmit buffer can be corrupted if a higher-priority buffer is
  requested during the 1 tOSC pulse that starts a waiting lower-priority
  buffer, and no silicon revision fixes it. Its revision H workaround is
  written for equal TXP: request TXB2, then TXB1, then TXB0, so with
  equal TXP the buffer number is the priority. The chip's buffer choice:
  DS20001801J p15 s3.2. Under the rule each request goes to a buffer
  below every waiting one, so the chip's order is the load order. The
  errata's other two workarounds (request all full buffers together; one
  frame at a time) give fewer frames per second (implementor, 2026-12-05).
- **The order:** charge-interposer spec section 2: the paged `0x18EFC000`
  carries sequence meaning (user, 2026-10-04/05). The rule keeps the
  order of every frame, so the same-identifier hold (user, 2026-10-04,
  confirmed 2026-10-05) and section 2's allowance for frames of different
  identifiers out of order (B-8, 2026-10-03) were deleted (user,
  2026-12-05). Before the rule, on the board, over 10 s of truck traffic
  (22,316 frames at about 2,230 fps), 5 frames left out of load order,
  displaced by at most 4 (bench, 2026-10-05).
- **The cost** (implementor's estimate, 2026-12-05, from the measured
  mean service interval of 114-142 us under bridge load): the chip sends
  up to 3 frames, then the bus idles until a pass loads the next. At
  saturation about 2,650-3,350 frames/s of 8-byte extended frames at
  500 kbit/s, 80-89 % of the rate before the rule, against the truck's
  peak of 2,250 frames/s (charge-interposer spec section 2). A pass of
  1.5-2 ms idles the bus for that pass.
- **Status:** validated for the load rule. Basis pending for the
  throughput margin: the cost is an estimate until the bench measures the
  rule under the 3,000 frames/s stimulus.

### M8. The transmit age bound
- **Basis:** charge-interposer spec 2.2: frames are discarded, not
  delivered late; the bound counts from when the frame was queued (user,
  2026-10-15); retries continue inside it (2026-10-03). The interposer's
  bound is 100 ms. A frame on the wire continues after TXREQ is cleared;
  it completes, or fails and is not retried (DS20001801J p16 s3.6 note 1;
  wording corrected 2026-12-05, user, from C17). 183 bit times: the longest
  stuffed extended 8-byte frame (about 160 bits), an error frame and the
  interframe space (about 23); 366 us at 500 kbit/s, and the driver waits
  400 us. A successful transmission sets TXnIF (p15 s3.3).
- **Status:** validated.

### M9. Counters and status
- **Basis:** `can_port` C2 and `twai_port` T7, so the interposer computes
  2.2's counter and 8.2's `bridge_ok` from the same kinds of count on
  both ports. Disjoint counts: 2.2's counter is the sum of refused, aged
  and failed while the flow bit is 1, so no frame may count twice
  (`port_mcp2515.h`). The overrun bound: charge-interposer spec 8.2,
  "a non-zero count means a receive buffer was overrun, not how many
  frames were lost" (2026-10-15; step 4 item 8).
- **Status:** validated.

### M10. Bus-off
- **Basis:** charge-interposer spec section 2 (B-7c): a controller that
  goes bus-off recovers automatically and resumes bridging. The MCP2515
  recovers by itself after 128 occurrences of 11 recessive bits.
- **Status:** validated.

### M11. Receive order
- **Basis:** charge-interposer spec section 2: every frame forwarded in
  order; charger-to-vehicle has no accepted reordering. The rollover rule
  and the re-read: the reviewer's tracker entry "RX rollover order",
  confirmed in 6 of 6 runs (`runs/rxorder_20261008T234609/`), and the
  host cases rx-rollover-order, rx-rollover-refill and rx-rollover-midread
  (`port_mcp2515.cpp` `service()`). Two shortest extended frames and their
  interframe spacing are about 140 bit times, 280 us at 500 kbit/s.
- **Status:** basis pending for the gap: the worst gap between the buffer
  0 read and the status read is not measured on the board. The tester's
  C12 measures it.

### M12. The restart stop
- **Basis:** the user, 2026-12-02, in the charge-interposer reviewer's
  session. Without it, frames in the chip's transmit buffers at a
  restart keep retrying while nothing acknowledges, until the next
  bring-up resets the chip: about 0.1 s after the restart (`twai_port`
  T12's A/B, 2026-11-30), plus the time to the port's bring-up. A charger
  that returns in that time can receive frames older than
  charge-interposer spec 2.2's 100 ms bound. The abort closes that for
  every restart that runs the guard.
- **What it prevents** (user, 2026-12-02): a stale command reaching the
  charger and wrongly enabling it. Error frames on the charger segment in
  this failure are acceptable.
- **Acknowledging through the restart:** charge-interposer spec 2.3, the
  charger-side controller stays on the charger segment, acknowledging,
  through any reset (step 4, 2026-10-16). So the stop aborts the
  transmissions and does not change the mode: configuration mode would
  stop the acknowledgements. A frame already on the wire continues after
  an abort; it completes, or fails and is not retried (DS20001801J p16
  s3.6 note 1; C17 with no acknowledgement: `TXB2CTRL` `10`, no retry;
  wording corrected 2026-12-05, user). C16 on the X2, 2026-12-07 (run
  `c16_witness_cc07f908`): after the abort with nothing acknowledging, the
  aborted frame did not reach the wire once acknowledgement returned
  (user, 2026-12-07).
- **The other core and the interrupted transaction:** on the S3 the bridge
  loop runs on the other core and may be inside an SPI transaction when
  the restart starts. The chip discards a partly sent instruction when CS
  goes high. Stalling the other core first follows `twai_port` T12 (user,
  2026-11-27), without a reset (user, 2026-12-01).
- **Not through the ESP-IDF SPI driver:** that driver takes locks and
  queues, which the restart path must not (`shared/restart_guard` G3).
- **What it does not cover:** a reset that does not run the guard (a
  hardware watchdog, a brownout, the EN pin, a fault inside the panic
  handler) still leaves the frames to retry until the next bring-up. A
  panic before the port's setup in this boot leaves the chip as the
  previous boot left it.
- **Status:** basis pending: the abort from the restart path is not
  measured on the board. The bench check is a restart with nothing
  acknowledging on the charger segment: the retries end at the stop, not
  at the next bring-up, and the board boots as a software reset.

### M13. Rules
- **Basis:** `twai_port` T9, so `can_port`'s two backends follow the same
  rules. One caller: the interposer calls the port from its bridge loop
  only; the test gear's `mcp2515.c` relies on the same.
- **Status:** validated.

### M14. Tests and diagnostics
- **Basis:** port plan goal 19 (a shared component brings its host fakes)
  and "The split" (a component's conformance measurement on the board is
  its test app). The witness and the trace: `port_mcp2515.h`, compiled
  only under `INTP_ORDER_WITNESS` and `INTP_TX_TRACE`. `shared/tools` R20.
- **Status:** validated.
