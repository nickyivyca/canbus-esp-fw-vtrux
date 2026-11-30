# host_bridge/hal: ESP-IDF HAL stand-ins for the host

Host stand-ins for ESP-IDF `hal/` headers that `firmware/main` includes.
They are found through `-I` on the parent folder, ahead of any ESP-IDF path,
so the firmware sources compile on the host as they ship.

| file | what |
|---|---|
| `usb_serial_jtag_ll.h` | `usb_serial_jtag_ll_txfifo_writable()` (always 1) and `usb_serial_jtag_ll_txfifo_flush()` (counted only), for the bench builds' zero-length USB packet in `main.cpp` (charge-interposer `a944b067`). Used by `test_event_layout`, the one host test that builds `main.cpp` with serial |
