# gen_inhibit host harness

Runs the core, `main/gen_inhibit_core.c` and its layers' files (`../diag_host/diag_host.py`'s
`CORE_C`), the same files the ESP32 runs, on a PC, with
no hardware, and diffs its behaviour against recorded goldens.

Written 2026-09-19, when the decision logic was split out of `gen_inhibit.c`
into a pure core plus a driver shim.

## Read this before trusting a green run

**This is a regression harness, not a differential one.** It compiles the same
core the target runs, so green means *behaviour has not changed since the
goldens were blessed*. It cannot catch a rule that is wrong here and wrong in
the golden too.

That trade was made deliberately with the user on 2026-09-19. The alternative
— maintaining an independent Python reference and diffing two implementations,
the way the interposer's `host_diff` differential
(`charge-interposer/fw_harness/host_diff/` on `charge-interposer/main`) does
with `machine.py` against `machine.cpp` — was considered and declined. We have no
1:1 reference for this logic: `gen-inhibit/tools/inhibit.py` is proactive and
scheduled where this is a reactive trail, so it is related, not an oracle.

Why it is still worth having: every bug found in this component so far has
been a **state-sequence** bug, reachable only from a particular order of
received frames and invisible to a compiler. That is exactly what a replay
catches. Three were found by hand on 2026-09-19; two more were found by this
harness on its first run (see *Findings*).

**`--bless` is not a way to make a failing test pass.** Read the diff, decide
whether the change is intended, and check it against what the scenario's own
header says it is meant to demonstrate. A wrong rule blessed into a golden
stays green forever.

**A green run does not clear a spec §13 item.** Those clear on bench proof.

## Layout

