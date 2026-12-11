/*
 * test_wican_jammer.c -- the WiCAN jammer app (main/wican_jammer.c) with
 * the real pulse engine (x2_test_images' jam_pulse), the board's real
 * console file and the board's real layer from git, on the X2 jammer's host
 * fakes plus the board's own fakes. TEST EQUIPMENT, NOT FOR VEHICLE.
 *
 * Built for each board (SPEC W1; Makefile WJAM_BOARD):
 *  - wican_v3, the WiCAN OBD: main/wjam_board_wican_v3.c, x2_test_images'
 *    console_usj.c, vtrux/wican_v3, fake_c3/;
 *  - wican_pro, the WiCAN Pro (WJAM_TEST_BOARD_PRO): wjam_board_wican_pro.c,
 *    main/console_uart.c, vtrux/wican_pro, fake_s3/.
 *
 * Checked against wican_test_images SPEC W3 and W12, and the start-up order
 * main/wican_jammer.c and ../README.md give, with the spec's pins (OBD:
 * TXD GPIO0, standby GPIO6; Pro: TXD GPIO2, standby GPIO38, co-processor
 * reset GPIO41, USB 5 V output switch GPIO10, USB switch GPIO11):
 *  - TXD driven recessive first: the first two calls are its level high,
 *    then its output on;
 *  - the Pro: GPIO10 an output, low, before app_main (the board layer's
 *    start-up call), and never driven high; the co-processor held in reset
 *    (GPIO41 low, an output) right after TXD, before the standby line, and
 *    never let run; the USB switch (GPIO11) never touched;
 *  - the transceiver's standby line set up in standby after that, and
 *    never driven low before it;
 *  - the console (the Pro: UART0 at 115200 8N1, no flow control), then the
 *    engine and line tasks, both on core 0;
 *  - only then the transceiver out of standby (the standby line low, by
 *    one clear write to the board's register), once, with TXD still
 *    recessive; the banner after a 300 ms wait;
 *  - a silent boot: no RMT channel and no pulse from the start to 5 s
 *    after the banner, TXD never low;
 *  - every line a whole "JAMMER " line (console_usj.h's prefix);
 *  - the banner: the name and NOT FOR VEHICLE first (SPEC W3), the build
 *    with the whole ELF hash (SPEC W8; sdkconfig's
 *    CONFIG_APP_RETRIEVE_LEN_ELF_SHA, which must be 64), the board, the
 *    pin, twai=never_started, the transceiver, the stops of this build,
 *    the limits;
 *  - the line handling: ID, unknown words, refusals, line ends, an
 *    over-long line, a capped TRAIN on TXD that leaves TXD recessive and
 *    the transceiver out of standby.
 *
 * Built three times per board (Makefile): both stops, JAM_TEST_STOP_A_ONLY
 * and JAM_TEST_STOP_B_ONLY; the banner's stops= must be each build's.
 */
#include <string.h>

#include "check.h"
#include "console_usj.h"
#include "fake_idf.h"
#include "jam_internal.h"
#include "wican_jammer.h"

void app_main(void);

#define PREFIX "JAMMER "

#if defined(WJAM_TEST_BOARD_PRO)
#include "fake_s3.h"
#define BOARD_TAG "wican_pro"
#define TX_PIN 2        /* SPEC W12: TXD (GPIO2) */
#define STBY_PIN 38     /* SPEC W12: standby (GPIO38), low is normal */
#define RESET_PIN 41    /* SPEC W12: the co-processor's reset, low holds */
#define USB5V_PIN 10    /* SPEC W12: the USB 5 V output switch, low is off */
#define USBSEL_PIN 11   /* SPEC W12: the USB switch, never set */
#define NAME "wican_pro_jam_NOT_FOR_VEHICLE"
#define BOARD_LINE "board=wican_pro/WiCAN Pro tx=GPIO2(CAN port 0) "
#define CONSOLE_INSTALL "uart_install 0"
/* GPIO38 is bit 6 of the S3's second output register pair. */
#define STBY_CLEAR "reg out1_w1tc"
#define STBY_SET "reg out1_w1ts"
#define STBY_MASK (1u << (STBY_PIN - 32))
#define OTHER_REGS "reg w1t"
#define board_fake_reset fake_s3_reset
#define board_reg_other fake_s3_reg_other
#else
#include "fake_c3.h"
#define BOARD_TAG "wican_v3"
#define TX_PIN 0        /* SPEC W12: TXD (GPIO0) */
#define STBY_PIN 6      /* SPEC W12: standby (GPIO6), low is normal */
#define NAME "wican_jammer_NOT_FOR_VEHICLE"
#define BOARD_LINE "board=wican_v3/OBD tx=GPIO0(CAN port 0) "
#define CONSOLE_INSTALL "usb_install"
#define STBY_CLEAR "reg w1tc"
#define STBY_SET "reg w1ts"
#define STBY_MASK (1u << STBY_PIN)
#define OTHER_REGS "reg out1"
#define board_fake_reset fake_c3_reset
#define board_reg_other fake_c3_reg_other
#endif

