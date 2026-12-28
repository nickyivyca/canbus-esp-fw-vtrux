# The VCM

`vcm.py`, class `VCM`: two behaviours of the VCM. Each has its own switch and
its own sections below.

| Behaviour | Frames | Switch | Default | Used by |
|---|---|---|---|---|
| The evap flag | `0x649` | `evap` sets the flag; the frame is always sent | flag 0 | charge-interposer |
| The generator command | `0x051`, `0x644`, `0x617` | `gen_command` | None: off, nothing sent | gen-inhibit |

- **Port** `pt`: sends the frames above. With `gen_command` it reads `0x054`,
  the generator's speed. Without it, it reads nothing.
- **Output** `failed_starts`: the engine starts that failed in this wake. It
  is 0 without `gen_command`.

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

Nothing changed: at `1abf0c1f` it was compared with the flag that
charge-interposer/main 2571fc55 sent from its VCU class. See
`../fidelity/README.md`, "The move".

One order can differ. When a pass comes so late that several frames are due,
the order of `0x649` against `0x18EFC000` within that pass can change. The
frames of each id are the same.

# The generator command

`gen_command.py`, class `GenCommand`: `0x051` VCM_GenControl_0051, with which
the VCM starts the engine through the generator inverter and then loads the
generator. "Spec" in these sections is the gen-inhibit spec.

    VCM(clock, gen_command=GenCommand(start_at=12.0))

Deliver the inverter's `0x054` to the VCM's port. Without it every start
fails, because the VCM never sees the shaft turn.

## What it models

- `0x051` every 10 ms on a fixed grid, with its rolling counter in B5.
- The start request, its retry and its give-up (next section).
- `0x644` with each `0x051`: B6 is `0x90` from the request until the engine
  has caught, or until B0 goes back to `0x08` after a failed start. Otherwise
  it is `0xF0`.
- `0x617` with each tenth `0x051`: B7 is always `0xC8`, no fault.

## The request

| Stage | Torque, counts | Speed reference | B0 | It ends |
|---|---|---|---|---|
| `s1` | 280 to 328 | 799 | `0x0B` | after 0.65 to 0.87 s |
| `p1` | the peak, 1600 to 1842 | 799 | `0x0B` | at 200 rpm, or after 0.50 s |
| `d1` | 64 to 177 | 799 | `0x0B` | after 0.10 to 0.17 s |
| `p2` | the peak | 799 | `0x0B` | at 500 rpm, or after 0.50 s |
| `d2` | 144 to 395 | 1199 | `0x0B` | at 900 rpm: caught. At time T: failed |
| `held`, after a failed start | 0 | 99 | `0x0B` | after T more |
| `back` | -200 | -1 | `0x08` | after 0.03 s |
| `idle` | 0 | -1 | `0x08` | 5.01 s after B0 went to `0x08`: the next request |
| `run`, after a catch | 0, then down to -275 | 999 | `0x0B` | at `stop_at` |
| `stop` | -240 | 99 | `0x0B` | after 0.50 s |

- **T** is the request's length when nothing turns: `s1` + `d1` + 1.5 s, 2.25
  to 2.54 s. It counts from the request's start.
- **From one failed request to the next:** 2 T + 5.01 s, 9.51 to 10.09 s.
- **The levels belong together.** On the truck all the torque levels, and the
  lengths of `s1` and `d1`, drift slowly with one quantity that the captures
  do not name. `peak` picks the row (`LEVELS`), and the model interpolates.
- **The give-up:** a start that fails is counted as B0 goes to `0x08`. At 101
  the VCM asks no more. A start that catches does not lower the count.
- **After a catch** the torque stays 0 for 0.10 s, falls by 970 counts a second
  to -275 and stays there. From 5 s after the catch it is `load`.
- A speed reference comes one frame after its stage, as on the truck.
- The references are the raw value less `0x8000`, as the DBC has them.

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `start` | True | False: the VCM never asks for the engine |
| `start_at` | 12.0 s | when the first request starts |
| `stop_at` | None | from then on the VCM asks no more, and stops an engine that runs. None: never |
| `peak` | 1736 | the peak, 1600 to 1842 counts; it sets the other levels. Another value is refused |
| `load` | (-1200, 1499) | torque and speed reference from 5 s after a catch |
| `failed_starts` | 0 | the count at the start, to test near the give-up |

