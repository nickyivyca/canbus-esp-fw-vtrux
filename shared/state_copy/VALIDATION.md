# Shared state copy: validation

Why each requirement of `SPEC.md` is worded as it is. The reviewers own this
file.

### S1, S5. The owner makes the copy, with no lock
- **Basis:** user, 2026-12-29, Q156, Q161 and Q165, in the gen-inhibit
  reviewer's session: the network runs on one core and CAN on the other
  (`shared/boards` B12), in shared code where possible.
- **Reading:** gen-inhibit's status page takes its copy in a critical
  section. Its CAN worker takes no lock, so the section stops the worker only
  on one core. The code refuses to build for two (`gen_inhibit.c`, the
  `#error` above the snapshot, at `gen-inhibit/main` `ee4310e9`).
- **The form** is the charge-interposer reviewer's (2026-12-29): the worker
  copies between two passes, so it never waits for the network core.
- **Status:** validated.

### S2. Scope
- **Basis:** the X2's bridge is C++, so the public header has no C11 atomic
  type in it (charge-interposer reviewer, 2026-12-29).
- **Status:** validated.

### S3. The reader's call
- **Its own buffer:** with a pointer into the component's buffer, the next
  request could overwrite the copy while the page is built from it.
- **It sleeps:** on one core, a reader with a higher priority than the owner
  that did not sleep would keep the owner from running.
- **One look per tick:** a FreeRTOS notification from the owner would take a
  kernel lock, against S5.
- **Basis:** charge-interposer reviewer, 2026-12-29.
- **Status:** validated.

### S4, S10. The owner's call and its cost
- **Basis:** one call for each loop pass fits both projects: gen-inhibit's
  worker between two frames, and the X2's bridge loop.
- **The X2's limit** is not ruled. The charge-interposer reviewer proposes at
  most 2 us with no request and 50 us with a copy (2026-12-29).
- **Status:** validated.

### S6, S7. One request, and a late copy
- **Basis:** charge-interposer reviewer, 2026-12-29. After a timeout the owner
  can still be writing. Without the withdrawal, an owner that never came back
  would leave the component "busy" for good.
- **Status:** validated.

### S8. The wake
- **Basis:** gen-inhibit's worker can sleep for up to 200 ms in a receive
  wait, or longer while it is not armed. The X2's loop needs no wake.
- **Status:** validated.

### S9. What it does not cover
- **Basis:** gen-inhibit's error events are counted in the CAN interrupt
  (its spec 7, trip 6).
- **Status:** validated.
