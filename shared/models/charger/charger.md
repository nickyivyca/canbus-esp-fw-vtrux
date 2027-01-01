# The charger

`charger.py`, class `Charger`: the Bel Fuse charger/inverter while it charges.
It obeys the VCM's command frame, delivers current and reports its state.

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
  between CHARGER and Low Power (`shutdownSource` 1), 0.1 s after the command.
- **The endings:** a handle pull (`shutdownSource` 11), an internal fault
  (3, then 14), and a stop with source 11 while the plug is still in. The status
  page shows, each time up to 0.4 s late:

  | | Truck | Model |
  |---|---|---|
  | a pull: state 15, source 11, both connected flags 0 | in the same page | the same |
  | a pull: state 10, flow bit 0 | 0.8 to 1.2 s after that, by itself: 3 times up to 0.05 s before the VCM's flow drop. In 4 of 19 pulls that page read state 8 | state 10 after 1.0 s |
  | a fault: state 15, source 3, flow bit still 1 | until source 14 | the same |
  | source 14 | 0.32 to 0.73 s after the VCM's STAND_BY, with state 15 or 33 | after 0.32 s, with 33 at a pull and 15 at a fault |

  Source 14 is never the cause of an ending. It follows the VCM's STAND_BY at each.

- **The pilot timer**, in minutes. It goes to 0 only after the VCM's STAND_BY (user,
  2026-10-08), 0.16 s after it in the model. Its frame comes every 1.0 s. On the
  truck the first 0 came 0.18 to 1.27 s after the STAND_BY, at pulls and at faults
  with the plug in alike, and once after 15.7 s. After that the model's timer waits
  for the next command with the flow bit on.
- **The wake output,** which wakes the VCM. The VCM then wakes the BMS
  (`../bms/bms.md`, "The wires"). It is high from the plug-in on. Then:

  | Ending | Truck: the output falls, seen on the VCM's `0x592` | Model |
  |---|---|---|
  | handle pull (11) | 0.10 to 0.19 s after the flow drop (13 endings) | 0.14 s |
  | the plug left in | 3.68 to 4.10 s after the drop (3); 1.15 to 1.35 s after the charger's last frame (4) | 4.05 s |
  | the pilot lost after the drop | 1.08 s after `vehicleConnected` (2) | 1.08 s after the pilot |

  In the other endings with the plug in the VCM was silent before it could show
  the fall.
- **The control pilot decides whether the output comes back after a pull.** At the
  pull `evseConnected` goes to 0 first, and `pilotControlSignal` later. In 8 of the
  13 pulls the pilot was still there when the output fell, and the output came
  back, 0.43 to 0.92 s after the flow drop. In the other 5 the pilot was gone, and
  it stayed low (`interposer-firmware/charger_pilot_wake.txt`).

  | | `evseConnected` to the pilot's loss | The output |
  |---|---|---|
  | slow pull | 2.4 to 2.8 s (5; in 3 more the log does not show the loss) | comes back |
  | quick pull | 0.4 s (4) and 1.2 s (1) | stays low |

  Each time is up to 0.4 s uncertain, for the page. The model's output comes back
  at 0.75 s if the pilot is there then, and falls for good at 2.70 s (truck: 2.63
  to 2.87 s, 6 pulls). The final fall does not follow the pilot's loss: that came
  0.85 to 1.41 s before it, and once the last page still showed the pilot.
- **The default is a slow pull** (user, 2026-12-28). The user's routine is to
  press the lever, wait for the contactors to open, and then pull, though not
  every time. The captures agree: in 8 of the 13 pulls the BMS's contactors opened
  before the pilot was lost. In the other 5 the pilot was gone 0.2 to 1.3 s before
  they opened (`interposer-firmware/pull_routine.py` and `.txt`).
- **The VCM's stop alone does not lower the output.** In 28 endings with the plug in
  and the pilot there, the output stayed high on the charger's pages after the flow
  drop. It falls at the stop only with `evseConnected` lost.

