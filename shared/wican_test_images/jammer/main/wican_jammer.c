/*
 * wican_jammer.c -- the WiCAN jammer. TEST EQUIPMENT, NOT FOR VEHICLE
 * (wican_test_images SPEC W3, W12).
 *
 * Puts short dominant pulses on the WiCAN's CAN port by driving its
 * transceiver's TXD from the RMT (x2_test_images' jam_pulse, unchanged,
 * SPEC W11), so a bench can drive another node on that segment into
 * bus-off. It never sends a CAN frame: the TWAI driver is not in the image,
 * so the controller is never started.
 *
 * Start-up order (SPEC W12):
 *  1. TXD driven recessive, first, before anything that can take time;
 *  2. the transceiver's standby line set up, in standby (board_can_init);
 *  3. the console on the USB Serial/JTAG port (the X2 jammer's
 *     console_usj.c, unchanged);
 *  4. the pulse engine and the line task, both on core 0: the C3 has one;
 *  5. only then the transceiver out of standby, with TXD recessive, so the
 *     image boots silent;
 *  6. the banner, last.
 *
 * The image mounts no file system and opens no NVS, and writes no flash
 * (SPEC W10): the WiCAN's settings survive it.
 *
 * The board's port comes from the board layer (vtrux/wican_v3, board.h);
 * no pin is named here.
 */
#include <string.h>

#include "board.h"
#include "esp_app_desc.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

#include "console_usj.h"
#include "jam_pulse.h"
#include "wican_jammer.h"

#define JAM_CORE      0     /* the ESP32-C3 has one core */
#define JAM_PRIORITY  10
#define LINE_PRIORITY 5

static gpio_num_t s_tx = GPIO_NUM_NC;
static esp_err_t s_stby_err = ESP_FAIL;     /* taking it out of standby */
static char s_buf[WJAM_LINE_MAX];
static size_t s_len;

static void on_reply(const char *line, void *ctx)
{
    (void)ctx;
    jcon_line(line);
}

void wjam_banner(void)
{
    const esp_app_desc_t *d = esp_app_get_description();
    char elf[65];
    esp_app_get_elf_sha256(elf, sizeof elf);
    jcon_linef("%s -- TEST EQUIPMENT, NOT FOR VEHICLE", d->project_name);
    jcon_linef("build version=%s elf=%s idf=%s", d->version, elf, d->idf_ver);
    jcon_linef("board=wican_v3/%s tx=GPIO%d(CAN port %d) twai=never_started "
               "transceiver=%s stops=%s reset_reason=%d uptime_us=%lld",
               board_hw_name(), (int)s_tx, WJAM_CAN_PORT,
               s_stby_err == ESP_OK ? "normal" : "standby_failed",
               jam_stops_text(), (int)esp_reset_reason(),
               (long long)esp_timer_get_time());
    char lim[JAM_REPLY_MAX];
    jam_limits_text(lim, sizeof lim);
    jcon_line(lim);
}

void wjam_handle_line(const char *line)
{
    const char *s = line;
    while (*s == ' ' || *s == '\t') s++;
    if (!strncmp(s, "ID", 2) && (s[2] == 0 || s[2] == ' ' || s[2] == '\t')) {
        wjam_banner();
        return;
    }
    if (jam_line(line) == JAM_LINE_NOT_MINE) jcon_line("ERR unknown_command");
}

void wjam_feed(const uint8_t *buf, size_t n)
{
    for (size_t i = 0; i < n; i++) {
        char ch = (char)buf[i];
        if (ch == '\r') continue;
        if (ch == '\n') {
            s_buf[s_len] = 0;
            wjam_handle_line(s_buf);
            s_len = 0;
        } else if (s_len < sizeof s_buf - 1) {
            s_buf[s_len++] = ch;
        }
    }
}

static void line_task(void *arg)
{
    (void)arg;
    uint8_t buf[64];
    for (;;) {
        int n = jcon_read(buf, sizeof buf, portMAX_DELAY);
        if (n > 0) wjam_feed(buf, (size_t)n);
    }
}

void app_main(void)
{
    board_twai_pins_t can;
    ESP_ERROR_CHECK(board_twai_pins(WJAM_CAN_PORT, &can));
    s_tx = can.tx;
    jam_drive_recessive(s_tx);      /* first */

    ESP_ERROR_CHECK(board_can_init(WJAM_CAN_PORT));     /* in standby */

    ESP_ERROR_CHECK(jcon_init());

    jam_config_t jc;
    memset(&jc, 0, sizeof jc);
    jc.tx_gpio = s_tx;
    jc.reply = on_reply;
    jc.ctx = NULL;
    jc.core = JAM_CORE;
    jc.priority = JAM_PRIORITY;
    ESP_ERROR_CHECK(jam_init(&jc));
    xTaskCreatePinnedToCore(line_task, "jam_line", 4096, NULL, LINE_PRIORITY,
                            NULL, JAM_CORE);

    /* TXD is recessive: leaving standby puts nothing on the bus. */
    s_stby_err = board_can_standby(WJAM_CAN_PORT, false);

    vTaskDelay(pdMS_TO_TICKS(300));
    wjam_banner();
}
