# The GENE MCU, the generator inverter

`gene.py`, class `Gene`: the inverter as the powertrain bus sees it. It takes
the VCM's torque command, `0x051`, and answers with torque. `receivers.py`:
the rules by which it may take that command.

"Spec" is the gen-inhibit spec. Torque is in counts, with `0x8000` as 0.

## What it models

- **How it takes `0x051`** (`receiver`):
  - `counter`: only a frame whose rolling counter is one up from the last
    frame taken;
  - `last`: the newest frame, whatever its counter;
  - `per_frame`: every frame, from the moment it comes to the next one.
  - `counter` and `last` act at the control tick.
- **Its torque:** a first-order lag of 20 ms towards the command it took. Its
  control tick is 10 ms.
- **A what-if fault** (`latch_on_dup`, off by default): a frame with the same
  counter as the frame before it on the bus latches a fault. The torque goes to
  0 and `0x471` stops for good.
- **The frames:** `0x471` torque and `0x054` speed each tick, and `0x053` each
  tenth tick.
- **The mode on `0x053`:** B0 bits 4 to 6 read 3 when the command it took has B0
  `0x0B`, otherwise 0.
- **Its answer with the engine running** (next section).
- **A limit** on the torque it makes against the engine, `brake_limit_nm`. The inverter
  that was too hot in the overheat test made less than the VCM asked for.

The shaft's speed comes from `../engine/`, or from a harness.

## The answer with the engine running

Above 450 rpm the truck's inverter does not follow the command exactly:

- **It makes 2.3 Nm more than a command that drives the engine** (medians 2.3 to 3.1 at 1300 to
  5000 rpm), and 0.5 Nm less braking than a command that brakes it.
- **Torque that rises waits near -10 Nm** until the command is over about +4 Nm. It then
  follows with a lag of 0.10 s up to 40 Nm. Falling torque does not wait. The cause is not known.

This matters for a push. At 43 Nm with the fuel off, only 2 to 3 Nm of the torque are left to
speed the engine up. Without the offset the old script's cycles came out 17 % too long.

Below 450 rpm the torque goes to the command with the lag of 20 ms.

## The receive rules

`receivers.py` holds candidate rules for a harness that scores a strategy
against each of them on a recorded stream:

| Rule | What it takes |
|---|---|
| `PerFrame` | every frame, at once |
| `LastWins` | the newest frame, on its own control tick |
| `CounterValidating` | a frame whose counter is one up; with `tolerant`, any but a repeat |
| `CounterValidatingLastWins` | the same, read on a control tick |

They are not models with ports. A harness feeds them a stream with
`deliver(t, payload, mine)` and `finish(t_end)`, and reads `timeline`. The
scorer of the old `models.py` judges the inhibitor, so it stays in
gen-inhibit.

## Ports, signals and parameters

- **Port** `pt`: reads `0x051`; sends the frames above.
- **Input** `shaft_rpm`: the shaft's speed, from `engine/`. It must be driven. A harness
  with no engine sets it, to 0 for a shaft at rest.
- **Input** `brake_limit_nm`: the most torque it makes against the engine. No limit by
  default.
- **Outputs** `torque` (counts), `torque_nm` (the same in Nm, for `engine/`) and `rpm`, the
  shaft's speed at the last control tick.
- **Parameters** `receiver` (default `counter`) and `latch_on_dup` (default
  False).
- **Read by a harness:** `accepted`, the frames taken, and `latched`.

`per_frame` needs each frame's own time. Frames that a harness gives one pass's
time last no time at all, except the newest.

To give the inverter the VCM's frame in the pass that made it, step and emit
the VCM first, deliver its frames, then step and emit `Gene`.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The torque answers with no delay and never goes above the command. | The start of the answer is early, and the peak is low. |
| A strict receiver that misses one counter takes nothing until the count comes round, up to 15 frames. No data shows what the inverter does. | A missed frame costs about 150 ms of commands here. |
| B0 of `0x051` sets only the mode on `0x053`. Whether it changes the torque on the truck is not known. | A product's choice of B0 has no effect on the torque here. |
| `0x053` comes every 100 ms, and on the truck every 110 ms. Its state, B0 bits 0 to 3, is always 4. | A state other than 4 is not shown. |
| What makes the limit fall is not modeled. In the overheat test it went from 217 to 147 Nm in 101 s and from 145 to 132 in 28 s. Only braking torque was seen to fall short, so driving torque has no limit here. | A harness has to give the limit. |
| The answer near zero torque comes from the smog pass's ramps, all at +0.6 Nm each 10 ms. The rms error is 3.7 Nm there, and 4.4 on the other rises of the archive. | Other ramps are less sure. |
| `0x054` and `0x053` are sent on the model's own tick. On the truck they come 1 to 2 ms after the VCM's `0x051`, and an answered `0x051` adds `0x054` frames: 199 a second with answers 2 ms after the VCM's frame, 142 with answers 0.4 ms after it, 100 with none. | The bus load during an inhibit is up to 100 frames a second too low, and the frames' place in the cycle is not the truck's. |
| `0x053` and `0x054` have 2 and 8 bytes, and the truck's have 6 and 5. The other bytes of every frame are 0, the counters included. | A product that checks lengths or counters would see the difference. |
| No current, voltage, temperature or limits (`0x482`, `0x395`, `0x479`). | They are absent. |

