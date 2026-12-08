# jammer/test/ -- TEST EQUIPMENT, NOT FOR VEHICLE

The host test of the WiCAN jammer's app, built with the machine's C compiler
on the X2 jammer's fakes (`../../../x2_test_images/jammer/test/fake/`, by
path, unchanged) plus `fake_c3/`, on an emulated microsecond clock. With
the real pulse engine and console (x2_test_images', by path) and the real
board layer: vtrux/wican_v3's `board.c`, `board.h` and `board_pins.h` at the
version `../main/idf_component.yml` takes, from git (`git show
<version>:shared/boards/wican_v3/...`). No board and no ESP-IDF needed, but
this repo's git objects with that tag are.

    make -C test                          build and run: each ALL PASS, exit 0
    python3.13 -B test/mutate.py          the can-fail: every mutant must fail it

Run both in `build.slice` on `madhouse-debian`
(`systemd-run --user --scope --slice=build.slice ...`).

The expected pins are the spec's (SPEC W12: TXD GPIO0, standby GPIO6), not
the board's answer.

| File | What |
|---|---|
| `test_wican_jammer.c` | the app, built three times (both stops, `JAM_TEST_STOP_A_ONLY`, `JAM_TEST_STOP_B_ONLY`): TXD recessive as the first two calls; the standby line set up in standby after it and never driven low by its GPIO call; console, then the two tasks, both on core 0; out of standby once (one GPIO6 clear write), after the tasks and before the banner's 300 ms wait; no RMT channel, no pulse and TXD never low from boot to 5 s after the banner; every line a whole `JAMMER ` line; the four banner lines (NOT FOR VEHICLE, the whole ELF hash with sdkconfig's length 64, the board line with each build's `stops=`, the limits); `ID`, unknown words, a refusal, CR and LF, the 63-character cut; a capped TRAIN on GPIO0 that leaves TXD recessive and the transceiver normal |
| `fake_c3/` | what the wican_v3 board layer calls beyond the X2 fakes: `gpio_reset_pin()`, `gpio_get_level()` and `REG_WRITE()` on the C3's GPIO set and clear registers; see `fake_c3/README.md` |
| `Makefile` | builds into `build/` (ignored); takes the board from git into `<OUT>/board-<version>/` and stops if `../main/idf_component.yml` names no vtrux/wican_v3 version; `MAIN=`, `BOARD=` and `OUT=` for the mutants; passes `CONFIG_APP_RETRIEVE_LEN_ELF_SHA` from `../sdkconfig`, and stops if it is missing |
| `mutate.py` | 16 mutants of `../main/wican_jammer.c` and 4 board mutants (TXD on GPIO1, standby on GPIO5, `board_can_init` leaving standby, `board_can_standby` inverted), each a copy given as `MAIN=` or `BOARD=`, after the original and an unchanged board copy pass; copies in `<worktree>/scratch/wican-jammer-mutants/<pid>/`, removed at the end. `jam_pulse`, the console and the fakes have their own mutants in x2_test_images |
