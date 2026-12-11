# jammer/main/ -- TEST EQUIPMENT, NOT FOR VEHICLE

The WiCAN jammer's own component (`../README.md`). One source, one build
per board (SPEC W1): the files marked with a board are in that board's
build only.

| File | What |
|---|---|
| `wican_jammer.c` | both boards: `app_main`: the start-up order (TXD recessive, the board's own step, standby set up, console, engine and line tasks on core 0, out of standby, banner), the banner, the line handling (`ID`, else `jam_line()`, else `ERR unknown_command`) |
| `wican_jammer.h` | its line handling, declared for the host test |
| `wjam_board.h` | what differs per board: the board's key for the banner, and its own start-up step |
| `wjam_board_wican_v3.c` | the OBD: key `wican_v3`, no start-up step of its own |
| `wjam_board_wican_pro.c` | the Pro: key `wican_pro`; the OBD co-processor held in reset (GPIO41, `board_obd_reset(true)`); never `board_usb_select()` |
| `console_uart.c` | the Pro: the console (`console_usj.h`'s `jcon_*`) on UART0 at 115200 8N1, which reaches the USB-C connector through the CH342F |
| `CMakeLists.txt` | the component: `wican_jammer.c` and the board's files, chosen by the target (esp32c3: `wjam_board_wican_v3.c` and, by path, the X2 jammer's `console_usj.c`; esp32s3: `wjam_board_wican_pro.c` and `console_uart.c`), with the X2 jammer's `main/` as a private include folder for `console_usj.h` |
| `idf_component.yml` | the boards `vtrux/wican_v3` (target esp32c3 only) and `vtrux/wican_pro` (target esp32s3 only), each at a shared/main tag, and ESP-IDF 5.4.2 |
