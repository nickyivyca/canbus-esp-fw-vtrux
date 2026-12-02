/* The ESP-IDF side of the MCP2515 fake (README.md, "The ESP-IDF calls"):
 * the calls the port makes, answered on the chip in mcp2515_fake.h.
 *
 * - spi_master: spi_bus_initialize(), spi_bus_add_device() and
 *   spi_device_polling_transmit(). The SPI peripheral drives CS, SCK and
 *   MOSI bit by bit, mode 0, at the device's clock, through the pads.
 * - gpio: gpio_config() and gpio_get_level() (the INT pin).
 * - The pads and registers M12's stop uses: GPIO_OUT / GPIO_ENABLE (W1TS,
 *   W1TC, and the *1* set for pins 32 and up), GPIO_IN, the IO MUX pad
 *   registers, esp_rom_gpio_connect_out_signal() and
 *   esp_rom_gpio_pad_select_gpio(). A pad is driven by the GPIO registers
 *   once it is on the GPIO matrix with SIG_GPIO_OUT_IDX as its output
 *   signal, and by the SPI peripheral before. Every change of CS, SCK or
 *   MOSI at a pad reaches the chip as an edge.
 * - Two cores (the S3): esp_cpu_get_core_id(), esp_cpu_stall(),
 *   esp_cpu_unstall(), and the stall fields in RTC_CNTL_OPTIONS0_REG and
 *   RTC_CNTL_SW_CPU_STALL_REG, as shared/twai_port/test models them. The
 *   other core can be inside an SPI transaction, which the SPI peripheral
 *   keeps clocking whatever the core does, and can start new ones while it
 *   runs.
 * - Time: esp_timer_get_time(), esp_rom_delay_us(), vTaskDelay(),
 *   esp_cpu_get_cycle_count() (240 MHz) and esp_rom_get_cpu_ticks_per_us(),
 *   all on the chip's clock.
 * - heap_caps_calloc() / heap_caps_free(), ESP_LOGx: counted.
 * - board.h's board_can_ports(), board_can_kind(), board_spi_can().
 */
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Every IDF-side state and count back to its default: the board below, no
 * bus, two cores with the code under test on core 0, nothing stalled, all
 * pads on GPIO with outputs off. The chip is not touched: call
 * mcp_fake_power_on() too. */
void mcp_fake_idf_reset(void);

/* ---- the board ---------------------------------------------------------- */
typedef struct {
  int ports;          /* board_can_ports() */
  int spi_port;       /* the port that is BOARD_CAN_SPI; the others are TWAI */
  int host;           /* spi_host_device_t */
  int cs, sck, miso, mosi, irq;
  uint32_t crystal_hz;
  bool iomux;         /* the SPI pins are the host's own IO MUX pins */
} mcp_fake_board_t;
/* Default: the x2 after the move to SPI2: 2 ports, port 1 SPI, SPI2_HOST,
 * CS 10, SCK 12, MISO 13, MOSI 11, INT 3, 16 MHz, IO MUX pins. */
void mcp_fake_idf_set_board(const mcp_fake_board_t *b);
mcp_fake_board_t mcp_fake_idf_board(void);

/* ---- spi_master ------------------------------------------------------- */
typedef struct {
  uint32_t bus_inits;          /* spi_bus_initialize() calls that succeeded */
  uint32_t bus_init_refused;   /* refused: host initialised already, or bad pins */
  int host, mosi, miso, sclk;  /* of the last bus initialised */
  int dma;
  uint32_t devices;            /* spi_bus_add_device() calls that succeeded */
  int dev_mode;
  int dev_clock_hz;
  int dev_cs;
  int dev_queue_size;
  uint32_t dev_flags;
  uint32_t transactions;       /* spi_device_polling_transmit() calls */
  uint32_t trans_bad;          /* refused: no device, length not whole bytes, no tx */
  uint32_t trans_flags;        /* made with any SPI_TRANS_* flag */
  uint32_t trans_unrouted;     /* made while CS, SCK or MOSI was not the peripheral's */
  uint32_t trans_during_other; /* made while the other core's transaction ran */
  uint32_t bus_frees;          /* spi_bus_free() calls that freed a bus */
  uint32_t bus_free_refused;   /* refused: not initialised, or a device still on it */
} mcp_fake_idf_spi_t;
mcp_fake_idf_spi_t mcp_fake_idf_spi(void);
/* The next spi_bus_add_device() calls fail with ESP_ERR_NO_MEM, as ESP-IDF's
 * does when it cannot allocate the device; false ends it. */
