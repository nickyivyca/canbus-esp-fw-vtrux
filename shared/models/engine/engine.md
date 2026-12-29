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
  torque never goes below a floor. See "The runaway" for its shape.
- **The throttle closing:** the torque falls slowly, and the governor rests until the
  engine is back near idle. See "As the throttle closes".
- **Fuel off:** a drag that rises from 43 Nm at 1300 rpm to 52 at 2500 and 69 at
  3800. Below 1000 rpm it is 38 Nm.
- **On four of its six cylinders** the ECM keeps the valves of the other two shut. See
  "Four of the six cylinders".
- **Anything between:** `fueling` goes from 1, fueled, to 0, cut off. The torque
  goes in proportion.
- **Starting.** Compression holds the shaft with 90 Nm until the engine fires. It
  fires after 0.10 s above 450 rpm, and then overshoots.
- **Stalling.** Below 240 rpm it stops running.

**The model does not predict when the ECM cuts the fuel.** What the ECM does in its
own tests is not known (user, 2026-12-28). Nor does it predict when the ECM goes to
four cylinders. A harness drives `fueling`, `four_cylinders` and `ecm_shift_nm`.

## Signals

It has no CAN port. The ECM's frames are on the OBD bus, and no product reads them.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `gen_torque_nm` | Nm | the shaft: the generator's torque on it | must be driven |
| `throttle_pct` | % | the throttle wire from the VCM, as the ECM reads it (`0x0C9` B4) | 0 |
| `fueling` | 0 to 1 | 1 fueled, 0 cut off | 1 |
| `four_cylinders` | bool | the ECM runs the engine on four of its six cylinders | False |
| `ecm_shift_nm` | Nm | what the ECM adds or takes by itself. Its range of +24 to -3 Nm holds only backdriven, at a throttle reading of 0 | 0 |
| `run` | bool | the ECM may run the engine. False stops it | True |

| Output | Unit | Meaning |
|---|---|---|
| `rpm` | rpm | the shaft: its speed |
| `torque_nm` | Nm | the engine's torque on the shaft |
| `running` | bool | it runs on its own fuel |

- The first two inputs are real links: the shaft and the wire. `../gene/` drives the first
  and `../vcm/` the second (`../MODELS.md`, "The generator set"). The last four are
  a harness's switches. No other model drives them.
- **For the whole range from fueled to cut off,** move `ecm_shift_nm` between +24
  and -3 Nm as well as `fueling` between 1 and 0, in both modes of the cylinders
  (check E6).
- **That range holds only where it was measured:** the generator drives the engine, and the
  throttle reading is 0. With the throttle open, the truck was up to 67 Nm under the model
  in some drives. "Known gaps" names them. To show one, a harness sets `ecm_shift_nm` by hand.
- **As the fuel comes back,** the truck's torque goes about 20 Nm over the floor for
  a moment. To show that, set `ecm_shift_nm` above 0 with the step of `fueling` (E7).
- **To replay a log,** set `fueling` to 0 from 0.31 s before the cut-off bit comes
  on until it goes off. The truck's torque falls that much earlier (median).
- With the fuel off, a shift above 0 does nothing.

## Four of the six cylinders

The engine is GM's LV3, a 4.3 L V6. Its cylinder deactivation runs four of the six
cylinders. Earlier forms of this model called that mode "half of the cylinders", and the
input `half_cylinders`. The model's figures for it are the same.

`0x0C9` B5 says on the OBD bus which mode the truck is in. No copy on the powertrain
bus is known. The model takes the whole mode as one step: what the truck does while it
changes is not modeled.

| Where | Four cylinders, against all six | Where the truck's data is |
|---|---|---|
| fuel off | 11.5 Nm less drag | 2230 to 2550 rpm |
| fuel on, throttle closed, driven by the generator | the floor is 8 Nm higher | 1290 to 1850 rpm |
| fuel on, throttle open | 19 Nm less torque | readings 20 to 55 counts, 1200 to 1800 rpm |

- **Everywhere else the model carries the same figure on.** Above 2600 rpm the truck
  was only ever on all cylinders. So four cylinders up there is a guess.
- **When the truck does it:** in 13 % of the time at idle, in 17 to 28 % at readings
  of 25 to 50 counts, and hardly ever above 63 counts.
