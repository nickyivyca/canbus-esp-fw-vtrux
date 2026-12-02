# shared/mcp2515_port/

The driver for an MCP2515 CAN controller on SPI, as one ESP-IDF component,
`vtrux/mcp2515_port` (`SPEC.md` M1), behind `shared/can_port`. The charge
interposer adopts it in its port stage (b) for its charger port.

The spec and `VALIDATION.md` belong to the reviewers: a change is drafted by
the reviewer of the project that needs it and ruled by the user in that
reviewer's session. `VERIFICATION.md` is the tester's, written when there is
code to test.

## Files

| File | What |
|---|---|
| `SPEC.md`, `VALIDATION.md` | the spec, and why each requirement is worded as it is |
| `test/` | the one host fake of the MCP2515 (M14), its own tests and mutants; `test/README.md` |
| `test_app/` | the chip's conformance measurement on the board, with the internal loopback check (M14); `test_app/README.md` |

The implementor adds the code, and the tester adds `test/`, `test_app/` and
`VERIFICATION.md`; each adds its rows here.

## Who owns which file (SPEC M14)

| File | Owner |
|---|---|
| `SPEC.md`, `VALIDATION.md`, `README.md`'s ownership table | the reviewers (drafted by the reviewer of the project that needs the change) |
| the port's code, its `CMakeLists.txt` and `idf_component.yml`, `unit/` | the implementor of the project that needs the change |
| `test/` (the host fake and its tests), `test_app/`, `VERIFICATION.md`, the build-switch table | the tester of the project that needs the change |