## Data it rests on

The lag, the tick and the frames are the ones `bench_vehicle.py` had. The checks below
compare them with the truck. The answer with the engine running is fitted: the offset on every
session but the overheat test, the wait near zero on 65 ramps of the smog pass. (In reverse-it,
in `projects/vtrux/notes/artifacts/engine-model/`: `answer_offset.py`, `answer_zero.py` and
`set_answer_and_stalls.py`, each with its `.txt`.)

**Pins:** `pins.json`, eight captures. `reference.json` holds the figures
measured in them. `../fidelity/captures.py` reads them:
- `vtruxgeneratoroverheattest` from the CAN log archive.
- The other seven, the `truck_*` and `witness_*` captures, as raw files from
  reverse-it, because the archive does not hold them.

| Capture | What it holds |
|---|---|
| `truck_passive1`, `truck_passive2` (2026-09-06) | one free start each |
| `truck_real3` (2026-09-06) | 6 starts blocked with B0 `0x0B`, then a free one |
| `witness_20261213T202219` | 107 starts blocked with B0 `0x08`, 4 free ones |
| `witness_20261215T223610` | 101 starts blocked with B0 `0x08`, 1 free one |
| `truck_nofuse_live1`, `truck_nofuse_live2` (2026-09-06) | the inverter's fuse out |
| `vtruxgeneratoroverheattest` (2026-03-18) | the powertrain bus is read, up to 4700 rpm (C6 only) |

## Checks against real data

`../fidelity/gene_check.py`, at commit `5874a95a`, 2026-12-29: every figure
is the pinned one, every finding holds, and its can-fail caught 72 of 72. The
run file is `gene.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/engine-model/runs/shared_models_5874a95a/`. The model's
shaft turns at the truck's speed there. The answer with the engine running, the limit and the
set as a whole are checked by G3, G5 and G6 (`../engine/engine.md`, "The generator set").

No spec says yet how close the model must be, so C1, C2 and C4 have no
verdict. C3, C7, C8 and C9 are the VCM's (`../vcm/vcm.md`).

| Check | Truck | Model |
|---|---|---|
| **C1** `0x471` in 208 starts blocked with B0 `0x08` | mean -0.5 to 2.4, peak 0 to 28 counts | `counter`: 0. The other receivers: mean up to 250, peak up to 1703 |
| **C1** the same, 6 starts with B0 `0x0B` | mean -0.2 to 0.7, peak 13 to 18 | `counter`: 0. The others: mean up to 653, peak up to 1734 |
| **C1** 8 free starts | mean 465 to 582, peak 1799 to 2178 | `counter`: mean 449 to 582, peak 1725 to 1854 |
| **C2** first stage, time to 90 % | 14 to 21 ms | 30 to 47 ms |
| **C2** crank stage, time to 90 % | 34 to 39 ms | 34 to 48 ms |
| **C2** peak against the command | 1.01 to 1.23 | 0.99 to 1.01 |
| **C4** the next `0x471` after 269,607 repeated counters | within 20 ms each time | goes on; stops for good with `latch_on_dup` |

What C1 says about the receive rules:
- **Every rule that checks the counter fits.** `per_frame` and `last` do not.
- **Not told apart:** the strict rule from the tolerant one, and a control tick
  behind the check from none.
- **Hypothesis, not excluded:** a receiver that acts only when several
  commands in a row agree would also give no torque here.

**C5**, two findings about the truck. Both hold. `Gene`'s `0x053` has the truck's
mode in every request of each kind.
- `0x053` B0 bits 4 to 6 follow our frame's B0 where we answer, and the VCM's
  where we do not, in 222 of 222 requests: 0 with `0x08`, 3 with `0x0B`. In the
  starts blocked with `0x08`, each `0x053` came after our answer, so C5 does
  not show which receive rule is at work. C1 does.
- With the inverter's fuse out, `0x053`, `0x054` and `0x471` are absent, and
  the VCM's `0x051`, `0x617` and `0x644` go on.

C2's times are good to about 10 ms, the period of `0x471`.

### C6: the scale and the zero of the speed on `0x054`

Two sources give B0-B1 a different zero: `0x7FFF` (`epri-pt-bus.dbc`, offset
-32767) and `0x8000` (the fit of 2026-03-19, offset -32768). C6 measures it
against a reference that uses neither. The user ruled for `0x7FFF` on
2026-12-28 (Q127), and the model uses it.

- **The shaft's position.** B2-B3 of the same frame, LE16, turn with the
  shaft, 65536 counts a turn. Turns counted over 4 s give the mean speed.
