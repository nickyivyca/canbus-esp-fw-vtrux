# shared/models/fidelity/

The checks of the models against real captures. Results are in each model's doc,
by the model's commit. "Spec" is the charge-interposer spec; its section 9.1
"Simulator fidelity" says how close the models must be for that project.

| File | What |
|---|---|
| `run_checks.py` | runs every check from one clean commit and keeps the outputs in a folder |
| `check.py` | the fidelity checks `fid-startup-transient` (B1), `fid-stale-soc` (B2a), `fid-bms-reset` (B2b), `fid-hold-dither` (B3) and `fid-above-ceiling-start` (AC): one closed-loop session each, and two for B2b (a slow and a quick handle pull), judged against bands from the captures. Also `fid-full-charge-holds` (FH) and `fid-charge-permission` (CP): the charger with the loads, and the BMS, each alone, against the truck's figures at the top of a charge. `fid-hvil-timing` (HV): HVIL, EPO and the contactors at the end of a session, for each `shutdownSource`. `fid-wake-line` (WK): the charger's wake output, its control pilot and the BMS's silence at four kinds of ending, in closed loop. `fid-vcm-pages` (PG): the VCM's pages at each new command and at a session's end, in three closed-loop sessions. `fid-charge-done` (CD): when the BMS sets `bcm_chg_done`, with the truck's own current given to the BMS alone. `full_charge_holds()` gives a harness FH's answer |
| `check_events.py` | seven more, which `check.py` runs: `fid-bms-closing` (BC), how the BMS closes its contactors at a plug-in, that they stay open after a slow pull, that no fill value comes with them closed, and that the VCM asks for no charge before they close, at a replug too, in three closed-loop sessions, against every plug-in in the archive; `fid-bms-periods` (BP), the period of each of the BMS's frames in closed loop, and that they do not keep step with the VCM's, against every pinned charge; `fid-vcm-reaction` (ER), `fid-evap-ceiling` (EC), `fid-charger-dips` (DP) and `fid-charger-endings` (CE), each in closed loop, against the truck's figures at the same events of every pinned charge; and `fid-weakest-cell` (PK), the pack alone with the truck's current in two long holds |
| `events.py` | what they measure, on captures and models alike |
| `test_events.py` | tests of these two, with `--can-fail` |
| `mutations.py` | their can-fail: 143 changes to the models, each of which must fail its check |
| `reference.py` | measures the pinned captures. `--check` (`fid-reference`) compares them with each model's `reference.json`; `--write` writes those files, and `--write --only NAME` writes one capture's part |
| `records.py` | makes FH's, CP's, HV's, WK's, CD's, BP's, BC's, ER's, EC's, DP's, CE's and PK's figures from pinned extracts of the truck's logged data in reverse-it. `--check` (`fid-records`) compares them with each model's `records.json`; `--write` writes those files |
| `fits.py` | the captures that the models were fitted on. `--check` (`fid-fit-captures`) refuses one that is not its pin, and an extract that is not. It also makes the 60 s means that the fits read again from the pinned captures, and compares them |
| `fit_captures.json` | the pin of each of those captures. `<model>/fits.json` says which ones a model was fitted on |
| `test_fits.py` | tests of `fits.py`, with `--can-fail` |
| `measures.py` | one measure per behaviour, used on captures and models alike |
| `loop.py` | the truck and the charger in closed loop on a virtual clock |
| `captures.py` | the one reader of the captures, for the checks here and for a harness. See "The captures" |
| `pins.json` | the can-tools commit whose `canbench` reads the captures |
| `parallel.py` | runs independent sessions, mutants and tests side by side |
| `test_fidelity.py` | tests of all of the above, of the models' B1 to B3, AC, PG and charge-done behaviours and of the loads' steps, with `--can-fail` |
| `test_captures.py` | tests of `captures.py` on a small archive the test makes itself, with `--can-fail` |
| `gene_check.py` | the checks C1 to C9 of `gene/` and of the VCM's generator command against the truck captures, with `--can-fail`. It has no pass marks: no spec sets any yet |
| `gene_speed.py` | C6 and C7 of `gene_check.py`: the scale and the zero of the speed on `0x054`, and the zero of the VCM's speed reference on `0x051` |
| `test_gene.py` | tests of `gene/`, of the VCM's generator command and speed loop, and of the generator set, with `--can-fail` |
| `engine_check.py` | the checks E1 to E10 of `engine/` against the truck's captures, with `--can-fail`. It judges E2 to E8 by gen-inhibit's limits. E1 is a finding. E9's two and E10's are proposed values, our current selection (user, 2026-12-29, Q162 and Q173) |
| `fuel_state.py` | the share of the fuel and the state with extra fuel, told from the ECM's fuel flow. `engine_check.py` and `genset_check.py` drive the engine with it |
| `genset_check.py` | the checks G1 to G6 of the VCM's speed loop, the inverter and the engine together, with `--can-fail`. G5 runs the old smog script itself. `--only PART` runs one part. `../vcm/vcm.md` has G1, G2 and G4, and `../engine/engine.md` the others |
| `test_engine.py` | tests of `engine/` and of `fuel_state.py`, with no capture, with `--can-fail` |

