# The VCM

`vcm.py`, class `VCM`: three behaviours of the VCM, the truck's vehicle
controller. Each has its own switch and its own sections below. Older text and
logs call the VCM the VCU or the HCU.

| Behaviour | Frames | Switch | Default | Used by |
|---|---|---|---|---|
| The charge control | `0x18EFC000` | `charge_control` | None: off, nothing sent | charge-interposer |
| The evap flag | `0x649` | `evap` sets the flag; the frame is always sent | flag 0 | charge-interposer |
| The generator command, with the speed loop | `0x051`, `0x644`, `0x617`, `0x5A0` | `gen_command` | None: off, nothing sent | gen-inhibit |

- **Port** `pt`: sends the frames above. With `gen_command` it reads `0x054`,
  the generator's speed. With `charge_control` it reads the charger's status and
  the BMS's `0x410` and `0x420`. Without both, it reads nothing.
- **Inputs, and the outputs** `hvil_line` and `bms_wake`: the charge control's
  ("The charge control", "Ports and signals"). Without `charge_control` no input
  must be driven.
- **Output** `failed_starts`: the engine starts that failed in this wake. It
  is 0 without `gen_command`.
- **Output** `throttle_pct`: the throttle wire to the ECM, in %. Connect it to
  `../engine/`.
- **Inputs** `load_throttle_pct` (default 0) and `load_ref_rpm` (default 1000): the
  load. A harness gives it ("The speed loop").

# The charge control

`charge_control.py`, class `ChargeControl`: the VCM's control of a charge. It
commands the charger, calls the cutoff, and reacts when the charger stops.

    vcm = VCM(clock, evap=True, charge_control=ChargeControl(start_soc=79.0))
    vcm.charge_control.start()

"Spec" in these sections is the charge-interposer spec. Artifacts are in
reverse-it, under `projects/vtrux/notes/artifacts/`. Until 2026-12-28 this was a
model of its own, `vcu/`, with the class `VCU`.

## What it models

- **`0x18EFC000`**, one frame in every 50 ms slot. `../python/vtrux_models/wire.py`
  has the page map. Every page but 00 is a hypothesis there. In a charge, six
  pages go out in rotation. Each of the frames below takes the slot of one of
  them.
- **A new command with the flow bit on.** The rotation stops. Page 00 goes out
  62 times and page 03.00 once. The rotation starts again at page 01. A newer
  command cuts the burst short.
- **A session's end.** These pages follow the flow drop, and then the VCM sends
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
- **The cutoff.** With the VCM's `evap` set, it commands Low Power 1.2 s after the
  BMS's fine SoC, `0x411`, reaches 80.00 %. On the truck it was 1.18 to 1.46 s (4
  charges). Without `evap`, it does so 2 s after `bcm_chg_max` falls to 3 A.
- **The SoC it goes by** is that fine SoC, not `bcm_soc`. Page 09 is its whole part:
  so in all but one of the page 09s of the pinned captures. `bcm_soc` is rounded to
  0.5 %, and in those four charges it read 80.0 % 29 to 35 s before the fine SoC did.
- **The hold.** Low Power is a hold, not an end. The VCM never ends a session
  by itself (spec 7). In the hold it keeps the setpoint at 19.4 A for 158.6 s,
  ramps it to 0 A in 7 steps, and then switches between 0 and 2.9 A (B3).
- **A start above the ceiling** (AC): a session that starts at 80 % or more
  with `evap` set. Every setpoint is 0.0 A. Low Power comes 3.15 s after the
  CHARGER command and holds until the charger stops. B1 and B3 do not act in
  such a session. A session started by a replug is judged by the SoC it
  starts at (charge-interposer reviewer, 2026-12-28).
- **The reaction.** When the charger leaves state 12, the VCM drops the flow
  bit, and then commands STAND_BY. The delay depends on the charger's
  `shutdownSource`:

  | Source | Flow drop after |
  |---|---|
  | 11, the plug out | 0.95 s |
  | 11, the plug still in | 84 s |
  | 3 | 0.45 s |
  | 0 or 1 | no reaction: the charge goes on |

  Source 14 is not a cause. The charger shows it only after the VCM's STAND_BY.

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

It sends no `0x18EFC000` until `start()`. `start()` stands for the truck's first CHARGER
command with the flow bit on. On the truck that comes about 9.1 s after the BMS's first
frame, once the BMS has closed the contactors and the charger is in state 12. So a harness
must call it after the closing (`../bms/bms.md`, "What the closing follows"). The VCM drives
`hvil_line` and `bms_wake` before `start()` too, and the BMS closes without it.

### A session after a replug

With `restart_on_replug`, the VCM starts the next session by itself after the plug goes
back in.

- **The session starts 9.1 s after the first `0x410` of the BMS's new wake.** The contactors
  have then been closed for 3 s. The figure comes from plug-in starts: the CHARGER command
  with the flow bit on came 8.64 to 10.67 s after the first `0x410`, median 9.08 s, and
  2.57 to 4.47 s after the contactors closed (44 starts,
  `interposer-firmware/bms_closing_records.json`).
- **No capture shows a replug in one recording.** That the VCM starts such a session as it
  does at a plug-in is an assumption.
- **A wake** is the first `0x410` after 0.5 s or more without one. It counts if it comes
  after the last session's flow drop and the BMS is still sending. So the BMS's boot after a
  slow pull counts if the plug comes back during it.
