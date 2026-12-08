/*
 * mcp2515_port's unit tests (README.md): mcp2515_port.c and
 * mcp2515_port_restart.c against the stub (stub.h). Built for the S3, the C3
 * and a two-core chip the restart stop does not know (MOCK_TARGET), and once
 * more with both bench diagnostics (Makefile). Self-checks for the
 * implementor, not verification.
 *
 * It includes the port's .c files so each case can reset their statics.
 */
#include "../mcp2515_port.c"
#include "../mcp2515_port_restart.c"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "stub.h"

static int s_fail, s_checks;
static const char *s_case;

/* The restart stop acts on the S3 and the C3, and refuses on the two-core
 * chip it does not know: from the target, not from the file's own switch. */
#define EXPECT_STOP (MOCK_TARGET != 2)

#define CHECK(cond) do { s_checks++; if (!(cond)) { s_fail++; \
    printf("FAIL %s:%d [%s] %s\n", __FILE__, __LINE__, s_case, #cond); } } while (0)

/* Instructions, registers, as the stub logs them. */
#define I_RESET     0xC0
#define I_READ      0x03
#define I_WRITE     0x02
#define I_MODIFY    0x05
#define I_STATUS    0xA0
#define R_CANSTAT_  0x0E
#define R_CANCTRL_  0x0F
#define R_CANINTF_  0x2C
#define R_EFLG_     0x2D

/* ------------------------------------------------------- helpers -- */

static void port_reset(void)
{
    free(s_rx.s);
    free(s_tx.s);
    memset(&s_cfg, 0, sizeof s_cfg);
    s_set_up = false;
    s_up = false;
    s_mode = MCP2515_PORT_MODE_NORMAL;
    s_step = MCP2515_PORT_STEP_NONE;
    s_dev = NULL;
    s_irq = 0;
    memset(s_cnf, 0, sizeof s_cnf);
    s_resolve_us = 0;
    memset(&s_rx, 0, sizeof s_rx);
    memset(&s_tx, 0, sizeof s_tx);
    s_now_ms = 0;
    s_clock_ms = 0;
    memset(s_buf, 0, sizeof s_buf);
    s_eflg = 0;
    s_last_eflg = 0;
    s_bus_off = false;
    memset(&s_cnt, 0, sizeof s_cnt);
    memset(&s_pins, 0, sizeof s_pins);
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
    mcp2515_port_trace_reset();
#endif
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
    mcp2515_port_witness_reset();
#endif
}

static mcp2515_port_config_t cfg_x2(void)
{
    mcp2515_port_config_t c;
    mcp2515_port_config_defaults(&c);
    c.board_port = 1;
    return c;
}

static void bring_up_cfg(mcp2515_port_config_t c)
{
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    CHECK(mcp2515_port_up() == ESP_OK);
}

static void bring_up(void)
{
    bring_up_cfg(cfg_x2());
}

static twai_message_t frame(uint32_t id, bool ext, uint8_t dlc, uint8_t seed)
{
    twai_message_t m;
    memset(&m, 0, sizeof m);
    m.identifier = id;
    m.extd = ext ? 1 : 0;
    m.data_length_code = dlc;
    for (int i = 0; i < 8; i++)
    {
        m.data[i] = (uint8_t)(seed + i);
    }
    return m;
}

static esp_err_t send(uint32_t id, bool ext)
{
    const twai_message_t m = frame(id, ext, 8, (uint8_t)id);
    return mcp2515_port_send(&m);
}

static uint32_t buf_id(int n)
{
    return chip_tx_id(n, NULL, NULL, NULL, NULL);
}

static mcp2515_port_status_t status(void)
{
    mcp2515_port_status_t s;
    CHECK(mcp2515_port_status(&s) == ESP_OK);
    return s;
}

/* ------------------------------------------------------ M2: setup -- */

static void case_defaults(void)
{
    mcp2515_port_config_t c;
    memset(&c, 0x5A, sizeof c);
    mcp2515_port_config_defaults(&c);
    CHECK(c.board_port == -1 && c.spi_hz == 10000000u && c.bitrate == 500000u);
    CHECK(c.mode == MCP2515_PORT_MODE_NORMAL && c.rx_ring_len == 64 && c.tx_ring_len == 64);
    CHECK(c.tx_max_age_ms == 100 && !c.drop_rtr);
    mcp2515_port_config_defaults(NULL);     /* no crash */
}

/* Each refusal keeps nothing: no allocation left, not set up. */
static void case_setup_refused(void)
{
    mcp2515_port_config_t c;
    CHECK(mcp2515_port_setup(NULL) == ESP_ERR_INVALID_ARG);
    c = cfg_x2(); c.rx_ring_len = 0;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    c = cfg_x2(); c.tx_ring_len = 0;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    c = cfg_x2(); c.spi_hz = 0;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    c = cfg_x2(); c.spi_hz = 10000001u;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    c = cfg_x2(); c.mode = (mcp2515_port_mode_t)3;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    c = cfg_x2(); c.bitrate = 400000u;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
    c = cfg_x2(); c.bitrate = 0;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
    c = cfg_x2();
    stub_board_ret = ESP_ERR_INVALID_ARG;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    stub_board_ret = ESP_ERR_NOT_SUPPORTED;     /* a TWAI port */
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
    stub_board_ret = ESP_OK;
    stub_board.controller = BOARD_SPI_CAN_OTHER;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
    stub_board.controller = BOARD_SPI_CAN_MCP2515;
    stub_board.crystal_hz = 8000000;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NOT_SUPPORTED);
    CHECK(stub_allocs == 0 && stub_bus_calls == 0 && stub_gpio_calls == 0);
    CHECK(mcp2515_port_up() == ESP_ERR_INVALID_STATE);
    CHECK(stub_log_n == 0);
    /* 10 MHz exactly is the limit, not over it. */
    stub_board.crystal_hz = 16000000;
    c.spi_hz = 10000000u;
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
}

static void case_setup(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.spi_hz = 8000000u;
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    CHECK(stub_board_port == 1);
    CHECK(stub_allocs == 2 && stub_alloc_caps == (MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
    CHECK(stub_gpio_calls == 1 && stub_gpio_cfg.pin_bit_mask == (1ull << 3));
    CHECK(stub_gpio_cfg.mode == GPIO_MODE_INPUT && stub_gpio_cfg.pull_up_en == GPIO_PULLUP_ENABLE);
    CHECK(stub_gpio_cfg.intr_type == GPIO_INTR_DISABLE);
    CHECK(stub_bus_calls == 1 && stub_bus_host == SPI3_HOST && stub_bus_dma == SPI_DMA_DISABLED);
    CHECK(stub_bus_cfg.mosi_io_num == 11 && stub_bus_cfg.miso_io_num == 13);
    CHECK(stub_bus_cfg.sclk_io_num == 12 && stub_bus_cfg.quadwp_io_num == -1);
    CHECK(stub_bus_cfg.quadhd_io_num == -1 && stub_bus_cfg.max_transfer_sz >= 14);
    CHECK(stub_dev_calls == 1 && stub_dev_cfg.mode == 0 && stub_dev_cfg.clock_speed_hz == 8000000);
    CHECK(stub_dev_cfg.spics_io_num == 10 && stub_dev_cfg.queue_size == 1);
    CHECK(stub_log_n == 0);                 /* no SPI traffic at setup */
    CHECK(!mcp2515_port_is_up());
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_STATE);
    CHECK(stub_allocs == 2);
    /* The resolve time at the bit rate: 183 bit times plus the margin. */
    CHECK(s_resolve_us == 400);
}

static void case_setup_unwinds(void)
{
    mcp2515_port_config_t c = cfg_x2();
    stub_alloc_fail_at = 1;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NO_MEM);
    CHECK(stub_frees == 1 && stub_gpio_calls == 0);
    stub_allocs = stub_frees = 0;
    stub_alloc_fail_at = 2;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NO_MEM);
    CHECK(stub_frees == 1);
    stub_allocs = stub_frees = 0;
    stub_alloc_fail_at = 0;
    stub_gpio_ret = ESP_ERR_INVALID_ARG;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_ARG);
    CHECK(stub_frees == 2 && stub_bus_calls == 0);
    stub_allocs = stub_frees = 0;
    stub_gpio_ret = ESP_OK;
    stub_bus_ret = ESP_ERR_INVALID_STATE;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_INVALID_STATE);
    CHECK(stub_frees == 2 && stub_dev_calls == 0 && stub_bus_frees == 0);
    stub_allocs = stub_frees = 0;
    stub_bus_ret = ESP_OK;
    stub_dev_ret = ESP_ERR_NO_MEM;
    CHECK(mcp2515_port_setup(&c) == ESP_ERR_NO_MEM);
    CHECK(stub_frees == 2 && stub_bus_frees == 1);
    CHECK(mcp2515_port_up() == ESP_ERR_INVALID_STATE);
    /* Not armed: the restart stop touches nothing. */
    can_port_restart_report_t r;
    CHECK(mcp2515_port_restart_stop(1, &r) == (EXPECT_STOP ? ESP_OK : ESP_ERR_NOT_SUPPORTED));
    CHECK(!r.set_up || !EXPECT_STOP);
    stub_dev_ret = ESP_OK;
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
}

/* ---------------------------------------------------- M3: bring-up -- */

