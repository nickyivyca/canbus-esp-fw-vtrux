/*
 * shim_harness -- the shim's harness: the worker scheduler, the virtual clock,
 * the wire invariant, and its names (ft_*) for the TWAI driver fake's knobs and
 * readings.
 *
 * THE DRIVER IS shared/twai_port/test/'s FAKE (twai_port T10) since port step
 * 1b, and this header's driver calls are that fake's (shim_harness.c says
 * which). Until then this file was fake_twai.h, the shim's own driver model,
 * from which the shared fake was merged. Why a model at all:
 *
 * Review E1. The host suite in ../gen_inhibit_host compiles the pure CORE and
 * cannot see the shim at all, and by 2026-09-25 four defects in a row had
 * lived exactly there:
 *
 *   1. alerts read only after an inhibit frame, crediting whatever was
 *      pending -- so a diag frame's TX_SUCCESS completed an inhibit that had
 *      not been sent;
 *   2. a late completion staying latched and crediting the NEXT inhibit at
 *      queue time, for ever after;
 *   3. a completion arriving after a bounded read gave up, producing a false
 *      TX_LATE on a frame that finished in good time;
 *   4. a diag frame still in the buffer when the inhibit was queued behind it,
 *      which the pre-queue drain could not see because it had not completed.
 *
 * Every one of those is a property of the DRIVER, not of the decision logic:
 * alerts are latched bits shared by every frame, the queue is FIFO, and
 * completion takes time. So the model has to have those properties or it
 * proves nothing.
 *
 * WHAT THIS IS NOT. It is not the ESP32's TWAI peripheral. It has no
 * arbitration, no bit timing, no error counters beyond what a test sets, and
 * no ISR. It answers "does the shim attribute completions correctly", and a
 * green run here is not evidence about the hardware -- that is what the bench
 * is for.
 *
 * DETERMINISM. The worker runs on its own thread, but never concurrently with
 * the test: every blocking call hands control back and waits. Time is virtual
 * and only the test advances it. Two runs of the same script produce the same
 * trace.
 */
#ifndef SHIM_HARNESS_H
#define SHIM_HARNESS_H

#include <stdbool.h>
#include <stdint.h>
#include "esp_system.h"
#include "esp_ota_ops.h"
#include "twai_fake.h"

/* ------------------------------------------------------------ the model -- */

void ft_reset(void);

/*
 * How long a queued frame takes to complete, in microseconds of virtual time,
 * counted from when the controller starts transmitting it -- which is when it
 * reaches the transmit buffer, not when it was queued. Default 200 us, about
 * one 8-byte frame's air time at 500 kbit, for every frame (shim_harness.c,
 * SHIM_AIR_TIME_US).
 */
void ft_set_air_time(int64_t us);

/*
 * Make the next `n` frames never complete. The bus is busy, or the peripheral
 * is wedged: the frame sits at the head of the queue for ever and msgs_to_tx
 * never falls. This is what produces a genuine TX_LATE.
 */
void ft_stall_next(int n);

/*
 * Stall by ID instead. ft_stall_next() marks whichever frame is queued next,
 * which is order-dependent and not under the test's control: gi_tick() may
 * emit a diag page before the inhibit, and the stall then lands on the diag.
 * A case that means "the INHIBIT frame never completes" has to say so.
 */
void ft_stall_id(uint32_t id, int n);

/*
 * Air time for ONE id, overriding ft_set_air_time().
 *
 * Needed to build the diag-ahead-of-inhibit ordering deterministically: the
 * diag has to COMPLETE while the inhibit is still in flight, and with a single
 * air time the two windows cannot be separated -- whatever value is chosen,
 * either both complete or neither does, depending on when the diag happened to
 * be queued. Case 4 failed twice that way.
 */
void ft_set_air_time_id(uint32_t id, int64_t us);

/* How many frames of `id` have completed on the wire. */
int ft_wire_count_id(uint32_t id);

/* How many frames of `id` were QUEUED (the probe is counted there). */
int ft_sent_count_id(uint32_t id);

/* Make twai_transmit() refuse the next `n` frames (queue full / not running). */
void ft_refuse_next(int n);

