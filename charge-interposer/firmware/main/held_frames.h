// The frames the vehicle port holds at a switch to listen-only, sorted by
// the tag the bridge sent them with (spec 2.4; twai_port T17).
//
// The bridge sends every bridged frame toward the vehicle with
// VEHICLE_TAG_BRIDGED, through twai_port_send_tagged(), and the board's own
// frames (the 8.2 status frames and the 8.1 mirrors) untagged, which the
// port hands back as tag 0. At a kept-driver switch to listen-only the port
// removes the frames it still holds and passes each one, with its tag, to
// the project's switch_discard hook. main.cpp's hook calls held() for each.
//
// Spec 2.4 (user, 2026-11-28): each bridged frame held counts as a bridged
// frame that failed to reach the vehicle (8.2), so it clears bridge_ok for
// its interval; the board's own diagnostic frames do not count. Any tag
// other than VEHICLE_TAG_BRIDGED counts as the board's own: the bridge
// gives no other tag, and a frame counted as bridged that was not would
// clear bridge_ok for nothing.
//
// Pure, so host_unit/ compiles it.

#pragma once

#include <stdint.h>

namespace interposer {

// The tags the bridge sends with (twai_port_send_tagged). 0 is what an
// untagged twai_port_send() is handed back as.
static const uint32_t VEHICLE_TAG_OWN = 0;
static const uint32_t VEHICLE_TAG_BRIDGED = 1;

class HeldFrames {
 public:
  HeldFrames() : bridged_(0), own_(0) {}

  // One frame the switch held, with the tag it was sent with. True if it
  // counts as a bridged frame that failed to reach the vehicle (8.2).
  bool held(uint32_t tag) {
    if (tag == VEHICLE_TAG_BRIDGED) {
      bridged_++;
      return true;
    }
    own_++;
    return false;
  }

  // Since boot: for the serial line (8.3).
  uint32_t bridged() const { return bridged_; }
  uint32_t own() const { return own_; }

 private:
  uint32_t bridged_;
  uint32_t own_;
};

}  // namespace interposer
