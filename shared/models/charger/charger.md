# The charger

`charger.py`, class `Charger`: the Bel Fuse charger/inverter while it charges.
It obeys the VCU's command frame, delivers current and reports its state.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

- **The command.** Page 00 of `0x18EFC000` starts and stops the current: its
  mode selects what the charger does, and its flow bit ends the session. Page
  01 sets the current.
- **CHARGER mode.** The reported current is the lowest of the setpoint, the
  limit from the pilot, and the voltage loop.
- **Low Power mode.** The charger stays in state 12. It follows the setpoint
  under a cap of 6 A and never reports less than 1.4 A.
- **What it delivers is less than what it reports** (spec 9, P3a):
  delivered = (reported - 1.51) / 0.891, and never below 0 A. In the
  full-charge holds the DC power it reports is more than the real power measured
  at the EVSE (2026-10-10), so its report is too high there. The line is
  therefore fitted against the measured pack current plus the truck's loads.
- **Two dips out of state 12** that do not end a charge: one of 1.2 s, 0.4 s
  after it first charges (`shutdownSource` 0), and one of 1.0 s at each change
  between CHARGER and Low Power (`shutdownSource` 1).
- **The endings:** a handle pull (`shutdownSource` 11), an internal fault
  (3, then 14), and a stop with source 11 while the plug is still in.
- **The pilot timer**, in minutes. After a handle pull it goes to 0 only
  0.6 s after the VCU's STAND_BY. On the truck its first 0 came 0.2 to 1.3 s
  after STAND_BY in 29 of the 30 pulls where the corpus shows the reset, and
  15.7 s after it in the other (user, 2026-10-08). It never came before
  STAND_BY. In 12 more pulls no reset is seen within 120 s.

## Ports and signals

**Port** `pt`: reads `0x18EFC000`. It sends:

| Id | Period | What |
|---|---|---|
| `0x18FFD4C0` | 100 ms | one of 4 status pages in turn, so each page every 400 ms |
| `0x18FFD7C0`, `0x18FFD9C0` | 100 ms | voltages and currents; the current limit and the vehicle state |
| `0x18FFD5C0`, `0x18FFD8C0` | 900 ms | temperatures; the pilot |

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `pack_v` | V | the HV bus voltage at the charger | 0: no pack, and it delivers nothing |

| Output | Unit | Meaning |
|---|---|---|
| `delivered_current_a` | A | the current it delivers, + into the HV bus |
| `current` | A | the current it reports, + into the HV bus |
| `state` | | `BELINV_state` |

Connect `delivered_current_a` to the pack, never `current`.

## Parameters and switches

| Name | Default | Meaning |
|---|---|---|
| `pilot_duty` | 52 | the pilot's duty in %. 52 is a 32 A EVSE, 26 is a 16 A one |
| `evse_a` | from `pilot_duty` | the DC current limit: 8 A for each 26 % |
| `hold_a` | 6.0 | the cap in Low Power |
| `ac_v` | 240 | the line voltage it reports |
| `ramp_s` | 1.5 | the time constant of a change of current. No basis is recorded |
| `silent` | off | it sends nothing, and all else goes on |
| `pilot_start_min` | 0 | the pilot timer's value at the start |
| `pilot_reset_after_standby_s` | 0.6 | see above |
| `fault_flag_lead_s` | 0.3 | how long the fault flag comes before the state change. Negative: after it |
| `stop11_t` | none | when set, it stops with source 11 and the plug in |

A harness calls `unplug(t)`, `replug(t)` and `inject_fault(kind, t)`. The
fault kinds are `inverter`, `buckboost`, `hv_over` and `over_temp`.
`repeat_seen_t` is the time of the first CHARGER command after a Low Power.

## Known gaps

