/*
 * An abort in the arbitration field (SPEC.md T23), on the fake, through the
 * port's interface (../include/twai_port.h). The cases are written from the
 * spec and the fake's model, not from the port's code. The fake's frame
 * enters arbitration by itself at a time that the case gives
 * (twai_fake_enter_arbitration()).
 *
 * Built on the real port with TWAI_PORT_ABORT_IN_ARBITRATION=1, on the C3's
 * file and on the S3's (-DPORT_ON_S3), where the kept-driver switch has a
 * case too. Built again with -DT23_STANDIN as the cases' can-fail: the calls
 * go to the tester's own T23 (arb_standin.c) in front of the real port built
 * without the switch. As written it must pass every case, and each form
 * T23_BROKEN names must fail one by a check (`make t23-standins`).
 *
 * The status read, the abort command and the busy wait are wrapped at link
 * time, and the host's critical section is this file's, so a case can say
 * what one critical section held.
 *
 * One process per case (main's argument): the port's state is file statics.
 */
#include "twai_port.h"
#include "twai_fake.h"
#include "hal/twai_ll.h"

#include <stdio.h>
#include <string.h>

#ifdef T23_STANDIN
#include "arb_standin.h"
#endif

static int g_fails, g_checks;
static const char *g_case;

#define CHECK(cond) do { g_checks++; if (!(cond)) { g_fails++; \
    printf("FAIL %s: %s (line %d)\n", g_case, #cond, __LINE__); } } while (0)
/* A time that the port measured or took: exact but for its polling step. */
#define NEAR(got, want) ((int64_t)(got) >= (int64_t)(want) - 2 && (int64_t)(got) <= (int64_t)(want) + 2)

#define AIR   300       /* every frame's air time, us */
#define LOSE  40        /* a frame that loses does so this long after its entry */

/* -------------------------------------------- what a call did, in order -- */

static int g_depth, g_sections;
static int g_reads, g_delays, g_commands;       /* since watch() */
static int g_outside, g_first_section, g_other_section;
static int64_t g_command_at;

void host_enter_critical(void) { if (g_depth++ == 0) { g_sections++; } }
void host_exit_critical(void) { g_depth--; }

static void seen(void)
{
    if (g_depth == 0) { g_outside++; }
    if (g_first_section < 0) { g_first_section = g_sections; }
    else if (g_sections != g_first_section) { g_other_section++; }
}

uint32_t __real_twai_ll_get_status(twai_dev_t *hw);
uint32_t __wrap_twai_ll_get_status(twai_dev_t *hw);
uint32_t __wrap_twai_ll_get_status(twai_dev_t *hw)
{
    seen();
    g_reads++;
    return __real_twai_ll_get_status(hw);
}

void __real_twai_ll_set_cmd_abort_tx(twai_dev_t *hw);
void __wrap_twai_ll_set_cmd_abort_tx(twai_dev_t *hw);
void __wrap_twai_ll_set_cmd_abort_tx(twai_dev_t *hw)
{
    seen();
    g_commands++;
    g_command_at = twai_fake_now();
    __real_twai_ll_set_cmd_abort_tx(hw);
}

void __real_esp_rom_delay_us(uint32_t us);
void __wrap_esp_rom_delay_us(uint32_t us);
void __wrap_esp_rom_delay_us(uint32_t us)
{
    seen();
    g_delays++;
    __real_esp_rom_delay_us(us);
}

/* ------------------------------------------------------------- set-up -- */

/* A clock of the test's own for the cases where one busy wait lasts too
 * long: the first one after g_jump is set takes that long. */
static bool g_own_clock;
static int64_t g_now, g_jump;

static int64_t clock_now(void *ctx) { (void)ctx; return g_now; }

static bool clock_wait(int64_t deadline, void *ctx)
{
    (void)ctx;
    if (g_jump > 0) { g_now += g_jump; g_jump = 0; }
    if (g_now < deadline) { g_now = deadline; }
    return true;
}

static void adv(int64_t us)
{
    if (g_own_clock) { g_now += us; twai_fake_poll(); }
    else { twai_fake_advance(us); }
}

static void up_as(twai_port_config_t *cfg, bool own_clock)
{
    twai_fake_reset();
#ifdef PORT_ON_S3
    twai_fake_set_chip(TWAI_FAKE_CHIP_S3);
#endif
    g_own_clock = own_clock;
    if (own_clock)
    {
        twai_fake_set_clock(clock_now, NULL);
        twai_fake_set_wait_hook(clock_wait, NULL);
    }
    CHECK(twai_port_setup(cfg) == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    twai_fake_set_air_time_us(AIR);
}

static void up(void)
{
    twai_port_config_t cfg;
    twai_port_config_defaults(&cfg);
    up_as(&cfg, false);
}

static twai_message_t msg(uint32_t id)
{
    twai_message_t m;
    memset(&m, 0, sizeof(m));
    m.identifier = id;
    m.data_length_code = 8;
    return m;
}

/* The driver takes a frame that then awaits arbitration. */
static void frame_awaits(uint32_t id)
{
    twai_message_t m = msg(id);
    twai_fake_stall_next(1);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
}

static void watch(void)
{
    g_reads = g_delays = g_commands = g_outside = g_other_section = 0;
    g_first_section = -1;
    g_command_at = -1;
}

/* The project's abort-if-awaiting, with what it did. */
static twai_port_buf_t the_abort(void)
{
    twai_port_buf_t r;
    watch();
    r = twai_port_abort_if_awaiting();
    CHECK(g_outside == 0 && g_other_section == 0 && g_depth == 0);     /* one critical section */
    return r;
}

static twai_port_abort_arb_t counts(void)
{
    twai_port_abort_arb_t c;
    memset(&c, 0xA5, sizeof(c));
    twai_port_abort_arb_counts(&c);
    return c;
}

static bool counted(uint32_t in_arbitration, uint32_t ran_out)
{
    const twai_port_abort_arb_t c = counts();
    return c.aborts_in_arbitration == in_arbitration && c.waits_ran_out == ran_out;
}

/* The first abort of a frame that awaits, which enters `in` us from now. */
static void abort_at_entry(int64_t in, int64_t lose)
{
    const int64_t t0 = twai_fake_now();
    const int on_the_wire = twai_fake_ll_aborts_while_tx();
    twai_fake_enter_arbitration(in, lose);
    CHECK(the_abort() == TWAI_PORT_BUF_AWAITING);
    CHECK(g_commands == 1 && g_command_at >= t0 + in && g_command_at <= t0 + in + 2);
    CHECK(twai_fake_ll_aborts_while_tx() == on_the_wire + 1);
    CHECK(twai_fake_now() <= t0 + in + 2);
}

/* ------------------------------------------------------------- cases -- */

static void case_loses(void)
{
    g_case = "T23: the first abort waits for TS = 1 and is issued there; the frame loses and is out, never on the wire";
    up();
    CHECK(twai_port_abort_arb_build[0] != '\0');
    CHECK(counted(0, 0) && counts().free_max_us == 0);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x100);
    adv(1000);
    abort_at_entry(300, LOSE);
    CHECK(counted(1, 0));
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_TRANSMITTING);
    adv(LOSE);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_arb_lost_aborted() == 1 && twai_fake_wire_count() == 0);
    CHECK(NEAR(counts().free_max_us, LOSE));
}

