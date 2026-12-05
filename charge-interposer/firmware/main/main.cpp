// Vtrux charge interposer -- ESP32-CAN-X2 (ESP32-S3-WROOM-1-N8R8).
//
//     vehicle segment ==[ CAN1 / TWAI ]== CORE ==[ CAN2 / MCP2515 ]== charger
//
// All of the decision-making is in machine.cpp, which is a verified port of the
// Python reference in the parent folder and knows nothing about this file. This
// file only moves frames.
//
// Pins come from the board layer, the X2's board component vtrux/x2
// (shared/boards SPEC section 3), through board_ports.h. This file holds none.
//
// NO HARDWARE MODS ASSUMED. Both MCP2562 transceivers are hardwired always-on
// -- pin 8 (STBY) has no GPIO on this board -- so the firmware cannot take
// itself off the bus. What it can do is not make things worse: the core
// originates nothing toward the charger (spec 5.3), the only frames added are
// the diagnostics on the vehicle side (spec 8), and every dropped frame is
// counted rather than hidden. See
// notes/plans/can-bus-fault-injection-test.md for the test that would tell us
// what a fault here actually costs.

#include <Arduino.h>
#include "board_ports.h"
#include "bridge_health.h"
#include "charger_port.h"
#include "charger_tx_failures.h"
#include "diag_build_id.h"
#include "held_frames.h"
#ifdef INTP_LOOP_TIME
#include "esp_system.h"
#include "esp_timer.h"
#include "loop_time.h"
#endif
#include "machine.h"
#include "mcp2515_port.h"
#include "port_view.h"
#include "task_watchdog.h"
#include "twai_port.h"
#include "vehicle_mode.h"
#include "vehicle_port.h"

// --------------------------------------------------------------------------
// Spec 8.3: builds loaded to the truck have serial output disabled.
//
// Every print below runs inside the bridge loop. A USB host attached but not
// reading can block the CDC write and the bridge would stall with it. Two
// different answers to that, and both are needed. The bench and bring-up
// builds bound the block to under 2 ms once per stall and then drop, which
// spec 8.3 requires of them -- see INTP_CDC_TX_TIMEOUT_MS in the #else
// branch.
// The truck build compiles the calls OUT under INTP_NO_SERIAL (the truck
// variant, main/CMakeLists.txt) rather than guarding them at run time, so there is no call
// left to block on at all. The spec 8.2 diagnostic frames are unaffected -- 0x7F4-0x7F7 are
// how the truck build is observed, and `intp_serial` reads 0 there, which is
// what identifies it as a truck image on the wire.
#ifdef INTP_NO_SERIAL
#define INTP_SERIAL_BEGIN(baud) ((void)0)
#define INTP_PRINTF(...)        ((void)0)
#define INTP_PRINT(x)           ((void)0)
#define INTP_PRINTLN(x)         ((void)0)
#define INTP_SERIAL_READY       false
#define INTP_ZLP_SERVICE()      ((void)0)
#else
#include "hal/usb_serial_jtag_ll.h"
#include "usb_zlp.h"
// Spec 8.3 (user, 2026-10-14; spec 6505ded27e460190): a bench or bring-up
// build DROPS output a host is not reading rather than holding it, after at
// most 2 ms once each time a host stops reading. So a laptop that stops
// reading cannot stall bridging or lengthen the power-up window. Where the wait was: Arduino core 3.2.1's HWCDC::write(), which on
// a TX ring buffer that has stopped draining runs `tries = tx_timeout_ms`
// passes of delay(1) and only then latches `connected = false`. The default
// is 100, so a host attached but not reading costs exactly 100 ms once per
// boot -- measured at E9, where a boot following a COM3 close reported a
// power-up window ~100 ms longer than the same segment state with a reader.
//
// 1 AND NOT 0, which would be worse than the default rather than better.
// With tx_timeout_ms = 0 the loop reaches `tries--` on a uint32_t BEFORE it
// tests for zero, and the pass it is in makes no progress: the TX ring
// buffer is RINGBUF_TYPE_BYTEBUF, where an xRingbufferSend() of 0 bytes
// "will simply return pdTRUE without copying any data" (esp_ringbuf
// ringbuf.h), which is the same path that produces the 100 ms. So `tries`
// wraps to 0xFFFFFFFF and the write never returns. 1 gives exactly one
// pass: tries-- reaches 0, one delay(1), connected = false, and every later
// write takes the non-blocking drop path until the host reads again and the
// IN_EMPTY ISR sets connected back.
//
// THE SETTING IS 1 AND THE BOUND IS 2 MS. They are different numbers: the
// macro is what setTxTimeoutMs() gets, and 2 ms is what 8.3 allows the
// resulting episode. E10 measured that episode as a residue of +1.148 ms
// over a host-reading RTS-reset baseline's max and +1.223 ms over its min
// on ACKed close-boots, +0.850 ms over the max with no acknowledger
// (charge-interposer-test-evidence.md, 8.3), which is why the user put the
// bound at 2 and not 1. Two things not to read into that figure: it is an
// extra over a baseline that itself contains an RTS reset with the host
// reading, not an isolated timing of the wait, and it is more than the one
// delay(1) accounts for on its own -- where the rest comes from is not
// explained here. DO NOT RAISE THE MACRO TO 2 to match the bound; nothing
// asks for a second pass.
#define INTP_CDC_TX_TIMEOUT_MS  1
//
// AND A RING BIG ENOUGH THAT A READING HOST NEVER TRIPS THE TIMEOUT
// (reviewer, 2026-10-14, found on the bench in step 4 item 2). 8.3 lets
// output be dropped for a host that is NOT reading; a host that is reading
// must get every line. It was not getting them: 42 of 1,250 lines were cut
// mid-line, tail and newline missing, with run_scenario's tap reading
// throughout -- 33 inside the first line of the 5 s status block, 223-257 B
// from the block's start, and 9 in the "charger tx:" line at 468-504 B.
// E8's 6b54c67d, before the 1 ms timeout, has 0 splices in 211 complete
// blocks of 471-494 B, so this arrived with INTP_CDC_TX_TIMEOUT_MS.
//
// The mechanism, confirmed in HWCDC::write() and not inferred from the
// offsets: begin() creates the TX ring at 256 B (HWCDC.cpp:315), and a
// status block is 430-515 B. The loop writes the whole block in one pass
// while USB-Serial/JTAG drains 64 B per IN token, so the ring MUST fill
// part-way through even with a host reading as fast as it can. write() then
// enters its while loop, finds no free space, and calls xRingbufferSend()
// for 0 bytes -- which on a RINGBUF_TYPE_BYTEBUF returns pdTRUE without
// copying, the same fact that makes a 0 ms timeout hang. So the pass makes
// no progress, `tries` goes 1 -> 0, `connected = false`, and the remainder
// of that line goes to flushTXBuffer(). The 256 B and ~500 B clusters are
// the ring filling once and twice. At the old 100 ms the same pass cost one
// delay(1) and the next pass made progress, which RESETS tries to
// tx_timeout_ms (HWCDC.cpp:473) -- so a reading host never reached 0, which
// is why E8 shows none of this.
//
// 2048 B is one pass with room: the biggest block measured is 515 B, the
// 8.3 diag line is ~140 B, and an event line is at most ~154 B (a 10-digit
// t=, the 12-wide state, the 85-character longest eventName and three
// 11-digit fields). NOT the ~11 KB that MAX_EVENTS = 64 would need in the
// worst case, on purpose: a ring that large would hold MINUTES of output
// for a host that has stopped reading, and the tester's 8.3 method scores a
// stop only when a hole appears in the board's own t= sequence, so it would
// lengthen the fill times E10 measured and could stop a hole appearing at
// all. A pass that did overrun 2048 B would splice exactly as today -- this
// bounds the realistic pass, it does not prove the pathological one.
//
// setTxBufferSize() BEFORE begin(), which is what makes it stick:
// begin() creates the ring only `if (tx_ring_buf == NULL)`, so a ring that
// already exists is left alone, and nothing buffered is discarded. Calling
// it afterwards would vRingbufferDelete() the ring begin() had just made.
// Our builds set ARDUINO_USB_MODE=1, so the core's own `Serial.begin()` at
// its main.cpp:91 is compiled out and ours is the only one -- which is also
// why the truck build, where INTP_SERIAL_BEGIN is ((void)0), allocates no
// ring at all and pays nothing for this.
#define INTP_CDC_TX_RING_BYTES  2048
//
// AND A ZERO-LENGTH USB PACKET AT THE END OF EACH BURST (the
// charge-interposer reviewer, 2026-11-28; usb_zlp.h says why and gives the
// rule). Every print marks it due, and INTP_ZLP_SERVICE() at the top of
// each loop pass sends it once the ring is empty and the host has taken the
// last packet. It never waits. "The ring is empty" is HWCDC's free space
// equal to the empty ring's, read once right after begin(), when nothing
// has been written: an ESP-IDF byte ring reads its whole size free only
// when it holds no byte (esp_ringbuf ringbuf.c, prvGetCurMaxSizeByteBuf).
// availableForWrite() takes HWCDC's TX lock, which only this task's
// writes hold, so it does not wait either.
static interposer::UsbZlp intp_zlp;
static int intp_ring_empty_free = -1;
static void intpZlpService() {
  if (!intp_zlp.due()) return;
  const bool ring_empty = Serial.availableForWrite() == intp_ring_empty_free;
  if (intp_zlp.poll(ring_empty, usb_serial_jtag_ll_txfifo_writable() != 0)) {
    usb_serial_jtag_ll_txfifo_flush();
  }
}
#define INTP_SERIAL_BEGIN(baud) (Serial.setTxBufferSize(INTP_CDC_TX_RING_BYTES), Serial.begin(baud), Serial.setTxTimeoutMs(INTP_CDC_TX_TIMEOUT_MS), intp_ring_empty_free = Serial.availableForWrite())
#define INTP_PRINTF(...)        (intp_zlp.printed(), Serial.printf(__VA_ARGS__))
#define INTP_PRINT(x)           (intp_zlp.printed(), Serial.print(x))
#define INTP_PRINTLN(x)         (intp_zlp.printed(), Serial.println(x))
#define INTP_SERIAL_READY       ((bool)Serial)
#define INTP_ZLP_SERVICE()      intpZlpService()
#endif


