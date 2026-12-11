/*
 * fake_s3.c -- the fakes fake_s3.h declares. TEST EQUIPMENT, NOT FOR
 * VEHICLE.
 */
#include "fake_s3.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

int fake_s3_reg_other;
int fake_s3_uart_other;
int fake_s3_uart_blocked;

static char s_in[256];
static size_t s_in_n;

static void log_s3(const char *fmt, ...)
{
    if (fake_log_n >= FAKE_LOG_MAX) return;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(fake_log[fake_log_n], sizeof fake_log[0], fmt, ap);
    va_end(ap);
    fake_log_n++;
}

void fake_s3_reset(void)
{
    fake_s3_reg_other = 0;
    fake_s3_uart_other = 0;
    fake_s3_uart_blocked = 0;
    s_in_n = 0;
}

void fake_s3_uart_in(const char *s)
{
    size_t n = strlen(s);
    if (n > sizeof s_in - s_in_n) n = sizeof s_in - s_in_n;
    memcpy(s_in + s_in_n, s, n);
    s_in_n += n;
}

esp_err_t uart_get_buffered_data_len(uart_port_t port, size_t *size)
{
    if (port != UART_NUM_0 || !size) {
        log_s3("uart_other %d", port);
        fake_s3_uart_other++;
        return ESP_ERR_INVALID_ARG;
    }
    *size = s_in_n;
    return ESP_OK;
}

esp_err_t gpio_reset_pin(gpio_num_t gpio)
{
    log_s3("gpio_reset_pin %d", gpio);
    if (gpio < 0 || gpio >= 64) return ESP_ERR_INVALID_ARG;
    fake_gpio_output[gpio] = 0;
    fake_gpio_level[gpio] = -1;
    return ESP_OK;
}

void fake_s3_reg_write(uint32_t addr, uint32_t val)
{
    int level, base;
    const char *name;
    if (addr == GPIO_OUT_W1TS_REG) {
        name = "w1ts"; level = 1; base = 0;
    } else if (addr == GPIO_OUT_W1TC_REG) {
        name = "w1tc"; level = 0; base = 0;
    } else if (addr == GPIO_OUT1_W1TS_REG) {
        name = "out1_w1ts"; level = 1; base = 32;
    } else if (addr == GPIO_OUT1_W1TC_REG) {
        name = "out1_w1tc"; level = 0; base = 32;
    } else {
        log_s3("reg other %x %x", addr, val);
        fake_s3_reg_other++;
        return;
    }
    log_s3("reg %s %x", name, val);
    for (int bit = 0; bit < 32 && base + bit < 64; bit++)
        if (val & (1u << bit)) fake_gpio_level[base + bit] = level;
}

esp_err_t uart_driver_install(uart_port_t port, int rx_buffer_size,
                              int tx_buffer_size, int queue_size,
                              QueueHandle_t *queue, int intr_alloc_flags)
{
    (void)rx_buffer_size;
    (void)tx_buffer_size;
    (void)queue_size;
    (void)queue;
    (void)intr_alloc_flags;
    log_s3("uart_install %d", port);
    return ESP_OK;
}

esp_err_t uart_param_config(uart_port_t port, const uart_config_t *c)
{
    if (!c) return ESP_ERR_INVALID_ARG;
    log_s3("uart_config %d %d %d %d %d %d", port, c->baud_rate,
           (int)c->data_bits, (int)c->parity, (int)c->stop_bits,
           (int)c->flow_ctrl);
    return ESP_OK;
}

int uart_write_bytes(uart_port_t port, const void *src, size_t size)
{
    if (port != UART_NUM_0) {
        log_s3("uart_other %d", port);
        fake_s3_uart_other++;
        return -1;
    }
    if (fake_out_n + size >= FAKE_OUT_MAX) size = FAKE_OUT_MAX - 1 - fake_out_n;
    memcpy(fake_out + fake_out_n, src, size);
    fake_out_n += size;
    fake_out[fake_out_n] = 0;
    return (int)size;
}

int uart_read_bytes(uart_port_t port, void *buf, uint32_t length,
                    TickType_t ticks_to_wait)
{
    if (port != UART_NUM_0) {
        log_s3("uart_other %d", port);
        fake_s3_uart_other++;
        return -1;
    }
    size_t n = length;
    if (n > s_in_n) {
        /* Not all there: ESP-IDF waits for the rest until the wait ends. */
        if (ticks_to_wait == portMAX_DELAY) {
            fake_s3_uart_blocked++;
            return 0;
        }
        n = s_in_n;
    }
    memcpy(buf, s_in, n);
    memmove(s_in, s_in + n, s_in_n - n);
    s_in_n -= n;
    return (int)n;
}
