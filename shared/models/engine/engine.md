# The engine and its ECM

`engine.py`, class `Engine`: the truck's engine and the ECM that runs it, as one
model. The ECM is in it because the truck's data shows the two only together.

## What it models

    J dw/dt = the engine's torque + the generator's torque

- **The shaft.** The engine and the generator turn as one, with J = 0.26 kg m2. All
  torques are in Nm at the shaft. Above 0, a torque speeds the shaft up.
- **Fuel on, throttle open:** the torque comes from a map of the speed and the
  throttle reading.
- **Fuel on, throttle closed:** up to a reading of 2.4 %, the ECM idles. Its
  governor aims at `idle_rpm`, and the torque takes the value that holds it. The
  torque never goes below a floor: -7 Nm at 1000 rpm and 12 Nm lower for each
  1000 rpm more.
- **Fuel off:** a drag of 41 to 49 Nm from 1300 to 2500 rpm, and 38 Nm below
  1000 rpm.
- **Anything between:** `fueling` goes from 1, fueled, to 0, cut off. The torque
  goes in proportion.
- **Starting.** Compression holds the shaft with 90 Nm until the engine fires. It
  fires after 0.10 s above 450 rpm, and then overshoots.
- **Stalling.** Below 240 rpm it stops running.

**The model does not predict when the ECM cuts the fuel.** What the ECM does in its
own tests is not known (user, 2026-12-28). A harness drives `fueling` and
`ecm_shift_nm`.

## Signals

It has no CAN port. The ECM's frames are on the OBD bus, and no product reads them.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `gen_torque_nm` | Nm | the shaft: the generator's torque on it | must be driven |
| `throttle_pct` | % | the throttle wire from the VCM, as the ECM reads it (`0x0C9` B4) | 0 |
| `fueling` | 0 to 1 | 1 fueled, 0 cut off | 1 |
| `ecm_shift_nm` | Nm | what the ECM adds or takes by itself | 0 |
| `run` | bool | the ECM may run the engine. False stops it | True |

| Output | Unit | Meaning |
|---|---|---|
| `rpm` | rpm | the shaft: its speed |
| `torque_nm` | Nm | the engine's torque on the shaft |
| `running` | bool | it runs on its own fuel |

- The first two inputs are real links: the shaft and the wire. The last three are
  a harness's switches. No other model drives them.
- **For the whole range from fueled to cut off,** move `ecm_shift_nm` between +20
  and -15 Nm as well as `fueling` between 1 and 0 (check E6).
- **As the fuel comes back,** the truck's torque goes about 20 Nm over the floor for
  a moment. To show that, set `ecm_shift_nm` to 20 with the step of `fueling` (E7).
- With the fuel off, a shift above 0 does nothing.

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `idle_rpm` | 750 | the speed that the ECM idles at. A harness may change it at any time |
| `rpm` | 0 | the speed at the start. Above 240 the engine is running |

The truck idles most often at 546, about 750, about 890 or about 1060 rpm. Its
target also changes while the engine runs. What sets it is not known.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The throttle body is not in the model. With the fuel off, the drag follows it: 0.57 Nm for each count of `0x3D1` B1. | Up to about 6 Nm either way with the fuel off. |
| The ECM varies the torque by itself at a closed throttle. The model gives one value for each speed. | Up to +20 and -15 Nm. `ecm_shift_nm` covers it. |
| On the truck the torque begins to fall 0.3 to 0.5 s before the cut-off bit is set. | A replay with the bit alone cuts the fuel too late. |
| In one of the smog pass's 24 segments (its first), the engine made about 52 Nm less than the map, at a reading of 76 counts and 1500 rpm. The ECM's own reading showed it too. The cause is not known. | The model is too strong there. |
| Above a reading of 128 counts the data is thin. | About a quarter of those windows are more than 25 Nm off. |
| Readings from 7 to 24 counts hardly occur. The model draws a line from the floor to the map. | Not known. |
| With the generator above -20 Nm at a closed throttle, the governor follows slowly. | The torque is about 5 Nm too high (median). |
| In the first 0.1 s after a step of the generator's torque, the truck's shaft moves about 15 rpm more than one stiff inertia gives. The cause is not known. | The model is that much too slow at first. |
| At a start, the truck's shaft rocks back to about -135 rpm in the dip. The model stops at 0. | The second crank peak starts from rest. |
| No temperature, no emissions and no speed limiter. | The truck reached 4945 rpm. What happens above that is not known. |

## Data it was fitted on

- **383 logs of the CAN archive,** `pins.json`: every truck log with the engine
  running and both the powertrain and the OBD bus. That is 20.9 h in 64 sessions.
- **Two halves.** Each log has a half in its pin. The sessions take turns in order
  of time: the model's figures are fitted on `fit` and judged on `check`.
