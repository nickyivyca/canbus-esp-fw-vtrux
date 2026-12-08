/* The one host fake of the MCP2515 (../SPEC.md M14), the testers'.
 *
 * A model of the chip behind its SPI byte stream, in C in the common subset
 * of C11 and C++11. It is the charge-interposer's host_bridge model
 * (charge-interposer/fw_harness/host_bridge/mcp2515_fake_chip.cpp,
 * charge-interposer/main 843558ae), moved to C, with the knobs the port's
 * spec needs (M7, M8, M9, M11, M12). It was written from Microchip's
 * MCP2515 datasheet, DS20001801J, not from any driver. Each behaviour and
 * what it rests on is in mcp_fake_assumptions(); README.md has the knobs.
 *
 * Page numbers "p<n>" are the PDF's own page numbers, as in the
 * interposer's model: one ahead of the number in the document's footer for
 * most of the book.
 *
 * Time is kept in nanoseconds. Nothing moves it by itself: a test grants it
 * (mcp_fake_advance_ns()), and each SPI byte spends 8 bits at the SPI
 * clock. A frame that ends inside a grant is booked when it ends.
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* ---- instruction set: p67 Table 12-1 ---------------------------------- */
#define MCP_OP_RESET 0xC0
#define MCP_OP_READ 0x03
#define MCP_OP_WRITE 0x02
#define MCP_OP_RTS 0x80         /* 1000 0nnn, nnn = buffer mask */
#define MCP_OP_READ_STATUS 0xA0
#define MCP_OP_RX_STATUS 0xB0
#define MCP_OP_BIT_MODIFY 0x05
#define MCP_OP_READ_RX 0x90     /* 1001 0nm0 */
#define MCP_OP_LOAD_TX 0x40     /* 0100 0abc */

/* ---- registers: p63 Table 11-2 ---------------------------------------- */
#define MCP_R_BFPCTRL 0x0C
#define MCP_R_TXRTSCTRL 0x0D
#define MCP_R_CANSTAT 0x0E      /* mirrored at every xE */
#define MCP_R_CANCTRL 0x0F      /* mirrored at every xF */
#define MCP_R_TEC 0x1C
#define MCP_R_REC 0x1D
#define MCP_R_CNF3 0x28
#define MCP_R_CNF2 0x29
#define MCP_R_CNF1 0x2A
#define MCP_R_CANINTE 0x2B
#define MCP_R_CANINTF 0x2C
#define MCP_R_EFLG 0x2D
#define MCP_R_TXB0CTRL 0x30     /* +0x10 per buffer; SIDH at +1 .. D7 at +0xD */
#define MCP_R_RXB0CTRL 0x60     /* SIDH at 0x61 .. D7 at 0x6D */
#define MCP_R_RXB1CTRL 0x70     /* SIDH at 0x71 .. D7 at 0x7D */

#define MCP_TXB_ABTF 0x40
#define MCP_TXB_MLOA 0x20
#define MCP_TXB_TXERR 0x10
#define MCP_TXB_TXREQ 0x08
#define MCP_TXB_TXP_MASK 0x03

#define MCP_INTF_RX0IF 0x01
#define MCP_INTF_RX1IF 0x02
#define MCP_INTF_TX0IF 0x04
#define MCP_INTF_TX1IF 0x08
#define MCP_INTF_TX2IF 0x10
#define MCP_INTF_ERRIF 0x20
#define MCP_INTF_WAKIF 0x40
#define MCP_INTF_MERRF 0x80

#define MCP_EFLG_EWARN 0x01
#define MCP_EFLG_RXWAR 0x02
#define MCP_EFLG_TXWAR 0x04
#define MCP_EFLG_RXEP 0x08
#define MCP_EFLG_TXEP 0x10
#define MCP_EFLG_TXBO 0x20
#define MCP_EFLG_RX0OVR 0x40
#define MCP_EFLG_RX1OVR 0x80

#define MCP_MODE_MASK 0xE0
#define MCP_MODE_NORMAL 0x00
#define MCP_MODE_SLEEP 0x20
#define MCP_MODE_LOOPBACK 0x40
#define MCP_MODE_LISTEN 0x60
#define MCP_MODE_CONFIG 0x80
#define MCP_CANCTRL_ABAT 0x10

#define MCP_RXB0_BUKT 0x04

/* READ STATUS byte, p70 Figure 12-8, oriented by silicon (the interposer's
 * model, "READ STATUS byte"). */
