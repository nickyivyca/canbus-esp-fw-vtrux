// Stage 0a -- controller and physical-layer diagnostic.
//
// Written 2026-09-10 after the first Stage 0 run failed every cross-port check
// with TWAI err=95812 and the MCP2515 TX ring pinned full. Both of those are
// what you see when nothing ACKs a transmission -- and "the jumper is not
// connected" and "the controller never reached normal mode" produce IDENTICAL
// symptoms. This separates them, then narrows the physical case further.
//
// Phase 1, self-reception -- needs no jumper, but is not wireless:
//   MCP2515  CANCTRL REQOP=010, TX routed to RX inside the chip, TXCAN idle
//   TWAI     TWAI_MODE_NO_ACK + self-reception request. This is not an
//            internal loopback: the controller drives its TX pin, so every
//            frame goes out through the transceiver onto CAN1's segment, and
//            whatever else is on that segment sees it.
//
//   loopback PASS, cross-port FAIL  -> drivers are fine, the problem is physical
//   loopback FAIL                   -> the driver is wrong, ignore the wiring
//
// Phase 2, physical layer. Normal mode cannot test one direction at a time on a
// two-node bus: each node needs the other to ACK before either reports success,
// so a single break makes BOTH directions fail identically. These break that
// symmetry -- raw GPIO for the bit level, and a NO_ACK transmitter paired with
// a listen-only receiver for the frame level.
//
// The diag variant: from charge-interposer/firmware/ in an exported ESP-IDF
// shell (firmware/README.md),
//     idf.py -B build/diag -D INTP_VARIANT=diag build flash monitor

#include <stdint.h>

#include "board_io.h"
#include "board_ports.h"
#include "charger_port.h"
#include "driver/gpio.h"
#include "port_view.h"
#include "twai_port.h"
#include "vehicle_port.h"

using namespace interposer;

// The pins are the board layer's (board_ports.h).
static const VehiclePins VEH = vehiclePins();
static const int CAN1_TX_GPIO = VEH.tx;
static const int CAN1_RX_GPIO = VEH.rx;

// Phase 2's raw GPIO, with ESP-IDF's GPIO driver, as the Arduino core's
// pinMode(), pinWrite() and pinRead() did it: a plain output or a
// plain input, no pull, no interrupt. gpio_config() also takes the pin back
// from the TWAI controller's signal to the GPIO's own.
static void pinMode(int pin, gpio_mode_t mode) {
  gpio_config_t c = {};
  c.pin_bit_mask = 1ULL << pin;
  c.mode = mode;
  c.pull_up_en = GPIO_PULLUP_DISABLE;
  c.pull_down_en = GPIO_PULLDOWN_DISABLE;
  c.intr_type = GPIO_INTR_DISABLE;
  (void)gpio_config(&c);
}
static void pinWrite(int pin, int level) {
  (void)gpio_set_level((gpio_num_t)pin, (uint32_t)level);
}
static int pinRead(int pin) { return gpio_get_level((gpio_num_t)pin); }
static const int HIGH = 1;
static const int LOW = 0;

static const uint32_t BITRATE = 500000UL;

// CAN1 is the shared vtrux/twai_port, through vtrux/can_port (spec 2.4,
// port step 2b), installed in no-ACK self-test, the chip's loopback: each
// frame sent is also received, and twai_port sets the self-reception flag
// on every send (T2). It takes the same pins from the board (B5) that
// phase 2 drives by hand once the driver is torn down.
static PortView can1(VEHICLE_PORT);
// CAN2 is vtrux/mcp2515_port behind vtrux/can_port (charger_port.h, spec
// 2.4): frames, bring-up, teardown and the normal and listen-only modes go
// through can_port, as the bridge's do. The chip's internal loopback is no
// can_port mode, so phase 1 sets the port up in it (mcp2515_port M2), and
// the chip's state is mcp2515_port's status read.
static PortView can2(CHARGER_PORT, mcp2515_port_clock);

static uint16_t checks_run = 0;
static uint16_t checks_failed = 0;

static void check(bool ok, const char* what) {
  checks_run++;
  if (!ok) checks_failed++;
  con_printf("  [%s] %s\n", ok ? "PASS" : "FAIL", what);
}

struct Probe {
  uint32_t id;
  bool ext;
  uint8_t len;
  const char* what;
};

static const Probe PROBES[] = {
    {0x410, false, 8, "std 0x410"},
    {0x7FF, false, 8, "std 0x7FF (max std id)"},
    {0x18EFC000, true, 8, "ext 0x18EFC000 (command frame)"},
    {0x1FFFFFFF, true, 8, "ext 0x1FFFFFFF (max ext id)"},
    {0x000, false, 0, "std 0x000, DLC 0"},
};

// --- phase 1: internal loopback ------------------------------------------