| File | What it is |
|---|---|
| `host_runner.c` | Emulates the worker loop, replays a scenario, prints a deterministic trace. **Since stage (b) batch 2** (2026-11-23, gen-inhibit/main db1bfeae, where the core packs its diag frames through shared/diag) it is linked with `../diag_host/misfit_wrap.c` and `--wrap=diag_pack_message`, prints each misfit the packer reported as `<t> !! DIAG MISFIT id=... count=... mask=... first=<signal> raw=<value>` (or `DIAG UNPACKABLE`) at the dispatch that carries the frame, and refuses a run where diag frames went out but the packer was never called through the wrapper (`!! DIAG PACKER NOT WRAPPED`, exit 2; `-DGI_CORE_BEFORE_SHARED_DIAG` turns that off for a control build against an older core). The `cfg fw_version` key is gone with the core's field (schema 9 retired the revision) |
| `core_state.h` | Where a field of `gi_state_t` is, in either layout of the core (2026-12-28, step 1 of the intercept-layer split, `0a357cfd`: one struct per layer): `SIG(st)`, `IC(st)`, `INH(st)`. With `-DGI_FLAT_STATE` they are the state itself, for a core from before the split; `../diag_host/diag_host.py`'s `core_args()` gives the flag, so the `--control` builds on old cores still build |
| `core_diff.py` | **The old core against the core under test, side by side, compared after each call** (tester, 2026-12-28; the gen-inhibit reviewer's job for the intercept-layer split, which changes no behaviour). The old core is the core's files at `--ref`, from git: `1224d067` since 2026-12-31, the last commit before spec 3.4's modules; before that `d4f205fd` (2026-12-28), the commit of spec 7's "the first trip's reason stays" (Q148), and `53a40d85`, the last commit before the split. **Since 2026-12-31** what a header has only for an image with the engine monitor is passed over (`OFF`; a build in which one of those switches is not 0 is refused), and a frame's `port`, `ext` and `owner` must be 0. A mutant that is not seen, and of which the compiler makes the same code in both builds, is a fault of the engine monitor's image: `--mutants` names it NOT HERE and counts it (18 on `a4241d4a`, 120 of 120 as they must be). The move was shown with `--ref 53a40d85 --rule first-reason`: the abort reason is the only difference, and by exactly that rule; without `--rule` the same run fails. Each call of a public function goes to both cores, and the frames with all their fields, the events, the return value and every field of the state must be the same (`core_diff_twin.c`; the two sides are `core_diff_side.c`, the lists of functions and fields `core_diff.h`, checked against both cores' headers: one missing there is an error, but for a function that a layer's header declares for the other layers and that no file outside the core calls). Inputs: every scenario of this suite; the four windows of truck night 1 that `night1_spec_check.py` replays, in INHIBIT and in PASSIVE; and `core_diff_fuzz.c`, random calls in random order and at random times, for the plain and the force-inhibit build, which must reach every mode, `arm_block`, abort reason, disable code, frame kind and event. `--mutants` is its can-fail: every one-edit mutant of the core in `../gen_inhibit_shim/mutate.py` and in the tester's tables must be seen, but for those `EQUAL` names with the reason: 88 of 88 on step 1's core, 102 of 102 with the Q148 mutants (`dfda1551`, against `53a40d85` with the rule), one of them equal. It needs git, so it does not run in a run copy. **It does not show that either core is right:** a rule wrong in both is equal in both. When a behaviour change is ruled, `--ref` moves to the commit that has it |
| `extract_probe.c` | Exposes the core's four hand-rolled extractors for the cantools cross-check |
| `Makefile` | `make` builds both; `make asan` rebuilds under ASan/UBSan. Since stage (b) batch 2 both add the generated table `firmware/main/gi_diag_table.c` and the pinned shared/diag packer, and `host_runner` the misfit wrapper, from `../diag_host/diag_host.py` (`DIAG_ARGS`/`DIAG_WRAP_ARGS` override it; `PYTHON` names the interpreter, default `python3.13`) |
| `make_scenarios.py` | Generates the synthetic scenarios into `scenarios/`. **Since 2026-12-15** (spec 6.6, gate condition 11 and trip 5's `0x5A0`; user, Q96 and Q98) every scenario carries `0x5A0` (`failcount()`: `00 00 00 03 00 <B5> 00 00`, the truck's bytes outside M; 10 Hz, the truck's rate, both from the 2026-12-15 PT-bus witness capture): in the injected background (`BACKGROUND`, `_healthy_bg`), the truck-rate model (`_at_truck_rate`) and the hand-built bus-loss, glitch and dropout scenarios, where it stops and returns with the bus. `_dropout` places `0x5A0`'s phase as it does `0x617`'s; `bus-dropout-450-fault-worst-phase` and `-600-reports-link` put it at 95 ms each side, and the new `bus-dropout-450-failcount-worst-phase` varies it alone (the 12.4 row since Q98: "whatever `0x617`'s and `0x5A0`'s phases"). New scenarios, golden-pinned once blessed on the implementor's build: `stale-failcount-aborts`, `gate-needs-fresh-failcount`, `failcount-latch` (88, 89, 90, then 0), `failcount-keyon-relatches`. The spec 6.6 row itself is judged by the spec shim's `failcount_test.c`. On a5d6d272 (the pre-Q96 core) every golden reads `[STIM  ]`: its frames changed; they are re-blessed on the implementor's build. **Re-blessed 2026-12-15 on gen-inhibit/main `a02d5181`'s core** (the implementor's `26a49fe9`), 81 goldens, after reading each delta: with the schema byte (`0x7F1` B0, `0x7F3` B6: 11 to 12) set aside, every FINAL line is the same but `other` (the `0x5A0` frames received); a `STATE` naming `no fresh 0x5A0` appears where it is the first failing gate condition (34 goldens, and 3 in the truck-rate model); the dropout pair's end-of-scenario trip 2 comes 5 ms later (the last frame moved); `replay-bench-frame-loss` has one `STATE` 1.1 ms earlier and a `no fresh 0x5A0` block at its key-on; the eight other replays' decisions are the same sequence. Five new goldens: the four above and `bus-dropout-450-failcount-worst-phase` (live through the dropout; only the end-of-scenario trip 2). `failcount-keyon-relatches`: at the key-on the latch clears, the device goes live and answers 5 frames until the next `0x5A0` (still 95) latches it again, 100 ms later, as spec 6.6 allows. 86 goldens, all ok. |
| `passive_diff.py` | Replays every scenario in INHIBIT **and** PASSIVE and proves they decided alike (spec 3.1). Has no golden -- see below |
| `from_capture.py` | Turns a real capture into a scenario; `--scan` finds key-on points. Since 2026-12-15 its `RELEVANT` IDs include `0x5A0` (spec 6.6, Q96), so the replays (`replay_stimulus_delta.py --regen`) and `night1_spec_check.py`'s windows carry the truck's own `0x5A0`. |
| `golden/stimulus.sha256` | **Spec 12.4: every golden is pinned to the stimulus it was blessed from.** TWO sha256 per scenario, written at bless time: the **stimulus** (every non-comment line -- the frames and `mode`) and the **header** (the `#` lines). A stimulus mismatch is `[STIM  ]` and FAILS, because the device would see something else and the golden proves nothing. A header mismatch is `[note  ]` and does NOT fail -- the frames are identical, only documentation moved. Whole-file hashing failed a reworded note exactly as it failed a moved frame, which teaches re-pinning without reading; hashing the stimulus alone would have missed a regeneration that silently dropped `replay-shutdown-at-keyon`'s `# COVERAGE:` warning, which is what whole-file hashing caught the day it landed. The suite FAILS on a mismatch (`[STIM  ]`), on a golden with no entry (`[UNPIN ]`), and refuses to run at all if the file is missing -- an empty pin would make every check pass vacuously, which is the failure it exists to prevent. `--pin-stimulus` records the checksums without re-blessing any trace; use it only after confirming by hand that the regenerated stimulus produces the goldens already present. A `[STIM  ]` failure is NOT a firmware failure: read `replay_stimulus_delta.py` before touching anything. |
| `replay_stimulus_delta.py` | **Run this before re-blessing a replay golden.** `scenarios/` is not tracked in git, so a clean checkout rebuilds it -- and a change in canre's parser then changes the stimulus from the same log. This reports the delta per scenario: frame counts, per-ID changes, whether the offsets are still monotonic, and whether the emitted DECISION sequence is the same sequence with different timestamps, a reordering of the same events, or a genuinely different one. `--regen` rebuilds the eight replays first, keeping the old ones in `scenarios/_pre_regen/`. **Since 2026-12-18** (reverse-it's log move, group B2; the gen-inhibit reviewer) `--regen` reads each log by base name from `../../CANLogs/VtruxLogs/` beside the reverse-it root (`logs_dir`), and only there; with no such folder it is NO REFERENCE, naming it. A log named with a `/` is still a path from the reverse-it root. |
| *(golden diff check)* | **Not in this directory.** This row named a `golden_delta_check.py` here that was never committed (found missing 2026-10-12). The check used for re-blesses is `gen-inhibit/tools/bench/golden_schema_bump_check.py`: since 2026-10-24 each changed golden, old and new, decoded by name through `gi_diag`, must be the same but for the schema, and anything else is listed as a problem to read. `--dirs <old golden dir> <new golden dir>` checks a bless made on a remote copy. **`run_tests.py --bless` also writes goldens for the scenarios that have none on purpose** (the `err-rate-*`, `bus-on-*` and `golive-*` rows): delete those before pulling the goldens back. |
| `run_tests.py` | Builds, replays every scenario, diffs against `golden/`. **The diag lines are compared decoded, by signal name** (2026-10-24, port plan toolkit item 10; reading Q3): each TX line of a diag id, golden and current, decoded through `gen-inhibit/tools/bench/gi_diag.py` on the schema its own trace's latest schema page states (the DBCs from git, or from the `diag_schemas/` export `gi_host_run.sh` copies to `~/gi_host`), raw values, without `diag_schema_ver` and `diag_schema_ver_build`; a signal on one side only is a difference, every other line is compared as text, and a schema no DBC states is an `[ERROR]`. |
| `spec_expect_check.py` | **Judges the trip 6 scenarios against the SPEC, not a golden** (tester, 2026-10-08). These are rules a core may not meet, where blessing would pin the failure.<br>**The rule lives in one place:** `due()`, modelling spec 7 "How the window moves" (user, 2026-10-08): 10 within 10 s, sliding, inclusive at 10.0 s; errors recorded whenever armed; only a key-on clears the history; only a recent burst trips (newest error no more than 10 s before the check); and since 2026-10-10 (user, "Checked before going live") the check runs each time the arm gate passes, so a recent burst latches there and the device never goes live. **Gate passes** are read from the trace: the first live STATE of an arm cycle, or a trip 6 latch reached from armed, not live and not latched; an `INHIBIT_LIVE` event or inhibit frame in the latching call counts as going live. A latch at the gate must fall within `TICK_SLACK_US` of the stimulus event that releases the gate (the first `0x617` for a hold-on-`0x617` row, else the arming), or it is a latch while held and FAILs. Errors, arming and the key are read from the `.scn`; live intervals and latches from the trace.<br>**Two answers must agree:** each row carries its expectation worked out by hand, per gate pass (a time, `"gate"` for a latch at the gate, or none); if the model disagrees the row is an ERROR, never a pass.<br>**Verdicts per gate pass:** PASS, FAIL (went live although trip 6 was due at the gate pass; latch with none due, early, later than `TICK_SLACK_US`, missing, or while held away from a gate pass), INCONCLUSIVE (another trip first, interval count differs, or a precondition failed: live before the first error; the gate holding on 0x617 at every error; the key reading off then on). `TICK_SLACK_US` (100 ms) is a test tolerance: the spec sets no bound on "the first live check". `--selftest` checks the model and the judge.<br>**Scenarios, all without goldens on purpose** (`run_tests.py` lists them as `[NEW]`): `err-rate-spread-10` and `-at-{3p0,4p0,9p0,11p5}` (`-at-1p5` and `-at-2p5` until 2026-12-09, when spec 6.2's BMS wake guard moved going live from 1.0 s to 2.5 s; the rows with errors before 2.5 s moved 1.5 s later, `make_scenarios.WAKE_SHIFT`, and the judge's gate release waits for the first 0x411 that counts, `Stimulus.wake_release`); `err-rate-spread-9`; `err-rate-edge-{9p5,10p0,10p5}`; `err-rate-two-spans`; `err-rate-sustained-4`; `err-rate-jump-12`; `err-rate-rearm-carries` (was `-rearm-clears`); `err-rate-keyon-clears` with `err-rate-keyon-control`; `err-rate-armed-not-live`, `err-rate-stale-burst` and, since 2026-10-20, `err-rate-stale-edge-10p0` (newest error exactly 10.0 s before the gate passes: latch at the gate; it kills the recency `<=` to `<` mutant, mutation round 19) (gate held by withholding 0x617, not the key, which gates transmission only); `err-rate-rearm-after-trip-{expired,recent}`. `err-rate-trip` / `err-rate-under` are the checker's own controls. Results per build are in the project's gen-inhibit evidence doc, section 7. **At 200** (spec 7 trip 6, 200 error frames within 10 s, user, 2026-12-13, Q95; gen-inhibit/main `90cb0f35`): `THRESHOLD` 200. Each error of the rows written for 10 is now a step of `ERR_STEP` (20) errors at the same instant (`make_scenarios.ERR_STEP`; host_runner records a rise of k as k errors at the directive's time), so ten steps are 200 errors and every hand time stands; the row names keep their old counts. `err-rate-under` is nine steps and one of 19, 199 errors. New row `err-rate-engine-stop-66`: one error every 150 ms for 60 s (66 or 67 in any 10 s, 400 in all; the truck's night-2 engine-stop rate), no trip 6. The key-cycle precondition reads the 9th step's last error and the 10th step's first. Self-tests at 200, with 199 and 200 one at a time and the engine-stop rate. On gen-inhibit/main `d78cb81e`: 23 of 23 rows pass. The goldens `err-rate-trip` and `err-rate-under` were re-blessed: behaviour identical, only `err-rate-under`'s header line changed (11 directives, was 10). |
| `record_time_pin.py` | **Pins host_runner to recording each error at its directive's instant** (tester, 2026-10-20). `spec_expect_check.py` reads error times from the `.scn`, which stands in for the device's recorded times (spec 7, 2026-10-20) only because the core records each error at exactly its `.scn` time here; the reviewer accepted that on this condition. On `err-rate-edge-10p0`, `-edge-9p5` and `-spread-10` the first trip 6 in the trace must be at exactly the 10th error's `.scn` time, with no tolerance. Shown to fail on a 1 ms recording lag (20 ms on these trains), which `spec_expect_check.py` passes inside `TICK_SLACK_US`: mutation round 19, `review_mutations/gi_mutate19_trip6_edge.py` in the project's gen-inhibit artifacts. From trip 6 at 200 (2026-12-13, Q95) it pins the 200th error, not the 10th: on `d78cb81e` +0 us on each of its three rows. |
| `bus_on_check.py` | **Judges 0x7F1's `bus_on` bit against the SPEC, not a golden** (tester, 2026-10-09). Spec 11: true only in `TWAI_STATE_RUNNING`; section 10: the 0x7F1 bit (`diag_flags` bit1) means the same; read by name through `gi_diag` since 2026-10-24 (B3 by hand before; a schema no DBC states is an ERROR). Every 0x7F1 must carry bit1 equal to the controller input in force (the `bus` directive's first field; the runner starts at 1); a frame less than 100 ms after a change is skipped (test tolerance). PASS needs a judged frame while running, while stopped and while running again; otherwise INCONCLUSIVE. Scenarios, without goldens on purpose: `bus-on-stopped-live`, `bus-on-stopped-armed`. **Device-only, not covered:** the mapping from stopped / bus-off / recovering to the input, and the status page's `bus_on`, both built in the shim. `--selftest` 8/8, including the old "driver installed" meaning (bit stuck set) failing and a 0x7F1 on an unknown schema refused. |
| `drained_check.py` | **Judges going live with a backlog against the SPEC, not a golden** (tester, 2026-10-12). Spec 7 gate condition 9 ("the receive queue is drained", user, 2026-10-10) and the 12.4 row "no stale answers on going live": the first inhibit frame after going live must carry the counter of the newest `0x051` the scenario had presented by then, plus one. Also FAILs if the `rx_waiting` in force when the device went live (the last `RXW` line before the live STATE line, in trace order) was not zero. INCONCLUSIVE if never live, no inhibit after it, or no `receive queue not drained` hold before it -- nothing was waiting, so the case could not fail. A FAIL outranks that. **`rx_waiting` comes from `host_runner`**: with `load` on, each dequeue sets it to the frames still queued and prints `<t> RXW n=<k>` when it changes; without `load` it stays 0 (drained). Scenario, without a golden on purpose: `golive-backlog-held` (the gate's last condition, `0x617`, arrives in a constructed 9.3 ms preemption with two `0x051`s behind it). `--control <main/ of another core>` builds the runner with `-DGI_NO_RX_WAITING` against it and requires every row to FAIL: on `fb61892` the first inhibit answers the older command. `--selftest` 16 cases, 14/14 mutants caught. |
| `gate_fix_check.py` | **Judges the gate review fix batch's host rows against the SPEC, not a golden** (tester, 2026-12-09; spec 12.4 rows added 2026-12-08, user). F2 "A key-on resets the once-heard rules" (7 trips 3, 5; 7.1), F7 "A low SoC holds the gate" (6.2; 7 condition 2) and Q41 "The BMS wake guard" (6.2). Seven scenarios, built in the checker itself (not in `scenarios/`, so no golden): `soc-low-holds-gate` (counting readings at 20.99 %: never live, `diag_arm_block` 16 on a 0x7F8, the release at the 5th counting reading), `soc-21-lets-live` (four at 20.99 %, then 21.00 %: live at that reading), `soc-wake-guard` (15 % readings past the close, all within 1.5 s of the wake: no release, live at the first reading 1.5 s after the wake), `soc-wake-guard-edge` (a good reading 1.499 s after the wake does not count, the next one does), `soc-wake-guard-low-counts` (the release counts from exactly 1.5 s after the wake: latch at 2.9 s, not 1.9 s or 3.0 s), `keyon-resets-once-heard` and `-rpm` (the GENE frames heard while armed and not live, a key cycle with nothing latched, the close with them silent: live, no trip until they come back and stop, then trip 3 or trip 5). Read from the trace: STATE `live=` and `disabled=`, `EV ABORT` codes (diag_abort_reason), and `diag_arm_block` from each 0x7F8 by name through `gi_diag`. `--selftest` 31 checks (each judge passes the right observation and fails each wrong one). `--control <firmware/main of a core before the fix batch>` builds host_runner against it and requires every row to FAIL: on gen-inhibit/main 25e10584's core all seven FAIL. `--mutants` runs the implementor's G1-G5 (F2, F7, Q41 in `gen_inhibit_core.c`, read from `../gen_inhibit_shim/mutate.py` with ast) through the rows, each against a copy of `firmware/main` in `scratch/`: 5 of 5 caught on 5fd0b4b1, the control 7 PASS. `baseline_host_run.sh` runs the selftest and the check (the control is run by hand, with its core from `git archive`) |
| `first_trip_check.py` | **Judges the spec 12.4 row "the first trip's reason" against the SPEC, not a golden** (spec 7; user, 2026-12-28, Q148; tester, 2026-12-28). The core's half: `host_runner`'s `verdict` directive holds an answer and gives it its verdict, failed or refused, after `0x617` B7 `0xCA` has tripped. The worker does not make this order (5.2 items 5 and 6 give the answer up); the page and the wire are the spec shim's `first_trip_test.c`. Four rows, failed or refused, then a key-on or a re-arm: the state and every `0x7F8` keep reason 2 to the clear and the latch holds; `tx_fail` goes up by 1, in `0x7F2` too; one abort event with the later trip's own code (1 or 13); from the clear on no reason, and then the next trip's own. INCONCLUSIVE when the order was not made. `--selftest` 21 checks. `--control <firmware/main of a core before Q148>`: every row must FAIL, as on `cc27655b`'s core. `--mutants`: the implementor's E54 and E55 and the tester's F1-F7, 9 of 9 caught |
| `night1_spec_check.py` | **Judges replays of truck night 1 (2026-12-10) against the SPEC, not a golden** (tester, 2026-12-13; the gen-inhibit reviewer's job g57, spec 12.3 "What only the truck shows", user Q69). Four windows of the night-1 witness captures (`gen-inhibit-truck/runs/` in the project folder; the Ixxat on the powertrain bus, channel 1, listen-only, so it logged no error frames), each turned into a scenario by `from_capture.py` inside the checker (not in `scenarios/`, so no golden and no `replay_stimulus_delta.py` entry): `n1-wake1` and `n1-wake2` (session 2's cold wakes 1 and 2, from the device's boot, read from the page's `uptime_ms`, through the key-off), `n1-keycycle-mstart` (wake 3's boot from 22:59:27.2: a key cycle, then the M-mode start and the engine turning) and `n1-s1-keycycles` (session 1 on constant power: four key cycles and a fifth key-off). The bus errors the status page showed go in at their times: each `drv.bus_error` step between two reads as that many error events, at the read minus `err_age_ms`, or 1 ms before the key-on frame where `err_age_ms` reads null. Each interrupt is its own event (host_runner's count is events), the wide reading; no case has 10 within 10 s while live, so the trip 6 verdict does not depend on the spread or on the side of the first frame. Those cases are the spec shim's (the reviewer's ruling, 2026-12-13). **Judged:** each case's transitions from the trace's STATE lines (`live`, `trip3`, `clear`, `m_mode`; a trip 6 or any other latch fails it) must be the hand's, in order, each at the hand's frame or by the next received frame (one worker pass). The hand is worked out from the scenario's frames by the spec and written in the case with its basis: going live at the first `0x411` that counts after 6.2's wake guard with `0x440` closed; trip 3 at the first `0x051` after `0x471`'s 0.5 s window (the evidence rule), with the key read 0 first (12.4's end-of-drive ordering, checked from the stimulus); the latch cleared at the `0x592` frame reading on (7.1); `m_mode` at the first `0x639` reading 4 (6.1), one frame long on night 1. Trip 6 by `spec_expect_check.due()` over each live interval, which must give the hand's answer (none), or the case is an ERROR; a hand time that is not a frame of the scenario is an ERROR. Each case runs armed in INHIBIT and in PASSIVE (night 1's mode; spec 3.1, the same hand). Windows that start mid-drive arm at their first frame, as a boot there would. `--scn-dir DIR` keeps and reuses the emitted scenarios (a 345 MB capture takes minutes to parse); without it they go under `scratch/` and are removed. `--selftest` 18 checks. `--mutants`: three of host_runner's `cfg` (`fresh_us` 600 ms, `err_min_trip` 1 and 5) and three of a copy of `firmware/main` (the wake guard 1.0 s, a key-on that keeps the section 7 latch, M mode never latching), the unmutated core first as the control; 6 of 6 caught on gen-inhibit/main a4e4d3d4's core, where the check gives 8 of 8 PASS. From trip 6 at 200 (2026-12-13, Q95) its self-test's made-up trip 6 burst is 10 steps of 20 errors (18 of 18). |
| `test_signals.py` | 2000 randomised frames per signal, C extractors vs cantools |
| `test_cfg_build_id.py` | **`cfg build_id` reaches 0x7F3 B0-B3** (port step 0c, 2026-10-25: the core's config field `git_hash` became `build_id`, and the runner's `cfg` key with it). Builds `host_runner` (make), then: `cfg build_id <n>` puts n in every 0x7F3, decoded through `gi_diag` with the DBC at HEAD from git (schema 9 since stage (b) batch 2; each 0x7F3 must state it), and in B0-B3 little-endian (spec 10), also for a value with its top bit set; no key leaves it 0, the goldens' value; the old keys `git_hash` and `fw_version` (schema 9 retired the revision) are refused. Each case needs at least one 0x7F3. Runs where the host suite runs |
| `project_dir.py` / `test_project_dir.py` | Where the project folder is: `--project-dir`, else `$REVERSE_IT_DIR`, no default (2026-10-20), for `from_capture.py`, `test_signals.py` and `replay_stimulus_delta.py`. The test needs no project folder (it makes a fake one in a temporary folder); `--mutants` runs its mutants. It also checks that no machine's own path (a home folder, a sync client's folder) is in the four tools, their example or this README, with a planted control for the scan (home-path ruling B, user 2026-10-23). **2026-12-18 (the CAN logs):** each fake root is two folders down (`<name>/sync/rit`), with `../../CANLogs/VtruxLogs/` beside it and the old `projects/vtrux/logs/` in it; a root with only the old folder is NO REFERENCE for `--regen`, naming `../../CANLogs/VtruxLogs`. 31 ok. One new mutant (`--regen` reads the old folder again): 17 of 17 killed |
| `scenarios/` | Generated inputs. Not hand-edited |
| `golden/` | Blessed traces |

