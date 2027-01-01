# Generator inhibitor (WiCAN): validation evidence

Why each requirement in `SPEC.md` is written as it is: the measurements,
readings, corrections and user rulings behind it. Test evidence, that a
commit meets the spec, is in `VERIFICATION.md`. Entries are keyed by
`SPEC.md`'s section numbers.

Moved from the spec in reverse-it on 2026-11-07, as a move only (review
tracker C6-C6c): the text below is the spec's own, taken out of the
requirements and grouped under the requirement it explains.

**Where things are.** `notes/` below is
`$REVERSE_IT_DIR/projects/vtrux/notes/`. The review tracker is
`notes/gen-inhibit-review-2026-09-22.md`; review item ids (A1, B3, ...)
are its sections. The working log, `notes/gen-inhibit-wican-firmware.md`,
is a record: the narrative of how the early results were obtained. The
measured constraints and the laptop tool's lessons are in
`notes/gen-inhibit-truck-tests.md`. Commits named below are of this
project's branch (`gen-inhibit/main`, or `gen-inhibit/rollback-fix` before
it was renamed 2026-10-12) at the time.

**Status** of each entry is *validated* or *basis pending*, with what is
missing.

## The document

- **History.** Revised 2026-09-24 from the external review (the tracker):
  the PASSIVE mode, the contactor-gated SoC rule, the explicit arm-gate
  signal list, stale-signal aborts, the on-wire transmit-failure
  definition, the no-other-transmitter rule, and the emulation and test
  requirements. Each changed passage named its review item, kept here.
  Converted from the working log.
- `plans/gen-inhibit-esp-firmware.md`, the pre-spec findings document, was
  deleted 2026-09-17 as implemented or skipped. Its still-live parts were
  folded into the spec first: the rig-fidelity requirements and the
  measured-stimulus proposal into section 12.2, the key-off-versus-we-broke-it
  reporting lesson into section 7, and its two unanswered questions into
  section 14. Everything else it held is either satisfied by the spec or
  recoverable from `notes/gen-inhibit-truck-tests.md`, which was its own
  stated source.
- **Moved into git** 2026-11-07 (user, tracker C6, C6a', C6b, C6c, and the
  row "The spec move into git, how"). Cleaned up first, per C6: the
  device's id and the pointer to the backup of its configuration, which
  holds credentials, are not carried into git; both stay in SeaDrive.
- **Seven stale passages fixed after the move** (user, 2026-11-07, the same
  tracker row, F1-F7), found in it and moved word for word first: the
  latches of sections 6, 7 and 12.1 named a reboot as their only clear,
  where 7.1 decision 5 has a key-on clear them too; 6.4 and 7.1 pointed at
  the reverse-it schema copy and called the 6.3 flag bit unallocated;
  section 10's table lacked `0x7F9` and its 2026-09-24 additions read as
  still to come; 12.3 counted four parts of five; section 13 sent findings
  to the working log, a closed record.

### The firmware base
- **Basis:** v4.21 exists and was rejected on 2026-09-19, because it fixes
  none of the defects in section 9, leaves ~46 KB of OTA slot, and resets
  device configuration on update. The branch was renamed
  `gen-inhibit/main` 2026-10-12 (user); it was `gen-inhibit/rollback-fix`.
- **Status:** validated.

## 1. Purpose

- **Basis:** the laptop implementation proved the inhibit on the truck on
  2026-09-06: against a commanded 1736 counts the inverter's feedback never
  exceeded 18, the engine turned 0.0 rpm, and it started within seconds of
  a scheduled disarm.
- Goal 4 is the reason the firmware work started with rollback rather than
  with the inhibitor.
- **One name for the controller, VCM:** added 2026-12-28 (user, Q139). Two
  places in the spec that said VCU (6.3 and 7.1) say VCM. No requirement
  changes.
- **Goal 2 and the engine monitor module:** user, 2026-12-29, Q167. The module
  gives the WiCAN Pro torque authority (user, 2026-12-28, Q124), which the
  inhibit must not have. The inhibit and the module are independent in the
  code and linked only in practice (user, 2026-12-28, Q140), so their own
  conditions keep them apart, and the intercept's refusal is only a backstop.
- **Status:** validated.

## 2. Target, and why recovery dominates the design

- **The board on hand** reported `fw_version 4.13` and
  `hw_version WiCAN-OBD` when the spec was written (its device id is kept
  in SeaDrive). The C3 was chosen deliberately: dedicating the cheaper
  board to one fixed job frees the Pro for general work.
- **Why USB is the net.** MeatPi document no factory reset and no safe mode
  for the non-Pro board, and the product has no exposed USB port. On that
  reading an image that boots but fails to bring up its network stack is
  unrecoverable without opening the case, and bootloader rollback is the
  only automatic way back. That reading held until 2026-09-10, when the
  case was opened and a USB port was found: the board has one, only no
  cable was shipped.
- **Why rollback is kept:** recovering a silent device costs a drive home
  and a bench session, and until someone notices, the inhibit is not
  running.
- **Why a USB-flashed image is not armed for rollback:** USB is the net for
  USB-flashed builds, and arming rollback on them would risk a boot loop.
- **Not carried into git** (C6): the recovery inventory's row for the
  device's configuration and status backup, which holds WiFi and MQTT
  credentials. It stays in the reverse-it spec's history.
- **The WiCAN Pro as a second target:** user, 2026-12-28 and 2026-12-29. The
  WiCAN OBD stays on the truck, and the Pro comes to the bench with the port
  and the engine monitor (Q115 to Q117). One project builds both, because a
  separate branch or folder would make every fix twice (Q155). Changes after
  the split reach the OBD only if wanted (Q146, 2026-12-29). The text, with the
  per-board rule for tests and the separate clearance for mode 3: Q166.
- **Status:** validated.

### 2.1 Power on the truck
- **Basis:** added 2026-10-12 (user). USB not connected on the truck, and
  the DC-DC holding 12 V at about 14 V with HV up: user, 2026-10-09.
- **The supply line:** corrected 2026-12-10 (user, Q56). In the first
  parked truck session (autopassive image, 2026-12-10) the device was first
  wired to a line that stayed on while the truck slept: its uptime ran on
  through two sleeps, and with no other node on the bus it retried one diag
  page for 67 s and for about 6 min. The user moved it to the harness's
  cigarette-lighter power, the line of the head unit's IGN input, as first
  planned. On that line (truck session's witness, a listen-only Ixxat):
  - at 3 cold wakes the device's first diag page came 0.415 s after the
    truck's first frame;
  - at 2 sleeps the device's last diag page came 0.40 s and 0.455 s before
    the truck's last frame, with no retries.
  Records: reverse-it `projects/vtrux/notes/artifacts/gen-inhibit-truck/`
  (its README, the 2026-12-10 truck session).
- **Status:** validated.

## 3. Modes and ownership of the bus

### The worker's priority
- **Basis for 21:** user, 2026-12-31, Q208: "yes let's change the priority".
  At 18 the worker took turns with lwIP's TCP/IP task. On the bench WiCAN OBD,
  with the status page read all the time, the longest `decide` time was over
  the limit of 1600 us (12.3): 2033 us in a replay on `1224d067`, and 1793 us
  in the "wins" run on `a309c337`. No answer was lost or late.
  - **The same code at 21** (trial `23654687`, which is `a309c337` with only
    the priority changed), 2026-12-31: 483, 529 and 592 us in three replays.
    At 18 the same three replays gave 1538, 1578 and 1539 us. "Wins" gave
    660 us in place of 1793 us.
  - **The cost:** a status page takes about 5 ms longer, 33 ms in place of
    28 ms (median).
  - **Why 21:** 20 is ESP-IDF's event task, and 19 is the task that does a
    phone's WPA3 join. 22 is `esp_timer` and 23 is the WiFi driver.
- **Before that, 18:** left as is (user, 2026-10-10): on the bench INHIBIT
  dropped no frames under a WiFi flood, on entry into live traffic, or over
  300 s. No run from then on the WiCAN OBD with the status page read all the
  time was found.
- **The WiCAN Pro's two cores:** user, 2026-12-29, Q156, Q161 and Q165. The
  reasons are in `shared/boards/VALIDATION.md` B12. Measured on the bench Pro,
  2026-12-29, with web traffic all the time: the longest `decide` time was
  283 us with two cores and 1771 us with one.
- **Status:** validated.

### The mode table and RESPOND
- The `0x7F0` probe's layout is published in the schema doc (user,
  2026-10-12).
- **`offset_us` above 4000 is rejected** because a probe scheduled beyond
  the shortest observed VCM inter-frame gap (4.69 ms) would land after the
  next genuine frame and make the measurement meaningless.
  - *After the gap correction of 2026-12-27 (section 5):* the cap stays at
    4000 us (user, Q111c, 2026-12-27: "no change"). The shortest gap is
    now 3.97 ms, so an offset from 3.97 to 4.0 ms lands late only at a gap
    under 4.0 ms: 1 of 1,319,697 measured gaps. The witness's late-probe
    rule flags such a probe.
- **Arming brings the bus up itself:** this removed the original soft-lock
  where arming an idle device left the worker busy-waiting on
  `ESP_ERR_INVALID_STATE` at priority 18 and starved httpd.
- **Status:** validated.

### A mode change takes effect at once
- **Basis:** added 2026-10-10 (user). Before this, the idle worker checked
  for a mode change every 50 ms, and the driver started receiving before
  the worker looked. About 120 frames arrived for the 64-deep queue on
  every re-arm from OBSERVE, and on 1 in 5 entries from OFF (review
  tracker, re-arm stale frames).
- **"At the next frame" became "between frames, before the setter replies,
  with no backlog"** on 2026-11-19 (user). On the full replayed bus, frames
  are about 0.44 ms apart, so judging the exact frame took timing the
  request's arrival on the air, which needed a Wi-Fi capture (B11raw).
  madhouse-debian has no Wi-Fi adapter. What the requirement exists for is
  the polling delay and the stale backlog above. The request-to-reply
  window bounds the first, and the witness and the receive queue show the
  second.
- **Status:** validated.

### The worker makes every mode change
- **Basis:** added 2026-10-16 (user). Why: on `c6fdab5` the setter ran in
  the httpd task and reset the scheduler and the core while the
  higher-priority worker could wake on a frame part-way through, and the
  quiesce wrote the mode and its flags from the caller's task the same
  way. The 1 s rule (user, 2026-10-16) replaced "The setter waits at most
  1 s".
- **Status:** validated.

### No restart leaves the controller on the bus
- **Basis:** added 2026-10-13 (user). On the ESP32-C3 a software restart
  resets only the CPU, and a running controller keeps going at half its
  clock until the bootloader restores it. On the bench without this, each
  live restart put 107-139 error frames on the bus, destroyed replayed
  frames and drove the replaying adapter bus-off (2026-10-12). With it, on
  the trial build `089cd21`, 6 of 6 live restarts (3 reboots, 3 crashes)
  put 0 (2026-10-13).
- **Context, a known limit:** resets that bypass software (watchdog final
  stages, brown-out, power loss) are read as resetting the controller too,
  which is not measured. What they put on the bus is measured with the
  power cut in 12.4's auto-arm row (VERIFICATION.md 12.4: armed after the
  new boot, never live, 0 device 0x051).
- **A brown-out reset is not a software restart:** added 2026-12-08 (user,
  Q39). The gate review of 2026-12-08 (finding F8) read that the brown-out
  handler resets the chip through the ROM directly, without the restart
  guard. The tester's brown-out measurement on 2bb236c4 (Q40, user,
  2026-12-08; reverse-it `runs/brownout_20261208.md`, tool
  `gen-inhibit/tools/bench/brownout_sag.py` at gen-inhibit/main `25e10584`),
  with the device live in INHIBIT on the replay:
  - 5 slow sags (0.1 V steps of 1.78 s from 12 V): the chip reset at
    5.8-6.4 V at the supply output; `reset_reason` read POWERON every time,
    never BROWNOUT;
  - the witness saw 0 error frames in 358,740 frames, none within 2 s of a
    reset, and 0 device frames from each reset to the step back to 12 V;
    after each boot, mode 0 and no device `0x051` or diag;
  - at 5.8-5.9 V the chip reset 7 or 8 times in a 5 s hold;
  - 16 dips to 6.6-10 V for 0.27 s and 1.0 s: 15 stayed live with every
    `0x051` answered; one 6.6 V, 1.0 s dip reset (POWERON), and its repeat
    did not.
  So on this unit a sag reaches the chip as a power-on reset, not as a
  brown-out reset. Limits: one board, one supply; the voltage is the supply
  output, read once per step.
- **Status:** validated.

### The device causes no error frame by its own start or stop
- **Basis:** user, 2026-12-30, Q195, after the error frames at an arm on the
  WiCAN Pro (12.4 below, Q192). Until then the spec had only a test for each
  case: a restart, and a disarm.
- **The two exceptions** were already approved: resets that bypass the
  software (Q39, 2026-12-08; `shared/restart_guard` G2), and the 1 ms limit
  of the wait (F5, 2026-12-08; `shared/twai_port` T12).
- **Tests:** the 12.4 rows "No error frame at an arm", "A disarm waits for
  the frame on the wire" and "no error frames at a restart".
- **Status:** validated.

### OBSERVE is silent in hardware
- **Basis:** rewritten 2026-09-24 (review B1). The earlier text described
  an application-silent OBSERVE with diag on top, which the firmware
  stopped doing on 2026-09-19.
- **Why standby is not a silent tap:** on the MCP2561/2 the STBY pin
  disables the receiver too.
- **Status:** validated.

### 3.1 PASSIVE
- **Basis:** added 2026-09-24 (review B1). There was no mode that watches
  the truck and still reports its reasoning on the wire: OBSERVE is
  deliberately mute, and RESPOND emits a `0x7F0` after every `0x051`.
  PASSIVE fills that gap.
- **The would-transmit count resets on every arm:** added 2026-10-12
  (user); it had counted since boot across every arm.
- **Status:** validated.

### 3.2 No other transmitter
- **Basis:** added 2026-09-24 (review A3). The hazard this closes,
  measured in the code 2026-09-22: an SLCAN `C` (close) called
  `can_disable()`, which quiesced the worker and forced mode OFF with no
  event and no diag, disarming an auto-armed truck unit for the rest of the
  power cycle; common SLCAN clients send `C` when they open a session.
  Loopback (`Y`) also made client-sent frames self-received by the worker,
  which would have answered an injected `0x051` as if it were the VCM's.
- **The SLCAN switch:** added 2026-10-29 (user).
- **Only `gen_inhibit` and the OTA handler change bus state, in every
  mode:** added 2026-10-16 (user). The other callers, on the 2026-10-16
  audit of `65e9446`: the boot-time bus enables for the RealDash, ELM327,
  AutoPID and MQTT protocols, MQTT's `can_enable()` before a transmit, and
  the ELM327 `ATSP` protocol switch and its receive-queue flush (which ran
  even while armed). The build switches: added 2026-10-16 (user).
- **The abort probe's exemption:** `twai_port`'s test app from port step
  1c; before it, `gi_txabort_probe.c`.
- **Arming after the boot-time configuration:** added 2026-10-16 (user).
  On `65e9446` an auto-arm build armed before it and installed with the
  stock defaults (500K, not listen-only), which match this device's
  configuration only by coincidence.
- **The bus settings are fixed, not configured:** changed 2026-12-08 (user,
  Q39). The gate review (findings F3 and F6) found that nothing held the
  stored `can_datarate`, `can_mode` or `wifi_mode`: the config page sets
  them in mode 0, and the status page does not show the bit rate. A stored
  rate other than 500K makes PASSIVE an active node at the wrong timing on
  the powertrain bus. A stored "auto" (value 11) made the next enable read
  past the 11-entry timing table (`shared/can_port/can_stock.c`). Fixing the
  settings in gen-inhibit removes both. `wifi_mode` AP was already required
  (section 8); the review found nothing that held it.
