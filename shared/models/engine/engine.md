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
  torque never goes below a floor. There are two floors: the normal one, and a higher one
  for the state in which the ECM gives extra fuel. See "The extra fuel".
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
four cylinders, or gives extra fuel. A harness drives `fueling`, `four_cylinders`,
`extra_fuel` and `ecm_shift_nm`.

## Signals

It has no CAN port. The ECM's frames are on the OBD bus, and no product reads them.

| Input | Unit | Meaning | Default |
|---|---|---|---|
| `gen_torque_nm` | Nm | the shaft: the generator's torque on it | must be driven |
| `throttle_pct` | % | the throttle wire from the VCM, as the ECM reads it. The VCM repeats that reading on the powertrain bus, in `0x395` B7 | 0 |
| `fueling` | 0 to 1 | 1 fueled, 0 cut off | 1 |
| `four_cylinders` | bool | the ECM runs the engine on four of its six cylinders | False |
| `extra_fuel` | bool | at a closed throttle the ECM gives about 30 % more fuel, and the engine brakes less | must be driven |
| `ecm_shift_nm` | Nm | what the ECM adds or takes by itself. Its ranges hold only backdriven, at a throttle reading of 0 | 0 |
| `run` | bool | the ECM may run the engine. False stops it | True |

| Output | Unit | Meaning |
|---|---|---|
| `rpm` | rpm | the shaft: its speed |
| `torque_nm` | Nm | the engine's torque on the shaft |
| `running` | bool | it runs on its own fuel |

- The first two inputs are real links: the shaft and the wire. `../gene/` drives the first
  and `../vcm/` the second (`../MODELS.md`, "The generator set"). The last five are
  a harness's switches. No other model drives them.
- **`extra_fuel` has no default.** A harness that forgot it would get a runaway about 1520 rpm too
  slow, which is the unsafe side for a torque cap. So the model refuses to run until it is set.
- **For the whole range from fueled to cut off,** move `ecm_shift_nm` as well as `fueling` between 1
  and 0, in both modes of the cylinders (check E6). The upper end depends on what the harness knows:

  | The harness | Sets | `ecm_shift_nm`, fueled | cut off |
  |---|---|---|---|
  | knows the state: normal | `extra_fuel` False | -10 to +10 Nm | -3 Nm |
  | knows the state: extra fuel | `extra_fuel` True | -17 to +16 Nm | -3 Nm |
  | does not know the state | `extra_fuel` False | -10 to +27 Nm | -3 Nm |

- **A run for a torque cap must cover both states.** It must not rest on "not known" with a shift
  alone above 2700 rpm: all the data there is one push, T25.
- **The range of +24 to -3 Nm in earlier versions** belongs to their one floor, a mean of both
  states. It does not hold for this version.
- **These ranges hold only where they were measured:** the generator drives the engine, and the
  throttle reading is 0. With the throttle open, the truck was up to 67 Nm under the model
  in some drives. "Known gaps" names them. To show one, a harness sets `ecm_shift_nm` by hand.
- **As the fuel comes back,** the truck's torque goes about 15 Nm over the floor for
  a moment. To show that, set `ecm_shift_nm` above 0 with the step of `fueling` (E7).
- **To replay a log,** take `fueling` and `extra_fuel` from the ECM's fuel flow, as the checks do
  (`../fidelity/fuel_state.py`). With the cut-off bit alone, set `fueling` to 0 from 0.31 s before the bit
  comes on until it goes off. The truck's torque falls that much earlier (median).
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
| fuel on, throttle closed, driven by the generator | the floor is 3 Nm higher | 1250 to 2700 rpm, with extra fuel only |
| fuel on, throttle open | 19 Nm less torque | readings 20 to 55 counts, 1200 to 1800 rpm |

- **Everywhere else the model carries the same figure on.** Above 2600 rpm the truck
  was only ever on all cylinders. So four cylinders up there is a guess.