using namespace interposer;

// --- board wiring: from the board layer (board_ports.h) --------------------
static const VehiclePins VEH = vehiclePins();

static const uint32_t BITRATE = 500000UL;
static const uint32_t TICK_INTERVAL_MS = 10;
static const uint32_t STATUS_INTERVAL_MS = 5000;

// Spec 2.4 (port step 2b): the vehicle port is vtrux/twai_port, reached
// through vtrux/can_port by its index (vehicle_port.h, port_view.h).
static PortView vehicle(VEHICLE_PORT);
// Spec 2.4: the charger port is vtrux/mcp2515_port, registered with
// vtrux/can_port as the backend for its index (charger_port.h), and the
// bridge reaches it through can_port as it does the vehicle port. Spec
// 2.2's counters, and the driver's own figures on the LOSS line and in the
// witness dump, are read from mcp2515_port's own status (chargerSnapshot(),
// the witness calls), not from the view's can_port form. The view gives
// mcp2515_port its service clock (mcp2515_port_clock) and takes each pass's
// one status read through chargerRead(), which keeps that read as
// chargerSnapshot() (port_view.h, charger_port.h).
static PortView charger(CHARGER_PORT, mcp2515_port_clock, chargerRead);

// --------------------------------------------------------------------------
// THE LOOPTIME MEASUREMENT BUILD (INTP_LOOP_TIME, the looptime variant,
// main/CMakeLists.txt): the bridge loop's longest pass, the basis for spec
// 2.3's watchdog time T (the charge-interposer reviewer, 2026-12-02). A
// bench image; no other variant compiles any of this, and LT_CAUSE() is
// ((void)0) in them.
//
// Each loop() pass is timed from its entry to its return, and from its entry
// to the next one (loop_time.h says why both). setup() is timed on its own,
// as setup_us: it holds the power-up window (2.3) and the serial start's
// 200 ms wait, and as a pass of its own it would hide the loop's largest.
// The clock is esp_timer_get_time(), 1 us resolution, as micros() reads it.
// The cost of the timing itself per pass is measured at the end of setup()
// and printed as cost_ns.
//
// THE LINE, once a second, from the first pass after each second, on a
// healthy board or not (8.3's existing lines are unchanged):
//   looptime t=<ms> n=<passes> pass_us=<us> cause=<c> gap_us=<us>
//   gap_cause=<c> boot_pass_us=<us> boot_cause=<c> boot_gap_us=<us>
//   boot_gap_cause=<c> setup_us=<us> cost_ns=<ns> forced=<n> armed=<n>
// n, pass_us and gap_us are since the last line; boot_* since boot. <c> is
// loop_time.h's cause names joined by '+', or '-'. forced is the forced
// fallbacks since boot, armed the armings left (below).
//
// THE FORCED FALLBACK (shared/twai_port T20): the bench cannot make a
// switch to listen-only fall back, so this build sets the port's switch
// TWAI_PORT_FORCE_FALLBACK (firmware/CMakeLists.txt). The serial command
// F<n>, then Enter, arms the next n switches to listen-only to fall back;
// F0 disarms (loop_time.h, ForceCmd). The port counts a forced fallback
// apart from switch_fallbacks, and a pass with one has the cause "forced".
//
// THE STALL (spec 9, "Bridge watchdog"; user, 2026-12-04): the serial
// command S<ms>, then Enter, stalls the pass that reads it for <ms>
// milliseconds, 1 to 10,000 (loop_time.h, StallCmd). The answer line
//   looptime stall: ms=<ms>
// is printed first, and the stall's time counts from just before it. Out of
// range, the line is "looptime stall: refused ms=<ms> max=10000" and
// nothing stalls. The stall is a busy wait in this task
// (intp_looptime_stall(), below), with interrupts on and the task watchdog
// not reset, so a stall longer than spec 2.3's T restarts the board and a
// shorter one does not. During it, only the zero-length USB packet is
// serviced, so the answer line reaches the host (8.3, usb_zlp.h). A pass
// with a stall has the cause "stall".
//
// THE RESET REASON (spec 9, "Bridge watchdog": "with a task watchdog reset
// reason"; the charge-interposer reviewer, 2026-12-05): the line
//   looptime reset: reason=<n> <name>
// once at boot, right after the task watchdog line and before the bridge
// starts. <n> is esp_reset_reason() as a number and <name> its
// esp_reset_reason_t name in ESP-IDF v5.4.2's esp_system.h, such as
// ESP_RST_TASK_WDT (6), or "unnamed" for a value it does not list. ESP-IDF's
// own log lines are compiled out (8.3), so this line is the only place a
// stall's restart shows its cause. The ESP-IDF v5.4.2 path, in
// components/esp_system/:
// - task_wdt/task_wdt.c:376: on a watchdog timeout with panic
//   (CONFIG_ESP_TASK_WDT_PANIC), task_wdt_timeout_abort() stores the hint
//   ESP_RST_TASK_WDT in RTC_CNTL_STORE6 before it panics;
// - panic.c:439-456: the panic handler (CONFIG_ESP_SYSTEM_PANIC_PRINT_REBOOT)
//   keeps a hint already stored, then restarts (panic_restart(),
//   esp_restart_noos(), a software CPU reset, rst:0xc);
// - port/soc/esp32s3/reset_reason.c:23-29: at the next boot, a CPU0_SW
//   (0x0C) or CORE_SW (0x03) reset with the hint ESP_RST_TASK_WDT gives
//   ESP_RST_TASK_WDT.
#ifdef INTP_LOOP_TIME
#ifdef INTP_NO_SERIAL
#error "INTP_LOOP_TIME prints on serial: it cannot be built with INTP_NO_SERIAL"
#endif
#if !(defined(TWAI_PORT_FORCE_FALLBACK) && TWAI_PORT_FORCE_FALLBACK)
#error "INTP_LOOP_TIME needs shared/twai_port's TWAI_PORT_FORCE_FALLBACK (firmware/CMakeLists.txt)"
#endif
static const uint32_t LT_INTERVAL_MS = 1000;
static const uint32_t LT_COST_PASSES = 1000;
static LoopTime intp_lt;
static BusOffSeen lt_veh_seen = {false, false, 0};
static BusOffSeen lt_chg_seen = {false, false, 0};
static uint32_t lt_fallbacks_seen = 0;
static uint32_t lt_forced_seen = 0;
static ForceCmd lt_force_cmd = {false, 0, 0};
static StallCmd lt_stall_cmd = {false, 0, 0};
static uint32_t lt_setup_us = 0;
static uint32_t lt_cost_ns = 0;
static uint32_t last_lt_ms = 0;
#define LT_CAUSE(bits) intp_lt.cause(bits)

// The end of a pass at `now_us`: the bus-off causes from this pass's port
// snapshots (taken by service()), then the record. The per-pass work the
// cost figure times, with ltBegin's clock read and this one's.
static void ltFinish(LoopTime& lt, BusOffSeen& veh, BusOffSeen& chg,
                     int64_t now_us) {
  const can_port_status_t& v = vehicle.snapshot();
  const can_port_status_t& c = charger.snapshot();
  if (busOffPass(veh, v.bus_off, v.bus_off_entries)) lt.cause(LT_VEH_BUSOFF);
  if (busOffPass(chg, c.bus_off, c.bus_off_entries)) lt.cause(LT_CHG_BUSOFF);
  lt.end(now_us);
}

// One loop() pass, timed from this object's construction at loop()'s first
// line to its destruction at either return. The end time is read first, so
// what follows it is in the gap, not the pass: on a pass that switched the
// vehicle port, a fresh status read tells a fallback (twai_port T14,
// switch_fallbacks), and the port's forced count a forced one (T20), a
// cost only those passes pay.
struct LoopPassTimer {
  LoopPassTimer() { intp_lt.begin(esp_timer_get_time()); }
  ~LoopPassTimer() {
    const int64_t now_us = esp_timer_get_time();
    if (intp_lt.causes() & (LT_TO_LISTEN | LT_TO_NORMAL)) {
      const uint32_t fb = vehicle.status().switch_fallbacks;
      if (fb != lt_fallbacks_seen) intp_lt.cause(LT_FALLBACK);
      lt_fallbacks_seen = fb;
      const uint32_t forced = twai_port_forced_fallbacks();
      if (forced != lt_forced_seen) intp_lt.cause(LT_FORCED);
      lt_forced_seen = forced;
    }
    ltFinish(intp_lt, lt_veh_seen, lt_chg_seen, now_us);
  }
};

// The per-pass cost of the timing: LT_COST_PASSES empty passes through the
// same begin and finish on a scratch tracker, the snapshots' bus-off reads
// included, in ns per pass.
static uint32_t ltMeasureCost() {
  LoopTime scratch;
  BusOffSeen v = lt_veh_seen, c = lt_chg_seen;
  const int64_t t0 = esp_timer_get_time();
  for (uint32_t i = 0; i < LT_COST_PASSES; i++) {
    scratch.begin(esp_timer_get_time());
    ltFinish(scratch, v, c, esp_timer_get_time());
  }
  const int64_t t1 = esp_timer_get_time();
  return (uint32_t)((t1 - t0) * 1000 / LT_COST_PASSES);
}

// The stall (above): a busy wait until `ms` milliseconds after `t0_us`. It
// takes no lock, enters no critical section and does not block, so
// interrupts and the other core run on, and it does not reset the task
// watchdog. Only the zero-length USB packet is serviced, a bounded check.
// The name is the symbol shared/tools R20's row for INTP_LOOP_TIME can
// refuse in a release image: extern "C" and noinline, so it is in the ELF
// under this name (spec 9, C2b).
extern "C" __attribute__((noinline)) void intp_looptime_stall(int64_t t0_us,
                                                             uint32_t ms) {
  const int64_t end_us = t0_us + (int64_t)ms * 1000;
  while (esp_timer_get_time() < end_us) {
    INTP_ZLP_SERVICE();
  }
}

