# shared/state_copy/test/

The testers' checks of `shared/state_copy` against `../SPEC.md`. The
gen-inhibit tester wrote them on 2026-12-29, for the port to the WiCAN Pro.
They use the public header, not the component's code.

    make -C shared/state_copy/test run          # the cases and the stress run, on the component
    make -C shared/state_copy/test standins     # the can-fail: each broken form must be caught
    make -C shared/state_copy/test calls        # what the owner's call may do, from the host's object
    make -C shared/state_copy/test calls-chips  # the same from the C3's and the S3's compilers
    make -C shared/state_copy/test cxx          # the public header in C++11

`calls-chips` needs a shell exported for ESP-IDF v5.4.2 (`local-paths.md`).
The others need gcc, g++ and binutils. `SRC=<file>` tests another source.
Binaries go to `scratch/state_copy-test/` at the worktree's root.

## The files

| File | What |
|---|---|
| `test_state_copy.c` | the cases, with the reader and the owner on two threads and every order of the two chosen by the test. One process per case |
| `stress_state_copy.c` | one owner and two readers with nothing that holds their order. Run under AddressSanitizer and under ThreadSanitizer |
| `copy_standin.c` | the can-fail: the tester's own state copy, written from the spec. `COPY_BROKEN` names a form that breaks one rule |
| `standins.py` | runs the cases and the stress run on the stand-in as written, which must pass, and on each broken form, which must be caught |
| `check_calls.py` | reads the compiled object for the calls that S2, S4 and S5 forbid, with planted sources as its can-fail |
| `cxx_header.cpp` | every public call used from C++11. Compiled only |
| `host/` | minimal stand-ins for `esp_err.h`, `esp_timer.h`, `freertos/FreeRTOS.h` and `freertos/task.h`. They have no critical section, so a component that uses one does not build |
| `Makefile`, `README.md` | the builds, and this |

## How the cases control the order

The component's only platform calls are `vTaskDelay(1)`,
`xTaskGetTickCount()` and `esp_timer_get_time()` (agreed with the
implementor, 2026-12-29). The test defines them, and the project's two
functions, `fill` and `wake`. A gate at the reader's sleep, at the wake, and
at the start and in the middle of the copy holds the thread that arrives
until the test opens it.

One tick passes at each `vTaskDelay(1)`, and only there. So a reader that
does not sleep sees no time pass, and the test counts it as a spin.

| Requirement | Cases |
|---|---|
| S1, S3 (its own buffer) | `copy`, `two_instances` |
| S2 (the size), the header in C++, no other call | `sizes`, `create_args`; `cxx`; `calls` |
| S3 (the time, the sleep, one look per tick, the tick count's wrap) | `timeout`, and at the end of every case |
| S4 | `no_request`; at the end of every case, that the owner's call did not sleep or read the tick count |
| S5 | `calls`, `calls-chips`; ThreadSanitizer on the stress run and on every case |
| S6 | `busy` |
| S7 (withdrawn; an owner that never answers; a late copy; half written) | `withdrawn`, `never_answers`, `late`, `late_then_waiting`, `half_written`; the stress run |
| S8 | `wake`, `no_wake` |
| S10 (the two times) | `times` |

S9 is not the component's. The limit of S10 is each project's to measure.

## The stress run

One case cannot be held by a gate: a reader that withdraws its request
between the owner's first look at it and the start of the copy. The stress
run reaches it by numbers. A tick is 2 us there, a reader waits 0 to 5
ticks, and one copy in four takes 1 to 13 us longer. Each good answer must be
whole, and not older than the state at the time of the request.

The run is VOID (exit 3), not a pass, if any of the three results or a late
copy came in less than 1 in 1000 of the reads.

## What this does not show

- Two cores of the ESP32-S3. The host has its own memory order and its own
  compiler. The bench runs show the chip.
- That S5's rule holds for what `fill` does: that is the project's function.