## Running it

```sh
make
python3 make_scenarios.py      # writes scenarios/
python3 run_tests.py           # build, replay, diff
python3 run_tests.py --only keyon
python3 run_tests.py --bless   # after reading the diff
python3 test_signals.py        # needs cantools and the project folder
```

`test_signals.py`, `from_capture.py` and `replay_stimulus_delta.py --regen`
reach into the **project folder** (`reverse-it`), which is a separate tree — for
the DBCs and for the captures. The captures are in `../../CANLogs/VtruxLogs/` beside it
since 2026-12-18 (reverse-it's log move), not in its `projects/vtrux/logs/`. `from_capture.py`'s parser, `canre`, is not the
project folder's since the canre-pin step (2026-10-26): it is the public repo's, at
the commit `gen-inhibit/tools/bench/pins.json` pins, installed once per worktree
with `python3.13 -B gen-inhibit/tools/bench/canre_pin.py install`, and `canre_pin.py`
refuses any other canre. In a `gi_host_run.sh` run copy, which has no git, canre is the
folder `gi_host_run.sh` installs in the worktree and ships to `<copy>/canre/<commit>/`
(since 2026-12-04), and the script exports `CANRE_DIR` as that folder for the commands it
runs there (`gi_host_run.sh --canre` checks it). The copy is the run's own, under the
worktree's `scratch/gen-inhibit-host/`, and is removed when the run ends (2026-12-17; it
was `~/gi_host`, kept between runs, until the user ruled that no harness writes the home
folder), so nothing is run there by hand. Point them at the project folder with
`--project-dir <reverse-it root>` or `$REVERSE_IT_DIR` (`project_dir.py`). There
is **no default** (methodology, 2026-10-20; it replaced `--repo`,
`$GEN_INHIBIT_REPO` and a home-folder default): with neither
set, each refuses with a message naming the variable and an example path. Under
WSL, pass it across with `WSLENV=REVERSE_IT_DIR/p`. `test_project_dir.py` tests
the resolver and its use in the three tools (`--mutants` runs its mutants).

