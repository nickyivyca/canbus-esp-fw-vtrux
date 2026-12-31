# shared/twai_port/

The driver for the chip's built-in CAN controller (TWAI), as one ESP-IDF
component, `vtrux/twai_port` (`SPEC.md` T1), behind `shared/can_port`. It is
made at gen-inhibit's port step 1b from gen-inhibit's `can.c` and the TWAI
register code in its `gen_inhibit.c`; the charge interposer adopts it at its
step 2b, in place of `port_twai.cpp`. Its `test/` folder holds the one host
fake of the TWAI driver both projects' host builds use (T10).

The spec and `VALIDATION.md` belong to the reviewers: a change is drafted by
the reviewer of the project that needs it and ruled by the user in that
reviewer's session. `VERIFICATION.md` is the tester's, written when there is
code to test.

## Files

| File | What |
|---|---|
| `include/twai_port.h`, `twai_port.c` | the port: the project's choices (T2), install and teardown (T3, T4), mode changes, the check that the driver is installed on the core the project names (T22: `install_core`; a caller not pinned to it is refused with `TWAI_PORT_ERR_WRONG_CORE` before anything is touched), the kept-driver switch (T14, T15, T17, T18: T17's abort and bounded wait before reset mode and its fallback to a teardown and an install, as the user ruled on 2026-11-28; T16's place marked, with no wait for the gap; T21: with recovery never, a switch that finds the controller bus-off when step 2 ends is refused, flagged `refused_bus_off`, with no fallback), receive and the one send (T6), the one alert reader (T5), the counters and status (T7), and its `can_port` backend table, `twai_port_ops`; with the measurement switch `TWAI_PORT_FORCE_FALLBACK` only, the forced fallback: `twai_port_force_fallback(n)` arms the next n switches to listen-only, whose wait then runs to its bound before the real fallback (with nothing held, the fallback without the wait), counted by `twai_port_forced_fallbacks()` and not in `switch_fallbacks` (T20), and R20's mark `twai_port_force_fallback_build`, which `twai_port_setup()` keeps in every image built with the switch |
| `twai_port_ll.h` | private: the switch's register steps each chip's file gives (T14, T15) |
| `twai_port_ll_esp32c3.c` | T8 on the C3: the buffer state and the abort-if-awaiting, and T12's restart stop, register level, checked against ESP-IDF v5.4.1 and v5.4.2 (the headers it reads are byte-identical in the two); T14 not supported (not measured); with `TWAI_PORT_S3_PROBE`, only R20's mark `twai_port_s3_probe_build`, so that switch's row fails on a C3 image too |
| `twai_port_ll_esp32s3.c` | T19, the S3's register file: T8, T12 (stalling the other core first, without resetting it) and T14's steps, checked against ESP-IDF v5.4.2; supported in every build since the S3 measurement passed, with the stall record in the measurement build (`TWAI_PORT_S3_PROBE`) only |
| `twai_port_ll_arb.h` | private, included by the C3's and the S3's files: T23, with the measurement switch `TWAI_PORT_ABORT_IN_ARBITRATION` only. The wait for TS = 1 before a frame's first abort, its counts (`twai_port_abort_arb_counts()`) and R20's mark `twai_port_abort_arb_build`. With the switch off, its macros are empty. T12 disarms the wait first, so its aborts are T8's |
| `twai_port_ll_unsupported.c` | T8, T12 and T14 on any other chip: the buffer state, the abort and the restart stop report unsupported, and the switch is refused; with T23's switch it stops the compile |
| `test_app/` | T13: the transmit-abort probe, `POST /gi_txabort`, moved from gen-inhibit's `gi_txabort_probe.c` (`twai_port_txabort_probe.c`, `include/twai_port_txabort_probe.h`), compiled in only by `TWAI_PORT_TXABORT_PROBE`; the project registers it from its URI hook with its check of whether it owns the bus. Its no-acknowledge modes, m1-m3, have a register file per chip of their own (the C3's and the S3's exist), and host tests in `test_app/test/` (`test_app/README.md`). T19: the S3 app, serial commands over the probe, the kept-driver switch, reset mode and the restart stop (`twai_port_t19.c`, `include/twai_port_t19.h`), compiled in only with both `TWAI_PORT_TXABORT_PROBE` and `TWAI_PORT_S3_PROBE` on the S3 |
| `probe_analysis/` | harness: the bench drivers' analysis of the T13 probe's answers, in Python with no transport, for every phase and m1-m3, with its tests and mutants (`probe_analysis/README.md`). Moved from gen-inhibit's bench drivers, 2026-11-28; each project keeps its transport (gen-inhibit's HTTP, the X2's serial commands) |
| `CMakeLists.txt`, `idf_component.yml` | the component: the register file by target, the probe, the S3 measurement build, the forced fallback and T23's abort in the arbitration field by their switches, and the project's one board component, found as `vtrux/wican` finds it |
| `unit/` | the port's unit tests and their scripted stub (`unit/README.md`) |
| `test/` | the one host fake of the TWAI driver (T10), its own tests, and the real port built on it (`test/README.md`) |
| `vtrux_checks.json` | the component's build-switch table (`shared/tools` R20) |
| `SPEC.md`, `VALIDATION.md`, `VERIFICATION.md` | the spec, why each requirement is worded as it is, and the test evidence |
| `.gitignore` | `__pycache__/`, so a host test's bytecode is never committed |

