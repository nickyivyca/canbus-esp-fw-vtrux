/*
 * Between mcp2515_port.c and mcp2515_port_restart.c only: setup hands the
 * restart stop (M12) the pins of the port it set up, so that the stop, which
 * cannot call the board (shared/boards B5 makes only board_can_ports() and
 * board_can_kind() safe on the restart path), knows them.
 */
#ifndef MCP2515_PORT_PRIV_H
#define MCP2515_PORT_PRIV_H

/* Called once, at the end of a setup that succeeded. The stop acts only
 * after it, and only for `board_port`. */
void mcp2515_port_restart_arm(int board_port, int cs, int sck, int miso, int mosi);

#endif
