# The pack

`pack.py`, class `Pack`: the truck's A123 LFP pack. It turns the current on
the HV cable into cell voltages, state of charge and balancing.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

- 116 cells in series, each with its own charge.
- An open-circuit voltage curve and one series resistance per cell.
- Passive balancing: a bleed current on the cells above the others.
- The contactors: with them open, no current flows.

The pack is **fitted, not derived**. It reproduces what the captured sessions
showed. It is not a cell datasheet.

## Ports and signals

It has no CAN port. The BMS model reports its state.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `charger_current_a` | A | the current the charger delivers, + into the HV bus | 0 |
| `load_current_a` | A | the current the truck's loads draw from the HV bus | 0 |
| `contactors_closed` | bool | the main contactors are closed | True |

| Output | Unit | Meaning |
|---|---|---|
| `pack_v` | V | the sum of the cell voltages |
| `current_a` | A | the pack current, + into the pack |
| `soc_pct` | % | the mean cell charge, clamped at 100 |
| `vmax`, `vmin` | V | the highest and the lowest cell voltage |
| `spread_mv` | mV | `vmax` less `vmin` |
| `balancing_cnt` | cells | the cells reported as balancing |
| `temp_c` | degC | the cell temperature |

`soc_true_pct` is the state of charge without the clamp. It is for a harness
and is not a signal.

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `soc_pct` | 50 | the charge at the start |
| `imbalance_pct` | 0.4 | the +/-2 sigma spread of the cells' charge, in % of Q100 |
| `outlier_cell`, `outlier_pct` | none | one cell this much lower (a negative value: higher) |
| `seed` | 1 | the seed of the spread |
| `q100_ah` | 60.0 | the charge at a reported 100 % |
| `r_cell` | 0.0006 | ohm per cell |
| `balance_threshold_v` | 3.395 | the cell voltage where balancing starts |
| `balance_delta_v` | 0.003 | a cell this far above `vmin` bleeds |
| `bleed_a` | 0.30 | the bleed current per cell |
| `balance_model` | `hybrid` | `absolute` bleeds every cell above the threshold |

## Known gaps

| Gap | Direction of the error |
|---|---|
| The balancing rule is a stand-in. The BMS's own rule is not known. The model bleeds the cells above `vmin` and reports every cell above the threshold. | In `charge_9pm` the truck did not balance at 99 % SoC with a 25 mV spread. The model does. |
| **The leader climbs in a long hold.** Given the truck's own current from the end of the taper, the model's highest cell goes on to 3.62 V in `vtrux_partstruck_charge` and to 3.64 V in `vtrux_20260503_192242` before the weakest is full. The truck held it at 3.598 to 3.600 V for hours. | Too high, by 20 to 40 mV by then. |
| **The balancing count** is every cell above 3.395 V. On the truck it fell as the spread closed, and read 0 once the cells were within 2 mV, at 3.597 to 3.600 V. | 116 in a settled hold, where the truck reads 0. |
| **From 3.58 to 3.595 V** the weakest cell takes 0.035 Ah. On the truck it took 0.029 Ah in both holds. | The last minutes of balancing take 20 % longer. |
| There is no relaxation: after a change of current, the voltage goes to its new value at once. | In a long hold the truck's pack voltage falls slowly. The model's does not. |
| The knee was re-fitted from 3.48 V up. Below that, the hold data still held the charger's taper and was not used. | Not known below 3.48 V. |
| The curve was fitted while charging. No discharge was compared. | Not known. |
| The temperature is a constant 22 degC, and nothing depends on it. | Not known. |
| All cells have the same capacity and the same resistance. | A real spread in either is not shown. |

## Data it was fitted on

| Part | Captures | Fit |
|---|---|---|
| OCV curve, resistance, balancing threshold | `vtrux_charge_M1`, `vtruxchargeafterexportchargetest-80pctcv`, `vtrux_partstruck_charge` | by hand; no script is recorded |
| The knee, 3.48 to 3.58 V | `vtrux_partstruck_charge`; the hold of `vtrux_20260503_192242` agrees within 30 % | `interposer-firmware/knee_charge_to_voltage.py` and `.txt`, 2026-09-16 |

**Pins:** `fits.json` names these captures and the knee's extract, by sha256.
Each capture's pin is in `../fidelity/fit_captures.json`. The check
`fid-fit-captures` refuses a capture or an extract that is not its pin.
`pins.json` pins the extract of the long holds,
`interposer-firmware/hold_cells_records.json`, and `records.json`, its figures as the
check below reads them.

## Checks against real data

Commit `8e99668c`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results").

| Check | Result | Run file |
|---|---|---|
| `fid-weakest-cell` (PK) | **PASS.** The pack alone, with the truck's own current in two long holds, from the end of the taper. The charge that takes the weakest cell from 3.48 to 3.52 V is 0.133 Ah, band 0.127 to 0.136 (one hold); from 3.52 to 3.56 V 0.091 Ah in both, band 0.088 to 0.125; from 3.56 to 3.58 V 0.042 Ah in both, band 0.038 to 0.043. | `fid-weakest-cell.txt` |
| Its can-fail | **PASS.** 4 of 4 changes to the pack fail it. The unchanged model passes. | `fid-mutations.txt` |
| `fid-records` | **PASS.** The figures of PK made again from their extract: 0 differ from `records.json` | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** The four captures above and the knee's extract are their pins. Its can-fail catches 7 of 7 changes. | `fid-fit-captures.txt`, `fits-tests-can-fail.txt` |

- PK's bands are the two holds' own range with half a count of `bcm_ibat` over the step
  on each side. The check prints them as provisional.
- PK is not an independent check: the knee was fitted on one of the two holds.
- PK judges the weakest cell only. **Not checked against real data by a committed
  check:** the highest cell in a hold, the balancing count, the step above 3.58 V, which
  are known to be off ("Known gaps"), and all that is below 3.48 V.

The pack also runs inside every fidelity check of the VCM and the BMS
(`../vcm/vcm.md`, `../bms/bms.md`). Those checks do not judge its voltages.

## The move into shared/models/

Nothing changed: the pack was compared with charge-interposer/main
2571fc55 at `1abf0c1f`. See `../fidelity/README.md`, "The move".