/*
 * Refuse by ID instead, for the same reason ft_stall_id() exists: ft_refuse_next()
 * marks whichever frame is queued next, and gi_tick() may emit a telemetry page
 * before the inhibit, so the refusal lands wherever the timing put it. A case
 * that means "the INHIBIT frame was refused" has to say so.
 */
void ft_refuse_id(uint32_t id, int n);

/* Raise TWAI_ALERT_TX_FAILED when the next completing frame finishes. */
void ft_fail_next(void);

/*
 * The same for the next `n` frames of `id` only, for the reason ft_stall_id()
 * exists: a case that means "the DIAG page failed" has to say so.
 */
void ft_fail_id(uint32_t id, int n);

/*
 * How many frames ft_fail_next() / ft_fail_id() have marked to fail since
 * ft_reset(). The fake marks a frame when it is queued; it completes failed
 * after its air time.
 */
uint32_t ft_failed_by_rule(void);

/* Queue a frame from ANOTHER task, as any client's can_send() would. Spec 3.2
 * refuses that while the inhibitor owns the bus; the model allows it so a test
 * can show what it costs when the refusal is missing. */
bool ft_foreign_transmit(uint32_t id, const uint8_t *data, uint8_t dlc);

/* Deliver a frame to the worker's receive path. */
void ft_deliver(uint32_t id, const uint8_t *data, uint8_t dlc);

/*
 * Deliver a frame between the scheduler's completion read and its count (spec 7
 * trip 7): after the first firmware status read that finds no frame of ours
 * pending, at the next can_msgs_to_rx(). One-shot. ft_delivered_at_count()
 * says how many have been delivered; ft_deliver_at_count_reset() disarms and
 * clears the count. In deliver_at_count.c, which only this folder's Makefile
 * links (with the --wrap flags it needs), not in shim_harness.c.
 */
void ft_deliver_at_count(uint32_t id, const uint8_t *data, uint8_t dlc);
int  ft_delivered_at_count(void);
void ft_deliver_at_count_reset(void);

/*
 * Every twai_port_abort_if_awaiting() call the firmware made since
 * ft_abort_reads_reset(): how many, and each one's virtual time and the state
 * it returned (twai_port_buf_t; -1 out of range). Logs the first 8192 and
 * counts them all. In abort_reads.c, linked only by this folder's Makefile, for
 * the reason deliver_at_count.c is. ft_ll_aborts() counts only the reads that
 * issued the command.
 */
void    ft_abort_reads_reset(void);
int     ft_abort_reads(void);
int64_t ft_abort_read_at(int i);
int     ft_abort_read_state(int i);

/* Make the next `n` twai_receive() calls fail with a hard error. */
void ft_rx_error_next(int n);

/* ------------------------------------------------------- what went out --- */

/*
 * One frame the driver accepted or completed: the fake's record of it
 * (twai_fake.h, twai_fake_frame_t), whose fields the cases read:
 *
 *   t_queued, t_done   when twai_transmit() accepted it; completion, or -1
 *   id, dlc, data
 *   foreign            queued by a task other than the worker
 *   failed             completed failed; such a frame is in ft_sent(), never
 *                      in ft_wire()
 *   extd, self, rtr, ss
 *
 *     THE FRAME FLAGS are recorded because dropping them hid five defects at once.
     *
     * This struct used to keep id, dlc and data and discard everything else, so
     * no test anywhere could see what the driver had actually been handed.
     * Round 6 (2026-09-25) mutated dispatch_emits() to set extd, to set self,
     * to send the wrong DLC, and to copy the wrong number of payload bytes --
     * and all four suites stayed green, because the core's emit list, which is
     * what invariants.py and the goldens read, was correct in every one of
     * them. The defect was in the copy AFTER it.
     *
     * Two of them would matter on the truck:
     *
     *   extd = 1  sends the inhibit as a 29-bit identifier. The GENE inverter
     *             filters on the 11-bit 0x051 and never sees it, so the VCM's
     *             torque command stands -- while tx_ok still counts up and
     *             every diag page reports a healthy inhibit. Silently
     *             ineffective is the worst failure this firmware has.
     *   self = 1  makes the controller deliver the frame back to our own
     *             receive path. The worker reads its own 0x051, cannot tell it
     *             from the VCM's, and answers it with counter + 1 -- a
     *             self-sustaining transmit loop on a live powertrain bus.
 */
