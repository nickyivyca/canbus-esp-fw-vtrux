# shared/twai_port: verification evidence

Test evidence that the code in `shared/twai_port/` meets each requirement
in `SPEC.md`, and the evidence its build-switch table (`vtrux_checks.json`,
shared/tools R20) rests on. Why each requirement is written as it is:
`VALIDATION.md`. The tester's file (`README.md`).

Each entry names the requirements it covers, the commit of the code it
tested, the checks and the commit they ran from, and its run files under
`$REVERSE_IT_DIR`, with each file's hash. A pass verifies the code it ran
on. Entries arrive as commits on a tester's `shared/twai_port/<topic>`
branch, and the reviewer of the project that needs them merges and pushes.

## `TWAI_PORT_HOST_SWITCH` refused by every ESP-IDF build (charge-interposer tester, 2026-11-28)

**What it is evidence for:** the table's entry for `TWAI_PORT_HOST_SWITCH`,
class "not a switch", kind "host-test-only define, refused by every ESP-IDF
build". No image can carry the define, so it has no image row. The
evidence is the refusal itself (charge-interposer reviewer, 2026-11-27).
**Code tested:** `shared/twai_port/CMakeLists.txt` and `twai_port_ll.h` at
`f41286d3` on `shared/twai_port/stage-b-fake`. Both files are the
implementor's `544d74ae`, unchanged to `f41286d3`. **Check:**
`shared/twai_port/test/host_switch_refused.sh` at `f41286d3`, clean tracked
tree. **Host:** madhouse-debian, ESP-IDF v5.4.2, gcc 14.2.0, in
`build.slice`. **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_twai_port_host_switch_f41286d3/`
(`SHA256SUMS` hashes both; the folder's `README.md` lists them).

| Check | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| ESP-IDF configure | PASS | A minimal ESP32-S3 project with `twai_port`, `can_port` and the x2 board. Without the define, `idf.py reconfigure` exits 0 and the component builds the S3 register file (the control). With `-DTWAI_PORT_HOST_SWITCH=1`, `idf.py reconfigure` exits 2 on the component's `FATAL_ERROR` (CMakeLists.txt:77): "vtrux/twai_port: TWAI_PORT_HOST_SWITCH is for host builds on the T10 fake only; an ESP-IDF build must not set it". | `host_switch_refused_plain.txt` (`af5cc33e...89fce8`) |
| Compile guard | PASS | `twai_port_ll.h` compiles on the host with the define (the control: the testers' host builds). With `ESP_PLATFORM` also defined, the compile stops on its `#error` (twai_port_ll.h:32). | `host_switch_refused_plain.txt` |
| Can-fail | PASS | `HOST_SWITCH_REFUSED_BROKEN=1` makes the two refused runs without the define. The check then fails both of them and exits 1. | `host_switch_refused_broken.txt` (`72fdf537...658dfd`) |

## Refusal rows on interposer images, tag 2026.11.27.2 (charge-interposer tester, 2026-11-27 PST)

**What it is evidence for:** shared/tools R20 for the component's table on
interposer images. Each test-only row must fail on an image built with its
switch and pass on one without it, and the component's scope must pass the
whole R20 check on an image without the switches.
**Code tested:** the component at tag 2026.11.27.2 (`7ce07f75`), in
charge-interposer `d6a29e6b`'s dev builds: bridge and truck (without the
switches) and s3probe (with `TWAI_PORT_S3_PROBE` and
`TWAI_PORT_TXABORT_PROBE`). **Check:**
`charge-interposer/fw_harness/refusal_pairs.py --component vtrux__twai_port`
at `2e2dbd8c` on `charge-interposer/tester/switch-checks`, clean tracked
tree, with the pinned shared/tools (tag 2026.11.17.4) `vtrux_checks.switches`.
Its test and can-fail: `charge-interposer/refusal_pairs_test.py` (21 of 21
pass; 34 of 34 mutants caught). **Host:** madhouse-debian, ESP-IDF v5.4.2,
in `build.slice`. **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_twai_port_r20_pairs_2e2dbd8c/`
(`SHA256SUMS` hashes the three files; the folder's `README.md` lists them,
with each build's R1 image hash).

| Check | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| `TWAI_PORT_S3_PROBE`, both rows | PASS | Each row fails on s3probe: the ELF defines `twai_port_s3_probe_build`, `twai_port_t19_init` and `twai_port_t19_line`, and the image carries `resetprobe`, `switchloop` and `unknown command; the commands are info`. Each row passes on bridge and on truck. | `positive_bridge.txt` (`61925cc7...7b3bfa`), `positive_truck.txt` (`84bab525...58ad40`) |
| `TWAI_PORT_TXABORT_PROBE`, strings row | PASS | Fails on s3probe: the image carries `"probe":"gi_txabort"` (not `/gi_txabort`). Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| `TWAI_PORT_TXABORT_PROBE`, symbols row | FAIL | Not shown failing on any interposer image. On s3probe, built with the switch, the ELF defines none of `twai_port_txabort_register`, `txab_handler` and `txab_uri`, so the row passes there. It passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| The component's scope, whole R20 check | FAIL | On bridge and on truck, the scope has two symbols that the table does not list: `RTC_NOINIT_ATTR` (twai_port_ll_esp32s3.c:154) and `S3_SUPPORTED` (twai_port_ll_esp32s3.c:147, :214). | `positive_bridge.txt`, `positive_truck.txt` |
| Can-fail on real builds | PASS | OFF and ON swapped (s3probe as OFF, the bridge build as the s3probe ON): FAIL 10, exit 1, each on its own check. | `negative_swapped.txt` (`c0ce3071...d8c639`) |

## Refusal rows on interposer images, tag 2026.11.27.5 (charge-interposer tester, 2026-11-27 PST)

**What it is evidence for:** shared/tools R20 for the component's table on
interposer images, as in the entry for tag 2026.11.27.2, after the table's
changes `80d85fc7` (`RTC_NOINIT_ATTR` and `S3_SUPPORTED`, "not a switch")
and `a2cab7de` (the `TWAI_PORT_TXABORT_PROBE` symbols row names
`twai_port_txabort_run`; charge-interposer reviewer, 2026-11-27). Both
failures of that entry are gone.
**Code tested:** the component at tag 2026.11.27.5 (`cf75bcfe`), in
charge-interposer `88396fce`'s dev builds, made at `53396ed2` (harness
commits only after `88396fce`): bridge and truck (without the switches) and
s3probe (with `TWAI_PORT_S3_PROBE` and `TWAI_PORT_TXABORT_PROBE`).
**Check:** `charge-interposer/fw_harness/refusal_pairs.py --component
vtrux__twai_port` at `53396ed2` on `charge-interposer/tester/switch-checks`,
clean tracked tree, with the pinned shared/tools (tag 2026.11.17.4)
`vtrux_checks.switches`. Its test and can-fail:
`charge-interposer/refusal_pairs_test.py` (21 of 21 pass; 34 of 34 mutants
caught). **Host:** madhouse-debian, ESP-IDF v5.4.2, in `build.slice`.
**Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_twai_port_r20_pairs_53396ed2/`
(`SHA256SUMS` hashes the three files; the folder's `README.md` lists them,
with each build's R1 image hash).

| Check | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| `TWAI_PORT_S3_PROBE`, both rows | PASS | Each row fails on s3probe (the 3 symbols and the 3 strings) and passes on bridge and on truck. | `positive_bridge.txt` (`1dd286db...cd6e6b`), `positive_truck.txt` (`a2cf2921...8df379`) |
| `TWAI_PORT_TXABORT_PROBE`, strings row | PASS | Fails on s3probe (`"probe":"gi_txabort"`). Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| `TWAI_PORT_TXABORT_PROBE`, symbols row | PASS | Fails on s3probe: the ELF defines `twai_port_txabort_run`. Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| The component's scope, whole R20 check | PASS | On bridge and on truck, no failure in the component's scope: no symbol unlisted, none stale, every refusal rule passes. | `positive_bridge.txt`, `positive_truck.txt` |
| Can-fail on real builds | PASS | OFF and ON swapped (s3probe as OFF, the bridge build as the s3probe ON): FAIL 11, exit 1, each on its own check. | `negative_swapped.txt` (`6bab0fc7...c2c375`) |

## Refusal rows on interposer images, tag 2026.11.28 (charge-interposer tester, 2026-11-28 PST)

**What it is evidence for:** shared/tools R20 for the component's table on
interposer images, as in the entry for tag 2026.11.27.5, after the table's
change `c6624601` (the `S3_PROBE_BUILD` row, "not a switch", in place of
`S3_SUPPORTED`; charge-interposer reviewer, 2026-11-27).
**Code tested:** the component at tag 2026.11.28 (`e9f123a4`), in the dev
builds of charge-interposer `78e019b8` (charge-interposer/main, the re-pin
to that tag), made at `78e019b8`: bridge and truck (without the switches)
and s3probe (with `TWAI_PORT_S3_PROBE` and `TWAI_PORT_TXABORT_PROBE`). Each
build's table is its own copy of the component's, read by `collect()`.
**Check:** `charge-interposer/fw_harness/refusal_pairs.py --component
vtrux__twai_port` at `78e019b8`, clean tracked tree, with the pinned
shared/tools (tag 2026.11.17.4) `vtrux_checks.switches`. Its test and
can-fail: `charge-interposer/refusal_pairs_test.py` (21 of 21 pass at
`78e019b8`; 34 of 34 mutants caught at `53396ed2`, and neither file has
changed since). **Host:** madhouse-debian, ESP-IDF v5.4.2, in
`build.slice`. **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_twai_port_r20_pairs_78e019b8/`
(`SHA256SUMS` hashes the three files; the folder's `README.md` lists them,
with each build's R1 image hash).

| Check | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| `TWAI_PORT_S3_PROBE`, both rows | PASS | Each row fails on s3probe (the 3 symbols and the 3 strings) and passes on bridge and on truck. | `positive_bridge.txt` (`3c12663f...e366a4e`), `positive_truck.txt` (`2d842d4f...eeb6e274`) |
| `TWAI_PORT_TXABORT_PROBE`, strings row | PASS | Fails on s3probe. Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| `TWAI_PORT_TXABORT_PROBE`, symbols row | PASS | Fails on s3probe. Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| The component's scope, whole R20 check | PASS | On bridge and on truck, no failure in the component's scope: no symbol unlisted, none stale (`S3_PROBE_BUILD` listed, `S3_SUPPORTED` no longer tested in an `#if`), every refusal rule passes. | `positive_bridge.txt`, `positive_truck.txt` |
| Can-fail on real builds | PASS | OFF and ON swapped (s3probe as OFF, the bridge build as the s3probe ON): FAIL 11, exit 1, each on its own check. | `negative_swapped.txt` (`0cb281c2...8a25da`) |

## Refusal rows on interposer images, tag 2026.11.29.4 (charge-interposer tester, 2026-11-29 PST)

**What it is evidence for:** shared/tools R20 for the component's table on
interposer images, as in the entry for tag 2026.11.28, on the code of the
T14/T17 fix and the T19 app's `switchloop n` (the charge-interposer
reviewer's order, 2026-11-29).
**Code tested:** the component at tag 2026.11.29.4 (`abb9820e`), in the dev
builds of charge-interposer `5c3fad5c` (charge-interposer/main, every shared
component pinned to that tag), made at `5c3fad5c`: bridge and truck (without
the switches) and s3probe (with `TWAI_PORT_S3_PROBE` and
`TWAI_PORT_TXABORT_PROBE`). Each build's table is its own copy of the
component's, read by `collect()`, and is byte for byte the tag's.
**Check:** `charge-interposer/fw_harness/refusal_pairs.py --component
vtrux__twai_port` at `225ca570` (charge-interposer tester, switch-checks,
with `5c3fad5c` merged), clean tracked tree, with the pinned shared/tools
(tag 2026.11.17.4) `vtrux_checks.switches`. Its test and can-fail:
`charge-interposer/refusal_pairs_test.py` (21 of 21 pass at `225ca570`; 34
of 34 mutants caught at `53396ed2`, and neither file has changed since).
**Host:** madhouse-debian, ESP-IDF v5.4.2, in `build.slice`. **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/shared_twai_port_r20_pairs_5c3fad5c/`
(`SHA256SUMS` hashes the three files; the folder's `README.md` lists them,
with each build's R1 image hash).

| Check | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| `TWAI_PORT_S3_PROBE`, both rows | PASS | Each row fails on s3probe (the 3 symbols and the 3 strings) and passes on bridge and on truck. | `positive_bridge.txt` (`ae243828...d182fbab`), `positive_truck.txt` (`8a51dd6c...222d0d4d`) |
| `TWAI_PORT_TXABORT_PROBE`, strings row | PASS | Fails on s3probe. Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| `TWAI_PORT_TXABORT_PROBE`, symbols row | PASS | Fails on s3probe. Passes on bridge and on truck. | `positive_bridge.txt`, `positive_truck.txt` |
| The component's scope, whole R20 check | PASS | On bridge and on truck, no failure in the component's scope: no symbol unlisted, none stale, every refusal rule passes. | `positive_bridge.txt`, `positive_truck.txt` |
| Can-fail on real builds | PASS | OFF and ON swapped (s3probe as OFF, the bridge build as the s3probe ON): FAIL 11, exit 1, each on its own check. | `negative_swapped.txt` (`6690ac9a...00a543ef`) |

## T19 on the X2's S3: the kept-driver switch, tag 2026.11.27.6 (charge-interposer tester, 2026-11-27 PST)

**What it is evidence for:** T19's measurement on the ESP32-S3 of the
kept-driver switch (T14, T15, T17). The arms for the restart stop (T12) and
for reset mode on a frame left in the buffer did not run (see the table).
T13's measurements on a bus where no node acknowledges (`txabort`, m1-m3)
are not in this check. They wait for the probe analysis to move into this
component (charge-interposer reviewer, 2026-11-27).
**Code tested:** the component at tag 2026.11.27.6 (`a34d5a73`), in the
s3probe dev build of charge-interposer `1d4221c9`, made at `7ab0151b` on
`charge-interposer/tester/switch-checks` (a merge of `1d4221c9` with no
product change): ELF sha256 `d66b2890...242e37eb`, app sha256
`c175685a...`, ESP-IDF v5.4.2. The runner flashed it (4 writes verified)
and read its `@HELLO` `elf_sha256` off the wire at 23:42:49.
**Check:** `charge-interposer/bench_drivers/bench_t19.py` at `7ab0151b`
(written in `53396ed2`, unchanged since), check `b-s3probe/t19-s3probe` of
`charge-interposer/bench_suite.py:bench`, run by the shared/bench chain
runner (tag 2026.11.20) from a clean tracked tree. The runner's premise
was a passing emulated run on the same product digest
(`emulated_sc_1d4221c9`, digest `c4fb8191...`). Its test and can-fail:
`bench_t19.py`'s self-test (OK) and can-fail (31 of 31 caught). **Rig:**
the X2's CAN1 on the vehicle segment with the Kvaser and the PCAN, nothing
else; "ack" is the Kvaser up at 500k, "noack" is the Kvaser down and the
PCAN closed. **Host:** madhouse-debian, in `bench.slice`, the runner
holding the bench lock. **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_t19_1d4221c9/`,
the runner's record (`record.json`, `f7dcc7e0...76e2e7`; `index.txt`,
`bbc29b70...9d39d0`).