Prefer running all of this on `madhouse-debian`: the log corpus is on local
disk there, so no SeaDrive hydration is involved, and it keeps the load off
whichever machine is driving the bench.

## What is emulated, and what is therefore untested

`host_runner` reproduces the worker loop closely enough for frame ordering and
for the interaction between the periodic tick and frame arrival — which is
where the bugs live. It does **not** emulate:

- the TWAI driver, `can_enable()`/`can_disable()`, or the listen-only forcing
  for OBSERVE. Those are in the shim and are hardware-only;
- **latency**. Every transmit is instantaneous, so the response histogram is
  all zeros. Timing is what the bench ESP-to-ESP test measures; a host replay
  cannot speak to it;
- preemption, and the races between the worker task and the HTTP handlers.

## The 2026-09-25 rulings, and the ten goldens they moved

The user settled three open questions; spec 7 and 6.2 now state them. Between
them they changed **ten existing goldens** and added **five scenarios**. Every
one of the ten diffs was read and attributed before being blessed — the
discipline this file's own header argues for.

**1. `0x617` gets its own 1.0 s freshness window**; every other signal stays on
`fresh_us` (0.5 s). `gi_config_t.fault_fresh_us`, traced by
`config_vs_spec.py` to spec 7's "Freshness" paragraph.

With one shared window the *slowest* signal set the device's whole tolerance of
a brief bus dropout. `0x617` runs at 4 Hz, so after a glitch it is absent for
the glitch plus up to 250 ms either side — and a dropout as short as **300 ms**
latched the inhibit off until the next key cycle *and blamed `0x617` for it*.
The old `bus-glitch-short` golden recorded exactly that abort; it now rides
through, which is what that scenario should always have shown.

The evidence rule did not save it, and the reason is worth keeping: on the
return `0x051` comes back within 20 ms while `0x617` can take another 250, so
there really is a window where `0x617` is stale *with a live bus to prove it*.
The rule is working correctly; the window was simply too narrow for the signal.

**2. The GENE family quiet together is trip 3, not a stale `0x054`.**
Implemented by checking `0x471` before `0x054` — the ordering *is* the rule.

Both frames come from the same module at ~100 Hz, so when the inverter drops
they expire within a tick of each other and **whichever test ran first won**.
The reported reason therefore depended on nothing but which frame happened to
arrive last: the two identical end-of-drive events in `replay-rekey-long`
reported one each, from the same capture, for the same physical event. The
first is now `a=4` like the second.

**Neither existing scenario constrained the order, which is why this was
invisible.** `inverter-lost` sends `0x471` and no `0x054` at all, so trip 5
cannot fire in it; `stale-rpm-once-heard` sends `0x054` and no `0x471`, so
trip 3 cannot fire in it. Each tested one trip with the other *structurally
unreachable*, and both passed under either ordering. That is the shape to watch
for: two scenarios that look like they cover a pair of rules, neither of which
can observe the interaction.

**3. The SoC debounce is 5 consecutive valid readings**, now stated in spec
6.2 rather than living only in code. **No new scenario** —
`low-soc-debounce` already pins all four parts of the 12.4 row, including that
a reading at or above the threshold restarts the count. What changed is that
`config_vs_spec.py` can trace the number; it had spent a day honestly reported
as CODE-ONLY.

### The other eight goldens

Five of them (`arm-gate-order-rpm-first`, `gate-contactors-open-now`,
`gate-needs-fresh-shift`, `soc-never-closed-never-live`, `rearm-after-disarm`)
changed for one reason: they had been reporting **`no fresh 0x617`** as the arm
block, and with the wider window the gate now gets past it and names the
condition the scenario is actually about — `gate-contactors-open-now` says
"main contactors not closed", `rearm-after-disarm` says "no fresh 0x639".

**Those five were passing while demonstrating the wrong blocker.** A golden
records what happened, not what the scenario meant, so a scenario can sit green
for weeks proving something other than its name. Worth remembering the next
time a gate scenario looks fine.