static void ltPrint(uint32_t t_ms) {
  intp_lt.cause(LT_PRINT);
  char pc[LT_CAUSE_TEXT], gc[LT_CAUSE_TEXT], bpc[LT_CAUSE_TEXT],
      bgc[LT_CAUSE_TEXT];
  INTP_PRINTF("looptime t=%lu n=%lu pass_us=%lu cause=%s gap_us=%lu "
              "gap_cause=%s boot_pass_us=%lu boot_cause=%s boot_gap_us=%lu "
              "boot_gap_cause=%s setup_us=%lu cost_ns=%lu forced=%lu "
              "armed=%lu\n",
              (unsigned long)t_ms, (unsigned long)intp_lt.windowPasses(),
              (unsigned long)intp_lt.passWindow().us,
              loopCauseText(intp_lt.passWindow().cause, pc),
              (unsigned long)intp_lt.gapWindow().us,
              loopCauseText(intp_lt.gapWindow().cause, gc),
              (unsigned long)intp_lt.passBoot().us,
              loopCauseText(intp_lt.passBoot().cause, bpc),
              (unsigned long)intp_lt.gapBoot().us,
              loopCauseText(intp_lt.gapBoot().cause, bgc),
              (unsigned long)lt_setup_us, (unsigned long)lt_cost_ns,
              (unsigned long)twai_port_forced_fallbacks(),
              (unsigned long)twai_port_force_left());
  intp_lt.resetWindow();
}

// The reset reason's name (above): each esp_reset_reason_t value of ESP-IDF
// v5.4.2's esp_system.h, spelled by the preprocessor from the constant
// itself, so a name cannot differ from its value.
static const char* ltResetName(esp_reset_reason_t r) {
  switch (r) {
#define LT_RST(x) case x: return #x;
    LT_RST(ESP_RST_UNKNOWN)
    LT_RST(ESP_RST_POWERON)
    LT_RST(ESP_RST_EXT)
    LT_RST(ESP_RST_SW)
    LT_RST(ESP_RST_PANIC)
    LT_RST(ESP_RST_INT_WDT)
    LT_RST(ESP_RST_TASK_WDT)
    LT_RST(ESP_RST_WDT)
    LT_RST(ESP_RST_DEEPSLEEP)
    LT_RST(ESP_RST_BROWNOUT)
    LT_RST(ESP_RST_SDIO)
    LT_RST(ESP_RST_USB)
    LT_RST(ESP_RST_JTAG)
    LT_RST(ESP_RST_EFUSE)
    LT_RST(ESP_RST_PWR_GLITCH)
    LT_RST(ESP_RST_CPU_LOCKUP)
#undef LT_RST
  }
  return "unnamed";
}
#else
#define LT_CAUSE(bits) ((void)0)
#endif

// Spec 2.3: the vehicle port's mode as the port records it. A refused
// kept-driver switch (twai_port T14) leaves the record and the controller
// in the old mode, so a caller gating transmission on it is told the truth.
static bool vehicleListenOnly() {
  return twai_port_mode() == CAN_PORT_MODE_LISTEN_ONLY;
}

static Config cfg;
static InterposerCore* core = nullptr;

static uint32_t last_tick_ms = 0;
static uint32_t last_status_ms = 0;
static uint32_t last_diag_ms = 0;
static uint8_t last_diag_state = 255;
static uint32_t emit_overflow = 0;
static uint32_t bridge_drops = 0;
static uint32_t diag_tx_fail = 0;
static bool healthy = false;
// B-7d: `healthy` is both controllers. This one is the vehicle side alone,
// because a board that bridges nothing can still say so on the vehicle bus.
static bool vehicle_up = false;

// Spec 2.2: failed transmissions TOWARD THE CHARGER, counted only while the
// VCU's flow bit is 1. The rule itself is in charger_tx_failures.h, which
// host_unit/ compiles -- it used to be the three statements below plus
// two file statics here, where no test could reach it (reviewer,
// 2026-10-13). What stays here is which counters feed it and how often.
static ChargerTxFailures charger_txf;

// Spec 8.2 (B-3, widened 2026-10-04): `bridge_ok` is health since the
// previous status frame. The rule lives in bridge_health.h, which is pure
// and host-testable; this file only counts.
static BridgeHealth bridge_health;

// Bridged frames that failed to reach the VEHICLE. Counted in dispatch(),
// mirrors excluded -- see the comment there -- and in onVehicleHeld() for
// the bridged frames a switch to listen-only held (spec 2.4, twai_port
// T17). NOT vehicle.txDropped(), which also counts the board's own
// diagnostic sends.
static uint32_t veh_bridge_fail = 0;

// Spec 2.4 (user, 2026-11-28): the frames the vehicle port held at a switch
// to listen-only, by the tag they were sent with (held_frames.h). Each
// bridged one is a bridged frame that failed to reach the vehicle (8.2); the
// board's own frames are not. twai_port calls this from the task that asked
// for the switch, applyVehicleMode() in this loop, with no lock of the port
// held; it calls nothing back.
static HeldFrames held_frames;
static void onVehicleHeld(void* /*ctx*/, const twai_message_t* /*frame*/,
                          uint32_t tag) {
  if (held_frames.held(tag)) veh_bridge_fail++;
}

// Spec 2.4 (user, 2026-11-28): received frames a switch's fallback teardown
// (twai_port T14) discarded. They count in the RX overflow count (8.2). A
// fallback is the only teardown the bridge's vehicle port makes, so this is
// what the port's rx_discarded_teardown gained across each switch.
static uint32_t veh_rx_fallback_lost = 0;

// Spec 2.3: the vehicle port's mode. Three tallies, all three on the serial
// line, because each one means something different if it is not zero:
// switches that happened, switches the port refused or that failed (see
// applyVehicleMode), and vehicle-bound frames that arrived with the port in
// listen-only -- which should be impossible and is a bug in the ordering
// below rather than a lost frame.
static uint32_t mode_switches = 0;
static uint32_t mode_switch_fail = 0;
static uint32_t listen_suppressed = 0;

// Spec 2.3, the two figures the reviewer asked to be measured rather than
// guessed from a datasheet (2026-10-13). Both are micros() on the board.
//
//   boot_window_us  from the vehicle controller coming up in NORMAL mode to
//                   the first switch into listen-only completing. It is the
//                   window in which the board can write to the vehicle
//                   segment at power-up, and it INCLUDES the deliberate
//                   round of four status frames, because 2.3 puts the round
//                   inside it. Zero until the first switch completes.
//   switch_us       how long a switch takes: the kept-driver switch (spec
//                   2.4, twai_port T14), or its fallback's teardown and
//                   reinstall when it falls back. Last and worst are both
//                   kept: a mean would hide the one that matters.
//   drain_frames    vehicle frames found in the TWAI RX queue at a mode
//                   switch and handed to the core before it, which a
//                   fallback's teardown would otherwise have taken with the
//                   driver.
//                   Zero is the normal case: the loop drains vehicle RX every
//                   iteration, so the queue is empty at a switch unless the
//                   loop had fallen behind. Non-zero means it had. It says
//                   nothing about where the drain is placed.
static uint32_t boot_window_us = 0;
static uint32_t switch_us_last = 0;
static uint32_t switch_us_max = 0;
static uint32_t drain_frames = 0;

// Spec 2.3's power-up round (user, 2026-10-13): "it puts the port in
// listen-only once all four have been sent or 50 ms have passed, whichever
// comes first. A frame not sent by then is dropped." The bound is from the
// first transmit, which is where setup() starts timing it.
//
// The count is reported on serial (8.3) only. The spec also wants it on a
// status page "once it has one: the Wi-Fi status page after the move to the
// WiCAN codebase", which is the ESP-IDF port's job and nothing here. No CAN
// diagnostic frame carries it, so nothing on the wire changes meaning for a
// reader of 0x7F4-0x7F7.
static const uint32_t ROUND_WAIT_US = 50000;
static const uint32_t ROUND_POLL_US = 100;
static uint8_t boot_round_sent = 0;
static uint32_t boot_round_wait_us = 0;

// READ BY THE HOSTED L2 TEST, which compiles this file with INTP_NO_SERIAL
// and so cannot see the printed line (reviewer, 2026-10-14). Not static, and
// declared in the test the way `setup()` and `loop()` are, since this file
// has no header. Read-only: the test asserts the count against the frames
// the fake put on the wire, and the printed line is what the bench checks.
// A Serial shim would have been the other way to do it and the Arduino-side
// framework freeze rules it out.
uint8_t intpBootRoundSent() { return boot_round_sent; }
uint32_t intpBootRoundWaitUs() { return boot_round_wait_us; }

// Spec 8.3's 1 Hz diag reports, counted so the hosted L2 test can see that
// one is produced every second while the vehicle port is in listen-only and
// the vehicle side stays silent (reviewer, 2026-10-14).
//
// IT COUNTS THE REPORT, NOT THE BYTES. The harness compiles this file with
// INTP_NO_SERIAL, so there is no line there to count, and a test built on
// this cannot tell a printed line from a formatted-and-discarded one. That
// the line reaches a host is the tester's bench evidence for 8.3 and is not
// what this proves. The immediate 0x7F4 of a state change is not counted
// either -- it has no line.
static uint32_t diag_reports = 0;
uint32_t intpDiagReports() { return diag_reports; }

// Spec 8.2, schema 5 (user, 2026-11-23): no diag value may overflow its
// signal, and a misfit is a defect. The sum of every diagFrames() misfit
// count since boot -- every status-frame packing, the 0x7F4-alone ones and
// those whose frames listen-only kept off the wire included -- read the
// same way as the counters above by the hosted L2 test, which asserts it
// stays 0 (reviewer, 2026-11-23, tracker J). Nothing on the wire or the
// serial line carries it: machine.cpp's compile-time checks and the caps
// at each value's source keep it 0 on a real build by construction.
static uint32_t diag_misfits = 0;
uint32_t intpDiagMisfits() { return diag_misfits; }

// Spec 6.1's boundary lines, for the same reason and read the same way
// (reviewer, 2026-10-14). The count lives in the core, because the collapse
// does; this only reaches it, since the L2 harness has no handle on `core`.
// WHAT IT IS FOR: the board's 20-fold "session over" could not be seen in
// the event buffer, because the buffer is what reportEvents() empties every
// pass and emptying it was the cause. A counter cannot be emptied by a
// consumer, so a run that collapses correctly reads 1 here however often the
// buffer is cleared. 0 before setup() has built the core.
uint32_t intpBoundaryLogs() { return core ? core->boundaryLogs() : 0; }