Each model holds its own data: `<model>/pins.json` pins its captures, and
`<model>/reference.json` by its sha256. `<model>/reference.json` holds the
figures measured in the captures. The VCM's charge control has its own three:
`vcm/charge_pins.json`, `vcm/charge_reference.json` and `vcm/charge_records.json`. `<model>/records.json` holds figures from
logged data that is not a raw capture. `pins.json` pins it and its sources too.
`<model>/fits.json` names what the model was fitted on. Those captures have their
pins in `fit_captures.json`, because models share them.

    <python> -B shared/models/fidelity/run_checks.py --out <new folder>

`run_checks.py` runs from a clean commit only.

## The captures

The captures are not in this repo. `captures.py` reads them, and refuses one
that is not its pin.

- **A log that the CAN log archive holds** is read from the archive, as
  `canarchive://<vehicle>/<original log name>`. The server sends only the ids
  that the pin covers. No check reads a file of `CANLogs`.
- **A log that the archive does not hold** is read as a raw file from the
  reverse-it folder. `../gene/gene.md` and `../vcm/vcm.md` name theirs. The
  longest has 615 MB, and `gene_check.py` takes three to four minutes with it.

| A pin | Its sha256 is over | It covers |
|---|---|---|
| `frames` | the frame records as read: 24 bytes for each frame. The docstring of `captures.py` defines them | what `bus` and `ids` say: `all`, or one channel and the ids read |
| `file` | the file's bytes | the whole file |

A frames pin refuses a parse that has changed, not only a log that has.
Times are whole microseconds, as the archive holds them, and nothing is
rounded.

- **Nothing read is refused:** a pin that covers no frame, and a filter that
  leaves none. A new frames pin names, as `no_frame`, each id it covers that has
  no frame in the logs. Look at them before you commit the pin.
- **A cut last line is left out.** A logger that was stopped in the middle of a
  write leaves half a frame, for which the archive has no time. A new frames pin
  names each such log, as `cut`.
- **The frames come in the order of the log.** That is not always the order of
  time: `truck_real3.log` and `truck_nofuse_live1.log` each have one `0x051`
  frame earlier than the one before it. A check that needs time order must sort.

What a machine needs:

| | For |
|---|---|
| a Python with `numpy` and `cantools` | everything here, also a check that a harness calls |
| `pyarrow` | the archive |
| `CANARCHIVE_LOCAL` or `CANARCHIVE_SSH` | the way to the archive. can-tools' `canbench/archive/remote.py` describes both. Their values stay out of this repo |
| `CAN_TOOLS_DIR` | the can-tools clone. `captures.py --install` writes the pinned commit's `canbench` into `scratch/`, and `run_checks.py` does that itself |
| `REVERSE_IT_DIR` | the raw files, and the sources of `fid-records` and `fid-fit-captures` |
| `VTRUX_PUBLIC_REPO` | the vehicle DBCs |

**From a harness:**

```python
from vtrux_models.fidelity import captures
captures.use_canbench("<the harness's pins file>")   # its own can-tools pin
c = captures.read(name, pins["captures"][name])      # CaptureError if not its pin
bus, why = c.pt_bus()                                # the powertrain bus, by content
for t, channel, arb_id, data in c.frames(bus, {0x410}):
    ...
```