`keyon-clear-then-gene-late` is ruling 2 again (`a=11` to `a=4`).
`stale-fault-aborts` and `replay-rekey-short` are ruling 1's timing moving out
by the extra half second — in `replay-rekey-short` the device now stays live
through what used to be an abort at 23.017 s and trips at 25.783 s instead.
(That fixture, cut from `vtrux_20260403_194203_T2`, is `replay-bench-frame-loss`
since 2026-10-31; `replay-rekey-short` now has a different source. See "The
three spec 7.1 replays".)

### The five new scenarios

| Scenario | Pins |
|---|---|
| `bus-dropout-450-fault-aligned` | a 450 ms dropout with `0x617` at its kindest phase rides through — the control |
| `bus-dropout-450-fault-worst-phase` | the same dropout with `0x617` 240 ms adrift at **both** ends (~930 ms absent) still rides through |
| `bus-dropout-600-reports-link` | a 600 ms dropout reports **trip 2, bus lost** — never a stale `0x617`, even though `0x617` is stale by its own window |
| `gene-family-quiet-together` | both GENE frames stop together → trip 3 |
| `gene-rpm-stale-while-fb-fresh` | `0x054` alone stops, `0x471` still running → trip 5 |

`bus-dropout-450-fault-worst-phase` sits **70 ms inside** the 1.0 s window and
that is the design margin, not slack: spec 7 bounds the ride-through by
`0x051`'s own 0.5 s window, so it is meant to be tight. If either number moves,
this is the scenario that should fail first.

## Findings

Both were produced by this harness on its first run. Both are **pre-refactor
behaviour, faithfully preserved** — neither is damage from the core split —
and both are recorded as goldens rather than fixed, because the spec is the
source of truth and a behaviour change belongs there first.

**1. The arm gate's "generator already running" check is arrival-order
dependent.** `arm-gate-order-rpm-first` and `arm-gate-order-cmd-first` differ
by one microsecond in whether 0x051 or 0x054 lands first. Rpm-first blocks
correctly and never transmits. Cmd-first finds `have_rpm` still false, skips
the check, goes live, and transmits ~16 zero-torque frames at a generator
turning 800 rpm before the 0.3 s runtime debounce ends the run. The check
exists because "taking over a loaded generator and commanding zero sheds the
engine's whole load in one frame".

**Severity is lower than that reads, measured after the fact.** In 21,925 real
frames with the generator at >=300 rpm, `gen_rpm_ref` was never the engine-off
null and torque was never zero — so the gate's two `0x051`-based checks, which
can never be skipped, already cover the loaded case. The synthesised
combination occurs 8 times in 39,718 co-observed frames across 150 logs, over
a 73 ms engine coast-down where the VCM has already commanded zero, and going
live there is correct. Real gap, no observed hazard.

**2. A latched section 6 disable freezes `inhibit_live` at true.**
`disable-freezes-live-flag`. Transmission stops correctly, but the interlock
block is guarded by `mode == INHIBIT && !disabled`, so once disabled nothing
clears the flag and the worker never reaches its OFF branch. `diag_flags` bit5
and the JSON then claim a live inhibit on a device that is latched off. Same
defect class as the disarm bug fixed by hand earlier the same day.

## Regenerating the real-capture replays

`scenarios/` is gitignored — the replays are 25k–127k lines each. The goldens
are committed (summary only; TX lines are filtered, since `FINAL` already
carries `tx_ok`/`tx_fail`/`ctr_ok`/`ctr_bad`). To rebuild the inputs:

**The scenarios are NOT tracked in git, and that let a stimulus change go
unnoticed.** On 2026-09-30 six replay goldens failed on a clean checkout: canre's
BUSMASTER parser was fixed on 2026-09-27 (`_DATA_RE` could not match a negative
timestamp component, so lines the Android logger wrote with a pre-origin offset
were dropped silently -- 4.8 M lines, 0.203 %, across 1,715 corpus files, worst
single file 44 %), and rebuilding the replays therefore produced a different
stimulus from the same log. The suite was green on scenarios generated before the
fix, so nothing complained. `replay_stimulus_delta.py` is what makes that
visible; the goldens were re-blessed on 2026-09-30 after checking that **no
scenario gains or loses a decision event** -- seven are pure timestamp shifts and
`replay-shutdown-at-keyon` reorders two same-microsecond events without adding or
dropping any.

All five captures are copied into the project folder so this suite has one
stable source instead of reaching into the Android auto-capture store. They
are described in `projects/vtrux/logs/README.md` there. The copy is not
ceremony: the original `replay-T20-drive` fixture broke precisely because its
source moved out from under the suite.

**`make_scenarios.py` DOES NOT WRITE THESE EIGHT.** It generates the synthetic
scenarios only; the `replay-*` files come from the table below and from nowhere
else. Running `make_scenarios.py` and counting `scenarios/*.scn` therefore gives
a total that includes whatever `replay-*` files were already on disk, however
old they are — which reads as a freshly regenerated set and is not one. *Spelled
out 2026-10-04 after exactly that: a session regenerated the synthetics, saw the
file count reach the number it expected, carried the eight 2026-09-25 replays to
another machine unchanged, and read the resulting six `[STIM ]` failures as the
goldens having gone stale. The pin was right and the scenarios were old. A total
that reconciles is not evidence that the population is what you think it is.*

**The project folder is machine-specific, so set `$REVERSE_IT_DIR` first.**
Each machine has it wherever its SeaDrive or Seafile client syncs it, and each
worktree's `local-paths.md` records the value. `from_capture.py` has no default for it: with
`$REVERSE_IT_DIR` unset and no `--project-dir`, it refuses by name rather than
letting the import fail as `No module named canre`, which points at Python
instead of at the setting.

```sh
export REVERSE_IT_DIR=/path/to/reverse-it   # this machine's reverse-it root (local-paths.md)
L=$REVERSE_IT_DIR/projects/vtrux/logs
python3 from_capture.py $L/vtrux_20260719_190019_T4.log --channel 2 --at 0 --for 220 \
        --out scenarios/replay-genrun-stop.scn
python3 from_capture.py $L/vtrux_20260323_220148_T0.log --channel 1 --at 0 --for 300 \
        --out scenarios/replay-healthy-engine-off.scn
python3 from_capture.py $L/generator-on-then-off.log --channel 3 --at 0 --for 64 \
        --out scenarios/replay-mmode-genstart.scn
python3 from_capture.py $L/vtrux_20260714_112312_T2.log --channel 2 --at 0 --for 225 \
        --out scenarios/replay-shutdown-at-keyon.scn \
        --note 'spec 7.1 key-ON case of trip 3 (decision 2, 2026-09-26): live at 16.2 s, inverter lost 21.0 s latched, cleared at 49.1 s. Do NOT narrow this window: replay-inverter-lost-keyon starts at 20.5 s and misses the event entirely.'
python3 from_capture.py $L/vtrux_20260802_123318_T0.log --channel 2 --at 0 --for 161 \
        --out scenarios/replay-bus-sleeps.scn
python3 from_capture.py $L/vtrux_crankover_bug_investigation.log --channel 2 --at 0 --for 240 \
        --out scenarios/replay-rekey-short.scn
python3 from_capture.py $REVERSE_IT_DIR/android-app/notes/artifacts/vtrux_bench_replay_captures/20260403/vtrux_20260403_194203_T2.log \
        --channel 2 --at 0 --for 176 --out scenarios/replay-bench-frame-loss.scn
# (vtrux_20260403_194203_T2.log left projects/vtrux/logs on 2026-11-28, owner: "lets quarantine
# it with the others"; the quarantine folder's copy is byte-identical and now the only one)
python3 from_capture.py $L/vtrux_20260513_174225_T4.log --channel 57 --at 0 --for 224 \
        --out scenarios/replay-rekey-long.scn
python3 from_capture.py $L/vtrux_20260714_112312_T2.log --channel 2 --at 20.5 --for 7.7 \
        --out scenarios/replay-inverter-lost-keyon.scn
```

**A `--note` here must be mirrored in `replay_stimulus_delta.py`'s `REPLAYS`
table.** `from_capture.py` writes it into the scenario as a `# COVERAGE:` block
precisely because a `.scn` is generated and gitignored, so the note in this README
does not travel with it. The regeneration table omitted the note until 2026-10-02
and `replay-shutdown-at-keyon` had been rebuilt without its "do NOT narrow this
window" warning -- and `scenarios/_pre_regen/` shows it had already been lost
before that, so nothing had carried it for some time. The stimulus pin is what
surfaced it, and the `[note  ]` severity exists so the next one is visible without
being a suite failure.

**`--channel` is not optional, and every window above is one epoch.** Both
were added 2026-09-20 with spec 7.1, and two of the five original commands
were wrong:

- `replay-bus-sleeps` ran `--for 297` over a capture with **three** epochs and
  a channel shuffle — the powertrain bus moves from channel 2 to channel 7
  mid-file — so it spliced separate recording windows into one stream.
  Windowing it to epoch 1 changes no decision (it aborts at 11.67 s either
  way, long before the first epoch break), but the old fixture was built the
  exact way the section above warns against.
- all five took every channel, which on a merged capture means taking frames
  the device could never have seen on one wire.

Channel numbers come from `bus_epochs.py` and are **per capture** — note that
`replay-rekey-long`'s powertrain bus is channel **57**. Never carry a channel
number from one capture to another.

`--scan` finds key-on candidates in a capture you want to add. Two
corpus-wide selectors live in
`projects/vtrux/notes/artifacts/gen-inhibit/`: `shutdown_and_wake_scan.py`
found `replay-shutdown-at-keyon` (which since decision 2 also carries the
real-traffic cover for the key-ON case of section 7 trip 3 — see below) and
`replay-bus-sleeps`, and
`replay_candidate_scan.py` found `replay-genrun-stop`.

**Check a candidate's provenance before you adopt it.** A capture recorded
with test equipment inline on the bus looks exactly like an ordinary drive,
and one such capture was in this suite for a day before it was caught. The
known rig dates are listed in the repo's `data-sources.md`.

**Check its epoch structure too, and never feed a whole multi-epoch file to
`from_capture.py`.** An Android `.log` can hold several *disjoint* recording
windows: the logger drops, reconnects, and the same physical wire comes back
under a **different channel number**. One capture in the corpus reconnects
seven times in 300 s. Splicing those windows into one stream injects
bus-losses the truck never had and invents inverter silences that were only
the logger being away -- a 255 s "inverter lost" gap was manufactured exactly
this way, and two proposed fixtures were sourced from it before it was caught.

Run `projects/vtrux/notes/artifacts/gen-inhibit/bus_epochs.py <capture>`
first. It prints each epoch, names each channel's physical bus from anchor
content, and flags both channel shuffles and channels carrying more than one
bus. Then set `--at`/`--for` to sit **inside a single epoch**. Worked example:
`replay-bench-frame-loss` uses `vtrux_20260403_194203_T2` epoch 1 only
(0-176.44 s), because that file has a 7.7 s total-bus dropout at
176.44-184.22 s which would otherwise replay as a bus-loss. That capture is a
bench replay, so the dropout is its replayer's, not a logger's on the truck;
the rule holds for any capture.

## `invariants.py` -- the rules as properties, not as blessed traces (E2, D9)

```sh
python3 invariants.py        # every scenario, no golden involved
python3 invariants.py -v
python3 invariants.py --selftest   # the trace walker on hand-made traces
```

**No diag misfit, on any trace** (spec 12.3 item 2, stage (b) batch 2, 2026-11-23).
Every `!! DIAG MISFIT`, `!! DIAG UNPACKABLE` or `!! DIAG PACKER NOT WRAPPED` line
`host_runner` prints fails the trace. The walker reads them for `fuzz_sequences.py`'s
randomised sequences too. `--selftest` has a misfit, a refused table entry and an
unwrapped build each failing an otherwise good trace; the end-to-end can-fail (a core
copy with a field planted out of range) is `../diag_host/test_diag_host.py`.

**Frames sharing a timestamp are paired one per reply** (2026-10-31). The
trace does not echo received frames, so `invariants.py` walks the scenario's
`0x051` list beside it. A real capture can stamp two `0x051` at the same
microsecond (`replay-rekey-short` does at 131.236 s), and the walker used to
deliver both before judging the first reply, so it reported a wrong counter and
two replies for one frame against a device answering each in turn, as spec 4
asks. Now a frame at a reply's own timestamp is delivered just before it, one
each, in order, never matched on the reply's counter. `--selftest` has the
batched pair, the old rule failing it as a control, and four cases that must
still be violations.

**Why it exists, in one number.** Four rounds of mutation testing have been run
against this component. Of the mutations that were caught, *every single one was
caught by the goldens* — never by an invariant, never by E1 — and **six of them
by exactly one golden each**: B0 held at `0x08`, the error-rate boundary, the
gate's `rpm_ref` check, the short-DLC abort, the `mainc`-12 pair, and the gate's
fault check. When a rule's only witness is a single trace, the distance between
"correct" and "unchecked" is one `--bless`.

So the same rules are stated as properties over every trace of every scenario:
spec 4's frame shape (DLC 6, B0 `0x08`, torque `00 80`, the stolen counter, one
reply per received frame) and every term that gates transmission (live, no
section 6 release, no section 7 abort, not suppressed, key on and fresh, mode 3),
plus "a latch clears only on a `KEY_CLEAR` or a mode change". 91,891 inhibit
frames are checked across 65 scenarios.

