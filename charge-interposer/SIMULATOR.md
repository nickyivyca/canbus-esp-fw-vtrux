# charge-interposer simulator

**Owner:** the charge-interposer modeler (the file map, `README.md`,
2026-12-28).

What the interposer's simulated truck and charger are, and where they differ
from the real ones. "Spec" is
`$REVERSE_IT_DIR/projects/vtrux/notes/charge-interposer-spec.md`. It is the
single source of truth for what the interposer does, and this file does not
repeat it.

| For | Read |
|---|---|
| each model: what it covers, its gaps, its checks against real data | its doc in `shared/models/`, listed below |
| the scenarios, and what each one shows | `run_scenario.py --list` |
| running the simulators, with or without the board | `run_scenario.py --help`; `fw_harness/README.md`, "Harness files in `charge-interposer/`" |
| the offline regression on real captures | `regress.py --help` and `regress.py --list` |
| replaying a capture onto a bus | the header of `replay.py` |
| test results | the tester's `VERIFICATION.md` entries (`README.md` has the path) |

## The bench

Three processes, on two CAN buses and one link that is not CAN:

```
   vehicle_sim.py  ==[ vehicle segment ]==  interposer_sim.py  ==[ charger segment ]==  charger_sim.py
   the truck            239.0.2.1:43213      the state machine      239.0.2.2:43214       the charger
         \________________________ HV cable / physics link ________________________/
                                    239.0.2.9:43215
```

- The real board takes the place of `interposer_sim.py`. The other two do not
  change.
- **The physics link is not a CAN bus.** It stands for the HV cable, which the
  interposer does not sit in. The charger sends the current it really
  delivers. The pack sends its voltage back.
- Without that link, a CAN frame would charge the pack. The interposer could
  then "charge the battery" by changing a status message.

## The models

The models are shared code, on `shared/main` under `shared/models/`.
`shared/models/MODELS.md` is their index and describes how a harness connects
them.

| Model | What it is | Doc |
|---|---|---|
| pack | the 116-cell A123 pack | `shared/models/pack/pack.md` |
| loads | the truck's HV loads and its 12 V load | `shared/models/loads/loads.md` |
| BMS | `0x410`, `0x411`, `0x420`, `0x430`, `0x440` | `shared/models/bms/bms.md` |
| VCM | the truck's vehicle controller: the charge command, `0x18EFC000`, and the evap flag, `0x649` | `shared/models/vcm/vcm.md` |
| charger | the Bel charger, `0x18FFD4C0` to `0x18FFD9C0` | `shared/models/charger/charger.md` |

**The harness runs the models from a pinned tag,** the `shared/models` entry
in `firmware/shared_pins.json`. It is 2026.12.31.2 (since `7e6fca77`,
2026-12-31). `vehicle_sim.py` and `charger_sim.py` are the processes around
the models. This folder holds no model code. Read a model's doc at the
pinned tag: the one on `shared/main` can be newer.

## Fidelity gaps that matter most here

Each model's doc has its full list, with sources. These are the ones that
bear on what the interposer decides, in the models at the pinned tag,
2026.12.31.2:

| Gap | What it means for a scenario |
|---|---|
| **Why the contactors close.** The simulated BMS closes them by itself, 6.1 s after its first `0x410`, as at the truck's plug-ins (5.96 to 6.25 s). That it needs no command is an assumption. No command comes before it on CAN, but a wired signal is possible (user, 2026-12-31). | No scenario shows a plug-in where the contactors stay open because such a signal is missing. |
| **The start after a replug.** The simulated VCM starts the new session 9.1 s after the first `0x410` of the BMS's new wake, as at a plug-in. That is an assumption: no capture shows a replug in one recording. | In `restart-after-standby` and `restart-no-standby`, the time from the replug to the second session is not measured on the truck. |
| **The end of a full charge.** The simulated VCM follows `bcm_chg_max` down and enters its hold with the highest cell at about 3.457 V. The truck's enters it at 3.590 to 3.595 V. | In `normal-full`, `imbalanced-full` and `balance-hold`, the margin to the 3.610 V trip is about 150 mV. On the truck it is 10 to 15 mV. |
| **A start above 80 % with an evap purge pending.** The simulated VCM commands 0 A, as the truck's did. The simulated pack loses 1.6 A with that truck's loads, where the truck's lost 2.9 A. The one capture ends 45.5 s into the hold. That the VCM stays at 0 A after that is an assumption. | In `evap-override-above-ceiling`, the pack drains too slowly before the override. The override comes 75 s in, later than the capture shows. |
| **The charger's current limit.** It does not depend on the line voltage, and the charger reaches it. | The simulated charge is about 10 % too fast at 32 A / 240 V. Events at a fixed time come at a higher SoC than on the truck. |
| **A charger fault** has no retry (user, 2026-12-08). In 16 of 19 captured faults, the charger went back to state 12 for 0.4 to 0.9 s before it stopped. Every such capture is from the charger replaced 2026-05-03. | No scenario shows the charger come back for a moment before a fault stops it. |
| **The start-up transient** is off by default (user, 2026-12-08). | Only the `b1-` scenarios show it. |
| **Pages 03.xx.** How the real charger reacts to them is not known. | No scenario can show an effect of them on the charger. |

The user ruled on 2026-10-21 that the simulator takes a new charger model
after the port, and that the end of a full charge is settled then (review
tracker, "Emulated test strategy: separate coverage from realism").

How close the models must be is spec 9 and 9.1.

## What a replay can and cannot show

- A replay of a capture shows that the interposer decides correctly on the
  truck's own frames.
- It cannot show what comes next. When the interposer overrides a stop, the
  captured charger still stops, because nobody told the real one to go on.
- The truck has never charged past the evap ceiling with a purge pending. So
  no capture shows it. The models in closed loop are the only source for it.

## Things that bit us

- **A virtual CAN bus is not automatically local.** `bus.py` sets the hop
  limit to 0 and refuses to start otherwise. Do not remove that guard. See
  `AGENTS.md`, "Simulators, virtual CAN buses and background processes".
- **Stop the simulators with `stop_all.sh`,** not with `pkill -f`. A pattern
  can match your own shell and miss the simulators.
- **The two segments must differ by port, not only by group.** On one port,
  each segment hears the other, and the interposer is bypassed.
  `bus.assert_segments_isolated()` refuses such a run.
- **The state machine runs on simulated time.** Its delays are vehicle time.
  Wall time divides each of them by `--time-scale`.
- **`bcm_mainc_stat` in `0x440` reads 12 while charging, and 11 while driving.**
  The BMS model sends 12 in a charge. It does not model a key-on. `0x410` has a
  signal of the same name, which stays 0 in a charge.
- **`bcm_alarm` TYPE2 is not a fault.** This pack has it set all the time
  (spec 6).
- **The charger leaves state 12 for a moment in a normal charge.** A real
  fault stays (spec 6, the 5 s debounce).
