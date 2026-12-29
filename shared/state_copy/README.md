# shared/state_copy/

Gives one task a consistent copy of another task's state, on one core or two,
with no lock. It is one ESP-IDF component, `vtrux/state_copy`. The first user
is gen-inhibit's status page, which copies the CAN worker's state.

| File | What | Owner |
|---|---|---|
| `SPEC.md`, `VALIDATION.md` | the component's spec, S1 to S10, and why each requirement is written as it is | the reviewers: a change is drafted by the reviewer of the project that needs it, and ruled by the user in that reviewer's session |
| `include/state_copy.h`, `state_copy.c` | the component: the reader's call, the owner's call and the times; how the two sides are ordered is in `state_copy.c`'s header | the implementor of the project that needs the change |
| `CMakeLists.txt`, `idf_component.yml`, `README.md` | the component itself | the same |
| `unit/` | the unit tests and their mutants (`unit/README.md`) | the same |

`VERIFICATION.md`, the checks that it rests on, and the component's
build-switch table `vtrux_checks.json` (`shared/tools` R20) are the tester's,
of the project that needs the change.

## Taking it into a project

A project takes it from git at a tag of `shared/main` it pins:

    dependencies:
      vtrux/state_copy:
        git: https://github.com/nickyivyca/canbus-esp-fw-vtrux.git
        path: shared/state_copy
        version: <tag>

Then it does three things:

- **At start-up,** before either task runs, it calls `state_copy_create()` with
  the copy's size, a `fill` that copies its state into a buffer of that size,
  and, if the owner can sleep, a `wake`. The buffer is allocated here, once.
- **The owner** calls `state_copy_serve()` between two passes of its loop,
  where its state is consistent, always from the same task. With no request it
  reads one flag. With one, it runs `fill` once.
- **The reader** calls `state_copy_read()` with its own buffer and a time to
  wait, and handles the two refusals: `STATE_COPY_BUSY` and
  `STATE_COPY_NO_ANSWER`. Its buffer is written only with `STATE_COPY_OK`.

State that an interrupt writes is the project's to protect in `fill` (S9). The
project's spec sets the limit for the owner's call (S10); `state_copy_times()`
gives the time of the last copy and of the longest.