The runner's verdict is FAIL (the driver's exit 3, `RESULT: VOID`).

| Arm | Result | What was tested and observed | Run file (sha256) |
|---|---|---|---|
| `info` (the premise) | PASS | `info` answers build `7ab0151b`, idf v5.4.2 (the version T19 names), no driver installed at boot (`port_core` -1); `regs` answers. | `b-s3probe/t19-s3probe/t19-s3probe.txt` (`32e20a7e...07b37a`) |
| `switch`, T14 | FAIL | Ack rig. `switch to=lom` answers status 200, `report.result` 0, `switch_us` 1. After it, `mode` is "normal", and `regs` reads the LOM bit 0 with the driver installed (`drv.state` 1). `report` is `seq` 0, `to` "normal". T14 wants listen-only reached through the controller's registers, with the driver kept installed. | `t19-s3probe.txt` |
| `switch`, T15 | FAIL | After `switch to=lom`: `rec_written` 0 and `rec_read_back` 0. T15 wants 128 written and read back on the way into listen-only. | `t19-s3probe.txt` |
| `held`, T17 | FAIL | Noack rig. `switch to=lom n=8`: `queued` 8, then `report.held` 0, `head_aborted` false, `hook` empty (`hook_lost` 0), `tx_discarded_switch` +0, `mtx_after` 8, `mode` "normal". T17 wants the 8 frames removed, each given to the project once (ID 0x7FD, tags 0x7100 to 0x7107) and counted once as discarded at the switch. In the 0.5 s after the following `switch to=normal` on the ack rig, the Kvaser saw no 0x7FD frame. | `t19-s3probe.txt` |
| `switchloop`, T14, T15 | VOID: no answer | Ack rig, the PCAN sending 0x5A6 (5727 frames). `switchloop k=20 period_ms=100` gave no answer in 12 s. The resource record over 23:42:50 to 23:43:25 is clean (`bench.slice` CPU pressure 0.2 %, no memory or IO pressure, longest gap 5 s), so this is not starvation. The driver stops at a VOID arm. *Correction (charge-interposer tester, 2026-11-28): the "no answer" is a harness defect, not a board result. The driver's reader took the serial library's part line at its 0.2 s timeout as a line. The app sends this answer in pieces (its start before the work, the rest after), so neither piece parsed. Fixed in `bench_t19.py` at charge-interposer `b4dbf413`. The arm has no result on this image.* | `t19-s3probe.txt`, `b-s3probe/t19-s3probe/check.log` (`5c0a70ba...f44129`) |
| `resetprobe`, 6 arms (measured) | NOT RUN | The driver stopped after `switchloop`. No RELEASED WITHOUT AN INTERRUPT line. | |
| `restart`, 6 arms, T12 | NOT RUN | The driver stopped after `switchloop`. | |

## T19 on the X2's S3: the kept-driver switch, tag 2026.11.28 (charge-interposer tester, 2026-11-28 PST)

