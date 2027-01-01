# shared/twai_port/test/

The one host fake of the ESP-IDF TWAI driver (`../SPEC.md` T10), the
testers' (T11). Both projects' host builds compile the real `twai_port`,
and any other code that calls the TWAI driver, on it. Each project keeps
its own logic-level fakes (gen-inhibit's worker scheduler and wire
invariant, the interposer's MCP2515 model and host clock).

It was merged at gen-inhibit's port step 1b from gen-inhibit's
`gen-inhibit/test/gen_inhibit_shim/fake_twai.c` (with its register fakes,
`gen-inhibit/main` `802c1f7`) and the interposer's
`charge-interposer/firmware/test/host_bridge/twai_fake.cpp` (with its S3
calibration and recovery, `charge-interposer/main` `5426202`), and checked
against ESP-IDF v5.4.1's `components/driver/twai/twai.c`. Wherever the two
fakes disagreed with each other or with the source, the source decides. It
follows v5.4.2 since gen-inhibit's port step 1d ("ESP-IDF v5.4.2" below).

    make -C shared/twai_port/test run        # the fake's tests, and the port on it (every build)
    make -C shared/twai_port/test t12-standins  # the T12 cases fail on each broken restart stop
    make -C shared/twai_port/test t8-standins   # the T8 cases fail on each broken buffer state and abort
    make -C shared/twai_port/test switch-standins  # the switch cases fail on each broken switch
    make -C shared/twai_port/test switch-knobs  # the real switch on every unmeasured knob value (a report)
    make -C shared/twai_port/test t22-standins  # the T22 cases fail on each broken core check
    make -C shared/twai_port/test standby-standins  # T4's standby cases fail on each broken order
    make -C shared/twai_port/test t23-standins  # the T23 cases fail on each broken abort in the arbitration field
    make -C shared/twai_port/test mutants    # every mutant of the fake must fail its tests
    make -C shared/twai_port/test mutate-test  # mutate.py removes its scratch folder, pass or fail
    make -C shared/twai_port/test cxx        # the fake and cpp/ compiled as C++11
    make -C shared/twai_port/test cxx-test   # cpp/'s own tests
    make -C shared/twai_port/test host-switch-refused  # an ESP-IDF build refuses TWAI_PORT_HOST_SWITCH
    make -C shared/twai_port/test switch-rows  # the build-switch table (R20), with its can-fails

`host-switch-refused` needs a shell exported for ESP-IDF v5.4.2
(`local-paths.md`); `switch-rows` needs cmake and nm; the others need only
gcc and g++.

The binaries go to `scratch/twai_port-test/` and the mutants to
`scratch/twai_fake-mutants/<time>_<pid>/`, at the worktree's root. `mutate.py`
makes its folder, refuses one that already exists (`--out` names another),
and removes it when it ends, pass or fail (AGENTS.md, "Removing scratch"). A
killed run's folder stays, but as its own `<time>_<pid>`, it does not stop the
next run, as in `unit/mutate.py`. gcc and g++; the C
builds run under ASan and UBSan.

## Files

| File | What |
|---|---|
| `twai_fake.h`, `twai_fake.c` | the model and the driver's entry points: `twai_driver_install` to `twai_clear_receive_queue`, the ten register calls of `hal/twai_ll.h`, `REG_READ` of the TWAI's clock and reset bits, `esp_rom_delay_us`, a weak `esp_timer_get_time`, `esp_cpu_stall`, `esp_cpu_unstall` and `esp_cpu_get_core_id`, and `esp_rom_software_reset_cpu`. C in the common subset of C11 and C++11 |
| `include/driver/twai.h`, `include/hal/twai_ll.h` | the driver's headers for host builds, from ESP-IDF v5.4.1's own (`driver/twai.h`, `hal/twai_types.h`, the C3's `hal/twai_ll.h`): the real types, field order, alert values and initialisers. The `_v2` calls are left out, so a call the fake does not implement fails to link |
| `include/soc/soc.h`, `include/soc/reg_base.h`, `include/soc/system_reg.h` | `BIT()`, `REG_READ()` and the TWAI's clock-enable and reset bits of `SYSTEM_PERIP_CLK_EN0_REG` and `SYSTEM_PERIP_RST_EN0_REG`, ESP-IDF v5.4.1's addresses and bits, for the restart stop (T12). `REG_READ()` is a call into the fake |
| `include/soc/rtc_cntl_reg.h` | the S3's two stall-code registers and their field shifts, ESP-IDF v5.4.2's, for the restart stop on two cores (T12, 2026-11-27) |
| `host/` | minimal stand-ins for `esp_err.h`, `esp_rom_sys.h`, `esp_cpu.h`, `freertos/FreeRTOS.h`, `freertos/task.h`, `driver/gpio.h`, `esp_attr.h`, `esp_log.h` and `board.h`, for a build with none of its own. A project's own come first on its include path |
| `cpp/twai_fake.h`, `cpp/twai_fake.cpp` | the interposer's C++ interface to the fake: `namespace twaifake`, `TwaiFake`, `fake()`, as its host_bridge tests call them, each member a call into the model. Its clock adapter is the interposer's `hostclock::micros()` |
| `cpp/test_cpp_wrapper.cpp` | the interface's own tests, for the members that do more than pass their arguments on (`setBusOffAfterSent`); `cpp/README.md` |
| `test_twai_fake.c` | the fake's own tests: 44 cases, each a driver or register behaviour from the source, or one of the assumptions the table names; `case_arb_loss` is `twai_fake_set_arb_loss()`, `case_abort_race` `twai_fake_race_next_abort()` and `case_enter_arbitration` `twai_fake_enter_arbitration()` and `case_early_free` `twai_fake_set_early_free()` (all 2026-12-30), `case_start_wait` is `twai_fake_set_start_wait()` (2026-12-31), and `case_s3_tec` the two S3 knobs, `twai_fake_set_tec_model()` and `twai_fake_set_abort_hides_bus_error()` (2026-11-30). The last 8 are the register-level switch, the two cores and the held interrupt ("The register-level switch" and "Two cores" below); `case_esp_timer` is `esp_timer_get_time` ("Busy waits"); `case_task_core` is the calling task's core ("Two cores", 2026-12-29) |
| `test_esp_timer_strong.c` | a build that links the fake and defines its own `esp_timer_get_time` keeps its own, as gen-inhibit's `gen_inhibit_shim` does: the fake's is weak (2026-11-27). Built by `all`, run by `run`, and built on every mutant by `mutate.py` |
| `mutate.py` | 227 mutants of `twai_fake.c`, one behaviour each; the run passes only if the unmutated build passes and every mutant fails, in `test_twai_fake.c` or in `test_esp_timer_strong.c` (which must link and keep its own) |
| `test_mutate.py` | `mutate.py`'s removal of its scratch folder, with the builds stood in for (no compiler): removed after a pass, a fail and an exception, read-only files and paths past 260 characters included; a folder it cannot remove printed with the reason; an existing `--out` refused and left as it was; with no `--out`, a new `<time>_<pid>` folder, which a killed run's folder does not stop. `--mutants` breaks these twelve ways, each of which it must fail by a check (three only fail on Windows) |
| `test_port_on_fake.c`, `host_platform.c` | the real `twai_port.c`, compiled as shipped, on the fake, four builds: the C3's register file on the fake's C3; the S3's file as shipped and the unsupported file (`-DPORT_UNSUPPORTED_FILE`), each on the fake's S3; and the S3's file as the T19 measurement build compiles it (`TWAI_PORT_S3_PROBE`), on the fake's S3. The S3's file is supported in every build once T19 passes on the S3 (the implementor's `shared/twai_port/s3-supported`, 2026-12-01). 15 cases from T2 to T9 and T14 in each, one process per case: T14's is the switch taken by the S3's file in both its builds, and refused on the C3 and by the unsupported file. On the C3 and both S3 builds, `t8_empty` (2026-12-31, Q201): an abort that frees the buffer as the frame starts (`twai_fake_set_early_free()`) leaves the state "transmitting" until the frame has gone out or lost, the abort-if-awaiting says so and issues nothing, a frame handed over at "empty" spoils nothing, and TS = 1 just after a start reads "transmitting". On the same builds, the T12 cases below; on the C3 one more, the stop stalls and resets no core; on both S3 builds two more, on two cores: the driver installed from the other core, a task there sending, interrupts off on the stop's core, and the stop stalls the other core with no reset first (user, 2026-12-01), before any of T12's steps, never starts it again, and cuts no frame; and a core already stalled (a panic) is left as it is, not stalled again and not reset. With the unsupported file, T12 is not supported. The T12 cases, the restart stop, 11 of them: an idle bus (reset mode at once, the report filled, nothing logged, and nothing takes it out of reset mode until the next install), a frame on the wire and one being received let finish, polled every 2 us, a reception and a transmission outlasting 1 ms (the wait runs out at 1 ms, reset mode anyway, the frame cut), a frame awaiting arbitration aborted, the clock off and the reset held (touches nothing, the report 0 but those bits), the driver running with the port never set up, bus-off (already in reset mode), and a NULL report; and, where T12 is not supported, 1 in their place (not supported, touching nothing). `host_platform.c` is the board, tick and log calls the port makes |
| `t12_standin.c` | the T12 cases' can-fail: the tester's own restart stop, written from T12 and the fake's register calls. Built with `-DT12_STANDIN`, the T12 cases call it in place of the port's, on the C3's file and on the S3's measurement build (with `-DT12_STANDIN_TWO_CORES`). As written it passes them all; `T12_BROKEN` breaks one rule (9 ways on both: no wait, no bound, no reset on timeout, no abort, the clock or the reset ignored, 10 us steps, the status or the error counters not reported; on the C3, a core stalled, a core reset; on the S3, no stall, the stall after the steps, a core stalled again, the core started again, the other core reset before or after the stall (T12 resets no core, user 2026-12-01), its own core reset, a core stalled already reset), and `t12-standins` passes only if each is caught by a check (exit 1 with a FAIL line), never by a sanitizer |
| `t8_standin.c` | the T8 cases' can-fail (2026-12-31): the tester's own buffer state and abort-if-awaiting, written from T8 and the fake's register calls. Built with `-DT8_STANDIN`, `register_file` and `t8_empty` call them in place of the port's, on the C3's file and on the S3's. As written it passes both; `T8_BROKEN` breaks one rule (8 ways; the first, "empty at TBS 1", is the rule before Q201), and `t8-standins` passes only if each is caught by a check |
| `test_switch_on_fake.c` | the kept-driver switch (T14, T15, T17, T18) through the port's interface, on the fake's S3, 30 cases: the driver kept across the switch with no queue discarded, sends refused in listen-only as `tx_refused`, frames still received; a port set up in listen-only; no-ACK still T4's; the switch refused while bus-off; the held-frame bound; REC 128 and 0 written in reset mode, read back and reported, the status's counters from the registers; no active error flag in listen-only; the held frames handed to the hook once each, head first, with their tags, counted once as `tx_discarded_switch` and never as `tx_failed`, and a send reaching the wire after; none held; no hook (the two no-ACK cases with `twai_fake_set_ack_errors()` on, as on a real bus, 2026-11-28); and, from T17's second paragraph on `shared/twai_port/t17-fix-spec` (user, 2026-11-28; not yet merged), an acknowledged head on the wire at the switch: completed in the wait, counted as sent and not discarded; lost arbitration and aborted out (`twai_fake_set_arb_loss()` ABORTED), removed, handed to the hook with its tag, never counted sent; lost arbitration and resent, on the wire once and counted once, sent or removed, never as `tx_failed`; from T17 on `t17-fix-spec` `c8393e54` (user, 2026-11-29), the first abort at TS = 1 with no effect and the head kept in the buffer awaiting (`twai_fake_set_arb_loss()` KEPT), then the abort again at a read with TS = 0 removing it: no other abort while TS = 1, no fallback, handed to the hook once with its tag, counted once as removed, never sent; from T19 run `bench_t19_f5e2b589` (2026-11-30), the head of four nobody acknowledges on the S3 as measured (`twai_fake_set_tec_model()` and `twai_fake_set_abort_hides_bus_error()` on, with ACK errors), from TEC 0 and from TEC 128 (error-passive): removed with the queue, handed to the hook, never counted as sent (the port at `shared/main` `7c51dac2` fails both, 6 checks each: `head_sent` and `held` 3, as on the S3); from T17 with T8's "empty" (user, 2026-12-31, Q201), 10 cases in which the buffer is free with TS still 1: the switch's own abort frees it as the head starts, and the switch waits for the head's end inside the 1 ms, with one abort and nothing cut; the head then counts as sent, or as removed if nobody acknowledged it (TEC 0 and TEC 128) or it lost arbitration; with two frames queued behind it, neither goes out under it; the wait runs out, and T14's fallback follows with the head counted at the switch; the project's own abort freed it, so the driver holds no frame: the switch waits with no abort and counts no frame, with the 1 ms bound tried from both sides; and no frame sent since the install: no wait. The port from before Q201 (`26b1e662`) fails all of these but the last, which `switch_standin.c` covers; listen-only, normal and soon listen-only again, with TS still 1 from the exit from reset mode (`twai_fake_set_start_wait()`) and a frame sent earlier under the same install: the switch waits, with no abort, no frame counted and no fallback (2026-12-31); every bus error up to the switch counted. Built against the real port (the S3's file with the host-only `TWAI_PORT_HOST_SWITCH`) and against `switch_standin.c`. `SWITCH_RESET_TX` and `SWITCH_ABORT_REPORT` choose the fake's unmeasured knobs. No result for the held frames is final until T16 is written and T19 has measured |
| `test_core_on_fake.c` | T22, the driver installed on the CAN core (2026-12-29), through the port's interface. Three builds: an image with two cores (`-DportNUM_PROCESSORS=2`), 14 cases; and an image with one core on the S3's file and on the C3's, 1 case, which has no check. Each call that T22 refuses is made by a task pinned to the other core and by one with no affinity on each core. It must give `TWAI_PORT_ERR_WRONG_CORE` and leave the driver, the controller, the hooks, the board and every record of the port as they were. The calls that T22 does not check are made by the same tasks |
| `core_standin.c`, `core_standin.h` | the T22 cases' can-fail: the tester's own T22 in front of the real port, which is set up with no core named. As written it passes them all. `T22_BROKEN` breaks one rule (30 ways, one of them in the image with one core), and `t22-standins` passes only if each is caught by a check |
| `test_standby_on_fake.c` | T4's order of the transceiver and the controller (2026-12-30), through the port's interface. The driver's install, start and uninstall and the board's standby call are wrapped at link time and logged with the fake's time, the level of the standby line and the controller's state. 7 cases on the C3's file and the S3's: the driver installed in standby, then the release, then a wait longer than 47 us (the longest wake time in `VALIDATION.md` T4), then the start, at a first install, a second one and every mode change; a port set up in listen-only with no kept driver; the install, the start and the alerts failing, each left uninstalled and in standby; a board with no standby line, which gets no wait. 6 more on the S3's file, for the kept-driver port: in normal mode no exception; in listen-only, in standby until the controller is in listen-only and out of reset mode; the exception by the recorded mode, not the set-up's; T14's fallback; a start that fails; a board with no standby line |
| `standby_standin.c` | the standby cases' can-fail: the tester's own port, the part those cases call. As written it passes them all. `STANDBY_BROKEN` breaks one rule (11 ways on both files, 8 more on the S3's), and `standby-standins` passes only if each is caught by a check |
| `test_arb_on_fake.c` | T23, an abort in the arbitration field (2026-12-30), through the port's interface, on the C3's file and the S3's, each built with `TWAI_PORT_ABORT_IN_ARBITRATION=1`. 15 cases on both: the first abort issued at the entry, where the frame loses, wins or is left; that abort frees the buffer with the frame still on the wire, and the time to a free buffer runs to the frame's end (2026-12-31, Q201); the later aborts at once, as T8's; TS = 1 or an empty buffer at the call; the wait's 1 ms bound, from both sides; the buffer free, or the frame on the wire, when the wait or its end sees it; a first abort for each frame that the driver takes, a queued one too, and none for a refused one; the time to a free buffer, with each of its ends, and the longest kept; the counts across an install; a time that has not ended dropped by a teardown and by a mode change that tears down; the restart stop's abort unchanged. 1 more on the S3's: the kept-driver switch's abort unchanged. Each call of the abort is also checked for one critical section around its reads, its wait and its command: the build wraps the three calls at link time and defines `HOST_CRITICAL_HOOKS`, with which `host/freertos/FreeRTOS.h` calls the test at each enter and exit |
| `arb_standin.c`, `arb_standin.h` | the T23 cases' can-fail: the tester's own T23 in front of the real port, which is built without the switch. As written it passes them all. `T23_BROKEN` breaks one rule (32 ways on both files, 1 more on the S3's), and `t23-standins` passes only if each is caught by a check. The first form, "no wait", is T8; the second, "no abort", is the port of gen-inhibit SPEC 12.4's can-fail |
| `switch_standin.c` | the switch cases' can-fail: the tester's own port, the part the switch cases call, written from T14-T18 on the fake's calls. As written it passes every case on every knob value; `SWITCH_BROKEN` breaks one rule (34 ways; the 14th, an aborted head that nobody acknowledged taken as sent; the 15th, a head that lost arbitration in the wait taken as sent; the 16th, a head that completed in the wait counted as removed, 2026-11-28; the 17th, "single abort", no abort again in the wait; the 18th, the abort again issued with TS = 1 too, 2026-11-29; the 19th, "TEC not read", a head that completed with no bus error or failure counted taken as sent whatever TEC did, 2026-11-30; the last 15 for Q201, 2026-12-31: a frame sent before an earlier switch forgotten, a fallback at once with none held, "empty" at TBS 1, no wait, an abort or a counted frame with none held, a wait with no frame sent or for one sent before the install, the abort before the queue is cleared, half the bound and five times it, and the fallback missing, not counted, its frames counted at the teardown or its head as sent), and `switch-standins` passes only if each is caught by a check |
| `test_switch_rows.py` | the build-switch table, `../vtrux_checks.json` (shared/tools R20), on the host: the names R20's scanner finds in the component's release files are the table's names; the table reads with the scanner's reader; each name in `TWAI_PORT_FORCE_FALLBACK`'s refusal (T20) defined in `twai_port.c`'s object built with the switch and absent without; the same for `TWAI_PORT_ABORT_IN_ARBITRATION` (T23, 2026-12-30), on the C3's register file and on the S3's, each judged on its own; the other test-only rows printed as not judged here. With `--image-on` and `--image-off`, the row's refusal on two linked images: it must refuse the one built with the switch and pass the one built without (on the charge-interposer's looptime and bridge images at 888c33da, 3 functions defined in the first, none in the second; the linker dropped the mark before 1418949f). `--can-fail` refuses a stale row, three broken tables for each row judged, and the objects of one build that lack a name. **Since 2026-12-04 (gen-inhibit tester):** `--row` chooses the test-only row the images judge (default `TWAI_PORT_FORCE_FALLBACK`), and each of its rules is judged by the scanner's own `judge_rule()`, with the symbols from the scanner's ELF reader: each must refuse the image built with the switch and pass the one built without. A `bin_strings_absent` rule reads the two `.bin` files, `--bin-on` and `--bin-off`. With images, `--can-fail` also refuses the images swapped and the image without the switch given for both. On gen-inhibit's C3 images (gen-inhibit/main a282f7b6 with this component at 6e4ea448): `TWAI_PORT_S3_PROBE`, both rules refuse the image built with it (the mark; the prefix "vtrux/twai_port S3 probe build") and pass the one without; `TWAI_PORT_FORCE_FALLBACK`, its rule refuses the image built with it (the mark only) and passes the one without; every can-fail refused |
| `host_switch_refused.sh` | `TWAI_PORT_HOST_SWITCH` refused by every ESP-IDF build, the evidence `vtrux_checks.json` rests on for it (a host-test-only define, "not a switch"; charge-interposer reviewer, 2026-11-27). In `scratch/`, a minimal S3 project with the port, `can_port` and the x2 board: its configure succeeds without the define and stops on the component's `FATAL_ERROR` with it; and `twai_port_ll.h` compiles on the host with the define and stops on its `#error` once `ESP_PLATFORM` is defined too. Each refusal has its control, so a refusal for another reason fails the control. `HOST_SWITCH_REFUSED_BROKEN=1` makes the refused runs without the define, and the script must then fail (`host-switch-refused` runs both) |
| `Makefile` | the builds above |
| `README.md` (here and in `include/`, `host/`, `cpp/`) | this |

## Wiring a project's host build to it

- **Sources:** `twai_fake.c` (and, for C++ tests written against the
  interposer's interface, `cpp/twai_fake.cpp`).
- **Include path:** the project's own stand-ins first, then `include/`,
  then `host/` for whatever the project has none of, then `cpp/` for the
  C++ interface. Remove the project's own `driver/twai.h` and
  `hal/twai_ll.h`.
- **The clock adapter:** `twai_fake_set_clock(fn, ctx)`, a function giving
  the project's virtual time in microseconds, in place of Arduino
  `millis()`. With none, the fake has its own clock, which
  `twai_fake_advance()` moves. `twai_fake_set_tick_us()` gives the tick
  length (default 1000 us).
- **Blocking calls:** `twai_receive`, `twai_read_alerts` and a
  `twai_transmit` waiting for queue space call the project's
  `twai_fake_set_wait_hook()` until the wait is satisfied or the deadline
  passes; without one they give up at once, as a zero wait does.
  `twai_fake_set_receive_yields_first()` is gen-inhibit's one frame per
  worker turn.
- **Checks on what is sent:** `twai_fake_set_tx_hook()` sees every
  `twai_transmit()` call before any check, refused or not, and
  `twai_fake_set_tx_accepted_hook()` every frame the driver accepted.
  gen-inhibit's wire invariant goes there.
- **Busy waits:** `esp_rom_delay_us()` is the fake's, so a project's host
  build must not define its own. It moves the fake's own clock; with a
  clock adapter it calls the wait hook up to its deadline, and with no hook
  it only counts (`twai_fake_delay_calls()`). `esp_timer_get_time()` is the
  fake's as well, but weak, so a build may keep its own: the fake's clock
  plus every busy wait the clock did not see (with an adapter and no hook,
  or a hook that gave up short of the deadline). It moves by each delay in
  every mode, so a wait bounded on it, such as `twai_port`'s abort wait at
  a switch (T17), ends (the implementor and the charge-interposer tester,
  2026-11-27). T23's wait needs the same: a build with
  `TWAI_PORT_ABORT_IN_ARBITRATION` whose own `esp_timer_get_time()` does not
  move in `esp_rom_delay_us()` never leaves the wait if no frame enters
  arbitration.
- **The cores:** `esp_cpu_stall()`, `esp_cpu_unstall()`,
  `esp_cpu_get_core_id()` and `esp_rom_software_reset_cpu()` are the fake's
  too, so a project's host build must not define its own ("Two cores").
  `xTaskGetCoreID()` is the fake's as well, but weak, so a build may keep
  its own.
- **The peripheral (T12):** install turns the TWAI's clock on and leaves
  the controller in reset mode until start, as ESP-IDF does; uninstall
  turns the clock off. `twai_fake_set_periph()` sets the clock and reset
  bits to any state the driver did not make, and `twai_fake_set_receiving()`
  a frame being received (RS). A `twai_ll_*` call with the clock off or the
  reset held is counted in `twai_fake_ll_unclocked_calls()`, and a
  `REG_READ()` of any address but the two modelled registers in
  `twai_fake_reg_unknown_reads()`; a healthy run keeps both at zero.
- **Each project's defaults:** the fake defaults to timed air time (each
  frame's unstuffed length at the installed bit timing), automatic
  recovery, an ACKing bus and the C3. gen-inhibit's harness sets a 200 us
  air time; the interposer's `hardReset()` sets instant completion and
  recovery completed by the test, its own fake's defaults.

The interposer's suite on this fake, as a trial on 2026-10-31
(`charge-interposer/main` `5426202`, WSL gcc 9.4, a scratch copy of
`host_bridge/` with its `twai_fake.h`, `twai_fake.cpp` and `driver/twai.h`
removed and `run.sh` given the sources and include path above): the same
transcript, line for line, as on its own fake, its two recorded KNOWN FAILs
included. That is a self-check; the interposer's tester runs the suite that
counts.

## ESP-IDF v5.4.2

Re-read for gen-inhibit's port step 1d (gen-inhibit tester, 2026-11-03),
v5.4.1 against v5.4.2. Byte-identical in v5.4.2: every header `include/`
copies from (`driver/twai.h`, `hal/twai_types.h`, the C3's and the S3's
`hal/twai_ll.h`, the C3's `soc/soc.h`, `soc/reg_base.h` and
`soc/system_reg.h`), `esp_rom_sys.h`, `twai_hal.c`, `twai_hal_iram.c` (the
interrupt decode, bus-off included), both chips' `soc_caps.h` and
`Kconfig.twai`. Two changes:

- **`twai.c`'s TX buffer handler loads no next frame while bus-off**
  (v5.4.2 `twai.c:194-197`): it raises `TX_IDLE`, and the queued frames
  stay, counted in `msgs_to_tx`, until recovery or uninstall discards them.
  The decode sets the bus-off flag before the handler runs, so this is the
  path of a buffer-free event in the bus-off interrupt, the fake's branch a
  (`twai_fake_set_busoff_inflight_fails()`), which under v5.4.1 loaded the
  next frame into the buffer. The fake follows v5.4.2: `complete_buf()`
  raises `TX_IDLE` in bus-off. The case "bus-off branch a, a frame queued"
  and mutant "bus-off loads the next frame (v5.4.1)" cover it.
- **`twai_hal_start_bus_recovery()` clears the TX-buffer-occupied flag**
  (`hal/twai_hal.h`). The fake keeps no such flag apart from its buffer,
  which recovery already discards, so nothing changes.

The default branch, where the frame in the buffer at bus-off stays counted
with no report and recovery discards it, is unchanged. Line numbers cited as
`twai.c:N` are v5.4.1's; from line 196 on, v5.4.2's are N + 2.

## The C3 and the S3

In ESP-IDF v5.4.1 the two chips have the same TWAI driver; the same
registers in `hal/esp32c3/` and `hal/esp32s3/twai_ll.h` (only the clock
enable's and reset's field names differ); the same TWAI capabilities in
`soc_caps.h` (one controller, BRP 2 to 16384, RX status); the same default
clock (APB, 80 MHz); and the same errata options (the four ESP32-only ones
off on both, `TWAI_ERRATA_FIX_LISTEN_ONLY_DOM` on both). So nothing in the
driver is modelled apart. What differs is the evidence: only the C3's
transmit-buffer register behaviour is measured (T8). On the fake's S3
(`twai_fake_set_chip(TWAI_FAKE_CHIP_S3)`) the registers behave as the C3's,
and every `twai_ll_*` call and `REG_READ()` is counted in
`twai_fake_ll_unmeasured_calls()`. The unsupported file makes none. The
S3's file makes them in every build once T19 passes on the S3 (2026-12-01;
before, only its measurement build and the host-only switch build did),
which the count shows. ESP-IDF v5.4.2's two `twai_ll.h` files were
diffed again for the switch (2026-11-27): only the clock and reset field
names, a copyright line and indentation differ. The one difference the fake
models is the cores: the S3 has two, the C3 one ("Two cores").

## The register-level switch (T14 to T18)

What code outside the driver can do to a running controller through
`hal/twai_ll.h`, read in ESP-IDF v5.4.2's `twai_hal.c` and the S3's
`twai_ll.h` (the C3's is the same):

- **The mode register** (`twai_fake_hw_mode()`): listen-only at install
  (`twai_hal.c:34`), the install's mode at start (`:73`), listen-only at stop
  (`:98`) and at bus-off (`twai_hal_iram.c`, `twai_hal_get_events`).
  `twai_ll_set_mode()` writes it. The driver's own mode, which gates
  `twai_transmit()`, never changes. In listen-only the controller sends
  nothing: a frame in the buffer stays, reading as awaiting arbitration.
- **The error counters:** install writes both 0 (`:36-37`); start writes TEC
  0 and REC 128 in listen-only, the `LISTEN_ONLY_DOM` errata, or 0
  (`:75-87`). `twai_ll_set_rec()` and `twai_ll_set_tec()` write them, and
  every REC value written from outside the driver is logged.
- **Reset mode:** `twai_ll_exit_reset_mode()` leaves a reset mode that
  `twai_ll_enter_reset_mode()` entered.
- **Misuse, counted:** a mode or counter write outside reset mode does
  nothing (`twai_ll.h`: "Must be called in reset mode"); an exit from a reset
  mode the driver keeps (stopped, bus-off) does nothing. A healthy run keeps
  both counts at zero.

Three behaviours are not measured. T19 measures them on the S3, so each is
a knob, and a port can be tested on every choice:

| Knob | Choices (default first) |
|---|---|
| `twai_fake_set_reset_tx()`: reset mode with a frame in the buffer | KEEP: the frame stays with its transmit request cancelled, never sent until an abort removes it; RESUME: sent once reset mode is left; RELEASE: the buffer freed with no transmit interrupt, the driver's TX-buffer-occupied flag and `msgs_to_tx` left set, so later sends queue behind a frame that is not there (`twai_fake_driver_buf_stuck()`) until a stop, uninstall or recovery |
| `twai_fake_set_abort_report()`: an abort during an unacknowledged attempt | the frame ends with the attempt, never on the wire (`twai_ll.h`: no retransmission), and the driver reports TX_SUCCESS (the abort sets TCS, as the C3's abort of an awaiting frame measured) or TX_FAILED |
| `twai_fake_set_ack_errors()` | off: frames retrying for ever count no bus errors, as before; on: every unacknowledged attempt raises one bus error |
| `twai_fake_set_tec_model()` | off: nothing changes TEC by itself; on: each unacknowledged attempt raises TEC by 8 while below 128 and leaves it unchanged at 128 or more (error-passive), and each frame sent lowers it by 1, not below 0 (ISO 11898-1). T19 run `bench_t19_f5e2b589` (S3, switchloop-noack): TEC rose 8 at each switch's unacknowledged head attempt, ES from the 11th switch, error-passive (no TS at reset) from the 15th (2026-11-30) |
| `twai_fake_set_abort_hides_bus_error()` | off: as `twai_fake_set_ack_errors()` says; on: an unacknowledged attempt that ends with an abort pending raises no bus error. The same run: one bus error counted over 20 switches whose head attempt ended with the abort pending. Why is not known (2026-11-30) |
| `twai_fake_set_arb_loss()`: a lost arbitration at an abort | NONE (the default): no loss. ABORTED, RESENT or KEPT: an acknowledged frame on the wire with an abort pending loses arbitration at the end of its attempt, once per frame; the driver's `arb_lost_count` counts it and `ARB_LOST` is raised. ABORTED: the abort takes it out, never on the wire, reported TX_SUCCESS. RESENT: the abort has no effect, and the frame is sent one air time later. KEPT (2026-11-29): the abort has no effect, and the frame stays in the buffer awaiting arbitration (TS 0, TBS 0) with no further attempt, until an abort removes it or the driver discards it. T19 run `bench_probe_35b59913` (S3, phase contend): of 9 aborts issued with TS set on a frame that lost arbitration, 3 aborted out and reported TX_SUCCESS, 6 left in the buffer with no completion (2026-11-28) |
| `twai_fake_race_next_abort(lose_after_us)` (2026-12-30) | off; armed: the next abort on a frame that awaits arbitration lands as the controller has just entered it. The caller's read said TS 0, and the command finds TS 1. The frame then loses that long after the abort (0: at the end of its air time), as `twai_fake_set_arb_loss()` says, or wins with NONE. gen-inhibit SPEC 5.2 item 9 measured it on each board's chip: 7 of 8 left in the buffer on the C3 (KEPT), 16 of 16 aborted out on the WiCAN Pro's S3 (ABORTED). The test chooses, and not the fake's chip: the X2's S3 behaves as the C3 (charge-interposer reviewer's reading of its two T19 runs, 2026-12-30) |
| `twai_fake_enter_arbitration(in_us, lose_after_us)` (2026-12-30) | off; armed: the frame that awaits in the buffer enters arbitration by itself, that long from now, and TS reads 1 from then. T23's port polls for that. With 0 as the second figure the frame wins, or, with an abort pending, does at the end of its air time as `twai_fake_set_arb_loss()` says. With more than 0 it loses that long after the entry. An abort pending then meets `twai_fake_set_arb_loss()`. With NONE, or with no abort pending, the frame awaits again (`twai_fake_entries_lost()`; assumed, not measured). One entry, spent if no frame awaits at its time |
| `twai_fake_set_early_free(within_us)` (2026-12-30) | less than 0 (the default): off. Else an abort at most that long after the frame's start frees the buffer at once, and the frame stays on the wire: TBS 1 with TS 1 until its end. The driver books the frame as TX_SUCCESS then. The frame is sent, or lost, as the entry and `twai_fake_set_arb_loss()` say; a lost one is gone. A frame loaded before that end, by `twai_transmit()` or from the driver's queue, spoils it: never on the wire, one bus error, counted in `twai_fake_tx_spoilt()`, which a healthy run keeps at 0. A later abort leaves TBS 0 until the frame ends |
| `twai_fake_set_start_wait(us)` (2026-12-31) | 0 (the default): off. Else TS and RS read 1 for that long after each start and each register-level exit from reset mode, as the SJA1000 data sheet (p. 30, note 3) says of a controller that waits for an idle bus. Assumed: not measured on a chip. Only the two bits change: a frame loaded meanwhile starts at once |

Each unacknowledged attempt lasts one air time, back to back, with no error
frame, intermission or suspend between attempts, and TS stays set
throughout. What TS reads between resends is T13's and T19's measurement.
`twai_fake_active_error_flags()` counts active error flags: one per bus
error while the controller is on the bus with both counters below 128, in
listen-only too, which is the errata that REC 128 works around.

## Two cores

On a chip with two cores the restart stop first stalls the other core (T12,
added 2026-11-27). `esp_cpu_stall()`, `esp_cpu_unstall()` and
`esp_cpu_get_core_id()` (`host/esp_cpu.h`) are the fake's.
`twai_fake_set_core()` names the core the code under test runs on.
`twai_fake_set_other_core_sender()` queues a frame through the driver every
given number of microseconds while the other core runs. Time passes for it
in `twai_fake_advance()` and `esp_rom_delay_us()`, so it sends during the
stop's wait. A stall of the calling core, or any stall on the C3, is counted
in `twai_fake_stall_misused()` and does nothing.
`twai_fake_ll_calls_at_stall()` gives the number of TWAI register calls
made before the first stall, so a test can tell whether the stall came
first. `REG_READ()` of `RTC_CNTL_OPTIONS0_REG` and
`RTC_CNTL_SW_CPU_STALL_REG` (`include/soc/rtc_cntl_reg.h`) gives each
stalled core's fields as `esp_cpu_stall()` writes them (C0 = 2, C1 = 0x21).
A stall of a core already stalled is counted in `twai_fake_restalls()`: in
ESP-IDF v5.4.2 it clears and sets the fields again, so the core runs for
about one register write, twice.

The stop does not reset the other core before it stalls it (T12, user
2026-12-01, replacing the reset of 2026-11-28). The fake has
`esp_rom_software_reset_cpu()` (`host/esp_rom_sys.h`, ESP-IDF v5.4.2's
signature) so that a stop that still resets a core builds and fails a case:
every call is counted in `twai_fake_cpu_resets()`, and the T12 cases check
that it stays 0, also when the core is stalled already at entry. A reset
neither stalls the core nor stops its sender: the core restarts and runs
until it is stalled, as in ESP-IDF's own `esp_restart_noos()`. A reset of a
stalled core leaves it stalled. A reset of the calling core, or any reset
on the C3, is also counted in `twai_fake_cpu_reset_misused()` and does
nothing.

The driver's interrupt runs on the core that installed the driver
(`twai_fake_isr_core()`). It cannot run while that core has interrupts off
(`twai_fake_set_interrupts_off()`, as on the restart path) or is stalled.
Meanwhile the controller still finishes or drops the frame in its buffer,
but nothing books it or loads the next: the driver's TX-buffer-occupied
flag stays set, no alert is raised, and `twai_fake_isr_held()` counts the
events held. So a stop that leaves the other core running, with the
interrupt there, sees the next frame loaded after each one ends, and the
reset cuts one; a stop that stalls it first sees nothing more loaded.

**The calling task's core** (T22, 2026-12-29). `xTaskGetCoreID()` is the
fake's: the core that the calling task is pinned to, or `tskNO_AFFINITY`
(`host/freertos/task.h`). It is weak, so a build with its own keeps it.
`twai_fake_set_core()` pins the task to the core it names.
`twai_fake_set_unpinned(true)` takes the pin away: the task still runs on
that core, but has no affinity. On the C3 the call always gives 0, as
ESP-IDF v5.4.2's does in an image with one core.
`twai_fake_unpinned_installs()` counts the installs made by a task with no
affinity on the S3. A healthy run keeps it at zero.
`host/freertos/FreeRTOS.h` gives an image one core (`portNUM_PROCESSORS` 1),
unless the build gives `-DportNUM_PROCESSORS=2`.

## What it rests on

`twai_fake_assumptions()` (the table at the end of `twai_fake.c`) lists
each behaviour with its basis: read in the IDF v5.4.1 source (with line
numbers), measured on the bench (the C3's abort, 2026-09-27), assumed, or
not modelled. Assumed for the restart stop (T12): the clock off before the
first install; registers that read 0 while unclocked or held in reset; what
a reset mode entered from outside the driver does to the frame on the wire
(cut, kept unsent), to reception, to bus-off and to an abort (nothing); and
the status register's RS, BS and ES bits. Assumed for the switch: the three
knobs' defaults above, a write outside reset mode doing nothing, and the
other core's sender. Measured for the switch: an abort issued on a frame on the
wire that then loses arbitration is aborted out or left in the buffer (T19 run
`bench_probe_35b59913`, phase contend), as `twai_fake_set_arb_loss()` gives it;
and TEC and the bus errors of an unacknowledged head (T19 run
`bench_t19_f5e2b589`, switchloop-noack), as `twai_fake_set_tec_model()` and
`twai_fake_set_abort_hides_bus_error()` give them.

**An abort at the frame's entry (`twai_fake_set_early_free()`), and what each
part rests on** (2026-12-30):

| Part | WiCAN Pro (S3) | WiCAN OBD (C3) |
|---|---|---|
| TBS 1 with TS 1 straight after the abort, and the driver's count already 0 | read once: `b_txabort.json`, phase held, trial 15. That frame then lost arbitration | not measured |
| the same for a frame that wins, still on the wire at TBS 1 | shown by gen-inhibit 12.4's runs: 668 error frames in 690 aborts, and 655 in 665, with the next load at TBS 1; none in 691 with the load after TS 0 | not measured |
| an abort a few us or more into the frame: TBS 0 until it ends | 37 of 37, `b_txabort.json`, phase idle | 37 of 37, `txabort_full.json`, phase idle |
| how long after the entry an abort still frees the buffer early | not measured: between the two rows above | not measured |
| TS 1 to the frame's very end | assumed | assumed |
| a load gives one bus error, and the loaded frame goes out whole | assumed. A few loads gave a frame with mixed data (5 in 690 aborts, 1 in 665), which is not modelled | assumed |

On the X2's S3 only the third row is measured. In each of four T19 probe runs
(`bench_probe_35b59913`, `bench_probe_deaf269f`, `bench_probe_ea96a2ce` and
`bench_probe_eee1d24c_5`, phase idle), 37 of 37 aborts left TBS 0, the first 3
or 4 us after the driver took the frame. The first two rows are not measured
there: none of the 239 aborts in each run read TBS 1 with TS 1 straight after
it. So the test chooses, and not the fake's chip.

Not modelled: arbitration (but that one loss, and an entry at a time that the
test gives), error frames, error counters that
climb by themselves (but the TEC model's TEC), error-passive and warning alerts,
`RECOVERY_IN_PROGRESS`, dual-filter mode, the ESP32-only errata
workarounds, non-compliant DLCs above 8, and the error counters' changes at
bus-off.

## What changed from each source fake

The source decided each of these:

- **No driver installed:** every call returns `ESP_ERR_INVALID_ARG` (the
  handle check in `twai.c`), not `ESP_ERR_INVALID_STATE` as the header's
  comments say and the interposer's fake returned.
  `twai_fake_wrong_state_calls()` counts both kinds, as the interposer's
  `invalidStateCalls()` did.
- **Alerts:** one is latched only if it is enabled when it occurs; both fakes
  latched everything and masked on read. `twai_reconfigure_alerts()` hands
  back the alerts triggered and not yet read, and clears them; both fakes
  handed back the old mask.
- **The TX queue:** a frame goes straight into the transmit buffer when
  nothing is waiting, so `msgs_to_tx` reaches `tx_queue_len + 1`. A full
  queue waits, then returns `ESP_ERR_TIMEOUT`. gen-inhibit's fake had a fixed
  16; the interposer's never refused.
- **Order of a transmit's checks:** the arguments first, then listen-only
  (`ESP_ERR_NOT_SUPPORTED`), then the state.
- **Bus-off** leaves the RX queue readable. The interposer's fake emptied
  it. Nothing is received while the controller is not running.
- **No ACK:** a normal-mode frame nobody ACKs is retransmitted and never
  completes, unless single-shot. Without air time, the interposer's fake
  booked it failed at once.
- **The receive filter** is applied in single-filter mode (neither fake had
  one).
- **Failed frames** (`twai_fake_fail`) are accepted, take their air time,
  then complete failed. The interposer's fake failed them inside the
  transmit.
- **A blocked receive** returns a waiting frame at once unless the harness
  asks for one frame per turn (gen-inhibit's scheduling, kept as
  `twai_fake_set_receive_yields_first()`).

## gen-inhibit's adoption

gen-inhibit's shim keeps its `fake_twai.h` interface (`ft_*`), its worker
scheduler, its wire invariant and its log, and moves its driver model onto
this one. That change is on gen-inhibit's side, after its re-pin to a
`shared/main` tag that has this folder.
