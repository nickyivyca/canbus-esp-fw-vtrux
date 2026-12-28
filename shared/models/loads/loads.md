# The loads

`loads.py`, class `Loads`: the current the truck draws from the HV bus while
it charges, and steps in its 12 V load.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

    HV draw (A) = 0.559 + 1.512 x (12 V load in W) / (pack voltage)

- The first part is what is not on the 12 V side.
- The second part is the 12 V load through its converter.
- `steps` changes the 12 V load at chosen times. The times count from the
  moment the BMS's `chg_max` first reaches 0 A.

## Ports and signals

It has no CAN port.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `pack_v` | V | the HV bus voltage | must be driven |
| `chg_max` | A | the BMS's charge-current permission | none: no step is made |

| Output | Unit | Meaning |
|---|---|---|
| `load_current_a` | A | the current drawn from the HV bus |
| `p12_w` | W | the 12 V load now |

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `p12_w` | 54 (`P12_MAIN_W`) | the 12 V load at the start. The parts truck's is 266 (`P12_PARTS_W`) |
| `steps` | none | `[(delay_s, watts)]` |

## Known gaps

| Gap | Direction of the error |
|---|---|
| The part not on the 12 V side is one constant. On the truck it differed between sessions: 42 to 341 W at 10 A or more (`charger_dc_error_fit.txt`, phase 2). The model's is about 220 W at 390 V. | Too high in some sessions and too low in others. |
| The 12 V load is constant between steps. | The truck's short-term changes are not shown. |
| The fit covers settled holds only, at 2.1 to 2.9 A setpoints. | Not known at full charging current. |
| At the parts truck's 83 % start with a 0 A setpoint (`vtrux_partstruck_chargeagain3`), the pack lost 2.93 A (spec 7). The models give 1.59 A with that truck's 266 W, and 0.77 A with the main truck's 54 W. The cause is not known. The models' figures are from a run of `../fidelity/loop.py` at `2ccaee96`, not from a committed check. | The simulated pack drains too slowly there, by about 1.3 A. |

## Data it was fitted on

- Eight settled full-charge holds: seven on the main truck and one on the
  parts truck (`vtrux_partstruck_charge`).
- The fit assumes the charger delivers what `../charger/charger.py`
  `delivered_a()` gives. The two fits belong together.
- Script: `interposer-firmware/p3a_calibration.py`, phase `fit3`. Output:
  `interposer-firmware/runs/p3a_calibration_20261010T1130/p3a_calibration_fit3.txt`.
- In that output the model's pack current is inside each hold's own spread
  (its 10th to 90th percentile, widened by 0.08 A as spec 9 states) in 8 of 8.

**Pins:** the model has no `pins.json`. The fit read InfluxDB, not the raw
captures.

## Checks against real data

**None is committed in `shared/models/`.** The charge-interposer's harness
makes the comparison above before its hold scenario (`_p3a_check` in
`run_scenario.py`; spec 9, P3a). It uses that project's own copy of the model
until the harness takes this one.

## The move into shared/models/

`../fidelity/move_check.py` compares the loads with the ones in
charge-interposer/main 2571fc55. See `../fidelity/README.md`, "Results".