- `use_canbench()` takes the pins file of shared/tools R35. Without that call the
  first read takes the `pins.json` here. A `canbench` from any other place is
  refused, so one process has one `canbench`.
- `read(name, pin, ids)` keeps only those ids, after the check.
- `c.t0_us` is the time of the first record: UTC in microseconds from the
  archive.
- `captures.py --pin <logs> --ids "<hex ids>"` and `--pin-file <path>` print a new
  pin.

## Results

**Commit `f607e679`, 2026-12-31, on madhouse-debian:** the BMS wakes with its contactors open
and closes them as at the truck's plug-ins. After a replug the VCM starts the session 9.1 s
after the BMS's first frame. Source 14 is no cause of an ending any more (`../bms/bms.md`,
`../vcm/vcm.md`). Every check of `run_checks.py` ran, 33 of 33, and each exits 0. The run files
are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_f607e679/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-bms-closing` (BC), new | **PASS**, 10 bands | `fid-bms-closing.txt` |
| `fid-hvil-timing` (HV), without source 14 | **PASS**, 9 bands | `fid-hvil-timing.txt` |
| `mutations.py` | **PASS.** 143 of 143 changes fail their check, 17 of them to BC. The unchanged models pass | `fid-mutations.txt` |
| `test_events.py`, with its can-fail | **PASS.** 18 tests; 52 of 52 mutants are caught | `events-tests-can-fail.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 44 tests; 142 of 142 mutants are caught | `fidelity-tests-can-fail.txt` |
| `fid-records` | **PASS.** The BMS has 6 extracts now: 0 figures differ | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** 49 captures, 99499269 frames, and 19 extracts: each its pin | `fid-fit-captures.txt` |

- In B1 the contactors close 4.9 s later than before, so two times that it only records moved
  by as much. EC's count of pages that differ from `bcm_soc` is 226, not 224.
- Every figure of `gene_check.py` is that of `5874a95a`, and every figure of
  `engine_check.py` and `genset_check.py` that of `9515c0c6`. Every figure of the other checks
  is that of `b690bdd1`.

**Commits `9515c0c6` and `5874a95a`, 2026-12-29, on madhouse-debian:** `engine_check.py` and `genset_check.py`
read the throttle from the VCM's copy on the powertrain bus, `0x395` B7. C6 of `gene_check.py` measures
the speed against the shaft's position alone. At `9515c0c6` every check of `run_checks.py` ran. 31 of 32
exit 0. `gene_check.py` refused: `vcm/pins.json` still had the old pin of one log. `5874a95a` changes only
that pin. There `gene_check.py`, `test_gene.py` and `fid-reference` ran, and each exits 0. The run files are in
reverse-it, in `projects/vtrux/notes/artifacts/engine-model/runs/`, in `shared_models_9515c0c6/` and
`shared_models_5874a95a/`. Later commits of the branch changed only `.md` files and
removed `archive_check.py`, which `run_checks.py` does not run.

**Commit `521ae38a`, 2026-12-29, on madhouse-debian:** `engine/` has the input `extra_fuel` and a
floor for each state. `fuel_state.py` is new, and so is E10. E5, E6, E8 and G5 drive the engine with
the share of the fuel and the state. Every check of `run_checks.py` ran, 32 of 32, and each exits 0. The
results of `engine_check.py` and of G3, G5 and G6 are in `../engine/engine.md`. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_521ae38a/`.
Later commits of the branch changed only `.md` files.

**Commit `f77615f8`, 2026-12-29, on madhouse-debian:** the engine's input `half_cylinders` is now
`four_cylinders`, and E9's two marks are named as proposed values. Every check of
`run_checks.py` ran, 32 of 32, and each exits 0. Every figure of `engine_check.py` and
`genset_check.py` is that of `050587fb`. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_f77615f8/`.
Later commits of the branch changed only `.md` files.

**Commit `050587fb`, 2026-12-29, on madhouse-debian:** in `engine/` the torque falls slowly as
the throttle shuts, and the governor rests in the run-down after it. `engine_check.py` has a new
check, E9, for both. Every check of `run_checks.py` ran, 32 of 32, and each exits 0. The results of
`engine_check.py` and of G3, G5 and G6 are in `../engine/engine.md`. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_050587fb/`.
Later commits of the branch changed only `.md` files.

**Commit `844eb75e`, 2026-12-29, on madhouse-debian:** the generator set's provisional
limits, and `genset_check.py`'s `find_pushes`, which finds the old script's pushes without
running them. Every check of `run_checks.py` ran, 32 of 32, and each exits 0. Every figure of
`genset_check.py` and `engine_check.py` is that of `a857ef73`. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_844eb75e/`.
Later commits of the branch changed only `.md` files.

