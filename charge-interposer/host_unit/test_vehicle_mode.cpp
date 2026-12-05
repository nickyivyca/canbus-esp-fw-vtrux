// Spec 2.3 and spec 2 (B-7c): when the bridge asks the vehicle port for a
// mode switch (vehicle_mode.h), on the host.
//
// The claims: a switch is asked for only when the port's recorded mode is
// not the one the core wants; and never while the vehicle port is bus-off,
// in either direction, because a switch can reinstall the driver and so
// recover it (user, 2026-12-04).
//
// Build and run: host_unit/run.sh.

#include <cstdio>

#include "vehicle_mode.h"

using namespace interposer;

static int failures = 0;

static void check(bool cond, const char* what) {
  if (!cond) {
    std::printf("FAIL  %s\n", what);
    failures++;
  } else {
    std::printf("  ok  %s\n", what);
  }
}

int main() {
  // vehicleSwitchWanted(want_listen, port_listen, bus_off)
  check(vehicleSwitchWanted(true, false, false),
        "core wants listen-only, port in normal, not bus-off: switch");
  check(vehicleSwitchWanted(false, true, false),
        "core wants normal, port in listen-only, not bus-off: switch");
  check(!vehicleSwitchWanted(true, true, false),
        "both listen-only: no switch");
  check(!vehicleSwitchWanted(false, false, false),
        "both normal: no switch");
  check(!vehicleSwitchWanted(true, false, true),
        "B-7c: core wants listen-only, port in normal and bus-off: no switch");
  check(!vehicleSwitchWanted(false, true, true),
        "B-7c: core wants normal, port in listen-only and bus-off: no switch");
  check(!vehicleSwitchWanted(true, true, true),
        "bus-off and both listen-only: no switch");
  check(!vehicleSwitchWanted(false, false, true),
        "bus-off and both normal: no switch");
  // The bus-off episode as the bridge sees it: the core's wish flips to
  // listen-only 2 s after the last charger frame (2.3) while the port is
  // bus-off, and stays unmet for every pass until the board restarts.
  {
    unsigned asked = 0;
    for (int pass = 0; pass < 1000; pass++) {
      if (vehicleSwitchWanted(true, false, true)) asked++;
    }
    check(asked == 0, "1,000 passes bus-off with the wish unmet: none asks");
  }
  if (failures) {
    std::printf("FAIL: %d check(s) failed\n", failures);
    return 1;
  }
  std::printf("PASS: test_vehicle_mode\n");
  return 0;
}