**What it is evidence for:** T19's measurement on the ESP32-S3 of the
kept-driver switch (T14, T15, T17), the whole check run again on the fixed
s3probe (charge-interposer reviewer, 2026-11-28: re-run whole, no split).
The arms for reset mode on a frame left in the buffer and for the restart
stop (T12) did not run (see the table). T13's measurements on a bus where
no node acknowledges (`txabort`, m1-m3) are not in this check.
**Code tested:** the component at tag 2026.11.28 (`e9f123a4`), in the
s3probe dev build of charge-interposer `78e019b8` (charge-interposer/main,
the re-pin to that tag), made at `78e019b8`: ELF sha256
`bf0894e8...5a6e8476`, app sha256 `fa17fa51...2fd6ced5`,
ESP-IDF v5.4.2. The runner flashed it (4 writes verified) and read its
`@HELLO` `elf_sha256` off the wire.
**Check:** `charge-interposer/bench_drivers/bench_t19.py` at `78e019b8`
(last changed in `b4dbf413`), check `b-s3probe/t19-s3probe` of
`charge-interposer/bench_suite.py:bench`, run by the shared/bench chain
runner (tag 2026.11.20) from a clean tracked tree. The runner's premise
was a passing emulated run on the same product digest
(`emulated_sc_78e019b8`, digest `0b7595d6...`). Its test and can-fail:
`bench_t19.py`'s self-test (OK) and can-fail (33 of 33 caught, at
`b4dbf413`). **Rig:** as in the entry for tag 2026.11.27.6. **Host:**
madhouse-debian, in `bench.slice`, the runner holding the bench lock.
**Resource record:** clean over 05:11:50 to 05:12:40 (`bench.slice` CPU
pressure 0.2 %, no memory or IO pressure, no major faults, longest gap
5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_t19_78e019b8/`,
the runner's record (`record.json`, `4b1082f7...74977de3`; `index.txt`,
`f9ced076...5e9514eb`).

The runner's verdict is FAIL (the driver's exit 3, `RESULT: VOID`).

| Arm | Result | What was tested and observed | Run file (sha256) |
|---|---|---|---|
| `info` (the premise) | PASS | `info` answers build `78e019b8`, idf v5.4.2, no driver installed at boot (`port_core` -1); `regs` answers. | `b-s3probe/t19-s3probe/t19-s3probe.txt` (`2f5454ae...4dac35bd`) |
| `switch`, T14 | PASS | Ack rig. `switch to=lom` answers status 200, `report.result` 0, `switch_us` 85, `mode` "listen_only". `regs` then reads the LOM bit 1 with the driver installed (`drv.state` 1). `switch to=normal` answers `mode` "normal". | `t19-s3probe.txt` |
| `switch`, T15 | PASS | Into listen-only: `rec_written` 128, `rec_read_back` 128, and `regs` reads REC 128. Out: `rec_written` 0, `rec_read_back` 0. | `t19-s3probe.txt` |
| `held`, T17 | FAIL | Noack rig. `switch to=lom n=8`: `queued` 8, `report.held` 8, `hook` 8 entries, each once (ID 0x7FD, tags 0x7100 to 0x7107; `hook_lost` 0), `tx_discarded_switch` 8, `tx_failed` 0, `mode` "listen_only". But `status_at_reset` 32 (TS), `buf_at_reset` 1, `head_aborted` false, `abort_wait_us` 1004, `abort_timed_out` true, `driver_tx_stuck` true (the buffer read empty while the driver still counted a frame), and `mtx_after` 1. After the following `switch to=normal` on the ack rig, 4.2 s later, `mtx_after` is still 1. T17 wants the frame in transmission and the frames behind it removed, so the driver holds no frame after the switch. | `t19-s3probe.txt` |
| `switchloop`, T14, T15 | FAIL | Ack rig, the PCAN sending 0x5A6 (1065 frames). The arm ran after `held`, with `mtx_after` 1 left. 20 switches, each `result` 0. Each switch to listen-only: `held` 1, `rec_read_back` 128, `status_at_reset` 4, `head_aborted` 0, `driver_tx_stuck` 1, `switch_us` 1029 to 1060. Each switch to normal: `rec_read_back` 0, `driver_tx_stuck` 0, `switch_us` 12 or 13. 1030 frames received, every window non-empty, `rx_lost` 0, `bus_errors` 0. `tx_discarded_switch` 10 over the run, with no frame sent by the loop. | `t19-s3probe.txt` |
| `resetprobe-ts0-a1` | VOID | Noack rig. `resetprobe at=ts0 att=1` answers status 400, "the buffer or the driver holds a frame". The driver stops at a VOID arm. | `t19-s3probe.txt`, `b-s3probe/t19-s3probe/check.log` (`231f1849...7f7e9f59`) |
| `resetprobe`, the other 5 arms | NOT RUN | The driver stopped after `resetprobe-ts0-a1`. No RELEASED WITHOUT AN INTERRUPT line. | |
| `restart`, 6 arms, T12 | NOT RUN | The driver stopped after `resetprobe-ts0-a1`. | |

## T19 on the X2's S3: T13's measurements, `txabort` and m1-m3, tag 2026.11.28.3 (charge-interposer tester, 2026-11-28 PST)

**What it is evidence for:** T19's run of T13's measurements on the
ESP32-S3: the older `txabort` phases on a bus where nodes acknowledge, and
m1-m3 on a bus where no node acknowledges (the charge-interposer reviewer's
order, 2026-11-28: the S3 `txabort` and m1-m3 runs on the re-pin commit).
The older phases are measured, with no verdict. m1-m3 are judged by the
pinned `probe_analysis/unacked_judge.py`: the positive control, the echo of
each call, the stop rule, and a FAIL for each call with no answer.
**Code tested:** the component at tag 2026.11.28.3 (`ae616f84`), in the
s3probe dev build of charge-interposer `913cf44e` (the re-pin to that tag),
made at `913cf44e`: ELF sha256 `53733f5a...70fa782f`, app sha256
`3b032e4d...f010c172`, ESP-IDF v5.4.2. The runner flashed it and read its
`@HELLO` `elf_sha256` off the wire. Every answer names git `913cf44e`.
**Check:** `charge-interposer/bench_drivers/bench_t19_probe.py` at
`35b59913` (charge-interposer/tester/switch-checks; last changed in
`35b59913`), check `b-s3probe/t19-probe` of
`charge-interposer/bench_suite.py:bench`, run by the shared/bench chain
runner (tag 2026.11.20) from a clean tracked tree. It loads
`probe_analysis/` from the pinned tag 2026.11.28.3. The calls and their
arguments are gen-inhibit's (`wican_txabort_bench.py` and
`unacked_bench.py` at gen-inhibit/main `74555175`; plan `full`, seed
20261127). The runner's premise was a passing emulated run on the same
product digest (`emulated_sc_913cf44e`, digest `9f690950...`: PASS 84,
KNOWN-FAIL 2, NOT-RUN 3). Its test and can-fail: the self-test (45 checks,
OK) and the can-fail (31 of 31 caught). The gen-inhibit tester reviewed
its handling of the reviewer's findings F1-F4 and the label guard at
`97437f10` and agreed on every point. **Rigs:** the vehicle segment (CAN1)
with the X2's TWAI port, the Kvaser, the PCAN and canmain. Ack (the older
phases): the Kvaser's link up at 500k (the witness), the PCAN in normal
mode (the flood's sender). Noack (m1-m3): the Kvaser's link down, the PCAN
PASSIVE (the witness); the hold's acknowledging node is canmain, held in
libusb mode for the arm and opened inside each call with a hold.
**Host:** madhouse-debian, in `bench.slice`, the runner holding the bench
lock. **Resource record:** clean over the check, 10:46:41 to 10:56:31
(`bench.slice` CPU pressure 0.3 %, at most 2.2 %; no memory or IO
pressure; no major faults; longest gap 5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_probe_35b59913/`,
the runner's record (`record.json`, `80555b6c...24cfabcf`; `index.txt`,
`478e06e7...8a0dd0d7`), and in `b-s3probe/t19-probe/`: `t19-probe.txt`
(`5333c6be...0e40ce8756`), `t19-probe.json` (`45b907b5...0e8f59c1`, every
answer and witness row) and `check.log` (`cfc8a2a3...fe49af14`).

The runner's verdict is FAIL (the driver's exit 1). The older phases'
outcomes are `txabort_analysis.summarise()`'s classes.

| Arm | Result | What was tested and observed |
|---|---|---|
| `quiet` | MEASURED | Ack rig, nothing sent, 3 s: 0 frames, 0 error frames on the Kvaser. |
| `control` | MEASURED | `phase=control reps=5 settle=20`: 5 trials, all "abort on empty buffer". |
| `noabort` | MEASURED | `phase=noabort reps=10 settle=20`: 10 trials, all "completed (no abort)". |
| `idle` | MEASURED | `phase=abort gate=off reps=3 d0=0 d1=400 step=20 settle=5`: 63 trials; 37 "transmitting, abort was a no-op, completed", 26 "buffer already free, frame had gone". |
| `held` | MEASURED | `gate=rs reps=20 d0=15 d1=15 settle=10`, the flood (0x300-0x302, 3977 frames/s witnessed): 20 trials, all "awaiting, aborted, not on the wire"; the buffer cleanup freed the buffer on 20 of 20. |
| `contend` | MEASURED | `gate=off reps=6 d0=0 d1=60 step=5 settle=5`, the flood: 78 trials; 69 "awaiting, aborted, not on the wire", 6 "ABORT HAD NO EFFECT: still in the buffer, no completion, not on the wire", 3 "in arbitration, lost, then aborted out; reported as success"; the cleanup freed the buffer on 78 of 78. |
| `retry` | MEASURED | `contend`'s arguments with `retry=1`, the flood: 78 trials; 66 "awaiting, aborted, not on the wire", 12 "in arbitration, lost, then aborted out; reported as success"; the cleanup ran on 78 rows (6 on entry), freed the buffer on 72 and FAILED on 6, where `msgs_to_tx` was still 1 after 5 ms. |
| `unacked`, positive control | PASS | 6 control calls (m1 with a 2 s hold): 3 judged, and each held frame went out while the node acknowledged; 3 void. |
| `unacked`, holds | as expected where judged | M2: 14 held frames went out and 36 freed frames did not. M3 at 20, 100 and 200 us: 2, 4 and 3 held frames went out and 10, 16 and 13 freed frames did not. No judged trial was not as expected, and no trial differed from the device's report. 123 of the 226 holds are void: the node was still up 1.5 to 150 ms after the hold ended, or (on the host's clock) up to 0.131 s after the hold's earliest end. canmain's open returned 1.28 to 1.61 s after its call (median 1.47 s); `unacked_judge` allows 1.2 s (`NODE_OPEN_S`). |
| `unacked`, m1 | MEASURED | 12 trials (6 with interrupts off, 6 on): 96 resends with TS held while error-active, in each set; error-passive idles 15.4 to 16.6 us. |
| `unacked`, M2 and M3 frees | MEASURED | M2: error-active 2 aborts, both freed, 260.5 to 261.3 us after the abort; error-passive 69, all freed, 2.6 to 5.5 us. M3, error-passive, freed after 238.0 to 239.4 us (20 us delay), 158.2 to 159.6 us (100), 57.6 to 58.8 us (200); every abort freed the buffer. 28 M2 and 24 M3 trials had no abort (`wait_timeout`). |
| `unacked`, calls | FAIL | 238 calls; 2 had no answer within 15 s: `M2a29` (call 17, `phase=m2 wait_att=11 hold_ms=2000`) and `M3p20_17` (call 35, `phase=m3 wait_att=19 delay_us=20 hold_ms=2000`). The board did not restart: no `@HELLO` came, and the next answers' `uptime_us` runs on with the host's clock. The resource record is clean over 10:48:30 to 10:50:10. The driver keeps no raw serial log, so the record does not show whether the board did not answer or the answer was lost on the serial link. `M3p20_17` also had no answer in run `bench_probe_eee1d24c_5`, as call 35 of the same plan. Every other call's echo matched; `stack_free_min` 4184 on every answered call. |

