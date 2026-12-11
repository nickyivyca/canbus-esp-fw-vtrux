# jammer/test/fake_s3/ -- TEST EQUIPMENT, NOT FOR VEHICLE

What the wican_pro board layer and the Pro's console
(`../../main/console_uart.c`) call beyond the X2 jammer's host fakes, which
the Makefile uses by path and unchanged. The Pro's builds put this folder
first on the include path, so its `driver/gpio.h` and `driver/uart.h` are
the ones every source sees.

| File | What |
|---|---|
| `fake_s3.h`, `fake_s3.c` | `gpio_reset_pin()`; `REG_WRITE()` on the S3's four GPIO output set and clear registers (ESP-IDF v5.4.2's addresses), the GPIO32-53 ones logged apart (`out1_`); the UART driver's install, configuration, write (into the X2 fakes' `fake_out`), buffered length and read (bytes the test puts in with `fake_s3_uart_in()`; a read that would wait for ever for more bytes than are there is counted in `fake_s3_uart_blocked`, as ESP-IDF's `uart_read_bytes()` would block). Each call goes into the X2 fakes' call log, and the register writes set the pins' levels |
| `driver/gpio.h`, `driver/uart.h` | the X2 fakes' declarations plus `fake_s3.h`'s; see `driver/README.md` |
| `soc/soc.h`, `soc/gpio_reg.h` | `REG_WRITE` and the registers, from `fake_s3.h`; see `soc/README.md` |
