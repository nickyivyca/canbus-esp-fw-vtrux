/*
 * Spec 12.4's row "abort-and-recheck loop", its host half for each board's chip
 * (5.2 items 4 and 9; each chip: 2026-12-30, user, Q193), on the mock-HAL shim: the
 * whole worker, the real twai_port and twai_port's host fake. Gen-inhibit tester,
 * 2026-12-30. Built by build.sh with NN_TEST=abort_test.c. One case per process
 * (`abort_test <case>`; no argument lists them).
 *
 * What correct looks like comes from the spec, not the product:
 *   5.2 item 9, the TS = 1 outcomes of an abort that lands while our frame is
 *   in arbitration. The read said "awaiting", and the controller entered
 *   arbitration before the command (twai_fake_race_next_abort()):
 *     lost   our frame then loses. On the WiCAN OBD's C3 the abort has no
 *            effect: the frame stays, ARB_LOST only (7 of 8 measured). On the
 *            WiCAN Pro's S3 it removes the frame and reports a success (16 of
 *            16 measured). The build's board chooses: -DSHIM_TWO_CORES is
 *            wican_pro's (build.sh, SPEC_BOARD).
 *     other  the other chip's outcome, on this board. The S3 of the X2 gave both,
 *            and the C3 gave the S3's once in 8, so each board must take both.
 *     wins   our frame wins and completes on the wire. The device cannot tell this
 *            from an abort, so the page may go out once more for each time that it
 *            wins during an abort (item 6; user, 2026-12-31, Q202). One abort is
 *            raced here, so the limit is one repeat, and a repeat is counted.
 *   5.2 item 6: an aborted and requeued page counts in `aborted` and `requeued`.
 *   5.2 item 4: the loop frees the buffer within 1.5 ms of its first abort, also
 *   when that abort has no effect (1 ms until 2026-12-31, user, Q201).
 *   Goal: the answer to the VCM's 0x051 is not held up by a lower frame of ours,
 *   so in each case it goes out, once, and is not a skip (5.2 item 5).
 *
 * THE SCENE: live in INHIBIT on the interlock set. A diag page of ours is in the
 * controller, awaiting arbitration (it was stalled, as on a full bus). A VCM 0x051
 * comes, so its answer needs the buffer, and the worker aborts the page. That
 * abort is the raced one. Frames of another node go on arriving, one each
 * BUSY_US: item 4's limit is for a contended bus, and the worker rechecks at each
 * frame that it receives. The frame loses LOSE_US after it: the item 4 loop's first
 * abort to a free buffer took 5 to 41 us on the two chips.
 *
 * One line per verdict: RESULT <case> <req> PASS|NOT-AS-SPECIFIED|VOID <detail>.
 * Exit 0 only when every line is PASS.
 */
#include "shim_harness.h"
#include "gen_inhibit.h"
#include "driver/twai.h"
#include "can.h"
#include "spec_layer.h"
#include "twai_fake.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MS          1000LL
#define GO_LIVE_US  (2500 * MS)
#define LOSE_US     30
#define LOOP_US     1500           /* 5.2 item 4: free within 1.5 ms of the first abort */
#define FINE_US     2              /* the test's turn: a busy wait of the device's lasts to its end */
#define BUSY_US     250            /* a frame of another node each 250 us: the bus is full (DLC 8, 500 kbit/s) */

#ifdef SHIM_TWO_CORES
#define BOARD "wican_pro"
#define OWN   TWAI_FAKE_ARB_LOSS_ABORTED
#define OTHER TWAI_FAKE_ARB_LOSS_KEPT
#else
#define BOARD "wican_v3"
#define OWN   TWAI_FAKE_ARB_LOSS_KEPT
#define OTHER TWAI_FAKE_ARB_LOSS_ABORTED
#endif

static int g_pass, g_bad, g_void;

static void result(const char *cs, const char *req, const char *v, const char *detail)
{
    printf("RESULT %s %s %s %s: %s\n", cs, req, v, BOARD, detail);
    if (!strcmp(v, "PASS")) g_pass++;
    else if (!strcmp(v, "VOID")) g_void++;
    else g_bad++;
    fflush(stdout);
}

static void judge(const char *cs, const char *req, bool ok, const char *detail)
{
    result(cs, req, ok ? "PASS" : "NOT-AS-SPECIFIED", detail);
}

static const char *page(void)
{
    static char buf[8192];
    buf[0] = 0;
    gen_inhibit_get_stats_json(buf, sizeof(buf));
    return buf;
}

static long page_num(const char *p, const char *key)
{
    char k[64];
    snprintf(k, sizeof(k), "\"%s\":", key);
    const char *q = strstr(p, k);
    return q ? strtol(q + strlen(k), NULL, 10) : -1;
}