typedef twai_fake_frame_t ft_frame_t;

/*
 * SPEC 8: was the driver torn down while a thread was inside twai_receive()?
 *
 * On the device that is a use-after-free -- twai_driver_uninstall() frees the
 * memory the blocked call is using -- and gen_inhibit_quiesce() exists to make
 * it impossible by waiting for the worker to park. A non-concurrent model
 * cannot produce the crash, but it CAN detect the violation, which is the
 * useful half: the fake knows whether anyone is inside the driver and records
 * every teardown that happened anyway.
 *
 * Non-zero means the handshake was skipped. Removing the wait in
 * gen_inhibit_quiesce() left E1 green until this existed.
 */
bool ft_in_receive(void);
int ft_unsafe_teardowns(void);

/* The mode twai_driver_install() was last given (spec 3, OBSERVE). */
int ft_installed_mode(void);

/*
 * The rest of what twai_driver_install() was last given.
 *
 * The TWAI driver exposes no read-back of any of these, so the value handed to
 * install is the only thing a test can check -- the same argument the mode
 * above is recorded under. Added 2026-09-26: the queue depth and the acceptance
 * filter were not observable here at all, which is why the review's Q1, Q2 and
 * F1 mutations survived E1.
 *
 * `rx_queue_len` is spec 5.1 item 1 (at least 32 whenever the driver is
 * installed). The acceptance pair is item 2: accept-all is code 0 with mask
 * 0xFFFFFFFF, the TWAI mask being don't-care-bits-set.
 */
/*
 * How many times twai_driver_install() has been called since ft_reset().
 *
 * Needed because zero is also what the accessors below report when no
 * install has happened, so without this a case cannot tell "the firmware
 * installed a queue of 0" from "nothing installed and you are reading the
 * reset value". Case 18 failed that way first time out.
 */
int ft_install_count(void);

/* The last install's bitrate prescaler (can.c's table: 8 = 500K, 16 = 250K). */
uint32_t ft_installed_brp(void);

/*
 * Spec 8.1 needs two tasks besides the worker: ft_as_task(3) makes the test
 * thread a task other than the default (2) until ft_as_task(0). Cleared by
 * ft_reset().
 */
void ft_as_task(int handle);

/* The core the firmware pinned the worker to (spec 3; shared/boards B12). */
int ft_worker_core(void);

/* On: the test thread counts as pinned to the CAN core, so that a case can
 * bring the bus up as some other caller, which twai_port's T22 refuses in the
 * two-core build. Off again at ft_reset(). */
void ft_on_can_core(bool on);

/* Critical sections the interrupt's code has entered, or -1 while one is open. */
int ft_isr_locks(void);

/*
 * WHO MAKES THE STATUS PAGE'S COPY (spec 11; page_copy.c). Off, the default:
 * gen_inhibit_get_stats_json() gets its copy at once, with no virtual time
 * passing and no wake to the worker. On: the device's path, where the page
 * wakes the worker and waits up to 1 s of virtual time for it. Off again at
 * ft_reset().
 */
void ft_page_by_worker(bool on);
bool ft_page_is_by_worker(void);

/* The auto-arm build only: the create call starts the worker at once. */
void ft_autostart_worker(bool on);

/* Driver installs made from a thread other than the worker (spec 3). */
int ft_installs_off_worker(void);

/*
 * The controller goes bus-off (spec 7, "A bus-off ends the device's part until
 * a re-arm or a reboot"). From then on it receives nothing, transmits nothing,
 * and twai_get_status_info() reports TWAI_STATE_BUS_OFF; twai_stop() is refused
 * and twai_driver_uninstall() is allowed, as in ESP-IDF v5.4.1. It ends only at
 * an uninstall. Cleared by ft_reset().
 */