static void case_wins(void)
{
    g_case = "T23: the frame that wins is on the wire once, and the time to a free buffer is its air time";
    up();
    frame_awaits(0x100);
    abort_at_entry(300, 0);
    adv(AIR);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_wire_count() == 1 && twai_fake_wire(0)->id == 0x100);
    CHECK(counted(1, 0) && NEAR(counts().free_max_us, AIR));
}

static void case_freed_early(void)
{
    g_case = "T23 (Q201): the abort at the entry frees the buffer with the frame still on the wire: \"transmitting\" "
             "with no abort until the frame's end, and the time to a free buffer runs to there";
    up();
    twai_fake_set_early_free(2);
    frame_awaits(0x100);
    abort_at_entry(300, 0);
    CHECK(twai_fake_early_frees() == 1);            /* the premise: TBS 1 with TS 1 */
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_TRANSMITTING);
    adv(AIR / 2);
    CHECK(the_abort() == TWAI_PORT_BUF_TRANSMITTING && g_commands == 0 && g_delays == 0);
    CHECK(counts().free_max_us == 0);
    adv(AIR / 2);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_fake_wire_count() == 1 && counted(1, 0) && NEAR(counts().free_max_us, AIR));
}

static void case_second(void)
{
    g_case = "T23: every later abort for the same frame is T8's: at once, not in the arbitration field";
    up();
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_KEPT);
    frame_awaits(0x100);
    abort_at_entry(300, LOSE);
    adv(100);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_AWAITING);
    twai_fake_enter_arbitration(50, LOSE);
    CHECK(the_abort() == TWAI_PORT_BUF_AWAITING);
    CHECK(g_commands == 1 && g_delays == 0);
    CHECK(twai_fake_ll_aborts() == 2 && twai_fake_ll_aborts_while_tx() == 1 && twai_fake_ll_removed() == 1);
    CHECK(counted(1, 0));
    adv(20);
    CHECK(the_abort() == TWAI_PORT_BUF_EMPTY);
    CHECK(g_commands == 0 && g_delays == 0);
    CHECK(NEAR(counts().free_max_us, 120));          /* from the first abort, not from the second */
    adv(5000);
    CHECK(twai_fake_wire_count() == 0);
}

