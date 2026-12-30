# Engine monitor module: test results

**Owner:** gen-inhibit tester. This file holds the results of the tests that
`SPEC.md`, beside it, asks for. It follows the conventions of
`gen-inhibit/VERIFICATION.md`, "What this document is".

- Each entry names what was tested, on which code, the result, and the run files.
- The run files are in
  `$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/runs/`.
- **No image has the module yet.** No result here is from a board, from the bench or
  from the truck.

## M9.1 and M9.2: the simulation

**The module's code against the models of the VCM, the inverter and the engine -- tester,
2026-12-30, on `gi_engmon.c` and `gi_engmon.h` of `75b85b68`. Result: AS SPECIFIED. All 171
judged lines pass, none was left out, and 68 of 68 planted faults are caught.** It covers
M2.2 to M2.4, M2.7, M2.8, M3.2, M3.6, M3.7, M4 to M7, M9.1 and M9.2.

- **How:** `gen-inhibit/tools/engine_sim/engmon_check.py` at `5bf28b19`, all parts, 10
  minutes, 10 seeds. The module is compiled for the host as it is. The models are
  `shared/models` at tag `2026.12.29.4`. The time is virtual, in passes of 10 ms.
- **What drives the engine:** the fuel normal, extra or cut off, with six and four
  cylinders, and the ECM's torque at its least, at 0 and at its most. The fuel moves in the
  four ways of M9.1. The measured drive is the pushes of 2026-06-17 from the truck's logs.

| Case | Required | Result |
|---|---|---|
| stuck at the cap, zero point 2100 rpm | below 2500 rpm | 2114 rpm at most |
| stuck at the cap, zero point 2300 rpm | below 2500 rpm | 2301 rpm at most |
| no cap: what ends a run | a trip of the module's own, for every run | 745 runs, each ended by one or still young at the end of its time. The overspeed trip, or the band trip where 50 Nm does not reach 3000 rpm |
| no cap: the peak | recorded | 3080 rpm |
| the module as it is, after the first 5 s | in the band for 99 % of the time or more | 100 % in every drive, with no trip |
| the module as it is, 10 minutes in one state | no limit cycle | a swing of 1.1 rpm at most |
| each start, end and trip, from its own cause | each happens | each does, at its limit and at its time |
| the old script, 10 minutes (the control) | its limit cycle shows | a swing of 993 rpm at least, in the band 65.7 % of the time at most |

- **Every answer of every run** kept the limits of M3.2, M5.3, M5.6 and M6.
- **The first 5 s and the generator's own lag** (M7): a run needed at most 1.51 s to reach the
  band. `0x471` was never more than 6.2 Nm from the command for 0.3 s.
- **Four figures are the harness's own,** not the spec's:
  - a swing of 100 rpm or more in each 10 s is a limit cycle;
  - the mean speed must be within 10 rpm of 1800 rpm (the result was 0.2 rpm at most);
  - the ECM always gives fuel under 1200 rpm;
  - with no cap, a run still on when its time is over must be at most 25 s old. The oldest was
    10.4 s.
- **Can-fail:** `test_engmon_sim.py`, at the same commit. Each of 68 faults, planted in a copy
  of the module, fails the line that is there for it. The unchanged module passes the same
  lines, without the measured drive.
- **What it does not show:**
  - An answer reaches the inverter in the pass of the VCM's frame. So no answer is late or
    lost, and the shared intercept is not tested. That is M9.3's, on the bench.
  - M8 is not tested: the requests, the status and the diag frame are not in the code yet.
  - Above about 3000 rpm the engine's model rests on one event (M10.4). The peak with no cap
    is there.
- **Run files:** `runs/engmon_sim_20261230/`: `full_5bf28b19.txt` (every line and the table),
  `full_5bf28b19.csv` (the table), `mut_5bf28b19.txt` (the can-fail).
