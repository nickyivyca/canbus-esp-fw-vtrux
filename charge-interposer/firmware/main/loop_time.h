// The bridge loop's pass times, for the looptime measurement build only
// (INTP_LOOP_TIME; spec 2.3, "A hung bridge restarts the board": the
// watchdog time T must be longer than the longest legitimate pass, measured
// on the bench; the charge-interposer reviewer, 2026-12-02).
//
// Two figures, each kept as its largest since boot and its largest since
// the last print, with the causes of the pass that set it:
//
//   pass  from loop()'s entry to its return: the pass itself.
//   gap   from one loop() entry to the next: the pass, the bridge task's
//         loop around it (app_task.cpp), and any time the task was not
//         running. A task watchdog fed once per pass, as loop() feeds it at
//         its start, sees this interval, not the pass.
//
// A gap is recorded at the start of the pass after it, with the causes of
// the pass it holds. Causes are bits the loop sets while the pass runs;
// bus-off episodes are read from each port's status snapshot (busOffPass).
//
// Pure, so host_unit/ compiles it. Times are microseconds from a 64-bit
// clock (esp_timer_get_time() on the board); a figure is kept in 32 bits,
// enough for 71 minutes.

#pragma once

#include <stdint.h>

namespace interposer {

// The causes a pass can have, in the order the line prints them.
enum LoopCause : uint16_t {
  LT_VEH_BUSOFF = 1u << 0, // the vehicle port in, entering or leaving bus-off
  LT_CHG_BUSOFF = 1u << 1, // the charger port in, entering or leaving bus-off
  LT_TO_LISTEN = 1u << 2,  // a switch of the vehicle port to listen-only
  LT_TO_NORMAL = 1u << 3,  // a switch of the vehicle port to normal
  LT_FALLBACK = 1u << 4,   // a switch fell back to teardown (twai_port T14)
  LT_REFUSED = 1u << 5,    // a switch was refused or did not take
  LT_DRAIN = 1u << 6,      // frames drained into the core before a switch
  LT_EVENTS = 1u << 7,     // event lines printed (8.3)
  LT_DIAG = 1u << 8,       // status frames sent or the diag line printed
  LT_STATUS = 1u << 9,     // the 5 s status block printed
  LT_PRINT = 1u << 10,     // this measurement's own line printed
  LT_FORCED = 1u << 11,    // a forced fallback (shared/twai_port T20)
  LT_STALL = 1u << 12,     // the serial command S<ms> stalled the pass
};
static const unsigned LT_CAUSE_COUNT = 13;
static const char* const LT_CAUSE_NAMES[LT_CAUSE_COUNT] = {
    "vbusoff", "cbusoff", "listen", "normal", "fallback", "refused",
    "drain", "events", "diag", "status", "print", "forced", "stall"};

// The causes as names joined by '+', or "-" for none, into `out` (at least
// LT_CAUSE_TEXT bytes: every name, 12 '+' and the NUL take 91). Returns
// `out`.
static const unsigned LT_CAUSE_TEXT = 96;
inline const char* loopCauseText(uint16_t causes, char* out) {
  unsigned n = 0;
  for (unsigned i = 0; i < LT_CAUSE_COUNT; i++) {
    if (!(causes & (1u << i))) continue;
    if (n) out[n++] = '+';
    for (const char* p = LT_CAUSE_NAMES[i]; *p; p++) out[n++] = *p;
  }
  if (!n) out[n++] = '-';
  out[n] = '\0';
  return out;
}

// One figure's largest value and the causes that came with it.
struct LoopMax {
  uint32_t us;
  uint16_t cause;
  void clear() { us = 0; cause = 0; }
  void take(uint32_t v, uint16_t c) {
    if (v > us) { us = v; cause = c; }
  }
};

// What a port's earlier snapshot said, to tell a bus-off pass.
struct BusOffSeen {
  bool known;
  bool bus_off;
  uint32_t entries;
};

// True if this pass is part of a bus-off episode on the port: the port is
// in bus-off now, was in it at the previous pass (this pass ended it), or
// entered and left it between the two. Updates `seen`.
inline bool busOffPass(BusOffSeen& seen, bool bus_off, uint32_t entries) {
  const bool hit = bus_off ||
                   (seen.known && (seen.bus_off || entries != seen.entries));
  seen.known = true;
  seen.bus_off = bus_off;
  seen.entries = entries;
  return hit;
}

class LoopTime {
 public:
  LoopTime() { clearAll(); }

