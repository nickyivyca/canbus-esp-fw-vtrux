/*
 * The unit tests' stub (stub.h): the ESP-IDF calls, and the MCP2515
 * register file behind them.
 */
#include "stub.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"
#include "esp_rom_gpio.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/task.h"
#include "soc/gpio_reg.h"
#include "soc/gpio_sig_map.h"
#include "soc/io_mux_reg.h"
#include "soc/rtc_cntl_reg.h"
#include "soc/soc.h"

/* Registers (DS20001801J). */
#define R_CANSTAT   0x0E
#define R_CANCTRL   0x0F
#define R_CANINTE   0x2B
#define R_CANINTF   0x2C
#define R_EFLG      0x2D
#define R_TXB(n)    (0x30 + 0x10 * (n))
#define R_RXB(n)    (0x60 + 0x10 * (n))
#define CANCTRL_ABAT 0x10
#define TXB_ABTF    0x40
#define TXB_TXREQ   0x08

uint8_t chip_reg[128];
bool chip_hold_mode;
int chip_on_wire;
bool chip_reset_fails;
int chip_ignore_writes_to;
int chip_int_force;

stub_xfer_t stub_log[STUB_LOG_MAX];
int stub_log_n;
void (*stub_after_xfer)(uint8_t ins);
void (*stub_during_xfer)(uint8_t ins);
esp_err_t stub_xfer_ret;

esp_err_t stub_board_ret;
board_spi_can_t stub_board;
int stub_board_port;
esp_err_t stub_gpio_ret;
gpio_config_t stub_gpio_cfg;
int stub_gpio_calls;
esp_err_t stub_bus_ret;
spi_bus_config_t stub_bus_cfg;
spi_host_device_t stub_bus_host;
int stub_bus_dma;
int stub_bus_calls;
int stub_bus_frees;
esp_err_t stub_dev_ret;
spi_device_interface_config_t stub_dev_cfg;
int stub_dev_calls;
int stub_alloc_fail_at;
int stub_allocs;
int stub_frees;
uint32_t stub_alloc_caps;
uint32_t stub_task_delay_ms;
int stub_task_delays;
uint64_t stub_us;
uint32_t stub_xfer_us;

int stub_core;
int stub_stalls;
int stub_stalled_core;
uint32_t stub_options0;
uint32_t stub_sw_cpu_stall;
uint64_t stub_out;
uint64_t stub_oe;
uint64_t stub_matrix_gpio;
uint64_t stub_pad_gpio;
uint32_t stub_iomux[64];
int stub_bad_writes;
char stub_pin_trace[256];
bool stub_hw_cs_low;
int stub_half_bits;

/* ------------------------------------------------- the instructions -- */

static uint8_t t_in[32];
static int t_n;

static uint8_t status_byte(void)
{
    const uint8_t f = chip_reg[R_CANINTF];
    uint8_t s = 0;
    s |= (f & 0x01) ? 0x01 : 0;                         /* RX0IF */
    s |= (f & 0x02) ? 0x02 : 0;                         /* RX1IF */
    s |= (chip_reg[R_TXB(0)] & TXB_TXREQ) ? 0x04 : 0;
    s |= (f & 0x04) ? 0x08 : 0;                         /* TX0IF */
    s |= (chip_reg[R_TXB(1)] & TXB_TXREQ) ? 0x10 : 0;
    s |= (f & 0x08) ? 0x20 : 0;                         /* TX1IF */
    s |= (chip_reg[R_TXB(2)] & TXB_TXREQ) ? 0x40 : 0;
    s |= (f & 0x10) ? 0x80 : 0;                         /* TX2IF */
    return s;
}

/* What the chip shifts out during byte k, from the bytes before it. */
static uint8_t chip_out(int k)
{
    if (k < 1)
    {
        return 0;
    }
    const uint8_t ins = t_in[0];
    if (ins == 0x03 && k >= 2)
    {
        return chip_reg[(t_in[1] + (k - 2)) & 0x7F];
    }
    if (ins == 0xA0)
    {
        return status_byte();
    }
    if ((ins & 0xF9) == 0x90)
    {
        const int base = ((ins & 0x04) ? R_RXB(1) : R_RXB(0)) + 1 + ((ins & 0x02) ? 5 : 0);
        return chip_reg[(base + k - 1) & 0x7F];
    }
    return 0;
}

