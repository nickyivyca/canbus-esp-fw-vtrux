# harness_checks/

The charge interposer's checks of the checks: mutation scripts, can-fails
and controls that show a test can fail, run by the harness suite
(`../bench_suite.py:harness`). The `.sh` scripts and `monitor_6h_diff.py`
and `switch_discard_witness.py` run on madhouse-debian (bash and g++), from
the code the runner ships there; the rest run locally. Owner: the
charge-interposer tester (harness).

They moved here from reverse-it's
`projects/vtrux/notes/artifacts/interposer-firmware/` folder in port step 0
(reviewer, 2026-10-26). The SeaDrive copies stay there, with a pointer,
until nothing reads them. Since the move:

- Each script tests the tree it is in: `charge-interposer/` is found from
  its own location (`paths.code_dir()` for the Python ones). INTERPOSER_CODE
  is not needed; if it is set to another tree, the script refuses.
- Fixtures still come from SeaDrive: `REVERSE_IT_DIR` for the traces and
  goldens, and `L3_STIMULUS` (else the copy under `REVERSE_IT_DIR`) for the
  pinned L3 stimulus, which until the move was looked for beside the script.
- The `.sh` scripts work in a run folder of their own under the tree's
  `scratch/`, `scratch/cih/<tool>/` (short names since 2026-11-05), from
  `../scratch_run.sh`, never the system temp folder, removed when the
  script exits (tester, 2026-11-02, the reviewer's item (B)). Until then
  they wrote to `$TMPDIR` or `/tmp`, and `busoff_mutations.sh` and
  `twai_mutations.sh` to one fixed folder each, which two runs at once
  shared. Tested by `../scratch_run_test.py`.
- Since port step 2b (tester, 2026-11-08) the scripts that build
  `test_l2_bridge` from a copy (`l2_mutations.sh`,
  `rx_order_prefix_control.sh`, `tx_fail_banking_mutation.sh`,
  `switch_discard_witness.py`) build it as `host_bridge/run.sh` does, by
  its `l2_build.sh`: on the shared TWAI driver fake, with the real
  `twai_port` and `can_port` compiled as C, from `TWAI_FAKE_DIR` or the
  pinned checkout. They mutate only the interposer's own code.
  `twai_mutations.sh` retired with `port_twai.cpp` and `test_twai_port`;
  its mutants' sites moved into `l2_mutations.sh` (D, H, K, L).
- Since 2026-11-11 (tester; the 2b acceptance run `accept_2b_..._b467`)
  every script here that builds a host_bridge test from a copy takes the
  test's sources, objects and `-D` flags from `l2_build.sh`'s
  `hb_test_inputs`, which `run.sh` uses too: `l2_mutations.sh`,
  `conformance_mutations.sh`, `hold_mutations.sh` and
  `rx_hook_mutations.sh`. The last three kept their own lists until then,
  missed the shared include folders `idf_host.cpp` (added at 2b) needs, and
  their controls did not build in that run. `busoff_mutations.sh` still
  named its sources (no glob, so no `idf_host.cpp`), and
  `hold_cadence_gate_mutation.sh` builds the core's host runner alone.
- Since the charger port's adoption (tester, 2026-12-02; port stage (b)) the
  charger port is shared/mcp2515_port on the shared MCP2515 fake.
  `busoff_mutations.sh`, `rx_hook_mutations.sh` and
  `conformance_mutations.sh` retired with what they mutated or ran (this
  project's own MCP2515 model and `test_mcp2515_busoff`): the chip's
  datasheet behaviours, the conformance sequence on the fake and M10 are
  shared/mcp2515_port's own tests and mutants, with VERIFICATION.md entries.
  `hold_mutations.sh` (`load_order_mutations.sh` from 2026-12-07) and
  `rx_order_prefix_control.sh` now break the port in
  a copy of the pinned shared checkout's `twai_port`, `can_port` and
  `mcp2515_port`, which `l2_build.sh` builds from when `TWAI_FAKE_DIR` names
  the copy's fake; the pinned checkout is never written.
  `shared_fake_canfail.py` copies `mcp2515_port` with the other two.

| File | What |
|---|---|
| `l2_mutations.sh` | Mutation check for `test_l2_bridge`. Item C (tester, 2026-12-05; spec 2 B-7c and 8.2 as changed 2026-12-04): H inverted to the vehicle port set up with automatic recovery, caught by `busoff-vehicle`, `switch-wait-busoff` (twai_port T21), `round-busoff` and the contract (H-H4); SW and SW2, a switch asked for while the vehicle port is bus-off; TF and TF2, the vehicle port's `tx_failed` left out of `bridge_ok`, caught by `bridge-ok-diag-failed` and `bridge-ok-veh-failed`; BO-BO3, `bridge_ok` kept set while the vehicle port is bus-off, caught on the `0x7F4`s handed to the driver while bus-off by `busoff-vehicle`, `switch-wait-busoff` and `round-busoff`, and NJ, no status frame handed over while bus-off, which `busoff-vehicle` must report as not judged (exit 3, no FAIL; `mutate_nj`, with a self-test that a FAILing case is not taken as not judged) (the reviewer's answer (b), 2026-12-05); W and X moved to `busoff-charger`; G, M and S retired (no status frame after a vehicle bus-off, and no restart after recovery). Since port step 2b also M (frames lost at the restart after bus-off recovery left out of the RX overflow count, spec 2.4; retired 2026-12-05), N (the half-open bridge against `failed-start-vehicle`, now caught by the vehicle port's `tx_refused`), O and P (frames toward the vehicle, and the status frames, sent in listen-only); and Q-X, one mutant per line of spec 2.4's counter mapping in `port_view.h` (`rxDropped`'s three parts, `txDropped`'s two, `busErrors`, `busOff`, `busOffEvents`), each caught by `test_canport_contract`'s vehicle half on its own check (tester, 2026-11-09, the reviewer's ruling); and Y and Z, main.cpp's dispatch by port under spec 2's "The charger's frames count only from the charger port" (vehicle-port SA `0xC0` frames handed to the core's charger handler instead, or as well), each caught by the `sa-c0-vehicle-port` case (tester, 2026-11-13, tracker G); and S5a-S5c, diag schema 5 (spec 8.2, user 2026-11-23): a misfit counted on every diag report, caught by the misfit check every case ends on, and the retired firmware version 9 back in `0x7F4` B1 or in `0x7F7` B4-B5, each caught by `fields` (tester, 2026-11-24); and KS1-KS3, the bridge's kept-driver switch (twai_port T14, item 3): a vehicle port that never switches, one that never comes back to normal, and a vehicle-bound frame handed to `twai_transmit` with the controller listen-only, each one the driver's install mode passed, caught now that `test_l2_bridge` reads the controller's mode register (tester, 2026-12-02, the reviewer's order). With the charger port's adoption (2026-12-02): A is the harness's charger frames never reaching the chip (`chip_view.h`), since INT is the shared fake's; E is `charger_port.h`'s `drop_rtr`; K-M and Q-X read the service pass's snapshot (`snap_`). FB, a switch fallback's receive discards left out of `main.cpp`'s RX overflow sum (spec 2.4), caught by `fallback-rx-overflow` (tester, 2026-12-02). RG1-RG2, spec 2.4's registration: the charger port (`charger_port.h`) or the vehicle port (`vehicle_port.cpp`) set up but not registered with can_port, each caught by `test_canport_contract`'s registration line for that port (tester, 2026-12-02, the reviewer's Q1 on spec 12 "2.4, 9.1") |
| `load_order_mutations.sh` | Mutation check for spec 2's order of every frame on the charger port, mcp2515_port M7's load rule, as `test_l2_bridge`'s `sameid-*` cases judge it (tester, 2026-12-07, the adoption of mcp2515_port 2026.12.07.3; the charge-interposer reviewer's M7 item 2): in a copy of the pinned shared/mcp2515_port, A every free buffer requested, highest first, even above a buffer that waits (caught on "no transmit request above a buffer that is not free", errata DS80000179H item 1), B the free buffers loaded from TXB0 up (caught on the order). It was `hold_mutations.sh`, the mutation check for the same-identifier hold, from 2026-10-09 until M7 deleted the hold (user, 2026-12-05) |
| `tx_fail_banking_mutation.sh` | Can-fail for `test_l2_bridge`'s tx-fail case |
| `hold_cadence_gate_mutation.sh` | Can-fail for the two hold-cadence unit traces |
| `rx_order_prefix_control.sh` | Can-fail control for spec 2's receive-order cases (since 2026-12-02 on a copy of the pinned shared/mcp2515_port: N2 and N1 at its status re-read after the RXB0 read) |
| `shared_fake_canfail.py` | Can-fail for host_bridge on the shared TWAI fake: host_bridge on copies of the fake's checkout (`twai_port`, `can_port` and, since 2026-12-02, `mcp2515_port`, `TWAI_FAKE_DIR` naming each copy's fake), compared with the acceptance adapter's masked-log comparer; two unchanged copies must compare the same, and each of three mutants from the fake's own `mutate.py` must compare different from the first. Until port step 2b the reference was our own fake (`TWAI_FAKE=shared`, port step 1b's acceptance E). Run as `run.sh --can-fail`, on madhouse (gcc, g++). The copies are made writable (`writable_copy`, 2026-11-17; `test_canfail_read_only`): a pinned checkout is checked through git (shared/tools R23), and one made before R23 may still be read-only. Its test: `../twai_fake_option_test.py` (tester, 2026-11-02, the reviewer's order; 2026-11-08 for 2b) |
| `t10_header_check.py` | twai_port T10's fake against ESP-IDF v5.4.2: its `driver/twai.h` declares what ESP-IDF's `driver/twai.h` and `hal/twai_types.h` declare, with the same values, for the S3 and the C3, each side read with that chip's `#if` branches; every remaining difference is a named allowance that must still be needed. Reads the fake at the pin (or `TWAI_FAKE_DIR`) and the install by `IDF_PATH`, refused unless v5.4.2; local, in a shell exported for that IDF. `--can-fail`: nine edited copies (a field, a define, a prototype, an enum item, the other crystal's timing branch, a missing function, BRP_MAX, a new ESP-IDF define, a wrong version) and each rule shown to matter (port step 2b; the reviewer's ruling, 2026-11-08). Each edited copy comes from a read-only copy of the fake and is made writable (`writable_copy`, 2026-11-17, shown to matter like the rest): a pinned checkout is checked through git (shared/tools R23), and one made before R23 may still be read-only |
| `board_io_host_mutations.py` | Can-fail for `host_bridge/test_board_io_host`, the test of `board_io_host.cpp` (the host definitions of `main/board_io.h`, from the Arduino removal, spec 9; tester, 2026-12-05): 19 mutants of `board_io_host.cpp` (the delays, `now_ms()`/`now_us()` and their 32-bit cut, `\r\n`, line keeping, the `con_begin()` gate, dropped lines, `con_ready()`, `con_read_byte()`), each built as `run.sh` builds the test (`l2_build.sh`) from a copy, after the unmutated copy passes; each must build and fail. A mutant that does not build is broken, not a kill. Run in `build.slice` |
| `switch_discard_witness.py` | Whether the two switch-discard cases can FAIL: copies of `main.cpp` whose held-frame hook books no frame, or books the board's own frames too, each failing its case on its spec check (tester, 2026-12-02, with the bridge's T14 adoption). Until then a PASS witness: a copy that booked the frames, while the case was a known FAIL |
| `monitor_6h_diff.py` | MONITOR held past 6 h, on `machine.cpp` (spec 6); `--can-fail`, `--corrupt-pin` |
| `clause1_fall_mutations.py` | Can-fail for clause 1's exemptions in `run_scenario._hold_follows_loads` |
| `bypass_diag_mutations.py` | Can-fail for spec 9's declared `--bypass` exemption from the diag check |
| `e5_arming_controls.py` | E5's arming checks (spec 3), shown able to fail |
| `clamp_frame_cases.py` | Every HOLD page-01 frame that owes a clamp in a trace, listed |
| `cutover_verify.py` | Verifies the 2026-10-08 git cutover, file by file (historical). Its test, `cutover_verify_test.py`, is retired (reviewer, 2026-10-31): the full mode copied SeaDrive's `tools/interposer/`, emptied after the move it checked, and its `--guard-test` had nothing left to guard; it is in git history |
