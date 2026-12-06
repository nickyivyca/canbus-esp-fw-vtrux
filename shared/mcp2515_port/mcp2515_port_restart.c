/*
 * vtrux/mcp2515_port M12: the restart stop, for the restart path only
 * (can_port C7, shared/restart_guard G3), with interrupts already off.
 *
 * WHY (VALIDATION.md M12; the user, 2026-12-02). Frames in the chip's
 * transmit buffers at a restart keep retrying until the next bring-up resets
 * the chip. A charger that returns in that time could receive a stale
 * command and be wrongly enabled. CANCTRL ABAT clears every pending TXREQ; a
 * frame already on the wire completes, or fails and is not retried
 * (DS20001801J p16 s3.6 note 1). The
 * chip stays in its mode, so in normal mode it still acknowledges through
 * the restart (charge-interposer spec 2.3). The next bring-up's SPI reset
 * clears ABAT (M3).
 *
 * THE OTHER CORE FIRST. On the S3 the guard's caller turns interrupts off on
 * its own core only, and the project's loop on the other core may be inside
 * an SPI transaction. So the stop stalls that core, unless it is stalled
 * already, as twai_port T12 does (user, 2026-11-27), without a reset (user,
 * 2026-12-01), and does not start it again. A second esp_cpu_stall() on a
 * stalled core is not a no-op (twai_port_ll_esp32s3.c, THE SECOND CORE), so
 * the stall code is read first; core_stalled() is that file's.
 *
 * NOT THROUGH THE ESP-IDF SPI DRIVER, which takes locks and queues. The
 * pins are bit-banged at register level. The stop takes them from the SPI
 * peripheral through the GPIO matrix and the IO MUX: CS first, with its
 * output level set high before the pad switches, so CS goes high at once
 * and ends any transaction in progress; the chip discards a partly sent
 * instruction when CS goes high (Table 12-1's notes). Whatever the
 * peripheral still clocks out no longer reaches the pins. SCK idles low,
 * mode 0; MISO is read from GPIO_IN, its input left routed as it was.
 * Bit-banging works the same with the port on SPI3 through the GPIO matrix
 * or on SPI2's own IO MUX pins (shared/boards x2).
 *
 * BOUNDED BY CONSTRUCTION. Three instructions, 9 bytes, at 1 us per half
 * bit: about 150 us. Nothing waits for the chip or the bus, so the stop
 * cannot exceed M12's 1 ms.
 *
 * IRAM, AND NOTHING THAT NEEDS THE CACHE: ROM calls (esp_rom_delay_us, the
 * GPIO matrix and pad calls, the CPU frequency), inline register access, the
 * pins in DRAM, and no switch or table, which would be in flash.
 */
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "sdkconfig.h"
#include "esp_attr.h"
#include "esp_err.h"
#include "esp_cpu.h"
#include "esp_rom_gpio.h"
#include "esp_rom_sys.h"
#include "soc/soc.h"
#include "soc/soc_caps.h"
#include "soc/gpio_reg.h"
#include "soc/gpio_sig_map.h"
#include "soc/io_mux_reg.h"
#if CONFIG_IDF_TARGET_ESP32S3
#include "soc/rtc_cntl_reg.h"
#endif

#include "can_port.h"
#include "mcp2515_port.h"
#include "mcp2515_port_priv.h"

#if SOC_CPU_CORES_NUM > 1 && !CONFIG_IDF_TARGET_ESP32S3
#define STOP_SUPPORTED 0    /* two cores, and this file does not know the stall */
#else
#define STOP_SUPPORTED 1
#endif

#define INS_READ        0x03
#define INS_BIT_MODIFY  0x05
#define INS_READ_STATUS 0xA0
#define REG_CANCTRL     0x0F
#define CANCTRL_ABAT    0x10
#define HALF_BIT_US     1u

/* The port set up in this boot, from setup (mcp2515_port_priv.h). .bss is
 * zero at every boot, so `armed` is false until setup succeeds. */
typedef struct {
    bool armed;
    int board_port;
    uint32_t cs;
    uint32_t sck;
    uint32_t miso;
    uint32_t mosi;
} restart_pins_t;

static DRAM_ATTR restart_pins_t s_pins;

void mcp2515_port_restart_arm(int board_port, int cs, int sck, int miso, int mosi)
{
    s_pins.board_port = board_port;
    s_pins.cs = (uint32_t)cs;
    s_pins.sck = (uint32_t)sck;
    s_pins.miso = (uint32_t)miso;
    s_pins.mosi = (uint32_t)mosi;
    s_pins.armed = true;
}

#if CONFIG_IDF_TARGET_ESP32S3
/* As twai_port_ll_esp32s3.c's: `core` holds the stall code
 * cpu_utility_ll_stall_cpu() writes, C0 = 2 and C1 = 0x21. */
static IRAM_ATTR bool core_stalled(int core)
{
    const uint32_t c0_s = (core == 0) ? RTC_CNTL_SW_STALL_PROCPU_C0_S
                                      : RTC_CNTL_SW_STALL_APPCPU_C0_S;
    const uint32_t c1_s = (core == 0) ? RTC_CNTL_SW_STALL_PROCPU_C1_S
                                      : RTC_CNTL_SW_STALL_APPCPU_C1_S;
    return ((REG_READ(RTC_CNTL_OPTIONS0_REG) >> c0_s) & 0x3u) == 0x2u
           && ((REG_READ(RTC_CNTL_SW_CPU_STALL_REG) >> c1_s) & 0x3Fu) == 0x21u;
}
#endif