/* A scheduler counter of 5.2 item 6, over all the classes; -1 if the page does not have it. */
static long class_sum(const char *p, const char *key)
{
    char k[64];
    long sum = -1;
    snprintf(k, sizeof(k), "\"%s\":", key);
    for (const char *q = strstr(p, "\"cls\":{"); q && (q = strstr(q, k)) != NULL; q++)
        sum = (sum < 0 ? 0 : sum) + strtol(q + strlen(k), NULL, 10);
    return sum;
}

/* The interlock set, as nonode_test.c sends it (run_spec_shim.py checks those
 * payloads against the DBCs). */
static const uint8_t KEY_ON[8] = { 0x10 };
static const uint8_t CONT[8]   = { 11 << 2 };
static const uint8_t SOC[8]    = { 0x4E, 0x20 };
static const uint8_t FLT[8]    = { 0, 0, 0, 0, 0, 0, 0, 0xC8 };
static const uint8_t SHF[8]    = { 0, 0, 0, 0, 0, 0, 2 << 4 };
static const uint8_t FCN[8]    = { 0, 0, 0, 0x03, 0, 0, 0, 0 };
static const uint8_t VCM[6]    = { 0x08, 0x00, 0x80, 0xFF, 0x7F, 0x00 };
static const uint32_t DIAG[]   = { 0x7F1, 0x7F2, 0x7F3, 0x7F8, 0x7F9 };
#define NDIAG ((int)(sizeof(DIAG) / sizeof(DIAG[0])))

static uint8_t g_ctr;

static void feed(uint32_t id, const uint8_t *d, uint8_t dlc, int64_t us)
{
    ft_deliver(id, d, dlc);
    ft_run(us);
    if (ft_rx_pending() > 0 && ft_in_receive()) ft_run(0);
}

static void command(uint8_t cmd[6])
{
    memcpy(cmd, VCM, 6);
    cmd[5] = (uint8_t)(g_ctr++ & 0x0F);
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
    command(cmd);
    feed(0x051, cmd, 6, us_each);
}

static bool go_live(void)
{
    const int64_t end = ft_now() + GO_LIVE_US;
    while (ft_now() < end)
    {
        round_of(1500);
        if (strstr(page(), "\"inhibit_live\":true")) { return true; }
    }
    return false;
}

static int diag_sent_from(int from)
{
    for (int k = from; k < twai_fake_sent_count(); k++)
        for (int j = 0; j < NDIAG; j++)
            if (twai_fake_sent(k)->id == DIAG[j]) { return k; }
    return -1;
}

static int wire_from(int from, uint32_t id)
{
    int n = 0;
    for (int k = from; k < twai_fake_wire_count(); k++) { n += twai_fake_wire(k)->id == id; }
    return n;
}