static void case_transmitting(void)
{
    twai_message_t m = msg(0x100);
    g_case = "T23: at TS = 1 or with the buffer empty, T8's answer at once with no abort";
    up();
    CHECK(the_abort() == TWAI_PORT_BUF_EMPTY && g_commands == 0 && g_delays == 0);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(the_abort() == TWAI_PORT_BUF_TRANSMITTING && g_commands == 0 && g_delays == 0);
    adv(AIR);
    CHECK(twai_fake_wire_count() == 1 && counted(0, 0));

    g_case = "T23: a call that issued no abort leaves the frame its first one";
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x101);
    twai_fake_enter_arbitration(0, LOSE);
    CHECK(the_abort() == TWAI_PORT_BUF_TRANSMITTING && g_commands == 0 && g_delays == 0);
    adv(LOSE);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_AWAITING);
    abort_at_entry(200, LOSE);
    CHECK(counted(1, 0));
}

static void case_ran_out(void)
{
    int64_t t0;
    g_case = "T23: no TS = 1 within 1 ms: the wait runs out, and the abort is T8's";
    up();
    frame_awaits(0x100);
    t0 = twai_fake_now();
    CHECK(the_abort() == TWAI_PORT_BUF_AWAITING);
    CHECK(NEAR(twai_fake_now() - t0, 1000) && twai_fake_now() - t0 <= 1001);
    CHECK(g_commands == 1 && twai_fake_ll_aborts_while_tx() == 0 && twai_fake_ll_removed() == 1);
    CHECK(counted(0, 1));
    adv(70);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 70));           /* from the abort, not from the call */
    CHECK(twai_fake_wire_count() == 0);
}

static void case_bound(void)
{
    g_case = "T23: a frame that enters 10 us before the wait's end is aborted at TS = 1";
    up();
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x100);
    abort_at_entry(990, LOSE);
    CHECK(counted(1, 0));
    adv(LOSE);

    g_case = "T23: one that would enter 10 us after the end is out before that";
    frame_awaits(0x101);
    twai_fake_enter_arbitration(1010, 0);
    CHECK(the_abort() == TWAI_PORT_BUF_AWAITING);
    CHECK(counted(1, 1) && twai_fake_ll_aborts_while_tx() == 1);
    adv(5000);
    CHECK(twai_fake_wire_count() == 0);
}

/* The port sees nothing between two reads: the first busy wait takes
 * `jump` us, in which the frame enters at `in`. */
static twai_port_buf_t abort_with_jump(int64_t in, int64_t jump)
{
    twai_port_config_t cfg;
    twai_port_config_defaults(&cfg);
    up_as(&cfg, true);
    frame_awaits(0x100);
    twai_fake_enter_arbitration(in, 0);
    g_jump = jump;
    return the_abort();
}

static void case_free_in_wait(void)
{
    g_case = "T23: the buffer comes free during the wait: no abort, and the call returns empty";
    CHECK(abort_with_jump(100, 100 + AIR + 200) == TWAI_PORT_BUF_EMPTY);
    CHECK(g_commands == 0 && twai_fake_ll_aborts() == 0);
    CHECK(counted(0, 0) && counts().free_max_us == 0);
    CHECK(twai_fake_wire_count() == 1);
}

static void case_free_at_end(void)
{
    g_case = "T23: the buffer is free at the read after the wait's end: no abort, empty";
    CHECK(abort_with_jump(500, 500 + AIR + 300) == TWAI_PORT_BUF_EMPTY);
    CHECK(g_commands == 0 && counts().aborts_in_arbitration == 0);
    CHECK(twai_fake_wire_count() == 1);
}