/* ------------------------------------------------- the pins -- */

static IRAM_ATTR void pin_level(uint32_t pin, bool high)
{
#if SOC_GPIO_PIN_COUNT > 32
    if (pin >= 32)
    {
        REG_WRITE(high ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG, 1u << (pin - 32));
        return;
    }
#endif
    REG_WRITE(high ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG, 1u << pin);
}

static IRAM_ATTR bool pin_read(uint32_t pin)
{
#if SOC_GPIO_PIN_COUNT > 32
    if (pin >= 32)
    {
        return ((REG_READ(GPIO_IN1_REG) >> (pin - 32)) & 1u) != 0;
    }
#endif
    return ((REG_READ(GPIO_IN_REG) >> pin) & 1u) != 0;
}

/* The pin to a GPIO output at `high`: the level and the enable first, then
 * the matrix, then the pad, so the pin goes straight to that level. */
static IRAM_ATTR void pin_take(uint32_t pin, bool high)
{
    pin_level(pin, high);
#if SOC_GPIO_PIN_COUNT > 32
    if (pin >= 32)
    {
        REG_WRITE(GPIO_ENABLE1_W1TS_REG, 1u << (pin - 32));
    }
    else
#endif
    {
        REG_WRITE(GPIO_ENABLE_W1TS_REG, 1u << pin);
    }
    esp_rom_gpio_connect_out_signal(pin, SIG_GPIO_OUT_IDX, false, false);
    esp_rom_gpio_pad_select_gpio(pin);
}

/* One byte, mode 0: MOSI set, MISO sampled, then the rising edge. */
static IRAM_ATTR uint8_t bb_byte(uint8_t out)
{
    uint8_t in = 0;
    for (int bit = 7; bit >= 0; bit--)
    {
        pin_level(s_pins.mosi, ((out >> bit) & 1u) != 0);
        esp_rom_delay_us(HALF_BIT_US);
        in = (uint8_t)((in << 1) | (pin_read(s_pins.miso) ? 1u : 0u));
        pin_level(s_pins.sck, true);
        esp_rom_delay_us(HALF_BIT_US);
        pin_level(s_pins.sck, false);
    }
    return in;
}

/* CS low (on) or high, then half a bit. Each instruction below is CS low,
 * its bytes, CS high. */
static IRAM_ATTR void bb_select(bool on)
{
    pin_level(s_pins.cs, !on);
    esp_rom_delay_us(HALF_BIT_US);
}

IRAM_ATTR esp_err_t mcp2515_port_restart_stop(int board_port, can_port_restart_report_t *out)
{
    if (!STOP_SUPPORTED)
    {
        return ESP_ERR_NOT_SUPPORTED;
    }
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    const uint32_t t0 = (uint32_t)esp_cpu_get_cycle_count();

#if CONFIG_IDF_TARGET_ESP32S3
    {
        const int core = esp_cpu_get_core_id();
        const int other = (core == 0) ? 1 : 0;
        if (!core_stalled(other))
        {
            esp_cpu_stall(other);
        }
    }
#endif

    out->clock_on        = false;
    out->held_in_reset   = false;
    out->was_in_reset    = false;
    out->status_at_entry = 0;
    out->tec             = 0;
    out->rec             = 0;
    out->status_at_reset = 0;
    out->wait_us         = 0;
    out->timed_out       = false;
    out->aborts          = 0;
    out->entered_reset   = false;
    out->set_up          = false;
    out->txreq           = 0;
    out->abort_set       = false;
    out->elapsed_us      = 0;

    if (!s_pins.armed || s_pins.board_port != board_port)
    {
        return ESP_OK;
    }
    out->set_up = true;

    /* CS high first: it ends any transaction in progress. */
    pin_take(s_pins.cs, true);
    esp_rom_delay_us(HALF_BIT_US);
    pin_take(s_pins.sck, false);
    pin_take(s_pins.mosi, false);
    REG_WRITE(IO_MUX_GPIO0_REG + s_pins.miso * 4u,
              REG_READ(IO_MUX_GPIO0_REG + s_pins.miso * 4u) | FUN_IE);
    esp_rom_delay_us(HALF_BIT_US);

    /* READ STATUS: TXnREQ in bits 2, 4 and 6 (p70, Figure 12-8). */
    bb_select(true);
    (void)bb_byte(INS_READ_STATUS);
    const uint8_t st = bb_byte(0x00);
    bb_select(false);
    out->txreq = ((st >> 2) & 1u) | (((st >> 4) & 1u) << 1) | (((st >> 6) & 1u) << 2);

    /* ABAT with one BIT MODIFY; the mode bits are not in the mask. */
    bb_select(true);
    (void)bb_byte(INS_BIT_MODIFY);
    (void)bb_byte(REG_CANCTRL);
    (void)bb_byte(CANCTRL_ABAT);
    (void)bb_byte(CANCTRL_ABAT);
    bb_select(false);

    bb_select(true);
    (void)bb_byte(INS_READ);
    (void)bb_byte(REG_CANCTRL);
    const uint8_t canctrl = bb_byte(0x00);
    bb_select(false);
    out->abort_set = (canctrl & CANCTRL_ABAT) != 0;

    const uint32_t per_us = esp_rom_get_cpu_ticks_per_us();
    out->elapsed_us = per_us ? ((uint32_t)esp_cpu_get_cycle_count() - t0) / per_us : 0;
    return ESP_OK;
}