- **The mode is what the throttle body's two levels were.** An earlier form of this
  doc gave a drag of 0.57 Nm for each count of the throttle body. With the mode known,
  nothing of it is left (0.01 Nm).

## As the throttle closes

After a change of the throttle wire, the torque waits 0.05 s and then follows with one
lag. There are two lags:

| When | Lag |
|---|---|
| the throttle opens, or closes to a reading of 44 counts (17.3 %) or more | 0.07 s |
| it closes to a reading under 44 counts, for 1 s after the reading last fell | 0.28 s |

- **Measured on the fit half alone.** After the reading has come to rest at 0 to 6 counts,
  the rest of the way is one exponential with 0.26 s (5 to 95 %: 0.24 to 0.28; 262 closings).
  No figure of the model is in that. A fit of the whole move, with the model's own static torque, gives
  0.28 to 0.32 s and the 44 counts. 0.28 s is in both ranges.
- **Why the long lag is not used as the throttle opens.** The same fit on the openings of the fit
  half gives 0.03 to 0.04 s after a delay of 0.03 s, where both readings are 25 counts or more (118
  moves). From readings under 25 counts (57 moves), the torque goes up together with the reading. On a
  closing to under 25 counts, half of the torque is gone 0.24 s after half of the reading.
- **Why not for every closing.** Where both readings are 25 counts or more, the torque of a closing
  follows with 0.06 s (202 moves).
- **It does not get shorter with speed.** The time is 0.16 s at 1000 to 1500 rpm, 0.26 s to 1900 rpm
  and 0.32 s above. If the cylinders alone emptied the manifold, it would go the other way.
- **The air is quicker than the torque:** the fuel flow per turn falls with 0.18 s and the
  manifold pressure with 0.20 s. What takes the torque longer is not known.
- **At a closed throttle with no closing before,** the lag stays 0.07 s. The floor and the governor
  were fitted with it. With 0.28 s there too, the old script's cycles took 2.82 s against the
  truck's 3.39 (`closing_first_form_G5.txt`, beside the fits). That was an earlier form of this
  model, and its code was not kept, so no committed check gives that figure.
- **The governor's slow part rests in the run-down.** On the truck, the torque does not learn downward as the
  engine comes down to idle. So in the model it rests from the closing on. Two things end the rest:
  - the speed is within 100 rpm of `idle_rpm`, at any time;
  - the speed falls by less than 100 rpm in a second. This counts only from 1 s after the reading
    last fell (`CLOSING_S`).

  On the fit half, every figure from 25 to 100 rpm gives the same error within 0.2 Nm. A governor
  that learns all the way is 3 Nm worse.

## The runaway: a fixed torque that holds no speed

The floor on all cylinders, with the fuel on and the throttle closed:

| rpm | 500 | 1300 | 1700 | 2100 | 2500 | 3000 | 4000 | 4300 | 4800 and more |
|---|---|---|---|---|---|---|---|---|---|
| Nm | -1 | -4 | -15 | -26 | -28 | -14 | -13 | -17 | -27 |

- **From 2500 to 4000 rpm the engine brakes less as it turns faster.** So in the
  model, a fixed torque of more than 28 Nm carries it from there to over 4800 rpm. On
  the truck, 43 Nm took it from 1800 to 4946 rpm in 5.6 s.
- **Above 3100 rpm, all the data is that one push,** segment T25 of the smog pass:
  19 windows. Two more segments go to about 3060 and 2830 rpm, and the same fall
  begins there.
- **Above 4800 rpm the floor stays at -27 Nm.** The truck braked with 35 to 38 Nm
  from 4890 rpm on. The model brakes less, which is the safe side for a torque cap.
- **The floor is a fit through pushes that differ.** Two pushes of segment T29 braked
  with about 36 Nm at 2700 to 2800 rpm, where the others had 17 to 20 Nm. The model
  goes about 900 rpm too fast in those two. At 1700 to 2500 rpm single windows made up
  to 23 Nm more than the floor. `ecm_shift_nm` covers both. For a cap's worst case,
  use +24 Nm.
