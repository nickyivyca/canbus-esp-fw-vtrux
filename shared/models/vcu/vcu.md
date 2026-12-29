# The VCU

`vcu.py`, class `VCU`: the charge-control half of the Via VCU. It commands the
charger, calls the cutoff, and reacts when the charger stops.

"Spec" is the charge-interposer spec. Artifacts are in reverse-it, under
`projects/vtrux/notes/artifacts/`.

## What it models

- **`0x18EFC000`**, one frame in every 50 ms slot. `../python/vtrux_models/wire.py`
  has the page map. Every page but 00 is a hypothesis there. In a charge, six
  pages go out in rotation. Each of the frames below takes the slot of one of
  them.
- **A new command with the flow bit on.** The rotation stops. Page 00 goes out
  62 times and page 03.00 once. The rotation starts again at page 01. A newer
  command cuts the burst short.
- **A session's end.** These pages follow the flow drop, and then the VCU sends
  nothing until the next session:

  | | Handle pull in CHARGER mode | Charger's stop in CHARGER mode | Handle pull out of the hold |
  |---|---|---|---|
  | Low Power again, before the drop | none | none | 18 |
  | 00, flow bit off | 1 | 1 | 1 |
  | 03.00 | 9, B2 = 0 | 9, B2 = 1 | 1, B2 = 0 |
  | 03.05 | 1, B2 = 0 | 1, B2 = 1 | 1, B2 = 0 |
  | 03.06 | 1, B2 = 0 | 1, B2 = 2 | 1, B2 = 0 |
  | 03.07, B2 = 0 | 1 | 1 | 1 |
  | 00, STAND_BY | 1 | 1 | 5 |
  | 03.01 | 20, B2 = 1 | 4 with B2 = 1, 10 with 3, 6 with 1 | 20, B2 = 1 |

  In the model, B2 of 03.00 and 03.05 is the plug, as the charger's status last
  said.
- **The cutoff.** With `evap` set, it commands Low Power 1.2 s after the SoC
  reaches 80 %. Without it, it does so 2 s after `bcm_chg_max` falls to 3 A.
  The VCM reads both from the BMS's frames. `bcm_soc` has steps of 0.5 %, and the
  BMS model rounds to the nearest. So it reads 80.0 % from 79.75 % in the pack, and
  an evap session that starts there or above gets Low Power at 2.3 s.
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
  | 0 or 1 | no reaction: the charge goes on |

  STAND_BY follows the flow drop by 0.25 s out of the hold, or by 0.65 s in
  CHARGER mode.
- **A battery-led ending** (source 4). `bcm_epo` in `0x410` during a session
  makes the VCM drop the flow bit 0.14 s later. On the truck it was 0.14 and
  0.19 s, and the charger left state 12 only 0.28 to 0.30 s after the drop. There
  are two such endings, both on the original pack.
- **The HVIL line.** The VCM opens it after its flow drop, by the source it
  reacted to. `../bms/bms.md` has the table, and what is known of the wire. The
  line is closed again when the plug goes back in.
- **The BMS's charge wake.** The charger wakes the VCM, and the VCM wakes the BMS
  (user, 2026-12-28; `../bms/bms.md`, "The wires"). While the VCM is awake its
  output follows the charger's wake output at once. After its last command the VCM
  goes silent, and then the output falls, whatever the charger's does:

  | After the VCM's last command | Truck, a stop with the plug in | Model |
  |---|---|---|
  | its last `0x592` | 2.26 to 2.36 s (24) | 2.30 s |
  | `bcm_on_plug` falls | 0.39 to 0.76 s after that (26) | 0.49 s |
- **The start-up transient** (B1): Low Power 3.1 s after the first CHARGER
  command, for 63.4 s, then CHARGER again. It is off by default.

It sends nothing until `start()`.

## Ports and signals

**Port** `pt`: sends `0x18EFC000`. It reads:

- `0x18FFD4C0` page 0: the charger's state, its `shutdownSource` and
  `vehicleConnected`;
