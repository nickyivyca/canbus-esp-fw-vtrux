# jammer/bench/ -- NOT FOR VEHICLE

The charge-interposer tester's bench checks of the WiCAN jammer, against
`../../SPEC.md` W12 and W13: committed harness, each check with its
can-fail (AGENTS.md "Spec, validation and verification"). The gen-inhibit
tester reviewed the judges and bounds before the code (SPEC W4; its answer
of 2026-12-06, (b) accepted with changes). The WiCAN Pro form
(2026-12-11) goes to the same review before any bench run on the Pro.
Results go in the image's
`VERIFICATION.md`, beside `../README.md`, once the first run is judged.

| File | What |
|---|---|
| `wican_jammer_bench.py` | one check per process, run by shared/bench's chain runner as a `model.CaseOn(12, 0.2)` check of an off run: `jam-stop` (on `stop_a_only` and on `stop_b_only`), `jam-cap` and `jam-boot-silence` (on `jammer`); its docstring has every judge, bound and step. The same checks run on the WiCAN Pro's builds (`pro_stop_a_only`, `pro_stop_b_only`, `pro_jammer`; SPEC W13: a pass on one board does not carry to the other). The board is the build's: esptool's chip, the banner's `board=`, and the console (the OBD's USB Serial/JTAG, the Pro's CH342F interface 0 to UART0, found by the settings' USB IDs) follow it. It powers the WiCAN through `VTRUX_SUPPLY`'s client, checks its bootloader with the core's `flash.boot_check` (`../../../bench`, shared/boards B11; the WiCAN's params only, never the X2's) after the first output on and before any other use, stops (NOT-RUN, VOID) if that check is not ok, loads the build through `../../../test_image_tools/flash_row.py`, holds the X2 in its ROM download mode, and judges from CAN1's witness, the Kvaser (`../../../x2_test_images/slcan_spi/bench/witness.py`, with `jam_host.py`'s reply parser, both by path and unchanged). `--can-fail` judges the same record against a broken condition, which must FAIL |
| `test_wican_jammer_bench.py` | its test, no hardware: the judges, and each check's whole run on a stand-in bench under a stand-in clock; `--mutants`, its can-fail, breaks one judge or step at a time in the source (60 mutants, loaded in memory; 11 of them for the bootloader check: skipped, a failed check going on, the check after the load, the X2's settings or device reaching it, another board or label, the Pro's chip, the core from another checkout, the MAC not required, its files not in `bootcheck/`) and each must make a test fail. Its folder is `<worktree>/scratch/wican-jammer-bench-tests/<pid>/`, removed at the end |

## Running a check

Through the charge-interposer bench suite, which gives each check its
`Check.supply` and the build, in this order: `jam-stop` on `stop_a_only`,
`jam-stop` on `stop_b_only`, then `jam-cap` and `jam-boot-silence` on
`jammer`. So the WiCAN is never left on `stop_b_only`, which has no deadline
timer. On the Pro, the same order on its `pro_` builds. The release note names the WiCAN's image by the last banner's
`elf=`. By hand, only inside a chain runner's check (it refuses without
`VTRUX_SUPPLY`'s `case_on`):

    python3.13 -B wican_jammer_bench.py --check <check> --build <row folder> \
      --settings <local bench settings> --role "tester (charge-interposer)" \
      --out <folder outside any git worktree> [--dev] [--can-fail]

The build is an archived row (`../../../test_image_tools/archive.py`); a
dev row needs `--dev`. The result is `<out>/result.json`, with the
esptool and flash logs beside it.