- **Refusals counted:** changed 2026-10-12 (user). It previously said
  "logged", but every log is muted after boot, so nothing recorded a
  refusal.
- **Status:** validated.

### 3.3 Hooks into the shared stock code
- **Basis:** added 2026-10-29 (user), port step 1a, moving the stock code
  into `shared/wican`; the move changed none of the rules the hooks carry
  out, and the refusal bodies were unchanged by it. The CAN port: port
  step 1b (user, 2026-10-31), including the bring-up failure rule.
- **Corrected 2026-11-26 (user, tracker F1):** the CAN port's mode outside
  OBSERVE read "normal otherwise". It now reads "the stored `can_mode`
  otherwise (3.2)", as section 3 and 3.2 already said. An adversarial
  review found the difference. The reason: a device configured as silent
  stays silent and cannot inhibit, which fails safe.
- **Status:** validated.

### 3.4 Modules and the shared part
- **Basis:** user, Q205, 2026-12-31. The user's words: *"make sure the project
  is roughly modular enough that the charger interposer could just be another
  module and also that the gen inhibit could theoretically run on the charger
  interposer board through the same modularity level"*.
- **When the code follows:** before the WiCAN OBD's final bench run for the
  truck (user, Q206, 2026-12-31), so that the run is made once.
- **What the code had on that day,** by reading. The decision code of the
  inhibit, the engine monitor and the charge interposer already takes a frame
  and a time and returns frames. The code around it does not: it has one CAN
  port, and it names the engine monitor in 19 places. The two projects send in
  different ways: one frame at a time with an abort, and a driver queue.
- **Why one sender for each port:** an answer to `0x051` must not wait behind
  another module's frames (section 5).
- **Why only the X2 can carry the interposer:** each WiCAN board has one CAN
  port in `shared/boards`, and the X2 has two.
- **Status:** validated.

## 4. The inhibit frame

- **Basis:** the encoding is settled by three independent sources: the DBC
  (`vtrux-powertrain-experimental.dbc`, in reverse-it's
  `projects/vtrux/`), the truck-validated `inhibit.py` in
  `payload_mode=mirror`, and 18k real frames decoded with cantools
  (`notes/artifacts/gen-inhibit/zero_torque_confirm.py`).
- **Stealing the counter:** the truck experiment confirmed the mechanism
  works whatever the GENE MCU's exact rule.
- **Status:** validated.

### 4.1 B0 is held at the engine-off state

- **Changed 2026-09-19.** B0 was previously mirrored from the VCM, which
  is what the truck test used. It is now held at `0x08` for the duration of
  the inhibit. B3/B4 are still mirrored.

B0 is not in the DBC and is not a confirmed signal, so it was surveyed across
every log in `projects/vtrux/logs/` before changing anything
(`notes/artifacts/gen-inhibit/gen_state_byte.py`; counts in
`gen_state_byte_b0scan.txt`, the analysis below in
`gen_state_byte_outliers.txt`).

**B0 takes at least three values, not the two previously recorded:**

| B0 | frames | logs | commanded torque | HCU/inverter state (`0x053`) |
|---|---|---|---|---|
| `0x10` | 5,566,745 | 67 | zero in 100 % | **SHTDWN**, 99.0 % |
| `0x08` | 2,685,364 | 69 | zero in >99.99 % | OPERATIONAL, 96.6 % |
| `0x0B` | 1,402,293 | 24 | nonzero in ~99.5 % | OPERATIONAL, 100 % |

`0x10` dominates charging and export sessions and maps to the shutdown state of
the `0x053` state machine (INIT / STBY / ACTIVATION / DEACTIVATION /
OPERATIONAL / FAILURE / SHTDWN / WAIT4COOLING / PWR_OFF_RDY). That
correspondence was checked on a log where the GENE family is present and
talking, because a capture taken with the generator-inverter fuse pulled shows
no GENE traffic for an unrelated reason and would have produced a false
conclusion.

`0x053` separates `0x10` from the rest but **does not separate `0x08` from
`0x0B`** -- both read OPERATIONAL. The difference between them is inside that
state, and it is visible in power rather than in any status field.

- *Corrected 2026-12-28 (user, Q121):* the state bits (OperationState, B0
  bits 0-3) do not separate them, but the mode bits (OperationMode, B0 bits
  4-6) do. In 222 of 222 start requests on the truck (2026-09-06,
  2026-12-13 and 2026-12-15), they read 0 where `0x08` was in force and 3
  where `0x0B` was. They follow our frame's B0 where we answer, and the
  VCM's where we do not. Record: `shared/models` `gene/gene.md`, check C5,
  tag `2026.12.28.2`. `0x053` is the generator inverter's own frame: it is
  absent with the inverter's fuse out.

**Why holding `0x08` is specified.** Three measurements together:

1. **The VCM never sustains `0x0B` with zero torque.** Across the logs
   examined, the longest such run is **0.19 s** -- it is a transition the
   command passes through, not a state it rests in. The `(0x08, nonzero)`
   outliers are the same thing in the other direction, a handful of frames out
   of hundreds of thousands.
2. **The only sustained `(0x0B, zero torque)` anywhere in the corpus is our own
   inhibit.** In `truck_real3` it ran for **58.7 s** across 4,123 frames, all
   of them ours.
3. **The inverter draws power throughout it.** `gen_power` on `0x598` over that
   same window:

| window | gen_power |
|---|---|
| before arming, B0 `0x08`, engine off | median **-0.01 kW** |
| during the inhibit, B0 `0x0B` mirrored | median **-0.11 kW**, excursions to **-2.89 kW** |
| after disarm, engine running | median +1.93 kW |

Mirroring `0x0B` therefore leaves the inverter energised and consuming roughly
ten times the standing draw of the true engine-off state, for as long as the
inhibit is held, with multi-kilowatt excursions. Commanding zero torque in a
state whose meaning is "generator active" is not the same as the generator
being off, and the power figure is the evidence that it is not.

Holding `0x08` asks for the state the truck itself uses whenever the engine is
off and no torque is wanted, which is what the inhibit is trying to imitate.

**What this does not have behind it.** The truck test that produced
`INHIBIT HELD` mirrored B0. Holding `0x08` is a change to the one configuration
proven on the vehicle.

**Two risks remain and neither can be closed on a bench**, because the bench
has no VCM and no inverter:

1. whether a real VCM raises a fault when commanded to the engine-off state
   while it is mid-crank-request;
2. whether the stolen counter still causes the VCM's own frame to be rejected
   when B0 is held rather than mirrored. What the VCM *does* about it is a
   truck question.
   - *Answered on the truck, 2026-12-28 (user, Q121):* yes. In 208 starts
     blocked with B0 held at `0x08` (2026-12-13 and 2026-12-15), the VCM
     commanded 1736 to 1842 counts of crank torque. The inverter's torque
     (`0x471`) stayed at a mean of -0.5 to 2.4 counts and a peak of 0 to 28.
     A receiver that took the VCM's frame would have shown up to 1703
     counts. Record: `shared/models` `gene/gene.md`, check C1, tag
     `2026.12.28.2`. Check C5 supports it: `0x053`'s mode bits read 0, the
     `0x08` value, throughout.

- **Status:** validated for holding `0x08` over mirroring. Risk 2 is
  answered on the truck (above). Risk 1 is open and is a truck question.

## 5. Transmit strategy and timing

### Reactive trail and the deadline
- **Basis:** the reactive trail matches the truck-validated tool. The
  4.69 ms is the minimum VCM `0x051` inter-arrival measured on the truck
  (range 4.69-16.4 ms, median 9.4-10.5 ms, counter `+1` 100 % of the time,
  unchanged across an engine start).
  - *Corrected 2026-12-27 (user, Q111a):* 4.69 ms was the shortest gap in
    a window of about 7 s around one engine start in `truck_passive1`. That
    whole capture's shortest gap is 4.090 ms. The truck PASSIVE night of
    2026-12-27 found gaps down to 4.133 ms, which raised Q111.
  - *The new basis:* a sweep of every `0x051` gap in the truck captures
    timestamped in hardware (Kvaser `truck_passive*` and the Ixxat truck
    witnesses, 2026-09-06 to 2026-12-27): 1,319,697 gaps.
    - The shortest is **3.97 ms** (3.972 ms), in
      `witness_20261210T213651.asc` at +360.409 s, after a gap of
      17.594 ms.
    - 438 gaps are under 4.69 ms, 166 under 4.5 ms and 1 under 4.0 ms.
    - 437 of the 438 follow a gap of 12 ms or more (11.9-18.7 ms): one
      late VCM frame, then the next on schedule.
    - Once, on 2026-12-13, three short gaps came within about 1.1 s
      (`witness_20261213T202219.asc`: 4.006 ms at +969.843 s, 4.033 ms at
      +970.843 s and 4.100 ms at +970.943 s).
    - Gaps of up to 18.7 ms come before short ones, so 16.4 ms is not the
      longest gap.
    - The archive's host-timestamped logs cannot resolve gaps at this
      scale, and the captures with the laptop tool sending `0x051`
      (`truck_real*`, `truck_nofuse_*`) are not clean truck data.
  - The record:
    `$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/vcm_0x051_gaps/phase4_report.txt`,
    with its scratchpad and data in the same folder.
- **Status:** validated.

### The IRAM interrupt option
- **Basis:** measured with the flash and IRAM builds, the flash build's
  tail sat inside the IRAM build's own spread: the busy-WiFi tail is
  scheduling contention with WiFi/lwIP, which an IRAM ISR does not
  address. It *would* matter while flash is written with the cache off,
  which is why section 9.3 refuses OTA while armed instead.
- **Status:** validated.

### The design case and the armed rate
- **Basis:** the design case is the user's, 2026-09-26. ~2386 frames/s is
  from a full-bus truck capture, 2026-09-26, so section 9.3's ~2250 is
  about 6 % low rather than high.
- **Status:** validated.

### The hazards 5.1 fixes
- **Receive loss.** The driver's default RX queue is 5 frames deep behind an
  accept-all filter. At truck load (~2250 frames/s, section 9.3) that is
  ~2.2 ms, against a measured worst WiFi-preemption delay of 2.39 ms, the
  figure `WORST_PREEMPT_US` stands for. A dropped `0x051` is an unanswered
  one: the inverter acts on the VCM's torque for that slot.
- **Transmit ordering.** The controller has one TX buffer and the driver
  queues first-in-first-out, so a diag frame (the lowest priority on the
  bus) sitting in the buffer waiting for an idle bus delays an inhibit
  `0x051` queued behind it.
- **The E4 load model confirmed both hazards** (2026-09-25): at the measured
  worst preemption the 5-deep receive queue loses about one frame -- roughly
  one time in twenty the VCM's `0x051` -- and a diag page queued ahead of an
  inhibit delays it (`tx_behind` = 2). An intermittent unanswered frame is
  the kind that gets attributed to anything else.
- **Status:** validated.

### 5.1 The fix
- **Basis:** specified 2026-09-26 (user).
- **Item 1, the queue depth.** Changed 2026-09-26 (user): it was "at least
  32". 32 met the 3x margin against 2.39 ms, but a device-side stall of at
  least 6.8 ms was later seen under a WiFi flood (full-bus truck replay,
  2026-09-26, on `debfeca`). That is outside the design case, and 64 costs
  about 1 KB of RAM. This is the remedy that makes the margin positive
  rather than smaller: WiFi/lwIP preemption blocks the *worker task*, not
  the TWAI interrupt, which keeps moving frames from the controller into
  this queue, so the queue is the buffer that has to cover preemption x
  frame rate. Corrected 2026-09-27 (user): the device detects lateness
  itself only when the receive queue is empty at that moment.
- **Item 2, no filter narrowing.** Narrowing cannot close the hazard on its
  own -- the IDs that remain still fill a 5-deep queue in ~2.5 ms -- the
  C3's single/dual filter masks cannot express the core's ID set exactly,
  and a mask that drops one of those IDs fails silently (a device that
  never goes live, or trips stale).
- **Item 3, no flash write while owned.** `CONFIG_TWAI_ISR_IN_IRAM` stays
  unset (section 5), so while the flash cache is disabled for a write the
  TWAI interrupt cannot run and the controller's small hardware FIFO -- a
  few frames, ~2 ms at truck load -- is the only buffer; a deeper software
  queue does not help. Section 9.3 already refuses OTA while armed for this
  reason. OTA is not the only flash writer: audited 2026-09-26, the HTTP
  handlers `store_config`, `store_canflt`, `store_auto_data`,
  `store_car_data` and `upload_car_data` all write SPIFFS files.
  **2026-11-16 (user):** the two `car_data` handlers are no longer in
  gen-inhibit's build: `shared/wican` W7 (user, 2026-11-07) registers them
  only with AutoPID on, which gen-inhibit leaves off (3.2), so 12.4's row
  checks that each answers 404 in every mode instead of 403.
- **Item 3, writes after an arm and before going live:** added 2026-12-08
  (user, Q43). The gate review of 2026-12-08 (finding F4) found that an
  auto-arm build arms inside `gen_inhibit_init()`, before `wican_start()`,
  and that two flash writes come after it: the health gate's mark-valid on
  the first boot after an OTA (`shared/web_ota` `ota_health.c`; its
  rollback write on failure), and the radio calibration store
  (`wifi_network.c`). The mark-valid cannot move before the reboot: only
  the new image, after it has run, can show it works. So the writes are
  allowed while armed and not live, and gate condition 10 holds the device
  back from going live until they are done. A normal boot has neither
  write, so it goes live as before.
- **Item 3 on the WiCAN Pro** (measured on the bench, 2026-12-29): one sector
  erase takes 10.6 to 12.2 ms, and the worker's longest gap was 12.6 ms. The
  second core does not help, because a flash write stops both. So the rule
  stands for the Pro too. The spec gives no figure for the device's behaviour
  during an erase while armed, because the rule does not allow one (user,
  2026-12-30, Q193).
- **Item 4, diag placement.** Changed 2026-09-26 (user). This item
  previously added "and if no inhibit completion has been observed for 1 s
  the normal cadence resumes". **That 1 s fallback is withdrawn**, and the
  mode condition and the clearing rule replace it. The reasoning, because
  the fallback was not pointless when it was written:

  - It was load-bearing for a **defect**, not for the case it names. The
    implementation tested liveness and the key with no mode term, and
    `inhibit_live` is set in PASSIVE exactly as in INHIBIT (3.1), so switching
    a live INHIBIT to PASSIVE left the device waiting for a completion that
    could never arrive. The 1 s fallback was the only thing that rescued it.
    Naming the mode fixes the cause instead.
  - What remained of its job was to stop a **stale** completion timestamp being
    read as recent -- stale because the record was set in one place and never
    cleared, so a device went live again carrying a timestamp from before a
    trip or a key cycle. Clearing the record addresses that directly, and says
    what it means.
  - Without it, the worst case is a diag hold from going live to the first
    completion: one `0x051` gap, 3.97 ms or more (median near 10 ms; was
    4.69-16.4 ms before the correction of 2026-12-27, section 5), or up to
    about half a second if
    the device goes live and the bus then stops, bounded by the trip that
    follows. Not silence.

  **The argument for keeping it, recorded because it is the one that carries
  weight.** Its value lay exactly in the case where the reachability reasoning
  above is wrong, and this component has produced two failures of that shape in
  one week (four bus-blind corpus scans agreeing with each other; two sessions
  "independently replicating" a witness artefact they had both inherited). It
  was withdrawn on the ground that the failure it guarded is now bounded at one
  `0x051` gap rather than being unbounded silence -- not on the ground that the
  state is provably unreachable.

  Amended 2026-09-27 (user): placement is no longer the safety mechanism.
  A diag page queued right after a completion still reached the wire after
  the VCM's next command once in a 300 s full-bus replay (it waited ~10.5 ms
  for arbitration; 5.2 below). The TWAI controller has a single transmit
  buffer fed first-in-first-out, so a low-priority frame waiting in it holds
  back a high-priority one behind it, however it was placed.