static void case_on_wire_at_end(void)
{
    twai_port_buf_t r;
    g_case = "T23: TS = 1 at the read after the wait's end: either the abort at TS = 1, counted, or the wait ran out "
             "with no abort";
    r = abort_with_jump(900, 1100);
    if (g_commands > 0) { CHECK(r == TWAI_PORT_BUF_AWAITING && g_commands == 1 && counted(1, 0)); }
    else { CHECK(r == TWAI_PORT_BUF_TRANSMITTING && counted(0, 1)); }
}

static void case_each_frame(void)
{
    twai_message_t m = msg(0x1FF);
    g_case = "T23: the first abort of each frame, one after the other";
    up();
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    for (uint32_t i = 0; i < 3; i++)
    {
        frame_awaits(0x100 + i);
        abort_at_entry(100 + 50 * i, LOSE);
        adv(LOSE);
        CHECK(counted(i + 1, 0));
    }

    g_case = "T23: a frame that the driver refuses gives no new first abort";
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_KEPT);
    frame_awaits(0x110);
    abort_at_entry(100, LOSE);
    adv(LOSE);
    twai_fake_refuse(TWAI_FAKE_ANY_ID, 1, ESP_FAIL);
    CHECK(twai_port_send(&m, 0) != ESP_OK);
    CHECK(the_abort() == TWAI_PORT_BUF_AWAITING && g_delays == 0 && twai_fake_ll_removed() == 4);

    g_case = "T23: a frame that the driver takes into its queue gives one";
    frame_awaits(0x120);
    abort_at_entry(100, LOSE);
    adv(LOSE);
    CHECK(twai_port_send_tagged(&m, 0, 7) == ESP_OK);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_AWAITING);
    abort_at_entry(100, LOSE);
    CHECK(counted(6, 0));
}

static void case_free_time(void)
{
    twai_message_t m = msg(0x1FF);
    g_case = "T23: the time to a free buffer ends at the first state read that finds it empty, not at one before";
    up();
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x100);
    abort_at_entry(100, LOSE);
    adv(10);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_TRANSMITTING);
    adv(490);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 500));
    adv(5000);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 500));

    g_case = "T23: or at the project's abort-if-awaiting that finds it empty";
    frame_awaits(0x101);
    abort_at_entry(100, LOSE);
    adv(600);
    CHECK(the_abort() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 600));
    adv(5000);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 600));

    g_case = "T23: or at the next frame that the driver takes";
    frame_awaits(0x102);
    abort_at_entry(100, LOSE);
    adv(700);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    adv(5000);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 700));

    g_case = "T23: the longest one is kept";
    frame_awaits(0x103);
    abort_at_entry(100, LOSE);
    adv(LOSE);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, 700));
    CHECK(counted(4, 0));
}

static void case_reinstall(void)
{
    g_case = "T23: the counts are totals: a teardown and an install keep them";
    up();
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x100);
    abort_at_entry(100, LOSE);
    adv(LOSE);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    frame_awaits(0x101);
    CHECK(the_abort() == TWAI_PORT_BUF_AWAITING);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(twai_port_teardown() == ESP_OK);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(counted(1, 1) && NEAR(counts().free_max_us, LOSE));
    frame_awaits(0x102);
    abort_at_entry(100, LOSE);
    CHECK(counted(2, 1));
}

/* The first abort of a frame that is then left in the buffer: its time is open. */
static void open_time(uint32_t id)
{
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_KEPT);
    frame_awaits(id);
    abort_at_entry(100, LOSE);
    adv(LOSE);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_AWAITING);
}

static void case_teardown(void)
{
    twai_message_t m = msg(0x1FF);
    g_case = "T23: a teardown drops a time that has not ended: no read after it gives a figure";
    up();
    open_time(0x100);
    CHECK(twai_port_teardown() == ESP_OK);
    adv(5000);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(the_abort() == TWAI_PORT_BUF_EMPTY);
    CHECK(counts().free_max_us == 0);

    g_case = "T23: nor does the first frame after it";
    open_time(0x101);
    CHECK(twai_port_teardown() == ESP_OK);
    adv(5000);
    CHECK(twai_port_install() == ESP_OK);
    CHECK(twai_port_send(&m, 0) == ESP_OK);
    CHECK(counts().free_max_us == 0);
    adv(AIR);

    g_case = "T23: a mode change that tears down (T4) drops it too";
    open_time(0x102);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    adv(5000);
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(counted(3, 0) && counts().free_max_us == 0);

    g_case = "T23: and the next frame's time is its own";
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x103);
    abort_at_entry(100, LOSE);
    adv(LOSE);
    CHECK(twai_port_buf_state() == TWAI_PORT_BUF_EMPTY);
    CHECK(NEAR(counts().free_max_us, LOSE));
}