- **Without a new wake, no session starts.** This needs a plug that is back in before the
  BMS has lost its power, within about 0.5 s of the flow drop. The BMS then keeps its EPO, and
  its contactors stay open. The VCM waits. It holds the BMS's charge wake and the HVIL line
  high until the plug has been out again. It logs one line, "VCM: NO new session", 3 s after
  the replug. See "Known gaps".
- **The plug out again before the session starts** cancels it.
- It goes by the time only. If a fault keeps the contactors open, it starts the session all
  the same.

## Ports and signals

On the VCM's port `pt` it sends `0x18EFC000`. It reads:

- `0x18FFD4C0` page 0: the charger's state, its `shutdownSource` and
  `vehicleConnected`;
- `0x411`: the BMS's fine SoC;
- `0x410`: `bcm_epo`, and when the BMS wakes;
- `0x420`: `bcm_chg_max`;
- `0x430`: the highest and the lowest cell voltage, for the log only.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `evse_wake` | level | the charger's wake output: 1 high, 0 low | with `charge_control` it must be driven; without it, 0: no charger |

| Output | Unit | Meaning |
|---|---|---|
| `hvil_line` | level | the HVIL line to the pack: 1 high (closed), 0 low (open) |
| `bms_wake` | level | the BMS's charge wake: 1 high, 0 low |

Without `charge_control` the VCM holds `hvil_line` at 1 and `bms_wake` at 0.

A harness may also read its state as attributes of `vcm.charge_control`, for its
logs: `mode`, `flow`, `complete_t`, `flow_off_t`, `flow_off_mode`, `flow_off_src`,
`standby_t` and `restarts`. No model may.

## Parameters and switches

| Name | Default | Meaning |
|---|---|---|
| `evap` (of `VCM`) | off | an evap purge is pending: the cutoff is at 80 %. It sets the evap flag too |
| `hvil_early` | off | the HVIL line opens 0.02 s before the flow drop, as `0x410` showed it in 5 of 13 pulls |
| `start_soc` | 50 | the SoC until the first `0x411`. At 80 or more with `evap`, the session is a start above the ceiling |
| `startup_transient` | off | B1 (user, 2026-12-08) |
| `transient_hold_s` | 63.4 | B1's Low Power time |
| `hold_dither` | on | B3 (charge-interposer reviewer, 2026-12-08). Off: the setpoint walks to 2.4 A |
| `cutoff_ilim_delay` | 155 | with B3 off, the time before that walk, in s |
| `dwells` | from `charge_reference.json` | B3's times at 0 and at 2.9 A |
| `seed` | 7 | the seed of the noise and of the dwells |
| `hold_max_s` | 0 (off) | ends a hold after this time. It limits a run and is not the truck |
| `no_standby` | off | no STAND_BY is sent, and the rotation goes on after the flow drop's pages |
| `restart_on_replug` | off | a new session starts after the plug goes back in ("A session after a replug") |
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
| **The plug back in before the BMS has lost its power,** within about 0.5 s of the flow drop. No capture shows it. That no session starts then is an assumption. | The truck may charge there. The model does not until the plug has been out again. |
| **A start that fails** is not modelled (user, 2026-12-31). In `vtrux_980charge` the charger left state 12 five times in 10 s, each time with source 0. The VCM dropped the flow bit 0.53 s after the fifth time, and source 14 came only after that. In `vtrux_20260925_155857` it dropped the flow bit first, about 2 s into state 12. | The model's VCM never gives up a start. |
| **Source 11 with the plug in** (84 s): in both captured cases the charger was back in state 12 after 1.2 s, and the charge went on. Only `chargingafterturning` is a clean one, with both connected flags at 1 throughout. In `debuglog_M3` both read 0 on the pages from 0.4 to 2.0 s after the departure and 1 again at 2.4 s, with the pilot bit at 1. The 84 s of `chargingafterturning` ended with an internal fault, source 3. | The model's charger stays out of state 12, and its VCM ends the session. No capture shows that. |
| **Why sources 0 and 1 do not end a charge.** The model goes by the source. Whether the real VCM does, or goes by the moment (just after start-up, just after its own mode change), is not established. The logs fit both (decided 2026-10-03). | A departure with source 0 or 1 at another moment may end a charge on the truck. The model charges on. |
| **A charge fault led by the BMS** is not modelled (user, 2026-12-28), and with it a flow drop out of the hold with the plug in. The one capture of such a drop is `full-charge-then-fail`; see "A charge fault led by the BMS" below. The model commands STAND_BY 0.25 s after any flow drop out of the hold. That it sends B2 as at a stop in CHARGER mode is an assumption. | After such a fault, STAND_BY comes about 116.5 s too early. |
| **The silence after a session's last page.** The captures show it for 0.07 to 3.2 s, and then they end. That the VCM stays silent until the next session is an assumption. | Not known. |
| At one handle pull (`debuglog_M6`) the charger's plug flag went on and off after the flow drop, and the truck sent STAND_BY for 15.2 s before 03.01. The model sends it once. | The VCM goes silent too early at such a pull. |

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

