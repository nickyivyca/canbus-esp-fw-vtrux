# Shared MCP2515 port: specification

**Status:** approved by the user on 2026-12-02, in the charge-interposer
reviewer's session, and drafted by that reviewer on 2026-12-01 and
2026-12-02 for the interposer's port stage (b). As a shared component's spec this follows port plan goal 20: the
reviewer whose project needs a change drafts it, the user rules in that
reviewer's session, and the other project's reviewer reads it before it
merges into `shared/main`.

- **Why** each requirement is written as it is: `VALIDATION.md`, beside
  this file.
- **Test evidence:** `VERIFICATION.md`, the tester's, when there is code to
  test.
- **Sources:** the ESP shared-code port plan,
  `$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`
  (goal 15, `mcp2515_port` under Layer 2, and port step 4's "Outstanding
  steps"), the charge-interposer spec (sections 2, 2.2 and 8.2),
  `shared/can_port/SPEC.md`, `shared/twai_port/SPEC.md` and
  `shared/boards/SPEC.md`. The datasheet is Microchip's MCP2515,
  DS20001801J.

Requirements are numbered M1 to M14. The numbers are stable.

- **M1. One component.** `shared/mcp2515_port/` is one ESP-IDF component,
  `vtrux/mcp2515_port`, in C on ESP-IDF APIs only (`spi_master` and GPIO;
  port plan goal 15). It is the driver for an MCP2515 CAN controller on
  SPI, behind `can_port` (`can_port` C1). The interposer adopts it in its
  port stage (b) for its charger port, and in the same change the X2's
  MCP2515 moves from SPI3 to SPI2 (`shared/boards` x2).
- **M2. What each project chooses.** A project gives these when it sets
  up a port, and the port does what they say:
  - the board's SPI CAN port index, from which the port takes the SPI
    host, the pins and the crystal (`shared/boards` B5);
  - the SPI clock, at most 10 MHz;
  - the bit rate: 125, 250 or 500 kbit/s, or 1 Mbit/s, with a 16 MHz
    crystal. Any other bit rate or crystal is refused at setup;
  - the mode: normal, listen-only, or internal loopback (the chip's own
    loopback: each frame sent is received, nothing goes on the wire, and
    no acknowledgement is needed);
  - the receive and transmit ring depths;
  - the transmit age bound (M8);
  - whether RTR frames are dropped.
- **M3. Bring-up.** Every bring-up starts with the chip's SPI reset
  instruction and its oscillator wait, because the chip keeps running
  through a reset of the ESP. Then, in configuration mode, it sets the bit
  timing, accepts every identifier with receive buffer 0 rolling over into
  receive buffer 1, and enables the receive interrupts only. Then it
  enters the chosen mode and reads it back from the chip, in a bounded
  wait. A failed step reports which step failed, and the port stays down.
  The port reports itself up only after the read-back.
- **M4. Teardown and mode changes.** A teardown first aborts the chip's
  pending transmissions (CANCTRL ABAT). The abort clears the transmit
  requests of the frames that wait, so that none stays set in
  configuration mode, and so that the mode change does not depend on how
  a chip treats waiting requests (DS20001801J s10.0; C17, 2026-12-05). A
  frame already on the wire completes, or fails and is not retried
  (changed 2026-12-05, user). Then the teardown puts the chip into
  configuration mode, where it neither transmits nor acknowledges, in a
  bounded wait, and
  clears both rings. The port counts as discarded at the teardown the
  frames each ring held and each frame in a transmit buffer that did not
  complete (M9) (changed 2026-12-03, user). A mode change is a teardown,
  then a bring-up (M3). A mode change that changes nothing does nothing.
- **M5. Send.** A send puts the frame in the transmit ring, stamped with
  the time of the last service pass (M6), and returns. It never waits for
  the wire or for a transmit buffer. A send is refused and counted with
  the ring full, and refused and counted, apart from that, with the port
  down (M9).
- **M6. Service.** The project calls the service on every pass of its
  loop, with its own clock in milliseconds. The service does not block:
  - it reads the receive buffers while the INT pin is low, for a bounded
    number of rounds per pass;
  - it settles each transmit buffer's outcome (M8) and loads free transmit
    buffers from the head of the ring (M7);
  - it reads the error flags and updates the counters (M9) and the
    bus-off state (M10).

  One READ STATUS instruction gives the receive flags and every transmit
  buffer's TXREQ and TXnIF bits, so keeping the buffers fed costs one SPI
  transaction per pass.
- **M7. Transmit order.** The port leaves every transmit buffer's TXP
  priority equal, so the chip chooses among waiting buffers by buffer
  number, not by load order (DS20001801J p15 s3.2):
  - **Frames of the same identifier leave in the order they were sent.**
    The chip never holds two frames of one identifier at once. A frame
    whose identifier is in any transmit buffer stays at the head of the
    ring, and nothing behind it is loaded, until that buffer is free. A
    buffer whose frame is being abandoned (M8) holds its identifier until
    the outcome is known. The age bound (M8) still applies to the waiting
    frame.
  - **Frames of different identifiers can leave out of load order,** only
    while two or more loaded frames wait in the chip at once, so a frame
    can be overtaken only by frames loaded while it waits in a buffer.
  - The port counts the service passes in which the hold stopped the
    loading, and the frames it stopped at least once (M9).
- **M8. The transmit age bound.** A frame is sent only if it was sent to
  the port at most the bound before; the bound counts from the frame's
  stamp (M5), not from when it was loaded into a buffer:
  - a frame at the head of the ring past the bound is discarded and
    counted as aged;
  - a frame in a transmit buffer past the bound is abandoned: the port
    clears its TXREQ. A frame already on the wire then completes, or
    fails and is not retried (changed 2026-12-05, user), so the
    port waits for the longest frame, an error frame and the interframe
    space at the bit rate (183 bit times, with margin for the SPI read),
    before it reads TXnIF. Set, the frame was sent late and is counted as
    late. Clear, it was not sent and is counted as failed;
  - a buffer found idle, not abandoned, with TXnIF clear is counted as
    unexplained and as failed. The datasheet says this cannot happen (p15
    s3.3).

  Retries after a lost arbitration or a bus error continue inside the
  bound: the port does not use one-shot transmission.
- **M9. Counters and status.** One status read gives the bus-off state
  (M10), the error flags, TEC and REC, the ring depths in use and these
  counters:
  - frames received and frames loaded for transmission;
  - **frames lost on receive**: frames lost with the receive ring full,
    one each, and receive-buffer overruns. The chip gives one overrun flag
    per buffer, not a count, so an overrun counts at most once per buffer
    per service pass: a bound, not a tally (`can_port` C2);
  - sends refused with the transmit ring full (`tx_dropped`); sends
    refused for any other reason, such as the port down (`tx_refused`);
  - frames aged in the ring, frames failed in a buffer (M8, unexplained
    ones included), frames sent late and unexplained buffers. A frame
    counts in at most one of refused, aged and failed;
  - the hold's passes and frames (M7);
  - bus errors: each change of the error flags, other than the overrun
    flags;
  - bus-off as a level and as a count of entries;
  - the frames discarded at a teardown (M4): the receive ring's, and the
    transmit ring's together with the transmit buffers';
  - the receive and transmit rings' high-water marks.

  The counters never go backwards across a teardown and bring-up.
- **M10. Bus-off.** The chip recovers from bus-off by itself. The port
  reports bus-off while the chip's TXBO flag is set, and counts each
  entry once.
- **M11. Receive order.** Frames are delivered in the order they arrived
  on the wire. The chip gives no arrival sequence, so the port derives it
  from the rollover: with no filters, receive buffer 1 fills only by
  rollover from a full buffer 0. The port reads buffer 0, then reads the
  status again at once. If buffer 1 filled while buffer 0 was read, its
  frame rolled off the frame just read, and the port reads buffer 1 next.
  This holds while the gap between the end of the buffer 0 read and the
  status read stays shorter than two frames on the wire. Frames lost to
  an overrun are counted (M9), and the frames delivered stay in order.
- **M12. The restart stop.** The port gives a call that aborts the chip's
  pending transmissions from the restart path (`can_port` C7,
  `shared/restart_guard` G3), with interrupts already off:
  - on a chip with two cores, it first stalls the other core if it is not
    stalled already, as `twai_port` T12 does, so that nothing on that core
    talks to the chip during the stop;
  - if the port was set up in this boot, it ends any SPI transaction in
    progress, so that the chip discards a partly sent instruction. Then it
    sets the chip's abort-all bit (CANCTRL ABAT) with one BIT MODIFY
    instruction, and reads CANCTRL back;
  - otherwise it touches nothing.

  The abort clears every pending TXREQ. A frame already on the wire
  completes, or fails and is not retried (changed 2026-12-05, user). The
  chip stays in its mode: in normal mode it still
  acknowledges frames on its bus through the restart (charge-interposer
  spec 2.3). The next bring-up's SPI reset (M3) clears the abort bit. The
  stop reports whether the port was set up, the TXREQ bits before the
  abort, whether the abort bit read back set, and the time taken. It talks
  to the SPI peripheral or the pins at register level, not through the
  ESP-IDF SPI driver. It is in IRAM, takes no lock, allocates nothing,
  logs nothing, and waits at most 1 ms in all.
- **M13. Rules.** Every wait inside the port is bounded: none outlasts
  1 s, as `twai_port` T9. The port takes no lock, starts no task and
  allocates nothing after setup; one task calls it. It reads the INT pin
  as a level and needs no interrupt handler.
- **M14. Tests and diagnostics.**
  - `test/` holds the one host fake of the MCP2515 that both the port's
    tests and a project's host builds use.
  - `test_app/` holds the chip's conformance measurement on the board,
    with the internal loopback check.
  - `test_app/` measures the teardown on the chip: frames loaded into the
    transmit buffers, then a teardown after a set delay, swept from 0 to
    past one frame time, with and without acknowledgement on the wire, and
    with and without the abort. For each case it records which frames
    reached the wire, each buffer's flags after the teardown, and how long
    the mode change took (added 2026-12-03, user).
  - A bench diagnostic, such as the completion-order witness or the
    transmit trace, is compiled in only by its build switch and never
    into a release image (`shared/tools` R20).
  - Who owns which file is in the component's `README.md`.