- **The cut-off end above 2700 rpm is from the same push:** 69 Nm at 3800 rpm. Between
  2700 and 3700 rpm it is a line.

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
| At idle on four cylinders, the truck's torque swings by itself with a period of about 0.4 s. | The model's is smooth. About one window of 0.2 s in seven is more than 10 Nm from the truck's own mean. |
| The change from one mode of the cylinders to the other. | Not known. The model steps. |
| The ECM varies the torque by itself at a closed throttle. The model gives one value for each speed. | Up to +23 and -2 Nm. `ecm_shift_nm` covers it. |
| On the truck the torque falls 0.31 s (median; 0.21 to 0.43 s) before the cut-off bit is set. The ECM cuts the cylinders one after another before it. See "What the search found". | A replay with the bit alone cuts the fuel too late. |
| **Backdriven at a closed throttle, the ECM at times gives about 30 % extra fuel,** and the engine then brakes less. The model has one floor for both. See "What the search found". | The fast pushes reach a highest speed from 425 rpm too low to 910 rpm too high (E8). |
| **A cold engine can get less air at the same throttle reading.** 8 cold logs show it. One is the first segment of the smog pass, T0: at a reading of 76 counts and 1500 rpm, each turn takes in about 20 % less air than in other logs. Other logs as cold do not show it. No bit on the OBD bus marks it in every log. The cause is not known. A test would show it: a cold start held at one reading until it ends, with the spark (PID 0E) and the catalyst's temperature (PID 3C) polled. | The model is 33 to 67 Nm too strong there, and about 50 in T0. The range of `ecm_shift_nm` does not cover it: set about -50 Nm by hand. |
| **In two sessions, 2026-05-13 and 2026-07-26, the ECM reports up to about 200 Nm more torque than the shaft gets.** The spark is then at 6 to 16 degrees. About 20 to 30 is usual. A guess, not shown: the ECM protects the engine against knock. GM's own knock retard, read with a scan tool, would show it. | The model is 10 to 31 Nm too strong (medians of the logs). The range of `ecm_shift_nm` does not cover it. |
| **Above a reading of 128 counts the reading does not set the air.** At the same reading and speed, the air that each turn takes in differs from log to log. What the ECM sets it by is not known. The data is thin too: 12 minutes of steady readings, and none over 199 counts. | About a quarter of those windows are more than 25 Nm off, to both sides. With the torque taken from the air, the error falls from 17.9 to 11.8 Nm rms at 128 to 159 counts, and from 21.3 to 16.5 up to 199. The range of `ecm_shift_nm` does not cover it. |
| **Light throttle, readings from 7 to 24 counts, as the throttle opens.** The reading and the speed do not set the truck's torque there. At 13 to 16 counts and 1000 to 1200 rpm, its median is 34 Nm with less than 30 Nm on the generator, and 82 Nm with 60 to 90. This does not show that the load is the cause: at a steady speed the engine's torque equals the load, whatever the ECM does. The ECM opens the throttle body further by itself. The model draws a line from the floor to the map. How the ECM does it is not known, and nor is whether the load or the fuel moves first. A test would show the cause: a steady reading of 10 to 20 counts while the generator's load steps. | The model is too weak: by 18 Nm (median) as the reading rises, and by 22 Nm steady. |
| As the throttle shuts and in the run-down after it, the torque of a single closing differs from the model's (E9). | 90 % are within 25 Nm as it shuts. The median is 1 Nm too low as it shuts and 5 Nm too low in the run-down. |
| With the generator above -20 Nm at a closed throttle, the governor follows slowly. | The torque is about 4 Nm too high (median). |
| In the first 0.1 s after a step of the generator's torque, the truck's shaft moves about 15 rpm more than one stiff inertia gives. The cause is not known. | The model is that much too slow at first. |
| At a start, the truck's shaft rocks back to about -135 rpm in the dip. The model stops at 0. | The second crank peak starts from rest. |
| No temperature, no emissions and no speed limiter. | The truck reached 4945 rpm. What happens above that is not known. |

No committed check gives the figures of four of these gaps. Their outputs are beside the fits:

- light throttle: `low_load.txt` and `low_after.txt`;
- a cold engine: `high_reading.txt`, `cold_hold.txt` and `cold_bits.txt`;
- the two sessions: `ecm_over.txt`;
- readings above 128 counts: `high_reading.txt`.

## What the search found

In December 2026 the logs were searched for the causes of the model's largest errors. **Nothing in this
section is in the model.** No committed check gives these figures. The files named are beside the fits.

The fuel figures come from the ECM's fuel frame on the OBD bus, see `field_1ed_layout.txt`.

**Before the cut-off bit, the ECM cuts the cylinders in steps** (49 cuts, `cut_steps.txt`):