static void chip_in(int k, uint8_t b)
{
    if (k < (int)sizeof t_in)
    {
        t_in[k] = b;
    }
    t_n = k + 1;
}

static bool tx_pending(void)
{
    for (int n = 0; n < 3; n++)
    {
        if (chip_reg[R_TXB(n)] & TXB_TXREQ)
        {
            return true;
        }
    }
    return false;
}

/* The requested mode shows in CANSTAT, but only once no transmission is
 * pending (DS20001801J s10.0); a case may hold it too. Called again when a
 * transmission ends. */
static void mode_request(void)
{
    if (!chip_hold_mode && !tx_pending())
    {
        chip_reg[R_CANSTAT] = (uint8_t)((chip_reg[R_CANSTAT] & 0x1F) | (chip_reg[R_CANCTRL] & 0xE0));
    }
}

/* ABAT clears every pending TXREQ and sets ABTF, but for the frame on the
 * wire, which completes (chip_tx_complete()) or fails (chip_tx_fail()). */
static void abat(void)
{
    if (chip_reg[R_CANCTRL] & CANCTRL_ABAT)
    {
        for (int n = 0; n < 3; n++)
        {
            if ((chip_reg[R_TXB(n)] & TXB_TXREQ) && n != chip_on_wire)
            {
                chip_reg[R_TXB(n)] = (uint8_t)((chip_reg[R_TXB(n)] & ~TXB_TXREQ) | TXB_ABTF);
            }
        }
    }
}

static void reg_write(int reg, uint8_t v)
{
    reg &= 0x7F;
    if (reg == chip_ignore_writes_to)
    {
        return;
    }
    chip_reg[reg] = v;
    if (reg == R_CANCTRL)
    {
        abat();
        mode_request();
    }
}

static void log_xfer(bool bitbang)
{
    if (stub_log_n < STUB_LOG_MAX)
    {
        stub_xfer_t *x = &stub_log[stub_log_n++];
        x->ins = t_n > 0 ? t_in[0] : 0;
        x->a1 = t_n > 1 ? t_in[1] : 0;
        x->a2 = t_n > 2 ? t_in[2] : 0;
        x->a3 = t_n > 3 ? t_in[3] : 0;
        x->len = (uint8_t)t_n;
        x->bitbang = bitbang;
    }
}

/* CS high: the instruction takes effect, if it is whole. */
static void chip_end(void)
{
    const uint8_t ins = t_n > 0 ? t_in[0] : 0;
    if (t_n >= 1 && ins == 0xC0)
    {
        if (!chip_reset_fails)
        {
            memset(chip_reg, 0, sizeof chip_reg);
            chip_reg[R_CANSTAT] = 0x80;
            chip_reg[R_CANCTRL] = 0x87;
        }
    }
    else if (ins == 0x02 && t_n >= 3)
    {
        for (int i = 2; i < t_n && i < (int)sizeof t_in; i++)
        {
            reg_write(t_in[1] + i - 2, t_in[i]);
        }
    }
    else if (ins == 0x05 && t_n >= 4)
    {
        const int reg = t_in[1] & 0x7F;
        reg_write(reg, (uint8_t)((chip_reg[reg] & ~t_in[2]) | (t_in[3] & t_in[2])));
    }
    else if ((ins & 0xF9) == 0x90 && t_n >= 2)
    {
        chip_reg[R_CANINTF] &= (uint8_t)~((ins & 0x04) ? 0x02 : 0x01);
    }
    else if ((ins & 0xF8) == 0x40 && t_n >= 2)
    {
        const int base = R_TXB((ins >> 1) & 3) + 1 + ((ins & 1) ? 5 : 0);
        for (int i = 1; i < t_n && i < (int)sizeof t_in; i++)
        {
            chip_reg[(base + i - 1) & 0x7F] = t_in[i];
        }
    }
    else if ((ins & 0xF8) == 0x80 && t_n >= 1)
    {
        for (int n = 0; n < 3; n++)
        {
            if (ins & (1u << n))
            {
                chip_reg[R_TXB(n)] = (uint8_t)((chip_reg[R_TXB(n)] & ~TXB_ABTF) | TXB_TXREQ);
            }
        }
    }
}

int stub_count(uint8_t ins, int reg)
{
    int c = 0;
    for (int i = 0; i < stub_log_n; i++)
    {
        if (stub_log[i].ins == ins && (reg < 0 || stub_log[i].a1 == reg))
        {
            c++;
        }
    }
    return c;
}

