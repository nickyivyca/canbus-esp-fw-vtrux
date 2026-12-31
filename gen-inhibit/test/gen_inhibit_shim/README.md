# E1 — the shim's own tests, against a fake TWAI driver

`../gen_inhibit_host` compiles the pure **core** and none of `gen_inhibit.c`.
That is not a gap in coverage, it is a whole component — and in the four days
to 2026-09-25 **four defects in a row lived exactly there**, every one of them
invisible to a suite that was green throughout:

| | |
|---|---|
| `dc571cb` | alerts read only after an inhibit frame, crediting whatever was pending |
| `632af32` | the fix closed the inhibit-first ordering and left diag-first open |
| A3 | `can_send()` and the three SLCAN channels — no core involvement at all |
| spec 11 | a self-imposed OFF that could not say why |

## Running it

```sh
export REVERSE_IT_DIR=<the reverse-it project folder>   # required, no default
python3 -B ../../tools/bench/canre_pin.py install         # once per worktree
make run       # shim_test and its _autoarm, _forceinh, _pro, _engmon and _abortarb builds
make asan && ./shim_test && ./shim_test_engmon && ./shim_test_abortarb
```

Builds `../../firmware/main/gen_inhibit.c`, `gi_page.c` and `gi_inhibit_dev.c` and
the core (`gen_inhibit_core.c`, `gi_signals.c`, `gi_intercept.c`, `gi_inhibit.c` and
`gi_inhibit_module.c`) against mock platform headers in `mock/`. Needs pthreads and Python 3; no ESP-IDF.
`mock/board.h` stands in for the board component's `board.h` (shared/boards
SPEC B5), and `fake_can.c` answers as `wican_v3` does: port 0's TWAI pins,
and its standby line, which `fake_board_standby()` reads back.
The stock header `gen_inhibit.c` includes, `comm_server.h`, is the shared
component `vtrux/wican`'s (shared/wican W3, port step 1a). Since port step 1b
the CAN port is shared too, and compiled as shipped from beside it:
`vtrux/can_port` (the stock `can.h` calls in `can_stock.c`, which replaced
`main/can.c`) and `vtrux/twai_port` with its C3 register file, on the TWAI
driver fake both projects' host builds use, `shared/twai_port/test/`
(twai_port T10): its `twai_fake.c`, and its ESP-IDF TWAI headers after the
shim's own stand-ins on the include path. `shim_harness.c` wires the fake to
the shim (see below), and `fake_port.c` holds the port's one link stub, the
tick count. The shim compiles against the version gen-inhibit pins: the
checkout `../shared-<tag>/` beside the worktree root. Since stage (b) batch 2 the
diag frames are packed through `vtrux/diag` (spec 10), so the shim also
compiles, as shipped, the generated table `../../firmware/main/gi_diag_table.c`
and shared/diag's `diag_pack.c` and `diag_build_id.c` (the latter reading
`mock/esp_app_desc.h`), from the same checkout, and `DIAGDIR=<folder>`
overrides the folder.

`wican_ref.py` prints the checked `shared/wican` folder, and the Makefile
takes everything else from beside it. Since the gen-inhibit reviewer's batch
of 2026-12-03, group (b) item 6, it builds no path itself. It checks
`shared/wican`, `shared/twai_port` and `shared/diag` with
`../../tools/bench/gi_core_pin.py`'s `check(start, component)`: each
`firmware/shared_pins.json` entry is checked by the pinned shared/tools'
`check_component()` (R23), and the manifest must name the paired dependency
at the pin's tag. `shared/can_port` and `shared/state_copy` are checked the
same way where `gi_core_pin.py` takes them. All of them must be in one checkout. A refusal
exits 2 and names the reason, such as a missing checkout and the command
that creates it. It loads `gi_core_pin.py` under a lock of its own, and puts
it in `sys.modules` only once it has run (the gen-inhibit reviewer's batch of
2026-12-04). `test_wican_ref.py` tests it, racing the load from two threads
with the tester's `../../tools/test_load_race.py`, and its `--mutants` is the
can-fail (13 edits of `wican_ref.py`, all caught). Where the checkout is
elsewhere, such as in the copy of the project folder `mutate.py` works in, or
on another machine, give `WICANDIR=<its shared/wican folder>` to `make` or in
the environment.
`make` also builds the long-arm stimulus first, from the project folder with the
pinned `canre` (see "Building the long-arm stimulus" below), and stops if
`REVERSE_IT_DIR` is not set or that `canre` is not installed.

**Exit codes:** 0 all cases pass, 1 a case failed, 2 a case was still running
at its wall-clock budget (20 s, or what the case declares with
`case_budget()`). A `SIGALRM` armed in `case_begin()` enforces the budget
while the case runs, and the line before the exit names the case. Until
2026-10-20 the budget was judged only in `case_end()`, which a hung case never
reaches: the tester's run of `b341e0d` built with WSL gcc 9.4 sat in case 5
for 17 minutes with the budget silent.

`shim_test_autoarm` is the same sources with the boot auto-arm compiled in
(`GEN_INHIBIT_AUTOARM_MODE=GEN_INHIBIT_PASSIVE`). It runs the one case that
needs it (spec 3.2, "arming comes after it"); every other case arms by hand.

`shim_test_forceinh` is the same sources with `GI_FORCE_INHIBIT=1`, as the
`forceinh` variant builds them (spec 6.5). It runs only cases 85 to 92, the
force-inhibit cases. `mutate.py` runs it after `shim_test` for every mutant.

`shim_test_abortarb` is the same sources with `TWAI_PORT_ABORT_IN_ARBITRATION=1`,
as the `abortarb` variant builds them (spec 12.4, "abort in the arbitration
field"; `vtrux/twai_port` T23). It runs only `abortarb_cases.h`:
- **arb 1:** the page's object `twai_port` has each of T23's three figures by
  its own name.
- **arb 2:** the worker reads them, once for a page, in the page's copy.
- **Case 26 again:** the page still fits the buffer with the object on it.

A link-time wrap gives the page three figures that differ. The wait and the
counts themselves are tested in `shared/twai_port/`. Case 116, in `shim_test`,
shows that the page has no such object without the switch. The mutants A01 to
A04 are the can-fail.

**Cases 117 and 118: nothing is loaded while the controller still sends** (Q201).
An abort can free the buffer as its frame starts, with that frame still on the
wire. Case 117 makes that with the fake's `twai_fake_set_early_free()`: the answer
waits for the page's end and goes out within about 1 ms of it, with no received
frame to wake the worker. Case 118 runs `gi_sched.c` alone against a controller of
five variables: what the buffer reads, when an answer waits, and the longest abort
without one from an earlier arm. The mutants Q01 to Q04 are the
can-fail. Q05 is expected to survive: no case reaches the guard that it removes (its entry in `mutate.py`).

`shim_test_pro` is `shim_test`'s sources and cases in the WiCAN Pro's
configuration (`SHIM_TWO_CORES=1`; spec 2 and 12.4, "Per board"): two cores,
the worker on core 1, and `vtrux/twai_port`'s ESP32-S3 register file. So
twai_port refuses an install from any task but the worker (T22). A case that
brings the bus up as some other caller says so with `ft_on_can_core()`. The
harness still runs one thread at a time: nothing here shows what two cores
do at once.

`shim_test_engmon` is the same sources and the engine monitor module's, with
`GI_ENGINE_MONITOR=1` and the Pro's two cores, as the `pro_engmon` variant
builds them. It runs only `engmon_cases.h`, 23 cases of its own: the hook
into the `0x051` intercept with its trips passed to the module, one user at a
time, the bus that the module can own with the inhibit off, the refusals, and
the page's room for the object (`../../engine-monitor/SPEC.md` M3, M7, M8;
`../../SPEC.md` 1 goal 2 and 8.1). What the module decides by itself is in
`../engine_monitor/`. The two HTTP handlers, `main/gi_engmon_web.c`, are not
compiled on the host. Its two halves of the shared part, `main/gi_engmon_module.c`
and `main/gi_engmon_dev.c` (`../../SPEC.md` 3.4), are. Case 21 is the withdrawal by
module, on the scheduler alone; the mutants Y01 to Y07 are for the shared part's
list of modules. Cases 22 and 23 are the diag frames, `0x7FA` and `0x7FB` (M8.3): when
the seven pages go out, and the bytes. The mutants X01 to X38 are its can-fail. The wire check
in `shim_harness.c` allows a `0x051` with B0 `0x0B` in this build only.

**The status page's copy** (spec 11). On the device the page waits for the
worker to make it. In this harness that would let virtual time run in every
page read, so by default `page_copy.c` makes the copy at the page's wake,
on the reader's thread, with `vtrux/state_copy` as shipped and the firmware's
own fill. `ft_page_by_worker(true)` takes the device's path (cases 109 and
110). A build that links `gen_inhibit.c` compiles `page_copy.c` in place of
`state_copy.c`.

## What the model has to get right

The driver model is the shared fake, `shared/twai_port/test/twai_fake.c`, the
testers' (twai_port T10, T11), merged at port step 1b from this folder's
`fake_twai.c` and the interposer's fake and checked against ESP-IDF v5.4.1's
driver source. Its README says what each behaviour rests on. It is not the
ESP32's peripheral and a green run here is **not** evidence about hardware.
The properties the shim's defects turned on, which it keeps:

- **alerts are latched bits shared by every frame** — `TWAI_ALERT_TX_SUCCESS`
  says *the previous* transmission succeeded, with no indication of which, and
  reading clears it;
- **one transmit buffer, with the driver's queue behind it** — so a frame in
  the buffer holds back everything behind it, and `msgs_to_tx` is the only
  attributable completion signal;
- **completion takes time**: 200 us a frame here, settable per case and per ID;
- **a controller that is not running receives nothing** -- with no driver
  installed, stopped, or bus-off, a delivered frame is dropped and counted
  (`ft_rx_dropped_off()`), and install and start each begin with an empty
  receive queue, as `components/driver/twai/twai.c` does (IDF 5.4.1). Until
  2026-10-16 only bus-off dropped, so frames delivered after a mode 0 queued
  with nothing to take them and `replay_scn()`'s drain never returned.

**What is the shim's own** is `shim_harness.c` and `shim_harness.h`, which were
`fake_twai.c` and `fake_twai.h` until 1b: the worker scheduler, the virtual
clock (the fake's clock adapter reads it), the log capture, the task handles
and notifications, the reset reason, and the wire invariant below, which the
fake's transmit hooks call. Its `ft_*` calls on the driver are its names for the
fake's knobs and readings. A fault the fake cannot inject is added to the fake
by the tester, not modelled here (gen-inhibit reviewer, 2026-10-31). One
observation the fake does not record, which thread installed the driver, is
taken at the call through the linker's `--wrap` (Makefile).

**One delivery is placed by `--wrap` too** (2026-11-23, spec 7 trip 7).
`ft_deliver_at_count()` delivers an ordinary frame between the scheduler's
completion read and its count of the receive queue. In virtual time nothing
arrives between two driver calls in one worker turn, so the harness wraps
`twai_port_status()` to see the first firmware read that finds no frame of
ours pending. It wraps `can_msgs_to_rx()` to deliver the frame before the next
count. Reads made inside `gen_inhibit_get_stats_json()`, which the step hooks
call at every step, are left out. This places a delivery the fake already
makes. It injects no fault, so it is not the fake's to add. It is in
`deliver_at_count.c`, which only this folder's Makefile links. The tester's
spec shim compiles `shim_harness.c` without these `--wrap` flags.
`abort_reads.c` is linked the same way. It wraps
`twai_port_abort_if_awaiting()` to log when each read came and what it
returned (cases 69 and 70, "The negative control").

Determinism: virtual time, and the worker thread never runs concurrently with
the test. Two runs of the same script produce the same trace. **It therefore
cannot find a race** — that is out of reach here and belongs on hardware.

## The invariant every case is checked against

`tx_ok` means "frames that completed on the wire", so it can never exceed the
number of `0x051` frames the driver actually completed. Every mis-crediting
bug this component has had violates exactly that, whatever the mechanism —
which is why the check is stated as a property rather than as a replay of any
one defect's shape.

## Three things this file got wrong before it worked

Worth keeping, because each produced a **passing** test that proved nothing:

1. **Case 1 fed one frame and then ran 1.6 s of silence.** The device aborted
   on bus-loss at 1.015 s, stopped transmitting, and "tx_ok did not move"
   passed for a reason unrelated to the case. Fixed by `keep_alive()`.
2. **`ft_stall_next()` stalled whichever frame was queued next** — and
   `gi_tick()` may emit a diag page first, so the stall landed on the diag.
   Fixed by `ft_stall_id()`.
3. **An earlier case demanded that a diag frame complete while a stalled
   inhibit sat at the head of the queue.** It cannot: one buffer, FIFO. The
   case was describing something the hardware cannot do, and its guard caught
   it.

And the model itself was wrong twice in the same direction as the defect it
was meant to catch — `ft_run()` capped virtual time instead of advancing it,
and the head-of-queue clock restarted on every call — so case 3 reported a
false `TX_LATE` that looked exactly like the firmware bug. **A model that errs
the same way as the defect will confirm it.**

## Replaying a real capture

Spec 5.2 item 10 (user, 2026-10-03): **emulation replays recorded traffic for its
stimulus, not for bus load.** A replay gives real command timing and jitter, real
arrival ordering, and the arm and key transitions the truck actually produced. It
gives *no* bus load: `controller_advance()` completes our frames from our own queue
head plus `air_time_for(id)`, and a delivered frame enters that calculation nowhere.
A load-dependent criterion needs the bench.

`replay_scn(name, &result, window_us, on_window)` reads a scenario and delivers it at
the recorded timestamps. It looks in this harness's `scenarios/` first and falls back
to `../gen_inhibit_host/scenarios/`, so the eight host replays are reusable here
without being copied. Neither directory is in git.

**Building the long-arm stimulus** (cases 33 and 53). `make` builds
`scenarios/replay-longarm-300s-all.scn` before `shim_test`, through
`build_longarm.py`, from a capture in the project folder:
`projects/vtrux/notes/artifacts/gen-inhibit/runs/scottsvalley_armable_300s.log`,
every id, channel 0, the first 300 s. It is never committed: the capture is not
published, so nothing derived from it is either, and `scenarios/` is in
`.gitignore`. **23,241,533 bytes with LF line endings**, and 706,283 frames
(gen-inhibit tester's measurement of their own regeneration, 2026-10-09; the
implementor's madhouse build of `38fd103` came out the same size. The "~12 MB"
this said until then was wrong by a factor of two and so could not have been used
to notice a truncated rebuild).

- **Where the project folder comes from:** `REVERSE_IT_DIR`, the absolute path of
  the reverse-it folder on this machine (methodology, 2026-10-20). There is no
  default; unset stops the build with a message naming the variable, and
  `shim_test` is not run. `build_longarm.py` passes the same folder to
  `from_capture.py` as `--project-dir`, so the capture it found is the one converted.
  Under WSL, pass a Windows value through with `WSLENV=REVERSE_IT_DIR/p`.
- **Where the `canre` parser comes from:** not the project folder, since the canre-pin
  step (2026-10-26). `from_capture.py` takes the public repo's `canre` at the commit
  `../../tools/bench/pins.json` pins, installed by
  `../../tools/bench/canre_pin.py install` (once per worktree, into
  `scratch/canre/<commit>/`), and refuses any other. Since 2026-12-04 `gi_host_run.sh`
  installs it on this side and ships the folder to its copy's `canre/<commit>/`, and
  `--shim` checks it there, with `CANRE_DIR` naming it, before the build. The copy
  was `~/gi_host` until 2026-12-17; it is now the run's own folder under the
  worktree's `scratch/gen-inhibit-host/`, removed at the run's end.
- **When it rebuilds:** when the file is missing, or older than the capture,
  `../gen_inhibit_host/from_capture.py` or `build_longarm.py`, so a changed
  converter cannot leave a stale file passing; and when the `canre` entry of
  `pins.json` differs from the one it was built with, which each build records beside
  it in `scenarios/replay-longarm-300s-all.scn.canre`, so a pin move cannot leave a
  file parsed by the old `canre` passing (reviewer, 2026-10-26). A missing or
  unreadable record rebuilds too. Only that entry counts, not `pins.json`'s mtime,
  which its other entries also change. Otherwise the step is a no-op. It writes to a
  temporary name and renames it when complete, so an interrupted build does not leave
  a truncated file that looks current. `test_build_longarm.py` is the implementor's
  self-test of this rule (`python3 -B test_build_longarm.py`), on stand-ins in
  `scratch/build-longarm-test/<case>/`, each removed when its case ends (AGENTS.md
  "Removing scratch"); not evidence.
- **Which Python:** `python3`, or `make PYTHON=<interpreter>`. The suite builds
  with gcc on Linux or WSL; on Windows a bare `python3` opens the Microsoft Store,
  and the project's `python-executables-reference.md` is the per-machine table.

`stimulus.fnv` is what keeps a rebuilt file honest: each replay case checks the
stimulus it ran on against the committed checksum (spec 12.4), so a rebuild that
differs fails the case rather than quietly measuring something else.

Until 2026-10-20 this was a manual `from_capture.py` line run before the suite. A
clean checkout without it failed cases 33 and 53 on a missing file, and the
project folder came from `--repo` or `$GEN_INHIBIT_REPO`, which defaulted to a
sync-client path that does not exist on every machine.

**Pass `--all-ids`** — case 33 replays the whole capture. Do not generate it into the
host harness's `scenarios/`: `run_tests.py` enumerates everything there, and
`host_runner` exits 2 on the length of the resulting per-ID comment line.

**The pin.** `stimulus.fnv` records two FNV-1a 64 checksums per scenario — the
stimulus lines and the comment lines — because a replay-driven case has no golden to
hang a checksum on (spec 12.4, widened 2026-10-03). A stimulus mismatch **fails** the
case; a comment-only change is a **notice**. `./shim_test --pin-stimulus` writes the
file; run it only after checking the scenario is the one you mean.

**The recipe above is known to reproduce the pin.** The 2026-10-09 regeneration
came back with both of `stimulus.fnv`'s recorded checksums for this scenario --
`0ec984c308821e55` for the stimulus lines and `d2bf76277d4595d4` for the
comments (gen-inhibit tester; the two hashes are the ones in the file, checked
here). So a rebuilt fixture that *fails* the pin is a changed recipe, a changed
capture or a truncated write, not drift in the generator.

**Every case declares its transmit timing** (spec 12.4), printed as a `timing:` line:
default air time, per-ID overrides, stalls armed. It is a *high-water* record over the
whole case, not the state at the end, so a case that sets an override and clears it
still reports having used it — case 31 does exactly that.

### Replaying the full capture: what it took, and the one thing still short

**The full capture replays.** All 706,283 frames, every ID, over 299 s, with the
recorded timing reproduced to **63 us** and no excursion over a millisecond. Mock loss
is **zero**: `ctr_ok` 29,991, `ctr_bad` 0. `tx_ok` 29,977 of the capture's 29,992
commands.

**The drain condition is the whole trick, and three of my diagnoses were wrong before
it.** The worker consumes **one frame per turn**, and the capture delivers 706,283
frames at 242,977 distinct timestamps — bursts of up to 12. One turn per timestamp
therefore lost all but the first frame of each burst, which is why the core first saw
242,974 frames: one per timestamp, to within three.

But draining to **empty** is just as wrong, and worse to diagnose. `fake_twai`'s blocked
receive advances `g_now` to *its own* deadline "if nothing else does", and the worker's
is `GEN_INHIBIT_RX_TIMEOUT_MS` = 200 ms. So emptying the queue let the worker re-enter a
blocking receive, the clock jumped 200 ms, the next ~470 frames of capture had targets
already in the past and arrived as one clump of ~20 commands inside 50 us, and the device
tripped 7 on four phantom skips. The `rx_gap` histogram said it plainly: 28,495 gaps
under 50 us against 1,496 over 12.8 ms, with a perfectly correct mean of 10,003 us, and
1,496 x 200 ms = 299 s.

So the reader leaves **one frame pending**. The worker never re-enters a blocking
receive, and at 2354 frames/s that is the more faithful model anyway — the device's
receive queue is essentially never empty.

**A figure this file previously stated, and it was wrong.** It said the mock worker
"costs ~1235 us per frame", and concluded the clock model could not sustain truck rate.
That number was 300 s divided by the frames that survived — a *consequence* of the loss
read as its cause. Measured properly, by summing the turns rather than reading a maximum
as an average: **3.5 us per turn**, 1.62 s across 463,307 turns of a 300 s replay. The
clock is cheap. A spec requirement to rebuild it was raised and then withdrawn on this
correction; the wrong figure is kept here so nobody re-derives it.

**The verified-on-time criterion holds, and it took a fix to the mock rather than to
the firmware.** (It is the spec's **third** acceptance criterion for the emulation half,
not the fifth — the order is every ID, mock loss 0, verified-on-time, every case
passes, the mutation rounds still catch. An earlier revision of this section and the
commit that landed it both called it the fifth; names are used here instead of numbers
for that reason.) `ontime` is credited only when the receive queue is empty at the
completion. The drain used to leave one frame pending deliberately — the only way to
stop the 200 ms clock jump — so `rx_backlog >= 1` at most completions *by
construction*, and the verified-on-time proportion sat at **7,011 of 29,977** against
the bench's **8,976 of 8,983**. A blocked receive now advances virtual time no further
than the turn the test granted it (`g_turn_grant`, now in `shim_harness.c`), so the drain
empties the queue and the proportion is **29,977 of 29,977**.

**That 100 % is constructed the opposite way, and is not a better result than the
bench's 99.92 %.** The drain empties the queue before each completion is judged, so
`rx_backlog` is now 0 by construction and this case **cannot produce an unverified
completion at all**. The bench produces 7, and the device's unverified accounting — the
count and the largest backlog behind one — therefore has **no cover in case 33 any
more**, where the old construction gave it 22,966 samples. One question replaced
another. **Case 34 builds the non-empty-backlog condition instead**, and catches a
backlog forced to zero at `gs_tick`'s call site or forced to one at both.

**Those counters are status-page telemetry and no trip depends on them.** `rx_backlog`'s
only effect is the `ontime` / `ontime_unverified` / `unverified_max_backlog` split in
`note_left_controller`; trip 7 reads skips, `TX_FAILED` and refusal. An earlier revision
of this section said trip 7 read the unverified counts, and that was wrong — the lost
cover matters for telemetry, not for any latch.

**What the fix cost elsewhere, measured:** the replay now takes one worker turn per
frame rather than per timestamp — 706,284 turns against 463,307, 2.46 s of virtual time
against 1.62 s, the per-turn cost unchanged at 3.5 us — and the worst lateness moved
from 63 us to **72 us**, still with **0 excursions over 1 ms**. Every other figure is
unchanged: 706,283 frames, `tx_ok` 29,977, `ctr_ok` 29,991, `ctr_bad` 0, diag 1,210.
All 33 cases pass, and no timing assertion in the suite moved — checked by landing the
mock fix alone first, with the drain untouched, which reproduced every case 33 figure
byte for byte.

**Stretching the timeline does not help** and is worth knowing before anyone tries it:
at 2x, 4x and 8x, `tx_ok` collapses to 558, 25 and 7. The interlock freshness windows
are in *absolute* time, so a slowed stimulus makes every signal stale and the device
latches off. The gates cannot be slowed down.

## What E1 does NOT cover

- **`main.c`'s SLCAN dispatch.** A3 disables the command parser on three
  channels, and that code lives in `can_tx_task`, which this build does not
  compile. Nothing here would notice if it came back. Bench or code review only.
- **Races.** One runnable thread at a time by design; a race between the worker
  and an HTTP handler is out of reach.
- **Real timing.** Virtual clock. The trail measurement is the bench's job.

`main/gen_inhibit.c` and the shared CAN port (`vtrux/can_port`'s `can_port.c`
and `can_stock.c`, which replaced `main/can.c` at port step 1b, and
`vtrux/twai_port`) ARE compiled as shipped, which is the point of `fake_can.c`
being platform stubs rather than a reimplementation.

## The negative control

`mutate.py` is the standing one, adopted from the reviewing session. It applies
its mutations one at a time to a scratch copy and reports `rc`. `BASE` is the
project folder, `gen-inhibit/`, of a git worktree, which holds
`firmware/main/` and `test/`:

```sh
BASE=<worktree>/gen-inhibit python3.13 -B mutate.py          # all of them
BASE=<worktree>/gen-inhibit python3.13 -B mutate.py E1 P     # E1, and every P
```

Each run has its own scratch folder, so parts can run side by side.

`BASE` has no default, and the run refuses without it. To mutate a commit
other than the one checked out, make a detached worktree of it beside this
one, such as `../gen-inhibit-implementor-mutants`. Remove it when the run is
done. It cannot be under `scratch/`: the `diag_schemas/` export looks for the
pinned `shared-<tag>/` checkouts beside `BASE`'s worktree.
Until 2026-12-18 `BASE` defaulted to `~/gi_review`, in
the home folder (AGENTS.md "Files and folders", user, 2026-12-17).

Every mutation must come back `rc=1` except the expected survivors, K21, V08,
V09, L2 and Q05, each with its reason at its entry in `mutate.py`. M7 survived until
2026-11-01 and is caught by case 61 since. N3 survived until 2026-12-29 and is
caught by case 115 since. A mutation whose anchor does not
match is listed and the run exits 3.

**Retired at port step 1b** (2026-11-01; `mutate.py`'s RETIRED note has the
detail). M1 (632af32's alert-based completion) and N2 (`behind` forced false)
mutated code the gi_sched switchover removed. M3 mutated `main/can.c`'s spec
3.2 refusal, which is now in `vtrux/can_port`'s `can_stock.c`, outside the copy
`mutate.py` makes. CAN-side mutants belong in can_port's and twai_port's unit
mutants (reviewer, 2026-10-31). M7, N1, N3, N7 and V08 were re-anchored on the
1b code, and N3 and N7 were renamed for what they now mutate.

**T1 and T2** (2026-11-23, spec 7 trip 7): the worker never holds the credit
when the VCM's next `0x051` was already waiting at its receive, and never reads
whether one was. Case 62 catches both: N and N+1 are both waiting when the
worker takes N, its answer completes before N+1 is dequeued, and the device
must book a late skip. **V10** was re-anchored on the probe's `GI_PUT_CAP`,
since stage (b) batch 2 packs it through the DBC table (spec 10); still caught.

**Cases 63-68** (2026-11-23) test spec 7 trip 7's decision with frames
waiting. In each, our frame completes while the worker is parked in an empty
receive. A filler frame then lets the worker see the completion with whatever
is queued behind it:
- 63: the next command is among the counted frames, so it is a late skip.
- 64: no command among them, so it is on time, with frames waiting. A command
  delivered after the count does not make it late (the dequeue limit).
- 65: nothing counted, so it is on time at once.
- 66: the command arrives between the completion read and the count
  (`ft_deliver_at_count()`). It is counted, so it is a late skip.
- 67 and 68: RESPOND's probe on the same path (spec 11). A probe found late is
  in neither on-time count, is still sent, and is never a skip.

Case 33's replay also asserts no skips (spec 5.2's criterion, 2026-11-23).

**T3 to T6** (2026-11-23, spec 7 trip 7's decision with frames waiting, and
spec 11's probe on the same path), on `gi_sched.c` and the worker:
- T3 reads the count before the completion read (the count order). Case 66
  catches it.
- T4 waits for one frame more than counted (the dequeue limit). Case 64.
- T5 keys the wait on the inhibit class, not the timed class. Case 67.
- T6 never reports a dequeue to the scheduler. Cases 62-64.

**Cases 69 and 70, L1 and L2** (2026-11-28; spec 5.2 item 5, reviewer ruling
2026-11-27: a release or trip withdraws the answer on the latch's own pass).
The answer is held AWAITING in the controller, and each case feeds one frame
and runs the worker until it next blocks: one pass, with the latch in it. The
withdrawal's first abort-if-awaiting read must come on that pass and issue the
abort.
- 69: trip 6, latched in `gi_tick()`. On `3d6e36cf` the falling edge was seen
  only at the end of `sched_advance()`, before `gi_tick()`, so the read waited
  for the next pass and three checks fail there. L1 removes the check after
  `gi_tick()`'s `dispatch_emits()`; case 69 catches it.
- 70: M mode, latched in `gi_on_frame()`. It passes on `3d6e36cf` too: the loop
  top's `sched_advance()` withdraws a few microseconds later, with nothing
  blocking in between. So L2, which removes the check after `gi_on_frame()`'s
  `dispatch_emits()`, survives as an equivalent mutant.

The read times come from `abort_reads.c`, which wraps
`twai_port_abort_if_awaiting()` (`ft_abort_reads()`, `ft_abort_read_at()`,
`ft_abort_read_state()`). `ft_ll_aborts()` counts only the reads that issued
the command. Like `deliver_at_count.c`, only this folder's Makefile links it.

**The host suites score in every copy since 2026-11-23.** Each copy is made in
`scratch/`, with no pinned checkout beside it, so the host build failed in
every copy, rc 2. Every mutant the shim suite missed was then reported as
caught, the four expected survivors among them (the full run on `30cc9236`).
`mutate.py` now finds `WICANDIR` once from `BASE` and hands it to every make.
It puts the pinned `shared/diag` in each copy's `shared/diag`, the folder
`diag_host.py` takes first. A copy has no git either, so the goldens' diag
decoder (`tools/bench/gi_diag.py`) refused every scenario. The first run with
the fix above stopped on a red baseline for this reason (`b50950fd`). So
`mutate.py` also writes `gi_diag.py`'s `diag_schemas/` export at each copy's
root, from `BASE`'s git, as `gi_host_run.sh` does. `BASE` must therefore be
a worktree. The baseline is an unmutated copy, scored exactly as
a mutant is: the shim suite and the three host suites. The host suite's
`run_tests.py` needs the replay scenarios in `BASE` (its README, "Running it").

**Read `rc`, not the text.** The original scraped lines containing `FAIL`,
which also matches the harness's own `twai_receive failed: ESP_FAIL` logging —
so a surviving mutation was reported as caught.

### A sixth round found the layer every suite was watching the wrong side of

V01-V07, against `accdb18`. **Five of seven survived** — and not because the
suites were weak about the rules, but because all four of them watch the same
thing: the **core's emit list**. Every one of these mutations lives in the four
lines of `dispatch_emits()` that copy a `gi_frame_t` into a `twai_message_t`,
which is *downstream* of that list. The core decided correctly in all five
cases. The copy then got it wrong, and nothing anywhere looked.

- **V04** (`tx.extd = 1`) is the worst defect this component has had on paper.
  The inhibit goes out as a 29-bit identifier; the GENE inverter filters on the
  11-bit `0x051` and never sees it. The VCM's torque command stands — while
  `tx_ok` counts up, the completion logic reports success, and every diag page
  says the inhibit is healthy. **Silently ineffective, with the instrumentation
  agreeing.**
- **V05** (`tx.self = 1`) makes the controller deliver our own frame back to
  us. The worker reads its own `0x051`, cannot distinguish it from the VCM's,
  and answers it with counter + 1 — which is received, and answered. A
  self-sustaining transmit loop on a live powertrain bus.
- **V02** (DLC 8 not 6), **V03** (`memcpy` 6 bytes of 8) and **V06** (the probe
  ignores `offset_us`) are quieter. V06 is the one worth noting anyway: the
  offset was configured, range-checked by case 12, and reported in the diag
  JSON — and simply not obeyed. A value can be validated everywhere and used
  nowhere.

**The fix was one invariant, not five cases.** `fake_twai.c` then checked, and
`shim_harness.c` now checks, every
frame handed to `twai_transmit()`: standard data frame, not extended, not
self-receiving, not single-shot, DLC 6 for `0x051` and 8 for the diag and probe
IDs, `B0` at `0x08`, torque bytes `00 80`, and the ID in the set the scenario
declared with `ft_allow_ids()`. It is a property of the *fake*, in the shape of
`ft_set_step_hook()` one layer lower, so it covers the paths no case walks.

**Where the invariant is checked turned out to matter as much as what it
checks.** The first version ran the whole thing before `twai_transmit()`'s
early returns and immediately reported OBSERVE as broken. It is not:
`gen_inhibit.c:495` says outright that the section 10 diag pages are handed to
`twai_transmit()` in OBSERVE and that the listen-only controller refuses them,
"the documented cost of a genuinely passive tap". So the check is split — the
frame *flags and payload* are judged on what the firmware **built**, because a
frame constructed with `extd` set is wrong whether or not the driver took it;
the *ID rules* are judged on what the controller **accepted**, because a
refused call never reaches the bus.

**And that split exposed a model-fidelity gap of exactly the recorded kind.**
The fake enqueued whatever it was handed, ignoring the installed mode. Case 11
("OBSERVE queues nothing") had been passing because the driver happened not to
be running at the instant the diag page was built — an accident of timing, not
the mechanism the firmware depends on. It would have gone on passing if that
mechanism were removed. `twai_transmit()` now returns `ESP_ERR_NOT_SUPPORTED`
in listen-only, as ESP-IDF documents, so OBSERVE's silence rests on the real
reason.

**V05 also gets a behavioural check, not only a flag check.** The fake now
*honours* `self`: a frame queued with it set is delivered back to the receive
path, which needed the single receive slot to become a real queue — a 1-deep
slot would have dropped the self-frame and swallowed the very evidence it
exists to produce. `teardown()` then asserts that no more inhibit frames went
out than commands came in, counting only frames the **test** delivered, so the
loop cannot raise its own ceiling. That catches the runaway whatever set the
bit.

**Where it ended up** (before port step 1b). 32 mutations, 28 caught, 4
survivors — and all four survivors were **equivalent mutants with the reason
written down**, not gaps:

| Survivor | Why it cannot be killed |
|---|---|
| `K21` | `disable_monitor()` returns early once a release has latched, so the branch K21 edits cannot run. Spec 6.2's "unconditional on SoC recovering" is enforced one level above it. |
| `M7` | Completion is decided by `msgs_to_tx == 0`, which no leftover alert affects; and `poll_tx_completion()` runs immediately before `dispatch_emits()` in both worker paths, leaving no window for a stale `TX_FAILED`. At `ss = 0` the bit is never set on the device anyway. (Pre-1b reasoning, no longer true. On 1b the model has a window: a failed diag page's held transmit failure is taken at the next inhibit's completion, and case 61, added 2026-11-01, catches M7 there.) |
| `V08`, `V09` | Each edits an outer guard standing in front of an inner one — `gi_on_tx_result()` returns early for `GI_TX_DIAG` on its own (in `gi_intercept.c`, `gi_ic_tx_result()`), and the worker never calls `gi_tick()` while no module wants the bus (its `gi_bus_wanted()` branch in `gen_inhibit.c`). While a module is armed, the diag pages go out anyway, because each module has some (engine-monitor SPEC M8.3). |

The four `W` mutations were added with the 2026-09-25 rulings and all four are
caught: `0x617`'s window back on `fresh_us`, the evidence test left on the old
window while staleness moved to the new one, the GENE ordering reverted, and the
SoC debounce at 4. A ruling that lands without a mutation showing something
would notice it going away is a ruling nobody is checking.

All four are kept in the set as **tripwires on the structure that makes them
harmless**. The day an inner guard moves, its outer one stops being redundant
and the mutation starts failing — which is precisely when someone needs to
know.

**One real gap is visible inside V09 and should not hide behind the
equivalence.** `gi_tick()`'s guard is unreachable from the driver, but the
host harness calls the pure core directly and *could* reach it. No scenario
there ticks with every module off, so nothing tests what the core does when
asked to. That is a host-suite gap, small but real.

**Two of the new checks fired on their first run, and both times the check was
wrong rather than the firmware** — worth recording, because a new invariant's
first failures are the ones most likely to be believed:

- The schema-version check was applied to the whole diag family. Only the
  STATUS page carries the version in byte 0; STATUS2's byte 0 is the abort
  reason code.
- Case 16 ran 360 ms and caught exactly one status page — emitted *before* the
  interlocks established a SoC at 65 ms. It reported `soc_x100 = 0` against the
  JSON's 5000, which reads exactly like the truncation defect the case exists to
  catch. The case was simply too short to observe what it compares.

### A second round found five more, after all seven were being caught

N1-N7, against `bea8d51`. **N2, N3, N4, N5 and N6 survived.** That is the
pattern worth internalising: every round of "all mutations caught" has been
followed by a round that found more. **A green mutation run means "nothing in
THIS set survives", never "the suite is adequate."**

- **N5** was the one to fix first: the spec 8 quiesce handshake -- the
  use-after-free guard -- could be deleted freely. Closing it needed a
  **model-fidelity fix, not a new case**: the fake's `twai_receive()` returned
  as soon as it got the CPU back, so the worker left the driver on any test
  step. On the device it stays blocked until a frame arrives or the timeout
  expires, and nothing a lower-priority task does shortens that. With the
  eager model, `can_disable()`'s own short delay let the worker slip out and
  park, so the teardown never saw anyone inside. Same class as the
  task-handle finding: **a mock that is more forgiving than the hardware hides
  exactly the bugs the hardware would punish.**
- **N4** (OBSERVE not listen-only) and **N3** (an alerts-config failure ignored
  at arm) needed the fake to record the install mode and to be able to fail
  `twai_reconfigure_alerts()`.
- **N2** (`behind` forced false) killed spec 5's `tx_queued_behind` reading
  silently — a zero there reads as "hazard absent", which is the worst way for
  a measurement to fail.
- **N6** was simply untested: the 4000 us offset limit, listed in spec 12.4.

### And once, all fourteen were "caught" while the baseline was red

Fixing N5's fidelity broke case 4's timing, so the baseline failed two
assertions — and every mutant then failed the same two. `mutate.py` now refuses
to run on a red baseline. **A mutation score computed against a failing
baseline is meaningless and looks perfect.**

Case 4 was consequently rebuilt to be **timing-independent**: the inhibit is
stalled so it can never complete, and only the diag's air time matters. Four
earlier versions each depended on three durations lining up, and each broke.

### Four of the seven survived the first version of this suite

Including **M1, the exact bug E1 was written for**. Each reason is worth
keeping, because every one produced a green run:

1. **Case 5 tested the fake.** `fake_can.c` had its own copy of the spec 3.2
   refusal, so deleting the real one in `main/can.c` changed nothing. Fixed by
   compiling `main/can.c` as shipped.
2. **Case 6 drove only one of the two self-off paths.** The quiesce reason could
   be deleted freely. Fixed by case 10.
3. **Nothing asserted the diag deferral at all.** Fixed by case 9.
4. **Case 4 never actually created the ordering it describes.** It set an air
   time and hoped a diag page was in the buffer. Making it deterministic took
   three further attempts, each of which *looked* like a firmware defect:
   - one air time for everything, so the diag and the inhibit could not be
     separated — either both completed or neither;
   - a diag fast enough (1 ms) that it completed before the `0x051` arrived, so
     the per-iteration poll consumed its alert while nothing was outstanding;
   - a detection loop that fed five interlock signals per pass, letting up to
     100 ms elapse between the diag being queued and the `0x051` — longer than
     the diag's own air time.

The invariant is checked as a **step hook** for the same reason: the early
credit opens a window that closes again, and an end-of-case assertion sees
nothing wrong.

### Round 14: six cases for the switchover, and two of them could not fail

Cases 21-26, added 2026-09-27 for the mutants that survived the reviewing
session's round 13 against the scheduler switchover. Every one is a form of
section 7 trip 7 that the switchover left unpinned: three skips inside a second
trip and one does not (I2), the controller reporting a failed transmit trips at
once (I3, I8), a refused inhibit trips and is not retried afterwards (I7, and
defect D7), a withdrawn skip is reported as withdrawn (I9), and the HAL issues no
abort command while the buffer is transmitting (I6). Case 26 is defect D10 and is
not anyone's mutant.

**Mutation I9 could not have been caught by any test, because the output it
corrupts did not exist.** It reports every skip under the maybe-late kind. The
kind reached the core, the core put it in a `GI_EV_SKIP` event -- and
`report_events()` had no case for that event, so the `default: break;` swallowed
it with no `-Wswitch` warning. Nothing on the device could tell a withdrawn
inhibit from one that may have gone out late, or either from nothing happening.
Fixing that (defect D9) came first; the case came second. **When a mutation
survives, ask whether anything reads the value before writing a test that claims
to.**

**Case 23's D7 half was written twice before it could fail.** D7 is the defect
where a refused inhibit stays in the scheduler's queue, the core latches off on
the refusal, and the retry puts an inhibit frame on the wire after the trip.

* v1 compared `ft_wire_count_id(0x051)` across a 120 ms window. The scheduler
  retries on the very next received frame, so the retry was already inside the
  "before" sample.
* v2 moved that into a step hook armed on first seeing `abort_latched`. The trip
  and the retry fall inside a single worker iteration, so the hook's baseline
  again contained the frame it was watching for.

Both passed with D7 put back. What settled it was running both builds and
printing the counters:

| | correct | D7 removed |
|---|---|---|
| inhibit `queued` | 12 | 12 |
| inhibit `sent` | 11 | 12 |
| `0x051` on the wire | 11 | 12 |
| `skipped_withdrawn` | 1 | 0 |

(Since 2026-10-16 the withdrawn frame is a **stand-down**, not a skip -- spec 5.2
item 5 -- so the case now reads `withdrawn` and `standdown` where this table has
`skipped_withdrawn`. The D7 question is the same: withdrawn, or left queued for a
retry.)

So the case asserts what happened to the frame rather than when it went out --
from two independent places, the fake's wire log and the scheduler's own
counters. Neither needs to resolve the instant of the trip, which is the part the
harness cannot do.

**`stats()` was reading a truncated page.** Its buffer was 1600 bytes and the
page is 1761, so every `json_u32()` of a key in the scheduler block returned
`0xFFFFFFFF` for "absent" -- which satisfies every `>=` assertion written against
it. `json_need()` now fails on absence, and the window is 4096. The same
arithmetic on the device side is defect D10, which case 26 pins.

**`ft_refuse_id()` exists for the reason `ft_stall_id()` does.**
`ft_refuse_next()` marks whichever frame is queued next, and `gi_tick()` may emit
a telemetry page first, so a case meaning "the inhibit was refused" has to say
so or it passes and fails by timing.

### Round 15: D8, and a case that asserted everything except the defect

Case 27 pins that `gen_inhibit.c` calls `gs_rearm()` and not `gs_init()` at a
mode change. The reviewing session's round 13 left that swap as its only
survivor: it passed every suite, here and in `gen_inhibit_sched`.

**The first version of case 27 survived it too, and the reason is worth keeping.**
It asserted that frames still went out, that nothing was refused, that no frame
was dropped, and that there were no wire violations. Every one of those stays
true through the defect, because **`fake_twai` models the driver's real FIFO
(depth 16), not a single slot** -- so a frame handed over while the controller
still holds one is simply *accepted*, and queues behind it. That is precisely
the device's behaviour, and precisely the priority inversion item 3 forbids, and
nothing in the fake was counting it.

`ft_max_inflight()` now does: the high-water mark of **our** frames in the driver
at once. Item 3 says at most one, so the assertion is `<= 1` and the mutation
takes it to 2. Foreign frames are excluded, because `ft_foreign_transmit()`
models another task's `can_send()`, which spec 3.2 refuses while armed, and
counting them would conflate "the scheduler double-submitted" with "another task transmitted" --
which case 5 already covers.

The case is also **driven to its precondition rather than timed into it**: it
feeds in 10 ms steps until `ft_sent_count_id() > ft_wire_count_id()` for a diag
page, which is exactly "a page is in the driver, not yet on the wire", and only
then changes mode. A fixed `keep_alive()` would have made it pass or fail on
scheduling luck.

**`gi_state_t.skips` is gone** (user, 2026-09-27: "leave in only 'skipped'").
The scheduler's `skipped`, with its per-kind split, is the reported number. The
core's own tally reached no JSON at all. All 77 goldens lost the ` skips=N` token
from their FINAL line and were re-blessed; the re-bless was verified mechanically
-- stripping that token from the old goldens reproduces the new ones **exactly**,
all 77, so nothing else changed. The skip count stays pinned in the goldens by
the `GI_EV_SKIP` event lines, one per skip.

### 2026-10-16: stand-downs, trip 8, and a receive queue with no driver

Cases 49-52, for the reviewer's pre-port batch.

* **Cases 49 and 50, a stand-down with an answer pending** (spec 12.4 row of that
  name). An M-mode release locked to a `0x051`, with the answer in the controller
  (49, `ft_stall_id`) or queued behind a diag page on the wire (50, 30 ms page air
  time, the command fed only once a page is found in flight). Each requires one
  `standdown`, skips unchanged, the identity `withdrawn + dropped == skipped +
  standdown`, at least 4 diag pages in the next 1.2 s, and the answer never on the
  wire. Against `c65c45e` product code, case 49 shows the bench B20 silence (0
  pages) and case 50 a skip where there should be none; both lack `standdown`.
  **The frame after the release is not a `0x051`.** A `0x051` there also runs
  its deadline mid-withdrawal, which on `c65c45e` booked a phantom skip that
  ended the core's wait and hid the silence.
* **Case 51, a short `0x051`** (spec 7 trip 8): aborts, and `tx_fail` does not
  move. It moved by 1 on `c65c45e`.
* **Case 52, the receive model above**: frames delivered after a mode 0 are
  dropped and counted, and a drain bounded at 100 turns takes none. It tests the
  fake, not the firmware, so it passes on `c65c45e` too.
* **Case 23 changed** with the spec: see the note under its table.

### 2026-10-16: the worker makes every mode change

Spec 3 as changed 2026-10-16: `gen_inhibit_set_mode()` posts the change and the
worker applies it at the top of its loop, so the test thread -- which plays
httpd -- now WAITS in it while the worker runs. Two model changes follow:

* `vTaskDelay()` on the test thread before the worker exists only passes time;
  yielding would wait for a thread that does not exist.
* `ft_hold_worker()` lets time pass without giving the worker a turn, so a case
  can make the worker miss the 1 s bound. `ft_installs_off_worker()` counts
  driver installs from any thread but the worker.

And the cases:

* **Case 39** posts its arm before starting the worker and awaits it after
  (`gen_inhibit_post_mode()` / `gen_inhibit_await_mode()`, the two halves of the
  setter). That is still the boot ordering it reproduces.
* **Case 53** replays the 300 s capture and posts a mode change every 10 s
  (PASSIVE, INHIBIT, OBSERVE, RESPOND in a cycle) without pausing the traffic.
  Every change must come back `ESP_OK`, every status reading must balance (case
  28's hook), the stand-down identity must hold at each window with nothing
  held, every INHIBIT arm must transmit, and no install may come from outside the
  worker. It cannot show a race; nothing here can.
* **Case 54** puts the 1 s deadline and the worker's take in each order: never
  taken (refused, and never applied afterwards), taken at 950 ms (applied), and
  taken at 999 ms but still applying at the second, because OBSERVE tears the
  driver down and `can_block()` yields (the poster waits; applied). Then with
  the slot held by another poster, since the 1 s runs from the setter's call
  and covers its wait for the slot: held all second (refused with
  `ESP_ERR_NOT_FINISHED` at 1 s, and the worker applies neither request, the
  other one being past its deadline too), and freed at 900 ms (posted then,
  withdrawn at the same 1 s with `ESP_ERR_TIMEOUT`, never applied).

**Why `apply_mode()` drives the scheduler first.** With the change applied at the
top of the loop, before the periodic tick, a frame that had completed since the
last pass was still `held`, so the re-arm carried it in and the new arm timed it
as on time with no `tx_ok` behind it. Case 33 read ontime 29978 against tx_ok
29977 that way, the extra frame being case 32's last. `apply_mode()` now collects
the old arm's completions before it touches anything.

### 2026-10-16: the worker state machine (spec 8.1)

The worker is IDLE, ARMED or UPDATING, and every pending request is taken at
one update point per pass. The status page now carries `worker` and
`bus_violations`. Model changes:

* `ft_as_task(3)` makes the test thread a task other than the default (2). Spec
  8.1 tells the OTA handler's own teardown from anybody else's by the task.
* `ft_autostart_worker()` starts the worker inside `xTaskCreate()`, for the
  auto-arm build, where `gen_inhibit_init()` waits for its own arm.
* `ft_installed_brp()` records the bitrate an install was handed.
* `gen_inhibit_init()` takes the boot configuration; `setup()` passes can.c's
  defaults (500K, normal), which is what every case ran with before.

And the cases:

* **Case 6** also checks row 7: after the receive-error self-off the worker is
  idle and the bus is given back.
* **Case 55** is row 9, the backstop: a `can_disable()` from the test thread with
  the worker held off the CPU must not move the mode until the worker runs, and
  leaves it idle with one violation. Part B does it against a blocked receive,
  with no traffic.
* **Case 56** is the OTA rows, each from its own state: refused while armed with
  nothing touched (8), handed over from idle (4), the handler's own teardown
  counted as nothing and another caller's as one (13), a mode request refused
  (12), and a failed upload back to idle with a later arm working (11).
* **Case 57** is the mode rows from their own states (1, 2, 3, 5 and its
  refusal, 6) and row 13 from idle: a teardown of a bus that was down counts
  nothing, one that was up counts one and forces nothing.
* **Case 58** is the exit action: an answer held in the controller is given up
  as a stand-down when the worker leaves ARMED by row 6, 5 or 9.
* **Case 59** is spec 10's `0x7F3` build id, the host half of the 12.4 row
  "0x7F3 carries the build id" (port step 0c): the first `0x7F3` on the wire
  in PASSIVE is `ff f0 0f 00 07 00 08 00`, held as a literal. The mock's
  image hash starts `00 0f f0 ff`, so the build id is `0x000FF0FF`, hash
  byte 0 most significant as the interposer's `0x7F7`, sent little-endian;
  then `diag_fw_ver16` 7 and schema 8.
* **`shim_test_autoarm`**: `gen_inhibit_init(CAN_250K, listen-only)` with the
  auto-arm compiled in must install at 250K and listen-only, not can.c's
  defaults. **It has no wall-clock budget**: its `main()` does not go through
  `case_begin()`, so the watchdog below never arms. Whoever gates it wraps it
  in an outer timeout.

### 2026-12-08: the gate review fixes

The gen-inhibit reviewer's batch of 2026-12-08 (spec at `gen-inhibit/main`
`24a81a0a`, then `2e113ec7`). Model changes:

* `gen_inhibit_init()` takes no bus settings (spec 3.2, Q39): it stores 500K
  and normal mode itself. `setup()` calls it with nothing, then
  `gen_inhibit_radio_started()`, as `main.c` does after `wican_start()`
  (spec 7 condition 10, Q43). `setup_before_radio()` leaves that call out.
* `mock/esp_ota_ops.h` and `ft_set_image_state()`: the running image's state
  for condition 10, VALID unless a case stages another, kept across cases
  like the reset reason.
* **The 1.5 s BMS wake guard** (spec 6.2, Q41): the core receives nothing in
  mode 0, so to it the first `0x411` after every arm from mode 0 is the BMS
  waking, and nothing goes live for 1.5 s. `go_live()` now feeds until the
  device reads live (at least 12 rounds, at most 3 s). `past_wake_guard()`
  feeds every interlock but `0x051` for 1.6 s right after an arm, so a case's
  own stimulus starts past the guard, not live. Cases 7, 39, 40, 41 and 44
  call it; case 38's last loop and case 56's last `keep_alive()` are longer.
* **`teardown()` turns the worker until port 0 is down.** The release now
  waits up to 1 ms for a frame on the wire (8.1 rows 6 and 7, F5), and each
  of its 2 us polls is a turn back to the test, so two `ft_run()` calls were
  not enough when a frame was on the wire (case 9's 600 ms air time), and the
  driver was left up for the next case. It then checks the port is down.
* **Case 7** allows `0x7F9` too: a diag page (spec 10) that the case's old
  0.6 s never reached.

And the cases:

* **Case 71** (spec 7.1, Q39, F2): armed, not live, `0x471` and `0x054`
  heard, then a key-off -> key-on with nothing latched resets `fb_ever` and
  `rpm_ever`; the contactors close with the GENE pair silent, and the device
  goes live without a trip.
* **Case 72** (spec 7 condition 2, F7): counting `0x411` at 20.99 % holds the
  gate with `arm_block` "SoC below 21 %" (16) before the release latches; one
  reading at 21.00 % lets it go live.
* **Case 73** (spec 6.2): held at 20.99 %, never live, and the release
  latches at the fifth counting reading, counted from the first reading
  that sets `soc_since_valid`.
* **Case 74** (spec 6.2, Q41): wrong 15.00 % readings within 1.2 s of the BMS
  wake, with the contactors closed, latch nothing; `arm_block` reads 9 at
  1.3 s; not live before 1.5 s, live by 1.6 s.
* **Case 75** (spec 7 condition 10, Q43): the running image pending verify
  holds the gate with `arm_block` "boot flash writes pending" (17); it goes
  live once the image reads valid.
* **Case 76** (condition 10): before `gen_inhibit_radio_started()` the device
  is not live and `arm_block` reads 17; after it, it goes live.
* **`shim_test_autoarm`** now sets 250K and listen-only through the stock
  setters before `gen_inhibit_init()`, and the boot arm must still install at
  500K in normal mode (spec 3.2, Q39).

### 2026-12-10: trip 6 counts error events

The gen-inhibit reviewer's batch of 2026-12-10 (spec 7 trip 6 and spec 11,
user Q58, Q61, Q62 and Q64; spec at `gen-inhibit/main` `91ae1b96`). On the
device the TWAI interrupt hands each interrupt's events and time to
`gen_inhibit_err_irq()` (`main/gi_err_isr.c`, a wrap of the HAL's event
read). The shim has no HAL, so the harness calls it in its place. Model
changes:

* **A frame delivered to a running controller** (`ft_deliver()`) is a
  receive interrupt at the clock's time. It opens the first-good-frame gate
  that each install closes.
* **Each error `ft_set_bus_errors()` adds is one error event,** as each count
  was one error frame before. Its interrupt is placed more than W after the
  previous one, ahead of the clock if needed. The interrupt times are used
  only for the grouping; the core records each event at the worker pass that
  sees it. The top-up after an install raises the raw count only.
* **`ft_err_irq_at(t)`** is one bus-error interrupt at interrupt time `t`,
  and raises the raw count by 1; with the controller not running it does
  nothing. **`ft_rx_irq_at(t)`** is one receive interrupt.

And the cases, with mutants E1-E7 (`mutate.py`):

* **Case 77:** the core's grouping. `GI_ERR_EVENT_W_US` is 200 us (spec 7,
  user 2026-12-11, Q65). W is measured from an event's first interrupt: 0,
  120, 240 and 360 us are 2 events, and a 2 ms storm 20 us apart is 10. A
  chained window gives 1 for both. W itself is inside the event, W + 1 us is
  not.
* **Case 78:** the core's gate. Errors before the first frame after a start
  are dropped; a new start closes the gate again; one interrupt with a frame
  and an error counts its error (Q66).
* **Case 79:** through `gen_inhibit.c`. Twelve errors before the first frame
  count on `drv.bus_error` and not in `err_n`; after a frame, twelve more read
  as 12 events and a burst. After a re-arm from OFF, errors before the first
  frame are not recorded.
* **Case 80:** 30 interrupts 20 us apart are 3 events in `err_n` and 30 on
  `drv.bus_error`.
* **Case 81:** spec 11's `ctr_bad` (Q62). A counter jump while `0x051` is
  fresh counts; the first `0x051` after 0.7 s without one does not.

### 2026-12-13: any 10 error frames, wherever they fall

Spec 7 trip 6 trips on "any 10 error frames within 10 s of each other,
wherever they fall in time", while the burst's newest frame is at most 10 s
old. Until this date the verdict tested only the newest 10 frames. One more
frame that widened their span past 10 s then hid a qualifying burst still
under 10 s old (the tester's g57 norm-wide on `a4e4d3d4`).

The core now runs the tightness test when it records each frame, on the run
of 10 that ends at that frame. It keeps the newest qualifying frame in
`err_burst_at`. The verdict is the recency test on that time. A scan of the
16-entry ring would not be enough: a burst whose oldest frame has left the
ring is no longer a run in it.

Cases 93 and 94 are armed in INHIBIT and not live. The contactors then close, and
the gate must latch trip 6 with no `0x051` on the wire. At the end, once the
burst's newest frame is over 10 s old, `err_burst` reads false.

* **Case 93:** e1 at t0, e2 to e9 at t0 + 0.51 s, e10 at t0 + 9.51 s, then e11
  at t0 + 10.8 s. The newest 10 span 10.29 s; e1 to e10 still qualify.
* **Case 94:** r1 to r8 at t0, r9 and r10 at t0 + 5.01 s, then 7 more at
  t0 + 10.53 s. r1 has left the ring, and no run of 10 in it qualifies.
* **Case 95:** 10 frames at t0, then 0.3 s of key off, then key on with the
  contactors closed. The device goes live with no trip 6: the key-on cleared
  the burst with the ring.
* Mutants E25 to E27 (`mutate.py`): the newest 10 only, the defect; a scan of
  every run in the ring; a key-on that keeps the burst. Cases 93 to 95 kill
  them.

### 2026-12-13: 200 within 10 s, and a history 200 deep

Spec 7 trip 6's threshold is 200 error events within 10 s, and spec 11's
`err_n` caps at 200, the history's depth (user, 2026-12-13, Q95; were 10 and
16). `GI_ERR_RING` and `err_min_trip` are 200. Each event still costs O(1):
the tightness test at record time and `err_burst_at` are unchanged.

The ring is 1600 bytes now, so it is `gi_state_t`'s last member, and the
page's critical section copies the state only up to it. The page's `err_n`,
`err_age_ms` and `err_burst` are taken in the same section by
`gi_err_view()`, which finds `err_n` by a binary search, not a walk.
`gen_inhibit.c` asserts that the ring is the last member.

* Cases 38, 69 and 95 use 200 events where they used 10. Cases 93 and 94
  keep their shapes with 200: e1, e2 to e199, e200, e201; and r1 to r198,
  r199 and r200, e1.
* **Case 42** also checks the cap: 250 events read as `err_n` 200.
* **Case 79:** 190 events with the gate open are not a burst. After the
  reinstall, 12 before its first frame are not recorded (`err_n` stays 190),
  and 10 after it make 200 and a burst. The 190 are 1 ms apart, so their
  interrupt times end before the reinstall's.
* Mutants E28 to E30 (`mutate.py`): the threshold back to 10; the ring back
  to 16; the `err_n` search one short.

### 2026-12-15: the failed-start count, `0x5A0` B5

Spec 6.6 releases the inhibit when `0x5A0` B5, the VCM's failed-start count,
reads 90 or more, and the release latches as `fail_count` (user, 2026-12-15,
Q96). Gate condition 11 needs a fresh `0x5A0`, directly after condition 4 in
the check order. Trip 5 covers `0x5A0` going stale while live. `0x5A0`'s
window is 1.0 s, as `0x617`'s is (Q98).

Every helper and case that feeds `0x639` now feeds one `0x5A0` after it,
with no virtual time of its own (`feed_fc()`). So the cases written before
condition 11 still go live, and their timing does not change. B5 is
`g_fail_count`, and `g_fc_quiet` withholds the frame. `setup()` resets both.

* **Case 96:** live, B5 at 89 for 0.6 s keeps the inhibit live and
  answering. One reading of 90 releases as `fail_count`, no `0x051` follows,
  and `0x7F1` B4 reads 3. B5 back at 50 leaves the latch. A key cycle clears
  it and the device goes live; then 95 latches it again. After a second key
  cycle with B5 still 95, the first reading latches it.
* **Case 97:** with no `0x5A0`, the gate holds on condition 11 for 3 s:
  `arm_block` "no fresh 0x5A0", `0x7F8` B2 18, and the page's
  `failcount_fresh` false and `fail_count` -1. With the contactors open too it
  still names condition 11; with `0x639` missing too it names condition 4.
  With `0x5A0` back it goes live.
* **Case 98:** `0x5A0` stops on a live bus: still live at 0.78 s, trip 5 by
  1.0 s and two rounds, and `0x7F8` B0 16. Then `0x5A0` stops and `0x051`
  stops 0.69 s later: no `0x051` after the window ends, so the latch is
  trip 2, bus lost.
* **Case 99:** a 0.45 s whole-bus dropout with `0x5A0` 0.09 s old rides
  through; 0.75 s latches trip 2, bus lost. (At 0.6 s no 200 ms receive
  timeout fell in the silence after `0x051`'s window ended, so the first
  frames back tripped 5 on `0x411`.)
* **Case 100** (`shim_test_forceinh`): with force-inhibit on in M mode, B5 at
  90 still releases as `fail_count`.
* Mutants E31 to E39 (`mutate.py`): the threshold 91; "more than"; no
  condition 11; condition 11 after condition 2; no trip 5 for `0x5A0`; no
  evidence rule for it; the 0.5 s window; the evidence test on 0.5 s; and
  force-inhibit stopping the release.

### 2026-12-16: the hold

Spec 6.7's hold (user, 2026-12-16, Q99 to Q104): `POST
/gen_inhibit_hold?on=1|0`, in every build, applied by the worker through the
mode change's slot. While it is on, B5 at 90 or more does not latch 6.6;
every other release and trip still applies. It is off at boot, and every
key-on turns it off. Turning it on does not clear a `fail_count` latch. Gate
condition 11 also needs the latest B5 below 90, unless the hold is on
(`arm_block` 19). While no `0x5A0` has carried B5 since boot, condition 11
fails with `arm_block` 18, held or not (reviewer, 2026-12-16). The page
carries `hold`, and `0x7F8` B1 bit4 is `hold` (diag schema 13).

`g_fc_dlc` is the DLC `feed_fc()` sends, 8 but for cases 106 and 107. A
`0x5A0` of DLC 5 keeps the signal fresh and carries no B5, so the latest B5 stays as it was.
`setup()` resets it. `hold_round()` is `gate_round()` with `0x639` at a lever
position of the case's choice.

* **Case 101:** boot reads `hold` 0. A request the worker cannot take within
  1 s comes back `ESP_ERR_TIMEOUT` and is not applied. With the worker free,
  `on=1` reads 1. Live, 1.5 s of B5 at 95: no release, still answering, and
  `0x7F8` B1 bit4 set. `on=0`: the next reading latches `fail_count`, and
  bit4 clears.
* **Cases 102, 103 and 104:** held and live at B5 95, M mode latches
  `m_mode`, 20.99 % latches `low_soc`, and `0x5A0` going stale trips 5. The
  trip leaves the hold on.
* **Case 105:** held and live at B5 95, a key-off keeps the hold, and the
  key-on turns it off, so the first reading latches `fail_count`. `on=1` then
  leaves the latch, and the device stays silent.
* **Case 106:** B5 90 latches; a key cycle with `0x5A0` at DLC 5 clears it
  and leaves the latest B5 at 90. For 1.5 s: not live, `arm_block` "failed-start
  count 90 or more", `0x7F8` B2 19. With the contactors open too it still
  names condition 11. `on=1` and the device goes live.
* **Case 107:** from boot every `0x5A0` has DLC 5. For 1.5 s: not live,
  `arm_block` "no fresh 0x5A0", `0x7F8` B2 18. `on=1` does not waive it. One
  `0x5A0` with DLC 8 and B5 0, and the device goes live. Then OFF, `0x5A0`
  stops, and INHIBIT again 1.2 s later: a B5 has been seen, but the signal is
  stale, so not live, 18.
* Mutants E40 to E53 (`mutate.py`): the hold ignored by the release; kept at
  key-on; no B5 test in condition 11; the test ignoring the hold; "more than
  90"; no bit4; turning it on clearing the latch; the page's `hold` always 0;
  the hold stopping M mode, low SoC or trip 5; the poster setting it
  outside the worker; the gate passing with no B5 seen since boot; and the
  hold waiving that.

## The first trip's reason (spec 7, 12.4; user, 2026-12-28, Q148)

The first trip's reason stays until its latch is cleared. A later trip is
counted and raises its event, and does not replace the reason.

* **Case 108** drives the core directly. In the worker, a trip gives up the
  pending answer as a stand-down (5.2 items 5 and 6), so the core is not told
  that the answer then failed. Live, with an answer and no verdict on it,
  `0x617` B7 reads `0xCA` and trip 1 latches. Then the answer is reported as
  failed, and in a second run as refused. The reason and `0x7F8` B0 keep the
  VCM fault, `tx_fail` goes up by 1, and the later trip raises its own abort
  event. After a key-on, and after a re-arm, a failed answer alone gives its
  own reason.
* Mutants E54 and E55 (`mutate.py`): the last trip's reason wins; a later
  trip raises no event.

## The worker's copy for the page, and two cores (spec 3, 7, 11; user, 2026-12-29, Q165)

The status page asks the CAN worker for a copy, and says so if none comes. The
stock tasks keep out of the driver while the inhibitor has it, also when they
run on another core.

* **Case 109** reads the page by the device's path. Idle: one wake to the
  worker, and an answer within its 50 ms sleep. Live on a quiet bus: within
  its 200 ms receive. `uptime_ms` is the copy's own instant.
* **Case 110** holds the worker. The page answers after 1 to 1.5 s with
  `worker_answered` false. Of all keys of an answered page it has only its own
  seven: `worker_answered`, `snapshot_us`, `snapshot_us_max`, `uptime_ms`,
  `reset_reason`, `elf_sha256` and `boot_sha256`. `uptime_ms` is the time at
  which the page is built (user, 2026-12-29, Q177), and a second page without
  an answer shows a later one. The next page after the hold shows a mode
  change made after it.
* **Case 111** calls the stock receive while armed, with a frame waiting, as
  the stock receive task does when an arm wakes it inside `can_receive()`. It
  is refused and the frame stays for the worker. With the bus not ours it
  takes the frame, as before.
* **Case 112** checks at every step that the bus is owned as long as the
  driver that the worker brought up is not down again.
* **Case 113**: the worker is pinned to `BOARD_CORE_CAN`. In `shim_test_pro` an
  install from any other task is refused with `TWAI_PORT_ERR_WRONG_CORE`.
* **Case 114**: the error interrupt's code enters trip 6's critical section. It
  does not show what that excludes: no interrupt runs here.
* **Case 115** looks at the moment when a bring-up lets the stock tasks through,
  with a hook on the stock layer's timer (`ft_set_timer_hook()`). The bus is
  owned there at a first arm, at a re-arm that reinstalls, and at an arm after a
  disarm. On the device the tasks wake 10 ms after that moment. After a failed
  install or start the bus is not owned, and the worker releases nothing.
* Case 119 and mutants P14 and P15 (2026-12-31): the wait before a teardown
  (spec 8.1 rows 5 and 6) also aborts a frame of ours that still awaits
  arbitration. `can_disable()` waits up to a tick before the controller stops,
  and such a frame could start in that tick. P14 leaves it there, as before; P15
  does not wait for a frame on the wire.
* Mutants P12 and P13: the bus is ours only after the bring-up; it stays ours
  after a failed one.
* Mutants P01 to P11 (`mutate.py`): the worker never serves the page, or only
  while armed; no wake; a wait of 2 s; the last copy's `uptime_ms` on an
  unanswered page; that page saying it was answered; the stock receive not refused; ownership that
  ends before the teardown, or that ignores the driver; the worker on the
  network core; and the interrupt without the lock.

`shared/state_copy`'s own tests show that a copy is whole while both sides
run, on two threads.

## The `decide` histogram (spec 11, 12.4; user, 2026-12-12, Q68)

`decide` times each `0x051` from receipt to the end of `gi_on_frame()`. The
worker reads the clock right after `gi_on_frame()` and adds to the histogram
after `dispatch_emits()`. The shim's clock moves 1 us per read, so a figure
here is a count of clock reads, not a device time.

* **Case 82:** in OFF, OBSERVE and RESPOND, 9 `0x051` give a `decide` count
  of 0. In INHIBIT and PASSIVE they give 9, the 9 `0x592` beside them give
  nothing, and the frames count while the gate holds too. `decide` has
  `rx_gap`'s fields and 10 buckets, and its buckets sum to its count. Live
  in INHIBIT, with 10 more `0x051` answered, `decide` counts one more than
  `rx_gap`, and its max is under `response`'s min. Mutant E8 (`mutate.py`)
  records `decide` in every mode; case 82 kills it.

## `boot_sha256` (spec 11, 12.4; user, 2026-12-12, Q74)

`boot_sha256` is the SHA-256 of the bootloader at `0x0`, over the length its
header gives. `gen_inhibit.c` makes it once, at the first page request. It
calls ESP-IDF's `esp_image_get_metadata()` for the length and
`bootloader_common_get_sha256_of_partition()` for the hash.
`mock/bootloader_common.h` declares both, and `shim_harness.c` answers them:
- `ft_set_boot_image()` stages the header's answer and the hash's answer.
- The hash call returns the staged hash only for `0x0`, the header's length
  and plain data (`PART_TYPE_DATA`). For any other range or type it returns
  another value.
- `ft_boot_calls()` counts both calls and keeps the last arguments.

`ft_reset()` stages a parsed 19,088-byte image and clears the counts.

* **Case 83:**
  - Through init and 20 s of the worker, neither call is made. The case
    sets up without the invariant hook, which reads the page at every
    step, and stages the image before `gen_inhibit_init()`.
  - The first page carries the staged hash as 64 lowercase hex characters,
    a literal in the case. The header is read once, at `0x0`, within the
    0x8000 bytes below the partition table. The hash is made once, over
    `0x0` and the header's 19,088 bytes, as plain data.
  - Later pages, live, carry the same value with no further call.
  - With a 21,888-byte image by the header, the hash is made over 21,888
    bytes.
  - These failures give `null`, and a later page with a good image still
    gives `null` with no new read:
    - a header that does not parse;
    - a length past the region;
    - no length;
    - a hash that fails.
  - Mutants E9 to E13 (`mutate.py`) read on every page, ask for the
    appended digest, hash the whole region, hash at init, and retry after a
    failure. Case 83 kills them.
* **Case 26** bounds `boot_sha256` at 64 characters, as it does
  `elf_sha256`.
* **Spec 11's failure rule** (user, 2026-12-13, Q85): `null` until the next
  boot when the header does not parse or the read fails. Case 83's failure
  part above is that rule; the code did not change for it.

## Force-inhibit (spec 6.5, 11; user, 2026-12-13, Q87 to Q91)

In the `forceinh` build, `POST /gen_inhibit_force?on=1|0` calls
`gen_inhibit_set_force()`. It posts a request of kind `REQ_KIND_FORCE` to the
mode change's slot, and the worker applies it with the core's
`gi_set_force_inhibit()`. While it is on, `shift_lever_pos` 4 does not latch
`m_mode`. It is off at boot and at every key-on. The page carries
`force_inhibit`.

Every other build has `GI_FORCE_INHIBIT` 0 (`gi_types.h`). The
worker's one call is `GI_FORCE_INHIBIT && kind == REQ_KIND_FORCE`, which the
compiler drops there. So no line of `gen_inhibit.c` above its two
`ESP_ERROR_CHECK` calls moves, and the prod image's code hash does not change
(assertions are on, so each puts its `__LINE__` in the image).

* **Case 84** (`shim_test`, built without the switch): the page has no
  `force_inhibit`.
* **`shim_test_forceinh`**, cases 85 to 92, on the gate's frames with 0x639
  at a chosen lever position, 0x617's B7 and the GENE pair's speed as the
  case sets them (`force_round()`):
  - **85:** boot reads 0. Turned on in mode 0, it reads 1 and survives the
    arm. Live in INHIBIT, 1 s of lever position 4: no release, still live,
    and at least 25 of 33 commands answered. Turned off, the next position 4
    latches `m_mode`.
  - **86:** on, live, in M mode, five readings of 20.99 % latch `low_soc`.
  - **87:** on, a key-off leaves it on; the key-on with nothing latched turns
    it off. Live again, position 4 latches `m_mode`.
  - **88:** an `m_mode` latch set before it is turned on stays latched,
    through more M mode and Neutral.
  - **89:** in PASSIVE, on, 1 s of M mode: no release and `would_tx` rises.
    No `0x051` is sent. Turned off, position 4 latches `m_mode`.
  - **90:** with the worker held over 1 s, the request returns
    `ESP_ERR_TIMEOUT` and is never applied; with the worker free it is.
  - **91 and 92, a miss still stands down** (user, 2026-12-13): on, live in
    INHIBIT, 0.5 s of M mode, then the engine at 500 rpm (trip 4), or 0x617
    B7 0xCA (trip 1). The trip latches, trip 4 within 0.3 s and two rounds,
    the inhibit is no longer live, and no `0x051` reaches the wire after
    two more rounds.
  - Mutants E14 to E24 (`mutate.py`): M mode releases anyway; a key-on
    leaves it on; a key-on turns it off only when it lifts a latch; an arm
    turns it off; it also stops the low-SoC release; turning it on lifts an
    `m_mode` latch; the poster applies it, not the worker; it is on at boot;
    it holds in INHIBIT only, not in PASSIVE; it stops trip 4; it stops
    trip 1. A mutant that names `force_inhibit` outside the switch's own
    code is wrapped in `#if GI_FORCE_INHIBIT`, so `shim_test` still builds.
