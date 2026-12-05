// The looptime build's pass times (loop_time.h), on the host.
//
// The claims: a pass is timed from begin() to end() and a gap from one
// begin() to the next; each keeps its largest value since boot and since the
// last window reset, with the causes of the pass that set it, the gap taking
// the causes of the pass it holds; a reset clears the window and not the
// boot figures; the cause text lists the names in order, or "-"; a bus-off
// pass is one in the episode, the one that ends it, or one across an entry
// and exit between two snapshots.
//
// Build and run: host_unit/run.sh.

#include <cstdio>
#include <cstring>

#include "loop_time.h"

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
    LoopTime lt;
    check(lt.passes() == 0 && lt.windowPasses() == 0 &&
              lt.passBoot().us == 0 && lt.gapBoot().us == 0 &&
              lt.passWindow().us == 0 && lt.gapWindow().us == 0,
          "nothing timed: every figure 0");
  }
  {
    LoopTime lt;
    lt.begin(1000);
    check(lt.gapBoot().us == 0, "the first pass records no gap");
    lt.cause(LT_DIAG);
    lt.end(1250);
    check(lt.passBoot().us == 250 && lt.passBoot().cause == LT_DIAG,
          "a pass is end - begin, with its causes");
    check(lt.passWindow().us == 250 && lt.passWindow().cause == LT_DIAG,
          "the window has the same pass");
    lt.begin(1400);
    check(lt.gapBoot().us == 400 && lt.gapBoot().cause == LT_DIAG,
          "a gap is begin - previous begin, with the previous pass's causes");
    check(lt.causes() == 0, "begin clears the causes");
    lt.end(1410);
    check(lt.passBoot().us == 250, "a shorter pass leaves the largest");
    check(lt.passes() == 2 && lt.windowPasses() == 2, "passes counted");
  }
  {
    LoopTime lt;
    lt.begin(0);
    lt.cause(LT_TO_LISTEN);
    lt.cause(LT_FALLBACK);
    lt.end(5000);
    lt.begin(5100);
    lt.end(5110);
    lt.resetWindow();
    check(lt.passWindow().us == 0 && lt.gapWindow().us == 0 &&
              lt.windowPasses() == 0 && lt.passWindow().cause == 0,
          "a reset clears the window");
    check(lt.passBoot().us == 5000 &&
              lt.passBoot().cause == (LT_TO_LISTEN | LT_FALLBACK) &&
              lt.gapBoot().us == 5100 && lt.passes() == 2,
          "a reset keeps the boot figures");
    lt.begin(5200);
    check(lt.gapWindow().us == 100 && lt.gapWindow().cause == 0,
          "the window's next gap is its own");
    lt.cause(LT_PRINT);
    lt.end(5300);
    check(lt.passWindow().us == 100 && lt.passWindow().cause == LT_PRINT &&
              lt.windowPasses() == 1,
          "the window's next pass is its own");
  }
  {
    // The 64-bit clock past 2^32 us: differences stay right.
    LoopTime lt;
    const int64_t base = (int64_t)1 << 33;
    lt.begin(base - 10);
    lt.end(base + 20);
    check(lt.passBoot().us == 30, "a pass across a 32-bit boundary");
  }
  {
    // An equal pass does not replace the causes of the first.
    LoopTime lt;
    lt.begin(0);
    lt.cause(LT_STATUS);
    lt.end(100);
    lt.begin(200);
    lt.cause(LT_EVENTS);
    lt.end(300);
    check(lt.passBoot().cause == LT_STATUS,
          "an equal pass keeps the first one's causes");
  }
  {
    char buf[LT_CAUSE_TEXT];
    check(std::strcmp(loopCauseText(0, buf), "-") == 0, "no cause: \"-\"");
    check(std::strcmp(loopCauseText(LT_VEH_BUSOFF, buf), "vbusoff") == 0,
          "one cause: its name");
    check(std::strcmp(loopCauseText(LT_PRINT | LT_VEH_BUSOFF | LT_DIAG, buf),
                      "vbusoff+diag+print") == 0,
          "several: in bit order, joined by +");
    const uint16_t all = (uint16_t)((1u << LT_CAUSE_COUNT) - 1u);
    loopCauseText(all, buf);
    check(std::strcmp(buf, "vbusoff+cbusoff+listen+normal+fallback+"
                           "refused+drain+events+diag+status+print+"
                           "forced+stall") == 0,
          "every cause, in order");
    check(std::strlen(buf) < LT_CAUSE_TEXT, "every cause fits the buffer");
    check(LT_STALL == (1u << (LT_CAUSE_COUNT - 1)),
          "the last cause is the last name");
    check(std::strcmp(loopCauseText(LT_STALL, buf), "stall") == 0,
          "the stall cause: \"stall\"");
  }
  {
    // S<ms>: 'S', 1 to 5 digits, CR or LF; taken from 1 to 10,000 ms.
    StallCmd sc;
    sc.clear();
    uint32_t out = 12345;
    auto feed = [&](const char* s) {
      bool done = false;
      for (const char* p = s; *p; p++) done = sc.feed(*p, out) || done;
      return done;
    };
    check(feed("S2500\n") && out == 2500, "S2500 LF: a command of 2500");
    check(feed("S1\r") && out == 1, "S1 CR: a command of 1");
    check(feed("S99999\n") && out == 99999, "five digits taken");
    out = 7;
    check(!feed("S123456\n") && out == 7, "a sixth digit drops it");
    check(!feed("S\n") && out == 7, "no digit: nothing");
    check(!feed("S1x\n") && out == 7, "another byte drops it");
    check(!feed("3\n") && out == 7, "digits with no S: nothing");
    check(feed("S9S4\n") && out == 4, "S starts a new command");
    out = 7;
    check(!feed("S5F\n") && out == 7, "F drops an S command");
    check(!feed("w") && !sc.open, "a byte between commands is ignored");
    ForceCmd fc;
    fc.clear();
    uint32_t fout = 7;
    bool fdone = false;
    for (const char* p = "F3S\n"; *p; p++) fdone = fc.feed(*p, fout) || fdone;
    check(!fdone && fout == 7, "S drops an F command");

    check(!stallTaken(0), "S0: refused");
    check(stallTaken(1), "1 ms: taken");
    check(stallTaken(LT_STALL_MAX_MS) && LT_STALL_MAX_MS == 10000,
          "10,000 ms, the cap: taken");
    check(!stallTaken(LT_STALL_MAX_MS + 1), "10,001 ms: refused");
    check(!stallTaken(99999), "99,999 ms: refused");
  }
  {
    // F<n>: 'F', 1 to 6 digits, CR or LF.
    ForceCmd fc;
    fc.clear();
    uint32_t out = 12345;
    auto feed = [&](const char* s) {
      bool done = false;
      for (const char* p = s; *p; p++) done = fc.feed(*p, out) || done;
      return done;
    };
    check(feed("F3\n") && out == 3, "F3 LF: a command of 3");
    check(feed("F12\r") && out == 12, "F12 CR: a command of 12");
    check(feed("F0\n") && out == 0, "F0: a command of 0 (disarm)");
    check(feed("F999999\n") && out == 999999, "six digits taken");
    out = 7;
    check(!feed("F1234567\n") && out == 7, "a seventh digit drops it");
    check(!feed("F\n") && out == 7, "no digit: nothing");
    check(!feed("F1x\n") && out == 7, "another byte drops it");
    check(!feed("3\n") && out == 7, "digits with no F: nothing");
    check(feed("F9F4\n") && out == 4, "F starts a new command");
    check(!feed("w") && !fc.open, "a byte between commands is ignored");
  }
  {
    BusOffSeen s = {false, false, 0};
    check(!busOffPass(s, false, 3),
          "the first snapshot, not in bus-off: not a bus-off pass");
    check(!busOffPass(s, false, 3), "no change: not a bus-off pass");
    check(busOffPass(s, true, 4), "entering bus-off: a bus-off pass");
    check(busOffPass(s, true, 4), "still in bus-off: a bus-off pass");
    check(busOffPass(s, false, 4),
          "the pass that left bus-off: a bus-off pass");
    check(!busOffPass(s, false, 4), "the pass after: not a bus-off pass");
    check(busOffPass(s, false, 5),
          "an episode between two snapshots: a bus-off pass");
    check(!busOffPass(s, false, 5), "and the pass after it: not");
    BusOffSeen first = {false, false, 0};
    check(busOffPass(first, true, 1),
          "the first snapshot in bus-off: a bus-off pass");
  }
  std::printf("%s (%d failed)\n", failures ? "FAIL" : "OK", failures);
  return failures ? 1 : 0;
}
