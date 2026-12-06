# Shared bench: validation

Why each requirement in this component's specs is written as it is. Test
evidence that the code meets them goes in `VERIFICATION.md` when there is
code to test. Each entry has a **Basis** and a **Status**: *validated*, or
*basis pending*, saying what is missing.

Started 2026-11-28 by the gen-inhibit reviewer, at the user's request, with
the rulings of that day on `DEVICES-SPEC.md` section 2, the bench supply.
Earlier rulings stay where they are written in each spec. They move here
only when their requirement next changes.

**Where things are.** The bring-up plan for the supply is
`$REVERSE_IT_DIR/projects/vtrux/notes/plans/korad-supply-bringup.md`. Its
step 1, an audit of the parked code on `shared/bench/korad` `c094243d`
against `DEVICES-SPEC.md`, raised the questions these rulings answer. Some
answer questions the gen-inhibit tester asked on 2026-11-21 (Q1-Q8), which
the gen-inhibit reviewer had answered that day and then withdrawn, because
the user had not asked for the work to start.

## DEVICES-SPEC.md

The 2026-11-29 changes follow a fresh read-only review of the code and the
install guide at tag `2026.11.28.5`, done at the user's request. The user
set its scope: "we don't need to defend against any possible nefarious
activity on the computer, generally only need to defend against the agent
fat-fingering things. simplicity is generally better."

### Section 2's header

