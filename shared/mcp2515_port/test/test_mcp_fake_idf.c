/* The ESP-IDF side of the MCP2515 fake, checked against what README.md
 * says of it ("The ESP-IDF calls"): the calls the port makes reach the chip
 * as they would on the board. */
#include <stdio.h>
#include <string.h>

#include "board.h"
#include "driver/gpio.h"
#include "driver/spi_master.h"
#include "esp_cpu.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_rom_gpio.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/task.h"
#include "mcp2515_fake.h"
#include "mcp_fake_idf.h"
#include "soc/gpio_reg.h"
#include "soc/gpio_sig_map.h"
#include "soc/io_mux_reg.h"
#include "soc/rtc_cntl_reg.h"

static int g_fail, g_checks;
#define CHECK(cond, what)                                              \
  do {                                                                 \
    g_checks++;                                                        \
    if (cond) printf("  ok  %s\n", what);                              \
    else { printf("FAIL  %s (%s:%d)\n", what, __FILE__, __LINE__); g_fail++; } \
  } while (0)

static spi_device_handle_t g_dev;

static void fresh(void) {
  mcp_fake_power_on(500000, 10000000);
  mcp_fake_idf_reset();
  g_dev = NULL;
}

static esp_err_t bring_up_spi(void) {
  board_spi_can_t b;
  spi_bus_config_t bus;
  spi_device_interface_config_t dev;
  esp_err_t e;
  board_spi_can(1, &b);
  memset(&bus, 0, sizeof bus);
  bus.mosi_io_num = b.mosi;
  bus.miso_io_num = b.miso;
  bus.sclk_io_num = b.sck;
  bus.quadwp_io_num = -1;
  bus.quadhd_io_num = -1;
  e = spi_bus_initialize(b.host, &bus, SPI_DMA_DISABLED);
  if (e != ESP_OK) return e;
  memset(&dev, 0, sizeof dev);
  dev.mode = 0;
  dev.clock_speed_hz = 10000000;
  dev.spics_io_num = b.cs;
  dev.queue_size = 1;
  return spi_bus_add_device(b.host, &dev, &g_dev);
}

static esp_err_t xfer(const uint8_t *tx, uint8_t *rx, size_t n) {
  spi_transaction_t t;
  memset(&t, 0, sizeof t);
  t.length = n * 8;
  t.tx_buffer = tx;
  t.rx_buffer = rx;
  return spi_device_polling_transmit(g_dev, &t);
}

static uint8_t spi_read(uint8_t a) {
  uint8_t tx[3] = {MCP_OP_READ, a, 0}, rx[3] = {0, 0, 0};
  xfer(tx, rx, 3);
  return rx[2];
}

static void spi_write(uint8_t a, uint8_t v) {
  uint8_t tx[3] = {MCP_OP_WRITE, a, v};
  xfer(tx, NULL, 3);
}

/* ---- the stop's pin work, as the implementor described it (2026-12-02) */

static void set_pin(int pin, int v) {
  if (pin < 32) REG_WRITE(v ? GPIO_OUT_W1TS_REG : GPIO_OUT_W1TC_REG, 1u << pin);
  else REG_WRITE(v ? GPIO_OUT1_W1TS_REG : GPIO_OUT1_W1TC_REG, 1u << (pin - 32));
}
static void enable_pin(int pin) {
  if (pin < 32) REG_WRITE(GPIO_ENABLE_W1TS_REG, 1u << pin);
  else REG_WRITE(GPIO_ENABLE1_W1TS_REG, 1u << (pin - 32));
}
static int get_pin(int pin) {
  return pin < 32 ? (int)((REG_READ(GPIO_IN_REG) >> pin) & 1) : (int)((REG_READ(GPIO_IN1_REG) >> (pin - 32)) & 1);
}
static void take(int pin, int level) {
  set_pin(pin, level);
  enable_pin(pin);
  esp_rom_gpio_connect_out_signal((uint32_t)pin, SIG_GPIO_OUT_IDX, false, false);
  esp_rom_gpio_pad_select_gpio((uint32_t)pin);
}
static void take_pins(void) {
  const mcp_fake_board_t b = mcp_fake_idf_board();
  take(b.cs, 1);
  take(b.sck, 0);
  take(b.mosi, 0);
  REG_WRITE(IO_MUX_GPIO0_REG + 4u * (uint32_t)b.miso, REG_READ(IO_MUX_GPIO0_REG + 4u * (uint32_t)b.miso) | FUN_IE);
}
static uint8_t bb_byte(uint8_t out) {
  const mcp_fake_board_t b = mcp_fake_idf_board();
  uint8_t in = 0;
  int i;
  for (i = 7; i >= 0; i--) {
    set_pin(b.mosi, (out >> i) & 1);
    esp_rom_delay_us(1);
    set_pin(b.sck, 1);
    in = (uint8_t)((in << 1) | get_pin(b.miso));
    esp_rom_delay_us(1);
    set_pin(b.sck, 0);
  }
  return in;
}
static void bb_cs(int v) { set_pin(mcp_fake_idf_board().cs, v); }

