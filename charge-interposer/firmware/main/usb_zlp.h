// Spec 8.3's serial lines: the zero-length USB packet at the end of a burst.
//
// Separated from main.cpp so host_unit/test_usb_zlp.cpp can compile the
// rule. Pure, no Arduino, no ESP-IDF; main.cpp feeds it the two hardware
// reads and sends the packet.
//
// WHY. Serial on a bench or bring-up build is the S3's USB Serial/JTAG
// through Arduino's HWCDC. Its interrupt (HWCDC.cpp, hw_cdc_isr_handler)
// sends the TX ring in packets of at most 64 bytes and sends no zero-length
// packet after a full one. The host takes a 64-byte packet as part of a
// longer transfer, so a burst whose last packet is a full 64 bytes stays in
// the host's buffer until the board writes again (ESP-IDF v5.4.2
// hal/esp32s3 usb_serial_jtag_ll.h, at usb_serial_jtag_ll_txfifo_flush();
// its own console sends the zero-length packet, usb_serial_jtag_vfs.c). On
// the bridge the next write is the 1 Hz diag line, so a line could reach
// the host up to ~1 s late. A check that times a line's arrival, such as
// spec 8.2's 50 ms rule between a state change's event line and its 0x7F4,
// would then fail a correct board (the charge-interposer reviewer,
// 2026-11-28, ruled the fix implementation inside 8.3).
//
// THE RULE. Any print marks the packet due. The loop polls each pass. Once
// HWCDC's TX ring is empty (every byte handed to the hardware FIFO) and the
// FIFO reads writable (the host has taken the last packet), a flush of the
// empty FIFO sends the zero-length packet, and the mark clears. Until then
// the poll does nothing and returns at once: it never waits, so 8.3's
// "dropped rather than held" bound is untouched. A host that is not reading
// never takes the last packet, so nothing is sent for it. After a short
// last packet the extra empty transfer is one the host ignores.

#pragma once

namespace interposer {

class UsbZlp {
 public:
  UsbZlp() : due_(false) {}

  // Any serial output: the burst it belongs to needs the packet at its end.
  void printed() { due_ = true; }

  // Whether a packet is due. main.cpp reads this first, so a pass with
  // nothing due makes no hardware read.
  bool due() const { return due_; }

  // One loop pass: true when the caller must send the zero-length packet
  // now. ring_empty: HWCDC's TX ring holds no byte. fifo_writable: the
  // hardware FIFO reads writable, so the host took the last packet.
  bool poll(bool ring_empty, bool fifo_writable) {
    if (!due_ || !ring_empty || !fifo_writable) {
      return false;
    }
    due_ = false;
    return true;
  }

 private:
  bool due_;
};

}  // namespace interposer