// Send on a port and receive on the SAME port. No wire involved.
static void phaseSelfLoop(CanPort& p, const char* label) {
  con_printf("\n-- internal loopback, %s --\n", label);
  for (uint8_t i = 0; i < sizeof(PROBES) / sizeof(PROBES[0]); i++) {
    const Probe& pr = PROBES[i];
    uint8_t payload[8];
    for (uint8_t k = 0; k < pr.len; k++) payload[k] = (uint8_t)(0x50 + k + i);

    const bool queued = p.send(pr.id, pr.ext, payload, pr.len);

    RxFrame f;
    bool got = false;
    const uint32_t end = now_ms() + 80;
    while ((int32_t)(now_ms() - end) < 0 && !got) {
      p.service(now_ms());
      if (p.receive(f)) got = true;
    }

    bool ok = queued && got;
    if (ok) ok = (f.id == pr.id && f.ext == pr.ext && f.len == pr.len);
    for (uint8_t k = 0; ok && k < pr.len; k++) {
      if (f.data[k] != payload[k]) ok = false;
    }
    if (!ok) {
      con_printf("       queued=%d got=%d", queued ? 1 : 0, got ? 1 : 0);
      if (got) {
        con_printf(" id=%lX ext=%d dlc=%u", (unsigned long)f.id,
                      f.ext ? 1 : 0, f.len);
      }
      con_println("");
    }
    check(ok, pr.what);
  }
}

// The chip's state as mcp2515_port reports it. Its bring-up reads back the
// mode, the bit timing and the interrupt enables before it reports up (M3),
// so "up" in a mode is that mode read back from the chip; a failed bring-up
// names its step.
static void dumpMcpState(const char* when) {
  static const char* const MODES[] = {"normal", "listen-only", "loopback"};
  static const char* const STEPS[] = {"none", "reset", "config", "mode"};
  const mcp2515_port_mode_t m = mcp2515_port_mode();
  const mcp2515_port_step_t st = mcp2515_port_last_step();
  const mcp2515_port_status_t s = chargerStatus();
  con_printf("  MCP2515 (%s):\n", when);
  con_printf("    up=%d mode=%s failed-step=%s\n", s.up ? 1 : 0,
                (unsigned)m < 3 ? MODES[m] : "?",
                (unsigned)st < 4 ? STEPS[st] : "?");
  con_printf("    TEC=%u REC=%u EFLG=%02X busOff=%d\n", s.tec, s.rec,
                s.eflg, s.bus_off ? 1 : 0);
}

// --- phase 2: the physical layer -----------------------------------------

// Transceiver 1, by hand. With the TWAI driver uninstalled, GPIO7 is just an
// output into the MCP2562 TXD pin and GPIO6 just an input from its RXD pin. A
// CAN transceiver keeps its receiver live and sees the bus it is itself
// driving, so pulling TXD low must show up on RXD. If it does not, that
// transceiver is dead, unpowered, or parked in standby -- and no amount of
// rewiring fixes it.
static void phaseTransceiverEcho() {
  con_println("\n-- transceiver 1 (CAN1) local echo, raw GPIO --");
  pinMode(CAN1_TX_GPIO, GPIO_MODE_OUTPUT);
  pinMode(CAN1_RX_GPIO, GPIO_MODE_INPUT);

  pinWrite(CAN1_TX_GPIO, HIGH);  // recessive
  delay_us(200);
  const int rec = pinRead(CAN1_RX_GPIO);

  pinWrite(CAN1_TX_GPIO, LOW);  // dominant
  delay_us(200);
  const int dom = pinRead(CAN1_RX_GPIO);

  pinWrite(CAN1_TX_GPIO, HIGH);  // leave the bus recessive
  delay_us(200);

  con_printf("     TXD recessive -> RXD %d (want 1)\n", rec);
  con_printf("     TXD dominant  -> RXD %d (want 0)\n", dom);
  check(rec == HIGH && dom == LOW, "CAN1 transceiver drives and echoes the bus");
}

// Does anything the MCP2515 transmits physically reach the CAN1 receiver? The
// MCP2515 is in normal mode with nothing to ACK it, so it retries the same
// frame forever -- which is exactly the continuous carrier this test wants.
// CAN1 TXD is held recessive so it contributes nothing of its own.
static void phaseBusActivityFromCan2() {
  con_println("\n-- bus activity from CAN2, sampled on CAN1 RXD --");
  pinWrite(CAN1_TX_GPIO, HIGH);
  pinMode(CAN1_RX_GPIO, GPIO_MODE_INPUT);

  uint8_t payload[8] = {0xDE, 0xAD, 0xBE, 0xEF, 0, 0, 0, 0};
  for (uint8_t i = 0; i < 8; i++) can2.send(0x123, false, payload, 8);
  can2.service(now_ms());

  uint32_t samples = 0, lows = 0, transitions = 0;
  int prev = pinRead(CAN1_RX_GPIO);
  const uint32_t end = now_ms() + 50;
  while ((int32_t)(now_ms() - end) < 0) {
    const int v = pinRead(CAN1_RX_GPIO);
    if (v != prev) {
      transitions++;
      prev = v;
    }
    if (v == LOW) lows++;
    samples++;
  }
  con_printf("     %lu samples over 50 ms: %lu low, %lu transitions\n",
                (unsigned long)samples, (unsigned long)lows,
                (unsigned long)transitions);
  check(transitions > 0,
        "CAN2 transmissions reach CAN1 (wire + both transceivers)");
}