## Ports and signals

**Port** `pt`: reads `0x18EFC000`. It sends:

| Id | Period | What |
|---|---|---|
| `0x18FFD4C0` | 100 ms | one of 4 status pages in turn, so each page every 400 ms |
| `0x18FFD7C0`, `0x18FFD9C0` | 100 ms | voltages and currents; the current limit and the vehicle state |
| `0x18FFD5C0`, `0x18FFD8C0` | 1000 ms | temperatures; the pilot |

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `pack_v` | V | the HV bus voltage at the charger | 0: no pack, and it delivers nothing |

| Output | Unit | Meaning |
|---|---|---|
| `delivered_current_a` | A | the current it delivers, + into the HV bus |
| `current` | A | the current it reports, + into the HV bus |
| `state` | | `BELINV_state` |
| `evse_wake` | level | its wake output: 1 high, 0 low. Connect it to the VCM (`../vcm/`). `wakeOutput` in `0x18FFD4C0` shows it |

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
| `pilot_reset_after_standby_s` | 0.16 | see above |
| `fault_flag_lead_s` | 0.3 | how long the fault flag comes before the state change. Negative: after it |
| `pilot_lost_s` | 2.4 | B2b: the time from the handle's button to the pilot's loss, for an `unplug()` that gives none. 2.4 is a slow pull, after which the BMS starts again (user, 2026-12-08 and 2026-12-28). 0.4 is a quick one, after which it stays silent |
| `stop11_t` | none | when set, it stops with source 11 and the plug in |

A harness calls `unplug(t)` or `unplug(t, pilot_s)`, `replug(t)` and
`inject_fault(kind, t)`. `PILOT_LOST_S` and `PILOT_LOST_QUICK_S` are the two
pulls' times. The
fault kinds are `inverter`, `buckboost`, `hv_over` and `over_temp`.
`repeat_seen_t` is the time of the first CHARGER command after a Low Power.

## Known gaps

| Gap | Direction of the error |
|---|---|
| **The current limit** does not depend on the line voltage, and the reported current reaches it. On the truck the limit is a whole number of amps that follows duty and line voltage, and the charger reports less than it: a factor of 0.72 at a 26 % pilot, 0.925 at 52 %. | Too much current: 16 A reported at 52 % / 240 V, where the truck's reads about 14.7 A. The model charges about 10 % too fast. |
| **No retry after an internal fault** (B4). In 16 of 19 captured faults the charger went back to state 12 for 0.4 to 0.9 s before it stopped. | The model stops at once. Every such capture is from the charger that was replaced on 2026-05-03 (user, 2026-12-08). |
| A change of mode while a fault is set does not reset the charger. No capture shows such a change. | This is a modelling choice, not a measurement. |
| It does not see the contactors. With them open it still reports current while it has a pack voltage and a command. | It reports current where none can flow. |
| It never makes `shutdownSource` 4, the ending the battery starts. After the VCM's flow drop it goes to state 11, where the truck's went to 15 with source 4. | A product sees the flow drop, and no source. |
| **The charger never goes silent.** On the truck its last frame came 0.98 to 2.88 s after the flow drop. | Its frames go on after the wake output has fallen. |
| **When the pilot decides** is not known. No capture has a pilot's loss between the wake output's fall and its return. The model asks at the return. | A pilot lost 0.14 to 0.75 s after the flow drop gives no return. The truck may give one. |
| **The button pressed and let go with the plug in** is not modelled. In `debuglog_M6` and `vtruxextensioncabletest` `evseConnected` came back. | Every `unplug()` ends the session until `replug()`. |
| A plug-out after the flow drop clears `evseConnected`. In the two such endings (`vtruxchargemegearevse`, `vtruxchargemegearevse2`) only the pilot and `vehicleConnected` went, and `evseConnected` stayed 1. | A product that reads `evseConnected` there sees it go. |
| Between state 10 and source 14 the truck showed state 8 or 1 on one page, in 10 of 16 pulls. The model stays in 10. | A product that acts on state 8 or 1 sees neither. |
| **A stop with source 11 and the plug in** (`stop11_t`) stays out of state 12. In both captured cases the charger was back after 1.2 s, and the charge went on. In only one of them did the connected flags stay at 1 (`../vcm/vcm.md`, "Known gaps"). | No capture shows the model's behaviour. |
| Status pages 1 and 2 are sent with their fields at 0. | A product that reads them sees a converter that is not ready. |
| Pages 03.xx and 09 of the command are ignored. How the real charger reacts to them is not known. | Not known. |
| The dips and the pilot timer's reset have fixed times. One start's dip lasted 2.4 s on the truck (`vtruxchargemegearevse`), and one reset came after 15.7 s, where the plug's flags went on and off (`debuglog_M6`). | Neither is shown. |
| The AC current is worked out with a fixed 92 % efficiency at `ac_v`. The temperatures are constant. | Not fitted. |