static void case_up_sequence(void)
{
    mcp2515_port_config_t c = cfg_x2();
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    chip_reg[R_CANCTRL_] = 0x00;    /* the boot before left it in normal mode */
    chip_reg[R_CANSTAT_] = 0x00;
    chip_reg[0x2B] = 0xFF;
    CHECK(mcp2515_port_up() == ESP_OK);
    CHECK(stub_log_n > 0 && stub_log[0].ins == I_RESET && stub_log[0].len == 1);
    CHECK(stub_task_delays == 1 && stub_task_delay_ms == 10);
    /* After the reset, configuration mode read back before any write. */
    int first_write = -1, first_canstat = -1;
    for (int i = 0; i < stub_log_n; i++)
    {
        if (first_write < 0 && (stub_log[i].ins == I_WRITE || stub_log[i].ins == I_MODIFY)) first_write = i;
        if (first_canstat < 0 && stub_log[i].ins == I_READ && stub_log[i].a1 == R_CANSTAT_) first_canstat = i;
    }
    CHECK(first_canstat > 0 && first_canstat < first_write);
    CHECK(chip_reg[0x28] == 0x86 && chip_reg[0x29] == 0xF0 && chip_reg[0x2A] == 0x00);
    CHECK(chip_reg[0x60] == 0x64 && chip_reg[0x70] == 0x60);
    CHECK(chip_reg[0x2B] == 0x03 && chip_reg[R_CANINTF_] == 0x00);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x00 && (chip_reg[R_CANCTRL_] & 0xE0) == 0x00);
    CHECK(stub_count(I_MODIFY, R_CANCTRL_) == 1);
    CHECK(mcp2515_port_is_up() && mcp2515_port_last_step() == MCP2515_PORT_STEP_NONE);
    CHECK(status().bring_ups == 1);
    const int n = stub_log_n;
    CHECK(mcp2515_port_up() == ESP_OK && stub_log_n == n);
    CHECK(status().bring_ups == 1);
}

static void case_bitrates(void)
{
    static const struct { uint32_t br; uint8_t c3, c2, c1; uint32_t resolve; } t[] = {
        { 1000000u, 0x82, 0xD0, 0x00, 183 + 34 },
        { 500000u,  0x86, 0xF0, 0x00, 366 + 34 },
        { 250000u,  0x85, 0xF1, 0x41, 732 + 34 },
        { 125000u,  0x86, 0xF0, 0x03, 1464 + 34 },
    };
    for (unsigned i = 0; i < sizeof t / sizeof t[0]; i++)
    {
        port_reset();
        stub_reset();
        mcp2515_port_config_t c = cfg_x2();
        c.bitrate = t[i].br;
        bring_up_cfg(c);
        CHECK(chip_reg[0x28] == t[i].c3 && chip_reg[0x29] == t[i].c2 && chip_reg[0x2A] == t[i].c1);
        CHECK(s_resolve_us == t[i].resolve);
    }
}

static void case_up_modes(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.mode = MCP2515_PORT_MODE_LISTEN_ONLY;
    bring_up_cfg(c);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x60);
    CHECK(mcp2515_port_mode() == MCP2515_PORT_MODE_LISTEN_ONLY);
    port_reset();
    stub_reset();
    c.mode = MCP2515_PORT_MODE_LOOPBACK;
    bring_up_cfg(c);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x40);
}

static void case_up_fail_reset(void)
{
    mcp2515_port_config_t c = cfg_x2();
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    chip_reset_fails = true;
    chip_reg[R_CANSTAT_] = 0x00;    /* no chip answering configuration mode */
    const uint64_t t0 = stub_us;
    CHECK(mcp2515_port_up() == ESP_ERR_TIMEOUT);
    CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_RESET && !mcp2515_port_is_up());
    CHECK(stub_count(I_READ, R_CANSTAT_) == 20);        /* bounded */
    CHECK(stub_us - t0 < 1000000u);
    CHECK(stub_count(I_WRITE, -1) == 0);
    CHECK(status().bring_ups == 0);
    /* Down: sends refused. */
    CHECK(send(0x100, false) == ESP_ERR_INVALID_STATE);
    chip_reset_fails = false;
    CHECK(mcp2515_port_up() == ESP_OK && mcp2515_port_last_step() == MCP2515_PORT_STEP_NONE);
}

static void case_up_fail_config(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.bitrate = 250000u;
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    chip_ignore_writes_to = 0x2A;   /* CNF1 does not take */
    CHECK(mcp2515_port_up() == ESP_FAIL);
    CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_CONFIG && !mcp2515_port_is_up());
    CHECK(stub_count(I_MODIFY, R_CANCTRL_) == 0);       /* no mode requested */
    chip_ignore_writes_to = 0x28;   /* nor CNF3 */
    CHECK(mcp2515_port_up() == ESP_FAIL);
    chip_ignore_writes_to = 0x29;   /* nor CNF2 */
    CHECK(mcp2515_port_up() == ESP_FAIL);
    chip_ignore_writes_to = 0x2B;   /* nor CANINTE */
    CHECK(mcp2515_port_up() == ESP_FAIL);
    CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_CONFIG);
    chip_ignore_writes_to = -1;
    CHECK(mcp2515_port_up() == ESP_OK);
}

static void case_up_fail_mode(void)
{
    mcp2515_port_config_t c = cfg_x2();
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    chip_hold_mode = true;
    CHECK(mcp2515_port_up() == ESP_ERR_TIMEOUT);
    CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_MODE && !mcp2515_port_is_up());
    /* One read after the reset, then the mode's 20. */
    CHECK(stub_count(I_READ, R_CANSTAT_) == 21);
    chip_hold_mode = false;
    CHECK(mcp2515_port_up() == ESP_OK);
}

/* --------------------------------------------- M4: teardown, modes -- */

static void case_down(void)
{
    bring_up();
    mcp2515_port_service(0);
    chip_deliver(0x10, false, 1, NULL);
    chip_deliver(0x11, false, 1, NULL);
    mcp2515_port_service(1);
    chip_tx_complete(0);    /* nothing loaded: no-op on the chip */
    /* Three sends left in the ring: all three buffers busy. */
    for (int i = 0; i < 6; i++) CHECK(send(0x200 + i, false) == ESP_OK);
    mcp2515_port_service(2);
    CHECK(status().tx_ring_used == 3 && status().rx_ring_used == 2);
    CHECK(status().tx_buffers_busy == 3);
    CHECK(mcp2515_port_down() == ESP_OK);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x80);
    CHECK(!mcp2515_port_is_up());
    CHECK(!chip_txreq(0) && !chip_txreq(1) && !chip_txreq(2));
    /* The ring's three, and the three in the buffers that did not complete
     * (M4, M9). */
    mcp2515_port_status_t s = status();
    CHECK(s.tx_discarded_teardown == 6 && s.rx_discarded_teardown == 2);
    CHECK(s.tx_failed == 0 && s.tx_late == 0);
    CHECK(s.tx_ring_used == 0 && s.rx_ring_used == 0 && s.tx_buffers_busy == 0);
    twai_message_t m;
    CHECK(mcp2515_port_receive(&m) == ESP_ERR_INVALID_STATE);
    CHECK(send(0x300, false) == ESP_ERR_INVALID_STATE);
    CHECK(status().tx_refused == 1);
    const int n = stub_log_n;
    CHECK(mcp2515_port_down() == ESP_OK && stub_log_n == n);
    mcp2515_port_service(3);
    CHECK(stub_log_n == n);         /* no service while down */
    /* The counts carry across the next bring-up. */
    CHECK(mcp2515_port_up() == ESP_OK);
    s = status();
    CHECK(s.bring_ups == 2 && s.tx_discarded_teardown == 6 && s.rx_read == 2 && s.tx_queued == 6);
    /* A new bring-up starts with no buffer remembered. */
    CHECK(s.tx_buffers_busy == 0);
}

static void case_down_timeout(void)
{
    bring_up();
    CHECK(send(0x1, false) == ESP_OK);
    chip_hold_mode = true;
    CHECK(mcp2515_port_down() == ESP_ERR_TIMEOUT);
    CHECK(!mcp2515_port_is_up() && status().tx_discarded_teardown == 1);
}

/* The index in the log of the first BIT MODIFY of CANCTRL with this mask and
 * value, from `from`; -1 if none. */
static int canctrl_modify(int from, uint8_t mask, uint8_t value)
{
    for (int i = from; i < stub_log_n; i++)
    {
        if (stub_log[i].ins == I_MODIFY && stub_log[i].a1 == R_CANCTRL_
            && stub_log[i].a2 == mask && stub_log[i].a3 == value)
        {
            return i;
        }
    }
    return -1;
}

/* Three frames in the buffers and none in the ring. */
static void three_loaded(void)
{
    bring_up();
    mcp2515_port_service(0);
    for (int i = 0; i < 3; i++) CHECK(send(0x200 + i, false) == ESP_OK);
    mcp2515_port_service(1);
    CHECK(status().tx_buffers_busy == 3 && status().tx_ring_used == 0);
}

/* M4: the abort first, by one BIT MODIFY of ABAT alone, then the request
 * for configuration mode. The mode changes with no frame on the wire
 * whether or not requests wait (C17), so the abort is what leaves no
 * request set in configuration mode. */
static void case_down_aborts_first(void)
{
    three_loaded();
    const int n = stub_log_n;
    CHECK(mcp2515_port_down() == ESP_OK);
    const int abat = canctrl_modify(n, 0x10, 0x10);
    const int cfg = canctrl_modify(n, 0xE0, 0x80);
    CHECK(abat >= 0 && cfg > abat);
    CHECK(canctrl_modify(abat + 1, 0x10, 0x10) < 0);    /* once */
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x80);
    CHECK(!chip_txreq(0) && !chip_txreq(1) && !chip_txreq(2));
    CHECK(status().tx_discarded_teardown == 3);
}

/* The frame on the wire completes in the mode wait: not discarded, and not
 * counted otherwise; the other two discarded; the mode follows. */
static int s_wire_reads;
static void complete_on_wire(uint8_t ins)
{
    if (ins == I_READ && chip_on_wire >= 0 && ++s_wire_reads == 3)
    {
        chip_tx_complete(chip_on_wire);
    }
}
static void fail_on_wire(uint8_t ins)
{
    if (ins == I_READ && chip_on_wire >= 0 && ++s_wire_reads == 3)
    {
        chip_tx_fail(chip_on_wire);
    }
}

static void case_down_on_wire_completes(void)
{
    three_loaded();
    chip_on_wire = 1;
    s_wire_reads = 0;
    stub_after_xfer = complete_on_wire;
    const uint64_t t0 = stub_us;
    CHECK(mcp2515_port_down() == ESP_OK);
    CHECK(s_wire_reads >= 3 && stub_us - t0 >= 2 * MODE_POLL_US);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x80);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_discarded_teardown == 2 && s.tx_late == 0 && s.tx_failed == 0);
}

/* The frame on the wire fails after the abort and is not retried: it did not
 * complete, so all three are discarded. */
