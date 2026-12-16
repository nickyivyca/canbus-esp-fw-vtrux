/*
 * The gate review fix batch's spec 12.4 rows on the mock-HAL shim (gen-inhibit
 * tester, 2026-12-09; the gen-inhibit reviewer's go of 2026-12-09, user Q44).
 * Built by build.sh with NN_TEST=fixbatch_test.c. One case per process
 * (`fixbatch_test <case>`; no argument lists them), as nonode_test.
 *
 * What correct looks like comes from the spec, not the product:
 *
 *   F5  "A disarm waits for the frame on the wire" (added 2026-12-08, user;
 *       8.1 rows 5 and 6), the host half: rows 5 and 6 taken while an answer
 *       is on the wire: the frame completes before the controller stops.
 *       8.1 row 6: "wait up to 1 ms for a frame already on the wire to
 *       complete, then release the bus whether or not it did"; row 5: the
 *       reinstall for another mode's settings first waits the same way.
 *         f5_off        row 6, the answer 600 us on the wire;
 *         f5_off_long   row 6, the answer 3 ms on the wire: the release waits
 *                       1 ms and then goes on (the frame cannot complete);
 *         f5_observe    row 5, INHIBIT -> OBSERVE (a listen-only reinstall),
 *                       the answer 600 us on the wire;
 *         f5_off_diag, f5_off_diag_long
 *                       row 6 with a diag page 600 us and 3 ms on the wire and no
 *                       answer pending. Row 6 waits for "a frame already on the
 *                       wire", any frame, and the withdrawal before the wait (5.2
 *                       item 5) is of answers only, so with an answer on the wire
 *                       that withdrawal's own re-reads (up to 1 ms) already hold
 *                       the stop back: a product without the row 6 wait passed
 *                       the three answer cases (product_mutants.py X1, X2).
 *       Recorded, not judged: the time from the request to the stop (NOTE line);
 *       the row states no bound on the withdrawal and the wait together.
 *       The setter's wait and the worker's tick delays run through sl_fine_setter()
 *       during the request (spec_layer.h): 2 us turns for the test thread, and the
 *       worker's vTaskDelay(n) at n-1 ticks, FreeRTOS's shortest. Without it every stop
 *       came 2.0 ms after the request and a product without the row 6 wait passed.
 *   F3  "The bus settings are fixed" (added 2026-12-08, user, Q39; 3.2, 3.3),
 *       the install half: with the port set to 250 kbit/s and listen-only
 *       before gen_inhibit_init() (what a stored can_datarate and can_mode
 *       other than 500K and normal gave until 2026-12-08), every arm installs
 *       at 500 kbit/s, in normal mode, or listen-only in OBSERVE.
 *         f3_fixed      INHIBIT, OBSERVE, INHIBIT again.
 *       The bit rate is worked from the timing the install was given: the C3's
 *       80 MHz source / (brp x (1 + tseg_1 + tseg_2)).
 *       The worker state machine row's clause changed 2026-12-08 (user, Q39):
 *       "an auto-arm build installs at 500 kbit/s in normal mode, whatever the
 *       stored can_datarate and can_mode say". A second build, with
 *       -DGEN_INHIBIT_AUTOARM_MODE=GEN_INHIBIT_INHIBIT (the autoarm variant's
 *       value), runs one case:
 *         f3_autoarm    the same 250K listen-only port before init; the boot
 *                       arm installs at 500 kbit/s, normal, the page reads the
 *                       build's mode, and the device then goes live.
 *   F4  "The boot's flash writes come before going live" (added 2026-12-08,
 *       user, Q43; 5.1 item 3; 7 condition 10), the host half: clause (a), the
 *       hold and then live with no skip, trip 7 or overrun; clause (b), an image
 *       that fails the health gate (it stays pending verify until the rollback)
 *       never goes live; clause (c), not live before the radio has started (the
 *       calibration store, if any, comes with it). arm_block "boot flash writes
 *       pending" is diag_arm_block 17 (wican_diag_schema.md, schema 11).
 *         f4_pending    pending verify, then marked valid;
 *         f4_never      pending verify throughout;
 *         f4_radio      valid, gen_inhibit_radio_started() withheld, then given.
 *       The health gate is not in the shim: "marked valid" is the image state
 *       esp_ota_get_state_partition() answers (shim_harness.c's stand-in,
 *       ft_set_image_state()), set to VALID mid-case.
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "esp_log.h"
#include "can.h"
#include "spec_layer.h"
#include "twai_fake.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS          1000LL
#define GO_LIVE_US  (2500 * MS)    /* spec 6.2's 1.5 s wake guard, and 1 s more */
#define LIVE_BY_US  (1000 * MS)    /* test tolerance: live after a hold is released */
#define WAIT_US     1000           /* spec 8.1 rows 5, 6: up to 1 ms */
#define SLACK_US    200            /* test tolerance: the worker's turn after the request */
#define SRC_HZ      80000000LL     /* the C3's TWAI clock source */
#define FINE_US     2              /* the test's turn while the release may wait */

