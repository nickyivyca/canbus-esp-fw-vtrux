# host_unit/

The firmware's own C++ unit tests, the implementor's. They moved here from
`firmware/test/host_unit/` at port step 2a (reviewer, 2026-11-03, item 7),
beside the tester's harness in `../fw_harness/`, which moved out of
`firmware/test/` at the same step; `firmware/test/` is gone. The tester's
harness files and their checks are described in `../fw_harness/README.md`.

```
wsl bash ".../charge-interposer/host_unit/run.sh"
```

Builds and runs every `test_*.cpp` in the folder with plain `g++ -std=c++11`
against `../firmware/main/`, and needs no environment set (unlike
`../fw_harness/host_bridge/run.sh`, which wants `REVERSE_IT_DIR`). The
binaries go in a run folder of its own under the tree's `scratch/`
(`../scratch_run.sh`, tool `host-unit`), never the system temp folder,
removed when it exits (2026-11-02). The rules below were kept out of
`main.cpp` so they could be tested here; the rest of `main.cpp` needs the
fake ports of spec 9.1 L2, which live in `../fw_harness/host_bridge/` rather
than in this folder.

One test, `test_vehicle_port.cpp`, also compiles
`../firmware/main/vehicle_port.cpp`, against the shared `twai_port` and
`can_port` headers at the tag `../firmware/shared_pins.json` pins and
`twai_port`'s host stand-ins for the ESP-IDF headers (`unit/mock/`). It
reads them from that tag's read-only checkout beside the worktree,
`../../../shared-<tag>/` (AGENTS.md, "Worktrees and branches"). If the
checkout is missing, `run.sh` says so, prints the command that creates it,
and that test does not build.

| test | covers |
|---|---|
| `test_bridge_health.cpp` | spec 8.2's `bridge_ok`: health **since the previous status frame**, not since boot. Both halves, because each is a different defect -- a failure inside one interval must clear the flag for **that frame**, and a clean interval afterwards must set it again. The vehicle port's `tx_failed`, bridged or the board's own (user, 2026-12-04), clears it the same way, for one frame, and a printed line does not consume it. Shown failing against both: ignoring the vehicle-side input (the pre-2026-10-04 behaviour) fails 2 checks, and never advancing the baselines (the "since boot" defect of review item B-3) fails 7. 38 checks (2026-12-04, with `tx_failed`) |
| `test_charger_tx_failures.cpp` | spec 2.2's `0x7F6` B7, "charger not acknowledging while expected": the SUM of the charger port's three disjoint tallies -- queue full, controller failure, and the 100 ms age-out that discards a frame at the head without ever loading it (user, 2026-10-13) -- accrued only while the VCU's flow bit is 1, with a delta that arrives outside a session DISCARDED rather than banked for the next one. 18 checks: one per tally, the three together in one pass, both sides of the gate, the mid-session boot of 2.2's last sentence, and the unsigned subtraction that makes a counter wrap harmless |
| `test_held_frames.cpp` | spec 2.4's frames held at a switch to listen-only, `held_frames.h` (twai_port T17): a frame held with the bridge's tag counts as a bridged frame that failed to reach the vehicle (8.2), one with any other tag, the board's own untagged 0 included, counts as the board's own and does not; each frame is counted once, in one tally. Its wiring into `main.cpp` (the hook, the tagged sends) is not reached here: that is the L2 harness's `bridge-ok-switch-discard` |
| `test_loop_time.cpp` | the `looptime` image's pass times, `loop_time.h` (spec 2.3's watchdog time T): a pass from `begin()` to `end()`, a gap from one `begin()` to the next with the causes of the pass it holds, each kept as its largest since boot and since the window's reset, a reset clearing the window only, an equal value keeping the first one's causes, a pass across a 32-bit clock boundary, the cause text in order or `-` and its buffer's size, a bus-off pass (in the episode, the one that ends it, an episode between two snapshots), and the parser of the serial command `F<n>` (1 to 6 digits ended by CR or LF, `F0`, a seventh digit, no digit or another byte dropping it, `F` starting again), and the parser of `S<ms>` and its range (1 to 5 digits ended by CR or LF, a sixth digit, no digit or another byte dropping it, `S` starting again, each of `F` and `S` dropping the other's command; 0 and above 10,000 refused, 1 and 10,000 taken). Its wiring into `main.cpp` is not reached here: the L2 build does not set `INTP_LOOP_TIME` |
| `test_vehicle_mode.cpp` | spec 2.3 and spec 2 (B-7c), `vehicle_mode.h`: a switch of the vehicle port is asked for only when the port's recorded mode is not the core's wish, and never while the port is bus-off, in either direction, nor over 1,000 passes of a bus-off with the wish unmet (user, 2026-12-04). Its wiring into `main.cpp` (`applyVehicleMode()` and the fresh bus-off read) is not reached here |
| `test_vehicle_port.cpp` | spec 2.4's `twai_port` settings as `vehicleSetup()` (`vehicle_port.cpp`) gives them to `twai_port_setup()`, from stubs that record them: bus-off recovery never (spec 2, B-7c), in the bridge's call and a bench variant's; RTR dropped, accept-all, the caller's mode and queue depths (the bridge's 64 and 32), a failed install reported, retries on, no hooks, the kept-driver switch and its held hook only when asked for; then `twai_port` registered with `can_port` for the vehicle port. The defaults stub sets every field the other way, so each check shows `vehicleSetup()` sets it |
| `test_usb_zlp.cpp` | spec 8.3's serial lines, `usb_zlp.h`: the zero-length USB packet goes out once per burst of output, only after a print, and only when HWCDC's ring is empty and the host has taken the last packet; a poll that cannot send keeps it due, so a host that stops reading gets nothing and gets it once it reads again (the charge-interposer reviewer, 2026-11-28). Its wiring into `main.cpp` is not reached here: the L2 build compiles `main.cpp` with `INTP_NO_SERIAL`, where the packet is compiled out with the prints |

(Check counts measured by the tester, 2026-10-13, at 9c42964: 20 and 18,
all OK.)

**`test_charger_tx_failures.cpp` is not a smaller copy of `test_l2_bridge`'s
`tx-fail` arm.** That arm drives the same field end to end through
`main.cpp` and is much the stronger test of the wiring -- the frames in it
fail by aging out, so it reaches the 2026-10-13 clause too. What it cannot
discriminate is the shape of the number: its flow-1 assertion is
`gated > 0`, which an implementation that banks failures from outside the
session and adds them to the next one also satisfies, reporting a bigger
number rather than a wrong-looking one. The unit case "and they are NOT
banked: the session starts at 0 even though the tallies stand at 1,000" is
an equality. *The implementor reports (2026-10-13, not re-run by the
tester) that six mutations of the header were run against these cases and
none survived, the baseline-only-when-counting mutation failing exactly
that case first.*
