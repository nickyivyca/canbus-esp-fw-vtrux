// Spec 2.4's frames held at a switch to listen-only (held_frames.h), on the
// host.
//
// The claims: a frame held with the bridge's tag counts as a bridged frame
// that failed to reach the vehicle (8.2), and one held with any other tag,
// the untagged 0 of the board's own frames included, counts as the board's
// own and does not; each frame counts once, in one tally only.
//
// Build and run: host_unit/run.sh.

#include <cstdio>

#include "held_frames.h"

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
  {
    HeldFrames h;
    check(h.bridged() == 0 && h.own() == 0, "nothing held: both tallies 0");
  }
  {
    HeldFrames h;
    check(VEHICLE_TAG_BRIDGED != VEHICLE_TAG_OWN,
          "the bridged tag is not the untagged 0");
    check(VEHICLE_TAG_OWN == 0, "the board's own frames are the untagged 0");
    check(h.held(VEHICLE_TAG_BRIDGED),
          "a bridged frame held counts as failed to reach the vehicle");
    check(h.bridged() == 1 && h.own() == 0,
          "a bridged frame held: in the bridged tally only");
    check(!h.held(VEHICLE_TAG_OWN),
          "the board's own frame held does not count as a bridged failure");
    check(h.bridged() == 1 && h.own() == 1,
          "the board's own frame held: in the own tally only");
  }
  {
    HeldFrames h;
    check(!h.held(7u), "an unknown tag is not counted as bridged");
    check(!h.held(0xFFFFFFFFu), "the largest tag is not counted as bridged");
    check(h.bridged() == 0 && h.own() == 2,
          "unknown tags go to the own tally");
  }
  {
    // One switch's worth: the head and a full queue (twai_port's most,
    // tx_queue_len + 1 = 33 for the bridge), mixed.
    HeldFrames h;
    uint32_t said_bridged = 0;
    for (int i = 0; i < 33; i++) {
      if (h.held(i % 3 == 0 ? VEHICLE_TAG_OWN : VEHICLE_TAG_BRIDGED)) {
        said_bridged++;
      }
    }
    check(h.bridged() == 22 && h.own() == 11,
          "33 frames, 11 own and 22 bridged: each counted once");
    check(said_bridged == h.bridged(),
          "held() says bridged exactly for the frames it tallies as bridged");
  }
  if (failures) {
    std::printf("FAIL: %d check(s) failed\n", failures);
    return 1;
  }
  std::printf("PASS: test_held_frames\n");
  return 0;
}
