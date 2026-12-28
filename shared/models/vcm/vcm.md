# The VCM

`vcm.py`, class `VCM`: two behaviours of the VCM. Each has its own switch and
its own sections below.

| Behaviour | Frames | Switch | Default | Used by |
|---|---|---|---|---|
| The evap flag | `0x649` | `evap` sets the flag; the frame is always sent | flag 0 | charge-interposer |
| The generator command | `0x051`, `0x644`, `0x617` | `gen_command` | None: off, nothing sent | gen-inhibit |

- **Port** `pt`: sends the frames above. It reads nothing.
- **Signals:** none.

# The evap flag

`0x649` VCM_EvapControl says whether an evap purge is pending. "Spec" in these
sections is the charge-interposer spec.

## What it models

- `0x649` every 50 ms, from the moment the model is made.
- Byte 4 bit 7, `vcm_evap_active`: 1 for the whole session if a purge is
  pending, otherwise 0 (spec 3, 7).

## Parameters

- `evap` (default False): a purge is pending.

## Known gaps

| Gap | Direction of the error |
|---|---|
| The other bytes are 0, the counter included. Their meaning during a charge is not known. | A product that checks the counter would see it stand still. |
| The flag does not change during a session. | A flag that changes in a session is not shown. |

## Data it rests on

The flag was 1 from the first frame in the 3 captures with an evap ceiling,
and 0 in the 60 s before each of the other Low Power commands of the first
survey (spec 7). The sweep of 2026-12-08 found one start-up transient with
the flag at 1 (`vtrux_20260925_155857`).

**Pins:** none.

## Checks against real data

**None is committed.** Every fidelity check that sets `evap` runs this model,
and none judges `0x649`.

## The move into shared/models/

`../fidelity/move_check.py` compares it with the flag that
charge-interposer/main 2571fc55 sent from its VCU class. See
`../fidelity/README.md`, "Results".

One order can differ. When a pass comes so late that several frames are due,
the order of `0x649` against `0x18EFC000` within that pass can change. The
frames of each id are the same.

# The generator command

`gen_command.py`, class `GenCommand`: `0x051` VCM_GenControl_0051, with which
the VCM starts the engine through the generator inverter and then loads the
generator. "Spec" in these sections is the gen-inhibit spec.

    VCM(clock, gen_command=GenCommand(start_at=12.0))

## What it models

- `0x051` every 10 ms on a fixed grid, with its rolling counter in B5.
- One start request, `start_at` seconds after the VCM is made: 328 counts for
  1.0 s, with B0 `0x0B`.
- Then the generator under load: -1200 counts with a speed reference of 800
  rpm, to the end of `gen_seconds`.
- Before and after: 0 counts, a speed reference of -1 and B0 `0x08`.
- `0x644` with each `0x051`: B6 is `0x90` while the crank torque is commanded,
  otherwise `0xF0`.
- `0x617` with each tenth `0x051`: B7 is always `0xC8`, no fault.

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `start` | True | False: the VCM never asks for the engine |
| `start_at` | 12.0 s | when the request starts |
| `gen_seconds` | 8.0 s | from the request to the end of the load |

## Known gaps

| Gap | Direction of the error |
|---|---|
| The crank stage is missing. The truck commands 1733 to 1842 counts after the first stage. | A test sees a start with a fifth of the real torque command. |
| It reacts to nothing: not to the shaft's speed, the inverter's torque or a failed start. | It loads a generator that never turned. |
| It asks once. The truck asks again about every 9.6 to 10.1 s, and stops after 101 failed starts in one wake. | A test sees one attempt, not a run of them. |
| In a start that is blocked, the truck keeps `0x644` B6 at `0x90` until its B0 leaves `0x0B`, within 5 ms, about 2.3 to 2.6 s after the torque ends. The schedule has no blocked start. | `0x644` returns to `0xF0` too soon for a blocked start. |
| `0x617` is sent at 10 Hz. The truck sends it at 4 Hz, and its B7 also reads `0xC9` at times, a state whose meaning is not known. | A product's timeout on `0x617` is tested less hard than on the truck. |
| The frames are on an exact 10 ms grid while the harness is on time. The truck's gaps run from 3.97 to 18.7 ms. | A product that must answer before the next frame gets more time than the shortest truck gap gives. |

## Data it rests on

The schedule is not fitted. Its figures are the ones `bench_vehicle.py` had.

The rules for `0x644` and `0x617` rest on truck captures: the 222 start
requests of 2026-09-06, 2026-12-13 and 2026-12-15, and the two runs of
2026-09-06 with the inverter's fuse out. In a start that is not blocked,
`0x644` B6 returned to `0xF0` within 11 ms of the end of the torque. With the
fuse out, `0x617` B7 stayed at `0xC8` in all 176 frames. (Script and output in
reverse-it: `artifacts/gene-vcm-model-checks/status_frames.py`, `.txt`.)

**Pins:** `pins.json`, five of the captures of `../gene/gene.md`.
`reference.json` holds the figures measured in them.

## Checks against real data

**C3** of `../fidelity/gene_check.py`, at commit `c52e4071`, 2026-12-28. Every
figure is the pinned one, and the can-fail caught 6 of 6 changes to the
request. The run file is `gene.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_c52e4071/`.

No spec says yet how close the model must be, so C3 has no verdict.

| Figure | Model | Truck, 8 free starts | Truck, 214 blocked starts |
|---|---|---|---|
| first stage | 328 counts | 328 | 328 |
| peak command | 328 counts | 1733 to 1842 | 1736 to 1842 |
| crank stage starts after | none | 0.69 to 0.87 s | 0.69 to 0.88 s |
| dip inside the crank stage | none | 144 to 177 counts | 144 to 177 counts |
| last command of the request | 328 counts | 200 to 395 | 202 to 395 |
| torque commanded for | 1.00 s | 1.18 to 1.52 s | 2.29 to 2.55 s |
| B0 is `0x0B` for | 8.0 s | over 29 s | 4.58 to 5.10 s |
| first negative command after | 1.00 s | 1.28 to 1.78 s | 4.58 to 5.10 s |
| `0x644` B6 leaves `0x90` after the torque ends by | 0.01 s | 0.01 s | 2.30 to 2.56 s |
| from one request to the next, after a blocked one | asks once | 9.59 to 10.12 s | 9.59 to 10.12 s |

## The move into shared/models/

See `../gene/gene.md`, "The move into shared/models/": the old
`bench_vehicle.py` of gen-inhibit/main 17ad4a56 and the models sent the same
frames at `beca9fdf`.

One case differs. After a pass more than 6 ms late, the old rig sent every
slot it had missed in a burst. The model drops them (`../MODELS.md`, "A
pass").