  // A pass starts at `now_us`: records the gap since the previous pass's
  // start, with that pass's causes, and clears the causes for this one.
  void begin(int64_t now_us) {
    if (started_) {
      const uint32_t g = (uint32_t)(now_us - start_us_);
      gap_win_.take(g, last_cause_);
      gap_boot_.take(g, last_cause_);
    }
    started_ = true;
    start_us_ = now_us;
    cause_ = 0;
  }

  void cause(uint16_t bits) { cause_ |= bits; }
  uint16_t causes() const { return cause_; }

  // The pass that began last ends at `now_us`.
  void end(int64_t now_us) {
    const uint32_t p = (uint32_t)(now_us - start_us_);
    pass_win_.take(p, cause_);
    pass_boot_.take(p, cause_);
    last_cause_ = cause_;
    win_passes_++;
    passes_++;
  }

  // After the window's figures are printed: the next window starts empty.
  void resetWindow() {
    pass_win_.clear();
    gap_win_.clear();
    win_passes_ = 0;
  }

  const LoopMax& passWindow() const { return pass_win_; }
  const LoopMax& gapWindow() const { return gap_win_; }
  const LoopMax& passBoot() const { return pass_boot_; }
  const LoopMax& gapBoot() const { return gap_boot_; }
  uint32_t windowPasses() const { return win_passes_; }
  uint32_t passes() const { return passes_; }

 private:
  void clearAll() {
    started_ = false;
    start_us_ = 0;
    cause_ = 0;
    last_cause_ = 0;
    passes_ = 0;
    pass_boot_.clear();
    gap_boot_.clear();
    resetWindow();
  }

  bool started_;
  int64_t start_us_;
  uint16_t cause_;
  uint16_t last_cause_;
  uint32_t win_passes_;
  uint32_t passes_;
  LoopMax pass_win_, gap_win_, pass_boot_, gap_boot_;
};

// THE SERIAL COMMAND F<n>: 'F', 1 to 6 decimal digits, then CR or LF. It
// arms the next n switches of the vehicle port to listen-only to fall back
// (shared/twai_port T20); F0 disarms. The loop feeds one byte per pass, so
// the work per pass stays bounded. 'F' starts a new command at any time.
// Any other byte, a seventh digit, or an end with no digit drops the
// command in progress.
struct ForceCmd {
  bool open;
  uint8_t digits;
  uint32_t n;

  void clear() { open = false; digits = 0; n = 0; }

  // One byte. True when a whole command ended; its count is then in `out`.
  bool feed(int ch, uint32_t& out) {
    if (ch == 'F') {
      clear();
      open = true;
      return false;
    }
    if (!open) return false;
    if (ch >= '0' && ch <= '9' && digits < 6) {
      n = n * 10u + (uint32_t)(ch - '0');
      digits++;
      return false;
    }
    const bool done = (ch == '\r' || ch == '\n') && digits > 0;
    if (done) out = n;
    clear();
    return done;
  }
};

// THE SERIAL COMMAND S<ms> (spec 9, "Bridge watchdog"; user, 2026-12-04):
// 'S', 1 to 5 decimal digits, then CR or LF. It stalls the pass that reads
// it for <ms> milliseconds, with interrupts on and the task watchdog not
// reset, so a stall longer than spec 2.3's T restarts the board and a
// shorter one does not. Taken only from 1 to LT_STALL_MAX_MS (stallTaken);
// any other value is refused, with a line, and nothing stalls. The parser
// follows ForceCmd: 'S' starts a new command at any time, and any other
// byte, a sixth digit, or an end with no digit drops the command in
// progress. The loop feeds each byte to both parsers, so 'F' drops an S
// command and 'S' an F command.
static const uint32_t LT_STALL_MAX_MS = 10000;

inline bool stallTaken(uint32_t ms) { return ms >= 1 && ms <= LT_STALL_MAX_MS; }

struct StallCmd {
  bool open;
  uint8_t digits;
  uint32_t n;

  void clear() { open = false; digits = 0; n = 0; }

  // One byte. True when a whole command ended; its value is then in `out`.
  bool feed(int ch, uint32_t& out) {
    if (ch == 'S') {
      clear();
      open = true;
      return false;
    }
    if (!open) return false;
    if (ch >= '0' && ch <= '9' && digits < 5) {
      n = n * 10u + (uint32_t)(ch - '0');
      digits++;
      return false;
    }
    const bool done = (ch == '\r' || ch == '\n') && digits > 0;
    if (done) out = n;
    clear();
    return done;
  }
};

}  // namespace interposer
