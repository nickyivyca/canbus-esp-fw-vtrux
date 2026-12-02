# jammer/test/fake/hal/ -- TEST EQUIPMENT, NOT FOR VEHICLE

One-line headers under ESP-IDF's names, each including `../fake_idf.h`. The
real vtrux/x2 `board.h` includes them; the jammer's own sources do not.

| File | What |
|---|---|
| `gpio_types.h` | `gpio_num_t` and the GPIO configuration types |
| `spi_types.h` | `spi_host_device_t` |
