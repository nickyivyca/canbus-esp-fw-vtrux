// The MCP2515 fake as the host_bridge tests read and drive it: a thin C++
// view of shared/mcp2515_port/test (the one host fake of the MCP2515,
// mcp2515_port M14), with the names this folder's own chip model had, so
// the tests' cases did not change with the model (tester, 2026-12-02, the
// charger port's adoption). It holds no chip state of its own: every call
// is the shared fake's, but receiveErrorsInjected(), which counts this
// view's own injectReceiveErrors() calls, and wire(), which keeps the
// shared fake's wire log in the old model's form.
//
// Header-only. hostclock::powerOn() (host_clock.h) powers the chip on; a
// test makes one ChipView after it.

#pragma once

#include <stdint.h>

#include <vector>

#include "host_clock.h"
#include "test/mcp2515_fake.h"

namespace mcpfake {

// The shared fake's frame (id, data, len, ext, rtr).
typedef mcp_fake_frame_t CanFrame;

// One transmit outcome on the charger wire, in the old model's form: the
// final attempt of a buffer's frame (sent, or failed and given up), or a
// frame aborted before it started. The shared fake logs every attempt,
// retries included; a retry is left out here, as the old model did not log
// it.
struct WireEvent {
  uint64_t t_us;         // the attempt's end
  uint8_t buffer;        // 0-2
  CanFrame frame;        // what went on the wire (the snapshot at SOF)
  bool delivered;        // reached the wire and was acknowledged
  bool aborted_in_time;  // TXREQ cleared BEFORE transmission started
};

// CANSTAT's mode field, as mcp_fake_mode() reads it (OPMOD: 0x00 normal,
// 0x80 configuration).
static const uint8_t MODE_NORMAL_OPMOD = 0x00;

class ChipView {
 public:
  // ---- the clock -------------------------------------------------------
  uint64_t micros() const { return mcp_fake_now_us(); }
  uint32_t millis() const { return (uint32_t)(mcp_fake_now_us() / 1000u); }
  void advance(uint64_t us) { hostclock::advance(us); }

  // ---- the segment -----------------------------------------------------
  void setAcknowledged(bool yes) { mcp_fake_set_acknowledged(yes); }
  void setBusErrors(bool yes) { mcp_fake_set_bus_errors(yes); }
  void injectReceiveErrors(uint32_t n) {
    rx_errors_injected_ += n;
    mcp_fake_inject_receive_errors(n);
  }
  uint32_t receiveErrorsInjected() const { return rx_errors_injected_; }
  void deliverFrame(const CanFrame& f) { mcp_fake_deliver(&f); }
  // Every mode request refused (all REQOP values): the bring-up never
  // reaches its mode, a failed start.
  void setRefuseModeChange(bool yes) { mcp_fake_set_refuse_modes(yes ? 0xFF : 0x00); }

  // ---- receive ---------------------------------------------------------
  bool rxFull(int n) const { return mcp_fake_rx_full(n); }
  void deliverWhenFreed(int n, const CanFrame& f) { mcp_fake_deliver_when_freed(n, &f); }
  bool firedWhenFreed(int n) const { return mcp_fake_fired_when_freed(n); }
  bool otherFullWhenFired(int n) const { return mcp_fake_other_full_when_fired(n); }
  uint32_t firedSeq(int n) const { return mcp_fake_fired_seq(n); }
  void deliverDuringRead(int n, const CanFrame& f) { mcp_fake_deliver_during_read(n, &f); }
  bool firedDuringRead() const { return mcp_fake_fired_during_read(); }
  bool otherFullBeforeMid() const { return mcp_fake_other_full_before_mid(); }
  bool otherFullAfterMid() const { return mcp_fake_other_full_after_mid(); }
  void injectRxOverrun(bool rxb1) { mcp_fake_inject_rx_overrun_flag(rxb1); }
  // READ RX instructions of a full buffer
  uint32_t rxReads() const { return mcp_fake_rx_reads(); }
  // Frames that arrived with both receive buffers full (each sets an
  // overflow flag), and of those the ones held and later written into a
  // freed buffer (the message assembly buffer, MAB; the fake's default
  // overflow choice, KEEP_NEWEST, silicon for one frame). Lost for good:
  // rxOverflowCount() - mabTransfers(), or rxLost().
  uint32_t rxOverflowCount() const { return mcp_fake_rx_overflow_events(); }
  uint32_t mabTransfers() const { return mcp_fake_rx_held_stored(); }
  uint32_t rxLost() const { return mcp_fake_rx_lost(); }

  // ---- transmit --------------------------------------------------------
  // TXREQ 0 -> 1 edges: frames handed to the chip to send
  uint32_t txRequests() const { return mcp_fake_tx_requests(); }
  bool txLoaded(int n) const { return mcp_fake_tx_req(n); }
  uint32_t txFrameId(int n) const { return mcp_fake_tx_frame(n).id; }
  uint8_t txFrameByte0(int n) const { return mcp_fake_tx_frame(n).data[0]; }
  uint32_t sameIdCoresident() const { return mcp_fake_same_id_coresident(); }
  // M7's load rule (errata DS80000179H item 1): TXREQ set on a buffer while
  // a lower-numbered one is not free; the rule keeps it 0
  uint32_t requestsAbovePending() const {
    return mcp_fake_requests_above_pending();
  }
  void setTiebreak(mcp_fake_tiebreak_t t) { mcp_fake_set_tiebreak(t); }
  uint32_t delivered() const { return mcp_fake_delivered(); }

  // ---- error state -----------------------------------------------------
  bool busOff() const { return mcp_fake_bus_off(); }
  uint32_t busOffEntries() const { return mcp_fake_bus_off_entries(); }
  uint8_t mode() const { return mcp_fake_mode(); }

  // ---- the wire --------------------------------------------------------
  const std::vector<WireEvent>& wire() const {
    const size_t n = mcp_fake_wire_count();
    for (; seen_ < n; seen_++) {
      const mcp_fake_wire_t* w = mcp_fake_wire(seen_);
      const bool aborted = w->outcome == MCP_FAKE_TX_ABORTED_WAITING;
      if (!w->final_attempt && !aborted) continue;
      WireEvent e;
      e.t_us = w->end_ns / 1000u;
      e.buffer = w->buffer;
      e.frame = w->frame;
      e.delivered = w->outcome == MCP_FAKE_TX_SENT;
      e.aborted_in_time = aborted;
      wire_.push_back(e);
    }
    return wire_;
  }
  // Wire events past the shared fake's log, counted only: a test that
  // reads wire() must see 0 here for its reading to be whole.
  uint32_t wireDropped() const { return mcp_fake_wire_dropped(); }

 private:
  uint32_t rx_errors_injected_ = 0;
  mutable size_t seen_ = 0;
  mutable std::vector<WireEvent> wire_;
};

}  // namespace mcpfake