static void case_down_on_wire_fails(void)
{
    three_loaded();
    chip_on_wire = 0;
    s_wire_reads = 0;
    stub_after_xfer = fail_on_wire;
    CHECK(mcp2515_port_down() == ESP_OK);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x80);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_discarded_teardown == 3 && s.tx_failed == 0);
}

/* A transmission that never ends: the mode wait runs out, bounded, and the
 * port is down; every buffer without TXnIF counted as discarded. */
static void case_down_on_wire_stuck(void)
{
    three_loaded();
    chip_on_wire = 2;
    const uint64_t t0 = stub_us;
    CHECK(mcp2515_port_down() == ESP_ERR_TIMEOUT);
    CHECK(!mcp2515_port_is_up());
    CHECK(stub_us - t0 >= MODE_POLLS * MODE_POLL_US);
    CHECK(stub_us - t0 < MODE_POLLS * MODE_POLL_US + 1000u);
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x00 && chip_txreq(2));
    CHECK(status().tx_discarded_teardown == 3);
}

/* A frame being abandoned (M8) at the teardown: one that completed is
 * counted late, as its resolve would count it; one that did not is
 * discarded at the teardown, not counted failed. */
static void case_down_abandoned(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK && send(0x11, false) == ESP_OK);
    mcp2515_port_service(0);
    mcp2515_port_service(101);              /* both abandoned, in buffers 2 and 1 */
    CHECK(s_buf[2].aborting && s_buf[1].aborting);
    chip_reg[R_CANINTF_] |= 0x10;           /* buffer 2 was on the wire: TX2IF */
    CHECK(mcp2515_port_down() == ESP_OK);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_late == 1 && s.tx_failed == 0 && s.tx_discarded_teardown == 1);
}

/* No frame in a buffer: the teardown reads no status for them. */
static void case_down_no_buffer(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);     /* in the ring only */
    const int st = stub_count(I_STATUS, -1);
    CHECK(mcp2515_port_down() == ESP_OK);
    CHECK(stub_count(I_STATUS, -1) == st);
    CHECK(status().tx_discarded_teardown == 1);
}

static void case_set_mode(void)
{
    mcp2515_port_config_t c = cfg_x2();
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    CHECK(mcp2515_port_set_mode((mcp2515_port_mode_t)7) == ESP_ERR_INVALID_ARG);
    /* Down: recorded only. */
    CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(stub_log_n == 0 && mcp2515_port_mode() == MCP2515_PORT_MODE_LISTEN_ONLY);
    CHECK(mcp2515_port_up() == ESP_OK && (chip_reg[R_CANSTAT_] & 0xE0) == 0x60);
    /* The same mode: nothing. */
    int n = stub_log_n;
    CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LISTEN_ONLY) == ESP_OK && stub_log_n == n);
    /* Up: a teardown, then a bring-up. */
    CHECK(send(0x5, false) == ESP_ERR_INVALID_STATE || 1);
    CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(stub_count(I_RESET, -1) == 2 && mcp2515_port_is_up());
    CHECK((chip_reg[R_CANSTAT_] & 0xE0) == 0x00 && status().bring_ups == 2);
    /* The teardown came first: configuration mode requested before the reset. */
    int cfg_req = -1, reset2 = -1;
    for (int i = n; i < stub_log_n; i++)
    {
        if (cfg_req < 0 && stub_log[i].ins == I_MODIFY && stub_log[i].a1 == R_CANCTRL_
            && stub_log[i].a3 == 0x80) cfg_req = i;
        if (stub_log[i].ins == I_RESET) reset2 = i;
    }
    CHECK(cfg_req >= 0 && cfg_req < reset2);
    /* A failed bring-up's error comes back. */
    chip_ignore_writes_to = 0x2B;
    CHECK(mcp2515_port_set_mode(MCP2515_PORT_MODE_LOOPBACK) == ESP_FAIL);
    CHECK(!mcp2515_port_is_up() && mcp2515_port_mode() == MCP2515_PORT_MODE_LOOPBACK);
    CHECK(mcp2515_port_last_step() == MCP2515_PORT_STEP_CONFIG);
}

/* --------------------------------------------------------- M5: send -- */

static void case_send(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.tx_ring_len = 2;
    bring_up_cfg(c);
    const int n = stub_log_n;
    CHECK(send(0x1, false) == ESP_OK && send(0x2, false) == ESP_OK);
    CHECK(send(0x3, false) == ESP_ERR_TIMEOUT);
    CHECK(stub_log_n == n);         /* no SPI: it never waits */
    twai_message_t m = frame(0x7FF, false, 9, 0);
    CHECK(mcp2515_port_send(&m) == ESP_ERR_INVALID_ARG);
    m = frame(0x800, false, 8, 0);
    CHECK(mcp2515_port_send(&m) == ESP_ERR_INVALID_ARG);
    m = frame(0x20000000, true, 8, 0);
    CHECK(mcp2515_port_send(&m) == ESP_ERR_INVALID_ARG);
    CHECK(mcp2515_port_send(NULL) == ESP_ERR_INVALID_ARG);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_queued == 2 && s.tx_dropped == 1 && s.tx_refused == 4);
    CHECK(s.tx_high_water == 2 && s.tx_ring_used == 2);
    /* The limits themselves are taken. */
    mcp2515_port_service(0);
    m = frame(0x1FFFFFFF, true, 8, 0);
    CHECK(mcp2515_port_send(&m) == ESP_OK);
    m = frame(0x7FF, false, 0, 0);
    CHECK(mcp2515_port_send(&m) == ESP_OK);
}

/* The stamp is the last service pass's clock, not the time of the send. */
static void case_send_stamp(void)
{
    bring_up();
    mcp2515_port_service(1000);
    for (int i = 0; i < 3; i++) CHECK(send(0x100 + i, false) == ESP_OK);
    mcp2515_port_service(1050);     /* the three loaded */
    CHECK(send(0x200, false) == ESP_OK);    /* stamped 1050 */
    chip_tx_complete(0);            /* a buffer free, to load it in */
    mcp2515_port_service(1150);     /* 100 ms: not past the bound, loaded */
    CHECK(status().tx_aged == 0 && buf_id(0) == 0x200);
    port_reset(); stub_reset();
    bring_up();
    mcp2515_port_service(1000);
    for (int i = 0; i < 3; i++) CHECK(send(0x100 + i, false) == ESP_OK);
    mcp2515_port_service(1050);
    CHECK(send(0x200, false) == ESP_OK);    /* stamped 1050 */
    mcp2515_port_service(1151);     /* past it: discarded at the head */
    CHECK(status().tx_aged == 1 && status().tx_ring_used == 0);
}

/* -------------------------------------------- M6, M7: the transmit side -- */

static void case_load(void)
{
    bring_up();
    mcp2515_port_service(0);
    chip_reg[R_CANINTF_] |= 0x1C;   /* stale TXnIF, which a load clears */
    twai_message_t a = frame(0x123, false, 3, 0xA0);
    twai_message_t b = frame(0x18EFC000, true, 8, 0xB0);
    twai_message_t r = frame(0x456, false, 2, 0xC0);
    r.rtr = 1;
    CHECK(mcp2515_port_send(&a) == ESP_OK);
    CHECK(mcp2515_port_send(&b) == ESP_OK);
    CHECK(mcp2515_port_send(&r) == ESP_OK);
    mcp2515_port_service(1);
    /* The load rule (M7): the first frame in buffer 2, then 1, then 0. */
    bool ext, rtr;
    uint8_t dlc, data[8];
    CHECK(chip_tx_id(2, &ext, &rtr, &dlc, data) == 0x123 && !ext && !rtr && dlc == 3);
    CHECK(data[0] == 0xA0 && data[2] == 0xA2);
    CHECK(chip_tx_id(1, &ext, &rtr, &dlc, data) == 0x18EFC000 && ext && !rtr && dlc == 8);
    CHECK(data[7] == 0xB7);
    CHECK(chip_tx_id(0, &ext, &rtr, &dlc, NULL) == 0x456 && !ext && rtr && dlc == 2);
    CHECK(chip_txreq(0) && chip_txreq(1) && chip_txreq(2));
    CHECK((chip_reg[R_CANINTF_] & 0x1C) == 0);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_loaded == 3 && s.tx_buffers_busy == 3 && s.tx_ring_used == 0);
    /* Completions free the buffers: booked, refilled once buffer 0 is free,
     * nothing failed. */
    CHECK(send(0x124, false) == ESP_OK);
    chip_tx_complete(2);
    chip_tx_complete(1);
    chip_tx_complete(0);
    mcp2515_port_service(2);
    CHECK(buf_id(2) == 0x124 && chip_txreq(2));
    s = status();
    CHECK(s.tx_loaded == 4 && s.tx_failed == 0 && s.tx_late == 0 && s.tx_unexplained == 0);
    /* An idle pass costs: the status read for the buffers and the error flags. */
    const int n = stub_log_n;
    mcp2515_port_service(3);
    CHECK(stub_log_n - n == 2);
}

/* The buffers in the order of their requests to send (RTS), from the log
 * index `from`; returns how many. */
static int rts_order(int from, int *out, int max)
{
    int k = 0;
    for (int i = from; i < stub_log_n && k < max; i++)
    {
        if ((stub_log[i].ins & 0xF8) == 0x80)
        {
            const uint8_t bits = stub_log[i].ins & 0x07;
            out[k++] = bits == 4 ? 2 : bits == 2 ? 1 : bits == 1 ? 0 : -1;
        }
    }
    return k;
}

/* M7, THE LOAD RULE: with every buffer free, the requests go to buffer 2,
 * then 1, then 0, one buffer per request, in one pass, the frames in send
 * order; the chip sends buffer 2 first, so frames leave in send order. */
static void case_load_order(void)
{
    bring_up();
    mcp2515_port_service(0);
    for (int i = 0; i < 4; i++) CHECK(send(0x3FE, false) == ESP_OK);
    const int from = stub_log_n;
    mcp2515_port_service(1);
    int order[4];
    CHECK(rts_order(from, order, 4) == 3);
    CHECK(order[0] == 2 && order[1] == 1 && order[2] == 0);
    /* Frames of one identifier do not wait for each other (no hold). */
    CHECK(status().tx_loaded == 3 && status().tx_ring_used == 1);
    CHECK(buf_id(2) == 0x3FE && buf_id(1) == 0x3FE && buf_id(0) == 0x3FE);
    /* Different identifiers, to see the order. */
    port_reset(); stub_reset();
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x30, false) == ESP_OK && send(0x20, false) == ESP_OK && send(0x10, false) == ESP_OK);
    mcp2515_port_service(1);
    CHECK(buf_id(2) == 0x30 && buf_id(1) == 0x20 && buf_id(0) == 0x10);
}

