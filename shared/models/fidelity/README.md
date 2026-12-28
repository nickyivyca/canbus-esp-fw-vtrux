# shared/models/fidelity/

The checks of the models against real captures, and the check that the move
into `shared/models/` changed nothing. Results are in each model's doc, by the
model's commit. "Spec" is the charge-interposer spec; its section 9.1
"Simulator fidelity" says how close the models must be for that project.

| File | What |
|---|---|
| `run_checks.py` | runs every check from one clean commit and keeps the outputs in a folder |
| `check.py` | the fidelity checks `fid-startup-transient` (B1), `fid-stale-soc` (B2a), `fid-bms-reset` (B2b) and `fid-hold-dither` (B3): one closed-loop session each, judged against bands from the captures |
| `mutations.py` | their can-fail: 13 changes to the models, each of which must fail its check |
| `reference.py` | measures the pinned captures. `--check` (`fid-reference`) compares them with each model's `reference.json`; `--write` writes those files |
| `measures.py` | one measure per behaviour, used on captures and models alike |
| `loop.py` | the truck and the charger in closed loop on a virtual clock |
| `captures.py` | finds a capture, its powertrain bus by content, and its frames; canre at one pinned commit |
| `capture_filter.py` | cuts a raw capture down to the charge-control ids, in the one read that is hashed for its pin |
| `parallel.py` | runs independent sessions, mutants and tests side by side |
| `test_fidelity.py` | tests of all of the above and of the models' B1 to B3 behaviours, with `--can-fail` |
| `test_capture_filter.py` | tests of the filter against reverse-it's `charge_cmd_filter.sh`, with `--can-fail` |
| `move_check.py` | the old simulators, from charge-interposer/main 2571fc55, beside the models: every frame, float and log line the same, with `--can-fail` |

Each model holds its own data: `<model>/pins.json` pins its captures by
sha256, and `<model>/reference.json` by its own, and `<model>/reference.json`
holds the figures measured in them.

The captures are not in this repo. `fid-reference` and the filter's tests need
`REVERSE_IT_DIR`; everything needs `VTRUX_PUBLIC_REPO` for the vehicle DBCs.

    <python> -B shared/models/fidelity/run_checks.py --out <new folder>