1. The BMS raised alarm TYPE1 with the charge complete and the VCM in the hold.
2. 10.212 s later it raised TYPE3 and EPO together.
3. The VCM dropped the flow: LOW_POWER once with the flow bit off, then 03.00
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
| B1 | `partstruck`, `debuglog_M3`, `evaplogattempt2`, `full-charge-then-fail`, `megearevse2`, `rainychargedebug3`, `scottsvalley2-16a`, `chargingafterturning` | `charge_pins.json`, `charge_reference.json` |
| B3 | `evap80`, `truk1log` | `charge_pins.json`, `charge_reference.json` |
| AC | `chargeagain3` (`vtrux_partstruck_chargeagain3`), the one capture of such a start | `charge_pins.json`, `charge_reference.json` |
| The pages (PG) | the eleven above, `extensioncable` (`vtruxextensioncabletest`) for the handle pull in CHARGER mode (`vtrux_newcharger` and `vtrux_newcharger_part2`, not pinned, show the same pages and counts), and `unplugging` (`vtruxunpluggingchargehandleendofcharge`) | `charge_pins.json`, `charge_reference.json` |
| The reaction's delays | the corpus | spec 6, 7; `interposer-firmware/termination_ordering_raw.txt` |
| The fine SoC: the cutoff and page 09 | the 49 captures of `../fidelity/fit_captures.json`. Four of them have a cutoff at 80 % | `interposer-firmware/charge_events_records.json` |

**Pins:** `charge_pins.json` pins the thirteen captures (`../fidelity/README.md`,
"The captures") and `charge_reference.json` by sha256. It also pins
`charge_events_records.json`, and `charge_records.json`, its figures as the checks
of the reaction and the cutoff read them.
The model reads its dwells from `charge_reference.json`. `pins.json` and
`reference.json` are the generator command's.

## Checks against real data

Commit `f607e679`, 2026-12-31. The run files are in reverse-it (see
`../fidelity/README.md`, "Results"). The figures are those of `8e99668c`, but for EC's Low
Power, 0.01 s sooner. The session after a replug is judged with the BMS, by
`fid-bms-closing` (`../bms/bms.md`).

| Check | Result | Run file |
|---|---|---|
| `fid-startup-transient` (B1) | **PASS.** Low Power comes 3.11 s after CHARGER, band 3.09 to 3.15. It lasts 63.4 s, band 63 to 72. Then CHARGER, in the captures' order. | `fid-startup-transient.txt` |
| `fid-hold-dither` (B3) | **PASS.** The ramp starts 158.86 s after Low Power, band 155.436 to 161.826. It lasts 21.6 s, band 21.005 to 21.904. The values after it are 0 and 2.9 A. Their median times are 1.8 s (band 1.8 to 2.1) and 9.0 s (band 8.402 to 9.910). | `fid-hold-dither.txt` |
| `fid-above-ceiling-start` (AC) | **PASS.** An 83 % start with `evap`, the handle pulled at the capture's time. Low Power comes 3.16 s after CHARGER, band 3.102 to 3.202. All 143 setpoints from the CHARGER to the hold's end are 0.0 A, as the capture's 142 are. The hold goes to STAND_BY, not back to CHARGER. | `fid-above-ceiling-start.txt` |
| `fid-vcm-pages` (PG) | **PASS.** Three sessions: a handle pull and a charger's stop in CHARGER mode, and a handle pull out of the hold. All 6 bursts are 62 frames, band 55 to 64. After a burst comes one page 03.00, and page 01 0.10 s after the last page 00, band 0.079 to 0.112. Each stop sends the captures' pages in the captures' order, with each page's frames in their range. STAND_BY comes 0.65, 0.65 and 0.25 s after the flow drop. Low Power goes out again 18 times before the pull out of the hold, band 14 to 18. | `fid-vcm-pages.txt` |
| `fid-vcm-reaction` (ER) | **PASS.** Three sessions: a handle pull in CHARGER mode, one out of the hold, and a charger fault. The flow drop comes after the charger left state 12: source 11 at 1.0 s twice, band 0.767 to 1.305 (18 endings); source 3 at 0.5 s, band 0.178 to 0.710 (24 endings). At the 3 dips with source 0 and the one with source 1 the flow stays on, as in 37 of 38 and 36 of 36 on the truck. | `fid-vcm-reaction.txt` |
| `fid-evap-ceiling` (EC) | **PASS.** Two charges from 79.6 % SoC. With the evap flag, Low Power comes 1.24 s after the fine SoC reads 80.00 %, band 1.132 to 1.507 (4 captures). Without it no Low Power comes there, as in 13 captures. Page 09 is the whole part of the fine SoC in every page. The evap flag's part is below, in "The evap flag". | `fid-evap-ceiling.txt` |
| Their can-fail | **PASS.** 4 of 4 changes to B1, 4 of 4 to B3, 5 of 5 to AC, 12 of 12 to PG, 6 of 6 to ER and 7 of 7 to EC fail their check. The unchanged models pass. | `fid-mutations.txt` |
| `fid-reference` | **PASS.** The 13 pinned captures measured again, from the archive: 0 figures differ from `charge_reference.json` | `fid-reference.txt` |
| `fid-records` | **PASS.** The figures of ER and EC made again from their extract: 0 differ from `charge_records.json` | `fid-records.txt` |

- B1's bands are spec 3's. B3's are the captures' own range. The check prints
  them as provisional. The charge-interposer reviewer accepted them as they
  are on 2026-12-08.
- AC's band is the one capture's 3.152 s and one 50 ms frame slot either way.
  With one capture it is not a spread. The check prints it as provisional.