// --- diagnostics (spec 8.2 / 8.3) -----------------------------------------
// Build id (0x7F7 B0-B3): the first four bytes of this application's ELF
// SHA-256, read from the ESP-IDF app descriptor. From schema 5 it is
// shared/diag's diag_build_id() (spec 8.2; shared/diag D2): the same read,
// hash byte 0 the u32's most significant byte, packed little-endian, so the
// same value and wire order as the buildId() it replaced, which was
// d->app_elf_sha256[0..3] shifted the same way. The serial line prints it
// as %08x (spec 8.3), the hash's first four bytes in order.
//
// This replaced FNV-1a of a GIT_SHA string, copied from the WiCAN inhibitor.
// That was never a fingerprint here: the PlatformIO build never passed -DGIT_SHA,
// so every build ever flashed reported fnv1a("unknown") = 2608177081. A
// constant that looks like a hash is worse than no field, because it reads
// as provenance. There is also no git checkout on the bench machine, so
// there is no SHA to pass even if the flag were added.
//
// Measured 2026-09-20: two clean builds of identical source produced
// different ELF hashes, so this identifies the BUILD, not the source. Same
// value proves the same binary; a different value does not prove the code
// changed. Check it against the artifact before flashing --
// `esptool --chip esp32s3 image-info firmware.bin` prints `ELF file SHA256`
// and the first four bytes are what the board reports. (Ignore that
// command's Project name / App version / Compile time: those come from the
// prebuilt Arduino library, not from this project.)
static const uint32_t DIAG_INTERVAL_MS = 1000;
static const uint32_t DIAG_IDS[4] = {DIAG_STATUS_ID, DIAG_OBSERVED_ID,
                                     DIAG_COUNTERS_ID, DIAG_BUILD_ID};

static uint8_t sat8(uint32_t v) { return v > 255u ? 255u : (uint8_t)v; }

// Spec 2.2. The three charger-port tallies are disjoint (queue full,
// controller reported failure, aged out past 100 ms) and none of them is
// the vehicle side; the gate is the VCU's own command. Why each of those
// is so, and what happens to a delta that arrives while the flow bit is 0,
// is in charger_tx_failures.h beside the code that does it.
//
// THE CHARGER PORT IS THE ONLY SOURCE. A tally from the vehicle side or
// from the bridge's own bookkeeping would be counting something else, and
// adding one on top is the defect that put intp_tx_fail at its 255
// ceiling before every bench run.
//
// The refused part is every send mcp2515_port refused: with its ring full
// (tx_dropped) and for any other reason, the port down included
// (tx_refused), as the old driver's txDropped() counted both. Read from
// this pass's snapshot, taken by charger.service().
static void accrueChargerTxFailures() {
  const mcp2515_port_status_t& s = chargerSnapshot();
  charger_txf.accrue(s.tx_dropped + s.tx_refused, s.tx_failed, s.tx_aged,
                     core->vcuFlow() != 0);
}

// Send the four status frames on the VEHICLE port (never toward the charger),
// best-effort, and print the matching serial line. `status_only` sends just
// 0x7F4 -- the immediate frame on a state change.
static void sendDiag(uint32_t t_ms, bool status_only) {
  // Spec 2.3 (user, 2026-10-13): no diagnostic FRAMES at all while the
  // vehicle port is in listen-only. Gated on the PORT's own mode rather
  // than on the core's wish, and the difference shows when a switch has
  // been refused: a port still in normal mode may as well keep reporting,
  // and a port in listen-only could not transmit if we asked it to. The
  // one round at power-up is sent from setup(), before the first switch,
  // so this gate does not reach it.
  //
  // THE SERIAL LINE IS NOT A FRAME, AND 8.3 WANTS IT ANYWAY (reviewer,
  // 2026-10-14). This function used to return here, which meant a bench or
  // bring-up build printed one `diag st=` line at boot and then none --
  // listen-only is the normal state whenever the charger is silent, so
  // almost always. That lost 2.3's "its counters are read over USB serial
  // on a bring-up build (8.3)" and section 10 item 7, the charger-port
  // error counters read during a drive. The gate now covers the SEND only;
  // the content is built and the line printed either way.
  const bool quiet = vehicleListenOnly();
  // The immediate 0x7F4 on a state change is a frame and nothing else --
  // there is no line that goes with it -- so in listen-only it has nothing
  // left to do.
  if (quiet && status_only) return;
  LT_CAUSE(LT_DIAG);
  uint8_t fr[4][8];
  const uint32_t ovf = vehicle.rxDropped() + charger.rxDropped() + emit_overflow
                       + veh_rx_fallback_lost;
  const uint32_t boe = vehicle.busOffEvents() + charger.busOffEvents();

  // Spec 2.2: each failed transmission counted ONCE, and only toward the
  // charger while the flow bit is 1 -- accrueChargerTxFailures() does the
  // counting in the loop.
  //
  // The counting used to add `bridge_drops` and `diag_tx_fail` on top of the
  // ports' own `txDropped()`, but dispatch() increments bridge_drops for
  // exactly the sends that already incremented the port counter -- so every
  // failure was counted twice, and `intp_tx_fail` read its 255 ceiling before
  // every bench run. The ports are the single place a failure is counted; the
  // two local tallies are kept for the serial line only, where seeing them
  // separately is useful, and are no longer summed in.
  const uint32_t txf = charger_txf.whileExpected();

  // Spec 8.2: current health, not "since boot". A single overflow in hour
  // one must not leave the flag clear for the rest of the run.
  //
  // peek() WHEN NOTHING GOES OUT, because the flag describes the interval
  // since the previous status FRAME. sample() moves the baselines, so
  // calling it for a line that is only printed would narrow what the next
  // real frame covers and silently drop an overflow that happened during
  // listen-only from the frame that should have carried it. The method
  // comment in bridge_health.h says the same beside the code.
  //
  // The vehicle port's tx_failed counts every frame the controller reported
  // failed, bridged or the board's own (spec 8.2; user, 2026-12-04), from
  // this pass's snapshot, taken by vehicle.service().
  const uint32_t veh_tx_failed = vehicle.snapshot().tx_failed;
  const bool bridge_ok =
      quiet ? bridge_health.peek(healthy, ovf, boe, veh_bridge_fail,
                                 veh_tx_failed,
                                 vehicle.busOff() || charger.busOff())
            : bridge_health.sample(healthy, ovf, boe, veh_bridge_fail,
                                   veh_tx_failed,
                                   vehicle.busOff() || charger.busOff());

  const uint32_t build_id = diag_build_id();
  diag_misfits += (uint32_t)core->diagFrames(t_ms, sat8(ovf), sat8(txf), t_ms,
                                             bridge_ok, INTP_SERIAL_READY,
                                             build_id, fr);
  if (!quiet) {
    const uint8_t n = status_only ? 1 : 4;
    for (uint8_t i = 0; i < n; i++) {
      if (!vehicle.send(DIAG_IDS[i], false, fr[i], 8)) diag_tx_fail++;
    }
  }
  if (status_only) return;
  diag_reports++;
#ifdef INTP_NO_SERIAL
  (void)fr;   // spec 8.3: no serial on the truck build, so nothing to format
  (void)build_id;
#else
  // spec 8.3: the same content, one line, so a bench run needs no CAN tap
  const uint8_t* s = fr[0];
  const uint8_t* o = fr[1];
  const uint8_t* k = fr[2];
  INTP_PRINTF(
      "diag st=%s trip=%u flags=0x%02x ilim=", stateName(s[2]), s[3], s[4]);
  if (s[5] == 255) {
    INTP_PRINT("-");
  } else {
    INTP_PRINTF("%u.%u", s[5] / 10, s[5] % 10);
  }
  INTP_PRINTF(" vmax=%u chgmax=%u soc=%u.%u evap=%u chg=%u mod=%lu synth=%u "
                "ovf=%u txf=%u silent=%u build=%08lx schema=%u\n",
                (unsigned)(o[0] | (o[1] << 8)), (unsigned)(o[2] | (o[3] << 8)),
                o[4] / 2, (o[4] % 2) ? 5 : 0, (o[7] >> 7) & 1u, o[5],
                (unsigned long)(k[0] | ((uint32_t)k[1] << 8) |
                                ((uint32_t)k[2] << 16) | ((uint32_t)k[3] << 24)),
                (unsigned)(k[4] | (k[5] << 8)), k[6], k[7],
                (unsigned)((o[7] >> 6) & 1u), (unsigned long)build_id, s[0]);
#endif
}

// --------------------------------------------------------------------------

static void dispatch(const EmitList& out) {
  for (uint8_t i = 0; i < out.n; i++) {
    const Emit& e = out.items[i];
    // Spec 2.3: a vehicle-bound frame cannot go out on a listen-only port,
    // and it must not be counted as a bridge failure either -- nothing
    // failed, the board is deliberately off the segment. It should also
    // never happen: everything bound for the vehicle is a forward or a
    // mirror of charger traffic, and the port is in normal mode from the
    // first charger frame on, because applyVehicleMode() runs before this.
    // So it is counted on its own, where a non-zero reading is that
    // ordering broken rather than a frame lost.
    if (e.port == TO_VEHICLE && vehicleListenOnly()) {
      listen_suppressed++;
      continue;
    }
    // Spec 8.2: a BRIDGED frame that failed to reach the vehicle clears
    // bridge_ok for this interval. The spec 8.1 mirrors come through here
    // toward the vehicle too and are NOT bridged traffic, so they are
    // excluded -- they carry source address 0xE1, which is unused on this
    // truck, and that is the premise the mirror scheme already rests on.
    const bool mirror = e.ext && (e.id & 0xFFu) == DIAG_SA;
    // Spec 2.4 (twai_port T17): a bridged frame goes toward the vehicle with
    // its tag, so that if a switch to listen-only holds it, onVehicleHeld()
    // counts it as bridged; a mirror goes untagged, as the board's own.
    bool ok;
    if (e.port == TO_CHARGER) {
      ok = charger.send(e.id, e.ext, e.data, e.len);
    } else if (mirror) {
      ok = vehicle.send(e.id, e.ext, e.data, e.len);
    } else {
      ok = vehicleSendTagged(e.id, e.ext, e.data, e.len, VEHICLE_TAG_BRIDGED);
    }
    if (!ok) {
      bridge_drops++;
      if (e.port == TO_VEHICLE && !mirror) veh_bridge_fail++;
    }
  }
  if (out.dropped) emit_overflow += out.dropped;
}

