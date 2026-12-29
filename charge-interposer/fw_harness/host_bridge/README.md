# host_bridge/ — spec 9.1 L2

The firmware's I/O layer, compiled for a PC against fake peripherals. What
L2 covers that nothing else can: the diagnostics cadence and fields, the
spec 2.2 counters and the 100 ms age-out, a charger segment with nothing
acknowledging, bus-off, and the bridge-failed status frame.

Run: `wsl bash ".../charge-interposer/fw_harness/host_bridge/run.sh"` (plain `bash` on
Linux). Builds with `g++ -std=c++11`, globbing the sources rather than
listing them — a hand-kept source list going stale is how the
generator-inhibit session built against old headers three times.

**On the shared vehicle port and TWAI fake** (port step 2b; tester,
2026-11-08, the reviewer's ruling). Since 2b the firmware's vehicle port is
`vtrux/twai_port` behind `vtrux/can_port` (spec 2.4), so there is one way to
build: on the shared TWAI driver fake (`shared/twai_port/test`, twai_port
T10), with the real `twai_port` and `can_port` sources, all from one shared
checkout. That is `TWAI_FAKE_DIR`'s checkout if it is set (it names the
fake's folder), else the pinned one (`../../shared_pin.py where
shared/twai_port` and `where shared/can_port`). First `shared_pin.py
idf-match` must pass: the two pins are one tag, the versions
`firmware/main/idf_component.yml` takes. Otherwise, or with a shared file
missing, `run.sh` is refused (exit 2) before anything builds. From diag
schema 5 (spec 8.2, user 2026-11-23) shared/diag comes too, always the
pinned checkout's at its own tag (`where shared/diag`), and is refused the
same way when it is missing or lacks a file.
`l2_build.sh` holds how: the include path (`-I` this folder, `main/`, then
the fake's `include`, `host` and `cpp`, `twai_port`'s, `can_port`'s and
shared/diag's `include`), the C sources (the fake's `twai_fake.c`,
`twai_port.c`, the S3's register file `twai_port_ll_esp32s3.c`,
`can_port.c`, shared/diag's `diag_pack.c` and `diag_build_id.c`, and
`main/`'s generated `intp_diag_table.c`), each compiled once as C
(`gcc -std=c11`) with `-DTWAI_PORT_HOST_SWITCH=1`, the host-only switch
that makes the S3 file report the kept-driver switch (twai_port T14)
supported on the fake, as `shared/twai_port/test` builds its switch cases
(the charge-interposer reviewer, 2026-12-01, for the bridge's T14
adoption), and each test's sources, objects and
`-D` flags (`hb_test_inputs`, since 2026-11-11). `run.sh` and the harness
checks that build a test from a copy (`../../harness_checks/`) all source
it, so they build what `run.sh` builds. Every test gets the fake's
`twai_fake.o` and its C++ interface `cpp/twai_fake.cpp`; `test_l2_bridge`
and `test_event_layout` get the port objects too, and the diag objects
(`diag_pack.o`, `intp_diag_table.o`, and `diag_build_id.o`, which reads
`esp_app_desc.cpp`'s `HOST_L2_BUILD_ID`). `test_l2_bridge` checks schema 5
and the reserved bytes in `fields`, and ends every case on main.cpp's
`intpDiagMisfits()` being 0 (spec 8.2). A test missing one of its
objects prints `<test> DID NOT BUILD (no <object>)`. This folder's
`esp_log.h` and `board.h` come first on the include path, so the shared
sources log through `idf_host.cpp`'s `host_log()` and ask `board_fake.cpp`
for their pins; the fake's own `host_platform.c` is not built.

**`test_l2_bridge` reads the vehicle controller, not the driver** (tester,
2026-12-02, the charge-interposer reviewer's order for the bridge's
kept-driver switch, item 3). With twai_port T14 the driver stays installed
in normal mode and the port reaches listen-only through the controller's
registers, so the driver's install mode (`fake().mode()`) reads normal
throughout. So `boot()` wires three things into the fake, after
`hardReset()`:
- a clock adapter around the host clock that logs each change of the
  controller's mode register (`twai_fake_hw_mode()`) with its time; the
  power-up switch is timed to the controller leaving normal mode, not to a
  second install;
- a transmit hook that counts `twai_transmit()` calls while that register
  reads listen-only, for every "no transmit attempted" check, beside the
  port's `tx_refused`;
- a wait hook that moves the host clock through a busy wait. Without it the
  clock stood still inside the switch's 1 ms wait (T17), the frame on the
  wire never ended, and every switch with nothing acknowledging fell back to
  a teardown (T14), where the S3 fell back in none (T19). The switch-discard
  and no-ACK power-up cases check that no switch fell back.
"Listen-only" and "normal" are that register, on a controller that is
running and out of reset mode. Can-fails: `switch-fallback-can-fail` (the
clock standing still), `../../harness_checks/l2_mutations.sh` KS1-KS3, and
`../../harness_checks/switch_discard_witness.py` (the held-frame booking).

**The charger port on the shared MCP2515 fake** (tester, 2026-12-02, the
charge-interposer reviewer's order for the charger port's adoption, port
stage (b)). The charger port is `vtrux/mcp2515_port` behind `vtrux/can_port`
(spec 2.4), set up by `main/charger_port.h`, a header. So `l2_build.sh` builds
`mcp2515_port.c` and `mcp2515_port_restart.c` from shared/mcp2515_port, and
the MCP2515 fake from its `test/` (`mcp2515_fake.c`, the chip, and
`mcp_fake_idf.c`, the ESP-IDF calls the port makes, answered on the chip):
mcp2515_port M14's one host fake. They come from the fake's checkout when
`TWAI_FAKE_DIR` is set, else the pinned one (`where shared/mcp2515_port`;
`shared_pin.py idf-match` now holds three pins to one tag). Each is compiled
as `shared/mcp2515_port/test`'s Makefile builds the port's cases: its `host/`
headers first and `MCP_FAKE_TARGET=0` (the S3). A second object of the port,
`mcp2515_port_witness.o`, has `MCP2515_PORT_ORDER_WITNESS`, for
`test_order_witness` alone. Every test links the MCP2515 fake beside the TWAI
fake. Two fakes in one build:
- the five ESP-IDF calls both define (`esp_rom_delay_us`, `esp_cpu_stall`,
  `esp_cpu_unstall`, `esp_cpu_get_core_id`, `esp_timer_get_time`) are renamed
  in each fake, and `idf_join.cpp` defines them once: the busy wait and the
  timer are the TWAI fake's, a stall reaches both;
- the one clock is the MCP2515 fake's (`host_clock.cpp`: `hostclock::powerOn()`
  powers the chip on; `hostclock::joinTwai()` sets the TWAI fake's clock
  adapter to it and a wait hook that moves it through each busy wait);
- the MCP2515 fake's board answers are renamed away, so `board_fake.cpp` is
  the one board; its port 1 is now on `SPI2_HOST`, as the x2 at 2026.12.02.2;
- `chip_view.h` is the tests' view of the chip: the names this folder's own
  model had, each one a call of the shared fake.
This folder's own model (`mcp2515_fake_chip.*`, the tables in
`mcp2515_fake.cpp`, the Arduino `SPI.h` that drove it) is retired with its
tests. `mcp2515_fake.h` stays as the register map `conformance.cpp` and the
c12_bench image include. The tests that drove the retired driver directly,
each by the reviewer's choices (a) re-aim, (b) retire, (c) move:
- `test_canport_contract`, charger half: (a), the charger's `PortView`
  through can_port, as `main.cpp` reaches it;
- `test_order_witness`: (a), the port's own witness through can_port, one
  process per case (the port is set up once per process, M2);
- `test_sameid_hold`: (a), as `test_l2_bridge`'s `sameid-*` cases through
  `main.cpp` (spec 2's order rules), under the fake's four tie-breaks; the
  rule's third part (an abandoned frame still holds its identifier) is
  mcp2515_port M7's `hold_through_abandon` case;
- `test_mcp2515_busoff`: (b), mcp2515_port M10 (`bus_off_once`);
- `test_tx_failed`: (b), M8 (`aged_and_failed`, `late`, `failed`,
  `unexplained`);
- `test_tx_stall_trace`: (b), M8's outcome cases; its trace is the port's
  `MCP2515_PORT_TX_TRACE`, which `test_switch_rows.py` checks;
- `test_tx_throughput`: (b), a model experiment with no criterion; its DLC
  and payload checks are M5's send, and the capture's throughput is
  `test_l2_bridge replay`;
- `test_conformance`, `test_mcp2515_fake`: (b), shared/mcp2515_port/test's
  `test_conformance.c` and `test_mcp2515_fake.c`, with its mutants.
Each has shared/mcp2515_port VERIFICATION.md's host-fake entries. The
harness checks of the retired model and driver went with them
(`busoff_mutations.sh`, `rx_hook_mutations.sh`, `conformance_mutations.sh`);
`hold_mutations.sh` (from 2026-12-07 `load_order_mutations.sh`, for
mcp2515_port M7's load rule) and `rx_order_prefix_control.sh` now mutate a
copy of the pinned shared/mcp2515_port.

Until 2b, an option `TWAI_FAKE` chose between this folder's own fake
(`twai_fake.h` / `.cpp`, `driver/twai.h`, the default) and the shared one
(`shared`, port step 1b's acceptance E, 2026-11-02). Both retired with the
firmware's own `port_twai.cpp`, and so did `test_twai_port.cpp`, which
tested it.

`run.sh --can-fail` runs the shared fake's can-fail,
`../../harness_checks/shared_fake_canfail.py`. Both are tested by
`../../twai_fake_option_test.py` (with `--can-fail`); the acceptance
adapter's catalogue entries are `host-bridge` and `host-bridge-canfail`.

**On `main/board_io.h`, from the Arduino removal** (tester, 2026-12-05;
spec 9, "The interposer builds on ESP-IDF v5.4.2 with no Arduino
component"; the charge-interposer reviewer's order for the pair with the
implementor's `5dfdf3b6`). `main.cpp` no longer includes `<Arduino.h>` or
`hal/usb_serial_jtag_ll.h`. It includes `board_io.h`, which without
`ESP_PLATFORM` only declares `now_ms`, `now_us`, `delay_ms`, `delay_us`
and the console calls `con_begin`, `con_printf`, `con_print`,
`con_println`, `con_read_byte` and `con_ready`. `board_io_host.cpp`
defines them all, for every test (run.sh globs it): time on the one virtual
clock, the delays advancing it; the console as `board_io.h` says the board's
is, kept per line and handed on whole at each `\n`, a line the host does not
take dropped whole, `con_ready()` false from such a line until a line is
taken. `test_l2_bridge` (`INTP_NO_SERIAL`) links only the four time calls;
`test_event_layout` reads the capture. Retired with the Arduino component,
since nothing includes them: `Arduino.h` (its clock calls, its pin calls,
and the capturing `Serial` under `-DHOST_SERIAL_CAPTURE=1`), `host_clock.cpp`'s
pin levels, and `hal/usb_serial_jtag_ll.h` with its folder (the stand-in for
`main.cpp`'s own zero-length packet, which the driver now sends itself,
`board_io.h`). `../../twai_fake_option_test.py` checks that neither
file is back in the folder the tests are built from, and that no test is
given `HOST_SERIAL_CAPTURE`.

**Where it works** (tester, 2026-11-02, the reviewer's order; AGENTS.md
"Files and folders"): one folder per run under the tree's own `scratch/`,
`scratch/cih/host-bridge/run_XXXXXX` (`cih/`, `scratch_dir.py`'s short root,
since 2026-11-05), never the
system temp folder. Every test binary and C object is built there.
`run.sh` removes it when it ends, pass, fail or
refusal, with the two tool folders above it if that leaves them empty, and
prints any folder it cannot remove. Another run's cleanup can remove those
tool folders while this run is making its own in them, so it is made with
up to three tries, after waits of 0.1 s and 0.4 s, as `scratch_dir.make`'s.
Tested by the same `twai_fake_option_test.py`.

**What it prints for the judge** (tester, 2026-11-08, the reviewer's
follow-up (B) after port step 2a). Before any build, its test list on one
line, `host_bridge tests (N): test_a test_b ...`: every `test_*.cpp` of the
folder it builds from, in the order it then builds and runs them. After
each test, one closing line, `run.sh: <test> exit <rc>` (rc 0 only if the
test, or every case of a case-based one, exited 0), or `<test> DID NOT
BUILD` instead. No test at all is a failure (exit 1). `bench_suite.py`'s
`host_bridge_judge` reads its tests from that list and each one's end from
its closing line, so a failing test, which prints no line of its own name,
is told from one that never ran. Tested by `twai_fake_option_test.py`
(`test_list_and_closing`).

| file | what |
|---|---|
| `mcp2515_fake.h` | The MCP2515's register map, SPI instructions and bit names, for `conformance.cpp` and the c12_bench image. Until 2026-12-02 with `.cpp`, the retired model's status and BIT MODIFY tables |
| `chip_view.h` | The tests' view of the shared MCP2515 fake (shared/mcp2515_port/test), under the names this folder's own model had; `wire()` gives each frame's final outcome on the charger wire (2026-12-02) |
| `idf_join.cpp` | The five ESP-IDF calls both fakes define, defined once (2026-12-02; above) |
| `host_clock.h` / `.cpp` | The one virtual clock, the MCP2515 fake's: `powerOn()`, `joinTwai()`, `advance()` (2026-12-02; until then this folder's own model's clock and pin model). Its plain pin levels for Arduino's pin calls retired with `Arduino.h` (2026-12-05, below) |
| `board_io_host.h` / `.cpp` | The host definitions of `main/board_io.h`, the firmware's one platform layer for time and the USB console since the Arduino removal (spec 9, 2026-12-05; below): time on the virtual clock, and the console captured as `board_io.h` gives it on the board (`hostcon::state()`, `hostcon::out()`) |
| `test_board_io_host.cpp` | The harness's own test of `board_io_host.cpp`: `now_us()`/`now_ms()` follow the clock, cut to 32 bits past 2^32 us; `delay_ms()`/`delay_us()` advance it exactly; nothing before `con_begin()` or after a refused one; the ring size kept; output kept to its `\n` and taken whole, `con_println()`'s `\r\n`, a 3000-character `con_printf()`; a line the host does not take dropped whole, `con_ready()` false from it until a line is taken and while unplugged; `con_read_byte()` in order, 0xff as 255, then -1. Can-fail: `../../harness_checks/board_io_host_mutations.py`, 19 mutants of `board_io_host.cpp`, each must fail it |
| `conformance.h` / `.cpp` | **The conformance sequence.** Thirteen steps (C1-C13) driven entirely over raw SPI, emitting a diffable transcript; the c12_bench image runs it on silicon. Its host run (`test_conformance.cpp`, on this folder's own model) is retired (2026-12-02): shared/mcp2515_port/test's `test_conformance.c` runs the same sequence on the shared fake |
| `l2_build.sh` | How the tests are built on the shared fake, `twai_port` and `can_port` (above), and from diag schema 5 shared/diag and `main/`'s generated table, each test's inputs included (`hb_test_inputs`, 2026-11-11): sourced by `run.sh` and by the harness checks that build a test from a copy (a copy of `main/` holds its `.c` files too); run on its own (`bash l2_build.sh OUT HB FW [g++ args]`) it builds `test_l2_bridge` (exit 0 built, 1 build failed, 2 refused) (port step 2b) |
| `idf_host.cpp` | The few ESP-IDF calls the shared sources make, on the host: `esp_err_to_name`, `ESP_ERROR_CHECK`'s failure handler (counted and printed), `host_log` and `xTaskGetTickCount`, both on the virtual clock (port step 2b) |
| `esp_log.h` | `esp_log_level_set`, which `main.cpp` calls, and `ESP_LOGE/W/I` (`ESP_LOGD` prints nothing) for the shared sources, through `host_log`; C and C++ (port step 2b) |
| `test_order_witness.cpp` | The completion-order witness, mcp2515_port's own since 2026-12-02 (`MCP2515_PORT_ORDER_WITNESS`), through can_port, one process per case: every load and completion seen and in wire order, storage that stops and never wraps, the whole-run counters, and the inversion counter shown able to count |
| `test_canport_contract.cpp` | The `CanPort` contract (`main/bridge_port.h`), through the interface: the charger port's overruns in `rxDropped()`, not `busErrors()` (since 2026-12-02 its `PortView` on mcp2515_port through can_port, as `main.cpp` reaches it); and since port step 2b (tester, 2026-11-09, the reviewer's ruling) the vehicle port's `PortView` on `twai_port` and `can_port`, against spec 2.4's mapping: `rxDropped()` rises by the frames lost to a full receive queue and a FIFO overrun; `txDropped()` by the sends refused for a full queue and with the port down (D2); `busErrors()` by one per bus error (D1); `busOff()` set at a bus-off, `busOffEvents()` one for the episode. Since 2026-12-05 (item C; spec 2 B-7c and 2.4's "bus-off recovery never", user 2026-12-04) the vehicle port does not recover: the controller stays bus-off and `busOff()` stays set after the point where a recovery would end (mutant H4). Until then the block checked an automatic recovery, the frames lost at the restart after it (D3 of 2026-11-08) and a second episode; `busOff()` clearing after a recovery and one `busOffEvents()` per episode are judged on `test_l2_bridge`'s `busoff-charger` from then (mutants W, X). Judged on what the test did (frames delivered and taken, sends refused, errors injected); the port's T7 parts are premises. Mutants Q-X in `../../harness_checks/l2_mutations.sh`. From 2026-12-02 (the reviewer's Q1 on spec 12 "2.4, 9.1") each port's registration is read from can_port itself: `can_port_registered` and `can_port_name` equal to the shared component's operations table (`mcp2515_port_ops`, `twai_port_ops`); a FAIL line is flushed at once. Mutants RG1-RG2 |
| `provenance.h` / `.cpp` | The status scale, shared by both fakes so they cannot drift apart |
| `esp_app_desc.h` / `.cpp` | Shims that let `main.cpp` itself compile on the host (until port step 2b also this folder's own `driver/twai.h`; now the shared fake's) |
| `board.h` / `board_fake.cpp` | The board layer for the host (port step 2a: `main.cpp` asks the board for its CAN ports through `main/board_ports.h`). `board.h` is the x2 component's interface at shared tag 2026.11.03, with ESP-IDF's `esp_err_t`, `gpio_num_t` and `spi_host_device_t` as plain C types of the same values, so it builds beside the shared fake's `driver/twai.h` and host headers. Since port step 2b `twai_port.c` asks it for the vehicle port's pins too. `board_fake.cpp` answers as shared/boards SPEC section 3 gives the X2: port 0 the S3's TWAI on TX GPIO7 / RX GPIO6; port 1 an MCP2515 on `SPI2_HOST` (`SPI3_HOST` until the x2 at 2026.12.02.2), CS 10, SCK 12, MISO 13, MOSI 11, INT 3, 16 MHz; no standby line on either |
| `test_l2_bridge.cpp` | **The real bridge loop**: `main/main.cpp`'s `setup()`/`loop()` driven against both fakes |
| `test_event_layout.cpp` | **Spec 8.3's event-line form**, `[t] STATE event a= b= c=` (reviewer-approved scope, 2026-10-15): every state x every event code `EV_ARMED`..`EV_VEHICLE_MODE` (132 lines, extreme t and field values) prints exactly one line in the form with that t, `stateName()`, `eventName()` and the three values; an all-zero event still prints all three fields; several events in one pass print one line each, in order; the code after `EV_VEHICLE_MODE` must have no name, so an appended event fails until the test names it. Reaches main.cpp's static `reportEvents()` and `core` by **#including `main/main.cpp`** (not listed as a source in `run.sh`) and opens the core's private `log()` with a test-side `#define private public` -- **no firmware edit**. Built **with serial**, through `main/board_io.h`'s console, which `board_io_host.cpp` captures (`hostcon::out()`); `main()` begins it as `setup()` does (`INTP_SERIAL_BEGIN()`) and checks the 2048 B ring. Until the Arduino removal (2026-12-05) the capture was the `Serial` that `Arduino.h` compiled in under `HOST_SERIAL_CAPTURE`. Can-fails: the judge refuses a field-less line, a missing field, a different name, the wrong STATE, a non-integer field and an unbracketed t; and the whole test FAILS against main.cpp copies mutated to suppress all-zero fields or to print t+1 (run 2026-10-15, SeaDrive `event_layout_mutations.txt`) |

## L2 proper: the whole bridge loop

`test_l2_bridge` compiles **`main/main.cpp` itself** -- its `setup()`, its
`loop()`, its file-static ports, its dispatch and diagnostics -- and drives
it on the virtual clock. Nothing is reimplemented, which is the point: the
diagnostic cadence, the spec 2.2 counter and spec 8.2's `bridge_ok` are
properties of that file, and a test that reproduced them would be checking
its own copy.

Built with **`-DINTP_NO_SERIAL=1`**, so it exercises the **truck image's**
code path -- the one that actually goes in the vehicle. A phase asserts
`intp_serial` reads 0, which is how a truck image is identified on the
wire.

`main.cpp` keeps its state in file statics with no way to reset them, so
this is ONE bridge lifetime read in chronological order rather than
independent cases. The phases are numbered and each says what it relies on
from the one before; phase 1 asserts the bridge actually came up, because
every later phase is vacuous if it did not.

### It immediately found that the RX path had never run

`Mcp2515Port::service()` drains `while (digitalRead(int_) == LOW)`, and
**the fake never drove the INT pin**, so the host pin map returned HIGH
forever and the driver's entire receive path had never executed. The
existing tests did not notice because the EFLG/overrun handling sits
*after* that loop, so overruns were still counted and
`test_canport_contract` passed.

Fixed by modelling INT as what it is: open-drain, active low, and
LEVEL-triggered on `CANINTF & CANINTE` (p24 s7.0). With it, the bridge
forwards 79 frames in the run instead of 0.

### Three faults in the harness itself, all the same shape

Worth listing because each produced a green or plausible result:

- **`bridge_ok` read from the wrong bit.** Guessed B4 bit 1, which is
  `chg_seen_charging` and is never set here, so "an overrun clears
  bridge_ok" passed on every frame ever sent. The schema says **bit 6**.
  Now written as a three-state sequence -- set, then cleared, then set
  again -- which no constant bit can satisfy whichever bit it is.
- **The build id decoded big-endian**, reading `0xE0A55ED1` for
  `0xD15EA5E0`. A byte reversal reads as a wrong value rather than a wrong
  decode.
- **`run.sh` built the `defs` array and never passed it**, so
  `INTP_NO_SERIAL` was missing and the test did not build at all -- while
  building fine by hand, which is the confusing direction.

### The diag report in listen-only (`diag-listen-only`)

Spec 8.3 wants the 1 Hz diag line in listen-only too, where 2.3 forbids the
status frames. The case reads `intpDiagReports()` (main.cpp's count of 1 Hz
reports, declared in the test like `setup()`): 1 Hz over 10 s of listen-only
with nothing on the vehicle side, over 5 s in normal mode alongside `0x7F5`,
and over 5 s after falling back. One predicate judges every window, and its
can-fails run on the same data: the frame-gated count (0 in listen-only, the
6cacaf88 / 615821b behaviour) and a per-tick count are both rejected.
**What it cannot show:** this build has `INTP_NO_SERIAL`, so it counts the
report, not a printed line. That the line reaches a host is bench evidence
only (evidence E10).

### One line per session boundary (`boundary-one-line`)

Spec 6.1 resets the session on every STAND_BY frame, and 8.3 logs them as one
event line. The truck sends 1 to 15 of them at a session's end
(`page00_burst_cadence.txt`); the case's 20 is its own choice. On the bench,
where the simulator then sent 20, `88566aee` printed
`session over a=2` twenty times (step 4 item 2, 2026-10-14). The collapse
read the event buffer, which main.cpp empties every pass, and no whole-trace
comparison could see that. The case reads `intpBoundaryLogs()` (main.cpp's
count of boundary lines, which survives `clearEvents()`; declared like
`intpDiagReports()`). A STAND_BY burst of 20 at 50 ms must add exactly one,
and 40 more STAND_BY frames after it must add none. Its can-fails run the
same predicate on 20 (a line per frame) and 0, and both are rejected.

### 100 ms from queueing (`age-from-queue`)

Spec 2.2's 100 ms counts from when a frame was queued, not from when it was
loaded (the user's ruling, 2026-10-15). On the bench `88566aee` delivered a
frame 188 ms after it was queued: it had waited ~88 ms behind a frame of its
own identifier (the same-id hold), then got a fresh 100 ms in the transmit
buffer (step 4 item 4, run 7). The case sends one identifier at 50/s with
nothing acknowledging. For each frame it records when it was handed in, when
the chip first held it in a transmit buffer (polled each 250 us step), and
its outcome in the chip's wire record. Then the charger comes back for
15 more frames.
- **Populations first:** at least one frame loaded fresh, one loaded after
  waiting at least 20 ms, and at least 10 delivered after the return.
- **Every outcome by queue time + 100 ms**, plus 2 ms for the whole-ms stamp
  and the attempt in flight. A frame loaded late included.
- **A frame loaded fresh still gets its whole 100 ms.**
- **Nothing older than 100 ms since queued is delivered after the return.**

The can-fails run the same two predicates on run 7's per-stage numbers
(188 ms) and on a fresh frame cut short (12 ms), and both are refused. The
case was also run against the per-stage product (`2a56b90`), where it fails.

### A switch fallback's receive discards (`fallback-rx-overflow`)

Spec 2.4 (stage (b); tester, 2026-12-02, the charge-interposer reviewer's
yes): "the RX overflow count (8.2) includes received frames that a
switch's fallback teardown (twai_port T14) discards". A fallback happens
only when T17's 1 ms wait for the frame in transmission runs out. The TWAI
fake has no frame that stays in transmission past 1 ms while the clock
moves (its arbitration-loss knob keeps a frame awaiting, and T17's
re-abort removes it: tried first, no fallback), so the case makes the wait
run out as `switch-fallback-can-fail` does: the clock stands still through
the switch's busy wait, with the head unacknowledged on the wire. The wait
hook puts 6 vehicle frames in the receive queue during that wait; the
fallback's teardown discards them. Judged on the wire: `0x7F6` B6
(`intp_rx_overflow`, since boot) rises by the frames the port discarded,
and the first `0x7F4` after the return reports `bridge_ok` clear; the
port's `switch_fallbacks` (+1) and `rx_discarded_teardown` are premises. It
judges the mapping, not why a wait would run out on the board. Can-fail:
`l2_mutations.sh` FB, `main.cpp`'s overflow sum without the fallback's
discards.

### The charger's frames on the vehicle port (`sa-c0-vehicle-port`)

Spec 2, "The charger's frames count only from the charger port" (user,
2026-11-12; tracker G): a replay onto the vehicle segment of a capture made
before the interposer existed carries the Bel's own frames (SA `0xC0`), and
they must change no state. The case sends the charger's status (state 12),
chargeInfo (16 A) and pilot timer on the VEHICLE port, with the VCU's
CHARGER and flow bit, the BMS (contactors closed) and the evap flag:
- **A1, 3 s, nothing on the charger port:** the port stays listen-only, with
  nothing on the vehicle side and no transmit attempted, and every one of
  the frames crosses to the charger segment once (`[mode]`, `[forward]`).
- **A2, 3 s, plus an SA `0xC0` frame on the charger port that the core does
  not parse** (PGN `0xFF50`, so the port is normal and the status frames can
  be read): PASSTHROUGH throughout, `chg_seen_charging` 0 and `chg_state`
  not 12 (`[arm]`), `chg_silent_expected` 1 (`[silent]`), the EVSE cap
  unknown (`[cap]`).
- **B, 2 s, the charger's frames on the charger port too** (pilot timer 1
  there, 5 on the vehicle port): MONITOR, and no other state after it
  (`[pilot]`: a vehicle-port timer read would step back at every
  charger-port reading, a spec 6.1 boundary); then silent 0, cap known and
  `chg_state` 12, so A2's checks could fail.
- **C, 1 s in MONITOR:** a charger fault frame (mux 3) on the vehicle port
  does not trip, and is forwarded (`[fault]`, `[forward]`).
- **D1, 2 s, the charger port carries only the unparsed frame; the vehicle
  port the state-12 status every 50 ms:** SAFE with "charger frames stale"
  500 ms to 1 s after the last charger-port status (551 ms when written,
  timed in 50 ms steps), and every `0x7F5` from 600 ms on silent 1
  (`[stale]`, `[silent]`).
- **D2, 2.5 s, nothing on the charger port:** listen-only again (`[mode]`).

Its can-fails are `l2_mutations.sh` Y (main.cpp hands vehicle-port SA `0xC0`
frames to the core's charger handler instead) and Z (main.cpp also reads them
as charger frames, forwarding them as before). The reference core's side,
judged the same way, is `test_trips.py`'s
`test_sa_c0_counts_only_from_the_charger_port`, with eight wrong cores.

### Bus-off under spec 2 B-7c (`busoff-vehicle`, `switch-wait-busoff`, `round-busoff`, `busoff-charger`)

Spec 2 B-7c as changed 2026-12-04 (user; item C of the charge-interposer
reviewer's batch of the same day, written 2026-12-05 on
charge-interposer/main 97175bd5, shared tag 2026.12.05 with twai_port
T21): the vehicle-side controller stays bus-off until the board restarts,
and the board requests no mode switch of the vehicle port while it is
bus-off; the charger-side controller recovers by itself and bridging
resumes; `bridge_ok` is clear while a controller is bus-off. Each vehicle
case turns the fake's recovery on the clock on, so a recovery the port
started would end, and judges the controller still `BUS_OFF` seconds later
with nothing discarded by a recovery:

- `busoff-vehicle`: 6 s of bus-off with the charger talking, silent past
  2.3's 2 s, then talking again. No switch (`twai_port_last_switch`'s
  `seq`), no install and no mode-register change after the fake's own
  listen-only write at the bus-off; nothing on the vehicle wire.