- PG's bands are the captures' own range, and the check prints them as
  provisional. The bursts are judged against the 33 in which the charger came
  back to state 12 once. A pull in CHARGER mode is in one pinned capture, a stop
  in CHARGER mode in five, and a pull out of the hold in four.
- AC judges the VCM's commands only. The charger's reported current in that
  session is 1.40 A, as on the truck (about 1.4 A). The pack's loss is less
  than the truck's: see `../loads/loads.md`, "Known gaps".
- The HVIL line and the BMS's charge wake are judged with the BMS, by
  `fid-hvil-timing` and `fid-wake-line` (`../bms/bms.md`).
- ER's and EC's bands are the captures' own range with 0.05 s, one slot of the VCM's
  frames, on each side. The check prints them as provisional. The charger's state comes
  on a page every 0.4 s, so the truck's own delays are known to 0.4 s only.
- ER is not an independent check: the delays were chosen inside the same endings'
  range.
- **Not checked against real data by a committed check:** the cutoff without `evap`
  and the reaction to source 11 with the plug in ("Known gaps").

# The evap flag

`0x649` VCM_EvapControl says whether an evap purge is pending. "Spec" in these
sections is the charge-interposer spec.

## What it models

- `0x649` every 10 ms, from the moment the model is made. In the pinned captures its
  median period is 9.8 to 10.0 ms.
- Byte 4 bit 7, `vcm_evap_active`: 1 for the whole session if a purge is
  pending, otherwise 0 (spec 3, 7).

## Parameters

- `evap` (default False): a purge is pending.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The other bytes are 0, the counter included. Their meaning during a charge is not known. | A product that checks the counter would see it stand still. |
| The flag does not change during a session. On the truck a flag at 1 read 0 in single frames, for 10 ms, near the start or the end of a session: 8 times in the pinned captures. | A product that acts on one frame at 0 is not tested. |

## Data it rests on

The flag was 1 from the first frame in the 3 captures with an evap ceiling,
and 0 in the 60 s before each of the other Low Power commands of the first
survey (spec 7). The sweep of 2026-12-08 found one start-up transient with
the flag at 1 (`vtrux_20260925_155857`). In the 49 pinned captures the flag is at 1
throughout in 4 and at 0 throughout in 45, but for the 8 single frames above.

**Pins:** `charge_pins.json` pins the extract with these figures and the period,
`charge_events_records.json`.

## Checks against real data

`fid-evap-ceiling` (EC) judges it, at `8e99668c`: **PASS.** `0x649` comes every 0.010 s,
band 0.0093 to 0.0105. The flag reads 1 in the session with a purge pending and 0 in the
other, and does not change. Three of the 7 changes to EC are to this frame. No check
judges its other bytes.

## The move into shared/models/

Nothing changed: at `1abf0c1f` it was compared with the flag that
charge-interposer/main 2571fc55 sent from its VCU class. See
`../fidelity/README.md`, "The move".

One order can differ. When a pass comes so late that several frames are due,
the order of `0x649` against `0x18EFC000` within that pass can change. The
frames of each id are the same.

# The generator command

`gen_command.py`, class `GenCommand`: `0x051` VCM_GenControl_0051, with which
the VCM starts the engine through the generator inverter and then loads the
generator. `speed_loop.py`, class `SpeedLoop`, gives the torque while the engine runs.
"Spec" in these sections is the gen-inhibit spec.

    VCM(clock, gen_command=GenCommand(start_at=12.0))

Deliver the inverter's `0x054` to the VCM's port. Without it every start
fails, because the VCM never sees the shaft turn. `vtrux_models.genset.GenSet` has the
VCM, the inverter and the engine wired together (`../MODELS.md`, "The generator set").

## What it models

- `0x051` every 10 ms on a fixed grid, with its rolling counter in B5.
- The start request, its retry and its give-up (next section).
- The torque while the engine runs, at idle and under load ("The speed loop").
- An engine that stalls ("A stall").
- `0x644` with each `0x051`: B6 is `0x90` from the request until the engine
  has caught, or until B0 goes back to `0x08` after a failed start. Otherwise
  it is `0xF0`.
- `0x617` with each tenth `0x051`: B7 is `0xC8`, no fault. `fault_at` makes it
  `0xCA` (section "The fault flag").
- `0x5A0` with each tenth `0x051`: B5 is the count of failed starts (section
  "The count of failed starts").

## The request

| Stage | Torque, counts | Speed reference, rpm | B0 | It ends |
|---|---|---|---|---|
| `s1` | 280 to 328 | 800 | `0x0B` | after 0.65 to 0.87 s |
| `p1` | the peak, 1600 to 1842 | 800 | `0x0B` | at 200 rpm, or after 0.50 s |
| `d1` | 64 to 177 | 800 | `0x0B` | after 0.10 to 0.17 s |
| `p2` | the peak | 800 | `0x0B` | at 500 rpm, or after 0.50 s |
| `d2` | 144 to 395 | 1200 | `0x0B` | at 900 rpm: caught. At time T: failed |
| `held`, after a failed start | 0 | 100 | `0x0B` | after T more |
| `back` | -200 | 0 | `0x08` | after 0.03 s |
| `idle` | 0 | 0 | `0x08` | 5.01 s after B0 went to `0x08`: the next request |
| `run`, after a catch | 0, then down to the speed loop's | 1000, or the load's | `0x0B` | at `stop_at`, or under 200 rpm: stalled |
| `stalled` | 0 | 100 | `0x0B` | after T; then `back` |
| `stop` | -240 | 100 | `0x0B` | after 0.50 s |