- **The normal state on four cylinders has no data of its own:** 3 rows, against 362 with extra fuel. The
  model takes the same 3 Nm there. Earlier versions had 8 Nm: most of that was the extra fuel.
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

## The extra fuel

Backdriven at a closed throttle, the ECM has two states. In one the mixture is that of normal
drives. In the other it gives about 30 % more fuel to the same air. Each has its own floor:

| rpm | 500 | 1300 | 1700 | 2100 | 2500 | 3000 | 4000 | 4300 | 4800 and more |
|---|---|---|---|---|---|---|---|---|---|
| normal, Nm | -1 | -5 | -22 | -29 | -31 | -33 | -35 | -36 | -38 |
| extra fuel, Nm | -1 | -2 | -8 | -17 | -23 | -16 | -16 | -18 | -24 |

- **`extra_fuel` marks a state. It is not shown to be the cause of the weaker braking.** See "What the
  search found".
- **What makes the ECM change from one to the other is not known,** and the model does not predict it.
- **Where it is known:** only with the generator driving the engine, at a throttle reading of 0, from
  about 1300 to 3000 rpm.
- **The fit** (`two_floors.txt`) is on every segment of the smog pass but T28 and T29. Those two are
  kept for E10.

What the model does with `extra_fuel` where it is not known, and why:

| Where | The model | Why |
|---|---|---|
| the throttle is open | nothing | In normal drives, just after the throttle shuts, extra fuel changed the torque by -3 to +3 Nm. |
| an idle that carries a load | nothing | The governor's torque is over both floors. |
| under 1300 rpm | the two floors come together at 500 rpm | At 1150 to 1300 rpm the truck's medians are -5.4 Nm in the normal state and -5.1 with extra fuel. |
| over 3000 rpm, extra fuel | the floor of the table | It is T25's alone. Without T25 in the fit, that push ends about 500 rpm too low. |
| over 2500 rpm, normal | a line to the truck's -36 to -39 Nm at 4900 rpm | Between 2500 and 4900 rpm there is no data. |
| closed throttle, the generator not driving | the same floors | From 1800 to 2700 rpm with extra fuel, the truck had -16 Nm, as the floor. Under that see "Known gaps". |

**How the checks tell the state.** `../fidelity/fuel_state.py` takes it from the fuel per turn. From 1600 to
2700 rpm the two states lie clearly apart: at most 1.1 % of the rows are on the wrong side. Under 1600 rpm it is about
10 %. E5, E6 and G5 use those rows as the rule tells them, and leave none out. A wrong state there moves the floor
by 3 Nm at 1300 rpm and by 11 Nm at 1600. All 345 of E6's windows under 1700 rpm are inside the range.

### The runaway: a fixed torque that holds no speed

- **With extra fuel the engine brakes less from 2500 to 4000 rpm as it turns faster.** So in the model, a fixed torque
  of more than 24 Nm carries it from there to over 4800 rpm. On the truck, 43 Nm took it from 1800 to 4946 rpm in 5.6 s.
