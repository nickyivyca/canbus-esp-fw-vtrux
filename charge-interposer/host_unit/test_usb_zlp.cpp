// Spec 8.3's zero-length USB packet at the end of a burst (usb_zlp.h), on
// the host.
//
// The claims: the packet goes out once per burst, only after output, and
// only when HWCDC's ring is empty and the host has taken the last packet;
// a poll that cannot send keeps the packet due without waiting, so a host
// that is not reading gets nothing and a host that reads again later gets
// it then.
//
// Build and run: host_unit/run.sh.

#include <cstdio>

#include "usb_zlp.h"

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
    UsbZlp z;
    check(!z.due(), "nothing printed: no packet due");
    check(!z.poll(true, true), "nothing printed: idle ring and FIFO send nothing");
    check(!z.due(), "nothing printed: still none due after a poll");
  }
  {
    UsbZlp z;
    z.printed();
    check(z.due(), "a print makes the packet due");
    check(!z.poll(false, true), "bytes still in the ring: not sent");
    check(z.due(), "bytes still in the ring: still due");
    check(!z.poll(true, false), "last packet not yet taken by the host: not sent");
    check(z.due(), "last packet not yet taken by the host: still due");
    check(!z.poll(false, false), "neither: not sent");
    check(z.poll(true, true), "ring empty and last packet taken: sent");
    check(!z.due(), "sent: no longer due");
    check(!z.poll(true, true), "sent once per burst, not on every idle pass");
  }
  {
    UsbZlp z;
    z.printed();
    z.printed();
    z.printed();
    check(z.poll(true, true), "a burst of prints: one packet");
    check(!z.poll(true, true), "a burst of prints: only one packet");
    z.printed();
    check(z.poll(true, true), "the next burst gets its own packet");
  }
  {
    // A host that stops reading never takes the last packet; the poll
    // returns at once every pass and the packet stays due until it reads.
    UsbZlp z;
    z.printed();
    bool sent = false;
    for (int i = 0; i < 1000; i++) {
      sent = sent || z.poll(false, false);
    }
    check(!sent, "host not reading: nothing sent over 1000 passes");
    check(z.due(), "host not reading: still due");
    check(z.poll(true, true), "host reading again: sent then");
  }
  {
    // Output between polls while one is due keeps exactly one due.
    UsbZlp z;
    z.printed();
    check(!z.poll(false, true), "more output pending: not sent");
    z.printed();
    check(z.poll(true, true), "after the later output drains: sent");
    check(!z.poll(true, true), "and only once");
  }
  std::printf("%s: %d failure(s)\n", failures ? "FAIL" : "PASS", failures);
  return failures ? 1 : 0;
}
