# Shared state copy: specification

**Status:** approved by the user on 2026-12-29 (Q165), in the gen-inhibit
reviewer's session, and drafted that day by the gen-inhibit reviewer for
gen-inhibit's port to the WiCAN Pro, after the charge-interposer reviewer's
read. As a shared component's spec this follows port plan goal 20: the
reviewer whose project needs a change drafts it, the user rules in that
reviewer's session, and the other project's reviewer reads it before it
merges into `shared/main`.

- **Why** each requirement is written as it is: `VALIDATION.md`, beside
  this file.
- **Test evidence:** `VERIFICATION.md`, the tester's, when there is code to
  test.

Requirements are numbered S1 to S10. The numbers are stable.

- **S1. Purpose.** It gives one task (the reader, such as a status page) a
  consistent copy of the state of another task (the owner, such as a CAN
  worker). The owner makes the copy. The same source works on one core and
  on two.
- **S2. Scope.** `shared/state_copy/` is one ESP-IDF component,
  `vtrux/state_copy`, in C. Its public header also builds in C++. It makes no
  CAN call, no network call and no log line. The project gives it a function
  that copies the project's state into a buffer, and the buffer's size.
- **S3. The reader's call** asks for a copy and waits for it, up to a time
  that the reader gives. It copies the result into the reader's own buffer.
  Or it returns one of two refusals: "busy" or "no answer". While it waits it
  sleeps, and looks once per tick.
- **S4. The owner's call** serves a waiting request. The owner calls it
  between two passes of its loop, where its state is consistent. The call
  never waits. With no request it only reads one flag. It makes at most one
  copy per call.
- **S5. No lock and no masked interrupt.** The owner's call takes no lock,
  wakes no task and does not turn interrupts off. It only sets a flag when
  the copy is done. The two sides are ordered by C11 atomics.
- **S6. One request at a time.** A second reader gets "busy" at once.
- **S7. A late copy does no harm.** The component owns the buffer that the
  owner writes, and it numbers each request.
  - At the timeout, the reader withdraws a request that the owner has not
    begun. The owner then makes no copy for it, and the next request is free
    to go.
  - If the owner has already begun, that copy is finished but never returned.
    Until it is finished, a new request gets "busy".
  - A copy is never read half written, and never taken for the answer to a
    later request.
- **S8. The wake.** The project may give a function that wakes the owner. The
  reader's call calls it after it has posted the request.
- **S9. What it does not cover.** State that an interrupt writes is not
  covered. The project protects that itself.
- **S10. The cost.** Each project's spec sets the limit for the owner's call
  and measures it. The component gives the time of the last copy and the
  longest one.