- `switch-wait-busoff` (twai_port T21): the controller goes bus-off at the
  kept-driver switch's first busy wait, its 1 ms wait for a head frame
  nothing acknowledges. No fallback, no install, still bus-off 3 s later,
  no further switch; the port's report (`refused_bus_off`, `reinstalled`)
  is printed as the premise.
- `round-busoff`, `round-busoff-inflight-failed`: a bus-off after the first
  power-up round frame. The board's count equals the wire, and 2.3's switch
  to listen-only at the end of the wait is not asked for (no switch, one
  install). Until 2026-12-05 they expected recovery and listen-only within
  100 ms.
- `busoff-charger`: unchanged: the charger's own recovery, `bridge_ok`
  clear in the first status frame after the bus-off and set again later,
  bridging both ways after it.

`bridge_ok` while the vehicle side is bus-off: no status frame reaches a
wire then, since the status frames go out on the vehicle controller. By
the charge-interposer reviewer's ruling of 2026-12-05 (Q1, answer (b)),
each vehicle case above judges every `0x7F4` the board hands the
vehicle driver while that side is bus-off (the tx hook sees each
`twai_transmit()` before the fake refuses it): each must carry `bridge_ok`
clear. If the board hands none over, the case prints "bridge_ok not
judged: no status frame handed over while bus-off" and a `NOT JUDGED`
line, and exits 3 with no "all checks OK" line; the suite's judge makes
such a case VOID, never PASS (`notJudged()`; any FAIL in the case still
makes it FAIL). On charge-interposer/main 97175bd5 the board hands over 6
(`busoff-vehicle`), 4 (`switch-wait-busoff`) and 3 (each `round-busoff`
case) status frames, each with `bridge_ok` clear.