// Spec 2.3: put the vehicle port in the mode the core says it should be in.
//
// CALLED AFTER EVERY CHARGER FRAME AND EVERY TICK, AND BEFORE THAT PASS'S
// EmitList IS DISPATCHED. That ordering is the spec's "the port switches
// first and then forwards that frame", and this is the only place it is
// stated: the core sets its wish inside onChargerFrame() before it emits
// anything, and the dispatch below happens after this returns.
//
// NO SWITCH WHILE THE VEHICLE PORT IS BUS-OFF (spec 2, B-7c; user,
// 2026-12-04; vehicle_mode.h). A bus-off lasts until the board restarts,
// and a switch can reinstall the driver and so recover it. The bus-off
// level is a fresh status read, taken only when the modes differ, so a
// bus-off since this pass's service() is seen. Nothing is counted: the
// MODE line shows the two modes apart, and the LOSS line off=1.
static void applyVehicleMode(uint32_t t_ms) {
  const bool want = core->vehicleListenOnly();
  const bool port_listen = vehicleListenOnly();
  if (port_listen == want) return;
  if (!vehicleSwitchWanted(want, port_listen, vehicle.status().bus_off)) {
    return;
  }
  LT_CAUSE(want ? LT_TO_LISTEN : LT_TO_NORMAL);
#ifdef INTP_LOOP_TIME
  const uint32_t lt_drained0 = drain_frames;
#endif

  // Drain the driver's RX into the core first. The kept-driver switch
  // (spec 2.4, twai_port T14) keeps the driver and its queues, so a switch
  // that works discards nothing; but a switch that falls back to T4's
  // teardown and reinstall discards whatever the driver had in RX, and those
  // frames count in the RX overflow count (spec 2.4) only because they are
  // lost. Draining here keeps a frame already received from being lost
  // just because the mode changed. Bounded by the queue depth rather than
  // the loop's usual 16, because the alternative to reading them here is
  // risking them. What arrives on the WIRE during a fallback's reinstall
  // cannot be saved by anything at this level (spec 2.3).
  EmitList drain;
  RxFrame f;
  for (uint16_t i = 0; i < 64 && vehicle.receive(f); i++) {
    drain.clear();
    core->onVehicleFrame(f.id, f.ext, f.data, f.len, t_ms, drain);
    dispatch(drain);
    drain_frames++;
  }
#ifdef INTP_LOOP_TIME
  if (drain_frames != lt_drained0) LT_CAUSE(LT_DRAIN);
#endif

  // micros() rather than millis(): the whole quantity is expected to be
  // under a millisecond, and a figure of "0 or 1 ms" would not answer how
  // many frames a 2,250 fps segment can lose across the switch.
  // THE SWITCH IS twai_port's kept-driver switch (spec 2.4, T14): the
  // driver stays installed and the controller is switched through its
  // registers. On the way to listen-only the port holds the frames still
  // queued toward the vehicle and hands each to onVehicleHeld() with its
  // tag (T17). Refused while the driver is not running (bus-off, which the
  // gate above already keeps from here): the record and the controller then
  // stay in the old mode. If the board's own frame cannot leave the
  // transmit buffer within 1 ms, the switch falls back to T4's teardown and
  // an install in normal mode that switches again (T14). With recovery
  // never (vehicle_port.cpp), a switch that finds the controller bus-off
  // when its 1 ms wait ends is refused the same way, with no fallback, so
  // no teardown restarts the controller (T21, spec 2 B-7c). The queue's
  // frames it removed go to onVehicleHeld(), as at a refused fallback; the
  // frame in the transmit buffer stays the driver's.
  //
  // WITH THE PORT DOWN, set_mode ONLY RECORDS THE MODE, so this installs
  // it (spec D4, kept from before port step 2b). The port is down here
  // after a fallback whose reinstall failed: the switch tore the driver
  // down and then could not install. Without the install below the port
  // would stay down for good, since nothing else brings it up. A failed
  // install recovers on the next request instead of latching the port off.
  //
  // THE FALLBACK'S RX DISCARDS (spec 2.4): what the port's
  // rx_discarded_teardown gains across this call. With the kept-driver
  // switch a fallback is the only teardown, so the gain is that fallback's.
  const uint32_t rx_torn0 = vehicle.status().rx_discarded_teardown;
  const uint32_t t0_us = micros();
  const can_port_mode_t mode =
      want ? CAN_PORT_MODE_LISTEN_ONLY : CAN_PORT_MODE_NORMAL;
  esp_err_t err = twai_port_set_mode(mode);
  if (err == ESP_OK && !twai_port_is_installed()) err = twai_port_install();
  const bool switched = err == ESP_OK && twai_port_is_installed() &&
                        twai_port_mode() == mode;
  const uint32_t dt_us = micros() - t0_us;
  veh_rx_fallback_lost += vehicle.status().rx_discarded_teardown - rx_torn0;
  if (switched) {
    switch_us_last = dt_us;
    if (dt_us > switch_us_max) switch_us_max = dt_us;
    mode_switches++;
    INTP_PRINTF("vehicle port -> %s (%lu us)\n",
                want ? "LISTEN-ONLY" : "normal", (unsigned long)dt_us);
  } else {
    // Refused, which twai_port documents as legitimate while the driver is
    // not running (T14), at the switch's start or, with recovery never,
    // when its wait ends (T21), or a fallback's teardown was refused or its
    // reinstall failed. The core's wish stands and the
    // next pass tries again while the old mode is still recorded; until then
    // vehicleListenOnly() reports the mode the port records.
    mode_switch_fail++;
    LT_CAUSE(LT_REFUSED);
  }
}

static void reportEvents() {
  LT_CAUSE(LT_EVENTS);
  for (uint8_t i = 0; i < core->eventCount(); i++) {
    const Event& e = core->event(i);
    // The truck image compiles INTP_PRINTF to `((void)0)`, so every use
    // of `e` below disappears with it and the compiler warned about an
    // unused variable. Silenced here rather than by making the macro
    // consume its arguments: that would change what five images compile,
    // for the sake of one warning in the sixth.
    (void)e;
    INTP_PRINTF("[%lu] %-12s %s", (unsigned long)e.t_ms,
                  stateName(e.state), eventName(e.code));
    // TRIP HAS NO SPECIAL FORM ANY MORE (reviewer, 2026-10-14, found on the
    // bench in step 4 item 2). It used to print "TRIP: charger fault" --
    // dating from 2026-09-11, when machine.py logged "TRIP: %s" % reason and
    // run_scenario.py matched that text. Both moved to spec 8.3's shared
    // `event a= b= c=` form at 7078b5e / 817f7cf, machine.py now logs the
    // name "TRIP" with the reason as a= (machine.py:753, via
    // trip_reason_code()), and the harness key reads the shared form -- so
    // the old line made EVERY board scenario that trips fail, while the trip
    // itself was correct. The reason NAME is not printed at all now: a= is
    // the TripReason code, and the code-to-name table is in
    // firmware/README.md beside the event and state tables. The numbers are
    // enum TripReason in machine.h, pinned position for position against
    // machine.py's TRIP_KEYS by fw_harness/host_diff/check_port.py -- which is the
    // only check on them. machine.cpp's tripName() held the same names and
    // was deleted on 2026-10-14 once this line stopped calling it: nothing
    // linked it and nothing checked its strings.
    // THE FIELDS ARE UNCONDITIONAL (reviewer, 2026-10-14, found on the
    // bench in item 6 scenario 2). Spec 8.3's form is
    // `[t] STATE event a= b= c=`, and this used to print them only
    // `if (e.a || e.b || e.c)` -- so an all-zero event printed a bare name
    // and fell out of the form. The line that found it was
    // "[604437] TERMINATED   VCU dropped the flow bit: ...", which carries
    // no values at all. The reference has no such rule: machine.py's Event
    // always holds the three, defaulted to 0 (its _log signature), and
    // fields() returns all three unconditionally -- so suppressing them
    // here made the port's OUTPUT disagree with the reference's DATA for
    // exactly the events that have nothing to say.
    INTP_PRINTF(" a=%ld b=%ld c=%ld", (long)e.a, (long)e.b, (long)e.c);
    INTP_PRINTLN("");
  }
  core->clearEvents();
}

// The witness is mcp2515_port's (M14), compiled in by its own switch, which
// the top CMakeLists.txt sets for the witness variant beside this file's
// INTP_ORDER_WITNESS. One without the other is a build error, never an image
// that dumps nothing or carries a witness nothing dumps.
#if defined(INTP_ORDER_WITNESS) != \
    (defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS)
#error "INTP_ORDER_WITNESS and MCP2515_PORT_ORDER_WITNESS must be set together"
#endif