- `0x410`: the BMS's SoC and `bcm_epo`;
- `0x420`: `bcm_chg_max`.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `evse_wake` | level | the charger's wake output: 1 high, 0 low | must be driven |
| `spread_mv`, `vmin` | mV, V | for the log only: no wire of the truck. They go with the harness's log readers (reviewer, 2026-12-28) | none |

| Output | Unit | Meaning |
|---|---|---|
| `hvil_line` | level | the HVIL line to the pack: 1 high (closed), 0 low (open) |
| `bms_wake` | level | the BMS's charge wake: 1 high, 0 low |

A harness may also read its state as attributes, for its logs: `mode`, `flow`,
`complete_t`, `flow_off_t`, `flow_off_mode`, `flow_off_src`, `standby_t` and
`restarts`. No model may.

## Parameters and switches

| Name | Default | Meaning |
|---|---|---|
| `evap` | off | an evap purge is pending: the cutoff is at 80 % |
| `hvil_early` | off | the HVIL line opens 0.02 s before the flow drop, as `0x410` showed it in 5 of 13 pulls |
| `start_soc` | 50 | the SoC until the first `0x410`. At 80 or more with `evap`, the session is a start above the ceiling |
| `startup_transient` | off | B1 (user, 2026-12-08) |
| `transient_hold_s` | 63.4 | B1's Low Power time |
| `hold_dither` | on | B3 (charge-interposer reviewer, 2026-12-08). Off: the setpoint walks to 2.4 A |
| `cutoff_ilim_delay` | 155 | with B3 off, the time before that walk, in s |
| `dwells` | from `reference.json` | B3's times at 0 and at 2.9 A |
| `seed` | 7 | the seed of the noise and of the dwells |
| `hold_max_s` | 0 (off) | ends a hold after this time. It limits a run and is not the truck |
| `no_standby` | off | no STAND_BY is sent, and the rotation goes on after the flow drop's pages |
| `restart_on_replug` | off | a new session starts 2 s after the plug goes back in. The 2 s are not measured |
| `recommand_charger()` | | a test stimulus: CHARGER during a hold. No truck has shown it |

## Known gaps

| Gap | Direction of the error |
|---|---|
| **The end of a full charge.** The model's setpoint follows `bcm_chg_max` down to the cutoff. The truck stops following it at about 12.5 A, follows the highest cell from about 3.43 V, and commands Low Power with that cell at 3.590 to 3.595 V. | The model enters the hold too early: the highest cell is at about 3.457 V. A 3.610 V limit then has about 150 mV of margin, where the truck has 10 to 15 mV. |
| **A start above the ceiling, later than 45.5 s into the hold.** The one capture ends there, at a handle pull. That the model stays at 0 A in Low Power is an assumption. | Not known (spec 10, question 4). |
| **The charger's wake output does not wake the VCM.** The model runs from `start()` on, and only passes the output to the BMS. The ignition key is not modelled either: in 4 stops with the plug in the VCM stayed on, and the BMS's wake fell 0.4 s sooner. | At a plug-in the harness starts the session. After such a stop the BMS sends up to 0.8 s longer than those four did. |
| **A session's start.** Before the CHARGER command with the flow bit on, the truck sent CHARGER with the flow bit off for 166 to 178 frames (8.3 to 8.9 s), 03.05 and two pages 01. The charger reached state 12 in that time. The model starts at the CHARGER with the flow bit on. | A product that acts on CHARGER with the flow bit off sees nothing. |
| The setpoint is a fixed 19 A while charging. The truck's is about 18.1 to 18.75 A at a 52 % pilot, 14.85 to 15.0 A at 49 % and 9.7 A at 26 %. | Too high, most of all on a small EVSE. The charger's own limit is lower, so the current does not change. |
| Outside B3's hold, the setpoint has a random +/-0.25 A on it. | Its shape is not fitted. |
| B1 is off by default. The truck made the transient at 14 of 46 starts. Its hold was 63.2 to 71.7 s, and once 116.4 s. | A scenario must ask for B1, and for the longer hold. |
| **The length of a burst is a count.** On the truck it follows the charger: it ended 1.2 to 2.0 s after the charger was back in state 12. It was 55 to 64 frames where the charger came back once, 33 where it never left 12, and 103 where it left twice. | A charger that is out of state 12 for longer than about 1.5 s gets the setpoint page sooner than on the truck. |
| **Why sources 0 and 1 do not end a charge.** The model goes by the source. Whether the real VCU does, or goes by the moment (just after start-up, just after its own mode change), is not established. The logs fit both (decided 2026-10-03). | A departure with source 0 or 1 at another moment may end a charge on the truck. The model charges on. |
| **A charge fault led by the BMS** is not modelled (user, 2026-12-28), and with it a flow drop out of the hold with the plug in. The one capture of such a drop is `full-charge-then-fail`; see "A charge fault led by the BMS" below. The model commands STAND_BY 0.25 s after any flow drop out of the hold. That it sends B2 as at a stop in CHARGER mode is an assumption. | After such a fault, STAND_BY comes about 116.5 s too early. |
| **The silence after a session's last page.** The captures show it for 0.07 to 3.2 s, and then they end. That the VCU stays silent until the next session is an assumption. | Not known. |
| At one handle pull (`debuglog_M6`) the charger's plug flag went on and off after the flow drop, and the truck sent STAND_BY for 15.2 s before 03.01. The model sends it once. | The VCU goes silent too early at such a pull. |