`rx-lost-at-recovery` retired: no restart after recovery exists. Its
can-fails: `l2_mutations.sh` H-H4 (the vehicle port set up with automatic
recovery, against each vehicle case and the contract), SW and SW2 (a switch
asked for whatever the bus-off level), BO-BO3 (`main.cpp`'s bus-off input
to `bridge_ok` reading the charger port only, against each vehicle case),
NJ (no status frame while the vehicle port is bus-off: `busoff-vehicle`
must exit 3, not judged, with no FAIL; with its own self-test, that a
FAILing case is not taken as not judged), W and X (port_view.h's `busOff()`
and `busOffEvents()` lines, now against `busoff-charger`).

Spec 8.2 as changed 2026-12-04: a frame the vehicle-side controller reports
failed counts, bridged or the board's own. `bridge-ok-diag-failed` now
expects the first `0x7F4` queued after the board's own `0x7F5`-`0x7F7`
completed failed to read `bridge_ok` CLEAR, judged from the driver's frame
log (`twai_fake_sent`), and SET again once nothing fails; until then it
asserted the opposite. `bridge-ok-diag-refused` (refused at the driver: not
reported failed, not bridged) still expects no change. `bridge-ok-veh-failed`
passes since 479b4980 and lost its KNOWN-FAIL marker (and the suite's
`KnownFail` entry). Can-fails TF and TF2 (`bridge_health.h`'s `tx_failed`
input removed).