/* --------------------------------------------- the chip, by the case -- */

static void put_id(int base, uint32_t id, bool ext, bool rtr, uint8_t dlc, const uint8_t *data)
{
    if (ext)
    {
        chip_reg[base + 0] = (uint8_t)(id >> 21);
        chip_reg[base + 1] = (uint8_t)(((id >> 13) & 0xE0) | 0x08 | ((id >> 16) & 0x03));
        chip_reg[base + 2] = (uint8_t)(id >> 8);
        chip_reg[base + 3] = (uint8_t)id;
        chip_reg[base + 4] = (uint8_t)((rtr ? 0x40 : 0) | dlc);
    }
    else
    {
        chip_reg[base + 0] = (uint8_t)(id >> 3);
        chip_reg[base + 1] = (uint8_t)(((id << 5) & 0xE0) | (rtr ? 0x10 : 0));
        chip_reg[base + 2] = 0;
        chip_reg[base + 3] = 0;
        chip_reg[base + 4] = dlc;
    }
    for (int i = 0; i < 8; i++)
    {
        chip_reg[base + 5 + i] = (data && i < dlc && i < 8) ? data[i] : 0;
    }
}

void chip_load_rx(int n, uint32_t id, bool ext, bool rtr, uint8_t dlc, const uint8_t *data)
{
    put_id(R_RXB(n) + 1, id, ext, rtr, dlc, data);
    chip_reg[R_CANINTF] |= (uint8_t)(n ? 0x02 : 0x01);
}

int chip_deliver(uint32_t id, bool ext, uint8_t dlc, const uint8_t *data)
{
    if (!(chip_reg[R_CANINTF] & 0x01))
    {
        chip_load_rx(0, id, ext, false, dlc, data);
        return 0;
    }
    if (!(chip_reg[R_CANINTF] & 0x02))
    {
        chip_load_rx(1, id, ext, false, dlc, data);
        return 1;
    }
    chip_reg[R_EFLG] |= 0x80;   /* RX1OVR */
    return -1;
}

static void tx_ended(int n)
{
    if (n == chip_on_wire)
    {
        chip_on_wire = -1;
    }
    mode_request();
}

void chip_tx_complete(int n)
{
    chip_reg[R_TXB(n)] &= (uint8_t)~TXB_TXREQ;
    chip_reg[R_CANINTF] |= (uint8_t)(0x04 << n);
    tx_ended(n);
}

void chip_tx_vanish(int n)
{
    chip_reg[R_TXB(n)] &= (uint8_t)~TXB_TXREQ;
    tx_ended(n);
}

void chip_tx_fail(int n)
{
    chip_reg[R_TXB(n)] = (uint8_t)((chip_reg[R_TXB(n)] & ~TXB_TXREQ) | TXB_ABTF);
    tx_ended(n);
}

bool chip_txreq(int n)
{
    return (chip_reg[R_TXB(n)] & TXB_TXREQ) != 0;
}

uint32_t chip_tx_id(int n, bool *ext, bool *rtr, uint8_t *dlc, uint8_t *data)
{
    const uint8_t *b = &chip_reg[R_TXB(n) + 1];
    const bool e = (b[1] & 0x08) != 0;
    uint32_t id;
    if (e)
    {
        id = ((uint32_t)b[0] << 21) | ((uint32_t)(b[1] & 0xE0) << 13)
             | ((uint32_t)(b[1] & 0x03) << 16) | ((uint32_t)b[2] << 8) | b[3];
    }
    else
    {
        id = ((uint32_t)b[0] << 3) | (uint32_t)(b[1] >> 5);
    }
    if (ext) *ext = e;
    if (rtr) *rtr = (b[4] & 0x40) != 0;
    if (dlc) *dlc = b[4] & 0x0F;
    if (data) memcpy(data, b + 5, 8);
    return id;
}

/* ------------------------------------------------- spi_master, gpio -- */

esp_err_t spi_bus_initialize(spi_host_device_t host, const spi_bus_config_t *bus, spi_dma_chan_t dma)
{
    stub_bus_calls++;
    stub_bus_host = host;
    stub_bus_cfg = *bus;
    stub_bus_dma = (int)dma;
    return stub_bus_ret;
}

esp_err_t spi_bus_free(spi_host_device_t host)
{
    (void)host;
    stub_bus_frees++;
    return ESP_OK;
}

