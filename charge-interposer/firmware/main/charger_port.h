// The charger port: vtrux/mcp2515_port on board port 1, registered with
// vtrux/can_port for that index (spec 2.4, port stage (b)). It replaced
// this firmware's own MCP2515 driver (port_mcp2515.cpp) and its can_port
// glue (charger_port.cpp).
//
// The interposer's settings, the same in every variant except the mode,
// which a bench variant may choose:
//   - the board's SPI CAN port 1 (shared/boards B5): its SPI host, pins and
//     crystal are the board's, looked up by mcp2515_port_setup();
//   - the SPI clock 10 MHz, the chip's highest (mcp2515_port M2), as the
//     old driver ran it;
//   - 500 kbit/s;
//   - rings of 64 frames each way;
//   - spec 2.2's age bound, 100 ms from the send (mcp2515_port M8);
//   - remote (RTR) frames dropped (spec 2), as the old driver dropped them.
//
// WHAT GOES THROUGH can_port AND WHAT DOES NOT. The bridge moves charger
// frames through can_port by the port's index (port_view.h), as it does
// the vehicle side's, and reads the port's general figures there. Spec
// 2.2's counters are read from mcp2515_port's own status (spec 2.4):
// tx_dropped + tx_refused, tx_failed and tx_aged, disjoint (mcp2515_port
// M8; charger_tx_failures.h). So are the driver's own figures on the serial
// LOSS line (late, unexplained, the rings) and in the witness dump.
//
// ONE STATUS READ PER PASS (port_view.h). The charger's view takes its
// pass snapshot through chargerRead(): one mcp2515_port_status(), kept
// whole as chargerSnapshot() for the figures above, and given to the view
// in can_port's form by mcp2515_port_can_status(), which reads nothing
// more. Each status read costs one SPI transaction (TEC and REC).

#pragma once

#include <stdint.h>

#include "can_port.h"       // the shared component's: vtrux/can_port
#include "mcp2515_port.h"   // the shared component's: vtrux/mcp2515_port

namespace interposer {

// The charger side's can_port index and board port (board_ports.h).
static const int CHARGER_PORT = 1;

// Spec 2.2's age bound.
static const uint32_t CHARGER_TX_MAX_AGE_MS = 100;

// mcp2515_port registered as can_port's backend for CHARGER_PORT, then
// mcp2515_port_setup() with the settings above in `mode`. Nothing is
// brought up: the caller does that (PortView::begin, can_port_up). Once per
// boot, before anything else calls the port.
//
// REGISTERED EVEN IF THE SETUP FAILS. Registering touches no hardware, and
// a send to a port that was never set up still reaches mcp2515_port, which
// counts it in tx_refused (mcp2515_port M5), a spec 2.2 tally. False if
// either step refused.
inline bool chargerSetup(mcp2515_port_mode_t mode) {
  const bool reg =
      can_port_register(CHARGER_PORT, &mcp2515_port_ops, nullptr) == ESP_OK;
  mcp2515_port_config_t c;
  mcp2515_port_config_defaults(&c);
  c.board_port = CHARGER_PORT;
  c.spi_hz = MCP2515_PORT_SPI_HZ_MAX;
  c.bitrate = 500000u;
  c.mode = mode;
  c.rx_ring_len = 64;
  c.tx_ring_len = 64;
  c.tx_max_age_ms = CHARGER_TX_MAX_AGE_MS;
  c.drop_rtr = true;
  return mcp2515_port_setup(&c) == ESP_OK && reg;
}

// The last pass's status read of the charger port (mcp2515_port M9), as
// chargerRead() took it. All zeros before the first pass.
inline mcp2515_port_status_t charger_snapshot = {};

inline const mcp2515_port_status_t& chargerSnapshot() {
  return charger_snapshot;
}

// The charger view's status hook (PortView::StatusRead): one status read,
// kept in charger_snapshot, and the same read in can_port's form.
inline esp_err_t chargerRead(int index, can_port_status_t* out) {
  (void)index;
  const esp_err_t err = mcp2515_port_status(&charger_snapshot);
  if (err != ESP_OK) return err;
  return mcp2515_port_can_status(&charger_snapshot, out);
}

// A fresh status read of the charger port, not the snapshot, for a caller
// with no service passes of its own (selftest, diag).
inline mcp2515_port_status_t chargerStatus() {
  mcp2515_port_status_t s;
  (void)mcp2515_port_status(&s);
  return s;
}

}  // namespace interposer
