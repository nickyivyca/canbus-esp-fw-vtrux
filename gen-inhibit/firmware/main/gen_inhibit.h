/*
 * gen_inhibit -- Vtrux generator-inhibit transmitter.
 *
 * INHIBIT (mode 3) transmits a real zero-torque 0x051 on the powertrain bus,
 * rebuilt from each received VCM frame and stealing its next rolling counter.
 * The measuring modes it grew out of are still here and still useful: OBSERVE
 * (1) times 0x051 arrivals, RESPOND (2) answers each one with a 0x7F0 probe
 * at a fixed offset, which is how the RX-to-TX trail is measured.
 *
 * The question those modes exist to answer, and that no capture could:
 * when a VCM 0x051 frame arrives, how long until a frame of ours is on the
 * wire, and how tightly is that bounded?
 *
 * Why existing data cannot answer it: BUSMASTER timestamps host-side in
 * batches (up to 96 frames sharing one 100 us tick), so recorded inter-frame
 * times are the logger's, not the bus's. projects/vtrux/tools/gen_inhibit/
 * therefore sweeps jitter as a parameter rather than assuming a value.
 *
 * Why this path and not wican-fw's: main.c's can_rx_task drains with a
 * NON-BLOCKING can_receive(..., 0) and then vTaskDelay(pdMS_TO_TICKS(1)).
 * That alone injects up to 1 ms of latency -- most of the guard band we are
 * trying to fit inside. This component takes the bus with a dedicated
 * high-priority task doing a blocking twai_receive(), which the driver ISR
 * wakes directly.
 *
 * SAFETY -- read before arming on a vehicle:
 *
 *   INHIBIT mode transmits a real 0x051 that the GENE inverter acts on. It is
 *   gated by the spec section 7 arm interlocks, the section 6 releases and the
 *   7.1 key rule, and mode 3 is deliberately a separate value from the
 *   measuring modes so the real-ID transmit cannot be reached by accident.
 *   Spec section 13 is the list of what is known to be missing; read it before
 *   deciding a build is fit for the truck.
 *
 *   RESPOND mode transmits GEN_INHIBIT_PROBE_ID (0x7F0), never 0x051. It is a
 *   timing probe, not a command: nothing on the truck consumes that ID, so a
 *   probe frame emitted at the wrong instant cannot be mistaken for a torque
 *   command.
 *
 *   OBSERVE mode never transmits. Note it cannot use transceiver standby to
 *   guarantee that: on MCP2561/2 the STBY pin disables the receiver as well,
 *   so standby is fully silent rather than listen-only. Arming OBSERVE
 *   installs the controller in TWAI_MODE_LISTEN_ONLY itself (spec 3), which
 *   is the hardware-backed guarantee; the stored can_mode is not read (3.2).
 */
#ifndef GEN_INHIBIT_H
#define GEN_INHIBIT_H

#include <stdint.h>
#include <stdbool.h>
#include "esp_err.h"
#include "can_port.h"      /* can_port_state_t, for drv_state_name() below */