static struct spi_device_t { int unused; } s_device;

esp_err_t spi_bus_add_device(spi_host_device_t host, const spi_device_interface_config_t *dev,
                             spi_device_handle_t *handle)
{
    (void)host;
    stub_dev_calls++;
    stub_dev_cfg = *dev;
    if (stub_dev_ret == ESP_OK)
    {
        *handle = &s_device;
    }
    return stub_dev_ret;
}

esp_err_t spi_device_polling_transmit(spi_device_handle_t handle, spi_transaction_t *t)
{
    if (handle != &s_device || t == NULL || t->flags != 0 || (t->length % 8) != 0)
    {
        stub_bad_writes++;
        return ESP_ERR_INVALID_ARG;
    }
    const int n = (int)(t->length / 8);
    const uint8_t *tx = t->tx_buffer;
    uint8_t *rx = t->rx_buffer;
    t_n = 0;
    for (int k = 0; k < n; k++)
    {
        const uint8_t out = chip_out(k);
        chip_in(k, tx ? tx[k] : 0);
        if (rx)
        {
            rx[k] = out;
        }
    }
    const uint8_t ins = t_n ? t_in[0] : 0;
    if (stub_during_xfer)
    {
        stub_during_xfer(ins);
    }
    chip_end();
    log_xfer(false);
    stub_us += stub_xfer_us;
    if (stub_after_xfer)
    {
        stub_after_xfer(ins);
    }
    return stub_xfer_ret;
}

esp_err_t gpio_config(const gpio_config_t *cfg)
{
    stub_gpio_calls++;
    stub_gpio_cfg = *cfg;
    return stub_gpio_ret;
}

int gpio_get_level(gpio_num_t pin)
{
    if (pin != stub_board.irq)
    {
        stub_bad_writes++;
        return 1;
    }
    if (chip_int_force >= 0)
    {
        return chip_int_force;
    }
    return (chip_reg[R_CANINTE] & chip_reg[R_CANINTF]) ? 0 : 1;
}

esp_err_t board_spi_can(int port, board_spi_can_t *out)
{
    stub_board_port = port;
    if (stub_board_ret == ESP_OK)
    {
        *out = stub_board;
    }
    return stub_board_ret;
}

void *heap_caps_calloc(size_t n, size_t size, uint32_t caps)
{
    stub_allocs++;
    stub_alloc_caps = caps;
    if (stub_alloc_fail_at == stub_allocs)
    {
        return NULL;
    }
    return calloc(n, size);
}

void heap_caps_free(void *p)
{
    if (p != NULL)
    {
        stub_frees++;
    }
    free(p);
}

void vTaskDelay(TickType_t ticks)
{
    stub_task_delays++;
    stub_task_delay_ms += ticks;    /* pdMS_TO_TICKS is 1:1 here */
    stub_us += (uint64_t)ticks * 1000u;
}

int64_t esp_timer_get_time(void)
{
    return (int64_t)stub_us;
}

void esp_rom_delay_us(uint32_t us)
{
    if (us == 1)
    {
        stub_half_bits++;
    }
    stub_us += us;
}

uint32_t esp_rom_get_cpu_ticks_per_us(void)
{
    return 240;
}

esp_cpu_cycle_count_t esp_cpu_get_cycle_count(void)
{
    return (esp_cpu_cycle_count_t)(stub_us * 240u);
}

int esp_cpu_get_core_id(void)
{
    return stub_core;
}

void esp_cpu_stall(int core_id)
{
    stub_stalls++;
    stub_stalled_core = core_id;
}

/* ------------------------------------------ the restart stop's pins -- */

static bool bb_active;
static int bb_k;
static int bb_bits;
static uint8_t bb_byte;

static char pin_name(uint32_t pin)
{
    return pin == (uint32_t)stub_board.cs ? 'C'
         : pin == (uint32_t)stub_board.sck ? 'S'
         : pin == (uint32_t)stub_board.mosi ? 'M'
         : pin == (uint32_t)stub_board.miso ? 'I' : '?';
}

static void trace(uint32_t pin, char what)
{
    if (stub_pad_gpio & (1ull << pin))
    {
        return;     /* the take is over; bit-banging is not traced */
    }
    const size_t l = strlen(stub_pin_trace);
    if (l + 4 < sizeof stub_pin_trace)
    {
        stub_pin_trace[l] = pin_name(pin);
        stub_pin_trace[l + 1] = what;
        stub_pin_trace[l + 2] = ' ';
        stub_pin_trace[l + 3] = 0;
    }
}