- **In the normal state the engine brakes more the faster it turns.** A fixed torque under 38 Nm comes to rest at some speed.
- **Above 3100 rpm, all the data is that one push,** segment T25 of the smog pass. The ECM gave extra fuel for most of it.
- **Above 4800 rpm the floors stay as they are at 4800.** The truck braked with 35 to 38 Nm from 4890 rpm on, in the normal state.
- **For a cap's worst case,** run both states, with extra fuel at +16 Nm. The eight fast pushes then end 650 to 2855 rpm over the
  truck. In the normal state at +10 Nm, four of the eight end 32 to 316 rpm under it, so the normal state alone is not a worst case
  (`worst_case_states.txt`, beside the fits; not a committed check).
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
| The ECM varies the torque by itself at a closed throttle. The model gives one value for each speed and state. | Up to 9 Nm to both sides in the normal state, and +16 and -16 Nm with extra fuel. `ecm_shift_nm` covers it. |
| On the truck the torque falls 0.31 s (median; 0.21 to 0.43 s) before the cut-off bit is set. The ECM cuts the cylinders one after another before it. See "What the search found". | A replay with the bit alone cuts the fuel too late. |
| **What makes the ECM give extra fuel at a closed throttle is not known.** A harness sets the state with `extra_fuel`. | With the wrong state, the fast pushes reach a highest speed from 582 rpm too low to 980 too high (E10). |
| **Between two pushes the truck brakes harder for about 0.3 s.** As the generator stops driving, with the fuel fully on, the engine's torque goes to about -35 Nm at 1700 to 1400 rpm, and then to +5 (21 run-downs, `between_dip.txt`). Neither the fuel flow nor the manifold pressure moves with it. The cause is not known. | The model has -4 to -8 Nm there with extra fuel, and turns up to 220 rpm faster at the lowest point. The old script's cycles come out 15 % too short (G5). |
| **A cold engine can get less air at the same throttle reading.** 8 cold logs show it. One is the first segment of the smog pass, T0: at a reading of 76 counts and 1500 rpm, each turn takes in about 20 % less air than in other logs. Other logs as cold do not show it. No bit on the OBD bus marks it in every log. The cause is not known. A test would show it: a cold start held at one reading until it ends, with the spark (PID 0E) and the catalyst's temperature (PID 3C) polled. | The model is 33 to 67 Nm too strong there, and about 50 in T0. The range of `ecm_shift_nm` does not cover it: set about -50 Nm by hand. |
| **In two sessions, 2026-05-13 and 2026-07-26, the ECM reports up to about 200 Nm more torque than the shaft gets.** The spark is then at 6 to 16 degrees. About 20 to 30 is usual. A guess, not shown: the ECM protects the engine against knock. GM's own knock retard, read with a scan tool, would show it. | The model is 10 to 31 Nm too strong (medians of the logs). The range of `ecm_shift_nm` does not cover it. |
| **Above a reading of 128 counts the reading does not set the air.** At the same reading and speed, the air that each turn takes in differs from log to log. What the ECM sets it by is not known. The data is thin too: 12 minutes of steady readings, and none over 199 counts. | About a quarter of those windows are more than 25 Nm off, to both sides. With the torque taken from the air, the error falls from 17.9 to 11.8 Nm rms at 128 to 159 counts, and from 21.3 to 16.5 up to 199. The range of `ecm_shift_nm` does not cover it. |
| **Light throttle, readings from 7 to 24 counts, as the throttle opens.** The reading and the speed do not set the truck's torque there. At 13 to 16 counts and 1000 to 1200 rpm, its median is 34 Nm with less than 30 Nm on the generator, and 82 Nm with 60 to 90. This does not show that the load is the cause: at a steady speed the engine's torque equals the load, whatever the ECM does. The ECM opens the throttle body further by itself. The model draws a line from the floor to the map. How the ECM does it is not known, and nor is whether the load or the fuel moves first. A test would show the cause: a steady reading of 10 to 20 counts while the generator's load steps. | The model is too weak: by 18 Nm (median) as the reading rises, and by 22 Nm steady. |
| As the throttle shuts and in the run-down after it, the torque of a single closing differs from the model's (E9). | 90 % are within 25 Nm as it shuts. The median is 2.5 Nm too low as it shuts and 5 Nm too low in the run-down. |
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

In December 2026 the logs were searched for the causes of the model's largest errors. The share of the fuel now
drives `fueling` in the checks, and the state with extra fuel is the input `extra_fuel`. No committed check gives the
figures of this section but E10's. The files named are beside the fits.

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

**The two together account for the spread of the fast pushes.** Check E10 replays the seven fast pushes of T28 and T29, which
the floors were not fitted on. With one floor for both states, as in earlier versions, the highest speeds were 465 rpm off
(rms; `push_replay.txt`). With the measured share of the fuel and the two floors they are 49 rpm off.

