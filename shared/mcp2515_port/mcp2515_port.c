/*
 * vtrux/mcp2515_port: the MCP2515 driver behind can_port (SPEC.md M1 to
 * M11, M13). The restart stop, M12, is in mcp2515_port_restart.c.
 *
 * Made from the charge interposer's port_mcp2515.cpp (charge-interposer/main
 * 843558ae), on ESP-IDF's spi_master and GPIO in place of Arduino's SPI
 * class and pins, with the register work of shared/x2_test_images'
 * slcan_spi mcp2515.c. The datasheet is Microchip's DS20001801J; page and
 * section numbers below are its.
 *
 * WHY A DRIVER OF ITS OWN (M5). The common Arduino MCP2515 library's send
 * waits for the frame to complete on the wire, up to 2.5 ms, uses one
 * transmit buffer, and drops the frame on a time-out. This one loads a free
 * transmit buffer, sets TXREQ and returns; a ring absorbs bursts, and one
 * READ STATUS byte per pass gives the receive flags and every transmit
 * buffer's TXREQ and TXnIF bits (M6).
 *
 * ONE TASK (M13). The port keeps its state in statics, takes no lock and
 * starts no task; one task calls it. It allocates its rings at setup and
 * nothing after.
 */
#include "mcp2515_port.h"
#include "mcp2515_port_priv.h"

#include <stddef.h>
#include <string.h>

#include "board.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_heap_caps.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

/* ------------------------------------------------------- the chip -- */

/* SPI instructions (Table 12-1). */
#define INS_RESET       0xC0
#define INS_READ        0x03
#define INS_WRITE       0x02
#define INS_BIT_MODIFY  0x05
#define INS_READ_STATUS 0xA0
#define INS_READ_RX     0x90    /* | 0x04 for RXB1 */
#define INS_LOAD_TX     0x40    /* | 2 * n, from TXBnSIDH */
#define INS_RTS         0x80    /* | 1 << n */

/* Registers. */
#define REG_CANSTAT     0x0E
#define REG_CANCTRL     0x0F
#define REG_TEC         0x1C
#define REG_CNF3        0x28    /* CNF3, CNF2, CNF1, CANINTE, CANINTF, EFLG in a row */
#define REG_CANINTE     0x2B
#define REG_CANINTF     0x2C
#define REG_EFLG        0x2D
#define REG_TXB0CTRL    0x30    /* + 0x10 per buffer */
#define REG_RXB0CTRL    0x60
#define REG_RXB1CTRL    0x70

/* CANCTRL REQOP and CANSTAT OPMOD (bits 7:5). */
#define MODE_MASK       0xE0
#define MODE_NORMAL     0x00
#define MODE_LOOPBACK   0x40
#define MODE_LISTEN     0x60
#define MODE_CONFIG     0x80

/* CANCTRL ABAT: abort every pending transmission (M4). */
#define CANCTRL_ABAT    0x10

#define TXB_TXREQ       0x08

/* RXBnCTRL: RXM = 11, every identifier accepted with masks and filters off;
 * BUKT, receive buffer 0 rolls over into buffer 1 (M3). */
#define RXB0CTRL_VALUE  0x64
#define RXB1CTRL_VALUE  0x60

/* CANINTE: the receive interrupts only (M3). */
#define INTE_RX0IE      0x01
#define INTE_RX1IE      0x02

/* READ STATUS (p70, Figure 12-8). */
#define ST_RX0IF        0x01
#define ST_RX1IF        0x02
#define ST_TX0REQ       0x04
#define ST_TX0IF        0x08
#define ST_TX1REQ       0x10
#define ST_TX1IF        0x20
#define ST_TX2REQ       0x40
#define ST_TX2IF        0x80

/* CANINTF (p63, Table 11-2): TXnIF is INTF_TX0IF << n. Not READ STATUS's
 * positions. CANINTF is bit-modifiable, so a BIT MODIFY of one bit leaves
 * the others (p66 s12.10). */
#define INTF_TX0IF      0x04

/* EFLG. */
#define EFLG_RX1OVR     0x80
#define EFLG_RX0OVR     0x40
#define EFLG_TXBO       0x20

#define CRYSTAL_HZ      16000000u
#define OSC_WAIT_MS     10u     /* after the SPI reset; the start-up timer is
                                 * 128 oscillator cycles, 8 us at 16 MHz */
#define MODE_POLLS      20u     /* CANSTAT read-back, bounded (M13) */
#define MODE_POLL_US    200u
#define RX_ROUNDS_MAX   8u      /* receive rounds per service pass (M6) */

/*
 * M8: after TXREQ is cleared, a frame already on the wire completes, or
 * fails and is not retried (p16 s3.6 note 1), so the outcome is certain
 * only after the longest stuffed
 * extended 8-byte frame (about 160 bits), an error frame and the interframe
 * space (about 23): 183 bit times, 366 us at 500 kbit/s. The margin covers
 * the SPI read of TXnIF; 400 us at 500 kbit/s, as the interposer's driver
 * waited.
 */
#define RESOLVE_BITS        183u
#define RESOLVE_MARGIN_US   34u

/* ------------------------------------------------------- the rings -- */

typedef struct {
    twai_message_t m;
    uint32_t t_ms;      /* M5: the service clock when it was sent */
} slot_t;

typedef struct {
    slot_t *s;
    uint32_t len;
    uint32_t head;
    uint32_t used;
} ring_t;

static bool ring_push(ring_t *r, const twai_message_t *m, uint32_t t_ms)
{
    if (r->used >= r->len)
    {
        return false;
    }
    slot_t *s = &r->s[(r->head + r->used) % r->len];
    s->m = *m;
    s->t_ms = t_ms;
    r->used++;
    return true;
}

static const slot_t *ring_peek(const ring_t *r)
{
    return r->used ? &r->s[r->head] : NULL;
}

static void ring_pop(ring_t *r, slot_t *out)
{
    if (out != NULL)
    {
        *out = r->s[r->head];
    }
    r->head = (r->head + 1) % r->len;
    r->used--;
}

static uint32_t ring_clear(ring_t *r)
{
    const uint32_t n = r->used;
    r->head = 0;
    r->used = 0;
    return n;
}

/* ------------------------------------------------------- the state -- */

