# jammer/main/ -- TEST EQUIPMENT, NOT FOR VEHICLE

The WiCAN jammer's own component (`../README.md`).

| File | What |
|---|---|
| `wican_jammer.c` | `app_main`: the start-up order (TXD recessive, standby set up, console, engine and line tasks on core 0, out of standby, banner), the banner, the line handling (`ID`, else `jam_line()`, else `ERR unknown_command`) |
| `wican_jammer.h` | its line handling, declared for the host test |
| `CMakeLists.txt` | the component: `wican_jammer.c` and, by path, the X2 jammer's `console_usj.c`, with that folder as a private include folder |
| `idf_component.yml` | the board `vtrux/wican_v3` at a shared/main tag, and ESP-IDF 5.4.2 |