- **T** is the request's length when nothing turns: `s1` + `d1` + 1.5 s, 2.25
  to 2.54 s. It counts from the request's start.
- **From one failed request to the next:** 2 T + 5.01 s, 9.51 to 10.09 s.
- **The levels belong together.** On the truck all the torque levels, and the
  lengths of `s1` and `d1`, drift slowly with one quantity that the captures
  do not name. `peak` picks the row (`LEVELS`), and the model interpolates.
- **The give-up:** a start that fails is counted as B0 goes to `0x08`. At 101
  the VCM asks no more. A start that catches does not lower the count. A
  running engine that a fault stops is counted too ("The fault flag"), and so is one
  that stalls ("A stall").
- **After a catch** the torque stays 0 for 0.10 s, and falls by 970 counts a second
  until it meets the speed loop's. From 5 s after the catch a load counts.
- A speed reference comes one frame after its stage, as on the truck.
- The references are in rpm: the raw value less `0x7FFF` (C7). The torque in the
  same frame has its zero at `0x8000`.

## The speed loop

`speed_loop.py`. While the engine runs, the VCM's torque command follows from the
shaft's speed, the speed reference and the throttle reading. All three are inputs of the
loop. What sets the reference and the throttle on the truck is the power that is asked
for, and that is not modeled: a harness gives both, as `load_ref_rpm` and
`load_throttle_pct`.

**At idle** (reference 1000 and a reading of 0 to 6 counts, 2.4 %) the command is a fixed line
by speed. It has no lag, and it does not hold the engine at 1000 rpm.

| Speed, rpm | 500 and under | 600 | 680 | 750 | 1000 | above 1000 |
|---|---|---|---|---|---|---|
| Command, Nm | -25.0 | -28.3 | -33.4 | -34.0 | -35.3 | 5.24 lower for each 1000 rpm |

**Under load** the command has four parts:
1. minus the torque that the loop expects of the engine at this throttle reading
   (`FF_NM`), 0.15 s late and with a lag of 0.21 s;
2. minus 0.0111 Nm for each rpm that the speed is over the reference;
3. minus the integral of that error, 0.022 Nm for each rpm and second;
4. two limits: one by the throttle reading (`MOST_NM`), from -43 Nm at 6 counts to -350
   at 152 and more, and one by speed (`SLOW_NM`), from -25 Nm at 500 rpm to -350 at 1400.
   The command also does not get weaker than `LEAST_NM` while the engine is slow. The
   integral rests while one of them holds.

The limits by throttle were seen as flat levels in the overheat test. The rest was tuned on
half of the sessions. The parts describe the command; that the VCM's code has the same
parts is a hypothesis.

## A stall

Below 200 rpm the VCM takes a running engine for stalled. It then does what it does after a
start that failed: reference 100, B0 still `0x0B`, `0x644` at `0x90`, and after T B0 `0x08`,
one more on the count, and a new request 5.01 s later.

- **The limit:** in 29 stalls of the pinned logs the VCM acted at the first speed under 200 rpm.
  In 8 dips to 215 to 259 rpm it did not, and the engine came back by itself.
- `0x5A0` B1 and B2 read 2 and 4, as after a fault.

## The count of failed starts

`0x5A0`, DLC 8, every 100 ms, from the moment the model is made. The gen-inhibit
spec uses B5 in these places:
- **6.6:** the inhibit is released at a B5 of 90 or more.
- **7, gate condition 11:** the inhibit does not go live without a fresh
  `0x5A0`, or with B5 at 90 or more.
- **7, trip 5:** a live inhibit ends when `0x5A0` is lost for 1.0 s.

| Stage | B0 | B1 | B2 | B5 |
|---|---|---|---|---|
| `idle`, `back` | `0x02` | 0 | 0 | the count; it goes up by 1 as `back` begins |
| `s1`, `p1`, `d1`, `p2` | `0x02` | 0 | 1 | the count |
| `d2` | `0x06` | 0 | 2 | the count |
| `held` | `0x02` | 1 | 4 | the count, not yet up |
| `run` | `0x06` | 0 | 3; 5 from 5 s after the catch | the count |
| `stalled` | `0x02` | 2 | 4 | the count; it goes up by 1 as `back` begins |
| `stop` | `0x00` | 0 | 4 | the count |
| `cut`, `dropped` | `0x02` | 2 | 4 | the count; it goes up by 1 as `dropped` ends |
| `idle` after `stop_at` | `0x00` | 0 | 0 | the count |

B3 is `0x00` and B4 `0x03`. B6 and B7 are 0, as in all 2.0 million frames of the
archive. What B0 to B4 mean is not settled, and the DBC has no entry for this
frame. To test near a count, use `failed_starts`.

## The fault flag

`0x617` B7 at `0xCA` says that a VCM fault is active. The gen-inhibit spec uses
it in section 7, gate condition 3 and trip 1. In the model the flag is a test
input. No condition of the model raises it.

- From `fault_at`, B7 reads `0xCA`. From `fault_until`, it reads `0xC8` again.
  The change shows in the next `0x617`, up to 0.1 s later.
- **While the flag is up, the VCM starts no request.**
- **With the engine running, the VCM drops the generator:**

