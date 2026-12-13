# Shared board layer: verification evidence

Test evidence that the board components in `shared/boards/` meet each requirement in
`SPEC.md`. Why each requirement is written as it is: `VALIDATION.md`.

Each entry names the requirements it covers (B1 to B11 and the board sections), the tag or
commit it tested, the harness it ran, and its run files under `$REVERSE_IT_DIR`, with the hash
of the file that hashes them. Entries arrive as commits on the tester's
`shared/boards/<topic>` branch, and the reviewer pushes them.

## B9 on tag `2026.12.13`: each board's bootloader build (tester (gen-inhibit), 2026-12-13)

**Requirement.** B9: `shared/tools` builds the bootloader from the board's settings (B8), with
ESP-IDF v5.4.2, from a tag's read-only checkout, and a build check confirms that the build is
byte-identical to the committed `bootloader.bin`. Asked for by the gen-inhibit reviewer
(2026-12-13, order (b) item 1).

**Tag tested:** `2026.12.13` (shared/main `4f29394a`), which holds the three boards'
`bootloader.bin` files and both tools.

**Harness.**
- The build: `vtrux_build bootloader <board> --tag 2026.12.13 --out <folder>`
  (`shared/tools/vtrux_build/bootloader.py`, B9's build).
- The check: `vtrux_checks bootloader --built <folder>` (`shared/tools/vtrux_checks/bootloader.py`,
  the tester's, from `shared/tools/bootloader-check` `0b3bce1e`). It reads the committed
  `bootloader.bin` from git's objects at the commit the tag names, not from the disk.
- Both ran from the read-only checkout `../shared-2026.12.13/`, detached at the tag. Its
  `git status --short --ignored` was empty before and after the three builds, and each build
  reported the checkout unchanged before and after.
- Host madhouse-debian, ESP-IDF v5.4.2, Python 3.13.5, build.slice.

**Result: PASS for each board.**

| Board | Target | Built | Committed `bootloader.bin` at the tag | Check |
|---|---|---|---|---|
| `wican_v3` | esp32c3 | 19,088 B, sha256 `a2a167d2...` | 19,088 B, sha256 `a2a167d2...` | PASS: byte-identical |
| `x2` | esp32s3 | 19,808 B, sha256 `4240e70c...` | 19,808 B, sha256 `4240e70c...` | PASS: byte-identical |
| `wican_pro` | esp32s3 | 19,808 B, sha256 `e8dff6f7...` | 19,808 B, sha256 `e8dff6f7...` | PASS: byte-identical |

Each build's record (`bootloader.json`) names the board, `built_from` tag `2026.12.13`, commit
`4f29394a` and component `shared/boards/<board>`, and ESP-IDF `v5.4.2`. Every build and check
exited 0.

**The check can fail.** From the same checkout: `test_bootloader_check.py`, 28 tests, OK; with
`--can-fail`, the unedited check passes and all 16 edited copies fail. The rules each mutant
breaks are in `shared/tools/vtrux_checks/tests/README.md`, row `test_bootloader_check.py`.

**Not covered here:** B8's settings, B10 (the USB load) and B11 (the bench run's check). This
entry shows that each committed `bootloader.bin` is the build of the tag's settings, not what
those settings are.

**Run files.** `$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/gen-inhibit/runs/sharedboards_b9_2026.12.13/`
(`README.md`; `SHA256SUMS`, sha256 `66421b11...`, hashes every other file: the driver, each
build's and check's output, each board's `bootloader.bin` and `bootloader.json`, and the two test
outputs).
