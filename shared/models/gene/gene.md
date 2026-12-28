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
  counter as the frame before it on the bus latches a fault. The torque goes to 0 and `0x471` stops for good.
- **The frames:** `0x471` torque and `0x054` speed each tick, and `0x053` each
  tenth tick.
- **The engine, as a placeholder.** Torque above 150 counts for 0.30 s puts the
  speed at 800 rpm. It goes when `engine/` exists.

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
- **Outputs** `torque` (counts) and `rpm`. It has no inputs.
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
| B0 of `0x051` is not used. | A product's choice of B0 has no effect. |
| `0x053` and `0x054` have 2 and 8 bytes, and the truck's have 6 and 5. The other bytes of every frame are 0, the counters included. | A product that checks lengths or counters would see the difference. |
| No current, voltage, temperature or limits (`0x482`, `0x395`, `0x479`). | They are absent. |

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
  out, the truck's VCM kept it at `0xC8`. `0x053` stays here: it is absent when
  the fuse is out, with `0x471` and `0x054`.
- **D4:** with the `counter` receiver, the latch also fired after one skipped
  counter and no repeat. The receiver compared each frame with the last one it
  took, and 15 frames later the count came round to that value. The latch now
  compares each frame with the one before it on the bus.