**History from here on.** The sections below about the charger port,
the conformance sequence's host run, the model and its status table
describe this folder's own MCP2515 model and the interposer's own driver
(`port_mcp2515.cpp`), both retired with the charger port's adoption
(2026-12-02; above). They are kept as the record of what was found; the
tests and scripts they name are gone unless the sections above name them.

## Bus-off on the charger port

Added 2026-10-04, completing spec 9.1's bus-off coverage -- the TWAI side
had it and the MCP2515 side was declared `NOT_MODELLED`.

**The error source is the whole point, and it is a second one, not the
existing one.** Per ISO 11898 an error-passive transmitter stops counting
*acknowledge* errors, which is why the no-ACK path pins TEC at 128 and can
never reach bus-off -- the `DEFERRED` item, and the reason the 100 ms
age-out exists at all. A **form, bit or stuff** error (p47 s6.3-6.5)
carries no such exception, so `setBusErrors(true)` drives TEC up by 8 per
attempt until it exceeds 255. The two sources stay separate and a test
asserts the no-ACK one still cannot reach bus-off.

Datasheet, confirmed by text extraction **and** the rendered page:

| fact | cite |
|---|---|
| error-passive at TEC >= 128; bus-off when TEC **exceeds** 255 | p47 s6.7 |
| recovery is 128 occurrences of 11 consecutive recessive bits (2816 us at 500 kbit) | p47 s6.7, p48 Fig 6-1 |
| recovery needs **no MCU intervention** -- a real difference from the TWAI port, which `service()` must restart | p47 note box |
| the edge out of bus-off returns to **error-active**, so both counters clear | p48 Fig 6-1 |
| nothing is transmitted or received while bus-off | p47 s6.6 |