#define MCP_ST_RX0IF 0x01
#define MCP_ST_RX1IF 0x02
#define MCP_ST_TX0REQ 0x04
#define MCP_ST_TX0IF 0x08
#define MCP_ST_TX1REQ 0x10
#define MCP_ST_TX1IF 0x20
#define MCP_ST_TX2REQ 0x40
#define MCP_ST_TX2IF 0x80

/* The abort bound (M8): the longest stuffed extended 8-byte frame (160
 * bits), an error frame and the interframe space. A bound, not a frame's
 * duration. */
#define MCP_FAKE_MAX_FRAME_BITS 183u
/* p47 s6.7, p48 Figure 6-1: 128 occurrences of 11 recessive bits. */
#define MCP_FAKE_BUS_OFF_RECOVERY_BITS (128u * 11u)
/* The crystal the port supports (M2). */
#define MCP_FAKE_XTAL_HZ 16000000u
/* Wire events kept; later ones are counted only (mcp_fake_wire_dropped()). */
#define MCP_FAKE_WIRE_LOG 8192

typedef struct {
  uint32_t id;
  uint8_t data[8];
  uint8_t len;
  bool ext;
  bool rtr;
} mcp_fake_frame_t;

/* How one transmit attempt ended. */
typedef enum {
  MCP_FAKE_TX_SENT,            /* on the wire and acknowledged */
  MCP_FAKE_TX_LOOPBACK,        /* internal loopback: received, not on the wire */
  MCP_FAKE_TX_NO_ACK,          /* on the wire, nobody acknowledged; retried */
  MCP_FAKE_TX_BUS_ERROR,       /* a form, bit or stuff error; retried */
  MCP_FAKE_TX_ABORTED_WAITING, /* TXREQ cleared or ABAT before it started */
  MCP_FAKE_TX_UNEXPLAINED,     /* mcp_fake_inject_unexplained(): TXREQ clear, TXnIF clear */
} mcp_fake_tx_outcome_t;

typedef struct {
  uint64_t start_ns;           /* SOF; equal to end_ns for ABORTED_WAITING */
  uint64_t end_ns;
  uint8_t buffer;              /* 0-2 */
  mcp_fake_frame_t frame;      /* what went on the wire (the snapshot at SOF) */
  mcp_fake_tx_outcome_t outcome;
  bool final_attempt;          /* the buffer is free after it (TXREQ clear) */
  /* NO_ACK only: the chip was error-passive (TEC 128 or more) when the
   * attempt failed. Its error flag is then passive (recessive bits), so the
   * frame is not destroyed, and a node that does not acknowledge, such as a
   * listen-only witness, receives it whole. An error-active chip's flag is
   * dominant and destroys it. On the X2: C17 run A heard 26 retries in
   * 10 ms (2026-12-07); C9 heard every retry (2026-10-14). */
  bool error_passive;
} mcp_fake_wire_t;

/* ---- life cycle and clock --------------------------------------------- */

/* A fresh chip at power-on: registers at their reset values, the clock at
 * 0, every knob at its default, every count 0. `bitrate` is the segment's
 * (mcp_fake_set_segment_bitrate()), `spi_hz` the SPI clock that times each
 * byte. */
void mcp_fake_power_on(uint32_t bitrate, uint32_t spi_hz);
void mcp_fake_set_spi_hz(uint32_t spi_hz);
uint64_t mcp_fake_now_ns(void);
uint64_t mcp_fake_now_us(void);
void mcp_fake_advance_ns(uint64_t ns);
void mcp_fake_advance_us(uint64_t us);

/* ---- SPI: the byte stream --------------------------------------------- */
void mcp_fake_cs_low(void);
uint8_t mcp_fake_transfer(uint8_t out);
/* The first `bits` bits (1-7) of a byte, MSB first, and no more: the byte is
 * not complete, so it does nothing (p65 s12.5, a WRITE aborted for that
 * byte). It spends `bits` bit times. Then CS high cuts the instruction
 * (M12, an instruction cut off by CS high). */
void mcp_fake_transfer_bits(uint8_t out, unsigned bits);
void mcp_fake_cs_high(void);
bool mcp_fake_cs_is_low(void);
/* The pins, edge by edge, for a driver that bit-bangs them (M12's stop),
 * mode 0: MISO shows each bit from CS low or the falling edge before it,
 * MOSI is sampled on the rising edge. These spend no time. */
void mcp_fake_sck_rise(int mosi);
void mcp_fake_sck_fall(void);
int mcp_fake_miso(void);
/* CS-high edges that ended an instruction before it was complete: a
 * partial byte, or fewer bytes than the instruction needs. */