- On all cylinders the fuel flow falls to 1/2, 1/3, 1/6 and 0. In the other mode it falls to about 3/8,
  1/6 and 0.
- The first step comes 0.34 s before the bit (median; 0.23 to 0.53). All fuel is off 0.05 s before it.
- The torque follows the share of the fuel that is left. On 29 cuts, a torque in proportion to it is off by
  2.9 Nm rms. With the bit taken 0.31 s early it is 6.7 Nm (`cut_torque_follow.txt`).

**Backdriven at a closed throttle, the ECM has two states** (`mixture_switch.txt`, `push_replay.txt`):

- One is the normal mixture. It is that of normal drives at the same speed and manifold pressure.
- In the other the ECM gives about 30 % more fuel to the same air. The air/fuel ratio that it asks for stays the same.
- With the extra fuel the engine brakes 10 to 12 Nm less, from 1600 to 2500 rpm.
- **The extra fuel marks the state. It is not shown to be the cause.** In normal drives, just after the throttle
  shuts, the same extra fuel changes the torque by -3 to +3 Nm (`closing_controls.txt`).
- What makes the ECM change from one to the other is not known. No field on the powertrain bus shows it.

**The two together account for the spread of the fast pushes.** A replay with the measured share of the fuel,
and with one floor for each state, was fitted without the segments T28 and T29:

| The seven fast pushes of T28 and T29 | Error of the highest speed, rms |
|---|---|
| the floor of this model | 465 rpm |
| with the share of the fuel and the two floors | 47 rpm (the worst: 96 too low) |
| the same, with the state of another push | 376 rpm (`push_controls.txt`) |

- **The model cannot use this yet.** The state was measured in each push. Nothing known predicts it, so a harness
  has no way to tell the model which floor to take.
- **Nothing above about 3000 rpm is checked independently.** The highest speeds of these seven pushes are 2790 to
  3067 rpm. Only T25 goes higher, and it is in that fit. So the 47 rpm says nothing about a runaway.
- **A second fit, on every other segment, shows how much depends on the data** (`push_controls.txt`, part 5). It leaves
  out half of the segments, T25 and T29 among them, and has no data over 3045 rpm. It ends T25's runaway 712 rpm under
  the truck's 4944. It ends T29's five pushes 23 to 154 rpm too low.

## Data it was fitted on

- **383 logs of the CAN archive,** `pins.json`: every truck log with the engine
  running and both the powertrain and the OBD bus. That is 20.9 h in 64 sessions.
- **Two halves.** Each log has a half in its pin. The sessions take turns in order
  of time: the model's figures are fitted on `fit` and judged on `check`.
- **The check half is not untouched.** Its scores were read while the model was
  made, and they led to changes of the model's shape: up to which reading the ECM
  idles, and from which reading the map holds. The lag of the fuel was chosen with
  both halves in view. So the check half's results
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
| 0.276 | fuel off, with a drag that depends on the speed only | It mixes the two modes of the cylinders, whose drag differs by 11.5 Nm. |
| 0.185 | fuel on, with the ECM's own torque reading | The errors of that reading are in the acceleration too, which pulls J down. The same data solved the other way round gives 0.44 to 1.5. Such a fit does not measure J. |

- **On all cylinders only,** windows of 0.1 to 0.5 s give 0.257 to 0.260, and 0.249 to
  0.253 solved the other way round. The model keeps 0.26. Its error is about 3 %.
- On four cylinders, 195 windows give 0.24. The shaft is the same, so this
  shows how far such a fit can be off.
- **A check that uses neither:** as the generator's torque steps by 70 Nm, the
  engine's own torque cannot jump. With 0.26 it goes on without a jump, within
  3 Nm, with the fuel on and off. With 0.232 it would have to jump by 8 Nm, and
  with 0.28 by 10 Nm the other way.
- A fit of the kink itself gives 0.232, because of the first 0.1 s (see "Known
  gaps").

## Checks against real data

`../fidelity/engine_check.py`, at commit `050587fb`, 2026-12-29: every check passes,
and its can-fail caught 20 of 20. The run file is `engine.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_050587fb/`.

The limits of E2 to E8 are gen-inhibit's, approved by the user on 2026-12-28 (Q135, Q136; E8's a
first limit, Q149). They are in reverse-it's
`projects/vtrux/notes/engine-monitor-scoping.md`, step 3. E9's two are proposed values, our
current selection (user, 2026-12-29, Q162). Torques are means over
0.2 s. "Fit half" is the half the model was fitted on.

