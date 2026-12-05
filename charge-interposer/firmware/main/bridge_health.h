// Spec 8.2's `bridge_ok`: health SINCE THE PREVIOUS STATUS FRAME.
//
// Separated from main.cpp because the interval rule is the whole of it and
// the rest of main.cpp cannot be compiled on a host. Pure, no Arduino, no
// ESP-IDF -- host_unit/test_bridge_health.cpp compiles this header
// directly.
//
// The flag is clear when, over the interval just ended, any of these
// happened:
//
//   * an RX queue overflowed on either port, or the emit list overflowed;
//   * either controller ENTERED bus-off. The edge, not the level: the
//     charger-side controller recovers by itself (spec 2, B-7c), so a
//     transient that begins and ends between two status frames is
//     invisible to a busOff() read. The vehicle side never recovers, so
//     its level stays set and keeps the flag clear (below);
//   * a bridged frame failed to reach the VEHICLE (added 2026-10-04). Once
//     the spec 2.2 counter became charger-only, a charger frame that never
//     reached the VCU was in no CAN field at all, and that is a
//     transparency failure. The board's own diagnostic frames -- the spec
//     8.1 mirrors and the 8.2 status frames -- do not count: they are not
//     bridged traffic, and a diagnostic that cannot be sent is already
//     visible by its own absence. That holds for the frames this board
//     fails to hand to the port (queue full, refused) and for the ones a
//     switch to listen-only holds;
//   * the vehicle-side controller reported a frame failed (twai_port T7,
//     `tx_failed`), bridged or the board's own: the port cannot tell them
//     apart (spec 8.2; user, 2026-12-04). With retries on, ESP-IDF v5.4.2
//     counts a failure only when the chip frees its transmit buffer with
//     the frame not sent (twai.c:186), which the source leaves possible
//     only at a bus-off; an abort reports the frame as sent.
//
// ...or the controllers did not both start, or one is bus-off right now.
//
// Every input is a monotonic counter compared against its value at the
// previous frame, so nothing has to be reset by the reader and a missed
// call cannot leave a latch set.
//
// UNRESOLVED, and it decides whether this flag means anything on a drive
// (raised by the review sessions, 2026-10-04). The bus-off input assumes a
// charger port with nothing acknowledging does NOT reach bus-off: the
// premise is that the MCP2515 goes error-passive at 128 and stops counting
// acknowledgement errors, so TEC never passes 255. DS20001801J does not
// say -- p47 section 6.7 gives the thresholds and defers every increment
// rule to "the CAN bus specification" -- so it is DEFERRED, not confirmed.
//
// If it is wrong, a silent charger segment cycles bus-off and recovers
// every 128 x 11 bit times, about 2.8 ms at 500 kbit/s. busOffEvents()
// would then climb all through every drive, when the Bel unit is offline
// anyway, and bridge_ok would read clear on every status frame of every
// journey -- a flag that is always false says nothing.
//
// The existing bench logs cannot settle it: all 5,324 `LOSS` lines read
// `chg(... off=0`, but the charger was acknowledging in every one of those
// runs, and busOff() is a level sampled about once a second against a
// 2.8 ms cycle, so it would read 0 almost every time regardless. The
// conformance run takes TEC, EFLG, the TXREQ bits AND busOffEvents()
// across a second of no-ACK transmission; this counter is its own cheapest
// witness. If the premise fails, the fix is a spec 8.2 question, not a
// code change to be made here.

#pragma once

#include <stdint.h>

namespace interposer {

class BridgeHealth {
 public:
  BridgeHealth()
      : prev_ovf_(0), prev_bus_off_events_(0), prev_veh_fail_(0),
        prev_veh_tx_failed_(0) {}

  // Call once per status frame. Returns the flag for THIS frame and moves
  // the baselines on. The counters are all "since boot" and monotonic;
  // starting them at 0 means the first frame's interval is "since boot",
  // which is correct for that one frame. veh_tx_failed is the vehicle
  // port's tx_failed (twai_port T7).
  bool sample(bool healthy, uint32_t ovf, uint32_t bus_off_events,
              uint32_t veh_bridge_fail, uint32_t veh_tx_failed,
              bool bus_off_now) {
    const bool ok = evaluate(healthy, ovf, bus_off_events, veh_bridge_fail,
                             veh_tx_failed, bus_off_now);
    prev_ovf_ = ovf;
    prev_bus_off_events_ = bus_off_events;
    prev_veh_fail_ = veh_bridge_fail;
    prev_veh_tx_failed_ = veh_tx_failed;
    return ok;
  }

  // The same flag for a report that is NOT a status frame, with the
  // baselines LEFT WHERE THEY ARE (reviewer, 2026-10-14).
  //
  // Spec 8.3's serial diag line is printed while the vehicle port is in
  // listen-only, where spec 2.3 forbids the frames. Calling sample() for a
  // line that is only printed would move the baselines and so NARROW the
  // interval the next actual frame covers: an overflow during listen-only
  // would be dropped from the frame that should have reported it, and
  // nothing in the output would say so -- the flag would simply read ok.
  // So a printed line reports "since the last FRAME", which is what the
  // flag means, and a long listen-only stretch keeps printing a cleared
  // flag until a frame actually carries it.
  bool peek(bool healthy, uint32_t ovf, uint32_t bus_off_events,
            uint32_t veh_bridge_fail, uint32_t veh_tx_failed,
            bool bus_off_now) const {
    return evaluate(healthy, ovf, bus_off_events, veh_bridge_fail,
                    veh_tx_failed, bus_off_now);
  }

 private:
  bool evaluate(bool healthy, uint32_t ovf, uint32_t bus_off_events,
                uint32_t veh_bridge_fail, uint32_t veh_tx_failed,
                bool bus_off_now) const {
    return healthy && !bus_off_now && ovf == prev_ovf_ &&
           bus_off_events == prev_bus_off_events_ &&
           veh_bridge_fail == prev_veh_fail_ &&
           veh_tx_failed == prev_veh_tx_failed_;
  }

  uint32_t prev_ovf_;
  uint32_t prev_bus_off_events_;
  uint32_t prev_veh_fail_;
  uint32_t prev_veh_tx_failed_;
};

}  // namespace interposer
