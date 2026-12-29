# The VCM

`vcm.py`, class `VCM`: two behaviours of the VCM. Each has its own switch and
its own sections below.

| Behaviour | Frames | Switch | Default | Used by |
|---|---|---|---|---|
| The evap flag | `0x649` | `evap` sets the flag; the frame is always sent | flag 0 | charge-interposer |
| The generator command, with the speed loop | `0x051`, `0x644`, `0x617`, `0x5A0` | `gen_command` | None: off, nothing sent | gen-inhibit |

- **Port** `pt`: sends the frames above. With `gen_command` it reads `0x054`,
  the generator's speed. Without it, it reads nothing.
- **Output** `failed_starts`: the engine starts that failed in this wake. It
  is 0 without `gen_command`.
- **Output** `throttle_pct`: the throttle wire to the ECM, in %. Connect it to
  `../engine/`.
- **Inputs** `load_throttle_pct` (default 0) and `load_ref_rpm` (default 1000): the
  load. A harness gives it ("The speed loop").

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

`../fidelity/genset_check.py`, at commit `e7d8e053`, 2026-12-28 (run file
`genset.txt` in reverse-it, in `projects/vtrux/notes/artifacts/engine-model/runs/shared_models_e7d8e053/`).
Its can-fail caught 16 of 16. G3, G5 and G6 run the VCM with the
inverter and the engine: `../engine/engine.md`, "The generator set".

| Check | Limit | Result |
|---|---|---|
| **G1** the idle command, medians in bins of 50 rpm from 700 to 2750 | 1 Nm (user, Q136) | at most 0.10 Nm, 34 of 41 bins with data |
| **G2** the command under load, open loop over 30 s, check half | proposed: 70 % within 15 Nm, 90 % within 30 | 76.4 %, 93.0 % of 2.0 h |
| **G2** the same while the throttle moves by 15 counts or more in 1 s | proposed: 75 % within 30 Nm | 82.7 % of 586 s |
| **G4** 29 stalls: reference 100, `0x644`, B0, the next request, the count | proposed: 0.05 s, the same count | within 0.03 s, the same count |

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