Earlier runs on the same build are not evidence: `bench_probe_eee1d24c`
and `_2` to `_4` were NOT-RUN or VOID because the PCAN did not open (the
host's pcan driver could not allocate its receive queue, `page allocation
failure: order:7`), and in `bench_probe_eee1d24c_5` the hold's node was
the Kvaser's link through canctl, which came up 1.2 to 2.6 s after each
call, so every hold was void (fixed in `35b59913`).

## T19 on the X2's S3: T13's measurements, `txabort` and m1-m3, re-run on the s3probe app with a zero-length packet, tag 2026.11.28.3 (charge-interposer tester, 2026-11-28 PST)

**What it is evidence for:** the same check as the entry above, run again
on the s3probe app of charge-interposer `deaf269f`, which ends each answer
with a zero-length USB packet (the charge-interposer reviewer's order,
2026-11-28: re-run `b-s3probe/t19-probe` on `deaf269f`, and read the raw
serial log for an answer that arrives late, at the start of the next
call's output, and for the length of any missing answer). The older phases
are measured, with no verdict. m1-m3 are judged by the pinned
`probe_analysis/unacked_judge.py`, as above. **Code tested:** the
component at tag 2026.11.28.3 (`ae616f84`, the tag `deaf269f` pins), in
the s3probe dev build of charge-interposer `deaf269f`, made at `deaf269f`:
ELF sha256 `f1d003e4...ff2422b5`, app sha256 `cc1b0d0b...b1916b56`,
ESP-IDF v5.4.2. The runner flashed it and read its `@HELLO` `elf_sha256`
off the wire. Every answer names git `deaf269f`. **Check:**
`charge-interposer/bench_drivers/bench_t19_probe.py` at `deaf269f`
(charge-interposer/main; last changed in `0378cd21`, which adds the raw
serial log), check `b-s3probe/t19-probe` of
`charge-interposer/bench_suite.py:bench`, run by the shared/bench chain
runner (tag 2026.11.20) from a clean tracked tree. It loads
`probe_analysis/` from the pinned tag 2026.11.28.3. The calls and their
arguments are the same as above (plan `full`, seed 20261127). The runner's
premise was a passing emulated run on the same product digest
(`emulated_sc_deaf269f`, digest `6dd4983d...`: PASS 84, KNOWN-FAIL 2,
NOT-RUN 3). Its test and can-fail: the self-test (54 checks, OK) and the
can-fail (41 of 41 caught). **Rigs:** as above. **Host:**
madhouse-debian, in `bench.slice`, the runner holding the bench lock.
**Resource record:** clean over the check, 16:13:50 to 16:22:45
(`bench.slice` CPU pressure 0.2 %, at most 0.3 %; no memory or IO
pressure; no major faults; longest gap 5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_probe_deaf269f/`,
the runner's record (`record.json`, `89666898...5e92fdbb`; `index.txt`,
`c6007c32...44e451b0`), and in `b-s3probe/t19-probe/`: `t19-probe.txt`
(`bc0f8021...661d19f6`), `t19-probe.json` (`ae0b36f4...fca45e1c`, every
answer and witness row), `t19-probe.serial.txt` (`2b1a1ec9...81474eee`,
the raw serial log: rx 772131 bytes, tx 26459 bytes) and `check.log`
(`e95d0f77...3008f827`).

The runner's verdict is PASS (the driver's exit 0). The older phases'
outcomes are `txabort_analysis.summarise()`'s classes.

| Arm | Result | What was tested and observed |
|---|---|---|
| `quiet` | MEASURED | Ack rig, nothing sent, 3 s: 0 frames, 0 error frames on the Kvaser. |
| `control` | MEASURED | `phase=control reps=5 settle=20`: 5 trials, all "abort on empty buffer". |
| `noabort` | MEASURED | `phase=noabort reps=10 settle=20`: 10 trials, all "completed (no abort)". |
| `idle` | MEASURED | `phase=abort gate=off reps=3 d0=0 d1=400 step=20 settle=5`: 63 trials; 37 "transmitting, abort was a no-op, completed", 26 "buffer already free, frame had gone". |
| `held` | MEASURED | `gate=rs reps=20 d0=15 d1=15 settle=10`, the flood (0x300-0x302, 3977 frames/s witnessed): 20 trials, all "awaiting, aborted, not on the wire"; the buffer cleanup freed the buffer on 20 of 20. |
| `contend` | MEASURED | `gate=off reps=6 d0=0 d1=60 step=5 settle=5`, the flood: 78 trials; 69 "awaiting, aborted, not on the wire", 8 "ABORT HAD NO EFFECT: still in the buffer, no completion, not on the wire", 1 "in arbitration, lost, then aborted out; reported as success"; the cleanup ran on 78 rows (1 on entry), freed the buffer on 77 and FAILED on 1, where `msgs_to_tx` was still 1 after 5 ms. |
| `retry` | MEASURED | `contend`'s arguments with `retry=1`, the flood: 78 trials; 65 "awaiting, aborted, not on the wire", 13 "in arbitration, lost, then aborted out; reported as success"; the cleanup ran on 78 rows (7 on entry), freed the buffer on 71 and FAILED on 7, where `msgs_to_tx` was still 1 after 5 ms. |
| `unacked`, positive control | PASS | 6 control calls (m1 with a 2 s hold): 3 judged, and each held frame went out while the node acknowledged; 3 void. |
| `unacked`, holds | as expected where judged | M2: 15 held frames went out and 29 freed frames did not. M3 at 20, 100 and 200 us: 3, 3 and 3 held frames went out and 12, 25 and 21 freed frames did not. No judged trial was not as expected, and no trial differed from the device's report. 112 of the 226 holds are void: the node was still up 11.0 to 121.0 ms after the hold ended, or (on the host's clock) up to 0.129 s after the hold's earliest end. canmain's open returned 1.33 to 1.58 s after its call (median 1.46 s); `unacked_judge` allows 1.2 s (`NODE_OPEN_S`). |
| `unacked`, m1 | MEASURED | 12 trials (6 with interrupts off, 6 on): 94 resends with TS held while error-active with interrupts off, 96 with them on; error-passive idles 15.4 to 16.6 us. |
| `unacked`, M2 and M3 frees | MEASURED | M2: no error-active abort; error-passive 70, all freed, 3.7 to 5.7 us after the abort. M3, error-active, 3 at each delay, all freed, after 230.9 to 231.9 us (20 us delay), 150.8 to 153.5 us (100), 51.8 to 52.5 us (200). M3, error-passive, 29 at each delay, all freed, after 238.0 to 239.5 us (20), 158.2 to 159.9 us (100), 57.9 to 60.0 us (200). Every abort freed the buffer. 30 M2 and 24 M3 trials had no abort (`wait_timeout`). |
| `unacked`, calls | PASS | 238 calls, each answered within 15 s, with its echo matched; `stack_free_min` 4184 on every call. `M2a29` (call 17) and `M3p20_17` (call 35), which had no answer in run `bench_probe_35b59913`, were answered. |

**The raw serial log** (read by hand from `t19-probe.serial.txt`; a
reading of the run file, not a committed check). The log holds 245
commands: `HELLO?`, the 6 older phases' commands and the 238 m1-m3 calls.
Each command's output is the rx bytes up to the next command.
- No answer arrived late: each of the 244 JSON answers is the first line
  of its own command's output, and its `cmd` echo names that command. No
  output holds a line from an earlier call or a partial line. No rx byte
  came before the first command.
- No answer is missing, so no missing length was measured. The answer
  lines are 1868 to 44046 bytes long (newline included). One of them is a
  multiple of 64 bytes: `M2p09` (call 10), 2816 bytes (44 x 64). Its last
  byte came 2.037 s after its command, and the next command went 0.051 s
  later, the same as the calls round it.
