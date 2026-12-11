# jammer/test/ -- TEST EQUIPMENT, NOT FOR VEHICLE

The host test of the WiCAN jammer's app, for each board's build (SPEC W1),
built with the machine's C compiler on the X2 jammer's fakes
(`../../../x2_test_images/jammer/test/fake/`, by path, unchanged) plus the
board's own fakes (`fake_c3/` for the OBD, `fake_s3/` for the Pro), on an
emulated microsecond clock. With the real pulse engine (x2_test_images', by
path), the board's real console file (the OBD's: x2_test_images'
`console_usj.c`, by path; the Pro's: `../main/console_uart.c`), the board's
own file (`../main/wjam_board_<board>.c`) and the real board layer:
vtrux/<board>'s `board.c`, `board.h` and `board_pins.h` at the version
`../main/idf_component.yml` takes, from git (`git show
<version>:shared/boards/<board>/...`). No board and no ESP-IDF needed, but
this repo's git objects with those tags are.

    make -C test                          build and run both boards: each ALL PASS, exit 0
    python3.13 -B test/mutate.py          the can-fail: every mutant must fail it

Run both in `build.slice` on `madhouse-debian`
(`systemd-run --user --scope --slice=build.slice ...`).

The expected pins are the spec's (SPEC W12), not the board's answer: the
OBD's TXD GPIO0 and standby GPIO6; the Pro's TXD GPIO2, standby GPIO38,
co-processor reset GPIO41, USB 5 V output switch GPIO10 and USB switch
GPIO11.

| File | What |
|---|---|
| `test_wican_jammer.c` | the app, built three times per board (both stops, `JAM_TEST_STOP_A_ONLY`, `JAM_TEST_STOP_B_ONLY`; the Pro's with `WJAM_TEST_BOARD_PRO`): TXD recessive as the first calls; on the Pro, GPIO10 an output and low before `app_main` (the first two calls of the process), the co-processor held in reset (GPIO41 low, an output) right after TXD and before the standby line, and never let run, GPIO10 never driven high, GPIO11 never touched, UART0 only, configured 115200 8N1 before its install, and its console read giving a short line at once (never waiting for a full buffer, as ESP-IDF's `uart_read_bytes()` would) and a long one in buffer-sized parts; the standby line set up in standby and never driven low by its GPIO call; console, then the two tasks, both on core 0; out of standby once (one clear write to the board's register), after the tasks and before the banner's 300 ms wait; no RMT channel, no pulse and TXD never low from boot to 5 s after the banner; every line a whole `JAMMER ` line, also with a line end inside the text; the four banner lines (NOT FOR VEHICLE, the whole ELF hash with the board's sdkconfig length 64, the board line naming the board with each build's `stops=`, the limits); `ID`, unknown words, a refusal, CR and LF, the 63-character cut; a capped TRAIN on TXD that leaves TXD recessive and the transceiver normal |
| `fake_c3/` | what the wican_v3 board layer calls beyond the X2 fakes: `gpio_reset_pin()`, `gpio_get_level()` and `REG_WRITE()` on the C3's GPIO set and clear registers; see `fake_c3/README.md` |
| `fake_s3/` | what the wican_pro board layer and the Pro's console call beyond the X2 fakes: `gpio_reset_pin()`, `REG_WRITE()` on the S3's four GPIO set and clear registers, and the UART driver; see `fake_s3/README.md` |
| `Makefile` | builds into `build/<board>/` (ignored), both boards unless `WJAM_BOARD=` names one; takes each board from git into `<OUT>/board-<version>/` and stops if `../main/idf_component.yml` names no version for it; `MAIN=`, `BOARDSRC=`, `CONSOLE=`, `BOARD=` and `OUT=` for the mutants; passes `CONFIG_APP_RETRIEVE_LEN_ELF_SHA` from the board's sdkconfig (`../sdkconfig`, `../sdkconfig.wican_pro`), and stops if it is missing |
| `mutate.py` | 32 mutants of the jammer's own files (19 of `../main/wican_jammer.c`, run on both boards; 13 of the boards' own files and the Pro's console, run on that board) and 14 board mutants (4 of wican_v3, 10 of wican_pro: pins, the start-up call, standby set-up and writes, the co-processor reset), each a copy given as `MAIN=`, `BOARDSRC=`, `CONSOLE=` or `BOARD=`, after the original and an unchanged copy of each board pass; copies in `<worktree>/scratch/wican-jammer-mutants/<pid>/`, removed at the end. `jam_pulse`, `console_usj.c` and the X2 fakes have their own mutants in x2_test_images |