static int g_pass, g_bad, g_void;

static void result(const char *cs, const char *req, const char *v, const char *detail)
{
    printf("RESULT %s %s %s %s\n", cs, req, v, detail);
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
    fflush(stdout);
}

static void judge(const char *cs, const char *req, bool ok, const char *detail)
{
    result(cs, req, ok ? "PASS" : "NOT-AS-SPECIFIED", detail);
}

/* ------------------------------------------------------- the status page -- */

static const char *page(void)
{
    static char buf[8192];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    return buf;
}

static bool is_live(const char *p) { return strstr(p, "\"inhibit_live\":true") != NULL; }

static long page_num(const char *p, const char *key)
{
    char k[64];
    snprintf(k, sizeof(k), "\"%s\":", key);
    const char *q = strstr(p, k);
    return q ? strtol(q + strlen(k), NULL, 10) : -1;
}

static void page_str(const char *p, const char *key, char *out, int n)
{
    char k[64];
    snprintf(k, sizeof(k), "\"%s\":\"", key);
    const char *q = strstr(p, k);
    out[0] = 0;
    if (!q) { snprintf(out, (size_t)n, "<no %s>", key); return; }
    q += strlen(k);
    int i = 0;
    while (q[i] && q[i] != '"' && i < n - 1) { out[i] = q[i]; i++; }
    out[i] = 0;
}

/* ----------------------------------------------------------- the traffic -- */
/* The interlock set, as nonode_test.c sends it (run_spec_shim.py checks those
 * payloads against the DBCs). */
static const uint8_t KEY_ON[8] = { 0x10 };
static const uint8_t CONT[8]   = { 11 << 2 };
static const uint8_t SOC[8]    = { 0x4E, 0x20 };
static const uint8_t FLT[8]    = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t SHF[8]    = { 0, 0, 0, 0, 0, 0, 2 << 4 };
static const uint8_t FCN[8]    = { 0, 0, 0, 0x03, 0, 0, 0, 0 };   /* 0x5A0 B5 0 (6.6; Q96) */
static const uint8_t VCM[6]    = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };

static uint8_t g_ctr;

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

static void round_of(int64_t us_each)
{
    uint8_t cmd[6];
    feed(0x592, KEY_ON, 8, us_each);
    feed(0x440, CONT, 8, us_each);
    feed(0x411, SOC, 8, us_each);
    feed(0x617, FLT, 8, us_each);
    feed(0x639, SHF, 8, us_each);
    feed(0x5A0, FCN, 8, us_each);
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    feed(0x051, cmd, 6, us_each);
}

static void traffic(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end) round_of(1500);
}

/* Traffic until the page reads live, at most `us`; the time it first read live, or -1. */
static int64_t traffic_until_live(int64_t us)
{
    const int64_t end = ft_now() + us;
    while (ft_now() < end)
    {
        round_of(1500);
        if (is_live(page())) return ft_now();
    }
    return -1;
}

static void setup(bool radio)
{
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();          /* port 0, as app_main sets it up (spec 3.3) */
    gen_inhibit_init();                   /* the fixed 500 kbit/s, normal mode (spec 3.2) */
    if (radio) gen_inhibit_radio_started();   /* as main.c once wican_start() returns */
    ft_start_worker();
    ft_run(1000);
}

static void teardown(void)
{
    static const uint8_t PAD[8] = { 0 };
    gen_inhibit_set_mode(GEN_INHIBIT_OFF, 500);
    ft_deliver(0x7FF, PAD, 8);
    for (int i = 0; i < 3000 && can_is_enabled(); i++) ft_run(10);
    ft_run(1000);
    ft_stop_worker();
}

