# jammer -- test results -- NOT FOR VEHICLE

**Owner:** charge-interposer tester (wican_test_images SPEC W4).

Test evidence that a build of `jammer` meets `../SPEC.md` W12 and W13: its
own bench checks of each stop alone, the 30 s cap and boot silence
(`README.md`, "Bench checks before a result rests on it"). Each entry names
what was tested, the builds, the harness commit, the result and the run
files. A pass carries to a build with the same code hash (shared/tools R3)
and to nothing else. The X2 jammer's passes carry to none of these builds
(SPEC W13). The bench trials of 2026-12-07 (`trial_wjam_32923be1`,
`trial_wjam_912c6971`) ran the script from an unmerged topic, with every
PASS made VOID; they are not evidence. Run files are under
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/interposer-firmware/runs/`.
The WiCAN and the X2 are the bench's ones; their identifiers are in
`$REVERSE_IT_DIR/firmware/bench-holder.md` (bench identifiers are never in
git).

## The builds of tag `2026.12.07.2`

Made by `../../test_image_tools/archive.py build` (shared tooling dev
builds, ESP-IDF v5.4.2, SPEC W6) in a worktree detached at tag
`2026.12.07.2` (`c087fa88`), on madhouse-debian, 2026-12-08 04:48-04:50
UTC, version `2026.12.07.2`, by the charge-interposer tester. Clean before
and after, no tracked change. They are in the image's manifest
(`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/wican_test_images/jammer/manifest.jsonl`),
by row (app SHA-256 prefix):

| Variant | Row | Project name | ELF SHA-256 | Code hash | Pinnable |
|---|---|---|---|---|---|
| `jammer` | `437ca663c5b1d58c` | `wican_jammer_NOT_FOR_VEHICLE` | `9793a07532eb7831f72a66407b776f562b7626bc92e29d4bf51bc88bc3d40630` | `72c33effa05c7047f3a008a433ff4933c2b211ecfaedcf11b4998ebc0df3c96e` | yes (SPEC W7) |
| `stop_a_only` | `02488c717dbecdf2` | `wican_jam_a_NOT_FOR_VEHICLE` | `9a97bbe5927769a538741587653b86a549c5723cb0064b8eb4cc113d85994a71` | `a99311a8eaa99ff5e2d4aba672586e03e811e75b87303b1c84d95835cdef0b04` | never (test variant) |
| `stop_b_only` | `18fbd8878d1e715b` | `wican_jam_b_NOT_FOR_VEHICLE` | `185dfdcef8527846fdda53f778b176ec496bfdcd11addb98cbe740c3488202f6` | `0d54abd61008fdc19fcae09ae5192bb19a271a3ca4a03db6d7e39a01027f8e93` | never (test variant) |

### Off the board

- **`../../test_image_tools/check_image.py`**, in each row at archive
  time: PASS, all eleven checks (app image, chip esp32c3, project name,
  variant, NOT_FOR_VEHICLE, banner strings, ELF hash, symbol table, none of
  the forbidden symbols (`twai_`, NVS, SPIFFS and FAT, partition, flash and
  OTA writes), config, build metadata).

## On the bench, 2026-12-07 20:59-21:06 PST: W13's checks (run `wjam_1dbd390b`)

**Harness.** `bench/wican_jammer_bench.py` at tag `2026.12.07.2`
(`c087fa88`), from its read-only checkout, run as the eight checks of
group `w-jammer` of the charge-interposer bench suite, harness commit
`1dbd390b` on `charge-interposer/tester/w-jammer` (dirty False), which pins
`shared/bench`, `shared/wican_test_images`, `shared/test_image_tools` and
`shared/x2_test_images` at that tag. shared/bench's chain runner held the
bench lock for the whole run and ran it as an off run: each check is a
`CaseOn(12 V, 0.2 A)` check, and the supply output was off between checks.
Run folder `wjam_1dbd390b/` (`index.txt`, `record.json`, each check's
`result.json`, `check.log` and esptool and flash logs). Subset run
(`--check 'w-jammer/*'`): evidence for these eight checks alone.

**Method** (the script's docstring has every judge and bound; the
gen-inhibit tester reviewed them before the code, SPEC W4, 2026-12-06).
In each check:
- the X2 held in its ROM download mode through its USB, confirmed to
  answer the ROM loader at the start and again at the end with no reset
  (confirmed in all eight checks);
- CAN1's witness, the Kvaser (kvaser_usb, SocketCAN), up normal, ACKing;
  every stamp margin at least 10 times the host stamps' 1.5 ms (the
  smallest was 33.3 times); the witness alive at the end, with no
  controller-state change, in all eight checks;
- the supply turned on, the row loaded over the WiCAN's USB by
  `../../test_image_tools/flash_row.py` (esptool rc 0), the banner read;
- one closing pulse after the body, which the witness counted exactly once
  in all eight checks;
- at the end: the output off and read back off, the WiCAN absent from USB
  (both in all eight checks), the X2 reset to its own image.

**Identity** (SPEC W8). In every check the banner's `elf=` was the row's
whole ELF SHA-256 (64 hex), with the variant's project name and `stops=`,
`version=2026.12.07.2`, `idf=v5.4.2`, `board=wican_v3/OBD`,
`twai=never_started` and `transceiver=normal`.

| Check | Row | Requirement | Result | Its can-fail |
|---|---|---|---|---|
| `jam-stop` | `stop_a_only` | W12 stop (a) alone: `TRAIN 20 5000 3000`; last error frame within 0.5 s of the deadline (the send + 3 s), none from deadline + 0.5 s to deadline + 3 s; DONE `end=stopped stop_by=deadline_timer` | PASS: last error frame 3.9 ms before the deadline, none after; DONE `end=stopped stop_by=deadline_timer pulses=600 elapsed_us=3000509 over_deadline_us=509`; ACK 49.6 ms after the send | the same judges, a deadline 2 s early: FAIL, 300 error frames after its deadline + 0.5 s |
| `jam-stop` | `stop_b_only` | W12 stop (b) alone: as above; DONE `end=deadline_layer_b stop_by=none` | PASS: last error frame 3.9 ms before the deadline, none after; DONE `end=deadline_layer_b stop_by=none pulses=599 elapsed_us=2995957 over_deadline_us=-4043` | a deadline 2 s early: FAIL, 301 error frames after |
| `jam-cap` | `jammer` | W12 the 30 s cap: `TRAIN 20 5000 60000`; `CAPPED ms 60000 -> 30000`, ACK `ms=30000`; the witness as `jam-stop` at the send + 30 s; DONE naming a deadline stop | PASS: `JAMMER CAPPED ms 60000 -> 30000`, ACK `ms=30000`; last error frame 0.2 ms before the 30 s deadline, none after; DONE `end=deadline_layer_b stop_by=none pulses=5999 elapsed_us=29999535` | a deadline 2 s early: FAIL, 300 error frames after |
| `jam-boot-silence` | `jammer` | W12 boots silent: three boots (power-on, then two esptool resets), each shown and a new boot; 0 error frames and 0 data frames from each boot's start to 5 s after it is shown running | PASS: error frames per window `[0, 0, 0]`, 0 data frames. Power-on boot shown by the ID reply (ID 2 of 3), `reset_reason=1`, uptime 4.488 s at 6.007 s after the window opened; the resets shown by their banners, `reset_reason=11`, uptime 0.301 s at 0.846 s and 0.843 s | the third window's end moved past the closing pulse: FAIL, error frames per window `[0, 0, 1]` |

On the C3, stop (b) has no loop auto-stop (`README.md`, "jam_pulse on the
ESP32-C3"). On `stop_b_only` the witness saw no error frame after the
deadline: the last was 3.9 ms before it.

**Not tested here:** W10 (the WiCAN's settings survive) is not a bench
check of this image: `flash_row.py` writes the bootloader, partition
table, `otadata` and the app only, and `check_image.py` checks the ELF for
the forbidden symbols (above). W14 (OTA) does not apply yet.

**Result:** all four of SPEC W13's checks PASS, and each can-fail FAILs on
its broken condition. The `jammer` row `437ca663c5b1d58c` (code hash
`72c33effa05c7047f3a008a433ff4933c2b211ecfaedcf11b4998ebc0df3c96e`)
passes the 30 s cap and boot silence. `stop_a_only` `02488c717dbecdf2`
and `stop_b_only` `18fbd8878d1e715b` each pass the check of its stop
alone.

**Bench state after:** the WiCAN on the `jammer` row, unpowered, supply
output off, read back by the run's end hook; recorded in
`$REVERSE_IT_DIR/firmware/bench-holder.md`.

## The WiCAN Pro: the builds of tag `2026.12.13.4`

Made by `../../test_image_tools/archive.py build` (shared tooling dev
builds, ESP-IDF v5.4.2, SPEC W6) in a worktree detached at tag
`2026.12.13.4` (`3495bac4`), on madhouse-debian, 2026-12-14 03:36-03:37
UTC, version `2026.12.13.4`, by the charge-interposer tester. Clean before
and after, no tracked change. In each row `check_image.py` PASS at archive
time. They are in the image's manifest, by row (app SHA-256 prefix):

| Variant | Row | Project name | ELF SHA-256 | Code hash | Pinnable |
|---|---|---|---|---|---|
| `pro_jammer` | `2a85d691d1e417ab` | `wican_pro_jam_NOT_FOR_VEHICLE` | `ed81a9c2f43889897cd653a703e7b75aaa56a1093676c7f92461607b6c3a0ad0` | `dc5c04cead32eaaaf1e1b126fc4e5a85acae973c2e4422b2bf4ddd69b27dc170` | yes (SPEC W7) |
| `pro_stop_a_only` | `c6a905c5dc96729a` | `wican_pro_jam_a_NOT_FOR_VEHICLE` | `9f8917db8788a99a88dded08ca8d70745e1b89f54e0930f153aad444a1ffa340` | `5586f933c115249c945b94d32289bdee334a7ae6ae67ae33c4ca2cfdc00f831a` | never (test variant) |
| `pro_stop_b_only` | `278e81f873b79e9c` | `wican_pro_jam_b_NOT_FOR_VEHICLE` | `090b528f5aacd4e4192b9bba487bbe640b947b0ff0248903a1b209249fa51d34` | `57389f61c73002a98ef493529b9287b4bf68dbafcfebb149faba96092a71ac5c` | never (test variant) |

## On the bench, 2026-12-28 19:06-19:14 PST: W13's checks on the WiCAN Pro (run `bench_prow13b_dd457fe3`)

**Harness.** `bench/wican_jammer_bench.py` at tag `2026.12.13.4`, from its
read-only checkout, run as the eight checks of group `w-jammer` of the
charge-interposer bench suite, harness commit `dd457fe3` on
`charge-interposer/tester/pro-w13` (dirty False), which pins `shared/bench`,
`shared/wican_test_images`, `shared/test_image_tools` and
`shared/x2_test_images` at that tag. The gen-inhibit tester approved the
script's Pro form on 2026-12-11 (SPEC W4). The chain runner held the bench
lock for the whole run. Each check is a `CaseOn(12 V, 0.2 A)` check, and the
supply output was off between checks. `record.json` `729db5a3...bf3c3832`,
`index.txt` `43d3dab7...f344d35e`. Subset run (`--check 'w-jammer/*'`):
evidence for these eight checks alone.

**Method:** as in the OBD's run above, with the Pro's own USB path (its
CH342F bridge, interface 0). In all eight checks:
- the X2 was confirmed in its ROM download mode at the start and the end;
- the Kvaser witness was alive at the end, with no controller-state change,
  and counted the closing pulse exactly once. The smallest stamp margin was
  33.3 times;
- `flash_row.py` returned 0;
- at the end the output was off and read back off, the Pro was absent from
  USB, and the X2 was reset to its own image.

**Before the run:** ModemManager had made the run of 2026-12-13
(`bench_prow13_a5df8f97`, VOID 8, not a result) fail, because it opened the
Pro's ports after each power-up. With the host's new udev rule, both ports
carried `ID_MM_DEVICE_IGNORE=1`, read with the Pro powered and before any
tool opened them, and ModemManager logged no line on them.

**The board's bootloader** (`shared/boards` B11, after each power-up and
before the load): the first check found SHA-256 `27e2ba3c...cfdc880` at 0x0,
not the board's, wrote `wican_pro`'s `e8dff6f7...03713bb` and read it back
the same. The other seven found the board's bootloader and wrote nothing.

**Identity** (SPEC W8). In every check the banner's `elf=` was the row's
whole ELF SHA-256, with the variant's project name, `version=2026.12.13.4`,
`idf=v5.4.2`, `board=wican_pro/WiCAN Pro`, `twai=never_started` and
`transceiver=normal`.

| Check | Row | Requirement | Result | Its can-fail |
|---|---|---|---|---|
| `jam-stop` | `pro_stop_a_only` | W12 stop (a) alone, as in the OBD's table | PASS: last error frame 1.1 ms before the deadline, none after; DONE `end=stopped stop_by=deadline_timer pulses=600 elapsed_us=3000613 over_deadline_us=613`; ACK 39.2 ms after the send | the same judges, a deadline 2 s early: FAIL, 300 error frames after its deadline + 0.5 s |
| `jam-stop` | `pro_stop_b_only` | W12 stop (b) alone | PASS: last error frame 6.1 ms before the deadline, none after; DONE `end=deadline_layer_b stop_by=none pulses=599 elapsed_us=2996325 over_deadline_us=-3675` | a deadline 2 s early: FAIL, 299 error frames after |
| `jam-cap` | `pro_jammer` | W12 the 30 s cap | PASS: `JAMMER CAPPED ms 60000 -> 30000`, ACK `ms=30000`; last error frame 5.5 ms before the 30 s deadline, none after; DONE `end=deadline_layer_b stop_by=none pulses=5998 elapsed_us=29996728` | a deadline 2 s early: FAIL, 299 error frames after |
| `jam-boot-silence` | `pro_jammer` | W12 boots silent | PASS: error frames per window `[0, 0, 0]`, 0 data frames. The power-on boot shown by the ID reply (uptime 2.569 s at 3.864 s after the window opened), the two esptool resets by their banners (uptime 0.303 s at 1.093 s and 1.232 s) | the third window's end moved past the closing pulse: FAIL, `[0, 0, 1]` |

**Recorded, not judged:** in both `jam-cap` runs the witness counted 5,998
error frames, the closing pulse included, for 5,998 pulses in the DONE line
and the closing pulse, so one fewer than sent. In the four `jam-stop` runs
the counts match.

**Not tested here:** W12's co-processor reset line (GPIO41) and transceiver
standby line are not measured: the banner's `transceiver=normal` is the
image's own report. W10 and W14: as for the OBD above.

**Result:** all four of SPEC W13's checks PASS on the WiCAN Pro, and each
can-fail FAILs on its broken condition. The `pro_jammer` row
`2a85d691d1e417ab` (code hash
`dc5c04cead32eaaaf1e1b126fc4e5a85acae973c2e4422b2bf4ddd69b27dc170`) passes
the 30 s cap and boot silence. `pro_stop_a_only` `c6a905c5dc96729a` and
`pro_stop_b_only` `278e81f873b79e9c` each pass the check of its stop alone.