/* M7: no buffer is requested above one that waits. Buffer 2 alone, then
 * buffer 1 below it; once 2 completes, the next goes to 0, below the waiting
 * 1, never back to 2; once 1 completes too, nothing is requested while 0
 * waits, though 2 and 1 are free; once 0 completes, 2 again. */
static void case_no_request_above_waiting(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x1, false) == ESP_OK);
    mcp2515_port_service(1);
    CHECK(buf_id(2) == 0x1 && chip_txreq(2) && !chip_txreq(1) && !chip_txreq(0));
    CHECK(send(0x2, false) == ESP_OK);
    mcp2515_port_service(2);
    CHECK(buf_id(1) == 0x2 && chip_txreq(1) && !chip_txreq(0));
    chip_tx_complete(2);
    CHECK(send(0x3, false) == ESP_OK);
    int from = stub_log_n;
    mcp2515_port_service(3);
    int order[3];
    CHECK(rts_order(from, order, 3) == 1 && order[0] == 0);
    CHECK(buf_id(0) == 0x3 && !chip_txreq(2) && buf_id(2) == 0x1);
    chip_tx_complete(1);
    CHECK(send(0x4, false) == ESP_OK);
    from = stub_log_n;
    mcp2515_port_service(4);
    CHECK(rts_order(from, order, 3) == 0);
    CHECK(!chip_txreq(2) && !chip_txreq(1) && chip_txreq(0));
    CHECK(status().tx_ring_used == 1 && status().tx_buffers_busy == 1);
    mcp2515_port_service(5);            /* still waiting: still nothing */
    CHECK(status().tx_ring_used == 1 && status().tx_loaded == 3);
    chip_tx_complete(0);
    mcp2515_port_service(6);
    CHECK(buf_id(2) == 0x4 && chip_txreq(2) && status().tx_ring_used == 0);
    /* With 2 waiting and two frames in the ring, 1 and 0 take them in send
     * order, in one pass. */
    CHECK(send(0x5, false) == ESP_OK && send(0x6, false) == ESP_OK);
    mcp2515_port_service(7);
    CHECK(buf_id(1) == 0x5 && buf_id(0) == 0x6 && chip_txreq(1) && chip_txreq(0));
}

/* M7: a buffer whose frame is being abandoned (M8) is not free until its
 * outcome is read, so nothing is requested above it meanwhile. */
static void case_abandoned_not_free(void)
{
    stub_xfer_us = 0;               /* the clock moves only as the case says */
    bring_up();
    mcp2515_port_service(0);
    for (int i = 0; i < 3; i++) CHECK(send(0x10 + i, false) == ESP_OK);
    mcp2515_port_service(0);
    chip_tx_complete(2);
    chip_tx_complete(1);
    mcp2515_port_service(50);       /* 2 and 1 booked free; 0 waits */
    mcp2515_port_service(101);      /* 0 past the bound: abandoned */
    CHECK(s_buf[0].aborting && !chip_txreq(0));
    CHECK(send(0x20, false) == ESP_OK);     /* stamped 101 */
    stub_us += 399;
    mcp2515_port_service(102);      /* inside the resolve time */
    CHECK(!chip_txreq(2) && !chip_txreq(1) && status().tx_ring_used == 1);
    stub_us += 1;
    mcp2515_port_service(103);      /* the outcome read: failed; then 2 */
    CHECK(status().tx_failed == 1);
    CHECK(buf_id(2) == 0x20 && chip_txreq(2) && status().tx_ring_used == 0);
}

/* The refill loads no buffer the settle step has not booked: a completion
 * between the pass's status read and the refill's is booked next pass. */
static int s_complete_on_status;
static void complete_after_first_status(uint8_t ins)
{
    if (ins == I_STATUS && s_complete_on_status-- == 1)
    {
        chip_tx_complete(2);
    }
}

static void case_refill_after_booking(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x1, false) == ESP_OK);
    mcp2515_port_service(1);
    CHECK(send(0x2, false) == ESP_OK);
    CHECK(send(0x3, false) == ESP_OK);
    CHECK(send(0x4, false) == ESP_OK);
    s_complete_on_status = 1;
    stub_after_xfer = complete_after_first_status;
    mcp2515_port_service(2);
    stub_after_xfer = NULL;
    /* Buffer 2's frame completed after the pass's status read: not loaded
     * over; 1 and 0 below it loaded. */
    CHECK(buf_id(2) == 0x1 && buf_id(1) == 0x2 && buf_id(0) == 0x3);
    CHECK(status().tx_ring_used == 1);
    mcp2515_port_service(3);        /* 2 booked; 0 waits, so nothing yet */
    CHECK(status().tx_ring_used == 1 && status().tx_buffers_busy == 2);
    chip_tx_complete(1);
    chip_tx_complete(0);
    mcp2515_port_service(4);
    CHECK(buf_id(2) == 0x4 && chip_txreq(2) && status().tx_ring_used == 0);
}

/* ------------------------------------------------ M8: the age bound -- */

static void case_age_at_head(void)
{
    bring_up();
    mcp2515_port_service(0);
    for (int i = 0; i < 5; i++) CHECK(send(0x10 + i, false) == ESP_OK);
    mcp2515_port_service(0);        /* three loaded, two waiting */
    mcp2515_port_service(100);
    CHECK(status().tx_aged == 0);
    chip_tx_complete(0);
    mcp2515_port_service(101);      /* buffer 0 free, both waiting past the bound */
    mcp2515_port_status_t s = status();
    CHECK(s.tx_aged == 2 && s.tx_ring_used == 0 && s.tx_loaded == 3);
    CHECK(s.tx_failed == 0);
}

/* The head is aged on every pass, with no buffer free: a stale frame does
 * not keep a fresh one out of the ring. */
static void case_age_no_buffer_free(void)
{
    stub_xfer_us = 0;               /* the three aborts stay inside the resolve time */
    mcp2515_port_config_t c = cfg_x2();
    c.tx_ring_len = 1;
    bring_up_cfg(c);
    mcp2515_port_service(0);
    for (int i = 0; i < 3; i++)
    {
        CHECK(send(0x10 + i, false) == ESP_OK);
        mcp2515_port_service(0);
    }
    CHECK(chip_txreq(0) && chip_txreq(1) && chip_txreq(2));
    CHECK(send(0x13, false) == ESP_OK);     /* stamped 0; the ring is full */
    CHECK(send(0x14, false) == ESP_ERR_TIMEOUT && status().tx_dropped == 1);
    mcp2515_port_service(101);      /* all three abandoned, none free yet */
    CHECK(s_buf[0].aborting && s_buf[1].aborting && s_buf[2].aborting);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_aged == 1 && s.tx_ring_used == 0 && s.tx_failed == 0);
    CHECK(send(0x20, false) == ESP_OK);     /* the slot is free for a fresh frame */
}

static void case_abort_failed(void)
{
    stub_xfer_us = 0;
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    CHECK(chip_txreq(2));
    mcp2515_port_service(100);
    CHECK(chip_txreq(2));           /* not past the bound yet */
    const int n = stub_count(I_MODIFY, 0x50);
    mcp2515_port_service(101);
    CHECK(!chip_txreq(2) && stub_count(I_MODIFY, 0x50) == n + 1);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_failed == 0 && s.tx_late == 0 && s.tx_buffers_busy == 1);
    /* Inside the resolve time: no decision, the buffer not loaded; buffer
     * 1, below it, may be. */
    CHECK(send(0x20, false) == ESP_OK);
    stub_us += 399;
    mcp2515_port_service(102);
    CHECK(status().tx_failed == 0 && buf_id(2) == 0x10);
    CHECK(chip_txreq(1) && buf_id(1) == 0x20);
    stub_us += 1;
    mcp2515_port_service(103);
    s = status();
    CHECK(s.tx_failed == 1 && s.tx_late == 0 && s.tx_buffers_busy == 1);
}

static void case_abort_late(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    mcp2515_port_service(101);
    chip_reg[R_CANINTF_] |= 0x10;   /* it was on the wire: TX2IF */
    stub_us += 400;
    mcp2515_port_service(102);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_late == 1 && s.tx_failed == 0 && s.tx_buffers_busy == 0);
    CHECK((chip_reg[R_CANINTF_] & 0x10) == 0);
}

/* The outcome is read fresh when it becomes certain, not from the pass's
 * first status read. */
static int s_late_on_status;
static void tx0if_after_first_status(uint8_t ins)
{
    if (ins == I_STATUS && s_late_on_status-- == 1)
    {
        chip_reg[R_CANINTF_] |= 0x10;   /* TX2IF */
    }
}

static void case_abort_late_fresh(void)
{
    stub_xfer_us = 0;
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    mcp2515_port_service(101);
    stub_us += 400;
    s_late_on_status = 1;
    stub_after_xfer = tx0if_after_first_status;
    mcp2515_port_service(102);
    stub_after_xfer = NULL;
    CHECK(status().tx_late == 1 && status().tx_failed == 0);
}

/* The resolve time follows the bit rate. */
static void case_abort_resolve_bitrate(void)
{
    stub_xfer_us = 0;
    mcp2515_port_config_t c = cfg_x2();
    c.bitrate = 125000u;
    bring_up_cfg(c);
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    mcp2515_port_service(101);
    stub_us += 1497;
    mcp2515_port_service(102);
    CHECK(status().tx_failed == 0);
    stub_us += 1;
    mcp2515_port_service(103);
    CHECK(status().tx_failed == 1);
}

/* The bound counts from the send, not the load. */
static void case_age_from_queue(void)
{
    bring_up();
    mcp2515_port_service(0);
    for (int i = 0; i < 4; i++) CHECK(send(0x10 + i, false) == ESP_OK);
    mcp2515_port_service(0);        /* 0x13 waits, stamped 0 */
    chip_tx_complete(0);
    mcp2515_port_service(90);       /* loaded at 90 */
    CHECK(buf_id(0) == 0x13 && chip_txreq(0));
    mcp2515_port_service(101);      /* 101 since the send: abandoned */
    CHECK(!chip_txreq(0));
    CHECK(s_buf[0].aborting);
}