Because bus-off needs TEC to *exceed* 255, the counter cannot live in the
8-bit TEC register; the model keeps it wider and the register carries
`min(tec, 255)`.

Figure 6-1 labels the error-passive edges `REC > 127 or TEC > 127` and
s6.7's prose says "equals or exceeds 128". These are **the same
threshold** -- the counters are integers -- so the figure and the prose
agree. Noted explicitly because an earlier draft of this README recorded
it as a discrepancy with the prose overriding the figure, which would
have sent the next reader looking for a conflict that is not there.

### Mutation-tested

`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/busoff_mutations.sh` (SeaDrive).
B (transmitting while bus-off), C (recovery not clearing TEC), D (a 128-bit
instead of 128x11 window) and E (removing the no-ACK pin, so the two error
sources collapse into one) are each caught on their own check.

**A is an equivalent mutation and is asserted to survive.** `>= 255` and
`> 255` fire on the same attempt because TEC moves by 8 from 0 and never
takes the value 255. The predicate stays faithful to the datasheet wording
rather than being loosened to whatever a test can defend.

Two faults the script found in the test itself, both the usual shape:
offering **one** frame meant bus-off unloaded the only pending buffer, so
"nothing is transmitted while bus-off" passed with the guard deleted; and
the first version sampled TEC at fixed times computed by hand, all of
which landed after the ~11 ms entry-and-recovery cycle had finished and
read `TEC=0` as though nothing had happened. It now watches for the event
instead of predicting when it occurs.