- **The rules guard against a session's mistakes, not supply hardware
  faults** (user, 2026-11-29: "we do not need to protect against supply
  hardware faults at all").
- **K8's sequence is the client library's** (user, 2026-11-29: "clients
  should be able to skip features but only in ways that it just results in
  faults for them if they use it wrong, as long as we make sure everything
  is fail safe on the service side"). The gen-inhibit reviewer's audit
  that day found every rule whose skip could be unsafe already in the
  service: K3, K4, K6, K7 and K8a. A client that skips K8's off before a
  run, its order of writes, its settle check or its off at the end affects
  only its own run. The output stays within the limits, and a release
  still turns it off.
- **Status:** validated.

### K2. One owner

- **Every local user may connect to the socket** (user, 2026-11-29: "we
  only need to prevent other users from writing. (we don't care if another
  agent session randomly tries to read as long its safely read-only, what
  we do care about is an agent session getting agressive and trying to act
  as another user to try to grab access to the supply)"). K7 already
  limits writes to the process that holds the bench, or a child of it.
  The group that limited the socket did not reach the running sessions
  until they started again from a new login (the review's finding A1).
- **Status:** validated.

### K3. Limits

- **The suite tier is in the root-owned configuration** (user, 2026-11-28:
  "the LLM has no authority to raise the bench settings"). The service runs
  from a `shared/main` tag and holds no project code, so it cannot read a
  suite's limits from that suite's committed code. If the client sent them,
  a session that edits its suite code could raise its own limit up to the
  absolute one. The other option, a check in git of the commit and path
  the client names, needs git and read access to the repo for the
  service's user. With the limits in the configuration, the spec's header
  ("code that sessions and the bench scripts they edit cannot change or
  bypass") holds for both tiers.
- **One tier, from 2026-11-29** (user: "suites should have the freedom to
  call what they want within the root-installed limits without having to
  'reinstall' anything"). The suite tier replaced above is gone. The
  2026-11-28 ruling still holds for the one tier: sessions cannot change
  the root-owned limits.
- **Status:** validated.

### K4. Every write is read back

- **The output's state is read after each write** (user, 2026-11-28: "we
  check on any write though (in case a garbled write ends up turning it
  on)"). The service no longer watches the output between requests (K5),
  so each write is where it checks that the output is in the state the
  holder's writes left it in.
- **Status:** validated.

### K5. The measured output is not checked

- **No check at all, from 2026-11-29** (user: "we do not need to protect
  against supply hardware faults at all"). The service refuses every
  setpoint above the limits before sending it (K3), and reads back each
  write (K4). So a measured voltage above the setpoint or the limits can
  come only from a fault in the supply's hardware. The check also latched
  false faults: after a step down with no load, the next write could see
  the old voltage (the review's finding A5). The entries below record the
  check as it was before this ruling. The bench-log error latch moved to
  K8a.
- **No watch between requests** (user, 2026-11-28: "no live watching. we
  rely on the supplies own internal protections for 'live' action"). The
  supply's own over-voltage and over-current protection, which the user
  sets by hand (K8b), acts while the output is on. The service checks the
  measured voltage at each write instead of polling it.
- **A garbled or missing answer is a fault** (user, 2026-11-28, D8). A
  check that cannot read is not checking. Asked as Q7 on 2026-11-21.
- **The higher setpoint at a step down** (the gen-inhibit reviewer's
  wording, put to the user with this text, 2026-11-28). The setpoint drops
  at once, but the output falls only as its load and the supply's own
  circuits discharge it, and slowest with no load. A check against the new
  setpoint alone would read that fall as an over-voltage. Bring-up step 4
  steps down with the output on and no load, to measure the fall.
- **An unexpected error in the bench-log check latches** (user,
  2026-11-28: "yes keep the latch"; found by the gen-inhibit reviewer in
  the step 2 code, `shared/bench/korad` `13fb64b3`). Such an error is a
  fault in the service's own code. While it lasts, nothing checks the bench
  log, so K8a cannot act. An unreadable log is different: the service knows
  what it read, and K8a handles it with no latch.
- **K8a names its cases, and K5 takes every other error** (user,
  2026-11-28: "yes"; the charge-interposer reviewer's wording note). With
  no boundary, one failure could be read under either rule, and only K5's
  latches. With the cases named, a test can put each injected error in
  exactly one rule.
- **Status:** validated. The tolerance is gone with the check.

### K6. A latched fault

- **The off command is retried** (user, 2026-11-28, D4). When a fault
  latches and the output does not read back off, the output may still be
  on. With no watch (K5), nothing else would act on it.
- **The retry ends when the service stops, after one last off** (user,
  2026-11-28: "accept as proposed"; the gen-inhibit tester's addition in
  the step 2 code, `13fb64b3`). Without the end, a stop could not finish
  while the output stays on. The service turns the output off when it
  starts again and finds it on.
- **No retry, from 2026-11-29** (user: "we do not need to protect against
  supply hardware faults at all"). An output that does not turn off is a
  fault in the supply's hardware. The retry also logged about 67 MB a day
  when the supply dropped off USB (the review's finding A3). The fault
  records that the off did not read back. The off at a stop stays.
- **Status:** validated.

### K6a. No supply

- **A missing supply is not a fault** (user, 2026-11-29: "we need a way
  for the service to not latch a fault when the supply is not available on
  computer start up"). Before this, the service refused to start with no
  supply, and `Restart=no` kept it stopped (the review's finding A6).
- **A lost port latches only if a holder had the output on** (the
  gen-inhibit reviewer's scheme, approved by the user with this text,
  2026-11-29). With the output off, a lost port is safe, as in a power
  cycle of the supply. With it on, the output may still be on with nothing
  to turn it off, so the user must look. Without this, a lost port left
  the service holding a dead port until a restart (the review's finding
  A3).
- **A failed answer while confirming a found supply is no supply found**
  (user, 2026-11-29: "yes, all those spec changes look good"; the step 5
  review's finding B1). The code latched a fault, with nobody holding,
  when STATUS?, VSET1? or ISET1? failed at the find, while a failed
  `*IDN?` was only retried. During a mains power cycle the supply's USB
  dropped and came back three times in step 4, so a timeout in that window
  would latch a fault that only a restart clears.
- **Status:** validated.

### K7. Only the bench's holder writes

- **The process ID is checked against the socket** (user, 2026-11-28, D5;
  asked as Q2 on 2026-11-21). Any process can claim any process ID in a
  request. A run's processes descend from its runner, and a session's tool
  calls descend from its long-lived process, so both pass. A process that
  claims the holder's ID from outside does not.
- **Status:** validated.

### K8. Sequencing

- **Not settled in 3 s: off, an error, no latch** (user, 2026-11-28, D9:
  "lets do 3 seconds. the caps on the wican are tiny"; asked as Q8 on
  2026-11-21). A slow rise is not a fault in the supply, so the caller
  gets the error and the user does not have to restart the service. The
  tolerance is set from the bring-up measurements. The install note's
  provisional values were 0.3 V within 3 s.
- **A run may keep the output off for the whole run** (user, 2026-11-30:
  "yes"; the charge-interposer reviewer's need for its runs' `wican_mode`
  off). In that mode the WiCAN is the only load on the supply and must stay
  unpowered, with its USB out (user, 2026-11-29: the WiCAN's USB stays out
  while the supply is not always on). K8 had assumed that every run turns
  the output on.
- **The tolerance is 0.1 V** (user, 2026-11-30: "yes", on the gen-inhibit
  tester's proposal). Measured in bring-up step 6 on 2026-11-30, with the
  WiCAN alone on the supply at 12.0 V, on tag `2026.11.29.5`:
  - 11 power-ups at 200 mA: every read, the first one included, was
    12.00 V in constant voltage, with 26-31 mA and a 35 mA peak;
  - 241 reads through an OTA upload at 200 mA: all 12.00 V, with a 40 mA
    peak;
  - the worst read was 11.98 V, and only while the supply was in current
    limiting at a 75 mA limit.

  0.1 V is five times the worst deviation seen, and ten steps of the
  supply's 0.01 V resolution. Measure it again if more boards go on the
  supply. The record: the gen-inhibit tester's
  `runs/korad_step6_20261130/record.md`. Set in the root-owned
  configuration and in force from the service's restart at 10:32:05 that
  day.
- **A case may turn the output off and on within itself** (user,
  2026-11-30: "yes", on the gen-inhibit reviewer's wording). gen-inhibit's
  auto-arm cases need a power-on, or a power cut, at a set time during a
  replay, as the truck's relay gives: a cold power-on at key-on, and
  condition 5's reset with the generator running. K8 allowed a cycle only
  at a case's entry. The service already accepts these writes from a case,
  because a case's process descends from the runner that holds the bench
  (K7). A board reset by such a case is identified again before the next
  case, as after a cycle at entry.
- **A case may turn the output on in a run that keeps it off** (user,
  2026-12-05, in the charge-interposer reviewer's session). The interposer
  sets the WiCAN's power per case, as gen-inhibit does, but its normal
  state is off: the WiCAN takes part only in the cases that need it, such
  as the jammer's and the vehicle-side bus-off case. The user preferred
  this to keeping the WiCAN powered and held in its ROM loader between
  cases, which is checked only at a run's start and end: a WiCAN reset
  during the run would boot gen-inhibit's app and could acknowledge on the
  vehicle segment. The run's end reads the output off as before, so the
  supply's idle state does not change. A case that leaves the output on
  did not run the steps it was written to run, so it cannot PASS, and the
  runner turns the output off so that the next case starts with the
  boards unpowered (the gen-inhibit reviewer's suggestion; user,
  2026-12-05).
- **Status:** validated.

### K8a. The service turns the output off itself

- **An unreadable bench log counts as not showing the holder** (user,
  2026-11-28, D7; asked as Q5 on 2026-11-21). The service cannot tell who
  holds the bench, so it treats the holder as gone: off, and no writes. A
  log that cannot be read is not a fault in the supply, so nothing
  latches.
- **Any other error in the check latches** (moved here from K5,
  2026-11-29; the rulings are recorded under K5).
- **Off when the holder's process has ended** (user, 2026-11-29: "yes,
  all those spec changes look good"; the step 5 review's finding B2, and
  the first review's B1). Without it, a runner killed during a pause, or a
  hand holder whose session ended without a release, left the output on
  until another role took the bench or someone ran `clear`. The check
  looks only at the process the bench lock names. A take under a session's
  long-lived process is not affected by a crashed script: that process
  still lives, and the session still holds the bench. That was the
  user's question about it (2026-11-29).
- **Only the lines the service needs, unknown ones ignored** (user,
  2026-11-29, as above; the step 5 review's finding C1). The service ran
  the whole bench log through its own pinned copy of `bench_lock`, which
  refuses unknown events and fields. `bench_lock.py` changed five times in
  November 2026. A later tag adding an event or field would have made the
  service treat the log as unreadable: the output off, possibly in a run,
  and every write refused until the user installed a new tag.
- **Status:** validated.

### K8b. The supply's own protection

- **Set by hand** (user, 2026-11-28: "in general the suite should not be
  normally setting the hardware ovp/ocp limits. those should be read back
  to verify but those should be manually set similar to the on-disk
  limits"). Before this, the service could set the protection itself.
- **Not read back** (user, 2026-11-28, option (a): "option a"). The
  KA3005P's documented STATUS? byte has no bit for over-voltage or
  over-current protection: bit 0 is CC or CV, bit 1 is CH2, bits 2-3 are
  tracking, bit 4 is the beep, bit 5 is the lock, bit 6 is the output, and
  bit 7 is unused. No command queries the protection (the supply's
  protocol note and sigrok's driver, read by the gen-inhibit tester,
  2026-11-21). So the read-back the first ruling asked for cannot be made.
  The user asked: "either the readback has the status or not? we should
  know from the documentation?" Bring-up tests each protection by hand
  instead (`korad-supply-bringup.md`, step 4).
- **What is known of the protection, not yet checked on this unit** (the
  same sources): it has no thresholds of its own, and it trips the output
  at the voltage and current setpoints.
  *Correction, 2026-11-29 (gen-inhibit reviewer):* wrong for this unit
  (KA3005P V1.5). Its OVP and OCP have trip points of their own, set on
  the front panel: with a setpoint past a trip point, turning the output
  on trips it. Each protection resets on its own and does not latch
  (user's hand tests in bring-up step 4, 2026-11-29). The STATUS? byte
  also has bits for them, against the sources above; see the next entry.
- **Read back after all, from 2026-11-29** (user: "yes, let's do the
  readback. both must be on."). Measured in bring-up step 4 on
  2026-11-29, from the service log, with the user setting the front panel:
  - STATUS? read 48 with OCP alone on, 144 with OVP alone on, 176 with
    both on, and 16 with both off. So bit 5 is OCP and bit 7 is OVP. Bit 4
    (the beep) was set throughout. The sources call bit 5 the lock and bit
    7 unused.
  - After a mains power cycle, both protections came back off, with their
    trip points still stored (user). So a power cycle turns the
    protection off unseen, unless something reads it back.

  The service refuses an output on with either protection off. It does
  not latch, because a power cycle turns them off in normal use, and the
  user turns them on again. This supersedes the option (a) entry above,
  which rested on the sources saying there was no bit.
- **The service turns the protection on, never off** (user, 2026-11-29:
  "that spec never said to not enable them"). The 2026-11-28 ruling was
  about the trip points ("the hardware ovp/ocp limits"). The gen-inhibit
  reviewer had read it as covering whether the protection is on, and
  removed the driver's `OVP1`/`OCP1`. Turning it on cannot weaken it, and
  the supply turns it off at each power cycle. So the service sends `OVP1`
  and `OCP1` when it finds the supply and before each output on, and the
  read-back confirms them. No command sets a trip point (the protocol
  sources have none), so those stay on the front panel.
- **`OVP1` and `OCP1` work on this unit** (firmware V1.5; the live check,
  2026-11-29, from the service log on tag `2026.11.29.2`). After a mains
  power cycle, STATUS? read 16 at the find (21:08:57): both off. The
  service sent `OVP1` and `OCP1`, and STATUS? then read 176 (21:09:37):
  both on. Bring-up step 4's record holds the run
  (`korad-supply-bringup.md`).
- **Status:** validated.

### K9. Recorded

- **One file per holder, beside the bench log** (user, 2026-11-28, D6:
  "dont we already have a bench log folder? we could put the power supply
  log in ther"; asked as Q3 on 2026-11-21). The service runs as its own
  user and cannot write into a run's folder, and a hand take has no record
  file of its own. A file per holder in
  `$REVERSE_IT_DIR/firmware/supply-log/` loses nothing when a client dies.
  The service's user gets write access to that one folder.
- **An unwritable log counts as K8a's unreadable bench log** (user,
  2026-11-28, D7: "yes, same with unwriteable"). The service cannot keep
  the record K9 requires, so it stops writing to the supply.
- **The files move to `/var/log/vtrux-supply/`, from 2026-11-29** (user:
  "yes let's do logs in the var folder"). The service's own log folder
  needs no write access granted on the Seafile-synced reverse-it folder,
  and no install steps for it. The holders' files no longer sync from
  there, which a stuck supply could fill (the review's findings A3 and
  C2). The unwritable rule stays.
- **Reads logged only on a change; others' reads and supply events in the
  service log only** (user, 2026-11-29: "yes, all those spec changes look
  good"; the step 5 review's findings B3 and C5). Each read wrote about
  750 bytes to the service log and again to the holder's file, whoever
  asked. A 1 Hz read loop left running is about 130 MB a day in each, and
  nothing rotates them. A full `/var` would also stop the service's writes
  (the unwritable rule). Another session's reads and the supply's finds
  and losses are not the holder's commands, so they do not belong in the
  holder's record.
- **Status:** validated.

### K10. Bring-up acceptance

- **The polling rate is gone** (user, 2026-11-28): the output is not polled
  (K5).
- **Whether the protection stays on after a power cycle** (user,
  2026-11-28: "yes we'll leave the supply protection on"; the
  charge-interposer reviewer's finding on K8b). K5 relies on the supply's
  own protection while the output is on, and the service cannot read the
  protection back (K8b). A supply power cycle could turn it off unseen. If
  bring-up shows that it does, the bring-up plan gets a hand check of the
  protection at each supply power-up. *Answered 2026-11-29:* it does not
  stay on. The K8b read-back replaces the hand check (user, 2026-11-29).
- **The suite-limit item is gone, and two K6a items are added** (user,
  2026-11-29): a start with no supply, and a power cycle of the supply
  with the output off, with no fault.
- **The 200 mA item covers the boards on the supply only** (user,
  2026-11-30: "yes"). The X2 is powered over its USB, not by the supply
  (the charge-interposer reviewer, from its tracker, 2026-11-30). So the
  item no longer asks for an X2 booting.
- **Status:** validated.