- **Status:** validated.

### 5.2 Transmit scheduler
- **Basis:** specified 2026-09-27 (user).

**Why.** A 300 s full-bus replay on the shipping build (WiFi idle) produced
one inhibit frame on the wire *after* the VCM's next command, and a TX_LATE
abort. The raw witness log shows our diag page `0x7F3` going out 0.17 ms
ahead of it, having waited ~10.5 ms for arbitration since the completion it
was queued after (715 diag pages over the arm: p50 1.1, p99 2.7, max
10.5 ms). The TWAI controller has **one transmit buffer**, fed
first-in-first-out by the driver, so a lowest-priority frame waiting in it
blocks a highest-priority frame behind it. The bus would let the inhibit win;
the controller never offers it. A lowest-priority frame's wait for an idle
bus has no hard bound. The bench replay made this instance likelier than the
truck would (section 12.2: batched timestamps squeeze VCM gaps and saturate
the bus in patches), but the mechanism needs neither.

The user rejected removing diag from the bus while inhibiting: *"the whole
point of the status messages is that they are around all the time. even if we
do not have it yet now, we may in the future want to have functionality
logged during inhibit. So we should structure such that this is easier."*
And the constraint on the design: *"must be architected so that it can be
rigorously emulated on the bench. (and the same cases need to pass on
hardware after emulated)"*.

- **Item 1:** only `twai_port`'s send calls the TWAI transmit API since
  port step 1b (user, 2026-10-31).
- **Item 4, the 1 ms bound:** user, 2026-09-27. *Why a loop and not one
  abort (measured 2026-09-27, item 9).* An abort that lands while our
  frame is in its arbitration field, where the frame then loses, **has no
  effect**. The frame stays in the buffer and keeps contending, with no
  completion event, only ARB_LOST. Under contention a single abort did this
  to 7 of 78 frames. Once the frame has lost, TS reads 0 until the next
  start of frame, and an abort then is the awaiting-arbitration case, which
  worked every time.
- **Items 3 and 4, no hand-over while a frame is still going out** (user,
  2026-12-31, Q201). An abort that lands as our page starts can free the
  buffer with the page still on the wire. The next frame then replaced the
  rest of the page. On the test build of `885ec416`, 23 `0x051` frames had
  the start of the right answer and then a page's bits. In 8 of them the
  torque command was not zero, which breaks goal 2 of section 1
  (`VERIFICATION.md` 12.4). The reasons for the rule itself are in
  `shared/twai_port/VALIDATION.md` T8.
- **Item 4, the bound is 1.5 ms** (user, 2026-12-31, Q201; 1 ms before).
  "Empty" now also waits for the page's end, and on a quiet bus the worker
  looks every 1 ms. A page is up to 0.28 ms long, so 1 ms was too short.
  - Measured on the WiCAN OBD, test build of `a309c337`, 2026-12-31, by
    twai_port T23's figure: longest 1273 and 1277 us in 687 and 706 aborts.
    By the wire, from the page's start to the answer's start: 1.33 ms.
  - With a page read all the time the worker can look later. An answer then
    still has item 5's deadline, so 12.4 judges the bound with no web traffic.
- **Item 4, the look after 1 ms** (user, 2026-12-31, Q201): in the first
  trials with the rule, the worker slept in its receive while the page ended.
  The answer went out 3 to 10 ms after the VCM's frame, when the next frame
  woke the worker.
- **Item 4, the longest abort time** (user, 2026-12-31, Q201): an abort that a
  re-arm carried over gave a false longest time in the new arm. The longest
  hold of item 6 leaves out a carried-in frame for the same reason.
- **Item 5:** measured, 169 of 169 aborted frames that never reached the
  wire were reported as a successful transmission. The deadline is the
  user's, 2026-09-27. A late frame counts as a skip: user, 2026-09-27,
  replacing "trips at once". Stand-downs are not skips: user, 2026-10-16.
- **Item 6, a telemetry frame that goes out twice:** accepted (user,
  2026-12-30, Q198). The driver reports an abort and a completion in the
  same way (item 5). Without the requeue, a page that the abort did remove
  would be lost silently. A page sent twice does no harm.
  - **"More than once", not "twice"** (user, 2026-12-31, Q202). The repeat can
    win arbitration during an abort too. In the "wins" run on `a309c337`, with
    an abort forced onto each page, 664 pages went out twice, 6 three times and
    1 four times. In six replays of truck traffic on `60d6cfdb`, 2198 pages
    went out and none was repeated.
  - **Why the device does not detect it:** the chip sets its "transmission
    complete" bit for an abort too (ESP-IDF `twai_ll.h`,
    `twai_ll_set_cmd_abort_tx`). Another way needs a timing rule and a
    measurement on each chip, and a wrong guess loses a page.
- **Item 6:** the counts are not in a diag page (section 10, user,
  2026-09-29). The balance identity was added 2026-09-29 (user).
  - `carried_in`: without it, a carried frame's completion landed in the
    new arm with nothing queued against it. This happened on 3 bench arms
    (+1 each).
  - `held`: corrected 2026-09-29 (user). It first read "the frame in the
    controller right now"; a bench reading with `held` 1 and the driver's
    `msgs_to_tx` 0 would have read one short under that wording. Without
    it, that was 4 bench arms at -1, and it is the one gap "telemetry is
    never lost silently" cannot leave open.
  - `withdrawn`: added 2026-09-29 (user). The equality was changed
    2026-10-16 (user); it read `withdrawn + dropped = skipped`. The first
    version of the balance identity omitted `withdrawn`, and so did not
    balance on any reading with a withdrawn skip.
  - **A stand-down withdrawal ends the wait:** on `c65c45e` it did not: an
    M-mode release 260 us after a `0x051` left the pages silent until the
    re-arm (bench B20 `liveflag-mmode`).
  - **A re-arm while a withdrawal is still running:** added 2026-10-16
    (user). Without this the new arm books the frame `withdrawn` when the
    loop removes it, with nothing on the right, and its equality reads one
    over for the rest of the arm. It is reachable only by timing: a re-arm
    within about 0.4 ms of the withdrawal starting (implementor's reading
    of `c6fdab5`).
  - **The longest hold and wait exclude a carried-in frame:** user,
    2026-09-29. Booking it into the new arm's longest hold produced figures
    of 142-310 s on 90 s arms.
- **Item 9:** the two requirements on the model were added 2026-09-27
  (user). Measured on the bench C3 (provenance in `VERIFICATION.md`):

  | Abort issued when | Trials | Result |
  |---|---|---|
  | awaiting arbitration (TBS = 0, TS = 0) | 162 | removed every time, never on the wire; buffer free in 6-21 us; reported TX_IDLE + TX_SUCCESS |
  | transmitting, idle bus (TS = 1) | 37 | a no-op: the frame completed on the wire |
  | TS = 1 under contention, single abort | 8 | 7 **no effect**: frame still in the buffer, ARB_LOST only, no completion. 1 removed, reported TX_IDLE + TX_SUCCESS + ARB_LOST |
  | the item 4 loop under contention | 78 | 78 freed, none on the wire, 1-2 abort commands, 5/6/36 us (min/median/max) from the first abort to a free buffer |
  | empty buffer (control) | 5 | no TX alert |
  | no abort (a genuine completion) | 10 | on the wire, buffer free in 242/249/253 us, TX_IDLE + TX_SUCCESS |

  The abort has been issued by `twai_port`'s abort-if-awaiting since port
  step 1b.
- **Item 9 on the WiCAN Pro** (user, 2026-12-30, Q193). Measured on the
  bench Pro, 2026-12-29 (reverse-it
  `projects/vtrux/notes/artifacts/gen-inhibit/runs/pro_bringup_20261229/`):
  - the same as the C3: awaiting arbitration, removed; transmitting on an
    idle bus, no effect, and the frame completes; empty buffer, no alert;
    the item 4 loop freed 78 of 78, none on the wire, in 7/8/39 us
    (min/median/max);
  - different: an abort in our frame's arbitration field, where the frame
    then loses, removed it in 16 of 16 and reported a success. On the C3 it
    had no effect in 7 of 8.
- **Item 9, by board and not by chip** (user, 2026-12-31, Q197). The WiCAN Pro
  and the ESP32-CAN-X2 have the same chip and react differently in this case.
  Why is not known.
  - WiCAN Pro: removed in 16 of 16. In 12.4's test, 784 such aborts needed no
    second one.
  - WiCAN OBD: no effect in 7 of 8. In 12.4's test on `885ec416`, 404 aborts
    needed 186 second ones.
  - ESP32-CAN-X2: aborts at the start of the arbitration field had no effect
    in 38 of 38, and late ones removed the frame in 5 of 5 (T19's runs, as
    read by the charge-interposer reviewer, 2026-12-30).
  - The emulator runs both reactions for each board, because the loop must
    work with either.
- **Item 10:** both halves replay recorded truck traffic (user,
  2026-10-02). *Why the existing harnesses did not do it:* the replay
  harness compiled only the core, so replayed traffic never reached the
  scheduler. A synthetic long run (fixed 10 ms commands) misses the real
  command timing, the real arm and key transitions, and the dense traffic
  that wakes the worker on the truck. The whole capture in the default
  suite, and the emulation half's acceptance list: user, 2026-10-03. The
  replay reader is where the `83dbec2` shortfall came from; the mock clock
  was not the cause and is not to be rebuilt (user, 2026-10-03).
  Emulation replays traffic for its stimulus, not for bus load: user,
  2026-10-03.