/* Each transmit buffer, as the port knows it. A buffer is free (M7) only
 * while `busy` is clear: an abandoned one stays busy until its outcome is
 * read (M8). */
typedef struct {
    bool busy;          /* loaded, outcome not yet booked */
    bool aborting;      /* TXREQ cleared by the port, outcome not yet known (M8) */
    uint32_t queued_at; /* the frame's stamp from the ring, not the load time (M8) */
    uint32_t abort_us;  /* when TXREQ was cleared */
} txbuf_t;

static mcp2515_port_config_t s_cfg;
static bool s_set_up;
static bool s_up;
static mcp2515_port_mode_t s_mode;
static mcp2515_port_step_t s_step;
static spi_device_handle_t s_dev;
static gpio_num_t s_irq;
static uint8_t s_cnf[3];        /* CNF3, CNF2, CNF1, in register order */
static uint32_t s_resolve_us;
static ring_t s_rx;
static ring_t s_tx;
static uint32_t s_now_ms;       /* the last service pass's clock (M5) */
static uint32_t s_clock_ms;     /* mcp2515_port_clock(), for the op's service */
static txbuf_t s_buf[3];
static uint8_t s_eflg;          /* as the last service read it */
static uint8_t s_last_eflg;     /* the last value counted, overrun flags masked */
static bool s_bus_off;
/* The counts of mcp2515_port_status_t; its levels are filled at the read. */
static mcp2515_port_status_t s_cnt;

#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
static mcp2515_port_tx_pass_t s_trace[MCP2515_PORT_TRACE_N];
static uint32_t s_trace_count;
static uint32_t s_trace_passes;
#endif

#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
#define WIT_IDS 256u
static mcp2515_port_completion_t s_wit[MCP2515_PORT_WITNESS_N];
static uint32_t s_wit_count;
static uint32_t s_wit_total;
static uint32_t s_wit_loads;
static uint32_t s_wit_pass;
static uint32_t s_wit_multi;
static uint32_t s_wit_load_seq[3];
static uint32_t s_wit_id[3];
static uint8_t s_wit_ext[3];
static uint32_t s_wit_hi_seq;
static bool s_wit_have_hi;
static uint32_t s_wit_inv;
static uint32_t s_wit_max_disp;
static uint32_t s_wit_id_key[WIT_IDS];  /* ((id << 1) | ext) + 1; 0 = empty */
static uint32_t s_wit_id_last[WIT_IDS];
static uint32_t s_wit_id_inv;
static uint32_t s_wit_id_over;
static uint32_t s_wit_id_used;
/* The cross-pass figures (witness_cross()): highest load_seq + 1 that
 * completed in an earlier pass, and in the pass named beside it; 0 = none.
 * Whole-run, and per identifier on the slots of s_wit_id_key. */
static uint32_t s_wit_xp_hi;
static uint32_t s_wit_xp_pass_hi;
static uint32_t s_wit_xp_pass;
static uint32_t s_wit_xp_inv;
static uint32_t s_wit_xp_max_disp;
static uint32_t s_wit_id_xp_hi[WIT_IDS];
static uint32_t s_wit_id_xp_pass_hi[WIT_IDS];
static uint32_t s_wit_id_xp_pass[WIT_IDS];
static uint32_t s_wit_id_xp_inv;
static uint32_t s_wit_busy_hist[3];
static uint32_t s_wit_older;
static uint32_t s_wit_load_pass[3];
#endif

/* ----------------------------------------------------- SPI access -- */

/* One instruction, one transaction; the SPI driver drives CS. */
static esp_err_t xfer(const uint8_t *tx, uint8_t *rx, size_t n)
{
    spi_transaction_t t;
    memset(&t, 0, sizeof t);
    t.length = 8 * n;
    t.tx_buffer = tx;
    t.rx_buffer = rx;
    return spi_device_polling_transmit(s_dev, &t);
}

static void read_regs(uint8_t reg, uint8_t *out, size_t n)
{
    uint8_t tx[2 + 4] = {INS_READ, reg, 0, 0, 0, 0};
    uint8_t rx[2 + 4] = {0, 0, 0, 0, 0, 0};
    (void)xfer(tx, rx, 2 + n);
    memcpy(out, rx + 2, n);
}

static uint8_t read_reg(uint8_t reg)
{
    uint8_t v;
    read_regs(reg, &v, 1);
    return v;
}

static void write_regs(uint8_t reg, const uint8_t *in, size_t n)
{
    uint8_t tx[2 + 4] = {INS_WRITE, reg, 0, 0, 0, 0};
    memcpy(tx + 2, in, n);
    (void)xfer(tx, NULL, 2 + n);
}

static void write_reg(uint8_t reg, uint8_t v)
{
    write_regs(reg, &v, 1);
}

static void modify_reg(uint8_t reg, uint8_t mask, uint8_t v)
{
    const uint8_t tx[4] = {INS_BIT_MODIFY, reg, mask, v};
    (void)xfer(tx, NULL, 4);
}

static uint8_t read_status(void)
{
    const uint8_t tx[2] = {INS_READ_STATUS, 0};
    uint8_t rx[2] = {0, 0};
    (void)xfer(tx, rx, 2);
    return rx[1];
}

static uint32_t now_us(void)
{
    return (uint32_t)esp_timer_get_time();
}

/* Mode changes are confirmed in CANSTAT (M3), in a bounded wait. */
static bool wait_mode(uint8_t mode)
{
    for (uint32_t i = 0; i < MODE_POLLS; i++)
    {
        if ((read_reg(REG_CANSTAT) & MODE_MASK) == mode)
        {
            return true;
        }
        esp_rom_delay_us(MODE_POLL_US);
    }
    return false;
}

static bool chip_mode(uint8_t mode)
{
    modify_reg(REG_CANCTRL, MODE_MASK, mode);
    return wait_mode(mode);
}

static uint8_t reqop(mcp2515_port_mode_t mode)
{
    return mode == MCP2515_PORT_MODE_LISTEN_ONLY ? MODE_LISTEN
         : mode == MCP2515_PORT_MODE_LOOPBACK    ? MODE_LOOPBACK
                                                 : MODE_NORMAL;
}