**Commit `b690bdd1`, 2026-12-29, on madhouse-debian:** the BMS sends at the truck's
period, 50.055 ms, and no longer keeps step with the VCM (`../bms/bms.md`). Every check of
`run_checks.py` ran, 32 of 32, and each exits 0. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_b690bdd1/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-bms-periods` (BP), now also the age of the newest `0x410` at a page 01 | **PASS**, 7 bands | `fid-bms-periods.txt` |
| `mutations.py` | **PASS.** 127 of 127 changes fail their check, 8 of them to BP. The unchanged models pass | `fid-mutations.txt` |
| `test_events.py`, with its can-fail | **PASS.** 15 tests; 38 of 38 mutants are caught | `events-tests-can-fail.txt` |

- The times that B2a, B2b, HV and WK read from the BMS's frames moved by up to 0.05 s,
  each inside its band (`../bms/bms.md`, "Checks against real data"). EC's Low Power comes
  after 1.24 s, not 1.25 s. Two figures that B1 only records moved by 0.01 s.
- Every figure of the other checks is that of `b4e23758`.

**Commit `b4e23758`, 2026-12-29, on madhouse-debian:** the BMS sends `0x410`, `0x411`,
`0x430` and `0x440` every 50 ms, as on the truck (`../bms/bms.md`). Every check of
`run_checks.py` ran, 32 of 32, and each exits 0. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_b4e23758/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-bms-periods` (BP), new | **PASS**, 5 bands | `fid-bms-periods.txt` |
| `mutations.py` | **PASS.** 124 of 124 changes fail their check, 5 of them to BP. The unchanged models pass | `fid-mutations.txt` |
| `test_events.py`, with its can-fail | **PASS.** 15 tests; 36 of 36 mutants are caught | `events-tests-can-fail.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 43 tests; 132 of 132 mutants are caught | `fidelity-tests-can-fail.txt` |
| `fid-records` | **PASS.** The BMS has 5 extracts now: 0 figures differ | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** 49 captures, 99499269 frames, and 18 extracts: each its pin | `fid-fit-captures.txt` |

- The times that B2a, B2b, HV and WK read from the BMS's frames moved by up to 0.05 s,
  each inside its band (`../bms/bms.md`, "Checks against real data").
- Every figure of the other checks is that of `495b59a9`, but for the number of pages that
  EC compared: 563, not 564.

**Commit `495b59a9`, 2026-12-28, on madhouse-debian:** the VCM's log figures and the
load steps go by the bus. The VCM has no inputs `spread_mv` and `vmin` any more, and
the loads have no `chg_max` (`../vcm/vcm.md`, `../loads/loads.md`). Every check of
`run_checks.py` ran, 31 of 31, and each exits 0. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_495b59a9/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `test_fidelity.py`, with its can-fail | **PASS.** 43 tests; 132 of 132 mutants are caught. `test_truck_load_steps` is new | `fidelity-tests-can-fail.txt` |
| `test_interface.py`, with its can-fail | **PASS.** 7 tests; 10 of 10 mutants are caught. It names the inputs that the VCM and the loads may have | `interface.txt`, `interface-can-fail.txt` |

- Every figure of the other checks is that of `8e99668c`.

**Commit `8e99668c`, 2026-12-28, on madhouse-debian:** five new checks, for parts
of spec 9's table that had none, and what they changed in the VCM, the charger and the
BMS. Three parts still have none: the current in CHARGER mode, source 14, and source 11
with the plug in (`../charger/charger.md`, `../vcm/vcm.md`). Every check of
`run_checks.py` ran, 31 of 31, and each exits 0. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_8e99668c/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-vcm-reaction` (ER), new | **PASS**, 4 bands | `fid-vcm-reaction.txt` |
| `fid-evap-ceiling` (EC), new | **PASS**, 5 bands | `fid-evap-ceiling.txt` |
| `fid-charger-dips` (DP), new | **PASS**, 8 bands | `fid-charger-dips.txt` |
| `fid-charger-endings` (CE), new | **PASS**, 11 bands | `fid-charger-endings.txt` |
| `fid-weakest-cell` (PK), new | **PASS**, 5 bands | `fid-weakest-cell.txt` |
| `mutations.py` | **PASS.** 119 of 119 changes fail their check, 34 of them to the five. The unchanged models pass | `fid-mutations.txt` |
| `test_events.py`, new, with its can-fail | **PASS.** 13 tests; 33 of 33 mutants are caught | `events-tests-can-fail.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 42 tests; 128 of 128 mutants are caught | `fidelity-tests-can-fail.txt` |
| `test_gene.py`, with its can-fail | **PASS.** 32 tests; 50 of 50 mutants are caught. `t_next_due` slows the evap flag now, which comes as often as `0x051` | `gene-tests-can-fail.txt` |
| `fid-records` | **PASS.** Five models have extracts now: 0 figures differ | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** 49 captures, 99499269 frames, and 18 extracts: each its pin | `fid-fit-captures.txt` |

- The figures of the 11 older checks are those of `4bfbafb8`, but for B3. Its cutoff
  comes at 68.7 s of the session, not at 2.3 s, because the VCM waits for the fine SoC.
  Its ramp then starts 158.86 s after the Low Power, not 158.85 s.

**Commit `4bfbafb8`, 2026-12-28, on madhouse-debian:** the BMS sets `bcm_chg_done` from
the pack current. It no longer follows the VCM's Low Power (`../bms/bms.md`). Every
check of `run_checks.py` ran, 25 of 25, and each exits 0. The run files are in
reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_4bfbafb8/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-charge-done` (CD), new | **PASS**, 8 bands | `fid-charge-done.txt` |
| `mutations.py` | **PASS.** 85 of 85 changes fail their check, 11 of them to CD. The unchanged models pass | `fid-mutations.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 42 tests; 128 of 128 mutants are caught | `fidelity-tests-can-fail.txt` |
| `fid-records` | **PASS.** The BMS has 4 extracts now: 0 figures differ | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** 49 captures, 99499269 frames, and 17 extracts: each its pin | `fid-fit-captures.txt` |

- The outputs of 19 other checks are those of `200c24c6`, but for the times taken,
  memory addresses and the order of the lines. `test_interface.py` has a new sentence:
  the BMS does not follow the Low Power.

**Commit `200c24c6`, 2026-12-28, on madhouse-debian:** one model of the VCM. The
charge control moved from `vcu/` into `vcm/`, merged with shared/main `5d275db3`.
Every check of `run_checks.py` ran, 24 of 24, and each exits 0. The run files are in
reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_200c24c6/`.
Later commits of the branch changed only `.md` files.

