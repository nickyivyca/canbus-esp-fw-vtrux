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

### K3. Limits, in two tiers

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
- **Status:** validated.

### K4. Every write is read back

- **The output's state is read after each write** (user, 2026-11-28: "we
  check on any write though (in case a garbled write ends up turning it
  on)"). The service no longer watches the output between requests (K5),
  so each write is where it checks that the output is in the state the
  holder's writes left it in.
- **Status:** validated.

### K5. The output is checked at each write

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
- **Status:** validated, except the tolerance's value: basis pending, the
  bring-up measurements.

### K6. A latched fault

- **The off command is retried** (user, 2026-11-28, D4). When a fault
  latches and the output does not read back off, the output may still be
  on. With no watch (K5), nothing else would act on it.
- **The retry ends when the service stops, after one last off** (user,
  2026-11-28: "accept as proposed"; the gen-inhibit tester's addition in
  the step 2 code, `13fb64b3`). Without the end, a stop could not finish
  while the output stays on. The service turns the output off when it
  starts again and finds it on.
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
  gets the error and the user does not have to restart the service. A
  measured voltage above the K5 check at a write still latches. The
  tolerance is set from the bring-up measurements. The install note's
  provisional values were 0.3 V within 3 s.
- **Status:** validated for the 3 s. Basis pending for the tolerance: the
  bring-up measurements.

### K8a. The service turns the output off itself

- **An unreadable bench log counts as not showing the holder** (user,
  2026-11-28, D7; asked as Q5 on 2026-11-21). The service cannot tell who
  holds the bench, so it treats the holder as gone: off, and no writes. A
  log that cannot be read is not a fault in the supply, so nothing
  latches.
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
  protection at each supply power-up.
- **Status:** validated.