void ft_bus_off(void);

/*
 * The next twai_driver_install() fails (ESP_FAIL) and installs nothing.
 * Cleared by ft_reset(). Port 0 reports it and the arm is refused (spec 3.3);
 * the stock can_enable() would restart on the device, and on the host the
 * shim's no-op ESP_ERROR_CHECK (mock/freertos/FreeRTOS.h) carries on instead.
 */
void ft_fail_install_next(void);

/* The next twai_start() fails, the driver left installed. Cleared by
 * ft_reset(). */
void ft_fail_start_next(void);

uint32_t ft_installed_rx_queue_len(void);
uint32_t ft_installed_acc_code(void);
uint32_t ft_installed_acc_mask(void);
int      ft_installed_single_filter(void);

/*
 * THE PRIVATE HAL THE TRANSMIT SCHEDULER USES (spec 5.2 item 8, 12.3 item 5).
 *
 * `aborts` counts commands issued; `aborts_while_tx` counts those that landed on a
 * TRANSMITTING head, which item 4 says the scheduler must never do -- and which the
 * scheduler's own statistics cannot distinguish from a command it did not send;
 * `removed` counts frames the abort actually took out, which is NOT the same as
 * frames that left the controller, because a completion looks identical.
 */
/*
 * The most OUR frames that were in the driver at once -- item 3's quantity.
 *
 * Item 3 says at most one frame is with the driver at a time, and until this
 * existed nothing counted it: the fake models the driver's real queue (port
 * 0's 5 behind the transmit buffer), so a frame handed over while the
 * controller still holds one is ACCEPTED and
 * queues behind it. That is the device's behaviour and it is the priority
 * inversion item 3 forbids, and it looked identical to correct operation from
 * every other counter here. The D8 mutation (gs_rearm -> gs_init at a mode
 * change) survived E1 for exactly that reason.
 *
 * Foreign frames are NOT counted: ft_foreign_transmit() models another task's
 * can_send(), and mixing them in would conflate "the scheduler double-submitted"
 * with "another task transmitted", which case 5 covers separately.
 */
int ft_max_inflight(void);

int ft_ll_aborts(void);
int ft_ll_aborts_while_tx(void);
int ft_ll_removed(void);

/* Make twai_reconfigure_alerts() fail, as a driver that will not arm would. */
void ft_fail_alerts_config(bool fail);

/* ------------------------------------------------- the wire invariant --- */

/*
 * What may be handed to twai_transmit() AT ALL, checked on every frame.
 *
 * This is deliberately a property of the fake rather than of a test case. A
 * case asserts what its scenario should produce; this asserts what no scenario
 * may ever produce, so it covers the paths nobody thought to write a case for.
 * Same argument as ft_set_step_hook(), one layer lower.
 *
 * SCOPE, and why it stops where it does. The fake checks only what a CAN
 * controller can know: the frame flags, the DLC for the IDs the spec fixes,
 * the two payload bytes that must never carry torque, and whether anything was
 * transmitted at all while the driver is installed listen-only. It does NOT
 * reach into the core for the current mode. The reviewing session asked for
 * "ID in the allowed set for the current mode"; the mode lives a layer above
 * the driver, and a fake that read it would be asserting the core's state
 * against the core. ft_allow_ids() is the seam instead -- the TEST declares
 * what this scenario may put on the wire, and the fake enforces it on every
 * frame. Mode knowledge stays where it belongs and the check still runs
 * everywhere.
 */
int         ft_wire_violations(void);
const char *ft_wire_violation(int i);

/*
 * Restrict the IDs that may reach the driver.
 *
 *   n  > 0   only these IDs may be queued
 *   n == 0   no restriction (the default)
 *   n  < 0   NOTHING may be queued -- spec 3's OBSERVE, where the allowed set
 *            is empty rather than merely narrow
 *
 * The three cases are distinct on purpose. An API where "empty" and "unset"
 * were the same value would make the strictest rule in the spec the one that
 * checks nothing, which is the shape of a check that cannot fail.
 *
 * A frame outside the set is a violation, reported with the caller's label so
 * the failure names the rule rather than the symptom.
 */