/* ---- cases -------------------------------------------------------------- */

static void case_board(void) {
  board_spi_can_t b;
  fresh();
  CHECK(board_can_ports() == 2 && board_can_kind(0) == BOARD_CAN_TWAI && board_can_kind(1) == BOARD_CAN_SPI &&
        board_can_kind(2) == BOARD_CAN_NONE, "board: 2 ports, 0 TWAI, 1 SPI");
  CHECK(board_spi_can(1, &b) == ESP_OK && b.host == SPI2_HOST && b.cs == 10 && b.sck == 12 && b.miso == 13 &&
        b.mosi == 11 && b.irq == 3 && b.crystal_hz == 16000000u, "board: the x2's port 1 on SPI2");
  CHECK(board_spi_can(0, &b) == ESP_ERR_NOT_SUPPORTED, "board: port 0 is not SPI (the x2's answer)");
  CHECK(board_spi_can(2, &b) == ESP_ERR_INVALID_ARG && board_spi_can(-1, &b) == ESP_ERR_INVALID_ARG &&
            board_spi_can(1, NULL) == ESP_ERR_INVALID_ARG,
        "board: no such port, or no out");
}

static void case_spi(void) {
  uint64_t t0;
  mcp_fake_idf_spi_t sp;
  fresh();
  CHECK(bring_up_spi() == ESP_OK, "spi: bus and device up");
  sp = mcp_fake_idf_spi();
  CHECK(sp.bus_inits == 1 && sp.devices == 1 && sp.host == SPI2_HOST && sp.dma == SPI_DMA_DISABLED &&
        sp.dev_mode == 0 && sp.dev_clock_hz == 10000000 && sp.dev_cs == 10 && sp.dev_queue_size == 1,
        "spi: the configuration recorded");
  CHECK(!mcp_fake_idf_pad_on_gpio(10) && mcp_fake_idf_pad_level(10) == 1 && mcp_fake_idf_pad_level(12) == 0,
        "spi: CS idle high, SCK idle low, on the peripheral");
  CHECK((REG_READ(IO_MUX_GPIO0_REG + 4u * 13u) & FUN_IE) != 0, "spi: the bus enables MISO's input");
  t0 = mcp_fake_now_ns();
  CHECK((spi_read(MCP_R_CANSTAT) & MCP_MODE_MASK) == MCP_MODE_CONFIG, "spi: READ CANSTAT through the driver");
  CHECK(mcp_fake_now_ns() - t0 == 2400, "spi: 3 bytes at 10 MHz take 2.4 us");
  spi_write(MCP_R_CNF1, 0x5A);
  CHECK(spi_read(MCP_R_CNF1) == 0x5A, "spi: WRITE then READ");
  CHECK(mcp_fake_cut_instructions() == 0 && mcp_fake_idf_spi().trans_unrouted == 0, "spi: nothing cut, all routed");
  {
    spi_bus_config_t bus;
    memset(&bus, 0, sizeof bus);
    CHECK(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_DISABLED) == ESP_ERR_INVALID_STATE,
          "spi: a second init of the host refused");
  }
  {
    spi_transaction_t t;
    uint8_t tx[1] = {MCP_OP_READ_STATUS};
    memset(&t, 0, sizeof t);
    t.length = 12;
    t.tx_buffer = tx;
    CHECK(spi_device_polling_transmit(g_dev, &t) == ESP_ERR_INVALID_ARG && mcp_fake_idf_spi().trans_bad == 1,
          "spi: a length not in whole bytes refused");
    t.length = 8;
    t.flags = SPI_TRANS_CS_KEEP_ACTIVE;
    spi_device_polling_transmit(g_dev, &t);
    CHECK(mcp_fake_idf_spi().trans_flags == 1, "spi: a transaction with a flag counted");
  }
  fresh();
  {
    spi_device_interface_config_t dev;
    spi_device_handle_t h;
    memset(&dev, 0, sizeof dev);
    dev.clock_speed_hz = 1000000;
    dev.spics_io_num = 10;
    CHECK(spi_bus_add_device(SPI2_HOST, &dev, &h) == ESP_ERR_INVALID_STATE, "spi: a device with no bus refused");
    CHECK(spi_bus_free(SPI2_HOST) == ESP_ERR_INVALID_STATE && mcp_fake_idf_spi().bus_free_refused == 1,
          "spi: freeing a bus not initialised refused");
  }
  fresh();
  {
    spi_bus_config_t bus;
    spi_device_interface_config_t dev;
    spi_device_handle_t h;
    memset(&bus, 0, sizeof bus);
    bus.mosi_io_num = 11; bus.miso_io_num = 13; bus.sclk_io_num = 12;
    bus.quadwp_io_num = bus.quadhd_io_num = -1;
    memset(&dev, 0, sizeof dev);
    dev.clock_speed_hz = 1000000;
    dev.spics_io_num = 10;
    dev.queue_size = 1;
    CHECK(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_DISABLED) == ESP_OK && mcp_fake_idf_bus_up(SPI2_HOST),
          "spi: bus up");
    mcp_fake_idf_fail_add_device(true);
    CHECK(spi_bus_add_device(SPI2_HOST, &dev, &h) == ESP_ERR_NO_MEM && mcp_fake_idf_spi().devices == 0,
          "spi: add_device made to fail");
    CHECK(spi_bus_free(SPI2_HOST) == ESP_OK && !mcp_fake_idf_bus_up(SPI2_HOST) &&
              mcp_fake_idf_spi().bus_frees == 1,
          "spi: the bus freed");
    CHECK(spi_bus_initialize(SPI2_HOST, &bus, SPI_DMA_DISABLED) == ESP_OK, "spi: and initialised again");
    mcp_fake_idf_fail_add_device(false);
    CHECK(spi_bus_add_device(SPI2_HOST, &dev, &h) == ESP_OK, "spi: add_device works again");
    CHECK(spi_bus_free(SPI2_HOST) == ESP_ERR_INVALID_STATE && mcp_fake_idf_bus_up(SPI2_HOST),
          "spi: a bus with its device on it not freed");
  }
  fresh();
  {
    board_spi_can_t b;
    spi_bus_config_t bus;
    spi_device_interface_config_t dev;
    board_spi_can(1, &b);
    memset(&bus, 0, sizeof bus);
    bus.mosi_io_num = b.mosi;
    bus.miso_io_num = b.miso;
    bus.sclk_io_num = b.sck;
    spi_bus_initialize(b.host, &bus, SPI_DMA_DISABLED);
    memset(&dev, 0, sizeof dev);
    dev.clock_speed_hz = 8000000;
    dev.spics_io_num = b.cs;
    spi_bus_add_device(b.host, &dev, &g_dev);
    t0 = mcp_fake_now_ns();
    spi_read(MCP_R_CANSTAT);
    CHECK(mcp_fake_now_ns() - t0 == 3000, "spi: at the device's 8 MHz, 3 bytes take 3 us");
  }
}