| Stage | Torque, counts | Speed reference, rpm | B0 | `0x644` B6 | It ends |
|---|---|---|---|---|---|
| `cut` | 0 | as before | `0x08` | `0xF0` | after 0.05 s |
| `dropped` | 0 | 100 | `0x08` | `0x90` | after T; then `0x5A0` B5 goes up by 1 |
| `idle` | 0 | 0 | `0x08` | `0xF0` | when the flag is down, 5.01 s or more later |

- **A flag that comes up during a request does not change that request.** No
  capture shows this case. If the engine then catches, the VCM drops it at once.
  A request that fails is counted as any other.

The archive has the flag 32 times in 23 sessions, without the two sessions that
had a laptop bridge on the bus:

| On the truck | The model |
|---|---|
| The flag comes from `0xC8` (15 times) or `0xC9` (11). In the other 6 its start is not in the capture, or the bus was quiet before it. | from `0xC8` only |
| It is seen for 1.0 to 383 s, median 28 s. Most captures lose the bus or end before the flag does. | as long as you ask |
| It ends while `0x617` goes on in 2 cases: after 29.5 s to `0xC9`, and after 44.8 s to `0xC8`. | to `0xC8` at `fault_until` |
| No other byte of `0x617` changes. | the same |
| No start request while the flag is up: no crank torque in 145,634 frames of `0x051`, and B0 is `0x08` or `0x10`. | the same, with B0 always `0x08` |
| With the engine running, 7 of 7: B0 goes to `0x08` with a torque of 0, from 0.17 s before to 0.11 s after the first `0xCA`. `0x617` comes each 0.25 s, so its first `0xCA` can be that late. | B0 up to 0.1 s before the first `0xCA` |
| `0x644` B6 goes to `0x90` 0 to 0.08 s after B0, and stays for 2.35 to 2.38 s. T at those peaks is 2.35 to 2.44 s. | 0.05 s after B0, for T |
| `0x5A0` B5 goes up by 1, seen 2.44 to 2.52 s after B0. | at the end of `dropped` |

C9 checks the stop. The other rows are not a committed check. (`fault_617.py`,
`.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/`.)

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `start` | True | False: the VCM never asks for the engine |
| `start_at` | 12.0 s | when the first request starts |
| `stop_at` | None | from then on the VCM asks no more, and stops an engine that runs. None: never |
| `peak` | 1736 | the peak, 1600 to 1842 counts; it sets the other levels. Another value is refused |
| `failed_starts` | 0 | the count at the start, to test near the give-up |
| `fault_at` | None | from then on `0x617` B7 reads `0xCA`, and the VCM drops a running engine and starts none. None: never |
| `fault_until` | None | from then on B7 reads `0xC8` again. None: the fault stays. Refused without a `fault_at` before it |

`gen_seconds` is gone. `stop_at` replaces it. `load` is gone too: the inputs
`load_throttle_pct` and `load_ref_rpm` replace it, and without them the engine idles.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The load is an input. On the truck the VCM moves the throttle and the reference with the power that is asked for and with what the engine does. | A run under load drifts off when the engine is not where the truck's was: the throttle does not answer it. Idle and pushes at idle are not touched by this. |
| Under load 76 % of the commands lie within 15 Nm of the truck's, and 93 % within 30 (G2). Far under the reference, as a load comes on, it is worse: 42 % within 15 Nm at 250 rpm and more under it. | Either way. Give a load as the truck does: the throttle comes up over 1 to 2 s, with the speed. |
| A load counts from 5 s after a catch. On the truck the reference left 1000 from 2.2 s after it. | The first load can be up to 3 s late. |
| In a stall the torque goes to 0 at once. On the truck it takes 0.03 to 0.4 s, and stays near -240 counts for part of that in some stalls. | A stalling engine is braked a little less than the truck's. |
| The levels do not drift during a run. The truck's peak rose from 1739 to 1759 in 101 blocked starts. | A long run of starts keeps one spacing. |
| In one failed start the truck's peak dropped to 1581 counts and climbed back to 1608. The model's peak is constant. | The peak is up to 27 counts too high there. |
| In 6 requests of the archive `s1` was longer than its level says, by up to 0.3 s. What makes it longer is not known. | The model's retry spacing is a little too regular. |
| `stop_at` during a request lets that request end first. What the truck does then was not measured. The `stop` stage rests on three stops, and on one of them the truck skipped it. | The stop's shape is approximate. |
| `0x5A0` B0 bit 1 is always 1 before `stop_at`. On the truck it is 0 in some sessions, in the requests of 2026-09-06 too. B3 and B4 do not change; on the truck a `0x03` moves between them at times. | A product that reads these bytes sees one case only. |
| `0x5A0` B2 is 3 and then 5 while the engine runs. On the truck it goes from 3 to 10 and back as the load changes, and leaves 3 from 2.0 s after the catch. | B2 says nothing about the load here. |
| `0x5A0` comes at the time of a `0x051`. On the truck it comes 0.4 to 3.7 ms after one, and its gaps run from 96 to 116 ms. | A product's 1.0 s window on `0x5A0` is tested with less spread. |
| A fault flag that comes up during a request changes nothing but `0x617`. No capture shows what the truck does then. | The VCM may crank for up to about 2.5 s longer than the truck's would. |
| After the flag goes down, the next request comes at once, or 5.01 s after `dropped`. No capture shows a request after a fault. | The time of that request says nothing about the truck. |
| `0x5A0` B1 is 2 in `cut` and `dropped`. On the truck it is 2 in 5 of the 7 cases, and 1 in the two where the fault came 0.5 to 0.6 s after the catch. | A product that reads B1 sees one case only. |
| `0x617` is sent at 10 Hz. The truck sends it at 4 Hz, and its B7 also reads `0xC9` at times, a state whose meaning is not known. | A product's timeout on `0x617` is tested less hard than on the truck. |
| The frames are on an exact 10 ms grid while the harness is on time. The truck's gaps run from 3.97 to 18.7 ms. | A product that must answer before the next frame gets more time than the shortest truck gap gives. |