- **The behaviour did not change.** The outputs of 22 checks are those of `a857ef73`,
  the run before the move, but for the renamed words and for what differs in every run:
  the times taken, memory addresses, the order of a set and the worktree's path.
- `test_interface.py` has one more test, of the VCM's switches, and its can-fail two
  more changes: 7 of 7 tests pass, and 9 of 9 changes are caught.
- `archive_check.py`, the one-time check, did not run again. Only the path of one pins
  file changed in it.

**Commit `e7d8e053`, 2026-12-28, on madhouse-debian:** the VCM's speed loop and its answer to a
stall, `engine/` on the inverter's shaft, the inverter's limit and its answer with the engine
running, and `genset_check.py`. Every check of `run_checks.py` ran, 23 of 23, and each exits 0. The
run files are in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_e7d8e053/`. The results are in
`../vcm/vcm.md`, `../gene/gene.md` and `../engine/engine.md`. Every check ran again at the merge with
shared/main, `a857ef73`: 24 of 24, and `genset_check.py` gave the same figures
(`runs/shared_models_a857ef73/`). Later commits of the branch changed only `.md` files.

**Commit `555c0da5`, 2026-12-28, on madhouse-debian:** the end of a session on the
truck's wires: the HVIL line, EPO after it, the charger's wake output, the control
pilot and the BMS's charge wake (`../bms/bms.md`, "The wires"), merged with
shared/main `b31d4de4`. Every check of `run_checks.py` ran, 23 of 23, and each exits
0. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_555c0da5/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-wake-line` (WK), new | **PASS**, 12 bands | `fid-wake-line.txt` |
| `fid-hvil-timing` (HV), now with EPO and the contactors | **PASS**, 12 bands | `fid-hvil-timing.txt` |
| `fid-bms-reset` (B2b), now with a quick pull | **PASS**, 4 bands | `fid-bms-reset.txt` |
| `mutations.py` | **PASS.** 74 of 74 changes fail their check. The unchanged models pass | `fid-mutations.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 40 tests; 118 of 118 mutants are caught | `fidelity-tests-can-fail.txt` |
| `test_interface.py`, with its can-fail | **PASS.** 6 tests; 7 of 7 mutants are caught | `interface-can-fail.txt` |
| `fid-fit-captures` | **PASS.** 49 captures, 99499269 frames, and 16 extracts: each its pin | `fid-fit-captures.txt` |
| `fid-reference` | **PASS.** All 23 pinned captures measured again: 0 figures differ | `fid-reference.txt` |

**Commit `4836ebaf`, 2026-12-28, on madhouse-debian:** `engine/` with the
mode on four of the six cylinders as an input, a floor that follows the truck's up to 4800 rpm, and E8, the
runaway. `engine`, `engine-tests-can-fail`, `interface`, `interface-can-fail`,
`gene-tests-can-fail` and `captures-can-fail` ran, 6 of 6, and each exits 0. The
other 16 checks did not run: no file that they use changed after `8767e408`. The run
files are in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_4836ebaf/`. The
results of `engine_check.py` are in `../engine/engine.md`.
Later commits of the branch changed only `.md` files.