static void raced_case(const char *cs, twai_fake_arb_loss_t loss)
{
    char d[256];
    ft_reset();
    sl_reset(NULL);
    gen_inhibit_port_register();
    gen_inhibit_init();
    gen_inhibit_radio_started();
    ft_start_worker();
    ft_run(1000);
    gen_inhibit_set_mode(GEN_INHIBIT_INHIBIT, 500);
    if (!go_live()) { result(cs, "setup", "VOID", "never went live on the interlock set"); return; }
    for (int i = 0; i < 10; i++) { round_of(1500); }
    ft_run(5 * MS);

    /* The next diag page waits in the controller. The rounds go on, so the device stays live. */
    for (int j = 0; j < NDIAG; j++) { ft_stall_id(DIAG[j], 1); }
    const int sent0 = twai_fake_sent_count();
    int page_k = -1;
    for (int i = 0; i < 8000 && page_k < 0; i++) { ft_run(50); page_k = diag_sent_from(sent0); }
    for (int j = 0; j < NDIAG; j++) { ft_stall_id(DIAG[j], 0); }
    if (page_k < 0) { result(cs, "setup", "VOID", "no diag page was handed to the driver within 0.4 s"); return; }
    const uint32_t diag_id = twai_fake_sent(page_k)->id;
    ft_run(500);
    if (twai_fake_sent(page_k)->t_done >= 0) { result(cs, "setup", "VOID", "the diag page did not wait"); return; }

    const long skipped0 = page_num(page(), "skipped");
    const long aborted0 = class_sum(page(), "aborted"), requeued0 = class_sum(page(), "requeued");
    const int rm0 = twai_fake_ll_removed(), ab0 = twai_fake_ll_aborts(), tx0 = twai_fake_ll_aborts_while_tx(), wire0 = twai_fake_wire_count();
    twai_fake_set_arb_loss(loss);
    twai_fake_race_next_abort(LOSE_US);
    uint8_t cmd[6];
    command(cmd);
    const int64_t t0 = ft_now();
    ft_deliver(0x051, cmd, 6);
    int64_t t_abort = -1, t_free = -1, t_tx_end = -1;
    for (int i = 0; i < 4000; i++)
    {
        /* the full bus that kept the page waiting: the worker's passes come with its frames */
        if (i % (BUSY_US / FINE_US) == BUSY_US / FINE_US - 1) { ft_deliver(0x300, FCN, 8); }
        ft_run(FINE_US);
        if (t_abort < 0 && twai_fake_ll_aborts() > ab0) { t_abort = ft_now(); }
        if (t_free < 0 && twai_fake_ll_removed() > rm0) { t_free = ft_now(); }      /* out by an abort */
        if (t_tx_end < 0 && wire_from(wire0, 0x051) > 0) { t_tx_end = ft_now(); }
    }
    const int aborts = twai_fake_ll_aborts() - ab0, in_tx = twai_fake_ll_aborts_while_tx() - tx0;
    if (t_abort < 0 || in_tx != 1)
    {
        snprintf(d, sizeof d, "the raced abort was not issued (%d commands, %d of them at TS = 1)", aborts, in_tx);
        result(cs, "setup", "VOID", d);
        return;
    }
    snprintf(d, sizeof d, "%d abort command(s), the first at TS = 1; the buffer free %lld us after it (want at most %d)",
             aborts, (long long)(t_free < 0 ? -1 : t_free - t_abort), LOOP_US);
    if (loss != TWAI_FAKE_ARB_LOSS_NONE) { judge(cs, "free_in_time", t_free >= 0 && t_free - t_abort <= LOOP_US, d); }
    if (loss == TWAI_FAKE_ARB_LOSS_KEPT)
    {
        snprintf(d, sizeof d, "the first abort had no effect: %d command(s) in all (want 2 or more)", aborts);
        judge(cs, "aborts_again", aborts >= 2 && twai_fake_arb_lost_kept() == 1, d);
    }
    snprintf(d, sizeof d, "0x051 on the wire %d time(s), done %lld us after the VCM's; skipped %ld -> %ld",
             wire_from(wire0, 0x051), (long long)(t_tx_end < 0 ? -1 : t_tx_end - t0), skipped0, page_num(page(), "skipped"));
    judge(cs, "answer_sent", wire_from(wire0, 0x051) == 1 && page_num(page(), "skipped") == skipped0 && skipped0 >= 0, d);

    /* What came first. */
    const int before = loss == TWAI_FAKE_ARB_LOSS_NONE;
    int first = -1;
    for (int k = wire0; k < twai_fake_wire_count() && first < 0; k++)
        if (twai_fake_wire(k)->id == diag_id || twai_fake_wire(k)->id == 0x051) { first = (int)twai_fake_wire(k)->id; }
    snprintf(d, sizeof d, "first of the two on the wire: 0x%03X (want %s)", (unsigned)first,
             before ? "the page, which won" : "the answer");
    judge(cs, "order", first == (before ? (int)diag_id : 0x051), d);
    /* The page itself, 5.2 item 6. Aborted, it is requeued at the head of its class and goes out once,
     * after the answer. If it won, it is on the wire already, and once more is accepted for the one abort
     * that it won (Q202). */
    const int pages = wire_from(wire0, diag_id);
    const long up_a = class_sum(page(), "aborted") - aborted0, up_r = class_sum(page(), "requeued") - requeued0;
    const bool counts = aborted0 >= 0 && requeued0 >= 0;
    if (!before)
    {
        snprintf(d, sizeof d, "0x%03X, aborted, on the wire %d time(s) within 8 ms (want 1)", (unsigned)diag_id, pages);
        judge(cs, "page_requeued", pages == 1, d);
        snprintf(d, sizeof d, "aborted +%ld, requeued +%ld (want +1, +1)", up_a, up_r);
        judge(cs, "page_counted", counts && up_a == 1 && up_r == 1, d);
    }
    else
    {
        snprintf(d, sizeof d, "0x%03X, which won during one abort, on the wire %d time(s) within 8 ms (want 1, or 2: once more for that win); aborted +%ld, requeued +%ld (want +1, +1 if 2)",
                 (unsigned)diag_id, pages, up_a, up_r);
        judge(cs, "page_once_more_per_win", counts && (pages == 1 || (pages == 2 && up_a == 1 && up_r == 1)), d);
    }
}

static void case_lost(void)  { raced_case("lost", OWN); }
static void case_other(void) { raced_case("other", OTHER); }
static void case_wins(void)  { raced_case("wins", TWAI_FAKE_ARB_LOSS_NONE); }

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    { "lost", case_lost }, { "other", case_other }, { "wins", case_wins },
};

int main(int argc, char **argv)
{
    const int n = (int)(sizeof CASES / sizeof CASES[0]);
    if (argc < 2) { for (int i = 0; i < n; i++) printf("%s\n", CASES[i].name); return 0; }
    for (int i = 0; i < n; i++)
    {
        if (strcmp(argv[1], CASES[i].name)) continue;
        CASES[i].fn();
        ft_stop_worker();
        printf("%s: %d PASS, %d NOT-AS-SPECIFIED, %d VOID\n", argv[1], g_pass, g_bad, g_void);
        return g_bad || g_void || !g_pass ? 1 : 0;
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