- In this run, `M2a29`'s answer is 2494 bytes and `M3p20_17`'s is 2823
  bytes, neither a multiple of 64. The lengths of their answers in run
  `bench_probe_35b59913` are not known: that run had no serial log, and an
  answer's length changes from run to run.

## T19 on the X2's S3: T13's measurements, `txabort` and m1-m3, with the WiCAN off, tag 2026.11.28.3 (charge-interposer tester, 2026-11-29 PST)

**What it is evidence for:** the same check as the entry above, on the
same build, run as the gate hand run of the charge-interposer bench's
`wican_mode` off (the WiCAN in no group, its USB unplugged; the
charge-interposer reviewer's job, 2026-11-29). **Code tested:** the same
s3probe build as above, which passed on 2026-11-28: charge-interposer
`deaf269f`, ELF sha256 `f1d003e4...ff2422b5`, read off the wire in its
`@HELLO`. **Check:** `bench_t19_probe.py` as above (last changed in
`0378cd21`), check `b-s3probe/t19-probe`, run by the shared/bench chain
runner (tag 2026.11.20) from charge-interposer `ef134d45`, a clean tracked
tree; premise `emulated_sc_deaf269f` as above. **Host:** madhouse-debian,
in `bench.slice`, the runner holding the bench lock, 2026-11-29 21:21 to
21:32. **Resource record:** clean over the check, 21:22:00 to 21:31:45
(`bench.slice` CPU pressure 0.1 %, at most 0.3 %; no memory or IO
pressure; no major faults in `bench.slice`; longest gap 5 s). **Run
files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_wicanoff_ef134d45/`:
`record.json` (`397b48f5...63b27d06`), `index.txt`
(`b84f6b04...c3a604af`), and in `b-s3probe/t19-probe/`: `t19-probe.txt`
(`3eed51bf...6f32f153`), `t19-probe.json` (`af712abf...cb5ea96d`),
`t19-probe.serial.txt` (`be43ea21...51ba5595`) and `check.log`
(`6741d5bb...cfc6fa12`).

**Result: FAIL on the positive control.** The 6 control holds were all
void, so no control trial was judged, and the judge fails a positive
control with 0 trials. In each, the node was still up 36.6 to 63.3 ms
after the hold ended. Over the run, 177 of the 226 holds were void (161 on
the witness's clock, the node up 0.6 to 79.4 ms after the hold ended; 16
on the host's clock, up 0.017 to 0.074 s after the hold's earliest end),
against 112 on the same build on 2026-11-28. The 49 judged holds were all
as expected. All 238 calls were answered with their echo matched. canmain's
open returned 1.33 to 1.54 s after its call (median 1.49 s); on
2026-11-28 it was 1.34 to 1.58 s (median 1.46 s). The older phases ran and
are measured only.

This is a harness defect, not a result for the build (the
charge-interposer reviewer, 2026-11-29): a check whose positive control
can be all void depends on chance. The node was opened inside each hold,
and the open took most of the hold. The harness fix and the re-run on it
are in the next entry.

## T19 on the X2's S3: T13's measurements, `txabort` and m1-m3, with the WiCAN off, on the hold-node fix, tag 2026.11.28.3 (charge-interposer tester, 2026-11-29 PST)

**What it is evidence for:** the same check and build as the entry above,
re-run on the harness fix for its voids (the charge-interposer reviewer's
order, 2026-11-29). **The fix:** charge-interposer `ea96a2ce`
(`bench_t19_probe.py`). canmain, the hold's acknowledging node, is opened
once for the m1-m3 arm and put in gs_usb's RESET mode (silent). In each
hold it goes to START (it acknowledges) and back to RESET, one USB control
transfer each. Before, it was opened inside each hold, and each open took
1.28 to 1.61 s; the gs_usb library's `start()` in that open resets the USB
device first. The fix's own test: the self-test (OK) and the can-fail (53
of 53 caught, 12 of them new). **Code tested:** the same s3probe build:
charge-interposer `deaf269f`, ELF sha256 `f1d003e4...ff2422b5`, flashed by
the runner and read off the wire in its `@HELLO`. **Check:** check
`b-s3probe/t19-probe`, run by the shared/bench chain runner (tag
2026.11.20) from charge-interposer `ea96a2ce`, a clean tracked tree,
`wican_mode` off (default); premise `emulated_sc_deaf269f` on product
digest `6dd4983d...`, as above. The calls are the same (plan `full`, seed
20261127). **Host:** madhouse-debian, in `bench.slice`, the runner holding
the bench lock, 2026-11-29 21:45:47 to 21:56:57. **Resource record:**
clean over the check, 21:46:49 to 21:55:40 (`bench.slice` CPU pressure
0.0 %, at most 0.3 %; no memory or IO pressure; no major faults in
`bench.slice`; longest gap 5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_probe_ea96a2ce/`:
`record.json` (`46386229...0c2cfb1d`), `index.txt`
(`959b76dd...e511d490`), and in `b-s3probe/t19-probe/`: `t19-probe.txt`
(`6a7b3dcf...4877262d`), `t19-probe.json` (`31444a69...178d86bb`),
`t19-probe.serial.txt` (`a8beffbb...880b4862`) and `check.log`
(`fdb7ff74...b090a206`).

The runner's verdict is PASS (the driver's exit 0).

| Arm | Result | What was tested and observed |
|---|---|---|
| older phases | MEASURED | `quiet`, `control`, `noabort`, `idle`, `held`, `contend` and `retry` ran with the arguments above. `held`: the cleanup freed the buffer on 20 of 20. `contend`: the cleanup FAILED on 4 of 78 rows (`msgs_to_tx` still 1 after 5 ms). `retry`: it FAILED on 7 of 78. The figures are in `t19-probe.txt`. |
| `unacked`, the node | as designed | canmain in libusb mode for the arm, opened once and put in RESET; back on gs_usb with netdev `canmain` at the end. In each of the 226 holds, the START returned 0.26 to 1.98 ms after its call (median 0.44 ms). The RESET returned 0.4 to 2.9 ms after it was due. The node closed 1.600 to 1.603 s after each call's send. |
| `unacked`, positive control | PASS | 6 control calls (m1 with a 2 s hold): all 6 judged, and each held frame went out while the node acknowledged. None void. |
| `unacked`, holds | as expected | All 226 holds judged; none void, against 112 to 177 in the runs before the fix. M2: 30 held frames went out and 70 freed frames did not. M3 at 20, 100 and 200 us: 8 held frames went out at each delay, and 32 freed frames did not at each. No trial was not as expected, and no trial differed from the device's report. The node received the trial frame in exactly the 60 holds whose frame had to go out, and in none of the 166 whose frame was freed. |
| `unacked`, calls | PASS | 238 calls, each answered within 15 s, with its echo matched; `stack_free_min` 4184 on every call. |

## T19 on the X2's S3: the kept-driver switch and the restart stop, tag 2026.11.29.4 (charge-interposer tester, 2026-11-30 PST)