## The TWAI fake (retired at port step 2b)

**History.** This section describes this folder's own TWAI fake and
`test_twai_port`, which retired at port step 2b with the firmware's
`port_twai.cpp` (2026-11-08): the vehicle port is now `vtrux/twai_port`,
built here on the shared fake (top of this file). Its results were about
`port_twai.cpp` and carry no weight for the new port. Of
`twai_mutations.sh`'s sites, the loss-figure terms and the recovery mode
moved into `../../harness_checks/l2_mutations.sh` (D, H, K, L), and the
frames lost at the restart after recovery were its M, against
`test_l2_bridge`'s `rx-lost-at-recovery` (spec 2.4 D3), both retired on
2026-12-05 when spec 2 B-7c left the vehicle port with no recovery.

Written 2026-10-04, and it existed to answer a specific embarrassment:
**`TwaiPort::rxDropped()` and `busOffEvents()` had no executed test at
all.** `busOffEvents()` was added to the `CanPort` interface with nothing
calling it, and the `rxDropped()` delta-accumulation fix was
compile-verified only. Both carried a defect.

Derived from the toolchain's own
`framework-arduinoespressif32-libs/esp32s3/.../driver/twai.h`, never from
`port_twai.cpp` -- the same rule as the MCP2515 fake, for the same reason.

**The detail that makes the test real:** per that header,
`twai_initiate_recovery()` ends in **STOPPED**, not RUNNING. That is why
`TwaiPort::service()` calls `twai_start()` on seeing `TWAI_STATE_STOPPED`.
A fake that recovered straight to RUNNING would make that branch dead code
and it would never be tested.

Losses are produced by the real mechanism rather than injected: the RX
queue is sized from the port's own `rx_queue_len`, so delivering more
frames than the port drains fills it and the overflow is booked to
`rx_missed_count` exactly as the controller would.

### The defect it found

`bus_off_events_` **under-counted**. `st` is a snapshot, so the pass that
restarts a recovered controller reads `STOPPED` and never reaches the
`state == RUNNING` test that clears `bus_off_`. The flag then cleared only
on some later pass, and because the increment is gated on `!bus_off_`, a
genuine second bus-off arriving before that pass was swallowed. It reaches
spec 8.2: `bridge_ok` would read fine across a bus-off it never booked.
Fixed by ending the episode on a successful restart.

### Mutation-tested, including one mutation that must SURVIVE

`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/twai_mutations.sh` (SeaDrive) puts
each defect back. A and B (the max-form, and the unclosed bus-off episode)
are caught on their own checks, as is D (dropping `rx_overrun_count` from
the loss figure).

**C is asserted to survive, and that is deliberate.** Removing the
`if (!bus_off_)` guard changes nothing any honest test can see, because
`TWAI_ALERT_BUS_OFF` is documented as "Bus-off condition **occurred**" --
an edge raised on the transition and consumed by `twai_read_alerts` -- so
a correct driver never raises it twice in one episode. The guard stays as
defence rather than being deleted on the strength of a surviving mutation.
Asserting the survival turns it into a tripwire on the **fake**: if it ever
starts being caught, the model has begun re-raising BUS_OFF within an
episode, which contradicts the header.

## The conformance sequence

Written 2026-10-04. The same sequence is meant to run against the fake
(anywhere) and against the real MCP2515 (on the bench), and the two
transcripts diffed. The status on each line says how to read a difference:
a **DATASHEET** line that differs means the model or the reading is wrong;
an **UNKNOWN** or **DEFERRED** line that differs is the bench answering
what the document would not.