uint32_t mcp_fake_cut_instructions(void);
/* Completed bytes clocked while the chip was in its oscillator wait after a
 * RESET (mcp_fake_set_reset_busy_ns()): they did nothing. */
uint32_t mcp_fake_spi_while_resetting(void);
uint32_t mcp_fake_resets(void);           /* SPI RESET instructions */
uint32_t mcp_fake_spi_bytes(void);

/* ---- the INT pin: active low, level, gated by CANINTE (p24 s7.0) ------ */
bool mcp_fake_int_asserted(void);
int mcp_fake_int_level(void);             /* 0 while asserted */

/* ---- the segment ------------------------------------------------------ */
void mcp_fake_set_segment_bitrate(uint32_t bitrate);
uint32_t mcp_fake_segment_bitrate(void);
/* The bit rate the chip's CNF1-3 give with a 16 MHz crystal, 0 if they give
 * no whole rate. A chip whose rate is not the segment's sends nothing that
 * anyone acknowledges and receives nothing (mcp_fake_rate_mismatches()). */
uint32_t mcp_fake_cnf_bitrate(void);
uint32_t mcp_fake_rate_mismatches(void);
void mcp_fake_set_acknowledged(bool yes);
void mcp_fake_set_bus_errors(bool yes);
/* A frame arrives from the segment. In listen-only, normal and loopback
 * modes it lands in RXB0, rolls into RXB1 with BUKT, or overflows
 * (mcp_fake_set_rx_overflow()). In configuration or sleep mode, in
 * bus-off, or at the wrong bit rate it is not received. */
void mcp_fake_deliver(const mcp_fake_frame_t *f);
/* Another node's frames, as occupancy of the wire: `fps` frames a second in
 * bursts of `burst`, `dlc` bytes each. 0 turns it off. */
void mcp_fake_set_foreign_traffic(uint32_t fps, uint32_t burst, uint8_t dlc);
uint32_t mcp_fake_foreign_frames(void);
/* n error frames seen while receiving: REC + 1 each, MERRF, ERRIF when
 * EFLG changes; no frame received. */
void mcp_fake_inject_receive_errors(uint32_t n);
/* An overrun flag set by hand, with no frame lost. */
void mcp_fake_inject_rx_overrun_flag(bool rxb1);

/* ---- M7: the transmit order ------------------------------------------- */
typedef enum {
  MCP_FAKE_TIE_HIGHEST,   /* equal TXP: highest buffer number first (p15 s3.2) */
  MCP_FAKE_TIE_LOWEST,    /* lowest buffer number first */
  MCP_FAKE_TIE_OLDEST,    /* the buffer whose TXREQ was set first */
  MCP_FAKE_TIE_NEWEST,    /* the buffer whose TXREQ was set last */
} mcp_fake_tiebreak_t;
void mcp_fake_set_tiebreak(mcp_fake_tiebreak_t t);
/* TXREQ set on a buffer while another buffer holds a frame of the same
 * identifier: its TXREQ set, or its frame on the wire after its TXREQ was
 * cleared. M7's load rule (2026-12-05) deleted the hold that kept it 0. */
uint32_t mcp_fake_same_id_coresident(void);
/* TXREQ set on a buffer while a lower-numbered buffer is not free: its TXREQ
 * set, or its frame on the wire after its TXREQ was cleared (errata
 * DS80000179H item 1: such a request can corrupt a buffer; counted here, not
 * modelled). Buffers one RTS requests together do not count against each
 * other: that is the errata's own workaround. A request while ABAT stays set
 * is not counted: it is aborted at once. M7's load rule keeps it 0. */
uint32_t mcp_fake_requests_above_pending(void);
/* Starts of transmission chosen among pending buffers whose TXP differ.
 * The port leaves every TXP equal and keeps it 0. */
uint32_t mcp_fake_txp_unequal_choices(void);

/* ---- M8: aborts and outcomes ------------------------------------------ */
/* Off (the default): a frame on the wire when its TXREQ is cleared ends
 * when its own bits end. On: it ends at the latest the abort bound allows,
 * MCP_FAKE_MAX_FRAME_BITS bit times after the clear, less 1 ns. A port that
 * reads TXnIF before the bound then reads it clear for a frame that is
 * sent. */
void mcp_fake_set_abort_worst_case(bool on);
/* The next attempt of buffer n that would succeed ends with TXREQ clear and
 * TXnIF clear, the frame not sent (p15 s3.3 says this cannot happen). */
