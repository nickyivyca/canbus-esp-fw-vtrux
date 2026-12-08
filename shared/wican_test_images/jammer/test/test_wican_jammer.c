/*
 * test_wican_jammer.c -- the WiCAN jammer app (main/wican_jammer.c) with
 * the real pulse engine (x2_test_images' jam_pulse), the real console file
 * (x2_test_images' console_usj.c) and the real board layer (vtrux/wican_v3
 * from git), on the X2 jammer's host fakes plus fake_c3/. TEST EQUIPMENT,
 * NOT FOR VEHICLE.
 *
 * Checked against wican_test_images SPEC W3 and W12, and the start-up order
 * main/wican_jammer.c and ../README.md give:
 *  - TXD (GPIO0, SPEC W12) driven recessive first: the first two calls are
 *    its level high, then its output on;
 *  - the transceiver's standby line (GPIO6, SPEC W12) set up in standby
 *    after that, and never driven low before it;
 *  - the console, then the engine and line tasks, both on core 0;
 *  - only then the transceiver out of standby (GPIO6 low), once, with
 *    TXD still recessive; the banner after a 300 ms wait;
 *  - a silent boot: no RMT channel and no pulse from the start to 5 s
 *    after the banner, TXD never low;
 *  - every line a whole "JAMMER " line (console_usj.h's prefix);
 *  - the banner: the name and NOT FOR VEHICLE first (SPEC W3), the build
 *    with the whole ELF hash (SPEC W8; sdkconfig's
 *    CONFIG_APP_RETRIEVE_LEN_ELF_SHA, which must be 64), the board, the
 *    pin, twai=never_started, the transceiver, the stops of this build,
 *    the limits;
 *  - the line handling: ID, unknown words, refusals, line ends, an
 *    over-long line, a capped TRAIN on GPIO0 that leaves TXD recessive and
 *    the transceiver out of standby.
 *
 * Built three times (Makefile): both stops, JAM_TEST_STOP_A_ONLY and
 * JAM_TEST_STOP_B_ONLY; the banner's stops= must be each build's.
 */
#include <string.h>

#include "check.h"
#include "console_usj.h"
#include "fake_c3.h"
#include "fake_idf.h"
#include "jam_internal.h"
#include "wican_jammer.h"

void app_main(void);

#define PREFIX "JAMMER "
#define TX_PIN 0        /* SPEC W12: TXD (GPIO0) */
#define STBY_PIN 6      /* SPEC W12: standby (GPIO6), low is normal */
#define NAME "wican_jammer_NOT_FOR_VEHICLE"

#if defined(JAM_TEST_STOP_A_ONLY)
#define STOPS "a_only(b at deadline+2000ms)"
#define BUILD_NAME "test_wican_jammer_a"
#elif defined(JAM_TEST_STOP_B_ONLY)
#define STOPS "b_only"
#define BUILD_NAME "test_wican_jammer_b"
#else
#define STOPS "a+b"
#define BUILD_NAME "test_wican_jammer_ab"
#endif

static int pins_ok(void);

static int check_lines(const char *what)
{
    int lines = 0;
    const char *p = fake_out;
    while (*p) {
        const char *e = strstr(p, "\r\n");
        CHECK(e != NULL, "%s: output ends without a line end: '%s'", what, p);
        if (!e) break;
        CHECK(!strncmp(p, PREFIX, strlen(PREFIX)),
              "%s: a line without the prefix: '%.*s'", what, (int)(e - p), p);
        for (const char *q = p; q < e; q++)
            CHECK(*q != '\r' && *q != '\n', "%s: a bare line end", what);
        lines++;
        p = e + 2;
    }
    return lines;
}

static int has(const char *s)
{
    return strstr(fake_out, s) != NULL;
}

static int count_of(const char *s)
{
    int n = 0;
    for (const char *p = fake_out; (p = strstr(p, s)) != NULL; p++) n++;
    return n;
}

static int log_count(const char *prefix)
{
    int n = 0;
    for (int i = fake_log_find(prefix, 0); i >= 0;
         i = fake_log_find(prefix, i + 1))
        n++;
    return n;
}

static void clear_out(void)
{
    fake_out_n = 0;
    fake_out[0] = 0;
}

static void feed(const char *s)
{
    wjam_feed((const uint8_t *)s, strlen(s));
}

static void run_queued(void)
{
    jam_cmd_t c;
    if (jam_engine_take(&c, 0)) jam_engine_run(&c);
}

static void boot(void)
{
    fake_reset();
    fake_c3_reset();
    strcpy(fake_app_desc.project_name, NAME);
    app_main();
}