#ifdef __cplusplus
extern "C" {
#endif

/*
 * The VCM's generator torque command: the ID this component both reads and,
 * in INHIBIT, transmits. Section 4 of the spec is the frame layout.
 */
#define GEN_INHIBIT_VCM_ID      0x051

/* Timing probe. Deliberately an ID nothing on the truck consumes. */
#define GEN_INHIBIT_PROBE_ID    0x7F0

typedef enum
{
    GEN_INHIBIT_OFF = 0,    /* component idle; wican-fw owns the bus as usual */
    GEN_INHIBIT_OBSERVE,    /* timestamp 0x051 arrivals; transmit nothing */
    GEN_INHIBIT_RESPOND,    /* also emit a probe frame (0x7F0) at a fixed offset */
    GEN_INHIBIT_INHIBIT,    /* THE REAL THING: on each 0x051 RX, transmit a
                             * zero-torque 0x051 with the stolen next counter.
                             * Transmits the real command ID, so everything in
                             * spec sections 6, 7 and 7.1 gates it. */
    GEN_INHIBIT_PASSIVE,    /* spec 3.1: the whole INHIBIT decision path, with
                             * no 0x051 on the wire. Counts a would-transmit
                             * where INHIBIT would transmit, and broadcasts
                             * diag reporting the state it WOULD be in, so a
                             * log of a PASSIVE drive reads as a dry run.
                             * NOT silent -- the controller ACKs and diag goes
                             * out; use OBSERVE when nothing may reach the
                             * wire at all. */
} gen_inhibit_mode_t;

/*
 * Start the worker. Call once, after can_init(). Starts in OFF (IDLE).
 *
 * Stores the fixed bus settings first -- 500 kbit/s, normal mode -- then
 * starts the worker, and an auto-arm build arms (spec 3.2, "The bus settings
 * are fixed, not configured", user 2026-12-08, Q39). It takes no bus
 * settings and reads none: the stored can_datarate and can_mode are not
 * used. Every install sets the same fixed settings again (listen-only in
 * OBSERVE), and leaving OBSERVE restores normal mode.
 */
void gen_inhibit_init(void);

/*
 * Spec 7 condition 10 (user, 2026-12-08, Q43): tell the worker that Wi-Fi has
 * started, so the boot's one radio calibration, and its store if the build
 * stores it, is done. main.c calls it once wican_start() has returned, which
 * is after esp_wifi_start() has. Until it is called the device does not go
 * live (arm_block "boot flash writes pending", 17). Any task.
 */
void gen_inhibit_radio_started(void);

/*
 * Mode change. `offset_us` applies to RESPOND: delay from RX to probe TX.
 *
 * Posts the change to the worker and waits for it to be applied (spec 3, "The
 * worker makes every mode change"). Returns the worker's result:
 *   ESP_OK                 applied;
 *   ESP_ERR_INVALID_ARG    bad mode or offset (nothing posted);
 *   ESP_ERR_INVALID_STATE  the arm was refused (the bus, the filter, the alerts,
 *                          or OBSERVE not listen-only);
 *   ESP_ERR_TIMEOUT        not taken by the worker within 1 s of the call:
 *                          withdrawn, never applied;
 *   ESP_ERR_NOT_FINISHED   another mode change held the one slot for the whole
 *                          second: nothing posted, never applied;
 *   ESP_ERR_NOT_ALLOWED    the bus is down for a firmware update (spec 8.1
 *                          row 12);
 *   ESP_ERR_NOT_SUPPORTED  OBSERVE, while the engine monitor module is armed
 *                          (engine monitor spec M8.4), in an image that has it.
 * The 1 s runs from the call and covers both waits.
 * On a quiet bus a change can take up to the 200 ms receive timeout.
 */
esp_err_t gen_inhibit_set_mode(gen_inhibit_mode_t mode, uint32_t offset_us);

/*
 * The two halves of gen_inhibit_set_mode(), for a caller that must keep doing
 * something while the worker applies the change (the E1 cases that post during
 * a live replay). Post, then await with the ticket. The 1 s bound runs from the
 * call to gen_inhibit_post_mode(), including its wait for the slot: a request
 * still untaken by then is withdrawn by the await.
 */
esp_err_t gen_inhibit_post_mode(gen_inhibit_mode_t mode, uint32_t offset_us,
                                uint32_t *ticket);
esp_err_t gen_inhibit_await_mode(uint32_t ticket);

#if GI_FORCE_INHIBIT
/*
 * Spec 6.5, force-inhibit, in the forceinh test build only: turn it on or
 * off. Posted to the worker through the same one slot as a mode change, and
 * applied by it between frames (spec 3), so the same 1 s bound and the same
 * results apply: ESP_OK, ESP_ERR_TIMEOUT or ESP_ERR_NOT_FINISHED, and
 * ESP_ERR_INVALID_STATE from the worker itself. It changes no mode and
 * touches no driver.
 */
esp_err_t gen_inhibit_set_force(bool on);
#endif

/*
 * Spec 6.7, the hold, in every build: turn it on or off. Posted to the worker
 * through the same one slot as a mode change and applied by it between frames
 * (spec 3), with the same 1 s bound and results as gen_inhibit_set_force().
 * RAM only. It changes no mode, touches no driver and clears no latch.
 */
esp_err_t gen_inhibit_set_hold(bool on);

/*
 * THE ENGINE MONITOR MODULE's requests (engine monitor spec M8.1), only in the
 * WiCAN Pro images that have it (GI_ENGINE_MONITOR). `mode` is an em_mode_t
 * (gi_engmon.h): 0 disarms. Posted and awaited as the hold is, with the same
 * 1 s bound. Its results:
 *   ESP_OK                 applied;
 *   ESP_ERR_NOT_ALLOWED    a firmware update holds the bus;
 *   ESP_ERR_TIMEOUT / ESP_ERR_NOT_FINISHED  not taken within 1 s;
 *   ESP_ERR_INVALID_ARG    not a mode;
 *   GEN_INHIBIT_ERR_EM_*   refused, for the reason that it names.
 *
 * gen_inhibit_apply_engmon() is the worker's half. It is declared in every
 * build and defined only in those, for gi_set_force_inhibit()'s reason.
 */
#define GEN_INHIBIT_ERR_EM_OBSERVE      0x7E01  /* the inhibit is in OBSERVE */
#define GEN_INHIBIT_ERR_EM_PASSED       0x7E02  /* both monitors are complete */
#define GEN_INHIBIT_ERR_EM_BUS          0x7E03  /* the bus would not come up */
#define GEN_INHIBIT_ERR_EM_CONTROLLER   0x7E04  /* off the bus, the inhibit armed */
#define GEN_INHIBIT_ERR_EM_BOOT_WRITES  0x7E05  /* the boot's flash writes are not done */
esp_err_t gen_inhibit_set_engmon(int mode);
esp_err_t gen_inhibit_apply_engmon(int mode);

/* True while this component owns the TWAI receive path, so wican-fw's
 * can_rx_task can stand down rather than race us for frames: the worker is
 * ARMED or UPDATING (spec 8.1), or the core is in a non-OFF mode. */
bool gen_inhibit_owns_bus(void);

/*
 * THE OTA HANDLER TAKES THE BUS THROUGH THE WORKER (spec 8.1 rows 4, 8 and 11;
 * 9.3). Call gen_inhibit_ota_begin() before touching the bus:
 *   ESP_OK                 the worker is UPDATING and outside the driver; the
 *                          handler may now tear the bus down (can_disable());
 *   ESP_ERR_INVALID_STATE  the worker is armed: refused, nothing touched --
 *                          reply 403;
 *   ESP_ERR_TIMEOUT / ESP_ERR_NOT_FINISHED  the worker did not take it within
 *                          1 s of the call: nothing touched.
 * After an ESP_OK, every exit that does not end in the restart calls
 * gen_inhibit_ota_failed(), which returns the worker to IDLE.
 */
esp_err_t gen_inhibit_ota_begin(void);
void gen_inhibit_ota_failed(void);

/*
 * Spec 3.2: count an attempt refused because the inhibitor owns the bus. Both
 * appear on the status page as `refused_slcan` and `refused_can_send`, since
 * boot (spec 11, user 2026-10-12). Call once per refused ATTEMPT, not once per
 * log line -- the logs at both sites are rate-limited and the counts are not.
 */
void gen_inhibit_note_refused_slcan(void);
void gen_inhibit_note_refused_can_send(void);

/*
 * THE BACKSTOP (spec 8 and 8.1 rows 9 and 13). Port 0's pre-teardown hook, so
 * every teardown runs it first, the stock can_disable()'s included (twai_port
 * T2, T3; can_port C5),
 * because uninstalling the driver while the worker is blocked inside
 * twai_receive() frees it under that call. Since 2026-10-16 only gen_inhibit
 * and the OTA handler may change bus state (3.2), so from any other caller
 * this is a violation: the worker takes it at its update point -- armed, it
 * goes OFF, reports the forced quiesce and counts it; idle or updating, it
 * counts it if the bus was up -- and this blocks until it has (bounded by the
 * receive timeout; 1 s from the call). Returns at once from the worker itself,
 * from the OTA handler after gen_inhibit_ota_begin(), and when the worker
 * never started.
 */
void gen_inhibit_quiesce(void);

/* JSON stats into `buf`. Returns bytes written. */
/*
 * The buffer gen_inhibit_get_stats_json() must be given.
 *
 * DEFECT D10, 2026-09-27: the scheduler block (gs_json) is appended to the end of
 * the page and took it to 1761 bytes, while both HTTP handlers in
 * config_server.c passed 1400. The page was cut mid-token, so the per-class
 * counters spec 11 requires were missing AND the body was not valid JSON --
 * returned with a 200, which is why it went unnoticed.
 *
 * Here rather than at each call site because a length and a capacity kept in
 * separate files with nothing comparing them is what produced the defect. E1
 * case 26 asserts the page fits this, so appending to the page fails a test
 * rather than truncating it.
 */
/*
 * 4096 SINCE 2026-10-10, sized from the bound rather than chosen. 3072 was NOT
 * BIG ENOUGH and had not been since the balance terms landed; the bound that
 * was meant to catch it was only looking at part of the page.
 *
 * The history, because each step was reactive and the pattern is the point.
 * 1400 cut the scheduler block off (defect D10). 2048 cut a long arm's page
 * mid-number, and because config_server.c truncates instead of overrunning,
 * the device answered HTTP 200 with a body that would not parse -- which read
 * as "the device did not answer" and voided two 90 s bench arms. 3072 was set
 * on 2026-09-29 from a worst case of 2507, computed by widening every integer
 * to a full u32.
 *
 * THAT WORST CASE WAS INCOMPLETE IN THREE WAYS, found by the gen-inhibit tester
 * on 2026-10-10 (runs/case26_worst_case_ddddfea_20261010.txt) and now computed
 * inside shim case 26:
 *
 *   - the 20 histogram bucket counts are integers inside ARRAYS, and the
 *     widening only matched integers following a ':' (+178 at u32 width);
 *   - the text fields were left at whatever the shim's own page happened to
 *     carry, which is empty or short in every one of them, while the tables
 *     behind abort_reason and arm_block can return 60 characters and self_off
 *     52 (+190);
 *   - `false` is a byte longer than `true` (+11).
 *
 * With those, the page's worst case is 3201 against a 3072 cap: over by 129,
 * and over since the 5.2 item 6 balance terms were added. Nothing had failed on
 * the bench because reaching it needs a long arm AND a latched abort AND
 * five-figure counters at the same moment.
 *
 * 4096 leaves 894 bytes of headroom over that -- roughly a dozen more u32
 * fields at full width, or one more 60-character text field with room to
 * spare. THE COST IS STATIC RAM AND NOT STACK: both page buffers are
 * function-local statics in config_server.c (:1622, :1673), so this is
 * 2 x 1024 bytes of .bss and nothing on the httpd task's stack. Measured:
 * .bss 41,824 -> 43,872 bytes, DRAM 43.29% -> 43.93% used on esp32c3.
 *
 * Anything appended to gen_inhibit_get_stats_json() has to be checked against
 * this, and shim case 26 does it: it renders the page, then widens every
 * integer to its type's full width, every text field to the longest its own
 * table can return, and every boolean to `false`. It asks the tables rather
 * than copying their strings, so a longer name added later is inside the bound
 * from the moment it exists.
 */
#if GI_ENGINE_MONITOR
/* And the object `engine_monitor` (engine monitor spec M8.2): at most 420 bytes. */
#define GI_STATUS_PAGE_CAP (4096 + 512)
#else
#define GI_STATUS_PAGE_CAP 4096
#endif

int gen_inhibit_get_stats_json(char *buf, int buflen);

/*
 * The buffer reset_reason_name() is given, and therefore the widest string
 * spec 11's `reset_reason` field can carry: GI_RESET_REASON_LEN - 1.
 *
 * Longest name is 10 ("PWR_GLITCH", "CPU_LOCKUP") and the number fallback is at
 * most 11 ("-2147483648"), so 12 would do; 16 leaves room for a longer name
 * arriving from ESP-IDF without that becoming a truncation.
 *
 * HERE RATHER THAN IN THE .c SO THE BOUND CAN BE ASKED FOR, not copied. Shim
 * case 26 has to know the longest value every text field on the page can take,
 * and a case that hard-codes 10 for "PWR_GLITCH" is a second copy of a table
 * that will not be updated with the first. The four core name tables are
 * reachable through gi_abort_name() and friends; these two were not.
 */
#define GI_RESET_REASON_LEN 16

/*
 * The driver-state name the page's `drv.state` carries. Exported for the same
 * reason: case 26 asks it for its longest value.
 */
const char *drv_state_name(can_port_state_t s);

/* Discard all accumulated samples. */
void gen_inhibit_reset_stats(void);

/*
 * Set port 0 up as spec 3.3 says and register it with can_port: its
 * twai_port settings and hooks, the backend for port 0, and the owner hook of
 * can_port C4. Call once in app_main, before wican_init() (gi_wican_register()
 * does). An invalid setting restarts the device.
 */
void gen_inhibit_port_register(void);

/*
 * Spec 7 trip 6's error events: one TWAI interrupt's decoded events, at its
 * esp_timer time (us). Called from the interrupt, by gi_err_isr.c's wrap of
 * the HAL's event read, or by the errtime probe's copy of it; on the host, by
 * the shim harness in their place. rx_frame is a frame received without
 * error (TWAI_HAL_EVENT_RX_BUFF_FRAME), bus_error the bus error event
 * (TWAI_HAL_EVENT_BUS_ERR), the one the driver's bus_error_count counts.
 */
void gen_inhibit_err_irq(bool rx_frame, bool bus_error, int64_t t_us);

#if GI_INSTRUMENT_BENCH
/* Measurement build only (gi_bench_probe.c): the mode, and whether a firmware
 * update holds the bus (spec 8.1, UPDATING). */
void gen_inhibit_bench_state(int *mode, bool *updating);
#endif

#ifdef __cplusplus
}
#endif

#endif /* GEN_INHIBIT_H */