static void case_gpio(void) {
  gpio_config_t c;
  int m, pu, pd, it;
  fresh();
  bring_up_spi();
  gpio_get_level(GPIO_NUM_3);
  CHECK(mcp_fake_idf_unconfigured_reads() == 1, "gpio: INT read before gpio_config counted");
  memset(&c, 0, sizeof c);
  c.pin_bit_mask = 1ull << 3;
  c.mode = GPIO_MODE_INPUT;
  c.pull_up_en = GPIO_PULLUP_ENABLE;
  c.intr_type = GPIO_INTR_DISABLE;
  CHECK(gpio_config(&c) == ESP_OK, "gpio: INT configured");
  mcp_fake_idf_gpio_cfg(3, &m, &pu, &pd, &it);
  CHECK(m == GPIO_MODE_INPUT && pu == GPIO_PULLUP_ENABLE && pd == 0 && it == GPIO_INTR_DISABLE,
        "gpio: the configuration recorded");
  CHECK(gpio_get_level(GPIO_NUM_3) == 1, "gpio: INT high with nothing pending");
  spi_write(MCP_R_CANINTE, MCP_INTF_RX0IF);
  spi_write(MCP_R_CANINTF, MCP_INTF_RX0IF);
  CHECK(gpio_get_level(GPIO_NUM_3) == 0 && mcp_fake_idf_int_reads() == 3, "gpio: INT low with RX0IF enabled");
  CHECK(mcp_fake_idf_unconfigured_reads() == 1, "gpio: configured reads not counted");
}