Sources: the current limit is the tester's fit of 2026-10-20
(`interposer-firmware/charger_model_proposal_20261020.md`). The user ruled on
2026-10-21 that the simulator takes that model after the port.

## Data it was fitted on

| Part | Captures | Where |
|---|---|---|
| The wake output | the endings of a charge in the corpus: 13 pulls and 27 others | `interposer-firmware/bms_wake_line.txt`; `bms_wake_chain.txt`; `charger_pilot_wake.txt`; `bms_wake_records.json`, pinned in `../bms/pins.json` |
| Delivered against reported current | the 60 s windows of nine main-truck charges, 2011 in all; RMSE 0.23 A | `charger_dc_error_fit.py` and `.txt`, phase 2 |
| The status pages' order and the fault flag's lead | 13 raw captures. Twelve hold a fault, and `vtrux_980charge` none | `interposer-firmware/charger_fault_flag_timing.txt` |
| The 6 A cap and the 1.4 A floor | the 80 % capture; `vtrux_partstruck_chargeagain3` | spec 4, 7 |
| The dips and the endings | the corpus; the times after a command, after STAND_BY and after a pull from the 49 pinned captures | spec 6, 7, 9; `interposer-firmware/charge_events_records.json` |
| The pilot timer's reset | the 42 handle pulls of the corpus | `interposer-review-2026-09-22/pilot_timer_reset_order.txt`, which lists two of them twice; the 0.16 s and the frame's 1.0 s from `interposer-firmware/charge_events_records.json` |

**Pins:** `pins.json` pins 12 captures of internal faults. `reference.json`
holds the retry's figures (B4), as recorded data: the model does not use them.
`pins.json` also pins `charge_events_records.json`, and `records.json`, its figures
as the checks of the dips and the endings read them.
The holds of `fid-full-charge-holds` are in `../loads/records.json`, pinned in
`../loads/pins.json`.

`fits.json` names every capture of the fits above, part by part, and their
extracts in reverse-it, by sha256. For the parts from the corpus these are all
the captures that the extract has a row for. Each capture's pin is in
`../fidelity/fit_captures.json`. The pins do not cover `0x592`, which shows the
fall of the wake output: the extracts hold it.

The parts truck is not in the delivered-current line. Its short start above the
ceiling (`vtrux_partstruck_chargeagain3`) was only compared with the line
afterwards.

## Checks against real data

Commit `8e99668c`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results"). `fid-charger-dips` and `fid-charger-endings` are
new there. The other checks gave the figures that they gave at `555c0da5`.