| Check | Limit | Check half | Fit half |
|---|---|---|---|
| **E2** torque, fuel on, steady reading of 7 counts or more | 90 % within 25 Nm | 97.3 % of 46649 | 93.6 % |
| E2, on four cylinders | the same | 97.8 % of 1704 | |
| **E3** torque, reading 0 to 6 counts, fuel on | 90 % within 10 Nm | 95.0 % of 64046 | 94.2 % |
| **E4** torque, backdriven, fuel off | 90 % within 6 Nm | 100 % of 421 | 100 % |
| E4, on four cylinders | the same | 100 % of 94 | |
| **E5** speed after 0.5 s, backdriven, fuel on | 90 % within 250 rpm | 98.5 % of 65 | 98.5 % |
| **E5** speed after 0.5 s, backdriven, fuel off | 90 % within 100 rpm | 100 % of 161 | 100 % |
| **E9** torque, 0.3 s before the throttle shuts to 0.7 s after | proposed: 85 % within 25 Nm | 90.2 % of 1680 | 89 % |
| **E9** torque, 0.7 to 3 s after it shut | proposed: 80 % within 25 Nm | 83.0 % of 3696 | 87 % |

- **E1, the inertia:** 0.259 kg m2 (95 %: 0.246 to 0.265) from 679 windows of the
  smog pass with the fuel off, on all cylinders. The model has 0.26.
- **E3 is a weak check in one way.** At a steady idle, any governor makes what the
  generator takes. Only the changes tell one from another. The model's idle speed
  is within 100 rpm of the truck's in 76 % of the windows, because the truck's
  target changes during a stretch and the model's does not.
- **E3 on four cylinders alone is 84.3 %** of 7932 windows, under the 90 %. The
  limit is for the idle as a whole. See "Known gaps": the truck's torque swings.
- **E6, the range from fueled to cut off,** backdriven at reading 0: it must hold 99 %
  of the measured torque, in each speed band and in each mode of the cylinders. It
  holds all 1316 windows, with `ecm_shift_nm` from +24 to -3 Nm. Those two are the
  furthest windows of the fit half, +23.1 and -2.2 Nm, rounded outward. The check half
  goes to +18.4 and -2.4.

  | Windows, each band 100 % inside | 1300 to 1700 rpm | to 2100 | to 2500 | to 2700 | to 3000 | to 5000 |
  |---|---|---|---|---|---|---|
  | all cylinders | 315 | 476 | 173 | 29 | 8 | 19 |
  | four of them | 30 | 49 | 182 | 35 | 0 | 0 |

- **E7, the switch between E6's two ends:**

  | Largest change of torque in 0.1 / 0.2 / 0.3 s | Truck, median | Truck, 90 % | Model |
  |---|---|---|---|
  | the fuel goes off, 39 times | 19 / 22 / 25 Nm | 22 / 28 / 34 Nm | 49 / 51 / 51 Nm |
  | the fuel comes back, 8 times | 51 / 53 / 54 Nm | 55 / 58 / 58 Nm | 62 / 65 / 65 Nm |

  With a step of `fueling` alone, and no shift, the model gives 22 / 24 / 24 Nm and
  36 / 38 / 38 Nm. That is less than the truck's as the fuel comes back.
- **E8, the runaway:** from 1800 rpm, on the logged torque and cut-off bit, the model
  reaches 5017 rpm and the truck 4946. Both pass 4000 rpm after 2.7 s. On the way the
  model is up to 262 rpm behind. **The limit:** the highest speed at most 150 rpm
  under the truck's and 300 over, and 4000 rpm within 0.3 s. A floor that brakes with
  5 Nm more fails it. **It is not independent:** this push made the floor above
  3100 rpm.
- **The other seven pushes over 2600 rpm,** with the shift at 0, are no part of the
  verdict. The model's largest error was between -470 and +918 rpm. Its highest speed
  was 50 to 425 rpm under the truck's in five of them, which is the unsafe side for a
  torque cap. So a cap must not be taken from the model at a shift of 0. With
  `ecm_shift_nm` at +24 Nm the model goes 578 to 3436 rpm over the truck in all eight
  (`worst_case_pushes.txt`, beside the fits; not a committed check).