Sources: the end of a full charge and the setpoints are the tester's findings
of 2026-10-20 (`interposer-firmware/vcu_taper_findings_20261020.md`, 17 real
charges; `charger_model_proposal_20261020.md`). The user ruled on 2026-10-21
that the simulator takes the new charger model after the port, and that the
taper is settled then. The start-up transients are spec 7's. The bursts were
measured on 2026-12-28 in the pinned captures
(`interposer-firmware/page00_burst_cadence.txt`), and the pages beside the
charger's status in them and in five more (`vcu_page_runs.txt`, same folder).
The 83 % start is spec 7's and
`interposer-firmware/above_ceiling_start_timeline.txt`.

### A charge fault led by the BMS

Not modelled. It is here for the day the models cover more faults. In
`full-charge-then-fail`, on that truck's original pack, before the battery swap:

1. The BMS raised alarm TYPE1 with the charge complete and the VCU in the hold.
2. 10.212 s later it raised TYPE3 and EPO together.
3. The VCU dropped the flow: LOW_POWER once with the flow bit off, then 03.00
   for 116.6 s (2331 frames), with the plug in.
4. The charger's status showed state 15 with `shutdownSource` 7, 0.18 s after the
   flow drop and 0.28 s after EPO.
5. When the plug came out, it sent 03.05, 03.06 and 03.07 once each, STAND_BY
   15 times and 03.01 20 times. Then it was silent.

Four more charges on the same pack had the same escalation, in mid-charge:
`truklog_M0`, `truklog_M1`, `truklog_M2` and `debuglog_M3`. TYPE3 came 10.165 to
10.259 s after TYPE1 in three of them, and 8.810 s in `truklog_M2`. The cause is
not known. Sources, in reverse-it `projects/vtrux/notes/specific-trucks/`:
`full-charge-then-fail-summary.md` and
`before-battery-swap-failed-charge-analysis.md`.

## Data it was fitted on

