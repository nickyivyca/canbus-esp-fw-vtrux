# The VCU

`vcu.py`, class `VCU`: the charge-control half of the Via VCU. It commands the
charger, calls the cutoff, and reacts when the charger stops.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

- **`0x18EFC000`** at 20 Hz: six pages in rotation, and a burst of 20 frames
  of page 00 at each change of command. `../python/vtrux_models/wire.py` has
  the page map. Every page but 00 is a hypothesis there.
- **The cutoff.** With `evap` set, it commands Low Power 1.2 s after the SoC
  reaches 80 %. Without it, it does so 2 s after `bcm_chg_max` falls to 3 A.
- **The hold.** Low Power is a hold, not an end. The VCU never ends a session
  by itself (spec 7). In the hold it keeps the setpoint at 19.4 A for 158.6 s,
  ramps it to 0 A in 7 steps, and then switches between 0 and 2.9 A (B3).
- **A start above the ceiling** (AC): a session that starts at 80 % or more
  with `evap` set. Every setpoint is 0.0 A. Low Power comes 3.15 s after the
  CHARGER command and holds until the charger stops. B1 and B3 do not act in
  such a session. A session started by a replug is judged by the SoC it
  starts at (charge-interposer reviewer, 2026-12-28).
- **The reaction.** When the charger leaves state 12, the VCU drops the flow
  bit, and then commands STAND_BY. The delay depends on the charger's
  `shutdownSource`:

  | Source | Flow drop after |
  |---|---|
  | 11, the plug out | 0.95 s |
  | 11, the plug still in | 84 s |
  | 3 | 0.45 s |
  | 14 | 2.9 s |
  | 4 | 0.15 s |
  | 0 or 1 | no reaction: the charge goes on |

  STAND_BY follows the flow drop by 0.25 s out of the hold, or by 0.65 s in
  CHARGER mode.
- **The start-up transient** (B1): Low Power 3.1 s after the first CHARGER
  command, for 63.4 s, then CHARGER again. It is off by default.

It sends nothing until `start()`.

## Ports and signals

**Port** `pt`: sends `0x18EFC000`. It reads `0x18FFD4C0` page 0: the charger's
state, its `shutdownSource` and `vehicleConnected`.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `soc_pct` | % | the BMS's state of charge | must be driven |
| `chg_max` | A | the BMS's charge-current permission | must be driven |
| `spread_mv`, `vmin` | mV, V | for the log only | none |

The outputs are its own state: `mode`, `flow`, `complete_t`, `closeout_due`,
`flow_off_t`, `flow_off_mode`, `flow_off_src`, `standby_t` and `restarts`.
The BMS model reads them.

## Parameters and switches

| Name | Default | Meaning |
|---|---|---|
| `evap` | off | an evap purge is pending: the cutoff is at 80 % |
| `start_soc` | 50 | the SoC at the start. At 80 or more with `evap`, the session is a start above the ceiling |
| `startup_transient` | off | B1 (user, 2026-12-08) |
| `transient_hold_s` | 63.4 | B1's Low Power time |
| `hold_dither` | on | B3 (charge-interposer reviewer, 2026-12-08). Off: the setpoint walks to 2.4 A |
| `cutoff_ilim_delay` | 155 | with B3 off, the time before that walk, in s |
| `dwells` | from `reference.json` | B3's times at 0 and at 2.9 A |
| `seed` | 7 | the seed of the noise and of the dwells |
| `hold_max_s` | 0 (off) | ends a hold after this time. It limits a run and is not the truck |
| `no_standby` | off | no STAND_BY is sent |
| `restart_on_replug` | off | a new session starts 2 s after the plug goes back in. The 2 s are not measured |
| `recommand_charger()` | | a test stimulus: CHARGER during a hold. No truck has shown it |

## Known gaps

