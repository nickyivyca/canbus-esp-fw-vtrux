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
- **The close-out.** HVIL reads open after the VCU's flow drop. The delay
  depends on the charger's `shutdownSource` that the VCU reacted to (spec 6's
  table; charge-interposer reviewer, 2026-12-28):

  | Source | HVIL opens after |
  |---|---|
  | 11, a handle pull | 0.03 s |
  | 3, the charger stops first | 0.88 s |
  | 14, a charger fault | 0.5 s |
  | 4, battery-led | 0.96 s |

  EPO comes 0.03 s after the VCU's STAND_BY out of the hold, or 0.48 s after
  it in CHARGER mode. The contactors open 0.04 s after EPO.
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
| **EPO is timed from the VCU's STAND_BY.** On the truck it came 0.24 to 0.30 s after HVIL opened, in 38 of 40 endings of a charge. The other two were battery-led, where EPO comes first. The model's EPO agrees out of the hold and after a stop with source 3. | At a handle pull in CHARGER mode, EPO comes 1.13 s after the flow drop. The truck's came after 0.25 to 0.30 s, before the STAND_BY. |
| A stop with source 11 and the plug still in opens HVIL as a handle pull does. The one clean capture of such a stop (`chargingafterturning`) ended 84 s later with source 3, and HVIL opened 0.87 s after the flow drop. | HVIL may open too early there. |
| `0x410` and `0x440` go out every 100 ms. On the truck they come every 50 ms. | A change on them shows up to 50 ms later than on the truck. |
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
| HVIL by source | the 40 endings of a charge in the corpus: 13 with source 11, 24 with 3, 2 with 4 and 1 with 14 | `interposer-review-2026-09-22/handle_pull_sequence.txt`; spec 6 |
| The close-out's other delays | the long captures and the corpus | `interposer-firmware/termination_ordering_raw.txt`; spec 7 |

**Pins:** `pins.json` pins the B2a and B2b captures and `reference.json` by
sha256. The permission and HVIL's delays were fitted on InfluxDB rows.
`pins.json` also pins the two extracts in reverse-it that hold them, and
`records.json`, the figures as the checks below read them. `fits.json` names the
four captures behind the permission. Their pins are in
`../fidelity/fit_captures.json`.

## Checks against real data

Commit `62bb8886`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results").

| Check | Result | Run file |
|---|---|---|
| `fid-stale-soc` (B2a) | **PASS.** The first SoC lasts 1.09 s, band 0.930 to 1.135. It reads 10.0 % low, band 4.0 to 20.5. The fill values are 1023.5 A and 8.19 V. | `fid-stale-soc.txt` |
| `fid-bms-reset` (B2b) | **PASS.** Ready drops at 1.55 s, band 1.397 to 1.692. It is back at 2.15 s, band 1.974 to 2.271. | `fid-bms-reset.txt` |
| `fid-charge-permission` (CP) | **PASS.** Against the four charges that reached 100 % SoC: the ramp falls 30.0 A per %, band 26.786 to 30.122. The step is at 98.2 % SoC, band 97.90 to 98.21, and lands on 10.8 A, band 10.0 to 11.25. 3.0 A comes at 99.5 %, band 99.46 to 99.64, and 0 A at 100 %, band 99.95 to 100. The highest cell changes nothing. `0x420` carries the value. | `fid-charge-permission.txt` |
| `fid-hvil-timing` (HV) | **PASS.** The modelled truck, with a charger that stops with each source. HVIL opens after the flow drop, both on the bus: source 11 at 0.0 s, band -0.12 to 0.14; source 3 at 0.9 s, band 0.73 to 1.13; source 14 at 0.55 s, band 0.41 to 0.61; source 4 at 1.0 s, band 0.82 to 1.11. | `fid-hvil-timing.txt` |
| Their can-fail | **PASS.** 3 of 3 changes to B2a, 2 of 2 to B2b, 6 of 6 to CP and 6 of 6 to HV fail their check. One of HV's is the model as it was until 2026-12-28. The unchanged models pass. | `fid-mutations.txt` |
| `fid-records` | **PASS.** The rows of the four charges and of the 40 endings read again from the extracts: 0 figures differ from `records.json` | `fid-records.txt` |
| `fid-reference` | **PASS**, at `2f3e44d5`. The 5 pinned captures measured again, from the archive: 0 figures differ from `reference.json` | `fid-reference.txt` |
| `fid-fit-captures` | **PASS**, at `4e554064`. The four charges that the permission was fitted on, and their extract, are their pins. Its can-fail catches 7 of 7 changes. | `fid-fit-captures.txt`, `fits-tests-can-fail.txt` |

- The bands are the captures' own range, with 0.1 s (one frame) added on each
  side for the times. The check prints them as provisional. The
  charge-interposer reviewer accepted them as they are on 2026-12-08.
- CP's bands are the four captures' own range. The check prints them as
  provisional. The rows are 60 s apart, so the step's place is only known to
  lie between two of them. Its band is what all four captures allow.
- CP is not an independent check: the curve was fitted on the same four
  charges.
- HV is not an independent check either: the delays were chosen inside the
  same endings' range. Its bands are that range with 0.1 s on each side. The
  check prints them as provisional. Source 14 rests on one ending, and source
  4 on two.
- **Not checked against real data by a committed check:** EPO's and the
  contactors' delays.
