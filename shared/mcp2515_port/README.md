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
| `include/mcp2515_port.h`, `mcp2515_port.c` | the port (M2 to M11, M13): setup from the project's choices and the board's SPI CAN port, bring-up and teardown (the teardown's abort first, M4), mode changes, send into the transmit ring, receive, the service pass (receive order, the load rule of M7 for errata DS80000179H item 1, so frames leave in load order, the age bound and the abort's resolve time, the error flags), the status and its counters, can_port's view of a status already read (`mcp2515_port_can_status()`, no SPI transaction, so a caller gets both forms from one read), and the can_port backend table `mcp2515_port_ops`. One instance, on `spi_master` and GPIO, one instruction per `spi_device_polling_transmit()`. Made from the charge interposer's `port_mcp2515.cpp` (`charge-interposer/main` 843558ae) and `shared/x2_test_images/slcan_spi`'s `mcp2515.c`. The bench diagnostics (M14), the completion-order witness and the transmit trace, are compiled only under their build switches `MCP2515_PORT_ORDER_WITNESS` and `MCP2515_PORT_TX_TRACE` |
| `mcp2515_port_restart.c` | M12, the restart stop, in IRAM: on the S3 the other core stalled first unless stalled already, then, for the port set up in this boot, the SPI pins taken at register level with CS high first, READ STATUS, ABAT by one BIT MODIFY and CANCTRL read back, bit-banged. `vtrux/can_port` calls it for an SPI port (C7) |
| `mcp2515_port_priv.h` | between the two: setup hands the restart stop the pins of the port it set up |
| `CMakeLists.txt`, `idf_component.yml` | the component; the board found by its `include/board_pins.h`, as `vtrux/twai_port` does; the two build switches |
| `unit/` | the unit tests and their mutants (`unit/README.md`) |
| `test/` | the one host fake of the MCP2515 (M14), its own tests and mutants, and the port's cases on it; `test/README.md` |
| `vtrux_checks.json` | the component's build-switch table (`shared/tools` R20) |
| `VERIFICATION.md` | the test evidence that a commit meets the spec, the tester's |
| `test_app/` | the chip's conformance measurement on the board, with the internal loopback check (M14); `test_app/README.md` |

The implementor adds the code, and the tester adds `test/`, `test_app/` and
`VERIFICATION.md`; each adds its rows here.

## Who owns which file (SPEC M14)

| File | Owner |
|---|---|
| `SPEC.md`, `VALIDATION.md`, `README.md`'s ownership table | the reviewers (drafted by the reviewer of the project that needs the change) |
| the port's code, its `CMakeLists.txt` and `idf_component.yml`, `unit/` | the implementor of the project that needs the change |
| `test/` (the host fake and its tests), `test_app/`, `VERIFICATION.md`, the build-switch table | the tester of the project that needs the change |
