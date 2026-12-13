# Test image tools: specification

Approved by the user 2026-12-05, in the charge-interposer reviewer's
session, which drafted it; read by the gen-inhibit reviewer before merge
(AGENTS.md "Shared code"). The user ruled the same day that the tools in
`shared/x2_test_images/tools/` move here, so that the WiCAN test images use
the same tools rather than a copy. I5 amended 2026-12-12 (user, in the
same session) for the one bootloader per board of `shared/boards` B8 to
B11.

## 1. Scope

- **I1. One set of tools for every shared test image.** The component
  holds the tools that archive, check and flash the images in
  `shared/x2_test_images/` and `shared/wican_test_images/`. They were
  `shared/x2_test_images/tools/` until 2026-12-05 (user). It holds no
  image.
- **I2. The board comes from the image.** Each image folder's json names
  the board of each build: one board for the whole folder, or one per
  variant where the folder builds for more than one board
  (`shared/wican_test_images` W1). The tools judge a build's board from its
  project name, and refuse a project name that the json does not map to a
  board (amended 2026-12-10, user). The board selects the archive folder,
  the port and any step the board needs before a flash. Board data lives
  in this component, one entry per board:
  - **X2:** the X2's port, resolved by its USB identifiers
    (`shared/bench` DEVICES-SPEC S1), with the `canx2` detach first, as
    before the move;
  - **WiCAN OBD** (`wican_v3`): its port, resolved by its USB identifiers,
    as `shared/wican_test_images` W9 says;
  - **WiCAN Pro** (`wican_pro`): the port of its CH342F bridge, resolved by
    the CH342F's USB identifiers, as W9 says (2026-12-10, user).

  An image with no board, or a board with no entry, is refused before
  anything runs.

## 2. What each tool does

- **I3. Archive** carries out the image component's build rules
  (`x2_test_images` T6 and T7, `wican_test_images` W6 and W7). It builds
  through `shared/tools`, its IDF environment check first, and appends the
  manifest row. Only a build from a shared tag's read-only checkout with a
  clean tree is marked pinnable. Rows are appended, never replaced. The X2
  archive stays as it was before the move: the folder
  `x2_test_images/<image>/builds/<16 hex>`, `manifest.jsonl`, schema 1 and
  its row fields. The board key is read from the image's json and is not
  written into the row. gen-inhibit's `x2_flash_custody.py` reads these rows
  and refuses any row that is not schema 1 (gen-inhibit reviewer,
  2026-12-05). A WiCAN image's archive uses the same layout under
  `wican_test_images/<image>/builds/`.
- **I4. Image check** checks a build against its image's json: the checks
  the image component's SPEC asks of that image.
- **I5. Flash** goes through the shared flasher (`shared/bench`), to the
  board's own port only, never another board's. It writes the files of
  the row, each at its own offset, except at `0x0`. There it writes the
  board's bootloader from `shared/boards` (B10) in place of the row's
  bootloader (user, 2026-12-12). It never erases the whole chip and
  never writes outside those files, because `wican_test_images` W10 (the
  WiCAN's settings survive) rests on it (gen-inhibit reviewer,
  2026-12-05). Who may flash under a hand take is `shared/bench` SPEC
  section 8's.

## 3. Changes

- **I6. The tools never change an image's built bytes.** At the move, each
  X2 image built from the new tag has the same bytes as its pinned build.
- **I7. Owners.** The testers own the tools. A change goes on a
  `shared/test_image_tools/<topic>` branch, made by the tester of the
  project that needs it. That project's reviewer merges it, and the other
  reviewer reads it first.
- **I8. Tests.** `test_tools` covers each board's path, with a mutant that
  sends one board's image down another board's path.