| Gap | Direction of the error |
|---|---|
| **The current limit** does not depend on the line voltage, and the reported current reaches it. On the truck the limit is a whole number of amps that follows duty and line voltage, and the charger reports less than it: a factor of 0.72 at a 26 % pilot, 0.925 at 52 %. | Too much current: 16 A reported at 52 % / 240 V, where the truck's reads about 14.7 A. The model charges about 10 % too fast. |
| **No retry after an internal fault** (B4). In 16 of 19 captured faults the charger went back to state 12 for 0.4 to 0.9 s before it stopped. | The model stops at once. Every such capture is from the charger that was replaced on 2026-05-03 (user, 2026-12-08). |
| A change of mode while a fault is set does not reset the charger. No capture shows such a change. | This is a modelling choice, not a measurement. |
| It does not see the contactors. With them open it still reports current while it has a pack voltage and a command. | It reports current where none can flow. |
| It never makes `shutdownSource` 4, the ending the battery starts. | That ending must come from the BMS model's faults, and the charger does not follow it. |
| Status pages 1 and 2 are sent with their fields at 0. | A product that reads them sees a converter that is not ready. |
| Pages 03.xx and 09 of the command are ignored. How the real charger reacts to them is not known. | Not known. |
| The dips and the pilot timer's reset have fixed times. The truck's vary: 0.8 to 1.2 s for the mode change, and 0.2 to 1.3 s for the reset, once 15.7 s. | Inside the measured range, except that one. |
| The AC current is worked out with a fixed 92 % efficiency at `ac_v`. The temperatures are constant. | Not fitted. |

Sources: the current limit is the tester's fit of 2026-10-20
(`interposer-firmware/charger_model_proposal_20261020.md`). The user ruled on
2026-10-21 that the simulator takes that model after the port.

## Data it was fitted on

| Part | Captures | Where |
|---|---|---|
| Delivered against reported current | the 60 s windows of nine main-truck charges, 2011 in all; RMSE 0.23 A | `charger_dc_error_fit.py` and `.txt`, phase 2 |
| The status pages' order and the fault flag's lead | 13 raw captures. Twelve hold a fault, and `vtrux_980charge` none | `interposer-firmware/charger_fault_flag_timing.txt` |
| The 6 A cap and the 1.4 A floor | the 80 % capture; `vtrux_partstruck_chargeagain3` | spec 4, 7 |
| The dips and the endings | the corpus | spec 6, 7, 9 |
| The pilot timer's reset | the 42 handle pulls of the corpus | `interposer-review-2026-09-22/pilot_timer_reset_order.txt`, which lists two of them twice |

**Pins:** `pins.json` pins 12 captures of internal faults. `reference.json`
holds the retry's figures (B4), as recorded data: the model does not use them.
The holds of `fid-full-charge-holds` are in `../loads/records.json`, pinned in
`../loads/pins.json`.

`fits.json` names every capture of the fits above, part by part, and their
extracts in reverse-it, by sha256. For the parts from the corpus these are all
the captures that the extract has a row for. Each capture's pin is in
`../fidelity/fit_captures.json`.

The parts truck is not in the delivered-current line. Its short start above the
ceiling (`vtrux_partstruck_chargeagain3`) was only compared with the line
afterwards.

## Checks against real data

Commit `bb1dcf23`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results").

| Check | Result | Run file |
|---|---|---|
| `fid-full-charge-holds` (FH, spec 9 P3a) | **PASS.** In Low Power, at the settled setpoint of each of eight full-charge holds (2.1 to 2.9 A), it reports the setpoint, also on the bus. What it delivers, less the loads' draw, gives a pack current inside the hold's own spread in 8 of 8. At a 0 A setpoint it reports 1.40 A and delivers nothing. | `fid-full-charge-holds.txt` |
| Its can-fail | **PASS.** 7 of 7 changes to the charger and the loads fail it. Among them: it delivers what it reports; it reports what it delivers; it delivers 0.3 A at a 0 A setpoint; the bus shows 0.1 A more. | `fid-mutations.txt` |
| `fid-reference` | **PASS**, at `2f3e44d5`. The 12 pinned captures measured again, from the archive: 0 figures differ from `reference.json` | `fid-reference.txt` |
| `fid-fit-captures` | **PASS**, at `4e554064`. The 49 captures of the fits, 99499269 frames, and their extracts are their pins. The 60 s means of the fits come out the same from the pinned frames, in 2580 windows of ten sessions. Its can-fail catches 7 of 7 changes. | `fid-fit-captures.txt`, `fits-tests-can-fail.txt` |

- FH judges the charger with the loads, and only in Low Power. The loads were
  fitted on the same holds with this charger's delivery line, so FH is not an
  independent check of that line. See `../loads/loads.md`.
- `fid-reference` checks only that the recorded figures are those of the
  captures.
- `fid-fit-captures` checks only that the data of the fits is the data that is
  pinned. It does not make the fits again.
- **Not checked against real data by a committed check:** the current in
  CHARGER mode, the dips, the endings, the pilot timer and the other frames.
  The charger also runs inside every fidelity check of the VCU and the BMS.
  Those checks do not judge its current or its frames.