static void test_start(void)
{
    boot();
    char want[64];

    /* 1. TXD recessive first: level, then output. */
    snprintf(want, sizeof want, "gpio_set_level %d 1", TX_PIN);
    CHECK(fake_log_n > 0 && !strcmp(fake_log[0], want),
          "the first call is not '%s': '%s'", want, fake_log[0]);
    snprintf(want, sizeof want, "gpio_set_direction %d out", TX_PIN);
    CHECK(fake_log_n > 1 && !strcmp(fake_log[1], want),
          "the second call is not '%s': '%s'", want, fake_log[1]);

    /* 2. The standby line set up in standby, after TXD. */
    snprintf(want, sizeof want, "gpio_set_direction %d out", STBY_PIN);
    int s_out = fake_log_find(want, 0);
    snprintf(want, sizeof want, "gpio_set_level %d 1", STBY_PIN);
    int s_hi = fake_log_find(want, 0);
    CHECK(s_out > 1 && s_hi > 1, "the standby line not set up after TXD "
          "(output %d, high %d)", s_out, s_hi);
    snprintf(want, sizeof want, "gpio_set_level %d 0", STBY_PIN);
    CHECK(fake_log_find(want, 0) < 0, "the standby line driven low by "
          "gpio_set_level");

    /* 3, 4. Console, then the tasks, on core 0. */
    int usb = fake_log_find("usb_install", 0);
    int jam = fake_log_find("task jam", 0);
    int line = fake_log_find("task jam_line", 0);
    CHECK(usb > s_out && usb > s_hi, "console not after the standby set-up "
          "(%d)", usb);
    CHECK(jam > usb && line > jam, "tasks not after the console (%d %d)",
          jam, line);
    CHECK(fake_tasks_n == 2, "%d tasks, not 2", fake_tasks_n);
    for (int i = 0; i < fake_tasks_n; i++)
        CHECK(fake_task_core[i] == 0, "task %s on core %d: the C3 has core 0 "
              "only", fake_task_name[i], fake_task_core[i]);

    /* 5. Out of standby once, after the tasks, before the banner wait. */
    char w1tc[32];
    snprintf(w1tc, sizeof w1tc, "reg w1tc %x", 1u << STBY_PIN);
    int normal = fake_log_find(w1tc, 0);
    int dly = fake_log_find("delay 300", 0);
    CHECK(normal > line, "the transceiver not out of standby after the tasks "
          "(%d, line task %d)", normal, line);
    CHECK(dly > normal, "the banner wait not after leaving standby (%d)",
          dly);
    CHECK(log_count("reg w1tc") == 1 && log_count("reg w1ts") == 0
          && fake_c3_reg_other == 0, "register writes: %d w1tc, %d w1ts, %d "
          "other; want one w1tc", log_count("reg w1tc"),
          log_count("reg w1ts"), fake_c3_reg_other);

    /* A silent boot. */
    snprintf(want, sizeof want, "gpio_set_level %d 0", TX_PIN);
    CHECK(fake_log_find(want, 0) < 0, "TXD driven low at boot");
    CHECK(fake_log_find("rmt_new", 0) < 0, "an RMT channel at boot");
    CHECK(pins_ok(), "pins after boot: TXD %d/%d, standby %d/%d",
          fake_gpio_level[TX_PIN], fake_gpio_output[TX_PIN],
          fake_gpio_level[STBY_PIN], fake_gpio_output[STBY_PIN]);

    /* 6. The banner, after the wait. */
    CHECK(fake_now_us >= 1000000 + 300000, "banner before the wait");
    int n = check_lines("banner");
    CHECK(n == 4, "%d banner lines, not 4", n);
    static const char first[] =
        PREFIX NAME " -- TEST EQUIPMENT, NOT FOR VEHICLE\r\n";
    CHECK(!strncmp(fake_out, first, sizeof first - 1),
          "the banner's first line is not the name line: %.80s", fake_out);
    CHECK(CONFIG_APP_RETRIEVE_LEN_ELF_SHA == 64,
          "sdkconfig's CONFIG_APP_RETRIEVE_LEN_ELF_SHA is %d, not 64: the "
          "banner must name the whole ELF hash", CONFIG_APP_RETRIEVE_LEN_ELF_SHA);
    char build[160];
    snprintf(build, sizeof build,
             PREFIX "build version=2026.11.12.2-1-gabcdef0 elf=%s "
             "idf=v5.4.2\r\n", fake_elf_sha256_hex);
    CHECK(has(build), "banner build line, not '%s'", build);
    CHECK(has(PREFIX "board=wican_v3/OBD tx=GPIO0(CAN port 0) "
              "twai=never_started transceiver=normal stops=" STOPS
              " reset_reason=1 uptime_us="),
          "banner board line: %s", fake_out);
    CHECK(has(PREFIX "limits w_us=12..50 p_us>=4w..20000 ms<=30000 "
              "n<=1000 interval_ms=1..10000\r\n"), "banner limits line");

    /* Still silent 5 s after the banner. */
    vTaskDelay(5000);
    CHECK(fake_wire_pulses == 0 && fake_rmt_transmits == 0,
          "%ld pulses, %d transmits by 5 s after the banner",
          fake_wire_pulses, fake_rmt_transmits);
    CHECK(pins_ok(), "pins 5 s after the banner");
}

