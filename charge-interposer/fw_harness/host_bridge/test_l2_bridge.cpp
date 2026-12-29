// Spec 9.1 L2: the REAL bridge loop, on the host, against both fakes.
//
// This compiles `src/main.cpp` itself -- `setup()` and `loop()`, the
// file-static ports, the actual dispatch and diagnostics -- and drives it
// on the virtual clock. Nothing is reimplemented, which is the point: the
// diagnostic cadence, the spec 2.2 counter and spec 8.2's `bridge_ok` are
// properties of that file, and a test that reproduced them would be
// checking its own copy.
//
// BUILT WITH -DINTP_NO_SERIAL=1, so it exercises the TRUCK image's code
// path -- the one that actually goes in the vehicle. Spec 9's scenarios
// read the diagnostic CAN frames rather than the serial text, so nothing
// here needs the prints, and `intp_serial` reading 0 is what identifies a
// truck image on the wire.
//
// ONE PROCESS PER CASE. `main.cpp` keeps its state in file statics with no
// way to reset them, and the answer is NOT to grow a reset hook in flight
// code for the harness's benefit: `run.sh` invokes this binary once per
// case name, so every case starts from genuinely fresh statics. The
// failed-start case could not exist at all otherwise -- it needs a boot
// where begin() fails, which a chained lifetime cannot give.
//
// THE COVERAGE ASSERTION. Every case that bridges asserts the receive
// paths were actually EXERCISED -- frames read out of the MCP2515's
// buffers, and frames handed out by the TWAI driver. The INT pin went
// unmodelled and the entire MCP2515 receive path never ran, with every
// suite green; counting the readings that exercise the term is the only
// thing that would have said so.

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <string>
#include <utility>
#include <map>
#include <vector>

#include "chip_view.h"   // the MCP2515 fake, shared/mcp2515_port/test (M14)
#include "esp_app_desc.h"
#include "host_clock.h"
#include "l3_replay.h"
#include "machine.h"
#include "twai_fake.h"
#include "twai_port.h"   // the shared vehicle port's own counters (T7)

// main.cpp's entry points. Declared rather than #included: it has no
// header, and declaring them is what a hosted firmware test does.
void setup();
void loop();
// Spec 2.3 (4f5168ae): the power-up round's count and wait, read-only from
// main.cpp (reviewer's ruling (c), 2026-10-14: L2 reads the value here,
// the bench checks that the serial line prints the same).
uint8_t intpBootRoundSent();
uint32_t intpBootRoundWaitUs();
// Spec 8.3 (6505ded27e460190; its 1 Hz text unchanged since a9a8c36c) and
// 2.3: the 1 Hz diag report, counted by main.cpp whether or not a status
// frame goes with it (implementor, a329f40). It counts the REPORT, not
// printed bytes: this build has INTP_NO_SERIAL, so that the line reaches
// a host is bench evidence only (E10, 59.1/min on the board clock).
uint32_t intpDiagReports();
// Spec 6.1 / 8.3: main.cpp's count of session-boundary LINES (implementor,
// 5f925bd), readable across clearEvents() -- the event buffer cannot show
// a collapse, because the board empties it every pass.
uint32_t intpBoundaryLogs();
// Spec 8.2, schema 5 (user, 2026-11-23): "the packer's misfit count is
// always 0, and a misfit is a defect". main.cpp's sum of the packer's
// misfits since boot (implementor, 404a6932); every case ends by checking
// it is 0 (main()).
uint32_t intpDiagMisfits();

using mcpfake::ChipView;
using twaifake::fake;

static int failures = 0;
// Checks whose premise did not hold, so they were not judged (the
// charge-interposer reviewer, 2026-12-05, item C Q1). A case with one is
// neither PASS nor FAIL: main() exits 3 and prints no "all checks OK".
static int not_judged = 0;

static void check(bool cond, const char* what) {
  std::printf(cond ? "  ok  %s\n" : "FAIL  %s\n", what);
  if (!cond) failures++;
}

static void notJudged(const char* what) {
  std::printf("NOT JUDGED  %s\n", what);
  not_judged++;
}