void mcp_fake_idf_fail_add_device(bool fail);
bool mcp_fake_idf_bus_up(int host);

/* ---- gpio --------------------------------------------------------------- */
uint32_t mcp_fake_idf_gpio_configs(void);
/* The last gpio_config() that named the pin: mode, pull-up, pull-down,
 * interrupt type; -1 each if none did. */
void mcp_fake_idf_gpio_cfg(int pin, int *mode, int *pull_up, int *pull_down, int *intr);
uint32_t mcp_fake_idf_int_reads(void);       /* gpio_get_level() of INT */
uint32_t mcp_fake_idf_unconfigured_reads(void); /* gpio_get_level() of a pin no gpio_config() set as input */

/* ---- pads and registers (M12) ------------------------------------------ */
int mcp_fake_idf_pad_level(int pin);
bool mcp_fake_idf_pad_on_gpio(int pin);     /* driven by the GPIO registers */
uint32_t mcp_fake_idf_reg_writes(void);     /* REG_WRITE of a modelled register */
uint32_t mcp_fake_idf_reg_unknown(void);    /* REG_READ / REG_WRITE of any other address */
uint32_t mcp_fake_idf_in_reads_no_ie(void); /* GPIO_IN read with MISO's FUN_IE clear */
uint32_t mcp_fake_idf_floating(void);       /* a pad moved to GPIO with its output off */
uint32_t mcp_fake_idf_signal_misuse(void);  /* connect_out_signal with inversion, or another signal */

/* ---- the other core ----------------------------------------------------- */
/* The other core is inside spi_device_polling_transmit() with `tx` (len
 * bytes): CS goes low now and `bits_now` bits are clocked at once; the SPI
 * peripheral clocks the rest at the device's clock as time passes, until
 * the transaction ends (CS high) or the pads are taken from it. */
void mcp_fake_idf_other_core_in_transaction(const uint8_t *tx, size_t len, unsigned bits_now);
/* While the other core runs (not stalled), it starts a transaction with
 * `tx` every `period_us` of time passing in esp_rom_delay_us(),
 * vTaskDelay() or mcp_fake_idf_advance_us(). 0 turns it off. */
void mcp_fake_idf_set_other_core_activity(uint32_t period_us, const uint8_t *tx, size_t len);
uint32_t mcp_fake_idf_other_core_transactions(void);  /* started */
bool mcp_fake_idf_other_transaction_running(void);

/* ---- cores -------------------------------------------------------------- */
void mcp_fake_idf_set_two_cores(bool two);  /* default true (the S3) */
void mcp_fake_idf_set_core(int core);       /* the core the code under test runs on */
void mcp_fake_idf_set_stalled(int core, bool stalled);  /* e.g. a panic stalled it already */
bool mcp_fake_idf_stalled(int core);
uint32_t mcp_fake_idf_stalls(void);         /* esp_cpu_stall() that stalled a core */
uint32_t mcp_fake_idf_restalls(void);       /* esp_cpu_stall() of a core stalled already */
uint32_t mcp_fake_idf_unstalls(void);
uint32_t mcp_fake_idf_stall_misused(void);  /* the calling core, or any on one core */
/* Pad edges reaching the chip and REG_WRITEs made before the first stall. */
uint32_t mcp_fake_idf_writes_at_first_stall(void);
bool mcp_fake_idf_stall_seen(void);

/* ---- time and the rest ------------------------------------------------ */
void mcp_fake_idf_advance_us(uint64_t us);  /* time passes, the other core included */
uint32_t mcp_fake_idf_delays(void);         /* esp_rom_delay_us() calls */
uint64_t mcp_fake_idf_delay_us_total(void);
uint32_t mcp_fake_idf_task_delays(void);
uint64_t mcp_fake_idf_task_delay_ms_total(void);
uint32_t mcp_fake_idf_logs(void);
uint32_t mcp_fake_idf_allocs(void);         /* allocations made: failed ones not counted */
uint32_t mcp_fake_idf_frees(void);          /* heap_caps_free() of a pointer, not NULL */
/* The n-th heap_caps_calloc() call from now (1: the next) and every one
 * after it fail; 0: none fails. */
void mcp_fake_idf_fail_alloc_from(uint32_t n);

#ifdef __cplusplus
}
#endif
