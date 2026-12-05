// The vehicle port: vtrux/twai_port on board port 0, registered with
// vtrux/can_port for that index (spec 2.4, port step 2b). It replaced this
// firmware's own TwaiPort (port_twai.cpp).
//
// The interposer's settings (spec 2.4), the same in every variant except
// the mode it installs in, the queue depths and the switch, which a bench
// variant may choose:
//   - the bridge (main.cpp): installed in normal mode, reaching listen-only
//     by the kept-driver switch (twai_port T14), so a switch discards no
//     queue; the frames the switch holds go to the bridge's hook with the
//     tags it sent them with (twai_port T17; held_frames.h). A bench
//     variant without the switch (selftest, diag) is installed in the mode
//     given, and a mode change there is a teardown and a reinstall
//     (twai_port T4);
//   - bus-off recovery never (spec 2, B-7c; user, 2026-12-04): a bus-off
//     lasts until the board restarts, and the bridge requests no mode
//     switch while the port is bus-off (vehicle_mode.h);
//   - remote (RTR) frames dropped (spec 2);
//   - every identifier accepted in hardware;
//   - 500 kbit/s;
//   - an install that fails at any step, its alert setup included, is
//     reported, never a restart, and the caller treats it as a failed start
//     (2.1, B-7d);
//   - no pre-teardown or install hook.

#pragma once

#include <stdint.h>

#include "can_port.h"    // the shared component's: vtrux/can_port
#include "twai_port.h"   // the shared component's: vtrux/twai_port

namespace interposer {

// The vehicle side's can_port index and board port (board_ports.h).
static const int VEHICLE_PORT = 0;

// Spec 2.4's queue depths for the bridge.
static const uint32_t VEHICLE_RX_QUEUE = 64;
static const uint32_t VEHICLE_TX_QUEUE = 32;

// twai_port_setup() with the settings above, then twai_port registered as
// can_port's backend for VEHICLE_PORT. Nothing is installed: the caller
// brings the port up (PortView::begin, can_port_up). Once per boot. False
// if either step refused; with `kept_switch`, twai_port_setup() refuses on
// a chip whose register file is not measured for the switch (twai_port
// T14, T19).
//
// `kept_switch` chooses the kept-driver switch (twai_port T14), with
// `on_held` called for each frame a switch to listen-only holds (T17), from
// the task that asked for the switch. `install_mode` must then be normal.
bool vehicleSetup(can_port_mode_t install_mode,
                  uint32_t rx_queue = VEHICLE_RX_QUEUE,
                  uint32_t tx_queue = VEHICLE_TX_QUEUE,
                  bool kept_switch = false,
                  twai_port_discard_fn on_held = nullptr,
                  void* hook_ctx = nullptr);

// Enqueue one frame toward the vehicle with a tag the kept-driver switch
// hands back if it holds the frame (twai_port_send_tagged, T17). Enqueue
// only, as PortView::send: false means not queued, and the port has
// counted it (tx_dropped or tx_refused, T7).
bool vehicleSendTagged(uint32_t id, bool ext, const uint8_t* data,
                       uint8_t len, uint32_t tag);

}  // namespace interposer