void mcp_fake_inject_unexplained(int n);
/* What a reload of a buffer whose aborted frame is still on the wire does:
 * not in the datasheet. */
typedef enum { MCP_FAKE_RELOAD_IGNORED, MCP_FAKE_RELOAD_CORRUPTS } mcp_fake_reload_t;
void mcp_fake_set_reload_while_sending(mcp_fake_reload_t m);
uint32_t mcp_fake_reloads_while_sending(void);
/* Writes to a transmit buffer's SIDH..D7 while its TXREQ is set (p15: write
 * a buffer only while TXREQ is clear). */
uint32_t mcp_fake_tx_writes_while_pending(void);

/* ---- M9 and M11: receive overflow and order --------------------------- */
typedef enum {
  /* Both buffers full with BUKT: RX0OVR, and the newest frame is kept and
   * written into the first buffer freed (silicon, the interposer's step 4
   * item 8 C12 D and E, 2026-10-15). */
  MCP_FAKE_OVF_KEEP_NEWEST,
  /* The same, but the first frame kept stays kept and later ones are lost
   * (which frame is kept is not measured). */
  MCP_FAKE_OVF_KEEP_OLDEST,
  /* RX1OVR, and the frame lost (p26 Figure 4-3 as first read). */
  MCP_FAKE_OVF_LOSE,
} mcp_fake_overflow_t;
void mcp_fake_set_rx_overflow(mcp_fake_overflow_t m);
/* Frames that arrived with both buffers full: each is a flag event. */
uint32_t mcp_fake_rx_overflow_events(void);
/* Frames lost for good: never stored in a buffer. */
uint32_t mcp_fake_rx_lost(void);
/* Held frames later stored in a freed buffer. */
uint32_t mcp_fake_rx_held_stored(void);
bool mcp_fake_rx_full(int n);
/* Deliver f the instant RXBn is next freed (RXnIF 1 -> 0 by any means). */
void mcp_fake_deliver_when_freed(int n, const mcp_fake_frame_t *f);
bool mcp_fake_fired_when_freed(int n);
bool mcp_fake_other_full_when_fired(int n);
uint32_t mcp_fake_fired_seq(int n);
/* Deliver f during the next READ RX of RXBn while RXBn is full, after its
 * first data byte and before CS rises. */
void mcp_fake_deliver_during_read(int n, const mcp_fake_frame_t *f);
bool mcp_fake_fired_during_read(void);
bool mcp_fake_other_full_before_mid(void);
bool mcp_fake_other_full_after_mid(void);
/* Deliver f `ns` after the CS high that ends the next READ RX of RXB0 that
 * had a frame: inside the M11 gap between the buffer 0 read and the status
 * read that follows it, if the port reads the status within `ns`. */
void mcp_fake_deliver_after_rxb0_read(uint64_t ns, const mcp_fake_frame_t *f);
bool mcp_fake_fired_after_rxb0_read(void);
/* Arrival order (M11): each frame stored in a receive buffer gets the next
 * sequence number in the order it arrived (a held frame keeps its own).
 * A buffer is taken when its RXnIF goes 1 -> 0 by any means; the taken log
 * gives the sequence of the frame each take freed, in take order. */
uint32_t mcp_fake_rx_stored(void);          /* frames given a sequence number */
uint32_t mcp_fake_rx_taken(void);
uint32_t mcp_fake_rx_taken_seq(uint32_t i); /* 0 past the end */
uint32_t mcp_fake_rx_store_seq(int n);      /* the frame in RXBn now, 0 if empty */
uint32_t mcp_fake_rx_reads(void);           /* READ RX instructions of a full buffer */

/* ---- M3, M4: bring-up --------------------------------------------------- */
/* After a RESET instruction the chip ignores SPI for this long (the
 * oscillator start-up). Default 0. */
void mcp_fake_set_reset_busy_ns(uint64_t ns);
/* A mode request takes effect this long after the write (default 0). */
void mcp_fake_set_mode_delay_ns(uint64_t ns);
/* Mode requests in this mask of REQOP values (1u << (REQOP >> 5)) never take
 * effect: CANSTAT keeps its mode. */
void mcp_fake_set_refuse_modes(uint8_t mask);
/* M4: what a mode request waits for, then the mode delay counted from the
 * request.
 *   ATTEMPT   (default) the attempt on the wire, acknowledged or not; the
 *             buffers not yet sent keep TXREQ (C17 on silicon, 2026-12-05,
 *             bench_c17.txt of shared/mcp2515_port 6ea50fc0).
 *   ALL_SENT  no TXREQ set and no frame on the wire: s10.0's literal
 *             reading. C17 contradicts it; kept so C17's expects can fail.
 *   NONE      nothing: at once, a frame on the wire completes.
 * Entering normal or loopback mode from a mode that does not transmit while
 * a TXREQ is set was not measured: the fake prints a FAIL line naming
 * "unmodelled" and exits 1, never a guess. */
