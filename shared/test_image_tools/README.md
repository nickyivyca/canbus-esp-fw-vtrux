# test_image_tools/

The tools that check, archive and flash the shared test images, for every
board: the X2's images in `../x2_test_images/` and the WiCAN's in
`../wican_test_images/`, to `SPEC.md` (user, 2026-12-05). Until 2026-12-05
they were `shared/x2_test_images/tools/`, for X2 images only; the user
ruled that day that they move here, so the WiCAN images use the same tools
rather than a copy. Old `VERIFICATION.md` records keep the old paths.

Owner: the testers (SPEC I7). The tester of the project that needs a change
makes it on a `shared/test_image_tools/<topic>` branch; that project's
reviewer merges it, and the other reviewer reads it first.

Generic over the image folder and its variants: everything image-specific
is in the image's json (`x2_image.json` or `wican_image.json`), and
everything board-specific is in `boards.json` (SPEC I2).

| File | What |
|---|---|
| `SPEC.md` | the specification (I1-I8) |
| `boards.json` | the board data, one entry per board (I2): the board's component (its images' folder and its archive folder), its image json's name, its chip, where the local settings hold its USB IDs and MAC, and the steps before a flash. Today `x2`, `wican_v3` (the WiCAN OBD) and `wican_pro` (the WiCAN Pro, its CH342F bridge's USB IDs at the same setting keys as the OBD's) |
| `check_image.py` | checks one build against its image's json (I4): the image's board or boards first (refused before anything runs if the json names no board, a board with no entry, a json that is not that board's, a chip that is not the board's, a board for the folder and for a variant both, or boards in more than one component), then the image parses, its board judged from its own `project_name` (I2, amended 2026-12-10) and its chip that board's, its variant read from its own `project_name` (exactly one variant's, and the one offered), NOT_FOR_VEHICLE in the name where the image needs it, the banner strings in the `.bin`, the `.elf` hash against the descriptor's, the symbol table (read, non-empty, required symbols), no forbidden symbols, the required config values. Exit 0 PASS, 1 FAIL, 2 REFUSED |
| `archive.py` | `build`: the git state, the shared tooling's dev build, the git state again, `check_image.py`, then the files and one appended row in Seafile, in the board's archive folder (I3); `pinnable` only for a pinnable variant built at a shared tag from a clean tree whose version is the tag. Exit 0 archived, 2 refused |
| `flash_row.py` | flashes one archived build onto its board from its manifest row (I5): the build's board from the row's project name (I2; an unmapped name, or a row whose variant is not that name's, refused), the row, every file's size, SHA-256 and MD5, the offsets and the app's descriptor checked against the row first, then the same checkout's shared/bench esptool flasher, to the board's own port, with only the row's files, except at 0x0: there the flasher writes the board's bootloader from the same checkout's shared/boards (I5 as amended 2026-12-12; shared/boards B10). Exit 0 flashed (or checked), 1 the flash failed, 2 refused, nothing written |
| `test_tools.py` | the three tools' tests on stand-in builds (real formats, small), each check shown failing, the flasher driven through a stand-in esptool and the canx2 detach through a stand-in canctl, and each board's path (I8, `test_boards`); under `<worktree>/scratch/test-image-tools-tests/<pid>/`, removed at the end |
| `mutate.py` | breaks one check at a time (81 mutants, among them the four of I5's board bootloader (the row's own bootloader passed at 0x0, no board given, every flash given the X2's board, a flash reported with no board's bootloader written passing), and the board mutants that send one board's image down the other board's path, the OBD's and the Pro's builds of one folder among them) and checks `test_tools.py` fails on each |

The tools import `vtrux_build.image` from the same checkout's
`shared/tools`, so the image is read as the shared tooling reads it (R1,
R2). `flash_row.py` also imports `vtrux_bench` from the same checkout's
`shared/bench`, and refuses one imported from anywhere else.

## The image's json

Each image folder holds one: `x2_image.json` in `x2_test_images/<image>/`,
`wican_image.json` in `wican_test_images/<image>/` (boards.json's
`data_file`).