**What it is evidence for:** T19's measurement on the ESP32-S3 of the
kept-driver switch (T14, T15, T17) with T14's fallback, and of the restart
stop (T12), the whole check, on the T14/T17 fix (the charge-interposer
reviewer's order, 2026-11-29: the switchloop arms as agreed, every
resetprobe arm, the T12 restart arms). Each held, switchloop-noack and
switchloop-flood result gives `switch_fallbacks`, the measure of how often
the fallback runs. T13's measurements (`txabort`, m1-m3) are not in this
check.
**Code tested:** the component at tag 2026.11.29.4 (`abb9820e`), in the
s3probe dev build of charge-interposer `5c3fad5c` (charge-interposer/main,
every shared component pinned to that tag), made at `5c3fad5c`: ELF sha256
`2053ed63...1f99441e`, app sha256 `13042d50...`, ESP-IDF v5.4.2. The board
already ran it (`start-identify` read its `@HELLO` `elf_sha256` off the
wire).
**Check:** `charge-interposer/bench_drivers/bench_t19.py` at `f5e2b589`
(charge-interposer tester, switch-checks), check `b-s3probe/t19-s3probe` of
`charge-interposer/bench_suite.py:bench`, run by the shared/bench chain
runner (tag 2026.11.20) from a clean tracked tree. The runner's premise was
a passing whole emulated run on the same product digest
(`emulated_sc_c5bd1300`, PASS 84, KNOWN-FAIL 2, NOT-RUN 3, digest
`38ba7c30...`). Its test and can-fail: `bench_t19.py`'s self-test (OK) and
can-fail (55 of 55 caught), at `f5e2b589`. `f5e2b589` opens the X2's port
again after a restart: the first run, `bench_t19_c5bd1300` (08:06), stopped
at `restart-idle` on the failed read, since the S3's USB-Serial-JTAG port
leaves the bus when the chip resets; its arms before that gave the same
results as this run. **Rig:** as in the entry for tag 2026.11.27.6. The
WiCAN was unpowered (supply off, the gen-inhibit tester's release at
10:22:03) and not on USB. **Host:** madhouse-debian, in `bench.slice`, the
runner holding the bench lock. **Resource record:** clean over 10:23:30 to
10:25:20 (`bench.slice` CPU pressure 0.2 % at most, no memory or IO
pressure, no major faults, longest gap 5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_t19_f5e2b589/`,
the runner's record (`record.json`, `2d84d9b4...57157b53`; `index.txt`,
`77425479...3fdf65c3`).

The runner's verdict is FAIL (the driver's exit 1). Status bits as the
app's README gives them: TBS 0x04, TCS 0x08, RS 0x10, TS 0x20, ES 0x40,
BS 0x80. In `ESP-IDF` v5.4.2, `reset_reason` 3 is `ESP_RST_SW`, 4
`ESP_RST_PANIC` and 7 `ESP_RST_WDT` (another watchdog).

*(Correction, charge-interposer tester, 2026-11-30: the five restart arms'
FAIL on `reset_reason` 7 is not a T12 clause, which names no reset reason.
The charge-interposer reviewer ruled it a FAIL (2026-11-30): an
`esp_restart()` that ends in `ESP_RST_WDT` means the restart hung after the
stop until a watchdog fired. Its cause is under investigation. The
restart-flood error frames are placed in time in the entry "the restart
stop's error frames and the hang, tag 2026.11.29.4" below.)*

| Arm | Result | What was tested and observed | Run file (sha256) |
|---|---|---|---|
| `info` (the premise) | PASS | Build `5c3fad5c`, idf v5.4.2, no driver installed at boot, `regs` answers. | `b-s3probe/t19-s3probe/t19-s3probe.txt` (`7e3da87d...0617eff8`) |
| `switch`, T14, T15 | PASS | Ack rig. To listen-only: `result` 0, `switch_us` 88, `rec_written` and `rec_read_back` 128, `regs` LOM 1, REC 128, driver installed. To normal: `switch_us` 17, `rec_read_back` 0. `switch_fallbacks` 0. | `t19-s3probe.txt` |
| `held`, T17, T14 fallback | PASS | Noack rig. `switch to=lom n=8`: `held` 8, `status_at_reset` 0x2C, `head_aborted` true, `head_sent` false, `abort_wait_us` 201, `abort_timed_out` false, `driver_tx_stuck` false, `tec_read_back` 8. `hook` 8 entries, each once, `tx_discarded_switch` 8, `tx_failed` 0, `mtx_after` 0. The wait did not run out: `reinstalled` false, `switch_fallbacks` grew by 0. After the switch back on the ack rig, the Kvaser saw none of the 8 frames. | `t19-s3probe.txt` |
| `switchloop-ack`, n = 0 | PASS | Ack rig, the PCAN sending 0x5A6 (1088 frames). 20 switches, each `result` 0, rec right each time. 1052 frames received, every window non-empty, every loss counter 0, `bus_errors` 0, nothing held or discarded. `switch_fallbacks` 0. | `t19-s3probe.txt` |
| `switchloop-noack`, n = 4 | FAIL | Noack rig. 40 switches, each `result` 0, rec right each time, `driver_tx_stuck` 0, `reinstalled` 0, `switch_fallbacks` 0, loss counters 0, `queued` 4 before each switch to listen-only, `queue_refused` 0. The first switch to listen-only: `held` 4, `head_aborted` 1, `head_sent` 0. The other 19: `held` 3, `head_aborted` 0, **`head_sent` 1**. `status_at_reset` 0x2C, then 0x6C from the 11th, then 0x4C from the 15th. `tx_discarded_switch` 61, the sum of `held`: each held frame counted once. The board received 4 frames in the window before the first switch and none after; `bus_errors` 1. T17 at the agreed arm: no node acknowledges, so no frame can complete, `head_sent` must be false and all 4 held. `bench_t19_c5bd1300` gave the same (19 of 20). | `t19-s3probe.txt` |
| `switchloop-flood`, n = 4 | PASS | Ack rig, the PCAN sending 0x100 back to back (19389 frames). 40 switches, each `result` 0, rec right each time. Each switch to listen-only: `held` 4, `head_aborted` 1, `head_sent` 0, `status_at_reset` 0x5C. `tx_discarded_switch` 80, the sum of `held`. 17122 frames received. MEASURED: `rx_lost_queue_full` 0, `rx_lost` 0, `switch_fallbacks` 0. | `t19-s3probe.txt` |
| `resetprobe-ts0-a1` | MEASURED | Noack rig, so the only frame on the wire is the board's own, resent. Entered at attempt 1, 263 us. `st_before` 0x40, `st_after_enter` 0x44, `st_reset` 0x44 (RS 0, TS 0), `mtx_reset` 1. After the 1 ms wait: `st_wait` 0x44, `mtx_wait` 1, no transmit alert. Second frame: `twai_transmit()` 0, not out within 10 ms. RELEASED WITHOUT AN INTERRUPT. | `t19-s3probe.txt` |
| `resetprobe-ts0-a3` | MEASURED | As ts0-a1, entered at attempt 3, 4714 us; the same status readings. RELEASED WITHOUT AN INTERRUPT. | `t19-s3probe.txt` |
| `resetprobe-ts1-d20` | MEASURED | Entered 20 us after attempt 1's TS rise, 26 us. `st_before` 0x20 (TS), `st_after_enter` 0x14 (RS 1, TS 0), `st_reset` 0x14, `mtx_reset` 1. `st_wait` 0x04, `mtx_wait` 1, no transmit alert. Second frame not out within 10 ms. RELEASED WITHOUT AN INTERRUPT. | `t19-s3probe.txt` |
| `resetprobe-ts1-d100` | MEASURED | As ts1-d20 at 100 us (104 us); the same status readings. RELEASED WITHOUT AN INTERRUPT. | `t19-s3probe.txt` |
| `resetprobe-lom` | MEASURED | Left in listen-only. Entered at attempt 2, 4164 us; status readings as ts0-a1. RELEASED WITHOUT AN INTERRUPT. | `t19-s3probe.txt` |
| `resetprobe-lom-abort` | MEASURED | As resetprobe-lom, with an abort: `ab_st_before` 0x44, `ab_st_after` 0x4C (TCS set), `st_wait` 0x4C, `mtx_wait` 1, no transmit alert. RELEASED WITHOUT AN INTERRUPT. | `t19-s3probe.txt` |
| `restart-idle`, T12 | FAIL | Ack rig. The port left the bus and was back after 0.402 s; `HELLO?` answered. `g4`: entries 1 to 2, `did_twai` 1, `in_reset` 0, `st_entry` 0x0C, `wait_us` 0, `timed_out` 0, `aborts` 0; stall record valid, core 1, other 0, `stall_called` 1, `entered_reset` 1. No error frame on the Kvaser. **`reset_reason` 7, not 3.** | `t19-s3probe.txt` |
| `restart-queued`, T12 | FAIL | Noack rig, n = 4. `g4`: `st_entry` 0x20, `tec` 48, `wait_us` 68, `timed_out` 0, `aborts` 0; stall record as restart-idle. **`reset_reason` 7, not 3.** | `t19-s3probe.txt` |
| `restart-noack`, T12 | FAIL | Noack rig. `g4`: `st_entry` 0x20, `tec` 48, `st_reset` 0x4C, `wait_us` 724, `timed_out` 0, `aborts` 1; stall record as restart-idle. **`reset_reason` 7, not 3.** | `t19-s3probe.txt` |
| `restart-core`, T12 | FAIL | Ack rig, the other core sending 0x7FB every 1000 us. `g4`: `st_entry` 0x0C, `wait_us` 0, `timed_out` 0; stall record as restart-idle. No error frame and no 0x7FB after the boot line. **`reset_reason` 7, not 3.** | `t19-s3probe.txt` |
| `restart-flood`, T12 | FAIL | Ack rig, the PCAN flooding 0x100. `g4`: `st_entry` 0x2C, `st_reset` 0x6C, `wait_us` 1000, `timed_out` 1, `aborts` 0; stall record as restart-idle. **`reset_reason` 7, not 3**, and **the Kvaser saw 129 error frames** from the command to the boot line. | `t19-s3probe.txt` |
| `panic-noack`, T12 | PASS | Noack rig, `abort()`. `reset_reason` 4. `g4`: entries 6 to 7, `st_entry` 0x60, `tec` 128, `st_reset` 0x4C, `wait_us` 6, `timed_out` 0, `aborts` 1; stall record valid, `stalled_at_entry` 1, `entered_reset` 1. | `t19-s3probe.txt`, `b-s3probe/t19-s3probe/check.log` (`d1194c3b...3ce90232`) |

## T19 on the X2's S3: the restart stop's error frames and the hang, tag 2026.11.29.4 (charge-interposer tester, 2026-11-30 PST)

**What it is evidence for:** T19's measurement on the ESP32-S3 of the
restart stop (T12): when the restart-flood arm's error frames fall, and the
time from the restart to the chip's reset, in every ack-load arm (the
charge-interposer reviewer's Q2 answer, 2026-11-30, on run
`bench_t19_f5e2b589`'s 129 error frames). The other arms were run again
with them and gave the same results as in the entry above.
**Code tested:** as in the entry above: the component at tag 2026.11.29.4
(`abb9820e`), in the s3probe dev build of charge-interposer `5c3fad5c`, ELF
sha256 `2053ed63...1f99441e`. Each run's start identify flashed it and read
its `@HELLO` `elf_sha256` off the wire.
**Check:** `charge-interposer/bench_drivers/bench_t19.py`, check
`b-s3probe/t19-s3probe`, run by the shared/bench chain runner (tag
2026.11.20) from a clean tracked tree, twice:
- at `14a1a231`, which keeps each error frame's kernel receive time and
  prints, on each ack-load restart arm, a MEASURED line placing them in
  windows from the restart answer: before the answer; the stop (the answer
  to +5 ms: T12's wait of up to 1 ms and reset entry, with the USB delay);
  after the stop, before the X2's USB port left the bus (the chip not yet
  reset); from the port gone to the boot line; after the boot line. It
  judged every error frame from the command on, unless G4's `timed_out` is
  1 (then measured only, as T12 enters reset mode when the wait runs out);
- at `89da3730`, which judges only the frames from the restart answer on.
  The app sends its answer line and only then calls `esp_restart()` (the
  app's README, `restart`), so a frame before the answer is the app's own
  bring-up into the load, not the stop.

Test and can-fail: `bench_t19.py`'s self-test (OK) and can-fail (62 of 62
at `14a1a231`, 64 of 64 at `89da3730`). The runner's premise:
`emulated_sc_c5bd1300` (same product digest `38ba7c30...`). **Rig:** as in
the entry for tag 2026.11.27.6; the WiCAN unpowered and not on USB.
**Host:** madhouse-debian, in `bench.slice`, the runner holding the bench
lock. **Resource record:** clean over 10:38:20 to 10:40:10 and 10:47:20 to
10:49:10 (`bench.slice` CPU pressure 0.5 % at most, no memory or IO
pressure, no major faults, longest gap 5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_t19_14a1a231/`
(`record.json` `524eaa4d...e3a882a8`, `t19-s3probe.txt`
`1e926972...b823172d`) and `.../runs/bench_t19_89da3730/` (`record.json`
`865b5de9...9c123963`, `t19-s3probe.txt` `7ace7d48...146768e7`).

Each runner verdict is FAIL. The limits of the times: the port loss is
when the host's read of the X2's port failed, and the boot line is when the
app answered the first `HELLO?` after the port came back, so each is a
little after the event. The error frames' times are the kernel's receive
times on the Kvaser.

| Arm | Result | What was tested and observed | Run file |
|---|---|---|---|
| `restart-flood`, the error frames, run `14a1a231` | MEASURED | 76 error frames from the command to the boot line: 74 before the restart answer (the first 12.7 ms before it), 0 in the stop's window, 2 after the stop before the port left USB (the last at +1006.0 ms), 0 from the port gone to the boot line. The port left USB at +1070.4 ms, the boot line at +1484.0 ms. `g4`: `st_entry` 0x1C (RS 1, TCS, TBS), `st_reset` 0x0C, `wait_us` 432, `timed_out` 0. Judged then from the command on: FAIL on 76. | `bench_t19_14a1a231/.../t19-s3probe.txt` |
| `restart-flood`, the error frames, run `89da3730` | FAIL | 74 error frames: 72 before the answer (the first 17.8 ms before it), 0 in the stop's window, 1 after the stop before the port left USB, 1 from the port gone to the boot line (the last at +1026.1 ms). The port left USB at +947.6 ms, the boot line at +1394.8 ms. `g4`: `st_entry` 0x1C, `st_reset` 0x0C, `wait_us` 420, `timed_out` 0: the wait did not run out, so the 2 frames from the answer on are judged. Rule: no frame cut on the wire on an ack load, from the restart answer to the boot. | `bench_t19_89da3730/.../t19-s3probe.txt` |
| The hang, every ack-load arm | MEASURED | From the restart answer to the port leaving USB: restart-idle +939.7 ms and +1130.6 ms, restart-core +942.7 ms and +1026.8 ms, restart-flood +1070.4 ms and +947.6 ms (runs `14a1a231` and `89da3730`). The boot line came about 0.40 s after each port loss. Every one of these arms reports `reset_reason` 7 (`ESP_RST_WDT`). FAIL by the reviewer's ruling (2026-11-30): the restart hung after the stop until a watchdog fired; cause under investigation. | both runs' `t19-s3probe.txt` |
| restart-idle and restart-core, error frames | PASS | 0 error frames in every window, in both runs. | both runs' `t19-s3probe.txt` |
| `panic-noack` | PASS | `reset_reason` 4 in both runs. | both runs' `t19-s3probe.txt` |
| The other arms | as in the entry above | `switch`, `held`, `switchloop-ack` and `switchloop-flood` PASS; `switch_fallbacks` 0 in held and in each switchloop arm; `switchloop-noack` FAIL (`head_sent` at 19 of 20, `held` 3); the six resetprobe arms RELEASED WITHOUT AN INTERRUPT; restart-queued and restart-noack `reset_reason` 7. | both runs' `t19-s3probe.txt` |

## T19 on the X2's S3: the kept-driver switch and the restart stop, tag 2026.12.01 (charge-interposer tester, 2026-12-02 PST)

**What it is evidence for:** T19's measurement on the ESP32-S3 of the
transmit abort (T8), the restart stop (T12) and the kept-driver switch
(T14, T15, T17, T18) with T14's fallback, the whole check with the T12
restart arms (the charge-interposer reviewer's order, 2026-12-01: T19
whole on the s3probe build of tag 2026.12.01; a PASS on T8, T12 and
T14-T18 lets `S3_SUPPORTED` become 1). T16 is held (SPEC T16), so no arm
judges a placement number. T13's measurements (`txabort`, m1-m3) are not
in this check.
**Code tested:** the component at tag 2026.12.01 (`ecc1b40e`: T12's stop
stalls the other core with no core reset, and the T17 TEC rule), in the
s3probe dev build of charge-interposer `843558ae` (charge-interposer/main,
`twai_port`, `can_port` and `diag` pinned to that tag), made at
`843558ae`: ELF sha256 `efcfb8a4...e5eec23`, app sha256
`f4a20714...673b8289c5`, ESP-IDF v5.4.2. The run's start identify flashed
it (4 writes verified) and read its `@HELLO` `elf_sha256` off the wire.
**Check:** `charge-interposer/bench_drivers/bench_t19.py` at `843558ae`,
check `b-s3probe/t19-s3probe` of `charge-interposer/bench_suite.py:bench`,
run by the shared/bench chain runner (tag 2026.11.30) from a clean tracked
tree. `bench_t19.py` at `843558ae` is the same blob as at `89da3730`
(`e8cb8ccc`), so its self-test (OK) and can-fail (64 of 64 caught) at
`89da3730` hold for it. The runner's premise was a passing whole emulated
run on the same product digest, `a0318319...`: `emulated_sc_843558ae_r1`,
PASS 84, KNOWN-FAIL 2, NOT-RUN 3, a resume of `emulated_sc_843558ae`. That
first run gave PASS 77, KNOWN-FAIL 2, VOID 7, NOT-RUN 3. Each VOID was a
simulator check judged PASS and then voided by the runner's isolation
monitor: a process not the check's own held one of its allocated ports,
and no foreign frame reached its buses. The holders had exited before they
could be named. The resume ran the 7 again, and each passed with no
isolation event. **Rig:** as in the entry for tag 2026.11.27.6. The WiCAN
was unpowered (the run's supply output off for the whole run) and not on
USB. **Host:** madhouse-debian, in `bench.slice`, the runner holding the
bench lock. **Resource record:** clean over 05:24:15 to 05:27:35
(`bench.slice` CPU pressure 0.3 % at most, no memory or IO pressure, 0.1
major faults/s, longest gap 5 s). **Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/bench_t19_843558ae/`:
`record.json` (`a5bb615d...cb1b7`), `index.txt` (`7d4503d9...0dfd4`),
`b-s3probe/t19-s3probe/t19-s3probe.txt` (`5326afc9...26a07`),
`b-s3probe/t19-s3probe/check.log` (`1936a5b2...5027b`).

The runner's verdict is PASS (the driver's exit 0): 12 judged arms passed
and 6 resetprobe arms measured. Every row below is read from
`t19-s3probe.txt`. Status bits and reset reasons as in the entry for tag
2026.11.29.4.

| Arm | Result | What was tested and observed |
|---|---|---|
| `info` (the premise) | PASS | Build `843558ae`, idf v5.4.2, no driver installed at boot, `regs` answers. |
| `switch`, T14, T15 | PASS | Ack rig. To listen-only: `result` 0, `switch_us` 95, `rec_written` and `rec_read_back` 128, `regs` LOM 1, REC 128, driver installed. To normal: `switch_us` 20, `rec_read_back` 0. `switch_fallbacks` 0. |
| `held`, T8, T17, T14 fallback | PASS | Noack rig. `switch to=lom n=8`: `held` 8, `status_at_reset` 0x2C, `head_aborted` true, `head_sent` false, `abort_wait_us` 196, `abort_timed_out` false, `driver_tx_stuck` false, `tec_read_back` 8. `hook` 8 entries, each tag once, `tx_discarded_switch` 8, `tx_failed` 0, `mtx_after` 0. The wait did not run out: `reinstalled` false, `switch_fallbacks` grew by 0. After the switch back on the ack rig, the Kvaser saw none of the 8 frames. |
| `switchloop-ack`, n = 0, T15, T18 | PASS | Ack rig, the PCAN sending 0x5A6 (1062 frames). 20 switches, each `result` 0, rec right each time. 1028 frames received, every window non-empty, every loss counter 0, `bus_errors` 0, nothing held or discarded. `switch_fallbacks` 0. |
| `switchloop-noack`, n = 4, T17, T18 | PASS | Noack rig. 40 switches, each `result` 0, rec right each time, `queued` 4 before each switch to listen-only, `queue_refused` 0. Each of the 20 switches to listen-only: `held` 4, `head_aborted` 1, `head_sent` 0, `reinstalled` 0. `status_at_reset` 0x2C, then 0x6C from the 11th, then 0x4C from the 15th. `tx_discarded_switch` 80, the sum of `held`. 6 frames received in the window before the first switch and none after; loss counters 0, `bus_errors` 0, `switch_fallbacks` 0. On tag 2026.11.29.4 this arm failed (`head_sent` at 19 of 20). |
| `switchloop-flood`, n = 4, T17, T18 | PASS | Ack rig, the PCAN sending 0x100 back to back (19437 frames). 40 switches, each `result` 0, rec right each time. Each switch to listen-only: `held` 4, `head_aborted` 1, `head_sent` 0, `status_at_reset` 0x5C. `tx_discarded_switch` 80, the sum of `held`. 17122 frames received. MEASURED: `rx_lost_queue_full` 0, `rx_lost` 0, `bus_errors` 0, `switch_fallbacks` 0. |
| `resetprobe-ts0-a1` | MEASURED | Noack rig. Entered at attempt 1, 261 us. `st_before` 0x40, `st_after_enter` 0x44, `st_reset` 0x44, `mtx_reset` 1. After the 1 ms wait: `st_wait` 0x44, `mtx_wait` 1, no transmit alert. Second frame: `twai_transmit()` 0, not out. RELEASED WITHOUT AN INTERRUPT. |
| `resetprobe-ts0-a3` | MEASURED | As ts0-a1, entered at attempt 3, 4713 us; the same status readings. RELEASED WITHOUT AN INTERRUPT. |
| `resetprobe-ts1-d20` | MEASURED | Entered 20 us after attempt 1's TS rise, 24 us. `st_before` 0x20, `st_after_enter` 0x14, `st_reset` 0x14, `mtx_reset` 1. `st_wait` 0x04, `mtx_wait` 1, no transmit alert. Second frame not out. RELEASED WITHOUT AN INTERRUPT. |
| `resetprobe-ts1-d100` | MEASURED | As ts1-d20 at 100 us (104 us); the same status readings. RELEASED WITHOUT AN INTERRUPT. |
| `resetprobe-lom` | MEASURED | Left in listen-only. Entered at attempt 1, 4160 us; status readings as ts0-a1. RELEASED WITHOUT AN INTERRUPT. |
| `resetprobe-lom-abort` | MEASURED | As resetprobe-lom, with an abort: `ab_st_before` 0x44, `ab_st_after` 0x4C, `st_wait` 0x4C, `mtx_wait` 1, no transmit alert. RELEASED WITHOUT AN INTERRUPT. |
| `restart-idle`, T12 | PASS | Ack rig. **`reset_reason` 3.** `g4`: `did_twai` 1, `in_reset` 0, `st_entry` 0x0C, `wait_us` 0, `timed_out` 0, `aborts` 0; stall record valid, core 1, other 0, `stall_called` 1, `stalled_at_entry` 0, `entered_reset` 1. 0 error frames in every window. The X2's USB port did not leave the bus; the boot line came at +106.0 ms from the restart answer. |
| `restart-queued`, T8, T12 | PASS | Noack rig, n = 4. **`reset_reason` 3.** `g4`: `st_entry` 0x20, `tec` 48, `st_reset` 0x28, `wait_us` 1000, `timed_out` 1, `aborts` 1; stall record as restart-idle. |
| `restart-noack`, T12 | PASS | Noack rig. **`reset_reason` 3.** `g4`: `st_entry` 0x20, `tec` 48, `st_reset` 0x20, `wait_us` 1000, `timed_out` 1, `aborts` 0; stall record as restart-idle. |
| `restart-core`, T12 | PASS | Ack rig, the other core sending 0x7FB every 1000 us. **`reset_reason` 3.** `g4`: `st_entry` 0x0C, `wait_us` 0, `timed_out` 0; stall record as restart-idle. 0 error frames in every window; the port did not leave USB; boot line at +105.2 ms. |
| `restart-flood`, T12 | PASS | Ack rig, the PCAN flooding 0x100. **`reset_reason` 3.** `g4`: `st_entry` 0x1C, `st_reset` 0x0D, `wait_us` 294, `timed_out` 0, `aborts` 0; stall record as restart-idle. **0 error frames** in every window, from before the answer to after the boot line; the port did not leave USB; boot line at +122.4 ms. |
| `panic-noack`, T8, T12 | PASS | Noack rig, `abort()`. `reset_reason` 4. `g4`: `st_entry` 0x60, `tec` 128, `st_reset` 0x4C, `wait_us` 68, `timed_out` 0, `aborts` 1; stall record valid, `stalled_at_entry` 1, `stall_called` 0, `entered_reset` 1. |

Against the runs on tag 2026.11.29.4 (the two entries above): the five
restart arms then gave `reset_reason` 7 after the port left USB at about
+0.94 s to +1.13 s. On this tag each gives `reset_reason` 3, with the boot
line at +105 ms to +122 ms and no USB port loss. restart-flood then gave
2 error frames from the answer on; on this tag it gives 0.

## Refusal rows on gen-inhibit's C3 images, tag 2026.12.04.4 (gen-inhibit tester, 2026-12-04)

**What it is evidence for:** shared/tools R20 for the component's table on
gen-inhibit's ESP32-C3 images. This is the R20 part of T13, T19 and T20:
each switch's code must never go into a release image. Each test-only row
must fail on an image built with its switch and pass on one without it. The
component's scope must pass the whole R20 check on the release build. The
rows of `TWAI_PORT_S3_PROBE` and `TWAI_PORT_FORCE_FALLBACK` are the C3
marks' rows (`7aefafb6`, `1418949f`, `6eaa0838`). The gen-inhibit reviewer
asked for this entry (2026-12-04), from the one run on gen-inhibit
`3d88d5c1`.
**Code tested:** the component at tag 2026.12.04.4 (`72bef8e0`), as
gen-inhibit `3d88d5c1`'s `firmware/shared_pins.json` pins it (digest
`fc610db7...`). It was built into the 17 dev builds of `3d88d5c1` and into
its release build, the stand-in for prod (gen-inhibit `VERIFICATION.md`,
12.3, "The run on `3d88d5c1`"). The builds' copy of the component
(`firmware/managed_components/vtrux__twai_port`) is the tag's tree byte for
byte, apart from the component manager's `.component_hash` (`diff -rq`
against `../shared-2026.12.04.4/shared/twai_port`). ESP-IDF v5.4.2,
madhouse-debian, `build.slice`. Each image's version is `3d88d5c1`:

| Variant | Switch set | Image hash | Code hash |
|---|---|---|---|
| `man` | none: the product image, byte-identical to the release stand-in | `53130ee3...` | `82ed3d4e...` |
| `s3probe` | `TWAI_PORT_S3_PROBE` | `77d5011f...` | `8a917991...` |
| `forcefb` | `TWAI_PORT_FORCE_FALLBACK` | `60c4de3a...` | `29947b11...` |
| `txabort` | `TWAI_PORT_TXABORT_PROBE` | `55603a97...` | `066aea3f...` |

**Checks:**
- `gen-inhibit/tools/bench/refusal_pairs_runs.py --tree <images> --sha
  3d88d5c1` at gen-inhibit `3d88d5c1`, from a clean detached worktree. It
  runs `gen-inhibit/test/build_checks/test_refusal_pairs.py` once on the
  right images (`man` as OFF), which must PASS. Then it runs 20 negatives,
  and each must fail on its own check. Each component's table comes from
  the builds' copy of the component.
- The whole R20 check: the pinned shared/tools (tag 2026.12.03)
  `vtrux_checks switches --build build`, on the release build.
- The tests of the first check and its can-fail, at gen-inhibit
  `ec6d140b`: `test_refusal_tables.py` 26 ok, `test_refusal_pairs_runs.py`
  18 ok, `test_refusal_pairs_mutants.py` 11 of 11 killed with the control
  passing. None of these files, `refusal_pairs_runs.py` or
  `test_refusal_pairs.py` changed from `ec6d140b` to `3d88d5c1`.

**Run files:**
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/runs/run_3d88d5c1/`
(`SHA256SUMS` hashes every file but the folder's `README.md`, which lists
them). The image hashes are in `builds/variant_ids.txt`
(`7591f354...62d35c`).

| Check | Result | What was tested | Run file (sha256) |
|---|---|---|---|
| `TWAI_PORT_S3_PROBE`, both rows | PASS | Each row fails on `s3probe` (the 3 symbols, and the strings `vtrux/twai_port S3 probe build`, `resetprobe`, `switchloop` and `unknown command; the commands are info`) and passes on `man`. Lines 57-58 and 88-89. | `build_checks/refusal_pairs.txt` (`f3917228...40d126`) |
| `TWAI_PORT_FORCE_FALLBACK` row | PASS | Fails on `forcefb` (`twai_port_force_fallback`, `twai_port_force_left`, `twai_port_forced_fallbacks`, `twai_port_force_fallback_build`) and passes on `man`. Lines 56 and 87. | `build_checks/refusal_pairs.txt` |
| `TWAI_PORT_TXABORT_PROBE`, both rows | PASS | Each row fails on `txabort` and passes on `man`. Lines 62-63 and 93-94. | `build_checks/refusal_pairs.txt` |
| The component's scope, whole R20 check | PASS | On the release build: 9 symbols tested, 9 listed. `RTC_NOINIT_ATTR` and `S3_PROBE_BUILD` are "for other chips only, so absent here" (esp32s3). `PASS R20`. | `build_checks/vtrux_checks_switches.txt` (`15d0b577...87037b`) |
| Can-fail on real builds | PASS | Four negatives, one per table rule of the two C3 switches, each caught on its own check. `man` as `TWAI_PORT_S3_PROBE`'s ON: none of the symbols defined, the 4 strings absent (line 219). `s3probe` as OFF: the ELF defines `twai_port_s3_probe_build`, and the image carries `vtrux/twai_port S3 probe build` (line 224). `man` as `TWAI_PORT_FORCE_FALLBACK`'s ON: none defined (line 229). `forcefb` as OFF: the ELF defines `twai_port_force_fallback_build` (line 233). With the other 16 negatives: 20 of 20 caught. | `build_checks/refusal_pairs.txt`, `build_checks/refusal_pairs_runs.txt` (`16fed4ad...8c14b6`) |
