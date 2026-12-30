# `tools/engine_sim/`: the generator set, with the old script or the engine monitor on its bus

**Owner:** gen-inhibit tester. Made 2026-12-28 (user, 2026-12-28, Q141).

There are two simulations here, with the same models of the VCM, the inverter and the engine:
- **in real time,** on two virtual CAN segments, with a process of its own between them. That is
  the user's old smog script, and it must reproduce the real logs of 2026-06-17;
- **on virtual time,** with the engine monitor module's real code on the VCM's bus
  (`../../engine-monitor/SPEC.md` M9.1 and M9.2). See "The engine monitor module".

```
the VCM  <-- segment "vcm" -->  the bridge  <-- segment "gene" -->  the inverter, the engine
    \____________________ the throttle wire ____________________________/
```

| File | What |
|---|---|
| `engine_bench.py` | The bench: the two segments, the models' passes on the host's time, the bridges and the drives. Run by hand, it shows the set through a plain wire |
| `bridge_proc.py` | The bridge's process: `--wire`, or `--old-script` |
| `g5_live.py` | The old script against the real logs: G5 of `shared/models`' `fidelity/genset_check.py`, in real time. `--can-fail` |
| `test_engine_bench.py` | The tests of the bench. `--mutants` |
| `capture_pins.json` | The can-tools commit whose `canbench` reads the logs. It is the one that `shared/models` pins, and not `../can_tools_pin.json`'s |
| `engmon_check.py` | **The simulation of the engine monitor module (M9.1, M9.2):** each start, end and trip from its own cause, the long runs in every state of the ECM and with the four drives, the controller stuck at the cap with each zero point of it, no cap, and the old script as the control. The results are in `../../engine-monitor/VERIFICATION.md` |
| `engmon_sim.py` | What it runs on: the module as a library, the models on virtual time, and the rules that every answer must keep |
| `engmon_host.c` | The C side of that library. It is compiled with `../../firmware/main/gi_engmon.c` into `scratch/engmon/` |
| `test_engmon_sim.py` | The can-fail: one fault at a time in a copy of the module, and the line of `engmon_check.py` that must fail for it |

## The engine monitor module

```bash
systemd-run --user --scope --slice=build.slice python3.13 -B gen-inhibit/tools/engine_sim/engmon_check.py --csv FILE.csv
systemd-run --user --scope --slice=build.slice python3.13 -B gen-inhibit/tools/engine_sim/test_engmon_sim.py
```

- **It is on virtual time,** so it runs in `build.slice`. The whole check takes about 2 minutes.
- **The module does not sit between two buses.** It hears the VCM's `0x051` and answers it, and the
  inverter gets both frames.
- **The measured drive** reads the truck's logs, as `g5_live.py` does ("Running the real-time bench"). Without the
  archive its lines say NOT-RUN, and the check does not pass.
- **The lines:** `RESULT PASS`, `NOT-AS-SPECIFIED`, `NOT-RUN`, or `REPORT` for what is shown and not
  judged. They judge by M9.1's final numbers (user, 2026-12-30, Q189).
- **With no cap, each run must end by a trip of the module's own** that a runaway can cause: the
  overspeed, the band, or the generator that does not follow. A run still on when its time is over must be
  at most 25 s old: M7 judges the band after 5 s, within any 20 s.
- **Three figures are this check's own:** a swing of 100 rpm or more is a limit cycle, the mean speed
  must be within 10 rpm of the target, and the ECM always gives fuel under 1200 rpm.
- **What it does not show:** one pass is 10 ms, and an answer reaches the inverter in the pass of the
  VCM's frame. So no answer is late or lost, and nothing here tests the shared intercept. The bench
  does (M9.3).

## Running the real-time bench

```bash
systemd-run --user --scope --slice=bench.slice python3.13 -B gen-inhibit/tools/engine_sim/test_engine_bench.py
systemd-run --user --scope --slice=bench.slice python3.13 -B gen-inhibit/tools/engine_sim/g5_live.py --out FILE.csv
```

- `g5_live.py` reads the truck's logs from the CAN log archive. Set `CANARCHIVE_LOCAL` or
  `CANARCHIVE_SSH` first (reverse-it's `data-sources-logs.md`).
- Install `canbench` once in each worktree. In the pinned `shared-<tag>/shared/tools`:
  `python3.13 -B -m vtrux_pins can-tools install --pins <this folder>/capture_pins.json`.
- **Segments:** `engine_bench.py` 239.0.2.20:43230 and 239.0.2.21:43231, the tests
  239.0.2.28:43238 and 239.0.2.29:43239, `g5_live.py` two for each job from 239.0.2.40:43240 on.
  A segment that is taken or not quiet is refused.

## What was changed in the old script

Nothing in its source, whose sha256 is checked. Around it:
- `can.Bus` gives it a virtual port in place of each SocketCAN channel;
- its `input()` reads a pipe, and the harness writes a line there in place of the Enter key;
- its band edge and its cap are set for each run. They were changed on the truck during the
  drive.

A virtual port here does not hear its own frames, as a SocketCAN port does not. Without
that, a bridge on this transport would forward its own frames for ever.

## What it does not show

- **The buses carry the models' frames only.** The truck's carried many more, and the script
  forwarded them all.
- **The bridge is not a real adapter.** Its delay is that of two UDP sockets and Python.
- **The fuel, its state, the cylinder mode and the driver's load come from the log.** The models do not
  predict them.
- The models' own limits are in `shared/models/engine/engine.md`, "Known gaps".

## Exchanging the parts

- **The bridge:** a class with `args()`, the command line of its process after the two
  addresses. `Wire` and `OldScript` are the two there are.
- **What drives the engine:** a class with `at(t, bench)`, which gives the inputs to set.
  `Measured` replays a log, `Steps` makes sudden changes, `Random` changes at random from a
  seed, and `Worst` always works against a controller that holds a speed.
- **The ECM's fuel state at a closed throttle has no default** (`extra_fuel`, from tag
  `2026.12.29.2`). `GenSet`, `Worst` and the command line (`--fuel normal` or `--fuel extra`)
  refuse a run without it. A run for a worst case needs both states: in the state with extra
  fuel the engine brakes less, and a runaway is about 1520 rpm faster.
