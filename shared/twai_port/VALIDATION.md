# Shared TWAI port: validation evidence

Why each requirement in `SPEC.md` is written as it is. Test evidence, that
the component meets them, is in `VERIFICATION.md`, when there is code to
test. Each entry has a **Basis**, and a **Status**: *validated*, or *basis
pending*, saying what is missing.

**Where things are.** The port plan is
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/esp-shared-code-port.md`
("Layer 2: shared components", `twai_port` and the host fake; goal 15).
gen-inhibit's spec is
`gen-inhibit/SPEC.md` on `gen-inhibit/main` (moved from reverse-it 2026-11-07). The
readings of gen-inhibit's code are of `gen-inhibit/main` at `4020bc8`
(`gen-inhibit/firmware/main/can.c` and `gen_inhibit.c`, both last changed
at `c48e05b`); the readings of the interposer's are of
`charge-interposer/main` at `5426202` (`firmware/src/port_twai.cpp` and
`.h`, `can_port.h`, `firmware/test/host_bridge/twai_fake.cpp`).

**The contract.** T3 to T9 are the contract both reviewers framed on
2026-10-17 (port plan, `twai_port`), which the user ruled on 2026-10-31, in
the gen-inhibit reviewer's session: as written, its "left to each project"
list as the project's parameters (T2), its "the same for both projects"
list fixed, and two additions from the charge-interposer reviewer (T7).
The user's question, whether more of it should be selectable: the fixed
items are correctness rules, which a project could only choose against.

**Readings are not verification.** `port_twai.cpp` already does much of
T3 to T7. That is a reading of what the interposer's port does, not
evidence that this component does it: the interposer's `VERIFICATION.md`
entries for that port do not carry over (AGENTS.md, "Spec, validation and
verification"; charge-interposer reviewer, 2026-10-31).

### T1. One component
- **Basis:** port plan "Layer 2", `twai_port`, gen-inhibit stage (a), from
  `can.c` plus the `twai_ll` calls moved out of `gen_inhibit.c`; goal 15
  (user, 2026-10-17): shared components use ESP-IDF APIs only, and the
  interposer's TWAI driver adopts `twai_port` in its stage (a), its step 2b.
- **Reading:** `port_twai.cpp` includes `Arduino.h` but calls only the IDF
  TWAI API (charge-interposer reviewer, 2026-10-17), so its adoption is a
  merge with `can.c` and a change from C++ to C.
- **Status:** validated.

### T2. What each project chooses
- **Basis:** the contract's "left to each project" list, ruled as the
  project's parameters (user, 2026-10-31). The board port index:
  `shared/boards` B5, which `can.c` already follows (`CAN_BOARD_PORT`,
  `board_twai_pins()`, `board_can_standby()`).
- **The install hook** is the plan's "the filter override ... become[s] a
  callback": `can_enable()` forces accept-all while gen-inhibit owns the bus
  (gen-inhibit spec 5.1 item 2), and that check is gen-inhibit's, so it
  stays the project's.
- **The two projects' choices today:** gen-inhibit installs listen-only for
  OBSERVE and normal otherwise (`gen_inhibit.c` `apply_mode()`), never
  recovers from bus-off (gen-inhibit spec 7; nothing calls
  `twai_initiate_recovery()`), restarts on an install failure
  (`ESP_ERROR_CHECK` in `can_enable()`), and quiesces its worker before a
  teardown (`gen_inhibit_quiesce()` at the top of `can_disable()`, spec 8).
  The interposer installs normal, recovers automatically
  (`TwaiPort::pollAlerts()`), and reports an install failure
  (`TwaiPort::begin()` returns false).
- **Three modes** (user, 2026-10-31, on the gen-inhibit implementor's
  question): the IDF 5.4 TWAI driver has three, normal, no-ACK and
  listen-only, on the C3 and the S3 alike, and a frame is received back by
  its sender when the send sets the self-reception flag. The chip's loopback
  is the no-ACK mode with that flag on every send, which is what the
  interposer's `setSelfTest()` does (`port_twai.cpp`). A separate loopback
  mode would have nothing under it on either chip. The stock
  `can_set_loopback()` only records a flag that `can.c` never applies, and
  keeps doing so (`can_port` C3).
- **Status:** validated.

### T3. Teardown
- **Basis:** the contract: teardown checks the controller state, refusing
  only while it is recovering and skipping the stop in bus-off; every
  return value is checked.
- **Reading:** `can_disable()` ignores the results of `twai_stop()` and
  `twai_driver_uninstall()` and marks the bus off regardless. In bus-off
  the stop is refused and the uninstall allowed; while recovering both are
  refused, which would leave the driver installed and reported off.
  gen-inhibit never recovers, so recovering does not occur there today
  (`gen_inhibit.c`, `controller_running()`'s comment: recovery must not be
  added before this path is revisited). `TwaiPort::end()` does what T3
  says.
- **Status:** validated.

### T4. Mode changes and reinstalls
- **Basis:** the contract: the mode flag is set only after teardown
  succeeds; a failed reinstall reports which step failed and leaves the
  driver uninstalled; a reconfigure that changes nothing does nothing.
- **Reading:** `TwaiPort::setMode()` sets its flag only after `end()`
  succeeds and returns at once when the mode is unchanged. gen-inhibit's
  `apply_mode()` relies on the same order: `can_set_silent()` takes effect
  only with the bus off, so the teardown comes first.
- **The queues at a teardown** (charge-interposer reviewer, 2026-10-31;
  user, 2026-10-31): a reinstall discards both driver queues. The
  interposer's spec 2.3 records that a switch to listen-only discards,
  uncounted, the frames queued toward the vehicle. Reading the depths
  before the uninstall, as T7 does before bus-off recovery, counts them,
  and gives the stage (b) switch counting a starting point.
- **The transceiver is awake before the controller starts** (user,
  2026-12-30, Q192). Up to tag `2026.12.29.4`, the port started the
  controller first and released the transceiver last, as the stock `can.c`
  does.
  - **Measured** (gen-inhibit tester, WiCAN Pro, 2026-12-30, 2400 arms under
    replayed truck traffic, the two orders alternated): error frames on the
    witness after an arm were 11 in 1200 with the old order, and 0 in 1200
    with the new one (Fisher's exact test, two-sided, p = 0.001).
  - **In all 11,** the controller reported a receive error 66 to 263 us after
    its start, before it had received any whole frame. The errors were stuff
    errors, and errors at the end of the CRC.
  - **What this shows:** the controller took a frame on the bus as faulty, and
    its error flag then destroyed that frame.
  - **Why is not proven** (the likely cause is below). The first explanation was that the receive line of a
    transceiver in standby always reads recessive, so that the controller
    joined in the middle of a frame. It is contradicted (gen-inhibit tester,
    2026-12-30):
    - The TJA1044's datasheet (Rev. 8.0, 7.1.2 and 7.2) says that after a
      wake-up request, the receive line follows the bus in standby too, but
      for phases shorter than a filter time of 0.5 to 3 us.
    - With the release 50 us after the start, it predicts an error frame in
      about 9 of 100 arms, because a frame is on the bus for about 9 % of the
      time. There were 3 in 100. If 9 % is right, 3 or fewer have a
      probability of about 0.02.
  - **Two hypotheses.** Both fit the counts:
    - *A false idle.* A CAN controller joins only after 11 recessive bits in
      a row. The standby filter can hide a single dominant bit (2 us). Then
      two recessive runs in a frame can look like one run of 11, and the
      controller joins in the middle of the frame.
    - *A distorted frame* (charge-interposer reviewer). The controller waits
      correctly for an idle bus. Then a frame starts while the transceiver is
      still in standby or is changing mode, and the controller receives that
      frame with wrong bits. With an assumed release 5 us after the start,
      this predicts 4 to 15 in 1200 arms for a wake time of 25 to 47 us, and
      2 to 3 in 100 with the late release.
  - **The likely cause is the distorted frame,** from a model and not from a
    direct reading (gen-inhibit tester, 2026-12-30; reverse-it
    `projects/vtrux/notes/artifacts/gen-inhibit/runs/pro_bringup_20261229/start_model/`).
    The model takes the replay's real frames bit by bit, a standby receive
    line that is late by the filter time, and a release at one fitted time:
    40 us after the start, and 90 us with the late release.
    - With a filter under 2 us, no bit is hidden, so there is no false idle.
      The model then gives 10.4 in 1200 (seen 11) and 3.1 in 100 (seen 3).
    - It also gives the kinds of error that were seen. With a filter over
      2 us, which makes false idles, the kinds of error do not fit: the
      likelihood is about 3 million times lower.
    - In the model, a frame starts while the receive line is still late. The
      release removes that delay in the middle of the frame, and the
      controller reads a wrong bit.
    - *What does not fit:* the two times of some events, the first error and
      the first whole frame.
      - 5 of the 14 almost never come out: 0.16 expected events or fewer at
        every setting tried.
      - 2 more come out mainly at a release of 72 us or later. At 72 us the
        model gives 27.7 bad arms in 1200, and 11 were seen. So one release
        time does not fit both the counts and all the times.
      - 1 more comes out only as a false idle.
    - No more tests were made, because the order does not depend on the cause.
  - **The wake times, from the datasheets:** TJA1044 (`wican_pro`) 7 us min,
    25 us typical, 47 us max; MCP2561/2 (`wican_v3`) 5, 25 and 40 us. The
    11 bits take 22 us at 500 kbit/s.
  - **Not known:** why the WiCAN OBD, which has the same order, showed 0 in
    421 arms.
  - **The exception for the kept-driver port** keeps T14's order as it was:
    released first, that port would be on the bus in normal mode for a
    moment.
  - **The release after the driver's install** (charge-interposer reviewer,
    2026-12-30, reading of ESP-IDF v5.4.2, `twai_driver_install_v2()`): the
    install resets the peripheral and routes the TX pin. With the transceiver
    awake, a glitch there could reach the bus. The 1200 arms with the new
    order ran in this order.
- **Status:** validated.

### T5. The one alert reader
- **Basis:** the contract: the port is the only alert reader and passes
  events up, with a public alert poll that can run before the project's
  loop starts (the interposer's spec 2.3 power-up round waits in
  `setup()`).
- **Reading:** `twai_read_alerts` consumes what it returns, so two readers
  take events from each other (`port_twai.h`, `pollAlerts()`). Today
  gen-inhibit reads `TWAI_ALERT_TX_FAILED` in `sched_advance()` for spec 7
  trip 7's "controller reported failed" form, and clears a stale one before
  queueing an inhibit; the port's held "transmit failed" event carries
  both uses.
- **Alerts from every install** (user, 2026-10-31): today `can.c` installs
  with no alerts and gen-inhibit enables TX success and failure only when
  it arms, so the stock path runs without them. The port needs its alerts
  from every install to count bus-off entries and losses (T7) whoever is
  using the port. It changes nothing on the bus.
- **Nothing counts events** (charge-interposer reviewer, 2026-10-31; user,
  2026-10-31): an alert is a bit, and completions between two polls
  collapse into one. The interposer's spec 2.3 power-up count is exact only
  from the queue depth, the `tx_failed` delta and the frames bus-off
  recovery discards (`port_twai.h`, `pollAlerts()`); its host fake
  collapses `TX_SUCCESS` per pass, so the collapse is reproducible.
- **Status:** validated.

### T6. Every send goes through the port
- **Basis:** the contract: every send goes through the port.
- **Reading:** today gen-inhibit's scheduler HAL calls `twai_transmit`
  itself with a zero wait (`dev_submit()`, "THE ONLY twai_transmit IN THIS
  COMPONENT", gen-inhibit spec 5.2 item 1), and the stock `can_send()`
  calls it behind the owner refusal. The interposer's `send()` counts a
  full queue as `tx_dropped_`.
- **`tx_refused`** (user, 2026-10-31, on the gen-inhibit implementor's
  question): `can_port` C2 counts every send that is not queued, and a send
  can be refused with the queue not full (the port down, bus-off, an
  invalid frame). Counting those apart keeps `tx_dropped` the queue-full
  count the interposer reads it as.
- **Status:** validated.

### T7. Counters and status
- **Basis:** the contract's counters (loss counts carried across a
  reinstall as deltas, bus-off counted once per episode, `txPending`,
  `txFailedCount`, `txDiscardedBusOff` read before recovery, the RX
  high-water mark, one status read); the charge-interposer reviewer's two
  additions (2026-10-31), ruled with the contract: the receive-loss total
  and `tx_dropped` apart from `tx_failed`. The interposer's spec 8.2
  `bridge_ok` is fed from the receive-loss total and from the bus-off
  entry count, so a loss booked elsewhere, or a bus-off begun and ended
  between two reads, would pass it silently (`can_port.h`).
- **Flushed frames are counted** (charge-interposer reviewer, 2026-10-31;
  user, 2026-10-31): `can.c`'s `can_flush_rx()` cleared the receive queue
  uncounted, and the stock enable flushes after every bring-up. Counted
  apart from the losses, every frame received is in some count. Frames a
  restart after bus-off recovery discards (IDF 5.4.1 `twai_start_v2()`
  resets the receive queue) were received and never delivered, so they are
  losses under "however they were lost".
- **Per-install figures:** gen-inhibit spec 11's status fields are read per
  install; showing cumulative counts would be a gen-inhibit stage (b) spec
  change (port plan), so gen-inhibit computes them from the counters at its
  own install.
- **Reading:** the driver's `rx_missed_count` and `rx_overrun_count` are
  per-frame totals since install, reset by a reinstall; `port_twai.cpp`
  accumulates their delta for that reason.
- **Status:** validated.

### T8. Transmit abort and buffer state
- **Basis:** port plan: register-level code (abort, status read) is one
  file per chip that names the IDF version it was checked against, and only
  the C3 file is measured. gen-inhibit spec 5.2 item 4 and its test (the
  abort's measured behaviour), spec 3 and 12.4's confinement row (the
  restart step's abort goes through the same site).
- **Reading:** `dev_abort_if_awaiting()` reads the status and issues
  `twai_ll_set_cmd_abort_tx` in one critical section, never reads the
  interrupt register (reading it clears interrupts the driver needs), and
  is in IRAM because `gen_inhibit_restart_abort_tx()` may run from a panic.
- **Other chips** (charge-interposer reviewer, 2026-10-31; user,
  2026-10-31): the interposer adopts the port on the S3 at its step 2b,
  where nothing is measured, and does not use the abort. Reporting it
  unsupported there, rather than shipping an unmeasured file, keeps the
  port from claiming behaviour nobody has checked.
- **"Empty" needs TS = 0 too** (user, 2026-12-31, Q201, in the gen-inhibit
  reviewer's session). Until then "empty" was TBS = 1 alone.
  - **What exposed it:** gen-inhibit's test build with T23, on the WiCAN Pro
    (2026-12-30) and the WiCAN OBD (2026-12-31); gen-inhibit
    `VERIFICATION.md` 12.4, `25838863` and `885ec416`. An abort that landed as
    a page started released the buffer with the page still going out. The
    project then loaded its next frame.
  - **The effect, on the WiCAN OBD:** in 22 of 25 short arms one `0x051` was
    the right answer up to a bit and then the last page's bits, with a good
    CRC. Some of them had a torque command that nobody gave.
  - **With TS = 0 in the rule** (`34d30c73`), the same test on the WiCAN OBD
    gave no such frame, no error frame and no lost answer (gen-inhibit
    `VERIFICATION.md` 12.4, `a309c337`).
  - **The chip documents** do not describe the case, and none contradicts the
    rule: the C3's and the S3's technical reference manuals (v1.4 and v1.8)
    and both errata (v1.4).
  - **Just after a start:** the SJA1000 data sheet, p. 30, note 3, says that
    TS = 1 with RS = 1 can mean that the controller waits for an idle bus. The
    state then reads "transmitting". That can delay a project's first frame.
  - **The driver's own queue has no such look:** ESP-IDF loads its next queued
    frame without reading TS (`twai.c:201, 235`). So the rule helps a project
    that hands over one frame at a time. T17 clears the queue before its abort.
  - **On the ESP32-S3:** the WiCAN Pro without the rule gave 668 and 655 error
    frames, and 5 and 1 mixed frames, in two runs of 200 s. A trial with only
    this rule added (`3e1ba86c`, 2026-12-30, one run) gave none of either
    (reverse-it `projects/vtrux/notes/artifacts/gen-inhibit/runs/trial_empty_after_ts_3e1ba86c_20261230/`).
    On the ESP32-CAN-X2, T19 showed the state TBS = 1 with TS = 1 (T17 below).
    Neither the mixed frame nor the rule was measured on that board.
- **Status:** validated for the C3. On the S3, T19 measured the abort. For
  "empty", the S3's basis is the trial on the WiCAN Pro. The ESP32-CAN-X2 is
  basis pending. Unsupported on other chips by design.

### T9. Rules
- **Basis:** the contract: every wait inside the port is bounded within
  gen-inhibit's 1 s refusal and 200 ms quiet-bus limits; it takes no lock
  that waits on another task, starts no task and calls the project only
  through declared hooks. gen-inhibit spec 8: its worker's receive wait is
  200 ms and a quiesce waits up to 1 s.
- **Status:** validated.

### T10. One host fake
- **Basis:** port plan, "One host fake, at the IDF driver level" (user,
  2026-10-17): the two driver-level fakes merge into one in `twai_port`'s
  `test/` folder, both projects' host builds compile the real `twai_port`
  on it, each project keeps its logic-level fakes, the merge needs a clock
  adapter in place of `millis()` and per-chip behaviour where the C3 and S3
  differ.
- **Status:** validated.

### T11. Ownership
- **Basis:** the fake is the testers' and the port's unit tests the
  implementors' (user, 2026-10-31, in the charge-interposer reviewer's
  session and in the gen-inhibit reviewer's): the fake encodes what the
  controller does, so its owner defines what correct means for the port,
  and an implementor owning both the port and its fake would let a shared
  misreading of the hardware pass the host tests. This differs from
  gen-inhibit's `fake_twai.c`, the implementor's until this step.
- **Status:** validated.

### T12. The restart stop
- **Basis:** gen-inhibit spec 3, "No restart leaves the controller on the
  bus" (user, 2026-10-13), and the restart guard's steps
  (`shared/restart_guard` G3). Each port's driver stops its own controller,
  reached through `can_port` C7 (user, 2026-11-01), so the TWAI register
  code stays in this component's file per chip with T8's.
- **Reading** of `gi_restart_quiesce.c` at `6e56289`, whose steps this is,
  unchanged: the wait of at most 1 ms in 2 us steps for Transmit Status and
  Receive Status both 0, the abort-if-awaiting on every poll (only an
  awaiting frame, the only state in which the abort was measured to act,
  gen-inhibit spec 5.2 item 4), then reset mode even if the wait ran out;
  nothing done while the TWAI clock is off or the peripheral is held in
  reset, the state after a power-on or an uninstall. It reads the two bits
  rather than the driver's state, because a CPU reset from a live state
  leaves the controller clocked and running with no driver (gen-inhibit
  reviewer's reading of the trial, 2026-10-13).
- **Other chips:** as T8: nothing is measured on the S3, so the stop
  reports "not supported" there rather than running an unmeasured
  sequence. The interposer measures it in its stage (b), gap fix 3.
- **Two cores** (user, 2026-11-27, in the charge-interposer reviewer's
  session, on the charge-interposer implementor's question): the steps
  assume that with interrupts off nothing else loads a frame, which holds
  on the single-core C3. On the X2 the S3 runs both cores, and the stop
  turns interrupts off only on its own core. The TWAI interrupt, or a task
  on the other core, can then load the next queued frame during the wait,
  and the reset cuts it on the bus. ESP-IDF's `esp_restart_noos` stalls
  the other core itself a little later, so stalling it first changes
  nothing else. The stop takes no lock, so a stalled core cannot block it.
- **Reset before the stall** (user, 2026-11-28, in the charge-interposer
  reviewer's session, on the charge-interposer implementor's question):
  ESP-IDF v5.4.2 `esp_restart_noos` resets the other core with
  `esp_rom_software_reset_cpu()` and only then stalls it
  (`components/esp_system/port/soc/esp32s3/system_internal.c:107-115`).
  Its comment gives the reason: a core stalled during an `s32c1i`
  instruction keeps a memory pool locked by the arbiter, so the core that
  stalled it cannot reach that pool. For the stop, that hang would come
  before reset mode and leave the controller on the bus, the state T12
  exists to prevent. The reset touches only that CPU core, which the
  restart resets anyway. Replaced on 2026-12-01: see the next item.
- **No reset before the stall** (user, 2026-12-01, in the
  charge-interposer reviewer's session; replaces the ruling of
  2026-11-28):
  - **What exposed it:** in the T19 runs on the X2's S3 at tag
    `2026.11.29.4`, every restart hung after the stop and ended in a
    watchdog reset (reset reason 7). USB dropped 0.94 to 1.13 s after the
    restart answer (runs `bench_t19_14a1a231` and `bench_t19_89da3730`,
    `VERIFICATION.md`).
  - **The measurement:** the charge-interposer implementor's A/B on the
    same board (2026-11-30), 3 restarts each:
    - with the reset: reset reason 7 every time, USB dropped 1.03 to
      1.16 s after the answer, and boot came 1.44 to 1.56 s after it;
    - stall only: reset reason 3 (software reset) every time, no USB
      drop, and boot came 0.11 s after the answer;
    - under a flood, the stall only had 0 error frames after the stop in
      4 of 4 restarts, against 1 to 2 with the reset.
  - **Not known:** why the reset hangs the restart. The memory-lock hang
    that the reset was to prevent has not been seen in any run. It stays
    a possible failure, in theory only.
- **A core already stalled at entry** (user, 2026-11-28, on the
  charge-interposer tester's question): it is left as it is. A second
  `esp_cpu_stall()` is not harmless: it lets the core run for the span of
  a register write, twice (charge-interposer implementor, 2026-11-27). A
  reset gains little there: such a core was stalled by the panic handler,
  which would itself hang on a held memory lock before the stop runs, and
  what a reset does to a stalled S3 core is not checked.
- **Status:** validated for the C3; unsupported elsewhere by design.

### T13. The test app
- **Basis:** port plan "Layer 2": a test app for each shared component,
  among them `gi_txabort_probe.c` for the C3 register file, whose results
  are evidence for that component version, citable by both projects.
  gen-inhibit spec 5.2 item 9 and 12.4's "abort behaviour of the C3 TWAI"
  row: the measurement the scheduler's abort model rests on.
- **Built into a project's image, interface unchanged** (user, 2026-11-01):
  as `shared/restart_guard` G5. The ownership check is a hook because the
  probe's refusal while armed is gen-inhibit's rule (spec 3.2, "Exempt"),
  and the shared probe cannot call gen-inhibit.
- **A bus where no node acknowledges** (user, 2026-11-27, in the
  gen-inhibit reviewer's session, gen-inhibit tracker F5): gen-inhibit's
  emulated test of a withdrawn inhibit frame assumes that TS reads 0 in
  the idle between automatic resends (6 us error active, 22 us error
  passive, from CAN bit timing). Nobody has measured this on the C3. The
  earlier measurement covered TS falling when a frame loses arbitration,
  which is a different event. The fix for F5 depends on it: if TS stays
  at 1 across resends, an abort issued only while TS = 0 never removes the
  frame. The user ruled that these measurements come before the fix is
  chosen.
- **Status:** validated.

### Stage (b): T14 to T19
- **Basis for all six:** the charge-interposer review tracker
  (`$REVERSE_IT_DIR/projects/vtrux/notes/charge-interposer/charge-interposer-review.md`),
  row "Vehicle frames lost at the vehicle port's mode switch", its
  requirements (a) to (f) (charge-interposer implementor, 2026-10-16, from
  IDF v5.4.1; user, 2026-10-16 and 2026-10-22), and row "A software restart
  leaves the controllers on their buses"; the interposer spec, 2.3 ("A
  switch loses no frame", "No restart leaves the vehicle-side controller on
  its bus") and 8.2 (`bridge_ok`); port plan, Layer 2, `twai_port` "Stage
  (b)". The user ruled on 2026-11-07, in the charge-interposer reviewer's
  session, that the loss is fixed at stage (b) in `twai_port`. The user
  approved the text on 2026-11-27, in the same session, after the
  gen-inhibit reviewer's read.
- **Two switch paths** (user, 2026-11-27, in the gen-inhibit reviewer's
  session): T14 and T4's teardown both stay in the port. gen-inhibit stays
  on the teardown switch.

### T14. The kept-driver switch
- **Basis:** the interposer's bench lost 1 or 2 vehicle-side frames at every
  switch of the vehicle port, in both directions: 44 over 41 switches at
  2,000 fps, and 0 of 171,810 in a control with no switches (charge-interposer
  tester, 2026-10-15). The switch was a full teardown and reinstall, the only
  route the public TWAI API offers, and it left the controller deaf for
  longer than the bus's idle gap. Requirement (c): the driver's mode is
  fixed at install (`twai.c:481`) and gates `twai_transmit` (`:666`), so a
  port installed in listen-only could never send.
- **The fallback** (user, 2026-11-28, in the charge-interposer reviewer's
  session, on the charge-interposer implementor's options for the T17
  fix): when T17's wait runs out, the frame in transmission cannot be
  removed without leaving the driver's count wrong (T17 below), and only a
  driver stop, start or uninstall resets that count. A teardown and
  reinstall needs no measurement and always reaches listen-only. Its cost,
  a discarded receive queue and a short time off the bus, comes only when
  the wait runs out. The other options were to refuse the switch, which
  can hold a port in normal mode for as long as nobody acknowledges, or
  to wait for TS = 0 (T16's, held), which never ends on an error-active
  bus where no node acknowledges (C3: gen-inhibit VERIFICATION.md 12.4,
  "The rerun on the stack fix (F5, M1-M3)").
- **Status:** validated, except the fallback: basis pending, T19's
  measurement on the S3 of how often the wait runs out.

### T15. The error counters at a switch
- **Basis:** requirement (a): the errata workaround's REC = 128 is set only
  in `twai_hal_start` (`twai_hal.c:76-85`), and `twai_hal_stop` (`:98`) sets
  it back to 0. Without the write, a controller switched through the
  registers is listen-only and error-active. Requirement (d):
  `twai_get_status_info` reads both counters as 0 while the driver believes
  it is in listen-only (`:848`). The register read after the driver's own
  listen-only start: REC 128 in 18 of 18 reads (charge-interposer tester,
  vport_bench `f404111`, 2026-10-16).
- **The last sentence** (gen-inhibit reviewer, 2026-11-27): limited to a
  port that chose T14, so gen-inhibit's counters are unchanged.
- **Correction, 2026-11-28** (charge-interposer tester's reading, checked
  by the charge-interposer reviewer): the basis above was read from
  v5.4.1. In ESP-IDF v5.4.2 `twai_hal_stop` (`twai_hal.c:94-98`) writes
  no REC; it only changes the mode to freeze it. The 0 is written by
  `twai_hal_start` in normal mode (`:87`, outside the
  `CONFIG_TWAI_ERRATA_FIX_LISTEN_ONLY_DOM` block: with the option on, in
  every mode but listen-only; with it off, in every mode), and by
  `twai_hal_init` (`:37`). The gen-inhibit reviewer checked the cited
  lines, 2026-11-28.
  The spec's "as the driver does at stop" became "as the driver does at a
  start in normal mode" (user, 2026-11-28). The written values, 128 in and
  0 out, are unchanged.
- **Status:** validated.

### T16. The switch's placement in the inter-frame gap
- **Basis:** requirement (b): `twai_ll_set_mode` needs reset mode
  (`twai_ll.h:202`), which halts a frame in transmission and misses one
  arriving, so the switch is placed in the gap, found and not assumed.
- **Held** (user, 2026-11-27): the drafted text waited for TS = 0 and RS = 0,
  bounded at 1 ms, and switched anyway when the wait ran out. If TS stays
  at 1 between unacknowledged resends, every such wait runs out. A faulty
  or full bus can also stop the gap from coming. The user ruled that the
  bound and the action on timeout wait for T13's measurements on a bus
  where no node acknowledges, on the C3 and on the S3.
- **Status:** basis pending: T13's no-acknowledge measurements on the C3
  and the S3 (T19).

### T17. Frames held at a switch to listen-only
- **Basis:** requirement (e) (user, 2026-10-16): every bridged frame the
  driver still holds at a switch to listen-only is booked toward the
  interposer spec 8.2's "bridged frame that failed to reach the vehicle",
  which also meets 2.3's "either sent or counted". With nothing on the
  vehicle segment acknowledging, the head frame retries forever and up to
  32 frames queue behind it. The teardown switch then discarded them
  uncounted (charge-interposer implementor, 2026-10-16). The interposer's
  host_bridge checks `bridge-ok-veh-failed` and `bridge-ok-switch-discard`
  are known FAILs on the baseline that the ported image must pass.
- **Counted once:** an aborted frame raises a transmit failure, so the
  switch's count and `tx_failed` would otherwise both book it.
- **The abort and the wait** (user, 2026-11-28, in the charge-interposer
  reviewer's session). Exposed by T19's run `bench_t19_78e019b8` on the S3
  (`VERIFICATION.md`, tag 2026.11.28): the switch entered reset mode with
  the head frame in transmission. The cause (charge-interposer
  implementor's reading of ESP-IDF v5.4.2, checked by the
  charge-interposer reviewer): reset mode frees the buffer with no
  transmit interrupt, and only that interrupt clears the HAL's
  buffer-occupied flag (`hal/twai_hal_iram.c:64-72`;
  `CONFIG_TWAI_ERRATA_FIX_TX_INTR_LOST` is off in the S3 build).
  `twai_clear_transmit_queue()` then sets the driver's count to 1 from
  that flag (`driver/twai/twai.c:886`), and the driver waits behind a
  frame that no longer exists until it is stopped, started or uninstalled.
  The abort before reset mode lets the transmit interrupt come. The C3
  data is supporting context only: there, an abort while TS = 1 freed the
  buffer at the end of the attempt, with no later copy (gen-inhibit
  VERIFICATION.md 12.4). One attempt at 500 kbit/s is about 276 us, so
  1 ms covers about 3.
- **Only while the driver holds a frame:** an abort raises a transmit
  interrupt, and the driver's handler asserts that its count does not go
  below 0 (`twai.c:192`). The wait also ends only when the driver holds no
  frame, which shows that its handler has run.
- **The abort again during the wait** (user, 2026-11-29, in the
  charge-interposer reviewer's session, on the charge-interposer
  implementor's design point): on the S3, an abort issued while TS = 1 had
  no effect in 6 of 78 trials of T13's `contend` phase (run
  `bench_probe_35b59913`) and 8 of 78 (run `bench_probe_deaf269f`); the
  frame stayed in the buffer. With one abort, each such case would run out
  the 1 ms and fall back to a teardown. In the `retry` phase, which aborts
  again at each read with TS = 0, every trial's frame was removed, 78 of
  78 in each run (`VERIFICATION.md`, both T19 entries of 2026-11-28). The
  phase's cleanup, a single abort of the follow-up frame, still left the
  driver holding a frame after 5 ms in 6 and 7 of 78; T14's fallback
  covers that case, and the re-run on the fix counts the fallbacks. The loop
  is gen-inhibit spec 5.2 item 4's, so both projects rest on the same
  measured behaviour. On a bound reached, gen-inhibit keeps trying on later
  passes; the switch cannot wait, so it falls back (T14).
- **Correction to "Counted once" above, 2026-11-28:** an abort sets
  Transmission Complete Status (`hal/esp32s3/include/hal/twai_ll.h:258-262`),
  and the driver reports a transmit success whenever that bit is set, with
  no failure counted (`twai.c:183-187`). The C3 measured this for an
  awaiting frame: removed, never on the wire, reported as a success
  (2026-09-27, `txabort_full.json`; supporting context). So the driver's
  report cannot tell a sent frame from an aborted one. The port decides
  from the buffer state the abort met, and a frame it cannot decide on
  counts as removed. A frame that completes between the port's read of
  the driver's count and the queue clear is one such case: the driver
  does not report how many frames its clear removed. Each errs toward "a
  bridged frame that failed to reach the vehicle", never the reverse
  (user, 2026-11-28).
- **A known limit: a failed attempt at TEC 0** (user, 2026-12-01, in the
  charge-interposer reviewer's session):
  - **The rule:** since `0ea27b74`, a head frame in transmission also
    needs the transmit error counter (TEC) to have fallen or stayed at 0
    before it counts as sent. A success lowers TEC by 1, to no less
    than 0. A failed attempt raises it by 8.
  - **What exposed the need for TEC:** T19 run `bench_t19_f5e2b589`,
    switchloop-noack (`VERIFICATION.md`). Over 20 switches whose head
    attempt nobody acknowledged, the driver counted 1 bus error, while
    TEC rose by 8 at each.
  - **The limit:** some failed attempts leave TEC as it was, such as a
    stuff error during arbitration (ISO 11898-1). If TEC is 0 and the
    driver counts no bus error for such an attempt, the frame counts as
    sent, although it never reached the vehicle. This errs the other way
    from the item above.
  - **Why it stays:** at TEC 0 a success leaves the same register state.
    Counting those frames as removed would count most sends on a healthy
    bus as failed.
- **The wait is for an empty buffer as T8 has it** (user, 2026-12-31, Q201):
  the driver can hold no frame while an aborted frame is still going out, and
  reset mode would cut that frame.
  - **The state is not new** (charge-interposer reviewer, 2026-12-31): the
    X2's T19 run `bench_t19_843558ae` entered reset mode with TBS = 1 and
    TS = 1, in `held` and in the first switches of `switchloop-noack`.
  - **No wait if no frame was sent since the install:** TS = 1 then means that
    the controller waits for an idle bus.
- **Status:** validated for the frames queued behind the head; basis
  pending for the abort and the wait: T19's no-acknowledge measurement on
  the S3, of what an abort does during an attempt. Also not measured: how
  long TS stays 1 after such an abort with no acknowledge. The interposer
  repeats T19's `held` and `switchloop-noack` before its next re-pin.

### T18. The bus-error count is exact up to the switch
- **Basis:** requirement (f) (user, 2026-10-22, from the interposer's
  powerup-round-noack run): the vehicle-side error count books every bus
  error up to the switch, including one raised after the loop's last alert
  read. On the kept-driver switch the latched alert survives, since nothing
  uninstalls.
- **Limited to T14** (gen-inhibit reviewer, 2026-11-27): the teardown path
  is unchanged.
- **Status:** validated.

### T19. T8 and T12 on the S3
- **Basis:** T8 and T12 report "not supported" on any chip with no measured
  file, so `shared/restart_guard` does nothing on the X2, and the
  interposer spec 2.3 restart requirement is unmet there. The implementor's
  reading of IDF v5.4.1 (2026-10-16, not measured): on the S3 a software
  restart leaves TWAI on the bus at half rate. T12's validation names this
  measurement as the interposer's stage (b) work.
- **A serial command:** the X2 runs no WiCAN web server, so `shared/wican`
  W8's URI hook does not exist there.
- **The no-acknowledge modes** (charge-interposer reviewer, 2026-11-27, on
  the gen-inhibit reviewer's question): T16's wait and T17's abort depend
  on what TS reads between resends on the S3.
- **Status:** validated.

### T20. A forced fallback, for measurement
- **Basis:** user ruling, 2026-12-03, on the charge-interposer reviewer's
  draft. The interposer's spec 2.3 watchdog time must be longer than the
  bridge loop's longest legitimate pass, and a T14 fallback is one such
  pass. The interposer's bench cannot cause one: `switch_fallbacks` was 0
  in every run. The interposer's implementor found no way to force it from
  outside the port.
- **Counted apart** (T7), so a forced fallback is never read as a real one.
- **Status:** validated.

### T21. No recovery by the port's own fallback
- **Basis:** user ruling, 2026-12-04, on the charge-interposer reviewer's
  draft. The interposer's spec 2 B-7c keeps its vehicle port bus-off until
  the board restarts, with recovery set to never (T2). The interposer's
  implementor found the gap (2026-12-04): if the controller goes bus-off
  during T17's 1 ms wait, T14's fallback tears the driver down and installs
  it again, and that recovers the port, which no project asked for.
- **Narrowed to the fallback** (user, 2026-12-04, on the gen-inhibit
  reviewer's objection): gen-inhibit also sets recovery to never, and its
  re-arm after a bus-off is a teardown and install it asks for (its spec 7),
  sometimes with a T4 mode change. A first text that refused every reinstall
  of a bus-off port would have broken that. The interposer keeps "until the
  board restarts" by requesting no switch or reinstall while its vehicle
  port is bus-off (its spec 2, B-7c).
- **Status:** validated.

### T22. The driver is installed on the CAN core
- **Basis:** user, Q165, 2026-12-29, in the gen-inhibit reviewer's session,
  for `shared/boards` B12.
- **Reading** (ESP-IDF v5.4.2, `esp_hw_support/intr_alloc.c`):
  `esp_intr_alloc()` gives the interrupt to the core that calls it, and
  `esp_intr_free()` runs on the interrupt's own core, through an IPC call if
  needed.
- **Pinned, not "running on"** (charge-interposer reviewer, 2026-12-29): a
  task with no affinity could pass a check of the running core, and move
  before the interrupt is allocated.
- **The check before the teardown** (the same): T4 and T14's fallback tear
  down first, so a refusal at the install would leave the port down.
- **No abort and no record** (the same): a refused caller runs beside the
  port's owner.
- **The setup and a change while the driver is down are not checked** (the
  same): `slcan_can1` sets the port up from `app_main` on core 0 and installs
  from its task on core 1.
- **Both projects' own installs** are on their CAN task. The X2's bridge
  passes the check by reading (charge-interposer reviewer, 2026-12-29).
- **Status:** validated.

### T23. An abort in the arbitration field, for measurement
- **Basis:** user, Q199, 2026-12-30, in the gen-inhibit reviewer's session.
  The user asked for a test that proves gen-inhibit's abort loop (its spec 5.2
  item 4) on the hardware, for the two reactions of the chips.
- **Why a switch:** T8 reads the state and issues the abort in one critical
  section. So the controller has almost no time to enter arbitration between
  the two, and normal traffic seldom shows this case.
- **What T13 shows, and what it does not:** its probe has its own loop, and
  its first abort ignores TS. On the WiCAN Pro, 11 of the 78 first aborts of
  that loop landed at TS = 1, and each removed the frame (2026-12-29). The
  probe does not run the project's scheduler, its queue or its counts.
- **The time to a free buffer, seen only at the project's calls**
  (gen-inhibit implementor, 2026-12-30): a loop of the port's own would change
  the timing that the test measures. The error is on the safe side for a
  limit. The stimulus must keep the bus busy after the abort, so that the
  project's next call comes soon.
- **A teardown drops an open time** (gen-inhibit implementor, 2026-12-30):
  if not, the first frame after a mode change would give a false longest time.
- **The reactions are not one per chip:** an abort at TS = 1 had no effect in
  7 of 8 trials on the C3. On the ESP32-S3 both reactions were seen: on the
  WiCAN Pro it removed the frame in 11 of 11, and on the X2 it had no effect
  in 6 of 78 and 8 of 78 trials of the `contend` phase (T17 above). Why the
  two boards differ is not known.
- **Only the first abort for each frame:** if each abort waited for TS = 1,
  the loop would seldom free the buffer on the C3, and its second abort is
  what the test must show.
- **What the call returns** (charge-interposer reviewer, 2026-12-30):
  gen-inhibit's scheduler counts a command, and knows that one is under way,
  only when the call returns "awaiting".
- **No abort with a free buffer** (the same): the driver's handler asserts on
  its count (T17 above, "Only while the driver holds a frame").
- **What this build cannot measure** (the same): interrupts are off during the
  wait, so its reply times and receive losses are not the product's. The wait
  also counts towards the project's own limit for its loop.
- **Status:** validated.