- **E9** takes each closing from 25 counts or more to idle, over 1000 rpm, in normal drives. Without the
  closing's lag, 58 % are within 25 Nm as the throttle shuts, and the median is 17 Nm too low. With a governor
  that learns all the way down, 75 % are in the run-down. These figures are E9's own, on the check half, with
  one figure of the model changed (`closing_without.txt`, beside the fits; not a committed check). The
  can-fail has the same two changes, on every fourth log. The two values were set after the model was measured.
- **Not checked:** how the torque follows a throttle that opens. Its figures come from
  average traces of the same logs. Starts are G3's, below. How the engine itself stalls is not
  checked: G4 checks what the VCM does then.

### The generator set: the engine with the VCM and the inverter

`../fidelity/genset_check.py`, at commit `050587fb`, 2026-12-29 (run file `genset.txt` in
reverse-it, in `projects/vtrux/notes/artifacts/engine-model/runs/shared_models_050587fb/`). Its
can-fail caught 16 of 16. G1, G2 and G4 are the VCM's own
(`../vcm/vcm.md`).

| Check | Limit | Result |
|---|---|---|
| **G3** a start, all three models by themselves | provisional: judged at an idle speed of 750 rpm, inside the truck's 5 to 95 % range, up to the highest speed | inside it (49 starts) |
| **G5** the old smog script itself: the speed at which each push ends | 50 rpm at all five edges (user, Q141) | at most 35 rpm, 48 pushes |
| **G5** its cycle time | 20 % (user, Q141) | 32 cycles at the usual edge: 3.31 s against 3.39 (means). 7 at three other edges: 2 to 10 % longer |
| **G6** the overheat test: the VCM's command on the truck's speed | provisional: 80 % within 15 Nm | 85.8 % |
| **G6** the speed 1 s after the set is let go | provisional: 90 % within 450 rpm | 90 % within 368 rpm |

"Provisional": approved by the user on 2026-12-29 (Q150), after the model was measured.

- **G5 runs the script's own source,** `CANsmog/generator_runner.py` in reverse-it, pinned by its
  sha256. Only its edge and its cap are set for each run, as on the truck. A stand-in takes the
  place of python-can. The frames that it makes are the inverter's `0x051`. The harness that joins the
  models on two real buses is the tester's.
- **G5's fuel is the truck's.** The torque leads the cut-off bit by 0.31 s, so the check cuts the fuel
  that much early. Each cycle starts at the truck's speed, so one cycle's error does not add to the
  next's.
- **How G5 can fool:** the end speed comes almost alone from the VCM's idle line and the edge. The cycle
  time tests the engine and the inverter. One by one, the cycles run from 0.77 to 1.39 of the
  truck's. The limit is judged on their mean. The first push of a segment is no cycle and is not
  judged: eight of nine take 0.79 to 1.16 of the truck's time, and T22's takes 2.57 s against 4.72.
- **The runaway of T25 in G5,** with the script and the VCM closing the loop, ends at 4937 rpm against
  4946, after 7.03 s against 7.08.
- **G5's cycle time is not independent:** the inverter's answer near zero and the engine's drag are
  fitted on the same drive.
- **G6:** the inverter gets the truck's own torque as its limit while it fell short. With no limit the
  speed is off by -1440 rpm (median) after 1 s. After 2 s, with the limit, 90 % are within 579 rpm.
- **A whole overheat run by itself does not follow the truck.** The three highest speeds are 1034, 4523 and
  5731 rpm against 3348, 4007 and 4684. The logged throttle does not answer the model's speed, as the
  truck's VCM did, and at 250 Nm a small error of the engine's torque grows fast. So those runs are
  printed and not judged.
- **G3:** the median start of the truck reaches 1254 rpm, and the model 1227. The model
  reaches 200 rpm after 0.06 s, and the truck after 0.07.
- **G3 is judged at an idle speed of 750 rpm.** The check also prints the model at 546 and 1060 rpm,
  and some figures there lie outside the truck's range. At 546 the highest speed is 1121 rpm, and the
  range starts at 1150. At 1060 it is 1410 rpm, and the range ends at 1404. There the model also stays
  over 900 rpm from 0.45 s on, and the range starts at 1.18 s. The truck's range is that of all its
  starts together, at every idle speed.

The tests of the model, `../fidelity/test_engine.py`: 17 pass, and the can-fail
caught 29 of 29 (`engine-tests-can-fail.txt`, the same run).
