/*
 * console_uart.c -- the WiCAN Pro jammer's console on UART0, which the
 * board's USB-C connector reaches through its CH342F bridge while the USB
 * switch is on its default side (wican_test_images SPEC W12; shared/boards
 * section 4). TEST EQUIPMENT, NOT FOR VEHICLE (SPEC W3).
 *
 * The interface is the X2 jammer's console_usj.h, unchanged (jcon_*), so
 * wican_jammer.c is the same on both boards, and so are the lines: each one
 * CONSOLE_PREFIX, the text, "\r\n", written whole under a lock, text past
 * the line's room cut, a line end inside the text made a space. jcon_line()
 * is console_usj.c's, with the UART's write in place of the USB
 * Serial/JTAG's. ESP-IDF's console is off (sdkconfig.defaults.wican_pro),
 * so after the ROM's boot output UART0 carries only these lines.
 *
 * UART0 keeps the pins the ROM gave it (the CH342F's), so no pin is named
 * here. The image never calls board_usb_select().
 */
#include "console_usj.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "driver/uart.h"
#include "freertos/semphr.h"

#define JCON_UART UART_NUM_0
#define JCON_BAUD 115200    /* the ROM's own rate on UART0 */

static SemaphoreHandle_t s_lock;

esp_err_t jcon_init(void)
{
    s_lock = xSemaphoreCreateMutex();
    if (!s_lock) return ESP_ERR_NO_MEM;
    uart_config_t c;
    memset(&c, 0, sizeof c);
    c.baud_rate = JCON_BAUD;
    c.data_bits = UART_DATA_8_BITS;
    c.parity = UART_PARITY_DISABLE;
    c.stop_bits = UART_STOP_BITS_1;
    c.flow_ctrl = UART_HW_FLOWCTRL_DISABLE;
    c.source_clk = UART_SCLK_DEFAULT;
    esp_err_t e = uart_param_config(JCON_UART, &c);
    if (e != ESP_OK) return e;
    return uart_driver_install(JCON_UART, 512, 2048, 0, NULL, 0);
}

void jcon_line(const char *text)
{
    char line[CONSOLE_LINE_MAX];
    const size_t room = sizeof line - 2;    /* "\r\n" */
    size_t n = strlen(CONSOLE_PREFIX);
    memcpy(line, CONSOLE_PREFIX, n);
    size_t t = strlen(text);
    if (t > room - n) t = room - n;
    for (size_t i = 0; i < t; i++) {
        char ch = text[i];
        /* A line end inside the text would start a line without the
         * prefix. */
        line[n++] = (ch == '\r' || ch == '\n') ? ' ' : ch;
    }
    line[n++] = '\r';
    line[n++] = '\n';
    if (!s_lock) return;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    /* The UART drains at its baud rate whether the host reads or not, so
     * a full buffer waits at most its own length at 115200 baud. */
    uart_write_bytes(JCON_UART, line, n);
    xSemaphoreGive(s_lock);
}

void jcon_linef(const char *fmt, ...)
{
    char text[CONSOLE_LINE_MAX];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(text, sizeof text, fmt, ap);
    va_end(ap);
    jcon_line(text);
}

/* As the USB Serial/JTAG read: whatever has come, up to n bytes, once at
 * least one has. uart_read_bytes() waits until it has all the bytes asked
 * for (or the wait ends), so it is asked for one byte, waiting, and then
 * for what is already buffered, not waiting (found at the Pro's first boot,
 * 2026-12-11: a 64-byte read never returned on a 3-byte line). */
int jcon_read(uint8_t *buf, size_t n, TickType_t wait)
{
    if (n == 0) return 0;
    int got = uart_read_bytes(JCON_UART, buf, 1, wait);
    if (got <= 0) return got;
    size_t more = 0;
    if (uart_get_buffered_data_len(JCON_UART, &more) != ESP_OK) return got;
    if (more > n - 1) more = n - 1;
    if (more > 0) {
        int m = uart_read_bytes(JCON_UART, buf + 1, (uint32_t)more, 0);
        if (m > 0) got += m;
    }
    return got;
}
