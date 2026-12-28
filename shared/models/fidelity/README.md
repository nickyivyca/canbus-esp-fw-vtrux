# shared/models/fidelity/

The checks of the models against real captures. Results are in each model's doc,
by the model's commit. "Spec" is the charge-interposer spec; its section 9.1
"Simulator fidelity" says how close the models must be for that project.

| File | What |
|---|---|
| `run_checks.py` | runs every check from one clean commit and keeps the outputs in a folder |
| `check.py` | the fidelity checks `fid-startup-transient` (B1), `fid-stale-soc` (B2a), `fid-bms-reset` (B2b), `fid-hold-dither` (B3) and `fid-above-ceiling-start` (AC): one closed-loop session each, judged against bands from the captures. Also `fid-full-charge-holds` (FH) and `fid-charge-permission` (CP): the charger with the loads, and the BMS, each alone, against the truck's figures at the top of a charge. `fid-hvil-timing` (HV): the modelled truck with a charger that stops for each `shutdownSource`. `fid-vcu-pages` (PG): the VCU's pages at each new command and at a session's end, in three closed-loop sessions. `full_charge_holds()` gives a harness FH's answer |
| `mutations.py` | their can-fail: 49 changes to the models, each of which must fail its check |
| `reference.py` | measures the pinned captures. `--check` (`fid-reference`) compares them with each model's `reference.json`; `--write` writes those files, and `--write --only NAME` writes one capture's part |
| `records.py` | makes FH's, CP's and HV's figures from pinned extracts of the truck's logged data in reverse-it. `--check` (`fid-records`) compares them with each model's `records.json`; `--write` writes those files |
| `measures.py` | one measure per behaviour, used on captures and models alike |
| `loop.py` | the truck and the charger in closed loop on a virtual clock |
| `captures.py` | finds a capture, its powertrain bus by content, and its frames; canre at one pinned commit |
| `capture_filter.py` | cuts a raw capture down to the charge-control ids, in the one read that is hashed for its pin |
| `parallel.py` | runs independent sessions, mutants and tests side by side |
| `test_fidelity.py` | tests of all of the above, of the models' B1 to B3, AC and PG behaviours and of the loads' steps, with `--can-fail` |
| `test_capture_filter.py` | tests of the filter against reverse-it's `charge_cmd_filter.sh`, with `--can-fail` |
| `gene_check.py` | the checks C1 to C8 of `gene/` and of the VCM's generator command against the truck captures, with `--can-fail`. It has no pass marks: no spec sets any yet |
| `gene_speed.py` | C6 and C7 of `gene_check.py`: the scale and the zero of the speed on `0x054`, and the zero of the VCM's speed reference on `0x051` |
| `test_gene.py` | tests of `gene/` and of the VCM's generator command, with `--can-fail` |

Each model holds its own data: `<model>/pins.json` pins its captures by
sha256, and `<model>/reference.json` by its own, and `<model>/reference.json`
holds the figures measured in them. `<model>/records.json` holds figures from
logged data that is not a raw capture. `pins.json` pins it and its sources too.

The captures are not in this repo. `fid-reference`, `fid-records` and the
filter's tests need `REVERSE_IT_DIR`. Everything needs `VTRUX_PUBLIC_REPO` for
the vehicle DBCs.

    <python> -B shared/models/fidelity/run_checks.py --out <new folder>

`run_checks.py` runs from a clean commit only.

`fid-reference` reads about 16 GB of captures. On SeaDrive a capture that is
not in its local cache can give a read error, and the check then refuses. Copy
the pinned captures to a local folder laid out as `CANLogs/VtruxLogs/` and
`NotGit/reverse-it/`, and set `REVERSE_IT_DIR` to the second. The check hashes
each file against its pin, so a wrong copy is refused. `fid-records` and the
filter's tests need the real folder, so run `fid-reference` apart (`--only`).

## Results

**Commit `61b2f94e`, 2026-12-28, on madhouse-debian:** the VCM's fault flag,
`fault_at` and `fault_until`. Every check of `run_checks.py` but `fid-reference`
ran, 18 of 18, and each exits 0.
`fid-reference` did not run: this branch changes no file it uses. The run files
are in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_61b2f94e/`.
At `a66b7c0d`, the merge with shared/main `1138ae51`, the same checks ran again.
17 of 17 exit 0: `fid-vcu-pages` is new there, and the two move checks are gone.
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

**Commit `d97e7b79`, 2026-12-28, on madhouse-debian.** All 18 checks exit 0.
The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_models_d97e7b79/`.
Every commit named in a model's doc has its own folder there,
`shared_models_<commit>/`. Later commits changed only `.md` files.

The results against real data are in each model's doc. These are the others:

| Check | Result | Run file |
|---|---|---|
| `gene_check.py` and the checks B1, B2a, B2b, FH, CP and HV, against the last run | Their outputs are the same, byte for byte, as at `1abf0c1f` | `gene.txt`, `fid-*.txt` |
| The can-fail of the nine checks: `mutations.py` | **PASS.** 49 of 49 changes to the models fail their check, and the 9 unchanged runs pass | `fid-mutations.txt` |
| `test_fidelity.py`, with its can-fail | **PASS.** 37 tests; 96 of 96 mutants are caught | `fidelity-tests-can-fail.txt` |
| `test_capture_filter.py`, with its can-fail | **PASS.** 8 tests; 5 of 5 mutants are caught | `capture-filter-can-fail.txt` |
| `../python/test_interface.py`, with its can-fail | **PASS.** 6 tests; 7 of 7 mutants are caught | `interface.txt`, `interface-can-fail.txt` |
| `fid-reference` | **PASS.** All 23 pinned captures measured again: 0 figures differ. It read local copies | `fid-reference.txt` |

## The move

`shared/models/` began as the simulators of charge-interposer/main 2571fc55.
Until 2026-12-28 `move_check.py` ran those beside the models and compared every
frame, every figure and every log line, with `--can-fail`. Its last run, at
`1abf0c1f`: 20 of 20 sessions the same, and 16 of 16 changes to the models
caught. The run files are `move.txt` and `move-can-fail.txt` in
`runs/shared_models_1abf0c1f/`, beside the folder named above. The VCU's pages
(PG) then changed the frames of every session on purpose, so the check was
removed (charge-interposer reviewer, 2026-12-28).