/* --------------------------------------------- the controller's stop, F5 -- */
/* The stop of row 6's release and of row 5's reinstall: the device's first
 * twai_stop() or twai_driver_uninstall() after the request (spec_layer.h's log). */
static int64_t g_stop_at = -1;

/* Live, then one VCM command whose answer takes air_us on the wire; returns the
 * index of the answer in the fake's sent log once it is on the wire (handed over
 * and not done), or -1 (VOID). */
static int answer_on_wire(const char *cs, int64_t air_us)
{
    if (traffic_until_live(GO_LIVE_US) < 0)
    {
        result(cs, "setup", "VOID", "never went live on the interlock set");
        return -1;
    }
    traffic(100 * MS);
    ft_set_air_time_id(0x051, air_us);
    const int sent0 = twai_fake_sent_count();
    uint8_t cmd[6];
    memcpy(cmd, VCM, sizeof(cmd));
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
    ft_deliver(0x051, cmd, 6);
    int idx = -1;
    for (int i = 0; i < 400 && idx < 0; i++)
    {
        ft_run(5);
        for (int k = sent0; k < twai_fake_sent_count(); k++)
            if (twai_fake_sent(k)->id == 0x051) { idx = k; break; }
    }
    if (idx < 0)
    {
        result(cs, "setup", "VOID", "the answer to the command was never handed to the driver");
        return -1;
    }
    ft_run(50);                        /* on the wire: the air time runs from the TX buffer */
    if (twai_fake_sent(idx)->t_done >= 0)
    {
        result(cs, "setup", "VOID", "the answer completed before the mode request");
        return -1;
    }
    return idx;
}

/* Live, then a diag page taking air_us on the wire, with no answer pending (the
 * last command's answer completed): 8.1 row 6 waits for "a frame already on the
 * wire", any frame, and the withdrawal before it (5.2 item 5) is of answers only.
 * The page is looked for within 0.4 s, inside 0x051's 0.5 s freshness. */