- **A withdrawn frame held past the bound** (added 2026-11-26, user,
  tracker F5). The adversarial review for the first truck deployment
  exposed it. After a trip, an inhibit frame that no node acknowledges can
  stay in the controller once the 1 ms loop ends, and nothing aborts it
  again. When a node returns, one stale `0x051` goes out while the device
  is latched. That breaks item 5's "is never sent" and the 12.4
  no-other-node row. The realistic cause is the device's CAN wires losing
  contact while its power stays on. The worst effect is one zero-torque
  frame with an out-of-date counter, so the user ruled it rare but worth
  the fix. It is tested in emulation only, at the retry pattern the bench
  measured (262-274 us, `VERIFICATION.md` 12.4 "a bus with no other
  node"), with no bench run (user, 2026-11-26).
- **The re-read for up to 1 ms on each pass** (added 2026-11-27, user,
  tracker F5, option A). The emulated case failed on the first fix: the
  scheduler reads the controller once per worker pass, and with no other
  node a pass comes only every 200 ms, so a single read seldom lands where
  TS = 0. The user ruled that the C3 be measured before the fix was chosen.
  The measurement (`VERIFICATION.md` 12.4, "The rerun on the stack fix
  (F5, M1-M3)", on `gen-inhibit/tester/f5-unacked` `312855a1`; the
  shared/twai_port T13 probe at tag `2026.11.27.3`):
  - error active: TS never read 0 between resends;
  - error passive: TS read 0 for 15.4-16.4 us before each resend, 276 us
    apart (frame 0x7FE, DLC 8);
  - an abort issued at TS = 0 in error passive freed the buffer 7.9 us
    later, and the frame never went out again, even when a node returned.

  A trip latches about 200 ms after the nodes go, long after the
  controller is error passive (about 16 resends, 4.4 ms). 1 ms of reads
  about 2 us apart covers at least three 16 us windows. Option B, an
  abort while TS = 1, was not chosen: it changes item 4's rule, and its
  effect in error active is not measured.
- **Known limit** (put to the user with option A, 2026-11-27): while the controller is error
  active, TS never reads 0, so the frame cannot be removed. A frame
  withdrawn within about 4.4 ms of the nodes going goes out if they return
  in that time. It is a stand-down, which item 6 counts whether or not it
  reached the wire. Once the controller is error passive, the next pass
  removes it.
- **The emulated TS model** (user, 2026-11-27): it follows the C3's
  measurement above. The earlier model took TS = 0 from CAN bit timing
  (6 us error active, 22 us error passive), and neither figure held.
- **Status:** validated.

## 6. Conditions that disable the inhibit

### 6.1 M mode engaged
- **Basis:** M mode is hill climbing (`notes/evap-cycle-analysis.md`). The
  value map was confirmed 2026-07-26 against `generator-on-then-off.log`
  independently of this work. `0x1F5` served only as a time-alignment
  corroboration.
- **Status:** validated.

### 6.2 Battery SoC below 21 %
- **The threshold:** decided 2026-09-19. The cost of 21 % is giving up
  inhibiting in the 20-21 % band; the benefit is that there is no window in
  which we are blocking a start the pack genuinely needs.
- **The source:** `0x411` measured 16.9-20.0 Hz on four clean captures
  (review B4). `0x596 bms_soc` reads 0 for its first samples at startup.

**`0x411` is wrong for about a second every time the BMS wakes** (review A1,
2026-09-24). The previous text here called it "valid during startup"; that is
withdrawn. A corpus scan
(`notes/artifacts/gen-inhibit/soc_wake_transient_scan.py`, 114 wakes in 83
captures where the powertrain bus was seen before `0x411` appeared, rig
sessions excluded) found:

- 113 of 114 wakes open on a wrong value and then step to the real one; 112
  read **low**, by a median 13.8 % and up to 20.9 %;
- the correction comes 0.32-1.15 s after the wake, 105 of them at ~1.0 s;
- the wake value is not the value before the BMS slept (0 of 40), and a raw 0
  never appears -- so the earlier "0 is the startup sentinel" framing does not
  describe what the BMS actually does.

It did happen in `vtrux_20260513_174225_T4`: 18.77 % for 1.04 s against a
real 24.41 %, and the device latched `low_soc` for the rest of the drive.

- **The marker's go-live test:** clarified 2026-09-25 (user): the earlier
  wording omitted the current-reading test that section 7 states.

Why the contactor rule is correct and costs nothing: **the engine is started
by the HV generator inverter, so no start is possible before the contactors
close** -- there is nothing to inhibit until then. And in all 103 scanned
wakes where the contactors closed, SoC had already corrected *before* the
first closed state (0 after; smallest margin 0.07 s, typically 0.13 s). The
correction is not caused by the contactors -- it lands at ~1.03 s even where
they never close, and in the longer charging close sequence -- so gating on
the contactors makes the wake reading unusable by construction rather than by
a timing window, and does not depend on the BMS's ~1 s behaviour staying the
same (`soc_wake_vs_contactor.py`).

*Corrected 2026-12-08 (reviewer, from the key-on timing sweep below; user,
Q41):* the contactor rule does depend on a timing window. It holds because
the correction has always come before the close; if the close came more than
about 0.25 s before the correction, five wrong readings would count. The
1.5 s wake guard (below) removes that dependence.

- **The BMS wake guard (1.5 s):** added 2026-12-08 (user, Q41). The key-on
  timing sweep (`notes/artifacts/gen-inhibit/keyon_timing_sweep.py`,
  `keyon_timing_summary.py` and their outputs, 2026-12-08; key-on, the
  `0x592` key bit's 0 -> 1 edge, as t = 0; 44 key-ons with the bus waking and
  9 with the bus awake through a key-off of 3.2-35 s) found:
  - the BMS sleeps at every key-off: `0x411` stops 0.24-0.53 s after it (100
    of 100), so every key-on carries the wake reading, a re-key included
    (9 of 9 show the step);
  - the correction comes before the first close in every key-on that closed,
    by 0.035 s at the least (one capture whose key edge is uncertain by
    0.68 s), 0.052-0.185 s otherwise, 0.13 s typically;
  - the first counting reading comes about 1.3 s after key-on. 1.5 s after
    the BMS wake moves going live by at most about 0.3 s, and the earliest
    engine request came 5.74 s after the first close.
- **The gate tests the latest reading (F7):** added 2026-12-08 (user). The
  gate review (finding F7) found that the device went live at the first
  counting `0x411` while the release latches at the fifth, about 0.2 s later,
  so a low pack was inhibited in that window. In the sweep no engine request
  came within 0.5 s of the first close (17 key-ons with a request, the
  earliest 5.74 s after it), so the window has not met a request; the gate
  test closes it anyway. Only one key-on in the corpus started below 21 %
  (`vtruxstartingat20.log`: 20.55 %, the request 17.19 s after the close).

- **The debounce:** decided 2026-09-25, the value the firmware already used,
  previously stated only in code. Because the release latches for the rest
  of the run, one spurious sample costs the whole drive's inhibiting.

**The truck's own low-battery trigger is 20.0 % on the high-resolution
value.** Measured 2026-09-19 across the whole corpus
(`notes/artifacts/gen-inhibit/engine_start_soc.py` and its output files):
173 engine starts in 140 sessions, each classified by what was true at the
moment of the start. The three causes separate cleanly and do not overlap:

| start cause | n | SoC min | median | max |
|---|---|---|---|---|
| M mode engaged | 103 | 37.91 % | 54.84 % | 93.27 % |
| evap cycle active | 33 | 77.20 % | 79.20 % | 81.02 % |
| neither -- i.e. low battery | 16 | 19.41 % | 20.44 % | 21.00 % |

The three bands do not overlap and there are no stragglers: every low-battery
start in the corpus lies between 19.41 % and 21.00 %, and every evap start
between 77.20 % and 81.02 %. (Classification is on a window rather than the
instant. `shift_lever_pos` can read Drive for a single sample in the middle of
an M-mode drive, which on the first pass misfiled one 46.56 % start as
low-battery.)

Isolating the **entries into charge-sustain** -- a start where the engine had
been off for the previous 300 s and the pack had coasted down through the band
from above 21.5 %, with no evap cycle and not in M -- leaves only two events in
the whole corpus, and both fire at the same place:

| session | SoC at start | lowest SoC in the next 15 min |
|---|---|---|
| `vtrux_20260618_002023` | **20.02 %** | 19.90 % |
| `vtruxcurrentlimitingtest` | **20.23 %** | 20.04 % |

So the truck defends a **20.0 % floor**, starting the engine a fraction of a
percent above it. The wider 19.41-21.00 spread in the table above mixes those
entries with *restarts under sustained load*, which are a different thing: in
one heavy session the engine restarted at 19.09, 19.39, 19.60, 19.67 and
19.96 % while SoC fell to 16.85 % with the engine running, because the
generator could not keep up with demand. Restart-under-load SoC is not a
constant and should not be read as a threshold.

**Why `0x411` and not `0x596`.** `bms_soc` (0x596) is a **floor** of the
high-resolution value, not a round: measured over 15,280 paired samples,
`floor(hires)` matches in 100.0 % of cases and `round(hires)` in only 46.7 %
(hires 12.68 reads 12). A reading of N therefore means the real SoC is
anywhere in [N, N+1). Testing `0x596 <= 20` would fire when the real value
crosses **21.00 %**, a full percentage point early -- in the one case where
it is measurable, 21 s before the truck itself acted. The DBC comment
calling 0x596 "integer-rounded" was wrong and was corrected on 2026-09-19.

**This is why the threshold is 21 % and not 20 %.** At 20 % the inhibitor
would release at the same instant the truck asks for the engine, or a fraction
of a percent after it, leaving a window in which we block a start the pack
genuinely needs. At 21 % the release happens first, with about a percentage
point of margin, and the truck never has to contend with us on the way down.

- **Status:** validated.

### 6.3 The VCM commands generator shutdown
- **Basis:** reviewed and accepted 2026-09-19. The original request was for
  `0x10` to join the latching release list; the Park measurement changed it
  to a non-latching suppression, and that shape is confirmed. `0x10` maps
  to **SHTDWN** on the `0x053` state machine, 99.0 % (4.1).

**Why it must not latch, unlike 6.1 and 6.2.** `0x10` is a *parked* state, not
a statement that the engine is wanted. Measured across four logs covering
**40,697 frames** of `0x10`:

| | |
|---|---|
| frames with the shifter in Park | 40,697 of 40,697, **100 %** |
| frames with the vehicle moving (`trac_rpm` > 50) | **0** |
| shortest / longest episode | 0.8 s / 561 s |
| time since the generator last ran, at entry | 298 s, 381 s, 675 s, or never |

It never occurs while driving, and it does not follow a generator shutdown --
where the generator had run at all, it was five to eleven minutes earlier.
What it looks like is the VCM powering the drive system down while parked and
waking it again, which is why episodes recur: up to four in a single capture.

Two consequences:

1. **Latching would be wrong.** The truck parks, cycles through `0x10`, and
   then drives again in the same power cycle -- `vtrux_partstruck_driveaftercharge`
   does exactly that three times. A latching release would stand the inhibitor
   down for the whole subsequent drive, which is the drive it exists for.
2. **Suppressing is free.** During `0x10` the truck is parked with the drive
   system shut down, so there is no start to inhibit and nothing is given up by
   staying quiet.

It also removes the need for any startup guard. `0x10` is the normal state at
key-on -- most logs that contain it begin in it and leave for `0x08` within
about a second -- and a non-latching suppression handles that case by simply
waiting, with no special rule.

- **Status:** validated.

### 6.4 Reporting
- **The suppression in the flags:** a value in `disable_reason` that
  appeared and vanished as the truck parked and woke would make a log
  harder to read, not easier: a reader seeing it would not be able to tell
  a current suppression from a past one.
- **The live flag clears with a latched release:** added 2026-09-19 after
  the host suite found the flag frozen at `true` for the rest of a run once
  `m_mode` or `low_soc` latched. The live flag is not merely reported -- it
  is one of the terms that authorises transmission -- so leaving it set
  means a control flag reads "authorised to transmit" while transmission is
  forbidden, and the only thing preventing a transmit is the
  latched-disable term sitting beside it in the same condition. That is a
  one-term margin and it depends on the order of a boolean chain.
- **The bench's wake-reading case:** added 2026-09-24.
- **Status:** validated.

### 6.5 Force-inhibit
- **Basis:** user, 2026-12-13 (the request, then Q87 to Q91). A truck
  test that the inhibit prevents a start otherwise needs the pack drained
  to 20 % or the evap 5-day run. M mode makes the VCM ask for the engine
  on demand.
- **Separate URI** (Q87): it exists only in the test build, so a prod
  image answers 404 and has no code for it.
- **Off at each key-on** (Q88): each drive starts with the normal M-mode
  release, as every latch clears there (7.1).
- **Page only** (Q89): the build id on `0x7F3` names the image, and
  `shift_pos` 4 with `disable_reason` 0 while live occurs only under
  force-inhibit, so a CAN log shows it without a schema change. The prod
  image does not change.
- **A test image in the truck** (Q90): as the autopassive and error-timing
  builds are. The prod-build rule (12.3) covers the image that stays in
  the truck.
- **21 % kept:** user, 2026-12-13: "21% soc is never ignored".
- **Status:** validated.

### 6.6 The VCM's failed-start count
- **Basis:** user, 2026-12-15, Q96: the inhibit stands down at `0x5A0` B5
  90, latched, and stands down if `0x5A0` is lost. M mode must always start
  the engine (user, 2026-12-15).
- **The give-up** (`notes/vcm-start-giveup.md`, steps 1-2): on the truck,
  2026-12-13, the VCM stopped asking for the engine after 101 blocked
  starts, and M mode did not start it until a sleep. `0x5A0` B5 stepped by
  1 about 2.3 s after each failed start and read 101 at the give-up.
- **What the count is** (same notes, step 3): across 3,502 logs, B5 steps
  at every failed start and at a stall the VCM restarts after. It resets to
  0 only across a `0x5A0` silence. The highest value outside 2026-12-13 is
  6; the longest run of natural failed starts is 5 (the overheat test).
- **An isolation trip counts too** (added 2026-12-28, user, Q134): on the
  parts truck, 7 of 7 times that an isolation fault (P0AA6 and P1A21) shut
  the truck down as the generator took load, B5 went up by 1 (2026-04-21,
  04-22 and 05-03; `shared/models` `vcm/vcm.md`, "The fault flag", tag
  `2026.12.28.6`). The limit of 90 does not change.
- **In total, not in a row** (same notes, "Test A on the truck",
  2026-12-15): 8 blocked starts, then a start, then 93 more blocked starts;
  the give-up came at B5 101. The start did not lower B5; in the logs, 54
  caught starts did not either.
- **One reading, no debounce:** a false release only lets the engine start.
- **Gate condition 11's B5 below 90** (user, Q104, 2026-12-16): found by
  the tester in the host scenario `failcount-keyon-relatches` (VERIFICATION
  6.6). After a key-on with B5 at 95, the device went live and answered 5
  `0x051` in 100 ms before the next `0x5A0` latched 6.6 again.
- **Status:** validated.

### 6.7 Hold
- **Basis:** user, 2026-12-16, Q99 to Q104. The request: "a way to tell the
  wican to keep inhibiting, basically keep the old behavior", sent by the
  head unit. Its purpose (Q102): "reproduce the behavior of removing the
  generator inverter fuse: the driver intentionally fully disables the
  generator, accepting that it will not work".
- **Wi-Fi** (Q99): the head unit's CAN adapters run listen-only (Android
  app Change 37), and an adapter in normal mode can disturb the bus. On the
  truck, 2026-12-13, the Ixxat in normal mode caused an error burst at each
  cold wake (Q93). The WiCAN only exposes the endpoint; the app's part is
  the app's (Q103).
- **Never automatic** (user, 2026-12-16): "if someone keys on the truck,
  unknowingly lets the count rack up, and then goes driving they would
  unexpectedly not have the engine when they need it."
- **Off at boot and at every key-on; every other release applies** (Q100).
- **A 6.6 latch stays** (Q101): with the count at 90 the engine is already
  free to start.
- **For the whole key cycle, driving included** (Q102).
- **Status:** validated.

## 7. Arming

### Armed and live
- **Basis:** user, 2026-12-08 (Q31). Before this, "armed" was defined only
  by 8.1's ARMED state and section 3, and "live" only by use ("go live").
  Q30 showed that "whenever the device is armed" read wider than the code.
  The definitions name what the spec already meant, with no behaviour change.
  "Live" was checked against the core's `inhibit_live`, on `2cebaee5`: set
  when the arm gate passes and trip 6 does not latch, cleared by a release,
  trip or abort latch, by OFF, and by every mode request.
- **Status:** validated.

### The interlocks and freshness
- **Basis:** the interlocks come from the laptop tool, where each fired or
  would have during real truck testing. Rewritten 2026-09-24 (review B2,
  B3, C1, C2) as an explicit list, because the earlier bullets said "refuse
  to arm on stale bus data" while the firmware deliberately permits the GENE
  family's absence at arm time -- a decision that until then lived only in a
  code comment.
- **The windows:** decided 2026-09-25. Measured cadences (review B3/B4, four
  clean captures): `0x051`, `0x639`, `0x054`, `0x471` ~100 Hz; `0x411` and
  `0x440` ~17-20 Hz (`0x440` worst in-presence gap 102 ms); `0x592` 10 Hz;
  `0x617` **4 Hz, worst gap 308 ms**.

**Why `0x617` has its own window.** With one 0.5 s window the slowest signal
sets the device's tolerance of a brief whole-bus dropout: `0x617` is absent
for the dropout plus up to 250 ms more, so any dropout over ~0.25-0.5 s
(depending on its phase) latched the inhibit off until the next key cycle,
and was reported as "0x617 stale" rather than as the link. At 1.0 s (four
periods, >3x the worst measured gap) a whole-bus dropout of up to ~0.5 s
rides through -- bounded by `0x051`'s own 0.5 s window -- and a longer one is
reported as trip 2, because `0x051` now expires first. The cost is up to
0.5 s longer before a VCM that has genuinely gone silent is noticed through
`0x617`; in that case the truck stops anyway, and `0x051`'s own window
catches a silent VCM first.

**`0x5A0` has the same 1.0 s window** (user, Q98, 2026-12-15; raised by the
tester). It runs at 10 Hz: the 2026-12-15 witness capture
(`witness_20261215T223610.asc`, PT) has 15,411 frames, mean gap 100.2 ms,
worst 115.9 ms. On the 0.5 s window, a whole-bus dropout of ~0.45 s left it
absent up to ~650 ms at the worst phase, so about half of such dropouts
would have latched trip 5. At 1.0 s the worst case is ~0.57 s.

- **Status:** validated.

