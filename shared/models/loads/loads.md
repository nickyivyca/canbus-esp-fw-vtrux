# The loads

`loads.py`, class `Loads`: the current the truck draws from the HV bus while
it charges. `AuxSchedule`, in the same file, makes the steps in the 12 V load that a
scenario injects.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

    HV draw (A) = 0.559 + 1.512 x (12 V load in W) / (pack voltage)

- The first part is what is not on the 12 V side.
- The second part is the 12 V load through its converter.
- **The parts truck** is electrically the main truck with a larger 12 V load:
  its pump runs at full speed (user, 2026-10-08). So the two trucks differ in
  `p12_w` only.
- **The load steps** are a test stimulus, not a part of the loads: the truck's loads
  know nothing of the BMS. `AuxSchedule` changes the 12 V load at chosen times, and
  `Truck` drives `p12_w` with it. The times count from the first `0x420` whose
  `bcm_chg_max` is 0 A. That frame has steps of 0.25 A, so it reads 0 A some seconds
  before the BMS's own value is 0.

## Ports and signals

It has no CAN port.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `pack_v` | V | the HV bus voltage | must be driven |
| `p12_w` | W | the 12 V load now | the parameter `p12_w` |

| Output | Unit | Meaning |
|---|---|---|
| `load_current_a` | A | the current drawn from the HV bus |
| `p12_w` | W | the 12 V load now |

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `p12_w` | 54 (`P12_MAIN_W`) | the 12 V load at the start. The parts truck's is 266 (`P12_PARTS_W`) |

`Truck(clock, loads=dict(p12_w=..., steps=[(delay_s, watts), ...]))` gives the steps.
A harness without `Truck` calls `AuxSchedule(p12_w, steps).run(t, chg_max)` in each
pass, and drives `p12_w` with what it returns.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The part not on the 12 V side is one constant. On the truck it differed between sessions: 42 to 341 W at 10 A or more (`charger_dc_error_fit.txt`, phase 2). The model's is about 220 W at 390 V. | Too high in some sessions and too low in others. |
| The 12 V load is constant between steps. | The truck's short-term changes are not shown. |
| The fit covers settled holds only, at 2.1 to 2.9 A setpoints. | Not known at full charging current. |
| At the parts truck's 83 % start with a 0 A setpoint (`vtrux_partstruck_chargeagain3`), the pack lost 2.93 A (spec 7). The models give 1.59 A with that truck's 266 W, and 0.77 A with the main truck's 54 W. The cause is not known. The models' figures are from a run of `../fidelity/loop.py` at `2ccaee96`, not from a committed check. | The simulated pack drains too slowly there, by about 1.3 A. |

## Data it was fitted on

- Eight settled full-charge holds: seven on the main truck and one on the
  parts truck (`vtrux_partstruck_charge`). The corpus has an eighth on the main
  truck, `full-charge-then-fail`. It ended after 1032 s, before its settled part
  could start (20 minutes after Low Power), so the fit leaves it out.
- In these holds `bcm_chg_max` is 0 A, and the setpoint settles where the pack
  takes about +0.05 A (`interposer-review-2026-09-22/vcu_hold_character.txt`):

  | | Main truck, 7 holds | Parts truck, 1 hold |
  |---|---|---|
  | Setpoint, each hold's median | 2.1 to 2.4 A | 2.9 A |
  | What the charger reports | 2.15 to 2.40 A | 2.90 A |
  | 12 V load | 44 to 72 W | 266 W |
  | Pack current, median of the 5-minute rows | +0.05 to +0.12 A | +0.05 A |

- The fit assumes the charger delivers what `../charger/charger.py`
  `delivered_a()` gives. The two fits belong together.
- Script: `interposer-firmware/p3a_calibration.py`, phase `fit3`. Output:
  `interposer-firmware/runs/p3a_calibration_20261010T1130/p3a_calibration_fit3.txt`.
- In that output the model's pack current is inside each hold's own spread
  (its 10th to 90th percentile, widened by 0.08 A as spec 9 states) in 8 of 8.

**Pins:** the fit read InfluxDB, not the raw captures.
- `fits.json` names the eight captures and the fit's three extracts in
  reverse-it, by sha256. Each capture's pin is in
  `../fidelity/fit_captures.json`.
- `pins.json` pins the two extracts that the check FH reads, and
  `records.json`, the figures of the eight holds made from them.

## Checks against real data

Commit `495b59a9`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results"). The checks gave the figures that they gave at
`bb1dcf23`. `test_truck_load_steps` is new.

| Check | Result | Run file |
|---|---|---|
| `fid-full-charge-holds` (FH) | **PASS.** The charger and the loads run at each hold's settled setpoint, 12 V load and pack voltage. The pack current is inside the hold's own spread in 8 of 8. The nearest to an edge is `vtrux_20260726_191901`: -0.057 A, band -0.067 to 0.195. At a 0 A setpoint the parts truck's pack loses 1.52 A. | `fid-full-charge-holds.txt` |
| Its can-fail | **PASS.** 7 of 7 changes to the charger and the loads fail it. The unchanged models pass. | `fid-mutations.txt` |
| `fid-records` | **PASS.** The figures of the holds made again from the two extracts: 0 differ from `records.json` | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** The eight captures of the fit and its extracts are their pins. The 60 s means that the fit read (pack current, SoC, the charger's current and voltage, 12 V current) come out the same from the pinned frames, in all 2580 windows of ten sessions, the eight holds' among them. Its can-fail catches 7 of 7 changes. | `fid-fit-captures.txt`, `fits-tests-can-fail.txt` |
| `test_model_load_steps`, `test_truck_load_steps`, with 6 mutants | **PASS.** The steps in the 12 V load come at their delay after the first 0 A, once each and in order, with the log lines below. In `Truck` they count from the first `0x420` with 0 A, and not from the fill value of a wake. All 6 mutants are caught. These are tests of the rule, not against the truck. | `fidelity-tests-can-fail.txt` |

- **The band** is spec 9's (P3a; user, 2026-10-10): the 10th to 90th percentile
  of the hold's pack current, widened by 0.08 A on each side.
- **It is not an independent check.** The two figures of the draw were fitted on
  these eight holds. It shows that the models as they are still match them.
- FH judges the charger with the loads. See also `../charger/charger.md`.
- A harness can ask for FH before it judges a product:
  `vtrux_models.fidelity.check.full_charge_holds()` gives `(ok, why)` in less
  than 1 s. It takes other model classes, so that a harness can show that a
  wrong model stops it.

A harness may read these log lines of `vtrux_models.loads`:

    BMS: chg_max reached 0 A at t=1000.0s
    12 V load step: 266.0 -> 136.0 W at t=1060.000s (+60.0s after chg_max reached 0 A)

## The move into shared/models/

Nothing changed: the loads were compared with charge-interposer/main
2571fc55 at `1abf0c1f`. See `../fidelity/README.md`, "The move".