## Data it rests on

**Pins:** `pins.json`, 18 captures. `reference.json` holds the figures measured
in them. `../fidelity/captures.py` reads them:
- 13 from the CAN log archive.
- Five as raw files from reverse-it, because the archive does not hold them:
  `truck_passive1`, `truck_passive2`, `truck_real3` and the two `witness_*`.

The table `LEVELS` and the lengths are fitted on the first 12 captures below,
and C3 checks the model on the same ones. The fault's stop is fitted on the last
six, and C9 checks it on them.

| Capture | Start requests |
|---|---|
| `truck_passive1`, `truck_passive2`, `truck_real3` (2026-09-06) | 3 caught, 6 blocked |
| `witness_20261213T202219`, `witness_20261215T223610` | 208 blocked, 5 caught |
| `vtruxgeneratoroverheattest` (2026-03-18) | 5 failed with no inhibitor, and caught ones |
| six head-unit logs, `vtrux_2026*` | caught ones, at peaks the others do not have |
| six logs of the parts truck, `vtrux_partstruck_*` (2026-04, 2026-05) | 7 faults with the engine running (C9 only) |

The three speed limits lie between the highest speed that did not end a stage
and the lowest that did, over the free requests of the archive: 198 and 201,
499 and 501, 899 and 902 rpm. (Script and output in reverse-it:
`artifacts/gene-vcm-model-checks/request_exits.py`, `.txt`.)

The rules for `0x617` rest on the 2026-09-06 runs with the inverter's fuse out:
B7 stayed at `0xC8` in all 176 frames.

**The speed loop and the stall** rest on `loop_pins.json`: 269 logs, and the old smog
script by its sha256.
- **The halves:** the sessions take turns in order of time. The loop was tuned on 30 s stretches
  of the fit half, and G2 is judged on the check half. These are not the halves of
  `../engine/pins.json`.
- **The idle line** is the median of every session but the smog pass, the check half too. So
  G1 is not independent.
- **The limits by throttle and by speed** were read from every session but the smog pass.
- The scripts and outputs are in reverse-it, in
  `projects/vtrux/notes/artifacts/engine-model/`: `vcm_loop_*.py`, `speed_loop_draft.py`,
  `under_reference.py` and `stall_frames.py`.

## Checks against real data

### G1, G2 and G4: the speed loop and the stall

`../fidelity/genset_check.py`, at commit `9515c0c6`, 2026-12-29 (run file
`genset.txt` in reverse-it, in `projects/vtrux/notes/artifacts/engine-model/runs/shared_models_9515c0c6/`).
Its can-fail caught 16 of 16. G3, G5 and G6 run the VCM with the
inverter and the engine: `../engine/engine.md`, "The generator set".

| Check | Limit | Result |
|---|---|---|
| **G1** the idle command, medians in bins of 50 rpm from 700 to 2750 | 1 Nm (user, Q136) | at most 0.10 Nm, 34 of 41 bins with data |
| **G2** the command under load, open loop over 30 s, check half | provisional: 70 % within 15 Nm, 90 % within 30 | 76.4 %, 93.0 % of 2.0 h |
| **G2** the same while the throttle moves by 15 counts or more in 1 s | provisional: 75 % within 30 Nm | 82.9 % of 586 s |
| **G4** 29 stalls: reference 100, `0x644`, B0, the next request, the count | provisional: 0.05 s, the same count | within 0.03 s, the same count |

"Provisional": approved by the user on 2026-12-29 (Q150), after the model was measured.

### C3: the request

**C3** of `../fidelity/gene_check.py`, at commit `582ac49e`, 2026-12-28. It gives
the model the truck's own `0x054`, one start request at a time, and compares
what the model commands with what the truck's VCM commanded. Every figure is
the pinned one, the finding holds, and the can-fail caught 15 of 15. C7, C8
and C9 below are from the same run. The run file is `gene.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_582ac49e_last2/`.

No request in these captures is left out. No spec says yet how close the model
must be, so C3 has no verdict.

| Figure | Blocked, 214 | Failed, 5 | Caught, 27 |
|---|---|---|---|
| ends the same way, with the same speed references | 214 | 5 | 27 |
| the crank torque ends after (truck) | 2.29 to 2.55 s | 2.25 s | 1.18 to 1.66 s |
| the same, model less truck | -0.016 to +0.012 s | -0.003 to +0.003 s | -0.012 to +0.004 s |
| any one stage's length, model less truck | -0.024 to +0.014 s | -0.003 to +0.003 s | -0.020 to +0.020 s |
| a torque level, model less truck | -3 to +4 counts | 0 to +27 | -2 to +3 |
| B0 leaves `0x0B` after the torque ends, model less truck | -0.015 to +0.011 s | -0.003 to +0.003 s | - |
| from there to the next request, model less truck | -0.007 to +0.004 s | -0.004 to +0.002 s | - |
| the load passes -100 counts, model less truck | - | - | -0.097 to +0.041 s |