`gen_seconds` is gone. `stop_at` replaces it.

## Known gaps

| Gap | Direction of the error |
|---|---|
| `load` is a chosen figure. On the truck the load follows the power that is asked for. | The generator's load says nothing about the truck's from 5 s after a catch. |
| The levels do not drift during a run. The truck's peak rose from 1739 to 1759 in 101 blocked starts. | A long run of starts keeps one spacing. |
| In one failed start the truck's peak dropped to 1581 counts and climbed back to 1608. The model's peak is constant. | The peak is up to 27 counts too high there. |
| An engine that stalls after a catch is not noticed. The truck starts it again, and counts it as a failed start. | A test sees a generator loaded at standstill. |
| In 6 requests of the archive `s1` was longer than its level says, by up to 0.3 s. What makes it longer is not known. | The model's retry spacing is a little too regular. |
| `stop_at` during a request lets that request end first. What the truck does then was not measured. The `stop` stage rests on three stops, and on one of them the truck skipped it. | The stop's shape is approximate. |
| `0x5A0` is not sent. On the truck its B5 carries the count of failed starts. | A harness must send it, for example from `failed_starts`. |
| `0x617` is sent at 10 Hz. The truck sends it at 4 Hz, and its B7 also reads `0xC9` at times, a state whose meaning is not known. | A product's timeout on `0x617` is tested less hard than on the truck. |
| The frames are on an exact 10 ms grid while the harness is on time. The truck's gaps run from 3.97 to 18.7 ms. | A product that must answer before the next frame gets more time than the shortest truck gap gives. |

## Data it rests on

**Pins:** `pins.json`, 12 captures. `reference.json` holds the figures measured
in them. The table `LEVELS` and the lengths are fitted on these captures, and
C3 checks the model on the same ones.

| Capture | Start requests |
|---|---|
| `truck_passive1`, `truck_passive2`, `truck_real3` (2026-09-06) | 3 caught, 6 blocked |
| `witness_20261213T202219`, `witness_20261215T223610` | 208 blocked, 5 caught |
| `vtruxgeneratoroverheattest` (2026-03-18) | 5 failed with no inhibitor, and caught ones |
| six head-unit logs, `vtrux_2026*` | caught ones, at peaks the others do not have |

The three speed limits lie between the highest speed that did not end a stage
and the lowest that did, over the free requests of the archive: 198 and 201,
499 and 501, 899 and 902 rpm. (Script and output in reverse-it:
`artifacts/gene-vcm-model-checks/request_exits.py`, `.txt`.)

The rules for `0x617` rest on the 2026-09-06 runs with the inverter's fuse out:
B7 stayed at `0xC8` in all 176 frames.

## Checks against real data

**C3** of `../fidelity/gene_check.py`, at commit `3c90d669`, 2026-12-28. It gives
the model the truck's own `0x054`, one start request at a time, and compares
what the model commands with what the truck's VCM commanded. Every figure is
the pinned one, the finding holds, and the can-fail caught 15 of 15. The run
file is `gene.txt` in reverse-it, in
`projects/vtrux/notes/artifacts/gene-vcm-model-checks/runs/shared_models_3c90d669/`.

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

The tests, `../fidelity/test_gene.py`, run the VCM and `Gene` in closed loop:
the engine starts at the crank stage, a blocked start is tried again after 9.59
s, and the give-up. 17 pass, and the can-fail caught 21 of 21.

## The move into shared/models/

See `../gene/gene.md`, "The move into shared/models/": the old
`bench_vehicle.py` of gen-inhibit/main 17ad4a56 and the models sent the same
frames at `beca9fdf`.

One case differs. After a pass more than 6 ms late, the old rig sent every
slot it had missed in a burst. The model drops them (`../MODELS.md`, "A
pass").
