# shared/boards/unit/

The board layer's unit test (the implementor's, as each board's `board.h` is:
SPEC B7). A self-check, not verification. This folder is not a board.

| File | What |
|---|---|
| `test_board_h.py` | the compile-time values of each board's `include/board.h`: the core constants (B12) in an image with one core and with two, the supply voltage input's unit, channel and ratio, and the WiCANs' per-model values (B5, sections 2 to 4), each header compiled on the host in C and in C++. `--mutants` is its can-fail, 10 edits of copies of the headers, each of which must fail. `python3.13 -B shared/boards/unit/test_board_h.py [--mutants]` from the repo root; its build goes in `scratch/boards-unit/<pid>/`, removed when it ends. |