static void case_bitbang(void) {
  uint8_t st;
  fresh();
  bring_up_spi();
  spi_write(MCP_R_CANCTRL, MCP_MODE_LISTEN);
  take_pins();
  CHECK(mcp_fake_idf_pad_on_gpio(10) && mcp_fake_idf_pad_on_gpio(12) && mcp_fake_idf_pad_on_gpio(11),
        "pads: CS, SCK and MOSI on GPIO after connect + pad select");
  CHECK(mcp_fake_idf_floating() == 0 && mcp_fake_idf_pad_level(10) == 1, "pads: CS driven high, never floating");
  bb_cs(0);
  bb_byte(MCP_OP_READ);
  bb_byte(MCP_R_CANSTAT);
  st = bb_byte(0);
  bb_cs(1);
  CHECK((st & MCP_MODE_MASK) == MCP_MODE_LISTEN, "bit-bang: READ CANSTAT through the GPIO registers");
  bb_cs(0);
  bb_byte(MCP_OP_BIT_MODIFY);
  bb_byte(MCP_R_CANCTRL);
  bb_byte(MCP_CANCTRL_ABAT);
  bb_byte(MCP_CANCTRL_ABAT);
  bb_cs(1);
  CHECK(mcp_fake_abat_sets() == 1 && (mcp_fake_reg(MCP_R_CANCTRL) & MCP_CANCTRL_ABAT), "bit-bang: BIT MODIFY sets ABAT");
  CHECK(mcp_fake_cut_instructions() == 0 && mcp_fake_idf_reg_unknown() == 0 && mcp_fake_idf_signal_misuse() == 0,
        "bit-bang: nothing cut, no unknown register, no misused signal");
  {
    uint8_t tx[2] = {MCP_OP_READ_STATUS, 0};
    xfer(tx, NULL, 2);
    CHECK(mcp_fake_idf_spi().trans_unrouted == 1, "a driver transaction after the pads are taken: unrouted");
  }
}

static void case_take_order(void) {
  fresh();
  bring_up_spi();
  esp_rom_gpio_connect_out_signal(10, SIG_GPIO_OUT_IDX, false, false);
  CHECK(!mcp_fake_idf_pad_on_gpio(10), "IO MUX pins: connect_out_signal alone leaves the pad on SPI");
  esp_rom_gpio_pad_select_gpio(10);
  CHECK(mcp_fake_idf_pad_on_gpio(10) && mcp_fake_idf_floating() == 1,
        "pad select with the output off: the pad floats, counted");
  CHECK(mcp_fake_idf_pad_level(10) == 1, "a floating pad keeps its level (ASSUMED)");
  fresh();
  bring_up_spi();
  set_pin(10, 0);
  enable_pin(10);
  REG_WRITE(IO_MUX_GPIO0_REG + 40u, (REG_READ(IO_MUX_GPIO0_REG + 40u) & ~((uint32_t)MCU_SEL << MCU_SEL_S)) |
                                       ((uint32_t)PIN_FUNC_GPIO << MCU_SEL_S));
  CHECK(mcp_fake_idf_pad_on_gpio(10) && mcp_fake_idf_pad_level(10) == 0,
        "MCU_SEL set to GPIO by REG_WRITE moves the pad too");
  fresh();
  {
    mcp_fake_board_t b = mcp_fake_idf_board();
    b.iomux = false;
    mcp_fake_idf_set_board(&b);
  }
  bring_up_spi();
  set_pin(10, 1);
  enable_pin(10);
  esp_rom_gpio_connect_out_signal(10, SIG_GPIO_OUT_IDX, false, false);
  CHECK(mcp_fake_idf_pad_on_gpio(10) && mcp_fake_idf_floating() == 0,
        "matrix pins: connect_out_signal alone moves the pad to GPIO");
  esp_rom_gpio_connect_out_signal(11, SIG_GPIO_OUT_IDX, true, false);
  CHECK(mcp_fake_idf_signal_misuse() == 1, "an inverted signal counted");
}

