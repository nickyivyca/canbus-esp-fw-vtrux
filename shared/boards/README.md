# shared/boards/

The board layer: one ESP-IDF component per board, `shared/boards/<board>/`,
which a project takes at a pinned tag (port plan goal 5 and Layer 1).

| File | What |
|---|---|
| `SPEC.md` | The board layer's spec: the common rules (B1 to B12) and one section per board. |
| `VALIDATION.md` | Why each requirement is written as it is. |
| `VERIFICATION.md` | Test evidence that a tag's boards meet the spec, the tester's: from B9 on tag `2026.12.13`. |
| `wican_v3/` | The MeatPi WiCAN OBD, hardware v3 (SPEC section 2), from gen-inhibit's port step 1a. See `wican_v3/README.md`. |
| `x2/` | The Autosport Labs ESP32-CAN-X2 (SPEC section 3), from the charge interposer's port step 2a. See `x2/README.md`. |
| `wican_pro/` | The MeatPi WiCAN Pro (SPEC section 4), for the WiCAN jammer test image and gen-inhibit. See `wican_pro/README.md`. |
| `unit/` | Not a board: the unit test of the boards' `board.h` values. See `unit/README.md`. |

Each board's own
`README.md` records who owns each of its files (SPEC B7). `VERIFICATION.md`
is the tester's, written when there is code to test.

The spec and `VALIDATION.md` belong to the reviewers: each section is
drafted by the reviewer of the project that needs it and ruled by the user
in that reviewer's session.
