/*
 * The unit tests' stub (README.md): the ESP-IDF calls the port makes, each
 * returning what the case set, and an MCP2515 register file behind the SPI
 * calls.
 *
 * THE CHIP is the datasheet's SPI instruction set over a register array,
 * and nothing more: RESET, READ, WRITE, BIT MODIFY, READ STATUS, READ RX
 * BUFFER, LOAD TX BUFFER and RTS act on the registers as DS20001801J
 * section 12 says. A mode request shows in CANSTAT when the frame the case
 * put on the wire ends, in success or in an error, and at once if none is
 * on the wire, unless the case holds it; waiting TXREQs do not hold it and
 * stay set (VALIDATION.md M4, C17). ABAT clears every TXREQ but the one of
 * the frame the case put on the wire. It has no bus: nothing is received, sent, acknowledged or
 * lost unless the case does it with the calls below. INT is low while
 * CANINTE & CANINTF is non-zero.
 *
 * Its instructions arrive in two ways: whole, from
 * spi_device_polling_transmit(); and bit by bit, from the restart stop's
 * pins (M12), once the stub has seen the pin taken by the GPIO matrix and
 * the pad. Each is one instruction per chip select; one cut short by CS
 * going high is discarded, as the chip discards it.
 */
#ifndef MCP2515_UNIT_STUB_H
#define MCP2515_UNIT_STUB_H

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "board.h"
#include "driver/twai.h"

/* ------------------------------------------------- the register file -- */

extern uint8_t chip_reg[128];
extern bool chip_hold_mode;         /* CANSTAT keeps its mode on a request */
extern int chip_on_wire;            /* the buffer whose frame is on the wire,
                                     * which ABAT leaves; -1: none */
extern bool chip_reset_fails;      /* RESET leaves CANSTAT as it was */
extern int chip_ignore_writes_to;   /* a register WRITE leaves alone; -1: none */
extern int chip_int_force;          /* -1: from the flags; 0 or 1: INT held there */

/* A received frame into buffer n, its RXnIF set. */
void chip_load_rx(int n, uint32_t id, bool ext, bool rtr, uint8_t dlc, const uint8_t *data);
/* A frame off the wire as the chip files it with BUKT and no filters:
 * buffer 0 if free, else buffer 1 if free, else RX1OVR. Returns the buffer,
 * or -1 for an overrun. */
int chip_deliver(uint32_t id, bool ext, uint8_t dlc, const uint8_t *data);
/* Buffer n's transmission completes: TXREQ clear, TXnIF set. */
void chip_tx_complete(int n);
/* Buffer n stops without TXnIF (the datasheet's impossible case). */
void chip_tx_vanish(int n);
/* Buffer n's frame on the wire fails after ABAT and is not retried: TXREQ
 * clear, ABTF set, TXnIF clear. */
void chip_tx_fail(int n);
bool chip_txreq(int n);
/* The frame in transmit buffer n, as loaded. */
uint32_t chip_tx_id(int n, bool *ext, bool *rtr, uint8_t *dlc, uint8_t *data);

/* --------------------------------------------- the transaction log -- */

#define STUB_LOG_MAX 4096
typedef struct {
    uint8_t ins;        /* the first byte */
    uint8_t a1, a2, a3; /* the next three, as sent */
    uint8_t len;
    bool bitbang;       /* came in on the pins */
} stub_xfer_t;
extern stub_xfer_t stub_log[STUB_LOG_MAX];
extern int stub_log_n;
/* How many logged instructions start with `ins` (and, for READ, WRITE and
 * BIT MODIFY, address `reg`; -1 for any). */
int stub_count(uint8_t ins, int reg);

/* Called during each SPI transaction, after its bytes and before CS goes
 * high (a frame arriving while a buffer is read), and after it; with its
 * first byte. The case may act on the chip there. */
extern void (*stub_during_xfer)(uint8_t ins);
extern void (*stub_after_xfer)(uint8_t ins);
extern esp_err_t stub_xfer_ret;     /* what polling_transmit returns */

/* ------------------------------------------------ the other calls -- */

extern esp_err_t stub_board_ret;
extern board_spi_can_t stub_board;
extern int stub_board_port;         /* the port board_spi_can() was asked for */
extern esp_err_t stub_gpio_ret;
extern gpio_config_t stub_gpio_cfg;
extern int stub_gpio_calls;
extern esp_err_t stub_bus_ret;
extern spi_bus_config_t stub_bus_cfg;
extern spi_host_device_t stub_bus_host;
extern int stub_bus_dma;
extern int stub_bus_calls;
extern int stub_bus_frees;
extern esp_err_t stub_dev_ret;
extern spi_device_interface_config_t stub_dev_cfg;
extern int stub_dev_calls;
extern int stub_alloc_fail_at;      /* the nth heap_caps_calloc fails; 0: none */
extern int stub_allocs;
extern int stub_frees;
extern uint32_t stub_alloc_caps;
extern uint32_t stub_task_delay_ms;
extern int stub_task_delays;

/* The clock: microseconds. esp_rom_delay_us() advances it, and so does
 * every SPI transaction by stub_xfer_us. */
extern uint64_t stub_us;
extern uint32_t stub_xfer_us;

/* ---------------------------------------- the restart stop's pins -- */

extern int stub_core;               /* esp_cpu_get_core_id() */
extern int stub_stalls;
extern int stub_stalled_core;
extern uint32_t stub_options0;      /* RTC_CNTL_OPTIONS0_REG */
extern uint32_t stub_sw_cpu_stall;  /* RTC_CNTL_SW_CPU_STALL_REG */
/* A pin's state as the GPIO registers left it. */
extern uint64_t stub_out;           /* output levels */
extern uint64_t stub_oe;            /* output enables */
extern uint64_t stub_matrix_gpio;   /* routed to SIG_GPIO_OUT_IDX */
extern uint64_t stub_pad_gpio;      /* pad on its GPIO function */
extern uint32_t stub_iomux[64];     /* IO MUX registers */
extern int stub_bad_writes;         /* writes to a register the stub does not know */
/* The order of events on the pins, as text: "CS1 CSoe CSm CSp ..." (stub.c). */
extern char stub_pin_trace[256];
/* A transaction the SPI peripheral had started when the stop came: the
 * stub has CS low under the peripheral, these bytes in. */
void stub_hw_transaction(const uint8_t *bytes, int n);
extern bool stub_hw_cs_low;
extern int stub_half_bits;          /* esp_rom_delay_us(1) calls while CS is low */

void stub_reset(void);

/* Shortcuts. */
int stub_frames_equal(const twai_message_t *m, uint32_t id, bool ext, uint8_t dlc,
                      const uint8_t *data);

#endif