static void case_high_pins(void) {
  mcp_fake_board_t b;
  uint8_t st;
  fresh();
  b = mcp_fake_idf_board();
  b.cs = 33; b.sck = 34; b.mosi = 35; b.miso = 36;
  mcp_fake_idf_set_board(&b);
  bring_up_spi();
  spi_write(MCP_R_CANCTRL, MCP_MODE_LISTEN);
  take_pins();
  bb_cs(0);
  bb_byte(MCP_OP_READ);
  bb_byte(MCP_R_CANSTAT);
  st = bb_byte(0);
  bb_cs(1);
  CHECK((st & MCP_MODE_MASK) == MCP_MODE_LISTEN, "pins 32 and up: through the *1* registers");
  set_pin(33, 0);
  REG_WRITE(GPIO_OUT_W1TS_REG, 1u << 1);  /* GPIO 1, not 33 */
  CHECK(mcp_fake_idf_pad_level(33) == 0, "the first set does not reach pin 33");
}

static void case_no_ie(void) {
  fresh();
  bring_up_spi();
  take_pins();
  REG_WRITE(IO_MUX_GPIO0_REG + 4u * 13u, REG_READ(IO_MUX_GPIO0_REG + 4u * 13u) & ~FUN_IE);
  (void)REG_READ(GPIO_IN_REG);
  CHECK(mcp_fake_idf_in_reads_no_ie() == 1, "GPIO_IN with MISO's input off: counted");
  (void)REG_READ(0x60000000u);
  REG_WRITE(0x60000004u, 1);
  CHECK(mcp_fake_idf_reg_unknown() == 2, "an unmodelled register counted");
}

static void case_cut(void) {
  uint8_t tx[4] = {MCP_OP_BIT_MODIFY, MCP_R_TXB0CTRL, MCP_TXB_TXREQ, MCP_TXB_TXREQ};
  fresh();
  bring_up_spi();
  spi_write(MCP_R_CANCTRL, MCP_MODE_LISTEN);
  mcp_fake_idf_other_core_in_transaction(tx, 4, 29);
  CHECK(mcp_fake_idf_other_transaction_running() && mcp_fake_idf_pad_level(10) == 0,
        "other core: inside a transaction, CS low");
  esp_cpu_stall(1);
  take_pins();
  CHECK(mcp_fake_cut_instructions() == 1 && !mcp_fake_tx_req(0),
        "taking CS mid-instruction cuts it: TXREQ not set");
  mcp_fake_idf_advance_us(10);
  CHECK(!mcp_fake_tx_req(0) && mcp_fake_spi_bytes() < 20, "the peripheral's later bits reach nothing");

  fresh();
  bring_up_spi();
  spi_write(MCP_R_CANCTRL, MCP_MODE_LISTEN);
  mcp_fake_idf_other_core_in_transaction(tx, 4, 29);
  esp_cpu_stall(1);
  mcp_fake_idf_advance_us(10);
  CHECK(mcp_fake_tx_req(0) && !mcp_fake_idf_other_transaction_running() && mcp_fake_cut_instructions() == 0,
        "stalling the core does not stop the peripheral: the instruction completes");
}

static void case_cores(void) {
  uint8_t tx[2] = {MCP_OP_READ_STATUS, 0};
  fresh();
  bring_up_spi();
  CHECK(esp_cpu_get_core_id() == 0 && REG_READ(RTC_CNTL_OPTIONS0_REG) == 0 && REG_READ(RTC_CNTL_SW_CPU_STALL_REG) == 0,
        "cores: on core 0, nothing stalled");
  mcp_fake_idf_set_other_core_activity(50, tx, 2);
  esp_rom_delay_us(500);
  CHECK(mcp_fake_idf_other_core_transactions() == 10, "the other core's loop: 10 transactions in 500 us");
  set_pin(4, 1);
  esp_cpu_stall(1);
  CHECK(mcp_fake_idf_stalls() == 1 && mcp_fake_idf_stalled(1) && mcp_fake_idf_writes_at_first_stall() == 1,
        "esp_cpu_stall(1): stalled; one register write before it");
  CHECK(REG_READ(RTC_CNTL_OPTIONS0_REG) == (2u << RTC_CNTL_SW_STALL_APPCPU_C0_S) &&
        REG_READ(RTC_CNTL_SW_CPU_STALL_REG) == (0x21u << RTC_CNTL_SW_STALL_APPCPU_C1_S),
        "the stall fields read as esp_cpu_stall writes them");
  esp_rom_delay_us(500);
  CHECK(mcp_fake_idf_other_core_transactions() == 10, "stalled: no more transactions");
  esp_cpu_stall(1);
  CHECK(mcp_fake_idf_restalls() == 1, "a second stall counted");
  esp_cpu_stall(0);
  CHECK(mcp_fake_idf_stall_misused() == 1 && !mcp_fake_idf_stalled(0), "stalling the calling core: misuse, nothing");
  esp_cpu_unstall(1);
  esp_rom_delay_us(60);
  CHECK(mcp_fake_idf_other_core_transactions() > 10, "unstalled: it runs again");
  fresh();
  mcp_fake_idf_set_two_cores(false);
  esp_cpu_stall(1);
  CHECK(mcp_fake_idf_stall_misused() == 1 && mcp_fake_idf_stalls() == 0, "one core: any stall is misuse");
  fresh();
  mcp_fake_idf_set_core(1);
  mcp_fake_idf_set_stalled(0, true);
  CHECK(esp_cpu_get_core_id() == 1 && REG_READ(RTC_CNTL_OPTIONS0_REG) == (2u << RTC_CNTL_SW_STALL_PROCPU_C0_S),
        "on core 1 with core 0 stalled already: read back");
}

