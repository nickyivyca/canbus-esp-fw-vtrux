// The board-side completion-order witness: mcp2515_port's own since the
// charger port's adoption (MCP2515_PORT_ORDER_WITNESS, mcp2515_port M14;
// the witness image sets it, with main.cpp's dump under
// INTP_ORDER_WITNESS). Until the adoption it was the interposer's own
// driver's (INTP_ORDER_WITNESS in port_mcp2515.cpp).
//
// WHY THE BOARD HAS TO HAVE A VIEW AT ALL. Spec 12 entry 2 reads the
// order frames arrive at the charger from a sequence number in the
// payload. That is the right end-to-end check, but it can only say what
// ARRIVED. A dongle that drops or reorders on capture is
// indistinguishable, from the charger side alone, from the driver doing
// it -- and this project has already spent a day on exactly that
// confusion, where four separate "firmware failures" turned out to be
// undrained receive buffers in the measuring equipment. The witness is
// the board's own record of the order it completed frames in, so the
// two can be compared and the question "who reordered it" has an
// answer.
//
// This file checks the witness itself. A witness that is wrong is worse
// than no witness, because it would be used to exonerate the firmware.
//
// SINCE THE ADOPTION (tester, 2026-12-02, the charge-interposer reviewer's
// order, choice (a)): the port is set up as the firmware sets it up
// (charger_port.h's chargerSetup()) and driven as the bridge drives it,
// through can_port by a PortView for its index, on the MCP2515 fake
// (shared/mcp2515_port/test). The port is set up once per process
// (mcp2515_port M2), so each case is a process of its own: run with no
// argument the binary lists its cases, and run.sh runs it once per case,
// as it runs test_l2_bridge. The checks are the ones the old driver's
// witness passed, read through the port's calls; witnessFull() is now
// mcp2515_port_witness_count() reaching MCP2515_PORT_WITNESS_N, as
// main.cpp's dump reads it.
#include <cstdio>
#include <cstring>
#include <string>

#include <vector>

#include "charger_port.h"   // the charger port: mcp2515_port behind can_port
#include "chip_view.h"      // the MCP2515 fake, shared/mcp2515_port/test (M14)
#include "host_clock.h"
#include "port_view.h"

using namespace interposer;
using mcpfake::ChipView;

static int failures = 0;

static void check(bool cond, const char* what) {
  std::printf(cond ? "  ok  %s\n" : "FAIL  %s\n", what);
  if (!cond) failures++;
}

namespace {

const uint32_t ONE_ID = 0x18EFC000;
const uint32_t WITNESS_N = MCP2515_PORT_WITNESS_N;

bool witnessFull() { return mcp2515_port_witness_count() >= WITNESS_N; }

struct Rig {
  ChipView chip;
  PortView view;

  Rig() : view(CHARGER_PORT, mcp2515_port_clock, chargerRead) {
    check(chargerSetup(MCP2515_PORT_MODE_NORMAL) && view.begin(500000),
          "setup: the charger port is set up, registered with can_port and "
          "up through its PortView");
    // AFTER the bring-up, so the witness counts from this case's first
    // load.
    mcp2515_port_witness_reset();
  }

