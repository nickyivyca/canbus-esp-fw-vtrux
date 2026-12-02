# shared/mcp2515_port/test/host/

Stand-ins for the ESP-IDF v5.4.2 headers the port includes, for a host
build on the MCP2515 fake (`../README.md`, "The ESP-IDF calls"). Each one
declares only what the port calls, with ESP-IDF's types, field order and
values, so a call the fake does not implement fails to link. A project's own
stand-ins come first on its include path.

| File | What |
|---|---|
| `driver/spi_common.h`, `driver/spi_master.h`, `hal/spi_types.h` | `spi_bus_config_t`, `spi_device_interface_config_t`, `spi_transaction_t`, the `SPI_TRANS_*` and `SPI_DEVICE_*` flags, `spi_bus_initialize()`, `spi_bus_free()`, `spi_bus_add_device()`, `spi_device_polling_transmit()` |
| `sdkconfig.h`, `soc/soc_caps.h` | the target from `-DMCP_FAKE_TARGET` (0 esp32s3, the default; 1 esp32c3; 2 a two-core chip M12's stop does not know), and its `SOC_CPU_CORES_NUM` and `SOC_GPIO_PIN_COUNT` as ESP-IDF v5.4.2 gives them |
| `driver/gpio.h` | `gpio_config_t` and its enums, `gpio_config()`, `gpio_get_level()` |
| `soc/soc.h`, `soc/reg_base.h` | `BIT()`, and `REG_READ()` / `REG_WRITE()` as calls into the fake |
| `soc/gpio_reg.h`, `soc/io_mux_reg.h`, `soc/gpio_sig_map.h` | the S3's GPIO output, enable and input registers, its IO MUX pad registers and fields, `SIG_GPIO_OUT_IDX` |
| `soc/rtc_cntl_reg.h` | the S3's two stall-code registers, as `shared/twai_port/test` has them |
| `esp_rom_gpio.h`, `esp_rom_sys.h`, `esp_cpu.h`, `esp_timer.h` | the ROM pad calls, `esp_rom_delay_us()`, `esp_rom_get_cpu_ticks_per_us()`, the core calls and the cycle count, `esp_timer_get_time()` |
| `freertos/FreeRTOS.h`, `freertos/task.h` | `TickType_t`, `pdMS_TO_TICKS()` at 1000 Hz (the charge-interposer's `CONFIG_FREERTOS_HZ`), `vTaskDelay()` |
| `esp_heap_caps.h`, `esp_log.h`, `esp_err.h`, `esp_attr.h` | `heap_caps_calloc()` and `heap_caps_free()`, counted; `ESP_LOGx`, counted; the error codes; empty placement attributes |
| `board.h` | `shared/boards` B5's calls for an SPI CAN port, with the x2's types |