- **Nothing above about 3000 rpm is checked independently.** The highest speeds of these seven pushes are 2790 to
  3067 rpm. Only T25 goes higher, and it is in the fit. So the 49 rpm says nothing about a runaway.
- **Without T25 in the fit, T25 ends about 500 rpm too low,** and the seven stay at 66 rpm rms (`two_floors.txt`).

## Data it was fitted on

- **383 logs of the CAN archive,** `pins.json`: every truck log with the engine
  running and both the powertrain and the OBD bus. That is 20.9 h in 64 sessions.
- **The throttle reading.** The model was fitted on the ECM's own reading, from the OBD bus. Since
  2026-12-29 the checks read the VCM's copy, `0x395` B7, which every pinned log has. A new value is in the
  copy 10 ms after the ECM's frame (median; 95 %: 22 ms). In 0.18 % of the time the copy equals no
  reading of the ECM's last 40 ms (`throttle_copy.txt`, beside the fits; not a committed check). No judged
  share of the check half moved by more than 0.6 points. The ECM's own reading, taken 10 to 20 ms late, gives the same
  shares within 0.6 points (`throttle_late.txt`, there too). E2 has 69 more windows, which no delay gives.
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
  fuel off and the floors are fitted on that drive only.
- **The two floors are fitted on both halves of the smog pass,** without T28 and T29. So E5, E6 and E8 are not
  independent of that fit, and E10 is, but for the day and the engine.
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

`../fidelity/engine_check.py`, at commit `9515c0c6`, 2026-12-29: every check passes,
and its can-fail caught 24 of 24. The run file is `engine.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_9515c0c6/`.

The limits of E2 to E8 are gen-inhibit's, approved by the user on 2026-12-28 (Q135, Q136; E8's a
first limit, Q149). They are in reverse-it's
`projects/vtrux/notes/engine-monitor-scoping.md`, step 3. E9's two are proposed values, our
current selection (user, 2026-12-29, Q162). E10's is one too (user, 2026-12-29, Q173). Torques are means over
0.2 s. "Fit half" is the half the model was fitted on.

| Check | Limit | Check half | Fit half |
|---|---|---|---|
| **E2** torque, fuel on, steady reading of 7 counts or more | 90 % within 25 Nm | 97.4 % of 46718 | 93.6 % |
| E2, on four cylinders | the same | 98.0 % of 1711 | |
| **E3** torque, reading 0 to 6 counts, fuel on | 90 % within 10 Nm | 94.9 % of 64053 | 94.3 % |
| **E4** torque, backdriven, fuel off | 90 % within 6 Nm | 100 % of 421 | 100 % |
| E4, on four cylinders | the same | 100 % of 94 | |
| **E5** speed after 0.5 s, backdriven, fuel on | 90 % within 250 rpm | 98.5 % of 65 | 98.5 % |
| **E5** speed after 0.5 s, backdriven, fuel off | 90 % within 100 rpm | 100 % of 161 | 100 % |
| **E9** torque, 0.3 s before the throttle shuts to 0.7 s after | proposed: 85 % within 25 Nm | 90.1 % of 1685 | 89 % |
| **E9** torque, 0.7 to 3 s after it shut | proposed: 80 % within 25 Nm | 82.7 % of 3707 | 86 % |
| **E10** highest speed, the seven fast pushes of T28 and T29 | proposed: each within 150 rpm | at most 90 rpm, rms 49 | not in the fit |

- **E1, the inertia:** 0.258 kg m2 (95 %: 0.246 to 0.265) from 679 windows of the
  smog pass with the fuel off, on all cylinders. The model has 0.26.
- **E3 is a weak check in one way.** At a steady idle, any governor makes what the
  generator takes. Only the changes tell one from another. The model's idle speed
  is within 100 rpm of the truck's in 76 % of the windows, because the truck's
  target changes during a stretch and the model's does not.
- **E3 on four cylinders alone is 83.8 %** of 7933 windows, under the 90 %. The
  limit is for the idle as a whole. See "Known gaps": the truck's torque swings.