**Verified against deliberate breakage, with the goldens excluded**: B0
mirrored, the counter not stolen, non-zero torque, transmitting while suppressed,
transmitting with the key gate closed — all five caught by `invariants.py` alone.

### One subtlety worth reading before changing it

A transmit is judged against the state **before and at** its own timestamp, and
a term counts as violated only if it forbids transmission in *both*.
`host_runner` prints the TX line during dispatch and the STATE line after, so
neither state alone is the one that authorised the frame:

- the 6.3 suppression is recomputed from the arriving frame, so a frame that
  *lifts* it transmits legitimately while the preceding state still reads
  `susp=1` — using the pre-state alone reported `shutdown-suppress` as a
  violation;
- a failed transmit latches an abort *as a consequence* of transmitting, so the
  same-timestamp state reads `latched=1` on a frame that was authorised when it
  went out — using the post-state alone would flag every `tx-fail` scenario.

Deliberately **not** asserted here: anything depending on a threshold's exact
position or on timing — the debounce lengths, the freshness window, the
error-rate limit. Those would mean encoding the same constants twice and calling
the agreement a test.

## `fuzz_sequences.py` -- the invariants against sequences nobody wrote

Spec 12.4 row 21 asks for the golden-independent invariants over *every trace*
**and a randomised sequence**. `invariants.py` is the first half; this is the
second. Same properties, applied to seeded random input, so a failure is
replayable byte for byte (`--replay`).

**Its first version was dead and reported success.** It printed the number of
`0x051` frames the *scenario* contained -- a property of the generator, not of
the device -- and ran 30 sequences past a core deliberately rebuilt to transmit
the VCM's `0x10` shutdown value while reporting zero violations. The device had
never gone live: the six spec 7 arm-gate conditions are a conjunction, and
uniformly random payloads almost never satisfy all of them at the same instant,
so every property about a transmitted frame was checked against no transmitted
frames. `invariants.py` catches that same break on the same tree, in one
scenario.

Two things came out of that, both load-bearing:

- **The number reported is frames TRANSMITTED**, and a run where too few
  sequences went live is a **failure**, not a pass (floor = `checked // 4`).
  This is the per-case lesson the hand-written scenarios learned one at a time
  -- "no probe was queued, so this case checked the offset zero times" --
  applied once, in a place where it cannot be forgotten again.
- **Three sequences in four are biased toward a live device**; the fourth is
  left unbiased so the gate's own refusal paths and OFF/OBSERVE still get
  covered. Biasing is not a weakening: without it the run fuzzes the arm gate's
  refusal over and over and never reaches the decision logic behind it.

**And the negative control needed a third B0 value before it worked at all.**
With the generator sending only `0x08` and `0x10`, a core rebuilt to mirror B0
from the VCM is *equivalent*: `0x10` triggers spec 6.3 suppression, so the
device stops transmitting and the mirrored value can never reach the wire. The
sane payloads now include B0 values that are neither, and the control fires on
14 of 30 sequences. **A mutation that cannot be observed is not evidence that
the rule holds.**

Current: 200 sequences, 13,219 transmitted inhibit frames, 0 violations.

## `passive_diff.py` -- the first check with no golden (spec 3.1, review D9)

`run_tests.py` is a REGRESSION harness. It pins each trace against a recorded
copy of itself, so a rule that is wrong in the code is wrong in the golden too
and stays green for ever. Its own header says as much. That is not a
hypothetical: four defects this month were found by a person reading a diff
rather than by the suite --

- `arm-gate-generator-running`'s header and golden disagreed for five days;
- four `soc-*` scenarios silently stopped going live when `0x617`/`0x639`
  became gate conditions, and would have blessed cleanly as "never live";
- a new directive keyword sorted itself ahead of the opening `mode` line and
  delayed arming from 0 s to 3 s, with the scenario still passing;
- and two shim defects the suite cannot see at all, because it compiles only
  the core.

`passive_diff.py` is the other kind of check. It runs every scenario twice
against the SAME build -- once in INHIBIT, once in PASSIVE -- and asserts a
property the spec states: that the two decide identically and differ only at
the moment of transmission. There is nothing to bless, so it cannot be blessed
into agreement.

```sh
python3 passive_diff.py          # every scenario
python3 passive_diff.py -v       # with the per-scenario counts
```

It checks that the decision sequences are byte-identical, that PASSIVE emits
**no** `0x051` at all, that PASSIVE's would-transmit count equals INHIBIT's
transmit count since its last arm exactly (since 2026-10-12: spec 3.1 rule 2 resets
the count on every arm, so the whole-trace total read every re-arm scenario as a
difference on `dace947`), and that the `emit_refused` tripwire is clear in both.
The transmission-counting FINAL fields are excluded from the comparison, since
those are precisely what spec 3.1 exempts, and are checked separately.

**The one permitted divergence** is spec 3.1's own: trip 7 is unreachable in
PASSIVE, because a transmit that never happens cannot fail. A scenario that
drives it is compared only up to the instant INHIBIT's trip fires. That is
detected from the trace (INHIBIT emitted an `EV TX_FAIL`) rather than from a
list of names, so a new trip-7 scenario is covered without anyone remembering.

**It was checked against a deliberate break before being trusted.** Removing
the `return` that stops PASSIVE reaching `build_inhibit()` made it fail 47 of
55 scenarios, reporting `emit_refused=199` -- and the choke-point guard in
`emit()` meant not one frame reached the wire even then. A check nobody has
seen fail is not yet a check.

## The key train, and why every scenario has one (spec 7.1)

Since 2026-09-20 the core will not transmit unless `0x592` B0 bit 4 reads on
and is fresh, and **never-seen reads off**. A scenario with no `0x592` in it
therefore transmits nothing — it stops testing what it was written for and
starts testing the key gate.

So `make_scenarios.py` injects a 10 Hz key-ON train spanning each scenario's
traffic, unless the scenario passes `autokey=False` and builds its own. The
generated `.scn` says which it got, in a `# KEY:` header line. Two synthetics
opt out because the key must go away *with* the bus: `bus-loss-latches` and
`bus-glitch-short`. A key train that outlives the VCM's own `0x051` is a bus
the truck cannot produce — `0x592` comes from the VCM, and the VCM is the
thing that just went away.

## The contactor train, and why every scenario has one too (review A1)

The same trap, one rule later. Since 2026-09-24 the core will not go live until
`0x440 bcm_mainc_stat` has read 11 `MAIN_PN_CLOSED_DRIVE` or 12
`MAIN_P_CLOSED_CHARGE` **and** an `0x411` has arrived since (spec 6.2's
SoC-valid marker, spec 7 condition 2). A scenario with no `0x440` therefore
transmits nothing.

So `make_scenarios.py` also injects a 20 Hz `0x440` closed train spanning each
scenario's traffic, plus a 20 Hz healthy `0x411` train, unless the scenario
passes `autobms=False`. The generated `.scn` records it in a `# BMS:` header
line. `bus-loss-latches` and `bus-glitch-short` opt out for the same reason they
opt out of the key train — a pulled connector takes the BMS with it — and the
four `soc-*` scenarios opt out because the marker is the thing under test.

