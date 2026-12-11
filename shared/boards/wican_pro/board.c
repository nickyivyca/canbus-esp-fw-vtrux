/*
 * board.c -- wican_pro: MeatPi WiCAN Pro (shared/boards/SPEC.md section 4),
 * behind the B5 interface in board.h.
 *
 * One CAN port: port 0 is the S3's TWAI, TX GPIO2, RX GPIO1, through a
 * TJA1044 whose STB is GPIO38: high is standby, low is normal. No SPI CAN.
 * Offered: the OBD co-processor's reset (GPIO41, NRST, low is reset) and
 * the USB switch's select line (GPIO11, low the CH342F, high the S3).
 * At start-up the board layer drives the USB 5 V output switch's enable
 * (GPIO10) low, so the board never drives the cable's 5 V.
 */
#include <stddef.h>

#include "esp_attr.h"
#include "esp_bit_defs.h"
#include "driver/gpio.h"
#include "soc/soc.h"
#include "soc/gpio_reg.h"

#include "board.h"
#include "board_pins.h"

/* board_can_standby() drives STB with one write to GPIO_OUT1_W1TS_REG or
 * GPIO_OUT1_W1TC_REG, which cover GPIO32-53. */
_Static_assert(CAN_STDBY_GPIO_NUM >= 32 && CAN_STDBY_GPIO_NUM < 54,
               "board_can_standby writes GPIO_OUT1_W1TS/W1TC, GPIO32-53 only");

/* Sets a pin up as a plain output, no pulls, at the level given. The level
 * goes into the output latch first, so the pin never shows the other one. */
static void set_output(gpio_num_t pin, int level)
{
    gpio_set_level(pin, level);
    gpio_config_t c = {
        .pin_bit_mask = 1ULL << pin,
        .mode         = GPIO_MODE_OUTPUT,
        .pull_up_en   = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type    = GPIO_INTR_DISABLE,
    };
    gpio_config(&c);
}

/*
 * The board layer's start-up call (section 4): the USB 5 V output switch
 * off, GPIO10 low, in every image built for wican_pro. A constructor, so it
 * runs before app_main and needs no call from the project; CMakeLists.txt
 * links this file whole, so no image can leave it out.
 */
__attribute__((constructor))
static void board_start_up(void)
{
    set_output((gpio_num_t)USB_5V_OUT_EN_GPIO_NUM, 0);
}

/*
 * The restart path calls these two (shared/can_port C7, shared/restart_guard
 * G3), so IRAM and constants only. No switch: a jump table would be in
 * flash.
 */
int IRAM_ATTR board_can_ports(void)
{
    return 1;
}

board_can_kind_t IRAM_ATTR board_can_kind(int port)
{
    return port == 0 ? BOARD_CAN_TWAI : BOARD_CAN_NONE;
}

esp_err_t board_twai_pins(int port, board_twai_pins_t *out)
{
    if (port != 0 || out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    out->tx = (gpio_num_t)TX_GPIO_NUM;
    out->rx = (gpio_num_t)RX_GPIO_NUM;
    return ESP_OK;
}

esp_err_t board_spi_can(int port, board_spi_can_t *out)
{
    if (port != 0 || out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    return ESP_ERR_NOT_SUPPORTED;
}

esp_err_t board_can_init(int port)
{
    if (port != 0)
    {
        return ESP_ERR_INVALID_ARG;
    }
    /* What upstream WiCAN's app_main does, in its order. */
    gpio_reset_pin(CAN_STDBY_GPIO_NUM);
    gpio_set_direction(CAN_STDBY_GPIO_NUM, GPIO_MODE_OUTPUT);
    gpio_set_level(CAN_STDBY_GPIO_NUM, 1);
    return ESP_OK;
}

/*
 * The restart path calls this with interrupts off, before the real
 * esp_restart_noos() disables the cache: so IRAM, and nothing but the
 * register write. It needs board_can_init() to have made the pin an output;
 * before that the write sets the output latch only.
 */
esp_err_t IRAM_ATTR board_can_standby(int port, bool on)
{
    if (port != 0)
    {
        return ESP_ERR_INVALID_ARG;
    }
    REG_WRITE(on ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG,
              BIT(CAN_STDBY_GPIO_NUM - 32));
    return ESP_OK;
}

/* Offered outputs: each pin set up on its first use, at the level asked
 * for. Setting one up twice does no harm, so two first uses at once need no
 * lock. */
static uint64_t s_ready;

static esp_err_t drive(gpio_num_t pin, int level)
{
    if (!(s_ready & (1ULL << pin)))
    {
        set_output(pin, level);
        s_ready |= 1ULL << pin;
        return ESP_OK;
    }
    return gpio_set_level(pin, level);
}

esp_err_t board_obd_reset(bool hold)
{
    return drive((gpio_num_t)OBD_RESET_PIN, hold ? 0 : 1);
}

esp_err_t board_usb_select(board_usb_t to)
{
    switch (to)
    {
    case BOARD_USB_CH342F: return drive((gpio_num_t)ESP_USB_EN_GPIO_NUM, 0);
    case BOARD_USB_S3:     return drive((gpio_num_t)ESP_USB_EN_GPIO_NUM, 1);
    default:               return ESP_ERR_INVALID_ARG;
    }
}

const char *board_hw_name(void)
{
    return "WiCAN Pro";
}
