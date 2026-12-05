// A port the shared vtrux/can_port has a backend for, as the bridge sees it
// (bridge_port.h's CanPort), by its port index (spec 2.4, port step 2b).
//
// The vehicle side is board port 0, with vtrux/twai_port registered as its
// backend (vehicle_port.h); the charger side is board port 1, with the
// shared vtrux/mcp2515_port as its backend (charger_port.h). Every call
// here goes through can_port by index, never to the driver directly, so the
// bridge reaches a port the way can_port says ports are reached; what is
// TWAI-only (the mode switch, the alert poll of the power-up round) main.cpp
// asks of twai_port itself, and spec 2.2's charger counters it reads from
// the MCP2515 driver (spec 2.4).
//
// A CLOCK FOR A BACKEND THAT NEEDS ONE. can_port's service takes no time,
// and the MCP2515 driver ages its queue against the time its service pass
// is given (spec 2.2). A view made with a clock hook calls it with the
// pass's t_ms just before can_port_service(), so that backend gets the
// caller's instant.
//
// ONE STATUS READ PER PASS. Each service() ends with one status read, kept
// as the pass's snapshot, and every counter below reads that snapshot: the
// MCP2515's status read costs an SPI transaction (it reads TEC and REC from
// the chip), so the bridge does not pay one per counter (the
// charge-interposer reviewer, 2026-12-02). A view made with a status hook
// takes its snapshot through the hook, not can_port_status(): the charger's
// (charger_port.h) reads mcp2515_port once and keeps that read for spec
// 2.2's counters too. Before the first pass every counter reads 0. status()
// is a fresh read, for the few callers that need one now.
//
// WHICH COUNTER FEEDS WHAT is decided here and in main.cpp, not by the port
// (spec 2.4): the port counts every frame it loses or discards, the
// interposer only bridged ones. From the vehicle port's status read
// (twai_port T7):
//
//   rxDropped()     rx_lost: the receive queue full and the FIFO overrun.
//                   Its third part, the frames waiting when the restart
//                   after bus-off recovery reset the queue
//                   (rx_lost_restart, D3), stays 0: the vehicle port never
//                   recovers (spec 2, B-7c; vehicle_port.h);
//   txDropped()     tx_dropped + tx_refused: sends refused with the queue
//                   full, and for any other reason, the port down included
//                   (D2);
//   busErrors()     bus_errors, the driver's own count, one per error (D1);
//   busOff()        bus_off, the level; busOffEvents() bus_off_entries,
//                   once per episode;
//   snapshot().tx_failed  the transmissions the controller reported
//                   failed, bridged or the board's own, which clear
//                   bridge_ok (spec 8.2; user, 2026-12-04; main.cpp).
//
// The frames a teardown discards (tx_discarded_teardown,
// rx_discarded_teardown) feed nothing (D6, spec 12's 2.3 entry). The
// charger port's status read gives the same fields (mcp2515_port M9):
// rx_lost is its ring full plus the chip's overruns, these one per buffer
// per service pass, so rx_lost_is_bound is set; tx_pending holds the ring
// and the busy transmit buffers; tec and rec are read from the chip, one
// SPI instruction per status read.

#pragma once

#include <stdint.h>

#include "bridge_port.h"
#include "can_port.h"   // the shared component's: vtrux/can_port

namespace interposer {

class PortView : public CanPort {
 public:
  // A status hook: one status read of port `index` into `out`, as
  // can_port_status() gives it.
  typedef esp_err_t (*StatusRead)(int index, can_port_status_t* out);

  // `clock`, if given, is called with each service pass's t_ms before the
  // backend's service; `read`, if given, takes each pass's snapshot (above).
  explicit PortView(int index, void (*clock)(uint32_t) = nullptr,
                    StatusRead read = nullptr)
      : index_(index), clock_(clock), read_(read), last_ms_(0), snap_() {}

  // Brings the port up through its backend (can_port_up). The bit rate is
  // the backend's own setting, given at its setup (vehicle_port.h: 500
  // kbit/s, spec 2.4); the only rate this firmware uses is 500000, so any
  // other is refused here rather than silently run at the backend's.
  bool begin(uint32_t bitrate) override;

  // One frame if the backend has one waiting, never waiting for one. Its
  // t_ms is the time of the last service() pass, as before port step 2b.
  // Remote frames never arrive: the backend drops them (spec 2).
  bool receive(RxFrame& out) override;

  // Enqueue only (can_port C2): false means not queued, and the backend has
  // counted it.
  bool send(uint32_t id, bool ext, const uint8_t* data, uint8_t len) override;

  // The backend's service pass (can_port_service), non-blocking, then the
  // pass's status snapshot (above); t_ms is kept for the frames received
  // until the next pass.
  void service(uint32_t t_ms) override;

  // From the last pass's snapshot.
  uint32_t rxCount() const override { return snap_.rx_frames; }
  uint32_t txCount() const override { return snap_.tx_frames; }
  uint32_t rxDropped() const override { return snap_.rx_lost; }
  uint32_t txDropped() const override {
    return snap_.tx_dropped + snap_.tx_refused;
  }
  uint32_t busErrors() const override { return snap_.bus_errors; }
  bool busOff() const override { return snap_.bus_off; }
  uint32_t busOffEvents() const override { return snap_.bus_off_entries; }
  const char* name() const override { return can_port_name(index_); }

  // The last pass's snapshot, whole.
  const can_port_status_t& snapshot() const { return snap_; }

  // A fresh status read through can_port_status() (twai_port T7): neither
  // the snapshot nor the hook, so it changes neither. A port with no
  // backend reads all zeros, DOWN.
  can_port_status_t status() const;

  int index() const { return index_; }

 private:
  int index_;
  void (*clock_)(uint32_t);
  StatusRead read_;
  uint32_t last_ms_;
  can_port_status_t snap_;
};

}  // namespace interposer