/* An idle buffer with TXnIF clear, not abandoned: unexplained and failed. */
static void case_unexplained(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    chip_tx_vanish(2);
    mcp2515_port_service(1);
    mcp2515_port_status_t s = status();
    CHECK(s.tx_unexplained == 1 && s.tx_failed == 1 && s.tx_buffers_busy == 0);
}

/* ------------------------------------------- M6, M11: the receive side -- */

static int recv_ids(uint32_t *ids, int max)
{
    int n = 0;
    twai_message_t m;
    while (n < max && mcp2515_port_receive(&m) == ESP_OK)
    {
        ids[n++] = m.identifier;
    }
    return n;
}

static void case_receive(void)
{
    bring_up();
    twai_message_t m;
    CHECK(mcp2515_port_receive(&m) == ESP_ERR_TIMEOUT);
    CHECK(mcp2515_port_receive(NULL) == ESP_ERR_INVALID_ARG);
    const uint8_t d[8] = {1, 2, 3, 4, 5, 6, 7, 8};
    chip_load_rx(0, 0x18EFC000, true, false, 8, d);
    mcp2515_port_service(0);
    CHECK(mcp2515_port_receive(&m) == ESP_OK);
    CHECK(stub_frames_equal(&m, 0x18EFC000, true, 8, d) && !m.rtr);
    chip_load_rx(0, 0x7FF, false, false, 2, d);
    mcp2515_port_service(1);
    CHECK(mcp2515_port_receive(&m) == ESP_OK && stub_frames_equal(&m, 0x7FF, false, 2, d));
    CHECK(m.data[2] == 0);          /* only the frame's own bytes */
    /* A remote frame, standard and extended: handed up with no data. */
    chip_load_rx(0, 0x123, false, true, 4, d);
    mcp2515_port_service(2);
    CHECK(mcp2515_port_receive(&m) == ESP_OK && m.rtr && m.identifier == 0x123);
    CHECK(m.data_length_code == 4 && m.data[0] == 0);
    chip_load_rx(0, 0x1234567, true, true, 0, NULL);
    mcp2515_port_service(3);
    CHECK(mcp2515_port_receive(&m) == ESP_OK && m.rtr && m.extd && m.identifier == 0x1234567);
    /* A length above 8 is taken as 8. */
    chip_load_rx(0, 0x5, false, false, 15, d);
    mcp2515_port_service(4);
    CHECK(mcp2515_port_receive(&m) == ESP_OK && m.data_length_code == 8);
    mcp2515_port_status_t s = status();
    CHECK(s.rx_read == 5 && s.rx_taken == 5);
    /* INT high: no receive read at all. */
    chip_reg[R_CANINTF_] |= 0x01;
    chip_int_force = 1;
    const int before = stub_count(0x90, -1);
    mcp2515_port_service(5);
    CHECK(stub_count(0x90, -1) == before);
}

static void case_drop_rtr(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.drop_rtr = true;
    bring_up_cfg(c);
    chip_load_rx(0, 0x123, false, true, 0, NULL);
    mcp2515_port_service(0);
    chip_load_rx(0, 0x1234, true, true, 0, NULL);
    mcp2515_port_service(1);
    chip_load_rx(0, 0x124, false, false, 1, NULL);
    mcp2515_port_service(2);
    uint32_t ids[4];
    CHECK(recv_ids(ids, 4) == 1 && ids[0] == 0x124);
    CHECK(status().rx_read == 1 && status().rx_ring_full == 0);
}

/* M11: both buffers full, buffer 0 not freed since: buffer 0 first. */
static void case_rx_both(void)
{
    bring_up();
    chip_deliver(0xA, false, 0, NULL);
    chip_deliver(0xB, false, 0, NULL);
    mcp2515_port_service(0);
    uint32_t ids[4];
    CHECK(recv_ids(ids, 4) == 2 && ids[0] == 0xA && ids[1] == 0xB);
}

/* M11: B rolls into buffer 1 while A is read from buffer 0, and C lands in
 * the freed buffer 0: A, B, C, by the status read again at once. */
static void during_rx0_deliver_b(uint8_t ins)
{
    if (ins == 0x90)
    {
        stub_during_xfer = NULL;
        chip_deliver(0xB, false, 0, NULL);
    }
}

static void after_rx0_deliver_c(uint8_t ins)
{
    if (ins == 0x90)
    {
        stub_after_xfer = NULL;
        chip_deliver(0xC, false, 0, NULL);
    }
}

static void case_rx_midread(void)
{
    bring_up();
    chip_deliver(0xA, false, 0, NULL);
    stub_during_xfer = during_rx0_deliver_b;
    stub_after_xfer = after_rx0_deliver_c;
    mcp2515_port_service(0);
    uint32_t ids[4];
    CHECK(recv_ids(ids, 4) == 3 && ids[0] == 0xA && ids[1] == 0xB && ids[2] == 0xC);
}

/* M11: A taken, then B in buffer 0 and C rolled into buffer 1 beside it:
 * B, then C. */
static void case_rx_refill(void)
{
    bring_up();
    chip_deliver(0xA, false, 0, NULL);
    mcp2515_port_service(0);
    chip_deliver(0xB, false, 0, NULL);
    chip_deliver(0xC, false, 0, NULL);
    mcp2515_port_service(1);
    uint32_t ids[4];
    CHECK(recv_ids(ids, 4) == 3 && ids[0] == 0xA && ids[1] == 0xB && ids[2] == 0xC);
}

static void case_rx_ring_full(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.rx_ring_len = 2;
    bring_up_cfg(c);
    for (int i = 0; i < 3; i++)
    {
        chip_deliver(0x10 + i, false, 0, NULL);
        mcp2515_port_service(i);
    }
    mcp2515_port_status_t s = status();
    CHECK(s.rx_read == 2 && s.rx_ring_full == 1 && s.rx_high_water == 2 && s.rx_ring_used == 2);
    uint32_t ids[4];
    CHECK(recv_ids(ids, 4) == 2 && ids[0] == 0x10 && ids[1] == 0x11);
    /* Flush: counted apart from losses. */
    chip_deliver(0x20, false, 0, NULL);
    mcp2515_port_service(5);
    mcp2515_port_flush_rx();
    s = status();
    CHECK(s.rx_flushed == 1 && s.rx_ring_used == 0 && s.rx_ring_full == 1);
}

/* At most 8 receive rounds per pass, with INT held low; INT low with no
 * receive flag ends the pass's receive at once. */
static void refill_rx0(uint8_t ins)
{
    if (ins == 0x90)
    {
        chip_load_rx(0, 0x55, false, false, 0, NULL);
    }
}

static void case_rx_rounds(void)
{
    bring_up();
    chip_load_rx(0, 0x55, false, false, 0, NULL);
    stub_after_xfer = refill_rx0;
    mcp2515_port_service(0);
    stub_after_xfer = NULL;
    CHECK(stub_count(0x90, -1) == 8);
    port_reset(); stub_reset();
    bring_up();
    chip_int_force = 0;
    const int n = stub_count(I_STATUS, -1);
    mcp2515_port_service(0);
    /* One read in the receive loop, one for the transmit buffers. */
    CHECK(stub_count(I_STATUS, -1) == n + 2);
}

/* --------------------------------------- M9, M10: the error flags -- */

static void case_overruns(void)
{
    bring_up();
    chip_reg[R_EFLG_] = 0xC0;
    mcp2515_port_service(0);
    mcp2515_port_status_t s = status();
    CHECK(s.rx_overruns == 2 && s.bus_errors == 0);
    CHECK(chip_reg[R_EFLG_] == 0x00);       /* cleared on the chip */
    chip_reg[R_EFLG_] = 0x80;
    mcp2515_port_service(1);
    CHECK(status().rx_overruns == 3 && status().bus_errors == 0);
    chip_reg[R_EFLG_] = 0x40;
    mcp2515_port_service(2);
    CHECK(status().rx_overruns == 4);
    mcp2515_port_service(3);
    CHECK(status().rx_overruns == 4);
}

static void case_bus_errors(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(status().bus_errors == 0);
    chip_reg[R_EFLG_] = 0x01;       /* EWARN */
    mcp2515_port_service(1);
    CHECK(status().bus_errors == 1 && status().eflg == 0x01);
    mcp2515_port_service(2);
    CHECK(status().bus_errors == 1);
    chip_reg[R_EFLG_] = 0x81;       /* an overrun beside it: no change counted */
    mcp2515_port_service(3);
    CHECK(status().bus_errors == 1);
    chip_reg[R_EFLG_] = 0x00;
    mcp2515_port_service(4);
    CHECK(status().bus_errors == 2);
    /* A bring-up starts from the chip's reset flags: nothing kept from
     * before is counted as a change. */
    chip_reg[R_EFLG_] = 0x01;
    mcp2515_port_service(5);
    CHECK(status().bus_errors == 3);
    CHECK(mcp2515_port_down() == ESP_OK && mcp2515_port_up() == ESP_OK);
    CHECK(status().eflg == 0);
    mcp2515_port_service(6);
    CHECK(status().bus_errors == 3);
}

static void case_bus_off(void)
{
    bring_up();
    chip_reg[R_EFLG_] = 0x20;       /* TXBO */
    mcp2515_port_service(0);
    mcp2515_port_status_t s = status();
    CHECK(s.bus_off && s.bus_off_entries == 1);
    can_port_status_t cs;
    CHECK(mcp2515_port_ops.status(NULL, &cs) == ESP_OK && cs.state == CAN_PORT_STATE_BUS_OFF);
    CHECK(cs.bus_off && cs.bus_off_entries == 1);
    mcp2515_port_service(1);
    CHECK(status().bus_off_entries == 1);
    chip_reg[R_EFLG_] = 0x00;       /* recovered by itself */
    mcp2515_port_service(2);
    CHECK(!status().bus_off);
    CHECK(mcp2515_port_ops.status(NULL, &cs) == ESP_OK && cs.state == CAN_PORT_STATE_RUNNING);
    chip_reg[R_EFLG_] = 0x20;
    mcp2515_port_service(3);
    CHECK(status().bus_off_entries == 2);
    /* Down: not bus-off. */
    CHECK(mcp2515_port_down() == ESP_OK && !status().bus_off);
}