#if defined(JAM_TEST_STOP_A_ONLY)
#define STOPS "a_only(b at deadline+2000ms)"
#define BUILD_NAME "test_wican_jammer_a (" BOARD_TAG ")"
#elif defined(JAM_TEST_STOP_B_ONLY)
#define STOPS "b_only"
#define BUILD_NAME "test_wican_jammer_b (" BOARD_TAG ")"
#else
#define STOPS "a+b"
#define BUILD_NAME "test_wican_jammer_ab (" BOARD_TAG ")"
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
    board_fake_reset();
    strcpy(fake_app_desc.project_name, NAME);
    app_main();
}

#if defined(WJAM_TEST_BOARD_PRO)
/* Before app_main: the board layer's start-up call, a constructor, has run
 * by the time main() starts, and its calls are the first in the log. */
static void test_before_app(void)
{
    char want[64];
    snprintf(want, sizeof want, "gpio_set_level %d 0", USB5V_PIN);
    CHECK(fake_log_n > 0 && !strcmp(fake_log[0], want),
          "the first call before app_main is not '%s': '%s'", want,
          fake_log_n > 0 ? fake_log[0] : "(none)");
    snprintf(want, sizeof want, "gpio_config %d out", USB5V_PIN);
    CHECK(fake_log_n > 1 && !strcmp(fake_log[1], want),
          "the second call before app_main is not '%s': '%s'", want,
          fake_log_n > 1 ? fake_log[1] : "(none)");
    CHECK(fake_log_n == 2, "%d calls before app_main, not 2", fake_log_n);
    CHECK(fake_gpio_level[USB5V_PIN] == 0 && fake_gpio_output[USB5V_PIN] == 1,
          "GPIO10 before app_main: level %d output %d, not low and an output",
          fake_gpio_level[USB5V_PIN], fake_gpio_output[USB5V_PIN]);
}

/* The Pro's pins the image must never move: GPIO10 never high, GPIO41
 * never let run, GPIO11 never touched. */
static void pro_pins_never(const char *when)
{
    char want[64];
    snprintf(want, sizeof want, "gpio_set_level %d 1", USB5V_PIN);
    CHECK(fake_log_find(want, 0) < 0, "%s: GPIO10 driven high", when);
    snprintf(want, sizeof want, "gpio_set_level %d 1", RESET_PIN);
    CHECK(fake_log_find(want, 0) < 0, "%s: the co-processor let run", when);
    CHECK(fake_gpio_level[RESET_PIN] == 0 && fake_gpio_output[RESET_PIN] == 1,
          "%s: GPIO41 level %d output %d, not held low", when,
          fake_gpio_level[RESET_PIN], fake_gpio_output[RESET_PIN]);
    for (int i = 0; i < fake_log_n; i++) {
        int pin;
        char rest[48];
        if (sscanf(fake_log[i], "gpio_%47s %d", rest, &pin) == 2)
            CHECK(pin != USBSEL_PIN, "%s: the USB switch touched: '%s'",
                  when, fake_log[i]);
    }
    CHECK(fake_gpio_output[USBSEL_PIN] == 0, "%s: GPIO11 an output", when);
    CHECK(fake_s3_uart_other == 0, "%s: a UART other than UART0", when);
}
#endif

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

#if defined(WJAM_TEST_BOARD_PRO)
    /* 2. The Pro: the co-processor held in reset right after TXD's three
     * calls (jam_drive_recessive: level, output, level again), level
     * first, then output. */
    snprintf(want, sizeof want, "gpio_set_level %d 1", TX_PIN);
    CHECK(fake_log_n > 2 && !strcmp(fake_log[2], want),
          "the third call is not '%s': '%s'", want, fake_log[2]);
    snprintf(want, sizeof want, "gpio_set_level %d 0", RESET_PIN);
    CHECK(fake_log_n > 3 && !strcmp(fake_log[3], want),
          "the fourth call is not '%s': '%s'", want, fake_log[3]);
    snprintf(want, sizeof want, "gpio_config %d out", RESET_PIN);
    CHECK(fake_log_n > 4 && !strcmp(fake_log[4], want),
          "the fifth call is not '%s': '%s'", want, fake_log[4]);
    const int first_std = 5;
#else
    const int first_std = 2;
#endif

    /* 3. The standby line set up in standby, after TXD (and on the Pro,
     * after the co-processor's reset). */
    snprintf(want, sizeof want, "gpio_set_direction %d out", STBY_PIN);
    int s_out = fake_log_find(want, 0);
    snprintf(want, sizeof want, "gpio_set_level %d 1", STBY_PIN);
    int s_hi = fake_log_find(want, 0);
    CHECK(s_out >= first_std && s_hi >= first_std, "the standby line not set "
          "up after the board's first steps (output %d, high %d)", s_out, s_hi);
    snprintf(want, sizeof want, "gpio_set_level %d 0", STBY_PIN);
    CHECK(fake_log_find(want, 0) < 0, "the standby line driven low by "
          "gpio_set_level");

    /* 4, 5. Console, then the tasks, on core 0. */
    int usb = fake_log_find(CONSOLE_INSTALL, 0);