static void test_lines(void)
{
    boot();
    clear_out();
    wjam_handle_line("ID");
    CHECK(check_lines("ID") == 4 && has(PREFIX NAME " -- "), "ID banner");
    clear_out();
    wjam_handle_line("  ID extra");
    CHECK(check_lines("ID extra") == 4, "ID with words after");
    clear_out();
    wjam_handle_line("IDX");
    CHECK(has(PREFIX "ERR unknown_command\r\n") && check_lines("IDX") == 1,
          "IDX not unknown: %s", fake_out);
    clear_out();
    wjam_handle_line("FOO 1 2 3");
    CHECK(has(PREFIX "ERR unknown_command\r\n"), "FOO not unknown");
    clear_out();
    wjam_handle_line("TRAIN 20 5000");
    CHECK(has(PREFIX "ERR need_exactly_3_args got=2\r\n"), "refusal line: %s",
          fake_out);
    CHECK(fake_log_find("rmt_new", 0) < 0, "a refusal opened the RMT");

    /* Bytes: '\r' dropped, '\n' ends the line, several lines in one read. */
    clear_out();
    feed("STAT");
    CHECK(fake_out_n == 0, "a part line was handled");
    feed("US\r\nSTATUS\n");
    CHECK(check_lines("feed") == 2, "two STATUS lines, got '%s'", fake_out);
    CHECK(count_of(PREFIX "STATUS idle uptime_us=") == 2 && !has("ERR"),
          "both lines are STATUS: '%s'", fake_out);

    /* An over-long line is cut to 63 characters and handled once; the next
     * line starts clean. */
    clear_out();
    char longl[200];
    memset(longl, 'A', 150);
    strcpy(longl + 150, "\nSTATUS\n");
    feed(longl);
    CHECK(check_lines("long") == 2, "long line: %s", fake_out);
    CHECK(has(PREFIX "ERR unknown_command\r\n" PREFIX "STATUS idle"),
          "long line then STATUS: %s", fake_out);
    /* 63 characters kept: a command at the cut is still read whole. */
    clear_out();
    char edge[80];
    memset(edge, ' ', 57);
    strcpy(edge + 57, "STATUS\n");     /* 63 characters, then '\n' */
    feed(edge);
    CHECK(has(PREFIX "STATUS idle"), "a 63-character line not read whole: "
          "%s", fake_out);

    /* A capped TRAIN, on GPIO0, through the real engine. */
    clear_out();
    feed("TRAIN 20 5000 60000\n");
    run_queued();
    CHECK(has(PREFIX "CAPPED ms 60000 -> 30000\r\n"), "CAPPED line");
    CHECK(has(PREFIX "ACK TRAIN w_us=20 p_us=5000 ms=30000 "), "ACK line");
    CHECK(has(PREFIX "DONE TRAIN "), "DONE line");
    check_lines("train");
    char want[32];
    snprintf(want, sizeof want, "rmt_new %d", TX_PIN);
    CHECK(fake_log_find(want, 0) >= 0, "the RMT not on GPIO%d", TX_PIN);
    CHECK(fake_wire_pulses > 0 && fake_rmt_violations == 0,
          "%ld pulses, %d RMT faults", fake_wire_pulses, fake_rmt_violations);
    CHECK(pins_ok(), "pins after the train");
}

/* TXD driven recessive; the standby line an output, low (normal). */
static int pins_ok(void)
{
    return fake_gpio_level[TX_PIN] == 1 && fake_gpio_output[TX_PIN] == 1
           && fake_gpio_level[STBY_PIN] == 0 && fake_gpio_output[STBY_PIN] == 1;
}

int main(void)
{
    test_start();
    test_lines();
    return check_end(BUILD_NAME);
}
