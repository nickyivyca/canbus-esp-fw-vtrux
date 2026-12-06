// s3probe: the T19 measurement image (shared/twai_port SPEC.md T19; the
// charge-interposer reviewer accepted the variant, 2026-11-27). A test image,
// never released: it runs no bridge and owns neither bus, and its serial
// commands drive shared/twai_port's T19 app (test_app/README.md, "The T19
// app on the S3: serial commands") on board port 0, the S3's TWAI. The
// charger port, the MCP2515, is never set up.
//
// The top CMakeLists.txt sets TWAI_PORT_TXABORT_PROBE and TWAI_PORT_S3_PROBE
// for this variant only. shared/restart_guard is in every variant; the T12
// commands read its record (G4) through its own calls. Only this variant's
// switch makes the S3 stop (twai_port T12) act; elsewhere it answers "not
// supported" until T19's measurement passes.
//
// Every command runs here, on the task app_task.cpp starts (CPU1, as the
// Arduino loop task was), so the TWAI driver is installed, and its
// interrupt runs, on that task's core; each answer names the core.
//
// IDENTITY OFF THE WIRE (the charge-interposer tester, 2026-11-28): the line
// "HELLO?" is answered here, never passed to the T19 app, with one line
// "@HELLO s3probe version=<v> elf_sha256=<64 lowercase hex> idf=<v>" from
// the app descriptor, the form the standalone test images use and
// bench_identify.py's HELLO_RE reads. The same line is printed at boot.
//
// EACH LINE ENDS WITH A ZERO-LENGTH USB PACKET. The console is the S3's USB
// Serial/JTAG through ESP-IDF's driver (board_io.h; spec 9, "no Arduino"),
// which sends the bytes in packets of at most 64. The host takes a 64-byte
// packet as part of a longer transfer, so a line whose last packet is a
// full 64 bytes would stay in the host's buffer until the board sent more.
// The driver ends each burst with the zero-length packet itself (board_io.h
// gives the ESP-IDF v5.4.2 lines). endLine() waits, at most S3P_ZLP_WAIT_MS,
// until the driver has sent it, so each answer reaches the host before the
// next command is read. Unlike the bridge's, this console's writes wait for
// room: the host reads every answer (S3P_CDC_TX_TIMEOUT_MS).
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "esp_app_desc.h"
#include "esp_idf_version.h"

#include "board_io.h"
#include "board_ports.h"
#include "restart_guard.h"
#include "twai_port_t19.h"

namespace {

// The answers can be long (switchloop's), and the host reads them all, so a
// ring big enough for most lines and a write that waits for the host.
constexpr size_t S3P_CDC_TX_RING_BYTES = 8192;
constexpr uint32_t S3P_CDC_TX_TIMEOUT_MS = 2000;
constexpr size_t S3P_LINE_MAX = 255;
// The wait for the host to take the last packet and the zero-length one.
// The host polls every 1 ms frame; ESP-IDF's console waits 50 ms.
constexpr uint32_t S3P_ZLP_WAIT_MS = 50;

char s_line[S3P_LINE_MAX + 1];
size_t s_len = 0;
bool s_too_long = false;

bool emit(void *ctx, const char *s, size_t n) {
  (void)ctx;
  return interposer::con_write_wait(s, n, S3P_CDC_TX_TIMEOUT_MS);
}

// The T19 app's flush: until the driver has sent everything.
void flush() { (void)interposer::con_wait_tx_done(S3P_CDC_TX_TIMEOUT_MS); }

// printf through emit(), so it waits for room as the T19 app's lines do.
void s3pPrintf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void s3pPrintf(const char *fmt, ...) {
  char buf[S3P_LINE_MAX + 1];
  va_list ap;
  va_start(ap, fmt);
  const int n = vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  if (n > 0) {
    const size_t len = (size_t)n < sizeof(buf) ? (size_t)n : sizeof(buf) - 1;
    (void)emit(nullptr, buf, len);
  }
}

// The end of a line (the header comment says why): wait until the driver
// has sent the last bytes and the zero-length packet. If the host takes
// nothing within S3P_ZLP_WAIT_MS, the next line goes on regardless.
void endLine() { (void)interposer::con_wait_tx_done(S3P_ZLP_WAIT_MS); }

void hello() {
  const esp_app_desc_t *d = esp_app_get_description();
  char sha[65];
  for (int i = 0; i < 32; i++) {
    snprintf(sha + 2 * i, 3, "%02x", d->app_elf_sha256[i]);
  }
  s3pPrintf("@HELLO s3probe version=%s elf_sha256=%s idf=%s\n", d->version,
            sha, esp_get_idf_version());
}

// G4's record as one JSON value (restart_guard.h), or null.
bool restartRecord(char *buf, size_t n) {
  if (!restart_guard_record_valid()) {
    return snprintf(buf, n, "null") < static_cast<int>(n);
  }
  restart_guard_record_t r;
  restart_guard_record_get(&r);
  const int k = snprintf(
      buf, n,
      "{\"entries\":%lu,\"twai_clk\":%lu,\"twai_rst\":%lu,\"in_reset\":%lu,"
      "\"st_entry\":%lu,\"tec\":%lu,\"rec\":%lu,\"did_twai\":%lu,"
      "\"st_reset\":%lu,\"wait_us\":%lu,\"timed_out\":%lu,\"did_stdby\":%lu,"
      "\"aborts\":%lu}",
      (unsigned long)r.entries, (unsigned long)r.twai_clk,
      (unsigned long)r.twai_rst, (unsigned long)r.in_reset,
      (unsigned long)r.st_entry, (unsigned long)r.tec, (unsigned long)r.rec,
      (unsigned long)r.did_twai, (unsigned long)r.st_reset,
      (unsigned long)r.wait_us, (unsigned long)r.timed_out,
      (unsigned long)r.did_stdby, (unsigned long)r.aborts);
  return k > 0 && k < static_cast<int>(n);
}

}  // namespace

void setup() {
  (void)interposer::con_begin_waiting(S3P_CDC_TX_RING_BYTES);

  // A power-on leaves no valid record; the first restart then reads 1.
  if (!restart_guard_record_valid()) {
    restart_guard_record_init();
  }

  twai_port_t19_cfg_t c = {};
  c.board_port = interposer::BOARD_PORT_VEHICLE;
  c.emit = emit;
  c.emit_ctx = nullptr;
  c.flush = flush;
  c.restart_record = restartRecord;
  const esp_err_t e = twai_port_t19_init(&c);
  s3pPrintf("{\"s3probe\":\"MEASUREMENT BUILD, never for the truck\","
            "\"init\":%d}\n", static_cast<int>(e));
  hello();
  endLine();
}

void loop() {
  // One line at a time; CR and LF both end it. A line over the limit is
  // read to its end and refused whole, never run cut short.
  for (;;) {
    const int ch = interposer::con_read_byte();
    if (ch < 0) break;
    if (ch == '\r' || ch == '\n') {
      if (s_len > 0 || s_too_long) {
        s_line[s_len] = '\0';
        if (!s_too_long && strcmp(s_line, "HELLO?") == 0) {
          hello();
        } else {
          twai_port_t19_line(s_line, s_too_long);
        }
        endLine();
      }
      s_len = 0;
      s_too_long = false;
    } else if (s_len < S3P_LINE_MAX) {
      s_line[s_len++] = static_cast<char>(ch);
    } else {
      s_too_long = true;
    }
  }
  interposer::delay_ms(1);
}