#if defined(WJAM_TEST_BOARD_PRO)
    /* UART0 at 115200, 8 data bits, no parity, 1 stop bit, no flow
     * control (fake_s3.h's numbers), set before the install. */
    int ucfg = fake_log_find("uart_config 0 115200 3 0 1 0", 0);
    CHECK(ucfg >= 0 && ucfg < usb, "UART0 not configured 115200 8N1 before "
          "its install (%d, install %d)", ucfg, usb);
    CHECK(log_count("uart_config") == 1 && log_count("uart_install") == 1,
          "%d UART configurations, %d installs; want one each",
          log_count("uart_config"), log_count("uart_install"));
#endif
    int jam = fake_log_find("task jam", 0);
    int line = fake_log_find("task jam_line", 0);
    CHECK(usb > s_out && usb > s_hi, "console not after the standby set-up "
          "(%d)", usb);
    CHECK(jam > usb && line > jam, "tasks not after the console (%d %d)",
          jam, line);
    CHECK(fake_tasks_n == 2, "%d tasks, not 2", fake_tasks_n);
    for (int i = 0; i < fake_tasks_n; i++)
        CHECK(fake_task_core[i] == 0, "task %s on core %d: the jammer's "
              "tasks are on core 0 (the C3 has no other)", fake_task_name[i],
              fake_task_core[i]);

    /* 6. Out of standby once, after the tasks, before the banner wait. */
    char w1tc[32];
    snprintf(w1tc, sizeof w1tc, STBY_CLEAR " %x", STBY_MASK);
    int normal = fake_log_find(w1tc, 0);
    int dly = fake_log_find("delay 300", 0);
    CHECK(normal > line, "the transceiver not out of standby after the tasks "
          "(%d, line task %d)", normal, line);
    CHECK(dly > normal, "the banner wait not after leaving standby (%d)",
          dly);
    CHECK(log_count(STBY_CLEAR) == 1 && log_count(STBY_SET) == 0
          && log_count(OTHER_REGS) == 0 && board_reg_other == 0,
          "register writes: %d '" STBY_CLEAR "', %d '" STBY_SET "', %d '"
          OTHER_REGS "', %d other; want one '" STBY_CLEAR "'",
          log_count(STBY_CLEAR), log_count(STBY_SET), log_count(OTHER_REGS),
          board_reg_other);
#if defined(WJAM_TEST_BOARD_PRO)
    pro_pins_never("boot");
#endif

    /* A silent boot. */
    snprintf(want, sizeof want, "gpio_set_level %d 0", TX_PIN);
    CHECK(fake_log_find(want, 0) < 0, "TXD driven low at boot");
    CHECK(fake_log_find("rmt_new", 0) < 0, "an RMT channel at boot");
    CHECK(pins_ok(), "pins after boot: TXD %d/%d, standby %d/%d",
          fake_gpio_level[TX_PIN], fake_gpio_output[TX_PIN],
          fake_gpio_level[STBY_PIN], fake_gpio_output[STBY_PIN]);

    /* 7. The banner, after the wait. */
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
    CHECK(has(PREFIX BOARD_LINE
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
#if defined(WJAM_TEST_BOARD_PRO)
    pro_pins_never("5 s after the banner");
#endif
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

    /* The console: a line end inside the text never starts a line without
     * the prefix (console_usj.h), on each board's console file. */
    clear_out();
    jcon_line("one\ntwo\rthree");
    CHECK(!strcmp(fake_out, PREFIX "one two three\r\n"),
          "a line end inside the text: '%s'", fake_out);
    CHECK(check_lines("inner line end") == 1, "inner line end: %s", fake_out);

#if defined(WJAM_TEST_BOARD_PRO)
    /* The Pro's console read (the line task's jcon_read, no end to its
     * wait): a short line comes back at once, whole, and never waits for a
     * full buffer, as ESP-IDF's uart_read_bytes() would (fake_s3.h); more
     * than the buffer comes back in buffer-sized parts. Found at the Pro's
     * first boot, 2026-12-11: no command was answered. */
    {
        uint8_t rb[64];
        fake_s3_uart_in("ID\n");
        int got = jcon_read(rb, sizeof rb, portMAX_DELAY);
        CHECK(got == 3 && !memcmp(rb, "ID\n", 3) && fake_s3_uart_blocked == 0,
              "a 3-byte line read as %d bytes, %d reads blocked", got,
              fake_s3_uart_blocked);
        char big[101];
        memset(big, 'x', 100);
        big[100] = 0;
        fake_s3_uart_in(big);
        int a = jcon_read(rb, sizeof rb, portMAX_DELAY);
        int b = jcon_read(rb, sizeof rb, portMAX_DELAY);
        CHECK(a == 64 && b == 36 && fake_s3_uart_blocked == 0,
              "100 bytes read as %d then %d, %d reads blocked", a, b,
              fake_s3_uart_blocked);
    }
#endif

    /* A capped TRAIN, on TXD, through the real engine. */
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
#if defined(WJAM_TEST_BOARD_PRO)
    test_before_app();      /* first: nothing else may log before it */
#endif
    test_start();
    test_lines();
    return check_end(BUILD_NAME);
}