**Commit `8767e408`, 2026-12-28, on madhouse-debian:** `engine/`, the engine and its
ECM, in its first form. Every check of `run_checks.py` ran, 22 of 22, and each exits
0. The run files are in `runs/shared_models_8767e408/`, beside the first.

**Commit `4e554064`, 2026-12-28, on madhouse-debian:** every capture that the
pack, the loads, the charger and the charge permission were fitted on has a pin
(`fid-fit-captures`), and `captures.py` leaves out a cut last line. Every check of
`run_checks.py` ran, 20 of 20, and each exits 0. The run files are in reverse-it,
in `projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_4e554064/`.
Later commits of the branch changed only `.md` files.

| Check | Result | Run file |
|---|---|---|
| `fid-fit-captures` | **PASS.** 49 captures, 99499269 frames, and 11 extracts: each its pin. The 60 s means of ten sessions made again from the frames: 2580 windows, 0 differ | `fid-fit-captures.txt` |
| `test_fits.py`, with its can-fail | **PASS.** 7 tests; 7 of 7 mutants are caught | `fits-tests-can-fail.txt` |
| `test_captures.py`, with its can-fail | **PASS.** 18 tests; 15 of 15 mutants are caught | `captures-can-fail.txt` |
| `fid-reference` | **PASS.** All 23 pinned captures measured again: 0 figures differ. So the new rule changed no figure | `fid-reference.txt` |

**Commit `582ac49e`, 2026-12-28, on madhouse-debian:** `gene_check.py` reads its
captures through `captures.py`, and the VCM stops a running generator on its
fault (C9). Every check of `run_checks.py` ran, 18 of 18, and each exits 0. The
run files are in reverse-it, in two folders of
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/`:
- `shared_models_582ac49e/` has 16 checks. That run was stopped before `gene` and
  `fid-reference` ended, because the two together needed more memory than
  `build.slice` allows. Their files there are cut off, and it has no `summary.txt`.
- `shared_models_582ac49e_last2/` has `gene` and `fid-reference`, run one after
  the other at the same commit.

Later commits of the branch changed only `.md` files.

**Commit `61b2f94e`, 2026-12-28, on madhouse-debian:** the VCM's fault flag,
`fault_at` and `fault_until`. Every check of `run_checks.py` but `fid-reference`
ran, 18 of 18, and each exits 0.
`fid-reference` did not run: this branch changes no file it uses. The run files
are in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_61b2f94e/`.
At `a66b7c0d`, the merge with shared/main `1138ae51`, the same checks ran again.
17 of 17 exit 0: `fid-vcu-pages` (now `fid-vcm-pages`) is new there, and the two move checks are gone.
The run files are in `runs/shared_models_a66b7c0d/`, beside the first.
Later commits of the branch changed only `.md` files.