static int diag_on_wire(const char *cs, int64_t air_us)
{
    static const uint32_t DIAG[] = { 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
    if (traffic_until_live(GO_LIVE_US) < 0)
    {
        result(cs, "setup", "VOID", "never went live on the interlock set");
        return -1;
    }
    traffic(100 * MS);
    ft_run(5 * MS);                    /* the last answer completes */
    for (unsigned i = 0; i < sizeof DIAG / sizeof DIAG[0]; i++) ft_set_air_time_id(DIAG[i], air_us);
    const int sent0 = twai_fake_sent_count();
    int idx = -1;
    for (int i = 0; i < 8000 && idx < 0; i++)
    {
        ft_run(50);
        for (int k = sent0; k < twai_fake_sent_count() && idx < 0; k++)
            for (unsigned j = 0; j < sizeof DIAG / sizeof DIAG[0]; j++)
                if (twai_fake_sent(k)->id == DIAG[j]) { idx = k; break; }
    }
    if (idx < 0)
    {
        result(cs, "setup", "VOID", "no diag page was handed to the driver within 0.4 s");
        return -1;
    }
    if (twai_fake_sent(idx)->t_done >= 0)
    {
        result(cs, "setup", "VOID", "the diag page completed before the mode request");
        return -1;
    }
    return idx;
}

static void f5_case(const char *cs, gen_inhibit_mode_t to, int64_t air_us, bool diag)
{
    char d[256];
    setup(true);
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    const int idx = diag ? diag_on_wire(cs, air_us) : answer_on_wire(cs, air_us);
    if (idx < 0) { teardown(); return; }
    const int64_t t_on = twai_fake_sent(idx)->t_queued;
    /* The worker takes a mode request when it next leaves twai_receive() (spec 8.1),
     * and gen_inhibit_set_mode() returns once it has (the shim runs the worker
     * meanwhile). A frame already waiting makes that at once, so the request is
     * taken at t_req, with the answer still on the wire. The stop is the device's
     * first twai_stop() or twai_driver_uninstall() from then on (spec_layer.h). */
    static const uint8_t PAD[8] = { 0 };
    ft_deliver(0x7FF, PAD, 8);
    const int64_t t_req = ft_now();
    sl_fine_setter(FINE_US);            /* the setter's wait in FINE_US turns (spec_layer.h) */
    gen_inhibit_set_mode(to, 500);
    sl_fine_setter(0);
    /* Each busy wait of the device's (esp_rom_delay_us(), through the fake's wait
     * hook) lasts until the end of the test's turn, so the turns after the request
     * are FINE_US long, as nonode_test's withdrawn cases grant them (2026-11-27):
     * the release's 1 ms wait then lasts what it asks, to within a turn. */
    for (int i = 0; i < 5000 && sl_first_stop_after(t_req) < 0; i++) ft_run(FINE_US);
    ft_run(20 * MS);
    g_stop_at = sl_first_stop_after(t_req);
    const int64_t t_done = twai_fake_sent(idx)->t_done;
    if (g_stop_at < 0)
    {
        snprintf(d, sizeof d, "the controller never stopped after the mode request (mode %d)", (int)to);
        judge(cs, "stop", false, d);
        teardown();
        return;
    }
    if (air_us <= WAIT_US)
    {
        /* the frame can complete within the wait: it must, before the stop */
        snprintf(d, sizeof d, "frame on the wire from %+lld us, completed %+lld us, controller stopped "
                 "%+lld us (from the request; want completed, then stopped)",
                 (long long)(t_on - t_req), (long long)(t_done < 0 ? -1 : t_done - t_req),
                 (long long)(g_stop_at - t_req));
        judge(cs, "completes_first", t_done >= 0 && t_done <= g_stop_at, d);
    }
    else
    {
        /* longer than the wait: the release waits 1 ms, then goes on whether or not it completed */
        snprintf(d, sizeof d, "frame %lld us on the wire, controller stopped %+lld us from the request, "
                 "frame %s (want the stop %d us after the request at the least: the wait)",
                 (long long)air_us, (long long)(g_stop_at - t_req),
                 t_done >= 0 ? "completed" : "not completed", WAIT_US);
        judge(cs, "waits_1ms", g_stop_at - t_req >= WAIT_US, d);
    }
    /* Recorded, not judged: the time from the request to the stop. Row 6 withdraws the
     * pending answers first (5.2 item 5 re-reads the controller for up to 1 ms) and
     * then waits up to 1 ms; the row states no bound on the two together. */
    printf("NOTE %s request_to_stop %lld us\n", cs, (long long)(g_stop_at - t_req));
    if (to == GEN_INHIBIT_OBSERVE)
    {
        const twai_mode_t m = twai_fake_installed() ? twai_fake_mode() : (twai_mode_t)-1;
        snprintf(d, sizeof d, "after the request: installed %d, mode %d (want listen-only %d)",
                 (int)twai_fake_installed(), (int)m, (int)TWAI_MODE_LISTEN_ONLY);
        judge(cs, "observe_installed", twai_fake_installed() && m == TWAI_MODE_LISTEN_ONLY, d);
    }
    else
    {
        snprintf(d, sizeof d, "after the request: installed %d (want released)", (int)twai_fake_installed());
        judge(cs, "released", !twai_fake_installed(), d);
    }
    teardown();
}

/* --------------------------------------------------------- the install, F3 -- */

static long long installed_bps(void)
{
    const twai_timing_config_t *t = twai_fake_installed_timing();
    if (!t) return -1;
    const long long q = (long long)t->brp * (1 + t->tseg_1 + t->tseg_2);
    return q > 0 ? SRC_HZ / q : -1;
}

static void f3_case(void)
{
    const char *cs = "f3_fixed";
    char d[256];
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();
    can_set_bitrate(CAN_250K);            /* what a stored 250K gave until 2026-12-08 */
    can_set_silent(1);                    /* ... and a stored listen-only can_mode */
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
    static const struct { gen_inhibit_mode_t m; twai_mode_t want; const char *req; } STEP[] = {
        { GEN_INHIBIT_INHIBIT, TWAI_MODE_NORMAL, "inhibit" },
        { GEN_INHIBIT_OBSERVE, TWAI_MODE_LISTEN_ONLY, "observe" },
        { GEN_INHIBIT_INHIBIT, TWAI_MODE_NORMAL, "inhibit_again" },
    };
    for (unsigned i = 0; i < sizeof STEP / sizeof STEP[0]; i++)
    {
        const int n0 = twai_fake_install_count();
        gen_inhibit_set_mode(STEP[i].m, 500);
        traffic(20 * MS);
        const long long bps = installed_bps();
        const int n = twai_fake_install_count() - n0;
        snprintf(d, sizeof d, "%d install(s) for the arm; installed %lld bit/s, mode %d (want 500000, mode %d)",
                 n, bps, (int)twai_fake_mode(), (int)STEP[i].want);
        judge(cs, STEP[i].req, n >= 1 && twai_fake_installed() && bps == 500000 && twai_fake_mode() == STEP[i].want, d);
    }
    teardown();
}

#ifdef GEN_INHIBIT_AUTOARM_MODE
/* ------------------------------------------- the auto-arm build's install -- */
/* The worker state machine row's clause changed 2026-12-08 (user, Q39): "an
 * auto-arm build installs at 500 kbit/s in normal mode, whatever the stored
 * can_datarate and can_mode say". Built with -DGEN_INHIBIT_AUTOARM_MODE as the
 * autoarm variant of vtrux_build.json gives it (GEN_INHIBIT_INHIBIT). The port is
 * set to 250 kbit/s and listen-only before gen_inhibit_init(), as in f3_fixed;
 * the boot arm must install at 500 kbit/s, normal mode, and the page must read
 * the build's mode, armed. Then live: the arm works on the fixed settings. */
static void f3_autoarm_case(void)
{
    const char *cs = "f3_autoarm";
    char d[256];
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();
    can_set_bitrate(CAN_250K);            /* what a stored 250K gave until 2026-12-08 */
    can_set_silent(1);                    /* ... and a stored listen-only can_mode */
    ft_autostart_worker(true);            /* the harness's auto-arm model: the worker
                                             starts when xTaskCreate() makes it */
    gen_inhibit_init();                   /* the auto-arm build arms here (spec 3.2) */
    gen_inhibit_radio_started();
    traffic(20 * MS);
    const char *p = page();
    const long bps = (long)installed_bps(), mode = page_num(p, "mode");
    snprintf(d, sizeof d, "%d install(s) at boot; installed %ld bit/s, twai mode %d (want 500000, mode %d); "
             "page mode %ld (want %d)", twai_fake_install_count(), bps, (int)twai_fake_mode(),
             (int)TWAI_MODE_NORMAL, mode, (int)GEN_INHIBIT_AUTOARM_MODE);
    judge(cs, "boot_install", twai_fake_install_count() >= 1 && twai_fake_installed() && bps == 500000
          && twai_fake_mode() == TWAI_MODE_NORMAL && mode == (long)GEN_INHIBIT_AUTOARM_MODE, d);
    const int64_t t0 = ft_now(), tl = traffic_until_live(GO_LIVE_US + LIVE_BY_US);
    snprintf(d, sizeof d, "with the interlock set: %s", tl < 0 ? "never live within 3.5 s" : "live");
    if (tl >= 0) snprintf(d + strlen(d), sizeof d - strlen(d), " at %.3f s", (tl - t0) / 1e6);
    judge(cs, "then_live", tl >= 0, d);
    teardown();
}
#endif

/* ------------------------------------------------------- boot writes, F4 -- */

static bool block_is_boot_writes(const char *p, char *out, int n)
{
    page_str(p, "arm_block", out, n);
    return strstr(out, "boot flash writes pending") != NULL;
}

static void f4_case(const char *cs, esp_ota_img_states_t first, bool radio, bool release)
{
    char d[256], blk[96];
    ft_set_image_state(first);
    setup(radio);
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    /* the hold: 4 s of the interlock set, past the wake guard; read every 0.5 s from 2.5 s */
    int reads = 0, live = 0, other = 0;
    char other_blk[96] = "";
    const int64_t t0 = ft_now();
    while (ft_now() - t0 < 4000 * MS)
    {
        traffic(500 * MS);
        if (ft_now() - t0 < GO_LIVE_US) continue;
        const char *p = page();
        reads++;
        if (is_live(p)) live++;
        else if (!block_is_boot_writes(p, blk, sizeof blk)) { other++; snprintf(other_blk, sizeof other_blk, "%s", blk); }
    }
    snprintf(d, sizeof d, "%d page reads from 2.5 s after the arm: %d live, %d naming another block%s%s",
             reads, live, other, other ? ": " : "", other_blk);
    judge(cs, "held_17", reads > 0 && live == 0 && other == 0, d);
    if (!release)
    {
        /* clause (b): an image that fails the health gate stays pending verify: never live */
        const int64_t tl = traffic_until_live(4000 * MS);
        snprintf(d, sizeof d, "8 s of the interlock set pending verify: %s",
                 tl < 0 ? "never live" : "went live");
        judge(cs, "never_live", tl < 0, d);
        teardown();
        ft_set_image_state(ESP_OTA_IMG_VALID);
        return;
    }
    const char *p0 = page();
    const long sk0 = page_num(p0, "skipped"), ov0 = page_num(p0, "rx_overrun"), mi0 = page_num(p0, "rx_missed");
    const int64_t t_rel = ft_now();
    if (first != ESP_OTA_IMG_VALID) ft_set_image_state(ESP_OTA_IMG_VALID);   /* the health gate marks it valid */
    if (!radio) gen_inhibit_radio_started();                                /* Wi-Fi has started */
    const int64_t tl = traffic_until_live(LIVE_BY_US);
    snprintf(d, sizeof d, "live %s after the %s", tl < 0 ? "not within 1 s" : "", first != ESP_OTA_IMG_VALID
             ? "image was marked valid" : "radio started");
    if (tl >= 0) snprintf(d + strlen(d), sizeof d - strlen(d), " (%.3f s)", (tl - t_rel) / 1e6);
    judge(cs, "then_live", tl >= 0, d);
    if (tl < 0) { teardown(); ft_set_image_state(ESP_OTA_IMG_VALID); return; }
    traffic(2000 * MS);
    const char *p = page();
    char ab[96];
    page_str(p, "abort_reason", ab, sizeof ab);
    const long sk = page_num(p, "skipped") - sk0, ov = page_num(p, "rx_overrun") - ov0,
               mi = page_num(p, "rx_missed") - mi0;
    snprintf(d, sizeof d, "2 s live: still live %d, skipped +%ld, abort '%s', rx_overrun +%ld, rx_missed +%ld",
             (int)is_live(p), sk, ab, ov, mi);
    judge(cs, "no_skip_trip7_overrun", is_live(p) && sk == 0 && ab[0] == 0 && ov == 0 && mi == 0, d);
    teardown();
    ft_set_image_state(ESP_OTA_IMG_VALID);
}

/* ------------------------------------------------------------------ main -- */

#ifdef GEN_INHIBIT_AUTOARM_MODE
/* The auto-arm build (run_spec_shim.py's second build) runs only its own case. */
static const char *CASES[] = { "f3_autoarm" };
#else
static const char *CASES[] = { "f5_off", "f5_off_long", "f5_observe", "f5_off_diag", "f5_off_diag_long", "f3_fixed",
                               "f4_pending", "f4_never", "f4_radio" };
#endif

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (unsigned i = 0; i < sizeof CASES / sizeof CASES[0]; i++) printf("%s\n", CASES[i]);
        return 0;
    }
    const char *c = argv[1];