**The `0x411` train is withheld from any scenario that sends `0x411` itself**,
and that is not a nicety: `low-soc-debounce` counts *consecutive* sub-threshold
readings, so a competing healthy train at 20 Hz would reset the count every
50 ms and the release could never latch. A scenario that owns `0x411` is then
responsible for keeping it fresh for as long as it wants the marker to hold,
which its trace shows.

Two things worth knowing about the injection's side effects:

- **Every scenario now shows one extra gate line** — `block=SoC not yet valid
  (contactors)` for the loop iteration before going live, because `0x051`
  arrives before `0x440`/`0x411`. 18 of the 39 pre-A1 goldens changed by exactly
  that and nothing else.
- **The added frames re-time the tick grid**, since `host_runner` ticks once per
  loop iteration. That is what surfaced `arm-gate-generator-running`'s wrong
  golden (below) and is the same hazard `_frame_span()` documents.

The four `soc-*` scenarios are review A1's assertions:

| scenario | what it pins |
|---|---|
| `soc-wake-transient-ignored` | a BMS wake reading of 18.77 % against a real 24.41 % latches **nothing**, because the contactors have not closed |
| `soc-low-after-close` | the same readings *after* the close **do** latch — the release is still reachable |
| `soc-never-closed-never-live` | contactors never closed: never live, `tx_ok=0`, no abort. "Not ready", not a fault |
| `soc-marker-clears-on-bms-sleep` | the staleness half, and that the marker clearing does **not** end a live inhibit (that is trip 5) |

### `arm-gate-generator-running` had the wrong behaviour blessed into it

Found 2026-09-24, by A1 rather than by anyone looking. The scenario's header
says *"blocked on generator running — a block, not an abort"*; its golden showed
it going **live** and then aborting on engine-turning, with 16 transmits. The
gate's `0x054` check is skipped when `0x051` arrives first (finding 1,
`arm-gate-order-cmd-first`), and at a shared timestamp that is what happened.
A1's extra gate condition delays the gate past `0x054`'s arrival, so the
intended behaviour now appears.

**The fragility is unchanged** — A1 moved this scenario to the other side of it,
it did not fix it. And the lesson is the one `run_tests.py`'s own header states:
a wrong rule blessed into a golden stays green forever. This is the second
instance in two days, and it is the argument for the golden-independent
invariant checker (review D9/E2): **a scenario's header and its golden
disagreed, and only a rule change unrelated to either of them noticed.**

The six `key-*` scenarios are the spec 7.1 assertions themselves:

| scenario | what it pins |
|---|---|
| `key-arms-while-off` | arming is **not** gated — `live=1` with `tx_ok=0` |
| `key-never-seen` | no `0x592` at all: arms, transmits nothing (fail-closed) |
| `key-gates-tx` | transmission stops and resumes on the key, no abort, no latch clear |
| `key-on-clears-abort` | the end-of-drive story: latch, key-on, `fb_ever` reset, live again |
| `key-on-clears-disable` | a key-on clears the **section 6** latch too |
| `key-stale-not-keyoff` | a stale key gates transmission but clears nothing |

## Real-capture replays

Nine replays. The five below were the original set; `replay-rekey-short`,
`replay-rekey-long` and `replay-inverter-lost-keyon` were added for spec 7.1
and are described after them, with `replay-shutdown-at-keyon`. The ninth,
`replay-bench-frame-loss`, is a bench replay kept as the frame-loss fixture,
and comes last.

**`replay-genrun-stop`** — 220 s, 93,150 frames, SoC 77.2 %, and the only
replay that shows the arm gate both holding and releasing:

| t | event | device |
|---|---|---|
| 0.007 s | generator already turning at 735 rpm | blocked, `generator running` |
| 0.007–92.058 s | generator runs, 1,676 rpm peak | **transmits nothing** |
| **92.058 s** | generator stops | goes live in the same tick |
| 92.058–220.476 s | engine off, SoC 77 % | 12,779 transmits, 0 failures |
| 220.476 s | capture ends | bus-loss abort on the trailing silence |

21,982 counter steals, `ctr_bad=0`. This is the fixture that says the gate is
not one-way: it holds the device off for 92 s of real generator operation and
then arms itself on the real stop, with no synthetic directive anywhere in
the trace but the initial mode set.

**It replaces `replay-T20-drive`, removed 2026-09-20.** That fixture's source
was `vtrux_20260617_193900_T20`, from the session where the `generator_runner`
laptop bridge was inline on the bus; the user ruled those captures out as test
data. Its role was *generator running plus SoC below the 21 % floor*, and
**that combination does not exist anywhere else in the corpus** — all 26
captures with both properties are from the 2026-06-17/18 rig window
(`projects/vtrux/notes/artifacts/gen-inhibit/replay_candidate_scan.py`). So
the replacement keeps the generator-running block against real traffic and
gives up the low-SoC latch, which `low-soc-debounce` already asserts
synthetically. The low-SoC latch is **not exercised against real traffic at
all**, and the one apparent exception was withdrawn on 2026-09-24. When
`replay-rekey-long` was added for spec 7.1 it appeared to restore the cover by
carrying a pack at 18.77 %, latching `low_soc` at 202.47 s. Review A1 showed
that reading was the BMS wake transient -- the pack was really at 24.41 % --
so the fixture was pinning a false release, and under the spec 6.2 SoC-valid
marker it correctly latches nothing. The cover it seemed to give was never
real. `low-soc-debounce` and `soc-low-after-close` assert the latch
synthetically; nothing asserts it on real traffic.

**`replay-healthy-engine-off`** — 300 s, 127,082 frames, engine off at SoC
84.6 %. Live at 7 ms, **held the whole capture**, 29,990 transmits, zero
aborts. This is the one that says the §7 trip set is not hair-triggered
against real traffic.

**`replay-mmode-genstart`** — `generator-on-then-off.log`, channel 3 (the
powertrain bus), 0–64 s, 26,530 frames, and the most complete end-to-end story
in the corpus. The driver engages M mode and the generator actually starts:

| t | event | device |
|---|---|---|
| 0 s | engine off, key off, SoC 43.3 % | blocked: `no fresh 0x617`, then `SoC not yet valid (contactors)` from 0.060 s |
| 8.336 s | key on | still blocked on the contactors |
| 9.588 s | `bcm_mainc_stat` -> 11 | SoC-valid marker set |
| **9.600 s** | — | **goes live**; first inhibit 9.605 s |
| 9.600–39.080 s | normal driving, shifter P/R/N/D | 2,947 inhibit transmits |
| **39.080 s** | `shift_lever_pos` -> 4 (**M mode**) | latches `m_mode`, `inhibit_live` clears, transmission stops |
| 46.4 s | **generator cranks and runs** | silent |
| 53.2 s | M mode released | latch **holds** |
| 54.4 s | engine coasts down | silent |
| 62.312 s | key off | latch holds |

**Zero transmits after the latch** — last at 39.075 s, latch at 39.080 s.