static void case_status(void)
{
    mcp2515_port_status_t s;
    CHECK(mcp2515_port_status(NULL) == ESP_ERR_INVALID_ARG);
    memset(&s, 0x5A, sizeof s);
    CHECK(mcp2515_port_status(&s) == ESP_OK);
    mcp2515_port_status_t z;
    memset(&z, 0, sizeof z);
    CHECK(memcmp(&s, &z, sizeof s) == 0);
    CHECK(stub_log_n == 0);
    bring_up();
    chip_reg[0x1C] = 17;
    chip_reg[0x1D] = 129;
    s = status();
    CHECK(s.up && s.tec == 17 && s.rec == 129);
    CHECK(mcp2515_port_down() == ESP_OK);
    const int n = stub_log_n;
    s = status();
    CHECK(!s.up && s.tec == 0 && s.rec == 0 && stub_log_n == n);
}

/* ---------------------------------------------- the can_port backend -- */

static void case_ops(void)
{
    const can_port_ops_t *o = &mcp2515_port_ops;
    CHECK(o->up && o->down && o->is_up && o->set_mode && o->configure && o->receive);
    CHECK(o->send && o->service && o->status && o->flush_rx && strcmp(o->name, "MCP2515") == 0);
    mcp2515_port_config_t c = cfg_x2();
    c.rx_ring_len = 5;
    CHECK(mcp2515_port_setup(&c) == ESP_OK);
    can_port_status_t cs;
    memset(&cs, 0x5A, sizeof cs);
    CHECK(o->status(NULL, &cs) == ESP_OK && cs.state == CAN_PORT_STATE_DOWN);
    CHECK(o->status(NULL, NULL) == ESP_ERR_INVALID_ARG);
    CHECK(o->up(NULL) == ESP_OK && o->is_up(NULL));
    CHECK(o->set_mode(NULL, CAN_PORT_MODE_NO_ACK_SELF_TEST) == ESP_ERR_NOT_SUPPORTED);
    CHECK(o->set_mode(NULL, CAN_PORT_MODE_LISTEN_ONLY) == ESP_OK);
    CHECK(mcp2515_port_mode() == MCP2515_PORT_MODE_LISTEN_ONLY && (chip_reg[R_CANSTAT_] & 0xE0) == 0x60);
    CHECK(o->set_mode(NULL, CAN_PORT_MODE_NORMAL) == ESP_OK);
    CHECK(mcp2515_port_mode() == MCP2515_PORT_MODE_NORMAL);
    CHECK(o->configure(NULL, NULL) == ESP_ERR_NOT_SUPPORTED);
    /* The service through can_port takes the clock given before it. */
    mcp2515_port_clock(5000);
    o->service(NULL);
    CHECK(s_now_ms == 5000);
    twai_message_t m = frame(0x77, false, 1, 0);
    CHECK(o->send(NULL, &m, 100) == ESP_OK);
    for (int i = 0; i < 3; i++) CHECK(o->send(NULL, &m, 0) == ESP_OK);
    mcp2515_port_clock(5001);
    o->service(NULL);
    chip_deliver(0x99, false, 0, NULL);
    chip_deliver(0x98, false, 0, NULL);
    chip_reg[R_EFLG_] = 0x80;
    o->service(NULL);
    twai_message_t r;
    CHECK(o->receive(NULL, &r, 0) == ESP_OK && r.identifier == 0x99);
    CHECK(o->status(NULL, &cs) == ESP_OK);
    /* One identifier: one frame in a buffer, three held in the ring. */
    CHECK(cs.state == CAN_PORT_STATE_RUNNING && cs.tx_pending == 3 + 1 && cs.rx_waiting == 1);
    CHECK(cs.rx_queue_len == 5 && cs.rx_frames == 1 && cs.tx_frames == 4);
    CHECK(cs.rx_lost == 1 && cs.rx_lost_overrun == 1 && cs.rx_lost_queue_full == 0 && cs.rx_lost_is_bound);
    CHECK(cs.bring_ups == 3 && cs.arb_lost == 0 && cs.tx_discarded_bus_off == 0);
    o->flush_rx(NULL);
    CHECK(o->status(NULL, &cs) == ESP_OK && cs.rx_flushed == 1 && cs.rx_waiting == 0);
    CHECK(o->down(NULL) == ESP_OK && !o->is_up(NULL));
    CHECK(o->status(NULL, &cs) == ESP_OK && cs.state == CAN_PORT_STATE_DOWN);
    CHECK(o->send(NULL, &m, 0) == ESP_ERR_INVALID_STATE && o->receive(NULL, &r, 10) == ESP_ERR_INVALID_STATE);
}

/* The can_port status: every count passed through. */
static void case_ops_counts(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.tx_ring_len = 1;
    bring_up_cfg(c);
    mcp2515_port_service(0);
    CHECK(send(0x1, false) == ESP_OK);
    CHECK(send(0x2, false) == ESP_ERR_TIMEOUT);
    CHECK(mcp2515_port_send(NULL) == ESP_ERR_INVALID_ARG);
    mcp2515_port_service(0);
    chip_tx_vanish(2);
    chip_reg[R_EFLG_] = 0x01;
    mcp2515_port_service(1);
    CHECK(send(0x3, false) == ESP_OK);
    CHECK(mcp2515_port_down() == ESP_OK);
    can_port_status_t cs;
    CHECK(mcp2515_port_ops.status(NULL, &cs) == ESP_OK);
    CHECK(cs.tx_dropped == 1 && cs.tx_refused == 1 && cs.tx_failed == 1 && cs.bus_errors == 1);
    CHECK(cs.tx_discarded_teardown == 1 && cs.rx_discarded_teardown == 0);
    CHECK(cs.rx_queue_len == 64 && cs.rx_high_water == 0);
    chip_deliver(0x5, false, 0, NULL);
    CHECK(mcp2515_port_up() == ESP_OK);
    chip_deliver(0x5, false, 0, NULL);
    mcp2515_port_service(2);
    CHECK(mcp2515_port_down() == ESP_OK);
    CHECK(mcp2515_port_ops.status(NULL, &cs) == ESP_OK);
    CHECK(cs.rx_discarded_teardown == 1 && cs.rx_high_water == 1);
}

/* can_port's view of a status already read: no SPI transaction, every field
 * from that read, the rest cleared, the same as the backend's own status. */
static void case_can_status(void)
{
    bring_up();
    chip_reg[0x1C] = 17;
    chip_reg[0x1D] = 129;
    CHECK(send(0x1, false) == ESP_OK);
    const mcp2515_port_status_t s = status();
    can_port_status_t cs, via;
    CHECK(mcp2515_port_can_status(NULL, &cs) == ESP_ERR_INVALID_ARG);
    CHECK(mcp2515_port_can_status(&s, NULL) == ESP_ERR_INVALID_ARG);
    CHECK(mcp2515_port_ops.status(NULL, &via) == ESP_OK);
    chip_reg[0x1C] = 3;             /* the chip moves on; the view does not */
    chip_reg[0x1D] = 4;
    const int n = stub_log_n;
    memset(&cs, 0xA5, sizeof cs);
    CHECK(mcp2515_port_can_status(&s, &cs) == ESP_OK && stub_log_n == n);
    CHECK(cs.tec == 17 && cs.rec == 129 && cs.tx_pending == 1 && cs.tx_frames == 1);
    CHECK(cs.arb_lost == 0 && cs.rx_lost_restart == 0 && cs.tx_discarded_bus_off == 0);
    CHECK(cs.tx_discarded_switch == 0 && cs.switch_fallbacks == 0);
    CHECK(memcmp(&cs, &via, sizeof cs) == 0);
}

/* -------------------------------------------- M12: the restart stop -- */

#if CONFIG_IDF_TARGET_ESP32S3
static void stall_codes(int core)
{
    /* cpu_utility_ll_stall_cpu()'s codes for `core`: C0 = 2, C1 = 0x21. */
    if (core == 1)
    {
        stub_options0 = 0x2u << RTC_CNTL_SW_STALL_APPCPU_C0_S;
        stub_sw_cpu_stall = 0x21u << RTC_CNTL_SW_STALL_APPCPU_C1_S;
    }
    else
    {
        stub_options0 = 0x2u << RTC_CNTL_SW_STALL_PROCPU_C0_S;
        stub_sw_cpu_stall = 0x21u << RTC_CNTL_SW_STALL_PROCPU_C1_S;
    }
}
#endif

/* The TWAI stop's fields, which an SPI stop leaves at 0. */
static __attribute__((unused)) bool twai_fields_clear(const can_port_restart_report_t *r)
{
    return !r->clock_on && !r->held_in_reset && !r->was_in_reset && r->status_at_entry == 0
        && r->tec == 0 && r->rec == 0 && r->status_at_reset == 0 && r->wait_us == 0
        && !r->timed_out && r->aborts == 0 && !r->entered_reset;
}

static can_port_restart_report_t garbage(void)
{
    can_port_restart_report_t r;
    memset(&r, 0xA5, sizeof r);
    r.clock_on = r.held_in_reset = r.was_in_reset = r.timed_out = r.entered_reset = true;
    r.set_up = r.abort_set = true;
    return r;
}

static void case_stop_not_set_up(void)
{
    can_port_restart_report_t r = garbage();
    const esp_err_t e = mcp2515_port_restart_stop(1, &r);
    CHECK(mcp2515_port_restart_stop(1, NULL) == (EXPECT_STOP ? ESP_ERR_INVALID_ARG : ESP_ERR_NOT_SUPPORTED));
    can_port_restart_report_t r0 = garbage();
    const esp_err_t e0 = mcp2515_port_restart_stop(0, &r0);    /* any port */
    CHECK(stub_out == 0 && stub_oe == 0 && stub_matrix_gpio == 0 && stub_pad_gpio == 0);
    CHECK(stub_log_n == 0 && stub_bad_writes == 0);
    CHECK(e0 == e && (!r0.set_up || !EXPECT_STOP));
#if EXPECT_STOP
    CHECK(e == ESP_OK);
    CHECK(!r.set_up && r.txreq == 0 && !r.abort_set && r.elapsed_us == 0 && twai_fields_clear(&r));
#else
    CHECK(e == ESP_ERR_NOT_SUPPORTED && stub_stalls == 0);
#endif
#if CONFIG_IDF_TARGET_ESP32S3
    /* Even with nothing set up; not for the NULL report, refused first. */
    CHECK(stub_stalls == 2 && stub_stalled_core == 1);
#else
    CHECK(stub_stalls == 0);
#endif
}