/*
 * The bit timing for a 16 MHz crystal (M2): TQ = 2 * (BRP + 1) / Fosc, a
 * bit is SYNC(1) + PROP + PS1 + PS2 time quanta. 500 kbit/s: BRP 0, TQ 125
 * ns, 16 TQ, PROP 1, PS1 7, PS2 7, sample point 56.25 %. The interposer's
 * driver's tables, in register order CNF3, CNF2, CNF1.
 */
static bool timing_for(uint32_t bitrate, uint8_t cnf[3])
{
    if (bitrate == 1000000u)     { cnf[0] = 0x82; cnf[1] = 0xD0; cnf[2] = 0x00; }
    else if (bitrate == 500000u) { cnf[0] = 0x86; cnf[1] = 0xF0; cnf[2] = 0x00; }
    else if (bitrate == 250000u) { cnf[0] = 0x85; cnf[1] = 0xF1; cnf[2] = 0x41; }
    else if (bitrate == 125000u) { cnf[0] = 0x86; cnf[1] = 0xF0; cnf[2] = 0x03; }
    else
    {
        return false;
    }
    return true;
}

/* ------------------------------------------------------- setup -- */

void mcp2515_port_config_defaults(mcp2515_port_config_t *cfg)
{
    if (cfg == NULL)
    {
        return;
    }
    memset(cfg, 0, sizeof *cfg);
    cfg->board_port = -1;
    cfg->spi_hz = MCP2515_PORT_SPI_HZ_MAX;
    cfg->bitrate = 500000u;
    cfg->mode = MCP2515_PORT_MODE_NORMAL;
    cfg->rx_ring_len = 64;
    cfg->tx_ring_len = 64;
    cfg->tx_max_age_ms = 100;
    cfg->drop_rtr = false;
}