static bool taken(uint32_t pin)
{
    return (stub_matrix_gpio & stub_pad_gpio & (1ull << pin)) != 0;
}

static bool level(uint32_t pin)
{
    return (stub_out >> pin) & 1u;
}

static void bb_end(void)
{
    chip_end();
    log_xfer(true);
    bb_active = false;
}

/* After the output levels change: the chip select's and the clock's edges
 * on taken pins drive the chip. */
static void pins_changed(uint64_t before)
{
    const uint32_t cs = (uint32_t)stub_board.cs;
    const uint32_t sck = (uint32_t)stub_board.sck;
    const uint32_t mosi = (uint32_t)stub_board.mosi;
    if (taken(cs))
    {
        const bool was = (before >> cs) & 1u;
        if (was && !level(cs) && !bb_active)
        {
            t_n = 0;
            bb_active = true;
            bb_k = 0;
            bb_bits = 0;
            bb_byte = 0;
        }
        else if (!was && level(cs) && bb_active)
        {
            bb_end();
        }
    }
    if (taken(sck) && bb_active && !((before >> sck) & 1u) && level(sck))
    {
        bb_byte = (uint8_t)((bb_byte << 1) | (taken(mosi) && level(mosi) ? 1u : 0u));
        if (++bb_bits == 8)
        {
            chip_in(bb_k++, bb_byte);
            bb_bits = 0;
            bb_byte = 0;
        }
    }
}

void stub_hw_transaction(const uint8_t *bytes, int n)
{
    t_n = 0;
    for (int k = 0; k < n; k++)
    {
        chip_in(k, bytes[k]);
    }
    stub_hw_cs_low = true;
}

void stub_reg_write(uint32_t reg, uint32_t v)
{
    const uint64_t before = stub_out;
    if (reg == GPIO_OUT_W1TS_REG || reg == GPIO_OUT1_W1TS_REG
        || reg == GPIO_OUT_W1TC_REG || reg == GPIO_OUT1_W1TC_REG)
    {
        const int shift = (reg == GPIO_OUT1_W1TS_REG || reg == GPIO_OUT1_W1TC_REG) ? 32 : 0;
        const uint64_t bits = (uint64_t)v << shift;
        const bool set = reg == GPIO_OUT_W1TS_REG || reg == GPIO_OUT1_W1TS_REG;
        for (uint32_t p = 0; p < 64; p++)
        {
            if (bits & (1ull << p))
            {
                trace(p, set ? '1' : '0');
            }
        }
        stub_out = set ? (stub_out | bits) : (stub_out & ~bits);
        pins_changed(before);
        return;
    }
    if (reg == GPIO_ENABLE_W1TS_REG || reg == GPIO_ENABLE1_W1TS_REG)
    {
        const uint64_t bits = (uint64_t)v << (reg == GPIO_ENABLE1_W1TS_REG ? 32 : 0);
        for (uint32_t p = 0; p < 64; p++)
        {
            if (bits & (1ull << p))
            {
                trace(p, 'e');
            }
        }
        stub_oe |= bits;
        return;
    }
    if (reg >= IO_MUX_GPIO0_REG && reg < IO_MUX_GPIO0_REG + 4u * 64u && (reg & 3u) == 0)
    {
        stub_iomux[(reg - IO_MUX_GPIO0_REG) / 4u] = v;
        return;
    }
    stub_bad_writes++;
}

uint32_t stub_reg_read(uint32_t reg)
{
    if (reg == RTC_CNTL_OPTIONS0_REG)
    {
        return stub_options0;
    }
    if (reg == RTC_CNTL_SW_CPU_STALL_REG)
    {
        return stub_sw_cpu_stall;
    }
    if (reg == GPIO_IN_REG || reg == GPIO_IN1_REG)
    {
        uint64_t in = stub_out;
        const uint32_t miso = (uint32_t)stub_board.miso;
        const bool bit = bb_active && ((chip_out(bb_k) >> (7 - bb_bits)) & 1u);
        in = bit ? (in | (1ull << miso)) : (in & ~(1ull << miso));
        return (uint32_t)(reg == GPIO_IN1_REG ? (in >> 32) : in);
    }
    if (reg >= IO_MUX_GPIO0_REG && reg < IO_MUX_GPIO0_REG + 4u * 64u && (reg & 3u) == 0)
    {
        return stub_iomux[(reg - IO_MUX_GPIO0_REG) / 4u];
    }
    stub_bad_writes++;
    return 0;
}