| Check | Result | Run file |
|---|---|---|
| `fid-full-charge-holds` (FH, spec 9 P3a) | **PASS.** In Low Power, at the settled setpoint of each of eight full-charge holds (2.1 to 2.9 A), it reports the setpoint, also on the bus. What it delivers, less the loads' draw, gives a pack current inside the hold's own spread in 8 of 8. At a 0 A setpoint it reports 1.40 A and delivers nothing. | `fid-full-charge-holds.txt` |
| `fid-wake-line` (WK) | **PASS.** Slow pull: the pilot reads 1 when the wake output falls, and the output comes back (truck: 8 of 8). `evseConnected` is lost 2.4 s before the pilot, band 2.301 to 2.902. Quick pull: the pilot reads 0, and the output stays low (truck: 5 of 5). There it is 0.4 s, band 0.299 to 1.300. The times on the BMS are in `../bms/bms.md`. | `fid-wake-line.txt` |
| `fid-charger-dips` (DP) | **PASS.** A charge with the start-up transient. The start's dip comes 0.4 s after the first state 12, band 0.371 to 0.421, and lasts 1.21 s, band 1.179 to 1.222 (truck: at 45 of 45 starts). At a change to CHARGER and at one to Low Power it leaves state 12 after 0.1 and 0.3 s, band 0.082 to 0.524, for 1.2 s, band 0.779 to 1.221 (truck: at 29 of 30 changes). The sources are 0 and 1. | `fid-charger-dips.txt` |
| `fid-charger-endings` (CE) | **PASS.** A pull in CHARGER mode, one out of the hold, and an internal fault. A pull: both connected flags go to 0 with source 11, state 15 lasts 1.2 s on the page, band 0.772 to 1.226, and state 10 with the flow bit off follows. Source 14 comes 0.35 s after STAND_BY, band 0.283 to 0.779, with state 33. A fault: the flow bit stays up, and source 14 comes after 0.45 s, band 0.265 to 0.535, with state 15. The pilot timer's 0 comes 0.35 to 0.75 s after STAND_BY, bands 0.265 to 1.324 for a pull and 0.132 to 1.141 with the plug in. Its minute is 60 s. | `fid-charger-endings.txt` |
| Their can-fail | **PASS.** 7 of 7 changes fail DP and 10 of 10 fail CE. 15 of 15 changes fail WK. 7 of 7 changes to the charger and the loads fail FH. Among them: it delivers what it reports; it reports what it delivers; it delivers 0.3 A at a 0 A setpoint; the bus shows 0.1 A more. | `fid-mutations.txt` |
| `fid-reference` | **PASS.** The 12 pinned captures measured again, from the archive: 0 figures differ from `reference.json` | `fid-reference.txt` |
| `fid-records` | **PASS.** The figures of DP and CE made again from their extract: 0 differ from `records.json` | `fid-records.txt` |
| `fid-fit-captures` | **PASS.** The 49 captures of the fits, 99499269 frames, and their extracts are their pins. The 60 s means of the fits come out the same from the pinned frames, in 2580 windows of ten sessions. Its can-fail catches 7 of 7 changes. | `fid-fit-captures.txt`, `fits-tests-can-fail.txt` |

- FH judges the charger with the loads, and only in Low Power. The loads were
  fitted on the same holds with this charger's delivery line, so FH is not an
  independent check of that line. See `../loads/loads.md`.
- The bands of DP and CE are the captures' own range with 0.02 or 0.05 s on each side,
  for the time of a page or of a VCM frame. The check prints them as provisional. The
  one start whose dip lasted 2.4 s and the one timer's 0 after 15.7 s are left out of
  them.
- DP and CE are not independent checks: the times were chosen inside the same events'
  range.
- `fid-reference` checks only that the recorded figures are those of the
  captures.
- `fid-fit-captures` checks only that the data of the fits is the data that is
  pinned. It does not make the fits again.
- **Not checked against real data by a committed check:** the current in
  CHARGER mode, which is known to be too high ("Known gaps"), a stop with source 11
  and the plug in, and the other frames.
  The charger also runs inside every fidelity check of the VCM and the BMS.
  Those checks do not judge its current or its frames.