#ifdef INTP_ORDER_WITNESS
// Dump the completion-order witness.
//
// THE FIRST LINE IS THE RECONCILIATION, deliberately. `completions`
// against the frames the core actually forwarded to the charger is the
// one number that says whether the rest of the dump can be trusted: a
// witness that quietly misses completions is worse than none, because
// it would be used to exonerate the firmware. That exact gap existed
// and was found by review on 2026-10-04 -- the refill loop reloaded
// buffers the completion loop had not yet resolved -- so this line is
// read FIRST and the entries only after it balances.
static void witnessDump() {
  const uint32_t comp = mcp2515_port_witness_completions();
  const uint32_t hold_passes = chargerSnapshot().hold_passes;
  const uint32_t fwd = (uint32_t)core->fwdV2C();
  INTP_PRINTLN("");
  INTP_PRINTLN("*** WITNESS BUILD (env esp32-can-x2-witness) -- "
               "completion-order dump ***");
  INTP_PRINTF("  RECONCILE: completions=%lu forwarded(v2c)=%lu %s\n",
              (unsigned long)comp, (unsigned long)fwd,
              comp == fwd ? "BALANCED"
                          : "*** MISMATCH -- entries below are NOT a "
                            "complete record ***");
  // WHOLE-RUN ORDER, which the stored entries below do NOT cover: they
  // are the first WITNESS_N completions, about 2% of a truck-rate
  // replay. These counters see every completion.
  INTP_PRINTF("  ORDER (whole run): inversions=%lu maxDisplacement=%lu "
              "perIdInversions=%lu idsTracked=%lu idTableOverflow=%lu%s\n",
              (unsigned long)mcp2515_port_witness_inversions(),
              (unsigned long)mcp2515_port_witness_max_displacement(),
              (unsigned long)mcp2515_port_witness_id_inversions(),
              (unsigned long)mcp2515_port_witness_ids_tracked(),
              (unsigned long)mcp2515_port_witness_id_overflow(),
              mcp2515_port_witness_id_overflow()
                  ? "  *** per-id count is a LOWER BOUND: identifiers did "
                    "not fit the table ***"
                  : "");
  // Spec 12 entry 2 (user, 2026-10-13): the hold's deferral count, beside
  // the order record it qualifies. The arm passes only with this above
  // zero -- an in-order result with no deferral did not exercise the hold
  // at all, whatever the ordering says, and on 2026-10-05 the approved arm
  // turned out to be exactly that once the stimulus was modelled.
  //
  // It counts PASSES in which the refill loop found the head blocked, not
  // frames: at truck rate one frame is re-tested about six times, so this
  // is a yes/no instrument and not a rate. mcp2515_port's hold_frames is
  // the per-frame figure and is deliberately not in this dump.
  INTP_PRINTF("  HOLD: deferrals(passes)=%lu%s\n",
              (unsigned long)hold_passes,
              hold_passes
                  ? ""
                  : "  *** the hold never bit in this window: the order "
                    "record below does not test it ***");
  INTP_PRINTF("  BUSY-AT-LOAD: 0 others=%lu  1 other=%lu  2 others=%lu  "
              "loadsWithOlderPending=%lu\n",
              (unsigned long)mcp2515_port_witness_busy_at_load(0),
              (unsigned long)mcp2515_port_witness_busy_at_load(1),
              (unsigned long)mcp2515_port_witness_busy_at_load(2),
              (unsigned long)mcp2515_port_witness_loads_with_older_pending());
  INTP_PRINTF("  loads=%lu stored=%lu of %lu passes=%lu multi-pass=%lu "
              "truncated=%s\n",
              (unsigned long)mcp2515_port_witness_loads(),
              (unsigned long)mcp2515_port_witness_count(),
              (unsigned long)MCP2515_PORT_WITNESS_N,
              (unsigned long)mcp2515_port_witness_passes(),
              (unsigned long)mcp2515_port_witness_multi_passes(),
              (mcp2515_port_witness_count() >= MCP2515_PORT_WITNESS_N) ? "YES" : "no");
  if (mcp2515_port_witness_multi_passes()) {
    INTP_PRINTF("  NOTE: %lu pass(es) completed more than one buffer. "
                "Entries sharing a pass number are mutually UNORDERED -- "
                "the board cannot say which reached the wire first.\n",
                (unsigned long)mcp2515_port_witness_multi_passes());
  }
  INTP_PRINTLN("  seq,buf,id,ext,pass,outcome");
  const mcp2515_port_completion_t* c = mcp2515_port_witness();
  for (uint32_t i = 0; i < mcp2515_port_witness_count(); i++) {
    INTP_PRINTF("  %lu,%u,%lX,%u,%lu,%c\n",
                (unsigned long)c[i].load_seq, c[i].buf,
                (unsigned long)c[i].id, c[i].ext,
                (unsigned long)c[i].pass, (char)c[i].outcome);
  }
  INTP_PRINTLN("*** end witness dump ***");
}
#endif

static void status(uint32_t t_ms) {
#ifdef INTP_NO_SERIAL
  // spec 8.3: the whole body is serial output, so on the truck build
  // there is nothing left to do with the timestamp. Same idiom as
  // sendDiag's `(void)fr`.
  (void)t_ms;
#endif
  LT_CAUSE(LT_STATUS);
  INTP_PRINTF(
      "t=%lus state=%-11s vmax=%ldmV chgmax=%ldcA ibat=%ldcA soc=%u.%u%% "
      "chg=%u | v2c=%lu c2v=%lu mod=%lu synth=%lu\n",
      (unsigned long)(t_ms / 1000), stateName(core->state()),
      (long)core->vmax(), (long)core->chgMax(), (long)core->ibat(),
      core->socHalf() / 2, (core->socHalf() % 2) ? 5 : 0,
      core->chargerState(), (unsigned long)core->fwdV2C(),
      (unsigned long)core->fwdC2V(), (unsigned long)core->modified(),
      (unsigned long)core->synth());

  // Spec 2.3, and both modes are printed on purpose (reviewer, 2026-10-13):
  // the core's wish and the port's actual mode can disagree for a pass or
  // more, because a switch can be refused (twai_port T14), and for as long
  // as the vehicle port is bus-off, since none is requested then (spec 2,
  // B-7c; applyVehicleMode), and a disagreement is
  // invisible if only one of them is reported. Unconditional, for the
  // reason the LOSS line below records: a counter visible only when some
  // other counter is non-zero is not observable.
  //
  // `held` (spec 2.4, twai_port T17): the frames switches to listen-only
  // held, bridged and the board's own; each bridged one is also in the
  // LOSS line's "bridged frames that missed the vehicle". `fallbacks`: the
  // switches that fell back to a teardown and reinstall (twai_port T14,
  // T7's switch_fallbacks).
  INTP_PRINTF("  MODE veh=%s core wants %s | switches=%lu refused=%lu "
              "suppressed=%lu | held bridged=%lu own=%lu fallbacks=%lu | "
              "round=%u/4 in %luus | boot=%luus "
              "switch=%lu/%luus(last/max) drained=%lu\n",
              vehicleListenOnly() ? "listen-only" : "normal",
              core->vehicleListenOnly() ? "listen-only" : "normal",
              (unsigned long)mode_switches,
              (unsigned long)mode_switch_fail,
              (unsigned long)listen_suppressed,
              (unsigned long)held_frames.bridged(),
              (unsigned long)held_frames.own(),
              (unsigned long)vehicle.status().switch_fallbacks,
              (unsigned)boot_round_sent,
              (unsigned long)boot_round_wait_us,
              (unsigned long)boot_window_us,
              (unsigned long)switch_us_last,
              (unsigned long)switch_us_max,
              (unsigned long)drain_frames);

  // Anything non-zero on this line means the bridge is not transparent, which
  // matters more than any of the numbers above.
  //
  // BUS ERRORS ARE IN THIS CONDITION, added 2026-10-05, and their
  // absence was a real gap. The line carries `err=` for both ports,
  // but a port accumulating bus errors with nothing DROPPED did not
  // satisfy any clause here, so the line never printed and the error
  // count could not be read at all. That is exactly the state a
  // lightly loaded bench sits in, and it silently defeated an error
  // sweep: two of four load points reported "veh counters
  // unreadable" because the board, having dropped nothing, said
  // nothing. A counter that is only visible when some OTHER counter
  // is non-zero is not observable.
  const mcp2515_port_status_t& chg = chargerSnapshot();
  if (vehicle.rxDropped() || vehicle.txDropped() || charger.rxDropped() ||
      charger.txDropped() || bridge_drops || emit_overflow ||
      vehicle.busOff() || charger.busOff() ||
      vehicle.busErrors() || charger.busErrors() || veh_rx_fallback_lost) {
    INTP_PRINTF(
        "  LOSS veh(rx=%lu tx=%lu err=%lu off=%d peak=%lu) "
        "chg(rx=%lu tx=%lu err=%lu off=%d ring=%u/%u) bridge=%lu emit=%lu\n",
        (unsigned long)vehicle.rxDropped(), (unsigned long)vehicle.txDropped(),
        (unsigned long)vehicle.busErrors(), vehicle.busOff() ? 1 : 0,
        (unsigned long)vehicle.status().rx_high_water,
        (unsigned long)charger.rxDropped(), (unsigned long)charger.txDropped(),
        (unsigned long)charger.busErrors(), charger.busOff() ? 1 : 0,
        (unsigned)chg.rx_ring_used, (unsigned)chg.tx_ring_used,
        (unsigned long)bridge_drops, (unsigned long)emit_overflow);
    INTP_PRINTF("       bridged frames that missed the vehicle: %lu "
                "(clears bridge_ok for that interval)\n",
                (unsigned long)veh_bridge_fail);
    if (veh_rx_fallback_lost) {
      // Spec 2.4: received frames a switch's fallback teardown discarded.
      // They are in the RX overflow count (8.2) but not in veh rx= above,
      // which is the port's rx_lost.
      INTP_PRINTF("       vehicle rx discarded by a switch's fallback: %lu "
                  "(in the RX overflow count)\n",
                  (unsigned long)veh_rx_fallback_lost);
    }
    if (vehicle.status().tx_discarded_bus_off) {
      // Frames the TWAI driver had queued when the vehicle port went
      // bus-off and recovered. The port is set up never to recover (spec 2,
      // B-7c; vehicle_port.h), so this reads 0 and the line does not print.
      // With recovery, `twai_initiate_recovery()` resets the TX queue
      // (esp32s3 driver/twai.h), so they never reached the wire -- and they are in
      // no other figure on this line: send() accepted them, so they are
      // not in veh tx=, and they never failed an attempt either. twai_port
      // counts them before the recovery starts (T7).
      //
      // Reported separately rather than folded into veh_bridge_fail
      // because the PORT cannot tell a bridged frame from a diagnostic
      // send -- that distinction is made in dispatch(), above it. Adding
      // them to veh_bridge_fail would overstate the bridged loss by
      // however many diagnostic frames happened to be queued.
      // spec 8.2 is unaffected: bridge_ok already clears for the interval
      // containing the bus-off entry.
      INTP_PRINTF("       vehicle tx discarded by bus-off recovery: %lu "
                  "(bridged and diagnostic, not separable here)\n",
                  (unsigned long)vehicle.status().tx_discarded_bus_off);
    }
    // Spec 2.2's charger counter is one byte and answers one question --
    // did frames meant for the charger fail to reach it during a session.
    // The parts are only separable here, and they mean different things:
    // `abandoned` never reached the wire, `aged` was superseded in the ring
    // before it was ever loaded, and `late` DID reach the wire after we had
    // given up on it, which is not a failure at all (the charger
    // acknowledged) and is deliberately not in the CAN field.
    INTP_PRINTF("       charger tx: abandoned=%lu aged=%lu queue-full=%lu "
                "delivered-late=%lu\n",
                (unsigned long)chg.tx_failed,
                (unsigned long)chg.tx_aged,
                (unsigned long)(chg.tx_dropped + chg.tx_refused),
                (unsigned long)chg.tx_late);
    if (chg.tx_unexplained) {
      // p15 s3.3 says this state cannot occur. If it has, a datasheet
      // behaviour the driver is built on does not hold on this silicon.
      INTP_PRINTF("       *** charger tx UNEXPLAINED=%lu -- a buffer went "
                  "idle with TXnIF clear and no abort. DS20001801J p15 "
                  "s3.3 says that cannot happen.\n",
                  (unsigned long)chg.tx_unexplained);
    }
  }
}

