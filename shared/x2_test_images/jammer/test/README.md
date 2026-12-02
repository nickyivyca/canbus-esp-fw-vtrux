# jammer/test/ -- TEST EQUIPMENT, NOT FOR VEHICLE

Host tests of the jammer's sources, built with the machine's C compiler on
fakes of the ESP-IDF and FreeRTOS interfaces (`fake/`), on an emulated
microsecond clock, with the real board layer: vtrux/x2's `board.c`,
`board.h` and `board_pins.h` at the version `../main/idf_component.yml`
takes, which the Makefile takes from git (`git show
<version>:shared/boards/x2/...`). They need no board and no ESP-IDF, but
they need this repo's git objects with that tag. The engine
is judged from the emulated wire (what the RMT put on the pin), not from
what it replies.

    make -C test                          build and run: each ALL PASS, exit 0
    python3.13 -B test/mutate.py          the can-fail: every mutant must fail them

Run the mutants in `build.slice` on `madhouse-debian`
(`systemd-run --user --scope --slice=build.slice ...`).

| File | What |
|---|---|
| `test_jam_parse.c` | the parser: every limit at and past its edge, the refusals and their order, CAPPED |
| `test_jam_engine.c` | the engine, built three times (both stops, `JAM_TEST_STOP_A_ONLY`, `JAM_TEST_STOP_B_ONLY`): pin recessive at start and after every command, inverted output with a recessive end level, pulse widths, refusals put nothing on the wire, each stop ending a train at the deadline on its own, a hung task stopping within one chunk, STOP during and before a command, busy, the 30 s cap, PULSES timing and its deadline; DONE's `pulses=` against the wire (TRAIN: at least the wire's, at most one chunk more, and above it when a STOP or the timer cuts a chunk; PULSES after a STOP: never above the wire's, at most one below) |
| `test_mcp2515_reset.c` | only RESET and READ go out, RESET first, 10 ms before the reads, the board's SPI host and pins, a chip out of configuration mode reported as it is; the host and pins expected are the git board's answer (`board_ref.o`), not the answer of the board the code is linked with |
| `test_main.c` | the app: start-up order, every line a whole `JAMMER` line, the banner's five lines (the name and NEVER ON THE TRUCK first; `elf=` the hash's first `CONFIG_APP_RETRIEVE_LEN_ELF_SHA` digits, and that value 9, as `../README.md` says), line handling, the console's cut and line-end handling |
| `check.h` | the CHECK macro |
| `fake/` | the fakes; see `fake/README.md` |
| `Makefile` | builds into `build/` (ignored); takes the board from git into `<OUT>/board-<version>/` and stops if `../main/idf_component.yml` names no vtrux/x2 version; builds the jammer's sources against `BOARD=` (that folder unless given), and the git board a second time with every `board_*` name given a `ref_` prefix (`<OUT>/board_ref.o`) for the tests' expected host and pins; `PARSE=`, `ENGINE=`, `MAIN=`, `MCP=`, `CONSOLE=`, `BOARD=` and `OUT=` for the mutants; passes `CONFIG_APP_RETRIEVE_LEN_ELF_SHA` from `../sdkconfig` to the fakes, and stops if it is missing |
| `mutate.py` | breaks one behaviour at a time (39 mutants over the five sources) and checks the tests fail on each, after checking they pass on the originals; then 5 board mutants, each a copy of the git board on SPI2 or with another CS, SCK, MISO or MOSI pin given as `BOARD=`, after checking an unchanged copy given as `BOARD=` passes; copies go in `<worktree>/scratch/x2-jammer-mutants/<pid>/`, removed at the end |