| Key | What |
|---|---|
| `image` | the image folder's name, and the archive folder's |
| `board` | the folder's board, a `boards.json` key: `x2`, `wican_v3` or `wican_pro` (I2). Left out where the folder builds for more than one board: then each variant names its own |
| `chip` | the ESP-IDF target the folder's images must be for; must be the board's. Left out with `board` |
| `variants` | `{variant: {"project_name", "pinnable"}}`, and `"board"` and `"chip"` in each where the folder names no board (I2, amended 2026-12-10: one build per board from one source, wican_test_images W1); the variant names are `vtrux_build.json`'s, the project names the image's own (at most 31 characters, the descriptor's limit). The tools judge a build's board from its project name, and refuse a name the json does not map |
| `not_for_vehicle` | true: the project name must say NOT_FOR_VEHICLE (x2_test_images SPEC T8, T14; wican_test_images W3) |
| `required_strings` | strings the `.bin` must hold, e.g. the banner's |
| `forbidden_symbol_prefixes` | symbols the `.elf` must not have, e.g. the TWAI driver's |
| `required_symbols` | symbols it must have |
| `required_config` | `CONFIG_*` values the build's `config/sdkconfig.json` must hold |

## Archiving a build

From a shell exported for ESP-IDF v5.4.2, on `madhouse-debian`, with
`REVERSE_IT_DIR` set (unset is refused):

    systemd-run --user --scope --slice=build.slice \
      python3.13 -B shared/test_image_tools/archive.py \
      build shared/<component>/<image> <variant> --builder "<role>"

The files go to
`$REVERSE_IT_DIR/projects/vtrux/notes/artifacts/<component>/<image>/builds/<app sha256, 16 digits>/`,
and the row to `manifest.jsonl` beside `builds/`, one JSON object per line,
appended. `<component>` is the board's: `x2_test_images` or
`wican_test_images`. A row records: the shared commit and tag, `git
describe`, the version, the code hash (R2) and image hash (R1), every flash
file's offset, name, size, SHA-256 and MD5, the `.elf`'s, `pinnable` with
each of its checks, the host, the builder and the command. The X2 rows are
as before the move (I3): schema 1, the same fields, and no board field (the
board is the image json's); gen-inhibit's `x2_flash_custody.py` refuses any
other schema. The WiCAN rows have the same fields.

**To pin**, build in a worktree of your own, detached at the shared tag,
never in `../shared-<tag>/` (whose digest counts ignored files, R7, and
which every session pinning the tag shares):

    git -C anchor worktree add --detach ../<role>-testimg-<tag> <tag>

and run `archive.py` there before anything else writes into that tree:
only ignored files under the image's own `build/` and
`managed_components/` count as clean.

## Flashing a build

From a checkout of the shared tag you pin, holding the bench lock under the
role you name, on the bench host:

    python3.13 -B shared/test_image_tools/flash_row.py <image> <build> \
      --settings <local settings JSON> --role "<lock holder>" \
      --log-dir <new folder outside this checkout>

`<image>` is `<component>/<image>` (e.g. `wican_test_images/jammer`), or a
bare image name for an X2 image (`jammer`, `slcan_can1`, `slcan_spi`), as
before the move. `<build>` is the build folder's name, the app's SHA-256 to
16 digits (or all 64). The settings are the local, unpublished ones, read at
the board's keys (boards.json):

| Board | USB IDs (DEVICES-SPEC S1) | MAC | Before the write |
|---|---|---|---|
| `x2` | `esptool.device` | `esptool.chip.mac`, else `x2_mac` | canx2 detached (below) |
| `wican_v3` | `wican.usb_device` (gen-inhibit's name), else `wican_esptool_device` (the interposer's) | `wican.base_mac`, else `wican_mac` | nothing |
| `wican_pro` | the same keys, holding the Pro's CH342F bridge's IDs (the settings name the WiCAN the bench carries) | the same keys | nothing |

`esptool.argv` is esptool for every board (e.g. from the ESP-IDF v5.4.2
python env); the chip type comes from the image's json, for the build's
board. So a Pro build on settings that name the OBD, or the reverse, meets
the other chip at the flasher's check and writes nothing. A WiCAN flash gets
the settings with esptool's `port`, `device` and `chip` taken out, so
nothing of the X2's reaches it (wican_test_images W9).

Before anything is written it refuses: an image with no board, a board with
no entry, or an image in another board's component; a build with no
pinnable row, unless `--dev` (a dev build is for its builder's own bench
work); rows for the build that disagree; any file whose size, SHA-256 or
MD5 differs from the row, a name with a path, offsets that repeat or
overlap; an app that is not the row's (its SHA-256, project name, ELF hash,
code hash, chip); no MAC or no USB IDs at the board's keys, or a settings
chip type for another chip; a bench lock not held by `--role`. Without
`--check-only`, `--settings` and `--role` are both required.

Then, for the X2 only, if `canx2` is attached as SLCAN (netdev `canx2`, or
an `slcand` for it), it detaches it (shared/bench SPEC section 8; the
charge-interposer reviewer, 2026-11-13: no hand setup at the bench): `sudo
-n /usr/local/sbin/canctl slcan detach canx2`, its output in
`<log-dir>/canx2_detach.txt`, then the state polled for up to 5 s until
both signs are gone. canctl exiting non-zero, or `canx2` still attached,
refuses, with nothing written. The record's `canx2` entry has the state
before and after and canctl's exit; nothing re-attaches it.

The flasher then writes only the row's files, each at its own offset, with
no erase (I5: wican_test_images W10, the WiCAN's settings survive, rests on
it). It checks the files' MD5 again, auto-reset and the chip's type and MAC
before and after, and "Hash of data verified" for every file.

**At 0x0 the board's bootloader** (I5 as amended 2026-12-12, user;
shared/boards B8, B10). The row's file at 0x0, its build's own bootloader,
is checked like every file but not written. `flash_row.py` gives the
flasher the build's board (the boards.json key, which is its shared/boards
name), and the flasher writes that board's `bootloader.bin` from the same
checkout's `shared/boards` at 0x0, with the header's flash settings kept
(shared/bench README, "The board's bootloader"). A flash the flasher
reports ok without the board's bootloader written fails, exit 1. The
record's `bootloader` names the board, the row's file (`row_file_written`
false) and what the flasher wrote (`written`: board, path, size, sha256).
`--check-only` still checks the row's file at 0x0. Run the tool from a
checkout whose `shared/bench` has this flasher: from the shared tag that
holds this change on.

`--check-only` makes the row and file checks alone, with no lock,
settings, canx2 or board, and needs neither `--settings` nor `--role`:

    python3.13 -B shared/test_image_tools/flash_row.py <image> <build> \
      --check-only --log-dir <new folder outside this checkout>

The record is `<log-dir>/flash_row.json`, beside the flasher's logs. The
line printed before it, `FLASHED <x2 or wican> <image> <variant> build
<folder> app_sha256 <sha> (...)`, is what the release note carries for the
image (shared/bench SPEC section 8). Confirming the identity after the
flash is the consumer's (x2_test_images T10, wican_test_images W8): a
`verify_flash` against the row's files must use the board's bootloader in
place of the row's at 0x0.