- **The check half is not untouched.** Its scores were read while the model was
  made, and they led to changes of the model's shape: up to which reading the ECM
  idles, and from which reading the map holds. The lag of the fuel and the range of
  `ecm_shift_nm` were chosen with both halves in view. So the check half's results
  can be a little too good. New drives would settle it.
- **The backdriven data is nearly all one drive,** the smog pass of 2026-06-17. Its
  segments take turns, so the two halves have the same engine, the same day and
  the same script. **E4 to E7 are not an independent check.** The drag with the
  fuel off and the floor are fitted on that drive only.
- The fits and their outputs are in reverse-it, in
  `projects/vtrux/notes/artifacts/engine-model/`.

### The inertia

Two earlier fits gave 0.276 and 0.185 kg m2. Neither stands:

| Value | From | What is wrong with it |
|---|---|---|
| 0.276 | fuel off, with a drag that depends on the speed only | The throttle body moves the drag too, and it moves with the acceleration. With it in the fit, J is 0.254 to 0.263, by the fit's form and for windows of 0.05 to 1 s. |
| 0.185 | fuel on, with the ECM's own torque reading | The errors of that reading are in the acceleration too, which pulls J down. The same data solved the other way round gives 0.44 to 1.5. Such a fit does not measure J. |

- **A check that uses neither:** as the generator's torque steps by 70 Nm, the
  engine's own torque cannot jump. With 0.26 it goes on without a jump, within
  3 Nm, with the fuel on and off. With 0.232 it would have to jump by 8 Nm, and
  with 0.28 by 10 Nm the other way.
- A fit of the kink itself gives 0.232, because of the first 0.1 s (see "Known
  gaps").

## Checks against real data

`../fidelity/engine_check.py`, at commit `8767e408`, 2026-12-28: every check passes, and
its can-fail caught 12 of 12. The run file is `engine.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_8767e408/`.

The limits are gen-inhibit's, approved by the user on 2026-12-28 (Q135, Q136). They
are in reverse-it's `projects/vtrux/notes/engine-monitor-scoping.md`, step 3.
Torques are means over 0.2 s. "Fit half" is the half the model was fitted on.

| Check | Limit | Check half | Fit half |
|---|---|---|---|
| **E2** torque, fuel on, steady reading of 7 counts or more | 90 % within 25 Nm | 96.8 % of 46649 | 94.1 % |
| **E3** torque, reading 0 to 6 counts, fuel on | 90 % within 10 Nm | 95.0 % of 64046 | 94.2 % |
| **E4** torque, backdriven, fuel off | 90 % within 6 Nm | 96.7 % of 421 | 97.9 % |
| **E5** speed after 0.5 s, backdriven, fuel on | 90 % within 250 rpm | 96.9 % of 65 | 89.7 % of 68 |
| **E5** speed after 0.5 s, backdriven, fuel off | 90 % within 100 rpm | 94.4 % of 161 | 96.7 % |
| **E6** the range from fueled to cut off, backdriven at reading 0 | holds 99 % of the torque | 100.0 % of 675 | 98.0 % of 642 |

- **E1, the inertia:** 0.254 kg m2 (95 %: 0.250 to 0.258) from 881 windows of the
  smog pass with the fuel off. The model has 0.26, 2 % more. The finding holds: it
  lies within 2 % of that range.
- **E3 is a weak check in one way.** At a steady idle, any governor makes what the
  generator takes. Only the changes tell one from another. The model's idle speed
  is within 100 rpm of the truck's in 76 % of the windows, because the truck's
  target changes during a stretch and the model's does not.
- **E6 is just at its limit:** both halves together have 99.01 %. The range needs
  `ecm_shift_nm` from +20 to -15 Nm. Without it, the two ends hold 49 %. Those two
  figures were chosen by hand, with both halves in view, so this pass says little by
  itself. The middle 99 % of the fit half alone needs +28 to -13 Nm, and that range
  holds 100 % of the other half (`range_switch.txt`, beside the fits).
- **E7, the switch between E6's two ends:**

  | Largest change of torque in 0.1 / 0.2 / 0.3 s | Truck, median | Truck, 90 % | Model |
  |---|---|---|---|
  | the fuel goes off, 39 times | 19 / 22 / 25 Nm | 22 / 28 / 34 Nm | 57 / 58 / 58 Nm |
  | the fuel comes back, 8 times | 51 / 53 / 54 Nm | 55 / 58 / 58 Nm | 70 / 72 / 72 Nm |

  With a step of `fueling` alone, and no shift, the model gives 22 / 23 / 23 Nm and
  36 / 37 / 37 Nm. That is less than the truck's as the fuel comes back.
- **Not checked:** starts, stalls, and how the torque follows a change of the
  throttle. Their figures come from average traces of the same logs. A start of the
  model has the truck's median speed within about 120 rpm from 0.6 s on.

The tests of the model, `../fidelity/test_engine.py`: 13 pass, and the can-fail
caught 19 of 19 (`engine-tests-can-fail.txt`, the same run).
