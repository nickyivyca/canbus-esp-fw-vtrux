/*
 * fake_c3.c -- the fakes fake_c3.h declares. TEST EQUIPMENT, NOT FOR
 * VEHICLE.
 */
#include "fake_c3.h"

#include <stdarg.h>
#include <stdio.h>

int fake_c3_reg_other;

static void log_c3(const char *fmt, ...)
{
    if (fake_log_n >= FAKE_LOG_MAX) return;
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(fake_log[fake_log_n], sizeof fake_log[0], fmt, ap);
    va_end(ap);
    fake_log_n++;
}

void fake_c3_reset(void)
{
    fake_c3_reg_other = 0;
}

esp_err_t gpio_reset_pin(gpio_num_t gpio)
{
    log_c3("gpio_reset_pin %d", gpio);
    if (gpio < 0 || gpio >= 64) return ESP_ERR_INVALID_ARG;
    fake_gpio_output[gpio] = 0;
    fake_gpio_level[gpio] = -1;
    return ESP_OK;
}

int gpio_get_level(gpio_num_t gpio)
{
    log_c3("gpio_get_level %d", gpio);
    return 1;
}

void fake_c3_reg_write(uint32_t addr, uint32_t val)
{
    int level;
    if (addr == GPIO_OUT_W1TS_REG) {
        log_c3("reg w1ts %x", val);
        level = 1;
    } else if (addr == GPIO_OUT_W1TC_REG) {
        log_c3("reg w1tc %x", val);
        level = 0;
    } else {
        log_c3("reg other %x %x", addr, val);
        fake_c3_reg_other++;
        return;
    }
    for (int pin = 0; pin < 32; pin++)
        if (val & (1u << pin)) fake_gpio_level[pin] = level;
}