| Part | Captures | Where |
|---|---|---|
| B1 | `partstruck`, `debuglog_M3`, `evaplogattempt2`, `full-charge-then-fail`, `megearevse2`, `rainychargedebug3`, `scottsvalley2-16a`, `chargingafterturning` | `pins.json`, `reference.json` |
| B3 | `evap80`, `truk1log` | `pins.json`, `reference.json` |
| AC | `chargeagain3` (`vtrux_partstruck_chargeagain3`), the one capture of such a start | `pins.json`, `reference.json` |
| The pages (PG) | the eleven above, `extensioncable` (`vtruxextensioncabletest`) for the handle pull in CHARGER mode (`vtrux_newcharger` and `vtrux_newcharger_part2`, not pinned, show the same pages and counts), and `unplugging` (`vtruxunpluggingchargehandleendofcharge`) | `pins.json`, `reference.json` |
| The reaction's delays | the corpus | spec 6, 7; `interposer-firmware/termination_ordering_raw.txt` |

**Pins:** `pins.json` pins the thirteen captures (`../fidelity/README.md`, "The
captures") and `reference.json` by sha256.
The model reads its dwells from `reference.json`.

## Checks against real data

Commit `555c0da5`, 2026-12-28. The run files are in reverse-it (see
`../fidelity/README.md`, "Results").

| Check | Result | Run file |
|---|---|---|
| `fid-startup-transient` (B1) | **PASS.** Low Power comes 3.11 s after CHARGER, band 3.09 to 3.15. It lasts 63.4 s, band 63 to 72. Then CHARGER, in the captures' order. | `fid-startup-transient.txt` |
| `fid-hold-dither` (B3) | **PASS.** The ramp starts 158.85 s after Low Power, band 155.436 to 161.826. It lasts 21.6 s, band 21.005 to 21.904. The values after it are 0 and 2.9 A. Their median times are 1.8 s (band 1.8 to 2.1) and 9.0 s (band 8.402 to 9.910). | `fid-hold-dither.txt` |
| `fid-above-ceiling-start` (AC) | **PASS.** An 83 % start with `evap`, the handle pulled at the capture's time. Low Power comes 3.16 s after CHARGER, band 3.102 to 3.202. All 143 setpoints from the CHARGER to the hold's end are 0.0 A, as the capture's 142 are. The hold goes to STAND_BY, not back to CHARGER. | `fid-above-ceiling-start.txt` |
| `fid-vcu-pages` (PG) | **PASS.** Three sessions: a handle pull and a charger's stop in CHARGER mode, and a handle pull out of the hold. All 6 bursts are 62 frames, band 55 to 64. After a burst comes one page 03.00, and page 01 0.10 s after the last page 00, band 0.079 to 0.112. Each stop sends the captures' pages in the captures' order, with each page's frames in their range. STAND_BY comes 0.65, 0.65 and 0.25 s after the flow drop. Low Power goes out again 18 times before the pull out of the hold, band 14 to 18. | `fid-vcu-pages.txt` |
| Their can-fail | **PASS.** 4 of 4 changes to B1, 4 of 4 to B3, 5 of 5 to AC and 12 of 12 to PG fail their check. The unchanged models pass. | `fid-mutations.txt` |
| `fid-reference` | **PASS.** The 13 pinned captures measured again, from the archive: 0 figures differ from `reference.json` | `fid-reference.txt` |

- B1's bands are spec 3's. B3's are the captures' own range. The check prints
  them as provisional. The charge-interposer reviewer accepted them as they
  are on 2026-12-08.
- AC's band is the one capture's 3.152 s and one 50 ms frame slot either way.
  With one capture it is not a spread. The check prints it as provisional.
- PG's bands are the captures' own range, and the check prints them as
  provisional. The bursts are judged against the 33 in which the charger came
  back to state 12 once. A pull in CHARGER mode is in one pinned capture, a stop
  in CHARGER mode in five, and a pull out of the hold in four.
- AC judges the VCU's commands only. The charger's reported current in that
  session is 1.40 A, as on the truck (about 1.4 A). The pack's loss is less
  than the truck's: see `../loads/loads.md`, "Known gaps".
- The HVIL line and the BMS's charge wake are judged with the BMS, by
  `fid-hvil-timing` and `fid-wake-line` (`../bms/bms.md`).
- **Not checked against real data by a committed check:** the cutoff and the
  reaction's delays.