- **E6, the range from fueled to cut off,** backdriven at reading 0: it must hold 99 %
  of the measured torque, in each speed band and in each mode of the cylinders. It
  holds all 1316 windows, with the state known and with it not known ("Signals" has the ranges).
  Each end is the furthest window of the fit half, rounded outward:

  | With the fuel's share known | Fit half | Check half | Range |
  |---|---|---|---|
  | normal | -9.2 to +9.0 Nm (83) | -5.3 to +8.7 (47) | -10 to +10 |
  | extra fuel | -16.2 to +15.9 (150) | -12.9 to +11.6 (183) | -17 to +16 |
  | state not known, fuel fully on | -9.2 to +25.5 (188) | -5.3 to +21.4 (148) | -10 to +27 |
  | fuel off | from -2.2 (642, all windows) | from -2.4 (674) | from -3 |

  With cylinders cut in part, the furthest with the state not known is +26.1 Nm.

  | Windows, each band 100 % inside | 1300 to 1700 rpm | to 2100 | to 2500 | to 2700 | to 3000 | to 5000 |
  |---|---|---|---|---|---|---|
  | all cylinders | 315 | 476 | 173 | 29 | 8 | 19 |
  | four of them | 30 | 49 | 182 | 35 | 0 | 0 |

- **E7, the switch between E6's two ends:**

  | Largest change of torque in 0.1 / 0.2 / 0.3 s | Truck, median | Truck, 90 % | Model |
  |---|---|---|---|
  | the fuel goes off, 39 times | 19 / 22 / 25 Nm | 22 / 28 / 34 Nm | 48 / 49 / 49 Nm |
  | the fuel comes back, 8 times | 51 / 53 / 54 Nm | 55 / 58 / 58 Nm | 57 / 59 / 59 Nm |

  With a step of `fueling` alone, and no shift, the model with extra fuel gives 29 / 31 / 31 Nm and
  38 / 40 / 40 Nm. That is less than the truck's as the fuel comes back.
- **E8, the runaway:** from 1800 rpm, on the logged torque, share of the fuel and state, the model
  reaches 5035 rpm and the truck 4946. The truck passes 4000 rpm after 2.67 s and the model after 2.75. On the way the
  model is at most 98 rpm off. **The limit:** the highest speed at most 150 rpm
  under the truck's and 300 over, and 4000 rpm within 0.3 s. A floor for extra fuel that brakes with
  5 Nm more above 2500 rpm fails it. **It is not independent:** this push made that floor above
  3000 rpm.
- **E10, the seven fast pushes of T28 and T29:** the model's highest speeds are 90 rpm under to 51 over the
  truck's, 49 rpm rms. The check prints the same with a wrong state, and each of these fails the proposed value:

  | The model is told | Error of the highest speed | rms |
  |---|---|---|
  | the state as measured | -90 to +51 rpm | 49 |
  | the states swapped | -582 to +976 | 613 |
  | the normal state all the time | -582 to +43 | 368 |
  | extra fuel all the time | -90 to +980 | 544 |

- **E9** takes each closing from 25 counts or more to idle, over 1000 rpm, in normal drives. Without the
  closing's lag, 58 % are within 25 Nm as the throttle shuts, and the median is 17 Nm too low. With a governor
  that learns all the way down, 75 % are in the run-down. These figures are E9's own at commit `050587fb`, on the check half, with
  one figure of the model changed (`closing_without.txt`, beside the fits; not a committed check). The
  can-fail has the same two changes, on every fourth log. The two values were set after the model was measured.
- **Not checked:** how the torque follows a throttle that opens. Its figures come from
  average traces of the same logs. Starts are G3's, below. How the engine itself stalls is not
  checked: G4 checks what the VCM does then.

### The generator set: the engine with the VCM and the inverter