void setup() {
  // Spec 2.3, "A hung bridge restarts the board" (T = 2 s; task_watchdog.h):
  // this task, Arduino's loop task, is watched from here, its first line,
  // and bridgeWatchReset() runs between the bring-up steps below and at the
  // start of every loop() pass, so a hang at power-up restarts the board
  // too. Its result is printed once the serial port is up.
  const bool watched = bridgeWatchStart();
  // Framework logging needs nothing here (spec 8.3): ESP-IDF's and the
  // Arduino core's log levels are none in the sdkconfig, so their log calls
  // are compiled out of every build (shared/tools R28), the IDF libraries
  // included, since this project compiles them. This firmware's own prints
  // are compiled out of the truck build above (INTP_NO_SERIAL).
#ifdef INTP_LOOP_TIME
  const int64_t lt_setup_t0 = esp_timer_get_time();
#endif
  INTP_SERIAL_BEGIN(115200);
  delay(200);

  INTP_PRINTLN("");
  INTP_PRINTLN("Vtrux charge interposer");
#ifdef INTP_ORDER_WITNESS
  // A board left in this state must not be mistaken for the bench
  // bridge. Said at boot and again on every dump header, because a
  // bench session is usually joined part-way through its log.
  INTP_PRINTLN("*** WITNESS BUILD (env esp32-can-x2-witness) -- "
               "completion-order instrumentation compiled in, NOT a "
               "flight image ***");
#endif
  INTP_PRINTF("bitrate %lu, tick %lu ms\n", (unsigned long)BITRATE,
                (unsigned long)TICK_INTERVAL_MS);
  INTP_PRINTF("task watchdog (spec 2.3, 2 s): %s\n",
              watched ? "watching the bridge" : "FAILED");
#ifdef INTP_LOOP_TIME
  {
    // The looptime build (above): why the board last reset.
    const esp_reset_reason_t rr = esp_reset_reason();
    INTP_PRINTF("looptime reset: reason=%d %s\n", (int)rr, ltResetName(rr));
  }
#endif
#ifdef INTP_NO_SERIAL
  (void)watched;
#endif
  bridgeWatchReset();

  // Spec 2.4: mcp2515_port registered with can_port for the charger port
  // and set up (charger_port.h), here, where the old driver's SPI bus was
  // started, so the vehicle port's boot window (2.3) holds no SPI setup. A
  // side the board did not describe as expected is a side that did not
  // start: setup refuses it (mcp2515_port M2), and the bridge-down path
  // below follows, never other pins.
  const bool c_set = chargerSetup(MCP2515_PORT_MODE_NORMAL);
  bridgeWatchReset();

  // Spec 2.4: twai_port set up with the interposer's settings and
  // registered with can_port, then brought up in normal mode. A failure at
  // any step of the install, the alert setup included, is reported and is a
  // failed start (2.1, B-7d; spec D5), never a restart. The kept-driver
  // switch (twai_port T14), with onVehicleHeld() for the frames a switch to
  // listen-only holds (T17); twai_port_setup() refuses it on a chip whose
  // register file is not measured for it, and that too is a failed start.
  const bool v_ok = VEH.ok &&
                    vehicleSetup(CAN_PORT_MODE_NORMAL, VEHICLE_RX_QUEUE,
                                 VEHICLE_TX_QUEUE, /*kept_switch=*/true,
                                 onVehicleHeld, nullptr) &&
                    vehicle.begin(BITRATE);
  bridgeWatchReset();   // before the boot window starts, not inside it
  // Spec 2.3: the boot window starts HERE, the moment the vehicle
  // controller is up in normal mode, and ends when the first switch into
  // listen-only completes at the end of setup().
  const uint32_t veh_up_us = micros();
  INTP_PRINTF("CAN1 (vehicle, TWAI)   : %s\n", v_ok ? "up" : "FAILED");
  // Spec 2.4: the charger port brought up through can_port. It was
  // registered whether or not its setup succeeded (charger_port.h), so a
  // send to a port that never came up still reaches mcp2515_port, which
  // counts it.
  const bool c_ok = c_set && charger.begin(BITRATE);
  bridgeWatchReset();
  INTP_PRINTF("CAN2 (charger, MCP2515): %s\n", c_ok ? "up" : "FAILED");

  healthy = v_ok && c_ok;
  vehicle_up = v_ok;
  if (!healthy) {
    // Both segments are severed either way -- the board is physically in the
    // bus. Say so loudly rather than pretending to bridge; a half-open bridge
    // is worse than an obvious failure.
    INTP_PRINTLN("BRIDGE DOWN -- one or both segments are not bridged.");
    if (v_ok) {
      // Spec 2.1 / 8.2 (B-7d): the vehicle controller came up, so say so on
      // the vehicle bus. A board that failed to start and a board that is
      // not fitted look identical in a truck log otherwise, and the two call
      // for different repairs.
      INTP_PRINTLN("vehicle side is up: 0x7F4 will report the bridge failed.");
    }
  }

  configDefaults(cfg);
  static InterposerCore instance(cfg, millis());
  core = &instance;

  last_tick_ms = millis();
  last_status_ms = last_tick_ms;

  // Spec 2.3 (user, 2026-10-13): ONE round of the 8.2 status frames at
  // power-up, so a log shows which software is on the board, and then the
  // vehicle port goes to listen-only and stays there until the charger
  // speaks. The round is sent from here and not from the core because a
  // core cannot know that a board has just booted; the mode after it is the
  // core's, and applyVehicleMode() reads it.
  //
  // ALL FOUR FRAMES WHETHER OR NOT THE BRIDGE CAME UP (spec d8c9e87d058abd52,
  // 8.2's B-7d row, user 2026-10-13): a board whose controllers did not both
  // start "sends, if the vehicle-side controller is up, the power-up round of
  // all four status frames (2.3) with the bridge reported failed, and then
  // stays in listen-only". The older wording said 0x7F4 alone on a failed
  // start, on the ground that the other three carry observations and counters
  // that mean nothing from a board that is not bridging; the ruling takes the
  // round as one indivisible thing instead, which also means a log needs no
  // special case to read it.
  //
  // 2.3 records this timing as OPEN: at power-up a truck logger will
  // probably not be listening yet. It stays here until the user rules.
  if (vehicle_up) {
    last_diag_ms = millis();
    const uint32_t dtf_before = diag_tx_fail;
    sendDiag(last_diag_ms, false);   // false = all four, not 0x7F4 alone
    last_diag_state = core->state();

    // WAIT FOR THE ROUND TO LEAVE BEFORE THE SWITCH HOLDS IT (spec 2.3
    // at 4f5168ae66fd2c62, user 2026-10-13). sendDiag() only QUEUES the
    // four frames; applyVehicleMode() below switches the port to
    // listen-only, and the kept-driver switch removes what is still queued
    // (twai_port T17; the board's own frames, so onVehicleHeld() counts them
    // as own). Without this wait the round does not reach the wire. When
    // the switch was a teardown, before spec 2.4's kept-driver switch, the
    // L2 tests with the fake modelling airtime put 0 of 4 out, and a bench
    // boot with an acknowledging adapter put 1 of 4 -- the one frame
    // already in the controller's TX buffer.
    //
    // "Sent" means the CONTROLLER reported it transmitted, which on CAN
    // means another node acknowledged it. A send() that returned true only
    // means the driver took it.
    //
    // THE DEADLINE IS WHAT ENDS THE NO-ACKNOWLEDGER CASE, not a failure:
    // with automatic retransmission a frame nobody acknowledges raises no
    // TX_FAILED at all, it just keeps retrying (reviewer, 2026-10-14). So
    // on a quiet vehicle segment this spends the full 50 ms and reports 0,
    // which is the specified outcome rather than a fault.
    // POLL WITH delayMicroseconds(), NOT A BARE SPIN. The host harness's
    // clock is virtual and only moves when something advances it, so a
    // `while (micros() - t0 < bound)` spin never ends there -- it hung the
    // L2 suite on the first boot when this was written that way.
    // Arduino.h's shim advances the virtual clock in delay() and
    // delayMicroseconds() for exactly this reason, which is how setMode()'s
    // own polling timeout is reachable in a test, and on the board they are
    // a real delay. twai_port_poll_alerts() still runs each pass, so a
    // bus-off during the wait is seen by the one alert reader (twai_port
    // T5), as the loop's service pass would. The port does not recover it
    // (spec 2, B-7c), and applyVehicleMode() below then requests no switch.
    //
    // THE COUNT COMES FROM THE DRIVER'S QUEUE, NOT FROM TX_SUCCESS
    // (reviewer, 2026-10-14). The alert is a bit, so completions between
    // polls collapse into one and the count would read low -- misleading in
    // the direction that matters for "did the board think this went out",
    // and it would also keep the wait running to the deadline for nothing.
    // tx_pending is the driver's msgs_to_tx, frames queued OR awaiting
    // completion, and a frame leaves it by succeeding or by failing, so the
    // arithmetic below is exact however many alerts collapsed.
    //
    // DELTAS WITHIN ONE INSTALL (spec 2.4, kept from before port step 2b):
    // twai_port's counts carry across reinstalls (T7), and the round is
    // inside the first install, so the counts taken before it and after it
    // differ by this round's figures and nothing else.
    const uint32_t queued = 4 - (diag_tx_fail - dtf_before);
    const can_port_status_t before = vehicle.status();
    const uint32_t t_round_us = micros();
    while (vehicle.status().tx_pending > 0 &&
           micros() - t_round_us < ROUND_WAIT_US) {
      delayMicroseconds(ROUND_POLL_US);
      (void)twai_port_poll_alerts();
    }
    boot_round_wait_us = micros() - t_round_us;
    // `queued` rather than a literal 4: if a send() had been refused the
    // frame was never on the wire and must not be counted as sent. It
    // cannot happen today -- the TX queue is 32 deep and nothing else has
    // sent yet -- but a literal would quietly over-report if it ever did.
    //
    // THE COUNT IS EXACT ACROSS A BUS-OFF RECOVERY INSIDE THE WAIT, and it
    // took the third term to make it so (reviewer, 2026-10-14). A queued
    // frame leaves msgs_to_tx three ways: it succeeds, it fails, or a
    // recovery DISCARDS it -- twai_initiate_recovery "reset[s] the TX
    // queue, clearing any messages pending transmission". A discard is in
    // neither msgs_to_tx afterwards nor tx_failed_count, so counting only
    // the first two terms booked discarded frames as SENT: the one way this
    // figure could be wrong in the over-reporting direction.
    // tx_discarded_bus_off is the port's count of what recovery threw away,
    // read before the discard happens (T7). The vehicle port never
    // recovers (spec 2, B-7c), so the term is 0.
    const can_port_status_t after = vehicle.status();
    const uint32_t gone = after.tx_pending
                          + (after.tx_failed - before.tx_failed)
                          + (after.tx_discarded_bus_off
                             - before.tx_discarded_bus_off);
    boot_round_sent = (gone >= queued) ? 0 : (uint8_t)(queued - gone);
    bridgeWatchReset();
  }
  // ONE SERVICE PASS BEFORE ANYTHING CAN BE QUEUED TOWARD THE CHARGER
  // (reviewer, 2026-10-15). There IS such a path in setup():
  // applyVehicleMode() below drains the vehicle driver into the core and
  // dispatches what the core emits, so mcp2515_port_send() is reachable
  // from here -- dispatch() calls charger.send() -- before loop()'s first
  // charger.service(). The vehicle port's receive (twai_port_receive)
  // reads twai_receive() directly and needs no service() call of its own,
  // so on the truck there are frames waiting by the time we get here.
  //
  // Spec 2.2's ageing clock is the `t_ms` the port was last given, and
  // before the first pass that is 0 -- so a frame queued here would be
  // stamped 0, be older than CHARGER_TX_MAX_AGE_MS the instant the clock
  // caught up, and be aged out immediately (mcp2515_port M5, M8). That
  // would discard exactly the frames this drain exists to save. Seeding it
  // costs one service pass, a few SPI instructions, inside a boot window
  // that already holds the status round's 50 ms wait.
  //
  // AS LATE AS POSSIBLE, not right after begin(): a seed taken before the
  // round's wait would itself be up to 50 ms stale by the time the drain
  // queues anything, which is the same defect with a smaller number. The
  // same instant is handed to both ports and to applyVehicleMode(), so the
  // stamp and the comparison that reads it cannot disagree.
  const uint32_t boot_pass_ms = millis();
  vehicle.service(boot_pass_ms);
  charger.service(boot_pass_ms);
  applyVehicleMode(boot_pass_ms);
  boot_window_us = micros() - veh_up_us;
  bridgeWatchReset();
  INTP_PRINTF("spec 2.3: vehicle port in normal mode for %lu us at boot, "
              "round %u of 4 sent in %lu us\n",
              (unsigned long)boot_window_us, (unsigned)boot_round_sent,
              (unsigned long)boot_round_wait_us);
#ifdef INTP_LOOP_TIME
  // The looptime build (above): setup()'s time, the switch fallbacks so
  // far (a fallback at boot is setup's), the timing's own cost, and the
  // first line a second from here.
  lt_setup_us = (uint32_t)(esp_timer_get_time() - lt_setup_t0);
  lt_fallbacks_seen = vehicle.status().switch_fallbacks;
  lt_forced_seen = twai_port_forced_fallbacks();
  lt_cost_ns = ltMeasureCost();
  INTP_PRINTF("looptime build: setup_us=%lu cost_ns=%lu (per pass, %lu passes)\n",
              (unsigned long)lt_setup_us, (unsigned long)lt_cost_ns,
              (unsigned long)LT_COST_PASSES);
  last_lt_ms = millis();
  bridgeWatchReset();
#endif
}