static void case_restart_stop(void)
{
    can_port_restart_report_t r;
    int64_t t0;
    g_case = "T23: the restart stop's abort (T12) does not change: at once, at TS = 0, not counted";
    up();
    frame_awaits(0x100);
    twai_fake_enter_arbitration(500, LOSE);
    t0 = twai_fake_now();
    watch();
    memset(&r, 0, sizeof(r));
    CHECK(twai_port_restart_stop(&r) == ESP_OK);
    CHECK(g_commands == 1 && g_command_at == t0 && twai_fake_ll_aborts_while_tx() == 0);
    CHECK(r.aborts == 1 && !r.timed_out && r.entered_reset && r.wait_us < 100);
    CHECK(twai_fake_ll_removed() == 1 && counted(0, 0));
}

#ifdef PORT_ON_S3
static int g_discarded;
static void on_discard(void *ctx, const twai_message_t *f, uint32_t tag) { (void)ctx; (void)f; (void)tag; g_discarded++; }

static void case_kept_switch(void)
{
    twai_port_config_t cfg;
    twai_port_switch_report_t rep;
    int64_t t0;
    g_case = "T23: the kept-driver switch's abort (T17) does not change: at once, at TS = 0, not counted";
    twai_port_config_defaults(&cfg);
    cfg.kept_driver_switch = true;
    cfg.switch_discard = on_discard;
    up_as(&cfg, false);
    frame_awaits(0x100);
    twai_fake_enter_arbitration(500, LOSE);
    t0 = twai_fake_now();
    watch();
    CHECK(twai_port_set_mode(CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(g_commands >= 1 && twai_fake_ll_aborts_while_tx() == 0 && twai_fake_now() - t0 < 100);
    memset(&rep, 0, sizeof(rep));
    CHECK(twai_port_last_switch(&rep) == ESP_OK);
    CHECK(rep.held == 1 && rep.head_aborted && !rep.reinstalled && g_discarded == 1);
    CHECK(counted(0, 0));

    g_case = "T23: and the next frame has its first abort";
    CHECK(twai_port_set_mode(CAN_PORT_MODE_NORMAL) == ESP_OK);
    twai_fake_set_arb_loss(TWAI_FAKE_ARB_LOSS_ABORTED);
    frame_awaits(0x101);
    abort_at_entry(100, LOSE);
    CHECK(counted(1, 0));
}
#endif

static const struct { const char *name; void (*fn)(void); } CASES[] = {
    {"t23_loses", case_loses},
    {"t23_wins", case_wins},
    {"t23_freed_early", case_freed_early},
    {"t23_second", case_second},
    {"t23_transmitting", case_transmitting},
    {"t23_ran_out", case_ran_out},
    {"t23_bound", case_bound},
    {"t23_free_in_wait", case_free_in_wait},
    {"t23_free_at_end", case_free_at_end},
    {"t23_on_wire_at_end", case_on_wire_at_end},
    {"t23_each_frame", case_each_frame},
    {"t23_free_time", case_free_time},
    {"t23_reinstall", case_reinstall},
    {"t23_teardown", case_teardown},
    {"t23_restart_stop", case_restart_stop},
#ifdef PORT_ON_S3
    {"t23_kept_switch", case_kept_switch},
#endif
};
#define NCASES ((int)(sizeof(CASES) / sizeof(CASES[0])))

int main(int argc, char **argv)
{
    if (argc < 2)
    {
        for (int i = 0; i < NCASES; i++) { printf("%s\n", CASES[i].name); }
        return 0;
    }
    for (int i = 0; i < NCASES; i++)
    {
        if (strcmp(argv[1], CASES[i].name) == 0)
        {
            CASES[i].fn();
            printf("%s %s: %d checks, %d failed\n",
#ifdef PORT_ON_S3
                   "S3",
#else
                   "C3",
#endif
                   CASES[i].name, g_checks, g_fails);
            return g_fails ? 1 : 0;
        }
    }
    printf("no case %s\n", argv[1]);
    return 2;
}