namespace {

const uint32_t DIAG_STATUS = 0x7F4;
const uint32_t DIAG_OBSERVED = 0x7F5;
const uint32_t DIAG_COUNTERS = 0x7F6;
const uint32_t DIAG_BUILD = 0x7F7;

// 0x7F4 B4 bit assignments, from interposer_diag_schema.md section 2.
// Spelled out because an earlier draft guessed bit 1 for bridge_ok --
// which is chg_seen_charging -- and the "bridge_ok cleared" check then
// passed on a bit that is never set here.
const uint8_t FLAG_BRIDGE_OK = 0x40;   // B4 bit 6
const uint8_t FLAG_SERIAL = 0x80;      // B4 bit 7

ChipView* g_chip = nullptr;

void runBridge(uint32_t ms, uint32_t step_us = 250) {
  const uint64_t until = g_chip->micros() + (uint64_t)ms * 1000;
  while (g_chip->micros() < until) {
    loop();
    g_chip->advance(step_us);
  }
  loop();
}

const std::vector<twaifake::Frame>& vehSent() { return fake().sent(); }

const twaifake::Frame* lastFrom(uint32_t id) {
  const std::vector<twaifake::Frame>& s = vehSent();
  for (size_t i = s.size(); i > 0; i--)
    if (s[i - 1].id == id) return &s[i - 1];
  return nullptr;
}

// The vehicle port's own count of sends refused for any reason but a full
// queue: the port down, listen-only, bus-off or an invalid frame (twai_port
// T6/T7 tx_refused; spec 2.4). Since port step 2b the board sends through
// twai_port, which may refuse a send before it reaches twai_transmit, so
// the fake's call counts alone cannot show that the board did not TRY
// (the charge-interposer reviewer's 2b ruling (c), 2026-11-08). Read with
// twai_port_status(), which works whether or not the driver is installed.
// UINT32_MAX if the read fails, which no comparison below takes as a pass.
uint32_t vehTxRefused() {
  can_port_status_t s;
  std::memset(&s, 0, sizeof(s));
  if (twai_port_status(&s) != ESP_OK) return UINT32_MAX;
  return s.tx_refused;
}

// The self-check that makes "no rise in tx_refused" a reading: one frame
// sent straight to the port in the state the case is in (down, or
// listen-only) must be refused AND counted. Run after a case's judged
// checks, since it is itself an attempt.
void checkTxRefusedCounts(const char* state) {
  twai_message_t m;
  std::memset(&m, 0, sizeof(m));
  m.identifier = 0x18FF00E5;
  m.extd = 1;
  m.data_length_code = 8;
  const uint32_t r0 = vehTxRefused();
  const esp_err_t e = twai_port_send(&m, 0);
  const uint32_t r1 = vehTxRefused();
  std::printf("  --  self-check, %s: twai_port_send -> %d, tx_refused %u -> "
              "%u\n", state, (int)e, r0, r1);
  std::string what = std::string("counter self-check: a send refused while ") +
                     state + " is counted in the port's tx_refused";
  check(e != ESP_OK && r0 != UINT32_MAX && r1 == r0 + 1, what.c_str());
}

// The vehicle CONTROLLER's mode, not the driver's (the charge-interposer
// reviewer, 2026-12-02, for the bridge's kept-driver switch). With twai_port
// T14 the driver stays installed in normal mode and the port reaches
// listen-only through the controller's registers, so the driver's install
// mode (fake().mode(), twai_fake_mode()) reads normal throughout. Every
// "listen-only" and "normal" below is the mode register
// (twai_fake_hw_mode()) of a controller that is running and out of reset
// mode. That reading holds for T4's teardown switch too: the controller
// takes the install's mode at twai_start().
bool vehListenOnly() {
  return twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY &&
         fake().state() == TWAI_STATE_RUNNING && !twai_fake_in_reset_mode();
}
bool vehNormal() {
  return twai_fake_hw_mode() == TWAI_MODE_NORMAL &&
         fake().state() == TWAI_STATE_RUNNING && !twai_fake_in_reset_mode();
}
// For the printed lines: 1 normal, 2 listen-only (the mode register), 0 a
// controller stopped, in reset mode or not installed.
int vehModeShown() { return vehNormal() ? 1 : vehListenOnly() ? 2 : 0; }

// Each change of the mode register, with the host-clock time the fake first
// read the clock after it. The fake reads the clock at every entry point
// (twai_fake.h, "the clock adapter"), so the time is that of the next driver
// or register call after the write. Logged by a clock adapter wrapped around
// the host clock, set in boot(); twai_fake_hw_mode() is a plain read of the
// register, so the adapter does not re-enter the fake; so is
// twai_fake_installed(). The register reads normal after twai_fake_reset()
// with no driver, so each entry carries whether a driver was installed.
struct HwModeChange {
  uint64_t t_us;
  twai_mode_t mode;
  bool installed;
};
std::vector<HwModeChange> g_hw_modes;
int64_t watchedClock(void*) {
  const uint64_t now = hostclock::micros();
  const twai_mode_t m = twai_fake_hw_mode();
  const bool inst = twai_fake_installed();
  if (g_hw_modes.empty() || g_hw_modes.back().mode != m ||
      g_hw_modes.back().installed != inst)
    g_hw_modes.push_back({now, m, inst});
  return (int64_t)now;
}

// twai_transmit() calls while the controller's mode register reads
// listen-only, with a driver installed: the twai_fake tx hook sees every call
// before any check (twai_fake.h). The fake's own listenOnlyTxAttempts()
// counts calls while the DRIVER is listen-only, which with T14 never happens,
// so it cannot see a send to a listen-only controller.
uint32_t g_lo_tx_calls = 0;
// Every twai_transmit() call while the controller is bus-off (item C, spec
// 2 B-7c): the fake refuses each for the driver's state, and the hook sees
// it first. For 0x7F4 the bridge_ok bit it carried is kept, in order.
uint32_t g_busoff_tx_calls = 0;
std::string g_busoff_status_ok;
void countListenOnlyTx(const twai_message_t* m, void*) {
  if (twai_fake_installed() && twai_fake_hw_mode() == TWAI_MODE_LISTEN_ONLY)
    g_lo_tx_calls++;
  if (twai_fake_installed() && fake().state() == TWAI_STATE_BUS_OFF) {
    g_busoff_tx_calls++;
    if (m && m->identifier == 0x7F4 && !m->extd && m->data_length_code >= 5)
      g_busoff_status_ok += (m->data[4] & 0x40) ? '1' : '0';
  }
}
uint32_t loTxAttempts() { return g_lo_tx_calls; }

// Spec 2 (B-7c; user, 2026-12-04): "bridge_ok is clear while a controller
// is bus-off". The status frames go out on the vehicle controller, so none
// reaches a wire while it is bus-off. The charge-interposer reviewer's
// ruling (2026-12-05, item C Q1, answer (b)): judge every 0x7F4 the board
// hands the vehicle driver while that side is bus-off; each must carry
// bridge_ok clear. The board need not hand any over: then the check is not
// judged, and the case is not PASS. Read from the tx hook's record since
// the last watchController(). The can-fail is l2_mutations.sh's BO.
void judgeBridgeOkWhileVehBusOff() {
  const size_t n = g_busoff_status_ok.size();
  if (n == 0) {
    std::printf("  --  bridge_ok not judged: no status frame handed over "
                "while bus-off\n");
    notJudged("spec 2 (B-7c): bridge_ok of the 0x7F4s handed to the vehicle "
              "driver while it was bus-off (none handed over)");
    return;
  }
  char msg[200];
  std::snprintf(msg, sizeof(msg), "spec 2 (B-7c): bridge_ok is clear while "
                "a controller is bus-off -- every 0x7F4 handed to the "
                "vehicle driver while it was bus-off carries it clear (%u: "
                "%.40s)", (unsigned)n, g_busoff_status_ok.c_str());
  check(g_busoff_status_ok.find('1') == std::string::npos, msg);
}

// The vehicle port's count of kept-driver switches that fell back to a
// teardown (twai_port T14, T7 switch_fallbacks); UINT32_MAX if unread.
uint32_t vehFallbacks() {
  can_port_status_t s;
  std::memset(&s, 0, sizeof(s));
  if (twai_port_status(&s) != ESP_OK) return UINT32_MAX;
  return s.switch_fallbacks;
}

// Busy waits take virtual time (tester, 2026-12-02). With a clock adapter
// and no wait hook, the fake's esp_rom_delay_us() only counts, and
// esp_timer_get_time() adds the delay without the controller seeing it
// (twai_fake.h, "busy waits"). So a frame on the wire never ended inside
// the kept-driver switch's 1 ms wait (twai_port T17), and every switch to
// listen-only with a frame in transmission fell back to a teardown (T14):
// on item 3 (7c63019a) all four no-ACK switches did, where the S3 fell back
// in none of 20 (T19, run bench_t19_843558ae). The hook moves the one host
// clock to the deadline, as the time passes on the board. g_wait_moves false
// is caseSwitchFallbackCanFail's broken harness: the clock stands still.
bool g_wait_moves = true;
uint32_t g_wait_calls = 0;
// switch-wait-busoff (item C, twai_port T21): the vehicle controller goes
// bus-off at the first busy wait after this is set, the kept-driver
// switch's 1 ms wait for the head frame.
bool g_busoff_in_wait = false;
int64_t g_busoff_in_wait_at = -1;
bool busyWaitMoves(int64_t deadline_us, void*) {
  g_wait_calls++;
  if (g_busoff_in_wait && fake().state() == TWAI_STATE_RUNNING) {
    g_busoff_in_wait = false;
    g_busoff_in_wait_at = (int64_t)hostclock::micros();
    twai_fake_bus_off();
  }
  if (!g_wait_moves) return false;
  const int64_t now = (int64_t)hostclock::micros();
  if (deadline_us > now) g_chip->advance((uint64_t)(deadline_us - now));
  return true;
}

// Spec 2.3's stage (b) exception (user, 2026-11-28): a switch falls back to
// a teardown only when the board's own frame cannot leave its transmit
// buffer within 1 ms. Judged on the port's count (T7 switch_fallbacks) and
// on the fake's: a fallback stops the controller, so a frame still in the
// buffer is cut or dropped at that stop. The can-fail is
// caseSwitchFallbackCanFail.
bool noFallback(const char* label) {
  const uint32_t fb = vehFallbacks();
  const size_t stop_drops = fake().droppedAtStopIds().size();
  const uint32_t cut = fake().txCutByStop();
  std::printf("  --  %s: switch fallbacks %u; at a stop: dropped %u, cut %u; "
              "busy waits %u\n", label, fb, (unsigned)stop_drops, cut,
              g_wait_calls);
  return fb == 0 && stop_drops == 0 && cut == 0;
}

// After fake().hardReset(), which sets the plain host clock and keeps the
// hooks. watchedClock is the one clock, the MCP2515 fake's
// (hostclock::micros()), so this is hostclock::joinTwai() with this test's
// own clock wrapper and wait hook.
void watchController() {
  g_hw_modes.clear();
  g_lo_tx_calls = 0;
  g_busoff_tx_calls = 0;
  g_busoff_status_ok.clear();
  g_wait_calls = 0;
  twai_fake_set_clock(watchedClock, nullptr);
  twai_fake_set_tx_hook(countListenOnlyTx, nullptr);
  twai_fake_set_wait_hook(busyWaitMoves, nullptr);
}

uint32_t countFrom(uint32_t id, size_t from) {
  const std::vector<twaifake::Frame>& s = vehSent();
  uint32_t n = 0;
  for (size_t i = from; i < s.size(); i++)
    if (s[i].id == id) n++;
  return n;
}

// A charger frame. Source address 0xC0, the Bel's own: under spec 2.3
// (d9f49ea6) only an extended data frame with SA 0xC0 switches the vehicle
// port out of listen-only, so every case that expects the board to report
// or to bridge toward the vehicle needs one. PGN 0xFF50 is not one the core
// parses (CHG_STATUS / CHG_INFO / CHG_PILOT are 0xD4 / 0xD9 / 0xD8), so the
// core only forwards it; until 2026-10-13 it was SA 0xE5.
const uint32_t CHG_FRAME_ID = 0x18FF50C0;
void chargerStatus() {
  mcpfake::CanFrame f;
  std::memset(&f, 0, sizeof(f));
  f.id = CHG_FRAME_ID;
  f.ext = true;
  f.len = 8;
  f.data[0] = 12;          // state 12, no faults
  g_chip->deliverFrame(f);
}

// A BMS frame from the vehicle side, so traffic flows both ways and the
// vehicle receive path is exercised too.
void vehicleFrame(uint32_t id) {
  const uint8_t d[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  fake().deliver(id, true, d, 8);
}

// A case's fake setup that must happen after hardReset() and before
// setup() -- e.g. a bus-off armed to strike inside the power-up wait.
void (*g_pre_setup)() = nullptr;

// Wire both models in and boot. Returns after setup().
void boot(bool charger_starts = true, bool vehicle_starts = true,
          bool vehicle_acked = true) {
  fake().hardReset();
  watchController();
  // Frames take airtime on the vehicle wire, so twai_stop's documented
  // discard of the TX queue can bite (twai_fake.h, setWireTime).
  fake().setWireTime(true);
  // Spec 2.3 (4f5168ae): with nothing on the vehicle segment to ACK, the
  // power-up round cannot complete and the switch waits out its 50 ms.
  fake().setAcknowledged(vehicle_acked);
  if (g_pre_setup) g_pre_setup();
  fake().setInstallFails(!vehicle_starts);
  // The charger port reaches the MCP2515 fake through the ESP-IDF SPI and
  // GPIO calls the fake answers (mcp2515_port on the x2's port 1, SPI2),
  // powered on in main() before the case.
  g_chip->setRefuseModeChange(!charger_starts);
  setup();
}

// Every bridging case ends with this. A run that bridged nothing is a run
// that proved nothing, however many assertions it passed.
void assertPathsExercised() {
  std::printf("  --  coverage: chip rxReads=%u, twai framesHandedOut=%u\n",
              g_chip->rxReads(), fake().framesHandedOut());
  check(g_chip->rxReads() > 0,
        "coverage: the MCP2515 receive path actually ran (this was ZERO "
        "while every suite was green -- the INT pin was unmodelled)");
  check(fake().framesHandedOut() > 0,
        "coverage: the TWAI receive path actually ran");
}

void feed(int cycles, uint32_t ms = 100) {
  for (int i = 0; i < cycles; i++) {
    chargerStatus();
    vehicleFrame(0x18FF4AE5);
    runBridge(ms);
  }
}

// --- the cases ------------------------------------------------------

void caseBoot() {
  boot();
  check(fake().state() == TWAI_STATE_RUNNING, "the vehicle port came up");
  check(fake().invalidStateCalls() == 0,
        "setup() made no wrong-state TWAI call");
  check(!g_chip->busOff(), "the charger port is on the bus");
  feed(12);
  check(countFrom(DIAG_STATUS, 0) > 0, "the board is reporting");
  assertPathsExercised();
}

void caseCadence() {
  boot();
  const size_t mark = vehSent().size();
  feed(30);
  const uint32_t n_status = countFrom(DIAG_STATUS, mark);
  const uint32_t n_obs = countFrom(DIAG_OBSERVED, mark);
  const uint32_t n_cnt = countFrom(DIAG_COUNTERS, mark);
  const uint32_t n_bld = countFrom(DIAG_BUILD, mark);
  std::printf("  --  over ~3 s: 0x7F4=%u 0x7F5=%u 0x7F6=%u 0x7F7=%u\n",
              n_status, n_obs, n_cnt, n_bld);
  check(n_obs >= 2 && n_obs <= 4,
        "0x7F5 goes out about once a second (DIAG_INTERVAL_MS)");
  check(n_obs == n_cnt && n_cnt == n_bld,
        "0x7F5, 0x7F6 and 0x7F7 always go out together");
  check(n_status >= n_obs,
        "0x7F4 goes at least as often -- it also fires on a state change");
  assertPathsExercised();
}

void caseFields() {
  boot();
  feed(15);
  const twaifake::Frame* st = lastFrom(DIAG_STATUS);
  const twaifake::Frame* bd = lastFrom(DIAG_BUILD);
  check(st != nullptr, "a status frame was sent");
  check(bd != nullptr, "a build frame was sent");
  if (!st || !bd) return;

  std::printf("  --  0x7F4 = %02X %02X %02X %02X %02X %02X %02X %02X\n",
              st->data[0], st->data[1], st->data[2], st->data[3],
              st->data[4], st->data[5], st->data[6], st->data[7]);
  std::printf("  --  0x7F7 = %02X %02X %02X %02X %02X %02X %02X %02X\n",
              bd->data[0], bd->data[1], bd->data[2], bd->data[3],
              bd->data[4], bd->data[5], bd->data[6], bd->data[7]);
  // Spec 8.2 and interposer_diag_schema.md at schema 5 (user, 2026-11-23):
  // schema 5 in 0x7F4 B0 and 0x7F7 B6; the firmware version is retired,
  // and 0x7F4 B1 and 0x7F7 B4-B5 (intp_fw_ver and intp_fw_ver16 through
  // schema 4, last value 9) are reserved and sent 0.
  check(st->data[0] == 5, "schema version 5 in 0x7F4 byte 0");
  check(st->data[1] == 0, "0x7F4 byte 1 reserved, sent 0 (schema 5)");
  check(bd->data[6] == 5, "schema version 5 in 0x7F7 byte 6");
  check(bd->data[4] == 0 && bd->data[5] == 0,
        "0x7F7 bytes 4-5 reserved, sent 0 (schema 5)");
  check(st->len == 8, "the status frame is 8 bytes");
  check(!st->ext, "diagnostics are STANDARD ids, not extended");

  // LITTLE-endian, like every other multi-byte field in the schema.
  // Decoded big-endian at first, which read 0xE0A55ED1 for 0xD15EA5E0 --
  // a byte reversal reads as a wrong value rather than a wrong decode.
  const uint32_t build = (uint32_t)bd->data[0] |
                         ((uint32_t)bd->data[1] << 8) |
                         ((uint32_t)bd->data[2] << 16) |
                         ((uint32_t)bd->data[3] << 24);
  std::printf("  --  0x7F7 build id = 0x%08X\n", build);
  check(build == HOST_L2_BUILD_ID,
        "0x7F7 carries the build id from the app description");

  // spec 8.3: this is the truck image's code path, and that is how a
  // truck image is identified on the wire.
  check((st->data[4] & FLAG_SERIAL) == 0,
        "intp_serial reads 0 -- a truck-image code path");
  assertPathsExercised();
}

void caseBridgeOk() {
  boot();
  // A THREE-STATE sequence -- set, clear, set again -- on purpose. The
  // first version checked only "a clear one exists" and "a set one
  // exists", and because it read the wrong bit the clear half passed on
  // every frame ever sent. No constant bit satisfies all three.
  auto seen = [](size_t from, bool want) {
    const std::vector<twaifake::Frame>& s = vehSent();
    for (size_t i = from; i < s.size(); i++)
      if (s[i].id == DIAG_STATUS &&
          (((s[i].data[4] & FLAG_BRIDGE_OK) != 0) == want))
        return true;
    return false;
  };

  const size_t a = vehSent().size();
  feed(12);
  const bool set_before = seen(a, true);

  const size_t b = vehSent().size();
  g_chip->injectRxOverrun(false);
  feed(12);
  const bool cleared = seen(b, false);

  const size_t c = vehSent().size();
  feed(25);
  const bool set_again = seen(c, true);

  std::printf("  --  bridge_ok: before=%d cleared=%d again=%d\n",
              set_before ? 1 : 0, cleared ? 1 : 0, set_again ? 1 : 0);
  check(set_before, "bridge_ok is SET on a healthy bridge");
  check(cleared, "an RX overrun clears it (spec 8.2)");
  check(set_again,
        "...and it RECOVERS on the next clean interval -- a flag that "
        "latched would say nothing for the rest of the drive");
  assertPathsExercised();
}

// Spec 8.2's other bridge_ok inputs (coverage gap 1, reviewer 2026-10-16):
// "no RX overflow, no controller bus-off and no bridged frame that failed
// to reach the vehicle since the previous status frame", and an RX overflow
// "is the controller or its driver reporting one" (spec 461cf456998e419d).
// Since 2026-12-04 (user) "a frame the vehicle-side controller reports
// failed (twai_port T7, tx_failed) counts, bridged or the board's own";
// until then the board's own diagnostic frames did not count.
// Each case has the bridge_ok case's three states: set, clear for the
// interval with the loss, set again on the next clean interval.

// bridge_ok of every 0x7F4 that reached the vehicle from index `from`.
std::string bridgeOkFlags(size_t from) {
  std::string s;
  const std::vector<twaifake::Frame>& v = vehSent();
  for (size_t i = from; i < v.size(); i++)
    if (v[i].id == DIAG_STATUS)
      s += ((v[i].data[4] & FLAG_BRIDGE_OK) != 0) ? '1' : '0';
  return s;
}

// The by-id knobs' self-check: a listed id is failed or refused, and an
// unlisted one still goes out, so a case's "the knob fired" is a reading.
void caseFakeByIdKnobs() {
  boot();
  feed(3);
  auto send = [](uint32_t id) {
    twai_message_t m;
    std::memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.extd = 1;
    m.data_length_code = 8;
    return twai_transmit(&m, 0);
  };
  twai_status_info_t st0, st1;
  twai_get_status_info(&st0);
  fake().setFailIds({0x18AAAAAA});
  fake().setRefuseIds({0x18BBBBBB});
  const size_t mark = vehSent().size();
  const esp_err_t ef = send(0x18AAAAAA);
  const esp_err_t er = send(0x18BBBBBB);
  const esp_err_t eo = send(0x18CCCCCC);
  runBridge(5);
  twai_get_status_info(&st1);
  uint32_t a = 0, b = 0, c = 0;
  const std::vector<twaifake::Frame>& v = vehSent();
  for (size_t i = mark; i < v.size(); i++) {
    if (v[i].id == 0x18AAAAAA) a++;
    if (v[i].id == 0x18BBBBBB) b++;
    if (v[i].id == 0x18CCCCCC) c++;
  }
  fake().setFailIds({});
  fake().setRefuseIds({});
  check(ef == ESP_OK && fake().failedById() == 1 && a == 0 &&
            st1.tx_failed_count == st0.tx_failed_count + 1,
        "knob: a failIds frame is accepted, booked to tx_failed_count and "
        "never reaches the wire");
  check(er == ESP_ERR_TIMEOUT && fake().refusedById() == 1 && b == 0,
        "knob: a refuseIds frame is refused at twai_transmit and never "
        "reaches the wire");
  check(eo == ESP_OK && c == 1, "knob: an unlisted frame still goes out");
}

// A bridged charger frame fails toward the vehicle. `refuse` picks the
// route: refused at twai_transmit, or accepted and then failed (both count,
// reviewer's Q1 ruling of 2026-10-16).
void bridgeOkVehTx(bool refuse) {
  boot();
  const size_t a = vehSent().size();
  feed(12);
  const std::string before = bridgeOkFlags(a);

  const size_t b = vehSent().size();
  const uint32_t n0 = refuse ? fake().refusedById() : fake().failedById();
  if (refuse) fake().setRefuseIds({CHG_FRAME_ID});
  else fake().setFailIds({CHG_FRAME_ID});
  feed(12);
  fake().setFailIds({});
  fake().setRefuseIds({});
  const uint32_t lost =
      (refuse ? fake().refusedById() : fake().failedById()) - n0;
  const std::string during = bridgeOkFlags(b);

  const size_t c = vehSent().size();
  feed(25);
  const std::string after = bridgeOkFlags(c);

  std::printf("  --  %s: bridged frames lost %u; bridge_ok before=%s "
              "during=%s after=%s\n", refuse ? "refused" : "failed", lost,
              before.c_str(), during.c_str(), after.c_str());
  check(lost > 0, "setup: bridged charger frames were lost toward the "
                  "vehicle");
  check(before.find('1') != std::string::npos,
        "bridge_ok is SET on a healthy bridge");
  check(during.find('0') != std::string::npos,
        refuse ? "a bridged frame refused toward the vehicle clears it "
                 "(spec 8.2)"
               : "a bridged frame accepted and then failed toward the "
                 "vehicle clears it (spec 8.2: a frame the vehicle-side "
                 "controller reports failed counts, twai_port T7 tx_failed; "
                 "user, 2026-12-04)");
  check(!after.empty() && after[after.size() - 1] == '1',
        "...and it is SET again once frames reach the vehicle");
  assertPathsExercised();
}
void caseBridgeOkVehRefused() { bridgeOkVehTx(true); }
void caseBridgeOkVehFailed() { bridgeOkVehTx(false); }

// The board's own 0x7F5-0x7F7 toward the vehicle (0x7F4 is spared so the
// flag can be read). Refused at twai_transmit: not a frame the controller
// reports failed, and not a bridged frame, so bridge_ok stays set (spec
// 8.2).
void caseBridgeOkDiagRefused() {
  boot();
  feed(12);
  const size_t b = vehSent().size();
  const uint32_t n0 = fake().refusedById();
  fake().setRefuseIds({DIAG_OBSERVED, DIAG_COUNTERS, DIAG_BUILD});
  feed(30);
  fake().setRefuseIds({});
  const uint32_t lost = fake().refusedById() - n0;
  const std::string during = bridgeOkFlags(b);
  std::printf("  --  own diagnostics refused: lost %u; bridge_ok during=%s\n",
              lost, during.c_str());
  check(lost >= 6, "setup: the board's own 0x7F5-0x7F7 were refused, at "
                   "least two rounds of them");
  check(during.size() >= 2 && during.find('0') == std::string::npos,
        "spec 8.2: the board's own diagnostic frames refused at the driver "
        "do NOT clear bridge_ok (not reported failed, not bridged)");
  assertPathsExercised();
}

// Spec 8.2 as changed 2026-12-04 (user; the charge-interposer reviewer's
// batch note (3), item C): "A frame the vehicle-side controller reports
// failed (twai_port T7, tx_failed) counts, bridged or the board's own".
// The board's own 0x7F5-0x7F7 are accepted and then reported failed for one
// round; the first 0x7F4 after the first failure must report bridge_ok
// CLEAR, and a later one SET again once nothing fails. Before 2026-12-04
// this case asserted the opposite (the board's own frames did not count).
// The can-fail is l2_mutations.sh's TF (the tx_failed input left out of
// bridge_ok).
void caseBridgeOkDiagFailed() {
  boot();
  const size_t a = vehSent().size();
  feed(12);
  const std::string before = bridgeOkFlags(a);
  const uint32_t n0 = fake().failedById();
  const int sent0 = twai_fake_sent_count();
  fake().setFailIds({DIAG_OBSERVED, DIAG_COUNTERS, DIAG_BUILD});
  // Run until one round of them is accepted (the fake books a by-id
  // failure when it accepts the frame), let that round finish, then stop
  // failing.
  bool armed = false;
  for (int i = 0; i < 3000 && !armed; i++) {
    if (i % 100 == 0) {
      chargerStatus();
      vehicleFrame(0x18FF4AE5);
    }
    runBridge(1);
    armed = fake().failedById() > n0;
  }
  runBridge(20);                      // the rest of that round fails too
  fake().setFailIds({});
  const uint32_t failed = fake().failedById() - n0;
  feed(12);                           // the next 0x7F4, about 1 s on
  const size_t c = vehSent().size();
  feed(25);
  const std::string after = bridgeOkFlags(c);
  // Judged from the driver's own log (twai_fake_sent): the first frame
  // that completed failed, and the bridge_ok of every 0x7F4 queued after
  // it completed, in order.
  int64_t first_fail_done = -1;
  std::string next;
  for (int i = sent0; i < twai_fake_sent_count(); i++) {
    const twai_fake_frame_t* f = twai_fake_sent(i);
    if (!f) continue;
    if (first_fail_done < 0 && f->failed && f->t_done >= 0)
      first_fail_done = f->t_done;
    else if (first_fail_done >= 0 && !f->extd && f->id == DIAG_STATUS &&
             f->t_queued > first_fail_done)
      next += (f->data[4] & FLAG_BRIDGE_OK) ? '1' : '0';
  }
  // The status frames the driver took from the failing round on: when each
  // was queued and done, failed or not, and 0x7F4's bridge_ok.
  for (int i = sent0; i < twai_fake_sent_count(); i++) {
    const twai_fake_frame_t* f = twai_fake_sent(i);
    if (!f || f->extd || f->id < DIAG_STATUS || f->id > DIAG_BUILD) continue;
    std::printf("  --  0x%03X queued %lld us, done %lld us%s%s\n",
                (unsigned)f->id, (long long)f->t_queued, (long long)f->t_done,
                f->failed ? ", FAILED" : "",
                f->id == DIAG_STATUS
                    ? ((f->data[4] & FLAG_BRIDGE_OK) ? ", bridge_ok 1"
                                                     : ", bridge_ok 0")
                    : "");
  }
  std::printf("  --  own diagnostics failed: %u; bridge_ok before=%s, from "
              "the first failure on=%s, after=%s\n", failed, before.c_str(),
              next.c_str(), after.c_str());
  check(armed && failed >= 1 && first_fail_done >= 0,
        "setup: the board's own 0x7F5-0x7F7 were accepted and then reported "
        "failed (tx_failed)");
  check(before.find('1') != std::string::npos,
        "bridge_ok is SET on a healthy bridge");
  check(!next.empty() && next[0] == '0',
        "spec 8.2 (2026-12-04): the first status frame after the board's own "
        "frame was reported failed toward the vehicle reports bridge_ok "
        "CLEAR");
  check(!after.empty() && after[after.size() - 1] == '1',
        "...and it is SET again once nothing fails");
  assertPathsExercised();
}

// Vehicle-side receive loss. `overrun`: the controller's FIFO overrun
// (rx_overrun_count). Otherwise the driver's full RX queue, by the real
// mechanism: more frames delivered at once than the queue the bridge
// configured can hold, so the driver books rx_missed_count.
void bridgeOkRxLoss(bool overrun) {
  boot();
  const size_t a = vehSent().size();
  feed(12);
  const std::string before = bridgeOkFlags(a);

  const size_t b = vehSent().size();
  const uint32_t m0 = fake().rxMissed(), o0 = fake().rxOverrun();
  if (overrun) {
    fake().injectRxFifoOverrun(1);
  } else {
    const uint32_t n = fake().configuredRxQueueLen() * 3 + 8;
    for (uint32_t k = 0; k < n; k++) vehicleFrame(0x18FF4AE5);
  }
  const uint32_t lost =
      overrun ? fake().rxOverrun() - o0 : fake().rxMissed() - m0;
  feed(12);
  const std::string during = bridgeOkFlags(b);

  const size_t c = vehSent().size();
  feed(25);
  const std::string after = bridgeOkFlags(c);

  std::printf("  --  %s: %u lost (rx queue %u); bridge_ok before=%s "
              "during=%s after=%s\n",
              overrun ? "rx_overrun" : "rx_missed", lost,
              fake().configuredRxQueueLen(), before.c_str(), during.c_str(),
              after.c_str());
  check(lost > 0, overrun ? "setup: the controller reports a FIFO overrun"
                          : "setup: the driver booked frames to rx_missed "
                            "(its RX queue was full)");
  check(before.find('1') != std::string::npos,
        "bridge_ok is SET on a healthy bridge");
  check(during.find('0') != std::string::npos,
        overrun ? "a TWAI FIFO overrun clears it (spec 8.2)"
                : "frames lost to the TWAI driver's full RX queue clear it "
                  "(spec 8.2, 461cf456998e419d)");
  check(!after.empty() && after[after.size() - 1] == '1',
        "...and it is SET again on the next clean interval");
  assertPathsExercised();
}
void caseBridgeOkRxMissed() { bridgeOkRxLoss(false); }
void caseBridgeOkRxOverrun() { bridgeOkRxLoss(true); }

// Spec 2: "Every frame is forwarded to the other port unmodified, in
// order"; the only accepted reordering is vehicle-to-charger across
// identifiers, so charger-to-vehicle has none. Reviewer request (tracker
// "RX rollover order", 2026-10-07): A and B arrive back to back, B while A
// is still unread, so B rolls into RXB1 (p23 s4.2.1); C arrives after the
// board has taken A but before it has taken B, so C lands in the freed
// RXB0 and is NEWER than the B beside it (C12 settles that chip state).
// Spec 2 requires A, B, C on the vehicle side.
//
// C is placed with deliverWhenFreed(): it arrives at the instant RXB0's
// RX0IF is cleared, by whatever means the driver uses -- the window the
// driver's own SPI timing opens, which no time chosen in advance can hit.
// On a wire this needs A, B and C within about three frame times (~330 us
// at 500 kbit for short frames) while one bridge pass runs long, which
// the replay case's pass-time tail shows passes do.
//
// Two variants: three different identifiers, and one identifier three
// times (same-identifier order carries sequence meaning, spec 2).
void caseRxRolloverOrder() {
  boot();
  feed(12);

  struct Variant {
    const char* name;
    uint32_t id[3];
  };
  const Variant variants[] = {
      {"three identifiers", {0x18FF60C0, 0x18FF61C0, 0x18FF62C0}},
      {"one identifier", {0x18FF60C0, 0x18FF60C0, 0x18FF60C0}},
  };
  const uint8_t tag[3] = {0xA0, 0xB0, 0xC0};
  for (int rep = 0; rep < 3; rep++) {
    for (const Variant& v : variants) {
      char msg[200];
      // Precondition: both buffers empty, so A lands in RXB0 and B in RXB1.
      runBridge(5);
      const bool empty = !g_chip->rxFull(0) && !g_chip->rxFull(1);
      const size_t mark = vehSent().size();
      mcpfake::CanFrame f[3];
      for (int k = 0; k < 3; k++) {
        std::memset(&f[k], 0, sizeof(f[k]));
        f[k].id = v.id[k];
        f[k].ext = true;
        f[k].len = 8;
        f[k].data[0] = tag[k];
        f[k].data[1] = (uint8_t)rep;
      }
      g_chip->deliverFrame(f[0]);               // A -> RXB0
      g_chip->deliverFrame(f[1]);               // B -> RXB1 (rollover)
      const bool placed = g_chip->rxFull(0) && g_chip->rxFull(1);
      g_chip->deliverWhenFreed(0, f[2]);        // C when A is taken
      runBridge(20);
      const bool fired = g_chip->firedWhenFreed(0);

      // The vehicle side, in send order, restricted to these three frames.
      std::string order;
      std::vector<uint8_t> got;
      const std::vector<twaifake::Frame>& s = vehSent();
      for (size_t i = mark; i < s.size(); i++) {
        if (!s[i].ext || s[i].len < 2 || s[i].data[1] != (uint8_t)rep)
          continue;
        bool ours = false;
        for (int k = 0; k < 3; k++)
          if (s[i].id == v.id[k] && s[i].data[0] == tag[k]) ours = true;
        if (!ours) continue;
        got.push_back(s[i].data[0]);
        char b[8];
        std::snprintf(b, sizeof(b), "%s%c", order.empty() ? "" : ",",
                      "ABC"[(s[i].data[0] >> 4) - 0xA]);
        order += b;
      }
      std::printf("  --  rep %d, %s: vehicle side %s\n", rep, v.name,
                  order.empty() ? "(none)" : order.c_str());
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: setup held (buffers empty, then A in RXB0 "
                    "and B in RXB1, and C arrived when RXB0 was freed)",
                    rep, v.name);
      check(empty && placed && fired, msg);
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: all three forwarded once (got %u)", rep,
                    v.name, (unsigned)got.size());
      check(got.size() == 3, msg);
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: vehicle side A,B,C per spec 2 (observed "
                    "%s)", rep, v.name, order.empty() ? "none" : order.c_str());
      check(order == "A,B,C", msg);
    }
  }

  // CONTROL: the same three frames, but C arrives only when RXB1 is freed,
  // i.e. after B has been taken. The case above can then be shown to
  // report A,B,C when the window it targets is closed -- so its failure,
  // if it fails, comes from that window and not from the harness's
  // collection or naming of frames.
  {
    runBridge(5);
    const size_t mark = vehSent().size();
    const uint32_t id = 0x18FF60C0;
    mcpfake::CanFrame f[3];
    for (int k = 0; k < 3; k++) {
      std::memset(&f[k], 0, sizeof(f[k]));
      f[k].id = id;
      f[k].ext = true;
      f[k].len = 8;
      f[k].data[0] = tag[k];
      f[k].data[1] = 0x7C;
    }
    g_chip->deliverFrame(f[0]);
    g_chip->deliverFrame(f[1]);
    g_chip->deliverWhenFreed(1, f[2]);
    runBridge(20);
    std::string order;
    const std::vector<twaifake::Frame>& s = vehSent();
    for (size_t i = mark; i < s.size(); i++) {
      if (s[i].id != id || s[i].len < 2 || s[i].data[1] != 0x7C) continue;
      if (!order.empty()) order += ",";
      order += "ABC"[(s[i].data[0] >> 4) - 0xA];
    }
    std::printf("  --  control (C after B is taken): vehicle side %s\n",
                order.empty() ? "(none)" : order.c_str());
    check(g_chip->firedWhenFreed(1) && order == "A,B,C",
          "control: with C arriving after B is taken, the harness reports "
          "A,B,C -- it can pass");
  }
  assertPathsExercised();
}

// The refill interleaving (reviewer, 2026-10-08, asked for ahead of the
// rollover fix): A and B arrive with A unread; A is taken and C refills
// RXB0; B is taken and D rolls into RXB1 while C still sits in RXB0. Now
// the NEWER frame is in RXB1 -- the reverse of rx-rollover-order -- so
// spec 2 requires A, B, C, D, and neither "RXB0 first" nor "RXB1 first"
// as a fixed rule delivers both cases in order.
//
// The setup assertion is strict: C must have been delivered first, with B
// still in RXB1, and D second, with C still in RXB0. If a build takes C
// before B is taken, D never lands beside C and the interleaving did not
// happen; that is reported as a setup failure, never passed.
void caseRxRolloverRefill() {
  boot();
  feed(12);
  const uint8_t tag[4] = {0xA0, 0xB0, 0xC0, 0xD0};
  const struct {
    const char* name;
    uint32_t id[4];
  } variants[] = {
      {"four identifiers", {0x18FF60C0, 0x18FF61C0, 0x18FF62C0, 0x18FF63C0}},
      {"one identifier", {0x18FF60C0, 0x18FF60C0, 0x18FF60C0, 0x18FF60C0}},
  };
  for (int rep = 0; rep < 3; rep++) {
    for (const auto& v : variants) {
      char msg[240];
      runBridge(5);
      const bool empty = !g_chip->rxFull(0) && !g_chip->rxFull(1);
      const size_t mark = vehSent().size();
      mcpfake::CanFrame f[4];
      for (int k = 0; k < 4; k++) {
        std::memset(&f[k], 0, sizeof(f[k]));
        f[k].id = v.id[k];
        f[k].ext = true;
        f[k].len = 8;
        f[k].data[0] = tag[k];
        f[k].data[1] = (uint8_t)(0x40 + rep);
      }
      g_chip->deliverFrame(f[0]);
      g_chip->deliverFrame(f[1]);
      g_chip->deliverWhenFreed(0, f[2]);
      g_chip->deliverWhenFreed(1, f[3]);
      runBridge(20);
      const bool setup =
          empty && g_chip->firedWhenFreed(0) && g_chip->firedWhenFreed(1) &&
          g_chip->firedSeq(0) < g_chip->firedSeq(1) &&
          g_chip->otherFullWhenFired(0) && g_chip->otherFullWhenFired(1);

      std::string order;
      const std::vector<twaifake::Frame>& s = vehSent();
      for (size_t i = mark; i < s.size(); i++) {
        if (!s[i].ext || s[i].len < 2 || s[i].data[1] != (uint8_t)(0x40 + rep))
          continue;
        for (int k = 0; k < 4; k++) {
          if (s[i].id != v.id[k] || s[i].data[0] != tag[k]) continue;
          if (!order.empty()) order += ",";
          order += "ABCD"[k];
        }
      }
      std::printf("  --  rep %d, %s: setup fired C=%d(seq %u, B resident %d) "
                  "D=%d(seq %u, C resident %d); vehicle side %s\n",
                  rep, v.name, g_chip->firedWhenFreed(0) ? 1 : 0,
                  (unsigned)g_chip->firedSeq(0),
                  g_chip->otherFullWhenFired(0) ? 1 : 0,
                  g_chip->firedWhenFreed(1) ? 1 : 0,
                  (unsigned)g_chip->firedSeq(1),
                  g_chip->otherFullWhenFired(1) ? 1 : 0,
                  order.empty() ? "(none)" : order.c_str());
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: the interleaving happened (C into RXB0 "
                    "beside B, then D into RXB1 beside C)", rep, v.name);
      check(setup, msg);
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: vehicle side A,B,C,D per spec 2 (observed "
                    "%s)", rep, v.name, order.empty() ? "none" : order.c_str());
      check(order == "A,B,C,D", msg);
    }
  }
  assertPathsExercised();
}

// The mid-read interleaving (tester, 2026-10-09). be4c921 names it as
// ordered but had no case ("the fake has no hook that fires mid-read"):
// A sits alone in RXB0; B arrives WHILE the board reads A, so RXB1 was
// empty beforehand and B rolls into it (RX0IF is still set until CS
// rises); then C lands in the freed RXB0 beside B. B is older than C, so
// spec 2 requires A, B, C. The setup assertion is strict: B delivered
// mid-read with RXB1 empty before and full after, and C delivered at the
// freeing of RXB0 with B resident.
void caseRxRolloverMidread() {
  boot();
  feed(12);
  const uint8_t tag[3] = {0xA0, 0xB0, 0xC0};
  const struct {
    const char* name;
    uint32_t id[3];
  } variants[] = {
      {"three identifiers", {0x18FF60C0, 0x18FF61C0, 0x18FF62C0}},
      {"one identifier", {0x18FF60C0, 0x18FF60C0, 0x18FF60C0}},
  };
  for (int rep = 0; rep < 3; rep++) {
    for (const auto& v : variants) {
      char msg[240];
      runBridge(5);
      const bool empty = !g_chip->rxFull(0) && !g_chip->rxFull(1);
      const size_t mark = vehSent().size();
      mcpfake::CanFrame f[3];
      for (int k = 0; k < 3; k++) {
        std::memset(&f[k], 0, sizeof(f[k]));
        f[k].id = v.id[k];
        f[k].ext = true;
        f[k].len = 8;
        f[k].data[0] = tag[k];
        f[k].data[1] = (uint8_t)(0x50 + rep);
      }
      g_chip->deliverFrame(f[0]);               // A -> RXB0, RXB1 empty
      g_chip->deliverDuringRead(0, f[1]);       // B while A is being read
      g_chip->deliverWhenFreed(0, f[2]);        // C when A's read ends
      runBridge(20);
      const bool setup = empty && g_chip->firedDuringRead() &&
                         !g_chip->otherFullBeforeMid() &&
                         g_chip->otherFullAfterMid() &&
                         g_chip->firedWhenFreed(0) &&
                         g_chip->otherFullWhenFired(0);

      std::string order;
      const std::vector<twaifake::Frame>& s = vehSent();
      for (size_t i = mark; i < s.size(); i++) {
        if (!s[i].ext || s[i].len < 2 || s[i].data[1] != (uint8_t)(0x50 + rep))
          continue;
        for (int k = 0; k < 3; k++) {
          if (s[i].id != v.id[k] || s[i].data[0] != tag[k]) continue;
          if (!order.empty()) order += ",";
          order += "ABC"[k];
        }
      }
      std::printf("  --  rep %d, %s: B mid-read=%d (RXB1 before %d, after %d), "
                  "C when freed=%d (B resident %d); vehicle side %s\n",
                  rep, v.name, g_chip->firedDuringRead() ? 1 : 0,
                  g_chip->otherFullBeforeMid() ? 1 : 0,
                  g_chip->otherFullAfterMid() ? 1 : 0,
                  g_chip->firedWhenFreed(0) ? 1 : 0,
                  g_chip->otherFullWhenFired(0) ? 1 : 0,
                  order.empty() ? "(none)" : order.c_str());
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: the interleaving happened (B into an empty "
                    "RXB1 during A's read, then C into RXB0 beside B)",
                    rep, v.name);
      check(setup, msg);
      std::snprintf(msg, sizeof(msg),
                    "rep %d, %s: vehicle side A,B,C per spec 2 (observed %s)",
                    rep, v.name, order.empty() ? "none" : order.c_str());
      check(order == "A,B,C", msg);
    }
  }
  assertPathsExercised();
}

// Spec 2, B-8 (accepted exception): "Remote-request (RTR) frames are not
// forwarded by either driver." Through main.cpp itself, both directions,
// extended and standard identifiers, each RTR between data frames of
// other identifiers. Asserted:
//   - the data frames around them ARE forwarded (the path ran);
//   - no frame carrying an RTR frame's identifier appears on the other
//     side at all -- not as an RTR, and not turned into a data frame;
//   - CONTROL: the same identifiers sent afterwards as DATA frames are
//     forwarded, so the absence check is shown able to fail -- it is
//     looking in the place the frames would be.
// Not asserted: whether an RTR is counted anywhere (spec 2 says nothing).
void caseRtrNotForwarded() {
  boot();
  feed(12);

  const uint32_t V_DATA1 = 0x18FF70E5, V_RTR_X = 0x18FF71E5,
                 V_DATA2 = 0x18FF72E5, V_RTR_S = 0x321;
  const uint32_t C_DATA1 = 0x18FF73C0, C_RTR_X = 0x18FF74E5,
                 C_DATA2 = 0x18FF75C0, C_RTR_S = 0x322;

  auto vehFrame = [](uint32_t id, bool ext, bool rtr, uint8_t tag) {
    twaifake::Frame f;
    std::memset(&f, 0, sizeof(f));
    f.id = id;
    f.ext = ext;
    f.rtr = rtr;
    f.len = 8;
    if (!rtr) f.data[0] = tag;
    fake().deliver(f);
  };
  auto chgFrame = [](uint32_t id, bool ext, bool rtr, uint8_t tag) {
    mcpfake::CanFrame f;
    std::memset(&f, 0, sizeof(f));
    f.id = id;
    f.ext = ext;
    f.rtr = rtr;
    f.len = 8;
    if (!rtr) f.data[0] = tag;
    g_chip->deliverFrame(f);
  };
  // On the charger wire, delivered frames only; on the vehicle side,
  // everything the bridge sent.
  auto onChargerWire = [](uint32_t id, size_t from) {
    uint32_t n = 0;
    const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
    for (size_t i = from; i < w.size(); i++)
      if (w[i].delivered && w[i].frame.id == id) n++;
    return n;
  };
  auto onVehicleSide = [](uint32_t id, size_t from) {
    uint32_t n = 0;
    const std::vector<twaifake::Frame>& s = vehSent();
    for (size_t i = from; i < s.size(); i++)
      if (s[i].id == id) n++;
    return n;
  };

  const size_t w0 = g_chip->wire().size();
  const size_t v0 = vehSent().size();
  // One at a time with the bridge running between, so no frame is lost
  // to a full buffer and an absence means the bridge chose it.
  vehFrame(V_DATA1, true, false, 0x11); runBridge(5);
  vehFrame(V_RTR_X, true, true, 0);     runBridge(5);
  vehFrame(V_RTR_S, false, true, 0);    runBridge(5);
  vehFrame(V_DATA2, true, false, 0x12); runBridge(5);
  chgFrame(C_DATA1, true, false, 0x21); runBridge(5);
  chgFrame(C_RTR_X, true, true, 0);     runBridge(5);
  chgFrame(C_RTR_S, false, true, 0);    runBridge(5);
  chgFrame(C_DATA2, true, false, 0x22); runBridge(30);

  char msg[200];
  std::snprintf(msg, sizeof(msg),
                "vehicle->charger: the data frames around the RTRs are "
                "forwarded (%u, %u)", onChargerWire(V_DATA1, w0),
                onChargerWire(V_DATA2, w0));
  check(onChargerWire(V_DATA1, w0) == 1 && onChargerWire(V_DATA2, w0) == 1,
        msg);
  std::snprintf(msg, sizeof(msg),
                "vehicle->charger: no RTR forwarded, extended or standard "
                "(%u, %u frames with their ids)", onChargerWire(V_RTR_X, w0),
                onChargerWire(V_RTR_S, w0));
  check(onChargerWire(V_RTR_X, w0) == 0 && onChargerWire(V_RTR_S, w0) == 0,
        msg);
  std::snprintf(msg, sizeof(msg),
                "charger->vehicle: the data frames around the RTRs are "
                "forwarded (%u, %u)", onVehicleSide(C_DATA1, v0),
                onVehicleSide(C_DATA2, v0));
  check(onVehicleSide(C_DATA1, v0) == 1 && onVehicleSide(C_DATA2, v0) == 1,
        msg);
  std::snprintf(msg, sizeof(msg),
                "charger->vehicle: no RTR forwarded, extended or standard "
                "(%u, %u frames with their ids)", onVehicleSide(C_RTR_X, v0),
                onVehicleSide(C_RTR_S, v0));
  check(onVehicleSide(C_RTR_X, v0) == 0 && onVehicleSide(C_RTR_S, v0) == 0,
        msg);

  // CONTROL: the same four identifiers as DATA frames must get through.
  const size_t w1 = g_chip->wire().size();
  const size_t v1 = vehSent().size();
  vehFrame(V_RTR_X, true, false, 0x31);  runBridge(5);
  vehFrame(V_RTR_S, false, false, 0x32); runBridge(5);
  chgFrame(C_RTR_X, true, false, 0x41);  runBridge(5);
  chgFrame(C_RTR_S, false, false, 0x42); runBridge(30);
  std::snprintf(msg, sizeof(msg),
                "control: the same four identifiers as DATA frames ARE "
                "forwarded (%u %u %u %u) -- the absence above is not the "
                "check looking in the wrong place",
                onChargerWire(V_RTR_X, w1), onChargerWire(V_RTR_S, w1),
                onVehicleSide(C_RTR_X, v1), onVehicleSide(C_RTR_S, v1));
  check(onChargerWire(V_RTR_X, w1) == 1 && onChargerWire(V_RTR_S, w1) == 1 &&
            onVehicleSide(C_RTR_X, v1) == 1 && onVehicleSide(C_RTR_S, v1) == 1,
        msg);
  assertPathsExercised();
}

// Spec 2 (B-7c) through main.cpp. Since 2026-12-04 (user): "A vehicle-side
// controller that goes bus-off stays bus-off until the board restarts ...
// The charger-side controller recovers by itself, and bridging resumes if
// the vehicle side is not bus-off. While a controller is bus-off the status
// frame's bridge_ok flag is clear (8.2)", where bridge_ok covers the
// interval "since the previous status frame". Until then both sides
// recovered automatically, and busoff-vehicle checked a recovery. Port-level
// bus-off is the shared ports' own tests (shared/mcp2515_port,
// shared/twai_port); these two check the bridge's own behaviour around it.
// (Tester, 2026-10-09; busoff-vehicle rewritten 2026-12-05, item C.)

// Tagged frames each way after recovery; -> (to charger, to vehicle).
static std::pair<uint32_t, uint32_t> bridgesBothWays(uint8_t tag) {
  const size_t w0 = g_chip->wire().size();
  const size_t v0 = vehSent().size();
  const uint8_t d[8] = {tag, 0x5A, 0, 0, 0, 0, 0, 0};
  fake().deliver(0x18FF76E5, true, d, 8);
  mcpfake::CanFrame f;
  std::memset(&f, 0, sizeof(f));
  f.id = 0x18FF77C0; f.ext = true; f.len = 8;
  f.data[0] = tag; f.data[1] = 0x5A;
  g_chip->deliverFrame(f);
  runBridge(30);
  uint32_t tc = 0, tv = 0;
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  for (size_t i = w0; i < w.size(); i++)
    if (w[i].delivered && w[i].frame.id == 0x18FF76E5 &&
        w[i].frame.data[0] == tag)
      tc++;
  const std::vector<twaifake::Frame>& s = vehSent();
  for (size_t i = v0; i < s.size(); i++)
    if (s[i].id == 0x18FF77C0 && s[i].data[0] == tag) tv++;
  return std::make_pair(tc, tv);
}

// bridge_ok of every 0x7F4 sent from index `from`, in order.
static std::vector<int> bridgeOkFrom(size_t from) {
  std::vector<int> out;
  const std::vector<twaifake::Frame>& s = vehSent();
  for (size_t i = from; i < s.size(); i++)
    if (s[i].id == DIAG_STATUS)
      out.push_back((s[i].data[4] & FLAG_BRIDGE_OK) ? 1 : 0);
  return out;
}

static std::string okList(const std::vector<int>& v) {
  std::string s;
  for (size_t i = 0; i < v.size() && i < 12; i++) s += v[i] ? "1" : "0";
  return s.empty() ? "(none)" : s;
}

void caseBusOffCharger() {
  boot();
  feed(15);
  const twaifake::Frame* st = lastFrom(DIAG_STATUS);
  check(st && (st->data[4] & FLAG_BRIDGE_OK),
        "precondition: bridge_ok is set on the healthy bridge");

  // Form/bit/stuff errors on every charger-side transmit attempt until the
  // chip goes bus-off; the bridge transmits toward the charger whenever a
  // vehicle frame arrives. Stepped one loop() at a time so the entry is
  // seen within 100 us of happening.
  const uint32_t entries0 = g_chip->busOffEntries();
  g_chip->setBusErrors(true);
  size_t mark = vehSent().size();
  bool entered = false;
  for (int i = 0; i < 200000 && !entered; i++) {
    if (i % 50 == 0) vehicleFrame(0x18FF4AE5);
    loop();
    g_chip->advance(100);
    if (g_chip->busOffEntries() > entries0) {
      entered = true;
      mark = vehSent().size();     // status frames from the entry on
    }
  }
  g_chip->setBusErrors(false);
  check(entered, "setup: the charger controller really went bus-off");

  feed(15);                         // >= 1 status interval after entry
  const bool back_on = !g_chip->busOff();
  feed(25);
  const std::vector<int> ok = bridgeOkFrom(mark);
  std::printf("  --  charger bus-off: entries %u, back on the bus %d, "
              "bridge_ok of the 0x7F4s from the entry on: %s\n",
              g_chip->busOffEntries() - entries0, back_on ? 1 : 0,
              okList(ok).c_str());
  check(back_on, "it recovers on its own (no MCU action on the MCP2515)");
  check(!ok.empty() && ok[0] == 0,
        "spec 8.2: the first status frame after the bus-off reports "
        "bridge_ok CLEAR");
  bool set_later = false;
  for (size_t i = 1; i < ok.size(); i++) if (ok[i]) set_later = true;
  check(set_later, "...and a later one reports it SET again: current health, "
                   "not a latch");
  const std::pair<uint32_t, uint32_t> b = bridgesBothWays(0xB1);
  char msg[160];
  std::snprintf(msg, sizeof(msg), "spec 2: it resumes bridging, both ways "
                "(to charger %u, to vehicle %u)", b.first, b.second);
  check(b.first == 1 && b.second == 1, msg);
  assertPathsExercised();
}

void vehicleOnly(uint32_t ms);       // below, with the 2.3 cases

// The vehicle port's kept-driver switches so far (twai_port T14,
// twai_port_last_switch's seq); UINT32_MAX if unread.
uint32_t vehSwitchSeq() {
  twai_port_switch_report_t r;
  std::memset(&r, 0, sizeof(r));
  if (twai_port_last_switch(&r) != ESP_OK) return UINT32_MAX;
  return r.seq;
}

// Spec 2 (B-7c; user, 2026-12-04; item C of the charge-interposer
// reviewer's batch of 2026-12-04): "A vehicle-side controller that goes
// bus-off stays bus-off until the board restarts. It does not recover, and
// the board requests no mode switch of the vehicle port while it is
// bus-off, because a switch can reinstall the driver and so recover it."
// The fake's automatic recovery is on: a recovery the port started would
// end on the clock after 1408 bit times, and a restart would follow. Over
// 6 s the charger first keeps talking (the core wants normal, which the
// port records), then goes silent past 2.3's 2 s (the core wants
// listen-only), then talks again (normal). Judged: the controller stays
// BUS_OFF, the port's bus-off level stays set, no recovery discarded the
// queue, and no switch or install happened (twai_port_last_switch's seq,
// the fake's install count, the mode register's log); nothing reaches the
// vehicle wire. The can-fails are l2_mutations.sh's H (the port set up
// with automatic recovery) and SW (a switch asked for while bus-off).
// The 0x7F4s the board hands the driver while it is bus-off are judged on
// bridge_ok by judgeBridgeOkWhileVehBusOff() (reviewer, 2026-12-05).
void caseBusOffVehicle() {
  boot();
  feed(15);
  const twaifake::Frame* st = lastFrom(DIAG_STATUS);
  check(st && (st->data[4] & FLAG_BRIDGE_OK) && vehNormal(),
        "precondition: bridge_ok is set on the healthy bridge, the vehicle "
        "port in normal mode");

  fake().setAutoRecovery(true);
  const size_t mark = vehSent().size();
  const int inst0 = twai_fake_install_count();
  const uint32_t seq0 = vehSwitchSeq();
  const uint32_t disc0 = fake().txDiscardedByRecovery();
  can_port_status_t s0, s1, sb;
  std::memset(&s0, 0, sizeof(s0));
  std::memset(&s1, 0, sizeof(s1));
  const bool read0 = twai_port_status(&s0) == ESP_OK;
  fake().enterBusOff();
  // The fake's bus-off writes listen-only into the mode register itself
  // (twai_hal_get_events, twai_fake.c); a status read makes the fake read
  // the clock, so that change is logged here, before the baseline.
  (void)twai_port_status(&sb);
  const size_t hw0 = g_hw_modes.size();
  bool left_bus_off = false;
  auto watch = [&left_bus_off](uint32_t ms) {
    for (uint32_t t = 0; t < ms; t += 10) {
      runBridge(10);
      if (fake().state() != TWAI_STATE_BUS_OFF) left_bus_off = true;
    }
  };
  for (int i = 0; i < 10; i++) {     // 1 s, the charger talking
    chargerStatus();
    vehicleFrame(0x18FF4AE5);
    watch(100);
  }
  for (int i = 0; i < 30; i++) {     // 3 s, the charger silent
    vehicleFrame(0x18FF4AE5);
    watch(100);
  }
  for (int i = 0; i < 20; i++) {     // 2 s, the charger talking again
    chargerStatus();
    vehicleFrame(0x18FF4AE5);
    watch(100);
  }
  const bool read1 = twai_port_status(&s1) == ESP_OK;
  const uint32_t sent_during = (uint32_t)(vehSent().size() - mark);
  std::printf("  --  vehicle bus-off, 6 s: state %d (BUS_OFF %d), left it %d; "
              "bus_off level %d, entries +%u; recovery discarded +%u; "
              "switches %u -> %u, installs %d -> %d, mode-register changes "
              "+%u; frames on the vehicle wire %u; twai_transmit calls while "
              "bus-off %u, their 0x7F4 bridge_ok bits %s\n",
              (int)fake().state(), (int)TWAI_STATE_BUS_OFF,
              left_bus_off ? 1 : 0, s1.bus_off ? 1 : 0,
              s1.bus_off_entries - s0.bus_off_entries,
              fake().txDiscardedByRecovery() - disc0, seq0, vehSwitchSeq(),
              inst0, twai_fake_install_count(),
              (unsigned)(g_hw_modes.size() - hw0), sent_during,
              g_busoff_tx_calls,
              g_busoff_status_ok.empty() ? "(none)"
                                         : g_busoff_status_ok.c_str());
  for (size_t i = hw0 > 1 ? hw0 - 2 : 0; i < g_hw_modes.size(); i++)
    std::printf("  --  mode register log %u%s: t %llu us, mode %d, installed "
                "%d\n", (unsigned)i, i < hw0 ? " (before the baseline)" : "",
                (unsigned long long)g_hw_modes[i].t_us,
                (int)g_hw_modes[i].mode, g_hw_modes[i].installed ? 1 : 0);
  check(read0 && read1 && s1.bus_off_entries - s0.bus_off_entries == 1,
        "setup: the vehicle controller went bus-off, one episode");
  check(!left_bus_off && fake().state() == TWAI_STATE_BUS_OFF && s1.bus_off &&
            fake().txDiscardedByRecovery() == disc0,
        "spec 2 (B-7c): the vehicle-side controller stays bus-off -- no "
        "recovery, though the fake would complete one on the clock");
  check(seq0 != UINT32_MAX && vehSwitchSeq() == seq0 &&
            twai_fake_install_count() == inst0 && g_hw_modes.size() == hw0,
        "spec 2 (B-7c): the board requests no mode switch of the vehicle "
        "port while it is bus-off, with the charger talking, silent past "
        "2 s and talking again (no switch, no install, no mode-register "
        "change)");
  check(sent_during == 0, "nothing reached the vehicle wire while it was "
                          "bus-off");
  judgeBridgeOkWhileVehBusOff();
  assertPathsExercised();
}

// Spec 2 (B-7c) with twai_port T21 (shared tag 2026.12.05, on
// charge-interposer/main 97175bd5; the charge-interposer reviewer's batch
// of 2026-12-04, item C). Spec 12 recorded until then: "A vehicle port
// switch whose 1 ms wait ends in bus-off falls back and reinstalls the
// controller, which recovers it". The vehicle port is in normal mode with
// nothing acknowledging, so the head frame retries and bridged frames queue
// behind it; the charger goes silent, and 2 s later the board switches to
// listen-only. The controller goes bus-off at the switch's first busy wait
// (its 1 ms wait for the head), so the wait ends with the controller
// bus-off. Judged: no fallback and no install (the controller is not
// reinstalled, so not recovered), the controller still BUS_OFF 3 s later
// with the fake's recovery on the clock, no switch asked for after that one
// (spec 2 B-7c), nothing on the wire. The port's report of the switch
// (refused_bus_off, reinstalled) is printed as the premise. The can-fail is
// l2_mutations.sh's H (automatic recovery: T21 does not apply and the
// switch falls back).
void caseSwitchWaitBusOff() {
  boot();
  feed(15);
  check(vehNormal(), "precondition: the vehicle port is in normal mode");
  fake().setAutoRecovery(true);
  fake().setAcknowledged(false);     // the head retries; bridged frames queue
  for (int i = 0; i < 5; i++) {      // charger frames bridged toward it
    chargerStatus();
    runBridge(20);
  }
  const int inst0 = twai_fake_install_count();
  const uint32_t fb0 = vehFallbacks();
  const uint32_t seq0 = vehSwitchSeq();
  const uint32_t disc0 = fake().txDiscardedByRecovery();
  const int wire0 = twai_fake_wire_count();
  g_busoff_in_wait = true;
  g_busoff_in_wait_at = -1;
  vehicleOnly(2500);                 // the charger silent past 2 s
  const uint32_t seq1 = vehSwitchSeq();
  twai_port_switch_report_t r;
  std::memset(&r, 0, sizeof(r));
  const bool have_r = twai_port_last_switch(&r) == ESP_OK;
  bool left_bus_off = false;
  for (int i = 0; i < 30; i++) {     // 3 s more, then the charger talks
    if (i >= 20) chargerStatus();
    vehicleFrame(0x18FF4AE5);
    for (int k = 0; k < 10; k++) {
      runBridge(10);
      if (fake().state() != TWAI_STATE_BUS_OFF) left_bus_off = true;
    }
  }
  std::printf("  --  bus-off in the switch's wait at %lld us; switches %u -> "
              "%u -> %u; last switch: to %d, result %d, refused_bus_off %d, "
              "reinstalled %d, abort_timed_out %d, held %u; fallbacks %u -> "
              "%u, installs %d -> %d, recovery discarded +%u, state %d "
              "(BUS_OFF %d), left it %d, frames on the wire +%d\n",
              (long long)g_busoff_in_wait_at, seq0, seq1, vehSwitchSeq(),
              have_r ? (int)r.to_mode : -1, have_r ? (int)r.result : -1,
              have_r && r.refused_bus_off ? 1 : 0,
              have_r && r.reinstalled ? 1 : 0,
              have_r && r.abort_timed_out ? 1 : 0, have_r ? r.held : 0, fb0,
              vehFallbacks(), inst0, twai_fake_install_count(),
              fake().txDiscardedByRecovery() - disc0, (int)fake().state(),
              (int)TWAI_STATE_BUS_OFF, left_bus_off ? 1 : 0,
              twai_fake_wire_count() - wire0);
  check(g_busoff_in_wait_at >= 0 && seq1 == seq0 + 1 && have_r &&
            r.to_mode == CAN_PORT_MODE_LISTEN_ONLY,
        "premise: the board switched toward listen-only once, and the "
        "controller went bus-off inside that switch's wait");
  check(vehFallbacks() == fb0 && twai_fake_install_count() == inst0,
        "spec 2 (B-7c), twai_port T21: a switch whose wait ends with the "
        "controller bus-off does not fall back -- no teardown, no install");
  check(!left_bus_off && fake().state() == TWAI_STATE_BUS_OFF &&
            fake().txDiscardedByRecovery() == disc0,
        "spec 2 (B-7c): ...so the controller is not recovered: still bus-off "
        "3 s later, though the fake would complete a recovery on the clock");
  check(vehSwitchSeq() == seq1,
        "spec 2 (B-7c): no switch asked for after it while bus-off, with "
        "the charger talking again");
  check(twai_fake_wire_count() == wire0,
        "nothing reached the vehicle wire (nothing acknowledges)");
  judgeBridgeOkWhileVehBusOff();
}

// rx-lost-at-recovery RETIRED 2026-12-05 (tester, item C): it checked spec
// 2.4's D3 of 2026-11-08, "the RX overflow count (8.2) includes frames lost
// when automatic bus-off recovery restarts the controller". Since the
// user's B-7c change of 2026-12-04 the vehicle port never recovers (spec
// 2.4: "bus-off recovery never"), so no restart after recovery exists to
// lose a frame; spec 2.4's RX overflow count now names the frames a
// switch's fallback teardown discards, which fallback-rx-overflow checks.

// Spec 2.1 / 8.2, B-7d. Needs a boot where the charger controller does
// not start, which is why one process per case is not a convenience.
void caseFailedStart() {
  boot(/*charger_starts=*/false, /*vehicle_starts=*/true);

  check(fake().state() == TWAI_STATE_RUNNING,
        "the vehicle controller still came up");
  feed(25);

  const uint32_t n_status = countFrom(DIAG_STATUS, 0);
  const uint32_t n_other = countFrom(DIAG_OBSERVED, 0) +
                           countFrom(DIAG_COUNTERS, 0) +
                           countFrom(DIAG_BUILD, 0);
  std::printf("  --  failed start: 0x7F4=%u, others=%u\n",
              n_status, n_other);

  // Spec 8.2's B-7d row and 2.3 (d8c9e87d058abd52, the user's ruling of
  // 2026-10-13): a board whose controllers did not both start sends, if
  // the vehicle side is up, ONE power-up round of ALL FOUR status frames
  // with the bridge reported failed, and then stays in listen-only --
  // silent, since no charger frame can arrive. (Until 2026-10-13 the case
  // expected 0x7F4 alone, repeating.)
  check(n_status == 1 && countFrom(DIAG_OBSERVED, 0) == 1 &&
            countFrom(DIAG_COUNTERS, 0) == 1 && countFrom(DIAG_BUILD, 0) == 1,
        "a board whose charger port did not start sends ONE power-up round "
        "of all four status frames -- otherwise it is indistinguishable from "
        "a board not fitted -- and nothing after it");
  (void)n_other;
  check(vehListenOnly() && loTxAttempts() == 0,
        "...and the vehicle port is listen-only after it, with no transmit "
        "even attempted (spec 2.3)");

  const twaifake::Frame* st = lastFrom(DIAG_STATUS);
  check(st != nullptr, "a status frame exists to read");
  if (st) {
    std::printf("  --  0x7F4 state=%u flags=0x%02X\n", st->data[2],
                st->data[4]);
    check((st->data[4] & FLAG_BRIDGE_OK) == 0,
          "bridge_ok is CLEAR on a board that is not bridging");
    check(st->data[2] == 0,
          "...and the state reads PASSTHROUGH, because the core has seen "
          "no frames");
  }
  // Spec 2.1 (B-7d): "the board bridges nothing in either direction"
  // (2026-10-09). Tagged frames both ways, with the bridge running: the
  // vehicle side carries nothing but 0x7F4, and nothing at all reaches the
  // charger wire.
  {
    const size_t v0 = vehSent().size();
    const size_t w0 = g_chip->wire().size();
    for (int k = 0; k < 5; k++) {
      const uint8_t d[8] = {0xF0, (uint8_t)k, 0, 0, 0, 0, 0, 0};
      fake().deliver(0x18FF78E5, true, d, 8);
      mcpfake::CanFrame f;
      std::memset(&f, 0, sizeof(f));
      f.id = 0x18FF79E5; f.ext = true; f.len = 8;
      f.data[0] = 0xF1; f.data[1] = (uint8_t)k;
      g_chip->deliverFrame(f);
      runBridge(20);
    }
    feed(5);
    // After the power-up round the vehicle side carries NOTHING (2.3:
    // listen-only, and no charger frame can arrive to end it)
    const uint32_t veh_any = (uint32_t)(vehSent().size() - v0);
    uint32_t chg_any = 0;
    const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
    for (size_t i = w0; i < w.size(); i++)
      if (w[i].delivered) chg_any++;
    std::printf("  --  failed start, bridging: vehicle side frames %u, "
                "charger wire frames %u\n", veh_any, chg_any);
    check(veh_any == 0,
          "spec 2.1 / 2.3: nothing from the charger side is bridged to the "
          "vehicle, and nothing else goes out on it either");
    check(chg_any == 0,
          "spec 2.1: nothing reaches the charger side at all -- no "
          "half-open bridge");
  }
  // Deliberately NO assertPathsExercised() here: nothing is bridged in
  // this case and that is the point of it. Saying so explicitly so the
  // omission reads as a decision rather than an oversight.
}

// Spec 2.1 (B-7d), the other controller: the VEHICLE side's TWAI fails
// to start. With it down the board cannot send its status frame (spec 2.1
// sends it only "if the vehicle-side controller did start").
//
// WHAT THIS CAN AND CANNOT SHOW. It checks the setup (vehicle down,
// charger up) and that the board puts nothing on either wire. It CANNOT
// show "bridges nothing": with the vehicle controller down there is no
// vehicle traffic for a half-open bridge to forward, so a board that ran
// one would look identical. Shown 2026-10-09: l2_mutations' half-open
// mutation (healthy = v_ok || c_ok) survives here, while failed-start
// catches it. It survives the twai_transmit-ATTEMPT count too (added at
// the reviewer's suggestion, self-checked below): the attempt is refused
// before the driver API. So this guards only against the board
// transmitting of its own accord, or a future path that reaches the
// driver, and is not counted as coverage of B-7d. (2026-10-09.)
//
// PORT STEP 2b (the charge-interposer reviewer's ruling (c), 2026-11-08):
// the board now sends through twai_port, which refuses a send while it is
// down before any twai_transmit, so zero twai_transmit calls no longer
// shows the board did not try. The port counts that refusal (twai_port
// T6/T7, tx_refused), so the case also judges that tx_refused did not
// rise, and a self-check at the end shows a send refused while down is
// counted there.
void caseFailedStartVehicle() {
  boot(/*charger_starts=*/true, /*vehicle_starts=*/false);
  const uint32_t refused0 = vehTxRefused();
  check(!fake().installed() || fake().state() != TWAI_STATE_RUNNING,
        "setup: the vehicle controller did NOT come up");
  check(g_chip->mode() == mcpfake::MODE_NORMAL_OPMOD,
        "setup: the charger controller DID come up (left configuration "
        "mode), so silence on its wire is the bridge's choice");
  const size_t w0 = g_chip->wire().size();
  for (int k = 0; k < 25; k++) {
    chargerStatus();
    vehicleFrame(0x18FF4AE5);
    runBridge(100);
  }
  uint32_t chg_any = 0;
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  for (size_t i = w0; i < w.size(); i++)
    if (w[i].delivered) chg_any++;
  std::printf("  --  vehicle failed start: charger wire frames %u, vehicle "
              "frames sent %u\n", chg_any, (unsigned)vehSent().size());
  check(chg_any == 0,
        "spec 2.1: the board bridges nothing -- nothing reaches the "
        "charger wire");
  check(vehSent().empty(),
        "and nothing goes out on the vehicle side, whose controller is "
        "down");
  // Transmit ATTEMPTS toward the vehicle (reviewer's suggestion,
  // 2026-10-09): a half-open bridge would try to forward the charger
  // traffic above and be refused, which no wire shows.
  const uint32_t attempts = fake().transmitCalls();
  std::printf("  --  twai_transmit calls toward the vehicle: %u\n", attempts);
  const uint32_t refused1 = vehTxRefused();
  std::printf("  --  the vehicle port's tx_refused: %u -> %u\n", refused0,
              refused1);
  check(attempts == 0 && refused0 != UINT32_MAX && refused1 == refused0,
        "spec 2.1: the board does not even TRY to bridge -- zero "
        "twai_transmit calls, accepted or refused, and no send refused by "
        "the vehicle port (its tx_refused did not rise, twai_port T7)");
  // The counter counts a refused call, so the zero above is a reading.
  twai_message_t m;
  std::memset(&m, 0, sizeof(m));
  const esp_err_t e = twai_transmit(&m, 0);
  check(fake().transmitCalls() == attempts + 1 && e != ESP_OK,
        "counter self-check: a refused twai_transmit is counted");
  // ...and so does the port's, so the no-rise above is a reading too.
  checkTxRefusedCounts("the vehicle port is down");
}

// Spec 2.2: failed transmissions TOWARD THE CHARGER, counted only while
// the VCU's flow bit is 1, reported in 0x7F6 byte 7.
//
// The gate is the whole point of the field. It reads 0 while driving,
// however many frames bounce off a charger that is not plugged in, so any
// non-zero value means something went wrong DURING A SESSION. A test that
// only checked "failures are counted" would pass on a counter with no gate
// at all, so both halves are checked here and the ungated half comes
// first.
void caseTxFail() {
  boot();

  // The VCU's page-00 master command: d[0] page, d[1] flow, d[2] mode.
  auto vcuCommand = [](uint8_t flow, uint8_t mode) {
    const uint8_t d[8] = {0x00, flow, mode, 0, 0, 0, 0, 0};
    fake().deliver(0x18EFC000, true, d, 8);
  };
  auto txFailByte = []() -> int {
    const twaifake::Frame* f = lastFrom(DIAG_COUNTERS);
    return f ? (int)f->data[7] : -1;
  };

  // --- (a) flow 0: the charger is NOT expected -----------------------
  // Nothing acknowledges on the charger segment, so every forwarded
  // frame ages out at 100 ms and the PORT's own counters climb. The
  // spec 2.2 field must stay at zero regardless.
  // Long (60 passes) against the short flow-1 phase below (15), so that
  // failures from here, if they were BANKED and added once flow is 1,
  // would show as a count far above what 15 passes can produce (2026-10-13;
  // the implementor's note that "gated > 0" could not tell).
  g_chip->setAcknowledged(false);
  for (int i = 0; i < 60; i++) {
    vcuCommand(0, interposer::MODE_CHARGER);
    chargerStatus();
    runBridge(100);
  }
  const int ungated = txFailByte();
  std::printf("  --  flow=0, charger silent: 0x7F6 B7 = %d\n", ungated);
  check(ungated == 0,
        "with the VCU's flow bit 0, failed charger sends are NOT counted "
        "-- the field means 'failed while expected' (spec 2.2)");

  // --- (b) flow 1: now it IS expected --------------------------------
  for (int i = 0; i < 15; i++) {
    vcuCommand(1, interposer::MODE_CHARGER);
    chargerStatus();
    runBridge(100);
  }
  const int gated = txFailByte();
  std::printf("  --  flow=1, charger silent: 0x7F6 B7 = %d\n", gated);
  check(gated > 0,
        "...and with flow 1 they ARE counted, so the gate is a gate and "
        "not simply a counter that never increments");
  // Spec 2.2 counts failures WHILE flow is 1: 15 passes of 100 ms forward
  // about 15 page-00 frames toward the charger (25 passes gave 18), so the
  // count is bounded by what this phase sent, never by the 60 passes of
  // flow 0 before it.
  check(gated <= 30,
        "...and only those of the flow-1 phase: the flow-0 failures before "
        "it are not banked into the session (spec 2.2)");

  // --- (c) and it stops again when the charger comes back ------------
  g_chip->setAcknowledged(true);
  for (int i = 0; i < 12; i++) {
    vcuCommand(1, interposer::MODE_CHARGER);
    chargerStatus();
    runBridge(100);
  }
  const int settled = txFailByte();
  for (int i = 0; i < 12; i++) {
    vcuCommand(1, interposer::MODE_CHARGER);
    chargerStatus();
    runBridge(100);
  }
  std::printf("  --  charger acknowledging again: %d -> %d\n",
              settled, txFailByte());
  check(txFailByte() == settled,
        "once the charger acknowledges, the count stops rising -- it is "
        "cumulative, so it must hold rather than fall");

  assertPathsExercised();
}

// Spec 9.1 L3: real captured traffic as stimulus.
//
// 22,626 frames of the truck's own powertrain bus at 2,263 fps, replayed
// through the real bridge loop. The capture window and the bus were both
// chosen by CONTENT -- see make_l3_stimulus.py -- and the file is pinned.
//
// WHAT THIS DELIBERATELY DOES NOT ASSERT: that nothing was lost. Whether
// the charger port keeps up with 2,263 fps is a BUS LOAD question, and
// spec 9.1 says plainly that "an acceptance criterion that depends on bus
// load needs a bench run". The fakes have no shared medium, so a
// zero-loss result here would be a property of the model, not of the
// board, and asserting it would be inventing evidence.
//
// What it asserts instead holds at ANY load:
//   - the accounting CLOSES: every offered frame is either handed to the
//     bridge or counted as lost. A frame vanishing with nothing counting
//     it is a defect whatever the load;
//   - what did cross came through byte-identical and IN ORDER;
//   - the core did not trip on real traffic;
//   - the diagnostics kept their cadence underneath it.
void caseReplay() {
  // The quantised stimulus by default. L3_STIMULUS overrides it, which
  // is how the de-quantised pin (`l3_stimulus_real.txt`) is run against
  // the same case without a second copy of the harness -- the direct
  // test of whether the charger RX overflows are the logger's 1 ms
  // timestamp quantisation or something else. Printed either way, so a
  // run under the override cannot be mistaken for the default one.
  // No repo-relative default since the move to git: l3::load() finds
  // the stimulus through $REVERSE_IT_DIR (charge-interposer/paths.py).
  const char* kPath = NULL;
  if (const char* over = std::getenv("L3_STIMULUS")) {
    kPath = over;
    std::printf("  --  L3_STIMULUS override in effect: %s\n", over);
  }
  l3::Stimulus st = l3::load(kPath);
  // SERIALISED: the capture's 1 ms timestamp quantisation lets
  // several frames share an instant, which no wire can deliver.
  // See l3::serialise() for what that did to the model.
  st = l3::serialise(st);
  if (!st.loaded) {
    std::printf("  --  %s\n", st.why.c_str());
    check(false, "the pinned L3 stimulus loads and its pin matches");
    return;
  }
  std::printf("  --  %s\n", st.source_line.c_str());
  std::printf("  --  %u frames, pin %s\n",
              (unsigned)st.rows.size(), st.pin_actual.c_str());
  check(true, "the pinned L3 stimulus loads and its pin matches");

  boot();

  uint32_t offered_v = 0, offered_c = 0;
  std::vector<l3::Row> offered_veh;      // for the transparency walk
  // THE BOARD'S loop() FREE-RUNS. It does not wait for traffic, and it
  // does not get exactly one pass per burst.
  //
  // The first version of this replay advanced burst-to-burst and called
  // loop() once in between. Frames sharing a timestamp therefore arrived
  // back-to-back with no service at all, the rings backed up, and only
  // 0.9% of the traffic reached the chip. That was a property of the
  // harness: `test_tx_throughput` drives the same port directly at the
  // same rate and delivers 100%.
  //
  // So: a free-running loop with timed injection. Frames are delivered
  // when their capture timestamp arrives, and loop() runs continuously
  // underneath -- which is what the firmware actually does.
  size_t i = 0;
  uint64_t loops = 0;
  // ASK (c): localise the charger-side RX loss (310 offered, 290 read,
  // rx_ovf=20). The chip has exactly two receive buffers, so three
  // charger frames delivered between two service() calls must lose one
  // -- and this inner loop delivers EVERY frame whose timestamp has
  // arrived before calling loop() once. If the capture's charger
  // frames share timestamps, the harness hands the chip a burst that
  // no real wire could produce: frames are serialised on a 500 kbit
  // bus at >=110 us apart, while the bridge services every ~62 us, so
  // on silicon a third frame cannot arrive with both buffers still
  // full. Counted per pass so the claim rests on the distribution
  // rather than on the mechanism sounding right.
  uint32_t chg_per_pass_max = 0;
  uint32_t chg_pass_hist[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  // THE MEAN PASS PERIOD IS THE WRONG STATISTIC for this question and
  // my first answer used it. Two RX buffers overflow only when ONE pass
  // runs longer than about two minimum frame times (~190 us at 500
  // kbit); an average of 60 us says nothing about whether any single
  // pass did. A pass that happens to do a full TX refill plus the 10 ms
  // tick's diagnostics is exactly where that would happen. Collected as
  // a distribution so the tail is visible rather than summarised away.
  std::vector<uint32_t> pass_us;
  pass_us.reserve(200000);
  uint64_t prev_pass_us = g_chip->micros();
  const uint64_t t_start = g_chip->micros();
  const uint64_t span = st.rows.back().t_us;
  while (g_chip->micros() - t_start <= span || i < st.rows.size()) {
    const uint64_t elapsed = g_chip->micros() - t_start;
    uint32_t chg_this_pass = 0;
    while (i < st.rows.size() && st.rows[i].t_us <= elapsed) {
      const l3::Row& r = st.rows[i];
      if (r.charger) {
        chg_this_pass++;
        mcpfake::CanFrame f;
        std::memset(&f, 0, sizeof(f));
        f.id = r.id; f.ext = r.ext; f.len = r.len;
        std::memcpy(f.data, r.data, 8);
        g_chip->deliverFrame(f);
        offered_c++;
      } else {
        fake().deliver(r.id, r.ext, r.data, r.len);
        offered_v++;
        offered_veh.push_back(r);
      }
      i++;
    }
    if (chg_this_pass > chg_per_pass_max) chg_per_pass_max = chg_this_pass;
    chg_pass_hist[chg_this_pass < 8 ? chg_this_pass : 7]++;
    loop();
    loops++;
    {
      const uint64_t now = g_chip->micros();
      pass_us.push_back((uint32_t)(now - prev_pass_us));
      prev_pass_us = now;
    }
    g_chip->advance(50);
    if (g_chip->micros() - t_start > span + 2000000ull) break;  // safety
  }

  // Let the tail drain.
  runBridge(300);

  // --- the accounting ------------------------------------------------
  const uint32_t handed = fake().framesHandedOut();
  const uint32_t missed = fake().rxMissed();
  std::printf("  --  vehicle side: offered %u, handed to the bridge %u, "
              "lost to a full queue %u\n", offered_v, handed, missed);
  // EVERY ROW OFFERED, none skipped. One line, and it guards the
  // next edit that adds a skip to the injection loop: a replay that
  // quietly drops two thirds of its stimulus reports a beautifully
  // clean result, which is how a serialising attempt went wrong on
  // 2026-10-05 before the offered count gave it away.
  {
    uint32_t rows_v = 0, rows_c = 0;
    for (size_t q = 0; q < st.rows.size(); q++)
      (st.rows[q].charger ? rows_c : rows_v)++;
    check(offered_v == rows_v && offered_c == rows_c,
          "the replay offered EVERY stimulus row on both segments -- a "
          "dropping injector can never pass as a quiet bus");
  }

  check(handed + missed == offered_v,
        "vehicle RX accounting closes: every offered frame was either "
        "handed to the bridge or counted lost (spec 9.1 forbids a "
        "zero-loss claim from a replay, but nothing may vanish)");

  // Where did the vehicle traffic actually go? Measured, not assumed.
  {
    const std::vector<mcpfake::WireEvent>& ww = g_chip->wire();
    uint32_t deliv = 0, aborted = 0;
    for (size_t k = 0; k < ww.size(); k++)
      if (ww[k].delivered) deliv++; else aborted++;
    const twaifake::Frame* c6 = lastFrom(DIAG_COUNTERS);
    std::printf("  --  charger wire: %u events, %u delivered, %u not; "
                "0x7F6 rx_ovf=%d txfail=%d\n",
                (unsigned)ww.size(), deliv, aborted,
                c6 ? (int)c6->data[6] : -1, c6 ? (int)c6->data[7] : -1);
    std::printf("  --  txRequests=%u  wall: %.3f s elapsed\n",
                g_chip->txRequests(), g_chip->micros() / 1e6);
  }

  const uint32_t reads = g_chip->rxReads();
  std::printf("  --  charger side: offered %u, read out of the buffers %u\n",
              offered_c, reads);
  check(reads > 0, "the charger receive path ran on real traffic");
  check(reads <= offered_c,
        "...and never read out more than was offered");

  // ASK (c): WHY the charger side loses frames. The chip has two
  // receive buffers, so a pass that hands it three loses one no matter
  // how fast the firmware is -- the loss is decided before service()
  // gets a chance. This is the distribution of how many charger frames
  // this harness delivers between consecutive loop() calls.
  std::printf("  --  charger frames delivered per pass: max %u  "
              "[0]=%u [1]=%u [2]=%u [3]=%u [4]=%u [5]=%u [6]=%u [7+]=%u\n",
              chg_per_pass_max, chg_pass_hist[0], chg_pass_hist[1],
              chg_pass_hist[2], chg_pass_hist[3], chg_pass_hist[4],
              chg_pass_hist[5], chg_pass_hist[6], chg_pass_hist[7]);
  {
    // Frames that could not fit two buffers, summed over the passes
    // that delivered more than two. If this accounts for the overflow
    // count, the loss is the harness's instantaneous delivery and not
    // the firmware: on a 500 kbit wire frames are serialised at least
    // ~110 us apart while the bridge services every ~62 us, so a third
    // frame cannot arrive on silicon with both buffers still full.
    uint32_t excess = 0;
    for (uint32_t n = 3; n < 8; n++)
      excess += chg_pass_hist[n] * (n - 2);
    std::printf("  --  frames beyond the chip's two RX buffers in a "
                "single pass: %u (vs %u overflow(s) counted)\n",
                excess, g_chip->rxOverflowCount());

    // ANSWERED, 2026-10-04, and the two numbers match exactly: 20
    // excess against 20 overflows, with 310 offered and 290 read. The
    // distribution is [1]=104 [2]=73 [3]=20 and the maximum is 3, so
    // every lost frame is the third of three handed over with no
    // service in between.
    //
    // NOT REACHABLE ON SILICON, which is the part that matters. Frames
    // on a 500 kbit wire are serialised: the shortest possible frame is
    // ~47 bits with interframe space, about 94 us, and this run's
    // bridge loop ran 175,484 times in 10.5 s -- one service every
    // ~60 us. So a real charger segment cannot present a second frame
    // before the first has been read out, let alone a third. The
    // harness delivers everything whose capture timestamp has arrived
    // in one instant, and the capture's timestamps are quantised to
    // 1 ms by the logger, so three frames inside one millisecond
    // become three frames inside one microsecond.
    //
    // Same shape as the gs_usb capture ceiling found the same day:
    // offer a burst to something with a finite buffer and no chance to
    // drain, then read the shortfall as a defect in the thing being
    // measured. Left as a reported measurement rather than asserted --
    // fixing it means interleaving loop() into the delivery of
    // same-timestamp frames, which changes the replay's timing model
    // and should be a deliberate decision, not a side effect of
    // chasing this number to zero.
    // THE TAIL OF THE PASS PERIOD, which is what actually decides
    // whether two buffers are enough. Indicative only: the fake's SPI
    // timing is a model, so these are the model's numbers and not the
    // board's. Step 4's rx_ovf from 0x7F6 on silicon is the real
    // answer, and it gets recorded even when it is zero.
    if (!pass_us.empty()) {
      std::vector<uint32_t> s(pass_us);
      std::sort(s.begin(), s.end());
      const size_t n = s.size();
      std::printf("  --  bridge pass period over %u passes (MODEL, not the "
                  "board): mean %.1f us, p50 %u, p99 %u, p99.9 %u, max %u\n",
                  (unsigned)n,
                  (double)(g_chip->micros() - t_start) / (double)n,
                  s[n / 2], s[(size_t)(n * 0.99)], s[(size_t)(n * 0.999)],
                  s[n - 1]);
      // Two minimum frames is the threshold at which a third frame can
      // find both buffers full: ~47 bits each with interframe space,
      // about 94 us at 500 kbit.
      const uint32_t kTwoFrames = 190;
      uint32_t over = 0;
      for (size_t k = 0; k < n; k++)
        if (s[k] > kTwoFrames) over++;
      std::printf("  --  passes longer than two minimum frame times "
                  "(%u us), where two RX buffers could be outrun: %u\n",
                  kTwoFrames, over);
    }

    check(excess == g_chip->rxOverflowCount(),
          "every charger-side RX overflow is accounted for by frames "
          "the harness delivered beyond the chip's two buffers in one "
          "pass -- none is unexplained");
  }

  // --- transparency of what DID cross --------------------------------
  //
  // Every frame on the charger wire must match SOME offered vehicle
  // frame byte for byte. CMD_ID is excluded -- it is the one identifier
  // the core may rewrite (machine.h).
  //
  // CONTENT, and -- since 2026-10-04 -- ORDER. The order check used to
  // be deferred here with the note "worth asserting on a run where the
  // bridge keeps up; see the UNEXPLAINED note below for why this run is
  // not that". The bridge does keep up now: the shortfall that made a
  // one-way walk unsound was a chip-fake defect, not a real one, and
  // with it fixed every offered frame crosses. So the check is written.
  size_t crossed = 0, unmatched = 0, cmd_excluded = 0;
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  for (size_t k = 0; k < w.size(); k++) {
    if (!w[k].delivered) continue;
    const mcpfake::CanFrame& f = w[k].frame;
    // CMD_ID is excluded -- it is the one identifier the core may
    // rewrite (machine.h). COUNTED, not silently skipped: without this
    // the crossed total does not reconcile with the delivered total and
    // the next reader has to re-derive the difference.
    if (f.id == interposer::CMD_ID) { cmd_excluded++; continue; }
    crossed++;
    bool found = false;
    for (size_t j = 0; j < offered_veh.size() && !found; j++) {
      const l3::Row& r = offered_veh[j];
      found = (r.id == f.id && r.len == f.len &&
               std::memcmp(r.data, f.data, r.len) == 0);
    }
    if (!found) unmatched++;
  }
  std::printf("  --  transparency: %u frames crossed, %u of them matched "
              "no offered frame; %u CMD_ID frame(s) excluded (%u + %u = "
              "%u delivered)\n",
              (unsigned)crossed, (unsigned)unmatched, (unsigned)cmd_excluded,
              (unsigned)crossed, (unsigned)cmd_excluded,
              (unsigned)(crossed + cmd_excluded));
  check(crossed > 0, "real traffic did cross the bridge");
  check(unmatched == 0,
        "every frame that crossed is byte-identical to one that was "
        "offered -- nothing rewritten, nothing invented");

  // --- ORDER, PER IDENTIFIER ------------------------------------------
  //
  // Spec 2's same-identifier item is about what the charger sees for a
  // GIVEN id: successive frames of one id must reach the charger in the
  // order the vehicle sent them. Across different ids a global sequence
  // check would fail on correct behaviour, which is why this walks each
  // id separately.
  //
  // FROM mcp2515_port 2026.12.07.3 (SPEC M7's load rule, user 2026-12-05;
  // interposer spec 2: "the charger port keeps the order of every
  // frame") the global sequence IS judged as well: the displacement block
  // below counts the frames that reach the charger after a frame the
  // vehicle sent later, and asserts 0 (the charge-interposer reviewer's
  // M7 item 2, 2026-12-07). The text below is the history before it.
  //
  // WHY reordering across ids happens, stated correctly. An earlier
  // version of this comment said "the three hardware buffers arbitrate
  // by id, so a low-id frame loaded later can and should win the wire
  // first". That is wrong, and wrong in a way that would mislead
  // anyone reasoning about ordering. DS20001801J p15 s3.2, confirmed in
  // the text and on the rendered page: transmit priority inside the
  // chip "is independent from, and not necessarily related to, any
  // prioritization implicit in the message arbitration scheme built
  // into the CAN protocol". Selection among the chip's OWN buffers is
  // TXP first, then highest buffer number on a tie. The identifier
  // never enters into it.
  //
  // Ids arbitrate against OTHER NODES on the wire, once a buffer has
  // already been chosen and is driving SOF. Two different mechanisms
  // at two different boundaries, and conflating them makes the chip
  // look like it is doing something defensible with id order when it
  // is really doing something arbitrary with buffer numbers.
  //
  // So the real cause of cross-id reordering here is the same as the
  // same-id case the finding below records: equal TXP, tie broken on
  // buffer number, load order ignored.
  //
  // The comparison is on PAYLOAD SEQUENCE per id: for each id, the
  // vehicle's frames in offer order against the charger's in wire
  // order. Equal-length and byte-identical, position by position.
  {
    std::map<uint32_t, std::vector<const uint8_t*> > offered_by_id;
    std::map<uint32_t, std::vector<uint8_t> > offered_len;
    for (size_t j = 0; j < offered_veh.size(); j++) {
      const l3::Row& r = offered_veh[j];
      if (r.id == interposer::CMD_ID) continue;
      offered_by_id[r.id].push_back(r.data);
      offered_len[r.id].push_back(r.len);
    }
    std::map<uint32_t, size_t> seen_by_id;
    size_t checked = 0, out_of_order = 0, ids = 0;
    for (size_t k = 0; k < w.size(); k++) {
      if (!w[k].delivered) continue;
      const mcpfake::CanFrame& f = w[k].frame;
      if (f.id == interposer::CMD_ID) continue;
      const size_t pos = seen_by_id[f.id]++;
      std::vector<const uint8_t*>& off = offered_by_id[f.id];
      if (pos >= off.size()) { out_of_order++; continue; }
      checked++;
      if (f.len != offered_len[f.id][pos] ||
          std::memcmp(off[pos], f.data, f.len) != 0) {
        out_of_order++;
        // Print the first few rather than only a count. A bare count
        // cannot distinguish a real reordering from a flaw in this
        // check, and the id plus position is what tells them apart.
        if (out_of_order <= 4) {
          std::printf("  --  OUT OF ORDER: id 0x%X at position %u of %u; "
                      "wire len %u [", (unsigned)f.id, (unsigned)pos,
                      (unsigned)off.size(), f.len);
          for (uint8_t b = 0; b < f.len; b++)
            std::printf("%02X", f.data[b]);
          std::printf("] vs offered len %u [", offered_len[f.id][pos]);
          for (uint8_t b = 0; b < offered_len[f.id][pos]; b++)
            std::printf("%02X", off[pos][b]);
          std::printf("]\n");
          // Where DID this payload come from? If it is the NEXT offered
          // frame of the same id, the two simply swapped -- which is
          // the three-buffer arbitration case. If it appears nowhere
          // nearby, this check is measuring the wrong thing.
          for (size_t q = (pos > 4 ? pos - 4 : 0);
               q < off.size() && q < pos + 5; q++) {
            if (q == pos) continue;
            if (offered_len[f.id][q] == f.len &&
                std::memcmp(off[q], f.data, f.len) == 0)
              std::printf("  --      (that payload is offered position "
                          "%u, i.e. a swap of %+d)\n",
                          (unsigned)q, (int)q - (int)pos);
          }
        }
      }
    }
    for (std::map<uint32_t, std::vector<const uint8_t*> >::const_iterator
             it = offered_by_id.begin(); it != offered_by_id.end(); ++it)
      if (seen_by_id.count(it->first)) ids++;
    std::printf("  --  per-id order: %u ids, %u frames compared in "
                "sequence, %u out of order\n",
                (unsigned)ids, (unsigned)checked, (unsigned)out_of_order);
    // NOT a bare "no mismatches": that is the check that passes when
    // nothing crossed. It must have compared a real population first.
    check(checked > 1000 && ids > 5,
          "the order check actually had something to compare -- over a "
          "thousand frames across more than five ids");
    // NOW ASSERTED. This was a reported FINDING while the fix was a
    // pending spec decision; spec 2 was changed on 2026-10-04 (user) to
    // forbid same-identifier reordering outright, the driver implements
    // the hold, and the note below said to convert this the moment that
    // landed. Leaving it as a print afterwards would be the quiet kind
    // of rot this file keeps finding.
    //
    // Before the hold: 2 of 22,117 out of order, 16 moments with one
    // identifier in two buffers at once. After: 0 and 0, with the
    // charger wire still carrying all 22,316.
    check(out_of_order == 0,
          "spec 2: for every identifier, the charger sees that id's "
          "frames in the order the vehicle sent them");
    // Until mcp2515_port 2026.12.07.3 a check here said the chip never
    // held two frames of one identifier at once (the hold). M7's load
    // rule deleted the hold (user, 2026-12-05): two frames of one
    // identifier may now wait together, and the order of every frame is
    // judged below, across identifiers (the charge-interposer reviewer's
    // M7 item 2, 2026-12-07: "0 frames out of load order").
    check(g_chip->requestsAbovePending() == 0,
          "mcp2515_port M7: no transmit request above a buffer that is not "
          "free (errata DS80000179H item 1), over the whole replay");

    // The historical note, kept because the reasoning in it was the
    // reason the check could not be written sooner.
    //
    // The run above transposes ONE adjacent pair of 0x3FE frames out of
    // 22,117. The mechanism is understood and is in the driver, not the
    // harness: `loadAndSend()` fills whichever hardware buffer is free,
    // and the chip arbitrates between loaded buffers by TXP, breaking a
    // tie on HIGHEST BUFFER NUMBER (p15 s3.2) rather than on load
    // order. So two frames of one id in flight at once can leave in the
    // order 1-then-0. The driver never writes TXP, so every buffer sits
    // at 00 and the tie-break always decides.
    //
    // This is a spec 2 same-identifier order violation, reproduced on
    // the host for the first time. It is not asserted yet because the
    // fix -- setting TXP in load order -- is a flight behaviour change
    // that belongs in the spec before the code, and that decision is
    // the user's and the review session's. Asserting now would paint
    // the suite red on a known, understood, pending item, and a red
    // suite everyone has learned to ignore is worse than a loud line.
    //
    // WHEN THE TXP CHANGE LANDS, TURN THIS INTO A check(). It is one
    // line, and leaving it as a print afterwards would be the quiet
    // kind of rot this file keeps finding.
    // --- GLOBAL DISPLACEMENT, ACROSS ALL IDS -------------------------
    //
    // Spec 2 claims a different-id transposition is "by exactly one
    // position". That is a claim about a bound, and a bound needs the
    // DISTRIBUTION and the MAXIMUM, not an example. Three buffers can
    // be pending at once with equal TXP, and selection takes the
    // highest buffer number each time, so a pass that loads 0,1,2 and
    // then sends 2,1,0 displaces the first frame by two. Whether that
    // actually happens is measurable here.
    //
    // Displacement = wire position - offer position, in the GLOBAL
    // sequence. Measured by matching each delivered frame to the
    // earliest unconsumed offer of the same id and payload, which is
    // the only unambiguous pairing when payloads repeat.
    {
      std::map<uint32_t, size_t> cursor;
      std::map<int, uint32_t> hist;       // displacement -> count
      int worst = 0;
      size_t paired = 0;
      // Offer position of every frame, per id, in global index terms.
      // BOTH SEQUENCES MUST BE NUMBERED OVER THE SAME POPULATION.
      // Indexing offers by their raw position in `offered_veh` while
      // numbering the wire over non-CMD frames only drifts the two
      // apart by one per CMD_ID frame skipped -- 199 of them here. The
      // first version did exactly that and reported max |d| = 200 with
      // 21,901 of 22,117 frames "displaced by more than one position",
      // which is a constant offset wearing the costume of a finding.
      // `op` advances only for frames the wire sequence will also
      // count.
      std::map<uint32_t, std::vector<size_t> > offer_pos;
      size_t op = 0;
      for (size_t j = 0; j < offered_veh.size(); j++) {
        if (offered_veh[j].id == interposer::CMD_ID) continue;
        offer_pos[offered_veh[j].id].push_back(op++);
      }

      size_t wire_i = 0;
      // M7 (2026.12.07.3): a frame is out of order when it reaches the
      // charger after a frame the vehicle sent later. Counted against
      // the latest offer position seen so far, so one late frame counts
      // once, not once per frame behind it.
      size_t late = 0, latest = 0;
      bool any = false;
      uint32_t by_buffer[3] = {0, 0, 0};
      for (size_t k = 0; k < w.size(); k++) {
        if (!w[k].delivered) continue;
        const mcpfake::CanFrame& f = w[k].frame;
        if (f.id == interposer::CMD_ID) continue;
        if (w[k].buffer < 3) by_buffer[w[k].buffer]++;
        const size_t n = cursor[f.id]++;
        std::vector<size_t>& pos = offer_pos[f.id];
        if (n < pos.size()) {
          const int d = (int)wire_i - (int)pos[n];
          hist[d]++;
          if (d > worst) worst = d;
          if (-d > worst) worst = -d;
          paired++;
          if (any && pos[n] < latest) late++;
          if (!any || pos[n] > latest) latest = pos[n];
          any = true;
        }
        wire_i++;
      }
      std::printf("  --  global displacement over %u paired frames, "
                  "max |d| = %d\n", (unsigned)paired, worst);
      std::printf("  --  M7: %u of %u paired frames out of send order, every "
                  "identifier; delivered from TXB0/1/2: %u/%u/%u\n",
                  (unsigned)late, (unsigned)paired, by_buffer[0],
                  by_buffer[1], by_buffer[2]);
      // The premise: under M7's rule TXB0 is requested only while TXB1
      // and TXB2 are busy, so a frame sent from TXB0 means three frames
      // waited in the chip at once, where an order fault can show.
      check(paired > 1000 && by_buffer[0] > 0,
            "setup: the replay had all three transmit buffers in use at "
            "once (frames sent from TXB0) over a thousand paired frames");
      check(late == 0,
            "spec 2 (M7): the charger sees every frame in the order the "
            "vehicle sent it, across identifiers -- 0 out of order");
      // Print the middle of the distribution plus anything beyond 1,
      // since the spec's claim is specifically about 1.
      uint32_t beyond1 = 0;
      for (std::map<int, uint32_t>::const_iterator it = hist.begin();
           it != hist.end(); ++it) {
        if (it->first >= -3 && it->first <= 3)
          std::printf("  --      d=%+d : %u\n", it->first, it->second);
        if (it->first > 1 || it->first < -1) beyond1 += it->second;
      }
      std::printf("  --  frames displaced by MORE than one position: %u "
                  "(spec 2 says transposition is by exactly one)\n",
                  beyond1);
    }

    // --- TWO BUFFERS HOLDING ONE ID AT THE SAME MOMENT ---------------
    //
    // The precondition for a same-id transposition. If it never
    // happens, the 0x3FE pair came from somewhere else and the
    // buffer-number explanation is wrong. Recorded only from M7
    // (2026.12.07.3): the load rule keeps the order with no hold, so a
    // nonzero count here is allowed.
    std::printf("  --  moments with the same id loaded in two or more "
                "buffers at once: %u (recorded; M7 deleted the hold)\n",
                g_chip->sameIdCoresident());

    if (out_of_order == 0) {
      std::printf("  --  per-id order HOLDS on this run\n");
    } else {
      std::printf("  ***  FINDING, not asserted: %u same-id frame(s) "
                  "reached the charger out of order. Spec 2 cares about "
                  "this. Cause: equal TXP, so the chip breaks the tie on "
                  "buffer number (p15 s3.2), not load order.\n",
                  (unsigned)out_of_order);
    }
  }

  // --- THE SHORTFALL THAT USED TO BE REPORTED HERE, AND WAS NOT REAL ---
  //
  // This block used to print "UNEXPLAINED: 22,316 frames offered toward
  // the charger, 194 loaded into the chip", with a list of things ruled
  // out and "STILL OPEN: the charger TX path as main.cpp drives it --
  // up to 16 sends per loop from dispatch()". That is recorded rather
  // than deleted because the wrong answer was the informative part.
  //
  // There was no shortfall. The chip fake assembled a loaded frame only
  // when exactly 13 bytes had been clocked into LOAD TX BUFFER, while
  // the driver correctly clocks 5 header bytes plus DLC (p65 s12.6 by
  // way of s12.5). Every frame with DLC < 8 therefore left the buffer
  // unloaded while the following RTS still set TXREQ (s12.7), and that
  // buffer was then invisible to both sides: the fake's engine requires
  // TXREQ and a loaded frame, the driver reads only TXREQ. All three
  // wedged until the 100 ms age-out. 26.5% of this capture is DLC < 8.
  // See finishLoadTx() in mcp2515_fake_chip.cpp.
  //
  // The "RULED OUT" list was accurate and useless: every item on it was
  // eliminated with 8-byte payloads, which is the one DLC the broken
  // gate handled correctly. Each elimination was individually sound and
  // the set of them pointed confidently at main.cpp's dispatch() burst
  // pattern -- the last thing standing, rather than the thing shown.
  // That is the trap worth remembering: a list of ruled-out causes
  // carries no warning when every entry shares one blind spot.
  //
  // Now reported as an ordinary measurement. Still not asserted on:
  // spec 9.1 puts a load-dependent criterion on the bench, and that was
  // always the right call here even when the number was alarming.
  {
    // TXREQ edges, the shared fake's count of frames handed to the chip
    // (its old model counted LOAD TX instructions and timed load to SOF,
    // which the shared fake does not)
    const uint32_t loads = g_chip->txRequests();
    std::printf("  --  charger TX: %u offered, %u requested of the chip "
                "(%.1f%%)\n",
                offered_v, loads, 100.0 * loads / (offered_v ? offered_v : 1));
    std::printf("  --  loop() ran %llu times in %.3f s = %.0f/s; "
                "%.2f requests per loop\n",
                (unsigned long long)loops, g_chip->micros() / 1e6,
                loops / (g_chip->micros() / 1e6),
                (double)loads / (loops ? loops : 1));
    std::printf("  --  (not asserted: spec 9.1 puts a load-dependent "
                "criterion on the bench)\n");
  }

  // --- the core survived it ------------------------------------------
  const twaifake::Frame* lastst = lastFrom(DIAG_STATUS);
  check(lastst != nullptr, "diagnostics were still going at the end");
  if (lastst) {
    std::printf("  --  final 0x7F4: state=%u trip=%u flags=0x%02X\n",
                lastst->data[2], lastst->data[3], lastst->data[4]);
    check(lastst->data[3] == 0,
          "no trip on 10 s of real truck traffic (0x7F4 B3 trip_reason)");
  }
  check(countFrom(DIAG_STATUS, 0) >= 5,
        "the diagnostics kept their cadence underneath the traffic");
  assertPathsExercised();
}

// --- spec 2.3 (d9f49ea6 / d8c9e87d, user 2026-10-13): the vehicle port
// listens only while the charger is silent. The TWAI fake refuses every
// transmit in a listen-only install (ESP_ERR_NOT_SUPPORTED, counted), so
// these cases see the silence from the DRIVER's side -- the mode main.cpp
// actually put the controller in -- and not only from main.cpp's own gate.

// Frames the bridge put on the vehicle side since `from`, of any id.
uint32_t vehSince(size_t from) { return (uint32_t)(vehSent().size() - from); }

// Vehicle frames only (the charger silent), for `ms`, one every 100 ms.
void vehicleOnly(uint32_t ms) {
  for (uint32_t t = 0; t < ms; t += 100) {
    vehicleFrame(0x18FF4AE5);
    runBridge(100);
  }
}

uint32_t chargerWireCount(uint32_t id, size_t from) {
  uint32_t n = 0;
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  for (size_t i = from; i < w.size(); i++)
    if (w[i].delivered && w[i].frame.id == id) n++;
  return n;
}

void chargerFrame(uint32_t id, bool ext, bool rtr, uint8_t tag) {
  mcpfake::CanFrame f;
  std::memset(&f, 0, sizeof(f));
  f.id = id;
  f.ext = ext;
  f.rtr = rtr;
  f.len = 8;
  if (!rtr) f.data[0] = tag;
  g_chip->deliverFrame(f);
}

bool vehSentHas(uint32_t id, uint8_t tag, size_t from) {
  const std::vector<twaifake::Frame>& s = vehSent();
  for (size_t i = from; i < s.size(); i++)
    if (s[i].id == id && s[i].data[0] == tag) return true;
  return false;
}

// Spec 2.3 (4f5168ae, user 2026-10-13): the switch to listen-only after the
// power-up round "waits until all four are sent or 50 ms have passed,
// whichever comes first". Measured on the driver's side: the host-clock
// time from the round's first frame entering the driver's queue to the
// controller leaving normal mode. NOT from the normal install: setup()
// spends ~10 ms between the two on other work (the MCP2515's SPI init among
// it), which a first version of this measure counted as part of the wait.
// Until 2026-12-02 the end was the second install, in listen-only: T4's
// teardown switch. With the kept-driver switch (twai_port T14) there is one
// install, so the end is the controller's mode register leaving normal
// (g_hw_modes, the charge-interposer reviewer, 2026-12-02), which T4's
// twai_stop() does too.
// -1 if the controller did not run in normal mode and then leave it with a
// frame queued in between.
const int64_t ROUND_WAIT_MAX_US = 50000;
const int64_t SETMODE_ALLOW_US = 1000;   // the switch's own teardown

int64_t bootSwitchUs() {
  size_t i = 0;
  while (i < g_hw_modes.size() && (g_hw_modes[i].mode != TWAI_MODE_NORMAL ||
                                   !g_hw_modes[i].installed))
    i++;
  if (i + 1 >= g_hw_modes.size()) return -1;
  const uint64_t t0 = g_hw_modes[i].t_us;
  const uint64_t t1 = g_hw_modes[i + 1].t_us;
  for (uint64_t q : fake().txQueuedTimesUs()) {
    if (q >= t0 && q <= t1) return (int64_t)(t1 - q);
  }
  return -1;
}

int64_t fourFramesUs() {
  twaifake::Frame f;
  std::memset(&f, 0, sizeof(f));
  f.len = 8;
  return 4 * (int64_t)twaifake::TwaiFake::frameUs(f);
}

void caseListenOnlyBoot() {
  boot();
  {
    const int64_t sw = bootSwitchUs();
    std::printf("  --  power-up switch %lld us after the round was queued "
                "(four frames' airtime %lld us, bound %lld us)\n",
                (long long)sw, (long long)fourFramesUs(),
                (long long)ROUND_WAIT_MAX_US);
    check(sw >= fourFramesUs() && sw < ROUND_WAIT_MAX_US / 5,
          "2.3: with an ACKer the wait ends EARLY, once the four are sent: "
          "no sooner than their airtime, well under 50 ms");
    std::printf("  --  board's count %u, wait %u us; wire %u\n",
                (unsigned)intpBootRoundSent(),
                (unsigned)intpBootRoundWaitUs(), vehSince(0));
    check(intpBootRoundSent() == 4 && vehSince(0) == 4,
          "2.3: the board's count of the round is 4, and 4 are on the wire");
  }
  const size_t w0 = g_chip->wire().size();
  vehicleOnly(10000);
  std::printf("  --  10 s, charger silent: vehicle side %u frame(s) "
              "(0x7F4=%u 0x7F5=%u 0x7F6=%u 0x7F7=%u), mode %d, "
              "listen-only tx attempts %u, installs %u\n",
              vehSince(0), countFrom(DIAG_STATUS, 0),
              countFrom(DIAG_OBSERVED, 0), countFrom(DIAG_COUNTERS, 0),
              countFrom(DIAG_BUILD, 0), vehModeShown(), loTxAttempts(),
              (unsigned)fake().installModes().size());
  check(countFrom(DIAG_STATUS, 0) == 1 && countFrom(DIAG_OBSERVED, 0) == 1 &&
            countFrom(DIAG_COUNTERS, 0) == 1 && countFrom(DIAG_BUILD, 0) == 1 &&
            vehSince(0) == 4,
        "2.3: at power-up ONE round of all four status frames, and nothing "
        "else on the vehicle side in 10 s of a silent charger");
  check(vehListenOnly(),
        "2.3: the vehicle port's controller is in listen-only after the "
        "round");
  check(loTxAttempts() == 0,
        "2.3: ...and the board did not even attempt a transmit there");
  check(chargerWireCount(0x18FF4AE5, w0) >= 90,
        "2.3: frames still cross toward the charger in listen-only");
  check(fake().invalidStateCalls() == 0,
        "no wrong-state TWAI call across the mode change");
}

// Spec 2.3 with NOTHING acknowledging on the vehicle segment: none of the
// four can be sent, so the switch comes at 50 ms -- not sooner, and not
// later than 50 ms plus the switch itself -- and the round reaches the
// wire as nothing at all.
void caseRoundNoAck(bool charger_starts) {
  boot(charger_starts, /*vehicle_starts=*/true, /*vehicle_acked=*/false);
  const int64_t sw = bootSwitchUs();
  std::printf("  --  no ACKer: power-up switch %lld us after the round "
              "was queued, vehicle side %u frame(s), cut %u, discarded %u, "
              "switch fallbacks %u\n",
              (long long)sw, vehSince(0), fake().txCutByStop(),
              fake().txDiscardedByStop(), vehFallbacks());
  check(sw >= ROUND_WAIT_MAX_US &&
            sw <= ROUND_WAIT_MAX_US + SETMODE_ALLOW_US,
        "2.3: with no ACKer the switch waits out the 50 ms and comes no "
        "later than 50 ms plus the switch");
  check(vehSince(0) == 0,
        "2.3: with no ACKer none of the four reaches the wire");
  std::printf("  --  board's count %u, wait %u us\n",
              (unsigned)intpBootRoundSent(), (unsigned)intpBootRoundWaitUs());
  check(intpBootRoundSent() == 0,
        "2.3: ...and the board's count is 0, matching the wire");
  check(vehListenOnly() && loTxAttempts() == 0,
        "2.3: ...and the port is listen-only afterwards, with no transmit "
        "attempted there");
  check(noFallback("power-up switch, nothing acknowledging"),
        "2.3 (stage (b), user 2026-11-28): ...by the kept-driver switch, "
        "with no fall-back to a teardown: the head's attempt ends inside the "
        "1 ms wait (twai_port T14, T17)");
  check(fake().invalidStateCalls() == 0,
        "no wrong-state TWAI call across the wait and the switch");
}

void caseListenOnlyBootNoAck() { caseRoundNoAck(true); }

// Does the board's count agree with the frames that reached the wire?
// Every count case goes through this, and the can-fails show it can say no.
bool roundCountMatchesWire(const char* tag) {
  const unsigned n = intpBootRoundSent();
  const unsigned w = vehSince(0);
  std::printf("  --  %s: board's count %u, wire %u, recovery discarded %u, "
              "stop discarded %u (+%u cut)\n", tag, n, w,
              fake().txDiscardedByRecovery(), fake().txDiscardedByStop(),
              fake().txCutByStop());
  return n == w;
}

// Reviewer, 2026-10-14: a bus-off inside the 50 ms wait, with round frames
// still queued; they never reach the wire and must not be counted as sent.
// Since spec 2 B-7c of 2026-12-04 (user; item C) the vehicle controller
// stays bus-off and the board requests no mode switch while it is bus-off,
// so 2.3's switch to listen-only at the end of the wait is not asked for
// either: the controller is still BUS_OFF 3 s after the boot, with no
// recovery (the fake's is on the clock), no switch and no install after
// the first. Until then the case expected recovery and listen-only within
// 100 ms of the boot.
void armBusOffAfterOne() {
  fake().setBusOffAfterSent(1);
  fake().setAutoRecovery(true);
}

// Branch a of twai_fake.h's setBusOffInFlightFails: the frame halted by
// the bus-off is booked as tx_failed (and leaves msgs_to_tx) before the
// recovery discards the rest -- the reviewer's double-count edge.
void armBusOffInFlightFails() {
  armBusOffAfterOne();
  fake().setBusOffInFlightFails(true);
}

void roundBusOff(void (*arm)()) {
  g_pre_setup = arm;
  boot();
  g_pre_setup = nullptr;
  const uint32_t failed = fake().txFailedInFlightAtBusOff();
  const bool off_at_boot = fake().state() == TWAI_STATE_BUS_OFF;
  check(vehSince(0) >= 1 && off_at_boot && intpBootRoundSent() < 4,
        "premise: the bus-off struck inside the wait -- a round frame on the "
        "wire, the controller bus-off, the rest of the round not sent");
  check(roundCountMatchesWire("bus-off mid-wait"),
        "2.3: after a bus-off mid-wait the board's count equals the frames "
        "that reached the wire -- frames not sent are not counted as sent");
  const uint32_t w_boot = vehSince(0);
  const int inst0 = twai_fake_install_count();
  const uint32_t seq0 = vehSwitchSeq();
  const uint32_t disc0 = fake().txDiscardedByRecovery();
  bool left_bus_off = false;
  for (int i = 0; i < 30; i++) {     // 3 s, the charger silent
    vehicleFrame(0x18FF4AE5);
    for (int k = 0; k < 10; k++) {
      runBridge(10);
      if (fake().state() != TWAI_STATE_BUS_OFF) left_bus_off = true;
    }
  }
  std::printf("  --  3 s later: driver state %d (BUS_OFF %d), left it %d, "
              "in-flight booked failed %u, recovery discarded +%u, switches "
              "%u -> %u, installs %d -> %d, vehicle side +%u\n",
              (int)fake().state(), (int)TWAI_STATE_BUS_OFF,
              left_bus_off ? 1 : 0, failed,
              fake().txDiscardedByRecovery() - disc0, seq0, vehSwitchSeq(),
              inst0, twai_fake_install_count(), vehSince(0) - w_boot);
  check(!left_bus_off && fake().state() == TWAI_STATE_BUS_OFF &&
            fake().txDiscardedByRecovery() == disc0,
        "spec 2 (B-7c): the vehicle controller stays bus-off after the "
        "power-up round -- no recovery, though the fake would complete one "
        "on the clock");
  check(seq0 == 0 && vehSwitchSeq() == 0 &&
            twai_fake_install_count() == inst0 && inst0 == 1,
        "spec 2 (B-7c): the board requests no mode switch while it is "
        "bus-off, not even 2.3's switch to listen-only at the end of the "
        "wait (no switch, one install only)");
  check(vehSince(0) == w_boot, "...and nothing more reaches the vehicle "
                               "side");
  judgeBridgeOkWhileVehBusOff();
}

void caseRoundBusOff() { roundBusOff(armBusOffAfterOne); }
void caseRoundBusOffInFlightFails() { roundBusOff(armBusOffInFlightFails); }

// CAN-FAIL for roundCountMatchesWire: the fake misreports an empty queue
// in a no-ACKer boot, so a count derived from msgs_to_tx reads frames as
// sent while the wire carries none. The check must say they disagree.
void armMisreport() { fake().setMisreportQueueEmpty(true); }

void caseRoundCountCanFail() {
  g_pre_setup = armMisreport;
  boot(true, true, /*vehicle_acked=*/false);
  g_pre_setup = nullptr;
  check(vehSince(0) == 0 && intpBootRoundSent() > 0,
        "can-fail premise: with msgs_to_tx misreported, the board counts "
        "frames the wire never carried");
  check(!roundCountMatchesWire("can-fail, misreported queue"),
        "can-fail: roundCountMatchesWire reports the disagreement");
}
void caseFailedStartNoAck() { caseRoundNoAck(false); }

// Spec 2.3 / 8.2, the switch-discard route (reviewer, 2026-10-16; spec 12's
// 2.3 entry, 8f228da8a7c2b995). With nothing on the vehicle segment
// acknowledging, the head frame retries for ever at error-passive and never
// reaches bus-off, so bridged frames queue behind it. 2 s after the charger
// goes quiet the switch to listen-only removes the queue: with the
// kept-driver switch (stage (b), 2026-12-02) it holds the frames and hands
// them to the bridge (twai_port T17), with no fall-back to a teardown
// (noFallback(), checked here); before it, T4's teardown discarded them,
// uncounted (spec 12's 2.3 entry, a known FAIL until then). 2.3: a
// vehicle-bound frame pending at that switch "is either
// sent or counted"; 8.2: a bridged frame that failed to reach the vehicle
// clears bridge_ok for its interval, and the board's own diagnostic frames
// failing do not count. Read off the wire, the interval that carries the
// switch is the one the first 0x7F4 after the return to normal reports: no
// frame reached the wire since the healthy 0x7F4s before the ACK went.
//
// `bridged`: charger frames are bridged into the stuck queue (the case).
// Without them only the board's own frames queue and are discarded (the
// control: bridge_ok must stay set). No refusal is in the judged interval:
// the queue stays under the TX queue the bridge configured, the only point
// at which the real driver refuses, and no by-id knob is set.
//
// Which frames the switch threw away is the case's own record: every frame
// the driver accepted from the ACK's loss to the switch (the fake's
// accepted-frame hook), none of which reached the wire (checked). It holds
// however the port switches: a teardown discards them (the fake's
// droppedAtStopIds()), and the kept-driver switch removes them and hands
// them to the bridge's hook (twai_port T14, T17), so droppedAtStopIds()
// stays empty (the charge-interposer reviewer, 2026-12-01, for the bridge's
// T14 adoption).
//
// The record is checked against the fake's own count of the frames it lost
// from then to the switch, by either route: a teardown's drop list, a
// cleared queue, and frames an abort removed from the transmit buffer
// (recordMatchesLoss). Those it already held when the record started (its
// pending count then) are added to the record's side. The can-fail is
// caseSwitchRecordCanFail.
std::vector<uint32_t> g_accepted_ids;
void recordAccepted(const twai_message_t* m, void*) {
  g_accepted_ids.push_back(m->identifier);
}

struct LossMark {
  size_t dropped;
  uint32_t cleared;
  int removed;
  uint32_t pending;
};
LossMark lossMark() {
  return {fake().droppedAtStopIds().size(), twai_fake_tx_discarded_by_clear(),
          twai_fake_ll_removed(), fake().pendingTx()};
}
// The frames the fake lost since `m`, by every route a switch takes.
uint32_t lostSince(const LossMark& m) {
  return (uint32_t)(fake().droppedAtStopIds().size() - m.dropped) +
         (twai_fake_tx_discarded_by_clear() - m.cleared) +
         (uint32_t)(twai_fake_ll_removed() - m.removed);
}
bool recordMatchesLoss(const LossMark& m, const char* label) {
  const uint32_t lost = lostSince(m);
  const uint32_t want = (uint32_t)g_accepted_ids.size() + m.pending;
  std::printf("  --  %s: the fake lost %u since the record started; the "
              "record holds %u, plus %u already pending then\n",
              label, lost, (uint32_t)g_accepted_ids.size(), m.pending);
  return lost == want;
}

// Up to the switch, with the record on: the ACK lost, `bridged` charger
// frames bridged into the stuck queue (or none), 2 s of charger silence.
// `record` false is the can-fail's broken record: the hook never set.
struct ToSwitch {
  size_t w0;
  uint32_t pending;
  LossMark mark;
  bool switched;
};
ToSwitch runToSwitch(bool bridged, bool record) {
  ToSwitch t;
  fake().setAcknowledged(false);
  t.w0 = vehSent().size();
  g_accepted_ids.clear();
  t.mark = lossMark();
  if (record) twai_fake_set_tx_accepted_hook(recordAccepted, nullptr);
  if (bridged) {
    for (int i = 0; i < 10; i++) {
      chargerStatus();
      runBridge(100);
    }
  }
  t.pending = fake().pendingTx();
  vehicleOnly(2500);
  runBridge(20);
  t.switched = vehListenOnly();
  twai_fake_set_tx_accepted_hook(nullptr, nullptr);
  return t;
}

// CAN-FAIL for the record: with the hook never set, the record is empty
// while the switch threw frames away, and recordMatchesLoss must say so.
void caseSwitchRecordCanFail() {
  boot();
  feed(12);
  const ToSwitch t = runToSwitch(true, /*record=*/false);
  check(t.switched && lostSince(t.mark) > 0,
        "can-fail premise: the switch threw frames away");
  check(!recordMatchesLoss(t.mark, "can-fail, no record"),
        "can-fail: recordMatchesLoss reports an empty record as wrong");
}

// CAN-FAIL for noFallback() and for the busy-wait hook: with the clock
// standing still through busy waits (the harness before 2026-12-02), the
// head's attempt never ends inside the switch's wait, the switch falls back,
// and noFallback() must say so.
void caseSwitchFallbackCanFail() {
  g_wait_moves = false;
  boot();
  feed(12);
  const ToSwitch t = runToSwitch(true, /*record=*/true);
  g_wait_moves = true;
  check(t.switched && g_wait_calls > 0,
        "can-fail premise: the port switched, and its busy waits reached the "
        "hook, which left the clock standing");
  check(!noFallback("can-fail, the clock standing still"),
        "can-fail: noFallback() reports the fall-back");
}

// Spec 2.4 (stage (b), the charge-interposer reviewer's yes of 2026-12-02):
// "the RX overflow count (8.2) includes received frames that a switch's
// fallback teardown (twai_port T14) discards". Spec 2.3 allows the
// fallback only when the board's own frame cannot leave its transmit buffer
// within 1 ms (twai_port T17's wait runs out). The fake has no frame that
// stays in transmission past 1 ms while the clock moves: its arbitration-
// loss knob KEEPS a frame awaiting, which T17's re-abort then removes (tried
// first: no fallback). So the case makes the wait run out the way
// switch-fallback-can-fail does: the clock stands still through the
// switch's busy wait, with the head unacknowledged and on the wire. The
// wait hook, called inside that wait, puts vehicle frames in the receive
// queue, as frames arriving during the wait; the fallback's teardown
// discards them. Judged on the wire: 0x7F6's rx overflow count (B6,
// intp_rx_overflow, since boot) rises by the frames the port discarded, and
// the first 0x7F4 after the return reports bridge_ok CLEAR. The port's
// counts (switch_fallbacks, rx_discarded_teardown) are premises only.
// WHAT IT DOES NOT SHOW: why a wait would run out on the board; as the
// retired rx-lost-at-recovery did, the case judges the mapping, not that
// the loop reaches it on its own. Can-fail: ../../harness_checks/l2_mutations.sh FB
// (main.cpp's sum without the fallback's discards).
const uint32_t FALLBACK_RX_FRAMES = 6;
bool g_fb_armed = false;
uint32_t g_fb_hook_calls = 0;
uint32_t g_fb_delivered = 0;
uint32_t g_fb_waiting = 0;
bool fallbackWait(int64_t deadline_us, void* ctx) {
  if (g_fb_armed) {
    g_fb_armed = false;
    g_fb_hook_calls++;
    const uint8_t d[8] = {0xFB, 0, 0, 0, 0, 0, 0, 0};
    for (uint32_t i = 0; i < FALLBACK_RX_FRAMES; i++) {
      fake().deliver(0x18FF4BE5, true, d, 8);
      g_fb_delivered++;
    }
    g_fb_waiting = fake().rxQueueLen();
  }
  return busyWaitMoves(deadline_us, ctx);
}

void caseFallbackRxOverflow() {
  boot();
  feed(15);
  const twaifake::Frame* c6a = lastFrom(DIAG_COUNTERS);
  const int ovf0 = c6a ? (int)c6a->data[6] : -1;
  can_port_status_t s0, s1;
  std::memset(&s0, 0, sizeof(s0));
  std::memset(&s1, 0, sizeof(s1));
  const bool read0 = twai_port_status(&s0) == ESP_OK;
  twai_fake_set_wait_hook(fallbackWait, nullptr);
  // runToSwitch(): the head unacknowledged and retrying, bridged frames
  // queued behind it, then the charger quiet until the switch. The clock
  // stands still through busy waits, and the hook is armed, from 100 ms
  // before the switch: the first busy wait from there is the switch's.
  fake().setAcknowledged(false);
  for (int i = 0; i < 10; i++) {
    chargerStatus();
    runBridge(100);
  }
  vehicleOnly(1900);
  g_wait_moves = false;
  g_fb_armed = true;
  vehicleOnly(600);
  runBridge(20);
  g_wait_moves = true;
  const bool switched = vehListenOnly();
  twai_fake_set_wait_hook(busyWaitMoves, nullptr);
  const bool read1 = twai_port_status(&s1) == ESP_OK;
  const uint32_t fb = s1.switch_fallbacks - s0.switch_fallbacks;
  const uint32_t torn = s1.rx_discarded_teardown - s0.rx_discarded_teardown;
  const uint32_t lost = s1.rx_lost - s0.rx_lost;
  const size_t mark = vehSent().size();
  fake().setAcknowledged(true);
  feed(15);
  feed(25);
  const twaifake::Frame* c6b = lastFrom(DIAG_COUNTERS);
  const int ovf1 = c6b ? (int)c6b->data[6] : -1;
  const std::vector<int> ok = bridgeOkFrom(mark);
  std::printf("  --  fallback: hook calls %u, frames delivered in the wait %u "
              "(receive queue %u); switched %d; the port's switch_fallbacks "
              "+%u, rx_discarded_teardown +%u, rx_lost +%u; 0x7F6 rx_ovf %d "
              "-> %d; bridge_ok of the 0x7F4s after the return: %s\n",
              g_fb_hook_calls, g_fb_delivered, g_fb_waiting, switched ? 1 : 0,
              fb, torn, lost, ovf0, ovf1, okList(ok).c_str());
  check(read0 && read1 && g_fb_hook_calls == 1 &&
            g_fb_waiting >= FALLBACK_RX_FRAMES,
        "setup: the switch's busy wait reached the hook, and the frames it "
        "delivered were waiting in the vehicle receive queue");
  check(switched && fb == 1,
        "setup: the port switched to listen-only, by one fallback to a "
        "teardown (twai_port T14: the board's frame did not leave its "
        "transmit buffer within 1 ms)");
  check(torn >= FALLBACK_RX_FRAMES && lost == 0,
        "setup: the fallback's teardown discarded the waiting frames (the "
        "port's rx_discarded_teardown), and no frame was lost any other way "
        "(rx_lost unchanged)");
  check(ovf0 >= 0 && ovf1 >= 0 && (uint32_t)(ovf1 - ovf0) == torn,
        "spec 2.4 / 8.2: received frames that a switch's fallback teardown "
        "discards are counted as RX overflow (0x7F6 rx_ovf rises by them)");
  check(!ok.empty() && ok[0] == 0,
        "spec 8.2: ...and the first status frame after the return reports "
        "bridge_ok CLEAR");
  assertPathsExercised();
}

void bridgeOkSwitchDiscard(bool bridged) {
  boot();
  const size_t a = vehSent().size();
  feed(12);
  const std::string before = bridgeOkFlags(a);
  check(vehNormal(), "setup: normal while the charger talks");

  const ToSwitch t = runToSwitch(bridged, true);
  const size_t w0 = t.w0;
  const uint32_t pending = t.pending;
  const bool switched = t.switched;
  check(recordMatchesLoss(t.mark, bridged ? "bridged" : "own frames only"),
        "setup: the case's record of the frames thrown away at the switch "
        "matches the fake's own count of the frames it lost");
  uint32_t n_bridged = 0, n_own = 0, n_other = 0;
  for (uint32_t id : g_accepted_ids) {
    if (id == CHG_FRAME_ID) n_bridged++;
    else if (id >= DIAG_STATUS && id <= DIAG_BUILD) n_own++;
    else n_other++;
  }
  const uint32_t on_wire = (uint32_t)(vehSent().size() - w0);

  fake().setAcknowledged(true);
  const size_t b = vehSent().size();
  feed(25);
  const std::string after = bridgeOkFlags(b);

  std::printf("  --  %s: queued at the quiet %u (TX queue %u), on the wire "
              "while unacknowledged %u; accepted while unacknowledged, so "
              "thrown away at the switch: bridged %u, "
              "own 0x7F4-0x7F7 %u, other %u; refused by id %u; dropped at a "
              "stop %u, aborted out %d; switch fallbacks %u; bridge_ok "
              "before=%s after the return=%s\n",
              bridged ? "bridged" : "own frames only", pending,
              fake().configuredTxQueueLen(), on_wire, n_bridged, n_own,
              n_other, fake().refusedById(),
              (unsigned)fake().droppedAtStopIds().size(),
              twai_fake_ll_removed(), vehFallbacks(), before.c_str(),
              after.c_str());
  check(before.find('1') != std::string::npos,
        "bridge_ok is SET on a healthy bridge");
  check(switched, "setup: the port switched to listen-only 2 s after the "
                  "charger went quiet");
  check(on_wire == 0, "setup: nothing reached the vehicle wire while nothing "
                      "acknowledged (the head retried for ever)");
  check(noFallback("switch to listen-only, nothing acknowledging"),
        "spec 2.3 (stage (b), user 2026-11-28): the switch did not fall back "
        "to a teardown -- the head's unacknowledged attempt ends inside the "
        "1 ms wait, so this is not the exception (twai_port T14, T17)");
  // The queue only grows while the head is stuck, so what the switch threw
  // away is its high-water mark.
  const uint32_t n_dropped = n_bridged + n_own + n_other;
  check(n_dropped >= 1 && n_dropped < fake().configuredTxQueueLen() &&
            fake().refusedById() == 0,
        "setup: no refusal in the judged interval -- the queue never filled "
        "the configured TX queue, and no by-id knob was set");
  if (bridged) {
    check(n_bridged >= 5, "setup: bridged charger frames were among the "
                          "frames discarded at the switch");
    check(!after.empty() && after[0] == '0',
          "spec 2.3 / 2.4 / 8.2: bridged frames discarded at the switch to "
          "listen-only are counted -- the first 0x7F4 after the return "
          "reports bridge_ok CLEAR (stage (b), user 2026-11-28: each "
          "bridged frame held at a switch to listen-only counts as a "
          "bridged frame that failed to reach the vehicle; a known FAIL "
          "from src 36edf3e55552, 2026-10-16, until the bridge's T14 "
          "adoption)");
  } else {
    check(n_bridged == 0 && n_own >= 1,
          "setup: only the board's own frames were discarded at the switch");
    check(!after.empty() && after[0] == '1',
          "spec 8.2: the board's own frames discarded at the switch do NOT "
          "clear bridge_ok");
  }
  check(!after.empty() && after[after.size() - 1] == '1',
        "...and bridge_ok is SET again on a later clean interval");
  assertPathsExercised();
}
void caseBridgeOkSwitchDiscard() { bridgeOkSwitchDiscard(true); }
void caseBridgeOkSwitchDiscardDiagOnly() { bridgeOkSwitchDiscard(false); }

// The "no transmit attempted" checks of the two cases below judge both the
// fake's count of twai_transmit calls in listen-only and the vehicle port's
// tx_refused (port step 2b, the charge-interposer reviewer's ruling (c),
// 2026-11-08: twai_port may refuse a listen-only send before
// twai_transmit), and each case ends with the self-check that a send
// refused in listen-only is counted there.
void caseListenOnlySwitch() {
  boot();
  vehicleOnly(1000);
  const uint32_t refused0 = vehTxRefused();
  const size_t v0 = vehSent().size();
  // none of these is a valid charger frame (2.3: "Bus errors and anything
  // else on that segment do not count"; an RTR is not forwarded, so it
  // cannot be the frame the port switches for -- reviewer, 2026-10-13)
  g_chip->injectReceiveErrors(40);
  vehicleOnly(300);
  chargerFrame(0x18FF50E5, true, false, 0x11);   // extended, SA 0xE5
  vehicleOnly(300);
  chargerFrame(0x7C0, false, false, 0x12);       // standard, low byte C0
  vehicleOnly(300);
  chargerFrame(0x18FF50C0, true, true, 0);       // extended RTR, SA 0xC0
  vehicleOnly(300);
  std::printf("  --  after error frames, SA 0xE5, standard 0x7C0, RTR 0xC0: "
              "vehicle side +%u, mode %d, rx errors injected %u\n",
              vehSince(v0), vehModeShown(),
              g_chip->receiveErrorsInjected());
  check(g_chip->receiveErrorsInjected() == 40,
        "the error-frame burst was injected on the charger segment");
  check(vehListenOnly() && vehSince(v0) == 0,
        "2.3: error frames, an extended frame from SA 0xE5, a standard 0x7C0 "
        "and an extended RTR from SA 0xC0 leave the port listen-only, with "
        "nothing on the vehicle side");
  const size_t v1 = vehSent().size();
  chargerFrame(CHG_FRAME_ID, true, false, 0x5C);   // the valid one
  runBridge(20);
  check(vehNormal(),
        "2.3: the first extended data frame from SA 0xC0 switches the port "
        "to normal");
  check(vehSentHas(CHG_FRAME_ID, 0x5C, v1),
        "2.3: ...and THAT frame reaches the vehicle side (switch first, then "
        "forward)");
  const uint32_t refused1 = vehTxRefused();
  std::printf("  --  listen-only tx attempts %u; the vehicle port's "
              "tx_refused %u -> %u\n", loTxAttempts(), refused0, refused1);
  check(loTxAttempts() == 0 && refused0 != UINT32_MAX && refused1 == refused0,
        "2.3: no transmit was attempted while the controller was listen-only "
        "-- no twai_transmit call there, and no send refused by the vehicle "
        "port (its tx_refused did not rise, twai_port T7)");
  const size_t v2 = vehSent().size();
  feed(13);
  check(countFrom(DIAG_OBSERVED, v2) >= 1,
        "8.2: status frames resume in normal mode");
  assertPathsExercised();
  // back to listen-only for the self-check (2.1 s of a silent charger)
  vehicleOnly(2100);
  runBridge(20);
  check(vehListenOnly(),
        "self-check premise: listen-only again 2.1 s after the charger");
  checkTxRefusedCounts("listen-only");
}

void caseListenOnlyRevert() {
  boot();
  feed(20);                                       // charger talking, 2 s
  check(vehNormal(), "normal while the charger talks");
  const size_t installs = fake().installModes().size();
  const size_t hw_changes = g_hw_modes.size();
  // a 1.9 s gap, then the charger again: the port must not fall back
  vehicleOnly(1900);
  check(vehNormal() && fake().installModes().size() == installs &&
            g_hw_modes.size() == hw_changes,
        "2.3: still normal 1.9 s after the last charger frame, with no "
        "reinstall in between");
  feed(5);
  check(fake().installModes().size() == installs &&
            g_hw_modes.size() == hw_changes,
        "2.3: ...and the charger's next frame finds it never left normal");
  // now 2.1 s of silence: back to listen-only
  vehicleOnly(2100);
  runBridge(20);
  check(vehListenOnly(),
        "2.3: listen-only 2.1 s after the last charger frame");
  const size_t v0 = vehSent().size();
  const size_t w0 = g_chip->wire().size();
  const uint32_t refused0 = vehTxRefused();
  vehicleOnly(5000);
  const uint32_t refused1 = vehTxRefused();
  std::printf("  --  5 s after the fall-back: vehicle side +%u, listen-only "
              "tx attempts %u, the vehicle port's tx_refused %u -> %u, "
              "frames toward the charger %u\n",
              vehSince(v0), loTxAttempts(), refused0, refused1,
              chargerWireCount(0x18FF4AE5, w0));
  check(vehSince(v0) == 0 && loTxAttempts() == 0 &&
            refused0 != UINT32_MAX && refused1 == refused0,
        "2.3 / 8.2: nothing on the vehicle side in listen-only -- no status "
        "frame, no forwarded frame -- and no transmit attempted: no "
        "twai_transmit call there, and no send refused by the vehicle port "
        "(its tx_refused did not rise, twai_port T7)");
  check(chargerWireCount(0x18FF4AE5, w0) >= 45,
        "2.3: frames still cross toward the charger");
  // the self-check, while still listen-only (its own attempt comes after
  // the judged checks above)
  checkTxRefusedCounts("listen-only");
  const size_t v1 = vehSent().size();
  chargerFrame(CHG_FRAME_ID, true, false, 0x6D);
  runBridge(20);
  check(vehNormal() && vehSentHas(CHG_FRAME_ID, 0x6D, v1),
        "2.3: the charger's return switches the port back, and its first "
        "frame reaches the vehicle side");
  assertPathsExercised();
}

// Spec 8.3: "A diag line at the 1 Hz cadence" -- in listen-only too, where
// 2.3 forbids the status frames ("its counters are read over USB serial on a
// bring-up build"). Before a329f40 the report was skipped with the frame.
// Judged by one predicate, so the can-fail below exercises the same code.
bool reportsAtOneHz(uint32_t delta, uint32_t seconds, const char* tag) {
  std::printf("  --  %s: %u report(s) in %u s\n", tag, delta, seconds);
  return delta + 1 >= seconds && delta <= seconds + 1;
}

void caseDiagListenOnly() {
  boot();
  const uint32_t r0 = intpDiagReports();
  const size_t v0 = vehSent().size();
  vehicleOnly(10000);
  check(vehListenOnly(),
        "premise: the port is listen-only (charger silent since boot)");
  check(reportsAtOneHz(intpDiagReports() - r0, 10, "listen-only, 10 s"),
        "8.3 / 2.3: the diag report keeps its 1 Hz cadence in listen-only");
  check(vehSince(v0) == 0 && countFrom(DIAG_STATUS, v0) == 0,
        "2.3: ...and no status frame goes with it (nothing on the vehicle "
        "side)");
  // CAN-FAIL for the predicate, on this run's own data: a report gated with
  // the frames (the 6cacaf88 / 615821b behaviour, E10) would have counted
  // what the wire carried in listen-only, which is nothing.
  check(!reportsAtOneHz(countFrom(DIAG_STATUS, v0), 10,
                        "can-fail: a frame-gated count"),
        "can-fail: the predicate rejects a frame-gated count of 0 in 10 s");
  check(!reportsAtOneHz(100, 10, "can-fail: one report per 100 ms tick"),
        "can-fail: ...and a count that ran at the loop's tick, not 1 Hz");
  // the charger talks: normal mode, reports and 0x7F5 both at 1 Hz
  const uint32_t r1 = intpDiagReports();
  const size_t v1 = vehSent().size();
  feed(50);
  check(vehNormal(), "normal while the charger talks");
  const uint32_t obs = countFrom(DIAG_OBSERVED, v1);
  check(reportsAtOneHz(intpDiagReports() - r1, 5, "normal, 5 s"),
        "8.3: 1 Hz in normal mode too");
  check(obs + 1 >= 5 && obs <= 6,
        "8.2: ...with 0x7F5 going out about once a second alongside");
  // silent again: back to listen-only, the report carries on
  vehicleOnly(2100);
  runBridge(20);
  check(vehListenOnly(),
        "2.3: listen-only 2.1 s after the last charger frame");
  const uint32_t r2 = intpDiagReports();
  const size_t v2 = vehSent().size();
  vehicleOnly(5000);
  check(reportsAtOneHz(intpDiagReports() - r2, 5, "fallen back, 5 s"),
        "8.3: 1 Hz after falling back to listen-only");
  check(vehSince(v2) == 0 && loTxAttempts() == 0,
        "2.3: ...with nothing on the vehicle side and no transmit attempted");
}

// Spec 6.1 / 8.3 (step 4 item 2, 2026-10-14): the VCM sends its STAND_BY
// more than once, ~50 ms apart: 1 to 15 frames on the truck
// (page00_burst_cadence.txt); the 20 here are this case's own choice, as in
// the simulator of that day. The boundary resets on every
// frame, but it is ONE event line: on the board 88566aee printed "session
// over a=2" twenty times, because the collapse read the event buffer that
// main.cpp empties every pass. Counted by intpBoundaryLogs(), which that
// emptying cannot reach. Judged by one predicate, so the can-fails below
// exercise the same code.
bool oneLinePerBoundary(uint32_t delta, uint32_t boundaries, const char* tag) {
  std::printf("  --  %s: %u boundary line(s) for %u boundary\n", tag, delta,
              boundaries);
  return delta == boundaries;
}

// The VCU's page 00 (protocol.py CMD_ID / enc_master: B1 flow, B2 mode),
// n frames 50 ms apart, the charger talking throughout so the vehicle port
// stays normal (2.3).
void vcuPage00(uint8_t flow, uint8_t mode, int n) {
  const uint8_t d[8] = {0x00, flow, mode, 0, 0, 0, 0, 0};
  for (int i = 0; i < n; i++) {
    chargerStatus();
    fake().deliver(0x18EFC000, true, d, 8);
    runBridge(50);
  }
}

void caseBoundaryOneLine() {
  boot();
  feed(5);
  const uint32_t b0 = intpBoundaryLogs();
  vcuPage00(0, 2, 20);                  // STAND_BY, 20 times
  check(oneLinePerBoundary(intpBoundaryLogs() - b0, 1,
                           "20 STAND_BY frames"),
        "6.1 / 8.3: one boundary line for 20 STAND_BY frames, read "
        "across the board's clearEvents()");
  vcuPage00(0, 2, 40);                  // the standing command, 2 s more
  check(oneLinePerBoundary(intpBoundaryLogs() - b0, 1,
                           "...and 40 more STAND_BY frames after it"),
        "6.1 / 8.3: the standing STAND_BY after the burst adds no line");
  check(!oneLinePerBoundary(20, 1, "can-fail: a line per frame"),
        "can-fail: a line per frame of the burst (88566aee's 20) is refused");
  check(!oneLinePerBoundary(0, 1, "can-fail: no line"),
        "can-fail: a boundary with no line is refused");
  assertPathsExercised();
}

// Spec 2.2 (6bcefad7212c2746; the user's ruling, 2026-10-15): a frame is
// sent toward the charger only if it was queued at most 100 ms before, the
// 100 ms counting from when it was QUEUED, not from when it was loaded. On
// the bench 88566aee delivered a frame 188 ms after it was queued: it waited
// ~88 ms behind a frame of its own identifier (the same-id hold, 2), was
// loaded, and was then given a fresh 100 ms in the transmit buffer (step 4
// item 4, run 7).
//
// One identifier at 50/s with nothing acknowledging, so each frame after
// the first waits in the driver's queue until the buffer ahead of it frees.
// Per frame: when the vehicle side handed it in, when the chip first held
// it in a transmit buffer, and its outcome on the wire (the chip's own
// record). Every outcome must come by queue time + 100 ms; a frame loaded
// fresh must still get its whole 100 ms. Then the charger comes back, and
// nothing older than 100 ms since queued may be delivered.
const uint32_t AGE_ID = 0x18FFAA01;     // no section 4 override touches it
const uint64_t AGE_US = 100000;
// The board stamps a frame with its last service tick (whole ms), and an
// abort takes effect once the attempt in flight ends (p16 s3.6 note 1,
// ~0.3 ms at 500 kbit/s): 2 ms covers both and one 250 us step.
const uint64_t AGE_SLACK_US = 2000;

struct AgeFrame {
  uint64_t queued = 0, loaded = 0, ended = 0;
  bool was_loaded = false, ended_seen = false, delivered = false;
};

// The outcome bound, as one predicate so the can-fails exercise it.
bool endsWithinAgeOut(uint64_t queued, uint64_t ended) {
  return ended - queued <= AGE_US + AGE_SLACK_US;
}
// ...and the other side: a frame abandoned well before 100 ms since queued
// lost time it was owed (the 1-tick stamp is the only allowance).
bool keepsItsWholeAge(uint64_t queued, uint64_t ended) {
  return ended - queued + AGE_SLACK_US >= AGE_US;
}

void stepWatchingLoads(std::map<uint8_t, AgeFrame>& m, uint32_t ms) {
  const uint64_t until = g_chip->micros() + (uint64_t)ms * 1000;
  while (g_chip->micros() < until) {
    loop();
    for (int n = 0; n < 3; n++) {
      if (!g_chip->txLoaded(n) || g_chip->txFrameId(n) != AGE_ID) continue;
      auto it = m.find(g_chip->txFrameByte0(n));
      if (it != m.end() && !it->second.was_loaded) {
        it->second.was_loaded = true;
        it->second.loaded = g_chip->micros();
      }
    }
    g_chip->advance(250);
  }
}

void ageFrame(std::map<uint8_t, AgeFrame>& m, uint8_t seq) {
  const uint8_t d[8] = {seq, 0xA5, 0, 0, 0, 0, 0, 0};
  m[seq].queued = g_chip->micros();
  fake().deliver(AGE_ID, true, d, 8);
}

void caseAgeFromQueue() {
  boot();
  feed(5);
  std::map<uint8_t, AgeFrame> m;
  const size_t wire0 = g_chip->wire().size();

  // --- silent: 30 frames at 50/s, nothing acknowledging ----------------
  g_chip->setAcknowledged(false);
  uint8_t seq = 1;
  for (; seq <= 30; seq++) {
    ageFrame(m, seq);
    stepWatchingLoads(m, 20);
  }
  stepWatchingLoads(m, 5);
  const uint8_t last_silent = (uint8_t)(seq - 1);
  // --- the charger returns: 15 more at 50/s, then let them settle ------
  const uint64_t back_us = g_chip->micros();
  g_chip->setAcknowledged(true);
  for (; seq <= 45; seq++) {
    ageFrame(m, seq);
    stepWatchingLoads(m, 20);
  }
  stepWatchingLoads(m, 200);

  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  for (size_t i = wire0; i < w.size(); i++) {
    if (w[i].frame.id != AGE_ID) continue;
    auto it = m.find(w[i].frame.data[0]);
    if (it == m.end() || it->second.ended_seen) continue;
    it->second.ended_seen = true;
    it->second.ended = w[i].t_us;
    it->second.delivered = w[i].delivered;
  }

  int fresh = 0, late = 0, ended_silent = 0, over = 0, short_fresh = 0;
  int delivered_after = 0, delivered_old = 0;
  uint64_t worst = 0, worst_late_wait = 0;
  for (auto& kv : m) {
    const AgeFrame& a = kv.second;
    if (!a.ended_seen) continue;
    const uint64_t age = a.ended - a.queued;
    if (age > worst) worst = age;
    if (!endsWithinAgeOut(a.queued, a.ended)) {
      over++;
      std::printf("  --  seq %u: queued %.1f ms, loaded %+.1f ms after, "
                  "%s %.1f ms after it was queued\n", kv.first,
                  a.queued / 1000.0,
                  a.was_loaded ? (a.loaded - a.queued) / 1000.0 : -1.0,
                  a.delivered ? "DELIVERED" : "abandoned", age / 1000.0);
    }
    if (kv.first > last_silent || a.delivered) {
      if (a.delivered && a.ended >= back_us) {
        delivered_after++;
        if (!endsWithinAgeOut(a.queued, a.ended)) delivered_old++;
      }
      continue;
    }
    if (!a.was_loaded) continue;
    ended_silent++;
    const uint64_t wait = a.loaded - a.queued;
    if (wait <= 2000) {
      fresh++;
      if (!keepsItsWholeAge(a.queued, a.ended)) {
        short_fresh++;
        std::printf("  --  seq %u loaded fresh, abandoned only %.1f ms "
                    "after it was queued\n", kv.first, age / 1000.0);
      }
    } else if (wait >= 20000) {
      late++;
      if (wait > worst_late_wait) worst_late_wait = wait;
    }
  }
  std::printf("  --  silent phase: %d frames loaded and abandoned, %d "
              "loaded fresh, %d after waiting >= 20 ms in the queue (longest "
              "%.1f ms); oldest outcome %.1f ms after queueing\n",
              ended_silent, fresh, late, worst_late_wait / 1000.0,
              worst / 1000.0);
  std::printf("  --  after the return: %d delivered, %d of them older than "
              "100 ms since queued\n", delivered_after, delivered_old);

  // The populations first: a bound over an empty set proves nothing.
  check(fresh >= 1, "population: at least one frame loaded into an idle "
        "buffer at once (fresh)");
  check(late >= 1, "population: at least one frame loaded after waiting "
        ">= 20 ms behind its own identifier (the 88566aee run 7 shape)");
  check(delivered_after >= 10, "population: frames delivered once the "
        "charger acknowledges again");
  check(over == 0,
        "2.2: every frame's outcome (abandoned or delivered) comes by queue "
        "time + 100 ms, including one loaded late -- not load time + 100 ms");
  check(short_fresh == 0,
        "2.2: a frame loaded fresh still gets its whole 100 ms");
  check(delivered_old == 0,
        "2.2: the returning charger receives nothing older than 100 ms "
        "since queued");
  // can-fails on the same predicates, with run 7's numbers: per stage, the
  // held frame was queued at 0, loaded at 88 ms and delivered at 188 ms.
  check(!endsWithinAgeOut(0, 188300),
        "can-fail: the per-stage reading (188 ms since queued, each stage "
        "under 100) is refused");
  check(!keepsItsWholeAge(0, 12000),
        "can-fail: a fresh frame abandoned 12 ms after queueing is refused");
  check(endsWithinAgeOut(0, 100400) && keepsItsWholeAge(0, 99000),
        "...and a frame abandoned at 99-100.4 ms since queued is accepted");
  assertPathsExercised();
}

// The receive overflow silicon showed (step 4 item 8, C12 on the X2's
// MCP2515, 2026-10-15; reviewer, the same day): with both buffers full and
// BUKT set, a third frame sets RX0OVR and is KEPT, written into the first
// buffer freed. The corrected fake models it, and no other L2 case reaches
// the path. Three frames of ONE identifier, the third arriving while both
// buffers are full:
//   JUDGED (spec 2): each reaches the vehicle side once and in order, the
//   held one included.
//   REPORTED, NOT JUDGED (spec 8.2; the reviewer reads it): 0x7F6's RX
//   overflow count and 0x7F4's bridge_ok across overflows in which nothing
//   was lost.
// The order/once judgement is a function, shown to refuse a held frame
// delivered out of order and one delivered twice.
std::string heldOrder(const std::vector<uint8_t>& tags) {
  std::string o;
  for (size_t i = 0; i < tags.size(); i++) {
    if (!o.empty()) o += ",";
    o += (tags[i] >= 0xA0 && tags[i] <= 0xC0) ? "ABC"[(tags[i] >> 4) - 0xA]
                                              : '?';
  }
  return o;
}

void caseRxOverflowHeld() {
  // The judgement's own can-fails, on synthetic deliveries.
  check(heldOrder({0xA0, 0xB0, 0xC0}) == "A,B,C",
        "the judgement reads A,B,C as A,B,C");
  check(heldOrder({0xA0, 0xC0, 0xB0}) != "A,B,C",
        "can-fail: the held frame delivered out of order (A,C,B) is refused");
  check(heldOrder({0xA0, 0xB0, 0xC0, 0xC0}) != "A,B,C",
        "can-fail: the held frame delivered twice (A,B,C,C) is refused");

  boot();
  feed(12);
  const twaifake::Frame* c6a = lastFrom(DIAG_COUNTERS);
  const int ovf_before = c6a ? (int)c6a->data[6] : -1;
  const size_t mark0 = vehSent().size();
  const uint8_t tag[3] = {0xA0, 0xB0, 0xC0};
  const uint32_t id = 0x18FF60C0;
  int n_ok = 0;
  for (int rep = 0; rep < 3; rep++) {
    char msg[220];
    runBridge(5);
    const bool empty = !g_chip->rxFull(0) && !g_chip->rxFull(1);
    const uint32_t mab0 = g_chip->mabTransfers();
    const uint32_t ovf0 = g_chip->rxOverflowCount();
    const size_t mark = vehSent().size();
    mcpfake::CanFrame f[3];
    for (int k = 0; k < 3; k++) {
      std::memset(&f[k], 0, sizeof(f[k]));
      f[k].id = id;
      f[k].ext = true;
      f[k].len = 8;
      f[k].data[0] = tag[k];
      f[k].data[1] = (uint8_t)(0x50 + rep);
    }
    g_chip->deliverFrame(f[0]);               // A -> RXB0
    g_chip->deliverFrame(f[1]);               // B -> RXB1 (rollover)
    const bool both = g_chip->rxFull(0) && g_chip->rxFull(1);
    g_chip->deliverFrame(f[2]);               // C: both full -> held
    const bool held = g_chip->rxOverflowCount() == ovf0 + 1 &&
                      g_chip->mabTransfers() == mab0;
    runBridge(20);
    const bool moved = g_chip->mabTransfers() == mab0 + 1;
    std::vector<uint8_t> got;
    const std::vector<twaifake::Frame>& s = vehSent();
    for (size_t i = mark; i < s.size(); i++)
      if (s[i].id == id && s[i].ext && s[i].len >= 2 &&
          s[i].data[1] == (uint8_t)(0x50 + rep))
        got.push_back(s[i].data[0]);
    const std::string order = heldOrder(got);
    std::printf("  --  rep %d: vehicle side %s\n", rep,
                order.empty() ? "(none)" : order.c_str());
    std::snprintf(msg, sizeof(msg),
                  "rep %d: setup held (buffers empty; A and B filled both; C "
                  "arrived with both full, was held, and was later stored)",
                  rep);
    check(empty && both && held && moved, msg);
    std::snprintf(msg, sizeof(msg),
                  "rep %d: A, B and the held C each reach the vehicle side "
                  "once, in order (spec 2; observed %s)",
                  rep, order.empty() ? "none" : order.c_str());
    check(order == "A,B,C", msg);
    if (order == "A,B,C") n_ok++;
  }
  // 8.2, reported: two status periods so a 0x7F6 and 0x7F4s go out.
  feed(25);
  const twaifake::Frame* c6b = lastFrom(DIAG_COUNTERS);
  const int ovf_after = c6b ? (int)c6b->data[6] : -1;
  bool cleared = false;
  const std::vector<twaifake::Frame>& s = vehSent();
  for (size_t i = mark0; i < s.size(); i++)
    if (s[i].id == DIAG_STATUS && !(s[i].data[4] & FLAG_BRIDGE_OK))
      cleared = true;
  std::printf("  --  REPORTED (spec 8.2, not judged): 3 overflows in which "
              "the held frame was delivered (%d of 3 reps in order, nothing "
              "lost): 0x7F6 rx_ovf %d -> %d; bridge_ok cleared on some 0x7F4 "
              "after them: %s; the fake counted %u flag events and %u held "
              "frames stored\n",
              n_ok, ovf_before, ovf_after, cleared ? "YES" : "no",
              g_chip->rxOverflowCount(), g_chip->mabTransfers());
  assertPathsExercised();
}

// --- spec 2, "The charger's frames count only from the charger port" (user,
// 2026-11-12; tracker G; tester, 2026-11-13), through main.cpp: the
// charger's frames (SA 0xC0) arm (3), set or clear the silent flag (2.2),
// switch the vehicle port's mode (2.3) and refresh the charger staleness
// (6) only as received on the charger port; on the vehicle port they are
// forwarded like any other frame and change no state. The reference core's
// side is test_trips.py's test_sa_c0_counts_only_from_the_charger_port;
// this case is the firmware port's, dispatch and all. Judged from the
// driver's mode, the wire on each side and the status frames (diag DBC).
//
// Payloads, from the DBCs (Bel BelInverter-v2, EPRI powertrain, VCU page
// 00), each as test_trips.Bench encodes it:
//   status 0x18FFD4C0 mux 0, state 12 (B5), vehicle and EVSE connected;
//   status 0x18FFD4C0 mux 3, inverterFault (B2 bit 0);
//   chargeInfo 0x18FFD9C0, maxAvailableChargingCurrent 16 A, vehicleState 3;
//   pilot 0x18FFD8C0, BELINV_chargePilotOnlineTime in B5-B7 (minutes);
//   page 00 0x18EFC000, flow bit 1, CHARGER;
//   0x410/0x420/0x430/0x440 healthy, contactors closed (0x440 mainc 12);
//   0x649 vcm_evap_active 1.
const uint32_t SA_C0_STATUS = 0x18FFD4C0;
const uint32_t SA_C0_INFO = 0x18FFD9C0;
const uint32_t SA_C0_PILOT = 0x18FFD8C0;
const uint8_t SA_C0_ST12[8] = {0x00, 0x18, 0, 0, 0, 0x0C, 0, 0};
const uint8_t SA_C0_FAULT[8] = {0x03, 0, 0x01, 0, 0, 0, 0, 0};
const uint8_t SA_C0_INFO16[8] = {0x40, 0x01, 0x03, 0, 0, 0, 0, 0};
const uint8_t VCU_CHARGER_FLOW[8] = {0x00, 0x01, 0x01, 0, 0, 0, 0, 0};
const uint8_t BMS_430[8] = {0x0d, 0x0c, 0x0d, 0x02, 0x82, 0x7e, 0, 0};
const uint8_t BMS_420[8] = {0x99, 0x04, 0xb0, 0, 0, 0, 0, 0};
const uint8_t BMS_440[8] = {0x30, 0, 0, 0, 0, 0x07, 0xd0, 0};
const uint8_t BMS_410[8] = {0x08, 0, 0, 0xa0, 0x9e, 0x98, 0, 0};
const uint8_t EVAP_ON[8] = {0x11, 0x22, 0x30, 0x44, 0x80, 0x66, 0x77, 0x88};
// An SA 0xC0 frame the core does not parse (CHG_FRAME_ID, PGN 0xFF50): it
// keeps the vehicle port in normal mode (2.3) so the status frames can be
// read, without being a charger status, chargeInfo or pilot frame.
const uint8_t ST_STATE_PASSTHROUGH = 0, ST_STATE_MONITOR = 1,
              ST_STATE_SAFE = 5;                       // diag DBC intp_state
const uint8_t TRIP_CHG_STALE = 11;                     // intp_trip_reason
const uint8_t FLAG_CHG_SEEN_CHARGING = 0x02, FLAG_EVSE_CAP_KNOWN = 0x08,
              FLAG_VCU_FLOW = 0x10;                    // 0x7F4 B4
const uint8_t OBS_CHG_SILENT = 0x40;                   // 0x7F5 B7 bit 6

void saC0Veh(uint32_t id, const uint8_t* d) { fake().deliver(id, true, d, 8); }
void saC0Chg(uint32_t id, const uint8_t* d) {
  mcpfake::CanFrame f;
  std::memset(&f, 0, sizeof(f));
  f.id = id;
  f.ext = true;
  f.len = 8;
  std::memcpy(f.data, d, 8);
  g_chip->deliverFrame(f);
}
void saC0Pilot(bool charger_port, uint8_t minutes) {
  uint8_t d[8] = {0, 0, 0, 0, 0, minutes, 0, 0};
  if (charger_port) saC0Chg(SA_C0_PILOT, d); else saC0Veh(SA_C0_PILOT, d);
}
// The rest of a charge from the vehicle side: the BMS (contactors closed)
// and the evap flag. Standard ids.
void saC0Bms() {
  fake().deliver(0x430, false, BMS_430, 8);
  fake().deliver(0x420, false, BMS_420, 8);
  fake().deliver(0x440, false, BMS_440, 8);
  fake().deliver(0x410, false, BMS_410, 8);
  fake().deliver(0x649, false, EVAP_ON, 8);
}
// The charger's three frames on the VEHICLE port, as a pre-interposer
// capture replayed there carries them.
void saC0OnVehicle(uint8_t pilot_min) {
  saC0Pilot(false, pilot_min);
  saC0Veh(SA_C0_STATUS, SA_C0_ST12);
  saC0Veh(SA_C0_INFO, SA_C0_INFO16);
}

// 0x7F4 frames since `from` whose state byte is not `want`; their states.
std::string saC0OtherStates(size_t from, uint8_t want) {
  std::string out;
  const std::vector<twaifake::Frame>& s = vehSent();
  for (size_t i = from; i < s.size(); i++)
    if (s[i].id == DIAG_STATUS && s[i].data[2] != want) {
      char b[8];
      std::snprintf(b, sizeof(b), "%s%u", out.empty() ? "" : ",",
                    s[i].data[2]);
      out += b;
    }
  return out;
}

void caseSaC0VehiclePort() {
  boot();
  // Phase A1, 3 s: the VCU commands CHARGER with the flow bit set, the BMS
  // reports the contactors closed, the evap flag is up, and the charger's
  // frames arrive on the vehicle port only. Nothing on the charger port.
  const size_t w0 = g_chip->wire().size();
  const uint32_t refused0 = vehTxRefused();
  const uint32_t lo_tx0 = loTxAttempts();
  saC0Veh(0x18EFC000, VCU_CHARGER_FLOW);
  runBridge(10);
  const size_t v0 = vehSent().size();
  for (int i = 0; i < 30; i++) {
    saC0OnVehicle(5);
    saC0Bms();
    runBridge(100);
  }
  const uint32_t refused1 = vehTxRefused();
  std::printf("  --  A1 (charger frames on the vehicle port only, 3 s): mode "
              "%d, vehicle side +%u, listen-only tx attempts +%u, tx_refused "
              "%u -> %u; toward the charger: status %u, chargeInfo %u, pilot "
              "%u\n", vehModeShown(), vehSince(v0),
              loTxAttempts() - lo_tx0, refused0, refused1,
              chargerWireCount(SA_C0_STATUS, w0),
              chargerWireCount(SA_C0_INFO, w0),
              chargerWireCount(SA_C0_PILOT, w0));
  check(vehListenOnly() && vehSince(v0) == 0 && loTxAttempts() == lo_tx0 &&
            refused0 != UINT32_MAX && refused1 == refused0,
        "SA 0xC0 [mode]: the charger's frames on the vehicle port leave it "
        "listen-only (2.3 switches only on the charger port), nothing on the "
        "vehicle side, no transmit attempted");
  check(chargerWireCount(SA_C0_STATUS, w0) == 30 &&
            chargerWireCount(SA_C0_INFO, w0) == 30 &&
            chargerWireCount(SA_C0_PILOT, w0) == 30,
        "SA 0xC0 [forward]: each of the 30 status, chargeInfo and pilot "
        "frames from the vehicle port reached the charger segment once");

  // Phase A2, 3 s: the same, plus an SA 0xC0 frame on the charger port that
  // is none of the charger's parsed frames, so the port goes normal and the
  // status frames can be read. The core must still be PASSTHROUGH, with no
  // charger state, cap or status heard.
  const size_t v1 = vehSent().size();
  for (int i = 0; i < 30; i++) {
    chargerFrame(CHG_FRAME_ID, true, false, 0x21);
    saC0OnVehicle(5);
    saC0Bms();
    runBridge(100);
  }
  const twaifake::Frame* st = lastFrom(DIAG_STATUS);
  const twaifake::Frame* ob = lastFrom(DIAG_OBSERVED);
  const bool got_a2 = st && ob && countFrom(DIAG_STATUS, v1) > 0 &&
                      countFrom(DIAG_OBSERVED, v1) > 0;
  check(vehNormal() && got_a2,
        "premise: with the unparsed SA 0xC0 frame on the charger port the "
        "port is normal and status frames go out");
  if (!got_a2) return;
  std::printf("  --  A2: 0x7F4 state %u trip %u flags 0x%02X; 0x7F5 "
              "chg_state %u evse_cap raw %u B7 0x%02X; other 0x7F4 states "
              "since A2 began: '%s'\n", st->data[2], st->data[3],
              st->data[4], ob->data[5], ob->data[6], ob->data[7],
              saC0OtherStates(v1, ST_STATE_PASSTHROUGH).c_str());
  check((st->data[4] & FLAG_VCU_FLOW) != 0,
        "premise: 0x7F4 vcu_flow 1 -- the VCU's flow bit was seen");
  check(saC0OtherStates(v1, ST_STATE_PASSTHROUGH).empty() &&
            (st->data[4] & FLAG_CHG_SEEN_CHARGING) == 0 && ob->data[5] != 12,
        "SA 0xC0 [arm]: PASSTHROUGH throughout, chg_seen_charging 0, "
        "chg_state not 12 -- the vehicle port's state 12 was not read");
  check((ob->data[7] & OBS_CHG_SILENT) != 0,
        "SA 0xC0 [silent]: 0x7F5 chg_silent_expected 1 -- the charger's status "
        "on the vehicle port does not count as heard");
  check(ob->data[6] == 255 && (st->data[4] & FLAG_EVSE_CAP_KNOWN) == 0,
        "SA 0xC0 [cap]: EVSE cap unknown (raw 255, evse_cap_known 0) -- the "
        "vehicle port's chargeInfo was not read");

  // Phase B, 2 s: the charger's frames on the charger port too, its pilot
  // timer at 1 (joins, spec 3 A3); the vehicle port's copies at 5. Arms,
  // and stays armed: a vehicle-port timer read would step back from 5 to 1
  // at every charger-port reading, a session boundary (6.1).
  const size_t v2 = vehSent().size();
  for (int i = 0; i < 20; i++) {
    saC0Pilot(true, 1);
    saC0Chg(SA_C0_STATUS, SA_C0_ST12);
    saC0Chg(SA_C0_INFO, SA_C0_INFO16);
    saC0OnVehicle(5);
    saC0Bms();
    runBridge(100);
  }
  st = lastFrom(DIAG_STATUS);
  ob = lastFrom(DIAG_OBSERVED);
  size_t first_mon = vehSent().size();
  for (size_t i = v2; i < vehSent().size(); i++)
    if (vehSent()[i].id == DIAG_STATUS &&
        vehSent()[i].data[2] == ST_STATE_MONITOR) {
      first_mon = i;
      break;
    }
  const std::string drop = saC0OtherStates(first_mon, ST_STATE_MONITOR);
  std::printf("  --  B: last 0x7F4 state %u flags 0x%02X; 0x7F5 chg_state %u "
              "B7 0x%02X; 0x7F4 states other than MONITOR after the first "
              "MONITOR: '%s'\n", st->data[2], st->data[4], ob->data[5],
              ob->data[7], drop.c_str());
  const bool armed = st->data[2] == ST_STATE_MONITOR;
  check(armed && first_mon < vehSent().size() && drop.empty(),
        "SA 0xC0 [pilot]: armed on the charger port's frames and MONITOR "
        "throughout after, with the vehicle port's pilot timer at 5 against "
        "the charger port's 1");
  if (!armed) return;
  check((ob->data[7] & OBS_CHG_SILENT) == 0 &&
            (st->data[4] & FLAG_EVSE_CAP_KNOWN) != 0 && ob->data[5] == 12,
        "premise: with the charger on the charger port, silent 0, EVSE cap "
        "known and chg_state 12 -- so A2's checks could fail");

  // Phase C, 1 s in MONITOR: a charger fault frame (mux 3, inverterFault)
  // on the vehicle port; the charger port healthy.
  const size_t v3 = vehSent().size();
  const size_t w3 = g_chip->wire().size();
  uint64_t t_last = 0;   // when the last charger-port status was delivered
  for (int i = 0; i < 10; i++) {
    t_last = g_chip->micros();
    saC0Chg(SA_C0_STATUS, SA_C0_ST12);
    saC0Chg(SA_C0_INFO, SA_C0_INFO16);
    saC0Veh(SA_C0_STATUS, SA_C0_FAULT);
    saC0Bms();
    runBridge(100);
  }
  st = lastFrom(DIAG_STATUS);
  std::printf("  --  C: last 0x7F4 state %u trip %u; other states '%s'; "
              "status frames toward the charger %u\n", st->data[2],
              st->data[3], saC0OtherStates(v3, ST_STATE_MONITOR).c_str(),
              chargerWireCount(SA_C0_STATUS, w3));
  check(st->data[2] == ST_STATE_MONITOR && st->data[3] == 0 &&
            saC0OtherStates(v3, ST_STATE_MONITOR).empty(),
        "SA 0xC0 [fault]: a charger fault frame on the vehicle port does not "
        "trip MONITOR");
  check(chargerWireCount(SA_C0_STATUS, w3) == 10,
        "SA 0xC0 [forward]: the 10 vehicle-port fault frames reached the "
        "charger segment");
  if (st->data[2] != ST_STATE_MONITOR) return;

  // Phase D1, 2 s: the charger port carries only the unparsed SA 0xC0
  // frame (port normal, status frames readable); the vehicle port carries
  // the charger's state-12 status and chargeInfo every 50 ms, the BMS
  // fresh. The charger staleness trips (spec 6: 500 ms), timed from the
  // last charger-port status (phase C's last step) to the 50 ms step whose
  // run put out the SAFE status frame.
  uint64_t t_safe = 0;
  uint8_t trip = 0;
  size_t v_600 = 0;
  for (int i = 0; i < 40; i++) {
    if (i % 2 == 0) chargerFrame(CHG_FRAME_ID, true, false, 0x31);
    saC0Veh(SA_C0_STATUS, SA_C0_ST12);
    saC0Veh(SA_C0_INFO, SA_C0_INFO16);
    if (i % 2 == 0) saC0Bms();
    const size_t before = vehSent().size();
    runBridge(50);
    for (size_t k = before; k < vehSent().size() && !t_safe; k++)
      if (vehSent()[k].id == DIAG_STATUS &&
          vehSent()[k].data[2] == ST_STATE_SAFE) {
        t_safe = g_chip->micros();
        trip = vehSent()[k].data[3];
      }
    if (!v_600 && g_chip->micros() >= t_last + 600000) v_600 = vehSent().size();
  }
  uint32_t silent_n = 0, silent_set = 0;
  for (size_t k = v_600; v_600 && k < vehSent().size(); k++)
    if (vehSent()[k].id == DIAG_OBSERVED) {
      silent_n++;
      if (vehSent()[k].data[7] & OBS_CHG_SILENT) silent_set++;
    }
  const long dt_ms = t_safe ? (long)((t_safe - t_last) / 1000) : -1;
  std::printf("  --  D1 (charger port: only the unparsed frame; vehicle "
              "port: status 12 every 50 ms): SAFE seen %ld ms after the last "
              "charger-port status (by 50 ms steps), trip %u; 0x7F5 after "
              "600 ms: %u, silent in %u\n", dt_ms, trip, silent_n,
              silent_set);
  check(t_safe && trip == TRIP_CHG_STALE && dt_ms >= 500 && dt_ms <= 1000,
        "SA 0xC0 [stale]: SAFE, charger frames stale, 500 ms to 1 s after "
        "the last charger-port status, the vehicle port's copies not "
        "refreshing it");
  check(silent_n > 0 && silent_set == silent_n,
        "SA 0xC0 [silent]: every 0x7F5 from 600 ms on reads "
        "chg_silent_expected 1");

  // Phase D2, 2.5 s: nothing on the charger port at all; the vehicle port
  // keeps carrying the charger's frames. Back to listen-only 2 s after the
  // last charger-port frame (2.3), whatever the vehicle port carries.
  for (int i = 0; i < 25; i++) {
    saC0OnVehicle(1);
    saC0Bms();
    runBridge(100);
  }
  std::printf("  --  D2: mode %d 2.5 s after the last charger-port frame\n",
              vehModeShown());
  check(vehListenOnly(),
        "SA 0xC0 [mode]: listen-only 2 s after the last charger-port frame, "
        "with the charger's frames still arriving on the vehicle port");
  assertPathsExercised();
}

// ---- spec 2: the charger port keeps the order of every frame ---------------
//
// Spec 2 (changed 2026-12-05, user): "The charger port keeps the order of
// every frame ... mcp2515_port M7 gives it." M7's load rule: every TXP
// equal; a buffer is requested only while every lower-numbered buffer is
// free, the highest such buffer first; a buffer being abandoned is not free
// until its outcome is read. With equal TXP the chip sends the
// highest-numbered waiting buffer first (DS20001801J p15 s3.2), so frames
// leave in load order. Through the whole bridge: vehicle frames, forwarded
// by main.cpp through can_port to mcp2515_port, judged on the charger wire
// (every frame, across identifiers, in the order the vehicle sent it) and
// on the MCP2515 fake's own count of a request above a buffer that is not
// free (mcp_fake_requests_above_pending(), errata DS80000179H item 1;
// sampled at each request). The order rests on the datasheet's tie-break,
// so it is judged under that one (highest buffer number); under the fake's
// three other tie-breaks the cases judge the request rule and delivery,
// which do not rest on it. The rule's third part (an abandoned buffer) is
// mcp2515_port M7's abandoned_not_free case (shared/mcp2515_port
// VERIFICATION.md); the host level has one transmit engine and cannot show
// it either.
//
// Until mcp2515_port 2026.12.07.3 (tester, 2026-12-02 to 2026-12-07) these
// cases judged the same-identifier hold: the chip never held two frames of
// one identifier at once, and the port's hold_frames above 0 as the
// premise. M7 deleted the hold and its counters (user, 2026-12-05; the
// charge-interposer reviewer's M7 item 2, 2026-12-07: "0 frames out of load
// order"). The case names are kept.
// Can-fail: ../../harness_checks/load_order_mutations.sh, the load rule
// broken in a copy of the pinned shared/mcp2515_port.

const uint32_t SAMEID_A = 0x18FF5EE5;   // PGNs the core does not parse
const uint32_t SAMEID_B = 0x18FF5FE5;

void sameIdVehicleFrame(uint32_t id, uint8_t seq) {
  uint8_t d[8] = {0, 0, 0, 0, 0, 0, 0, 0};
  d[0] = seq;
  fake().deliver(id, true, d, 8);
}

// The delivered frames of `id` on the charger wire from event `from`: how
// many, and whether their payload sequence reads 0, 1, 2, ... in order.
void sameIdOnWire(uint32_t id, size_t from, uint32_t* n, bool* in_order) {
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  uint8_t expect = 0;
  *n = 0;
  *in_order = true;
  for (size_t k = from; k < w.size(); k++) {
    if (!w[k].delivered || w[k].frame.id != id) continue;
    (*n)++;
    if (w[k].frame.data[0] != expect) *in_order = false;
    expect++;
  }
}

// Delivered frames from event `from` by the buffer they were sent from.
void sentFromBuffers(size_t from, uint32_t by_buffer[3]) {
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  by_buffer[0] = by_buffer[1] = by_buffer[2] = 0;
  for (size_t k = from; k < w.size(); k++)
    if (w[k].delivered && w[k].buffer < 3) by_buffer[w[k].buffer]++;
}

// One identifier, enough frames to want every buffer: 60 arrive on the
// vehicle side at once (the vehicle receive queue is 64), and the bridge
// forwards them into the charger ring (64) faster than one 500 kbit/s
// wire carries them, so a backlog wants all three buffers. The premise is
// shown, not assumed: under M7's rule TXB0 is requested only while TXB1
// and TXB2 are busy, so a frame sent from TXB0 means three frames waited
// in the chip at once.
void sameIdBurst(mcp_fake_tiebreak_t tb, const char* tb_name) {
  boot();
  feed(12);
  g_chip->setTiebreak(tb);
  const bool datasheet = tb == MCP_FAKE_TIE_HIGHEST;
  const size_t w0 = g_chip->wire().size();
  const uint32_t co0 = g_chip->sameIdCoresident();
  const uint32_t ab0 = g_chip->requestsAbovePending();
  const uint32_t req0 = g_chip->txRequests();
  const uint32_t N = 60;
  for (uint32_t i = 0; i < N; i++) sameIdVehicleFrame(SAMEID_A, (uint8_t)i);
  runBridge(200);
  uint32_t n = 0;
  bool in_order = false;
  sameIdOnWire(SAMEID_A, w0, &n, &in_order);
  uint32_t bufs[3];
  sentFromBuffers(w0, bufs);
  const uint32_t co = g_chip->sameIdCoresident() - co0;
  const uint32_t above = g_chip->requestsAbovePending() - ab0;
  std::printf("  --  tie-break %s: %u of %u frames of 0x%X on the charger "
              "wire, in order %d; requests above a buffer not free %u; "
              "sent from TXB0/1/2 %u/%u/%u; same-id co-resident requests %u "
              "(recorded); transmit requests %u; wire log dropped %u\n",
              tb_name, n, N, SAMEID_A, in_order, above, bufs[0], bufs[1],
              bufs[2], co, g_chip->txRequests() - req0,
              g_chip->wireDropped());
  check(g_chip->wireDropped() == 0,
        "setup: the charger wire log is whole (nothing past the fake's log)");
  check(bufs[0] > 0,
        "setup: the backlog of one identifier had all three transmit "
        "buffers in use at once (frames sent from TXB0)");
  check(n == N,
        "spec 2: every frame of the burst reaches the charger wire");
  check(above == 0,
        "mcp2515_port M7: no transmit request above a buffer that is not "
        "free (errata DS80000179H item 1)");
  if (datasheet) {
    check(n == N && in_order,
          "spec 2 (M7): the frames reach the charger wire in the order they "
          "arrived, read from the payload, under the datasheet's tie-break "
          "(highest buffer number, p15 s3.2)");
  } else {
    std::printf("  --  order under tie-break %s recorded, not judged: M7's "
                "order rests on the datasheet's tie-break\n", tb_name);
  }
  assertPathsExercised();
}
void caseSameIdHighest() { sameIdBurst(MCP_FAKE_TIE_HIGHEST, "highest"); }
void caseSameIdLowest() { sameIdBurst(MCP_FAKE_TIE_LOWEST, "lowest"); }
void caseSameIdOldest() { sameIdBurst(MCP_FAKE_TIE_OLDEST, "oldest"); }
void caseSameIdNewest() { sameIdBurst(MCP_FAKE_TIE_NEWEST, "newest"); }

// TWO IDENTIFIERS INTERLEAVED, under the datasheet's tie-break. Spec 2
// (M7): every frame in order, so the charger wire reads A0 B0 A1 B1 ...,
// exactly the vehicle's order. Until M7 this case judged each identifier
// on its own and that the hold did not starve the other identifier. 30 of
// each, interleaved, so 60 fit the vehicle receive queue and the charger
// ring.
void caseSameIdInterleaved() {
  boot();
  feed(12);
  const size_t w0 = g_chip->wire().size();
  const uint32_t ab0 = g_chip->requestsAbovePending();
  const uint32_t N = 30;
  for (uint32_t i = 0; i < N; i++) {
    sameIdVehicleFrame(SAMEID_A, (uint8_t)i);
    sameIdVehicleFrame(SAMEID_B, (uint8_t)i);
  }
  runBridge(200);
  uint32_t na = 0, nb = 0;
  bool oa = false, ob = false;
  sameIdOnWire(SAMEID_A, w0, &na, &oa);
  sameIdOnWire(SAMEID_B, w0, &nb, &ob);
  // the merged sequence: the k-th frame of A or B must be A then B in turn,
  // with payload k / 2
  const std::vector<mcpfake::WireEvent>& w = g_chip->wire();
  uint32_t k = 0, wrong = 0;
  for (size_t e = w0; e < w.size(); e++) {
    if (!w[e].delivered) continue;
    const uint32_t id = w[e].frame.id;
    if (id != SAMEID_A && id != SAMEID_B) continue;
    if (id != (k % 2 == 0 ? SAMEID_A : SAMEID_B) ||
        w[e].frame.data[0] != (uint8_t)(k / 2))
      wrong++;
    k++;
  }
  uint32_t bufs[3];
  sentFromBuffers(w0, bufs);
  const uint32_t above = g_chip->requestsAbovePending() - ab0;
  std::printf("  --  interleaved: %u of 0x%X (in order %d) and %u of 0x%X "
              "(in order %d) on the charger wire; %u of %u out of the "
              "vehicle's order; requests above a buffer not free %u; sent "
              "from TXB0/1/2 %u/%u/%u\n", na, SAMEID_A, oa, nb, SAMEID_B, ob,
              wrong, k, above, bufs[0], bufs[1], bufs[2]);
  check(bufs[0] > 0,
        "setup: all three transmit buffers in use at once (frames sent "
        "from TXB0)");
  check(na == N && nb == N, "spec 2: both identifiers get through");
  check(above == 0,
        "mcp2515_port M7: no transmit request above a buffer that is not "
        "free (errata DS80000179H item 1)");
  check(k == 2 * N && wrong == 0,
        "spec 2 (M7): the charger wire carries the two identifiers in the "
        "vehicle's order, A0 B0 A1 B1 ..., 0 out of order");
  assertPathsExercised();
}

struct Case {
  const char* name;
  void (*fn)();
};

const Case kCases[] = {
    {"boot", caseBoot},
    {"cadence", caseCadence},
    {"fields", caseFields},
    {"bridge-ok", caseBridgeOk},
    {"fake-by-id-knobs", caseFakeByIdKnobs},
    {"bridge-ok-veh-refused", caseBridgeOkVehRefused},
    {"bridge-ok-veh-failed", caseBridgeOkVehFailed},
    {"bridge-ok-diag-refused", caseBridgeOkDiagRefused},
    {"bridge-ok-diag-failed", caseBridgeOkDiagFailed},
    {"bridge-ok-rx-missed", caseBridgeOkRxMissed},
    {"bridge-ok-rx-overrun", caseBridgeOkRxOverrun},
    {"bridge-ok-switch-discard", caseBridgeOkSwitchDiscard},
    {"bridge-ok-switch-discard-diag-only", caseBridgeOkSwitchDiscardDiagOnly},
    {"switch-record-can-fail", caseSwitchRecordCanFail},
    {"switch-fallback-can-fail", caseSwitchFallbackCanFail},
    {"fallback-rx-overflow", caseFallbackRxOverflow},
    {"tx-fail", caseTxFail},
    {"failed-start", caseFailedStart},
    {"replay", caseReplay},
    {"rx-rollover-order", caseRxRolloverOrder},
    {"rx-rollover-refill", caseRxRolloverRefill},
    {"rx-rollover-midread", caseRxRolloverMidread},
    {"rtr-not-forwarded", caseRtrNotForwarded},
    {"busoff-charger", caseBusOffCharger},
    {"busoff-vehicle", caseBusOffVehicle},
    {"switch-wait-busoff", caseSwitchWaitBusOff},
    {"failed-start-vehicle", caseFailedStartVehicle},
    {"listen-only-boot", caseListenOnlyBoot},
    {"listen-only-boot-noack", caseListenOnlyBootNoAck},
    {"failed-start-noack", caseFailedStartNoAck},
    {"round-busoff", caseRoundBusOff},
    {"round-busoff-inflight-failed", caseRoundBusOffInFlightFails},
    {"round-count-can-fail", caseRoundCountCanFail},
    {"listen-only-switch", caseListenOnlySwitch},
    {"listen-only-revert", caseListenOnlyRevert},
    {"diag-listen-only", caseDiagListenOnly},
    {"boundary-one-line", caseBoundaryOneLine},
    {"age-from-queue", caseAgeFromQueue},
    {"rx-overflow-held", caseRxOverflowHeld},
    {"sa-c0-vehicle-port", caseSaC0VehiclePort},
    {"sameid-highest", caseSameIdHighest},
    {"sameid-lowest", caseSameIdLowest},
    {"sameid-oldest", caseSameIdOldest},
    {"sameid-newest", caseSameIdNewest},
    {"sameid-interleaved", caseSameIdInterleaved},
};

}  // namespace

int main(int argc, char** argv) {
  // The MCP2515 fake at power-on, 500 kbit/s, SPI bytes timed at 10 MHz
  // (the port's clock, charger_port.h), as this folder's own model was
  // made until the adoption.
  hostclock::powerOn(500000, 10000000);
  static ChipView chip;
  g_chip = &chip;

  const int n = (int)(sizeof(kCases) / sizeof(kCases[0]));
  if (argc < 2) {
    // No argument: list the cases, so run.sh (or a person) can see what
    // there is without the list being duplicated in the shell script.
    for (int i = 0; i < n; i++) std::printf("%s\n", kCases[i].name);
    return 0;
  }

  const std::string want(argv[1]);
  for (int i = 0; i < n; i++) {
    if (want != kCases[i].name) continue;
    std::printf("--- l2: %s ---\n", kCases[i].name);
    kCases[i].fn();
    // Spec 8.2, schema 5: no diag value overflows its signal, in any case.
    std::printf("  --  diag reports %u, packer misfits %u\n",
                intpDiagReports(), intpDiagMisfits());
    check(intpDiagMisfits() == 0,
          "the diag packer's misfit count is 0 (spec 8.2, schema 5)");
    if (failures) {
      std::printf("\n%d failure(s) in %s\n", failures, kCases[i].name);
      return 1;
    }
    if (not_judged) {
      std::printf("\n%d check(s) not judged in %s\n", not_judged,
                  kCases[i].name);
      return 3;
    }
    std::printf("test_l2_bridge[%s]: all checks OK\n", kCases[i].name);
    return 0;
  }
  std::printf("unknown case %s\n", want.c_str());
  return 2;
}
