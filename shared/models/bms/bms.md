# The BMS

`bms.py`, class `BMS`: what the A123 BMS broadcasts about the pack, and how it
closes a session out.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

- `0x410`, `0x420`, `0x430` and `0x440` every 100 ms, from the moment the
  model is made. That moment is its wake.
- **The charge-current permission** (`bcm_chg_max`). It follows the reported
  SoC: 30 A per % below 98.2 %, then 6 A per %, then 0 A at 100 %. The
  highest value is 300 A.
- **The first frames after a wake** (B2a). The first SoC is too low for about
  1 s. `bcm_chg_max` and `bcm_cell_vmax` read their fill values, and Ready is
  off.
- **The close-out.** HVIL reads open 0.03 s after the VCU's flow drop. EPO
  comes 0.03 s after the VCU's STAND_BY out of the hold, or 0.48 s after it in
  CHARGER mode. The contactors open 0.04 s after EPO.
- **The reset after a handle pull** (B2b). 1.55 s after the flow drop, Ready,
  charge-done and EPO drop, and `bcm_chg_max` reads its fill value. Ready
  comes back at 2.12 s, and `bcm_chg_max` then ramps up from 150.75 A.
- **Charge-done** follows the VCU's hold command, as on the truck (spec 7).
- Injected faults, for a harness.

## Ports and signals

**Port** `pt`: sends the four frames. It reads nothing from CAN.

| Input | Meaning |
|---|---|
| `soc_pct`, `vmax`, `vmin`, `pack_v`, `current_a`, `balancing_cnt`, `temp_c` | the pack's state. Each must be driven |
| `vcu_mode`, `vcu_flow`, `vcu_complete_t`, `vcu_closeout_due`, `vcu_flow_off_t`, `vcu_flow_off_mode`, `vcu_flow_off_src`, `vcu_standby_t`, `vcu_restarts` | the VCU model's own state. Undriven, the BMS sees no close-out |

| Output | Unit | Meaning |
|---|---|---|
| `contactors_closed` | bool | the main contactors are closed |
| `chg_max` | A | the charge-current permission, without the fill values |

## Parameters and switches

| Name | Default | Meaning |
|---|---|---|
| `stale_wake` | on | B2a (user, 2026-12-08) |
| `wake_soc_low_pct` | 10 | how far the first SoC reads low, in % |
| `wake_soc_s` | 1.03 | how long. A longer time tests a product, not the model |
| `reset_on_pull` | on | B2b (user, 2026-12-08) |
| `hvil_early` | off | HVIL opens 0.02 s before the flow drop, as in 5 of 13 pulls |
| `stuck_chg_max` | none | pins the permission at this value, in A |
| `fault_at`, `fault_kind` | none | one fault at this time: `overvolt`, `alarm`, `epo`, `contactor` or `hvil` |

`bms_chg_max(vmax)` is the permission by cell voltage that was used until
2026-10-10. Nothing here calls it. It stays so that a check can show the
difference.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The close-out is timed from the VCU model's state, not from its CAN frames. | A VCU frame lost on the way to the BMS changes nothing here. |
| HVIL opens 0.03 s after every flow drop. On the truck that holds for a handle pull. After a charger fault it opened 0.8 to 1.0 s after the drop (spec 7). | After a charger fault, HVIL opens 0.8 to 1.0 s too early. |
| `0x440` `bcm_mainc_stat` reads 11 with the contactors closed. While charging, the truck reads 12. | A product that accepts only 12 would refuse the model. |
| There is no precharge. The contactors are closed from the wake. | The model is ready sooner than the truck. |
| It resets after every handle pull. The truck did in 10 of 11 pulls where the BMS kept sending (spec 7). | A pull with no reset needs `reset_on_pull=False`. |
| It never stops sending. On the truck the BMS stopped after some pulls. | A silent BMS is not shown. |
| The permission falls 30 A per % on its ramp. On the parts truck it fell 26.8 A per %, and in the three other charges 30.0 to 30.1. | For the parts truck, up to 14.7 A too high, at 93.7 % SoC where it read 173.75 A. The charger's limit is far below that, so the current does not change. |
| The first SoC is always 10 % low. The captures show 4.0 to 20.5 %. | Inside the measured range. |
| `bcm_cell_overvolt` is set above 3.75 V and `bcm_cell_undervolt` below 2.0 V. The truck has never set the first (spec 7). | The real thresholds are not known. |
| `0x411` is not sent. | A product that reads it sees nothing. |
| `bcm_dis_max`, `bcm_gfd` and `bcm_lvbat` are constants. `bcm_cell_tmin` is always 2 degC under `bcm_cell_tmax`. | The truck's changes are not shown. |

