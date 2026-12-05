# jammer/test/fake_c3/ -- TEST EQUIPMENT, NOT FOR VEHICLE

What the wican_v3 board layer calls beyond the X2 jammer's host fakes,
which the Makefile uses by path and unchanged. This folder comes first on
the include path, so its `driver/gpio.h` is the one every source sees.

| File | What |
|---|---|
| `fake_c3.h`, `fake_c3.c` | `gpio_reset_pin()`, `gpio_get_level()`, and `REG_WRITE()` on the C3's `GPIO_OUT_W1TS_REG` and `GPIO_OUT_W1TC_REG` (ESP-IDF v5.4.2's addresses); each call goes into the X2 fakes' call log, and the register writes set the pins' levels |
| `driver/gpio.h` | the X2 fakes' declarations plus `fake_c3.h`'s; see `driver/README.md` |
| `soc/soc.h`, `soc/gpio_reg.h` | `REG_WRITE` and the two registers, from `fake_c3.h`; see `soc/README.md` |