void loop() {
#ifdef INTP_LOOP_TIME
  LoopPassTimer lt_pass;   // the looptime build: times this pass (above)
#endif
  // Spec 2.3: the task watchdog, reset at the start of every pass, a
  // healthy board's or not (task_watchdog.h). A pass that does not end
  // within T panics the board.
  bridgeWatchReset();
  const uint32_t t_ms = millis();

  // Spec 8.3: the zero-length USB packet after the last pass's output, if
  // the host has taken it (usb_zlp.h). Here, before the !healthy return
  // below, so a board that did not start sends it after its boot lines.
  INTP_ZLP_SERVICE();

#ifdef INTP_LOOP_TIME
  // The looptime line (above), here, before the !healthy return below, so a
  // board that did not start prints it too.
  if ((uint32_t)(t_ms - last_lt_ms) >= LT_INTERVAL_MS) {
    last_lt_ms = t_ms;
    ltPrint(t_ms);
  }
  // F<n> and S<ms> (above): one byte per pass, as the witness reads its
  // commands, so the work per pass stays bounded; each byte goes to both
  // parsers. The answer line confirms the arming, or comes before the
  // stall.
  if (Serial.available() > 0) {
    const int ch = Serial.read();
    uint32_t n = 0;
    if (lt_force_cmd.feed(ch, n)) {
      twai_port_force_fallback(n);
      INTP_PRINTF("looptime force: armed=%lu\n", (unsigned long)n);
    }
    uint32_t ms = 0;
    if (lt_stall_cmd.feed(ch, ms)) {
      if (stallTaken(ms)) {
        const int64_t t0_us = esp_timer_get_time();
        INTP_PRINTF("looptime stall: ms=%lu\n", (unsigned long)ms);
        LT_CAUSE(LT_STALL);
        intp_looptime_stall(t0_us, ms);
      } else {
        INTP_PRINTF("looptime stall: refused ms=%lu max=%lu\n",
                    (unsigned long)ms, (unsigned long)LT_STALL_MAX_MS);
      }
    }
  }
#endif

#ifdef INTP_ORDER_WITNESS
  // BENCH ONLY, and compiled out of every flight image with the rest
  // of the witness. 'w' dumps, 'W' resets the window. Reading one byte
  // per pass rather than draining the buffer keeps the cost per loop
  // bounded -- the bridge loop is the one place in this firmware that
  // must not acquire an unbounded piece of work (spec 8.3 made the
  // same argument about a blocked CDC write).
  if (Serial.available() > 0) {
    const int ch = Serial.read();
    if (ch == 'w') witnessDump();
    if (ch == 'W') {
      mcp2515_port_witness_reset();
      INTP_PRINTLN("*** WITNESS BUILD -- window reset ***");
    }
  }
#endif

  vehicle.service(t_ms);
  charger.service(t_ms);

  if (!healthy) {
    // Spec 2.1 / 8.2 (B-7d), as 2.3 amends it (user, 2026-10-13): the
    // failed start is reported by the ONE round sent at power-up, and the
    // port then stays in listen-only, because no charger frame can arrive
    // to take it out of it. So there is nothing to send from here and
    // nothing that could change the mode.
    //
    // Until 2.3 this repeated 0x7F4 once a second for as long as the board
    // was powered. On a truck that is a frame a second on the vehicle
    // segment from a board that is not bridging, which is the case 2.3
    // exists to remove.
    return;
  }

  accrueChargerTxFailures();   // spec 2.2, before this pass can fail anything

  EmitList out;
  RxFrame f;

  // Vehicle -> core. Bounded per iteration so a burst on one side cannot
  // starve the other; whatever is left stays in the driver queue.
  for (uint8_t i = 0; i < 16 && vehicle.receive(f); i++) {
    out.clear();
    core->onVehicleFrame(f.id, f.ext, f.data, f.len, t_ms, out);
    dispatch(out);
  }

  for (uint8_t i = 0; i < 16 && charger.receive(f); i++) {
    out.clear();
    core->onChargerFrame(f.id, f.ext, f.data, f.len, t_ms, out);
    applyVehicleMode(t_ms);   // spec 2.3: the port switches first...
    dispatch(out);            // ...and then forwards that frame
  }

  if ((uint32_t)(t_ms - last_tick_ms) >= TICK_INTERVAL_MS) {
    last_tick_ms = t_ms;
    out.clear();
    core->tick(t_ms, out);
    // Spec 2.3: the tick is where the port goes BACK to listen-only, 2 s
    // after the last charger frame -- the condition is the absence of a
    // frame, so no frame path can notice it.
    applyVehicleMode(t_ms);
    dispatch(out);
  }

  if (core->eventCount()) reportEvents();

  // Diagnostics: one STATUS frame the moment the state changes, and all
  // four frames plus the serial line every second (spec 8.2 / 8.3).
  if (core->state() != last_diag_state) {
    last_diag_state = core->state();
    sendDiag(t_ms, true);
  }
  if ((uint32_t)(t_ms - last_diag_ms) >= DIAG_INTERVAL_MS) {
    last_diag_ms = t_ms;
    sendDiag(t_ms, false);
  }

  if ((uint32_t)(t_ms - last_status_ms) >= STATUS_INTERVAL_MS) {
    last_status_ms = t_ms;
    status(t_ms);
  }
}