**Finding, and it holds:** the VCM asks at a count of 100 failed starts, and at
101 it asks no more, in both captures that reach it (279 and 610 s with no
request after it).

Outside the pinned captures, the model ended 139 of 139 other free requests of
the archive as the truck did. That is not a committed check, and the speed
limits were measured on the same archive. (`request_corpus.py`, `.txt`.)

### C7: the zero of the speed reference, `0x051` B3-B4

The DBC gives it an offset of -32768, a zero of `0x8000`. C7 tests each zero from
`0x7FF0` to `0x800F` on the values that the VCM holds for 0.3 s or more. The
VCM sets a few values again and again, and set values are round numbers.

| Share of the held values, with B0 `0x0B`, that are multiples of 100 rpm | Pinned captures (C7) | Every third archived capture |
|---|---|---|
| times a value was held | 1007 | 1589 (0.5 s or more) |
| with a zero of `0x7FFF` | 84.1 % | 75.4 % |
| with a zero of `0x8000` or any other | at most 0.4 % | at most 0.5 % |

- **Finding, and it holds: the zero is `0x7FFF`,** as on `0x054`. The can-fail
  caught 4 of 4.
- **The set values** are 100, 600, 800, 1000, 1200, 1500 and 2900 rpm, and 3500
  in the archive. C7's list also has 2100 and 2400.
- **With B0 `0x08` the raw value is `0x7FFF`,** which is 0 rpm. With the old zero
  it read -1.
- **The speed after a catch does not settle it.** With a reference of 1000 rpm
  the shaft runs about 280 rpm below it (median of 1569 windows of 5 s). At
  1500 rpm it runs 9 rpm above it on average, and half of the 111 windows are
  more than 14 rpm below or 23 above. One count cannot be seen in that.
- **Not shown:** the zero that the inverter uses to read the reference.
- **The count was 1004 (84.3 %) before 2026-12-28.** Some values are held for
  exactly 0.3 s, and rounding then left some of them out. All of them count now.

The third column and the speeds are not a committed check. (`ref_051.py`,
`.txt`, beside the run folders.)

### C8: the count of failed starts, `0x5A0`

C8 compares `0x5A0` in C3's requests: the values that B0 bit 2, B1, B2 and B5
take, and how long after the change of `0x051` each of them changes.

| Figure | Blocked, 214 | Failed, 5 | Caught, 27 |
|---|---|---|---|
| the same values in the same order | 214 | 5 | 27 |
| B5 goes up by | 1 | 1 | 0 |
| B5 changes after B0 of `0x051` goes to `0x08` (truck) | 0.001 to 0.095 s | 0.003 to 0.093 s | - |
| the same (model) | 0.010 to 0.090 s | 0.010 s | - |
| B2 changes after its stage begins (truck) | 0.001 to 0.098 s | 0.003 to 0.091 s | 0.001 to 0.103 s |

- **Finding, and it holds:** B5 goes up by one in each start that failed, as B0
  of `0x051` goes back to `0x08`, and in no start that caught.
- `0x5A0` comes every 100.0 to 100.1 ms (the captures' medians) and has 8 bytes.
- The can-fail caught 12 of 12.

### C9: the stop as a fault comes up

C9 takes each fault that came up with the engine running. It gives the model the
truck's `0x054` from that start request on, and raises the fault as the truck's
B0 left `0x0B`. `load` is the truck's level there. Times are from B0.

| Figure, 7 stops | Truck | Model less truck |
|---|---|---|
| B0, torque, references and count after the stop | - | the same in 7 |
| `0x644` B6 goes to `0x90` | -0.003 to 0.079 s | -0.03 to +0.05 s |
| the last `0x90` | 2.35 to 2.46 s | -0.03 to +0.05 s |
| the reference goes to 100 rpm | 0.008 to 0.094 s | -0.03 to +0.05 s |
| the reference goes to 0 | 2.37 to 2.48 s | -0.03 to +0.05 s |
| B5 goes up by 1 | 2.44 to 2.52 s | -0.07 to +0.11 s |

- **Finding, and it holds:** a fault takes B0 to `0x08` with no torque after it,
  and B5 counts it. The VCM asks for no start in the 65,241 frames of `0x051`
  with the flag up.
- No spec says yet how close the model must be, so C9 has no verdict on the times.
- The can-fail caught 13 of 13.

The tests, `../fidelity/test_gene.py`, run the VCM, `Gene` and `Engine` in closed loop:
the engine starts at the crank stage, a blocked start is tried again after 9.59
s, the give-up, the count, the fault flag, a stall and a load. At `e7d8e053`, 32 pass,
and the can-fail caught 50 of 50. C3, C7, C8 and C9 ran there too, and every figure is the
pinned one.

## The move into shared/models/

See `../gene/gene.md`, "The move into shared/models/": the old
`bench_vehicle.py` of gen-inhibit/main 17ad4a56 and the models sent the same
frames at `beca9fdf`.

One case differs. After a pass more than 6 ms late, the old rig sent every
slot it had missed in a burst. The model drops them (`../MODELS.md`, "A
pass").