### The arm gate
- **Condition 9:** added 2026-10-10 (user). The first frames on the wire of
  a device that went live with a backlog carried stale counters, and the
  device scored them as on time (trip 7, "What the device can see of
  lateness"). On the bench this happened in 10 of 10 re-arms from OBSERVE
  and in 1 of 3 auto-arm boots. Spec 3's wake on a mode change removes
  those causes. On the truck the condition delays going live by the time
  the queue takes to drain, a few milliseconds.
- **The GENE family not required:** measured across bus wakes in the
  corpus: `0x051` appears within ~0.17 s of the bus waking, the GENE family
  ~28 s later or not at all. Requiring it would put the inhibit live ~28 s
  after key-on at best and never at worst, and its silence is positive
  evidence of an unpowered inverter -- which cannot crank. This was bug 1 of
  2026-09-19. The VCM never satisfies condition 6 while the generator runs
  (21,925 real frames at >= 300 rpm, none with the engine-off null and zero
  torque).
  - *Corrected 2026-12-08 (reviewer, from the key-on timing sweep, 6.2
    above):* the "~28 s" ran from the bus wake, which can come long before
    key-on. Timed from key-on, `0x471` starts 0.30-1.86 s after it (46
    key-ons with an inverter), and stops 0.15-0.36 s after a key-off (100 of
    the 101 key-offs where it was present). 8 key-ons had no GENE family at
    all, the known U0120 "generator inverter not communicating" days. The
    requirement stands: the inverter can still come 0.13-0.43 s after the
    first close, and on those days not at all.
- **Condition 6's raw value:** reworded 2026-12-28 (user, Q129). It read
  "reads its engine-off null (< 0)", which holds only with a zero of raw
  `0x8000`. The zero is raw `0x7FFF`: of 1004 values that the VCM held for
  0.3 s or more, 84.3 % are multiples of 100 rpm from `0x7FFF`, and at most
  0.4 % from any other zero (`shared/models` `vcm/vcm.md`, check C7, tag
  `2026.12.28.5`). The behaviour does not change: the raw value that the
  gate accepts is the same.
- **Condition 2's SoC test:** added 2026-12-08 (user, F7); see 6.2, "The
  gate tests the latest reading".
- **Condition 10, the boot's flash writes:** added 2026-12-08 (user, Q43);
  see 5.1, "Item 3, writes after an arm and before going live".
- **The check order:** added 2026-12-10 (user, Q46). The spec 12 row for
  condition 10 said `arm_block` reads 17 until the image is marked valid.
  On the bench the mark-valid comes about 1 s after boot, while condition 2
  still fails, so `arm_block` reads 9 and 17 never shows. The core checks
  the conditions in a fixed order and reports only the first that fails
  (`gen_inhibit_core.c`, `arm_gate_ok`). The spec now states the order, and
  the row's `arm_block` 17 clause is judged on the host only. No code change.
- **Condition 5 and resets:** review A2, accepted 2026-09-24.
- **Status:** validated.

### The trips
- **Trip 3:** firing on never-seen was bug 2 of 2026-09-19.
- **Trips 3 and 5, heard since the last arm or key-on:** changed 2026-12-08
  (user, Q39). The gate review (finding F2) found that the once-heard flags
  were reset only at an arm and at a key-on that cleared a latch. A device
  armed and not live that heard `0x471`, then sat through a key cycle with
  nothing latched, latched "inverter lost" on going live if `0x471` had not
  returned. The key-on timing sweep (6.2): `0x471` stops at key-off, and on
  re-keys returned about 0.46 s before the first close, but in 30 key-ons it
  came 0.13-0.43 s after it. So the failure needs that order, and the fix
  does not depend on it.
- **Trip 4:** from the laptop tool (`vehicle_runner.py --start-abort-rpm`).
  Its reading without a freshness test: stated 2026-12-08 (user, Q39), from
  the gate review (finding F9); the core's comment had recorded it as
  pre-refactor behaviour kept deliberately. No behaviour change.
- **Trip 5:** review B3, decided 2026-09-24: option c. The user's reasoning
  for why a latched abort is the right severity: if the VCM or BMS genuinely
  goes offline the truck stops, or the inhibitor has lost the truck; either
  way there is nothing to protect by continuing. Measured: `0x411` stops
  0.26 s after the key read 0. The GENE family rule: decided 2026-09-25.
  Without it the reason depended on which of the two frames happened to
  arrive last: the two identical end-of-drive events in
  `replay-rekey-long` reported one each.
- **The first trip's reason stays:** added 2026-12-28 (user, Q148). The first
  reason is the cause. The code at 53a40d85 lets the last one stand: a failed
  transmit is taken without a test that the inhibit is live, so one that is
  reported after another trip replaces its reason. The other trips are tested
  only while live. Found by reading the code (implementor and reviewer); not
  seen in a log.
  - *Corrected 2026-12-29 (user, Q153):* only the core, when a test calls it
    directly, lets a later failed transmit replace the reason. In the running
    firmware, a trip gives the pending answer up as a stand-down
    (`gs_withdraw_inhibits()` in `gi_sched.c`). So the core never hears that
    this answer failed. Read in the code by the implementor and the reviewer.
    The tester's sweep agrees: 0 of 122 arrivals (`VERIFICATION.md`, "The
    first trip's reason, host, on `d4f205fd`"). The requirement does not
    change.
  - **Status:** validated.
- **Trip 7:** review C1. The previous implementation counted "accepted into
  the driver's queue" as success. Amended 2026-09-27 (user), with the
  section 5.2 transmit scheduler. A frame that went out late is a skip:
  user, 2026-09-27, replacing "trips at once" written earlier the same day.
  The user's reasoning: the generator inverter has already acted on the
  VCM's command carrying that counter, so it ignores the late frame. The
  effect is the same as a skip, one real VCM command acted on. "What the
  device can see of lateness": clarified 2026-09-27 (user).
- **Trip 7, the decision with frames waiting:** changed 2026-11-23 (user).
  - What exposed it: B4's `l3s` case in
    `gen-inhibit-bench_20261123T171226_4b15`, on `db998aca`. The witness saw
    3 late frames. The device counted 2.
  - The implementor's desk reading found two paths. In path (ii), the
    device credited a completion after it removed the VCM's next `0x051`.
    That was against the spec, and the fix is `30cc9236`. In path (i), the
    device saw the completion with that `0x051` still in the queue, and the
    spec allowed "on time, unverified".
  - The ruling closes path (i). The receive queue is first in, first out.
    Thus the frames counted when the completion is seen arrived before it.
    If the VCM's next `0x051` is one of them, the frame was late or possibly
    late.
  - The cost: a frame that completed in time but was seen late is a skip.
    This needs a worker delay of almost one VCM interval (minimum 3.97 ms;
    was 4.69 ms before the correction of 2026-12-27, section 5).
    The design case's worst preemption is 2.39 ms (section 5).
  - The alternative not taken: keep the old text and judge B4 as "device
    late + on time, unverified >= witness late". The device would then stay
    blind to a late frame behind waiting frames.
  - The probe (section 11): the user ruled on 2026-11-23 that the probe uses
    the same code path as the inhibit frame. Only its frame, its due time
    and the never-withdrawn rule differ. A late probe was already in neither
    on-time count, so no status-page field is added.
- **Trip 8:** review C2b. It was previously counted as `tx_fail` with no
  abort and no event.
- **The evidence rule:** decided 2026-09-25. Found by the implementing
  session on 2026-09-24 with `0x617` (4 Hz, then on a 0.5 s window,
  stopping up to 250 ms before `0x051`), where a pulled connector would
  read "VCM fault flag lost". `0x617`'s 1.0 s window removes that
  particular case, but the same race exists for any signal whose window can
  expire before `0x051`'s -- `0x471`, `0x054`, `0x639`, `0x411`, `0x440` --
  so the rule stays. The answered `0x051`: user, 2026-10-16; bench B20 on
  `c65c45e`: in all seven stale-signal cases the device answered that frame
  and none after it. At the end of a drive `0x051` continues for a median
  ~77 s after the BMS stops.
- **Trip 7's controller-reported form:** added 2026-10-14 (user). The
  ESP32-C3's TWAI driver (ESP-IDF v5.4.1 and v5.4.2) reports a frame as
  failed only when its transmit buffer frees without a completed
  transmission. An abort frees it as a success, and a bus-off frees it with
  no report.
- **Bus-off:** added 2026-10-14 (user). Why: a fault in the inhibitor leaves
  the generator working as it would without one, and a device kept off a
  faulty bus adds nothing to the fault.
- **Self-disarm:** review C2a, documenting existing behaviour.
- **Status:** validated.

### Loss of the CAN link
- **Basis:** changed 2026-09-19. Framed as link loss because that is the
  realistic cause -- a pulled connector or a dropped transceiver takes
  every signal at once, and losing the VCM's and the BCM's data together
  has no other plausible explanation.

**It latches deliberately.** The tempting alternative is to stand down and
resume when the bus returns, on the grounds that absence is not a fault. That
is rejected: if the link is *intermittent*, resuming is the wrong response.
This device does not merely observe the bus -- it steals the VCM's rolling
counter and transmits a real `0x051` -- so coming back automatically would mean
doing that repeatedly across a connection already shown to be unsound, and
each resume would re-enter through a gate a flapping bus can satisfy. Latching
turns an intermittent link into one clean stand-down instead of an oscillation.

**Only once live:** a trip that ran on the path *to* going live would latch
an auto-arm build off during the ordinary pre-key-on wait, every drive,
before it had ever inhibited anything.

**The dead-man timer.** Every hazard the timer was still covering reduces to
"the signals that would release us stopped arriving": losing the whole link
is this trip, and losing one module's signals while the link stays up -- the
BMS's `0x411`/`0x440` are a different transmitter from the VCM's `0x051`,
and the BMS LV-connector disconnect test (`projects/vtrux/README.md`, "PT Bus
Disconnect Test Evidence", T2) shows `0x411` dropping while the VCM keeps
broadcasting -- is trip 5. (The previous text said there was "no plausible
way" to lose `0x411` on a healthy link; review B3 corrected that.) The
release-latching conditions of section 6 handle the cases where the truck
legitimately wants the engine; these handle the cases where we can no longer
see what it wants. A timer on top would only add a way for the inhibit to
stop mid-drive for no observed reason.

- **Status:** validated.

### The error-frame trip
- **200 within 10 s** (user, 2026-12-13, Q95; was 10): "the inhibitor should
  not trip out on any routine error bursts on the truck, even if it wouldn't
  result in a stand down of an inhibit". The truck nights of 2026-12-10 and
  2026-12-13 (gen-inhibit tester, `artifacts/gen-inhibit/trip6_bursts/`)
  give the largest routine rise of `drv.bus_error` (interrupts, so at least
  as many as events) in modes 3 and 4: 66 in 10 s after an engine stop, 42
  with the engine running and the Ixxat in normal mode, 33 at a cold wake
  with the Ixxat in normal mode, 19 in an INHIBIT hold. At 10, `err_n` sat
  at its cap through every engine-stop stretch and trip 6 latched on cold
  wakes and after an engine stop. 200 is 3x the worst routine interrupt
  count. It still trips in about 2 s on a same-ID collision at 100 Hz, and
  in well under 0.1 s on the device's own unACKed retries (37,316
  interrupts in 10 s, night 1) or on an error storm (about one event per
  W).
- **Basis (2026-10-08, for the old 10):** the running-generator bus produces 0.07-0.21 error frames/s
  with the generator running, bursting to 4 in any 10 s, and a background
  measured with the engine off reads ~0/s and is useless. Aborting on the
  first error frame ended three consecutive armed runs. The threshold is
  2.5x headroom over the worst observed burst of 4 in 10 s, while a genuine
  same-ID collision at 100 Hz exceeds it within a second. It is stated in
  the spec so a change to either number is a spec change, and so a
  build-output check has a stated value to compare against (a mutation
  shrinking the window to 1 s once went undetected by every test).
- **How the window moves:** decided 2026-10-08 (user). On `aaab89a`, which
  re-based its count every 10 s, 10 error frames at 1 s spacing tripped
  from only about 1 start phase in 10 (review tracker, trip 6).
- **The recorded time:** added 2026-10-20 (user). Found in B6 session 1
  (`VERIFICATION.md`, lead 1.5 arm 2): ten error frames 9.9999 s apart on
  the bus were recorded 10.0029 s apart, and the trip came at the 13th.
- **Only a recent burst:** user, 2026-10-08. As committed in `477171a`, any
  burst since key-on tripped at every later live check, which made trip 6 a
  latch until key-on.
- **Checked before going live:** added 2026-10-10 (user). Before this, the
  first check came after the first answer, so one inhibit frame went out
  before the latch (bench `trip6_rearm_check` A3 on `fb61892`; shim case 38).
- **Trip 6's count on a realistic fault:** user, 2026-12-10 (Q48), which
  answered spec 14 q12 and deleted it. Bench run of 2026-12-07 (Q29;
  `gen-inhibit/tools/bench/q29_wrong_timing.py`, merged `54d1c1a2`; run
  folder `artifacts/gen-inhibit/runs/q29_wrong_timing_20261207/` in
  reverse-it): a PCAN replay at 453.5 fps, an Innomaker at +1.05 % and
  +1.66 % bit timing as the offender, the Kvaser as witness, the flight
  code in OBSERVE then PASSIVE. At +1.05 %, 89 of 89 error frames counted
  once. At +1.66 %, about 18,900 error frames per arm, and no window where
  the count exceeded the witness. Trip 6 in PASSIVE latched 6.2-6.3 s after
  the first error frame at +1.05 %, and 0.135-0.230 s at +1.66 %. The
  multi-count ("One error frame counted as several", below) is seen only
  with the B6 jammer's full short. A rare multi-count on a realistic
  fault is not excluded at the jammer's rate (7 in 1,891). Not a
  `VERIFICATION.md` entry: the run was a characterisation, with no pass
  condition.
  - **Corrected 2026-12-10 (user, Q59).** The Q29 result stands for that
    fault, a node at the wrong bit timing, which counts once. It does not
    stand for the truck's own wire errors. In the first parked truck
    session (autopassive image `30356025`, generator running), the truck
    session's Ixxat in normal mode with error reporting (23:09:57-23:12:10)
    recorded single errors on the wire, and each step of the device's
    `drv.bus_error` fell in the same second as one of them. Most counted
    once (form and stuff errors, one CRC error). Three of four CRC errors
    counted +11, and one form error +12. In PASSIVE, two such errors each
    took `err_n` from 1-2 to 12-13 within one minute, and a third followed
    at 23:12:16. Records: reverse-it
    `projects/vtrux/notes/artifacts/gen-inhibit-truck/runs/`
    `witness_20261210T230957` (`.asc`, `.json`, `_errors.jsonl`) and
    `page_20261210T224521.jsonl`, kept unchanged as this basis.
- **Recorded in INHIBIT and PASSIVE only:** user, 2026-12-08 (Q30). "Armed"
  also covers OBSERVE and RESPOND, where the core records no error frames
  (`gi_mode_decides()`). Those modes run no trips and never go live. Each
  move into INHIBIT or PASSIVE passes the arm gate, where trip 6 is checked
  first. The spec was changed to match the code; no code change.
- **The basis rates are unconfirmed** (*dated note 2026-12-10, user,
  Q60*). The 0.07-0.21 error frames/s, bursting to 4 in 10 s, came from
  captures with the Android logger connected in normal mode, and since
  2026-10-21 (user; review tracker, the truck background row) they may be
  measurement error; with traction speed held equal, generator state does
  not separate the rate. In the first parked truck session (2026-12-10) the
  device's own count was about 2.8/s with the engine running, about 8.6/s
  just after a run, and about none in key cycles before any run, with some
  single wire errors counted 10-12 times ("One error frame counted as
  several", below). The threshold is
  re-based on the bench's interrupt-timing measurement and the truck's own
  counts when trip 6's count is changed (user, 2026-12-10, Q58).
- **One error frame counted as several** (*moved from spec 13, 2026-12-11,
  user, Q71*). Spec 7's event grouping resolves it, and spec 13 keeps only
  the uncounted error frame and the unknown cause.
  - On the bench (B6, jammer pulses 1 s apart), 7 of 1,891 pulses were
    counted 7-12 times each, against one error frame on the witness: 4 of
    679 at 10-12 on builds before the port, and 3 of 1,212 at 7-8 on the
    measurement build. Trip 6 could then latch after 1-2 real error
    frames.
  - On the truck (Q59, 2026-12-10), single wire errors counted 10-12
    times: three of four CRC errors and one form error. Two such errors
    each took trip 6's count past 10 within one minute. Basis: "Trip 6's
    count on a realistic fault" above, corrected 2026-12-10.
  - With events, B6 passes 10 of 10 arms on `d4712768` (run dbfc,
    `VERIFICATION.md` 12.4). In the two earlier runs on that code, one
    pulse raised 3 or 4 interrupts in 2 of the 18 fully delivered arms, and
    trip 6 still latched at the 10th error frame.
- **Error events and the first good frame:** user, 2026-12-10 (Q58 plan,
  Q61 text). The truck session's normal-mode witness (Q59, above) showed single
  wire errors counted 10-12 times, and cold wake 3 latched trip 6 at go-live
  from 10 counts in the first 0.4 s after the controller started, with the
  key already on. An event is measured from its first interrupt, not its
  last, so that a storm of errors every 270 us does not chain into one
  endless event. W waits on the bench measurement of interrupt timing.
- **W is 200 us:** user, 2026-12-11 (Q65). Basis: the bench's recorded
  `/gi_errtime` interrupt times, grouped by spec 7's rule for W = 50, 100,
  200, 300, 500 and 1000 us (reverse-it
  `projects/vtrux/notes/artifacts/gen-inhibit/runs/errtime_w_20261211.md`,
  section "Spec 7's events for each W"; tool `errtime_events.py events`,
  41 ok, mutants 22 of 22).
  - The B6 jammer's pulse, 7 interrupts within 32 us, is 1 event at every
    W. Its trip comes about 9.0 s after the arm's first event.
  - A node 1.05 % off the bit timing (p105) gives separate error frames
    250-270 us apart. At W 200 us or less it trips 12.3 s after its first
    event. At W 300 us or more it joins them and does not trip (at most 9
    in 10 s). This is why W is not 1 ms.
  - A storm at the wrong bit rate (p166) trips in its first sender bus-off
    cycle at W 500 us or less, and in its second at 1 ms. Its closest
    separate error frames are 185 us apart.
  - The truck's multi-count interrupts were not timed: the truck session's
    witness gives the error, not the interrupt spread. If one wire error's
    10-12 interrupts span more than 200 us, it counts as 2 or more events.
    The bench's largest measured spread is the jammer's 32 us.
- **W on the WiCAN Pro** (user, 2026-12-30, Q193). Measured on the bench Pro,
  2026-12-29 (reverse-it
  `projects/vtrux/notes/artifacts/gen-inhibit/runs/pro_bringup_20261229/`):
  - jammer, 1598 error frames: 1597 events, so 1 was not counted. The
    longest spread was 36 us;
  - a node 1.05 % off the bit timing: its closest separate error frames are
    238 us apart. W 200 us keeps its 74 frames apart, and W 300 us joins
    some of them (56 events);
  - against a slow sender, the closest separate error frames are 186 us apart
    (the C3: 185 us).
- **An interrupt that carries the first frame and an error:** user,
  2026-12-11 (Q66). Its error is counted. The code already did this, and
  the host case `ev_both` (`trip6ev_test.c`) shows it: err_n 10 and trip 6
  at the go-live check (reverse-it
  `projects/vtrux/notes/artifacts/gen-inhibit/runs/trip6ev_host_20261211/`).
  Spec 7 was silent until the mutant E4 survived without such a case.
- **No count before the first frame, on the bench:** the cold-start
  records E3 and E3b (reverse-it
  `projects/vtrux/notes/artifacts/gen-inhibit/runs/coldstart_e3_20261211.md`).
  - 12 jammer pulses between the driver start and the first frame (E3):
    trip 6 latched 5 of 5 on old code, and 0 of 5 on the fix at
    gen-inhibit/main `3638091d`.
  - The same pulses after the key-on edge (E3b): trip 6 latched 5 of 5 on
    both, as required.
  - On the truck the WiCAN is powered from the head unit's IGN line, so the
    driver starts about 1 s after power-on into full traffic. On a busy
    bench bus the first frame came 0.3-3 ms after the driver start. So the
    truck's counts came after the first frame, and the event grouping is
    what stops the truck's latch.
- **`ctr_bad` across a stale `0x051`:** user, 2026-12-10 (Q62). On the
  truck `ctr_bad` rose by 1 at every wake (2, 3, 4): the VCM's counter
  restarts after a sleep, which is not a lost frame.
- **Status:** basis pending (the rates above). W and the first-frame rule
  are validated on the rulings and records above.

### 7.1 Key state gates transmission, and a key-on clears every latch
- **Basis:** decided by the user 2026-09-20. Section 7 asks that the device
  be able to tell "the inverter went away because the key was turned off"
  from "because we broke it". This is that distinction, and it turned out to
  be the whole of finding 3: the section 7 inverter-lost trip was measured
  to fire on the **normal end of every drive**, not on any fault. `0x051`
  outlives the key by a median 77 s.
- **The contactor gate through a key-off:** amended 2026-09-24 (review A1,
  B3). Nothing is lost: the engine cannot be cranked before the contactors
  close.
- **Why `0x592`:** the VCM and the HCU are the same module under two names,
  so this arrives from the **same transmitter as `0x051`**. Key state can
  therefore never be less *available* than the ~100 Hz anchor the whole
  design already depends on (though it is sent at 10 Hz, not 100 -- same
  liveness, not the same rate), and losing it means losing the VCM, which is
  the link-loss trip's territory rather than a new failure mode.
- **Context, a known limit: the signal name is not confirmed.**
  `epri-pt-bus.dbc` carries `IgnitionKeyState` with the comment *"not in
  plist sampling"* -- the name was inferred from the decompile, not read
  from the EPRI parameter list. What is measured is the behaviour in the
  table below. If the bit turns out to mean "powertrain awake" rather than
  "key", the gate still works and the numbers still hold, but the section's
  wording would need revisiting.

**What the measurements say.** Epoch-aware over 1943 captures -- see
`notes/artifacts/gen-inhibit/epoch_aware_rerun.py` and
`keyoff_spindown_check.py`:

| | |
|---|---|
| `0x592` present in PT epochs | **1045 / 1045** |
| VCM commands the generator (`B0` = `0x0B`) while the key reads 0 | **0 samples** |
| key-off leads the inverter going silent by | min **+0.034 s**, median **+0.302 s**, **zero negatives** |
| key-offs that would trip section 7 as it stood | **100 / 100** |
| longest *confirmed* inverter silence | **35.43 s** |
| generator turning while the key reads 0 | all **spin-down**, within 0.36 s of a key-off |

The zero in the second row is what makes rule 1 safe: there is no instant in
the corpus where the inhibit is needed and the key reads off. The last row is
the engine coasting to a stop -- confirmed independently by the ECM on
GMLAN `0x0C9`, whose `Engine_Run_Active` drops within 0.01 s of the key-off
and whose `Engine_Speed` falls below 50 rpm within 0.52-0.75 s.

**Two earlier claims are withdrawn, and neither should be reintroduced.** A
bus-blind measurement reported 23 samples of the VCM commanding the generator
with the key reading 0, and a 50-91 ms window in which the VCM asserted before
the key bit published. Both were artifacts of merging logger epochs -- one
`.log` can hold several disjoint recording windows in which the same wire
carries a different channel number. A transmit-gate clause of the form
*"or `B0` = `0x0B`"* was proposed to close that window; there is no window, and
it is withdrawn.

- **The trip needs no key awareness:** the key-ON inverter loss is the case
  worth catching, and the only non-key-off population in the corpus
  (`vtrux_20260714_112312_T2`, five events, with the amber warning lamp
  lit).

> **What those five events are** (corrected 2026-09-26, review decision 2).
> With the key on throughout, the BMS opens the main contactors at 20.1 s
> (`0x440` 12 -> 14 `ALL_OPEN_SHUTDOWN`); the inverter then drops out and
> returns five times (~1.1 s on, 0.7 s off) until the key-off at 28.3 s. They
> are the inverter falling offline *after HV was dropped mid-key-on* -- not a
> start-up event and not a permanently absent inverter. (A permanently absent
> one, fuse pulled, is never heard, so trip 3 cannot fire on it by design, and
> without it nothing can crank.) The device goes live **before** HV drops and
> stays live through it, so the trip fires on real traffic:
> `replay-shutdown-at-keyon` (the whole 0-225 s of the capture) goes live at
> 16.2 s with the contactors closed, trips inverter lost at 21.0 s, latched,
> and is cleared by the next key cycle at 49.1 s.

- **The fixtures:** `replay-rekey-short`'s source was replaced 2026-10-31
  (user): the old one, `vtrux_20260403_194203_T2`, is a bench replay whose
  three key-cycles were the replayer looping one.
  `replay-inverter-lost-keyon` was changed 2026-09-26 (decision 2); it was
  "must still trip". `replay-shutdown-at-keyon` was added 2026-09-26
  (decision 2).
- **No fixture from a whole multi-epoch file:** `20260403_194203_T2` has an
  epoch break at 176.44-184.22 s -- a 7.7 s total-bus dropout -- which
  replayed whole would inject a bus-loss the capture never contained. (That
  capture is a bench replay, not truck data, and its dropout is the
  replayer's; the rule stands for any capture. Corrected 2026-10-31, user.)
  Two of the three fixtures originally proposed were sourced from
  cross-epoch artifacts.
- **Status:** validated, but for the arm gate's torque sign, which the spec
  records as not yet resolved.

#### Five decisions the rules above did not settle
- **Basis:** all five were put to the user and approved.
- **1.** This is the one structural change and rule 2 is unimplementable
  without it: the worker's OFF branch in `gen_inhibit.c` never called
  `twai_receive()` -- it parked, delayed 50 ms and looped -- so a device
  that had aborted could not hear the key come back, ever. Before this, an
  abort stopped diag, and a latched device and a switched-off device were
  indistinguishable in a log -- both silent.
- **2.** The probe and the diag pages are IDs nothing on the truck consumes,
  and silencing the diag heartbeat at key-off would remove the telemetry
  exactly when the end-of-drive behaviour this rule exists for is happening.
- **3.** On the truck the cost is not a hypothesis -- `0x592` was present in
  1045 of 1045 powertrain epochs.
- **4.** This is what keeps the bus-loss latch meaningful: a key-off takes
  `0x592` with it, but so does a pulled connector, and if staleness counted
  as a key-off then every flapping link would clear the very latch that
  exists because it is flapping.
- **5.** The justification is that a key cycle is the reboot these latches
  were always documented to wait for -- section 7's own text says "cleared
  only by a reboot, which the relay dropping at truck sleep provides", and a
  re-key quick enough that the relay never opens is that event with the
  power never interrupted. Neither release survives on evidence either: M
  mode must be re-selected before `disable_monitor()` can see it again, and
  a low SoC re-latches after five valid `0x411` frames. Clearing them is a
  re-evaluation, not an override.
- **`fb_ever`:** the inverter powers up ~28 s after the bus does, so
  re-entering the gate with it still set would abort on
  `GI_ABORT_INVERTER_LOST` the instant the inhibit went live -- bug 2 of
  2026-09-19 reintroduced through a different door.
  - *Corrected 2026-12-08 (reviewer, from the key-on timing sweep, 6.2):*
    the "~28 s" ran from the bus wake. The inverter stops 0.15-0.36 s after
    a key-off and starts 0.30-1.86 s after a key-on. The reset is still
    required, and from 2026-12-08 it is done at every key-on, not only at
    one that clears a latch (user, Q39; section 7, "Trips 3 and 5").
- **Decision 1, the latch's exits:** corrected 2026-12-08 (user, Q39). The
  gate review (finding F9) found that it said the section 7 latch had the
  same exits as the section 6 one. Section 6 and the code clear the section
  6 latch only on a key-on or a reboot.
- **Status:** validated.

#### `0x592` cadence
The first replay built under 7.1 showed the transmit gate flapping, so the
signal's actual cadence was measured per (epoch, powertrain channel) --
`notes/artifacts/gen-inhibit/key_cadence.py`:

| | |
|---|---|
| `0x592` rate on every clean epoch | **9.97-9.99 Hz** |
| worst gap | **0.150 s** (`vtrux_20260323_220148_T0`) |
| gaps exceeding `cfg.fresh_us` (0.5 s) | **zero** |

Over three times inside the window. (The worst gap read 0.117 s until
2026-10-31, when the tester's re-measurement without the bench replays gave
0.150 s, the same under the old and the new bus resolver; user,
2026-10-31.)

The flapping was one capture, `vtrux_20260403_194203_T2`, where `0x592` reads
5.5 Hz and `0x051` reads 59.6 Hz instead of 100 -- both down by the same
fraction, so frames were being lost, not the truck changing its rate. It is
a bench replay, not truck data: the `:vtrux` app recording a desktop
replayer looping `generator-on-then-off.log`, and the frames were lost where
the replayer's transmit queue overflowed (corrected 2026-10-31, user; it
was read as a logger on the truck dropping frames).

- **Status:** validated.

## 8. Concurrency: the bus can be torn down under the worker

- **The port's teardown:** port step 1b (user, 2026-10-31); the paragraph
  described `can.c` before.
- **Which tasks called it** (re-audited 2026-09-24, review C2c/D5; `gvret`
  is no longer built): the SLCAN parser on a close (`C`), from TCP, UART or
  the websocket -- removed by section 3.2; the ELM327 `ATSP` path, only when
  the ELM327 protocol is configured -- barred while armed by section 3.2;
  the OTA handler -- refused while armed (9.3), so a no-op; and
  **`gen_inhibit`'s own HTTP setter** when switching into or out of OBSERVE
  with the bus up, because the listen-only change needs a driver
  re-install. After section 3.2 the last was the only realistic trigger on
  the truck, and it was a deliberate one.
- **The callers since 2026-10-16** (user): section 3.2 disables every caller
  but `gen_inhibit` and the OTA handler.
- **A forced quiesce reported:** it previously happened silently, which on
  an auto-armed unit is indistinguishable from never having armed.
- **The bench case:** before 2026-10-16 the setter called `can_disable()`
  from the httpd task while the worker was inside `twai_receive()`. Without
  the handshake that sequence is a crash, so it is the regression test that
  matters most here.
- **Status:** validated.

### 8.1 The worker state machine
- **Basis:** added 2026-10-16 (user). **Why:** the worker's ownership of
  the bus had grown as separate flags set in different places, and each new
  interaction (a quiesce meeting a pending mode change, an arm landing
  during an outside caller's teardown) needed its own rule. The OTA refusal
  and the ELM327 gate were each a check followed by a separate act; row 8
  makes the OTA refusal the worker's own decision. Lending the bus to other
  services was dropped rather than specified, because nothing used it on
  this device and nothing tested it.
- **The sleep state machine:** it was an uncoordinated caller that could act
  entirely on its own: on a low battery-voltage reading it called
  `can_disable()` and then light-slept, automatically and unattended.
- **Correction, 2026-09-19.** Earlier notes justified the removal by saying
  a cranking truck drops into the sleep-voltage range. **That is wrong for
  this vehicle.** The Vtrux has no 12 V starter motor -- the engine is
  cranked by the HV generator inverter (section 1) -- so cranking does not
  pull the 12 V system down the way it does on a conventional vehicle. The
  removal is still correct, but on the grounds in the spec, not on a
  cranking voltage sag. Do not reason from 12 V behaviour during a crank on
  this truck.
- **`wifi_mode` AP:** the `APStation` reconnect path calls
  `esp_wifi_stop()`/`start()`, which has no place on a device transmitting
  to a live powertrain bus. "Whatever the stored `wifi_mode` says": added
  2026-12-08 (user, Q39), from the gate review (finding F6).
- **A teardown waits for the frame on the wire (rows 5 and 6):** added
  2026-12-08 (user, F5). The gate review (finding F5) found that the
  teardown puts the transceiver in standby and stops the controller with no
  wait for a frame in transmission (`shared/twai_port/twai_port.c`, tag
  `2026.12.06`), while the restart path waits up to 1 ms (twai_port T12).
  A disarm on the pass after a `0x051` could cut the answer already on the
  wire, about 1 disarm in 25 by the share of frames that are `0x051`, and the
  other nodes then send an error frame. The wait is in gen-inhibit's worker:
  the interposer reviewer answered on 2026-12-08 that the interposer does
  not need it in shared code.
- **A teardown also removes a frame that still waits (rows 5, 6 and 7)** (user,
  2026-12-31, Q209). The wait of F5 ended at the first look that found no
  frame on the wire, so also with a diag page that waited for arbitration. The
  driver's stop came up to 1 ms later. If the bus became free in that time, the
  page started, and the stop cut it: one error frame.
  - **Measured** on the WiCAN OBD, `a309c337`, 2026-12-31: 18 of 300 disarms
    with an error frame, with a page waiting and the bus made free at the stop
    (`VERIFICATION.md` 12.4). The cut frame's ID cannot be read. That it is the
    page is the reading of the code.
  - **Row 9 (another caller tears the bus down) has no such wait:** the bus is
    already going down.
- **Row 6, the reply comes before the release** (user, 2026-12-30, Q191):
  the text had the release first. In the code, the reply goes out about 1 ms
  before the worker releases the bus. The user kept the code and changed the
  text. It does no harm: the bus counts as owned until the driver is down, and
  an update request waits for a later update point.
- **The engine monitor module** (user, 2026-12-30, Q188): it can run with the
  inhibit off (Q140), so it needs the bus by itself. OBSERVE is listen-only,
  and the module transmits.
- **Status:** validated.

## 9. Firmware integrity

### 9.1 The rollback gate
- **Why a deferred gate:** stock v4.13 sets
  `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=y` and makes the valid call at
  `main.c:401`, immediately after creating three FreeRTOS queues and
  roughly 100 lines before `config_server_start()` (the recovery channel),
  `can_init()` and `wifi_network_init()`. A build that fails in the HTTP
  server or WiFi bring-up is therefore marked valid **and** unreachable --
  precisely the failure rollback exists to catch.
- **Why CAN is not gated:** dropped from the gate 2026-09-10. Its report
  fired after `can_init()`, which only records the bitrate and does not
  start the driver -- the bit did not mean what its name said -- and a
  build that brings up the recovery channel but mishandles the bus is still
  recoverable.
- Cost 1,680 bytes; the correct behaviour was never a space trade-off.
- **The WiCAN rehearsal as a bring-up precondition:** user, 2026-10-04. It
  is postponed until after the port (user, 2026-11-05).
- **The board's bootloader:** user, 2026-12-12 (Q74, Q78). What exposed it:
  B27 on `7edc49af`, try 1 (`VERIFICATION.md` 9.1, "B27 on the flight code,
  `7edc49af`"). The WiCAN carried the jammer test image's bootloader, with
  rollback off, from that image's USB load on 2026-12-08 until 2026-12-12.
  A new image then booted already valid, and the faulty one was not rolled
  back. Truck night 1 and the full run `29cc` ran on that bootloader. The
  rule for every board is `shared/boards` B8 to B11 and its `VALIDATION.md`.
- **Status of the board's bootloader paragraph:** validated.
- **Context, a known limit: what such a test cannot establish.** The bench
  bootloader is built from the project's own IDF with the rollback flag
  set. A serially flashed WiCAN runs that same bootloader, because
  `idf.py flash` writes it at 0x0 (this unit: byte-identical;
  `VERIFICATION.md` 9.1). A WiCAN that has only ever been updated over the
  air still runs MeatPi's bootloader. OTA cannot replace it, and it cannot
  be tested directly, so for that unit a bench pass is a strong inference,
  never a demonstration.
- **Context, a known limit: rollback on the v5.4.2 bootloader is not yet
  demonstrated** (user, 2026-11-03). The bench pass above was on v5.4.1, on
  the X2's ESP32-S3, and is not re-run. The WiCAN rehearsal, after the
  factory reset, is what demonstrates it. That ESP-IDF's rollback logic
  (`bootloader_support/src/bootloader_utility.c`) is the same file in
  v5.4.1 and v5.4.2 is context, not basis.
- **The watchdogs:** verified against upstream config and the ESP-IDF
  watchdog documentation (2026-09-19). An image that boots and then hangs
  therefore produces no reset from either, no rollback if it has already
  self-certified, and on a device with no console no visible signal at all.
- **Status:** validated for the gate; basis pending for rollback on the
  v5.4.2 bootloader, until the WiCAN rehearsal.
  **Changed 2026-12-04 (gen-inhibit reviewer): validated.** The WiCAN
  rehearsal ran on the WiCAN's v5.4.2 bootloader (the `3d88d5c1` build) and
  rolled the `_flt` image back (`VERIFICATION.md` 9.1, "The WiCAN rollback
  rehearsal, B27"), which is the condition the user set on 2026-11-03.

### 9.2 The OTA upload path
- **Items 4-6** rest on `shared/wican` W12-W14, whose basis is in
  `shared/wican/VALIDATION.md` (user, 2026-11-07). **Status:** validated.
- **Stock v4.13's handler satisfies none of items 1-3.** It
  overruns its scratch buffer on every upload and retries a timeout
  forever. Those defects, how they were reproduced, and the fixes are
  recorded in the working log and in
  `notes/artifacts/gen-inhibit/rollback-test/ota_defect_writeup.md`; they
  are history, not part of the specification.
- **Decided 2026-09-19: the handler is patched and stays patched.**
  Reverting to stock would mean accepting an upload path that corrupts
  adjacent memory, survivable only while the linker happens to place
  nothing live after the server's static data, which changes whenever a
  component is added or removed. It is additionally not a fixed quantity:
  the overflow size is the multipart preamble length, which the uploading
  client chooses, so it varies by browser and tool rather than being a
  property of the firmware.
- **The success reply is recorded, not judged:** user, Q27, 2026-12-06.
  In row 27's chain run of 2026-12-06 (`gen-inhibit-bench_20261206T001101_f6f3`),
  one upload after a power cut was taken, and the device then ran the new
  image, but no reply reached the client. The handler starts its 2 s restart
  timer before it sends the 303, so a slow link can lose the reply. The
  device's state is what row 27 needs. Unlike 9.3's refusal, a lost success
  reply leaves nothing wrong on the device.
- **Status:** validated.

### 9.3 OTA is refused while armed
- The worker makes the decision since 2026-10-16.
- **The flash write with the cache off:**
  `CONFIG_SPI_FLASH_YIELD_DURING_ERASE=y` with `ERASE_YIELD_DURATION_MS=20`
  disables the instruction cache in blocks of up to 20 ms. On the
  powertrain bus at 2250 fps that is ~45 unserviced frames and two
  consecutive missed 10 ms slots, against the at-least-64-frame receive
  queue of 5.1 item 1.
- **The refusal judged at the client:** user, 2026-11-19. B21 had read the
  403 and the connection's end from a Wi-Fi capture (the addendum of
  2026-10-16: on `c65c45e` a RST straight after the 403 could cost the
  client the reply). What the spec needs is the reply reaching the client,
  and a client that keeps every byte (a raw socket) shows that directly. The
  connection's end is recorded. madhouse-debian has no Wi-Fi adapter, and
  the phone it reaches the device through can add or hide a RST.
- **Status:** validated.

### 9.4 Image budget
- **Basis:** stock v4.13 occupies 1,644,288 of 1,781,760 bytes, **92 % of
  its slot**, which is not enough. **Bluetooth is where the space is.** The
  `bt` component and its libraries are ~373 KB, against ~6.5 KB for all of
  `ftp`, `gvret` and `realdash` together -- the linker already discards
  truly dead code, so source line count is a poor proxy for flash. The
  removal is held: user, 2026-10-17 and 2026-10-26.
- **Status:** validated.

## 10. Diagnostics

- **Basis:** modelled on the 914 telemetry approach but simpler. The schema
  and DBC moved from reverse-it 2026-10-24; the reverse-it copies are
  frozen at schema 7.
- **The 240 ms step:** user, 2026-09-29. At 300 ms and five pages the
  repeat became ~1.5 s, and in six host scenarios the reason cleared before
  its page came round. (Schema 4 had four pages at 300 ms.)
- **Diag as telemetry-class frames:** 2026-09-27 (user).
- **The skips page:** user 2026-09-27, confirmed 2026-09-29. Why a CAN page
  and not only the status page:
  - a skip means the generator inverter acted on the VCM's real command for
    one cycle;
  - the existing pages show only the trip that three skips within 1 s cause
    (abort reason 15);
  - isolated skips therefore leave no trace in a truck log, and nobody is
    connected to the status page during a drive.
- **The status-page-only counters:** user 2026-09-29. This replaced the
  2026-09-27 wording, which put all of these on the same page.
- **Nothing on the truck in `0x7F0`-`0x7FF`:** measured 2026-09-25, all
  2,204 captures, `notes/artifacts/gen-inhibit/diag_id_allocation.txt`:
  zero frames in that range, while the same scan finds `0x7DF`, `0x7E0` and
  `0x7E8` in hundreds of captures. Before that scan the claim had been
  repeated six times across the two components' documents with no
  measurement behind any of them. (The fourth page briefly shipped in
  development as `0x7F4`; review caught the clash before any hardware run,
  2026-09-25.)
- **The pages' further fields:** required 2026-09-24 (review B1, B3, C1,
  C2), then still to be allocated; allocated with schema 4's `0x7F8`.
- **Diag must not delay an inhibit frame:** review A4.
- **`0x7F3`:** schema 8, port step 0c; user, 2026-10-19 and 2026-10-25.
  `diag_fw_ver` stays until stage (b): user, 2026-10-25.
- **Corrected 2026-11-08 (user):** the build-id paragraph read "Builds of
  one commit give one image hash in worktrees of one clone (shared/tools
  R5), since reproducible builds are on (port step 0b)". shared/tools R5,
  narrowed 2026-11-07, no longer promises that once the clone grows. Builds
  are compared by code hash, and the image hash only identifies one binary
  (user, 2026-11-08, in the charge-interposer reviewer's session, relayed by
  the methodology owner).
- **No misfit in a real build:** user, 2026-11-23, in the reviewer's
  session. shared/diag D3 leaves what follows a misfit to each project. A
  runtime reaction (a status-page count or a bit on the wire) was proposed
  and rejected: a misfit is a firmware bug, so it is stopped by the build
  and the tests and never handled on the device. Reading of
  `gen_inhibit_core.c` (implementor, 2026-11-23): the core already caps
  `tx_fail`, `ctr_steps_bad`, `rx_errors` and `tx_queued_behind`, and every
  other field fits by its C type or enum range.
- **Schema 9, the table from the DBC and `diag_fw_ver` retired:** user,
  2026-10-25 (the hand-kept revision goes in stage (b)) and 2026-11-23 (the
  schema 9 text: both bytes reserved and sent 0, renamed with
  `RenamedFrom`, tools gating on it moved to `diag_schema_ver`, the rev
  table kept as history); shared/diag D3 (2026-11-23) for the generated
  table.
- **Schema 10, `diag_arm_block` 16 `soc_low`:** user, 2026-12-08 (Q39, F7,
  Q41). The gate's SoC test (spec 7 condition 2) needs its own reason on the
  wire; value 9 widens to cover the BMS wake guard. An appended value bumps
  the schema (`diag/wican_diag_schema.md`, "Versions").
- **Schema 11, `diag_arm_block` 17 `boot_writes`:** user, 2026-12-08 (Q43),
  for spec 7 condition 10. Schema 10 was in no build; it is still a version
  of its own, because each schema version has one layout hash in the DBC's
  history.
- **Status:** validated.

## 11. Control surface

- **The JSON's additions:** 2026-09-24.
- **`decide`:** added 2026-12-12 (user, Q68). Before it, PASSIVE reported
  no decision timing: `response` covers real transmits only. So a PASSIVE
  truck night could not show the cost of the decision, which runs between
  the receipt of a `0x051` and the queueing of the answer (`gen_inhibit.c`,
  `gi_on_frame()` in the worker).
- **The counter check on the aborting frame:** changed 2026-09-26 (user).
  The TX_LATE path used to return before this bookkeeping, so the next
  `0x051` failed the +1 test and `ctr_bad` reported a dropped frame that
  was never dropped, and `rx_gap` recorded a doubled gap.
- **`drv`:** added 2026-09-26 (user).
- **The controller's error state:** added 2026-10-06 (user). The three
  exist because without them a bus-off reading on the bench is an inference
  from proxies. The 2026-10-06 bus-off run
  (`notes/artifacts/gen-inhibit/runs/tec_busoff_sweep.json`) was the first
  to read the state directly: `state` showed `bus_off` while `bus_on`, then
  meaning "driver installed", still read `true`.
- **`bus_on`:** changed 2026-10-06 (user). The reason: in the 2026-10-06
  bus-off run the device sat bus-off and silent on the bus for 42.1 s while
  `bus_on` read `true`. The change bumped `diag_schema_ver`: no layout
  moved, but a decoder holding the old meaning would read the bit correctly
  and interpret it wrongly. It also bumped `diag_fw_ver` (user,
  2026-10-07), under the schema doc's rule for a correctly parsed value
  that must be interpreted differently. The read rule was reworded
  2026-10-07 (user).
- **The scheduler counters:** added 2026-09-27 (user); one page for
  everything, user 2026-09-29; the balance terms and `standdown`, added
  2026-10-16 (user).
- **RESPOND's on-time counts:** added 2026-10-12 (user). RESPOND's clock
  starts after the dequeue, so time a frame spent queued is otherwise
  invisible in its own figures.
- **Uptime and reset reason:** added 2026-10-09 (user). With USB unplugged,
  the only way to see a reboot was a status request that stalled past a
  time limit (2026-10-09 bench); the truck has neither a stall threshold
  nor a USB console. `reset_reason` tells a supply event from a firmware
  one, the question the 2026-10-09 boot loop left open. An unrecognised
  value as a string: user, 2026-10-12.
- **A reboot confirmed by uptime:** added 2026-10-14 (user).
- **`elf_sha256`:** added 2026-10-14 (user). Why: `0x7F3` carries only the
  hash's first four bytes (section 10), and the page carries all of it, so
  the page ties a reading to one image file beyond doubt. The image file
  carries the same value in its descriptor, so the two can be compared.
- **`boot_sha256`:** added 2026-12-12 (user, Q74: the truck check of the
  bootloader without USB; option (a), on the page, so no diag schema
  change). Computed at the first page request so that the boot path and the
  CAN path do not change. No CAN sign can stand in for it: `arm_block` 17
  (condition 10) is masked by 9 for the wake guard's 1.5 s, and the gate
  marks an image valid at about 1 s (gen-inhibit tester, 2026-12-12; run
  `29cc` A4).
  `null` on a failed read or a header that does not parse, until the next
  boot: user, 2026-12-13 (Q85). The implementor's code already did this;
  a value that is never computed cannot be mistaken for a hash.
- **Trip 6's error history:** added 2026-10-12 (user); `err_n`'s cap added
  2026-10-14 (user). The reason: on 2026-10-10 a re-arm latched trip 6 with
  `bus_error` reading 0, and nothing on the page showed the history it
  acted on.
- **Refused transmits:** added 2026-10-12 (user).
- **One snapshot:** added 2026-09-29 (user). Until then nothing stopped a
  reading from mixing values from before and after one update, which can
  unbalance 5.2 item 6's check on its own.
- **The worker makes the copy** (user, 2026-12-29, Q165): the critical section
  before it stopped the worker only on one core, and the WiCAN Pro runs the
  network on its other core (`shared/boards` B12, `shared/state_copy`).
  - *100 us on the WiCAN OBD* (user, 2026-12-31, Q212; it was 50 us): with
    the worker's copy, the median of 200 copies on the bench was 37 us in OFF
    and 49 us in INHIBIT during a replay (2026-12-31, `man` of `60d6cfdb`).
    That left 1 us to the old limit, which came from the copy before Q165: its
    most common times were 13 to 22 us. 100 us is about 2.5 % of the shortest
    gap between two `0x051`, 3.97 ms.
  - *A copy that nothing interrupts:* the longest times in the older records
    (20 to 401 us) include an interrupt or a task between the copy and the
    clock reading. So the limit does not cover them.
  - *200 us on the WiCAN Pro* (user, 2026-12-30, Q194): on the bench Pro,
    2026-12-29, the median copy was 35 us and the longest 110 us. In the
    first run, 186 of 2603 were over 50 us. It is not known whether something
    interrupted those. 200 us is about 5 % of the shortest gap.
  - *1 s:* the worker's longest receive wait is 200 ms.
- **Uptime and reset reason without the worker** (user, 2026-12-29, Q177):
  both come from the chip (`esp_timer_get_time()`, and `esp_reset_reason()`
  read once at boot). With them, a page without the worker's answer still
  shows whether the device restarted.
- **Status:** validated.

## 12. Bench requirements

- **The full-bus replay:** added 2026-09-24, review A4.
- **Why an independent witness:** the laptop tool transmitted at half rate
  for a whole truck session and its own instrument could not see it; an
  independent logger caught it.
- **Why hardware timestamps:** host-side receive times on a USB adapter show
  transfer batching -- physically impossible sub-millisecond gaps and
  residuals into the tens of milliseconds.
- **The interposer's presence controlled:** user, 2026-10-04.
- **Status:** validated.

### 12.1 Reading the result
- **What the device's own figure measures changed on 2026-09-25** (review
  C1). Before, `response` was RX to *queueing* the inhibit frame. It is now
  RX to the device observing completion. It therefore reads higher than
  every earlier figure by about one frame's air time plus up to one loop
  iteration of scheduling, so a post-change sweep is not compared with the
  2026-09-20/22 numbers without allowing for it.
- **"Queueing" for the probe:** clarified 2026-09-27 (user), with the
  section 5.2 transmit scheduler: handing the probe to the driver is what it
  meant when the earlier record was taken (`VERIFICATION.md` 12.1). The
  scheduler runs immediately after anything is queued, so with an empty
  transmit buffer the handover is as prompt as the old direct call.
- **Void arms:** user ruling, 2026-11-19, option C of the gen-inhibit
  reviewer's question Q-VOID.
  - The background: the bench tools had grown their own rule. Only a failed
    clock fit made a check read VOID; arms void for any other reason were
    judged as normal arms, except in B22, where any VOID was INCONCLUSIVE.
  - What exposed it: the XPS baseline on `e3d9437`. Its B3 had 5 RESPOND arms
    void on attribution (the device's `tx_ok` about 1498 against the
    witness's about 2000). Carried as void, B3 reads VOID; dropped, it FAILs.
  - The ruling: the listed reasons, all an incomplete stimulus or reading,
    make the check VOID.
  - Attribution waited on the tester's check of whether the 20 s re-arm
    resets `tx_ok`. If it did, the attribution check would count both sides
    over the same window, the baseline B3 would be judged again, and
    attribution would join the list. Otherwise it went back to the user.
  - **The re-arm check, 2026-11-19 (tester, read from the records of the
    baseline B3's RESPOND arms 1-5):**
    - In each arm the mode-3 POST went at 20.000 s, and its reply came at
      20.03-20.05 s.
    - All 2000-2001 probes the witness saw lay before that POST.
    - `tx_ok` (1497-1499) equalled, arm by arm, the count of device `0x051`
      frames after it. `ctr_ok` and the `rx_gap` count were each `tx_ok`
      - 1, with a 10.0 ms mean gap: about 15 s, from 20 s to 35 s.
    - Counted over the same window, device and witness agree in all five.
    - This matches the spec's "The count resets on every arm, as `tx_ok`
      does".
    - So attribution joins the list as a same-window comparison.
    - Its limit: the records hold no device read before the POST. The reset
      shows in which window the counters cover, not in a reading taken
      before and after.
- **Status:** validated.

### 12.2 Fidelity the simple bench does not have
- **Batched timestamps** (measured 2026-09-26). The truck logs are
  BUSMASTER 3.2.2 with a 0.1 ms tick, but frames are stamped in ~1 ms
  batches: up to 26 frames share one tick, most consecutive gaps are
  exactly zero, and the commonest nonzero gap is exactly 1.000 ms. Replayed,
  VCM `0x051` gaps were squeezed to 2.8 ms.
- **A perfect grid:** the earlier offline bench transmitted on an exact
  10 ms grid and showed 0.6 ms of phase error where the truck showed
  2.9-3.9 ms.
- **The supporting signals:** corrected 2026-09-24, review B2: the list
  previously named `0x644`, which the firmware never reads -- the laptop
  tool only displayed it -- and implied `0x471`/`0x054` were required to
  arm, which section 7 deliberately does not require.
- **The frame-acceptance model:** changed 2026-12-28 (user, Q120). The
  bench scores against the counter-validating models only. Truck data rules
  out accept-newest and per-frame: in 208 starts blocked with B0 `0x08`, the
  inverter's torque stayed at a peak of 28 counts or less, where those two
  models predict up to 1703 (`shared/models` `gene/gene.md`, check C1, tag
  `2026.12.28.2`). Not told apart by the data: the strict counter rule from
  the tolerant one. A receiver that acts only when several commands in a
  row agree is a hypothesis the data does not exclude.
- **The scripted start's cadence:** corrected 2026-12-28 (user, Q118). The
  old figures (each attempt 1.09 s, a retry every 9.59 s with zero
  variance) were from 2026-09-06 only. The VCM's start request is now
  modeled from 246 requests on 2026-09-06, 2026-12-13 and 2026-12-15, 214
  of them blocked (`shared/models` `vcm/vcm.md`, "The request" and check
  C3, tag `2026.12.28.4`). A blocked attempt fails at T = 2.25 to 2.54 s,
  and the next one begins 2 T + 5.01 s after it, 9.51 to 10.09 s. The
  spacing follows T, so it is not one constant. Fed the truck's own
  `0x054`, the model ends 246 of 246 requests as the truck did. The first
  figures written on 2026-12-28 (torque for 2.29 to 2.55 s, the next
  attempt 9.59 to 10.12 s later) were from C3 at tag `2026.12.28.2`, which
  dropped one failed start.
- **Status:** validated.

### 12.3 Emulation: what must be provable without hardware
- **Basis:** added 2026-09-24 (review, section E). The goal, in the user's
  words:

> We should be able to make functional code changes (state machine, etc.)
> and, as long as they do not change hardware mechanics, flash them on the
> truck after only an emulation run. This is why we need to expand the
> emulation to handle as much as reasonably possible -- to limit what would
> either be a risky flash or require setting up the bench again.

- **Item 1:** trip 7's controller-reported form: changed 2026-10-14 (user).
  The driver-level fake is shared: user, 2026-10-17. (Until 2026-10-31 the
  item said the HAL fakes would not share, which the 2026-10-17 ruling had
  already overtaken.)
- **Item 2:** goldens cannot catch a rule that is wrong in the golden too --
  review A1 found exactly that, a false `low_soc` blessed as correct.
- **Item 3, settings:** the tick, user, 2026-10-25; the release log levels
  (user, 2026-10-25), adopted at port step 1a2.
- **Prod builds:** user, 2026-10-05; moved to the shared tooling at port
  step 0 (user, 2026-10-25). The branch refusal is retired: identity no
  longer depends on the branch (port plan goal 11), and `prod_build.py`
  retired with this change. NO REFERENCE rather than FAIL: changed
  2026-10-07 (user): a bench image is normally built on a dirty tree, so a
  FAIL would fire on every bench run and mean nothing. **The reason for prod
  builds:** ESP-IDF fixes the image name, `project_name` and the embedded
  version when CMake configures, not when it builds. An incremental build
  after an edit can therefore produce new code under an old, clean-looking
  name, and no other check catches it if the edits are then reverted
  (2026-09-29: five edited files rebuilt as `5364648`, overwriting the
  verified image of that name). Results carry by code hash: shared/tools
  R3, user, 2026-10-19; no longer by byte comparison against an md5.
- **During the port:** user, 2026-10-25.
- **The version and name as labels:** port step 0c; user, 2026-10-19 and
  2026-10-25; the variant suffixes stay, user, 2026-10-25. This retired two
  rules of 2026-10-13: "every build names its image from the tree it
  compiled" (the naming module that re-ran on every build) and "the name
  enters the build once" (the `0x7F3` hash of the name).
- **The switch classification:** added 2026-10-13 (user). Taken from the
  build's own record, changed 2026-10-13 (user): a switch can live in a
  CMake file with no `#if` at all, as the restart trial's linker wrap did.
  The third class (not a switch) added the same day (user). The stock
  feature class added 2026-10-16 (user). CMake build options, never Kconfig:
  shared/tools R20, user, 2026-10-25; the four stock-feature switches moved
  with the stock code into `shared/wican` at step 1a (user, 2026-10-25); the
  SLCAN command switch the same, user, 2026-10-29. What a build option is:
  added 2026-10-13 (user).
- **Item 5:** section 5.2, 2026-09-27.
- **Three layers:** added 2026-12-12. The user asked for the line between
  interception timing and decision logic, after the first truck night
  (2026-12-11): "The timing characteristics of the inverter command
  interception are going to stay the same, while what is done with it
  could change over time." The split and the classify rule: user, Q67. The
  tier for layer B, emulation then one PASSIVE truck night: user, Q70. The
  `decide` ceiling: user, Q68. The rule that a layer B change adding work
  per `0x051` is layer A until the ceiling exists: the reviewer's, accepted
  by the user with Q67 and Q70 (2026-12-12). **The fixed 1600 us limit**
  replaced the bench-run ceiling and that rule (user, Q97, 2026-12-15).
  Test A on the truck, 2026-12-15, read `decide` max 1,373 us in a live
  INHIBIT hold, above the bench run's 1,315 us, while the witness found every
  answer on time (slowest 1.67 ms after the VCM's frame;
  `notes/vcm-start-giveup.md`). So the bench max is not the truck's worst
  case. The user asked which value is too high; the limit is derived from
  the answer's deadline (spec 12.3). The truck-only list comes from
  night 1 (`gen-inhibit-truck-bringup.md`, section 1): every finding of that
  night was a decision input or power. Interception was not exercised on the
  truck that night: no RESPOND and no transmit.
- **The 1600 us limit after the gap correction:** user, Q111b, 2026-12-27:
  option (a), keep 1600 us and reword its basis. The old basis took the
  shortest gap as 4.69 ms. The truck's shortest is 3.97 ms (section 5), which
  leaves about 1.03 ms for the decision. The limit is now set for
  availability, not safety: an answer that misses is counted as a skip,
  whether it was withdrawn or reached the wire late (spec 5.2), and three
  skips in less than 1 s latch trip 7. The option not taken: a limit of 1030 us. It would need a
  faster decision and would block the cut-over, because truck test A read
  1,373 us in INHIBIT and the bench reads 1,173-1,315 us. The spec 12.4 row
  "The shortest truck gaps" tests what the 1600 us limit allows at the
  shortest measured gaps (user, Q111d and Q114, 2026-12-28).
- **A missed answer may reach the wire late:** corrected 2026-12-28 (user,
  Q123). The 12.3 text and the 12.4 row written on 2026-12-28 said a missed
  answer is always withdrawn. That contradicted spec 5.2 item 5 and trip 7.
  The device can withdraw an answer only if it sees the VCM's next `0x051`
  before it hands the answer to the controller. A worker preempted after
  the handover cannot. The tester's host run on `a2f31980` exposed it
  (`VERIFICATION.md`, 12.4, "The shortest truck gaps, host halves"): with
  the 2.39 ms preemption, late answers reached the wire and were counted as
  skips, with no trip 7 in the realistic cases. A late answer carries a
  counter the inverter has already used, and the truck's inverter checks
  the counter (`shared/models` `gene/gene.md`, check C1).
- **Emulation cases from truck nights:** user, Q69, 2026-12-12: "yes". The
  truck's records of each night become emulation cases.
- **The error spread on the truck:** user, Q69, 2026-12-12. Way 1 is the
  primary way. On the current code, the witness's error records are compared
  with the `err_n` steps on the page. A step of 2 or more from one error
  means that error's interrupts spread over more than W (7). Way 2, the
  error-timing build, stays available if way 1 shows it is needed.
- **Status:** validated.

### 12.4 Required tests
- **Basis:** consolidated 2026-09-24 from the review (D1-D9). Each row
  carries its own ruling's date and the review item it came from.
- **The private TWAI abort on the WiCAN Pro** (user, 2026-12-29, Q179): the
  tester found three sites in the Pro's image, all in the pinned
  `twai_port`'s ESP32-S3 file. Two belong to T17, and only the kept-driver
  switch calls them. `twai_port.h` gives `kept_driver_switch` as false, and
  no gen-inhibit source sets it, so they cannot run.
- **No error frame at an arm** (user, 2026-12-30, Q192): the tester's bench
  runs on the WiCAN Pro found error frames on the witness just after an arm.
  The rate was 11 in 1200 arms, with the driver's start order of `twai_port`
  tag `2026.12.29.4`. With the transceiver out of standby before the
  controller starts, it was 0 in 1200 (Fisher's exact test, two-sided,
  p = 0.001). The arms of the two images were alternated, on the error-timing
  build. `shared/twai_port` T4 has the order, and its `VALIDATION.md` what is
  known of the cause.
- **Why 500 arms:** at 11 in 1200, a run of 500 arms sees no error frame about
  1 time in 100. A run takes about 40 minutes.
- **An abort in the arbitration field, on the hardware** (user, 2026-12-30,
  Q199): the user asked for a test that proves the loop of 5.2 item 4 for both
  chips' reactions. Before it, only the abort probe's own loop had been shown
  to meet them on the hardware (item 9 of 5.2: the C3's needed 1 or 2 aborts;
  on the Pro, 11 of 78 first aborts landed in arbitration, and each removed
  the frame). The product's scheduler had been shown to meet them in
  simulation only.
- **A second abort is expected on the OBD, and possible on the Pro:** on the
  Pro each such abort removed the frame. On the X2, with the same chip type, it
  had no effect in 6 of 78 and 8 of 78 trials (`twai_port` VALIDATION T17,
  T23). Why the two boards differ is not known.
- **Why a test build:** the read and the abort are one critical section, so
  normal traffic seldom puts an abort into the arbitration field.
- **Both boards:** the WiCAN OBD showed 0 in 421 arms with the old order.
  Why it differs is not known. At the Pro's rate, 421 arms would see none
  about 1 time in 50.
- **Status:** validated.

## 13. Known not to be implemented

Section 13 is the spec's status list, and its entries carry their own
rulings and figures. The 2026-10-04 audit was the reviewing session's,
user-approved; the trip 6 count entry was added 2026-10-21 (user, tracker
B6); the mode 3 clarification is the user's, 2026-10-04; the gate not
cleared is the user's decision, 2026-09-20.

- **Corrected 2026-11-08 (user):** the mode 3 clarification defined
  code-identical as images differing "only in version, project name,
  build-time, hash (including `git_version`) and checksum bytes". It now
  means the same code hash (shared/tools R2), by the same ruling as
  section 10's correction. R2 does not blank `project_name`, so a build of
  another variant no longer counts as code-identical; the auto-arm build is
  tested in full in any case (the same entry's "Arming").
- **Changed 2026-11-26 (user, tracker F2 and F3):** the "Bench, an
  existing harness lacks the case" entry is deleted, because
  `interlock_bench.py` (B20) covers every case in it and passes 28 of 28
  on every full bench run in `VERIFICATION.md`. The truck power-on-to-live
  item moves to the bench: the switched 12 V supply makes a cold power-on
  on the bench, so the truck no longer has to measure it. The "not
  written: a WiCAN truck bring-up procedure" line is deleted: the user's
  two-phase framing of 2026-11-26 is the bring-up framework, and no
  prescriptive procedure is written. The user runs the bring-up; the
  reviewer session helps, to catch obvious missed steps.
- **Added 2026-11-26 (user, tracker F6):** the re-review line. The user
  ruled that the adversarial review of `4c3afb4d` is the fresh-session
  re-review the gate waits on, and that the missing bench capabilities
  come before the prod build's suite and the truck.
- **Changed 2026-12-01 (user, Q12):** the block "Known not implemented,
  from the section 12.4 audit of 2026-10-04" is deleted with its only
  entry, "Bench, waits on the switched 12 V supply". The entry is
  implemented. `VERIFICATION.md` 12.4 measured it on the 5725cc40 auto-arm
  image, 5 cycles each:
  - cold power-on to live: 0.715-0.717 s (12 V on to boot 0.398-0.399 s,
    boot to live 0.315-0.318 s);
  - restart to live: 2.498-2.708 s, of which about 2.0 s is the device's
    reboot timer (boot to live 0.193-0.406 s).

  Power-on adds no start-up step that delays live.
- **Status:** validated.

## 14. Open questions

Questions, not requirements; nothing here binds an implementation. Each
carries its own date and source.

## 15. Toolchain
- **Basis:** ESP-IDF v5.4.2 from port step 1d (user, 2026-11-03); the
  bootloader updated with the app, flashed by USB (user, 2026-11-03, at
  1d).
- **Status:** validated.

## 16. Related

A list of files, not requirements.