The fake's transcript is kept at
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/mcp2515_conformance_fake.txt` (SeaDrive).

**It does not name buffer numbers on the wire, and that is deliberate.** A
dongle cannot see which of TXB0-2 a frame came from, so a sequence that
asserted on buffer numbers would be unrunnable against the only subject
that can settle the ordering questions it exists for. Every frame carries
a buffer tag in `data[0]` and the observable is the order of tags.

| step | what it settles |
|---|---|
| C1 | RESET defaults and that RESET enters Configuration mode |
| C2 | BIT MODIFY both ways, including the **silent widening** of the mask to FFh on a non-modifiable register, and that TEC is not host-writable |
| C3 | The READ STATUS bit map -- the orientation anchor the driver's TXnIF reads depend on |
| C4 | When ABTF/MLOA/TXERR clear (**UNKNOWN**, not asserted) |
| C5 | The p15 s3.2 tie-break under **one** RTS. A clean datasheet test |
| C6 | The driver's one-RTS-per-buffer pattern. C5 and C6 must **differ** -- that difference is the finding. But C6's line is **UNKNOWN, not DATASHEET**: on the fake the order is determinate, while on silicon it depends on how long three RTS instructions take against the frame already on the wire, so **the bench measures a rate there, not an order**. It was marked DATASHEET until the review session caught it, which would have made a different order on the real chip read as a model or datasheet error when it is neither |
| C7 | TXP beats buffer number. Its expected order is the exact reverse of C5's, so it cannot pass by accident if C5 does |
| C8 | Same identifier, varying DLC (**UNKNOWN** -- spec 2) |
| C9 | A segment with nothing acknowledging: the TEC trajectory and whether bus-off is reached (**DEFERRED**, the highest-value bench item) |
| C10 | Aborting a buffer that has not started |
| C11 | Receive-overrun flags and clearing them |
| C12 | Receive rollover and buffer order (reviewer, tracker "RX rollover order", 2026-10-08): A and B unread land in RXB0 / RXB1; after A is taken, C lands in RXB0, **newer than the B beside it**; a rollover into a full RXB1 sets RX1OVR; clearing RXnIF by BIT MODIFY frees a buffer; READ RX `0x96` starts at RXB1D0. Needs a sender on the segment (`Target::injectFrame`); every action is sequenced by the script, so the bench needs no timing precision |
| C13 | The frames the chip keeps on an overflow, read back whole (reviewer, 2026-10-15): every injected frame carries a full payload (`payloadByte`: byte i = tag + 0x1D * i) and a buffer is read with READ RX (13 bytes, SIDH..D7) and compared on identifier, extension, DLC and data (`compareWhole`; its can-fails in `test_conformance`). (1) One held frame (own id, DLC 6) is read back intact once RXB1 frees; (2) a second overflow while one frame is held: which frame is stored after the buffers free (silicon 2026-10-15: the newest; the held one is lost), and whether any read is partly overwritten (none was) |

### Receive order through the bridge (`test_l2_bridge rx-rollover-order`)

C12 settles only where the chip puts each frame. Whether the bridge then
forwards A, B, C (spec 2) or A, C, B is judged through `main.cpp` in the
L2 case `rx-rollover-order`. C is placed with
`Mcp2515Fake::deliverWhenFreed()`: it arrives at the instant RXB0's RX0IF
is cleared, by whatever means the driver uses, which is a window the
driver's own SPI timing opens and no time chosen in advance can hit. Two
variants (three identifiers; one identifier three times), three reps each,
and a control where C arrives only after B is taken, which must read
A, B, C -- so the case is shown able to pass. The hook's own checks are in
`test_mcp2515_fake` and are mutation-tested by
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/rx_hook_mutations.sh`.

`rx-rollover-refill` is the reverse interleaving, which the reviewer asked
for ahead of the fix:
- A is taken, and C refills RXB0;
- B is taken, and D rolls into RXB1 while C still sits in RXB0;
- so the NEWER frame is in RXB1, and spec 2 requires A, B, C, D.

Its setup assertion uses the hook's `firedSeq()` and
`otherFullWhenFired()`: C must arrive while B is resident, then D while C
is resident. A build that takes C before B never puts D beside C. That is
reported as a setup failure, never as a pass.

`rx-rollover-midread` (2026-10-09) is the third interleaving the rollover
fix (`be4c921`) names as ordered, which it could not test:
- A sits alone in RXB0, and RXB1 is empty;
- B arrives WHILE the board reads A, so (RX0IF still set until CS rises)
  it rolls into RXB1;
- C lands in the freed RXB0 beside B, so spec 2 requires A, B, C.

B is placed with `Mcp2515Fake::deliverDuringRead()`, which fires after the
first data byte of the next READ RX naming a full RXBn, before CS rises.
The setup assertion requires B delivered mid-read with RXB1 empty before
and full after, and C delivered with B resident. Its checks are the
`midread:` lines in `test_mcp2515_fake` (mutations P, Q, R in
`rx_hook_mutations.sh`).