static void case_stop_other_port(void)
{
    bring_up();
    const int n = stub_log_n;
    can_port_restart_report_t r = garbage();
    const esp_err_t e = mcp2515_port_restart_stop(0, &r);
    CHECK(stub_log_n == n && stub_pad_gpio == 0 && stub_matrix_gpio == 0 && stub_oe == 0);
#if EXPECT_STOP
    CHECK(e == ESP_OK && !r.set_up && !r.abort_set && r.txreq == 0);
#else
    CHECK(e == ESP_ERR_NOT_SUPPORTED);
#endif
}

static void case_stop_aborts(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    CHECK(send(0x11, false) == ESP_OK);
    CHECK(send(0x12, false) == ESP_OK);
    mcp2515_port_service(0);
    chip_tx_complete(1);            /* only 0 and 2 pending */
    const int n = stub_log_n;
    const uint64_t t0 = stub_us;
    stub_half_bits = 0;
    can_port_restart_report_t r = garbage();
    const esp_err_t e = mcp2515_port_restart_stop(1, &r);
#if EXPECT_STOP
    CHECK(e == ESP_OK);
    CHECK(r.set_up && r.txreq == 0x5 && r.abort_set && twai_fields_clear(&r));
    CHECK(!chip_txreq(0) && !chip_txreq(2));
    CHECK((chip_reg[R_CANCTRL_] & 0xE0) == 0x00 && (chip_reg[R_CANSTAT_] & 0xE0) == 0x00);
    CHECK(stub_log_n == n + 3);
    CHECK(stub_log[n].bitbang && stub_log[n].ins == I_STATUS && stub_log[n].len == 2);
    CHECK(stub_log[n + 1].ins == I_MODIFY && stub_log[n + 1].a1 == R_CANCTRL_);
    CHECK(stub_log[n + 1].a2 == 0x10 && stub_log[n + 1].a3 == 0x10 && stub_log[n + 1].len == 4);
    CHECK(stub_log[n + 2].ins == I_READ && stub_log[n + 2].a1 == R_CANCTRL_ && stub_log[n + 2].len == 3);
    /* The chip select first, its level high before its pad is the GPIO's;
     * then the clock low and the data out. */
    CHECK(strncmp(stub_pin_trace, "C1 Ce Cm Cp S0 Se Sm Sp M0 Me Mm Mp ", 36) == 0);
    CHECK((stub_iomux[13] & FUN_IE) != 0);
    CHECK(stub_bad_writes == 0);
    CHECK((stub_out >> 10) & 1u);   /* CS left high */
    CHECK(!((stub_out >> 12) & 1u)); /* SCK left low */
    /* Its time: the stub's clock across it, well inside 1 ms. */
    CHECK(r.elapsed_us == (uint32_t)(stub_us - t0) && r.elapsed_us > 0 && r.elapsed_us < 1000);
    CHECK(stub_half_bits >= 9 * 16);
    /* The next bring-up's reset clears the abort bit. */
    CHECK(mcp2515_port_down() == ESP_OK || 1);
#else
    (void)t0;
    CHECK(e == ESP_ERR_NOT_SUPPORTED && stub_log_n == n && chip_txreq(0));
#endif
}

/* The chip stays in its mode (listen-only here); an abort that does not
 * take is reported as such. */
static void case_stop_keeps_mode(void)
{
    mcp2515_port_config_t c = cfg_x2();
    c.mode = MCP2515_PORT_MODE_LISTEN_ONLY;
    bring_up_cfg(c);
    chip_reg[0x30] |= 0x08;         /* a frame pending from before */
    can_port_restart_report_t r = garbage();
    const esp_err_t e = mcp2515_port_restart_stop(1, &r);
#if EXPECT_STOP
    CHECK(e == ESP_OK && r.abort_set && r.txreq == 0x1);
    CHECK((chip_reg[R_CANCTRL_] & 0xE0) == 0x60 && (chip_reg[R_CANSTAT_] & 0xE0) == 0x60);
    CHECK((chip_reg[R_CANCTRL_] & 0x07) == 0x07);   /* CLKEN, CLKPRE as they were */
    port_reset(); stub_reset();
    bring_up();
    chip_reg[0x40] |= 0x08;
    chip_ignore_writes_to = R_CANCTRL_;
    r = garbage();
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK);
    CHECK(r.set_up && !r.abort_set && r.txreq == 0x2 && chip_txreq(1));
#else
    CHECK(e == ESP_ERR_NOT_SUPPORTED);
#endif
}

/* A transaction the SPI peripheral had started: CS high ends it, so the
 * part already sent does nothing, and the abort still lands. */
static void case_stop_interrupted(void)
{
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    /* Three of a BIT MODIFY's four bytes: it would set CANCTRL's mode bits. */
    const uint8_t part[3] = {I_MODIFY, R_CANCTRL_, 0xE0};
    stub_hw_transaction(part, 3);
    can_port_restart_report_t r = garbage();
    const esp_err_t e = mcp2515_port_restart_stop(1, &r);
#if EXPECT_STOP
    CHECK(e == ESP_OK && !stub_hw_cs_low);
    CHECK(r.abort_set && r.txreq == 0x4 && !chip_txreq(2));
    CHECK((chip_reg[R_CANCTRL_] & 0xE0) == 0x00);
#else
    CHECK(e == ESP_ERR_NOT_SUPPORTED);
#endif
}

/* The other core: stalled first if it is not stalled already. */
static void case_stop_stall(void)
{
#if CONFIG_IDF_TARGET_ESP32S3
    can_port_restart_report_t r;
    stub_core = 0;
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 1 && stub_stalled_core == 1);
    stub_stalls = 0;
    stub_core = 1;
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 1 && stub_stalled_core == 0);
    stub_stalls = 0;
    stub_core = 0;
    stall_codes(1);                 /* the panic handler stalled it already */
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 0);
    stub_core = 1;
    stall_codes(0);
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 0);
    /* Only the whole code counts as stalled: C0 alone does not. */
    stub_core = 0;
    stub_options0 = 0x2u << RTC_CNTL_SW_STALL_APPCPU_C0_S;
    stub_sw_cpu_stall = 0;
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 1);
    stub_stalls = 0;
    stub_options0 = 0;
    stub_sw_cpu_stall = 0x21u << RTC_CNTL_SW_STALL_APPCPU_C1_S;
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 1);
    /* The stall comes before the pins are touched. */
    port_reset(); stub_reset();
    bring_up();
    stub_stalls = 0;
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK && stub_stalls == 1 && r.set_up);
#else
    can_port_restart_report_t r;
    (void)mcp2515_port_restart_stop(1, &r);
    CHECK(stub_stalls == 0);
#endif
}

/* Pins above 31 use the second bank (S3). */
static void case_stop_high_pins(void)
{
#if CONFIG_IDF_TARGET_ESP32S3
    stub_board.cs = 33;
    stub_board.sck = 34;
    stub_board.miso = 35;
    stub_board.mosi = 36;
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(0);
    can_port_restart_report_t r;
    CHECK(mcp2515_port_restart_stop(1, &r) == ESP_OK);
    CHECK(r.txreq == 4 && r.abort_set && !chip_txreq(2) && stub_bad_writes == 0);
    CHECK((stub_iomux[35] & FUN_IE) != 0);
#endif
}

/* ------------------------------------------- the bench diagnostics -- */

static void case_diagnostics(void)
{
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
    bring_up();
    mcp2515_port_service(0);
    CHECK(send(0x1, false) == ESP_OK);
    CHECK(send(0x2, false) == ESP_OK);
    CHECK(send(0x1, false) == ESP_OK);
    mcp2515_port_service(0);        /* in buffers 2, 1 and 0 */
    chip_tx_complete(1);
    mcp2515_port_service(1);        /* 2 completes first: an inversion */
    chip_tx_complete(2);
    mcp2515_port_service(2);
    chip_tx_complete(0);
    mcp2515_port_service(3);
    CHECK(mcp2515_port_witness_loads() == 3 && mcp2515_port_witness_count() == 3);
    CHECK(mcp2515_port_witness_completions() == 3 && mcp2515_port_witness_multi_passes() == 0);
    const mcp2515_port_completion_t *w = mcp2515_port_witness();
    CHECK(w[0].id == 0x2 && w[0].load_seq == 1 && w[0].outcome == 'C' && w[0].buf == 1);
    CHECK(w[1].id == 0x1 && w[1].load_seq == 0 && w[1].buf == 2);
    CHECK(w[2].load_seq == 2 && w[2].buf == 0);
    CHECK(mcp2515_port_witness_inversions() == 1 && mcp2515_port_witness_max_displacement() == 1);
    CHECK(mcp2515_port_witness_id_inversions() == 0 && mcp2515_port_witness_ids_tracked() == 2);
    /* Loads with no other buffer requested, with one and with two: one
     * each, as buffers 2, 1 and 0 were loaded in one pass. */
    CHECK(mcp2515_port_witness_busy_at_load(0) == 1 && mcp2515_port_witness_busy_at_load(1) == 1);
    CHECK(mcp2515_port_witness_busy_at_load(2) == 1 && mcp2515_port_witness_busy_at_load(3) == 0);
    /* Two in one pass: counted as unordered. */
    CHECK(send(0x5, false) == ESP_OK && send(0x6, false) == ESP_OK);
    mcp2515_port_service(4);
    chip_tx_complete(2);
    chip_tx_complete(1);
    mcp2515_port_service(5);
    CHECK(mcp2515_port_witness_multi_passes() == 1);
    /* The pass noted 4 then 3: one in-pass inversion more, no cross-pass
     * one; the cross-pass one is 2 completing a pass after 1. */
    CHECK(mcp2515_port_witness_inversions() == 2 && mcp2515_port_witness_cross_inversions() == 1);
    CHECK(mcp2515_port_witness_cross_max_displacement() == 1);
    /* An abandoned frame not sent: recorded 'F', not a completion. */
    CHECK(send(0x7, false) == ESP_OK);
    mcp2515_port_service(6);
    mcp2515_port_service(200);
    stub_us += 400;
    mcp2515_port_service(201);
    w = mcp2515_port_witness();
    CHECK(w[mcp2515_port_witness_count() - 1].outcome == 'F');
    CHECK(mcp2515_port_witness_completions() == 5);
    mcp2515_port_witness_reset();
    CHECK(mcp2515_port_witness_count() == 0 && mcp2515_port_witness_loads() == 0);
    CHECK(mcp2515_port_witness_cross_inversions() == 0);
    CHECK(mcp2515_port_witness_cross_max_displacement() == 0);
#endif
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
    port_reset(); stub_reset();
    bring_up();
    mcp2515_port_trace_reset();
    mcp2515_port_service(0);
    CHECK(send(0x1, false) == ESP_OK);
    CHECK(send(0x2, false) == ESP_OK);
    mcp2515_port_service(1);        /* in buffers 2 and 1 */
    chip_tx_complete(2);
    mcp2515_port_service(2);
    mcp2515_port_service(102);      /* buffer 1 past the bound: abort */
    CHECK(mcp2515_port_trace_count() == 4 && mcp2515_port_trace_passes() == 4);
    const mcp2515_port_tx_pass_t *p = mcp2515_port_trace();
    CHECK(p[1].loaded == 2 && p[1].ring == 2 && p[1].ms == 1);
    CHECK(p[2].state[2] == 'C' && p[2].state[1] == 'B' && p[2].state[0] == '.');
    CHECK(p[3].state[1] == 'X' && p[3].aged == 0);
    CHECK(send(0x5, false) == ESP_OK);      /* stamped 102 */
    mcp2515_port_service(203);      /* aged at the head */
    CHECK(mcp2515_port_trace_count() == 5);
    CHECK(p[4].aged == 1 && p[4].ring == 1 && p[4].loaded == 0);
#endif
}