**Commit `4a01799e`, 2026-12-28, on madhouse-debian:** the VCM's `0x5A0` (C8), the zero
of its speed reference (C7) and `Gene`'s zero on `0x054`, merged with shared/main
`1abf0c1f`. Every check of `run_checks.py` but `fid-reference` ran, 18 of 18, and
each exits 0.
`fid-reference` did not run: this branch changes no file it uses. The run files
are in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_4a01799e/`.
The results of `gene_check.py` are in `../gene/gene.md` and `../vcm/vcm.md`.
Later commits of the branch changed only `.md` files.

**Commit `3c90d669`, 2026-12-28, on madhouse-debian:** the VCM's start request, the
mode on `0x053` and C6, merged with shared/main `32402d7b`. Every check of
`run_checks.py` but `fid-reference` ran, 17 of 17, and each exits 0.
`fid-reference` did not run: this branch changes no file it uses. The run files
are in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_3c90d669/`.
Later commits of the branch changed only `.md` files.

**Commit `c52e4071`, 2026-12-28, on madhouse-debian:** `gene/` and the VCM's
generator command. Every check of `run_checks.py` but `fid-reference` ran, and
each exits 0. `fid-reference` did not run: this branch changes no file it uses.
The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_c52e4071/`.

**Commit `2f3e44d5`, 2026-12-28, on madhouse-debian:** the archive reader. All 18
checks exit 0, under `python3.13`. The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_2f3e44d5/`.
Every commit named in a model's doc has its own folder there,
`shared_models_<commit>/`. Later commits changed only `.md` files.

The results against real data are in each model's doc. These are the others at
`2f3e44d5`:

| Check | Result | Run file |
|---|---|---|
| `archive_check.py`, the one-time check that the archive gives the same frames as the files the models were pinned to, with its can-fail. Its last run was at `2f3e44d5`. It was removed on 2026-12-29 (gen-inhibit reviewer): it used names that C6 no longer has, and it compared with pins that have changed since | **PASS.** 46 logs, 17.8 GB: every frame the same, in time, channel, id, flags, DLC and data. Fourteen of them also with all their ids. The 26 frames pins of `vcu/`, `bms/` and `charger/` come out the same from the files. 6 of 6 changes are found | `archive_check.txt` |
| `test_captures.py`, with its can-fail | **PASS.** 15 tests; 12 of 12 mutants are caught | `captures-can-fail.txt` |
| `fid-reference` | **PASS.** All 23 pinned captures measured again from the archive: 0 figures differ | `fid-reference.txt` |
| The can-fail of the nine checks: `mutations.py` | **PASS.** 49 of 49 changes to the models fail their check, and the 9 unchanged runs pass | `fid-mutations.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 35 tests; 94 of 94 mutants are caught | `fidelity-tests-can-fail.txt` |
| `../python/test_interface.py`, with its can-fail | **PASS.** 6 tests; 7 of 7 mutants are caught | `interface.txt`, `interface-can-fail.txt` |

**What the reader changed in the references:** 26 times in the three
`reference.json` moved by 1 ms. The old reader added times as decimal
fractions, which tipped an exact half-millisecond either way. The names of the
captures changed, and the bus lines, because the pins now cover `0x051` too. No
other figure changed. The outputs of the other checks are those of the last run,
`1138ae51`, but for one line of B3: the shortest time at 2.9 A in the captures is
now 0.301 s, not 0.3 s.

## The move

`shared/models/` began as the simulators of charge-interposer/main 2571fc55.
Until 2026-12-28 `move_check.py` ran those beside the models and compared every
frame, every figure and every log line, with `--can-fail`. Its last run, at
`1abf0c1f`: 20 of 20 sessions the same, and 16 of 16 changes to the models
caught. The run files are `move.txt` and `move-can-fail.txt` in
`runs/shared_models_1abf0c1f/`, beside the folder named above. The VCU's pages
(PG) then changed the frames of every session on purpose, so the check was
removed (charge-interposer reviewer, 2026-12-28).
