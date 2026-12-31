/*
 * E1 -- the shim's own tests, against a fake TWAI driver.
 *
 * Every case here is a defect that shipped or nearly shipped in the four days
 * to 2026-09-25, and not one of them was visible to ../gen_inhibit_host, which
 * compiles the pure core and none of gen_inhibit.c. That is the argument for
 * this file existing: the host suite's blind spot is not a gap in coverage, it
 * is a whole component.
 *
 * Determinism: virtual time, one runnable thread at a time. See shim_harness.c.
 */
#define _POSIX_C_SOURCE 200809L     /* alarm(), write(): the budget watchdog */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "gen_inhibit_core.h"
#include "gi_sched.h"           /* case 118 */
#include "twai_fake.h"          /* case 117: an early free */

#include "driver/twai.h"
#include "esp_log.h"

#include "can.h"
#include "twai_port.h"
#include "board.h"          /* BOARD_CORE_CAN */

#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static int g_fail;

/*
 * A WALL-CLOCK BUDGET PER CASE, so a hang is a failure rather than a silence.
 *
 * Every other guard here is about virtual time. This one is not: it exists
 * because a case that never finishes produces no output at all, and the only
 * evidence is a process to kill. The budget is absurdly generous -- the whole
 * suite runs in well under a second -- so it cannot fire on a slow machine
 * without something being genuinely stuck.
 */
#define CASE_BUDGET_S 20

/*
 * A case may DECLARE a larger budget, for one reason only: it really does that much
 * work. The default is NOT raised, because it is the hang detector for every other
 * case and one long case is not a reason to blind the other thirty-two. Reset per
 * case, so a declaration cannot leak into the next one.
 */
static int g_case_budget_s = CASE_BUDGET_S;

static time_t g_case_start;
static const char *g_case_name = "";

/*
 * THE BUDGET IS ENFORCED WHILE THE CASE RUNS, not only judged after it.
 *
 * Until 2026-10-20 case_end() compared the elapsed time with the budget, which
 * a case that never returns never reaches: the tester's run of b341e0d under
 * WSL gcc 9.4 sat in case 5 for 17 minutes with the 20 s budget silent. An
 * alarm per case ends the process instead, naming the case, with exit 2 so a
 * run gate sees a verdict rather than a stall. Async-signal-safe calls only.
 */
static void budget_expired(int sig)
{
    static const char a[] = "    FAIL: ";
    static const char b[] = " -- still running at its wall-clock budget, "
                            "so it is hung, not slow; stopping the suite\n";
    (void)sig;
    (void)!write(STDOUT_FILENO, a, sizeof(a) - 1);
    (void)!write(STDOUT_FILENO, g_case_name, strlen(g_case_name));
    (void)!write(STDOUT_FILENO, b, sizeof(b) - 1);
    _exit(2);
}

static void budget_arm(void)
{
    signal(SIGALRM, budget_expired);
    alarm((unsigned)g_case_budget_s);
}

static void case_budget(int seconds, const char *why)
{
    g_case_budget_s = seconds;
    budget_arm();       /* re-armed from here, with the declared budget */
    printf("           budget: %d s -- %s\n", seconds, why);
}

static void case_begin(const char *name)
{
    g_case_name = name;
    g_case_start = time(NULL);
    budget_arm();
    printf("  %s\n", name);
}

/*
 * SPEC 12.4 (2026-10-03): the case declares what transmit timing it ran with. Printed
 * at the END, because a knob set mid-case has to appear even if the case cleared it
 * again -- ft_timing_config() keeps the high-water record for exactly that reason.
 */
static void print_timing_config(void)
{
    char cfg[256];
    ft_timing_config(cfg, (int)sizeof(cfg));
    printf("           timing: %s\n", cfg);
}

static void case_end(void)
{
    alarm(0);
    print_timing_config();
    const double took = difftime(time(NULL), g_case_start);
    /*
     * SAY WHAT IT COST, for anything that cost anything. The budget check below only
     * speaks when it is exceeded, so until now the cost of every case was invisible
     * and a stale figure in the spec ("case 33 costs roughly 55 s of host time",
     * against a measured 13.3 s for the WHOLE suite) could not be noticed by anyone
     * reading the output.
     */
    if (took >= 1.0)
    {
        printf("           took %.0f s of wall clock (budget %d s)\n",
               took, g_case_budget_s);
    }
    if (took > g_case_budget_s)
    {
        printf("    FAIL: %s took %.0f s of wall clock (budget %d s) -- "
               "something is spinning, not merely slow\n",
               g_case_name, took, g_case_budget_s);
        g_fail++;
    }
    g_case_budget_s = CASE_BUDGET_S;
}

#define CHECK(cond, ...)                                                      \
    do {                                                                      \
        if (!(cond)) {                                                        \
            printf("    FAIL: ");                                             \
            printf(__VA_ARGS__);                                              \
            printf("\n          (%s, line %d)\n", #cond, __LINE__);           \
            g_fail++;                                                         \
        }                                                                     \
    } while (0)

/* The JSON is the shim's own report, and several checks are about it. */
static const char *stats(void)
{
    /*
     * BIGGER THAN THE PAGE, deliberately -- 1761 bytes as of the scheduler
     * switchover. At 1600 this window cut the scheduler block off, and every
     * json_u32() of a key inside it returned "absent" while looking exactly like
     * a zero-or-more answer. This is the TEST's view and is not what the device
     * passes; case 26 is what checks the handler's buffer.
     */
    static char buf[4096];
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    return buf;
}

static bool json_has(const char *needle)
{
    return strstr(stats(), needle) != NULL;
}

static uint32_t json_u32(const char *key)
{
    const char *p = strstr(stats(), key);
    if (!p) return 0xFFFFFFFFu;
    p += strlen(key);
    return (uint32_t)strtoul(p, NULL, 10);
}

/*
 * A counter that MUST be on the page. json_u32() returns 0xFFFFFFFF for a key it
 * cannot find, which satisfies every `>=` assertion ever written against it -- so
 * a missing counter reads as a large one and the test passes. Asserting presence
 * separately, with its own message, is the difference between a check and a
 * decoration.
 */
static uint32_t json_need(const char *key)
{
    const uint32_t v = json_u32(key);
    CHECK(v != 0xFFFFFFFFu,
          "the status page has no %s, so every threshold test on it would pass "
          "for the wrong reason", key);
    return v;
}

/* ---------------------------------------------------------- the fixture -- */

static const uint8_t VCM[6] = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };

/* The diag page IDs, for cases that need to know one is in flight. */
static const uint32_t DIAG[] = { 0x7F1, 0x7F2, 0x7F3, 0x7F8 };

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t budget)
{
    ft_deliver(id, d, dlc);
    ft_run(budget);
    /*
     * IF THE FRAME WAS NOT TAKEN, GIVE THE WORKER ONE MORE TURN. It costs no
     * virtual time and it fires only when there is something to fix.
     *
     * WHY, and this one was expensive to find. A turn ends where the worker
     * next yields, which is at the TOP of twai_receive() -- before it looks at
     * the queue. So a turn spent getting from somewhere else to that point
     * takes no frame, and the frame delivered for it waits. That happens once
     * per arm, because the worker is parked in the OFF branch's sleep when a
     * case arms. From then on each turn took one frame while the test
     * delivered one, so the queue never emptied again: every dequeue in every
     * case had exactly one frame behind it.
     *
     * That was invisible until spec 7 condition 9 made the queue depth AT THE
     * DEQUEUE something the device acts on, and then the device could never
     * go live at all -- 31 checks across 18 cases. The model was wrong, not
     * the firmware: on the truck the worker reaches its blocking receive
     * within microseconds of a mode change, which spec 3's wake now
     * guarantees, and the next frame is ~2.4 ms away.
     *
     * A case that builds a backlog with ft_deliver() on purpose is not
     * affected -- this is feed(), one frame at a time.
     */
    if (ft_rx_pending() > 0 && ft_in_receive())
    {
        ft_run(0);
    }
}

/*
 * 0x5A0, THE VCM'S FAILED-START COUNT (spec 6.6, gate condition 11, trip 5;
 * user, 2026-12-15, Q96). Every helper and case that feeds 0x639 feeds one
 * 0x5A0 after it, with no virtual time of its own, so the cases written
 * before condition 11 still go live with their timing unchanged. B5 is
 * g_fail_count; g_fc_quiet withholds the frame (cases 96 to 99). g_fc_dlc is
 * its DLC, 8 but for cases 106 and 107, which send 5: a frame too short to
 * carry B5 keeps 0x5A0 fresh and leaves the latest B5 as it was. setup()
 * resets all three.
 */
static uint8_t g_fail_count;
static bool    g_fc_quiet;
static uint8_t g_fc_dlc = 8;

static void feed_fc(void)
{
    if (g_fc_quiet)
    {
        return;
    }
    uint8_t d[8] = { 0 };
    d[5] = g_fail_count;
    feed(0x5A0, d, g_fc_dlc, 0);
}

/*
 * Keep the whole interlock set alive for `us` of virtual time.
 *
 * WITHOUT THIS A CASE SILENTLY STOPS TESTING. The first version of case 1 fed
 * one 0x051 and then ran 1.6 s of silence to let diag frames go out. The
 * device aborted on bus-loss at 1.015 s, stopped transmitting, and the
 * assertion "tx_ok did not move" passed -- for a reason that had nothing to do
 * with what the case was about. A check that cannot fail is not a check.
 */
static void keep_alive(int64_t us, uint8_t *ctr)
{
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    const int64_t end = ft_now() + us;
    uint8_t cmd[6];
    while (ft_now() < end)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
        feed(0x051, cmd, 6, 10000);
        feed(0x592, KEY, 8, 10000);
        feed(0x440, CONT, 8, 10000);
        feed(0x411, SOC, 8, 10000);
        feed(0x617, FLT, 8, 10000);
        feed(0x639, SHF, 8, 10000); feed_fc();
    }
}

/*
 * PAST THE BMS WAKE GUARD, NOT LIVE (spec 6.2, Q41, 2026-12-08). Called right
 * after an arm from mode 0: to the core the first 0x411 after it is the BMS
 * waking, and no 0x411 counts for 1.5 s. This feeds the key, the contactors,
 * 0x411, 0x617 and (with_shift) 0x639 for 1.6 s and no 0x051, so the gate
 * is held by condition 1 and the case's own stimulus then starts past the guard,
 * with the device not yet live. The case must go on feeding 0x411 within
 * 0.5 s, or the next one is a new wake.
 */
static void past_wake_guard(bool with_shift)
{
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };      /* 50.00 % */
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    const int64_t end = ft_now() + 1600000;
    while (ft_now() < end)
    {
        feed(0x592, KEY, 8, 10000);
        feed(0x440, CONT, 8, 10000);
        feed(0x411, SOC, 8, 10000);
        feed(0x617, FLT, 8, 10000);
        if (with_shift)
        {
            feed(0x639, SHF, 8, 10000); feed_fc();
        }
    }
}

/*
 * Bring the device live: the whole interlock set, with VCM frames, for at least
 * 12 rounds and until the device reads live.
 *
 * "UNTIL LIVE" SINCE 2026-12-08. Spec 6.2's BMS wake guard (Q41): a 0x411
 * counts only from 1.5 s after the BMS wakes, and to the core the first 0x411
 * after an arm from mode 0 is a wake, since nothing is received in mode 0.
 * Twelve 30 ms rounds (0.36 s) no longer reach live. The bound, 100 rounds
 * (3 s), is twice the guard; a case that needs live checks it itself.
 */
static void go_live(void)
{
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };      /* 50.00 % */
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    for (int i = 0; i < 100 && (i < 12 || !json_has("\"inhibit_live\":true")); i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
}

/*
 * THE WIRE INVARIANT, drained rather than polled.
 *
 * The fake checks every frame handed to twai_transmit() and appends a sentence
 * for each violation; this reports the ones not yet reported and counts them as
 * failures. Draining rather than comparing a total means each violation is
 * named once, at the step where it happened, with the virtual time -- and a
 * case that ends early still has its violations reported by teardown().
 */
static int g_wv_reported;

static void drain_wire_violations(void)
{
    while (g_wv_reported < ft_wire_violations())
    {
        printf("    FAIL: at %lld us the driver was handed a frame that must "
               "never reach the wire:\n           %s\n",
               (long long)ft_now(), ft_wire_violation(g_wv_reported));
        g_fail++;
        g_wv_reported++;
    }
}

/*
 * The invariant as a STEP HOOK rather than an end-of-case assertion. See
 * ft_set_step_hook(): 632af32's bug opens a window that closes again, so a
 * check that only runs at the end sees nothing wrong.
 */
/* Shared with check_tx_ok_invariant(): the notice is printed once,
 * not once per worker iteration. */
static bool g_txok_unbounded_warned;

static void invariant_hook(void)
{
    drain_wire_violations();

    /*
     * THE COUNT CEILING IS BOUNDED BY THE FRAME LOGS and the wire ORDER is not, so
     * only the comparison below is skipped once they saturate. See
     * check_tx_ok_invariant(): past SENTMAX the ceiling freezes while tx_ok keeps
     * rising, and this hook then reported a violation on every iteration of the long
     * arm -- 10209 against a frozen 3994. drain_wire_violations() above still runs.
     */
    if (ft_logs_saturated())
    {
        if (!g_txok_unbounded_warned)
        {
            g_txok_unbounded_warned = true;
            printf("    NOTE: the frame logs are full (%d entries), so the tx_ok "
                   "ceiling is a lower bound and that invariant is no longer "
                   "evaluated from here. Counter-based assertions still hold.\n",
                   ft_wire_count());
        }
        return;
    }

    const uint32_t claimed = json_u32("\"tx_ok\":");

    /*
     * tx_ok COUNTS TWO DIFFERENT THINGS, deliberately, and the invariant has to
     * know it. Spec 7 trip 7 made the inhibit frame count only on COMPLETION,
     * because "handed to the driver" is not "on the wire". The RESPOND probe is
     * still counted at QUEUE time: it is a measurement, not a command, so a late
     * one costs a data point rather than a safety property, and keeping it there
     * leaves every timing figure recorded before that change comparable.
     *
     * So the ceiling is "inhibit frames completed, plus probes queued". Using
     * only the first reported every RESPOND probe as a violation, which is how
     * case 14 failed when it was written -- the invariant was right about
     * INHIBIT and simply did not describe RESPOND.
     */
    const int ceiling = ft_wire_count_id(0x051) + ft_sent_count_id(0x7F0);
    if (claimed != 0xFFFFFFFFu && claimed > (uint32_t)ceiling)
    {
        printf("    FAIL: at %lld us tx_ok=%u exceeds the %d frames that can "
               "have been counted (%d inhibit completions + %d probes queued)\n",
               (long long)ft_now(), claimed, ceiling,
               ft_wire_count_id(0x051), ft_sent_count_id(0x7F0));
        g_fail++;
    }
}

/*
 * PORT 0, ONCE PER PROGRAM (spec 3.3, port step 1b): app_main sets it up through
 * gi_wican_register(), which the shim does not compile, before anything arms.
 * twai_port's setup and can_port's registration are start-up calls, so every
 * case shares the one port, as every case shared can.c's state before 1b.
 */
static void port_once(void)
{
    static bool done;
    if (!done)
    {
        gen_inhibit_port_register();
        done = true;
    }
}

/* The bus brought up by some other caller than the worker (spec 8.1 row 13).
 * On two cores twai_port refuses that (T22), unless the caller is on the CAN
 * core. */
static void other_enable(void)
{
    ft_on_can_core(true);
    can_enable();
    ft_on_can_core(false);
}

static void setup(void)
{
    ft_reset();
    ft_deliver_at_count_reset();
    g_wv_reported = 0;
    g_fail_count = 0;
    g_fc_quiet = false;
    g_fc_dlc = 8;
    ft_set_step_hook(invariant_hook);
    ml_clear();
    port_once();
    gen_inhibit_init();     /* the fixed 500K, normal mode (spec 3.2) */
    /*
     * As main.c does once wican_start() has returned (spec 7 condition 10,
     * Q43); cases 75 and 76 leave it out or stage the image instead.
     */
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
}

/* setup() without the radio report: the boot before Wi-Fi has started. */
static void setup_before_radio(void)
{
    ft_reset();
    ft_deliver_at_count_reset();
    g_wv_reported = 0;
    g_fail_count = 0;
    g_fc_quiet = false;
    g_fc_dlc = 8;
    ft_set_step_hook(invariant_hook);
    ml_clear();
    port_once();
    gen_inhibit_init();
    ft_start_worker();
    ft_run(1000);
}

/*
 * THE INVARIANT EVERY CASE IS CHECKED AGAINST, whatever else it is about.
 *
 * tx_ok means "frames that completed on the wire" (spec 7 trip 7). So it can
 * never exceed the number of 0x051 frames the driver actually completed. Every
 * mis-crediting bug this component has had -- a diag frame's latched
 * TWAI_ALERT_TX_SUCCESS credited to an inhibit, a late completion carried to
 * the next frame, a queue-time credit -- violates exactly this, whatever the
 * mechanism.
 *
 * Stating it this way rather than replaying the historical code is deliberate.
 * A case that reproduces one defect's exact shape passes the moment the shape
 * changes; this one fails for any future way of getting the same thing wrong.
 */
/*
 * THE SUITE'S ALWAYS-PROPERTY: tx_ok can never exceed the frames that actually went.
 *
 * IT IS BOUNDED BY THE FRAME LOGS, and past SENTMAX those stop recording silently --
 * so the ceiling freezes while tx_ok keeps rising and the check reports a violation
 * that did not happen. The long-arm case (32) hit exactly that: tx_ok 10209 against a
 * frozen ceiling of 3994, reported from the step hook on every iteration. A confident
 * false failure is the most expensive kind here, because the natural response is to go
 * looking in the firmware.
 *
 * So it stops asserting once the logs saturate, and SAYS SO ONCE. It does not go
 * quiet: a check that can no longer be evaluated has to announce that, or its silence
 * reads as evidence that it held.
 */
static void check_tx_ok_invariant(const char *where)
{
    if (ft_logs_saturated())
    {
        if (!g_txok_unbounded_warned)
        {
            g_txok_unbounded_warned = true;
            printf("    NOTE: %s: the frame logs are full (%d entries), so the "
                   "tx_ok ceiling is a lower bound and this invariant is no longer "
                   "evaluated. Counter-based assertions still hold.\n",
                   where, ft_wire_count());
        }
        return;
    }
    const uint32_t claimed = json_u32("\"tx_ok\":");
    const int on_wire = ft_wire_count_id(0x051) + ft_sent_count_id(0x7F0);
    CHECK(claimed <= (uint32_t)on_wire,
          "%s: tx_ok=%u but only %d frames can have been counted",
          where, claimed, on_wire);
}

static void teardown(void)
{
    /*
     * BEFORE the mode change, so that a violation belonging to the case is
     * reported against the case rather than against the shutdown.
     */
    drain_wire_violations();

    /*
     * NO MORE RESPONSES WENT OUT THAN COMMANDS CAME IN, checked in every case.
     *
     * The inhibit frame is reactive: spec 4 emits one in answer to a received
     * 0x051 and never on its own schedule, so the count queued can never exceed
     * the count delivered. Stating it as a count is what catches a
     * self-reception loop BY ITS BEHAVIOUR rather than by the flag that caused
     * it -- with self = 1 the worker answers its own frame, which it then
     * receives and answers again, and this ratio runs away whatever set the
     * bit. ft_delivered_count_id() counts only what the test delivered, so the
     * loop cannot raise its own ceiling.
     */
    const int out = ft_sent_count_id(0x051);
    const int in  = ft_delivered_count_id(0x051);
    CHECK(out <= in,
          "%d inhibit frames were queued in answer to %d commands -- the "
          "inhibit is reactive, so something is generating frames of its own",
          out, in);
    CHECK(ft_self_received() == 0,
          "the controller delivered %d of our own frames back to us: on this "
          "bus our 0x051 is indistinguishable from the VCM's, so receiving it "
          "means answering it", ft_self_received());

    /*
     * Spec 3: OFF is off. Nothing may reach the bus after this, diag pages
     * included -- the device is not merely not-inhibiting, it is not talking.
     * Declared here rather than in a case of its own so that EVERY case ends
     * by asserting it, which is the only way it covers the paths no case walks.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_allow_ids(NULL, -1, "OFF puts nothing at all on the bus (spec 3)");
    /*
     * ONE FRAME, TO GET THE WORKER OUT OF twai_receive() AND ROUND TO THE TOP
     * OF ITS LOOP, so that the bus release this mode change asked for happens
     * in THIS case.
     *
     * Without it the release leaked into the next case. The worker is blocked
     * in the receive for up to GEN_INHIBIT_RX_TIMEOUT_MS (200 ms), which spec
     * 3's wake deliberately cannot interrupt, so the 100 ms below never got it
     * to the mode check; ft_stop_worker() killed it with s_release_bus still
     * set, and ft_reset() cannot clear a firmware static. The flag then fired
     * in the next case -- on case 6 one line after it had armed, uninstalling
     * the driver underneath it and turning the rest of the case into
     * ESP_ERR_INVALID_STATE.
     *
     * A frame rather than a longer grant: this does not depend on the receive
     * timeout's value, and an arithmetic fix against that timeout broke the
     * spec 8 quiesce handshake in case 10.
     *
     * An unused ID, so no gate or trip reads it, and the device is OFF in any
     * case -- the ft_allow_ids(NULL) check above still holds for everything
     * that follows.
     */
    {
        static const uint8_t PAD[8] = { 0 };
        ft_deliver(0x7FF, PAD, 8);
        ft_run(1000);
    }
    ft_run(100000);
    /*
     * AND THEN UNTIL PORT 0 IS DOWN. Since 2026-12-08 the release waits up to
     * 1 ms for a frame on the wire (spec 8.1 rows 6 and 7, F5), polling every
     * 2 us, and each of the ROM's busy waits is a turn back to the test here
     * (twai_fake's wait hook). One ft_run() is one turn, so a release that
     * meets a frame on the wire (case 9's 600 ms air time) took more turns
     * than the two above, and ft_stop_worker() stopped the worker mid-wait,
     * past s_release_bus, with the driver still up for the next case. The
     * bound is far above the 500 polls the wait can take.
     */
    for (int i = 0; i < 2000 && can_is_enabled(); i++)
    {
        ft_run(10);
    }
    CHECK(!can_is_enabled(),
          "port 0 was still up after the release in mode 0 (spec 8.1 row 6)");
    drain_wire_violations();
    /*
     * SPEC 8, CHECKED IN EVERY CASE. The driver must never be torn down while a
     * thread is inside twai_receive() -- on the device that frees the memory the
     * blocked call is using, and gen_inhibit_quiesce() exists to make it
     * impossible. The model cannot crash, so the fake counts the violations
     * instead; see ft_unsafe_teardowns(). Removing the quiesce wait left this
     * suite green until the fake learned to watch for it.
     */
    CHECK(ft_unsafe_teardowns() == 0,
          "%d teardown(s) happened while a thread was inside twai_receive() -- "
          "the spec 8 handshake did not hold", ft_unsafe_teardowns());
    ft_stop_worker();
}

/* ---------------------------------------------------------------- cases -- */

/*
 * CASE 1 -- a diag frame completes while an inhibit is in flight.
 *
 * THE SHIPPED BUG (dc571cb). Alerts are latched bits shared by every frame.
 * The shim read them only after queueing an inhibit and credited whatever was
 * pending, so a diag frame's TWAI_ALERT_TX_SUCCESS completed an inhibit that
 * had not been sent -- masking exactly the "inhibit queued behind a diag
 * frame" case spec 7 trip 7 exists to catch.
 */
static void case_diag_completion_not_credited(void)
{
    case_begin("case 1: a diag frame's completion must not credit an inhibit");
    setup();
    go_live();

    const uint32_t tx_before = json_u32("\"tx_ok\":");
    const int wire_before = ft_wire_count_id(0x051);

    /*
     * The next INHIBIT frame never completes -- stalled by ID, because
     * ft_stall_next() marks whichever frame is queued next and gi_tick() may
     * emit a diag page first. The first version of this case stalled the diag
     * by accident and proved nothing.
     */
    ft_stall_id(0x051, 1);

    /* The bus stays alive, so the device stays live and keeps deciding. */
    uint8_t ctr = 0x0C;
    keep_alive(1500000, &ctr);

    /*
     * The guard first: if the stall did not take, everything below is true for
     * the wrong reason. Note what CANNOT be asserted here -- that a diag frame
     * completed during the window. The controller has ONE transmit buffer and
     * the driver queues FIFO, so a stalled frame at the head blocks everything
     * behind it including the diag. An earlier version of this case demanded a
     * diag completion and failed, correctly: it was describing something the
     * hardware cannot do.
     */
    /*
     * RE-POINTED 2026-09-27 with the transmit scheduler, and the case's PURPOSE is
     * unchanged: a diag frame's completion must not credit an inhibit.
     *
     * What changed is what a stall does. It used to wedge the transmit path -- the
     * stalled frame sat at the head of the driver's FIFO for ever and nothing behind
     * it could go out -- so the case could assert that NOTHING reached the wire and
     * tx_ok never moved. Spec 5.2 item 5 replaces that: the stalled frame is
     * WITHDRAWN at the VCM's next 0x051, counted as a skip, and the next command is
     * answered normally.
     *
     * So the stall is now a skip, and the property that matters is stated directly
     * instead of via a frozen counter: tx_ok moves by EXACTLY the number of inhibit
     * frames that reached the wire. The stalled one did not reach it and must not be
     * credited, whatever completed in the controller -- which is the item 5 hazard
     * the 2026-09-27 measurement found on hardware, where an aborted frame is
     * reported identically to a transmitted one.
     *
     * WHAT THIS CASE STOPPED COVERING: "a stall wedges the transmit path". It cannot,
     * by design. The withdraw-and-skip behaviour is covered here and in
     * test/gen_inhibit_sched's "D1: a queued inhibit is purged at the deadline" and
     * "R8: a withdrawn HELD inhibit never comes back".
     */
    CHECK(json_u32("\"skipped\":") >= 1,
          "the stalled inhibit was not withdrawn and counted as a skip: %s",
          stats());

    const uint32_t tx_after = json_u32("\"tx_ok\":");
    const int wire_delta = ft_wire_count_id(0x051) - wire_before;
    CHECK((int)(tx_after - tx_before) == wire_delta,
          "tx_ok moved by %d while %d inhibit frames reached the wire -- a frame "
          "that never went out has been credited, which is the spec 5.2 item 5 "
          "hazard: %s",
          (int)(tx_after - tx_before), wire_delta, stats());
    check_tx_ok_invariant("case 1");
    teardown();
    case_end();
}

/*
 * CASE 2 -- a late completion must not credit the NEXT inhibit.
 *
 * Left unfixed this is self-sustaining: every frame is credited by its
 * predecessor's latched alert, TX_LATE can never fire again, and the response
 * histogram silently reverts to measuring queue time.
 */
static void case_late_completion_not_carried(void)
{
    case_begin("case 2: a late completion must not credit the next inhibit");
    setup();
    go_live();

    /* A very slow controller: completion takes longer than a VCM gap. */
    ft_set_air_time(30000);
    uint8_t cmd[6];
    for (int i = 0; i < 3; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(0x0C + i);
        feed(0x051, cmd, 6, 20000);
    }
    ft_run(200000);

    /*
     * Whatever the outcome, tx_ok may never exceed the number of frames that
     * actually completed on the wire. That is the invariant the latched-alert
     * bug broke, and it holds however the timing falls.
     */
    int completed = 0;
    for (int i = 0; i < ft_wire_count(); i++)
    {
        if (ft_wire(i)->id == 0x051) completed++;
    }
    CHECK(json_u32("\"tx_ok\":") <= (uint32_t)completed,
          "tx_ok=%u but only %d inhibit frames completed on the wire",
          json_u32("\"tx_ok\":"), completed);
    check_tx_ok_invariant("case 2");
    teardown();
    case_end();
}

/*
 * CASE 3 -- a completion later than any bounded read must still be seen.
 *
 * dc571cb waited 1 ms for the alert. A completion at 1.2 ms on a loaded bus
 * went unobserved, leaving the frame pending and producing a FALSE TX_LATE on
 * a frame that had finished in good time. The fix polls every loop iteration
 * instead, so there is no window to fall outside.
 */
static void case_slow_completion_is_not_late(void)
{
    case_begin("case 3: a completion at 1.2 ms is observed, not called late");
    setup();
    go_live();

    ft_set_air_time(1200);          /* later than the old 1 ms read */
    uint8_t cmd[6];
    for (int i = 0; i < 4; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(0x0C + i);
        feed(0x051, cmd, 6, 3970);  /* the VCM's tightest observed gap */
    }
    ft_run(50000);

    CHECK(!json_has("still unsent when the VCM's next 0x051 arrived"),
          "a frame completing at 1.2 ms was reported as having lost the "
          "counter race");
    check_tx_ok_invariant("case 3");
    teardown();
    case_end();
}

/*
 * CASE 4 -- a diag frame already in the buffer when the inhibit is queued.
 *
 * The diag-first ordering, which 632af32's pre-queue drain could not see
 * because the diag had not completed yet. It is the likelier order on the
 * truck: the diag IDs are the lowest priority on the bus, so one waits for an
 * idle gap while the inhibit queues behind it. This is what forced the move to
 * msgs_to_tx == 0.
 */
static void case_inhibit_behind_diag(void)
{
    case_begin("case 4: an inhibit queued behind an unfinished foreign frame");
    setup();
    go_live();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };

    /*
     * THE ORDERING HAS TO BE BUILT, NOT HOPED FOR, and the first version of
     * this case hoped. It set an 8 ms air time, fed one 0x051 and trusted that
     * a diag page happened to be in the buffer -- so when the reviewing session
     * reinstated 632af32's alert-based completion, this case stayed green. The
     * core's diag deferral means a diag is queued only while NOTHING of ours is
     * outstanding, so the diag-first order has to be constructed deliberately:
     *
     *   1. a long air time, so whatever is queued stays in flight;
     *   2. hold the interlocks up WITHOUT 0x051 until a diag page is queued;
     *   3. only then feed the 0x051, which queues the inhibit behind it.
     *
     * When the diag completes it latches TWAI_ALERT_TX_SUCCESS, and that is the
     * bit 632af32 credited to the inhibit -- which is still in flight.
     */
    /*
     * NO TIMING TO TUNE. Earlier versions of this case tried to arrange for the
     * diag to complete inside a window while the inhibit was in flight, and it
     * took four attempts -- each one a plausible-looking arrangement that let
     * the alert-based mutation survive, and one of which broke again the moment
     * the fake's receive model was made faithful. A case whose sensitivity
     * depends on three durations lining up is a case that will silently stop
     * testing.
     *
     * So: the inhibit is STALLED -- it never completes, whatever the clock does
     * -- while the diag ahead of it completes normally. The diag's
     * TWAI_ALERT_TX_SUCCESS is then latched with our frame demonstrably
     * unsent, which is the whole condition, and it holds for any air time.
     */
    ft_set_air_time(200000);     /* the diag stays in flight for 200 ms */
    ft_stall_id(0x051, 1);       /* ours never completes, whatever the clock does */

    /*
     * ONE FRAME PER STEP, checking after each, so the 0x051 goes in within a
     * single step of the diag being queued.
     *
     * The previous version fed five interlock signals per pass and only then
     * looked, so up to 100 ms of virtual time elapsed between the diag being
     * queued and the 0x051 arriving -- longer than the diag's own 30 ms air
     * time. The diag had therefore already completed and the per-iteration
     * poll had consumed its alert, leaving nothing to mis-credit. That is the
     * third reason the alert-based mutation survived this case, and each time
     * the failure looked like the firmware being right.
     */
    (void)KEY; (void)CONT; (void)SOC; (void)FLT; (void)SHF;

    /*
     * THE VEHICLE CHANGED ON 2026-09-26, and the reason is that the firmware
     * got better.
     *
     * This case used to hold the interlocks up without 0x051 until a diag page
     * happened to be queued, then feed the 0x051 so the inhibit went in behind
     * it. Spec 5.1 item 4 makes that ordering IMPOSSIBLE while live: a diag page
     * is now queued only in the millisecond after an inhibit completes, which is
     * when the VCM's next 0x051 is at least 3.97 ms away. The old construction
     * ran for 900 ms, never saw a diag, and aborted on bus-loss -- correctly,
     * and while proving nothing.
     *
     * A FOREIGN FRAME IS THE BETTER VEHICLE ANYWAY, and it is the purer form of
     * the same hazard. TWAI_ALERT_TX_SUCCESS is a latched bit shared by every
     * frame the controller sends, including frames this component never emitted
     * -- another task's can_send(), which is what spec 3.2 refuses while armed.
     * If a foreign frame's completion can credit our outstanding inhibit, the
     * attribution is
     * broken in the most general way there is, and a diag page was only ever a
     * convenient instance of it.
     *
     * So: a foreign frame occupies the single TX buffer, our inhibit is queued
     * behind it and stalled so it cannot complete, and the foreign frame's
     * alert latches with ours demonstrably unsent. Same condition, no dependence
     * on diag scheduling, and it keeps tx_queued_behind measurable -- which
     * mutation N2 exists to check.
     */
    static const uint8_t FOREIGN[8] = { 0xDE, 0xAD, 0xBE, 0xEF, 0, 0, 0, 0 };
    CHECK(ft_foreign_transmit(0x123, FOREIGN, 8),
          "the foreign frame was not accepted, so nothing occupies the TX "
          "buffer and this case proves nothing");
    CHECK(ft_wire_count_id(0x123) == 0,
          "the foreign frame completed before the 0x051 was fed, so its alert "
          "was consumed while nothing of ours was outstanding");

    const uint32_t before = json_u32("\"tx_ok\":");
    const int wire_before = ft_wire_count_id(0x051);

    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = 0x0C;
    feed(0x051, cmd, 6, 1000);      /* queues BEHIND the in-flight foreign frame */

    /*
     * Let the foreign frame complete -- latching its alert -- with our frame
     * stalled behind it. The step hook watches the invariant throughout; these
     * check the same thing where it matters.
     */
    ft_run(500000);
    CHECK(ft_wire_count_id(0x051) == wire_before,
          "the stall did not take: our frame completed, so the diag's "
          "completion was not observed while ours was outstanding");
    CHECK(json_u32("\"tx_ok\":") == before,
          "tx_ok moved %u -> %u on a FOREIGN frame's completion while our frame "
          "was still queued behind it", before, json_u32("\"tx_ok\":"));
    /*
     * INVERTED 2026-09-27 with the transmit scheduler, and the inversion is the point
     * rather than a concession.
     *
     * This used to require tx_queued_behind > 0. Spec 5's hazard was an inhibit going
     * into the controller BEHIND something of ours that had not finished, and a silent
     * zero would have read as "hazard absent" -- the worst way for a measurement to
     * fail. Spec 5.2 item 3 makes that state unreachable: at most one frame is handed
     * to the driver at a time. So the counter is now STRUCTURALLY ZERO, and a non-zero
     * value would mean the scheduler had handed over a second frame.
     *
     * The same stimulus therefore pins the opposite fact, and item 10's full-replay
     * case checks the same property on hardware.
     *
     * WHAT THIS CASE STOPPED COVERING: that the hazard is measurable. It is no longer
     * producible, which is better than measured. That the inhibit really does go
     * first is covered by test/gen_inhibit_sched's "preempt: telemetry awaiting,
     * inhibit wins".
     */
    CHECK(json_u32("\"tx_queued_behind\":") == 0,
          "tx_queued_behind is %u: the scheduler handed over a second frame while "
          "one was still in the controller, which spec 5.2 item 3 forbids",
          json_u32("\"tx_queued_behind\":"));

    ft_run(600000);
    check_tx_ok_invariant("case 4");
    teardown();
    case_end();
}

/*
 * CASE 5 -- another task must not be able to queue behind the inhibit.
 *
 * Spec 3.2 (A3), and a correctness requirement for trip 7: msgs_to_tx == 0
 * proves OUR frame completed only because nothing else can be queued behind
 * it. can_send() must refuse while the inhibitor owns the bus, and must say so
 * rather than dropping the frame silently.
 */
static void case_foreign_transmit_refused(void)
{
    case_begin("case 5: can_send() refuses while the inhibitor owns the bus");
    setup();
    go_live();

    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = 0x051;
    m.data_length_code = 6;
    m.data[1] = 0x34;               /* a NON-ZERO torque, which is the point */
    m.data[2] = 0x92;

    const int sent_before = ft_sent_count();
    const uint32_t refused_before = json_u32("\"refused_can_send\":");
    const esp_err_t err = can_send(&m, 0);

    CHECK(err != ESP_OK, "can_send() accepted a frame while the inhibitor "
                         "owned the bus");
    CHECK(ft_sent_count() == sent_before,
          "a foreign frame reached the driver: %d -> %d",
          sent_before, ft_sent_count());
    CHECK(ml_count("can_send refused") > 0,
          "the refusal was not logged (spec 3.2 requires it)");
    /*
     * AND COUNTED (spec 3.2 + 11, user 2026-10-12). The log above is what the
     * spec used to require and it records nothing on a truck unit, where
     * every log is muted after boot -- which is why the counter replaced it.
     * The log assertion stays because the log is still there.
     */
    CHECK(json_u32("\"refused_can_send\":") == refused_before + 1,
          "refused_can_send reads %u after one refused attempt, expected %u: "
          "%s", json_u32("\"refused_can_send\":"), refused_before + 1,
          stats());
    teardown();
    case_end();
}

/*
 * CASE 6 -- a self-imposed OFF names itself (spec 7, 8, 11).
 *
 * In OFF the worker stops receiving, so the state cannot clear itself and no
 * diag goes out: without a reason it is indistinguishable from a disarm
 * somebody asked for, which is the wrong thing for a human deciding whether to
 * re-arm or go and look at the wiring.
 */
static void case_self_off_names_itself(void)
{
    case_begin("case 6: a self-imposed OFF says why");
    setup();
    go_live();

    CHECK(json_has("\"self_off\":\"\""),
          "self_off was already set on a healthy device: %s", stats());

    /* The driver goes out from under the worker. */
    ft_rx_error_next(40);
    for (int i = 0; i < 60; i++) ft_run(200000);

    CHECK(json_has("receive errors"),
          "the receive-error self-disarm did not name itself: %s", stats());
    /* Spec 8.1 row 7: IDLE, and the bus given back. */
    CHECK(json_has("\"worker\":\"idle\"") && !can_is_enabled(),
          "row 7: the self-off did not leave the worker idle with the bus "
          "released: %s", stats());

    /* Arming again answers the question, so the reason must clear. */
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(10000);
    CHECK(json_has("\"self_off\":\"\""),
          "self_off survived a re-arm and now describes a previous OFF: %s",
          stats());
    teardown();
    case_end();
}

/*
 * CASE 7 -- PASSIVE puts no 0x051 on the wire, through the real transmit path.
 *
 * passive_diff.py proves this about the CORE's emit list. This proves it about
 * the driver: whatever the core emitted, nothing with the VCM's ID reached
 * twai_transmit().
 */
static void case_passive_emits_nothing(void)
{
    case_begin("case 7: PASSIVE reaches the driver with no 0x051");
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    /*
     * Spec 3.1: PASSIVE decides everything and transmits none of it. The diag
     * pages still go out -- that is what makes it useful as a shadow mode --
     * so the allowed set is the diag IDs and nothing else.
     *
     * The loop below already counts 0x051 leaks, which is the property this
     * case is named for. Declaring the set as well covers what the loop does
     * not look at: a frame on some OTHER id, emitted from a path this
     * scenario happens not to walk, at a moment nothing is counting.
     */
    /*
     * 0x7F9 too: it is a diag page (spec 10). The case ran 0.6 s until
     * 2026-12-08, too short for its turn in the rotation; with the BMS wake
     * guard (spec 6.2, Q41) it runs 2.4 s, and the page goes out.
     */
    static const uint32_t passive_ok[] = { 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
    ft_allow_ids(passive_ok, (int)(sizeof(passive_ok) / sizeof(passive_ok[0])),
                 "PASSIVE decides everything and transmits none of it "
                 "(spec 3.1) -- only the diag pages may go out");

    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    past_wake_guard(true);
    for (int i = 0; i < 20; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    int leaked = 0;
    for (int i = 0; i < ft_sent_count(); i++)
    {
        if (ft_sent(i)->id == 0x051) leaked++;
    }
    CHECK(leaked == 0, "PASSIVE queued %d 0x051 frames into the driver", leaked);
    CHECK(json_u32("\"would_tx\":") > 0,
          "PASSIVE counted no would-transmits, so it never went live and this "
          "case proved nothing: %s", stats());
    CHECK(json_u32("\"emit_refused\":") == 0,
          "the emit() tripwire fired: a code path tried to transmit a real "
          "0x051 from PASSIVE");
    check_tx_ok_invariant("case 7");
    teardown();
    case_end();
}


/*
 * CASE 8 -- the next 0x051 lands while the inhibit is still behind the diag.
 *
 * Case 4 proves the inhibit is not credited early. This proves the other half:
 * what the early credit MASKS. If the inhibit is credited when the diag
 * completes, the frame is no longer outstanding and TX_LATE cannot fire -- so
 * the device believes it inhibited a slot in which the VCM's torque is what the
 * inverter acted on. The reviewing session noted that case 4 never let a second
 * 0x051 arrive, so it never exercised the consequence.
 */
static void case_late_behind_diag_counted(void)
{
    case_begin("case 8: the VCM's next 0x051 arrives with ours still queued "
               "-- counted, NOT a trip (spec 7 trip 7, amended)");
    setup();
    go_live();

    /*
     * TWO 0x051 FRAMES 1 ms APART, with 50 ms of air time. keep_alive() is no
     * use here: it interleaves the other interlock signals, each advancing
     * virtual time, so 100 ms passes between consecutive 0x051 frames and any
     * plausible air time completes in the gap. Two attempts failed that way --
     * 9 ms and then 45 ms of air time -- each reporting a firmware defect while
     * the firmware was right. The condition has to be built, not hoped for.
     */
    ft_set_air_time(50000);
    uint8_t cmd[6];
    for (int i = 0; i < 2; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(0x0C + i);
        feed(0x051, cmd, 6, 1000);      /* 1 ms apart, 50 ms to complete */
    }
    ft_run(5000);

    /*
     * AMENDED 2026-09-27 with spec 7 trip 7. This used to require a TX_LATE trip
     * here. It must NOT trip now: the scheduler withdraws such a frame and reports
     * a skip, and only three within one second end the inhibit. This shim drives
     * gen_inhibit.c, which is not yet wired to the scheduler, so nothing here
     * produces a skip -- and the correct behaviour of the code as it stands is no
     * trip at all.
     *
     * What the shim CAN still see of the hazard is tx_queued_behind, the count
     * spec 5 keeps for exactly this condition, and it is asserted instead of the
     * trip. The consequence this case used to cover -- an early credit making the
     * frame look complete -- now lives in the scheduler's cases and returns here
     * as a 5.2 item 10 preemption case once the scheduler is wired in.
     */
    CHECK(!json_has("still unsent when the VCM's next 0x051 arrived"),
          "the retired TX_LATE trip fired; a late frame is a skip now "
          "(spec 7 trip 7, amended): %s", stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "a frame outstanding at the next 0x051 must not latch an abort on its "
          "own: %s", stats());
    /*
     * AMENDED AGAIN 2026-09-27, after the switchover. The first amendment asserted
     * tx_queued_behind == 1, which was right while dispatch_emits() still handed
     * frames to the driver itself. The scheduler makes that impossible (item 3), so
     * the honest assertion is that the frame was WITHDRAWN and counted as a skip --
     * the behaviour spec 5.2 item 5 specifies for exactly this stimulus.
     */
    CHECK(json_u32("\"tx_queued_behind\":") == 0,
          "tx_queued_behind is %u; item 3 permits one frame in the controller: %s",
          json_u32("\"tx_queued_behind\":"), stats());
    CHECK(json_u32("\"skipped\":") >= 1,
          "the outstanding inhibit was not withdrawn and counted as a skip at the "
          "VCM's next 0x051: %s", stats());
    check_tx_ok_invariant("case 8");
    teardown();
    case_end();
}

/*
 * CASE 9 -- the diag page waits while an inhibit is outstanding.
 *
 * Nothing asserted this before, so removing the core's deferral survived as a
 * mutation. It matters twice: spec 10 (the lowest-priority diag frames must not
 * delay the inhibit) and, since completion is msgs_to_tx == 0, a diag queued
 * BEHIND the inhibit would hold the count above zero after ours had gone and
 * produce a false TX_LATE on a slow bus.
 */
static void case_diag_defers_to_pending(void)
{
    case_begin("case 9: no diag frame is queued while an inhibit is outstanding");
    setup();
    go_live();

    /*
     * Stall our frame at the head, then hold the OTHER interlocks up without
     * any further 0x051, so the frame stays outstanding while diag falls due
     * at 300 ms.
     *
     * NO MORE 0x051, and that is the whole shape of the case. The first version
     * used keep_alive(), which kept feeding 0x051 -- the next one tripped
     * TX_LATE, that cleared tx_pending, and the five diag frames it then
     * counted were all queued AFTER the abort, when deferring was neither
     * required nor happening. The window has to be bounded by the abort, not
     * span it.
     *
     * 400 ms: past the 300 ms diag period and inside the 500 ms freshness
     * window, so the bus-loss trip has not fired either.
     */
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };

    /*
     * A LONG AIR TIME, NOT ft_stall_id(), and the difference is the whole case.
     *
     * This used to call ft_stall_id(0x051, 1) and feed one frame, and the
     * precondition check added below showed the result: 11 queued, 11 completed,
     * nothing ever outstanding. The case passed for four weeks while exercising
     * nothing, which is why the reviewing session found M2 -- the core's
     * deferral deleted -- surviving the entire suite.
     *
     * Case 8 already recorded the mechanism that works and the reason: the
     * interlock feeding below advances virtual time by 100 ms per round, so any
     * short air time completes in the gap. 600 ms exceeds the 400 ms window, so
     * the frame is still at the head when the window ends.
     */
    ft_set_air_time(600000);
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = 0x0C;
    feed(0x051, cmd, 6, 5000);

    /*
     * GIVE THE WORKER A TICK TO DISPATCH before sampling anything. The feed
     * above advances 5 ms, which does not always get the worker as far as
     * twai_transmit() -- the frame is accepted by the core and counted in its
     * `response` histogram while no queue attempt has been made yet, so a
     * precondition sampled here reads "nothing outstanding" for a frame that is
     * about to be queued. With the 600 ms air time above it stays outstanding
     * once it is queued, so waiting costs nothing.
     */
    ft_run(20000);

    const int q_before = ft_sent_count();

    /*
     * THE PRECONDITION, CHECKED RATHER THAN DESCRIBED. Everything above is
     * arranged so an inhibit frame is sitting at the head of the queue,
     * uncompleted, while diag falls due -- and until 2026-09-26 nothing here
     * confirmed that it was. If the frame is not outstanding, "no diag was
     * queued" is true for an uninteresting reason and the case passes without
     * exercising the rule. That is the shape the reviewing session found M2
     * surviving through.
     */
    CHECK(ft_sent_count_id(0x051) > ft_wire_count_id(0x051),
          "no inhibit is outstanding (%d queued, %d completed), so the "
          "deferral has nothing to defer to and this case proves nothing",
          ft_sent_count_id(0x051), ft_wire_count_id(0x051));

    const int64_t end = ft_now() + 400000;
    while (ft_now() < end)
    {
        feed(0x592, KEY, 8, 20000);
        feed(0x440, CONT, 8, 20000);
        feed(0x411, SOC, 8, 20000);
        feed(0x617, FLT, 8, 20000);
        feed(0x639, SHF, 8, 20000); feed_fc();
    }

    int diag_queued = 0;
    for (int i = q_before; i < ft_sent_count(); i++)
    {
        const uint32_t id = ft_sent(i)->id;
        if (id == 0x7F1 || id == 0x7F2 || id == 0x7F3 || id == 0x7F8) diag_queued++;
    }
    /* The guard: if nothing was outstanding there was nothing to defer to. */
    CHECK(json_has("\"abort_reason\":\"\""),
          "the device aborted during the window, so the deferral was not what "
          "was being tested: %s", stats());
    CHECK(diag_queued == 0,
          "%d diag frames were queued while an inhibit was outstanding -- spec "
          "10, and they would hold msgs_to_tx above zero after ours had gone",
          diag_queued);
    teardown();
    case_end();
}

/*
 * CASE 10 -- a forced quiesce names itself (spec 8, 11).
 *
 * Case 6 drives only the receive-error path, so removing the quiesce reason
 * survived as a mutation. can_disable() from another task is the realistic
 * trigger after A3 -- the inhibitor's own HTTP setter switching modes with the
 * bus up -- and it forces mode OFF, in which the worker stops receiving and
 * nothing more goes out on the wire.
 */
static void case_quiesce_names_itself(void)
{
    case_begin("case 10: a forced quiesce says why");
    setup();
    go_live();

    CHECK(json_has("\"self_off\":\"\""),
          "self_off was set on a healthy armed device: %s", stats());

    /* Another task takes the bus down. can_disable() quiesces us first. */
    can_disable();
    ft_run(10000);

    CHECK(json_has("forced quiesce"),
          "a forced quiesce did not name itself: %s", stats());
    teardown();
    case_end();
}


/*
 * CASE 11 -- OBSERVE must be hardware listen-only (spec 3, spec 13 item 1).
 *
 * The TWAI API exposes no read-back of the controller's mode, so what
 * gen_inhibit.c checks is the value handed to twai_driver_install() -- and the
 * fake records exactly that. The hardware test (12.4: the WiCAN must be the
 * only possible ACKer) is still needed and this does not replace it; what this
 * catches is the forcing LOGIC being wrong, which is host-testable and was not
 * tested.
 */
static void case_observe_is_listen_only(void)
{
    case_begin("case 11: OBSERVE installs the driver listen-only");
    setup();

    /*
     * Spec 3: OBSERVE is hardware listen-only, so the allowed set is EMPTY --
     * not "no 0x051", nothing at all, diag pages included. The fake enforces
     * it on every frame, which covers the paths this case does not walk.
     */
    ft_allow_ids(NULL, -1, "OBSERVE is hardware listen-only and may queue "
                           "nothing at all");

    gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    ft_run(50000);
    CHECK(ft_installed_mode() == (int)TWAI_MODE_LISTEN_ONLY,
          "OBSERVE installed the driver in mode %d, not listen-only (%d)",
          ft_installed_mode(), (int)TWAI_MODE_LISTEN_ONLY);

    /* And nothing may be queued: in listen-only even diag cannot go out. */
    const int n = ft_sent_count();
    uint8_t cmd[6];
    for (int i = 0; i < 10; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)i;
        feed(0x051, cmd, 6, 20000);
    }
    CHECK(ft_sent_count() == n,
          "OBSERVE queued %d frames into the driver", ft_sent_count() - n);

    /* Leaving OBSERVE must restore a transmitting mode -- and may transmit. */
    ft_allow_ids(NULL, 0, "");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(50000);
    CHECK(ft_installed_mode() == (int)TWAI_MODE_NORMAL,
          "leaving OBSERVE left the driver in mode %d, not normal",
          ft_installed_mode());
    teardown();
    case_end();
}

/*
 * CASE 12 -- the probe offset limit (spec 3, spec 12.4).
 *
 * A probe later than the VCM's next 0x051 makes the measurement meaningless,
 * so anything above 4000 us is refused. The cap is above the shortest gap,
 * 3.97 ms (spec 5), but only 1 of 1,319,697 gaps is under 4.0 ms (spec 3,
 * user Q111c). Listed in 12.4 as a host mock-HAL check; it had none.
 */
static void case_offset_limit(void)
{
    case_begin("case 12: an offset above 4000 us is refused");
    setup();

    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 4000) == ESP_OK,
          "4000 us was refused, but it is the limit and must be accepted");
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 4001) != ESP_OK,
          "4001 us was accepted: spec 3 caps the probe offset at 4000 us, "
          "just above the VCM's 3.97 ms shortest gap");
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 40000) != ESP_OK,
          "40000 us was accepted");
    teardown();
    case_end();
}

/*
 * CASE 13 -- a driver that will not enable the TX alerts must not be armed.
 *
 * can.c installs with TWAI_ALERT_NONE, so arming turns on TX_SUCCESS/TX_FAILED
 * itself. If that fails and the arm proceeds anyway, nothing ever observes a
 * completion: every frame looks outstanding and the first VCM frame after it
 * aborts TX_LATE. On the truck that is an inhibitor that stands down
 * immediately, every time, for a reason no log would explain.
 */
static void case_arm_refused_without_alerts(void)
{
    case_begin("case 13: no alerts, no arm");
    setup();

    ft_fail_alerts_config(true);
    const esp_err_t err = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(20000);

    CHECK(err != ESP_OK,
          "the arm succeeded although the TX alerts could not be enabled");
    ft_fail_alerts_config(false);
    teardown();
    case_end();
}


/*
 * CASE 14 -- RESPOND, which nothing here exercised and which HUNG the suite.
 *
 * gen_inhibit.c's probe path spins on esp_timer_get_time() until the frame is
 * due. Against a clock that only moved when the test moved it, that loop could
 * never end: the worker held the CPU and nothing advanced time. No case emitted
 * a probe, so the baseline was fine -- until a round-5 mutation made OBSERVE
 * emit one and shim_test ran at 100 % CPU for 11 minutes before being killed.
 *
 * A HANG REPORTS NOTHING. The clock now advances on every read, which is also
 * the truthful model (that spin really does burn time at priority 18, which is
 * why spec 3 caps the offset at 4000 us), and every case carries a wall-clock
 * budget so a future spin FAILS instead of stopping the world.
 *
 * EXPECT: a probe on 0x7F0 for each 0x051, never on 0x051, and the case
 * finishes.
 */
static void case_respond_probe(void)
{
    case_begin("case 14: RESPOND probes without hanging");
    setup();

    /*
     * Spec 3: RESPOND measures. It may emit the probe and the diag pages and
     * nothing else -- above all not 0x051, which is what makes an accidental
     * real command structurally impossible from a measuring mode.
     */
    static const uint32_t respond_ok[] = { 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8 };
    ft_allow_ids(respond_ok, (int)(sizeof(respond_ok) / sizeof(respond_ok[0])),
                 "RESPOND may only emit the probe and the diag pages");

    gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 500);
    ft_run(20000);

    const int before = ft_sent_count();
    uint8_t cmd[6];
    for (int i = 0; i < 10; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)i;
        feed(0x051, cmd, 6, 20000);
    }

    int probes = 0, inhibits = 0;
    for (int i = before; i < ft_sent_count(); i++)
    {
        if (ft_sent(i)->id == 0x7F0) probes++;
        if (ft_sent(i)->id == 0x051) inhibits++;
    }
    CHECK(probes > 0, "RESPOND emitted no probe at all, so this case proved "
                      "nothing about the path that hung");
    CHECK(inhibits == 0, "RESPOND queued %d frames on 0x051 -- it must only "
                         "ever emit the probe ID", inhibits);
    teardown();
    case_end();
}

/*
 * CASE 15 -- the probe really waits for its offset (spec 3, spec 12.4).
 *
 * THE POINT OF THE PROBE is placement. It goes out `offset_us` after the VCM's
 * frame so the measurement says something about where in the gap a frame of
 * ours would land; a probe queued immediately measures nothing, and case 12
 * does not catch that -- it checks only that an offset ABOVE 4000 us is
 * refused, which a firmware that ignores the offset entirely passes happily.
 *
 * Round 6 proved the gap with a mutation: deleting the `if (f->have_due)` spin
 * in dispatch_emits() left every suite green. The offset was configured, was
 * reported in the diag JSON, was range-checked here -- and was not obeyed, and
 * nothing anywhere would have said so.
 *
 * THE BOUND IS ONE-SIDED AND SOUND. ft_last_rx_time() is when the driver handed
 * the frame over; gen_inhibit.c reads the clock just after, so the core's t_rx
 * is that or a shade later and the probe cannot honestly be queued before
 * t_rx + offset. The upper bound is deliberately loose -- it is there to catch
 * an offset applied twice or in the wrong units, not to measure jitter, which
 * is the bench's job and not a model's.
 */
static void case_probe_waits_for_its_offset(void)
{
    case_begin("case 15: the RESPOND probe waits out its offset");
    setup();

    const uint32_t offset = 3000;
    static const uint32_t respond_ok[] = { 0x7F0, 0x7F1, 0x7F2, 0x7F3, 0x7F8 };
    ft_allow_ids(respond_ok, (int)(sizeof(respond_ok) / sizeof(respond_ok[0])),
                 "RESPOND may only emit the probe and the diag pages");

    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, offset) == ESP_OK,
          "RESPOND refused a %u us offset, which is inside the 4000 us limit",
          (unsigned)offset);
    ft_run(20000);

    int checked = 0;
    uint8_t cmd[6];
    for (int i = 0; i < 6; i++)
    {
        const int before = ft_sent_count();
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)i;
        feed(0x051, cmd, 6, 20000);

        const int64_t t_rx = ft_last_rx_time();
        for (int j = before; j < ft_sent_count(); j++)
        {
            const ft_frame_t *f = ft_sent(j);
            if (f->id != 0x7F0) continue;

            CHECK(f->t_queued >= t_rx + (int64_t)offset,
                  "the probe was queued at %lld us, %lld us after the frame "
                  "arrived at %lld -- the offset is %u us, so it did not wait",
                  (long long)f->t_queued, (long long)(f->t_queued - t_rx),
                  (long long)t_rx, (unsigned)offset);

            /* Loose: catches a doubled or mis-scaled offset, not jitter. */
            CHECK(f->t_queued <= t_rx + (int64_t)offset * 2,
                  "the probe was queued %lld us after the frame arrived, more "
                  "than twice its %u us offset",
                  (long long)(f->t_queued - t_rx), (unsigned)offset);

            /*
             * AND THE PROBE SAYS WHAT IT DID, which is a separate claim from
             * having done it. Bytes 4-5 carry the offset so a capture can be
             * read without knowing how the device was configured; a probe that
             * waited correctly and then reported zero is useless for exactly
             * the analysis it exists to support, and the timing assertions
             * above pass happily while it does.
             */
            const uint32_t said =
                (uint32_t)f->data[4] | ((uint32_t)f->data[5] << 8);
            CHECK(said == offset,
                  "the probe reports an offset of %u us in bytes 4-5 while it "
                  "was configured for %u", said, (unsigned)offset);

            checked++;
        }
    }

    /*
     * Without this the case passes by emitting no probe at all -- which is how
     * four earlier cases in this file came to assert nothing. A bound checked
     * zero times is not a bound.
     */
    CHECK(checked > 0,
          "no probe was queued, so this case checked the offset zero times");

    teardown();
    case_end();
}

/*
 * CASE 16 -- the diag page on the wire says what the diag JSON says.
 *
 * WHY A SECOND REPORT IS NEEDED. The wire invariant in shim_harness.c checks the
 * bytes the spec fixes -- B0, the torque pair, the probe's sentinel, the
 * schema version. It cannot check the bytes that carry measurements, because
 * every value they can hold is legal. A status page whose soc_x100 was
 * truncated to zero is a well-formed frame reporting a flat pack.
 *
 * Round 6 proved that with one character: `memcpy(tx.data, f->data, 6)` in
 * dispatch_emits(). At DLC 6 the inhibit frame loses nothing, so the goldens,
 * passive_diff, invariants.py and every E1 case stayed green -- while the
 * status page went out with its SoC bytes zeroed and the probe lost its
 * sentinel. A truck diagnosed from that capture would show a healthy inhibitor
 * on an empty battery.
 *
 * So this compares the two paths that report the same state: the CAN frame and
 * the JSON. They are built by different code from the same fields, which is
 * exactly what makes the comparison worth anything -- a defect in the copy to
 * the driver moves one and not the other.
 *
 * THE STATE IS HELD STILL on purpose. Both readings have to describe the same
 * instant, so the interlock set is fed steadily and nothing is changed between
 * the last diag frame and the JSON read.
 */
static void case_diag_wire_matches_json(void)
{
    case_begin("case 16: the diag page on the wire agrees with the JSON");
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    /*
     * LONG ENOUGH FOR A STATUS PAGE TO FOLLOW THE SoC. Diag round-robins four
     * pages at 300 ms, so 0x7F1 comes round about every 1.2 s. The first
     * version ran 12 iterations -- 360 ms of virtual time -- and caught
     * exactly one status page, emitted before the interlocks established a
     * SoC at 65 ms. It reported soc_x100 = 0 against the JSON's 5000 and read
     * exactly like the truncation defect this case exists to catch. It was
     * the case being too short to observe the thing it compares.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    for (int i = 0; i < 140; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    /* The last status page to reach the driver, which is the one the JSON
     * read below describes. */
    const ft_frame_t *page = NULL;
    for (int i = ft_sent_count() - 1; i >= 0; i--)
    {
        if (ft_sent(i)->id == GI_DIAG_ID_STATUS) { page = ft_sent(i); break; }
    }
    CHECK(page != NULL,
          "no status page was queued at all, so this case compared nothing");

    if (page != NULL)
    {
        const uint32_t json_soc  = json_u32("\"soc_x100\":");
        const uint32_t json_mode = json_u32("\"mode\":");

        /* Spec 10: soc_x100 in bytes 6-7, little-endian. */
        const uint32_t wire_soc =
            (uint32_t)page->data[6] | ((uint32_t)page->data[7] << 8);

        CHECK(wire_soc == json_soc,
              "the status page on the wire reports soc_x100 = %u while the "
              "JSON reports %u -- the two are built from the same field, so "
              "they cannot legitimately differ",
              wire_soc, json_soc);

        CHECK((uint32_t)page->data[2] == json_mode,
              "the status page on the wire reports mode %u while the JSON "
              "reports %u", (unsigned)page->data[2], json_mode);

        CHECK(page->dlc == 8,
              "the status page went out with DLC %u", (unsigned)page->dlc);

        /*
         * A state that is all zeroes would satisfy the comparison above
         * without proving anything, which is how several earlier cases in this
         * file came to assert nothing.
         */
        CHECK(wire_soc > 0,
              "soc_x100 is zero on both paths: the scenario never established "
              "a SoC, so an agreement between them is not evidence");
    }

    teardown();
    case_end();
}

/*
 * CASE 17 -- arming forces accept-all, whatever the filter was set to
 * (spec 5.1 item 2).
 *
 * THE MUTATION THAT MADE THIS NECESSARY SURVIVED BECAUSE NOTHING NARROWED THE
 * FILTER. The rule was implemented and had no test at all -- review 2026-09-26
 * found F1 (the forcing disabled) passing every suite -- and then found the
 * implementation could not have worked on this path anyway:
 * gen_inhibit_set_mode() called can_enable() before gi_set_mode() recorded the
 * mode, so gen_inhibit_owns_bus() was false inside twai_driver_install().
 *
 * Why it matters rather than being tidiness: every condition in the section 7
 * arm gate and every trip reads an ID, and an acceptance mask that drops one of
 * them FAILS SILENTLY -- a device that never goes live, or one that trips stale,
 * for a reason no log would explain.
 *
 * The check is on the value handed to twai_driver_install(), because the TWAI
 * driver exposes no read-back of the installed filter. That is the same ground
 * case 11 checks the listen-only mode on.
 */
static void case_arm_forces_accept_all(void)
{
    case_begin("case 17: arming forces accept-all however the filter was set");
    setup();

    /*
     * THE BUS IS ALREADY UP after setup(), and that silently defeated the first
     * version of this case: can_set_filter() and can_set_mask() return early
     * while can_cfg.bus_state is ON_BUS, so the filter never narrowed and the
     * case checked that an already-accept-all filter was still accept-all.
     */
    can_disable();

    /*
     * Narrow it the way slcan.c would, while the bus is down -- can_set_filter()
     * and can_set_mask() refuse while ON_BUS, which is itself part of why the
     * fix has to tear a live driver down rather than just rewrite the config.
     * 0x051 with an 11-bit mask is the worst realistic case: it keeps the one ID
     * an inhibit answers and drops every signal the gate needs.
     */
    can_set_filter(0x051);
    can_set_mask(0x7FF);
    CHECK(can_filter_narrowed(),
          "the filter did not narrow, so this case cannot show it being "
          "widened again and proves nothing");

    go_live();

    CHECK(ft_installed_acc_mask() == 0xFFFFFFFFu && ft_installed_acc_code() == 0,
          "the driver was installed with code 0x%08X mask 0x%08X -- spec 5.1 "
          "item 2 requires accept-all (code 0, mask 0xFFFFFFFF) while the "
          "inhibitor owns the bus",
          (unsigned)ft_installed_acc_code(), (unsigned)ft_installed_acc_mask());
    CHECK(!can_filter_narrowed(),
          "the configuration is still narrowed after arming, so the next "
          "install would narrow the controller again");

    teardown();
    case_end();
}

/*
 * CASE 18 -- the driver is installed with a receive queue at least 32 deep
 * (spec 5.1 item 1, and the E1 half of the spec 12.4 row that asks for exactly
 * this: "E1 reads the depth the driver was installed with").
 *
 * Q1 (the override line deleted) and Q2 (32 put back to 5) both survived every
 * suite until 2026-09-26, because the depth was not observable anywhere: the
 * fake driver took the general config and kept only the mode.
 *
 * The depth is the remedy that makes the receive margin positive rather than
 * merely smaller. WiFi/lwIP preemption blocks the worker task, not the TWAI
 * interrupt, so the ISR keeps moving frames into this queue and its depth is
 * what has to cover preemption x frame rate. E4 measures the margin that buys
 * -- first loss at 20 ms against a 2.39 ms worst preemption -- and this is what
 * ties that model to the number the firmware actually installs.
 */
static void case_rx_queue_depth(void)
{
    case_begin("case 18: the driver is installed with an RX queue >= 64");
    setup();

    /*
     * Bring the bus down so that arming has to install the driver. Without this
     * no install happens inside the case at all, and the accessor returns
     * ft_reset()'s zero -- which the first version of this case reported as a
     * firmware failure to set the depth. The install count below is what makes
     * the difference visible rather than guessable.
     */
    can_disable();
    go_live();

    CHECK(ft_install_count() > 0,
          "the driver was never installed during this case, so the recorded "
          "queue depth is the reset value and says nothing about the firmware");
    CHECK(ft_installed_rx_queue_len() >= 64,
          "the driver was installed with rx_queue_len = %u; spec 5.1 item 1 "
          "requires at least 64, about 27 ms of truck traffic at the measured "
          "2364 frames/s",
          (unsigned)ft_installed_rx_queue_len());

    teardown();
    case_end();
}

/*
 * CASE 19 -- an outstanding inhibit still defers diag after the key goes off
 * (spec 10, and the case that makes the core's deferral load-bearing).
 *
 * CASE 9 STOPPED COVERING THIS on 2026-09-26. It holds the interlocks up with
 * the key ON, and spec 5.1 item 4 now keeps diag off the bus in that situation
 * for its own reason -- the device is "sending", so a due page waits for a
 * completion. So case 9 passes whether or not the core's separate
 * "no diag while an inhibit is outstanding" rule exists, and M2 (that rule
 * deleted) survived the whole suite including 200 randomised sequences.
 *
 * Key OFF is what separates them. It makes `sending` false, so item 4's
 * scheduling steps aside and the normal cadence applies -- while the frame
 * already handed to the controller is still outstanding, because a key-off does
 * not clear tx_pending. The section 10 rule is then the only thing standing
 * between a diag page and the single TX buffer, which is exactly the condition
 * the rule exists for: a page queued behind our frame holds msgs_to_tx above
 * zero after ours has gone, and the shim would read that as our frame never
 * completing.
 */
static void case_diag_defers_after_keyoff(void)
{
    case_begin("case 19: an outstanding inhibit defers diag with the key off");
    setup();
    go_live();

    static const uint8_t KEYOFF[8] = { 0x00 };     /* IgnitionKeyState clear */
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };

    /* Case 8's mechanism, for case 9's reason -- see the note there. */
    ft_set_air_time(600000);
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = 0x0C;
    feed(0x051, cmd, 6, 5000);

    /*
     * GIVE THE WORKER A TICK TO DISPATCH before sampling anything. The feed
     * above advances 5 ms, which does not always get the worker as far as
     * twai_transmit() -- the frame is accepted by the core and counted in its
     * `response` histogram while no queue attempt has been made yet, so a
     * precondition sampled here reads "nothing outstanding" for a frame that is
     * about to be queued. With the 600 ms air time above it stays outstanding
     * once it is queued, so waiting costs nothing.
     */
    ft_run(20000);

    /*
     * THE GUARD, and it has to be taken here rather than asserted at the end.
     * If our frame is not actually outstanding when the key goes off there is
     * nothing for the section 10 rule to defer to, and "no diag was queued"
     * would then be true for an uninteresting reason.
     */
    const int sent_051 = ft_sent_count_id(0x051);
    const int wire_051 = ft_wire_count_id(0x051);

    const int q_before = ft_sent_count();

    /*
     * No further 0x051, for case 9's reason: the next one would trip TX_LATE,
     * clear tx_pending, and every diag page counted after that would have been
     * queued when deferring was neither required nor happening. 400 ms is past
     * the 300 ms diag period and inside the 500 ms freshness window, so the
     * bus-loss trip has not fired either.
     */
    const int64_t end = ft_now() + 400000;
    while (ft_now() < end)
    {
        feed(0x592, KEYOFF, 8, 20000);
        feed(0x440, CONT, 8, 20000);
        feed(0x411, SOC, 8, 20000);
        feed(0x617, FLT, 8, 20000);
        feed(0x639, SHF, 8, 20000); feed_fc();
    }

    int diag_queued = 0;
    for (int i = q_before; i < ft_sent_count(); i++)
    {
        const uint32_t id = ft_sent(i)->id;
        if (id == 0x7F1 || id == 0x7F2 || id == 0x7F3 || id == 0x7F8) diag_queued++;
    }

    CHECK(sent_051 > wire_051,
          "no inhibit was outstanding when the key went off (%d queued, %d on "
          "the wire), so there was nothing for the section 10 rule to defer "
          "to: %s", sent_051, wire_051, stats());
    CHECK(json_has("\"abort_reason\":\"\""),
          "the device aborted during the window, so the deferral was not what "
          "was being tested: %s", stats());
    CHECK(diag_queued == 0,
          "%d diag frames were queued while an inhibit was outstanding and the "
          "key was off -- spec 10. With the key off, spec 5.1 item 4's "
          "scheduling does not apply, so this rule is the only guard",
          diag_queued);

    teardown();
    case_end();
}

static void case_status_json_bounds(void)
{
    case_begin("case 20: the status page truncates instead of overrunning");
    setup();

    /*
     * A populated page, so the sizes below are crossing a REAL length rather
     * than a nearly empty object. go_live() gives it histograms with content and
     * a mode, which is most of the page's bulk.
     */
    go_live();
    ft_run(20000);

    /*
     * Sizes chosen to straddle the page: far too small, around the truncation
     * boundary, and comfortably larger. 1400 is what config_server.c actually
     * passes.
     */
    static const int sizes[] = { 1, 2, 8, 40, 200, 600, 1100, 1219, 1220,
                                 1221, 1400, 1600 };

    for (unsigned i = 0; i < sizeof(sizes) / sizeof(sizes[0]); i++)
    {
        const int cap = sizes[i];
        /*
         * A CANARY AFTER THE BUFFER, because the bug writes past it and a
         * returned length cannot show that. Checked byte by byte so a partial
         * overrun is caught, not only a large one.
         */
        enum { PAD = 64 };
        char *area = malloc((size_t)cap + PAD);
        CHECK(area != NULL, "out of memory building the %d-byte case", cap);
        if (area == NULL) { continue; }
        memset(area + cap, 0x5A, PAD);

        const int n = gen_inhibit_get_stats_json(area, cap);

        int clean = 1;
        for (int k = 0; k < PAD; k++)
        {
            if ((unsigned char)area[cap + k] != 0x5A) { clean = 0; break; }
        }
        CHECK(clean,
              "gen_inhibit_get_stats_json wrote PAST a %d-byte buffer. snprintf "
              "returns the length it WOULD have written, so one truncated "
              "append leaves the offset past the end and the next append is "
              "handed a negative size that converts to a huge size_t",
              cap);

        CHECK(n >= 0 && n < cap,
              "with a %d-byte buffer the returned length was %d; it must be "
              "less than the capacity, because config_server.c hands it "
              "straight to httpd_resp_send() and would otherwise read the "
              "terminator or past it",
              cap, n);

        /*
         * And the bytes it claims must be inside what it wrote: a NUL at or
         * before n proves the return is not counting phantom content.
         */
        if (n >= 0 && n < cap)
        {
            /* memchr, not strnlen: strnlen needs a POSIX feature macro the
             * shim does not define, and the failure is a link-time surprise. */
            const char *nul = memchr(area, '\0', (size_t)cap);
            CHECK(nul != NULL && (nul - area) >= n,
                  "the %d-byte case returned %d but the string ends at %ld, so "
                  "the length does not describe the content",
                  cap, n, nul ? (long)(nul - area) : -1L);
        }

        free(area);
    }

    teardown();
    case_end();
}


/*
 * CASE 21 -- three skips inside one second trip; one does not.
 *
 * Mutation I2 survived without this: the scheduler's 3-in-1 s verdict never
 * reached the core and nothing noticed, because E1 had no case with three skips
 * inside a second at all. Both halves matter. Asserting only that three trip
 * would also pass if EVERY skip tripped, which is the behaviour the user's
 * amendment of 2026-09-27 replaced.
 *
 * The skips come from stalling 0x051, not from refusing it: a refusal trips at
 * once through trip 7's not-queued form (case 23) and would mask the skip path
 * entirely.
 */
static void case_skip_window_trips_at_three(void)
{
    case_begin("case 21: three skips within 1 s trip, one does not");
    setup();
    go_live();

    uint8_t ctr = 0x20;

    /* ONE skip. The stall is spent on the first inhibit; the rest complete. */
    ft_stall_id(0x051, 1);
    keep_alive(200000, &ctr);

    CHECK(json_need("\"skipped\":") == 1,
          "expected exactly one skip from one stalled inhibit, page says %u: %s",
          json_u32("\"skipped\":"), stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "a SINGLE skip latched an abort. Spec 7 trip 7 as amended (user, "
          "2026-09-27) says three within 1 s trip and fewer do not: %s",
          stats());
    CHECK(json_has("\"inhibit_live\":true"),
          "the device stopped inhibiting after one tolerated skip: %s", stats());

    /* Now enough of them, close enough together. */
    ft_stall_id(0x051, 8);
    keep_alive(400000, &ctr);

    CHECK(json_need("\"skipped\":") >= 3,
          "fewer than three skips after 0.4 s of stalled inhibits, so the trip "
          "below would not be the one being tested: %s", stats());
    CHECK(json_has("\"abort_latched\":true"),
          "three skips inside a second did not trip: %s", stats());
    CHECK(json_has("3 inhibit frames skipped within 1 s"),
          "the trip did not name the skip window, so it was a different trip: "
          "%s", stats());
    teardown();
    case_end();
}

/*
 * CASE 22 -- the controller reporting a FAILED transmit trips at once.
 *
 * Mutations I3 and I8 both survived without this. I3 stops the TWAI_ALERT_TX_FAILED
 * latch being set; I8 credits the completion regardless of it. Either way an
 * inhibit the controller could not get out is counted as sent.
 *
 * This is the alert read that moved into sched_advance() when poll_tx_completion()
 * was deleted. The compiler's unused-function warning is what stopped it being
 * lost then, and a warning is not a test.
 */
static void case_controller_failed_trips(void)
{
    case_begin("case 22: the controller reporting a failed transmit trips");
    setup();
    go_live();

    uint8_t ctr = 0x30;
    ft_fail_next();                 /* the next completing frame raises it */
    keep_alive(200000, &ctr);

    CHECK(json_has("\"abort_latched\":true"),
          "a controller-reported transmit failure did not latch an abort: %s",
          stats());
    CHECK(json_has("transmit failed"),
          "an abort latched but did not name the transmit failure: %s", stats());
    /*
     * AND IT WAS THIS TRIP, not a skip that happened along the way. Without
     * this the case would also pass on a build that tripped for the wrong
     * reason, which is the failure it exists to distinguish.
     */
    CHECK(json_need("\"skipped\":") == 0,
          "the trip came with %u skips, so it may have been the skip window "
          "rather than the reported failure: %s",
          json_u32("\"skipped\":"), stats());
    teardown();
    case_end();
}

/*
 * CASE 23 -- a REFUSED inhibit trips at once, and nothing follows it onto the
 * wire.
 *
 * Mutation I7 survived without the first half. The second half is defect D7,
 * found by the reviewing session by reading the switchover: a refused submit
 * counts `refused` and returns WITH THE FRAME STILL QUEUED, so the core latched
 * off on the refusal and the scheduler's retry on the next tick could put an
 * inhibit frame on the wire AFTER the trip that was supposed to stop us.
 *
 * ft_refuse_id(), not ft_refuse_next(): the refusal has to land on the inhibit
 * rather than on whichever frame the tick happened to queue first.
 */
static void case_refusal_trips_and_nothing_follows(void)
{
    case_begin("case 23: a refused inhibit trips, and is not sent afterwards");
    setup();
    go_live();

    uint8_t ctr = 0x40;
    ft_refuse_id(0x051, 1);
    keep_alive(120000, &ctr);

    CHECK(json_has("\"abort_latched\":true"),
          "a refused inhibit did not latch an abort: %s", stats());
    CHECK(json_has("could not be queued"),
          "the abort did not name the refusal: %s", stats());

    /* The driver accepts frames again from here, so a frame still sitting in the
     * scheduler's queue would be retried and WOULD go out. */
    keep_alive(500000, &ctr);

    /*
     * D7, STATED AS WHAT HAPPENED TO THE FRAME rather than as when it went out.
     *
     * Two earlier versions of this check could not fail. One compared wire counts
     * across a 120 ms window, by which time the retry had already happened; one
     * moved that into a step hook, and the trip and the retry turned out to fall
     * inside a single worker iteration, so the hook's baseline already contained
     * the frame it was watching for. Measuring both builds settled it:
     *
     *                     correct   D7 removed
     *   inhibit queued      12         12
     *   inhibit sent        11         12
     *   0x051 on the wire   11         12
     *   skipped_withdrawn    1          0
     *
     * Neither of the two checks below needs to know WHEN the trip landed, which
     * is the part the harness cannot resolve. They come from two independent
     * places -- the fake's wire log and the scheduler's own counters -- so a
     * defect has to fool both to pass.
     *
     * A STAND-DOWN SINCE 2026-10-16, NOT A SKIP (spec 5.2 item 5, user). The
     * refusal trips, and the frame still queued is then withdrawn because the
     * inhibit stopped being live. The table's `skipped_withdrawn 1` row is what
     * the measurement read then; the same frame now reads `withdrawn` 1 in the
     * inhibit class and `standdown` 1, and is not a skip. The D7 question is
     * unchanged: was it withdrawn, or left queued for a retry?
     */
    const uint32_t queued = json_need("\"inhibit\":{\"queued\":");
    CHECK((uint32_t)ft_wire_count_id(0x051) < queued,
          "all %u queued inhibit frames reached the wire, so the one the driver "
          "refused was retried after the trip instead of being withdrawn "
          "(defect D7): %s", queued, stats());
    /* The first "withdrawn" on the page is the inhibit class's (sched.cls). */
    CHECK(json_need("\"withdrawn\":") >= 1 && json_need("\"standdown\":") >= 1,
          "the refused inhibit was never withdrawn as a stand-down, so it stayed "
          "in the scheduler's queue for a retry -- and a retry after the trip puts "
          "an inhibit frame on the wire after the thing that stopped us "
          "(defect D7): %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 24 -- the KIND of a skip is reported, and it is the right kind.
 *
 * Mutation I9 reports every skip as maybe-late. It survived for a reason worth
 * recording: before defect D9 was fixed the kind was visible NOWHERE. The core
 * raised GI_EV_SKIP carrying it, report_events() had no case for that event, and
 * the `default: break;` swallowed it without a -Wswitch warning. So the mutation
 * corrupted a value that nothing read, and no test could have caught it --
 * the observer had to exist first.
 *
 * The distinction is not cosmetic. WITHDRAWN means the frame never reached the
 * wire; MAYBE_LATE means it may have arrived after the VCM's next command, which
 * is a different thing to see in a truck log.
 */
static void case_skip_kind_is_reported(void)
{
    case_begin("case 24: a withdrawn skip is reported as withdrawn");
    setup();
    go_live();

    uint8_t ctr = 0x50;
    /*
     * Cleared right before the action, not at setup(): the log holds 512 lines
     * and go_live() plus a stretch of keep_alive() can fill it, at which point
     * ml_note() silently drops the line this case is looking for.
     */
    ml_clear();
    ft_stall_id(0x051, 1);
    keep_alive(200000, &ctr);

    CHECK(ml_count("withdrawn before the wire") >= 1,
          "a stalled inhibit was withdrawn at the deadline and nothing said so. "
          "The kind reaches the log through GI_EV_SKIP in report_events()");
    CHECK(ml_count("may have gone out late") == 0,
          "%d skip(s) were reported as possibly late, but the frame was still "
          "AWAITING arbitration and the abort removed it -- it cannot have "
          "reached the wire",
          ml_count("may have gone out late"));

    /*
     * And the scheduler's own breakdown adds up. These are two independent
     * statements: the log says what the CORE was told, this says the SCHEDULER's
     * counters agree with their own total.
     */
    CHECK(json_need("\"skipped\":")
              == json_need("\"skipped_withdrawn\":")
               + json_need("\"skipped_late\":"),
          "the skip total and its per-kind breakdown disagree, so at least one "
          "of them is wrong: %s", stats());
    CHECK(json_need("\"skipped_withdrawn\":") >= 1,
          "the withdrawn skip was not counted as withdrawn: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 25 -- no abort command is issued while the buffer is TRANSMITTING.
 *
 * Spec 5.2 item 4 waits for TS to fall instead, because the measurement said the
 * command does nothing there: 7 of 8 contended trials, artifacts/gen-inhibit/
 * runs/txabort_full.json. Mutation I6 makes the HAL command an abort whatever the
 * buffer state, and ft_ll_aborts_while_tx() is the only thing that can see it --
 * the scheduler's own statistics cannot tell a command it never sent from one
 * that had no effect.
 *
 * THE AIR TIME GOES ON 0x051, NOT ON THE DIAG IDS. An earlier draft of this case
 * put it on the diag pages and relied on preemption reaching the abort, but
 * preemption is guarded by `buf_state() == AWAITING` and never enters the abort
 * state while transmitting -- so the assertion held no matter what the HAL did.
 * Making the INHIBIT slow puts a genuinely mid-transmission frame in front of the
 * deadline's withdrawal, which is the one path that calls the HAL there.
 */
static void case_no_abort_while_transmitting(void)
{
    case_begin("case 25: no abort command while the buffer is transmitting");
    setup();
    go_live();

    /* Longer than the VCM's period, so the frame is still on the air at the
     * deadline that withdraws it. */
    ft_set_air_time_id(0x051, 150000);

    uint8_t ctr = 0x60;
    keep_alive(600000, &ctr);

    /*
     * THE TWO GUARDS COME FIRST. Without them the assertion below passes on any
     * build where no abort was ever attempted, or where the deadline never found
     * a transmitting frame -- and both of those look exactly like success.
     */
    CHECK(json_need("\"late_on_wire\":") >= 1,
          "no deadline found the inhibit still in the buffer, so the "
          "transmitting branch was never reached and the check below is "
          "vacuous: %s", stats());
    CHECK(json_need("\"aborts\":") >= 1,
          "no abort was started at all, so the check below cannot fail: %s",
          stats());

    CHECK(ft_ll_aborts_while_tx() == 0,
          "%d abort command(s) were issued while the buffer was TRANSMITTING. "
          "Spec 5.2 item 4 waits for TS to fall, because the measurement showed "
          "the command has no effect there (7 of 8 contended trials): %s",
          ft_ll_aborts_while_tx(), stats());
    teardown();
    case_end();
}

/*
 * CASE 26 -- the status page fits the buffer the HTTP handlers give it.
 *
 * DEFECT D10, and it was live. gs_json() appends the scheduler block to the END
 * of the page, which took it to 1761 bytes while both handlers in
 * config_server.c passed 1400. The page was therefore cut mid-token --
 *
 *     ..."cls":{"inhibit":{"queued":11,"sent":11,"aborted":0,"handed":1
 *
 * -- so the whole per-class block was missing AND the body was not valid JSON,
 * returned with a 200. Spec 11 requires those counters on this page.
 *
 * Case 20 already proves the truncation is memory-SAFE. Safe and silently wrong
 * is what let this sit there, so this case asserts the page is WHOLE: it ends
 * where it says it ends, and its braces balance. Counting braces rather than
 * checking the last byte is what catches a cut in the middle of a number, which
 * is what actually happened.
 */
/*
 * The longest value a text field's source table can put on the page, found by
 * ASKING THE TABLE over its whole index range rather than copying its strings
 * here. A case that hard-codes 60 for the trip-7 abort text is a second copy of
 * a table that will not be updated alongside the first, and the bound would
 * silently stop being a bound.
 *
 * The range is walked well past each enum's last member on purpose: an added
 * name is then inside the bound from the moment it exists, and an out-of-range
 * index simply takes the switch's default. Nothing here depends on the enum
 * counts, which these headers do not publish.
 */
#define NAME_PROBE_RANGE 64

static size_t longest_from(const char *(*name)(int))
{
    size_t m = 0;
    for (int i = 0; i < NAME_PROBE_RANGE; i++)
    {
        const char *s = name(i);
        const size_t n = (s != NULL) ? strlen(s) : 0;
        if (n > m) { m = n; }
    }
    return m;
}

static const char *name_abort(int i)   { return gi_abort_name((gi_abort_t)i); }
static const char *name_block(int i)   { return gi_block_name((gi_block_t)i); }
static const char *name_selfoff(int i) { return gi_self_off_name((gi_self_off_t)i); }
static const char *name_disable(int i) { return gi_disable_name((gi_disable_t)i); }
static const char *name_drvstate(int i){ return drv_state_name((can_port_state_t)i); }

/*
 * How many bytes `"<key>":"<value>"` would grow by if the value were the
 * longest its table can return. Returns 0 if the key is absent, which the
 * caller checks separately -- a missing key here would silently remove a term
 * from the bound.
 */
static int text_field_slack(const char *page, const char *key, size_t longest,
                            bool *found)
{
    char needle[48];
    snprintf(needle, sizeof(needle), "\"%s\":\"", key);
    const char *p = strstr(page, needle);
    *found = (p != NULL);
    if (p == NULL) { return 0; }
    p += strlen(needle);
    const char *end = strchr(p, '"');
    if (end == NULL) { return 0; }
    const size_t cur = (size_t)(end - p);
    return (longest > cur) ? (int)(longest - cur) : 0;
}

static void case_status_page_fits_the_handler_buffer(void)
{
    case_begin("case 26: the status page fits the buffer the handler passes");
    setup();
    go_live();
    ft_run(20000);

    static char page[GI_STATUS_PAGE_CAP];
    const int n = gen_inhibit_get_stats_json(page, sizeof(page));

    CHECK(n > 0 && n < (int)sizeof(page) - 1,
          "the status page needs more than the %d bytes config_server.c gives "
          "it (returned %d). Raise GI_STATUS_PAGE_CAP -- until then the tail of "
          "the page is cut off and the body is not valid JSON",
          (int)sizeof(page), n);

    /*
     * THE WORST CASE, NOT THIS CASE. The assertion above is about the page this
     * shim happens to render, whose counters are in the tens -- and it passed
     * happily while the real page was being cut on the bench, because a 90 s arm
     * puts five-figure numbers in the same fields and the widest u32 is ten
     * digits. A check that can only fail on values the harness never produces is
     * the trap this project's notes name: its failure looks like its success.
     *
     * So: rewrite every integer in the rendered page to the full width of ITS
     * OWN type and require THAT to fit. It is an over-estimate by construction
     * (no arm makes every counter 4294967295 at once), which is the right
     * direction for a buffer bound.
     *
     * THE WIDTH IS PER TYPE, NOT A FLAT TEN. Every integer on the page is a u32
     * except spec 11's `uptime_ms`, which is a u64 and so runs to twenty digits
     * -- ten more than this used to allow it. Widening EVERYTHING to twenty
     * instead would be simpler and wrong in the expensive direction: there are
     * on the order of seventy-five integer fields here, so it would claim the
     * page needs about 3250 bytes, fail against the 3072-byte cap, and demand a
     * bigger buffer to satisfy a bound no device can reach. A bound has to be
     * loose enough to never fire wrongly and tight enough that firing means
     * something.
     */
    int widened = 0;
    int arr_ints = 0;
    bool in_edges = false;
    for (int i = 0; i < n; i++)
    {
        /*
         * `bucket_edges_us` is built from compile-time constants, so its
         * elements are the one group of integers on this page that CANNOT
         * grow. Every other array holds counters.
         */
        if (page[i] == '[')
        {
            in_edges = (i >= 18
                        && memcmp(page + i - 18,
                                  "\"bucket_edges_us\":[", 19) == 0);
        }
        else if (page[i] == ']')
        {
            in_edges = false;
        }

        const char c = page[i];
        const bool starts = (c >= '0' && c <= '9')
                            || (c == '-' && i + 1 < n
                                && page[i + 1] >= '0' && page[i + 1] <= '9');
        if (!starts) { continue; }

        /*
         * A number begins only after ':' (a field), '[' (first element) or ','
         * (a later element). Anything else means these digits are INSIDE a
         * string -- "0x051" in an abort text, the probe id -- or mid-run, and
         * widening those would inflate the bound with characters no counter
         * controls. The ':' form was all the first version matched, which is
         * why the histogram buckets went unwidened: array elements never
         * follow a colon.
         */
        const char prev = (i > 0) ? page[i - 1] : '\0';
        if (prev != ':' && prev != '[' && prev != ',') { continue; }

        int j = (c == '-') ? i + 1 : i;
        while (j < n && page[j] >= '0' && page[j] <= '9') { j++; }
        const int have = j - i;             /* the sign counts as a character */

        int want;
        if (c == '-')
        {
            want = 11;                      /* "-2147483648" */
        }
        else if (prev == ':')
        {
            /* `"uptime_ms":` is 12 characters and ends at i-1. */
            const int is_u64 = (i >= 12
                                && memcmp(page + i - 12,
                                          "\"uptime_ms\":", 12) == 0);
            want = is_u64 ? 20 : 10;
        }
        else
        {
            if (in_edges) { i = j - 1; continue; }
            arr_ints++;
            want = 10;
        }
        widened += (have < want) ? (want - have) : 0;
        i = j - 1;
    }

    /*
     * TEXT FIELDS AND BOOLEANS, which no amount of integer widening reaches.
     *
     * The page this shim renders happens to carry empty or short strings in
     * every text field -- no abort latched, no self-imposed OFF -- and the
     * longest value some of those tables can return is 60 characters. So the
     * integer bound above passed at 2,822 bytes while the real worst case is
     * over the 3,072 cap, and nothing said so (gen-inhibit tester, 2026-10-10,
     * runs/case26_worst_case_ddddfea_20261010.txt: 3,197 against 3,072).
     *
     * Each term is (longest the table can return) - (what is on the page now),
     * and the longest comes from the table itself. `false` is one byte longer
     * than `true`, so every boolean reading true can still grow by one.
     */
    bool found[8];
    int text = 0;
    text += text_field_slack(page, "abort_reason",
                             longest_from(name_abort), &found[0]);
    /*
     * arm_block carries the ABORT name while an abort is latched and the block
     * name otherwise -- see the `block` ternary in gen_inhibit_get_stats_json
     * -- so its worst case is the longer of the two tables, not its own.
     */
    text += text_field_slack(page, "arm_block",
                             longest_from(name_block) > longest_from(name_abort)
                                 ? longest_from(name_block)
                                 : longest_from(name_abort), &found[1]);
    text += text_field_slack(page, "self_off",
                             longest_from(name_selfoff), &found[2]);
    text += text_field_slack(page, "disable_reason",
                             longest_from(name_disable), &found[3]);
    text += text_field_slack(page, "state",
                             longest_from(name_drvstate), &found[4]);
    text += text_field_slack(page, "reset_reason",
                             GI_RESET_REASON_LEN - 1, &found[5]);
    /*
     * elf_sha256 is always 64 characters (spec 11, "The page names the binary
     * it runs"), so its term is 0 while the mock renders it whole. It is here
     * so that a page missing the field fails `found`, and so that a page
     * rendering it short is still bounded at its full width.
     */
    text += text_field_slack(page, "elf_sha256", 64, &found[6]);
    /* boot_sha256 likewise (spec 11, "The page names the bootloader"): 64
     * characters, or null, which is shorter. */
    text += text_field_slack(page, "boot_sha256", 64, &found[7]);
    for (int k = 0; k < 8; k++)
    {
        CHECK(found[k],
              "case 26 could not find text field %d on the page, so its term "
              "is missing from the bound and the bound is too small by however "
              "long that field can get", k);
    }

    int bools = 0;
    for (int i = 0; i + 5 <= n; i++)
    {
        if (page[i] == ':' && memcmp(page + i + 1, "true", 4) == 0) { bools++; }
    }

    const int worst = n + widened + text + bools;
    printf("           case 26 bound: n %d, +%d integers (%d in arrays), "
           "+%d text, +%d bool -> %d against cap %d\n",
           n, widened, arr_ints, text, bools, worst, (int)sizeof(page));
    CHECK(worst < (int)sizeof(page) - 1,
          "the page is %d bytes now, but %d at its worst case -- every integer "
          "at its type's full width, every text field at the longest its table "
          "can return, every boolean false -- against a %d-byte buffer. A long "
          "arm with an abort latched will cut it mid-token, the device will "
          "answer HTTP 200 with unparseable JSON, and the harness will report "
          "that as an unreachable device. Raise GI_STATUS_PAGE_CAP",
          n, worst, (int)sizeof(page));

    int depth = 0, lowest = 0;
    for (int i = 0; i < n; i++)
    {
        if (page[i] == '{') { depth++; }
        else if (page[i] == '}') { depth--; if (depth < lowest) lowest = depth; }
    }
    CHECK(depth == 0 && lowest == 0,
          "the status page's braces do not balance (ends at depth %d, lowest "
          "%d), so it was truncated part-way through and no consumer can parse "
          "it: %s", depth, lowest, page);
    teardown();
    case_end();
}


/*
 * CASE 28 -- spec section 11 and 5.2 item 6: every status reading balances.
 *
 * The page is read at EVERY worker step boundary and each reading is checked for
 *
 *     queued + carried_in == sent + dropped + depth + held
 *
 * per class. An always-property, checked always, for the reason shim_harness.h's
 * step-hook comment gives: a window that opens and closes is invisible to a check
 * that only runs at the end, and this is precisely such a window -- a frame is in
 * the controller for a few hundred microseconds out of every cycle.
 *
 * WHAT IT DOES NOT PROVE. Not that the copy is made between two frames: here
 * the worker is parked whenever the page is read, and the copy is made on the
 * reader's thread (page_copy.c). Case 109 reads the page through the worker.
 * That a copy is whole while both sides run is shared/state_copy's own tests'
 * to show, on two threads, and the bench's -- sched_identity_check.py applies
 * this same balance to every recorded arm's end-of-arm page.
 */
static int g_bal_readings;
static int g_bal_failures;
/*
 * READINGS THAT ACTUALLY EXERCISED THE TERM, not readings taken.
 *
 * `held` and `depth` are the two balance terms that are 0 on an idle device,
 * so a run with no frame ever in flight balances trivially and reads exactly
 * like a clean pass. That is how mutation H1 -- held always reported 0 on the
 * page -- survived once case 28's virtual-time span shrank: 799 readings, none
 * of them with held set, and a population check that counted the 799.
 */
static int g_bal_held_seen;
static int g_bal_depth_seen;
static char g_bal_first[GI_STATUS_PAGE_CAP];

/* Pull one unsigned field out of a JSON object fragment, or -1 if absent. */
static long jnum(const char *obj, const char *key)
{
    char pat[64];
    snprintf(pat, sizeof(pat), "\"%s\":", key);
    const char *p = strstr(obj, pat);
    if (p == NULL) { return -1; }
    p += strlen(pat);
    long v = 0;
    if (*p < '0' || *p > '9') { return -1; }
    while (*p >= '0' && *p <= '9') { v = v * 10 + (*p - '0'); p++; }
    return v;
}

static void balance_one_class(const char *page, const char *cls)
{
    char pat[48];
    snprintf(pat, sizeof(pat), "\"%s\":{", cls);
    const char *p = strstr(page, pat);
    if (p == NULL) { return; }
    const char *end = strchr(p, '}');
    if (end == NULL) { return; }

    static char obj[512];
    size_t len = (size_t)(end - p) + 1;
    if (len >= sizeof(obj)) { len = sizeof(obj) - 1; }
    memcpy(obj, p, len);
    obj[len] = 0;

    const long q  = jnum(obj, "queued");
    const long se = jnum(obj, "sent");
    const long dr = jnum(obj, "dropped");
    const long de = jnum(obj, "depth");
    const long ci = jnum(obj, "carried_in");
    const long wd = jnum(obj, "withdrawn");
    const long he = jnum(obj, "held");
    if (q < 0 || se < 0 || dr < 0 || de < 0 || ci < 0 || wd < 0 || he < 0)
    {
        if (g_bal_failures++ == 0)
        {
            snprintf(g_bal_first, sizeof(g_bal_first),
                     "%s is missing a balance field: %s", cls, obj);
        }
        return;
    }
    if (he > 0) { g_bal_held_seen++; }
    if (de > 0) { g_bal_depth_seen++; }

    if (q + ci != se + dr + wd + de + he)
    {
        if (g_bal_failures++ == 0)
        {
            snprintf(g_bal_first, sizeof(g_bal_first),
                     "%s does not balance: queued %ld + carried_in %ld != sent "
                     "%ld + dropped %ld + withdrawn %ld + depth %ld + held %ld "
                     " (%s)",
                     cls, q, ci, se, dr, wd, de, he, obj);
        }
    }
}

static void balance_step_hook(void)
{
    static char page[GI_STATUS_PAGE_CAP];
    const int n = gen_inhibit_get_stats_json(page, sizeof(page));
    if (n <= 0) { return; }
    g_bal_readings++;
    /*
     * The inhibit class is checked too, including `withdrawn` -- so a reading
     * taken after a skip balances as well. test/gen_inhibit_sched's
     * case_identity_withdrawn_inhibit_balances drives that term directly.
     */
    balance_one_class(page, "inhibit");
    balance_one_class(page, "probe");
    balance_one_class(page, "telemetry");
}

static void case_status_page_always_balances(void)
{
    case_begin("case 28: every status reading balances (5.2 item 6, sec 11)");
    setup();
    go_live();

    g_bal_readings = 0;
    g_bal_failures = 0;
    g_bal_held_seen = 0;
    g_bal_depth_seen = 0;
    g_bal_first[0] = 0;
    /*
     * MANY SHORT STEPS, NOT ONE LONG ONE. ft_run() returns as soon as the worker
     * blocks in twai_receive(), so a single ft_run(400000) fires the hook ONCE --
     * which the population check below caught, and which would otherwise have
     * read as a clean pass over one reading.
     *
     * AND IT MUST BE REAL TRAFFIC, not bare turns on an idle bus. This case used to
     * be 400 x ft_run(1000) and nothing else. That covered 40 s of virtual time only
     * because every step rode the blocked receive's 200 ms deadline jump; when that
     * jump was bounded to the turn's grant (g_turn_grant in shim_harness.c) the same
     * loop covered 0.81 s, and the number of readings with `held` set went from 395
     * to ZERO. The case still passed, and mutation H1 -- `held` always reported 0 on
     * the page -- went from caught to surviving. Nothing in the suite said so,
     * because the loop's own cost was what had been providing the coverage.
     *
     * So: feed the interlocks and real VCM commands, which puts inhibit frames in
     * flight and makes `held` and `depth` non-zero at some of the readings, and
     * ASSERT that below rather than assuming it.
     */
    ft_set_step_hook(balance_step_hook);
    uint8_t bal_ctr = 0x40;
    keep_alive(2000000, &bal_ctr);

    /*
     * AND THE `depth` TERM, which real traffic alone does not reach: at this rate a
     * frame is handed to the controller immediately and the queue never holds one, so
     * every reading above has depth 0.
     *
     * AND THE ABORT-AND-REQUEUE ROUTE DOES NOT EXIST IN THIS HARNESS, which cost two
     * wrong attempts and is a fact about the mock worth stating. The driver fake's
     * controller has a queue behind its TX buffer, as the driver has: an inhibit is
     * handed over and completes regardless of a telemetry frame already in flight.
     * Measured -- with a page held for 20 ms, the inhibit's max_queue_us stayed at
     * 1 us and `aborted` stayed 0. So telemetry cannot block an inhibit here and no
     * abort can be provoked. Single-buffer contention is fake_buf's model, over in
     * test/gen_inhibit_sched, and that is where the abort cases live.
     *
     * What reaches `depth` here is two TELEMETRY frames outstanding at once, so the
     * air time has to exceed diag_period_ms and let the next page come due while the
     * current one is still going. Measured at 400 ms: depth 4, held 1, and 1083 of
     * 1303 readings with depth set.
     *
     * 400 ms IS A STRESS VALUE, labelled per spec 12.2: a real 8-byte frame is about
     * 200 us at 500 kbit. It is a knob for reaching a state the identity has to
     * survive, not a rate anything on the truck does, and print_timing_config()
     * prints it with the case so it cannot be quoted as one.
     */
    static const uint32_t DIAG_IDS[] = { 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
    for (size_t k = 0; k < sizeof(DIAG_IDS) / sizeof(DIAG_IDS[0]); k++)
    {
        ft_set_air_time_id(DIAG_IDS[k], 400000);
    }
    keep_alive(3000000, &bal_ctr);
    for (size_t k = 0; k < sizeof(DIAG_IDS) / sizeof(DIAG_IDS[0]); k++)
    {
        ft_set_air_time_id(DIAG_IDS[k], 0);
    }

    for (int i = 0; i < 400; i++)
    {
        ft_run(1000);
    }
    ft_set_step_hook(NULL);

    /*
     * THE POPULATION FIRST. A balance check over zero readings passes, and that
     * is indistinguishable from a clean run -- the empty-filter trap this
     * project's notes open with.
     */
    CHECK(g_bal_readings > 20,
          "only %d status readings were taken, so this case proved nothing; the "
          "step hook is not firing", g_bal_readings);
    /*
     * AND THE POPULATION HAS TO EXERCISE THE TERMS, which counting readings does not
     * establish. `held` and `depth` are 0 on an idle device, so a balance over
     * readings that never saw a frame in flight is arithmetic on zeroes. These two
     * are what make H1 fail here instead of passing.
     */
    CHECK(g_bal_held_seen > 0,
          "not one of %d readings reported held > 0, so the identity's `held` term was "
          "never exercised and a page that always reports held 0 would pass this case; "
          "the case needs frames in flight, not just readings", g_bal_readings);
    CHECK(g_bal_depth_seen > 0,
          "not one of %d readings reported depth > 0, so the `depth` term was never "
          "exercised either", g_bal_readings);
    CHECK(g_bal_failures == 0,
          "%d of %d status readings did not balance. First: %s",
          g_bal_failures, g_bal_readings, g_bal_first);

    /* And the section 11 requirement that the copy be short is a MEASUREMENT on
     * the page, not a claim in a comment -- so the field has to be there. */
    static char page[GI_STATUS_PAGE_CAP];
    gen_inhibit_get_stats_json(page, sizeof(page));
    CHECK(strstr(page, "\"snapshot_us\":") != NULL,
          "the page does not report snapshot_us, so section 11's "
          "\"short enough not to move any 5.2 timing bound\" cannot be checked");

    teardown();
    case_end();
}

/*
 * CASE 29 -- the 0x7F9 skip counts are SINCE ARMING (spec section 10).
 *
 * The reset lives in gi_reset_stats(), which only runs when arming, so gi_init()'s
 * memset hides it on the first arm and only a RE-ARM exercises it. Deleting the
 * reset left every suite green, which is how this case came to exist.
 *
 * It matters for a reader of a truck log rather than for the device: 0x7F9 is
 * differenced across time, and a count that survived a re-arm would make the first
 * page of a new drive carry the previous drive's skips.
 */
static void case_skips_are_since_arming(void)
{
    case_begin("case 29: 0x7F9 skip counts reset on a re-arm (since arming)");
    setup();
    go_live();

    /* Stall an inhibit so it is withdrawn at the VCM's next command -- the same
     * mechanism case 1 uses, and the only way to make a skip here. */
    ft_stall_id(0x051, 1);
    uint8_t ctr = 0x20;
    keep_alive(1500000, &ctr);

    const uint32_t core_w = json_u32("\"skips_withdrawn\":");
    const uint32_t core_l = json_u32("\"skips_late\":");
    CHECK(core_w + core_l >= 1,
          "no skip was produced, so this case proves nothing about the reset: %s",
          stats());

    /*
     * THE PAGE, not just the counter. Find the last 0x7F9 on the wire and check it
     * carries a non-zero count, so the reset below is tested against what a log
     * actually shows rather than against an internal.
     */
    int last_7f9 = -1;
    for (int i = 0; i < ft_wire_count(); i++)
    {
        if (ft_wire(i)->id == 0x7F9) { last_7f9 = i; }
    }
    CHECK(last_7f9 >= 0, "no 0x7F9 page reached the wire at all");
    const uint8_t *d = ft_wire(last_7f9)->data;
    const uint32_t page_w = (uint32_t)d[0] | ((uint32_t)d[1] << 8)
                          | ((uint32_t)d[2] << 16) | ((uint32_t)d[3] << 24);
    const uint32_t page_l = (uint32_t)d[4] | ((uint32_t)d[5] << 8)
                          | ((uint32_t)d[6] << 16) | ((uint32_t)d[7] << 24);
    CHECK(page_w + page_l >= 1,
          "0x7F9 reads 0/0 while the status page reports %u/%u, so the page is not "
          "carrying the counts at all", core_w, core_l);

    /* THE RE-ARM. */
    const int wire_before_rearm = ft_wire_count();
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(10000);

    CHECK(json_u32("\"skips_withdrawn\":") == 0,
          "skips_withdrawn survived the re-arm, so 0x7F9 is not 'since arming' and "
          "a new drive's first page carries the previous drive's skips: %s",
          stats());
    CHECK(json_u32("\"skips_late\":") == 0,
          "skips_late survived the re-arm: %s", stats());

    /* And the next page on the wire says so too. */
    go_live();
    uint8_t ctr2 = 0x40;
    keep_alive(1600000, &ctr2);

    int found_after = -1;
    for (int i = wire_before_rearm; i < ft_wire_count(); i++)
    {
        if (ft_wire(i)->id == 0x7F9) { found_after = i; }
    }
    CHECK(found_after >= 0,
          "no 0x7F9 page was emitted after the re-arm, so the page-level half of "
          "this case did not run");
    const uint8_t *e = ft_wire(found_after)->data;
    uint32_t after = 0;
    for (int i = 0; i < 8; i++) { after |= e[i]; }
    CHECK(after == 0,
          "the 0x7F9 page after a re-arm is not zero: %02X%02X%02X%02X%02X%02X"
          "%02X%02X", e[0], e[1], e[2], e[3], e[4], e[5], e[6], e[7]);

    teardown();
    case_end();
}

/*
 * CASE 30 -- the RESPOND figure is consistent with its offset (spec 12.1).
 *
 * Nothing asserted the VALUE of the `response` histogram anywhere before this: the
 * three earlier mentions are all about it being empty. So a figure that is nonsense
 * relative to the configured offset -- in the one mode whose entire purpose is to
 * measure -- had no cover at all.
 *
 * WHAT THIS CASE DOES NOT COVER, AND CANNOT. It does NOT pin that the probe is
 * stamped at the HANDOVER rather than at the worker iteration entry (422293a). That
 * case was owed and this is not it. MEASURED: with the handover stamp the smallest
 * reported figure is 4003 us against a 4000 us offset; with the iteration-entry
 * stamp it is 4002 us. One microsecond -- one read of the mock clock, which is
 * `g_now++` per call -- and the mutation passes every assertion below.
 *
 * The reasoning that suggested otherwise was wrong in a way worth recording: the
 * iteration entry does NOT precede the due-time wait. gen_inhibit.c spins to the due
 * time in the REACTIVE path, before the probe is queued, so by the time any later
 * iteration reads its clock the due time is already past. Both stamps land after the
 * wait and differ only by the reads between them.
 *
 * An assertion of `>= 4003` would discriminate and would be worse than no test: it
 * would be pinned to the number of clock reads in the mock rather than to anything
 * the firmware guarantees, it would break on any unrelated edit that adds a read,
 * and it would be believed while it did. THE PROPERTY IS TESTABLE ON THE BENCH, not
 * here: the Kvaser hardware-timestamps the probe on the wire, so a capture of it
 * checks the device's figure against a clock that is not the device's.
 * (wican_timing_bench.py, which saved its raw frames per arm for that, was retired
 * on 2026-10-25.)
 */
static void case_respond_figure_matches_its_offset(void)
{
    case_begin("case 30: the RESPOND figure is consistent with its offset");
    setup();

    const uint32_t offset = 4000;    /* well above the per-read clock granularity */
    gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, offset);
    ft_run(20000);

    uint8_t cmd[6];
    for (int i = 0; i < 12; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)i;
        feed(0x051, cmd, 6, 20000);
    }

    /*
     * Read inside the `response` object. json_u32() keys on the first match and
     * "min_us" appears in rx_gap as well, so scoping matters -- an unscoped read
     * would silently answer about the wrong histogram.
     */
    static char page[GI_STATUS_PAGE_CAP];
    gen_inhibit_get_stats_json(page, sizeof(page));
    const char *resp = strstr(page, "\"response\":{");
    CHECK(resp != NULL, "the status page has no response histogram: %s", page);
    if (resp == NULL) { teardown(); case_end(); return; }

    unsigned long count = 0, min_us = 0, max_us = 0;
    const char *p;
    if ((p = strstr(resp, "\"count\":")) != NULL)  { count = strtoul(p + 8, NULL, 10); }
    if ((p = strstr(resp, "\"min_us\":")) != NULL) { min_us = strtoul(p + 9, NULL, 10); }
    if ((p = strstr(resp, "\"max_us\":")) != NULL) { max_us = strtoul(p + 9, NULL, 10); }

    /*
     * THE POPULATION FIRST. An empty histogram satisfies any inequality below, and
     * that is indistinguishable from a pass -- the empty-filter trap this project
     * opens with.
     */
    CHECK(count >= 5,
          "only %lu probe measurements were recorded, so the inequality below "
          "proves nothing", count);

    CHECK(min_us >= offset,
          "the smallest reported RESPOND figure is %lu us against an offset of "
          "%u us. The probe is not queued until its due time has passed, so no "
          "measurement can be shorter than the offset -- a figure below it means "
          "the figure and the offset are not measuring the same interval. %s",
          min_us, offset, stats());

    /*
     * And an upper bound, so the case also fails if the stamp drifts far past the
     * handover (a later iteration, say). One VCM period of slack over the offset is
     * generous on a virtual clock and still an order of magnitude tighter than a
     * whole-iteration error.
     */
    CHECK(max_us < offset + 20000,
          "the largest reported RESPOND figure is %lu us against an offset of "
          "%u us -- too late to be the handover instant: %s",
          max_us, offset, stats());

    teardown();
    case_end();
}

/*
 * CASE 31 -- the RESPOND figure INCLUDES the wait for the transmit buffer
 * (spec 12.1, "timed at driver handover"). Design from the reviewing session.
 *
 * A diag page is given a long air time and is therefore transmitting when a probe
 * falls due. Item 4 is explicit that a frame already transmitting cannot be aborted
 * and the waiting frame waits for it, so the probe's handover is milliseconds after
 * its due time -- and a figure timed at the handover has to show that, while a
 * figure timed when the probe was QUEUED cannot.
 *
 * WHICH REGRESSIONS THIS CATCHES, measured by mutation rather than assumed:
 *
 *   stamp at the instant the probe is QUEUED (the reactive path, before the wait)
 *       CAUGHT -- the figure collapses to about the offset.
 *   stamp at the entry of the iteration that HANDS OVER (the pre-422293a code,
 *   `gi_on_tx_result(..., now, ...)`)
 *       NOT caught, and nothing in emulation catches it. The submit happens inside
 *       the same gs_tick() that advances `handed`, so that iteration's entry and the
 *       submit instant are separated only by the clock reads between them -- 1 us on
 *       a mock whose clock is `g_now++` per call. Delaying the handover moves BOTH
 *       stamps together, which is why this design does not separate them. See
 *       case 30 for the measurement.
 *
 * So this case pins the guarantee, and the 422293a stamp itself remains unpinned in
 * emulation. Both facts are recorded where someone will read them.
 */
static void case_respond_figure_includes_the_buffer_wait(void)
{
    case_begin("case 31: the RESPOND figure includes the wait for the buffer");
    setup();

    /*
     * A diag page that occupies the controller for 20 ms. The pages are the only
     * other frames RESPOND emits, so they are the only thing that can hold the
     * buffer against a probe.
     */
    const int64_t air = 20000;
    ft_set_air_time_id(0x7F1, air);

    const uint32_t offset = 1000;
    gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, offset);
    ft_run(20000);

    uint8_t cmd[6];
    for (int i = 0; i < 90; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 20000);
    }

    static char page[GI_STATUS_PAGE_CAP];
    gen_inhibit_get_stats_json(page, sizeof(page));
    const char *resp = strstr(page, "\"response\":{");
    CHECK(resp != NULL, "the status page has no response histogram");
    if (resp == NULL) { teardown(); case_end(); return; }

    unsigned long count = 0, max_us = 0;
    const char *p;
    if ((p = strstr(resp, "\"count\":")) != NULL)  { count = strtoul(p + 8, NULL, 10); }
    if ((p = strstr(resp, "\"max_us\":")) != NULL) { max_us = strtoul(p + 9, NULL, 10); }

    /*
     * THE POPULATION, AND THE PRECONDITION. Measurements alone are not enough: the
     * case means nothing unless a probe actually waited behind a page, so the
     * figure itself is the evidence that the contention happened. A run where no
     * probe ever coincided with a page would satisfy any floor at the offset.
     */
    CHECK(count >= 10,
          "only %lu probe measurements, so this case proves nothing", count);

    CHECK(max_us > offset + air / 2,
          "the largest RESPOND figure is %lu us, with an offset of %u us and a "
          "page occupying the controller for %lld us. A probe that waited for the "
          "buffer must report that wait -- a figure near the offset means the "
          "measurement was timed when the probe was QUEUED, not when it was handed "
          "to the driver, which is not what spec 12.1 defines. %s",
          max_us, offset, (long long)air, stats());

    CHECK(max_us < offset + air * 2,
          "the largest RESPOND figure is %lu us, more than twice the page's air "
          "time past the offset -- too late to be a handover delayed by one "
          "frame: %s", max_us, stats());

    ft_set_air_time_id(0x7F1, 0);
    teardown();
    case_end();
}

/*
 * CASE 32 -- item 10 catalogue bullet 10, EMULATION HALF: the long arm.
 *
 * "No inhibit after the VCM's next command, tx_queued_behind 0, telemetry present
 * throughout." The bench half is runs/e4_long_arm_422293a.json and the 300 s
 * saturated arms; this is duration with the whole shipped stack in the loop.
 *
 * WHY HERE AND NOT IN THE REPLAY HARNESS. test/gen_inhibit_host's host_runner links
 * gen_inhibit_core.c and nothing else, so the replay scenarios -- the real captures,
 * the 300 s ones included -- never exercise the transmit scheduler. Only this harness
 * compiles gi_sched.c and gen_inhibit.c together with a wire model. "Full-replay"
 * names the bench half; the emulation half can have the duration and the full stack
 * but not the captured traffic, and saying so is better than implying this replays
 * anything.
 *
 * "THROUGHOUT" IS PER WINDOW. A total count of diag pages would pass if every page
 * came out in the first second and none afterwards -- which is the failure the
 * criterion exists for, and precisely what a starved telemetry class looks like. So
 * the arm is divided and every window must carry at least one page.
 *
 * The wire log stops recording silently at 4096 entries, so the long-run assertions
 * use the device's own counters and the wire is read only in a guarded prefix.
 */
static void case_long_arm(void)
{
    case_begin("case 32: the long arm (item 10 bullet 10, emulation half)");
    setup();
    go_live();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };

    /* --- a guarded prefix where the wire log is still evidence ------------- */
    const uint32_t tx_at_prefix_start = json_u32("\"tx_ok\":");
    const int wire_at_prefix_start = ft_wire_count_id(0x051);
    uint8_t ctr = 0;
    uint8_t cmd[6];
    for (int i = 0; i < 200; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(ctr++ & 0x0F);
        feed(0x051, cmd, 6, 10000);
        if ((i % 20) == 0)
        {
            feed(0x592, KEY, 8, 200);
            feed(0x440, CONT, 8, 200);
            feed(0x411, SOC, 8, 200);
            feed(0x617, FLT, 8, 200);
            feed(0x639, SHF, 8, 200); feed_fc();
        }
    }
    CHECK(ft_wire_count() < 4096,
          "the wire log is already full in the prefix, so its counts below prove "
          "nothing");
    const uint32_t tx_prefix = json_u32("\"tx_ok\":") - tx_at_prefix_start;
    const int wire_prefix = ft_wire_count_id(0x051) - wire_at_prefix_start;
    /*
     * AN INEQUALITY, NOT EQUALITY, AND THE DIRECTION IS THE WHOLE POINT. tx_ok may
     * LAG the wire by one frame: the scheduler credits a departure when it observes
     * it, on a worker iteration, so a frame that has left the controller but not yet
     * been observed is on the wire and not yet counted. That is the same lag `held`
     * accounts for in spec 5.2 item 6, and the first version of this assertion
     * demanded equality and failed on it at 198 against 199.
     *
     * What must never happen is the other direction: tx_ok ahead of the wire means a
     * frame that never went out has been credited, which is the item 5 hazard.
     */
    CHECK((int)tx_prefix <= wire_prefix,
          "tx_ok moved by %u while only %d inhibit frames reached the wire: a frame "
          "that never went out has been credited", tx_prefix, wire_prefix);
    CHECK(wire_prefix - (int)tx_prefix <= 1,
          "the wire is %d frames ahead of tx_ok; at most one frame can be awaiting "
          "its completion observation, so a larger gap means departures are going "
          "uncredited", wire_prefix - (int)tx_prefix);

    /* --- the long part, on the unbounded counters -------------------------- */
    const int WINDOWS = 20;
    const int CMD_PER_WINDOW = 500;         /* 5 s of virtual truck time each */
    int quiet_windows = 0;
    uint32_t telem_prev = 0;
    {
        const char *p = strstr(stats(), "\"telemetry\":{");
        if (p != NULL) { p = strstr(p, "\"sent\":"); }
        if (p != NULL) { telem_prev = (uint32_t)strtoul(p + 7, NULL, 10); }
    }

    for (int w = 0; w < WINDOWS; w++)
    {
        for (int i = 0; i < CMD_PER_WINDOW; i++)
        {
            memcpy(cmd, VCM, sizeof(cmd));
            cmd[5] = (uint8_t)(ctr++ & 0x0F);
            feed(0x051, cmd, 6, 10000);
            if ((i % 20) == 0)
            {
                feed(0x592, KEY, 8, 200);
                feed(0x440, CONT, 8, 200);
                feed(0x411, SOC, 8, 200);
                feed(0x617, FLT, 8, 200);
                feed(0x639, SHF, 8, 200); feed_fc();
            }
        }
        uint32_t telem_now = telem_prev;
        const char *p = strstr(stats(), "\"telemetry\":{");
        if (p != NULL) { p = strstr(p, "\"sent\":"); }
        if (p != NULL) { telem_now = (uint32_t)strtoul(p + 7, NULL, 10); }
        if (telem_now == telem_prev) { quiet_windows++; }
        telem_prev = telem_now;
    }

    /* 3. TELEMETRY PRESENT THROUGHOUT. */
    CHECK(quiet_windows == 0,
          "%d of %d five-second windows carried NO diag page. A total would have "
          "hidden this: telemetry present at the start and absent later is exactly "
          "what the criterion is about. %s", quiet_windows, WINDOWS, stats());

    /* 1. NO INHIBIT AFTER THE VCM'S NEXT COMMAND. */
    CHECK(json_u32("\"skipped\":") == 0,
          "the long arm skipped %u inhibit frames: %s",
          json_u32("\"skipped\":"), stats());
    CHECK(json_u32("\"late_on_wire\":") == 0,
          "the long arm reported %u late frames: %s",
          json_u32("\"late_on_wire\":"), stats());
    CHECK(json_u32("\"order_violations\":") == 0,
          "the deadline did not run before every answer: %s", stats());

    /* 2. tx_queued_behind STRUCTURALLY ZERO (spec 5.2 item 3). */
    CHECK(json_u32("\"tx_queued_behind\":") == 0,
          "tx_queued_behind is %u over the long arm: the scheduler handed a second "
          "frame to the driver while one was still there: %s",
          json_u32("\"tx_queued_behind\":"), stats());

    /*
     * AND THE POPULATION, last so the figures above are not a pass over nothing.
     * 10,200 commands at 10 ms is 102 s of virtual truck time.
     */
    const uint32_t tx_total = json_u32("\"tx_ok\":");
    CHECK(tx_total > 9000,
          "only %u inhibit frames went out over the whole arm, so this case did not "
          "run long enough to be a long arm: %s", tx_total, stats());
    /*
     * check_tx_ok_invariant() is deliberately NOT called here: it is bounded by the
     * frame logs and this arm runs past them. The counter-based assertions above are
     * what hold over a long arm, and the guarded prefix is where the wire was
     * compared against tx_ok while that comparison still meant something.
     */

    teardown();
    case_end();
}


/* ------------------------------------------------ replaying a real capture --- */

/*
 * SPEC 5.2 ITEM 10 (2026-10-03): "Emulation replays recorded traffic for its stimulus,
 * not for bus load." This is the reader. It gives real command timing and jitter, real
 * arrival ordering, real arm and key transitions, and the receive-side pressure of
 * dense traffic. IT GIVES NO BUS LOAD: controller_advance() completes our frames from
 * our own queue head plus air_time_for(id), and a delivered frame enters that
 * calculation nowhere. A load-dependent criterion needs the bench.
 *
 * THE PIN (spec 12.4, widened 2026-10-03): the scenario is rebuilt from a capture
 * through the project's parser and is not in git, so the case records a checksum of
 * what it ran on. FNV-1a 64 rather than sha256 -- it runs here in C and the spec says
 * "checksum".
 * Stimulus lines FAIL on a mismatch; comment lines are a notice, exactly as
 * run_tests.py's pin behaves.
 */
/*
 * The shim's own stimulus first, then the host harness's. Two directories because
 * run_tests.py enumerates everything in ITS scenarios/ -- a file there with no golden
 * is reported as missing one, and the all-IDs long-arm scenario made host_runner exit
 * 2 on the length of its per-ID comment line. The fallback keeps the eight existing
 * replays usable from here without copying them.
 */
#define SCN_DIR  "scenarios/"
#define SCN_DIR2 "../gen_inhibit_host/scenarios/"
#define PIN_FILE "stimulus.fnv"

static uint64_t fnv1a_init(void) { return 1469598103934665603ULL; }

static uint64_t fnv1a_add(uint64_t h, const char *s)
{
    while (*s)
    {
        h ^= (unsigned char)*s++;
        h *= 1099511628211ULL;
    }
    return h;
}

typedef struct
{
    long     frames;            /* `f` lines delivered */
    /*
     * HOW FAR THE REPLAY FELL BEHIND, in microseconds, not how often the clock had
     * moved past a target. The capture delivers many frames at the same instant, so
     * "already passed" fires for all but the first of each burst -- 463,307 of 706,283
     * steps, nearly all of them behind by a microsecond or two. The maximum is what
     * says whether recorded timing is being reproduced.
     */
    int64_t  max_late_us;
    int64_t  max_late_at_us;    /* capture offset where the worst one happened */
    long     late_over_1ms;     /* how many excursions exceeded a millisecond */
    long     max_late_frame;    /* frame index of the worst one */
    /*
     * WHAT THE WORKER'S TURNS COST, summed, with the count beside it. Measured rather
     * than inferred: the per-turn figure is these two divided, not a maximum reread as
     * an average, which is the mistake that sent the whole clock investigation wrong.
     */
    int64_t  drain_cost_us;
    long     drain_turns;
    int64_t  span_us;           /* last frame's offset */
    uint64_t stim_fnv;
    uint64_t head_fnv;
} scn_result_t;

static uint8_t hexnib(char c)
{
    if (c >= '0' && c <= '9') { return (uint8_t)(c - '0'); }
    if (c >= 'a' && c <= 'f') { return (uint8_t)(c - 'a' + 10); }
    if (c >= 'A' && c <= 'F') { return (uint8_t)(c - 'A' + 10); }
    return 0;
}

/*
 * Replay `name`.scn. Returns false if the file is missing, which the caller must treat
 * as a failure rather than an empty run -- a replay case over no frames would satisfy
 * every criterion it checks.
 */
static bool replay_scn(const char *name, scn_result_t *out,
                       int64_t window_us, void (*on_window)(int w))
{
    char path[512];
    snprintf(path, sizeof(path), "%s%s.scn", SCN_DIR, name);
    FILE *fh = fopen(path, "r");
    if (fh == NULL)
    {
        snprintf(path, sizeof(path), "%s%s.scn", SCN_DIR2, name);
        fh = fopen(path, "r");
    }
    if (fh == NULL) { return false; }

    memset(out, 0, sizeof(*out));
    out->stim_fnv = fnv1a_init();
    out->head_fnv = fnv1a_init();

    const int64_t base = ft_now();
    int next_window = 1;
    static char line[512];
    while (fgets(line, (int)sizeof(line), fh) != NULL)
    {
        if (line[0] == '#')
        {
            out->head_fnv = fnv1a_add(out->head_fnv, line);
            continue;
        }
        if (line[0] == 'm')                 /* mode <at_us> <mode> <offset_us> */
        {
            long at = 0, mode = 0, off = 0;
            if (sscanf(line, "mode %ld %ld %ld", &at, &mode, &off) == 3)
            {
                out->stim_fnv = fnv1a_add(out->stim_fnv, line);
                const int64_t target = base + at;
                if (target > ft_now()) { ft_run(target - ft_now()); }
                gen_inhibit_set_mode((gen_inhibit_mode_t)mode, (uint32_t)off);
            }
            continue;
        }
        if (line[0] != 'f') { continue; }

        long us = 0, dlc = 0;
        char idbuf[16], hexbuf[33];
        if (sscanf(line, "f %ld %15s %ld %32s", &us, idbuf, &dlc, hexbuf) != 4)
        {
            continue;
        }
        out->stim_fnv = fnv1a_add(out->stim_fnv, line);

        const uint32_t id = (uint32_t)strtoul(idbuf, NULL, 16);
        uint8_t data[8] = { 0 };
        const size_t hl = strlen(hexbuf);
        for (size_t i = 0; i + 1 < hl && i / 2 < 8; i += 2)
        {
            data[i / 2] = (uint8_t)((hexnib(hexbuf[i]) << 4) | hexnib(hexbuf[i + 1]));
        }

        const int64_t target = base + us;
        if (target > ft_now())
        {
            ft_run(target - ft_now());
        }
        else
        {
            const int64_t behind = ft_now() - target;
            if (behind > 1000) { out->late_over_1ms++; }
            if (behind > out->max_late_us)
            {
                out->max_late_us = behind;
                out->max_late_at_us = us;
                out->max_late_frame = out->frames;
            }
        }
        ft_deliver(id, data, (uint8_t)(dlc > 8 ? 8 : dlc));
        out->frames++;
        out->span_us = us;

        /*
         * DRAIN BEFORE TIME MOVES ON. The worker consumes one frame per turn, and the
         * capture delivers 706,283 frames at 242,977 distinct timestamps -- bursts of
         * up to 12. Advancing after one turn left the rest of each burst in the queue
         * to be overwritten, which is why the core saw 242,974 frames: exactly one per
         * timestamp.
         *
         * The condition matters as much as the loop. A turn on a NON-EMPTY queue
         * returns a frame immediately and costs nothing; a turn on an empty one makes
         * the worker block in twai_receive and burn a full receive timeout of virtual
         * time. An unconditional turn per frame reported 353,141 diag pages and
         * 140,959 s of drift over a 300 s capture.
         */
        /*
         * DRAINS TO EMPTY, which it could not safely do before the mock was fixed.
         *
         * It used to leave ONE frame pending on purpose: draining to empty let the
         * worker re-enter a blocking twai_receive, and fake_twai then advanced g_now
         * to THAT call's deadline -- GEN_INHIBIT_RX_TIMEOUT_MS, 200 ms -- "if nothing
         * else does". The clock jumped 200 ms, the next ~470 frames of capture had
         * targets already in the past and arrived as one clump of ~20 commands inside
         * 50 us, and the device tripped 7 on four phantom skips. The rx_gap histogram
         * showed it: 28,495 gaps under 50 us against 1,496 over 12.8 ms, with a
         * correct mean of 10,003 us.
         *
         * THAT COST A CRITERION. `ontime` is credited only when the receive queue is
         * empty at the completion, so a frame deliberately left pending held
         * rx_backlog >= 1 at most completions BY CONSTRUCTION and the verified-on-time
         * proportion sat at 7,011 of 29,977 against the bench's 8,976 of 8,983.
         *
         * A blocked receive now advances the clock no further than the turn the test
         * granted it (see g_turn_grant in shim_harness.c), so emptying the queue is safe
         * and the device is asked the same question the bench asks it.
         */
        while (ft_rx_pending() > 0)
        {
            const int64_t before = ft_now();
            ft_run(0);
            out->drain_cost_us += ft_now() - before;
            out->drain_turns++;
        }

        /* Window boundaries by REPLAY time, not by frame count: the criterion is
         * about telemetry over the arm's duration, and the frame rate varies. */
        if (on_window != NULL && window_us > 0
            && us >= (int64_t)next_window * window_us)
        {
            on_window(next_window - 1);
            next_window++;
        }
    }
    fclose(fh);
    return true;
}

/*
 * Check the replayed stimulus against the pin, or write it. The pin lives beside the
 * harness because a replay-driven case has no golden to hang a checksum on -- spec 12.4
 * as widened on 2026-10-03.
 */
static bool g_pin_write_mode;

static void pin_stimulus(const char *name, const scn_result_t *r)
{
    char want_stim[32] = { 0 }, want_head[32] = { 0 };
    char nm[128];
    bool found = false;
    FILE *fh = fopen(PIN_FILE, "r");
    if (fh != NULL)
    {
        static char line[256];
        while (fgets(line, (int)sizeof(line), fh) != NULL)
        {
            if (line[0] == '#') { continue; }
            if (sscanf(line, "%31s %31s %127s", want_stim, want_head, nm) == 3
                && strcmp(nm, name) == 0)
            {
                found = true;
                break;
            }
        }
        fclose(fh);
    }

    char have_stim[32], have_head[32];
    snprintf(have_stim, sizeof(have_stim), "%016llx",
             (unsigned long long)r->stim_fnv);
    snprintf(have_head, sizeof(have_head), "%016llx",
             (unsigned long long)r->head_fnv);

    if (g_pin_write_mode)
    {
        FILE *w = fopen(PIN_FILE, "a");
        if (w != NULL)
        {
            fprintf(w, "%s  %s  %s\n", have_stim, have_head, name);
            fclose(w);
        }
        printf("           pinned %s stimulus=%s header=%s\n",
               name, have_stim, have_head);
        return;
    }

    CHECK(found,
          "%s is not pinned. A replay-driven case records a checksum of the stimulus "
          "it ran on (spec 12.4): run `./shim_test --pin-stimulus` once, after "
          "checking the scenario is the one you mean", name);
    if (!found) { return; }
    CHECK(strcmp(have_stim, want_stim) == 0,
          "%s STIMULUS does not match the pin: ran %s, pinned %s. The scenario was "
          "regenerated and the frames differ, so this case is not measuring what it "
          "was written against. replay_stimulus_delta.py shows what moved",
          name, have_stim, want_stim);
    if (strcmp(have_head, want_head) != 0)
    {
        printf("           NOTE: %s header text differs from the pin (frames "
               "identical) -- a coverage note may have been reworded or lost\n",
               name);
    }
}

/*
 * CASE 33 -- item 10 bullet 10's EMULATION HALF, as a replay of real traffic
 * (spec 5.2 item 10, ruled 2026-10-03).
 *
 * 300 s of scottsvalley_armable_300s.log -- the capture the bench long arm replays --
 * through core + gi_sched + the device HAL, at the recorded timing, reproduced to
 * within 6 us. Case 32 is the synthetic equivalent and stays; this one exists because
 * a synthetic run misses real command timing and jitter, real arrival ordering, and
 * the arm and key transitions the truck actually produced.
 *
 * IT REPLAYS ALL 706,283 FRAMES, every ID, and reproduces the recorded timing to
 * within 63 us with no excursion over a millisecond. Getting there took three wrong
 * diagnoses of mine, and the one that matters is recorded in the drain loop below: the
 * worker consumes ONE frame per turn, and draining to EMPTY let it re-enter a blocking
 * receive that advances the clock 200 ms. The mock clock itself is cheap -- 3.5 us per
 * turn, measured by summing the turns rather than reading a maximum as an average,
 * which is how I got "1235 us per frame" wrong and sent a spec requirement after a
 * clock that was fine.
 *
 * THE SPEC'S FIVE ACCEPTANCE CRITERIA for the emulation half, in its order (:1035):
 * every ID; mock loss 0; verified-on-time comparable to the bench; every existing case
 * passes; the latest mutation rounds still catch what they caught. The first four hold.
 * The fifth is the reviewing session's to score, and it is NOT a number this file can
 * claim -- H1 went from caught to surviving once this case's clock behaviour changed,
 * which is exactly what that criterion exists to notice.
 *
 * THE VERIFIED-ON-TIME ONE -- the THIRD, not the fifth, which an earlier version of this
 * comment got wrong -- took a mock fix, and it is worth knowing which way it now leans. `ontime`
 * is credited only when the receive queue is empty at the completion. The drain used
 * to leave one frame pending on purpose -- the only way to stop the 200 ms clock jump
 * -- so rx_backlog >= 1 at most completions BY CONSTRUCTION and the proportion sat at
 * 7,011 of 29,977 against the bench's 8,976 of 8,983. Since a blocked receive stops at
 * the turn's grant (g_turn_grant in shim_harness.c) the drain empties the queue and the
 * proportion is 29,977 of 29,977.
 *
 * READ THAT NUMBER WITH CARE: IT IS NOW CONSTRUCTED THE OPPOSITE WAY. The drain empties
 * the queue before each completion is judged, so rx_backlog is 0 by construction and
 * this case can no longer produce an unverified completion at all. The bench produces 7
 * of them, and the device's unverified accounting -- the count and its largest backlog
 * -- therefore has NO cover HERE any more, where it previously had 22,966 samples.
 * (Those counters are status-page telemetry and feed no trip: rx_backlog's only effect
 * is the ontime / ontime_unverified / unverified_max_backlog split in
 * note_left_controller. An earlier version of this comment said trip 7 read them, which
 * is wrong -- trip 7 reads skips, TX_FAILED and refusal.) 100 % verified is not a better
 * result than the bench's 99.92 %; it is a different question being asked. Case 34
 * builds the non-empty-backlog condition this one cannot.
 *
 * WHAT IT DOES NOT TEST: bus load. Spec item 10 is explicit -- a replay gives stimulus
 * and no load, because controller_advance() completes our frames from our own queue
 * head plus air_time_for(id) and a delivered frame enters that nowhere. The timing
 * line printed with this case shows the defaults, which is the honest declaration: no
 * contention was configured. A load-dependent criterion needs the bench.
 */
static int g_la_quiet_windows;
static uint32_t g_la_telem_prev;
static int g_la_windows_seen;

static uint32_t telem_sent_now(void)
{
    const char *p = strstr(stats(), "\"telemetry\":{");
    if (p != NULL) { p = strstr(p, "\"sent\":"); }
    return (p != NULL) ? (uint32_t)strtoul(p + 7, NULL, 10) : 0;
}

static void la_window(int w)
{
    (void)w;
    const uint32_t now = telem_sent_now();
    if (now == g_la_telem_prev) { g_la_quiet_windows++; }
    g_la_telem_prev = now;
    g_la_windows_seen++;
}

static void case_long_arm_replay(void)
{
    case_begin("case 33: the long arm, replaying real traffic (bullet 10)");
    case_budget(240, "replays 706,283 frames of a real 300 s capture");
    setup();

    g_la_quiet_windows = 0;
    g_la_windows_seen = 0;
    g_la_telem_prev = 0;

    scn_result_t r;
    const bool ok = replay_scn("replay-longarm-300s-all", &r, 15000000, la_window);
    CHECK(ok,
          "test/gen_inhibit_shim/scenarios/replay-longarm-300s-all.scn is "
          "missing. It is generated, not in git -- see this harness's README "
          "for the from_capture.py line that builds it, and pass --all-ids");
    if (!ok) { teardown(); case_end(); return; }

    /*
     * THE POPULATION AND THE PIN, before any criterion. A replay over no frames
     * satisfies everything below, and a replay over the WRONG frames satisfies it
     * just as well while measuring something else.
     */
    CHECK(r.frames > 700000,
          "only %ld frames were replayed; the capture has 706,283, so this did not "
          "run the arm it claims to", r.frames);
    CHECK(r.span_us > 295000000,
          "the replay spans only %lld us; the capture is 300 s, so the arm is short",
          (long long)r.span_us);
    pin_stimulus("replay-longarm-300s-all", &r);

    /*
     * The clock advances on every read, so a frame's instant can already have passed
     * by the time we reach it. A few is noise; many would mean the replay is
     * compressing its own timeline and the "real timing" claim is false.
     */
    CHECK(r.max_late_us < 20000,
          "the replay fell up to %lld us behind the recorded timing, which is more "
          "than a VCM period -- the stimulus is being compressed rather than "
          "reproduced", (long long)r.max_late_us);

    /* 3. TELEMETRY PRESENT THROUGHOUT, per 15 s window. */
    CHECK(g_la_windows_seen >= 15,
          "only %d windows were sampled over a 300 s arm", g_la_windows_seen);
    CHECK(g_la_quiet_windows == 0,
          "%d of %d windows carried no diag page: telemetry present at the start and "
          "absent later is what this criterion is about, and a total would hide it",
          g_la_quiet_windows, g_la_windows_seen);

    /* 1. NO INHIBIT AFTER THE VCM'S NEXT COMMAND. */
    CHECK(json_u32("\"late_on_wire\":") == 0,
          "%u inhibit frames went out late over the replay: %s",
          json_u32("\"late_on_wire\":"), stats());
    /* Spec 5.2's criterion "with no skips" (user, 2026-11-23). */
    CHECK(json_u32("\"skipped\":") == 0,
          "%u inhibit frames were skipped over the replay: %s",
          json_u32("\"skipped\":"), stats());
    CHECK(json_u32("\"order_violations\":") == 0,
          "the deadline did not run before every answer: %s", stats());

    /* 2. tx_queued_behind STRUCTURALLY ZERO (spec 5.2 item 3). */
    CHECK(json_u32("\"tx_queued_behind\":") == 0,
          "tx_queued_behind is %u: the scheduler handed a second frame to the driver "
          "while one was still there: %s",
          json_u32("\"tx_queued_behind\":"), stats());

    /*
     * 4. THE VERIFIED-ON-TIME FIGURE, ASSERTED RATHER THAN PRINTED.
     *
     * This is the spec's THIRD acceptance criterion for the emulation half (~:1037),
     * not the fifth -- the fifth is the mutation rounds. It was only ever printed
     * here, which is why two mutations survived while the suite stayed green: the
     * drain reverted to leaving one frame pending (ontime 7,011 + 22,966), and both
     * backlog call sites forced to 1 (ontime 0 + unverified 29,977). A figure nobody
     * asserts is not a criterion, it is a log line.
     *
     * The construction makes it exactly checkable: the reader drains the receive
     * queue to EMPTY before each completion is judged, so every completion must be
     * verifiable and `unverified` must be 0. If that ever stops holding, either the
     * drain changed or the backlog stopped reaching the scheduler -- both of which
     * are things this case should fail for.
     */
    const uint32_t la_ontime = json_u32("\"ontime\":");
    const uint32_t la_unver  = json_u32("\"ontime_unverified\":");
    const uint32_t la_sent   = json_u32("\"tx_ok\":");
    CHECK(la_unver == 0,
          "%u of %u completions could not be verified on time, but the reader drains "
          "the receive queue empty before judging one, so the backlog should be 0 at "
          "every completion: either the drain no longer empties it or msgs_to_rx is "
          "not reaching the scheduler: %s",
          la_unver, la_ontime + la_unver, stats());
    CHECK(la_ontime == la_sent,
          "%u completions were credited on time against %u frames transmitted; under "
          "an empty-queue drain every transmitted inhibit must be verifiable: %s",
          la_ontime, la_sent, stats());

    /*
     * COMMAND LOSS IS BOUNDED, NOT IGNORED. The bench receives every command with
     * ctr_bad 0; here about 8 % of the counter steps are bad because the mock worker
     * cannot always keep up and the receive queue overflows in bursts. That does not
     * invalidate the criteria above -- they are about what WE transmitted, and a
     * missed command simply means one fewer answer -- but it is a fidelity gap that
     * must not be allowed to grow quietly into a case that replays almost nothing.
     */
    const uint32_t ctr_bad = json_u32("\"ctr_bad\":");
    const uint32_t ctr_ok = json_u32("\"ctr_ok\":");
    CHECK(ctr_bad < (ctr_ok + ctr_bad) / 5,
          "%u of %u counter steps were bad -- the harness is losing more than a fifth "
          "of the commands, so this replay is no longer reproducing the capture",
          ctr_bad, ctr_ok + ctr_bad);

    /*
     * AND THE DEVICE ACTUALLY TRANSMITTED. Real traffic drives the gate, so a capture
     * whose window never satisfies the interlocks would run all 706,283 frames and
     * assert nothing -- every criterion above is vacuous at tx_ok 0.
     */
    const uint32_t tx = json_u32("\"tx_ok\":");
    CHECK(tx > 25000,
          "only %u inhibit frames went out over 300 s of real traffic (the capture "
          "carries 29,992 commands on 0x051), so the gate did not stay open and the "
          "criteria above were not exercised: %s", tx, stats());

    /*
     * REPORT WHAT IT RAN, not just that it passed. A case this large whose only
     * output is a pass tells a reader nothing about whether the arm was healthy,
     * and these figures are the first thing anyone comparing it against the bench
     * long arm will want.
     */
    printf("           replayed %ld frames over %lld s, max %lld us behind "
           "(at capture offset %lld us, frame %ld; %ld excursions over 1 ms)\n",
           r.frames, (long long)(r.span_us / 1000000),
           (long long)r.max_late_us, (long long)r.max_late_at_us,
           r.max_late_frame, r.late_over_1ms);
    printf("           worker turns %ld costing %lld us total, %.1f us per turn\n",
           r.drain_turns, (long long)r.drain_cost_us,
           r.drain_turns ? (double)r.drain_cost_us / (double)r.drain_turns : 0.0);
    printf("           tx_ok %u, ctr_ok %u, ctr_bad %u, ontime %u + unverified "
           "%u, diag %u\n",
           json_u32("\"tx_ok\":"), json_u32("\"ctr_ok\":"),
           json_u32("\"ctr_bad\":"), json_u32("\"ontime\":"),
           json_u32("\"ontime_unverified\":"), telem_sent_now());

    teardown();
    case_end();
}

/*
 * CASE 27 -- D8's wiring: a mode change while a frame is really in the
 * controller.
 *
 * sched_test pins gs_rearm() itself. This pins that gen_inhibit.c CALLS it: the
 * reviewing session's round 13 swapped gs_rearm() for gs_init() at the mode
 * change and every suite stayed green, here included.
 *
 * A diag page with a long air time is in the controller when the mode changes. If
 * the scheduler forgets it, the next frame is handed to twai_transmit() while the
 * old one is still there -- which is the FIFO inversion item 3 exists to prevent
 * -- and the departure of the old frame is credited to the new one.
 *
 * ft_ll_removed() and the wire log are what can see this; tx_ok alone cannot,
 * because a mis-credited completion still looks like a completion.
 */
static void case_mode_change_keeps_the_held_frame(void)
{
    case_begin("case 27: a mode change does not forget a frame in the driver");
    setup();
    go_live();

    /*
     * Long enough that the page is unambiguously still in the driver when the
     * mode changes below: the diag IDs are the only frames whose air time a test
     * can stretch without touching the inhibit path.
     */
    ft_set_air_time_id(0x7F1, 120000);
    ft_set_air_time_id(0x7F2, 120000);
    ft_set_air_time_id(0x7F3, 120000);
    ft_set_air_time_id(0x7F8, 120000);

    /*
     * DRIVEN TO THE CONDITION, NOT TIMED INTO IT. The mode change has to land
     * while a page is genuinely in the driver, and "queued but not yet on the
     * wire" is that condition exactly. A fixed keep_alive would make this case
     * pass or fail on scheduling luck.
     */
    uint8_t ctr = 0x70;
    bool in_driver = false;
    for (int i = 0; i < 60 && !in_driver; i++)
    {
        keep_alive(10000, &ctr);
        for (unsigned k = 0; k < sizeof(DIAG) / sizeof(DIAG[0]); k++)
        {
            if (ft_sent_count_id(DIAG[k]) > ft_wire_count_id(DIAG[k]))
            {
                in_driver = true;
                break;
            }
        }
    }
    CHECK(in_driver,
          "no diag page was ever in the driver un-completed, so the mode change "
          "below cannot land on one and the case is vacuous: %s", stats());

    /*
     * THE MODE CHANGE, with the page still in the controller. Back into INHIBIT,
     * which is the INHIBIT->INHIBIT re-arm gi_sched.h names: the counters and
     * queues are per-arm, what the hardware holds is not.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    keep_alive(400000, &ctr);

    /*
     * ITEM 3, AND IT IS THE WHOLE CASE. The driver fake models the driver's real queue,
     * so a frame handed over while the controller still holds one is ACCEPTED and
     * queues behind it -- no refusal, no lost frame, no wire violation, and the
     * inhibit delayed by the page's air time. The first version of this case
     * asserted all the things that stay true through that, and D8a survived it.
     */
    CHECK(ft_max_inflight() <= 1,
          "%d of our frames were in the driver at once. A mode change that "
          "forgets the frame the controller is holding hands the next one over "
          "immediately, and twai_transmit queues it BEHIND the old one -- the "
          "priority inversion spec 5.2 item 3 exists to prevent (defect D8): %s",
          ft_max_inflight(), stats());
    CHECK(ft_wire_violations() == 0,
          "the driver was handed a frame that must never reach the wire");
    teardown();
    case_end();
}

/*
 * CASE 34 -- A KNOWN RECEIVE BACKLOG IS COUNTED, AND AT BOTH CALL SITES.
 *
 * Spec 5.2's on-time counts are split: `ontime` is a completion the device could
 * verify because its receive queue was empty at that instant, `ontime_unverified` one
 * it could not, with `unverified_max_backlog` the worst backlog behind one. The split
 * is the only thing rx_backlog does (gi_sched.c, note_left_controller) -- it feeds no
 * trip and no abort. It is status-page telemetry, and its value is that a reader can
 * tell "we answered in time" from "we think we answered in time".
 *
 * WHY THIS CASE EXISTS. The reviewing session's round 15 showed that zeroing the
 * backlog at EITHER call site left the entire shim suite green:
 *   U1  gs_command_received(..., 0)  -- survived
 *   U2  gs_tick(..., 0)              -- survived
 * Nothing checked that can_msgs_to_rx() reaches the scheduler at all. Case 33 cannot
 * see it: it drains the queue empty before judging a completion, so a backlog forced
 * to zero is indistinguishable from the truth there. This case builds the opposite
 * condition on purpose.
 *
 * AN ALWAYS-ZERO BACKLOG IS THE DANGEROUS DIRECTION. It makes every completion read as
 * verified, which is the flattering answer: a log would claim the device confirmed
 * every answer against an empty queue when it had frames waiting and could confirm
 * nothing.
 *
 * TWO PHASES, one per call site. note_left_controller() is reached from gs_tick() on
 * the periodic path and from gs_command_received() when the next command is dequeued,
 * and one assertion cannot tell which credited a completion -- so each phase is
 * arranged to be noticed by one of them and asserted on its own.
 *
 * CHANGED 2026-11-23 (spec 7 trip 7, user). The two call sites no longer take a
 * count: gi_sched reads it through the HAL (dev_rx_waiting()) right after it sees
 * the completion, and the verdict waits until the worker has removed the frames
 * counted. U1 and U2 have nothing left to mutate. Both phases still hold as
 * written: in phase A the completion is seen at the first filler's dequeue with 5
 * frames behind, and the frame is credited after those 5, none of them a 0x051. In
 * phase B it is seen after the next command was dequeued, so the 6 frames behind
 * that command can not include it, and the deadline credits it with frames
 * waiting. Cases 63-68 test the new rule itself.
 */
static void case_backlog_reaches_the_scheduler(void)
{
    case_begin("case 34: a known receive backlog is counted (both call sites)");
    setup();
    go_live();

    static const uint8_t FLT[8] = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    uint8_t cmd[6];
    uint8_t ctr = 0x60;

    const uint32_t unver_start = json_u32("\"ontime_unverified\":");

    /*
     * PHASE A -- the completion is noticed on the PERIODIC path (gs_tick).
     *
     * Queue a command with filler BEHIND it, so the worker takes the 0x051 first and
     * frames are still waiting when our answer completes. The answer's air time is
     * the default 200 us, far shorter than the gap to any next command, so the tick
     * is what finds it.
     */
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    for (int i = 0; i < 6; i++) { ft_deliver(0x617, FLT, 8); }

    /*
     * Turns, not time: each one lets the worker take exactly one frame, so the
     * backlog falls by one per turn and is still non-zero when the answer completes.
     */
    for (int i = 0; i < 8; i++) { ft_run(500); }

    const uint32_t unver_a = json_u32("\"ontime_unverified\":");
    const uint32_t backlog_a = json_u32("\"unverified_max_backlog\":");
    CHECK(unver_a > unver_start,
          "a command was answered with %d frames still queued behind it and the "
          "device counted the completion as verified on time; msgs_to_rx is not "
          "reaching gs_tick: %s", 6, stats());
    /*
     * THE DEPTH, EXACTLY, not just "non-zero". A mutation flattening the backlog to 1
     * at both call sites passed an earlier `>= 1` here: it kept the unverified verdict
     * while discarding the depth, which is the only thing unverified_max_backlog is
     * for -- how far behind the dequeue actually was.
     *
     * 5 = the 6 filler frames delivered behind the command, less the one consumed by
     * the turn that carries the credit. If the harness's turn accounting changes, this
     * is to be re-derived from the new accounting and re-stated, NOT relaxed to an
     * inequality; the inequality is what let the mutation through.
     */
    CHECK(backlog_a == 5,
          "the largest unverified backlog reads %u, expected 5 (6 frames delivered "
          "behind the command, less the one the crediting turn consumed); the depth is "
          "not being carried faithfully: %s", backlog_a, stats());

    /*
     * PHASE B -- a completion credited at the step where the NEXT COMMAND is dequeued,
     * with frames queued behind it.
     *
     * WHAT THIS PHASE DOES NOT DO, stated because an earlier version of this comment
     * claimed it did: it does not isolate gs_command_received's call site, and it
     * cannot. THE ORDER IS sched_advance() AT gen_inhibit.c:1234 FIRST, THEN
     * gs_command_received() AT :1257 -- so the tick inside sched_advance() sees every
     * completion before the command path does. I originally had that the other way
     * round and built this phase on it, expecting a frame completing while the worker
     * was parked to be seen first by gs_command_received.
     *
     * Measured, and the trace is IDENTICAL on a clean build and with
     * gs_command_received's backlog forced to 0:
     *
     *   t=414262  unver=12  pending=1   command delivered
     *   t=414771  unver=12  pending=0   our answer handed to the controller
     *   t=415783  unver=12  pending=0   worker parked; the 200 us air time elapses
     *   t=415789  unver=12  pending=7   next command + 6 filler delivered
     *   t=416298  unver=13  pending=6   the completion is credited HERE
     *
     * THE CREDIT LANDS AT THE DEQUEUE STEP, AND gs_tick IS WHAT TAKES IT -- because of
     * the call ORDER, which I first had backwards. gen_inhibit.c:1234 runs
     * sched_advance(t_rx), and that tick credits the completion, BEFORE
     * gs_command_received at :1257; the comment at :1228 states it outright ("collect a
     * completion before anything judges the frame"). fake_twai's controller moved only
     * at turn boundaries, so by the time :1257 ran, `held` was already false and its
     * completion branch was never entered at all.
     *
     * SINCE PORT STEP 1b THE MODEL IS NOT THAT ONE. The shared driver fake brings its
     * controller up to the clock's now at every driver call, and the firmware's own
     * clock reads move the clock (1 us each, shim_harness.c), so a completion between
     * the two status reads is no longer excluded by the model. Whether this phase now
     * reaches gs_command_received's completion branch has not been measured on it; the
     * trace above and the paragraphs below are from fake_twai.
     *
     * So there is no mystery and nothing "frees the frame in the gap" -- there is no
     * gap. An earlier version of this comment said the frame became free between the
     * two calls and that what freed it was not established. That was the reversed
     * order, and it is wrong.
     *
     * CONSEQUENCE: zeroing the backlog at gs_command_received's call site is a
     * DOCUMENTED SURVIVOR BY CALL ORDER, not an open gap -- that branch is unreachable
     * from E1, and on the device it is entered only when the controller finishes a
     * frame in the microseconds between the two status reads. Zeroing it at gs_tick's
     * call site IS caught, here and in phase A.
     *
     * A hook completing the head on the Nth twai_get_status_info would reach it, and is
     * deliberately NOT added: it would exist only to reach a branch no test can
     * otherwise reach, which shapes the model to the test rather than to the device.
     */
    const uint32_t unver_b_start = json_u32("\"ontime_unverified\":");

    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    ft_run(500);        /* dequeued; our answer is handed to the controller */
    ft_run(1000);       /* that tick saw it outstanding; the worker then parks in the
                         * receive and the 200 us air time elapses while it is there */

    /*
     * The next command, with filler behind it so the backlog is non-zero. The parked
     * receive returns this inside the iteration whose tick has already run, so
     * gs_command_received is the first to see the completion.
     */
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    for (int i = 0; i < 6; i++) { ft_deliver(0x617, FLT, 8); }
    ft_run(500);

    CHECK(json_u32("\"ontime_unverified\":") > unver_b_start,
          "an answer that completed while the worker was parked, and was credited at "
          "the step that dequeued the next command, was booked verified on time with "
          "6 frames still queued behind it; the backlog is not reaching the scheduler "
          "on that path: %s",
          stats());

    /*
     * AND THE PAGE STILL BALANCES through all of it -- the terms above are only
     * meaningful if the identity they sit in holds.
     */
    g_bal_readings = 0;
    g_bal_failures = 0;
    g_bal_first[0] = 0;
    balance_step_hook();
    CHECK(g_bal_failures == 0,
          "the status page does not balance after a backlogged arm: %s", g_bal_first);

    teardown();
    case_end();
}


/*
 * CASES 35 AND 36 -- spec section 11, "Uptime and reset reason are reported"
 * (user, 2026-10-09).
 *
 * WHY A SHIM CASE AT ALL, when the tester checks both fields on hardware. The
 * bench can see that uptime rises and that a forced reset reads as a drop; what
 * it cannot practically reach is the NAMING, because producing a BROWNOUT or a
 * CPU_LOCKUP on demand means abusing the supply or crashing the chip. So the
 * device proves the field moves and these two prove it is spelled right, which
 * is the half a bench run would quietly skip.
 *
 * The unknown-value case is the one that earns its keep. `reset_reason_name()`
 * has no `default:` that maps to a name, deliberately -- a reason ESP-IDF adds
 * later must surface as a number rather than be filed under "UNKNOWN" -- and
 * that is a rule about code nobody has written yet, so nothing on the bench can
 * ever exercise it. If someone adds a tidy-looking `default: "UNKNOWN"`, this is
 * what objects.
 */
static void case_uptime_rises_and_the_reason_is_named(void)
{
    case_begin("case 35: uptime rises and the reset reason is named (spec 11)");
    ft_set_reset_reason(ESP_RST_BROWNOUT);
    setup();
    go_live();
    ft_run(20000);

    CHECK(json_has("\"reset_reason\":\"BROWNOUT\""),
          "the page does not name this boot's reset reason BROWNOUT. Without "
          "the name, an uptime drop says a reboot happened and nothing says "
          "whether the supply or the firmware caused it -- which is the "
          "question spec 11 added the field for");

    const uint32_t first = json_need("\"uptime_ms\":");
    ft_run(50000);
    const uint32_t second = json_u32("\"uptime_ms\":");
    CHECK(second > first,
          "uptime_ms did not rise across 50 ms of virtual time (%lu, then "
          "%lu). A field that does not rise cannot make a DROP mean a reboot, "
          "and a frozen counter reads exactly like a device that never "
          "rebooted", (unsigned long)first, (unsigned long)second);

    teardown();
    case_end();
    ft_set_reset_reason(ESP_RST_POWERON);
}

static void case_unknown_reset_reason_is_a_number(void)
{
    case_begin("case 36: an unrecognised reset reason reports its number");
    ft_set_reset_reason((esp_reset_reason_t)99);
    setup();
    go_live();
    ft_run(20000);

    CHECK(json_has("\"reset_reason\":\"99\""),
          "a reset reason this firmware does not know must be reported as its "
          "NUMBER (spec 11). Folding it into \"UNKNOWN\" would file a new cause "
          "under an existing one, so the page would read 'the chip could not "
          "determine the reason' at the one moment the chip determined it "
          "exactly");

    teardown();
    case_end();
    ft_set_reset_reason(ESP_RST_POWERON);
}

/*
 * CASES 37 AND 38 -- spec 7 trip 6, "How the window moves" (user, 2026-10-08).
 *
 * Case 37 is the regression. The trip's BASELINE (err_last, the controller's
 * cumulative error count at the last armed read) is separate from its HISTORY
 * (the ring of arrival times), and the spec ties only the history's lifetime to
 * the key cycle. The baseline has to be re-seeded on every arm, because the
 * driver's count restarts whenever the driver is reinstalled -- which is what
 * arming from OFF does -- and an unsigned `count - err_last` then WRAPS.
 *
 * gen_inhibit_core.c has code to drop the baseline while unarmed, and its
 * comment states the hazard exactly. It lives in gi_tick()'s unarmed branch,
 * gi_tick() has one call site, and the worker's OFF branch continues before
 * reaching it -- so it never ran in mode 0, the one state it was written for.
 * One error frame in the previous armed arm was enough: the wrap clamps to a
 * full ring stamped at one instant, which is the most trippable value the
 * window test can be given.
 *
 * Case 38 is the over-correction guard, and it is the reason the two are
 * written together. Re-seeding the baseline must NOT forget the history: a real
 * burst recorded while armed and not yet live must still trip at the first live
 * check, which is the behaviour the user ruled on 2026-10-08.
 */
static void case_rearm_does_not_trip_on_a_stale_baseline(void)
{
    case_begin("case 37: a re-arm after errors does not trip on a phantom burst");
    ft_set_bus_errors(0);
    setup();

    /* ONE error frame is enough to make the baseline non-zero. */
    ft_set_bus_errors(1);
    go_live();
    ft_run(200000);
    CHECK(!json_has("\"abort_latched\":true"),
          "one error frame tripped the first arm, so this case cannot say "
          "anything about the re-arm: %s", stats());

    /*
     * Disarm through the REAL worker path -- the OFF branch the drop never
     * reaches -- and leave it there long enough to run several times.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_run(300000);

    /*
     * Arming from OFF reinstalls the driver, so its cumulative count restarts
     * at 0, which the driver fake does at every install as the driver does.
     * The 0 is the harness's target, so the install does not raise the count
     * back to the 1 staged above (ft_set_bus_errors()).
     */
    ft_set_bus_errors(0);

    go_live();
    ft_run(200000);

    CHECK(!json_has("\"abort_reason\":\"error-frame rate exceeded\""),
          "the re-arm tripped trip 6 with no error frames since arming. The "
          "baseline was carried over from the previous arm and the driver's "
          "count restarted, so `count - err_last` wrapped and stamped a whole "
          "ring at this instant -- a burst that never happened: %s", stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "the re-arm latched an abort on a quiet bus: %s", stats());

    teardown();
    case_end();
    ft_set_bus_errors(0);
}

static void case_errors_before_live_still_trip(void)
{
    case_begin("case 38: a real burst before going live still trips (not over-corrected)");
    ft_set_bus_errors(0);
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };      /* 50.00 % */
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    /*
     * Armed, key on, and NOT live: the contactor, SoC, fault and shift
     * signals are withheld, so interlock_runtime() -- which holds the trip --
     * does not run yet, while the recording half does. That split is the
     * behaviour the user ruled on 2026-10-08.
     *
     * FRAMES HAVE TO KEEP ARRIVING FOR A TICK TO HAPPEN. On a quiet bus the
     * worker blocks in twai_receive() for GEN_INHIBIT_RX_TIMEOUT_MS, so the
     * first version of this case advanced 50 ms twice, took no second tick at
     * all, and never recorded the burst -- it then read as the fix having
     * eaten the history when nothing had been recorded to eat.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    for (int i = 0; i < 4; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);      /* key on, before the burst */
    }

    ft_set_bus_errors(200);             /* err_min_trip, in one read */
    for (int i = 4; i < 8; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);      /* a tick here records the burst */
        feed(0x592, KEY, 8, 5000);
    }

    /*
     * RE-POST THE MODE NOW THAT THE RING IS POPULATED. This is what makes the
     * case a guard rather than a decoration: the baseline re-seed happens
     * here, with ten entries already recorded, so a fix that also cleared the
     * history would lose them and the trip below would not fire. Verified by
     * mutation on 2026-10-10 -- adding `st->err_n = 0` beside the re-seed
     * turns this case red and leaves case 37 green.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);

    /*
     * Then the remaining interlocks arrive and the gate opens. 72 rounds of
     * 30 ms (2.2 s), not 12: the first 0x411 is the BMS waking, and none
     * counts for 1.5 s (spec 6.2, Q41, 2026-12-08). The burst is still well
     * inside its 10 s window when the device goes live.
     */
    for (int i = 8; i < 80; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
    ft_run(100000);

    CHECK(json_has("\"abort_reason\":\"error-frame rate exceeded\""),
          "200 error frames in the 10 s before going live did NOT trip. "
          "Re-seeding the baseline must not clear the history: %s", stats());

    /*
     * AND NOTHING WENT OUT (spec 7, "Checked before going live", user
     * 2026-10-10). This is the amendment of 2026-10-10: the trip is now
     * evaluated at the moment the gate passes, so the device never goes live
     * and never answers. Through fb61892 the first check came from
     * interlock_runtime(), which runs only once live, so exactly one inhibit
     * frame went out before the latch -- measured on the bench as
     * trip6_rearm_check A3.
     *
     * ft_wire_count_id() rather than a status counter on purpose: the
     * question is what reached the wire, and that is the thing the VCM would
     * have acted on.
     */
    CHECK(ft_wire_count_id(0x051) == 0,
          "%d inhibit frame(s) went out before the trip 6 latch; spec 7 says "
          "the device never goes live, so none may: %s",
          ft_wire_count_id(0x051), stats());

    teardown();
    case_end();
    ft_set_bus_errors(0);
}

/*
 * SPEC 3, the half of the wake that this harness can check: that an arm which
 * happens before the worker's first instruction still has a handle to wake.
 *
 * This is the auto-arm boot ordering, reproduced exactly -- gen_inhibit_init()
 * creates the worker and then arms it, and on the device the worker may not
 * have been scheduled in between. It was measured as 1 boot in 3 going live
 * behind a queue.
 *
 * It is red on fb61892 for a precise reason: s_worker was assigned by the
 * worker itself, from inside the task, so at the moment of the arm it was
 * still NULL and the wake went nowhere. It is green once the handle comes out
 * of xTaskCreate().
 *
 * What it does NOT show is the sleep being cut short -- see the note on the
 * counters in shim_harness.c. The case asserts the wake was sent and correctly
 * addressed, and then that the device still arms and goes live, so it cannot
 * pass on a device that merely does nothing.
 */
static void case_wake_has_a_target_before_the_worker_runs(void)
{
    case_begin("case 39: an arm before the worker's first instruction still "
               "has a worker to wake");
    ft_reset();
    g_wv_reported = 0;
    ft_set_step_hook(invariant_hook);
    ml_clear();

    port_once();
    gen_inhibit_init();
    gen_inhibit_radio_started();    /* spec 7 condition 10, as main.c */
    /* Deliberately NOT ft_start_worker() yet: that is the boot ordering. */

    CHECK(ft_wakes_sent() == 0,
          "a wake was sent before anything asked for a mode change");

    /*
     * POSTED HERE, AWAITED ONCE THE WORKER EXISTS (spec 3, "The worker makes
     * every mode change", 2026-10-16). gen_inhibit_set_mode() is exactly these
     * two halves. On the device the higher-priority worker runs inside the
     * await's first delay; here the worker is started between them, which is the
     * boot ordering this case reproduces.
     */
    uint32_t ticket = 0;
    CHECK(gen_inhibit_post_mode(GEN_INHIBIT_INHIBIT, 500, &ticket) == ESP_OK,
          "the arm could not be posted");

    CHECK(ft_wakes_sent() == 1,
          "arming before the worker ran sent %d wakes, expected 1 -- a wake "
          "sent to a NULL handle is the 1-in-3 auto-arm boot",
          ft_wakes_sent());
    CHECK(ft_wakes_misdirected() == 0,
          "%d wake(s) went to something other than the worker",
          ft_wakes_misdirected());

    ft_start_worker();
    const esp_err_t armed = gen_inhibit_await_mode(ticket);
    CHECK(armed == ESP_OK,
          "the arm posted before the worker ran came back %d, not ESP_OK", (int)armed);
    ft_run(1000);

    /* And it still arms and goes live, so the case cannot pass on a corpse. */
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    past_wake_guard(true);          /* spec 6.2's BMS wake guard (Q41) */
    for (int i = 0; i < 12; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    CHECK(json_has("\"inhibit_live\":true"),
          "armed before the worker started and never went live: %s", stats());

    teardown();
    case_end();
}

/*
 * SPEC 7 CONDITION 9: the receive queue is drained (user, 2026-10-10).
 *
 * The device must not go live while frames are still waiting, because it
 * judges its own deadline at the dequeue -- so it would answer commands the
 * VCM has already passed and score itself on time doing it.
 *
 * THE SHAPE OF THE CASE. Every interlock but 0x639 is fed one frame at a time,
 * which leaves the queue drained, so the gate sits blocked on the shift
 * signal. Then a burst is QUEUED without running the worker: the shift frame
 * first, then four commands behind it. From the second worker iteration on,
 * every condition holds except this one, and the device must sit there
 * reporting it until the queue empties.
 *
 * Red on fb61892: it goes live on the iteration that dequeues the shift frame
 * and answers the three commands behind it.
 *
 * The last two checks are what stop this passing for the wrong reason. A
 * device that never goes live at all would satisfy "no answers behind the
 * backlog" perfectly, so the case also requires the block to be REPORTED as
 * condition 9 rather than as something else, and requires the device to go
 * live once the queue drains.
 */
static void case_no_going_live_behind_a_backlog(void)
{
    case_begin("case 40: the inhibit does not go live while frames are queued");
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    past_wake_guard(false);     /* spec 6.2's BMS wake guard (Q41); no shift */

    /* Everything but the shift signal, one frame at a time: queue drained. */
    for (int i = 0; i < 6; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed_fc();              /* condition 11 holds; only 0x639 is missing */
    }
    CHECK(!json_has("\"inhibit_live\":true"),
          "live before the shift signal arrived: %s", stats());

    /*
     * ESTABLISH A DRAINED QUEUE RATHER THAN ASSUME ONE. A worker turn ends at
     * its next yield, and twai_receive() is not the only place it yields: a
     * turn that hands a diag page to the driver can end with the frame the
     * test just delivered still waiting. The first version of this case
     * assumed every feed() left the queue empty and found 6 waiting where it
     * asserted 5 -- which would have made the backlog below one frame deeper
     * than the case claimed, with the numbers in the messages wrong.
     */
    for (int i = 0; i < 20 && ft_rx_pending() > 0; i++)
    {
        ft_run(2000);
    }
    CHECK(ft_rx_pending() == 0,
          "could not reach a drained queue to start from: %d waiting",
          ft_rx_pending());

    const int wire_before = ft_wire_count_id(0x051);

    /* THE BACKLOG, queued in one go with the worker standing still. */
    ft_deliver(0x639, SHF, 8);
    for (int i = 6; i < 10; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        ft_deliver(0x051, cmd, 6);
    }
    CHECK(ft_rx_pending() == 5,
          "the backlog did not build: %d frames waiting, expected 5",
          ft_rx_pending());

    /*
     * Step the worker until the queue is empty, watching every intermediate
     * state rather than two chosen ones -- one frame per turn is the usual
     * case but not a guarantee, for the reason above.
     */
    bool saw_condition_9 = false;
    int  live_with_backlog = 0;
    for (int i = 0; i < 20 && ft_rx_pending() > 0; i++)
    {
        ft_run(2000);
        if (json_has("\"arm_block\":\"receive queue not drained\""))
        {
            saw_condition_9 = true;
        }
        if (ft_rx_pending() > 0 && json_has("\"inhibit_live\":true"))
        {
            live_with_backlog++;
        }
    }

    CHECK(saw_condition_9,
          "the gate never reported condition 9 while draining a 5-frame "
          "backlog -- it was blocked for some other reason, or not at all: %s",
          stats());
    CHECK(live_with_backlog == 0,
          "live with frames still in the receive queue on %d of the steps: %s",
          live_with_backlog, stats());
    CHECK(ft_wire_count_id(0x051) == wire_before,
          "answered %d of the queued commands; a frame dequeued behind a "
          "backlog must not be answered: %s",
          ft_wire_count_id(0x051) - wire_before, stats());

    /* And once drained it goes live, so condition 9 is a delay, not a block. */
    for (int i = 10; i < 16; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
    CHECK(json_has("\"inhibit_live\":true"),
          "never went live after the queue drained: %s", stats());
    CHECK(ft_wire_count_id(0x051) > wire_before,
          "live but answered nothing after the queue drained: %s", stats());

    teardown();
    case_end();
}

/*
 * CASE 41 -- the OBSERVE -> INHIBIT re-arm, through to going live.
 *
 * THE PATH THAT MEASURED. Re-arming out of OBSERVE is the one entry that
 * tears the driver down and brings it back up from the CALLER's task
 * (gen_inhibit.c:1140 can_disable(), :1188 can_enable()), with
 * gen_inhibit_quiesce() forcing the core to OFF at :1326 so the worker parks
 * in the OFF branch while it happens. Between can_enable() and the worker's
 * first armed pass the driver is receiving and nobody is draining it: about
 * 120 frames on a full bus, which is what spec 3's wake and spec 7 condition
 * 9 were written for.
 *
 * Case 11 already walks this re-arm and asserts the driver comes back in
 * normal mode, and teardown() checks ft_unsafe_teardowns() in every case, so
 * spec 8 on this path was covered. What was not covered is GOING LIVE
 * afterwards with the bus running.
 *
 * The burst is queued with the worker standing still, which is the model's
 * version of "the queue filled while the worker was parked". None of those
 * commands may be answered: each is dequeued with others behind it, so the
 * device cannot judge its own deadline against them.
 */
static void case_rearm_from_observe_goes_live_clean(void)
{
    case_begin("case 41: a re-arm from OBSERVE goes live, and answers nothing "
               "that was queued behind it");
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    /* OBSERVE, with the whole interlock set alive and the device silent. */
    ft_allow_ids(NULL, -1, "OBSERVE is hardware listen-only (spec 3)");
    gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    past_wake_guard(true);      /* spec 6.2's BMS wake guard (Q41) */
    for (int i = 0; i < 6; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
    CHECK(ft_installed_mode() == (int)TWAI_MODE_LISTEN_ONLY,
          "OBSERVE installed the driver in mode %d, not listen-only",
          ft_installed_mode());
    ft_allow_ids(NULL, 0, "");

    /*
     * THE RE-ARM, and the backlog it used to go live behind. Queued before
     * the worker gets a turn, so these are the frames that arrived while it
     * was parked.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int wire_before = ft_wire_count_id(0x051);
    for (int i = 6; i < 11; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        ft_deliver(0x051, cmd, 6);
    }
    CHECK(ft_rx_pending() == 5,
          "the backlog did not build: %d waiting, expected 5", ft_rx_pending());

    for (int i = 0; i < 20 && ft_rx_pending() > 0; i++)
    {
        ft_run(2000);
    }
    CHECK(ft_wire_count_id(0x051) == wire_before,
          "answered %d command(s) that were queued behind others across the "
          "re-arm: %s", ft_wire_count_id(0x051) - wire_before, stats());

    CHECK(ft_installed_mode() == (int)TWAI_MODE_NORMAL,
          "leaving OBSERVE left the driver in mode %d, not normal",
          ft_installed_mode());

    /* Then an ordinary bus, and it must go live and answer. */
    for (int i = 11; i < 24; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
    CHECK(json_has("\"inhibit_live\":true"),
          "never went live after the re-arm from OBSERVE: %s", stats());
    CHECK(ft_wire_count_id(0x051) > wire_before,
          "live after the re-arm but answered nothing: %s", stats());

    teardown();
    case_end();
}

/*
 * CASE 42 -- trip 6's error history on the status page (spec 11, user
 * 2026-10-12).
 *
 * WHY IT EXISTS. On 2026-10-10 a re-arm latched trip 6 with the controller's
 * bus_error reading 0, and nothing on the page showed the history the trip
 * had acted on, so every answer about it was inference. These three fields
 * are what make it answerable.
 *
 * The case walks the three states that distinguish them, because any one
 * field alone is ambiguous:
 *
 *   nothing recorded      err_n 0, err_age_ms null,   err_burst false
 *   a qualifying burst    err_n 200, err_age_ms small, err_burst true
 *   the same burst, aged  err_n 0, err_age_ms large,  err_burst false
 *
 * The third is the one that matters: err_n returns to 0 because the entries
 * have left the window, while err_age_ms keeps rising, and err_burst follows
 * the trip rather than either of them.
 */
static void case_trip6_history_is_reported(void)
{
    case_begin("case 42: the trip 6 error history is on the status page");
    ft_set_bus_errors(0);
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);

    /* Armed, nothing recorded yet. */
    for (int i = 0; i < 3; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
    }
    CHECK(json_has("\"err_age_ms\":null"),
          "with no error frame recorded since key-on, err_age_ms must be null "
          "-- 0 would read as one having just happened: %s", stats());
    CHECK(json_u32("\"err_n\":") == 0,
          "err_n reads %u with no error frames recorded: %s",
          json_u32("\"err_n\":"), stats());
    CHECK(json_has("\"err_burst\":false"),
          "err_burst is true with nothing recorded: %s", stats());

    /* A qualifying burst, recorded on the tick that sees the count move. */
    ft_set_bus_errors(200);
    for (int i = 3; i < 7; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    CHECK(json_u32("\"err_n\":") == 200,
          "err_n reads %u after 200 error frames in one read: %s",
          json_u32("\"err_n\":"), stats());
    CHECK(!json_has("\"err_age_ms\":null"),
          "err_age_ms is still null after 200 error frames: %s", stats());
    CHECK(json_has("\"err_burst\":true"),
          "200 error frames at one instant is a qualifying burst and "
          "err_burst says otherwise: %s", stats());

    /*
     * err_n CAPS AT THE HISTORY'S DEPTH (spec 11, Q95: 200, "200 means 200 or
     * more"): 50 more in one read leave it at 200.
     */
    ft_set_bus_errors(250);
    for (int i = 0; i < 2; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
    CHECK(json_u32("\"err_n\":") == 200,
          "err_n reads %u after 250 error frames; spec 11 caps it at 200: %s",
          json_u32("\"err_n\":"), stats());

    /*
     * Now age it past the window with no new error frames. GI_ERR_RING
     * entries all carry the same timestamp, so the whole burst leaves the
     * window together.
     */
    for (int i = 7; i < 40; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 200000);
        feed(0x592, KEY, 8, 200000);
    }

    CHECK(json_u32("\"err_n\":") == 0,
          "err_n reads %u after the burst aged out of the 10 s window: %s",
          json_u32("\"err_n\":"), stats());
    CHECK(!json_has("\"err_age_ms\":null"),
          "err_age_ms went back to null after the burst aged out -- the ring "
          "still holds it, and only a key-on clears it: %s", stats());
    CHECK(json_has("\"err_burst\":false"),
          "an expired burst still reads as a qualifying one, so the page "
          "disagrees with the trip it is supposed to predict: %s", stats());

    /*
     * AND IT IS STILL THERE IN OFF (reviewer, 2026-10-12). The three fields
     * are evaluated at the time of the reading in every mode, and the history
     * survives a disarm -- only a key-on clears it (spec 7.1). The reading
     * that matters most is often taken after someone has disarmed the device,
     * and a history that vanished then would make the trip unanswerable at
     * exactly that moment.
     */
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500) == ESP_OK,
          "the device would not disarm, so the OFF reading below did not run");
    ft_run(100000);
    CHECK(!json_has("\"err_age_ms\":null"),
          "the error history went back to never-recorded on disarm. It is a "
          "property of the bus, not of the arm, and only a key-on clears "
          "it: %s", stats());
    CHECK(json_u32("\"err_n\":") == 0,
          "err_n reads %u in OFF, with the burst long outside the window -- "
          "the field is evaluated at the time of the reading in every mode: "
          "%s", json_u32("\"err_n\":"), stats());

    teardown();
    case_end();
    ft_set_bus_errors(0);
}

/*
 * CASE 43 -- RESPOND times its probe (spec 11, user 2026-10-12).
 *
 * WHY IT EXISTS. The on-time counters were booked for the inhibit class in
 * every mode. RESPOND sends no inhibit frame, so `ontime` and
 * `ontime_unverified` read 0 on every RESPOND arm -- a STRUCTURAL zero,
 * indistinguishable from a measurement of perfect punctuality, in the one
 * mode whose whole purpose is to measure. RESPOND's clock starts after the
 * dequeue, so without this the backlog behind its figures is invisible.
 *
 * Two halves, because either alone would pass for the wrong reason:
 *
 *   RESPOND   probes complete, and every completion is timed: the two counts
 *             add up to the probe class's own `sent`.
 *   PASSIVE   diag pages complete and NOT ONE of them is timed, so both
 *             counts stay 0 against a non-empty telemetry population. Spec 11
 *             asks for 0 in OBSERVE and PASSIVE; this half is what tells that
 *             apart from an arm in which nothing completed at all, and it is
 *             what would fail if the class test were dropped rather than
 *             redirected.
 */
static unsigned long cls_sent(const char *page, const char *cls)
{
    const char *p = strstr(page, cls);
    if (p == NULL) { return 0xFFFFFFFFul; }
    p = strstr(p, "\"sent\":");
    if (p == NULL) { return 0xFFFFFFFFul; }
    return strtoul(p + 7, NULL, 10);
}

static void case_respond_times_its_probe(void)
{
    case_begin("case 43: RESPOND books its on-time counts for the probe");
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 500);
    ft_run(20000);

    for (int i = 0; i < 12; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 20000);
    }

    {
        static char page[GI_STATUS_PAGE_CAP];
        gen_inhibit_get_stats_json(page, sizeof(page));
        const unsigned long probes = cls_sent(page, "\"probe\":{");
        const uint32_t ontime = json_need("\"ontime\":");
        const uint32_t unver  = json_need("\"ontime_unverified\":");

        /*
         * THE POPULATION FIRST. With no probe completed, every equality below
         * holds at 0 and the case proves nothing -- which is precisely the
         * state the old code left RESPOND in permanently.
         */
        CHECK(probes >= 5,
              "only %lu probes completed, so the counts below prove nothing: "
              "%s", probes, stats());
        CHECK(ontime + unver == probes,
              "RESPOND completed %lu probes and timed %u of them (%u verified "
              "+ %u not). In RESPOND the probe answers the VCM's command "
              "against the same deadline an inhibit would, so every completion "
              "is timed: %s",
              probes, ontime + unver, ontime, unver, stats());
        CHECK(ontime > 0,
              "every one of RESPOND's %lu timed completions was unverifiable, "
              "with the shim feeding one frame at a time and the queue empty "
              "at each dequeue: %s", probes, stats());
    }

    /*
     * PASSIVE NOW, and the arm clears the scheduler's counters -- so the zeros
     * below are only worth reading because telemetry.sent is not zero beside
     * them.
     */
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK,
          "PASSIVE would not arm, so its half of this case did not run");
    for (int i = 0; i < 20; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    {
        static char page[GI_STATUS_PAGE_CAP];
        gen_inhibit_get_stats_json(page, sizeof(page));
        const unsigned long telem = cls_sent(page, "\"telemetry\":{");
        const uint32_t ontime = json_need("\"ontime\":");
        const uint32_t unver  = json_need("\"ontime_unverified\":");

        CHECK(telem >= 2,
              "only %lu telemetry frames completed in PASSIVE, so the zeros "
              "below are the zeros of an arm in which nothing happened: %s",
              telem, stats());
        CHECK(ontime == 0 && unver == 0,
              "PASSIVE timed %u completions (%u verified + %u not) against %lu "
              "telemetry frames. Spec 11 reads 0 in PASSIVE: nothing it sends "
              "answers the VCM's command, so there is no deadline to be on "
              "time for: %s", ontime + unver, ontime, unver, telem, stats());
    }

    teardown();
    case_end();
}

/*
 * CASE 44 -- the would-transmit count is per arm (spec 3.1 item 2, user
 * 2026-10-12).
 *
 * WHY IT EXISTS. `would_tx` counted since boot across every arm while `tx_ok`
 * beside it counted since the last arm, so a PASSIVE dry run could not be read
 * on its own terms: the only way to get this arm's count was to difference two
 * pages across the arm boundary, and a reader who did not know that compared a
 * since-boot figure against a since-arm one. It is also 0x7F8 B3-B6, which is
 * why the change is part of schema 7.
 *
 * THREE READINGS, because the first two alone are satisfied by a counter that
 * is simply always 0:
 *
 *   after arm 1   non-zero, so there is something for the reset to clear
 *   after arm 2   zero, with no command yet seen
 *   later in arm 2  non-zero again and BELOW arm 1's total, which a
 *                 since-boot counter cannot be
 */
static void case_would_tx_is_per_arm(void)
{
    case_begin("case 44: the would-transmit count restarts on every arm");
    setup();

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    past_wake_guard(true);      /* spec 6.2's BMS wake guard (Q41) */
    for (int i = 0; i < 20; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    const uint32_t first = json_need("\"would_tx\":");
    CHECK(first >= 5,
          "the first arm counted %u would-transmits, so it barely went live "
          "and there is nothing here for a reset to clear: %s", first, stats());

    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK,
          "the re-arm was refused, so this case did not test the reset");
    CHECK(json_u32("\"would_tx\":") == 0,
          "would_tx reads %u immediately after a re-arm, before this arm has "
          "seen a single 0x051. It is carrying the previous arm's %u: a reader "
          "comparing it against tx_ok beside it, which did reset, is "
          "differencing a since-boot count against a since-arm one (spec 3.1 "
          "item 2): %s", json_u32("\"would_tx\":"), first, stats());

    for (int i = 0; i < 8; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }

    const uint32_t second = json_need("\"would_tx\":");
    CHECK(second > 0,
          "the second arm counted no would-transmits at all, so the zero above "
          "was a counter that had stopped rather than one that had reset: %s",
          stats());
    CHECK(second < first,
          "the second arm reports %u would-transmits against the first arm's "
          "%u, on a third of the commands. A per-arm count cannot rise past "
          "the arm that fed it more (spec 3.1 item 2): %s",
          second, first, stats());

    teardown();
    case_end();
}

/*
 * CASE 45 -- a probe that outlives its deadline is timed by neither counter,
 * and is not a skip (spec 11; reviewer's reading, 2026-10-12).
 *
 * WHY IT EXISTS. Case 43 books a probe's completion because the receive queue
 * was empty when it finished. That test says nothing about WHEN it finished:
 * a probe still in the controller when the VCM's next 0x051 is dequeued
 * completes later, into an empty queue, and would be credited as on time --
 * in the mode whose figures exist to measure exactly that. It is the same
 * frame the device could not get out in time, scored as punctual.
 *
 * And it must stay out of the skip machinery. A skip means the inverter acted
 * on the VCM's command with ours withdrawn, which is a statement about the
 * inhibit frame; a probe commands nothing, so a late one is not a skip and
 * three of them are not trip 7.
 *
 * THE CONDITION IS BUILT, NOT HOPED FOR, as case 8 had to learn: two commands
 * 1 ms apart against 50 ms of air time, so the first probe is certainly still
 * in the controller when the second command arrives.
 */
static void case_late_probe_is_not_timed(void)
{
    case_begin("case 45: a probe that misses its deadline is not timed");
    setup();

    /*
     * THE PROBE ALONE IS SLOW. A global air time makes the diag pages slow
     * too, and one of them then holds the controller through the probe's due
     * time: the probe is never handed over, the second is dropped behind it,
     * and the case tests nothing -- measured, first attempt.
     */
    ft_set_air_time_id(GI_PROBE_ID, 50000);
    gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 500);
    ft_run(20000);

    uint8_t cmd[6];
    for (int i = 0; i < 2; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(0x0C + i);
        feed(0x051, cmd, 6, 1000);      /* 1 ms apart, 50 ms to complete */
    }
    /*
     * SEVERAL TURNS, NOT ONE BIG ONE. A turn can end INSIDE the blocked
     * receive -- it advances the clock towards its timeout and yields there --
     * so a single large grant moves time past the probe's air time without the
     * worker ever reaching the top of its loop, where the completion is
     * observed. The first version did exactly that and reported 0 probes sent
     * with the frame already off the wire.
     */
    for (int k = 0; k < 20; k++)
    {
        ft_run(50000);
    }

    static char page[GI_STATUS_PAGE_CAP];
    gen_inhibit_get_stats_json(page, sizeof(page));
    const unsigned long probes = cls_sent(page, "\"probe\":{");
    const uint32_t ontime = json_need("\"ontime\":");
    const uint32_t unver  = json_need("\"ontime_unverified\":");

    CHECK(probes >= 2,
          "only %lu probes completed, so there is no straggler here and the "
          "inequality below would hold for the wrong reason: %s",
          probes, stats());
    /*
     * BOTH DIRECTIONS. The second probe meets no deadline after it, so it IS
     * timed -- without that half, a build that simply stopped timing probes
     * would pass this case and fail nothing here.
     */
    CHECK(ontime + unver >= 1,
          "not one of %lu probes was timed, so this case would also pass on a "
          "build that books nothing at all: %s", probes, stats());
    CHECK(ontime + unver < probes,
          "%lu probes completed and %u were timed. The first was still in the "
          "controller when the VCM's next 0x051 was dequeued, so it finished "
          "after the command it was racing -- the empty receive queue it "
          "completed against says nothing about its punctuality: %s",
          probes, ontime + unver, stats());

    CHECK(json_u32("\"skipped\":") == 0 &&
          json_u32("\"skipped_withdrawn\":") == 0 &&
          json_u32("\"skipped_late\":") == 0,
          "a late probe was counted as a skip (%u / %u withdrawn / %u late). "
          "A skip means the inverter acted on the VCM's command with ours "
          "withdrawn, and a probe commands nothing: %s",
          json_u32("\"skipped\":"), json_u32("\"skipped_withdrawn\":"),
          json_u32("\"skipped_late\":"), stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "a late probe reached a trip: %s", stats());

    teardown();
    case_end();
}

/*
 * CASE 46 -- spec 11, "The page names the binary it runs" (user, 2026-10-14).
 *
 * The bench (12.4, "the page names the binary") compares the page with the
 * flashed image file, which proves the value is the right one on hardware. What
 * it cannot see is a formatting slip that both of its readers would share, so
 * this holds the expected text as a literal: all 32 bytes, lowercase, two
 * characters per byte, in descriptor order. The mock's bytes
 * (mock/esp_app_desc.h) include a leading zero and nibbles above 9 for that.
 */
static void case_page_names_the_binary(void)
{
    case_begin("case 46: the page names the binary it runs (spec 11)");
    setup();
    go_live();
    ft_run(20000);

    CHECK(json_has("\"elf_sha256\":\""
                   "000ff0ff0123456789abcdef1032547698badcfe"
                   "a55a3cc37ee708809dd9c00c\""),
          "the page's elf_sha256 is not the descriptor's 32 bytes as 64 "
          "lowercase hex characters in order. The bench compares it with the "
          "image file's descriptor, so a short, reordered or upper-case value "
          "would fail there as a wrong binary rather than as a formatting "
          "fault");

    teardown();
    case_end();
}

/*
 * CASES 47 AND 48 -- spec 7, "A bus-off ends the device's part until a re-arm
 * or a reboot" (user, 2026-10-14): the arm is what ends it.
 *
 * Before the change an arm into INHIBIT skipped the install while
 * can_is_enabled() was true, and can.c leaves that true through a bus-off, so
 * the arm returned OK onto a controller that was still off the bus. Case 47
 * checks the arm reinstalls and the device goes live again; its control is an
 * arm onto a RUNNING controller, which must not reinstall, so a fix that
 * reinstalled on every arm would fail it. Case 48 is the arm whose reinstall
 * does not bring the controller back: it must not return OK.
 */
static void feed_interlocks(int from, int to)
{
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];

    for (int i = from; i < to; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
        feed(0x440, CONT, 8, 5000);
        feed(0x411, SOC, 8, 5000);
        feed(0x617, FLT, 8, 5000);
        feed(0x639, SHF, 8, 5000); feed_fc();
    }
}

static void case_arm_reinstalls_after_bus_off(void)
{
    case_begin("case 47: an arm after a bus-off reinstalls the driver and goes "
               "live (spec 7)");
    setup();
    go_live();
    ft_run(20000);
    CHECK(json_has("\"inhibit_live\":true"), "never went live: %s", stats());

    /* The control: an arm onto a running controller does not reinstall. */
    const int installs = ft_install_count();
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500) == ESP_OK,
          "a re-arm onto a running controller was refused");
    CHECK(ft_install_count() == installs,
          "a re-arm onto a running controller reinstalled the driver (%d "
          "installs, was %d). Spec 7 asks for a reinstall only when the "
          "controller is not running", ft_install_count(), installs);
    feed_interlocks(12, 24);

    ft_bus_off();
    ft_run(20000);
    CHECK(json_has("\"state\":\"bus_off\""),
          "the model's bus-off did not reach the page: %s", stats());

    const int wire_before = ft_wire_count_id(0x051);
    const esp_err_t r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(r == ESP_OK, "the arm after a bus-off was refused (%d)", (int)r);
    CHECK(ft_install_count() == installs + 1,
          "the arm after a bus-off did not reinstall the driver (%d installs, "
          "expected %d), so the controller is still off the bus",
          ft_install_count(), installs + 1);
    CHECK(json_has("\"state\":\"running\""),
          "after the arm the controller is not running: %s", stats());
    CHECK(ft_unsafe_teardowns() == 0,
          "the reinstall tore the driver down under the worker %d time(s)",
          ft_unsafe_teardowns());

    feed_interlocks(24, 37);
    CHECK(json_has("\"inhibit_live\":true"),
          "never went live after the arm that ended the bus-off: %s", stats());
    CHECK(ft_wire_count_id(0x051) > wire_before,
          "live again but answered nothing: %s", stats());

    teardown();
    case_end();
}

static void case_arm_fails_when_reinstall_fails(void)
{
    case_begin("case 48: an arm whose reinstall fails is refused (spec 7)");
    setup();
    go_live();
    ft_run(20000);

    ft_bus_off();
    ft_run(20000);
    ft_fail_install_next();

    const int wire_before = ft_wire_count_id(0x051);
    const esp_err_t r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(r != ESP_OK,
          "the arm returned OK though the reinstall left the controller off "
          "the bus. The handler would answer 200 to an arm that cannot "
          "transmit: %s", stats());

    feed_interlocks(12, 25);
    CHECK(json_has("\"inhibit_live\":false"),
          "went live on a controller that is not running: %s", stats());
    CHECK(ft_wire_count_id(0x051) == wire_before,
          "%d inhibit frame(s) reached the wire after a failed arm",
          ft_wire_count_id(0x051) - wire_before);

    teardown();
    case_end();
}

/* ------------------------------------------------------------ stand-downs -- */

/*
 * CASES 49 AND 50 -- A STAND-DOWN WITH AN ANSWER PENDING (spec 5.2 items 5 and 6,
 * spec 10, spec 11; the spec 12.4 row of that name, user 2026-10-16).
 *
 * An M-mode release (spec 6.1) phase-locked on a 0x051, so the answer to that
 * command is still pending when the inhibit stops being live: in the controller
 * (case 49) or still queued (case 50). The answer is withdrawn on purpose and
 * must be counted as `standdown`, never as a skip; and the withdrawal must end
 * the device's wait for it, so the diag pages keep their cadence.
 *
 * THE BENCH FOUND IT, NOT A CASE (B20 `liveflag-mmode`, c65c45e): an M-mode
 * release 260 us after a 0x051 left the pages silent until the re-arm. The
 * scheduler withdrew the held answer and booked it only in `withdrawn`, which the
 * core never hears about, so the core's `tx_pending` stayed set and gi_tick()
 * built no page.
 *
 * THE FRAME AFTER THE RELEASE IS NOT A 0x051, deliberately. It is the dequeue
 * that runs the scheduler and sees the inhibit stop being live, and a 0x051 there
 * would also run its deadline mid-withdrawal -- which on c65c45e booked a phantom
 * skip that happened to end the wait and hide the silence. On the bench the next
 * frame dequeued is almost never a 0x051: at ~2250 frames/s it is 1 in ~20.
 */
static const uint8_t MMODE[8] = { 0, 0, 0, 0, 0, 0, 4 << 4 };   /* lever pos 4 */

/* The diag pages, 0x7F9 included (spec 10). */
static const uint32_t PAGE_IDS[] = { 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
#define N_PAGE_IDS ((int)(sizeof(PAGE_IDS) / sizeof(PAGE_IDS[0])))

static int pages_queued_since(int from)
{
    int n = 0;
    for (int i = from; i < ft_sent_count(); i++)
    {
        for (int k = 0; k < N_PAGE_IDS; k++)
        {
            if (ft_sent(i)->id == PAGE_IDS[k]) { n++; }
        }
    }
    return n;
}

static int pages_in_flight(void)
{
    int n = 0;
    for (int k = 0; k < N_PAGE_IDS; k++)
    {
        n += ft_sent_count_id(PAGE_IDS[k]) - ft_wire_count_id(PAGE_IDS[k]);
    }
    return n;
}

/* One field of one transmit class's object on the status page; -1 if absent. */
static long cls_num(const char *cls, const char *key)
{
    static char page[GI_STATUS_PAGE_CAP];
    if (gen_inhibit_get_stats_json(page, sizeof(page)) <= 0) { return -1; }
    char pat[48];
    snprintf(pat, sizeof(pat), "\"%s\":{", cls);
    const char *p = strstr(page, pat);
    if (p == NULL) { return -1; }
    const char *end = strchr(p, '}');
    if (end == NULL) { return -1; }
    static char obj[512];
    size_t len = (size_t)(end - p) + 1;
    if (len >= sizeof(obj)) { len = sizeof(obj) - 1; }
    memcpy(obj, p, len);
    obj[len] = 0;
    return jnum(obj, key);
}

/*
 * What both cases require once the release has landed. `skipped_before` is read
 * just before the command the release is locked to.
 */
static void after_standdown(const char *which, uint32_t skipped_before,
                            int wire_051_before, uint8_t *ctr)
{
    static const uint8_t KEY[8] = { 0x10 };

    /* The dequeue that sees the inhibit stop being live -- not a 0x051 (above). */
    feed(0x592, KEY, 8, 2000);
    CHECK(json_has("\"disable_reason\":\"m_mode\""),
          "%s: M mode did not latch the release, so nothing stood down: %s",
          which, stats());

    /*
     * 1.2 s of a live bus. The VCM keeps commanding and the device answers
     * nothing; a page is due every 240 ms, so 5 fall due.
     */
    const int from = ft_sent_count();
    keep_alive(1200000, ctr);
    const int pages = pages_queued_since(from);
    CHECK(!ft_logs_saturated(), "%s: the frame logs are full, so the page count "
          "below is a lower bound and proves nothing", which);

    const uint32_t standdown = json_need("\"standdown\":");
    const uint32_t skipped = json_need("\"skipped\":");
    CHECK(standdown == 1,
          "%s: the withdrawn answer must be counted as ONE stand-down "
          "(spec 5.2 item 5), got %u: %s", which, standdown, stats());
    CHECK(skipped == skipped_before,
          "%s: skips moved from %u to %u. An answer withdrawn because the "
          "inhibit stopped being live is not a skip and must not reach trip 7: %s",
          which, skipped_before, skipped, stats());

    const long wd = cls_num("inhibit", "withdrawn");
    const long dr = cls_num("inhibit", "dropped");
    CHECK(wd >= 0 && dr >= 0
          && wd + dr == (long)skipped + (long)standdown,
          "%s: withdrawn %ld + dropped %ld != skipped %u + standdown %u "
          "(spec 5.2 item 6, read after the item 4 loop has finished): %s",
          which, wd, dr, skipped, standdown, stats());
    CHECK(cls_num("inhibit", "held") == 0,
          "%s: the controller still holds the answer: %s", which, stats());

    CHECK(pages >= 4,
          "%s: %d diag pages in the 1.2 s after the stand-down, where one is due "
          "every 240 ms. The device is still waiting for the completion of the "
          "answer it withdrew (spec 5.2 item 6, spec 10; bench B20)",
          which, pages);
    CHECK(ft_wire_count_id(0x051) == wire_051_before,
          "%s: the withdrawn answer reached the wire (%d inhibit frames "
          "completed, %d before it)", which, ft_wire_count_id(0x051),
          wire_051_before);
}

static void case_standdown_held_answer(void)
{
    case_begin("case 49: a stand-down with the answer in the controller is a "
               "stand-down, and the pages keep their cadence");
    setup();
    go_live();
    uint8_t ctr = 0x20;
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "PRECONDITION: the device is not live, so nothing can stand down: %s",
          stats());

    const uint32_t skipped_before = json_need("\"skipped\":");
    const int wire_051_before = ft_wire_count_id(0x051);

    /* The answer to this command stays in the controller, AWAITING arbitration. */
    ft_stall_id(0x051, 1);
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    feed(0x051, cmd, 6, 1000);
    CHECK(cls_num("inhibit", "held") == 1,
          "PRECONDITION: the answer is not in the controller, so this case "
          "proves nothing about a held one: %s", stats());

    feed(0x639, MMODE, 8, 1000);    /* the release, locked to that command */
    after_standdown("case 49", skipped_before, wire_051_before, &ctr);
    teardown();
    case_end();
}

static void case_standdown_queued_answer(void)
{
    case_begin("case 50: a stand-down with the answer still queued is a "
               "stand-down, and the pages keep their cadence");
    setup();
    go_live();
    uint8_t ctr = 0x40;
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "PRECONDITION: the device is not live, so nothing can stand down: %s",
          stats());

    /*
     * A PAGE ON THE WIRE, AND STAYING THERE. Item 4 never aborts a transmitting
     * frame, so an answer queued now waits in its class queue -- the state this
     * case needs. 30 ms of air time per page.
     *
     * THE COMMAND IS FED ONLY ONCE A PAGE IS FOUND ON THE WIRE, frame by frame.
     * Feeding 0x051 while a page is in flight would queue its answer and the next
     * 0x051 would purge it as a skip -- a skip this case did not ask for.
     */
    for (int k = 0; k < N_PAGE_IDS; k++) { ft_set_air_time_id(PAGE_IDS[k], 30000); }
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    uint8_t cmd[6];
    bool on_wire = false;
    for (int round = 0; round < 60 && !on_wire; round++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(ctr++ & 0x0F);
        feed(0x051, cmd, 6, 2000);
        const struct { uint32_t id; const uint8_t *d; } rest[] = {
            { 0x592, KEY }, { 0x440, CONT }, { 0x411, SOC },
            { 0x617, FLT }, { 0x639, SHF },
        };
        for (int i = 0; i < 5 && !on_wire; i++)
        {
            feed(rest[i].id, rest[i].d, 8, 2000);
            on_wire = pages_in_flight() > 0;
        }
        if (!on_wire)
        {
            feed_fc();
        }
    }
    CHECK(on_wire, "PRECONDITION: no diag page went on the wire in 60 rounds");

    const uint32_t skipped_before = json_need("\"skipped\":");
    const int wire_051_before = ft_wire_count_id(0x051);

    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    feed(0x051, cmd, 6, 1000);
    CHECK(cls_num("inhibit", "depth") == 1 && cls_num("inhibit", "held") == 0
          && cls_num("telemetry", "held") == 1,
          "PRECONDITION: the answer is not waiting behind a page on the wire, so "
          "this case proves nothing about a queued one: %s", stats());

    feed(0x639, MMODE, 8, 1000);    /* the release, locked to that command */
    for (int k = 0; k < N_PAGE_IDS; k++) { ft_set_air_time_id(PAGE_IDS[k], 200); }
    after_standdown("case 50", skipped_before, wire_051_before, &ctr);
    teardown();
    case_end();
}

/*
 * CASE 51 -- A SHORT 0x051 TRIPS AND IS NOT A TRANSMIT FAILURE (spec 7 trip 8).
 *
 * A 0x051 with DLC < 6 while live cannot be answered: there is no counter to
 * steal. It aborts. The core's comment said it no longer counted `tx_fail`, but
 * the increment was still there (c65c45e gen_inhibit_core.c:2270), so the page
 * reported a failed transmit of ours for a frame we never attempted.
 */
static void case_short_vcm_frame_is_not_a_tx_fail(void)
{
    case_begin("case 51: a short 0x051 aborts (trip 8) and is not a transmit "
               "failure");
    setup();
    go_live();
    uint8_t ctr = 0x60;
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "PRECONDITION: the device is not live, so trip 8 cannot fire: %s",
          stats());
    const uint32_t tx_fail_before = json_need("\"tx_fail\":");

    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    feed(0x051, cmd, 5, 2000);      /* DLC 5 */

    CHECK(json_has("\"abort_latched\":true") && json_has("DLC < 6"),
          "a 0x051 with DLC 5 while live did not abort as trip 8: %s", stats());
    const uint32_t tx_fail = json_need("\"tx_fail\":");
    CHECK(tx_fail == tx_fail_before,
          "tx_fail moved from %u to %u. Trip 8 is about the frame the VCM sent; "
          "we attempted no transmit (spec 7 trip 8): %s",
          tx_fail_before, tx_fail, stats());
    teardown();
    case_end();
}

/*
 * CASE 52 -- A CONTROLLER THAT IS NOT RUNNING RECEIVES NOTHING (the model).
 *
 * fake_twai queued every delivered frame unless the controller was bus-off, so
 * after a mode 0 -- driver uninstalled, worker not receiving -- frames piled up
 * that nothing would ever take, and replay_scn()'s drain loop,
 * `while (ft_rx_pending() > 0) ft_run(0);`, never returned. The device has no
 * queue at all then.
 */
static void case_off_controller_receives_nothing(void)
{
    case_begin("case 52: frames delivered after a mode 0 are dropped and counted, "
               "and a drain returns");
    setup();
    go_live();

    /* Mode 0, and one frame to bring the worker round to the release (teardown). */
    static const uint8_t PAD[8] = { 0 };
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_deliver(0x7FF, PAD, 8);
    ft_run(1000);
    ft_run(100000);
    CHECK(ft_rx_pending() == 0,
          "PRECONDITION: %d frames still pending after the release",
          ft_rx_pending());

    const int dropped_before = ft_rx_dropped_off();
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    for (int i = 0; i < 3; i++)
    {
        cmd[5] = (uint8_t)i;
        ft_deliver(0x051, cmd, 6);
    }
    CHECK(ft_rx_pending() == 0,
          "%d frames were queued with no driver installed", ft_rx_pending());
    CHECK(ft_rx_dropped_off() == dropped_before + 3,
          "%d of 3 frames delivered with no driver were counted as dropped",
          ft_rx_dropped_off() - dropped_before);

    /* replay_scn()'s drain, bounded here so a regression fails instead of hanging. */
    int turns = 0;
    while (ft_rx_pending() > 0 && turns < 100)
    {
        ft_run(0);
        turns++;
    }
    CHECK(turns == 0, "the drain took %d turns (bound 100) after a mode 0", turns);

    /* Re-arming installs a fresh driver with an empty queue, and it is live again. */
    go_live();
    CHECK(json_has("\"inhibit_live\":true"),
          "the device did not go live again after the mode 0: %s", stats());
    teardown();
    case_end();
}

/* -------------------------------------------- the worker makes mode changes -- */

/*
 * CASE 53 -- MODE CHANGES FROM ANOTHER TASK DURING A LIVE REPLAY (spec 3, "The
 * worker makes every mode change"; the spec 12.4 row of that name).
 *
 * The test thread plays the other task: every 10 s of the 300 s capture it
 * POSTS a mode change and goes straight on delivering traffic, as httpd would
 * while the bus kept running. The worker takes the change at the top of its
 * loop, at the next frame. The test collects the previous result at the next
 * window. Every status reading is checked against the balance identity (case
 * 28's step hook), the stand-down identity is checked at every window where no
 * inhibit is in the controller, and every driver install must come from the
 * worker.
 *
 * WHAT IT CANNOT SHOW: a race. This harness never runs two threads at once (see
 * shim_harness.c), so the defect this fixes -- the worker preempting httpd part-way
 * through gs_rearm() -- cannot occur here before or after. What it shows is that
 * the changes are made by the worker, at the point the spec names, and that
 * every arm still balances across a stream of them. The race is the bench's.
 */
static const gen_inhibit_mode_t MC_CYCLE[] = {
    GEN_INHIBIT_PASSIVE, GEN_INHIBIT_INHIBIT, GEN_INHIBIT_INHIBIT,
    GEN_INHIBIT_OBSERVE, GEN_INHIBIT_INHIBIT, GEN_INHIBIT_RESPOND,
    GEN_INHIBIT_INHIBIT,
};
#define MC_N ((int)(sizeof(MC_CYCLE) / sizeof(MC_CYCLE[0])))

static uint32_t g_mc_ticket;
static bool     g_mc_pending;
static gen_inhibit_mode_t g_mc_mode;
static int      g_mc_posted, g_mc_ok, g_mc_bad_result, g_mc_wrong_mode;
static int      g_mc_inhibit_arms, g_mc_inhibit_arms_tx;
static int      g_mc_sd_checked, g_mc_sd_failures;
static char     g_mc_first[400];

static void mc_collect(void)
{
    if (!g_mc_pending) { return; }
    g_mc_pending = false;
    const esp_err_t r = gen_inhibit_await_mode(g_mc_ticket);
    if (r != ESP_OK)
    {
        if (g_mc_bad_result++ == 0)
        {
            snprintf(g_mc_first, sizeof(g_mc_first),
                     "change %d to mode %d came back %d", g_mc_posted,
                     (int)g_mc_mode, (int)r);
        }
        return;
    }
    g_mc_ok++;
    if ((long)json_u32("\"mode\":") != (long)g_mc_mode)
    {
        g_mc_wrong_mode++;
    }
}

static void mc_window(int w)
{
    (void)w;
    /* The arm that is ending: did it transmit, and does it balance? */
    if (g_mc_posted > 0 && g_mc_mode == GEN_INHIBIT_INHIBIT)
    {
        g_mc_inhibit_arms++;
        if (json_u32("\"tx_ok\":") > 0) { g_mc_inhibit_arms_tx++; }
    }
    if (cls_num("inhibit", "held") == 0)
    {
        const long wd = cls_num("inhibit", "withdrawn");
        const long dr = cls_num("inhibit", "dropped");
        const long sk = (long)json_u32("\"skipped\":");
        const long sd = (long)json_u32("\"standdown\":");
        g_mc_sd_checked++;
        if (wd < 0 || dr < 0 || wd + dr != sk + sd)
        {
            if (g_mc_sd_failures++ == 0)
            {
                snprintf(g_mc_first, sizeof(g_mc_first),
                         "window %d: withdrawn %ld + dropped %ld != skipped %ld + "
                         "standdown %ld", w, wd, dr, sk, sd);
            }
        }
    }

    mc_collect();
    g_mc_mode = MC_CYCLE[g_mc_posted % MC_N];
    if (gen_inhibit_post_mode(g_mc_mode, 500, &g_mc_ticket) == ESP_OK)
    {
        g_mc_pending = true;
    }
    g_mc_posted++;
}

static void case_mode_changes_during_a_live_replay(void)
{
    case_begin("case 53: mode changes posted by another task during a live replay "
               "are made by the worker, and every arm balances");
    case_budget(240, "replays 706,283 frames of a real 300 s capture");
    setup();

    g_mc_pending = false;
    g_mc_posted = g_mc_ok = g_mc_bad_result = g_mc_wrong_mode = 0;
    g_mc_inhibit_arms = g_mc_inhibit_arms_tx = 0;
    g_mc_sd_checked = g_mc_sd_failures = 0;
    g_mc_first[0] = 0;
    g_mc_mode = GEN_INHIBIT_OFF;
    g_bal_readings = g_bal_failures = 0;
    g_bal_held_seen = g_bal_depth_seen = 0;
    g_bal_first[0] = 0;
    const int installs_off_worker_before = ft_installs_off_worker();

    ft_set_step_hook(balance_step_hook);
    scn_result_t r;
    const bool ok = replay_scn("replay-longarm-300s-all", &r, 10000000, mc_window);
    ft_set_step_hook(invariant_hook);
    CHECK(ok, "test/gen_inhibit_shim/scenarios/replay-longarm-300s-all.scn is "
          "missing; see case 33");
    if (!ok) { teardown(); case_end(); return; }
    pin_stimulus("replay-longarm-300s-all", &r);
    mc_collect();

    CHECK(g_mc_posted >= 25,
          "only %d mode changes were posted over the replay", g_mc_posted);
    CHECK(g_mc_bad_result == 0 && g_mc_ok == g_mc_posted,
          "%d of %d mode changes were applied (%d came back with an error; "
          "first: %s)", g_mc_ok, g_mc_posted, g_mc_bad_result, g_mc_first);
    CHECK(g_mc_wrong_mode == 0,
          "%d applied changes left the page reporting a different mode",
          g_mc_wrong_mode);
    CHECK(ft_installs_off_worker() == installs_off_worker_before,
          "%d driver install(s) were made from a task other than the worker "
          "(spec 3: the worker makes every mode change)",
          ft_installs_off_worker() - installs_off_worker_before);

    CHECK(g_bal_readings > 1000 && g_bal_held_seen > 0,
          "the balance was read %d times with `held` set in %d of them, so it "
          "was not exercised", g_bal_readings, g_bal_held_seen);
    CHECK(g_bal_failures == 0,
          "%d status readings did not balance across the mode changes; first: %s",
          g_bal_failures, g_bal_first);
    CHECK(g_mc_sd_checked >= 20 && g_mc_sd_failures == 0,
          "the stand-down identity failed at %d of %d windows; first: %s",
          g_mc_sd_failures, g_mc_sd_checked, g_mc_first);
    CHECK(g_mc_inhibit_arms >= 5 && g_mc_inhibit_arms_tx == g_mc_inhibit_arms,
          "only %d of %d INHIBIT arms transmitted anything, so the balance was "
          "checked over arms that did nothing", g_mc_inhibit_arms_tx,
          g_mc_inhibit_arms);
    printf("           %d mode changes, %d INHIBIT arms all transmitting, %d "
           "balance readings (%d with held set)\n", g_mc_posted,
           g_mc_inhibit_arms, g_bal_readings, g_bal_held_seen);
    teardown();
    case_end();
}

/*
 * CASE 54 -- THE 1 s BOUND ON A MODE CHANGE, AND THE WITHDRAW-OR-TAKE RACE
 * (spec 3, "The worker makes every mode change").
 *
 * The worker is held off the CPU (ft_hold_worker) and let go at a chosen
 * instant by a step hook, so the poster's deadline and the worker's take can be
 * put in each order:
 *   A. never taken within the second: refused with ESP_ERR_TIMEOUT, and NEVER
 *      applied afterwards, however long the worker then runs;
 *   B. taken just before the second: applied, ESP_OK;
 *   C. taken before the second but still being applied when it passes -- the
 *      apply tears the driver down for OBSERVE, and can_block()'s 1 ms delay
 *      yields mid-apply: the poster must NOT withdraw a taken request; it waits
 *      and gets ESP_OK.
 * And with the slot held by another poster (the bound runs from the call, so
 * the slot wait is inside the second, reviewer 2026-10-16):
 *   D. held all second, by a poster that never comes back for it: refused with
 *      ESP_ERR_NOT_FINISHED within 1.0-1.1 s of the call. Then the worker runs
 *      and must apply neither: the other request's deadline has passed, so it
 *      is not taken either, and its poster withdraws it when it does come back;
 *   E. freed at 900 ms, when the other poster withdraws its expired request:
 *      the setter posts then and is withdrawn at its own call's deadline,
 *      ESP_ERR_TIMEOUT within 1.0-1.1 s, not 1.9 s, and never applied.
 */
static int64_t g_release_at;
static int64_t g_withdraw_at;           /* E: when the other poster comes back */
static uint32_t g_withdraw_ticket;
static esp_err_t g_withdraw_result;

static void release_hook(void)
{
    if (g_release_at > 0 && ft_now() >= g_release_at)
    {
        ft_hold_worker(false);
        g_release_at = 0;
    }
    if (g_withdraw_at > 0 && ft_now() >= g_withdraw_at)
    {
        g_withdraw_at = 0;
        g_withdraw_result = gen_inhibit_await_mode(g_withdraw_ticket);
    }
    invariant_hook();
}

static void case_mode_change_bound_and_race(void)
{
    case_begin("case 54: a mode change not taken within 1 s is refused and never "
               "applied; one taken in time is applied");
    uint8_t ctr = 0x10;

    /* A. Never taken in time. */
    setup();
    go_live();
    keep_alive(100000, &ctr);
    CHECK(json_has("\"mode\":3"), "PRECONDITION A: not in INHIBIT: %s", stats());
    ft_set_step_hook(release_hook);
    g_release_at = 0;
    ft_hold_worker(true);
    int64_t t0 = ft_now();
    esp_err_t r = gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    int64_t took = ft_now() - t0;
    ft_hold_worker(false);
    CHECK(r == ESP_ERR_TIMEOUT,
          "A: a change the worker could not take for over 1 s came back %d, not "
          "ESP_ERR_TIMEOUT", (int)r);
    CHECK(took >= 1000000 && took < 1100000,
          "A: the refusal came after %lld us; the bound is 1 s", (long long)took);
    /* Let the worker run, with traffic, long enough to apply a stale request. */
    keep_alive(300000, &ctr);
    CHECK(json_has("\"mode\":3"),
          "A: the withdrawn change was applied after its refusal: %s", stats());
    ft_set_step_hook(invariant_hook);
    teardown();

    /* B. Taken just before the second. */
    setup();
    go_live();
    keep_alive(100000, &ctr);
    ft_set_step_hook(release_hook);
    t0 = ft_now();
    g_release_at = t0 + 950000;
    ft_hold_worker(true);
    r = gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    took = ft_now() - t0;
    ft_hold_worker(false);
    CHECK(took >= 950000,
          "PRECONDITION B: the worker took the change after %lld us, before it "
          "was let go", (long long)took);
    CHECK(r == ESP_OK && json_has("\"mode\":4"),
          "B: a change taken at %lld us came back %d: %s", (long long)took,
          (int)r, stats());
    ft_set_step_hook(invariant_hook);
    teardown();

    /* C. Taken in time, still being applied at the second. */
    setup();
    go_live();
    keep_alive(100000, &ctr);
    ft_set_step_hook(release_hook);
    t0 = ft_now();
    g_release_at = t0 + 999000;
    ft_hold_worker(true);
    r = gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    took = ft_now() - t0;
    ft_hold_worker(false);
    CHECK(took > 1000000,
          "PRECONDITION C: the change finished at %lld us, inside the second, so "
          "the poster never had a taken request at its deadline", (long long)took);
    CHECK(r == ESP_OK && json_has("\"mode\":1"),
          "C: a change taken before the deadline and finished after it came back "
          "%d (a taken request must not be withdrawn): %s", (int)r, stats());
    ft_set_step_hook(invariant_hook);
    teardown();

    /* D. The slot held all second by another poster. */
    setup();
    go_live();
    keep_alive(100000, &ctr);
    ft_set_step_hook(release_hook);
    g_release_at = 0;
    ft_hold_worker(true);
    uint32_t other = 0;
    CHECK(gen_inhibit_post_mode(GEN_INHIBIT_OBSERVE, 500, &other) == ESP_OK,
          "PRECONDITION D: the other poster could not post");
    ft_run(500000);             /* held: no traffic to queue up */
    t0 = ft_now();
    r = gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    took = ft_now() - t0;
    CHECK(r == ESP_ERR_NOT_FINISHED,
          "D: a change that never got the slot came back %s, not "
          "ESP_ERR_NOT_FINISHED", esp_err_to_name(r));
    CHECK(took >= 1000000 && took < 1100000,
          "D: the refusal came %lld us after the call; the bound is 1 s",
          (long long)took);
    ft_hold_worker(false);
    keep_alive(300000, &ctr);
    CHECK(json_has("\"mode\":3"),
          "D: a change was applied after its deadline (the other poster's OBSERVE "
          "or the refused PASSIVE): %s", stats());
    r = gen_inhibit_await_mode(other);
    CHECK(r == ESP_ERR_TIMEOUT,
          "D: the other poster's expired request came back %s, not withdrawn",
          esp_err_to_name(r));
    CHECK(json_has("\"mode\":3"), "D: mode moved after the withdrawal: %s",
          stats());
    ft_set_step_hook(invariant_hook);
    teardown();

    /* E. The slot freed late in the second: the same deadline. */
    setup();
    go_live();
    keep_alive(100000, &ctr);
    ft_set_step_hook(release_hook);
    g_release_at = 0;
    ft_hold_worker(true);
    other = 0;
    CHECK(gen_inhibit_post_mode(GEN_INHIBIT_OBSERVE, 500, &other) == ESP_OK,
          "PRECONDITION E: the other poster could not post");
    ft_run(500000);             /* held: no traffic to queue up */
    t0 = ft_now();
    g_withdraw_ticket = other;
    g_withdraw_result = ESP_OK;
    g_withdraw_at = t0 + 900000;
    r = gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    took = ft_now() - t0;
    CHECK(g_withdraw_at == 0 && g_withdraw_result == ESP_ERR_TIMEOUT,
          "PRECONDITION E: the other poster did not withdraw its request at "
          "900 ms (%s)", esp_err_to_name(g_withdraw_result));
    CHECK(r == ESP_ERR_TIMEOUT,
          "E: a change posted at 900 ms and never taken came back %s, not "
          "ESP_ERR_TIMEOUT", esp_err_to_name(r));
    CHECK(took >= 1000000 && took < 1100000,
          "E: the refusal came %lld us after the call; the slot wait and the "
          "take share one second", (long long)took);
    ft_hold_worker(false);
    keep_alive(300000, &ctr);
    CHECK(json_has("\"mode\":3"),
          "E: a withdrawn change was applied after its refusal: %s", stats());
    g_withdraw_at = 0;
    ft_set_step_hook(invariant_hook);
    teardown();
    case_end();
}

/*
 * CASE 55 -- AN OUTSIDE QUIESCE: THE WORKER ALONE WRITES THE MODE (spec 3, "The
 * worker makes every mode change", "there is no exception"; spec 8, "The
 * quiesce handshake"; user 2026-10-16).
 *
 * can_disable() from the test thread -- OTA, SLCAN, ELM327 on the device --
 * with the worker held off the CPU for 300 ms. While it is held, nothing but
 * the worker may have moved the mode, so the status page must still read
 * INHIBIT at every step of the wait; once it runs, it parks, the mode reads OFF
 * with the forced-quiesce reason, and only then is the driver torn down
 * (teardown()'s ft_unsafe_teardowns() check). Until 2026-10-16 the quiesce wrote
 * the mode from the caller's task, and the page read OFF at the first step.
 */
static int64_t g_q_release_at;
static bool g_q_moved_while_held;
static int g_q_reads_held;

static void quiesce_hold_hook(void)
{
    if (g_q_release_at > 0)
    {
        if (ft_now() >= g_q_release_at)
        {
            ft_hold_worker(false);
            g_q_release_at = 0;
        }
        else
        {
            g_q_reads_held++;
            if (!json_has("\"mode\":3"))
            {
                g_q_moved_while_held = true;
            }
        }
    }
    invariant_hook();
}

static void case_quiesce_is_made_by_the_worker(void)
{
    case_begin("case 55: an outside quiesce is applied by the worker, not the "
               "caller, and the driver comes down only after it parks");
    uint8_t ctr = 0x10;
    setup();
    go_live();
    keep_alive(100000, &ctr);
    CHECK(json_has("\"mode\":3"), "PRECONDITION: not in INHIBIT: %s", stats());

    g_q_moved_while_held = false;
    g_q_reads_held = 0;
    ft_set_step_hook(quiesce_hold_hook);
    const int64_t t0 = ft_now();
    g_q_release_at = t0 + 300000;
    ft_hold_worker(true);
    can_disable();
    const int64_t took = ft_now() - t0;
    ft_hold_worker(false);
    g_q_release_at = 0;
    ft_set_step_hook(invariant_hook);

    CHECK(g_q_reads_held > 0,
          "PRECONDITION: the status page was never read while the worker was "
          "held, so the check below saw nothing");
    CHECK(!g_q_moved_while_held,
          "the mode moved while the worker was held: a task other than the "
          "worker wrote it (%d readings)", g_q_reads_held);
    CHECK(took >= 300000 && took < 1000000,
          "the quiesce returned %lld us after the call; the worker was let go at "
          "300 ms", (long long)took);
    CHECK(json_has("\"mode\":0") && json_has("forced quiesce"),
          "after the quiesce the device is not OFF with its reason: %s", stats());
    CHECK(json_has("\"worker\":\"idle\"") && json_has("\"bus_violations\":1"),
          "row 9: the backstop did not leave the worker idle with one "
          "violation: %s", stats());

    /* And it re-arms cleanly. */
    const esp_err_t r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    keep_alive(200000, &ctr);
    CHECK(r == ESP_OK && json_has("\"mode\":3"),
          "the re-arm after the quiesce came back %s: %s", esp_err_to_name(r),
          stats());
    teardown();

    /*
     * B. Against a BLOCKED RECEIVE (spec 8: "a can_disable() from a second
     * thread against a blocked receive"): armed, no traffic, so the worker sits
     * in twai_receive() and a wake cannot end it. The teardown waits for the
     * receive timeout and then for the worker; teardown() checks it never
     * happened with the worker inside the driver.
     */
    setup();
    go_live();
    keep_alive(50000, &ctr);
    ft_run(20000);
    const int64_t t1 = ft_now();
    can_disable();
    const int64_t took_b = ft_now() - t1;
    CHECK(took_b < 300000 && json_has("\"worker\":\"idle\"")
          && json_has("\"bus_violations\":1"),
          "B: the backstop against a blocked receive took %lld us or did not "
          "leave the worker idle with one violation: %s", (long long)took_b,
          stats());
    teardown();
    case_end();
}

/*
 * CASE 56 -- AN OTA TAKES THE BUS THROUGH THE WORKER (spec 8.1 rows 4, 8, 11,
 * 12 and 13; spec 9.3; user 2026-10-16).
 *
 * The test thread is the OTA handler (task 2), and with ft_as_task(3) another
 * caller. Each row from its own starting state:
 *   8   ARMED, an update request: refused, nothing touched, still answering;
 *   4   IDLE, an update request: UPDATING;
 *   13  UPDATING: the OTA handler's own teardown counts nothing, even with the
 *       bus up; another caller's, with the bus up, counts one;
 *   12  UPDATING, a mode request: refused, "bus is down for a firmware update";
 *   11  UPDATING, the upload fails: IDLE, and a later arm works.
 */
static void case_ota_goes_through_the_worker(void)
{
    case_begin("case 56: an OTA takes the bus through the worker (spec 8.1 rows "
               "4, 8, 11, 12, 13)");
    uint8_t ctr = 0x20;

    /* Row 8. */
    setup();
    go_live();
    keep_alive(100000, &ctr);
    CHECK(json_has("\"worker\":\"armed\"") && json_has("\"inhibit_live\":true"),
          "PRECONDITION 8: not armed and live: %s", stats());
    const int installs = ft_install_count();
    const int wire = ft_wire_count_id(0x051);
    esp_err_t r = gen_inhibit_ota_begin();
    CHECK(r == ESP_ERR_INVALID_STATE,
          "row 8: an update request while armed came back %s, not refused",
          esp_err_to_name(r));
    keep_alive(100000, &ctr);
    CHECK(json_has("\"worker\":\"armed\"") && json_has("\"mode\":3"),
          "row 8: the refused update moved the worker: %s", stats());
    CHECK(ft_install_count() == installs && ft_wire_count_id(0x051) > wire,
          "row 8: the refused update touched the bus (%d installs, %d answers "
          "since)", ft_install_count() - installs,
          ft_wire_count_id(0x051) - wire);
    teardown();

    /* Row 4. */
    setup();
    CHECK(json_has("\"worker\":\"idle\""), "PRECONDITION 4: not idle: %s", stats());
    r = gen_inhibit_ota_begin();
    CHECK(r == ESP_OK && json_has("\"worker\":\"updating\""),
          "row 4: an update request while idle came back %s: %s",
          esp_err_to_name(r), stats());

    /* Row 13, the OTA handler's own teardown, with the bus up. */
    other_enable();
    CHECK(can_is_enabled(), "PRECONDITION 13: the bus did not come up");
    can_disable();
    CHECK(json_has("\"bus_violations\":0"),
          "row 13: the OTA handler's own teardown was counted: %s", stats());

    /* Row 12. */
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(r == ESP_ERR_NOT_ALLOWED,
          "row 12: a mode request while updating came back %s",
          esp_err_to_name(r));
    CHECK(json_has("\"worker\":\"updating\"") && json_has("\"mode\":0"),
          "row 12: the refused request moved the worker: %s", stats());

    /* Row 13, another caller, with the bus up: one violation, nothing forced. */
    ft_as_task(3);
    other_enable();
    can_disable();
    ft_as_task(0);
    CHECK(json_has("\"bus_violations\":1") && json_has("\"worker\":\"updating\""),
          "row 13: another caller's teardown while updating was not counted "
          "once, or moved the worker: %s", stats());

    /* Row 11. */
    gen_inhibit_ota_failed();
    ft_run(60000);
    CHECK(json_has("\"worker\":\"idle\""),
          "row 11: a failed upload did not return the worker to idle: %s",
          stats());
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    /* 1.7 s, not 0.2: spec 6.2's BMS wake guard (Q41, 2026-12-08). */
    keep_alive(1700000, &ctr);
    CHECK(r == ESP_OK && json_has("\"worker\":\"armed\"")
          && json_has("\"inhibit_live\":true"),
          "row 11: the arm after a failed upload came back %s: %s",
          esp_err_to_name(r), stats());
    teardown();
    case_end();
}

/*
 * CASE 57 -- THE MODE ROWS, AND ROW 13 FROM IDLE (spec 8.1 rows 1, 2, 3, 5, 6
 * and 13; user 2026-10-16). Each from its own starting state; the bus-off
 * refusal of row 5 is case 48's.
 */
static void case_worker_mode_rows(void)
{
    case_begin("case 57: the worker's mode rows from their own states (spec 8.1 "
               "rows 1, 2, 3, 5, 6, 13)");
    setup();
    esp_err_t r;

    /* Row 3: IDLE, OFF. Nothing installed. */
    const int i0 = ft_install_count();
    r = gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    CHECK(r == ESP_OK && json_has("\"worker\":\"idle\"") && ft_install_count() == i0,
          "row 3: OFF while idle came back %s with %d install(s): %s",
          esp_err_to_name(r), ft_install_count() - i0, stats());

    /* Row 2: IDLE, the install fails. */
    ft_fail_install_next();
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(60000);
    CHECK(r != ESP_OK && json_has("\"worker\":\"idle\"") && json_has("\"mode\":0"),
          "row 2: an arm whose install failed came back %s: %s",
          esp_err_to_name(r), stats());
    CHECK(!can_is_enabled(), "row 2: the refused arm left the bus up");

    /* Row 1. */
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(r == ESP_OK && json_has("\"worker\":\"armed\"") && json_has("\"mode\":3"),
          "row 1: an arm from idle came back %s: %s", esp_err_to_name(r), stats());

    /* Row 5, then its refusal: the reinstall OBSERVE needs fails. */
    r = gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    CHECK(r == ESP_OK && json_has("\"worker\":\"armed\"") && json_has("\"mode\":4"),
          "row 5: INHIBIT -> PASSIVE came back %s: %s", esp_err_to_name(r), stats());
    ft_fail_install_next();
    r = gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    ft_run(60000);
    CHECK(r != ESP_OK && json_has("\"worker\":\"idle\"") && json_has("\"mode\":0"),
          "row 5: a re-arm whose reinstall failed came back %s and did not go "
          "to idle: %s", esp_err_to_name(r), stats());

    /* Row 6. */
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(r == ESP_OK, "PRECONDITION 6: the arm came back %s", esp_err_to_name(r));
    r = gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_run(60000);
    CHECK(r == ESP_OK && json_has("\"worker\":\"idle\"") && !can_is_enabled(),
          "row 6: OFF while armed came back %s or kept the bus: %s",
          esp_err_to_name(r), stats());

    /* Row 13 from IDLE: the bus down counts nothing; up, one, nothing forced. */
    ft_as_task(3);
    can_disable();
    CHECK(json_has("\"bus_violations\":0"),
          "row 13: a teardown of a bus that was down was counted: %s", stats());
    other_enable();
    can_disable();
    ft_as_task(0);
    CHECK(json_has("\"bus_violations\":1") && json_has("\"worker\":\"idle\"")
          && json_has("\"self_off\":\"\""),
          "row 13: another caller's teardown while idle was not counted once, "
          "or forced something: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 58 -- LEAVING ARMED WITHDRAWS THE PENDING ANSWER (spec 8.1 rows 5, 6 and
 * 9, the exit action; 5.2 items 5 and 6; user 2026-10-16).
 *
 * The answer to a command is held in the controller (case 49's stall), and the
 * worker leaves its mode: OFF (row 6), a re-arm into PASSIVE (row 5), and a
 * teardown by another caller (row 9). Each time the answer is given up.
 *
 * Row 9 does not re-arm the scheduler, so its stand-down is on the page. Rows 5
 * and 6 do, and the per-arm counters are cleared there, so the old arm's
 * stand-down is gone by the time the page is read: what shows instead is that
 * the answer did not cross the re-arm -- the fake aborts a frame still awaiting
 * arbitration at once, so it is out of the controller first, and the new arm
 * holds nothing and carried nothing in. Without the exit action the re-arm
 * carries it in as a live frame (carried_in 1, held 1).
 */
static void held_answer(uint8_t *ctr)
{
    go_live();
    keep_alive(100000, ctr);
    ft_stall_id(0x051, 1);
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
    feed(0x051, cmd, 6, 1000);
}

static void case_leaving_armed_withdraws(void)
{
    case_begin("case 58: leaving ARMED withdraws the answer still in the "
               "controller (spec 8.1 rows 5, 6, 9)");
    uint8_t ctr = 0x30;
    static const char *how[3] = { "row 6, OFF", "row 5, re-arm into PASSIVE",
                                  "row 9, another caller's teardown" };
    for (int k = 0; k < 3; k++)
    {
        setup();
        held_answer(&ctr);
        CHECK(cls_num("inhibit", "held") == 1,
              "PRECONDITION %s: the answer is not in the controller: %s", how[k],
              stats());
        const int wire = ft_wire_count_id(0x051);
        if (k == 0)      { (void)gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500); }
        else if (k == 1) { (void)gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500); }
        else             { can_disable(); }
        if (k == 2)
        {
            CHECK(json_need("\"standdown\":") == 1,
                  "%s: the held answer was not given up as a stand-down: %s",
                  how[k], stats());
        }
        else
        {
            CHECK(cls_num("inhibit", "carried_in") == 0
                  && cls_num("inhibit", "held") == 0,
                  "%s: the held answer crossed the re-arm instead of being "
                  "withdrawn: %s", how[k], stats());
        }
        ft_run(200000);
        CHECK(ft_wire_count_id(0x051) == wire,
              "%s: an inhibit reached the wire after the worker left ARMED (%d)",
              how[k], ft_wire_count_id(0x051) - wire);
        teardown();
    }
    case_end();
}

/*
 * CASE 119 -- A DISARM CUTS NO FRAME THAT STARTS AFTER THE LOOK AT THE BUFFER
 * (spec 8.1 rows 5 and 6; the tester's runs of a309c337, 2026-12-31).
 *
 * can_disable() waits up to one tick in can_block() before the controller stops.
 * A frame of ours that still awaited arbitration when the worker looked can
 * start in that tick, and the stop then cuts it. Each time the frame starts at
 * another point of the tick. Three ways to have one there:
 *   0  a diag page that another node's frames held back: a disarm withdraws
 *      answers only;
 *   1  the same page after an answer took its place: the disarm withdraws the
 *      answer, and the scheduler hands the page over again on that pass;
 *   2  an answer on the wire that loses arbitration in the worker's wait.
 * A frame already on the wire at the disarm goes out whole (way 3).
 * Mutants P14 and P15.
 */
static int64_t aw_again_at;     /* way 2: the answer's second start */

static void aw_step(void)
{
    twai_fake_poll();
    if (aw_again_at > 0 && twai_fake_entries_lost() == 1)
    {
        twai_fake_enter_arbitration(aw_again_at - ft_now(), 0);
        aw_again_at = 0;
    }
}

static bool aw_page_awaits(uint8_t *ctr)
{
    static const uint8_t KEY[8] = { 0x10 };
    for (int k = 0; k < N_PAGE_IDS; k++) { ft_stall_id(PAGE_IDS[k], 100); }
    for (int i = 0; i < 400; i++)
    {
        uint8_t cmd[6];
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
        ft_deliver(0x051, cmd, 6);
        ft_run(1000);
        ft_deliver(0x592, KEY, 8);
        ft_run(50);
        if (cls_num("telemetry", "held") == 1) { return true; }
        keep_alive(1000, ctr);
    }
    return false;
}

static void case_disarm_cuts_no_late_start(void)
{
    static const char *how[4] = { "a page awaits", "a page awaits behind an answer",
                                  "an answer loses arbitration", "an answer is on the wire" };
    static const uint8_t KEY[8] = { 0x10 };
    case_begin("case 119: a disarm cuts no frame that starts after the worker's "
               "look at the buffer (spec 8.1 rows 5 and 6)");
    for (int way = 0; way < 4; way++)
    {
        for (int64_t start = 100; start <= (way == 3 ? 100 : 1000); start += 100)
        {
            setup();
            uint8_t ctr = 0x30;
            go_live();
            keep_alive(100000, &ctr);
            for (int k = 0; k < N_PAGE_IDS; k++) { ft_set_air_time_id(PAGE_IDS[k], 250); }
            ft_set_air_time_id(0x051, 250);
            uint8_t cmd[6];
            memcpy(cmd, VCM, sizeof(cmd));
            if (way < 2)
            {
                CHECK(aw_page_awaits(&ctr), "PRECONDITION: no page in the controller: %s", stats());
            }
            if (way > 0)
            {
                cmd[5] = (uint8_t)(ctr++ & 0x0F);
                ft_stall_id(0x051, 1);
                ft_deliver(0x051, cmd, 6);
                ft_run(10);
                CHECK(cls_num("inhibit", "held") == 1,
                      "PRECONDITION %s: the answer is not in the controller: %s", how[way], stats());
            }
            const int wire = ft_wire_count_id(0x051);
            const int64_t t0 = ft_now();
            if (way == 3)
            {
                ft_set_air_time_id(0x051, 900);     /* whole frames: the bound is 1 ms */
                twai_fake_enter_arbitration(0, 0);
            }
            else if (way == 2)
            {
                /* On the wire when it is withdrawn; loses 100 us later. */
                twai_fake_enter_arbitration(0, 100);
                aw_again_at = t0 + 100 + start;
                ft_set_step_hook(aw_step);
            }
            else
            {
                twai_fake_enter_arbitration(start, 0);
            }
            ft_deliver(0x592, KEY, 8);      /* the worker's next pass, at once */
            /* Posted, and 2 us a turn: the setter's own wait passes 1 ms at once. */
            uint32_t ticket = 0;
            CHECK(gen_inhibit_post_mode(GEN_INHIBIT_OFF, 500, &ticket) == ESP_OK, "not posted");
            for (int i = 0; i < 2000 && can_is_enabled(); i++) { ft_run(2); }
            CHECK(gen_inhibit_await_mode(ticket) == ESP_OK && !can_is_enabled(),
                  "PRECONDITION %s: not disarmed, or the bus not released", how[way]);
            CHECK(twai_fake_tx_cut_by_stop() == 0,
                  "%s, and starts %lld us after the disarm: the stop cut it on the wire",
                  how[way], (long long)start);
            CHECK(ft_wire_count_id(0x051) == wire + (way == 3),
                  "%s: %d answers reached the wire after the disarm", how[way],
                  ft_wire_count_id(0x051) - wire);
            ft_set_step_hook(NULL);
            aw_again_at = 0;
            teardown();
        }
    }
    case_end();
}

/*
 * CASE 59 -- spec 10, "0x7F3 names the binary" (port step 0c; user, 2026-10-19
 * and 2026-10-25), the host half of the 12.4 row "0x7F3 carries the build id".
 *
 * The bench compares the decoded build id with the flashed image's hash. What
 * that cannot see is a byte-order slip its decoder and the firmware would
 * share, so this holds the page's bytes as literals. The mock's hash starts
 * 00 0f f0 ff (mock/esp_app_desc.h): the build id is 0x000FF0FF, hash byte 0
 * most significant, as the interposer's 0x7F7, and it goes out little-endian,
 * so B0..B3 are ff f0 0f 00. A big-endian send, a reversed pack, a dropped
 * leading zero or bytes from the wrong end of the hash each give other bytes.
 * B4-B5 are diag_reserved16 (0; diag_fw_ver16 until schema 9 retired it),
 * B6 the schema (12 since 2026-12-15, Q96), B7 reserved.
 */
static void case_build_page_carries_the_build_id(void)
{
    case_begin("case 59: 0x7F3 carries the image hash's first four bytes in "
               "the 0x7F7 byte order (spec 10)");
    setup();
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    /* Traffic, so the worker turns over and the round-robin reaches 0x7F3;
     * PASSIVE sends none of its own (spec 3.1). */
    static const uint8_t KEY[8] = { 0x10 };
    for (int i = 0; i < 75; i++)
    {
        feed(0x592, KEY, 8, 20000);
    }

    static const uint8_t want[8] = { 0xff, 0xf0, 0x0f, 0x00, 0x00, 0x00, 0x0d, 0x00 };
    const ft_frame_t *page = NULL;
    for (int i = 0; i < ft_wire_count() && !page; i++)
    {
        if (ft_wire(i)->id == 0x7F3) page = ft_wire(i);
    }
    CHECK(page != NULL, "PRECONDITION: no 0x7F3 reached the wire in 1.5 s of "
          "PASSIVE: %s", stats());
    if (page)
    {
        CHECK(page->dlc == 8 && memcmp(page->data, want, 8) == 0,
              "0x7F3 is dlc %u, %02x %02x %02x %02x %02x %02x %02x %02x; want "
              "ff f0 0f 00 00 00 0d 00 (build id 0x000FF0FF little-endian, "
              "reserved 0, schema 13)", page->dlc,
              page->data[0], page->data[1], page->data[2], page->data[3],
              page->data[4], page->data[5], page->data[6], page->data[7]);
    }

    teardown();
    case_end();
}

/*
 * CASE 60 -- A FAILED STEP OF THE BRING-UP REFUSES (spec 3.3, 8.1 rows 2 and 5;
 * user, 2026-10-31). Port 0 reports an install failure rather than restarting,
 * so whichever step fails -- the install, the start or the alerts -- the arm or
 * the mode change is refused, the worker is idle, the bus is down and the driver
 * uninstalled, and nothing reaches the wire. The next enable brings it up: an
 * arm after the failure succeeds. Until 1b the install and the start restarted
 * the device and only the alerts refused; case 13 is the alerts from idle.
 */
static void bringup_refused(const char *what)
{
    CHECK(json_has("\"worker\":\"idle\"") && json_has("\"mode\":0"),
          "%s: the refused change did not leave the worker idle in mode 0: %s",
          what, stats());
    CHECK(!can_is_enabled(), "%s: the refused change left the bus up", what);
    CHECK(!twai_port_is_installed(),
          "%s: the refused change left the driver installed", what);
}

static void case_bringup_failure_refuses(void)
{
    case_begin("case 60: a failed install, start or alerts step refuses the "
               "arm and leaves the bus down (spec 3.3)");
    setup();
    esp_err_t r;
    const int wire_before = ft_wire_count_id(0x051);

    /* Row 2, each step. */
    ft_fail_install_next();
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(20000);
    CHECK(r != ESP_OK, "row 2, install: the arm came back OK: %s", stats());
    bringup_refused("row 2, install");

    ft_fail_start_next();
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(20000);
    CHECK(r != ESP_OK, "row 2, start: the arm came back OK: %s", stats());
    bringup_refused("row 2, start");

    ft_fail_alerts_config(true);
    r = gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(20000);
    ft_fail_alerts_config(false);
    CHECK(r != ESP_OK, "row 2, alerts: the arm came back OK: %s", stats());
    bringup_refused("row 2, alerts");

    /* The next enable brings it up. */
    r = gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    CHECK(r == ESP_OK && json_has("\"worker\":\"armed\"") && can_is_enabled(),
          "the arm after the refusals came back %s: %s", esp_err_to_name(r),
          stats());

    /* Row 5: the reinstall OBSERVE needs fails at its start. */
    ft_fail_start_next();
    r = gen_inhibit_set_mode(GEN_INHIBIT_OBSERVE, 500);
    ft_run(20000);
    CHECK(r != ESP_OK, "row 5, start: the re-arm came back OK: %s", stats());
    bringup_refused("row 5, start");

    feed_interlocks(12, 25);
    CHECK(ft_wire_count_id(0x051) == wire_before,
          "%d inhibit frame(s) reached the wire around the refused bring-ups",
          ft_wire_count_id(0x051) - wire_before);

    teardown();
    case_end();
}

/*
 * CASE 61 -- a failed DIAG page does not condemn the next inhibit (spec 7 trip
 * 7: the "controller reported failed" form is about the inhibit frame).
 *
 * Mutation M7 survived without this. Since port step 1b twai_port holds a
 * TX_FAILED until it is taken (twai_port T5), and sched_advance() takes it only
 * at an inhibit's completion. A diag page that fails therefore leaves a failure
 * held for whichever inhibit completes next, and the only thing that drops it
 * is the drain in dispatch_emits() as each inhibit is queued. Without the drain
 * a best-effort telemetry frame trips the device.
 *
 * On the device this needs a single-shot frame: TWAI_ALERT_TX_FAILED is raised
 * for single-shot transmission and these frames go out with ss = 0. The model
 * can fail any frame, so the case is about the attribution, not about the bus.
 */
static void case_failed_diag_does_not_trip(void)
{
    case_begin("case 61: a failed diag page does not trip the next inhibit");
    setup();
    go_live();

    /*
     * The status page goes out once per rotation, ~1.2 s (section 10), so run
     * until it has been sent and failed, then long enough for several inhibits
     * to complete after it.
     */
    uint8_t ctr = 0x50;
    ft_fail_id(GI_DIAG_ID_STATUS, 1);
    for (int i = 0; i < 40 && ft_failed_by_rule() == 0; i++)
    {
        keep_alive(60000, &ctr);
    }
    const int wire_before = ft_wire_count_id(0x051);
    keep_alive(300000, &ctr);

    CHECK(ft_failed_by_rule() == 1,
          "the status page was not failed (%u marked), so nothing below was "
          "tested: %s", (unsigned)ft_failed_by_rule(), stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "a failed DIAG page latched an abort: its held TX_FAILED was "
          "reported as an inhibit's: %s", stats());
    CHECK(json_has("\"inhibit_live\":true"),
          "the device stopped inhibiting after a failed diag page: %s",
          stats());
    CHECK(ft_wire_count_id(0x051) > wire_before + 3,
          "only %d inhibit frame(s) reached the wire after the failed page, so "
          "no inhibit completed after it: %s",
          ft_wire_count_id(0x051) - wire_before, stats());
    teardown();
    case_end();
}

/*
 * CASE 62 -- AN ANSWER SEEN TO COMPLETE ONLY AFTER A COMMAND THAT WAS ALREADY
 * WAITING IS A LATE SKIP (spec 7 trip 7: "its completion was seen only after
 * the VCM's next 0x051 had been dequeued"; spec 5.2 item 5; user 2026-11-23).
 *
 * B4's l3s at gen-inhibit-bench_20261123T171226_4b15: the stimulus sends the
 * VCM's N and N+1 back to back, so N+1 is on the wire before our answer to N.
 * When the worker took long enough between dequeuing N and dequeuing N+1 for
 * the answer to finish, the dequeue's sched_advance() credited it `ontime`,
 * with the backlog read after N+1 had left the queue -- one late frame of three
 * booked on time.
 *
 * Here N and N+1 are both waiting when the worker takes N. It answers N, and
 * at its next receive N+1 is still waiting; the turn's time passes there, so
 * the answer completes before N+1 is dequeued. The worker must hold the credit
 * and the deadline must book a late skip.
 *
 * The control first: N alone, the worker parked in an empty receive while the
 * answer completes, then N+1. That receive blocked, its wake is N+1's arrival,
 * and the answer is on time.
 */
static void case_late_after_a_waiting_command(void)
{
    case_begin("case 62: an answer seen to complete only after a command that "
               "was already waiting is a late skip");
    setup();
    go_live();
    uint8_t ctr = 0x30;
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "PRECONDITION: the device is not live, so nothing below is tested: %s",
          stats());

    uint8_t cmd[6];

    /* CONTROL: the receive blocked. */
    const uint32_t late_c = json_need("\"skipped_late\":");
    const uint32_t on_c   = json_need("\"ontime\":");
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    ft_run(1000);       /* N taken and answered; the worker parks, the answer completes */
    CHECK(ft_rx_pending() == 0,
          "PRECONDITION (control): %d frame(s) still waiting after N",
          ft_rx_pending());
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    ft_run(500);        /* N+1 taken: the receive had blocked */
    CHECK(json_need("\"skipped_late\":") == late_c,
          "control: an answer that completed while the worker was parked in an "
          "empty receive was booked late: %s", stats());
    CHECK(json_need("\"ontime\":") > on_c,
          "control: that answer was not credited on time: %s", stats());
    ft_run(1000);       /* N+1's answer completes; the next command is credited normally */

    /* THE CASE: N+1 already waiting when the worker takes N. */
    const uint32_t late_0 = json_need("\"skipped_late\":");
    const uint32_t low_0  = json_need("\"late_on_wire\":");
    const uint32_t wd_0   = json_need("\"skipped_withdrawn\":");
    const int      wire_0 = ft_wire_count_id(0x051);
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    ft_run(1000);       /* N taken and answered; N+1 waits while the answer completes */
    const uint32_t on_0 = json_need("\"ontime\":");
    CHECK(ft_rx_pending() == 1,
          "PRECONDITION: N+1 is not the one frame waiting (%d waiting), so the "
          "worker never met it at its receive", ft_rx_pending());
    CHECK(ft_wire_count_id(0x051) == wire_0 + 1,
          "PRECONDITION: the answer to N did not complete before N+1 was "
          "dequeued (%d on the wire since)", ft_wire_count_id(0x051) - wire_0);
    ft_run(500);        /* N+1 dequeued */

    CHECK(json_need("\"skipped_late\":") == late_0 + 1,
          "the answer to N completed only after N+1 had arrived and been "
          "dequeued, and the device did not book a late skip (spec 7 trip 7): "
          "%s", stats());
    CHECK(json_need("\"late_on_wire\":") == low_0 + 1,
          "and late_on_wire did not move: %s", stats());
    CHECK(json_need("\"skipped_withdrawn\":") == wd_0,
          "it reached the wire, yet was booked as withdrawn: %s", stats());
    CHECK(json_need("\"ontime\":") == on_0,
          "the late answer was credited on time as well: %s", stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "one late skip latched an abort; trip 7 takes three within 1 s: %s",
          stats());

    /* The device carries on, and the page balances. */
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "the device stopped inhibiting after one late skip: %s", stats());
    g_bal_readings = 0;
    g_bal_failures = 0;
    g_bal_first[0] = 0;
    balance_step_hook();
    CHECK(g_bal_failures == 0,
          "the status page does not balance after the late skip: %s",
          g_bal_first);
    teardown();
    case_end();
}

/*
 * CASES 63-68 -- SPEC 7 TRIP 7, THE DECISION WITH FRAMES WAITING (user,
 * 2026-11-23), and spec 11's probe on the same path.
 *
 * When the worker sees our frame complete, it counts the receive queue after
 * that read. 0: on time. n > 0: the worker removes n frames before the device
 * decides; the VCM's next 0x051 among them makes it a skip (a probe: in
 * neither on-time count), otherwise it is on time, with frames waiting.
 *
 * Each case lets our frame complete while the worker is parked in an empty
 * receive, then delivers a filler frame: the worker sees the completion in the
 * sched_advance() after that dequeue, with whatever is queued behind the filler.
 */
static const uint8_t TT_FILL[8] = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };

static void tt_command(uint8_t *ctr)
{
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
}

/*
 * A completion is seen only on a worker pass, and a worker parked in an empty
 * receive makes none. So the warm-up's last frame may be complete and unseen;
 * a filler frame lets the worker see it before a case reads its baselines.
 */
static void tt_settle(void)
{
    ft_run(1000);
    ft_deliver(0x617, TT_FILL, 8);
    ft_run(500);
}

/* Live in INHIBIT, with nothing of ours unseen. */
static void tt_inhibit_answered(uint8_t *ctr)
{
    setup();
    go_live();
    keep_alive(100000, ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "PRECONDITION: the device is not live, so nothing below is tested: %s",
          stats());
    tt_settle();
}

static void tt_balance(const char *after)
{
    g_bal_readings = 0;
    g_bal_failures = 0;
    g_bal_first[0] = 0;
    balance_step_hook();
    CHECK(g_bal_failures == 0, "the status page does not balance %s: %s",
          after, g_bal_first);
}

static void case_tt_counted_command_is_late(void)
{
    case_begin("case 63: the next command among the frames counted at the "
               "completion is a late skip (spec 7 trip 7)");
    uint8_t ctr = 0x40;
    tt_inhibit_answered(&ctr);

    const uint32_t late_0 = json_need("\"skipped_late\":");
    const uint32_t low_0  = json_need("\"late_on_wire\":");
    const uint32_t on_0   = json_need("\"ontime\":");
    const uint32_t unv_0  = json_need("\"ontime_unverified\":");
    const int      wire_0 = ft_wire_count_id(0x051);
    tt_command(&ctr);
    ft_run(1000);       /* N answered; the answer completes while the worker is parked */
    CHECK(ft_rx_pending() == 0 && ft_wire_count_id(0x051) == wire_0 + 1,
          "PRECONDITION: the answer to N is not on the wire with the queue empty "
          "(%d waiting)", ft_rx_pending());

    ft_deliver(0x617, TT_FILL, 8);
    tt_command(&ctr);                   /* N+1, behind the filler */
    ft_run(500);        /* the filler: the completion is seen with N+1 behind it */
    CHECK(ft_rx_pending() == 1,
          "PRECONDITION: N+1 is not the one frame waiting (%d waiting)",
          ft_rx_pending());
    CHECK(json_need("\"ontime\":") == on_0
          && json_need("\"ontime_unverified\":") == unv_0,
          "the answer was credited on time with N+1 in the queue behind the "
          "filler: %s", stats());
    ft_run(500);        /* N+1 */

    CHECK(json_need("\"skipped_late\":") == late_0 + 1,
          "N+1 was among the frames counted when the answer to N was seen to "
          "complete, and the device did not book a late skip: %s", stats());
    CHECK(json_need("\"late_on_wire\":") == low_0 + 1,
          "and late_on_wire did not move: %s", stats());
    CHECK(json_need("\"ontime\":") == on_0
          && json_need("\"ontime_unverified\":") == unv_0,
          "the late answer was credited on time as well: %s", stats());
    CHECK(!json_has("\"abort_latched\":true"),
          "one late skip latched an abort: %s", stats());
    keep_alive(50000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "the device stopped inhibiting after one late skip: %s", stats());
    tt_balance("after the late skip");
    teardown();
    case_end();
}

static void case_tt_command_after_the_count_is_on_time(void)
{
    case_begin("case 64: frames counted at the completion with no command "
               "among them: on time, with frames waiting (and no more frames)");
    uint8_t ctr = 0x50;
    tt_inhibit_answered(&ctr);

    const uint32_t skip_0 = json_need("\"skipped\":");
    const uint32_t on_0   = json_need("\"ontime\":");
    const uint32_t unv_0  = json_need("\"ontime_unverified\":");
    tt_command(&ctr);
    ft_run(1000);
    ft_deliver(0x617, TT_FILL, 8);
    ft_deliver(0x617, TT_FILL, 8);
    ft_run(500);        /* filler 1: the completion is seen with 1 frame behind */
    CHECK(ft_rx_pending() == 1,
          "PRECONDITION: one filler is not the one frame waiting (%d waiting)",
          ft_rx_pending());
    tt_command(&ctr);   /* N+1 arrives AFTER the count, behind filler 2 */
    ft_run(500);        /* filler 2: the one counted frame */
    CHECK(json_need("\"ontime_unverified\":") == unv_0 + 1,
          "the one counted frame was removed and was not a command, so the "
          "answer is on time, with frames waiting: %s", stats());
    CHECK(json_need("\"unverified_max_backlog\":") >= 1,
          "the count is not on the page: %s", stats());
    ft_run(500);        /* N+1 */
    CHECK(json_need("\"skipped\":") == skip_0,
          "a command that arrived after the count made the answer a skip; the "
          "device waits for the frames counted and no more: %s", stats());
    CHECK(json_need("\"ontime\":") == on_0,
          "it was counted in `ontime` with a frame waiting: %s", stats());
    tt_balance("after the frames-waiting credit");
    teardown();
    case_end();
}

static void case_tt_empty_queue_is_on_time(void)
{
    case_begin("case 65: an empty queue at the completion is on time at once");
    uint8_t ctr = 0x60;
    tt_inhibit_answered(&ctr);

    const uint32_t on_0  = json_need("\"ontime\":");
    const uint32_t unv_0 = json_need("\"ontime_unverified\":");
    tt_command(&ctr);
    ft_run(1000);
    ft_deliver(0x617, TT_FILL, 8);
    ft_run(500);        /* the filler; nothing behind it */
    CHECK(json_need("\"ontime\":") == on_0 + 1,
          "the answer completed with nothing in the queue and was not credited "
          "on time at once: %s", stats());
    CHECK(json_need("\"ontime_unverified\":") == unv_0,
          "it was counted with frames waiting: %s", stats());
    tt_command(&ctr);
    ft_run(500);
    CHECK(json_need("\"skipped\":") == 0, "a skip: %s", stats());
    teardown();
    case_end();
}

static void case_tt_arrival_between_reads_is_counted(void)
{
    case_begin("case 66: a frame arriving between the completion read and the "
               "count is counted (spec 7 trip 7)");
    uint8_t ctr = 0x70;
    tt_inhibit_answered(&ctr);

    const uint32_t late_0 = json_need("\"skipped_late\":");
    const uint32_t on_0   = json_need("\"ontime\":");
    const uint32_t unv_0  = json_need("\"ontime_unverified\":");
    const int      wire_0 = ft_wire_count_id(0x051);
    tt_command(&ctr);
    ft_run(10);         /* N taken; the answer is in the controller */
    CHECK(ft_wire_count_id(0x051) == wire_0,
          "PRECONDITION: the answer to N is already on the wire, so the arrival "
          "below cannot be placed after its completion read");
    {
        uint8_t next[6];
        memcpy(next, VCM, sizeof(next));
        next[5] = (uint8_t)(ctr++ & 0x0F);
        ft_deliver_at_count(0x051, next, 6);   /* N+1, between the two reads */
    }
    /* No status page read from here until the filler is taken: it would read
     * the controller free on the test thread and fire the arrival early. */
    ft_run(1000);       /* the answer completes while the worker is parked */
    ft_deliver(0x617, TT_FILL, 8);
    ft_run(500);        /* the filler: completion read, N+1 arrives, count */
    CHECK(ft_delivered_at_count() == 1,
          "PRECONDITION: N+1 was not delivered at the count");
    CHECK(ft_rx_pending() == 1,
          "PRECONDITION: N+1 is not waiting (%d waiting)", ft_rx_pending());
    CHECK(json_need("\"ontime\":") == on_0
          && json_need("\"ontime_unverified\":") == unv_0,
          "the answer was credited on time: the count missed the frame that "
          "arrived after the completion read: %s", stats());
    ft_run(500);        /* N+1 */
    CHECK(json_need("\"skipped_late\":") == late_0 + 1,
          "N+1 arrived between the completion read and the count, so it was "
          "counted, and it is the command: a late skip: %s", stats());
    tt_balance("after the late skip");
    teardown();
    case_end();
}

/* RESPOND, with nothing of ours unseen. */
static void tt_probe_answered(uint8_t *ctr, unsigned long *probes_0)
{
    setup();
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_RESPOND, 500) == ESP_OK,
          "PRECONDITION: RESPOND would not arm");
    ft_run(20000);
    for (int i = 0; i < 6; i++)
    {
        uint8_t cmd[6];
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
        feed(0x051, cmd, 6, 20000);
    }
    tt_settle();
    static char page[GI_STATUS_PAGE_CAP];
    gen_inhibit_get_stats_json(page, sizeof(page));
    *probes_0 = cls_sent(page, "\"probe\":{");
    CHECK(*probes_0 >= 3 && *probes_0 != 0xFFFFFFFFul,
          "PRECONDITION: only %lu probes completed: %s", *probes_0, stats());
}

static unsigned long tt_probes_sent(void)
{
    static char page[GI_STATUS_PAGE_CAP];
    gen_inhibit_get_stats_json(page, sizeof(page));
    return cls_sent(page, "\"probe\":{");
}

static void case_tt_probe_counted_command(void)
{
    case_begin("case 67: RESPOND, the next command among the counted frames: "
               "the probe is in neither on-time count (spec 11)");
    uint8_t ctr = 0x20;
    unsigned long probes_0 = 0;
    tt_probe_answered(&ctr, &probes_0);

    const uint32_t on_0   = json_need("\"ontime\":");
    const uint32_t unv_0  = json_need("\"ontime_unverified\":");
    const uint32_t skip_0 = json_need("\"skipped\":");
    const int      wire_0 = ft_wire_count_id(0x7F0);
    tt_command(&ctr);
    ft_run(2000);       /* N; the probe goes at +500 us and completes, unseen */
    CHECK(ft_rx_pending() == 0 && ft_wire_count_id(0x7F0) == wire_0 + 1,
          "PRECONDITION: the probe to N is not on the wire with the queue empty");
    ft_deliver(0x617, TT_FILL, 8);
    tt_command(&ctr);
    ft_run(500);        /* the filler: the probe's completion seen, N+1 behind */
    CHECK(ft_rx_pending() == 1,
          "PRECONDITION: N+1 is not the one frame waiting (%d waiting)",
          ft_rx_pending());
    ft_run(500);        /* N+1: the deadline, then the tick after it credits the
                         * probe to N as sent, untimed; the probe to N+1 goes out
                         * and completes unseen */

    CHECK(json_need("\"ontime\":") == on_0
          && json_need("\"ontime_unverified\":") == unv_0,
          "the probe was counted on time although N+1 was among the frames "
          "counted at its completion: %s", stats());
    CHECK(tt_probes_sent() == probes_0 + 1,
          "the late probe was not still credited as sent (%lu -> %lu): %s",
          probes_0, tt_probes_sent(), stats());
    CHECK(json_need("\"skipped\":") == skip_0,
          "a probe was booked as a skip: %s", stats());
    CHECK(json_need("\"late_on_wire\":") == 0,
          "a probe was booked late_on_wire: %s", stats());
    tt_balance("after the late probe");
    teardown();
    case_end();
}

static void case_tt_probe_not_among_them(void)
{
    case_begin("case 68: RESPOND, frames counted with no command among them: "
               "the probe is on time, with frames waiting (spec 11)");
    uint8_t ctr = 0x30;
    unsigned long probes_0 = 0;
    tt_probe_answered(&ctr, &probes_0);

    const uint32_t on_0  = json_need("\"ontime\":");
    const uint32_t unv_0 = json_need("\"ontime_unverified\":");
    tt_command(&ctr);
    ft_run(2000);
    ft_deliver(0x617, TT_FILL, 8);
    ft_deliver(0x617, TT_FILL, 8);
    ft_run(500);        /* filler 1: the completion seen with 1 frame behind */
    ft_run(500);        /* filler 2 */
    CHECK(json_need("\"ontime_unverified\":") == unv_0 + 1,
          "the probe is not on time, with frames waiting: %s", stats());
    CHECK(json_need("\"ontime\":") == on_0,
          "it was counted in `ontime` with a frame waiting: %s", stats());
    CHECK(tt_probes_sent() == probes_0 + 1, "the probe was not credited: %s",
          stats());
    tt_command(&ctr);
    ft_run(500);
    CHECK(json_need("\"skipped\":") == 0, "a skip in RESPOND: %s", stats());
    tt_balance("after the probe");
    teardown();
    case_end();
}

/*
 * CASES 69 AND 70 -- THE WITHDRAWAL COMES ON THE LATCH'S OWN PASS (spec 5.2
 * item 5: a release or trip "that lands while an answer is queued or still in
 * the controller withdraws it"; reviewer ruling, 2026-11-27).
 *
 * The answer is held in the controller, AWAITING (ft_stall_id), so the
 * withdrawal's first abort-if-awaiting read issues the abort. Each case feeds
 * ONE frame and runs the worker until it next blocks in its receive, with no
 * receive timeout in between: that is one pass, and the latch lands in it. The
 * read must come in it, at or after the frame's delivery.
 *
 * Case 69 latches in gi_tick() (trip 6, the tester's W5 case). On 3d6e36cf the
 * falling edge was seen only at the end of sched_advance(), which comes before
 * gi_tick() on the pass, so the withdrawal waited for the next pass: no read on
 * this one, and on a quiet bus the next is 200 ms later. Case 70 latches in
 * gi_on_frame() (M mode). There the next sched_advance() is the loop top's, a
 * few microseconds later with nothing blocking between, so 3d6e36cf meets
 * case 70 too; it guards the gi_on_frame() call site.
 */
static void wl_hold_the_answer(uint8_t *ctr, const char *which)
{
    setup();
    go_live();
    keep_alive(100000, ctr);
    CHECK(json_has("\"inhibit_live\":true"),
          "%s PRECONDITION: the device is not live, so nothing can withdraw: %s",
          which, stats());
    ft_stall_id(0x051, 1);
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
    feed(0x051, cmd, 6, 1000);
    CHECK(cls_num("inhibit", "held") == 1,
          "%s PRECONDITION: the answer is not in the controller: %s",
          which, stats());
}

/* Feed the latching frame, one pass, and check the read came on that pass. */
static void wl_latch_pass(const char *which, uint32_t id, const uint8_t *d,
                          const char *latched)
{
    const int reads = ft_abort_reads();
    const int aborts = ft_ll_aborts();
    const int64_t t0 = ft_now();
    feed(id, d, 8, 1000);
    const int64_t t1 = ft_now();
    CHECK(ft_in_receive() && ft_rx_pending() == 0,
          "%s PRECONDITION: the worker did not finish the pass: %s", which,
          stats());
    CHECK(json_has(latched) && json_has("\"inhibit_live\":false"),
          "%s PRECONDITION: the latch did not land on this pass: %s", which,
          stats());
    CHECK(ft_abort_reads() > reads,
          "%s: THE LATCH'S PASS MADE NO ABORT-IF-AWAITING READ. The answer in "
          "the controller waits for the next pass, 200 ms later on a quiet bus "
          "(spec 5.2 item 5): %s", which, stats());
    const int64_t at = ft_abort_read_at(reads);
    CHECK(at >= t0 && at <= t1,
          "%s: the withdrawal's first read at %lld us, outside the latch's pass "
          "(%lld to %lld us)", which, (long long)at, (long long)t0,
          (long long)t1);
    CHECK(ft_abort_read_state(reads) == TWAI_PORT_BUF_AWAITING
          && ft_ll_aborts() == aborts + 1,
          "%s: the first read found state %d and %d abort(s) were issued; "
          "AWAITING and 1 expected", which, ft_abort_read_state(reads),
          ft_ll_aborts() - aborts);
}

/* After the latch: one stand-down, booked withdrawn, never on the wire. */
static void wl_after(const char *which, int wire_051_before, uint8_t *ctr)
{
    keep_alive(300000, ctr);
    CHECK(json_need("\"standdown\":") == 1,
          "%s: the withdrawn answer is not ONE stand-down: %s", which, stats());
    CHECK(cls_num("inhibit", "withdrawn") == 1 && cls_num("inhibit", "held") == 0,
          "%s: the answer was not booked `withdrawn`: %s", which, stats());
    CHECK(ft_wire_count_id(0x051) == wire_051_before,
          "%s: the withdrawn answer reached the wire", which);
}

static void case_withdrawn_on_a_gi_tick_latch(void)
{
    case_begin("case 69: a trip gi_tick() latches withdraws the answer in the "
               "controller on the same pass (spec 5.2 item 5)");
    static const uint8_t KEY[8] = { 0x10 };
    uint8_t ctr = 0x50;
    ft_set_bus_errors(0);
    wl_hold_the_answer(&ctr, "case 69");
    const int wire_051_before = ft_wire_count_id(0x051);

    /*
     * err_min_trip error frames in one read. The next gi_tick() records them
     * and trips (spec 7 trip 6); 0x592 is a frame gi_on_frame() latches nothing
     * on, so the latch is gi_tick()'s, on the pass after its receive.
     */
    ft_set_bus_errors(200);
    wl_latch_pass("case 69", 0x592, KEY,
                  "\"abort_reason\":\"error-frame rate exceeded\"");
    wl_after("case 69", wire_051_before, &ctr);
    teardown();
    case_end();
    ft_set_bus_errors(0);
}

static void case_withdrawn_on_a_gi_on_frame_latch(void)
{
    case_begin("case 70: a release gi_on_frame() latches withdraws the answer "
               "in the controller on the same pass (spec 5.2 item 5)");
    uint8_t ctr = 0x60;
    wl_hold_the_answer(&ctr, "case 70");
    const int wire_051_before = ft_wire_count_id(0x051);
    wl_latch_pass("case 70", 0x639, MMODE, "\"disable_reason\":\"m_mode\"");
    wl_after("case 70", wire_051_before, &ctr);
    teardown();
    case_end();
}

/* ---------------------------------------- the gate review fixes, 2026-12-08 -- */

/*
 * ONE ROUND OF THE GATE'S FRAMES, each part chosen (cases 71 to 74): 0x051, the
 * key, the contactors (closed: 11 MAIN_PN_CLOSED_DRIVE; open: 0 ALL_OPEN),
 * 0x411 at `soc` (0.01 %), 0x617 with no fault, 0x639 in Neutral, and, with
 * `gene`, 0x471 and 0x054 at 0 rpm. 30 ms a round, 35 with the GENE pair.
 * Returns the time just before its 0x411 was delivered.
 */
typedef struct
{
    bool     key;
    bool     closed;
    uint32_t soc;
    bool     gene;
} gate_round_t;

static int64_t gate_round(const gate_round_t *r, uint8_t *ctr)
{
    static const uint8_t FLT[8] = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8] = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    static const uint8_t FB[8]  = { 0 };
    static const uint8_t RPM[8] = { 0xFF, 0x7F };        /* GI_RPM_ZERO: 0 rpm */
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
    const uint8_t key[8]  = { (uint8_t)(r->key ? 0x10 : 0x00) };
    const uint8_t cont[8] = { (uint8_t)(r->closed ? (11 << 2) : 0) };
    const uint8_t soc[8]  = { (uint8_t)(r->soc >> 6), (uint8_t)((r->soc & 0x3F) << 2) };

    feed(0x051, cmd, 6, 5000);
    feed(0x592, key, 8, 5000);
    feed(0x440, cont, 8, 5000);
    const int64_t soc_at = ft_now();
    feed(0x411, soc, 8, 5000);
    feed(0x617, FLT, 8, 5000);
    feed(0x639, SHF, 8, 5000); feed_fc();
    if (r->gene)
    {
        feed(0x471, FB, 8, 2500);
        feed(0x054, RPM, 8, 2500);
    }
    return soc_at;
}

static bool is_live(void)
{
    return json_has("\"inhibit_live\":true");
}

/*
 * CASE 71 -- A KEY-ON RESETS THE ONCE-HEARD RULES (spec 7 trips 3 and 5, 7.1
 * "Every key-on resets the once-heard rules"; user 2026-12-08, Q39; gate review
 * F2). Armed and not live (the contactors open), 0x471 and 0x054 heard, then a
 * key-off -> key-on with nothing latched and the GENE pair silent; the
 * contactors close. The device goes live and stays live: trips 3 and 5 wait
 * for the GENE pair to be heard again. Until 2026-12-08 the flags were reset
 * only by a key-on that cleared a latch, so this aborted "inverter lost" on
 * going live.
 */
static void case_keyon_resets_once_heard(void)
{
    case_begin("case 71: a key-on with nothing latched resets the once-heard "
               "rules of trips 3 and 5 (spec 7.1, Q39)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = false, .soc = 5000, .gene = true };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    for (int i = 0; i < 60; i++)
    {
        gate_round(&r, &ctr);
    }
    CHECK(!is_live() && json_has("\"fb_ever\":true") && json_has("\"rpm_ever\":true"),
          "PRECONDITION: not live with 0x471 and 0x054 heard: %s", stats());

    /* The key-off, the GENE pair silent from here on. */
    r.key = false;
    r.gene = false;
    for (int i = 0; i < 20; i++)
    {
        gate_round(&r, &ctr);
    }
    CHECK(json_has("\"abort_latched\":false") && json_has("\"disabled\":false"),
          "PRECONDITION: something latched during the key-off: %s", stats());

    /* The key-on, nothing latched. */
    r.key = true;
    gate_round(&r, &ctr);
    CHECK(json_has("\"fb_ever\":false") && json_has("\"rpm_ever\":false"),
          "the key-on with nothing latched did not reset fb_ever and rpm_ever: %s",
          stats());

    /* The contactors close, the GENE pair still silent. */
    r.closed = true;
    for (int i = 0; i < 40; i++)
    {
        gate_round(&r, &ctr);
    }
    CHECK(is_live() && json_has("\"abort_reason\":\"\""),
          "went live and tripped, or never went live, with 0x471 silent since "
          "the key-on (trip 3 must wait for it to be heard again): %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 72 -- A LOW SoC HOLDS THE GATE, ONE READING EACH WAY (spec 7 condition
 * 2, 6.2; user 2026-12-08, F7). The contactors closed throughout, 0x411 at
 * 20.99 %: never live; past the BMS wake guard, arm_block reads "SoC below
 * 21 %" (16) after two counting readings, before the release's fifth. Then
 * one reading at 21.00 % lets it go live: no debounce on the way in. Until
 * 2026-12-08 the device went live at the first counting reading, whatever it
 * read.
 */
static void case_low_soc_holds_the_gate(void)
{
    case_begin("case 72: a counting 0x411 below 21.00 % holds the gate, and one "
               "at 21.00 % opens it (spec 7 condition 2, F7)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 2099, .gene = false };
    bool live_ever = false;

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int64_t wake = gate_round(&r, &ctr);
    while (ft_now() < wake + 1500000)
    {
        gate_round(&r, &ctr);
        live_ever = live_ever || is_live();
    }
    gate_round(&r, &ctr);
    gate_round(&r, &ctr);
    live_ever = live_ever || is_live();
    CHECK(!live_ever, "went live on readings of 20.99 %%: %s", stats());
    CHECK(json_has("\"arm_block\":\"SoC below 21 %\"") && json_has("\"disabled\":false"),
          "arm_block does not read \"SoC below 21 %%\" after two counting readings "
          "of 20.99 %%, or the release latched early: %s", stats());
    CHECK(json_has("\"soc_since_valid\":true"),
          "no reading counted past the BMS wake guard, so the block above is not "
          "the SoC test: %s", stats());

    r.soc = 2100;
    gate_round(&r, &ctr);
    CHECK(is_live(), "one counting reading of 21.00 %% did not let it go live: %s",
          stats());
    teardown();
    case_end();
}

/*
 * CASE 73 -- THE RELEASE STILL NEEDS FIVE (spec 6.2, 7 condition 2, F7): with
 * 0x411 held at 20.99 % the device never goes live, and the low-SoC release
 * latches at the fifth counting reading.
 */
static void case_low_soc_releases_at_five(void)
{
    case_begin("case 73: 0x411 held below 21.00 %: never live, and the release "
               "latches at the fifth counting reading (spec 6.2)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 2099, .gene = false };
    bool live_ever = false;

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    /*
     * Up to the first reading that counts, which sets soc_since_valid: a
     * round started just inside the guard can deliver its 0x411 past it, so
     * the count starts there, not at a round boundary.
     */
    for (int i = 0; i < 100 && !json_has("\"soc_since_valid\":true"); i++)
    {
        gate_round(&r, &ctr);
        live_ever = live_ever || is_live();
    }
    CHECK(json_has("\"soc_since_valid\":true"),
          "PRECONDITION: no reading counted within 3 s: %s", stats());
    for (int i = 0; i < 3; i++)
    {
        gate_round(&r, &ctr);
        live_ever = live_ever || is_live();
    }
    CHECK(json_has("\"disabled\":false"),
          "the release latched before the fifth counting reading: %s", stats());
    gate_round(&r, &ctr);
    live_ever = live_ever || is_live();
    CHECK(json_has("\"disabled\":true"),
          "the release did not latch at the fifth counting reading: %s", stats());
    CHECK(!live_ever, "went live on readings of 20.99 %%: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 74 -- THE BMS WAKE GUARD (spec 6.2, "A reading counts only from 1.5 s
 * after the BMS wakes"; user 2026-12-08, Q41). The contactors read closed from
 * the first round, and 0x411 reads a wrong 15.00 % for 1.2 s after the wake,
 * then 50.00 %. Nothing in the guard counts: no release, arm_block "SoC not yet
 * valid" (9) at 1.3 s, not live before 1.5 s; the first reading at 1.5 s or
 * more counts, and the device goes live by 1.6 s. Until 2026-12-08 the
 * contactor rule alone let the five wrong readings latch the release.
 */
static void case_bms_wake_guard(void)
{
    case_begin("case 74: 0x411 within 1.5 s of the BMS wake counts toward nothing "
               "(spec 6.2, Q41)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 1500, .gene = false };
    bool live_early = false;

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int64_t wake = gate_round(&r, &ctr);
    while (ft_now() < wake + 1200000)
    {
        gate_round(&r, &ctr);
        live_early = live_early || is_live();
    }
    r.soc = 5000;
    while (ft_now() < wake + 1300000)
    {
        gate_round(&r, &ctr);
        live_early = live_early || is_live();
    }
    CHECK(json_has("\"disabled\":false"),
          "readings of 15.00 %% inside the guard latched the release: %s", stats());
    CHECK(json_has("\"arm_block\":\"SoC not yet valid (contactors)\""),
          "arm_block inside the guard is not 9, \"SoC not yet valid\": %s", stats());
    while (ft_now() < wake + 1440000)
    {
        gate_round(&r, &ctr);
        live_early = live_early || is_live();
    }
    CHECK(!live_early, "went live inside the BMS wake guard: %s", stats());
    while (ft_now() < wake + 1600000)
    {
        gate_round(&r, &ctr);
    }
    CHECK(is_live(), "not live 1.6 s after the wake, though readings from 1.5 s "
          "count: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 75 -- A NEW IMAGE GOES LIVE ONLY ONCE IT IS MARKED VALID (spec 7
 * condition 10, 5.1 item 3, 9.1; user 2026-12-08, Q43). The running image is
 * pending verify; past the BMS wake guard with every other condition met, the
 * device is not live and arm_block reads "boot flash writes pending" (17).
 * Once the image reads valid, it goes live within the 50 ms poll.
 */
static void case_pending_image_holds_the_gate(void)
{
    case_begin("case 75: a running image pending verify holds the gate until it "
               "is marked valid (spec 7 condition 10, Q43)");
    ft_set_image_state(ESP_OTA_IMG_PENDING_VERIFY);
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };
    bool live_ever = false;

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    for (int i = 0; i < 70; i++)
    {
        gate_round(&r, &ctr);
        live_ever = live_ever || is_live();
    }
    CHECK(!live_ever, "went live with the running image pending verify: %s", stats());
    CHECK(json_has("\"arm_block\":\"boot flash writes pending\""),
          "arm_block does not read 17 with the image pending verify: %s", stats());

    ft_set_image_state(ESP_OTA_IMG_VALID);
    for (int i = 0; i < 4; i++)
    {
        gate_round(&r, &ctr);
    }
    CHECK(is_live(), "not live within 120 ms of the image reading valid: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 76 -- NOTHING GOES LIVE BEFORE THE RADIO HAS STARTED (spec 7 condition
 * 10, 5.1 item 3; Q43): the boot's radio calibration, and its store, come in
 * esp_wifi_start(), which main.c reports through gen_inhibit_radio_started().
 * Before that report the device is not live and arm_block reads 17; after it,
 * it goes live.
 */
static void case_radio_start_holds_the_gate(void)
{
    case_begin("case 76: the device does not go live before Wi-Fi has started "
               "(spec 7 condition 10, Q43)");
    setup_before_radio();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };
    bool live_ever = false;

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    for (int i = 0; i < 70; i++)
    {
        gate_round(&r, &ctr);
        live_ever = live_ever || is_live();
    }
    CHECK(!live_ever, "went live before the radio started: %s", stats());
    CHECK(json_has("\"arm_block\":\"boot flash writes pending\""),
          "arm_block does not read 17 before the radio started: %s", stats());

    gen_inhibit_radio_started();
    for (int i = 0; i < 2; i++)
    {
        gate_round(&r, &ctr);
    }
    CHECK(is_live(), "not live after the radio started: %s", stats());
    teardown();
    case_end();
}

/*
 * SPEC 7 TRIP 6 COUNTS ERROR EVENTS (user, 2026-12-10, Q58, Q61 and Q64).
 * Cases 77 and 78 drive the core's grouping, gi_errev_t, directly; 79 and 80
 * drive it through gen_inhibit.c, as the TWAI interrupt does on the device;
 * 81 is spec 11's ctr_bad after a stale 0x051 (Q62).
 */
static uint32_t errev_count(const int64_t *t, int n, int64_t w)
{
    gi_errev_t ev;
    gi_errev_init(&ev);
    gi_errev_start(&ev);
    gi_errev_irq(&ev, true, false, 0, w);       /* a good frame opens the gate */
    for (int i = 0; i < n; i++)
    {
        gi_errev_irq(&ev, false, true, t[i], w);
    }
    return ev.events;
}

/*
 * "Every error interrupt within W after that START belongs to the same
 * event." Measured from the event's first interrupt: a window measured from
 * the latest interrupt chains, and a storm becomes one event that never ends.
 * Each check below fails on a chained window.
 */
static void case_errev_window_from_first(void)
{
    case_begin("case 77: an error event is every interrupt within W of its FIRST "
               "interrupt; a chained window fails (spec 7 trip 6, Q58, Q64, Q65)");
    const int64_t W = GI_ERR_EVENT_W_US;
    CHECK(W == 200, "GI_ERR_EVENT_W_US is %lld us; spec 7 sets W to 200 us "
          "(user, 2026-12-11, Q65)", (long long)W);

    /* 120 us apart: 0 and 120 are one event; 240 is 240 after its start. */
    static const int64_t spaced[] = { 0, 120, 240, 360 };
    uint32_t n = errev_count(spaced, 4, W);
    CHECK(n == 2, "interrupts at 0, 120, 240, 360 us with W 200 us counted "
          "%u events, not 2 (0-120 and 240-360). 1 is a window measured from "
          "the latest interrupt", (unsigned)n);

    /* A storm: an interrupt every 20 us for 2 ms is one event per 220 us. */
    int64_t storm[100];
    for (int i = 0; i < 100; i++)
    {
        storm[i] = (int64_t)i * 20;
    }
    n = errev_count(storm, 100, W);
    CHECK(n == 10, "a 2 ms storm of interrupts 20 us apart counted %u events, "
          "not 10 (starts 0, 220, ..., 1980): spec 7 says a storm still counts "
          "about one event per W", (unsigned)n);

    /* The edge: W after the start is "within"; one microsecond more is not. */
    static const int64_t edge_in[]  = { 0, 200 };
    static const int64_t edge_out[] = { 0, 201 };
    n = errev_count(edge_in, 2, W);
    CHECK(n == 1, "an interrupt exactly W after the event's start started a new "
          "event (%u events); 'within W' includes W", (unsigned)n);
    n = errev_count(edge_out, 2, W);
    CHECK(n == 2, "an interrupt W + 1 us after the event's start joined it (%u "
          "events)", (unsigned)n);

    /* Widely spaced errors are one event each, as one error frame was. */
    static const int64_t apart[] = { 0, 5000, 10000 };
    n = errev_count(apart, 3, W);
    CHECK(n == 3, "three interrupts 5 ms apart counted %u events, not 3",
          (unsigned)n);
    case_end();
}

/*
 * "After each driver start, error interrupts before the first frame received
 * without error are not recorded for trip 6."
 */
static void case_errev_first_good_frame(void)
{
    case_begin("case 78: after each driver start, no error event before the first "
               "frame received without error (spec 7 trip 6, Q58, Q61, Q66)");
    const int64_t W = GI_ERR_EVENT_W_US;
    gi_errev_t ev;
    gi_errev_init(&ev);

    gi_errev_start(&ev);
    gi_errev_irq(&ev, false, true, 0, W);
    gi_errev_irq(&ev, false, true, 5000, W);
    CHECK(ev.events == 0 && ev.dropped == 2,
          "two error interrupts before any frame after the start counted %u "
          "events (dropped %u); none may count", (unsigned)ev.events,
          (unsigned)ev.dropped);

    gi_errev_irq(&ev, true, false, 6000, W);
    gi_errev_irq(&ev, false, true, 7000, W);
    CHECK(ev.events == 1, "the first error after a good frame counted %u events, "
          "not 1", (unsigned)ev.events);

    /* A new start closes the gate again, and ends the event in progress. */
    gi_errev_start(&ev);
    gi_errev_irq(&ev, false, true, 7100, W);
    CHECK(ev.events == 1, "an error after the next driver start and before its "
          "first frame counted (%u events): the gate is per start",
          (unsigned)ev.events);

    /* One interrupt with a received frame and a bus error: frame first. */
    gi_errev_irq(&ev, true, true, 7200, W);
    CHECK(ev.events == 2, "an interrupt carrying a received frame and a bus "
          "error did not count its error (%u events), or joined the event the "
          "start ended", (unsigned)ev.events);

    /* The gate stays open for the rest of this start. */
    gi_errev_irq(&ev, false, true, 20000, W);
    CHECK(ev.events == 3, "an error well after the first frame counted %u "
          "events in all, not 3", (unsigned)ev.events);
    case_end();
}

/* Armed in INHIBIT and the driver installed by the worker; no frame yet. */
static void arm_without_frames(void)
{
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    ft_run(50000);
}

/*
 * A worker pass, which is where the core records new events. On a quiet bus
 * ft_run() alone gives the worker no pass (case 38), so this feeds a 0x051.
 * The frame is a receive interrupt too, so it opens the gate, after the
 * errors before it were already judged.
 */
static void pass_with_frame(uint8_t ctr)
{
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(ctr & 0x0F);
    feed(0x051, cmd, 6, 5000);
    ft_run(20000);
}

static void case_errev_device_gate(void)
{
    case_begin("case 79: on the device path, error interrupts before the first "
               "received frame count on drv.bus_error but not in err_n (spec 7 "
               "trip 6, spec 11, Q61)");
    ft_set_bus_errors(0);
    setup();
    arm_without_frames();

    /*
     * Spec 7's threshold is 200 since 2026-12-13 (Q95), and spec 11's err_n
     * caps at 200. So the open gate's errors are 190, no burst, which leaves
     * room to see 12 wrongly recorded ones after the reinstall; then 10 more
     * after its first frame make the burst.
     */
    int64_t t = ft_now();
    for (int i = 0; i < 12; i++)
    {
        ft_err_irq_at(t + (int64_t)i * 5000);
    }
    /* The first good frame: it gives the pass, and opens the gate after. */
    pass_with_frame(0);
    CHECK(json_need("\"bus_error\":") == 12,
          "drv.bus_error does not read the 12 raw interrupts: %s", stats());
    CHECK(json_need("\"err_n\":") == 0,
          "error interrupts before the first received frame were recorded for "
          "trip 6: %s", stats());

    /*
     * The gate is open now; 190 errors count. 1 ms apart, not 5: the
     * interrupt times run ahead of the clock, and must end before the
     * reinstall's below, or those would join this run's last event.
     */
    t = ft_now() + 10000;
    for (int i = 0; i < 190; i++)
    {
        ft_err_irq_at(t + (int64_t)i * 1000);
    }
    pass_with_frame(1);
    CHECK(json_need("\"err_n\":") == 190,
          "190 error interrupts 1 ms apart after the first frame did not read "
          "as 190 events: %s", stats());
    CHECK(json_has("\"err_burst\":false"),
          "190 events read as a burst; spec 7's threshold is 200: %s", stats());
    CHECK(json_need("\"bus_error\":") == 202, "drv.bus_error is not raw: %s",
          stats());

    /* A re-arm from OFF reinstalls the driver, and the gate closes again. */
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_run(300000);
    ft_set_bus_errors(0);
    arm_without_frames();
    t = ft_now();
    for (int i = 0; i < 12; i++)
    {
        ft_err_irq_at(t + (int64_t)i * 5000);
    }
    pass_with_frame(2);
    CHECK(json_need("\"bus_error\":") == 12,
          "drv.bus_error after the reinstall is not the 12 new interrupts: %s",
          stats());
    /*
     * err_n still holds the 190 of the first arm: only a key-on clears the
     * history (spec 7). None of the 12 after the reinstall may join them.
     */
    CHECK(json_need("\"err_n\":") == 190,
          "error interrupts after a reinstall and before its first frame were "
          "recorded: %s", stats());

    /* The gate is open again: 10 more, 200 in the window, a burst. */
    t = ft_now() + 10000;
    for (int i = 0; i < 10; i++)
    {
        ft_err_irq_at(t + (int64_t)i * 5000);
    }
    pass_with_frame(3);
    CHECK(json_need("\"err_n\":") == 200,
          "10 more error interrupts after the reinstall's first frame did not "
          "make 200 events: %s", stats());
    CHECK(json_has("\"err_burst\":true"),
          "200 events in the window do not read as a burst: %s", stats());
    teardown();
    case_end();
    ft_set_bus_errors(0);
}

static void case_errev_device_grouping(void)
{
    case_begin("case 80: on the device path, a 0.6 ms run of interrupts 20 us "
               "apart is 3 events in err_n and 30 on drv.bus_error (spec 7 "
               "trip 6, spec 11, Q58, Q64, Q65)");
    ft_set_bus_errors(0);
    setup();
    arm_without_frames();
    pass_with_frame(0);

    const int64_t t = ft_now() + 10000;
    for (int i = 0; i < 30; i++)
    {
        ft_err_irq_at(t + (int64_t)i * 20);
    }
    pass_with_frame(1);
    CHECK(json_need("\"err_n\":") == 3,
          "30 interrupts 20 us apart over 580 us read as %u events, not 3 "
          "(W 200 us: starts at 0, 220 and 440 us; 1 is a chained window, 30 "
          "is no grouping): %s", (unsigned)json_u32("\"err_n\":"), stats());
    CHECK(json_need("\"bus_error\":") == 30, "drv.bus_error is not raw: %s",
          stats());
    teardown();
    case_end();
    ft_set_bus_errors(0);
}

/*
 * Spec 11 (user, 2026-12-10, Q62): "A counter jump in the first 0x051 after
 * 0x051 was stale is not a missed step, and ctr_bad does not count it." The
 * control first: a jump while 0x051 is fresh still counts.
 */
static void case_ctr_jump_after_stale(void)
{
    case_begin("case 81: a counter jump in the first 0x051 after 0x051 was stale "
               "is not counted in ctr_bad; one while fresh is (spec 11, Q62)");
    setup();
    arm_without_frames();
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    for (int i = 0; i < 5; i++)
    {
        cmd[5] = (uint8_t)i;
        feed(0x051, cmd, 6, 10000);
    }
    cmd[5] = 9;                         /* fresh: 4 -> 9 is a missed step */
    feed(0x051, cmd, 6, 10000);
    CHECK(json_need("\"ctr_bad\":") == 1,
          "a counter jump while 0x051 was fresh is not counted: %s", stats());

    ft_run(700000);                     /* 0x051 stale: over fresh_us, 0.5 s */
    cmd[5] = 2;                         /* the VCM's counter restarted */
    feed(0x051, cmd, 6, 10000);
    CHECK(json_need("\"ctr_bad\":") == 1,
          "the first 0x051 after 0x051 was stale counted its counter jump: %s",
          stats());
    cmd[5] = 7;                         /* fresh again: 2 -> 7 is a missed step */
    feed(0x051, cmd, 6, 10000);
    CHECK(json_need("\"ctr_bad\":") == 2,
          "a counter jump after 0x051 was fresh again is not counted: %s",
          stats());
    teardown();
    case_end();
}

/*
 * One histogram object from the page, read inside its own braces: every
 * histogram has the same keys, so an unscoped read answers about the first one.
 * Returns false if the object is missing or a field is absent.
 */
typedef struct
{
    unsigned long count, min_us, max_us, mean_us, bucket_sum;
    int nbuckets;
} page_hist_t;

static bool page_hist(const char *page, const char *name, page_hist_t *h)
{
    char needle[32];
    snprintf(needle, sizeof(needle), "\"%s\":{", name);
    const char *o = strstr(page, needle);
    if (o == NULL) { return false; }
    const char *end = strchr(o, '}');
    if (end == NULL) { return false; }
    static const char *const keys[] = {
        "\"count\":", "\"min_us\":", "\"max_us\":", "\"mean_us\":"
    };
    unsigned long *const dst[] = { &h->count, &h->min_us, &h->max_us, &h->mean_us };
    for (int k = 0; k < 4; k++)
    {
        const char *p = strstr(o, keys[k]);
        if (p == NULL || p > end) { return false; }
        *dst[k] = strtoul(p + strlen(keys[k]), NULL, 10);
    }
    const char *b = strstr(o, "\"buckets\":[");
    if (b == NULL || b > end) { return false; }
    b += strlen("\"buckets\":[");
    h->nbuckets = 0;
    h->bucket_sum = 0;
    while (b < end && *b != ']')
    {
        char *q;
        h->bucket_sum += strtoul(b, &q, 10);
        h->nbuckets++;
        b = (*q == ',') ? q + 1 : q;
    }
    return true;
}

/* n rounds of one 0x051 and one 0x592, 10 ms apart. */
static void feed_051_rounds(int n)
{
    static const uint8_t KEY[8] = { 0x10 };
    uint8_t cmd[6];
    for (int i = 0; i < n; i++)
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(i & 0x0F);
        feed(0x051, cmd, 6, 5000);
        feed(0x592, KEY, 8, 5000);
    }
}

static void case_decide_histogram(void)
{
    case_begin("case 82: the decide histogram counts every 0x051 in INHIBIT and "
               "PASSIVE and none in other modes, with rx_gap's fields and edges "
               "(spec 11, 12.4, Q68)");
    static char page[GI_STATUS_PAGE_CAP];
    static const struct { gen_inhibit_mode_t mode; const char *name; bool decides; }
        modes[] = {
            { GEN_INHIBIT_OFF,     "OFF",     false },
            { GEN_INHIBIT_OBSERVE, "OBSERVE", false },
            { GEN_INHIBIT_RESPOND, "RESPOND", false },
            { GEN_INHIBIT_INHIBIT, "INHIBIT", true },
            { GEN_INHIBIT_PASSIVE, "PASSIVE", true },
        };
    const int n051 = 9;
    for (size_t m = 0; m < sizeof(modes) / sizeof(modes[0]); m++)
    {
        setup();
        if (modes[m].mode != GEN_INHIBIT_OFF)
        {
            CHECK(gen_inhibit_set_mode(modes[m].mode, 500) == ESP_OK,
                  "%s: the arm was refused", modes[m].name);
            ft_run(50000);
        }
        feed_051_rounds(n051);
        gen_inhibit_get_stats_json(page, sizeof(page));
        page_hist_t d = { 0 }, g = { 0 };
        const bool have_d = page_hist(page, "decide", &d);
        const bool have_g = page_hist(page, "rx_gap", &g);
        CHECK(have_d && have_g,
              "%s: the page has no complete decide or rx_gap object: %s",
              modes[m].name, page);
        if (!have_d || !have_g) { teardown(); continue; }
        CHECK(d.nbuckets == GI_NBUCKETS && d.nbuckets == g.nbuckets,
              "%s: decide has %d buckets, rx_gap %d; spec 11 gives both the "
              "same %d edges: %s", modes[m].name, d.nbuckets, g.nbuckets,
              GI_NBUCKETS, page);
        CHECK(d.bucket_sum == d.count,
              "%s: decide's buckets hold %lu against a count of %lu: %s",
              modes[m].name, d.bucket_sum, d.count, page);
        const unsigned long want = modes[m].decides ? (unsigned long)n051 : 0;
        CHECK(d.count == want,
              "%s: decide counted %lu of %d 0x051 (and %d other frames); spec "
              "11 wants %lu: %s", modes[m].name, d.count, n051, n051, want, page);
        if (modes[m].decides && d.count > 0)
        {
            CHECK(d.min_us <= d.mean_us && d.mean_us <= d.max_us,
                  "%s: decide min %lu, mean %lu, max %lu are out of order",
                  modes[m].name, d.min_us, d.mean_us, d.max_us);
            /* The shim's clock moves 1 us per read: a decision is a few reads. */
            CHECK(d.max_us < 1000,
                  "%s: decide max %lu us on the shim, so it does not end at "
                  "the decision: %s", modes[m].name, d.max_us, page);
        }
        teardown();
    }

    /*
     * Live INHIBIT: the decision ends before the answer is queued, so every
     * decide figure is under every response figure (RX to completion), and
     * decide counts every 0x051 since the arm, as rx_gap does, plus the first.
     */
    setup();
    go_live();
    CHECK(json_has("\"inhibit_live\":true"), "the device did not go live: %s",
          stats());
    feed_051_rounds(10);        /* the other interlocks stay fresh for 0.5 s */
    ft_run(20000);
    gen_inhibit_get_stats_json(page, sizeof(page));
    page_hist_t d = { 0 }, g = { 0 }, r = { 0 };
    const bool ok = page_hist(page, "decide", &d) && page_hist(page, "rx_gap", &g)
                    && page_hist(page, "response", &r);
    CHECK(ok, "live INHIBIT: a histogram is missing: %s", page);
    if (ok)
    {
        CHECK(r.count >= 5,
              "live INHIBIT: only %lu responses, so the bound below proves "
              "nothing: %s", r.count, page);
        CHECK(d.count == g.count + 1,
              "live INHIBIT: decide counted %lu 0x051, rx_gap %lu gaps: %s",
              d.count, g.count, page);
        CHECK(d.max_us < r.min_us,
              "live INHIBIT: decide max %lu us is not under response min %lu "
              "us, so it does not end before the answer is queued: %s",
              d.max_us, r.min_us, page);
    }
    teardown();
    case_end();
}

/*
 * CASE 83 -- spec 11, "The page names the bootloader" (user, 2026-12-12, Q74).
 *
 * boot_sha256 is the SHA-256 of the bootloader at 0x0, over the length its
 * header gives, made once at the first page request and not on the boot path.
 * The bench (12.4, "the page names the bootloader") compares it with the
 * board's bootloader.bin and the bytes at 0x0; what it cannot see is when the
 * hash is made and how often, or a length or type slip that happens to give
 * the same bytes on one board. The mock (shim_harness.c) answers the real hash
 * only for address 0x0, the header's length and plain data, and another value
 * for anything else. The expected text is a literal, so a formatting slip
 * shows.
 */
/*
 * setup() WITHOUT THE INVARIANT HOOK, with the bootloader staged before
 * gen_inhibit_init(). The hook reads the page at every step (tx_ok), so under
 * setup() the first page request comes from the harness inside setup() itself,
 * and nothing would show whether init or the worker read 0x0. ft_reset()
 * restages the default image, so the staging comes after it.
 */
static void setup_boot(esp_err_t meta_err, uint32_t len, esp_err_t sha_err)
{
    ft_reset();
    ft_deliver_at_count_reset();
    g_wv_reported = 0;
    ft_set_step_hook(NULL);
    ml_clear();
    port_once();
    ft_set_boot_image(meta_err, len, sha_err);
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
}

static void case_page_names_the_bootloader(void)
{
    case_begin("case 83: the page names the bootloader (spec 11)");
    static const char *const want =
        "\"boot_sha256\":\"00b0071da2a167d288183a2d9c81b1dc"
        "ea3d3ff09719fed4225df126e0fd450c\",";

    /* Not on the boot path: init and the worker read nothing at 0x0. */
    setup_boot(ESP_OK, 19088, ESP_OK);
    ft_run(20000);
    ft_boot_calls_t c = ft_boot_calls();
    CHECK(c.meta_calls == 0 && c.sha_calls == 0,
          "the bootloader was read before any page was asked for (%d header "
          "reads, %d hashes): spec 11 makes it at the first page request, not "
          "on the boot path", c.meta_calls, c.sha_calls);

    /* The first page: the header's length, inside the region, as data. */
    CHECK(json_has(want),
          "the first page's boot_sha256 is not the bootloader's SHA-256 over "
          "the header's length, as 64 lowercase hex characters");
    c = ft_boot_calls();
    CHECK(c.meta_calls == 1 && c.meta_offset == 0x0 && c.meta_size == 0x8000,
          "the header is not read once, at 0x0, within the 0x8000 bytes below "
          "the partition table (%d reads, last at 0x%lx size 0x%lx)",
          c.meta_calls, (unsigned long)c.meta_offset,
          (unsigned long)c.meta_size);
    CHECK(c.sha_calls == 1 && c.sha_address == 0x0 && c.sha_size == 19088
          && c.sha_type == 0x01,
          "the hash is not made once over 0x0 and the header's 19088 bytes as "
          "plain data (%d hashes, last at 0x%lx, %lu bytes, type %d)",
          c.sha_calls, (unsigned long)c.sha_address,
          (unsigned long)c.sha_size, c.sha_type);

    /* Once: later pages, live or not, carry it without reading again. */
    go_live();
    feed_051_rounds(5);
    for (int i = 0; i < 3; i++)
    {
        CHECK(json_has(want), "page %d after the first lost boot_sha256", i);
    }
    c = ft_boot_calls();
    CHECK(c.meta_calls == 1 && c.sha_calls == 1,
          "the bootloader was read again after the first page (%d header "
          "reads, %d hashes): spec 11 makes it once", c.meta_calls,
          c.sha_calls);
    teardown();

    /* Another length by the header: the hash follows it. */
    setup_boot(ESP_OK, 21888, ESP_OK);
    CHECK(json_has(want) && ft_boot_calls().sha_size == 21888,
          "with a 21888-byte image by the header the hash was not made over "
          "21888 bytes (made over %lu)",
          (unsigned long)ft_boot_calls().sha_size);
    teardown();

    /*
     * Failures: null, and latched, so a later page does not hash something
     * else. A header that does not parse; a length outside the region, or
     * none; a hash that fails.
     */
    static const struct {
        esp_err_t meta_err;
        uint32_t  len;
        esp_err_t sha_err;
        int       sha_calls;
        const char *what;
    } fail[] = {
        { ESP_FAIL, 19088,  ESP_OK,   0, "the header does not parse" },
        { ESP_OK,   0x8001, ESP_OK,   0, "the header's length passes the region" },
        { ESP_OK,   0,      ESP_OK,   0, "the header gives no length" },
        { ESP_OK,   19088,  ESP_FAIL, 1, "the hash fails" },
    };
    for (size_t k = 0; k < sizeof(fail) / sizeof(fail[0]); k++)
    {
        setup_boot(fail[k].meta_err, fail[k].len, fail[k].sha_err);
        CHECK(json_has("\"boot_sha256\":null,"),
              "%s, and the page's boot_sha256 is not null", fail[k].what);
        ft_set_boot_image(ESP_OK, 19088, ESP_OK);
        CHECK(json_has("\"boot_sha256\":null,"),
              "%s, and a later page tried again: the outcome is latched",
              fail[k].what);
        c = ft_boot_calls();
        CHECK(c.meta_calls == 1 && c.sha_calls == fail[k].sha_calls,
              "%s: %d header reads and %d hashes, expected 1 and %d",
              fail[k].what, c.meta_calls, c.sha_calls, fail[k].sha_calls);
        teardown();
    }
    case_end();
}

/* ------------------------------ force-inhibit, spec 6.5 (user, 2026-12-13) -- */

/*
 * CASE 84 -- NO force_inhibit OUTSIDE THE forceinh BUILD (spec 11, Q89: "Other
 * builds do not carry the field"). This binary is built without
 * GI_FORCE_INHIBIT, as every build but forceinh is.
 */
static void case_no_force_field_without_the_switch(void)
{
    case_begin("case 84: the page has no force_inhibit without GI_FORCE_INHIBIT "
               "(spec 11, Q89)");
    setup();
    CHECK(!GI_FORCE_INHIBIT, "PRECONDITION: this binary has GI_FORCE_INHIBIT on");
    CHECK(json_has("\"boot_sha256\":") && !json_has("force_inhibit"),
          "the page carries force_inhibit, or the page could not be read: %s",
          stats());
    teardown();
    case_end();
}

/*
 * CASE 116 -- NO twai_port OBJECT OUTSIDE THE abortarb BUILDS (spec 12.4; user,
 * 2026-12-30, Q199). The harness takes an image with the object for the test
 * build, and one without it for the product's.
 */
static void case_no_arb_object_without_the_switch(void)
{
    case_begin("case 116: the page has no twai_port object without "
               "TWAI_PORT_ABORT_IN_ARBITRATION (spec 12.4)");
    setup();
    CHECK(json_has("\"boot_sha256\":") && !json_has("twai_port")
          && !json_has("aborts_in_arbitration"),
          "the page has T23's figures, or the page could not be read: %s",
          stats());
    teardown();
    case_end();
}

/* ------------- the buffer free while the frame still goes out (Q201), 2026-12-31 -- */

/*
 * Give frames until a page is handed over: the time, or -1. No frame follows. The
 * worker books an answer as sent at the next received frame, and a page goes out
 * then, so this gives a 0x592 after each 0x051 and looks (keep_alive() gives the
 * other frames of the set, 10 ms apart, and a page is over by its return).
 */
static int64_t et_page_starts(uint8_t *ctr)
{
    static const uint8_t KEY[8] = { 0x10 };
    ft_run(4000);                       /* a page already on the wire ends, */
    ft_deliver(0x592, KEY, 8);          /* and is booked */
    ft_run(50);
    if (cls_num("telemetry", "held") == 1) { return ft_now(); }
    for (int i = 0; i < 400; i++)
    {
        uint8_t cmd[6];
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
        ft_deliver(0x051, cmd, 6);
        ft_run(1000);
        ft_deliver(0x592, KEY, 8);
        ft_run(50);
        if (cls_num("telemetry", "held") == 1) { return ft_now(); }
        keep_alive(1000, ctr);
    }
    return -1;
}

/*
 * CASE 117 -- AN ANSWER BEHIND A PAGE THAT GOES ON AFTER ITS ABORT. The page
 * awaits arbitration and enters it as the abort lands. That frees the buffer at
 * once (TBS = 1) with the page still on the wire (TS = 1) for 3 ms. The answer
 * must not be loaded before the page's end, and must go out within about 1 ms
 * after it, with no other frame to wake the worker.
 */
static void case_answer_after_an_early_free(void)
{
    case_begin("case 117: an answer waits for the end of the page that it aborted, "
               "and no longer (Q201)");
    setup();
    uint8_t ctr = 0x30;
    go_live();
    keep_alive(100000, &ctr);
    CHECK(json_has("\"inhibit_live\":true"), "PRECONDITION: not live: %s", stats());
    static const uint32_t PAGES[] = { 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
    for (int i = 0; i < 5; i++) { ft_set_air_time_id(PAGES[i], 3000); }
    ft_set_air_time_id(0x051, 200);
    twai_fake_set_early_free(1000000);

    for (int round = 0; round < 3; round++)
    {
        const uint32_t freed = twai_fake_early_frees();
        for (int i = 0; i < 5; i++) { ft_stall_id(PAGES[i], 100); }
        CHECK(et_page_starts(&ctr) >= 0, "PRECONDITION: no page in the controller: %s", stats());
        const int wire = ft_wire_count_id(0x051);
        uint8_t cmd[6];
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(ctr++ & 0x0F);
        for (int i = 0; i < 5; i++) { ft_stall_id(PAGES[i], 0); }
        twai_fake_race_next_abort(0);
        const int64_t t0 = ft_now();
        ft_deliver(0x051, cmd, 6);
        ft_run(500);
        CHECK(twai_fake_early_frees() == freed + 1,
              "PRECONDITION: the page was not freed early: %s", stats());
        CHECK(ft_wire_count_id(0x051) == wire && cls_num("inhibit", "handed") == cls_num("inhibit", "sent"),
              "the answer was loaded with the page still on the wire: %s", stats());
        /* Nothing more is received. The page ends 3 ms after its abort. */
        while (ft_wire_count_id(0x051) == wire && ft_now() - t0 < 100000) { ft_run(100); }
        CHECK(ft_wire_count_id(0x051) == wire + 1 && ft_now() - t0 <= 3000 + 1000 + 200 + 200,
              "round %d: the answer went out %lld us after its command: %s", round,
              (long long)(ft_now() - t0), stats());
    }
    CHECK(twai_fake_tx_spoilt() == 0, "%u frames were spoilt on the wire",
          (unsigned)twai_fake_tx_spoilt());
    CHECK(json_need("\"skipped\":") == 0, "an answer was skipped: %s", stats());
    twai_fake_set_early_free(-1);
    teardown();
    case_end();
}

/* A controller for the scheduler alone: what the buffer reads, step by step. */
static struct
{
    gs_buf_t state;
    bool     busy;          /* the driver counts a frame */
    int      submits, aborts, reads;
    bool     refuse;
} et_dev;

static bool et_submit(void *ctx, const gi_frame_t *f)
{
    et_dev.submits++;
    if (et_dev.refuse) { return false; }
    et_dev.busy = true;
    et_dev.state = GS_BUF_AWAITING;
    return true;
}
static gs_buf_t et_abort(void *ctx)
{
    const gs_buf_t was = et_dev.state;
    if (was == GS_BUF_AWAITING) { et_dev.aborts++; }
    return was;
}
static gs_buf_t et_state(void *ctx) { et_dev.reads++; return et_dev.state; }
static bool     et_out(void *ctx)   { return et_dev.busy; }
static uint32_t et_rx(void *ctx)    { return 0; }
static int64_t  et_now(void *ctx)   { static int64_t t; return t += 100; }
static void     et_spin(void *ctx, uint32_t us) { }
static const gs_hal_t ET_HAL = {
    .submit = et_submit, .abort_if_awaiting = et_abort, .buf_state = et_state,
    .outstanding = et_out, .rx_waiting = et_rx, .now_us = et_now, .spin_us = et_spin,
};

static bool et_queue(gs_t *s, gs_class_t cls, int64_t now)
{
    gi_frame_t f = { .id = cls == GS_CLASS_INHIBIT ? 0x051 : 0x7F1, .dlc = 6,
                     .kind = cls == GS_CLASS_INHIBIT ? GI_TX_INHIBIT : GI_TX_DIAG };
    if (cls == GS_CLASS_INHIBIT) { (void)gs_command_received(s, now); }
    return gs_queue_frame(s, cls, &f, now);
}

/* CASE 118 -- THE SCHEDULER'S HALF: step 4, when an answer waits, and the longest
 * abort without one from an earlier arm. */
static void case_nothing_loaded_while_transmitting(void)
{
    static gs_t s;
    case_begin("case 118: the scheduler loads nothing while the buffer reads "
               "TRANSMITTING (Q201)");

    /* A fresh arm, nothing held, the buffer transmitting: just after an install,
     * or behind a frame of the last arm. A page and an answer both wait. */
    memset(&et_dev, 0, sizeof et_dev);
    et_dev.state = GS_BUF_TRANSMITTING;
    gs_init(&s, &ET_HAL);
    CHECK(!gs_answer_waits(&s), "an empty queue waits");
    CHECK(et_queue(&s, GS_CLASS_TELEMETRY, 0), "not queued");
    gs_tick(&s, 10);
    CHECK(et_dev.submits == 0 && !gs_answer_waits(&s), "a page was loaded, or it wakes the worker");
    CHECK(et_queue(&s, GS_CLASS_INHIBIT, 20), "not queued");
    gs_tick(&s, 20);
    CHECK(et_dev.submits == 0 && gs_answer_waits(&s), "the answer was loaded, or does not wait");
    et_dev.state = GS_BUF_EMPTY;
    gs_tick(&s, 900);
    CHECK(et_dev.submits == 1 && !gs_answer_waits(&s), "the answer did not go at EMPTY");
    CHECK(gs_stats(&s)->cls[GS_CLASS_INHIBIT].max_queue_us == 880, "its wait reads %u",
          (unsigned)gs_stats(&s)->cls[GS_CLASS_INHIBIT].max_queue_us);

    /* A refused hand-over still counts, and the answer still waits. */
    memset(&et_dev, 0, sizeof et_dev);
    et_dev.refuse = true;
    gs_init(&s, &ET_HAL);
    (void)et_queue(&s, GS_CLASS_INHIBIT, 0);
    gs_tick(&s, 0);
    CHECK(gs_stats(&s)->cls[GS_CLASS_INHIBIT].refused == 1, "a refusal was not counted");

    /* A withdrawn answer held past the bound, with the next one queued: no short
     * wait, because each pass reads the buffer for 1 ms. Before the bound, yes. */
    memset(&et_dev, 0, sizeof et_dev);
    gs_init(&s, &ET_HAL);
    (void)et_queue(&s, GS_CLASS_INHIBIT, 0);
    gs_tick(&s, 0);
    et_dev.state = GS_BUF_TRANSMITTING;             /* and it never ends */
    (void)et_queue(&s, GS_CLASS_INHIBIT, 10000);    /* its deadline: withdrawn */
    gs_tick(&s, 10010);
    CHECK(gs_answer_waits(&s), "before the bound the next answer does not wait");
    gs_tick(&s, 12000);
    CHECK(s.held && s.aborting && s.abort_past_bound && !gs_answer_waits(&s),
          "past the bound the worker still looks at every tick");

    /* An abort begun in an earlier arm is not in abort_max_us; the next one is. */
    gs_rearm(&s, &ET_HAL, GS_CLASS_INHIBIT);
    et_dev.state = GS_BUF_EMPTY;
    et_dev.busy = false;
    gs_tick(&s, 100000000);
    CHECK(!s.held && gs_stats(&s)->abort_max_us == 0, "a carried abort reads %u us",
          (unsigned)gs_stats(&s)->abort_max_us);
    (void)et_queue(&s, GS_CLASS_TELEMETRY, 100000100);
    gs_tick(&s, 100000100);
    (void)et_queue(&s, GS_CLASS_INHIBIT, 100000200);
    gs_tick(&s, 100000200);                         /* aborts the page */
    et_dev.state = GS_BUF_EMPTY;
    et_dev.busy = false;
    gs_tick(&s, 100000500);
    CHECK(gs_stats(&s)->abort_max_us == 300, "this arm's own abort reads %u us",
          (unsigned)gs_stats(&s)->abort_max_us);
    case_end();
}

/* ------------------------- trip 6, any 10 wherever they fall, 2026-12-13 -- */

/* n rounds of gate_round()'s frames, 30 ms each (cases 93 and 94). */
static void t6_rounds(const gate_round_t *r, int n, uint8_t *ctr)
{
    for (int i = 0; i < n; i++)
    {
        (void)gate_round(r, ctr);
    }
}

/*
 * CASE 93 -- A QUALIFYING BURST OUTLIVES A WIDER NEWEST 200 (spec 7 trip 6:
 * "any 200 error frames within 10 s of each other, wherever they fall in
 * time", and "Only a recent burst trips"; the tester's g57 norm-wide on
 * a4e4d3d4; 200 since 2026-12-13, Q95, was 10). Armed in INHIBIT, not live
 * (the contactors open). Error frames: e1 at t0, e2-e199 at t0 + 0.51 s,
 * e200 at t0 + 9.51 s, so e1-e200 qualify and the burst's newest frame is
 * e200. Then e201 at t0 + 10.8 s: the newest 200, e2-e201, span 10.29 s, but
 * e1-e200 still qualify and e200 is 1.3 s old. The page's err_burst must stay
 * true, and when the contactors close the gate must latch trip 6 with no
 * inhibit frame sent. Until 2026-12-13 the verdict tested only the newest
 * err_min_trip, so the page read false and the device went live. The control
 * at the end: once e200 is over 10 s old, err_burst is false.
 */
static void case_trip6_burst_outlives_a_wider_newest_ten(void)
{
    case_begin("case 93: a qualifying burst still holds after one more error "
               "frame widens the newest 200 past 10 s (spec 7 trip 6)");
    ft_set_bus_errors(0);
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = false, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    t6_rounds(&r, 4, &ctr);
    ft_set_bus_errors(1);               /* e1 at t0 */
    t6_rounds(&r, 17, &ctr);
    ft_set_bus_errors(199);             /* e2-e199 at t0 + 0.51 s */
    t6_rounds(&r, 300, &ctr);
    ft_set_bus_errors(200);             /* e200 at t0 + 9.51 s */
    t6_rounds(&r, 43, &ctr);
    CHECK(json_has("\"err_burst\":true"),
          "PRECONDITION: e1-e200 span 9.51 s and e200 is 1.3 s old, and "
          "err_burst reads false: %s", stats());

    ft_set_bus_errors(201);             /* e201 at t0 + 10.8 s */
    t6_rounds(&r, 2, &ctr);
    CHECK(json_u32("\"err_n\":") == 2,
          "PRECONDITION: only e200 and e201 should be within 10 s of now, so "
          "the newest 200 do not qualify; err_n reads %u: %s",
          json_u32("\"err_n\":"), stats());
    CHECK(json_has("\"err_burst\":true"),
          "one more error frame hid a qualifying burst: e1-e200 span 9.51 s "
          "and e200 is 1.3 s old, so spec 7 trips, and err_burst reads false: "
          "%s", stats());

    r.closed = true;
    t6_rounds(&r, 100, &ctr);           /* the gate opens; e200 under 5 s old */
    CHECK(json_has("\"abort_reason\":\"error-frame rate exceeded\""),
          "the gate passed with a qualifying burst under 10 s old and did not "
          "latch trip 6: %s", stats());
    CHECK(ft_wire_count_id(0x051) == 0,
          "%d inhibit frame(s) went out; spec 7 latches trip 6 at the gate, "
          "so none may: %s", ft_wire_count_id(0x051), stats());

    t6_rounds(&r, 200, &ctr);           /* to t0 + 19.9 s: e200 10.4 s old */
    CHECK(json_has("\"err_burst\":false"),
          "the burst still reads as recent with its newest frame over 10 s "
          "old: %s", stats());

    teardown();
    case_end();
    ft_set_bus_errors(0);
}

/*
 * CASE 94 -- A QUALIFYING BURST OUTLIVES THE RING (spec 7 trip 6, as case
 * 93). Armed in INHIBIT, not live. r1-r198 at t0, r199 and r200 at
 * t0 + 5.01 s, so r1-r200 qualify and r200 is the burst's newest frame. Then
 * e1 at t0 + 10.53 s. The ring holds 200 times, so r1 has left it, and its
 * one run of 200, r2-e1, spans 10.53 s. r200 is 5.5 s old, so the burst
 * still trips. A verdict that scans every run in the ring misses it, as the
 * newest-200 test does.
 */
static void case_trip6_burst_outlives_the_ring(void)
{
    case_begin("case 94: a qualifying burst still holds after its oldest "
               "frame has left the error ring (spec 7 trip 6)");
    ft_set_bus_errors(0);
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = false, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    t6_rounds(&r, 4, &ctr);
    ft_set_bus_errors(198);             /* r1-r198 at t0 */
    t6_rounds(&r, 167, &ctr);
    ft_set_bus_errors(200);             /* r199, r200 at t0 + 5.01 s */
    t6_rounds(&r, 184, &ctr);
    ft_set_bus_errors(201);             /* e1 at t0 + 10.53 s */
    t6_rounds(&r, 2, &ctr);
    CHECK(json_u32("\"err_n\":") == 3,
          "PRECONDITION: r199, r200 and e1 should be within 10 s of now; "
          "err_n reads %u: %s", json_u32("\"err_n\":"), stats());
    CHECK(json_has("\"err_burst\":true"),
          "a qualifying burst whose oldest frame left the ring was lost: "
          "r1-r200 span 5.01 s and r200 is 5.5 s old, and err_burst reads "
          "false: %s", stats());

    r.closed = true;
    t6_rounds(&r, 100, &ctr);           /* the gate opens; r200 under 9 s old */
    CHECK(json_has("\"abort_reason\":\"error-frame rate exceeded\""),
          "the gate passed with a qualifying burst under 10 s old and did not "
          "latch trip 6: %s", stats());
    CHECK(ft_wire_count_id(0x051) == 0,
          "%d inhibit frame(s) went out; spec 7 latches trip 6 at the gate, "
          "so none may: %s", ft_wire_count_id(0x051), stats());

    t6_rounds(&r, 60, &ctr);            /* to t0 + 15.4 s: r200 10.4 s old */
    CHECK(json_has("\"err_burst\":false"),
          "the burst still reads as recent with its newest frame over 10 s "
          "old: %s", stats());

    teardown();
    case_end();
    ft_set_bus_errors(0);
}

/*
 * CASE 95 -- A KEY-ON CLEARS THE BURST (spec 7 trip 6, "Only a key-on (7.1)
 * clears the error history"). Armed in INHIBIT, not live: 200 error frames at
 * t0, a qualifying burst. Then 0.3 s of key off, and key on with the
 * contactors closed. The device must go live, with no trip 6, while the
 * burst is still under 10 s old: the key-on cleared it with the ring.
 */
static void case_trip6_burst_cleared_at_key_on(void)
{
    case_begin("case 95: a key-on clears a qualifying burst with the error "
               "history (spec 7 trip 6, 7.1)");
    ft_set_bus_errors(0);
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = false, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    t6_rounds(&r, 4, &ctr);
    ft_set_bus_errors(200);             /* e1-e200 at t0 */
    t6_rounds(&r, 4, &ctr);
    CHECK(json_has("\"err_burst\":true"),
          "PRECONDITION: 200 error frames at one instant read as no burst: %s",
          stats());

    r.key = false;
    t6_rounds(&r, 10, &ctr);            /* 0.3 s of key off */
    r.key = true;
    r.closed = true;
    t6_rounds(&r, 100, &ctr);           /* key on; to about t0 + 4 s */
    CHECK(json_has("\"err_burst\":false"),
          "the burst survived the key-on: %s", stats());
    CHECK(!json_has("\"abort_reason\":\"error-frame rate exceeded\""),
          "trip 6 latched after a key-on on a burst from before it; spec 7 "
          "says only a key-on clears the history, so it must: %s", stats());
    CHECK(is_live(),
          "the device did not go live after the key-on: %s", stats());

    teardown();
    case_end();
    ft_set_bus_errors(0);
}

/* ------------------- the failed-start count, 0x5A0 B5, 2026-12-15 (Q96) -- */

/*
 * The index of the first frame with this ID on the wire at or after index
 * `from`, or -1 (cases 96 to 98: a diag page sent after a latch).
 */
static int wire_since(int from, uint32_t id)
{
    for (int i = from; i < ft_wire_count(); i++)
    {
        if (ft_wire(i)->id == id)
        {
            return i;
        }
    }
    return -1;
}

/* gate_round() until live; false if not live within 3 s (cases 96 to 99). */
static bool fc_live(const gate_round_t *r, uint8_t *ctr)
{
    for (int i = 0; i < 100 && !is_live(); i++)
    {
        (void)gate_round(r, ctr);
    }
    return is_live();
}

/*
 * CASE 96 -- THE FAILED-START COUNT RELEASES AT 90 AND LATCHES (spec 6.6,
 * user, 2026-12-15, Q96; the 12.4 row "failed-start count"). Live in INHIBIT:
 * 0x5A0 B5 at 89 for 0.6 s keeps the inhibit live and answering. 90 releases
 * at that one reading: disabled, disable_reason fail_count, not live, no more
 * 0x051 from the device, and 0x7F1 B4 reads 3. B5 back at 50 leaves it
 * latched. A key cycle with B5 at 50 clears it and the device goes live
 * again; then 95 latches it again at once. A second key cycle with B5 still
 * at 95, as on the truck with no sleep, latches it at the first reading.
 */
static void case_fail_count_releases_at_90(void)
{
    case_begin("case 96: 0x5A0 B5 at 90 releases at one reading and latches "
               "fail_count; a key-on clears it (spec 6.6, Q96)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(fc_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    CHECK(json_has("\"failcount_fresh\":true,\"fail_count\":0,"),
          "the page does not report a fresh 0x5A0 reading 0: %s", stats());

    g_fail_count = 89;
    const uint32_t tx0 = json_need("\"tx_ok\":");
    bool dropped = false;
    for (int i = 0; i < 20; i++)
    {
        (void)gate_round(&r, &ctr);
        dropped = dropped || !is_live();
    }
    CHECK(!dropped && json_has("\"disabled\":false"),
          "B5 at 89 released; spec 6.6 releases at 90 or more: %s", stats());
    CHECK(json_need("\"tx_ok\":") >= tx0 + 15,
          "the device answered %u of 20 commands with B5 at 89: %s",
          json_need("\"tx_ok\":") - tx0, stats());

    g_fail_count = 90;
    (void)gate_round(&r, &ctr);
    CHECK(json_has("\"disabled\":true")
          && json_has("\"disable_reason\":\"fail_count\"") && !is_live(),
          "one reading of 90 did not release as fail_count: %s", stats());
    const int w051 = ft_wire_count_id(0x051);
    const int from = ft_wire_count();

    g_fail_count = 50;
    for (int i = 0; i < 50; i++)                /* 1.5 s: a full diag rotation */
    {
        (void)gate_round(&r, &ctr);
    }
    CHECK(json_has("\"disable_reason\":\"fail_count\"") && !is_live()
          && json_has("\"fail_count\":50,"),
          "the release did not hold with B5 back at 50: %s", stats());
    CHECK(ft_wire_count_id(0x051) == w051,
          "%d inhibit frame(s) went out after the release",
          ft_wire_count_id(0x051) - w051);
    const int p = wire_since(from, 0x7F1);
    CHECK(p >= 0 && ft_wire(p)->data[4] == 3,
          "0x7F1 B4 after the release is %d, want 3 fail_count (diag schema 12)",
          p >= 0 ? ft_wire(p)->data[4] : -1);

    /* A key cycle with B5 at 50: cleared, and live again. */
    r.key = false;
    t6_rounds(&r, 10, &ctr);
    r.key = true;
    CHECK(fc_live(&r, &ctr) && json_has("\"disabled\":false"),
          "a key-on did not clear the fail_count latch: %s", stats());
    g_fail_count = 95;
    (void)gate_round(&r, &ctr);
    CHECK(json_has("\"disable_reason\":\"fail_count\"") && !is_live(),
          "after the key-on, a reading of 95 did not release again: %s", stats());

    /* A key cycle with B5 still 95: the first reading after it releases. */
    r.key = false;
    t6_rounds(&r, 10, &ctr);
    r.key = true;
    const int w051b = ft_wire_count_id(0x051);
    (void)gate_round(&r, &ctr);
    CHECK(json_has("\"disable_reason\":\"fail_count\""),
          "the first reading of 95 after a key-on did not latch: %s", stats());
    t6_rounds(&r, 60, &ctr);
    CHECK(!is_live() && ft_wire_count_id(0x051) == w051b,
          "with B5 at 95 after a key-on the device went live or answered "
          "(%d frames): %s", ft_wire_count_id(0x051) - w051b, stats());

    teardown();
    case_end();
}

/*
 * CASE 97 -- GATE CONDITION 11: NO FRESH 0x5A0, NO GOING LIVE (spec 7
 * condition 11 and the check order, user, 2026-12-15, Q96). Armed with every
 * signal but 0x5A0 for 3 s: not live, arm_block "no fresh 0x5A0", 0x7F8 B2
 * 18, and the page reads failcount_fresh false and fail_count -1. With the
 * contactors also open it still reads condition 11, which comes before
 * condition 2. With 0x639 also missing it reads condition 4, which comes
 * first. With 0x5A0 back and the contactors closed, it goes live.
 */
static void case_gate_needs_a_fresh_5a0(void)
{
    case_begin("case 97: gate condition 11 holds the inhibit until 0x5A0 is "
               "fresh, in the spec's check order (spec 7, Q96)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    g_fc_quiet = true;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int from = ft_wire_count();
    t6_rounds(&r, 100, &ctr);
    CHECK(!is_live() && json_has("\"arm_block\":\"no fresh 0x5A0\""),
          "with no 0x5A0 the gate did not hold on condition 11: %s", stats());
    CHECK(json_has("\"failcount_fresh\":false,\"fail_count\":-1,"),
          "the page does not show 0x5A0 as never seen: %s", stats());
    int p = -1;
    for (int i = from; (i = wire_since(i, 0x7F8)) >= 0; i++)
    {
        p = i;
    }
    CHECK(p >= 0 && ft_wire(p)->data[2] == 18,
          "0x7F8 B2 is %d, want 18 no_fresh_failcount (diag schema 12)",
          p >= 0 ? ft_wire(p)->data[2] : -1);

    r.closed = false;
    t6_rounds(&r, 10, &ctr);
    CHECK(json_has("\"arm_block\":\"no fresh 0x5A0\""),
          "with the contactors open as well, arm_block left condition 11, "
          "which the check order puts before condition 2: %s", stats());

    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };      /* 50.00 % */
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    uint8_t cmd[6];
    for (int i = 0; i < 25; i++)                /* 0.75 s with no 0x639 */
    {
        memcpy(cmd, VCM, sizeof(cmd));
        cmd[5] = (uint8_t)(ctr++ & 0x0F);
        feed(0x051, cmd, 6, 6000);
        feed(0x592, KEY, 8, 6000);
        feed(0x440, CONT, 8, 6000);
        feed(0x411, SOC, 8, 6000);
        feed(0x617, FLT, 8, 6000);
    }
    CHECK(json_has("\"arm_block\":\"no fresh 0x639\""),
          "with 0x639 missing too, arm_block did not name condition 4, which "
          "the check order puts before condition 11: %s", stats());

    g_fc_quiet = false;
    r.closed = true;
    CHECK(fc_live(&r, &ctr), "with 0x5A0 back the device did not go live: %s",
          stats());

    teardown();
    case_end();
}

/*
 * CASE 98 -- TRIP 5 FOR 0x5A0, ON ITS 1.0 s WINDOW, UNDER THE EVIDENCE RULE
 * (spec 7 trip 5, Q96; 0x5A0's window, Q98). Live, then 0x5A0 stops while
 * every other signal goes on: still live 0.8 s later (the window is 1.0 s,
 * not 0.5), and latched "0x5A0 went stale" by 1.0 s and two rounds, with
 * 0x7F8 B0 16. Then, after a re-arm, 0x5A0 stops, 0x051 stops 0.7 s later
 * and the other signals go on: no 0x051 arrives after 0x5A0's window ends, so
 * the evidence rule withholds trip 5, and the latch is trip 2, bus lost.
 */
static void case_trip5_stale_5a0(void)
{
    case_begin("case 98: 0x5A0 going stale while live trips 5 on its 1.0 s "
               "window, under the evidence rule (spec 7, Q96, Q98)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(fc_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    g_fc_quiet = true;
    const int64_t t0 = ft_now();
    t6_rounds(&r, 26, &ctr);                    /* 0.78 s */
    CHECK(is_live() && json_has("\"abort_latched\":false"),
          "0.78 s after 0x5A0 stopped the inhibit ended; its window is "
          "1.0 s (Q98): %s", stats());
    for (int i = 0; i < 20 && is_live(); i++)
    {
        (void)gate_round(&r, &ctr);
    }
    const int64_t took = ft_now() - t0;
    CHECK(json_has("\"abort_reason\":\"0x5A0 went stale while live"),
          "0x5A0 stopping on a live bus did not trip 5 as stale_failcount: %s",
          stats());
    CHECK(took <= 1000000 + 2 * 30000,
          "trip 5 took %lld us from 0x5A0's last frame", (long long)took);
    const int from = ft_wire_count();
    t6_rounds(&r, 50, &ctr);
    const int p = wire_since(from, 0x7F8);
    CHECK(p >= 0 && ft_wire(p)->data[0] == 16,
          "0x7F8 B0 is %d, want 16 stale_failcount (diag schema 12)",
          p >= 0 ? ft_wire(p)->data[0] : -1);

    /* The evidence rule. A re-arm clears the trip latch. */
    g_fc_quiet = false;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(fc_live(&r, &ctr), "PRECONDITION: not live again within 3 s: %s",
          stats());
    g_fc_quiet = true;
    t6_rounds(&r, 23, &ctr);                    /* 0x051 for 0.69 s more */
    static const uint8_t KEY[8]  = { 0x10 };
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };      /* 50.00 % */
    static const uint8_t FLT[8]  = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    for (int i = 0; i < 40 && is_live(); i++)  /* the rest, with no 0x051 */
    {
        feed(0x592, KEY, 8, 6000);
        feed(0x440, CONT, 8, 6000);
        feed(0x411, SOC, 8, 6000);
        feed(0x617, FLT, 8, 6000);
        feed(0x639, SHF, 8, 6000);
    }
    CHECK(json_has("\"abort_reason\":\"bus lost"),
          "with no 0x051 after 0x5A0's window ended, the latch is not trip 2; "
          "the evidence rule withholds trip 5: %s", stats());

    teardown();
    case_end();
}

/*
 * CASE 99 -- A 0.45 s WHOLE-BUS DROPOUT RIDES THROUGH AT 0x5A0'S WORST PHASE
 * (spec 7 "Freshness", Q98; the 12.4 dropout row). Live, with 0x5A0's last
 * frame 0.1 s before the dropout, as at 10 Hz: 0.45 s with no frame, then
 * the traffic returns. The inhibit stays live, with no latch. With a 0.5 s
 * window 0x5A0 would be 0.55 s old at the first 0x051 back, and trip 5 would
 * end the drive. Then the same with 0.75 s of silence latches trip 2, bus
 * lost, and not a stale 0x5A0.
 */
static void case_dropout_rides_through_5a0(void)
{
    case_begin("case 99: a 0.45 s whole-bus dropout with 0x5A0 0.1 s old rides "
               "through; 0.75 s latches bus lost (spec 7, Q98)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(fc_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    g_fc_quiet = true;
    t6_rounds(&r, 3, &ctr);                     /* 0x5A0's last frame 0.09 s ago */
    g_fc_quiet = false;
    for (int i = 0; i < 45; i++)                /* 0.45 s of silence */
    {
        ft_run(10000);
    }
    t6_rounds(&r, 30, &ctr);
    CHECK(is_live() && json_has("\"abort_latched\":false"),
          "a 0.45 s dropout ended the inhibit: %s", stats());

    g_fc_quiet = true;
    t6_rounds(&r, 3, &ctr);
    g_fc_quiet = false;
    /*
     * 0.75 s, not 0.6: the worker notices the loss at a 200 ms receive
     * timeout, so a pass must fall in the silence after 0x051's 0.5 s ends.
     * At 0.6 s it did not, and the first frames back then found 0x411 stale
     * as well (trip 5, on the evidence of the 0x051 that came back first).
     */
    for (int i = 0; i < 75; i++)                /* 0.75 s of silence */
    {
        ft_run(10000);
    }
    t6_rounds(&r, 2, &ctr);
    CHECK(json_has("\"abort_reason\":\"bus lost"),
          "a 0.75 s dropout did not latch trip 2, bus lost: %s", stats());

    teardown();
    case_end();
}

/* ------------------------------------- the hold, 2026-12-16 (Q99 to Q104) -- */

/* The index of the last frame with this ID on the wire from `from`, or -1. */
static int wire_last(int from, uint32_t id)
{
    int p = -1;
    for (int i = from; (i = wire_since(i, id)) >= 0; i++)
    {
        p = i;
    }
    return p;
}

/*
 * gate_round()'s frames with 0x639 at lever position `pos` and no GENE pair
 * (cases 102 to 104): 4 is M mode, 2 Neutral. 30 ms a round.
 */
static void hold_round(const gate_round_t *r, uint8_t pos, uint8_t *ctr)
{
    static const uint8_t FLT[8] = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
    const uint8_t key[8]  = { (uint8_t)(r->key ? 0x10 : 0x00) };
    const uint8_t cont[8] = { (uint8_t)(r->closed ? (11 << 2) : 0) };
    const uint8_t soc[8]  = { (uint8_t)(r->soc >> 6), (uint8_t)((r->soc & 0x3F) << 2) };
    const uint8_t shf[8]  = { 0, 0, 0, 0, 0, 0, (uint8_t)(pos << 4) };

    feed(0x051, cmd, 6, 5000);
    feed(0x592, key, 8, 5000);
    feed(0x440, cont, 8, 5000);
    feed(0x411, soc, 8, 5000);
    feed(0x617, FLT, 8, 5000);
    feed(0x639, shf, 8, 5000); feed_fc();
}

/*
 * The hold on, through the worker, then live in INHIBIT with B5 at 95 for
 * 0.3 s (cases 102 to 104). False if a step failed; the case says which.
 */
static bool hold_live_at_95(gate_round_t *r, uint8_t *ctr)
{
    if (gen_inhibit_set_hold(true) != ESP_OK || !json_has("\"hold\":1,"))
    {
        return false;
    }
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    if (!fc_live(r, ctr))
    {
        return false;
    }
    g_fail_count = 95;
    t6_rounds(r, 10, ctr);
    return is_live() && json_has("\"disabled\":false");
}

/*
 * CASE 101 -- THE HOLD SKIPS THE 6.6 RELEASE (spec 6.7, user, 2026-12-16,
 * Q99 to Q104; the 12.4 row "hold"). Boot reads hold 0. A request the worker
 * cannot take within 1 s comes back ESP_ERR_TIMEOUT and is not applied (spec
 * 3). With the worker free, on=1 reads hold 1. Live in INHIBIT, 1.5 s of B5
 * at 95: no release, still live, the device answers, the page reads
 * fail_count 95, and 0x7F8 B1 bit4 reads 1. on=0: hold 0, and the next
 * reading of 95 latches fail_count; 0x7F8 B1 bit4 then reads 0.
 */
static void case_hold_skips_fail_count(void)
{
    case_begin("case 101: with the hold on, B5 at 90 or more does not release; "
               "off, the next reading latches (spec 6.7)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(json_has("\"hold\":0,"), "the hold is not off at boot: %s", stats());
    ft_hold_worker(true);
    const esp_err_t e = gen_inhibit_set_hold(true);
    ft_hold_worker(false);
    CHECK(e == ESP_ERR_TIMEOUT, "a hold request the worker could not take came "
          "back %d, not ESP_ERR_TIMEOUT", (int)e);
    t6_rounds(&r, 5, &ctr);
    CHECK(json_has("\"hold\":0,"), "the withdrawn request was applied: %s",
          stats());
    CHECK(gen_inhibit_set_hold(true) == ESP_OK && json_has("\"hold\":1,"),
          "with the worker free, on=1 was not applied: %s", stats());

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(fc_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    g_fail_count = 95;
    const uint32_t tx0 = json_need("\"tx_ok\":");
    const int from = ft_wire_count();
    bool dropped = false;
    for (int i = 0; i < 50; i++)                /* 1.5 s: a full diag rotation */
    {
        (void)gate_round(&r, &ctr);
        dropped = dropped || !is_live();
    }
    CHECK(!dropped && json_has("\"disabled\":false")
          && json_has("\"fail_count\":95,"),
          "with the hold on, B5 at 95 released or the inhibit dropped: %s",
          stats());
    CHECK(json_need("\"tx_ok\":") >= tx0 + 40,
          "the device answered %u of 50 commands with the hold on: %s",
          json_need("\"tx_ok\":") - tx0, stats());
    int p = wire_last(from, 0x7F8);
    CHECK(p >= 0 && (ft_wire(p)->data[1] & 0x10) != 0,
          "0x7F8 B1 is 0x%02x with the hold on; want bit4 hold set (diag "
          "schema 13)", p >= 0 ? ft_wire(p)->data[1] : 0);

    CHECK(gen_inhibit_set_hold(false) == ESP_OK && json_has("\"hold\":0,"),
          "on=0 was not applied: %s", stats());
    (void)gate_round(&r, &ctr);
    CHECK(json_has("\"disabled\":true")
          && json_has("\"disable_reason\":\"fail_count\"") && !is_live(),
          "with the hold off, the next reading of 95 did not latch fail_count: %s",
          stats());
    const int from2 = ft_wire_count();
    t6_rounds(&r, 50, &ctr);
    p = wire_last(from2, 0x7F8);
    CHECK(p >= 0 && (ft_wire(p)->data[1] & 0x10) == 0,
          "0x7F8 B1 is 0x%02x with the hold off; want bit4 clear",
          p >= 0 ? ft_wire(p)->data[1] : 0xFF);

    teardown();
    case_end();
}

/*
 * CASE 102 -- WITH THE HOLD ON, M MODE STILL RELEASES (spec 6.7, "Every other
 * release still applies"). Held, live in INHIBIT at B5 95: one 0x639 at lever
 * position 4 latches m_mode, and the device's 0x051 stops.
 */
static void case_hold_keeps_m_mode(void)
{
    case_begin("case 102: with the hold on, M mode still releases (spec 6.7, "
               "6.1)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(hold_live_at_95(&r, &ctr),
          "PRECONDITION: not held and live at B5 95: %s", stats());
    hold_round(&r, 4, &ctr);
    CHECK(json_has("\"disable_reason\":\"m_mode\"") && !is_live(),
          "with the hold on, M mode did not latch m_mode: %s", stats());
    hold_round(&r, 4, &ctr);
    hold_round(&r, 4, &ctr);
    const int w051 = ft_wire_count_id(0x051);
    for (int i = 0; i < 10; i++)
    {
        hold_round(&r, 4, &ctr);
    }
    CHECK(ft_wire_count_id(0x051) == w051,
          "%d inhibit frame(s) went out after the m_mode release",
          ft_wire_count_id(0x051) - w051);
    teardown();
    case_end();
}

/*
 * CASE 103 -- WITH THE HOLD ON, LOW SoC STILL RELEASES (spec 6.7, 6.2). Held,
 * live in INHIBIT at B5 95: 0x411 at 20.99 % latches low_soc within its five
 * counting readings and two rounds.
 */
static void case_hold_keeps_low_soc(void)
{
    case_begin("case 103: with the hold on, low SoC still releases (spec 6.7, "
               "6.2)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(hold_live_at_95(&r, &ctr),
          "PRECONDITION: not held and live at B5 95: %s", stats());
    r.soc = 2099;
    for (int i = 0; i < 7 && !json_has("\"disabled\":true"); i++)
    {
        (void)gate_round(&r, &ctr);
    }
    CHECK(json_has("\"disable_reason\":\"low_soc\"") && !is_live(),
          "with the hold on, 7 readings of 20.99 %% did not latch low_soc: %s",
          stats());
    teardown();
    case_end();
}

/*
 * CASE 104 -- WITH THE HOLD ON, THE TRIPS STILL APPLY (spec 6.7, "So do 6.3,
 * the arm gate, every trip and 7.1"). Held, live in INHIBIT at B5 95: 0x5A0
 * stops while the rest goes on, and trip 5 latches "0x5A0 went stale" by its
 * 1.0 s window and two rounds. The latch leaves the hold on.
 */
static void case_hold_keeps_trip5(void)
{
    case_begin("case 104: with the hold on, trip 5 for 0x5A0 still ends the "
               "inhibit (spec 6.7, 7)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(hold_live_at_95(&r, &ctr),
          "PRECONDITION: not held and live at B5 95: %s", stats());
    g_fc_quiet = true;
    for (int i = 0; i < 36 && is_live(); i++)   /* 1.0 s + 2 rounds */
    {
        (void)gate_round(&r, &ctr);
    }
    CHECK(json_has("\"abort_latched\":true")
          && strstr(stats(), "0x5A0 went stale") != NULL && !is_live(),
          "with the hold on, 0x5A0 going stale did not trip 5: %s", stats());
    CHECK(json_has("\"hold\":1,"), "the trip turned the hold off: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 105 -- EVERY KEY-ON TURNS THE HOLD OFF; ON DOES NOT CLEAR A LATCH
 * (spec 6.7, 7.1; Q101). Held, live in INHIBIT at B5 95. A key cycle with B5
 * still 95: the key-off keeps the hold (no latch through it), and the key-on
 * turns it off, so the first reading after it latches fail_count. Then on=1
 * with fail_count latched: hold 1, the latch stays, and the device stays
 * silent for 0.6 s.
 */
static void case_hold_off_at_key_on(void)
{
    case_begin("case 105: a key-on turns the hold off; turning it on leaves a "
               "fail_count latch (spec 6.7, Q101)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(hold_live_at_95(&r, &ctr),
          "PRECONDITION: not held and live at B5 95: %s", stats());
    r.key = false;
    t6_rounds(&r, 10, &ctr);
    CHECK(json_has("\"hold\":1,") && json_has("\"disabled\":false"),
          "the key-off turned the hold off or latched: %s", stats());
    r.key = true;
    (void)gate_round(&r, &ctr);
    CHECK(json_has("\"hold\":0,"), "the key-on did not turn the hold off: %s",
          stats());
    CHECK(json_has("\"disable_reason\":\"fail_count\"") && !is_live(),
          "after the key-on, the first reading of 95 did not latch: %s",
          stats());

    CHECK(gen_inhibit_set_hold(true) == ESP_OK && json_has("\"hold\":1,"),
          "on=1 was not applied: %s", stats());
    const int w051 = ft_wire_count_id(0x051);
    t6_rounds(&r, 20, &ctr);
    CHECK(json_has("\"disable_reason\":\"fail_count\"") && !is_live()
          && ft_wire_count_id(0x051) == w051,
          "turning the hold on cleared the fail_count latch, or the device "
          "answered (%d frames): %s", ft_wire_count_id(0x051) - w051, stats());
    teardown();
    case_end();
}

/*
 * CASE 106 -- GATE CONDITION 11: THE LATEST B5 BELOW 90 UNLESS HELD (spec 7
 * condition 11, user, 2026-12-16, Q104). Armed in INHIBIT, B5 90 latches
 * fail_count. A key cycle, and from the key-off on 0x5A0 comes with DLC 5,
 * which keeps it fresh and carries no B5, so the key-on clears the latch and
 * the latest B5 stays 90. For 1.5 s: not live, arm_block "failed-start count
 * 90 or more", 0x7F8 B2 19. With the contactors also open it still names
 * condition 11, which comes before condition 2. on=1: the device goes live
 * with the latest B5 at 90.
 */
static void case_gate_refuses_fail_count_high(void)
{
    case_begin("case 106: gate condition 11 refuses on a latest B5 of 90 or "
               "more unless the hold is on (spec 7, 6.7, Q104)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    g_fail_count = 90;
    t6_rounds(&r, 5, &ctr);
    CHECK(json_has("\"disable_reason\":\"fail_count\""),
          "PRECONDITION: B5 at 90 did not latch fail_count: %s", stats());

    g_fc_dlc = 5;
    r.key = false;
    t6_rounds(&r, 10, &ctr);
    r.key = true;
    const int from = ft_wire_count();
    bool live = false;
    for (int i = 0; i < 50; i++)                /* 1.5 s: a full diag rotation */
    {
        (void)gate_round(&r, &ctr);
        live = live || is_live();
    }
    CHECK(json_has("\"disabled\":false") && json_has("\"failcount_fresh\":true"),
          "PRECONDITION: the key-on did not clear the latch, or 0x5A0 is not "
          "fresh: %s", stats());
    CHECK(!live && json_has("\"arm_block\":\"failed-start count 90 or more\""),
          "with the latest B5 at 90 and no hold the gate did not refuse on "
          "condition 11: %s", stats());
    const int p = wire_last(from, 0x7F8);
    CHECK(p >= 0 && ft_wire(p)->data[2] == 19,
          "0x7F8 B2 is %d, want 19 fail_count_high (diag schema 13)",
          p >= 0 ? ft_wire(p)->data[2] : -1);

    r.closed = false;
    t6_rounds(&r, 10, &ctr);
    CHECK(json_has("\"arm_block\":\"failed-start count 90 or more\""),
          "with the contactors open as well, arm_block left condition 11, "
          "which the check order puts before condition 2: %s", stats());

    r.closed = true;
    CHECK(gen_inhibit_set_hold(true) == ESP_OK, "on=1 was refused");
    CHECK(fc_live(&r, &ctr) && json_has("\"fail_count\":90,"),
          "with the hold on and the latest B5 at 90, the device did not go "
          "live: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 107 -- GATE CONDITION 11 WITH NO B5 SEEN SINCE BOOT (spec 7 condition
 * 11; reviewer, 2026-12-16, on the Q103/Q104 batch: with no latest B5 the
 * condition is not met). From boot every 0x5A0 has DLC 5: fresh, no B5. Armed
 * in INHIBIT for 1.5 s: not live, arm_block "no fresh 0x5A0", 0x7F8 B2 18.
 * on=1 does not waive it: 0.6 s more, still not live, still 18. One 0x5A0
 * with DLC 8 and B5 0: the device goes live. Then OFF, 0x5A0 stops, and
 * 1.2 s later INHIBIT again: with a B5 seen but 0x5A0 stale, not live, 18
 * (the freshness half alone; case 97 covers 0x5A0 never seen).
 */
static void case_gate_refuses_no_b5_seen(void)
{
    case_begin("case 107: gate condition 11 refuses while no 0x5A0 has carried "
               "B5 since boot, held or not (spec 7)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    g_fc_dlc = 5;
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int from = ft_wire_count();
    bool live = false;
    for (int i = 0; i < 50; i++)                /* 1.5 s: a full diag rotation */
    {
        (void)gate_round(&r, &ctr);
        live = live || is_live();
    }
    CHECK(json_has("\"failcount_fresh\":true") && json_has("\"disabled\":false"),
          "PRECONDITION: 0x5A0 is not fresh, or a release latched: %s", stats());
    CHECK(!live && json_has("\"arm_block\":\"no fresh 0x5A0\""),
          "with no B5 seen since boot the gate did not refuse on condition "
          "11 with no_fresh_failcount: %s", stats());
    const int p = wire_last(from, 0x7F8);
    CHECK(p >= 0 && ft_wire(p)->data[2] == 18,
          "0x7F8 B2 is %d, want 18 no_fresh_failcount",
          p >= 0 ? ft_wire(p)->data[2] : -1);

    CHECK(gen_inhibit_set_hold(true) == ESP_OK && json_has("\"hold\":1,"),
          "on=1 was not applied: %s", stats());
    live = false;
    for (int i = 0; i < 20; i++)
    {
        (void)gate_round(&r, &ctr);
        live = live || is_live();
    }
    CHECK(!live && json_has("\"arm_block\":\"no fresh 0x5A0\""),
          "the hold waived the refusal with no B5 seen: %s", stats());

    g_fc_dlc = 8;
    CHECK(fc_live(&r, &ctr) && json_has("\"fail_count\":0,"),
          "after a 0x5A0 carrying B5 0 the device did not go live: %s",
          stats());

    /*
     * The freshness half on its own: a B5 has been seen, then 0x5A0 stops
     * while the device is OFF. Armed again 1.2 s later: not live, 18.
     */
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    g_fc_quiet = true;
    t6_rounds(&r, 40, &ctr);
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    live = false;
    for (int i = 0; i < 20; i++)
    {
        (void)gate_round(&r, &ctr);
        live = live || is_live();
    }
    CHECK(!live && json_has("\"arm_block\":\"no fresh 0x5A0\"")
          && json_has("\"failcount_fresh\":false,\"fail_count\":0,"),
          "with a B5 seen and 0x5A0 then stale, the gate did not refuse on "
          "condition 11's freshness: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 108 -- THE FIRST TRIP'S REASON STAYS UNTIL ITS LATCH IS CLEARED (spec 7
 * and the 12.4 row; user, 2026-12-28, Q148). This drives the core directly,
 * because the worker does not make this order: a trip gives up the pending
 * answer as a stand-down on its own pass (5.2 items 5 and 6), so the core is
 * never told that the answer then failed.
 *
 * Live, with an answer handed over and no verdict yet, 0x617 B7 reads 0xCA and
 * trip 1 latches. Then the answer is reported as failed, or as refused. Each
 * time the reason stays the VCM fault, on the state and in 0x7F8 B0; tx_fail
 * goes up by 1; and the later trip raises its own ABORT event. After a key-on,
 * and after a re-arm, a failed answer alone gives its own reason.
 */
typedef struct
{
    gi_state_t st;
    int64_t    now;
    uint8_t    ctr;
    bool       key;
    uint8_t    flt_b7;
    gi_frame_t answer;          /* the latest inhibit frame emitted */
    bool       have_answer;
    int        diag_b0;         /* the latest 0x7F8's B0, or -1 */
    gi_abort_t watch;           /* count ABORT events with this reason */
    int        watched;
} core_run_t;

static void core_events(core_run_t *c, const gi_events_t *ev)
{
    for (int i = 0; i < ev->n; i++)
    {
        if (ev->e[i].kind == GI_EV_ABORT && ev->e[i].a == (int32_t)c->watch)
        {
            c->watched++;
        }
    }
}

static void core_emits(core_run_t *c, const gi_emit_t *em)
{
    for (int i = 0; i < em->n; i++)
    {
        if (em->f[i].kind == GI_TX_INHIBIT)
        {
            c->answer = em->f[i];
            c->have_answer = true;
        }
        else if (em->f[i].id == GI_DIAG_ID_STATUS2)
        {
            c->diag_b0 = em->f[i].data[0];
        }
    }
}

/* One frame, 5 ms after the last, and the tick that follows it. */
static void core_frame(core_run_t *c, uint32_t id, const uint8_t *d, uint8_t dlc)
{
    const gi_bus_t bus = { .can_enabled = true, .bus_ours = true };
    gi_emit_t em = { 0 };
    gi_events_t ev = { 0 };
    c->now += 5000;
    gi_on_frame(&c->st, id, dlc, d, c->now, &em, &ev);
    core_emits(c, &em);
    memset(&em, 0, sizeof(em));
    gi_tick(&c->st, c->now + 100, &bus, &em, &ev);
    core_emits(c, &em);
    core_events(c, &ev);
}

/* The queue attempt for the latest answer, and the controller's verdict. */
static void core_queued(core_run_t *c, bool queued)
{
    gi_events_t ev = { 0 };
    gi_on_tx_result(&c->st, &c->answer, queued, false, c->now + 200, &ev);
    core_events(c, &ev);
}

static void core_done(core_run_t *c, bool ok)
{
    gi_events_t ev = { 0 };
    gi_on_tx_done(&c->st, ok, c->now + 400, &ev);
    core_events(c, &ev);
}

/* A 0x051; true if the core answered it. The caller reports the answer. */
static bool core_command(core_run_t *c)
{
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(c->ctr++ & 0x0F);
    c->have_answer = false;
    core_frame(c, GI_VCM_ID, cmd, 6);
    return c->have_answer;
}

/* One round of the gate's frames, each answer completing on time. */
static void core_round(core_run_t *c)
{
    static const uint8_t CONT[8] = { 11 << 2 };
    static const uint8_t SOC[8]  = { 0x4E, 0x20 };      /* 50.00 % */
    static const uint8_t SHF[8]  = { 0, 0, 0, 0, 0, 0, 2 << 4 };
    static const uint8_t FC[8]   = { 0 };
    const uint8_t key[8] = { (uint8_t)(c->key ? 0x10 : 0x00) };
    const uint8_t flt[8] = { 0, 0, 0, 0, 0, 0, 0, c->flt_b7 };

    if (core_command(c))
    {
        core_queued(c, true);
        core_done(c, true);
    }
    core_frame(c, GI_KEY_ID, key, 8);
    core_frame(c, GI_CONTACTOR_ID, CONT, 8);
    core_frame(c, GI_SOC_ID, SOC, 8);
    core_frame(c, GI_FAULT_ID, flt, 8);
    core_frame(c, GI_MMODE_ID, SHF, 8);
    core_frame(c, GI_FAILCOUNT_ID, FC, 8);
}

static bool core_live(core_run_t *c)
{
    for (int i = 0; i < 100 && !c->st.inh.inhibit_live; i++)
    {
        core_round(c);
    }
    return c->st.inh.inhibit_live
        && c->st.inh.abort_reason == GI_ABORT_NONE;
}

static void core_key_cycle(core_run_t *c)
{
    c->key = false;
    core_round(c);
    c->key = true;
    core_round(c);
}

/*
 * From live: an answer handed over, trip 1, then the answer's failure --
 * refused by the driver, or accepted and then reported as failed.
 */
static void core_fail_after_trip1(core_run_t *c, bool refused)
{
    static const uint8_t CA[8] = { 0, 0, 0, 0, 0, 0, 0, GI_FAULT_ACTIVE };
    const char *which = refused ? "refused" : "failed";
    c->watch = refused ? GI_ABORT_TX_NOT_QUEUED : GI_ABORT_TX_FAILED;

    CHECK(core_command(c), "%s PRECONDITION: a live core did not answer", which);
    if (!refused)
    {
        core_queued(c, true);
    }
    const uint32_t fail_before = c->st.ic.tx_fail;
    core_frame(c, GI_FAULT_ID, CA, 8);
    CHECK(c->st.inh.abort_latched
          && c->st.inh.abort_reason == GI_ABORT_VCM_FAULT,
          "%s PRECONDITION: 0xCA did not latch trip 1: \"%s\"", which,
          gi_abort_name(c->st.inh.abort_reason));

    c->watched = 0;
    if (refused)
    {
        core_queued(c, false);
    }
    else
    {
        core_done(c, false);
    }
    CHECK(c->st.ic.tx_fail == fail_before + 1,
          "%s: tx_fail went from %u to %u, not up by 1", which,
          (unsigned)fail_before, (unsigned)c->st.ic.tx_fail);
    CHECK(c->watched == 1, "%s: the later trip raised %d ABORT events, not 1",
          which, c->watched);
    CHECK(c->st.inh.abort_latched && !c->st.inh.inhibit_live
          && c->st.inh.abort_reason == GI_ABORT_VCM_FAULT,
          "%s: the later trip replaced the first one's reason with \"%s\"",
          which, gi_abort_name(c->st.inh.abort_reason));

    c->diag_b0 = -1;
    for (int i = 0; i < 50; i++)                /* a full diag rotation */
    {
        core_round(c);
    }
    CHECK(c->diag_b0 == GI_ABORT_VCM_FAULT,
          "%s: 0x7F8 B0 is %d, want %d vcm_fault", which, c->diag_b0,
          (int)GI_ABORT_VCM_FAULT);
}

/* From live, with no trip before it: a failed answer names itself. */
static void core_fail_names_itself(core_run_t *c, const char *after)
{
    CHECK(core_live(c), "PRECONDITION: not live after %s", after);
    CHECK(core_command(c), "PRECONDITION: no answer after %s", after);
    core_queued(c, true);
    core_done(c, false);
    CHECK(c->st.inh.abort_latched
          && c->st.inh.abort_reason == GI_ABORT_TX_FAILED,
          "after %s, a failed answer gave \"%s\", not its own reason", after,
          gi_abort_name(c->st.inh.abort_reason));
}

static void case_first_trip_reason_stays(void)
{
    case_begin("case 108: a transmit reported as failed or refused after a trip "
               "leaves that trip's reason (spec 7, Q148)");
    static core_run_t c;
    memset(&c, 0, sizeof(c));
    c.now = 1000000;
    c.key = true;
    c.flt_b7 = 0xC8;
    c.diag_b0 = -1;
    gi_init(&c.st, NULL);
    gi_events_t ev = { 0 };
    gi_set_mode(&c.st, GI_INHIBIT, 500, c.now, &ev);

    CHECK(core_live(&c), "PRECONDITION: the core did not go live");
    core_fail_after_trip1(&c, false);
    core_key_cycle(&c);
    core_fail_names_itself(&c, "a key-on");

    gi_set_mode(&c.st, GI_INHIBIT, 500, c.now, &ev);
    CHECK(core_live(&c), "PRECONDITION: not live after the re-arm");
    core_fail_after_trip1(&c, true);
    gi_set_mode(&c.st, GI_INHIBIT, 500, c.now, &ev);
    core_fail_names_itself(&c, "a re-arm");
    case_end();
}

/*
 * CASES 109 TO 114 -- THE WORKER'S COPY FOR THE PAGE, AND TWO CORES (spec 3, 7
 * trip 6, 11; user, 2026-12-29, Q165).
 */
static char g_page109[GI_STATUS_PAGE_CAP];

/* One page by the device's path. The step hook is off for it: it reads pages
 * itself, and one task reads them at a time (spec 11). Returns the virtual
 * time it took. */
static int64_t page_by_worker(void)
{
    ft_set_step_hook(NULL);
    ft_page_by_worker(true);
    const int64_t t0 = ft_now();
    const int n = gen_inhibit_get_stats_json(g_page109, sizeof(g_page109));
    const int64_t took = ft_now() - t0;
    ft_page_by_worker(false);
    ft_set_step_hook(invariant_hook);
    CHECK(n > 2 && g_page109[0] == '{' && strcmp(g_page109 + n - 2, "}\n") == 0,
          "the page is not one object: %s", g_page109);
    return took;
}

static bool page_has(const char *needle)
{
    return strstr(g_page109, needle) != NULL;
}

static long long page_uptime_ms(void)
{
    const char *up = strstr(g_page109, "\"uptime_ms\":");
    return up ? strtoll(up + 12, NULL, 10) : -1;
}

static void case_page_is_copied_by_the_worker(void)
{
    case_begin("case 109: the page asks the worker for its copy, wakes it, and "
               "shows the worker's own instant (spec 11, Q165)");
    uint8_t ctr = 0x10;
    setup();

    /* Not armed: the worker sleeps, and the page wakes it. */
    const int wakes = ft_wakes_sent();
    int64_t took = page_by_worker();
    CHECK(page_has("{\"worker_answered\":true,\"mode\":0,"),
          "the page of an idle device: %s", g_page109);
    CHECK(ft_wakes_sent() == wakes + 1 && ft_wakes_misdirected() == 0,
          "the page sent %d wakes, not one to the worker",
          ft_wakes_sent() - wakes);
    CHECK(took <= 51000, "an idle worker's page took %lld us; its sleep is 50 ms",
          (long long)took);

    /* Live, on a bus that has gone quiet: one receive timeout at most. */
    go_live();
    keep_alive(100000, &ctr);
    CHECK(is_live(), "PRECONDITION: not live: %s", stats());
    took = page_by_worker();
    CHECK(page_has("\"worker_answered\":true") && page_has("\"mode\":3")
          && page_has("\"worker\":\"armed\"") && page_has("\"bus_on\":true")
          && page_has("\"drv\":{\"state\":\"running\""),
          "the live device's page: %s", g_page109);
    CHECK(took <= 210000, "a live worker's page took %lld us; its receive is "
          "200 ms at most", (long long)took);
    /* The copy's own clock: at or before the time the page returned. */
    const long long ms = page_uptime_ms();
    CHECK(ms >= 0 && ms <= ft_now() / 1000 && ms >= (ft_now() - took) / 1000,
          "uptime_ms %lld is not between the request (%lld) and now (%lld)", ms,
          (long long)((ft_now() - took) / 1000), (long long)(ft_now() / 1000));
    teardown();
    case_end();
}

static void case_page_without_an_answer(void)
{
    case_begin("case 110: a worker that does not answer: the page says so within "
               "1.5 s, leaves the copy's values out and shows its own uptime; the "
               "next page is fresh (spec 11, Q165, Q177)");
    uint8_t ctr = 0x20;
    setup();
    go_live();
    keep_alive(100000, &ctr);
    CHECK(is_live(), "PRECONDITION: not live: %s", stats());

    /* Twice: uptime_ms is the time each page is built, after its wait, so it
     * rises while the worker does not answer (Q177). */
    ft_hold_worker(true);
    for (int i = 0; i < 2; i++)
    {
        const int64_t took = page_by_worker();
        CHECK(page_has("{\"worker_answered\":false,"), "page %d: %s", i, g_page109);
        CHECK(took >= 1000000 && took < 1500000,
              "page %d came after %lld us, not 1 to 1.5 s", i, (long long)took);
        const long long ms = page_uptime_ms();
        const long long waited = (ft_now() - took + 1000000) / 1000;
        CHECK(ms >= waited && ms <= ft_now() / 1000,
              "page %d: uptime_ms %lld is not between the end of the wait (%lld) "
              "and now (%lld)", i, ms, waited, (long long)(ft_now() / 1000));
    }
    ft_hold_worker(false);
    /* Every other key the answered page has must be gone, and it is asked for
     * its keys, so a field added later is covered. */
    static const char *const OWN[] = { "worker_answered", "snapshot_us",
        "snapshot_us_max", "uptime_ms", "reset_reason", "elf_sha256",
        "boot_sha256" };
    char full[GI_STATUS_PAGE_CAP];
    snprintf(full, sizeof(full), "%s", stats());
    int keys = 0, own = 0;
    for (const char *p = full; (p = strstr(p, "\":")) != NULL; p += 2)
    {
        const char *q = p;
        while (q > full && q[-1] != '"') { q--; }
        char key[48];
        snprintf(key, sizeof(key), "%.*s", (int)(p - q), q);
        char pat[64];
        snprintf(pat, sizeof(pat), "\"%s\":", key);
        bool is_own = false;
        for (size_t i = 0; i < sizeof(OWN) / sizeof(OWN[0]); i++)
        {
            is_own = is_own || strcmp(key, OWN[i]) == 0;
        }
        keys++;
        own += is_own;
        CHECK(page_has(pat) == is_own, "the page without a copy %s %s: %s",
              is_own ? "has no" : "still has", key, g_page109);
    }
    CHECK(own == 7 && keys > 60, "PRECONDITION: %d keys, %d of them the page's own",
          keys, own);

    /* The request was withdrawn: what the next page shows is of its own time. */
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK,
          "the worker did not take a mode change after the hold");
    const int64_t took2 = page_by_worker();
    CHECK(page_has("\"worker_answered\":true") && page_has("\"mode\":4"),
          "the next page (%lld us): %s", (long long)took2, g_page109);
    teardown();
    case_end();
}

static void case_stock_receive_stands_down(void)
{
    case_begin("case 111: the stock receive takes no frame while the inhibitor owns "
               "the bus, even past its own check (spec 3)");
    static const uint8_t D[8] = { 1, 2, 3 };
    twai_message_t m;
    setup();
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK,
          "PRECONDITION: the arm was refused");
    ft_run(1000);
    /* The stock task's position after an arm: inside can_receive(), its
     * owns_bus() check behind it, a frame in the queue and the worker busy. */
    ft_deliver(0x123, D, 8);
    const int waiting = ft_rx_pending();
    CHECK(waiting == 1, "PRECONDITION: %d frames waiting, not 1", waiting);
    esp_err_t r = can_port_receive(0, &m, 0);
    CHECK(r == ESP_ERR_INVALID_STATE && ft_rx_pending() == waiting,
          "the stock receive came back %s, with %d frames left of %d",
          esp_err_to_name(r), ft_rx_pending(), waiting);
    ft_run(1000);
    CHECK(ft_rx_pending() == 0, "the worker did not take the frame");
    teardown();

    /* Not ours: the stock receive works as before. */
    setup();
    other_enable();
    CHECK(can_is_enabled() && !gen_inhibit_owns_bus(),
          "PRECONDITION: the bus is not up in another caller's hands");
    ft_deliver(0x123, D, 8);
    r = can_port_receive(0, &m, 0);
    CHECK(r == ESP_OK && m.identifier == 0x123,
          "with the bus not ours the stock receive came back %s",
          esp_err_to_name(r));
    can_disable();
    teardown();
    case_end();
}

static int g_unowned_steps;     /* case 112: steps with our driver up, not owned */
static int g_up_steps;
static void owned_hook(void)
{
    if (can_is_enabled())
    {
        g_up_steps++;
        if (!gen_inhibit_owns_bus()) { g_unowned_steps++; }
    }
}

static void case_owned_until_the_driver_is_down(void)
{
    case_begin("case 112: the bus is owned until the driver we installed is down "
               "again (spec 3, 8.1 rows 6 and 7)");
    setup();
    CHECK(!gen_inhibit_owns_bus(), "PRECONDITION: owned at boot");
    g_unowned_steps = g_up_steps = 0;
    ft_set_step_hook(owned_hook);
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK,
          "PRECONDITION: the arm was refused");
    ft_run(5000);
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_OFF, 0) == ESP_OK,
          "PRECONDITION: the disarm was refused");
    ft_run(100000);
    ft_set_step_hook(invariant_hook);
    CHECK(g_up_steps > 1, "PRECONDITION: the hook saw the driver up %d times",
          g_up_steps);
    CHECK(g_unowned_steps == 0,
          "at %d of %d steps the driver was up and the bus not owned",
          g_unowned_steps, g_up_steps);
    CHECK(!can_is_enabled() && !gen_inhibit_owns_bus(),
          "after the disarm the driver is %s and the bus %s",
          can_is_enabled() ? "up" : "down",
          gen_inhibit_owns_bus() ? "still owned" : "free");
    teardown();
    case_end();
}

static int g_wakes, g_unowned_wakes;    /* case 115 */
static void stock_wake_hook(void)
{
    g_wakes++;
    if (!gen_inhibit_owns_bus()) { g_unowned_wakes++; }
}

/* One mode change that must bring the driver up; `what` names it. */
static void owned_at_the_wake(gen_inhibit_mode_t mode, const char *what)
{
    const int installs = ft_install_count();
    g_wakes = g_unowned_wakes = 0;
    CHECK(gen_inhibit_set_mode(mode, 500) == ESP_OK,
          "PRECONDITION: %s was refused", what);
    CHECK(ft_install_count() == installs + 1 && g_wakes > 0,
          "PRECONDITION: %s made %d installs and %d wakes of the stock tasks",
          what, ft_install_count() - installs, g_wakes);
    CHECK(g_unowned_wakes == 0,
          "%s: %d of %d times the stock tasks were let through, the bus was not "
          "owned", what, g_unowned_wakes, g_wakes);
}

static void case_owned_when_the_stock_tasks_wake(void)
{
    case_begin("case 115: at an arm the bus is owned before the stock tasks are let "
               "through (spec 3, 5.1 item 2, 8.1 rows 1, 2 and 5)");
    setup();
    ft_set_timer_hook(stock_wake_hook);
    CHECK(!gen_inhibit_owns_bus(), "PRECONDITION: owned at boot");
    owned_at_the_wake(GEN_INHIBIT_PASSIVE, "the first arm");
    owned_at_the_wake(GEN_INHIBIT_OBSERVE, "a re-arm that reinstalls");
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_OFF, 0) == ESP_OK,
          "PRECONDITION: the disarm was refused");
    ft_run(100000);
    CHECK(!can_is_enabled() && !gen_inhibit_owns_bus(),
          "PRECONDITION: after the disarm the bus is still up or owned");
    owned_at_the_wake(GEN_INHIBIT_PASSIVE, "an arm after a disarm");
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_OFF, 0) == ESP_OK,
          "PRECONDITION: the second disarm was refused");
    ft_run(100000);

    /* A bring-up that fails leaves nothing of ours: no ownership, and no
     * driver for the worker to take down. */
    for (int start = 0; start < 2; start++)
    {
        ml_clear();
        if (start) { ft_fail_start_next(); } else { ft_fail_install_next(); }
        CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) != ESP_OK,
              "PRECONDITION: the arm did not fail");
        CHECK(!gen_inhibit_owns_bus(), "after a failed %s the bus is still owned",
              start ? "start" : "install");
        ft_run(100000);
        CHECK(ml_count("bus released") == 0,
              "after a failed %s the worker released a bus that never came up",
              start ? "start" : "install");
    }
    teardown();
    case_end();
}

static void case_worker_is_on_the_can_core(void)
{
    case_begin("case 113: the worker is pinned to the board's CAN core, and on two "
               "cores no other task installs the driver (spec 3; B12, T22)");
    setup();
    CHECK(ft_worker_core() == BOARD_CORE_CAN,
          "the worker is pinned to %d, not %d", ft_worker_core(), BOARD_CORE_CAN);
#if SHIM_TWO_CORES
    CHECK(BOARD_CORE_CAN == 1, "PRECONDITION: the two-core build has one core");
    const int installs = ft_install_count();
    const esp_err_t r = can_port_stock_enable();
    CHECK(r == TWAI_PORT_ERR_WRONG_CORE && !can_is_enabled()
          && ft_install_count() == installs,
          "an install from another task came back %s, with %d installs",
          esp_err_to_name(r), ft_install_count() - installs);
#endif
    CHECK(gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500) == ESP_OK
          && can_is_enabled(),
          "the worker's own install was refused");
    teardown();
    case_end();
}

static void case_error_interrupt_takes_the_lock(void)
{
    case_begin("case 114: the error interrupt takes trip 6's lock, as the worker "
               "does (spec 7 trip 6)");
    setup();
    const int before = ft_isr_locks();
    gen_inhibit_err_irq(true, false, ft_now());
    gen_inhibit_err_irq(false, true, ft_now());
    CHECK(before >= 0 && ft_isr_locks() == before + 2,
          "two interrupts entered %d critical sections (-1: one left open)",
          ft_isr_locks() < 0 ? -1 : ft_isr_locks() - before);
    teardown();
    case_end();
}

#if GI_FORCE_INHIBIT
/*
 * What force_round() sends that gate_round() fixes (cases 91 and 92): 0x617's
 * B7, 0xC8 no fault or 0xCA GI_FAULT_ACTIVE; and, with r->gene, 0x054 at this
 * many rpm. A case that changes either puts it back before it ends.
 */
static uint8_t  g_force_flt_b7 = 0xC8;
static uint16_t g_force_rpm    = 0;

/*
 * ONE ROUND OF THE GATE'S FRAMES with 0x639 at lever position `pos` (cases 85
 * to 92): gate_round()'s frames, each as it sends them, with this 0x639 in
 * place of its Neutral one, and 0x617 and the GENE pair as set above. 30 ms a
 * round, 35 with the GENE pair.
 */
static void force_round(const gate_round_t *r, uint8_t pos, uint8_t *ctr)
{
    const uint8_t FLT[8] = { 0, 0, 0, 0, 0, 0, 0, g_force_flt_b7 };
    static const uint8_t FB[8] = { 0 };
    const uint16_t raw = (uint16_t)(32767u + g_force_rpm);   /* GI_RPM_ZERO = 0 rpm */
    const uint8_t rpm[8] = { (uint8_t)(raw & 0xFF), (uint8_t)(raw >> 8) };
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)((*ctr)++ & 0x0F);
    const uint8_t key[8]  = { (uint8_t)(r->key ? 0x10 : 0x00) };
    const uint8_t cont[8] = { (uint8_t)(r->closed ? (11 << 2) : 0) };
    const uint8_t soc[8]  = { (uint8_t)(r->soc >> 6), (uint8_t)((r->soc & 0x3F) << 2) };
    const uint8_t shf[8]  = { 0, 0, 0, 0, 0, 0, (uint8_t)(pos << 4) };

    feed(0x051, cmd, 6, 5000);
    feed(0x592, key, 8, 5000);
    feed(0x440, cont, 8, 5000);
    feed(0x411, soc, 8, 5000);
    feed(0x617, FLT, 8, 5000);
    feed(0x639, shf, 8, 5000); feed_fc();
    if (r->gene)
    {
        feed(0x471, FB, 8, 2500);
        feed(0x054, rpm, 8, 2500);
    }
}

/* Rounds in Neutral until live; false if not live within 3 s. */
static bool force_live(gate_round_t *r, uint8_t *ctr)
{
    for (int i = 0; i < 100 && !is_live(); i++)
    {
        force_round(r, 2, ctr);
    }
    return is_live();
}

/*
 * CASE 85 -- FORCE-INHIBIT HOLDS THE INHIBIT IN M MODE (spec 6.5, Q87 to Q91).
 * Boot reads it off. Turned on in mode 0, by the worker through the slot, it
 * survives the arm. Live in INHIBIT, 1 s of shift_lever_pos 4: no m_mode
 * latch, still live, and the device answers the VCM throughout (tx_ok rises).
 * Turned off with M still selected: the next 0x639 latches m_mode, as without
 * the feature.
 */
static void case_force_holds_in_m_mode(void)
{
    case_begin("case 85: with force-inhibit on, M mode does not release and the "
               "inhibit stays live; off, it releases (spec 6.5)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(json_has("\"force_inhibit\":0,"), "boot does not read force-inhibit "
          "off, or the page has no force_inhibit: %s", stats());
    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    CHECK(json_has("\"force_inhibit\":1,"), "on, the page does not read 1: %s",
          stats());
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(json_has("\"force_inhibit\":1,"), "the arm turned it off: %s", stats());
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());

    const uint32_t tx0 = json_need("\"tx_ok\":");
    bool dropped = false;
    for (int i = 0; i < 33; i++)            /* 1 s of M mode */
    {
        force_round(&r, 4, &ctr);
        dropped = dropped || !is_live();
    }
    const uint32_t tx1 = json_need("\"tx_ok\":");
    CHECK(json_has("\"disabled\":false") && json_has("\"disable_reason\":\"\""),
          "M mode latched a release with force-inhibit on: %s", stats());
    CHECK(!dropped && is_live(), "the inhibit stopped being live in M mode: %s",
          stats());
    CHECK(tx1 >= tx0 + 25, "the device answered %u of 33 commands in M mode, so "
          "the inhibit did not continue: %s", tx1 - tx0, stats());

    CHECK(gen_inhibit_set_force(false) == ESP_OK, "turning it off was refused");
    CHECK(json_has("\"force_inhibit\":0,"), "off, the page does not read 0: %s",
          stats());
    force_round(&r, 4, &ctr);
    CHECK(json_has("\"disabled\":true") && json_has("\"disable_reason\":\"m_mode\"")
          && !is_live(),
          "with force-inhibit off, M mode did not release: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 86 -- A LOW SoC STILL RELEASES (spec 6.5, "the 6.2 low-SoC release ...
 * still apply"; user, 2026-12-13: "21% soc is never ignored"). Force-inhibit
 * on, live, in M mode, 0x411 at 20.99 %: the release latches at the fifth
 * reading, as low_soc.
 */
static void case_force_keeps_low_soc(void)
{
    case_begin("case 86: with force-inhibit on, a low SoC still latches its "
               "release (spec 6.5, 6.2)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    r.soc = 2099;
    for (int i = 0; i < 4; i++)
    {
        force_round(&r, 4, &ctr);
    }
    CHECK(json_has("\"disabled\":false"), "latched before the fifth low reading: %s",
          stats());
    force_round(&r, 4, &ctr);
    CHECK(json_has("\"disabled\":true") && json_has("\"disable_reason\":\"low_soc\"")
          && !is_live(),
          "five readings of 20.99 %% with force-inhibit on did not release as "
          "low_soc: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 87 -- A KEY-ON TURNS IT OFF (spec 6.5, 7.1; Q88). Armed, force-inhibit
 * on, nothing latched; a key-off, then a key-on: the page reads 0, and once
 * live again M mode latches m_mode.
 */
static void case_force_off_at_key_on(void)
{
    case_begin("case 87: a key-on turns force-inhibit off, and M mode then "
               "releases (spec 6.5, 7.1, Q88)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    r.key = false;
    for (int i = 0; i < 10; i++)
    {
        force_round(&r, 2, &ctr);
    }
    CHECK(json_has("\"force_inhibit\":1,") && json_has("\"disabled\":false")
          && json_has("\"abort_latched\":false"),
          "PRECONDITION: the key-off alone turned it off, or something latched: %s",
          stats());
    r.key = true;
    force_round(&r, 2, &ctr);
    CHECK(json_has("\"force_inhibit\":0,"), "the key-on with nothing latched did "
          "not turn force-inhibit off: %s", stats());
    CHECK(force_live(&r, &ctr), "not live again within 3 s of the key-on: %s",
          stats());
    force_round(&r, 4, &ctr);
    CHECK(json_has("\"disable_reason\":\"m_mode\"") && !is_live(),
          "after the key-on, M mode did not release: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 88 -- AN m_mode LATCH ALREADY SET STAYS (spec 6.5). Live, M mode
 * latches m_mode; force-inhibit turned on after it does not lift it, through
 * more M mode and a return to Neutral.
 */
static void case_force_keeps_an_m_mode_latch(void)
{
    case_begin("case 88: an m_mode latch set before force-inhibit is turned on "
               "stays latched (spec 6.5)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    force_round(&r, 4, &ctr);
    CHECK(json_has("\"disable_reason\":\"m_mode\""),
          "PRECONDITION: M mode did not latch with force-inhibit off: %s", stats());
    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    for (int i = 0; i < 10; i++)
    {
        force_round(&r, (uint8_t)(i < 5 ? 4 : 2), &ctr);
    }
    CHECK(json_has("\"force_inhibit\":1,") && json_has("\"disabled\":true")
          && json_has("\"disable_reason\":\"m_mode\"") && !is_live(),
          "turning force-inhibit on lifted the m_mode latch: %s", stats());
    teardown();
    case_end();
}

/*
 * CASE 89 -- PASSIVE'S DRY RUN IGNORES M MODE THE SAME WAY (spec 6.5). Armed
 * in PASSIVE with force-inhibit on, 1 s of M mode: no latch, and would_tx goes
 * on rising. Turned off, the next M frame latches m_mode.
 */
static void case_force_in_passive(void)
{
    case_begin("case 89: in PASSIVE with force-inhibit on, M mode does not "
               "release the dry run (spec 6.5)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    gen_inhibit_set_mode(GEN_INHIBIT_PASSIVE, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: the dry run not live within 3 s: "
          "%s", stats());
    const uint32_t w0 = json_need("\"would_tx\":");
    for (int i = 0; i < 33; i++)
    {
        force_round(&r, 4, &ctr);
    }
    const uint32_t w1 = json_need("\"would_tx\":");
    CHECK(json_has("\"disabled\":false") && is_live() && w1 >= w0 + 25,
          "M mode stopped the dry run with force-inhibit on (would_tx %u -> %u): "
          "%s", w0, w1, stats());
    CHECK(ft_wire_count_id(0x051) == 0, "PASSIVE transmitted 0x051");
    CHECK(gen_inhibit_set_force(false) == ESP_OK, "turning it off was refused");
    force_round(&r, 4, &ctr);
    CHECK(json_has("\"disable_reason\":\"m_mode\""),
          "with force-inhibit off, M mode did not release the dry run: %s",
          stats());
    teardown();
    case_end();
}

/*
 * CASE 90 -- THE WORKER APPLIES IT (spec 6.5, section 3). With the worker held
 * for over 1 s, the request is refused with ESP_ERR_TIMEOUT and never
 * applied, even once the worker runs again; with the worker free it is
 * applied.
 */
static void case_force_through_the_worker(void)
{
    case_begin("case 90: force-inhibit is applied by the worker, within the "
               "slot's 1 s (spec 6.5, 3)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    ft_hold_worker(true);
    const esp_err_t e = gen_inhibit_set_force(true);
    ft_hold_worker(false);
    CHECK(e == ESP_ERR_TIMEOUT, "a request the worker could not take came back "
          "%d, not ESP_ERR_TIMEOUT", (int)e);
    for (int i = 0; i < 10; i++)
    {
        force_round(&r, 2, &ctr);
    }
    CHECK(json_has("\"force_inhibit\":0,"),
          "the withdrawn request was applied: %s", stats());
    CHECK(gen_inhibit_set_force(true) == ESP_OK && json_has("\"force_inhibit\":1,"),
          "with the worker free, it was not applied: %s", stats());
    teardown();
    case_end();
}

/*
 * After a trip in cases 91 and 92: latched, not live, and no 0x051 of the
 * device's reaches the wire after the two rounds that let a frame already in
 * the controller finish.
 */
static void force_trip_stands_down(const char *which, const char *reason,
                                   gate_round_t *r, uint8_t *ctr)
{
    CHECK(json_has("\"abort_latched\":true") && strstr(stats(), reason) != NULL
          && !is_live(),
          "%s: with force-inhibit on in M mode, the trip did not end the live "
          "inhibit and latch \"%s\": %s", which, reason, stats());
    force_round(r, 4, ctr);
    force_round(r, 4, ctr);
    const int w = ft_wire_count_id(0x051);
    for (int i = 0; i < 10; i++)
    {
        force_round(r, 4, ctr);
    }
    CHECK(ft_wire_count_id(0x051) == w,
          "%s: %d more 0x051 reached the wire after the trip", which,
          ft_wire_count_id(0x051) - w);
    CHECK(json_has("\"abort_latched\":true") && json_has("\"force_inhibit\":1,"),
          "%s: the latch did not hold, or force-inhibit went off: %s", which,
          stats());
}

/*
 * CASE 91 -- A MISS STILL STANDS DOWN: TRIP 4 (spec 6.5, "A miss still stands
 * down", user, 2026-12-13). Force-inhibit on, live in INHIBIT with the GENE
 * pair at 0 rpm, 0.5 s of M mode: still live. Then the engine turns, 500 rpm,
 * still in M mode: trip 4 latches within its 0.3 s and two rounds, and the
 * device's 0x051 stops.
 */
static void case_force_trip4_stands_down(void)
{
    case_begin("case 91: with force-inhibit on in M mode, the engine turning "
               "still trips 4 and latches (spec 6.5)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = true };

    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    for (int i = 0; i < 15; i++)
    {
        force_round(&r, 4, &ctr);
    }
    CHECK(is_live() && json_has("\"disabled\":false"),
          "PRECONDITION: not live through 0.5 s of M mode: %s", stats());

    g_force_rpm = 500;
    const int64_t t0 = ft_now();
    for (int i = 0; i < 40 && !json_has("\"abort_latched\":true"); i++)
    {
        force_round(&r, 4, &ctr);
    }
    const int64_t took = ft_now() - t0;
    CHECK(took <= 300000 + 2 * 35000,
          "trip 4 took %lld us from the first 500 rpm reading", (long long)took);
    force_trip_stands_down("trip 4", "engine turning", &r, &ctr);
    g_force_rpm = 0;
    teardown();
    case_end();
}

/*
 * CASE 92 -- A MISS STILL STANDS DOWN: TRIP 1 (spec 6.5, user, 2026-12-13).
 * Force-inhibit on, live, in M mode, 0x617 B7 reads 0xCA: trip 1 latches at
 * once, and the device's 0x051 stops.
 */
static void case_force_trip1_stands_down(void)
{
    case_begin("case 92: with force-inhibit on in M mode, a VCM fault still "
               "trips 1 and latches (spec 6.5)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    for (int i = 0; i < 15; i++)
    {
        force_round(&r, 4, &ctr);
    }
    CHECK(is_live(), "PRECONDITION: not live through 0.5 s of M mode: %s",
          stats());
    g_force_flt_b7 = 0xCA;
    force_round(&r, 4, &ctr);
    force_trip_stands_down("trip 1", "VCM fault active", &r, &ctr);
    g_force_flt_b7 = 0xC8;
    teardown();
    case_end();
}

/*
 * CASE 100 -- FORCE-INHIBIT DOES NOT STOP THE FAILED-START RELEASE (spec 6.6,
 * "Force-inhibit (6.5) does not stop this release"; user, 2026-12-15, Q96).
 * Force-inhibit on, live in INHIBIT, 0.5 s of M mode: still live. Then 0x5A0
 * B5 reads 90: the release latches at once as fail_count, and the device's
 * 0x051 stops.
 */
static void case_force_keeps_fail_count(void)
{
    case_begin("case 100: with force-inhibit on in M mode, 0x5A0 B5 at 90 "
               "still releases as fail_count (spec 6.6)");
    setup();
    uint8_t ctr = 0;
    gate_round_t r = { .key = true, .closed = true, .soc = 5000, .gene = false };

    CHECK(gen_inhibit_set_force(true) == ESP_OK, "turning it on was refused");
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    CHECK(force_live(&r, &ctr), "PRECONDITION: not live within 3 s: %s", stats());
    for (int i = 0; i < 15; i++)
    {
        force_round(&r, 4, &ctr);
    }
    CHECK(is_live() && json_has("\"disabled\":false"),
          "PRECONDITION: not live through 0.5 s of M mode: %s", stats());

    g_fail_count = 90;
    force_round(&r, 4, &ctr);
    CHECK(json_has("\"disabled\":true")
          && json_has("\"disable_reason\":\"fail_count\"") && !is_live(),
          "with force-inhibit on, B5 at 90 did not release as fail_count: %s",
          stats());
    const int w051 = ft_wire_count_id(0x051);
    for (int i = 0; i < 20; i++)
    {
        force_round(&r, 4, &ctr);
    }
    CHECK(ft_wire_count_id(0x051) == w051,
          "%d inhibit frame(s) went out after the release",
          ft_wire_count_id(0x051) - w051);
    teardown();
    case_end();
}
#endif  /* GI_FORCE_INHIBIT */

#if SHIM_FORCEINH_BUILD
/*
 * THE FORCE-INHIBIT BUILD (spec 6.5), compiled with GI_FORCE_INHIBIT=1
 * (Makefile, shim_test_forceinh). It runs only the cases for that feature: the
 * other cases are this suite's for every build, and run in shim_test.
 */
int main(void)
{
    port_once();
    setvbuf(stdout, NULL, _IONBF, 0);
    printf("E1 -- shim tests, force-inhibit build (spec 6.5)\n\n");
    case_force_holds_in_m_mode();
    case_force_keeps_low_soc();
    case_force_off_at_key_on();
    case_force_keeps_an_m_mode_latch();
    case_force_in_passive();
    case_force_through_the_worker();
    case_force_trip4_stands_down();
    case_force_trip1_stands_down();
    case_force_keeps_fail_count();
    printf("\n%s\n", g_fail ? "FAILURES" : "all force-inhibit cases pass");
    return g_fail ? 1 : 0;
}

#elif SHIM_ENGMON_BUILD
/* The engine monitor module's cases, and that build's main(). */
#include "engmon_cases.h"

#elif SHIM_ABORTARB_BUILD
/* The abort-in-arbitration build's page (spec 12.4), and that build's main(). */
#include "abortarb_cases.h"

#elif !SHIM_AUTOARM_BUILD
int main(int argc, char **argv)
{
    /*
     * THE MOCK'S RECEIVE QUEUE IS THE DEVICE'S BY CONSTRUCTION since port step 1b:
     * the fake sizes it from what twai_driver_install() is handed, port 0's setting
     * (spec 3.3). Until then this checked fake_twai's own constant against the
     * firmware's at startup, because its RXMAX was 10 against the firmware's 64
     * until 2026-10-03 with a comment claiming they matched, and only a replayed
     * capture revealed it. What the firmware installs is spec 5.1 item 1, and the
     * cases check it through ft_installed_rx_queue_len().
     */
    port_once();
    for (int i = 1; i < argc; i++)
    {
        if (strcmp(argv[i], "--pin-stimulus") == 0)
        {
            g_pin_write_mode = true;
        }
    }
    setvbuf(stdout, NULL, _IONBF, 0);   /* a hang must still show its trace */
    printf("E1 -- shim tests against a fake TWAI driver\n\n");
    case_diag_completion_not_credited();
    case_late_completion_not_carried();
    case_slow_completion_is_not_late();
    case_inhibit_behind_diag();
    case_foreign_transmit_refused();
    case_self_off_names_itself();
    case_passive_emits_nothing();
    case_late_behind_diag_counted();
    case_diag_defers_to_pending();
    case_quiesce_names_itself();
    case_observe_is_listen_only();
    case_offset_limit();
    case_arm_refused_without_alerts();
    case_respond_probe();
    case_probe_waits_for_its_offset();
    case_diag_wire_matches_json();
    case_arm_forces_accept_all();
    case_rx_queue_depth();
    case_diag_defers_after_keyoff();
    case_status_json_bounds();
    case_skip_window_trips_at_three();
    case_controller_failed_trips();
    case_refusal_trips_and_nothing_follows();
    case_skip_kind_is_reported();
    case_no_abort_while_transmitting();
    case_status_page_fits_the_handler_buffer();
    case_mode_change_keeps_the_held_frame();
    case_status_page_always_balances();
    case_skips_are_since_arming();
    case_respond_figure_matches_its_offset();
    case_respond_figure_includes_the_buffer_wait();
    case_long_arm();
    case_long_arm_replay();
    case_backlog_reaches_the_scheduler();
    case_uptime_rises_and_the_reason_is_named();
    case_unknown_reset_reason_is_a_number();
    case_rearm_does_not_trip_on_a_stale_baseline();
    case_wake_has_a_target_before_the_worker_runs();
    case_no_going_live_behind_a_backlog();
    case_rearm_from_observe_goes_live_clean();
    case_trip6_history_is_reported();
    case_respond_times_its_probe();
    case_would_tx_is_per_arm();
    case_late_probe_is_not_timed();
    case_errors_before_live_still_trip();
    case_page_names_the_binary();
    case_arm_reinstalls_after_bus_off();
    case_arm_fails_when_reinstall_fails();
    case_standdown_held_answer();
    case_standdown_queued_answer();
    case_short_vcm_frame_is_not_a_tx_fail();
    case_off_controller_receives_nothing();
    case_mode_changes_during_a_live_replay();
    case_mode_change_bound_and_race();
    case_quiesce_is_made_by_the_worker();
    case_ota_goes_through_the_worker();
    case_worker_mode_rows();
    case_leaving_armed_withdraws();
    case_disarm_cuts_no_late_start();
    case_build_page_carries_the_build_id();
    case_bringup_failure_refuses();
    case_failed_diag_does_not_trip();
    case_late_after_a_waiting_command();
    case_tt_counted_command_is_late();
    case_tt_command_after_the_count_is_on_time();
    case_tt_empty_queue_is_on_time();
    case_tt_arrival_between_reads_is_counted();
    case_tt_probe_counted_command();
    case_tt_probe_not_among_them();
    case_withdrawn_on_a_gi_tick_latch();
    case_withdrawn_on_a_gi_on_frame_latch();
    case_keyon_resets_once_heard();
    case_low_soc_holds_the_gate();
    case_low_soc_releases_at_five();
    case_bms_wake_guard();
    case_pending_image_holds_the_gate();
    case_radio_start_holds_the_gate();
    case_errev_window_from_first();
    case_errev_first_good_frame();
    case_errev_device_gate();
    case_errev_device_grouping();
    case_ctr_jump_after_stale();
    case_decide_histogram();
    case_page_names_the_bootloader();
    case_no_force_field_without_the_switch();
    case_trip6_burst_outlives_a_wider_newest_ten();
    case_trip6_burst_outlives_the_ring();
    case_trip6_burst_cleared_at_key_on();
    case_fail_count_releases_at_90();
    case_gate_needs_a_fresh_5a0();
    case_trip5_stale_5a0();
    case_dropout_rides_through_5a0();
    case_hold_skips_fail_count();
    case_hold_keeps_m_mode();
    case_hold_keeps_low_soc();
    case_hold_keeps_trip5();
    case_hold_off_at_key_on();
    case_gate_refuses_fail_count_high();
    case_gate_refuses_no_b5_seen();
    case_first_trip_reason_stays();
    case_page_is_copied_by_the_worker();
    case_page_without_an_answer();
    case_stock_receive_stands_down();
    case_owned_until_the_driver_is_down();
    case_worker_is_on_the_can_core();
    case_error_interrupt_takes_the_lock();
    case_owned_when_the_stock_tasks_wake();
    case_no_arb_object_without_the_switch();
    case_answer_after_an_early_free();
    case_nothing_loaded_while_transmitting();

    printf("\n%s\n", g_fail ? "FAILURES" : "all shim cases pass");
    return g_fail ? 1 : 0;
}

#else   /* SHIM_AUTOARM_BUILD */
/*
 * THE AUTO-ARM BUILD (spec 3.2, "The bus settings are fixed, not configured",
 * user 2026-12-08, Q39, which replaced "the boot-time configuration stays" of
 * 2026-10-16; spec 12.4 "the worker state machine"). Compiled with
 * GEN_INHIBIT_AUTOARM_MODE=GEN_INHIBIT_PASSIVE (Makefile, shim_test_autoarm).
 *
 * Before gen_inhibit_init(), the stock setters are given what a stored
 * configuration other than the fixed one would give -- 250K and listen-only,
 * as main.c passed them in until 2026-12-08 -- and the arm gen_inhibit_init()
 * makes must still install at 500K in normal mode. Fails on the old code,
 * which kept the configured values.
 */
int main(void)
{
    printf("  auto-arm build: the boot arm installs at the fixed 500K, normal "
           "mode, whatever was set before\n");
    ft_reset();
    ft_set_step_hook(invariant_hook);
    ml_clear();
    ft_autostart_worker(true);
    port_once();
    can_set_bitrate(CAN_250K);
    can_set_silent(1);
    gen_inhibit_init();
    ft_run(10000);
    CHECK(ft_install_count() == 1,
          "the auto-arm made %d installs, not 1", ft_install_count());
    CHECK(ft_installed_brp() == 8,
          "the auto-arm installed prescaler %u, not 500K's 8 (250K's is 16)",
          (unsigned)ft_installed_brp());
    CHECK(ft_installed_mode() == (int)TWAI_MODE_NORMAL,
          "the auto-arm installed mode %d, not normal (spec 3.2)",
          ft_installed_mode());
    CHECK(json_has("\"mode\":4") && json_has("\"worker\":\"armed\""),
          "the auto-arm did not leave PASSIVE armed: %s", stats());
    ft_stop_worker();
    printf("\n%s\n", g_fail ? "FAILURES" : "all auto-arm cases pass");
    return g_fail ? 1 : 0;
}
#endif  /* SHIM_AUTOARM_BUILD */