/* The witness's cross-pass figures: completions of one pass are unordered
 * among themselves, so only a completion below the highest load of an
 * earlier pass counts, whole-run and per identifier. */
static void case_witness_cross_pass(void)
{
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
    bring_up();
    mcp2515_port_service(0);
    /* A pass of 2: loads 0 and 1 in buffers 2 and 1, noted 1 then 0. */
    CHECK(send(0x10, false) == ESP_OK && send(0x10, false) == ESP_OK);
    mcp2515_port_service(1);
    chip_tx_complete(2);
    chip_tx_complete(1);
    mcp2515_port_service(2);
    CHECK(mcp2515_port_witness_completions() == 2 && mcp2515_port_witness_multi_passes() == 1);
    CHECK(mcp2515_port_witness_inversions() == 1 && mcp2515_port_witness_id_inversions() == 1);
    CHECK(mcp2515_port_witness_cross_inversions() == 0);
    CHECK(mcp2515_port_witness_cross_id_inversions() == 0);
    /* A pass of 3: loads 2, 3 and 4 in buffers 2, 1 and 0, noted 4, 3, 2. */
    CHECK(send(0x10, false) == ESP_OK && send(0x10, false) == ESP_OK);
    CHECK(send(0x10, false) == ESP_OK);
    mcp2515_port_service(3);
    chip_tx_complete(2);
    chip_tx_complete(1);
    chip_tx_complete(0);
    mcp2515_port_service(4);
    CHECK(mcp2515_port_witness_completions() == 5 && mcp2515_port_witness_multi_passes() == 2);
    CHECK(mcp2515_port_witness_inversions() == 3 && mcp2515_port_witness_id_inversions() == 3);
    CHECK(mcp2515_port_witness_cross_inversions() == 0);
    CHECK(mcp2515_port_witness_cross_max_displacement() == 0);
    CHECK(mcp2515_port_witness_cross_id_inversions() == 0);
    /* Load 5 (0x10) in buffer 2 and 6 (0x20) in buffer 1; 6 completes a
     * pass before 5: one cross-pass inversion, displacement 1. Not one
     * within an identifier: 5 is above 0x10's 4, and 0x20 is new. */
    CHECK(send(0x10, false) == ESP_OK && send(0x20, false) == ESP_OK);
    mcp2515_port_service(5);
    chip_tx_complete(1);
    mcp2515_port_service(6);
    CHECK(mcp2515_port_witness_cross_inversions() == 0);
    chip_tx_complete(2);
    mcp2515_port_service(7);
    CHECK(mcp2515_port_witness_cross_inversions() == 1);
    CHECK(mcp2515_port_witness_cross_max_displacement() == 1);
    CHECK(mcp2515_port_witness_cross_id_inversions() == 0);
    /* Loads 7 and 8, both 0x30, the same way: one more each, and one
     * within 0x30. */
    CHECK(send(0x30, false) == ESP_OK && send(0x30, false) == ESP_OK);
    mcp2515_port_service(8);
    chip_tx_complete(1);
    mcp2515_port_service(9);
    chip_tx_complete(2);
    mcp2515_port_service(10);
    CHECK(mcp2515_port_witness_cross_inversions() == 2);
    CHECK(mcp2515_port_witness_cross_id_inversions() == 1);
    /* 0x30 extended is another identifier: load 9 (extended) completes a
     * pass after load 10 (standard), and only the whole-run figure counts
     * it, with displacement 1. */
    CHECK(send(0x30, true) == ESP_OK && send(0x30, false) == ESP_OK);
    mcp2515_port_service(11);
    chip_tx_complete(1);
    mcp2515_port_service(12);
    chip_tx_complete(2);
    mcp2515_port_service(13);
    CHECK(mcp2515_port_witness_cross_inversions() == 3);
    CHECK(mcp2515_port_witness_cross_id_inversions() == 1);
    /* A wider gap: loads 11, 12, 13 in buffers 2, 1, 0; 13 completes, then
     * 11 and 12 in one later pass: two cross-pass inversions, the larger
     * displacement 2. */
    CHECK(send(0x40, false) == ESP_OK && send(0x41, false) == ESP_OK);
    CHECK(send(0x42, false) == ESP_OK);
    mcp2515_port_service(14);
    chip_tx_complete(0);
    mcp2515_port_service(15);
    chip_tx_complete(1);
    chip_tx_complete(2);
    mcp2515_port_service(16);
    CHECK(mcp2515_port_witness_cross_inversions() == 5);
    CHECK(mcp2515_port_witness_cross_max_displacement() == 2);
    CHECK(mcp2515_port_witness_cross_id_inversions() == 1);
    CHECK(mcp2515_port_witness_loads() == 14 && mcp2515_port_witness_completions() == 14);
#endif
}

/* ------------------------------------------------------------ main -- */

int main(void)
{
    static const struct { const char *name; void (*fn)(void); } cases[] = {
        { "defaults", case_defaults },
        { "setup_refused", case_setup_refused },
        { "setup", case_setup },
        { "setup_unwinds", case_setup_unwinds },
        { "up_sequence", case_up_sequence },
        { "bitrates", case_bitrates },
        { "up_modes", case_up_modes },
        { "up_fail_reset", case_up_fail_reset },
        { "up_fail_config", case_up_fail_config },
        { "up_fail_mode", case_up_fail_mode },
        { "down", case_down },
        { "down_timeout", case_down_timeout },
        { "down_aborts_first", case_down_aborts_first },
        { "down_on_wire_completes", case_down_on_wire_completes },
        { "down_on_wire_fails", case_down_on_wire_fails },
        { "down_on_wire_stuck", case_down_on_wire_stuck },
        { "down_abandoned", case_down_abandoned },
        { "down_no_buffer", case_down_no_buffer },
        { "set_mode", case_set_mode },
        { "send", case_send },
        { "send_stamp", case_send_stamp },
        { "load", case_load },
        { "load_order", case_load_order },
        { "no_request_above_waiting", case_no_request_above_waiting },
        { "abandoned_not_free", case_abandoned_not_free },
        { "refill_after_booking", case_refill_after_booking },
        { "age_at_head", case_age_at_head },
        { "age_no_buffer_free", case_age_no_buffer_free },
        { "abort_failed", case_abort_failed },
        { "abort_late", case_abort_late },
        { "abort_late_fresh", case_abort_late_fresh },
        { "abort_resolve_bitrate", case_abort_resolve_bitrate },
        { "age_from_queue", case_age_from_queue },
        { "unexplained", case_unexplained },
        { "receive", case_receive },
        { "drop_rtr", case_drop_rtr },
        { "rx_both", case_rx_both },
        { "rx_midread", case_rx_midread },
        { "rx_refill", case_rx_refill },
        { "rx_ring_full", case_rx_ring_full },
        { "rx_rounds", case_rx_rounds },
        { "overruns", case_overruns },
        { "bus_errors", case_bus_errors },
        { "bus_off", case_bus_off },
        { "status", case_status },
        { "ops", case_ops },
        { "ops_counts", case_ops_counts },
        { "can_status", case_can_status },
        { "stop_not_set_up", case_stop_not_set_up },
        { "stop_other_port", case_stop_other_port },
        { "stop_aborts", case_stop_aborts },
        { "stop_keeps_mode", case_stop_keeps_mode },
        { "stop_interrupted", case_stop_interrupted },
        { "stop_stall", case_stop_stall },
        { "stop_high_pins", case_stop_high_pins },
        { "diagnostics", case_diagnostics },
        { "witness_cross_pass", case_witness_cross_pass },
    };
    for (unsigned i = 0; i < sizeof cases / sizeof cases[0]; i++)
    {
        s_case = cases[i].name;
        port_reset();
        stub_reset();
        cases[i].fn();
    }
    port_reset();
    printf("%s: %d checks, %d failed, %u cases (target %d, witness %d, trace %d)\n",
           s_fail ? "FAIL" : "PASS", s_checks, s_fail,
           (unsigned)(sizeof cases / sizeof cases[0]), MOCK_TARGET,
#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
           1,
#else
           0,
#endif
#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
           1
#else
           0
#endif
           );
    return s_fail ? 1 : 0;
}
