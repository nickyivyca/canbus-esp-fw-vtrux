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