**Can-fail for all three cases:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/rx_order_prefix_control.sh`
builds `test_l2_bridge` with the current driver (all three must pass) and
then with `port_mcp2515.cpp` from a commit before the fix (default
`9021d5e`). There `rx-rollover-order` and `rx-rollover-midread` must fail
on their order check with their setup met; refill is only reported.

**Not a host case:** be4c921's stated assumption, that two frames cannot
both arrive between the RXB0 read's CS release and the status re-read.
The fake has no time between instructions to put them in. It is a silicon
measurement (C12, acceptance step 4).

### Three receive-model corrections (2026-10-08)

Found while writing C12, from DS20001801J read as text **and** rendered:

- **A buffer is full exactly while its RXnIF is set** (p23 s4.1.3, p26
  Fig 4-3). The model kept a separate "full" flag that only READ RX
  cleared, so a driver clearing RXnIF by BIT MODIFY would have met a
  buffer that never took another frame.
- **A rollover into a full RXB1 sets RX1OVR** (p26 Fig 4-3), not RX0OVR.
  The status table carried this as UNKNOWN; the flowchart settles it.
- **READ RX's m bit starts the read at Dn0** (p68 Fig 12-3), and received
  frames now live in the RXBn registers, so a plain READ returns them
  without freeing the buffer. m was ignored.

None of the three changed any earlier result: the suite's output before
and after differs only by the new checks and the retired UNKNOWN entry.

**The assertions say what the FAKE must do, and never predict silicon.**
Freezing a guess about the real chip into a test means the bench can no
longer contradict it without "breaking" something. Most assertions are
therefore datasheet-grade; C6 is the exception and is asserted only
because the fake's order is determinate and the assertion guards the
model's RTS handling -- its transcript line stays UNKNOWN.

### It was mutation-tested before being trusted

`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/conformance_mutations.sh` (SeaDrive)
breaks one DATASHEET behaviour at a time and requires the sequence to fail
**on the line that behaviour belongs to** -- a failure somewhere else is
incidental coverage and the script says so. Ten mutations: inverted
tie-break, BIT MODIFY honouring the mask everywhere, TXP ignored, the
no-ACK limit removed, TXREQ left set after a successful send, and (rev 3,
2026-10-08, C12) RX0OVR on a rollover overflow, READ RX ignoring m, only
READ RX freeing a buffer, READ RX leaving RXnIF set, and BUKT ignored.
All ten are caught on their own line. Each mutation also verifies that it
applied, because a `sed` that matches nothing produces a clean run that
reads exactly like the test passing.

**That check was itself too weak, and it hid a no-op for days.** Until rev
4 (2026-10-09) it confirmed only that the pattern was absent *after* the
sed. D's pattern had been rewritten out of the fake on 2026-10-04 (TEC
moved behind `tecSet`), so D mutated nothing, "survived", and was carried
as a coverage gap. The script now requires:
- the pattern to be in the source first;
- the file to change.

A self-test shows that a stale pattern is refused. Retargeted, D is caught
on C9. The same check is in `rx_hook_mutations.sh`.

`l2_mutations.sh`'s B (INT ignoring CANINTE) "survived" for a different
reason: it ran against the L2 cadence case, though the behaviour is asserted
on the chip directly (the INT block in `test_mcp2515_fake`). It now runs as
O in `rx_hook_mutations.sh` and is caught there.

Inverting the tie-break (A) is the one worth knowing: it collapses C5 and
C6 onto the same order, which is precisely the distinction the TX-ordering
question turns on.

### Two defects this sequence found in itself

Both are the recurring shape -- a check that passes while testing nothing:

- the no-ACK checkpoints were **absolute**, and the earlier steps had
  already advanced the clock past the first few, so all five TEC samples
  landed at the same instant and still printed as a trajectory;
- the forced-mask step used **TEC**, which is *also* read-only, so the
  write was dropped before the mask mattered and the step returned the
  same value a chip honouring the mask would give. Two properties, one
  observation, ambiguous between them. It now uses `TXB0SIDH`.

## Where the model comes from

Microchip **DS20001801J**, in reverse-it's `projects/vtrux/tools/interposer/firmware/datasheets/`
(not moved to this repo), never from
`port_mcp2515.cpp`. A fake that borrows the driver's opcode map agrees with
the driver's mistakes, and a conformance sequence written from the same
borrowed map then agrees with both.

Constants were derived from the document first and diffed against the
driver afterwards: **0 mismatches in 31**. That is a result about the
driver — it is talking to the chip the document describes — and not a
reason to have copied it.

Every citation is confirmed **both** by text extraction **and** by the
rendered page (user's rule, 2026-10-04). Neither alone is enough, and this
document shows why in two different ways:

- **table shading is invisible to text extraction.** Which registers accept
  BIT MODIFY is marked only by shading in p63 Table 11-1; the dump carries
  the note explaining what shading means and not one bit of which cells
  have it;
- **figure labels do not dump in bit order.** The p70 READ STATUS labels
  come out of the text dump in a different order from their actual bit
  positions. Taken alone it gives a wrong bit map.

A table with explicit `Bit 7 … Bit 0` headers, like p63 Table 11-2, *is*
safe to read from the dump. A figure is not.

## The status table

Six statuses, in `mcp2515_fake.h`, descending by how much weight a result
resting on them can bear: **MEASURED** (our bench) → **DATASHEET** →
**DEFERRED** → **RECALLED** → **UNKNOWN** → **ASSUMED**.

`DEFERRED` is its own status because "the document explicitly declines to
say" is different from "nobody has looked", and the bench should prioritise
it accordingly.

### Not yet resolved

| status | item |
|---|---|
| **DEFERRED** | A transmitter with nothing acknowledging stays error-passive and never reaches bus-off. p47 §6.7 gives the thresholds and hands every increment rule to "the CAN bus specification". **Modelled that way.** If it is wrong, a silent charger segment cycles bus-off every ~2.8 ms, `busOffEvents()` climbs all through every drive, and spec 8.2's `bridge_ok` reads clear on every status frame of every journey — a flag that is always false says nothing. The 100 ms age-out exists for this case, so it is the most valuable item to settle |
| **UNKNOWN** | When ABTF/MLOA/TXERR are cleared: p15 §3.3 says "when TXREQ is set", the p17 flowchart clears them at the top of every attempt. Decides whether TXERR can read 1 on a frame that eventually went out. Modelled as the flowchart |
| **UNKNOWN** | Reloading a buffer whose aborted frame is still on the wire. p15 says only to write when TXREQ is clear, and our abort clears it early |
| **UNKNOWN** | Whether frames sharing an identifier keep their order (spec 2, corrected 2026-10-04) |
| **RECALLED** | CNF1-3 writable only in Configuration mode; mode-change latency; CS high aborting an instruction mid-way |
| **ASSUMED** | SPI byte time; arbitration against other nodes — the fake has no shared medium, so **any load-dependent result needs the bench whatever this shows** |

## What the model found about our own driver

With **one RTS instruction** requesting all three buffers, the p15 §3.2
tie-break sends TXB2, TXB1, TXB0 — newest-first, as the generator-inhibit
session predicted.

But `loadAndSend()` issues **one RTS per buffer**, so TXB0's request
reaches an idle controller and starts transmitting before TXB1 and TXB2 are
requested at all. The tie-break then only orders what queued behind it.

That refines the hypothesis rather than contradicting it, and it fits the
bench data better than the original form did: the transposition is rare,
always by one position, and needs varying frame lengths — because the
length of the frame already on the wire decides whether the next buffer is
still waiting when the one after it is requested.

**The fake hid this from itself at first.** Its RTS handler applied the
instruction's three bits one at a time and started the engine after each,
so a single RTS behaved like three and the tie-break could never be
observed. Fixed; both cases are now tested separately.

## Standing rule for this folder

**Every DATASHEET behaviour gets a test that asserts it against the chip
model DIRECTLY, not through the driver.**

The RTS defect above is why. A model exercised only through
`port_mcp2515.cpp` is a model whose observable rules are chosen by the
driver's usage pattern: the driver issues one RTS per buffer, so a bug that
made a multi-buffer RTS behave like three separate ones was invisible from
that direction, and the rule it broke was the one the whole TX-ordering
investigation turns on.

A fake wrong in the same direction as a defect confirms the defect. A fake
wrong in the direction that makes a rule unobservable is worse, because
everything stays green and the rule simply never gets tested.