// Frame level, one direction only: CAN1 transmits in NO_ACK (so a missing ACK
// is not an error and it neither retries nor emits an error frame) while CAN2
// listens without ACKing. If the bits get through, real frames are received.
static void phaseOneWay() {
  con_println("\n-- one-way frames: CAN1 (NO_ACK) -> CAN2 (listen-only) --");
  uint8_t payload[8] = {1, 2, 3, 4, 5, 6, 7, 8};
  uint32_t got = 0;
  for (uint8_t i = 0; i < 10; i++) {
    can1.send(0x321, false, payload, 8);
    const uint32_t end = now_ms() + 20;
    RxFrame f;
    while ((int32_t)(now_ms() - end) < 0) {
      can1.service(now_ms());
      can2.service(now_ms());
      while (can2.receive(f)) got++;
    }
  }
  con_printf("     sent 10, CAN2 received %lu\n", (unsigned long)got);
  check(got > 0, "CAN1 -> CAN2 carries frames");
}

void setup() {
  // The console as the bridge has it (board_io.h): ESP-IDF's USB
  // Serial/JTAG driver with a 2048 B TX ring, which never waits on the host
  // (spec 8.3): a line with no room is dropped whole. The ring's size is
  // reasoned at INTP_CDC_TX_RING_BYTES in main.cpp (reviewer, 2026-10-14).
  (void)con_begin(2048);
  delay_ms(1500);
  con_println("\n\n=== ESP32-CAN-X2 diagnostic (Stage 0a) ===");
  con_printf("bitrate %lu\n", (unsigned long)BITRATE);

  check(VEH.ok, "the board describes CAN1 as its TWAI port 0");
  // mcp2515_port's setup refuses a port that is not an MCP2515 with a
  // 16 MHz crystal (M2). Set up in the chip's loopback for phase 1.
  const bool chg_set = chargerSetup(MCP2515_PORT_MODE_LOOPBACK);
  check(chg_set, "the board describes CAN2 as an MCP2515, 16 MHz, set up");
  if (!VEH.ok || !chg_set) {
    // Phase 2 drives CAN1's pins by hand: never on pins the board did not give.
    con_println("\nThe board's ports are not as this firmware expects; "
                   "nothing else runs.");
    return;
  }

  // --- phase 1 ---
  con_println("\n### phase 1: drivers, self-reception (TWAI transmits on CAN1) ###");
  check(vehicleSetup(CAN_PORT_MODE_NO_ACK_SELF_TEST) && can1.begin(BITRATE),
        "CAN1 (TWAI) began in NO_ACK self-test mode");
  check(can2.begin(BITRATE), "CAN2 (MCP2515) began in loopback mode");
  dumpMcpState("after begin, expect up in loopback");
  phaseSelfLoop(can1, "TWAI (self-reception)");
  phaseSelfLoop(can2, "MCP2515 (internal loopback)");
  const uint16_t phase1_failed = checks_failed;

  // --- phase 2 needs different modes, so tear both ports down first ---
  con_println("\n### phase 2: physical layer ###");
  (void)twai_port_teardown();
  (void)can_port_down(CHARGER_PORT);

  // Normal mode, recorded while down for the next bring-up (M4).
  check(can_port_set_mode(CHARGER_PORT, CAN_PORT_MODE_NORMAL) == ESP_OK &&
            can2.begin(BITRATE),
        "CAN2 re-began in normal mode");

  phaseTransceiverEcho();
  phaseBusActivityFromCan2();

  (void)can_port_down(CHARGER_PORT);
  check(can_port_set_mode(CHARGER_PORT, CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK &&
            can2.begin(BITRATE),
        "CAN2 re-began in listen-only mode");
  // Still recorded in no-ACK self-test from phase 1: a teardown changes no
  // mode (twai_port T4).
  check(twai_port_mode() == CAN_PORT_MODE_NO_ACK_SELF_TEST &&
            can1.begin(BITRATE),
        "CAN1 re-began in NO_ACK mode");
  phaseOneWay();

  dumpMcpState("final");
  const can_port_status_t s1 = can1.status();
  con_printf("  TWAI TEC=%lu REC=%lu busOff=%d\n", (unsigned long)s1.tec,
                (unsigned long)s1.rec, s1.bus_off ? 1 : 0);

  con_printf("\n=== %u checks, %u failed ===\n", checks_run, checks_failed);
  if (phase1_failed) {
    con_println("A DRIVER is at fault. Fix that before touching wiring.");
  } else if (checks_failed) {
    con_println("Drivers are sound; the fault is PHYSICAL. Read phase 2:");
    con_println("  echo FAIL            -> CAN1 transceiver dead or in standby");
    con_println("  echo PASS, rest FAIL -> break between CAN2 and CAN1");
  } else {
    con_println("Drivers and both directions of the wire are good.");
  }
}

void loop() {
  delay_ms(1000);
}