`../fidelity/genset_check.py`, at commit `9515c0c6`, 2026-12-29 (run file `genset.txt` in
reverse-it, in `projects/vtrux/notes/artifacts/engine-model/runs/shared_models_9515c0c6/`). Its
can-fail caught 16 of 16. G1, G2 and G4 are the VCM's own
(`../vcm/vcm.md`).

| Check | Limit | Result |
|---|---|---|
| **G3** a start, all three models by themselves | provisional: judged at an idle speed of 750 rpm, inside the truck's 5 to 95 % range, up to the highest speed | inside it (49 starts) |
| **G5** the old smog script itself: the speed at which each push ends | 50 rpm at all five edges (user, Q141) | at most 29 rpm, 48 pushes |
| **G5** its cycle time | 20 % (user, Q141) | 32 cycles at the usual edge: 2.88 s against 3.39 (means), 15 % shorter. 7 at three other edges: 1 to 36 % shorter |
| **G6** the overheat test: the VCM's command on the truck's speed | provisional: 80 % within 15 Nm | 86.0 % |
| **G6** the speed 1 s after the set is let go | provisional: 90 % within 450 rpm | 90 % within 369 rpm |

"Provisional": approved by the user on 2026-12-29 (Q150), after the model was measured.

- **G5 runs the script's own source,** `CANsmog/generator_runner.py` in reverse-it, pinned by its
  sha256. Only its edge and its cap are set for each run, as on the truck. A stand-in takes the
  place of python-can. The frames that it makes are the inverter's `0x051`. The harness that joins the
  models on two real buses is the tester's.
- **G5's fuel is the truck's:** the share of the fuel and the state with extra fuel, from the fuel flow. Each cycle starts at the truck's speed, so one cycle's error does not add to the
  next's.
- **How G5 can fool:** the end speed comes almost alone from the VCM's idle line and the edge. The cycle
  time tests the engine and the inverter. One by one, the cycles run from 0.48 to 1.15 of the
  truck's. The limit is judged on their mean. The first push of a segment is no cycle and is not
  judged: eight of nine take 0.91 to 1.00 of the truck's time, and T22's takes 2.80 s against 4.72.
- **Why G5's cycles are shorter than before:** an earlier version had 3.31 s, with one floor for both states and the fuel
  cut 0.31 s before the bit. Now each push follows the truck more closely, and the error between two pushes shows. There the truck
  brakes harder than either floor ("Known gaps"), so the model starts the next push from a higher speed. The time is
  sensitive to that: with the fuel off, the end of a push rises by only about 170 rpm in a second.
- **The runaway of T25 in G5,** with the script and the VCM closing the loop, ends at 4925 rpm against
  4946, after 7.01 s against 7.08.
- **G5's cycle time is not independent:** the inverter's answer near zero and the engine's drag are
  fitted on the same drive.
- **G6:** the inverter gets the truck's own torque as its limit while it fell short. With no limit the
  speed is off by -1440 rpm (median) after 1 s. After 2 s, with the limit, 90 % are within 578 rpm.
- **A whole overheat run by itself does not follow the truck.** The three highest speeds are 1034, 4523 and
  5731 rpm against 3348, 4007 and 4684. The logged throttle does not answer the model's speed, as the
  truck's VCM did, and at 250 Nm a small error of the engine's torque grows fast. So those runs are
  printed and not judged.
- **G3:** the median start of the truck reaches 1254 rpm, and the model 1227. The model
  reaches 200 rpm after 0.06 s, and the truck after 0.07.
- **G3 is judged at an idle speed of 750 rpm.** The check also prints the model at 546 and 1060 rpm,
  and some figures there lie outside the truck's range. At 546 the highest speed is 1120 rpm, and the
  range starts at 1150. At 1060 it is 1410 rpm, and the range ends at 1404. There the model also stays
  over 900 rpm from 0.45 s on, and the range starts at 1.18 s. The truck's range is that of all its
  starts together, at every idle speed.

The tests of the model, `../fidelity/test_engine.py`: 19 pass, and the can-fail
caught 36 of 36 (`engine-tests-can-fail.txt`, the same run).
