# Engine monitor module: test results

**Owner:** gen-inhibit tester. This file holds the results of the tests that
`SPEC.md`, beside it, asks for. It follows the conventions of
`gen-inhibit/VERIFICATION.md`, "What this document is".

- Each entry names what was tested, on which code, the result, and the run files.
- The run files are in
  `$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/runs/`.
- **Only the WiCAN Pro's bench builds have the module,** `pro_engmon` and `pro_engmon23`.
  No result here is from a board, from the bench or from the truck.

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

## M8.3 and M6.3: the diag frames and the cap's zero point, host half

**The frames `0x7FA` and `0x7FB` of the whole firmware on the host, and the images' checks --
tester, 2026-12-31, on `bba521a9`. Result of the host half: AS SPECIFIED. The WiCAN Pro's bench
part: NOT RUN.** It covers M8.3 with `diag/engmon_diag_schema.md`, and M6.3's zero point as a
build setting (user, Q204).

- **Images,** by the code hash of their app: `pro_engmon` `32cecaf4f275`, `pro_engmon23`
  `ed64b992ca5c`, `man` `29b83eb50fda`, `pro_man` `0963d4d14f8b`. The last two do not have the
  module. Their code hashes are those from before the frames, so the frames change nothing there.
- **How the frames are judged:** `engmon_diag_check.py` runs the 24 cases of `engmon_test.c`, which
  is the whole firmware on the host in the WiCAN Pro's configuration. It decodes each frame that the
  driver takes with cantools, by the module's own DBC from git. The firmware's table is not used. It
  compares each value with the status page from just before and just after the frame.

| Case | Required | Result |
|---|---|---|
| each field of both frames | what the status page says, in the frame's steps | all agree, in Off, a dry run, a run, after each trip, and with only the module armed |
| `em_off_reason` while armed | why the module last went to Off | kept through an arm |
| the names of `0x7FA` | the DBC's | each of the 35 values was on the wire |
| the form | standard ID, DLC 8, schema 1, unused bits 0 | every frame |
| the rotation, with traffic | each page about every 1.2 s while the module or the inhibit is armed | seven pages in one order, each again after 1.216 to 1.217 s: module alone, both, inhibit alone |
| both off | no page | none |
| the rotation on a silent bus | recorded | 1.40 s. The reviewer accepted this on 2026-12-31: no one is there to miss it |
| the zero point 2300 rpm | on `0x7FB` and on the page | the same cases on a build with 2300 rpm pass, and say 2300 |

- **The images' checks** (`build_output.py`) pass on all four images. New rows: the module's tables
  regenerate from its DBC byte for byte, the DBC's hash is its layout hash, and the schema doc states
  both. The name says `_em_z23` if, and only if, the module was compiled with 2300 rpm.
- **The width check** covers the module's frames too: a value that could exceed its signal stops the
  build.
- **A difference found, and its correction:** on `d7310aa1`, `em_off_reason` read 0 (boot) after an
  arm, also when the last Off had another reason. The gen-inhibit reviewer ruled that the schema
  stands (2026-12-31). `5801c456` corrects the code. The result above is from after it.
- **Can-fail:** every planted fault is caught.
  - The diag frames, `product_mutants.py --engmon-diag`: 20 of 20, on `99cfec8b`.
  - The module in the whole firmware, `--engmon`: 55 of 55. 54 are from the full run on `99cfec8b`.
    X99 did not apply there, because its code had moved. It is caught on `bba521a9`, in a run of
    its own.
  - The decoder: 26 of 26. The rows of `test_engmon_row.py`: 55 of 55.
- **Which commit each run is on:** the whole-firmware test passes on `99cfec8b` (WiCAN Pro) and on
  `0e89db1f` (WiCAN OBD, which does not have the module). The images are builds of `03dd2ca9`. From
  `03dd2ca9` to `bba521a9` only tests change, so the code is the same.
- **What it does not show:**
  - No frame is from a real board. The bench part is open: the frames on the WiCAN Pro's own bus,
    their period there, and the page beside them.
  - The time on the host is virtual, so the periods do not show the load of a real board.
- **Run files:** `runs/engmon_diag_20261231/`. The verdicts of the frames are in
  `shim_wican_pro_99cfec8b/engmon_diag.txt` and `diag_check_zero2300_fac84b86.txt`, the images' in
  `judge_*.txt`, the faults' in `final_mut_*.txt` and `mut_X99_bba521a9.txt`. The short tests, run
  again on main `fac84b86`, are in `short_tests_fac84b86.txt`.