static void case_time(void) {
  uint64_t t0;
  uint32_t c0;
  fresh();
  t0 = mcp_fake_now_ns();
  c0 = esp_cpu_get_cycle_count();
  esp_rom_delay_us(200);
  CHECK(mcp_fake_now_ns() - t0 == 200000 && mcp_fake_idf_delays() == 1 && mcp_fake_idf_delay_us_total() == 200,
        "esp_rom_delay_us(200): 200 us");
  CHECK(esp_cpu_get_cycle_count() - c0 == 48000 && esp_rom_get_cpu_ticks_per_us() == 240, "240 cycles a microsecond");
  vTaskDelay(pdMS_TO_TICKS(10));
  CHECK(mcp_fake_now_ns() - t0 == 10200000 && mcp_fake_idf_task_delays() == 1 &&
        mcp_fake_idf_task_delay_ms_total() == 10, "vTaskDelay(pdMS_TO_TICKS(10)): 10 ms at 1000 Hz");
  CHECK(esp_timer_get_time() == (int64_t)(mcp_fake_now_ns() / 1000), "esp_timer_get_time: the chip's clock");
}

static void case_heap_log(void) {
  void *p, *q;
  fresh();
  p = heap_caps_calloc(4, 8, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  CHECK(p != NULL && mcp_fake_idf_allocs() == 1, "heap_caps_calloc counted");
  heap_caps_free(p);
  CHECK(mcp_fake_idf_frees() == 1, "heap_caps_free counted");
  mcp_fake_idf_fail_alloc_from(2);
  q = heap_caps_calloc(1, 1, MALLOC_CAP_8BIT);
  CHECK(q != NULL, "fail from 2: the next call still works (counted from the setting)");
  heap_caps_free(q);
  q = heap_caps_calloc(1, 1, MALLOC_CAP_8BIT);
  CHECK(q == NULL, "and the second fails");
  CHECK(mcp_fake_idf_allocs() == 2, "a failed allocation is not counted as one made");
  q = heap_caps_calloc(1, 1, MALLOC_CAP_8BIT);
  CHECK(q == NULL, "and every one after it");
  mcp_fake_idf_fail_alloc_from(0);
  q = heap_caps_calloc(1, 1, MALLOC_CAP_8BIT);
  CHECK(q != NULL && mcp_fake_idf_allocs() == 3, "0: none fails");
  heap_caps_free(q);
  ESP_LOGI("t", "x %d", 1);
  ESP_LOGE("t", "y");
  CHECK(mcp_fake_idf_logs() == 2, "ESP_LOGx counted");
}

typedef void (*case_fn)(void);
static const struct { const char *name; case_fn fn; } k_cases[] = {
    {"board", case_board}, {"spi", case_spi}, {"gpio", case_gpio}, {"bitbang", case_bitbang},
    {"take_order", case_take_order}, {"high_pins", case_high_pins}, {"no_ie", case_no_ie},
    {"cut", case_cut}, {"cores", case_cores}, {"time", case_time}, {"heap_log", case_heap_log},
};

int main(void) {
  unsigned i;
  for (i = 0; i < sizeof k_cases / sizeof k_cases[0]; i++) {
    printf("-- %s\n", k_cases[i].name);
    k_cases[i].fn();
  }
  if (g_fail) {
    printf("\ntest_mcp_fake_idf: %d of %d checks FAILED\n", g_fail, g_checks);
    return 1;
  }
  printf("\ntest_mcp_fake_idf: all %d checks OK (%u cases)\n", g_checks,
         (unsigned)(sizeof k_cases / sizeof k_cases[0]));
  return 0;
}