| Gap | Direction of the error |
|---|---|
| **The end of a full charge.** The model's setpoint follows `bcm_chg_max` down to the cutoff. The truck stops following it at about 12.5 A, follows the highest cell from about 3.43 V, and commands Low Power with that cell at 3.590 to 3.595 V. | The model enters the hold too early: the highest cell is at about 3.457 V. A 3.610 V limit then has about 150 mV of margin, where the truck has 10 to 15 mV. |
| **A start above the ceiling, later than 45.5 s into the hold.** The one capture ends there, at a handle pull. That the model stays at 0 A in Low Power is an assumption. | Not known (spec 10, question 4). |
| Before the CHARGER command with the flow bit on, the truck sent CHARGER with the flow bit off for 8.9 s at that start. The model starts with the flow bit on. | A product that acts on CHARGER with the flow bit off sees nothing. |
| The setpoint is a fixed 19 A while charging. The truck's is about 18.1 to 18.75 A at a 52 % pilot, 14.85 to 15.0 A at 49 % and 9.7 A at 26 %. | Too high, most of all on a small EVSE. The charger's own limit is lower, so the current does not change. |
| Outside B3's hold, the setpoint has a random +/-0.25 A on it. | Its shape is not fitted. |
| B1 is off by default. The truck made the transient at 14 of 46 starts. Its hold was 63.2 to 71.7 s, and once 116.4 s. | A scenario must ask for B1, and for the longer hold. |
| **The length of a burst.** The six pages in rotation stop during a burst of page 00, in the model and on the truck. The model's burst is 20 frames. At a new command with the flow bit on, the truck's was 55 to 64 frames in all but two cases, which were 33 and 103. | The setpoint page is away for about 1 s. On the truck it was away for 2.9 to 3.5 s at a burst of 55 to 64 frames, and for 6.0 to 6.4 s where a start-up transient followed the CHARGER. |
| After a burst, the truck's rotation starts again at page 01. The model's goes on from the page where it stopped. | The first setpoint after a burst can come up to 0.25 s late. |
| At a stop, the truck sends the flow drop in 1 frame, and STAND_BY in 1, 5 or 15. At three handle pulls out of the hold it sent Low Power again just before the flow drop, for 14 or 18 frames. The model's bursts are 20 frames, and STAND_BY cuts the flow drop's short. | More frames of page 00 than the truck. |
| Pages 03.00, 03.01 and 03.05 are not sent. | A product that reads them sees nothing. |

Sources: the end of a full charge and the setpoints are the tester's findings
of 2026-10-20 (`interposer-firmware/vcu_taper_findings_20261020.md`, 17 real
charges; `charger_model_proposal_20261020.md`). The user ruled on 2026-10-21
that the simulator takes the new charger model after the port, and that the
taper is settled then. The start-up transients are spec 7's. The bursts were
measured on 2026-12-28 in the eleven pinned captures
(`interposer-firmware/page00_burst_cadence.txt`).
The 83 % start is spec 7's and
`interposer-firmware/above_ceiling_start_timeline.txt`.

## Data it was fitted on

| Part | Captures | Where |
|---|---|---|
| B1 | `partstruck`, `debuglog_M3`, `evaplogattempt2`, `full-charge-then-fail`, `megearevse2`, `rainychargedebug3`, `scottsvalley2-16a`, `chargingafterturning` | `pins.json`, `reference.json` |
| B3 | `evap80`, `truk1log` | `pins.json`, `reference.json` |
| AC | `chargeagain3` (`vtrux_partstruck_chargeagain3`), the one capture of such a start | `pins.json`, `reference.json` |
| The reaction's delays | the corpus | spec 6, 7; `interposer-firmware/termination_ordering_raw.txt` |

**Pins:** `pins.json` pins the eleven captures and `reference.json` by sha256.
The model reads its dwells from `reference.json`.

## Checks against real data

Commit `2ccaee96`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results").

| Check | Result | Run file |
|---|---|---|
| `fid-startup-transient` (B1) | **PASS.** Low Power comes 3.11 s after CHARGER, band 3.09 to 3.15. It lasts 63.4 s, band 63 to 72. Then CHARGER, in the captures' order. | `fid-startup-transient.txt` |
| `fid-hold-dither` (B3) | **PASS.** The ramp starts 158.71 s after Low Power, band 155.436 to 161.826. It lasts 21.6 s, band 21.005 to 21.904. The values after it are 0 and 2.9 A. Their median times are 1.8 s (band 1.8 to 2.1) and 9.0 s (band 8.402 to 9.910). | `fid-hold-dither.txt` |
| `fid-above-ceiling-start` (AC) | **PASS.** An 83 % start with `evap`, the handle pulled at the capture's time. Low Power comes 3.16 s after CHARGER, band 3.102 to 3.202. All 160 setpoints from the CHARGER to the hold's end are 0.0 A, as the capture's 142 are. The hold goes to STAND_BY, not back to CHARGER. | `fid-above-ceiling-start.txt` |
| Their can-fail | **PASS.** 4 of 4 changes to B1, 4 of 4 to B3 and 5 of 5 to AC fail their check. One of the five is the model as it was before this commit. The unchanged models pass. | `fid-mutations.txt` |
| `fid-reference` | **PASS.** The 11 pinned captures measured again: 0 figures differ from `reference.json` | `fid-reference.txt` |

- B1's bands are spec 3's. B3's are the captures' own range. The check prints
  them as provisional. The charge-interposer reviewer accepted them as they
  are on 2026-12-08.
- AC's band is the one capture's 3.152 s and one 50 ms frame slot either way.
  With one capture it is not a spread. The check prints it as provisional.
- AC judges the VCU's commands only. The charger's reported current in that
  session is 1.40 A, as on the truck (about 1.4 A). The pack's loss is less
  than the truck's: see `../loads/loads.md`, "Known gaps".
- **Not checked against real data by a committed check:** the cutoff and the
  reaction's delays.
