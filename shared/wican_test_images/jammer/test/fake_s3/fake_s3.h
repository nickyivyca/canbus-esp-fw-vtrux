/*
 * fake_s3.h -- what the wican_pro board layer and the Pro's console
 * (../../main/console_uart.c) call beyond the X2 jammer's fakes
 * (../../../../x2_test_images/jammer/test/fake/fake_idf.h, used by path,
 * unchanged). TEST EQUIPMENT, NOT FOR VEHICLE.
 *
 *  - gpio_reset_pin(): logged "gpio_reset_pin <pin>"; the pin's output is
 *    off and its level unknown (-1) afterwards, as after a real reset;
 *  - REG_WRITE() on the ESP32-S3's four GPIO output set and clear
 *    registers (ESP-IDF v5.4.2 soc/esp32s3 gpio_reg.h and reg_base.h):
 *    logged "reg w1ts <mask hex>" and "reg w1tc <mask hex>" for GPIO0-31,
 *    "reg out1_w1ts <mask hex>" and "reg out1_w1tc <mask hex>" for
 *    GPIO32-53 (bit n is GPIO 32+n); each pin in the mask takes level 1 or
 *    0 in fake_gpio_level. Any other register is logged "reg other ..."
 *    and counted in fake_s3_reg_other;
 *  - the UART driver's four calls the console makes: the install logged
 *    "uart_install <port>", the configuration "uart_config <port> <baud>
 *    <data bits> <parity> <stop bits> <flow>", the writes appended to the
 *    X2 fakes' fake_out (as the USB Serial/JTAG fake does). The reads take
 *    bytes the test put in with fake_s3_uart_in(), as ESP-IDF's
 *    uart_read_bytes() does: it returns only when it has all the bytes
 *    asked for, or when its wait ends. A read that asks for more bytes than
 *    are there, with no end to its wait (portMAX_DELAY), would block for
 *    ever: the fake counts it in fake_s3_uart_blocked and returns 0.
 *    uart_get_buffered_data_len() gives the bytes there. A write or read on
 *    another port than 0 is logged "uart_other <port>" and counted in
 *    fake_s3_uart_other.
 *
 * Every entry goes into the X2 fakes' call log, fake_log, in call order.
 * fake_reset() clears that log; fake_s3_reset() clears the rest here.
 */
#ifndef FAKE_S3_H
#define FAKE_S3_H

#include <stdint.h>

#include "fake_idf.h"

esp_err_t gpio_reset_pin(gpio_num_t gpio);

#define DR_REG_GPIO_BASE        0x60004000u
#define GPIO_OUT_W1TS_REG       (DR_REG_GPIO_BASE + 0x8u)
#define GPIO_OUT_W1TC_REG       (DR_REG_GPIO_BASE + 0xcu)
#define GPIO_OUT1_W1TS_REG      (DR_REG_GPIO_BASE + 0x14u)
#define GPIO_OUT1_W1TC_REG      (DR_REG_GPIO_BASE + 0x18u)

void fake_s3_reg_write(uint32_t addr, uint32_t val);
#define REG_WRITE(addr, val)    fake_s3_reg_write((uint32_t)(addr), (uint32_t)(val))

/* ---- driver/uart.h ---- */
typedef int uart_port_t;
#define UART_NUM_0 0
typedef enum { UART_DATA_8_BITS = 3 } uart_word_length_t;
typedef enum { UART_PARITY_DISABLE = 0 } uart_parity_t;
typedef enum { UART_STOP_BITS_1 = 1 } uart_stop_bits_t;
typedef enum { UART_HW_FLOWCTRL_DISABLE = 0 } uart_hw_flowcontrol_t;
typedef enum { UART_SCLK_DEFAULT = 1 } uart_sclk_t;
typedef struct {
    int baud_rate;
    uart_word_length_t data_bits;
    uart_parity_t parity;
    uart_stop_bits_t stop_bits;
    uart_hw_flowcontrol_t flow_ctrl;
    uint8_t rx_flow_ctrl_thresh;
    uart_sclk_t source_clk;
} uart_config_t;
esp_err_t uart_driver_install(uart_port_t port, int rx_buffer_size,
                              int tx_buffer_size, int queue_size,
                              QueueHandle_t *queue, int intr_alloc_flags);
esp_err_t uart_param_config(uart_port_t port, const uart_config_t *c);
int uart_write_bytes(uart_port_t port, const void *src, size_t size);
int uart_read_bytes(uart_port_t port, void *buf, uint32_t length,
                    TickType_t ticks_to_wait);
esp_err_t uart_get_buffered_data_len(uart_port_t port, size_t *size);

/* Bytes arriving on UART0 from the host. */
void fake_s3_uart_in(const char *s);

extern int fake_s3_reg_other;
extern int fake_s3_uart_other;
extern int fake_s3_uart_blocked;

void fake_s3_reset(void);

#endif