A project takes it from git at its pinned `shared/main` tag, with
`vtrux/can_port` and its board, fills a `twai_port_config_t`, calls
`twai_port_setup()` and registers `twai_port_ops` with `can_port` for the
port index, all before `wican_init()`.

## Who owns which file (SPEC T11)

| File | What | Owner |
|---|---|---|
| `SPEC.md`, `VALIDATION.md` | the component's spec, T1 to T23, and why each requirement is written as it is | the reviewers, as above |
| the port's code and its unit tests | T1 to T9, T12, T14 to T18, T20 to T23 | the implementor of the project that needs the change |
| `test_app/` | T13: the transmit-abort probe, and its host tests and their mutants in `test_app/test/`; T19: the S3 measurement | the implementor of the project that needs the change, as the port's code (T11) |
| `unit/`'s scripted stub of the driver API | part of the unit tests: each case sets the driver's returns and checks the port's calls; it models no controller behaviour (no states, alerts or arbitration of its own) | the implementor, as the unit tests (gen-inhibit reviewer, 2026-10-31) |
| `unit/mutate.py` | the unit tests' mutants: one behaviour of `twai_port.c`, a register file or `twai_port_ll_arb.h` broken at a time, each of which the unit tests must fail. Not `test/mutate.py`, which mutates the fake | the implementor, as the unit tests (gen-inhibit reviewer, 2026-11-01) |
| `test/`'s fake of the TWAI driver | T10: what the controller does, in its states, recovery and per-chip behaviour | the tester of the project that needs the change (user, 2026-10-31, in both reviewers' sessions) |
| the rest of `test/`: the real port built on the fake (`test_port_on_fake.c`, `host_platform.c`), its stand-ins and can-fails (`t12_standin.c`, `mutate.py`, `test_mutate.py`), the fake's own tests and the C++ interface (`cpp/`) | harness: the port tested on the fake against T2 to T9, T12 and T14 to T18 | the tester of the project that needs the change (gen-inhibit reviewer, 2026-11-02) |
| `VERIFICATION.md` | test evidence | the tester |
| `probe_analysis/` | harness: the analysis, judgement and answer checks of the T13 probe's bench runs, with their tests and mutants | the tester of the project that needs the change (harness, AGENTS.md "Who owns what") |
| `vtrux_checks.json` | the component's build-switch table (`shared/tools` R20) | the tester of the project that needs the change |
