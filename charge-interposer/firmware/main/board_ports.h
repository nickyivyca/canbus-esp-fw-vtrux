// The X2's two CAN ports as this firmware wires them, asked of the board
// layer (shared/boards SPEC B5, section 3) rather than spelled out as pin
// constants. Every *_main.cpp takes its pins from here.
//
//   vehicle side: board port 0, the S3's TWAI          -> vtrux/twai_port
//                 (vtrux/twai_port takes these pins from the board itself,
//                 B5; vehiclePins() is the firmware's check that the board
//                 has the port)
//   charger side: board port 1, the MCP2515 on SPI     -> vtrux/mcp2515_port
//                 (vtrux/mcp2515_port takes its SPI host, pins and crystal
//                 from the board itself, B5, and its setup refuses a port
//                 that is not an MCP2515 with a 16 MHz crystal, M2;
//                 charger_port.h)
//
// The values are the board's. A board whose answer does not match makes
// that side's ok false, and the caller treats the port as not started,
// never as started on other pins.

#ifndef INTERPOSER_BOARD_PORTS_H
#define INTERPOSER_BOARD_PORTS_H

#include <stdint.h>

#include "board.h"

namespace interposer {

static const int BOARD_PORT_VEHICLE = 0;
static const int BOARD_PORT_CHARGER = 1;

struct VehiclePins {
  bool ok;
  int tx;
  int rx;
};

inline VehiclePins vehiclePins() {
  board_twai_pins_t p = {};
  const bool ok = board_twai_pins(BOARD_PORT_VEHICLE, &p) == ESP_OK;
  return VehiclePins{ok, ok ? (int)p.tx : -1, ok ? (int)p.rx : -1};
}

}  // namespace interposer

#endif  // INTERPOSER_BOARD_PORTS_H