typedef enum {
  MCP_FAKE_MODE_WAIT_ATTEMPT = 0,
  MCP_FAKE_MODE_WAIT_ALL_SENT,
  MCP_FAKE_MODE_WAIT_NONE
} mcp_fake_mode_wait_t;
void mcp_fake_set_mode_wait(mcp_fake_mode_wait_t w);
uint32_t mcp_fake_mode_waits(void);         /* mode requests that had to wait under that rule */
uint64_t mcp_fake_mode_request_ns(void);    /* the last mode request's time */
uint64_t mcp_fake_mode_change_ns(void);     /* the last mode change's time */
bool mcp_fake_mode_pending(void);           /* a request not yet taken */
uint8_t mcp_fake_mode(void);                /* CANSTAT's OPMOD */
/* In normal mode, on the bus, the chip acknowledges other nodes' frames. */
bool mcp_fake_acknowledging(void);

/* ---- M10 ---------------------------------------------------------------- */
bool mcp_fake_bus_off(void);
uint32_t mcp_fake_bus_off_entries(void);
uint16_t mcp_fake_tec_internal(void);
uint64_t mcp_fake_bus_off_recovery_ns(void);

/* ---- M12: the abort-all bit ------------------------------------------- */
/* CANCTRL ABAT 1 -> clears every TXREQ whose frame is not on the wire and
 * sets its ABTF. A frame on the wire completes, or fails and is not
 * retried (SPEC M12). While ABAT stays set, a
 * TXREQ set is aborted at once. RESET clears it. These count the edges. */
uint32_t mcp_fake_abat_sets(void);
uint32_t mcp_fake_abat_aborts(void);        /* buffers ABAT aborted */
uint64_t mcp_fake_abat_set_ns(void);        /* the last ABAT 0 -> 1's time */

/* ---- inspection ------------------------------------------------------- */
uint8_t mcp_fake_reg(uint8_t a);
void mcp_fake_set_reg(uint8_t a, uint8_t v);  /* a register poked, no side effect */
size_t mcp_fake_wire_count(void);
const mcp_fake_wire_t *mcp_fake_wire(size_t i);
uint32_t mcp_fake_wire_dropped(void);
uint32_t mcp_fake_delivered(void);          /* SENT attempts */
uint32_t mcp_fake_attempts_since(uint64_t t_ns); /* on-wire attempts that started at or after t */
int mcp_fake_sending_buf(void);             /* -1 if none */
bool mcp_fake_tx_req(int n);
mcp_fake_frame_t mcp_fake_tx_frame(int n);  /* decoded from TXBn's registers */
uint32_t mcp_fake_tx_requests(void);        /* TXREQ 0 -> 1 edges */
uint32_t mcp_fake_frame_bits(const mcp_fake_frame_t *f);
uint64_t mcp_fake_frame_time_ns(const mcp_fake_frame_t *f);
uint64_t mcp_fake_abort_bound_ns(void);
bool mcp_fake_is_bit_modifiable(uint8_t addr);

/* ---- what the model rests on ------------------------------------------ */
typedef enum {
  MCP_FAKE_MEASURED,      /* on the bench, run named */
  MCP_FAKE_DATASHEET,     /* DS20001801J, page cited */
  MCP_FAKE_DEFERRED,      /* the datasheet defers to ISO 11898 */
  MCP_FAKE_RECALLED,      /* believed datasheet behaviour, page not checked here */
  MCP_FAKE_UNKNOWN,       /* the datasheet is silent or ambiguous; a knob */
  MCP_FAKE_ASSUMED,       /* modelled one way with no evidence */
  MCP_FAKE_NOT_MODELLED,
} mcp_fake_status_t;
typedef struct {
  mcp_fake_status_t status;
  const char *cite;
  const char *what;
} mcp_fake_assumption_t;
const mcp_fake_assumption_t *mcp_fake_assumptions(int *count);
const char *mcp_fake_status_name(mcp_fake_status_t s);

/* The frame's bits on the wire, stuffing from its bit pattern. */
uint32_t mcp_fake_can_frame_bits(const mcp_fake_frame_t *f);

#ifdef __cplusplus
}
#endif