  void send(uint32_t id, const uint8_t* d, uint8_t len) {
    view.send(id, true, d, len);
  }
  void service() { view.service(chip.millis()); }
};

void sendSeq(Rig& r, uint32_t id, uint8_t seq) {
  uint8_t d[8];
  std::memset(d, 0, sizeof(d));
  d[0] = seq;
  r.send(id, d, 8);
}

void caseOneId() {
  Rig r;
  const uint32_t N = 60;
  for (uint32_t i = 0; i < N; i++) sendSeq(r, ONE_ID, (uint8_t)i);
  for (uint32_t k = 0; k < 20000; k++) {
    r.service();
    r.chip.advance(20);
    if (r.chip.delivered() >= N) break;
  }
  r.service();

  std::printf("  --  loads %u, completions %u, stored %u, passes %u, "
              "multi-completion passes %u, full %s\n",
              mcp2515_port_witness_loads(), mcp2515_port_witness_completions(),
              mcp2515_port_witness_count(), mcp2515_port_witness_passes(),
              mcp2515_port_witness_multi_passes(),
              witnessFull() ? "YES (truncated)" : "no");

  check(mcp2515_port_witness_loads() == N,
        "the witness saw every load: one load sequence number per frame "
        "handed to the chip");
  check(mcp2515_port_witness_completions() == r.chip.delivered(),
        "and one completion per frame the chip actually delivered -- the "
        "witness total agrees with the wire, not with the driver");
  check(!witnessFull(),
        "nothing was lost to truncation in this run, so the order below "
        "is the whole order and not a prefix");

  // THE ORDER ITSELF, compared against the payload sequence the CHIP
  // recorded rather than against what this test queued. The test
  // expectation is what a broken witness would most plausibly have
  // been built to match, so it is the wrong thing to check against.
  const std::vector<mcpfake::WireEvent>& w = r.chip.wire();
  std::vector<uint8_t> wire_seq;
  for (size_t k = 0; k < w.size(); k++)
    if (w[k].delivered && w[k].frame.id == ONE_ID)
      wire_seq.push_back(w[k].frame.data[0]);

  const mcp2515_port_completion_t* c = mcp2515_port_witness();
  uint32_t compared = 0, agree = 0;
  for (uint32_t i = 0; i < mcp2515_port_witness_count() &&
                       i < (uint32_t)wire_seq.size(); i++) {
    if (c[i].outcome == 'F') continue;   // never reached the wire
    compared++;
    // load_seq counts loads from zero in order, and this burst sends
    // one frame per sequence number, so the two must line up.
    if (c[i].load_seq == (uint32_t)wire_seq[i]) agree++;
  }
  std::printf("  --  witness vs wire: %u compared, %u agree\n", compared,
              agree);
  // COUNTED, not flagged: `agree == compared` alone is true when
  // nothing was compared at all.
  check(compared == N && agree == compared,
        "the completion order the board recorded IS the order on the "
        "wire, load sequence number against payload sequence number");

  // Ambiguity is reported, never resolved. A pass that completes two
  // frames leaves them mutually unordered in the record, so the
  // comparison above is complete only if no pass did. (Until
  // mcp2515_port 2026.12.07.3 the hold was the reason none could; M7
  // deleted it, and the service passes here still complete one each.)
  check(mcp2515_port_witness_multi_passes() == 0,
        "no pass completed more than one frame of this identifier, so "
        "no two entries here are mutually unordered");

  bool ids_ok = true, ext_ok = true;
  for (uint32_t i = 0; i < mcp2515_port_witness_count(); i++) {
    if (c[i].id != ONE_ID) ids_ok = false;
    if (!c[i].ext) ext_ok = false;
  }
  check(mcp2515_port_witness_count() > 0 && ids_ok && ext_ok,
        "every entry carries the right (id, ext), kept by the witness at "
        "load time rather than read back from the port's buffers");
}

// --- IT MUST STOP, NOT WRAP --------------------------------------------
//
// A ring would silently discard the START of the run, which for an
// ordering question is the part that matters, and the result would
// read as a complete short witness rather than a truncated long one.
// Driven past WITNESS_N on purpose.
void caseStopsNotWraps() {
  Rig r;
  const uint32_t N = WITNESS_N + 50;
  for (uint32_t i = 0; i < N; i++) {
    sendSeq(r, ONE_ID, (uint8_t)i);
    // Serviced as we go. The ring is 64 deep and this is far more
    // than 64 frames; queueing them all first would overflow the RING
    // and measure that instead, which is how an earlier hold test
    // came to look like starvation.
    for (uint32_t k = 0; k < 40; k++) {
      r.service();
      r.chip.advance(20);
    }
  }
  for (uint32_t k = 0; k < 200000; k++) {
    r.service();
    r.chip.advance(20);
    if (r.chip.delivered() >= N) break;
  }
  r.service();

  std::printf("  --  overrun: WITNESS_N %u, loads %u, completions %u, "
              "stored %u, dropped %u\n",
              WITNESS_N, mcp2515_port_witness_loads(),
              mcp2515_port_witness_completions(), mcp2515_port_witness_count(),
              r.view.txDropped());

  check(mcp2515_port_witness_count() == WITNESS_N,
        "storage stops exactly at WITNESS_N");
  check(mcp2515_port_witness_completions() > WITNESS_N,
        "more completions happened than were stored -- the overrun is "
        "real, so this case is not vacuous");
  check(witnessFull(),
        "and the count says so, so a truncated witness can never be read "
        "as a complete one");

  // The KEPT entries must be the FIRST ones. A wrap would leave the
  // LAST WITNESS_N instead, and every count above is identical in
  // both cases -- this is the only check that separates them.
  const mcp2515_port_completion_t* c = mcp2515_port_witness();
  check(mcp2515_port_witness_count() > 0 && c[0].load_seq == 0,
        "and what it kept is the BEGINNING of the run: the first stored "
        "entry is load 0, which a ring would have overwritten");
}

// MIXED IDENTIFIERS UNDER LOAD. A single identifier is the configuration
// in which this witness cannot fail: the same-identifier hold stops a
// buffer being refilled while another carries that id, which happens to
// close the window a dropped completion lives in. Caught by the review
// session, not by this file. (The hold existed until mcp2515_port
// 2026.12.07.3, M7; the mixed cases stay, as they need no hold.)
//
// Returns true if the witness accounted for every delivered frame.
bool mixedLoad(Rig& r, uint32_t svc_us, uint32_t want, uint32_t nids) {
  const uint32_t BURST = 8;
  const uint64_t burst_period_us = 2000;    // 8 frames / 2 ms = 4000 fps
  uint64_t next_burst = r.chip.micros();
  uint64_t next_service = r.chip.micros();
  uint32_t offered = 0;
  uint8_t d[8];
  while (offered < want) {
    if (r.chip.micros() >= next_burst) {
      for (uint32_t k = 0; k < BURST && offered < want; k++) {
        const uint8_t len = (uint8_t)(1 + (offered % 8));   // DLC 1..8
        for (uint8_t i = 0; i < 8; i++) d[i] = (uint8_t)(offered + i);
        r.send(0x18EF0000 + (offered % nids), d, len);
        offered++;
      }
      next_burst += burst_period_us;
    }
    if (r.chip.micros() >= next_service) {
      r.service();
      next_service += svc_us;
    }
    r.chip.advance(20);
  }
  for (uint32_t k = 0; k < 2000000; k++) {
    r.service();
    r.chip.advance(20);
    if (r.chip.delivered() >= offered) break;
  }
  r.service();

  const uint32_t comp = mcp2515_port_witness_completions();
  const uint32_t deliv = r.chip.delivered();
  std::printf("  --  svc %3u us, %u ids: loads %u, witness completions %u, "
              "chip delivered %u, missing %d, multi %u\n",
              svc_us, nids, mcp2515_port_witness_loads(), comp, deliv,
              (int)deliv - (int)comp, mcp2515_port_witness_multi_passes());
  return comp == deliv;
}

// --- RECONCILIATION UNDER MIXED-IDENTIFIER LOAD --------------------------
//
// THE CHECK THE REST OF THIS FILE COULD NOT MAKE. A witness that silently
// drops completions is worse than no witness, because it would be used to
// exonerate the firmware -- and the single-identifier cases are where the
// hold prevented a buffer being refilled before its completion was resolved
// (until mcp2515_port 2026.12.07.3) and the gap could not appear. Mixed ids
// at a short service period open it.
// One period per case (a process each, as the port is set up once).
//
// `completions == delivered` is the reconciliation every bench witness
// dump must print, for exactly this reason.
void caseMixed(uint32_t svc_us, const char* what) {
  Rig r;
  std::printf("  --  mixed-identifier load, 20000 frames, DLC 1-8, bursts "
              "of 8 every 2 ms\n");
  check(mixedLoad(r, svc_us, 20000, 7), what);
}
void caseMixed20() {
  caseMixed(20, "at a 20 us service period the witness accounts for every "
                "frame the chip delivered");
}
void caseMixed60() {
  caseMixed(60, "at 60 us, the bridge's own modelled pass period -- the one "
                "the bench will actually run at -- the witness accounts for "
                "every frame the chip delivered");
}
void caseMixed200() {
  caseMixed(200, "at 200 us the witness accounts for every frame the chip "
                 "delivered");
}

// --- THE WHOLE-RUN ORDER COUNTERS ----------------------------------------
//
// The stored entries are the first WITNESS_N completions -- about 2% of a
// truck-rate replay. A clean stored window therefore says nothing about
// the rest of the run, and on 2026-10-05 a clean window WAS reported as a
// clean run. These counters see every completion and cost no storage;
// this checks they actually count.
void caseSingleIdCounters() {
  Rig r;
  const uint32_t N = 400;
  // One identifier: the completion order must equal the load order
  // exactly (until mcp2515_port 2026.12.07.3 because the hold serialised
  // it; from M7 because the load rule keeps every frame's order).
  //
  // OFFERED AS THE RUN PROGRESSES, not queued up front. The ring is 64
  // deep; queueing 400 at once overflows the RING and measures that
  // instead. (The spacing dates from the hold, which limited a single
  // identifier to roughly one frame per 300 us.)
  for (uint32_t i = 0; i < N; i++) {
    sendSeq(r, ONE_ID, (uint8_t)i);
    for (uint32_t k = 0; k < 16; k++) {      // ~320 us of service
      r.service();
      r.chip.advance(20);
    }
  }
  for (uint32_t k = 0; k < 200000; k++) {
    r.service();
    r.chip.advance(20);
    if (r.chip.delivered() >= N) break;
  }
  r.service();
  std::printf("  --  single id: completions %u, inversions %u, maxDisp %u, "
              "perId %u, idsTracked %u, overflow %u\n",
              mcp2515_port_witness_completions(),
              mcp2515_port_witness_inversions(),
              mcp2515_port_witness_max_displacement(),
              mcp2515_port_witness_id_inversions(),
              mcp2515_port_witness_ids_tracked(),
              mcp2515_port_witness_id_overflow());
  check(mcp2515_port_witness_completions() == N,
        "the counters saw every completion, including the ones past "
        "WITNESS_N that were never stored");
  check(mcp2515_port_witness_inversions() == 0 &&
            mcp2515_port_witness_id_inversions() == 0,
        "and a single identifier has no inversions at all");
  check(mcp2515_port_witness_ids_tracked() == 1 &&
            mcp2515_port_witness_id_overflow() == 0,
        "one identifier tracked, nothing overflowed the per-id table");
}

// MANY IDENTIFIERS, THREE AT ONCE IN THE CHIP. From mcp2515_port
// 2026.12.07.3 (SPEC M7's load rule, user 2026-12-05; interposer spec 2:
// "the charger port keeps the order of every frame") the port requests
// each buffer below every waiting one, and with the datasheet's tie-break
// (equal TXP, highest buffer number first, p15 s3.2; the fake's default)
// the chip sends in load order: the board's own record must show 0
// completions out of load order, every identifier counted (the
// charge-interposer reviewer's M7 item 2, 2026-12-07). The premise is the
// witness's own count of loads made while two other buffers were
// requested: three frames waited at once, where the order could break.
//
// THE COUNTER MUST STILL BE ABLE TO REPORT A NON-ZERO, or every zero is
// worthless. Until M7 the port transposed frames of different identifiers
// with the datasheet's tie-break, and this case required inversions above
// 0 there. Under M7 it does not, so the non-zero is shown with the fake's
// lowest-buffer-first tie-break, which sends against the load order the
// rule relies on (cross-id-counter-canfail).
void crossIdRun(mcp_fake_tiebreak_t tb, bool datasheet) {
  Rig r;
  mcp_fake_set_tiebreak(tb);
  const uint32_t N = 600, NIDS = 12;
  uint8_t d[8];
  // OFFERED IN BURSTS OF THREE DISTINCT IDENTIFIERS, which is what the
  // cross-id transposition needs: three frames resident in three buffers
  // at once, so the chip's tie-break can hand them to the wire in an
  // order that is not the load order.
  for (uint32_t i = 0; i < N; i += 3) {
    for (uint32_t b = 0; b < 3 && i + b < N; b++) {
      std::memset(d, 0, sizeof(d));
      d[0] = (uint8_t)(i + b);
      r.send(0x18EF0000 + ((i + b) % NIDS), d, 8);
    }
    for (uint32_t k = 0; k < 40; k++) {      // ~800 us for three
      r.service();
      r.chip.advance(20);
    }
  }
  for (uint32_t k = 0; k < 200000; k++) {
    r.service();
    r.chip.advance(20);
    if (r.chip.delivered() >= N) break;
  }
  r.service();
  const uint32_t inv = mcp2515_port_witness_inversions();
  std::printf("  --  %u ids: completions %u, inversions %u, maxDisp %u, "
              "perId %u, idsTracked %u, overflow %u\n",
              NIDS, mcp2515_port_witness_completions(), inv,
              mcp2515_port_witness_max_displacement(),
              mcp2515_port_witness_id_inversions(),
              mcp2515_port_witness_ids_tracked(),
              mcp2515_port_witness_id_overflow());
  check(mcp2515_port_witness_completions() == r.chip.delivered(),
        "mixed-id run still reconciles against the wire");
  check(mcp2515_port_witness_ids_tracked() == NIDS &&
            mcp2515_port_witness_id_overflow() == 0,
        "all twelve identifiers tracked, none lost to the table");
  const uint32_t three = mcp2515_port_witness_busy_at_load(2);
  std::printf("  --  loads with two other buffers requested: %u; "
              "%u of %u completions out of load order (maxDisp %u)\n",
              three, inv, mcp2515_port_witness_completions(),
              mcp2515_port_witness_max_displacement());
  check(three > 0,
        "setup: three frames waited in the chip at once (loads made while "
        "two other buffers were requested)");
  if (datasheet) {
    check(mcp2515_port_witness_id_inversions() == 0,
          "spec 2 holds per identifier with twelve of them interleaved");
    check(inv == 0 && mcp2515_port_witness_max_displacement() == 0,
          "spec 2 (M7): 0 completions out of load order, every identifier "
          "counted, under the datasheet's tie-break");
  } else {
    // THE ANTI-VACUITY CHECK FOR THE COUNTER ITSELF.
    check(inv > 0 && mcp2515_port_witness_max_displacement() > 0,
          "can-fail: with the chip sending lowest buffer first, the "
          "inversion counter DOES report completions out of load order -- "
          "without this, every zero it reports would be unfalsifiable");
  }
}
void caseCrossIdCounter() { crossIdRun(MCP_FAKE_TIE_HIGHEST, true); }
void caseCrossIdCounterCanFail() { crossIdRun(MCP_FAKE_TIE_LOWEST, false); }

struct Case {
  const char* name;
  void (*fn)();
};

const Case kCases[] = {
    {"one-id", caseOneId},
    {"stops-not-wraps", caseStopsNotWraps},
    {"mixed-20us", caseMixed20},
    {"mixed-60us", caseMixed60},
    {"mixed-200us", caseMixed200},
    {"single-id-counters", caseSingleIdCounters},
    {"cross-id-counter", caseCrossIdCounter},
    {"cross-id-counter-canfail", caseCrossIdCounterCanFail},
};

}  // namespace

int main(int argc, char** argv) {
  const int n = (int)(sizeof(kCases) / sizeof(kCases[0]));
  if (argc < 2) {
    // No argument: list the cases (run.sh runs one process per case).
    for (int i = 0; i < n; i++) std::printf("%s\n", kCases[i].name);
    return 0;
  }
  const std::string want(argv[1]);
  for (int i = 0; i < n; i++) {
    if (want != kCases[i].name) continue;
    std::printf("--- order witness: %s ---\n", kCases[i].name);
    // The MCP2515 fake at power-on (500 kbit/s, SPI bytes timed at the
    // port's 10 MHz), its clock the one clock.
    hostclock::powerOn(500000, 10000000);
    kCases[i].fn();
    if (failures) {
      std::printf("\n%d failure(s) in %s\n", failures, kCases[i].name);
      return 1;
    }
    std::printf("test_order_witness[%s]: all checks OK\n", kCases[i].name);
    return 0;
  }
  std::printf("unknown case %s\n", want.c_str());
  return 2;
}