#ifdef GEN_INHIBIT_AUTOARM_MODE
    if (!strcmp(c, "f3_autoarm")) f3_autoarm_case();
    else { fprintf(stderr, "unknown case %s (the auto-arm build runs f3_autoarm only)\n", c); return 2; }
    printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", c, g_pass, g_bad, g_void);
    return (g_bad || g_void) ? 1 : 0;
#endif
    if      (!strcmp(c, "f5_off"))      f5_case(c, GEN_INHIBIT_OFF, 600, false);
    else if (!strcmp(c, "f5_off_long")) f5_case(c, GEN_INHIBIT_OFF, 3000, false);
    else if (!strcmp(c, "f5_observe"))  f5_case(c, GEN_INHIBIT_OBSERVE, 600, false);
    else if (!strcmp(c, "f5_off_diag")) f5_case(c, GEN_INHIBIT_OFF, 600, true);
    else if (!strcmp(c, "f5_off_diag_long")) f5_case(c, GEN_INHIBIT_OFF, 3000, true);
    else if (!strcmp(c, "f3_fixed"))    f3_case();
    else if (!strcmp(c, "f4_pending"))  f4_case(c, ESP_OTA_IMG_PENDING_VERIFY, true, true);
    else if (!strcmp(c, "f4_never"))    f4_case(c, ESP_OTA_IMG_PENDING_VERIFY, true, false);
    else if (!strcmp(c, "f4_radio"))    f4_case(c, ESP_OTA_IMG_VALID, false, true);
    else { fprintf(stderr, "unknown case %s\n", c); return 2; }
    printf("SUMMARY %s %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", c, g_pass, g_bad, g_void);
    return (g_bad || g_void) ? 1 : 0;
}