void ft_allow_ids(const uint32_t *ids, int n, const char *why);

/*
 * How many frames the controller delivered back to our own receive path
 * because they were queued with self = 1.
 *
 * Non-zero is the loop, observed as behaviour rather than as a flag: the
 * worker really does receive its own transmission here, and really does
 * respond to it, which is what makes the cost legible.
 */
int ft_self_received(void);

/*
 * When the driver last handed a frame to the worker, in virtual time.
 *
 * This is the lower bound on the core's t_rx: gen_inhibit.c reads the clock
 * immediately after twai_receive() returns, so its t_rx is this or a shade
 * later. A probe due at t_rx + offset_us therefore cannot legitimately be
 * queued before this + offset_us, which is what makes the spin testable
 * without the test having to guess when the worker woke up.
 */
int64_t ft_last_rx_time(void);

/*
 * How many frames of `id` the TEST delivered -- ft_deliver() only.
 *
 * Deliberately NOT counting self-received frames. The one property that
 * catches a self-reception loop by its behaviour is "no more responses went
 * out than commands came in", and if the loop's own frames counted as
 * commands it would raise its own ceiling and the check would pass while the
 * queue ran away. This suite has already been fooled four times by a model
 * that erred in the same direction as the defect; this is that trap exactly,
 * so the counter is narrow on purpose.
 */
int ft_delivered_count_id(uint32_t id);

int              ft_sent_count(void);
const ft_frame_t *ft_sent(int i);

/* Frames that actually completed on the "wire", in completion order. */
int              ft_wire_count(void);
const ft_frame_t *ft_wire(int i);

/*
 * HAVE THE FRAME LOGS STOPPED RECORDING? The fake's logs grow as they need to, so
 * today never; this asks because the old fake's held at most SENTMAX entries and
 * then dropped everything after, silently. Any count taken from them is a LOWER BOUND once
 * this is true, so a check that compares a device counter against one of them stops
 * being a check -- and is wrong in a fixed direction, because the device's counter
 * keeps rising while the log's ceiling does not. A long arm must consult this before
 * trusting ft_wire_count_id() or ft_sent_count_id().
 */
bool             ft_logs_saturated(void);

/*
 * Frames waiting in the model's receive queue. A replay needs this to know when the
 * worker has caught up: the worker consumes ONE frame per turn, so a burst delivered at
 * one timestamp needs one turn per frame, and giving it a turn on an EMPTY queue makes
 * it block in twai_receive and burn a whole receive timeout of virtual time.
 */
int              ft_rx_pending(void);

/*
 * Frames delivered while the controller was not receiving -- no driver installed,
 * stopped, or bus-off -- and dropped, as the device drops them. Such a frame never
 * reaches the receive queue, so ft_rx_pending() cannot count it.
 */
int              ft_rx_dropped_off(void);

/*
 * THE TRANSMIT-TIMING CONFIGURATION THIS CASE RAN WITH (spec 12.4, 2026-10-03):
 * default air time, every per-ID override, and how many stalls were armed. Writes a
 * one-line summary into `buf`.
 *
 * It is a HIGH-WATER MARK over everything set since ft_reset(), not the state at the
 * moment of the call. A case that sets an override and clears it again would otherwise
 * report a clean default, which is the misreading the spec row exists to prevent --
 * a load-dependent claim read next to a setting that was not the one in force.
 */
void             ft_timing_config(char *buf, int len);

/* ------------------------------------------------------------- driving --- */

/*
 * Run the worker until it is next blocked in twai_receive(), advancing virtual
 * time by at most `us`. Returns the virtual time now.
 */
int64_t ft_run(int64_t us);

/*
 * While true, ft_run() -- and so a vTaskDelay() on the test thread -- passes
 * virtual time without giving the worker a turn. Cleared by ft_reset().
 */
void ft_hold_worker(bool hold);

