// Spec 2.3 and spec 2 (B-7c): whether the bridge asks the vehicle port for
// a mode switch.
//
// The core decides the mode the port should be in (machine.h,
// vehicleListenOnly()); applyVehicleMode() in main.cpp asks twai_port for a
// switch only when this says so. A vehicle-side bus-off stays until the
// board restarts (spec 2, B-7c; user, 2026-12-04): the port is set up never
// to recover (vehicle_port.cpp, twai_port T2), and the board requests no
// mode switch while the port is bus-off, because a switch can reinstall the
// driver (a fallback's teardown and install, twai_port T14, or the install
// of a port that is down) and so recover it.
//
// Pure, no Arduino, no ESP-IDF: host_unit/test_vehicle_mode.cpp compiles
// this header directly.

#pragma once

namespace interposer {

// True if the bridge asks for a switch: the port's recorded mode is not
// the one the core wants, and the port is not bus-off. `want_listen` is the
// core's wish, `port_listen` the mode the port records, `bus_off` the
// port's bus-off level.
inline bool vehicleSwitchWanted(bool want_listen, bool port_listen,
                                bool bus_off) {
  if (want_listen == port_listen) return false;
  return !bus_off;
}

}  // namespace interposer