esp_err_t mcp2515_port_setup(const mcp2515_port_config_t *cfg)
{
    if (cfg == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (s_set_up || s_up)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (cfg->rx_ring_len == 0 || cfg->tx_ring_len == 0 || cfg->spi_hz == 0
        || cfg->spi_hz > MCP2515_PORT_SPI_HZ_MAX
        || cfg->mode > MCP2515_PORT_MODE_LOOPBACK)
    {
        return ESP_ERR_INVALID_ARG;
    }
    uint8_t cnf[3];
    if (!timing_for(cfg->bitrate, cnf))
    {
        return ESP_ERR_NOT_SUPPORTED;
    }
    board_spi_can_t sc;
    esp_err_t err = board_spi_can(cfg->board_port, &sc);
    if (err != ESP_OK)
    {
        return err;
    }
    if (sc.controller != BOARD_SPI_CAN_MCP2515 || sc.crystal_hz != CRYSTAL_HZ)
    {
        return ESP_ERR_NOT_SUPPORTED;
    }

    slot_t *rx = heap_caps_calloc(cfg->rx_ring_len, sizeof(slot_t),
                                  MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    slot_t *tx = heap_caps_calloc(cfg->tx_ring_len, sizeof(slot_t),
                                  MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    if (rx == NULL || tx == NULL)
    {
        heap_caps_free(rx);
        heap_caps_free(tx);
        return ESP_ERR_NO_MEM;
    }

    /* INT is open drain, active low: an input with the pull-up, read as a
     * level (M13). */
    gpio_config_t io;
    memset(&io, 0, sizeof io);
    io.pin_bit_mask = 1ULL << sc.irq;
    io.mode = GPIO_MODE_INPUT;
    io.pull_up_en = GPIO_PULLUP_ENABLE;
    io.pull_down_en = GPIO_PULLDOWN_DISABLE;
    io.intr_type = GPIO_INTR_DISABLE;
    err = gpio_config(&io);
    if (err == ESP_OK)
    {
        spi_bus_config_t bus;
        memset(&bus, 0, sizeof bus);
        bus.mosi_io_num = sc.mosi;
        bus.miso_io_num = sc.miso;
        bus.sclk_io_num = sc.sck;
        bus.quadwp_io_num = -1;
        bus.quadhd_io_num = -1;
        bus.max_transfer_sz = 32;
        err = spi_bus_initialize(sc.host, &bus, SPI_DMA_DISABLED);
    }
    if (err == ESP_OK)
    {
        spi_device_interface_config_t dev;
        memset(&dev, 0, sizeof dev);
        dev.mode = 0;
        dev.clock_speed_hz = (int)cfg->spi_hz;
        dev.spics_io_num = sc.cs;
        dev.queue_size = 1;
        err = spi_bus_add_device(sc.host, &dev, &s_dev);
        if (err != ESP_OK)
        {
            (void)spi_bus_free(sc.host);
        }
    }
    if (err != ESP_OK)
    {
        heap_caps_free(rx);
        heap_caps_free(tx);
        return err;
    }

    s_cfg = *cfg;
    s_mode = cfg->mode;
    s_irq = sc.irq;
    memcpy(s_cnf, cnf, sizeof s_cnf);
    s_resolve_us = (RESOLVE_BITS * 1000000u + cfg->bitrate - 1u) / cfg->bitrate
                   + RESOLVE_MARGIN_US;
    s_rx.s = rx;
    s_rx.len = cfg->rx_ring_len;
    s_tx.s = tx;
    s_tx.len = cfg->tx_ring_len;
    s_set_up = true;
    mcp2515_port_restart_arm(cfg->board_port, sc.cs, sc.sck, sc.miso, sc.mosi);
    return ESP_OK;
}

/* ------------------------------------------- bring-up, teardown -- */

static void buffers_forget(void)
{
    memset(s_buf, 0, sizeof s_buf);
}

esp_err_t mcp2515_port_up(void)
{
    if (!s_set_up)
    {
        return ESP_ERR_INVALID_STATE;
    }
    if (s_up)
    {
        return ESP_OK;
    }
    s_step = MCP2515_PORT_STEP_NONE;

    /* The chip keeps running through a reset of the ESP, so every bring-up
     * starts with its own reset (M3), which also clears an abort the
     * restart stop set (M12). */
    const uint8_t reset = INS_RESET;
    (void)xfer(&reset, NULL, 1);
    vTaskDelay(pdMS_TO_TICKS(OSC_WAIT_MS));
    if (!wait_mode(MODE_CONFIG))
    {
        s_step = MCP2515_PORT_STEP_RESET;
        return ESP_ERR_TIMEOUT;
    }

    write_regs(REG_CNF3, s_cnf, 3);
    write_reg(REG_RXB0CTRL, RXB0CTRL_VALUE);
    write_reg(REG_RXB1CTRL, RXB1CTRL_VALUE);
    write_reg(REG_CANINTE, INTE_RX0IE | INTE_RX1IE);
    write_reg(REG_CANINTF, 0x00);
    uint8_t back[4];
    read_regs(REG_CNF3, back, 4);
    if (memcmp(back, s_cnf, 3) != 0 || back[3] != (INTE_RX0IE | INTE_RX1IE))
    {
        s_step = MCP2515_PORT_STEP_CONFIG;
        return ESP_FAIL;
    }

    if (!chip_mode(reqop(s_mode)))
    {
        s_step = MCP2515_PORT_STEP_MODE;
        return ESP_ERR_TIMEOUT;
    }
    buffers_forget();
    s_eflg = 0;
    s_last_eflg = 0;
    s_bus_off = false;
    s_up = true;
    s_cnt.bring_ups++;
    return ESP_OK;
}

/*
 * M4, M9: the frames in the transmit buffers at a teardown, after its abort
 * and its mode change. One READ STATUS gives each buffer's TXnIF, which
 * load() cleared first. Set, the frame completed and is not discarded; one
 * being abandoned (M8) is counted late, as its resolve would count it.
 * Clear, the frame did not complete: it is discarded at the teardown, an
 * abandoned one too. No transaction when no buffer is loaded.
 */
static uint32_t buffers_discarded(void)
{
    static const uint8_t txif[3] = {ST_TX0IF, ST_TX1IF, ST_TX2IF};
    if (!s_buf[0].busy && !s_buf[1].busy && !s_buf[2].busy)
    {
        return 0;
    }
    const uint8_t st = read_status();
    uint32_t discarded = 0;
    for (int n = 0; n < 3; n++)
    {
        const txbuf_t *b = &s_buf[n];
        if (!b->busy)
        {
            continue;
        }
        if (!(st & txif[n]))
        {
            discarded++;
        }
        else if (b->aborting)
        {
            s_cnt.tx_late++;
        }
    }
    return discarded;
}

esp_err_t mcp2515_port_down(void)
{
    if (!s_up)
    {
        return ESP_OK;
    }
    /* M4: the abort first. It clears the transmit requests of the frames
     * that wait, so that none stays set in configuration mode, and so that
     * the mode change does not depend on how a chip treats waiting requests
     * (VALIDATION.md M4, C17). A frame already on the wire completes, or
     * fails and is not retried, within the mode wait at every bit rate: 183
     * bit times (RESOLVE_BITS) are 1.5 ms at 125 kbit/s, and the wait is
     * MODE_POLLS x MODE_POLL_US, 4 ms. The mode bits are not in the mask.
     * ABAT stays set until the next bring-up's SPI reset clears it (M3). */
    modify_reg(REG_CANCTRL, CANCTRL_ABAT, CANCTRL_ABAT);
    const bool config = chip_mode(MODE_CONFIG);
    s_cnt.rx_discarded_teardown += ring_clear(&s_rx);
    s_cnt.tx_discarded_teardown += ring_clear(&s_tx) + buffers_discarded();
    buffers_forget();
    s_bus_off = false;
    s_up = false;
    return config ? ESP_OK : ESP_ERR_TIMEOUT;
}

bool mcp2515_port_is_up(void)
{
    return s_up;
}

mcp2515_port_step_t mcp2515_port_last_step(void)
{
    return s_step;
}

esp_err_t mcp2515_port_set_mode(mcp2515_port_mode_t mode)
{
    if (mode > MCP2515_PORT_MODE_LOOPBACK)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (mode == s_mode)
    {
        return ESP_OK;
    }
    if (!s_up)
    {
        s_mode = mode;
        return ESP_OK;
    }
    (void)mcp2515_port_down();
    s_mode = mode;
    return mcp2515_port_up();
}

mcp2515_port_mode_t mcp2515_port_mode(void)
{
    return s_mode;
}

/* ------------------------------------------------ send, receive -- */

static void high_water(const ring_t *r, uint32_t *mark)
{
    if (r->used > *mark)
    {
        *mark = r->used;
    }
}

esp_err_t mcp2515_port_send(const twai_message_t *m)
{
    if (m == NULL || m->data_length_code > 8
        || m->identifier > (m->extd ? 0x1FFFFFFFu : 0x7FFu))
    {
        s_cnt.tx_refused++;
        return ESP_ERR_INVALID_ARG;
    }
    if (!s_up)
    {
        s_cnt.tx_refused++;
        return ESP_ERR_INVALID_STATE;
    }
    /* M5: stamped with the last service pass's clock, the port's one
     * clock. It can only age a frame out early, never late. */
    if (!ring_push(&s_tx, m, s_now_ms))
    {
        s_cnt.tx_dropped++;
        return ESP_ERR_TIMEOUT;
    }
    s_cnt.tx_queued++;
    high_water(&s_tx, &s_cnt.tx_high_water);
    return ESP_OK;
}

esp_err_t mcp2515_port_receive(twai_message_t *out)
{
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    if (!s_up)
    {
        return ESP_ERR_INVALID_STATE;
    }
    slot_t s;
    if (s_rx.used == 0)
    {
        return ESP_ERR_TIMEOUT;
    }
    ring_pop(&s_rx, &s);
    *out = s.m;
    s_cnt.rx_taken++;
    return ESP_OK;
}

void mcp2515_port_flush_rx(void)
{
    s_cnt.rx_flushed += ring_clear(&s_rx);
}

/* --------------------------------------------------- the service -- */

/*
 * One receive buffer into the ring. READ RX BUFFER clears its RXnIF when CS
 * goes high, so no write follows. The five header bytes, SIDH SIDL EID8 EID0
 * DLC, then the data (registers 4-4 to 4-9).
 */
static void read_rx(int n)
{
    uint8_t tx[14];
    uint8_t b[14];
    memset(tx, 0, sizeof tx);
    memset(b, 0, sizeof b);
    tx[0] = (uint8_t)(INS_READ_RX | (n ? 0x04 : 0x00));
    (void)xfer(tx, b, sizeof tx);
    const uint8_t *h = b + 1;

    twai_message_t m;
    memset(&m, 0, sizeof m);
    const bool ext = (h[1] & 0x08) != 0;    /* SIDL.IDE */
    bool rtr;
    if (ext)
    {
        m.identifier = ((uint32_t)h[0] << 21) | ((uint32_t)(h[1] & 0xE0) << 13)
                       | ((uint32_t)(h[1] & 0x03) << 16) | ((uint32_t)h[2] << 8) | h[3];
        rtr = (h[4] & 0x40) != 0;           /* DLC.RTR */
    }
    else
    {
        m.identifier = ((uint32_t)h[0] << 3) | (uint32_t)(h[1] >> 5);
        rtr = (h[1] & 0x10) != 0;           /* SIDL.SRR: a standard remote frame */
    }
    if (rtr && s_cfg.drop_rtr)
    {
        return;
    }
    uint8_t len = h[4] & 0x0F;
    if (len > 8)
    {
        len = 8;
    }
    m.extd = ext ? 1 : 0;
    m.rtr = rtr ? 1 : 0;
    m.data_length_code = len;
    if (!rtr)
    {
        memcpy(m.data, h + 5, len);
    }
    if (ring_push(&s_rx, &m, s_now_ms))
    {
        s_cnt.rx_read++;
        high_water(&s_rx, &s_cnt.rx_high_water);
    }
    else
    {
        s_cnt.rx_ring_full++;
    }
}

/* Load buffer `n` and request its transmission; it returns at once. */
static void load(int n, const twai_message_t *m)
{
    /* TXnIF is the delivery signal (M8), so it starts clear. */
    modify_reg(REG_CANINTF, (uint8_t)(INTF_TX0IF << n), 0x00);

    uint8_t tx[14];
    memset(tx, 0, sizeof tx);
    tx[0] = (uint8_t)(INS_LOAD_TX | (n * 2));
    const uint32_t id = m->identifier;
    if (m->extd)
    {
        tx[1] = (uint8_t)(id >> 21);
        tx[2] = (uint8_t)(((id >> 13) & 0xE0) | 0x08 | ((id >> 16) & 0x03));
        tx[3] = (uint8_t)(id >> 8);
        tx[4] = (uint8_t)id;
    }
    else
    {
        tx[1] = (uint8_t)(id >> 3);
        tx[2] = (uint8_t)((id << 5) & 0xE0);
    }
    const uint8_t len = m->rtr ? 0 : m->data_length_code;
    tx[5] = (uint8_t)((m->rtr ? 0x40 : 0x00) | m->data_length_code);
    memcpy(tx + 6, m->data, len);
    (void)xfer(tx, NULL, 6 + len);

    const uint8_t rts = (uint8_t)(INS_RTS | (1u << n));
    (void)xfer(&rts, NULL, 1);
    s_cnt.tx_loaded++;
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
    s_wit_load_seq[n] = s_wit_loads++;
    s_wit_id[n] = m->identifier;
    s_wit_ext[n] = (uint8_t)(m->extd ? 1 : 0);
#endif
}

#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
/*
 * One cross-pass order figure. A completion is out of load order only
 * against the highest load_seq that completed in an EARLIER pass: the
 * completions of one pass are unordered among themselves. The loop in
 * drain_tx() notes them in buffer order 0, 1, 2, and the load rule (M7)
 * puts the oldest frame in the highest buffer, which the chip sends first.
 * So a pass that completes k buffers notes them newest first, k - 1
 * inversions by the in-pass figure that are not on the wire.
 *
 * `hi` is the highest load_seq + 1 of the earlier passes, `pass_hi` that of
 * pass `*pass`; 0 is none. A note from a later pass first folds `pass_hi`
 * into `hi`. Returns how far `seq` lies below `hi`: 0 is in order.
 */
static uint32_t witness_cross(uint32_t seq, uint32_t *hi, uint32_t *pass_hi, uint32_t *pass)
{
    if (*pass != s_wit_pass)
    {
        if (*pass_hi > *hi)
        {
            *hi = *pass_hi;
        }
        *pass_hi = 0;
        *pass = s_wit_pass;
    }
    if (seq + 1u > *pass_hi)
    {
        *pass_hi = seq + 1u;
    }
    return *hi > seq + 1u ? *hi - 1u - seq : 0;
}

/* The whole-run order figures for one completion, every completion
 * included, past the stored window too. */
static void witness_note(uint32_t seq, uint32_t id, uint8_t ext)
{
    const uint32_t xd = witness_cross(seq, &s_wit_xp_hi, &s_wit_xp_pass_hi, &s_wit_xp_pass);
    if (xd > 0)
    {
        s_wit_xp_inv++;
        if (xd > s_wit_xp_max_disp)
        {
            s_wit_xp_max_disp = xd;
        }
    }
    if (s_wit_have_hi && seq < s_wit_hi_seq)
    {
        s_wit_inv++;
        const uint32_t d = s_wit_hi_seq - seq;
        if (d > s_wit_max_disp)
        {
            s_wit_max_disp = d;
        }
    }
    if (!s_wit_have_hi || seq > s_wit_hi_seq)
    {
        s_wit_hi_seq = seq;
        s_wit_have_hi = true;
    }
    const uint32_t key = ((id << 1) | (ext ? 1u : 0u)) + 1u;
    const uint32_t h = (key * 2654435761u) % WIT_IDS;
    for (uint32_t probe = 0; probe < WIT_IDS; probe++)
    {
        const uint32_t i = (h + probe) % WIT_IDS;
        if (s_wit_id_key[i] == 0)
        {
            s_wit_id_key[i] = key;
            s_wit_id_last[i] = seq;
            s_wit_id_used++;
            s_wit_id_xp_hi[i] = 0;
            s_wit_id_xp_pass_hi[i] = seq + 1u;
            s_wit_id_xp_pass[i] = s_wit_pass;
            return;
        }
        if (s_wit_id_key[i] == key)
        {
            if (witness_cross(seq, &s_wit_id_xp_hi[i], &s_wit_id_xp_pass_hi[i],
                              &s_wit_id_xp_pass[i]) > 0)
            {
                s_wit_id_xp_inv++;
            }
            if (seq < s_wit_id_last[i])
            {
                s_wit_id_inv++;
            }
            else
            {
                s_wit_id_last[i] = seq;
            }
            return;
        }
    }
    s_wit_id_over++;    /* counted, so the per-identifier figure is a lower bound */
}

/* 'F' was not sent: recorded, but not a completion. */
static void witness(int n, uint8_t oc, uint8_t *in_pass)
{
    if (oc != 'F')
    {
        if (++*in_pass == 2)
        {
            s_wit_multi++;
        }
        s_wit_total++;
        witness_note(s_wit_load_seq[n], s_wit_id[n], s_wit_ext[n]);
    }
    if (s_wit_count < MCP2515_PORT_WITNESS_N)
    {
        mcp2515_port_completion_t *w = &s_wit[s_wit_count++];
        w->load_seq = s_wit_load_seq[n];
        w->id = s_wit_id[n];
        w->pass = s_wit_pass;
        w->buf = (uint8_t)n;
        w->outcome = oc;
        w->ext = s_wit_ext[n];
        w->pad = 0;
    }
}
#define WITNESS(n, oc) witness((n), (oc), &wit_in_pass)
#else
#define WITNESS(n, oc) do { } while (0)
#endif

#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
#define TXTRACE(n, c) do { pass.state[(n)] = (c); } while (0)
#else
#define TXTRACE(n, c) do { } while (0)
#endif

/*
 * M8: discard the frames at the head of the ring past the bound. Returns how
 * many it discarded.
 */
static uint16_t age_head(void)
{
    uint16_t aged = 0;
    for (;;)
    {
        const slot_t *head = ring_peek(&s_tx);
        if (head == NULL || (uint32_t)(s_now_ms - head->t_ms) <= s_cfg.tx_max_age_ms)
        {
            return aged;
        }
        ring_pop(&s_tx, NULL);
        s_cnt.tx_aged++;
        aged++;
    }
}

/*
 * Settle each transmit buffer's outcome (M8), discard the stale frames at
 * the head of the ring (M8), then load free buffers from the head of the
 * ring by the load rule (M7).
 */
static void drain_tx(void)
{
    static const uint8_t busy[3] = {ST_TX0REQ, ST_TX1REQ, ST_TX2REQ};
    static const uint8_t txif[3] = {ST_TX0IF, ST_TX1IF, ST_TX2IF};
    const uint8_t st = read_status();
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
    mcp2515_port_tx_pass_t pass;
    pass.us = now_us();
    pass.ms = s_now_ms;
    pass.ring = (uint16_t)s_tx.used;
    pass.loaded = 0;
    pass.aged = 0;
    pass.state[0] = pass.state[1] = pass.state[2] = '.';
#endif
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
    s_wit_pass++;
    uint8_t wit_in_pass = 0;
#endif

    for (int n = 0; n < 3; n++)
    {
        txbuf_t *b = &s_buf[n];
        if (b->aborting)
        {
            /* M8: TXREQ was cleared, and a frame already on the wire
             * completes, or fails and is not retried, so the outcome is
             * certain only after the resolve time. Until then the buffer
             * stays unloaded. */
            if ((uint32_t)(now_us() - b->abort_us) < s_resolve_us)
            {
                TXTRACE(n, 'W');
                continue;
            }
            /* A fresh READ STATUS: `st` is older than the moment the answer
             * became certain. */
            if (read_status() & txif[n])
            {
                s_cnt.tx_late++;
                TXTRACE(n, 'L');
                WITNESS(n, 'L');
            }
            else
            {
                s_cnt.tx_failed++;
                TXTRACE(n, 'F');
                WITNESS(n, 'F');
            }
            modify_reg(REG_CANINTF, (uint8_t)(INTF_TX0IF << n), 0x00);
            b->aborting = false;
            b->busy = false;    /* M7: free only once the outcome is read */
            continue;
        }

        if (st & busy[n])
        {
            TXTRACE(n, 'B');
            /* M8: past the bound from the frame's own stamp, wherever it
             * has got to: TXREQ cleared, nothing counted yet. */
            if (b->busy && (uint32_t)(s_now_ms - b->queued_at) > s_cfg.tx_max_age_ms)
            {
                modify_reg((uint8_t)(REG_TXB0CTRL + n * 0x10), TXB_TXREQ, 0x00);
                b->aborting = true;
                TXTRACE(n, 'X');
                /* After the clear, not from the top of the pass. */
                b->abort_us = now_us();
            }
            continue;
        }

        if (b->busy)
        {
            /* Idle without an abort: the chip clears TXREQ only on success,
             * which sets TXnIF (p15 s3.3). TXnIF clear here is not supposed
             * to happen: counted as unexplained and, with no sign it was
             * sent, as failed (M8). */
            if (!(st & txif[n]))
            {
                s_cnt.tx_unexplained++;
                s_cnt.tx_failed++;
                TXTRACE(n, 'U');
                WITNESS(n, 'U');
            }
            else
            {
                TXTRACE(n, 'C');
                WITNESS(n, 'C');
            }
            modify_reg(REG_CANINTF, (uint8_t)(INTF_TX0IF << n), 0x00);
            b->busy = false;
        }
    }

    /* M8: on every pass, whether or not a buffer is free, so a stale frame
     * never keeps a fresh one out of its ring slot. */
    {
        const uint16_t aged = age_head();
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
        pass.aged = aged;
#else
        (void)aged;
#endif
    }

    /*
     * M7, THE LOAD RULE (errata DS80000179H item 1): a buffer is requested
     * only while every lower-numbered buffer is free, and the highest such
     * buffer first. With TXP equal the chip sends the highest-numbered
     * waiting buffer first, so each request goes below every frame that
     * waits: the port never requests a buffer above one that waits, and
     * frames leave in load order. The free buffers that may be requested are
     * those below the lowest busy one. Free means booked by the loop above:
     * a frame that completed after `st` stays busy until the next pass, and
     * an abandoned one until its outcome is read (M8). So the port's own
     * view decides, with no fresh status read: a buffer the port counts
     * free has TXREQ clear.
     */
    int low = 0;
    while (low < 3 && !s_buf[low].busy)
    {
        low++;
    }
    for (int n = low - 1; n >= 0; n--)
    {
        if (s_tx.used == 0)
        {
            break;
        }
        /* The head is fresh: age_head() ran this pass, and every frame
         * behind it was stamped no earlier (M5). */
        slot_t f;
        ring_pop(&s_tx, &f);
        txbuf_t *b = &s_buf[n];
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
        {
            /* The other buffers holding a requested frame now, from the
             * chip's view; and those loaded in an earlier pass. The status
             * read is the witness's own. */
            const uint8_t st_now = read_status();
            uint8_t others = 0;
            uint8_t older = 0;
            for (int k = 0; k < 3; k++)
            {
                if (k == n || !(st_now & busy[k]))
                {
                    continue;
                }
                others++;
                if (s_buf[k].busy && s_wit_load_pass[k] < s_wit_pass)
                {
                    older++;
                }
            }
            if (others < 3)
            {
                s_wit_busy_hist[others]++;
            }
            if (older)
            {
                s_wit_older++;
            }
            s_wit_load_pass[n] = s_wit_pass;
        }
#endif
        load(n, &f.m);
        b->busy = true;
        b->queued_at = f.t_ms;      /* M8: the queue stamp, not now */
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
        pass.loaded++;
#endif
    }
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
    s_trace_passes++;
    if (s_trace_count < MCP2515_PORT_TRACE_N)
    {
        s_trace[s_trace_count++] = pass;
    }
#endif
}

void mcp2515_port_service(uint32_t now_ms)
{
    if (!s_up)
    {
        return;
    }
    s_now_ms = now_ms;

    /*
     * M11, RECEIVE ORDER. INT stays low while an enabled flag is set. With
     * no filters, buffer 1 fills only by rollover from a full buffer 0, so
     * a frame in buffer 1 is older than buffer 0's only if it rolled over
     * before buffer 0 was last freed:
     *   both flags set, buffer 0 not freed since: buffer 0 is older. Read
     *       buffer 0, then buffer 1;
     *   buffer 1 filled while buffer 0 was read: its frame rolled off the
     *       frame just read. Read buffer 1 before going round again.
     * So the status is read again at once after the buffer 0 read. This
     * holds while the gap from the end of that read to the status read is
     * shorter than two frames on the wire (about 280 us at 500 kbit/s).
     * Frames lost to an overrun are counted below; those delivered stay in
     * order.
     */
    for (uint32_t round = 0; round < RX_ROUNDS_MAX && gpio_get_level(s_irq) == 0; round++)
    {
        uint8_t st = read_status();
        if (!(st & (ST_RX0IF | ST_RX1IF)))
        {
            break;      /* INT low for something not enabled */
        }
        if (st & ST_RX0IF)
        {
            read_rx(0);
            st = read_status();
        }
        if (st & ST_RX1IF)
        {
            read_rx(1);
        }
    }

    drain_tx();

    const uint8_t eflg = read_reg(REG_EFLG);
    s_eflg = eflg;
    /* M9: one overrun flag per buffer, not a count: at most one each per
     * pass, a bound. Cleared on the chip so the next one shows. */
    if (eflg & (EFLG_RX0OVR | EFLG_RX1OVR))
    {
        if (eflg & EFLG_RX0OVR)
        {
            s_cnt.rx_overruns++;
        }
        if (eflg & EFLG_RX1OVR)
        {
            s_cnt.rx_overruns++;
        }
        modify_reg(REG_EFLG, EFLG_RX0OVR | EFLG_RX1OVR, 0x00);
    }
    /* M9: a bus error is each change of the other flags. The overrun flags
     * are left out of the value kept, or the next overrun would compare
     * equal. */
    const uint8_t stable = (uint8_t)(eflg & ~(EFLG_RX0OVR | EFLG_RX1OVR));
    if (stable != s_last_eflg)
    {
        s_last_eflg = stable;
        s_cnt.bus_errors++;
    }
    /* M10: the chip recovers by itself; bus-off while TXBO is set, each
     * entry counted once. */
    const bool off = (eflg & EFLG_TXBO) != 0;
    if (off && !s_bus_off)
    {
        s_cnt.bus_off_entries++;
    }
    s_bus_off = off;
}

void mcp2515_port_clock(uint32_t now_ms)
{
    s_clock_ms = now_ms;
}

/* ------------------------------------------------------ status -- */

esp_err_t mcp2515_port_status(mcp2515_port_status_t *out)
{
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    *out = s_cnt;
    out->up = s_up;
    out->bus_off = s_up && s_bus_off;
    out->eflg = s_up ? s_eflg : 0;
    out->tec = 0;
    out->rec = 0;
    if (s_up)
    {
        uint8_t c[2];
        read_regs(REG_TEC, c, 2);
        out->tec = c[0];
        out->rec = c[1];
    }
    out->rx_ring_used = s_rx.used;
    out->tx_ring_used = s_tx.used;
    out->tx_buffers_busy = 0;
    for (int n = 0; n < 3; n++)
    {
        if (s_buf[n].busy)
        {
            out->tx_buffers_busy++;
        }
    }
    return ESP_OK;
}

/* ------------------------------------------- the can_port backend -- */

static esp_err_t op_up(void *ctx)
{
    (void)ctx;
    return mcp2515_port_up();
}

static esp_err_t op_down(void *ctx)
{
    (void)ctx;
    return mcp2515_port_down();
}

static bool op_is_up(void *ctx)
{
    (void)ctx;
    return mcp2515_port_is_up();
}

/* Normal and listen-only; can_port's no-ACK self-test is not the chip's
 * internal loopback (mcp2515_port.h). */
static esp_err_t op_set_mode(void *ctx, can_port_mode_t mode)
{
    (void)ctx;
    if (mode == CAN_PORT_MODE_NORMAL)
    {
        return mcp2515_port_set_mode(MCP2515_PORT_MODE_NORMAL);
    }
    if (mode == CAN_PORT_MODE_LISTEN_ONLY)
    {
        return mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY);
    }
    return ESP_ERR_NOT_SUPPORTED;
}

static esp_err_t op_configure(void *ctx, const can_port_settings_t *s)
{
    (void)ctx;
    (void)s;
    return ESP_ERR_NOT_SUPPORTED;
}

/* Never waits: returning at once is within any bound the caller gives. */
static esp_err_t op_receive(void *ctx, twai_message_t *out, TickType_t wait)
{
    (void)ctx;
    (void)wait;
    return mcp2515_port_receive(out);
}

static esp_err_t op_send(void *ctx, const twai_message_t *m, TickType_t wait)
{
    (void)ctx;
    (void)wait;
    return mcp2515_port_send(m);
}

static void op_service(void *ctx)
{
    (void)ctx;
    mcp2515_port_service(s_clock_ms);
}

esp_err_t mcp2515_port_can_status(const mcp2515_port_status_t *s, can_port_status_t *out)
{
    if (s == NULL || out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    memset(out, 0, sizeof *out);
    out->state = !s->up ? CAN_PORT_STATE_DOWN
               : s->bus_off ? CAN_PORT_STATE_BUS_OFF
                            : CAN_PORT_STATE_RUNNING;
    out->tx_pending = s->tx_ring_used + s->tx_buffers_busy;
    out->rx_waiting = s->rx_ring_used;
    out->tec = s->tec;
    out->rec = s->rec;
    out->rx_queue_len = s_set_up ? s_cfg.rx_ring_len : 0;
    out->bus_off = s->bus_off;
    out->rx_frames = s->rx_taken;
    out->tx_frames = s->tx_queued;
    out->rx_lost_queue_full = s->rx_ring_full;
    out->rx_lost_overrun = s->rx_overruns;
    out->rx_lost = s->rx_ring_full + s->rx_overruns;
    out->rx_lost_is_bound = true;
    out->tx_dropped = s->tx_dropped;
    out->tx_refused = s->tx_refused;
    out->tx_failed = s->tx_failed;
    out->bus_errors = s->bus_errors;
    out->bus_off_entries = s->bus_off_entries;
    out->tx_discarded_teardown = s->tx_discarded_teardown;
    out->rx_discarded_teardown = s->rx_discarded_teardown;
    out->rx_flushed = s->rx_flushed;
    out->rx_high_water = s->rx_high_water;
    out->bring_ups = s->bring_ups;
    return ESP_OK;
}

static esp_err_t op_status(void *ctx, can_port_status_t *out)
{
    (void)ctx;
    if (out == NULL)
    {
        return ESP_ERR_INVALID_ARG;
    }
    mcp2515_port_status_t s;
    (void)mcp2515_port_status(&s);
    return mcp2515_port_can_status(&s, out);
}

static void op_flush_rx(void *ctx)
{
    (void)ctx;
    mcp2515_port_flush_rx();
}

const can_port_ops_t mcp2515_port_ops = {
    .name = "MCP2515",
    .up = op_up,
    .down = op_down,
    .is_up = op_is_up,
    .set_mode = op_set_mode,
    .configure = op_configure,
    .receive = op_receive,
    .send = op_send,
    .service = op_service,
    .status = op_status,
    .flush_rx = op_flush_rx,
};

/* --------------------------------------- the bench diagnostics -- */

#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
void mcp2515_port_trace_reset(void)
{
    s_trace_count = 0;
    s_trace_passes = 0;
}

const mcp2515_port_tx_pass_t *mcp2515_port_trace(void) { return s_trace; }
uint32_t mcp2515_port_trace_count(void) { return s_trace_count; }
uint32_t mcp2515_port_trace_passes(void) { return s_trace_passes; }
#endif

#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
void mcp2515_port_witness_reset(void)
{
    s_wit_count = 0;
    s_wit_total = 0;
    s_wit_loads = 0;
    s_wit_pass = 0;
    s_wit_multi = 0;
    s_wit_hi_seq = 0;
    s_wit_have_hi = false;
    s_wit_inv = 0;
    s_wit_max_disp = 0;
    s_wit_id_inv = 0;
    s_wit_id_over = 0;
    s_wit_id_used = 0;
    s_wit_older = 0;
    s_wit_xp_hi = 0;
    s_wit_xp_pass_hi = 0;
    s_wit_xp_pass = 0;
    s_wit_xp_inv = 0;
    s_wit_xp_max_disp = 0;
    s_wit_id_xp_inv = 0;
    memset(s_wit_busy_hist, 0, sizeof s_wit_busy_hist);
    memset(s_wit_load_pass, 0, sizeof s_wit_load_pass);
    memset(s_wit_id_key, 0, sizeof s_wit_id_key);
    memset(s_wit_id_last, 0, sizeof s_wit_id_last);
    memset(s_wit_id_xp_hi, 0, sizeof s_wit_id_xp_hi);
    memset(s_wit_id_xp_pass_hi, 0, sizeof s_wit_id_xp_pass_hi);
    memset(s_wit_id_xp_pass, 0, sizeof s_wit_id_xp_pass);
}

const mcp2515_port_completion_t *mcp2515_port_witness(void) { return s_wit; }
uint32_t mcp2515_port_witness_count(void) { return s_wit_count; }
uint32_t mcp2515_port_witness_completions(void) { return s_wit_total; }
uint32_t mcp2515_port_witness_loads(void) { return s_wit_loads; }
uint32_t mcp2515_port_witness_passes(void) { return s_wit_pass; }
uint32_t mcp2515_port_witness_multi_passes(void) { return s_wit_multi; }
uint32_t mcp2515_port_witness_inversions(void) { return s_wit_inv; }
uint32_t mcp2515_port_witness_max_displacement(void) { return s_wit_max_disp; }
uint32_t mcp2515_port_witness_id_inversions(void) { return s_wit_id_inv; }
uint32_t mcp2515_port_witness_id_overflow(void) { return s_wit_id_over; }
uint32_t mcp2515_port_witness_ids_tracked(void) { return s_wit_id_used; }
uint32_t mcp2515_port_witness_busy_at_load(uint8_t k) { return k < 3 ? s_wit_busy_hist[k] : 0; }
uint32_t mcp2515_port_witness_loads_with_older_pending(void) { return s_wit_older; }
uint32_t mcp2515_port_witness_cross_inversions(void) { return s_wit_xp_inv; }
uint32_t mcp2515_port_witness_cross_max_displacement(void) { return s_wit_xp_max_disp; }
uint32_t mcp2515_port_witness_cross_id_inversions(void) { return s_wit_id_xp_inv; }
#endif