## Data it was fitted on

| Part | Captures | Where |
|---|---|---|
| B2a | `partstruck`, `evap80`, `chargeagain3`, `chargingafterturning`: 4 wakes | `pins.json`, `reference.json` |
| B2b | `partstruck`, `charge_M0_T59`: 2 resets. `evap80`: a flow drop where the BMS stopped sending after 0.5 s | `pins.json`, `reference.json` |
| The permission | `charge_M0`, `full-charge-then-fail`, `vtrux_20260503_192242`, `vtrux_partstruck_charge`: the four charges that reach 100 % SoC | `partstruck_top_of_charge_p2.txt`; residuals by `interposer-firmware/bms_soc_chgmax_fit.py` |
| The close-out's delays | the long captures and the corpus | `interposer-firmware/termination_ordering_raw.txt`; spec 7 |

**Pins:** `pins.json` pins the B2a and B2b captures and `reference.json` by
sha256. The permission was fitted on InfluxDB rows. `pins.json` also pins the
extract in reverse-it that holds them, and `records.json`, the rows as the
check below reads them. Of the raw captures, only `vtrux_partstruck_charge` is
pinned here.

## Checks against real data

Commit `bb1dcf23`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results").

| Check | Result | Run file |
|---|---|---|
| `fid-stale-soc` (B2a) | **PASS.** The first SoC lasts 1.09 s, band 0.930 to 1.135. It reads 10.0 % low, band 4.0 to 20.5. The fill values are 1023.5 A and 8.19 V. | `fid-stale-soc.txt` |
| `fid-bms-reset` (B2b) | **PASS.** Ready drops at 1.55 s, band 1.397 to 1.692. It is back at 2.15 s, band 1.974 to 2.271. | `fid-bms-reset.txt` |
| `fid-charge-permission` (CP) | **PASS.** Against the four charges that reached 100 % SoC: the ramp falls 30.0 A per %, band 26.786 to 30.122. The step is at 98.2 % SoC, band 97.90 to 98.21, and lands on 10.8 A, band 10.0 to 11.25. 3.0 A comes at 99.5 %, band 99.46 to 99.64, and 0 A at 100 %, band 99.95 to 100. The highest cell changes nothing. `0x420` carries the value. | `fid-charge-permission.txt` |
| Their can-fail | **PASS.** 3 of 3 changes to B2a, 2 of 2 to B2b and 6 of 6 to CP fail their check. The unchanged models pass. | `fid-mutations.txt` |
| `fid-records` | **PASS.** The rows of the four charges read again from the extract: 0 figures differ from `records.json` | `fid-records.txt` |
| `fid-reference` | **PASS.** The 5 pinned captures measured again: 0 figures differ from `reference.json` | `fid-reference.txt` |

- The bands are the captures' own range, with 0.1 s (one frame) added on each
  side for the times. The check prints them as provisional. The
  charge-interposer reviewer accepted them as they are on 2026-12-08.
- CP's bands are the four captures' own range. The check prints them as
  provisional. The rows are 60 s apart, so the step's place is only known to
  lie between two of them. Its band is what all four captures allow.
- CP is not an independent check: the curve was fitted on the same four
  charges.
- **Not checked against real data by a committed check:** the close-out's
  delays.