/*
 * A hook run at EVERY step boundary -- after each ft_run(), and after each
 * blocking call inside the worker resolves.
 *
 * WHY. tx_ok can never exceed the number of frames that completed on the wire.
 * That is an ALWAYS-property, and checking it only at the end of a case misses
 * a window that opens and closes: the reviewing session reinstated 632af32's
 * completion logic and every case still passed, because the early credit
 * happened at ~8 ms and the counts had agreed again by the time anything
 * looked. A property that holds at the end is not the same as one that always
 * holds.
 */
void ft_set_step_hook(void (*fn)(void));

/*
 * A hook run each time the stock layer starts the timer that lets the stock
 * tasks into the bus (can_stock.c's can_unblock(); its can_block() restarts the
 * timer too, just before it stops it). It runs on the thread that made the
 * call, in the middle of a bring-up, where no step boundary is. Cleared by
 * ft_reset().
 */
void ft_set_timer_hook(void (*fn)(void));

/*
 * Spec 3's wake on a mode change. Read the long note in shim_harness.c before
 * writing a case on these: what is modelled is that the wake LATCHES and
 * reaches the worker, NOT that it shortens a sleep in progress. The latter has
 * no observable consequence in this harness and belongs on the bench.
 */
int ft_wakes_sent(void);
int ft_wakes_misdirected(void);
int ft_wakes_taken_pending(void);

int64_t ft_now(void);
void    ft_start_worker(void);
void    ft_stop_worker(void);

/*
 * Stage the boot reset reason spec 11's `reset_reason` field reports. Set it
 * BEFORE setup(), which is where gen_inhibit_init() latches it, and put it back
 * afterwards -- ft_reset() does not clear it, and shim_harness.c says why.
 */
void    ft_set_reset_reason(esp_reset_reason_t r);

/*
 * Stage the running image's state that esp_ota_get_state_partition() answers
 * (spec 7 condition 10, 9.1). ESP_OTA_IMG_VALID unless set; ft_reset() does not
 * clear it, so a case that changes it puts it back.
 */
void    ft_set_image_state(esp_ota_img_states_t s);

/*
 * The bootloader at 0x0, for the page's boot_sha256 (spec 11, "The page names
 * the bootloader"; mock/bootloader_common.h). ft_set_boot_image() stages what
 * esp_image_get_metadata() answers (meta_err, and image_len by the header) and
 * what the hash call answers (sha_err). ft_reset() stages ESP_OK, 19088 bytes,
 * ESP_OK, and clears the counts. ft_boot_calls() gives how many times each
 * call was made since ft_reset(), and the arguments of the last one.
 */
typedef struct {
    int      meta_calls;
    uint32_t meta_offset, meta_size;
    int      sha_calls;
    uint32_t sha_address, sha_size;
    int      sha_type;
} ft_boot_calls_t;

void    ft_set_boot_image(esp_err_t meta_err, uint32_t image_len,
                          esp_err_t sha_err);
ft_boot_calls_t ft_boot_calls(void);

/*
 * The controller's cumulative error-frame count (spec 7 trip 6), as a target:
 * the driver's count is raised to it now and after every install, where the
 * fake restarts it at 0 as the driver does. So a case that wants a re-arm to
 * start clean sets it back to 0 while the driver is down. A target below a
 * live driver's count stops the run (the fake's count only rises). Not cleared
 * by ft_reset(), for the same reason the reset reason is not: setup() calls
 * ft_reset() first, so a case could not stage it.
 */
void    ft_set_bus_errors(uint32_t n);

/*
 * Trip 6's error events (spec 7, from 2026-12-10, Q58, Q61 and Q64). Each
 * error ft_set_bus_errors() adds is one event: the harness places its
 * interrupt more than W after the previous one. ft_deliver() to a running
 * controller is a receive interrupt at the clock's time, which opens the
 * first-good-frame gate. For the grouping itself:
 *   ft_err_irq_at(t)  one bus-error interrupt at interrupt time t (us),
 *                     raising the driver's raw count by 1; nothing when the
 *                     controller is not running, which raises none;
 *   ft_rx_irq_at(t)   one receive interrupt at t, with no frame queued.
 */
void    ft_err_irq_at(int64_t t_us);
void    ft_rx_irq_at(int64_t t_us);

#endif /* SHIM_HARNESS_H */
