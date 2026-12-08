/*
 * vtrux/mcp2515_port: the driver for an MCP2515 CAN controller on SPI,
 * behind vtrux/can_port (SPEC.md M1). One port: the MCP2515 on the board's
 * SPI CAN port the project names (shared/boards B5).
 *
 * A project fills an mcp2515_port_config_t (M2), calls mcp2515_port_setup()
 * once at start-up, and registers mcp2515_port_ops with can_port for its port
 * index. It may also call the mcp2515_port_* functions below directly; they
 * are the same port. One task calls the port (M13).
 *
 * ESP-IDF calls (M1): spi_master for every SPI instruction, one instruction
 * per spi_device_polling_transmit(), with the chip select driven by the SPI
 * driver; the INT pin read as a level with gpio_get_level() (M13);
 * esp_timer_get_time() for the abort's resolve time (M8). The restart stop
 * (M12) alone talks to the pins at register level (mcp2515_port_restart.c).
 */
#ifndef MCP2515_PORT_H
#define MCP2515_PORT_H

#include <stdbool.h>
#include <stdint.h>
#include "esp_err.h"
#include "driver/twai.h"
#include "can_port.h"

#ifdef __cplusplus
extern "C" {
#endif

/*
 * The chip's modes a project may choose (M2). LOOPBACK is the chip's own
 * internal loopback: each frame sent is received, nothing goes on the wire,
 * and no acknowledgement is needed. It is not can_port's no-ACK self-test,
 * which puts frames on the wire, so can_port's set_mode refuses that one.
 */
typedef enum {
    MCP2515_PORT_MODE_NORMAL = 0,
    MCP2515_PORT_MODE_LISTEN_ONLY,
    MCP2515_PORT_MODE_LOOPBACK,
} mcp2515_port_mode_t;

/* The step of a bring-up that failed (M3). */
typedef enum {
    MCP2515_PORT_STEP_NONE = 0,
    MCP2515_PORT_STEP_RESET,    /* configuration mode not read back after the SPI reset */
    MCP2515_PORT_STEP_CONFIG,   /* the bit timing or the interrupt enables not read back */
    MCP2515_PORT_STEP_MODE,     /* the chosen mode not read back */
} mcp2515_port_step_t;

/* What a project chooses (M2). */
typedef struct {
    int board_port;             /* the board's SPI CAN port (shared/boards B5) */
    uint32_t spi_hz;            /* the SPI clock, at most 10 MHz */
    uint32_t bitrate;           /* 125000, 250000, 500000 or 1000000, with a 16 MHz crystal */
    mcp2515_port_mode_t mode;
    uint32_t rx_ring_len;       /* frames the receive ring holds */
    uint32_t tx_ring_len;       /* frames the transmit ring holds */
    uint32_t tx_max_age_ms;     /* the transmit age bound (M8) */
    bool drop_rtr;              /* remote frames received are not handed up */
} mcp2515_port_config_t;

/* The highest SPI clock the chip takes (M2). */
#define MCP2515_PORT_SPI_HZ_MAX     10000000u

/* Fill `cfg` with the defaults: no board port (setup refuses -1, so the
 * project must name one), 10 MHz, 500 kbit/s, normal mode, rings of 64, a
 * 100 ms age bound, remote frames handed up. */
void mcp2515_port_config_defaults(mcp2515_port_config_t *cfg);

/*
 * Take the project's choices, once, before anything else calls the port
 * (M2): look up the board's port, check the bit rate and the crystal,
 * allocate both rings, set up the SPI bus and device and the INT pin. The
 * port allocates nothing after this (M13). ESP_ERR_INVALID_STATE if the port
 * is up or was already set up; ESP_ERR_INVALID_ARG for a NULL `cfg`, a zero
 * ring depth, a zero or too fast SPI clock or an unknown mode;
 * ESP_ERR_NOT_SUPPORTED for a port that is not an MCP2515, or a bit rate or
 * crystal outside M2's; the board's, the allocator's or the SPI driver's
 * error otherwise, with nothing kept.
 */
esp_err_t mcp2515_port_setup(const mcp2515_port_config_t *cfg);

/*
 * Bring up (M3): the SPI reset and the oscillator wait, configuration mode
 * read back, the bit timing, every identifier accepted with receive buffer 0
 * rolling over into buffer 1, the receive interrupts only, all read back;
 * then the chosen mode, read back. ESP_OK if already up. A failed step
 * returns its error, leaves the port down and records the step
 * (mcp2515_port_last_step()). ESP_ERR_INVALID_STATE before setup.
 */
esp_err_t mcp2515_port_up(void);

/*
 * Tear down (M4): the chip's pending transmissions aborted (CANCTRL ABAT),
 * then configuration mode, where the chip neither transmits nor
 * acknowledges, read back in a bounded wait; both rings cleared. The frames
 * each ring held, and each frame in a transmit buffer that did not
 * complete, are counted (rx_discarded_teardown, tx_discarded_teardown); an
 * abandoned frame (M8) that completed is counted late. ESP_OK if already down.
 * The port is down afterwards in every case; ESP_ERR_TIMEOUT if the chip did
 * not read back configuration mode.
 */
esp_err_t mcp2515_port_down(void);

bool mcp2515_port_is_up(void);

/* The step the last failed bring-up failed at, or NONE. */
mcp2515_port_step_t mcp2515_port_last_step(void);

/*
 * A mode change (M4): nothing if it is the mode in effect; recorded for the
 * next bring-up if down; otherwise a teardown, then a bring-up in the new
 * mode, whose error it returns. ESP_ERR_INVALID_ARG for an unknown mode.
 */
esp_err_t mcp2515_port_set_mode(mcp2515_port_mode_t mode);
mcp2515_port_mode_t mcp2515_port_mode(void);

/*
 * Send (M5): the frame into the transmit ring, stamped with the time of the
 * last service pass, and return; it never waits. Refused with the ring full:
 * ESP_ERR_TIMEOUT, counted in tx_dropped. Refused for any other reason,
 * counted in tx_refused: ESP_ERR_INVALID_STATE with the port down,
 * ESP_ERR_INVALID_ARG for a NULL frame, a length above 8 or an identifier
 * too long for its format.
 */
esp_err_t mcp2515_port_send(const twai_message_t *m);

/* Take one received frame if one is waiting; ESP_ERR_TIMEOUT if none,
 * ESP_ERR_INVALID_STATE with the port down. It never waits. */
esp_err_t mcp2515_port_receive(twai_message_t *out);

/*
 * Service (M6), on every pass of the project's loop, with its clock in
 * milliseconds. Non-blocking: the receive buffers while INT is low, for at
 * most 8 rounds; each transmit buffer's outcome settled and free buffers
 * loaded from the ring by the load rule, so frames leave in the order they
 * were sent (M7, M8); the error flags, the counters and
 * bus-off (M9, M10). Nothing while the port is down.
 */
void mcp2515_port_service(uint32_t now_ms);

/* The clock the next service through can_port (mcp2515_port_ops) passes,
 * since can_port's service takes no time. Call it just before
 * can_port_service(). */
void mcp2515_port_clock(uint32_t now_ms);

/* Discard the frames received and not yet taken, counted in rx_flushed. */
void mcp2515_port_flush_rx(void);

/*
 * One status read (M9). Every count is monotonic for the life of the
 * program: none goes backwards across a teardown and a bring-up.
 */
typedef struct {
    /* Levels. */
    bool up;
    bool bus_off;               /* the chip's TXBO flag at the last service (M10) */
    uint8_t eflg;               /* the error flags at the last service */
    uint8_t tec;                /* read from the chip by this call; 0 while down */
    uint8_t rec;
    uint32_t rx_ring_used;
    uint32_t tx_ring_used;
    uint32_t tx_buffers_busy;   /* transmit buffers holding a frame (0 to 3) */
    /* Counts. */
    uint32_t rx_read;           /* frames read from the chip into the receive ring */
    uint32_t rx_taken;          /* frames handed to a receiver */
    uint32_t tx_queued;         /* sends put in the transmit ring */
    uint32_t tx_loaded;         /* frames loaded into a transmit buffer */
    /* Frames lost on receive: rx_ring_full one per frame, rx_overruns at
     * most one per buffer per service pass, a bound and not a tally. */
    uint32_t rx_ring_full;
    uint32_t rx_overruns;
    uint32_t tx_dropped;        /* sends refused with the transmit ring full */
    uint32_t tx_refused;        /* sends refused for any other reason */
    /* M8. A frame counts in at most one of tx_refused, tx_dropped, tx_aged
     * and tx_failed. */
    uint32_t tx_aged;           /* discarded at the head of the ring past the bound */
    uint32_t tx_failed;         /* abandoned in a buffer and not sent, unexplained ones included */
    uint32_t tx_late;           /* abandoned in a buffer and sent after all */
    uint32_t tx_unexplained;    /* a buffer found idle, not abandoned, TXnIF clear */
    uint32_t bus_errors;        /* changes of the error flags, the overrun flags apart */
    uint32_t bus_off_entries;
    uint32_t rx_discarded_teardown; /* frames the receive ring held at a teardown (M4) */
    uint32_t tx_discarded_teardown; /* the transmit ring's, with the frames in
                                     * transmit buffers that did not complete */
    uint32_t rx_high_water;     /* the most frames each ring held at once */
    uint32_t tx_high_water;
    uint32_t rx_flushed;
    uint32_t bring_ups;
} mcp2515_port_status_t;

/* ESP_ERR_INVALID_ARG for a NULL `out`. Before setup, every field is 0. */
esp_err_t mcp2515_port_status(mcp2515_port_status_t *out);

/*
 * The status read `s` in can_port's form (can_port C2), as can_port_status()
 * gives it for this port: the same fields, from `s`, with no SPI
 * transaction. rx_queue_len is the receive ring's depth from the setup now
 * in force. For a caller that wants mcp2515_port's own counters and
 * can_port's view from one status read. ESP_ERR_INVALID_ARG for a NULL
 * argument.
 */
esp_err_t mcp2515_port_can_status(const mcp2515_port_status_t *s, can_port_status_t *out);

/*
 * M12, THE RESTART STOP, for the restart path only (can_port C7,
 * shared/restart_guard G3), with interrupts already off. On a chip with two
 * cores it first stalls the other core if it is not stalled already
 * (twai_port T12). Then, if the port was set up in this boot for
 * `board_port`, it takes the SPI pins from the SPI peripheral at register
 * level, with the chip select high first, which ends any transaction in
 * progress; reads the TXREQ bits with READ STATUS; sets CANCTRL ABAT with one
 * BIT MODIFY; and reads CANCTRL back, all bit-banged. Otherwise it touches
 * nothing. The chip stays in its mode. ESP_OK with `out` filled (set_up,
 * txreq, abort_set, elapsed_us; every other field 0); ESP_ERR_INVALID_ARG
 * for a NULL `out`; ESP_ERR_NOT_SUPPORTED, touching nothing, on a chip with
 * two cores whose stall this file does not know. In IRAM: no lock, no
 * allocation, no logging, no wait for anything, at most 1 ms in all. The
 * attribute is on the definition only, as for twai_port's.
 */
esp_err_t mcp2515_port_restart_stop(int board_port, can_port_restart_report_t *out);

/* The port as a can_port backend (can_port C1); its context is NULL. Its
 * set_mode takes normal and listen-only; configure is refused (can_port's
 * stock settings are port 0's). */
extern const can_port_ops_t mcp2515_port_ops;

#if defined(MCP2515_PORT_TX_TRACE) && MCP2515_PORT_TX_TRACE
/*
 * THE TRANSMIT TRACE, a bench diagnostic: compiled only with the build switch
 * MCP2515_PORT_TX_TRACE, never into a release image (M14; shared/tools R20).
 * What each transmit buffer did on each service pass, so a shortfall can be
 * told apart: buffers churning and outpaced, or idle behind a full ring.
 * Per buffer, what the pass found and did:
 *   '.'  idle and unused       'B'  TXREQ set, inside its age bound
 *   'X'  past the bound: TXREQ cleared, abort started
 *   'W'  abort placed, still inside the resolve wait
 *   'L'  abort resolved, sent late (TXnIF set)
 *   'F'  abort resolved, not sent (TXnIF clear)
 *   'C'  completed this pass      'U'  idle, not aborted, TXnIF clear
 * Static storage, one port; it stops when full.
 */
typedef struct {
    uint32_t us;        /* esp_timer at the top of the pass */
    uint32_t ms;        /* the service clock */
    char state[3];
    uint8_t loaded;     /* frames loaded this pass */
    uint16_t ring;      /* transmit ring use at the top of the pass */
    uint16_t aged;      /* frames aged at the head this pass */
} mcp2515_port_tx_pass_t;
#ifndef MCP2515_PORT_TRACE_N
#define MCP2515_PORT_TRACE_N 65536u
#endif
void mcp2515_port_trace_reset(void);
const mcp2515_port_tx_pass_t *mcp2515_port_trace(void);
uint32_t mcp2515_port_trace_count(void);     /* passes stored */
uint32_t mcp2515_port_trace_passes(void);    /* every pass, stored or not */
#endif

#if defined(MCP2515_PORT_ORDER_WITNESS) && MCP2515_PORT_ORDER_WITNESS
/*
 * THE COMPLETION-ORDER WITNESS, a bench diagnostic: compiled only with the
 * build switch MCP2515_PORT_ORDER_WITNESS, never into a release image (M14;
 * shared/tools R20). The port's own record of the order it saw frames
 * complete in, beside a capture of what arrived, so a capture's drop or
 * reorder is not taken for the port's. It keeps its own copy of each loaded
 * frame's identifier; the port keeps none.
 * It stops when full and never wraps; the whole-run figures cover every
 * completion. Completions found in one pass are unordered among themselves
 * (the same pass number). Static storage, one port.
 *
 * Two sets of order figures. The in-pass figures (inversions,
 * max_displacement, id_inversions) count against the highest load seen so
 * far, the earlier completions of the same pass included. A pass notes its
 * completions in buffer order 0, 1, 2, and the load rule (M7) puts the
 * oldest frame in the highest buffer, so a pass that completes k buffers
 * adds k - 1 to them that are not on the wire. The cross-pass figures
 * (cross_*) count a completion only against the highest load that
 * completed in an earlier pass.
 */
typedef struct {
    uint32_t load_seq;  /* which load, counted from the reset */
    uint32_t id;
    uint32_t pass;      /* service pass; equal passes are unordered */
    uint8_t buf;        /* 0 to 2 */
    uint8_t outcome;    /* 'C' completed, 'L' late after an abort,
                         * 'U' unexplained, 'F' not sent */
    uint8_t ext;
    uint8_t pad;
} mcp2515_port_completion_t;
#ifndef MCP2515_PORT_WITNESS_N
#define MCP2515_PORT_WITNESS_N 512u
#endif
void mcp2515_port_witness_reset(void);
const mcp2515_port_completion_t *mcp2515_port_witness(void);
uint32_t mcp2515_port_witness_count(void);          /* entries stored */
uint32_t mcp2515_port_witness_completions(void);    /* every completion ('F' apart) */
uint32_t mcp2515_port_witness_loads(void);
uint32_t mcp2515_port_witness_passes(void);
uint32_t mcp2515_port_witness_multi_passes(void);   /* passes with two or more completions */
uint32_t mcp2515_port_witness_inversions(void);     /* completed below the highest load seen */
uint32_t mcp2515_port_witness_max_displacement(void);
uint32_t mcp2515_port_witness_id_inversions(void);  /* within one identifier */
uint32_t mcp2515_port_witness_id_overflow(void);    /* identifiers that did not fit the table */
uint32_t mcp2515_port_witness_ids_tracked(void);
uint32_t mcp2515_port_witness_busy_at_load(uint8_t k);  /* loads with k other buffers requested */
uint32_t mcp2515_port_witness_loads_with_older_pending(void);
uint32_t mcp2515_port_witness_cross_inversions(void);        /* below the highest load of an earlier pass */
uint32_t mcp2515_port_witness_cross_max_displacement(void);
uint32_t mcp2515_port_witness_cross_id_inversions(void);     /* the same, within one identifier */
#endif

#ifdef __cplusplus
}
#endif

#endif