- **Until 2026-12-29 the ECM's own speed was a second reference,** in windows of 2 s
  where both speeds are flat. It is out, so that C6 needs no GM message. Its rows below are
  from the last run with it, at commit `521ae38a`. On six positions of its grid of 0.25 s the
  scale ran from 0.99991 to 0.99999.
- **What C6 lost with it:** the one proof by another controller that the position counts 65536 in
  one turn of the shaft. `epri-pt-bus.dbc` also gives 1 rpm a count. The finding and every can-fail rest on
  the position alone.

Below, x is the raw value less `0x7FFF`.

| Measured | Pinned captures (C6) | All archived captures |
|---|---|---|
| x while the position does not move by one count for 4 s | 0.000 in 419 of 419 windows | mean 0.000, -0.035 to 0.000, 2668 windows |
| scale against the position | 0.99984 rpm a count, 303 to 4508 rpm | the difference is the same within 0.1 rpm from 500 to 3500 rpm |
| scale against the ECM (until `521ae38a`) | 0.99993, 538 to 2534 rpm | 0.999885 (95 %: 0.999862 to 0.999906), 532 to 3110 rpm |
| true speed less x while it turns, by the position | +0.92 rpm (mean) | +0.7 to +0.8 rpm (medians by speed) |
| the same, by the ECM (until `521ae38a`) | +0.63 rpm | +0.63 rpm (0.615 to 0.635) |

What this says:
- **Finding, and it holds: the zero is `0x7FFF`.** If it were `0x8000`, a
  reading of `0x7FFF` would be -1 rpm, and the shaft would turn 4369 counts
  in 4 s. It turned none.
- **`0x7FFF` is a speed, not a null.** As the engine stops, the value runs
  through `0x7FFF` to about -120 rpm and back, and settles there. `0x7FFE` and
  `0x8000` also occur at rest.
- **The scale is 1 rpm a count, to about 0.01 %.** Against the ECM, exactly 1
  is excluded: 0.0115 % is missing, 0.3 rpm at 3000 rpm. The cause is not
  known. Two controllers' clocks may differ by that much (hypothesis).
- **While it turns, the shaft is about 0.6 rpm faster than x.** A value rounded
  down reads 0.5 low on average (hypothesis). The rest is not explained.
- **The ECM alone does not settle the zero.** Its flat windows repeat to 0.16
  rpm, so it excludes `0x8000`. But it puts the zero 0.6 rpm from `0x7FFF`.
  The shaft at rest settles it.
- **The 0.9996 of 2026-03-19** comes mostly from the engine's starts and stops.
  The same fit on the same log gives 0.99953. Without the 0.9 % of its pairs
  that lie more than 40 rpm apart, it gives 0.99992. An offset cannot change
  the slope.

The third column is not a committed check. Its scripts and outputs are in
reverse-it, in `projects/vtrux/notes/artifacts/gene-vcm-model-checks/`:
`speed_054.py`, `speed_054_slope.py` and `speed_054_stop.py`.

The tests of the model, `../fidelity/test_gene.py`: 32 pass, and the can-fail
caught 50 of 50 (`gene-tests-can-fail.txt`, the same run).

## The move into shared/models/

`gene_move_check.py` ran the old `bench_vehicle.py` and `models.py` of
gen-inhibit/main 17ad4a56 beside the models, at commit `beca9fdf`. **PASS:** 19
of 19 runs were the same, and its can-fail caught 14 of 14 changes. The check
is in that commit only, because the fixes below change what it compares.
The run files are in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_beca9fdf/`.

## Defects of the old code, fixed since the move

- **D1:** `per_frame` ran the same code as `last`, so it acted only on the
  newest frame at the tick. It now acts on every frame.
- **D3:** the class also sent `0x644` and `0x617`, which are the VCM's. The
  VCM's generator command now sends them (`../vcm/vcm.md`). The what-if latch
  no longer sets a VCM fault flag, `0x617` B7 `0xCA`: with the inverter's fuse
  out, the truck's VCM kept it at `0xC8`. To raise that flag, use `fault_at` of
  the VCM's generator command. `0x053` stays here: it is absent when
  the fuse is out, with `0x471` and `0x054`.
- **D4:** with the `counter` receiver, the latch also fired after one skipped
  counter and no repeat. The receiver compared each frame with the last one it
  took, and 15 frames later the count came round to that value. The latch now
  compares each frame with the one before it on the bus.
- **D5:** the mode on `0x053` followed the engine. On the truck it follows the B0
  of the command in force (C5), and now it does here.
- **D6:** `0x054` had its zero at `0x8000` and sent `0x7FFF` only with the engine
  off, so a turning shaft read one count too much. The zero is now `0x7FFF`
  (C6). The output `rpm` is 0 with the engine off. It was -1.
- **The placeholder engine** started at 150 counts, then at 328. It is gone since
  2026-12-28: `../engine/` takes its place.