void esp_rom_gpio_connect_out_signal(uint32_t gpio_num, uint32_t signal_idx, bool out_inv, bool oen_inv)
{
    if (signal_idx != SIG_GPIO_OUT_IDX || out_inv || oen_inv || gpio_num >= 64)
    {
        stub_bad_writes++;
        return;
    }
    trace(gpio_num, 'm');
    stub_matrix_gpio |= 1ull << gpio_num;
}

void esp_rom_gpio_pad_select_gpio(uint32_t iopad_num)
{
    if (iopad_num >= 64)
    {
        stub_bad_writes++;
        return;
    }
    trace(iopad_num, 'p');
    const uint64_t before = stub_out;
    stub_pad_gpio |= 1ull << iopad_num;
    /* The peripheral's transaction meets the chip select the GPIO now
     * drives: high ends it (the chip discards what was partly sent), low
     * carries it on into whatever the pins clock next. */
    if (iopad_num == (uint32_t)stub_board.cs && stub_hw_cs_low && taken(iopad_num))
    {
        stub_hw_cs_low = false;
        if (level(iopad_num))
        {
            bb_active = true;
            bb_end();
        }
        else
        {
            bb_active = true;
            bb_k = t_n;
            bb_bits = 0;
            bb_byte = 0;
        }
        return;
    }
    pins_changed(before | (1ull << iopad_num));
}

/* --------------------------------------------------------- reset -- */

void stub_reset(void)
{
    memset(chip_reg, 0, sizeof chip_reg);
    chip_reg[R_CANSTAT] = 0x80;
    chip_reg[R_CANCTRL] = 0x87;
    chip_hold_mode = false;
    chip_on_wire = -1;
    chip_reset_fails = false;
    chip_ignore_writes_to = -1;
    chip_int_force = -1;
    stub_log_n = 0;
    stub_after_xfer = NULL;
    stub_during_xfer = NULL;
    stub_xfer_ret = ESP_OK;
    stub_board_ret = ESP_OK;
    memset(&stub_board, 0, sizeof stub_board);
    stub_board.controller = BOARD_SPI_CAN_MCP2515;
    stub_board.host = SPI3_HOST;
    stub_board.cs = 10;
    stub_board.sck = 12;
    stub_board.miso = 13;
    stub_board.mosi = 11;
    stub_board.irq = 3;
    stub_board.crystal_hz = 16000000;
    stub_board_port = -99;
    stub_gpio_ret = ESP_OK;
    memset(&stub_gpio_cfg, 0, sizeof stub_gpio_cfg);
    stub_gpio_calls = 0;
    stub_bus_ret = ESP_OK;
    memset(&stub_bus_cfg, 0, sizeof stub_bus_cfg);
    stub_bus_host = SPI1_HOST;
    stub_bus_dma = -1;
    stub_bus_calls = 0;
    stub_bus_frees = 0;
    stub_dev_ret = ESP_OK;
    memset(&stub_dev_cfg, 0, sizeof stub_dev_cfg);
    stub_dev_calls = 0;
    stub_alloc_fail_at = 0;
    stub_allocs = 0;
    stub_frees = 0;
    stub_alloc_caps = 0;
    stub_task_delay_ms = 0;
    stub_task_delays = 0;
    stub_us = 1000000;
    stub_xfer_us = 5;
    stub_core = 0;
    stub_stalls = 0;
    stub_stalled_core = -1;
    stub_options0 = 0;
    stub_sw_cpu_stall = 0;
    stub_out = 0;
    stub_oe = 0;
    stub_matrix_gpio = 0;
    stub_pad_gpio = 0;
    memset(stub_iomux, 0, sizeof stub_iomux);
    stub_bad_writes = 0;
    stub_pin_trace[0] = 0;
    stub_hw_cs_low = false;
    stub_half_bits = 0;
    bb_active = false;
    t_n = 0;
}

int stub_frames_equal(const twai_message_t *m, uint32_t id, bool ext, uint8_t dlc,
                      const uint8_t *data)
{
    if (m->identifier != id || (m->extd != 0) != ext || m->data_length_code != dlc)
    {
        return 0;
    }
    return data == NULL || memcmp(m->data, data, dlc) == 0;
}