**Rebuilt from its source on 2026-10-31** (user, through the reviewer). Until
then it was cut from `vtrux_20260322_165622_T1`, channel 1, which is the `:vtrux`
app's recording of a desktop replay of this log's powertrain bus, not a truck
capture (`android-app/notes/artifacts/vtrux_bench_replay_captures/README.md` in
the project folder, quarantined 2026-10-30). Aligned by payload, it was the
source's channel 3 frame for frame, offset -0.005 s. `generator-on-then-off.log`
is a desktop Kvaser capture of the truck itself. The rebuild has 4 frames fewer
(`0x051` -2, `0x639` -2), and `replay_stimulus_delta.py` finds the same 20
decision events in the same order, timestamps only; `tx_ok` stays 2,947. The
table above was stale before the rebuild (it said live at 0.006 s and 3,905
transmits, against the old golden's 9.595 s and 2,947). The device column is now
read from the rebuilt golden and the full trace with its TX lines.
This exercises §6.1's entire purpose against a real event rather than a
synthetic one: the driver demanded the generator, the inhibitor stood down,
and the generator started. SoC rises 43.3 % -> 54.9 % across the capture,
which is the generator doing its job with the inhibitor out of the way.

## The three spec 7.1 replays

**`replay-rekey-long`** — `vtrux_20260513_174225_T4`, channel 57, 224 s,
88,551 frames, and the fixture that carries spec 7.1 end to end against real
traffic:

| t | event | device |
|---|---|---|
| 0.004 s | engine off, bus alive | live |
| 0.040 s | first `0x592`, key on | transmitting |
| **167.230 s** | **key off** | transmission stops in the same frame |
| **168.071 s** | `0x471` stops, 0.84 s later | `inverter lost`, **latched** |
| 202.254 s | **key on**, 34.2 s later | `KEY_CLEAR`, `fb_ever` reset, gate re-entered |
| 202.289–203.3 s | `0x411` returns reading **18.77 %** — the BMS wake transient, against a real 24.41 % | **ignored**: `0x440` still walking its close sequence, so the SoC-valid marker is clear |
| **203.459 s** | `bcm_mainc_stat` -> 11 `MAIN_PN_CLOSED_DRIVE` | marker set; first `0x411` after it 12 ms later |
| 203.471 s | — | **live again**, on the real 24.41 % |
| 220.279 s | key off again | transmission stops |
| 220.985 s | `0x471` stops | `inverter lost` latched, the ordinary end of a drive |

18,397 transmits, `ctr_bad=0`. Three things worth naming.

The inverter-lost trip firing 0.84 s after a key-off, on a healthy truck with
nothing wrong, **is** finding 3 — and the key-on clearing it is the fix,
measured rather than argued.

**This capture is the regression test for review A1**, and the rows above are
the change. Until 2026-09-24 it went live the instant the key came back and
latched `low_soc` 217 ms later on the 18.77 % wake reading, losing the rest of
the drive; the golden blessed that. The new behaviour was predicted from the
capture before the rule was written —
`projects/vtrux/notes/artifacts/gen-inhibit/contactor_state_check.py` replays
the marker rule over it — so the golden is not a reading of the
implementation's own output.

**It no longer provides real-traffic cover for the low-SoC latch**, and it
never really did: what it was pinning was a false release. See the withdrawal
above.

**`replay-inverter-lost-keyon`** — `vtrux_20260714_112312_T2`, channel 2,
20.5–28.2 s, 2,673 frames. **Must never go live**: the window starts after the
contactors opened at 20.1 s, so HV is down throughout it (spec 7.1, changed
2026-09-26 by decision 2; it previously read "must still trip").

It is kept, and its value is now the opposite of what was intended: it pins that
the arm gate **refuses** with the contactors open. The key-ON trip-3 cover it was
originally meant to provide comes from `replay-shutdown-at-keyon` instead, which
contains the same event with the live window included.

**Since review A1 (2026-09-24) it does not go live, and so does not trip.**
`0x440 bcm_mainc_stat` reads **14 `ALL_OPEN_SHUTDOWN` on all 154 frames** of
this window — and before it — so the spec 6.2 SoC-valid marker is never set and
arm-gate condition 2 never passes. It now transmits nothing (`tx_ok=0`) and
blocks on `SoC not yet valid (contactors)`. That is the rule working: with the
main contactors open the HV inverter cannot crank the engine, so there is
nothing to inhibit. It used to show 41 transmits and then a latched
`inverter lost`.

**The consequence is a real loss of coverage, not a formality.** Checked across
the whole clean corpus rather than inferred from this one window
(`projects/vtrux/notes/artifacts/gen-inhibit/inverter_lost_contactor_sweep.py`,
`keyon_inverter_loss_contactors.py`): all five key-ON events in this capture
have the contactors open throughout, and of the 27 inverter-lost events
`inverter_lost_prevalence.py` found in clean captures, **0 have the contactors
closed inside the gap**. So no clean capture offers a replacement **inside a 0x10
episode**, which is what that sweep was looking for.

**Superseded 2026-09-26 (decision 2, user): the real-traffic cover exists, in
the same capture, and was missed because the search was framed too narrowly.**
`replay-shutdown-at-keyon` replays the whole 0–225 s window of
`vtrux_20260714_112312_T2` and shows the key-ON inverter loss end to end: live
at 16.2 s with the contactors reading 12 and the key on, the BMS opening the
contactors at 20.1 s, the device staying live, the inverter dropping, and a
latched `inverter lost` at **21.0 s** — cleared by the key cycle at 49.1 s.

The sweep above was not wrong; it answered a narrower question. It asked whether
any clean capture had the contactors **closed inside the inverter-loss gap**, and
none does. What matters for trip 3 is whether the device was **live when the
inverter dropped**, and liveness is not retracted when the contactors open — a
point this file already makes two paragraphs down. `replay-inverter-lost-keyon`
misses it only because its window starts at 20.5 s, after HV was already down.

So the key-ON case of trip 3 has **real-traffic cover**, and no doctored capture
is to be built. `replay-shutdown-at-keyon` is load-bearing for spec 7.1 now, not
merely a long replay.

Read that sweep carefully in one respect: contactors open during the gap does
**not** mean the trip is dead. Liveness is not retracted when the contactors
open, so every key-OFF end-of-drive event still fires it — which is exactly
what `replay-rekey-long` shows at 220.985 s. What is gone is the key-ON case.

Why every one of those events has the pack disconnected is **an open question
put to the user on 2026-09-24 and not answered**; nothing here should be read as
a claim about its cause.

**`replay-rekey-short`** — `vtrux_crankover_bug_investigation` (2026-05-03),
channel 2, 0–240 s, 91,915 frames. One epoch, 0–239.68 s, with the powertrain on
channel 2 throughout (`bus_epochs.py`). Four key-ons and four key-offs, so three
key cycles, the key off for 23.5, 8.5 and 16.1 s. It is the only fixture that
exercises rule 2 repeatedly, and the generator inverter (`0x054`) is on the
bus, so its silence at a key-off counts (spec 7.1's fixture row):

| key off | last `0x054` | `0x471` stops: `inverter lost`, **latched** | key on: `KEY_CLEAR`, `fb_ever` reset | live again |
|---|---|---|---|---|
| — | — | — | 3.862 s (the first) | 5.135 s |
| 50.328 s | +0.247 s | 51.085 s | **73.832 s** | 75.069 s |
| 132.848 s | +0.248 s | 133.596 s | **141.349 s** | 142.617 s |
| 181.147 s | +0.254 s | 181.898 s | **197.261 s** | 198.468 s |
| 224.171 s | +0.248 s | 224.928 s | — | capture ends latched |

`0x054` has no other gap over 0.5 s, and comes back 0.73–0.80 s after each
key-on. After each `KEY_CLEAR` the gate waits for the contactors: the SoC-valid
marker sets 1.19–1.26 s after the key-on, and the device goes live 12.7–14.6 ms
after that. So a latch shows on cycle 2, and on cycles 3 and 4, and each one is
cleared by the next key-on.

16,718 inhibit transmits, `ctr_bad=0`, and **none while the key reads 0**: each
cycle's last transmit is in the key-off tick itself.

**Source replaced 2026-10-31** (user, spec 7.1). Until then this fixture was
cut from `vtrux_20260403_194203_T2`, a bench replay whose three key cycles were
the replayer looping one. That capture is `replay-bench-frame-loss` now, below.

## The bench replay kept for frame loss

**`replay-bench-frame-loss`** — `vtrux_20260403_194203_T2`, channel 2, epoch 1
only (0–176.44 s), 41,114 frames. **Not a truck capture.** It is the `:vtrux`
app's recording of a desktop replayer looping `generator-on-then-off.log`, all
three buses merged onto one channel (`android-app/notes/artifacts/vtrux_bench_replay_captures/README.md`
in the project folder). Its three key cycles, each about 10.3 s down, are the
loop wrapping, not the truck re-keying. Until 2026-10-31 it was
`replay-rekey-short`; the golden is unchanged, renamed.

**It is the suite's only lossy capture, and that has to be read correctly.**
`ctr_bad=4363` against `ctr_ok=6121` — 42 % of the `0x051` counter steps are
not +1, `0x051` arrives at 59.6 Hz instead of 100, and `0x592` at 5.5 Hz
instead of 10. Both IDs are down by the same fraction, so frames were being
lost, not the source changing its rate. They were lost where the replayer's
transmit queue overflowed (spec 7.1, corrected 2026-10-31, user; this file
read it as a logger on the truck dropping frames). The visible consequence is
the key gate flapping several times a minute in the trace, from freshness
lapses with no change in the key's value.

Do not read that as truck behaviour. Measured across the fixture captures
(`projects/vtrux/notes/artifacts/gen-inhibit/key_cadence.py`), `0x592` runs at
**9.97–9.99 Hz with a maximum gap of 0.150 s** on every clean epoch (spec 7.1;
it read 0.117 s until 2026-10-31) — over three times inside the 0.5 s freshness
window, with zero gaps over it. Keeping it is deliberate: it is the only
fixture that says what the gate does under frame loss, and the answer is that
it degrades by transmitting less, never by transmitting wrongly.

Across the replays, `ctr_bad` is 0 in eight of the nine goldens. The one
exception is `replay-bench-frame-loss` (4,363, for the reason above).
`replay-bus-sleeps` had 1 until 2026-12-11: its one counter jump is the
first `0x051` after a 15.1 s gap, which spec 11 no longer counts (Q62, "a
counter jump in the first `0x051` after `0x051` was stale is not a missed
step"). The goldens of `bus-dropout-600-reports-link`, `bus-loss-latches`
and `rearm-after-abort` were re-blessed the same day for the same rule:
each has one jump, the first `0x051` after a gap of 0.62 s, 1.52 s and
3.02 s. Only `ctr_bad` changed, in the `0x7F2` frames and the `FINAL` line
(11 lines). (Until 2026-12-11 this line read "0 in seven of the nine
goldens", `replay-bus-sleeps` 1; until 2026-10-31, "+1 on every transition
in seven of the eight goldens", with only the frame-loss fixture excepted.)
